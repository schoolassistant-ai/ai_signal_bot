"""Binance account sync, phase 1 of 3 - READ-ONLY. Reconciles real USDⓈ-M futures positions
against the bot's own signals (trades.py's layer A/B) instead of relying only on button presses:
  - auto-take: a pending (or just-expired) signal gets user_status='taken' the moment a matching
    real position (same symbol incl. 1000x, same side) appears, with the REAL entry price/size.
  - auto-close: once that real position's size drops to zero, the signal is closed with the REAL
    USDT result (income history: REALIZED_PNL + COMMISSION + FUNDING_FEE since the real entry),
    not the bot's own price-based R estimate. A ~50% size drop is treated as a TP2-style partial.
  - manual: any open position that never matched a known signal is listed in /account and never
    touched by trades.py's stats.
Never changes the model, thresholds, SL/TP/48h math or the entry/skip button flow - a signal the
user takes/closes manually (via the buttons) is simply never touched by this module at all.

Polling each hourly cycle (sync()) is the authoritative source of truth. The user-data websocket
stream (start_user_stream) only triggers an earlier, debounced, out-of-cycle sync() call for
faster detection - a stream failure (or sync() itself failing) must never affect the signal loop;
the next hourly sync() always catches up regardless.

Known limitation: if the bot layer's own SL/TP3/48h exit fires in the SAME cycle a Binance-matched
position also happens to close, the bot layer's price-based close (already applied earlier in
run_cycle, before sync() runs) wins - sync() never overwrites a signal that isn't still 'taken'.
This only affects the rare case of both finishing within the same hourly window."""
import json
import html
import logging
import threading
import time
from datetime import datetime, timedelta

import binance_account
import config
import journal
import telegram
import trades

log = logging.getLogger('account_sync')

RECONNECT_DELAY_SECONDS = 5
MIN_STREAM_SYNC_INTERVAL_SECONDS = 3  # debounce: a burst of stream events triggers at most one sync()
PARTIAL_CLOSE_FRACTION = 0.6  # a position at or below 60% of its matched size counts as "~50% closed" (TP2-style)

_last_stream_sync = {'t': 0.0}


# ---- startup safety check: the live key must be read-only ----

def check_key_permissions():
    """AUDIT v3 / Layer 8: the live key is supposed to be read-only. Returns the list of risky
    permission names that are actually enabled (empty if the key is correctly read-only). Raises
    on failure to even check - callers decide how to handle that (bot.py logs it and warns, since
    'couldn't verify' is itself worth knowing about, but must never crash startup)."""
    restrictions = binance_account.api_restrictions()
    return [flag for flag in binance_account.RISKY_PERMISSION_FLAGS if restrictions.get(flag)]


def warn_if_live_key_is_not_read_only():
    """Called once at startup. Never raises - a failed check is logged and reported, not fatal."""
    if not binance_account.enabled():
        return
    try:
        risky = check_key_permissions()
    except Exception as e:
        log.warning('could not verify the live key is read-only: %s', e)
        telegram.send(f'⚠️ مقدرناش نتأكد إن مفتاح Binance الحقيقي read-only بس: {html.escape(str(e)[:200])}')
        return
    if risky:
        log.error('LIVE Binance key has non-read-only permissions enabled: %s', risky)
        telegram.send('🚨 <b>تحذير أمان</b>\nمفتاح Binance الحقيقي (phase 1) عنده صلاحيات أكتر من '
                      f'القراءة: {", ".join(risky)}\nراجعه فوراً على Binance وقفل أي صلاحية تداول/سحب.')


# ---- balance for sizing (feature 2) ----

def capture_entry_context(sig):
    """Snapshots the real account balance at the moment a trade becomes real/taken (button take,
    auto-take, or an execution-engine fill) - for the trade journal's account% calculation (see
    journal.py). Idempotent: a no-op if already captured for this signal (the first capture, at
    the moment it first becomes real, is the one that matters)."""
    if 'balance_at_entry' in sig:
        return
    bal, source = get_balance_for_sizing()
    sig['balance_at_entry'] = bal
    sig['balance_at_entry_source'] = source
    # QA #13: the % the SIZING actually used (execution stores it as risk_pct_sized) - not a second read of config.RISK_PCT that a /set_risk or a restart may have changed meanwhile
    sig['risk_pct_at_entry'] = sig.get('risk_pct_sized') or config.RISK_PCT    # later R->$ conversions use this


