"""Phase 2 (order execution) is TESTNET ONLY, permanently: every write this project ever makes
must be blocked unless it targets the testnet base URL - there is no live-trading mode. This
greps the codebase for a bare write HTTP call bypassing binance_execution.py's single guarded
_request(), and proves the guard itself blocks every guarded endpoint pattern against the live
base URL while allowing the exact same calls against the testnet base."""
import os
import re

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_binance_execution_module_never_calls_a_bare_write_http_method():
    """Every network call in binance_execution.py must go through _request(), which enforces the
    testnet-only guard - never a bare requests.post/put/delete (or S.post/put/delete)."""
    path = os.path.join(PROJECT_ROOT, 'binance_execution.py')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    bare_calls = re.findall(r'\b(?:requests|S)\s*\.\s*(post|put|delete)\s*\(', text)
    assert not bare_calls, f'found bare write HTTP calls bypassing the guard: {bare_calls}'


def test_execution_module_never_names_the_live_base_url():
    """execution.py (the engine) must never reference the live FUTURES_BASE at all - every write
    it makes goes through binance_execution's default (testnet) base, so the guard in that module
    would catch it immediately if this were ever violated."""
    path = os.path.join(PROJECT_ROOT, 'execution.py')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    assert 'FUTURES_BASE' not in text
    assert 'BINANCE_API_KEY' not in text and 'BINANCE_API_SECRET' not in text  # never the live keys either


def test_every_guarded_endpoint_is_blocked_against_the_live_base_and_allowed_against_testnet(monkeypatch):
    import binance_execution as be
    import config
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    guarded = [('POST', '/fapi/v1/order'), ('PUT', '/fapi/v1/order'), ('DELETE', '/fapi/v1/order'),
               ('DELETE', '/fapi/v1/allOpenOrders'), ('POST', '/fapi/v1/algoOrder'),
               ('DELETE', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOpenOrders'),
               ('POST', '/fapi/v1/leverage'), ('POST', '/fapi/v1/marginType')]
    for method, path in guarded:
        with pytest.raises(be.LiveTradingBlocked):
            be._request(method, path, base=config.FUTURES_BASE)

    class FakeResponse:
        status_code = 200
        text = '{}'
        def raise_for_status(self): pass
        def json(self): return {}
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse())
    for method, path in guarded:
        be._request(method, path)  # default base = testnet -> must not raise
