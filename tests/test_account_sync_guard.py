"""Account sync phase 1 (binance_account.py, the READ-ONLY key) never places, modifies or cancels
an order THROUGH THE LIVE ACCOUNT - permanently. This greps every top-level .py source file for an
order/algo-order/leverage/margin-type/position-side-mode endpoint path literal (the only places
it's allowed to appear are binance_account.py's own guard pattern list, where it exists only to
BLOCK that path against the live account; binance_execution.py, phase 2's TESTNET-ONLY execution
client - see tests/test_execution_guard.py; and binance_live_execution.py, phase 3's LIVE
execution client, which legitimately calls these endpoints through a SEPARATE live trade key,
guarded by its own base-URL + LIVE_TRADING_ENABLED check instead - see
tests/test_binance_live_execution.py), and checks that binance_account.py never issues a write
HTTP call outside its single guarded _request()."""
import os
import re

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_FILES = sorted(f for f in os.listdir(PROJECT_ROOT) if f.endswith('.py'))

# A literal path (not the \d+-style regex pattern used to BLOCK these paths).
ORDER_PATH_LITERAL_RE = re.compile(r'/fapi/v\d/(order|algoOrder|leverage|marginType|positionSide)')


def test_no_source_file_contains_a_literal_order_placing_endpoint_path():
    offenders = []
    for fname in PY_FILES:
        if fname in ('binance_account.py', 'binance_execution.py', 'binance_live_execution.py'):
            continue  # binance_account.py's guard names these paths only to BLOCK them against
            # the live account; binance_execution.py (testnet) and binance_live_execution.py
            # (live, phase 3) are legitimate execution clients that call them, each guarded by
            # its own base URL + credentials check instead - see test_execution_guard.py and
            # test_binance_live_execution.py.
        with open(os.path.join(PROJECT_ROOT, fname), encoding='utf-8') as f:
            text = f.read()
        if ORDER_PATH_LITERAL_RE.search(text):
            offenders.append(fname)
    assert not offenders, f'order-placing endpoint path literal found outside the guard module: {offenders}'


def test_binance_account_module_never_calls_a_bare_write_http_method():
    """Every network call in binance_account.py must go through _request(), which enforces the
    order-placement guard - never a bare requests.post/put/delete (or S.post/put/delete) that
    could bypass it. (S.request(...) is fine - _request wraps every call with that.)"""
    path = os.path.join(PROJECT_ROOT, 'binance_account.py')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    bare_calls = re.findall(r'\b(?:requests|S)\s*\.\s*(post|put|delete)\s*\(', text)
    assert not bare_calls, f'found bare write HTTP calls bypassing the guard: {bare_calls}'


def test_order_placement_blocked_for_every_guarded_endpoint_pattern(monkeypatch):
    import binance_account as ba
    import config
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 's')
    guarded = [('POST', '/fapi/v1/order'), ('PUT', '/fapi/v1/order'), ('DELETE', '/fapi/v1/order'),
               ('POST', '/fapi/v1/algoOrder'), ('POST', '/fapi/v1/leverage'),
               ('POST', '/fapi/v1/marginType'), ('POST', '/fapi/v1/positionSide/dual')]
    for method, path in guarded:
        with pytest.raises(ba.OrderPlacementBlocked):
            ba._request(method, path)


def test_account_sync_module_has_no_order_placing_calls():
    """account_sync.py (the matching/reconciliation layer) only ever calls binance_account's
    read-only functions and the listenKey helpers - never anything that could place an order."""
    path = os.path.join(PROJECT_ROOT, 'account_sync.py')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    assert 'requests.post' not in text and 'requests.put' not in text and 'requests.delete' not in text
    assert not re.search(r'\.order\s*\(', text)
