"""Futures-data archive downloader for R-model v3 (research/PREREG_DRAFT_R_MODEL_V3.md section 5). REPORT ONLY, research; public, unsigned data.binance.vision files only
(no REST, no key, zero API weight). Every zip is checked against its published .CHECKSUM (sha256) before it is kept; a mismatch is refetched once, then counted as a FAILURE
(R-0g: the study STOPS on any). Cached on the volume and resumable: a file already verified is never downloaded again.

Datasets (USD-M perpetuals): fundingRate (monthly), premiumIndexKlines 1h (monthly; the months without a monthly file yet come from the daily files), metrics (daily; OI, taker)."""
import calendar
import concurrent.futures as cf
import hashlib
import os
import re
import time

import futures_data as FD

DAY_MS = 86_400_000
WORKERS = 4
TIME_LIMIT_S = 4 * 3600


def _ym(ms):
    return time.strftime('%Y-%m', time.gmtime(ms / 1000))


def months(start_ms, end_ms):
    out, y, m = [], int(_ym(start_ms)[:4]), int(_ym(start_ms)[5:])
    while f'{y:04d}-{m:02d}' <= _ym(end_ms - 1):
        out.append(f'{y:04d}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def days_of(ym, start_ms, end_ms):
    y, m = int(ym[:4]), int(ym[5:])
    out = []
    for d in range(1, 32):
        try:
            ms = calendar.timegm(time.strptime(f'{y:04d}-{m:02d}-{d:02d}', '%Y-%m-%d')) * 1000
        except ValueError:
            break
        if start_ms - DAY_MS < ms < end_ms:
            out.append(f'{y:04d}-{m:02d}-{d:02d}')
    return out


def path(ds, sym, period, kind='monthly'):
    if ds == 'funding':
        return f'data/futures/um/monthly/fundingRate/{sym}/{sym}-fundingRate-{period}.zip'
    if ds == 'premium':
        return f'data/futures/um/{kind}/premiumIndexKlines/{sym}/1h/{sym}-1h-{period}.zip'
    if ds == 'metrics':
        return f'data/futures/um/daily/metrics/{sym}/{sym}-metrics-{period}.zip'
    raise ValueError(ds)


def plan(symbols, metrics_symbols, start_ms, end_ms):
    """[(dataset, key, fallback keys if the monthly file is not published)] in a deterministic order."""
    ms = months(start_ms, end_ms)
    recent = _ym(end_ms - 45 * DAY_MS)                          # only the last ~2 months can lack a monthly premium file; older 404s = not listed yet (no daily fallback)
    out = []
    for s in symbols:
        out += [('funding', path('funding', s, m), ()) for m in ms]
        out += [('premium', path('premium', s, m), tuple(path('premium', s, d, 'daily') for d in days_of(m, start_ms, end_ms)) if m >= recent else ()) for m in ms]
    for s in metrics_symbols:
        out += [('metrics', path('metrics', s, d), ()) for m in ms for d in days_of(m, start_ms, end_ms)]
    return out


def _local(cache, key):
    return os.path.join(cache, *key.split('/'))


def _cached(cache, key):
    """'ok' (file + sidecar present AND the file hashes to the sidecar: the cache is re-hashed on every read, QA finding 8), 'corrupt' (a file whose hash differs / unreadable sidecar:
    both files are removed so the caller refetches) or None (not cached)."""
    p = _local(cache, key)
    if not (os.path.exists(p) and os.path.exists(p + '.sha256')):
        return None
    try:
        with open(p + '.sha256', encoding='ascii') as f:
            want = f.read().strip().lower()
        with open(p, 'rb') as f:
            got = hashlib.sha256(f.read()).hexdigest()
        if got == want:
            return 'ok'
    except (OSError, UnicodeDecodeError):
        pass
    for q in (p, p + '.sha256'):
        try:
            os.remove(q)
        except OSError:
            pass
    return 'corrupt'


def fetch_one(cache, key, get=None):
    """-> ('ok' | 'cached' | 'repaired' | 'missing' | 'bad', bytes). Never keeps an unverified file; a cached file whose hash no longer matches its sidecar is deleted and refetched ('repaired')."""
    get = get or FD._http_get
    c0 = _cached(cache, key)
    if c0 == 'ok':
        return 'cached', 0
    url = f'{FD.ARCHIVE_BASE}/{key}'
    for attempt in (1, 2):
        z = get(url)
        if z is None:
            return 'missing', 0
        c = get(url + '.CHECKSUM')
        m = re.match(r'\s*([0-9a-fA-F]{64})\b', (c or b'').decode('ascii', 'ignore'))
        if m and hashlib.sha256(z).hexdigest() == m.group(1).lower():
            p = _local(cache, key)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p + '.tmp', 'wb') as f:
                f.write(z)
            os.replace(p + '.tmp', p)
            with open(p + '.sha256', 'w', encoding='ascii') as f:
                f.write(m.group(1).lower())
            return ('repaired' if c0 == 'corrupt' else 'ok'), len(z)
    return 'bad', 0


