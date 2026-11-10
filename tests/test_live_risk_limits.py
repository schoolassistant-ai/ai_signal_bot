"""Phase 3 batch 5: MAX_OPEN_LIVE hard-enforced (bot + manual), skip a symbol with an existing
manual position, the daily-loss/equity-stop/rolling-avg-R risk limits, and the account_sync
attribution fix that lets MAX_OPEN_LIVE count correctly in the first place."""
from datetime import timedelta

import pytest

import account_sync
import binance_live_execution as live_be
import bot
import config
import execution
import trades
from test_mode import _capture_telegram, _enable_live_gate
from test_production_bugs import _ohlc_series, _patch_universe_and_model, cq


def _signal(symbol='PEPEUSDT', entry=100.0):
    t0 = trades.utcnow() - timedelta(minutes=30)
    sig = trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t0, entry, 2.0, 0.5, symbol)
    return sig


def _advancing_clock(monkeypatch):
    """A fake trades.utcnow() that ticks forward by 1s on every call - needed wherever a test
    exercises live_adjust_baseline_for_transfers more than once, since the real clock can easily
    return the same millisecond twice in a row at test speed, which its 'no forward progress'
    guard (correctly) treats as nothing to do."""
    state = {'t': trades.utcnow()}

    def _now():
        state['t'] = state['t'] + timedelta(seconds=1)
        return state['t']

    monkeypatch.setattr(trades, 'utcnow', _now)


# ---------------- account_sync.attribute_live_fill ----------------

def test_attribute_live_fill_marks_taken_and_copies_fill_details():
    st = {'open': [], 'closed': []}
    sig = _signal()
    sig['live_entry_price'] = 101.5
    sig['live_qty'] = 3.0
    account_sync.attribute_live_fill(st, sig, 'PEPEUSDT')
    assert trades.status(sig) == 'taken'
    assert sig['real_entry_price'] == 101.5
    assert sig['real_qty'] == 3.0
    assert st['binance_matched']['PEPEUSDT|BOTH'] == sig['id']


def test_attribute_live_fill_is_idempotent():
    st = {'open': [], 'closed': []}
    sig = _signal()
    sig['live_entry_price'] = 101.5
    sig['live_qty'] = 3.0
    account_sync.attribute_live_fill(st, sig, 'PEPEUSDT')
    taken_at_1 = sig['user_taken_at']
    account_sync.attribute_live_fill(st, sig, 'PEPEUSDT')
    assert sig['user_taken_at'] == taken_at_1  # not re-stamped


def test_a_bot_live_fill_is_never_left_as_a_manual_position(monkeypatch):
    """The exact scenario batch 5/6 exists to prevent: two pending signals share a symbol+side,
    the bot's AUTO mode fills one of them - sync()'s own generic (oldest-first) matching must
    not get the chance to guess wrong, because attribution already happened synchronously."""
    older = _signal('PEPEUSDT')
    newer = dict(older)
    newer['id'] = older['id'] + '-2'
    newer['signal_time'] = (trades.utcnow()).isoformat()  # newer than `older`
    st = {'open': [older, newer], 'closed': []}

    # The bot's live engine fills `newer` specifically (not `older`).
    newer['live_entry_price'] = 101.0
    newer['live_qty'] = 2.0
    account_sync.attribute_live_fill(st, newer, 'PEPEUSDT')

    monkeypatch.setattr(account_sync.binance_account, 'enabled', lambda: True)
    monkeypatch.setattr(account_sync.binance_account, 'position_risk', lambda: [
        {'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': 2.0, 'entry_price': 101.0,
         'mark_price': 101.0, 'liquidation_price': 90.0, 'leverage': 10, 'marginType': 'isolated',
         'unRealizedProfit': 0.0, 'updateTime': 1}])
    monkeypatch.setattr(account_sync.binance_account, 'position_mode', lambda: False)
    account_sync.sync(st)

    assert trades.status(newer) == 'taken'
    assert trades.status(older) == 'pending'  # NOT wrongly matched
    assert st['manual_positions'] == []  # NOT misread as manual either


