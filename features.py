"""Feature engineering shared by the live bot and the retraining script.
Identical to the research code used to validate the model."""
import numpy as np
import pandas as pd
from numba import njit

NAN = np.nan


@njit(cache=True)
def tr(h, l, c):
    n = len(c); out = np.empty(n)
    out[0] = h[0] - l[0]
    for i in range(1, n):
        out[i] = max(h[i] - l[i], abs(h[i] - c[i-1]), abs(l[i] - c[i-1]))
    return out


@njit(cache=True)
def rma(x, L):
    n = len(x); out = np.full(n, NAN); a = 1.0 / L
    s = 0.0; cnt = 0; prev = NAN
    for i in range(n):
        v = x[i]
        if np.isnan(prev):
            if np.isnan(v):
                cnt = 0; s = 0.0; continue
            s += v; cnt += 1
            if cnt == L:
                prev = s / L; out[i] = prev
        else:
            if not np.isnan(v):
                prev = a * v + (1 - a) * prev
            out[i] = prev
    return out


@njit(cache=True)
def ema(x, L):
    n = len(x); out = np.full(n, NAN); a = 2.0 / (L + 1)
    s = 0.0; cnt = 0; prev = NAN
    for i in range(n):
        v = x[i]
        if np.isnan(prev):
            if np.isnan(v):
                cnt = 0; s = 0.0; continue
            s += v; cnt += 1
            if cnt == L:
                prev = s / L; out[i] = prev
        else:
            if not np.isnan(v):
                prev = a * v + (1 - a) * prev
            out[i] = prev
    return out


@njit(cache=True)
def sma(x, L):
    n = len(x); out = np.full(n, NAN)
    for i in range(L - 1, n):
        s = 0.0; ok = True
        for j in range(i - L + 1, i + 1):
            if np.isnan(x[j]):
                ok = False; break
            s += x[j]
        if ok:
            out[i] = s / L
    return out


@njit(cache=True)
def percentrank(x, L):
    # Pine ta.percentrank: % of previous L values <= current
    n = len(x); out = np.full(n, NAN)
    for i in range(L, n):
        if np.isnan(x[i]):
            continue
        cnt = 0; tot = 0
        for j in range(i - L, i):
            if not np.isnan(x[j]):
                tot += 1
                if x[j] <= x[i]:
                    cnt += 1
        if tot > 0:
            out[i] = 100.0 * cnt / tot
    return out


@njit(cache=True)
def _pct_lin(a, p):
    b = np.sort(a); n = len(b)
    pos = p / 100.0 * (n - 1); lo = int(np.floor(pos)); hi = min(lo + 1, n - 1)
    return b[lo] + (b[hi] - b[lo]) * (pos - lo)


