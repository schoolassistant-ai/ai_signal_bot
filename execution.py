"""Order-execution engine, phase 2 of 3 - TESTNET ONLY (EXECUTION_MODE='testnet'). Auto-executes
every signal the bot SENDS on Binance Futures Demo Trading: MARKET entry sized with the same risk
logic as the signal message (trades.sizing/_futures_anchor - untouched, only read), protective SL
(Algo Order STOP_MARKET closePosition) and TP2/TP3 (reduceOnly LIMIT) orders, 48h forced exit, and
hourly + stream-triggered reconciliation (restores a missing SL, cleans up orphan orders, never
touches a position the bot didn't open).

This is a THIRD, fully independent bookkeeping layer (sig['exec_*'] fields) - it never reads or
writes trades.py's bot layer (layer A: SL/TP/48h math, untouched) or its user layer (layer B:
user_status/user_R/...), and never touches account_sync.py's phase-1 fields (real_*,
binance_matched, manual_positions) or its LIVE keys. The phase-1 read-only sync keeps running
exactly as before, against the live account, regardless of this module's state.

Hooks (called from bot.py, each independently wrapped in try/except so a failure here can never
affect the signal loop, the bot-layer SL/TP/48h tracking, or phase-1's live sync):
  on_signal_sent(st, sig)   right after a new signal is sent and appended to st['open']
  on_bot_event(st, sig, ev) for each bot-layer event (sl/tp1/tp2/tp3/time) from trades.update()
  reconcile(st)             once per hourly cycle, and (debounced) on every user-data-stream event
  startup_check(), start_user_stream(st)   called once from bot.main()
  orders_text(st), stats_text(st, days=None), panic(st)   for /orders, /stats, /panic
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_UP, Decimal

import account_sync
import binance_execution as be
import config
import telegram
import trades

log = logging.getLogger('execution')

RECONNECT_DELAY_SECONDS = 5
MAX_TP_RESTORE_ATTEMPTS = 3  # give up restoring a missing TP after this many failed attempts, alert once, keep the SL untouched

_blocked = {'hedge': False}
_last_stream_reconcile = {'t': 0.0}


def enabled():
    return be.enabled()


# ---- startup (2a) ----

def startup_check():
    """Verifies One-way mode on testnet; refuses to trade (globally, via _blocked['hedge']) if
    Hedge. Never raises - any failure to verify is treated as 'refuse to trade' (the safer
    default)."""
    if not be.enabled():
        return
    try:
        if be.position_mode():
            _blocked['hedge'] = True
            log.error('testnet account is in HEDGE mode - execution engine will refuse all trades')
            telegram.send('🧪 Testnet ⚠️ الحساب في Hedge Mode - محرك التنفيذ متوقف لحد ما يتغير لـ One-way.')
        else:
            _blocked['hedge'] = False
    except Exception as e:
        _blocked['hedge'] = True
        log.warning('could not verify testnet position mode - refusing to trade: %s', e)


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


def _check_percent_price(fsym, price):
    """Best-effort PERCENT_PRICE awareness: logs a warning (never blocks - Binance enforces this
    server-side regardless of anything checked here) if a computed price looks like it would
    fall outside the symbol's allowed band around the current mark price."""
    try:
        f = be.symbol_filters(fsym)
        up, down = f.get('multiplier_up'), f.get('multiplier_down')
        if up is None or down is None:
            return
        mark = be.ticker_price(fsym)
        if price > mark * up or price < mark * down:
            log.warning('%s: price %.6g looks outside the PERCENT_PRICE band (%.4g-%.4gx mark '
                        '%.6g) - Binance may reject it', fsym, price, down, up, mark)
    except Exception:
        pass  # best-effort only - never blocks placing the real order


def resolve_price_filters(fsym, fallback_tick=None):
    """(tick, min_price, max_price) for fsym, from THIS testnet instance's own exchangeInfo -
    NEVER the signal's sig['tick'] (that's the SPOT tick, used only for display formatting in
    trades.py's signal message - the real incident above happened because the futures contract's
    own tick can be coarser than the spot tick, which is what sig['tick'] actually holds). Falls
    back to fallback_tick (sig['tick']) with no price bounds if the live lookup fails, so a
    transient exchangeInfo outage degrades gracefully instead of blocking every order."""
    try:
        f = be.symbol_filters(fsym)
        tick = f.get('tick_size') or fallback_tick
        return tick, f.get('min_price'), f.get('max_price')
    except Exception as e:
        log.warning('price filter lookup failed for %s (%s) - falling back to the signal tick', fsym, e)
        return fallback_tick, None, None


def round_price_for_order(fsym, price, entry, fallback_tick=None):
    """THE single shared helper for every price this module (or tools/testnet_e2e.py) ever sends
    to Binance: SL trigger, TP2/TP3, and any restored order - the -2021 immediate-close path uses
    a MARKET order, which carries no price field at all. Rounds to the symbol's REAL futures tick
    size, toward entry, Decimal-exact, then clamps to [min_price, max_price] and best-effort
    checks PERCENT_PRICE."""
    tick, min_price, max_price = resolve_price_filters(fsym, fallback_tick)
    rounded = _round_price_toward_entry(price, tick, entry)
    clamped = _clamp_price(rounded, min_price, max_price)
    _check_percent_price(fsym, clamped)
    return clamped


