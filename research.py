"""PART 3: research-only data collection. Logging only - never influences signals, sizing, the
model or thresholds, and a failure here must never break the hourly signal loop. Three files
under DATA_DIR/research/:
  predictions.csv       every scanned coin's prediction each cycle (sent or not)
  futures_hourly.csv    open interest / funding rate / long-short ratio per scanned coin
  liquidations_hourly.csv   aggregated forced-liquidation count/USD per symbol per hour, fed by
                        a background websocket (!forceOrder@arr) that auto-reconnects and can
                        never affect the signal loop even if it's down the whole time."""
import csv
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import binance
import config

log = logging.getLogger('research')

DIR = os.path.join(config.DATA_DIR, 'research')
PREDICTIONS_CSV = os.path.join(DIR, 'predictions.csv')
FUTURES_CSV = os.path.join(DIR, 'futures_hourly.csv')
LIQUIDATIONS_CSV = os.path.join(DIR, 'liquidations_hourly.csv')

PREDICTIONS_HEADER = ['time', 'symbol', 'pL', 'pS', 'thrL', 'thrS', 'edge', 'side', 'sent', 'atrp', 'ret24']
FUTURES_HEADER = ['time', 'futures_symbol', 'open_interest', 'open_interest_value', 'funding_rate', 'long_short_ratio']
LIQUIDATIONS_HEADER = ['time', 'symbol', 'long_count', 'long_usd', 'short_count', 'short_usd']

WS_URL = 'wss://fstream.binance.com/ws/!forceOrder@arr'
RECONNECT_DELAY_SECONDS = 5

_liq_lock = threading.Lock()
_liq_agg = {}  # {symbol: {'long_count': int, 'long_usd': float, 'short_count': int, 'short_usd': float}}


def _ensure_dir():
    os.makedirs(DIR, exist_ok=True)


def _append_csv(path, header, rows):
    if not rows:
        return
    _ensure_dir()
    new = not os.path.exists(path)
    with open(path, 'a', newline='') as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerows(rows)


def log_predictions(X, thrL, thrS, sent_symbols, last_closed):
    """X: this cycle's per-coin features+predictions frame (needs symbol/pL/pS/edge/side/atrp/
    ret24). Never raises - a malformed/missing column just skips logging for this cycle."""
    try:
        rows = [[last_closed.isoformat(), r.symbol, float(r.pL), float(r.pS), float(thrL), float(thrS),
                float(r.edge), r.side, 'yes' if r.symbol in sent_symbols else 'no',
                float(r.atrp), float(r.ret24)] for r in X.itertuples()]
        _append_csv(PREDICTIONS_CSV, PREDICTIONS_HEADER, rows)
    except Exception as e:
        log.warning('predictions logging failed: %s', e)


def log_futures_hourly(symbols, info, last_closed):
    """symbols: the coins scanned this cycle. info: {symbol: universe row} (for the futures
    symbol). One thread-limited pass of open-interest + long/short-ratio calls (2 per coin) plus
    one bulk funding-rate call; every call is independently try/except'd so one coin's failure
    (or the whole futures-data API being down) never blocks the others or raises."""
    try:
        targets = [(s, info[s]['futures']) for s in symbols if (info.get(s) or {}).get('futures')]
        if not targets:
            return
        try:
            funding = binance.funding_rates()
        except Exception as e:
            log.warning('funding rates unavailable: %s', e)
            funding = {}

        def job(item):
            s, fsym = item
            oi = None
            try:
                oi = binance.open_interest(fsym)
            except Exception as e:
                log.warning('open interest %s failed: %s', fsym, e)
            ls = None
            try:
                ls = binance.long_short_ratio(fsym)
            except Exception as e:
                log.warning('long/short ratio %s failed: %s', fsym, e)
            return fsym, oi, ls

        rows = []
        with ThreadPoolExecutor(4) as ex:
            for fsym, oi, ls in ex.map(job, targets):
                oi_qty, oi_val = oi if oi else (None, None)
                rows.append([last_closed.isoformat(), fsym, oi_qty, oi_val, funding.get(fsym), ls])
        _append_csv(FUTURES_CSV, FUTURES_HEADER, rows)
    except Exception as e:
        log.warning('futures_hourly logging failed: %s', e)


