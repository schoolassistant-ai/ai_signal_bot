"""Futures-model universe and cross-sectional population: the ONE definition, shared by training
(train_futures.py) and the live/shadow side (T1.3). Pure functions, no I/O, no network.

Definitions (any change here changes training AND live together - that is the point):
  * vol24(t)      = sum of the quote volume of the last 24 CLOSED 1h futures bars, including the bar
                    that closes at t. NaN for the first 23 bars. NOT the exchange 24h ticker, and NOT
                    spot volume: the live SPOT bot filters on the spot 24h ticker quoteVolume
                    (config.MIN_VOLUME_USD); the futures model uses this closed-bar futures volume.
  * train rows    = vol24 >= TRAIN_MIN_VOL_USD (5M$)
  * rank population at an hour = every coin with a valid (non-NaN) value of that column at that hour,
                    whatever its volume (this is features.cross_sectional's population)
  * breadth / mkt_ret24 population = coins with vol24 >= BREADTH_MIN_VOL_USD (1M$)
  * CAUSAL (T1.1b): everything that decides whether a coin-hour is in the rank population or in the training set uses
    only data up to that hour - listing age in bars so far (>= MIN_AGE_BARS = the live bot's MIN_BARS), a trailing
    median ATR%, vol24, "not a synthetic gap bar". No whole-window statistic ever removes a coin; a delisted coin
    stays in until its own last bar. Rows whose feature window (GAP_BACK_BARS) or 48 h label window touches a filled
    gap, or whose label window runs past the coin's last bar, are dropped (gap_taint / horizon_ok).
"""
import numpy as np
import pandas as pd

import features as F

NAN = np.nan
HOUR_MS = 3_600_000
FUT_FEATURE_SET = 'fut1'                # feature-set tag the trainer writes into meta.json and the live futures builder produces
VOL_WINDOW_BARS = 24
TRAIN_MIN_VOL_USD = 5_000_000.0
BREADTH_MIN_VOL_USD = 1_000_000.0
SHADOW_MIN_VOL_USD = 10_000_000.0      # default trading universe of the futures challenger (T1.3)
MIN_AGE_BARS = 1000                    # listing age (bars so far) before a coin-hour counts; == config.MIN_BARS of the live bot
MIN_MEDIAN_ATRP = 0.003                # train rows only: trailing median ATR% below this is excluded (flat coins)
ATR_TRAIL_BARS = 720                   # 30 d trailing window for that median
ATR_TRAIL_MIN = 168                    # NaN (= not eligible) until this many ATR% values exist
MIN_FEATURE_BARS = 168                 # features.coin_features raises (7-day rolling windows) on fewer bars; pinned by a test
GAP_BACK_BARS = 300                    # a filled gap this far back taints the features (== the NaN warm-up span of coin_features)
LABEL_FWD_BARS = 48                    # label horizon (MAXB)
XS_COLS = F.XS_BASE_COLS               # ['ret24','ret168','rsi14','d_ema200','vr1','ret6']
_I_RET24 = XS_COLS.index('ret24')
_I_EMA200 = XS_COLS.index('d_ema200')

STABLE_BASES = frozenset({'USDC', 'FDUSD', 'TUSD', 'BUSD', 'USDP', 'DAI', 'USDE', 'USD1', 'RLUSD', 'EUR', 'AEUR', 'EURI',
                          'UST'})


# Delisted symbols are NOT in exchangeInfo, so their underlyingType cannot be looked up; non-crypto ones among them are listed
# here (found 2026-11-14 by diffing the data.binance.vision listing against exchangeInfo: 30 delisted, 28 crypto tokens and
# these 2 index baskets). Add a symbol here when a TradFi/index perp is delisted. CURRENT non-crypto symbols never need
# this list: they are caught by underlyingType != COIN.
NON_CRYPTO_DELISTED = frozenset({'FOOTBALLUSDT', 'BLUEBIRDUSDT'})


def classify_symbol(symbol, types):
    """None if the symbol belongs in the crypto universe, else the exclusion reason (a short string).
    types = {symbol: underlyingType} from exchangeInfo (current symbols only)."""
    if is_stable_symbol(symbol):
        return 'stablecoin base'
    if symbol in NON_CRYPTO_DELISTED:
        return 'non-crypto (delisted, maintained list)'
    t = types.get(symbol)
    if t is not None and t != 'COIN':
        return f'underlyingType {t}'
    return None


def vol24(quote_volume):
    """Trailing 24-bar sum of quote volume (float64 array in, float64 array out, NaN until 24 bars)."""
    q = pd.Series(np.asarray(quote_volume, dtype=np.float64))
    return q.rolling(VOL_WINDOW_BARS, min_periods=VOL_WINDOW_BARS).sum().to_numpy()