def round_qty_for_order(fsym, qty, fallback_step=None):
    """THE single shared helper for every quantity this module sends to Binance. Rounds DOWN to
    the symbol's real futures LOT_SIZE stepSize (sig['step_size'] is already correctly
    futures-sourced - see binance.futures_bases - this mainly adds Decimal-exact math plus a
    live cross-check; fallback_step is used if the live lookup fails)."""
    try:
        f = be.symbol_filters(fsym)
        step = f.get('step_size') or fallback_step
    except Exception as e:
        log.warning('step size lookup failed for %s (%s) - falling back to the signal step_size', fsym, e)
        step = fallback_step
    return _round_step(qty, step)


def _mark_error(sig, msg):
    sig['exec_status'] = 'error'
    sig['exec_skip_reason'] = msg
    log.error('testnet execution error for %s: %s', sig.get('symbol'), msg)
    try:
        telegram.send(f"🧪 Testnet ⚠️ {sig.get('futures') or sig['symbol']}: فشل التنفيذ - {str(msg)[:200]}")
    except Exception:
        pass


def _tracked_open(st):
    """Every signal this module has an open testnet position for, regardless of whether the bot
    layer (layer A) has already moved it from st['open'] into st['closed'] - the two can close at
    different times, since the bot layer's own SL/TP3/48h is candle-based while the testnet
    position's real close is reconciled independently."""
    return [s for s in st['open'] + st['closed'] if s.get('exec_status') == 'open']


def _current_total_margin(st):
    total = 0.0
    for s in _tracked_open(st):
        if not s.get('exec_qty'):
            continue
        e_disp, _, _ = trades._futures_anchor(s)
        total += s['exec_qty'] * e_disp / (s.get('exec_leverage') or config.LEVERAGE)
    return total


def _safe_leverage(fsym, max_lev_from_sizing):
    """2b: leverage = config.LEVERAGE, lowered automatically if the liquidation would be within
    the SL (max_lev_from_sizing, the exact same cap trades.sizing() already computes and shows in
    the signal message), and capped by the symbol's leverage brackets."""
    lev = min(config.LEVERAGE, max_lev_from_sizing)
    try:
        bracket_cap = be.max_leverage_for_notional(fsym, 0)
        lev = min(lev, bracket_cap)
    except Exception as e:
        log.warning('leverage bracket lookup failed for %s (%s) - using the SL-safe cap only', fsym, e)
    return max(1, int(lev))


def _cancel_all_bot_orders(sig, fsym):
    try:
        be.cancel_all_algo_open_orders(fsym)
    except Exception as e:
        log.warning('cancel_all_algo_open_orders failed for %s: %s', fsym, e)
    try:
        be.cancel_all_open_orders(fsym)
    except Exception as e:
        log.warning('cancel_all_open_orders failed for %s: %s', fsym, e)


# ---- entry (2a-2e) ----

def _within_limits(st, sig):
    open_testnet = len(_tracked_open(st))
    if open_testnet >= config.MAX_OPEN_TESTNET:
        sig['exec_status'] = 'skipped_limit'
        log.info('testnet MAX_OPEN_TESTNET reached (%d) - skipping %s', config.MAX_OPEN_TESTNET, sig['symbol'])
        return False
    return True


def on_signal_sent(st, sig, save_fn=None):
    """2a-2e: auto-executes a freshly-sent signal on testnet. Never raises - the caller (bot.py)
    also wraps this, belt-and-suspenders, since a failure here must never affect the signal loop.
    save_fn: called right before the entry's real network call (see _execute_entry) so the
    'entering' breadcrumb is on disk before the riskiest step - if the process crashes during or
    right after that call, recover_orphaned_entries() can find and protect the real position
    (or, if it never actually filled, mark it failed instead of silently losing track of it)."""
    if not be.enabled() or _blocked['hedge']:
        if _blocked['hedge']:
            sig['exec_status'] = 'blocked_hedge'
        return
    if not _within_limits(st, sig):
        return
    _execute_entry(st, sig, save_fn)


