"""Order-execution engine - testnet (phase 2) AND live (phase 3), the SAME engine logic reused
via a `ctx` object injected into every function, defaulting to the testnet context so every
pre-existing call site (bot.py, tests, tools/testnet_e2e.py) is unaffected and behaves exactly as
before. Auto-executes a signal on the exchange `ctx.be` points to: MARKET entry sized with the
same risk logic as the signal message (trades.sizing/_futures_anchor - untouched, only read),
protective SL (Algo Order STOP_MARKET closePosition) and TP2/TP3 (reduceOnly LIMIT) orders, 48h
forced exit, and hourly + stream-triggered reconciliation (restores a missing SL, cleans up orphan
orders, never touches a position the bot didn't open).

This is a THIRD, fully independent bookkeeping layer (sig['exec_*']/sig['live_*'] fields,
depending on ctx.field_prefix) - it never reads or writes trades.py's bot layer (layer A: SL/TP/
48h math, untouched) or its user layer (layer B: user_status/user_R/...), and never touches
account_sync.py's phase-1 fields (real_*, binance_matched, manual_positions) or its LIVE
READ-ONLY keys. The phase-1 read-only sync keeps running exactly as before, against the live
account, regardless of this module's state.

Why `ctx` threading instead of a class: the existing test suite monkeypatches this module's OWN
globals directly (execution._blocked, execution._place_protective_orders, ...) and relies on one
module-level function calling another BY BARE NAME so the monkeypatch takes effect (normal Python
module-global semantics). A class's `self.method()` call does NOT go through the module's global
namespace, so it would silently stop honoring those monkeypatches. Keeping every function at
module level, each taking a trailing `ctx=_TESTNET_CTX` default, preserves both: existing callers
need no changes, and the engine logic genuinely is the same code for live (see PHASE3_PROGRESS.md
batch 1/2 for the full rationale and the real bug this caught - _cancel_all_bot_orders' blanket
cancel, safe on testnet, unsafe on live where manual orders can coexist on the same symbol).

Hooks (called from bot.py, each independently wrapped in try/except so a failure here can never
affect the signal loop, the bot-layer SL/TP/48h tracking, or phase-1's live sync):
  on_signal_sent(st, sig, save_fn=None, ctx=...)   right after a new signal is sent
  on_bot_event(st, sig, ev, ctx=...)               for each bot-layer event (sl/tp1/tp2/tp3/time)
  reconcile(st, ctx=...)             once per hourly cycle, and (debounced) on every stream event
  startup_check(ctx=...), start_user_stream(st, ctx=...)   called once from bot.main()
  orders_text(st, ctx=...), stats_text(st, days=None, ctx=...), panic(st, ctx=...)
Each has a live_* counterpart below (live_on_signal_sent, live_reconcile, ...) that simply calls
the same function with ctx=_LIVE_CTX.
"""
import contextlib
import html
import json
import logging
import math
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_UP, Decimal

import account_sync
import announcements
import binance_execution as be
import binance_live_execution as live_be
import config
import health
import journal
import telegram
import trades
import watchdog

log = logging.getLogger('execution')

RECONNECT_DELAY_SECONDS = 5
MAX_TP_RESTORE_ATTEMPTS = 3  # give up restoring a missing TP after this many failed attempts, alert once, keep the SL untouched
MAX_SL_RESTORE_ATTEMPTS = 3  # unlike a TP, "give up" on the SL means closing the position at market instead -
                              # it is the one thing that must never simply stay missing (see _ensure_protective_orders_present)

# Statuses that mean an order found by a single-order existence query (query_order/
# query_algo_order) is GENUINELY GONE - cancelled, expired, or rejected, with nothing left
# protecting or acting on the position - found the hard way (Layer-9 simulation, a live position
# stuck unprotected for 46+ real days): the existence check alone ("does a record with this
# clientOrderId exist at all") is TRUE forever once an id has ever been used, even long after
# that exact order was genuinely cancelled for a completely unrelated, legitimate reason (Binance
# returns a CANCELED order by id just like an open one). Treating "exists at all" as "still
# confirmed protecting" let _ensure_sl/_ensure_tp report false success on every single reconcile
# pass forever, never re-placing the real missing protection and never escalating to the
# force-close safety net either (since it never counted as a FAILURE).
# Deliberately a DEAD-status blacklist, not an active-status whitelist: a FILLED order is just as
# "already handled, never re-place" as a still-resting NEW one - re-placing a genuinely filled
# leg would be the exact over-commit/double-exit bug this whole investigation started from. Only
# a status that means literally nothing happened (cancelled/expired/rejected) should trigger a
# fresh placement attempt; that safely falls back to the ERR_DUPLICATE_ORDER "already handled"
# path below if it turns out the order genuinely is still there after all, so the only cost of a
# wrong guess here is a redundant query, never a missed one. Covers both of Binance's real
# spellings for the algo-order case ('CANCELLED' vs the order-level 'CANCELED').
_ORDER_DEAD_STATUSES = {'CANCELED', 'CANCELLED', 'EXPIRED', 'REJECTED'}
# B1: Binance's other algo statuses (ALGO_UPDATE docs): TRIGGERING = condition met, forwarded to the matching engine; TRIGGERED = placed in the engine;
# FINISHED = the triggered order was filled OR cancelled there. An SL in one of these has FIRED: if the position is still open it protects nothing.
_ALGO_FIRED_STATUSES = {'TRIGGERING', 'TRIGGERED', 'FINISHED'}


class _Ctx:
    """Everything that differs between the testnet and live engines. Two long-lived instances
    below (_TESTNET_CTX, _LIVE_CTX) - never construct another one; functions compare `ctx is
    _TESTNET_CTX`-style identity nowhere, only read its fields, so this is just a parameter
    bundle, not a polymorphism point."""

    def __init__(self, *, be, field_prefix, telegram_prefix, max_open_attr, ws_base_attr, scope_cancels_to_signal,
                 open_count_fn=None, skip_if_manual_position=False, on_fill=None, check_daily_loss=False,
                 stats_label=None):
        self.be = be
        self.field_prefix = field_prefix
        self.telegram_prefix = telegram_prefix
        # /stats section header - defaults to telegram_prefix when not given (testnet); live uses
        # the longer "🤖 حقيقي (بوت)" here without making every per-trade message that verbose.
        self.stats_label = stats_label
        # Both read fresh via config on every access (properties below), never cached at
        # construction time - the pre-refactor code always read config.MAX_OPEN_TESTNET etc.
        # fresh at the point of use, and a monkeypatched test (or, in principle, config reloaded
        # at runtime) must keep seeing that.
        self.max_open_attr = max_open_attr
        self.ws_base_attr = ws_base_attr
        self.scope_cancels_to_signal = scope_cancels_to_signal
        # MAX_OPEN counting: testnet counts only the bot's own tracked positions (default, below).
        # Live counts bot + manual real positions (account_sync.real_open_count) - see Batch 5's
        # notes in PHASE3_PROGRESS.md for why that only works correctly once a bot-live fill is
        # attributed to its signal immediately (on_fill, below) rather than left for sync()'s own
        # next, ambiguous pass.
        self.open_count_fn = open_count_fn or (lambda st, ctx: len(_tracked_open(st, ctx)))
        self.skip_if_manual_position = skip_if_manual_position
        self.on_fill = on_fill
        self.check_daily_loss = check_daily_loss
        self.blocked = {'hedge': False}
        self.last_stream_reconcile = {'t': 0.0}
        self.inflight = {}      # T0.4c: {signal id: time.monotonic() at entry start}; guarded by _ENTRY_STATE_LOCK

    @property
    def max_open(self):
        return getattr(config, self.max_open_attr)

    @property
    def ws_base(self):
        return getattr(config, self.ws_base_attr)


_TESTNET_CTX = _Ctx(be=be, field_prefix='exec', telegram_prefix='🧪 Testnet',
                    max_open_attr='MAX_OPEN_TESTNET', ws_base_attr='BINANCE_TESTNET_WS_BASE',
                    scope_cancels_to_signal=False)
_LIVE_CTX = _Ctx(be=live_be, field_prefix='live', telegram_prefix='🤖 حقيقي',
                 max_open_attr='MAX_OPEN_LIVE', ws_base_attr='BINANCE_FUTURES_WS_BASE',
                 scope_cancels_to_signal=True, open_count_fn=lambda st, ctx: _live_exposure_count(st, ctx),
                 skip_if_manual_position=True, check_daily_loss=True,
                 on_fill=lambda st, sig, fsym: account_sync.attribute_live_fill(st, sig, fsym),
                 stats_label='🤖 حقيقي (بوت)')

# Backward-compat aliases: these are the SAME dict objects _TESTNET_CTX holds, not copies, so
# existing tests that do `execution._blocked['hedge'] = ...` keep working unchanged.
_blocked = _TESTNET_CTX.blocked
_last_stream_reconcile = _TESTNET_CTX.last_stream_reconcile


def enabled(ctx=_TESTNET_CTX):
    return ctx.be.enabled()


# ---- startup (2a) ----

def startup_check(ctx=_TESTNET_CTX):
    """Verifies One-way mode; refuses to trade (globally, via ctx.blocked) if Hedge. Never
    raises - any failure to verify is treated as 'refuse to trade' (the safer default)."""
    if not ctx.be.enabled():
        return
    try:
        if ctx.be.position_mode():
            ctx.blocked['hedge'] = True
            log.error('%s account is in HEDGE mode - execution engine will refuse all trades', ctx.field_prefix)
            _tg(ctx, f'{ctx.telegram_prefix} ⚠️ الحساب في Hedge Mode - محرك التنفيذ متوقف لحد ما يتغير لـ One-way.')
        else:
            ctx.blocked['hedge'] = False
    except Exception as e:
        ctx.blocked['hedge'] = True
        log.warning('could not verify %s position mode - refusing to trade: %s', ctx.field_prefix, e)


# ---- helpers ----

def _round_step(qty, step):
    """Decimal-based floor rounding to an exact multiple of step - never float math. A float
    division/floor can LOOK like the right number of decimals but not actually serialize as an
    exact decimal multiple of step once sent over the wire (the same category of bug fixed below
    for prices). Quantities always round DOWN, never up."""
    if not step or step <= 0:
        return qty
    d_qty, d_step = Decimal(str(qty)), Decimal(str(step))
    units = (d_qty / d_step).to_integral_value(rounding=ROUND_DOWN)
    return float(units * d_step)


def _round_price_toward_entry(price, tick, entry):
    """Decimal-based rounding to an EXACT multiple of tick, toward the entry price - never float
    math. This is the fix for a real production incident: BTCUSDT's futures tick is 0.1, but
    round(85635.55, 1) in float arithmetic does not reliably serialize as an exact multiple of
    0.1 the way Binance's strict validator checks it, and was rejected with -4014 'Price not
    increased by tick size' (a previous day's run happened to pass only because that day's price
    coincidentally landed exactly on a tick boundary in float arithmetic too).
    'Toward entry' (not 'nearest'): a price above entry rounds DOWN, a price below entry rounds
    UP - so a TP is never further from entry than planned, and an SL's real risk never exceeds
    the planned risk, regardless of which side of entry it sits on."""
    if not tick or tick <= 0:
        return price
    d_price, d_tick, d_entry = Decimal(str(price)), Decimal(str(tick)), Decimal(str(entry))
    rounding = ROUND_DOWN if d_price >= d_entry else ROUND_UP
    units = (d_price / d_tick).to_integral_value(rounding=rounding)
    return float(units * d_tick)


def _clamp_price(price, min_price, max_price):
    if min_price and price < min_price:
        return min_price
    if max_price and price > max_price:
        return max_price
    return price


def _check_percent_price(fsym, price, ctx=_TESTNET_CTX, side=None):
    """Best-effort PERCENT_PRICE awareness: logs a warning (never blocks - Binance enforces this
    server-side regardless of anything checked here) if a computed price looks like it would
    fall outside the symbol's allowed band around the current mark price.
    Side-aware, deliberately: Binance only ever enforces ONE side of the band depending on the
    order's own side, not both - a BUY can only ever risk paying too much (price > mark*up
    matters; price < mark*down is always fine, that's just a resting limit far below market), a
    SELL can only ever risk selling too cheap (price < mark*down matters; price > mark*up is
    always fine). Checking the IRRELEVANT bound too (the pre-this-fix behavior) produced a false
    alarm on every single valid TP order on the far side of its own position - found via a real
    UNIUSDT startup log flagging a perfectly normal SELL TP as "outside the band" purely because
    it was above mark*up, which Binance never even checks for a SELL. `side` is optional - a
    caller that can't supply it falls back to the old, more conservative (both-bounds) check."""
    try:
        f = ctx.be.symbol_filters(fsym)
        up, down = f.get('multiplier_up'), f.get('multiplier_down')
        if up is None or down is None:
            return
        mark = ctx.be.ticker_price(fsym)
        if side == 'BUY':
            violated = price > mark * up
        elif side == 'SELL':
            violated = price < mark * down
        else:
            violated = price > mark * up or price < mark * down
        if violated:
            log.warning('%s: price %.6g looks outside the PERCENT_PRICE band (%.4g-%.4gx mark '
                        '%.6g) - Binance may reject it', fsym, price, down, up, mark)
    except Exception:
        pass  # best-effort only - never blocks placing the real order


def resolve_price_filters(fsym, fallback_tick=None, ctx=_TESTNET_CTX):
    """(tick, min_price, max_price) for fsym, from THIS instance's own exchangeInfo - NEVER the
    signal's sig['tick'] (that's the SPOT tick, used only for display formatting in trades.py's
    signal message - the real incident above happened because the futures contract's own tick
    can be coarser than the spot tick, which is what sig['tick'] actually holds). Falls back to
    fallback_tick (sig['tick']) with no price bounds if the live lookup fails, so a transient
    exchangeInfo outage degrades gracefully instead of blocking every order."""
    try:
        f = ctx.be.symbol_filters(fsym)
        tick = f.get('tick_size') or fallback_tick
        return tick, f.get('min_price'), f.get('max_price')
    except Exception as e:
        log.warning('price filter lookup failed for %s (%s) - falling back to the signal tick', fsym, e)
        return fallback_tick, None, None


def round_price_for_order(fsym, price, entry, fallback_tick=None, ctx=_TESTNET_CTX, side=None):
    """THE single shared helper for every price this module (or tools/testnet_e2e.py) ever sends
    to Binance: SL trigger, TP2/TP3, and any restored order - the -2021 immediate-close path uses
    a MARKET order, which carries no price field at all. Rounds to the symbol's REAL futures tick
    size, toward entry, Decimal-exact, then clamps to [min_price, max_price] and best-effort
    checks PERCENT_PRICE. `side` ('BUY'/'SELL') is the order's own side - passed through so the
    PERCENT_PRICE check only looks at whichever bound actually applies (see _check_percent_price)."""
    tick, min_price, max_price = resolve_price_filters(fsym, fallback_tick, ctx)
    rounded = _round_price_toward_entry(price, tick, entry)
    clamped = _clamp_price(rounded, min_price, max_price)
    _check_percent_price(fsym, clamped, ctx, side=side)
    return clamped


def _tg(ctx, text, ref=None, sync=False, **kw):
    """Every Telegram message of an execution engine goes through here. The TESTNET engine is silent unless TESTNET_NOTIFY=on (it stays visible in /status, /stats
    and the daily health block, and every suppressed message is still written to the send log); the LIVE engine always sends."""
    if ctx is _TESTNET_CTX and config.TESTNET_NOTIFY != 'on':
        with telegram.ref(ref):
            telegram.log_suppressed(text)
        return None
    on_fail = kw.pop('on_fail', None)
    on_ok = kw.pop('on_ok', None)
    if ctx is _LIVE_CTX and config.TELEGRAM_ASYNC_LIVE and not sync:
        _enqueue_alert(text, ref, kw, on_fail, on_ok)      # item 8: never block a safety thread on Telegram I/O
        return _QUEUED
    return _raw_send(text, ref, kw)


def _raw_send(text, ref, kw, quiet=False):
    """THE one place an engine message reaches telegram.send (the gate test pins that there is exactly one such call in this module). quiet=True re-applies the quiet context
    on the alert thread; on the caller's thread the caller's own quiet context is already active."""
    with telegram.ref(ref):
        with (telegram.quiet() if quiet else contextlib.nullcontext()):
            return telegram.send(text, **kw)


# ---- item 8 (config.TELEGRAM_ASYNC_LIVE): live alerts leave through a bounded queue + ONE sender thread ----
_QUEUED = -1                                    # what _tg returns for a queued message (truthy, never a real message id)
_ALERT_Q = queue.Queue(maxsize=200)
_ALERT_THREAD = {'t': None}
_ALERT_LOCK = threading.Lock()
_HELD = set()                                   # item 8 follow-up 3: ids of close messages the alert queue / worker still holds (the re-send pass skips them)
ALERT_STATE_LOCK_TIMEOUT_S = 3.0               # item 8 follow-up 1: the alert thread waits this long for trades.LOCK, then writes lock-free


def _state_write(fn):
    """Item 8 follow-up 1: runs `fn` (one dict write / pop on a signal) under trades.LOCK, but never waits for it longer than ALERT_STATE_LOCK_TIMEOUT_S: the single alert thread must not be
    blocked behind a long lock holder (it would delay every loud alert queued behind it), and a caller that already holds the lock (a queue-full drop path) cannot deadlock it. A single dict
    assignment / pop is atomic under the GIL, so the lock-free fallback is safe. A caller that already holds the (non-reentrant) lock waits the full timeout once, then writes lock-free: slow, never a deadlock."""
    got = trades.LOCK.acquire(timeout=ALERT_STATE_LOCK_TIMEOUT_S)
    try:
        fn()
    finally:
        if got:
            trades.LOCK.release()


def _alert_worker():
    while True:
        text, ref, kw, quiet, on_fail, on_ok = _ALERT_Q.get()
        try:
            mid = None
            try:
                mid = _raw_send(text, ref, kw, quiet)
            except Exception as e:  # noqa: BLE001
                log.warning('queued alert send failed: %s', e.__class__.__name__)
            if mid is not None and on_ok is not None:
                try:
                    on_ok()                     # e.g. the close message arrived: drop its pending marker
                except Exception as e:  # noqa: BLE001
                    log.warning('queued alert on_ok failed: %s', e.__class__.__name__)
            if mid is None and on_fail is not None:
                try:
                    on_fail()                   # e.g. A10: keep the close message as pending so a later reconcile pass re-sends it
                except Exception as e:  # noqa: BLE001
                    log.warning('queued alert on_fail failed: %s', e.__class__.__name__)
        finally:
            _ALERT_Q.task_done()


def flush_alerts(timeout=8.0):
    """Waits up to `timeout` seconds for the queued live alerts to be sent (called once at shutdown). Never raises; True when the queue is empty."""
    end = time.time() + timeout
    while time.time() < end:
        if _ALERT_Q.unfinished_tasks == 0:
            return True
        time.sleep(0.1)
    return _ALERT_Q.unfinished_tasks == 0


def _enqueue_alert(text, ref, kw, on_fail, on_ok=None):
    with _ALERT_LOCK:
        t = _ALERT_THREAD['t']
        if t is None or not t.is_alive():
            t = threading.Thread(target=_alert_worker, name='live-alerts', daemon=True)
            _ALERT_THREAD['t'] = t
            t.start()
    quiet = bool(getattr(telegram._quiet, 'v', False))
    item = (text, ref, kw, quiet, on_fail, on_ok)
    try:
        _ALERT_Q.put_nowait(item)
        return
    except queue.Full:
        pass
    # Full = Telegram has been down for ~200 messages. A LOUD message (missing SL, failed close, force-MANUAL, ...) is never dropped: quiet/routine ones go first (oldest quiet first).
    q = _ALERT_Q
    dropped = None
    with q.mutex:
        for it in list(q.queue):
            if it[3]:
                q.queue.remove(it)
                dropped = it
                break
    if dropped is not None:
        q.task_done()                               # the removed item will never reach the worker's own task_done
        log.error('live alert queue full - dropped a quiet message: %s', str(dropped[0])[:80])
        if dropped[4] is not None:
            try:
                dropped[4]()
            except Exception as e:  # noqa: BLE001
                log.warning('dropped alert on_fail failed: %s', e.__class__.__name__)
        try:
            q.put_nowait(item)
            return
        except queue.Full:
            pass
    if quiet:
        log.error('live alert queue full of loud messages - the new quiet message was dropped: %s', text[:80])
        if on_fail is not None:
            try:
                on_fail()
            except Exception as e:  # noqa: BLE001
                log.warning('dropped alert on_fail failed: %s', e.__class__.__name__)
        return
    log.error('live alert queue full of loud messages - sending this loud one synchronously: %s', text[:80])
    mid = None
    try:
        mid = _raw_send(text, ref, kw)
    except Exception as e:  # noqa: BLE001
        log.warning('synchronous fallback send failed: %s', e.__class__.__name__)
    if mid is not None and on_ok is not None:
        try:
            on_ok()
        except Exception as e:  # noqa: BLE001
            log.warning('on_ok failed: %s', e.__class__.__name__)
    if mid is None and on_fail is not None:
        try:
            on_fail()
        except Exception as e:  # noqa: BLE001
            log.warning('on_fail failed: %s', e.__class__.__name__)


def round_qty_for_order(fsym, qty, fallback_step=None, ctx=_TESTNET_CTX):
    """THE single shared helper for every quantity this module sends to Binance. Rounds DOWN to
    the symbol's real futures LOT_SIZE stepSize (sig['step_size'] is already correctly
    futures-sourced - see binance.futures_bases - this mainly adds Decimal-exact math plus a
    live cross-check; fallback_step is used if the live lookup fails)."""
    try:
        f = ctx.be.symbol_filters(fsym)
        step = f.get('step_size') or fallback_step
    except Exception as e:
        log.warning('step size lookup failed for %s (%s) - falling back to the signal step_size', fsym, e)
        step = fallback_step
    return _round_step(qty, step)


# ---- T0.4c: in-flight entries + compare-and-set status transitions ----
#
# Incident (2026-11-11 ONDOUSDT, 2026-11-12 BTCUSDT): the testnet user-data-stream thread reacted to the
# entry's own fill event, ran reconcile() -> recover_orphaned_entries(), saw status 'entering' + a real
# position (exactly what a crash leaves behind) and "recovered" a position the entry thread was still
# protecting: both placed the SL/TPs (the loser got -4116 -> false URGENT alert + sl_missing).
# 'entering' alone cannot tell an in-flight entry from an orphan, so every entry now registers itself here
# (memory only: a restart empties it, so real orphans are still recovered) and recovery / reconcile /
# the SL watchdog skip a signal whose entry is in flight - for at most ENTRY_INFLIGHT_MAX_SECONDS, so a
# hung entry thread can never keep the watchdog away for long (the -4116 lookup makes a late overlap harmless).
#
# This is a dedicated LEAF lock, not trades.LOCK: bot.py runs the whole signal loop (including the entry's
# network calls) INSIDE trades.LOCK, which is a plain non-reentrant Lock - taking it here would deadlock the
# entry thread, and making the watchdog wait on it would stall SL repair for the whole entry. This lock is
# only ever held for dict reads/writes, never across a network call, a Telegram send or a save.
_ENTRY_STATE_LOCK = threading.Lock()
_ERR_CLIENT_ID_DUPLICATED = -4116        # "ClientOrderId is duplicated" (plain AND algo endpoints)
# T0.13: Binance codes that mean 'this order was REJECTED, nothing was placed' (reviewer: allow-list, not deny-list). Everything else - timeouts,
# -1000/-1001/-1006/-1007 'execution status unknown', -4116 duplicate id, any code not listed - stays unconfirmed and is settled by recovery.
_ENTRY_REJECT_CODES = {-1013, -1111, -2010, -2019, -2027, -2028, -4003, -4028, -4061, -4164}
_ALGO_OPEN_STATUSES = {'NEW'}
_ORDER_OPEN_STATUSES = {'NEW', 'PARTIALLY_FILLED'}


def _inflight_begin(sig, ctx):
    with _ENTRY_STATE_LOCK:
        ctx.inflight[sig['id']] = time.monotonic()


def _inflight_end(sig, ctx):
    with _ENTRY_STATE_LOCK:
        ctx.inflight.pop(sig['id'], None)


def _inflight_locked(sig, ctx):
    """Caller holds _ENTRY_STATE_LOCK. True while this signal's entry is in flight AND younger than the cap."""
    t = ctx.inflight.get(sig['id'])
    return t is not None and (time.monotonic() - t) < config.ENTRY_INFLIGHT_MAX_SECONDS


def is_entry_in_flight(sig, ctx=_TESTNET_CTX):
    with _ENTRY_STATE_LOCK:
        return _inflight_locked(sig, ctx)


def _cas_status(sig, ctx, expected, new, updates=None, unless_inflight=False):
    """Atomic compare-and-set of sig[<p>_status] (plus `updates`, applied in the SAME critical section).
    Returns (changed, previous_status). With unless_inflight=True it also refuses while the entry is in flight."""
    key = f'{ctx.field_prefix}_status'
    with _ENTRY_STATE_LOCK:
        prev = sig.get(key)
        if unless_inflight and _inflight_locked(sig, ctx):
            return False, prev
        if prev not in expected:
            return False, prev
        sig[key] = new
        if updates:
            sig.update(updates)
        return True, prev


def _mark_error(sig, msg, ctx=_TESTNET_CTX, expect=None):
    """expect: if given, only flip to 'error' when the status is still one of these (compare-and-set); a status
    that changed meanwhile (e.g. recovery already adopted the position as 'open') is NOT overwritten."""
    if expect is not None:
        changed, prev = _cas_status(sig, ctx, expect, 'error', {f'{ctx.field_prefix}_skip_reason': msg})
        if not changed:
            log.error('%s: not marking %s as error (%s) - status already changed to %r meanwhile',
                      ctx.field_prefix, sig.get('symbol'), msg, prev)
            return
    sig[f'{ctx.field_prefix}_status'] = 'error'
    sig[f'{ctx.field_prefix}_skip_reason'] = msg
    log.error('%s execution error for %s: %s', ctx.field_prefix, sig.get('symbol'), msg)
    try:
        _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {sig.get('futures') or sig['symbol']}: فشل التنفيذ - {html.escape(str(msg)[:200])}")
    except Exception:
        pass


def _mark_entry_unconfirmed(sig, fsym, ctx, save_fn=None):
    """T0.13: the entry order's fate is unknown (call failed/timed out AND the by-id lookup failed). The signal stays
    'entering' with a timestamp; recovery decides later. Never places, cancels or changes any order."""
    p = ctx.field_prefix
    changed, prev = _cas_status(sig, ctx, ('entering',), 'entering',
                                {f'{p}_entry_unconfirmed_at': trades.utcnow().isoformat()})
    if not changed:
        log.error('%s [%s]: entry unconfirmed but the status is already %r - left alone', fsym, p, prev)
        return
    log.error('%s [%s]: entry order could not be confirmed - staying "entering"; recovery will adopt/protect the '
              'position or close the signal once the order is known to be gone', fsym, p)
    if save_fn:
        try:
            save_fn()
        except Exception as e:
            log.warning('unconfirmed-entry save failed for %s (%s) - continuing anyway', fsym, e)
    try:
        _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym}: مقدرناش نأكد أمر الدخول - بنفضل نراقب المركز كل "
                      f"{config.SL_WATCHDOG_INTERVAL_SECONDS} ثواني ولو اتفتح هنحميه فوراً")
    except Exception:
        pass


def _tracked_open(st, ctx=_TESTNET_CTX):
    """Every signal this module has an open position for (on whichever exchange ctx.be points
    to), regardless of whether the bot layer (layer A) has already moved it from st['open'] into
    st['closed'] - the two can close at different times, since the bot layer's own SL/TP3/48h is
    candle-based while the real position's real close is reconciled independently."""
    field = f'{ctx.field_prefix}_status'
    return [s for s in st['open'] + st['closed'] if s.get(field) == 'open']


