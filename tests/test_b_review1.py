"""Independent review part 1 (B1/B2/B3/B5). No network: every exchange call is a fake.
B1 SL_ALGO_STATUS_STRICT: an SL algo in TRIGGERING/TRIGGERED/FINISHED with the position still open is NOT a protecting SL.
B2/B5 under LIVE_ENTRY_FAIL_CLOSED: an unreadable position / open-orders / total-margin read skips the live entry.
B3: consecutive failed live balance fetches are counted; one alert at N."""
import pytest

import binance_execution as be
import config
import execution
import telegram
from test_dead_id import Book, _open_sig  # noqa: F401
from test_entry_race import _setup  # noqa: F401  (autouse)
from test_live_entry_fail_closed import live  # noqa: F401  (fixture)
from test_live_entry_fail_closed import _run

FIRED = ['TRIGGERING', 'TRIGGERED', 'FINISHED']


# ---------------- B1 ----------------

def test_b1_flag_defaults_off():
    assert config.SL_ALGO_STATUS_STRICT is False


@pytest.mark.parametrize('status', FIRED)
def test_b1_off_a_fired_sl_still_counts_as_existing(monkeypatch, status):
    sig = _open_sig()
    book = Book(monkeypatch, dead_status=status, dead_ids=[f"{sig['id']}-SL"])
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 90.0) == 'exists'
    assert book.algo_placed == []                                       # old behaviour unchanged at defaults


@pytest.mark.parametrize('status', FIRED)
def test_b1_on_a_fired_sl_with_an_open_position_is_replaced_under_a_fresh_id(monkeypatch, status):
    monkeypatch.setattr(config, 'SL_ALGO_STATUS_STRICT', True)
    sig = _open_sig()
    old = f"{sig['id']}-SL"
    book = Book(monkeypatch, dead_status=status, dead_ids=[old])
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 90.0) == 'exists'
    assert book.algo_placed == [f"{old}-g1"] and sig['exec_sl_client_algo_id'] == f"{old}-g1"


@pytest.mark.parametrize('status', FIRED)
def test_b1_on_a_fired_sl_with_a_flat_position_is_left_alone(monkeypatch, status):
    monkeypatch.setattr(config, 'SL_ALGO_STATUS_STRICT', True)
    sig = _open_sig()
    book = Book(monkeypatch, dead_status=status, dead_ids=[f"{sig['id']}-SL"])
    book.position = 0.0                                                 # the SL did its job
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 90.0) == 'exists'
    assert book.algo_placed == []


def test_b1_on_a_fired_sl_with_an_unreadable_position_is_not_confirmed(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_STATUS_STRICT', True)
    sig = _open_sig()
    book = Book(monkeypatch, dead_status='FINISHED', dead_ids=[f"{sig['id']}-SL"])
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('down')))
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 90.0) == 'unknown'
    assert sig['exec_sl_missing'] is True and book.algo_placed == []


def test_b1_on_a_resting_NEW_sl_is_unchanged(monkeypatch):
    monkeypatch.setattr(config, 'SL_ALGO_STATUS_STRICT', True)
    sig = _open_sig()
    book = Book(monkeypatch, dead_status='NEW', dead_ids=[f"{sig['id']}-SL"])
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 90.0) == 'exists' and book.algo_placed == []


# ---------------- B2 / B5 ----------------

def _boom(*a, **k):
    raise RuntimeError('exchange down')


@pytest.mark.parametrize('fn,what', [('position_risk', 'position'), ('open_orders', 'open orders')])
def test_b2_on_an_unreadable_pre_entry_read_skips_the_live_entry(monkeypatch, live, fn, what):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(execution.live_be, 'open_orders', lambda symbol=None: [])
    monkeypatch.setattr(execution.live_be, fn, _boom)
    sig = _run()
    assert sig['live_status'] == 'skipped_exchange_info' and f'{what} could not be verified' in sig['live_skip_reason']
    assert calls['ticker'] == 0 and calls['orders'] == []


@pytest.mark.parametrize('fn', ['position_risk', 'open_orders'])
def test_b2_off_an_unreadable_pre_entry_read_still_proceeds(monkeypatch, live, fn):
    calls, sent = live
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(execution.live_be, 'open_orders', lambda symbol=None: [])
    monkeypatch.setattr(execution.live_be, fn, _boom)
    sig = _run()
    assert sig['live_status'] == 'error' and calls['ticker'] == 1


def test_b2_the_testnet_engine_stays_fail_open(monkeypatch, live):
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    monkeypatch.setattr(execution.be, 'position_risk', _boom)
    monkeypatch.setattr(execution.be, 'open_orders', lambda symbol=None: [])
    monkeypatch.setattr(execution.be, 'ticker_price', lambda s: (_ for _ in ()).throw(RuntimeError('stop here')))
    sig = _run(execution._TESTNET_CTX)
    assert sig['exec_status'] == 'error'


def test_b5_on_an_unreadable_total_margin_skips_the_live_entry(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    m = execution.live_be
    monkeypatch.setattr(m, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(m, 'open_orders', lambda symbol=None: [])
    monkeypatch.setattr(m, 'ticker_price', lambda s: 100.0)
    monkeypatch.setattr(execution, '_current_total_margin', _boom)
    sig = _run()
    assert sig['live_status'] == 'skipped_exchange_info' and 'margin in use could not be verified' in sig['live_skip_reason'] and calls['orders'] == []


# ---------------- B3 ----------------

def _risk_env(monkeypatch, fail):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(execution, 'live_daily_loss_blocked', lambda st: (False, None))
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: None)
    monkeypatch.setattr(execution, 'live_rolling_avg_R', lambda st: None)
    monkeypatch.setattr(execution.live_be, 'balance', _boom if fail else (lambda: {'wallet_balance': 100.0, 'unrealized_pnl': 0.0}))
    monkeypatch.setattr(execution, '_stop_equity', lambda bal: 100.0)
    execution._BAL_FAIL['streak'] = 0
    return sent


def test_b3_alert_fires_once_at_n_consecutive_cycle_failures(monkeypatch):
    _risk_env(monkeypatch, fail=True)
    outs = [execution.live_risk_check_cycle({}) for _ in range(config.BALANCE_FAIL_ALERT_N + 2)]
    alerts = [i for i, o in enumerate(outs) if o['balance_alert']]
    assert alerts == [config.BALANCE_FAIL_ALERT_N - 1] and outs[-1]['balance_fail_streak'] == config.BALANCE_FAIL_ALERT_N + 2


def test_b3_a_success_resets_the_streak_and_non_cycle_calls_do_not_count(monkeypatch):
    _risk_env(monkeypatch, fail=True)
    for _ in range(5):
        assert execution.live_risk_check({})['balance_alert'] is False          # /mode, promotion minimums: not counted
    assert execution._BAL_FAIL['streak'] == 0
    execution.live_risk_check_cycle({})
    monkeypatch.setattr(execution.live_be, 'balance', lambda: {'wallet_balance': 100.0, 'unrealized_pnl': 0.0})
    assert execution.live_risk_check_cycle({})['balance_fail_streak'] == 0
