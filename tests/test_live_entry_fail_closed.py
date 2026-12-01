"""A4 (HIGH, config.LIVE_ENTRY_FAIL_CLOSED, default OFF): when the live engine cannot read the exchange's own rules for a symbol (TRADING status, MIN_NOTIONAL), the entry is skipped
instead of proceeding. No network: the live exchange module is a set of fakes."""
import pytest

import config
import execution
import telegram
from test_execution import _setup, _signal  # noqa: F401  (autouse mocks for the testnet module + signal builder)

LIVE, TESTNET = execution._LIVE_CTX, execution._TESTNET_CTX


@pytest.fixture
def live(monkeypatch):
    m = execution.live_be
    calls = {'orders': [], 'ticker': 0}
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(m, 'enabled', lambda: True)
    monkeypatch.setattr(m, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(m, 'position_risk', lambda symbol=None: [])      # B2: these two reads are fail-closed too under the flag, so the fixture must serve them
    monkeypatch.setattr(m, 'open_orders', lambda symbol=None: [])
    monkeypatch.setattr(m, 'symbol_filters', lambda symbol: {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': 0.001, 'min_qty': None, 'max_qty': None,
                                                              'min_notional': 5.0, 'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(m, 'ticker_price', lambda symbol: calls.__setitem__('ticker', calls['ticker'] + 1) or (_ for _ in ()).throw(RuntimeError('stop here: the entry went on')))
    monkeypatch.setattr(m, 'new_order', lambda *a, **k: calls['orders'].append(a) or {})
    return calls, sent


def _run(ctx=LIVE):
    sig = _signal()
    execution._execute_entry({'open': [sig], 'closed': []}, sig, None, ctx)
    return sig


def test_default_is_off():
    assert config.LIVE_ENTRY_FAIL_CLOSED is False and 'LIVE_ENTRY_FAIL_CLOSED' in config.FEATURE_FLAGS


def test_off_a_failed_tradable_lookup_still_proceeds(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(execution.live_be, 'symbol_tradable', lambda s: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    sig = _run()
    assert sig['live_status'] == 'error' and calls['ticker'] == 1          # went past the check to the price step (the fake stops it there)


def test_on_a_failed_tradable_lookup_skips_the_entry(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    monkeypatch.setattr(execution.live_be, 'symbol_tradable', lambda s: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    sig = _run()
    assert sig['live_status'] == 'skipped_exchange_info' and 'TRADING could not be verified' in sig['live_skip_reason']
    assert calls['ticker'] == 0 and calls['orders'] == []                  # nothing further was even attempted
    assert len(sent) == 1 and 'LIVE_ENTRY_FAIL_CLOSED' in sent[0] and 'TRADING' in sent[0]


def test_on_a_failed_min_notional_lookup_skips_the_entry(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    monkeypatch.setattr(execution.live_be, 'ticker_price', lambda s: 100.0)
    monkeypatch.setattr(execution.live_be, 'symbol_filters', lambda s: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    sig = _run()
    assert sig['live_status'] == 'skipped_exchange_info' and 'MIN_NOTIONAL could not be verified' in sig['live_skip_reason'] and calls['orders'] == []


def test_off_a_failed_min_notional_lookup_falls_back_as_before(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(execution.live_be, 'ticker_price', lambda s: 100.0)
    monkeypatch.setattr(execution.live_be, 'symbol_filters', lambda s: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    sig = _run()
    assert sig.get('live_status') != 'skipped_exchange_info'


def test_on_a_healthy_exchange_info_changes_nothing(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    sig = _run()
    assert sig['live_status'] == 'error' and calls['ticker'] == 1 and sent and 'LIVE_ENTRY_FAIL_CLOSED' not in sent[0]


def test_the_flag_is_live_only_the_testnet_engine_stays_fail_open(monkeypatch, live):
    monkeypatch.setattr(config, 'LIVE_ENTRY_FAIL_CLOSED', True)
    monkeypatch.setattr(execution.be, 'symbol_tradable', lambda s: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    monkeypatch.setattr(execution.be, 'ticker_price', lambda s: (_ for _ in ()).throw(RuntimeError('stop here')))
    sig = _run(TESTNET)
    assert sig['exec_status'] == 'error'                                   # proceeded to the price step, never 'skipped_exchange_info'
