"""binance_execution.py: HMAC-signed access to the Binance futures TESTNET API, plus the hard
guard that blocks any write (order/algoOrder/leverage/marginType/positionSide) unless the target
base URL is EXACTLY the testnet base - there is no live-trading mode in this phase. No real
network access - every test mocks binance_execution.S (the requests.Session)."""
import pytest

import binance_execution as be
import config


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'test-key')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 'test-secret')


class FakeResponse:
    def __init__(self, json_body, status_code=200):
        self._json = json_body
        self.status_code = status_code
        self.text = '' if json_body is None else 'x'

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        return self._json


def _err(code, msg, status_code=400):
    return FakeResponse({'code': code, 'msg': msg}, status_code=status_code)


def test_enabled_requires_mode_and_both_keys(monkeypatch):
    assert be.enabled() is True
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'off')
    assert be.enabled() is False
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', '')
    assert be.enabled() is False


# ---------------- THE live-URL guard (requirement: testnet-only writes) ----------------

@pytest.mark.parametrize('method,path', [
    ('POST', '/fapi/v1/order'), ('PUT', '/fapi/v1/order'), ('DELETE', '/fapi/v1/order'),
    ('DELETE', '/fapi/v1/allOpenOrders'),
    ('POST', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOpenOrders'),
    ('POST', '/fapi/v1/leverage'), ('POST', '/fapi/v1/marginType'),
])
def test_write_against_the_live_base_url_is_blocked(monkeypatch, method, path):
    def boom(*a, **k):
        raise AssertionError('must never reach the network - the guard must raise first')
    monkeypatch.setattr(be.S, 'request', boom)
    with pytest.raises(be.LiveTradingBlocked):
        be._request(method, path, base=config.FUTURES_BASE)  # the LIVE base, on purpose


def test_write_against_the_testnet_base_url_is_allowed(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be._request('POST', '/fapi/v1/leverage', {'symbol': 'BTCUSDT', 'leverage': 10})  # default base = testnet
    assert config.BINANCE_TESTNET_BASE in captured['url']


def test_guard_blocks_even_when_credentials_are_missing(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', '')
    with pytest.raises(be.LiveTradingBlocked):
        be._request('POST', '/fapi/v1/order', base=config.FUTURES_BASE)


def test_get_to_a_guarded_path_prefix_against_the_live_base_is_not_blocked(monkeypatch):
    """Only WRITE verbs are base-gated - a GET (e.g. querying positionRisk) is not a trading
    action and isn't blocked by this guard regardless of base."""
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'] = method
        return FakeResponse([])
    monkeypatch.setattr(be.S, 'request', fake_request)
    be._request('GET', '/fapi/v2/positionRisk', base=config.FUTURES_BASE)
    assert captured['method'] == 'GET'


# ---------------- plain orders ----------------

def test_new_order_market_entry(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({'orderId': 1, 'avgPrice': '100.5', 'executedQty': '2.0', 'status': 'FILLED'})
    monkeypatch.setattr(be.S, 'request', fake_request)
    out = be.new_order('BTCUSDT', 'BUY', 'MARKET', quantity=2.0, new_client_order_id='sig1-E')
    assert 'quantity=2.0' in captured['url']
    assert 'newClientOrderId=sig1-E' in captured['url']
    assert out['avgPrice'] == '100.5'


def test_query_order_returns_none_on_no_such_order(monkeypatch):
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: _err(be.ERR_NO_SUCH_ORDER, 'Order does not exist.'))
    assert be.query_order('BTCUSDT', 'sig1-E') is None


def test_query_order_reraises_other_errors(monkeypatch):
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: _err(-9999, 'something else'))
    with pytest.raises(be.BinanceAPIError):
        be.query_order('BTCUSDT', 'sig1-E')


def test_cancel_order_swallows_unknown_order_sent(monkeypatch):
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: _err(be.ERR_UNKNOWN_ORDER_SENT, 'Unknown order sent.'))
    assert be.cancel_order('BTCUSDT', 'sig1-E') is None


def test_cancel_all_open_orders_calls_the_right_endpoint(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'], captured['url'] = method, url
        return FakeResponse({})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.cancel_all_open_orders('BTCUSDT')
    assert captured['method'] == 'DELETE'
    assert '/fapi/v1/allOpenOrders' in captured['url']


# ---------------- margin type / leverage ----------------

def test_set_margin_type_ignores_no_need_to_change(monkeypatch):
    monkeypatch.setattr(be.S, 'request',
                        lambda *a, **k: _err(be.ERR_NO_NEED_TO_CHANGE_MARGIN_TYPE, 'No need to change margin type.'))
    be.set_margin_type('BTCUSDT', 'ISOLATED')  # must not raise


def test_set_margin_type_reraises_other_errors(monkeypatch):
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: _err(-9999, 'boom'))
    with pytest.raises(be.BinanceAPIError):
        be.set_margin_type('BTCUSDT', 'ISOLATED')


def test_max_leverage_for_notional_picks_the_matching_bracket(monkeypatch):
    brackets = [{'bracket': 1, 'initialLeverage': 50, 'notionalFloor': 0, 'notionalCap': 10000},
                {'bracket': 2, 'initialLeverage': 20, 'notionalFloor': 10000, 'notionalCap': 50000}]
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse([{'symbol': 'BTCUSDT', 'brackets': brackets}]))
    assert be.max_leverage_for_notional('BTCUSDT', 500) == 50
    assert be.max_leverage_for_notional('BTCUSDT', 20000) == 20