# ---------------- MAX_OPEN_LIVE hard enforcement (bot + manual) ----------------

def test_max_open_live_counts_manual_positions_too():
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}, {'symbol': 'BBBUSDT'}]}
    sig = _signal('PEPEUSDT')
    st['open'].append(sig)
    assert account_sync.real_open_count(st) == 2  # the two manual positions; sig is still pending
    assert execution._LIVE_CTX.open_count_fn(st, execution._LIVE_CTX) == 2


def test_within_limits_blocks_a_new_live_entry_once_max_open_live_is_reached(monkeypatch):
    """Real gap: this skip used to be log-only - DOGE/LINK/TRX/ARB/XLM/TAO/ADA all silently
    disappeared on 2026-11-01 once MAX_OPEN was reached, with no Telegram line at all telling
    the user why. Now sends exactly one short skip line."""
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 2)
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}, {'symbol': 'BBBUSDT'}]}
    sig = _signal('PEPEUSDT')
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    ok = execution._within_limits(st, sig, execution._LIVE_CTX)

    assert ok is False
    assert sig['live_status'] == 'skipped_limit'
    assert len(sent) == 1
    assert 'PEPEUSDT' in sent[0] and 'اتساب' in sent[0] and '2' in sent[0]


def test_within_limits_allows_entry_when_under_max_open_live(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 5)
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}]}
    sig = _signal('PEPEUSDT')
    assert execution._within_limits(st, sig, execution._LIVE_CTX) is True


# ---------------- MAX_OPEN_LIVE must also count 'entering' positions, not just 'open'/'taken' ----------------
#
# Real-money regression: account_sync.real_open_count alone only sees a position once it is
# EITHER user_status=='taken' (set by attribute_live_fill the instant a live fill is confirmed)
# OR a manual_positions entry phase-1 sync detected. A signal whose entry order has been placed
# and may have genuinely filled for real, but whose status hasn't yet advanced past 'entering'
# (a timeout, a crash, a race between the fill and this module's own bookkeeping), is invisible
# to BOTH of those - letting one more live entry slip through underneath the cap and the real
# exchange end up over MAX_OPEN_LIVE (observed: 6 open positions against a cap of 5) even though
# every individual check reported being under it. execution._live_exposure_count closes this by
# ALSO counting 'entering', unioned (never double-counted) with the existing bot+manual count.

def test_live_exposure_count_includes_a_position_stuck_entering():
    stuck = _signal('AAAUSDT')
    stuck['live_status'] = 'entering'
    st = {'open': [stuck], 'closed': [], 'manual_positions': []}
    assert account_sync.real_open_count(st) == 0  # the undercount this fix closes
    assert execution._LIVE_CTX.open_count_fn(st, execution._LIVE_CTX) == 1


def test_live_exposure_count_never_double_counts_a_signal_thats_both_open_and_taken():
    sig = _signal('AAAUSDT')
    sig['live_status'] = 'open'
    sig['user_status'] = 'taken'  # attribute_live_fill already ran, same real position
    st = {'open': [sig], 'closed': [], 'manual_positions': []}
    assert execution._LIVE_CTX.open_count_fn(st, execution._LIVE_CTX) == 1  # not 2


def test_live_exposure_count_counts_a_repaired_bot_live_signal_exactly_once():
    """account_sync's phantom-close repair sets user_status='bot_live', never 'taken' - confirms
    MAX_OPEN_LIVE's own count (via live_status alone) is unaffected by that choice and still
    counts the position exactly once, not zero (user_status isn't 'taken') and not twice."""
    sig = _signal('XPLUSDT')
    sig['live_status'] = 'open'
    sig['user_status'] = 'bot_live'
    st = {'open': [sig], 'closed': [], 'manual_positions': []}
    assert execution._LIVE_CTX.open_count_fn(st, execution._LIVE_CTX) == 1