def _execute_entry(st, sig, save_fn=None):
    fsym = sig.get('futures') or sig['symbol']
    side = 'BUY' if sig['side'] == 'LONG' else 'SELL'
    opp_side = 'SELL' if side == 'BUY' else 'BUY'
    try:
        e_disp, sl_disp, tp_disp = trades._futures_anchor(sig)
    except Exception as e:
        _mark_error(sig, f'futures_anchor failed: {e}')
        return

    # Never send a second entry when a REAL position already exists for this symbol (e.g. a
    # previous attempt's entry filled but the process died before protective orders were placed,
    # or on_signal_sent is somehow invoked twice) - adopt the existing position instead of
    # placing another one. positionRisk, not our own bookkeeping, is the check here on purpose.
    try:
        existing_positions = be.position_risk(fsym)
    except Exception as e:
        existing_positions = []
        log.warning('pre-entry position check failed for %s (%s) - proceeding cautiously', fsym, e)
    existing_amt = abs(existing_positions[0]['position_amt']) if existing_positions else 0.0
    if existing_amt > 0:
        log.warning('%s already has an open position (%.6g) - adopting it instead of entering again',
                    fsym, existing_amt)
        sig['exec_entry_price'] = existing_positions[0].get('entry_price') or e_disp
        sig['exec_qty'] = existing_amt
        sig['exec_opened_at'] = trades.utcnow().isoformat()
        sig['exec_status'] = 'open'
        if save_fn:  # AUDIT v3: same as the normal-fill path below - save the adopted fill now
            try:
                save_fn()
            except Exception as e:
                log.warning('post-adopt save failed for %s (%s) - continuing anyway', fsym, e)
        _place_protective_orders(sig, fsym, opp_side, existing_amt, sl_disp, tp_disp)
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
        existing_orders = []
        log.warning('pre-entry open-orders check failed for %s (%s) - proceeding cautiously', fsym, e)
    in_flight_entries = [o for o in existing_orders if str(o.get('clientOrderId', '')).endswith('-E')]
    if in_flight_entries:
        log.warning('%s already has a bot entry order in flight (%s) - skipping to avoid a duplicate entry',
                    fsym, [o.get('clientOrderId') for o in in_flight_entries])
        sig['exec_status'] = 'skipped_duplicate_entry_order'
        telegram.send(f"🧪 Testnet ⏭️ {fsym}: فيه أمر دخول شغال بالفعل على نفس العملة - اتخطينا لمنع دخول مكرر")
        return

    # 2c: price check - skip if the testnet price has already moved > ENTRY_PRICE_MOVE_SKIP_R
    # against the signal entry.
    try:
        price_now = be.ticker_price(fsym)
    except Exception as e:
        _mark_error(sig, f'price check failed: {e}')
        return
    risk_disp = abs(e_disp - sl_disp)
    s = 1 if sig['side'] == 'LONG' else -1
    moved_r = s * (price_now - e_disp) / risk_disp if risk_disp else 0.0
    if moved_r < -config.ENTRY_PRICE_MOVE_SKIP_R:
        sig['exec_status'] = 'skipped_price_move'
        sig['exec_skip_reason'] = f'price moved {moved_r:.2f}R against entry'
        telegram.send(f"🧪 Testnet ⏭️ {fsym}: السعر تحرك {moved_r:.2f}R ضد الدخول - اتخطينا الصفقة")
        return

    # Sizing uses the SAME balance resolution as the real account (phase 1's
    # account_sync.get_balance_for_sizing: the live Binance wallet balance, falling back to the
    # env ACCOUNT_BALANCE) - NOT the testnet demo wallet (which is typically a large fake
    # balance). This makes testnet size exactly like the real account would, so it also surfaces
    # real-world min-notional/step-size skips instead of masking them behind demo-sized orders.
    try:
        bal, bal_source = account_sync.get_balance_for_sizing()
    except Exception as e:
        _mark_error(sig, f'balance fetch failed: {e}')
        return
    sig['exec_balance_source'] = bal_source
    z = trades.sizing(sig, balance=bal)
    qty = round_qty_for_order(fsym, z['qty'], sig.get('step_size'))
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
        log.warning('min_notional lookup failed for %s (%s) - falling back to the signal value', fsym, e)
        min_notional = None
    min_notional = min_notional if min_notional is not None else (sig.get('min_notional') or 0.0)
    if qty <= 0 or (min_notional and notional < min_notional):
        sig['exec_status'] = 'skipped_min_notional'
        sig['exec_skip_reason'] = f'qty {qty:g}, notional {notional:.2f}$ < min_notional {min_notional:.2f}$'
        telegram.send(f"🧪 Testnet ⏭️ {fsym}: الحجم {notional:.2f}$ أقل من الحد الأدنى {min_notional:.2f}$ للعملة - اتخطينا")
        return
    if notional > config.MAX_NOTIONAL_PER_TRADE:
        sig['exec_status'] = 'skipped_notional_cap'
        telegram.send(f"🧪 Testnet ⏭️ {fsym}: الحجم {notional:.2f}$ أكبر من الحد الأقصى "
                      f"{config.MAX_NOTIONAL_PER_TRADE:.2f}$ - اتخطينا")
        return
    try:
        in_use = _current_total_margin(st)
    except Exception as e:
        log.warning('margin-in-use check failed (%s) - proceeding without the cap this time', e)
        in_use = 0.0
    margin_needed = notional / config.LEVERAGE
    if in_use + margin_needed > config.MAX_TOTAL_MARGIN:
        sig['exec_status'] = 'skipped_margin_cap'
        telegram.send(f"🧪 Testnet ⏭️ {fsym}: الهامش الكلي هيتعدى الحد ({config.MAX_TOTAL_MARGIN:.2f}$) - اتخطينا")
        return

    try:
        be.set_margin_type(fsym, 'ISOLATED')
    except Exception as e:
        _mark_error(sig, f'set_margin_type failed: {e}')
        return
    lev = _safe_leverage(fsym, z['max_lev'])
    try:
        be.set_leverage(fsym, lev)
    except Exception as e:
        _mark_error(sig, f'set_leverage failed: {e}')
        return
    sig['exec_leverage'] = lev
    sig['exec_risk_usd'] = z['risk_usd']

    client_id = f"{sig['id']}-E"
    sig['exec_client_id'] = client_id
    sig['exec_status'] = 'entering'
    if save_fn:
        try:
            save_fn()
        except Exception as e:
            log.warning('pre-entry breadcrumb save failed for %s (%s) - continuing anyway', fsym, e)
    order = _place_entry_idempotent(fsym, side, qty, client_id)
    if order is None:
        _mark_error(sig, 'entry order could not be confirmed')
        return
    fill_price = float(order.get('avgPrice') or 0) or e_disp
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
            log.warning('%s: entry response reported zero fill - using positionRisk as the '
                        'source of truth (qty=%.6g)', fsym, filled_qty)
        else:
            _mark_error(sig, 'entry order reported zero fill and no position was found')
            return
    sig['exec_entry_price'] = fill_price
    sig['exec_qty'] = filled_qty
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['exec_status'] = 'open'
    # AUDIT v3: save right here, before placing protective orders - a real position now exists
    # and this is the fill detail (price/qty/opened_at) a kill right after this point would
    # otherwise lose, leaving only the earlier 'entering' breadcrumb on disk. It isn't a silent
    # gap even without this: recover_orphaned_entries() already handles 'entering' + a real
    # position on restart, and reconcile() already restores a missing SL/TP for ANY 'open'
    # testnet position on every pass regardless of how it reached that status - but saving here
    # means that recovery takes the normal, direct reconcile() path instead of the special-cased
    # orphan-recovery one, and the fill details are never missing even for a few seconds.
    if save_fn:
        try:
            save_fn()
        except Exception as e:
            log.warning('post-fill save failed for %s (%s) - continuing anyway', fsym, e)

    _place_protective_orders(sig, fsym, opp_side, filled_qty, sl_disp, tp_disp)
    telegram.send(f"🧪 Testnet ✅ {fsym} {sig['side']} دخلت عند {fill_price:g} (qty {filled_qty:g}, رافعة {lev}x)")