def fetch(items, cache, workers=WORKERS, time_limit_s=TIME_LIMIT_S, get=None, log=print, clock=time.time):
    """Downloads the plan; a monthly file that is not published falls back to its daily files. Stops cleanly at the time limit (the rest stays for the next run).
    Returns stats (counts per dataset and outcome, MB, seconds, files per second, failures, stopped_by_time)."""
    t0 = clock()
    st = dict(ok=0, cached=0, repaired=0, missing=0, bad=0, mb=0.0, per_ds={}, failures=[], stopped_by_time=False, stopped_by_bad=False, planned=len(items), by_key={})
    queue = [(ds, k, fb) for ds, k, fb in items]
    done = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        while queue:
            if st['bad']:                                        # R-0g: a checksum failure after one refetch STOPS the download (nothing more is fetched; the job then stops)
                st['stopped_by_bad'] = True
                break
            if clock() - t0 > time_limit_s:
                st['stopped_by_time'] = True
                break
            batch, queue = queue[:workers * 8], queue[workers * 8:]
            for (ds, k, fb), (res, n) in zip(batch, ex.map(lambda x: fetch_one(cache, x[1], get), batch)):
                d = st['per_ds'].setdefault(ds, dict(ok=0, cached=0, repaired=0, missing=0, bad=0))
                d[res] += 1
                st[res] += 1
                st['by_key'][k] = res
                st['mb'] += n / 1e6
                if res == 'bad':
                    st['failures'].append(k)
                if res == 'missing' and fb:
                    queue = [(ds, f, ()) for f in fb] + queue
                done += 1
            if done % 2000 < workers * 8:
                log(f'  FUTARCHIVE {done} files, {st["ok"]} new / {st["cached"]} cached / {st["missing"]} missing / {st["bad"]} bad, {int(clock() - t0)} s')
    st['seconds'] = round(clock() - t0, 1)
    st['files_per_s'] = round((st['ok'] + st['missing'] + st['bad']) / st['seconds'], 2) if st['seconds'] > 0 else None
    st['mb'] = round(st['mb'], 1)
    return st


_KEY = re.compile(r'/(?P<sym>[A-Z0-9_]+)/(?:1h/)?(?P=sym)-(?:1h-|fundingRate-|metrics-)(?P<per>\d{4}-\d{2}(?:-\d{2})?)\.zip$')


def holes(by_key):
    """Files NOT published that sit INSIDE a symbol's coverage (a present file before AND after them): [(dataset, symbol, period)]. A missing run at the start (not listed yet) or at the end (not
    published yet) is normal and not a hole; a monthly premium file replaced by its present daily files is not a hole. QA finding 8 / R-0f: holes are reported, never silently interpolated."""
    series = {}
    for k, res in by_key.items():
        m = _KEY.search(k)
        if not m:
            continue
        ds = 'funding' if 'fundingRate' in k else ('metrics' if '/metrics/' in k else 'premium')
        series.setdefault((ds, m.group('sym')), []).append((m.group('per'), res))
    out = []
    pos = lambda per: per if len(per) == 10 else per + '-00'    # noqa: E731  (a monthly file sorts before the days of its month)
    for (ds, sym), rows in sorted(series.items()):
        have = [pos(per) for per, res in rows if res in ('ok', 'cached', 'repaired')]
        if not have:
            continue
        lo, hi = min(have), max(have)
        for per, res in sorted(rows):
            if res != 'missing' or not (lo < pos(per) < hi):
                continue
            if len(per) == 7 and any(q.startswith(per + '-') and not q.endswith('-00') for q in have):
                continue                                          # the monthly file is absent but its daily files are there
            out.append((ds, sym, per))
    return out


def report(st, n_sym, n_met, start_ms, end_ms):
    hl = holes(st.get('by_key') or {})
    v = ('STOP (NEEDS DECISION): checksum failures after one refetch' if st['bad'] else ('PARTIAL (time limit; run again to resume)' if st['stopped_by_time'] else
         ('COMPLETE' if not hl else f'COMPLETE BUT {len(hl)} HOLE(S) INSIDE THE COVERAGE OF A SYMBOL (see below; the builder must treat them as missing, never interpolate)')))
    L = [f"FUTARCHIVE (R-model v3 data, report only): {n_sym} futures symbols (funding + premium), {n_met} with metrics (OI / taker), {_ym(start_ms)} .. {_ym(end_ms - 1)}; "
         f"planned {st['planned']} files (+ daily fallbacks); new {st['ok']} ({st['mb']} MB), cached {st['cached']}, re-fetched after a failed re-hash {st.get('repaired', 0)}, not published {st['missing']}, checksum failures {st['bad']}; "
         f"{st['seconds']} s, {st['files_per_s']} files/s (downloads only) -> {v}"]
    for ds, d in sorted(st['per_ds'].items()):
        L.append(f"  {ds}: new {d['ok']}, cached {d['cached']}, not published {d['missing']}, failures {d['bad']}")
    if st['failures']:
        L.append('  failures: ' + ', '.join(st['failures'][:20]))
    if hl:
        L.append('  holes: ' + ', '.join(f'{d}/{sy}/{pe}' for d, sy, pe in hl[:30]) + (f' ... (+{len(hl) - 30} more)' if len(hl) > 30 else ''))
    return L
