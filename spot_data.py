"""Historical SPOT 1h klines for the monthly retraining job (T1.5): data.binance.vision archives first (checksummed, immutable, no rate limit against the IPs the live bot
shares), the public REST API ONLY for the last few days the archive does not have yet, under a weight budget.

Rules (Ahmed, 2026-11-18, after the recurring spot 418 bans on the bot):
  * history comes from the monthly archive files, then the daily files of the current/previous month;
  * REST is used only for at most MAX_REST_DAYS missing days per symbol, never for history; every REST response's X-MBX-USED-WEIGHT-1M is read and the
    client throttles itself at THROTTLE_FRACTION (60 %) of the 1-minute limit; a hard cap on the number of REST calls per run;
  * ANY 429 or 418 stops the run at once (RateLimited with the Retry-After seconds): no retry, no sleeping through a ban;
  * the job never runs from the bot service (the trainer refuses to start where the bot's secrets are present: train_futures.FORBIDDEN_ENV).
Everything here is PUBLIC and UNSIGNED: no key, no order endpoint, no account endpoint. Caches are plain .npy (allow_pickle=False).
Array layout = futures_data.COLS: open_time_ms, open, high, low, close, base_volume, quote_volume (the 12-column spot CSV; newer archive files use microsecond timestamps).
"""
import os
import threading
import time

import numpy as np

import futures_data as FD


class RateLimited(FD.RateLimited):
    """A 429 / 418 from the spot REST API (or the archive host): `status` and the server's Retry-After seconds (None when absent) travel with the exception."""

    def __init__(self, msg, status=None, retry_after=None):
        super().__init__(msg)
        self.status, self.retry_after = status, retry_after

HOUR_MS = FD.HOUR_MS
SPOT_BASE = os.getenv('BINANCE_SPOT_BASE', 'https://api.binance.com')
WEIGHT_LIMIT_1M = 1200
THROTTLE_FRACTION = 0.60
MAX_REST_DAYS = 3                  # more missing days than this = a data gap: stop, never fill history through REST
MAX_REST_CALLS = 400               # hard cap per run (64 coins x a few days is ~64 calls)
KLINE_WEIGHT = 2                   # /api/v3/klines costs weight 2 (limit <= 1000); the real used weight is read from the response header


STATS = {'files_downloaded': 0, 'files_cached': 0, 'rest_calls': 0, 'current': '', 'active': set()}          # read by the job's progress / heartbeat lines
_STATS_LOCK = threading.Lock()
REST_LOCK = threading.Lock()       # the archive files are fetched in parallel; the REST tail is ONE call at a time under the shared weight budget


def bump(key, n=1):
    with _STATS_LOCK:
        STATS[key] += n


def reset_stats():
    with _STATS_LOCK:
        STATS.update(files_downloaded=0, files_cached=0, rest_calls=0, current='', active=set())


