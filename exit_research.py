"""T2.0 / T2.1 exit-rules research (RESEARCH ONLY: pure numpy functions, no network, no keys, never imports bot.py / execution / trades).

Pre-registered in PROGRESS.md ("T2.0 / T2.1 - EXIT RULES RESEARCH", FROZEN 2026-11-17). Driven by train_futures.stage_G; every function here is deterministic
and works on in-memory arrays so the unit tests can prove it on synthetic data.

Conventions (identical to features.labels, the label the walk-forward trades on):
  * the signal is read at the CLOSE of bar i; the trade enters at the OPEN of bar i+1 (e = o[i+1]); risk = SL_ATR * ATR14[i]; SL = e -/+ risk;
  * a bar is processed SL first, then the take-profit legs in order (an SL and a TP inside one bar = the SL), fills at min/max(open, level);
  * the time exit is the CLOSE of the bar number MAXB (48);
  * cost = COST * (entry + exit) per leg, in R: label cost 0.0008 of price on both sides;
  * an EARLY (rule) exit is decided at the CLOSE of bar t using only information up to bar t, executes at the OPEN of bar t+1 and pays one extra taker
    side EXTRA * exit price (0.0004 of price) on the remaining fraction.
"""
import numpy as np

SL_ATR, MAXB, COST, EXTRA = 2.0, 48, 0.0008, 0.0004
STOP_SLIP_R = 0.0                                         # extra stop-market slippage, in R of the ORIGINAL risk, charged on the fraction closed by a stop-loss exit (0 = the frozen research convention; a STRESS sensitivity, set by the report jobs, never a default)
# plans as (fraction, TP distance in ATR): 1R = 2 ATR. CURRENT = 0.5 at 2R + 0.5 at 3R, TP1 = everything at 1R, LABEL = the walk-forward label (single TP at 2R).
PLANS = {'CURRENT': ((0.5, 4.0), (0.5, 6.0)), 'TP1': ((1.0, 2.0),), 'LABEL': ((1.0, 4.0),)}
BASELINES = ('CURRENT', 'TP1')
HALF_RULE_OFFSET = 0.0                                   # a2: exit when the own-side prediction is below this (fixed, not tuned)
BTC_K = (2.0, 3.0, 4.0)
BTC_W = (1, 3)
# the 10 pre-registered rules, in report order
RULES = ('a1', 'a2', 'b1', 'b2', 'b3', 'b4', 'b5', 'b6', 'c1', 'c2')
PER_TRADE_RULES = RULES[:8]
BTC_GRID = {f'b{n + 1}': (w, k) for n, (w, k) in enumerate((w, k) for w in BTC_W for k in BTC_K)}      # b1..b3 = w 1 (k 2,3,4); b4..b6 = w 3
BOOT_SEED, BOOT_BLOCK_H, BOOT_N = 20261117, 168, 2000


# ------------------------------------------------------------------------------------------------ one trade
def simulate(o, h, l, c, i, atr_i, side, legs, rule=None, cost=COST, extra=EXTRA, maxb=MAXB, stop_slip=None):
    """Simulates ONE trade on bars o,h,l,c (float arrays of one coin), signal bar i, entry at o[i+1].
    legs: ((fraction, tp_atr), ...). rule(m) -> bool, evaluated after bar m (j = i+m) was processed and the trade is still open; it may only use
    information up to the close of bar j.
    Returns dict(R, hold, fired, exit_now, path):
      R        net R (all legs, label cost, extra taker cost on a rule exit)
      hold     bars occupied (label HL/HS semantics; a rule exit at the open of bar j+1 occupied bars i+1..j)
      ehold    the bar at which the result is realised in the equity curves (= hold, but hold+1 for a rule exit: it is only known at the open of j+1)
      fired    True if `rule` closed the trade
      exit_now R if the remaining position were closed at the open of the next bar after each open-bar m = 1..  (the oracle's choices)
      path     net R marked at the close of every bar the trade was open for (banked legs + remaining mark), for the mark-to-market equity."""
    s = 1 if side > 0 else -1
    slip = STOP_SLIP_R if stop_slip is None else float(stop_slip)
    e = float(o[i + 1])
    atr_i = float(atr_i)
    risk = SL_ATR * atr_i
    sl = e - s * risk
    tps = [e + s * m * atr_i for _, m in legs]
    fr = [f for f, _ in legs]
    done = [False] * len(legs)
    rem, banked = 1.0, 0.0
    exit_now, path = [], []
    fired = False
    hold = 0
    tfrac = 0.0                                          # fraction still open and closed by the 48 h TIME exit (the delisting sensitivity of the PIT report needs it; never used by a result)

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
            tfrac = rem
            rem = 0.0
            path.append(banked)
            break
        path.append(banked + leg_net(rem, c[j]))
        x = float(o[j + 1])
        exit_now.append(banked + leg_net(rem, x, extra_side=True))
        if rule is not None and rule(m):
            banked += leg_net(rem, x, extra_side=True)
            rem = 0.0
            fired = True
            path.append(banked)                          # the realised value (known only at the OPEN of bar j+1) is the LAST point: the close mark of bar j stays unrealised
            break
    # `hold` = bars occupied (portfolio occupancy: a re-entry at the open of j+1 is allowed); `ehold` = the bar at which the result is REALISED in the equity curves
    return dict(R=float(banked), hold=int(hold), ehold=int(hold) + (1 if fired else 0), fired=fired, exit_now=exit_now, path=path, tfrac=float(tfrac))


