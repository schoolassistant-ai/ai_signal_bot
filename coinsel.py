"""Cross-sectional coin selection (report only, research/PREREG_DRAFT_COINSEL.md, frozen 2026-12-11): Test 0 (does S0 pick its coin better than a random one of the same hour and side?)
and Stage A (five ranking signals x two sides). No bot module imports this file.

Timing: everything about a coin at signal hour h reads bars / settlements up to the close of the candle of hour h; entry is the next open. Outcomes (R, forward returns) are only
evaluated, never fed into a signal; the X1 model is refitted per fold on the purged past."""
import io
import time
import zipfile

import numpy as np

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
BETA_W, BETA_MIN = 720, 168
X2_H, X3_H = (6, 12, 24, 168), (1, 3, 6, 24)
PREM_W, PREM_MIN = 24, 12
FWD_H = (6, 12, 24, 48)
COST = 0.0008
MIN_POOL = 10
TOP = 5
IC_MIN, T_MIN, TOP_MIN, ALPHA = 0.02, 2.5, 0.03, 0.025
HALVES_SLACK = 1                       # same positive sign in all but this many half-years (4 of 5)
DRAWS, ATR_LO, ATR_HI, ATR_NEAREST = 100, 0.8, 1.25, 10
SHUFFLE_SEED = 20261211
SIDES = (('long', 1), ('short', -1))
SIGNALS = ('X1', 'X2', 'X3', 'X4', 'X5')
TITLES = dict(X1='R0 relative model', X2='residual momentum (composite of 8)', X3='residual reversal (composite of 4)', X4='volume shock x residual return', X5='funding / premium rank')


class CoinSelStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ statistics
def cluster_t(v, keys):
    """(mean, cluster-robust t) of the finite values, clusters = keys (day or 7-day block). t is None with fewer than 2 clusters or no spread."""
    v, keys = np.asarray(v, np.float64), np.asarray(keys)
    ok = np.isfinite(v)
    v, keys = v[ok], keys[ok]
    if not len(v):
        return None, None
    m = float(v.mean())
    _u, inv = np.unique(keys, return_inverse=True)
    g = len(_u)
    if g < 2:
        return m, None
    s = np.bincount(inv, weights=v - m, minlength=g)
    se = float(np.sqrt((s * s).sum() * g / (g - 1)) / len(v))
    return m, (m / se if se > 0 else None)


def reading(d, t):
    """Test 0's frozen reading table."""
    if d is None or t is None:
        return 'INCONCLUSIVE'
    if d <= -0.03 and t <= -2:
        return "S0's coin choice HURTS"
    if abs(d) < 0.02:
        return "S0's coin choice is NEUTRAL"
    if d >= 0.03 and t >= 2:
        return 'S0 picks coins WELL'
    return 'INCONCLUSIVE'


def rank_avg(x):
    """Average ranks 1..n (ties share their mean rank)."""
    x = np.asarray(x, np.float64)
    order = np.argsort(x, kind='mergesort')
    s = x[order]
    start = np.r_[0, np.nonzero(s[1:] != s[:-1])[0] + 1]
    end = np.r_[start[1:], len(s)]
    r = np.empty(len(x))
    r[order] = np.repeat((start + end + 1) / 2.0, end - start)
    return r


def spearman(a, b):
    ra, rb = rank_avg(a), rank_avg(b)
    ra -= ra.mean()
    rb -= rb.mean()
    d = float(np.sqrt((ra * ra).sum() * (rb * rb).sum()))
    return float((ra * rb).sum() / d) if d > 0 else np.nan


# ------------------------------------------------------------------------------------------------ signals (coins x hours)
def roll(a, w):
    """Sum of the last `w` columns ending with each column (NaN counted as 0; the first w-1 columns hold shorter sums)."""
    c = np.cumsum(np.nan_to_num(a, nan=0.0), axis=-1, dtype=np.float64)
    out = c.copy()
    out[..., w:] -= c[..., :-w]
    return out


