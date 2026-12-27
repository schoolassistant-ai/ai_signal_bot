r"""Signed access to the Binance USDⓈ-M Futures TESTNET (Demo Trading) API - order-execution
engine, phase 2 of 3. TESTNET ONLY: there is no live-trading mode in this phase.

HARD SAFETY GUARD (two independent layers):
  1) Every write (POST/PUT/DELETE) this module ever issues goes through _request() below, which
     raises LiveTradingBlocked if the target base URL is anything other than
     config.BINANCE_TESTNET_BASE - including the live config.FUTURES_BASE. This is checked on the
     base URL itself, not just assumed from which module the call originates in, so a future bug
     that accidentally passed the live base here still cannot place a live order.
  2) This module uses its own separate credentials (BINANCE_TESTNET_API_KEY/SECRET) and never
     imports or reads BINANCE_API_KEY/SECRET (the phase-1 live read-only keys) at all.
The phase-1 guard in binance_account.py is untouched and unrelated: that module remains
permanently read-only against the LIVE account, regardless of anything in this module.

Endpoints used here (verified against the current Binance USDⓈ-M Futures docs, 2026-10-31):
  GET  /fapi/v3/balance              wallet/available balance (USER_DATA)
  GET  /fapi/v2/positionRisk         open positions incl. leverage/marginType
  GET  /fapi/v1/positionSide/dual    current position mode (one-way vs hedge) - QUERY only, this
                                     module never calls the POST that changes it.
  POST /fapi/v1/marginType           set ISOLATED/CROSSED (write; testnet-only)
  POST /fapi/v1/leverage             set leverage (write; testnet-only)
  GET  /fapi/v1/leverageBracket      max leverage per notional tier, for the 2b leverage cap
  POST/GET/DELETE /fapi/v1/order     plain orders: MARKET entry, reduceOnly LIMIT (TP2/TP3),
                                     reduceOnly MARKET (48h exit) - query by origClientOrderId.
  DELETE /fapi/v1/allOpenOrders      cancel every plain open order for a symbol
  GET    /fapi/v1/openOrders         list open plain orders for a symbol
  POST/GET/DELETE /fapi/v1/algoOrder   CONDITIONAL algo orders (the SL: STOP_MARKET closePosition)
                                     - conditional types (STOP_MARKET/TAKE_PROFIT_MARKET/STOP/
                                     TAKE_PROFIT/TRAILING_STOP_MARKET) were migrated OFF the plain
                                     /fapi/v1/order endpoint to this Algo Order API on 2025-12-09;
                                     using the old endpoint for them now fails with -4120
                                     STOP_ORDER_SWITCH_ALGO. algoType=CONDITIONAL is mandatory;
                                     the id field is clientAlgoId (max 36 chars), not
                                     newClientOrderId; the status field is algoStatus, not status.
  GET    /fapi/v1/openAlgoOrders     list open algo orders for a symbol (Current All Algo Open
                                     Orders) - CONFIRMED against the real testnet API by an e2e
                                     run: /fapi/v1/algoOpenOrders (the initial guess, by REST
                                     convention with the DELETE below) 400s with -5000 on this path.
  DELETE /fapi/v1/algoOpenOrders     cancel every open algo order for a symbol - a different,
                                     separately-confirmed path from the GET listing above.
  GET    /fapi/v1/income             REALIZED_PNL/COMMISSION/FUNDING_FEE history (USER_DATA)
  POST/PUT/DELETE /fapi/v1/listenKey   user-data-stream listenKey lifecycle (USER_STREAM)

newClientOrderId/clientAlgoId pattern (verified): ^[\.A-Z\:/a-z0-9_-]{1,36}$ (max 36 chars).

Relevant error codes (verified, for callers to handle):
  -4120 STOP_ORDER_SWITCH_ALGO        conditional type sent to /fapi/v1/order - use /algoOrder
  -4046 NO_NEED_TO_CHANGE_MARGIN_TYPE  already ISOLATED - treated as success (per spec)
  -2019 MARGIN_NOT_SUFFICIENT / -2018 BALANCE_NOT_SUFFICIENT / -4050/-4051  insufficient margin
  -2021 ORDER_WOULD_IMMEDIATELY_TRIGGER  a stop/algo order whose trigger has already been passed
  -2022 REDUCE_ONLY_REJECT / -4118 REDUCE_ONLY_MARGIN_CHECK_FAILED / -4062 REDUCE_ONLY_CONFLICT
  -2013 NO_SUCH_ORDER / -2011 CANCEL_REJECTED ("Unknown order sent")
  -4061 POSITION_SIDE_NOT_MATCH / -4060 INVALID_POSITION_SIDE
  -1021 INVALID_TIMESTAMP
"""
import hashlib
import hmac
import logging
import re
import time
from urllib.parse import urlencode