def _same_dir_risk_scale(st, sig, ctx=_TESTNET_CTX):
    """T2.2 (T2.1 research rule c2). Returns (scale, n_same): 0.5 when config.SAME_DIR_HALF_SIZE is on and at least SAME_DIR_HALF_SIZE_MIN_OPEN OTHER positions
    of the same direction are 'entering' or 'open' on THIS engine, else (1.0, n). config.SAME_DIR_HALF_SIZE is off | testnet | live | both: the rule is active only for the engine(s) it names. Testnet and live are counted separately; the signal itself and closed/error
    ones never count. Only the risk amount changes - the SL distance, the TP legs, the caps and every default stay as they were."""
    field = f'{ctx.field_prefix}_status'
    n = sum(1 for s in st['open'] + st['closed'] if s is not sig and s.get('side') == sig.get('side') and s.get(field) in ('entering', 'open'))
    engine = 'testnet' if ctx.field_prefix == 'exec' else 'live'
    if config.SAME_DIR_HALF_SIZE in ('both', engine) and n >= config.SAME_DIR_HALF_SIZE_MIN_OPEN:
        return 0.5, n
    return 1.0, n


def _live_exposure_count(st, ctx):
    """Hard-enforcement count for MAX_OPEN_LIVE - deliberately a UNION (by signal id), never a
    plain sum, of two independently-tracked sources of real exposure, each missing a piece the
    other one has:
      1. This module's OWN tracking, INCLUDING 'entering' - not just 'open'. 'entering' is not
         a transient bookkeeping detail: _execute_entry places the real entry order and can
         genuinely fill for real well before status ever advances to 'open' (a timeout waiting
         for the fill confirmation, an exception raised later in the same call between the fill
         and _fire_on_fill/_place_protective_orders, or the process being killed in that window
         all leave a signal stuck at 'entering' with a real position already sitting on the
         exchange behind it).
      2. account_sync.real_open_count: 'taken' signals (sync()/attribute_live_fill's own
         attribution, which can land on a signal this module never itself drove through
         'entering', e.g. a plain CONFIRM/button take) plus manual_positions (real exchange
         positions phase-1 sync detected that belong to no signal at all - the user's own manual
         trading on the same real account).
    Found the hard way: account_sync.real_open_count alone undercounts a position stuck at
    'entering' (neither 'open' nor yet 'taken' - attribute_live_fill only runs once a fill is
    actually confirmed), letting ONE more live entry slip through underneath it and the real
    exchange end up over MAX_OPEN_LIVE even though every individual check said it was still
    under the cap. The union only ever counts the SAME real position once, and only ever ADDS to
    (never subtracts from) the old count - the direction a real-money cap must err in."""
    field = f'{ctx.field_prefix}_status'
    counted_ids = set()
    n = 0
    for s in st['open'] + st['closed']:
        if s.get(field) in ('entering', 'open'):
            counted_ids.add(s['id'])
            n += 1
    for s in st['open']:
        if trades.status(s) == 'taken' and s['id'] not in counted_ids:
            n += 1
    n += len(st.get('manual_positions') or [])
    return n


def _current_total_margin(st, ctx=_TESTNET_CTX):
    total = 0.0
    for s in _tracked_open(st, ctx):
        if not s.get(f'{ctx.field_prefix}_qty'):
            continue
        e_disp, _, _ = trades._futures_anchor(s)
        total += s[f'{ctx.field_prefix}_qty'] * e_disp / (s.get(f'{ctx.field_prefix}_leverage') or config.LEVERAGE)
    return total


def _safe_leverage(fsym, max_lev_from_sizing, ctx=_TESTNET_CTX, base_lev=None):
    """2b: leverage = config.LEVERAGE, lowered automatically if the liquidation would be within
    the SL (max_lev_from_sizing, the exact same cap trades.sizing() already computes and shows in
    the signal message), and capped by the symbol's leverage brackets."""
    lev = min(config.LEVERAGE if base_lev is None else base_lev, max_lev_from_sizing)       # A55: base_lev = the value the margin check used (a runtime /set_leverage cannot split one entry)
    try:
        bracket_cap = ctx.be.max_leverage_for_notional(fsym, 0)
        lev = min(lev, bracket_cap)
    except Exception as e:
        log.warning('leverage bracket lookup failed for %s (%s) - using the SL-safe cap only', fsym, e)
    return max(1, int(lev))


def _fire_on_fill(st, sig, fsym, ctx=_TESTNET_CTX):
    """Live only (ctx.on_fill is None for testnet): attributes a just-opened real position to
    this signal immediately - see account_sync.attribute_live_fill's own docstring for why this
    can't just wait for the next sync() pass. Never raises."""
    if not ctx.on_fill:
        return
    try:
        ctx.on_fill(st, sig, fsym)
    except Exception as e:
        log.warning('on_fill attribution hook failed for %s: %s', fsym, e)


def _cancel_all_bot_orders(sig, fsym, ctx=_TESTNET_CTX, known_flat=False, strict=False, force_scoped=False):
    """T0.5 INVARIANT: the exchange SL/TPs are NEVER cancelled while the position is non-zero. Unless the caller has
    just proved the position flat (known_flat=True), the position is read here first; non-zero or unreadable = REFUSE
    (nothing touched, order ids and order_gen untouched) and return False. Returns True once the cancel ran.
    Testnet (ctx.scope_cancels_to_signal=False): a blanket per-symbol cancel - the account
    never carries anything but this bot's own orders, so this is safe and simpler (and the
    existing test suite asserts on exactly this call). Live (scope_cancels_to_signal=True): the
    account may ALSO carry the user's own manual orders on the same symbol - cancels ONLY orders
    whose clientOrderId/clientAlgoId starts with this signal's own id, per the design requirement
    that nothing without the bot's client-ID prefix is ever touched.

    Also bumps sig's own order-id generation counter and clears the stored client-id of
    whichever of its own SL/TP legs was ACTUALLY STILL OPEN at this exact moment (found via the
    Layer-9 simulation's stress run): on_bot_event's 'sl'/'tp3' path calls this while the REAL
    exchange position can still be open (the documented "normal" bot-layer-vs-exchange timing gap
    - see trades.symbol_claimed_by_engine's docstring) - a leg that was genuinely CANCELLED here
    needs its protection RESTORED by the next reconcile pass, not left cancelled forever. Both
    Binance's real single-order GET endpoints (see binance_execution.py's own path comments) and
    query_order/query_algo_order's existence checks return a CANCELED order by its id regardless
    of status (same reason _ensure_tp's own
    id-versioning comment already calls out for the deliberate /plan-switch case) - clearing the
    stored id alone isn't enough, since _ensure_sl/_ensure_tp would just regenerate the SAME
    default id from sig['id']+label and find that same stale CANCELED order again. Bumping the
    generation counter (folded into the default id the same way exit_plan_version already is -
    see _ensure_sl/_ensure_tp) guarantees the next id has never been used before, so a genuine
    fresh placement actually happens for that leg.
    CRITICAL: a leg that had already FILLED (not cancelled - e.g. TP2 already took profit for
    real before this call) must be left completely alone - its stored id (and its "already done"
    status that id carries, via Binance/the real order lookup finding it FILLED rather than None)
    must never be cleared, or rebalance_tp_legs would re-place and re-execute that SAME fraction
    of the position all over again, over-committing more reduce-only quantity than the position
    actually still holds (found the hard way: this silently flipped a signal's real position
    short, which reconcile then saw as a permanently non-zero amount with no SL ever able to
    attach correctly again).
    A1/F1 (only the _finalize_close flag path passes these): strict=True returns False, cancelling NOTHING, when either open-order listing fails (the default keeps the old
    'treat a failed listing as nothing to cancel'); force_scoped=True cancels only orders whose client id starts with THIS signal's id, also on the testnet engine."""
    p = ctx.field_prefix
    if not known_flat:
        try:
            _pos = ctx.be.position_risk(fsym)
            _amt = _pos[0]['position_amt'] if _pos else 0.0
        except Exception as e:
            log.error('%s [%s]: refusing to cancel the bot orders - cannot confirm the position is flat (%s)', fsym, p, e)
            return False
        if _amt:
            log.error('%s [%s]: refusing to cancel the bot orders - the position is NOT flat (%s)', fsym, p, _amt)
            return False
    try:
        still_open_algo_ids = {a.get('clientAlgoId') for a in (ctx.be.open_algo_orders(fsym) or [])}
    except Exception as e:
        log.warning('open_algo_orders failed for %s (cancel pre-check): %s', fsym, e)
        if strict:
            return False
        still_open_algo_ids = set()
    try:
        still_open_order_ids = {o.get('clientOrderId') for o in (ctx.be.open_orders(fsym) or [])}
    except Exception as e:
        log.warning('open_orders failed for %s (cancel pre-check): %s', fsym, e)
        if strict:
            return False
        still_open_order_ids = set()
    bumped = False
    if sig.get(f'{p}_sl_client_algo_id') in still_open_algo_ids:
        sig.pop(f'{p}_sl_client_algo_id', None)
        bumped = True
    for label in ('tp1', 'tp2', 'tp3'):
        if sig.get(f'{p}_{label}_client_id') in still_open_order_ids:
            sig.pop(f'{p}_{label}_client_id', None)
            bumped = True
    if bumped:
        sig[f'{p}_order_gen'] = sig.get(f'{p}_order_gen', 0) + 1
    if not ctx.scope_cancels_to_signal and not force_scoped:
        try:
            ctx.be.cancel_all_algo_open_orders(fsym)
        except Exception as e:
            log.warning('cancel_all_algo_open_orders failed for %s: %s', fsym, e)
        try:
            ctx.be.cancel_all_open_orders(fsym)
        except Exception as e:
            log.warning('cancel_all_open_orders failed for %s: %s', fsym, e)
        return True
    prefix = sig['id']
    all_ok = True
    for aid in still_open_algo_ids:
        if (aid or '').startswith(prefix):
            try:
                ctx.be.cancel_algo_order(aid)
            except Exception as e:
                log.warning('cancel_algo_order failed for %s/%s: %s', fsym, aid, e)
                all_ok = False
    for oid in still_open_order_ids:
        if (oid or '').startswith(prefix):
            try:
                ctx.be.cancel_order(fsym, oid)
            except Exception as e:
                log.warning('cancel_order failed for %s/%s: %s', fsym, oid, e)
                all_ok = False
    # strict (A1/F1): a stale closePosition SL left behind on a flat symbol could later close a DIFFERENT position there, so a failed cancel is 'not done' (retried next pass)
    return all_ok or not strict


# ---- entry (2a-2e) ----

def symbol_occupied(fsym, ctx=_TESTNET_CTX):
    """True if ctx's exchange currently shows ANY real position or resting bot order for fsym -
    used by bot.py's candidate filter to refuse a brand-new signal on a symbol the exchange
    itself still shows activity on, even if no tracked signal's own bookkeeping claims it
    anymore (trades.symbol_claimed_by_engine covers the "some other TRACKED signal still owns
    it" half of this defense; this covers "the exchange itself says something is still there,
    regardless of whether any signal remembers it"). Never raises - a failed check is treated as
    occupied (the safer default: wrongly refusing a new entry costs nothing; wrongly allowing one
    next to an existing real position cannot be undone)."""
    try:
        positions = ctx.be.position_risk(fsym)
        if any(abs(p.get('position_amt', 0)) > 0 for p in positions):
            return True
    except Exception as e:
        log.warning('symbol_occupied: position_risk failed for %s - treating as occupied: %s', fsym, e)
        return True
    try:
        if ctx.be.open_orders(fsym):
            return True
    except Exception as e:
        log.warning('symbol_occupied: open_orders failed for %s - treating as occupied: %s', fsym, e)
        return True
    try:
        if ctx.be.open_algo_orders(fsym):
            return True
    except Exception as e:
        log.warning('symbol_occupied: open_algo_orders failed for %s - treating as occupied: %s', fsym, e)
        return True
    return False


def _within_limits(st, sig, ctx=_TESTNET_CTX):
    fsym = sig.get('futures') or sig['symbol']
    open_count = ctx.open_count_fn(st, ctx)
    if open_count >= ctx.max_open:
        sig[f'{ctx.field_prefix}_status'] = 'skipped_limit'
        log.info('%s max-open reached (%d) - skipping %s', ctx.field_prefix, ctx.max_open, sig['symbol'])
        _tg(ctx, f"{ctx.telegram_prefix} ⏭ {fsym}: اتساب — الحد الأقصى {ctx.max_open} صفقات مفتوحة")
        return False
    if ctx.check_daily_loss:
        blocked, reason = live_daily_loss_blocked(st)
        if blocked:
            sig[f'{ctx.field_prefix}_status'] = 'skipped_daily_loss_limit'
            sig[f'{ctx.field_prefix}_skip_reason'] = reason
            log.info('%s daily loss limit hit - skipping %s: %s', ctx.field_prefix, sig['symbol'], reason)
            _tg(ctx, f"{ctx.telegram_prefix} ⏭ {fsym}: اتساب — {reason}")
            return False
    return True


def on_signal_sent(st, sig, save_fn=None, ctx=_TESTNET_CTX):
    """2a-2e: auto-executes a freshly-sent signal. Never raises - the caller (bot.py) also wraps
    this, belt-and-suspenders, since a failure here must never affect the signal loop.
    save_fn: called right before the entry's real network call (see _execute_entry) so the
    'entering' breadcrumb is on disk before the riskiest step - if the process crashes during or
    right after that call, recover_orphaned_entries() can find and protect the real position
    (or, if it never actually filled, mark it failed instead of silently losing track of it)."""
    if not ctx.be.enabled() or ctx.blocked['hedge']:
        if ctx.blocked['hedge']:
            sig[f'{ctx.field_prefix}_status'] = 'blocked_hedge'
        return
    if not _within_limits(st, sig, ctx):
        return
    _execute_entry(st, sig, save_fn, ctx)


def _execute_entry(st, sig, save_fn=None, ctx=_TESTNET_CTX):
    """T0.4c: the whole entry (order -> fill bookkeeping -> SL/TP placement) is registered as in flight, so the
    stream-triggered reconcile / orphan recovery / SL watchdog leave this signal alone meanwhile."""
    _inflight_begin(sig, ctx)
    try:
        _execute_entry_inner(st, sig, save_fn, ctx)
    finally:
        _inflight_end(sig, ctx)


def _commit_open(sig, ctx, fsym):
    """entering -> open as a compare-and-set. If recovery already adopted it ('open') nothing is overwritten; a
    wrongly 'error'-marked signal whose fill we now hold in our hands is restored to 'open' (the real position
    is the truth). Any other status is left alone and alerted - protection is still placed by the caller."""
    p = ctx.field_prefix
    changed, prev = _cas_status(sig, ctx, ('entering', 'error'), 'open')
    if changed:
        if prev == 'error':
            log.error('%s %s: status was "error" but our own entry just filled - restoring to open', p, fsym)
        return True
    if prev == 'open':
        return True
    log.error('%s %s: status is %r after our entry filled - not overwriting it', p, fsym, prev)
    _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: حالة الصفقة اتغيرت أثناء الدخول ({prev}) - راجعها يدوي")
    return False


def _execute_entry_inner(st, sig, save_fn=None, ctx=_TESTNET_CTX):
    be = ctx.be
    p = ctx.field_prefix
    fsym = sig.get('futures') or sig['symbol']
    side = 'BUY' if sig['side'] == 'LONG' else 'SELL'
    opp_side = 'SELL' if side == 'BUY' else 'BUY'

    try:
        e_disp, sl_disp, tp_disp = trades._futures_anchor(sig)
    except Exception as e:
        _mark_error(sig, f'futures_anchor failed: {e}', ctx)
        return

    # Live only: never open a second position on a symbol the user is already manually trading -
    # account_sync.py's manual_positions is the user's own, untouched, real exposure. Checked
    # BEFORE the existing-position-adoption logic below, since that logic is about THIS signal's
    # own prior attempt, not about a position that was never the bot's to begin with.
    if ctx.skip_if_manual_position:
        manual_syms = {p.get('symbol') for p in (st.get('manual_positions') or [])}
        if fsym in manual_syms:
            sig[f'{p}_status'] = 'skipped_manual_position'
            _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: فيه صفقة يدوية مفتوحة بالفعل على العملة دي - اتخطينا")
            return

    # Never send a second entry when a REAL position already exists for this symbol (e.g. a
    # previous attempt's entry filled but the process died before protective orders were placed,
    # or on_signal_sent is somehow invoked twice) - adopt the existing position instead of
    # placing another one. positionRisk, not our own bookkeeping, is the check here on purpose.
    fail_closed = config.LIVE_ENTRY_FAIL_CLOSED and ctx is _LIVE_CTX
    try:
        existing_positions = be.position_risk(fsym)
    except Exception as e:
        if fail_closed:                     # B2: an unreadable position could be a real one we would add to (double size / merge with a manual one)
            _skip_unverifiable(sig, fsym, ctx, 'position', e)
            return
        existing_positions = []
        log.warning('pre-entry position check failed for %s (%s) - proceeding cautiously', fsym, e)
    existing_amt = abs(existing_positions[0]['position_amt']) if existing_positions else 0.0
    if existing_amt > 0:
        # One exchange position <-> exactly one signal, always: adopt ONLY if this exact position
        # can be attributed to THIS signal's own entry order (its deterministic client_id
        # breadcrumb - the same one recover_orphaned_entries anchors on). A position that exists
        # but was never opened by THIS signal's own entry call belongs to someone/something else
        # (another tracked signal that still legitimately owns it, or a genuine manual position) -
        # it must never be silently claimed just because it happens to be sitting there, however
        # it got there. bot.py's own candidate filter (trades.symbol_claimed_by_engine,
        # execution.symbol_occupied) is the first line of defence against ever reaching this
        # point in that situation at all; this is the second, for the window between that check
        # and this entry call where the symbol could still become occupied.
        own_client_id = sig.get(f'{p}_client_id') or f"{sig['id']}-E"
        try:
            own_order = be.query_order(fsym, own_client_id)
        except Exception as e:
            own_order = None
            log.warning('pre-adopt ownership check failed for %s (%s) - refusing to adopt, treating as not ours', fsym, e)
        if own_order is None or float(own_order.get('executedQty') or 0) <= 0:
            log.error('%s already has an open position (%.6g) that this signal never opened (no filled own '
                      'entry order %s) - refusing to adopt, skipping this entry entirely', fsym, existing_amt, own_client_id)
            sig[f'{p}_status'] = 'skipped_symbol_occupied'
            sig[f'{p}_skip_reason'] = f'{fsym} already has a real position/order this signal does not own'
            _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: فيه مركز حقيقي مفتوح بالفعل ملكيته لصفقة تانية - "
                          f"مش هنتدخل فيه، راجعها يدوي لو مش متوقع")
            return
        log.warning('%s already has an open position (%.6g) - adopting it instead of entering again',
                    fsym, existing_amt)
        sig[f'{p}_entry_price'] = existing_positions[0].get('entry_price') or e_disp
        sig[f'{p}_qty'] = existing_amt
        sig[f'{p}_opened_at'] = trades.utcnow().isoformat()
        sig[f'{p}_status'] = 'open'     # adoption runs BEFORE 'entering' is ever set, so this is not a CAS case
        account_sync.capture_entry_context(sig)
        _fire_on_fill(st, sig, fsym, ctx)
        if save_fn:  # AUDIT v3: same as the normal-fill path below - save the adopted fill now
            try:
                save_fn()
            except Exception as e:
                log.warning('post-adopt save failed for %s (%s) - continuing anyway', fsym, e)
        _place_protective_orders(sig, fsym, opp_side, existing_amt, sl_disp, tp_disp, ctx)
        _ensure_live_risk(sig, ctx)                                      # B10: after the SL is on the exchange
        return

    if ctx is _LIVE_CTX and live_balance_blocked():                     # B3 (after the adopt-own-position branch, so a real position is still adopted + protected): the equity stop has been blind for N cycles - no NEW live entry until a read succeeds
        sig[f'{p}_status'] = 'skipped_balance_unreadable'
        sig[f'{p}_skip_reason'] = f"live balance unreadable for {_BAL_FAIL['streak']} cycles in a row (LIVE_BALANCE_FAIL_BLOCK)"
        _tg(ctx, f"{ctx.telegram_prefix} ⛔ {fsym}: رصيد الحساب الحقيقي مش مقروء من {_BAL_FAIL['streak']} دورات - اتخطينا الدخول للأمان (LIVE_BALANCE_FAIL_BLOCK)", ref=sig.get('id'))
        return
    # AUDIT v3: second line of defence against an overlapping-process duplicate signal for the
    # SAME symbol (e.g. two bot instances briefly overlapping across a redeploy, each generating
    # its OWN signal id for the same candle - instance_lock.py/bot.py's single-instance lock is
    # the primary defence, this is the belt-and-suspenders check at the execution boundary
    # itself). A MARKET entry fills almost instantly, so positionRisk above normally already
    # catches this - but a concurrent process's entry order could still be in flight in the brief
    # window before it's reflected there. Any OPEN order on this symbol whose clientOrderId ends
    # in '-E' (the bot's own entry-order naming, never used for anything else) means someone -
    # this process or another - is already entering it; skip rather than risk a double entry.
    try:
        existing_orders = be.open_orders(fsym)
    except Exception as e:
        if fail_closed:                     # B2: cannot rule out an entry already in flight
            _skip_unverifiable(sig, fsym, ctx, 'open orders', e)
            return
        existing_orders = []
        log.warning('pre-entry open-orders check failed for %s (%s) - proceeding cautiously', fsym, e)
    in_flight_entries = [o for o in existing_orders if str(o.get('clientOrderId', '')).endswith('-E')]
    if in_flight_entries:
        log.warning('%s already has a bot entry order in flight (%s) - skipping to avoid a duplicate entry',
                    fsym, [o.get('clientOrderId') for o in in_flight_entries])
        sig[f'{p}_status'] = 'skipped_duplicate_entry_order'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: فيه أمر دخول شغال بالفعل على نفس العملة - اتخطينا لمنع دخول مكرر")
        return

    # A real incident: PUMPUSDT was present in this exchange's exchangeInfo (so symbol_filters
    # itself never errors - it only checks the symbol is LISTED, not its status) with status
    # SETTLING, not TRADING (present on the other exchange as TRADING) - its ticker/price
    # endpoint then silently returned {} (200, no error code, no 'price' key) instead of
    # erroring, surfacing as a bare "price check failed: 'price'" KeyError. Checked here, right
    # before the ticker/price call that actually needs it, so an untradable symbol is skipped
    # with a clear reason instead of risking whatever shape the exchange happens to return.
    flag = announcements.flagged(fsym)                                  # E1: a delisting / monitoring-tag announcement on this symbol: never open (testnet and live)
    if flag:
        sig[f'{p}_status'] = 'skipped_flagged'
        sig[f'{p}_skip_reason'] = f"{fsym} flagged by Binance: {flag['title']} ({flag['date']})"
        _tg(ctx, f"{ctx.telegram_prefix} 🚩 {fsym}: عليها تحذير من Binance ({announcements.KINDS.get(flag['kind'], flag['kind'])} - {flag['date']}) - اتخطينا الصفقة")
        return
    try:
        tradable = be.symbol_tradable(fsym)
    except Exception as e:
        if fail_closed:
            _skip_unverifiable(sig, fsym, ctx, 'TRADING', e)
            return
        log.warning('symbol_tradable check failed for %s (%s) - proceeding cautiously', fsym, e)
        tradable = True
    if not tradable:
        sig[f'{p}_status'] = 'skipped_not_tradable'
        sig[f'{p}_skip_reason'] = f'{fsym} not tradable on this exchange right now'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭ {fsym}: السيمبول مش متاح للتداول دلوقتي - اتخطينا الصفقة")
        return

    # 2c: price check - skip if the price has already moved > ENTRY_PRICE_MOVE_SKIP_R against the
    # signal entry.
    try:
        price_now = be.ticker_price(fsym)
    except Exception as e:
        _mark_error(sig, f'price check failed: {e}', ctx)
        return
    risk_disp = abs(e_disp - sl_disp)
    s = 1 if sig['side'] == 'LONG' else -1
    moved_r = s * (price_now - e_disp) / risk_disp if risk_disp else 0.0
    if moved_r < -config.ENTRY_PRICE_MOVE_SKIP_R:
        sig[f'{p}_status'] = 'skipped_price_move'
        sig[f'{p}_skip_reason'] = f'price moved {moved_r:.2f}R against entry'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: السعر تحرك {moved_r:.2f}R ضد الدخول - اتخطينا الصفقة")
        return

    # Sizing uses the SAME balance resolution as the real account (phase 1's
    # account_sync.get_balance_for_sizing: the live Binance wallet balance, falling back to the
    # env ACCOUNT_BALANCE) for BOTH testnet and live - not the testnet demo wallet (which is
    # typically a large fake balance). This makes testnet size exactly like the real account
    # would, so it also surfaces real-world min-notional/step-size skips instead of masking them
    # behind demo-sized orders; for live it's simply the correct balance to size from.
    try:
        bal, bal_source = account_sync.get_balance_for_sizing()
    except Exception as e:
        _mark_error(sig, f'balance fetch failed: {e}', ctx)
        return
    sig[f'{p}_balance_source'] = bal_source
    scale, n_same = _same_dir_risk_scale(st, sig, ctx)                  # T2.2: 1.0 unless SAME_DIR_HALF_SIZE is on and >= 3 same-direction positions are open
    z = trades.sizing(sig, balance=bal, risk_scale=scale)
    if scale != 1.0:
        sig[f'{p}_risk_scale'] = scale
        sig[f'{p}_same_dir_open'] = n_same
    else:
        sig.pop(f'{p}_risk_scale', None)                                # a re-sized signal never keeps a stale half-size mark
        sig.pop(f'{p}_same_dir_open', None)
    qty = round_qty_for_order(fsym, z['qty'], sig.get('step_size'), ctx)
    if config.SIZE_AT_PRICE_NOW:
        # B4: the stop is farther from the REAL price after a favourable move, so the same qty would risk more than RISK_PCT. Re-size on |price_now - SL| - only ever DOWN, the SL price untouched.
        dist_now = abs(price_now - sl_disp)
        if dist_now > risk_disp > 0:
            qty_now = round_qty_for_order(fsym, z['risk_usd'] / dist_now, sig.get('step_size'), ctx)
            if qty_now < qty:
                log.info('%s [%s]: favourable move before entry - qty %s -> %s (risk stays RISK_PCT)', fsym, p, qty, qty_now)
                sig[f'{p}_resized_from_qty'] = qty
                qty = qty_now                                                # 0 -> the min-notional skip below (safe)
    notional = qty * e_disp
    # AUDIT v3: pre-check against the symbol's REAL exchange min_notional (MIN_NOTIONAL) before
    # ever placing the order - previously only "qty rounds to 0" was caught, as a generic error,
    # and a notional that rounds to something >0 but still below the exchange's real minimum
    # (e.g. BTCUSDT's $100 floor) was never checked at all, surfacing only as whatever opaque
    # rejection Binance happens to return. symbol_filters() is cached, so this costs nothing extra
    # in the common case - round_qty_for_order() already paid for the same lookup just above.
    try:
        min_notional = be.symbol_filters(fsym).get('min_notional')
    except Exception as e:
        if fail_closed:
            _skip_unverifiable(sig, fsym, ctx, 'MIN_NOTIONAL', e)
            return
        log.warning('min_notional lookup failed for %s (%s) - falling back to the signal value', fsym, e)
        min_notional = None
    min_notional = min_notional if min_notional is not None else (sig.get('min_notional') or 0.0)
    if qty <= 0 or (min_notional and notional < min_notional):
        sig[f'{p}_status'] = 'skipped_min_notional'
        sig[f'{p}_skip_reason'] = f'qty {qty:g}, notional {notional:.2f}$ < min_notional {min_notional:.2f}$'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: الحجم {notional:.2f}$ أقل من الحد الأدنى {min_notional:.2f}$ للعملة - اتخطينا")
        return
    if notional > config.MAX_NOTIONAL_PER_TRADE:
        sig[f'{p}_status'] = 'skipped_notional_cap'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: الحجم {notional:.2f}$ أكبر من الحد الأقصى "
                      f"{config.MAX_NOTIONAL_PER_TRADE:.2f}$ - اتخطينا")
        return
    try:
        in_use = _current_total_margin(st, ctx)
    except Exception as e:
        if fail_closed:                     # B5: the total-margin cap cannot be checked
            _skip_unverifiable(sig, fsym, ctx, 'margin in use', e)
            return
        log.warning('margin-in-use check failed (%s) - proceeding without the cap this time', e)
        in_use = 0.0
    lev_cfg = config.LEVERAGE                                   # A55: read ONCE for the margin check and the order's leverage
    lev_pre = _safe_leverage(fsym, z['max_lev'], ctx, lev_cfg) if config.MARGIN_CAP_REAL_LEVERAGE else None      # QA Q3: the leverage the order will REALLY use (SL-safe, bracket-capped)
    margin_needed = notional / (lev_pre if lev_pre else lev_cfg)
    if in_use + margin_needed > config.MAX_TOTAL_MARGIN:
        sig[f'{p}_status'] = 'skipped_margin_cap'
        _tg(ctx, f"{ctx.telegram_prefix} ⏭️ {fsym}: الهامش الكلي هيتعدى الحد ({config.MAX_TOTAL_MARGIN:.2f}$) - اتخطينا")
        return

    try:
        be.set_margin_type(fsym, 'ISOLATED')
    except Exception as e:
        _mark_error(sig, f'set_margin_type failed: {e}', ctx)
        return
    lev = lev_pre if lev_pre else _safe_leverage(fsym, z['max_lev'], ctx, lev_cfg)
    try:
        be.set_leverage(fsym, lev)
    except Exception as e:
        _mark_error(sig, f'set_leverage failed: {e}', ctx)
        return
    sig[f'{p}_leverage'] = lev
    sig[f'{p}_risk_usd'] = z['risk_usd']
    sig['risk_pct_sized'] = z['risk_pct']                               # QA #13: the % this sizing used
    sig[f'{p}_real_risk_usd'] = ((qty * max(risk_disp, abs(price_now - sl_disp))) if config.SIZE_AT_PRICE_NOW else (z['risk_usd'] * qty / z['qty'])) if z['qty'] > 0 else None    # what the step-rounded qty really risks (<= the target: qty only ever rounds DOWN)

    client_id = f"{sig['id']}-E"
    sig[f'{p}_client_id'] = client_id
    sig[f'{p}_entry_sent_at'] = trades.utcnow().isoformat()   # T0.12: income window start (the entry commission pre-dates opened_at)
    sig[f'{p}_status'] = 'entering'
    if save_fn:
        try:
            save_fn()
        except Exception as e:
            log.warning('pre-entry breadcrumb save failed for %s (%s) - continuing anyway', fsym, e)
    order = _place_entry_idempotent(fsym, side, qty, client_id, ctx)
    if order is not None and order.get('_rejected'):
        _mark_error(sig, f"entry order rejected by the exchange ({order['_rejected']})", ctx, expect=('entering',))
        return
    if order is None:
        # T0.13: NOT an error. The order may have FILLED (timeout + failed lookup); marking 'error' here left a real,
        # unprotected position untracked forever. Stay 'entering': recovery / the 10 s watchdog adopt + protect it, or
        # close the signal as an error once the exchange shows the order is gone (see _settle_unconfirmed_flat).
        _mark_entry_unconfirmed(sig, fsym, ctx, save_fn)
        return
    fill_price = float(order.get('avgPrice') or 0) or e_disp
    price_source = 'order_avg' if float(order.get('avgPrice') or 0) else 'planned'         # A5/F6: where entry_price below really comes from (stored only under ENTRY_FILL_RECORD)
    filled_qty = float(order.get('executedQty') or 0)
    if filled_qty <= 0:
        # An e2e testnet run caught this: the default ACK response always reports
        # executedQty "0" even when the order genuinely filled and opened a real position - the
        # order's own response is NOT trustworthy for fill size. positionRisk is.
        try:
            positions = be.position_risk(fsym)
        except Exception as e:
            log.warning('post-entry position check failed for %s: %s', fsym, e)
            positions = []
        pos_amt = abs(positions[0]['position_amt']) if positions else 0.0
        if pos_amt > 0:
            filled_qty = pos_amt
            fill_price = positions[0].get('entry_price') or fill_price
            price_source = 'position' if positions[0].get('entry_price') else price_source
            log.warning('%s: entry response reported zero fill - using positionRisk as the '
                        'source of truth (qty=%.6g)', fsym, filled_qty)
        else:
            _mark_error(sig, 'entry order reported zero fill and no position was found', ctx, expect=('entering',))
            return
    sig[f'{p}_entry_price'] = fill_price
    sig[f'{p}_qty'] = filled_qty
    sig[f'{p}_opened_at'] = trades.utcnow().isoformat()
    _commit_open(sig, ctx, fsym)
    _record_entry_slippage(sig, p, e_disp, fill_price)
    account_sync.capture_entry_context(sig)
    _fire_on_fill(st, sig, fsym, ctx)
    # AUDIT v3: save right here, before placing protective orders - a real position now exists
    # and this is the fill detail (price/qty/opened_at) a kill right after this point would
    # otherwise lose, leaving only the earlier 'entering' breadcrumb on disk. It isn't a silent
    # gap even without this: recover_orphaned_entries() already handles 'entering' + a real
    # position on restart, and reconcile() already restores a missing SL/TP for ANY 'open'
    # position on every pass regardless of how it reached that status - but saving here means
    # that recovery takes the normal, direct reconcile() path instead of the special-cased
    # orphan-recovery one, and the fill details are never missing even for a few seconds.
    if save_fn:
        try:
            save_fn()
        except Exception as e:
            log.warning('post-fill save failed for %s (%s) - continuing anyway', fsym, e)

    _place_protective_orders(sig, fsym, opp_side, filled_qty, sl_disp, tp_disp, ctx)
    _tg(ctx, f"{ctx.telegram_prefix} ✅ {fsym} {sig['side']} دخلت عند {fill_price:g} (qty {filled_qty:g}, رافعة {lev}x)", ref=sig.get('id'))
    _record_entry_fill(sig, fsym, order, price_source, ctx)         # A5/F6: record-only, AFTER the protection and the message; never raises
    if sig.get(f'{p}_risk_scale'):
        _tg(ctx, f"{ctx.telegram_prefix} ⚖️ {fsym}: نص المخاطرة (فيه {sig.get(f'{p}_same_dir_open')} صفقات مفتوحة في نفس الاتجاه)")
    note = _undersized_note(sig, p, fsym, ctx)
    if note:
        _tg(ctx, note, ref=sig.get('id'))