@njit(cache=True)
def supertrend_ai(o, h, l, c, length, minMult, maxMult, step, perfAlpha, frm, maxIter):
    n = len(c)
    hl2 = (h + l) / 2
    atr = rma(tr(h, l, c), length)
    nf = int((maxMult - minMult) / step) + 1
    factors = np.empty(nf)
    for i in range(nf):
        factors[i] = minMult + i * step
    up_s = np.full(nf, hl2[0]); lo_s = np.full(nf, hl2[0])
    out_s = np.full(nf, NAN); perf = np.zeros(nf); trend = np.zeros(nf)
    alpha = 2.0 / (perfAlpha + 1)

    absd = np.full(n, NAN)
    for i in range(1, n):
        absd[i] = abs(c[i] - c[i-1])
    den = ema(absd, int(perfAlpha))

    target = NAN; perf_idx = NAN
    TF = np.full(n, NAN); PI = np.full(n, NAN)
    upper = hl2[0]; lower = hl2[0]; os = 0
    OS = np.zeros(n, np.int8); UP = np.full(n, NAN); LO = np.full(n, NAN)

    assign = np.zeros(nf, np.int64)
    for i in range(n):
        cp = c[i-1] if i > 0 else NAN
        for k in range(nf):
            f = factors[k]
            up = hl2[i] + atr[i] * f
            dn = hl2[i] - atr[i] * f
            if c[i] > up_s[k]:
                trend[k] = 1
            elif c[i] < lo_s[k]:
                trend[k] = 0
            # upper
            if cp < up_s[k]:
                up_s[k] = min(up, up_s[k]) if not (np.isnan(up) or np.isnan(up_s[k])) else NAN
            else:
                up_s[k] = up
            if cp > lo_s[k]:
                lo_s[k] = max(dn, lo_s[k]) if not (np.isnan(dn) or np.isnan(lo_s[k])) else NAN
            else:
                lo_s[k] = dn
            d = cp - out_s[k]
            diff = 0.0 if np.isnan(d) else (1.0 if d > 0 else (-1.0 if d < 0 else 0.0))
            ch = 0.0 if i == 0 else c[i] - c[i-1]
            perf[k] += alpha * (ch * diff - perf[k])
            out_s[k] = lo_s[k] if trend[k] == 1 else up_s[k]

        # k-means (1D, 3 clusters, quartile init)
        cent = np.array([_pct_lin(perf, 25.0), _pct_lin(perf, 50.0), _pct_lin(perf, 75.0)])
        for it in range(maxIter + 1):
            changed = False
            for k in range(nf):
                best = -1; bd = 1e300
                for j in range(3):
                    if np.isnan(cent[j]):
                        continue
                    dd = abs(perf[k] - cent[j])
                    if dd < bd:
                        bd = dd; best = j
                if best < 0:
                    best = 0
                if it == 0 or assign[k] != best:
                    changed = True
                assign[k] = best
            newc = np.full(3, NAN)
            for j in range(3):
                s = 0.0; m = 0
                for k in range(nf):
                    if assign[k] == j:
                        s += perf[k]; m += 1
                if m > 0:
                    newc[j] = s / m
            same = True
            for j in range(3):
                if newc[j] != cent[j]:
                    same = False
            if same or (not changed and it > 0):
                break
            cent = newc
        # target cluster stats
        s = 0.0; sp = 0.0; m = 0
        for k in range(nf):
            if assign[k] == frm:
                s += factors[k]; sp += perf[k]; m += 1
        if m > 0:
            target = s / m
            pv = max(sp / m, 0.0)
        else:
            pv = 0.0
        perf_idx = pv / den[i] if (not np.isnan(den[i]) and den[i] > 0) else NAN
        TF[i] = target; PI[i] = perf_idx

        # adaptive supertrend
        up = hl2[i] + atr[i] * target
        dn = hl2[i] - atr[i] * target
        if cp < upper:
            upper = min(up, upper) if not (np.isnan(up) or np.isnan(upper)) else NAN
        else:
            upper = up
        if cp > lower:
            lower = max(dn, lower) if not (np.isnan(dn) or np.isnan(lower)) else NAN
        else:
            lower = dn
        if c[i] > upper:
            os = 1
        elif c[i] < lower:
            os = 0
        OS[i] = os; UP[i] = upper; LO[i] = lower
    return OS, UP, LO, PI, TF, atr


@njit(cache=True)
def chop(h, l, c, L):
    n = len(c); t = tr(h, l, c); out = np.full(n, NAN)
    for i in range(L - 1, n):
        s = 0.0; hh = -1e300; ll = 1e300
        for j in range(i - L + 1, i + 1):
            s += t[j]; hh = max(hh, h[j]); ll = min(ll, l[j])
        rng = hh - ll
        out[i] = 100 * np.log10(s / rng) / np.log10(L) if rng > 0 else 100.0
    return out


@njit(cache=True)
def eff_ratio(c, L):
    n = len(c); out = np.full(n, NAN)
    for i in range(L, n):
        noise = 0.0
        for j in range(i - L + 1, i + 1):
            noise += abs(c[j] - c[j-1])
        out[i] = abs(c[i] - c[i-L]) / noise if noise > 0 else 0.0
    return out


@njit(cache=True)
def r2(c, L):
    n = len(c); out = np.full(n, NAN)
    xs = np.arange(L).astype(np.float64); mx = xs.mean(); vx = ((xs - mx) ** 2).sum()
    for i in range(L - 1, n):
        y = c[i-L+1:i+1]; my = y.mean()
        cov = ((xs - mx) * (y - my)).sum(); vy = ((y - my) ** 2).sum()
        out[i] = cov * cov / (vx * vy) if vy > 0 else 0.0
    return out


