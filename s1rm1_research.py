"""S1 (market-neutral books from the EXISTING S0 models) and RM1 (one unified risk manager as a sizing overlay) on the PIT baseline - RESEARCH ONLY, report only.
Preregistered: research/PREREG_DRAFT_S1_MARKET_NEUTRAL.md and research/PREREG_DRAFT_RM1_RISK.md (both FROZEN v2 2026-12-06; ONE run, the control of every arm = F0 = the
futures-listed S0 book of the P-series). Nothing is refit for S1 / RM1: S1 reads the walk-forward's per-row predictions, RM1 re-sizes the taken trades of the control.
Report-only blocks in the same run (no verdict): the 618-signal breakdown (signals on coins with no futures contract), the market-return-over-the-hold edge decomposition, and the
multi-seed check of the main comparisons (Ahmed 2026-12-06: seed noise is as large as the effects, so the main comparison is also read at seeds 11 and 13 on window 0).
Every simulated trade goes through the SAME simulator as the P-series (spot_report.simulate_all, plan CURRENT, cap 5, one per coin, c2 off). Nothing here can reach the bot.
"""
import os
import time

import numpy as np

import exit_research as XR
import pseries_research as PS
import s0l_research as S0

HOUR_MS = 3_600_000
PINNED_END_MS = S0.PINNED_END_MS
STRESS_DEFAULT = 0.03
N_WINDOWS, WIN_NEED = 8, 6
F0_EXPECT = dict(n=2278, n_tol=1, mean=0.1172, mean_tol=0.002)      # RESULTS_PSERIES_PIT: the futures-listed control F0 (unstressed)
MIN_COHORT = 10                                                      # S1 section 3: hours with >= 10 eligible coins
GATE_KS = (1, 2)
ROB_SEEDS = (11, 13)                                                 # multi-seed check on window 0 (report only)
RISK = S0.DECISION_RISK                                              # 0.35 %
CELL = f'c2_off|{RISK * 100:g}%'
W_LO, W_HI = 0.25 / 0.35, 0.5 / 0.35                                 # RM1: per-trade risk in [0.25 %, 0.5 %]
OPEN_ROOM_W = 5.0                                                    # total open risk <= 5 x 0.35 % = 1.75 % (in units of the 0.35 % weight)
GRID = (0.0, 0.15, 0.3)
MIN_FIT_TRADES = 300
CORR_H = 720                                                         # 30 days of hourly returns
BOOT_SEED, BOOT_N, BOOT_BLOCK = 20261205, 2000, 168
EQ_STOP_FLOOR = 0.85
ONE_SIDE = 3