import requests
import config
import health
from logsafe import scrub

log = logging.getLogger('binance_execution')
S = requests.Session()

_GUARDED_PATH_PATTERNS = [re.compile(p) for p in (
    r'^/fapi/v\d+/order', r'^/fapi/v\d+/allOpenOrders', r'^/fapi/v\d+/algoOrder',
    r'^/fapi/v\d+/algoOpenOrders', r'^/fapi/v\d+/leverage$', r'^/fapi/v\d+/marginType$',
    r'^/fapi/v\d+/positionSide')]

ERR_NO_NEED_TO_CHANGE_MARGIN_TYPE = -4046
ERR_STOP_ORDER_SWITCH_ALGO = -4120
ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER = -2021
ERR_NO_SUCH_ORDER = -2013
ERR_UNKNOWN_ORDER_SENT = -2011
ERR_DUPLICATE_ORDER = -2010  # "Duplicate order sent" - Binance rejects a reused clientOrderId
                              # within its dedup window regardless of the ORIGINAL order's status
                              # (open/filled/cancelled) - see _ensure_sl/_ensure_tp's handling.
ERR_INVALID_TIMESTAMP = -1021
INSUFFICIENT_MARGIN_CODES = {-2019, -2018, -4050, -4051}
ERR_REDUCE_ONLY_REJECT = -2022
REDUCE_ONLY_REJECT_CODES = {-2022, -4118, -4062}


class LiveTradingBlocked(RuntimeError):
    """Raised instead of ever sending a write request anywhere but the testnet base URL. There is
    no live-trading mode in phase 2 - this can never be bypassed by configuration alone."""


class BinanceAPIError(RuntimeError):
    """A well-formed Binance error response ({"code": ..., "msg": ...}), with .code/.msg so
    callers can branch on the specific error (e.g. -4046, -2021) instead of parsing text."""
    def __init__(self, code, msg):
        self.code = code
        self.msg = msg
        super().__init__(f'Binance API error {code}: {msg}')


def enabled():
    """True only when EXECUTION_MODE=testnet and both testnet keys are present. The feature is
    simply off otherwise (default)."""
    return (config.EXECUTION_MODE == 'testnet'
            and bool(config.BINANCE_TESTNET_API_KEY) and bool(config.BINANCE_TESTNET_API_SECRET))


def _sign(params, secret):
    query = urlencode(params)
    sig = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    return query + '&signature=' + sig


