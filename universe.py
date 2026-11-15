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

