r"""Signed access to the Binance USDⓈ-M Futures LIVE (real-money) API - execution engine, phase 3
of 3. Deliberately a SEPARATE module from binance_execution.py (testnet), NOT a shared client
class, because the existing testnet test suite monkeypatches that module's own `S` session object,
`_request` function and `_exchange_info_cache` dict directly - sharing a class between the two
would make those tests silently stop testing anything. Same free-function surface as
binance_execution.py by design (execution.py's ExecutionEngine logic - see that module - is
injected with either this module or binance_execution.py as its `be`, so the business logic is
shared even though this low-level HTTP/signing layer is a separate, independently-guarded copy).

HARD SAFETY GUARD (three independent layers, all re-checked at call time, never just assumed from
construction or from which module happens to call this one):
  1) Every write (POST/PUT/DELETE) goes through _request() below, which raises LiveTradingBlocked
     unless the target base URL is EXACTLY config.FUTURES_BASE.
  2) _request() ALSO raises LiveTradingBlocked unless config.LIVE_TRADING_ENABLED is true, checked
     fresh on every single call - Telegram (or a stale in-memory mode flag) can never override
     this env-controlled kill switch.
  3) This module uses its own separate credentials (BINANCE_LIVE_TRADE_API_KEY/SECRET) and never
     imports or reads BINANCE_API_KEY/SECRET (phase-1 read-only) or BINANCE_TESTNET_API_KEY/SECRET
     (phase-2 testnet) at all.
Neither binance_account.py's phase-1 guard nor binance_execution.py's phase-2 guard is touched by
this module in any way.

Endpoints: identical set to binance_execution.py (see that module's docstring for the full list
and the verified error codes) - this module targets the LIVE equivalents of every one of them,
plus one binance_account.py already implements for the phase-1 key:
  GET /sapi/v1/account/apiRestrictions   the LIVE key's own permissions (SAPI, hence the SPOT API
                                          base override) - used by the startup check: the live key
                                          must have futures trading enabled, withdrawals DISABLED,
                                          and be IP-restricted, or CONFIRM/AUTO mode is refused.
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

log = logging.getLogger('binance_live_execution')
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
    """Raised instead of ever sending a write request anywhere but config.FUTURES_BASE, or
    whenever config.LIVE_TRADING_ENABLED is not true - checked fresh on every call."""


class BinanceAPIError(RuntimeError):
    """A well-formed Binance error response ({"code": ..., "msg": ...}), with .code/.msg so
    callers can branch on the specific error instead of parsing text."""
    def __init__(self, code, msg):
        self.code = code
        self.msg = msg
        super().__init__(f'Binance API error {code}: {msg}')


def enabled():
    """True only when LIVE_TRADING_ENABLED=true and both live trade keys are present. The
    feature is simply off otherwise (default)."""
    return (config.LIVE_TRADING_ENABLED
            and bool(config.BINANCE_LIVE_TRADE_API_KEY) and bool(config.BINANCE_LIVE_TRADE_API_SECRET))


def _sign(params, secret):
    query = urlencode(params)
    sig = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    return query + '&signature=' + sig


def _request(method, path, params=None, base=None, signed=True, tries=3):
    """Every network call this module makes goes through here. `base` defaults to
    config.FUTURES_BASE - a write is blocked unconditionally unless `base` is EXACTLY
    config.FUTURES_BASE AND config.LIVE_TRADING_ENABLED is true, both checked before anything
    else (including before the enabled()/credentials check), so the guard can be exercised and
    tested on its own, same pattern as binance_execution.py's testnet guard."""
    base = base or config.FUTURES_BASE
    if method in ('POST', 'PUT', 'DELETE') and any(p.match(path) for p in _GUARDED_PATH_PATTERNS):
        if base != config.FUTURES_BASE:
            raise LiveTradingBlocked(f'{method} {path} against {base} is blocked - live trading only targets '
                                      f'{config.FUTURES_BASE}')
        if not config.LIVE_TRADING_ENABLED:
            raise LiveTradingBlocked(f'{method} {path} is blocked - LIVE_TRADING_ENABLED is not true')
    if not enabled():
        raise RuntimeError('Binance live execution is not configured (LIVE_TRADING_ENABLED/live trade keys)')
    params = dict(params or {})
    headers = {'X-MBX-APIKEY': config.BINANCE_LIVE_TRADE_API_KEY}
    url = base + path
    last = None
    for attempt in range(tries):
        try:
            if signed:
                params['timestamp'] = int(time.time() * 1000)
                params.setdefault('recvWindow', 10000)
                full_url = url + '?' + _sign(params, config.BINANCE_LIVE_TRADE_API_SECRET)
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
                    health.record_api_error('live', method, path, body['code'])  # T0.4: record-only
                    raise BinanceAPIError(body['code'], body.get('msg', ''))
                r.raise_for_status()
            return r.json() if r.text else {}
        except BinanceAPIError as e:
            if e.code == ERR_INVALID_TIMESTAMP and attempt < tries - 1:
                last = e
                time.sleep(1 + attempt)
                continue
            raise
        except Exception as e:
            last = e
            time.sleep(1 + attempt)
    raise RuntimeError(f'Binance live request failed {method} {path}: {scrub(last)}')