UNDERSIZED_FRAC = 0.5      # info only: a trade whose step-rounded quantity risks less than this fraction of the target risk is announced (nothing is skipped or resized)


def _undersized_note(sig, p, fsym, ctx):
    """Info line (never a skip): the quantity rounds DOWN to the symbol's step, so the real risk can only be below the target - say so when it is under half of it."""
    real, target = sig.get(f'{p}_real_risk_usd'), sig.get(f'{p}_risk_usd')
    if not real or not target or real >= UNDERSIZED_FRAC * target:
        return None
    return (f"{ctx.telegram_prefix} ℹ️ {fsym}: الكمية اتقرّبت لأقرب خطوة للعملة - المخاطرة الفعلية {real:.2f}$ "
            f"({real / target * 100:.0f}% من المستهدف {target:.2f}$)")


def _record_entry_slippage(sig, p, signal_price, fill_price):
    """T0.4: planned (futures-anchored) entry vs the real fill, in basis points; POSITIVE = worse
    for us (paid more on a LONG, received less on a SHORT). Record-only."""
    try:
        if not signal_price or not fill_price:
            return
        adverse = (fill_price - signal_price) if sig['side'] == 'LONG' else (signal_price - fill_price)
        sig[f'{p}_signal_entry'] = signal_price
        sig[f'{p}_entry_slippage_bps'] = round(adverse / signal_price * 1e4, 2)
    except Exception as e:  # noqa: BLE001
        log.debug('entry slippage not recorded: %s', e)


EXIT_ENTRY_FILL_ATTEMPTS = 2
ENTRY_FILL_RETRY_S = 1.5


def _record_entry_fill(sig, fsym, order, price_source, ctx):
    """A5/F6 entry point (config.ENTRY_FILL_RECORD, default off). The entry runs INSIDE bot.run_cycle's trades.LOCK, so the userTrades read (3 tries, back-offs, a retry sleep) must never run here:
    the source is stored at once (no network) and the read runs on a short-lived daemon thread (safety review 2026-11-26). Never raises."""
    if not config.ENTRY_FILL_RECORD:
        return
    try:
        sig[f'{ctx.field_prefix}_entry_price_source'] = price_source
        threading.Thread(target=_record_entry_fill_now, args=(sig, fsym, order, price_source, ctx), name='entry-fill-record', daemon=True).start()
    except Exception as e:  # noqa: BLE001
        log.warning('%s: entry fill record could not start (%s)', fsym, e.__class__.__name__)


def _record_entry_fill_now(sig, fsym, order, price_source, ctx):
    """The worker of _record_entry_fill (runs on its own thread, holds no lock). RECORD-ONLY: stores <p>_entry_price_source ('order_avg' | 'position' | 'planned') and, from the entry order's own fills (userTrades
    by orderId), the REAL average fill: <p>_entry_avg_fill, <p>_entry_fill_qty, <p>_entry_fills_n, <p>_entry_fill_diff_bps (vs <p>_entry_price). It never changes entry_price, the
    quantity, the SL or the TPs, and it runs after they are placed. One retry if the fills do not yet add up to the filled quantity; any failure is logged and leaves the source only."""
    if not config.ENTRY_FILL_RECORD:
        return
    p = ctx.field_prefix
    try:
        sig[f'{p}_entry_price_source'] = price_source
        oid = (order or {}).get('orderId')
        if not oid:
            return
        want = float(sig.get(f'{p}_qty') or 0.0)
        for attempt in range(EXIT_ENTRY_FILL_ATTEMPTS):
            fills = [f for f in ctx.be._request('GET', '/fapi/v1/userTrades', {'symbol': fsym, 'orderId': oid, 'limit': 1000}) if str(f.get('orderId')) == str(oid)]
            qty = sum(float(f['qty']) for f in fills)
            if fills and (not want or qty >= want * 0.99):
                break
            if attempt + 1 < EXIT_ENTRY_FILL_ATTEMPTS:
                time.sleep(ENTRY_FILL_RETRY_S)
        if not fills or qty <= 0:
            sig[f'{p}_entry_fill_source'] = 'unavailable'
            return
        avg = sum(float(f['price']) * float(f['qty']) for f in fills) / qty
        sig[f'{p}_entry_avg_fill'] = avg
        sig[f'{p}_entry_fill_qty'] = qty
        sig[f'{p}_entry_fills_n'] = len(fills)
        sig[f'{p}_entry_fill_source'] = 'trades'
        ep = float(sig.get(f'{p}_entry_price') or 0.0)
        sig[f'{p}_entry_fill_diff_bps'] = round((avg - ep) / ep * 1e4, 2) if ep else None
        if sig.get(f'{p}_signal_entry') and (not want or qty >= want * 0.99):       # a partial set of fills is not the average
            _record_entry_slippage(sig, p, sig[f'{p}_signal_entry'], avg)     # the figure written at entry could use the planned price (then it reads 0): the REAL fill replaces it
    except Exception as e:  # noqa: BLE001
        log.warning('%s [%s]: entry fill record failed (%s)', fsym, p, e.__class__.__name__)


def _skip_unverifiable(sig, fsym, ctx, what, err):
    """A4 (config.LIVE_ENTRY_FAIL_CLOSED, live engine only): the exchange's own rules for this symbol (TRADING status / MIN_NOTIONAL) could not be read, so the entry is NOT sent.
    Nothing is placed, the signal is marked skipped (no retry: its entry window passes), one log ERROR and one Telegram line. The default (flag off) keeps the old fail-open behaviour."""
    p = ctx.field_prefix
    sig[f'{p}_status'] = 'skipped_exchange_info'
    sig[f'{p}_skip_reason'] = f'{what} could not be verified (exchange info unavailable: {err.__class__.__name__})'
    log.error('%s [%s]: entry skipped, %s could not be verified (%s)', fsym, p, what, err.__class__.__name__)
    _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym}: مقدرناش نتأكد من شروط العملة على البورصة ({what}) - اتخطينا الدخول للأمان (LIVE_ENTRY_FAIL_CLOSED)", ref=sig.get('id'))


def _place_entry_idempotent(symbol, side, qty, client_id, ctx=_TESTNET_CTX):
    """2d: MARKET entry with newClientOrderId=client_id. On a timeout or an unknown status,
    queries by clientOrderId BEFORE retrying - never double-enters."""
    try:
        existing = ctx.be.query_order(symbol, client_id)
    except Exception as e:
        log.warning('pre-entry idempotency check failed for %s (%s) - proceeding to place', client_id, e)
        existing = None
    if existing is not None:
        return existing
    try:
        return ctx.be.new_order(symbol, side, 'MARKET', quantity=qty, new_client_order_id=client_id,
                                 new_order_resp_type='RESULT')
    except Exception as e:
        log.warning('entry order call failed/timed out for %s (%s) - checking by clientOrderId '
                    'before any retry', client_id, e)
        # T0.13: a well-formed Binance rejection (insufficient margin, bad quantity, ...) is a DEFINITIVE "no order";
        # a timeout / transport error / "execution status unknown" is not - that one stays unconfirmed (None).
        api_err = getattr(ctx.be, 'BinanceAPIError', None)
        definitive = (api_err is not None and isinstance(e, api_err)
                      and getattr(e, 'code', None) in _ENTRY_REJECT_CODES)      # allow-list: any unknown code stays unconfirmed
        try:
            found = ctx.be.query_order(symbol, client_id)
        except Exception as e2:
            log.warning('post-failure order lookup also failed for %s: %s', client_id, e2)
            found = None
        if found is None and definitive:
            return {'_rejected': f'{getattr(e, "code", "?")}: {getattr(e, "msg", e)}'}
        return found


def _record_sl_latency(sig, p):
    """T0.4: seconds from the entry fill to the FIRST moment the SL was positively known to protect
    the position. Stored once per position; record-only (never affects any order decision)."""
    try:
        if f'{p}_sl_latency_s' in sig or not sig.get(f'{p}_opened_at'):
            return
        opened = datetime.fromisoformat(sig[f'{p}_opened_at'])
        sig[f'{p}_sl_latency_s'] = round(max(0.0, (trades.utcnow() - opened).total_seconds()), 2)
    except Exception as e:  # noqa: BLE001
        log.debug('sl latency not recorded: %s', e)


def _mark_sl_confirmed(sig, ctx=_TESTNET_CTX):
    """Called every time the SL is positively known to be protecting the position (found
    present, freshly placed, or the position was closed at market in lieu of it) - anchors
    _sl_protection_deadline_exceeded's clock to the LAST known-good moment, not just the
    original fill, so a long-healthy position that later has one blip doesn't look like it's
    been unprotected since entry."""
    p = ctx.field_prefix
    # T0.4b: the latency is "fill -> the FIRST time the SL was ever confirmed". A position that already
    # has a confirmation (any earlier pass, even from a previous process / pre-metric code) must never
    # get one stored later: ONDOUSDT 2026-11-11 was confirmed within ~1 s, then a deploy's first
    # reconcile re-confirmed it 452 s after the fill and the old code stored that as the latency.
    first_confirmation = not sig.get(f'{p}_sl_last_confirmed_at')
    sig[f'{p}_sl_missing'] = False
    sig[f'{p}_sl_last_confirmed_at'] = trades.utcnow().isoformat()
    if first_confirmation:
        _record_sl_latency(sig, p)


def _sl_protection_deadline_exceeded(sig, ctx=_TESTNET_CTX):
    """True once SL_PROTECTION_DEADLINE_SECONDS has passed since the SL was last confirmed
    protecting the position - falling back to the fill time if it has never once been
    confirmed. One of the two independent triggers (the other: MAX_SL_RESTORE_ATTEMPTS definite
    failures) that force a market close instead of retrying forever - see
    _ensure_protective_orders_present."""
    p = ctx.field_prefix
    anchor = sig.get(f'{p}_sl_last_confirmed_at') or sig.get(f'{p}_opened_at')
    if not anchor:
        return False
    try:
        anchor_dt = datetime.fromisoformat(anchor)
    except Exception:
        return False
    return (trades.utcnow() - anchor_dt).total_seconds() >= config.SL_PROTECTION_DEADLINE_SECONDS


def _adopt_existing_by_prefix(sig, stored_id_field, prefix, listing, id_field):
    """Backward-compatible order recognition - found the hard way: a real UNIUSDT redeploy
    reported its SL/TP2/TP3 all 'missing' on startup and was about to place fresh duplicates
    right next to orders an OLDER deployment had already placed and left resting. The single-
    order existence check (query_order/query_algo_order) only ever matches ONE exact id - if
    THIS pass's stored or freshly-computed id doesn't exactly match whatever an earlier version
    of this code (a different suffix scheme, or a crash before the id was ever persisted to
    state at all) actually placed it under, the exact-id check alone will always report
    'missing', no matter how many retries follow.
    Every client id this module has EVER generated for a given label, across its entire history
    (whether or not a plan-version or order-gen suffix got appended), has always started with
    the EXACT SAME prefix: f"{sig['id']}-SL" for the SL, f"{sig['id']}-{LABEL}" for each TP leg -
    never anything else (see _place_entry_idempotent/_exit_at_48h/panic's own ids for the same
    invariant elsewhere). This scans the real open-orders LISTING (open_orders/open_algo_orders -
    NEVER query_order/query_algo_order's single-id lookup, which can return a long-dead CANCELED
    order by id just as readily as a live one) for anything starting with that prefix, and if
    found, ADOPTS its real id as the signal's own stored one - every later call (cancel,
    idempotency checks) then targets the order that's ACTUALLY there, not a freshly-recomputed
    id that would silently place a duplicate alongside it. These listing endpoints only ever
    return currently-open orders, so anything found here is, by construction, never a dead one."""
    for o in (listing or []):
        oid = o.get(id_field) or ''
        if oid.startswith(prefix):
            sig[stored_id_field] = oid
            return o
    return None


def _regen_allowed(fsym, opp_side, ctx):
    """T0.4d guard: a dead-id re-placement is only ever allowed while the REAL position is open AND on the side this
    exit closes (opp_side SELL -> long, BUY -> short), read fresh right now. Flat, wrong side, or an unreadable
    position = no regeneration (fail closed): the caller keeps the pre-T0.4d behaviour (placement under the old id is
    simply rejected -4116), so a leg is never re-placed against a flat or flipped position."""
    try:
        positions = ctx.be.position_risk(fsym)
        amt = positions[0]['position_amt'] if positions else 0.0
    except Exception as e:  # noqa: BLE001
        log.warning('%s: dead-id re-placement skipped - could not read the position (%s)', fsym, e)
        return False
    ok = (amt > 0 and opp_side == 'SELL') or (amt < 0 and opp_side == 'BUY')
    if not ok:
        log.warning('%s: dead-id re-placement skipped - position amt=%s does not match a %s exit', fsym, amt, opp_side)
    return ok


def _exit_side_position_open(fsym, opp_side, ctx):
    """B1: True if the REAL position is open on the side this exit closes (opp_side SELL -> long, BUY -> short), False if flat / other side,
    None if it could not be read (never guessed)."""
    try:
        positions = ctx.be.position_risk(fsym)
        amt = positions[0]['position_amt'] if positions else 0.0
    except Exception as e:  # noqa: BLE001
        log.warning('%s: position read failed (%s)', fsym, e.__class__.__name__)
        return None
    return (amt > 0 and opp_side == 'SELL') or (amt < 0 and opp_side == 'BUY')


def _dead_leg_action(sig, fsym, opp_side, ctx, id_key, prefix, lister, id_field):
    """What to do with a leg whose stored id is held by a dead order -> 'adopted' | 'regen' | 'no'.
    FIRST scan the real open listing for a live order of the same leg (prefix = the signal id + leg): a crash between
    a fresh placement and the state save, or an order_gen bumped meanwhile, can leave a live twin under another id -
    adopt it instead of stacking a second one. A failed scan = 'no' (cannot rule a twin out). Only then, and only
    while the position guard allows it, bump to a fresh id ('regen')."""
    try:
        listing = lister()
    except Exception as e:  # noqa: BLE001
        log.warning('%s: dead-id re-placement skipped - could not list open orders (%s)', fsym, e)
        return 'no'
    if _adopt_existing_by_prefix(sig, id_key, prefix, listing, id_field) is not None:
        return 'adopted'
    if _regen_allowed(fsym, opp_side, ctx):
        _regen_leg_id(sig, ctx, id_key)
        return 'regen'
    return 'no'


def _regen_leg_id(sig, ctx, id_key):
    """T0.4d: the client id stored under id_key is permanently held by a finished-without-fill order (CANCELED /
    EXPIRED / REJECTED): Binance answers -4116 to every reuse, so re-placing under it can never succeed. Drop the
    stored id and bump order_gen so the next id has never been used (same mechanism _cancel_all_bot_orders uses).
    The id keeps the signal-id prefix, so ownership/scoped cancels are unaffected. Callers retry AT MOST once."""
    sig.pop(id_key, None)
    gen_key = f'{ctx.field_prefix}_order_gen'
    sig[gen_key] = sig.get(gen_key, 0) + 1


def _partly_executed(o):
    """True if a (dead) order already executed some quantity - a partially filled TP that was then cancelled/expired.
    Such a leg must NOT be silently re-placed in full (that would sell more at its price than the plan intended and
    starve the later legs): it keeps the pre-T0.4d behaviour (failure -> 3 attempts -> alert for a human)."""
    try:
        return float(o.get('executedQty') or 0) > 0
    except (TypeError, ValueError):
        return True


def _same_number(a, b):
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except Exception:  # noqa: BLE001
        return False


def _truthy(v):
    return v is True or str(v).lower() == 'true'


def _verify_sl_by_client_id(fsym, opp_side, trigger_price, client_algo_id, ctx):
    """-4116 on the SL: Binance says this clientAlgoId already exists. Accept it as OUR resting SL only if the
    order found under that id matches what we were about to place: symbol, side, STOP_MARKET, closePosition,
    trigger price, status open. -> 'match' | 'mismatch' (incl. nothing found) | 'unknown' (ONLY when the lookup
    call itself failed: no verdict, retried next pass, not counted; the SL deadline still applies)."""
    try:
        o = ctx.be.query_algo_order(client_algo_id)
    except Exception as e:  # noqa: BLE001
        log.warning('%s: -4116 on the SL but the lookup of %s failed (%s) - unknown, retrying next pass', fsym, client_algo_id, e)
        return 'unknown'
    if o is None:
        log.error('%s: -4116 on the SL but %s was not found by the lookup - inconsistent, treated as a failure (counted)', fsym, client_algo_id)
        return 'mismatch'
    if (o.get('symbol') == fsym and o.get('side') == opp_side and (o.get('orderType') or o.get('type')) == 'STOP_MARKET'
            and _truthy(o.get('closePosition')) and o.get('algoStatus') in _ORDER_DEAD_STATUSES):
        log.warning('%s: the SL id %s is held by a %s order - it can never be reused', fsym, client_algo_id, o.get('algoStatus'))
        return 'dead'
    ok = (o.get('symbol') == fsym and o.get('side') == opp_side
          and (o.get('orderType') or o.get('type')) == 'STOP_MARKET'
          and _truthy(o.get('closePosition'))
          and _same_number(o.get('triggerPrice', o.get('stopPrice')), trigger_price)
          and o.get('algoStatus') in _ALGO_OPEN_STATUSES)
    if not ok:
        log.error('%s: -4116 on the SL and the order under %s does NOT match (symbol=%r side=%r type=%r closePosition=%r '
                  'trigger=%r status=%r; wanted side=%s trigger=%s) - treated as a failure', fsym, client_algo_id,
                  o.get('symbol'), o.get('side'), o.get('orderType') or o.get('type'), o.get('closePosition'),
                  o.get('triggerPrice', o.get('stopPrice')), o.get('algoStatus'), opp_side, trigger_price)
    return 'match' if ok else 'mismatch'


def _verify_tp_by_client_id(fsym, opp_side, px, client_id, ctx):
    """Same for a TP leg (plain reduceOnly LIMIT order, looked up with query_order)."""
    try:
        o = ctx.be.query_order(fsym, client_id)
    except Exception as e:  # noqa: BLE001
        log.warning('%s: -4116 on a TP but the lookup of %s failed (%s) - unknown, retrying next pass', fsym, client_id, e)
        return 'unknown'
    if o is None:
        log.error('%s: -4116 on a TP but %s was not found by the lookup - inconsistent, treated as a failure', fsym, client_id)
        return 'mismatch'
    if (o.get('symbol') == fsym and o.get('side') == opp_side and o.get('type') == 'LIMIT'
            and _truthy(o.get('reduceOnly')) and o.get('status') in _ORDER_DEAD_STATUSES and not _partly_executed(o)):
        log.warning('%s: the TP id %s is held by a %s order - it can never be reused', fsym, client_id, o.get('status'))
        return 'dead'
    ok = (o.get('symbol') == fsym and o.get('side') == opp_side and o.get('type') == 'LIMIT'
          and _truthy(o.get('reduceOnly')) and _same_number(o.get('price'), px)
          and o.get('status') in _ORDER_OPEN_STATUSES)
    if not ok:
        log.error('%s: -4116 on a TP and the order under %s does NOT match (side=%r type=%r reduceOnly=%r price=%r status=%r; '
                  'wanted side=%s price=%s) - treated as a failure', fsym, client_id, o.get('side'), o.get('type'),
                  o.get('reduceOnly'), o.get('price'), o.get('status'), opp_side, px)
    return 'match' if ok else 'mismatch'