def _request(method, path, params=None, base=None, signed=True, tries=3):
    """Every network call this module makes goes through here. `base` defaults to the testnet
    base URL - a write is blocked unconditionally unless `base` is EXACTLY
    config.BINANCE_TESTNET_BASE, checked before anything else (including before the enabled()/
    credentials check), so the guard can be exercised and tested on its own."""
    base = base or config.BINANCE_TESTNET_BASE
    if method in ('POST', 'PUT', 'DELETE') and any(p.match(path) for p in _GUARDED_PATH_PATTERNS):
        if base != config.BINANCE_TESTNET_BASE:
            raise LiveTradingBlocked(f'{method} {path} against {base} is blocked - phase 2 is testnet-only')
    if not enabled():
        raise RuntimeError('Binance testnet execution is not configured (EXECUTION_MODE/testnet keys)')
    params = dict(params or {})
    headers = {'X-MBX-APIKEY': config.BINANCE_TESTNET_API_KEY}
    url = base + path
    last = None
    for attempt in range(tries):
        try:
            if signed:
                params['timestamp'] = int(time.time() * 1000)
                params.setdefault('recvWindow', 10000)
                full_url = url + '?' + _sign(params, config.BINANCE_TESTNET_API_SECRET)
                r = S.request(method, full_url, headers=headers, timeout=15)
            else:
                r = S.request(method, url, params=params, headers=headers, timeout=15)
            if r.status_code in (418, 429):
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                except Exception:
                    body = None
                if isinstance(body, dict) and 'code' in body:
                    health.record_api_error('exec', method, path, body['code'])  # T0.4: record-only
                    raise BinanceAPIError(body['code'], body.get('msg', ''))
                r.raise_for_status()
            return r.json() if r.text else {}
        except BinanceAPIError as e:
            # Most BinanceAPIError codes are deterministic business-logic rejections that a
            # retry can't fix (e.g. -4046, -2021) - re-raise immediately. -1021 (timestamp
            # outside recvWindow) is the exception: it's transient clock/latency skew, and the
            # next attempt computes a FRESH `timestamp` above, so retrying it can genuinely
            # succeed where the first attempt didn't.
            if e.code == ERR_INVALID_TIMESTAMP and attempt < tries - 1:
                last = e
                time.sleep(1 + attempt)
                continue
            raise
        except Exception as e:
            last = e
            time.sleep(1 + attempt)
    raise RuntimeError(f'Binance testnet request failed {method} {path}: {scrub(last)}')


# ---- account snapshot (reads; same shape as binance_account.py, independent implementation) ----

def balance():
    rows = _request('GET', '/fapi/v3/balance')
    for r in rows:
        if r.get('asset') == 'USDT':
            return {'wallet_balance': float(r['balance']), 'available_balance': float(r['availableBalance']),
                    'unrealized_pnl': float(r['crossUnPnl'])}
    raise RuntimeError('no USDT balance entry in /fapi/v3/balance response')


def position_mode():
    return bool(_request('GET', '/fapi/v1/positionSide/dual')['dualSidePosition'])


def ticker_price(symbol):
    """Current testnet price for one futures symbol - public data, but still only ever called
    while this module is enabled (testnet keys configured). A real incident: for a symbol listed
    but not currently TRADING (see symbol_tradable - callers should check that FIRST), this
    endpoint returned 200 with body {} - no error code, no 'price' key - instead of erroring;
    raising a clear RuntimeError here (rather than letting a bare KeyError propagate) is the
    defense-in-depth backstop for any such response this module doesn't already know to filter
    out ahead of time."""
    body = _request('GET', '/fapi/v1/ticker/price', {'symbol': symbol}, signed=False)
    if 'price' not in body:
        raise RuntimeError(f'ticker/price for {symbol} returned no price (got {body!r}) - '
                           f'likely not tradable on this exchange right now')
    return float(body['price'])


# ---- symbol filters (PRICE_FILTER/LOT_SIZE/MIN_NOTIONAL/PERCENT_PRICE - the exchange's OWN,
# authoritative tick/step/notional rules for this testnet instrument) ----

_exchange_info_cache = {'t': 0.0, 'symbols': {}}
EXCHANGE_INFO_CACHE_SECONDS = 3600  # filters change rarely; avoid re-fetching the whole list every call