# ---- account snapshot (reads) ----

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
    """Same defense-in-depth as binance_execution.py's testnet version: a symbol listed but not
    currently TRADING (see symbol_tradable - callers should check that FIRST) can make this
    endpoint return 200 with no 'price' key instead of erroring - raise a clear RuntimeError
    rather than let a bare KeyError propagate."""
    body = _request('GET', '/fapi/v1/ticker/price', {'symbol': symbol}, signed=False)
    if 'price' not in body:
        raise RuntimeError(f'ticker/price for {symbol} returned no price (got {body!r}) - '
                           f'likely not tradable right now')
    return float(body['price'])


# ---- symbol filters ----

_exchange_info_cache = {'t': 0.0, 'symbols': {}}
EXCHANGE_INFO_CACHE_SECONDS = 3600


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
    """True only if the LIVE account's own exchangeInfo lists the symbol with status TRADING -
    same real-incident rationale as binance_execution.py's testnet version: a symbol can be
    present (so symbol_filters never errors) with a non-TRADING status, which can make a
    ticker/price lookup return something malformed instead of a clean error."""
    info = _load_exchange_info().get(symbol)
    return bool(info) and info.get('status') == 'TRADING'


def symbol_filters(symbol):
    """Straight from the LIVE account's own /fapi/v1/exchangeInfo - never assumed from testnet or
    spot (same real-incident rationale as binance_execution.py's testnet version)."""
    symbols = _load_exchange_info()
    if symbol not in symbols:
        raise RuntimeError(f'{symbol} not found in live exchangeInfo')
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
    rows = _request('GET', '/fapi/v1/leverageBracket', {'symbol': symbol})
    row = rows[0] if rows and isinstance(rows, list) else {}
    return row.get('brackets', [])


def max_leverage_for_notional(symbol, notional):
    brackets = leverage_brackets(symbol)
    best = 1
    for b in brackets:
        floor, cap = float(b.get('notionalFloor', 0)), float(b.get('notionalCap', float('inf')))
        if floor <= notional <= cap:
            return int(b['initialLeverage'])
        best = max(best, int(b.get('initialLeverage', 1)))
    return best


# ---- margin type / leverage (writes) ----

def set_margin_type(symbol, margin_type='ISOLATED'):
    try:
        _request('POST', '/fapi/v1/marginType', {'symbol': symbol, 'marginType': margin_type})
    except BinanceAPIError as e:
        if e.code != ERR_NO_NEED_TO_CHANGE_MARGIN_TYPE:
            raise


def set_leverage(symbol, leverage):
    return _request('POST', '/fapi/v1/leverage', {'symbol': symbol, 'leverage': int(leverage)})


# ---- plain orders (writes) ----

