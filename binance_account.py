"""Read-only signed access to the Binance USDⓈ-M Futures ACCOUNT api (account sync, phase 1 of 3).

HARD SAFETY GUARD: every network call in this module goes through _request() below, which raises
OrderPlacementBlocked instead of ever sending a write (POST/PUT/DELETE) to an order, algo-order,
leverage, margin-type or position-side-mode endpoint - phase 1 is permanently read-only. The only
non-GET calls this module ever makes are the three listenKey lifecycle verbs (POST/PUT/DELETE
/fapi/v1/listenKey), which only start/renew/close a user-data-stream subscription and place no
order; they go through the exact same guarded _request() as everything else, so the guard can
never accidentally be bypassed by a future change to the guarded-path list alone.

BINANCE_API_KEY/BINANCE_API_SECRET come from the environment (config.py) and are never logged,
printed or persisted anywhere by this module. If either is missing, enabled() is False and every
caller is expected to treat the whole feature as off (fall back to the pre-existing behavior).

Endpoints used here (verified against the current Binance USDⓈ-M Futures API docs - see the PR
description for what was checked):
  GET  /fapi/v3/balance            wallet/available balance, unrealized PnL (USER_DATA)
  GET  /fapi/v2/positionRisk       open positions incl. leverage/marginType - v2, not v3: the
                                    newer v3 response DROPPED leverage/marginType/isAutoAddMargin,
                                    which the account-sync feature needs, so v2 is used instead.
  GET  /fapi/v1/positionSide/dual  current position mode (one-way vs hedge)
  GET  /fapi/v1/income             REALIZED_PNL/COMMISSION/FUNDING_FEE history (USER_DATA)
  POST/PUT/DELETE /fapi/v1/listenKey   user-data-stream listenKey lifecycle (USER_STREAM)
"""
import hashlib
import hmac
import logging
import re
import time
from urllib.parse import urlencode

import requests
import config
from logsafe import scrub

log = logging.getLogger('binance_account')
S = requests.Session()

# Any WRITE verb aimed at one of these path prefixes is blocked unconditionally, regardless of
# which future phase's code might someday call _request with the wrong method.
_GUARDED_PATH_PATTERNS = [re.compile(p) for p in (
    r'^/fapi/v\d+/order', r'^/fapi/v\d+/algoOrder', r'^/fapi/v\d+/leverage$',
    r'^/fapi/v\d+/marginType$', r'^/fapi/v\d+/positionSide')]

INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}


class OrderPlacementBlocked(RuntimeError):
    """Raised instead of ever sending a write request to an order/algo-order/leverage/margin-type/
    position-side-mode endpoint. Account sync phase 1 is read-only, permanently."""


def enabled():
    """True once both API credentials are present. The feature is simply off otherwise - every
    caller in this codebase must check this (or just catch the RuntimeError below) before relying
    on anything else in this module."""
    return bool(config.BINANCE_API_KEY and config.BINANCE_API_SECRET)


