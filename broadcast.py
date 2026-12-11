"""A15 - the friends' channel. A SEPARATE Telegram bot (its own token, see config) posts to a private channel; friends only read.

ONLY three kinds of message, built from the SIGNAL itself (the signal tracker's view of it), never from Ahmed's trades:
  1. a new signal card (symbol, LONG/SHORT, entry, SL, targets of the default exit plan, the 48 h line)
  2. a target hit
  3. an SL hit
plus ONE fixed disclaimer, sent first.

Privacy by construction: every text is built from `_view(sig)` - a copy holding ONLY the signal's own market fields (symbol, side, entry, SL, TPs, tick, price scale, futures anchor,
entry time, plan). Nothing else of the signal record (live / testnet / user status, qty, $, balance, mode, take/skip) is ever read here, so it cannot leak into a message.

Isolation: the hooks (on_signal / on_event) only build a string and put it on a bounded in-memory queue (no network, never raises, no trades.LOCK needed). A single daemon thread
sends, rate-limited. Any failure is logged by exception class only (the token is part of the request URL and must never reach a log) and is dropped: it can never delay or change
trading or Ahmed's messages. This module NEVER reads updates (no polling, no webhook) and has no command handler. BROADCAST_ENABLED defaults to false.
"""
import hashlib
import json
import logging
import os
import queue
import threading
import time
from datetime import datetime, timedelta

import requests

import config
import trades

log = logging.getLogger('broadcast')

API = 'https://api.telegram.org/bot{}/sendMessage'
DISCLAIMER = 'مش نصيحة مالية - كل واحد مسؤول عن قراره وفلوسه - النتايج اللي فاتت مش ضمان'
STATE_FILE = 'broadcast_state.json'
STATE_KEEP = 300                  # signals remembered (card queued, targets announced, SL announced)
QUEUE_MAX = 100
MIN_GAP_S = 3.0                   # a channel allows ~20 messages a minute: stay well below
MAX_TRIES = 3
RETRY_AFTER_CAP_S = 30.0

_VIEW_KEYS = ('id', 'symbol', 'futures', 'side', 'entry', 'sl', 'tick', 'price_scale', 'entry_fut', 'entry_time', 'exit_plan')

_q = queue.Queue(maxsize=QUEUE_MAX)
_lock = threading.RLock()         # the in-memory state + the thread start (never held across IO or network)
_io_lock = threading.Lock()       # the state file write
_thread = None
_state = None


def enabled():
    return bool(config.BROADCAST_ENABLED and config.BROADCAST_BOT_TOKEN and config.BROADCAST_CHAT_ID)


# ---------------------------------------------------------------- state (its own file, never the trading state)
def _path():
    return os.path.join(config.DATA_DIR, STATE_FILE)


def _load():
    global _state
    if _state is not None:
        return _state
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        _state = d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        _state = {}
    _state.setdefault('disclaimer_ok', False)
    _state.setdefault('sigs', {})
    return _state


_LABELS = {}      # A64: queued text -> 'card <id>' / 'tp1 <id> (real-time)', for the sent / failed log line only
_UNSENT = {}      # QA #18: text -> (signal id, 'sl' | target number) of a hit/SL message that is queued but not yet sent


def _persisted_view():
    """The state as it goes to the DISK: a hit/SL flag set in memory for a message that has not been sent yet is NOT written (QA #18). After a crash the candle-close check then
    still announces it (late, never lost); a message that was attempted is marked. At-most-once per attempt: a message that was sent but whose save did not happen can repeat only
    if the process dies between the send and the save. Caller holds _lock."""
    view = json.loads(json.dumps(_state))
    for sid, what in list(_UNSENT.values()):
        rec = (view.get('sigs') or {}).get(sid)
        if rec is None:
            continue
        if what == 'sl':
            rec['sl'] = False
        elif what in rec.get('hits', []):
            rec['hits'].remove(what)
    return view


def _save():
    """Snapshot under _lock (a dict dump, no IO), the write itself under _io_lock only: a slow disk can never hold _lock, which the trading cycle's hooks take."""
    global _state
    try:
        with _lock:
            blob = json.dumps(_persisted_view())
        with _io_lock:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            tmp = _path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(blob)
            os.replace(tmp, _path())
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: state not saved (%s)', e.__class__.__name__)


def _reset_for_tests():
    global _state, _thread
    _state, _thread = None, None
    _UNSENT.clear()
    _LABELS.clear()
    _SEEN_TICK.clear()
    while True:
        try:
            _q.get_nowait()
        except queue.Empty:
            break


# ---------------------------------------------------------------- the only fields a message may use
def _view(sig):
    """A copy of the signal's OWN market fields. Everything else on the record is deliberately not copied."""
    v = {k: sig.get(k) for k in _VIEW_KEYS}
    v['tp'] = list(sig['tp'])
    return v


