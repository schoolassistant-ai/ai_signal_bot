"""AUDIT v3: a kill (SIGKILL, OOM, a crash - anything that gives the process no chance to run
more code) must never lose track of a signal that was already sent to the user, or of a real
testnet position that was already opened. The real defence against this is independent of
graceful SIGTERM handling (bot._handle_sigterm) entirely: state.json must already be durably
saved, with nothing but a few in-memory dict assignments in between, immediately after each
risky step - a Telegram send, or a testnet entry fill - not batched until the end of the cycle or
the end of execution.on_signal_sent's own several network calls."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import account_sync
import binance_execution as be
import bot
import config
import execution
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


def test_a_sent_signal_is_durably_saved_even_if_testnet_execution_then_crashes(monkeypatch):
    """Simulates a kill landing WHILE execution.on_signal_sent is still running (several of its
    own network calls deep) - it must not matter: the signal was already saved to disk before
    on_signal_sent was ever called, so a 'crash' here (modeled as on_signal_sent raising) can
    only ever lose testnet-execution bookkeeping, never the signal itself or its Telegram
    message_id."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    def crash(*a, **k):
        raise RuntimeError('process killed mid-execution (simulated)')
    monkeypatch.setattr(execution, 'on_signal_sent', crash)

    bot.run_cycle()  # must not raise - execution failures are always swallowed

    assert len(bot.STATE['open']) == 1
    sig = bot.STATE['open'][0]
    assert sig.get('message_id') is not None

    on_disk = trades.load()  # read back exactly what _safe_save() actually wrote
    assert len(on_disk['open']) == 1
    assert on_disk['open'][0]['id'] == sig['id']
    assert on_disk['open'][0]['message_id'] == sig['message_id']


def test_save_happens_before_execution_on_signal_sent_is_even_called(monkeypatch):
    """Directly orders the two calls: _safe_save() (capturing the just-sent signal) must run
    BEFORE execution.on_signal_sent() (which makes several of its own network calls and could
    take real seconds) - not only after it returns."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    calls = []
    real_save = bot._safe_save
    monkeypatch.setattr(bot, '_safe_save', lambda: (calls.append('save'), real_save())[1])
    monkeypatch.setattr(execution, 'on_signal_sent', lambda st, sig, save_fn=None: calls.append('execute'))

    bot.run_cycle()

    assert 'save' in calls and 'execute' in calls
    assert calls.index('save') < calls.index('execute'), \
        'state must be saved before testnet execution starts, not only after it finishes'


# ---------------- execution.py: save immediately after a testnet entry fills ----------------

@pytest.fixture(autouse=True)
def _exec_setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 0.3)
    execution._blocked['hedge'] = False
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.0',
                                                          'executedQty': str(k.get('quantity', 1))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})


def _signal():
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', t0, 100.0, 2.0, 0.5, 'PEPEUSDT')
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 7
    return sig


def test_save_fn_is_called_right_after_the_entry_fills_before_protective_orders(monkeypatch):
    """A kill right after the entry fills (before SL/TP are placed) must not lose the fill
    details - save_fn() must already have been called with the real entry_price/qty/exec_status
    on disk by the time _place_protective_orders is even reached."""
    calls = []
    monkeypatch.setattr(execution, '_place_protective_orders',
                        lambda *a, **k: calls.append('protective_orders'))
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    saves_before_protective = []

    def fake_save():
        calls.append('save')
        if 'protective_orders' not in calls:
            saves_before_protective.append(dict(sig))  # snapshot sig's fields at save time

    execution.on_signal_sent(st, sig, save_fn=fake_save)

    assert 'save' in calls and 'protective_orders' in calls
    assert calls.index('save') < calls.index('protective_orders'), \
        'the fill must be saved before protective orders are placed, not only after'
    # the LAST save recorded before protective orders ran must already show the real fill
    pre_protective_save = saves_before_protective[-1]
    assert pre_protective_save['exec_status'] == 'open'
    assert pre_protective_save['exec_qty'] > 0
    assert pre_protective_save['exec_entry_price'] > 0


def test_save_fn_is_called_when_adopting_an_existing_position_before_protective_orders(monkeypatch):
    """Same guarantee on the 'adopt an already-open real position' path."""
    calls = []
    monkeypatch.setattr(execution, '_place_protective_orders',
                        lambda *a, **k: calls.append('protective_orders'))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [
        {'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': 1.5, 'entry_price': 100.0,
         'mark_price': 100.0, 'liquidation_price': 90.0, 'leverage': 10, 'margin_type': 'ISOLATED',
         'unrealized_pnl': 0.0, 'update_time': 1}])
    sig = _signal()
    # the position is adopted only if it carries THIS signal's own filled entry order - see
    # execution._execute_entry's ownership-checked adopt guard.
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id:
                        {'executedQty': '1.5'} if client_id == f"{sig['id']}-E" else None)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig, save_fn=lambda: calls.append('save'))

    assert 'save' in calls and 'protective_orders' in calls
    assert calls.index('save') < calls.index('protective_orders')
    assert sig['exec_status'] == 'open'