def test_live_exposure_count_still_counts_manual_positions_and_taken_signals():
    sig = _signal('PEPEUSDT')  # still pending, no live_status at all
    sig['user_status'] = 'taken'
    st = {'open': [sig], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}]}
    assert execution._LIVE_CTX.open_count_fn(st, execution._LIVE_CTX) == 2


def test_within_limits_blocks_a_new_entry_when_a_stuck_entering_position_fills_the_cap(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 1)
    stuck = _signal('AAAUSDT')
    stuck['live_status'] = 'entering'
    st = {'open': [stuck], 'closed': [], 'manual_positions': []}
    new_sig = _signal('PEPEUSDT')
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    ok = execution._within_limits(st, new_sig, execution._LIVE_CTX)

    assert ok is False
    assert new_sig['live_status'] == 'skipped_limit'


def test_concurrent_signals_in_the_same_cycle_never_exceed_max_open_live(monkeypatch):
    """Regression for the observed '6 > 5' violation: simulates bot.py's own candidate loop
    processing several signals in a row within ONE cycle (sequentially, all under trades.LOCK,
    exactly as bot.py does) where the first signal's entry gets stuck at live_status='entering'
    (a real position may already exist behind it) before a second candidate in the SAME loop is
    checked. Before this fix, that stuck position was invisible to the gate; after it, the
    second signal is correctly blocked rather than letting the exchange go over the cap."""
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 1)
    st = {'open': [], 'closed': [], 'manual_positions': []}
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    sig1 = _signal('AAAUSDT')
    st['open'].append(sig1)
    assert execution._within_limits(st, sig1, execution._LIVE_CTX) is True
    sig1['live_status'] = 'entering'  # entry placed; real fill confirmation still pending/stuck

    sig2 = _signal('BBBUSDT')
    st['open'].append(sig2)
    ok = execution._within_limits(st, sig2, execution._LIVE_CTX)

    assert ok is False
    assert sig2['live_status'] == 'skipped_limit'


# ---------------- skip a symbol with an existing manual position ----------------

def test_execute_entry_skips_a_symbol_that_already_has_a_manual_position():
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'PEPEUSDT'}]}
    sig = _signal('PEPEUSDT')
    execution._execute_entry(st, sig, ctx=execution._LIVE_CTX)
    assert sig['live_status'] == 'skipped_manual_position'


def test_testnet_entry_is_unaffected_by_manual_positions(monkeypatch):
    """ctx.skip_if_manual_position is False for testnet - manual_positions is a live-account-only
    concept and must never affect the (separate) testnet exchange."""
    import binance_execution as be
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'PEPEUSDT'}]}
    sig = _signal('PEPEUSDT')
    execution._execute_entry(st, sig)  # default ctx = testnet
    assert sig.get('exec_status') != 'skipped_manual_position'


# ---------------- daily loss limit ----------------

def _closed_live_trade(symbol, realized_R, closed_at=None):
    sig = _signal(symbol)
    sig['live_status'] = 'closed'
    sig['live_realized_R'] = realized_R
    sig['live_closed_at'] = (closed_at or trades.utcnow()).isoformat()
    return sig


def test_daily_loss_blocked_once_limit_is_exceeded(monkeypatch):
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    st = {'open': [], 'closed': [_closed_live_trade('AAAUSDT', -2.0), _closed_live_trade('BBBUSDT', -1.5)]}
    blocked, reason = execution.live_daily_loss_blocked(st)
    assert blocked is True and 'خسارة اليوم' in reason


def test_daily_loss_not_blocked_under_the_limit(monkeypatch):
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    st = {'open': [], 'closed': [_closed_live_trade('AAAUSDT', -1.0)]}
    blocked, reason = execution.live_daily_loss_blocked(st)
    assert blocked is False