def _sign(params):
    query = urlencode(params)
    sig = hmac.new(config.BINANCE_API_SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
    return query + '&signature=' + sig


def _request(method, path, params=None, signed=True, tries=3, base=None):
    """Every network call this module makes goes through here. method/path are checked against
    the order-placement guard BEFORE anything else, unconditionally - including before the
    enabled()/credentials check, so the guard can be exercised (and tested) on its own.
    base defaults to the futures API - api_restrictions() below is the one caller that overrides
    it to the SPOT API base, since that account-restrictions endpoint is SAPI-only."""
    if method in ('POST', 'PUT', 'DELETE') and any(p.match(path) for p in _GUARDED_PATH_PATTERNS):
        raise OrderPlacementBlocked(f'{method} {path} is blocked - account sync phase 1 is read-only')
    if not enabled():
        raise RuntimeError('Binance account sync is not configured (missing API key/secret)')
    params = dict(params or {})
    headers = {'X-MBX-APIKEY': config.BINANCE_API_KEY}
    url = (base or config.FUTURES_BASE) + path
    last = None
    for attempt in range(tries):
        try:
            if signed:
                params['timestamp'] = int(time.time() * 1000)
                params.setdefault('recvWindow', 10000)
                full_url = url + '?' + _sign(params)
                r = S.request(method, full_url, headers=headers, timeout=15)
            else:
                r = S.request(method, url, params=params, headers=headers, timeout=15)
            if r.status_code in (418, 429):
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json() if r.text else {}
        except Exception as e:
            last = e
            time.sleep(1 + attempt)
    raise RuntimeError(f'Binance account request failed {method} {path}: {scrub(last)}')


def balance():
    """(wallet_balance, available_balance, unrealized_pnl) for the USDT asset, from the single
    USDT row in /fapi/v3/balance. Raises on any failure - callers decide the fallback (the auto
    balance feature falls back to the env ACCOUNT_BALANCE on API failure)."""
    rows = _request('GET', '/fapi/v3/balance')
    for r in rows:
        if r.get('asset') == 'USDT':
            return {'wallet_balance': float(r['balance']), 'available_balance': float(r['availableBalance']),
                    'unrealized_pnl': float(r['crossUnPnl'])}
    raise RuntimeError('no USDT balance entry in /fapi/v3/balance response')


def position_mode():
    """True = Hedge Mode (dualSidePosition), False = One-way Mode."""
    return bool(_request('GET', '/fapi/v1/positionSide/dual')['dualSidePosition'])


# Permission flags on the /sapi/v1/account/apiRestrictions response that mean this key can do
# more than read: any trading or fund-movement capability. enableReading/enableFixReadOnly are
# intentionally excluded - those are what a read-only key is SUPPOSED to have.
RISKY_PERMISSION_FLAGS = ('enableSpotAndMarginTrading', 'enableWithdrawals', 'enableInternalTransfer',
                          'permitsUniversalTransfer', 'enableMargin', 'enableFutures',
                          'enableVanillaOptions', 'enablePortfolioMarginTrading', 'enableFixApiTrade')


def api_restrictions():
    """The LIVE key's permissions (GET /sapi/v1/account/apiRestrictions - SAPI, hence the SPOT API
    base override). Read-only; never logs or returns the key/secret themselves (the response
    doesn't contain them, by Binance's own design - this function only passes through whatever
    the signed GET returns)."""
    return _request('GET', '/sapi/v1/account/apiRestrictions', base=config.BINANCE_SPOT_API_BASE)


def position_risk():
    """Every futures symbol with a non-zero position, with its margin info. Uses v2 (see module
    docstring) so leverage/marginType are present."""
    rows = _request('GET', '/fapi/v2/positionRisk')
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


def income(symbol=None, start_ms=None, end_ms=None, limit=1000):
    """A single page (<=1000 rows, Binance's own cap). Binance only keeps 3 months of history.
    Callers needing a full history across a range that may exceed 1000 rows should use
    income_paginated() below instead."""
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
    repeated across two pages. max_pages is a hard stop so a bug can never turn this into an
    infinite loop against a live account."""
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


def pnl_since(symbol, start_ms, end_ms=None):
    """Sum of REALIZED_PNL + COMMISSION + FUNDING_FEE for one symbol since start_ms (a position's
    real entry time) - the real-money result of a closed/partially-closed position."""
    rows = income_paginated(symbol=symbol, start_ms=start_ms, end_ms=end_ms)
    return sum(float(r['income']) for r in rows if r.get('incomeType') in INCOME_TYPES_FOR_PNL)


# ---- listenKey lifecycle (USER_STREAM auth: API key header only, no signature) ----

def listen_key_start():
    return _request('POST', '/fapi/v1/listenKey', signed=False)['listenKey']


def listen_key_keepalive():
    _request('PUT', '/fapi/v1/listenKey', signed=False)


def listen_key_close():
    _request('DELETE', '/fapi/v1/listenKey', signed=False)