def _place_entry_idempotent(symbol, side, qty, client_id):
    """2d: MARKET entry with newClientOrderId=client_id. On a timeout or an unknown status,
    queries by clientOrderId BEFORE retrying - never double-enters."""
    try:
        existing = be.query_order(symbol, client_id)
    except Exception as e:
        log.warning('pre-entry idempotency check failed for %s (%s) - proceeding to place', client_id, e)
        existing = None
    if existing is not None:
        return existing
    try:
        return be.new_order(symbol, side, 'MARKET', quantity=qty, new_client_order_id=client_id,
                            new_order_resp_type='RESULT')
    except Exception as e:
        log.warning('entry order call failed/timed out for %s (%s) - checking by clientOrderId '
                    'before any retry', client_id, e)
        try:
            return be.query_order(symbol, client_id)
        except Exception as e2:
            log.warning('post-failure order lookup also failed for %s: %s', client_id, e2)
            return None


def _ensure_sl(sig, fsym, opp_side, sl_disp):
    """Idempotent: a no-op if the SL already exists (checked by clientAlgoId), so this is safe to
    call again from reconcile()/recovery without ever double-placing (and, since reconcile calls
    this on EVERY pass until it succeeds, retried indefinitely on its own - there is no attempt
    cap for the SL, unlike a TP restore, because the SL is the one thing that must never be
    allowed to simply stay missing).
    Returns 'exists' (already there, or just placed normally), 'closed_at_market' (the trigger
    price had already been passed - -2021 - so the position was closed directly instead, which
    also counts as 'protected'), or 'failed'. Never sends Telegram itself - callers decide
    alerting, and whether to de-duplicate repeated alerts across retries of the same failure."""
    sl_client_id = sig.get('exec_sl_client_algo_id') or f"{sig['id']}-SL"
    sig['exec_sl_client_algo_id'] = sl_client_id
    try:
        existing = be.query_algo_order(sl_client_id)
    except Exception as e:
        log.warning('SL existence check failed for %s (%s) - attempting to place anyway', fsym, e)
        existing = None
    if existing is not None:
        sig['exec_sl_missing'] = False
        return 'exists'
    entry = sig.get('exec_entry_price') or sig['entry']
    trigger_price = round_price_for_order(fsym, sl_disp, entry, sig.get('tick'))
    try:
        be.new_algo_order(fsym, opp_side, 'STOP_MARKET', trigger_price=trigger_price,
                          close_position=True, working_type='CONTRACT_PRICE', client_algo_id=sl_client_id)
        sig['exec_sl_missing'] = False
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
            if _market_close_now(sig, fsym, opp_side, f"{sig['id']}-SLNOW"):
                sig['exec_sl_missing'] = False
                return 'closed_at_market'
            sig['exec_sl_missing'] = True
            return 'failed'
        log.error('SL placement FAILED for %s: %s', fsym, e)
        sig['exec_sl_missing'] = True
        return 'failed'
    except Exception as e:
        log.error('SL placement FAILED for %s: %s', fsym, e)
        sig['exec_sl_missing'] = True
        return 'failed'


def _market_close_now(sig, fsym, opp_side, client_id):
    """Closes the entire current position at market, right now - used when the SL's own trigger
    price has already been passed, so there is nothing left for a conditional stop to do."""
    try:
        positions = be.position_risk(fsym)
    except Exception as e:
        log.error('market-close-now: position_risk failed for %s: %s', fsym, e)
        return False
    amt = abs(positions[0]['position_amt']) if positions else 0.0
    if amt <= 0:
        return True  # already closed
    try:
        be.new_order(fsym, opp_side, 'MARKET', quantity=amt, reduce_only=True,
                    new_client_order_id=client_id, new_order_resp_type='RESULT')
        return True
    except Exception as e:
        log.error('market-close-now failed for %s: %s', fsym, e)
        return False