def _ensure_sl(sig, fsym, opp_side, sl_disp, ctx=_TESTNET_CTX, _regen=False, placed_out=None):
    """Idempotent: a no-op if the SL already exists (checked by clientAlgoId), so this is safe to
    call again from reconcile()/recovery without ever double-placing. Retried on every reconcile
    pass (hourly, stream-triggered, AND the dedicated SL watchdog - see start_sl_watchdog, which
    ticks independently every SL_WATCHDOG_INTERVAL_SECONDS) until it succeeds OR one of two caps
    is hit (MAX_SL_RESTORE_ATTEMPTS definite failures, or SL_PROTECTION_DEADLINE_SECONDS since the
    last confirmation), at which point the caller forces a market close instead - see
    _ensure_protective_orders_present.
    Returns 'exists' (already there, or just placed normally), 'closed_at_market' (the trigger
    price had already been passed - -2021 - so the position was closed directly instead, which
    also counts as 'protected'), or 'failed'. Never sends Telegram itself - callers decide
    alerting, and whether to de-duplicate repeated alerts across retries of the same failure."""
    be = ctx.be
    p = ctx.field_prefix
    # order_gen (bumped by _cancel_all_bot_orders only once it's cancelled a previous SL that may
    # still need restoring - see its own docstring) is folded in only once it's been bumped at
    # least once, preserving the original, unsuffixed f"{id}-SL" id for every signal that was
    # never cancelled-and-reprotected - same convention _ensure_tp already uses for exit_plan_version.
    gen = sig.get(f'{p}_order_gen')
    sl_client_id = sig.get(f'{p}_sl_client_algo_id') or (f"{sig['id']}-SL" + (f'-g{gen}' if gen else ''))
    sig[f'{p}_sl_client_algo_id'] = sl_client_id
    try:
        existing = be.query_algo_order(sl_client_id)
    except Exception as e:
        log.warning('SL existence check failed for %s (%s) - attempting to place anyway', fsym, e)
        existing = None
    if existing is None:
        # Backward-compatible fallback - see _adopt_existing_by_prefix's own docstring: an
        # exact-id miss here does NOT yet mean genuinely missing, only that THIS pass's id
        # doesn't match whatever is actually resting (a prior deployment's own id format, or
        # one never persisted to state at all).
        try:
            adopted = _adopt_existing_by_prefix(sig, f'{p}_sl_client_algo_id', f"{sig['id']}-SL",
                                                be.open_algo_orders(fsym), 'clientAlgoId')
        except Exception as e:
            log.warning('SL backward-compatible listing scan failed for %s (%s)', fsym, e)
            adopted = None
        if adopted is not None:
            existing = adopted
    fired_open = False
    if existing is not None and config.SL_ALGO_STATUS_STRICT and existing.get('algoStatus') in _ALGO_FIRED_STATUSES:
        held = _exit_side_position_open(fsym, opp_side, ctx)
        if held is None:                    # cannot tell whether it still protects anything: not confirmed, retried next pass (watchdog keeps looking)
            log.warning('%s [%s]: SL %s is %s and the position could not be read - SL not confirmed', fsym, p, sl_client_id, existing.get('algoStatus'))
            sig[f'{p}_sl_missing'] = True
            return 'unknown'
        fired_open = held
        if held:
            log.error('%s [%s]: SL %s is %s but the position is STILL OPEN - the SL did not close it, treating it as missing', fsym, p, sl_client_id, existing.get('algoStatus'))
    if existing is not None and existing.get('algoStatus') not in _ORDER_DEAD_STATUSES and not fired_open:
        _mark_sl_confirmed(sig, ctx)
        return 'exists'
    if existing is not None and not _regen:
        # T0.4d: the stored id is held by a dead (CANCELED/EXPIRED/REJECTED) algo order - re-placing under it is
        # always -4116. Adopt a live twin if there is one, else place under a fresh id (once).
        act = _dead_leg_action(sig, fsym, opp_side, ctx, f'{p}_sl_client_algo_id', f"{sig['id']}-SL",
                               lambda: be.open_algo_orders(fsym), 'clientAlgoId')
        if act == 'adopted':
            _mark_sl_confirmed(sig, ctx)
            return 'exists'
        if act == 'regen':
            log.warning('%s [%s]: SL %s is %s - re-placing under a fresh id', fsym, p, sl_client_id, existing.get('algoStatus'))
            return _ensure_sl(sig, fsym, opp_side, sl_disp, ctx, _regen=True, placed_out=placed_out)
    entry = sig.get(f'{p}_entry_price') or sig['entry']
    trigger_price = round_price_for_order(fsym, sl_disp, entry, sig.get('tick'), ctx, side=opp_side)
    try:
        be.new_algo_order(fsym, opp_side, 'STOP_MARKET', trigger_price=trigger_price,
                          close_position=True, working_type='CONTRACT_PRICE', client_algo_id=sl_client_id)
        _mark_sl_confirmed(sig, ctx)
        if placed_out is not None:
            placed_out.append(sl_client_id)     # THIS call placed it (the caller alerts only then)
        return 'exists'
    except be.BinanceAPIError as e:
        if e.code == be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER:
            # The price has already passed the SL's trigger level (e.g. a crash delayed placement
            # into a fast move) - a conditional stop there is meaningless; the stop's own job
            # (close now) is done directly instead of retrying the same rejected order forever.
            # This branch is SL-only: a TP's own -2021 handling (_ensure_tp) never closes
            # anything, it only reports and leaves the TP unset (the position isn't at risk from
            # a missing TP the way it is from a missing SL).
            log.error('%s: SL trigger %.6g already passed before it could be placed - closing at '
                      'market immediately instead', fsym, sl_disp)
            if _market_close_now(sig, fsym, opp_side, f"{sig['id']}-SLNOW", ctx):
                _mark_sl_confirmed(sig, ctx)
                return 'closed_at_market'
            sig[f'{p}_sl_missing'] = True
            return 'failed'
        if e.code == be.ERR_DUPLICATE_ORDER:
            # Same reasoning as _ensure_tp's own ERR_DUPLICATE_ORDER handling: the existence check
            # above either faulted or failed-safe right when this SAME client_algo_id already had
            # a real order under it - Binance's rejection just proved it still exists, so this is
            # confirmed-present, not a failure.
            log.info('%s: SL placement rejected as a duplicate of %s - already in place, not a failure',
                     fsym, sl_client_id)
            _mark_sl_confirmed(sig, ctx)
            return 'exists'
        if e.code == _ERR_CLIENT_ID_DUPLICATED:
            # T0.4c: real Binance answers a reused clientAlgoId with -4116, not -2010. Trust it ONLY after the
            # order under that id is looked up and matches what we meant to place.
            verdict = _verify_sl_by_client_id(fsym, opp_side, trigger_price, sl_client_id, ctx)
            if verdict == 'match':
                log.info('%s [%s]: SL placement hit -4116 but the resting order under %s matches - already in place',
                         fsym, p, sl_client_id)
                _mark_sl_confirmed(sig, ctx)
                return 'exists'
            if verdict == 'dead' and not _regen:
                act = _dead_leg_action(sig, fsym, opp_side, ctx, f'{p}_sl_client_algo_id', f"{sig['id']}-SL",
                                       lambda: be.open_algo_orders(fsym), 'clientAlgoId')
                if act == 'adopted':
                    _mark_sl_confirmed(sig, ctx)
                    return 'exists'
                if act == 'regen':
                    log.warning('%s [%s]: SL %s hit -4116 and is held by a dead order - re-placing under a fresh id', fsym, p, sl_client_id)
                    return _ensure_sl(sig, fsym, opp_side, sl_disp, ctx, _regen=True, placed_out=placed_out)
            if verdict == 'unknown':
                sig[f'{p}_sl_missing'] = True      # keeps the watchdog looking; NOT counted as a failed attempt
                return 'unknown'
        log.error('SL placement FAILED for %s [%s]: %s', fsym, p, e)
        sig[f'{p}_sl_missing'] = True
        return 'failed'
    except Exception as e:
        log.error('SL placement FAILED for %s [%s]: %s', fsym, p, e)
        sig[f'{p}_sl_missing'] = True
        return 'failed'


def _fresh_close_side_and_qty(fsym, ctx=_TESTNET_CTX):
    """Fetches the REAL position fresh and returns (close_side, qty) to flatten it in ITS OWN
    actual current direction - deliberately never derived from the signal's originally recorded
    side. A signal's side is what the bot INTENDED to open; it can disagree with the real
    position (a stale read, a prior bug, a race) and blindly closing based on intent rather than
    reality pushes an already-wrong-side position further wrong instead of correcting it -
    confirmed the hard way: a live position stuck flipped short for 46+ real days, every close
    attempt computing close_side from sig['side'] alone. Returns (None, 0.0) once CONFIRMED
    already flat. Deliberately RAISES (never swallows) a position_risk failure - the two outcomes
    are not interchangeable: "confirmed flat" and "couldn't tell" must never collapse into the
    same sentinel, or a caller that treats None as proof of nothing-left-to-do (_market_close_now,
    used from the SL -2021 path) could mark a position as safely closed/protected while it may
    still be sitting there for real, unconfirmed. Each caller decides for itself what a failed
    read should mean for ITS OWN contract - most should fail safe as a no-op this pass (the next
    reconcile pass re-reads fresh), but _market_close_now must not."""
    positions = ctx.be.position_risk(fsym)
    amt = positions[0]['position_amt'] if positions else 0.0
    if amt == 0:
        return None, 0.0
    return ('SELL' if amt > 0 else 'BUY'), abs(amt)


def _close_failed_text(fsym, ctx):
    return (f"{ctx.telegram_prefix} 🚨 {fsym}: مقدرناش نقفل الصفقة ونتأكد إنها اتقفلت - سبنا الـ SL والـ TP شغالين "
            f"زي ما هم، راجعها يدوي")


def _close_flat_then_cancel(sig, fsym, client_id, ctx=_TESTNET_CTX, alert=True):
    """T0.5 - THE order for every bot-initiated exit: reduceOnly MARKET close -> verify the position is FLAT ->
    only then cancel what is left (SL, TPs). The exchange SL is never cancelled while a position exists, so a failed,
    partial or unconfirmed close leaves the position exactly as protected as before. A residual position after the
    first close is retried ONCE with a fresh id (client_id + '-r1'). Returns True only when the position is confirmed
    flat AND the cancel ran; otherwise False, nothing cancelled, and one Telegram alert (alert=True). A reduceOnly order
    cannot open or flip a position, so a TP that fills during the close just shortens it.
    (The old CANCEL -> CLOSE -> SWEEP order - written against a stale TP outliving a close - is what let
    on_bot_event('sl') cancel a live SL under an open position: HBARUSDT 2026-11-13.)"""
    be = ctx.be
    p = ctx.field_prefix
    ok = False
    try:
        side, amt = _fresh_close_side_and_qty(fsym, ctx)
        for attempt in range(2):
            if side is None:
                break
            cid = client_id if attempt == 0 else f'{client_id}-r{int(time.time())}'    # fresh: a deterministic id already used (filled/dup) would make the retry a silent no-op
            try:
                be.new_order(fsym, side, 'MARKET', quantity=amt, reduce_only=True,
                             new_client_order_id=cid, new_order_resp_type='RESULT')
            except be.BinanceAPIError as e:
                if e.code == be.ERR_DUPLICATE_ORDER:
                    log.info('%s [%s]: close %s already placed (duplicate) - verifying', fsym, p, cid)
                else:
                    log.error('%s [%s]: close failed: %s', fsym, p, e)
            except Exception as e:
                log.error('%s [%s]: close failed: %s', fsym, p, e)
            side, amt = _fresh_close_side_and_qty(fsym, ctx)       # verification read (raises = unconfirmed)
        if side is None:
            ok = _cancel_all_bot_orders(sig, fsym, ctx, known_flat=True)
    except Exception as e:
        log.error('%s [%s]: close/verify failed - SL and TPs stay in place: %s', fsym, p, e)
    if not ok:
        log.error('%s [%s]: position NOT confirmed flat - SL and TPs left untouched', fsym, p)
        if alert:
            _tg(ctx, _close_failed_text(fsym, ctx))
    return ok


def _market_close_now(sig, fsym, opp_side, client_id, ctx=_TESTNET_CTX):
    """Closes the entire current position at market, right now, in the position's OWN actual direction (see
    _fresh_close_side_and_qty) - used when the SL's own trigger price has already been passed (or an SL could not be
    restored). `opp_side` is accepted for logging/signature compatibility only. T0.5: CLOSE -> VERIFY FLAT -> CANCEL
    (see _close_flat_then_cancel); the callers send their own alerts. Returns True only if confirmed flat."""
    return _close_flat_then_cancel(sig, fsym, client_id, ctx, alert=False)


def _ensure_tp(sig, fsym, opp_side, label, qty, px, ctx=_TESTNET_CTX, _regen=False):
    """Idempotent: a no-op if this TP already exists (checked by clientOrderId). qty <= 0 (e.g. a
    tiny fill that rounds to zero at this symbol's step size) is logged and skipped, never sent -
    Binance rejects a zero-quantity order with -4003.
    Returns True if nothing further needs doing (already existed, placed successfully, correctly
    skipped for zero qty, or already reported as 'would trigger immediately'), False only for a
    real placement failure - the caller (_ensure_protective_orders_present) uses this to cap
    retries instead of hammering the same rejected order forever."""
    be = ctx.be
    p = ctx.field_prefix
    # exit_plan_version (bumped by bot.py's /plan handler only when a plan actually changes on an
    # already-open signal) and order_gen (bumped by _cancel_all_bot_orders only once it's
    # cancelled a previous TP that may still need restoring - see its own docstring) are folded
    # into the id ONLY once each has been bumped at least once - preserving the original,
    # unsuffixed f"{id}-TP2"-style id for every signal that never needed either, while still
    # guaranteeing a freshly generated id (see rebalance_tp_legs, which clears the OLD stored id
    # before this runs again) never collides with a now-cancelled order's id - query_order would
    # otherwise still find a CANCELED order by that same id (Binance returns it regardless of
    # status) and this function's own idempotency check would then wrongly treat the TP as
    # already placed.
    version = sig.get('exit_plan_version')
    gen = sig.get(f'{p}_order_gen')
    default_id = (f"{sig['id']}-{label.upper()}" + (f'-{version}' if version else '')
                  + (f'-g{gen}' if gen else ''))
    client_id = sig.get(f'{p}_{label}_client_id') or default_id
    sig[f'{p}_{label}_client_id'] = client_id
    if qty <= 0:
        log.warning('%s %s: computed quantity rounds to zero (qty=%.6g) - skipping this TP',
                    fsym, label, qty)
        return True
    try:
        existing = be.query_order(fsym, client_id)
    except Exception as e:
        log.warning('%s existence check failed for %s (%s) - attempting to place anyway', label, fsym, e)
        existing = None
    if existing is None:
        # Backward-compatible fallback - see _adopt_existing_by_prefix's own docstring.
        try:
            adopted = _adopt_existing_by_prefix(sig, f'{p}_{label}_client_id', f"{sig['id']}-{label.upper()}",
                                                be.open_orders(fsym), 'clientOrderId')
        except Exception as e:
            log.warning('%s backward-compatible listing scan failed for %s (%s)', label, fsym, e)
            adopted = None
        if adopted is not None:
            existing = adopted
            client_id = sig[f'{p}_{label}_client_id']
    if existing is not None and existing.get('status') not in _ORDER_DEAD_STATUSES:
        return True
    if existing is not None and not _regen and not _partly_executed(existing):
        # T0.4d: this id is held by a dead (CANCELED/EXPIRED/REJECTED) order - re-placing under it is always -4116
        # (3 attempts, then a give-up alert). Callers only get here for a leg that is NOT filled (rebalance_tp_legs
        # probes FILLED first). Adopt a live twin if there is one, else a fresh id is the correct restore. Once only.
        act = _dead_leg_action(sig, fsym, opp_side, ctx, f'{p}_{label}_client_id', f"{sig['id']}-{label.upper()}",
                               lambda: be.open_orders(fsym), 'clientOrderId')
        if act == 'adopted':
            return True
        if act == 'regen':
            log.warning('%s %s: %s is %s - re-placing under a fresh id', fsym, label, client_id, existing.get('status'))
            return _ensure_tp(sig, fsym, opp_side, label, qty, px, ctx, _regen=True)
    entry = sig.get(f'{p}_entry_price') or sig['entry']
    px_rounded = round_price_for_order(fsym, px, entry, sig.get('tick'), ctx, side=opp_side)
    try:
        be.new_order(fsym, opp_side, 'LIMIT', quantity=qty, price=px_rounded, reduce_only=True,
                    time_in_force='GTC', new_client_order_id=client_id)
        return True
    except be.BinanceAPIError as e:
        if e.code == be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER:
            # 2e: a TP limit would execute immediately (price already beyond it) - report it
            # instead of silently failing or retrying as a market order.
            log.warning('%s %s would trigger immediately (price past level): %s', fsym, label, e)
            _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym} {trades.target_name(trades.exit_plan(sig), int(label[2:]))}: السعر فات المستوى بالفعل - "
                          f"الأمر مش هيتنفذ كـ limit عادي، راجعها يدوي")
            return True
        if e.code == be.ERR_DUPLICATE_ORDER:
            # The existence check above either faulted or failed-safe right when this SAME
            # client_id ALREADY had a real order under it (open, filled, or cancelled) - Binance
            # itself just proved that by rejecting this placement as a duplicate. Treating this as
            # a genuine failure (the old behavior) would burn retry attempts against an order that
            # can never succeed, eventually "giving up" and alerting about a leg that was actually
            # already handled all along (found via the Layer-9 simulation: a transient
            # query_order fault right after a leg filled made this function try to re-place it -
            # Binance's own de-dup is exactly what stops that from ever double-executing for real).
            log.info('%s %s: placement rejected as a duplicate of %s - already handled, not a failure',
                     fsym, label, client_id)
            return True
        if e.code == _ERR_CLIENT_ID_DUPLICATED:
            verdict = _verify_tp_by_client_id(fsym, opp_side, px_rounded, client_id, ctx)
            if verdict == 'match':
                log.info('%s %s: -4116 but the resting order under %s matches - already in place', fsym, label, client_id)
                return True
            if verdict == 'dead' and not _regen:
                act = _dead_leg_action(sig, fsym, opp_side, ctx, f'{p}_{label}_client_id', f"{sig['id']}-{label.upper()}",
                                       lambda: be.open_orders(fsym), 'clientOrderId')
                if act == 'adopted':
                    return True
                if act == 'regen':
                    log.warning('%s %s: -4116 and %s is held by a dead order - re-placing under a fresh id', fsym, label, client_id)
                    return _ensure_tp(sig, fsym, opp_side, label, qty, px, ctx, _regen=True)
            if verdict == 'unknown':
                return None                          # not a failure, not counted; retried next pass
        log.error('%s %s placement failed: %s', fsym, label, e)
        return False
    except Exception as e:
        log.error('%s %s placement failed: %s', fsym, label, e)
        return False


def _tp_legs(sig, fsym, qty, tp_disp, ctx):
    """[(label, qty_for_leg, price), ...] implementing sig's CHOSEN exit_plan's TP split
    (trades.EXIT_PLAN_LEGS) - qty split by fraction, Decimal-exact round_qty_for_order, the LAST
    leg getting the exact remainder so rounding can never lose or duplicate units.
    Split-too-small fallback: if any leg's qty would round to zero, or its notional would fall
    below the symbol's real exchange min_notional, the split itself isn't viable - instead
    returns a SINGLE leg for the FULL qty at the plan's FIRST level, and alerts once (deduped via
    sig[f'{ctx.field_prefix}_tp_split_fallback_alerted'], reset the moment conditions recover -
    e.g. a later reconcile pass with a since-grown qty) rather than on every call."""
    p = ctx.field_prefix
    plan = trades.exit_plan(sig)
    legs = trades.EXIT_PLAN_LEGS[plan]
    step = sig.get('step_size')
    try:
        min_notional = ctx.be.symbol_filters(fsym).get('min_notional')
    except Exception as e:
        log.warning('min_notional lookup failed for %s (%s) - falling back to the signal value', fsym, e)
        min_notional = None
    min_notional = min_notional if min_notional is not None else (sig.get('min_notional') or 0.0)

    def build(leg_list):
        # The LAST leg is the exact remainder - computed in Decimal: float `qty - used` gave 254.7 - 127.3 = 127.39999999999998, which the step floor turned into 127.3
        # (ARB 2026-11-20: 0.1 left open for 40 h after both legs filled).
        out, used = [], Decimal(0)
        for i, (n, frac) in enumerate(leg_list):
            raw = float(Decimal(str(qty)) - used) if i == len(leg_list) - 1 else qty * frac
            leg_qty = round_qty_for_order(fsym, raw, step, ctx)
            out.append((f'tp{n}', leg_qty, tp_disp[n - 1]))
            used += Decimal(str(leg_qty))
        return out

    split = build(legs)
    # qty<=0 (no real fill recorded at all yet, e.g. a test fixture or a brand-new signal before
    # its entry confirms) is NOT a "split too small" situation worth alerting about - there is
    # nothing to protect yet at all. _ensure_tp already silently skips a qty<=0 leg on its own.
    fallback_needed = qty > 0 and len(legs) > 1 and any(
        q <= 0 or (min_notional and q * px < min_notional) for _, q, px in split)
    sig[f'{p}_tp_split_fallback'] = fallback_needed
    if fallback_needed and not sig.get(f'{p}_tp_split_fallback_alerted'):
        sig[f'{p}_tp_split_fallback_alerted'] = True
        log.warning('%s: %s plan split too small (min_notional %.2f$) - closing everything at the '
                    'first level instead', fsym, plan, min_notional)
        _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym}: الكمية صغيرة - اتقفل الكل عند أول هدف بدل "
                      f"تقسيم خطة {trades.EXIT_PLAN_LABELS[plan]}")
    elif not fallback_needed:
        sig[f'{p}_tp_split_fallback_alerted'] = False
    if fallback_needed:
        first_n = legs[0][0]
        return [(f'tp{first_n}', round_qty_for_order(fsym, qty, step, ctx), tp_disp[first_n - 1])]
    return split


def _place_protective_orders(sig, fsym, opp_side, qty, sl_disp, tp_disp, ctx=_TESTNET_CTX):
    """2e: SL via the Algo Order API (STOP_MARKET closePosition - conditional types were migrated
    off the plain order endpoint on 2025-12-09); TP legs per sig's chosen exit_plan (_tp_legs),
    each a plain reduceOnly LIMIT order. Safe to call more than once for the same signal
    (recovery, reconcile) - every order below is placed idempotently."""
    sl_result = _ensure_sl(sig, fsym, opp_side, sl_disp, ctx)
    if sl_result in ('failed', 'unknown'):
        # T0.4c: the SL is not confirmed - never keep the watchdog/reconcile away while the (slower) TP legs and
        # the Telegram message follow. No-op when called from recovery/reconcile (nothing registered there).
        _inflight_end(sig, ctx)
    if sl_result == 'closed_at_market':
        _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: السعر فات مستوى الـ SL قبل ما نضيفه - قفلنا الصفقة فوراً بالسعر الحالي")
    elif sl_result == 'unknown':
        log.warning('%s [%s]: SL state unknown after -4116 (lookup gave no verdict) - the next pass re-checks', fsym, ctx.field_prefix)
    elif sl_result == 'failed':
        _tg(ctx, f"{ctx.telegram_prefix} 🚨 URGENT: {fsym} فشلنا نحمي الصفقة بـ Stop Loss - تدخل يدوي فوري! "
                      f"(هيتعاد المحاولة تلقائياً كل reconcile)")
    for label, leg_qty, price in _tp_legs(sig, fsym, qty, tp_disp, ctx):
        _ensure_tp(sig, fsym, opp_side, label, leg_qty, price, ctx)


# ---- bot-layer event hooks (2f, 2g) ----

def on_bot_event(st, sig, ev, ctx=_TESTNET_CTX):
    """Hooks into the bot layer's own SL/TP/48h detection (price-based, from closed candles) - used ONLY to trigger the
    forced exit. The actual close/PnL of record always comes from reconcile()'s real order/position/income data, never
    from this synthetic event. T0.5: 'sl' and 'tp3' (the bot layer considers the trade over) CLOSE the real position
    FIRST (reduceOnly market), verify it flat, and only then cancel the leftovers; if the close fails the exchange SL and
    TPs stay exactly as they were (the old code cancelled them under an open position and relied on the next reconcile
    to restore the SL - HBARUSDT 2026-11-13, ~20 min of an open position after the bot recorded -1R)."""
    if sig.get(f'{ctx.field_prefix}_status') != 'open':
        return
    kind = ev['kind']
    fsym = sig.get('futures') or sig['symbol']
    if kind in ('sl', 'tp3'):
        _close_flat_then_cancel(sig, fsym, f"{sig['id']}-BOT{kind.upper()}", ctx)
    elif kind == 'time':
        _exit_at_48h(sig, fsym, ctx)


def _exit_at_48h(sig, fsym, ctx=_TESTNET_CTX):
    """CLOSE -> VERIFY FLAT -> CANCEL (see _close_flat_then_cancel): the resting orders are only cancelled once the
    position is flat; a failed close keeps them and the overdue-48h retry in reconcile tries again."""
    p = ctx.field_prefix
    if _close_flat_then_cancel(sig, fsym, f"{sig['id']}-T48", ctx):
        _tg(ctx, f"{ctx.telegram_prefix} ⌛ {fsym}: قفلنا الباقي بعد 48 ساعة")
    sig[f'{p}_close_reason'] = sig.get(f'{p}_close_reason') or 'time'


# ---- reconciliation (2h) ----

def _resolve_symbol_collisions(st, ctx=_TESTNET_CTX):
    """Defense in depth: if two tracked-open signals ever end up both claiming the SAME symbol
    (the collision bot.py's candidate filter and _execute_entry's ownership-checked adopt guard
    are meant to prevent outright - this is the backstop for if they're ever bypassed, or for
    state that predates them), alert once and detach the NEWER signal (by {p}_opened_at) from
    tracking - WITHOUT touching any real order or position. We don't know for certain which
    signal's orders are the ones actually protecting the real position, so the safe move is to
    stop the newer signal from being treated as open (it can no longer be reconciled, cancel/
    restore orders, or be double-counted toward MAX_OPEN) and leave the real exchange state
    exactly as it is for a human to untangle. The OLDER signal keeps full ownership/tracking,
    unaffected."""
    p = ctx.field_prefix
    by_symbol = {}
    for sig in _tracked_open(st, ctx):
        fsym = sig.get('futures') or sig['symbol']
        by_symbol.setdefault(fsym, []).append(sig)
    for fsym, sigs in by_symbol.items():
        if len(sigs) <= 1:
            continue
        sigs.sort(key=lambda s: s.get(f'{p}_opened_at') or '')
        owner, *dupes = sigs
        for dup in dupes:
            if dup.get(f'{p}_collision_detached'):
                continue
            dup[f'{p}_collision_detached'] = True
            dup[f'{p}_status'] = 'error'
            dup[f'{p}_skip_reason'] = (f"detached: {fsym} is also claimed by an older signal "
                                       f"({owner['id']}) - no real order/position was touched")
            log.error('%s: signal %s and %s both claim an open position - detaching the newer '
                      'one (%s) from tracking, leaving all real orders/positions untouched',
                      fsym, owner['id'], dup['id'], dup['id'])
            _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: صفقتين بيتابعوا نفس المركز الحقيقي "
                          f"({owner['id']} و {dup['id']}) - فصلنا الأحدث عن التتبع بس من غير ما "
                          f"نلمس أي أمر أو مركز حقيقي، راجعها يدوي فوراً")


def reconcile(st, ctx=_TESTNET_CTX):
    """Once per hourly cycle, plus (debounced) on every user-data-stream event. Never raises."""
    if not ctx.be.enabled():
        return
    try:
        recover_orphaned_entries(st, ctx)
    except Exception as e:
        log.warning('recover_orphaned_entries failed: %s', e)
    try:
        _resolve_symbol_collisions(st, ctx)
    except Exception as e:
        log.warning('_resolve_symbol_collisions failed: %s', e)
    for sig in _tracked_open(st, ctx):
        fsym = sig.get('futures') or sig['symbol']
        if is_entry_in_flight(sig, ctx):       # T0.4c: its own entry thread is still placing the SL/TPs
            continue
        try:
            _reconcile_one(sig, fsym, ctx)
        except Exception as e:
            log.warning('reconcile failed for %s: %s', fsym, e)
    try:
        check_hidden_positions(st, ctx)
    except Exception as e:
        log.warning('check_hidden_positions failed: %s', e)
    _resend_pending_close_messages(st, ctx)    # A10: a live close message Telegram refused is retried here, last, so a Telegram outage never delays a position check


# ---- T0.5b: a real position the bot owns must never be invisible ----
# Incident LTCUSDT-2026111315 (live, 2026-11-13): the bot layer closed the signal, it moved to STATE['closed'], /status listed
# only STATE['open'], yet the real position stayed open for ~10 h and counted toward MAX_OPEN_LIVE. Nothing alerted. Three
# conditions now alert (once each, re-armed when the condition clears):
#   hidden   - a tracked-open position whose signal is not in STATE['open'] (so /status would not list it)
#   stuck    - the bot layer closed the signal (remaining 0) but the last exchange read still shows a position
#              (the T0.5 close failed or was never attempted; the exchange SL/TPs are untouched)
#   orphan   - an exchange position that no tracked signal (entering/open) and no manual position (account_sync) explains.
#              T0.13: with OR without bot-prefixed orders (before, only a position with own-prefix orders alerted, so an
#              unprotected position left by an unconfirmed entry was silent)
HIDDEN_ORPHAN_MIN_INTERVAL_S = 300          # the orphan scan costs 1 position_risk call: not on every stream-triggered pass
_last_orphan_scan = {}


def _hidden_alert(st, ctx, key, text):
    alerted = st.setdefault('hidden_alerts', {})
    if key in alerted:
        return False
    alerted[key] = trades.utcnow().isoformat()
    _tg(ctx, f'{ctx.telegram_prefix} 🚨 {text}')
    return True


