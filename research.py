"""PART 3: research-only data collection. Logging only - never influences signals, sizing, the
model or thresholds, and a failure here must never break the hourly signal loop. Three files
under DATA_DIR/research/:
  predictions.csv       every scanned coin's prediction each cycle (sent or not)
  futures_hourly.csv    open interest / funding rate / long-short ratio per scanned coin
  liquidations_hourly.csv   aggregated forced-liquidation count/USD per symbol per hour, fed by
                        a background websocket (!forceOrder@arr) that auto-reconnects and can
                        never affect the signal loop even if it's down the whole time."""
import csv
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import binance
import config

log = logging.getLogger('research')

DIR = os.path.join(config.DATA_DIR, 'research')
PREDICTIONS_CSV = os.path.join(DIR, 'predictions.csv')
FUTURES_CSV = os.path.join(DIR, 'futures_hourly.csv')
LIQUIDATIONS_CSV = os.path.join(DIR, 'liquidations_hourly.csv')
CYCLES_CSV = os.path.join(DIR, 'cycles.csv')
LIQ_PARTIAL_PATH = os.path.join(DIR, 'liq_partial.json')

PREDICTIONS_HEADER = ['time', 'cycle_id', 'symbol', 'pL', 'pS', 'thrL', 'thrS', 'edge', 'side', 'sent', 'atrp', 'ret24']
FUTURES_HEADER = ['time', 'futures_symbol', 'open_interest', 'open_interest_value', 'funding_rate', 'long_short_ratio']
LIQUIDATIONS_HEADER = ['time', 'symbol', 'long_count', 'long_usd', 'short_count', 'short_usd']
CYCLES_HEADER = ['time', 'cycle_id', 'n_ref_coins', 'ref_coins']

WS_URL = 'wss://fstream.binance.com/market/ws/!forceOrder@arr'
# Binance split its futures WebSocket gateway into /public, /market and /private entry points
# (notice dated 2026-10-30; legacy bare /ws/stream paths were decommissioned 2026-04-23).
# !forceOrder@arr is a MARKET-category stream - the legacy path still completes the WS handshake
# (on_open fires, "connected" logs) but silently delivers nothing, since legacy connections only
# receive /public data after the cutoff. Confirmed dead in production this way: connected every
# time, zero rows ever written to liquidations_hourly.csv (the file didn't even exist).
RECONNECT_DELAY_SECONDS = 5
LIQ_PERSIST_INTERVAL_SECONDS = 60  # A-3: rate-limit how often the in-progress aggregator hits disk

_liq_lock = threading.Lock()
_liq_agg = {}  # {symbol: {'long_count': int, 'long_usd': float, 'short_count': int, 'short_usd': float}}
_liq_last_persist = {'t': 0.0}

LIQ_STALE_THRESHOLD_SECONDS = 30 * 60      # the original ask: warn after 0 messages for 30 min
LIQ_STALE_CHECK_INTERVAL_SECONDS = 5 * 60  # how often the background monitor checks
_liq_last_message_at = {'t': None}         # None until the first message this process has ever seen
_liq_stale_warned = {'v': False}           # so the warning logs once per stale episode, not every check


def _ensure_dir():
    os.makedirs(DIR, exist_ok=True)


def _append_csv(path, header, rows):
    """Refuses to append (logs one clear error, returns) if the file already exists with a
    DIFFERENT header than the one being written now - e.g. a column was added to one of the
    *_HEADER lists above without migrating files already on disk. Appending anyway would
    silently misalign every subsequent row's columns (this happened to predictions.csv - see
    tools/migrate_predictions_csv.py for the one-off fix for files already in that state)."""
    if not rows:
        return
    _ensure_dir()
    new = not os.path.exists(path)
    if not new:
        try:
            with open(path, newline='') as f:
                existing_header = next(csv.reader(f), None)
        except Exception as e:
            log.error('%s: could not read the existing header (%s) - refusing to append', path, e)
            return
        if existing_header != header:
            log.error('%s: existing header %s does not match the expected header %s - refusing '
                      'to append (this would silently misalign every column). Migrate the file '
                      'first.', path, existing_header, header)
            return
    with open(path, 'a', newline='') as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerows(rows)