def get_balance_for_sizing():
    """(balance, source) for sizing the signal messages: the live Binance wallet balance when
    config.ACCOUNT_BALANCE_SOURCE == 'binance' (the default once both API keys are set) and the
    call succeeds, else the env ACCOUNT_BALANCE - the previous, always-available behavior."""
    if config.ACCOUNT_BALANCE_SOURCE == 'binance' and binance_account.enabled():
        try:
            return binance_account.balance()['wallet_balance'], 'binance'
        except Exception as e:
            log.warning('live balance fetch failed (%s) - falling back to env ACCOUNT_BALANCE', e)
    return config.ACCOUNT_BALANCE, 'env'


# ---- matching helpers ----

def _match_side(position_amt):
    return 'LONG' if position_amt > 0 else 'SHORT'


def _position_key(symbol, position_side):
    """AUDIT v3 / Layer 4: in Hedge Mode, Binance reports a LONG and a SHORT position on the SAME
    symbol as two separate rows from position_risk(). Keying tracking by bare symbol alone (the
    original implementation) collapses both rows into one dict entry - whichever side's row
    happens to overwrite the other in the dict comprehension silently vanishes from auto-take,
    auto-close and the manual-positions list, and a signal already matched to the vanished side
    never gets its real close recorded. The composite key keeps both sides independent."""
    return f'{symbol}|{position_side}'


def _migrate_matched_keys(matched, by_key):
    """One-time, in-place upgrade of an older st['binance_matched'] that still uses the pre-fix
    bare-symbol key format. A bare key for a position that's still open is rewritten to the new
    'SYMBOL|POSITION_SIDE' form using that position's real side, so the very next sync after this
    fix deploys doesn't mistake every already-matched signal for a closed one. A bare key whose
    position is already gone is left alone - sync()'s normal closure path below still matches and
    closes it under that same old key."""
    for old_key in [k for k in matched if '|' not in k]:
        candidates = [k for k in by_key if k.rsplit('|', 1)[0] == old_key]
        if len(candidates) == 1:
            matched[candidates[0]] = matched.pop(old_key)
        # 0 candidates: position already closed - handled by the normal path, under the old key.
        # >1 candidates: Hedge Mode was switched on with both sides already live against old,
        # ambiguous data - left as bare for now; it resolves itself once either side closes.


def _base_token(fsym):
    base = fsym[:-4] if fsym.endswith('USDT') else fsym
    for p in ('1000000', '1000'):
        if base.startswith(p):
            return base[len(p):]
    return base


def _candidate_signals(st, fsym, side):
    """Open signals eligible to be auto-matched to a live position on fsym/side: pending, or
    expired within ENTRY_WINDOW_HOURS + MATCH_WINDOW_EXTRA_HOURS of their own entry deadline (the
    user may have taken the real position slightly after the bot gave up waiting for a button
    press). Oldest signal_time first if more than one qualifies."""
    tokens = {fsym, _base_token(fsym)}
    now = trades.utcnow()
    grace = timedelta(hours=config.MATCH_WINDOW_EXTRA_HOURS)
    out = []
    for sig in st['open']:
        if sig.get('side') != side:
            continue
        cands = {c for c in (sig.get('futures'), sig.get('symbol'), sig.get('base')) if c}
        if not (cands & tokens):
            continue
        status = trades.status(sig)
        if status == 'pending':
            out.append(sig)
        elif status == 'expired':
            try:
                deadline = datetime.fromisoformat(sig['entry_deadline'])
            except Exception:
                continue
            if now - deadline <= grace:
                out.append(sig)
    return sorted(out, key=lambda s: s['signal_time'])


