"""AI 1H crypto signal bot -> Telegram.
Every hour after the candle closes: scan all liquid USDT coins, run the LightGBM long/short models,
send the strongest signals (entry / SL / TP1-3 / leverage sizing) and follow up on open signals."""
import contextlib
import html
import json
import logging
import os
import random
import re
import signal
import subprocess
import secrets as _secrets
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import account_sync
import announcements
import backup
import binance
import binance_execution as be
import binance_live_execution as live_be
import challenger_pack as CP
import spot_pack as SP
import config
import execution
import health
import features as F
import healthcheck
import instance_lock
import journal
import research
import telegram
import trades
import watchdog
from model import Model

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'tools'))
import testnet_e2e  # noqa: E402 - /e2e reuses its run_e2e() so there is exactly one place this logic lives

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s', stream=sys.stdout)
log = logging.getLogger('bot')


def _pop_startup_mode_reset(state):
    """Called once, right after trades.load() returns the raw persisted state - BEFORE mode gets
    forced back to MANUAL below. Captures what the mode was last set to (so main(), once Telegram
    is up, can warn that it silently came back MANUAL) and consumes the one-shot shutdown-reason
    marker __main__'s `finally` block writes on its way out (so it describes only THIS restart,
    never leaking into a later one). Returns (prev_mode, reason) if the previous mode was CONFIRM
    or AUTO - the only cases worth alerting on - else None."""
    prev_mode = state.get('mode', 'MANUAL')
    reason = state.pop('_last_shutdown_reason', None)
    if reason != 'deploy':
        state.pop('pending_daily_resume', None)         # A7: a crash / OOM / unknown restart means 'stay MANUAL until the operator decides': a remembered auto-return never survives it
    if prev_mode in ('CONFIRM', 'AUTO'):
        return (prev_mode, reason)
    return None


def _startup_mode_reset_text(prev_mode, reason, why=None):
    reason_line = {
        'deploy': 'السبب: تم عمل deploy/إعادة تشغيل عادية.',
        'crash': 'السبب: البوت حصل له crash (exception) قبل الـ restart - شيك على اللوجز.',
    }.get(reason, 'السبب: مش معروف (احتمال كبير crash مفاجئ زي OOM) - شيك على اللوجز.')
    label = MODE_LABELS.get(prev_mode, prev_mode)
    why_line = f"\nمنع الرجوع التلقائي للوضع: {why}" if why else ''
    return (f"⚠️ البوت اتعمله restart والوضع رجع يدوي (كان: {label}).\n"
            f"{reason_line}{why_line}\nاستخدم /mode لو عايز ترجّعه.")


def _planned_resume_text(mode):
    return (f"✅ البوت اتعمله restart عادي (deploy) والوضع رجع زي ما كان: {MODE_LABELS.get(mode, mode)}.\n"
            f"كل شروط الأمان اتفحصت من جديد وعدّت.")


MODEL = Model()
STATE = trades.load()
_STARTUP_SHUTDOWN_AT = STATE.pop('_last_shutdown_at', None)  # T0.2: one-shot, like the reason marker
_STARTUP_MODE_RESET = _pop_startup_mode_reset(STATE)
# Phase 3: the live-execution mode is NEVER sticky across a deploy/restart - always starts
# MANUAL regardless of whatever was persisted, so a crash/redeploy can never silently come back
# up in CONFIRM/AUTO. _STARTUP_MODE_RESET (captured just above, before this reset) is what lets
# main() warn about it once Telegram is up - see _startup_mode_reset_text.
STATE['mode'] = 'MANUAL'
UNIVERSE = {'rows': [], 'ts': 0}
RETRAIN = {'running': False}
SHUTDOWN = threading.Event()  # set by _handle_sigterm; main()'s loop checks it between cycles
_MODE_GEN = {'v': 0}  # T0.2: bumped by every operator/risk mode change; the startup resume applies only if it is unchanged
_MODE_GEN_LOCK = threading.Lock()


def _set_mode(mode):
    """Every runtime mode change (operator /mode, /panic_live, risk force-MANUAL) goes through here so
    the planned-restart resume can tell that someone changed the mode while its gate checks were
    running (compare-and-set) and must NOT overwrite it."""
    with _MODE_GEN_LOCK:
        STATE['mode'] = mode
        _MODE_GEN['v'] += 1
        STATE.pop('pending_daily_resume', None)       # A7: any operator / risk mode change cancels a pending auto-resume after the daily limit


_SIGTERM_RECEIVED = {'v': False}  # read by __main__'s finally block to tag the shutdown reason

BOT_EXIT_REASON = {'sl': 'bot_sl', 'tp3': 'bot_tp3', 'time': 'bot_time'}
NO_DATA_CYCLES = 6  # consecutive missed cycles before a symbol's open signal is force-closed
PRICE_CHECK_WARNING_COOLDOWN = timedelta(hours=6)  # J-2: don't spam Telegram every failed cycle


def _handle_sigterm(signum, frame):
    """AUDIT v3: graceful shutdown. Never calls sys.exit() from inside the handler itself - that
    would skip the state-save-and-lock-release cleanup below. Instead it just: (1) flushes the
    liquidation running aggregate immediately (this used to be research.py's own independent
    SIGTERM handler, which called sys.exit(0) directly - consolidated here since only ONE handler
    can ever be registered per signal; a second signal.signal(SIGTERM, ...) call would silently
    overwrite this one, or vice versa), and (2) sets SHUTDOWN, which main()'s loop checks between
    cycles - never mid-cycle, so whatever step is currently running (every one of them already
    saves incrementally and is crash-safe on its own) finishes naturally instead of being aborted
    partway through."""
    log.info('SIGTERM received - finishing the current step, then shutting down cleanly')
    _SIGTERM_RECEIVED['v'] = True  # read by __main__'s finally block to tag this as a deploy
    try:
        research._persist_liq_agg(force=True)
    except Exception as e:
        log.warning('liquidation flush on SIGTERM failed: %s', e)
    SHUTDOWN.set()


def _interruptible_sleep_until(target_dt):
    """Sleeps in short increments (checking SHUTDOWN each time) instead of one long time.sleep()
    call, so a SIGTERM during what would otherwise be up to an hour of sleeping is noticed within
    about a second - time.sleep() itself auto-retries through a signal (PEP 475), so a single
    long sleep call would not actually wake up early just because SHUTDOWN got set."""
    while not SHUTDOWN.is_set():
        remaining = (target_dt - trades.utcnow()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(1.0, remaining))


def _now():
    return trades.utcnow()


_save_failed_alerted = {'v': False}  # AUDIT v3: dedup flag - see the docstring below


def _queue_event_once(sig, ev, queue):
    """T2.dup: the TP/SL/48h event message of a signal goes out at most once. Only the in-memory marker is set here and the text is QUEUED: the cycle's own
    end-of-loop save persists the marker TOGETHER with the exit bookkeeping (remaining, bot_event_pending, plan legs) - an early mid-loop save could persist
    remaining=0 without bot_event_pending and lose the exchange close - and the queued messages are sent only AFTER that save, outside trades.LOCK
    (a crash before the save re-derives the event and sends nothing yet; a crash after it finds the marker: at-most-once, never twice)."""
    if not trades.mark_announced(sig, f"ev:{ev['kind']}"):
        log.info('%s: %s already announced - not sending a second message', sig.get('symbol'), ev.get('kind'))
        return False
    if not _tracker_visible(sig):
        log.info('%s: %s tracker message not sent (bot-owned position, or AUTO mode with AUTO_TRACKER_MESSAGES off) - marker kept', sig.get('symbol'), ev.get('kind'))
        with telegram.ref(sig.get('id')):
            telegram.log_suppressed(_tracking_text(sig, ev['text']))
        return True
    queue.append(_tracking_text(sig, ev['text']))
    return True


def _broadcast_signal(sig):
    """A15: hand the signal to the friends' channel. broadcast only builds a text from the signal's own market fields and queues it; it never raises and never touches the network here."""
    if not config.BROADCAST_ENABLED:
        return
    try:
        import broadcast
        broadcast.on_signal(sig)
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast hook failed (%s)', e.__class__.__name__)


def _broadcast_rt_sync():
    """A47: refresh the friends' channel real-time watchers from the open signals (memory only). Never raises."""
    if not (config.BROADCAST_ENABLED and config.BROADCAST_REALTIME):
        return
    try:
        import broadcast
        with trades.LOCK:                                   # same lock order as the tracker's hook: trades.LOCK -> broadcast._lock
            broadcast.rt_sync(list(STATE['open']))
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast real-time sync failed (%s)', e.__class__.__name__)


def _broadcast_event(sig, ev):
    if not config.BROADCAST_ENABLED:
        return
    try:
        import broadcast
        broadcast.on_event(sig, ev)
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast hook failed (%s)', e.__class__.__name__)


def _bot_owned(sig):
    """A7: the bot itself holds (or held) a REAL position for this signal: live_status entering / open / closed. OWNERSHIP, not the current mode, decides whether the signal tracker may talk:
    a tracker line like 'close 50% now' for a position the bot already closed (or will close by itself) is a wrong instruction, in MANUAL as much as in AUTO."""
    return bool(sig) and sig.get('live_status') in ('entering', 'open', 'closed')


def _tracker_visible(sig=None):
    """The signal-tracker messages (and the outcome edits of the signal card) are shown only for a signal the bot does NOT own (_bot_owned) and, in AUTO mode, only if AUTO_TRACKER_MESSAGES
    is on. MANUAL / CONFIRM for a signal without a live bot position are unchanged (there the tracker IS the user's trade)."""
    if sig is not None and _bot_owned(sig):
        return False
    return STATE.get('mode') != 'AUTO' or config.AUTO_TRACKER_MESSAGES


TRACKING_LABEL = '📊 <b>تتبع الإشارة</b> (مش صفقتك الحقيقية - صفقة البوت الحقيقية ليها خطة خروج تانية)\n'


def _tracking_text(sig, text):
    """AUTO mode (or a signal that has a live engine trade): the TP/SL tracking message describes the SIGNAL under the CURRENT exit plan, not the real trade - say so."""
    if STATE.get('mode') == 'AUTO' or sig.get('live_status'):
        return TRACKING_LABEL + text
    return text


def _safe_save():
    """Wraps trades.save(STATE): a disk/permission failure must never crash a cycle or a
    command (Finding G-2) - it's logged and alerted once, and the caller carries on with
    whatever's already in memory (lost only if the process itself then dies before the next
    successful save). "Alerted once" means once per failing episode, not once ever: a save call
    happens many times per cycle now (once per signal sent, once per testnet entry fill, ...), so
    without the dedup flag below a sustained failure (e.g. a genuinely full disk) would spam a
    fresh Telegram alert on every single one of those calls until it recovers - the flag resets
    the moment a save succeeds again, so the NEXT failing episode still alerts."""
    try:
        trades.save(STATE)
        _save_failed_alerted['v'] = False
        return True
    except Exception as e:
        log.exception('state.json save failed: %s', e)
        if not _save_failed_alerted['v']:
            _save_failed_alerted['v'] = True
            try:
                telegram.send(f'⚠️ فشل حفظ state.json: {html.escape(str(e)[:300])}')
            except Exception:
                pass
        return False


def _position_price(sig):
    """Current price for a signal's position, preferring the real futures-contract price (so a
    1000x/1,000,000x-style contract, e.g. 1000PEPEUSDT, is priced on its own ticker, not a spot
    symbol that doesn't exist) - falls back to spot x price_scale if the futures lookup fails or
    there's no futures symbol at all (Finding J-1)."""
    fsym = sig.get('futures')
    if fsym:
        try:
            return binance.futures_price(fsym)
        except Exception as e:
            log.warning('futures price fetch failed for %s (%s) - falling back to spot x scale', fsym, e)
    scale = sig.get('price_scale') or 1
    return binance.price(sig['symbol']) * scale


UNIVERSE_CACHE_FILE = 'universe_cache.json'


UNIVERSE_CACHE_VERSION = 1
UNIVERSE_CACHE_MIN_ROWS = 20


def _universe_cfg():
    """What the saved rows were built under: a different futures host, FUTURES_ONLY, volume floor or exclude list means the file does not describe today's universe."""
    return {'futures_base': config.FUTURES_BASE, 'futures_only': bool(config.FUTURES_ONLY), 'min_volume': float(config.MIN_VOLUME_USD),
            'exclude': sorted(str(x) for x in config.EXCLUDE)}


def _save_universe_cache(rows):
    """Atomic write of the last GOOD universe (read-only side effect, always on). A degraded answer never replaces a good file: with FUTURES_ONLY every row but the
    BTC stub must carry its futures mapping, and the universe must have a sane size. Never raises."""
    try:
        if len(rows) < UNIVERSE_CACHE_MIN_ROWS or (config.FUTURES_ONLY and any(not r.get('futures') for r in rows if r.get('symbol') != 'BTCUSDT')):
            return
        path = os.path.join(config.DATA_DIR, UNIVERSE_CACHE_FILE)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'version': UNIVERSE_CACHE_VERSION, 'at': time.time(), 'cfg': _universe_cfg(), 'rows': rows}, f)
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        log.warning('universe cache not written (%s)', e.__class__.__name__)


def _load_universe_cache(now=None):
    """The saved universe rows if the file is valid and at most UNIVERSE_CACHE_MAX_AGE_H old, else None. Never raises."""
    try:
        with open(os.path.join(config.DATA_DIR, UNIVERSE_CACHE_FILE), encoding='utf-8') as f:
            d = json.load(f)
        rows, at = d['rows'], float(d['at'])
        age = (time.time() if now is None else now) - at
        if d.get('version') != UNIVERSE_CACHE_VERSION or d.get('cfg') != _universe_cfg() or age < -300 or age > config.UNIVERSE_CACHE_MAX_AGE_H * 3600:
            return None                        # another config / version, a future-dated file (clock skew) or too old: not today's universe
        need = {'symbol', 'base', 'tick', 'qv', 'futures', 'step_size', 'min_notional'}
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and need <= set(r) for r in rows) or not any(r['symbol'] == 'BTCUSDT' for r in rows):
            return None
        return rows
    except Exception:  # noqa: BLE001
        return None


def refresh_universe(force=False):
    if force or time.time() - UNIVERSE['ts'] > 6 * 3600 or not UNIVERSE['rows']:
        feed, rows = _spot_feed(), None
        if feed is not None and config.SPOT_FEED == 'on':
            try:
                rows = feed.universe()          # mini-ticker volume + the cached exchangeInfo: no spot REST; None when a stream/cache is not ready
            except Exception as e:  # noqa: BLE001
                log.warning('spotfeed universe failed (%s) - REST', e.__class__.__name__)
        if rows is None:
            if _feed_only_release('the universe'):         # A45: never a spot REST call from a :01 feed-only cycle
                raise RuntimeError('shutdown during the feed fallback wait')
            try:
                rows = binance.universe()
            except Exception as e:  # noqa: BLE001
                stale = _load_universe_cache() if (config.UNIVERSE_DISK_CACHE and not UNIVERSE['rows']) else None
                if stale is None:
                    raise                      # exactly as before: no universe, the cycle degrades
                log.error('universe fetch failed (%s) - using the universe saved on disk (%d coins, <= %dh old); retried every cycle',
                          e.__class__.__name__, len(stale), config.UNIVERSE_CACHE_MAX_AGE_H)
                UNIVERSE['rows'], UNIVERSE['ts'] = stale, 0           # ts = 0: the next cycle tries the real fetch again
                return UNIVERSE['rows']
            if feed is not None and config.SPOT_FEED == 'audit':
                try:
                    feed.audit_universe(rows)
                except Exception as e:  # noqa: BLE001
                    log.warning('spotfeed universe audit failed (%s)', e.__class__.__name__)
        UNIVERSE['rows'] = rows
        UNIVERSE['ts'] = time.time()
        _save_universe_cache(rows)
        log.info('universe: %d coins', len(UNIVERSE['rows']))
    return UNIVERSE['rows']


QUIET_BAN_END_S = 57 * 60              # A67: a spot ban that ends before :57 of its hour can not reach the candle-close cycle (:00:46 .. :07 retry)
_QUIET_BANS = []                       # A67: (UTC 'HH:MM', minutes, code) of the quiet bans since the last daily report (memory only, at most 50)


def _ban_is_quiet(group, until_epoch):
    """A67 (BAN_ALERT_QUIET): True for a SPOT ban that ends in the same hour it was seen, before :57. A ban that reaches :57 or later (the cycle window) is never quiet."""
    if not config.BAN_ALERT_QUIET or group != 'spot':
        return False
    now = time.time()
    return until_epoch > now and int(until_epoch // 3600) == int(now // 3600) and until_epoch % 3600 < QUIET_BAN_END_S


def _quiet_ban_line():
    """A67: ONE daily-report line for the bans that did not alert ('' when none or the flag is off). Never raises."""
    try:
        if not config.BAN_ALERT_QUIET or not _QUIET_BANS:
            return ''
        return '🛰 Binance حظر السبوت (' + ', '.join(f'{t} UTC {m} د' for t, m, _c in _QUIET_BANS[-6:]) + f') - عدد {len(_QUIET_BANS)}، خلصوا قبل الشمعة ومفيش تأثير على الإشارات.'
    except Exception:  # noqa: BLE001
        return ''


def _notify_ban(group, until_epoch, code):
    """binance.BAN_NOTIFIER: ONE Telegram alert per ban window (binance._register_ban rate-limits the calls)."""
    mins = max(1, int((until_epoch - time.time()) // 60))
    until_txt = datetime.fromtimestamp(until_epoch, timezone.utc).strftime('%H:%M')
    if _ban_is_quiet(group, until_epoch):
        _QUIET_BANS.append((datetime.now(timezone.utc).strftime('%H:%M'), mins, code))
        del _QUIET_BANS[:-50]
        log.info('Binance spot ban (%s) until %s UTC (~%d min) ends before the candle-close window - no alert (BAN_ALERT_QUIET)', code, until_txt, mins)
        return
    what = 'السبوت (شموع السوق)' if group == 'spot' else 'بيانات الفيوتشرز'
    tail = ('الصفقات المفتوحة والـ SL مش متأثرة. الإشارات الجديدة: لو فيد الشموع مغطّي الدورة مش متأثرة، وإلا بتتأخر لحد ما يخلص الحظر.' if config.BAN_ALERT_QUIET
            else 'الصفقات المفتوحة والـ SL مش متأثرة، بس مفيش إشارات جديدة لحد ما تخلص.')
    telegram.send(f"⚠️ Binance رفض الطلبات ({code}) على {what} - وقفنا كل الطلبات لمدة ~{mins} دقيقة (لحد {until_txt} UTC). "
                  + tail
                  + _early_ban_note(group))


def _early_ban_note(group):
    """A38 review: with FETCH_TIMING=early a spot ban before :07 is usually followed by the :07 retry - say so, so an hourly early ban is not read as a lost hour."""
    if group == 'spot' and _early_timing() and _EARLY_ATTEMPT['on'] and time.time() % 3600 < config.FETCH_FALLBACK_SECOND:
        at = _mmss(config.FETCH_FALLBACK_SECOND)              # A39: only while the :01:15 attempt runs (its retry is the one promised), exact mm:ss
        return f" (الجلب البدري: لو الحظر خلص قبل {at} هنجيب الشموع تاني الساعة {at} والإشارات تكمل عادي)"
    return ''


def _mmss(sec):
    """':07' for a whole minute, else ':07:30' (A39)."""
    sec = int(sec)
    return f':{sec // 60:02d}' if sec % 60 == 0 else f':{sec // 60:02d}:{sec % 60:02d}'


# T0.4e: set by fetch_all (reset by run_cycle before each call): True when the fetch was cut short by a Binance
# rate limit (418/429) or by FETCH_MAX_SECONDS - the data is then INCOMPLETE for infrastructure reasons, which must
# never be mistaken for "this coin has no data" (NO_DATA_CYCLES force-close) or used to open signals.
FETCH_STATE = {'aborted': False, 'reason': None}


_HOURLY = {'on': False}      # B: set by _run_hourly_cycle only - RUN_NOW/tests/manual calls never wait
FETCH_TIMING_STATS = {'early_ok': 0, 'fallback': 0, 'fallback_ok': 0, 'feed_ok': 0, 'feed_fallback': 0}   # A38/A45: since this process started; shown by /weight
_FEED_ONLY = {'on': False, 'shutdown': False, 'fetched': False}       # A45: True while the hourly cycle runs at :01 on feed data alone - NO spot REST call may be sent; a path that needs one first waits
                                 # for the normal :03-:05 window (_feed_only_release). Cleared by _run_hourly_cycle too.
_EARLY_ATTEMPT = {'on': False}   # A39: True from the :01:15 window until that first fetch returns (a ban alert then promises the :07 retry); cleared by _run_hourly_cycle too


def _early_timing():
    """A38: True only for the hourly cycle with FETCH_TIMING=early (RUN_NOW/tests/manual calls keep their old behaviour)."""
    return _HOURLY['on'] and config.FETCH_TIMING == 'early'


def fetch_window_delay(now_epoch, jitter):
    """B: seconds to wait from `now_epoch` so the first spot request lands FETCH_START_MIN_SECOND + jitter seconds past
    the hour (0 when already past that point within this hour)."""
    into_hour = now_epoch % 3600
    return max(0.0, config.FETCH_START_MIN_SECOND + jitter - into_hour)


def _feed_timing():
    """A45: True only for the hourly cycle with FETCH_TIMING=feed and SPOT_FEED=on (any other mode keeps its own timing)."""
    return _HOURLY['on'] and config.FETCH_TIMING == 'feed' and config.SPOT_FEED == 'on'


def _feed_ready():
    """A45: (ok, why). Reads of the feed and of the bot's own state, NO spot request (a universe older than 6 h is built by the feed, whose futures map may
    read /fapi exchangeInfo - never spot): the universe (the cached one while fresh, else the feed's), every coin's
    closed candle for this hour (>= SPOTFEED_MIN_COVERAGE of the coins, and every must-have coin: BTC, open positions, TRAIN coins) and the feed's prices for
    every coin the price check needs. Never raises."""
    try:
        feed = _spot_feed()
        if feed is None:
            return False, 'no feed'
        feed.flush_pending()                                         # review 5: WS candles queued in the last seconds count, as in frames()
        fresh = UNIVERSE['rows'] and time.time() - UNIVERSE['ts'] <= 6 * 3600
        rows = UNIVERSE['rows'] if fresh else feed.universe()
        if not rows:
            return False, 'universe'
        with trades.LOCK:
            open_syms = [o['symbol'] for o in STATE['open']]
        train_syms = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
        symbols = list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows] + open_syms + train_syms))
        target = feed.target_t()
        served = {s for s in symbols if feed._feed_frame(s, target) is not None}
        if not _must_have_frames() <= served:
            return False, 'must-have coins'
        if len(served) < config.SPOTFEED_MIN_COVERAGE * len(symbols):
            return False, f'coverage {len(served)}/{len(symbols)}'
        info = {r['symbol']: r for r in rows}
        if feed.prices([s for s in served if (info.get(s) or {}).get('futures')]) is None:
            return False, 'prices'
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, e.__class__.__name__


def _feed_only_release(why):
    """A45: a path of a :01 feed-only cycle needs spot REST after all -> wait for the normal :03-:05 window first (never a REST call in the rush minutes),
    then allow REST for the rest of this cycle. A no-op outside a feed-only cycle."""
    if not _FEED_ONLY['on']:
        return False
    _FEED_ONLY['on'] = False
    FETCH_TIMING_STATS['feed_fallback'] += 1
    delay = fetch_window_delay(time.time(), random.uniform(0, config.FETCH_START_JITTER_SECONDS))
    log.warning('fetch timing feed: %s needs spot REST - waiting %.0fs for the normal window', why, delay)
    if delay > 0:
        SHUTDOWN.wait(delay)
    if SHUTDOWN.is_set():                                            # review 2: SIGTERM during the wait -> no REST, no fetch, no new entries
        _FEED_ONLY['shutdown'] = True
        return True
    return False