@njit(cache=True)
def stdev(x, L):
    n = len(x); out = np.full(n, NAN)
    for i in range(L - 1, n):
        y = x[i-L+1:i+1]; m = y.mean()
        out[i] = np.sqrt(((y - m) ** 2).mean())
    return out


def resample(df, rule):
    g = df.set_index('time').resample(rule, label='left', closed='left')
    out = pd.DataFrame({'open': g['open'].first(), 'high': g['high'].max(), 'low': g['low'].min(),
                        'close': g['close'].last(), 'volume': g['volume'].sum(),
                        'quote_volume': g['quote_volume'].sum()}).dropna().reset_index()
    return out


@njit(cache=True)
def rsi(c, L):
    n = len(c); up = np.full(n, NAN); dn = np.full(n, NAN)
    for i in range(1, n):
        d = c[i] - c[i-1]; up[i] = max(d, 0.0); dn[i] = max(-d, 0.0)
    au = rma(up, L); ad = rma(dn, L); out = np.full(n, NAN)
    for i in range(n):
        if not np.isnan(au[i]):
            out[i] = 100.0 if ad[i] == 0 else 100 - 100 / (1 + au[i] / ad[i])
    return out


@njit(cache=True)
def roll_max(x, L):
    n = len(x); out = np.full(n, NAN)
    for i in range(L - 1, n):
        m = -1e300
        for j in range(i - L + 1, i + 1):
            m = max(m, x[j])
        out[i] = m
    return out


@njit(cache=True)
def roll_min(x, L):
    n = len(x); out = np.full(n, NAN)
    for i in range(L - 1, n):
        m = 1e300
        for j in range(i - L + 1, i + 1):
            m = min(m, x[j])
        out[i] = m
    return out


@njit(cache=True)
def dmi(h, l, c, L):
    n = len(c)
    pdm = np.zeros(n); mdm = np.zeros(n); pdm[0] = NAN; mdm[0] = NAN
    for i in range(1, n):
        up = h[i] - h[i-1]; dn = l[i-1] - l[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0) else 0.0
    trr = rma(tr(h, l, c), L)
    p = 100 * rma(pdm, L) / trr; m = 100 * rma(mdm, L) / trr
    s = p + m; x = np.full(n, NAN)
    for i in range(n):
        if not np.isnan(s[i]):
            x[i] = abs(p[i] - m[i]) / (s[i] if s[i] != 0 else 1.0)
    return p, m, 100 * rma(x, L)


@njit(cache=True)
def labels(o, h, l, c, atr, slA, tpA, maxb, cost):
    n = len(c); RL = np.full(n, NAN); RS = np.full(n, NAN); HL = np.full(n, NAN); HS = np.full(n, NAN)
    GL = np.full(n, NAN); GS = np.full(n, NAN)
    for i in range(n - 1):
        a = atr[i]
        if np.isnan(a) or a <= 0:
            continue
        e = o[i+1]
        for s in (1, -1):
            risk = slA * a; sl = e - s * risk; tp = e + s * tpA * a
            ex = NAN; nb = 0
            for j in range(i + 1, n):
                nb += 1
                if s == 1:
                    if l[j] <= sl:
                        ex = min(o[j], sl); break
                    if h[j] >= tp:
                        ex = max(o[j], tp); break
                else:
                    if h[j] >= sl:
                        ex = max(o[j], sl); break
                    if l[j] <= tp:
                        ex = min(o[j], tp); break
                if nb >= maxb:
                    ex = c[j]; break
            if np.isnan(ex):
                continue
            g = s * (ex - e)
            if s == 1:
                GL[i] = g / risk; RL[i] = (g - cost * (e + ex)) / risk; HL[i] = nb
            else:
                GS[i] = g / risk; RS[i] = (g - cost * (e + ex)) / risk; HS[i] = nb
    return RL, RS, GL, GS, HL, HS