def _try_auto_take(st, pos):
    fsym = pos['symbol']
    side = _match_side(pos['position_amt'])
    cands = _candidate_signals(st, fsym, side)
    if not cands:
        return None
    sig = cands[0]
    sig['user_status'] = 'taken'
    sig['user_taken_at'] = trades.utcnow().isoformat()
    sig['real_entry_price'] = pos['entry_price']
    sig['real_qty'] = abs(pos['position_amt'])
    sig['real_leverage'] = pos.get('leverage')  # already in position_risk()'s own response - no extra API call
    capture_entry_context(sig)
    d = trades.display_decimals(sig)
    base_text = sig.get('message_text') or ''
    text = base_text + f"\n\n✅ اتسجلت تلقائياً من Binance — دخلت على {trades.fmt(pos['entry_price'], d)}"
    if telegram.edit_message(sig.get('message_id'), text, trades.close_keyboard(sig['id'])):
        sig['message_text'] = text
    log.info('auto-take: %s %s matched signal %s', fsym, side, sig['id'])
    return sig


def _check_partial_close(sig, pos):
    """A ~50% size drop (TP2-style partial) on a still-'taken', Binance-matched signal: note it,
    don't close the user layer."""
    if trades.status(sig) != 'taken' or sig.get('real_tp2_seen'):
        return
    real_qty = sig.get('real_qty')
    size_now = abs(pos['position_amt'])
    if not real_qty or size_now <= 0 or size_now > real_qty * PARTIAL_CLOSE_FRACTION:
        return
    sig['real_tp2_seen'] = True
    sig['real_qty'] = size_now
    base = sig.get('message_text') or ''
    text = base + '\n\n✅✅ Binance: الصفقة قفلت تقريباً نصها (TP2)'
    if telegram.edit_message(sig.get('message_id'), text, trades.close_keyboard(sig['id'])):
        sig['message_text'] = text


def _finish_binance_close(st, sig, fsym):
    """The matched position is gone from Binance (fully closed): close the user layer and try to
    pull the real USDT result via journal.resolve_close (pagination/window-aware, and retried
    later - journal.resolve_pending - if Binance's income hasn't posted yet). Only acts on a
    signal still 'taken' - a signal the user already closed manually (or that the bot layer's own
    SL/TP3/48h already auto-closed this same cycle) is left exactly as-is."""
    if trades.status(sig) != 'taken':
        return
    sig['user_status'] = 'closed'
    sig['user_exit_reason'] = 'binance'
    sig['user_exit_price'] = sig.get('last_known_close', sig['entry'])
    sig['user_closed_at'] = trades.utcnow().isoformat()
    sig.setdefault('real_pnl_usdt', None)  # always present, even if the match below is pending/fails
    try:
        journal.resolve_close(sig, 'real', fsym)
    except Exception as e:
        log.warning('journal real-pnl resolution failed for %s - closing without a real USDT figure yet: %s', fsym, e)
    real_pnl = sig.get('real_pnl_usdt')
    risk_usd = sig.get('balance_at_entry', config.ACCOUNT_BALANCE) * trades.risk_pct(sig) / 100
    sig['user_R'] = (real_pnl / risk_usd) if (real_pnl is not None and risk_usd) else \
        trades.user_close_r(sig, sig['user_exit_price'])
    base = sig.get('message_text') or ''
    pnl_txt = f"{real_pnl:+.2f}$" if real_pnl is not None else 'قيد التأكيد (هيتحدث لاحقاً)'
    text = base + f"\n\n🚪 قفلت على Binance (تلقائي) | الربح/الخسارة الحقيقي: {pnl_txt} | R≈{sig['user_R']:+.2f}"
    if telegram.edit_message(sig.get('message_id'), text, None):
        sig['message_text'] = text
    log.info('auto-close: %s real_pnl=%s real_R=%.2f', fsym, real_pnl, sig['user_R'])