def _wait_for_fetch_window():
    if not _HOURLY['on']:
        return
    if _feed_timing():                     # A45 (Ahmed 2026-12-08)
        delay = max(0.0, config.FETCH_FEED_SECOND - time.time() % 3600)
        if delay > 0:
            log.info('hourly cycle: waiting %.0fs for the feed check (:%02d)', delay, config.FETCH_FEED_SECOND // 60)
            SHUTDOWN.wait(delay)
        if SHUTDOWN.is_set():
            return
        ok, why = _feed_ready()
        if ok:
            _FEED_ONLY['on'] = True
            log.info('fetch timing feed: the feed covers this cycle - running now, no spot REST')
            return
        FETCH_TIMING_STATS['feed_fallback'] += 1
        delay = fetch_window_delay(time.time(), random.uniform(0, config.FETCH_START_JITTER_SECONDS))
        log.info('fetch timing feed: not ready (%s) - waiting %.0fs for the normal window', why, delay)
        if delay > 0:
            SHUTDOWN.wait(delay)
        return
    if _early_timing():                    # A38: :01:15, no jitter (Ahmed 2026-12-07)
        _EARLY_ATTEMPT['on'] = True
        delay = max(0.0, config.FETCH_EARLY_SECOND - time.time() % 3600)
    else:
        delay = fetch_window_delay(time.time(), random.uniform(0, config.FETCH_START_JITTER_SECONDS))
    if delay > 0:
        log.info('hourly cycle: waiting %.0fs before the first market-data request (shared-IP weight)', delay)
        SHUTDOWN.wait(delay)


def fetch_all(symbols, wait_out=True):
    """wait_out=False (A38, the early :01:15 attempt): a 418/429 is never waited out here - the fetch aborts at once and run_cycle redoes it at :07."""
    out = {}
    FETCH_STATE.update(aborted=False, reason=None)
    deadline = [time.monotonic() + config.FETCH_MAX_SECONDS]   # extended by the one Retry-After wait
    wait_lock = threading.Lock()
    waited = {'until': 0.0}          # the ban (its Retry-After end) we already waited out this cycle

    def _wait_out(e):
        """True when the ban `e` may be waited out: short enough, and either the first wait this cycle or the SAME ban
        another thread is already waiting for. A new ban after a wait aborts, as before."""
        if not wait_out:
            return False
        remaining = e.until - time.time()
        if remaining > config.RETRY_AFTER_WAIT_MAX_SECONDS:
            return False
        with wait_lock:
            if waited['until'] and e.until > waited['until'] + 1:
                return False
            first = not waited['until']
            waited['until'] = max(waited['until'], e.until)
            if first:
                deadline[0] += max(0.0, remaining) + 2
        if first:
            log.warning('Binance ban (%s): waiting %.0fs for Retry-After once, then retrying', e.code, remaining)
        SHUTDOWN.wait(max(0.0, remaining) + 1)
        return not SHUTDOWN.is_set()

    def job(s):
        for attempt in (0, 1):
            if FETCH_STATE['aborted'] or time.monotonic() > deadline[0]:
                return s, None        # not started: the fetch was already cut short
            try:
                return s, binance.klines(s, config.WINDOW_BARS)
            except binance.RateLimited as e:
                if attempt == 0 and _wait_out(e):
                    continue
                FETCH_STATE.update(aborted=True, reason=f'rate-limited ({e.code}) on {e.group}')
                return s, None
            except Exception as e:
                log.warning('klines %s failed: %s', s, e)
                health.record('fetch_fail', what='klines', symbol=s)
                return s, None
        return s, None
    ex = ThreadPoolExecutor(8)
    futs = [ex.submit(job, s) for s in symbols]
    try:
        for f in futs:
            while True:
                try:
                    s, df = f.result(timeout=max(0.0, deadline[0] - time.monotonic()))
                    break
                except FuturesTimeout:
                    if time.monotonic() < deadline[0]:     # a worker extended the deadline (Retry-After wait) meanwhile
                        continue
                    s = df = None
                    FETCH_STATE.update(aborted=True, reason=f'kline fetch exceeded {config.FETCH_MAX_SECONDS}s')
                    break
            if FETCH_STATE['aborted'] and s is None:
                break
            if df is not None and len(df):
                out[s] = df
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    if FETCH_STATE['aborted']:
        log.warning('kline fetch cut short (%s): %d/%d symbols fetched', FETCH_STATE['reason'], len(out), len(symbols))
        health.record('fetch_fail', what='klines_aborted', symbol=FETCH_STATE['reason'])
    return out


def _spot_feed():
    """The spot kline feed, or None when SPOT_FEED=off / it never started. Never raises."""
    try:
        if config.SPOT_FEED == 'off':
            return None
        import spotfeed
        return spotfeed.get_feed()
    except Exception:  # noqa: BLE001
        return None


def _fetch_market(symbols, wait_out=True):
    """The cycle's candles. SPOT_FEED=off: fetch_all (REST) exactly as before. audit: REST drives, the feed's frames are compared. on: the feed serves every coin
    whose cache is current and complete, fetch_all (REST) only the others; the result keeps the order of `symbols`; an abort of the REST remainder is tolerated when
    BTC is there and the coverage stays >= SPOTFEED_MIN_COVERAGE (the coins missing then simply have no frame this cycle)."""
    def _rest(syms):                       # A38: the default call keeps its old one-argument form
        return fetch_all(syms) if wait_out else fetch_all(syms, wait_out=False)
    feed = _spot_feed()
    if feed is None:
        if _feed_only_release('the candles'):                       # review 1
            FETCH_STATE.update(aborted=True, reason='shutdown')
            return {}
        return _rest(symbols)
    try:
        feed.set_population(symbols)
    except Exception as e:  # noqa: BLE001
        log.warning('spotfeed: population not updated (%s)', e.__class__.__name__)
    if config.SPOT_FEED == 'audit':
        data = _rest(symbols)
        try:
            feed.audit_frames(data, symbols, rest_failed=bool(FETCH_STATE['aborted']))
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed audit failed (%s)', e.__class__.__name__)
        return data
    try:
        served, missing = feed.frames(symbols)
    except Exception as e:  # noqa: BLE001
        log.warning('spotfeed: frames failed (%s) - REST for everything', e.__class__.__name__)
        if _feed_only_release('the candles'):                       # review 1
            FETCH_STATE.update(aborted=True, reason='shutdown')
            return {}
        return _rest(symbols)
    if missing and _FEED_ONLY['on']:
        have = set(served)
        if _must_have_frames() <= have and len(have) >= config.SPOTFEED_MIN_COVERAGE * len(symbols):
            log.info('fetch timing feed: %d coin(s) not in the feed this hour - no frame for them (no spot REST at :01)', len(missing))
            missing = []
        elif _feed_only_release('the candles'):
            FETCH_STATE.update(aborted=True, reason='shutdown')
            return {}
    rest = _rest(missing) if missing else {}
    merged = {}
    for s in symbols:                      # the same order the REST path produces
        df = served.get(s)
        if df is None:
            df = rest.get(s)
        if df is not None and len(df):
            merged[s] = df
    if missing and FETCH_STATE['aborted'] and 'BTCUSDT' in merged and len(merged) >= config.SPOTFEED_MIN_COVERAGE * len(symbols) and _must_have_frames() <= set(merged):
        log.warning('spotfeed: REST for %d missing coin(s) was cut short (%s) - continuing with %d/%d coins', len(missing), FETCH_STATE['reason'], len(merged), len(symbols))
        FETCH_STATE.update(aborted=False, reason=None)
    try:
        feed.note_effective(len(merged), len(symbols))      # A13: diagnostic only
    except Exception:  # noqa: BLE001
        pass
    return merged


def _fetch_timing_text():
    """A38: the active fetch timing + the early/fallback counts since this process started (one /weight line, Arabic)."""
    st = FETCH_TIMING_STATS
    if config.FETCH_TIMING == 'early':
        at = _mmss(config.FETCH_FALLBACK_SECOND)
        return (f"⏱️ وقت الجلب الحالي: بدري :{config.FETCH_EARLY_SECOND // 60:02d}:{config.FETCH_EARLY_SECOND % 60:02d} "
                f"(ولو اتحظر نعيد {at}) - من آخر تشغيل: نجح بدري {st['early_ok']} | "
                f"اتعاد {at} {st['fallback']} (نجح {st['fallback_ok']})")
    if config.FETCH_TIMING == 'feed':
        if config.SPOT_FEED != 'on':
            return '⏱️ وقت الجلب الحالي: feed - مش شغال لأن SPOT_FEED مش on، فالعادي (:03-:05)'
        return (f"⏱️ وقت الجلب الحالي: feed {_mmss(config.FETCH_FEED_SECOND)} من غير أي طلب spot لو الـ feed مغطي كله، وإلا العادي (:03-:05) - "
                f"من آخر تشغيل: من الـ feed {st['feed_ok']} | رجع للعادي {st['feed_fallback']}")
    return '⏱️ وقت الجلب الحالي: العادي (:03-:05)'


def _must_have_frames():
    """Symbols the cycle cannot do without: every open position (its bot-layer SL/TP/time exit and no_data_count must never depend on a ban) and the train reference
    coins (the xs_* ranks). A tolerated ban on the REST remainder requires all of them to be present."""
    try:
        with trades.LOCK:
            open_syms = {o['symbol'] for o in STATE['open']}
    except Exception:  # noqa: BLE001
        open_syms = set()
    return open_syms | {s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()} | {'BTCUSDT'}


def _spot_prices(required=None):
    """The spot price snapshot of the price check: the feed's mini-ticker when SPOT_FEED=on and fresh, else REST."""
    feed = _spot_feed()
    if feed is not None and config.SPOT_FEED == 'on':
        try:
            p = feed.prices(required)
            if p:
                return p
        except Exception:  # noqa: BLE001
            pass
    if _feed_only_release('the price check'):              # A45
        raise RuntimeError('shutdown during the feed fallback wait')     # -> price_check_failed: no new signals
    return binance.spot_prices()


def _price_scale_and_mismatches(info, data):
    """Each cycle: compare each coin's LIVE futures price against its LIVE spot price x the
    nearest power-of-ten scale (1/1000/1000000, for 1000PEPEUSDT-style contracts) - both fetched
    fresh this cycle, not the last closed 1h candle's close (which can be up to ~an hour stale
    and drifts from a live futures price by ordinary market movement alone, easily 1-4%, swamping
    the real signal: a different underlying asset, e.g. RAY/AI, off by tens of percent). Returns
    (scale_map, fut_price_map, excluded, price_check_failed) - scale_map/fut_price_map for coins
    that match within 5% (the raw live futures price is later used to anchor the displayed
    entry/SL/TP to the real futures price, basis included - see trades.new_signal's entry_fut),
    excluded for coins whose futures price still diverges from spot x scale by more than 5% (a
    different underlying asset, not ordinary futures/spot basis) - these are dropped from this
    cycle's candidates entirely. price_check_failed is True only when the BULK futures/spot fetch
    itself failed (not a single coin's mismatch) - every coin's scale is then UNVERIFIED this
    cycle, so the caller must send NO new signal at all (Finding J-2): defaulting every coin's
    scale to 1 on a bulk failure silently showed nonsensical prices for any coin that actually
    needs a 1000x/1,000,000x scale.
    Never changes entry/SL/TP/edge math (still computed off the closed candle), only which coins
    can get a signal and how prices are displayed."""
    try:
        req = [s for s, i in info.items() if i.get('futures') and data.get(s) is not None]
        if _FEED_ONLY['on']:                                         # A45 review 3: spot first, so a fallback wait never leaves the futures prices minutes old
            spot_prices = _spot_prices(req)
            fut_prices = binance.futures_prices()
        else:
            fut_prices = binance.futures_prices()
            spot_prices = _spot_prices(req)
    except Exception as e:
        log.warning('futures/spot prices unavailable this cycle (%s) - cannot verify contract '
                    'scales, no new signals this cycle', e)
        return {}, {}, set(), True
    scale_map, fut_price_map, excluded = {}, {}, set()
    for s, i in info.items():
        fsym = i.get('futures')
        if not fsym or data.get(s) is None:
            continue
        sp = spot_prices.get(s)
        fp = fut_prices.get(fsym)
        if fp is None or sp is None or sp <= 0:
            continue
        scale = binance.nearest_pow10(fp / sp)
        expected = sp * scale
        if expected <= 0:
            continue
        diff = abs(fp - expected) / expected
        if diff > 0.05:
            excluded.add(s)
            log.warning('%s: futures price %.6g vs spot %.6g x scale %d (%.1f%% mismatch) - '
                        'excluding from signals this cycle', s, fp, sp, scale, diff * 100)
        else:
            scale_map[s] = scale
            fut_price_map[s] = fp
    return scale_map, fut_price_map, excluded, False


def _maybe_warn_price_check_failed():
    """Finding J-2: at most once per PRICE_CHECK_WARNING_COOLDOWN, so a prolonged futures-API
    outage doesn't spam Telegram every hour."""
    with trades.LOCK:
        last = STATE.get('last_price_check_warning')
        now = _now()
        if last and now - datetime.fromisoformat(last) < PRICE_CHECK_WARNING_COOLDOWN:
            return
        STATE['last_price_check_warning'] = now.isoformat()
        _safe_save()
    telegram.send('⚠️ فشل جلب أسعار الفيوترز/سبوت لفحص المقياس - مفيش إشارات جديدة الدورة دي '
                  '(التتبع مستمر للصفقات المفتوحة).')


def _edit_or_retry_later(sig, text, reply_markup):
    """Edits a signal's Telegram message. On failure, queues the same edit to be retried on the
    next cycle (via _retry_pending_edits) instead of silently acting as if it had succeeded -
    sig['message_text'] is only updated once the edit actually goes through."""
    ok = telegram.edit_message(sig.get('message_id'), text, reply_markup)
    if ok:
        sig['message_text'] = text
        sig['_pending_edit'] = None
    else:
        log.warning('edit_message failed for %s, queued for retry next cycle', sig.get('symbol') or sig.get('id'))
        sig['_pending_edit'] = {'text': text, 'reply_markup': reply_markup}
    return ok


def _retry_pending_edits():
    """Retries any signal-message edit that failed on a previous attempt (see _edit_or_retry_later)."""
    with trades.LOCK:
        changed = False
        for sig in STATE['open']:
            pending = sig.get('_pending_edit')
            if pending and _edit_or_retry_later(sig, pending['text'], pending.get('reply_markup')):
                changed = True
        if changed:
            _safe_save()


BOT_CLOSE_OUTCOME_TEXT = {'sl': '❌ ضرب الـ Stop Loss', 'tp3': '🏆 وصل TP3', 'tp2': '✅✅ وصل TP2',
                         'time': '⌛ عدّت 48 ساعة', 'nodata': '⚠️ مفيش بيانات، قفلنا تلقائي'}


def _report_bot_auto_close(sig, ev, reason):
    """Mirrors a bot-layer terminal exit (SL/TP3/48h/no-data) into the user layer for a signal the
    user had marked taken, and edits the ORIGINAL entry message with the outcome, clearing its
    buttons - instead of leaving a stale '🚪 قفلت الصفقة' button on a trade that already closed."""
    trades.auto_close_from_bot(sig, ev['price'], reason)
    _resolve_journal_pnl(sig)
    d = trades.display_decimals(sig)
    base = sig.get('message_text') or ''
    outcome = BOT_CLOSE_OUTCOME_TEXT.get(ev['kind'], 'الصفقة اتقفلت')
    text = base + f"\n\n{outcome} عند {trades.fmt(trades.display_price(sig, ev['price']), d)} | النتيجة {sig['user_R']:+.2f}R"
    if _tracker_visible(sig):
        _edit_or_retry_later(sig, text, None)


def _report_plan_auto_close(sig, tp_n):
    """Mirrors a plan-driven full close (trades.apply_plan_leg just returned True - the signal's
    chosen exit_plan has nothing left open after TP{tp_n}) into the ORIGINAL entry message,
    clearing its buttons - same pattern as _report_bot_auto_close, triggered by the user's chosen
    plan instead of the bot layer's own (always-CURRENT-shaped) terminal exit."""
    _resolve_journal_pnl(sig)
    d = trades.display_decimals(sig)
    base = sig.get('message_text') or ''
    label = trades.EXIT_PLAN_LABELS[trades.exit_plan(sig)]
    text = base + (f"\n\n✅ خطتك ({label}) قفلت الصفقة هنا عند {trades.fmt(trades.display_price(sig, sig['user_exit_price']), d)} | "
                   f"النتيجة {sig['user_R']:+.2f}R")
    if _tracker_visible(sig):
        _edit_or_retry_later(sig, text, None)


def _check_48h_reminder(sig):
    """2 hours before a TAKEN trade's 48h deadline, nudge the user to close it manually if it's
    still open. Fires once per signal (reminder_48h_sent), using the current cycle's own last
    known close for the price rather than an extra API call."""
    if trades.status(sig) != 'taken' or sig['remaining'] <= 0 or sig.get('reminder_48h_sent'):
        return
    deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    if _now() < deadline - timedelta(hours=2):
        return
    sym = sig.get('futures') or sig['symbol']
    price = sig.get('last_known_close')
    price_txt = ''
    if price is not None:
        price_txt = f" (السعر دلوقتي {trades.fmt(trades.display_price(sig, price), trades.display_decimals(sig))})"
    if STATE.get('mode') == 'AUTO' or _bot_owned(sig):
        # A7: a position the bot owns is closed BY THE BOT at 48 h in every mode - never a "close it by hand" instruction, never for a position it already closed
        if sig.get('live_status') == 'open':          # only a REAL open trade is closed automatically; a signal the engine skipped gets no 'I will close it' promise
            with telegram.ref(sig.get('id')):
                telegram.send(f"⏰ فاضل ساعتين على الـ48 ساعة في {sym} — هقفلها تلقائي{price_txt}")
    else:
        telegram.send(f"⏰ فاضل ساعتين وتقفل صفقة {sym} — اقفلها يدوي لو لسه مفتوحة{price_txt}")
    sig['reminder_48h_sent'] = True


_GUARD_ALERT_AT = {}                      # A82: in memory only (a restart may repeat one alert); key -> time.time() of the last alert
GUARD_ALERT_REPEAT_S = 24 * 3600


def _guard_alert(key, text):
    """A82 (GUARDS_ALERT_ONLY): one Telegram alert per key per 24 h while the guard condition lasts. Never raises, never changes any state."""
    try:
        now = time.time()
        if now - _GUARD_ALERT_AT.get(key, 0.0) < GUARD_ALERT_REPEAT_S:
            return
        if telegram.send(text) is None:          # telegram.send never raises: after its retries it returns None
            return                                # not delivered: no timestamp, the next cycle tries again
        _GUARD_ALERT_AT[key] = now
    except Exception as e:  # noqa: BLE001
        log.warning('guard alert failed: %s', e.__class__.__name__)


def maybe_check_performance_guard():
    """Auto-pauses new signals if the current model's last PERF_GUARD_WINDOW closed bot-layer
    signals average below PERF_GUARD_THRESHOLD realized_R. /resume always clears it regardless of
    why it triggered. Never checked again while already paused, so it doesn't re-warn every cycle."""
    with trades.LOCK:
        if STATE.get('paused'):
            return
        should_pause, avg_r, n = trades.performance_guard_check(
            STATE, MODEL.model_version, config.PERF_GUARD_WINDOW, config.PERF_GUARD_THRESHOLD)
        if not should_pause:
            return
        if not config.GUARDS_ALERT_ONLY:
            STATE['paused'] = True
            STATE['pause_reason'] = 'guard'
            _safe_save()
    if config.GUARDS_ALERT_ONLY:          # A82: alert only, nothing is paused; the decision stays with the owner (/pause)
        _guard_alert('a1', f"🔔 <b>تنبيه أداء (تنبيه فقط)</b>\nآخر {n} صفقة بالموديل الحالي ({MODEL.model_version}) متوسطهم "
                           f"{avg_r:+.3f}R (أقل من حد {config.PERF_GUARD_THRESHOLD:+.2f}R).\nمفيش إيقاف تلقائي (GUARDS_ALERT_ONLY). القرار ليك: /pause لو عايز توقف الإشارات الجديدة.")
        return
    telegram.send(f"🚨 <b>تحذير أداء</b>\nآخر {n} صفقة بالموديل الحالي ({MODEL.model_version}) متوسطهم "
                  f"{avg_r:+.3f}R (أقل من حد {config.PERF_GUARD_THRESHOLD:+.2f}R).\n"
                  f"وقفنا الإشارات الجديدة تلقائي. استخدم /resume للرجوع.")


def _shadow_book_data():
    import shadow
    import shadow_report
    runner = shadow.get_runner()
    both = {r.get('futures') or r['symbol'] for r in (UNIVERSE.get('rows') or [])}        # futures symbols the SPOT scan also covers
    try:
        import promotion
        since = promotion.last_applied_at()
    except Exception:  # noqa: BLE001
        since = None
    data = shadow_report.collect(runner.root, runner.registry, both, since)
    try:
        import futfeed
        feed = futfeed.get_feed()                                    # None unless FUTFEED_ENABLED
        if feed is not None:
            data['feed_line'] = feed.status_line()
    except Exception as e:  # noqa: BLE001
        log.warning('feed status line skipped: %s', e.__class__.__name__)
    return data


def _shadow_daily_line():
    """The shadow part of the daily report: the shadow comparison line (SHADOW_ENABLED) and the one WS-vs-archive candle-check line (feed
    running). '' when there is nothing to say. Never raises."""
    lines = []
    if config.SHADOW_ENABLED:
        try:
            import shadow_report
            lines.append(shadow_report.daily_line(_shadow_book_data()))
        except Exception as e:  # noqa: BLE001
            log.warning('shadow daily line skipped: %s', e.__class__.__name__)
    try:
        import futfeed
        feed = futfeed.get_feed()
        if feed is not None:
            lines.append(feed.audit_line())
    except Exception as e:  # noqa: BLE001
        log.warning('futures candle check line skipped: %s', e.__class__.__name__)
    return chr(10).join(x for x in lines if x)


def _cmd_shadow():
    import shadow_report
    try:
        text = shadow_report.shadow_text(_shadow_book_data())
    except Exception as e:  # noqa: BLE001
        log.warning('/shadow failed: %s', e)
        text = shadow_report.LABEL + 'مقدرتش أقرا بيانات الظل دلوقتي.'
    if config.BRAIN_SHADOW:
        block = _brain_shadow_block()
        if block:
            text += chr(10) * 2 + block
    telegram.send_long(text)


def _brain_shadow_block():
    """A48: the brain winners' shadow overlay over the champion book's closed hypothetical trades (read-only). '' when none; never raises."""
    try:
        import brain_overlay
        import shadow
        import shadow_report
        runner = shadow.get_runner()
        st = shadow_report._load(runner.root, shadow.CHAMPION) or {}          # a pure read: never the worker's _load (it quarantines a bad file)
        features = list(getattr(MODEL, 'features', None) or [])
        return brain_overlay.report_lines(brain_overlay.load(features), list(st.get('closed') or []))
    except Exception as e:  # noqa: BLE001
        log.warning('brain shadow block skipped (%s)', e.__class__.__name__)
        return ''


def maybe_send_daily_report():
    """Sends the daily report once per local day, the first cycle at/after 23:00 TIMEZONE.
    STATE['last_daily_report_date'] persists across restarts so a redeploy right around 23:00
    can't send it twice (or never, if a cycle is missed - it'll just send on the next one)."""
    now_local = trades.now_local()
    if now_local.hour < 23:
        return
    today = now_local.date()
    _shadow_line = _shadow_daily_line()          # T1.3: read-only file reads, done BEFORE trades.LOCK is taken
    _ban_line = _quiet_ban_line()                # A67: '' unless BAN_ALERT_QUIET and a quiet ban happened
    _live_extra = None
    if STATE.get('last_daily_report_date') == today.isoformat():
        return                                    # already sent today: no wallet / positions reads (the locked re-check below stays)
    if STATE.get('mode') == 'AUTO' or execution.live_enabled():      # wallet start/end of day (AUTO) + unrealised $ of the bot's open trades (any mode): network, so BEFORE trades.LOCK
        _d0 = datetime.combine(today, datetime.min.time(), tzinfo=trades.TZ).astimezone(timezone.utc).replace(tzinfo=None)
        _live_extra = execution.live_daily_extra(_d0, _d0 + timedelta(days=1))
    with trades.LOCK:
        if STATE.get('last_daily_report_date') == today.isoformat():
            return
        text = trades.daily_report_text(STATE, today, MODEL.model_version, live_extra=_live_extra)
        try:  # T0.4: a failure building the health block must never cost the daily report
            _day0 = datetime.combine(today, datetime.min.time(), tzinfo=trades.TZ).astimezone(timezone.utc).replace(tzinfo=None)
            text += '\n\n' + health.report_block(STATE, _day0, trades.utcnow())
        except Exception as e:  # noqa: BLE001
            log.warning('health block skipped: %s', e)
        if _shadow_line:
            text += '\n\n' + _shadow_line
        if _ban_line:
            text += '\n\n' + _ban_line
    health.prune()
    with telegram.quiet():                                          # the daily report is information (its health block is a summary, not an alert): no sound
        _sent_ids = telegram.send_long(text)
    if _sent_ids:                                                   # A72: the day counts as reported only after Telegram really accepted the report (a dead channel used to mark it sent and lose it)
        with trades.LOCK:
            if _ban_line:
                _QUIET_BANS.clear()
            STATE['last_daily_report_date'] = today.isoformat()
            _safe_save()
    else:
        log.warning('daily report for %s was not delivered (Telegram send failed); not marked as sent', today.isoformat())


BACKUP_UNCONFIGURED_TEXT = ('⚠️ النسخ الاحتياطي اليومي مش شغال: BACKUP_CHAT_ID مش متحدد.\n'
                            'اعمل جروب خاص، ضيف البوت فيه، ابعت فيه /chatid وحط الرقم اللي يرجع في BACKUP_CHAT_ID.')


def _backup_failed_text(detail):
    return f'⚠️ فشل النسخ الاحتياطي اليومي: {detail}\nهنحاول تاني في الدورة الجاية.'


def _backup_send(path, caption, chat_id):
    return telegram.send_document(path, caption=caption, chat_id=chat_id, timeout=120)


def maybe_run_backup(now=None):
    """T0.3: one backup per UTC day, right after the hourly cycle (so the first cycle of a new UTC day =
    the 00:00 cycle; if that one was missed the next cycle does it). The date is stored only after a
    SUCCESSFUL upload, so a failure retries next cycle but alerts once per UTC day. Unset
    BACKUP_CHAT_ID = one alert ever, never a failure. Research data is sent once per ISO week. Never
    raises; the upload runs outside trades.LOCK."""
    now = now or trades.utcnow()
    today = backup.utc_today(now)
    week = backup.iso_week(now)
    if not (os.getenv('BACKUP_CHAT_ID') or '').strip():
        with trades.LOCK:
            if STATE.get('last_backup_date') == today or STATE.get('backup_unconfigured_alerted'):
                return
            STATE['backup_unconfigured_alerted'] = True
            _safe_save()
        telegram.send(BACKUP_UNCONFIGURED_TEXT)
        return
    with trades.LOCK:
        if STATE.get('last_backup_date') == today:
            return
        STATE.pop('backup_unconfigured_alerted', None)  # configured now: a later removal alerts again
        research_due = STATE.get('last_research_backup_week') != week
        _safe_save()
        try:
            with open(trades.PATH, 'rb') as f:
                state_bytes = f.read()
        except OSError:
            state_bytes = None  # run_backup then falls back to reading it / reports the error
    ok, detail = backup.run_backup(_backup_send, now=now, kind='main', state_bytes=state_bytes)
    research_ok = None
    if ok and research_due:
        research_ok, research_detail = backup.run_backup(_backup_send, now=now, kind='research')
        if not research_ok:
            detail = f'نسخة البحث الأسبوعية: {research_detail}'
    with trades.LOCK:
        if ok:
            STATE['last_backup_date'] = today
            health.record('backup_ok')                          # A79: record-only (never raises); the stale-backup alert reads it
            if research_ok:
                STATE['last_research_backup_week'] = week
        alert = (not ok or research_ok is False) and STATE.get('backup_fail_alert_date') != today
        if alert:
            STATE['backup_fail_alert_date'] = today
        _safe_save()
    if alert:
        telegram.send(_backup_failed_text(detail))


_BACKUP_THREAD = {'t': None}


def _start_backup_thread():
    """The upload can take minutes; never block the hourly loop on it (state is snapshotted under the lock)."""
    t = _BACKUP_THREAD['t']
    if t is not None and t.is_alive():
        return

    def job():
        try:
            maybe_run_backup()
        except Exception as e:
            log.exception('maybe_run_backup failed: %s', e)
    _BACKUP_THREAD['t'] = threading.Thread(target=job, daemon=True, name='backup')
    _BACKUP_THREAD['t'].start()


RESTORE_DISABLED_TEXT = '⛔ الاسترجاع من تليجرام مقفول (RESTORE_VIA_TELEGRAM). استخدم tools/restore_backup.py.'


def _sender_is_owner(m):
    """The SENDER's user id (message.from / callback.from), not just the chat, must be the owner's.
    Non-owners get silence."""
    sender = (m.get('from') or {}).get('id')
    owner = str(config.TELEGRAM_CHAT_ID or '').strip()
    return sender is not None and bool(owner) and str(sender) == owner


def _cmd_backup():
    """/backup: send a main backup now. Does NOT move the daily schedule (last_backup_date)."""
    if not (os.getenv('BACKUP_CHAT_ID') or '').strip():
        telegram.send(BACKUP_UNCONFIGURED_TEXT)
        return
    with trades.LOCK:
        _safe_save()
        try:
            with open(trades.PATH, 'rb') as f:
                state_bytes = f.read()
        except OSError:
            state_bytes = None
    ok, detail = backup.run_backup(_backup_send, kind='main', state_bytes=state_bytes)
    telegram.send(f'✅ النسخة الاحتياطية اتبعتت: {detail}' if ok else _backup_failed_text(detail).split('\n')[0])


RESTORE_PENDING_TTL = timedelta(minutes=10)
_RESTORE_PENDING = {}  # token -> {'manifest', 'files', 'at'}; in memory only, one entry per /restore


def _status_is_terminal(v):
    return v in (None, '', 'closed', 'blocked_hedge') or str(v).startswith('skipped')


def _open_exchange_positions():
    """Signals that may have a live/testnet position or order (anything not in an explicit terminal
    status - 'open', 'entering', 'error', unknown values all count). Caller holds trades.LOCK."""
    return [o.get('futures') or o.get('symbol') or '?' for o in STATE['open']
            if not (_status_is_terminal(o.get('live_status')) and _status_is_terminal(o.get('exec_status')))]


_EXCHANGE_ACTIVE = ('open', 'entering')


def _exchange_active(sig):
    """T0.5b: True while either execution engine may still hold a REAL position or order for this signal ('open', or
    'entering' - an entry that may already have filled). Such a signal must stay in STATE['open'] even after the bot layer
    closed it (the hidden-LTCUSDT incident 2026-11-13: moved to STATE['closed'], /status did not list the live position)."""
    return sig.get('live_status') in _EXCHANGE_ACTIVE or sig.get('exec_status') in _EXCHANGE_ACTIVE


def _dispatch_bot_event(sig, ev):
    """T0.5b: the ONE place a bot-layer event (sl/tp1/tp2/tp3/time) reaches the execution engines: LIVE first (real money),
    then testnet, each in its OWN try/except so one engine failing can never skip the other. Every on_bot_event call site must
    go through here (tests/test_bot_event_dispatch.py enforces it). T0.9: callers must NOT hold trades.LOCK (the engines make slow
    REST calls); the cycle collects events under the lock and dispatches them after releasing it."""
    for name, fn in (('live', execution.live_on_bot_event), ('testnet', execution.on_bot_event)):
        try:
            fn(STATE, sig, ev)
        except Exception as e:  # noqa: BLE001
            log.warning('%s execution on_bot_event failed for %s: %s', name, sig.get('symbol'), e)


def _dispatch_collected_bot_events(events):
    """T0.9: runs the exchange side of the bot-layer events collected under trades.LOCK. MUST be called WITHOUT the lock (a test
    asserts it). Each event goes through _dispatch_bot_event (both engines, each in its own try/except); afterwards the
    'bot_event_pending' marks are cleared and the state saved under the lock again ('apply' step). A crash in between leaves the marks
    in the saved state: _redispatch_pending_bot_events() re-sends them at the next cycle start (the close is idempotent: it
    re-reads the real position first, flat = nothing to do)."""
    if not events:
        return
    for sig, ev in events:
        _dispatch_bot_event(sig, ev)
    with trades.LOCK:
        for sig, _ in events:
            sig.pop('bot_event_pending', None)
        _safe_save()


def _redispatch_pending_bot_events():
    """T0.9 crash safety: bot-layer exits whose exchange close never completed (process died between the save and the close)."""
    with trades.LOCK:
        pend = [(s, {'kind': s['bot_event_pending'], 'price': s.get('last_known_close'), 'text': ''})
                for s in STATE['open'] + STATE['closed'] if s.get('bot_event_pending')]
    if pend:
        log.warning('re-dispatching %d bot-layer event(s) whose exchange close was not confirmed before the last stop: %s',
                    len(pend), [(s['id'], e['kind']) for s, e in pend])
        _dispatch_collected_bot_events(pend)


# ---- T0.9: the emergency stop never waits behind trades.LOCK ----
PANIC_LOCK_WAIT_S = 3.0          # bounded wait for trades.LOCK; after that panic runs WITHOUT it
PANIC_NO_LOCK_NOTE = '\n⚠️ القفل كان مشغول (دورة بطيئة) فنفذنا من غيره وهنعيد فحص تاني أول ما يتفك.'


PANIC_FOLLOWUP_DELAYS_S = (15, 45)   # A1/F3: extra sweeps after /stop_all (PANIC_EXTENDED) to catch an entry that was still in flight


def _after_panic_reconcile(panic_fn):
    """The reconcile that panic()/panic_extended() skip while bot holds trades.LOCK (deadlock otherwise). Called after the lock is released."""
    if panic_fn is execution.live_panic:
        execution.reconcile_after_panic(STATE, True)
    elif panic_fn is execution.panic:
        execution.reconcile_after_panic(STATE, False)


def _scheduled_followups(panic_fn, delays):
    def run():
        waited = 0
        for d in delays:
            time.sleep(max(0, d - waited))
            waited = d
            _panic_followup(panic_fn, quiet_if_empty=True)
    threading.Thread(target=run, name='stop-all-followups', daemon=True).start()


def _run_panic(panic_fn, set_manual=False, followup_delays=()):
    """Returns (closed_symbols, ran_under_lock). panic_fn(STATE) = execution.panic / execution.live_panic.
    1. set_manual: the mode goes to MANUAL FIRST (needs only _MODE_GEN_LOCK, never trades.LOCK) so no new entry starts.
    2. trades.LOCK with a bounded wait. Acquired -> the old behaviour (close under the lock, save, release).
    3. Not acquired (the cycle thread holds it, e.g. in a slow exchange call) -> close WITHOUT it: every close is a reduceOnly MARKET
       with a fresh position read + verify-flat (T0.5), so it is safe next to the cycle thread's own close of the same position (the
       second one sees flat / is rejected as reduceOnly); a daemon thread then waits for the lock and sweeps once more, to catch an
       entry that was in flight while we ran, and alerts if it finds anything."""
    if set_manual:
        _set_mode('MANUAL')
    if followup_delays:
        _scheduled_followups(panic_fn, followup_delays)
    if trades.LOCK.acquire(timeout=PANIC_LOCK_WAIT_S):
        try:
            with execution.deferred_reconcile():          # the post-close reconcile takes trades.LOCK (plain Lock): it runs AFTER the release below
                closed = panic_fn(STATE)
            _safe_save()
        finally:
            trades.LOCK.release()
        _after_panic_reconcile(panic_fn)
        return closed, True
    log.warning('panic: trades.LOCK still held after %.1fs - closing WITHOUT it, follow-up sweep scheduled', PANIC_LOCK_WAIT_S)
    try:
        with execution.deferred_reconcile():              # the follow-up sweep reconciles once it holds the lock
            closed = panic_fn(STATE)
    finally:                      # the sweep must run even if the lock-free pass raised half-way
        threading.Thread(target=_panic_followup, args=(panic_fn,), name='panic-followup', daemon=True).start()
    return closed, False


def _panic_followup(panic_fn, quiet_if_empty=False):
    try:
        with trades.LOCK:
            with execution.deferred_reconcile():
                closed = panic_fn(STATE)
            _safe_save()
        _after_panic_reconcile(panic_fn)
        extra = execution.panic_report_lines(closed) if panic_fn is execution.live_panic else []
        if closed:
            telegram.send(f"🛑 فحص المتابعة بعد /panic راجع {len(closed)} صفقة تانية: {', '.join(closed)} - راجع /orders للتأكد إنها اتقفلت")
        if extra and (closed or not quiet_if_empty or any('🚨' in x for x in extra)):
            telegram.send('\n'.join(extra))
    except Exception as e:  # noqa: BLE001
        log.exception('panic follow-up sweep failed: %s', e)
        telegram.send(f'⚠️ فحص المتابعة بعد /panic فشل: {html.escape(str(e)[:200])} - راجع /orders فوراً')


_CYCLE_RUNNING = {'v': False}


def _cmd_restore(m):
    """/restore as a REPLY to a backup .tar.gz. Step 1 only validates and asks for confirmation; nothing
    on disk or in memory changes until the owner taps the confirm button (_restore_confirm)."""
    if not config.RESTORE_VIA_TELEGRAM:
        telegram.send(RESTORE_DISABLED_TEXT)
        return
    doc = ((m.get('reply_to_message') or {}).get('document')) or {}
    if not doc.get('file_id'):
        telegram.send('ردّ بـ /restore على ملف النسخة الاحتياطية (smartbot_backup_*.tar.gz).')
        return
    with trades.LOCK:
        busy = _open_exchange_positions()
    if busy:
        telegram.send(f"⛔ مش هينفع استرجاع وفيه صفقات مفتوحة على البورصة: {', '.join(busy)}")
        return
    data = telegram.download_file(doc['file_id'], backup.MAX_RESTORE_BYTES)
    if data is None:
        telegram.send('⚠️ مقدرتش أنزّل الملف (الحد 20MB للبوت) - جرّب تاني أو استخدم tools/restore_backup.py.')
        return
    tmp = tempfile.mkdtemp(prefix='smartbot_rs_')
    try:
        path = os.path.join(tmp, 'backup.tar.gz')
        with open(path, 'wb') as f:
            f.write(data)
        manifest, files = backup.read_archive(path)
    except backup.BackupError as e:
        telegram.send(f'⛔ الملف ده مش نسخة احتياطية سليمة: {html.escape(str(e))}')
        return
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if manifest['kind'] != 'main':
        telegram.send('⛔ ده ملف بيانات بحث - الاسترجاع من تليجرام للنسخة الرئيسية بس (استخدم tools/restore_backup.py).')
        return
    now = trades.utcnow()
    _RESTORE_PENDING.clear()  # only the latest /restore can be confirmed
    token = _secrets.token_hex(4)
    _RESTORE_PENDING[token] = {'manifest': manifest, 'files': files, 'at': now}
    telegram.send('⚠️ <b>استرجاع نسخة احتياطية</b>\n' + backup.describe(manifest, files) +
                  '\nهيستبدل state.json والموديلات والجورنال الحاليين (بعد حفظ نسخة قبل الاسترجاع)، '
                  'والوضع هيرجع MANUAL. الموديلات الجديدة بتشتغل بعد إعادة التشغيل الجاية.\nتأكيد؟',
                  reply_markup={'inline_keyboard': [[
                      {'text': '✅ استرجع', 'callback_data': f'restore_confirm:yes|{token}'},
                      {'text': '❌ إلغاء', 'callback_data': f'restore_confirm:no|{token}'}]]})


def _restore_confirm(cq_id, mid, sid):
    """Step 2 of /restore (owner-gated by handle_callback). Re-checks everything at tap time."""
    if not config.RESTORE_VIA_TELEGRAM:
        telegram.answer_callback(cq_id, 'مقفول', show_alert=True)
        telegram.edit_message(mid, RESTORE_DISABLED_TEXT, reply_markup=None)
        return
    answer, _, token = sid.partition('|')
    pending = _RESTORE_PENDING.pop(token, None)
    if answer != 'yes':
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, 'تم الإلغاء - مفيش حاجة اتغيرت.', reply_markup=None)
        return
    if pending is None or trades.utcnow() - pending['at'] > RESTORE_PENDING_TTL:
        telegram.answer_callback(cq_id, 'انتهت المهلة', show_alert=True)
        telegram.edit_message(mid, 'انتهت مهلة التأكيد - ابعت /restore تاني.', reply_markup=None)
        return
    pre = None
    try:
        with trades.LOCK:
            busy = _open_exchange_positions()
            if busy:
                text = f"⛔ مش هينفع استرجاع وفيه صفقات مفتوحة على البورصة: {', '.join(busy)}"
            elif _CYCLE_RUNNING['v']:
                text = '⏳ فيه دورة شغالة دلوقتي - ابعت /restore تاني بعد ما تخلص.'
            else:
                files = dict(pending['files'])
                st = json.loads(files['state.json'].decode('utf-8'))
                st['mode'] = 'MANUAL'  # on disk too: a crash right after the restore must not resume the backup's AUTO
                for k in ('_last_shutdown_at', '_last_shutdown_reason'):
                    st.pop(k, None)
                files['state.json'] = json.dumps(st, indent=1).encode('utf-8')
                pre = backup.apply_restore(pending['manifest'], files, config.DATA_DIR, trades.utcnow())
                fresh = trades.load()
                STATE.clear()
                STATE.update(fresh)
                for k in ('_last_shutdown_at', '_last_shutdown_reason'):
                    STATE.pop(k, None)
                _set_mode('MANUAL')
                _safe_save()
                text = (f"✅ اتسترجعت النسخة: {len(STATE['open'])} مفتوحة، {len(STATE['closed'])} مقفولة. "
                        f"الوضع MANUAL. النسخة القديمة محفوظة في {os.path.basename(pre)}. "
                        f"راجع /status، وأعد تشغيل البوت علشان الموديلات المسترجعة تشتغل.")
        telegram.answer_callback(cq_id, 'تم')
    except Exception as e:
        log.exception('restore failed: %s', e)
        telegram.answer_callback(cq_id, 'فشل', show_alert=True)
        rolled = False
        if pre:
            try:  # put the pre-restore files back on disk; in-memory STATE was never replaced before load() succeeded
                for root, _, names in os.walk(pre):
                    for n in names:
                        rel = os.path.relpath(os.path.join(root, n), pre)
                        shutil.copy2(os.path.join(root, n), os.path.join(config.DATA_DIR, rel))
                rolled = True
            except Exception as e2:
                log.exception('restore rollback failed: %s', e2)
        text = f"⚠️ فشل الاسترجاع ({e.__class__.__name__})" + (' - رجّعنا الملفات القديمة.' if rolled else ' - راجع الملفات يدوي.')
    telegram.edit_message(mid, text, reply_markup=None)


