"""Public Binance market data (no API key needed)."""
import math
import time
import logging
import requests
import pandas as pd
import config

SCALE_CANDIDATES = (1, 1000, 1000000)

log = logging.getLogger('binance')
S = requests.Session()
STABLES = {'USDC', 'FDUSD', 'TUSD', 'USDP', 'DAI', 'BUSD', 'EUR', 'EURI', 'AEUR', 'USDE', 'USD1', 'XUSD', 'BFUSD', 'PAXG',
           'WBTC', 'WBETH', 'BNSOL', 'TRY', 'BRL', 'GBP', 'PYUSD', 'RLUSD', 'USDS', 'U'}


def _get(path, params=None, bases=None, tries=4):
    bases = bases or config.SPOT_BASES
    last = None
    saw_451 = False
    for attempt in range(tries):
        for base in bases:
            try:
                r = S.get(base + path, params=params, timeout=15)
                if r.status_code in (418, 429):
                    time.sleep(5 * (attempt + 1)); continue
                if r.status_code == 451:
                    # this base is blocked - remember it but still try the other configured
                    # bases before giving up, instead of aborting the whole request immediately.
                    saw_451 = True
                    last = RuntimeError(f'{base}: HTTP 451 (blocked)')
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as e:  # network hiccup: try next base / retry
                last = e
        time.sleep(1 + attempt)
    if saw_451:
        raise RuntimeError('Binance blocks this server location (HTTP 451). Move the Railway service to a Europe/Asia region.')
    raise RuntimeError(f'Binance request failed {path}: {last}')


def spot_info():
    info = _get('/api/v3/exchangeInfo', {'permissions': 'SPOT'})
    out = {}
    for s in info['symbols']:
        if s['status'] != 'TRADING' or s['quoteAsset'] != 'USDT':
            continue
        tick = next((float(f['tickSize']) for f in s['filters'] if f['filterType'] == 'PRICE_FILTER'), None)
        out[s['symbol']] = {'base': s['baseAsset'], 'tick': tick}
    return out


def futures_bases():
    """Base assets that have a USDT perpetual (handles 1000PEPE style names), with each symbol's
    minNotional/stepSize for sizing checks. None if Futures API unreachable."""
    try:
        info = _get('/fapi/v1/exchangeInfo', bases=[config.FUTURES_BASE], tries=2)
    except Exception as e:
        log.warning('futures exchangeInfo unavailable (%s) - using spot list only', e)
        return None
    out = {}
    for s in info['symbols']:
        if s.get('contractType') == 'PERPETUAL' and s.get('quoteAsset') == 'USDT' and s.get('status') == 'TRADING':
            b = s['baseAsset']
            for p in ('1000000', '1000'):
                if b.startswith(p):
                    b = b[len(p):]
            step = next((float(f['stepSize']) for f in s['filters'] if f['filterType'] == 'LOT_SIZE'), None)
            min_notional = next((float(f.get('notional', f.get('minNotional')))
                                 for f in s['filters'] if f['filterType'] == 'MIN_NOTIONAL'), None)
            out[b] = {'symbol': s['symbol'], 'step_size': step, 'min_notional': min_notional}
    return out


def universe():
    """Liquid USDT spot pairs (optionally only those with a USDT perpetual)."""
    info = spot_info()
    tick = _get('/api/v3/ticker/24hr')
    fut = futures_bases() if config.FUTURES_ONLY else None
    rows = []
    for t in tick:
        s = t['symbol']
        if s not in info:
            continue
        base = info[s]['base']
        if base in STABLES or s.endswith(('UPUSDT', 'DOWNUSDT', 'BULLUSDT', 'BEARUSDT')) or base in config.EXCLUDE or s in config.EXCLUDE:
            continue
        if float(t['quoteVolume']) < config.MIN_VOLUME_USD:
            continue
        if fut is not None and base not in fut:
            continue
        fsym = (fut or {}).get(base) or {}
        rows.append({'symbol': s, 'base': base, 'tick': info[s]['tick'], 'qv': float(t['quoteVolume']),
                     'futures': fsym.get('symbol'), 'step_size': fsym.get('step_size'),
                     'min_notional': fsym.get('min_notional')})
    if not any(r['symbol'] == 'BTCUSDT' for r in rows):
        rows.append({'symbol': 'BTCUSDT', 'base': 'BTC', 'tick': info.get('BTCUSDT', {}).get('tick', 0.01), 'qv': 0,
                     'futures': 'BTCUSDT', 'step_size': None, 'min_notional': None})
    return sorted(rows, key=lambda r: -r['qv'])


def price(symbol):
    """Current spot price, for manual-close buttons/commands."""
    return float(_get('/api/v3/ticker/price', {'symbol': symbol})['price'])


