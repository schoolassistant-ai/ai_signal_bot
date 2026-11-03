"""binance_account.py: HMAC-signed GET-only access to the Binance futures account API, plus the
hard safety guard that blocks any write to an order/leverage/margin-type/position-side endpoint.
No real network access - every test mocks binance_account.S (the requests.Session)."""
import pytest

import binance_account as ba
import config


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'test-key')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 'test-secret')


class FakeResponse:
    def __init__(self, json_body, status_code=200):
        self._json = json_body
        self.status_code = status_code
        self.text = '' if json_body is None else '{}' if json_body == {} else 'x'

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        return self._json


def test_enabled_is_false_without_both_keys(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 'secret')
    assert ba.enabled() is False
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'key')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    assert ba.enabled() is False


def test_enabled_is_true_with_both_keys():
    assert ba.enabled() is True


# ---------------- the hard safety guard ----------------

@pytest.mark.parametrize('method,path', [
    ('POST', '/fapi/v1/order'), ('PUT', '/fapi/v1/order'), ('DELETE', '/fapi/v1/order'),
    ('POST', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOrder'),
    ('POST', '/fapi/v1/leverage'), ('POST', '/fapi/v1/marginType'),
    ('POST', '/fapi/v1/positionSide/dual'),
    ('POST', '/fapi/v2/order'),  # a future API version must still be caught
])
def test_order_placing_endpoints_are_blocked_before_any_network_call(monkeypatch, method, path):
    def boom(*a, **k):
        raise AssertionError('must never reach the network - the guard must raise first')
    monkeypatch.setattr(ba.S, 'request', boom)
    monkeypatch.setattr(ba.S, 'get', boom)
    with pytest.raises(ba.OrderPlacementBlocked):
        ba._request(method, path)


def test_guard_blocks_even_when_credentials_are_missing(monkeypatch):
    """The guard is structural - it must trigger even before the enabled()/credentials check."""
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    with pytest.raises(ba.OrderPlacementBlocked):
        ba._request('POST', '/fapi/v1/order')


def test_get_to_a_guarded_path_prefix_is_not_blocked(monkeypatch):
    """Only WRITE verbs are blocked - GET /fapi/v1/positionSide/dual (querying, not changing, the
    position mode) must work normally."""
    captured = {}

    def fake_request(method, url, headers=None, timeout=None, params=None):
        captured['method'] = method
        captured['url'] = url
        return FakeResponse({'dualSidePosition': False})
    monkeypatch.setattr(ba.S, 'request', fake_request)
    assert ba.position_mode() is False


# ---------------- api_restrictions (Layer 8: the live key must be read-only) ----------------

def test_api_restrictions_hits_the_spot_api_base_not_futures(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'], captured['url'] = method, url
        return FakeResponse({'enableReading': True, 'enableSpotAndMarginTrading': False})
    monkeypatch.setattr(ba.S, 'request', fake_request)
    out = ba.api_restrictions()
    assert captured['method'] == 'GET'
    assert captured['url'].startswith(config.BINANCE_SPOT_API_BASE)
    assert '/sapi/v1/account/apiRestrictions' in captured['url']
    assert out['enableReading'] is True
    assert captured['method'] == 'GET'


def test_missing_credentials_raises_a_plain_runtime_error_not_blocked(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    with pytest.raises(RuntimeError) as exc:
        ba._request('GET', '/fapi/v3/balance')
    assert not isinstance(exc.value, ba.OrderPlacementBlocked)


# ---------------- balance / positionRisk / positionSide/dual / income ----------------

def test_balance_parses_the_usdt_row(monkeypatch):
    rows = [{'asset': 'BNB', 'balance': '0', 'availableBalance': '0', 'crossUnPnl': '0'},
            {'asset': 'USDT', 'balance': '1234.5', 'availableBalance': '1000.0', 'crossUnPnl': '12.3'}]
    monkeypatch.setattr(ba.S, 'request', lambda *a, **k: FakeResponse(rows))
    out = ba.balance()
    assert out == {'wallet_balance': 1234.5, 'available_balance': 1000.0, 'unrealized_pnl': 12.3}


def test_balance_raises_if_no_usdt_row(monkeypatch):
    monkeypatch.setattr(ba.S, 'request', lambda *a, **k: FakeResponse([{'asset': 'BNB', 'balance': '1'}]))
    with pytest.raises(RuntimeError):
        ba.balance()


def test_position_risk_uses_v2_endpoint_and_filters_flat_positions(monkeypatch):
    rows = [
        {'symbol': 'BTCUSDT', 'positionAmt': '0', 'entryPrice': '0', 'markPrice': '0', 'liquidationPrice': '0',
         'leverage': '20', 'marginType': 'cross', 'unRealizedProfit': '0', 'updateTime': 1},
        {'symbol': '1000PEPEUSDT', 'positionAmt': '500', 'positionSide': 'LONG', 'entryPrice': '0.02',
         'markPrice': '0.021', 'liquidationPrice': '0.015', 'leverage': '10', 'marginType': 'isolated',
         'unRealizedProfit': '5.0', 'updateTime': 123},
    ]
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse(rows)
    monkeypatch.setattr(ba.S, 'request', fake_request)
    out = ba.position_risk()
    assert '/fapi/v2/positionRisk' in captured['url']
    assert len(out) == 1
    assert out[0]['symbol'] == '1000PEPEUSDT'
    assert out[0]['position_amt'] == 500.0
    assert out[0]['leverage'] == 10.0
    assert out[0]['margin_type'] == 'isolated'


def test_income_passes_through_filter_params(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse([{'incomeType': 'REALIZED_PNL', 'income': '10.0'}])
    monkeypatch.setattr(ba.S, 'request', fake_request)
    out = ba.income(symbol='BTCUSDT', start_ms=1000, end_ms=2000)
    assert 'symbol=BTCUSDT' in captured['url']
    assert 'startTime=1000' in captured['url']
    assert 'endTime=2000' in captured['url']
    assert out[0]['income'] == '10.0'


def test_pnl_since_sums_only_the_three_relevant_income_types(monkeypatch):
    # tranId/time are set (and distinct) on every row - income_paginated's own de-dup key is
    # (tranId, time), and a real Binance response always carries both.
    rows = [{'tranId': 1, 'time': 100, 'incomeType': 'REALIZED_PNL', 'income': '10.0'},
            {'tranId': 2, 'time': 200, 'incomeType': 'COMMISSION', 'income': '-1.5'},
            {'tranId': 3, 'time': 300, 'incomeType': 'FUNDING_FEE', 'income': '-0.5'},
            {'tranId': 4, 'time': 400, 'incomeType': 'TRANSFER', 'income': '1000.0'}]
    monkeypatch.setattr(ba.S, 'request', lambda *a, **k: FakeResponse(rows))
    assert ba.pnl_since('BTCUSDT', 1000) == pytest.approx(8.0)


# ---------------- listenKey lifecycle ----------------

def test_listen_key_start_returns_the_key(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, params=None, timeout=None):
        captured['method'] = method
        return FakeResponse({'listenKey': 'abc123'})
    monkeypatch.setattr(ba.S, 'request', fake_request)
    assert ba.listen_key_start() == 'abc123'
    assert captured['method'] == 'POST'


def test_listen_key_keepalive_and_close_use_put_and_delete(monkeypatch):
    methods = []

    def fake_request(method, url, headers=None, params=None, timeout=None):
        methods.append(method)
        return FakeResponse({})
    monkeypatch.setattr(ba.S, 'request', fake_request)
    ba.listen_key_keepalive()
    ba.listen_key_close()
    assert methods == ['PUT', 'DELETE']


# ---------------- rate-limit backoff ----------------

def test_429_triggers_a_retry_not_an_immediate_failure(monkeypatch):
    calls = {'n': 0}

    def fake_request(method, url, headers=None, timeout=None):
        calls['n'] += 1
        if calls['n'] == 1:
            return FakeResponse(None, status_code=429)
        return FakeResponse({'dualSidePosition': True})
    monkeypatch.setattr(ba.S, 'request', fake_request)
    monkeypatch.setattr(ba.time, 'sleep', lambda *_: None)
    assert ba.position_mode() is True
    assert calls['n'] == 2