def test_daily_loss_only_counts_todays_trades(monkeypatch):
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    yesterday = trades.utcnow() - timedelta(days=1)
    st = {'open': [], 'closed': [_closed_live_trade('AAAUSDT', -10.0, closed_at=yesterday)]}
    blocked, reason = execution.live_daily_loss_blocked(st)
    assert blocked is False  # the big loss was yesterday, not today


def test_new_live_entry_is_skipped_once_daily_loss_limit_is_hit(monkeypatch):
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 1.0)
    st = {'open': [], 'closed': [_closed_live_trade('AAAUSDT', -2.0)]}
    sig = _signal('PEPEUSDT')
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    ok = execution._within_limits(st, sig, execution._LIVE_CTX)

    assert ok is False
    assert sig['live_status'] == 'skipped_daily_loss_limit'
    assert len(sent) == 1 and 'PEPEUSDT' in sent[0] and 'اتساب' in sent[0]


# ---------------- equity stop ----------------

def test_live_risk_check_forces_manual_when_equity_drops_below_the_stop(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 267.0)
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 200.0, 'unrealized_pnl': 0.0})
    st = {'open': [], 'closed': []}
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is True
    assert 'حد التوقف' in risk['force_manual_reason']


def test_live_risk_check_does_not_force_manual_above_the_stop(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 267.0)
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 267.0, 'unrealized_pnl': 0.0})
    st = {'open': [], 'closed': []}
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is False


# ---------------- rolling avg R ----------------

def test_live_risk_check_forces_manual_on_a_bad_rolling_average(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_ROLLING_WINDOW_TRADES', 3)
    monkeypatch.setattr(config, 'LIVE_ROLLING_AVG_R_THRESHOLD', -0.10)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 267.0, 'unrealized_pnl': 0.0})
    st = {'open': [], 'closed': [_closed_live_trade('A', -1.0), _closed_live_trade('B', -1.0),
                                 _closed_live_trade('C', -1.0)]}
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is True
    assert 'متوسط آخر' in risk['force_manual_reason']


def test_rolling_avg_r_is_none_with_too_few_trades(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_ROLLING_WINDOW_TRADES', 100)
    st = {'open': [], 'closed': [_closed_live_trade('A', -1.0)]}
    assert execution.live_rolling_avg_R(st) is None


# ---------------- equity baseline: auto-snapshot, env override, transfer adjustment ----------------

def test_live_equity_baseline_is_none_when_nothing_has_been_snapshotted_yet(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    st = {'open': [], 'closed': []}
    assert execution.live_equity_baseline(st) is None


def test_live_risk_check_skips_the_equity_stop_entirely_when_no_baseline_exists(monkeypatch):
    """Rather than measuring against a meaningless placeholder, the equity-stop check is simply
    skipped until a baseline exists (env override or the first CONFIRM/AUTO auto-snapshot) - a
    near-zero balance must NOT force MANUAL in that state."""
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 0.01, 'unrealized_pnl': 0.0})
    st = {'open': [], 'closed': []}
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is False


def test_env_override_always_wins_over_any_stored_auto_snapshot(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 500.0)
    st = {'open': [], 'closed': [], 'live_equity_baseline': 999.0}  # must be ignored
    assert execution.live_equity_baseline(st) == 500.0


def test_live_snapshot_equity_baseline_fetches_real_balance_and_records_source(monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 5.0})
    st = {'open': [], 'closed': []}
    baseline = execution.live_snapshot_equity_baseline(st, source='auto')
    assert baseline == 305.0
    assert st['live_equity_baseline'] == 305.0
    assert st['live_equity_baseline_source'] == 'auto'
    assert isinstance(st['live_equity_baseline_set_at_ms'], int)