def new_order(symbol, side, order_type, quantity=None, price=None, reduce_only=None,
             time_in_force=None, new_client_order_id=None, position_side=None, new_order_resp_type=None):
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
    """NOTE: cancels EVERY open plain order for `symbol`, including a human's own manual orders -
    exactly the blanket behavior execution.py's ExecutionEngine must NEVER invoke for the live
    context (it scopes cancellation to this signal's own clientOrderId prefix instead; see
    _cancel_all_bot_orders in execution.py). Kept here, matching binance_execution.py's testnet
    surface, only so a caller that explicitly wants the real Binance "cancel all" endpoint can -
    nothing in this phase's live engine calls it."""
    return _request('DELETE', '/fapi/v1/allOpenOrders', {'symbol': symbol})


# ---- algo orders (writes) ----

def new_algo_order(symbol, side, algo_type, trigger_price=None, close_position=None, quantity=None,
                   reduce_only=None, working_type='CONTRACT_PRICE', client_algo_id=None, position_side=None):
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
    return _request('GET', '/fapi/v1/openAlgoOrders', {'symbol': symbol})


def cancel_algo_order(client_algo_id):
    try:
        return _request('DELETE', '/fapi/v1/algoOrder', {'clientAlgoId': client_algo_id})
    except BinanceAPIError as e:
        if e.code in (ERR_NO_SUCH_ORDER, ERR_UNKNOWN_ORDER_SENT):
            return None
        raise


def cancel_all_algo_open_orders(symbol):
    """See cancel_all_open_orders's note above - same blanket-scope caveat, same reason nothing in
    this phase's live engine calls it."""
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


def income_paginated(symbol=None, start_ms=None, end_ms=None, page_limit=1000, max_pages=1000):
    """Every income row in [start_ms, end_ms], walking forward past the 1000-row-per-call cap by
    re-querying from just after the last row's own time each time a full page comes back (a
    partial page means there is nothing more to fetch). Rows are returned in the order Binance
    gives them (ascending time); de-duplicates on (tranId, time) in case a boundary row is ever
    repeated across two pages. max_pages is a hard stop (default 1,000,000 rows) so a bug can
    never turn this into an infinite loop against a live account."""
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
            break  # defensive: no forward progress - stop rather than loop
        cursor = last_time + 1
    return all_rows


INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}


def pnl_since(symbol, start_ms, end_ms=None):
    rows = income_paginated(symbol=symbol, start_ms=start_ms, end_ms=end_ms)
    return sum(float(r['income']) for r in rows if r.get('incomeType') in INCOME_TYPES_FOR_PNL)


# ---- API key permissions (the startup check gating CONFIRM/AUTO) ----

def api_restrictions():
    """The LIVE trade key's own permissions (GET /sapi/v1/account/apiRestrictions - SAPI, hence
    the SPOT API base override, same endpoint binance_account.py already uses for the phase-1
    key). Read-only; never logs or returns the key/secret themselves."""
    return _request('GET', '/sapi/v1/account/apiRestrictions', base=config.BINANCE_SPOT_API_BASE)


def check_live_key_restrictions():
    """(ok: bool, reasons: list[str]) - ok is True only if the live trade key has futures trading
    ENABLED, withdrawals DISABLED, and is IP-restricted. `reasons` lists every failed condition
    (empty if ok). Any failure (network error, missing field, wrong permission) fails CLOSED -
    this never raises; callers treat an exception from here the same as ok=False."""
    try:
        r = api_restrictions()
    except Exception as e:
        return False, [f'apiRestrictions check failed: {e}']
    reasons = []
    if not r.get('enableFutures'):
        reasons.append('futures trading is not enabled on this key')
    if r.get('enableWithdrawals'):
        reasons.append('withdrawals are enabled on this key - must be disabled')
    if not r.get('ipRestrict'):
        reasons.append('this key is not IP-restricted')
    return (len(reasons) == 0), reasons


# ---- listenKey lifecycle ----

def listen_key_start():
    return _request('POST', '/fapi/v1/listenKey', signed=False)['listenKey']


def listen_key_keepalive():
    _request('PUT', '/fapi/v1/listenKey', signed=False)


def listen_key_close():
    _request('DELETE', '/fapi/v1/listenKey', signed=False)
