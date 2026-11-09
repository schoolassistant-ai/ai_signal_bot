"""tools/testnet_e2e.py's run_e2e(ctx, client, symbol) - the reusable core bot.py's own /e2e
command calls in-process. Exercises it against the SAME stateful FakeExchange the long-run
simulation uses (real reduceOnly enforcement, real position/order bookkeeping) rather than ad-hoc
static mocks, through execution.py's real _TESTNET_CTX - no real network access."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import testnet_e2e  # noqa: E402

import binance_execution as be  # noqa: E402
import execution  # noqa: E402
from test_long_run_simulation import FakeExchange  # noqa: E402


@pytest.fixture
def fake(monkeypatch):
    fx = FakeExchange({'PEPEUSDT': 100.0})
    for name in ('ticker_price', 'position_risk', 'set_margin_type', 'set_leverage',
                'max_leverage_for_notional', 'symbol_filters', 'position_mode', 'query_order',
                'query_algo_order', 'open_orders', 'open_algo_orders', 'new_order', 'new_algo_order',
                'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders', 'cancel_all_algo_open_orders',
                'pnl_since', 'income_paginated'):
        if hasattr(fx, name):
            monkeypatch.setattr(be, name, getattr(fx, name))
    return fx


def test_run_e2e_passes_all_13_checks_end_to_end(fake):
    ok, results = testnet_e2e.run_e2e(execution._TESTNET_CTX, be, 'PEPEUSDT', printer=lambda *a, **k: None)

    assert ok is True
    assert len(results) == 13
    assert all(r_ok for r_ok, _, _ in results)
    # the position and every bot order must genuinely be gone afterward - not just reported so
    assert fake.positions.get('PEPEUSDT', {}).get('amt', 0) == 0
    assert not fake.open_orders('PEPEUSDT')
    assert not fake.open_algo_orders('PEPEUSDT')


def test_run_e2e_stops_and_reports_failure_on_hedge_mode(fake, monkeypatch):
    monkeypatch.setattr(be, 'position_mode', lambda: True)  # hedge mode - must abort immediately

    ok, results = testnet_e2e.run_e2e(execution._TESTNET_CTX, be, 'PEPEUSDT', printer=lambda *a, **k: None)

    assert ok is False
    assert len(results) == 1
    assert results[0][0] is False
    assert 'One-way mode' in results[0][1]


def test_run_e2e_never_raises_when_the_entry_itself_fails(fake, monkeypatch):
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('rejected')))

    ok, results = testnet_e2e.run_e2e(execution._TESTNET_CTX, be, 'PEPEUSDT', printer=lambda *a, **k: None)

    assert ok is False
    assert any('open MARKET entry' in label and not r_ok for r_ok, label, _ in results)


def test_run_e2e_default_printer_prints_each_step(fake, capsys):
    testnet_e2e.run_e2e(execution._TESTNET_CTX, be, 'PEPEUSDT')

    out = capsys.readouterr().out
    assert out.count('✅') >= 10  # the happy path - most of the 13 steps print a checkmark
