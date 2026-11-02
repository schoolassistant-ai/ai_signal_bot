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
from test_production_bugs import _ohlc_series, _patch_universe_and_model


def _signal(symbol='PEPEUSDT', entry=100.0):
    t0 = trades.utcnow() - timedelta(minutes=30)
    sig = trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t0, entry, 2.0, 0.5, symbol)
    return sig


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
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 2)
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}, {'symbol': 'BBBUSDT'}]}
    sig = _signal('PEPEUSDT')
    ok = execution._within_limits(st, sig, execution._LIVE_CTX)
    assert ok is False
    assert sig['live_status'] == 'skipped_limit'


def test_within_limits_allows_entry_when_under_max_open_live(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 5)
    st = {'open': [], 'closed': [], 'manual_positions': [{'symbol': 'AAAUSDT'}]}
    sig = _signal('PEPEUSDT')
    assert execution._within_limits(st, sig, execution._LIVE_CTX) is True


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
    ok = execution._within_limits(st, sig, execution._LIVE_CTX)
    assert ok is False
    assert sig['live_status'] == 'skipped_daily_loss_limit'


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