def check_hidden_positions(st, ctx=_TESTNET_CTX, scan_orphans=None):
    """Never raises. Returns the list of alert keys sent by THIS call (for tests)."""
    p = ctx.field_prefix
    sent, current = [], set()
    open_ids = {s['id'] for s in st['open']}
    for sig in _tracked_open(st, ctx):
        fsym = sig.get('futures') or sig['symbol']
        if sig['id'] not in open_ids:
            k = f'{p}:{sig["id"]}:hidden'
            current.add(k)
            if _hidden_alert(st, ctx, k, f'{fsym}: في مركز حقيقي مفتوح ({sig["id"]}) بس الإشارة مش في قايمة /status '
                                          f'(متحركة للمقفولة) - بيتحسب في الحد الأقصى. راجعه فوراً'):
                sent.append(k)
        if sig.get('remaining', 1) <= 0 and (sig.get(f'{p}_seen_amt') or 0) > 0:
            k = f'{p}:{sig["id"]}:stuck'
            current.add(k)
            if _hidden_alert(st, ctx, k, f'{fsym}: البوت اعتبر الصفقة مقفولة ({sig["id"]}) لكن المركز الحقيقي لسه مفتوح '
                                          f'({sig[f"{p}_seen_amt"]:g}) - الـ SL على المنصة متسبش. راجعه فوراً'):
                sent.append(k)
    alerted = st.get('hidden_alerts') or {}
    for k in [k for k in list(alerted) if k.startswith(p + ':') and not k.endswith(':orphan') and k not in current]:
        alerted.pop(k, None)                                   # condition cleared: re-arm (list(): other threads may add keys)
    now = time.monotonic()
    if scan_orphans is None:
        scan_orphans = now - _last_orphan_scan.get(p, -1e9) >= HIDDEN_ORPHAN_MIN_INTERVAL_S
    if scan_orphans and ctx.be.enabled():
        _last_orphan_scan[p] = now
        try:
            rows = ctx.be.position_risk()
        except Exception as e:
            log.warning('orphan scan: position_risk failed: %s', e)
            return sent
        known = {(s.get('futures') or s['symbol']) for s in st['open'] + st['closed']
                 if s.get(f'{p}_status') in ('entering', 'open')}
        known |= {m.get('symbol') for m in (st.get('manual_positions') or [])}
        # T0.13: ANY untracked position is alerted - with or without bot-prefixed orders (an unprotected position left by an
        # unconfirmed entry has NO orders at all). Only what account_sync tracks as manual (above) is exempt. Alert only:
        # the position is never touched, and no order read is needed any more.
        orphans = set()
        for r in rows:
            sym = r['symbol']
            if sym in known or abs(r.get('position_amt') or 0) <= 0:
                continue
            orphans.add(sym)
            k = f'{p}:{sym}:orphan'
            if _hidden_alert(st, ctx, k, f'{sym}: مركز حقيقي مفتوح ومفيش إشارة بتتابعه ومش مسجل كمركز يدوي - '
                                          f'البوت مش بيديره ومفيش ضمان إن عليه SL. راجعه فوراً'):
                sent.append(k)
        for k in [k for k in list(alerted) if k.startswith(p + ':') and k.endswith(':orphan') and k.split(':')[1] not in orphans]:
            alerted.pop(k, None)
    return sent


def _track_gating_call_failure(sig, fsym, which, ctx=_TESTNET_CTX):
    """Called whenever a call that GATES SL verification itself fails (position_risk,
    open_algo_orders) - this correctly never counts as a definite SL-restore attempt (see
    MAX_SL_RESTORE_ATTEMPTS in _ensure_protective_orders_present) because we don't actually know
    the SL is missing, only that we couldn't check. But if we genuinely can't tell for
    SL_LISTING_FAILURE_ALERT_SECONDS, the operator needs to know it's Binance itself that's the
    problem (not the bot silently giving up) - alerted exactly once per failing streak, and the
    bot keeps retrying the gating call itself every pass regardless (free - no cap needed here).
    `which` gets its own independent clock per gating call, so one recovering doesn't mask the
    other still failing."""
    p = ctx.field_prefix
    since_key = f'{p}_{which}_failing_since'
    alerted_key = f'{p}_{which}_fail_alerted'
    since = sig.get(since_key)
    if since is None:
        sig[since_key] = trades.utcnow().isoformat()
        return
    try:
        since_dt = datetime.fromisoformat(since)
    except Exception:
        return
    if (trades.utcnow() - since_dt).total_seconds() < config.SL_LISTING_FAILURE_ALERT_SECONDS:
        return
    if sig.get(alerted_key):
        return
    sig[alerted_key] = True
    minutes = int(config.SL_LISTING_FAILURE_ALERT_SECONDS // 60)
    _tg(ctx, f"{ctx.telegram_prefix} ⚠️ مش قادر أتأكد من الـ SL على {fsym} من {minutes} دقايق - "
                  f"Binance مش بيرد. راجع الصفقة يدوي.")


def _clear_gating_call_failure(sig, which, ctx=_TESTNET_CTX):
    p = ctx.field_prefix
    sig.pop(f'{p}_{which}_failing_since', None)
    sig[f'{p}_{which}_fail_alerted'] = False


def _enforce_position_matches_signal(sig, fsym, signed_amt, ctx=_TESTNET_CTX):
    """Reconcile invariant: the real exchange position must never be on the OPPOSITE side from
    what this signal intended to open, or bigger than what this signal itself actually entered -
    either means something (a bug, a race, a double-fill) pushed the real position somewhere
    this signal never authorized. Alerts URGENTLY (once per episode, re-arms once resolved) and
    immediately reduces it back with a reduceOnly order, in the position's OWN actual direction
    (see _fresh_close_side_and_qty) - never re-deriving direction from sig['side'], which is
    exactly the assumption that let a flipped position stay flipped for 46+ real days before this
    check existed."""
    p = ctx.field_prefix
    alerted_key = f'{p}_position_mismatch_alerted'
    expected_sign = 1 if sig['side'] == 'LONG' else -1
    actual_sign = 1 if signed_amt > 0 else -1
    intended_qty = sig.get(f'{p}_qty') or 0.0
    wrong_side = actual_sign != expected_sign
    oversized = intended_qty > 0 and abs(signed_amt) > intended_qty * 1.001
    if not (wrong_side or oversized):
        sig.pop(alerted_key, None)
        return
    if not sig.get(alerted_key):
        sig[alerted_key] = True
        reason = 'بعكس اتجاه الصفقة' if wrong_side else 'أكبر من اللي البوت فتحه فعلياً'
        _tg(ctx, f"{ctx.telegram_prefix} 🚨🚨 URGENT: {fsym} المركز الحقيقي {reason} - بنصغّره فوراً!")
    try:
        close_side, qty = _fresh_close_side_and_qty(fsym, ctx)
    except Exception as e:
        log.error('%s: safety position-mismatch correction could not re-read the position: %s', fsym, e)
        return  # fails safe - the next reconcile pass re-reads fresh and retries
    if close_side is None:
        return
    if not wrong_side:
        qty = min(qty, abs(signed_amt) - intended_qty)  # same side, just trim the excess
        if qty <= 0:
            return
    # T0.5: the SL/TPs are never cancelled under an open position. Wrong side: close the WHOLE position, verify flat,
    # then cancel (those orders were built for the opposite direction); _ensure_protective_orders_present re-places
    # fresh protection if a position remains. Oversized (same side): only trim the excess - the closePosition SL and the
    # TPs sized to the intended quantity stay valid, so nothing is cancelled.
    if wrong_side:
        return _close_flat_then_cancel(sig, fsym, f"{sig['id']}-SAFETY-{int(trades.utcnow().timestamp())}", ctx, alert=False)    # the URGENT mismatch alert (once per episode) already went out
        return
    try:
        ctx.be.new_order(fsym, close_side, 'MARKET', quantity=qty, reduce_only=True,
                         new_client_order_id=f"{sig['id']}-SAFETY-{int(trades.utcnow().timestamp())}")
    except Exception as e:
        log.error('%s: safety position-mismatch correction failed: %s', fsym, e)


# ---- T0.5: one reconcile pass per signal at a time ----
# The cycle thread, the user-data-stream thread and the SL watchdog can all reconcile the same signal at once
# (HBARUSDT 2026-11-13: two "NO stop-loss" lines 0.6 s apart -> two alerts). A memory-only claim under a LEAF lock
# (no network or other lock inside); a pass that finds the signal claimed skips it - the running pass does the work and
# the next pass re-checks. A claim older than RECONCILE_CLAIM_MAX_SECONDS is taken over, so a hung pass cannot keep the
# SL watchdog away.
_RECONCILE_CLAIM_LOCK = threading.Lock()
_reconcile_claims = {}


def _claim_reconcile(sig, ctx):
    """Returns a unique claim token or None if another pass holds a fresh claim."""
    key = (ctx.field_prefix, sig['id'])
    now = time.monotonic()
    with _RECONCILE_CLAIM_LOCK:
        cur = _reconcile_claims.get(key)
        if cur is not None and now - cur[0] < config.RECONCILE_CLAIM_MAX_SECONDS:
            return None
        token = object()
        _reconcile_claims[key] = (now, token)
        return token


def _release_reconcile(sig, ctx, token):
    """Releases only OUR claim: a stale pass that finishes after a newer pass took over must not drop the newer claim."""
    with _RECONCILE_CLAIM_LOCK:
        cur = _reconcile_claims.get((ctx.field_prefix, sig['id']))
        if cur is not None and cur[1] is token:
            _reconcile_claims.pop((ctx.field_prefix, sig['id']), None)


def _reconcile_one(sig, fsym, ctx=_TESTNET_CTX, force=False):
    """force=True (the SL watchdog, which only runs when an SL is believed missing) ignores other passes' claims: a claim
    must never delay restoring an SL. The 'restored' alert is sent only by the pass that placed the SL, so a forced
    overlap cannot duplicate it."""
    token = None if force else _claim_reconcile(sig, ctx)
    if not force and token is None:
        log.info('%s [%s]: another reconcile pass is already running for this signal - skipping', fsym, ctx.field_prefix)
        return
    try:
        _reconcile_one_inner(sig, fsym, ctx)
    finally:
        if token is not None:
            _release_reconcile(sig, ctx, token)


def _reconcile_one_inner(sig, fsym, ctx=_TESTNET_CTX):
    try:
        positions = ctx.be.position_risk(fsym)
    except Exception as e:
        log.warning('reconcile: position_risk failed for %s: %s', fsym, e)
        _track_gating_call_failure(sig, fsym, 'position_risk', ctx)
        return
    _clear_gating_call_failure(sig, 'position_risk', ctx)
    signed_amt = positions[0]['position_amt'] if positions else 0.0
    amt = abs(signed_amt)
    sig[f'{ctx.field_prefix}_seen_amt'] = amt        # T0.5b: what the last successful read showed (check_hidden_positions)
    if amt <= 0:
        _finalize_close(sig, fsym, ctx)
        return
    if _enforce_position_matches_signal(sig, fsym, signed_amt, ctx):
        return     # T0.5: the whole position was just closed and the orders cancelled - nothing to protect; the next pass finalizes
    _ensure_protective_orders_present(sig, fsym, ctx, remaining_amt=amt)
    _maybe_sweep_dust(sig, fsym, amt, ctx)
    _maybe_retry_overdue_48h_exit(sig, fsym, amt, ctx)


def _maybe_sweep_dust(sig, fsym, amt, ctx):
    """LIVE_DUST_SWEEP only (LIVE engine): every planned TP leg has been recorded as filled and what is left is at most ONE quantity step and under 2% of the entry quantity - a
    rounding remainder that no order will ever close (ARB 2026-11-20: 0.1 open for 40 h). Closes it with the one sanctioned exit (reduceOnly MARKET -> verify flat -> cancel the
    rest), once per trade (<p>_dust_sweep_tried); a failed close alerts through that helper and is not retried every pass."""
    p = ctx.field_prefix
    if not (config.LIVE_DUST_SWEEP and ctx is _LIVE_CTX) or sig.get(f'{p}_dust_sweep_tried'):
        return
    step, entered = sig.get('step_size'), sig.get(f'{p}_qty') or 0.0
    if not step or not entered or amt > step * 1.0001 or amt >= 0.02 * entered:
        return
    legs = [n for n, _f in trades.EXIT_PLAN_LEGS[trades.exit_plan(sig)]]
    if not legs or not all(sig.get(f'{p}_tp{n}_filled_at') for n in legs):
        return
    try:                                                              # the close re-reads the position and closes ALL of it: re-check the size right now
        now_amt = abs(ctx.be.position_risk(fsym)[0]['position_amt'])
    except Exception as e:  # noqa: BLE001
        log.warning('%s: dust sweep skipped - position re-read failed (%s)', fsym, e.__class__.__name__)
        return
    if not 0 < now_amt <= step * 1.0001:
        return
    sig[f'{p}_dust_sweep_tried'] = True
    log.warning('%s: sweeping a %g remainder after every TP leg filled', fsym, now_amt)
    _close_flat_then_cancel(sig, fsym, f"{sig['id']}-DUST", ctx)


def _ensure_protective_orders_present(sig, fsym, ctx=_TESTNET_CTX, remaining_amt=None):
    """Crash-safety for 'after entry, before SL' AND 'after SL, before TPs': checks the SL and
    BOTH TP orders independently (any subset may be missing, depending on exactly when a crash
    happened) and restores whichever is missing, idempotently. Also covers the original 2h spec
    ('a bot position has NO SL: place it immediately and send an URGENT alert')."""
    be = ctx.be
    p = ctx.field_prefix
    try:
        opp_side_and_levels = trades._futures_anchor(sig)
    except Exception as e:
        log.error('cannot verify protective orders for %s - futures_anchor failed: %s', fsym, e)
        _tg(ctx, f"{ctx.telegram_prefix} 🚨 URGENT: {fsym} مش قادرين نتأكد من مستويات الحماية - تدخل يدوي فوري! ({html.escape(str(e)[:200])})")
        return
    _, sl_disp, tp_disp = opp_side_and_levels
    opp_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'

    try:
        algos = be.open_algo_orders(fsym)
    except Exception as e:
        log.warning('reconcile: open_algo_orders failed for %s: %s', fsym, e)
        algos = None
        _track_gating_call_failure(sig, fsym, 'open_algo_orders', ctx)
    if algos is not None:
        _clear_gating_call_failure(sig, 'open_algo_orders', ctx)
        has_sl = any(a.get('clientAlgoId') == sig.get(f'{p}_sl_client_algo_id') for a in algos)
        if not has_sl:
            # Backward-compatible: an exact-id miss here does NOT yet mean genuinely missing -
            # check by prefix (see _adopt_existing_by_prefix's own docstring) before logging/
            # alerting "NO stop-loss order" for an SL that is actually sitting there under a
            # DIFFERENT id (an older deployment's own format, or one never persisted to state at
            # all) - found via a real UNIUSDT incident that logged exactly this false alarm.
            has_sl = _adopt_existing_by_prefix(sig, f'{p}_sl_client_algo_id', f"{sig['id']}-SL",
                                               algos, 'clientAlgoId') is not None
        if has_sl:
            _mark_sl_confirmed(sig, ctx)
        else:
            log.error('%s: bot position has NO stop-loss order - restoring immediately', fsym)
            _placed = []
            sl_result = _ensure_sl(sig, fsym, opp_side, sl_disp, ctx, placed_out=_placed)
            if sl_result == 'exists':
                sig[f'{p}_sl_restore_alerted'] = False
                sig[f'{p}_sl_restore_failures'] = 0
                if _placed:       # T0.5: alert only when THIS pass placed the SL (not when another pass/thread already had)
                    _tg(ctx, f"{ctx.telegram_prefix} 🚨 URGENT: {fsym} كان بدون Stop Loss - رجعناه تلقائياً عند {sl_disp:g}")
            elif sl_result == 'closed_at_market':
                sig[f'{p}_sl_restore_alerted'] = False
                sig[f'{p}_sl_restore_failures'] = 0
                _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: السعر فات مستوى الـ SL - قفلنا الصفقة فوراً بالسعر الحالي")
            else:
                # Retried on every reconcile pass regardless (hourly, stream-triggered, AND the
                # dedicated SL watchdog below - this is reached from all three the same way) -
                # but a DEFINITE placement failure (not just "couldn't verify", see the
                # open_algo_orders try/except above, which must keep failing safe and never
                # counts here) counts toward TWO independent, bounded caps: a number of attempts
                # (MAX_SL_RESTORE_ATTEMPTS) AND a wall-clock deadline since the SL was last
                # confirmed protecting the position (SL_PROTECTION_DEADLINE_SECONDS) - whichever
                # is hit first. Past either, leaving the position open with no SL any longer is
                # worse than closing it: force a market close instead of retrying forever. Below
                # both caps, only ALERTED once per failure streak, so a stuck condition doesn't
                # spam Telegram every pass - the flag resets above the moment it succeeds, so a
                # LATER failure (after a success) alerts again correctly.
                unknown = sl_result == 'unknown'     # T0.4c: -4116 with no verdict: NOT a failed attempt (the deadline still applies)
                if not unknown:
                    sig[f'{p}_sl_restore_failures'] = sig.get(f'{p}_sl_restore_failures', 0) + 1
                attempts_exhausted = (not unknown) and sig[f'{p}_sl_restore_failures'] >= MAX_SL_RESTORE_ATTEMPTS
                deadline_exceeded = _sl_protection_deadline_exceeded(sig, ctx)
                if attempts_exhausted or deadline_exceeded:
                    trigger = (f'{MAX_SL_RESTORE_ATTEMPTS} محاولات فاشلة' if attempts_exhausted else
                              f'{config.SL_PROTECTION_DEADLINE_SECONDS} ثانية من غير تأكيد الـ SL')
                    log.error('%s: giving up restoring SL (%s) - closing the position at market '
                              'instead of leaving it unprotected indefinitely', fsym, trigger)
                    sig[f'{p}_sl_restore_failures'] = 0
                    _closed_ok = _market_close_now(sig, fsym, opp_side, f"{sig['id']}-SLGIVEUP", ctx)
                    health.record('watchdog', ctx=p, action='sl_giveup_close', symbol=fsym)  # after the close: I/O never delays it
                    if _closed_ok:
                        sig[f'{p}_sl_restore_alerted'] = False
                        sig[f'{p}_giveup_fail_alerted'] = False
                        _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: فشلنا نرجع الـ Stop Loss ({trigger}) - "
                                      f"قفلنا الصفقة فوراً بالسعر الحالي للحماية")
                    elif not sig.get(f'{p}_giveup_fail_alerted'):    # once per episode: the watchdog retries every tick
                        sig[f'{p}_giveup_fail_alerted'] = True
                        _tg(ctx, f"{ctx.telegram_prefix} 🚨🚨 URGENT: {fsym} فشلنا نرجع الـ Stop Loss ({trigger})، "
                                      f"ومحاولة قفل الصفقة بالسعر الحالي فشلت كذلك - تدخل يدوي فوري وعاجل جداً!")
                elif not unknown and not sig.get(f'{p}_sl_restore_alerted'):
                    sig[f'{p}_sl_restore_alerted'] = True
                    _tg(ctx, f"{ctx.telegram_prefix} 🚨 URGENT: {fsym} بدون Stop Loss وفشلنا نرجعه تلقائي - تدخل يدوي "
                                  f"فوري! (هيتعاد المحاولة تلقائياً كل reconcile، التنبيه ده مرة واحدة بس)")

    rebalance_tp_legs(sig, fsym, ctx, opp_side=opp_side, tp_disp=tp_disp, remaining_amt=remaining_amt)


_ORDINALS = {1: 'الأول', 2: 'التاني', 3: 'التالت'}


def _announce_tp_fill(sig, fsym, label, probed, wanted, remaining_amt, ctx):
    """LIVE_USER_STREAM only, LIVE engine only: ONE message when a TP leg is first recorded as filled and the position is still open (the last planned leg and a flat position
    get the close message instead). The announce-once marker is persisted BEFORE the send, so a crash can lose the message but never repeat it. R and $ are the leg's own
    result at its real average price, gross of fees."""
    p = ctx.field_prefix
    if not (config.LIVE_USER_STREAM and ctx is _LIVE_CTX):
        return
    planned = sorted(wanted, key=lambda w: w[0])
    labels = [w[0] for w in planned]
    if label not in labels or label == labels[-1] or (remaining_amt is not None and remaining_amt <= 0):
        return
    k = labels.index(label)
    leg_qty, leg_px = planned[k][1], planned[k][2]
    try:
        px = float(probed.get('avgPrice')) if probed and float(probed.get('avgPrice') or 0) > 0 else leg_px
        q = float(probed.get('executedQty')) if probed and float(probed.get('executedQty') or 0) > 0 else leg_qty
    except (TypeError, ValueError):
        px, q = leg_px, leg_qty
    s = 1 if sig['side'] == 'LONG' else -1
    entry = sig.get(f'{p}_entry_price') or trades._futures_anchor(sig)[0]
    pnl = s * (px - entry) * q
    risk = sig.get(f'{p}_risk_usd') or 0.0
    r = pnl / risk if risk else 0.0
    total = sig.get(f'{p}_qty') or (q + sum(w[1] for w in planned[k + 1:]))
    word = trades._frac_word(q / total) if total else 'جزء'
    if word in ('نص', 'تلت'):
        word += ' الصفقة'
    _e, sl_disp, tp_disp = trades._futures_anchor(sig)
    d = trades.decimals(sig['tick'] * (sig.get('price_scale') or 1) if sig.get('tick') else sig.get('tick'), _e)
    nxt_label, _nq, nxt_px = planned[k + 1]
    with trades.LOCK:
        first = trades.mark_announced(sig, f'tpmsg:{p}:{label}')
    if not first:
        return
    _persist_state()                                              # the marker is on disk BEFORE the message
    n = int(label[2:])
    plan_name = trades.exit_plan(sig)
    with telegram.quiet():                                        # a TP leg that filled is good news, not an alert: no sound
        _tg(ctx, f"{ctx.telegram_prefix} 🎯 {fsym}: {trades.target_name(plan_name, n)} اتحقق — اتقفل {word} ({r:+.1f}R | {pnl:+.2f}$). "
                 f"الباقي مستني {trades.target_name(plan_name, int(nxt_label[2:]))} عند {trades.fmt(nxt_px, d)}، والـ SL عند {trades.fmt(sl_disp, d)}.", ref=sig.get('id'))


def rebalance_tp_legs(sig, fsym, ctx=_TESTNET_CTX, opp_side=None, tp_disp=None, remaining_amt=None):
    """Reconciles the REAL open TP orders against sig's CURRENT exit_plan (trades.exit_plan):
    cancels any open TP order whose label isn't part of the current plan (a stale leg left over
    from a plan /plan has since changed), then restores (idempotently, via _ensure_tp) any leg
    the current plan wants that isn't open yet - covering both normal crash-recovery (nothing
    changed, a leg is simply missing) and a /plan-driven rebalance. Already-FILLED legs are never
    touched - this only ever acts on orders Binance still reports as open.
    A FILLED leg looks EXACTLY like a missing one to the open-orders listing (both are simply
    absent from it) - found the hard way: a real UNIUSDT TP2 that filled while the bot was down
    got logged "missing - restoring" on every startup, even though _ensure_tp's own separate
    exact-id lookup (which DOES see FILLED, unlike the listing) correctly never re-placed it, so
    no real harm was ever done - just a false alarm, every single pass. Before concluding a leg
    is genuinely missing, this now checks (a) its own exact id for a FILLED status, and (b),
    when that can't resolve it (e.g. a migration case with no known id at all), whether the
    REAL remaining position is already small enough to be consistent with this leg's own share
    having been removed - reduceOnly structurally cannot have reduced it any other way.
    opp_side/tp_disp: passed by _ensure_protective_orders_present's reconcile pass, which already
    computed them; recomputed here when called directly (e.g. /plan's own immediate call).
    remaining_amt: the real position's current size (also from that same pass) - optional, only
    used for the position-size corroboration above; omitted by /plan's own direct call, which
    simply skips that one extra signal."""
    be = ctx.be
    p = ctx.field_prefix
    if opp_side is None or tp_disp is None:
        try:
            _, _, tp_disp = trades._futures_anchor(sig)
        except Exception as e:
            log.error('cannot rebalance TP legs for %s - futures_anchor failed: %s', fsym, e)
            return
        opp_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
    qty = sig.get(f'{p}_qty') or 0
    wanted = _tp_legs(sig, fsym, qty, tp_disp, ctx)
    wanted_labels = {label for label, _, _ in wanted}
    try:
        opens = be.open_orders(fsym)
    except Exception as e:
        log.warning('reconcile: open_orders failed for %s: %s', fsym, e)
        return
    open_ids = {o.get('clientOrderId') for o in opens}
    for label in ('tp1', 'tp2', 'tp3'):
        if label in wanted_labels:
            continue
        cid = sig.get(f'{p}_{label}_client_id')
        if not cid or cid not in open_ids:
            continue
        try:
            be.cancel_order(fsym, cid)
            log.info('%s: cancelled stale %s order (plan is now %s)', fsym, label.upper(), trades.exit_plan(sig))
        except Exception as e:
            log.warning('cancelling stale %s for %s failed: %s', label, fsym, e)
            continue
        # clear the stored id so a FUTURE _ensure_tp call for this label (the plan switches back
        # to one that wants it again) generates a fresh id instead of reusing this now-cancelled
        # one - query_order would otherwise still find the CANCELED order by that same id and
        # wrongly treat the TP as already placed (see _ensure_tp's own docstring/comment).
        sig.pop(f'{p}_{label}_client_id', None)
        sig.pop(f'{p}_{label}_restore_failures', None)
    intended_qty = sig.get(f'{p}_qty') or 0.0
    for label, q, px in wanted:
        cid = sig.get(f'{p}_{label}_client_id')
        if cid and cid in open_ids:
            continue
        # Backward-compatible: an exact-id miss does NOT yet mean genuinely missing - check by
        # prefix (see _adopt_existing_by_prefix's own docstring) before logging/alerting "order
        # missing" for a TP that is actually sitting there under a DIFFERENT id (an older
        # deployment's own format, or one never persisted to state at all).
        if _adopt_existing_by_prefix(sig, f'{p}_{label}_client_id', f"{sig['id']}-{label.upper()}",
                                     opens, 'clientOrderId') is not None:
            continue
        # FILLED looks identical to missing in the open-orders listing above - check the terminal
        # status directly (see this function's own docstring) before ever logging/alerting.
        probe_id = cid or f"{sig['id']}-{label.upper()}"
        try:
            probed = be.query_order(fsym, probe_id)
        except Exception as e:
            log.warning('%s %s: FILLED-status probe failed (%s) - proceeding as if genuinely missing', fsym, label, e)
            probed = None
        already_filled = probed is not None and probed.get('status') == 'FILLED'
        if not already_filled and probed is None and intended_qty > 0 and remaining_amt is not None:
            # No order record at all under any id we know - the one other way this leg's own
            # share can have left the position is if it already filled under an id from before
            # this deployment ever knew about it.
            already_filled = remaining_amt <= (intended_qty - q) * 1.001
        if already_filled:
            first_record = not sig.get(f'{p}_{label}_filled_at')
            sig[f'{p}_{label}_filled_at'] = sig.get(f'{p}_{label}_filled_at') or trades.utcnow().isoformat()
            if probed and probed.get('avgPrice'):
                sig[f'{p}_{label}_filled_price'] = probed.get('avgPrice')
            sig.pop(f'{p}_{label}_restore_failures', None)
            if first_record:
                try:
                    _announce_tp_fill(sig, fsym, label, probed, wanted, remaining_amt, ctx)
                except Exception as e:  # noqa: BLE001  (a message must never break the reconcile)
                    log.warning('%s: TP fill message failed (%s)', fsym, e.__class__.__name__)
            continue
        fail_key = f'{p}_{label}_restore_failures'
        if sig.get(fail_key, 0) >= MAX_TP_RESTORE_ATTEMPTS:
            continue  # already gave up on this one and alerted once - SL stays untouched either way
        log.warning('%s: %s order missing - restoring (attempt %d/%d)', fsym, label.upper(),
                    sig.get(fail_key, 0) + 1, MAX_TP_RESTORE_ATTEMPTS)
        ok = _ensure_tp(sig, fsym, opp_side, label, q, px, ctx)
        if ok is None:       # T0.4c: -4116 whose lookup gave no verdict - retried next pass, not counted
            continue
        if ok:
            sig[fail_key] = 0
            continue
        sig[fail_key] = sig.get(fail_key, 0) + 1
        if sig[fail_key] >= MAX_TP_RESTORE_ATTEMPTS:
            log.error('%s: giving up restoring %s after %d failed attempts - SL stays untouched, '
                      'manual follow-up needed', fsym, label.upper(), MAX_TP_RESTORE_ATTEMPTS)
            _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: فشلنا نرجع {trades.target_name(trades.exit_plan(sig), int(label[2:]))} بعد {MAX_TP_RESTORE_ATTEMPTS} "
                          f"محاولات - وقفنا المحاولة. الـ SL لسه شغال، لازم تتابعها يدوي.")