# ---------------- algo orders (CONDITIONAL - SL) ----------------

def test_new_algo_order_sl_sets_algo_type_and_close_position(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({'algoId': 5, 'clientAlgoId': 'sig1-SL', 'algoStatus': 'NEW'})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.new_algo_order('BTCUSDT', 'SELL', 'STOP_MARKET', trigger_price=95.0, close_position=True,
                      client_algo_id='sig1-SL')
    assert 'algoType=CONDITIONAL' in captured['url']
    assert 'type=STOP_MARKET' in captured['url']
    assert 'closePosition=true' in captured['url']
    assert 'clientAlgoId=sig1-SL' in captured['url']
    assert 'quantity' not in captured['url']  # never sent together with closePosition


def test_query_algo_order_returns_none_on_no_such_order(monkeypatch):
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: _err(be.ERR_NO_SUCH_ORDER, 'Order does not exist.'))
    assert be.query_algo_order('sig1-SL') is None


def test_open_algo_orders_uses_the_confirmed_listing_path_not_the_cancel_all_path(monkeypatch):
    """An e2e testnet run caught this: GET /fapi/v1/algoOpenOrders (the initial guess, by REST
    convention with the DELETE cancel-all path) 400s with -5000. The real listing path is
    GET /fapi/v1/openAlgoOrders (Current All Algo Open Orders)."""
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'], captured['url'] = method, url
        return FakeResponse([])
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.open_algo_orders('BTCUSDT')
    assert captured['method'] == 'GET'
    assert '/fapi/v1/openAlgoOrders' in captured['url']
    assert '/fapi/v1/algoOpenOrders' not in captured['url']


def test_new_order_can_request_result_response_type(monkeypatch):
    """newOrderRespType=RESULT is required to get a real fill (avgPrice/executedQty) back
    synchronously for a MARKET order - the default ACK always reports executedQty "0"."""
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({'orderId': 1, 'avgPrice': '100.0', 'executedQty': '2.0', 'status': 'FILLED'})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.new_order('BTCUSDT', 'BUY', 'MARKET', quantity=2.0, new_client_order_id='sig1-E',
                new_order_resp_type='RESULT')
    assert 'newOrderRespType=RESULT' in captured['url']


def test_cancel_all_algo_open_orders_calls_the_right_endpoint(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'], captured['url'] = method, url
        return FakeResponse({})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.cancel_all_algo_open_orders('BTCUSDT')
    assert captured['method'] == 'DELETE'
    assert '/fapi/v1/algoOpenOrders' in captured['url']


# ---------------- income ----------------

def test_pnl_since_sums_only_the_three_relevant_income_types(monkeypatch):
    # tranId/time are set (and distinct) on every row - income_paginated's own de-dup key is
    # (tranId, time), and a real Binance response always carries both.
    rows = [{'tranId': 1, 'time': 100, 'incomeType': 'REALIZED_PNL', 'income': '30.0'},
            {'tranId': 2, 'time': 200, 'incomeType': 'COMMISSION', 'income': '-2.0'},
            {'tranId': 3, 'time': 300, 'incomeType': 'FUNDING_FEE', 'income': '-1.0'},
            {'tranId': 4, 'time': 400, 'incomeType': 'TRANSFER', 'income': '500.0'}]
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(rows))
    assert be.pnl_since('BTCUSDT', 1000) == pytest.approx(27.0)


# ---------------- AUDIT v3: symbol_filters - the FUTURES exchange's own tick/step/notional rules ----------------

_BTCUSDT_EXCHANGE_INFO = {'symbols': [
    {'symbol': 'BTCUSDT', 'filters': [
        {'filterType': 'PRICE_FILTER', 'tickSize': '0.10', 'minPrice': '556.80', 'maxPrice': '4529764'},
        {'filterType': 'LOT_SIZE', 'stepSize': '0.001', 'minQty': '0.001', 'maxQty': '1000'},
        {'filterType': 'MIN_NOTIONAL', 'notional': '100'},
        {'filterType': 'PERCENT_PRICE', 'multiplierUp': '1.0500', 'multiplierDown': '0.9500'},
    ]},
]}