def save_atomic(path, arr):
    """temp file in the same directory (unique per process and thread) -> flush + fsync -> os.replace: a killed run leaves at most a *.part file, never a half file under the
    final name. (The archive file's sha256 was verified by futures_data.fetch_archive_file BEFORE this is called.)"""
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.part'
    with open(tmp, 'wb') as f:
        np.save(f, arr, allow_pickle=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_cached(path):
    """A cached archive file, or None when it is missing or not a sane [n,7] time-ordered array (a corrupt / truncated file is deleted so it is fetched again, never trusted)."""
    try:
        a = np.load(path, allow_pickle=False)
        if not (isinstance(a, np.ndarray) and a.ndim == 2 and a.shape[1] == 7 and len(a) > 0 and np.isfinite(a).all() and bool(np.all(np.diff(a[:, 0]) > 0))):
            raise ValueError('not a sane kline array')
        return a
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        try:
            os.remove(path)
        except OSError:
            pass
        return None


def sweep_partials(cache_dir):
    """Remove temp files a killed run left behind (*.part, and the old *.tmp.npy name). They are never read; this just keeps the volume tidy. Returns how many."""
    n = 0
    for root, _dirs, files in os.walk(cache_dir):
        for fn in files:
            if fn.endswith('.part') or fn.endswith('.tmp.npy'):
                try:
                    os.remove(os.path.join(root, fn))
                    n += 1
                except OSError:
                    pass
    return n


class DataGap(RuntimeError):
    pass


def spot_url(symbol, period, kind='monthly'):
    return f'{FD.ARCHIVE_BASE}/data/spot/{kind}/klines/{symbol}/1h/{symbol}-1h-{period}.zip'


class RestBudget:
    """Weight-aware throttle for the public REST tail. `sleep` and `clock` are injectable so tests never wait."""

    def __init__(self, limit=WEIGHT_LIMIT_1M, fraction=THROTTLE_FRACTION, max_calls=MAX_REST_CALLS, sleep=time.sleep, clock=time.time):
        self.cap = int(limit * fraction)
        self.max_calls, self.calls, self.used, self.window_start = max_calls, 0, 0, None
        self.sleep, self.clock = sleep, clock
        self.retry_after_until = 0.0

    def before(self):
        if self.calls >= self.max_calls:
            raise DataGap(f'REST call cap {self.max_calls} reached: the archive is missing too much, stopping')
        now = self.clock()
        if self.window_start is not None and now - self.window_start >= 60:
            self.used, self.window_start = 0, None
        if self.used + KLINE_WEIGHT > self.cap:
            wait = max(0.0, 61.0 - (now - (self.window_start or now)))
            self.sleep(wait)
            self.used, self.window_start = 0, None
        self.calls += 1

    def after(self, headers):
        if self.window_start is None:
            self.window_start = self.clock()
        h = {str(k).lower(): v for k, v in (headers or {}).items()}
        try:
            self.used = int(h['x-mbx-used-weight-1m'])
        except (KeyError, ValueError, TypeError):
            self.used += KLINE_WEIGHT


def rest_tail(symbol, since_ms, end_ms, budget, session=None):
    with REST_LOCK:                                                # REST stays serial: one call at a time under the weight budget
        return _rest_tail(symbol, since_ms, end_ms, budget, session)


def _rest_tail(symbol, since_ms, end_ms, budget, session=None):
    """Closed 1h bars in [since_ms, end_ms) from the public klines endpoint. 429 / 418 -> RateLimited at once (Retry-After in the message)."""
    sess = session or FD.S
    out, st = [], int(since_ms)
    while st < end_ms:
        budget.before()
        bump('rest_calls')
        r = sess.get(f'{SPOT_BASE}/api/v3/klines', params={'symbol': symbol, 'interval': '1h', 'startTime': st, 'endTime': int(end_ms) - 1, 'limit': 1000}, timeout=20)
        if r.status_code in (418, 429):
            ra = (getattr(r, 'headers', {}) or {}).get('Retry-After', '?')
            raise RateLimited(f'HTTP {r.status_code} from the spot REST API, Retry-After {ra}s: stopping the run (no retry)', status=r.status_code,
                              retry_after=int(ra) if str(ra).isdigit() else None)
        r.raise_for_status()
        budget.after(getattr(r, 'headers', {}))
        k = r.json()
        if not k:
            break
        out += [(float(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), float(x[7])) for x in k if x[6] < end_ms]
        st = int(k[-1][0]) + HOUR_MS
        if len(k) < 1000:
            break
    return np.array(out, dtype=np.float64).reshape(-1, 7)


def load_symbol(symbol, cache_dir, start_ms, end_ms, budget, session=None):
    """All closed 1h bars of `symbol` in [start_ms, end_ms): cached monthly files; daily files for the months the monthly archive has not published; REST for at most
    MAX_REST_DAYS missing days. Sorted, de-duplicated float64 [n,7]; an empty array if the symbol has no data in the window. Safe to call from several threads for DIFFERENT
    symbols (each symbol has its own directory; counters are locked; REST is serialised)."""
    d = os.path.join(cache_dir, symbol)
    os.makedirs(d, exist_ok=True)
    with _STATS_LOCK:
        STATS['current'] = symbol
        STATS['active'].add(symbol)
    try:
        return _load_symbol(symbol, d, start_ms, end_ms, budget, session)
    finally:
        with _STATS_LOCK:
            STATS['active'].discard(symbol)


def _load_symbol(symbol, d, start_ms, end_ms, budget, session):
    parts, gap_from = [], None
    for ym in FD.month_range(start_ms, end_ms - 1):
        f, miss = os.path.join(d, f'{ym}.npy'), os.path.join(d, f'{ym}.none')
        a = load_cached(f)
        if a is not None:
            bump('files_cached')
            parts.append(a)
            continue
        if os.path.exists(miss):
            continue
        a = FD.fetch_archive_file(spot_url(symbol, ym))                 # checksum verified inside; raises on a mismatch: nothing is cached then
        bump('files_downloaded')
        if a is None:
            if FD._is_recent(ym, end_ms):
                gap_from = gap_from or FD._month_start_ms(ym)
            else:
                open(miss, 'w').close()
            continue
        save_atomic(f, a)
        parts.append(a)
    if gap_from is not None:
        t = max(gap_from, start_ms)
        while t + 24 * HOUR_MS <= end_ms:
            day = time.strftime('%Y-%m-%d', time.gmtime(t / 1000))
            f = os.path.join(d, f'{day}.npy')
            a = load_cached(f)
            if a is not None:
                bump('files_cached')
            else:
                a = FD.fetch_archive_file(spot_url(symbol, day, 'daily'))
                bump('files_downloaded')
                if a is None:
                    break
                save_atomic(f, a)
            parts.append(a)
            t += 24 * HOUR_MS
        missing_days = (end_ms - t) / (24 * HOUR_MS)
        if missing_days > MAX_REST_DAYS:
            raise DataGap(f'{symbol}: {missing_days:.1f} days missing from the archive (more than {MAX_REST_DAYS}): not filling history through REST')
        if t < end_ms:
            r = rest_tail(symbol, t, end_ms, budget, session)
            if len(r):
                parts.append(r)
    if not parts:
        return np.empty((0, 7))
    a = np.concatenate(parts)
    a = a[(a[:, 0] >= start_ms) & (a[:, 0] + HOUR_MS <= end_ms)]
    a = a[np.argsort(a[:, 0], kind='stable')]
    keep = np.r_[True, np.diff(a[:, 0]) > 0] if len(a) else np.empty(0, bool)
    return a[keep]


def missing_share(a):
    """Share of missing hourly bars inside a loaded series (0.0 = contiguous). The features / labels / vol24 are POSITIONAL (train.py and the live bot alike), so a hole misaligns them."""
    if len(a) < 2:
        return 0.0
    span = (a[-1, 0] - a[0, 0]) / HOUR_MS + 1
    return float(max(0.0, 1.0 - len(a) / span))