def test_live_snapshot_equity_baseline_propagates_a_balance_fetch_failure(monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: (_ for _ in ()).throw(RuntimeError('network down')))
    st = {'open': [], 'closed': []}
    with pytest.raises(RuntimeError):
        execution.live_snapshot_equity_baseline(st)
    assert 'live_equity_baseline' not in st  # must not leave a half-set baseline behind


def test_live_equity_baseline_uses_the_auto_snapshot_once_taken(monkeypatch):
    _advancing_clock(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(live_be, 'income_paginated', lambda **k: [])
    st = {'open': [], 'closed': []}
    execution.live_snapshot_equity_baseline(st, source='auto')
    assert execution.live_equity_baseline(st) == st['live_equity_baseline']


def test_a_deposit_transfer_raises_the_baseline_so_it_is_not_counted_as_profit(monkeypatch):
    """A $100 deposit into the futures wallet raises both current equity AND the baseline by
    $100 - net zero effect on the equity-stop check, exactly as it should be (depositing more
    money is not trading profit)."""
    _advancing_clock(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    execution.live_snapshot_equity_baseline(st, source='auto')
    assert st['live_equity_baseline'] == 300.0

    # A $100 deposit happens, taking real equity to 400 - and Binance records it as a +100
    # TRANSFER income row.
    monkeypatch.setattr(live_be, 'income_paginated',
                        lambda **k: [{'incomeType': 'TRANSFER', 'income': '100.0', 'time': 1, 'tranId': 1}])
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 400.0, 'unrealized_pnl': 0.0})

    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is False  # must NOT look like it crossed the stop
    assert st['live_equity_baseline'] == 400.0  # baseline moved with the deposit


def test_a_withdrawal_transfer_lowers_the_baseline_so_it_is_not_counted_as_a_loss(monkeypatch):
    """A $100 withdrawal out of the futures wallet lowers both current equity AND the baseline
    by $100 - net zero effect on the equity-stop check (withdrawing your own money is not a
    trading loss), unlike a genuine drawdown of the same size."""
    _advancing_clock(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    execution.live_snapshot_equity_baseline(st, source='auto')

    # A $100 withdrawal happens, taking real equity to 200 - recorded as a -100 TRANSFER row.
    monkeypatch.setattr(live_be, 'income_paginated',
                        lambda **k: [{'incomeType': 'TRANSFER', 'income': '-100.0', 'time': 1, 'tranId': 1}])
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 200.0, 'unrealized_pnl': 0.0})

    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is False  # must NOT look like a $100 trading loss
    assert st['live_equity_baseline'] == 200.0  # baseline moved down with the withdrawal


def test_a_genuine_drawdown_still_forces_manual_after_a_baseline_adjusting_deposit(monkeypatch):
    """Make sure the transfer adjustment doesn't accidentally defeat the equity-stop check
    altogether: a deposit shifts the baseline, but a REAL subsequent loss past the (now higher)
    floor must still force MANUAL."""
    _advancing_clock(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    execution.live_snapshot_equity_baseline(st, source='auto')  # baseline = 300, floor = 255

    monkeypatch.setattr(live_be, 'income_paginated',
                        lambda **k: [{'incomeType': 'TRANSFER', 'income': '100.0', 'time': 1, 'tranId': 1}])
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 400.0, 'unrealized_pnl': 0.0})
    execution.live_risk_check(st)  # folds in the deposit: baseline now 400, floor 340

    # Now a real trading loss, no further transfers.
    monkeypatch.setattr(live_be, 'income_paginated', lambda **k: [])
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is True
    assert st['live_equity_baseline'] == 400.0  # unaffected by this second, transfer-less check


