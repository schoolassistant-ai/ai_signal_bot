"""T1.3 futures feed: the futures 1H kline cache for the futures challenger (shadow only).

ISOLATION FROM LIVE ORDERS (Ahmed, 2026-11-15, DESIGN_T1.3 section 0):
  * primary source = futures WebSocket `<symbol>@kline_1h` closed-candle events (no REST weight);
  * REST only to BACKFILL a gap: spread out (>= FUTFEED_REST_GAP_S apart), at most FUTFEED_WEIGHT_PER_MIN (20 % of the fapi limit) per minute,
    self-pause for the rest of the minute when the exchange reports X-MBX-USED-WEIGHT-1M >= FUTFEED_PAUSE_FRAC of the limit (that counter is the
    IP-wide total, so it also sees the live engine's traffic), abort for the rest of the HOUR on any 418/429, and NEVER send a request while a
    fapi back-off is active (binance._BACKOFF for config.FUTURES_BASE);
  * history is seeded from data.binance.vision (no fapi weight);
  * this module imports nothing from the order path (execution, binance_*execution, binance_account, account_sync, trades, telegram, bot) and
    nothing in the order path imports it - a feed state (denied, paused, aborted, crashed) can therefore never gate a live call.
The heavy feature build runs in a CHILD process (futfeed_build.py): own GIL, RLIMIT_AS, timeout, scrubbed environment.
"""
import collections
import concurrent.futures
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import numpy as np
import pandas as pd
import requests

import binance
import config
import futfeed_audit as AU
import futures_data as fd
import universe as U

log = logging.getLogger('futfeed')

HOUR_MS = U.HOUR_MS
HERE = os.path.dirname(os.path.abspath(__file__))
GROUP = config.FUTURES_BASE                       # the shared back-off group of every fapi market-data call (binance._group)
SYMBOL_RE = re.compile(r'^[A-Z0-9]{1,20}USDT$')
KEEP_X_FILES = 3
POP_MAX_AGE_S = 3 * 3600
SEED_TMP_MAX_AGE_S = 3600
ABSENT_DELETE_DAYS = 7
ARCHIVE_DIR = 'archive'                      # T1.3c: futcache/archive/<SYM>/<YYYY-MM>.npy = downloaded monthly archive files of a coin being seeded
ARCHIVE_MAX_AGE_S = 3 * 86400
SEED_TRIED_FILE = 'seed_tried.json'
RATE_PAUSE_S = 300
SEED_WAIT_S = 2.0                            # the seeding loop wakes this often to flush the WS queue and look at the stop flag
WS_BACKOFF = (1, 2, 4, 8, 16, 32, 60)
CHILD_ENV_KEYS = ('PATH', 'SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR', 'HOME', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH')


class Denied(RuntimeError):
    """The governor refused a REST call (reason in .reason). Nothing was sent."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


_SECRET_RE = re.compile(r'(?i)((?:key|secret|token|auth\w*|healthcheck[_-]?url)\S*\s*[=:]\s*)\S+|\b[A-Za-z0-9_\-]{40,}\b')


def _m(x):
    return '?' if x is None else f'{float(x) / 1e6:.1f}M'


def redact_text(text):
    """Best-effort scrub of a child's stderr before it reaches a log: key=value secrets and any 40+ character token-looking word."""
    return _SECRET_RE.sub(lambda m: (m.group(1) + '***') if m.group(1) else '***', str(text))


def hour_floor_ms(ms):
    return int(ms) // HOUR_MS * HOUR_MS


def klines_weight(limit):
    """fapi /klines request weight by `limit` (Binance docs: <100 -> 1, <500 -> 2, <=1000 -> 5, else 10)."""
    return 1 if limit < 100 else 2 if limit < 500 else 5 if limit <= 1000 else 10


# ---------------------------------------------------------------------------------------------------- REST governor
class Governor:
    """Decides whether ONE REST call may be sent now. Pure bookkeeping, no I/O."""

    def __init__(self, per_min=None, limit=None, pause_frac=None, clock=time.time, backoff_fn=None):
        self.per_min = per_min if per_min is not None else config.FUTFEED_WEIGHT_PER_MIN
        self.limit = limit if limit is not None else config.FUTFEED_WEIGHT_LIMIT
        self.pause_frac = pause_frac if pause_frac is not None else config.FUTFEED_PAUSE_FRAC
        self._clock = clock
        self._backoff_fn = backoff_fn or (lambda: binance.backoff_remaining(GROUP))
        self._spent = collections.deque()          # (time, weight) of the last 60 s
        self.paused_until = 0.0
        self.aborted_until = 0.0
        self._lock = threading.Lock()

    def _trim(self, now):
        while self._spent and now - self._spent[0][0] >= 60:
            self._spent.popleft()

    def check(self, weight):
        """None if allowed, else the reason string."""
        now = self._clock()
        if self._backoff_fn() > 0:
            return 'fapi_backoff'
        with self._lock:
            if now < self.aborted_until:
                return 'hour_aborted'
            if now < self.paused_until:
                return 'paused_high_usage'
            self._trim(now)
            if sum(w for _, w in self._spent) + weight > self.per_min:
                return 'budget'
        return None

    def charge(self, weight):
        with self._lock:
            self._spent.append((self._clock(), weight))

    def observe_used_weight(self, used):
        """used = X-MBX-USED-WEIGHT-1M (IP-wide). At >= pause_frac * limit the feed stops until the minute rolls over."""
        try:
            used = float(used)
        except (TypeError, ValueError):
            return
        if used >= self.pause_frac * self.limit:
            now = self._clock()
            with self._lock:
                self.paused_until = max(self.paused_until, now + 61 - (now % 60))

    def abort_hour(self, retry_after=None):
        now = self._clock()
        nxt = (int(now) // 3600 + 1) * 3600
        with self._lock:
            self.aborted_until = max(self.aborted_until, nxt, now + (retry_after or 0))


class RestClient:
    """The ONLY place the feed sends a REST request. Everything goes through the governor first."""

    def __init__(self, governor, session=None, clock=time.time, sleep=time.sleep):
        self.gov, self.S, self._clock, self._sleep = governor, session or requests.Session(), clock, sleep
        self._last = 0.0
        self.calls = []                              # (path, params) of every request actually sent (tests, G5)

    def klines(self, symbol, start_ms, limit):
        """Closed 1H bars from start_ms (float64 [n,7]: t,o,h,l,c,base_vol,quote_vol). Raises Denied (nothing sent) or RuntimeError."""
        limit = max(1, min(int(limit), 1500))
        w = klines_weight(limit)
        why = self.gov.check(w)
        if why:
            raise Denied(why)
        wait = config.FUTFEED_REST_GAP_S - (self._clock() - self._last)
        if wait > 0:
            self._sleep(wait)
            why = self.gov.check(w)                  # a ban may have started while we spread the calls
            if why:
                raise Denied(why)
        self._last = self._clock()
        self.gov.charge(w)
        params = {'symbol': symbol, 'interval': '1h', 'startTime': int(start_ms), 'limit': limit}
        self.calls.append(('/fapi/v1/klines', params))
        r = self.S.get(config.FUTURES_BASE + '/fapi/v1/klines', params=params, timeout=15)
        hdrs = getattr(r, 'headers', None) or {}
        self.gov.observe_used_weight(hdrs.get('X-MBX-USED-WEIGHT-1M'))
        if r.status_code in (418, 429):
            ra = None
            try:
                ra = float(hdrs.get('Retry-After'))
            except (TypeError, ValueError):
                pass
            self.gov.abort_hour(ra)
            raise binance._register_ban(GROUP, r, config.FUTURES_BASE, '/fapi/v1/klines')       # one shared back-off + one alert per ban
        r.raise_for_status()
        now_ms = self._clock() * 1000
        rows = [(float(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7])) for k in r.json() if k[6] < now_ms]
        return np.array(rows, dtype=np.float64).reshape(-1, 7)

    def exchange_info(self):
        """/fapi/v1/exchangeInfo (weight 1) through binance._get: honours and feeds the shared back-off."""
        why = self.gov.check(1)
        if why:
            raise Denied(why)
        self.gov.charge(1)
        self.calls.append(('/fapi/v1/exchangeInfo', {}))
        return binance._get('/fapi/v1/exchangeInfo', bases=[config.FUTURES_BASE], tries=1)


# ---------------------------------------------------------------------------------------------------- cache
class KlineCache:
    """futcache/<SYMBOL>.npy float64 [n,7] (t, o, h, l, c, base_vol, quote_vol), last `bars` bars, atomic writes."""

    def __init__(self, root, bars=None):
        self.root = root
        self.bars = bars or config.FUTFEED_CACHE_BARS
        self._locks = collections.defaultdict(threading.Lock)
        self._idx = {}                       # symbol -> (n bars, last t): the hot paths never reload a file just to learn these two numbers
        self._tail = {}                      # symbol -> float64 [<=48, 2] (t, quote volume) of the newest bars: liquidity checks never reload a file
        os.makedirs(root, exist_ok=True)

    def path(self, sym):
        if not SYMBOL_RE.match(sym or ''):
            raise ValueError(f'invalid symbol {sym!r}')
        return os.path.join(self.root, sym + '.npy')

    def index(self, sym):
        """(n, last_t) from memory; one validated load the first time."""
        v = self._idx.get(sym)
        if v is None:
            a = self.load(sym)
            v = self._idx.setdefault(sym, (len(a), int(a[-1, 0]) if len(a) else None))     # never overwrite a newer merge()
            self._tail.setdefault(sym, a[-48:, [0, 6]].copy())
        return v

    def tail(self, sym):
        """(t, quote volume) of the newest <= 48 bars, from memory (one validated load the first time)."""
        self.index(sym)
        return self._tail.get(sym, np.empty((0, 2)))

    def peek(self, sym):
        """(n, last_t) ONLY if already indexed (no file I/O): for threads that must not touch the disk (the Telegram command thread)."""
        return self._idx.get(sym)

    def load(self, sym):
        p = self.path(sym)
        if not os.path.exists(p):
            self._idx.pop(sym, None)
            self._tail.pop(sym, None)
            return np.empty((0, 7))
        try:
            a = np.load(p, allow_pickle=False)
            if a.ndim != 2 or a.shape[1] != 7 or not np.isfinite(a).all() or (len(a) > 1 and np.any(np.diff(a[:, 0]) <= 0)):
                raise ValueError('bad shape/values/order')
            return a
        except Exception as e:  # noqa: BLE001
            log.warning('futcache %s unreadable (%s) - quarantined, only this coin is re-seeded', sym, e.__class__.__name__)
            try:
                os.replace(p, p + f'.corrupt-{int(time.time())}')
            except OSError:
                pass
            self._idx.pop(sym, None)
            self._tail.pop(sym, None)
            return np.empty((0, 7))

    def last_t(self, sym):
        return self.index(sym)[1]

    def merge(self, sym, bars):
        """Adds closed bars (float64 [n,7]); duplicates keep the stored bar, order is restored, the file is trimmed. Returns the new last t."""
        bars = np.asarray(bars, dtype=np.float64).reshape(-1, 7)
        if not len(bars):
            return self.last_t(sym)
        with self._locks[sym]:
            a = self.load(sym)
            m = np.concatenate([a, bars]) if len(a) else bars
            m = m[np.argsort(m[:, 0], kind='stable')]
            keep = np.r_[True, np.diff(m[:, 0]) > 0]
            m = m[keep][-self.bars:]
            tmp = self.path(sym) + '.tmp'
            with open(tmp, 'wb') as f:
                np.save(f, m, allow_pickle=False)
            for attempt in range(4):                       # Windows: a reader holding the file makes os.replace raise PermissionError
                try:
                    os.replace(tmp, self.path(sym))
                    break
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.05)
            self._idx[sym] = (len(m), int(m[-1, 0]))
            self._tail[sym] = m[-48:, [0, 6]].copy()
            return int(m[-1, 0])

    def holes(self, sym):
        """[(from_ms, n_missing)] gaps inside the stored bars."""
        a = self.load(sym)
        if len(a) < 2:
            return []
        d = np.diff(a[:, 0]) // HOUR_MS
        return [(int(a[i, 0]) + HOUR_MS, int(d[i]) - 1) for i in np.nonzero(d > 1)[0]]

    def symbols(self):
        return sorted(f[:-4] for f in os.listdir(self.root) if f.endswith('.npy') and '.tmp' not in f)

    def delete(self, sym):
        self._idx.pop(sym, None)
        self._tail.pop(sym, None)
        try:
            os.remove(self.path(sym))
        except OSError:
            pass

    def disk_bytes(self, extra_dirs=()):
        total = 0
        for base in (self.root,) + tuple(extra_dirs):
            for dp, _, fs in os.walk(base):
                for f in fs:
                    try:
                        total += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
        return total


