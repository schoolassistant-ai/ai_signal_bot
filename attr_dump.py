"""P2 attribute dump (RESEARCH ONLY: pure numpy / pandas functions, no network, no keys, never imports bot.py / execution / trades; report-only, nothing here feeds a decision by itself).

For every walk-forward signal of the tier (vol24 >= 5M$ spot / >= 10M$ futures): the attributes the live journal will carry (P1: ATR %, the market state - BTC trend, breadth, market return -, hour, weekday, signal margin,
how many same-direction positions are open at entry, rank of the signal inside its hour, burst hour, liquidity bucket, coin, optionally spot-listed vs futures-only), its R under the exit plan CURRENT (the live plan: 0.5 at
TP2 + 0.5 at TP3, SL 2 ATR, 48 h, label cost) and the TAKEN flag of the cap-5 / one-per-coin portfolio. Then every cut with DAY-BLOCK standard errors (the signals of one UTC day are one cluster: a market-wide regime day is
ONE observation, not 30), per half-year, selection diagnostics (taken vs not taken, within-hour rank IC) and a per-feature PSI of the newest 30 days against the training window.

The cuts are EXPLORATORY: ~100 cells, no multiple-comparison correction; a '*' only marks |t| >= 2 on day blocks. Hypotheses that come out of it need their own frozen file (research/PREREG_DRAFT_P_SERIES.md).
Drivers: monthly_job (report-only run, spot xs1 line) and train_futures.stage_M / JOB_MODE=attr (futures fut1 line + spot-membership split).
"""
import os
import re

import numpy as np
import pandas as pd

import exit_research as XR
import features as F
import sl_research as SR

HOUR_MS = 3_600_000
DAY_H = 24
BURST_SHARE, BURST_MIN_ELIGIBLE = 0.25, 10            # the B3 definition of a burst hour
LIQ_EDGES = (5e6, 10e6, 20e6, 50e6)
LIQ_LABELS = ('<5M', '5-10M', '10-20M', '20-50M', '>=50M')
MARKET_FEATURES = ('atrp', 'btc_d_ema200', 'btc_ret24', 'btc_ret168', 'xs_breadth_ema200', 'xs_mkt_ret24', 'adx')
PSI_NEW_H, PSI_GAP_H, PSI_REF_MAX = 30 * 24, 48, 400_000
PSI_WARN, PSI_ALERT = 0.10, 0.25


# ------------------------------------------------------------------------------------------------ statistics
def cluster_mean_se(x, g):
    """(mean, day-block standard error, number of clusters). The standard error of a mean of values that come in clusters: sqrt(sum over clusters of (sum of the residuals)^2) / n. NaN values are dropped; fewer than
    2 clusters -> SE NaN (one block carries no information about the spread)."""
    x = np.asarray(x, dtype=np.float64)
    g = np.asarray(g)
    m = np.isfinite(x)
    x, g = x[m], g[m]
    n = len(x)
    if n == 0:
        return float('nan'), float('nan'), 0
    mu = float(x.mean())
    _, inv = np.unique(g, return_inverse=True)
    k = int(inv.max()) + 1
    if k < 2:
        return mu, float('nan'), k
    s = np.bincount(inv, weights=x - mu)
    return mu, float(np.sqrt((s ** 2).sum()) / n), k


def tstat(mu, se):
    return float(mu / se) if se == se and se > 0 else float('nan')


def _rank(a):
    return np.argsort(np.argsort(a, kind='stable'), kind='stable').astype(np.float64)


