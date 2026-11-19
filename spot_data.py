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


STATS = {'files_downloaded': 0, 'files_cached': 0, 'rest_calls': 0, 'current': ''}          # read by the job's progress / heartbeat lines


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
    """Closed 1h bars in [since_ms, end_ms) from the public klines endpoint. 429 / 418 -> RateLimited at once (Retry-After in the message)."""
    sess = session or FD.S
    out, st = [], int(since_ms)
    while st < end_ms:
        budget.before()
        STATS['rest_calls'] += 1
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
    MAX_REST_DAYS missing days. Sorted, de-duplicated float64 [n,7]; an empty array if the symbol has no data in the window."""
    d = os.path.join(cache_dir, symbol)
    os.makedirs(d, exist_ok=True)
    STATS['current'] = symbol
    parts, gap_from = [], None
    for ym in FD.month_range(start_ms, end_ms - 1):
        f, miss = os.path.join(d, f'{ym}.npy'), os.path.join(d, f'{ym}.none')
        if os.path.exists(f):
            STATS['files_cached'] += 1
            parts.append(np.load(f, allow_pickle=False))
            continue
        if os.path.exists(miss):
            continue
        a = FD.fetch_archive_file(spot_url(symbol, ym))
        STATS['files_downloaded'] += 1
        if a is None:
            if FD._is_recent(ym, end_ms):
                gap_from = gap_from or FD._month_start_ms(ym)
            else:
                open(miss, 'w').close()
            continue
        tmp = f + '.tmp.npy'
        np.save(tmp, a, allow_pickle=False)
        os.replace(tmp, f)
        parts.append(a)
    if gap_from is not None:
        t = max(gap_from, start_ms)
        while t + 24 * HOUR_MS <= end_ms:
            day = time.strftime('%Y-%m-%d', time.gmtime(t / 1000))
            f = os.path.join(d, f'{day}.npy')
            if os.path.exists(f):
                a = np.load(f, allow_pickle=False)
            else:
                a = FD.fetch_archive_file(spot_url(symbol, day, 'daily'))
                STATS['files_downloaded'] += 1
                if a is None:
                    break
                np.save(f + '.tmp.npy', a, allow_pickle=False)
                os.replace(f + '.tmp.npy', f)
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