def futures_price(symbol):
    """Current price for one USDT-M futures symbol - unlike price() above, this is what a
    position actually marked on futures (e.g. a 1000x-style contract like 1000PEPEUSDT, which
    doesn't exist as a spot symbol at all) is really priced at (Finding J-1)."""
    return float(_get('/fapi/v1/ticker/price', {'symbol': symbol}, bases=[config.FUTURES_BASE], tries=2)['price'])


def spot_prices():
    """Current price for every spot symbol, in one bulk call. {symbol: price}. Used for the
    futures/spot mismatch check, which needs a live spot snapshot - NOT the last closed 1h
    candle's close, which can be up to ~an hour stale and drifts from a live futures price by
    normal market movement alone (easily 1-4%), swamping the real signal (a different underlying
    asset, e.g. RAY/AI, off by tens of percent)."""
    info = _get('/api/v3/ticker/price')
    return {d['symbol']: float(d['price']) for d in info}


def nearest_pow10(ratio):
    """Rounds a futures/spot price ratio to the nearest of 1, 1000 or 1000000 (log-distance),
    for contracts like 1000PEPEUSDT/1000000MOGUSDT that quote a multiple of the base asset."""
    if ratio is None or ratio <= 0:
        return 1
    return min(SCALE_CANDIDATES, key=lambda c: abs(math.log10(ratio) - math.log10(c)))


def futures_prices():
    """Last traded price for every USDT-M futures symbol, in one bulk call. {symbol: price}."""
    info = _get('/fapi/v1/ticker/price', bases=[config.FUTURES_BASE], tries=2)
    return {d['symbol']: float(d['price']) for d in info}


# ---- research-only market data (never used for signals/sizing) ----

def funding_rates():
    """Current funding rate for every USDT-M futures symbol, in one bulk call. {symbol: rate}."""
    info = _get('/fapi/v1/premiumIndex', bases=[config.FUTURES_BASE], tries=1)
    return {d['symbol']: float(d['lastFundingRate']) for d in info}


def open_interest(fut_symbol):
    """Latest hourly open interest for one futures symbol: (sumOpenInterest, sumOpenInterestValue)."""
    d = _get('/futures/data/openInterestHist', {'symbol': fut_symbol, 'period': '1h', 'limit': 1},
            bases=[config.FUTURES_BASE], tries=1)
    if not d:
        return None
    row = d[-1]
    return float(row['sumOpenInterest']), float(row['sumOpenInterestValue'])


def long_short_ratio(fut_symbol):
    """Latest hourly global long/short account ratio for one futures symbol."""
    d = _get('/futures/data/globalLongShortAccountRatio', {'symbol': fut_symbol, 'period': '1h', 'limit': 1},
            bases=[config.FUTURES_BASE], tries=1)
    if not d:
        return None
    return float(d[-1]['longShortRatio'])


def klines(symbol, bars=2500, end_ms=None):
    """Closed 1H candles, oldest first."""
    out = []
    end = end_ms
    while len(out) < bars:
        params = {'symbol': symbol, 'interval': '1h', 'limit': 1000}
        if end is not None:
            params['endTime'] = end
        k = _get('/api/v3/klines', params)
        if not k:
            break
        out = k + out
        end = k[0][0] - 1
        if len(k) < 1000:
            break
    now_ms = int(time.time() * 1000)
    out = [r for r in out if r[6] < now_ms]          # drop the candle that is still open
    out = out[-bars:]
    df = pd.DataFrame(out, columns=['open_time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'quote_volume',
                                    'n', 'tb', 'tq', 'ig'])
    df = df[['open_time', 'open', 'high', 'low', 'close', 'volume', 'quote_volume']].astype(float)
    df['time'] = pd.to_datetime(df.open_time.astype('int64'), unit='ms')
    return df.drop_duplicates('time').reset_index(drop=True)


def klines_range(symbol, start_ms):
    """All 1H candles from start_ms until now (for retraining)."""
    out = []
    st = start_ms
    while True:
        k = _get('/api/v3/klines', {'symbol': symbol, 'interval': '1h', 'startTime': st, 'limit': 1000})
        if not k:
            break
        out += k
        st = k[-1][0] + 3600_000
        if len(k) < 1000:
            break
    now_ms = int(time.time() * 1000)
    out = [r for r in out if r[6] < now_ms]
    df = pd.DataFrame(out, columns=['open_time', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'quote_volume',
                                    'n', 'tb', 'tq', 'ig'])
    df = df[['open_time', 'open', 'high', 'low', 'close', 'volume', 'quote_volume']].astype(float)
    df['time'] = pd.to_datetime(df.open_time.astype('int64'), unit='ms')
    return df.drop_duplicates('time').reset_index(drop=True)