def residual_z(r, bench, horizons, skip=None):
    """{H: (coins x hours) residual return of the last H hours against `bench`, divided by the residual hourly volatility x sqrt(H)}. beta and the residual variance come from the
    BETA_W hours ending at h (at least BETA_MIN pairs); a sum with any missing hour is NaN. skip = a coin index that has no residual against this benchmark (BTC against itself)."""
    r = np.asarray(r, np.float64)
    b = np.asarray(bench, np.float64)
    m = np.isfinite(r) & np.isfinite(b)[None, :]
    x = np.where(m, np.nan_to_num(b)[None, :], 0.0)
    y = np.where(m, np.nan_to_num(r), 0.0)
    with np.errstate(all='ignore'):
        n = roll(m.astype(np.float64), BETA_W)
        sx, sy = roll(x, BETA_W) / n, roll(y, BETA_W) / n
        cov = roll(x * y, BETA_W) / n - sx * sy
        vx = roll(x * x, BETA_W) / n - sx * sx
        vy = roll(y * y, BETA_W) / n - sy * sy
        beta = cov / vx
        var = vy - cov * cov / vx
        beta[(n < BETA_MIN) | ~(vx > 0)] = np.nan
        var[~np.isfinite(beta) | ~(var > 1e-12)] = np.nan
        out = {}
        for h in horizons:
            res = roll(y, h) - beta * roll(x, h)
            z = res / np.sqrt(var * h)
            z[(roll(m.astype(np.float64), h) < h) | ~np.isfinite(z)] = np.nan
            z[:, :h - 1] = np.nan
            if skip is not None:
                z[skip] = np.nan
            out[h] = z.astype(np.float32)
    return out


def volume_shock(qv):
    """ln(quote volume of the last 6 h / (6/168 x that of the 168 h before). NaN unless all 174 bars exist."""
    have = np.isfinite(qv).astype(np.float64)
    v6, n6 = roll(qv, 6), roll(have, 6)
    base, nb = np.zeros_like(v6), np.zeros_like(n6)
    base[:, 6:], nb[:, 6:] = roll(qv, 168)[:, :-6], roll(have, 168)[:, :-6]
    with np.errstate(all='ignore'):
        s = np.log(v6 / (base * 6.0 / 168.0))
    s[(n6 < 6) | (nb < 168) | ~np.isfinite(s)] = np.nan
    return s


def premium_matrix(coins, premium, mapping, grid0_ms, n_h):
    """(coins x hours) mean premium index of the last 24 hourly candles ending with hour h (at least 12). premium = {contract: [n, 2] (open time ms, close)}; a coin with two
    contracts takes the first one of its mapping that has a value at that hour."""
    one = np.full((len(coins), n_h), np.nan)
    for i, c in enumerate(coins):
        for s in mapping.get(c, []):
            a = premium.get(s)
            if a is None or not len(a):
                continue
            h = (a[:, 0].astype(np.int64) - int(grid0_ms)) // HOUR_MS
            ok = (h >= 0) & (h < n_h)
            fill = np.full(n_h, np.nan)
            fill[h[ok]] = a[ok, 1]
            one[i] = np.where(np.isfinite(one[i]), one[i], fill)
    cnt = roll(np.isfinite(one).astype(np.float64), PREM_W)
    with np.errstate(all='ignore'):
        out = roll(one, PREM_W) / cnt
    out[cnt < PREM_MIN] = np.nan
    return out.astype(np.float32)


def parse_premium(raw_bytes):
    """Binance premiumIndexKlines csv (header optional) -> [n, 2] (open time ms, close)."""
    rows = {}
    for line in raw_bytes.decode('ascii', 'ignore').splitlines():
        p = line.split(',')
        if len(p) < 5 or not p[0].strip().isdigit():
            continue
        t = float(p[0])
        if t > 1e14:                                     # microseconds
            t //= 1000
        rows[t] = float(p[4])
    return np.array([(t, rows[t]) for t in sorted(rows)], dtype=np.float64).reshape(-1, 2)


def read_premium_zip(path):
    with zipfile.ZipFile(path) as z:
        return parse_premium(z.read(z.namelist()[0]))


def price_matrices(coins, raw, grid0_ms, n_h):
    """(open, close, quote volume) as coins x hours; NaN where a bar is missing."""
    O, C, Q = (np.full((len(coins), n_h), np.nan) for _ in range(3))
    for i, c in enumerate(coins):
        a = raw.get(c)
        if a is None or not len(a):
            continue
        h = (a[:, 0].astype(np.int64) - int(grid0_ms)) // HOUR_MS
        ok = (h >= 0) & (h < n_h)
        O[i, h[ok]], C[i, h[ok]], Q[i, h[ok]] = a[ok, 1], a[ok, 4], a[ok, 6]
    return O, C, Q