IMPORT_PENDING_TTL = timedelta(minutes=10)
_IMPORT_PENDING = {}  # token -> {'pkg', 'at'}; in memory only, the latest /import_model


IMPORT_NEED_FILE_TEXT = 'ردّ بـ /import_model على ملف الموديل: fut_challenger_*.tar.gz (موديل الفيوتشرز) أو package.tar.gz (الباكدج الشهري للسبوت - حوّله للبوت الأول، وبعدين ردّ على الملف المحوّل).'
IMPORT_DOWNLOAD_FAILED_TEXT = '⚠️ مقدرتش أنزّل الملف (الحد 20MB للبوت).'
IMPORT_CANCEL_TEXT = 'تم الإلغاء - مفيش حاجة اتغيرت.'
IMPORT_EXPIRED_TEXT = 'انتهت مهلة التأكيد - ابعت /import_model تاني.'


def _sendlog_text(args):
    """/sendlog [text] [N] (owner only, read-only): the last N (default 15, max 60) rows of what the bot SENT to Telegram, optionally only rows mentioning `text` (a symbol or a trade id).
    Shows whether Telegram accepted each message (ok) - the evidence when a message seems to be missing."""
    is_num = lambda a: a.isascii() and a.isdigit()  # noqa: E731
    num = next((a for a in args if is_num(a)), None)
    needle = next((a for a in args if not is_num(a)), None)
    n = min(60, int(num)) if num and int(num) > 0 else 15
    rows = telegram.recent_sent(n, needle)
    if not rows:
        return '📜 سجل الإرسال فاضي' + (f' لـ «{html.escape(needle)}»' if needle else '') + ' (أو TELEGRAM_SEND_LOG مقفول).'
    out = [f'📜 <b>آخر {len(rows)} رسالة</b>' + (f' عن «{html.escape(needle)}»' if needle else '')]
    for r in rows:
        mark = 'مكتوم-بقرار' if r.get('suppressed') else ('✅' if r.get('ok') else '❌ Telegram رفضها')
        out.append(f"{html.escape(str(r.get('t', '?')))} {mark} {html.escape(str(r.get('line', '')))[:120]}")
    return '\n'.join(out)


def _import_describe(pkg, name=None):
    meta, wf = pkg['meta'], pkg['wf']
    s = wf.get('summary') or {}
    def q(v, f):
        try:
            return '؟' if v is None else f.format(v)
        except (TypeError, ValueError):
            return '؟'
    esc = lambda v: html.escape(str(v))  # noqa: E731  (package-controlled text goes into an HTML-mode message)
    return (f"الاسم: {esc(name or CP.model_id(meta))}\nاتدرّب: {esc(meta.get('trained_at'))}\nفترة البيانات: {esc(meta.get('data_window'))}\n"
            f"Walk-forward (سيولة +10M$): n={q(s.get('n'), '{}')} | متوسط R {q(s.get('mean_R'), '{:+.3f}')} (SE {q(s.get('se_R'), '{:.3f}')}) | "
            f"أقصى سحب {q(s.get('max_dd_realised_pct'), '{:+.1f}')}% (MTM {q(s.get('max_dd_mtm_pct'), '{:+.1f}')}%)\n"
            f"العتبات: L {q(meta.get('thr_L'), '{:.4f}')} / S {q(meta.get('thr_S'), '{:.4f}')} | عدد المميزات: {len(meta.get('features') or [])}")


def _is_spot_package(data):
    """True when `data` is a gzip tar whose manifest.json says kind = spot-challenger (a cheap sniff: verify_package does the real, strict check). Never raises."""
    import io
    import tarfile
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tf:
            m = tf.getmember('manifest.json')
            if not m.isreg() or m.size > 1024 * 1024:
                return False
            return json.loads(tf.extractfile(m).read()).get('kind') == SP.KIND
    except Exception:  # noqa: BLE001
        return False


_CAPTION_SHA = re.compile(r'sha256\s+([0-9a-f]{64})\b', re.I)


def _caption_sha256(m):
    """The sha256 the trainer put in the document's caption (None when there is none). Works on a forwarded document: a forward keeps the caption."""
    cap = ((m.get('reply_to_message') or {}).get('caption')) or ''
    hit = _CAPTION_SHA.search(str(cap))
    return hit.group(1).lower() if hit else None


def _cmd_import_model(m):
    """/import_model as a REPLY to a futures-challenger package. Step 1 only validates and asks for confirmation; nothing is registered until
    the owner taps the button. The model is registered as a CHALLENGER only (shadow: never trades, never sends a signal, never champion)."""
    doc = ((m.get('reply_to_message') or {}).get('document')) or {}
    if not doc.get('file_id'):
        telegram.send(IMPORT_NEED_FILE_TEXT)
        return
    data = telegram.download_file(doc['file_id'], CP.MAX_PACKAGE_BYTES)
    if data is None:
        telegram.send(IMPORT_DOWNLOAD_FAILED_TEXT)
        return
    kind = 'futures'
    try:
        pkg = CP.read_package(data)
        entry = CP.entry_from_package(pkg)
    except CP.PackageError as e_fut:
        # T1.5b (option B): the MONTHLY SPOT retrain package (spot_pack, kind spot-challenger) arrives the same way - the trainer posts it to the owner's chat, the owner replies /import_model.
        # No bucket credential on the bot. The same two-step confirm, the same shadow-only registration.
        if not _is_spot_package(data):                  # not a spot package either: the futures reason, exactly as before
            telegram.send(f'⛔ الملف ده مش حزمة موديل سليمة: {html.escape(str(e_fut))}')
            return
        want = _caption_sha256(m)                       # the trainer's caption ("<version>\nsha256 <hex>") survives a FORWARD: the downloaded bytes must match it
        if want and SP.sha(data) != want:
            telegram.send('⛔ الملف اللي نزلته مش مطابق للـ sha256 اللي في تعليق الرسالة (اتبدّل أو اتقطع) - مش هسجّله.')
            return
        try:
            pkg = SP.verify_package(data)
            entry = SP.entry_fields(pkg)
            kind = 'spot'
        except SP.PackError as e_spot:
            telegram.send(f'⛔ حزمة السبوت مش سليمة: {html.escape(str(e_spot))}')
            return
        if list(pkg['meta']['features']) != list(MODEL.features):
            telegram.send('⛔ قائمة المميزات في الحزمة مختلفة عن الموديل الحالي (train/serve skew) - مش هسجّلها.')
            return
    _IMPORT_PENDING.clear()  # only the latest /import_model can be confirmed
    token = _secrets.token_hex(4)
    _IMPORT_PENDING[token] = {'pkg': pkg, 'entry': entry, 'at': trades.utcnow()}
    telegram.send('🧪 <b>موديل مرشّح (Challenger) جديد</b>' + (' (سبوت - إعادة التدريب الشهرية)' if kind == 'spot' else '') + '\n' + _import_describe(pkg, entry['id'] if kind == 'spot' else None) +
                  '\nهيتسجل في الظل بس: مش بيتداول ولا بيبعت إشارات ومش بيبقى الموديل الأساسي. التأكيد؟',
                  reply_markup={'inline_keyboard': [[
                      {'text': '✅ سجّل', 'callback_data': f'import_confirm:yes|{token}'},
                      {'text': '❌ إلغاء', 'callback_data': f'import_confirm:no|{token}'}]]})


def _import_confirm(cq_id, mid, sid):
    """Step 2 of /import_model (owner-gated by handle_callback)."""
    answer, _, token = sid.partition('|')
    pending = _IMPORT_PENDING.pop(token, None)
    if answer != 'yes':
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, IMPORT_CANCEL_TEXT, reply_markup=None)
        return
    if pending is None or trades.utcnow() - pending['at'] > IMPORT_PENDING_TTL:
        telegram.answer_callback(cq_id, 'انتهت المهلة', show_alert=True)
        telegram.edit_message(mid, IMPORT_EXPIRED_TEXT, reply_markup=None)
        return
    tmp = tempfile.mkdtemp(prefix='smartbot_im_')
    try:
        import shadow
        CP.write_artifacts(pending['pkg'], tmp)
        CP.validate_models_in_child(tmp, len(pending['pkg']['meta']['features']))       # the live process never parses an unchecked model first
        rid = shadow.get_runner().registry.register(pending['entry'], artifacts=tmp)    # the runner's own registry object: it sees the new challenger at once
        telegram.answer_callback(cq_id, 'تم')
        text = f'✅ اتسجل كمرشّح في الظل: {rid}' + ('' if config.SHADOW_ENABLED else '\n(الظل مقفول SHADOW_ENABLED - هيشتغل لما يتفتح)')
    except Exception as e:  # noqa: BLE001  (RegistryError: 4th challenger, duplicate id, bad meta ...)
        telegram.answer_callback(cq_id, 'مرفوض', show_alert=True)
        text = f'⛔ التسجيل اتمنع: {html.escape(str(e)[:300])}'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    telegram.edit_message(mid, text, reply_markup=None)


# ---------------------------------------------------------------------------------------------------------------- T1.4a: /promote, /rollback_model
# The owner's commands only WRITE a request (promotion.request). The switch itself runs in the CYCLE thread at the start of a cycle (_sync_model),
# never mid-cycle, never from the command thread; open trades are never read or written by any of it.
_PROMOTE_PENDING = {}             # token -> {'rid', 'short', 'at'}; in memory only (a restart cancels an unconfirmed /promote)
_MODEL_SYNC_LOCK = threading.Lock()
_PROMO_ALERTED = set()            # one alert per problem per process (the sync runs every cycle)
_DEFAULT_FEATURES = list(MODEL.features)
_ACTIVE_MODEL_ID = None           # registry id of the promoted model the bot trades now (None = the default /data/models-or-bundled model)
_MODEL_LOADER = lambda d: Model(dir_=d)    # noqa: E731  (tests and the G2 sim swap it)

PROMOTE_UNKNOWN_TEXT = 'مفيش مرشّح بالاسم ده. استخدم /promote من غير اسم لعرض المرشّحين.'
PROMOTE_NO_CHAMPION_TEXT = 'مفيش موديل أساسي متسجّل في الريجستري (الظل لسه ما اشتغلش).'
PROMOTE_CANCEL_TEXT = 'تم الإلغاء - مفيش حاجة اتغيرت.'
PROMOTE_EXPIRED_TEXT = 'انتهت مهلة التأكيد - ابعت /promote <الاسم> تاني.'
PROMOTE_OFF_TEXT = 'الترقية مقفولة (MODEL_PROMOTION=off) - مفيش حاجة اتغيرت.'
PROMOTE_PENDING_TEXT = 'في طلب تبديل معلّق لسه ما اتطبقش - استنى دورة الساعة الجاية.'
ROLLBACK_NONE_TEXT = 'مفيش موديل سابق للرجوع له (مفيش ترقية حصلت).'


def _promo_registry():
    import shadow
    return shadow.get_runner().registry


def _cmd_retire_model(m):
    """A52: /retire_model <id> [confirm] - stops a SHADOW challenger's book (registry status 'retired': the runner no longer scores it; its saved shadow data stays on disk).
    Owner only, two steps, never the champion, never touches live trading, positions, SL or risk."""
    parts = (m.get('text') or '').split()
    if len(parts) < 2:
        telegram.send('الاستخدام: /retire_model <الاسم> ثم /retire_model <الاسم> confirm (بيوقّف كتاب الظل بس، مش التداول الحقيقي)')
        return
    rid = parts[1]
    try:
        reg = _promo_registry()
        e = reg.get(rid)
    except Exception as ex:  # noqa: BLE001
        telegram.send(f'السجل مش متاح: {html.escape(ex.__class__.__name__)}')
        return
    if e is None or e.get('status') not in ('challenger', 'suspended'):
        telegram.send(f"{html.escape(rid)}: مش مرشّح ظل شغّال (الموجود: " + (html.escape(str(e['status'])) if e else 'مفيش') + '). الموديل النشط مبيتوقفش من هنا.')
        return
    if len(parts) < 3 or parts[2].lower() != 'confirm':
        telegram.send(f"هتوقّف كتاب الظل {html.escape(rid)} (التداول الحقيقي مش متأثر، والبيانات المحفوظة تفضل). للتأكيد: /retire_model {html.escape(rid)} confirm")
        return
    try:
        reg.set_status(rid, 'retired', by='human')
    except Exception as ex:  # noqa: BLE001
        telegram.send(f'فشل الإيقاف: {html.escape(ex.__class__.__name__)}')
        return
    log.info('shadow book %s retired by the owner (/retire_model)', rid)
    telegram.send(f"✅ {html.escape(rid)} اتوقّف (retired). مش هيتحسب من الدورة الجاية. البيانات المحفوظة موجودة.")


def _promotion_facts():
    """What the promotion minimums need from the live bot (read-only; the network is touched only by live_risk_check's balance call, the same one /mode uses)."""
    now = trades.utcnow()
    with trades.LOCK:
        in_flight = sum(1 for s in STATE['open'] if s.get('exec_status') == 'entering' or s.get('live_status') == 'entering')
        paused = bool(STATE.get('paused'))
    stop, reason = None, None
    try:
        risk = execution.live_risk_check(STATE)
        stop = bool(risk.get('force_manual') or risk.get('daily_loss_blocked') or risk.get('rolling_alert'))      # A82: a bad rolling R still counts for /promote even when GUARDS_ALERT_ONLY makes the hourly guard alert-only
        reason = risk.get('force_manual_reason') or risk.get('daily_loss_reason') or risk.get('rolling_alert')
    except Exception as e:  # noqa: BLE001
        log.warning('promotion: safety-stop check failed (%s)', e.__class__.__name__)
    return dict(now=now, in_flight=in_flight, paused=paused, stop_active=stop, stop_reason=reason, live_version=MODEL.model_version)


def _promotion_eval(rid):
    """(cmp, ev, champion_entry, challenger_entry) or (None, None, None, text-of-the-problem)."""
    import promotion
    import shadow_report
    reg = _promo_registry()
    ce, he = reg.champion(), reg.get(rid)
    if ce is None:
        return None, None, None, PROMOTE_NO_CHAMPION_TEXT
    if he is None or he['status'] not in ('challenger', 'suspended'):
        return None, None, None, PROMOTE_UNKNOWN_TEXT
    root = os.path.join(config.DATA_DIR, 'shadow')
    cmp = promotion.compare(shadow_report._load(root, shadow_report.CHAMPION), shadow_report._load(root, rid), promotion.last_applied_at())
    return cmp, promotion.evaluate(cmp, ce, he, _promotion_facts()), ce, he


def _promo_challenger_ids():
    """A40: ids of the registry's spot/futures challengers (read-only)."""
    return [e['id'] for e in _promo_registry().challengers() if not e.get('members')]


def _promotion_eval_light(rid):
    """A40: promotion.evaluate() for the ready notice WITHOUT the live facts (no balance call, no trades.LOCK): only the model gates are read
    (promote_notice.READY_GATES); the momentary gates 8/12 are re-checked by /promote when Ahmed acts. ev or None."""
    import promotion
    import shadow_report
    reg = _promo_registry()
    ce, he = reg.champion(), reg.get(rid)
    if ce is None or he is None or he['status'] != 'challenger':
        return None
    root = os.path.join(config.DATA_DIR, 'shadow')
    cmp = promotion.compare(shadow_report._load(root, shadow_report.CHAMPION), shadow_report._load(root, rid), promotion.last_applied_at())
    facts = dict(now=trades.utcnow(), in_flight=0, paused=False, stop_active=False, stop_reason=None, live_version=MODEL.model_version)
    return promotion.evaluate(cmp, ce, he, facts)


def _live_journal_info():
    """INFO for the /promote table: mean live_realized_R (real commissions) of closed live trades whose PnL came from the Binance journal. Read-only."""
    try:
        with trades.LOCK:
            rs = [s['live_realized_R'] for s in STATE['closed'] if s.get('live_status') == 'closed' and s.get('live_realized_R') is not None
                  and s.get('live_pnl_source') == 'binance']
        return dict(n=len(rs), mean=(sum(rs) / len(rs)) if rs else None)
    except Exception:  # noqa: BLE001
        return None


def _cmd_promote(m):
    import promotion
    parts = (m.get('text') or '').split()
    if len(parts) < 2:
        reg = _promo_registry()
        ptr, _ = promotion.load_pointer()
        lines = ['🔁 <b>الترقية</b>', f"الموديل النشط: {ptr['active'] or 'الافتراضي'} | السابق: {ptr['previous'] or '-'}", 'المرشّحين:']
        for e in reg.challengers():
            if e.get('members'):
                continue                                   # A65: a seed committee is never promoted
            cmp, ev, _, _ = _promotion_eval(e['id'])
            lines.append(f"• {html.escape(e['id'])} ({e.get('feed', 'spot')}) - " + (f"{len(ev['unmet'])} شرط مش متحقق" if ev else 'مفيش بيانات'))
        if len(lines) == 3:
            lines.append('مفيش مرشّحين.')
        lines.append('/promote <الاسم> للمقارنة والترقية - /rollback_model للرجوع للموديل السابق')
        telegram.send_long('\n'.join(lines))
        return
    cmp, ev, ce, he = _promotion_eval(parts[1])
    if cmp is None:
        telegram.send(he)
        return
    text = promotion.table_text(cmp, ev, ce, he, config.MODEL_PROMOTION, journal=_live_journal_info())
    if not (config.MODEL_PROMOTION and ev['ok']):
        telegram.send_long(text)
        return
    token = _secrets.token_hex(4)
    _PROMOTE_PENDING.clear()                   # only the latest /promote can be confirmed
    _PROMOTE_PENDING[token] = {'rid': he['id'], 'at': trades.utcnow()}
    telegram.send(text + f"\nتأكيد 1 من 2: عايز ترقّي {html.escape(he['id'])} لدخول الصفقات الحقيقية؟",
                  reply_markup={'inline_keyboard': [[{'text': '✅ كمّل (1/2)', 'callback_data': f'promote1:yes|{token}'},
                                                     {'text': '❌ إلغاء', 'callback_data': f'promote1:no|{token}'}]]})


def _promote_short(entry):
    import hashlib
    return hashlib.sha1(f"{entry['id']}|{entry.get('trained_at')}".encode()).hexdigest()[:6]


def _promote_token(sid, parts=2):
    import promotion
    bits = sid.split('|')
    answer, token = bits[0], (bits[1] if len(bits) > 1 else '')
    pend = _PROMOTE_PENDING.get(token)
    if pend is not None and (trades.utcnow() - pend['at']).total_seconds() > promotion.MINIMUMS['token_ttl_s']:
        _PROMOTE_PENDING.pop(token, None)
        pend = None
    return answer, token, pend, bits[2] if len(bits) > 2 else ''


def _promote_step1(cq_id, mid, sid):
    import promotion
    answer, token, pend, _ = _promote_token(sid)
    if answer != 'yes':
        _PROMOTE_PENDING.pop(token, None)
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, PROMOTE_CANCEL_TEXT, reply_markup=None)
        return
    if pend is None:
        telegram.answer_callback(cq_id, 'انتهت المهلة', show_alert=True)
        telegram.edit_message(mid, PROMOTE_EXPIRED_TEXT, reply_markup=None)
        return
    cmp, ev, ce, he = _promotion_eval(pend['rid'])
    if cmp is None or not ev['ok'] or not config.MODEL_PROMOTION:
        _PROMOTE_PENDING.pop(token, None)
        telegram.answer_callback(cq_id, 'مرفوض', show_alert=True)
        telegram.edit_message(mid, PROMOTE_OFF_TEXT if not config.MODEL_PROMOTION else (he if cmp is None else
                              '⛔ الترقية اتمنعت (الشروط اتغيرت): ' + ', '.join(str(n) for n in ev['unmet'])), reply_markup=None)
        return
    short = _promote_short(he)
    pend['at'] = trades.utcnow()
    telegram.answer_callback(cq_id, 'تمام')
    telegram.edit_message(mid, f"⚠️ تأكيد أخير (2/2): ترقية {html.escape(he['id'])} (رمز {short}). هتتطبق من دورة الساعة الجاية. "
                               f"الصفقات المفتوحة ما بتتلمسش، والرجوع بـ /rollback_model.",
                          reply_markup={'inline_keyboard': [[{'text': f'✅ رقّي {short}', 'callback_data': f'promote2:yes|{token}|{short}'},
                                                             {'text': '❌ إلغاء', 'callback_data': f'promote2:no|{token}|{short}'}]]})


def _promote_step2(cq_id, mid, sid):
    import promotion
    answer, token, pend, short = _promote_token(sid)
    _PROMOTE_PENDING.pop(token, None)
    if answer != 'yes':
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, PROMOTE_CANCEL_TEXT, reply_markup=None)
        return
    if pend is None:
        telegram.answer_callback(cq_id, 'انتهت المهلة', show_alert=True)
        telegram.edit_message(mid, PROMOTE_EXPIRED_TEXT, reply_markup=None)
        return
    cmp, ev, ce, he = _promotion_eval(pend['rid'])
    if cmp is None or not config.MODEL_PROMOTION or not ev['ok'] or short != _promote_short(he):
        telegram.answer_callback(cq_id, 'مرفوض', show_alert=True)
        telegram.edit_message(mid, PROMOTE_OFF_TEXT if not config.MODEL_PROMOTION else (he if cmp is None else
                              '⛔ الترقية اتمنعت (الشروط اتغيرت): ' + ', '.join(str(n) for n in ev['unmet'])), reply_markup=None)
        return
    try:
        promotion.request('promote', he['id'], by='owner', from_id=ce['id'])
    except promotion.PromotionError:
        telegram.answer_callback(cq_id, 'في طلب معلّق', show_alert=True)
        telegram.edit_message(mid, PROMOTE_PENDING_TEXT, reply_markup=None)
        return
    log.warning('promotion: owner requested promote %s (champion %s)', he['id'], ce['id'])
    telegram.answer_callback(cq_id, 'تم')
    telegram.edit_message(mid, f"✅ اتسجّل طلب الترقية: {html.escape(he['id'])}. هيتطبق من بداية دورة الساعة الجاية (لو لسه صالح خلال ساعتين). الرجوع: /rollback_model",
                          reply_markup=None)


def _cmd_rollback_model(m):
    import promotion
    ptr, _ = promotion.load_pointer()
    if not ptr.get('previous'):
        telegram.send(ROLLBACK_NONE_TEXT)
        return
    try:
        promotion.request('rollback', ptr['previous'], by='owner', from_id=ptr.get('active'))
    except promotion.PromotionError as e:
        telegram.send(PROMOTE_PENDING_TEXT if str(e) == 'pending' else ROLLBACK_NONE_TEXT)
        return
    log.warning('promotion: owner requested rollback to %s', ptr['previous'])
    telegram.send(f"↩️ اتسجّل طلب الرجوع للموديل السابق: {html.escape(str(ptr['previous']))}. هيتطبق من بداية دورة الساعة الجاية.")


def _sync_model():
    """Cycle thread (and once in main() before the first cycle). 1) apply a pending switch request; 2) make sure the model in memory is the one the pointer
    names (after a restart); 3) announce every switch record exactly once. Never raises."""
    global MODEL, _ACTIVE_MODEL_ID
    import promotion
    with _MODEL_SYNC_LOCK:
        try:
            reg = _promo_registry()
            known = set(_DEFAULT_FEATURES) | set(F.XS_FEATURES)
            res = promotion.apply_pending(reg, _MODEL_LOADER, dict(dir=MODEL.dir, version=MODEL.model_version), known, trades.utcnow())
            if res['status'] == 'applied':
                MODEL, _ACTIVE_MODEL_ID = res['model'], res['record']['to']
                log.warning('promotion: model switched %s -> %s (%s)', res['record']['frm'], res['record']['to'], res['record']['op'])
            ptr, warn = promotion.load_pointer()
            if warn == 'corrupt' and 'corrupt' not in _PROMO_ALERTED:
                _PROMO_ALERTED.add('corrupt')
                telegram.send('⚠️ ملف الموديل النشط (active_model.json) تالف ومش مقروء - البوت بيتداول بالموديل الافتراضي. راجع /promote.')
            if ptr['active'] and ptr['active'] != _ACTIVE_MODEL_ID:
                try:
                    m = _MODEL_LOADER(reg.model_dir(ptr['active']))
                    why = promotion._smoke(m, set(_DEFAULT_FEATURES) | set(F.XS_FEATURES))
                    if why:
                        raise ValueError(why)
                    MODEL, _ACTIVE_MODEL_ID = m, ptr['active']
                except Exception as e:  # noqa: BLE001
                    log.warning('promotion: the active model %s failed to load (%s)', ptr['active'], e.__class__.__name__)
                    if ('load', ptr['active']) not in _PROMO_ALERTED:
                        _PROMO_ALERTED.add(('load', ptr['active']))
                        telegram.send(f"⚠️ الموديل النشط {html.escape(str(ptr['active']))} فشل تحميله - البوت بيتداول بالموديل الافتراضي لحد ما تتصلّح (/rollback_model).")
            for rec in promotion.unannounced():
                if promotion.mark_announced(rec):                 # persisted BEFORE the send: a restart never repeats it
                    telegram.send(promotion.switch_text(rec))
        except Exception as e:  # noqa: BLE001
            log.warning('promotion: sync failed (%s) - the current model keeps trading', e.__class__.__name__)


