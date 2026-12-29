"""Edge strata on the walk-forward book (research/PLAN_REPORT_EDGE_STRATA.md, Part A; REPORT ONLY: descriptive, no test, no verdict, no ledger row; nothing here is imported by the bot).

Book: the control F0x of window 0 / seed 7 (taken trades), base and stress, NET of funding where the simulation charged it AND gross (before funding).
* Rank strata: the rank of each taken trade among the futures-listed candidate signals of its hour and side (1 = highest live score), ranks 1-5 and "6+".
* Edge strata: edge = score_abs (p - the fold's threshold, in R units, so folds are comparable as they are) and the same edge divided by the fold's spread of the model's predictions
  (std of p over the fold's test rows; the walk-forward keeps no train spread, so this is the nearest kept quantity - a descriptive normalisation, stated in the report). Five bins, cut points =
  the quintiles of the book's own edge distribution (descriptive: no hold-out is claimed). Per bin n, mean R, day-clustered SE, lb95; the trend = Spearman of bin index vs bin mean R and the
  OLS slope of R on edge with a day-clustered SE.
* Gap to the next candidate score of the rank-1 trades vs their result."""
import numpy as np

N_BINS = 5
RANKS = (1, 2, 3, 4, 5)


def day_stats(R, day):
    """n, mean, day-clustered SE of the mean, lb95 (mean - 1.96 SE)."""
    R, day = np.asarray(R, dtype=np.float64), np.asarray(day)
    n = len(R)
    if n == 0:
        return dict(n=0, mean=None, se=None, lb95=None)
    m = float(R.mean())
    if n < 2:
        return dict(n=n, mean=m, se=None, lb95=None)
    _u, ix = np.unique(day, return_inverse=True)
    s = np.bincount(ix, weights=R - m)
    se = float(np.sqrt((s ** 2).sum()) / n)
    return dict(n=n, mean=m, se=se, lb95=m - 1.96 * se)


def slope_cluster(x, y, day):
    """OLS slope of y on x with a day-clustered SE (cluster-robust sandwich). Returns (slope, se) or (None, None)."""
    x, y, day = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64), np.asarray(day)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y, day = x[ok], y[ok], day[ok]
    if len(x) < 3 or np.ptp(x) == 0:
        return None, None
    xc = x - x.mean()
    sxx = float((xc ** 2).sum())
    b = float((xc * (y - y.mean())).sum() / sxx)
    e = (y - y.mean()) - b * xc
    _u, ix = np.unique(day, return_inverse=True)
    g = np.bincount(ix, weights=xc * e)
    return b, float(np.sqrt((g ** 2).sum()) / sxx)


def _ranks(v):
    v = np.asarray(v, dtype=np.float64)
    order = np.argsort(v, kind='stable')
    r = np.empty(len(v))
    r[order] = np.arange(len(v))
    for u in np.unique(v):                                   # average ranks for ties
        m = v == u
        if m.sum() > 1:
            r[m] = r[m].mean()
    return r