# ---------------------------------------------------------------------------------------------------- websocket
def stream_url(symbols, base=None):
    base = (base or config.BINANCE_FUTURES_WS_BASE).rstrip('/')
    return f'{base}/stream?streams=' + '/'.join(f'{s.lower()}@kline_1h' for s in symbols)


WS_SILENT_S = 300                   # A64: with hundreds of coins subscribed, this long without any message means the stream is dead


def market_url(url):
    """A64: Binance split the futures stream routes - the old `/stream` address still accepts a kline subscription but delivers NOTHING (measured 2026-12-11); market streams are under
    `/market/stream`. Only an address on the FUTURES host is rewritten: the spot feed swaps in its own host before it reaches the connection."""
    base = config.BINANCE_FUTURES_WS_BASE.rstrip('/')
    if url.startswith(base + '/stream?') and not base.endswith('/market') and base != config.SPOT_WS_BASE.rstrip('/'):
        return base + '/market' + url[len(base):]
    return url


def chunk(symbols, n):
    symbols = list(symbols)
    return [symbols[i:i + n] for i in range(0, len(symbols), max(1, n))]


TICK_HOOK = None                  # A47: broadcast.on_tick(sym, t_ms, high, low) when BROADCAST_REALTIME; None = unchanged behaviour


def _kline_dict(raw):
    try:
        d = json.loads(raw)
        return d.get('data', d)
    except Exception:  # noqa: BLE001
        return None


def _hl_from(d):
    try:
        k = d['k']
        if d.get('e') != 'kline' or k.get('i') != '1h':
            return None
        return str(d['s']), int(k['t']), float(k['h']), float(k['l'])
    except Exception:  # noqa: BLE001
        return None


def parse_kline_hl(raw):
    """A47: any 1h kline message (running or closed) -> (symbol, open time ms, high, low), else None. Never raises."""
    return _hl_from(_kline_dict(raw))


def parse_closed_kline(raw):
    """One combined-stream message -> (symbol, [t,o,h,l,c,base_vol,quote_vol]) for a CLOSED 1H candle, else None. Never raises."""
    return _closed_from(_kline_dict(raw))


def _closed_from(d):
    try:
        k = d['k']
        if d.get('e') != 'kline' or k.get('i') != '1h' or k.get('x') is not True:
            return None
        return str(d['s']), [float(k['t']), float(k['o']), float(k['h']), float(k['l']), float(k['c']), float(k['v']), float(k['q'])]
    except Exception:  # noqa: BLE001
        return None