def _maybe_retry_overdue_48h_exit(sig, fsym, remaining_amt, ctx=_TESTNET_CTX):
    """Crash-safety for 'during the 48h exit': the 48h exit is normally triggered exactly once,
    synchronously, by the bot layer's own 'time' event (on_bot_event -> _exit_at_48h). If that one
    attempt crashed or the close order itself failed before the real position actually closed,
    reconcile() retries it here on every pass, for as long as the deadline has passed and the
    position is still open - idempotent via the same deterministic clientOrderId.
    `remaining_amt` is NOT trusted as-is - it's whatever _reconcile_one saw at the TOP of this
    same pass, BEFORE _ensure_protective_orders_present ran, which can itself have already fully
    closed the position (e.g. _ensure_sl's -2021 "trigger already passed" branch, which calls
    _market_close_now directly) - found the hard way: blindly reduce-closing by a now-stale
    amount over-commits past a position that's already flat, flipping it short. Re-fetching here
    makes this function correct regardless of what the rest of this same reconcile pass did."""
    be = ctx.be
    p = ctx.field_prefix
    try:
        deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    except Exception:
        return
    if trades.utcnow() < deadline:
        return
    try:
        close_side, remaining_amt = _fresh_close_side_and_qty(fsym, ctx)
    except Exception as e:
        log.warning('48h overdue retry: position_risk failed for %s: %s', fsym, e)
        return
    if close_side is None:
        return  # already flat - nothing left for this retry to do
    # T0.5: CLOSE -> VERIFY FLAT -> CANCEL (see _close_flat_then_cancel); same deterministic id as _exit_at_48h
    if _close_flat_then_cancel(sig, fsym, f"{sig['id']}-T48", ctx, alert=False):    # no alert per pass: _exit_at_48h alerted once
        log.warning('%s: 48h deadline passed and position still open - retried the reduceOnly close', fsym)
    sig[f'{p}_close_reason'] = sig.get(f'{p}_close_reason') or 'time'


def recover_orphaned_entries(st, ctx=_TESTNET_CTX):
    """Crash-safety for 'after entry, before SL': if the process died during or right after the
    entry's real network call (see on_signal_sent's save_fn, which persists {p}_status=
    'entering' + {p}_client_id BEFORE that call), a real position may now exist with nothing
    protecting it, and no signal marked 'open' to tell reconcile() to look at it. Called once at
    bot startup and again at the start of every reconcile() pass. Idempotent: a signal already
    resolved to 'open'/'closed'/'error' is never revisited here."""
    be = ctx.be
    p = ctx.field_prefix
    if not be.enabled():
        return
    for sig in st['open'] + st['closed']:
        if sig.get(f'{p}_status') != 'entering':
            continue
        _recover_entering_one(st, sig, ctx)


def _ensure_live_risk(sig, ctx):
    """B10 (LIVE_RISK_RECONSTRUCT, live only): the adopt / recovery paths see a signal that normally already carries live_risk_usd (set by the sizing path). When it is MISSING (an older
    backup, a record from before the field), set it from the wallet the trade was sized on - balance_at_entry when captured, else the Binance balance now (never the env fallback) - so the
    $->R conversion is right. An existing value is NEVER overwritten. Called AFTER the protective orders are placed. Never raises."""
    if ctx is not _LIVE_CTX or not config.LIVE_RISK_RECONSTRUCT:
        return
    try:
        if sig.get('live_risk_usd'):
            return
        bal = sig.get('balance_at_entry')                             # preferred: the wallet the trade was sized on. The balance NOW can be higher after a winning day (a slightly looser $->R); only used when this is missing
        src = 'balance_at_entry'
        if not (isinstance(bal, (int, float)) and bal > 0):
            bal, src = account_sync.get_balance_for_sizing()
            if src != 'binance':
                log.warning('%s: live_risk_usd is missing and the wallet balance is unreadable - not reconstructed (the env fallback would be the wrong wallet)', sig.get('symbol'))
                return
        risk = float(bal) * trades.risk_pct(sig) / 100
        if risk > 0 and not sig.get('live_risk_usd'):
            sig['live_risk_usd'] = risk
            log.warning('%s: risk_reconstructed live_risk_usd=%.4f (%s %.2f x %.2f%%)', sig.get('symbol'), risk, src, float(bal), trades.risk_pct(sig))
            health.record('risk_reconstructed', symbol=sig.get('symbol'), source=src, risk_usd=round(risk, 4))
    except Exception as e:  # noqa: BLE001
        log.warning('%s: risk reconstruction failed (%s)', sig.get('symbol'), e.__class__.__name__)


def _recover_entering_one(st, sig, ctx=_TESTNET_CTX):
    """One 'entering' signal of recover_orphaned_entries (also called every watchdog tick for an UNCONFIRMED entry,
    T0.13). Returns nothing; every decision is a compare-and-set on the status."""
    be = ctx.be
    p = ctx.field_prefix
    # Defense in depth: {p}_status='entering' and {p}_client_id are always set together, in
    # the same two lines, right before the risky entry call (see _execute_entry) - so this
    # should never actually differ in practice. Requiring BOTH explicitly means a signal can
    # only ever be adopted here if it carries the bot's OWN entry clientOrderId breadcrumb,
    # never just because its status happens to read 'entering'.
    if sig.get(f'{p}_client_id') != f"{sig['id']}-E":
        log.warning('%s: %s_status is "entering" but %s_client_id is missing/unexpected '
                    '(%r) - skipping recovery for this signal defensively',
                    sig.get('symbol'), p, p, sig.get(f'{p}_client_id'))
        return
    fsym = sig.get('futures') or sig['symbol']
    # T0.4c: an entry that is still in flight in THIS process is not an orphan (see _inflight_begin).
    if is_entry_in_flight(sig, ctx):
        log.info('%s [%s]: entry still in flight - not an orphan, recovery skips it', fsym, p)
        return
    try:
        positions = be.position_risk(fsym)
    except Exception as e:
        log.warning('recovery: position_risk failed for %s: %s', fsym, e)
        return
    amt = abs(positions[0]['position_amt']) if positions else 0.0
    if amt <= 0:
        if sig.get(f'{p}_entry_unconfirmed_at'):
            _settle_unconfirmed_flat(sig, fsym, ctx)       # T0.13: the order may still fill / be unknown - ask the exchange
            return
        changed, prev = _cas_status(
            sig, ctx, ('entering',), 'error',
            {f'{p}_skip_reason': 'recovered after a restart: entry never confirmed on the exchange - not retried'},
            unless_inflight=True)
        if not changed:
            log.info('%s [%s]: recovery found no position but the signal changed meanwhile (%r) - left alone', fsym, p, prev)
            return
        log.error('%s [%s]: entry left in "entering" state with no real position after a restart '
                  '- marking as failed, not retrying', fsym, p)
        return
    log.warning('%s [%s]: recovered an orphaned real position after a restart - adopting and protecting it', fsym, p)
    try:
        _, sl_disp, tp_disp = trades._futures_anchor(sig)
    except Exception as e:
        log.error('cannot protect recovered position %s - futures_anchor failed: %s', fsym, e)
        _tg(ctx, f"{ctx.telegram_prefix} 🚨 URGENT: {fsym} عنده صفقة حقيقية بعد إعادة التشغيل بس مقدرناش "
                      f"نحسب مستوياتها - تدخل يدوي فوري! ({html.escape(str(e)[:200])})")
        return
    opp_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
    changed, prev = _cas_status(
        sig, ctx, ('entering',), 'open',
        {f'{p}_entry_price': positions[0].get('entry_price') or sig.get(f'{p}_entry_price'),
         f'{p}_qty': amt,
         f'{p}_opened_at': sig.get(f'{p}_opened_at') or trades.utcnow().isoformat()},
        unless_inflight=True)
    if not changed:
        log.info('%s [%s]: recovery lost the race (status now %r or entry in flight) - not adopting', fsym, p, prev)
        return
    _fire_on_fill(st, sig, fsym, ctx)
    _place_protective_orders(sig, fsym, opp_side, amt, sl_disp, tp_disp, ctx)
    _ensure_live_risk(sig, ctx)                                          # B10: after the SL is on the exchange
    _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym}: استرجعنا صفقة حقيقية كانت معلقة من قبل إعادة التشغيل - الحماية مُفعّلة دلوقتي")


_ORDER_GONE_STATUSES = {'CANCELED', 'CANCELLED', 'EXPIRED', 'EXPIRED_IN_MATCH', 'REJECTED'}


def _unconfirmed_age_seconds(sig, ctx):
    try:
        return (trades.utcnow() - datetime.fromisoformat(sig[f'{ctx.field_prefix}_entry_unconfirmed_at'])).total_seconds()
    except Exception:
        return 0.0          # unreadable marker: treat as fresh, never as expired (a closure needs positive evidence)


def _settle_unconfirmed_flat(sig, fsym, ctx):
    """T0.13: an UNCONFIRMED entry (see _mark_entry_unconfirmed) and the position read shows FLAT. Close the signal as an
    error only on positive evidence: the exchange says the order is canceled/expired/rejected, or the order is still NOT
    FOUND ENTRY_UNCONFIRMED_GRACE_SECONDS after the failure. A lookup that itself fails, or an order still working, keeps
    waiting. A FILLED order with a flat position is alerted (and closed as an error only after the grace, because a
    position read right after a fill can lag). Never places or cancels anything."""
    p = ctx.field_prefix
    age = _unconfirmed_age_seconds(sig, ctx)
    grace = config.ENTRY_UNCONFIRMED_GRACE_SECONDS
    try:
        order = ctx.be.query_order(fsym, sig[f'{p}_client_id'])
    except Exception as e:
        log.warning('%s [%s]: unconfirmed entry - order lookup failed (%s) - still waiting', fsym, p, e)
        return
    status = str((order or {}).get('status') or '').upper()
    if order is None:
        if age >= grace:
            _mark_error(sig, f'entry order not found {int(grace)}s after the failed confirmation - no position was opened',
                        ctx, expect=('entering',))
        return
    if status in _ORDER_GONE_STATUSES:
        _mark_error(sig, f'entry order {status.lower()} on the exchange - no position was opened', ctx, expect=('entering',))
        return
    try:
        executed = float(order.get('executedQty') or 0)
    except (TypeError, ValueError):
        executed = 0.0
    if status in ('FILLED', 'PARTIALLY_FILLED') or executed > 0:
        if not sig.get(f'{p}_unconfirmed_alerted'):
            sig[f'{p}_unconfirmed_alerted'] = True
            _tg(ctx, f"{ctx.telegram_prefix} 🚨 {fsym}: أمر الدخول اتنفذ على المنصة بس المركز مسطح - "
                          f"اتقفل برة البوت أو القراءة متأخرة. راجعه يدوي")
        if age >= grace:
            _mark_error(sig, 'entry order filled but the position is flat (closed outside the bot?)', ctx, expect=('entering',))
        return
    if age >= grace and not sig.get(f'{p}_unconfirmed_alerted'):
        sig[f'{p}_unconfirmed_alerted'] = True
        _tg(ctx, f"{ctx.telegram_prefix} ⚠️ {fsym}: أمر الدخول لسه شغال على المنصة ({status or 'غير معروف'}) "
                      f"بعد {int(grace)} ثانية - لسه بنراقبه")


_PERSIST = None          # set by bot.main: persists the whole state (never raises); the close message is announced only AFTER it ran


def set_persist(fn):
    global _PERSIST
    _PERSIST = fn


def _persist_state():
    fn = _PERSIST
    if fn is None:
        return
    try:
        fn()
    except Exception as e:  # noqa: BLE001  (a failed save must never swallow the message: the worst case is the old duplicate risk)
        log.warning('state persist before the close message failed: %s', e.__class__.__name__)


def _double_flat_on(ctx):
    return config.FINALIZE_DOUBLE_FLAT in ('both', 'testnet' if ctx.field_prefix == 'exec' else 'live')


def _confirm_flat(sig, fsym, ctx):
    """A1/F1: True only when a SECOND read, config.FLAT_CONFIRM_DELAY_S after the caller's, shows the symbol flat in BOTH the per-symbol and the account-wide position list. A position
    in either, or a failed read, returns False (nothing is touched by the caller; <p>_seen_amt is updated when a position is seen). One ERROR log + health record per episode."""
    p = ctx.field_prefix
    time.sleep(config.FLAT_CONFIRM_DELAY_S)
    try:
        one = ctx.be.position_risk(fsym)
        allp = ctx.be.position_risk()
    except Exception as e:  # noqa: BLE001
        log.warning('%s [%s]: second flat read failed (%s) - not finalizing this pass', fsym, p, e.__class__.__name__)
        return False
    amt = abs(one[0]['position_amt']) if one else 0.0
    if not amt:
        amt = max([abs(r.get('position_amt') or 0.0) for r in (allp or []) if r.get('symbol') == fsym] or [0.0])
    if amt > 0:
        sig[f'{p}_seen_amt'] = amt
        if not sig.get(f'{p}_flat_misread'):
            sig[f'{p}_flat_misread'] = True
            log.error('%s [%s]: the first flat read was WRONG - the position (%s) still exists; SL/TPs left untouched', fsym, p, amt)
            health.record('flat_misread', ctx=p, symbol=fsym)
        return False
    return True


def _finalize_close(sig, fsym, ctx=_TESTNET_CTX):
    """The position is gone (amt==0): cancel any stragglers, pull real income since the real
    entry, and finalize this signal's execution-layer result. Idempotent AND race-safe: the
    hourly cycle's own reconcile, a stream-triggered reconcile (debounced to every
    EXECUTION_RECONCILE_INTERVAL_SECONDS), and the SL watchdog can all observe the same now-flat
    position within moments of each other, on separate threads - e.g. a 48h-exit's own market
    close fires an ORDER_TRADE_UPDATE that the stream thread picks up almost instantly, while the
    SAME hourly cycle's reconcile step (later in that same run_cycle()) sees the identical fill a
    moment later. The status flip below happens FIRST, under trades.LOCK, before any of the
    slower per-close work (network calls, Telegram) - a plain `if ...: return` with no lock
    (the original code) lets two threads both pass the check before either sets 'closed',
    exactly what caused a real production duplicate close message.
    A1/F1 (config.FINALIZE_DOUBLE_FLAT names this engine): the caller's single flat read is NOT trusted. A second read >= FLAT_CONFIRM_DELAY_S later (symbol + account-wide) must agree,
    and the signal's OWN orders (client-id prefix) must be cancelled successfully, BEFORE the status flips; anything else leaves the signal 'open' with its SL/TPs untouched and the
    next pass retries. The delay is slept with no lock held."""
    p = ctx.field_prefix
    strict = _double_flat_on(ctx)
    if strict:
        if sig.get(f'{p}_status') == 'closed':
            return
        if not _confirm_flat(sig, fsym, ctx):
            return
        if not _cancel_all_bot_orders(sig, fsym, ctx, known_flat=True, strict=True, force_scoped=True):
            log.error('%s [%s]: flat confirmed twice but the signal\'s own SL/TP orders could not be cancelled - signal stays open, retried next pass', fsym, p)
            health.record('finalize_cancel_failed', ctx=p, symbol=fsym)
            return
    with trades.LOCK:
        if sig.get(f'{p}_status') == 'closed':
            return
        sig[f'{p}_status'] = 'closed'
        first = trades.mark_announced(sig, f'fin:{p}')            # T2.dup: this close is announced once, ever (persisted with the signal)
    if not strict:
        _cancel_all_bot_orders(sig, fsym, ctx, known_flat=True)    # only reached for a position the caller read as flat
    sig[f'{p}_closed_at'] = trades.utcnow().isoformat()
    sig[f'{p}_close_reason'] = sig.get(f'{p}_close_reason') or 'closed'
    # always present, even if the match below is pending/fails
    sig.setdefault(f'{p}_realized_pnl_usdt', None)
    sig.setdefault(f'{p}_realized_R', None)
    try:
        journal.resolve_close(sig, p, fsym)
    except Exception as e:
        log.warning('journal real-pnl resolution failed for %s/%s - closing without a real USDT figure yet: %s', fsym, p, e)
    real_pnl = sig.get(f'{p}_realized_pnl_usdt')
    real_r = sig.get(f'{p}_realized_R')
    pnl_txt = f"{real_pnl:+.2f}$" if real_pnl is not None else 'قيد التأكيد (هيتحدث لاحقاً)'
    r_txt = f"{real_r:+.2f}R" if real_r is not None else 'غير معروف'
    if not first:
        log.info('%s/%s: close already announced - not sending a second message', fsym, p)
        return
    summary = ''
    if ctx is not _TESTNET_CTX or config.TESTNET_NOTIFY == 'on':
        summary = _record_exit(sig, fsym, ctx)                      # the real exit legs from the exchange's own fills (never raises)
    _persist_state()                                               # marker + closed_at + pnl + exit reason are on disk BEFORE the send
    silent = False        # Ahmed's decision 2026-11-27: EVERY live close message rings, win or loss (the partial TP-leg messages stay quiet)
    if summary:
        text = f"{ctx.telegram_prefix} 🏁 {fsym} اتقفلت {summary} = {r_txt} | {pnl_txt}"
    else:
        text = f"{ctx.telegram_prefix} 🏁 {fsym}: الصفقة اتقفلت | PnL: {pnl_txt} | {r_txt}"
    queued = ctx is _LIVE_CTX and config.TELEGRAM_ASYNC_LIVE
    def _pend():                                                    # also the on_fail of a QUEUED send (item 8); may run on the alert thread -> a timed lock, never an unbounded wait
        _state_write(lambda: sig.__setitem__(f'{p}_close_msg_pending', {'text': text, 'silent': silent, 'tries': 0}))
        _persist_state()
    def _clear():                                                   # on_ok of a queued send: Telegram accepted it
        _state_write(lambda: sig.pop(f'{p}_close_msg_pending', None))
        _persist_state()
    qid = None
    if queued:
        qid = uuid.uuid4().hex
        _HELD.add(qid)                                              # item 8 follow-up 3: held BEFORE the marker is written, so the re-send pass never sees a marker without its holder
        with trades.LOCK:                                           # written + saved BEFORE the message is queued: a hard kill with the message still in the queue leaves the A10 re-send
            sig[f'{p}_close_msg_pending'] = {'text': text, 'silent': silent, 'tries': 0, 'queued_at': time.time(), 'qid': qid}
        _persist_state()
    mid = _send_close_message(ctx, text, sig, silent, on_fail=_pend, on_ok=_clear, qid=qid)
    if mid is None and ctx is _LIVE_CTX:
        # A10: the marker above is at-most-once; a REFUSED send (Telegram down / 429) must not lose the LIVE close message for ever. The text is kept on the signal and re-sent by a later
        # reconcile pass (_resend_pending_close_messages) until Telegram accepts it. Not covered: a process crash between the marker's persist and this line (a much narrower hole than before).
        sig[f'{p}_close_msg_pending'] = {'text': text, 'silent': silent, 'tries': 0}
        _persist_state()


def _send_close_message(ctx, text, sig, silent, on_fail=None, sync=False, on_ok=None, qid=None):
    """The ONE place a close message is sent (first send and re-send). A winning close is information (silent: no sound), a loss or an unknown result rings. Returns the message id or None.
    qid (item 8 follow-up 3): the id of the queued message; it stays in _HELD until the queue has finished with the item (accepted or refused, whichever callback runs last)."""
    if qid is not None:
        def _done(cb):
            def run():
                try:
                    if cb is not None:
                        cb()
                finally:
                    _HELD.discard(qid)
            return run
        on_fail, on_ok = _done(on_fail), _done(on_ok)
    with (telegram.quiet() if silent else contextlib.nullcontext()):
        res = _tg(ctx, text, ref=sig.get('id'), on_fail=on_fail, sync=sync, on_ok=on_ok)
    if qid is not None and res != _QUEUED:
        _HELD.discard(qid)                                          # not queued after all (a synchronous send): nobody else holds it
    return res


CLOSE_MSG_MAX_TRIES = 12
CLOSE_MSG_QUEUED_GRACE_S = 180             # item 8: a pending marker written for a QUEUED close message is left alone this long
CLOSE_MSG_HELD_MAX_S = 900                 # item 8 follow-up 3: a message the queue "holds" longer than this is re-sent anyway (a dead worker must not silence it for ever)


def _pend_age(pend):
    """Item 8 follow-up 2: the age in seconds of a pending marker's queued_at; an unreadable / missing value counts as 0 -> returns a large age (never recent); never raises."""
    try:
        q = float(pend.get('queued_at'))
    except (TypeError, ValueError):
        return float('inf')
    return time.time() - q


def _pend_recent(pend):
    """True only for a queued_at that is 0 <= age < CLOSE_MSG_QUEUED_GRACE_S. A corrupt value is not recent (the pass goes on), a FUTURE-dated one (clock step) is not recent either, so it is re-sent."""
    a = _pend_age(pend)
    return 0 <= a < CLOSE_MSG_QUEUED_GRACE_S


CLOSE_MSG_PER_PASS = 2                     # a Telegram outage costs ~50 s per refused send: at most this many tries per reconcile pass
_RESEND_LOCK = threading.Lock()            # the hourly loop and the stream thread both reconcile: only one of them re-sends at a time (a second one just skips)


def _resend_pending_close_messages(st, ctx):
    """A10: re-sends a LIVE close message that Telegram did not accept the first time. Idempotent (the pending text is removed once sent), bounded per message and per pass, stops at the
    first refusal (Telegram is down: do not stall the pass), never raises. Runs AFTER the position checks of reconcile, outside trades.LOCK."""
    if ctx is not _LIVE_CTX or not _RESEND_LOCK.acquire(blocking=False):
        return
    p = ctx.field_prefix
    try:
        sent_tries = 0
        for sig in list(st.get('closed', [])) + list(st.get('open', [])):
            pend = sig.get(f'{p}_close_msg_pending')
            if not isinstance(pend, dict) or sig.get(f'{p}_status') != 'closed':
                continue
            if not (isinstance(pend.get('text'), str) and pend['text'].strip()):       # malformed: nothing to send, never burn tries on it
                sig.pop(f'{p}_close_msg_pending', None)
                _persist_state()
                continue
            qid = pend.get('qid')
            if qid is not None:
                if qid in _HELD and _pend_age(pend) < CLOSE_MSG_HELD_MAX_S:
                    continue                # item 8 follow-up 3: the queue still holds it, however long the backlog: its own sender decides (no duplicate)
            elif _pend_recent(pend):
                continue                    # an older-style marker: still within the grace of the alert queue; an old marker (crash / dead queue) is re-sent
            if sent_tries >= CLOSE_MSG_PER_PASS:
                break
            sent_tries += 1
            pend['tries'] = int(pend.get('tries') or 0) + 1
            mid = _send_close_message(ctx, pend['text'], sig, bool(pend.get('silent')), sync=True)      # the re-send is synchronous (it runs last, bounded): a queued one could be lost without any marker left
            if mid is not None or pend['tries'] >= CLOSE_MSG_MAX_TRIES:
                sig.pop(f'{p}_close_msg_pending', None)
                if mid is None:
                    log.error('%s: the close message could not be sent after %d tries - giving up (the close itself is recorded)', sig.get('symbol'), pend['tries'])
                else:
                    log.info('%s: the close message was re-sent', sig.get('symbol'))
            _persist_state()
            if mid is None:
                break
    except Exception as e:  # noqa: BLE001
        log.warning('pending close messages: %s', e.__class__.__name__)
    finally:
        _RESEND_LOCK.release()


EXIT_FILLS_ATTEMPTS = 3       # A2/F5: reads of the fills listing before the close message is built (the last leg is sometimes not visible yet)
EXIT_FILLS_RETRY_S = 2.0
EXIT_FILLS_QTY_TOL = 0.03     # closing fills may be this share short of the entry quantity (rounding / a dust remainder) and still count as complete


def _record_exit(sig, fsym, ctx):
    """Stores <p>_exit_reason ('TP1'|'TP2'|'TP3'|'SL'|'TIME'|'PANIC'|'OTHER'|'TP+TIME') and <p>_exit_legs from the position-reducing fills of the trade, and returns the
    one-line summary for the close message ('' when the fills cannot be read: the caller then sends the plain message). Never raises."""
    p = ctx.field_prefix
    try:
        start, end = journal._start_of(sig, p), sig.get(f'{p}_closed_at')
        if not start or not end:
            return ''
        ms = lambda dt: int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
        opp = 'SELL' if sig['side'] == 'LONG' else 'BUY'
        expected = float(sig.get(f'{p}_qty') or 0.0)
        for attempt in range(EXIT_FILLS_ATTEMPTS):
            fills = ctx.be._request('GET', '/fapi/v1/userTrades', {'symbol': fsym, 'startTime': ms(start) - 60_000,
                                                                  'endTime': ms(datetime.fromisoformat(end)) + 120_000, 'limit': 1000})
            closing = [f for f in fills if f.get('side') == opp]
            seen = sum(float(f.get('qty') or 0.0) for f in closing)
            if not expected or seen >= expected * (1 - EXIT_FILLS_QTY_TOL):
                break                                        # the closing fills add up to the position: every leg is visible
            if attempt + 1 < EXIT_FILLS_ATTEMPTS:
                time.sleep(EXIT_FILLS_RETRY_S)               # a leg (e.g. TP2) is not in the fills listing yet: look again
        else:
            log.warning('%s/%s: closing fills %.6g of %.6g after %d reads - plain close message (not a guessed leg summary)', fsym, p, seen, expected, EXIT_FILLS_ATTEMPTS)
            sig[f'{p}_exit_incomplete'] = True
            return ''
        legs, reason = trades.classify_exit(sig, closing, sig.get(f'{p}_entry_price'), sig.get(f'{p}_close_reason'))
        if not legs:
            return ''
        sig[f'{p}_exit_reason'] = reason
        sig[f'{p}_exit_legs'] = [[l['label'], round(l['frac'], 3), round(l['r'], 2)] for l in legs]
        return trades.exit_summary_text(legs, reason, trades.exit_plan(sig))
    except Exception as e:  # noqa: BLE001
        log.warning('%s/%s: exit legs unavailable (%s) - plain close message', fsym, p, e.__class__.__name__)
        cr = sig.get(f'{p}_close_reason')
        if cr in ('time', 'panic', 'manual'):
            sig[f'{p}_exit_reason'] = {'time': 'TIME', 'panic': 'PANIC', 'manual': 'MANUAL'}[cr]
        return ''


# ---- /panic ----

_panic_tl = threading.local()


@contextlib.contextmanager
def deferred_reconcile():
    """A1 review (confirmed by test): bot._run_panic holds trades.LOCK (a plain, non-reentrant Lock) while panic runs, and the post-close reconcile reaches _finalize_close, which takes the same
    lock = the bot hangs. Inside this context panic/panic_extended skip their own reconcile; the CALLER runs reconcile_after_panic() once the lock is released."""
    _panic_tl.defer = True
    try:
        yield
    finally:
        _panic_tl.defer = False


def _post_panic_reconcile(st, ctx):
    if getattr(_panic_tl, 'defer', False):
        return
    try:
        reconcile(st, ctx)
    except Exception as e:  # noqa: BLE001
        log.warning('post-panic reconcile failed: %s', e)


def reconcile_after_panic(st, live):
    """The deferred post-panic reconcile, for the engine the panic ran on. Call WITHOUT trades.LOCK. Never raises."""
    try:
        reconcile(st, _LIVE_CTX if live else _TESTNET_CTX)
    except Exception as e:  # noqa: BLE001
        log.warning('post-panic reconcile failed: %s', e)

def panic(st, ctx=_TESTNET_CTX):
    """Closes every bot-opened position (reduceOnly MARKET) and cancels every bot order. Only
    ever touches signals this module itself opened - never a manual position (see
    _cancel_all_bot_orders' ctx.scope_cancels_to_signal for how live enforces this)."""
    be = ctx.be
    p = ctx.field_prefix
    closed_syms = PanicResult()                                   # QA Q2: a list of what REALLY closed (old callers) + .failed
    for sig in _tracked_open(st, ctx):
        fsym = sig.get('futures') or sig['symbol']
        # T0.5: CLOSE -> VERIFY FLAT -> CANCEL; a failed close keeps the SL/TPs and alerts
        ok = _close_flat_then_cancel(sig, fsym, f"{sig['id']}-PANIC", ctx)
        if ok:
            sig[f'{p}_close_reason'] = 'panic'                    # QA Q2: only on success - a position still open is not labelled as panic-closed
            closed_syms.append(fsym)
        else:
            closed_syms.failed.append(fsym)
    _post_panic_reconcile(st, ctx)
    return closed_syms