def spearman(a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    if len(a) < 3 or np.ptp(a) == 0 or np.ptp(b) == 0:
        return float('nan')
    return float(np.corrcoef(_rank(a), _rank(b))[0, 1])


# ------------------------------------------------------------------------------------------------ lookups
def row_lookup(hidx, cid, h, c):
    """Row index in the dataset (hidx, cid per row) of every signal (h, c); -1 where the row does not exist."""
    key = np.asarray(cid, dtype=np.int64) * (1 << 40) + np.asarray(hidx, dtype=np.int64)
    order = np.argsort(key, kind='stable')
    ks = key[order]
    q = np.asarray(c, dtype=np.int64) * (1 << 40) + np.asarray(h, dtype=np.int64)
    pos = np.minimum(np.searchsorted(ks, q), max(len(ks) - 1, 0))
    ok = (ks[pos] == q) if len(ks) else np.zeros(len(q), bool)
    return np.where(ok, order[pos], -1)


def half_year_labels(grid0_ms, h):
    t = (int(grid0_ms) + np.asarray(h, dtype=np.int64) * HOUR_MS).astype('datetime64[ms]')
    y = t.astype('datetime64[Y]').astype(int) + 1970
    mo = t.astype('datetime64[M]').astype(int) % 12 + 1
    return np.array([f'{a}H{1 if b <= 6 else 2}' for a, b in zip(y, mo)])


def day_ids(h):
    return np.asarray(h, dtype=np.int64) // DAY_H


def open_counts(h, side, hold, taken):
    """For every signal: the number of TAKEN positions that are open when it would enter (bar h+1) - in its own direction and in total. A position is open at e while entry <= e <= its last bar (h + hold),
    the same occupancy rule as exit_research.portfolio. The signal itself is not counted."""
    h, side, hold, taken = (np.asarray(a) for a in (h, side, hold, taken))
    e, last = h + 1, h + hold
    n_all = np.zeros(len(h), np.int64)
    n_same = np.zeros(len(h), np.int64)
    for sd in (1, -1):
        m = taken & (side == sd)
        ents, lasts = np.sort(e[m]), np.sort(last[m])
        cnt = np.searchsorted(ents, e, side='right') - np.searchsorted(lasts, e, side='left') - m.astype(np.int64)
        n_all += cnt
        n_same[side == sd] = cnt[side == sd]
    return n_same, n_all


def rank_in_hour(h, score, cid):
    """1 = the best-scored signal of its signal hour (score descending, ties by coin id: the portfolio's own order), and the number of signals in that hour."""
    h, score, cid = np.asarray(h), np.asarray(score, dtype=np.float64), np.asarray(cid)
    o = np.lexsort((cid, -score, h))
    hs = h[o]
    first = np.r_[True, hs[1:] != hs[:-1]]
    start = np.maximum.accumulate(np.where(first, np.arange(len(hs)), 0))
    rank = np.empty(len(h), np.int64)
    rank[o] = np.arange(len(hs)) - start + 1
    _, inv, cnt = np.unique(h, return_inverse=True, return_counts=True)
    return rank, cnt[inv]


def burst_flags(h, side, n_elig):
    """B3's burst hour: the same-side signals of the hour are >= 25 % of the hour's eligible coins (and >= 10 eligible). n_elig = eligible coins of the signal's hour (per signal)."""
    h, side = np.asarray(h), np.asarray(side)
    key = h * 2 + (side > 0)
    _, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    same = cnt[inv]
    n_elig = np.asarray(n_elig, dtype=np.float64)
    return (n_elig >= BURST_MIN_ELIGIBLE) & (same >= BURST_SHARE * n_elig)


def liquidity_labels(vol):
    return np.array(LIQ_LABELS)[np.searchsorted(np.asarray(LIQ_EDGES), np.asarray(vol, dtype=np.float64), side='right')]


def fold_thresholds(info, h):
    """Per signal the fold's (thr_L, thr_S) from the walk-forward `info` list (test = [lo, hi) in hour index)."""
    h = np.asarray(h)
    tl, ts = np.full(len(h), np.nan), np.full(len(h), np.nan)
    for i in info or []:
        lo, hi = i['test']
        m = (h >= lo) & (h < hi)
        tl[m], ts[m] = i['thr_L'], i['thr_S']
    return tl, ts


# ------------------------------------------------------------------------------------------------ simulation under the live plan
def simulate_signals(h, cid, side, coin_loader, grid0_ms, plan='CURRENT'):
    """Every signal under `plan` (default CURRENT) on its coin's raw bars: R (label cost, plus XR.STOP_SLIP_R if a stress is set), hold, valid, ATR % at the signal bar. The bar of a signal is found by exact
    time match (the spot archive and the futures shards are both contiguous hourly series with the open time in column 0); a signal without its bar, without 48 + 1 following bars or without a positive ATR is invalid."""
    h, cid, side = (np.asarray(a, dtype=np.int64) for a in (h, cid, side))
    n = len(h)
    R, hold, atrp = np.full(n, np.nan), np.zeros(n, np.int64), np.full(n, np.nan)
    legs = SR.PLANS[plan]
    for j in np.unique(cid):
        a = coin_loader(int(j))
        if a is None:
            continue
        t = a[:, 0]
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        for k in np.nonzero(cid == j)[0]:
            ts = int(grid0_ms) + int(h[k]) * HOUR_MS
            i = int(np.searchsorted(t, ts))
            if i >= len(t) or int(t[i]) != ts or i + XR.MAXB + 1 >= len(t) or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            r = XR.simulate(o, hi, lo, cl, i, atr[i], int(side[k]), legs)
            R[k], hold[k], atrp[k] = r['R'], r['hold'], atr[i] / cl[i] * 100.0
    return dict(R=R, hold=hold, atrp=atrp, valid=np.isfinite(R))


# ------------------------------------------------------------------------------------------------ the table
def build_table(sig, sim, attrs, grid0_ms, n_elig, coins, member=None, thr=None, cap=5):
    """Columns for every VALID signal. sig: h, cid, side, score, vol. sim: simulate_signals output. attrs: {name: per-signal array} (market features from the dataset rows; missing = NaN).
    n_elig: eligible coins of each signal's hour. member: optional bool array (True = also listed on spot). thr: optional (thr_L, thr_S) per signal for the absolute margin."""
    v = sim['valid']
    ix = np.nonzero(v)[0]
    h, cid, side, score, vol = (np.asarray(sig[k])[ix] for k in ('h', 'cid', 'side', 'score', 'vol'))
    R, hold = sim['R'][ix], sim['hold'][ix]
    taken = XR.portfolio(h, cid, hold, score, side, cap=cap)
    n_same, n_open = open_counts(h, side, hold, taken)
    rank, n_hour = rank_in_hour(h, score, cid)
    t = dict(h=h, cid=cid, coin=np.array([coins[int(c)] for c in cid]), side=side, score=score, vol=vol, R=R, hold=hold, taken=taken, atrp=sim['atrp'][ix],
             day=day_ids(h), half=half_year_labels(grid0_ms, h), hour_utc=((int(grid0_ms) // HOUR_MS + h) % 24).astype(np.int64),
             dow=(((int(grid0_ms) // HOUR_MS + h) // 24 + 3) % 7).astype(np.int64),                 # 1970-01-01 was a Thursday: (day + 3) % 7 -> Monday = 0
             n_same_open=n_same, n_open=n_open, rank_in_hour=rank, n_signals_hour=n_hour, n_elig=np.asarray(n_elig)[ix], liq=liquidity_labels(vol))
    t['burst'] = burst_flags(h, side, t['n_elig'])
    for k, a in (attrs or {}).items():
        t[k] = np.asarray(a, dtype=np.float64)[ix]
    if thr is not None:
        tl, ts = thr
        t['margin_abs'] = score * np.abs(np.where(side > 0, np.asarray(tl)[ix], np.asarray(ts)[ix]))        # score is the RELATIVE margin (p - thr) / |thr|
    if member is not None:
        t['spot_listed'] = np.asarray(member)[ix]
    return t


def _terciles(x, name, fmt='{:.3g}'):
    q = np.nanquantile(x[np.isfinite(x)], [1 / 3, 2 / 3]) if np.isfinite(x).any() else np.array([np.nan, np.nan])
    lab = np.where(~np.isfinite(x), 'n/a', np.where(x <= q[0], f'{name} low (<= {fmt.format(q[0])})', np.where(x <= q[1], f'{name} mid', f'{name} high (> {fmt.format(q[1])})')))
    return lab


def cut_labels(t, top_coins=15):
    """name -> per-signal label array (strings), in report order."""
    n = len(t['h'])
    cuts = {}
    cuts['side'] = np.where(t['side'] > 0, 'LONG', 'SHORT')
    cuts['hour_utc (6 h blocks)'] = np.array([f'{b * 6:02d}-{b * 6 + 5:02d}h' for b in (t['hour_utc'] // 6)])
    cuts['weekday'] = np.array(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])[t['dow']]
    cuts['ATR % (terciles)'] = _terciles(t['atrp'], 'ATR%', '{:.2f}')
    if 'btc_d_ema200' in t:
        cuts['BTC vs EMA200'] = np.where(~np.isfinite(t['btc_d_ema200']), 'n/a', np.where(t['btc_d_ema200'] > 0, 'BTC above EMA200', 'BTC below EMA200'))
    if 'btc_ret168' in t:
        cuts['BTC 7-day return'] = np.where(~np.isfinite(t['btc_ret168']), 'n/a', np.where(t['btc_ret168'] > 0, 'BTC 7d up', 'BTC 7d down'))
    if 'xs_breadth_ema200' in t:
        b = t['xs_breadth_ema200']
        cuts['breadth (share of coins above EMA200)'] = np.where(~np.isfinite(b), 'n/a', np.where(b < 1 / 3, 'breadth < 1/3', np.where(b > 2 / 3, 'breadth > 2/3', 'breadth 1/3-2/3')))
    cuts['signal margin (relative, terciles)'] = _terciles(t['score'], 'margin', '{:.3f}')
    if 'margin_abs' in t:
        cuts['signal margin (absolute p - thr, terciles)'] = _terciles(t['margin_abs'], 'abs margin', '{:.3f}')
    cuts['same-direction taken positions open at entry'] = np.array([str(min(int(x), 3)) if x < 3 else '3+' for x in t['n_same_open']])
    cuts['all taken positions open at entry'] = np.array([str(min(int(x), 4)) if x < 4 else '4+' for x in t['n_open']])
    cuts['liquidity (vol24)'] = t['liq']
    cuts['burst hour (same-side share >= 25 %)'] = np.where(t['burst'], 'burst hour', 'normal hour')
    cuts['rank inside the signal hour'] = np.array(['1' if r == 1 else '2-5' if r <= 5 else '6-10' if r <= 10 else '>10' for r in t['rank_in_hour']])
    if 'spot_listed' in t:
        cuts['spot-listed?'] = np.where(t['spot_listed'], 'also on spot', 'futures-only')
    names, cnt = np.unique(t['coin'], return_counts=True)
    top = set(names[np.argsort(-cnt, kind='stable')[:top_coins]])
    cuts[f'coin (top {top_coins} by signals)'] = np.array([c if c in top else 'other coins' for c in t['coin']])
    return cuts


def _fmt(x, w=6, p=3, signed=True):
    return (' ' * (w - 3) + 'n/a') if x != x else format(x, f'{"+" if signed else ""}{w}.{p}f')


def cut_table(t, name, labels, halves, min_n=1):
    """Lines of one cut: per label value the signals (all valid) and the TAKEN trades: n, mean R, day-block SE, t; the taken trades by half-year."""
    lines = [f'-- {name} --']
    order = sorted(set(labels), key=lambda s: (s == 'n/a', s))
    if all(re.fullmatch(r'\d+\+?', s) for s in order if s != 'n/a'):
        order = sorted(order, key=lambda s: (s == 'n/a', int(s.rstrip('+')) if s != 'n/a' else 99))
    rows = []
    for v in order:
        m = labels == v
        if m.sum() < min_n:
            continue
        mu, se, k = cluster_mean_se(t['R'][m], t['day'][m])
        mt = m & t['taken']
        mut, set_, kt = cluster_mean_se(t['R'][mt], t['day'][mt])
        hs = '; '.join(f"{hy} {_fmt(np.mean(t['R'][mt & (t['half'] == hy)]), 5, 2) if (mt & (t['half'] == hy)).any() else '  n/a'}({int((mt & (t['half'] == hy)).sum())})" for hy in halves)
        tt = tstat(mut, set_)
        rows.append(f"  {str(v)[:34]:<34} signals {int(m.sum()):>6} mean {_fmt(mu)} (SE {_fmt(se, 5, 3, False)}, {k:>3} days) | taken {int(mt.sum()):>5} mean {_fmt(mut)} (SE {_fmt(set_, 5, 3, False)}, {kt:>3} days) "
                     f"t {_fmt(tt, 5, 1)}{'*' if abs(tt) >= 2 else ' '} | taken by half-year: {hs}")
    return lines + rows


def selection_diagnostics(t):
    """Does the portfolio's choice beat a random choice among the signals, and does the score rank within an hour?"""
    R, day, taken, burst = t['R'], t['day'], t['taken'], t['burst']
    out, L = {}, []
    for name, m in (('all signals', np.ones(len(R), bool)), ('burst hours', burst)):
        a, b = m & taken, m & ~taken
        ma, sa, _ = cluster_mean_se(R[a], day[a])
        mb, sb, _ = cluster_mean_se(R[b], day[b])
        d = ma - mb
        se = float(np.hypot(sa, sb)) if sa == sa and sb == sb else float('nan')
        out[name] = dict(n_taken=int(a.sum()), n_not_taken=int(b.sum()), mean_taken=ma, mean_not_taken=mb, diff=d, se=se)
        L.append(f"  {name:<12} taken n {int(a.sum()):>6} mean {_fmt(ma)} | not taken n {int(b.sum()):>6} mean {_fmt(mb)} | difference {_fmt(d)} (day-block SE {_fmt(se, 5, 3, False)}, t {_fmt(tstat(d, se), 5, 1)})")
    # within-hour rank IC: Spearman(score, R) over the signals of one hour (hours with >= 3 signals), day-block t over the days
    ics, ic_days = [], []
    for hh in np.unique(t['h'][t['n_signals_hour'] >= 3]):
        m = t['h'] == hh
        ic = spearman(t['score'][m], R[m])
        if ic == ic:
            ics.append(ic)
            ic_days.append(int(hh) // DAY_H)
    mu, se, k = cluster_mean_se(np.array(ics), np.array(ic_days)) if ics else (float('nan'), float('nan'), 0)
    out['rank_ic'] = dict(mean=mu, se=se, hours=len(ics), days=k)
    L.append(f"  within-hour rank IC (Spearman of the score vs R under CURRENT, hours with >= 3 signals): mean {_fmt(mu)} over {len(ics)} hours / {k} days (day-block SE {_fmt(se, 5, 3, False)}, t {_fmt(tstat(mu, se), 5, 1)})")
    return out, L


def report(t, grid0_ms, title, extra_lines=()):
    halves = sorted(set(t['half']))
    n, nt = len(t['h']), int(t['taken'].sum())
    days, days_t = len(np.unique(t['day'])), len(np.unique(t['day'][t['taken']]))
    mu, se, _ = cluster_mean_se(t['R'], t['day'])
    mut, set_, _ = cluster_mean_se(t['R'][t['taken']], t['day'][t['taken']])
    L = [f'=== P2 ATTRIBUTE DUMP: {title} ===',
         f"every walk-forward signal of the tier with its R under CURRENT (SL 2 ATR, 0.5 at TP2 + 0.5 at TP3, 48 h, label cost{', STRESS stop slippage ' + format(XR.STOP_SLIP_R, 'g') + ' R' if XR.STOP_SLIP_R else ''}); TAKEN = the cap-{5} / one-per-coin portfolio.",
         'EXPLORATORY: the cuts are not corrected for multiplicity; "*" = |t| >= 2 on DAY blocks (all signals of one UTC day are one cluster). A hypothesis from here needs its own frozen file.',
         f'signals {n} on {days} days (mean R {_fmt(mu)}, SE {_fmt(se, 5, 3, False)}); taken {nt} on {days_t} days (mean R {_fmt(mut)}, SE {_fmt(set_, 5, 3, False)}); long {int((t["side"] > 0).sum())} / short {int((t["side"] < 0).sum())}; '
         f'burst-hour signals {int(t["burst"].sum())} ({t["burst"].mean() * 100:.0f} %); signals per taken trade {n / max(nt, 1):.1f}']
    L += list(extra_lines)
    sel, sl = selection_diagnostics(t)
    L += ['-- selection: does the cap-5 portfolio choose better than the signals it leaves? --'] + sl
    for name, lab in cut_labels(t).items():
        L += cut_table(t, name, lab, halves)
    return '\n'.join(L), sel


# ------------------------------------------------------------------------------------------------ PSI
def psi(ref, new, bins=10):
    """Population stability index of `new` against `ref` (NaN dropped). Bins = deciles of ref (unique edges); a feature with <= 12 distinct reference values uses one bin per value plus 'other'.
    Returns (psi, nan share ref, nan share new)."""
    ref, new = np.asarray(ref, dtype=np.float64), np.asarray(new, dtype=np.float64)
    nr, nn = float(np.mean(~np.isfinite(ref))) if len(ref) else float('nan'), float(np.mean(~np.isfinite(new))) if len(new) else float('nan')
    r, w = ref[np.isfinite(ref)], new[np.isfinite(new)]
    if len(r) < 50 or len(w) < 50:
        return float('nan'), nr, nn
    u = np.unique(r)
    if len(u) <= 12:
        cr = np.array([(r == x).sum() for x in u] + [0], dtype=np.float64)
        cn = np.array([(w == x).sum() for x in u] + [(~np.isin(w, u)).sum()], dtype=np.float64)
    else:
        edges = np.unique(np.quantile(r, np.linspace(0, 1, bins + 1)[1:-1]))
        cr = np.bincount(np.searchsorted(edges, r, side='right'), minlength=len(edges) + 1).astype(np.float64)
        cn = np.bincount(np.searchsorted(edges, w, side='right'), minlength=len(edges) + 1).astype(np.float64)
    pr, pn = np.maximum(cr / cr.sum(), 1e-4), np.maximum(cn / cn.sum(), 1e-4)
    return float(np.sum((pn - pr) * np.log(pn / pr))), nr, nn


def psi_report(X, feats, hidx, V, tier, lo_h, new_h=PSI_NEW_H, gap_h=PSI_GAP_H, ref_max=PSI_REF_MAX, top=15):
    """Per-feature PSI: the newest `new_h` hours of the tier's rows against the training window (rows from lo_h up to `gap_h` + new_h before the end, strided to <= ref_max rows). Returns (lines, rows)."""
    hidx = np.asarray(hidx)
    end_h = int(hidx.max()) + 1
    tier_m = np.asarray(V) >= tier
    new_i = np.nonzero(tier_m & (hidx >= end_h - new_h))[0]
    ref_i = np.nonzero(tier_m & (hidx >= lo_h) & (hidx < end_h - new_h - gap_h))[0]
    if len(ref_i) > ref_max:
        ref_i = ref_i[:: int(np.ceil(len(ref_i) / ref_max))]
    rows = []
    for j, f in enumerate(feats):
        p, nr, nn = psi(X[ref_i, j], X[new_i, j])
        rows.append(dict(feature=f, psi=p, nan_ref=nr, nan_new=nn))
    ok = [r for r in rows if r['psi'] == r['psi']]
    ok.sort(key=lambda r: -r['psi'])
    L = [f'=== FEATURE DRIFT (PSI): the newest {new_h // 24} days ({len(new_i)} tier rows) against the training window ({len(ref_i)} rows, hours {lo_h}..{end_h - new_h - gap_h}) ===',
         f"PSI < {PSI_WARN} stable, {PSI_WARN}-{PSI_ALERT} moderate shift, > {PSI_ALERT} large shift (a descriptive rule of thumb, not a gate). features > {PSI_ALERT}: {sum(r['psi'] > PSI_ALERT for r in ok)}, "
         f"{PSI_WARN}-{PSI_ALERT}: {sum(PSI_WARN < r['psi'] <= PSI_ALERT for r in ok)} of {len(ok)}"]
    for r in ok[:top]:
        L.append(f"  {r['feature']:<22} PSI {r['psi']:6.3f}   NaN share ref {r['nan_ref'] * 100:4.1f} % new {r['nan_new'] * 100:4.1f} %")
    return L, rows


# ------------------------------------------------------------------------------------------------ spot membership (futures-only coins)
_NUM_PREFIX = re.compile(r'^(?:1000000|100000|10000|1000|1M|1K)(?=[^0-9])')


def base_asset(symbol):
    """USDT-quoted symbol -> base asset, with the futures contract multiplier prefix (1000, 10000, 1000000, 1M) removed: 1000PEPEUSDT -> PEPE."""
    s = str(symbol)
    s = s[:-4] if s.endswith('USDT') else s
    return _NUM_PREFIX.sub('', s)


def spot_membership(fut_symbols, spot_bases):
    """True where the futures symbol's base asset has a spot USDT market. spot_bases: set of base assets (str). Fail-open callers pass None -> everything unknown (returns None)."""
    if spot_bases is None:
        return None
    sb = set(spot_bases)
    return np.array([base_asset(s) in sb or str(s)[:-4] in sb for s in fut_symbols], dtype=bool)


# ------------------------------------------------------------------------------------------------ the driver (both lines)
def run_dump(tr, D, feats, coin_loader, grid0_ms, tier, info, lo_h, coins, title, member_by_coin=None, reference=None, log=print):
    """tr: walk-forward signals (h, cid, side, score, vol); D: dataset dict with X, hidx, cid, V; feats: column names of D['X']. reference: optional dict(n, mean) of the CURRENT / cap-5 portfolio that the
    caller's own simulator printed (the INTEGRITY line compares); member_by_coin: optional bool array per coin id (spot-listed). Returns (text, table, psi_rows, ok)."""
    m = np.asarray(tr['vol']) >= tier
    sig = {k: np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'score', 'vol')}
    sim = simulate_signals(sig['h'], sig['cid'], sig['side'], coin_loader, grid0_ms)
    row = row_lookup(D['hidx'], D['cid'], sig['h'], sig['cid'])
    attrs = {}
    for f in MARKET_FEATURES:
        attrs[f] = np.where(row >= 0, D['X'][np.maximum(row, 0), feats.index(f)], np.nan) if f in feats else np.full(len(row), np.nan)
    # the eligible coins of every signal hour (rows of the tier)
    el = np.asarray(D['V']) >= tier
    base = int(np.asarray(D['hidx']).min())
    per_hour = np.bincount(np.asarray(D['hidx'])[el] - base)
    n_elig = per_hour[np.clip(sig['h'] - base, 0, len(per_hour) - 1)]
    member = None if member_by_coin is None else np.asarray(member_by_coin)[sig['cid']]
    t = build_table(sig, sim, attrs, grid0_ms, n_elig, coins, member=member, thr=fold_thresholds(info, sig['h']))
    taken_R = t['R'][t['taken']]
    st = XR._stats(taken_R)
    extra, ok = [], True
    line = f"INTEGRITY (this dump's CURRENT / cap-5 portfolio): taken n {st['n']}, mean R {st['mean']:+.3f}"
    if reference:
        ref_mean = reference.get('mean')
        ok = bool(st['n'] == reference['n'] and (ref_mean is None or abs(st['mean'] - ref_mean) < 5e-4))
        line += f" vs the caller's own simulation n {reference['n']}" + ('' if ref_mean is None else f', mean {ref_mean:+.3f}') + f" -> {'OK' if ok else 'FAILED'}"
    extra.append(line)
    extra.append(f"signals in the tier {len(sig['h'])}, simulated {int(sim['valid'].sum())} ({len(sig['h']) - int(sim['valid'].sum())} without bars / ATR / 48 following bars)")
    if not ok:
        return '\n'.join([f'=== P2 ATTRIBUTE DUMP: {title} ===', line, 'STOP: the dump does not reproduce the caller\'s portfolio - no cuts are printed (NEEDS DECISION).']), t, [], False
    text, sel = report(t, grid0_ms, title, extra)
    psi_lines, psi_rows = psi_report(D['X'], feats, D['hidx'], D['V'], tier, lo_h)
    return text + '\n' + '\n'.join(psi_lines), t, psi_rows, True


def write_outputs(t, psi_rows, out_dir, stem):
    """CSV of every signal (one row each) + PSI CSV, atomically. Returns the paths."""
    os.makedirs(out_dir, exist_ok=True)
    p1, p2 = os.path.join(out_dir, f'{stem}_signals.csv'), os.path.join(out_dir, f'{stem}_psi.csv')
    df = pd.DataFrame({k: v for k, v in t.items() if np.ndim(v) == 1 and len(v) == len(t['h'])})
    df.to_csv(p1 + '.tmp', index=False)
    os.replace(p1 + '.tmp', p1)
    pd.DataFrame(psi_rows).to_csv(p2 + '.tmp', index=False)
    os.replace(p2 + '.tmp', p2)
    return p1, p2