def test_transfer_adjustment_is_idempotent_within_the_same_cycle(monkeypatch):
    """Calling live_equity_baseline twice (e.g. once from /mode, once from live_risk_check in the
    same instant) must not fold the same TRANSFER row in twice - the cursor only advances past
    rows it has already applied."""
    _advancing_clock(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    execution.live_snapshot_equity_baseline(st, source='auto')

    calls = []

    def fake_income(**k):
        calls.append(k)
        return [{'incomeType': 'TRANSFER', 'income': '50.0', 'time': 1, 'tranId': 1}] if len(calls) == 1 else []

    monkeypatch.setattr(live_be, 'income_paginated', fake_income)
    execution.live_equity_baseline(st)
    execution.live_equity_baseline(st)
    assert st['live_equity_baseline'] == 350.0  # the +50 row applied exactly once


def test_transfer_adjustment_ignores_non_transfer_income_rows(monkeypatch):
    """REALIZED_PNL/COMMISSION/FUNDING_FEE rows are trading P&L, not wallet transfers - they must
    never move the baseline (that would double-count them against the equity-stop math, which
    already measures raw wallet+unrealized-pnl equity against this baseline)."""
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    execution.live_snapshot_equity_baseline(st, source='auto')
    monkeypatch.setattr(live_be, 'income_paginated',
                        lambda **k: [{'incomeType': 'REALIZED_PNL', 'income': '-20.0', 'time': 1, 'tranId': 1}])
    execution.live_equity_baseline(st)
    assert st['live_equity_baseline'] == 300.0


def test_transfer_adjustment_is_a_no_op_before_any_baseline_exists(monkeypatch):
    st = {'open': [], 'closed': []}
    assert execution.live_adjust_baseline_for_transfers(st) == 0.0
    assert 'live_equity_baseline' not in st


# ---------------- /mode and /reset_baseline: auto-snapshot + manual re-snapshot ----------------

def test_mode_text_shows_baseline_is_not_set_yet_before_the_first_switch():
    assert 'لسه متحددتش' in bot._mode_status_text()


def test_switching_to_auto_for_the_first_time_auto_snapshots_the_baseline(monkeypatch):
    _enable_live_gate(monkeypatch, balance={'wallet_balance': 321.0, 'unrealized_pnl': 4.0})
    bot.STATE['mode'] = 'MANUAL'
    _, edited, _ = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'AUTO'
    assert bot.STATE['live_equity_baseline'] == 325.0
    assert bot.STATE['live_equity_baseline_source'] == 'auto'
    assert '325.00' in edited[-1][0]


def test_a_second_switch_does_not_re_snapshot_an_existing_baseline(monkeypatch):
    _enable_live_gate(monkeypatch, balance={'wallet_balance': 100.0, 'unrealized_pnl': 0.0})
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['live_equity_baseline'] == 100.0

    bot.STATE['mode'] = 'MANUAL'
    # The balance changed since - if this switch re-snapshotted, the baseline would become 999.
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 999.0, 'unrealized_pnl': 0.0})
    bot.handle_callback(cq('CONFIRM', 'mode_confirm'))
    assert bot.STATE['mode'] == 'CONFIRM'
    assert bot.STATE['live_equity_baseline'] == 100.0  # untouched