def attribute_live_fill(st, sig, fsym, position_side='BOTH'):
    """Phase 3: called by execution.py the INSTANT its own live-execution engine opens a real
    position for `sig` - attributes it to this exact signal immediately and deterministically
    (the bot already knows precisely which signal caused this fill, via its own client-ID
    bookkeeping), instead of waiting for sync()'s next, necessarily heuristic pass
    (_try_auto_take picks the OLDEST pending signal on this symbol+side) to guess it - which
    could misattribute to a DIFFERENT pending signal sharing the same symbol+side, or leave the
    position sitting in manual_positions until the next cycle happens to run. Idempotent - a
    no-op if already attributed to this signal (a later sync() racing in, or this being called
    twice)."""
    key = _position_key(fsym, position_side)
    matched = st.setdefault('binance_matched', {})
    if matched.get(key) == sig['id'] and trades.status(sig) == 'taken':
        return
    sig['user_status'] = 'taken'
    sig['user_taken_at'] = sig.get('user_taken_at') or trades.utcnow().isoformat()
    sig['real_entry_price'] = sig.get('live_entry_price')
    sig['real_qty'] = sig.get('live_qty')
    matched[key] = sig['id']


def _live_engine_owned_symbols(st):
    """Every futures symbol currently owned by THIS process's own live execution engine - a
    signal with live_status 'entering' (order placed, not yet confirmed filled) or 'open' (a real
    position exists). sync() must NEVER guess at (auto-take, auto-close, or list as manual) a
    position on one of these symbols - execution.py's own attribute_live_fill is the sole,
    deterministic authority for them, called the instant it knows about a fill (see that
    function's docstring).

    This closes a real production race: attribute_live_fill runs OUTSIDE trades.LOCK, a few
    hundred ms to a few seconds after the entry order is confirmed filled (SL/TP placement
    happens first) - but Binance's user-data stream can push the fill's ORDER_TRADE_UPDATE event,
    and this process's background thread can react to it (handle_user_stream_event -> debounced
    sync()), before that call ever runs. Without this gate, sync()'s own heuristic matcher
    (_try_auto_take, keyed only on the USER layer's status, which is still 'pending' at that
    point even though the live engine already owns the symbol) can claim the position itself, or
    - if a stale read briefly disagrees with binance_matched - immediately "close" it at a
    provisional $0.00 while the real position is still open on Binance. Checking live_status
    (set to 'entering' BEFORE the entry order is even placed, well before any fill is possible)
    instead of user_status closes the window entirely: sync() does nothing for this symbol for as
    long as the live engine is entering or holding it, full stop.

    Scans BOTH st['open'] and st['closed'] via trades.symbol_claimed_by_engine - the bot layer's
    own candle-based close can land before the live engine's real position actually closes (see
    that function's own docstring), so a signal already moved to 'closed' can still legitimately
    own a real, still-open live position."""
    syms = {sig.get('futures') or sig.get('symbol') for sig in st['open'] + st['closed']}
    return {s for s in syms if s and trades.symbol_claimed_by_engine(st, s, 'live')}


