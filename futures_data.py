"""Historical USD-M futures 1h klines from data.binance.vision (public archive, checksummed).

Why the archive and not the REST API: no rate limit against the IPs the live bot shares, and the
archive keeps DELISTED perpetuals (no survivorship bias). REST (public fapi/v1/klines, throttled) is
used ONLY for the last bars the archive does not have yet.

Everything here is PUBLIC and UNSIGNED: no API key, no order endpoint, no account endpoint.
Caches are plain .npy (allow_pickle=False). Monthly archive files are immutable -> cached forever.
"""
import calendar
import hashlib
import io
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import requests

ARCHIVE_BASE = os.getenv('BINANCE_VISION_BASE', 'https://data.binance.vision')
LISTING_BASE = os.getenv('BINANCE_VISION_LISTING', 'https://s3-ap-northeast-1.amazonaws.com/data.binance.vision')
FAPI_BASE = os.getenv('BINANCE_FUTURES_BASE', 'https://fapi.binance.com')
MONTHLY_PREFIX = 'data/futures/um/monthly/klines/'
HOUR_MS = 3_600_000
# columns of the cached arrays: open_time_ms, open, high, low, close, volume(base), quote_volume
COLS = ('t', 'open', 'high', 'low', 'close', 'base_volume', 'volume')
_SYMBOL_RE = re.compile(r'^[A-Z0-9]+USDT$')          # perpetuals only: no dated contracts (BTCUSDT_240628), no USDC pairs

# REST tail throttle: ~25% of the 2400 weight/min limit; one klines call (limit<=1500) costs weight 10
REST_MIN_INTERVAL_S = 1.0
_last_rest = [0.0]

S = requests.Session()
S.headers['User-Agent'] = 'research-job'


class RateLimited(RuntimeError):
    pass


def _parse_klines_csv(raw_bytes):
    """CSV bytes (with or without header) -> float64 array [n, 7]; handles ms or us timestamps."""
    rows = []
    for line in raw_bytes.decode('ascii', 'ignore').splitlines():
        p = line.split(',')
        if len(p) < 8 or not p[0].strip().lstrip('-').isdigit():
            continue                                   # header row / junk
        rows.append((float(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5]), float(p[7])))
    a = np.array(rows, dtype=np.float64).reshape(-1, 7)
    if len(a) and a[0, 0] > 1e14:                      # microseconds (newer archive files)
        a[:, 0] //= 1000
    return a


def verify_and_read_zip(zip_bytes, checksum_text):
    """Verify sha256 of the zip against the .CHECKSUM text ('<hex>  <name>') and return the CSV bytes.
    Raises ValueError on mismatch or a malformed checksum - never returns unverified data."""
    m = re.match(r'\s*([0-9a-fA-F]{64})\b', checksum_text or '')
    if not m:
        raise ValueError('malformed checksum file')
    got = hashlib.sha256(zip_bytes).hexdigest()
    if got.lower() != m.group(1).lower():
        raise ValueError('sha256 mismatch')
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        names = [n for n in z.namelist() if n.endswith('.csv')]
        if len(names) != 1:
            raise ValueError('unexpected zip members')
        return z.read(names[0])


def _http_get(url, timeout=30, tries=4):
    last = None
    for attempt in range(tries):
        try:
            r = S.get(url, timeout=timeout)
            if r.status_code == 404:
                return None
            if r.status_code in (418, 429):
                raise RateLimited(f'HTTP {r.status_code}')
            r.raise_for_status()
            return r.content
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1 + attempt)
    raise RuntimeError(f'download failed: {type(last).__name__}')


def month_url(symbol, ym, kind='monthly'):
    return f'{ARCHIVE_BASE}/data/futures/um/{kind}/klines/{symbol}/1h/{symbol}-1h-{ym}.zip'


def fetch_archive_file(url):
    """Download one archive zip + its checksum; returns float64 array [n,7] or None if not published."""
    z = _http_get(url)
    if z is None:
        return None
    c = _http_get(url + '.CHECKSUM')
    if c is None:
        raise ValueError('archive file without checksum: refusing to use it')
    return _parse_klines_csv(verify_and_read_zip(z, c.decode('ascii', 'ignore')))


def list_symbols():
    """All USDT perpetual symbols that have a monthly archive (includes delisted ones)."""
    out, marker = [], ''
    while True:
        url = f'{LISTING_BASE}?delimiter=/&prefix={MONTHLY_PREFIX}' + (f'&marker={marker}' if marker else '')
        body = _http_get(url)
        if body is None:
            break
        root = ET.fromstring(body)
        ns = {'s': root.tag.split('}')[0].strip('{')} if root.tag.startswith('{') else {}
        q = (lambda t: f's:{t}') if ns else (lambda t: t)
        for cp in root.findall(q('CommonPrefixes'), ns):
            pref = cp.find(q('Prefix'), ns).text
            sym = pref[len(MONTHLY_PREFIX):].strip('/')
            if _SYMBOL_RE.match(sym):
                out.append(sym)
        trunc = root.find(q('IsTruncated'), ns)
        nxt = root.find(q('NextMarker'), ns)
        if trunc is not None and trunc.text == 'true' and nxt is not None and nxt.text:
            marker = nxt.text
        else:
            break
    return sorted(set(out))