def expire_pending():
    """Pending signals the user never answered within ENTRY_WINDOW_HOURS: mark expired, remove
    their buttons. They stay in STATE['open'], still tracked silently by the bot layer."""
    now = trades.utcnow()
    with trades.LOCK:
        changed = False
        for sig in STATE['open']:
            if trades.status(sig) == 'pending' and now >= datetime.fromisoformat(sig['entry_deadline']):
                sig['user_status'] = 'expired'
                base = sig.get('message_text') or ''
                text = base + '\n\n⌛ الإشارة دي خلصت (عدّى وقت الدخول)'
                _edit_or_retry_later(sig, text, None)
                changed = True
        if changed:
            _safe_save()


def run_exchange_maintenance():
    """Everything that needs ONLY the exchange (fapi) and the saved state - never market data (spot klines):
    account sync, testnet reconcile, live reconcile + risk check. T0.4e: run_cycle calls it FIRST, before any
    market-data call, so a spot rate-limit/outage can never delay finalizing a closed position (live BTCUSDT-
    2026111200 sat 'open' on a flat exchange for the whole stuck 12:00 cycle), and again after step 1 for closes
    caused by bot-layer events. Same thread as the cycle, so nothing here races an entry or a bot-event close."""
    # 1.6) Binance account sync (read-only, phase 1 of 3): reconcile real futures positions
    # against open signals (auto-take/auto-close with real fills) - never allowed to affect the
    # signal loop below, even though sync() already guards itself too.
    try:
        account_sync.sync(STATE)
        # AUDIT v3 / Layer 6: sync() already acquires+releases trades.LOCK internally for its own
        # mutations, but this save call itself used to run AFTER that release, unguarded - the
        # Telegram command thread could be mid-mutation (holding the lock for its own button
        # handling) at the exact moment this save serializes STATE, racing the two. Wrapping just
        # the save in its own lock acquisition closes that window; it's a separate, later
        # acquisition, not nested inside sync()'s own, so there's no deadlock risk.
        with trades.LOCK:
            _safe_save()
    except Exception as e:
        log.warning('account sync failed: %s', e)

    # 1.7) Testnet order-execution reconciliation (phase 2 of 3): restores a missing SL, cleans
    # up orphan orders, finalizes any testnet position that closed since the last cycle - never
    # allowed to affect the signal loop, even though reconcile() already guards itself too.
    try:
        execution.reconcile(STATE)
        with trades.LOCK:  # AUDIT v3 / Layer 6: same reasoning as the account-sync save above
            _safe_save()
    except Exception as e:
        log.warning('testnet execution reconcile failed: %s', e)

    # Phase 3: live order-execution reconciliation, plus the risk limits that can force the mode
    # back to MANUAL (EQUITY_STOP_PCT, rolling avg R) - checked once per cycle regardless of the
    # current mode, since the forced-MANUAL safety net must apply even if nothing is executing
    # right now. Never closes an open position - only stops NEW ones.
    if execution.live_enabled():
        try:
            execution.live_reconcile(STATE)
            risk = execution.live_risk_check_cycle(STATE)
            if risk.get('balance_alert'):
                telegram.send(f"🚨 مقدرناش نقرا رصيد الحساب الحقيقي {risk['balance_fail_streak']} دورات ورا بعض - حد التوقف (equity stop) مش بيتفحص دلوقتي.{' الدخول الجديد متوقف لحد ما القراءة ترجع.' if config.LIVE_BALANCE_FAIL_BLOCK else ''} راجع الاتصال بـ Binance")
            if risk.get('balance_recovered'):
                telegram.send('✅ رصيد الحساب الحقيقي اتقرا تاني - فحص حد التوقف رجع شغال' + (' والدخول الجديد اتفتح' if config.LIVE_BALANCE_FAIL_BLOCK else ''))
            if risk['force_manual'] and STATE.get('mode') != 'MANUAL':
                _set_mode('MANUAL')
                telegram.send(f"🚨 اضطرينا نرجع وضع التنفيذ الحقيقي لـ MANUAL: {risk['force_manual_reason']}")
            if risk.get('rolling_alert'):          # A82 (GUARDS_ALERT_ONLY): the rolling-R guard only alerts
                _guard_alert('a2', f"🔔 تنبيه (تنبيه فقط): {risk['rolling_alert']}.\nمفيش رجوع تلقائي لـ MANUAL (GUARDS_ALERT_ONLY). القرار ليك: /mode.")
            with trades.LOCK:
                _safe_save()
        except Exception as e:
            log.warning('live execution reconcile/risk-check failed: %s', e)


def run_cycle():
    """Returns None for a healthy cycle, or a short reason string when the cycle was DEGRADED (no market data: a rate
    limit/outage, no universe) - T0.4f: the heartbeat reports that as a failure instead of a green ping."""
    try:
        _redispatch_pending_bot_events()
    except Exception as e:
        log.warning('re-dispatch of pending bot events failed: %s', e)
    _sync_model()          # T1.4a: a requested model switch (or rollback) is applied HERE, at the start of a cycle, never mid-cycle; never raises
    run_exchange_maintenance()
    expire_pending()
    _retry_pending_edits()
    _wait_for_fetch_window()
    if SHUTDOWN.is_set():
        return None          # SIGTERM during the wait: no universe refresh / fetch / new entries
    try:
        rows = refresh_universe()
    except Exception as e:
        rows = UNIVERSE['rows']          # stale beats nothing: a spot outage must not stop the rest of the cycle
        log.warning('universe refresh failed (%s) - %s', e, f'using the cached {len(rows)} coins' if rows else 'no cached universe, skipping signals')
        if not rows:
            return 'no universe (market data unavailable)'
    if _FEED_ONLY['shutdown']:
        return None                                                  # A45 review 2: SIGTERM during a feed fallback wait - no fetch, no new entries
    info = {r['symbol']: r for r in rows}
    open_syms = {o['symbol'] for o in STATE['open']}
    # TRAIN_SYMBOLS: fetched every cycle too (reference only, never a signal candidate) so the
    # live xs_* cross-sectional features can be ranked against the SAME population train.py uses,
    # instead of whatever happens to be in the scanned universe this cycle (a measured train/serve
    # skew - see features.cross_sectional_vs_reference).
    train_syms = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
    symbols = list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows] + list(open_syms) + train_syms))
    t0 = time.time()
    FETCH_STATE.update(aborted=False, reason=None)
    early = _early_timing()
    data = _fetch_market(symbols, wait_out=False) if early else _fetch_market(symbols)   # default: the old one-argument call
    _EARLY_ATTEMPT['on'] = False
    if early and FETCH_STATE['aborted'] and str(FETCH_STATE['reason'] or '').startswith('rate-limited'):
        # A38: the :01:15 fetch hit a 418/429 -> once more at :07 (FETCH_FALLBACK_SECOND), with the normal rules (one short Retry-After wait).
        # A ban still running at :07 is refused locally (no request is sent) and the cycle skips its signals exactly as before.
        FETCH_TIMING_STATS['fallback'] += 1
        delay = max(0.0, config.FETCH_FALLBACK_SECOND - time.time() % 3600)
        log.warning('early fetch cut short (%s) - retrying at :%02d in %.0fs', FETCH_STATE['reason'], config.FETCH_FALLBACK_SECOND // 60, delay)
        if delay > 0:
            SHUTDOWN.wait(delay)
        if SHUTDOWN.is_set():
            return None
        try:                               # A38 review: a universe refresh that was due and failed at :01:15 is tried again (no request when it is not due)
            rows2 = refresh_universe()
            if rows2 and rows2 is not rows:
                rows = rows2
                info = {r['symbol']: r for r in rows}
                symbols = list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows] + list(open_syms) + train_syms))
        except Exception as e:  # noqa: BLE001
            log.warning('universe refresh failed again at the :07 retry (%s) - keeping the cached %d coins', e, len(rows))
        FETCH_STATE.update(aborted=False, reason=None)
        data = _fetch_market(symbols)
        if not FETCH_STATE['aborted'] and 'BTCUSDT' in data:
            FETCH_TIMING_STATS['fallback_ok'] += 1
    elif early and not FETCH_STATE['aborted'] and 'BTCUSDT' in data:
        FETCH_TIMING_STATS['early_ok'] += 1
    elif _FEED_ONLY['on'] and not FETCH_STATE['aborted'] and 'BTCUSDT' in data:
        _FEED_ONLY['fetched'] = True                      # A45: counted as a feed hour at the end, only if no later path needed spot REST (review 6)
    if _FEED_ONLY['shutdown']:
        return None                                                  # A45 review 2
    if config.STATUS_EXPORT_BTC and 'BTCUSDT' in data:
        try:
            import btc_panel
            btc_panel.update(data['BTCUSDT'])                        # A50: the dashboard's BTC panel from the candles this cycle already has (no request)
        except Exception as e:  # noqa: BLE001
            log.warning('btc panel skipped (%s)', e.__class__.__name__)
    if FETCH_STATE['aborted'] or 'BTCUSDT' not in data:
        # T0.4e: no signals this cycle (no follow-up, no no_data_count, no new entries) - but the exchange
        # maintenance already ran above, so closes are still finalized and the SL/TP are still checked.
        log.error('market data unavailable (%s) - skipping signals this cycle',
                  FETCH_STATE['reason'] or 'no BTC data')
        return 'market data unavailable: ' + (FETCH_STATE['reason'] or 'no BTC data')
    btc = F.btc_frame(data['BTCUSDT'])
    last_closed = data['BTCUSDT'].time.iloc[-1]
    cycle_id = last_closed.strftime('%Y%m%d%H')

    # 1) follow up open signals (bot layer always; Telegram messages only for taken signals)
    # T0.9: the bot-layer events are only COLLECTED under trades.LOCK; the exchange calls they trigger (the T0.5 close ->
    # verify flat -> cancel, ~4+ REST calls per exit, each exposed to 429/ban back-off) run AFTER the lock is released, so the
    # Telegram command thread (/panic_live, /status, buttons) is never stuck behind a slow exchange.
    bot_events = []
    event_msgs = []                      # T2.dup: TP/SL/48h texts, sent after the end-of-loop save (see _queue_event_once)
    with trades.LOCK:
        still = []
        for sig in STATE['open']:
            df = data.get(sig['symbol'])
            if df is not None:
                sig['no_data_count'] = 0
                sig['last_known_close'] = float(df.close.iloc[-1])
                # T0.5b: a signal whose bot layer is already closed (remaining 0) only stays here while a real position is still
                # being managed; trades.update must NOT run on it again (it would re-evaluate SL/TP on later bars and re-emit events).
                for ev in (trades.update(sig, df) if sig['remaining'] > 0 else []):
                    if trades.status(sig) == 'taken':
                        _queue_event_once(sig, ev, event_msgs)
                        if ev['kind'] in ('tp1', 'tp2', 'tp3'):
                            tp_n = {'tp1': 1, 'tp2': 2, 'tp3': 3}[ev['kind']]
                            if trades.apply_plan_leg(sig, tp_n):
                                _report_plan_auto_close(sig, tp_n)
                        # re-checked: apply_plan_leg above may have just closed the user layer
                        # (plan fully realized at this level) - the bot-layer mirror below must
                        # not re-process an already-closed signal.
                        if ev['kind'] in BOT_EXIT_REASON and trades.status(sig) == 'taken':
                            _report_bot_auto_close(sig, ev, BOT_EXIT_REASON[ev['kind']])
                    bot_events.append((sig, ev))
                    _broadcast_event(sig, ev)                         # A15: the friends' channel (a queue put, never raises)
                    if ev['kind'] in ('sl', 'tp3', 'time') and (sig.get('live_status') == 'open' or sig.get('exec_status') == 'open'):
                        sig['bot_event_pending'] = ev['kind']       # persisted by the save below: a crash before the close is re-dispatched
                _check_48h_reminder(sig)
            else:
                # no klines for this symbol this cycle (delisted / unreachable): count consecutive
                # misses, and after NO_DATA_CYCLES in a row, force-close the bot layer at the last
                # known close instead of leaving a zombie signal open forever.
                sig['no_data_count'] = sig.get('no_data_count', 0) + 1
                if sig['no_data_count'] >= NO_DATA_CYCLES and sig['remaining'] > 0:
                    price = sig.get('last_known_close', sig['entry'])
                    r = trades.close_no_data(sig, price)
                    log.warning('%s: no data for %d consecutive cycles, force-closing bot layer at %.6g (R=%+.2f)',
                                sig['symbol'], sig['no_data_count'], price, r)
                    if trades.status(sig) == 'taken':
                        trades.auto_close_from_bot(sig, price, 'nodata')
                        d = trades.display_decimals(sig)
                        base = sig.get('message_text') or ''
                        text = base + (f"\n\n⚠️ مفيش بيانات لـ {sig.get('futures') or sig['symbol']} من "
                                       f"{sig['no_data_count']} ساعات (ممكن العملة شيلت). قفلنا الصفقة تلقائي عند "
                                       f"{trades.fmt(trades.display_price(sig, price), d)} | النتيجة {r:+.2f}R")
                        _edit_or_retry_later(sig, text, None)
            if sig['remaining'] <= 0 and trades.status(sig) == 'pending':
                # Finding A-2: layer A closed this signal (SL/TP3/48h/no-data) before the user
                # ever answered take/skip - there's no decision left to make, so resolve it to
                # 'expired' instead of leaving user_status stuck at 'pending' forever.
                trades.expire_unanswered(sig)
                d = trades.display_decimals(sig)
                base = sig.get('message_text') or ''
                outcome = BOT_CLOSE_OUTCOME_TEXT.get((sig.get('exit') or '').lower(), 'الصفقة اتقفلت')
                price = sig.get('last_known_close', sig['entry'])
                text = base + (f"\n\n{outcome} عند {trades.fmt(trades.display_price(sig, price), d)} | النتيجة {sig['realized_R']:+.2f}R "
                               f"(خلصت قبل ما ترد)")
                _edit_or_retry_later(sig, text, None)
            if sig['remaining'] > 0 or _exchange_active(sig):
                still.append(sig)       # T0.5b: a real position (live OR testnet) keeps the signal in STATE['open'] until it is finalized
            else:
                STATE['closed'].append(sig)
        STATE['open'] = still
        STATE['closed'] = STATE['closed'][-1000:]
        _safe_save()

    for _m in event_msgs:                # the marker is on disk (the save above): now the messages, outside trades.LOCK
        telegram.send(_m)

    # T0.9: OUTSIDE trades.LOCK (live first, then testnet - see _dispatch_bot_event), then clear the pending marks under it again.
    _dispatch_collected_bot_events(bot_events)

    maybe_check_performance_guard()

    # 1.6/1.7/phase 3) exchange maintenance AGAIN, now that step 1 may have closed/cancelled orders on bot-layer
    # events (finalization of those closes happens here, same as before T0.4e).
    run_exchange_maintenance()

    # Trade journal: retries any closed trade still waiting on a real Binance income match
    # (resolve_close attempted once, eagerly, at close time - this just catches up on whatever
    # hadn't posted yet) - never allowed to affect the signal loop.
    # T0.1c: the income fetches run OUTSIDE trades.LOCK (snapshot under the lock -> fetch with no
    # lock -> re-lock and apply, re-checking each record's current state) and the Telegram alerts
    # are sent after the lock is released.
    try:
        with trades.LOCK:
            _jq = journal.collect_pending_queries(STATE)
        _jr = journal.fetch_queries(_jq)
        with trades.LOCK:
            _jmsgs = journal.resolve_pending_prefetched(STATE, _jr, send=False)
            execution.live_provisional_audit(STATE)                      # B9: log a provisional-vs-final R difference > 0.1R (a no-op unless LIVE_DAILY_PROVISIONAL_R)
            _safe_save()
        for _m in _jmsgs:
            telegram.send_long(_m)
    except Exception as e:
        log.warning('journal resolve_pending failed: %s', e)
    try:
        import reconciler
        reconciler.maybe_daily(STATE)                                   # A32: once a UTC day (00:30 UTC) in a background thread; a no-op unless RECONCILER_ENABLED
    except Exception as e:  # noqa: BLE001
        log.warning('reconcile daily hook failed (%s)', e.__class__.__name__)
    try:
        import promote_notice
        if config.PROMOTE_READY_NOTICE and config.SHADOW_ENABLED:
            promote_notice.maybe_daily(_promo_challenger_ids, _promotion_eval_light)   # A40: once a UTC day (01:xx), background thread, quiet, read-only
    except Exception as e:  # noqa: BLE001
        log.warning('promote notice hook failed (%s)', e.__class__.__name__)
    try:
        import needs_notice
        if config.NEEDS_AHMED_NOTICE:
            needs_notice.maybe_send_async(telegram.send)                # A52/QA #4: one quiet message per 'needs Ahmed' item, once each; background thread; read-only
    except Exception as e:  # noqa: BLE001
        log.warning('needs notice hook failed (%s)', e.__class__.__name__)
    try:
        import weekly_summary
        if config.WEEKLY_SUMMARY:
            weekly_summary.maybe_weekly(_weekly_summary_facts)          # A43: Sunday 18:xx UTC, once per ISO week, background thread, quiet, read-only
    except Exception as e:  # noqa: BLE001
        log.warning('weekly summary hook failed (%s)', e.__class__.__name__)
    try:
        import drift
        drift.maybe_daily(STATE)                                        # A37: once a UTC day (00:40 UTC) in a background thread; read-only; a no-op unless DRIFT_ENABLED
    except Exception as e:  # noqa: BLE001
        log.warning('drift daily hook failed (%s)', e.__class__.__name__)

    # 1.5) futures/spot price-scale + mismatch check (each cycle, independent of the 6h universe
    # cache - uses this cycle's own spot closes + a fresh bulk futures price fetch).
    price_scale, fut_price, excluded_mismatch, price_check_failed = _price_scale_and_mismatches(info, data)
    if price_check_failed:
        _maybe_warn_price_check_failed()

    # 2) features + predictions for the last closed candle. base_features excludes the
    # cross-sectional xs_* columns, which don't exist until every coin's base features are
    # computed - they're merged in afterwards, across the whole scanned universe, before predict.
    base_features = [f for f in MODEL.features if f not in F.XS_FEATURES]
    per_coin = {}
    drift_dropped = {'rows': 0}            # A39: per-feature NaN counts of the coins skipped below (read-only, for the drift monitor)
    for s, df in data.items():
        if s not in info or len(df) < config.MIN_BARS or df.time.iloc[-1] != last_closed or s in excluded_mismatch:
            continue
        try:
            Xi = F.coin_features(df, btc, with_labels=False).iloc[[-1]]
        except Exception as e:
            log.warning('features %s: %s', s, e); continue
        if Xi[base_features].isna().any(axis=1).iloc[0]:
            if config.DRIFT_ENABLED:
                _drift_note_dropped(drift_dropped, Xi, base_features, s in train_syms)
            continue
        per_coin[s] = Xi.assign(symbol=s, close=df.close.iloc[-1])
    if not per_coin:
        log.warning('no features this cycle'); return

    # reference population (config.TRAIN_SYMBOLS) for the xs_* cross-sectional features: reuses a
    # coin's already-computed features when it's also in the scanned universe this cycle;
    # computed separately (reference only, never itself a signal candidate) otherwise. Falls back
    # to the old scanned-universe-only ranking if no reference data is available at all this
    # cycle (e.g. every training coin happens to be unreachable), rather than skipping the cycle.
    ref_frames = {}
    for ts in train_syms:
        if ts in per_coin:
            ref_frames[ts] = per_coin[ts][['time'] + F.XS_BASE_COLS]
            continue
        tdf = data.get(ts)
        if tdf is None or len(tdf) < config.MIN_BARS or tdf.time.iloc[-1] != last_closed:
            continue
        try:
            Xi = F.coin_features(tdf, btc, with_labels=False).iloc[[-1]]
        except Exception as e:
            log.warning('reference features %s: %s', ts, e); continue
        ref_frames[ts] = Xi[['time'] + F.XS_BASE_COLS]

    query_frames = {s: Xi[['time'] + F.XS_BASE_COLS] for s, Xi in per_coin.items()}
    if ref_frames:
        xs = F.cross_sectional_vs_reference(ref_frames, query_frames)
    else:
        log.warning('no TRAIN_SYMBOLS reference population available this cycle - falling back '
                    'to scanned-universe cross-sectional ranking')
        xs = F.cross_sectional(query_frames)
    feats = []
    for s, Xi in per_coin.items():
        xcols = xs[s].drop(columns='time').reset_index(drop=True)
        feats.append(pd.concat([Xi.reset_index(drop=True), xcols], axis=1))
    X = pd.concat(feats, ignore_index=True)
    _drift_features_hook(X, train_syms, drift_dropped)   # A39: a COPY of the model columns BEFORE the NaN filter; no-op unless DRIFT_ENABLED; never raises
    if X[MODEL.features].isna().any(axis=1).any():
        X = X[~X[MODEL.features].isna().any(axis=1)].reset_index(drop=True)
    if X.empty:
        log.warning('no features this cycle (all NaN after cross-sectional)'); return
    pL, pS = MODEL.predict(X)
    X['pL'] = pL
    X['pS'] = pS
    X['eL'] = pL - MODEL.thrL
    X['eS'] = pS - MODEL.thrS
    X['edge'] = X[['eL', 'eS']].max(axis=1)
    X['side'] = np.where(X.eL >= X.eS, 'LONG', 'SHORT')
    # Finding J-4: a coin with exactly zero (or non-finite) ATR must never become a candidate -
    # trades.sizing()'s qty = risk_usd / dist_disp would divide by zero for it, and atr==0.0 isn't
    # NaN so the per-coin NaN-feature guard above doesn't already catch it.
    cand = X[(X.edge > 0) & np.isfinite(X.atr) & (X.atr > 0) &
             (~X.symbol.isin({o['symbol'] for o in STATE['open']}))].sort_values('edge', ascending=False)
    cand = _committee_c1_filter(X, cand, last_closed)     # A65 (LIVE_COMMITTEE_C1, default OFF): drops champion signals the other committee members do not confirm; never adds one

    vol24_fut = {}
    if config.JOURNAL_P1 and len(cand):       # A5: one bulk read per cycle with candidates, BEFORE trades.LOCK; journal-only, a failure is just an empty map
        try:
            vol24_fut = binance.futures_vol24()
        except Exception as e:  # noqa: BLE001
            log.warning('P1 journal: futures 24h volume unavailable (%s)', e.__class__.__name__)
    cand_edges = [float(x) for x in cand.edge] if len(cand) else []

    # 3) new signals: MAX_OPEN counts only taken-and-open signals, MAX_PENDING caps unanswered ones.
    # Never send for a symbol that already has ANY open layer-A signal (pending/taken/skipped/
    # expired) - re-checked here against the live STATE, not just the pre-computed `cand` filter,
    # and persisted to disk right after each send (not once at the end of the loop) so a crash or
    # restart partway through a batch can never forget a signal the user already received.
    candle_close = last_closed.to_pydatetime() + timedelta(hours=1)
    stale = _now() - candle_close > timedelta(minutes=10)
    if stale and len(cand):
        log.warning('candle %s closed %.0f min ago - too stale to send %d new signal(s), tracking only',
                    last_closed, (_now() - candle_close).total_seconds() / 60, len(cand))
    sent_syms = set()
    bal, bal_source = account_sync.get_balance_for_sizing()
    with trades.LOCK:
        sent = 0
        real_open = account_sync.real_open_count(STATE)
        if not stale and not price_check_failed and not STATE.get('paused'):
            taken_open = sum(1 for o in STATE['open'] if trades.status(o) == 'taken')
            pending_open = sum(1 for o in STATE['open'] if trades.status(o) == 'pending')
            # AUDIT v3: the bot's own contribution must never push pending+taken past MAX_OPEN -
            # MAX_PENDING - pending_open alone wasn't enough (that only capped the pending pile,
            # not pending+taken together, letting taken_open end up over MAX_OPEN across more
            # than one cycle once some pendings get taken while others are still outstanding).
            slots = max(0, min(config.MAX_OPEN - taken_open - pending_open, config.MAX_PENDING - pending_open))
            for rank_i, r in enumerate(cand.itertuples()):
                if sent >= slots:
                    break
                open_syms_now = {o['symbol'] for o in STATE['open']}
                if r.symbol in open_syms_now:
                    continue  # already has an open layer-A signal (e.g. sent earlier this cycle)
                i = info[r.symbol]
                try:
                    sig = trades.new_signal(r.symbol, i['base'], i['tick'], r.side, last_closed.to_pydatetime(),
                                            float(r.close), float(r.atr), float(r.edge), i.get('futures'),
                                            i.get('min_notional'), i.get('step_size'),
                                            price_scale.get(r.symbol, 1), MODEL.model_version,
                                            entry_fut=fut_price.get(r.symbol),
                                            exit_plan=STATE.get('default_exit_plan', config.DEFAULT_EXIT_PLAN))
                    if config.JOURNAL_P1:             # A5: record-only snapshot of the market/book at signal time; a failure here never touches the signal
                        try:
                            sig['p1'] = trades.p1_context(
                                r, r.side, float(r.close), float(r.atr), price_scale.get(r.symbol, 1), fut_price.get(r.symbol), i.get('qv'),
                                vol24_fut.get(i.get('futures') or r.symbol), MODEL.thrL if r.side == 'LONG' else MODEL.thrS, rank_i + 1,
                                (cand_edges[rank_i] - cand_edges[rank_i + 1]) if rank_i + 1 < len(cand_edges) else None, STATE['open'] + STATE['closed'])
                        except Exception as e:  # noqa: BLE001
                            log.warning('P1 journal fields for %s failed: %s', r.symbol, e.__class__.__name__)
                    text = trades.signal_message(sig, balance=bal, balance_source=bal_source, auto=(STATE.get('mode') == 'AUTO'))
                    # AUDIT v3: MAX_OPEN isn't hard-enforced (the user trades manually on Binance
                    # too, and phase-1 sync auto-detects those positions) - just a clear warning
                    # on the message itself when real exposure is already at or over the cap.
                    if real_open >= config.MAX_OPEN:
                        text += (f'\n\n⚠️ عندك {real_open} صفقات مفتوحة = الحد الأقصى. '
                                f'الدخول هنا يزوّد المخاطرة.')
                except Exception as e:
                    log.warning('building signal for %s failed: %s', r.symbol, e)
                    continue
                try:
                    with telegram.ref(sig['id']):
                        mid = telegram.send(text, reply_markup=_entry_keyboard_for_mode(sig))
                except Exception as e:
                    log.warning('sending signal for %s failed: %s', r.symbol, e)
                    continue
                if mid:
                    sig['message_id'] = mid
                    sig['message_text'] = text
                    STATE['open'].append(sig)
                    _broadcast_signal(sig)                            # A15: the friends' channel (a queue put, never raises)
                    # AUDIT v3: save BEFORE execution.on_signal_sent, not just after - that call
                    # makes several of its own network requests (sizing, margin type, leverage,
                    # the entry itself), so without this the already-sent Telegram message could
                    # sit unsaved for several real seconds. A kill in that window would lose the
                    # signal entirely (not a resend - a *ghost*: the user has a message with
                    # take/skip buttons that state.json knows nothing about). This save makes the
                    # "a message was sent" fact durable with nothing but a few dict assignments
                    # between telegram.send() returning and the write - as close to atomic with
                    # the send as this process can get.
                    _safe_save()
                    # One exchange position <-> exactly one signal, always - but this gates
                    # EXECUTION only. The signal itself (bot-layer tracking/model evaluation,
                    # the Telegram message) is always created and sent above regardless of
                    # execution state - only the real testnet/live entry attempt is skipped if
                    # another signal (or the exchange itself) still owns this symbol's real
                    # position (see trades.symbol_claimed_by_engine/execution.symbol_occupied).
                    fsym = sig.get('futures') or r.symbol
                    if _execution_blocked_by_ownership(fsym, execution._TESTNET_CTX):
                        sig['exec_status'] = 'skipped_symbol_occupied'
                        telegram.send(f"🧪 ⏭ {fsym}: اتساب — فيه صفقة مفتوحة لسه على نفس العملة")
                    else:
                        try:
                            execution.on_signal_sent(STATE, sig, save_fn=_safe_save)
                        except Exception as e:
                            log.warning('testnet auto-execution failed for %s: %s', r.symbol, e)
                    # Phase 3: the mode applies to NEW signals only - AUTO executes every one of
                    # them on the real account right here, at send time, same as testnet above.
                    # CONFIRM mode does NOT execute here - it only attaches the "✅ نفّذ" button
                    # (see _entry_keyboard_for_mode); MANUAL does nothing at all.
                    if STATE.get('mode') == 'AUTO':
                        if _execution_blocked_by_ownership(fsym, execution._LIVE_CTX):
                            sig['live_status'] = 'skipped_symbol_occupied'
                            telegram.send(f"🤖 ⏭ {fsym}: اتساب — فيه صفقة مفتوحة لسه على نفس العملة")
                        else:
                            try:
                                execution.live_on_signal_sent(STATE, sig, save_fn=_safe_save)
                            except Exception as e:
                                log.warning('live auto-execution failed for %s: %s', r.symbol, e)
                    _safe_save()  # catches whatever on_signal_sent changed (entry fill, SL/TP, ...)
                    sent += 1
                    sent_syms.add(r.symbol)
    skipped = len(cand) - sent

    # research-only logging (PART 3): never allowed to affect the signal loop above, even if
    # every call inside it already guards itself too.
    try:
        research.log_cycle(X, MODEL.thrL, MODEL.thrS, sent_syms, info, last_closed.to_pydatetime(),
                           cycle_id, list(ref_frames.keys()))
    except Exception as e:
        log.warning('research logging failed: %s', e)

    _secs, _rss = time.time() - t0, health.peak_rss_mb()
    health.record('cycle', s=round(_secs, 1), rss=_rss)
    log.info('cycle %s: scanned %d, reference %d, candidates %d, sent %d, skipped(limit) %d, open %d, %.0fs, peak RSS %s',
             last_closed, len(X), len(ref_frames), len(cand), sent, max(0, skipped), len(STATE['open']), _secs,
             f'{_rss:.0f}MB' if _rss is not None else 'n/a')
    # T1.2: LAST statement of the cycle - all live work (entries, exits, reconcile, journal, research) is already done and trades.LOCK
    # is free. A no-op unless SHADOW_ENABLED; never raises; the live cycle waits at most config.SHADOW_BUDGET_S for it.
    _run_shadow_hour(X, data, info, last_closed, stale, price_check_failed, cycle_id)


