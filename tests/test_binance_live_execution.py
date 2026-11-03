"""binance_live_execution.py: HMAC-signed access to the Binance futures LIVE (real-money) API,
plus the hard guard that blocks any write unless the target base URL is EXACTLY config.FUTURES_BASE
AND config.LIVE_TRADING_ENABLED is true. No real network access - every test mocks
binance_live_execution.S (the requests.Session)."""
import pytest

import binance_live_execution as live_be
import config


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'live-key')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 'live-secret')
    live_be._exchange_info_cache['symbols'] = {}
    live_be._exchange_info_cache['t'] = 0.0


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


def test_enabled_requires_the_flag_and_both_keys(monkeypatch):
    assert live_be.enabled() is True
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    assert live_be.enabled() is False
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', '')
    assert live_be.enabled() is False


# ---------------- THE guard: live base + LIVE_TRADING_ENABLED, both required ----------------

@pytest.mark.parametrize('method,path', [
    ('POST', '/fapi/v1/order'), ('PUT', '/fapi/v1/order'), ('DELETE', '/fapi/v1/order'),
    ('DELETE', '/fapi/v1/allOpenOrders'),
    ('POST', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOrder'), ('DELETE', '/fapi/v1/algoOpenOrders'),
    ('POST', '/fapi/v1/leverage'), ('POST', '/fapi/v1/marginType'),
])
def test_write_against_a_non_live_base_is_blocked(monkeypatch, method, path):
    def boom(*a, **k):
        raise AssertionError('must never reach the network - the guard must raise first')
    monkeypatch.setattr(live_be.S, 'request', boom)
    with pytest.raises(live_be.LiveTradingBlocked):
        live_be._request(method, path, base=config.BINANCE_TESTNET_BASE)  # the TESTNET base, on purpose


@pytest.mark.parametrize('method,path', [
    ('POST', '/fapi/v1/order'), ('DELETE', '/fapi/v1/allOpenOrders'), ('POST', '/fapi/v1/leverage'),
])
def test_write_against_the_live_base_is_still_blocked_if_the_env_flag_is_off(monkeypatch, method, path):
    """The single most important guard in this whole module: even a write aimed at the correct
    live base URL must be refused if LIVE_TRADING_ENABLED is not true - Telegram/mode state can
    never be the only thing standing between a bug and a real order."""
    def boom(*a, **k):
        raise AssertionError('must never reach the network - the guard must raise first')
    monkeypatch.setattr(live_be.S, 'request', boom)
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    with pytest.raises(live_be.LiveTradingBlocked):
        live_be._request(method, path, base=config.FUTURES_BASE)


def test_write_against_the_live_base_is_allowed_when_the_flag_is_on(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({})
    monkeypatch.setattr(live_be.S, 'request', fake_request)
    live_be._request('POST', '/fapi/v1/leverage', {'symbol': 'BTCUSDT', 'leverage': 10})  # default base = live
    assert config.FUTURES_BASE in captured['url']


def test_reads_also_require_the_flag_like_testnet_requires_execution_mode(monkeypatch):
    """enabled() (flag + both keys) gates EVERY call, reads included - the same pattern
    binance_execution.py already uses for EXECUTION_MODE. This is deliberate: there is no
    realistic deploy where LIVE_TRADING_ENABLED is left off while the live key env vars are set,
    so requiring the flag even for reads costs nothing and keeps one gate instead of two."""
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)

    def boom(*a, **k):
        raise AssertionError('must never reach the network - enabled() must raise first')
    monkeypatch.setattr(live_be.S, 'request', boom)
    with pytest.raises(RuntimeError):
        live_be.balance()


def test_new_order_round_trips_params(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['method'], captured['url'] = method, url
        return FakeResponse({'avgPrice': '100.5', 'executedQty': '2.0'})
    monkeypatch.setattr(live_be.S, 'request', fake_request)
    out = live_be.new_order('BTCUSDT', 'BUY', 'MARKET', quantity=2.0, new_client_order_id='sig1-E',
                            new_order_resp_type='RESULT')
    assert captured['method'] == 'POST'
    assert 'newClientOrderId=sig1-E' in captured['url']
    assert out['executedQty'] == '2.0'


def test_query_order_returns_none_for_no_such_order(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: _err(live_be.ERR_NO_SUCH_ORDER, 'Order does not exist.'))
    assert live_be.query_order('BTCUSDT', 'sig1-E') is None


def test_query_order_reraises_other_errors(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: _err(-9999, 'something else'))
    with pytest.raises(live_be.BinanceAPIError):
        live_be.query_order('BTCUSDT', 'sig1-E')


def test_cancel_order_treats_unknown_order_as_already_gone(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: _err(live_be.ERR_UNKNOWN_ORDER_SENT, 'Unknown order sent.'))
    assert live_be.cancel_order('BTCUSDT', 'sig1-E') is None


def test_set_margin_type_treats_no_need_to_change_as_success(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request',
                        lambda *a, **k: _err(live_be.ERR_NO_NEED_TO_CHANGE_MARGIN_TYPE, 'No need to change margin type.'))
    live_be.set_margin_type('BTCUSDT', 'ISOLATED')  # must not raise


def test_set_margin_type_reraises_other_errors(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: _err(-9999, 'boom'))
    with pytest.raises(live_be.BinanceAPIError):
        live_be.set_margin_type('BTCUSDT', 'ISOLATED')


def test_position_risk_filters_zero_amounts(monkeypatch):
    rows = [
        {'symbol': 'BTCUSDT', 'positionAmt': '0', 'entryPrice': '0', 'markPrice': '0', 'liquidationPrice': '0',
         'leverage': '10', 'marginType': 'isolated', 'unRealizedProfit': '0', 'updateTime': 1},
        {'symbol': 'ETHUSDT', 'positionAmt': '1.5', 'entryPrice': '2000', 'markPrice': '2010',
         'liquidationPrice': '1500', 'leverage': '10', 'marginType': 'isolated', 'unRealizedProfit': '15',
         'updateTime': 2},
    ]
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse(rows))
    out = live_be.position_risk()
    assert len(out) == 1 and out[0]['symbol'] == 'ETHUSDT'


# ---------------- exchangeInfo cache ----------------

_BTCUSDT_EXCHANGE_INFO = {'symbols': [{'symbol': 'BTCUSDT', 'filters': [
    {'filterType': 'PRICE_FILTER', 'tickSize': '0.10', 'minPrice': '1', 'maxPrice': '1000000'},
    {'filterType': 'LOT_SIZE', 'stepSize': '0.001', 'minQty': '0.001', 'maxQty': '1000'},
    {'filterType': 'MIN_NOTIONAL', 'notional': '100'},
]}]}


def test_symbol_filters_parses_and_caches(monkeypatch):
    calls = []
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: calls.append(1) or FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    f1 = live_be.symbol_filters('BTCUSDT')
    f2 = live_be.symbol_filters('BTCUSDT')
    assert f1['tick_size'] == 0.10 and f1['step_size'] == 0.001 and f1['min_notional'] == 100.0
    assert f2 == f1
    assert len(calls) == 1  # second call served from cache


def test_symbol_filters_raises_for_unknown_symbol(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    with pytest.raises(RuntimeError):
        live_be.symbol_filters('NOSUCHUSDT')


# ---------------- symbol_tradable: real incident - PUMPUSDT listed but status SETTLING ----------------

def test_symbol_tradable_true_for_a_trading_symbol(monkeypatch):
    info = {'symbols': [{'symbol': 'BTCUSDT', 'status': 'TRADING', 'filters': []}]}
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse(info))
    assert live_be.symbol_tradable('BTCUSDT') is True


def test_symbol_tradable_false_for_a_non_trading_status(monkeypatch):
    """Same real incident as binance_execution.py's testnet version, for the live path."""
    info = {'symbols': [{'symbol': 'PUMPUSDT', 'status': 'SETTLING', 'filters': []}]}
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse(info))
    assert live_be.symbol_tradable('PUMPUSDT') is False