# ---- /exec_debug: read-only diagnostic (never places/cancels anything) ----

def debug_orders_text(symbol, st, ctx=_TESTNET_CTX):
    """READ-ONLY diagnostic for the /exec_debug command - built after a real incident where a
    redeploy's own 'missing order' detection was about to duplicate an SL/TPs an OLDER
    deployment had already placed. Calls ONLY position_risk/open_orders/open_algo_orders/
    query_order/query_algo_order (pure GETs) - never new_order/new_algo_order/cancel_order/
    cancel_all_*; grep-provable, and a dedicated test asserts it raises if any of those write
    calls are even attempted.
    Shows the real exchange position/orders for `symbol`, what every signal this engine tracks
    on it expects, and flags (a) any real order that doesn't match ANY tracked signal's own id
    prefix ('unrecognized' - a manual order, or a genuine orphan) and (b) any real order group
    matching the SAME signal+leg prefix more than once ('duplicate' - exactly the class of bug
    this command exists to catch before it becomes a second real position on the exchange).
    A leg not currently resting is reported as FILLED (with its fill time/price, from either
    rebalance_tp_legs' own prior recording or a fresh query made right here) rather than
    'missing' whenever its terminal status actually says so - a FILLED order is just as absent
    from the open-orders listing as a genuinely missing one, so "not in the listing" alone was
    never enough to tell them apart (see rebalance_tp_legs' own docstring for the real incident
    this caused). Also cross-checks the real remaining position size against which legs are
    accounted for (filled or still open), flagging any mismatch."""
    p = ctx.field_prefix
    fsym = symbol.upper()
    if not ctx.be.enabled():
        return f'{ctx.telegram_prefix}\nمحرك التنفيذ متوقف - مفيش حاجة نجيبها لـ {fsym}.'
    try:
        positions = ctx.be.position_risk(fsym)
    except Exception as e:
        return f'{ctx.telegram_prefix} ⚠️ position_risk failed for {fsym}: {e}'
    try:
        orders = ctx.be.open_orders(fsym) or []
        orders_err = None
    except Exception as e:
        orders, orders_err = [], str(e)
    try:
        algos = ctx.be.open_algo_orders(fsym) or []
        algos_err = None
    except Exception as e:
        algos, algos_err = [], str(e)

    tracked = [s for s in st['open'] + st['closed']
              if (s.get('futures') or s['symbol']) == fsym and s.get(f'{p}_status') in ('entering', 'open')]

    lines = [f'{ctx.telegram_prefix} 🔎 <b>/exec_debug {fsym}</b>']
    pos = positions[0] if positions else None
    if pos and pos.get('position_amt'):
        lines.append(f"Position: {pos['position_amt']:+.6g} @ {pos.get('entry_price', 0):.6g}")
    else:
        lines.append('Position: flat (no open position)')
    if orders_err:
        lines.append(f'(open_orders failed: {orders_err})')
    if algos_err:
        lines.append(f'(open_algo_orders failed: {algos_err})')

    lines.append(f'Tracked signals ({p}_status entering/open): {len(tracked)}')
    for sig in tracked:
        expected = {'SL': sig.get(f'{p}_sl_client_algo_id') or f"{sig['id']}-SL"}
        # Only the legs THIS signal's own chosen exit_plan actually wants - a plain, unselected
        # signal defaults to CURRENT (tp2+tp3 only), so flagging tp1 as "missing" for it would be
        # noise, not a real problem (see trades.EXIT_PLAN_LEGS).
        plan_legs = trades.EXIT_PLAN_LEGS[trades.exit_plan(sig)]
        wanted_ns = {n for n, _ in plan_legs}
        fraction_of = dict(plan_legs)
        for n in sorted(wanted_ns):
            label = f'TP{n}'
            expected[label] = sig.get(f'{p}_{label.lower()}_client_id') or f"{sig['id']}-{label}"
        intended_qty = sig.get(f'{p}_qty') or 0.0
        real_remaining = abs(pos['position_amt']) if pos else 0.0
        accounted_fraction = 0.0
        lines.append(f"  • {sig['id']} status={sig.get(f'{p}_status')} qty={intended_qty:.6g} "
                     f"plan={trades.exit_plan(sig)}")
        for label, cid in expected.items():
            if label == 'SL':
                found = any((a.get('clientAlgoId') or '').startswith(f"{sig['id']}-SL") for a in algos)
                if found:
                    lines.append(f"      {label}: expected~{cid} -> FOUND")
                    continue
                lines.append(f"      {label}: expected~{cid} -> missing")
                continue
            found = any((o.get('clientOrderId') or '').startswith(f"{sig['id']}-{label}") for o in orders)
            if found:
                # Still resting, NOT yet filled - its share hasn't left the position yet, so it
                # must NOT be subtracted from the expected-remaining calculation below.
                lines.append(f"      {label}: expected~{cid} -> FOUND")
                continue
            n = int(label[2:])
            filled_at = sig.get(f'{p}_{label.lower()}_filled_at')
            filled_price = sig.get(f'{p}_{label.lower()}_filled_price')
            # Read-only probe: the recorded filled_at is when a RECONCILE PASS noticed the fill, not when it
            # happened (T0.4e: a stalled cycle made a fill from 11:36 read 'just now'); updateTime is the exchange's.
            try:
                probed = ctx.be.query_order(fsym, cid)
            except Exception:
                probed = None
            is_filled = probed is not None and probed.get('status') == 'FILLED'
            unrecorded = filled_at is None and is_filled
            if unrecorded:
                filled_at, filled_price = 'not yet recorded by a reconcile pass', probed.get('avgPrice')
            if filled_at is not None:
                accounted_fraction += fraction_of[n]
                fill_txt = ''
                try:
                    if is_filled and probed.get('updateTime'):
                        fill_txt = ' | exchange fill time ' + datetime.fromtimestamp(
                            int(probed['updateTime']) / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
                except (TypeError, ValueError, OverflowError, OSError):
                    pass
                lines.append(f"      {label}: expected~{cid} -> FILLED " + (f'({filled_at})' if unrecorded else f'at {filled_at}')
                             + (f' @ {filled_price}' if filled_price else '') + fill_txt)
            else:
                lines.append(f"      {label}: expected~{cid} -> missing")
        if intended_qty > 0:
            expected_remaining = intended_qty * (1 - accounted_fraction)
            if abs(real_remaining - expected_remaining) > intended_qty * 0.01:
                lines.append(f"      ⚠️ position size mismatch: real remaining {real_remaining:.6g}, "
                             f"expected ~{expected_remaining:.6g} from accounted legs")
            else:
                lines.append(f"      ✅ position size matches accounted legs (remaining {real_remaining:.6g})")

    sig_ids = [s['id'] for s in tracked]

    def _owner(order_id):
        return next((sid for sid in sig_ids if order_id.startswith(sid + '-')), None)

    unrecognized = []
    by_owner_label = {}
    for a in algos:
        oid = a.get('clientAlgoId') or ''
        owner = _owner(oid)
        if owner is None:
            unrecognized.append(('algo', oid, a.get('algoStatus')))
        else:
            by_owner_label.setdefault((owner, 'SL'), []).append(oid)
    for o in orders:
        oid = o.get('clientOrderId') or ''
        owner = _owner(oid)
        if owner is None:
            unrecognized.append(('order', oid, o.get('status')))
        else:
            label = next((lbl for lbl in ('TP1', 'TP2', 'TP3') if f'-{lbl}' in oid), '?')
            by_owner_label.setdefault((owner, label), []).append(oid)

    duplicates = [(k, v) for k, v in by_owner_label.items() if len(v) > 1]
    if unrecognized:
        lines.append(f'⚠️ Unrecognized orders ({len(unrecognized)}) - no tracked signal owns this id:')
        for kind, oid, status in unrecognized[:10]:
            lines.append(f'  - {kind} {oid} ({status})')
    if duplicates:
        lines.append(f'🚨 DUPLICATES ({len(duplicates)}) - more than one real order for the same leg:')
        for (owner, label), ids in duplicates:
            lines.append(f'  - {owner} {label}: {ids}')
    if not unrecognized and not duplicates:
        lines.append('✅ no unrecognized orders, no duplicates')
    return '\n'.join(lines)


# ---- /orders, /stats text ----

def orders_text(st, ctx=_TESTNET_CTX):
    p = ctx.field_prefix
    if not ctx.be.enabled():
        return f'{ctx.telegram_prefix}\nمحرك التنفيذ متوقف.'
    tracked = _tracked_open(st, ctx)
    if not tracked:
        return f'{ctx.telegram_prefix}\nمفيش صفقات مفتوحة دلوقتي.'
    lines = [f'{ctx.telegram_prefix} <b>- صفقات مفتوحة</b> ({len(tracked)})']
    for sig in tracked:
        fsym = sig.get('futures') or sig['symbol']
        lines.append(f"• {fsym} {sig['side']} | دخول {sig.get(f'{p}_entry_price', 0):.6g} | "
                     f"كمية {sig.get(f'{p}_qty', 0):.6g} | رافعة {sig.get(f'{p}_leverage', 0)}x")
    return '\n'.join(lines)


def stats_text(st, days=None, ctx=_TESTNET_CTX):
    """A separate stats block from real fills/income ({p}_* fields) only - never mixed with
    trades.py's layer A/B stats or account_sync's phase-1 (live-read-only) real_* fields."""
    p = ctx.field_prefix
    closed = [c for c in st['closed'] + st['open']
             if c.get(f'{p}_status') == 'closed' and c.get(f'{p}_realized_R') is not None]
    if days:
        cut = trades.utcnow() - timedelta(days=days)
        closed = [c for c in closed if datetime.fromisoformat(c[f'{p}_closed_at']) >= cut]
    label = f'(آخر {days} يوم)' if days else '(من الأول)'
    section_label = ctx.stats_label or ctx.telegram_prefix
    if not closed:
        return f'{section_label} <b>{label}</b>\nلسه مفيش صفقات اتقفلت.'
    R = [c[f'{p}_realized_R'] for c in closed]
    usd = sum(c[f'{p}_realized_pnl_usdt'] for c in closed if c.get(f'{p}_realized_pnl_usdt') is not None)
    wins = sum(r > 0 for r in R)
    text = (f"{section_label} <b>{label}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ حقيقي)")
    by_plan = []
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        group = [c for c in closed if trades.exit_plan(c) == plan]
        if not group:
            continue
        gR = [c[f'{p}_realized_R'] for c in group]
        gWins = sum(r > 0 for r in gR)
        by_plan.append(f"{trades.EXIT_PLAN_LABELS[plan]}: {len(gR)} صفقة | كسبانة {gWins} "
                       f"({gWins / len(gR) * 100:.0f}%) | متوسط {sum(gR) / len(gR):+.3f}R")
    if len(by_plan) > 1:
        text += '\n' + '\n'.join(by_plan)
    return text


# ---- real-time user-data stream ----

_STREAM_PENDING = {}                 # QA Q1: field_prefix -> a trailing reconcile timer (SL_ALGO_STREAM only)
_ALGO_CANCELLED = {'CANCELED', 'CANCELLED', 'EXPIRED'}
_ALGO_SWEEP_LAST = {}
SWEEP_MAX_READS = 10


def _on_algo_update(st, d, ctx):
    """QA Q1: ALGO_UPDATE {'o': {'caid': our clientAlgoId, 's': symbol, 'X': status}}. CANCELED / EXPIRED on the stop-loss of a tracked open position marks it missing (our own exit cancels the SL only after the position is verified flat, so a
    false alarm at that moment finds a flat position and finalizes), so the 10 s SL watchdog verifies it on the exchange and restores it. Only a flag is set - nothing is
    placed or cancelled here. A false alarm (our own cancel/replace) costs one verified reconcile, never a wrong order."""
    o = d.get('o') or {}
    status = str(o.get('X') or '').upper()
    caid = o.get('caid')
    if status not in _ALGO_CANCELLED or not caid:
        return False
    p = ctx.field_prefix
    hit = False
    got = trades.LOCK.acquire(timeout=1.0)                      # the stream thread must keep answering pings: a long-held lock must not stall it. A bool assignment is safe without the lock
    try:
        for sig in _tracked_open(st, ctx):
            if sig.get(f'{p}_sl_client_algo_id') == caid or str(caid).startswith(f"{sig['id']}-SL"):
                sig[f'{p}_sl_missing'] = True
                hit = True
    finally:
        if got:
            trades.LOCK.release()
    if hit:
        log.warning('%s: ALGO_UPDATE %s on a stop-loss order - marked missing, the watchdog verifies it', ctx.field_prefix, status)
        health.record('watchdog', ctx=p, action='algo_update_sl_gone', symbol=str(o.get('s') or ''))
    return hit


def _delayed_reconcile(st, ctx, wait):
    """QA Q1: a stream event inside the debounce window is not dropped: ONE reconcile runs when the window ends."""
    if ctx.field_prefix in _STREAM_PENDING:
        return

    def run():
        _STREAM_PENDING.pop(ctx.field_prefix, None)
        ctx.last_stream_reconcile['t'] = time.time()
        try:
            reconcile(st, ctx)
        except Exception as e:  # noqa: BLE001
            log.warning('delayed stream reconcile failed: %s', e)
    t = threading.Timer(max(0.5, wait), run)
    t.daemon = True
    _STREAM_PENDING[ctx.field_prefix] = t
    t.start()


def handle_user_stream_event(st, msg, ctx=_TESTNET_CTX):
    """One raw user-data-stream websocket text message. Never raises - triggers a debounced
    out-of-cycle reconcile() (the authoritative hourly reconcile() always catches up regardless).
    SL_ALGO_STREAM (QA Q1b): also ALGO_UPDATE, and an event inside the debounce window is delayed, not dropped."""
    try:
        d = json.loads(msg)
    except Exception:
        return
    watch = bool(getattr(config, 'SL_ALGO_STREAM', False)) and not _ALGO_STREAM_OFF.get(ctx.field_prefix)
    kind = d.get('e')
    if watch and kind == 'ALGO_UPDATE':
        try:
            _on_algo_update(st, d, ctx)
        except Exception as e:  # noqa: BLE001
            log.warning('ALGO_UPDATE handling failed (%s)', e.__class__.__name__)
        return
    if kind not in ('ACCOUNT_UPDATE', 'ORDER_TRADE_UPDATE'):
        return
    now = time.time()
    since = now - ctx.last_stream_reconcile['t']
    if since < config.EXECUTION_RECONCILE_INTERVAL_SECONDS:
        if watch:
            _delayed_reconcile(st, ctx, config.EXECUTION_RECONCILE_INTERVAL_SECONDS - since)
        return
    ctx.last_stream_reconcile['t'] = now
    try:
        reconcile(st, ctx)
    except Exception as e:
        log.warning('stream-triggered reconcile failed: %s', e)


_ALGO_STREAM_OFF = {}                # QA Q1b: field_prefix -> True once the ALGO_UPDATE subscription failed twice in a row (old subscription until restart)
_ALGO_STREAM_FAILS = {}
ALGO_STREAM_OK_SECONDS = 10.0        # a connection with the ALGO_UPDATE filter that lived this long counts as accepted
ALGO_STREAM_MAX_FAILS = 2


def _algo_stream_outcome(ctx, ok):
    """QA Q1b: a rejected ALGO_UPDATE filter must never take the user stream (fills) down. Two connections in a row that never opened, or closed within
    ALGO_STREAM_OK_SECONDS, switch THIS engine's stream back to the old subscription (until the next restart) with ONE alert. Never raises."""
    try:
        p = ctx.field_prefix
        if ok:
            _ALGO_STREAM_FAILS[p] = 0
            return
        _ALGO_STREAM_FAILS[p] = _ALGO_STREAM_FAILS.get(p, 0) + 1
        if _ALGO_STREAM_FAILS[p] >= ALGO_STREAM_MAX_FAILS and not _ALGO_STREAM_OFF.get(p):
            _ALGO_STREAM_OFF[p] = True
            log.warning('%s user stream: the ALGO_UPDATE subscription failed %d times - back to the old subscription', p, _ALGO_STREAM_FAILS[p])
            try:
                health.record('watchdog', ctx=p, action='algo_stream_fallback')
            except Exception:  # noqa: BLE001
                pass
            try:
                threading.Thread(target=telegram.send, args=(f'⚠️ اشتراك ALGO_UPDATE في الـ user stream فشل مرتين ({p}): رجعت للاشتراك القديم (الفلّات شغّالة زي ما كانت). فحص الـ SL كل دقيقة لسه شغال لو SL_ALGO_SWEEP مفعّل. مطلوب: تشوف اللوج وتقرر.',), daemon=True).start()          # never on the stream thread: a slow Telegram must not delay the reconnect
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass


def _user_stream_loop(st, ctx=_TESTNET_CTX):
    while True:
        try:
            key = ctx.be.listen_key_start()
        except Exception as e:
            log.warning('could not start %s user data stream listenKey: %s', ctx.field_prefix, e)
            time.sleep(RECONNECT_DELAY_SECONDS * 6)
            continue
        stop = threading.Event()

        def keepalive_loop():
            while not stop.wait(config.USER_STREAM_KEEPALIVE_MINUTES * 60):
                try:
                    ctx.be.listen_key_keepalive()
                except Exception as e:
                    log.warning('%s listenKey keepalive failed: %s', ctx.field_prefix, e)
        threading.Thread(target=keepalive_loop, daemon=True).start()
        algo = bool(getattr(config, 'SL_ALGO_STREAM', False)) and not _ALGO_STREAM_OFF.get(ctx.field_prefix)
        opened = []
        t0 = time.monotonic()
        try:
            import websocket
            url = (f'{ctx.ws_base}/private/ws?listenKey={key}'
                  f'&events=ORDER_TRADE_UPDATE/ACCOUNT_UPDATE' + ('/ALGO_UPDATE' if algo else ''))
            ws = websocket.WebSocketApp(
                url,
                on_message=lambda ws, msg: handle_user_stream_event(st, msg, ctx),
                on_error=lambda ws, err: log.warning('%s user data stream error: %s', ctx.field_prefix, _redact_stream(err)),
                on_open=lambda ws: (opened.append(1), log.info('%s user data stream connected', ctx.field_prefix)))
            ws.run_forever(ping_interval=180, ping_timeout=10)
        except Exception as e:
            log.warning('%s user data stream loop failed: %s', ctx.field_prefix, _redact_stream(e))
        finally:
            stop.set()
        if algo:
            _algo_stream_outcome(ctx, bool(opened) and time.monotonic() - t0 >= ALGO_STREAM_OK_SECONDS)
        time.sleep(RECONNECT_DELAY_SECONDS)


def _redact_stream(err):
    """A websocket error text can embed the stream URL (`...?listenKey=<token>`): the token never reaches the log."""
    return re.sub(r'listenKey=[^&\s]+', 'listenKey=***', str(err))


def start_user_stream(st, ctx=_TESTNET_CTX):
    if not ctx.be.enabled():
        return
    try:
        threading.Thread(target=_user_stream_loop, args=(st, ctx), daemon=True).start()
    except Exception as e:
        log.warning('could not start %s user data stream thread: %s', ctx.field_prefix, e)


def _sl_existence_sweep(st, ctx):
    """QA Q1: every SL_ALGO_SWEEP_SECONDS one open_algo_orders read per open position (weight 1 each): none of our -SL orders there -> sl_missing, restored by the loop right below on this
    same tick. A failed read changes nothing (fail safe: the hourly reconcile still checks)."""
    p = ctx.field_prefix
    now = time.monotonic()
    if now - _ALGO_SWEEP_LAST.get(p, -1e9) < config.SL_ALGO_SWEEP_SECONDS:
        return
    _ALGO_SWEEP_LAST[p] = now
    for sig in _tracked_open(st, ctx)[:SWEEP_MAX_READS]:                # bounded: at most this many reads per sweep
        if sig.get(f'{p}_sl_missing') or is_entry_in_flight(sig, ctx):
            continue
        fsym = sig.get('futures') or sig['symbol']
        try:
            algos = ctx.be.open_algo_orders(fsym)
        except Exception as e:  # noqa: BLE001
            log.warning('SL existence sweep: read failed for %s (%s)', fsym, e.__class__.__name__)
            continue
        sl_id = sig.get(f'{p}_sl_client_algo_id')
        has = any((a.get('clientAlgoId') == sl_id) or str(a.get('clientAlgoId') or '').startswith(f"{sig['id']}-SL") for a in (algos or []))
        if not has:
            # INFO, not ERROR: this also happens at a normal exit (the stop just filled / the 48 h close). A really missing stop is logged as ERROR by the restore path.
            log.info('%s: SL existence sweep: no stop-loss listed - verifying the position on the exchange (normal right after an exit)', fsym)
            with trades.LOCK:
                sig[f'{p}_sl_missing'] = True


def sl_watchdog_tick(st, ctx=_TESTNET_CTX):
    """One pass of the dedicated SL watchdog: re-reconciles ONLY signals whose SL is currently
    believed missing - a no-op (zero extra API calls) for every healthy position. This is the
    testable unit; the real-time cadence lives in _sl_watchdog_loop below. Runs independently of
    both the hourly cycle and the user-data stream (see start_sl_watchdog), so a missing SL gets
    retried every SL_WATCHDOG_INTERVAL_SECONDS even if the stream is down or disconnected -
    _ensure_protective_orders_present's own MAX_SL_RESTORE_ATTEMPTS/SL_PROTECTION_DEADLINE_
    SECONDS caps are what actually force a close; this just gives them a chance to fire much
    sooner than waiting for the next hourly cycle would."""
    p = ctx.field_prefix
    # T0.13: an entry whose order could not be confirmed may hold a REAL, unprotected position - adopt + protect it (or
    # settle it) on this 10 s tick, not at the next hourly reconcile. Zero extra calls when nothing is unconfirmed.
    for sig in list(st['open'] + st['closed']):
        if sig.get(f'{p}_status') == 'entering' and sig.get(f'{p}_entry_unconfirmed_at'):
            try:
                _recover_entering_one(st, sig, ctx)
            except Exception as e:
                log.warning('SL watchdog: unconfirmed-entry recovery failed for %s: %s', sig.get('symbol'), e)
    for sig in _tracked_open(st, ctx):
        if not sig.get(f'{p}_sl_missing'):
            continue
        fsym = sig.get('futures') or sig['symbol']
        if is_entry_in_flight(sig, ctx):       # T0.4c: capped at ENTRY_INFLIGHT_MAX_SECONDS, then the watchdog acts
            continue
        try:
            _reconcile_one(sig, fsym, ctx, force=True)
        except Exception as e:
            log.warning('SL watchdog reconcile failed for %s: %s', fsym, e)
        health.record('watchdog', ctx=p, action='sl_retry', symbol=fsym)  # after the retry: I/O never delays it
    if getattr(config, 'SL_ALGO_SWEEP', False):
        _sl_existence_sweep(st, ctx)                # QA Q1: AFTER the restore loop (a missing SL is never delayed by it); a vanished SL it finds is restored on the next 10 s tick


_last_flat_check = {}


def flat_check_tick(st, ctx=_LIVE_CTX, force=False):
    """T0.7: about every FLAT_CHECK_INTERVAL_SECONDS (config.FLAT_CHECK = off | testnet | live | both, default off) ONE all-positions read; a tracked-open signal whose symbol is
    not in it gets an exact per-symbol re-read UNDER the T0.5 reconcile claim, and only if that is flat too is `_finalize_close` called (the same function a reconcile pass uses:
    status flip under the lock, announce-once marker, cancel stragglers with known_flat). The claim is a leaf lock held by RECONCILE passes (a pass that holds it makes this check skip that
    signal); a bot-event exit (close -> verify flat -> cancel) does NOT take the claim - what keeps that race safe is that this check cancels only after TWO independent flat reads (the exit's own
    close has then really filled) and that every cancel and the announcement are idempotent. No network call happens inside a lock. Skipped while any tracked signal of the engine is missing its SL
    (the SL watchdog has priority). Runs on its OWN daemon thread (`_flat_check_loop`), never on the SL watchdog's. Zero calls when nothing is tracked. Returns the number it finalized. Never raises."""
    try:
        engine = 'testnet' if ctx.field_prefix == 'exec' else 'live'
        if config.FLAT_CHECK not in ('both', engine) or not ctx.be.enabled():
            return 0
        now = time.monotonic()
        if not force and now - _last_flat_check.get(ctx.field_prefix, -1e9) < config.FLAT_CHECK_INTERVAL_SECONDS:
            return 0
        _last_flat_check[ctx.field_prefix] = now
        p = ctx.field_prefix
        tracked = _tracked_open(st, ctx)
        if any(s.get(f'{p}_sl_missing') for s in tracked):
            return 0                                             # an SL is being restored: nothing else competes with it for the exchange / rate budget
        sigs = [s for s in tracked if not is_entry_in_flight(s, ctx)]
        if not sigs:
            return 0
        try:
            rows = ctx.be.position_risk()
        except Exception as e:
            log.warning('flat check: position_risk failed (%s) - nothing finalized', e.__class__.__name__)
            return 0
        live_syms = {r['symbol'] for r in rows if abs(r.get('position_amt') or 0.0) > 0}
        done = 0
        for sig in sigs:
            fsym = sig.get('futures') or sig['symbol']
            if fsym in live_syms:
                continue
            token = _claim_reconcile(sig, ctx)
            if token is None:
                continue                                         # another pass owns this signal right now
            try:
                if sig.get(f'{p}_status') != 'open':
                    continue
                again = ctx.be.position_risk(fsym)
                if again and abs(again[0]['position_amt']) > 0:
                    continue                                     # the all-positions read was stale: the position exists
                sig[f'{p}_seen_amt'] = 0.0
                _finalize_close(sig, fsym, ctx)
                done += 1
            except Exception as e:
                log.warning('flat check failed for %s (%s)', fsym, e.__class__.__name__)
            finally:
                _release_reconcile(sig, ctx, token)
        return done
    except Exception as e:  # noqa: BLE001
        log.warning('flat check crashed (%s)', e.__class__.__name__)
        return 0


def _flat_check_loop(st, ctx):
    while True:
        try:
            flat_check_tick(st, ctx)
        except Exception as e:  # noqa: BLE001
            log.warning('%s flat check tick failed: %s', ctx.field_prefix, e)
        time.sleep(config.SL_WATCHDOG_INTERVAL_SECONDS)


def _sl_watchdog_loop(st, ctx=_TESTNET_CTX):
    while True:
        try:
            sl_watchdog_tick(st, ctx)
        except Exception as e:
            log.warning('%s SL watchdog tick failed: %s', ctx.field_prefix, e)
        if ctx is _LIVE_CTX:
            watchdog.beat('live')                                     # A3: the external verifier sees this loop is alive (one dict write, never raises)
        time.sleep(config.SL_WATCHDOG_INTERVAL_SECONDS)


def start_sl_watchdog(st, ctx=_TESTNET_CTX):
    if not ctx.be.enabled():
        return
    try:
        threading.Thread(target=_sl_watchdog_loop, args=(st, ctx), daemon=True).start()
    except Exception as e:
        log.warning('could not start %s SL watchdog thread: %s', ctx.field_prefix, e)
    try:                                                              # T0.7: its own thread, so a slow finalize can never delay an SL retry; a no-op unless config.FLAT_CHECK names the engine
        threading.Thread(target=_flat_check_loop, args=(st, ctx), daemon=True, name=f'flat-check-{ctx.field_prefix}').start()
    except Exception as e:
        log.warning('could not start %s flat check thread: %s', ctx.field_prefix, e)


# ---- live_* wrappers - same functions, ctx=_LIVE_CTX, nothing else differs ----

def live_enabled():
    return enabled(_LIVE_CTX)


def live_startup_recovery(st):
    """Follow-up (a) of 2026-11-11, behind config.LIVE_STARTUP_ORPHAN_RECOVERY (default OFF): at startup, BEFORE the live SL watchdog and the first hourly cycle, run the SAME recovery the testnet
    engine already runs at startup (recover_orphaned_entries: adopt + protect a filled entry or settle an unfilled one, the T0.13 rules, no new logic) for every live signal a crash left
    'entering'. Without it such a position waits for the hourly reconcile. Never raises; one signal's failure never stops the others. Returns {'entering': n} or None when off."""
    try:
        if not config.LIVE_STARTUP_ORPHAN_RECOVERY or not live_enabled():
            return None
        startup_check(_LIVE_CTX)                                   # the one-way (not Hedge) check the testnet path runs first; it never raises and refuses to trade when it cannot verify
        pending = [s for s in list(st['open']) + list(st['closed']) if s.get('live_status') == 'entering']
        t0 = time.monotonic()
        for sig in pending:
            fsym = sig.get('futures') or sig['symbol']
            # GIVE UP ONLY ON POSITIVE EVIDENCE: a crash can leave an entry whose order is still being processed (no marker yet). Mark it unconfirmed first - the T0.13 rules then adopt +
            # protect a position that exists, and never error-close a flat one before the grace period; the 10 s SL watchdog keeps handling every marked signal.
            if not sig.get('live_entry_unconfirmed_at'):
                try:
                    _mark_entry_unconfirmed(sig, fsym, _LIVE_CTX)
                except Exception as e:  # noqa: BLE001
                    log.warning('live startup recovery: could not mark %s unconfirmed (%s)', fsym, e.__class__.__name__)
            if time.monotonic() - t0 > config.LIVE_STARTUP_RECOVERY_BUDGET_S:
                log.warning('live startup recovery: time budget used - %s is left to the SL watchdog', fsym)
                continue
            try:
                _recover_entering_one(st, sig, _LIVE_CTX)
            except Exception as e:  # noqa: BLE001
                log.warning('live startup recovery failed for %s (%s)', sig.get('symbol'), e.__class__.__name__)
        log.info('live startup recovery: %d entering signal(s) handled: %s', len(pending), [(s.get('id'), s.get('live_status')) for s in pending])
        return {'entering': len(pending)}
    except Exception as e:  # noqa: BLE001
        log.warning('live startup recovery crashed (%s)', e.__class__.__name__)
        return None


def live_startup_check():
    return startup_check(_LIVE_CTX)


def live_on_signal_sent(st, sig, save_fn=None):
    return on_signal_sent(st, sig, save_fn, _LIVE_CTX)


def live_on_bot_event(st, sig, ev):
    return on_bot_event(st, sig, ev, _LIVE_CTX)


def live_reconcile(st):
    return reconcile(st, _LIVE_CTX)


def live_rebalance_tp_legs(sig, fsym):
    return rebalance_tp_legs(sig, fsym, _LIVE_CTX)


def live_recover_orphaned_entries(st):
    return recover_orphaned_entries(st, _LIVE_CTX)


def live_panic(st):
    if config.PANIC_EXTENDED:
        return panic_extended(st, _LIVE_CTX)
    return panic(st, _LIVE_CTX)


class PanicResult(list):
    """The symbols closed (a plain list for every old caller) + what an extended stop-all found but did NOT close: .failed (close not confirmed - SL/TPs left in place),
    .no_sl (a bot-prefixed position that had no open stop order - reported loudly), .untouched (a position with no bot client id: never touched)."""
    def __init__(self, it=()):
        super().__init__(it)
        self.failed, self.no_sl, self.untouched = [], [], []


# bot client ids are '<SYMBOL>-<10 digit hour stamp>' + optional '-<suffix>' (trades signal ids); anything else on an exchange order is not the bot's
_BOT_ID_RE = re.compile(r'^([A-Z0-9]+-\d{10})(?:-|$)')


def _bot_prefix_of(client_id):
    m = _BOT_ID_RE.match(client_id or '')
    return m.group(1) if m else None


def panic_extended(st, ctx=_LIVE_CTX):
    """A1/F3 (config.PANIC_EXTENDED), the stop-all behind /stop_all. The caller has ALREADY set the mode to MANUAL. Handles (1) every tracked 'open' signal exactly like panic(), (2) every
    'entering' signal: the T0.13 recovery adopts + protects a real position (or settles a flat one) and the adopted position is then closed, (3) positions nobody tracks: closed ONLY when
    an open order/algo order on that symbol carries the bot's own client-id pattern; a position without one is NEVER touched (listed in .untouched). Every close is the one sanctioned
    exit (reduceOnly MARKET -> verify flat -> cancel only the bot's own ids). A close that is not confirmed goes to .failed and is NOT reported as closed (its SL/TPs stay). Never raises past
    the per-position handlers; a failed read of the account positions is itself reported through .failed."""
    p = ctx.field_prefix
    res = PanicResult()
    handled = set()
    for sig in _tracked_open(st, ctx):
        fsym = sig.get('futures') or sig['symbol']
        handled.add(fsym)
        ok = _close_flat_then_cancel(sig, fsym, f"{sig['id']}-PANIC", ctx)
        if ok:
            sig[f'{p}_close_reason'] = 'panic'                    # QA Q2: only on success
        (res if ok else res.failed).append(fsym)
    for sig in [s for s in st['open'] + st['closed'] if s.get(f'{p}_status') == 'entering']:
        fsym = sig.get('futures') or sig['symbol']
        try:
            _recover_entering_one(st, sig, ctx)
        except Exception as e:  # noqa: BLE001
            log.warning('stop-all: recovery of %s failed (%s)', fsym, e.__class__.__name__)
        handled.add(fsym)
        if sig.get(f'{p}_status') == 'open':
            ok = _close_flat_then_cancel(sig, fsym, f"{sig['id']}-PANIC", ctx)
            if ok:
                sig[f'{p}_close_reason'] = 'panic'                # QA Q2: only on success
            (res if ok else res.failed).append(fsym)
        elif sig.get(f'{p}_status') == 'entering':
            res.failed.append(f'{fsym} (دخول لسه جاري - هنفحصه تاني)')
    try:
        rows = [r for r in ctx.be.position_risk() if abs(r.get('position_amt') or 0.0) > 0]
    except Exception as e:  # noqa: BLE001
        log.error('stop-all: could not read the account positions (%s)', e.__class__.__name__)
        res.failed.append('قراءة المراكز فشلت - راجع Binance يدوي')
        rows = []
    known_status = {s.get('id'): s.get(f'{p}_status') for s in st['open'] + st['closed']}
    for r in rows:
        fsym = r['symbol']
        if fsym in handled:
            continue
        try:
            algos = ctx.be.open_algo_orders(fsym) or []
            orders = ctx.be.open_orders(fsym) or []
        except Exception as e:  # noqa: BLE001
            log.error('stop-all: could not list the orders of %s (%s)', fsym, e.__class__.__name__)
            res.untouched.append(f'{fsym} (مقدرناش نقرا أوامره)')
            continue
        ids = [(a.get('clientAlgoId'), a) for a in algos] + [(o.get('clientOrderId'), o) for o in orders]
        found = sorted({_bot_prefix_of(i) for i, _ in ids if _bot_prefix_of(i)})
        # PROOF that an untracked position is the bot's (reviewer finding 4): the id belongs to a signal the state knows and does not show CLOSED, OR (state lost / signal pruned) a bot-prefixed
        # STOP order stands on it. A bare bot-prefixed TP of a signal the state does not know, or any id of a CLOSED signal, is a stale leftover: the position may be a manual one opened later.
        stop_prefixes = {_bot_prefix_of(a.get('clientAlgoId')) for a in algos if (a.get('orderType') or a.get('type')) in ('STOP_MARKET', 'STOP')}
        prefixes = [x for x in found if known_status.get(x) != 'closed' and (x in known_status or x in stop_prefixes)]
        if found and not prefixes:
            if all(known_status.get(x) != 'closed' for x in found) and not any(x in stop_prefixes for x in found):
                res.no_sl.append(f'{fsym} (متقفلش - مفيش SL ومفيش دليل كفاية إنه بتاع البوت، راجعه يدوي)')
            res.untouched.append(f'{fsym} (فيه أوامر بوت قديمة/غير مثبتة - راجعها يدوي)')
            continue
        if not prefixes:
            has_stop = any((a.get('orderType') or a.get('type')) in ('STOP_MARKET', 'STOP') for a in algos)
            res.untouched.append(f"{fsym} ({'عليه SL' if has_stop else 'من غير SL'}) - مش من أوامر البوت")
            continue
        has_bot_sl = any(x in stop_prefixes for x in prefixes)
        if not has_bot_sl:
            res.no_sl.append(f'{fsym} (اتقفل)')
            log.error('stop-all: %s is a bot-prefixed position with NO open SL - closing it', fsym)
        pseudo = {'id': prefixes[0], 'symbol': fsym, 'futures': fsym}
        ok = _close_flat_then_cancel(pseudo, fsym, f'{prefixes[0]}-PANIC', ctx)
        if ok:
            for extra in prefixes[1:]:
                _cancel_all_bot_orders({'id': extra, 'symbol': fsym, 'futures': fsym}, fsym, ctx, known_flat=True)
            res.append(fsym)
        else:
            res.failed.append(fsym)
    _post_panic_reconcile(st, ctx)
    return res


def panic_report_lines(res):
    """The Telegram lines for what an extended stop-all did NOT simply close (empty for a plain list). Loud on purpose."""
    lines = []
    if getattr(res, 'no_sl', None):
        lines.append(f"🚨🚨 مركز من غير SL على Binance (شكله بتاع البوت): {', '.join(res.no_sl)} - راجعه دلوقتي")
    if getattr(res, 'failed', None):
        lines.append(f"🚨 مقفلش (الـ SL والـ TP لسه شغالين): {', '.join(res.failed)}")
    if getattr(res, 'untouched', None):
        lines.append(f"ℹ️ مراكز مش بتاعة البوت ومتلمستش: {', '.join(res.untouched)}")
    return lines


def live_orders_text(st):
    return orders_text(st, _LIVE_CTX)


def live_stats_text(st, days=None):
    return stats_text(st, days, _LIVE_CTX)


def live_handle_user_stream_event(st, msg):
    return handle_user_stream_event(st, msg, _LIVE_CTX)


def live_start_user_stream(st):
    return start_user_stream(st, _LIVE_CTX)


def live_start_sl_watchdog(st):
    return start_sl_watchdog(st, _LIVE_CTX)


def live_open_count(st):
    """Number of signals this module currently tracks as an OPEN live position - the bot's own
    side of the live MAX_OPEN count (see account_sync.real_open_count for the full bot+manual
    count used to hard-enforce MAX_OPEN_LIVE)."""
    return len(_tracked_open(st, _LIVE_CTX))


# ---- risk limits (7): DAILY_LOSS_LIMIT_R, EQUITY_STOP_PCT, rolling avg R ----

def _live_closed_trades(st):
    return [c for c in st['closed'] + st['open']
            if c.get('live_status') == 'closed' and c.get('live_realized_R') is not None]


PROVISIONAL_DIFF_R = 0.1       # B9: a provisional figure that differs from the final one by more than this is logged


def _provisional_R(c):
    """B9 (pure): the R of a closed live trade whose income has not resolved yet, from its REAL exit fills (<p>_exit_legs = [label, share, R] per leg, written by _record_exit): the share-weighted
    mean. An exit that is entirely SL counts at least -1R (the planned loss; costs only make the real figure worse). No usable fills: -1R only when the exit reason is SL, else None (not
    counted - a guessed number is never used). Used ONLY by the daily loss limit, never by the rolling average or any statistic."""
    sl = c.get('live_exit_reason') == 'SL'
    try:
        legs = c.get('live_exit_legs')
        if isinstance(legs, list) and legs and not c.get('live_exit_incomplete'):
            tot = sum(float(l[1]) for l in legs)
            if tot > 0:
                r = sum(float(l[1]) * float(l[2]) for l in legs) / tot
                return min(r, -1.0) if sl else r
    except Exception:  # noqa: BLE001  (unreadable legs: fall through to the SL rule, never a guess)
        pass
    return -1.0 if sl else None


def _daily_R_of(c):
    """The R one closed live trade adds to the daily limit: the final figure, else (LIVE_DAILY_PROVISIONAL_R) the provisional one capped at 0, else None."""
    if c.get('live_status') != 'closed':
        return None
    if c.get('live_realized_R') is not None:
        return c['live_realized_R']
    if not config.LIVE_DAILY_PROVISIONAL_R:
        return None
    r = _provisional_R(c)
    return None if r is None else min(r, 0.0)      # safety review: a provisional WIN never loosens the limit (the legs are gross of fees); only a provisional loss counts until the final figure arrives


def live_provisional_audit(st, now=None):
    """B9: once per trade, when the final R has replaced a provisional one, logs (and counts in health) a difference larger than PROVISIONAL_DIFF_R. Call under trades.LOCK; only looks at trades
    closed in the last 3 days; never raises; a no-op with the flag off."""
    if not config.LIVE_DAILY_PROVISIONAL_R:
        return 0
    n = 0
    try:
        now = now or trades.utcnow()
        for c in st['closed'] + st['open']:
            if c.get('live_status') != 'closed' or c.get('live_realized_R') is None or c.get('live_prov_checked'):
                continue
            try:
                if (now - datetime.fromisoformat(c['live_closed_at'])).total_seconds() > 3 * 86400:
                    continue
            except Exception:  # noqa: BLE001
                continue
            c['live_prov_checked'] = True
            prov = _provisional_R(c)
            if prov is not None and abs(prov - c['live_realized_R']) > PROVISIONAL_DIFF_R:
                n += 1
                log.warning('%s: provisional R %+.2f differed from the final %+.2f by more than %.1fR', c.get('futures') or c.get('symbol'), prov, c['live_realized_R'], PROVISIONAL_DIFF_R)
                health.record('provisional_r_diff', symbol=c.get('futures') or c.get('symbol'), provisional=round(prov, 3), final=round(c['live_realized_R'], 3))
    except Exception as e:  # noqa: BLE001
        log.warning('provisional R audit failed (%s)', e.__class__.__name__)
    return n


def live_daily_realized_R(st, as_of=None):
    """Sum of live_realized_R for every live trade closed on as_of's UTC calendar date (today,
    by default) - the figure DAILY_LOSS_LIMIT_R is measured against. B9 (LIVE_DAILY_PROVISIONAL_R): trades whose income is pending count their provisional R."""
    as_of = as_of or trades.utcnow()
    today = as_of.date()
    total = 0.0
    if config.LIVE_DAILY_PROVISIONAL_R:
        for c in st['closed'] + st['open']:
            r = _daily_R_of(c)
            if r is None:
                continue
            try:
                if datetime.fromisoformat(c['live_closed_at']).date() == today:
                    total += r
            except Exception:  # noqa: BLE001
                continue
        return total
    for c in _live_closed_trades(st):
        try:
            closed_at = datetime.fromisoformat(c['live_closed_at'])
        except Exception:
            continue
        if closed_at.date() == today:
            total += c['live_realized_R']
    return total


def live_rolling_avg_R(st, window=None):
    """Average live_realized_R over the most recent `window` (default
    config.LIVE_ROLLING_WINDOW_TRADES) CLOSED live trades, oldest-to-newest by close time. None
    if fewer than `window` trades have closed yet - the rolling check simply doesn't apply."""
    window = window or config.LIVE_ROLLING_WINDOW_TRADES
    closed = sorted(_live_closed_trades(st), key=lambda c: c['live_closed_at'])
    if len(closed) < window:
        return None
    recent = closed[-window:]
    return sum(c['live_realized_R'] for c in recent) / len(recent)


def live_daily_trade_count(st, as_of=None):
    """How many live trades closed on as_of's UTC date (the trades behind live_daily_realized_R)."""
    today = (as_of or trades.utcnow()).date()
    n = 0
    for c in (st['closed'] + st['open'] if config.LIVE_DAILY_PROVISIONAL_R else _live_closed_trades(st)):
        if config.LIVE_DAILY_PROVISIONAL_R and _daily_R_of(c) is None:
            continue
        try:
            if datetime.fromisoformat(c['live_closed_at']).date() == today:
                n += 1
        except Exception:
            continue
    return n


def live_daily_loss_blocked(st):
    """(blocked: bool, reason: str|None) - no network call (sums existing sig fields only), so
    this is cheap enough to check before every single new live entry, not just once per cycle.
    The reason says exactly what was summed: the UTC-day total of the trades closed so far (A7: it used to say only the R)."""
    daily_R = live_daily_realized_R(st)
    if daily_R <= -config.DAILY_LOSS_LIMIT_R:
        return True, (f'خسارة اليوم (يوم UTC، {live_daily_trade_count(st)} صفقة اتقفلت لحد دلوقتي) {daily_R:+.2f}R تجاوزت الحد ({config.DAILY_LOSS_LIMIT_R:.1f}R) - '
                      f'هيرجع يسمح بدخول جديد بعد 00:00 UTC')
    return False, None


def _to_ms(dt):
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def live_daily_extra(day_start_utc, day_end_utc):
    """Read-only extras for the AUTO daily report (naive UTC datetimes of the local day): {'wallet': (start of day, end of day) | None, 'upnl': {futures symbol: unrealised $}}.
    The wallet path is derived from the CURRENT wallet and the exchange's own income rows (every row after a moment undoes itself). Never raises; {} when live is off."""
    out = {}
    try:
        if not live_enabled():
            return out
        now = trades.utcnow()
        end_utc = min(day_end_utc, now)
        wallet_now = live_be.balance()['wallet_balance']
        rows = live_be.income_paginated(start_ms=_to_ms(day_start_utc), end_ms=_to_ms(now))
        after_end = _to_ms(end_utc)
        start = wallet_now - sum(float(r['income']) for r in rows)
        end = wallet_now - sum(float(r['income']) for r in rows if int(r['time']) >= after_end)
        out['wallet'] = (start, end)
    except Exception as e:  # noqa: BLE001
        log.warning('daily report: wallet path unavailable (%s)', e.__class__.__name__)
    try:
        out['upnl'] = {p['symbol']: p['unrealized_pnl'] for p in live_be.position_risk()}
    except Exception as e:  # noqa: BLE001
        log.warning('daily report: positions unavailable (%s)', e.__class__.__name__)
    return out


def live_snapshot_equity_baseline(st, source='auto'):
    """Fetches the real USDⓈ-M wallet balance right now and sets it as the equity-stop baseline -
    called on the first switch to CONFIRM/AUTO (source='auto') and by /reset_baseline
    (source='manual_reset'). Raises on a balance-fetch failure (the caller decides whether that
    should block whatever it was part of) rather than silently leaving a stale/missing baseline.
    live_equity_baseline_set_at_ms is the cursor live_adjust_baseline_for_transfers advances from
    - set to NOW so no transfer before this snapshot is ever folded in twice."""
    bal = live_be.balance()
    equity = _stop_equity(bal)          # A8: the SAME measure the stop compares against it (with EQUITY_STOP_ISOLATED off this is wallet + crossUnPnl, exactly as before)
    st['live_equity_baseline'] = equity
    st['live_equity_baseline_set_at_ms'] = _to_ms(trades.utcnow())
    st['live_equity_baseline_source'] = source
    if config.PEAK_DD_ALERT:          # A85: a new baseline restarts the peak (own file, not state.json; never raises)
        try:
            import peakdd
            peakdd.reset(equity)
        except Exception as e:  # noqa: BLE001
            log.warning('peak equity hook failed: %s', e.__class__.__name__)
    return equity


def live_adjust_baseline_for_transfers(st):
    """Keeps the auto-snapshotted baseline from being distorted by wallet transfers: a deposit
    into the futures wallet raises the baseline by the same amount it raises current equity (so
    it's never counted as profit), and a withdrawal lowers the baseline by the same amount it
    lowers current equity (so it's never counted as a loss). Only applies to the auto-snapshotted
    baseline - config.LIVE_START_EQUITY (a manual override) is never adjusted; see
    live_equity_baseline. Idempotent: the cursor only ever advances past rows already folded in,
    so a repeated call in the same cycle (or a retry after a transient failure) can't double-count
    a transfer. No-op if no baseline has ever been snapshotted yet. Returns the net delta applied
    (0.0 if none)."""
    cursor = st.get('live_equity_baseline_set_at_ms')
    if cursor is None:
        return 0.0
    now_ms = _to_ms(trades.utcnow())
    if now_ms <= cursor:
        return 0.0
    rows = live_be.income_paginated(start_ms=cursor + 1, end_ms=now_ms)
    delta = sum(float(r['income']) for r in rows if r.get('incomeType') == 'TRANSFER')
    if delta:
        st['live_equity_baseline'] = st.get('live_equity_baseline', 0.0) + delta
        if config.PEAK_DD_ALERT:          # A85: the peak moves with the baseline, a withdrawal is not a drawdown
            try:
                import peakdd
                peakdd.adjust(delta)
            except Exception as e:  # noqa: BLE001
                log.warning('peak equity hook failed: %s', e.__class__.__name__)
    st['live_equity_baseline_set_at_ms'] = now_ms
    return delta


def live_equity_baseline(st):
    """Resolves the baseline EQUITY_STOP_PCT is measured against. config.LIVE_START_EQUITY, if
    the operator explicitly set it in the environment, always wins (a fixed manual override/
    fallback - bypasses the auto-snapshot and transfer-adjustment machinery entirely). Otherwise
    it's whatever was auto-snapshotted on the first switch to CONFIRM/AUTO (or by
    /reset_baseline), kept current against wallet transfers on every call. Returns None if
    neither exists yet - the equity-stop check is then skipped (see live_risk_check) rather than
    measuring against a meaningless placeholder."""
    if config.LIVE_START_EQUITY is not None:
        return config.LIVE_START_EQUITY
    if st.get('live_equity_baseline') is None:
        return None
    try:
        live_adjust_baseline_for_transfers(st)
    except Exception as e:
        log.warning('live_equity_baseline: transfer adjustment failed: %s', e)
    return st.get('live_equity_baseline')


def _stop_equity(bal):
    """The ONE equity measure of the equity stop AND of the baseline it is measured against (A8): wallet + crossUnPnl, or - with EQUITY_STOP_ISOLATED log|on - the figure that also sees the
    isolated positions (see _equity_with_isolated). `bal` is live_be.balance()."""
    equity = bal['wallet_balance'] + bal['unrealized_pnl']
    if config.EQUITY_STOP_ISOLATED != 'off':
        equity = _equity_with_isolated(bal, equity)
    return equity


def _equity_with_isolated(bal, equity_cross):
    """A8 (EQUITY_STOP_ISOLATED log|on): /fapi/v3/balance's crossUnPnl covers CROSS positions only and the bot trades ISOLATED, so wallet + crossUnPnl misses the unrealised PnL of the bot's own positions.
    The whole-account figure is wallet + the unrealised PnL summed over the real position rows. Both are logged every cycle. 'log' returns the OLD figure (the stop is unchanged); 'on' returns the
    LOWER of the two (so 'on' can only trip earlier than before; open isolated winners never relax the stop). If the position rows cannot be read, or give a non-finite number, the OLD figure is used
    (never weaker than before) and a warning says so. Never raises."""
    try:
        upnl_all = sum(r['unrealized_pnl'] for r in live_be.position_risk())
    except Exception as e:  # noqa: BLE001
        log.warning('equity stop: position rows unavailable (%s) - using wallet + crossUnPnl %.2f$', e.__class__.__name__, equity_cross)
        return equity_cross
    equity_all = bal['wallet_balance'] + upnl_all
    if not math.isfinite(equity_all):        # a NaN would make `equity < floor` False for ever
        log.warning('equity stop: the position rows gave a non-finite figure - using wallet + crossUnPnl %.2f$', equity_cross)
        return equity_cross
    log.info('equity stop [%s]: wallet %.2f$ | crossUnPnl %+.2f$ -> equity %.2f$ | all-positions unrealised %+.2f$ -> equity %.2f$ | difference %+.2f$',
             config.EQUITY_STOP_ISOLATED, bal['wallet_balance'], bal['unrealized_pnl'], equity_cross, upnl_all, equity_all, equity_all - equity_cross)
    return min(equity_all, equity_cross) if config.EQUITY_STOP_ISOLATED == 'on' else equity_cross     # min: 'on' can only trip EARLIER than today, never later (open isolated winners never relax the stop)


_BAL_FAIL = {'streak': 0}
_BAL_TL = threading.local()      # B3: only the hourly-cycle call on THIS thread counts a failed read (a command-path live_risk_check on another thread never does)      # B3: consecutive hourly cycles whose live balance fetch failed (only cycle calls count)


def live_balance_blocked():
    """B3 (config.LIVE_BALANCE_FAIL_BLOCK): True while the hourly balance read has failed BALANCE_FAIL_ALERT_N cycles in a row. In memory only: a restart starts clean."""
    return bool(config.LIVE_BALANCE_FAIL_BLOCK) and _BAL_FAIL['streak'] >= config.BALANCE_FAIL_ALERT_N


def live_risk_check(st):
    """Called once per hourly cycle. Never raises. This module has no access to bot.py's
    STATE['mode'], so APPLYING force_manual (actually setting the mode, and alerting on the
    transition) is the caller's job - this just reports current conditions fresh each time; it
    holds no state of its own, so bot.py deciding to only alert on the MANUAL transition edge is
    what keeps this from spamming every single cycle while the underlying condition persists.
    Returns {'daily_loss_blocked': bool, 'daily_loss_reason': str|None,
             'force_manual': bool, 'force_manual_reason': str|None, 'balance_fail_streak': int, 'balance_alert': bool}.
    B3: inside live_risk_check_cycle (the hourly call only) a failed balance fetch is counted; 'balance_alert' is True exactly once, when the streak reaches config.BALANCE_FAIL_ALERT_N."""
    daily_loss_blocked, daily_loss_reason = live_daily_loss_blocked(st)
    out = {'daily_loss_blocked': daily_loss_blocked, 'daily_loss_reason': daily_loss_reason,
           'force_manual': False, 'force_manual_reason': None, 'balance_fail_streak': _BAL_FAIL['streak'], 'balance_alert': False, 'balance_recovered': False,
           'rolling_alert': None, 'equity': None}

    try:
        bal = live_be.balance()
        equity = _stop_equity(bal)
        out['equity'] = equity                 # A85: the same measure the stop uses, for the alert-only peak watch (nothing else reads it)
        if getattr(_BAL_TL, 'v', False):
            out['balance_recovered'] = _BAL_FAIL['streak'] >= config.BALANCE_FAIL_ALERT_N
            _BAL_FAIL['streak'] = 0
    except Exception as e:
        equity = None
        log.warning('live_risk_check: balance fetch failed: %s', e)
        if getattr(_BAL_TL, 'v', False):
            _BAL_FAIL['streak'] += 1
            out['balance_alert'] = _BAL_FAIL['streak'] == config.BALANCE_FAIL_ALERT_N
    out['balance_fail_streak'] = _BAL_FAIL['streak']
    baseline = live_equity_baseline(st)
    if equity is not None and baseline is not None:
        floor = baseline * (1 - config.EQUITY_STOP_PCT / 100)
        if equity < floor:
            out['force_manual'] = True
            out['force_manual_reason'] = (f'الرأس مال الحالي {equity:.2f}$ نزل تحت حد التوقف '
                                          f'({floor:.2f}$ = {config.EQUITY_STOP_PCT:.0f}% من '
                                          f'{baseline:.2f}$)')

    avg_R = live_rolling_avg_R(st)
    if avg_R is not None and avg_R < config.LIVE_ROLLING_AVG_R_THRESHOLD:
        extra = (f'متوسط آخر {config.LIVE_ROLLING_WINDOW_TRADES} صفقة {avg_R:+.3f}R تحت الحد '
                f'({config.LIVE_ROLLING_AVG_R_THRESHOLD:+.2f}R)')
        if config.GUARDS_ALERT_ONLY:          # A82: alert only - the caller sends a throttled message, nothing is forced (the equity stop above is unchanged)
            out['rolling_alert'] = extra
        else:
            out['force_manual'] = True
            out['force_manual_reason'] = f"{out['force_manual_reason']} | {extra}" if out['force_manual_reason'] else extra

    return out


def live_risk_check_cycle(st):
    """B3: the hourly-cycle call. Same as live_risk_check, but a failed balance fetch counts toward the consecutive-failure alert."""
    _BAL_TL.v = True
    try:
        return live_risk_check(st)
    finally:
        _BAL_TL.v = False
