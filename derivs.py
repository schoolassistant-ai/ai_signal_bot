"""Derivatives positioning features, point in time (research/PREREG_DRAFT_POSITIONING_FILTER.md, I-020). REPORT ONLY, research; reads ONLY the checksummed files that futarchive.py cached
(public data.binance.vision; no REST, no key). Nothing here is imported by the bot.

Decision time T of a signal = the open of its entry bar (sig['te']) = the close of the signal bar. The metrics measures use rows stamped at or before T - 5 minutes; the premium measure uses a bar that closed at T - 1 h or earlier:
  oi24 = OI(T - 5 min) / OI(T - 24 h - 5 min) - 1                      OI = sum_open_interest (contracts); the last row at or before the target, at most 30 min older than it
  tk24 = mean over the 5-min rows in (T - 24 h - 5 min, T - 5 min] of (r - 1) / (r + 1),  r = sum_taker_long_short_vol_ratio (> 0, finite); fewer than 200 valid rows = missing
  prem = close of the 1 h premium-index kline that OPENED at T - 2 h (it closed at T - 1 h, a full bar before the decision; the premium kline's close IS the premium (mark - index) / index)
A missing value is NaN and is never forward-filled; a signal with a NaN is never filtered by that measure. The files hold their rows in NO guaranteed order (a real metrics day starts 00:00,
00:45, 00:10 ...): rows are sorted, duplicates dropped (first kept) before use. Two contracts of one coin (plain and 1000x) are tried in the order of the mapping; a NaN of the first is
filled from the next (the plain contract is the one the bot trades)."""
import io
import os
import time
import zipfile

import numpy as np

import futarchive as FA

HOUR_MS = 3_600_000
MIN_MS = 60_000
LAG_MS = 5 * MIN_MS
DAY_MS = 86_400_000
OI_MAX_AGE_MS = 30 * MIN_MS
TK_MIN_ROWS = 200
MIN_CUT_ROWS = 300
MEASURES = ('oi24', 'tk24', 'prem')
RULES = ('P1', 'P2', 'P3')                                   # P1 open interest, P2 taker flow, P3 premium (prereg section 2)
RULE_MEASURE = dict(P1='oi24', P2='tk24', P3='prem')


# ------------------------------------------------------------------------------------------------ parsing (untrusted bytes: only numbers are read)
def _csv_bytes(zip_bytes):
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        names = [n for n in z.namelist() if n.endswith('.csv')]
        if len(names) != 1:
            raise ValueError('unexpected zip members')
        return z.read(names[0])


def _sorted_unique(t, *cols):
    o = np.argsort(t, kind='stable')
    t = t[o]
    keep = np.r_[True, np.diff(t) > 0] if len(t) else np.zeros(0, bool)
    return (t[keep],) + tuple(c[o][keep] for c in cols)


def parse_metrics(csv_bytes):
    """-> (t_ms int64, oi float64, ratio float64), sorted, duplicates dropped; a row that does not parse is skipped (counted by the caller through the row count)."""
    t, oi, r, days = [], [], [], {}
    for ln in csv_bytes.decode('ascii', 'ignore').splitlines():
        p = ln.split(',')
        if len(p) < 8 or not p[0][:2] == '20':
            continue                                       # header / junk
        s0 = p[0].strip()
        try:
            if s0.isdigit():                               # an epoch-ms stamp (not seen in the files so far)
                ts = int(s0)
            else:
                d = days.get(s0[:10])
                if d is None:
                    d = days[s0[:10]] = int(np.datetime64(s0[:10], 'D').astype('int64')) * DAY_MS
                ts = d + int(s0[11:13]) * HOUR_MS + int(s0[14:16]) * MIN_MS + int(s0[17:19]) * 1000
            a, b = float(p[2]), float(p[7])
        except ValueError:
            continue
        t.append(ts)
        oi.append(a)
        r.append(b)
    return _sorted_unique(np.asarray(t, dtype=np.int64), np.asarray(oi, dtype=np.float64), np.asarray(r, dtype=np.float64))