def test_symbol_tradable_false_for_a_symbol_absent_entirely(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse(_BTCUSDT_EXCHANGE_INFO))
    assert live_be.symbol_tradable('NOSUCHUSDT') is False


def test_ticker_price_raises_a_clear_error_instead_of_a_bare_keyerror(monkeypatch):
    monkeypatch.setattr(live_be.S, 'request', lambda *a, **k: FakeResponse({}))
    with pytest.raises(RuntimeError, match='no price'):
        live_be.ticker_price('PUMPUSDT')


# ---------------- income pagination ----------------

def test_income_paginated_walks_past_the_1000_row_cap(monkeypatch):
    """Three full pages of 2 rows each (page_limit=2) then a partial final page - must stop
    exactly there, never loop forever, and return every row exactly once."""
    pages = [
        [{'tranId': 1, 'time': 100, 'incomeType': 'REALIZED_PNL', 'income': '1'},
         {'tranId': 2, 'time': 200, 'incomeType': 'REALIZED_PNL', 'income': '2'}],
        [{'tranId': 3, 'time': 300, 'incomeType': 'REALIZED_PNL', 'income': '3'},
         {'tranId': 4, 'time': 400, 'incomeType': 'REALIZED_PNL', 'income': '4'}],
        [{'tranId': 5, 'time': 500, 'incomeType': 'REALIZED_PNL', 'income': '5'}],  # partial - last page
    ]
    calls = {'n': 0}

    def fake_income(symbol=None, start_ms=None, end_ms=None, limit=1000):
        page = pages[calls['n']]
        calls['n'] += 1
        return page
    monkeypatch.setattr(live_be, 'income', fake_income)
    rows = live_be.income_paginated(symbol='BTCUSDT', start_ms=0, page_limit=2)
    assert [r['tranId'] for r in rows] == [1, 2, 3, 4, 5]
    assert calls['n'] == 3