def trailing_median_atrp(high, low, close):
    """Causal replacement of the old whole-window median ATR%: median of ATR14/close over the last ATR_TRAIL_BARS bars
    ending at each bar (NaN until ATR_TRAIL_MIN values)."""
    h, l, c = (np.asarray(x, dtype=np.float64) for x in (high, low, close))
    v = F.rma(F.tr(h, l, c), 14) / c
    return pd.Series(v).rolling(ATR_TRAIL_BARS, min_periods=ATR_TRAIL_MIN).median().to_numpy()


def age_ok(n):
    """Bool [n]: the bar has >= MIN_AGE_BARS bars of history up to and including itself, counted from the start of the loaded
    data (grid start; for a coin listed before it that is a lower bound - harmless because the 90-day warm-up exceeds 1000 bars)."""
    return (np.arange(n) + 1) >= MIN_AGE_BARS


def gap_taint(filled, back=GAP_BACK_BARS, fwd=LABEL_FWD_BARS):
    """Bool [n]: a filled (synthetic) bar lies within [i - back, i + fwd] - the feature window or the label window of
    row i touches a gap."""
    f = np.asarray(filled, dtype=bool).astype(np.int64)
    n = len(f)
    c = np.concatenate([[0], np.cumsum(f)])
    i = np.arange(n)
    lo = np.maximum(0, i - back)
    hi = np.minimum(n, i + fwd + 1)
    return (c[hi] - c[lo]) > 0


def horizon_ok(n, fwd=LABEL_FWD_BARS):
    """Bool [n]: the whole label horizon exists inside this coin's own data (delisted/ended coins have no censored tail)."""
    return np.arange(n) <= (n - 1 - fwd)


def eligible(v24, min_vol):
    """Boolean mask: vol24 known and >= min_vol."""
    v = np.asarray(v24, dtype=np.float64)
    return np.where(np.isnan(v), False, v >= min_vol)


def is_stable_symbol(symbol):
    """USDT-quoted symbol whose BASE is a stablecoin / fiat (e.g. USDCUSDT)."""
    s = symbol.upper()
    base = s[:-4] if s.endswith('USDT') else s
    return base in STABLE_BASES


def xs_chunk(base, v24, breadth_min_vol=BREADTH_MIN_VOL_USD):
    """Cross-sectional features for a block of hours.
    base: float64 array [len(XS_COLS), hours, coins] (NaN = coin has no valid value that hour)
    v24:  float64 array [hours, coins]
    Returns (ranks float64 [len(XS_COLS), hours, coins], breadth [hours], mkt_ret24 [hours]).
    Every hour is independent of every other hour, so any chunking of the hours gives identical
    rows, and a single-hour call (live) reproduces the full-history call (training)."""
    k, h, n = base.shape
    ranks = np.empty_like(base)
    for i in range(k):
        ranks[i] = pd.DataFrame(base[i]).rank(axis=1, pct=True).to_numpy()
    valid = ~np.isnan(base[_I_EMA200])
    vol_ok = valid & (np.where(np.isnan(v24), -1.0, v24) >= breadth_min_vol)
    n_ok = vol_ok.sum(axis=1).astype(np.float64)
    above = ((base[_I_EMA200] > 0) & vol_ok).sum(axis=1).astype(np.float64)
    with np.errstate(invalid='ignore', divide='ignore'):
        breadth = np.where(n_ok > 0, above / np.where(n_ok > 0, n_ok, 1.0), NAN)
    r24 = pd.DataFrame(np.where(vol_ok, base[_I_RET24], NAN))
    mkt = r24.median(axis=1).to_numpy()
    return ranks, breadth, mkt


def cross_sectional_futures(frames, v24_by_sym, breadth_min_vol=BREADTH_MIN_VOL_USD):
    """Same interface and output as features.cross_sectional(), plus the vol24 mask for breadth and
    mkt_ret24. frames: {symbol: DataFrame(time, XS_BASE_COLS)}; v24_by_sym: {symbol: array/Series
    aligned with that frame's rows}. Returns {symbol: DataFrame(time, xs_rank_*, xs_breadth_ema200,
    xs_mkt_ret24)} aligned 1:1 with each input frame. This is what the live side calls (one hour)."""
    syms = list(frames)
    times = sorted({t for df in frames.values() for t in df['time'].dropna()})
    tix = pd.Index(times)
    base = np.full((len(XS_COLS), len(times), len(syms)), NAN)
    v24 = np.full((len(times), len(syms)), NAN)
    for j, s in enumerate(syms):
        df = frames[s].dropna(subset=['time'])
        pos = tix.get_indexer(df['time'])
        for i, c in enumerate(XS_COLS):
            base[i, pos, j] = df[c].to_numpy(dtype=np.float64)
        v24[pos, j] = np.asarray(v24_by_sym[s], dtype=np.float64)[frames[s]['time'].notna().to_numpy()]
    ranks, breadth, mkt = xs_chunk(base, v24, breadth_min_vol)
    out = {}
    for j, s in enumerate(syms):
        idx = frames[s]['time']
        pos = tix.get_indexer(idx)
        ok = pos >= 0
        d = pd.DataFrame({'time': idx.to_numpy()})
        for i, c in enumerate(XS_COLS):
            col = np.full(len(idx), NAN)
            col[ok] = ranks[i][pos[ok], j]
            d[f'xs_rank_{c}'] = col
        for name, arr in (('xs_breadth_ema200', breadth), ('xs_mkt_ret24', mkt)):
            col = np.full(len(idx), NAN)
            col[ok] = arr[pos[ok]]
            d[name] = col
        out[s] = d
    return out