def rule_a1(p_opp, thr_opp):
    """Exit when the OPPOSITE side's score is over its fold threshold. p_opp/thr_opp: arrays indexed by m (NaN = no row that hour: no decision)."""
    def r(m):
        return bool(m < len(p_opp) and np.isfinite(p_opp[m]) and np.isfinite(thr_opp[m]) and p_opp[m] >= thr_opp[m])
    return r


def rule_a2(p_own, floor=HALF_RULE_OFFSET):
    """Exit when the own-side prediction is below `floor` (0.0 = the model no longer expects a positive R)."""
    def r(m):
        return bool(m < len(p_own) and np.isfinite(p_own[m]) and p_own[m] < floor)
    return r


def rule_b(move_against):
    """BTC shock: move_against[m] = BTC's move AGAINST our direction over the last w closed bars at bar i+m, in BTC ATR14 units; fire when > k.
    Returns a factory taking k."""
    def make(k):
        def r(m):
            return bool(m < len(move_against) and np.isfinite(move_against[m]) and move_against[m] > k)
        return r
    return make


def btc_move_against(btc_c, btc_atr, t_idx, side, w):
    """BTC move against `side` over the last w bars at bar index t_idx (arrays of BTC closes / ATR14; only indexes <= t_idx are read)."""
    if t_idx - w < 0 or t_idx >= len(btc_c) or not np.isfinite(btc_atr[t_idx]) or btc_atr[t_idx] <= 0:
        return np.nan
    return float(side * (btc_c[t_idx - w] - btc_c[t_idx]) / btc_atr[t_idx])