PRED_TAIL_BYTES = 256 * 1024          # a few thousand rows: far more than the cycles a restart can repeat


def _logged_recently(path):
    """{(time, symbol): sent 'yes'?} of the rows at the END of predictions.csv (a restart re-runs the last cycle). Never raises; {} when unreadable."""
    seen = {}
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - PRED_TAIL_BYTES))
            text = f.read().decode('utf-8', errors='ignore')
        lines = text.splitlines()[1:]          # the first line is the header or a cut row
        si = PREDICTIONS_HEADER.index('sent')
        for r in csv.reader(lines):
            if len(r) == len(PREDICTIONS_HEADER):
                seen[(r[0], r[2])] = seen.get((r[0], r[2]), False) or r[si] == 'yes'
    except Exception:  # noqa: BLE001
        return {}
    return seen


def log_predictions(X, thrL, thrS, sent_symbols, last_closed, cycle_id=''):
    """X: this cycle's per-coin features+predictions frame (needs symbol/pL/pS/edge/side/atrp/
    ret24). Never raises - a malformed/missing column just skips logging for this cycle.
    cycle_id: a short string identifying this hourly cycle (e.g. '2026103014'), so rows from
    different cycles - including two overlapping ones around a mid-hour restart - can be told
    apart unambiguously instead of only by their (possibly duplicated) timestamp."""
    try:
        rows = [[last_closed.isoformat(), cycle_id, r.symbol, float(r.pL), float(r.pS), float(thrL), float(thrS),
                float(r.edge), r.side, 'yes' if r.symbol in sent_symbols else 'no',
                float(r.atrp), float(r.ret24)] for r in X.itertuples()]
        seen = _logged_recently(PREDICTIONS_CSV)
        # a re-run of the same candle adds nothing - except a row that is the first to say this coin was SENT
        rows = [r for r in rows if (r[0], r[2]) not in seen or (r[9] == 'yes' and not seen[(r[0], r[2])])]
        _append_csv(PREDICTIONS_CSV, PREDICTIONS_HEADER, rows)
    except Exception as e:
        log.warning('predictions logging failed: %s', e)


def log_cycle_meta(cycle_id, last_closed, ref_symbols):
    """One row per cycle: the exact set of coins used as the cross-sectional reference
    population that cycle (config.TRAIN_SYMBOLS members actually available that hour) - lets a
    later audit reconstruct precisely what each cycle's xs_* features were ranked against."""
    try:
        rows = [[last_closed.isoformat(), cycle_id, len(ref_symbols), ';'.join(sorted(ref_symbols))]]
        _append_csv(CYCLES_CSV, CYCLES_HEADER, rows)
    except Exception as e:
        log.warning('cycle meta logging failed: %s', e)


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
    forced order closes a SHORT. Never raises - a malformed message is just skipped.
    _mark_liq_message_received() is called unconditionally, even for a message that fails to
    parse below - what it proves is that the TRANSPORT is delivering frames at all, which is
    exactly the thing that silently broke before (the socket reported 'connected' for months
    while the gateway category delivered nothing - see WS_URL's docstring)."""
    _mark_liq_message_received()
    try:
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
        return
    _persist_liq_agg()  # A-3: rate-limited internally, cheap to call on every message


def _current_hour_iso():
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0, tzinfo=None).isoformat()


def _persist_liq_agg(force=False):
    """A-3: snapshots the in-progress (not-yet-flushed) liquidation aggregate to disk, at most
    once every LIQ_PERSIST_INTERVAL_SECONDS unless force=True (a flush, or a clean shutdown) -
    so a redeploy mid-hour doesn't silently lose whatever was aggregated so far that hour."""
    now = time.time()
    if not force and now - _liq_last_persist['t'] < LIQ_PERSIST_INTERVAL_SECONDS:
        return
    _liq_last_persist['t'] = now
    try:
        _ensure_dir()
        with _liq_lock:
            snapshot = {'hour': _current_hour_iso(), 'agg': dict(_liq_agg)}
        tmp = LIQ_PARTIAL_PATH + '.tmp'
        json.dump(snapshot, open(tmp, 'w'))
        os.replace(tmp, LIQ_PARTIAL_PATH)
    except Exception as e:
        log.warning('persisting liquidation aggregate failed: %s', e)


