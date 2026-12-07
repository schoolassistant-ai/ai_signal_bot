"""Lab step 4 (REPORT ONLY, research): the exit-model study (X1 learned reviewer + the hand rules H1-H3, report-only) and I-001 (concentration-only sizing) on the PIT universe
WITH the research-universe exclusion (RESULTS_S1RM1_PIT ADDENDUM 2026-12-07). Pre-registered in research/PREREG_DRAFT_EXIT_MODEL.md (v1.2 FROZEN 2026-12-07) and
research/PREREG_DRAFT_I001_CONCENTRATION_SIZING.md. Driven by monthly_job._lab4 (MONTHLY_EXITMODEL / MONTHLY_I001, default off). Never trades, never touches an account.

Exit rules may only CLOSE a trade earlier (at the next bar's open, one extra taker side); the SL is never moved. Same entries as the control F0x (a freed slot is not refilled in
the verdict; 'slot refilled' is report-only). Stress (Q4): an early exit pays the same STRESS R as a stop exit."""
import os
import time

import numpy as np

import exit_research as XR
import features as F
import pseries_research as PS
import rmodel_research as RM
import s0l_research as S0
import s1rm1_research as S1

HOUR_MS = 3_600_000
LEGS = XR.PLANS['CURRENT']
X_PARAMS = dict(objective='regression', learning_rate=0.03, num_leaves=7, min_data_in_leaf=500, feature_fraction=1.0, bagging_fraction=1.0, bagging_freq=0, verbose=-1, seed=7)
X_ROUNDS = 150
FIRE_RATE = 0.10
X_MIN_TRADES = 300                                                  # a fold's reviewer needs >= 300 CLOSED earlier trades (RM1's rule); fewer = no reviewer = the control
SEEDS = (7, 11, 13)
H2_W, H2_K = 3, 3.0                                                 # b5 of T2.1
H3_MIN_H, H3_BAND, H3_STALL = 24, 0.25, 12
IC_MIN, T_MIN, FE2_V, FE2_GAP = 0.05, 2.0, -0.05, 0.05
SHUF_TOL = 0.02
FEATS = ('m', 'mtm', 'mfe', 'dist_sl', 'dist_tp', 'tp1_banked', 'own_margin', 'opp_margin', 'd_own', 'btc_ag1', 'btc_ag3', 'btc_ag12', 'univ_own', 'btc_ret24', 'univ_ret24',
         'since_high', 'abs_d12', 'cx')


class LabStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ the trade simulator with an exit rule (exit_research.simulate + the Q4 stress)
def simulate_x(o, h, l, c, i, atr_i, side, rule=None, slip=0.0, legs=LEGS, cost=XR.COST, extra=XR.EXTRA, maxb=XR.MAXB):
    """exit_research.simulate (same arithmetic, same order) with the stress of an EARLY exit: a rule exit pays `slip` R on the closed fraction, like a stop exit (PREREG exit v1.2
    section 9.3, Q4). With rule=None it is the control's plan. Returns dict(R, hold, ehold, fired, exit_now, path)."""
    s = 1 if side > 0 else -1
    e = float(o[i + 1])
    atr_i = float(atr_i)
    risk = XR.SL_ATR * atr_i
    sl = e - s * risk
    tps = [e + s * m * atr_i for _, m in legs]
    fr = [f for f, _ in legs]
    done = [False] * len(legs)
    rem, banked = 1.0, 0.0
    exit_now, path = [], []
    fired = False
    hold = 0

    def leg_net(f, ex, extra_side=False):
        return f * (s * (ex - e) - cost * (e + ex) - (extra * ex if extra_side else 0.0)) / risk

    for m in range(1, maxb + 1):
        j = i + m
        hold = m
        if (l[j] <= sl) if s == 1 else (h[j] >= sl):
            ex = min(o[j], sl) if s == 1 else max(o[j], sl)
            banked += leg_net(rem, ex) - slip * rem
            rem = 0.0
            path.append(banked)
            break
        for k in range(len(legs)):
            if not done[k] and ((h[j] >= tps[k]) if s == 1 else (l[j] <= tps[k])):
                ex = max(o[j], tps[k]) if s == 1 else min(o[j], tps[k])
                banked += leg_net(fr[k], ex)
                rem -= fr[k]
                done[k] = True
        if rem <= 1e-12:
            rem = 0.0
            path.append(banked)
            break
        if m >= maxb:
            banked += leg_net(rem, c[j])
            rem = 0.0
            path.append(banked)
            break
        path.append(banked + leg_net(rem, c[j]))
        x = float(o[j + 1])
        exit_now.append(banked + leg_net(rem, x, extra_side=True))
        if rule is not None and rule(m):
            banked += leg_net(rem, x, extra_side=True) - slip * rem
            rem = 0.0
            fired = True
            path.append(banked)
            break
    return dict(R=float(banked), hold=int(hold), ehold=int(hold) + (1 if fired else 0), fired=fired, exit_now=exit_now, path=path)