def _ensure_tp(sig, fsym, opp_side, label, qty, px):
    """Idempotent: a no-op if this TP already exists (checked by clientOrderId). qty <= 0 (e.g. a
    tiny fill that rounds to zero at this symbol's step size) is logged and skipped, never sent -
    Binance rejects a zero-quantity order with -4003.
    Returns True if nothing further needs doing (already existed, placed successfully, correctly
    skipped for zero qty, or already reported as 'would trigger immediately'), False only for a
    real placement failure - the caller (_ensure_protective_orders_present) uses this to cap
    retries instead of hammering the same rejected order forever."""
    client_id = sig.get(f'exec_{label}_client_id') or f"{sig['id']}-{label.upper()}"
    sig[f'exec_{label}_client_id'] = client_id
    if qty <= 0:
        log.warning('%s %s: computed quantity rounds to zero (qty=%.6g) - skipping this TP',
                    fsym, label, qty)
        return True
    try:
        existing = be.query_order(fsym, client_id)
    except Exception as e:
        log.warning('%s existence check failed for %s (%s) - attempting to place anyway', label, fsym, e)
        existing = None
    if existing is not None:
        return True
    entry = sig.get('exec_entry_price') or sig['entry']
    px_rounded = round_price_for_order(fsym, px, entry, sig.get('tick'))
    try:
        be.new_order(fsym, opp_side, 'LIMIT', quantity=qty, price=px_rounded, reduce_only=True,
                    time_in_force='GTC', new_client_order_id=client_id)
        return True
    except be.BinanceAPIError as e:
        if e.code == be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER:
            # 2e: a TP limit would execute immediately (price already beyond it) - report it
            # instead of silently failing or retrying as a market order.
            log.warning('%s %s would trigger immediately (price past level): %s', fsym, label, e)
            telegram.send(f"🧪 Testnet ⚠️ {fsym} {label.upper()}: السعر فات المستوى بالفعل - "
                          f"الأمر مش هيتنفذ كـ limit عادي، راجعها يدوي")
            return True
        log.error('%s %s placement failed: %s', fsym, label, e)
        return False
    except Exception as e:
        log.error('%s %s placement failed: %s', fsym, label, e)
        return False


def _place_protective_orders(sig, fsym, opp_side, qty, sl_disp, tp_disp):
    """2e: SL via the Algo Order API (STOP_MARKET closePosition - conditional types were migrated
    off the plain order endpoint on 2025-12-09); TP2/TP3 as plain reduceOnly LIMIT orders. Safe to
    call more than once for the same signal (recovery, reconcile) - every order below is placed
    idempotently."""
    sl_result = _ensure_sl(sig, fsym, opp_side, sl_disp)
    if sl_result == 'closed_at_market':
        telegram.send(f"🧪 Testnet 🚨 {fsym}: السعر فات مستوى الـ SL قبل ما نضيفه - قفلنا الصفقة فوراً بالسعر الحالي")
    elif sl_result == 'failed':
        telegram.send(f"🧪 Testnet 🚨 URGENT: {fsym} فشلنا نحمي الصفقة بـ Stop Loss - تدخل يدوي فوري! "
                      f"(هيتعاد المحاولة تلقائياً كل reconcile)")
    half_qty = round_qty_for_order(fsym, qty / 2, sig.get('step_size'))
    rest_qty = round_qty_for_order(fsym, qty - half_qty, sig.get('step_size'))
    _ensure_tp(sig, fsym, opp_side, 'tp2', half_qty, tp_disp[1])
    _ensure_tp(sig, fsym, opp_side, 'tp3', rest_qty, tp_disp[2])


# ---- bot-layer event hooks (2f, 2g) ----

def on_bot_event(st, sig, ev):
    """Hooks into the bot layer's own SL/TP/48h detection (price-based, from closed candles) -
    used ONLY to trigger order cleanup/forced exit. The actual close/PnL of record always comes
    from reconcile()'s real order/position/income data, never from this synthetic event."""
    if sig.get('exec_status') != 'open':
        return
    kind = ev['kind']
    fsym = sig.get('futures') or sig['symbol']
    if kind in ('sl', 'tp3'):
        _cancel_all_bot_orders(sig, fsym)
    elif kind == 'time':
        _exit_at_48h(sig, fsym)


def _exit_at_48h(sig, fsym):
    close_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
    try:
        positions = be.position_risk(fsym)
    except Exception as e:
        log.error('48h exit: position_risk failed for %s: %s', fsym, e)
        positions = []
    remaining = abs(positions[0]['position_amt']) if positions else 0.0
    if remaining > 0:
        try:
            be.new_order(fsym, close_side, 'MARKET', quantity=remaining, reduce_only=True,
                        new_client_order_id=f"{sig['id']}-T48")
        except Exception as e:
            log.error('48h reduceOnly close failed for %s: %s', fsym, e)
    _cancel_all_bot_orders(sig, fsym)
    sig['exec_close_reason'] = sig.get('exec_close_reason') or 'time'
    telegram.send(f"🧪 Testnet ⌛ {fsym}: قفلنا الباقي بعد 48 ساعة")


# ---- reconciliation (2h) ----

def reconcile(st):
    """Once per hourly cycle, plus (debounced) on every user-data-stream event. Never raises."""
    if not be.enabled():
        return
    try:
        recover_orphaned_entries(st)
    except Exception as e:
        log.warning('recover_orphaned_entries failed: %s', e)
    for sig in _tracked_open(st):
        fsym = sig.get('futures') or sig['symbol']
        try:
            _reconcile_one(sig, fsym)
        except Exception as e:
            log.warning('reconcile failed for %s: %s', fsym, e)


