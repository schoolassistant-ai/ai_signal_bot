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


def test_no_lookahead_the_hour_does_not_change_when_later_bars_exist(built):
    cfg, uni, raw, shards = built
    t_ms = T0 + 2700 * HOUR
    names = T.all_feature_names()
    cut = U.live_hour(_window({s: a[a[:, 0] <= t_ms] for s, a in raw.items()}, t_ms), t_ms, names)
    longer = U.live_hour(_window(raw, t_ms), t_ms, names)       # raw still holds hours after t; _window must not let them in, and nothing may depend on them
    pd.testing.assert_frame_equal(cut, longer)
    # and feeding later bars directly is refused: a coin whose last bar is not t is not in the population
    late = U.live_hour(raw, t_ms, names)
    assert late.empty or set(late.symbol) <= set(longer.symbol)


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
