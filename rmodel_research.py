"""R-model: an explicit market-direction model (48 h equal-weight universe direction) used as a filter (R1) and as a size input (R2) on the S0 signals - RESEARCH ONLY, report only.
Preregistered: research/PREREG_DRAFT_R_MODEL_REGIME.md (v2 FINAL 2026-12-06, section 9 fixes every implementation choice). The control of every arm = F0 = the futures-listed S0 book of the
P-series (the same control as S1 / RM1). The model reads ONLY market-level columns (columns identical across the coins of an hour), one row per hour; nothing here can reach the bot.
"""
import os
import time

import numpy as np

import exit_research as XR
import pseries_research as PS
import s0l_research as S0
import s1rm1_research as S1

HOUR_MS = 3_600_000
HORIZON = 48
MIN_COINS = 10                                                       # fewer eligible coins at an hour -> no target
BLOCK_H, BOOT_N, BOOT_SEED = 168, 2000, 20261205
AUC_GATE, T_GATE, BASE_MARGIN, T_BASE = 0.53, 2.0, 0.01, 1.65
CTRL_BOOT_N = 300
SHUFFLE_TOL = 0.08                                                   # R-0c: the 48 h targets overlap (~360 independent windows), so one shuffled refit can sit 0.03-0.05 from 0.5 by chance
N_CHECK_HOURS, CHECK_MIN_ROWS = 500, 20
MIN_TRAIN_HOURS = 1000
PARAMS = dict(objective='binary', learning_rate=0.03, num_leaves=7, min_data_in_leaf=200, feature_fraction=0.7, bagging_fraction=1.0, bagging_freq=0, verbose=-1, seed=7)
ROUNDS = 150
GRID_A = (0.0, 0.15, 0.3)
R_ARMS = ('R1',)
N_WINDOWS, WIN_NEED = S1.N_WINDOWS, S1.WIN_NEED


class RStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ the hourly table and the target
def market_columns(D, n_hours=None, min_rows=None):
    """Indices of the feature columns that are IDENTICAL across the coins of an hour (checked on the first `n_hours` hours that have >= min_rows rows; NaN-only counts as constant)."""
    n_hours = N_CHECK_HOURS if n_hours is None else n_hours
    min_rows = CHECK_MIN_ROWS if min_rows is None else min_rows
    hidx = np.asarray(D['hidx'])
    order = np.argsort(hidx, kind='stable')
    hs = hidx[order]
    cut = np.flatnonzero(np.r_[True, hs[1:] != hs[:-1]])
    ends = np.r_[cut[1:], len(hs)]
    use = [(a, b) for a, b in zip(cut, ends) if b - a >= min_rows][:n_hours]
    if not use:
        raise RStop('R-model: no hour with enough rows to detect the market-level columns')
    ok = np.ones(D['X'].shape[1], bool)
    with np.errstate(all='ignore'):
        for a, b in use:
            blk = np.asarray(D['X'][order[a:b]], dtype=np.float64)
            mx, mn = np.nanmax(np.where(np.isfinite(blk), blk, -np.inf), axis=0), np.nanmin(np.where(np.isfinite(blk), blk, np.inf), axis=0)
            allnan = ~np.isfinite(blk).any(axis=0)
            ok &= allnan | (mx == mn)
    return [int(j) for j in np.nonzero(ok)[0]]


def hourly_table(D, cols, n_h):
    """(hours with at least one row, their market-level feature matrix = the per-hour value over ALL the hour's rows (NaN only if every row is NaN), the share of hours per column where the finite
    values of the rows are NOT all equal (R-0d; label-free))."""
    hidx = np.asarray(D['hidx'])
    order = np.argsort(hidx, kind='stable')
    hs_all = hidx[order]
    start = np.flatnonzero(np.r_[True, hs_all[1:] != hs_all[:-1]])
    hs = hs_all[start].astype(np.int64)
    if not len(cols):
        return hs, np.zeros((len(hs), 0), np.float32), np.zeros(0)
    Xs = np.asarray(D['X'][np.ix_(order, cols)], dtype=np.float64)
    fin = np.isfinite(Xs)
    mx = np.maximum.reduceat(np.where(fin, Xs, -np.inf), start, axis=0)
    mn = np.minimum.reduceat(np.where(fin, Xs, np.inf), start, axis=0)
    anyfin = np.add.reduceat(fin.astype(np.int64), start, axis=0) > 0
    Xh = np.where(anyfin, mx, np.nan).astype(np.float32)
    bad = (anyfin & (mx != mn)).mean(axis=0)
    return hs, Xh, bad