def _repair_phantom_binance_closes(st, matched, by_key, owned):
    """Self-healing migration, called at the top of every sync() pass (under trades.LOCK, same as
    the rest of sync()'s mutations): a signal whose USER layer shows 'closed via Binance' (this
    module's own _finish_binance_close, from an OLDER deployment that predates the owned-symbol
    gate above) while its OWN live engine still reports the position entering/open is
    definitionally wrong - the real position was never actually gone, sync() just raced its own
    attribute_live_fill call and guessed wrong.

    Clears every user_*/journal field _finish_binance_close itself had set, and sets user_status
    to 'bot_live' - NEVER 'taken'. 'taken' would reopen this as a user-layer MANUAL trade, which
    then gets double-counted the moment the live engine later closes it for real: once under 🤖
    (the engine's own live_realized_pnl_usdt/live_realized_R) and a second time under 👤 يدوي,
    because 'taken' is exactly the status _finish_binance_close itself waits for to fire again.
    'bot_live' is a neutral, non-'taken' marker meaning "this position is executed and owned by
    the live engine - the user layer must never claim it as its own open OR closed trade" (see
    trades.py's user_status enum comment). Every status(sig)=='taken' check in this codebase
    (auto-take candidacy, /status's taken section, user_stats_text, real_open_count, the
    close-button flow, and _finish_binance_close's own guard) therefore permanently leaves this
    signal alone - it only ever shows up via live_status, in the engine's own 🤖 views.

    Deliberately does NOT re-establish a binance_matched link either - matched/manual_positions
    are the owned-symbol gate's business now (it already excludes this symbol from both
    regardless of binance_matched's contents), not this signal's.

    Never touches any live_*/exec_* field - those were never wrong. Sends one Telegram alert per
    repair so a past occurrence of this bug is visible, not silently patched over."""
    for sig in st['open']:
        if sig.get('user_status') != 'closed' or sig.get('user_exit_reason') != 'binance':
            continue
        fsym = sig.get('futures') or sig.get('symbol')
        if fsym not in owned:
            continue
        for field in ('user_exit_reason', 'user_exit_price', 'user_closed_at', 'real_pnl_usdt', 'user_R'):
            sig.pop(field, None)
        sig['user_status'] = 'bot_live'
        log.warning('%s: reverted a phantom Binance-close on signal %s - the live engine still '
                    'owns this position (live_status=%s); the user layer no longer claims it at '
                    'all', fsym, sig['id'], sig.get('live_status'))
        telegram.send(f"⚠️ {fsym}: اتصحح خطأ قديم - الصفقة كانت باينة 'مقفولة' غلط وهي لسه شغالة فعلياً "
                      f"على الحساب الحقيقي كصفقة بوت. مش هتتابع تاني كصفقة يدوية.")


def real_open_count(st):
    """Total REAL concurrent exposure right now: bot-tracked taken signals (whether taken via the
    Telegram button or auto-detected here from a real Binance position) PLUS real positions never
    matched to any signal at all (manual_positions - the user trades manually on Binance too, and
    phase-1 sync auto-detects those). This is the number MAX_OPEN is actually meant to describe -
    not just the bot's own button-driven count. Caller must already hold trades.LOCK (or be in a
    context where that's not needed, e.g. a fresh st dict in a test) - this never locks itself, to
    stay safe to call from inside sync()'s own `with trades.LOCK:` block."""
    taken_open = sum(1 for o in st['open'] if trades.status(o) == 'taken')
    manual = len(st.get('manual_positions') or [])
    return taken_open + manual


def maybe_warn_real_open_exceeds_max_open(st):
    """Call right after a take completes (button or auto-detected) - never blocks or rejects the
    take itself (MAX_OPEN isn't hard-enforced in phase 1: the user trades manually too, so a
    rejection here wouldn't actually prevent anything real), just alerts once per take-event if
    the result is over the advertised cap."""
    n = real_open_count(st)
    if n > config.MAX_OPEN:
        telegram.send(f'⚠️ دلوقتي {n} صفقات مفتوحة، أكتر من الحد ({config.MAX_OPEN}).')