def _prices(v):
    """(entry, sl, [tp1, tp2, tp3], decimals) on the futures contract's scale (1000x symbols too)."""
    e, sl, tps = trades._futures_anchor(v)
    d = trades.decimals(v['tick'] * (v.get('price_scale') or 1) if v.get('tick') else v.get('tick'), e)
    return e, sl, tps, d


def _words(plan):
    legs = trades.EXIT_PLAN_LEGS[plan]
    return legs, trades._LEG_WORDS.get(len(legs), [f'{f * 100:.0f}%' for _, f in legs])


def card_text(sig):
    v = _view(sig)
    plan = v.get('exit_plan') or 'CURRENT'
    legs, words = _words(plan)
    e_disp, sl_disp, tp_disp, d = _prices(v)
    s = 1 if v['side'] == 'LONG' else -1
    pct = lambda p: f"{(p / v['entry'] - 1) * 100 * s:+.2f}%"             # noqa: E731
    fut = v.get('futures') or v['symbol']
    head = '🟢 <b>LONG</b>' if s == 1 else '🔴 <b>SHORT</b>'
    expire = datetime.fromisoformat(v['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    lines = [f'{head}  <b>{fut}</b>', '',
             f"💵 <b>الدخول:</b> <code>{trades.fmt(e_disp, d)}</code>",
             f"🛑 <b>Stop Loss:</b> <code>{trades.fmt(sl_disp, d)}</code>  ({pct(v['sl'])})"]
    for (n, _frac), word in zip(legs, words):
        lines.append(f"🎯 <b>{trades.target_name(plan, n)}:</b> <code>{trades.fmt(tp_disp[n - 1], d)}</code>  ({pct(sig['tp'][n - 1])}، +{n}R)  ← {word}")
    lines.append(f"⌛ لو ما وصلش لحد {trades.local(expire)} اقفل اللي فاضل (48 ساعة)")
    return '\n'.join(lines)


def hit_text(sig, plan, n):
    v = _view(sig)
    legs, words = _words(plan)
    _e, _sl, tp_disp, d = _prices(v)
    fut = v.get('futures') or v['symbol']
    tail = words[[k for k, _ in legs].index(n)]
    return f"🎯 <b>{fut}</b>: {trades.target_name(plan, n)} اتحقق عند <code>{trades.fmt(tp_disp[n - 1], d)}</code> (+{n}R) ← {tail}"


def sl_text(sig, plan, hits):
    fut = sig.get('futures') or sig['symbol']
    t = f"🛑 <b>{fut}</b>: ضرب الـ SL"
    if hits:
        names = ' و'.join(trades.target_name(plan, n) for n in sorted(hits))
        t += f" (بعد ما {names} اتحقق)"
    return t


# ---------------------------------------------------------------- hooks (never raise, no network)
def on_signal(sig):
    """A new signal card was sent to Ahmed: queue the friends' version (once per signal)."""
    try:
        if not enabled():
            return
        with _lock:
            st = _load()
            if sig['id'] in st['sigs']:
                return
            text = card_text(sig)
            st['sigs'][sig['id']] = {'plan': sig.get('exit_plan') or 'CURRENT', 'hits': [], 'sl': False}
            for k in list(st['sigs'])[:-STATE_KEEP]:
                st['sigs'].pop(k, None)
        _enqueue(text, label=f"card {sig['id']}")
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: card not queued (%s)', e.__class__.__name__)


# ---------------------------------------------------------------- A47: near real-time targets / SL from the futures kline stream (BROADCAST_REALTIME)
_SEEN_TICK = []                   # A64: one log line when the first update for a watched coin arrives
_W = {}                           # futures symbol -> {signal id: watcher}; built ONLY from the signal's own view (privacy unchanged)
HOUR_MS = 3600 * 1000


def rt_enabled():
    return bool(enabled() and getattr(config, 'BROADCAST_REALTIME', False))


def _ms(iso):
    t = datetime.fromisoformat(iso)
    if t.tzinfo is None:
        from datetime import timezone
        t = t.replace(tzinfo=timezone.utc)
    return int(t.timestamp() * 1000)


def _watcher(sig, rec):
    v = _view(sig)
    _e, sl, tps, _d = _prices(v)
    start = _ms(v['entry_time'])
    done = max([int(sig.get('hits') or 0)] + [int(n) for n in rec['hits']])
    return {'v': v, 'side': 1 if v['side'] == 'LONG' else -1, 'sl': float(sl), 'tps': [float(x) for x in tps], 'k': done,
            'start': start, 'end': start + trades.MAX_HOLD * HOUR_MS}


def rt_sync(open_sigs):
    """Called at startup and after every hourly / startup cycle: the watchers = the open signals whose card the friends saw and whose SL was not
    announced yet. A bad signal is skipped alone. Never raises, no IO.
    By design (Ahmed 2026-12-08) the channel follows the FUTURES price in real-time order, the tracker the SPOT closed candle with stop-first: the two can
    differ (a futures-only wick to the SL; a target then the SL inside one hour) - the tracker's stats are unchanged. The watcher ends 48 clock hours after
    the entry; later hours (missing bars) fall back to the candle-close announcements."""
    try:
        if not rt_enabled():
            _W.clear()
            return
        with _lock:
            st = _load()
            new = {}
            for sig in open_sigs:
                try:
                    rec = st['sigs'].get(sig.get('id'))
                    if rec is None or rec['sl'] or (sig.get('remaining', 1) <= 0):
                        continue
                    w = _watcher(sig, rec)
                    if w['k'] >= 3:
                        continue
                    new.setdefault(w['v'].get('futures') or w['v']['symbol'], {})[sig['id']] = w
                except Exception as e:  # noqa: BLE001
                    log.warning('broadcast: no real-time watcher for %s (%s)', sig.get('id'), e.__class__.__name__)
            changed = {(s, i) for s, d in new.items() for i in d} != {(s, i) for s, d in _W.items() for i in d}
            _W.clear()
            _W.update(new)
        if changed:
            log.info('broadcast: real-time watching %d signal(s) on %d futures symbol(s)', sum(len(d) for d in new.values()), len(new))
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: real-time watchers not synced (%s)', e.__class__.__name__)


def on_tick(sym, t_ms, high, low):
    """A47: one futures kline update (running or closed) from futfeed's WebSocket thread: memory only, never raises, never blocks on IO.
    SL is checked before the targets within one update (the tracker's rule for the same candle); after the SL no target is announced."""
    try:
        ws = _W.get(sym)
        if not ws:
            return
        if not _SEEN_TICK:
            _SEEN_TICK.append(sym)
            log.info('broadcast: real-time updates are arriving (first: %s)', sym)
        fire = []
        with _lock:
            for sid, w in list(ws.items()):
                if t_ms < w['start']:
                    continue
                if t_ms >= w['end']:
                    ws.pop(sid, None)
                    continue
                s = w['side']
                if (s == 1 and low <= w['sl']) or (s == -1 and high >= w['sl']):
                    fire.append((w['v'], 'sl'))
                    ws.pop(sid, None)
                    continue
                while w['k'] < 3:
                    tp = w['tps'][w['k']]
                    if (s == 1 and high >= tp) or (s == -1 and low <= tp):
                        w['k'] += 1
                        fire.append((w['v'], f"tp{w['k']}"))
                    else:
                        break
                if w['k'] >= 3:
                    ws.pop(sid, None)
        for v, kind in fire:
            on_event(v, {'kind': kind, 'rt': True})
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: real-time check failed (%s)', e.__class__.__name__)


def on_event(sig, ev):
    """A signal-tracker event (trades.update): a target hit or the SL, only for a signal whose card the friends saw, once each."""
    try:
        if not enabled():
            return
        kind = ev.get('kind')
        if kind not in ('tp1', 'tp2', 'tp3', 'sl'):
            return
        with _lock:
            st = _load()
            rec = st['sigs'].get(sig['id'])
            if rec is None:
                return
            plan = rec['plan']
            if kind != 'sl' and rec['sl'] and getattr(config, 'BROADCAST_REALTIME', False):
                return                                      # A47: the stream already announced the SL - a later candle-close target is not announced
            if kind == 'sl':
                if rec['sl']:
                    return
                rec['sl'] = True
                text = sl_text(sig, plan, list(rec['hits']))
                mark = (sig['id'], 'sl')
            else:
                n = int(kind[2])
                if n in rec['hits'] or n not in dict(trades.EXIT_PLAN_LEGS[plan]):
                    return                                  # a level the default plan does not close at is not announced
                rec['hits'].append(n)
                text = hit_text(sig, plan, n)
                mark = (sig['id'], n)
        _enqueue(text, mark, label=f"{kind} {sig['id']} ({'real-time' if ev.get('rt') else 'candle close'})")
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: event not queued (%s)', e.__class__.__name__)


def _enqueue(text, mark=None, label=''):
    if label:
        _LABELS[text] = label
        for k in list(_LABELS)[:-QUEUE_MAX]:
            _LABELS.pop(k, None)
    if mark is not None:
        with _lock:
            _UNSENT[text] = mark
    try:
        _q.put_nowait(text)
    except queue.Full:
        try:
            dropped = _q.get_nowait()                     # the oldest message goes: a stuck channel must never grow memory
            with _lock:
                _UNSENT.pop(dropped, None)
            _q.put_nowait(text)
        except Exception:  # noqa: BLE001
            pass
    _ensure_thread()


# ---------------------------------------------------------------- the sender
def _post(text):
    """One sendMessage. Returns (ok, retry_after_s). Logs the exception CLASS / the HTTP status only."""
    try:
        r = requests.post(API.format(config.BROADCAST_BOT_TOKEN),
                          json={'chat_id': config.BROADCAST_CHAT_ID, 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}, timeout=15)
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: send failed (%s)', e.__class__.__name__)
        return False, 0.0
    if r.status_code == 200:
        try:                                             # A64: where it went and what it was - a wrong destination shows at once (the chat id and the credential are never logged)
            res = (r.json() or {}).get('result') or {}
            chat = res.get('chat') or {}
            log.info('broadcast: sent %s to %s \'%s\' (message %s)', _LABELS.pop(text, 'disclaimer' if text == DISCLAIMER else 'message'), chat.get('type'),
                     str(chat.get('title') or '')[:60], res.get('message_id'))
        except Exception:  # noqa: BLE001
            log.info('broadcast: sent %s', _LABELS.pop(text, 'message'))
        return True, 0.0
    ra = 0.0
    if r.status_code == 429:
        try:
            ra = float((r.json().get('parameters') or {}).get('retry_after') or 0)
        except Exception:  # noqa: BLE001
            ra = 0.0
    try:
        why = str((r.json() or {}).get('description') or '')[:120]            # Telegram's short reason ('Bad Request: chat not found'); it never contains the credential
    except Exception:  # noqa: BLE001
        why = ''
    if config.BROADCAST_BOT_TOKEN:
        why = why.replace(config.BROADCAST_BOT_TOKEN, '***')
    log.warning('broadcast: send refused (HTTP %s) %s [%s]', r.status_code, why, _LABELS.get(text, ''))
    return False, ra


def _send_with_retry(text, sleep):
    for attempt in range(MAX_TRIES):
        ok, ra = _post(text)
        if ok:
            return True
        if attempt + 1 < MAX_TRIES:
            sleep(min(ra, RETRY_AFTER_CAP_S) if ra else 2.0 * (attempt + 1))
    return False


def _chat_mark():
    return hashlib.sha256(str(config.BROADCAST_CHAT_ID).encode('utf-8')).hexdigest()[:12]


def send_one(text, sleep=time.sleep):
    """The disclaimer goes first, once. Until it has been delivered nothing else is sent (the message is dropped and logged)."""
    chat = _chat_mark()
    with _lock:
        st = _load()
        if st['disclaimer_ok'] and st.setdefault('disclaimer_chat', chat) != chat:
            st['disclaimer_ok'] = False                   # A64: another chat id than the one that got it: it gets the disclaimer first
        done = st['disclaimer_ok']
    if not done:
        if not _send_with_retry(DISCLAIMER, sleep):
            log.warning('broadcast: disclaimer not delivered - message dropped')
            return False
        with _lock:
            st['disclaimer_ok'] = True
            st['disclaimer_chat'] = chat
        _save()
        log.info('broadcast: disclaimer delivered')
        if text == DISCLAIMER:
            return True
        sleep(MIN_GAP_S)
    elif text == DISCLAIMER:
        return True                                       # already delivered earlier
    return _send_with_retry(text, sleep)


def _loop():
    while True:
        text = _q.get()
        try:
            if enabled():
                send_one(text)
        except Exception as e:  # noqa: BLE001
            log.warning('broadcast: sender error (%s)', e.__class__.__name__)
        with _lock:
            _UNSENT.pop(text, None)                          # QA #18: marked only AFTER the send was attempted
        _save()                                              # written HERE (the sender thread); the trading cycle's hooks never write the file
        time.sleep(MIN_GAP_S)


def _ensure_thread():
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_loop, name='broadcast', daemon=True)
        _thread.start()


def start():
    """At startup: when enabled, queue the disclaimer so it is the first thing the channel gets. Never raises."""
    try:
        if not enabled():
            if config.BROADCAST_ENABLED:
                log.warning('broadcast: BROADCAST_ENABLED is on but the bot token or the chat id is missing - off')
            return False
        with _lock:
            st = _load()                                         # the state file is read once, here at startup
            need = not st['disclaimer_ok'] or st.get('disclaimer_chat', _chat_mark()) != _chat_mark()
        if need:
            _enqueue(DISCLAIMER)
        log.info('broadcast: friends channel enabled')
        return True
    except Exception as e:  # noqa: BLE001
        log.warning('broadcast: start failed (%s)', e.__class__.__name__)
        return False