# ---------------------------------------------------------------- T1.2: purge / embargo shared by training, walk-forward and the registry
EMBARGO_HOURS = 48          # >= the label horizon (LABEL_FWD_BARS); every split that separates train from test uses at least this


def purged_train_mask(hidx, test_lo, test_hi, embargo=EMBARGO_HOURS):
    """Walk-forward purge + embargo. hidx: grid-hour index of each candidate TRAIN row; the test fold is [test_lo, test_hi).
    A train row is kept only if its label window [h, h + LABEL_FWD_BARS] cannot overlap the test fold (h + embargo < test_lo)
    and it does not sit inside `embargo` hours after the fold (h >= test_hi + embargo), where slow state / overlapping
    labels of the test fold could leak back. The embargo can never be weakened below the label horizon."""
    h = np.asarray(hidx, dtype=np.int64)
    e = max(embargo, LABEL_FWD_BARS)
    return (h + e < test_lo) | (h >= test_hi + e)


def calib_slice(test_lo, calib_h):
    """[calib_lo, calib_hi) = the `calib_h` hours right before the test fold: the out-of-sample slice on which the threshold is set."""
    return int(test_lo) - int(calib_h), int(test_lo)


def calib_train_mask(hidx, test_lo, calib_h, embargo=EMBARGO_HOURS):
    """Train rows for a fold whose threshold is calibrated on the slice before it: a row's 48 h label window must end before the
    slice starts (h + embargo < calib_lo), so no training label sees the slice, and a fortiori not the test fold."""
    h = np.asarray(hidx, dtype=np.int64)
    calib_lo, _ = calib_slice(test_lo, calib_h)
    return h + max(embargo, LABEL_FWD_BARS) < calib_lo


def calib_slice_mask(hidx, test_lo, calib_h):
    h = np.asarray(hidx, dtype=np.int64)
    lo, hi = calib_slice(test_lo, calib_h)
    return (h >= lo) & (h < hi)