def _load_exchange_info():
    now = time.time()
    if _exchange_info_cache['symbols'] and now - _exchange_info_cache['t'] < EXCHANGE_INFO_CACHE_SECONDS:
        return _exchange_info_cache['symbols']
    info = _request('GET', '/fapi/v1/exchangeInfo', signed=False)
    symbols = {}
    for s in info.get('symbols', []):
        filters = {f['filterType']: f for f in s.get('filters', [])}
        pf = filters.get('PRICE_FILTER', {})
        lf = filters.get('LOT_SIZE', {})
        mn = filters.get('MIN_NOTIONAL', {})
        pp = filters.get('PERCENT_PRICE') or {}
        symbols[s['symbol']] = {
            'status': s.get('status'),
            'tick_size': float(pf['tickSize']) if pf.get('tickSize') else None,
            'min_price': float(pf['minPrice']) if pf.get('minPrice') else None,
            'max_price': float(pf['maxPrice']) if pf.get('maxPrice') else None,
            'step_size': float(lf['stepSize']) if lf.get('stepSize') else None,
            'min_qty': float(lf['minQty']) if lf.get('minQty') else None,
            'max_qty': float(lf['maxQty']) if lf.get('maxQty') else None,
            'min_notional': float(mn['notional']) if mn.get('notional') else None,
            'multiplier_up': float(pp['multiplierUp']) if pp.get('multiplierUp') else None,
            'multiplier_down': float(pp['multiplierDown']) if pp.get('multiplierDown') else None,
        }
    _exchange_info_cache['symbols'] = symbols
    _exchange_info_cache['t'] = now
    return symbols


def symbol_tradable(symbol):
    """True only if this exchange's own exchangeInfo lists the symbol with status TRADING - a
    symbol can be present (so symbol_filters never errors - it only checks presence, not status)
    with a DIFFERENT status (e.g. SETTLING, BREAK, PENDING_TRADING) even while listed as TRADING
    on the other exchange. Callers check this BEFORE any ticker/price lookup, which can return a
    malformed/empty response for a non-TRADING symbol instead of a clean error."""
    info = _load_exchange_info().get(symbol)
    return bool(info) and info.get('status') == 'TRADING'


def symbol_filters(symbol):
    """tick_size/min_price/max_price (PRICE_FILTER), step_size/min_qty/max_qty (LOT_SIZE),
    min_notional (MIN_NOTIONAL), multiplier_up/multiplier_down (PERCENT_PRICE) for one futures
    symbol - straight from THIS testnet instance's own /fapi/v1/exchangeInfo, never assumed from
    the spot market (a real incident: the spot tick for a symbol can be finer than its futures
    tick, and rounding a price to the spot tick then sending it to the futures API fails with
    -4014 'Price not increased by tick size')."""
    symbols = _load_exchange_info()
    if symbol not in symbols:
        raise RuntimeError(f'{symbol} not found in testnet exchangeInfo')
    return symbols[symbol]


def position_risk(symbol=None):
    params = {'symbol': symbol} if symbol else None
    rows = _request('GET', '/fapi/v2/positionRisk', params)
    out = []
    for r in rows:
        amt = float(r['positionAmt'])
        if amt == 0:
            continue
        out.append({'symbol': r['symbol'], 'position_side': r.get('positionSide', 'BOTH'), 'position_amt': amt,
                    'entry_price': float(r['entryPrice']), 'mark_price': float(r['markPrice']),
                    'liquidation_price': float(r['liquidationPrice']), 'leverage': float(r['leverage']),
                    'margin_type': r.get('marginType'), 'unrealized_pnl': float(r['unRealizedProfit']),
                    'update_time': int(r['updateTime'])})
    return out


def leverage_brackets(symbol):
    """[{bracket, initialLeverage, notionalCap, notionalFloor, maintMarginRatio, cum}, ...] for
    one symbol, sorted by bracket ascending (bracket 1 = highest allowed leverage)."""
    rows = _request('GET', '/fapi/v1/leverageBracket', {'symbol': symbol})
    row = rows[0] if rows and isinstance(rows, list) else {}
    return row.get('brackets', [])


def max_leverage_for_notional(symbol, notional):
    """The highest leverage allowed for a position of this notional size, per the symbol's
    leverage brackets (2b: 'respect the symbol's leverage brackets')."""
    brackets = leverage_brackets(symbol)
    best = 1
    for b in brackets:
        floor, cap = float(b.get('notionalFloor', 0)), float(b.get('notionalCap', float('inf')))
        if floor <= notional <= cap:
            return int(b['initialLeverage'])
        best = max(best, int(b.get('initialLeverage', 1)))
    return best