def _reconcile_one(sig, fsym):
    try:
        positions = be.position_risk(fsym)
    except Exception as e:
        log.warning('reconcile: position_risk failed for %s: %s', fsym, e)
        return
    amt = abs(positions[0]['position_amt']) if positions else 0.0
    if amt <= 0:
        _finalize_close(sig, fsym)
        return
    _ensure_protective_orders_present(sig, fsym)
    _maybe_retry_overdue_48h_exit(sig, fsym, amt)


def _ensure_protective_orders_present(sig, fsym):
    """Crash-safety for 'after entry, before SL' AND 'after SL, before TPs': checks the SL and
    BOTH TP orders independently (any subset may be missing, depending on exactly when a crash
    happened) and restores whichever is missing, idempotently. Also covers the original 2h spec
    ('a bot position has NO SL: place it immediately and send an URGENT alert')."""
    try:
        opp_side_and_levels = trades._futures_anchor(sig)
    except Exception as e:
        log.error('cannot verify protective orders for %s - futures_anchor failed: %s', fsym, e)
        telegram.send(f"🧪 Testnet 🚨 URGENT: {fsym} مش قادرين نتأكد من مستويات الحماية - تدخل يدوي فوري! ({e})")
        return
    _, sl_disp, tp_disp = opp_side_and_levels
    opp_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'

    try:
        algos = be.open_algo_orders(fsym)
    except Exception as e:
        log.warning('reconcile: open_algo_orders failed for %s: %s', fsym, e)
        algos = None
    if algos is not None:
        has_sl = any(a.get('clientAlgoId') == sig.get('exec_sl_client_algo_id') for a in algos)
        if not has_sl:
            log.error('%s: bot position has NO stop-loss order - restoring immediately', fsym)
            sl_result = _ensure_sl(sig, fsym, opp_side, sl_disp)
            if sl_result == 'exists':
                sig['exec_sl_restore_alerted'] = False
                telegram.send(f"🧪 Testnet 🚨 URGENT: {fsym} كان بدون Stop Loss - رجعناه تلقائياً عند {sl_disp:g}")
            elif sl_result == 'closed_at_market':
                sig['exec_sl_restore_alerted'] = False
                telegram.send(f"🧪 Testnet 🚨 {fsym}: السعر فات مستوى الـ SL - قفلنا الصفقة فوراً بالسعر الحالي")
            else:
                # Retried every reconcile pass regardless (the SL has no attempt cap - it's the
                # one thing that must never be left simply missing) - but only ALERTED once per
                # failure streak, so a stuck condition doesn't spam Telegram every pass/stream
                # event. The flag resets above the moment it succeeds, so a LATER failure (after
                # a success) alerts again correctly.
                if not sig.get('exec_sl_restore_alerted'):
                    sig['exec_sl_restore_alerted'] = True
                    telegram.send(f"🧪 Testnet 🚨 URGENT: {fsym} بدون Stop Loss وفشلنا نرجعه تلقائي - تدخل يدوي "
                                  f"فوري! (هيتعاد المحاولة تلقائياً كل reconcile، التنبيه ده مرة واحدة بس)")

    try:
        opens = be.open_orders(fsym)
    except Exception as e:
        log.warning('reconcile: open_orders failed for %s: %s', fsym, e)
        return
    open_ids = {o.get('clientOrderId') for o in opens}
    qty = sig.get('exec_qty') or 0
    half_qty = round_qty_for_order(fsym, qty / 2, sig.get('step_size'))
    rest_qty = round_qty_for_order(fsym, qty - half_qty, sig.get('step_size'))
    for label, q, px in (('tp2', half_qty, tp_disp[1]), ('tp3', rest_qty, tp_disp[2])):
        cid = sig.get(f'exec_{label}_client_id')
        if not cid or cid in open_ids:
            continue
        fail_key = f'exec_{label}_restore_failures'
        if sig.get(fail_key, 0) >= MAX_TP_RESTORE_ATTEMPTS:
            continue  # already gave up on this one and alerted once - SL stays untouched either way
        log.warning('%s: %s order missing - restoring (attempt %d/%d)', fsym, label.upper(),
                    sig.get(fail_key, 0) + 1, MAX_TP_RESTORE_ATTEMPTS)
        ok = _ensure_tp(sig, fsym, opp_side, label, q, px)
        if ok:
            sig[fail_key] = 0
            continue
        sig[fail_key] = sig.get(fail_key, 0) + 1
        if sig[fail_key] >= MAX_TP_RESTORE_ATTEMPTS:
            log.error('%s: giving up restoring %s after %d failed attempts - SL stays untouched, '
                      'manual follow-up needed', fsym, label.upper(), MAX_TP_RESTORE_ATTEMPTS)
            telegram.send(f"🧪 Testnet 🚨 {fsym}: فشلنا نرجع {label.upper()} بعد {MAX_TP_RESTORE_ATTEMPTS} "
                          f"محاولات - وقفنا المحاولة. الـ SL لسه شغال، لازم تتابعها يدوي.")