SHADOW_LABEL = '🧪 ظل | '


SPOTFEED_OFF_TEXT = '🛰 فيد السبوت مقفول (SPOT_FEED=off).'


def _spotfeed_alert(text):
    """The spot feed's ONLY outbound channel: one health message (never a signal, never a keyboard)."""
    telegram.send(text)


def _shadow_alert(text):
    """The shadow runner's ONLY outbound channel: one labelled health message (never a signal, never a keyboard)."""
    if not text.startswith(SHADOW_LABEL):
        text = SHADOW_LABEL + text
    telegram.send(text)


def _flagged_open_positions(store):
    """E1: [(engine label, symbol, flag record)] for every engine position ('entering'/'open', testnet and live) and every manual position on a flagged symbol."""
    with trades.LOCK:
        pos = []
        for s in STATE['open'] + STATE['closed']:
            sym = s.get('futures') or s.get('symbol')
            if s.get('exec_status') in ('entering', 'open'):
                pos.append((sym, 'تستنت'))
            if s.get('live_status') in ('entering', 'open'):
                pos.append((sym, 'لايف'))
        pos += [(p.get('symbol'), 'يدوي') for p in (STATE.get('manual_positions') or [])]
    out = []
    for sym, label in pos:
        rec = store.flagged(sym) if sym else None
        if rec:
            out.append((label, sym, rec))
    return out


def _flag_position_text(label, sym, rec):
    return (f"🚨 مركز مفتوح على عملة عليها تحذير من Binance: {sym} ({label}) - {announcements.KINDS.get(rec['kind'], rec['kind'])}: "
            f"{rec['title']} ({rec['date']}). القرار ليك - البوت مش هيقفلها لوحده")


def _announce_new(records):
    """E1: one message for the new flags, then an IMMEDIATE alert for every open position on one of them (the decision stays with the user)."""
    store = announcements.get_store()
    lines = [f"🚩 <b>تحذير جديد من Binance</b> ({len(records)})"]
    for r in records:
        lines.append(f"• {r['symbol']} - {announcements.KINDS.get(r['kind'], r['kind'])} - {r['title']} ({r['date']})")
    lines.append('البوت مش هيفتح صفقات جديدة على العملات دي (تستنت ولايف).')
    telegram.send_long('\n'.join(lines))
    new_syms = {r['symbol'] for r in records}
    for label, sym, rec in _flagged_open_positions(store):
        if sym in new_syms:
            telegram.send(_flag_position_text(label, sym, rec))
            store.data['last_alert'][f'{label}:{sym}'] = time.time()
    store.save()


def _announce_tick(store):
    """E1: re-announce a position that is STILL open on a flagged symbol every ANNOUNCE_REMIND_H hours."""
    now = time.time()
    changed = False
    for label, sym, rec in _flagged_open_positions(store):
        key = f'{label}:{sym}'
        if now - store.data['last_alert'].get(key, 0.0) >= config.ANNOUNCE_REMIND_H * 3600:
            telegram.send(_flag_position_text(label, sym, rec))
            store.data['last_alert'][key] = now
            changed = True
    if changed:
        store.save()


def _feature_flags_text():
    """/flags header: the effective value of every feature flag (as the bot parsed it; 'default' = the env variable is unset). Read-only."""
    lines = ['⚙️ <b>إعدادات الميزات (القيم الفعلية)</b>']
    lines += [f'• {n} = {v} ({s})' for n, v, s in config.effective_flags()]
    rp = os.getenv('RISK_PCT')
    lines.append(f"• DEFAULT_EXIT_PLAN (/mode) = {_default_plan()}")
    if config.TELEGRAM_RISK_CONTROLS:
        import risk_controls
        lines += risk_controls.flag_rows()                          # A55: RISK_PCT / LEVERAGE / MAX_OPEN_LIVE with their source (telegram override or env)
    else:
        lines.append(f"• RISK_PCT = {config.RISK_PCT:g} ({'env' if rp is not None and rp.strip() else 'default'})")
    return '\n'.join(lines)


STATUS_EXPORT_LOCK_WAIT_S = 5.0


def _widget_targets(s):
    """A70: how many of the plan's live TP legs have filled, and how many the plan has (CURRENT: TP2 half + TP3 half -> of 2). Never raises."""
    try:
        legs = [n for n, _f in trades.EXIT_PLAN_LEGS[trades.exit_plan(s)]]
        return dict(tp_hit=sum(1 for n in legs if s.get(f'live_tp{n}_filled_at')), tp_of=len(legs))
    except Exception:  # noqa: BLE001
        return dict(tp_hit=None, tp_of=None)


def _status_export_facts():
    """A35: the bot's own facts for the dashboard snapshot (status_export). Copies under trades.LOCK with a bounded wait (after that, without it: a
    read-only snapshot may be a moment stale, it must never block a trading thread). No network call, no state write; runs on the export thread."""
    got = trades.LOCK.acquire(timeout=STATUS_EXPORT_LOCK_WAIT_S)
    try:
        st = {'open': list(STATE.get('open') or []), 'closed': list(STATE.get('closed') or [])}
        mode = STATE.get('mode', 'MANUAL')
        baseline = config.LIVE_START_EQUITY if config.LIVE_START_EQUITY is not None else STATE.get('live_equity_baseline')   # no transfer adjustment here (that one reads the exchange)
        today_R = execution.live_daily_realized_R(st)
        trades_today = execution.live_daily_trade_count(st)
        blocked, _ = execution.live_daily_loss_blocked(st)
        rolling = execution.live_rolling_avg_R(st)
        rows = st['open'] + st['closed']
        open_live = [dict(symbol=s.get('symbol'), futures=s.get('futures'), side=s.get('side'), opened_at=s.get('live_opened_at'), entry=s.get('entry'),
                          sl=s.get('sl'), risk_usd=s.get('live_risk_usd'), seen_amt=s.get('live_seen_amt') or s.get('live_qty'), sl_missing=bool(s.get('live_sl_missing')),
                          **(_widget_targets(s) if config.STATUS_EXPORT_WIDGET else {}))
                     for s in rows if s.get('live_status') == 'open']
        closed_live = [dict(symbol=s.get('futures') or s.get('symbol'), side=s.get('side'), R=s.get('live_realized_R'), exit=s.get('live_exit_reason'),
                            closed_at=s.get('live_closed_at')) for s in rows if s.get('live_status') == 'closed' and s.get('live_realized_R') is not None]
    finally:
        if got:
            trades.LOCK.release()
    import reconciler
    recon = reconciler.last_summary()
    sl_none = set((recon or {}).get('sl_none') or [])
    for p in open_live:
        sym = p['futures'] or p['symbol']
        p['sl_bot'] = 'no' if (p.pop('sl_missing') or sym in sl_none) else 'unknown'   # review 2: 'yes' only ever comes from a live exchange read (status_export)
    now = time.time()
    books, pairs, pmin = [], [], {}
    if config.SHADOW_ENABLED:
        try:
            sbd = _shadow_book_data()
            books, pairs = sbd.get('books') or [], sbd.get('pairs') or []
            import promotion
            pmin = {'min_days': promotion.MINIMUMS['min_days'], 'min_trades': promotion.MINIMUMS['min_trades']}
        except Exception as e:  # noqa: BLE001
            log.warning('status export: shadow books unavailable (%s)', e.__class__.__name__)
    return dict(mode=mode, baseline=baseline, equity_stop_pct=config.EQUITY_STOP_PCT, balance_fail_streak=execution._BAL_FAIL['streak'],
                open_live=open_live, closed_live=closed_live, today_R=today_R, trades_today=trades_today, daily_limit_R=config.DAILY_LOSS_LIMIT_R,
                rolling_R=rolling, rolling_window=config.LIVE_ROLLING_WINDOW_TRADES, rolling_threshold=config.LIVE_ROLLING_AVG_R_THRESHOLD,
                daily_blocked=blocked, max_open_live=config.MAX_OPEN_LIVE, risk_pct=config.RISK_PCT, max_leverage=config.LEVERAGE,
                flags=config.effective_flags(), beats={k: now - v for k, v in dict(watchdog._beats).items()}, uptime_s=now - watchdog._STARTED,
                reconciler=recon, books=books, pairs=pairs, promotion_min=pmin, model_version=getattr(MODEL, 'model_version', None), active_id=_ACTIVE_MODEL_ID, lock_timeout=not got,
                btc=_btc_panel_facts())


def _btc_panel_facts():
    """A50: the latest BTC panel (STATUS_EXPORT_BTC) or None. Never raises."""
    if not config.STATUS_EXPORT_BTC:
        return None
    try:
        import btc_panel
        res = btc_panel.maybe_fetch_daily(time.time())               # export thread: one 1d request a UTC day between :15 and :50 (Ahmed 2026-12-08)
        if res == 'fetched' or res.startswith('error'):
            log.info('btc panel daily closes: %s (used from the next hourly cycle)', res)
        return dict(btc_panel.LAST) or None
    except Exception:  # noqa: BLE001
        return None


def _weekly_normal_facts(closed):
    """A86 (WEEKLY_NORMAL_LINE): this calendar month's live R and the wallet % against the equity baseline (the same baseline and equity measure as the equity stop), with the days since the
    baseline was set. Reads memory only (no network, no state write); every missing part is None. Never raises."""
    try:
        now = trades.utcnow()
        month = [c for c in closed if str(c.get('closed_at') or '')[:7] == f'{now:%Y-%m}']
        base = config.LIVE_START_EQUITY if config.LIVE_START_EQUITY is not None else STATE.get('live_equity_baseline')
        eq, ts = execution._LAST_EQUITY.get('v'), execution._LAST_EQUITY.get('ts')
        pct = ((eq / base - 1) * 100) if (eq is not None and base) and ts is not None and time.time() - ts < 6 * 3600 else None
        since = STATE.get('live_equity_baseline_since_ms') if config.LIVE_START_EQUITY is None else None      # the date belongs to the auto baseline, not to a fixed LIVE_START_EQUITY override
        days = ((now - datetime.utcfromtimestamp(since / 1000)).total_seconds() / 86400) if since else None
        return dict(month_R=sum(float(c['R']) for c in month), month_n=len(month), equity_pct=pct, baseline_days=days)
    except Exception as e:  # noqa: BLE001
        log.warning('weekly normal facts failed: %s', e.__class__.__name__)
        return None


def _weekly_summary_facts():
    """A43: the bot's own facts for the weekly summary. Copied under trades.LOCK with a bounded wait (after that, without it: a read-only summary
    may be a moment stale, it must never block a trading thread). No network call, no state write; runs on the weekly-summary thread."""
    got = trades.LOCK.acquire(timeout=STATUS_EXPORT_LOCK_WAIT_S)
    try:
        rows = list(STATE.get('open') or []) + list(STATE.get('closed') or [])
        st = {'open': list(STATE.get('open') or []), 'closed': list(STATE.get('closed') or [])}
        closed = [dict(R=s.get('live_realized_R'), usd=(s.get('live_realized_pnl_usdt') if s.get('live_pnl_source') == 'binance' else None),   # review 3: as the daily report
                       closed_at=s.get('live_closed_at'), exit=s.get('live_exit_reason'))
                  for s in rows if s.get('live_status') == 'closed' and s.get('live_realized_R') is not None]
        live_open = [s for s in rows if s.get('live_status') == 'open']
        blocked, _ = execution.live_daily_loss_blocked(st)
        normal = _weekly_normal_facts(closed) if config.WEEKLY_NORMAL_LINE else None
        return dict(normal=normal, closed=closed, open_n=len(live_open), sl_missing=[str(s.get('futures') or s.get('symbol')) for s in live_open if s.get('live_sl_missing')],
                    mode=STATE.get('mode', 'MANUAL'), daily_blocked=blocked, rolling_R=execution.live_rolling_avg_R(st),
                    rolling_window=config.LIVE_ROLLING_WINDOW_TRADES, rolling_threshold=config.LIVE_ROLLING_AVG_R_THRESHOLD, lock_timeout=not got)
    finally:
        if got:
            trades.LOCK.release()


def _announce_blind(last_ok):
    hours = int((time.time() - last_ok) / 3600) if last_ok else config.ANNOUNCE_BLIND_H
    telegram.send(f"⚠️ مراقب إعلانات Binance مش شغال بقاله {hours} ساعة - مفيش تحذيرات جديدة بتوصل (التداول مكمل عادي)")


def _drift_note_dropped(acc, Xi, base_features, is_train=False):
    """A39: counts a coin the cycle drops for a NaN base feature (those never reach X, so a broken feed is only visible here); 't:'-keys count the
    TRAIN_SYMBOLS coins separately (the package reference's population). Never raises."""
    try:
        nan = [f for f in base_features if Xi[f].isna().iloc[0]]
        acc['rows'] = acc.get('rows', 0) + 1
        for f in nan:
            acc[f] = acc.get(f, 0) + 1
        if is_train:
            acc['t:rows'] = acc.get('t:rows', 0) + 1
            for f in nan:
                acc['t:' + f] = acc.get('t:' + f, 0) + 1
    except Exception:  # noqa: BLE001
        pass


def _drift_features_hook(X, train_syms=(), dropped=None):
    """A39: hands a float COPY of the model's feature columns to drift_features in a worker thread (read-only; nothing is shared with the cycle).
    Values go through float32 first, like the trainer's matrix the reference edges come from (a value on an edge lands in the same bin)."""
    if not config.DRIFT_ENABLED:
        return
    try:
        import drift_features
        m = MODEL
        feats = list(m.features)
        vals = X[feats].to_numpy(dtype='float64', copy=True).astype('float32').astype('float64')
        mask = X['symbol'].isin(set(train_syms)).to_numpy(copy=True) if 'symbol' in X.columns else None
        top = []
        try:
            for b in (m.mL, m.mS):
                g = b.feature_importance(importance_type='gain')
                for i in sorted(range(len(g)), key=lambda i: -g[i])[:10]:
                    if g[i] > 0 and feats[i] not in top:
                        top.append(feats[i])
        except Exception:  # noqa: BLE001
            top = []
        threading.Thread(target=drift_features.note_hour, args=(vals, feats, m.model_version, getattr(m, 'dir', None), top),
                         kwargs={'train_mask': mask, 'dropped_nan': dict(dropped or {})}, daemon=True, name='drift-features').start()
    except Exception as e:  # noqa: BLE001
        log.warning('drift feature hook failed (%s)', e.__class__.__name__)


_COMMITTEE_ALERT = {'since': None}


def _committee_c1_filter(X, cand, last_closed):
    """A65 (HIGH tier, LIVE_COMMITTEE_C1, default OFF): C1 as a FILTER on the champion's own candidates. A candidate stays only if every OTHER member of the active
    committee (registry entry, seeds 11 and 13) is at or above its own threshold on the candidate's side. It never adds, reorders or resizes anything: the survivors keep the
    champion's order. FAIL-SAFE: any problem (no/suspended entry, members of another champion, missing or unloadable files, a failed score) = `cand` unchanged for this hour
    (the champion's normal behaviour) + ONE alert per episode (again after 24 h); it can never block all entries silently. Never raises."""
    if not config.LIVE_COMMITTEE_C1 or cand is None or not len(cand):
        return cand
    try:
        import shadow_committee as SCM
        reg = _promo_registry()
        entry = reg.active_committee()
        sub = X.loc[cand.index]
        mask = SCM.live_c1(reg.root, entry, sub, str((getattr(MODEL, 'meta', None) or {}).get('trained_at', '')))
        _COMMITTEE_ALERT['since'] = None
        kept = cand[np.asarray(mask, bool)]
        dropped = [f'{r.symbol}({r.side})' for r in cand[~np.asarray(mask, bool)].itertuples()]
        log.info('committee C1 (live) hour %s: %d champion candidate(s), %d confirmed (%.0f%%)%s', last_closed, len(cand), len(kept),
                 100.0 * len(kept) / len(cand), (' - dropped: ' + ', '.join(dropped)) if dropped else '')
        return kept
    except Exception as e:  # noqa: BLE001
        reason = getattr(e, 'reason', e.__class__.__name__)
        log.warning('committee C1 (live): %s - this hour the champion\'s candidates are used UNFILTERED', reason)
        try:
            now = time.time()
            if _COMMITTEE_ALERT['since'] is None or now - _COMMITTEE_ALERT['since'] > 86400:
                _COMMITTEE_ALERT['since'] = now
                _txt = (f'⚠️ لجنة C1 (LIVE_COMMITTEE_C1) مش شغّالة الساعة دي: {reason}. البوت شغّال بإشارات الموديل الأساسي زي ما هي (من غير فلتر). '
                        'تنبيه واحد لحد ما تتصلح أو بعد 24 ساعة.')
                threading.Thread(target=telegram.send, args=(_txt,), daemon=True, name='committee-alert').start()      # never a Telegram retry on the cycle thread
        except Exception:  # noqa: BLE001
            pass
        return cand


def _run_shadow_hour(X, data, info, last_closed, stale, blocked, cycle_id):
    """T1.2: hands the cycle's read-only inputs to the shadow runner. OFF by default. Everything is copied, nothing is shared with the
    live cycle, and no exception (including a failing import) can leave this function."""
    if not config.SHADOW_ENABLED:
        return
    try:
        import shadow
        fut_take = fut_poll = fut_data = None
        try:
            import futfeed
            _feed = futfeed.get_feed()                   # None unless FUTFEED_ENABLED: then the futures books record a gap, nothing else
            if _feed is not None:
                fut_take = lambda t, feats: _feed.take(t, features=feats)  # noqa: E731  (waits only inside the shadow worker thread)
                fut_poll = lambda t, feats: _feed.take(t, wait_s=0, features=feats)  # noqa: E731  (T1.3f: never waits; the deferred-hour thread polls it)
                fut_data = _feed.data_fn
        except Exception as e:  # noqa: BLE001
            log.warning('futures feed unavailable for shadow: %s', e.__class__.__name__)
        shadow.run_hour(dict(cycle_id=cycle_id, last_closed=last_closed, X=X.copy(), data=dict(data), info=dict(info), stale=bool(stale),
                             blocked=bool(blocked), max_open=config.MAX_OPEN, alert_fn=_shadow_alert,
                             model_version=MODEL.model_version, champion_meta=_shadow_champion_meta(),
                             champion_features=list(getattr(MODEL, 'features', None) or []), fut_take=fut_take, fut_poll=fut_poll, fut_data=fut_data,
                             champion_trained_at=str((getattr(MODEL, 'meta', None) or {}).get('trained_at', ''))))
    except Exception as e:  # noqa: BLE001
        log.warning('shadow hook failed: %s', e.__class__.__name__)


def _shadow_champion_meta():
    """The shadow runner registers the live model as the champion from this meta. Once a switch happened the registry is authoritative (promotion flipped
    the roles), so nothing is passed and the runner cannot flip them back."""
    try:
        import promotion
        if promotion.load_pointer()[0].get('active'):
            return None
    except Exception:  # noqa: BLE001
        pass
    return dict(MODEL.meta)


def maybe_retrain():
    if not config.AUTO_RETRAIN or RETRAIN['running'] or MODEL.age_days < config.RETRAIN_DAYS:
        return
    if _ACTIVE_MODEL_ID:      # T1.4a: a promoted model is pinned to its registry directory; the auto-retrain would not be loaded - /rollback_model first
        return

    def job():
        RETRAIN['running'] = True
        try:
            telegram.send('🔄 بدأت إعادة تدريب الموديل على آخر 3 سنين (كل 3 شهور). الإشارات مكملة بالموديل الحالي لحد ما يخلص.')
            r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), 'train.py')],
                               capture_output=True, text=True, timeout=4 * 3600)
            if r.returncode == 0:
                try:
                    MODEL.load()
                    telegram.send(f"✅ الموديل الجديد جاهز (اتدرب لحد {MODEL.meta['trained_at'][:10]}).")
                except Exception as e:
                    log.exception('loading retrained model failed: %s', e)
                    telegram.send(f'⚠️ الموديل الجديد فشل تحميله، البوت مكمل بالموديل القديم: {html.escape(str(e)[:300])}')
            else:
                log.error(r.stderr[-2000:])
                telegram.send('⚠️ إعادة التدريب فشلت، البوت مكمل بالموديل القديم. شوف الـ logs على Railway.')
        except Exception as e:
            log.exception('retrain job failed: %s', e)
            try:
                telegram.send(f'⚠️ خطأ غير متوقع في إعادة التدريب، البوت مكمل بالموديل القديم: {html.escape(str(e)[:300])}')
            except Exception:
                pass
        finally:
            RETRAIN['running'] = False
    threading.Thread(target=job, daemon=True).start()


def _resolve_journal_pnl(sig):
    """Tries the real-Binance-income match for a layer-B close (manual button/command, the
    plan-driven auto-close, or the bot-layer mirror) - 'real' if account_sync had already matched
    this signal to a live position, else 'journal' (a pure button/paper trade with no real
    position at all). A 'journal' close is marked 📝 paper immediately (journal.mark_paper) -
    there's structurally no real position behind it (real_entry_price was never set), so asking
    Binance's income API and waiting through the pending/retry window would only ever find
    nothing, the exact conflation that produced the ZECUSDT "+0.00$ real" incident for the
    'real' prefix (see journal._repair_phantom_zero_binance_pnl). Never raises - a failure here
    must never affect the close itself."""
    prefix = 'real' if sig.get('real_entry_price') is not None else 'journal'
    fsym = sig.get('futures') or sig['symbol']
    try:
        if prefix == 'journal':
            journal.mark_paper(sig, prefix)
        else:
            journal.resolve_close(sig, prefix, fsym)
    except Exception as e:
        log.warning('journal real-pnl resolution failed for %s: %s', fsym, e)


def _close_and_report(sig, price, reason):
    """Shared by the '🚪 قفلت الصفقة' button and /close: closes the user layer, edits the
    original signal message, saves state. Caller must hold trades.LOCK. Returns the R result."""
    r = trades.manual_close(sig, price, reason)
    _resolve_journal_pnl(sig)
    d = trades.display_decimals(sig)
    base = sig.get('message_text') or ''
    text = base + f"\n\n🚪 قفلت يدوي عند {trades.fmt(price, d)} | النتيجة {r:+.2f}R"
    _edit_or_retry_later(sig, text, None)
    return r


_CLOSE_CONFIRMS = {}      # signal id -> time.monotonic() deadline of its /close confirm button (memory only: a restart voids every pending button)
_CLOSE_CONFIRMS_LOCK = threading.Lock()
CLOSE_LIVE_REFUSE_TEXT = ('🤖 ⛔ الصفقة دي حقيقية على Binance والأمر ده مبيقفلهاش - مفيش حاجة اتغيرت. '
                          'اقفلها من Binance، أو استخدم /stop_all لقفل كل صفقات البوت.')


def _live_close_gate(sig):
    """A1/F2: /close (or the 'closed it' button) on a signal that has a REAL live position must never claim a close that did not happen. Call WITHOUT trades.LOCK (one network read).
    refuse: says so and changes nothing. confirm: a button valid CLOSE_CONFIRM_TTL_S that, when the owner taps it, closes the LIVE position through the standard close path."""
    if config.CLOSE_LIVE_COMMAND == 'confirm' and sig.get('live_status') == 'open':
        fsym = sig.get('futures') or sig['symbol']
        try:
            rows = execution._LIVE_CTX.be.position_risk(fsym)
        except Exception as e:  # noqa: BLE001
            log.warning('/close confirm: position read failed for %s: %s', fsym, e.__class__.__name__)
            telegram.send(f'🤖 ⚠️ مقدرتش أقرا مركز {fsym} من Binance - جرّب تاني بعد شوية. مفيش حاجة اتغيرت.')
            return
        if not rows:
            telegram.send(f'🤖 {fsym}: مفيش مركز مفتوح على Binance دلوقتي - البوت هيحدّث حالته لوحده. مفيش حاجة اتغيرت.')
            return
        r = rows[0]
        side = 'LONG' if r['position_amt'] > 0 else 'SHORT'
        with _CLOSE_CONFIRMS_LOCK:
            _CLOSE_CONFIRMS[sig['id']] = time.monotonic() + config.CLOSE_CONFIRM_TTL_S
        telegram.send(f"🤖 ⚠️ هتقفل صفقة <b>حقيقية</b>: {fsym} {side}\nسعر السوق: <code>{trades.plain(r['mark_price'])}</code> | "
                      f"الربح/الخسارة الحالي: <code>{r['unrealized_pnl']:+.2f}$</code>\nالزرار صالح {config.CLOSE_CONFIRM_TTL_S} ثانية. مؤكد؟",
                      reply_markup={'inline_keyboard': [[
                          {'text': '✅ قفل', 'callback_data': f"close_live_confirm:{sig['id']}"},
                          {'text': '❌ إلغاء', 'callback_data': f"close_live_cancel:{sig['id']}"}]]})
        return
    telegram.send(CLOSE_LIVE_REFUSE_TEXT if config.CLOSE_LIVE_COMMAND != 'confirm'
                  else '🤖 الدخول لسه جاري - استنى لما الصفقة تفتح وجرّب /close تاني. مفيش حاجة اتغيرت.')


def _close_live_callback(cq, cq_id, mid, action, sid):
    """The /close confirm button: owner only (sender id AND chat), single use, expires after CLOSE_CONFIRM_TTL_S, and re-validated against the live state before anything is sent."""
    if not _sender_is_owner(cq):
        return                                              # anyone else: silence, and the pending confirm is NOT consumed
    with _CLOSE_CONFIRMS_LOCK:
        deadline = _CLOSE_CONFIRMS.pop(sid, None)
    if action == 'close_live_cancel':
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, 'تم الإلغاء - الصفقة الحقيقية لسه مفتوحة.', reply_markup=None)
        return
    if deadline is None or time.monotonic() > deadline:
        telegram.answer_callback(cq_id, 'الزرار انتهت صلاحيته')
        telegram.edit_message(mid, f'⌛ الزرار انتهت صلاحيته ({config.CLOSE_CONFIRM_TTL_S} ثانية) - مفيش حاجة اتقفلت. ابعت /close تاني.', reply_markup=None)
        return
    with trades.LOCK:
        sig = next((s for s in STATE['open'] + STATE['closed'] if s.get('id') == sid), None)
        live_open = sig is not None and sig.get('live_status') == 'open'
    if not live_open:
        telegram.answer_callback(cq_id, 'الصفقة مش مفتوحة')
        telegram.edit_message(mid, 'الصفقة دي مش مفتوحة دلوقتي - مفيش حاجة اتقفلت.', reply_markup=None)
        return
    fsym = sig.get('futures') or sig['symbol']
    telegram.answer_callback(cq_id, 'جاري القفل...')
    try:
        price = _position_price(sig)                         # fetched BEFORE any lock (a network call)
    except Exception as e:  # noqa: BLE001
        log.warning('/close: price fetch failed for %s: %s', fsym, e.__class__.__name__)
        price = None
    sig['live_close_reason'] = 'manual'                      # set BEFORE the close so a reconcile that finalizes right after it labels the exit correctly
    ok = execution._close_flat_then_cancel(sig, fsym, f'{sid}-MANUAL', execution._LIVE_CTX, alert=False)      # the standard close: close -> verify flat -> cancel its own orders
    if not ok:
        sig.pop('live_close_reason', None)
        telegram.edit_message(mid, f'🚨 {fsym}: مقدرناش نتأكد إن المركز اتقفل - الـ SL والـ TP لسه شغالين زي ما هم. راجعه على Binance.', reply_markup=None)
        return
    with trades.LOCK:                                       # only now the user layer (the signal record) is closed, at the real market price
        if trades.status(sig) == 'taken' and price is not None:
            try:
                _close_and_report(sig, price, 'manual')
            except Exception as e:  # noqa: BLE001
                log.warning('/close: user-layer close failed for %s: %s', fsym, e.__class__.__name__)
        _safe_save()
    telegram.edit_message(mid, f'✅ {fsym}: اتقفلت على Binance واتأكدت. رسالة النتيجة الحقيقية جاية.', reply_markup=None)
    threading.Thread(target=lambda: execution.live_reconcile(STATE), name='close-live-reconcile', daemon=True).start()


def _already_happened_note(sig, price_now):
    """What to tell the user, when they press 'take', about anything layer A already did to this
    signal before they responded (BUG4: a missed TP1 alert, or the trade already closing)."""
    price_txt = f' (السعر دلوقتي {trades.plain(price_now)})' if price_now is not None else ''
    if sig['remaining'] <= 0:
        outcome = {'SL': 'ضربت الـ SL', 'TP3': 'وصلت TP3', 'TIME': 'عدّت 48 ساعة', 'NODATA': 'اتقفلت (مفيش بيانات)'}
        return f"⚠️ الصفقة {outcome.get(sig.get('exit'), 'اتقفلت')} بالفعل{price_txt} — متدخلش"
    if sig['hits'] >= 2:
        return f'⚠️ الصفقة وصلت TP2 بالفعل{price_txt}'
    if sig['hits'] >= 1:
        return f'⚠️ الصفقة وصلت TP1 بالفعل{price_txt}'
    return None