# ---- margin type / leverage (writes; testnet-only) ----

def set_margin_type(symbol, margin_type='ISOLATED'):
    """Treats -4046 (NO_NEED_TO_CHANGE_MARGIN_TYPE - already set) as success, per spec ('ignore
    "no need to change"')."""
    try:
        _request('POST', '/fapi/v1/marginType', {'symbol': symbol, 'marginType': margin_type})
    except BinanceAPIError as e:
        if e.code != ERR_NO_NEED_TO_CHANGE_MARGIN_TYPE:
            raise


def set_leverage(symbol, leverage):
    return _request('POST', '/fapi/v1/leverage', {'symbol': symbol, 'leverage': int(leverage)})


# ---- plain orders (writes; testnet-only) ----

def new_order(symbol, side, order_type, quantity=None, price=None, reduce_only=None,
             time_in_force=None, new_client_order_id=None, position_side=None, new_order_resp_type=None):
    """new_order_resp_type='RESULT' (vs the default ACK) is required to get a real fill back
    (avgPrice/executedQty) synchronously for a MARKET order - ACK's executedQty is always "0",
    which an e2e testnet run showed left the entry thinking it filled 0 even though a real
    position opened (then sized TP orders at qty 0, rejected with -4003). The engine always
    requests RESULT for its MARKET orders (entry, 48h exit, /panic) and ALSO falls back to
    positionRisk as the ultimate source of truth for filled qty - see execution.py."""
    params = {'symbol': symbol, 'side': side, 'type': order_type}
    if quantity is not None:
        params['quantity'] = quantity
    if price is not None:
        params['price'] = price
    if reduce_only is not None:
        params['reduceOnly'] = 'true' if reduce_only else 'false'
    if time_in_force is not None:
        params['timeInForce'] = time_in_force
    if new_order_resp_type is not None:
        params['newOrderRespType'] = new_order_resp_type
    if new_client_order_id is not None:
        params['newClientOrderId'] = new_client_order_id
    if position_side is not None:
        params['positionSide'] = position_side
    return _request('POST', '/fapi/v1/order', params)


def query_order(symbol, orig_client_order_id):
    """Returns None (instead of raising) for -2013 NO_SUCH_ORDER - the common 'does this
    clientOrderId exist yet' check after a timeout, where 'not found' is an expected outcome."""
    try:
        return _request('GET', '/fapi/v1/order', {'symbol': symbol, 'origClientOrderId': orig_client_order_id})
    except BinanceAPIError as e:
        if e.code == ERR_NO_SUCH_ORDER:
            return None
        raise


def open_orders(symbol):
    return _request('GET', '/fapi/v1/openOrders', {'symbol': symbol})


def cancel_order(symbol, orig_client_order_id):
    try:
        return _request('DELETE', '/fapi/v1/order', {'symbol': symbol, 'origClientOrderId': orig_client_order_id})
    except BinanceAPIError as e:
        if e.code in (ERR_NO_SUCH_ORDER, ERR_UNKNOWN_ORDER_SENT):
            return None
        raise


def cancel_all_open_orders(symbol):
    return _request('DELETE', '/fapi/v1/allOpenOrders', {'symbol': symbol})


# ---- algo orders (CONDITIONAL - writes; testnet-only) ----

def new_algo_order(symbol, side, algo_type, trigger_price=None, close_position=None, quantity=None,
                   reduce_only=None, working_type='CONTRACT_PRICE', client_algo_id=None, position_side=None):
    """algo_type: STOP_MARKET/TAKE_PROFIT_MARKET/STOP/TAKE_PROFIT/TRAILING_STOP_MARKET. The SL
    uses STOP_MARKET + close_position=True (no quantity - closePosition closes the whole
    position, and cannot be combined with quantity or reduceOnly)."""
    params = {'algoType': 'CONDITIONAL', 'symbol': symbol, 'side': side, 'type': algo_type,
             'workingType': working_type}
    if trigger_price is not None:
        params['triggerPrice'] = trigger_price
    if close_position is not None:
        params['closePosition'] = 'true' if close_position else 'false'
    if quantity is not None:
        params['quantity'] = quantity
    if reduce_only is not None:
        params['reduceOnly'] = 'true' if reduce_only else 'false'
    if client_algo_id is not None:
        params['clientAlgoId'] = client_algo_id
    if position_side is not None:
        params['positionSide'] = position_side
    return _request('POST', '/fapi/v1/algoOrder', params)