class WsStreams:
    """Combined-stream connections with exponential reconnect back-off. `ws_factory(url, on_message)` returns an object whose run()
    blocks until the connection ends (default: websocket-client). Messages go to on_message(raw)."""

    def __init__(self, on_message, ws_factory=None, sleep=time.sleep, per_conn=None, clock=time.time):
        self.on_message, self._sleep, self._clock = on_message, sleep, clock
        self.per_conn = per_conn or config.FUTFEED_WS_STREAMS_PER_CONN
        self._factory = ws_factory or self._default_factory
        self._threads = []
        self._live = []                                   # connection objects currently running (closed by shutdown)
        self.stop = threading.Event()
        self.connects = 0
        self.last_message_at = None

    @staticmethod
    def _default_factory(url, on_message):
        import websocket

        class _W:
            app = None

            def run(self_inner):
                self_inner.app = websocket.WebSocketApp(market_url(url), on_message=lambda ws, m: on_message(m),
                                                        on_error=lambda ws, e: log.warning('futfeed websocket error: %s', e))
                self_inner.app.run_forever(ping_interval=150, ping_timeout=10)

            def close(self_inner):
                if self_inner.app is not None:
                    self_inner.app.close()
        return _W()

    def _msg(self, raw):
        self.last_message_at = self._clock()
        self.on_message(raw)

    def _loop(self, symbols):
        attempt = 0
        while not self.stop.is_set():
            started = self._clock()
            conn = None
            try:
                self.connects += 1
                conn = self._factory(stream_url(symbols), self._msg)
                self._live.append(conn)
                conn.run()
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed websocket loop failed: %s', e.__class__.__name__)
            if conn is not None and conn in self._live:
                self._live.remove(conn)
            if self.stop.is_set():
                return
            attempt = 0 if self._clock() - started > 300 else attempt + 1
            self._sleep(WS_BACKOFF[min(attempt, len(WS_BACKOFF)) - 1] if attempt else WS_BACKOFF[0])

    def start(self, symbols):
        for part in chunk(symbols, self.per_conn):
            t = threading.Thread(target=self._loop, args=(part,), daemon=True, name='futfeed-ws')
            t.start()
            self._threads.append(t)

    def shutdown(self):
        """Stops the loops AND closes the sockets (an Event alone would leave the old connections delivering candles)."""
        self.stop.set()
        for c in list(self._live):
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------------------------------- the feed
class FutFeed:
    def __init__(self, root=None, rest=None, cache=None, clock=time.time, sleep=time.sleep, features_fn=None, loader=None, alert_fn=None,
                 archive_fn=None):
        self.root = root or os.path.join(config.DATA_DIR, 'futcache')
        self.cache = cache or KlineCache(self.root)
        self.gov = Governor(clock=clock)
        self.rest = rest or RestClient(self.gov, clock=clock, sleep=sleep)
        self.gov = self.rest.gov
        self._clock, self._sleep = clock, sleep
        self._features_fn = features_fn or default_features
        self._loader = loader or fd.load_symbol
        self.expected = []                 # classified crypto perps that are TRADING (symbols)
        self.info = {}                     # symbol -> {'base','tick','step_size','min_notional','futures'}
        self.types = {}
        self.absent = {}                   # symbol -> first time it was not in exchangeInfo (epoch s)
        self.dirty = {}                    # symbol -> first missing bar (ms) that the WS did not deliver
        self._pending = collections.defaultdict(list)     # closed candles waiting for the (batched, paced) writer
        self._pending_lock = threading.Lock()
        self.features_hash = None
        self._seeded_all = False
        self.alert_fn = alert_fn                          # the ONLY outbound channel (injected by bot.py, labelled shadow health message)
        self._archive_fn = archive_fn or (lambda sym, day: fd.fetch_archive_file(fd.month_url(sym, day, kind='daily')))
        self._ws_seen = collections.defaultdict(set)      # symbol -> bar open times the WebSocket delivered (last 3 days, memory only)
        self._audit = None                                # latest audit result (also stored as futcache/audit_<day>.json)
        self._audit_day = None                            # UTC day already audited (or being audited)
        self._audit_last_try = 0.0
        self._audit_alerted = set()
        self._audit_thread = None
        self._tried_lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._seed_tried = self._load_seed_tried()   # young coins (< WINDOW_BARS of history) are 'seeded' once the archive has been asked for them (persisted: T1.3c)
        self._ws_bars = collections.Counter()        # T1.3c: bar open time (ms) -> closed candles the WebSocket delivered (status line only)
        self.last_take = {}                          # T1.3c: the latest take() verdict = the latest gap reason the shadow worker saw
        self._status_t = 0.0
        self._seed_pause_until = 0.0
        self.built_t = None
        self.last_build = {}
        self.ws_subscribed = 0                       # T1.3d: symbols handed to the WebSocket connections
        self._liquid = (None, frozenset())           # T1.3e: (hour t, coins with >= BREADTH_MIN_VOL_USD quote volume over the 24 bars before t)
        self._unhealable = set()                     # T1.3e: (symbol, first hole bar) the REST backfill could not fill (no trades that hour) - not asked again
        self._hole_scan_t = None
        self._warned_elig_t = None
        self._bf_empty = (None, set())
        self._bf_pause_until = 0.0
        self.ready_hist = collections.deque(maxlen=24)   # T1.3f: frame-ready times (s after the hour closed) of the last 24 builds
        self.last_backfill = {}                      # T1.3d: the latest backfill pass (requests, denial reason, coins still behind)
        self.catchup_started = None
        self.stop = threading.Event()
        self._lock = threading.Lock()
        self.ws = None

    # ---------------------------------------------------------------- websocket input
    def handle_ws_message(self, raw):
        d = _kline_dict(raw)                                 # parsed once (A47 review)
        hook = TICK_HOOK
        if hook is not None:
            try:
                q = _hl_from(d)
                if q is not None:
                    hook(*q)
            except Exception:  # noqa: BLE001
                pass
        p = _closed_from(d)
        if p is None:
            return
        sym, bar = p
        if not SYMBOL_RE.match(sym) or sym not in self.info:
            return
        with self._pending_lock:
            self._pending[sym].append(bar)                   # memory only: the WS thread does no file I/O
            self._ws_bars[int(bar[0])] += 1

    def flush_pending(self, pace_s=0.0):
        """Writes the queued candles, one merge per coin (paced so the top-of-the-hour burst is not a CPU spike). A candle that arrives
        after a hole marks the hole for the paced REST backfill. Returns the number of coins written."""
        with self._pending_lock:
            batch, self._pending = self._pending, collections.defaultdict(list)
        n = 0
        for sym, rows in batch.items():
            try:
                last = self.cache.last_t(sym)
                first = min(r[0] for r in rows)
                self.cache.merge(sym, rows)
                seen = self._ws_seen[sym]
                seen.update(int(r[0]) for r in rows)
                horizon = max(seen) - 3 * 24 * HOUR_MS
                if len(seen) > 80:
                    self._ws_seen[sym] = {t for t in seen if t >= horizon}
                if last is not None and int(first) - last > HOUR_MS:
                    with self._lock:
                        self.dirty.setdefault(sym, last + HOUR_MS)
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed: could not store a closed candle of %s (%s)', sym, e.__class__.__name__)
                with self._lock:
                    self.dirty.setdefault(sym, int(min(r[0] for r in rows)))      # retry through the backfill
            if pace_s:
                self._sleep(pace_s)
        return n

    # ---------------------------------------------------------------- universe
    def refresh_universe(self):
        """exchangeInfo -> TRADING USDT PERPETUAL, crypto only (U.classify_symbol with the SAME underlyingType map training uses)."""
        raw = self.rest.exchange_info()
        types, info = {}, {}
        for s in raw.get('symbols', []):
            ut = s.get('underlyingType') or 'COIN'
            if s.get('contractType') == 'TRADIFI_PERPETUAL' and ut == 'COIN':
                ut = 'TRADIFI'
            if not SYMBOL_RE.match(str(s.get('symbol', ''))):
                continue
            types[s['symbol']] = ut
            if s.get('contractType') == 'PERPETUAL' and s.get('quoteAsset') == 'USDT' and s.get('status') == 'TRADING':
                tick = next((float(f['tickSize']) for f in s.get('filters', []) if f.get('filterType') == 'PRICE_FILTER'), None)
                step = next((float(f['stepSize']) for f in s.get('filters', []) if f.get('filterType') == 'LOT_SIZE'), None)
                mn = next((float(f.get('notional', f.get('minNotional'))) for f in s.get('filters', []) if f.get('filterType') == 'MIN_NOTIONAL'), None)
                info[s['symbol']] = {'base': s['baseAsset'], 'tick': tick, 'step_size': step, 'min_notional': mn, 'futures': s['symbol']}
        keep = U.crypto_population(sorted(info), types)
        with self._lock:
            self.types = types
            self.info = {s: info[s] for s in keep}
            self.expected = keep
            now = self._clock()
            for s in self.cache.symbols():
                if s in self.info:
                    self.absent.pop(s, None)
                else:
                    self.absent.setdefault(s, now)
        self.prune()
        return keep

    def prune(self):
        """Disk hygiene: coins gone for ABSENT_DELETE_DAYS, old build outputs, stray temp dirs."""
        now = self._clock()
        for s, since in list(self.absent.items()):
            if now - since >= ABSENT_DELETE_DAYS * 86400:
                self.cache.delete(s)
                self.absent.pop(s, None)
        xs = sorted(f for f in os.listdir(self.root) if f.startswith('x_') and f.endswith('.npz'))
        for f in xs[:-KEEP_X_FILES]:
            for g in (f, f.replace('x_', 'meta_').replace('.npz', '.json'), f.replace('x_', 'pop_').replace('.npz', '.json')):
                try:
                    os.remove(os.path.join(self.root, g))
                except OSError:
                    pass
        for f in os.listdir(self.root):
            p = os.path.join(self.root, f)
            try:
                age = now - os.path.getmtime(p)
                if f == ARCHIVE_DIR and os.path.isdir(p):
                    for d in os.listdir(p):                           # T1.3c: a coin's month files older than 3 days are never needed again
                        dp = os.path.join(p, d)
                        if now - os.path.getmtime(dp) > ARCHIVE_MAX_AGE_S:
                            shutil.rmtree(dp, ignore_errors=True)
                    continue
                if ('.tmp' in f or '.corrupt-' in f) and age > 3600 and os.path.isfile(p):
                    os.remove(p)
                elif f.startswith('pop_') and age > POP_MAX_AGE_S:
                    os.remove(p)                                      # independent of x_<t>: a failing child must not pile these up
                elif f.startswith('tmp_seed_') and age > SEED_TMP_MAX_AGE_S and os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass

    def disk_ok(self):
        return self.cache.disk_bytes() < config.FUTFEED_MAX_DISK_MB * 1024 * 1024

    # ---------------------------------------------------------------- seeding (archive only: zero fapi weight)
    def seed_symbol(self, sym, now_ms=None):
        """Fills the cache of ONE coin from data.binance.vision (monthly + daily zips; NO REST: use_rest_tail=False). The bars the archive
        does not have yet (the last day or two) are left to the paced REST backfill."""
        now_ms = hour_floor_ms((now_ms if now_ms is not None else self._clock() * 1000))
        if not self.disk_ok():
            return 'disk_full'
        start = now_ms - (self.cache.bars + 100) * HOUR_MS
        arch = os.path.join(self.root, ARCHIVE_DIR)          # T1.3c: downloaded month files survive a failed attempt / a restart (pruned below)
        a = self._loader(sym, arch, start, now_ms, use_rest_tail=False)
        if len(a):
            self.cache.merge(sym, a[:, :7])                       # the bars are on disk FIRST: a crash before this line re-seeds the coin
            with self._tried_lock:
                self._seed_tried.add(sym)
            self._save_seed_tried()                               # only a REAL seed is persisted (an empty answer is asked again after a restart)
            shutil.rmtree(os.path.join(arch, sym), ignore_errors=True)    # asked and answered: the cache file holds the bars now
            return 'seeded'
        with self._tried_lock:
            self._seed_tried.add(sym)                             # this process asks once; not persisted
        shutil.rmtree(os.path.join(arch, sym), ignore_errors=True)
        return 'empty'

    def _load_seed_tried(self):
        try:
            with open(os.path.join(self.root, SEED_TRIED_FILE), encoding='utf-8') as f:
                return {s for s in json.load(f) if isinstance(s, str) and SYMBOL_RE.match(s)}
        except Exception:  # noqa: BLE001  (missing / unreadable: young coins are simply asked once more)
            return set()

    def _save_seed_tried(self):
        try:
            with self._save_lock:                                 # 4 pool workers: one writer at a time (snapshot taken inside the lock)
                with self._tried_lock:
                    data = sorted(self._seed_tried)
                tmp = os.path.join(self.root, SEED_TRIED_FILE + '.tmp')
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(data, f)
                os.replace(tmp, os.path.join(self.root, SEED_TRIED_FILE))
        except Exception as e:  # noqa: BLE001
            log.warning('futfeed: could not persist the seed-tried list (%s)', e.__class__.__name__)

    def needs_seed(self, sym):
        """A coin listed less than WINDOW_BARS hours ago can never reach WINDOW_BARS: it is seeded once (what the archive has), not forever."""
        return self.cache.index(sym)[0] < config.WINDOW_BARS and sym not in self._seed_tried

    def is_seeded(self, sym):
        n = self.cache.index(sym)[0]
        return n >= config.WINDOW_BARS or (n > 0 and sym in self._seed_tried)

    def seed_some(self, max_seconds=60.0, workers=None):
        """Seeds coins in expected order with a small thread pool (data.binance.vision only: zero fapi weight) until the time slice is used.
        Returns the number of coins that still need a seed. A full disk or an archive 418/429 ends the slice (429 also pauses seeding)."""
        t0 = self._clock()
        left = [s for s in self.expected if self.needs_seed(s)]
        if not left or self._clock() < self._seed_pause_until:
            return len(left)
        workers = max(1, int(workers or config.FUTFEED_SEED_WORKERS))
        halt = threading.Event()

        def work(sym):
            if halt.is_set() or self.stop.is_set():
                return
            try:
                if self.seed_symbol(sym) == 'disk_full':
                    log.warning('futfeed: disk cap reached - seeding stopped')
                    halt.set()
            except fd.RateLimited:
                log.warning('futfeed: the archive answered 418/429 - seeding paused for %d s', RATE_PAUSE_S)
                self._seed_pause_until = self._clock() + RATE_PAUSE_S
                halt.set()
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed: seed %s failed (%s)', sym, e.__class__.__name__)

        pending, it = set(), iter(left)
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix='futseed') as ex:
            exhausted = False
            while True:
                while not exhausted and len(pending) < workers and not halt.is_set() and not self.stop.is_set() \
                        and self._clock() - t0 <= max_seconds:
                    sym = next(it, None)
                    if sym is None:
                        exhausted = True
                        break
                    pending.add(ex.submit(work, sym))
                if not pending:
                    break
                done, pending = concurrent.futures.wait(pending, timeout=SEED_WAIT_S, return_when=concurrent.futures.FIRST_COMPLETED)
                if self.stop.is_set():
                    halt.set()
                try:
                    self.flush_pending(pace_s=0.0)                  # WS candles must not pile up in memory behind a slow archive
                except Exception as e:  # noqa: BLE001
                    log.warning('futfeed: flush during seeding failed (%s)', e.__class__.__name__)
        return len([s for s in self.expected if self.needs_seed(s)])

    # ---------------------------------------------------------------- REST backfill (gaps only)
    def backfill(self, target_t, max_seconds=None):
        """Fetches exactly the missing bars up to target_t for coins whose cache is behind or has WS holes. Paced and budgeted by the
        governor; the first Denied/429 ends this PASS (T1.3d: tick() keeps calling it, so the next pass resumes where this one stopped
        - coins already caught up are skipped), and `max_seconds` ends a pass early so the loop thread is never held for minutes.
        Returns {'requests','denied'}; self.last_backfill also carries `left` = coins still behind target_t after this pass."""
        self.flush_pending()
        sent, denied, fails = 0, None, 0
        t_end = self._clock() + max_seconds if max_seconds else None
        if self._bf_empty[0] != target_t:
            self._bf_empty = (target_t, set())            # per-hour set of coins whose REST answer had no bar (halted/delisted): not asked again
        empty = self._bf_empty[1]
        for s in self.expected:
            if s in empty:
                continue
            if t_end is not None and self._clock() >= t_end:
                denied = denied or 'slice'
                break
            last = self.cache.last_t(s)
            with self._lock:
                frm = self.dirty.get(s)
            if last is None or not self.is_seeded(s):
                continue                                     # not seeded yet: seeding, not a REST job
            if frm is None and last >= target_t:
                continue
            start = frm if frm is not None else last + HOUR_MS
            missing = int((target_t - start) // HOUR_MS) + 1
            if missing <= 0:
                with self._lock:
                    self.dirty.pop(s, None)
                continue
            try:
                bars = self.rest.klines(s, start, missing + 2)
            except Denied as d:
                denied = d.reason
                break
            except binance.RateLimited:
                denied = 'rate_limited'
                break
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed: backfill %s failed (%s)', s, e.__class__.__name__)
                fails += 1
                if fails >= 5:                                  # network down: stop instead of 500 sequential timeouts
                    denied = 'errors'
                    break
                continue
            fails = 0
            sent += 1
            if len(bars):
                self.cache.merge(s, bars)
            else:
                empty.add(s)
            capped = missing + 2 > 1500 and len(bars) >= 1500                   # the answer stopped at the 1500-bar limit: the rest was NOT asked
            reach = int(bars[-1, 0]) if len(bars) else None
            if frm is not None:
                for h_from, _k in self.cache.holes(s):
                    # a hole inside the range REST answered and still there does not exist on the exchange (no trades); never one beyond the cap
                    if h_from >= frm and (not capped or h_from <= reach):
                        self._unhealable.add((s, h_from))
            with self._lock:
                if capped:
                    self.dirty[s] = reach + HOUR_MS                    # a capped (> 1500 bars) range stays marked, resuming after the last bar it returned
                elif len(bars) < missing + 2 or self.cache.holes(s) == []:
                    self.dirty.pop(s, None)
        left = sum(1 for s in self.expected if s not in empty and self.is_seeded(s) and self.cache.index(s)[0] >= U.MIN_AGE_BARS
                   and (self.cache.last_t(s) or 0) < target_t)
        if denied == 'errors':
            self._bf_pause_until = self._clock() + 60       # network trouble: the next pass waits a minute instead of 5 s
        self.last_backfill = {'t': target_t, 'requests': sent, 'denied': denied, 'left': left}
        return {'requests': sent, 'denied': denied}

    def scan_holes(self):
        """Once per process, after seeding: holes inside the stored bars (a restart forgets the in-memory `dirty` map) go back to the backfill."""
        n = 0
        for s in self.expected:
            if not self.is_seeded(s):
                continue
            h = self.cache.holes(s)
            if h:
                with self._lock:
                    self.dirty.setdefault(s, h[0][0])
                n += 1
        return n

    # ---------------------------------------------------------------- coverage + build
    def liquid_set(self, t_ms):
        """T1.3e: the coins that can matter for hour t: quote volume of the 24 cached bars BEFORE t >= BREADTH_MIN_VOL_USD (1M$, the breadth
        population; the 5M$ train rows are a subset). A closed-candle event for a coin without trades only arrives with its next trade, so waiting
        for EVERY coin made most hours late. Computed once per hour from the cache files."""
        if self._liquid[0] == t_ms:
            return self._liquid[1]
        out = set()
        for s in self.expected:
            if self.cache.index(s)[0] < U.MIN_AGE_BARS:
                continue
            a = self.cache.tail(s)
            prev = a[a[:, 0] < t_ms][-U.VOL_WINDOW_BARS:]
            if len(prev) >= U.VOL_WINDOW_BARS and float(prev[:, 1].sum()) >= U.BREADTH_MIN_VOL_USD:
                out.add(s)
        self._liquid = (t_ms, frozenset(out))
        return self._liquid[1]

    def coverage(self, t_ms):
        """(coverage, have, expected) over the LIQUID coins of the population (T1.3e; all coins if none is liquid)."""
        self.flush_pending()
        exp = [s for s in self.expected if self.cache.index(s)[0] >= U.MIN_AGE_BARS]
        liq = self.liquid_set(t_ms)
        exp = [s for s in exp if s in liq] if len(liq) >= 0.5 * len(exp) else exp        # a tiny liquid set (holes/volume trouble) fails CLOSED: all coins count
        if not exp:
            return 0.0, 0, 0
        have = sum(1 for s in exp if self.cache.last_t(s) == t_ms)
        return have / len(exp), have, len(exp)

    def mark_recent_holes(self, t_ms):
        """T1.3e: a hole inside the last GAP_BACK_BARS bars of a coin is a synthetic bar in the frame and taints train_elig (no train row may touch
        a filled gap). Once per hour: send every such hole to the paced REST backfill (`dirty`); a hole REST could not fill is remembered."""
        if self._hole_scan_t == t_ms:
            return 0
        self._hole_scan_t = t_ms
        lo = t_ms - U.GAP_BACK_BARS * HOUR_MS
        n = 0
        for s in self.expected:
            if not self.is_seeded(s) or self.cache.index(s)[0] < U.MIN_AGE_BARS:
                continue
            for frm, _k in self.cache.holes(s):
                if frm >= lo and (s, frm) not in self._unhealable:
                    with self._lock:
                        self.dirty[s] = min(frm, self.dirty.get(s, frm))
                    n += 1
                    break
        return n

    def _scrubbed_env(self):
        env = {k: os.environ[k] for k in CHILD_ENV_KEYS if k in os.environ}
        env.update(PYTHONHASHSEED='0', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
        return env

    def build(self, t_ms, features=None):
        """Runs the child for hour t. Returns a status dict (never raises). The output is x_<t>.npz + meta_<t>.json in the cache dir.
        T1.3c: EVERY non-ok outcome is a WARNING (with the child's stderr tail), and the result is always kept as last_build."""
        res = self._build(t_ms, features)
        res['t'] = int(t_ms)
        res['ready_s'] = round(self._clock() - (int(t_ms) + HOUR_MS) / 1000.0, 1)      # T1.3f: when the frame landed, in seconds after the hour closed
        if res.get('status') == 'ok':
            self.ready_hist.append(res['ready_s'])
        if res.get('status') == 'ok':
            try:
                with open(os.path.join(self.root, f'meta_{int(t_ms)}.json'), encoding='utf-8') as f:
                    meta = json.load(f) or {}
                res['rss_mb'] = meta.get('peak_rss_mb')
                res['frame'] = meta.get('stats')
                self._warn_empty_frame(int(t_ms), res['frame'])
            except Exception:  # noqa: BLE001
                pass
        elif res.get('status') == 'no_features':                                # no futures challenger to build for: idle, not a failure
            log.info('futfeed idle for hour %s: no active futures challenger with a feature list', int(t_ms))
        else:
            log.warning('futfeed child build FAILED for hour %s: %s after %ss%s', int(t_ms), res.get('status'), res.get('seconds', '?'),
                        (' | stderr tail: ' + redact_text(str(res.get('stderr', '')).strip().replace('\n', ' | '))) if res.get('stderr') else '')
        self.last_build = res
        return res

    def _warn_empty_frame(self, t_ms, st):
        """T1.3e: a frame without any train_elig row makes the futures books score nothing (signal rate '?', 0 trades) - say why, once per hour."""
        if not st or st.get('train_elig') or self._warned_elig_t == t_ms:
            return
        self._warned_elig_t = t_ms
        log.warning('futfeed frame %s has train_elig=0: loaded %s rows %s liquid(>=5M) %s tainted(hole in last %s bars) %s of them liquid %s, other %s, '
                    'vol24 min/med/max %s/%s/%s', t_ms, st.get('loaded'), st.get('rows'), st.get('liquid_5m'), U.GAP_BACK_BARS, st.get('tainted'),
                    st.get('tainted_liquid'), st.get('atr_or_other'), st.get('vol24_min'), st.get('vol24_med'), st.get('vol24_max'))

    def _build(self, t_ms, features=None):
        feats = features or self._features_fn()
        if not feats:
            return {'status': 'no_features', 'detail': 'no active futures challenger with a feature list'}
        if not self.disk_ok():
            return {'status': 'disk_full'}
        cov, have, n_exp = self.coverage(t_ms)
        for old in (f'meta_{int(t_ms)}.json', f'x_{int(t_ms)}.npz'):          # meta first: a reader can never pair a new x with an old meta
            try:
                os.remove(os.path.join(self.root, old))
            except OSError:
                pass
        pop = os.path.join(self.root, f'pop_{t_ms}.json')
        with open(pop, 'w', encoding='utf-8') as f:
            json.dump({'t_ms': int(t_ms), 'features': list(feats), 'features_hash': self.hash_features(list(feats)), 'symbols': list(self.expected), 'info': self.info,
                       'coverage': cov, 'have': have, 'expected': n_exp}, f)
        cmd = [sys.executable, os.path.join(HERE, 'futfeed_build.py'), '--cache', self.root, '--pop', pop, '--mem-mb', str(config.FUTFEED_CHILD_MEM_MB)]
        t0 = time.time()
        try:
            r = subprocess.run(cmd, env=self._scrubbed_env(), cwd=HERE, capture_output=True, timeout=config.FUTFEED_CHILD_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return {'status': 'timeout', 'seconds': round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            return {'status': f'spawn_failed:{e.__class__.__name__}'}
        res = {'status': 'ok' if r.returncode == 0 else f'child_exit_{r.returncode}', 'seconds': round(time.time() - t0, 1), 'coverage': cov,
               'have': have, 'expected': n_exp}
        if r.returncode != 0:
            res['stderr'] = (r.stderr or b'')[-400:].decode('utf-8', 'replace')
        self.last_build = res
        self.prune()
        return res

    # ---------------------------------------------------------------- consumer side (shadow worker)
    @staticmethod
    def hash_features(feats):
        return hashlib.sha256('\n'.join(feats).encode()).hexdigest()[:16]

    def take(self, t_ms, wait_s=None, features=None):
        r = self._take(t_ms, wait_s, features)
        self.last_take = {'t': int(t_ms), 'status': r.get('status'), 'detail': r.get('detail') or (r.get('coverage') if r.get('status') == 'low_coverage' else None)}
        return r

    def _take(self, t_ms, wait_s=None, features=None):
        """The hour-t feature frame for the futures books: {'status': 'ok', 'X', 'info', 'coverage', 'meta'} or {'status': 'not_ready' |
        'low_coverage' | 'bad_file'}. Waits at most wait_s for the child (inside the shadow worker, never the cycle thread)."""
        wait_s = config.FUTFEED_WAIT_S if wait_s is None else wait_s
        x = os.path.join(self.root, f'x_{int(t_ms)}.npz')
        m = os.path.join(self.root, f'meta_{int(t_ms)}.json')
        deadline = self._clock() + wait_s
        while not (os.path.exists(x) and os.path.exists(m)):
            if self._clock() >= deadline:
                return {'status': 'not_ready'}
            self._sleep(0.5)
        try:
            with open(m, encoding='utf-8') as f:
                meta = json.load(f)
            z = np.load(x, allow_pickle=False)
            names = [str(n) for n in z['names']]
            X = pd.DataFrame(z['feat'], columns=names)
            X['symbol'] = [str(s) for s in z['symbol']]
            X['time'] = pd.to_datetime(z['time_ms'].astype(np.int64), unit='ms')
            for c in ('close', 'atr', 'vol24'):
                X[c] = z[c]
            X['train_elig'], X['trade_ok'] = z['train_elig'].astype(bool), z['trade_ok'].astype(bool)
        except Exception as e:  # noqa: BLE001
            return {'status': 'bad_file', 'detail': e.__class__.__name__}
        if features is not None and meta.get('features_hash') != self.hash_features(list(features)):
            return {'status': 'stale_features', 'meta': meta}                   # left over from a run with another feature list
        cov = float(meta.get('coverage', 0.0))
        if cov < config.FUTFEED_MIN_COVERAGE:
            return {'status': 'low_coverage', 'coverage': cov, 'meta': meta}
        return {'status': 'ok', 'X': X, 'info': {s: self.info.get(s) or meta.get('info', {}).get(s) for s in X['symbol']}, 'coverage': cov, 'meta': meta}

    HOLE_WINDOW = 50

    def data_fn(self, symbols, bars=120, upto_ms=None):
        """Candle frames (time, open, high, low, close, volume) of the last `bars` cached bars up to and INCLUDING `upto_ms` (the decision hour:
        a late worker must never see later bars) for the given symbols (open hypothetical trades). A coin with a hole in its most recent
        HOLE_WINDOW bars is left out (never a silently skipped bar: a missed SL inside it would be optimistic) - the backfill repairs it."""
        out = {}
        for s in symbols:
            a = self.cache.load(s)
            if upto_ms is not None:
                a = a[a[:, 0] <= upto_ms]
            a = a[-bars:]
            if not len(a):
                continue
            tail = a[-self.HOLE_WINDOW:, 0]
            if len(tail) > 1 and np.any(np.diff(tail) != HOUR_MS):
                log.warning('futfeed: %s has a hole in its recent candles - left out of the trade tracking until the backfill repairs it', s)
                continue
            out[s] = U.to_frame(np.column_stack([a, np.zeros(len(a))]))
        return out

    # ---------------------------------------------------------------- daily WS-vs-archive audit (T1.3, Ahmed 2026-11-15)
    def audit_day_for(self, now=None):
        now = self._clock() if now is None else now
        return time.strftime('%Y-%m-%d', time.gmtime(now - 86400))

    def run_audit(self, day):
        """Compares every cached bar of UTC `day` with yesterday's data.binance.vision daily file, coin by coin (paced; the archive is a
        public CDN: no fapi weight). Returns the summary dict, or {'day', 'unavailable': True} when the archive has not published it yet."""
        per, skipped = {}, []
        probe = 'BTCUSDT' if 'BTCUSDT' in self.expected else (self.expected[0] if self.expected else None)
        if probe is None:
            return {'day': day, 'unavailable': True}
        try:
            if self._archive_fn(probe, day) is None:
                return {'day': day, 'unavailable': True}
        except Exception as e:  # noqa: BLE001
            log.warning('futfeed audit: probe failed (%s)', e.__class__.__name__)
            return {'day': day, 'unavailable': True}
        for s in sorted(self.expected):
            if self.stop.is_set():
                break
            try:
                arch = self._archive_fn(s, day)
            except fd.RateLimited:
                log.warning('futfeed audit: archive rate-limited - stopping this pass')
                break
            except Exception as e:  # noqa: BLE001
                skipped.append(s)
                log.warning('futfeed audit: %s archive failed (%s)', s, e.__class__.__name__)
                continue
            if arch is None or not len(arch):
                skipped.append(s)
                continue
            per[s] = AU.compare_coin(self.cache.load(s), arch, day, ws_times=set(self._ws_seen.get(s) or ()) or None)
            self._sleep(0.05)
        res = AU.summarize(day, per, skipped)
        try:
            AU.save(self.root, res)
            AU.prune(self.root)
        except OSError as e:
            log.warning('futfeed audit: could not store the result (%s)', e.__class__.__name__)
        log.info('futfeed audit %s: %d coins, %d bars compared, max rel diff %.2e, %d differing, %d missing, worst %s', day, res['coins'], res['bars'],
                 res['max_rel'], res['bad'], res['missing'], res['worst'])
        if res['alert'] and day not in self._audit_alerted and self.alert_fn is not None:
            self._audit_alerted.add(day)
            try:
                self.alert_fn(AU.alert_text(res))
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed audit: alert not sent (%s)', e.__class__.__name__)
        return res

    def audit_due(self, now=None):
        now = self._clock() if now is None else now
        day = self.audit_day_for(now)
        return day if (self._audit_day != day and now - self._audit_last_try >= 3600 and self.expected and self._seeded_all) else None

    def audit_tick(self, now=None):
        """Starts at most ONE background audit pass when yesterday's archive may exist (retried hourly until it does). Never blocks the loop."""
        t = self._audit_thread
        if t is not None and t.is_alive():
            return 'running'
        day = self.audit_due(now)
        if not day:
            return 'idle'
        self._audit_last_try = self._clock() if now is None else now

        def work():
            try:
                res = self.run_audit(day)
                self._audit = res
                if not res.get('unavailable'):
                    self._audit_day = day
            except Exception as e:  # noqa: BLE001
                log.warning('futfeed audit failed: %s', e.__class__.__name__)
        self._audit_thread = threading.Thread(target=work, daemon=True, name='futfeed-audit')
        self._audit_thread.start()
        return 'started'

    def audit_result(self):
        return self._audit or AU.load_latest(self.root)

    def audit_line(self):
        try:
            return AU.line(self.audit_result())
        except Exception as e:  # noqa: BLE001
            log.warning('futfeed audit line skipped: %s', e.__class__.__name__)
            return ''

    # ---------------------------------------------------------------- T1.3c: visibility
    def seed_progress(self, io=True):
        """(seeded, expected). io=False (the /shadow command thread) reads only the in-memory index: coins not indexed yet count as not seeded."""
        exp = list(self.expected)
        if io:
            return sum(1 for s in exp if self.is_seeded(s)), len(exp)
        n = 0
        for s in exp:
            v = self.cache.peek(s)
            if v and (v[0] >= config.WINDOW_BARS or (v[0] > 0 and s in self._seed_tried)):
                n += 1
        return n, len(exp)

    def status_text(self, now=None):
        """The one-line English status the loop logs (INFO): seeding progress, cache size, WS bars, coverage, last build, last gap reason."""
        now = self._clock() if now is None else now
        done, total = self.seed_progress()
        t = hour_floor_ms(now * 1000) - HOUR_MS                       # the last CLOSED hour
        parts = [f'seeded {done}/{total} coins ({(done / total * 100 if total else 0):.0f}%)' + ('' if self._seeded_all else ' - still seeding'),
                 f'cache {self.cache.disk_bytes() / 1048576:.0f} MB',
                 f'ws bars: hour {t} -> {self._ws_bars.get(t, 0)}, current hour so far {self._ws_bars.get(t + HOUR_MS, 0)}']
        if self._seeded_all:
            cov, have, n_exp = self.coverage(t)
            parts.append(f'coverage {cov:.3f} ({have}/{n_exp})')
        else:
            parts.append('coverage n/a (seeding)')
        parts.append(self.ws_text())
        if self._seeded_all:
            parts.append(self.missing_text(t))
        parts.append(self.ready_text())
        lb = self.last_build or {}
        fr = lb.get('frame')
        if fr:
            parts.append(f"frame: rows {fr.get('rows')}, train_elig {fr.get('train_elig')}, trade_ok {fr.get('trade_ok')}, liquid {fr.get('liquid_5m')}, "
                         f"tainted {fr.get('tainted')} (liquid {fr.get('tainted_liquid')}), vol24 min/med/max "
                         f"{_m(fr.get('vol24_min'))}/{_m(fr.get('vol24_med'))}/{_m(fr.get('vol24_max'))}")
        if lb:
            parts.append(f"last build hour {lb.get('t')}: {lb.get('status')} {lb.get('seconds', '?')}s rss {lb.get('rss_mb', '?')} MB")
        else:
            parts.append('last build: none yet')
        lt = self.last_take or {}
        parts.append(f"last gap reason: {lt.get('status')} (hour {lt.get('t')})" if lt and lt.get('status') != 'ok' else
                     ('last take: ok' if lt else 'last gap reason: none yet'))
        return 'futfeed status: ' + ', '.join(parts)

    def missing_reasons(self, t_ms):
        """T1.3d: why each coin of the population lacks the bar of hour t_ms. Returns (have, {reason: [symbols]}); reasons:
        too_young (below MIN_AGE_BARS: not in the coverage denominator), not_seeded, gap_not_backfilled (the cache is more than one bar
        behind - the archive->WS gap, REST not done yet), no_ws_bar (only the bar t_ms is missing: the WebSocket did not deliver it)."""
        have, why = 0, {'too_young': [], 'not_seeded': [], 'gap_not_backfilled': [], 'no_ws_bar': []}
        for s in self.expected:
            n, last = self.cache.index(s)[0], self.cache.last_t(s)
            if last == t_ms:
                have += 1
            elif n < U.MIN_AGE_BARS:
                why['too_young'].append(s)
            elif not self.is_seeded(s):
                why['not_seeded'].append(s)
            elif last is None or last < t_ms - HOUR_MS:
                why['gap_not_backfilled'].append(s)
            else:
                why['no_ws_bar'].append(s)
        return have, why

    def missing_text(self, t_ms):
        have, why = self.missing_reasons(t_ms)
        bf = self.last_backfill or {}
        out = (f"with bar t {have}/{len(self.expected)}, missing: no_ws_bar {len(why['no_ws_bar'])}, gap_not_backfilled "
               f"{len(why['gap_not_backfilled'])}, not_seeded {len(why['not_seeded'])}, too_young {len(why['too_young'])}")
        if bf:
            out += f", last backfill: {bf.get('requests')} req, denied {bf.get('denied')}, {bf.get('left')} left"
        return out

    def ready_text(self):
        """T1.3f: the margin the shadow books have: when the last frames landed vs the hour close, against the deferred-hour deadline."""
        try:
            h = list(self.ready_hist)
        except RuntimeError:                                         # appended by the build thread while the status command reads: show nothing this time
            h = []
        if not h:
            return f'frame ready: none yet (shadow deadline +{config.SHADOW_FUT_DEADLINE_S:.0f}s)'
        s = sorted(h)
        return (f'frame ready +{h[-1]:.0f}s after the hour (last {len(h)} builds: median +{s[len(s) // 2]:.0f}s, max +{s[-1]:.0f}s; '
                f'shadow deadline +{config.SHADOW_FUT_DEADLINE_S:.0f}s)')

    def ws_text(self):
        ws = self.ws
        if ws is None:
            return 'ws: not started'
        last = getattr(ws, 'last_message_at', None)
        age = 'never' if last is None else f'{max(0, self._clock() - last):.0f}s ago'
        return (f"ws: {self.ws_subscribed} symbols subscribed in {len(getattr(ws, '_threads', []))} connections "
                f"(connects {getattr(ws, 'connects', 0)}, last message {age})")

    def status_tick(self, now=None):
        """Called every loop pass: logs the status every FUTFEED_STATUS_SEED_S while seeding, every FUTFEED_STATUS_S after. Never raises."""
        now = self._clock() if now is None else now
        every = config.FUTFEED_STATUS_S if self._seeded_all else config.FUTFEED_STATUS_SEED_S
        if now - self._status_t < every:
            return None
        self._status_t = now
        for k in [k for k in list(self._ws_bars) if k < hour_floor_ms(now * 1000) - 6 * HOUR_MS]:
            self._ws_bars.pop(k, None)
        ws = self.ws
        last = getattr(ws, 'last_message_at', None)
        if self._seeded_all and ws is not None and getattr(ws, 'connects', 0) and (last is None or self._clock() - last > WS_SILENT_S):
            log.warning('futfeed: the WebSocket is subscribed but delivers nothing (%s) - no live candles, no real-time posts',
                        'never a message' if last is None else f'last message {self._clock() - last:.0f}s ago')                    # A64: this failed silently
        try:
            msg = self.status_text(now)
        except Exception as e:  # noqa: BLE001
            log.warning('futfeed status failed: %s', e.__class__.__name__)
            return None
        log.info(msg)
        return msg

    def status_line(self):
        """The Arabic feed line printed in /shadow (read-only; no I/O beyond the in-memory index)."""
        done, total = self.seed_progress(io=False)
        if not total:
            return 'فيد الفيوتشرز: لسه بيجهّز قايمة العملات'
        if not self._seeded_all:
            return f'فيد الفيوتشرز: بيحمّل البيانات الأولية {done}/{total} عملة ({done * 100 // total}%) - الفجوات لحد ما يخلص طبيعية'
        lb = self.last_build or {}
        if not lb:
            return 'فيد الفيوتشرز: جاهز، مستني أول بناء'
        if lb.get('status') == 'no_features':
            return 'فيد الفيوتشرز: خامل - مفيش قايمة features لـ challenger فيوتشرز'
        if lb.get('status') != 'ok':
            return f"فيد الفيوتشرز: آخر بناء فشل ({lb.get('status')})"
        fr = lb.get('frame')
        frame = f" | مؤهل {fr.get('train_elig')}/{fr.get('rows')}" if fr else ''
        return (f"فيد الفيوتشرز: جاهز | تغطية {float(lb.get('coverage') or 0) * 100:.1f}% ({lb.get('have')}/{lb.get('expected')}) | "
                f"آخر بناء {lb.get('seconds')}ث{frame}")

    # ---------------------------------------------------------------- scheduler
    def tick(self, now_ms=None):
        """One scheduler step (the thread loop calls it every few seconds). Returns a short status string."""
        now_ms = int(self._clock() * 1000) if now_ms is None else now_ms
        t = hour_floor_ms(now_ms) - HOUR_MS
        if self.built_t == t:
            if self.dirty and self._clock() >= self._bf_pause_until:
                self.backfill(t, max_seconds=config.FUTFEED_BACKFILL_SLICE_S)       # T1.3e: between builds, heal the holes the scan found (paced, same governor)
            return 'idle'
        if now_ms < t + HOUR_MS + config.FUTFEED_BUILD_GRACE_S * 1000:
            cov, _, _ = self.coverage(t)
            if cov < config.FUTFEED_MIN_COVERAGE:
                return 'waiting_ws'
        if not self.expected:
            return 'no_universe'
        if self._clock() < self._bf_pause_until and now_ms < t + HOUR_MS + (config.FUTFEED_BUILD_GRACE_S + config.FUTFEED_CATCHUP_S) * 1000:
            return 'catching_up'
        self.mark_recent_holes(t)
        bf = self.backfill(t, max_seconds=config.FUTFEED_BACKFILL_SLICE_S)
        cov, _, _ = self.coverage(t)
        if (cov < config.FUTFEED_MIN_COVERAGE and self.last_backfill.get('left')
                and now_ms < t + HOUR_MS + (config.FUTFEED_BUILD_GRACE_S + config.FUTFEED_CATCHUP_S) * 1000):
            # T1.3d: a REST pass that was denied (budget / the bot's own hourly burst / a pause) used to END the hour as a gap; now the next
            # loop pass resumes the backfill until the coverage is there or the catch-up window is over (then the hour is built as a gap).
            if self.catchup_started != t:
                self.catchup_started = t
                log.info('futfeed hour %s: catching up %s coin(s) behind, coverage %.3f, backfill %s', t, self.last_backfill.get('left'), cov, bf)
            return 'catching_up'
        res = self.build(t)
        self.built_t = t
        log.info('futfeed hour %s: backfill %s, build %s', t, bf, {k: v for k, v in res.items() if k != 'stderr'})
        return 'built:' + res['status']

    def run_forever(self):
        last_uni = 0.0
        while not self.stop.is_set():
            try:
                if self._clock() - last_uni > 3600 or not self.expected:
                    try:
                        before = set(self.expected)
                        self.refresh_universe()
                        last_uni = self._clock()
                        if self.ws is None or set(self.expected) != before:
                            self.start_ws()                           # the old sockets are CLOSED first (WsStreams.shutdown)
                    except (Denied, binance.RateLimited) as e:
                        log.warning('futfeed: universe refresh skipped (%s)', getattr(e, 'reason', 'rate limited'))
                    except Exception as e:  # noqa: BLE001
                        log.warning('futfeed: universe refresh failed (%s)', e.__class__.__name__)
                self.flush_pending(pace_s=0.01)
                self.status_tick()
                if self.expected and (self._seeded_all or self.seed_some(max_seconds=20) == 0):
                    if not self._seeded_all:
                        self._seeded_all = True
                        self.scan_holes()
                    self.tick()
                    self.audit_tick()
            except Exception as e:  # noqa: BLE001
                log.exception('futfeed loop error: %s', e.__class__.__name__)
            self._sleep(5)

    def start_ws(self):
        if self.ws is not None:
            self.ws.shutdown()
        self.ws = WsStreams(self.handle_ws_message)
        self.ws.start(self.expected)
        self.ws_subscribed = len(self.expected)


def default_features():
    """Feature list of the first active futures challenger of the registry (all fut1 models share one list)."""
    try:
        import registry
        reg = registry.Registry()
        for e in reg.active_challengers():
            if e.get('kind') == 'futures':
                with open(os.path.join(reg.model_dir(e['id']), 'meta.json'), encoding='utf-8') as f:
                    return list(json.load(f)['features'])
    except Exception as e:  # noqa: BLE001
        log.warning('futfeed: cannot read the challenger feature list (%s)', e.__class__.__name__)
    return None


_FEED = None


def start(alert_fn=None):
    """Called once from bot.main() when FUTFEED_ENABLED. `alert_fn` = the labelled shadow health message (the only outbound channel). Starts
    the daemon thread; never raises."""
    global _FEED
    try:
        if not config.FUTFEED_ENABLED or _FEED is not None:
            return
        _FEED = FutFeed(alert_fn=alert_fn)
        threading.Thread(target=_FEED.run_forever, daemon=True, name='futfeed').start()      # also starts the websockets after the first universe refresh
    except Exception as e:  # noqa: BLE001
        log.warning('futfeed start failed: %s', e.__class__.__name__)


def get_feed():
    return _FEED