def sync(st):
    """One full reconciliation pass. Never raises - every external call is wrapped so a Binance/
    network failure here can never affect the signal loop (callers also wrap this call in their
    own try/except, belt-and-suspenders). A no-op if the feature isn't configured."""
    if not binance_account.enabled():
        return
    try:
        positions = binance_account.position_risk()
    except Exception as e:
        log.warning('position_risk fetch failed - skipping this sync: %s', e)
        return
    by_key = {_position_key(p['symbol'], p['position_side']): p for p in positions}
    with trades.LOCK:
        matched = st.setdefault('binance_matched', {})
        _migrate_matched_keys(matched, by_key)
        owned = _live_engine_owned_symbols(st)
        _repair_phantom_binance_closes(st, matched, by_key, owned)
        for key in list(matched.keys()):
            if key in by_key:
                continue
            if key.split('|', 1)[0] in owned:
                continue  # still entering/open on the live engine - not sync()'s call yet
            sig_id = matched.pop(key)
            sig = next((s for s in st['open'] if s.get('id') == sig_id), None)
            if sig is not None:
                _finish_binance_close(st, sig, key.split('|', 1)[0])
        any_new_take = False
        for key, pos in by_key.items():
            if pos['symbol'] in owned:
                continue  # the live engine already owns (or is about to own) this position -
                          # attribute_live_fill is the sole authority for it, never sync()'s guess
            sig_id = matched.get(key)
            sig = next((s for s in st['open'] if s.get('id') == sig_id), None) if sig_id else None
            if sig is None:
                sig = _try_auto_take(st, pos)
                if sig is not None:
                    matched[key] = sig['id']
                    any_new_take = True
            if sig is not None:
                _check_partial_close(sig, pos)
        st['manual_positions'] = [p for key, p in by_key.items()
                                   if key not in matched and p['symbol'] not in owned]
        # /account's own "🤖 صفقات البوت" section (feature request after the XPLUSDT incident):
        # the live engine's real positions are deliberately excluded from manual_positions/
        # matched above (the owned-symbol gate), so without this they'd be entirely invisible to
        # /account - not listed as compatible, not listed as manual, just gone. This is the same
        # position_risk() snapshot already fetched this pass, filtered the other way around.
        st['live_bot_positions'] = [p for key, p in by_key.items() if p['symbol'] in owned]
        try:
            st['dual_side_position'] = binance_account.position_mode()
        except Exception as e:
            log.warning('position_mode fetch failed: %s', e)
        # manual_positions must be set (just above) before this check - real_open_count needs it
        if any_new_take:
            maybe_warn_real_open_exceeds_max_open(st)


# ---- /account command text (feature 1) ----

def side_label(p):
    """LONG / SHORT for a position row. One-way mode reports position_side BOTH, which says nothing: the sign of the amount does (hedge mode already says LONG / SHORT)."""
    ps = p.get('position_side')
    if ps in ('LONG', 'SHORT'):
        return ps
    return 'LONG' if (p.get('position_amt') or 0) > 0 else 'SHORT'


def account_text(st):
    if not binance_account.enabled():
        return '👤 <b>الحساب</b>\nمفيش مفاتيح Binance متظبطة - الميزة دي متوقفة.'
    bal, bal_err = None, None
    try:
        bal = binance_account.balance()
    except Exception as e:
        bal_err = str(e)[:200]
    with trades.LOCK:
        mode = st.get('dual_side_position')
        matched = dict(st.get('binance_matched') or {})
        manual = list(st.get('manual_positions') or [])
        bot_positions = list(st.get('live_bot_positions') or [])
        open_by_id = {s['id']: s for s in st['open']}

    lines = ['👤 <b>الحساب (Binance Futures)</b>']
    if bal:
        # A7: /fapi/v3/balance's crossUnPnl covers CROSS-margin positions only - the bot trades ISOLATED, so it read +0.00$ while a position showed +1.22$. The whole-account figure is the sum
        # over the real position rows (isolated + cross). If those cannot be read, crossUnPnl is shown and labelled as the cross-only figure it is.
        try:
            upnl_txt = f"{sum(r['unrealized_pnl'] for r in binance_account.position_risk()):+,.2f}$"
        except Exception as e:  # noqa: BLE001
            log.warning('/account: position rows unavailable for the unrealised PnL (%s)', e.__class__.__name__)
            upnl_txt = f"{bal['unrealized_pnl']:+,.2f}$ (cross فقط - المعزول مش محسوب)"
        lines.append(f"الرصيد: {bal['wallet_balance']:,.2f}$ | المتاح: {bal['available_balance']:,.2f}$ | "
                     f"PnL غير محقق (الحساب كله): {upnl_txt}")
    else:
        lines.append(f'⚠️ فشل جلب الرصيد: {bal_err}')
    if mode is not None:
        lines.append(f"وضع المراكز: {'Hedge (ثنائي)' if mode else 'One-way'}")

    lines.append('')
    if bot_positions:
        lines.append(f'🤖 <b>صفقات البوت</b> ({len(bot_positions)})')
        for p in bot_positions:
            lines.append(f"• {p['symbol']} {side_label(p)} | qty {trades.plain(abs(p['position_amt']))} | "
                         f"دخول {trades.plain(p['entry_price'])} | PnL {p['unrealized_pnl']:+,.2f}$")
    else:
        lines.append('🤖 مفيش صفقات بوت حقيقية مفتوحة.')

    lines.append('')
    if matched:
        lines.append(f'✅ <b>صفقات متوافقة مع إشارات البوت</b> ({len(matched)})')
        for key, sig_id in matched.items():
            fsym = key.split('|', 1)[0]  # key is 'SYMBOL|POSITION_SIDE' (or a bare symbol, pre-migration)
            sig = open_by_id.get(sig_id)
            if sig:
                lines.append(f"• {fsym} {sig['side']} | دخول {trades.plain(sig.get('real_entry_price', sig['entry']))}")
    else:
        lines.append('✅ مفيش صفقات متوافقة دلوقتي.')

    lines.append('')
    if manual:
        lines.append(f'🔶 <b>صفقات يدوية (مش من البوت)</b> ({len(manual)})')
        for p in manual:
            lines.append(f"• {p['symbol']} {side_label(p)} | دخول {trades.plain(p['entry_price'])} | "
                         f"PnL {p['unrealized_pnl']:+,.2f}$")
    else:
        lines.append('🔶 مفيش صفقات يدوية مفتوحة.')
    return '\n'.join(lines)


