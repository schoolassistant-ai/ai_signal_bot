# Universe rules

## Live (binance.universe_from, refreshed periodically)
USDT spot pairs; excluded: stablecoin bases, UP/DOWN/BULL/BEAR tokens, the exclude list; 24 h quote volume >= 5 M USD (config MIN_VOLUME_USD); FUTURES_ONLY: the base must have a USDT-M perpetual; BTC always included. No fixed count: it changes with volume.

## Champion training set
64 coins (meta.json), a list of coins existing at training time.

## Research point-in-time universe (PIT)
The rule is in PIT_RULE.md; the quarterly membership lists of the latest run are at the end of report/LAST_NIGHT_REPORT.txt.

# ---- binance.py lines 15-17 ----
STABLES = {'USDC', 'FDUSD', 'TUSD', 'USDP', 'DAI', 'BUSD', 'EUR', 'EURI', 'AEUR', 'USDE', 'USD1', 'XUSD', 'BFUSD', 'PAXG',
           'WBTC', 'WBETH', 'BNSOL', 'TRY', 'BRL', 'GBP', 'PYUSD', 'RLUSD', 'USDS', 'U'}


# ---- binance.py lines 180-206 ----
def universe_from(info, tick, fut, min_volume=None):
    """Pure selection of the liquid universe from {symbol: {'base','tick'}} (exchangeInfo), a ticker list [{'symbol','quoteVolume'}] (ticker/24hr OR the
    spot feed's mini-ticker stream) and the futures map (or None). The ONE implementation both the REST path and the feed use. `min_volume` (default
    config.MIN_VOLUME_USD) is only lowered by the spot feed's A27 pre-warm list; the trading universe always uses the default."""
    line = config.MIN_VOLUME_USD if min_volume is None else min_volume
    rows = []
    for t in tick:
        s = t['symbol']
        if s not in info:
            continue
        base = info[s]['base']
        if base in STABLES or s.endswith(('UPUSDT', 'DOWNUSDT', 'BULLUSDT', 'BEARUSDT')) or base in config.EXCLUDE or s in config.EXCLUDE:
            continue
        if float(t['quoteVolume']) < line:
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