# ------------------------------------------------------------------------------------------------ context shared by every window
def context(D, raw, grid0_ms, n_h):
    coins = D['coins']
    r = S1.grid_returns(raw, coins, grid0_ms, n_h)
    mser = S1.market_series(r).astype(np.float64)
    cum_u = np.r_[0.0, np.cumsum(mser)]                              # cum_u[t + 1] = sum of the market return of hours 0..t
    bi = coins.index('BTCUSDT')
    btc_r = np.nan_to_num(r[bi].astype(np.float64), nan=0.0)
    cum_b = np.r_[0.0, np.cumsum(btc_r)]
    a = raw['BTCUSDT']
    hh = (np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS
    atr = F.rma(F.tr(a[:, 2].astype(np.float64), a[:, 3].astype(np.float64), a[:, 4].astype(np.float64)), 14)
    bc, ba = np.full(n_h, np.nan), np.full(n_h, np.nan)
    ok = (hh >= 0) & (hh < n_h)
    bc[hh[ok]], ba[hh[ok]] = a[ok, 4], atr[ok]
    cols = RM.market_columns(D)
    hs, Xh, _bad = RM.hourly_table(D, cols, n_h)
    mk = np.full((n_h, len(cols)), np.nan, np.float32)
    mk[hs] = Xh
    rowmat = np.full((len(coins), n_h), -1, np.int64)
    rowmat[np.asarray(D['cid'], dtype=np.int64), np.asarray(D['hidx'], dtype=np.int64)] = np.arange(len(D['hidx']))
    names = [D['feats'][j] for j in cols] if D.get('feats') else [f'mkt{j}' for j in cols]
    return dict(r=r, btc_r=btc_r, cum_u=cum_u, cum_b=cum_b, btc_c=bc, btc_atr=ba, mk=mk, mk_names=names, rowmat=rowmat, n_h=n_h, coins=coins)


def _sum_win(cum, t, w):
    lo = np.maximum(t - w + 1, 0)
    return cum[t + 1] - cum[lo]


# ------------------------------------------------------------------------------------------------ the review rows of one signal (every hour the control's trade is still open)
def review_rows(ctx, keep, hsig, cid, side, ctl, bars, legs=LEGS):
    """Features (len(exit_now) x FEATS + market columns) of one signal's review hours m = 1..M (M = the reviews the control plan offers). Everything at review m uses bars <= the
    close of bar i+m (hour hsig + m) and the walk-forward's OUT-OF-SAMPLE per-row predictions of those hours. ctl = the control simulate_x result; bars = (o, h, l, c, i, atr_i).
    Returns (X float32, p_own_raw, opp_margin, btc_ag3) or None if there is no review hour."""
    M = len(ctl['exit_now'])
    if M == 0:
        return None
    o, hi, lo, cl, i, atr_i = bars
    s = 1 if side > 0 else -1
    e = float(o[i + 1])
    risk = XR.SL_ATR * float(atr_i)
    sl = e - s * risk
    m = np.arange(1, M + 1)
    j = i + m
    hj = hsig + m
    path = np.asarray(ctl['path'][:M], dtype=np.float64)
    mfe = np.maximum.accumulate(path)
    cj = cl[j].astype(np.float64)
    tp1 = e + s * legs[0][1] * float(atr_i)
    reach = (hi[i + 1:i + M + 1] >= tp1) if s == 1 else (lo[i + 1:i + M + 1] <= tp1)
    banked = np.maximum.accumulate(reach.astype(np.int8)).astype(bool)
    nxt = np.where(banked, e + s * legs[-1][1] * float(atr_i), tp1)
    dist_sl = s * (cj - sl) / risk
    dist_tp = s * (nxt - cj) / risk
    n_h = ctx['n_h']
    hjc = np.minimum(hj, n_h - 1)
    rows = ctx['rowmat'][cid, hjc]
    rows = np.where(hj < n_h, rows, -1)
    ok = rows >= 0
    pL, pS, tL, tS = (np.where(ok, keep[k][np.maximum(rows, 0)], np.nan) for k in ('pL', 'pS', 'thrL', 'thrS'))
    own_raw, opp_raw = (pL, pS) if s == 1 else (pS, pL)
    own_m, opp_m = (pL - tL, pS - tS) if s == 1 else (pS - tS, pL - tL)
    r0 = ctx['rowmat'][cid, hsig] if hsig < n_h else -1
    own0 = np.nan
    if r0 >= 0:
        own0 = (keep['pL'][r0] - keep['thrL'][r0]) if s == 1 else (keep['pS'][r0] - keep['thrS'][r0])
    bc, ba = ctx['btc_c'], ctx['btc_atr']

    def btc_ag(w):
        prev = np.where(hjc - w >= 0, bc[np.maximum(hjc - w, 0)], np.nan)
        with np.errstate(all='ignore'):
            return s * (prev - bc[hjc]) / ba[hjc]
    univ_own = s * (ctx['cum_u'][hjc + 1] - ctx['cum_u'][hsig + 1])
    btc24 = _sum_win(ctx['cum_b'], hjc, 24)
    u24 = _sum_win(ctx['cum_u'], hjc, 24)
    last_hi = np.array([int(np.flatnonzero(path[:k + 1] >= mfe[k])[-1]) for k in range(M)])
    since_high = m - 1 - last_hi
    prev12 = np.where(m > 12, path[np.maximum(m - 13, 0)], 0.0)
    abs_d12 = np.abs(path - prev12)
    cx = XR.EXTRA * cj / risk
    base = np.column_stack([m, path, mfe, dist_sl, dist_tp, banked.astype(float), own_m, opp_m, own_m - own0, btc_ag(1), btc_ag(3), btc_ag(12), univ_own, btc24, u24,
                            since_high, abs_d12, cx])
    X = np.concatenate([base, ctx['mk'][hjc].astype(np.float64)], axis=1).astype(np.float32)
    return X, own_raw, opp_m, btc_ag(3)


# ------------------------------------------------------------------------------------------------ one window: the control's signals with their review rows
def bars_of(raw, coin, grid0_ms, hsig, cache):
    if coin not in cache:
        a = raw[coin]
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        cache[coin] = (a[:, 0].astype(np.int64), o, hi, lo, cl, F.rma(F.tr(hi, lo, cl), 14))
    t, o, hi, lo, cl, atr = cache[coin]
    ts = int(grid0_ms) + int(hsig) * HOUR_MS
    i = int(np.searchsorted(t, ts))
    if i >= len(t) or int(t[i]) != ts or i + XR.MAXB + 1 >= len(t) or not np.isfinite(atr[i]) or atr[i] <= 0:
        return None
    return (o, hi, lo, cl, i, float(atr[i]))


def window_signals(ctx, keep, raw, grid0_ms, n0b, n0s, stress, log=None):
    """For every futures-listed signal with a finite control R: the bars, the control re-simulated by simulate_x (integrity E-0 (i) against the book's simulator, base AND
    stress) and its review rows. Returns dict with per-signal lists and the stacked review table."""
    sig, simb, sims = n0b['sig'], n0b['sim'], n0s['sim']
    n = len(sig['h'])
    cache = {}
    info = dict(idx=[], bars=[], ctl=[], ctl_s=[], rows=[], own_raw=[], opp=[], ag3=[])
    worst, n_bad = 0.0, 0
    for k in range(n):
        if not np.isfinite(simb['R'][k]):
            continue
        b = bars_of(raw, ctx['coins'][int(sig['cid'][k])], grid0_ms, int(sig['h'][k]), cache)
        if b is None:
            continue
        o, hi, lo, cl, i, atr_i = b
        c0 = simulate_x(o, hi, lo, cl, i, atr_i, int(sig['side'][k]))
        c1 = simulate_x(o, hi, lo, cl, i, atr_i, int(sig['side'][k]), slip=stress)
        d = max(abs(c0['R'] - float(simb['R'][k])), abs(c1['R'] - float(sims['R'][k])))
        worst = max(worst, d)
        if d > 1e-9 or c0['hold'] != int(simb['hold'][k]) or c1['hold'] != int(sims['hold'][k]):
            n_bad += 1
        rv = review_rows(ctx, keep, int(sig['h'][k]), int(sig['cid'][k]), int(sig['side'][k]), c0, b)
        info['idx'].append(k)
        info['bars'].append(b)
        info['ctl'].append(c0)
        info['ctl_s'].append(c1)
        if rv is None:
            info['rows'].append(None)
            info['own_raw'].append(None)
            info['opp'].append(None)
            info['ag3'].append(None)
        else:
            info['rows'].append(rv[0])
            info['own_raw'].append(rv[1])
            info['opp'].append(rv[2])
            info['ag3'].append(rv[3])
    info['idx'] = np.asarray(info['idx'], dtype=np.int64)
    info['e0'] = dict(worst=worst, n_bad=n_bad, n=len(info['idx']))
    return info


# ------------------------------------------------------------------------------------------------ X1: fit per fold on the control's CLOSED earlier trades, predict the review rows
def fit_x1(W, tk_pos, h_sig, fold_of_sig, folds, seed, shuffle=None, threads=2):
    """W = window_signals; tk_pos = positions (into W lists) of the control's TAKEN trades; h_sig / fold_of_sig per W position. Returns (pred list per W position (or None),
    thr per fold, info). Training rows of fold f: the review rows of taken trades with signal hour < fold start whose control trade closed before the fold start (h + hold < start),
    weighted 1 / (review rows of the trade); target V(m) = R(control) - mark(m). shuffle = an int: the TRAINING targets are permuted (integrity E-0 (iii))."""
    import lightgbm as lgb
    n = len(W['idx'])
    pred = [None] * n
    thr, info = {}, {}
    rng = np.random.default_rng(1000 + int(shuffle)) if shuffle else None
    for f, (t_lo, t_hi) in enumerate(folds):
        tr = [p for p in tk_pos if W['rows'][p] is not None and h_sig[p] < t_lo and h_sig[p] + W['ctl'][p]['hold'] < t_lo]
        te = [p for p in range(n) if fold_of_sig[p] == f and W['rows'][p] is not None]
        if len(tr) < X_MIN_TRADES or not te:
            info[f] = dict(fitted=False, n_fit=len(tr))
            continue
        X = np.concatenate([W['rows'][p] for p in tr])
        y = np.concatenate([W['ctl'][p]['R'] - np.asarray(W['ctl'][p]['path'][:len(W['rows'][p])]) for p in tr])
        wt = np.concatenate([np.full(len(W['rows'][p]), 1.0 / len(W['rows'][p])) for p in tr])
        if rng is not None:
            y = rng.permutation(y)
        mdl = lgb.train(dict(X_PARAMS, seed=int(seed), num_threads=int(threads)), lgb.Dataset(X, y, weight=wt), X_ROUNDS)
        ptr = mdl.predict(X)
        thr[f] = float(np.quantile(ptr, FIRE_RATE))                         # TRAIN predictions only: the 10 % train fire rate
        Xt = np.concatenate([W['rows'][p] for p in te])
        pt = mdl.predict(Xt)
        o = 0
        for p in te:
            k = len(W['rows'][p])
            pred[p] = pt[o:o + k]
            o += k
        info[f] = dict(fitted=True, n_fit=len(tr), rows=int(len(y)), thr=round(thr[f], 4))
        del mdl, X, Xt
    return pred, thr, info


def _rule_from(arr):
    def r(m):
        return bool(m - 1 < len(arr) and arr[m - 1])
    return r


def run_arm(W, fires, stress):
    """Re-simulate every W signal with a per-review-hour fire mask (None = never fires). Returns (R base, R stress, hold, ehold, fired, paths base, paths stress)."""
    n = len(W['idx'])
    out = dict(Rb=np.zeros(n), Rs=np.zeros(n), hold=np.zeros(n, np.int64), ehold=np.zeros(n, np.int64), fired=np.zeros(n, bool), fire_m=np.zeros(n, np.int64), pb=[None] * n, ps=[None] * n)
    for p in range(n):
        f = fires[p]
        o, hi, lo, cl, i, atr_i = W['bars'][p]
        side = None
        if f is None or not np.any(f):
            cb, cs = W['ctl'][p], W['ctl_s'][p]
        else:
            side = W['side'][p]
            cb = simulate_x(o, hi, lo, cl, i, atr_i, side, rule=_rule_from(f))
            cs = simulate_x(o, hi, lo, cl, i, atr_i, side, rule=_rule_from(f), slip=stress)
        out['Rb'][p], out['Rs'][p] = cb['R'], cs['R']
        out['hold'][p], out['ehold'][p], out['fired'][p] = cb['hold'], cb['ehold'], cb['fired']
        out['fire_m'][p] = cb['hold'] if cb['fired'] else 0
        out['pb'][p], out['ps'][p] = cb['path'], cs['path']
    return out


def arm_book(book, W, arm, key):
    """The control book with the arm's results on the W signals (same signals, same taken set); hold = the bar at which the result is REALISED (ehold)."""
    sim = dict(R=book['sim']['R'].copy(), hold=book['sim']['hold'].copy(), path=list(book['sim']['path']))
    for p, k in enumerate(W['idx']):
        sim['R'][k] = arm['Rb' if key == 'base' else 'Rs'][p]
        sim['hold'][k] = arm['ehold'][p]
        sim['path'][k] = arm['pb' if key == 'base' else 'ps'][p]
    return dict(sig=book['sig'], sim=sim, tk=book['tk'])


def refilled_book(book, W, arm, key):
    """'slot refilled' (report only): the cap-5 portfolio re-selected with the arm's holds (a freed slot can take a later signal)."""
    b = arm_book(book, W, arm, key)
    s, m = b['sig'], b['sim']
    ok = np.nonzero(np.isfinite(m['R']))[0]
    tk = ok[XR.portfolio(s['h'][ok], s['cid'][ok], m['hold'][ok], s['score'][ok], s['side'][ok], cap=S0.CAP)]
    return dict(sig=s, sim=m, tk=tk)


# ------------------------------------------------------------------------------------------------ Stage F-E statistics (7-day blocks over the ENTRY hour)
def _avg_rank(x):
    o = np.argsort(x, kind='mergesort')
    rk = np.empty(len(x))
    rk[o] = np.arange(len(x), dtype=np.float64)
    xs = x[o]
    b = np.r_[True, xs[1:] != xs[:-1]]
    gid = np.cumsum(b) - 1
    first = np.flatnonzero(b)
    cnt = np.diff(np.r_[first, len(x)])
    rk[o] = (first[gid] + (cnt[gid] - 1) / 2.0)
    return rk


def block_ic(pred, v, blk, n=2000, seed=S1.BOOT_SEED):
    """Rank IC (Pearson of the ranks) and its 7-day-block bootstrap SE (the ranks are computed once on the pooled rows)."""
    x, y = _avg_rank(pred), _avg_rank(v)
    keys, ib = np.unique(blk, return_inverse=True)
    S = [np.bincount(ib, weights=w, minlength=len(keys)) for w in (np.ones(len(x)), x, y, x * x, y * y, x * y)]
    S = np.array(S)

    def ic_of(cnt):
        N, sx, sy, sxx, syy, sxy = cnt @ S.T
        vx, vy = sxx - sx * sx / N, syy - sy * sy / N
        return (sxy - sx * sy / N) / np.sqrt(vx * vy) if vx > 0 and vy > 0 else np.nan
    ic0 = ic_of(np.ones(len(keys)))
    rng = np.random.default_rng(seed)
    bs = np.array([ic_of(np.bincount(rng.integers(0, len(keys), len(keys)), minlength=len(keys)).astype(float)) for _ in range(n)])
    bs = bs[np.isfinite(bs)]
    se = float(bs.std(ddof=1)) if len(bs) > 1 else float('nan')
    return float(ic0), se


def block_diff(v, fire, blk, n=2000, seed=S1.BOOT_SEED):
    """mean V of the fire set, of the rest, their difference and its 7-day-block bootstrap SE."""
    keys, ib = np.unique(blk, return_inverse=True)
    A = np.array([np.bincount(ib, weights=w, minlength=len(keys)) for w in (fire.astype(float), v * fire, (~fire).astype(float), v * ~fire)])

    def d_of(cnt):
        nf, sf, nr, sr = cnt @ A.T
        return (sf / nf if nf else np.nan), (sr / nr if nr else np.nan)
    mf, mr = d_of(np.ones(len(keys)))
    rng = np.random.default_rng(seed)
    bs = []
    for _ in range(n):
        a, b = d_of(np.bincount(rng.integers(0, len(keys), len(keys)), minlength=len(keys)).astype(float))
        bs.append(a - b)
    bs = np.asarray(bs)
    bs = bs[np.isfinite(bs)]
    return float(mf), float(mr), float(mf - mr), (float(bs.std(ddof=1)) if len(bs) > 1 else float('nan'))


def stage_fe(W, pred, thr, fold_of_sig, h_sig, tk_pos, grid0_ms, halves):
    """F-E1 / F-E2 on the out-of-sample review rows of the control's TAKEN trades in fitted folds."""
    P, V, B, FI, HH = [], [], [], [], []
    for p in tk_pos:
        if pred[p] is None:
            continue
        v = W['ctl'][p]['R'] - np.asarray(W['ctl'][p]['path'][:len(pred[p])])
        P.append(pred[p])
        V.append(v)
        B.append(np.full(len(v), h_sig[p] // 168))
        FI.append(pred[p] < thr[fold_of_sig[p]])
        HH.append(np.full(len(v), h_sig[p]))
    if not P:
        return dict(passed=False, why='no fitted fold', n=0)
    P, V, B, FI, HH = (np.concatenate(x) for x in (P, V, B, FI, HH))
    ic, se = block_ic(P, V, B)
    t = ic / se if se and np.isfinite(se) and se > 0 else float('nan')
    _, half = S0._day_half(HH, grid0_ms)
    by_half = {}
    for k in halves:
        mk = half == k
        by_half[k] = None if mk.sum() < 50 else float(np.corrcoef(_avg_rank(P[mk]), _avg_rank(V[mk]))[0, 1])
    pos = sum(1 for v in by_half.values() if v is not None and np.sign(v) == np.sign(ic) and ic != 0)
    need = XR._need_pos(len(halves))
    mf, mr, d, sd = block_diff(V, FI, B)
    t2 = -d / sd if sd and np.isfinite(sd) and sd > 0 else float('nan')
    fe1 = bool(ic >= IC_MIN and np.isfinite(t) and t >= T_MIN and pos >= need)
    fe2 = bool(mf <= FE2_V and d <= -FE2_GAP and np.isfinite(t2) and t2 >= T_MIN)
    return dict(passed=fe1 and fe2, fe1=fe1, fe2=fe2, ic=ic, se=se, t=t, by_half=by_half, pos=pos, need=need, n=int(len(P)), n_trades=int(len(np.unique(HH))),
                fire_share=float(FI.mean()), mean_fire=mf, mean_rest=mr, diff=d, se2=sd, t2=t2)


# ------------------------------------------------------------------------------------------------ the stage
def run_lab4(D, raw, grid0_ms, folds, cfg, tier_usd, stress, wf_fn, halves, fut, lo_h, excl, n_windows=S1.N_WINDOWS, step_h=None, seeds=SEEDS, do_exit=True, do_i001=True, log=print):
    """wf_fn(shift_h, seed, keep, s_gate) -> (signals with score_abs, folds_k). excl = pit['research_exclusion'] (None = not applied). Returns (results, text lines)."""
    import spot_report as SRp
    if fut is None:
        raise LabStop('LAB4: the futures listing / volume is not available, so the control F0x cannot be built')
    step_h = SRp.STAB_STEP_H if step_h is None else step_h
    span_h = int(folds[-1][1] - folds[0][0])
    coins = D['coins']
    n_rows = len(D['hidx'])
    n_h = int(D['hidx'].max()) + 1
    t_start = time.time()
    ctx = context(D, raw, grid0_ms, n_h)
    L = [f"LAB STEP 4 ON PIT + EXCLUSION (report only): exit model {'ON' if do_exit else 'off'} (research/PREREG_DRAFT_EXIT_MODEL.md v1.2 FROZEN 2026-12-07), I-001 {'ON' if do_i001 else 'off'} "
         f"(research/PREREG_DRAFT_I001_CONCENTRATION_SIZING.md); commit {os.getenv('RAILWAY_GIT_COMMIT_SHA', 'local')[:12]}, input hash {S0.input_hash(D)}, {n_rows} rows, {len(coins)} coins, "
         f"{len(folds)} folds; control = F0x (futures-listed S0 book on the excluded universe, CURRENT, cap 5, one per coin, c2 off, {S1.RISK * 100:g} %); {n_windows} paired refit windows x seeds "
         f"{', '.join(str(s) for s in seeds)}; STRESS = {stress:g} R per stop-loss exit AND per early exit."]
    L += exclusion_lines(excl)
    win = {sd: [] for sd in seeds}
    ctx0 = None
    for sd in seeds:
        for k in range(n_windows):
            if sd != seeds[0] and not do_i001:
                break
            c = _build(k, sd, sd == seeds[0], k == 0 and sd == seeds[0], ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h, coins, n_rows, seeds, do_exit, do_i001, halves, threads=int(cfg.get('threads') or 2))
            if k == 0 and sd == seeds[0]:
                ctx0 = c
                L += c['integrity']
                if not c['integrity_ok']:
                    raise LabStop(chr(10).join(L))
            win[sd].append(dict(k=k, summ=c['summ'], seconds=c['seconds']))
            sm = c['summ']
            log(f"  LAB4 seed {sd} window {k + 1}/{n_windows} (shift {k * step_h / 24.0:g} d): F0x {sm[('N0', 'base')]['mean']:+.4f} n {sm[('N0', 'base')]['n']}"
                + (''.join(f" | X1s{x} {sm[(f'X1s{x}', 'stress')]['mean'] - sm[('N0', 'stress')]['mean']:+.4f}" for x in seeds if (f'X1s{x}', 'stress') in sm))
                + (f" | C1 dd {sm[('C1', 'base')]['dd']:+.3f} vs K0 {sm[('K0', 'base')]['dd']:+.3f}" if ('C1', 'base') in sm else '') + f" | {c['seconds']} s ({c['parts']})")
            if not (k == 0 and sd == seeds[0]):
                del c
    res = dict(stress=float(stress), halves=list(halves))
    if do_exit:
        _report_exit(L, res, ctx0, win, seeds, grid0_ms, span_h, halves, stress, n_windows)
    if do_i001:
        _report_i001(L, res, ctx0, win, seeds, grid0_ms, span_h, halves, stress, n_windows)
    v = res.get('verdicts', {})
    L.append('LAB4 VERDICTS: ' + ' | '.join(f'{k} {x}' for k, x in v.items()))
    res['seconds'] = int(time.time() - t_start)
    return res, L


def exclusion_lines(excl):
    if not excl:
        return ['EXCLUSION BLOCK: NOT APPLIED (MONTHLY_PIT_EXCLUDE is not true)']
    fx = excl['fixed']
    out = [f"EXCLUSION BLOCK (addendum 2026-12-07; report only): fixed rule hits {len(fx)}: " + (', '.join(f'{s} ({w})' for s, w in sorted(fx.items())) or 'none')]
    dq = {q: d for q, d in excl['per_q'].items() if d}
    out.append('  data-rule hits per quarter (E2 data rule / E3 peg detector): ' + ('; '.join(f"{time.strftime('%Y-%m-%d', time.gmtime(q / 1000))}: " + ', '.join(f'{s} ({w[:2]})' for s, w in sorted(d.items())) for q, d in sorted(dq.items())) or 'none'))
    ch = [(q, excl['left'][q], excl['entered'][q]) for q in sorted(excl['left']) if excl['left'][q] or excl['entered'][q]]
    out.append('  population changes vs the unexcluded PIT ranking (left -> entered): ' + ('; '.join(f"{time.strftime('%Y-%m-%d', time.gmtime(q / 1000))}: {', '.join(a)} -> {', '.join(b)}" for q, a, b in ch) or 'none'))
    out.append(f"  reference F0 (PIT, no exclusion; RESULTS_PSERIES_PIT): n {S1.F0_EXPECT['n']}, mean R {S1.F0_EXPECT['mean']:+.4f}, lb95 +0.0214, stressed mean +0.1007, stressed lb95 +0.0040 (the F0x row below is this run's)")
    return out


def _build(k, sd, main, full, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h, coins, n_rows, seeds, do_exit, do_i001, halves, threads=2):
    t0 = time.time()
    keep = {c: np.full(n_rows, np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
    tr, fk = wf_fn(k * step_h, None if sd == 7 else sd, keep, None)
    tm = dict(wf=time.time() - t0)
    books, summ, out = {}, {}, {}
    sims = {a: PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
    for a in sims:
        sA, mA = sims[a]
        sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
        books[('N0', a)] = PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
    if not np.array_equal(books[('N0', 'stress')]['tk'], books[('N0', 'base')]['tk']):
        raise LabStop('LAB4: the stressed control took a different set of trades than the unstressed one')
    for a in ('base', 'stress'):
        summ[('N0', a)] = S1._summ(books[('N0', a)])
    integ = []
    ok_all = True
    tm['sims'] = time.time() - t0 - sum(tm.values())
    if do_i001:
        T = S1.trade_table(books[('N0', 'base')], ctx['r'], ctx['btc_r'], fk)
        R_b = books[('N0', 'base')]['sim']['R'][T['tk']]
        P_b = [books[('N0', 'base')]['sim']['path'][i] for i in T['tk']]
        w, info = S1.fit_and_size(T, R_b, P_b, fk, free=(False, True, False, False))
        wbk = np.empty(len(w))
        wbk[T['o']] = w
        wC = dict(C1=wbk, K0=np.full(len(w), float(w.mean())))
        for a in ('base', 'stress'):
            summ[('C1', a)] = S1._summ(books[('N0', a)], wC['C1'])
            summ[('K0', a)] = S1._summ(books[('N0', a)], wC['K0'])
        if full:
            out.update(T=T, wC=wC, cinfo=info)
        tm['i001'] = time.time() - t0 - sum(tm.values())
    if do_exit and main:
        n0b, n0s = books[('N0', 'base')], books[('N0', 'stress')]
        Wn = window_signals(ctx, keep, raw, grid0_ms, n0b, n0s, stress)
        tm['review rows'] = time.time() - t0 - sum(tm.values())
        Wn['side'] = [int(n0b['sig']['side'][k]) for k in Wn['idx']]
        pos_of = {int(k): p for p, k in enumerate(Wn['idx'])}
        tk_pos = [pos_of[int(k)] for k in n0b['tk'] if int(k) in pos_of]
        h_sig = n0b['sig']['h'][Wn['idx']].astype(np.int64)
        lows = np.array([f[0] for f in fk], dtype=np.int64)
        fold_of_sig = np.searchsorted(lows, h_sig, side='right') - 1
        fold_of_sig = np.where(h_sig < int(fk[-1][1]), fold_of_sig, -1)
        if full:
            e0 = Wn['e0']
            ok1 = e0['n_bad'] == 0 and len(tk_pos) == len(n0b['tk'])
            integ.append(f"INTEGRITY E-0 (i) (a never-firing reviewer reproduces the control: every futures-listed signal re-simulated base AND stress; worst |R diff| {e0['worst']:.2e}, "
                         f"{e0['n_bad']} differing of {e0['n']}; taken trades covered {len(tk_pos)} of {len(n0b['tk'])}) -> {'OK' if ok1 else 'FAILED'}")
            first = [None if r is None else np.r_[True, np.zeros(len(r) - 1, bool)] for r in Wn['rows']]
            a1 = run_arm(Wn, first, stress)
            bad2 = 0
            for p in range(len(Wn['idx'])):
                if Wn['rows'][p] is not None:
                    if not (a1['fired'][p] and a1['hold'][p] == 1 and abs(a1['Rb'][p] - Wn['ctl'][p]['exit_now'][0]) < 1e-12
                            and abs(a1['Rs'][p] - (Wn['ctl'][p]['exit_now'][0] - stress * (1.0 - _banked_frac(Wn['ctl'][p], Wn['bars'][p], Wn['side'][p])))) < 1e-9):
                        bad2 += 1
                elif a1['fired'][p]:
                    bad2 += 1
            ok2 = bad2 == 0
            integ.append(f"INTEGRITY E-0 (ii) (an always-firing reviewer exits every reviewable trade after bar 1 at its next-open mark minus the extra taker side, stress pays {stress:g} R on the "
                         f"open fraction) {bad2} exceptions -> {'OK' if ok2 else 'FAILED'}")
            ok_all = ok1 and ok2
        xr = {}
        for xs in seeds:
            pred, thr, xinfo = fit_x1(Wn, tk_pos, h_sig, fold_of_sig, fk, xs, threads=threads)
            fires = [None if pred[p] is None else (pred[p] < thr[int(fold_of_sig[p])]) for p in range(len(Wn['idx']))]
            arm = run_arm(Wn, fires, stress)
            for a in ('base', 'stress'):
                b = arm_book(books[('N0', a)], Wn, arm, a)
                books[(f'X1s{xs}', a)] = b
                summ[(f'X1s{xs}', a)] = S1._summ(b)
            xr[xs] = dict(pred=pred, thr=thr, info=xinfo, arm=arm)
            if full:
                xr[xs]['fe'] = stage_fe(Wn, pred, thr, fold_of_sig, h_sig, tk_pos, grid0_ms, halves)
        if full:
            sh = []
            for sid in (1, 2, 3):
                pr, th, _ = fit_x1(Wn, tk_pos, h_sig, fold_of_sig, fk, 7, shuffle=sid, threads=threads)
                fe = stage_fe(Wn, pr, th, fold_of_sig, h_sig, tk_pos, grid0_ms, halves)
                sh.append(fe)
            ics = [x.get('ic') for x in sh if x.get('n')]
            ses = [x.get('se') for x in sh if x.get('n') and np.isfinite(x.get('se', np.nan))]
            mic = float(np.mean(ics)) if ics else None
            tol = max(SHUF_TOL, 3 * (float(np.mean(ses)) if ses else 0.0))
            ok3 = mic is not None and abs(mic) <= tol
            integ.append(f"INTEGRITY E-0 (iii) (3 shuffled-TRAIN-target refits, same code path: raw out-of-sample rank IC {', '.join('n/a' if x is None else format(x, '+.4f') for x in ics)}, mean "
                         f"{'n/a' if mic is None else format(mic, '+.4f')}; block SE {', '.join(format(x, '.4f') for x in ses)} (mean {float(np.mean(ses)) if ses else float('nan'):.4f}); tolerance used "
                         f"+-{tol:.4f} = max(0.02, 3 x mean block SE), build addendum item 4 accepted 2026-12-07) -> {'OK' if ok3 else 'FAILED'}")
            ok_all = ok_all and ok3
            hr = {}
            for nm in ('H1', 'H2', 'H3'):
                fires = []
                for p in range(len(Wn['idx'])):
                    X = Wn['rows'][p]
                    if X is None:
                        fires.append(None)
                        continue
                    if nm == 'H1':
                        f = (Wn['opp'][p] >= 0) & (Wn['own_raw'][p] < 0)
                    elif nm == 'H2':
                        f = Wn['ag3'][p] > H2_K
                    else:
                        f = (X[:, 0] >= H3_MIN_H) & (np.abs(X[:, 1]) <= H3_BAND) & (X[:, 15] >= H3_STALL)
                    fires.append(np.nan_to_num(f, nan=0).astype(bool))
                arm = run_arm(Wn, fires, stress)
                hr[nm] = arm
                for a in ('base', 'stress'):
                    books[(nm, a)] = arm_book(books[('N0', a)], Wn, arm, a)
                    summ[(nm, a)] = S1._summ(books[(nm, a)])
                    books[(nm + '_refill', a)] = refilled_book(books[('N0', a)], Wn, arm, a)
            for a in ('base', 'stress'):
                books[('X1s7_refill', a)] = refilled_book(books[('N0', a)], Wn, xr[seeds[0]]['arm'], a)
            out.update(W=Wn, xr=xr, hr=hr, tk_pos=tk_pos, h_sig=h_sig, fold_of_sig=fold_of_sig)
    if do_exit and main:
        tm['exit'] = time.time() - t0 - sum(tm.values())
    out.update(summ=summ, books=books if full else None, fk=fk, seconds=int(time.time() - t0), integrity=integ, integrity_ok=ok_all, parts=' / '.join(f'{k} {v:.0f} s' for k, v in tm.items()))
    return out


def _banked_frac(ctl, bars, side):
    """The fraction already closed by a TP leg when bar 1 closes (the always-fire integrity check needs the open fraction)."""
    o, hi, lo, cl, i, atr_i = bars
    s = 1 if side > 0 else -1
    e = float(o[i + 1])
    f = 0.0
    for fr, mlt in LEGS:
        tp = e + s * mlt * float(atr_i)
        if (hi[i + 1] >= tp) if s == 1 else (lo[i + 1] <= tp):
            f += fr
    return f


# ------------------------------------------------------------------------------------------------ reports
def _windows(win, sd, arm, ctrl, a, key):
    out = []
    for w_ in win.get(sd, []):
        x, c = w_['summ'].get((arm, a)), w_['summ'].get((ctrl, a))
        out.append(None if x is None or c is None else x[key] - c[key])
    return out


def _report_exit(L, res, c, win, seeds, grid0_ms, span_h, halves, stress, n_windows):
    books, xr = c['books'], c['xr']
    s7 = seeds[0]
    fe = xr[s7]['fe']
    L.append(f"STAGE F-E (skill gate, prereg section 4; seed {s7}, window 0): {fe['n']} out-of-sample review rows of the control's taken trades, 7-day blocks over the entry hour")
    if fe.get('n'):
        L.append(f"  F-E1: rank IC of predicted vs realised V {fe['ic']:+.4f} (block SE {fe['se']:.4f}, t {fe['t']:+.2f}); same sign in {fe['pos']}/{len(halves)} half-years (need {fe['need']}): "
                 + ' '.join(f"{k} {None if v is None else round(v, 3)}" for k, v in fe['by_half'].items()) + f" -> {'yes' if fe['fe1'] else 'NO'}")
        L.append(f"  F-E2: fire set (pred < the fold's train 10 % cut; test share {fe['fire_share']:.3f}) mean realised V {fe['mean_fire']:+.4f} R vs the rest {fe['mean_rest']:+.4f} R, diff "
                 f"{fe['diff']:+.4f} (block SE {fe['se2']:.4f}, t {fe['t2']:+.2f}) -> {'yes' if fe['fe2'] else 'NO'}")
    for xs in seeds[1:]:
        f2 = xr[xs].get('fe') or {}
        if f2.get('n'):
            L.append(f"  seed {xs} (report): IC {f2['ic']:+.4f} (t {f2['t']:+.2f}), F-E2 diff {f2['diff']:+.4f} (t {f2['t2']:+.2f})")
    L.append('  X1 per fold (seed 7): ' + '; '.join(f"fold {f}: " + (f"fit on {i['n_fit']} trades / {i['rows']} rows, cut {i['thr']}" if i['fitted'] else f"no reviewer ({i['n_fit']} closed trades < {X_MIN_TRADES})")
                                                     for f, i in sorted(xr[s7]['info'].items())))
    f_pass = bool(fe.get('passed'))
    L.append(f"  STAGE F-E: {'PASSED (2 trials)' if f_pass else 'NOT PASSED -> the exit study STOPS (NEEDS DECISION); X1 IMPROVEMENT is NOT READ'}")
    res['stage_fe'] = {k: fe.get(k) for k in ('passed', 'ic', 't', 'pos', 'diff', 't2', 'fire_share')}
    stats = {}
    for a in ('base', 'stress'):
        for arm in ['N0', f'X1s{s7}', 'H1', 'H2', 'H3']:
            stats[(arm, a)] = S1.book_stats(books[(arm, a)], grid0_ms, span_h, halves)
    for a in ('base', 'stress'):
        L.append(f'-- {"unstressed" if a == "base" else "STRESS " + format(stress, "g") + " R (stop AND early exits)"} --')
        for arm, nm in (('N0', 'F0x control'), (f'X1s{s7}', 'X1 learned reviewer'), ('H1', 'H1 model flip (report only)'), ('H2', 'H2 BTC shock 3 ATR / 3 h (report only)'),
                        ('H3', 'H3 stalled 24 h / 0.25 R / 12 h (report only)')):
            s_ = stats[(arm, a)]
            L.append(PS._fmt_stats(nm, s_) if s_ is not None else f'  {nm}: no trade')
    W = c['W']
    tkp = c['tk_pos']
    for nm, arm in [('X1', xr[s7]['arm'])] + [(h, c['hr'][h]) for h in ('H1', 'H2', 'H3')]:
        fired = [p for p in tkp if arm['fired'][p]]
        if not fired:
            L.append(f'  {nm}: fires on 0 of {len(tkp)} taken trades')
            continue
        sides = np.array([W['side'][p] for p in fired])
        fd = np.array([arm['Rb'][p] - W['ctl'][p]['R'] for p in fired])
        reg = np.mean([W['ctl'][p]['R'] > 0.5 for p in fired])
        hm = np.array([arm['fire_m'][p] for p in fired])
        L.append(f"  {nm}: fires on {len(fired)} of {len(tkp)} taken trades ({len(fired) / max(len(tkp), 1) * 100:.1f} %; long {int((sides == 1).sum())} / short {int((sides == -1).sum())}); fired-diff "
                 f"{fd.mean():+.4f} R (arm - plan on the fired trades); regret (plan would have ended > +0.5 R) {reg * 100:.0f} %; hours open at the fire: median {int(np.median(hm))}, "
                 f"p10 {int(np.quantile(hm, 0.1))}, p90 {int(np.quantile(hm, 0.9))}")
    for nm in ('X1s7', 'H1', 'H2', 'H3'):
        for a in ('base', 'stress'):
            b = books.get((nm + '_refill', a))
            if b is not None and len(b['tk']):
                L.append(f"  slot refilled (report only) {nm} {a}: n {len(b['tk'])}, mean R {float(b['sim']['R'][b['tk']].mean()):+.4f}")
    if not f_pass:
        res.setdefault('verdicts', {})['X1'] = 'NOT READ (Stage F-E not passed)'
        _seed_lines(L, win, seeds, n_windows, 'X1')
        return
    boot, crit = {}, {}
    wins7 = _windows(win, s7, f'X1s{s7}', 'N0', 'base', 'mean')
    spread = (max(x for x in wins7 if x is not None) - min(x for x in wins7 if x is not None)) if any(x is not None for x in wins7) else None
    cons = {xs: _windows(win, s7, f'X1s{xs}', 'N0', 'stress', 'mean') for xs in seeds[1:]}
    cons_ok = all(len([d for d in v if d is not None]) and float(np.mean([d for d in v if d is not None])) > 0 for v in cons.values())
    for a in ('base', 'stress'):
        boot[a] = S0.paired_block_boot(books[(f'X1s{s7}', a)], books[('N0', a)], span_h, seed=S1.BOOT_SEED)
        p = 1.0 if boot[a]['p'] is None else boot[a]['p']
        crit[a], _ = PS.crit_imp(stats[(f'X1s{s7}', a)], stats[('N0', a)], boot[a], float(XR.holm([p])[0][0]), halves, [None if d is None else round(d, 4) for d in _windows(win, s7, f'X1s{s7}', 'N0', a, 'mean')])
        crit[a]['trade count unchanged'] = stats[(f'X1s{s7}', a)]['n'] == stats[('N0', a)]['n']
        crit[a]['difference larger than the refit spread (13.0a)'] = spread is not None and boot[a]['diff'] is not None and abs(boot[a]['diff']) >= spread
        if a == 'stress':
            sx, sc = stats[(f'X1s{s7}', a)], stats[('N0', a)]
            crit[a]['stressed lb95 > 0 and >= the control\'s'] = sx['lb95'] is not None and sx['lb95'] > 0 and sx['lb95'] >= sc['lb95']
            crit[a]['seeds 11 and 13: stressed mean diff > 0 over the 8 windows'] = cons_ok
        L.append(f"== X1 vs F0x ({a}) == mean R diff {boot[a]['diff']} (paired 7-day-block SE {boot[a]['se']}, t {boot[a]['t']}, 95 % [{boot[a]['lo95']} .. {boot[a]['hi95']}]), Holm p (family of 1) {p:.4f}")
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit[a].items()))
    L.append(f"    windows (X1 - F0x mean R, seed 7): {' '.join('n/a' if d is None else f'{d:+.4f}' for d in wins7)}; refit spread {spread}")
    L.append('    seeds 11 / 13 stressed diffs per window: ' + '; '.join(f"seed {xs}: {' '.join('n/a' if d is None else f'{d:+.4f}' for d in v)}" for xs, v in cons.items()))
    v = PS.verdict('imp', crit['base'], crit['stress'], boot['base'])
    L.append(f'  VERDICT X1 IMPROVEMENT: {v}')
    res.setdefault('verdicts', {})['X1'] = v.split(' (')[0]
    _seed_lines(L, win, seeds, n_windows, 'X1')


def _seed_lines(L, win, seeds, n_windows, what):
    L.append(f'{what} PER SEED AND WINDOW (stress, arm - F0x mean R):')
    for xs in seeds:
        v = _windows(win, seeds[0], f'X1s{xs}', 'N0', 'stress', 'mean')
        L.append(f"  X1 seed {xs}: {' '.join('n/a' if d is None else f'{d:+.4f}' for d in v)}")


def _report_i001(L, res, c, win, seeds, grid0_ms, span_h, halves, stress, n_windows):
    books, T, wC = c['books'], c['T'], c['wC']
    L.append('== I-001 C1 (concentration-only sizing, RM1 component (b) alone) vs K0 (flat at C1\'s realised mean risk) ==')
    ch = c['cinfo']['chosen']
    L.append('  beta per fold (seed 7, window 0; flat until 300 earlier closed trades): ' + '; '.join(f"fold {f}: {x['params'][1] if x['fitted'] else 'flat'} (n_fit {x['n_fit']})" for f, x in sorted(ch.items())))
    w = wC['C1']
    L.append(f"  realised mean risk C1 {float(w.mean()) * S1.RISK * 100:.3f} %; multiplier min {w.min():.2f} / median {np.median(w):.2f} / max {w.max():.2f}; room-clipped {c['cinfo']['room_clipped']}")
    cr, cm, bs = {}, {}, {}
    st = {}
    sgn = {}
    for key, kw in (('dd', 'dd'), ('ret', 'ret')):
        sgn[key] = {xs: (lambda v: float(np.mean(v)) if v else None)([d for d in _windows(win, xs, 'C1', 'K0', 'base', kw) if d is not None]) for xs in seeds}
    cons_rr = sgn['dd'][seeds[0]] is not None and all(sgn['dd'][x] is not None and np.sign(sgn['dd'][x]) == np.sign(sgn['dd'][seeds[0]]) for x in seeds[1:])
    cons_im = sgn['ret'][seeds[0]] is not None and all(sgn['ret'][x] is not None and np.sign(sgn['ret'][x]) == np.sign(sgn['ret'][seeds[0]]) for x in seeds[1:])
    for a in ('base', 'stress'):
        Rt = books[('N0', a)]['sim']['R'][T['tk']]
        wt = wC['C1'][T['o']]
        st[('C1', a)] = S1.book_stats(books[('N0', a)], grid0_ms, span_h, halves, wC['C1'])
        st[('K0', a)] = S1.book_stats(books[('N0', a)], grid0_ms, span_h, halves, wC['K0'])
        dd, rt = S1.boot_equity(dict(h=T['h'], hold=T['hold'], R=Rt, w=wt), dict(h=T['h'], hold=T['hold'], R=Rt, w=np.full(len(wt), float(wt.mean()))), span_h)
        bs[a] = S1.boot_summary(dd, rt)
        hp = XR.holm([bs[a]['p_dd'], bs[a]['p_ret']])[0]
        ha = S1.half_returns(T['h'], T['hold'], Rt, wt, grid0_ms, halves)
        hc = S1.half_returns(T['h'], T['hold'], Rt, np.full(len(wt), float(wt.mean())), grid0_ms, halves)
        cr[a], _ = S1.crit_rr('rm1', st[('C1', a)], st[('K0', a)], bs[a], ha, hc, _windows(win, seeds[0], 'C1', 'K0', a, 'dd'), halves)
        cm[a], _ = S1.crit_imp_rm1(st[('C1', a)], st[('K0', a)], ha, hc, _windows(win, seeds[0], 'C1', 'K0', a, 'ret'), halves)
        cr[a]['Holm p < 0.05 (family of 2)'] = float(hp[0]) < 0.05
        cm[a]['Holm p < 0.05 (family of 2)'] = float(hp[1]) < 0.05
        cr[a]['seeds 11 / 13: maxDD difference has seed 7\'s sign (8-window mean)'] = cons_rr
        cm[a]['seeds 11 / 13: return difference has seed 7\'s sign (8-window mean)'] = cons_im
        ca, cc = st[('C1', a)]['cells'][S1.CELL], st[('K0', a)]['cells'][S1.CELL]
        L.append(f"  {a}: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %; bootstrap maxDD diff median {bs[a]['dd_median']:+.4f}, "
                 f"5 % quantile {bs[a]['dd_q05']:+.4f}; Holm p RISK REDUCTION {float(hp[0]):.4f}, IMPROVEMENT {float(hp[1]):.4f}")
        L.append('    RISK REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cr[a].items()))
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cm[a].items()))
    for xs in seeds:
        dd_ = _windows(win, xs, 'C1', 'K0', 'base', 'dd')
        rt_ = _windows(win, xs, 'C1', 'K0', 'base', 'ret')
        L.append(f"  seed {xs} per window (C1 - K0, base): maxDD pts {' '.join('n/a' if d is None else f'{d * 100:+.1f}' for d in dd_)}; return pts {' '.join('n/a' if d is None else f'{d * 100:+.1f}' for d in rt_)}")
    v_rr, v_im = S1._pass(cr['base'], cr['stress']), S1._pass(cm['base'], cm['stress'])
    L.append(f'  VERDICT I-001 RISK REDUCTION: {v_rr} | IMPROVEMENT: {v_im}')
    res.setdefault('verdicts', {}).update({'I-001 RR': v_rr.split(' (')[0], 'I-001 IMP': v_im.split(' (')[0]})
