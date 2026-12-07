"""Point-in-time (PIT) spot universe for the monthly job's REPORT-ONLY runs (Gate 0, research/PREREG_GATE0_PIT.md). Default OFF (MONTHLY_PIT_UNIVERSE).

Why: coin_list = today's TRAIN_SYMBOLS, so the walk-forward only contains coins that are still listed and liquid (survivorship) and picked with hindsight. The PIT rule uses ONLY
information known at each date: at every calendar-quarter start (00:00 UTC, independent of the end date) the population = the top N spot USDT pairs by the trailing-90-day MEDIAN daily
quote volume of CLOSED bars before that instant, listed >= 90 days earlier, <= 5 % missing hours in those 90 days, still trading. A coin that dies inside a quarter stays in until its
last real bar. Rows of non-members are excluded from the dataset and from the cross-sectional (xs_*) ranks; dead coins get FLAT padding bars after their last bar so that a position
open at the end is closed at the last close by the existing 48 h time exit (the simulator then cannot silently drop it).

Everything here is PUBLIC, UNSIGNED archive data (data.binance.vision, checksummed). No REST, no orders, no account endpoint. Nothing is imported by the bot.
"""
import json
import os
import re
import time
import xml.etree.ElementTree as ET

import numpy as np

import futures_data as FD
import spot_data as SD

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
N_POP, LISTING_DAYS, RANK_DAYS, MAX_MISSING_RANK = 64, 90, 90, 0.05
LOAD_BACK_DAYS = 185                                   # one quarter (<= 92 d) + the 90 d ranking window: the first population is ranked at the quarter start <= grid0
PAD_BARS = 52                                          # >= exit_research.MAXB (48) + 1: a position still open at the last real bar reaches its 48 h time exit inside the padding
STABLES = frozenset({'USDC', 'FDUSD', 'TUSD', 'USDP', 'BUSD', 'DAI', 'USDE', 'USD1', 'BFUSD', 'RLUSD', 'PYUSD', 'EUR', 'EURI', 'AEUR', 'GBP', 'TRY', 'BRL', 'AUD'})
WRAPPED = frozenset({'WBTC', 'WBETH', 'WBNB', 'BETH', 'PAXG', 'XAUT'})
LEV_SUFFIXES = ('UP', 'DOWN', 'BULL', 'BEAR')
_SPOT_RE = re.compile(r'^[A-Z0-9]+USDT$')
SPOT_KLINES_PREFIX = 'data/spot/monthly/klines/'


def base_of(symbol):
    return symbol[:-4] if symbol.endswith('USDT') else symbol


def excluded_bases(bases):
    """{base: reason} for the bases to leave out of the candidate set: stablecoins / fiat pegs, wrapped / staked / commodity pegs, and leveraged tokens (a base that is another
    LISTED base + UP / DOWN / BULL / BEAR). The caller prints the result, so a false match is visible."""
    bs, out = set(bases), {}
    for b in sorted(bs):
        if b in STABLES:
            out[b] = 'stablecoin / fiat peg'
        elif b in WRAPPED:
            out[b] = 'wrapped / staked / commodity peg'
        else:
            for suf in LEV_SUFFIXES:
                if b.endswith(suf) and len(b) > len(suf) and b[:-len(suf)] in bs:
                    out[b] = 'leveraged token'
                    break
    return out


# ------------------------------------------------------------------------------------------------ research-universe exclusion (RESULTS_S1RM1_PIT ADDENDUM 2026-12-07; MONTHLY_PIT_EXCLUDE, default off)
E1_BASES = frozenset({'USDC', 'FDUSD', 'TUSD', 'BUSD', 'USDP', 'DAI', 'PYUSD', 'USD1', 'RLUSD', 'USDE', 'XUSD', 'EUR', 'AEUR', 'EURI', 'GBP', 'AUD', 'TRY', 'BRL', 'BFUSD'})
E2_BASES = frozenset({'SNDKB', 'MSTRB', 'CRCLB', 'SPCXB', 'MUB'})
E2_RULE_FROM_MS = 1796601600000                       # 2026-12-07 00:00 UTC: the E2 DATA rule applies to pairs listed from then on (the fixed list covers the earlier ones)
E2_DAYS, E2_ZERO_SHARE = 30, 0.40
E3_DAYS, E3_MED_ABS_RET = 30, 0.0002                  # the peg detector: median |hourly return| over the trailing 30 days < 0.02 %