# ---------------------------------------------------------------- T1.3: the ONE per-coin row builder (training stage B AND the live futures feed)
def fill_gaps(a):
    """a: float64 [n,7] sorted bars (t, o, h, l, c, base_vol, quote_vol). Returns (dense array [n,8] with one row per hour
    from the first to the last bar and a 8th column = 1.0 for a SYNTHETIC bar, number of missing hours). A missing hour
    becomes a flat bar at the previous close with zero volume (never invented range or volume); the flag lets the
    pipeline keep such bars out of the rank population and drop every training row whose windows touch one."""
    if len(a) == 0:
        return np.zeros((0, 8)), 0
    t0, t1 = int(a[0, 0]), int(a[-1, 0])
    n = (t1 - t0) // HOUR_MS + 1
    out = np.zeros((n, 8))
    out[:, 0] = t0 + np.arange(n) * HOUR_MS
    pos = ((a[:, 0] - t0) // HOUR_MS).astype(np.int64)
    have = np.zeros(n, bool)
    have[pos] = True
    out[pos, :7] = a[:, :7]
    last_close = np.nan
    for i in range(n):
        if have[i]:
            last_close = out[i, 4]
        else:
            out[i, 1:5] = last_close
            out[i, 7] = 1.0
    return out, int(n - len(a))


def to_frame(a):
    """Dense array -> the DataFrame coin_features() expects. `volume` is the QUOTE volume (roadmap T1.1)."""
    return pd.DataFrame({'time': pd.to_datetime(a[:, 0].astype(np.int64), unit='ms'), 'open': a[:, 1], 'high': a[:, 2],
                         'low': a[:, 3], 'close': a[:, 4], 'volume': a[:, 6], 'quote_volume': a[:, 6]})


def btc_features(btc_arr):
    """BTC reference frame from the BTCUSDT FUTURES bars (dense array [n,8])."""
    return F.btc_frame(to_frame(btc_arr)[['time', 'close']])


def coin_frame(a, btc, with_labels=False, **label_kw):
    """The per-coin step shared by training and live: dense bars [n,8] -> coin_features (the live feature code, unchanged), the
    synthetic-bar flag, vol24 on closed futures quote volume, and `pop` = the bar is in the causal rank/breadth population
    (>= MIN_AGE_BARS bars so far AND a real bar). Caller guarantees n >= MIN_FEATURE_BARS."""
    X = F.coin_features(to_frame(a), btc, with_labels=with_labels, **label_kw)
    filled = a[:, 7] > 0
    v24 = vol24(a[:, 6])
    return dict(X=X, filled=filled, v24=v24, pop=age_ok(len(a)) & ~filled)


def crypto_population(symbols, types):
    """Symbols that belong in the crypto universe (classify_symbol is None). types = exchangeInfo underlyingType map."""
    return [s for s in symbols if classify_symbol(s, types) is None]


def live_hour(arrays, t_ms, feature_names, trade_min_vol=SHADOW_MIN_VOL_USD):
    """Live/shadow side of the futures model for ONE hour t (open time of the last closed bar), built from the last bars of each coin
    exactly like training: arrays = {symbol: dense float64 [n,8] ending at t_ms} for the ALREADY classified crypto population,
    must contain 'BTCUSDT'. Returns a DataFrame, one row per coin that is in the rank population at t and has all base features:
      the model columns `feature_names` (base features + xs_*), plus symbol, time, close, atr, vol24,
      train_elig (the training-row definition at t that needs no future: vol24 >= TRAIN_MIN_VOL_USD, trailing median ATR% >= MIN_MEDIAN_ATRP,
                  no synthetic bar in the last GAP_BACK_BARS bars) - the signal-rate monitor's denominator,
      trade_ok   (train_elig and vol24 >= trade_min_vol) - the coins a shadow book may open.
    Coins whose last bar is not t, or with < MIN_FEATURE_BARS bars, are not in the population (live has no later bar to fill from)."""
    if 'BTCUSDT' not in arrays or int(arrays['BTCUSDT'][-1, 0]) < int(t_ms):
        return pd.DataFrame()        # a stale/missing BTC reference makes every coin NaN: the caller must see an EMPTY hour, not a wrong one
    btc = btc_features(arrays['BTCUSDT'])
    xs_in, v24_in, rows = {}, {}, {}
    for s, a in arrays.items():
        if len(a) < MIN_FEATURE_BARS or int(a[-1, 0]) != int(t_ms):
            continue
        cf = coin_frame(a, btc, with_labels=False)
        X = cf['X']
        last = X.iloc[[-1]]
        v = float(cf['v24'][-1])
        pop = bool(cf['pop'][-1])
        f = last[['time'] + F.XS_BASE_COLS].copy()
        if not pop:
            f.loc[:, F.XS_BASE_COLS] = np.nan
        xs_in[s], v24_in[s] = f.reset_index(drop=True), np.array([v if pop else np.nan])
        atr_ok = np.nan_to_num(trailing_median_atrp(a[:, 2], a[:, 3], a[:, 4])[-1], nan=-1.0) >= MIN_MEDIAN_ATRP
        taint = bool(gap_taint(cf['filled'], fwd=0)[-1])
        rows[s] = (last, pop, v, bool(atr_ok), taint)
    if not xs_in:
        return pd.DataFrame()
    xs = cross_sectional_futures(xs_in, v24_in)
    out = []
    base_names = [n for n in feature_names if n not in F.XS_FEATURES]
    for s, (last, pop, v, atr_ok, taint) in rows.items():
        if not pop:
            continue
        r = pd.concat([last[base_names].reset_index(drop=True), xs[s].drop(columns='time').reset_index(drop=True)], axis=1)
        if np.isnan(float(r['ret168'].iloc[0])):
            continue        # == the trainer's validity rule (RL, RS, ret168 non-NaN); other NaNs (flat range, zero stdev) stay NaN for LightGBM exactly as in training
        elig = bool(v >= TRAIN_MIN_VOL_USD and atr_ok and not taint)
        r['symbol'], r['time'] = s, last['time'].iloc[0]
        r['close'], r['atr'] = float(arrays[s][-1, 4]), float(last['atr'].iloc[0])
        r['vol24'], r['train_elig'] = v, elig
        r['trade_ok'] = bool(elig and v >= trade_min_vol)
        out.append(r)
    if not out:
        return pd.DataFrame()
    res = pd.concat(out, ignore_index=True)
    res[list(feature_names)] = res[list(feature_names)].astype(np.float32)      # the trainer stores float32 shards: same values into the model
    return res