def spearman(a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 3:
        return None
    ra, rb = _ranks(a[ok]), _ranks(b[ok])
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def candidate_ranks(h, side, score):
    """Per signal: rank within its (hour, side) group by score, 1 = highest; gap = score minus the next candidate's score of the same group (NaN for the last one)."""
    h, side, score = np.asarray(h, dtype=np.int64), np.asarray(side, dtype=np.int64), np.asarray(score, dtype=np.float64)
    order = np.lexsort((-score, side, h))
    hs, ss = h[order], side[order]
    new = np.r_[True, (hs[1:] != hs[:-1]) | (ss[1:] != ss[:-1])]
    start = np.maximum.accumulate(np.where(new, np.arange(len(order)), 0))
    rank = np.empty(len(h), dtype=np.int64)
    rank[order] = np.arange(len(order)) - start + 1
    nxt = np.full(len(h), np.nan)
    last = np.r_[new[1:], True]
    sc = score[order]
    g = np.where(last, np.nan, np.r_[sc[1:], np.nan])
    nxt[order] = sc - g
    return rank, nxt


def edge_scale(keep, rowh, folds):
    """Per fold: the std of the model's predictions (pL and pS together) over the fold's test rows; NaN where nothing was predicted. rowh = the hour of every training-matrix row."""
    out = []
    for lo, hi in folds:
        sel = (np.asarray(rowh) >= lo) & (np.asarray(rowh) < hi)
        v = np.r_[np.asarray(keep['pL'])[sel], np.asarray(keep['pS'])[sel]]
        v = v[np.isfinite(v)]
        out.append(float(v.std()) if len(v) > 1 else float('nan'))
    return np.array(out)


def _fmt(s, extra=''):
    if s['n'] == 0:
        return 'n 0'
    se = 'n/a' if s['se'] is None else f"{s['se']:.4f}"
    lb = 'n/a' if s['lb95'] is None else f"{s['lb95']:+.4f}"
    return f"n {s['n']}, mean R {s['mean']:+.4f}, day SE {se}, lb95 {lb}{extra}"


def report(c, rowh):
    """Part A lines for the window `c` (brain.build_window output; window 0 / seed 7). rowh = D['hidx'] (the hour of every training-matrix row; the walk-forward's `keep` arrays are indexed by row)."""
    L = ['EDGE STRATA (report only, descriptive, no verdict; PLAN_REPORT_EDGE_STRATA Part A): the control F0x of window 0 / seed 7, taken trades, base and stress, net of funding and gross. '
         'Edge = score_abs (p - the fold threshold, R units); normalised edge = edge / the fold\'s std of the model predictions (the walk-forward keeps no train spread: a stated approximation). '
         'Bin cuts are the quintiles of this book\'s own edge: descriptive, no hold-out claimed']
    sA, mA = c['sims']['base']
    fok = np.asarray(sA['fok'], bool)
    ix = np.nonzero(fok)[0]
    rank_all, gap_all = candidate_ranks(np.asarray(sA['h'])[ix], np.asarray(sA['side'])[ix], np.asarray(sA['score_abs'])[ix])
    folds = c['fk']
    scale = edge_scale(c['keep'], rowh, folds)
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    fold = np.searchsorted(lows, np.asarray(sA['h'])[ix], side='right') - 1
    sc_sig = np.where(fold >= 0, scale[np.maximum(fold, 0)], np.nan)
    edge = np.asarray(sA['score_abs'])[ix]
    nedge = np.where(np.isfinite(sc_sig) & (sc_sig > 0), edge / sc_sig, np.nan)
    has_gross = 'R_nofund' in mA
    for a in ('base', 'stress'):
        sa, ma = c['sims'][a]
        b = c['books'][a]
        tk = b['tk']
        h = b['sig']['h'][tk]
        side = b['sig']['side'][tk]
        day = h // 24
        flavors = [('net of funding' if has_gross else 'no funding charged', np.asarray(b['sim']['R'])[tk])]
        if has_gross:
            flavors.append(('gross (before funding)', np.asarray(ma['R_nofund'])[ix][tk]))
        rk, gp, ed, ned = rank_all[tk], gap_all[tk], edge[tk], nedge[tk]
        L.append(f'  [{a}] {len(tk)} taken trades')
        for lab, R in flavors:
            L.append(f'    -- {lab} --')
            for r in RANKS:
                m = rk == r
                if m.any():
                    L.append(f"      rank {r}: " + _fmt(day_stats(R[m], day[m]), f", long {int((side[m] == 1).sum())} / short {int((side[m] == -1).sum())}"))
            m = rk > RANKS[-1]
            if m.any():
                L.append("      rank 6+: " + _fmt(day_stats(R[m], day[m]), f", long {int((side[m] == 1).sum())} / short {int((side[m] == -1).sum())}"))
            for nm, e in (('edge (R units)', ed), ('normalised edge', ned)):
                ok = np.isfinite(e)
                if ok.sum() < 5 * N_BINS:
                    L.append(f'      {nm}: too few trades with a value ({int(ok.sum())})')
                    continue
                cuts = np.quantile(e[ok], np.linspace(0, 1, N_BINS + 1)[1:-1])
                bi = np.searchsorted(cuts, e, side='right')
                means = []
                for k in range(N_BINS):
                    m = ok & (bi == k)
                    s = day_stats(R[m], day[m])
                    means.append(np.nan if s['mean'] is None else s['mean'])
                    L.append(f"      {nm} bin {k + 1} [{'-inf' if k == 0 else format(cuts[k - 1], '.4f')}, {'+inf' if k == N_BINS - 1 else format(cuts[k], '.4f')}): " + _fmt(s))
                slope, se = slope_cluster(e[ok], R[ok], day[ok])
                sp = spearman(np.arange(N_BINS), means)
                L.append(f"      {nm}: Spearman(bin, mean R) {'n/a' if sp is None else format(sp, '+.2f')}; slope of R on the edge {'n/a' if slope is None else format(slope, '+.3f')} "
                         f"(day-clustered SE {'n/a' if se is None else format(se, '.3f')})")
            m = (rk == 1) & np.isfinite(gp)
            if m.sum() >= 9:
                q = np.quantile(gp[m], [1 / 3, 2 / 3])
                gb = np.searchsorted(q, gp[m], side='right')
                L.append(f"      gap to the next candidate (rank-1 trades, n {int(m.sum())}): Spearman(gap, R) {format(spearman(gp[m], R[m]) or 0, '+.2f')}; mean R by gap tercile low / mid / high: "
                         + ' / '.join(format(float(R[m][gb == i].mean()), '+.4f') if (gb == i).any() else 'n/a' for i in range(3)))
    return L