def parse_premium(csv_bytes):
    """-> (open_ms int64, close float64) of a 1 h premium-index kline file (header optional; open time in ms, or in microseconds in a newer file: > 1e14 is divided by 1000)."""
    t, c = [], []
    for ln in csv_bytes.decode('ascii', 'ignore').splitlines():
        p = ln.split(',')
        if len(p) < 5 or not p[0][:1].isdigit():
            continue
        try:
            o, cl = int(p[0]), float(p[4])
        except ValueError:
            continue
        t.append(o // 1000 if o > 10 ** 14 else o)
        c.append(cl)
    return _sorted_unique(np.asarray(t, dtype=np.int64), np.asarray(c, dtype=np.float64))


# ------------------------------------------------------------------------------------------------ reading the cache
def _read_cached(cache, key):
    """The CSV bytes of a cached key (the file is re-hashed against its sidecar by futarchive._cached; a file that is not a readable single-csv zip counts as absent), or None (absent / corrupt:
    counted by the caller as missing, never guessed)."""
    if FA._cached(cache, key) != 'ok':
        return None
    try:
        with open(FA._local(cache, key), 'rb') as f:
            return _csv_bytes(f.read())
    except (OSError, ValueError, zipfile.BadZipFile):
        return None


def load_metrics(cache, sym, start_ms, end_ms):
    """Metrics rows of a contract in [start_ms - 25 h, end_ms) (the look-back of the 24 h measures) -> (dict(t, oi, r), n_days_found, n_days_wanted)."""
    lo = start_ms - DAY_MS - 2 * HOUR_MS
    ts, oi, rr, found, wanted = [], [], [], 0, 0
    for ym in FA.months(lo, end_ms):
        for d in FA.days_of(ym, lo, end_ms):
            wanted += 1
            z = _read_cached(cache, FA.path('metrics', sym, d))
            if z is None:
                continue
            a = parse_metrics(z)
            if len(a[0]):
                found += 1
                ts.append(a[0]), oi.append(a[1]), rr.append(a[2])
    if not ts:
        return dict(t=np.zeros(0, np.int64), oi=np.zeros(0), r=np.zeros(0)), 0, wanted
    t, o, r = _sorted_unique(np.concatenate(ts), np.concatenate(oi), np.concatenate(rr))
    return dict(t=t, oi=o, r=r), found, wanted


def load_premium(cache, sym, start_ms, end_ms):
    """1 h premium-index klines of a contract in [start_ms - 2 h, end_ms): the monthly file where it is cached, else the daily files of that month. -> dict(t, c)."""
    lo = start_ms - 2 * HOUR_MS
    ts, cs = [], []
    for ym in FA.months(lo, end_ms):
        z = _read_cached(cache, FA.path('premium', sym, ym))
        zs = [z] if z is not None else [x for x in (_read_cached(cache, FA.path('premium', sym, d, 'daily')) for d in FA.days_of(ym, lo, end_ms)) if x is not None]
        for zb in zs:
            a = parse_premium(zb)
            ts.append(a[0]), cs.append(a[1])
    if not ts:
        return dict(t=np.zeros(0, np.int64), c=np.zeros(0))
    t, c = _sorted_unique(np.concatenate(ts), np.concatenate(cs))
    return dict(t=t, c=c)


# ------------------------------------------------------------------------------------------------ the three measures
def _last_at(t, v, target, max_age):
    """v of the last row with t <= target and target - t <= max_age, else NaN."""
    out = np.full(len(target), np.nan)
    if not len(t):
        return out
    i = np.searchsorted(t, target, side='right') - 1
    ok = (i >= 0) & (target - t[np.maximum(i, 0)] <= max_age)
    out[ok] = v[i[ok]]
    return out


def oi24(m, T):
    T = np.asarray(T, dtype=np.int64)
    oi = np.where(np.isfinite(m['oi']) & (m['oi'] > 0), m['oi'], np.nan)
    a = _last_at(m['t'], oi, T - LAG_MS, OI_MAX_AGE_MS)
    b = _last_at(m['t'], oi, T - DAY_MS - LAG_MS, OI_MAX_AGE_MS)
    with np.errstate(invalid='ignore', divide='ignore'):
        return a / b - 1.0


def tk24(m, T):
    T = np.asarray(T, dtype=np.int64)
    out = np.full(len(T), np.nan)
    if not len(m['t']):
        return out
    r = m['r']
    valid = np.isfinite(r) & (r > 0)
    with np.errstate(divide='ignore', invalid='ignore'):
        x = np.where(valid, (r - 1.0) / (r + 1.0), 0.0)
    cs, cc = np.r_[0.0, np.cumsum(x)], np.r_[0, np.cumsum(valid)]
    lo = np.searchsorted(m['t'], T - DAY_MS - LAG_MS, side='right')           # (T - 24 h - 5 min, T - 5 min]
    hi = np.searchsorted(m['t'], T - LAG_MS, side='right')
    n = cc[hi] - cc[lo]
    ok = n >= TK_MIN_ROWS
    out[ok] = (cs[hi] - cs[lo])[ok] / n[ok]
    return out


def prem(p, T):
    T = np.asarray(T, dtype=np.int64)
    c = np.where(np.isfinite(p['c']), p['c'], np.nan)
    return _last_at(p['t'], c, (T // HOUR_MS) * HOUR_MS - 2 * HOUR_MS, 0)         # the bar that opened exactly two hours before the entry bar (closed at T - 1 h)


def contract_features(m, p, T):
    return dict(oi24=oi24(m, T), tk24=tk24(m, T), prem=prem(p, T))


def build_features(sig, coins, mapping, cache, start_ms, end_ms, log=print, plain_only=False):
    """Per signal of `sig` (needs cid, te): dict(oi24, tk24, prem) float arrays (NaN = missing) plus a coverage dict. One coin at a time (memory), contracts in mapping order, NaN of the first
    filled from the next. coins[cid] -> mapping[coin] = [futures symbols]. plain_only=True (the prereg's sensitivity line) uses the FIRST contract only. Also returns, per measure, which contract
    each value came from (feat_src[k]: -1 missing, 0 first / plain, 1 next ...) and cov['alt_share'] = the share of finite values taken from a later contract (a 1000x one)."""
    n = len(sig['te'])
    feat = {k: np.full(n, np.nan) for k in MEASURES}
    src = {k: np.full(n, -1, dtype=np.int8) for k in MEASURES}
    cid, te = np.asarray(sig['cid']), np.asarray(sig['te'], dtype=np.int64)
    cov = dict(coins=0, coins_with_data=0, metrics_days_found=0, metrics_days_wanted=0)
    t0 = time.time()
    for j in np.unique(cid):
        ix = np.nonzero(cid == j)[0]
        syms = mapping.get(coins[int(j)]) or []
        cov['coins'] += 1
        got = False
        for ci, sym in enumerate(syms[:1] if plain_only else syms):
            m, nf, nw = load_metrics(cache, sym, int(te[ix].min()), int(te[ix].max()) + 1)
            p = load_premium(cache, sym, int(te[ix].min()), int(te[ix].max()) + 1)
            cov['metrics_days_found'] += nf
            cov['metrics_days_wanted'] += nw
            f = contract_features(m, p, te[ix])
            for k in MEASURES:
                miss = ~np.isfinite(feat[k][ix])
                take = miss & np.isfinite(f[k])
                feat[k][ix[take]] = f[k][take]
                src[k][ix[take]] = ci
            got = got or len(m['t']) > 0 or len(p['t']) > 0
        cov['coins_with_data'] += int(got)
        if cov['coins'] % 20 == 0:
            log(f"  derivs {cov['coins']} coins, {int(time.time() - t0)} s")
    tot = sum(int((src[k] >= 0).sum()) for k in MEASURES)
    cov['alt_share'] = round(sum(int((src[k] > 0).sum()) for k in MEASURES) / tot, 4) if tot else 0.0
    feat_src = src
    cov['src'] = feat_src
    return feat, cov


# ------------------------------------------------------------------------------------------------ cuts and rules
def tercile_cuts(values, min_rows=MIN_CUT_ROWS):
    """(lo, hi) = the 1/3 and 2/3 quantiles of the finite values, or None when fewer than min_rows are finite (the fold is then unfiltered)."""
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if len(v) < min_rows:
        return None
    lo, hi = np.quantile(v, [1 / 3, 2 / 3])
    return float(lo), float(hi)


def crowded(rule, x, side, cuts):
    """True where the trade stands on the crowded side of the measure: P1 oi24 above the top cut (either side); P2 / P3 a long above the top cut, a short below the bottom cut. NaN = False."""
    x, side = np.asarray(x, dtype=np.float64), np.asarray(side)
    lo, hi = cuts
    with np.errstate(invalid='ignore'):
        if rule == 'P1':
            return x > hi
        return np.where(side > 0, x > hi, x < lo)


def remove_mask(rule, feat, side, fold, mirror=False):
    """The signals a rule REMOVES. fold = the fold index of each signal (rising in time). The cuts of fold q are fitted on the signals of the folds BEFORE q only (all sides pooled, no outcome);
    fewer than MIN_CUT_ROWS finite values = that fold is unfiltered. mirror=True (REPORT ONLY) removes every signal with a value that is NOT on the crowded side. A signal without a value is never removed."""
    x = np.asarray(feat[RULE_MEASURE[rule]], dtype=np.float64)
    fold, side = np.asarray(fold), np.asarray(side)
    out = np.zeros(len(x), bool)
    for q in np.unique(fold):
        cuts = tercile_cuts(x[fold < q])
        if cuts is None:
            continue
        m = fold == q
        c = crowded(rule, x[m], side[m], cuts)
        out[m] = (np.isfinite(x[m]) & ~c) if mirror else c
    return out


def coverage_by_month(feat, te_ms):
    """{YYYY-MM: share of the signals of that month with a finite value} per measure (printed; the segment starts at the first month with >= 80 % on all three)."""
    mon = np.array([time.strftime('%Y-%m', time.gmtime(t / 1000)) for t in np.asarray(te_ms) // HOUR_MS * HOUR_MS], dtype=object)
    out = {}
    for ym in sorted(set(mon)):
        m = mon == ym
        out[ym] = {k: round(float(np.isfinite(feat[k][m]).mean()), 3) for k in MEASURES}
    return out


def first_covered_month(cov, share=0.80):
    for ym, d in cov.items():
        if all(v >= share for v in d.values()):
            return ym
    return None


def fmt_coverage(cov, c):
    L = [f"DERIVS COVERAGE: {c['coins_with_data']} of {c['coins']} coins have any derivatives file; metrics days {c['metrics_days_found']} of {c['metrics_days_wanted']} wanted; {100 * c.get('alt_share', 0):.1f} % of the values come from a later (1000x) contract"]
    L.append('  month   ' + '  '.join(f'{k:>6}' for k in MEASURES))
    for ym, d in cov.items():
        L.append(f'  {ym}  ' + '  '.join(f'{d[k]:6.2f}' for k in MEASURES))
    L.append(f'  first month with >= 80 % on all three: {first_covered_month(cov)}')
    return L


def cache_dir_of(workdir):
    return os.path.join(os.path.dirname(os.path.abspath(workdir)), 'futarchive')