# ---- real-time user-data stream (feature 7) ----

def handle_user_stream_event(st, msg):
    """One raw user-data-stream websocket text message. Never raises. The payload itself isn't
    parsed any further - any ACCOUNT_UPDATE/ORDER_TRADE_UPDATE event just triggers an out-of-cycle
    sync() (debounced), which always re-fetches the authoritative REST snapshot, so a partial/
    garbled event can't cause bad state - only a missed fast-path (the next hourly sync() always
    catches up)."""
    try:
        d = json.loads(msg)
    except Exception:
        return
    if d.get('e') not in ('ACCOUNT_UPDATE', 'ORDER_TRADE_UPDATE'):
        return
    now = time.time()
    if now - _last_stream_sync['t'] < MIN_STREAM_SYNC_INTERVAL_SECONDS:
        return
    _last_stream_sync['t'] = now
    try:
        sync(st)
    except Exception as e:
        log.warning('stream-triggered sync failed: %s', e)


def _user_stream_loop(st):
    while True:
        try:
            key = binance_account.listen_key_start()
        except Exception as e:
            log.warning('could not start user data stream listenKey: %s', e)
            time.sleep(RECONNECT_DELAY_SECONDS * 6)
            continue
        stop = threading.Event()

        def keepalive_loop():
            while not stop.wait(config.USER_STREAM_KEEPALIVE_MINUTES * 60):
                try:
                    binance_account.listen_key_keepalive()
                except Exception as e:
                    log.warning('listenKey keepalive failed: %s', e)
        threading.Thread(target=keepalive_loop, daemon=True).start()
        try:
            import websocket
            # New per-category gateway (migration notice 2026-10-30): the legacy
            # wss://fstream.binance.com/ws/<listenKey> form was decommissioned 2026-04-23.
            url = f'{config.BINANCE_FUTURES_WS_BASE}/private/ws?listenKey={key}&events=ORDER_TRADE_UPDATE/ACCOUNT_UPDATE'
            ws = websocket.WebSocketApp(
                url,
                on_message=lambda ws, msg: handle_user_stream_event(st, msg),
                on_error=lambda ws, err: log.warning('user data stream error: %s', err),
                on_open=lambda ws: log.info('user data stream connected'))
            ws.run_forever(ping_interval=180, ping_timeout=10)
        except Exception as e:
            log.warning('user data stream loop failed: %s', e)
        finally:
            stop.set()
        time.sleep(RECONNECT_DELAY_SECONDS)


def start_user_stream(st):
    """Starts the background auto-reconnecting user-data-stream thread. A total failure to even
    start it must never take down the bot - the hourly sync() poll remains the source of truth
    regardless of whether this stream ever connects."""
    if not binance_account.enabled():
        return
    try:
        threading.Thread(target=_user_stream_loop, args=(st,), daemon=True).start()
    except Exception as e:
        log.warning('could not start user data stream thread: %s', e)