def _maybe_retry_overdue_48h_exit(sig, fsym, remaining_amt):
    """Crash-safety for 'during the 48h exit': the 48h exit is normally triggered exactly once,
    synchronously, by the bot layer's own 'time' event (on_bot_event -> _exit_at_48h) - there is
    no other trigger for it. If that one attempt crashed or the close order itself failed before
    the real position actually closed, reconcile() retries it here on every pass, for as long as
    the deadline has passed and the position is still open - idempotent via the same
    deterministic clientOrderId."""
    try:
        deadline = datetime.fromisoformat(sig['entry_time']) + timedelta(hours=trades.MAX_HOLD)
    except Exception:
        return
    if trades.utcnow() < deadline:
        return
    close_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
    try:
        be.new_order(fsym, close_side, 'MARKET', quantity=remaining_amt, reduce_only=True,
                    new_client_order_id=f"{sig['id']}-T48", new_order_resp_type='RESULT')
        log.warning('%s: 48h deadline passed and position still open - retried the reduceOnly close', fsym)
    except Exception as e:
        log.error('%s: 48h overdue close retry failed: %s', fsym, e)
    sig['exec_close_reason'] = sig.get('exec_close_reason') or 'time'


def recover_orphaned_entries(st):
    """Crash-safety for 'after entry, before SL': if the process died during or right after the
    entry's real network call (see on_signal_sent's save_fn, which persists exec_status=
    'entering' + exec_client_id BEFORE that call), a real position may now exist on testnet with
    nothing protecting it, and no signal marked 'open' to tell reconcile() to look at it. Called
    once at bot startup and again at the start of every reconcile() pass. Idempotent: a signal
    already resolved to 'open'/'closed'/'error' is never revisited here."""
    if not be.enabled():
        return
    for sig in st['open'] + st['closed']:
        if sig.get('exec_status') != 'entering':
            continue
        # Defense in depth: exec_status='entering' and exec_client_id are always set together,
        # in the same two lines, right before the risky entry call (see _execute_entry) - so this
        # should never actually differ in practice. Requiring BOTH explicitly means a signal can
        # only ever be adopted here if it carries the bot's OWN entry clientOrderId breadcrumb,
        # never just because its status happens to read 'entering'.
        if sig.get('exec_client_id') != f"{sig['id']}-E":
            log.warning('%s: exec_status is "entering" but exec_client_id is missing/unexpected '
                        '(%r) - skipping recovery for this signal defensively',
                        sig.get('symbol'), sig.get('exec_client_id'))
            continue
        fsym = sig.get('futures') or sig['symbol']
        try:
            positions = be.position_risk(fsym)
        except Exception as e:
            log.warning('recovery: position_risk failed for %s: %s', fsym, e)
            continue
        amt = abs(positions[0]['position_amt']) if positions else 0.0
        if amt <= 0:
            sig['exec_status'] = 'error'
            sig['exec_skip_reason'] = 'recovered after a restart: entry never confirmed on the exchange - not retried'
            log.error('%s: entry left in "entering" state with no real position after a restart '
                      '- marking as failed, not retrying', fsym)
            continue
        log.warning('%s: recovered an orphaned real position after a restart - adopting and protecting it', fsym)
        try:
            _, sl_disp, tp_disp = trades._futures_anchor(sig)
        except Exception as e:
            log.error('cannot protect recovered position %s - futures_anchor failed: %s', fsym, e)
            telegram.send(f"🧪 Testnet 🚨 URGENT: {fsym} عنده صفقة حقيقية بعد إعادة التشغيل بس مقدرناش "
                          f"نحسب مستوياتها - تدخل يدوي فوري! ({e})")
            continue
        opp_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
        sig['exec_entry_price'] = positions[0].get('entry_price') or sig.get('exec_entry_price')
        sig['exec_qty'] = amt
        sig['exec_opened_at'] = sig.get('exec_opened_at') or trades.utcnow().isoformat()
        sig['exec_status'] = 'open'
        _place_protective_orders(sig, fsym, opp_side, amt, sl_disp, tp_disp)
        telegram.send(f"🧪 Testnet ⚠️ {fsym}: استرجعنا صفقة حقيقية كانت معلقة من قبل إعادة التشغيل - الحماية مُفعّلة دلوقتي")


def _finalize_close(sig, fsym):
    """The position is gone (amt==0): cancel any stragglers, pull real income since the real
    entry, and finalize this signal's testnet-layer result. Idempotent."""
    if sig.get('exec_status') == 'closed':
        return
    _cancel_all_bot_orders(sig, fsym)
    try:
        start_ms = int(datetime.fromisoformat(sig['exec_opened_at']).replace(tzinfo=timezone.utc).timestamp() * 1000)
        real_pnl = be.pnl_since(fsym, start_ms)
    except Exception as e:
        log.warning('income fetch failed for %s - closing testnet layer without a real USDT figure: %s', fsym, e)
        real_pnl = None
    risk_usd = sig.get('exec_risk_usd') or (config.ACCOUNT_BALANCE * config.RISK_PCT / 100)
    real_r = (real_pnl / risk_usd) if (real_pnl is not None and risk_usd) else None
    sig['exec_status'] = 'closed'
    sig['exec_closed_at'] = trades.utcnow().isoformat()
    sig['exec_close_reason'] = sig.get('exec_close_reason') or 'closed'
    sig['exec_realized_pnl_usdt'] = real_pnl
    sig['exec_realized_R'] = real_r
    pnl_txt = f"{real_pnl:+.2f}$" if real_pnl is not None else 'غير معروف'
    r_txt = f"{real_r:+.2f}R" if real_r is not None else 'غير معروف'
    telegram.send(f"🧪 Testnet 🏁 {fsym}: الصفقة اتقفلت | PnL: {pnl_txt} | {r_txt}")