def load_liq_partial():
    """A-3: reloads the in-progress liquidation aggregate at startup, but ONLY if it belongs to
    the CURRENT hour (a restart mid-hour) - an aggregate from an earlier hour has either already
    been flushed or never will be, and must not be merged into whatever hour it is now."""
    try:
        if not os.path.exists(LIQ_PARTIAL_PATH):
            return
        d = json.load(open(LIQ_PARTIAL_PATH))
        if d.get('hour') != _current_hour_iso():
            return
        with _liq_lock:
            for sym, v in (d.get('agg') or {}).items():
                _liq_agg[sym] = v
    except Exception as e:
        log.warning('loading liquidation partial aggregate failed: %s', e)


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
        try:
            os.remove(LIQ_PARTIAL_PATH)  # the hour just flushed is complete - nothing left to recover
        except OSError:
            pass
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


def _mark_liq_message_received():
    _liq_last_message_at['t'] = time.time()
    _liq_stale_warned['v'] = False  # a fresh message always clears any prior staleness warning


def liq_minutes_since_last_message():
    """None if no message has ever been received since this process started (e.g. right after a
    fresh deploy, before the first liquidation anywhere has even happened yet) - minutes elapsed
    otherwise. Used by bot.py's /status - this is the only thing that would have caught the
    collector silently receiving zero messages for months, since the socket itself reported
    'connected' the whole time."""
    t = _liq_last_message_at['t']
    if t is None:
        return None
    return (time.time() - t) / 60


def _check_liq_staleness():
    t = _liq_last_message_at['t']
    if t is None:
        return  # nothing received yet this run at all - startup grace, not (yet) "stale"
    elapsed = time.time() - t
    if elapsed > LIQ_STALE_THRESHOLD_SECONDS and not _liq_stale_warned['v']:
        _liq_stale_warned['v'] = True
        log.warning('liquidation stream: no messages received for %.0f minutes - the socket may '
                    'be silently dead (connected but delivering nothing)', elapsed / 60)


def _liq_staleness_monitor_loop():
    while True:
        try:
            _check_liq_staleness()
        except Exception as e:
            log.warning('liquidation staleness check failed: %s', e)
        time.sleep(LIQ_STALE_CHECK_INTERVAL_SECONDS)


def start_liquidation_stream():
    """Starts the background auto-reconnecting websocket thread (plus the staleness monitor). A
    total failure to even start it (e.g. the library import fails) must never take down the bot -
    it just means no liquidation data gets collected.
    SIGTERM handling for a clean flush on shutdown lives in bot.py now, not here - bot.py's own
    graceful-shutdown handler calls _persist_liq_agg(force=True) itself (AUDIT v3's single-
    instance-lock follow-up). A second independent signal.signal(SIGTERM, ...) call here would
    silently overwrite - or be overwritten by - bot.py's handler, since only one handler can ever
    be registered for a given signal at a time."""
    try:
        threading.Thread(target=_ws_loop, daemon=True).start()
    except Exception as e:
        log.warning('could not start liquidation websocket thread: %s', e)
    try:
        threading.Thread(target=_liq_staleness_monitor_loop, daemon=True).start()
    except Exception as e:
        log.warning('could not start liquidation staleness monitor thread: %s', e)


def log_cycle(X, thrL, thrS, sent_symbols, info, last_closed, cycle_id='', ref_symbols=()):
    """Everything this module does for one hourly cycle, in one call - see run_cycle()'s own
    try/except around this for the belt-and-suspenders guarantee that research logging can never
    break the signal loop, on top of each function above already catching its own exceptions."""
    log_predictions(X, thrL, thrS, sent_symbols, last_closed, cycle_id)
    log_futures_hourly(list(X.symbol), info, last_closed)
    flush_liquidations_hourly(last_closed)
    log_cycle_meta(cycle_id, last_closed, ref_symbols)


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