def test_symbol_filters_parses_every_filter_type(monkeypatch):
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    f = be.symbol_filters('BTCUSDT')
    assert f['tick_size'] == 0.10
    assert f['min_price'] == 556.80
    assert f['max_price'] == 4529764.0
    assert f['step_size'] == 0.001
    assert f['min_qty'] == 0.001
    assert f['max_qty'] == 1000.0
    assert f['min_notional'] == 100.0
    assert f['multiplier_up'] == 1.05
    assert f['multiplier_down'] == 0.95


def test_symbol_filters_raises_for_an_unknown_symbol(monkeypatch):
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    with pytest.raises(RuntimeError):
        be.symbol_filters('NOPEUSDT')


def test_symbol_filters_caches_and_does_not_refetch_within_the_ttl(monkeypatch):
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    calls = []
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: calls.append(1) or FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    be.symbol_filters('BTCUSDT')
    be.symbol_filters('BTCUSDT')
    assert len(calls) == 1


# ---------------- symbol_tradable: real incident - PUMPUSDT listed but status SETTLING ----------------

def test_symbol_tradable_true_for_a_trading_symbol(monkeypatch):
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    info = {'symbols': [{'symbol': 'BTCUSDT', 'status': 'TRADING', 'filters': []}]}
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(info))
    assert be.symbol_tradable('BTCUSDT') is True


def test_symbol_tradable_false_for_a_non_trading_status(monkeypatch):
    """The real incident: PUMPUSDT was listed in testnet's exchangeInfo (so symbol_filters never
    errors) with status SETTLING, not TRADING - its ticker/price then returned {} instead of a
    clean error, surfacing as a bare KeyError deep in the entry flow."""
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    info = {'symbols': [{'symbol': 'PUMPUSDT', 'status': 'SETTLING', 'filters': []}]}
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(info))
    assert be.symbol_tradable('PUMPUSDT') is False


def test_symbol_tradable_false_for_a_symbol_absent_from_exchange_info_entirely(monkeypatch):
    be._exchange_info_cache['symbols'] = {}
    be._exchange_info_cache['t'] = 0.0
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    assert be.symbol_tradable('NOPEUSDT') is False


def test_ticker_price_raises_a_clear_error_instead_of_a_bare_keyerror(monkeypatch):
    """The real incident's exact shape: 200 OK, body {} - no 'price', no error code."""
    monkeypatch.setattr(be.S, 'request', lambda *a, **k: FakeResponse({}))
    with pytest.raises(RuntimeError, match='no price'):
        be.ticker_price('PUMPUSDT')


# ---------------- AUDIT v3 / Layer 5: -1021 (timestamp) gets a backoff retry, other codes don't ----------------

def test_invalid_timestamp_error_is_retried_with_a_fresh_timestamp(monkeypatch):
    calls = []

    def fake_request(method, url, headers=None, timeout=None):
        calls.append(url)
        if len(calls) == 1:
            return _err(be.ERR_INVALID_TIMESTAMP, "Timestamp for this request is outside of the recvWindow.")
        return FakeResponse({'dualSidePosition': False})
    monkeypatch.setattr(be.S, 'request', fake_request)
    monkeypatch.setattr(be.time, 'sleep', lambda *_: None)

    assert be.position_mode() is False
    assert len(calls) == 2  # retried once, then succeeded
    # both calls carry a timestamp param (recomputed fresh each attempt, not reused from a
    # closure) - a real clock/latency hiccup is exactly the case a fresh timestamp can fix.
    for url in calls:
        assert 'timestamp=' in url


def test_other_binance_api_errors_are_not_retried(monkeypatch):
    calls = []

    def fake_request(method, url, headers=None, timeout=None):
        calls.append(url)
        return _err(-4046, 'No need to change margin type.')
    monkeypatch.setattr(be.S, 'request', fake_request)

    with pytest.raises(be.BinanceAPIError):
        be._request('GET', '/fapi/v1/positionSide/dual')
    assert len(calls) == 1  # no retry - this error is deterministic, retrying can't help


def test_invalid_timestamp_still_raises_after_exhausting_retries(monkeypatch):
    monkeypatch.setattr(be.S, 'request',
                        lambda *a, **k: _err(be.ERR_INVALID_TIMESTAMP, 'Timestamp for this request is outside of the recvWindow.'))
    monkeypatch.setattr(be.time, 'sleep', lambda *_: None)

    with pytest.raises(be.BinanceAPIError):
        be._request('GET', '/fapi/v1/positionSide/dual', tries=3)


# ---------------- listenKey ----------------

def test_listen_key_lifecycle_uses_post_put_delete(monkeypatch):
    methods = []

    def fake_request(method, url, headers=None, params=None, timeout=None):
        methods.append(method)
        return FakeResponse({'listenKey': 'abc'})
    monkeypatch.setattr(be.S, 'request', fake_request)
    be.listen_key_start()
    be.listen_key_keepalive()
    be.listen_key_close()
    assert methods == ['POST', 'PUT', 'DELETE']