# ---- /panic ----

def panic(st):
    """Closes every bot testnet position (reduceOnly MARKET) and cancels every bot testnet order.
    Only ever touches signals this module itself opened - never a manual testnet position."""
    closed_syms = []
    for sig in _tracked_open(st):
        fsym = sig.get('futures') or sig['symbol']
        close_side = 'SELL' if sig['side'] == 'LONG' else 'BUY'
        try:
            positions = be.position_risk(fsym)
        except Exception as e:
            log.warning('panic: position_risk failed for %s: %s', fsym, e)
            positions = []
        remaining = abs(positions[0]['position_amt']) if positions else 0.0
        if remaining > 0:
            try:
                be.new_order(fsym, close_side, 'MARKET', quantity=remaining, reduce_only=True,
                            new_client_order_id=f"{sig['id']}-PANIC")
            except Exception as e:
                log.error('panic close failed for %s: %s', fsym, e)
        _cancel_all_bot_orders(sig, fsym)
        sig['exec_close_reason'] = 'panic'
        closed_syms.append(fsym)
    try:
        reconcile(st)
    except Exception as e:
        log.warning('post-panic reconcile failed: %s', e)
    return closed_syms


# ---- /orders, /stats text ----

def orders_text(st):
    if not be.enabled():
        return '🧪 Testnet\nمحرك التنفيذ متوقف (EXECUTION_MODE != testnet).'
    tracked = _tracked_open(st)
    if not tracked:
        return '🧪 Testnet\nمفيش صفقات تستنت مفتوحة دلوقتي.'
    lines = [f'🧪 <b>Testnet - صفقات مفتوحة</b> ({len(tracked)})']
    for sig in tracked:
        fsym = sig.get('futures') or sig['symbol']
        lines.append(f"• {fsym} {sig['side']} | دخول {sig.get('exec_entry_price', 0):.6g} | "
                     f"كمية {sig.get('exec_qty', 0):.6g} | رافعة {sig.get('exec_leverage', 0)}x")
    return '\n'.join(lines)


def stats_text(st, days=None):
    """A separate 'Testnet' stats block from real fills/income (exec_* fields) only - never mixed
    with trades.py's layer A/B stats or account_sync's phase-1 (live) real_* fields."""
    closed = [c for c in st['closed'] + st['open']
             if c.get('exec_status') == 'closed' and c.get('exec_realized_R') is not None]
    if days:
        cut = trades.utcnow() - timedelta(days=days)
        closed = [c for c in closed if datetime.fromisoformat(c['exec_closed_at']) >= cut]
    label = f'(آخر {days} يوم)' if days else '(من الأول)'
    if not closed:
        return f'🧪 <b>Testnet {label}</b>\nلسه مفيش صفقات تستنت اتقفلت.'
    R = [c['exec_realized_R'] for c in closed]
    usd = sum(c['exec_realized_pnl_usdt'] for c in closed if c.get('exec_realized_pnl_usdt') is not None)
    wins = sum(r > 0 for r in R)
    return (f"🧪 <b>Testnet {label}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ حقيقي)")


# ---- real-time user-data stream ----

def handle_user_stream_event(st, msg):
    """One raw user-data-stream websocket text message. Never raises - triggers a debounced
    out-of-cycle reconcile() (the authoritative hourly reconcile() always catches up regardless)."""
    try:
        d = json.loads(msg)
    except Exception:
        return
    if d.get('e') not in ('ACCOUNT_UPDATE', 'ORDER_TRADE_UPDATE'):
        return
    now = time.time()
    if now - _last_stream_reconcile['t'] < config.EXECUTION_RECONCILE_INTERVAL_SECONDS:
        return
    _last_stream_reconcile['t'] = now
    try:
        reconcile(st)
    except Exception as e:
        log.warning('stream-triggered reconcile failed: %s', e)


def _user_stream_loop(st):
    while True:
        try:
            key = be.listen_key_start()
        except Exception as e:
            log.warning('could not start testnet user data stream listenKey: %s', e)
            time.sleep(RECONNECT_DELAY_SECONDS * 6)
            continue
        stop = threading.Event()

        def keepalive_loop():
            while not stop.wait(config.USER_STREAM_KEEPALIVE_MINUTES * 60):
                try:
                    be.listen_key_keepalive()
                except Exception as e:
                    log.warning('testnet listenKey keepalive failed: %s', e)
        threading.Thread(target=keepalive_loop, daemon=True).start()
        try:
            import websocket
            url = (f'{config.BINANCE_TESTNET_WS_BASE}/private/ws?listenKey={key}'
                  f'&events=ORDER_TRADE_UPDATE/ACCOUNT_UPDATE')
            ws = websocket.WebSocketApp(
                url,
                on_message=lambda ws, msg: handle_user_stream_event(st, msg),
                on_error=lambda ws, err: log.warning('testnet user data stream error: %s', err),
                on_open=lambda ws: log.info('testnet user data stream connected'))
            ws.run_forever(ping_interval=180, ping_timeout=10)
        except Exception as e:
            log.warning('testnet user data stream loop failed: %s', e)
        finally:
            stop.set()
        time.sleep(RECONNECT_DELAY_SECONDS)


def start_user_stream(st):
    if not be.enabled():
        return
    try:
        threading.Thread(target=_user_stream_loop, args=(st,), daemon=True).start()
    except Exception as e:
        log.warning('could not start testnet user data stream thread: %s', e)