def handle_callback(cq):
    chat_id = str((cq.get('message') or {}).get('chat', {}).get('id') or '')
    owner_chat = str(config.TELEGRAM_CHAT_ID or '').strip()
    if not owner_chat or chat_id != owner_chat:
        return  # not us (or no owner configured) - ignore entirely
    if not (_owner_id_ok() and _sender_is_owner(cq)):
        return  # A73: defence in depth - dispatch_update already checks, but every button action (panic / baseline / mode confirms) must itself be owner-only
    cq_id = cq['id']
    msg = cq.get('message') or {}
    mid = msg.get('message_id')
    data = cq.get('data') or ''
    action, _, sid = data.partition(':')

    TEST_ACTIONS = {'t_take', 't_skip', 't_close', 't_exit_tp1', 't_hold'}
    if action in TEST_ACTIONS:  # /testsignal, /testtp1: toast + edit only, never touch STATE
        base = msg.get('text') or ''
        if action == 't_take':
            telegram.answer_callback(cq_id, 'تم ✅')
            telegram.edit_message(mid, base + '\n\n✅ دخلت (تجربة)',
                                  reply_markup={'inline_keyboard': [[
                                      {'text': '🚪 قفلت الصفقة (تجربة)', 'callback_data': 't_close:x'}]]})
        elif action == 't_skip':
            telegram.answer_callback(cq_id, 'تم ❌')
            telegram.edit_message(mid, base + '\n\n❌ مدخلتش (تجربة)', reply_markup=None)
        elif action == 't_close':
            telegram.answer_callback(cq_id, 'تم 🚪')
            telegram.edit_message(mid, base + '\n\n🚪 قفلت يدوي (تجربة)', reply_markup=None)
        elif action == 't_exit_tp1':
            telegram.answer_callback(cq_id, 'تم 🚪')
            telegram.edit_message(mid, base + '\n\n🚪 خرجت عند TP1 (تجربة)', reply_markup=None)
        elif action == 't_hold':
            telegram.answer_callback(cq_id, 'تم')
            telegram.edit_message(mid, base, reply_markup=None)
        return

    if action == 'panic_confirm':
        if sid == 'yes':
            telegram.answer_callback(cq_id, 'تم')
            try:
                closed, locked = _run_panic(execution.panic)
                _failed = getattr(closed, 'failed', None) or []
                text = (f"🧪 Testnet 🛑 قفلنا {len(closed)} صفقة وألغينا كل الأوامر: {', '.join(closed)}"
                        if closed else ('🧪 Testnet 🛑 ⚠️ ما قفلناش أي صفقة.' if _failed else '🧪 Testnet 🛑 مفيش صفقات تستنت مفتوحة أصلاً.'))
                if _failed:
                    text += '\n' + '\n'.join(execution.panic_report_lines(closed))                              # QA Q2
                if not locked:
                    text += PANIC_NO_LOCK_NOTE
            except Exception as e:
                log.exception('panic failed: %s', e)
                text = f'⚠️ فشل /panic: {str(e)[:200]}'
            telegram.edit_message(mid, text, reply_markup=None)
        else:
            telegram.answer_callback(cq_id, 'إلغاء')
            telegram.edit_message(mid, 'تم الإلغاء - صفقات التستنت لسه مفتوحة.', reply_markup=None)
        return

    if action == 'restore_confirm':
        if _sender_is_owner(cq):
            _restore_confirm(cq_id, mid, sid)
        return

    if action == 'import_confirm':
        if _sender_is_owner(cq):
            _import_confirm(cq_id, mid, sid)
        return

    if action in ('promote1', 'promote2'):
        if _sender_is_owner(cq):
            (_promote_step1 if action == 'promote1' else _promote_step2)(cq_id, mid, sid)
        return

    if action in ('close_live_confirm', 'close_live_cancel'):
        _close_live_callback(cq, cq_id, mid, action, sid)
        return

    if action == 'panic_live_confirm':
        if sid == 'yes':
            telegram.answer_callback(cq_id, 'تم')
            try:
                closed, locked = _run_panic(execution.live_panic, set_manual=True,
                                            followup_delays=PANIC_FOLLOWUP_DELAYS_S if config.PANIC_EXTENDED else ())
                _failed = getattr(closed, 'failed', None) or []
                text = (f"🤖 🛑 قفلنا {len(closed)} صفقة حقيقية وألغينا أوامر البوت بس: {', '.join(closed)} - "
                        f"الوضع رجع MANUAL" if closed else
                        ('🤖 🛑 ⚠️ ما قفلناش أي صفقة - الوضع رجع MANUAL.' if _failed else '🤖 🛑 مفيش صفقات بوت حقيقية مفتوحة أصلاً - الوضع رجع MANUAL.'))   # QA Q2: failures are never reported as closed
                extra = execution.panic_report_lines(closed)
                if extra:
                    text += '\n' + '\n'.join(extra)
                if not locked:
                    text += PANIC_NO_LOCK_NOTE
            except Exception as e:
                log.exception('stop_all failed: %s', e)
                text = f'⚠️ فشل /stop_all: {str(e)[:200]}'
            telegram.edit_message(mid, text, reply_markup=None)
        else:
            telegram.answer_callback(cq_id, 'إلغاء')
            telegram.edit_message(mid, 'تم الإلغاء - صفقات البوت الحقيقية لسه مفتوحة.', reply_markup=None)
        return

    if action == 'e2e_confirm_yes':
        symbol = sid
        if config.EXECUTION_MODE != 'testnet':       # a stale confirm button must not run it after the mode changed
            telegram.answer_callback(cq_id, 'إلغاء')
            telegram.edit_message(mid, f"🧪 EXECUTION_MODE={config.EXECUTION_MODE!r} - /e2e بيشتغل بس لما يكون testnet. اتخطينا.",
                                  reply_markup=None)
            return
        telegram.answer_callback(cq_id, 'تم - شغال...')
        try:
            ok, results = testnet_e2e.run_e2e(execution._TESTNET_CTX, be, symbol, printer=lambda *a, **k: None)
            passed = sum(1 for r_ok, _, _ in results if r_ok)
            lines = [f"🧪 /e2e {symbol}: {'ALL PASSED ✅' if ok else 'SOME FAILED ❌'} ({passed}/{len(results)})"]
            for r_ok, label, detail in results:
                lines.append(f"{'✅' if r_ok else '❌'} {label}" + (f' - {detail}' if detail else ''))
            text = '\n'.join(lines)
        except Exception as e:
            log.exception('/e2e failed: %s', e)
            text = f'⚠️ /e2e crashed: {str(e)[:300]}'
        telegram.edit_message(mid, text, reply_markup=None)
        return

    if action == 'e2e_confirm_no':
        telegram.answer_callback(cq_id, 'إلغاء')
        telegram.edit_message(mid, 'تم الإلغاء.', reply_markup=None)
        return

    if action == 'reset_baseline_confirm':
        if sid == 'yes':
            try:
                with trades.LOCK:
                    baseline = execution.live_snapshot_equity_baseline(STATE, source='manual_reset')
                    _safe_save()
                telegram.answer_callback(cq_id, 'تم ✅')
                telegram.edit_message(mid, f'✅ نقطة بداية رأس المال اتعدلت: {baseline:.2f}$', reply_markup=None)
            except Exception as e:
                log.exception('reset_baseline failed: %s', e)
                telegram.answer_callback(cq_id, 'فشل', show_alert=True)
                telegram.edit_message(mid, f'⚠️ فشل تحديد الرصيد الحقيقي: {str(e)[:200]}', reply_markup=None)
        else:
            telegram.answer_callback(cq_id, 'إلغاء')
            telegram.edit_message(mid, 'تم الإلغاء - نقطة البداية لسه زي ما هي.', reply_markup=None)
        return

    if action == 'default_plan_select':
        plan = sid
        if plan not in trades.EXIT_PLAN_LEGS:
            telegram.answer_callback(cq_id, 'خطة غير معروفة')
            return
        STATE['default_exit_plan'] = plan
        with trades.LOCK:
            _safe_save()
        telegram.answer_callback(cq_id, 'تم ✅')
        telegram.edit_message(mid, _mode_status_text(), reply_markup=_mode_buttons())
        return

    if action == 'mode_select':
        target = sid
        if target not in MODES:
            telegram.answer_callback(cq_id, 'وضع غير معروف')
            return
        current = STATE.get('mode', 'MANUAL')
        if target == current:
            if target == 'MANUAL':
                _set_mode('MANUAL')  # an explicit "stay MANUAL" must also veto a startup resume still checking its gates
            telegram.answer_callback(cq_id, 'أنت فعلاً في الوضع ده')
            return
        if target == 'MANUAL':
            # Switching DOWN to MANUAL never needs confirmation - it only ever makes things
            # safer, and never closes an already-open position (see execution.py's _place_*
            # functions - nothing here touches open positions, just stops NEW ones from using
            # the live engine).
            _set_mode('MANUAL')
            with trades.LOCK:
                _safe_save()
            telegram.answer_callback(cq_id, 'تم')
            telegram.edit_message(mid, _mode_status_text(), reply_markup=_mode_buttons())
            return
        gate_ok, gate_reason = _live_gate_check()
        if not gate_ok:
            telegram.answer_callback(cq_id, 'متقفل', show_alert=True)
            telegram.send(f'⚠️ معرفناش نحول لـ {MODE_LABELS[target]}: {gate_reason}')
            return
        telegram.answer_callback(cq_id, 'تأكيد؟')
        telegram.edit_message(mid, f'⚠️ مؤكد تحويل وضع التنفيذ الحقيقي لـ {MODE_LABELS[target]}؟\n'
                              f'{MODE_DESC[target]}',
                              reply_markup={'inline_keyboard': [[
                                  {'text': '✅ تأكيد', 'callback_data': f'mode_confirm:{target}'},
                                  {'text': '❌ إلغاء', 'callback_data': 'mode_confirm:cancel'}]]})
        return

    if action == 'mode_confirm':
        if sid == 'cancel':
            telegram.answer_callback(cq_id, 'إلغاء')
            telegram.edit_message(mid, _mode_status_text(), reply_markup=_mode_buttons())
            return
        target = sid
        if target not in ('CONFIRM', 'AUTO'):
            telegram.answer_callback(cq_id, 'وضع غير معروف')
            return
        # Re-checked here too (not just at the first step) - defense in depth against the env/key
        # changing in the window between the two button presses.
        gate_ok, gate_reason = _live_gate_check()
        if not gate_ok:
            telegram.answer_callback(cq_id, 'متقفل', show_alert=True)
            telegram.edit_message(mid, f'⚠️ معرفناش نحول لـ {MODE_LABELS[target]}: {gate_reason}', reply_markup=None)
            return
        baseline = None
        if config.LIVE_START_EQUITY is None and STATE.get('live_equity_baseline') is None:
            # First-ever switch to CONFIRM/AUTO with no manual override set: snapshot the real
            # account balance as the equity-stop baseline now, rather than leaving it undefined
            # (or relying on a stale hardcoded placeholder). A failed snapshot blocks the switch -
            # same fail-closed stance as the key-permission gate above, since EQUITY_STOP_PCT
            # would otherwise silently never apply.
            try:
                baseline = execution.live_snapshot_equity_baseline(STATE, source='auto')
            except Exception as e:
                log.exception('auto equity-baseline snapshot failed: %s', e)
                telegram.answer_callback(cq_id, 'متقفل', show_alert=True)
                telegram.edit_message(mid, f'⚠️ معرفناش نحول لـ {MODE_LABELS[target]}: فشل تحديد نقطة بداية رأس '
                                      f'المال من الحساب الحقيقي ({str(e)[:150]}) - جرب تاني.', reply_markup=None)
                return
        if config.MODE_SWITCH_SAFETY_GATES:
            # QA Q5: a manual switch to CONFIRM/AUTO runs the SAME gates a restart-resume runs (equity stop, rolling average, daily loss limit, one-way mode, balance, baseline) and refuses with the reason
            ok_g, why_g, _daily = _resume_safety_gates()
            if not ok_g:
                telegram.answer_callback(cq_id, 'متقفل', show_alert=True)
                telegram.edit_message(mid, f'⚠️ معرفناش نحول لـ {MODE_LABELS[target]}: {why_g}', reply_markup=None)
                return
        _set_mode(target)
        with trades.LOCK:
            _safe_save()
        telegram.answer_callback(cq_id, 'تم ✅')
        baseline_note = f'\n💰 نقطة بداية رأس المال: {baseline:.2f}$' if baseline is not None else ''
        telegram.edit_message(mid, f'✅ الوضع دلوقتي: {MODE_LABELS[target]}\n{MODE_DESC[target]}{baseline_note}',
                              reply_markup=None)
        return

    if action.startswith('live_execute_'):
        plan = action[len('live_execute_'):]
        if plan not in trades.EXIT_PLAN_LEGS:
            telegram.answer_callback(cq_id, 'خطة غير معروفة')
            return
        with trades.LOCK:
            sig = next((s for s in STATE['open'] if s['id'] == sid), None)
            if sig is None:
                telegram.answer_callback(cq_id, 'الإشارة دي خلصت')
                return
            if STATE.get('mode') != 'CONFIRM':
                telegram.answer_callback(cq_id, 'وضع CONFIRM مش شغال دلوقتي', show_alert=True)
                return
            if sig.get('live_status'):
                telegram.answer_callback(cq_id, 'تم التعامل مع هذه الإشارة بالفعل', show_alert=True)
                return
            try:
                deadline = datetime.fromisoformat(sig['entry_deadline'])
            except Exception:
                deadline = None
            if deadline is not None and trades.utcnow() >= deadline:
                telegram.answer_callback(cq_id, 'انتهت نافذة الدخول لهذه الإشارة (ENTRY_WINDOW)', show_alert=True)
                return
            gate_ok, gate_reason = _live_gate_check()
            if not gate_ok:
                telegram.answer_callback(cq_id, f'متقفل: {gate_reason}', show_alert=True)
                return
            # The clicked plan may differ from the signal's send-time default - this click is the
            # authoritative choice for how the real order-execution engine splits its TPs.
            sig['exit_plan'] = plan
            try:
                execution.live_on_signal_sent(STATE, sig, save_fn=_safe_save)
            except Exception as e:
                log.exception('live_execute failed for %s: %s', sid, e)
                telegram.answer_callback(cq_id, f'فشل التنفيذ: {str(e)[:150]}', show_alert=True)
                return
            _safe_save()
            status = sig.get('live_status')
            base = sig.get('message_text') or ''
        if status == 'open':
            telegram.answer_callback(cq_id, 'تم التنفيذ ✅')
            # Plain take/skip only - the "✅ نفّذ" button is gone now that this signal is already
            # live-executed (sig['live_status'] above guards against a stale re-click anyway).
            telegram.edit_message(mid, base + f"\n\n🤖 نُفذت عند {trades.plain(sig.get('live_entry_price', 0))} "
                                  f"(qty {trades.plain(sig.get('live_qty', 0))})",
                                  reply_markup=trades.entry_keyboard(sid, plan=trades.exit_plan(sig)))
        else:
            # Covers the ENTRY_PRICE_MOVE_SKIP_R check (and every other skip/error reason
            # _execute_entry can set) - the single source of truth for that threshold stays in
            # execution.py, this just surfaces whatever reason it recorded.
            reason = sig.get('live_skip_reason') or 'فشل التنفيذ لسبب غير معروف'
            telegram.answer_callback(cq_id, f'مش هيتنفذ: {reason}', show_alert=True)
        return

    with trades.LOCK:
        sig = next((s for s in STATE['open'] if s['id'] == sid), None)
        if sig is None:
            telegram.answer_callback(cq_id, 'الإشارة دي خلصت')
            return

        if action.startswith('take_'):
            plan = action[len('take_'):]
            if plan not in trades.EXIT_PLAN_LEGS:
                telegram.answer_callback(cq_id, 'خطة غير معروفة')
                return
            if trades.status(sig) != 'pending':
                telegram.answer_callback(cq_id, 'الإشارة دي خلصت'); return
            sig['exit_plan'] = plan
            try:
                price_now = _position_price(sig)
            except Exception as e:
                log.warning('price fetch failed for %s: %s', sid, e)
                price_now = None
            note = _already_happened_note(sig, price_now)
            base = sig.get('message_text') or ''
            if sig['remaining'] <= 0:
                # layer A already closed this trade before the user ever answered - mirror the
                # closed outcome instead of leaving it "taken" with a dangling close button.
                reason = {'SL': 'bot_sl', 'TP3': 'bot_tp3', 'TIME': 'bot_time', 'NODATA': 'nodata'}.get(
                    sig.get('exit'), 'bot_closed')
                trades.auto_close_from_bot(sig, None, reason)
                _resolve_journal_pnl(sig)
                text = base + f"\n\n{note}"
                _edit_or_retry_later(sig, text, None)
                telegram.answer_callback(cq_id, 'الصفقة خلصت')
                _safe_save()
                return
            sig['user_status'] = 'taken'
            sig['user_taken_at'] = trades.utcnow().isoformat()
            account_sync.capture_entry_context(sig)
            text = base + '\n\n✅ سجلت إنك دخلت' + (f'\n{note}' if note else '')
            _edit_or_retry_later(sig, text, trades.close_keyboard(sid))
            telegram.answer_callback(cq_id, 'تم ✅')
            # AUDIT v3: MAX_OPEN isn't hard-enforced on the take button (the user trades manually
            # on Binance too, so rejecting it wouldn't actually prevent anything) - just alert if
            # this take pushed real exposure over the advertised cap. Accepted and tracked above
            # regardless of the outcome here.
            account_sync.maybe_warn_real_open_exceeds_max_open(STATE)

        elif action == 'skip':
            if trades.status(sig) != 'pending':
                telegram.answer_callback(cq_id, 'الإشارة دي خلصت'); return
            sig['user_status'] = 'skipped'
            base = sig.get('message_text') or ''
            text = base + '\n\n❌ سجلت إنك مدخلتش'
            _edit_or_retry_later(sig, text, None)
            telegram.answer_callback(cq_id, 'تم ❌')

        elif action == 'close':
            if trades.status(sig) != 'taken':
                telegram.answer_callback(cq_id, 'الإشارة دي خلصت'); return
            if config.CLOSE_LIVE_COMMAND != 'off' and sig.get('live_status') in ('open', 'entering'):
                telegram.answer_callback(cq_id, f"الصفقة دي حقيقية: الزرار مبيقفلهاش. استخدم /close {sig.get('futures') or sig['symbol']} أو /stop_all",
                                         show_alert=True)
                return                                        # A1/F2: nothing changed
            try:
                price = _position_price(sig)
            except Exception as e:
                log.warning('price fetch failed for %s: %s', sid, e)
                telegram.answer_callback(cq_id, 'فشل جلب السعر، جرب تاني'); return
            _close_and_report(sig, price, 'manual')
            telegram.answer_callback(cq_id, 'تم 🚪')

        else:
            telegram.answer_callback(cq_id, 'غير معروف')
            return

        _safe_save()


def _pause_status_text():
    """None when signals are running normally, otherwise a line explaining why they're paused
    (manually via /pause, or automatically by the performance guard)."""
    if not STATE.get('paused'):
        return None
    reason = 'تلقائي بسبب ضعف الأداء' if STATE.get('pause_reason') == 'guard' else 'يدوي'
    return f'⏸ <b>الإشارات الجديدة متوقفة</b> ({reason}) — استخدم /resume للرجوع'


def _liq_status_line():
    """AUDIT v3 / Layer 10: this is the ONLY thing that would have caught the liquidation
    collector silently receiving zero messages for months (the socket itself reported
    'connected' the whole time - see research.py's staleness warning for the other half)."""
    mins = research.liq_minutes_since_last_message()
    if mins is None:
        return '📈 liquidations: لسه مفيش رسالة من الاتصال ده'
    return f'📈 liquidations: آخر رسالة من {mins:.0f} دقيقة'


MODES = ('MANUAL', 'CONFIRM', 'AUTO')
MODE_LABELS = {'MANUAL': '📝 يدوي (MANUAL)', 'CONFIRM': '👆 تأكيد بزر (CONFIRM)', 'AUTO': '🤖 تلقائي كامل (AUTO)'}
MODE_DESC = {
    'MANUAL': 'السلوك الحالي بس: إشارات + مزامنة الحساب. مفيش تنفيذ حقيقي أوتوماتيك.',
    'CONFIRM': 'كل إشارة بتتبعت بيظهر فيها زر "✅ نفّذ" - بيتنفذ بس لو ضغطته جوه نافذة الدخول.',
    'AUTO': 'كل إشارة بتتبعت بتتنفذ تلقائي على الحساب الحقيقي - بدون أي زر.',
}


def _live_gate_check():
    """(ok: bool, reason: str|None) - the hard gate for CONFIRM/AUTO: env LIVE_TRADING_ENABLED
    must be true AND the live trade key must pass its startup apiRestrictions check (futures
    enabled, withdrawals disabled, IP-restricted). Checked fresh every time a switch to CONFIRM/
    AUTO is attempted (both the first step and the confirm step) - Telegram can never override
    this env-controlled gate, and a key whose permissions changed since the last check is caught
    immediately rather than only at the next restart."""
    if not config.LIVE_TRADING_ENABLED:
        return False, 'LIVE_TRADING_ENABLED مش مفعّل في إعدادات Railway.'
    if not (config.BINANCE_LIVE_TRADE_API_KEY and config.BINANCE_LIVE_TRADE_API_SECRET):
        return False, 'مفيش مفتاح تداول حقيقي متظبط (BINANCE_LIVE_TRADE_API_KEY/SECRET).'
    try:
        ok, reasons = live_be.check_live_key_restrictions()
    except Exception as e:
        return False, f'فشل التحقق من صلاحيات المفتاح الحقيقي: {str(e)[:150]}'
    if not ok:
        return False, 'المفتاح الحقيقي مرفوض: ' + '؛ '.join(reasons)
    return True, None


def _resume_safety_gates():
    """(ok, reason, daily_only): every gate a restart-resume (and the A7 resume at the daily reset) needs, re-run RIGHT NOW. daily_only=True means ONLY the daily loss limit refused (all other gates
    passed). Never raises: a failure to verify is a refusal (fail closed)."""
    try:
        gate_ok, gate_reason = _live_gate_check()
        if not gate_ok:
            return False, gate_reason, False
        execution.live_startup_check()
        if execution._LIVE_CTX.blocked.get('hedge'):
            return False, 'حساب Binance الحقيقي مش في One-way Mode (أو معرفناش نتحقق).', False
        live_be.balance()  # must succeed: live_risk_check swallows a failed balance fetch and would skip the equity stop
        if execution.live_equity_baseline(STATE) is None:
            return False, 'نقطة بداية رأس المال مش متحددة.', False
        risk = execution.live_risk_check(STATE)
        if risk.get('force_manual'):
            return False, f"حد أمان متفعّل: {risk.get('force_manual_reason')}", False
        if risk.get('daily_loss_blocked'):
            return False, f"حد الخسارة اليومي متفعّل: {risk.get('daily_loss_reason')}", True
    except Exception as e:
        log.exception('mode resume safety check failed - staying MANUAL: %s', e)
        return False, f'فشل التحقق من شروط الأمان ({str(e)[:120]}).', False
    return True, None, False


RESUME_DAILY_MAX_ATTEMPTS = 3
PENDING_RESUME_MAX_AGE = timedelta(hours=36)       # a remembered auto-return older than this has lapsed (set at a restart, due at the next 00:00 UTC)


def maybe_resume_after_daily_limit():
    """A7 (config.DAILY_LIMIT_AUTO_RESUME, default ON). Called at the start of every hourly cycle. When a planned restart left the mode MANUAL ONLY because the daily loss limit was hit
    (STATE['pending_daily_resume']), then once the UTC day has rolled over: re-run EVERY safety gate (live key, one-way mode, balance, baseline, equity stop, rolling average, and the daily
    limit itself) and put the previous mode back, with ONE message. Any operator/risk mode change in the meantime (_set_mode) cancels it; a refused gate keeps MANUAL and says why
    (retried for up to RESUME_DAILY_MAX_ATTEMPTS cycles, then dropped). Never raises."""
    try:
        with trades.LOCK:
            pend = dict(STATE.get('pending_daily_resume') or {})
            mode = STATE.get('mode')
        if not pend:
            return
        if mode != 'MANUAL' or not config.DAILY_LIMIT_AUTO_RESUME:
            with trades.LOCK:
                STATE.pop('pending_daily_resume', None)
                _safe_save()
            return
        try:
            set_at = datetime.fromisoformat(pend['set_at'])
            reset_day = datetime.fromisoformat(pend['reset_date']).date()
        except Exception:  # noqa: BLE001
            set_at = reset_day = None
        now = trades.utcnow()
        if set_at is None or now - set_at > PENDING_RESUME_MAX_AGE or now.date() > reset_day + timedelta(days=1) or now < set_at - timedelta(minutes=5):
            with trades.LOCK:                                   # malformed, hand-edited, or older than ~36 h (the bot was down, the state restored...): the promise has lapsed
                STATE.pop('pending_daily_resume', None)
                _safe_save()
            telegram.send('ℹ️ الرجوع التلقائي بعد حد الخسارة اليومي اتلغى (الطلب قديم أو مش سليم) - الوضع فاضل MANUAL، استخدم /mode.')
            return
        if now.date().isoformat() < pend.get('reset_date', ''):
            return                                              # the UTC day has not rolled over yet
        gen0 = _MODE_GEN['v']
        ok, why, _ = _resume_safety_gates()                     # network: no lock held
        target = pend.get('mode')
        if ok and target in ('CONFIRM', 'AUTO'):
            with trades.LOCK:
                with _MODE_GEN_LOCK:
                    if _MODE_GEN['v'] != gen0 or STATE.get('mode') != 'MANUAL' or not STATE.get('pending_daily_resume'):
                        return                                  # someone changed the mode meanwhile: leave it
                    STATE['mode'] = target
                    _MODE_GEN['v'] += 1
                STATE.pop('pending_daily_resume', None)
                _safe_save()
            telegram.send(f"✅ حد الخسارة اليومي اتصفّر (00:00 UTC) والوضع رجع {MODE_LABELS.get(target, target)} تلقائي - "
                          f"كل شروط الأمان اتفحصت من جديد وعدّت.")
            return
        attempts = int(pend.get('attempts') or 0) + 1
        with trades.LOCK:
            cur = STATE.get('pending_daily_resume')
            if cur is None:
                return
            if attempts >= RESUME_DAILY_MAX_ATTEMPTS:
                STATE.pop('pending_daily_resume', None)
            else:
                cur['attempts'] = attempts
            _safe_save()
        if attempts == 1 or attempts >= RESUME_DAILY_MAX_ATTEMPTS:
            telegram.send('⚠️ مقدرناش نرجّع الوضع تلقائي بعد ريسيت الحد اليومي: ' + str(why or 'سبب غير معروف')
                          + ('\nوقفنا المحاولة - الوضع فاضل MANUAL، استخدم /mode.' if attempts >= RESUME_DAILY_MAX_ATTEMPTS else '\nهنحاول تاني في الدورة الجاية.'))
    except Exception as e:  # noqa: BLE001
        log.exception('resume after the daily limit failed: %s', e)


def _try_resume_mode(prev_mode, reason, stamp_iso, gen0=None):
    """T0.2: after a PLANNED restart (graceful SIGTERM), put CONFIRM/AUTO back - but only if every
    safety gate re-passes RIGHT NOW. Returns (resumed: bool, why_not: str|None). why_not is None when
    the restart simply wasn't a planned one (crash/unknown/old marker: the existing MANUAL + alert
    path), and a human-readable reason when a planned restart was refused. Never raises: any failure
    to verify is a refusal (fail closed). On success sets STATE['mode'] and saves.
    The command thread is already running while the gate checks make their (slow, retrying) network calls,
    so the final step is a compare-and-set: `gen0` is the _MODE_GEN value captured before the command
    thread started; if ANY operator/risk mode change happened since (e.g. /panic_live), the resume is
    refused instead of overwriting it.
    """
    if reason != 'deploy' or prev_mode not in ('CONFIRM', 'AUTO'):
        return False, None
    if not config.RESUME_MODE_AFTER_PLANNED_RESTART:
        return False, 'الرجوع التلقائي مقفول (RESUME_MODE_AFTER_PLANNED_RESTART=false).'
    try:
        stamp = datetime.fromisoformat(stamp_iso) if stamp_iso else None
        age = (trades.utcnow() - stamp).total_seconds() if stamp is not None else None
    except Exception:
        age = None  # unparseable / timezone-aware / hand-edited: not provably a fresh planned restart
    if age is None:
        return False, None  # no usable timestamp = unknown restart
    if age > config.SHUTDOWN_MARKER_MAX_AGE_SECONDS or age < -60:
        return False, None  # stale (or from the future): not THIS restart's marker
    ok, why, daily_only = _resume_safety_gates()
    if not ok:
        if daily_only and config.DAILY_LIMIT_AUTO_RESUME:
            # A7: every OTHER gate passed; only today's loss limit holds the mode back. Without a restart the mode would simply have stayed and entries resumed after 00:00 UTC by themselves -
            # so remember the previous mode and put it back at the reset (maybe_resume_after_daily_limit re-runs ALL gates first).
            reset = (trades.utcnow().date() + timedelta(days=1)).isoformat()
            with trades.LOCK:
                with _MODE_GEN_LOCK:
                    if gen0 is not None and _MODE_GEN['v'] != gen0:          # the same compare-and-set the normal resume has: an operator /mode or /stop_all during the slow checks wins
                        return False, 'الوضع اتغير يدوي (أو بحد أمان) أثناء التحقق - مش هنرجّعه تلقائي.'
                    STATE['pending_daily_resume'] = {'mode': prev_mode, 'reset_date': reset, 'attempts': 0, 'set_at': trades.utcnow().isoformat()}
                _safe_save()
            return False, (why + f"\nهيرجع {MODE_LABELS.get(prev_mode, prev_mode)} تلقائي بعد 00:00 UTC ({reset}) بعد ما كل شروط الأمان تتفحص من جديد "
                                 f"(لو مش عايز ده ابعت /mode وخليه MANUAL).")
        return False, why
    with trades.LOCK:
        with _MODE_GEN_LOCK:
            if gen0 is not None and _MODE_GEN['v'] != gen0:
                return False, 'الوضع اتغير يدوي (أو بحد أمان) أثناء التحقق - مش هنرجّعه تلقائي.'
            STATE['mode'] = prev_mode
        _safe_save()
    return True, None


def _equity_baseline_status_line():
    """'نقطة البداية: X$ — الحد: Y$' - resolved via execution.live_equity_baseline (config
    override, else the auto-snapshotted baseline kept current against wallet transfers), or a
    note that it hasn't been set yet (it's auto-snapshotted the first time CONFIRM/AUTO is
    switched on - see /mode's mode_confirm handler)."""
    baseline = execution.live_equity_baseline(STATE)
    if baseline is None:
        return 'نقطة بداية رأس المال: لسه متحددتش (هتتحدد تلقائي أول ما تفعّل CONFIRM/AUTO)'
    floor = baseline * (1 - config.EQUITY_STOP_PCT / 100)
    if config.LIVE_START_EQUITY is not None:
        source = '(من LIVE_START_EQUITY)'
    elif STATE.get('live_equity_baseline_source') == 'manual_reset':
        source = '(إعادة ضبط يدوي)'
    else:
        source = '(تلقائي من الحساب)'
    return f'نقطة البداية: {baseline:.2f}$ {source} — الحد: {floor:.2f}$ ({config.EQUITY_STOP_PCT:.0f}%)'


def _default_plan():
    return STATE.get('default_exit_plan', config.DEFAULT_EXIT_PLAN)


def _mode_status_text():
    mode = STATE.get('mode', 'MANUAL')
    live_open = execution.live_open_count(STATE)
    lines = [f'⚙️ <b>وضع التنفيذ الحقيقي: {MODE_LABELS.get(mode, mode)}</b>',
             MODE_DESC.get(mode, ''), '',
             _equity_baseline_status_line(),
             f'الحد الأقصى للصفقات المفتوحة (بوت+يدوي): {config.MAX_OPEN_LIVE}',
             f'صفقات البوت المفتوحة دلوقتي: {live_open}',
             f'أقصى حجم للصفقة: {config.MAX_NOTIONAL_PER_TRADE:.0f}$ | أقصى هامش كلي: {config.MAX_TOTAL_MARGIN:.0f}$',
             f'حد الخسارة اليومي: {config.DAILY_LOSS_LIMIT_R:.1f}R', '',
             f'🎯 خطة الخروج الافتراضية (للإشارات الجديدة + وضع AUTO): {trades.EXIT_PLAN_LABELS[_default_plan()]}']
    gate_ok, gate_reason = _live_gate_check()
    if not gate_ok:
        lines.append(f'\n⚠️ وضع CONFIRM/AUTO متقفل دلوقتي: {gate_reason}')
    return '\n'.join(lines)