def bars_since_flip(d):
    out = np.zeros(len(d)); cnt = 0
    for i in range(len(d)):
        cnt = 0 if i == 0 or d[i] != d[i-1] else cnt + 1
        out[i] = cnt
    return out


def tf_context(g, rule, hours, pref):
    x = resample(g, rule)
    o, h, l, c = [x[k].to_numpy(np.float64) for k in ('open', 'high', 'low', 'close')]
    a = rma(tr(h, l, c), 14)
    OS = supertrend_ai(o, h, l, c, 10, 4, 4, 0.5, 10, 0, 1000)[0].astype(np.float64)
    _, _, adx = dmi(h, l, c, 14)
    f = pd.DataFrame({'avail': x.time + pd.Timedelta(hours=hours),
                      pref + 'st_dir': np.where(OS == 1, 1.0, -1.0),
                      pref + 'st_age': np.log1p(bars_since_flip(OS)),
                      pref + 'rsi14': rsi(c, 14), pref + 'adx': adx,
                      pref + 'dist_ema50': (c - ema(c, 50)) / a,
                      pref + 'ret6': (c - np.r_[np.full(6, NAN), c[:-6]]) / a})
    f.iloc[:60, 1:] = NAN
    return f


def coin_features(g, btc, with_labels=True, SL_ATR=2.0, TP_ATR=4.0, MAXB=48, COST=0.0008):
    o, h, l, c, v = [g[k].to_numpy(np.float64) for k in ('open', 'high', 'low', 'close', 'volume')]
    n = len(c); atr = rma(tr(h, l, c), 14)
    lag = lambda x, k: np.r_[np.full(k, NAN), x[:-k]]
    F = {'atrp': atr / c}
    for k in (1, 3, 6, 12, 24, 48, 96, 168):
        F[f'ret{k}'] = (c - lag(c, k)) / atr
    r14 = rsi(c, 14)
    F['rsi2'] = rsi(c, 2); F['rsi14'] = r14; F['rsi14_d3'] = r14 - lag(r14, 3)
    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    F['d_ema20'] = (c - e20) / atr; F['d_ema50'] = (c - e50) / atr; F['d_ema200'] = (c - e200) / atr
    F['ema50_slope'] = (e50 - lag(e50, 12)) / atr; F['ema200_slope'] = (e200 - lag(e200, 24)) / atr
    p, m, adx = dmi(h, l, c, 14)
    F['adx'] = adx; F['di_diff'] = p - m
    F['chop'] = chop(h, l, c, 14); F['er14'] = eff_ratio(c, 14); F['er48'] = eff_ratio(c, 48); F['r2_24'] = r2(c, 24)
    sd = stdev(c, 20); F['bbw_rank'] = percentrank(4 * sd / sma(c, 20), 200); F['bb_z'] = (c - sma(c, 20)) / sd
    F['atr_ratio'] = atr / sma(atr, 168)
    F['vr1'] = v / sma(v, 24); F['vr6'] = sma(v, 6) / sma(v, 168)
    hh20, ll20 = roll_max(h, 20), roll_min(l, 20); hh100, ll100 = roll_max(h, 100), roll_min(l, 100)
    F['pos20'] = (c - ll20) / (hh20 - ll20); F['pos100'] = (c - ll100) / (hh100 - ll100)
    F['d_hh100'] = (hh100 - c) / atr; F['d_ll100'] = (c - ll100) / atr
    rng = np.where(h - l > 0, h - l, NAN)
    F['clv'] = (c - l) / rng; F['body_atr'] = (c - o) / atr
    F['uwick'] = (h - np.maximum(o, c)) / atr; F['lwick'] = (np.minimum(o, c) - l) / atr
    OS, UP, LO = supertrend_ai(o, h, l, c, 10, 3, 3, 0.5, 10, 0, 1000)[:3]
    F['st1_dir'] = np.where(OS == 1, 1.0, -1.0); F['st1_age'] = np.log1p(bars_since_flip(OS))
    F['st1_dist'] = np.where(OS == 1, c - LO, UP - c) / atr
    t = g.time
    F['hour'] = t.dt.hour.to_numpy().astype(float); F['dow'] = t.dt.dayofweek.to_numpy().astype(float)
    X = pd.DataFrame(F); X['time'] = t.to_numpy(); X['close_t'] = (t + pd.Timedelta('1h')).to_numpy()
    for rule, hrs, pref in (('4h', 4, 'h4_'), ('12h', 12, 'h12_')):
        ctx = tf_context(g, rule, hrs, pref).sort_values('avail')
        X = pd.merge_asof(X.sort_values('close_t'), ctx, left_on='close_t', right_on='avail', direction='backward').drop(columns='avail')
    X = X.merge(btc, on='time', how='left')
    X['rs24'] = (c / lag(c, 24) - 1) * 100 - X['btc_ret24'].to_numpy()
    if with_labels:
        RL, RS, GL, GS, HL, HS = labels(o, h, l, c, atr, SL_ATR, TP_ATR, MAXB, COST)
        X['RL'], X['RS'], X['GL'], X['GS'], X['HL'], X['HS'] = RL, RS, GL, GS, HL, HS
    X['atr'] = atr
    X.iloc[:300, :] = NAN
    return X