def grid_close(raw, coin, grid0_ms, n_h):
    a = raw.get(coin)
    c = np.full(n_h, np.nan)
    if a is None or not len(a):
        return c
    hh = (np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS
    ok = (hh >= 0) & (hh < n_h)
    c[hh[ok]] = a[ok, 4]
    return c


def forward_targets(D, raw, grid0_ms, n_h, tier_usd, horizon=HORIZON):
    """M[h] = the equal-weight mean over the tier coins of hour h (vol24 >= tier, a bar at h AND h+horizon) of close[h+horizon] / close[h] - 1 (the forward return from the CLOSE of hour h);
    NaN where fewer than MIN_COINS coins qualify or h + horizon is beyond the data. Also BTC's own number (report only). cnt = the coins counted."""
    coins = D['coins']
    cid, hidx, V = np.asarray(D['cid']), np.asarray(D['hidx']), np.asarray(D['V'])
    order = np.argsort(cid, kind='stable')
    cs = cid[order]
    cut = np.flatnonzero(np.r_[True, cs[1:] != cs[:-1]]) if len(cs) else np.zeros(0, np.int64)
    ends = np.r_[cut[1:], len(cs)] if len(cs) else np.zeros(0, np.int64)
    acc, cnt = np.zeros(n_h), np.zeros(n_h)
    for a, b in zip(cut, ends):
        j = int(cs[a])
        rows = order[a:b]
        h = hidx[rows]
        el = np.zeros(n_h, bool)
        el[h[V[rows] >= tier_usd]] = True
        c = grid_close(raw, coins[j], grid0_ms, n_h)
        f = np.full(n_h, np.nan)
        f[:n_h - horizon] = c[horizon:] / c[:n_h - horizon] - 1.0
        ok = el & np.isfinite(f)
        acc[ok] += f[ok]
        cnt[ok] += 1
    with np.errstate(all='ignore'):
        M = np.where(cnt >= MIN_COINS, acc / np.maximum(cnt, 1), np.nan)
    M[max(n_h - horizon, 0):] = np.nan
    btc = np.full(n_h, np.nan)
    if 'BTCUSDT' in coins:
        c = grid_close(raw, 'BTCUSDT', grid0_ms, n_h)
        btc[:n_h - horizon] = c[horizon:] / c[:n_h - horizon] - 1.0
    return M, btc, cnt


# ------------------------------------------------------------------------------------------------ statistics
def _avg_rank(x):
    u, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    cs = np.cumsum(cnt)
    return (cs - (cnt - 1) / 2.0)[inv]


def auc(s, y):
    """AUC of score s for the boolean class y (average ranks for ties); None if one class is missing."""
    y = np.asarray(y, dtype=bool)
    n1 = int(y.sum())
    n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return None
    r = _avg_rank(np.asarray(s, dtype=np.float64))
    return float((r[y].sum() - n1 * (n1 + 1) / 2.0) / (n1 * n0))


def block_boot_auc(scores, y, hours, n=BOOT_N, seed=BOOT_SEED, block=BLOCK_H):
    """Moving 7-day blocks over the hour axis; the SAME resamples for every score (paired). Returns {name: array of AUCs}."""
    blk = np.asarray(hours) // block
    keys = np.unique(blk)
    idx = {int(k): np.nonzero(blk == k)[0] for k in keys}
    rng = np.random.default_rng(seed)
    out = {nm: np.full(n, np.nan) for nm in scores}
    for i in range(n):
        pick = rng.choice(keys, size=len(keys), replace=True)
        ix = np.concatenate([idx[int(k)] for k in pick])
        for nm, s in scores.items():
            v = auc(s[ix], y[ix])
            out[nm][i] = np.nan if v is None else v
    return out


def _half_auc(score, y, hours, grid0_ms, halves):
    _, half = S0._day_half(hours, grid0_ms)
    out = {}
    for k in halves:
        m = half == k
        out[k] = None if not m.any() else auc(score[m], y[m])
    return out


# ------------------------------------------------------------------------------------------------ the walk-forward of the R-model
def walk_q(hs, Xh, M, folds, lo_h, seed=7, shuffle=False, threads=None):
    """Out-of-sample q(h) = P(M48 > 0) over the S0 folds. Fold f: train = hours lo_h .. fold start - HORIZON - 1 (the 48 h target purge, expanding); the threshold-like numbers (the train median of q and its
    terciles) come from the fold's own TRAIN predictions. Returns (q over the n_h grid, per-fold dict(m, cuts))."""
    import lightgbm as lgb
    n_h = len(M)
    q = np.full(n_h, np.nan)
    info = {}
    y_all = (M > 0).astype(np.float64)
    ok_all = np.isfinite(M[hs])
    for f, (t_lo, t_hi) in enumerate(folds):
        tr = np.nonzero((hs >= lo_h) & (hs <= t_lo - 1 - HORIZON) & ok_all)[0]
        te = np.nonzero((hs >= t_lo) & (hs < t_hi))[0]
        if len(tr) < MIN_TRAIN_HOURS or not len(te):
            continue
        y = y_all[hs[tr]]
        if shuffle:
            y = np.random.default_rng(BOOT_SEED + f + 1000 * int(shuffle)).permutation(y)
        if y.min() == y.max():
            continue
        prm = dict(PARAMS, seed=int(seed))
        if threads:
            prm['num_threads'] = int(threads)                         # the job's thread count: LightGBM's default (every core the host reports) oversubscribes a CPU-limited container
        m = lgb.train(prm, lgb.Dataset(Xh[tr], y), ROUNDS)
        ptr = m.predict(Xh[tr])
        q[hs[te]] = m.predict(Xh[te])
        info[f] = dict(m=float(np.median(ptr)), cuts=(float(np.quantile(ptr, 1 / 3)), float(np.quantile(ptr, 2 / 3))), n_train=int(len(tr)))
    return q, info


def stance_series(keep, D, tier_usd, n_h):
    """S0's own implied stance per hour: (long signals - short signals) among the tier rows with a prediction (the third baseline of Stage F-R)."""
    ok = np.isfinite(keep['pL']) & np.isfinite(keep['pS']) & (np.asarray(D['V']) >= tier_usd)
    h = np.asarray(D['hidx'])[ok]
    nl = np.bincount(h[keep['pL'][ok] >= keep['thrL'][ok]], minlength=n_h)
    ns = np.bincount(h[keep['pS'][ok] >= keep['thrS'][ok]], minlength=n_h)
    return (nl - ns).astype(np.float64)


def stage_f(q, M, Xh, hs, cols_names, stance, grid0_ms, halves, boot_n=BOOT_N):
    """Stage F-R on the pooled out-of-sample hours (see the prereg section 3 / 9)."""
    hours = np.nonzero(np.isfinite(q) & np.isfinite(M))[0]
    if len(hours) < 500:
        return dict(passed=False, n=int(len(hours)), why='fewer than 500 out-of-sample hours')
    y = M[hours] > 0
    bt = None
    if 'btc_d_ema200' in cols_names:
        j = cols_names.index('btc_d_ema200')
        row = np.full(len(M), np.nan)
        row[hs] = Xh[:, j]
        bt = np.nan_to_num(row[hours], nan=0.0)
    base = {'train prior (constant)': np.zeros(len(hours)), 'sign of btc_d_ema200 (continuous)': bt if bt is not None else np.zeros(len(hours)), 'S0 stance (long - short signals)': stance[hours]}
    scores = dict(q=q[hours], **base)
    a_q = auc(q[hours], y)
    a_b = {nm: auc(s, y) for nm, s in base.items()}
    bs = block_boot_auc(scores, y, hours, n=boot_n)
    se = float(np.nanstd(bs['q'], ddof=1))
    t = (a_q - 0.5) / se if se > 0 else None
    best = max(a_b, key=lambda k: a_b[k])
    d = bs['q'] - bs[best]
    sd = float(np.nanstd(d, ddof=1))
    t_base = (a_q - a_b[best]) / sd if sd > 0 else None
    ha = _half_auc(q[hours], y, hours, grid0_ms, [k for k in halves])
    need = XR._need_pos(len(halves))
    pos = sum(1 for k in halves if ha.get(k) is not None and ha[k] > 0.5)
    ic = PS.spearman(q[hours], M[hours])
    passed = bool(a_q >= AUC_GATE and t is not None and t >= T_GATE and pos >= need and a_q - a_b[best] >= BASE_MARGIN and t_base is not None and t_base >= T_BASE)
    return dict(passed=passed, n=int(len(hours)), auc=a_q, se=se, t=t, ic=ic, base=a_b, best=best, t_base=t_base, halves=ha, halves_pos=int(pos), need=int(need), hours=hours)


# ------------------------------------------------------------------------------------------------ R1 and R2
def fold_of(h, folds):
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    return np.searchsorted(lows, np.asarray(h, dtype=np.int64), side='right') - 1


def r1_keep(h, side, q, info, folds):
    """A LONG is kept when q(h) >= the fold's train median of q, a SHORT when q(h) <= it; a missing q or fold information removes the signal (reported)."""
    f = fold_of(h, folds)
    m = np.array([info[x]['m'] if x in info else np.nan for x in f.tolist()])
    qq = np.asarray(q)[np.asarray(h, dtype=np.int64)]
    ok = np.isfinite(qq) & np.isfinite(m)
    keep = ok & (((side == 1) & (qq >= m)) | ((side == -1) & (qq <= m)))
    return keep, int((~ok).sum())


def agree_of(T, q, info):
    """+1 when the trade's side matches the extreme tercile of q at its signal hour (long in the top train tercile / short in the bottom one), -1 when opposed, 0 otherwise."""
    qq = np.asarray(q)[T['h']]
    lo = np.array([info[x]['cuts'][0] if x in info else np.nan for x in T['fold'].tolist()])
    hi = np.array([info[x]['cuts'][1] if x in info else np.nan for x in T['fold'].tolist()])
    up = np.isfinite(qq) & (qq >= hi)
    dn = np.isfinite(qq) & (qq <= lo)
    return np.where(up, 1.0, np.where(dn, -1.0, 0.0)) * T['side']


def fit_and_size_r2(T, R, paths, folds, agree):
    """R2: the RM1 machinery with ONE component, mult = 1 + a x agree, a in GRID_A chosen per fold on the earlier folds' CLOSED trades (>= 300, else flat), calibrated to mean 1, the same clip, room and
    purge (S1.fit_and_size). Returns (w, info)."""
    n = len(R)
    fold = T['fold']
    m_static = np.ones(n)
    chosen = {}
    for f in sorted(set(int(x) for x in fold)):
        te = np.nonzero(fold == f)[0]
        ea = np.nonzero((fold < f) & (T['h'] + T['hold'] <= int(folds[f][0])))[0]
        if len(ea) < S1.MIN_FIT_TRADES:
            chosen[f] = dict(a=0.0, n_fit=int(len(ea)), fitted=False)
            continue
        Te = {k: (v[ea] if isinstance(v, np.ndarray) and len(v) == n else v) for k, v in T.items()}
        Re, Pe = R[ea], [paths[i] for i in ea]
        best, best_cal = 0.0, -np.inf
        for a in GRID_A:
            ms = 1.0 + a * agree[ea]
            c = S1.calibrate(ms)
            we, _, _, _ = S1.size_seq(Te, Re, Pe, c * ms, 0.0)
            ret, dd = XR.equity(Te['h'], Te['hold'], Re, S1.RISK, weight=we)
            cal = ret / abs(dd) if dd < 0 else (ret * 1e6 if ret > 0 else 0.0)
            if cal > best_cal + 1e-12:
                best, best_cal = a, cal
        c = S1.calibrate(1.0 + best * agree[ea])
        m_static[te] = c * (1.0 + best * agree[te])
        chosen[f] = dict(a=best, n_fit=int(len(ea)), fitted=True, c=round(float(c), 4), calmar=round(float(best_cal), 3))
    w, md, dd, clipped = S1.size_seq(T, R, paths, m_static, 0.0)
    assert len(w) == n and np.all(w >= -1e-9) and np.all(w <= S1.W_HI + 1e-9), 'R2 invariant: per-trade risk range'
    h, hold = T['h'], T['hold']
    for i in range(n):
        open_w = sum(w[j] for j in range(i) if h[j] + hold[j] > h[i])
        if open_w + w[i] > S1.OPEN_ROOM_W + 1e-9:
            raise AssertionError(f'R2 invariant: total open risk {open_w + w[i]:.3f} x 0.35 % at trade {i}')
    return w, dict(chosen=chosen, room_clipped=int(clipped), below_floor=int((w < S1.W_LO - 1e-9).sum()))


# ------------------------------------------------------------------------------------------------ the runner
def run_rmodel(D, raw, grid0_ms, folds, cfg, tier_usd, stress, wf_fn, halves, fut, lo_h, n_windows=N_WINDOWS, step_h=None, expect=S1.F0_EXPECT, seeds=S1.ROB_SEEDS, log=print):
    """wf_fn(shift_h, seed, keep, s_gate) -> (signals with score_abs, folds_k). Returns (results, text lines). Raises RStop on a failed integrity check."""
    import spot_report as SRp
    if fut is None:
        raise RStop('R-model: the futures listing / volume is not available, so the control F0 cannot be built')
    step_h = SRp.STAB_STEP_H if step_h is None else step_h
    span_h = int(folds[-1][1] - folds[0][0])
    coins = D['coins']
    n_rows = len(D['hidx'])
    n_h = int(D['hidx'].max()) + 1
    t_start = time.time()
    r = S1.grid_returns(raw, coins, grid0_ms, n_h)
    bi = coins.index('BTCUSDT') if 'BTCUSDT' in coins else None
    btc_r = None if bi is None else np.nan_to_num(r[bi].astype(np.float64), nan=0.0)
    cols = market_columns(D)
    names = [D['feats'][j] for j in cols] if D.get('feats') else [str(j) for j in cols]
    if 'btc_d_ema200' not in names:
        raise RStop(f'R-model: the market-level columns detected do not include btc_d_ema200 ({names})')
    hs, Xh, bad = hourly_table(D, cols, n_h)
    thr = int(cfg.get('threads') or 2)
    M, M_btc, cnt = forward_targets(D, raw, grid0_ms, n_h, tier_usd)
    worst = float(bad.max()) if len(bad) else 0.0
    L = [f"R-MODEL ON PIT (pre-registered, research/PREREG_DRAFT_R_MODEL_REGIME.md v2 FINAL 2026-12-06; report only): commit {os.getenv('RAILWAY_GIT_COMMIT_SHA', 'local')[:12]}, input hash {S0.input_hash(D)}, "
         f"{n_rows} rows, {len(coins)} coins, {len(folds)} folds; control = F0 (futures-listed S0 book, CURRENT, cap 5, one per coin, c2 off, decision risk {S1.RISK * 100:g} %); {n_windows} paired refit windows + "
         f"seeds {', '.join(str(x) for x in seeds)} on window 0; STRESS = {stress:g} R per stop-loss exit.",
         f"R-model inputs: {len(names)} market-level columns ({', '.join(names)}); {len(hs)} hours with rows, {int(np.isfinite(M).sum())} with a 48 h target (equal-weight over >= {MIN_COINS} tier coins), "
         f"P(up) {float(np.nanmean(M[np.isfinite(M)] > 0)):.3f}, median coins per hour {int(np.median(cnt[np.isfinite(M)])) if np.isfinite(M).any() else 0}"]

    L.append(f"INTEGRITY R-0d (every chosen column is identical across the coins of an hour on ALL hours; share of hours where it is not, worst column) {worst:.4f} -> {'OK' if worst <= 0.01 else 'FAILED'}")
    if worst > 0.01 and expect:
        raise RStop(chr(10).join(L))

    def build(k, seed, full):
        t0 = time.time()
        keep = {c: np.full(n_rows, np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
        tr, fk = wf_fn(k * step_h, seed, keep, None)
        tm = dict(wf=time.time() - t0)
        q, info = walk_q(hs, Xh, M, fk, lo_h + k * step_h, seed=7 if seed is None else seed, threads=thr)
        tm['q'] = time.time() - t0 - tm['wf']
        books, summ, extra = {}, {}, {}
        sims = {a: PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
        r1_removed = None
        for a in sims:
            sA, mA = sims[a]
            sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
            n0 = PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
            books[('N0', a)] = n0
            kp, n_noq = r1_keep(sA['h'], sA['side'], q, info, fk)
            books[('R1', a)] = PS.variant(sA, mA, mask=sA['fok'] & kp, score=sA['score_abs'])
            if a == 'base':
                r1_removed = dict(n_noq=n_noq, removed=int((sA['fok'] & ~kp).sum()), total=int(sA['fok'].sum()), kp=kp, sA=sA, mA=mA)
        Tt = S1.trade_table(books[('N0', 'base')], r, btc_r, fk)
        tkb = Tt['tk']
        R_b = books[('N0', 'base')]['sim']['R'][tkb]
        P_b = [books[('N0', 'base')]['sim']['path'][i] for i in tkb]
        agree = agree_of(Tt, q, info)
        w, rinfo = fit_and_size_r2(Tt, R_b, P_b, fk, agree)
        if not np.array_equal(books[('N0', 'stress')]['tk'], books[('N0', 'base')]['tk']):
            raise RStop('R2: the stressed control took a different set of trades than the unstressed one (the weights are shared)')
        wbk = np.empty(len(w))
        wbk[Tt['o']] = w
        w_r = dict(R2=wbk, K0=np.full(len(w), float(w.mean())))
        gate = None
        if full:
            stance = stance_series(keep, D, tier_usd, n_h)
            gate = stage_f(q, M, Xh, hs, names, stance, grid0_ms, halves, boot_n=BOOT_N if full else 200)
        else:
            hrs = np.nonzero(np.isfinite(q) & np.isfinite(M))[0]
            gate = dict(auc=auc(q[hrs], M[hrs] > 0) if len(hrs) else None, n=int(len(hrs)))
        for a in ('base', 'stress'):
            for arm in ('N0', 'R1'):
                summ[(arm, a)] = S1._summ(books[(arm, a)])
            summ[('K0', a)] = S1._summ(books[('N0', a)], w_r['K0'])
            summ[('R2', a)] = S1._summ(books[('N0', a)], w_r['R2'])
        tm['rest'] = time.time() - t0 - tm['wf'] - tm['q']
        out = dict(summ=summ, gate=gate, rinfo=rinfo, seconds=int(time.time() - t0), parts=' / '.join(f'{k} {v:.0f} s' for k, v in tm.items()), keys=PS.taken_keys(books[('R1', 'base')]), q=q, info=info,
                   r1=dict(removed=r1_removed['removed'], total=r1_removed['total'], n_noq=r1_removed['n_noq']))
        if full:
            kp = r1_removed['kp']
            sA = r1_removed['sA']
            mA = r1_removed['mA']
            ok = sA['fok'] & ~kp & np.isfinite(mA['R'])
            out['removed_R'] = {sd: (float(mA['R'][ok & (sA['side'] == sd)].mean()) if (ok & (sA['side'] == sd)).any() else None, int((ok & (sA['side'] == sd)).sum())) for sd in (1, -1)}
            hb = np.nonzero(np.isfinite(q) & np.isfinite(M_btc))[0]
            out['btc_auc'] = auc(q[hb], M_btc[hb] > 0) if len(hb) else None
            out.update(books=books, w=w_r, T=Tt, fk=fk, M=M, stance=stance, agree=agree)
            if k == 0:
                aucs, bsh = [], None
                for sid in (1, 2, 3):
                    sh, _ = walk_q(hs, Xh, M, fk, lo_h, seed=7, shuffle=sid, threads=thr)
                    hrs = np.nonzero(np.isfinite(sh) & np.isfinite(M))[0]
                    aucs.append(auc(sh[hrs], M[hrs] > 0) if len(hrs) else None)
                    if bsh is None and len(hrs):
                        bsh = block_boot_auc(dict(q=sh[hrs]), M[hrs] > 0, hrs, n=CTRL_BOOT_N)['q']
                out['shuffle'] = dict(aucs=aucs, se=float(np.nanstd(bsh, ddof=1)) if bsh is not None else float('nan'))
        return out

    win, ctx0 = [], None
    for k in range(n_windows):
        c = build(k, None, k == 0)
        if k == 0:
            ctx0 = c
            n0 = c['summ'][('N0', 'base')]
            if expect:
                ok0 = abs(n0['n'] - expect['n']) <= expect['n_tol'] and abs(n0['mean'] - expect['mean']) <= expect['mean_tol']
                L.append(f"INTEGRITY R-0a (the control reproduces F0 of the P-series: n {expect['n']} +-{expect['n_tol']}, mean R {expect['mean']:+.4f} +-{expect['mean_tol']}): n {n0['n']}, "
                         f"mean R {n0['mean']:+.4f} -> {'OK' if ok0 else 'FAILED'}")
                if not ok0:
                    raise RStop('\n'.join(L))
            else:
                L.append('INTEGRITY R-0a: SKIPPED (tests only)')
            same_folds = [tuple(f) for f in c['fk']] == [tuple(f) for f in folds]
            L.append(f"INTEGRITY R-0b (the R-model's folds are S0's: {len(folds)} folds, same boundaries) -> {'OK' if same_folds else 'FAILED'}")
            if not same_folds and expect:
                raise RStop('\n'.join(L))
            sh = c['shuffle']
            av = [x for x in sh['aucs'] if x is not None]
            mean_sh = float(np.mean(av)) if av else None
            tol = max(SHUFFLE_TOL, 3 * (sh['se'] if np.isfinite(sh['se']) else 0.0))
            ok_sh = mean_sh is not None and abs(mean_sh - 0.5) <= tol
            L.append(f"INTEGRITY R-0c (3 shuffled-TRAIN-label refits, same code path: out-of-sample AUC {', '.join('n/a' if x is None else format(x, '.4f') for x in sh['aucs'])}, mean "
                     f"{'n/a' if mean_sh is None else format(mean_sh, '.4f')}, block SE {sh['se']:.4f}, tolerance +-{tol:.4f}; a leak shows as an AUC far from 0.5) -> {'OK' if ok_sh else 'FAILED'}")
            if not ok_sh:
                raise RStop(chr(10).join(L))
        win.append(dict(k=k, summ=c['summ'], seconds=c['seconds'], keys=c['keys'], gate=c['gate'], q=c.get('q'), r1=c['r1']))
        g = c['gate']
        log(f"  R-model window {k + 1}/{n_windows} (shift {k * step_h / 24.0:g} d): AUC {None if g.get('auc') is None else round(g['auc'], 4)} | N0 {c['summ'][('N0', 'base')]['mean']:+.4f} "
            f"R1 {None if c['summ'][('R1', 'base')] is None else round(c['summ'][('R1', 'base')]['mean'], 4)} | R2 dd {c['summ'][('R2', 'base')]['dd']:+.3f} vs K0 {c['summ'][('K0', 'base')]['dd']:+.3f} | {c['seconds']} s ({c['parts']})")
        if k:
            c.pop('q', None)
            del c
    rob = {}
    for sd in seeds:
        try:
            c = build(0, sd, False)
            rob[sd] = dict(summ=c['summ'], gate=c['gate'], r1=c['r1'])
            log(f"  R-model seed {sd} window 0: AUC {None if c['gate'].get('auc') is None else round(c['gate']['auc'], 4)} | N0 {c['summ'][('N0', 'base')]['mean']:+.4f} | {c['seconds']} s")
            del c
        except Exception as e:  # noqa: BLE001
            rob[sd] = dict(error=f'{e.__class__.__name__}: {str(e)[:160]}')
    return _report(L, ctx0, win, rob, D, grid0_ms, folds, halves, span_h, stress, seeds, n_windows, t_start)


def _report(L, ctx0, win, rob, D, grid0_ms, folds, halves, span_h, stress, seeds, n_windows, t_start):
    books, T, g = ctx0['books'], ctx0['T'], ctx0['gate']
    res = dict(stress=float(stress), halves=list(halves))
    # ---- Stage F-R
    L.append(f"STAGE F-R (skill gate, prereg section 3): {g['n']} out-of-sample hours, 7-day-block bootstrap ({BOOT_N} draws)")
    if g.get('base') is not None:
        L.append(f"  F-R1: AUC {g['auc']:.4f} (SE {g['se']:.4f}, t {g['t']:+.2f}), rank IC vs M48 {g['ic']}, half-years with AUC > 0.5: {g['halves_pos']}/{len(halves)} (need {g['need']}); by half: "
                 + ' '.join(f"{k} {None if v is None else round(v, 3)}" for k, v in g['halves'].items()))
        L.append('  F-R2 baselines: ' + '; '.join(f"{nm} AUC {v:.4f}" for nm, v in g['base'].items()) + f"; best = {g['best']}, q - best = {g['auc'] - g['base'][g['best']]:+.4f}, paired t {g['t_base']:+.2f}")
    else:
        L.append(f"  not computed: {g.get('why', 'no result')}")
    f_pass = bool(g.get('passed'))
    L.append(f"  STAGE F-R: {'PASSED (2 trials)' if f_pass else 'NOT PASSED -> the R-model STOPS (NEEDS DECISION): that is the answer; the trading arms R1 / R2 are NOT READ'}")
    res['stage_f'] = dict(passed=f_pass, auc=g.get('auc'), t=g.get('t'), t_base=g.get('t_base'))
    hr = []
    for w_ in win:
        gg = w_['gate']
        hr.append(None if gg.get('auc') is None else round(gg['auc'], 4))
    L.append(f"  AUC per refit window (report): {hr}")
    # ---- report-only: calibration, terciles, BTC-48h
    q, M = ctx0['q'], ctx0['M']
    hrs = g.get('hours')
    if hrs is not None and len(hrs) > 100:
        qq, yy = q[hrs], (M[hrs] > 0).astype(float)
        edges = np.quantile(qq, np.linspace(0, 1, 11))
        dec = np.clip(np.searchsorted(edges, qq, side='right') - 1, 0, 9)
        L.append('  calibration by decile of q (mean q -> share up, n): ' + '; '.join(f"{float(qq[dec == d].mean()):.2f}->{float(yy[dec == d].mean()):.2f} ({int((dec == d).sum())})" for d in range(10) if (dec == d).any()))
        L.append(f"  correlation of q with S0's net stance (long - short signals): {float(np.corrcoef(qq, ctx0['stance'][hrs])[0, 1]):+.3f}")
    fi = ctx0['fk']
    parts = []
    for f_, (lo_, hi_) in enumerate(fi):
        inf = ctx0['info'].get(f_)
        qs = q[lo_:hi_]
        qs = qs[np.isfinite(qs)]
        if inf is not None and len(qs):
            parts.append(f"fold {f_}: q >= train median {float((qs >= inf['m']).mean()):.2f}, top tercile {float((qs >= inf['cuts'][1]).mean()):.2f}, bottom {float((qs <= inf['cuts'][0]).mean()):.2f}")
    L.append('  share of out-of-sample hours by the train cut-offs (a value near 0 or 1 = R1 / R2 become a one-sided regime bet; report): ' + '; '.join(parts))
    ba = ctx0.get('btc_auc')
    L.append(f"  BTC-48h direction printed alongside (report only, no gate): AUC of q vs sign(BTC 48 h return) {None if ba is None else round(ba, 4)}")
    if not f_pass:
        L.append('R1 / R2: NOT READ (stage F-R not passed)')
        L.append('RMODEL VERDICTS: Stage F-R NOT PASSED | R1 NOT READ | R2 NOT READ')
        res['verdicts'] = dict(r1='NOT READ', r2_rr='NOT READ', r2_imp='NOT READ')
        res['seconds'] = int(time.time() - t_start)
        _seeds_block(L, win, rob, seeds, n_windows, False)
        return res, L
    import spot_report as SRp  # noqa: F401
    stats = {}
    for a in ('base', 'stress'):
        stats[('N0', a)] = S1.book_stats(books[('N0', a)], grid0_ms, span_h, halves)
        stats[('R1', a)] = S1.book_stats(books[('R1', a)], grid0_ms, span_h, halves)
        for arm in ('K0', 'R2'):
            stats[(arm, a)] = S1.book_stats(books[('N0', a)], grid0_ms, span_h, halves, ctx0['w'][arm])
    rem = ctx0['removed_R']
    L.append(f"R1 removes {ctx0['r1']['removed']} of {ctx0['r1']['total']} futures-listed signals (no q available for {ctx0['r1']['n_noq']}); mean R of the removed ones: longs {rem[1][0]} (n {rem[1][1]}), shorts {rem[-1][0]} (n {rem[-1][1]})")
    for a in ('base', 'stress'):
        L.append(f'-- {"unstressed" if a == "base" else "STRESS " + format(stress, "g") + " R"} --')
        for arm, nm in (('N0', 'N0 = F0 control'), ('R1', 'R1 filter'), ('K0', "K0 flat at R2's realised mean risk"), ('R2', 'R2 size input')):
            s_ = stats[(arm, a)]
            if s_ is None:
                L.append(f'  {nm}: no trade')
                continue
            L.append(PS._fmt_stats(nm, s_) + (f"; realised mean risk {s_['w_mean'] * S1.RISK * 100:.3f} %" if s_.get('w_mean') is not None else ''))

    def wins(arm, a, key):
        out = []
        for w_ in win:
            x, c = w_['summ'].get((arm, a)), w_['summ'].get(('K0' if arm == 'R2' else 'N0', a))
            out.append(None if x is None or c is None else (x[key] - c[key]))
        return out

    boots1, bootsr = {}, {}
    for a in ('base', 'stress'):
        if stats[('R1', a)] is not None:
            boots1[a] = S0.paired_block_boot(books[('R1', a)], books[('N0', a)], span_h, seed=S1.BOOT_SEED)
        Rt = books[('N0', a)]['sim']['R'][T['tk']]
        wt = ctx0['w']['R2'][T['o']]
        dd, rt = S1.boot_equity(dict(h=T['h'], hold=T['hold'], R=Rt, w=wt), dict(h=T['h'], hold=T['hold'], R=Rt, w=np.full(len(wt), float(wt.mean()))), span_h)
        bootsr[a] = S1.boot_summary(dd, rt)
    holm = {}
    for a in ('base', 'stress'):
        p1 = 1.0 if a not in boots1 or boots1[a]['p'] is None else boots1[a]['p']
        holm[a] = XR.holm([p1, bootsr[a]['p_dd'], bootsr[a]['p_ret']])[0]
    ci, cr, cm = {}, {}, {}
    if 'base' in boots1:
        L.append('== R1 vs N0 (own portfolio) ==')
    for a in ('base', 'stress'):
        if a not in boots1:
            continue
        bt_ = boots1[a]
        wd = wins('R1', a, 'mean')
        ci[a], _ = PS.crit_imp(stats[('R1', a)], stats[('N0', a)], bt_, float(holm[a][0]), halves, [None if d is None else round(d, 4) for d in wd])
        L.append(f"  {a}: mean R diff {bt_['diff']} (paired 7-day-block SE {bt_['se']}, t {bt_['t']}, 95 % [{bt_['lo95']} .. {bt_['hi95']}]), Holm p IMPROVEMENT {float(holm[a][0]):.4f}")
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in ci[a].items()))
    wd0 = [d for d in wins('R1', 'base', 'mean') if d is not None]
    if wd0:
        L.append(f"    windows (R1 - N0 mean R): {' '.join(f'{d:+.4f}' for d in wd0)}; refit spread min {min(wd0):+.4f} / median {float(np.median(wd0)):+.4f} / max {max(wd0):+.4f}"
                 + (' -> NOT distinguishable from refit noise' if 'base' in boots1 and boots1['base']['diff'] is not None and abs(boots1['base']['diff']) < max(wd0) - min(wd0) else ''))
    v_r1 = PS.verdict('imp', ci['base'], ci['stress'], boots1['base']) if 'base' in ci and 'stress' in ci else 'NO TRADE'
    L.append(f'  VERDICT R1 IMPROVEMENT: {v_r1}')
    ch = ctx0['rinfo']['chosen']
    L.append('== R2 (size input: 1 + a x agree, equal REALISED mean risk) vs K0 (flat at that mean) ==')
    L.append('  a per fold, chosen on the earlier folds only (flat until 300 earlier closed trades): ' + '; '.join(f"fold {f}: {c['a'] if c['fitted'] else 'flat'} (n_fit {c['n_fit']})" for f, c in sorted(ch.items())))
    wR = ctx0['w']['R2']
    ag = ctx0['agree']
    L.append(f"  realised mean risk R2 {float(wR.mean()) * S1.RISK * 100:.3f} %; multiplier min {wR.min():.2f} / median {np.median(wR):.2f} / max {wR.max():.2f}; agree +1 {int((ag > 0).sum())} / 0 {int((ag == 0).sum())} / -1 {int((ag < 0).sum())} trades; "
             f"room-clipped {ctx0['rinfo']['room_clipped']}")
    for a in ('base', 'stress'):
        sa, sc = stats[('R2', a)], stats[('K0', a)]
        Rt = books[('N0', a)]['sim']['R'][T['tk']]
        wt = ctx0['w']['R2'][T['o']]
        ha = S1.half_returns(T['h'], T['hold'], Rt, wt, grid0_ms, halves)
        hc = S1.half_returns(T['h'], T['hold'], Rt, np.full(len(wt), float(wt.mean())), grid0_ms, halves)
        cr[a], _ = S1.crit_rr('rm1', sa, sc, bootsr[a], ha, hc, wins('R2', a, 'dd'), halves)
        cm[a], _ = S1.crit_imp_rm1(sa, sc, ha, hc, wins('R2', a, 'ret'), halves)
        ca, cc = sa['cells'][S1.CELL], sc['cells'][S1.CELL]
        L.append(f"  {a}: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %; bootstrap maxDD diff median {bootsr[a]['dd_median']:+.4f}, "
                 f"5 % quantile {bootsr[a]['dd_q05']:+.4f}; Holm p RISK REDUCTION {float(holm[a][1]):.4f}, IMPROVEMENT {float(holm[a][2]):.4f}")
        L.append('    RISK REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cr[a].items()))
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cm[a].items()))
    v_rr = S1._pass(cr['base'], cr['stress'])
    v_im = S1._pass(cm['base'], cm['stress'])
    L.append(f'  VERDICT R2 RISK REDUCTION: {v_rr} | IMPROVEMENT: {v_im}')
    # ---- stability of the R1-kept sets across windows (report)
    jac = PS.jaccard_mean([w_['keys'] for w_ in win], int(folds[0][0]), int(folds[-1][1]))
    L.append(f'STABILITY (report): Jaccard of the R1 taken sets across the {len(win)} windows {jac}')
    _seeds_block(L, win, rob, seeds, n_windows, True)
    L.append(f"RMODEL VERDICTS: Stage F-R PASSED | R1 IMPROVEMENT {v_r1.split(' (')[0]} | R2 RISK REDUCTION {v_rr.split(' (')[0]} / IMPROVEMENT {v_im.split(' (')[0]}")
    res['verdicts'] = dict(r1=v_r1, r2_rr=v_rr, r2_imp=v_im)
    res['seconds'] = int(time.time() - t_start)
    return res, L


def _seeds_block(L, win, rob, seeds, n_windows, f_pass):
    L.append(f'MULTI-SEED CHECK (report only; the verdicts above are seed 7 x {n_windows} windows; window 0 refit with each seed, S0 and the R-model):')
    for sd, x in [(7, dict(summ=win[0]['summ'], gate=win[0]['gate'], r1=win[0]['r1']))] + list(rob.items()):
        if 'error' in x:
            L.append(f'  seed {sd}: NOT AVAILABLE ({x["error"]})')
            continue
        sm, gg = x['summ'], x['gate']
        parts = [f"AUC {None if gg.get('auc') is None else round(gg['auc'], 4)}", f"N0 mean R {sm[('N0', 'base')]['mean']:+.4f} (n {sm[('N0', 'base')]['n']})"]
        if f_pass and sm.get(('R1', 'base')):
            parts.append(f"R1 - N0 {sm[('R1', 'base')]['mean'] - sm[('N0', 'base')]['mean']:+.4f} R (R1 removed {x['r1']['removed']})")
        if f_pass and sm.get(('R2', 'base')):
            parts.append(f"R2 - K0 maxDD {(sm[('R2', 'base')]['dd'] - sm[('K0', 'base')]['dd']) * 100:+.1f} pts, return {(sm[('R2', 'base')]['ret'] - sm[('K0', 'base')]['ret']) * 100:+.1f} pts")
        L.append(f'  seed {sd}: ' + '; '.join(parts))