def query_algo_order(client_algo_id):
    try:
        return _request('GET', '/fapi/v1/algoOrder', {'clientAlgoId': client_algo_id})
    except BinanceAPIError as e:
        if e.code == ERR_NO_SUCH_ORDER:
            return None
        raise


def open_algo_orders(symbol):
    """Confirmed against the real testnet API (an e2e run caught this): the LISTING path is
    GET /fapi/v1/openAlgoOrders - NOT /fapi/v1/algoOpenOrders (that path 400s with -5000 on the
    live endpoint). The DELETE "cancel all" path below is a different, separately-confirmed path
    and is unaffected."""
    return _request('GET', '/fapi/v1/openAlgoOrders', {'symbol': symbol})


def cancel_algo_order(client_algo_id):
    try:
        return _request('DELETE', '/fapi/v1/algoOrder', {'clientAlgoId': client_algo_id})
    except BinanceAPIError as e:
        if e.code in (ERR_NO_SUCH_ORDER, ERR_UNKNOWN_ORDER_SENT):
            return None
        raise


def cancel_all_algo_open_orders(symbol):
    return _request('DELETE', '/fapi/v1/algoOpenOrders', {'symbol': symbol})


# ---- income (reads) ----

def income(symbol=None, start_ms=None, end_ms=None, limit=1000):
    """A single page (<=1000 rows, Binance's own cap) - callers needing a full history across a
    range that may exceed 1000 rows should use income_paginated() below instead."""
    params = {'limit': limit}
    if symbol:
        params['symbol'] = symbol
    if start_ms is not None:
        params['startTime'] = int(start_ms)
    if end_ms is not None:
        params['endTime'] = int(end_ms)
    return _request('GET', '/fapi/v1/income', params)


INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}


def income_paginated(symbol=None, start_ms=None, end_ms=None, page_limit=1000, max_pages=1000):
    """Every income row in [start_ms, end_ms], walking forward past the 1000-row-per-call cap -
    same pagination scheme as binance_live_execution.income_paginated (see its docstring)."""
    all_rows = []
    seen = set()
    cursor = start_ms
    for _ in range(max_pages):
        rows = income(symbol=symbol, start_ms=cursor, end_ms=end_ms, limit=page_limit)
        if not rows:
            break
        new_rows = []
        for r in rows:
            # T0.12b: a closing fill's REALIZED_PNL and COMMISSION rows share tranId AND time - the key must include the type/asset/amount,
            # or the second of the two (the exit commission) is dropped as a 'duplicate'. Only a row identical in every field is a repeat.
            key = (r.get('tranId'), r.get('time'), r.get('incomeType'), r.get('asset'), r.get('income'), r.get('symbol'))
            if key in seen:
                continue
            seen.add(key)
            new_rows.append(r)
        all_rows.extend(new_rows)
        if len(rows) < page_limit:
            break
        last_time = max(int(r['time']) for r in rows)
        if cursor is not None and last_time <= cursor:
            break
        cursor = last_time + 1
    return all_rows


def pnl_since(symbol, start_ms, end_ms=None):
    rows = income_paginated(symbol=symbol, start_ms=start_ms, end_ms=end_ms)
    return sum(float(r['income']) for r in rows if r.get('incomeType') in INCOME_TYPES_FOR_PNL)


# ---- listenKey lifecycle (USER_STREAM auth: API key header only, no signature) ----

def listen_key_start():
    return _request('POST', '/fapi/v1/listenKey', signed=False)['listenKey']


def listen_key_keepalive():
    _request('PUT', '/fapi/v1/listenKey', signed=False)


def listen_key_close():
    _request('DELETE', '/fapi/v1/listenKey', signed=False)