XS_BASE_COLS = ['ret24', 'ret168', 'rsi14', 'd_ema200', 'vr1', 'ret6']
XS_FEATURES = [f'xs_rank_{c}' for c in XS_BASE_COLS] + ['xs_breadth_ema200', 'xs_mkt_ret24']


def cross_sectional(frames):
    """Cross-sectional ("coin vs market") features, computed at each hour ACROSS ALL COINS that
    have a valid value at that hour - same function used by train.py (many hours x many coins) and
    bot.py (one hour x the coins scanned this cycle), so the two are mechanically identical: the
    percentile rank at a given hour only ever depends on that hour's cross-section, never on
    history, so passing a single-row frame per coin reproduces exactly the row a full-history call
    would have produced for that same hour.
    frames: {symbol: DataFrame with a 'time' column + XS_BASE_COLS, one row per hour}. coin_
    features() blanks its first 300 warm-up rows entirely (including 'time') to NaN, so several
    coins' frames have many NaN-labeled rows; those can't be set_index()'d (duplicate NaN labels),
    so they're excluded from the ranking population here and naturally come back as NaN below via
    reindex (a dropped row's time no longer matches anything in the cleaned source index).
    Returns {symbol: DataFrame(time, xs_rank_<col>..., xs_breadth_ema200, xs_mkt_ret24)}, each
    aligned 1:1 (same length/order) with that symbol's input frame."""
    valid = {sym: df.dropna(subset=['time']) for sym, df in frames.items()}
    wide = {c: pd.concat({sym: df.set_index('time')[c] for sym, df in valid.items()}, axis=1)
            for c in XS_BASE_COLS}
    ranks = {c: wide[c].rank(axis=1, pct=True) for c in XS_BASE_COLS}
    is_valid = wide['d_ema200'].notna()
    n_valid = is_valid.sum(axis=1).replace(0, NAN)
    # cast the bool comparison to float BEFORE masking with .where(): masking a bool frame with
    # NaN upcasts it to 'object' dtype (bool has no NaN representation), which LightGBM's pandas
    # dtype check rejects even though every value is numeric - masking a float frame stays float64.
    above = (wide['d_ema200'] > 0).astype(float)
    breadth = above.where(is_valid).sum(axis=1) / n_valid
    mkt_ret24 = wide['ret24'].median(axis=1)
    out = {}
    for sym, df in frames.items():
        idx = df['time']
        d = pd.DataFrame({'time': idx.to_numpy()})
        for c in XS_BASE_COLS:
            d[f'xs_rank_{c}'] = ranks[c].reindex(idx)[sym].to_numpy().astype(float)
        d['xs_breadth_ema200'] = breadth.reindex(idx).to_numpy().astype(float)
        d['xs_mkt_ret24'] = mkt_ret24.reindex(idx).to_numpy().astype(float)
        out[sym] = d
    return out