# ------------------------------------------------------------------------------------------------ portfolio
def portfolio(h, cid, hold, score, side=None, cap=5, cap_same=None):
    """Same order/rules as wf_futures.simulate_portfolio (signal hour ascending, score descending, coin id; one position per coin; cap concurrent)
    plus optional `cap_same`: a signal whose direction already has cap_same open positions is NOT opened (rule c1). Returns the taken mask."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    open_pos = []                                       # [(last_bar, cid, side)]
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        if cap_same is not None and sum(1 for p in open_pos if p[2] == side[i]) >= cap_same:
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i]), int(side[i]) if side is not None else 0))
    return taken


def same_direction_weights(h, hold, side, cap_same=3, half=0.5, cid=None, score=None):
    """Rule c2: among the TAKEN trades, in the portfolio's own order (signal hour, score descending, coin id), the 4th, 5th... concurrent trade in the same
    direction is opened at `half` size."""
    w = np.ones(len(h))
    order = np.lexsort((np.zeros(len(h)) if cid is None else cid, np.zeros(len(h)) if score is None else -np.asarray(score), h))
    open_pos = []                                       # [(last_bar, side)]
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if sum(1 for p in open_pos if p[1] == side[i]) >= cap_same:
            w[i] = half
        open_pos.append((int(h[i] + hold[i]), int(side[i])))
    return w


def equity(h, hold, R, risk=0.0025, weight=None):
    """Compounding equity on exit order: (total return, maxDD as a negative fraction, curve). weight scales the risk of each trade (c2)."""
    h, hold, R = np.asarray(h), np.asarray(hold), np.asarray(R, dtype=np.float64)
    if len(R) == 0:
        return 0.0, 0.0
    w = np.ones(len(R)) if weight is None else np.asarray(weight, dtype=np.float64)
    o = np.argsort(h + hold, kind='stable')
    eq = np.cumprod(1.0 + risk * w[o] * R[o])
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    return float(eq[-1] - 1.0), float(np.min(eq / peak - 1.0))


def mtm_maxdd(h, hold, R, paths, risk=0.0025, weight=None):
    """Mark-to-market maxDD from the REAL per-bar paths (bar closes): realised closes compounded x (1 + risk * sum of the open trades' marks)."""
    h, hold, R = np.asarray(h, dtype=np.int64), np.asarray(hold, dtype=np.int64), np.asarray(R, dtype=np.float64)
    n_tr = len(R)
    if n_tr == 0:
        return 0.0
    w = np.ones(n_tr) if weight is None else np.asarray(weight, dtype=np.float64)
    t0, t1 = int(h.min()) + 1, int((h + hold).max())
    n = t1 - t0 + 1
    unreal = np.zeros(n)
    logf = np.zeros(n)
    for i in range(n_tr):
        p = paths[i]
        e = int(h[i]) + 1
        for k in range(len(p) - 1):                     # the last path point is the exit bar itself: realised, not unrealised
            idx = e + k - t0
            if 0 <= idx < n:
                unreal[idx] += w[i] * p[k]
        x = int(h[i] + hold[i])
        logf[x - t0] += np.log(max(1.0 + risk * w[i] * R[i], 1e-9))
    eq = np.exp(np.cumsum(logf)) * (1.0 + risk * unreal)
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    return float(np.min(eq / peak - 1.0))


# ------------------------------------------------------------------------------------------------ statistics
def paired(d):
    """mean, SE, t of paired differences d."""
    d = np.asarray(d, dtype=np.float64)
    n = len(d)
    if n < 2:
        return dict(n=n, mean=float(d.mean()) if n else np.nan, se=np.nan, t=np.nan)
    se = float(d.std(ddof=1) / np.sqrt(n))
    return dict(n=n, mean=float(d.mean()), se=se, t=float(d.mean() / se) if se > 0 else (np.inf if d.mean() != 0 else 0.0))


def welch(a, b):
    """Unpaired difference mean(a) - mean(b): mean, SE, t (rules c1/c2 change WHICH trades are taken)."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    if len(a) < 2 or len(b) < 2:
        return dict(n=len(a), mean=float(a.mean() - b.mean()) if len(a) and len(b) else np.nan, se=np.nan, t=np.nan)
    se = float(np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b)))
    d = float(a.mean() - b.mean())
    return dict(n=len(a), mean=d, se=se, t=d / se if se > 0 else (np.inf if d != 0 else 0.0))


def p_two_sided(t):
    """Two-sided normal p-value of t (n is in the thousands; the normal approximation is stated in the report)."""
    from math import erf, sqrt
    if t is None or not np.isfinite(t):
        return 0.0 if t is not None and np.isinf(t) else 1.0
    return float(1.0 - erf(abs(t) / sqrt(2.0)))


def holm(pvals, alpha=0.05):
    """Holm step-down on a list of p-values: returns (adjusted p list in the input order, reject list)."""
    p = np.asarray(pvals, dtype=np.float64)
    m = len(p)
    order = np.argsort(p)
    adj = np.empty(m)
    run = 0.0
    for rank, idx in enumerate(order):
        run = max(run, (m - rank) * p[idx])
        adj[idx] = min(1.0, run)
    return adj.tolist(), (adj < alpha).tolist()


def boot_maxdd_diff(hA, holdA, RA, wA, hB, holdB, RB, wB, span_h, risk=0.0025, n=BOOT_N, block=BOOT_BLOCK_H, seed=BOOT_SEED):
    """Block bootstrap (7-day blocks by ENTRY hour, fixed seed) of maxDD(A) - maxDD(B): both variants see the same resampled calendar blocks.
    Returns (median, lo95, hi95); a positive difference = A has the shallower drawdown."""
    rng = np.random.default_rng(seed)
    nb = max(1, int(np.ceil(span_h / block)))
    bA, bB = np.asarray(hA) // block, np.asarray(hB) // block
    base_a = {int(k): np.nonzero(bA == k)[0] for k in np.unique(bA)}
    base_b = {int(k): np.nonzero(bB == k)[0] for k in np.unique(bB)}
    keys = sorted(set(base_a) | set(base_b))
    if not keys:
        return (np.nan, np.nan, np.nan)
    diffs = []
    for _ in range(n):
        pick = rng.choice(keys, size=nb, replace=True)
        ia = np.concatenate([base_a.get(int(k), np.zeros(0, int)) for k in pick]) if len(pick) else np.zeros(0, int)
        ib = np.concatenate([base_b.get(int(k), np.zeros(0, int)) for k in pick]) if len(pick) else np.zeros(0, int)
        # resampled trades are re-timed back to back by their pick order so the equity curve is one continuous path
        sa = _retime(np.asarray(hA)[ia], np.asarray(holdA)[ia], pick, block, base_a, np.asarray(hA))
        sb = _retime(np.asarray(hB)[ib], np.asarray(holdB)[ib], pick, block, base_b, np.asarray(hB))
        _, da = equity(sa[0], sa[1], np.asarray(RA)[ia], risk, None if wA is None else np.asarray(wA)[ia])
        _, db = equity(sb[0], sb[1], np.asarray(RB)[ib], risk, None if wB is None else np.asarray(wB)[ib])
        diffs.append(da - db)
    d = np.asarray(diffs)
    return float(np.median(d)), float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))


def _retime(hh, hold, pick, block, base, hall):
    """Entry hours of the resampled trades shifted so block number r of the resample sits at r*block (keeps the order inside a block)."""
    out = []
    for r, k in enumerate(pick):
        idx = base.get(int(k))
        if idx is None or not len(idx):
            continue
        out.append(hall[idx] - int(k) * block + r * block)
    return (np.concatenate(out) if out else np.zeros(0, np.int64), hold)


def fmt_pct(x):
    return 'n/a' if x is None or not np.isfinite(x) else f'{x * 100:+.2f}%'


# ================================================================================================ the study (driven by train_futures.stage_G)
HOUR_MS = 3_600_000
HALF_KEYS = lambda t: (t.year.astype(str) + 'H' + ((t.month > 6) + 1).astype(str)).to_numpy()      # noqa: E731
ORACLE_STOP = 0.03                                      # T2.0: oracle uplift below this for BOTH baselines = STOP
A_MIN_DIFF, A_MAX_DD_WORSE, A_MAX_TRADES_DROP = 0.02, 0.01, 0.20
C_MIN_R_DIFF, C_MIN_DD_BETTER = -0.01, 0.02


def _locate(D_hidx, starts, ends, cid, h0, n=MAXB):
    """Row index of (cid, hour h0+m) for m = 0..n-1 (-1 where the coin has no row that hour). Rows of a coin are contiguous and time ordered."""
    s, e = starts[cid], ends[cid]
    hid = D_hidx[s:e]
    want = h0 + np.arange(n)
    pos = np.searchsorted(hid, want)
    ok = pos < len(hid)
    ok[ok] = hid[pos[ok]] == want[ok]
    out = np.full(n, -1, np.int64)
    out[ok] = s + pos[ok]
    return out


def _half_years(h, grid0_ms):
    import pandas as pd
    t = pd.to_datetime(grid0_ms + np.asarray(h, dtype=np.int64) * HOUR_MS, unit='ms')
    return HALF_KEYS(t)


def _need_pos(n_half):
    return 4 if n_half >= 5 else max(n_half - 1, 1)


def _stats(R):
    R = np.asarray(R, dtype=np.float64)
    n = len(R)
    if n == 0:
        return dict(n=0, mean=np.nan, se=np.nan, win=np.nan, pf=np.nan)
    gp, gl = R[R > 0].sum(), -R[R < 0].sum()
    return dict(n=n, mean=float(R.mean()), se=float(R.std(ddof=1) / np.sqrt(n)) if n > 1 else np.nan, win=float((R > 0).mean()),
                pf=float(gp / gl) if gl > 0 else np.inf)


def run_study(sig, rows, coin_loader, btc, grid0_ms, span_h, log=print, guard_fn=None):
    """sig: dict h, cid, side, score, vol (all test-fold signals of the primary tier, vol24 >= 10M$).
    rows: dict hidx, cid (the walk-forward rows, grouped by coin in time order) + pL, pS, thrL, thrS per row (NaN where the row was not a test row).
    coin_loader(cid) -> dense float64 [n,8] raw bars of that coin (t,o,h,l,c,bv,qv,filled) or None. btc: the BTCUSDT dense array.
    Returns (results dict, text report). Raises StudyStop('...') when a pre-registered STOP condition holds."""
    import features as F
    h, cid, side = np.asarray(sig['h'], dtype=np.int64), np.asarray(sig['cid'], dtype=np.int64), np.asarray(sig['side'], dtype=np.int64)
    score = np.asarray(sig['score'], dtype=np.float64)
    n = len(h)
    bounds = np.r_[0, np.nonzero(np.diff(rows['cid']))[0] + 1, len(rows['cid'])]
    starts, ends = {}, {}
    for a, b in zip(bounds[:-1], bounds[1:]):
        c0 = int(rows['cid'][a])
        if c0 in starts or (b - a > 1 and np.any(np.diff(np.asarray(rows['hidx'][a:b])) <= 0)):
            raise StudyStop(f'rows of coin {c0} are not one contiguous, strictly time-ordered block')
        starts[c0], ends[c0] = int(a), int(b)
    btc_t0 = int(btc[0, 0])
    btc_c = btc[:, 4].astype(np.float64)
    btc_atr = F.rma(F.tr(btc[:, 2].astype(np.float64), btc[:, 3].astype(np.float64), btc_c), 14)

    def coin_ctx(c):
        a = coin_loader(int(c))
        if a is None:
            return None
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        return dict(a=a, o=o, h=hi, l=lo, c=cl, atr=F.rma(F.tr(hi, lo, cl), 14))

    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}

    def bar_index(a, hh):
        return int((grid0_ms + int(hh) * HOUR_MS - int(a[0, 0])) // HOUR_MS)

    # ---- phase 1: the baselines on every signal (their holds decide who is taken)
    base = {p: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64)) for p in BASELINES}
    valid = np.zeros(n, bool)
    for c, idxs in by_coin.items():
        if guard_fn:
            guard_fn(f'G study phase 1 coin {c}')
        ctx = coin_ctx(c)
        if ctx is None:
            continue
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            if i < 0 or i + MAXB >= len(ctx['o']) or not np.isfinite(ctx['atr'][i]) or ctx['atr'][i] <= 0:
                continue
            valid[k] = True
            for p in BASELINES:
                r = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]), PLANS[p])
                base[p]['R'][k], base[p]['hold'][k] = r['R'], r['hold']
    n_dropped = int(n - valid.sum())
    log(f'  study: {int(valid.sum())} of {n} signals simulated ({n_dropped} dropped: data end within 48 bars / no ATR)')
    keep = np.nonzero(valid)[0]
    h, cid, side, score = h[keep], cid[keep], side[keep], score[keep]
    for p in BASELINES:
        base[p] = {k: v[keep] for k, v in base[p].items()}
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}
    n = len(h)

    taken, taken_c1 = {}, {}
    for p in BASELINES:
        taken[p] = portfolio(h, cid, base[p]['hold'], score, side)
        taken_c1[p] = portfolio(h, cid, base[p]['hold'], score, side, cap_same=3)
    need = np.zeros(n, bool)
    for p in BASELINES:
        need |= taken[p] | taken_c1[p]

    # ---- phase 2: per-trade rules, paths and the oracle on every trade that some comparison needs
    res = {p: {r: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64), ehold=np.zeros(n, np.int64), fired=np.zeros(n, bool), path=[None] * n) for r in ('base',) + PER_TRADE_RULES} for p in BASELINES}
    oracle = {p: np.full(n, np.nan) for p in BASELINES}
    sl_exit = {p: np.zeros(n, bool) for p in BASELINES}
    mfe = {p: np.full(n, np.nan) for p in BASELINES}
    avail = {p: np.full(n, np.nan) for p in BASELINES}                                # share of a trade's open hours that had a shard row (a1/a2 can only decide on those)
    flip = {p: np.full(n, np.nan) for p in BASELINES}         # (d) report only: the a1 exit followed by the OPPOSITE trade under the same plan
    for c, idxs in by_coin.items():
        idxs = idxs[need[idxs]]
        if not len(idxs):
            continue
        if guard_fn:
            guard_fn(f'G study phase 2 coin {c}')
        ctx = coin_ctx(c)
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            s = int(side[k])
            loc = _locate(rows['hidx'], starts, ends, int(c), int(h[k]))
            ok = loc >= 0
            def col(name):
                out = np.full(MAXB, np.nan)
                out[ok] = rows[name][loc[ok]]
                return out
            pL, pS, tL, tS = col('pL'), col('pS'), col('thrL'), col('thrS')
            own, opp, topp = (pL, pS, tS) if s == 1 else (pS, pL, tL)
            moves = {}
            for w in BTC_W:
                mv = np.full(MAXB, np.nan)
                for m in range(1, MAXB):
                    tj = int(ctx['a'][i + m, 0])
                    mv[m] = btc_move_against(btc_c, btc_atr, (tj - btc_t0) // HOUR_MS, s, w)
                moves[w] = mv
            rule_fns = {'a1': rule_a1(opp, topp), 'a2': rule_a2(own)}
            for name, (w, kk) in BTC_GRID.items():
                rule_fns[name] = rule_b(moves[w])(kk)
            for p in BASELINES:
                b = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], s, PLANS[p])
                for key, v in (('R', b['R']), ('hold', b['hold']), ('ehold', b['ehold']), ('fired', False), ('path', b['path'])):
                    res[p]['base'][key][k] = v
                avail[p][k] = float(np.mean(np.isfinite(own[1:max(b['hold'], 1)]))) if b['hold'] > 1 else 1.0
                oracle[p][k] = max([b['R']] + b['exit_now'])
                mfe[p][k] = max(b['path']) if b['path'] else 0.0
                sl_exit[p][k] = b['R'] < 0 and b['hold'] < MAXB
                for name in PER_TRADE_RULES:
                    r = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], s, PLANS[p], rule=rule_fns[name])
                    for key, v in (('R', r['R']), ('hold', r['hold']), ('ehold', r['ehold']), ('fired', r['fired']), ('path', r['path'])):
                        res[p][name][key][k] = v
                    if name == 'a1' and r['fired']:
                        j = i + r['hold']
                        if j + MAXB + 1 < len(ctx['o']) and np.isfinite(ctx['atr'][j]) and ctx['atr'][j] > 0:
                            nt = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], j, ctx['atr'][j], -s, PLANS[p])
                            flip[p][k] = r['R'] + nt['R']
    grid_half = _half_years(h, grid0_ms)
    out = dict(n_signals=int(n), n_dropped=n_dropped, baselines={})
    # integrity 3 (pre-registered): a rule that never fires is bit-identical to its baseline - on a real sample of the taken trades
    bad = checked3 = 0
    for c in sorted(by_coin):
        ks = [k for k in by_coin[c] if taken['CURRENT'][k] or taken['TP1'][k]]
        if not ks:
            continue
        ctx = coin_ctx(int(c))
        for k in ks:
            i = bar_index(ctx['a'], h[k])
            for p in BASELINES:
                if not taken[p][k]:
                    continue
                r0 = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]), PLANS[p])
                r1 = simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]), PLANS[p], rule=lambda m: False)
                b0 = res[p]['base']
                same = ((r0['R'], r0['hold'], r0['ehold'], r0['fired'], r0['path']) == (r1['R'], r1['hold'], r1['ehold'], r1['fired'], r1['path'])
                        and r0['R'] == b0['R'][k] and r0['hold'] == b0['hold'][k] and r0['ehold'] == b0['ehold'][k])
                bad += int(not same)
                checked3 += 1
    chk = range(checked3)
    out['integrity3'] = dict(checked=int(checked3), bad=bad)
    if bad:
        raise StudyStop(f'integrity check 3 failed: a never-firing rule differs from its baseline on {bad} of {checked3} trades')
    lines = [f'INTEGRITY 3 (never-firing rule == baseline, R/hold/ehold/fired/path, every taken trade of both plans): {checked3} checks, {bad} differences -> OK',
             f'EXIT RULES STUDY (pre-registered, PROGRESS.md T2.0/T2.1, frozen 2026-11-17): {n} signals (tier >= 10M$; {n_dropped} dropped before it), '
             f'{int(taken["CURRENT"].sum())} taken under CURRENT / {int(taken["TP1"].sum())} under TP1 (portfolio cap 5, one position per coin, risk 0.25 %)']
    # ---- T2.0 first
    uplift = {}
    for p in BASELINES:
        t = taken[p]
        d = oracle[p][t] - res[p]['base']['R'][t]
        uplift[p] = float(np.mean(d)) if len(d) else float('nan')
        sl = sl_exit[p][t]
        rev = float(np.mean(mfe[p][t][sl] >= 1.0)) if sl.any() else float('nan')
        lines.append(f'T2.0 {p}: baseline mean R {res[p]["base"]["R"][t].mean():+.3f} | ORACLE best-exit-hour uplift {uplift[p]:+.3f} R/trade (upper bound, exit cost included) | '
                     f'SL exits {int(sl.sum())}/{int(t.sum())}, of those {rev * 100:.0f} % had been >= +1R before the stop')
    out['t20'] = dict(uplift=uplift)
    if all((not np.isfinite(u)) or u < ORACLE_STOP for u in uplift.values()):
        lines.append(f'T2.0 STOP: the oracle uplift is below +{ORACLE_STOP:.2f} R for BOTH baselines -> NEEDS DECISION; the rules were NOT run.')
        out['stop'] = True
        return out, '\n'.join(lines)
    lines.append(f'T2.0 passes (an uplift >= +{ORACLE_STOP:.2f} R exists for at least one baseline); T2.1 follows.')
    # ---- T2.1
    p_all = {}
    for p in BASELINES:
        t_idx = np.nonzero(taken[p])[0]
        B = res[p]['base']
        span_months = max(span_h / 730.5, 1e-9)
        hy_t = grid_half[t_idx]
        halves = sorted(set(hy_t))
        base_ret, base_dd = equity(h[t_idx], B['ehold'][t_idx], B['R'][t_idx])
        base_mtm = mtm_maxdd(h[t_idx], B['ehold'][t_idx], B['R'][t_idx], [B['path'][k] for k in t_idx])
        sb = _stats(B['R'][t_idx])
        lines += ['', f'== baseline {p}: n {sb["n"]}, mean R {sb["mean"]:+.3f} (SE {sb["se"]:.3f}), win {sb["win"] * 100:.0f} %, PF {sb["pf"]:.2f}, return {base_ret * 100:+.1f} %, '
                       f'maxDD {base_dd * 100:.1f} %, MTM maxDD {base_mtm * 100:.1f} %, {sb["n"] / span_months:.1f} trades/month']
        lines.append('rule  n    meanR   diff   SE    t     Holm-p  fired  fired-diff  MTM-dd  verdict')
        tests = {}
        for name in PER_TRADE_RULES:
            Rr = res[p][name]
            d = Rr['R'][t_idx] - B['R'][t_idx]
            tests[name] = paired(d)
        # c1: a different set of trades (Welch); c2: the same set with half-size 4th/5th positions (mean R per trade is size-agnostic -> paired diff = 0)
        t1 = np.nonzero(taken_c1[p])[0]
        tests['c1'] = welch(B['R'][t1], B['R'][t_idx])
        w2 = same_direction_weights(h[t_idx], B['hold'][t_idx], side[t_idx], cid=cid[t_idx], score=score[t_idx])
        tests['c2'] = dict(n=len(t_idx), mean=0.0, se=0.0, t=0.0)
        pv = [p_two_sided(tests[r]['t']) for r in RULES]
        adj, _rej = holm(pv)
        holm_p = dict(zip(RULES, adj))
        rows_out = {}
        for name in PER_TRADE_RULES:
            Rr = res[p][name]
            d = tests[name]
            diff_i = Rr['R'][t_idx] - B['R'][t_idx]
            ret, dd = equity(h[t_idx], Rr['ehold'][t_idx], Rr['R'][t_idx])
            mtm = mtm_maxdd(h[t_idx], Rr['ehold'][t_idx], Rr['R'][t_idx], [Rr['path'][k] for k in t_idx])
            pos_h = sum(1 for hk in halves if diff_i[hy_t == hk].mean() > 0)
            sides_ok = all((diff_i[side[t_idx] == sd].mean() >= 0) for sd in (1, -1) if (side[t_idx] == sd).any())
            fired = Rr['fired'][t_idx]
            fd = float(diff_i[fired].mean()) if fired.any() else float('nan')
            crit = [d['mean'] >= A_MIN_DIFF, abs(d['mean']) >= 2 * d['se'] and d['t'] > 0 and holm_p[name] < 0.05, mtm >= base_mtm - A_MAX_DD_WORSE,
                    pos_h >= _need_pos(len(halves)), bool(sides_ok), True]            # (vi): same entries -> trade count unchanged
            verdict = 'IMPROVEMENT' if all(crit) else 'no evidence' if not crit[0] or not crit[1] else 'fails ' + ','.join(str(k + 1) for k, v in enumerate(crit) if not v)
            rows_out[name] = dict(diff=d['mean'], se=d['se'], t=d['t'], holm_p=holm_p[name], fired=float(fired.mean()), fired_diff=fd, mtm=mtm, crit=crit, verdict=verdict,
                                  ret=ret, maxdd=dd, pos_halves=pos_h, n_halves=len(halves))
            lines.append(f'{name:<4} {len(t_idx):>4} {Rr["R"][t_idx].mean():+.3f} {d["mean"]:+.3f} {d["se"]:.3f} {d["t"]:+.1f} {holm_p[name]:.3f} {fired.mean() * 100:5.1f} % '
                         f'{fd:+.3f} {mtm * 100:7.1f} %  {verdict}')
        # c1 / c2
        for name, tt, wts in (('c1', t1, None), ('c2', t_idx, w2)):
            Rr = B['R'][tt]
            ret, dd = equity(h[tt], B['ehold'][tt], Rr, weight=wts)
            mtm = mtm_maxdd(h[tt], B['ehold'][tt], Rr, [B['path'][k] for k in tt], weight=wts)
            calmar, base_calmar = ret / abs(mtm) if mtm else np.inf, base_ret / abs(base_mtm) if base_mtm else np.inf
            hy = grid_half[tt]
            pos_h = 0
            for hk in halves:
                sel = hy == hk
                if sel.any():
                    r_h, _ = equity(h[tt][sel], B['ehold'][tt][sel], Rr[sel], weight=None if wts is None else wts[sel])
                    pos_h += int(r_h > 0)
            bo = boot_maxdd_diff(h[tt], B['ehold'][tt], Rr, wts, h[t_idx], B['ehold'][t_idx], B['R'][t_idx], None, span_h)
            d = tests[name]
            crit = [d['mean'] >= C_MIN_R_DIFF, (mtm - base_mtm) >= C_MIN_DD_BETTER and bo[0] >= C_MIN_DD_BETTER, calmar > base_calmar,
                    pos_h >= _need_pos(len(halves)), True]
            verdict = 'IMPROVEMENT' if all(crit) else 'no evidence' if not crit[1] else 'fails ' + ','.join(f'c-{["i", "ii", "iii", "iv", "v"][k]}' for k, v in enumerate(crit) if not v)
            rows_out[name] = dict(diff=d['mean'], se=d['se'], t=d['t'], holm_p=holm_p[name], mtm=mtm, calmar=calmar, base_calmar=base_calmar, boot=bo, crit=crit,
                                  verdict=verdict, ret=ret, maxdd=dd, n=len(tt), pos_halves=pos_h, n_halves=len(halves))
            lines.append(f'{name:<4} {len(tt):>4} {Rr.mean():+.3f} {d["mean"]:+.3f} {d["se"]:.3f} {d["t"]:+.1f} {holm_p[name]:.3f}   -   -      {mtm * 100:7.1f} %  '
                         f'{verdict} | Calmar {calmar:.2f} vs {base_calmar:.2f} | MTM maxDD diff {(mtm - base_mtm) * 100:+.1f} pt, bootstrap maxDD diff median {bo[0] * 100:+.1f} '
                         f'[{bo[1] * 100:+.1f}, {bo[2] * 100:+.1f}] pt')
        out['baselines'][p] = dict(n=int(len(t_idx)), mean=sb['mean'], maxdd=base_dd, mtm=base_mtm, rows=rows_out)
        # robustness for a1/a2 (declared caveat): the same paired comparison on trades whose open hours ALL had a shard row
        full = avail[p][t_idx] >= 1.0
        for name in ('a1', 'a2'):
            dd_ = res[p][name]['R'][t_idx][full] - B['R'][t_idx][full]
            sp = paired(dd_)
            lines.append(f'{name} restricted to trades with a row on every open hour: {int(full.sum())} of {len(t_idx)} trades, paired diff {sp["mean"]:+.3f} (SE {sp["se"]:.3f}, t {sp["t"]:+.1f}) '
                         f'vs {rows_out[name]["diff"]:+.3f} on all (verdicts must agree; if not, the filter matters)')
        # report-only: reverse (d) = the a1 exit followed by the opposite trade (same plan), on the trades a1 closed
        fl = flip[p][t_idx]
        fa = res[p]['a1']['fired'][t_idx] & np.isfinite(fl)
        if fa.any():
            lines.append(f'd (reverse, REPORT ONLY, no test): on the {int(fa.sum())} trades a1 closed: held to the plan {B["R"][t_idx][fa].mean():+.3f} R | closed by a1 '
                         f'{res[p]["a1"]["R"][t_idx][fa].mean():+.3f} R | closed and reversed (exit + the opposite trade under the same plan) {fl[fa].mean():+.3f} R (the reversed leg runs beyond the original 48 h)')
        else:
            lines.append('d (reverse, REPORT ONLY): a1 closed no trade, nothing to report.')
    lines.append('')
    lines.append(f'a1/a2 availability: the per-hour re-score exists only on hours with a shard row (vol24 >= 5M$, no filled bar within [t-300, t+48], label horizon inside the data); '
                 f'a missing row = no decision. The row filter looks forward 48 bars, i.e. it is NOT strictly causal, and suppressing a decision removes harmful AND helpful exits: the direction of the bias is NOT established. '
                 f'On the taken trades {np.nanmean(avail['CURRENT'][need]) * 100:.1f} % of the open hours had a row (mean over trades).')
    lines.append('c2 note: half-size positions do not change mean R per trade (R is size-agnostic), so its (c-i) difference is 0 by construction; c2 is judged on (c-ii)..(c-iv).')
    lines.append('CAVEATS: normal approximation for p-values; same-entries comparison (a rule that exits earlier does not let another signal in); MTM = real bar-close paths; '
                 'the maxDD bootstrap for c1/c2 is on the realised curve; early exits pay the extra 0.0004 taker side, the plan legs get no maker rebate.')
    return out, '\n'.join(lines)


class StudyStop(RuntimeError):
    pass


def label_integrity(sig_h, sig_cid, sig_side, label_R, coin_loader, grid0_ms):
    """Integrity check 1 (pre-registered): the simulator with the LABEL plan reproduces the walk-forward's own R on EVERY signal (>= 99.5 % within 1e-4, the
    rest within 0.02 R). Returns (ok, n_checked, share_exact, worst_abs_diff)."""
    import features as F
    sig_h, sig_cid, sig_side = np.asarray(sig_h), np.asarray(sig_cid), np.asarray(sig_side)
    exact = 0
    worst = 0.0
    checked = 0
    skipped = 0
    for c in np.unique(sig_cid):
        a = coin_loader(int(c))
        if a is None:
            skipped += int((sig_cid == c).sum())
            continue
        atr = F.rma(F.tr(a[:, 2].astype(np.float64), a[:, 3].astype(np.float64), a[:, 4].astype(np.float64)), 14)
        for k in np.nonzero(sig_cid == c)[0]:
            i = int((grid0_ms + int(sig_h[k]) * HOUR_MS - int(a[0, 0])) // HOUR_MS)
            if i < 0 or i + MAXB >= len(a) or not np.isfinite(atr[i]) or atr[i] <= 0:
                skipped += 1
                continue
            r = simulate(a[:, 1], a[:, 2], a[:, 3], a[:, 4], i, atr[i], int(sig_side[k]), PLANS['LABEL'])
            d = abs(r['R'] - float(label_R[k]))
            worst = max(worst, d)
            exact += int(d <= 1e-4)
            checked += 1
    share = exact / checked if checked else 0.0
    return bool(checked and share >= 0.995 and worst <= 0.02 and skipped <= 0.005 * (checked + skipped)), checked, share, worst, skipped