def _mode_buttons():
    """Real UX bug: CONFIRM's own label used to start with '✅' too, so once MANUAL's '✅ '
    selection-prefix was added, BOTH buttons showed a checkmark regardless of which mode was
    actually selected - '✅ 📝 يدوي' and '✅ تأكيد بزر' looked equally selected. CONFIRM's label
    now uses a different emoji (👆) that was never used as a selection marker, and the
    selection-only marker itself is '● ' (never otherwise used in any mode's own label)."""
    mode = STATE.get('mode', 'MANUAL')
    default_plan = _default_plan()
    rows = [[{'text': ('● ' if m == mode else '') + MODE_LABELS[m], 'callback_data': f'mode_select:{m}'}]
            for m in MODES]
    rows.append([{'text': ('● ' if p == default_plan else '') + trades.EXIT_PLAN_LABELS[p],
                  'callback_data': f'default_plan_select:{p}'} for p in ('TP1', 'TP2')])
    rows.append([{'text': ('● ' if p == default_plan else '') + trades.EXIT_PLAN_LABELS[p],
                  'callback_data': f'default_plan_select:{p}'} for p in ('TP3', 'CURRENT')])
    return {'inline_keyboard': rows}


def _execution_blocked_by_ownership(fsym, ctx):
    """One exchange position <-> exactly one signal, always. True if `fsym` is already claimed
    by ANOTHER tracked signal still entering/open on this ctx (trades.symbol_claimed_by_engine -
    scans both STATE['open'] and STATE['closed']; a bot-layer close while the real position is
    still open is normal, see its own docstring), by a manual position account_sync already
    knows about (only checked for ctx's that care - ctx.skip_if_manual_position, same flag
    _execute_entry itself uses), or the exchange itself still shows activity there
    (execution.symbol_occupied, fail-safe on a check failure). This gates EXECUTION only - the
    caller is expected to still have created and sent the signal itself regardless; only the
    real testnet/live entry attempt is skipped when this returns True."""
    if trades.symbol_claimed_by_engine(STATE, fsym, ctx.field_prefix):
        return True
    if ctx.skip_if_manual_position and fsym in {p.get('symbol') for p in (STATE.get('manual_positions') or [])}:
        return True
    return execution.enabled(ctx) and execution.symbol_occupied(fsym, ctx)


def _entry_keyboard_for_mode(sig):
    """The existing per-plan take/skip rows, plus two rows of per-plan "👆 نفّذ 🎯 TPx" buttons
    when (and only when) the live mode is CONFIRM - AUTO executes automatically at send time (see
    the caller, using the signal's own exit_plan) and needs no button; MANUAL has no
    live-execution path at all. The CONFIRM buttons may choose a DIFFERENT plan than the one the
    take buttons choose - handle_callback's live_execute_{P} branch sets sig['exit_plan'] to
    whichever one is actually clicked, independent of the take decision."""
    kb = trades.entry_keyboard(sig['id'], plan=trades.exit_plan(sig))
    if STATE.get('mode') == 'CONFIRM':
        def label(p):
            return f'👆 نفّذ {trades.EXIT_PLAN_LABELS[p]}'
        kb['inline_keyboard'].append([{'text': label('TP1'), 'callback_data': f"live_execute_TP1:{sig['id']}"},
                                      {'text': label('TP2'), 'callback_data': f"live_execute_TP2:{sig['id']}"}])
        kb['inline_keyboard'].append([{'text': label('TP3'), 'callback_data': f"live_execute_TP3:{sig['id']}"},
                                      {'text': label('CURRENT'), 'callback_data': f"live_execute_CURRENT:{sig['id']}"}])
    return kb


PNL_NO_POSITION_TEXT = '⚠️ مفيش مركز على البورصة'


def _pnl_from_rows(rows, side):
    """Unrealized PnL of this signal's side out of position_risk rows (already non-zero only).
    One-way rows have position_side BOTH; in hedge mode only the row on the signal's own side counts
    (a manual opposite-side position on the same symbol must not be shown as the bot's PnL).
    None = no matching row."""
    mine = [r['unrealized_pnl'] for r in rows if r.get('position_side', 'BOTH') in ('BOTH', side)]
    return sum(mine) if mine else None


HELP_SHORT = ('📋 <b>الأوامر الأساسية</b>\n'
              '/s لوحة سريعة: كل حاجة في شاشة واحدة\n'
              '/status الصفقات المفتوحة بالتفصيل\n'
              '/stats النتايج\n'
              '/close SYMBOL قفل صفقة (الحقيقية بزر تأكيد)\n'
              '/mode وضع التنفيذ: يدوي / تأكيد / تلقائي\n'
              '/pause وقف الإشارات الجديدة\n'
              '/resume رجوع الإشارات الجديدة\n'
              '/stop_all طوارئ: وقف الدخول وقفل كل صفقات البوت الحقيقية (بتأكيد)\n'
              '/more باقي الأوامر')

LRM = '‎'     # left-to-right mark: keeps a sign / number from jumping around inside Arabic (right-to-left) text


def _n(text):
    """A number (or any ASCII token) shown the same in every client: <code> + LRM so '+0.4R' never renders as '0.4R+' inside Arabic text."""
    return f'<code>{LRM}{text}</code>'


def _dashboard_text():
    """/s: ONE screen - mode, risk guards, today's R, every real open position with its P&L and SL state, the last results. Read-only. State is read under the lock, the exchange afterwards."""
    with trades.LOCK:
        mode = STATE.get('mode', 'MANUAL')
        live_open = [(o.get('futures') or o['symbol'], o['side'], o, bool(o.get('live_sl_missing')) or not o.get('live_sl_client_algo_id')) for o in execution._tracked_open(STATE, execution._LIVE_CTX)]
        recent = sorted((c for c in STATE['closed'] + STATE['open'] if c.get('live_status') == 'closed' and c.get('live_realized_R') is not None),
                        key=lambda c: c.get('live_closed_at') or '', reverse=True)[:3]
        paused = _pause_status_text()
        daily_R = execution.live_daily_realized_R(STATE)
    baseline = execution.live_equity_baseline(STATE)           # NOT under trades.LOCK: it can page through the income history (network) and updates the baseline cursor
    lines = ['📊 <b>لوحة سريعة</b>', f'⚙️ {MODE_LABELS.get(mode, mode)}']
    if paused:
        lines.append(paused)
    cap = config.MAX_OPEN_LIVE
    lines.append(f'🤖 صفقات حقيقية: {_n(f"{len(live_open)}/{cap}")}')
    lines.append(f'📅 النهاردة: {_n(f"{daily_R:+.2f}R")} (الحد {_n(f"-{config.DAILY_LOSS_LIMIT_R:g}R")})')
    try:
        bal, _src = account_sync.get_balance_for_sizing()
        if baseline:
            floor = baseline * (1 - config.EQUITY_STOP_PCT / 100)
            lines.append(f'💰 الرصيد: {_n(f"{bal:.2f}$")} | البداية {_n(f"{baseline:.2f}$")} ({_n(f"{(bal / baseline - 1) * 100:+.1f}%")}) | وقف الأمان {_n(f"{floor:.2f}$")}')
        else:
            lines.append(f'💰 الرصيد: {_n(f"{bal:.2f}$")}')
    except Exception as e:  # noqa: BLE001
        log.warning('/s: balance unavailable: %s', e.__class__.__name__)
        lines.append('💰 الرصيد: ؟ (مقدرتش أقراه دلوقتي)')
    rows = []
    if live_open:
        try:
            rows = execution._LIVE_CTX.be.position_risk()
        except Exception as e:  # noqa: BLE001
            log.warning('/s: position_risk failed: %s', e.__class__.__name__)
            rows = None
        now = trades.utcnow()
        lines.append('')
        for fsym, side, o, no_sl in live_open:
            pnl = None if rows is None else _pnl_from_rows([r for r in rows if r['symbol'] == fsym], side)
            hrs = (now - datetime.fromisoformat(o.get('live_opened_at') or o['entry_time'])).total_seconds() / 3600
            sl = '🚨 من غير SL' if no_sl else 'SL ✅'
            lines.append(f'• {fsym} {side} | {_n(f"{pnl:+.2f}$") if pnl is not None else "؟"} | {_n(f"{hrs:.1f}")} ساعة | {sl}')
    if recent:
        lines.append('')
        lines.append('🏁 آخر النتايج: ' + ' • '.join(f"{c.get('futures') or c['symbol']} {_n(format(c['live_realized_R'], '+.2f') + 'R')}" for c in recent))
    lines.append('')
    lines.append('التفاصيل: /status  /stats  /help')
    return '\n'.join(lines)


def _open_positions_section(header, sigs, p, ctx, now):
    """/status's per-engine section (live or testnet): symbol, side, entry, SL, exit plan, qty,
    hours open, unrealized PnL - read-only (position_risk is a GET), built fresh on every call.
    One account-wide position_risk() call; a signal missing from it is looked up with the SAME
    per-symbol call reconcile uses (the account-wide response can lack a position that really exists -
    seen live: ENAUSDT, no failure logged). PnL text: a number; '؟' only when the lookup itself FAILED;
    PNL_NO_POSITION_TEXT when the exchange confirms no position (tracking and exchange disagree).
    Never hides the position itself - entry/SL/qty/hours don't depend on it."""
    rows_by_symbol = {}
    acct_rows = None
    try:
        acct_rows = ctx.be.position_risk()
        for row in acct_rows:
            rows_by_symbol.setdefault(row['symbol'], []).append(row)
    except Exception as e:
        log.warning('/status: position_risk fetch failed for the %s section: %s', p, e)
    lines = [header]
    for o in sigs:
        fsym = o.get('futures') or o['symbol']
        entry = o.get(f'{p}_entry_price', o['entry'])
        qty = o.get(f'{p}_qty')
        opened_at = o.get(f'{p}_opened_at') or o['entry_time']
        hrs = (now - datetime.fromisoformat(opened_at)).total_seconds() / 3600
        plan = trades.EXIT_PLAN_LABELS[trades.exit_plan(o)]
        pnl = _pnl_from_rows(rows_by_symbol.get(fsym, []), o['side'])
        pnl_txt = f"{pnl:+,.2f}$" if pnl is not None else '؟'
        if pnl is None:
            try:
                own = ctx.be.position_risk(fsym)
                pnl = _pnl_from_rows(own, o['side'])
                if pnl is not None:
                    pnl_txt = f"{pnl:+,.2f}$"
                    log.warning('/status: %s missing from the account-wide %s positionRisk (%s rows) but found '
                                'by the per-symbol call', fsym, p, 'n/a' if acct_rows is None else len(acct_rows))
                elif acct_rows is not None:  # both calls succeeded and agree: no position (a lone empty per-symbol answer stays '؟')
                    pnl_txt = PNL_NO_POSITION_TEXT
                    log.warning('/status: %s has no %s position on the exchange (account-wide rows: %s)',
                                fsym, p, 'n/a' if acct_rows is None else len(acct_rows))
            except Exception as e:
                log.warning('/status: per-symbol position_risk failed for %s (%s): %s', fsym, p, e)
        qty_txt = trades.plain(qty) if qty is not None else '؟'
        try:
            sl_shown = trades._futures_anchor(o)[1]     # T0.5: the SL that really rests on the exchange (futures-anchored), not the spot SL
        except Exception:  # noqa: BLE001
            sl_shown = o['sl']
        lines.append(f"• {fsym} {o['side']} | دخول {trades.plain(entry)} | SL {trades.plain(sl_shown)} | {plan} | "
                     f"qty {qty_txt} | {hrs:.1f} ساعة | PnL {pnl_txt}")
    return '\n'.join(lines)


def handle_message(m):
    txt = (m.get('text') or '').strip()
    low = txt.lower()
    words = low.split()
    if words and words[0].split('@')[0] == '/s':                    # exact '/s' (not /status /stats /shadow /start /stop_all)
        telegram.send(_dashboard_text())
    elif low.startswith('/status'):
        want_testnet = 'testnet' in words[1:]                        # testnet is hidden unless asked for: /status testnet
        with trades.LOCK:
            taken = [o for o in STATE['open'] if trades.status(o) == 'taken' and not trades.is_bot_owned(o)]        # A7: a journal signal that IS a live bot position is shown once, as the bot line below
            pending = [o for o in STATE['open'] if trades.status(o) == 'pending' and not trades.is_bot_owned(o)]
            # T0.5b: _tracked_open scans open + closed (a real position is shown whatever the bot layer says)
            live_open = execution._tracked_open(STATE, execution._LIVE_CTX)
            testnet_open = execution._tracked_open(STATE, execution._TESTNET_CTX) if want_testnet else []
            paused_note = _pause_status_text()
            mode = STATE.get('mode', 'MANUAL')
            if mode == 'AUTO':
                pending = []                 # AUTO executes every signal itself: no 'waiting for your decision' section
        lines = [f'⚙️ وضع التنفيذ الحقيقي: {MODE_LABELS.get(mode, mode)}']
        if paused_note:
            lines.append(paused_note)
        lines.append(_liq_status_line())
        if not taken and not pending and not live_open and not testnet_open:
            lines.append('مفيش صفقات مفتوحة دلوقتي.')
            telegram.send('\n'.join(lines))
            return
        now = trades.utcnow()
        if lines:
            lines.append('')
        if taken:
            lines.append('✅ <b>صفقات داخلها</b>')
            for o in taken:
                hrs = (now - datetime.fromisoformat(o['entry_time'])).total_seconds() / 3600
                lines.append(f"• {o.get('futures') or o['symbol']} {o['side']} | دخول {trades.plain(trades.display_price(o, o['entry']))} | SL {trades.plain(trades.display_price(o, o['sl']))} | "
                             f"أهداف اتحققت {o['hits']}/3 | {hrs:.1f} ساعة")
        if pending:
            if lines:
                lines.append('')
            lines.append('⏳ <b>إشارات لسه منتظرة قرارك</b>')
            for o in pending:
                mins = max(0, (datetime.fromisoformat(o['entry_deadline']) - now).total_seconds() / 60)
                lines.append(f"• {o.get('futures') or o['symbol']} {o['side']} | باقي {mins:.0f} دقيقة للدخول")
        if live_open:
            if lines:
                lines.append('')
            lines.append(_open_positions_section('🤖 <b>صفقات البوت الحقيقية</b>', live_open, 'live',
                                                  execution._LIVE_CTX, now))
        if testnet_open:
            if lines:
                lines.append('')
            lines.append(_open_positions_section('🧪 <b>صفقات Testnet</b>', testnet_open, 'exec',
                                                  execution._TESTNET_CTX, now))
        telegram.send('\n'.join(lines))
    elif low.startswith('/stats'):
        want_testnet = 'testnet' in words[1:]                        # testnet is hidden unless asked for: /stats testnet

        def section(fn, **kw):
            full, d30 = fn(STATE, **kw), fn(STATE, 30, **kw)
            # skip the 30-day block when it's identical to all-time (nothing older than 30 days)
            # or when both are the empty state - no point showing the same numbers twice.
            same = full.split('\n', 1)[-1] == d30.split('\n', 1)[-1]
            return full if same else full + '\n\n' + d30
        cur = MODEL.model_version
        with trades.LOCK:
            has_old = any(c.get('model_version') != cur for c in STATE['closed'])
            user_closed_cur = [c for c in STATE['closed'] if trades.status(c) == 'closed'
                               and c.get('user_R') is not None and c.get('model_version') == cur]
            parts = [f'🆕 <b>نتايج الموديل الحالي ({cur})</b>',
                    section(trades.stats_text, include_version=cur),
                    section(trades.user_stats_text, include_version=cur)]
            plan_text = trades.stats_by_plan_text(user_closed_cur)
            if plan_text:
                parts.append(plan_text)
            if has_old:
                parts += ['🗄 <b>نتايج موديلات قديمة</b>',
                         section(trades.stats_text, exclude_version=cur),
                         section(trades.user_stats_text, exclude_version=cur)]
            has_testnet = execution.enabled() or any(
                c.get('exec_status') == 'closed' for c in STATE['closed'] + STATE['open'])
            if has_testnet and want_testnet:
                parts.append(section(execution.stats_text))
            has_live = execution.live_enabled() or any(
                c.get('live_status') == 'closed' for c in STATE['closed'] + STATE['open'])
            if has_live:
                parts.append(section(execution.live_stats_text))
            text = '\n\n'.join(parts)
        telegram.send(text)
    elif low.startswith('/close'):
        parts = txt.split()
        if len(parts) < 2:
            telegram.send('استخدم: /close SYMBOL [price]')
            return
        price_arg = None
        if len(parts) > 2:
            try:
                price_arg = float(parts[2])
            except ValueError:
                telegram.send('السعر لازم يكون رقم. استخدم: /close SYMBOL [price]')
                return
        if config.CLOSE_LIVE_COMMAND != 'off':
            with trades.LOCK:
                live_sig = trades.find_live_open(STATE, parts[1])
            if live_sig is not None:                       # A1/F2: a real live position - never "closed" by editing the signal record
                _live_close_gate(live_sig)
                return
        with trades.LOCK:
            sig = trades.find_taken(STATE, parts[1])
            if sig is None:
                telegram.send(f'مفيش صفقة داخلها بالاسم {parts[1]}')
                return
            try:
                price = price_arg if price_arg is not None else _position_price(sig)
            except Exception as e:
                log.warning('price fetch failed for /close %s: %s', parts[1], e)
                telegram.send(f'فشل جلب السعر الحالي، جرب تاني أو حدد السعر: /close {parts[1]} <price>')
                return
            r = _close_and_report(sig, price, 'manual')
            _safe_save()
            d = trades.display_decimals(sig)
            telegram.send(f"✅ قفلت {sig.get('futures') or sig['symbol']} عند {trades.fmt(price, d)} | النتيجة {r:+.2f}R")
    elif low.startswith('/plan'):
        parts = txt.split()
        plan = parts[2].upper() if len(parts) > 2 else None
        if len(parts) < 3 or plan not in trades.EXIT_PLAN_LEGS:
            telegram.send('استخدم: /plan SYMBOL TP1|TP2|TP3|CURRENT')
            return
        with trades.LOCK:
            sig = trades.find_open_for_plan(STATE, parts[1])
            if sig is None:
                telegram.send(f'مفيش صفقة مفتوحة بالاسم {parts[1]}')
                return
            old_plan = trades.exit_plan(sig)
            changed = plan != old_plan
            sig['exit_plan'] = plan
            if changed:
                # bumped only on an actual change - see execution._ensure_tp's own comment on why
                # (a fresh client_id for any leg rebalance_tp_legs cancels and later re-wants,
                # never colliding with the now-cancelled order's id).
                sig['exit_plan_version'] = sig.get('exit_plan_version', 0) + 1
            exec_open = sig.get('exec_status') == 'open'
            live_open = sig.get('live_status') == 'open'
            fsym = sig.get('futures') or sig['symbol']
            _safe_save()
        note = ''
        if changed and (exec_open or live_open):
            try:
                if exec_open:
                    execution.rebalance_tp_legs(sig, fsym)
                if live_open:
                    execution.live_rebalance_tp_legs(sig, fsym)
                with trades.LOCK:
                    _safe_save()
                note = '\n✅ أوامر محرك التنفيذ اتعدلت فوراً على الخطة الجديدة.'
            except Exception as e:
                log.warning('rebalance_tp_legs failed for %s: %s', fsym, e)
                note = '\n⚠️ مقدرناش نعدل أوامر المحرك فوراً - هتتصحح تلقائي في أقرب reconcile.'
        telegram.send(f"✅ خطة {fsym} اتغيرت من {trades.EXIT_PLAN_LABELS[old_plan]} "
                      f"لـ {trades.EXIT_PLAN_LABELS[plan]}{note}")
    elif low.startswith('/testtp1'):
        text = ('🧪 <b>تجربة TP1</b>\nده مجرد اختبار، مفيش صفقة حقيقية ومفيش حاجة بتتسجل.\n\n'
                '✅ <b>TESTUSDT</b> وصل TP1 (102.00) +1R\nخليك ماسك الصفقة كاملة، والـ SL زي ما هو.')
        telegram.send(text, reply_markup={'inline_keyboard': [[
            {'text': '🚪 خرجت هنا (TP1)', 'callback_data': 't_exit_tp1:x'},
            {'text': '👍 مكمل', 'callback_data': 't_hold:x'}]]})
    elif low.startswith('/testsignal'):
        text = '🧪 <b>رسالة تجربة</b>\nده مجرد اختبار للأزرار، مفيش صفقة حقيقية ومفيش حاجة بتتسجل.'
        telegram.send(text, reply_markup={'inline_keyboard': [[
            {'text': '✅ دخلت', 'callback_data': 't_take:x'}, {'text': '❌ مدخلتش', 'callback_data': 't_skip:x'}]]})
    elif low.startswith('/pause'):
        with trades.LOCK:
            STATE['paused'] = True
            STATE['pause_reason'] = 'manual'
            _safe_save()
        telegram.send('⏸ وقفت الإشارات الجديدة. التتبع والتقارير مستمرة. /resume للرجوع.')
    elif low.startswith('/resume'):
        with trades.LOCK:
            STATE['paused'] = False
            STATE.pop('pause_reason', None)
            _safe_save()
        telegram.send('▶️ الإشارات الجديدة رجعت تعمل.')
    elif low.startswith('/model'):
        meta = MODEL.meta
        next_retrain = (pd.Timestamp(meta['trained_at']) + pd.Timedelta(days=config.RETRAIN_DAYS)).date()
        train_rows = meta.get('train_rows')
        train_rows_txt = f'{train_rows:,}' if isinstance(train_rows, (int, float)) else 'غير معروف'
        telegram.send(f"🧠 <b>الموديل الحالي</b>\n"
                      f"الإصدار: {MODEL.model_version}\n"
                      f"اتدرب لحد: {meta['trained_at']}\n"
                      f"نوع الفيتشرز: {meta.get('feature_set', 'base')}\n"
                      f"عدد الفيتشرز: {len(MODEL.features)}\n"
                      f"thr_L: {MODEL.thrL:.4f} | thr_S: {MODEL.thrS:.4f}\n"
                      f"صفوف التدريب: {train_rows_txt}\n"
                      f"العملات: {meta.get('coins', 'غير معروف')}\n"
                      f"اتحمل من: {MODEL.dir}\n"
                      f"عدد الأيام من التدريب: {MODEL.age_days}\n"
                      f"إعادة التدريب الجاية (لو AUTO_RETRAIN شغال): {next_retrain}")
    elif low.startswith('/account'):
        # AUDIT v3 / Layer 7: manual_positions is bounded only by however many real positions
        # the user actually has open on Binance right now, not by any config cap - this is the
        # one message that can genuinely exceed Telegram's 4096-char limit.
        telegram.send_long(account_sync.account_text(STATE))
    elif low.startswith('/orders'):
        telegram.send(execution.orders_text(STATE))
    elif low.startswith('/exec_debug'):
        parts = txt.split()[1:]
        if not parts:
            telegram.send('استخدم: /exec_debug SYMBOL [testnet|live]')
            return
        symbol = parts[0].upper()
        engine = parts[1].lower() if len(parts) > 1 else 'testnet'
        ctx = execution._LIVE_CTX if engine == 'live' else execution._TESTNET_CTX
        with trades.LOCK:
            text = execution.debug_orders_text(symbol, STATE, ctx)
        telegram.send_long(text)
    elif low.startswith('/repair_costs'):
        # T0.12: dry-run by default; only the explicit word 'apply' writes. The income fetches run in a worker thread,
        # with no lock held, so the command loop is never blocked.
        toks = txt.lower().split()[1:]
        apply_now = 'apply' in toks
        rows_sym = toks[toks.index('rows') + 1].upper() if 'rows' in toks and toks.index('rows') + 1 < len(toks) else None

        def _repair_job():
            try:
                if rows_sym:
                    telegram.send_long(journal.repair_rows_text(STATE, rows_sym))        # read-only: income rows per trade window
                    return
                rep = journal.repair_costs(STATE, apply=apply_now)
                if apply_now:
                    with trades.LOCK:
                        _safe_save()
                telegram.send_long(journal.repair_text(rep))
            except Exception as e:
                log.warning('repair_costs failed: %s', e)
                telegram.send('⚠️ /repair_costs فشل - التفاصيل في اللوج')
        telegram.send('🧾 بفحص العمولات الحقيقية... ' + ('(تنفيذ فعلي)' if apply_now else '(تجربة بدون تنفيذ)'))
        threading.Thread(target=_repair_job, name='repair_costs', daemon=True).start()
    elif low.startswith('/repair_user_r'):
        # A12: dry-run by default; only the word 'apply' writes. Pure arithmetic on the stored records (no network).
        apply_now = 'apply' in low.split()[1:]
        try:
            rep = journal.repair_user_r(STATE, apply=apply_now)
            if apply_now:
                with trades.LOCK:
                    _safe_save()
            telegram.send_long(journal.repair_user_r_text(rep))
        except Exception as e:  # noqa: BLE001
            log.warning('repair_user_r failed: %s', e)
            telegram.send('⚠️ /repair_user_r فشل - التفاصيل في اللوج')
    elif low.startswith('/e2e'):
        if config.EXECUTION_MODE != 'testnet':
            telegram.send(f"🧪 EXECUTION_MODE={config.EXECUTION_MODE!r} - /e2e بيشتغل بس لما يكون testnet. اتخطينا.")
            return
        parts = txt.split()[1:]
        symbol = parts[0].upper() if parts else testnet_e2e.AUTO
        where = 'عملة فاضية (من غير أي صفقة أو أوامر) هيختارها تلقائياً' if symbol == testnet_e2e.AUTO else symbol
        telegram.send(f"🧪 هيفتح صفقة تستنت صغيرة حقيقية على {where} عشان يتأكد من السلسلة كاملة "
                      f"(دخول/SL/TP/قفل/تنضيف) وهيقفلها تاني فوراً. مؤكد؟",
                      reply_markup={'inline_keyboard': [[
                          {'text': '✅ شغله', 'callback_data': f'e2e_confirm_yes:{symbol}'},
                          {'text': '❌ إلغاء', 'callback_data': 'e2e_confirm_no:x'}]]})
    elif low.startswith('/mode'):
        telegram.send(_mode_status_text(), reply_markup=_mode_buttons())
    elif low.startswith('/reset_baseline'):
        if not execution.live_enabled():
            telegram.send('🤖 التنفيذ الحقيقي متوقف (LIVE_TRADING_ENABLED/المفاتيح) - مفيش نقطة بداية تتعاد ضبطها.')
            return
        if config.LIVE_START_EQUITY is not None:
            telegram.send('⚠️ LIVE_START_EQUITY متظبط صريح في إعدادات Railway - هو اللي بيتحكم في نقطة البداية. '
                          'لو عايز تغيرها لازم تغير أو تمسح الـ env variable ده.')
            return
        current = STATE.get('live_equity_baseline')
        current_txt = f'{current:.2f}$' if current is not None else 'غير محدد لسه'
        telegram.send(f'🔄 هتعيد ضبط نقطة بداية رأس المال من {current_txt} لرصيدك الحقيقي دلوقتي. مؤكد؟',
                      reply_markup={'inline_keyboard': [[
                          {'text': '✅ تأكيد', 'callback_data': 'reset_baseline_confirm:yes'},
                          {'text': '❌ إلغاء', 'callback_data': 'reset_baseline_confirm:no'}]]})
    elif low.startswith('/stop_all') or low.startswith('/panic_live'):      # /stop_all is the name; /panic_live stays as an alias
        if not execution.live_enabled():
            telegram.send('🤖 التنفيذ الحقيقي متوقف (LIVE_TRADING_ENABLED/المفاتيح) - مفيش حاجة تقفلها.')
            return
        extra_txt = (' وهنفحص كمان الدخول اللي لسه جاري وأي مركز بكلاينت-آي-دي بتاع البوت.' if config.PANIC_EXTENDED else '')
        telegram.send('🤖 ⚠️ هتقفل كل صفقات البوت الحقيقية المفتوحة وتلغي أوامره بس (مش أي صفقة يدوية)، '
                      f'وهيرجع الوضع MANUAL أول حاجة.{extra_txt} مؤكد؟',
                      reply_markup={'inline_keyboard': [[
                          {'text': '✅ قفل الكل', 'callback_data': 'panic_live_confirm:yes'},
                          {'text': '❌ إلغاء', 'callback_data': 'panic_live_confirm:no'}]]})
    elif low.startswith('/panic'):
        if not execution.enabled():
            telegram.send('🧪 Testnet متوقف (EXECUTION_MODE != testnet) - مفيش حاجة تقفلها.')
            return
        telegram.send('🧪 Testnet ⚠️ ده بيقفل صفقات التستنت بس (للصفقات الحقيقية استخدم /stop_all). هتقفل كل صفقات التستنت المفتوحة وتلغي كل الأوامر. مؤكد؟',
                      reply_markup={'inline_keyboard': [[
                          {'text': '✅ قفل الكل', 'callback_data': 'panic_confirm:yes'},
                          {'text': '❌ إلغاء', 'callback_data': 'panic_confirm:no'}]]})
    elif low.startswith('/help') or low.startswith('/start'):
        telegram.send(HELP_SHORT)
    elif low.startswith('/more'):
        telegram.send('/status الصفقات المفتوحة (داخلها ومنتظرة قرارك)\n/stats النتايج\n'
                      '/close SYMBOL [price] تقفل صفقة داخلها يدوي\n'
                      '/plan SYMBOL TP1|TP2|TP3|CURRENT تغيير خطة الخروج لصفقة مفتوحة\n'
                      '/pause وقف الإشارات الجديدة فقط (التتبع مستمر)\n/resume رجع الإشارات الجديدة\n'
                      '/model بيانات الموديل الحالي\n/account حساب Binance (رصيد/صفقات مباشرة/يدوية)\n'
                      '/orders صفقات وأوامر Testnet المفتوحة\n/panic قفل كل صفقات Testnet فوراً (بتأكيد)\n'
                      '/stop_all قفل كل صفقات البوت الحقيقية ووقف الدخول (بتأكيد، الاسم القديم /panic_live)\n'
                      '/s لوحة سريعة (كل حاجة في شاشة)\n/mode وضع التنفيذ يدوي/تأكيد/تلقائي\n'
                      '/reset_baseline إعادة ضبط نقطة بداية رأس المال لرصيدك الحالي (بتأكيد)\n'
                      '/status testnet و /stats testnet بيعرضوا صفقات ونتايج Testnet (مخفية افتراضياً)\n'
                      '/exec_debug SYMBOL [testnet|live] فحص قراءة فقط لأوامر العملة الحقيقية مقابل المتوقع\n'
                      '/repair_costs [apply] إعادة حساب عمولات/تمويل الصفقات المقفولة (تجربة بدون تنفيذ، apply بينفذ)\n'
                      '/repair_user_r [apply] تصحيح R لإغلاق يدوي لعملة 1000x (تجربة بدون تنفيذ، apply بينفذ)\n'
                      '/e2e [SYMBOL] فحص تكامل Testnet كامل (دخول/SL/TP/قفل/تنضيف) - بتأكيد\n'
                      '/trades [testnet] [week|month|all|N] سجل الصفقات المقفولة (حقيقي)\n'
                      '/export_trades تحميل كل الصفقات الحقيقية كـ CSV\n'
                      '/research حجم بيانات البحث المجمعة\n/export_research تحميل ملفات البحث\n'
                      '/sendlog [رمز] [عدد] آخر الرسائل اللي البوت بعتها وهل Telegram قبلها\n'
                      '/flags العملات اللي عليها تحذير من Binance (حذف / وسم مراقبة) - البوت مش بيفتح عليها\n'
                      '/health [N] متوقع مقابل فعلي لآخر N صفقة لايف (تأخير الدخول/عمولات)\n'
                      '/backup نسخة احتياطية دلوقتي لجروب BACKUP_CHAT_ID\n'
                      '/restore (ردّ على ملف نسخة احتياطية) استرجاع الحالة - بتأكيد، ومش وقت صفقات مفتوحة\n'
                      '/shadow مقارنة الموديلات المرشّحة بالأساسي (ظل، من غير تداول)\n'
                      '/import_model (ردّ على ملف موديل مرشّح) تسجيله في الظل - بتأكيد، من غير تداول\n'
                      '/spotfeed حالة فيد السبوت (WebSocket) ومعايير التحويل من audit إلى on\n'
                      '/weight وزن طلبات السبوت لكل دقيقة (آخر 48 ساعة) - إحنا ولا غيرنا على نفس الـ IP\n'
                      '/reconcile مطابقة الحساب الحقيقي (مراكز، أوامر SL، دخل 24 ساعة) مع حالة البوت - قراءة بس\n'
                      '/drift فحص تراجع الأداء (الحقيقي والظل مقابل الاختبار) - قراءة واقتراح بس\n'
                      '/promote [الاسم] مقارنة المرشّح بالأساسي وترقيته (بتأكيدين، بشروط دنيا) - /rollback_model الرجوع للموديل السابق\n'
                      '/chatid (في أي جروب) رقم الجروب - ليك إنت بس\n'
                      'البوت بيفحص السوق كل ساعة بعد قفل الشمعة.')
    elif low.startswith('/trades'):
        parts = txt.split()[1:]
        scope = 'real'
        if parts and parts[0].lower() == 'testnet':
            scope = 'testnet'
            parts = parts[1:]
        count_or_period = 20
        if parts:
            arg = parts[0].lower()
            if arg in ('week', 'month', 'all'):
                count_or_period = arg
            elif arg.isdigit():
                count_or_period = int(arg)
            else:
                telegram.send('استخدم: /trades [testnet] [week|month|all|N]')
                return
        with trades.LOCK:
            text = journal.trades_text(STATE, scope, count_or_period)
        telegram.send_long(text)
    elif low.startswith('/export_trades'):
        with trades.LOCK:
            path = journal.export_csv(STATE)
        telegram.send_document(path, caption='كل الصفقات الحقيقية (بوت + يدوي)')
    elif low.startswith('/health'):
        _args = low.split()[1:]
        _num = next((a for a in _args if a.isdigit()), None)
        _n = int(_num) if _num and 0 < int(_num) <= 200 else health.HEALTH_DEFAULT_N
        _prefix = 'exec' if 'testnet' in _args else 'live'
        with trades.LOCK:
            _txt = health.health_command_text(STATE, _n, _prefix)
        telegram.send_long(_txt)
    elif low.startswith('/backup'):
        if _sender_is_owner(m):
            _cmd_backup()
    elif low.startswith('/sendlog'):
        if _sender_is_owner(m):
            telegram.send_long(_sendlog_text(low.split()[1:]))
    elif low.startswith('/flags'):
        telegram.send_long(_feature_flags_text() + '\n\n' + announcements.flags_text())
    elif low.startswith('/shadow'):
        if _sender_is_owner(m):
            _cmd_shadow()
    elif low.startswith('/import_model'):
        if _sender_is_owner(m):
            _cmd_import_model(m)
    elif low.startswith('/spotfeed'):
        if _sender_is_owner(m):
            _sf = _spot_feed()
            telegram.send_long(_sf.status_text() if _sf is not None else SPOTFEED_OFF_TEXT)
    elif low.startswith('/reconcile'):
        if _sender_is_owner(m):
            import reconciler
            reconciler.command(STATE)                                   # A32: read-only; answers at once, the reads run in a background thread
    elif low.startswith('/drift'):
        if _sender_is_owner(m):
            import drift
            drift.command(STATE)                                        # A37: read-only; answers at once, computes in a background thread
    elif low.startswith('/weight'):
        if _sender_is_owner(m):
            import weightlog
            weightlog.flush_current()
            _wrows = weightlog.load()
            telegram.send_long(weightlog.summary_text(_wrows) + ('\n\n' + weightlog.profile_text(_wrows) + '\n\n' + weightlog.decision_text(_wrows) if _wrows else '') + '\n\n' + _fetch_timing_text())
    elif low.startswith('/promote'):
        if _sender_is_owner(m):
            _cmd_promote(m)
    elif (low.split() or [''])[0].split('@')[0] in ('/set_risk', '/set_leverage', '/set_max_trades', '/reset_risk'):
        if _sender_is_owner(m):
            import risk_controls
            _w = (m.get('text') or '').split()
            risk_controls.handle(_w[0].split('@')[0].lower(), _w[1:], telegram.send)      # A55: owner only, flag TELEGRAM_RISK_CONTROLS, two-step confirm
    elif low.startswith('/retire_model'):
        if _sender_is_owner(m):
            _cmd_retire_model(m)
    elif low.startswith('/rollback_model'):
        if _sender_is_owner(m):
            _cmd_rollback_model(m)
    elif low.startswith('/restore'):
        if _sender_is_owner(m):
            _cmd_restore(m)
    elif low.startswith('/export_research'):
        paths = [p for p in (research.PREDICTIONS_CSV, research.FUTURES_CSV, research.LIQUIDATIONS_CSV)
                if os.path.exists(p)]
        if not paths:
            telegram.send('لسه مفيش ملفات بحث.')
            return
        for p in paths:
            telegram.send_document(p)
    elif low.startswith('/research'):
        telegram.send(research.status_text())
    elif low.startswith('/dump'):
        # diagnostic only: raw per-signal data for verifying bot-layer bookkeeping against real
        # Binance candles. Safe/read-only - same chat-id gate as every other command.
        with trades.LOCK:
            lines = [f"DATA_DIR={config.DATA_DIR}  (/data mounted: {os.path.isdir('/data')})",
                    f"open: {len(STATE['open'])}  closed: {len(STATE['closed'])}"]
            lines.append('-- open --')
            for o in STATE['open']:
                lines.append(f"{o.get('futures') or o['symbol']} {o['side']} status={trades.status(o)} "
                            f"sig={o['signal_time'][:16]} entry={o['entry']:.6g} sl={o['sl']:.6g} "
                            f"hits={o['hits']} last_checked={o['last_checked'][:16]}")
            lines.append('-- closed (most recent 60) --')
            for c in STATE['closed'][-60:]:
                lines.append(f"{c.get('futures') or c['symbol']} {c['side']} status={trades.status(c)} "
                            f"sig={c['signal_time'][:16]} entry={c['entry']:.6g} sl={c['sl']:.6g} "
                            f"exit={c.get('exit')} R={c['realized_R']:+.2f} last_checked={c['last_checked'][:16]}")
        telegram.send_long('\n'.join(lines))