def build_signals(r, btc, pool_rows, qv, fund_sum24, prem24):
    """The feature side of X2..X5 as coins x hours matrices. r = hourly log returns, btc = row of BTCUSDT, pool_rows = bool (tier-volume feature row AND a futures contract at that
    hour: the coins of the equal-weight benchmark, known at h)."""
    r = np.asarray(r, np.float64)
    with np.errstate(all='ignore'):
        use = np.where(pool_rows & np.isfinite(r), r, np.nan)
        cnt = np.isfinite(use).sum(axis=0)
        basket = np.where(cnt > 0, np.nansum(use, axis=0) / np.maximum(cnt, 1), np.nan)
    zb = residual_z(r, r[btc], tuple(sorted(set(X2_H) | set(X3_H))), skip=btc)
    zk = residual_z(r, basket, X2_H)
    x2 = {f'btc_{h}h': zb[h] for h in X2_H}
    x2.update({f'pool_{h}h': zk[h] for h in X2_H})
    x3 = {f'{h}h': -zb[h] for h in X3_H}
    shock = volume_shock(qv)
    with np.errstate(all='ignore'):
        x4 = (shock * zb[6]).astype(np.float32)
    return dict(X2=x2, X3=x3, X4=x4, X5=dict(fund=fund_sum24, premium=prem24))


# ------------------------------------------------------------------------------------------------ Stage A, per hour
def hour_values(S, x1, coins_idx, h, side):
    """{name: values over the pool coins, signed so that higher = better for `side`} at hour h: the five signals and the single X2 / X3 variants."""
    out = {'X1': side * x1[coins_idx, h], 'X4': side * S['X4'][coins_idx, h]}
    for key in ('X2', 'X3'):
        mats = S[key]
        v = np.array([m[coins_idx, h] for m in mats.values()], np.float64)
        ok = np.isfinite(v).all(axis=0)
        comp = np.full(len(coins_idx), np.nan)
        if ok.sum() >= 2:
            comp[ok] = np.mean([rank_avg(row[ok]) for row in v], axis=0)
        # the matrices are already signed for a long (X2 momentum, X3 minus the residual return); a short takes the mirror
        out[key] = side * comp
        for name, row in zip(mats, v):
            out[f'{key}:{name}'] = side * row
    a, b = S['X5']['fund'][coins_idx, h].astype(np.float64), S['X5']['premium'][coins_idx, h].astype(np.float64)
    ok = np.isfinite(a) & np.isfinite(b)
    comp = np.full(len(coins_idx), np.nan)
    if ok.sum() >= 2:
        comp[ok] = (rank_avg(a[ok]) + rank_avg(b[ok])) / 2.0
    out['X5'] = -side * comp                                                      # low funding / premium favours a long
    return out


