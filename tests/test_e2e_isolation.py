"""T0.4d: tools/testnet_e2e.run_e2e must never touch a symbol that carries a position or any order (the bot's own
testnet position on BTCUSDT made the 2026-11-12 G6 run fail with -4067 after set_margin_type; had that call
succeeded, the run would have traded on, closed, and blanket-cancelled the BOT's BTCUSDT). No network: the same
stateful FakeExchange as the other e2e tests."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import testnet_e2e  # noqa: E402

import binance_execution as be  # noqa: E402
import execution  # noqa: E402
from test_long_run_simulation import FakeExchange  # noqa: E402

READS = ('ticker_price', 'position_risk', 'max_leverage_for_notional', 'symbol_filters', 'position_mode',
         'query_order', 'query_algo_order', 'open_orders', 'open_algo_orders', 'pnl_since', 'income_paginated')
WRITES = ('new_order', 'new_algo_order', 'set_margin_type', 'set_leverage', 'cancel_order', 'cancel_algo_order',
          'cancel_all_open_orders', 'cancel_all_algo_open_orders')


@pytest.fixture
def busy_btc(monkeypatch):
    """BTCUSDT carries the BOT's own testnet position + SL + TP; PEPEUSDT is free. Records every write call."""
    fx = FakeExchange({'BTCUSDT': 60000.0, 'PEPEUSDT': 100.0})
    for name in READS:
        monkeypatch.setattr(be, name, getattr(fx, name))
    fx.new_order('BTCUSDT', 'BUY', 'MARKET', quantity=0.01, new_client_order_id='BTCUSDT-2026111201-E')
    fx.new_algo_order('BTCUSDT', 'SELL', 'STOP_MARKET', trigger_price=54000.0, close_position=True,
                      client_algo_id='BTCUSDT-2026111201-SL')
    fx.new_order('BTCUSDT', 'SELL', 'LIMIT', quantity=0.01, price=66000.0, reduce_only=True,
                 new_client_order_id='BTCUSDT-2026111201-TP1')
    fx.writes = []

    def recorder(name):
        real = getattr(fx, name)

        def call(*a, **k):
            fx.writes.append((name, a, k))
            return real(*a, **k)
        return call
    for name in WRITES:
        monkeypatch.setattr(be, name, recorder(name))

    def snapshot():
        return (dict(fx.positions['BTCUSDT']),
                {k: dict(v) for k, v in fx.orders.items() if v['symbol'] == 'BTCUSDT'},
                {k: dict(v) for k, v in fx.algo_orders.items() if v['symbol'] == 'BTCUSDT'},
                fx.leverage.get('BTCUSDT'), fx.margin_type.get('BTCUSDT'))
    fx.snapshot = snapshot
    return fx


def _run(symbol, **kw):
    return testnet_e2e.run_e2e(execution._TESTNET_CTX, be, symbol, printer=lambda *a, **k: None, **kw)


def test_explicit_busy_symbol_is_refused_before_any_write(busy_btc):
    before = busy_btc.snapshot()
    ok, results = _run('BTCUSDT')
    assert ok is False
    assert results[-1][0] is False and 'refusing' in results[-1][2] and 'BTCUSDT' in results[-1][1]
    assert busy_btc.writes == [], 'a refused run must not write ANYTHING (margin type / leverage / orders)'
    assert busy_btc.snapshot() == before


def test_auto_skips_a_busy_symbol_and_never_touches_it(busy_btc):
    before = busy_btc.snapshot()
    ok, results = _run(None, candidates=('BTCUSDT', 'PEPEUSDT'))
    assert ok is True and any('PEPEUSDT' in d for _, _, d in results)
    assert busy_btc.snapshot() == before, "the bot's own BTCUSDT position, SL and TP must be exactly as before"
    assert busy_btc.writes, 'sanity: the run did write (on the free symbol)'
    for name, a, k in busy_btc.writes:
        target = a[1] if name == 'cancel_order' else (a[0] if name != 'cancel_algo_order' else None)
        assert 'BTCUSDT' not in (target or ''), (name, a, k)


def test_the_literal_AUTO_string_behaves_like_no_symbol(busy_btc):
    ok, _ = _run('auto', candidates=('BTCUSDT', 'PEPEUSDT'))
    assert ok is True


def test_no_free_symbol_refuses_clearly_and_writes_nothing(busy_btc):
    ok, results = _run(None, candidates=('BTCUSDT',))
    assert ok is False and 'none free' in results[-1][2] and 'BTCUSDT' in results[-1][2]
    assert busy_btc.writes == []


def test_a_symbol_with_only_an_open_order_or_only_an_algo_order_is_busy(busy_btc):
    busy_btc.new_order('PEPEUSDT', 'BUY', 'LIMIT', quantity=1.0, price=1.0, new_client_order_id='manual-1')
    assert testnet_e2e.symbol_free_reason(be, 'PEPEUSDT')
    busy_btc.cancel_order('PEPEUSDT', 'manual-1')
    assert testnet_e2e.symbol_free_reason(be, 'PEPEUSDT') is None
    busy_btc.new_algo_order('PEPEUSDT', 'SELL', 'STOP_MARKET', trigger_price=1.0, close_position=True,
                            client_algo_id='manual-2')
    assert testnet_e2e.symbol_free_reason(be, 'PEPEUSDT')


def test_a_failing_free_check_fails_closed(busy_btc, monkeypatch):
    monkeypatch.setattr(be, 'open_orders', lambda symbol: (_ for _ in ()).throw(RuntimeError('timeout')))
    assert 'could not check' in testnet_e2e.symbol_free_reason(be, 'PEPEUSDT')
    busy_btc.writes.clear()
    ok, _ = _run('PEPEUSDT')
    assert ok is False and busy_btc.writes == []


def test_cleanup_only_touches_this_runs_own_prefix_even_if_something_else_appears_on_the_symbol(busy_btc, monkeypatch):
    """Something foreign shows up on the e2e symbol AFTER the free check (the bot opens a signal there, or a manual
    order). The scoped cleanup must leave it alone and the close must not exceed what e2e itself opened."""
    real_leverage = be.set_leverage

    def inject_foreign(symbol, leverage):
        r = real_leverage(symbol, leverage)
        busy_btc.new_order('PEPEUSDT', 'BUY', 'MARKET', quantity=5.0, new_client_order_id='PEPEUSDT-2026111202-E')
        busy_btc.new_algo_order('PEPEUSDT', 'SELL', 'STOP_MARKET', trigger_price=1.0, close_position=True,
                                client_algo_id='PEPEUSDT-2026111202-SL')
        busy_btc.new_order('PEPEUSDT', 'SELL', 'LIMIT', quantity=2.0, price=500.0, reduce_only=True,
                           new_client_order_id='PEPEUSDT-2026111202-TP1')
        return r
    monkeypatch.setattr(be, 'set_leverage', inject_foreign)
    busy_btc.writes.clear()
    _run('PEPEUSDT')
    names = [n for n, _, _ in busy_btc.writes]
    assert 'cancel_all_open_orders' not in names and 'cancel_all_algo_open_orders' not in names, 'no blanket cancel'
    assert busy_btc.orders['PEPEUSDT-2026111202-TP1']['_open']
    assert busy_btc.algo_orders['PEPEUSDT-2026111202-SL']['_open']
    assert busy_btc.positions['PEPEUSDT']['amt'] == pytest.approx(5.0), 'only the e2e quantity was closed'
    for n, a, k in busy_btc.writes:
        if n == 'cancel_order':
            assert a[1].startswith('e2e'), a
        if n == 'cancel_algo_order':
            assert a[0].startswith('e2e'), a