def test_income_paginated_stops_on_empty_page(monkeypatch):
    monkeypatch.setattr(live_be, 'income', lambda **k: [])
    assert live_be.income_paginated(symbol='BTCUSDT', start_ms=0) == []


def test_income_paginated_deduplicates_boundary_rows(monkeypatch):
    pages = [
        [{'tranId': 1, 'time': 100, 'incomeType': 'REALIZED_PNL', 'income': '1'},
         {'tranId': 2, 'time': 200, 'incomeType': 'REALIZED_PNL', 'income': '2'}],
        [{'tranId': 2, 'time': 200, 'incomeType': 'REALIZED_PNL', 'income': '2'},  # repeated boundary row
         {'tranId': 3, 'time': 300, 'incomeType': 'REALIZED_PNL', 'income': '3'}],
        [{'tranId': 4, 'time': 400, 'incomeType': 'REALIZED_PNL', 'income': '4'}],  # partial - terminates
    ]
    calls = {'n': 0}

    def fake_income(symbol=None, start_ms=None, end_ms=None, limit=1000):
        page = pages[calls['n']]
        calls['n'] += 1
        return page
    monkeypatch.setattr(live_be, 'income', fake_income)
    rows = live_be.income_paginated(symbol='BTCUSDT', start_ms=0, page_limit=2)
    assert [r['tranId'] for r in rows] == [1, 2, 3, 4]


def test_pnl_since_sums_only_pnl_income_types(monkeypatch):
    rows = [
        {'tranId': 1, 'time': 100, 'incomeType': 'REALIZED_PNL', 'income': '10'},
        {'tranId': 2, 'time': 200, 'incomeType': 'COMMISSION', 'income': '-1'},
        {'tranId': 3, 'time': 300, 'incomeType': 'FUNDING_FEE', 'income': '-0.5'},
        {'tranId': 4, 'time': 400, 'incomeType': 'TRANSFER', 'income': '1000'},  # must be excluded
    ]
    monkeypatch.setattr(live_be, 'income_paginated', lambda **k: rows)
    assert live_be.pnl_since('BTCUSDT', 0) == pytest.approx(8.5)


# ---------------- startup permission check ----------------

def test_check_live_key_restrictions_ok_case(monkeypatch):
    monkeypatch.setattr(live_be, 'api_restrictions',
                        lambda: {'enableFutures': True, 'enableWithdrawals': False, 'ipRestrict': True})
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is True and reasons == []


def test_check_live_key_restrictions_futures_disabled(monkeypatch):
    monkeypatch.setattr(live_be, 'api_restrictions',
                        lambda: {'enableFutures': False, 'enableWithdrawals': False, 'ipRestrict': True})
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is False and any('futures' in r for r in reasons)


def test_check_live_key_restrictions_withdrawals_enabled(monkeypatch):
    monkeypatch.setattr(live_be, 'api_restrictions',
                        lambda: {'enableFutures': True, 'enableWithdrawals': True, 'ipRestrict': True})
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is False and any('withdrawal' in r for r in reasons)


def test_check_live_key_restrictions_not_ip_restricted(monkeypatch):
    monkeypatch.setattr(live_be, 'api_restrictions',
                        lambda: {'enableFutures': True, 'enableWithdrawals': False, 'ipRestrict': False})
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is False and any('IP' in r for r in reasons)


def test_check_live_key_restrictions_all_three_failing_reports_all(monkeypatch):
    monkeypatch.setattr(live_be, 'api_restrictions',
                        lambda: {'enableFutures': False, 'enableWithdrawals': True, 'ipRestrict': False})
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is False and len(reasons) == 3


def test_check_live_key_restrictions_fails_closed_on_exception(monkeypatch):
    def boom():
        raise RuntimeError('network blip')
    monkeypatch.setattr(live_be, 'api_restrictions', boom)
    ok, reasons = live_be.check_live_key_restrictions()
    assert ok is False and len(reasons) == 1 and 'network blip' in reasons[0]


def test_api_restrictions_hits_the_spot_base_not_futures(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=None):
        captured['url'] = url
        return FakeResponse({'enableFutures': True, 'enableWithdrawals': False, 'ipRestrict': True})
    monkeypatch.setattr(live_be.S, 'request', fake_request)
    live_be.api_restrictions()
    assert config.BINANCE_SPOT_API_BASE in captured['url']
    assert config.FUTURES_BASE not in captured['url']


def test_401_timestamp_error_is_retried(monkeypatch):
    calls = {'n': 0}

    def fake_request(method, url, headers=None, timeout=None):
        calls['n'] += 1
        if calls['n'] < 2:
            return _err(live_be.ERR_INVALID_TIMESTAMP, 'Timestamp outside recvWindow.')
        return FakeResponse({'dualSidePosition': False})
    monkeypatch.setattr(live_be.S, 'request', fake_request)
    assert live_be.position_mode() is False
    assert calls['n'] == 2