def month_range(start_ms, end_ms):
    """['YYYY-MM', ...] covering start_ms..end_ms (UTC)."""
    s = time.gmtime(start_ms / 1000)
    e = time.gmtime(end_ms / 1000)
    y, m, out = s.tm_year, s.tm_mon, []
    while (y, m) <= (e.tm_year, e.tm_mon):
        out.append(f'{y:04d}-{m:02d}')
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def rest_tail(symbol, since_ms, now_ms=None):
    """Closed 1h bars from since_ms until now via PUBLIC fapi klines, throttled; aborts on 429/418."""
    now_ms = now_ms or int(time.time() * 1000)
    out, st = [], since_ms
    while st < now_ms:
        wait = REST_MIN_INTERVAL_S - (time.time() - _last_rest[0])
        if wait > 0:
            time.sleep(wait)
        _last_rest[0] = time.time()
        r = S.get(f'{FAPI_BASE}/fapi/v1/klines', params={'symbol': symbol, 'interval': '1h', 'startTime': int(st), 'limit': 1500}, timeout=20)
        if r.status_code in (418, 429):
            raise RateLimited(f'HTTP {r.status_code}')
        r.raise_for_status()
        k = r.json()
        if not k:
            break
        out += [(float(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), float(x[7])) for x in k if x[6] < now_ms]
        st = k[-1][0] + HOUR_MS
        if len(k) < 1500:
            break
    return np.array(out, dtype=np.float64).reshape(-1, 7)


def load_symbol(symbol, cache_dir, start_ms, end_ms=None, use_rest_tail=True):
    """All closed 1h bars of `symbol` from start_ms to end_ms: cached monthly files, daily files for
    months the monthly archive has not published yet, REST for the remainder. Returns float64 [n,7]
    sorted, de-duplicated; empty array if the symbol has no data in the window."""
    end_ms = end_ms or int(time.time() * 1000)
    d = os.path.join(cache_dir, symbol)
    os.makedirs(d, exist_ok=True)
    parts, gap_from = [], None
    for ym in month_range(start_ms, end_ms - 1):
        f = os.path.join(d, f'{ym}.npy')
        miss = os.path.join(d, f'{ym}.none')
        if os.path.exists(f):
            parts.append(np.load(f, allow_pickle=False))
            continue
        if os.path.exists(miss):
            continue
        a = fetch_archive_file(month_url(symbol, ym))
        if a is None:
            if _is_recent(ym, end_ms):
                gap_from = gap_from or _month_start_ms(ym)      # not published yet: fill from daily files + REST
            else:
                open(miss, 'w').close()                       # symbol did not exist / was delisted before this month
            continue
        tmp = f + '.tmp.npy'
        np.save(tmp, a, allow_pickle=False)
        os.replace(tmp, f)
        parts.append(a)
    if gap_from is not None:
        tail, last = _daily_then_rest(symbol, gap_from, end_ms, use_rest_tail)
        if len(tail):
            parts.append(tail)
    if not parts:
        return np.empty((0, 7))
    a = np.concatenate(parts)
    a = a[(a[:, 0] >= start_ms) & (a[:, 0] + HOUR_MS <= end_ms)]
    a = a[np.argsort(a[:, 0], kind='stable')]
    keep = np.r_[True, np.diff(a[:, 0]) > 0] if len(a) else np.empty(0, bool)
    return a[keep]


def _month_start_ms(ym):
    return calendar.timegm(time.strptime(ym + '-01', '%Y-%m-%d')) * 1000


def _is_recent(ym, end_ms):
    """A month whose monthly file may not be published yet: the last two calendar months."""
    cur = time.gmtime(end_ms / 1000)
    y, m = int(ym[:4]), int(ym[5:])
    return (cur.tm_year * 12 + cur.tm_mon) - (y * 12 + m) <= 1


def _daily_then_rest(symbol, from_ms, end_ms, use_rest):
    days, t = [], from_ms
    arrs = []
    while t + 24 * HOUR_MS <= end_ms:
        day = time.strftime('%Y-%m-%d', time.gmtime(t / 1000))
        a = fetch_archive_file(month_url(symbol, day, kind='daily'))
        if a is None:
            break
        arrs.append(a)
        t += 24 * HOUR_MS
    if use_rest and t < end_ms:
        try:
            r = rest_tail(symbol, t, end_ms)
        except RateLimited:
            raise
        except Exception:  # noqa: BLE001
            r = np.empty((0, 7))
        if len(r):
            arrs.append(r)
    return (np.concatenate(arrs) if arrs else np.empty((0, 7))), t


def fetch_underlying_types():
    """{symbol: underlyingType} for every CURRENT symbol in the public exchangeInfo (weight 1), ALL contract types.
    T1.1d fix: this used to keep only contractType == 'PERPETUAL', but Binance lists the stock/ETF/commodity/FX perps as
    'TRADIFI_PERPETUAL', so they were missing from the dict and the caller's default ('COIN') let them in. A TRADIFI_PERPETUAL
    reported as COIN is still returned as 'TRADIFI'. Delisted symbols are absent -> classified by universe.classify_symbol."""
    r = S.get(f'{FAPI_BASE}/fapi/v1/exchangeInfo', timeout=30)
    r.raise_for_status()
    out = {}
    for s in r.json().get('symbols', []):
        ut = s.get('underlyingType') or 'COIN'
        if s.get('contractType') == 'TRADIFI_PERPETUAL' and ut == 'COIN':
            ut = 'TRADIFI'
        out[s['symbol']] = ut
    return out