class S1Stop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ hourly market series
def grid_returns(raw, coins, grid0_ms, n_h):
    """(coins x hours) hourly log returns on the build's hour grid (NaN where a bar is missing)."""
    C = np.full((len(coins), n_h), np.nan, np.float64)
    for j, c in enumerate(coins):
        a = raw.get(c)
        if a is None or not len(a):
            continue
        hh = (np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS
        ok = (hh >= 0) & (hh < n_h)
        C[j, hh[ok]] = a[ok, 4]
    with np.errstate(all='ignore'):
        r = np.full_like(C, np.nan)
        r[:, 1:] = np.log(C[:, 1:] / C[:, :-1])
    r[~np.isfinite(r)] = np.nan
    return r.astype(np.float32)


def market_series(r):
    """Equal-weight hourly market return of the coins present (NaN hours -> 0)."""
    with np.errstate(all='ignore'):
        m = np.nanmean(r, axis=0)
    return np.nan_to_num(m, nan=0.0)


# ------------------------------------------------------------------------------------------------ S1: the score, the gate, the pairs
def eligible(D, keep, fut, tier_usd):
    """Rows the S1 cohorts are built from: a prediction exists, tier volume, and a futures contract at the signal hour (the live-tradable universe, as F0)."""
    coins = D['coins']
    ok = np.isfinite(keep['pL']) & np.isfinite(keep['pS']) & (np.asarray(D['V']) >= tier_usd)
    rows = np.nonzero(ok)[0]
    _, fok = PS.fut_lookup(fut, coins, D['cid'][rows], D['hidx'][rows])
    return rows[fok]


def score_s(keep, rows):
    return (keep['pL'][rows] - keep['thrL'][rows]) - (keep['pS'][rows] - keep['thrS'][rows])


def gate_rows(hidx, folds, s_gate):
    """Per row the fold's train-row q95 of |s| (NaN where the fold has none): the gate g of S1 section 2, never computed on test data."""
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    fi = np.searchsorted(lows, np.asarray(hidx, dtype=np.int64), side='right') - 1
    gv = np.array([s_gate.get(i, np.nan) for i in range(len(folds))] + [np.nan])
    return gv[np.clip(fi, 0, len(folds))]


def select_pairs(hh, s, g, k_max=max(GATE_KS), min_cohort=None):
    """Per hour with >= min_cohort eligible coins: the j-th highest s (long) and the j-th lowest s (short), j = 0 .. k_max-1; a pair exists only if BOTH legs pass
    (long s >= g, short s <= -g). Returns dict(h, top, bot, j, strength) with top / bot indices into the arrays given."""
    min_cohort = MIN_COHORT if min_cohort is None else min_cohort
    order = np.lexsort((s, hh))
    hs = hh[order]
    cut = np.flatnonzero(np.r_[True, hs[1:] != hs[:-1]]) if len(hs) else np.zeros(0, np.int64)
    ends = np.r_[cut[1:], len(hs)] if len(hs) else np.zeros(0, np.int64)
    H, T, B, J, S = [], [], [], [], []
    for a, b in zip(cut, ends):
        n = b - a
        if n < min_cohort:
            continue
        idx = order[a:b]
        for j in range(k_max):
            top, bot = idx[n - 1 - j], idx[j]
            if n - 1 - j <= j:
                break
            if s[top] >= g[top] and s[bot] <= -g[bot]:
                H.append(int(hs[a]))
                T.append(int(top))
                B.append(int(bot))
                J.append(j)
                S.append(float(s[top] - s[bot]))
    return dict(h=np.array(H, np.int64), top=np.array(T, np.int64), bot=np.array(B, np.int64), j=np.array(J, np.int64), strength=np.array(S))


def legs_tr(sel, cid, vol):
    """The simulator's input for the legs: leg 2i = the long coin of pair i, leg 2i+1 = the short coin; extra per-leg fields pid / j / strength."""
    n = len(sel['h'])
    c = np.empty(2 * n, np.int64)
    side = np.empty(2 * n, np.int64)
    v = np.empty(2 * n, np.float64)
    c[0::2], c[1::2] = cid[sel['top']], cid[sel['bot']]
    side[0::2], side[1::2] = 1, -1
    v[0::2], v[1::2] = vol[sel['top']], vol[sel['bot']]
    return dict(h=np.repeat(sel['h'], 2), cid=c, side=side, score=np.repeat(sel['strength'], 2), vol=v, pid=np.repeat(np.arange(n, dtype=np.int64), 2),
                j=np.repeat(sel['j'], 2), strength=np.repeat(sel['strength'], 2))


def sub_book(sig, sim, mask):
    ix = np.nonzero(mask)[0]
    return dict(sig={k: np.asarray(v)[ix] for k, v in sig.items()}, sim=dict(R=sim['R'][ix], hold=sim['hold'][ix], path=[sim['path'][i] for i in ix]))


def net_cap_portfolio(h, cid, hold, score, side, cap=S0.CAP, net=1):
    """N1: the live portfolio rule (hour ascending, score descending, one per coin, cap) plus: a position is opened only if afterwards |open longs - open shorts| <= net."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    open_pos = []
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        nl = sum(1 for p in open_pos if p[2] == 1) + (1 if side[i] == 1 else 0)
        ns = len(open_pos) + 1 - nl
        if abs(nl - ns) > net:
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i]), int(side[i])))
    return taken


def pair_portfolio(h, cid, hold, pid, strength, cap=S0.CAP):
    """N2 / N3: pairs (two legs each, listed as consecutive legs of one pid) in hour order, strongest first; a pair is taken only if BOTH coins are free and 2 slots are free."""
    u, pid = np.unique(pid, return_inverse=True)
    n_p = len(u)
    first = np.full(n_p, -1, np.int64)
    second = np.full(n_p, -1, np.int64)
    for i in range(len(pid)):
        if first[pid[i]] < 0:
            first[pid[i]] = i
        else:
            second[pid[i]] = i
    ok = np.nonzero((first >= 0) & (second >= 0))[0]
    order = ok[np.lexsort((ok, -strength[first[ok]], h[first[ok]]))]
    taken = np.zeros(len(h), bool)
    open_pos = []
    for p in order:
        a, b = first[p], second[p]
        e = h[a] + 1
        open_pos = [x for x in open_pos if x[0] >= e]
        if len(open_pos) + 2 > cap or any(x[1] in (cid[a], cid[b]) for x in open_pos) or cid[a] == cid[b]:
            continue
        taken[a] = taken[b] = True
        open_pos.append((int(h[a] + hold[a]), int(cid[a])))
        open_pos.append((int(h[b] + hold[b]), int(cid[b])))
    return taken


# ------------------------------------------------------------------------------------------------ statistics
def book_stats(b, grid0_ms, span_h, halves, w=None):
    """The statistics of a book dict(sig, sim, tk) with an optional per-trade risk weight (RM1). Same fields as s0l_research.book_stats, built on tk directly."""
    import pit_universe as PU
    import spot_report as SRp
    tk = b['tk']
    if not len(tk):
        return None
    R = b['sim']['R'][tk]
    h = b['sig']['h'][tk]
    side = b['sig']['side'][tk]
    hold = b['sim']['hold'][tk]
    day, half = S0._day_half(h, grid0_ms)
    st = PU.arm_stats(R, day, half, halves)
    base = XR._stats(R)
    paths = [b['sim']['path'][i] for i in tk]
    t0, curves = SRp.mtm_curves(h, hold, R, paths, (RISK,), w)
    ret, dd_real = XR.equity(h, hold, R, RISK, weight=w)
    cell = SRp.cell_stats(t0, curves[RISK], grid0_ms, ret * 100)
    return dict(n=int(len(tk)), mean_R=st['mean_R'], se_day=st['se_day'], lb95=st['lb95'], by_half=st['by_half'], halves_pos=st['halves_pos'], halves_n=st['halves_n'],
                win_pct=round(base['win'] * 100, 1), pf=round(float(base['pf']), 3), trades_per_month=round(len(tk) / max(span_h / 730.5, 1e-9), 1),
                long=dict(n=int((side == 1).sum()), mean_R=round(float(R[side == 1].mean()), 4) if (side == 1).any() else None),
                short=dict(n=int((side == -1).sum()), mean_R=round(float(R[side == -1].mean()), 4) if (side == -1).any() else None),
                cells={CELL: cell}, dd_real=float(dd_real), ret_real=float(ret), w_mean=None if w is None else round(float(np.mean(w)), 4))


def _tk_arrays(b, w=None):
    tk = b['tk']
    return dict(h=b['sig']['h'][tk], hold=b['sim']['hold'][tk], R=b['sim']['R'][tk], w=w)


def calmar(ret_pct, dd_pct):
    return None if dd_pct is None else (ret_pct / abs(dd_pct) if dd_pct else float('inf'))


def half_returns(h, hold, R, w, grid0_ms, halves, risk=RISK):
    """Compounded return per half-year of the trades entered in it."""
    _, half = S0._day_half(h, grid0_ms)
    out = {}
    for k in halves:
        m = half == k
        out[k] = None if not m.any() else float(XR.equity(h[m], hold[m], R[m], risk, weight=None if w is None else w[m])[0])
    return out


def boot_equity(A, B, span_h, risk=RISK, n=BOOT_N, block=BOOT_BLOCK, seed=BOOT_SEED):
    """Both books resampled on the SAME 7-day calendar blocks (by entry hour; exit_research.boot_maxdd_diff's scheme): arrays of (maxDD(A) - maxDD(B)) and (return(A) - return(B))."""
    rng = np.random.default_rng(seed)
    nb = max(1, int(np.ceil(span_h / block)))
    kA, kB = np.asarray(A['h']) // block, np.asarray(B['h']) // block
    ba = {int(k): np.nonzero(kA == k)[0] for k in np.unique(kA)}
    bb = {int(k): np.nonzero(kB == k)[0] for k in np.unique(kB)}
    keys = sorted(set(ba) | set(bb))
    dd, rt = [], []
    for _ in range(n):
        pick = rng.choice(keys, size=nb, replace=True)
        ia = np.concatenate([ba.get(int(k), np.zeros(0, int)) for k in pick])
        ib = np.concatenate([bb.get(int(k), np.zeros(0, int)) for k in pick])
        ha = XR._retime(A['h'][ia], A['hold'], pick, block, ba, A['h'])[0]
        hb = XR._retime(B['h'][ib], B['hold'], pick, block, bb, B['h'])[0]
        ra, da = XR.equity(ha, A['hold'][ia], A['R'][ia], risk, None if A['w'] is None else A['w'][ia])
        rb, db = XR.equity(hb, B['hold'][ib], B['R'][ib], risk, None if B['w'] is None else B['w'][ib])
        dd.append(da - db)
        rt.append(ra - rb)
    return np.asarray(dd), np.asarray(rt)


def boot_summary(dd, rt):
    return dict(dd_median=round(float(np.median(dd)), 4), dd_q05=round(float(np.quantile(dd, 0.05)), 4), ret_median=round(float(np.median(rt)), 4),
                p_dd=round(float((dd <= 0).mean()), 4), p_ret=round(float((rt <= 0).mean()), 4))


def crit_rr(kind, sa, sc, bs, ha, hc, win_dd, halves):
    """RISK REDUCTION for ONE stress arm (S1 section 5 / RM1 section 5). kind 's1' (mean R not worse by > 0.01) or 'rm1' (return not lower by > 10 % of itself)."""
    ca, cc = sa['cells'][CELL], sc['cells'][CELL]
    need = XR._need_pos(len(halves))
    pos_h = sum(1 for k in halves if ha.get(k) is not None and ha[k] >= 0)
    wdd = sum(1 for d in win_dd if d is not None and d > 0)
    out = {'MTM maxDD better by >= 2 points': ca['maxdd_mtm_pct'] >= cc['maxdd_mtm_pct'] + 2.0,
           'bootstrap median of the maxDD difference >= 0': bs['dd_median'] >= 0,
           'bootstrap 5 % quantile of the maxDD difference >= 0': bs['dd_q05'] >= 0}
    if kind == 's1':
        out['mean R not worse by > 0.01 R'] = sa['mean_R'] >= sc['mean_R'] - 0.01
    else:
        out['return not lower by > 10 % of itself'] = ca['return_pct'] >= cc['return_pct'] - 0.10 * abs(cc['return_pct'])
    out['Calmar higher'] = (calmar(ca['return_pct'], ca['maxdd_mtm_pct']) or 0) > (calmar(cc['return_pct'], cc['maxdd_mtm_pct']) or 0)
    out[f'return >= 0 in >= {need} of {len(halves)} half-years'] = pos_h >= need
    out[f'criterion 8 (drawdown form): MTM maxDD better in >= {WIN_NEED} of {len(win_dd)} windows'] = len(win_dd) >= WIN_NEED and wdd >= WIN_NEED
    return out, dict(halves_pos=pos_h, windows_dd=wdd)


def crit_imp_rm1(sa, sc, ha, hc, win_ret, halves):
    """RM1 IMPROVEMENT (secondary) for ONE stress arm."""
    ca, cc = sa['cells'][CELL], sc['cells'][CELL]
    need = XR._need_pos(len(halves))
    pos_h = sum(1 for k in halves if ha.get(k) is not None and hc.get(k) is not None and ha[k] > hc[k])
    wr = sum(1 for d in win_ret if d is not None and d > 0)
    out = {'return higher by >= 10 % of the control': ca['return_pct'] >= cc['return_pct'] + 0.10 * abs(cc['return_pct']),
           'MTM maxDD not worse by > 1 point': ca['maxdd_mtm_pct'] >= cc['maxdd_mtm_pct'] - 1.0,
           f'return higher in >= {need} of {len(halves)} half-years': pos_h >= need,
           f'criterion 8: return higher in >= {WIN_NEED} of {len(win_ret)} windows': len(win_ret) >= WIN_NEED and wr >= WIN_NEED}
    return out, dict(halves_pos=pos_h, windows_ret=wr)


def _pass(base_ok, stress_ok):
    if all(base_ok.values()) and all(stress_ok.values()):
        return 'PASS (a SCREEN pass: shadow tournament first, live only by Ahmed)'
    if all(base_ok.values()):
        return 'FRAGILE (passes unstressed, fails under the stress): NOT a pass'
    return 'NO EVIDENCE'


# ------------------------------------------------------------------------------------------------ RM1: the sizing overlay
def trade_table(b, r, btc_r, folds):
    """Per taken trade of the control (time order): everything RM1 may use at the signal hour (nothing from the future)."""
    tk = b['tk']
    o = np.argsort(b['sig']['h'][tk], kind='stable')
    tk = tk[o]
    h = b['sig']['h'][tk].astype(np.int64)
    hold = b['sim']['hold'][tk].astype(np.int64)
    side = b['sig']['side'][tk].astype(np.int64)
    cid = b['sig']['cid'][tk].astype(np.int64)
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    fold = np.searchsorted(lows, h, side='right') - 1
    n = len(tk)
    rho = np.zeros(n)
    for i in range(n):                                              # signed correlation of the candidate with the positions open at its signal hour
        lo = max(h[i] - CORR_H + 1, 0)
        xi = r[cid[i], lo:h[i] + 1]
        for j in range(i):
            if h[j] + hold[j] >= h[i] + 1:                          # the live portfolio's "open" test
                xj = r[cid[j], lo:h[i] + 1]
                v = np.isfinite(xi) & np.isfinite(xj)
                if v.sum() >= 240 and xi[v].std() > 0 and xj[v].std() > 0:
                    rho[i] += float(np.corrcoef(xi[v], xj[v])[0, 1]) * (1.0 if side[j] == side[i] else -1.0)
    if btc_r is not None:
        vol = np.array([np.nanstd(btc_r[max(x - CORR_H + 1, 0):x + 1]) for x in h])
    else:
        vol = np.zeros(n)
    return dict(tk=tk, o=o, h=h, hold=hold, side=side, cid=cid, fold=fold, margin=np.asarray(b['sig']['score'][tk], dtype=np.float64), rho=rho, vol=vol)


def _tercile_cuts(x):
    return (float(np.quantile(x, 1 / 3)), float(np.quantile(x, 2 / 3))) if len(x) else (0.0, 0.0)


def static_mult(T, idx, cuts_m, cuts_v, alpha, beta, gamma):
    """The three components of RM1 that do not depend on the book's own path (a: confidence, b: concentration, c: regime), before calibration."""
    m = T['margin'][idx]
    a = np.where(m >= cuts_m[1], 1 + alpha, np.where(m <= cuts_m[0], 1 - alpha, 1.0))
    b = 1.0 / (1.0 + beta * np.maximum(0.0, T['rho'][idx]))
    v = T['vol'][idx]
    c = np.where(v >= cuts_v[1], 1 - gamma, np.where(v <= cuts_v[0], 1 + gamma, 1.0))
    return a * b * c


def calibrate(mult):
    """c such that mean(clip(c * mult)) = 1 on the given (earlier) trades; bisection."""
    lo, hi = 0.3, 3.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if np.clip(mid * mult, W_LO, W_HI).mean() < 1.0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def size_seq(T, R, paths, m_static, delta, risk=RISK):
    """Path-dependent part: the drawdown state (d) and the open-risk room. Trades in time order; the MTM equity at each signal = realised equity x (1 + risk x sum of the open
    trades' marks), its running peak, dd = 1 - eq / peak; m_d = 1 - delta x min(dd / 10 %, 1) (non-increasing in dd: no martingale). Returns (w, m_d, dd, n_room_clipped)."""
    n = len(R)
    h, hold = T['h'], T['hold']
    w = np.ones(n)
    md = np.ones(n)
    ddv = np.zeros(n)
    E, peak = 1.0, 1.0
    open_, clipped = [], 0
    for i in range(n):
        closing = sorted((j for j in open_ if h[j] + hold[j] <= h[i]), key=lambda j: (h[j] + hold[j], j))         # credited in EXIT order
        for j in closing:
            E *= 1.0 + risk * w[j] * R[j]
            peak = max(peak, E)
        open_ = [j for j in open_ if h[j] + hold[j] > h[i]]
        unreal = 0.0
        for j in open_:
            k = int(h[i] - (h[j] + 1))
            p = paths[j]
            if 0 <= k < len(p) - 1:
                unreal += w[j] * p[k]
        eq = E * (1.0 + risk * unreal)
        peak = max(peak, eq)
        dd = max(0.0, 1.0 - eq / peak)
        d_i = delta[i] if hasattr(delta, '__len__') else delta
        md[i], ddv[i] = 1.0 - d_i * min(dd / 0.10, 1.0), dd
        wi = float(np.clip(m_static[i] * md[i], W_LO, W_HI))
        room = OPEN_ROOM_W - sum(w[j] for j in open_)
        if wi > room:
            wi = max(room, 0.0)
            clipped += 1
        w[i] = wi
        open_.append(i)
    return w, md, ddv, clipped


def fit_and_size(T, R, paths, folds, free=None):
    """RM1 (a, b, c, d): per fold the parameters are chosen on the OUT-OF-SAMPLE trades of the earlier folds only (>= 300 of them, else all 0 = flat), then ONE sequential pass over
    the whole book applies each fold's parameters. `free` = which of (alpha, beta, gamma, delta) may be non-zero (ablations). Returns (w, info)."""
    n = len(R)
    fold = T['fold']
    uf = sorted(set(int(x) for x in fold))
    m_static = np.ones(n)
    delta = np.zeros(n)
    chosen = {}
    free = (True, True, True, True) if free is None else free
    grids = [(a, b, c, d) for a in (GRID if free[0] else (0.0,)) for b in (GRID if free[1] else (0.0,)) for c in (GRID if free[2] else (0.0,)) for d in (GRID if free[3] else (0.0,))]
    for f in uf:
        te = np.nonzero(fold == f)[0]
        ea = np.nonzero((fold < f) & (T['h'] + T['hold'] <= int(folds[f][0])))[0]          # purge: only trades that had CLOSED before the fold starts
        if len(ea) < MIN_FIT_TRADES:
            chosen[f] = dict(params=(0.0, 0.0, 0.0, 0.0), n_fit=int(len(ea)), fitted=False)
            continue
        cuts_m, cuts_v = _tercile_cuts(T['margin'][ea]), _tercile_cuts(T['vol'][ea])
        Te = {k: (v[ea] if isinstance(v, np.ndarray) and len(v) == n else v) for k, v in T.items()}
        Re, Pe = R[ea], [paths[i] for i in ea]
        best, best_cal = None, -np.inf
        for prm in grids:
            ms = static_mult(T, ea, cuts_m, cuts_v, prm[0], prm[1], prm[2])
            c = calibrate(ms)
            we, _, _, _ = size_seq(Te, Re, Pe, c * ms, prm[3])
            ret, dd = XR.equity(Te['h'], Te['hold'], Re, RISK, weight=we)
            cal = ret / abs(dd) if dd < 0 else (ret * 1e6 if ret > 0 else 0.0)
            if cal > best_cal + 1e-12:
                best, best_cal = prm, cal
        ms_e = static_mult(T, ea, cuts_m, cuts_v, *best[:3])
        c = calibrate(ms_e)
        m_static[te] = c * static_mult(T, te, cuts_m, cuts_v, *best[:3])
        delta[te] = best[3]
        chosen[f] = dict(params=best, n_fit=int(len(ea)), fitted=True, c=round(float(c), 4), calmar=round(float(best_cal), 3))
    w, md, dd, clipped = size_seq(T, R, paths, m_static, delta)
    # ---- invariants (a violation fails the run)
    assert len(w) == n and np.all(w >= -1e-9) and np.all(w <= W_HI + 1e-9), 'RM1 invariant: per-trade risk range'
    h, hold = T['h'], T['hold']
    for i in range(n):
        open_w = sum(w[j] for j in range(i) if h[j] + hold[j] > h[i])
        if open_w + w[i] > OPEN_ROOM_W + 1e-9:
            raise AssertionError(f'RM1 invariant: total open risk {open_w + w[i]:.3f} x 0.35 % at trade {i}')
    for i in range(1, n):
        if dd[i] >= dd[i - 1] - 1e-12 and delta[i] == delta[i - 1] and md[i] > md[i - 1] + 1e-12:
            raise AssertionError('RM1 invariant: martingale (a deeper drawdown raised the multiplier)')
    return w, dict(chosen=chosen, room_clipped=int(clipped), below_floor=int((w < W_LO - 1e-9).sum()), m_d_mean=round(float(md.mean()), 4))


def eqstop_freq(b, w, span, lo_h, hi_h, grid0_ms, step_h=168, horizon_h=None):
    """Share of weekly starts whose MTM equity falls below 85 % of the start within `horizon_h` (the 15 % equity stop): the taken trades of the run from each start on (the taken
    set is NOT re-selected per start: an approximation, identical for every arm)."""
    import spot_report as SRp
    horizon_h = SRp.SIX_MONTHS_H if horizon_h is None else horizon_h
    tk = b['tk']
    h, hold, R = b['sig']['h'][tk], b['sim']['hold'][tk], b['sim']['R'][tk]
    paths = [b['sim']['path'][i] for i in tk]
    fired, tot, worst = 0, 0, []
    for s in range(int(lo_h), int(hi_h), step_h):
        m = (h >= s) & (h < s + horizon_h)
        if not m.any():
            continue
        ix = np.nonzero(m)[0]
        t0, cv = SRp.mtm_curves(h[ix], hold[ix], R[ix], [paths[i] for i in ix], (RISK,), None if w is None else w[ix])
        eq = cv[RISK]
        tot += 1
        fired += int(eq.min() < EQ_STOP_FLOOR)
        worst.append(float(eq.min()) - 1.0)
    return dict(starts=tot, fired=fired, share=round(fired / tot, 4) if tot else None, worst=round(min(worst) * 100, 1) if worst else None,
                median_min=round(float(np.median(worst)) * 100, 1) if worst else None)


# ------------------------------------------------------------------------------------------------ report-only blocks
def exposure_stats(b, w, r_btc_day, day0, n_days, grid0_ms, n0_daily=None):
    """Daily-return beta and correlation to BTC, correlation to N0, and the share of hours (with >= 1 open position) that have >= 3 open positions on one side."""
    tk = b['tk']
    h, hold, R, side = b['sig']['h'][tk], b['sim']['hold'][tk], b['sim']['R'][tk], b['sig']['side'][tk]
    ww = np.ones(len(R)) if w is None else w
    day = ((h + hold) // 24 - day0).astype(np.int64)
    ok = (day >= 0) & (day < n_days)
    daily = np.bincount(day[ok], weights=(RISK * ww * R)[ok], minlength=n_days)
    out = dict(beta=None, corr_btc=None, corr_n0=None)
    if r_btc_day is not None and daily.std() > 0 and r_btc_day.std() > 0:
        out['beta'] = round(float(np.cov(daily, r_btc_day)[0, 1] / r_btc_day.var(ddof=1)), 4)
        out['corr_btc'] = round(float(np.corrcoef(daily, r_btc_day)[0, 1]), 3)
    if n0_daily is not None and daily.std() > 0 and n0_daily.std() > 0:
        out['corr_n0'] = round(float(np.corrcoef(daily, n0_daily)[0, 1]), 3)
    t0, t1 = int(h.min()) + 1, int((h + hold).max())
    L, S = np.zeros(t1 - t0 + 2), np.zeros(t1 - t0 + 2)
    for hh, hd, sd in zip(h, hold, side):
        a, e = int(hh) + 1 - t0, int(hh + hd) - t0 + 1
        (L if sd == 1 else S)[a] += 1
        (L if sd == 1 else S)[e] -= 1
    L, S = np.cumsum(L)[:-1], np.cumsum(S)[:-1]
    busy = (L + S) > 0
    out['share_3_one_side'] = round(float(((np.maximum(L, S) >= ONE_SIDE) & busy).sum() / max(busy.sum(), 1)), 3)
    return out, daily


def no_futures_breakdown(sig, sim, fut, coins, tk_a0=None):
    """The 618-signal question (Ahmed 2026-12-06): every tier signal without a futures contract at its signal hour, split by WHY, with side, R, stop-gap share and top coins."""
    fv, fok = PS.fut_lookup(fut, coins, sig['cid'], sig['h'])
    R = sim['R']
    ok = np.isfinite(R)
    bad = ~fok & ok
    pres = fut['present']
    first = np.array([int(np.argmax(pres[c])) if pres[c].any() else -1 for c in coins])
    last = np.array([int(len(pres[c]) - 1 - np.argmax(pres[c][::-1])) if pres[c].any() else -1 for c in coins])
    cid, h = sig['cid'], sig['h']
    never = bad & (first[cid] < 0)
    before = bad & (first[cid] >= 0) & (h < first[cid])
    after = bad & (first[cid] >= 0) & (h > last[cid])
    gap = bad & ~never & ~before & ~after
    L = []
    for nm, m in (('all without a contract', bad), ('coin never has a futures contract', never), ('before the coin\'s first contract bar', before),
                  ('after the coin\'s last contract bar', after), ('inside the contract span (a missing bar)', gap)):
        if not m.any():
            L.append(f"  {nm}: n 0")
            continue
        r = R[m]
        sd = sig['side'][m]
        L.append(f"  {nm}: n {int(m.sum())}, mean R {r.mean():+.3f}, long {int((sd == 1).sum())} ({r[sd == 1].mean() if (sd == 1).any() else float('nan'):+.3f}) / "
                 f"short {int((sd == -1).sum())} ({r[sd == -1].mean() if (sd == -1).any() else float('nan'):+.3f}), R <= -0.95: {float((r <= -0.95).mean()) * 100:.0f} %, "
                 f"R < -1.2 (gapped through the stop): {float((r < -1.2).mean()) * 100:.0f} %, median hold {int(np.median(sim['hold'][m]))} h")
    if bad.any():
        cc, cn = np.unique(cid[bad], return_counts=True)
        top = np.argsort(-cn)[:10]
        L.append('  top coins: ' + ', '.join(f"{coins[int(cc[i])]} n {int(cn[i])} mean {R[bad & (cid == cc[i])].mean():+.2f}" for i in top))
    if tk_a0 is not None:
        t = np.asarray(tk_a0)
        m = ~fok[t]
        L.append(f"  A0 taken trades without a contract: {int(m.sum())} of {len(t)}, mean R {R[t][m].mean() if m.any() else float('nan'):+.3f} (the other {int((~m).sum())}: {R[t][~m].mean():+.3f})")
    return L


def edge_decomposition(b, m_series, r, grid0_ms, label):
    """The R of the taken trades split into the R-equivalent of the market's move over the hold (equal-weight universe, beta 1 and the coin's rolling 30-day beta, and BTC) and the
    rest (coin-specific). Descriptive: R is not linear in the price move (partial take-profits), so the parts are an attribution, not an identity."""
    tk = b['tk']
    sig, sim = b['sig'], b['sim']
    h, hold, side, cid = sig['h'][tk].astype(np.int64), sim['hold'][tk].astype(np.int64), sig['side'][tk].astype(np.int64), sig['cid'][tk].astype(np.int64)
    R = sim['R'][tk]
    dist = np.asarray(sig['risk'][tk], dtype=np.float64) / np.asarray(sig['e'][tk], dtype=np.float64)       # 1R as a fraction of the price
    cm = np.cumsum(np.r_[0.0, m_series])
    mk = cm[np.minimum(h + hold, len(m_series) - 1) + 1] - cm[h + 1]
    rm = side * mk / dist
    beta = np.ones(len(tk))
    for i in range(len(tk)):
        lo = max(h[i] - CORR_H + 1, 1)
        x, y = r[cid[i], lo:h[i] + 1].astype(np.float64), m_series[lo:h[i] + 1]
        v = np.isfinite(x)
        if v.sum() >= 240 and y[v].var() > 0:
            beta[i] = float(np.cov(x[v], y[v])[0, 1] / y[v].var(ddof=1))
    rb = beta * rm
    out = [f"EDGE DECOMPOSITION ({label}; n {len(R)} taken trades, mean R {R.mean():+.4f}): R-equivalent of the equal-weight universe's return over each trade's hold, in the trade's own direction"]
    for nm, rr in (('market, beta 1', rm), ('market, rolling 30-day beta', rb)):
        out.append(f"  {nm}: mean {rr.mean():+.4f} R ({rr.mean() / R.mean() * 100:.0f} % of the mean R), coin-specific remainder {(R - rr).mean():+.4f} R; "
                   f"long {rr[side == 1].mean() if (side == 1).any() else float('nan'):+.4f} / short {rr[side == -1].mean() if (side == -1).any() else float('nan'):+.4f}; "
                   f"corr(R, market part) {float(np.corrcoef(R, rr)[0, 1]) if rr.std() > 0 else float('nan'):+.3f}")
    out.append(f"  by side (mean R, market beta-1 part): long {R[side == 1].mean() if (side == 1).any() else float('nan'):+.4f} / {rm[side == 1].mean() if (side == 1).any() else float('nan'):+.4f}, "
               f"short {R[side == -1].mean() if (side == -1).any() else float('nan'):+.4f} / {rm[side == -1].mean() if (side == -1).any() else float('nan'):+.4f}; mean beta {beta.mean():.2f}")
    return out


# ------------------------------------------------------------------------------------------------ the run
S1_ARMS = ('N1', 'N2', 'N3')


def _summ(b, w=None):
    tk = b['tk']
    if not len(tk):
        return None
    h, hold, R = b['sig']['h'][tk], b['sim']['hold'][tk], b['sim']['R'][tk]
    ret, dd = XR.equity(h, hold, R, RISK, weight=w)
    return dict(n=int(len(tk)), mean=float(R.mean()), ret=float(ret), dd=float(dd), calmar=float(ret / abs(dd)) if dd < 0 else float('inf'))


def _div(b0, b1):
    """DIVERSIFIER (report level): N0 + the arm each at half of the 0.35 % risk vs N0 alone: the combined book's Calmar (realised equity)."""
    a, c = _tk_arrays(b0), _tk_arrays(b1)
    h = np.r_[a['h'], c['h']]
    hold = np.r_[a['hold'], c['hold']]
    R = np.r_[a['R'], c['R']]
    ret, dd = XR.equity(h, hold, R, RISK, weight=np.full(len(R), 0.5))
    ret0, dd0 = XR.equity(a['h'], a['hold'], a['R'], RISK)
    cc = ret / abs(dd) if dd < 0 else float('inf')
    c0 = ret0 / abs(dd0) if dd0 < 0 else float('inf')
    return dict(calmar=cc, calmar_n0=c0, better=bool(cc > c0))


def run_s1rm1(D, raw, grid0_ms, folds, cfg, tier_usd, stress, wf_fn, halves, fut, n_windows=N_WINDOWS, step_h=None, expect=F0_EXPECT, seeds=ROB_SEEDS, log=print):
    """wf_fn(shift_h, seed, keep, s_gate) -> (signals with score_abs, folds_k) (seed None = the recipe's seed 7). fut = the P-series futures dict (required: F0 is the control).
    Returns (results, text lines). Raises S1Stop on a failed integrity check."""
    import spot_report as SRp
    if fut is None:
        raise S1Stop('S1RM1: the futures listing / volume is not available, so the control F0 cannot be built')
    step_h = SRp.STAB_STEP_H if step_h is None else step_h
    span_h = int(folds[-1][1] - folds[0][0])
    coins = D['coins']
    n_rows = len(D['hidx'])
    n_h = int(D['hidx'].max()) + 1
    t_start = time.time()
    r = grid_returns(raw, coins, grid0_ms, n_h)
    m_series = market_series(r)
    bi = coins.index('BTCUSDT') if 'BTCUSDT' in coins else None
    btc_r = None if bi is None else np.nan_to_num(r[bi].astype(np.float64), nan=0.0)
    n_days = n_h // 24 + 1
    r_btc_day = None if btc_r is None else np.bincount(np.arange(n_h) // 24, weights=btc_r, minlength=n_days)
    L = [f"S1 + RM1 ON PIT (pre-registered, research/PREREG_DRAFT_S1_MARKET_NEUTRAL.md and PREREG_DRAFT_RM1_RISK.md, FROZEN v2 2026-12-06; report only): commit {os.getenv('RAILWAY_GIT_COMMIT_SHA', 'local')[:12]}, "
         f"input hash {S0.input_hash(D)}, {n_rows} rows, {len(coins)} coins, {len(folds)} folds; every arm and control = the FUTURES-LISTED book F0 (CURRENT, cap 5, one per coin, c2 off, decision risk "
         f"{RISK * 100:g} %); {n_windows} paired refit windows + seeds {', '.join(str(x) for x in seeds)} on window 0; STRESS = {stress:g} R per stop-loss exit; lb95 = mean - 1.96 day-block SE."]

    def build(k, seed, full):
        t0 = time.time()
        keep = {c: np.full(n_rows, np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
        sg = {}
        tr, fk = wf_fn(k * step_h, seed, keep, sg)
        books, summ, extra = {}, {}, {}
        sims = {a: PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
        for a in sims:
            sA, mA = sims[a]
            sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
            books[('A0', a)] = PS.variant(sA, mA, score=sA['score_abs'])
            n0 = PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
            books[('N0', a)] = n0
            ok = np.nonzero(np.isfinite(n0['sim']['R']))[0]
            tk1 = ok[net_cap_portfolio(n0['sig']['h'][ok], n0['sig']['cid'][ok], n0['sim']['hold'][ok], n0['sig']['score'][ok], n0['sig']['side'][ok])]
            books[('N1', a)] = dict(sig=n0['sig'], sim=n0['sim'], tk=tk1)
        if full:
            extra['nofut'] = no_futures_breakdown(sims['base'][0], sims['base'][1], fut, coins, books[('A0', 'base')]['tk'])
        # ---- S1 legs from the walk-forward's per-row predictions (nothing is refit)
        rows = eligible(D, keep, fut, tier_usd)
        g = gate_rows(D['hidx'][rows], fk, sg)
        fin = np.isfinite(g)
        rows, g = rows[fin], g[fin]
        hh, cidr, vol = D['hidx'][rows], D['cid'][rows], np.asarray(D['V'][rows], dtype=np.float64)
        s = score_s(keep, rows)
        sel = select_pairs(hh, s, g)
        extra['n_pairs'] = {K: int((sel['j'] < K).sum()) for K in GATE_KS}
        legs = legs_tr(sel, cidr, vol) if len(sel['h']) else None
        empty = dict(sig=dict(h=np.zeros(0, np.int64)), sim=dict(R=np.zeros(0), hold=np.zeros(0, np.int64), path=[]), tk=np.zeros(0, np.int64))
        for a, slip in (('base', 0.0), ('stress', stress)):
            if legs is None:
                books[('N2', a)] = books[('N3', a)] = empty
                continue
            sigL, simL = PS.simulate(coins, legs, raw, grid0_ms, tier_usd, slip)
            if a == 'base' and full:
                extra['legs_base'] = (sigL, simL)
            fin_leg = np.isfinite(simL['R'])
            pair_ok = np.bincount(sigL['pid'], weights=fin_leg.astype(float), minlength=int(sigL['pid'].max()) + 1) == 2
            for arm, kmax in (('N2', 1), ('N3', 2)):
                m = pair_ok[sigL['pid']] & (sigL['j'] < kmax)
                bk = sub_book(sigL, simL, m)
                tkm = np.nonzero(pair_portfolio(bk['sig']['h'], bk['sig']['cid'], bk['sim']['hold'], bk['sig']['pid'], bk['sig']['strength']))[0]
                books[(arm, a)] = dict(sig=bk['sig'], sim=bk['sim'], tk=tkm)
        # ---- RM1 on the control's taken trades (weights from the unstressed book, applied to both)
        T = trade_table(books[('N0', 'base')], r, btc_r, fk)
        tkb = T['tk']
        R_b = books[('N0', 'base')]['sim']['R'][tkb]
        P_b = [books[('N0', 'base')]['sim']['path'][i] for i in tkb]
        w, info = fit_and_size(T, R_b, P_b, fk)
        if not np.array_equal(books[('N0', 'stress')]['tk'], books[('N0', 'base')]['tk']):
            raise S1Stop('RM1: the stressed control took a different set of trades than the unstressed one (the weights are shared)')
        wbk = np.empty(len(w))
        wbk[T['o']] = w                                              # weights in the BOOK's tk order
        w_rm = dict(RM1=wbk, K0=np.full(len(w), float(w.mean())))
        if full:
            abl = {}
            for nm, fr in (('alpha confidence', (1, 0, 0, 0)), ('beta concentration', (0, 1, 0, 0)), ('gamma regime', (0, 0, 1, 0)), ('delta drawdown state', (0, 0, 0, 1))):
                wa, _ia = fit_and_size(T, R_b, P_b, fk, free=tuple(bool(x) for x in fr))
                ret, dd = XR.equity(T['h'], T['hold'], R_b, RISK, weight=wa)
                kr, kd = XR.equity(T['h'], T['hold'], R_b, RISK, weight=np.full(len(wa), wa.mean()))
                abl[nm] = dict(ret=ret, dd=dd, flat_ret=kr, flat_dd=kd, mean_risk=float(wa.mean() * RISK * 100))
            extra['ablations'] = abl
        for a in ('base', 'stress'):
            for arm in ('A0', 'N0', 'N1', 'N2', 'N3'):
                summ[(arm, a)] = _summ(books[(arm, a)])
            summ[('K0', a)] = _summ(books[('N0', a)], w_rm['K0'])
            summ[('RM1', a)] = _summ(books[('N0', a)], w_rm['RM1'])
        for arm in S1_ARMS:
            if len(books[(arm, 'base')]['tk']):
                summ[(f'div_{arm}', 'base')] = _div(books[('N0', 'base')], books[(arm, 'base')])
        out = dict(summ=summ, rm=info, extra=extra, seconds=int(time.time() - t0))
        if full:
            out.update(books=books, w=w_rm, T=T, fk=fk, keep=keep, rows=rows, s=s)
        return out

    win, ctx0 = [], None
    for k in range(n_windows):
        c = build(k, None, k == 0)
        if k == 0:
            ctx0 = c
            n0 = c['summ'][('N0', 'base')]
            if expect:
                ok0 = abs(n0['n'] - expect['n']) <= expect['n_tol'] and abs(n0['mean'] - expect['mean']) <= expect['mean_tol']
                L.append(f"INTEGRITY S1-0 (the control reproduces F0 of the P-series: n {expect['n']} +-{expect['n_tol']}, mean R {expect['mean']:+.4f} +-{expect['mean_tol']}): n {n0['n']}, "
                         f"mean R {n0['mean']:+.4f} -> {'OK' if ok0 else 'FAILED'}")
                if not ok0:
                    raise S1Stop('\n'.join(L))
            else:
                L.append('INTEGRITY S1-0: SKIPPED (tests only)')
            same = bool(np.array_equal(np.sort(c['books'][('N0', 'base')]['tk']), np.sort(c['T']['tk'])))
            L.append(f"INTEGRITY RM1-0 (RM1 sizes the control's own taken trades: identical entries and exits, only the weights differ): {len(c['T']['tk'])} trades -> {'OK' if same else 'FAILED'}")
            if not same:
                raise S1Stop('\n'.join(L))
        win.append(dict(k=k, summ=c['summ'], seconds=c['seconds']))
        log(f"  S1/RM1 window {k + 1}/{n_windows} (shift {k * step_h / 24.0:g} d): N0 {c['summ'][('N0', 'base')]['mean']:+.4f} | RM1 dd {c['summ'][('RM1', 'base')]['dd']:+.3f} "
            f"vs K0 {c['summ'][('K0', 'base')]['dd']:+.3f} | {c['seconds']} s")
        if k:
            del c
    rob = {}
    for sd in seeds:                                                # the multi-seed check on window 0 (report only)
        try:
            c = build(0, sd, False)
            rob[sd] = dict(summ=c['summ'])
            log(f"  S1/RM1 seed {sd} window 0: N0 {c['summ'][('N0', 'base')]['mean']:+.4f} | {c['seconds']} s")
            del c
        except Exception as e:  # noqa: BLE001
            rob[sd] = dict(error=f'{e.__class__.__name__}: {str(e)[:160]}')
    return _report(L, ctx0, win, rob, D, grid0_ms, folds, halves, span_h, stress, r, m_series, r_btc_day, n_days, coins, seeds, n_windows, t_start)


def _report(L, ctx0, win, rob, D, grid0_ms, folds, halves, span_h, stress, r, m_series, r_btc_day, n_days, coins, seeds, n_windows, t_start):
    import pit_universe as PU
    import spot_report as SRp
    books, T = ctx0['books'], ctx0['T']
    res = dict(stress=float(stress), halves=list(halves))
    stats = {}
    for a in ('base', 'stress'):
        for arm in ('A0', 'N0', 'N1', 'N2', 'N3'):
            stats[(arm, a)] = book_stats(books[(arm, a)], grid0_ms, span_h, halves)
        for arm in ('K0', 'RM1'):
            stats[(arm, a)] = book_stats(books[('N0', a)], grid0_ms, span_h, halves, ctx0['w'][arm])
    # ---- stage F
    keep, rows, s = ctx0['keep'], ctx0['rows'], ctx0['s']
    F = {}
    L.append(f"STAGE F (feasibility, S1 section 3): cohorts of >= {MIN_COHORT} futures-listed tier coins per hour; s = (p_L - thr_L) - (p_S - thr_S); gate g = the fold's TRAIN-row q95 of |s|; "
             f"pairs with BOTH legs passing: K=1 {ctx0['extra']['n_pairs'][1]}, K=2 {ctx0['extra']['n_pairs'][2]}")
    if 'legs_base' in ctx0['extra']:
        sigL, simL = ctx0['extra']['legs_base']
        fin = np.isfinite(simL['R'])
        pid = sigL['pid']
        n_p = int(pid.max()) + 1
        okp = np.bincount(pid, weights=fin.astype(float), minlength=n_p) == 2
        val = np.bincount(pid, weights=np.where(fin, simL['R'], 0.0), minlength=n_p) / 2.0
        hp = np.zeros(n_p, np.int64)
        hp[pid] = sigL['h']
        jp = np.zeros(n_p, np.int64)
        jp[pid] = sigL['j']
        for K in GATE_KS:
            m = okp & (jp < K)
            if not m.any():
                F[K] = dict(n=0, passed=False)
                L.append(f'  F2 K={K}: no qualifying pair')
                continue
            day, half = S0._day_half(hp[m], grid0_ms)
            st = PU.arm_stats(val[m], day, half, halves)
            t = st['mean_R'] / st['se_day'] if st['se_day'] else None
            need = XR._need_pos(len(halves))
            pas = bool(st['mean_R'] > 0 and t is not None and t >= 2 and st['halves_pos'] >= need)
            F[K] = dict(n=int(m.sum()), mean=st['mean_R'], se=st['se_day'], t=None if t is None else round(float(t), 2), halves_pos=st['halves_pos'], passed=pas)
            L.append(f"  F2 K={K}: {int(m.sum())} qualifying pairs, mean NET R per leg {st['mean_R']:+.4f}, day-block SE {st['se_day']:.4f}, t {None if t is None else round(float(t), 2)}, "
                     f"half-years + {st['halves_pos']}/{st['halves_n']} -> {'PASS' if pas else 'no'}")
    hh = D['hidx'][rows]
    lab = (D['RL'][rows] - D['RS'][rows]).astype(np.float64)
    order = np.argsort(hh, kind='stable')
    hs = hh[order]
    cut = np.flatnonzero(np.r_[True, hs[1:] != hs[:-1]]) if len(hs) else np.zeros(0, np.int64)
    ends = np.r_[cut[1:], len(hs)] if len(hs) else np.zeros(0, np.int64)
    ic, dys = [], []
    for a_, b_ in zip(cut, ends):
        ix = order[a_:b_]
        ix = ix[np.isfinite(lab[ix])]
        if len(ix) >= MIN_COHORT:
            v = PS.spearman(s[ix], lab[ix])
            if v is not None:
                ic.append(v)
                dys.append(int(hs[a_]) // 24)
    if len(ic) > 2:
        icv, dd_ = np.asarray(ic), np.asarray(dys)
        dm = np.array([icv[dd_ == d].mean() for d in np.unique(dd_)])
        L.append(f"  F1 within-hour rank IC of s vs the label R of a long minus a short on the same coin (report): mean {icv.mean():+.4f} over {len(icv)} hours, day-block t "
                 f"{dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))):+.2f} (the R0-style 24 h excess-return IC is not computed in this version)")
    f_pass = any(F.get(K, {}).get('passed') for K in GATE_KS)
    L.append(f"  STAGE F: {'PASSED (K counts 2 trials)' if f_pass else 'NOT PASSED -> S1 = STOP (NEEDS DECISION); the trading arms N1 / N2 / N3 are NOT READ'}")
    res['stage_f'] = {str(K): v for K, v in F.items()}
    res['stage_f_pass'] = bool(f_pass)
    for a in ('base', 'stress'):
        L.append(f'-- {"unstressed" if a == "base" else "STRESS " + format(stress, "g") + " R"} --')
        for arm, nm in (('A0', 'A0 unrestricted S0 (reference only)'), ('N0', 'N0 = F0 control (futures-listed S0)'), ('N1', 'N1 net-exposure cap'), ('N2', 'N2 hourly pair K=1'),
                        ('N3', 'N3 hourly pairs K=2'), ('K0', "K0 flat at RM1's realised mean risk"), ('RM1', 'RM1 four-component sizing')):
            s_ = stats[(arm, a)]
            if arm in S1_ARMS and not f_pass:
                L.append(f'  {nm}: NOT READ (stage F not passed)')
                continue
            if s_ is None:
                L.append(f'  {nm}: no trade')
                continue
            L.append(PS._fmt_stats(nm, s_) + (f"; realised mean risk {s_['w_mean'] * RISK * 100:.3f} %" if s_.get('w_mean') is not None else ''))

    def wins(arm, a, key):
        out = []
        for w_ in win:
            x, c = w_['summ'].get((arm, a)), w_['summ'].get(('K0' if arm == 'RM1' else 'N0', a))
            out.append(None if x is None or c is None else (x[key] - c[key]))
        return out

    def hr_of(b, w=None):
        tk = b['tk']
        return half_returns(b['sig']['h'][tk], b['sim']['hold'][tk], b['sim']['R'][tk], w, grid0_ms, halves)

    comps, boots = {}, {}
    if f_pass:
        for arm in S1_ARMS:
            if stats[(arm, 'base')] is None:
                continue
            for a in ('base', 'stress'):
                dd, rt = boot_equity(_tk_arrays(books[(arm, a)]), _tk_arrays(books[('N0', a)]), span_h)
                boots[(arm, a)] = (S0.paired_block_boot(books[(arm, a)], books[('N0', a)], span_h, seed=BOOT_SEED), boot_summary(dd, rt))
    keys = [(arm, kind) for arm in S1_ARMS for kind in ('imp', 'rr')]
    holm = {}
    for a in ('base', 'stress'):
        pv = []
        for arm, kind in keys:
            b = boots.get((arm, a))
            pv.append(1.0 if b is None else ((b[0]['p'] if b[0]['p'] is not None else 1.0) if kind == 'imp' else b[1]['p_dd']))
        holm[a] = dict(zip(keys, XR.holm(pv)[0]))
    for arm in S1_ARMS:
        if not f_pass:
            comps[arm] = dict(improvement='NOT READ (stage F)', risk_reduction='NOT READ (stage F)')
            continue
        if (arm, 'base') not in boots:
            comps[arm] = dict(improvement='NO TRADE', risk_reduction='NO TRADE')
            L.append(f'== {arm} vs N0: no trade ==')
            continue
        ci, cr = {}, {}
        L.append(f'== {arm} vs N0 (own portfolio) ==')
        for a in ('base', 'stress'):
            sa, sc = stats[(arm, a)], stats[('N0', a)]
            bt, bs = boots[(arm, a)]
            wd = wins(arm, a, 'mean')
            ci[a], _ = PS.crit_imp(sa, sc, bt, float(holm[a][(arm, 'imp')]), halves, [None if d is None else round(d, 4) for d in wd])
            cr[a], _ = crit_rr('s1', sa, sc, bs, hr_of(books[(arm, a)]), hr_of(books[('N0', a)]), wins(arm, a, 'dd'), halves)
            L.append(f"  {a}: mean R diff {bt['diff']} (paired 7-day-block SE {bt['se']}, t {bt['t']}, 95 % [{bt['lo95']} .. {bt['hi95']}]), Holm p IMPROVEMENT {float(holm[a][(arm, 'imp')]):.4f}; "
                     f"maxDD diff (realised equity) bootstrap median {bs['dd_median']:+.4f}, 5 % quantile {bs['dd_q05']:+.4f}, Holm p RISK REDUCTION {float(holm[a][(arm, 'rr')]):.4f}")
            L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in ci[a].items()))
            L.append('    RISK REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cr[a].items()))
        wd0 = [d for d in wins(arm, 'base', 'mean') if d is not None]
        bt0 = boots[(arm, 'base')][0]
        if wd0:
            L.append(f"    windows (arm - N0 mean R): {' '.join(f'{d:+.4f}' for d in wd0)}; refit spread min {min(wd0):+.4f} / median {float(np.median(wd0)):+.4f} / max {max(wd0):+.4f}"
                     + (' -> NOT distinguishable from refit noise' if bt0['diff'] is not None and abs(bt0['diff']) < max(wd0) - min(wd0) else ''))
        v_imp = PS.verdict('imp', ci['base'], ci['stress'], bt0)
        v_rr = _pass(cr['base'], cr['stress'])
        div = [w_['summ'].get((f'div_{arm}', 'base')) for w_ in win]
        div_n = sum(1 for d in div if d and d['better'])
        L.append(f"  VERDICT {arm} IMPROVEMENT: {v_imp} | RISK REDUCTION: {v_rr} | DIVERSIFIER (report only, not a promotion): Calmar of N0 + {arm} at half risk each above N0 alone in "
                 f"{div_n} of {len(win)} windows (main run: {'yes' if div[0] and div[0]['better'] else 'no'})")
        comps[arm] = dict(improvement=v_imp, risk_reduction=v_rr, diversifier_windows=div_n)
    res['s1'] = comps
    # ---- RM1
    L.append('== RM1 (four-component sizing at equal REALISED mean risk) vs K0 (flat at that mean) ==')
    ch = ctx0['rm']['chosen']
    L.append('  parameters per fold, chosen on the earlier folds only (alpha confidence, beta concentration, gamma regime, delta drawdown state; flat until 300 earlier trades): '
             + '; '.join(f"fold {f}: {c['params'] if c['fitted'] else 'flat'} (n_fit {c['n_fit']})" for f, c in sorted(ch.items())))
    wR = ctx0['w']['RM1']
    L.append(f"  realised mean risk RM1 {float(wR.mean()) * RISK * 100:.3f} % (K0 flat at the same); multiplier min {wR.min():.2f} / q25 {np.quantile(wR, 0.25):.2f} / median {np.median(wR):.2f} / "
             f"q75 {np.quantile(wR, 0.75):.2f} / max {wR.max():.2f}; sized down by the 1.75 % room: {ctx0['rm']['room_clipped']} trades (below the 0.25 % floor because of it: {ctx0['rm']['below_floor']}); "
             f"mean drawdown-state multiplier {ctx0['rm']['m_d_mean']}")
    bootrm, crr, cim, pv_rm = {}, {}, {}, {}
    for a in ('base', 'stress'):
        Rt = books[('N0', a)]['sim']['R'][T['tk']]
        wt = ctx0['w']['RM1'][T['o']]                                # weights in T's (time) order
        dd, rt = boot_equity(dict(h=T['h'], hold=T['hold'], R=Rt, w=wt), dict(h=T['h'], hold=T['hold'], R=Rt, w=np.full(len(wt), float(wt.mean()))), span_h)
        bootrm[a] = boot_summary(dd, rt)
        pv_rm[a] = [bootrm[a]['p_dd'], bootrm[a]['p_ret']]
    holm_rm = {a: XR.holm(pv_rm[a])[0] for a in pv_rm}
    for a in ('base', 'stress'):
        sa, sc = stats[('RM1', a)], stats[('K0', a)]
        Rt = books[('N0', a)]['sim']['R'][T['tk']]
        wt = ctx0['w']['RM1'][T['o']]
        ha = half_returns(T['h'], T['hold'], Rt, wt, grid0_ms, halves)
        hc = half_returns(T['h'], T['hold'], Rt, np.full(len(wt), float(wt.mean())), grid0_ms, halves)
        crr[a], _ = crit_rr('rm1', sa, sc, bootrm[a], ha, hc, wins('RM1', a, 'dd'), halves)
        cim[a], _ = crit_imp_rm1(sa, sc, ha, hc, wins('RM1', a, 'ret'), halves)
        ca, cc = sa['cells'][CELL], sc['cells'][CELL]
        L.append(f"  {a}: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %, "
                 f"Calmar {calmar(ca['return_pct'], ca['maxdd_mtm_pct']):.2f} vs {calmar(cc['return_pct'], cc['maxdd_mtm_pct']):.2f}; bootstrap maxDD diff median {bootrm[a]['dd_median']:+.4f}, "
                 f"5 % quantile {bootrm[a]['dd_q05']:+.4f}, return diff median {bootrm[a]['ret_median']:+.4f}; Holm p RISK REDUCTION {float(holm_rm[a][0]):.4f}, IMPROVEMENT {float(holm_rm[a][1]):.4f}")
        L.append('    RISK REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crr[a].items()))
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cim[a].items()))
    wd_ = [d for d in wins('RM1', 'base', 'dd') if d is not None]
    wr_ = [d for d in wins('RM1', 'base', 'ret') if d is not None]
    L.append(f"    windows (RM1 - K0, realised equity; maxDD: positive = shallower): maxDD {' '.join(f'{d:+.4f}' for d in wd_)}; return {' '.join(f'{d:+.3f}' for d in wr_)}")
    v_rr = _pass(crr['base'], crr['stress'])
    v_im = _pass(cim['base'], cim['stress'])
    L.append(f'  VERDICT RM1 RISK REDUCTION (primary): {v_rr} | IMPROVEMENT (secondary): {v_im}')
    res['rm1'] = dict(risk_reduction=v_rr, improvement=v_im, boot=bootrm, chosen={str(f): c for f, c in ch.items()})
    if 'ablations' in ctx0['extra']:
        L.append('  ablations (report only; each alone, chosen the same way, vs its own flat control at its realised mean risk):')
        for nm, x in ctx0['extra']['ablations'].items():
            L.append(f"    {nm}: return {x['ret'] * 100:+.1f} % / maxDD {x['dd'] * 100:.1f} % (realised equity) vs flat {x['flat_ret'] * 100:+.1f} % / {x['flat_dd'] * 100:.1f} %, mean risk {x['mean_risk']:.3f} %")
    # ---- exposure and the equity stop
    lo_h, hi_h = int(folds[0][0]), int(folds[-1][1])
    L.append("EXPOSURE AND EQUITY STOP (report only; the equity stop uses the run's taken trades from each weekly start, not re-selected per start):")
    n0d = None
    for arm in ('N0', 'N1', 'N2', 'N3', 'K0', 'RM1'):
        b0 = books[('N0', 'base')] if arm in ('K0', 'RM1') else books[(arm, 'base')]
        if not len(b0['tk']) or (arm in S1_ARMS and not f_pass):
            continue
        w_ = ctx0['w'][arm] if arm in ('K0', 'RM1') else None
        ex, daily = exposure_stats(b0, w_, r_btc_day, 0, n_days, grid0_ms, n0d)
        if arm == 'N0':
            n0d = daily
        eqs = {a: eqstop_freq(books[('N0', a)] if arm in ('K0', 'RM1') else books[(arm, a)], w_, span_h, lo_h, max(lo_h + 1, hi_h - SRp.SIX_MONTHS_H), grid0_ms) for a in ('base', 'stress')}
        L.append(f"  {arm}: daily beta to BTC {ex['beta']}, corr to BTC {ex['corr_btc']}, corr to N0 {ex['corr_n0']}, hours with >= {ONE_SIDE} positions on one side {ex['share_3_one_side']}; equity stop "
                 f"(< 85 % within 6 months) from {eqs['base']['fired']} of {eqs['base']['starts']} weekly starts unstressed / {eqs['stress']['fired']} of {eqs['stress']['starts']} stressed; "
                 f"worst min equity {eqs['base']['worst']} % / {eqs['stress']['worst']} %")
        res.setdefault('exposure', {})[arm] = dict(ex=ex, eqstop=eqs)
    # ---- report-only blocks
    L.append('NO-FUTURES SIGNALS (the 618 question; every tier signal of window 0 without a futures contract at its signal hour):')
    L += ctx0['extra'].get('nofut', ['  not available'])
    L += edge_decomposition(books[('N0', 'base')], m_series, r, grid0_ms, 'N0 = F0, window 0, unstressed')
    L.append(f'MULTI-SEED CHECK (report only; Ahmed 2026-12-06: seed noise is as large as the effects; window 0 refit with each seed; the verdicts above are seed 7 x {n_windows} windows):')
    for sd, x in [(7, dict(summ=win[0]['summ']))] + list(rob.items()):
        if 'error' in x:
            L.append(f"  seed {sd}: NOT AVAILABLE ({x['error']})")
            continue
        sm = x['summ']
        parts = [f"N0 mean R {sm[('N0', 'base')]['mean']:+.4f} (n {sm[('N0', 'base')]['n']}, maxDD {sm[('N0', 'base')]['dd'] * 100:.1f} %)"]
        for arm in (S1_ARMS if f_pass else ()):
            if sm.get((arm, 'base')):
                parts.append(f"{arm} - N0 {sm[(arm, 'base')]['mean'] - sm[('N0', 'base')]['mean']:+.4f} R / maxDD {(sm[(arm, 'base')]['dd'] - sm[('N0', 'base')]['dd']) * 100:+.1f} pts")
        parts.append(f"RM1 - K0 maxDD {(sm[('RM1', 'base')]['dd'] - sm[('K0', 'base')]['dd']) * 100:+.1f} pts, return {(sm[('RM1', 'base')]['ret'] - sm[('K0', 'base')]['ret']) * 100:+.1f} pts")
        L.append(f'  seed {sd}: ' + '; '.join(parts))
    L.append('S1RM1 VERDICTS: ' + ' | '.join(f"{arm} IMPROVEMENT {v['improvement'].split(' (')[0]} / RISK REDUCTION {v['risk_reduction'].split(' (')[0]}" for arm, v in comps.items())
             + f" | RM1 RISK REDUCTION {v_rr.split(' (')[0]} / IMPROVEMENT {v_im.split(' (')[0]}")
    res['windows'] = [dict(k=w_['k'], seconds=w_['seconds']) for w_ in win]
    res['seconds'] = int(time.time() - t_start)
    return res, L