def cross_sectional_vs_reference(ref_frames, query_frames):
    """Like cross_sectional(), but ranks every coin in `query_frames` against a FIXED reference
    population (`ref_frames`, in practice config.TRAIN_SYMBOLS) instead of against whatever
    happens to be in `query_frames` itself. This is what keeps live scoring's xs_* features
    mechanically identical to train.py's (which ranks every training coin against the same
    64-coin training population, hour by hour) even though the live scanned universe differs in
    membership and size from the training set and changes over time (Section D's measured
    train/serve skew between the two populations).
    ref_frames: {symbol: DataFrame(time, XS_BASE_COLS)} - the reference population, one row per
    hour (train.py passes full history; live passes just the last closed hour).
    query_frames: {symbol: DataFrame(time, XS_BASE_COLS)} - every coin needing xs_* features;
    may overlap with ref_frames (a reference-population coin IS part of ref_frames too).
    For a symbol present in ref_frames, its xs_rank_* is computed EXACTLY as cross_sectional()
    would (the coin's own pandas .rank(pct=True) within the reference population - no
    re-insertion, since it's already one of the ranked values). For a symbol absent from
    ref_frames, its xs_rank_* is the percentile its value WOULD get if inserted into the
    reference population at that hour, using the same average-tie-rank convention pandas'
    .rank(method='average', pct=True) uses for a real member: for n valid reference values with
    `lt` strictly less and `eq` exactly equal to x, pct = (lt + 0.5*eq + 1) / (n + 1).
    xs_breadth_ema200/xs_mkt_ret24 are computed from the reference population only, the same
    value for every query coin at that hour (train coin or not).
    Returns {symbol: DataFrame(time, xs_rank_<col>..., xs_breadth_ema200, xs_mkt_ret24)}, aligned
    1:1 with each symbol's query_frames input."""
    valid_ref = {sym: df.dropna(subset=['time']) for sym, df in ref_frames.items()}
    wide = {c: pd.concat({sym: df.set_index('time')[c] for sym, df in valid_ref.items()}, axis=1)
            for c in XS_BASE_COLS}
    ranks = {c: wide[c].rank(axis=1, pct=True) for c in XS_BASE_COLS}
    is_valid = wide['d_ema200'].notna()
    n_valid = is_valid.sum(axis=1).replace(0, NAN)
    above = (wide['d_ema200'] > 0).astype(float)
    breadth = above.where(is_valid).sum(axis=1) / n_valid
    mkt_ret24 = wide['ret24'].median(axis=1)

    out = {}
    for sym, df in query_frames.items():
        idx = df['time']
        d = pd.DataFrame({'time': idx.to_numpy()})
        if sym in valid_ref:
            for c in XS_BASE_COLS:
                d[f'xs_rank_{c}'] = ranks[c].reindex(idx)[sym].to_numpy().astype(float)
        else:
            for c in XS_BASE_COLS:
                col_wide = wide[c]
                vals = df[c].to_numpy(dtype=float)
                pct = np.full(len(idx), NAN)
                for i, (t, x) in enumerate(zip(idx, vals)):
                    if np.isnan(x) or t not in col_wide.index:
                        continue
                    row = col_wide.loc[t].dropna()
                    n = len(row)
                    if n == 0:
                        continue
                    lt = int((row < x).sum())
                    eq = int((row == x).sum())
                    pct[i] = (lt + 0.5 * eq + 1) / (n + 1)
                d[f'xs_rank_{c}'] = pct
        d['xs_breadth_ema200'] = breadth.reindex(idx).to_numpy().astype(float)
        d['xs_mkt_ret24'] = mkt_ret24.reindex(idx).to_numpy().astype(float)
        out[sym] = d
    return out


def btc_frame(b):
    """b: BTCUSDT 1H dataframe with columns time, close."""
    b = b.sort_values('time').reset_index(drop=True)
    bc = b.close.to_numpy(np.float64)
    lag = lambda x, k: np.r_[np.full(k, NAN), x[:-k]]
    return pd.DataFrame({'time': b.time, 'btc_ret24': (bc / lag(bc, 24) - 1) * 100,
                         'btc_ret168': (bc / lag(bc, 168) - 1) * 100,
                         'btc_d_ema200': (bc / ema(bc, 200) - 1) * 100})