def test_first_switch_is_blocked_if_the_baseline_snapshot_fails(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(live_be, 'balance', lambda: (_ for _ in ()).throw(RuntimeError('network down')))
    bot.STATE['mode'] = 'MANUAL'
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'MANUAL'  # the switch itself must not go through either
    assert 'live_equity_baseline' not in bot.STATE
    assert any(t is True for _, t in answered)  # show_alert=True toast


def test_first_switch_skips_the_auto_snapshot_when_live_start_equity_is_set(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 500.0)
    calls = []
    monkeypatch.setattr(live_be, 'balance', lambda: calls.append(1) or {'wallet_balance': 1.0, 'unrealized_pnl': 0.0})
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'AUTO'
    assert calls == []  # never snapshotted - the env override is used as-is
    assert 'live_equity_baseline' not in bot.STATE


def test_mode_text_shows_the_resolved_baseline_and_floor(monkeypatch):
    _enable_live_gate(monkeypatch, balance={'wallet_balance': 200.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 15.0)
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    text = bot._mode_status_text()
    assert '200.00' in text
    assert '170.00' in text  # 200 * (1 - 0.15)
    assert 'تلقائي من الحساب' in text


def test_reset_baseline_refused_when_live_trading_disabled(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/reset_baseline', 'chat': {'id': '555'}})
    assert len(sent) == 1 and 'متوقف' in sent[0][0]


def test_reset_baseline_refused_when_env_override_is_set(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 500.0)
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/reset_baseline', 'chat': {'id': '555'}})
    assert len(sent) == 1 and 'LIVE_START_EQUITY' in sent[0][0]


def test_reset_baseline_two_step_confirm_resnapshots(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['live_equity_baseline'] = 100.0
    bot.STATE['live_equity_baseline_source'] = 'auto'
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 250.0, 'unrealized_pnl': 0.0})
    sent, edited, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/reset_baseline', 'chat': {'id': '555'}})
    assert len(sent) == 1
    bot.handle_callback(cq('yes', 'reset_baseline_confirm'))
    assert bot.STATE['live_equity_baseline'] == 250.0
    assert bot.STATE['live_equity_baseline_source'] == 'manual_reset'
    assert '250.00' in edited[-1][0]


def test_reset_baseline_cancel_leaves_baseline_untouched(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['live_equity_baseline'] = 100.0
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 999.0, 'unrealized_pnl': 0.0})
    _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/reset_baseline', 'chat': {'id': '555'}})
    bot.handle_callback(cq('no', 'reset_baseline_confirm'))
    assert bot.STATE['live_equity_baseline'] == 100.0


def test_reset_baseline_confirm_reports_failure_without_crashing(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['live_equity_baseline'] = 100.0
    monkeypatch.setattr(live_be, 'balance', lambda: (_ for _ in ()).throw(RuntimeError('network down')))
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('yes', 'reset_baseline_confirm'))
    assert bot.STATE['live_equity_baseline'] == 100.0  # unchanged on failure
    assert any(t is True for _, t in answered)


# ---------------- bot.py wiring: force MANUAL only on the transition edge ----------------

def test_run_cycle_forces_manual_and_alerts_once_on_the_transition(monkeypatch):
    _patch_universe_and_model(monkeypatch, [])
    t0 = trades.utcnow() - timedelta(hours=2)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 's')
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    monkeypatch.setattr(execution, 'live_reconcile', lambda st: None)
    monkeypatch.setattr(execution, 'live_risk_check',
                        lambda st: {'force_manual': True, 'force_manual_reason': 'equity too low',
                                   'daily_loss_blocked': False, 'daily_loss_reason': None})
    bot.STATE['mode'] = 'AUTO'
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.run_cycle()

    assert bot.STATE['mode'] == 'MANUAL'
    assert any('equity too low' in t for t in sent)

    # Second cycle: still force_manual=True, but mode is ALREADY MANUAL - must not alert again.
    sent.clear()
    bot.run_cycle()
    assert bot.STATE['mode'] == 'MANUAL'
    assert not any('equity too low' in t for t in sent)


# ---------------- /stats: separate live ("🤖 حقيقي (بوت)") section ----------------

def test_stats_includes_a_separate_live_section_with_the_bot_label(monkeypatch):
    bot.STATE['closed'] = [_closed_live_trade('PEPEUSDT', 1.5)]
    monkeypatch.setattr(execution, 'live_enabled', lambda: False)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.handle_message({'text': '/stats', 'chat': {'id': '555'}})
    assert len(sent) == 1
    assert '🤖 حقيقي (بوت)' in sent[0]


def test_stats_omits_the_live_section_when_nothing_live_ever_happened(monkeypatch):
    bot.STATE['closed'] = []
    monkeypatch.setattr(execution, 'live_enabled', lambda: False)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.handle_message({'text': '/stats', 'chat': {'id': '555'}})
    assert '🤖 حقيقي (بوت)' not in sent[0]