def stage_a_hours(S, x1, pool, R, fwd, lo_h, n_h, variants=True):
    """Every hour and side once (the signals, the pool and R do not depend on S0): per name arrays over hours of the rank IC, top-5 minus pool (base, stress), IC against the
    forward returns, the net quintile spread (24 h), and decile sums. pool[side] = bool (coins x hours); R[arm][side] = coins x hours; fwd[H] = coins x hours."""
    import collections
    nan = lambda: np.full(n_h, np.nan)
    out = {sd: dict(ic=collections.defaultdict(nan), top_base=collections.defaultdict(nan), top_stress=collections.defaultdict(nan), fwd=collections.defaultdict(nan),
                    spread=collections.defaultdict(nan), dec_s=collections.defaultdict(lambda: np.zeros((n_h, 10))), dec_n=collections.defaultdict(lambda: np.zeros((n_h, 10))), size=nan())
           for sd, _v in SIDES}
    for sname, sv in SIDES:
        o = out[sname]
        for h in range(lo_h, n_h):
            P = np.nonzero(pool[sname][:, h])[0]
            if len(P) < MIN_POOL:
                continue
            o['size'][h] = len(P)
            rb, rs = R['base'][sname][P, h], R['stress'][sname][P, h]
            mb, ms = rb.mean(), rs.mean()
            for name, v in hour_values(S, x1, P, h, sv).items():
                is_main = name in SIGNALS
                if not is_main and not variants:
                    continue
                ok = np.isfinite(v)
                n = int(ok.sum())
                if n < MIN_POOL:
                    continue
                v, kb, ks = v[ok], rb[ok], rs[ok]
                o['ic'][name][h] = spearman(v, kb - mb)
                if not is_main:
                    continue
                order = np.lexsort((P[ok], -v))
                o['top_base'][name][h] = kb[order[:TOP]].mean() - mb
                o['top_stress'][name][h] = ks[order[:TOP]].mean() - ms
                for H in FWD_H:
                    f = fwd[H][P[ok], h]
                    g = np.isfinite(f)
                    if g.sum() >= MIN_POOL:
                        o['fwd'][f'{name}@{H}'][h] = spearman(v[g], sv * f[g])
                q = max(1, n // 5)
                f24 = fwd[24][P[ok], h]
                top, bot = f24[order[:q]], f24[order[-q:]]
                if np.isfinite(top).any() and np.isfinite(bot).any():
                    o['spread'][name][h] = sv * (np.nanmean(top) - np.nanmean(bot)) - 2 * COST
                dec = np.minimum(((rank_avg(v) - 0.5) / n * 10).astype(int), 9)
                np.add.at(o['dec_s'][name][h], dec, kb - mb)
                np.add.at(o['dec_n'][name][h], dec, 1)
    return out


# ------------------------------------------------------------------------------------------------ Test 0
def test0_trades(book_base, book_stress, R, pool, atrp, rng):
    """Per taken trade: R of S0's coin minus the mean R of the random draw (plain and ATR-matched), base and stress. Raises CoinSelStop when the pool table does not reproduce a
    trade's own R (that is the "pool = chosen coin alone gives D = 0" check)."""
    tk = book_base['tk']
    sig, sim = book_base['sig'], book_base['sim']
    h, cid, side, hold = (np.asarray(x)[tk].astype(np.int64) for x in (sig['h'], sig['cid'], sig['side'], sim['hold']))
    own = {'base': sim['R'][tk], 'stress': book_stress['sim']['R'][book_stress['tk']]}
    n = len(tk)
    out = {k: np.full(n, np.nan) for k in ('plain_base', 'plain_stress', 'atr_base', 'atr_stress')}
    pool_size = np.zeros(n)
    for i in range(n):
        sname = 'long' if side[i] == 1 else 'short'
        c, t = int(cid[i]), int(h[i])
        for a in ('base', 'stress'):
            if not abs(R[a][sname][c, t] - own[a][i]) < 1e-6:
                raise CoinSelStop(f'the pool table does not reproduce a taken trade (coin {c}, hour {t}, {sname}, {a}): {R[a][sname][c, t]} vs {own[a][i]}')
        held = cid[(h <= t) & (h + hold >= t + 1)]
        P = np.nonzero(pool[sname][:, t])[0]
        P = P[(P != c) & ~np.isin(P, held)]
        pool_size[i] = len(P)
        if not len(P):
            continue
        with np.errstate(all='ignore'):
            ratio = atrp[P, t] / atrp[c, t]
        M = P[(ratio >= ATR_LO) & (ratio <= ATR_HI)]
        if len(M) < ATR_NEAREST:
            good = np.isfinite(ratio) & (ratio > 0)
            M = P[good][np.argsort(np.abs(np.log(ratio[good])), kind='mergesort')[:ATR_NEAREST]]
        for kind, cand in (('plain', P), ('atr', M)):
            if not len(cand):
                continue
            if len(cand) > DRAWS:
                cand = rng.choice(cand, DRAWS, replace=False)
            for a in ('base', 'stress'):
                out[f'{kind}_{a}'][i] = own[a][i] - R[a][sname][cand, t].mean()
    return dict(out, h=h, side=side, pool=pool_size)


# ------------------------------------------------------------------------------------------------ the pool table
def pool_table(coins, elig, raw, grid0_ms, lo_h, stress, tier_usd, log=print):
    """R[arm][side] (coins x hours): the CURRENT-plan R of a trade on every eligible coin-hour from lo_h, both sides, base and with the stop slippage - through the SAME function that
    simulates S0's trades (spot_report.simulate_all)."""
    import exit_research as XR
    import s0l_research as S0
    import spot_report as SRp
    n_h = elig.shape[1]
    R = {a: {s: np.full(elig.shape, np.nan) for s, _v in SIDES} for a in ('base', 'stress')}
    prev = XR.STOP_SLIP_R
    try:
        for j in range(len(coins)):
            hh = np.nonzero(elig[j])[0]
            hh = hh[hh >= lo_h]
            if not len(hh):
                continue
            n = len(hh)
            tr = dict(h=np.r_[hh, hh], cid=np.full(2 * n, j), side=np.r_[np.ones(n, np.int64), -np.ones(n, np.int64)], score=np.zeros(2 * n), vol=np.full(2 * n, float(tier_usd)))
            for a, slip in (('base', 0.0), ('stress', float(stress))):
                XR.STOP_SLIP_R = slip
                _sig, sims = SRp.simulate_all({'coins': coins, 'wf_signals': tr}, raw, grid0_ms, S0.CUR_SPEC, tier_usd)
                v = sims['CURRENT']['R']
                R[a]['long'][j, hh], R[a]['short'][j, hh] = v[:n], v[n:]
                del sims
            if j % 25 == 0:
                log(f'  COINSEL pool table: coin {j + 1}/{len(coins)}')
    finally:
        XR.STOP_SLIP_R = prev
    return R


def x1_labels(O, C, atrp_row, cid, hidx, use_rows):
    """R0's relative label on the hour grid: y = clip((r - m) / ATR %, -5, 5), r = C(h+24) / O(h+1) - 1, m = the equal-weight mean r of the rows in `use_rows` (tier volume and a
    futures contract) of that hour, at least 10 of them. A missing bar gives no label (never a shifted one)."""
    import rel_research as REL
    n_h = C.shape[1]
    r = np.full(len(hidx), np.nan)
    ok = hidx + REL.H_LABEL < n_h
    with np.errstate(all='ignore'):
        r[ok] = C[cid[ok], hidx[ok] + REL.H_LABEL] / O[cid[ok], hidx[ok] + 1] - 1.0
    elig = np.asarray(use_rows, bool) & np.isfinite(r) & np.isfinite(atrp_row) & (atrp_row > 0)
    s = np.bincount(hidx[elig], weights=r[elig], minlength=n_h)
    c = np.bincount(hidx[elig], minlength=n_h)
    m = np.where(c >= REL.MIN_ELIGIBLE, s / np.maximum(c, 1), np.nan)
    with np.errstate(all='ignore'):
        return np.where(elig, np.clip((r - m[hidx]) / atrp_row, -REL.CLIP, REL.CLIP), np.nan)


def fit_x1(D, y, folds, lo_h, params, rounds, log=print):
    """X1 refitted per fold on S0's features and recipe, purged like S0's walk-forward. Returns (predictions per row, predictions of the shuffled-target refit)."""
    import rel_research as REL
    pred = REL.fit_predict_folds(D['X'], D['hidx'], D['cid'], y, folds, lo_h, params, rounds, log=log)
    ok = np.nonzero(np.isfinite(y))[0]
    ys = y.copy()
    ys[ok] = y[ok][np.random.default_rng(SHUFFLE_SEED).permutation(len(ok))]
    shuf = REL.fit_predict_folds(D['X'], D['hidx'], D['cid'], ys, folds, lo_h, params, rounds, log=lambda *a: None)
    return pred, shuf


# ------------------------------------------------------------------------------------------------ the verdicts
def judge(ic, top_base, top_stress, hours, halves_lab, halves):
    """The frozen pass criteria 1-4 of one signal x side over the given hours (5 = Holm is added by the caller). halves_lab = half-year label of every hour."""
    m = hours[np.isfinite(ic[hours])]
    mean, t7 = cluster_t(ic[m], m // 168)
    _m, td = cluster_t(ic[m], m // 24)
    by = {h: (float(ic[m][halves_lab[m] == h].mean()) if (halves_lab[m] == h).any() else None) for h in halves}
    pos = sum(1 for v in by.values() if v is not None and v > 0)
    need = len(halves) - HALVES_SLACK
    tb = float(np.nanmean(top_base[m])) if len(m) and np.isfinite(top_base[m]).any() else None
    ts = float(np.nanmean(top_stress[m])) if len(m) and np.isfinite(top_stress[m]).any() else None
    crit = {f'mean IC >= {IC_MIN}': mean is not None and mean >= IC_MIN,
            f't (7-day blocks) >= {T_MIN}': t7 is not None and t7 >= T_MIN,
            f'IC positive in >= {need} of {len(halves)} half-years': pos >= need,
            f'top {TOP} minus pool >= +{TOP_MIN} R (base and stress)': tb is not None and ts is not None and tb >= TOP_MIN and ts >= TOP_MIN}
    return dict(ic=mean, t7=t7, t_day=td, by_half=by, top_base=tb, top_stress=ts, hours=int(len(m)), crit=crit)


def one_sided_p(mean, t):
    import exit_research as XR
    if mean is None or t is None:
        return 1.0
    p = XR.p_two_sided(t) / 2.0
    return p if t > 0 else 1.0 - p


# ------------------------------------------------------------------------------------------------ the study
def run_study(D, ctx, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, halves, fut, n_windows, step_h, seeds, fund_sum24, prem24, x1_params, x1_rounds, lo_h_train, log=print):
    """Test 0 and Stage A in one pass. Returns (lines, res)."""
    import brain as BR
    import exit_research as XR
    import pseries_research as PS
    import s0feat as SF
    t_start = time.time()
    coins = D['coins']
    cid, hidx = np.asarray(D['cid'], np.int64), np.asarray(D['hidx'], np.int64)
    n_h = int(hidx.max()) + 1
    halves = list(halves)
    hlab = SF.halves_of(int(grid0_ms) + np.arange(n_h, dtype=np.int64) * HOUR_MS)
    lo_h = int(folds[0][0])

    tier_row = np.asarray(D['V']) >= tier_usd
    fok_rows = np.zeros(len(hidx), bool)
    fok_rows[:] = PS.fut_lookup(fut, coins, cid, hidx)[1]
    elig = np.zeros((len(coins), n_h), bool)
    elig[cid[tier_row & fok_rows], hidx[tier_row & fok_rows]] = True
    atrp = np.full((len(coins), n_h), np.nan, np.float32)
    atrp[cid, hidx] = D['X'][:, list(D['feats']).index('atrp')]

    R = pool_table(coins, elig, raw, grid0_ms, lo_h, stress, tier_usd, log=log)
    pool = {s: np.isfinite(R['base'][s]) & np.isfinite(R['stress'][s]) for s, _v in SIDES}

    O, C, Q = price_matrices(coins, raw, grid0_ms, n_h)
    y = x1_labels(O, C, atrp[cid, hidx].astype(np.float64), cid, hidx, tier_row & fok_rows)
    pred, shuf = fit_x1(D, y, folds, lo_h_train, x1_params, x1_rounds, log=log)
    x1 = np.full((len(coins), n_h), np.nan, np.float32)
    x1s = x1.copy()
    x1[cid, hidx], x1s[cid, hidx] = pred, shuf
    S = build_signals(ctx['r'], list(coins).index('BTCUSDT'), elig, Q, fund_sum24, prem24)
    fwd = {}
    for H in FWD_H:
        f = np.full(C.shape, np.nan, np.float32)
        with np.errstate(all='ignore'):
            f[:, :n_h - H] = C[:, H:] / O[:, 1:n_h - H + 1] - 1.0
        fwd[H] = f
    log('  COINSEL signals built')
    A = stage_a_hours(S, x1, pool, R, fwd, lo_h, n_h)
    shuf_ic = {}
    for sname, sv in SIDES:
        v = np.full(n_h, np.nan)
        for h in range(lo_h, n_h):
            P = np.nonzero(pool[sname][:, h] & np.isfinite(x1s[:, h]))[0]
            if len(P) >= MIN_POOL:
                rb = R['base'][sname][P, h]
                v[h] = spearman(sv * x1s[P, h], rb - rb.mean())
        shuf_ic[sname] = v
    log('  COINSEL hours evaluated')

    # one control walk-forward per window and seed: Test 0 on its taken trades; its signal hours define the "S0-active" hours
    rng = np.random.default_rng(SHUFFLE_SEED)
    runs, t0_all, active0 = [], {}, None
    for sd in seeds:
        for k in range(n_windows):
            t0 = time.time()
            c = BR.build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_ctl, fut, step_h)
            tt = test0_trades(c['books']['base'], c['books']['stress'], R, pool, atrp, rng)
            sg = c['sims']['base'][0]
            fk = np.asarray(sg['fok'], bool)
            active = {s: np.unique(np.asarray(sg['h'])[fk & (np.asarray(sg['side']) == v)].astype(np.int64)) for s, v in SIDES}
            if k == 0 and sd == seeds[0]:
                t0_all, active0 = tt, active
            runs.append(dict(seed=sd, window=k, d_plain=float(np.nanmean(tt['plain_base'])), d_atr=float(np.nanmean(tt['atr_base'])),
                             ic={s: {n: float(np.nanmean(A[s]['ic'][n][active[s]])) if np.isfinite(A[s]['ic'][n][active[s]]).any() else None for n in SIGNALS} for s, _v in SIDES}))
            del c
            log(f"  COINSEL seed {sd} window {k + 1}/{n_windows}: Test 0 D {runs[-1]['d_plain']:+.4f} (ATR-matched {runs[-1]['d_atr']:+.4f}) | {time.time() - t0:.0f} s")

    L = [f'COIN SELECTION (report only; PREREG_DRAFT_COINSEL, frozen 2026-12-11): PIT + exclusion, control F0x, {n_windows} windows x seeds {", ".join(map(str, seeds))}; window 0 / seed '
         f'{seeds[0]} decides; stress {stress:g} R; funding charged to neither side']
    # ---- Test 0
    f3 = lambda x: 'n/a' if x is None else f'{x:+.4f}'
    f2 = lambda x: 'n/a' if x is None else f'{x:+.2f}'
    res = dict(test0={}, stage_a={}, runs=runs)
    h = t0_all['h']
    day = (int(grid0_ms) + h * HOUR_MS) // DAY_MS
    L.append(f"  == TEST 0: S0's coin against random pool coins of the same hour and side (not already held) ==")
    L.append(f"  trades {len(h)}; candidates per draw: median {np.median(t0_all['pool']):.0f}, min {t0_all['pool'].min():.0f}, max {t0_all['pool'].max():.0f} (100 or fewer = all of them: no randomness)")
    readings = {}
    for kind, label in (('plain', 'plain draw'), ('atr', 'ATR-matched')):
        for a in ('base', 'stress'):
            d = t0_all[f'{kind}_{a}']
            m, td = cluster_t(d, day)
            _m, t7 = cluster_t(d, h // 168)
            res['test0'][f'{kind}_{a}'] = dict(d=m, t_day=td, t7=t7)
            L.append(f"  {label}, {a}: D = {f3(m)} R (t day {f2(td)}, 7-day {f2(t7)}) | by half-year " + ' '.join(
                f"{x} {f3(cluster_t(d[hlab[h] == x], day[hlab[h] == x])[0])} (t {f2(cluster_t(d[hlab[h] == x], day[hlab[h] == x])[1])})" for x in halves) + ' | ' + ' '.join(
                f"{s} {f3(cluster_t(d[t0_all['side'] == v], day[t0_all['side'] == v])[0])} (t {f2(cluster_t(d[t0_all['side'] == v], day[t0_all['side'] == v])[1])})" for s, v in SIDES))
        readings[kind] = reading(res['test0'][f'{kind}_base']['d'], res['test0'][f'{kind}_base']['t_day'])
    res['test0']['reading'] = readings['plain'] if readings['plain'] == readings['atr'] else 'MIXED (no claim)'
    L.append(f"  all {len(runs)} runs, D plain: " + ' '.join(f"{x['d_plain']:+.3f}" for x in runs))
    L.append(f"  all {len(runs)} runs, D ATR-matched: " + ' '.join(f"{x['d_atr']:+.3f}" for x in runs))
    L.append(f"TEST 0 VERDICT: {res['test0']['reading']} (plain: {readings['plain']}; ATR-matched: {readings['atr']})")
    # ---- Stage A
    L.append(f'  == STAGE A: within-hour rank of the pool coins, S0-active hours of each side (window 0 / seed {seeds[0]}), pool >= {MIN_POOL} (BTCUSDT has no residual against itself: no X2 / X3 / X4 value for it) ==')
    J, names = {}, []
    for sname, _v in SIDES:
        for n in SIGNALS:
            J[(n, sname)] = judge(A[sname]['ic'][n], A[sname]['top_base'][n], A[sname]['top_stress'][n], active0[sname], hlab, halves)
            names.append((n, sname))
    ps = [one_sided_p(J[k]['ic'], J[k]['t7']) for k in names]
    adj, rej = XR.holm(ps, alpha=ALPHA)
    shuf_ok = {}
    for sname, _v in SIDES:
        v = shuf_ic[sname][active0[sname]]
        ok = np.isfinite(v)
        m, t = cluster_t(v, active0[sname] // 168)
        se = abs(m / t) if m is not None and t else 0.0
        tol = max(0.02, 3 * se)
        shuf_ok[sname] = m is not None and abs(m) <= tol
        L.append(f"  X1 shuffled-target check, {sname}: IC {f3(m)} (SE {se:.4f}), tolerance {tol:.4f} -> {'OK' if shuf_ok[sname] else 'FAILED (a leak?)'}")
    passed = []
    for i, (n, sname) in enumerate(names):
        j = J[(n, sname)]
        j['crit'][f'Holm over the {len(names)} tests'] = bool(rej[i])
        verdict = 'PASS' if all(j['crit'].values()) else 'NO PASS'
        if n == 'X1' and not all(shuf_ok.values()):                           # one model serves both sides: a leak seen on either stops both
            verdict = 'STOP (shuffled-target check failed: NEEDS DECISION)'
        if verdict == 'PASS':
            passed.append(f'{n} {sname}')
        o = A[sname]
        hrs = active0[sname]
        res['stage_a'][f'{n}_{sname}'] = dict(j, p=ps[i], p_adj=adj[i], verdict=verdict)
        L.append(f"  {n} {sname} ({TITLES[n]}): IC {f3(j['ic'])} (t 7-day {f2(j['t7'])}, day {f2(j['t_day'])}, {j['hours']} hours, pool median {np.nanmedian(o['size'][hrs]):.0f}) | by half-year "
                 + ' '.join(f"{x} {f3(j['by_half'][x])}" for x in halves) + f" | top {TOP} - pool {f3(j['top_base'])} R (stress {f3(j['top_stress'])}) | p {ps[i]:.4f}, Holm {adj[i]:.4f}")
        L.append('    criteria: ' + ' | '.join(f"{k}: {'yes' if ok else 'NO'}" for k, ok in j['crit'].items()))
        mean_at = lambda a: float(np.nanmean(a[hrs])) if np.isfinite(a[hrs]).any() else None
        ds, dn = o['dec_s'][n][hrs].sum(axis=0), o['dec_n'][n][hrs].sum(axis=0)
        L.append('    report: IC vs forward return ' + ' '.join(f"{H}h {f3(mean_at(o['fwd'][f'{n}@{H}']))}" for H in FWD_H) + f" | top-bottom quintile 24 h net {'n/a' if mean_at(o['spread'][n]) is None else format(mean_at(o['spread'][n]) * 1e4, '+.1f')} bp"
                 + ' | side-relative R by decile (low -> high) ' + ' '.join('n/a' if not dn[q] else f'{ds[q] / dn[q]:+.3f}' for q in range(10)))
        v = np.array([x['ic'][sname][n] for x in runs if x['ic'][sname][n] is not None])
        if len(v):
            L.append(f"    all {len(runs)} runs, mean IC: min {v.min():+.4f}, median {np.median(v):+.4f}, max {v.max():+.4f}")
        L.append(f'{n} {sname} VERDICT: {verdict}')
    for key in ('X2', 'X3'):
        for sname, _v in SIDES:
            parts = []
            for name in sorted(k for k in A[sname]['ic'] if k.startswith(key + ':')):
                m, t = cluster_t(A[sname]['ic'][name][active0[sname]], active0[sname] // 168)
                parts.append(f"{name.split(':')[1]} {f3(m)} (t {f2(t)})")
            L.append(f'  report, single {key} variants, {sname}: ' + ', '.join(parts))
    res['passed'] = passed
    stopped = not all(shuf_ok.values())
    if passed:
        L.append(f"STAGE A: passed {', '.join(passed)} (a SCREEN: Stage B needs its own prereg)")
    elif stopped:
        L.append('STAGE A: nothing passed, but the X1 check failed: the stop rule waits for a decision')
    else:
        L.append('STAGE A: nothing passed. STOP RULE: the coin-selection direction is CLOSED for holding periods of 1 to 48 h')
    res['seconds'] = int(time.time() - t_start)
    return L, res