# ---- liquidations websocket ----

def handle_liquidation_message(msg):
    """msg: the raw !forceOrder@arr JSON text. A 'SELL' forced order closes a LONG; a 'BUY'
    forced order closes a SHORT. Never raises - a malformed message is just skipped."""
    try:
        import json
        d = json.loads(msg)
        o = d.get('o') or {}
        sym = o.get('s')
        side = o.get('S')
        if not sym or side not in ('BUY', 'SELL'):
            return
        qty = float(o.get('q', 0) or 0)
        price = float(o.get('ap') or o.get('p') or 0)
        usd = qty * price
        with _liq_lock:
            agg = _liq_agg.setdefault(sym, {'long_count': 0, 'long_usd': 0.0, 'short_count': 0, 'short_usd': 0.0})
            if side == 'SELL':
                agg['long_count'] += 1
                agg['long_usd'] += usd
            else:
                agg['short_count'] += 1
                agg['short_usd'] += usd
    except Exception as e:
        log.warning('liquidation message handling failed: %s', e)


def flush_liquidations_hourly(last_closed):
    """Snapshots and resets the running aggregate, writing one row per symbol that had any
    liquidations since the last flush. Never raises."""
    try:
        with _liq_lock:
            snapshot = dict(_liq_agg)
            _liq_agg.clear()
        rows = [[last_closed.isoformat(), sym, v['long_count'], v['long_usd'], v['short_count'], v['short_usd']]
                for sym, v in snapshot.items()]
        _append_csv(LIQUIDATIONS_CSV, LIQUIDATIONS_HEADER, rows)
    except Exception as e:
        log.warning('liquidations logging failed: %s', e)


def _ws_loop():
    while True:
        try:
            import websocket
            ws = websocket.WebSocketApp(
                WS_URL,
                on_message=lambda ws, msg: handle_liquidation_message(msg),
                on_error=lambda ws, err: log.warning('liquidation websocket error: %s', err),
                on_open=lambda ws: log.info('liquidation websocket connected'))
            ws.run_forever(ping_interval=180, ping_timeout=10)
        except Exception as e:
            log.warning('liquidation websocket loop failed: %s', e)
        time.sleep(RECONNECT_DELAY_SECONDS)


def start_liquidation_stream():
    """Starts the background auto-reconnecting websocket thread. A total failure to even start
    it (e.g. the library import fails) must never take down the bot - it just means no
    liquidation data gets collected."""
    try:
        threading.Thread(target=_ws_loop, daemon=True).start()
    except Exception as e:
        log.warning('could not start liquidation websocket thread: %s', e)


def log_cycle(X, thrL, thrS, sent_symbols, info, last_closed):
    """Everything this module does for one hourly cycle, in one call - see run_cycle()'s own
    try/except around this for the belt-and-suspenders guarantee that research logging can never
    break the signal loop, on top of each function above already catching its own exceptions."""
    log_predictions(X, thrL, thrS, sent_symbols, last_closed)
    log_futures_hourly(list(X.symbol), info, last_closed)
    flush_liquidations_hourly(last_closed)


def status_text():
    lines = ['📈 <b>بيانات البحث</b>']
    for name, path in (('predictions', PREDICTIONS_CSV), ('futures_hourly', FUTURES_CSV),
                       ('liquidations_hourly', LIQUIDATIONS_CSV)):
        if not os.path.exists(path):
            lines.append(f'• {name}: لسه مفيش')
            continue
        size_kb = os.path.getsize(path) / 1024
        with open(path) as f:
            rows = max(0, sum(1 for _ in f) - 1)
        lines.append(f'• {name}: {rows} صف، {size_kb:.1f} KB')
    return '\n'.join(lines)
