"""T1.3 step 1: train == live for the futures model. The live/shadow side builds one hour from the LAST config.WINDOW_BARS bars of each
coin through universe.live_hour (the same coin_frame + xs function the trainer uses); every row the trainer wrote for that hour must be
reproduced (features to the pinned tolerances, membership exactly), and the population rules (TradFi, age, synthetic bars, last-bar == t)
must behave like training."""
import json

import numpy as np
import pandas as pd
import pytest

import config
import features as F
import train_futures as T
import universe as U
from test_train_futures import HOUR, T0, job, _run, _synth  # noqa: F401  (job = the synthetic multi-coin pipeline fixture)

TOL = {'h12_st_age': 1.0, 'h12_rsi14': 1e-3, 'h12_adx': 1e-2, 'h12_dist_ema50': 0.02, 'h12_ret6': 1e-4, 'h12_st_dir': 0.0}
DEFAULT_TOL = 1e-6      # same table as tests/test_warmup_parity.py (measured at WINDOW_BARS = 2500)


def _window(raw, t_ms):
    """What the live feed holds at hour t: every coin's last WINDOW_BARS bars up to and including t (coins that already ended are absent)."""
    out = {}
    for s, a in raw.items():
        a = a[a[:, 0] <= t_ms]
        if len(a):
            out[s] = a[-config.WINDOW_BARS:]
    return out


@pytest.fixture
def built(job):
    cfg, state = job
    _run(cfg)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    raw = {s: np.load(T.P(cfg, 'raw', s + '.npy')) for s in uni['coins']}
    shards = {s: np.load(T.P(cfg, 'shards', s + '.full.npz')) for s in uni['coins']}
    return cfg, uni, raw, shards


def test_the_trainer_tags_models_with_the_live_feature_set_constant(built):
    cfg, uni, raw, shards = built
    meta = [json.load(open(T.P(cfg, 'models_fut', d, 'meta.json'))) for d in __import__('os').listdir(T.P(cfg, 'models_fut'))][0]
    assert meta['feature_set'] == U.FUT_FEATURE_SET == 'fut1'


@pytest.mark.parametrize('k', [2550, 2700, 2850])
def test_live_hour_reproduces_every_training_row_of_that_hour(built, k):
    cfg, uni, raw, shards = built
    t_ms = T0 + k * HOUR
    names = T.all_feature_names()
    live = U.live_hour(_window(raw, t_ms), t_ms, names)
    assert len(live) >= 4
    seen = 0
    for s, z in shards.items():
        hidx_t = (t_ms - uni['grid_start_ms']) // HOUR
        m = z['hidx'].astype(np.int64) == hidx_t
        row = live[live.symbol == s]
        if not m.any():
            # the trainer has no row for this coin-hour: live must not call it a training-eligible row either (no forward filter fires in this fixture)
            assert row.empty or not bool(row.train_elig.iloc[0]), s
            continue
        assert len(row) == 1 and bool(row.train_elig.iloc[0]), s
        ref = dict(zip(names, z['X'][m][0].astype(np.float64)))
        for n in names:
            x, y = ref[n], float(row[n].iloc[0])
            assert (np.isnan(x) and np.isnan(y)) or abs(x - y) <= TOL.get(n, DEFAULT_TOL) + 1e-6 * abs(x), (s, n, x, y)
        seen += 1
    assert seen >= 4