def _is_chatid_command(m):
    first = ((m.get('text') or '').strip().split() or [''])[0].lower()
    return first.split('@', 1)[0] == '/chatid'


def _handle_chatid(m):
    """T0.3: reply with the id of the chat the command was sent in - ONLY when the SENDER (message.from,
    not the chat) is the owner. Anyone else gets silence (no hint that the command exists). The id goes
    in the reply and nowhere else: it is never logged."""
    sender = (m.get('from') or {}).get('id')
    owner = str(config.TELEGRAM_CHAT_ID or '').strip()
    chat_id = (m.get('chat') or {}).get('id')
    if sender is None or chat_id is None or not owner or str(sender) != owner:
        return
    telegram.send_to(chat_id, str(chat_id))


def _owner_id_ok():
    """QA #2: the owner id must be a positive integer (a private chat's id = the owner's user id). A group id is negative: nothing is dispatched then."""
    o = str(config.TELEGRAM_CHAT_ID or '').strip()
    return o.isdigit() and int(o) > 0


def _is_forwarded(m):
    return any(m.get(k) for k in ('forward_origin', 'forward_from', 'forward_from_chat', 'forward_date', 'forward_sender_name'))


def dispatch_update(u):
    """QA #2/#10/#11: the ONE gate for everything that arrives from Telegram. Every message and every button press must come from the OWNER (sender id,
    not just the chat), in the owner's chat, with a positive-integer owner id; forwarded messages are ignored. Anyone else gets silence and no state change.
    /chatid keeps its own sender-only check (it works in the backup group too)."""
    if 'callback_query' in u:
        cq = u['callback_query']
        in_owner_chat = str(((cq.get('message') or {}).get('chat') or {}).get('id')) == str(config.TELEGRAM_CHAT_ID)
        if _owner_id_ok() and _sender_is_owner(cq) and in_owner_chat:
            handle_callback(cq)
        return
    m = u.get('message') or {}
    if _is_chatid_command(m):
        _handle_chatid(m)  # works in ANY chat (the backup group), owner-only by SENDER id
    elif _owner_id_ok() and _sender_is_owner(m) and not _is_forwarded(m)             and str(m.get('chat', {}).get('id')) == str(config.TELEGRAM_CHAT_ID):
        handle_message(m)


def commands():
    offset = 0
    if not _owner_id_ok():
        log.error('TELEGRAM_CHAT_ID is not a positive integer (a private chat): no Telegram command will be accepted')
        try:
            telegram.send('🚨 TELEGRAM_CHAT_ID مش رقم موجب (شات خاص): البوت مش هيقبل أي أمر من تليجرام. صحّح القيمة في Railway (الأوامر الطارئة على Binance مباشرة لحد ما تتصلح).')
        except Exception:  # noqa: BLE001
            pass
    while True:
        for u in telegram.get_updates(offset):
            offset = u['update_id'] + 1
            try:
                dispatch_update(u)
            except Exception as e:
                log.exception('update handling failed: %s', e)
        _stale_alert_tick()


def _stale_alert_tick():
    """A79: alert-only. Runs on the Telegram polling thread (independent of the hourly cycle thread, so a stuck cycle is still seen); throttled and never raises."""
    try:
        health.stale_tick(time.time(), watchdog._beats.get('cycle'), STATE.get('last_backup_date'), bool((os.getenv('BACKUP_CHAT_ID') or '').strip()), telegram.send)
    except Exception as e:  # noqa: BLE001
        log.warning('stale alert tick failed: %s', e.__class__.__name__)


_HC_BAN = {'n': 0}           # A28: banned cycles in a row (memory only: a restart starts again at 0)


def _is_ban_only(degraded):
    """A28: True when the cycle was degraded ONLY by a Binance rate-limit ban on the kline fetch (run_cycle's 'market data unavailable: rate-limited (...)').
    A fetch timeout, a missing BTC frame, 'no universe' or an exception are NOT ban-only and keep paging at once."""
    return str(degraded).startswith('market data unavailable: rate-limited (')


def _run_hourly_cycle():
    """One iteration of main()'s hourly loop: run_cycle() plus the optional dead-man heartbeat
    (healthcheck.ping_ok()/ping_fail() - no-op unless HEALTHCHECK_URL is set). Extracted out of
    the while-loop so it's unit-testable without driving main()'s infinite loop."""
    try:
        _CYCLE_RUNNING['v'] = True
        _HOURLY['on'] = True
        maybe_resume_after_daily_limit()                              # A7: BEFORE the cycle, so the 00:00 UTC candle can already be traded; never raises
        degraded = run_cycle()
        watchdog.beat('cycle')                                        # A3: the hourly cycle finished (one dict write, never raises)
        if degraded:       # T0.4f: signals were skipped this cycle - healthchecks must show it, not a green ping
            log.warning('degraded cycle: %s', degraded)
            if config.HEALTHCHECK_BAN_AS_ALIVE and _is_ban_only(degraded):
                _HC_BAN['n'] += 1
                if _HC_BAN['n'] < config.HEALTHCHECK_BAN_FAIL_AFTER:     # A28: alive but banned - a success ping whose body records the ban (resets the period timer, no page); the Nth in a row pages
                    healthcheck.ping_alive(f"alive but banned (ban {_HC_BAN['n']}/{config.HEALTHCHECK_BAN_FAIL_AFTER}): {degraded}"[:200])
                else:
                    healthcheck.ping_fail(f"degraded ({_HC_BAN['n']} banned cycles in a row): {degraded}"[:200])
            else:
                _HC_BAN['n'] = 0
                healthcheck.ping_fail(f'degraded: {degraded}'[:200])
        else:
            _HC_BAN['n'] = 0
            healthcheck.ping_ok()
    except Exception as e:
        _HC_BAN['n'] = 0
        log.exception('cycle failed: %s', e)
        try:
            telegram.send(f'⚠️ خطأ في الدورة: {html.escape(str(e)[:300])}')
        except Exception:
            pass
        healthcheck.ping_fail(str(e)[:200])
    finally:
        _HOURLY['on'] = False
        _EARLY_ATTEMPT['on'] = False
        if _FEED_ONLY['on'] and _FEED_ONLY['fetched']:
            FETCH_TIMING_STATS['feed_ok'] += 1
        _FEED_ONLY.update(on=False, shutdown=False, fetched=False)
        _CYCLE_RUNNING['v'] = False
        _broadcast_rt_sync()                              # A47: watchers for this hour's new cards, closed signals dropped (memory only)


STARTUP_RECONCILE_MAX_WAIT_S = 30


def _startup_live_reconcile():
    """QA Q8 (STARTUP_LIVE_RECONCILE, default off): ONE live reconcile at startup, BEFORE the SL watchdog starts, so a position whose SL went missing while the bot was down is verified/restored
    at once instead of at the first watchdog tick or hourly cycle. Never raises; returns True when it ran."""
    try:
        if not config.STARTUP_LIVE_RECONCILE or not execution.live_enabled():
            return False
        done = threading.Event()

        def run():
            try:
                execution.live_reconcile(STATE)
                with trades.LOCK:
                    _safe_save()
            except Exception as e:  # noqa: BLE001
                log.exception('startup live reconcile failed: %s', e)
            finally:
                done.set()
        threading.Thread(target=run, name='startup-reconcile', daemon=True).start()
        if not done.wait(STARTUP_RECONCILE_MAX_WAIT_S):                   # bounded: a slow or banned exchange must not hold the watchdog back; the reconcile keeps running in its thread
            log.warning('startup live reconcile still running after %ss - the SL watchdog starts now', STARTUP_RECONCILE_MAX_WAIT_S)
        return True
    except Exception as e:  # noqa: BLE001
        log.exception('startup live reconcile failed: %s', e)
        return False


def main():
    log.info('model dir %s, trained %s, features %d', MODEL.dir, MODEL.meta['trained_at'], len(MODEL.features))
    try:
        import risk_controls
        risk_controls.apply_startup()                   # A55: re-apply a saved Telegram risk override (within the ceilings); a no-op unless TELEGRAM_RISK_CONTROLS
    except Exception as e:  # noqa: BLE001
        log.warning('risk override startup failed (%s) - env values stay', e.__class__.__name__)
    log.info(config.effective_flags_line())          # one line: the effective value of every feature flag (also shown by /flags)
    log.info('DATA_DIR=%s  /data mounted=%s  state.json exists=%s  open=%d closed=%d',
             config.DATA_DIR, os.path.isdir('/data'), os.path.exists(trades.PATH),
             len(STATE['open']), len(STATE['closed']))
    # T0.2: persist the CONSUMED shutdown marker (and the forced-MANUAL mode) right away. The pops at import
    # time only changed memory; without this a crash before the first save would leave the old
    # 'deploy' marker + a fresh stamp on disk and the NEXT restart would mistake that crash for a
    # planned one. If the save FAILS we cannot rule that out, so the resume is skipped (fail closed).
    with trades.LOCK:
        _marker_persisted = _safe_save() is not False
    _gen0 = _MODE_GEN['v']  # captured before the command thread exists - see _try_resume_mode
    # start the Telegram command thread first so /help etc. work even if the steps below fail
    threading.Thread(target=commands, daemon=True).start()
    research.start_liquidation_stream()
    try:
        research.load_liq_partial()
    except Exception as e:
        log.exception('loading liquidation partial aggregate failed: %s', e)
    try:
        account_sync.warn_if_live_key_is_not_read_only()
    except Exception as e:
        log.exception('live key permission check failed: %s', e)
    try:
        account_sync.start_user_stream(STATE)
    except Exception as e:
        log.exception('starting account-sync user data stream failed: %s', e)
    try:
        execution.set_persist(_safe_save)
        announcements.start(on_new=_announce_new, on_blind=_announce_blind, on_tick=_announce_tick)    # E1: public announcements only, fail-open
        execution.startup_check()
        execution.recover_orphaned_entries(STATE)  # fast SL/TP recovery after a crash - don't wait for the next hourly cycle
        with trades.LOCK:  # AUDIT v3 / Layer 6: the Telegram command thread is already running by
            _safe_save()   # this point (started a few lines above) - same race as Layer 6's others
        execution.start_user_stream(STATE)
        execution.start_sl_watchdog(STATE)  # dedicated fast SL-retry ticker, independent of the stream/hourly cycle
    except Exception as e:
        log.exception('starting testnet execution engine failed: %s', e)
    try:
        if execution.live_startup_recovery(STATE) is not None:      # follow-up (a): behind LIVE_STARTUP_ORPHAN_RECOVERY (default off); recovery BEFORE the live watchdog starts
            with trades.LOCK:
                _safe_save()
    except Exception as e:
        log.exception('live startup recovery failed: %s', e)
    _startup_live_reconcile()
    try:
        execution.live_start_sl_watchdog(STATE)
    except Exception as e:
        log.exception('starting live SL watchdog failed: %s', e)
    watchdog.start()                                  # A3: a no-op unless WATCHDOG_ENABLED + WATCHDOG_URL + the read-only key; never raises, never touches trades.LOCK
    import weightprobe
    weightprobe.start(SHUTDOWN)                       # A26: a no-op unless WEIGHT_PROBE (read-only weight samples for the fetch-time decision); never raises
    import status_export
    status_export.start(_status_export_facts, SHUTDOWN)   # A35: a no-op unless STATUS_EXPORT_ENABLED + the DASH_R2_* variables + the HMAC secret (read-only dashboard snapshot); never raises
    if config.LIVE_USER_STREAM:                       # default OFF: with it the live reconcile also runs on every order/account event (TP fills seen in seconds, not at the next hourly cycle)
        try:
            execution.live_start_user_stream(STATE)
        except Exception as e:
            log.exception('starting the live user data stream failed: %s', e)
    binance.BAN_NOTIFIER = _notify_ban
    try:
        _sync_model()                       # T1.4a: load the promoted model named by active_model.json (if any) BEFORE the first cycle
    except Exception as e:
        log.warning('model sync at startup failed: %s', e)
    try:
        import futfeed                      # T1.3: futures kline feed for the futures challenger (shadow only); a no-op unless FUTFEED_ENABLED
        futfeed.start(alert_fn=_shadow_alert)
    except Exception as e:
        log.warning('futfeed start failed: %s', e)

    try:
        import spotfeed                     # spot kline WebSocket feed: a no-op unless SPOT_FEED is audit/on
        _sf = spotfeed.start(alert_fn=_spotfeed_alert)
        if _sf is not None and config.SPOT_FEED == 'on':
            if config.SPOTFEED_STARTUP_WAIT_S > 0:
                ok = _sf.wait_universe(config.SPOTFEED_STARTUP_WAIT_S, stop=SHUTDOWN)          # A49: wait for LIVE ticker data, not the copy restored from disk
                log.info('spotfeed: startup universe from the stream %s', 'ready' if ok else f'not ready after {config.SPOTFEED_STARTUP_WAIT_S}s - REST')
            else:
                _sf.wait_ready(10.0)        # the first mini-ticker snapshot, so the startup universe needs no REST when the exchangeInfo copy is cached
    except Exception as e:
        log.warning('spotfeed start failed: %s', e)

    if config.BROADCAST_ENABLED:
        try:
            import broadcast                # A15: the friends' channel (a separate bot; queue + one sender thread; never reads updates)
            broadcast.start()
            if config.BROADCAST_REALTIME:
                import futfeed
                futfeed.TICK_HOOK = broadcast.on_tick       # A47: futfeed's WS thread hands each futures kline update to the watchers
                _broadcast_rt_sync()
                if futfeed.get_feed() is None:
                    log.warning('BROADCAST_REALTIME is on but the futures feed is off (FUTFEED_ENABLED) - candle-close announcements only')
        except Exception as e:  # noqa: BLE001
            log.warning('broadcast start failed (%s)', e.__class__.__name__)

    rows = []
    try:
        rows = refresh_universe(force=True)
    except Exception as e:
        log.exception('startup universe fetch failed: %s', e)
    try:
        _sf = _spot_feed()
        if _sf is not None and rows:
            _train = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
            _sf.set_population(list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows] + [o['symbol'] for o in STATE['open']] + _train)))
    except Exception as e:
        log.warning('spotfeed population at startup failed: %s', e)

    if trades.LOAD_WARNING:
        # trades.load() ran at module-import time, too early for Telegram - warn now that it's up.
        try:
            telegram.send(f'⚠️ {trades.LOAD_WARNING}')
        except Exception as e:
            log.exception('sending state.json recovery warning failed: %s', e)

    startup_mode_loud = False
    startup_mode_note = None          # A2: the resume / "came back MANUAL" notice is folded into the ONE startup message below (it used to be a second message)
    if _STARTUP_MODE_RESET:
        # Same reasoning as LOAD_WARNING above: _pop_startup_mode_reset ran at module-import
        # time, too early for Telegram - the "mode silently came back MANUAL" notice is built now.
        try:
            if not _marker_persisted:
                resumed, why = False, ('مقدرناش نحفظ حالة البوت على الديسك.'
                                       if _STARTUP_MODE_RESET[1] == 'deploy' else None)
            else:
                try:
                    resumed, why = _try_resume_mode(_STARTUP_MODE_RESET[0], _STARTUP_MODE_RESET[1],
                                                    _STARTUP_SHUTDOWN_AT, _gen0)
                except Exception as e:
                    log.exception('planned-restart mode resume crashed - staying MANUAL: %s', e)
                    resumed, why = False, f'فشل غير متوقع ({str(e)[:120]}).'
            if resumed:
                startup_mode_note = _planned_resume_text(_STARTUP_MODE_RESET[0])
            else:
                startup_mode_note = _startup_mode_reset_text(*_STARTUP_MODE_RESET, why=why)
                startup_mode_loud = True                                  # the mode did NOT come back by itself: that one rings
        except Exception as e:
            log.exception('building the startup mode notice failed: %s', e)

    try:
        paused_note = _pause_status_text()
        # Real incident: this showed the env ACCOUNT_BALANCE placeholder (260$) even once account
        # sync had a real Binance balance available (267.50$) - account_sync.get_balance_for_sizing
        # already resolves this correctly (real balance when available, env as fallback) for the
        # signal-sizing messages; the startup message just never called it.
        try:
            balance, balance_source = account_sync.get_balance_for_sizing()
        except Exception as e:
            log.warning('startup balance resolution failed (%s) - falling back to env ACCOUNT_BALANCE', e)
            balance, balance_source = config.ACCOUNT_BALANCE, 'env'
        source_txt = {'binance': '(من Binance، مباشر)', 'env': '(ACCOUNT_BALANCE، مش من Binance)'}.get(balance_source, '')
        startup_text = (f"🤖 <b>بوت الإشارات اشتغل</b>\n"
                        f"العملات اللي بيفحصها: {len(rows)} (حجم تداول ≥ {config.MIN_VOLUME_USD / 1e6:g}M$"
                        f"{'، ولها فيوتشرز' if config.FUTURES_ONLY else ''})\n"
                        f"رصيد {balance:,.2f}$ {source_txt} | مخاطرة {config.RISK_PCT}% | رافعة {config.LEVERAGE:g}x\n"
                        f"أقصى صفقات مفتوحة: يدوي/إشارات {config.MAX_OPEN} | تلقائي حقيقي {config.MAX_OPEN_LIVE}\n"
                        f"الموديل: {MODEL.model_version} (متدرب لحد {MODEL.meta['trained_at'][:10]})\n/s لوحة سريعة | /help للأوامر"
                        + (f"\n\n{paused_note}" if paused_note else '')
                        + (f"\n\n{startup_mode_note}" if startup_mode_note else ''))
        with (contextlib.nullcontext() if startup_mode_loud else telegram.quiet()):       # a clean start is information (silent); a mode that came back MANUAL is an alert (rings)
            sent_id = telegram.send(startup_text)
        if sent_id:
            startup_mode_note = None                              # delivered inside the startup message; otherwise it is sent on its own below
        else:
            log.error('the startup message was NOT delivered (send returned None) - the mode notice, if any, is sent separately')
    except Exception as e:
        log.exception('startup telegram message failed: %s', e)
    if startup_mode_note:                                             # the startup message itself failed: the mode notice must still reach the owner
        try:
            telegram.send(startup_mode_note)
        except Exception as e:  # noqa: BLE001
            log.exception('sending the startup mode notice failed: %s', e)

    if os.getenv('RUN_NOW', '').lower() in ('1', 'true'):
        try:
            run_cycle()
        except Exception as e:
            log.exception('initial cycle failed: %s', e)
        _broadcast_rt_sync()                # A47: watchers for the startup cycle's cards (a no-op with the flag off)

    while not SHUTDOWN.is_set():
        now = trades.utcnow()
        nxt = (now + timedelta(hours=1)).replace(minute=0, second=45, microsecond=0)
        _interruptible_sleep_until(nxt)
        if SHUTDOWN.is_set():
            break
        _run_hourly_cycle()
        try:
            maybe_retrain()
        except Exception as e:
            log.exception('maybe_retrain failed to start: %s', e)
        try:
            maybe_send_daily_report()
        except Exception as e:
            log.exception('maybe_send_daily_report failed: %s', e)
        _start_backup_thread()
    log.info('SHUTDOWN set - leaving main() to save state and release the instance lock')


def _reload_state_after_lock():
    """T0.2c: re-read state.json now that the single-instance lock is HELD. The import-time
    `STATE = trades.load()` is only a placeholder: if an old instance overlapped and we waited on the
    lock, it saved its final state (and the shutdown marker) after we imported. Reloaded IN PLACE so
    every reference to the STATE dict stays valid; markers are consumed again and the mode is forced
    back to MANUAL exactly as at import. Nothing runs between import and here (no threads, streams
    or Telegram), so no work is lost."""
    global _STARTUP_SHUTDOWN_AT, _STARTUP_MODE_RESET
    trades.LOAD_WARNING = None  # the import-time warning described the import-time read
    fresh = trades.load()
    with trades.LOCK:
        STATE.clear()
        STATE.update(fresh)
        _STARTUP_SHUTDOWN_AT = STATE.pop('_last_shutdown_at', None)
        _STARTUP_MODE_RESET = _pop_startup_mode_reset(STATE)
        STATE['mode'] = 'MANUAL'


def _startup_under_lock():
    """Acquire the single-instance lock, THEN load the state. Returns the lock handle, or None if the
    lock could not be taken (the caller must exit without touching anything)."""
    handle = instance_lock.acquire(timeout_seconds=60)
    if handle is not None:
        try:
            _reload_state_after_lock()
        except BaseException:
            instance_lock.release(handle)  # never leave the lock held by a process that is about to die
            raise
    return handle


def _shutdown_cleanup(lock_handle, clean_exit=True):
    """The real cleanup __main__'s `finally` runs on the way out - pulled into its own function
    (rather than living as bare code under `if __name__ == '__main__':`) so tests can exercise it
    directly. Writes a one-shot marker for the NEXT startup's _pop_startup_mode_reset: SIGTERM
    means a normal Railway deploy/restart; reaching here any other way (an exception that
    propagated all the way out of main()) means something crashed. A hard kill (OOM, SIGKILL)
    skips this function entirely, so the marker is correctly absent on the next startup -
    _startup_mode_reset_text treats a missing reason the same as 'crash'."""
    try:
        execution.flush_alerts(8.0)            # item 8: give queued live alerts (if TELEGRAM_ASYNC_LIVE is on) a few seconds to leave before the process exits
    except Exception as e:
        log.warning('alert flush on shutdown failed: %s', e.__class__.__name__)
    try:
        with trades.LOCK:
            # T0.2: 'deploy' (= a PLANNED restart the next startup may resume the mode after) only if
            # SIGTERM arrived AND main() left normally; an exception out of main() after a SIGTERM is a crash.
            STATE['_last_shutdown_reason'] = 'deploy' if (_SIGTERM_RECEIVED['v'] and clean_exit) else 'crash'
            STATE['_last_shutdown_at'] = trades.utcnow().isoformat()
            _safe_save()
    except Exception as e:
        log.exception('final state save on shutdown failed: %s', e)
    instance_lock.release(lock_handle)


if __name__ == '__main__':
    # AUDIT v3: at most one instance may ever run cycles/send Telegram/hold streams/write state -
    # see instance_lock.py for why. Must happen before ANYTHING else (including main()'s own
    # startup Telegram message and stream starts), so acquire it right here, not inside main().
    _lock_handle = _startup_under_lock()
    if _lock_handle is None:
        log.error('could not acquire the single-instance lock within 60s - another instance is '
                  'still running (e.g. an overlapping redeploy) - exiting so Railway restarts us')
        sys.exit(1)
    signal.signal(signal.SIGTERM, _handle_sigterm)
    _clean_exit = False
    try:
        main()
        _clean_exit = True
    finally:
        _shutdown_cleanup(_lock_handle, _clean_exit)