def e1e2_fixed(bases):
    """{base: reason} for the FIXED part of the exclusion: E1 (pegged / fiat-like base: the list, or a base ending in USD / EUR) and the E2 list (tokenised equities)."""
    out = {}
    for b in sorted(set(bases)):
        if b in E1_BASES or b.endswith('USD') or b.endswith('EUR'):
            out[b] = 'E1 pegged / fiat-like base'
        elif b in E2_BASES:
            out[b] = 'E2 tokenised equity (fixed list)'
    return out


def e2_data_rule(a):
    """True if the pair is non-crypto by the E2 DATA rule: over its first 30 listed days >= 40 % of the weekend hours have a zero hourly close-to-close return. Only for pairs whose
    first bar is >= E2_RULE_FROM_MS (listed after the fixed list was made); reads only those first 30 days."""
    if len(a) < 2 or a[0, 0] < E2_RULE_FROM_MS:
        return False
    m = a[:, 0] < a[0, 0] + E2_DAYS * DAY_MS
    t, c = a[m, 0], a[m, 4]
    if len(c) < 2:
        return False
    wd = ((t[1:] // DAY_MS) + 4) % 7                   # 1970-01-01 was a Thursday: 0 = Monday ... 5 = Saturday, 6 = Sunday
    wk = wd >= 5
    if not wk.any():
        return False
    zero = c[1:] == c[:-1]
    return bool(zero[wk].mean() >= E2_ZERO_SHARE)


def e3_peg(a, t_ms):
    """True if the pair looks pegged at instant t_ms: the median |hourly close-to-close return| over the bars that closed in [t - 30 d, t) is < 0.02 %. Past bars only."""
    m = (a[:, 0] >= t_ms - E3_DAYS * DAY_MS) & (a[:, 0] < t_ms)
    c = a[m, 4]
    if len(c) < 48:
        return False
    with np.errstate(divide='ignore', invalid='ignore'):
        r = np.abs(c[1:] / c[:-1] - 1.0)
    r = r[np.isfinite(r)]
    return bool(len(r) and float(np.median(r)) < E3_MED_ABS_RET)


def research_exclusion(series, qstarts):
    """The exclusion addendum applied to the ranking inputs: (fixed {symbol: reason}, per quarter {q: {symbol: reason}} of the data rules). E2's data rule and E3 are checked at each
    quarterly re-rank with past bars only."""
    fixed = {s: why for s in series for b, why in e1e2_fixed([base_of(s)]).items()}
    per_q = {}
    for q in qstarts:
        d = {}
        for s, a in series.items():
            if s in fixed or s == 'BTCUSDT' or not len(a):
                continue
            past = a[a[:, 0] < q]
            if e2_data_rule(past) and past[0, 0] + E2_DAYS * DAY_MS <= q:
                d[s] = 'E2 data rule (weekend hours without a price change)'
            elif e3_peg(a, q):
                d[s] = 'E3 peg detector'
        per_q[q] = d
    return fixed, per_q


# ------------------------------------------------------------------------------------------------ listing (public S3 listing; `get` is injectable for tests)
def _list(prefix, get=None, delimiter='/'):
    get = get or FD._http_get
    keys, pres, marker = [], [], ''
    while True:
        body = get(f'{FD.LISTING_BASE}?prefix={prefix}' + (f'&delimiter={delimiter}' if delimiter else '') + (f'&marker={marker}' if marker else ''))
        if body is None:
            break
        root = ET.fromstring(body)
        ns = {'s': root.tag.split('}')[0].strip('{')} if root.tag.startswith('{') else {}
        q = (lambda t: f's:{t}') if ns else (lambda t: t)
        keys += [c.find(q('Key'), ns).text for c in root.findall(q('Contents'), ns)]
        pres += [c.find(q('Prefix'), ns).text for c in root.findall(q('CommonPrefixes'), ns)]
        trunc, nxt = root.find(q('IsTruncated'), ns), root.find(q('NextMarker'), ns)
        if trunc is not None and trunc.text == 'true':
            marker = nxt.text if nxt is not None and nxt.text else (keys[-1] if keys else pres[-1])
        else:
            break
    return keys, pres


def list_spot_usdt(get=None):
    """All spot USDT pairs that have a monthly 1 h archive (includes delisted ones), sorted."""
    _, pres = _list(SPOT_KLINES_PREFIX, get)
    return sorted({p[len(SPOT_KLINES_PREFIX):].strip('/') for p in pres if _SPOT_RE.match(p[len(SPOT_KLINES_PREFIX):].strip('/'))})


def symbol_months(symbol, get=None):
    """Sorted ['YYYY-MM', ...] of the symbol's monthly 1 h files."""
    keys, _ = _list(f'{SPOT_KLINES_PREFIX}{symbol}/1h/', get, delimiter='')
    return sorted(m.group(1) for k in keys for m in [re.search(r'-1h-(\d{4}-\d{2})\.zip$', k)] if m)


def tail_possible(last_ym, end_ms):
    """True if days after the last MONTHLY file can still exist as DAILY files: the last monthly file is at most two calendar months before the month of end_ms (early in a month the
    previous month's monthly file is usually not published yet, e.g. end 2026-12-02 with the last monthly file 2026-10). A pair that really ended then costs one missing daily request."""
    cur = time.gmtime(end_ms / 1000)
    return (cur.tm_year * 12 + cur.tm_mon) - (int(last_ym[:4]) * 12 + int(last_ym[5:])) <= 2


# ------------------------------------------------------------------------------------------------ archive-only loader (same cache layout as spot_data: {cache}/{symbol}/{ym}.npy)
def load_bars_archive(symbol, cache_dir, start_ms, end_ms, months, alive_tail=True):
    """Closed 1 h bars of `symbol` in [start_ms, end_ms) from the MONTHLY archive files listed in `months` (cached forever); for the months the monthly archive has not published
    yet, DAILY files until the first missing one. NO REST and NO DataGap: a delisted pair simply ends. Sorted, de-duplicated float64 [n, 7]; empty if nothing."""
    d = os.path.join(cache_dir, symbol)
    os.makedirs(d, exist_ok=True)
    parts = []
    want = set(FD.month_range(start_ms, end_ms - 1))
    for ym in months:
        if ym not in want:
            continue
        f = os.path.join(d, f'{ym}.npy')
        a = SD.load_cached(f)
        if a is None:
            a = FD.fetch_archive_file(SD.spot_url(symbol, ym))
            if a is None:
                continue
            SD.save_atomic(f, a)
        parts.append(a)
    if alive_tail and months and tail_possible(months[-1], end_ms):          # only a pair whose last monthly file is recent can have unpublished days
        y, m = int(months[-1][:4]), int(months[-1][5:])
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        t = max(FD._month_start_ms(f'{y:04d}-{m:02d}'), start_ms)
        while t + DAY_MS <= end_ms:
            day = time.strftime('%Y-%m-%d', time.gmtime(t / 1000))
            f = os.path.join(d, f'{day}.npy')
            a = SD.load_cached(f)
            if a is None:
                a = FD.fetch_archive_file(SD.spot_url(symbol, day, 'daily'))
                if a is None:
                    break
                SD.save_atomic(f, a)
            parts.append(a)
            t += DAY_MS
    if not parts:
        return np.empty((0, 7))
    a = np.concatenate(parts)
    a = a[(a[:, 0] >= start_ms) & (a[:, 0] + HOUR_MS <= end_ms)]
    a = a[np.argsort(a[:, 0], kind='stable')]
    return a[np.r_[True, np.diff(a[:, 0]) > 0]] if len(a) else np.empty((0, 7))


# ------------------------------------------------------------------------------------------------ ranking (pure functions)
def quarter_starts(lo_ms, hi_ms):
    """UTC calendar-quarter starts (Jan / Apr / Jul / Oct 1, 00:00) from the last one <= lo_ms up to hi_ms, in ms."""
    out = []
    g = time.gmtime(lo_ms / 1000)
    y, m = g.tm_year, ((g.tm_mon - 1) // 3) * 3 + 1
    while True:
        t = FD._month_start_ms(f'{y:04d}-{m:02d}')
        if t >= hi_ms:
            return out
        out.append(t)
        m += 3
        if m > 12:
            y, m = y + 1, 1


def rank_stats(a, t_ms, rank_days=RANK_DAYS, listing_days=LISTING_DAYS, max_missing=MAX_MISSING_RANK):
    """Eligibility + score of ONE pair at instant t_ms from its bars `a` ([n,7], times ms). Uses ONLY bars with open time < t_ms - 0 (closed before t_ms): the window is the
    rank_days whole hours [t - rank_days*24h, t). Returns None if not eligible, else the median of the rank_days DAILY (24-bar) quote-volume sums.
    Eligible: first bar <= t - listing_days, last bar >= t - 2 h (still trading), missing hours <= max_missing of the window."""
    if len(a) == 0:
        return None
    t0 = t_ms - rank_days * DAY_MS
    m = (a[:, 0] >= t0) & (a[:, 0] < t_ms)
    if a[0, 0] > t_ms - listing_days * DAY_MS or not m.any() or a[m, 0][-1] < t_ms - 2 * HOUR_MS:       # only bars that closed before t_ms decide "still trading"
        return None
    n_h = rank_days * 24
    if m.sum() < (1.0 - max_missing) * n_h:
        return None
    v = np.zeros(n_h)
    idx = ((a[m, 0] - t0) // HOUR_MS).astype(np.int64)
    v[idx] = a[m, 6]
    return float(np.median(v.reshape(rank_days, 24).sum(axis=1)))


def population_at(stats, n=N_POP):
    """stats = {symbol: score or None} -> the top-n symbols (ties by name), highest score first."""
    ranked = sorted(((-s, sym) for sym, s in stats.items() if s is not None))
    return [sym for _, sym in ranked[:n]]


def membership_schedule(series, qstarts, n=N_POP, btc='BTCUSDT'):
    """series = {symbol: bars [n,7]} (ranking history, loaded from grid0 - LOAD_BACK_DAYS). Returns {quarter_start_ms: [symbols]}. BTC must be in every population (it is the
    reference of the features): if the rule does not select it the run stops (a loud failure, never a silent substitution)."""
    sched = {}
    for q in qstarts:
        pop = population_at({s: rank_stats(a, q) for s, a in series.items()}, n)
        if btc not in pop:
            raise ValueError(f'{btc} not in the PIT population at {q}: the ranking inputs are wrong')
        sched[q] = pop
    return sched


def member_masks(sched, last_bar_ms, grid0_ms, n_hours):
    """{symbol: bool[n_hours]} - True where the hour (grid0 + h*1h) lies in a quarter whose population contains the symbol AND the hour is <= the symbol's last REAL bar."""
    qs = sorted(sched)
    out = {}
    for qi, q in enumerate(qs):
        lo = max(0, int((q - grid0_ms) // HOUR_MS))
        hi = n_hours if qi + 1 == len(qs) else min(n_hours, max(0, int((qs[qi + 1] - grid0_ms) // HOUR_MS)))
        for s in sched[q]:
            mk = out.setdefault(s, np.zeros(n_hours, bool))
            mk[lo:hi] = True
    for s, mk in out.items():
        last_h = int((last_bar_ms[s] - grid0_ms) // HOUR_MS)
        if last_h < n_hours:
            mk[last_h:] = False                                  # the last real bar is not an executable entry either (its label is the flat padding)
    return out


def pad_dead(a, end_ms, pad_bars=PAD_BARS, tol_h=48):
    """If the last real bar ended well before end_ms (a delisted / halted pair), append `pad_bars` FLAT bars (o = h = l = c = last close, volume 0) after it. A position still open at
    the last real bar then reaches its 48 h time exit at the last close (a forced close at the last price) instead of vanishing. Returns (array, last_real_open_ms, padded)."""
    last = int(a[-1, 0])
    if last >= end_ms - tol_h * HOUR_MS:                   # within tol_h of the reference end: alive (a late archive file must not make a live pair "dead")
        return a, last, False
    k = np.arange(1, pad_bars + 1)
    pad = np.zeros((pad_bars, a.shape[1]))
    pad[:, 0] = last + k * HOUR_MS
    pad[:, 1:5] = a[-1, 4]
    return np.vstack([a, pad]), last, True


# ------------------------------------------------------------------------------------------------ fetch for the job
def fetch_pit(cfg, log, guard_fn=None, get=None, n=N_POP, order=None):
    """(raw, grid0, skipped, pit). raw = {symbol: bars} for every pair that is EVER a member (BTCUSDT first, then by name), dead pairs padded; pit = dict(member = {symbol: bool[n_hours]},
    schedule, last_bar_ms, padded, excluded, candidates, ...) for the report. Archive only."""
    grid0 = int(cfg['end_ms'] - (cfg['years'] * 365 + cfg['warmup_days']) * DAY_MS) // HOUR_MS * HOUR_MS
    n_hours = int((cfg['end_ms'] - grid0) // HOUR_MS)
    load_from = grid0 - LOAD_BACK_DAYS * DAY_MS
    cache = os.path.join(cfg['workdir'], 'raw')
    os.makedirs(cache, exist_ok=True)
    syms = list_spot_usdt(get)
    exc = excluded_bases([base_of(s) for s in syms])
    cands = [s for s in syms if base_of(s) not in exc]
    SD.sweep_partials(cache)
    log(f'  PIT: {len(syms)} spot USDT pairs listed, {len(exc)} excluded ({", ".join(sorted(exc)[:12])}{"..." if len(exc) > 12 else ""}), {len(cands)} candidates')
    qstarts = quarter_starts(grid0, cfg['end_ms'])
    rank_end = max(qstarts) if qstarts else cfg['end_ms']
    months = {}
    series = {}
    for i, s in enumerate(cands):
        if guard_fn:
            guard_fn(f'pit rank {s}')
        ms = symbol_months(s, get)
        if not ms or ms[-1] < time.strftime('%Y-%m', time.gmtime(grid0 / 1000)):
            continue                                                     # ended before the window: never a member
        months[s] = ms
        ym = [int(m[:4]) * 12 + int(m[5:]) for m in ms]
        if ym != list(range(ym[0], ym[0] + len(ym))):
            log(f'  PIT note: {s} has a hole in its listed monthly files (first {ms[0]}, last {ms[-1]}, {len(ms)} files)')
        a = load_bars_archive(s, cache, load_from, rank_end, ms)              # stage 1 (ranking): bars before the LAST quarter start are all the schedule can use
        if len(a):
            series[s] = a[:, [0, 1, 2, 3, 4, 5, 6]].astype(np.float64)
        if i % 50 == 0:
            log(f'  PIT ranking inputs {i}/{len(cands)} ({s})')
    sched = membership_schedule(series, qstarts, n)
    excl = None
    if cfg.get('pit_exclude'):                                              # the research-universe exclusion (addendum 2026-12-07): the schedule is re-ranked WITHOUT the excluded pairs
        fixed, per_q = research_exclusion(series, qstarts)
        sched0 = sched
        sched = {}
        for q in qstarts:
            out = set(fixed) | set(per_q[q])
            sched[q] = population_at({s: (None if s in out else rank_stats(a, q)) for s, a in series.items()}, n)
            if 'BTCUSDT' not in sched[q]:
                raise ValueError(f'BTCUSDT not in the PIT population at {q} after the exclusion')
        excl = dict(fixed=fixed, per_q=per_q, left={q: sorted(set(sched0[q]) - set(sched[q])) for q in qstarts}, entered={q: sorted(set(sched[q]) - set(sched0[q])) for q in qstarts})
        log(f"  PIT exclusion (addendum 2026-12-07): fixed {len(fixed)} ({', '.join(f'{k} [{v[:2]}]' for k, v in sorted(fixed.items()))}); data-rule hits per quarter "
            f"{sum(len(v) for v in per_q.values())}; population changes: {sum(len(v) for v in excl['left'].values())} member-quarters left, {sum(len(v) for v in excl['entered'].values())} entered")
    ever = {s for pop in sched.values() for s in pop} - {'BTCUSDT'}
    rank = {s: i for i, s in enumerate(order or [])}                       # the SV coin order (TRAIN_SYMBOLS) where the coin is in it, the rest by name: the final-fit stride and cid tie-breaks see a comparable order
    order = ['BTCUSDT'] + sorted(ever, key=lambda s: (rank.get(s, 10 ** 6), s))
    for s in order:                                                          # stage 2: the members' bars up to the end of the window (cached monthly files + the daily tail)
        if guard_fn:
            guard_fn(f'pit load {s}')
        a = load_bars_archive(s, cache, load_from, cfg['end_ms'], months[s])
        series[s] = a[:, [0, 1, 2, 3, 4, 5, 6]].astype(np.float64) if len(a) else np.empty((0, 7))
    for s in set(series) - set(order):
        del series[s]                                                          # the non-members' ranking inputs are no longer needed
    raw, last_real, padded, skipped = {}, {}, [], {}
    btc_last = int(series['BTCUSDT'][-1, 0]) if 'BTCUSDT' in series and len(series['BTCUSDT']) else 0
    if btc_last < cfg['end_ms'] - 2 * HOUR_MS:
        raise ValueError(f'the archive for BTCUSDT ends at {btc_last}, more than 2 h before the end of the window: a lagging archive would make every live pair look dead')
    ref_end = btc_last + HOUR_MS
    for s in order:
        a = series[s]
        a = a[a[:, 0] >= grid0]
        if len(a) < 2000:
            skipped[s] = f'only {len(a)} bars'
            continue
        gap = SD.missing_share(a)
        if gap > 0.005:
            skipped[s] = f'{gap * 100:.2f} % of the hourly bars are missing'
            continue
        a, last, pad = pad_dead(a, ref_end)
        raw[s], last_real[s] = a, last
        if pad:
            padded.append(s)
    if 'BTCUSDT' not in raw:
        raise ValueError('BTCUSDT missing from the PIT data')
    for s in skipped:
        log(f'  PIT skip {s}: {skipped[s]}')
    near_end = [s for s in padded if last_real[s] >= cfg['end_ms'] - 7 * DAY_MS]
    if near_end:
        log(f'  PIT note: {len(near_end)} padded pairs ended within 7 days of the end of the window: {", ".join(near_end)}')
    member = member_masks({q: [s for s in p if s in raw] for q, p in sched.items()}, last_real, grid0, n_hours)
    pit = dict(member=member, schedule=sched, ranked={q: list(p) for q, p in sched.items()}, last_bar_ms=last_real, padded=padded, excluded=exc, candidates=len(cands), skipped=skipped, grid0=grid0, n_hours=n_hours, research_exclusion=excl)
    return raw, grid0, skipped, pit


def report_text(pit, list64):
    """Descriptive block for the report: population per quarter (size, turnover versus the previous one, overlap with today's 64-list), padded (dead) pairs, skips."""
    qs = sorted(pit['schedule'])
    L = [f"PIT UNIVERSE (point-in-time, rule of PREREG_GATE0_PIT): {pit['candidates']} candidate pairs, {len(pit['excluded'])} excluded bases, {len(pit['member'])} pairs ever a member, "
         f"{len(pit['padded'])} ended before the end of the window (padded flat), {len(pit['skipped'])} skipped by the data rules"]
    prev = None
    for q in qs:
        pop = [s for s in pit['schedule'][q] if s in pit['member']]
        dropped = [f'{s} ({pit["skipped"][s]})' for s in pit['ranked'][q] if s in pit['skipped']]
        ov = len(set(pop) & set(list64))
        turn = '' if prev is None else f', {len(set(pop) - set(prev))} new / {len(set(prev) - set(pop))} out'
        L.append(f"  {time.strftime('%Y-%m-%d', time.gmtime(q / 1000))}: ranked {len(pit['ranked'][q])}, kept {len(pop)} members, {ov} in today's 64-list{turn}" + (f"; DROPPED by the SV data rules: {', '.join(dropped)}" if dropped else ''))
        prev = pop
    L.append('  ended pairs: ' + ', '.join(f"{s}@{time.strftime('%Y-%m-%d', time.gmtime(pit['last_bar_ms'][s] / 1000))}" for s in sorted(pit['padded'])[:40]))
    return chr(10).join(L)


# ------------------------------------------------------------------------------------------------ Gate 0: forced-close sensitivities and the cut-off row (REPORT ONLY)
SENS = (('base', 0.0), ('S-5', 0.05), ('S-30', 0.30))       # the extra adverse move charged to a forced close (PREREG_GATE0_PIT section 3); never part of the verdict
Z95 = 1.96


def arm_stats(R, day, half, halves=None):
    """Mean R, day-block SE (trades grouped by their UTC entry day, cluster-robust: SE = sqrt(sum_d (S_d - n_d * mean)^2) / n), 95 % lower bound (mean - 1.96 SE), and the mean R by half-year with the number
    of positive half-years out of `halves` (default: the half-years that have trades)."""
    R = np.asarray(R, dtype=np.float64)
    n = len(R)
    if not n:
        return dict(n=0, mean_R=None, se_day=None, lb95=None, by_half={}, halves_pos=0, halves_n=len(halves or []))
    m = float(R.mean())
    day = np.asarray(day)
    u, inv = np.unique(day, return_inverse=True)
    S = np.bincount(inv, weights=R)
    cnt = np.bincount(inv).astype(np.float64)
    se = float(np.sqrt(((S - cnt * m) ** 2).sum()) / n)
    half = np.asarray(half)
    keys = list(halves) if halves else sorted(set(half.tolist()))
    byh = {k: (round(float(R[half == k].mean()), 4) if (half == k).any() else None) for k in keys}
    return dict(n=int(n), mean_R=round(m, 4), se_day=round(se, 4), lb95=round(m - Z95 * se, 4), by_half=byh, halves_pos=int(sum(1 for v in byh.values() if v is not None and v > 0)), halves_n=len(keys))


def gate0_block(R, forced, expo, h, grid0_ms, halves=None, entry_pad=None):
    """The Gate-0 numbers of one arm for the TAKEN trades of the CURRENT plan: base, S-5 and S-30 (the forced close charged an extra 5 % / 30 % adverse move: R - x * expo, expo = fraction closed at the
    time exit * exit price / (2 ATR) = the R value of a 100 % move), the forced-close trades (count, mean R, share of all losses in R; the share's denominator is the loss total of THAT sensitivity), and the arm stats of each. Trades are keyed by entry day / half-year."""
    R = np.asarray(R, dtype=np.float64)
    forced = np.asarray(forced, dtype=bool)
    expo = np.asarray(expo, dtype=np.float64)
    ts = (int(grid0_ms) + np.asarray(h, dtype=np.int64) * HOUR_MS) // 1000
    gm = [time.gmtime(int(t)) for t in ts]
    day = np.array([int(t) // 86400 for t in ts])
    half = np.array([f"{g.tm_year}H{1 if g.tm_mon <= 6 else 2}" for g in gm])
    out = {}
    for name, x in SENS:
        Rx = R - x * np.where(forced, expo, 0.0)
        a = arm_stats(Rx, day, half, halves)
        loss = float(-Rx[Rx < 0].sum())
        fl = float(-Rx[forced & (Rx < 0)].sum())
        a['forced'] = dict(entry_in_padding=int(np.sum(entry_pad)) if entry_pad is not None else 0, n=int(forced.sum()), mean_R=round(float(Rx[forced].mean()), 4) if forced.any() else None, share_of_losses_pct=round(100 * fl / loss, 2) if loss > 0 else 0.0)
        out[name] = a
    return out


def cutoff_row(pit, sv):
    """PREREG_GATE0_PIT section 5 on the arm stats of one sensitivity (pit, sv = arm_stats dicts): HOLDS / SHRINKS A LOT / PARTLY, and whether the difference is below the refit spread is judged by the caller."""
    d = pit['mean_R'] - sv['mean_R']
    if pit['mean_R'] < sv['mean_R'] - 0.05 or pit['lb95'] <= 0 or pit['halves_pos'] < 3:
        row = 'EDGE SHRINKS A LOT'
    elif pit['mean_R'] >= sv['mean_R'] - 0.03 and pit['lb95'] > 0 and pit['halves_pos'] >= 4:
        row = 'EDGE HOLDS'
    else:
        row = 'PARTLY SURVIVORSHIP'
    return dict(row=row, diff=round(d, 4))


def format_gate0(g0, arm):
    """Report block (one arm); also one machine-readable line GATE0_JSON for the compare step."""
    L = [f'GATE 0 NUMBERS - arm {arm} (CURRENT plan, taken trades, c2 off; descriptive; S-5 / S-30 charge the dead-pair forced close an extra 5 % / 30 % adverse move and are NEVER part of the verdict):']
    for name, a in g0.items():
        f = a['forced']
        L.append(f"  {name:<5} n={a['n']} meanR={a['mean_R']} dayblockSE={a['se_day']} lb95={a['lb95']} halves+ {a['halves_pos']}/{a['halves_n']} by half {a['by_half']} | forced closes: n={f['n']} meanR={f['mean_R']} share of losses {f['share_of_losses_pct']} % (of that sensitivity's loss total) | entries already in padding: {f['entry_in_padding']}")
    L.append('GATE0_JSON ' + json.dumps({'arm': arm, 'g0': g0}, sort_keys=True))
    return chr(10).join(L)


def compare_logs(sv_text, pit_text):
    """Reads the GATE0_JSON lines of the two arms' logs and prints the cut-off row for base, S-5 and S-30."""
    def load(t):
        for line in t.splitlines():
            if line.startswith('GATE0_JSON '):
                return json.loads(line[len('GATE0_JSON '):])
        raise ValueError('no GATE0_JSON line')
    sv, pit = load(sv_text)['g0'], load(pit_text)['g0']
    if sv['base']['halves_n'] != pit['base']['halves_n']:
        raise ValueError(f"the arms count different half-years ({sv['base']['halves_n']} vs {pit['base']['halves_n']}): not like for like")
    L = ['GATE 0 CUT-OFF (PIT versus SV, PREREG_GATE0_PIT section 5; every PIT cell, S-5 and S-30 included, is compared against the SV BASE cell):']
    for name in pit:
        c = cutoff_row(pit[name], sv['base'])
        L.append(f"  {name:<5} PIT meanR {pit[name]['mean_R']:+.3f} (lb95 {pit[name]['lb95']:+.3f}, halves+ {pit[name]['halves_pos']}/{pit[name]['halves_n']}) vs SV {sv['base']['mean_R']:+.3f}: diff {c['diff']:+.3f} -> {c['row']}")
    return chr(10).join(L)


if __name__ == '__main__':
    import sys
    print(compare_logs(open(sys.argv[1], encoding='utf-8').read(), open(sys.argv[2], encoding='utf-8').read()))