def test_every_feature_the_futures_model_needs_is_produced_and_finite(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    live = U.live_hour(_window(raw, t_ms), t_ms, names)
    assert len(names) == 65 and not live[names].isna().any().any()
    assert {'symbol', 'time', 'close', 'atr', 'vol24', 'train_elig', 'trade_ok'} <= set(live.columns)
    assert (live.time == pd.Timestamp(t_ms, unit='ms')).all()


def test_tradifi_and_stable_symbols_never_enter_the_rank_population(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    types = {'TSLAUSDT': 'EQUITY', 'XAUUSDT': 'COMMODITY', 'AAAUSDT': 'COIN'}
    extra = {'TSLAUSDT': _synth(3000, 91)[:, :7], 'XAUUSDT': _synth(3000, 92)[:, :7], 'USDCUSDT': _synth(3000, 93)[:, :7]}
    full = dict(raw)
    for s, a in extra.items():
        d, _ = U.fill_gaps(a)
        full[s] = d
    win = _window(full, t_ms)
    keep = set(U.crypto_population(win, types))
    assert 'TSLAUSDT' not in keep and 'XAUUSDT' not in keep and 'USDCUSDT' not in keep and 'AAAUSDT' in keep
    filtered = U.live_hour({s: a for s, a in win.items() if s in keep}, t_ms, names)
    base = U.live_hour(_window(raw, t_ms), t_ms, names)
    pd.testing.assert_frame_equal(filtered.reset_index(drop=True), base.reset_index(drop=True))
    unfiltered = U.live_hour(win, t_ms, names)               # sensitivity: without the filter the ranks DO change
    assert not np.allclose(unfiltered[unfiltered.symbol.isin(base.symbol)]['xs_rank_ret24'].to_numpy(), base['xs_rank_ret24'].to_numpy())


def test_no_lookahead_changing_every_bar_after_t_changes_nothing_at_t(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    win = _window(raw, t_ms)
    ref = U.live_hour(win, t_ms, names)
    # row-level: coin_frame on a[:k] vs a[:k+m] at row k-1 (X, vol24, pop, trailing ATR median) - bars after k-1 are mutated wildly
    a = raw['AAAUSDT']
    k = 2700
    btc = U.btc_features(raw['BTCUSDT'])
    c1 = U.coin_frame(a[:k], U.btc_features(raw['BTCUSDT'][:k]))
    mut = a.copy()
    rng = np.random.default_rng(3)
    mut[k:, 1:5] *= 1 + rng.normal(0, 0.2, (len(mut) - k, 4))
    mut[k:, 5:7] *= 7
    bm = raw['BTCUSDT'].copy(); bm[k:, 1:5] *= 3
    c2 = U.coin_frame(mut[:k + 200], U.btc_features(bm[:k + 200]))
    for col in c1['X'].columns:
        x, y = c1['X'][col].to_numpy()[k - 1], c2['X'][col].to_numpy()[k - 1]
        assert (pd.isna(x) and pd.isna(y)) or x == y, col
    assert c1['v24'][k - 1] == c2['v24'][k - 1] and c1['pop'][k - 1] == c2['pop'][k - 1]
    assert U.trailing_median_atrp(a[:k, 2], a[:k, 3], a[:k, 4])[-1] == U.trailing_median_atrp(mut[:k + 200, 2], mut[:k + 200, 3], mut[:k + 200, 4])[k - 1]
    # hour-level: mutate every bar after t in every coin, then cut at t as the live window does -> identical hour
    mraw = {s: np.where(np.arange(len(x))[:, None] > int((t_ms - x[0, 0]) // HOUR), x * np.r_[1, np.full(7, 1.7)], x) for s, x in raw.items()}
    pd.testing.assert_frame_equal(U.live_hour(_window(mraw, t_ms), t_ms, names), ref)
    # the window cut itself is what keeps later bars out: handing live_hour bars past t drops those coins instead of using them
    assert U.live_hour(raw, t_ms, names).empty


def test_warmup_parity_on_long_histories_window_2500_vs_full_history():
    names = T.all_feature_names()
    n = 9000
    raw = {s + 'USDT': np.column_stack([T0 + np.arange(n) * HOUR, *_synth(n, 200 + i)[:, 1:7].T, np.zeros(n)])
           for i, s in enumerate(['BTC', 'AAA', 'BBB', 'CCC', 'DDD', 'EEE', 'FFF', 'GGG'])}
    for t_i in (6000, 8000, 8900):
        t_ms = T0 + t_i * HOUR
        full = {s: a[:t_i + 1] for s, a in raw.items()}
        win = {s: a[t_i + 1 - config.WINDOW_BARS:t_i + 1] for s, a in raw.items()}
        lf, lw = U.live_hour(full, t_ms, names), U.live_hour(win, t_ms, names)
        assert len(lf) == len(lw) >= 6
        for nme in names:
            if nme.startswith('xs_'):
                continue
            x, y = lf[nme].to_numpy(np.float64), lw[nme].to_numpy(np.float64)
            tol = TOL.get(nme, DEFAULT_TOL)
            assert np.all((np.isnan(x) & np.isnan(y)) | (np.abs(x - y) <= tol + 1e-5 * np.abs(x))), (nme, t_i, np.nanmax(np.abs(x - y)))
        # xs: ranks may only move where a tolerated feature moved; with this fixture they must agree to a small bound
        for nme in names:
            if nme.startswith('xs_'):
                assert np.nanmax(np.abs(lf[nme].to_numpy(np.float64) - lw[nme].to_numpy(np.float64))) <= 0.15, (nme, t_i)


def test_flat_range_coin_with_nan_features_is_still_a_row_like_in_training():
    names = T.all_feature_names()
    n = 3000
    raw = {s + 'USDT': np.column_stack([T0 + np.arange(n) * HOUR, *_synth(n, 300 + i)[:, 1:7].T, np.zeros(n)]) for i, s in enumerate(['BTC', 'AAA', 'BBB', 'CCC'])}
    a = raw['CCCUSDT'].copy()
    a[-30:, 1:5] = a[-31, 4]            # a dead-flat tape: high == low -> clv / pos / bb_z are NaN, ret168 is not
    raw['CCCUSDT'] = a
    t_ms = int(a[-1, 0])
    out = U.live_hour(raw, t_ms, names)
    r = out[out.symbol == 'CCCUSDT']
    assert len(r) == 1 and r[names].isna().any(axis=1).iloc[0]


def test_stale_btc_gives_an_empty_hour_and_a_real_missing_hour_goes_through_fill_gaps():
    names = T.all_feature_names()
    n = 3000
    raw = {s + 'USDT': np.column_stack([T0 + np.arange(n) * HOUR, *_synth(n, 400 + i)[:, 1:7].T]) for i, s in enumerate(['BTC', 'AAA', 'BBB'])}
    dense = {s: U.fill_gaps(a)[0] for s, a in raw.items()}
    t_ms = int(dense['AAAUSDT'][-1, 0])
    assert len(U.live_hour(dense, t_ms, names)) == 3
    stale = dict(dense)
    stale['BTCUSDT'] = dense['BTCUSDT'][:-1]
    assert U.live_hour(stale, t_ms, names).empty
    holed = dict(raw)
    holed['AAAUSDT'] = np.delete(raw['AAAUSDT'], 2900, axis=0)           # one missing hour 100 bars back
    d, gaps = U.fill_gaps(holed['AAAUSDT'])
    assert gaps == 1 and d[2900, 7] == 1.0
    dense['AAAUSDT'] = d
    out = U.live_hour(dense, t_ms, names)
    r = out[out.symbol == 'AAAUSDT'].iloc[0]
    assert not bool(r.train_elig) and not bool(r.trade_ok)                # synthetic bar inside the last 300 bars
    assert bool(out[out.symbol == 'BBBUSDT'].iloc[0].train_elig)


def test_live_features_are_float32_like_the_trainer_shards(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    out = U.live_hour(_window(raw, t_ms), t_ms, T.all_feature_names())
    assert all(out[n].dtype == np.float32 for n in T.all_feature_names())


def test_population_rules_last_bar_age_synthetic_bar(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    win = _window(raw, t_ms)
    base = U.live_hour(win, t_ms, names)
    assert 'DDDUSDT' not in set(base.symbol)                    # delisted at 2600: its last bar is not t
    short = dict(win)
    short['AAAUSDT'] = win['AAAUSDT'][-(U.MIN_AGE_BARS - 1):]   # < MIN_AGE_BARS bars of history: not in the rank population
    assert 'AAAUSDT' not in set(U.live_hour(short, t_ms, names).symbol)
    # ... and its values do not take part in anyone's rank/breadth either: identical to a population that never had the coin
    gone = {s: a for s, a in win.items() if s != 'AAAUSDT'}
    pd.testing.assert_frame_equal(U.live_hour(short, t_ms, names).reset_index(drop=True), U.live_hour(gone, t_ms, names).reset_index(drop=True))
    gap = dict(win)
    a = win['BBBUSDT'].copy()
    a[-50, 7] = 1.0                                             # a synthetic bar 50 hours back
    gap['BBBUSDT'] = a
    g = U.live_hour(gap, t_ms, names)
    r = g[g.symbol == 'BBBUSDT']
    assert len(r) == 1 and not bool(r.train_elig.iloc[0]) and not bool(r.trade_ok.iloc[0])      # tainted back-window: never a candidate
    b = a.copy()
    b[-1, 7] = 1.0                                              # the CURRENT bar synthetic: not in the population at all
    gap['BBBUSDT'] = b
    assert 'BBBUSDT' not in set(U.live_hour(gap, t_ms, names).symbol)
    gone = {s: a for s, a in win.items() if s != 'BBBUSDT'}
    pd.testing.assert_frame_equal(U.live_hour(gap, t_ms, names).reset_index(drop=True), U.live_hour(gone, t_ms, names).reset_index(drop=True))


def test_volume_tiers_train_5m_trade_10m(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    win = _window(raw, t_ms)
    lo = dict(win)
    a = win['EEEUSDT'].copy()
    a[:, 5:7] *= 0.15            # vol24 ~ 7.8M: train row, but below the 10M$ trade tier
    lo['EEEUSDT'] = a
    out = U.live_hour(lo, t_ms, names)
    r = out[out.symbol == 'EEEUSDT'].iloc[0]
    assert U.TRAIN_MIN_VOL_USD <= r.vol24 < U.SHADOW_MIN_VOL_USD and bool(r.train_elig) and not bool(r.trade_ok)
    assert bool(out[out.symbol == 'AAAUSDT'].iloc[0].trade_ok)
    a2 = win['EEEUSDT'].copy()
    a2[:, 5:7] *= 0.05           # ~2.6M: in the rank population (>= 1M breadth tier) but not a training row
    lo['EEEUSDT'] = a2
    r2 = U.live_hour(lo, t_ms, names)
    r2 = r2[r2.symbol == 'EEEUSDT'].iloc[0]
    assert not bool(r2.train_elig) and not bool(r2.trade_ok)


def test_window_is_the_parity_window():
    assert config.WINDOW_BARS >= 2500 and U.MIN_AGE_BARS == config.MIN_BARS
