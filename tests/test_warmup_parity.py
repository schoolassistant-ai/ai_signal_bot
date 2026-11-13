"""T1.1b: train == live. Training computes features on the whole history of a coin; the live bot only has the last
config.WINDOW_BARS bars. Measured on real small-mode data (200 random coin-hours, window 2500): every feature agrees to
<= 1e-6 except the 12h-timeframe ones (h12_st_age <= 0.53 bars, h12_dist_ema50 <= 0.005, h12_adx <= 6e-4, h12_rsi14 <= 5e-5).
At the live minimum of 1000 bars the 12h features differ materially, so this test also pins the window size."""
import os
import sys

import numpy as np
import pytest

import config
import universe as U

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import warmup_parity as W  # noqa: E402
import train_futures as T  # noqa: E402

HOUR = 3_600_000
TOL = {'h12_st_age': 1.0, 'h12_rsi14': 1e-3, 'h12_adx': 1e-2, 'h12_dist_ema50': 0.02, 'h12_ret6': 1e-4, 'h12_st_dir': 0.0}
DEFAULT_TOL = 1e-6


def _bars(n, seed):
    rng = np.random.default_rng(seed)
    c = 10 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[10.0, c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.003, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.003, n)))
    q = 2e6 * (1 + 0.3 * rng.random(n))
    return np.column_stack([1_735_689_600_000 + np.arange(n) * HOUR, o, h, lo, c, q / c, q, np.zeros(n)])


def test_live_window_and_age_rule_are_what_the_measurement_assumed():
    assert config.WINDOW_BARS >= 2500            # the parity below was measured at 2500; a smaller window needs a re-measure
    assert U.MIN_AGE_BARS == config.MIN_BARS     # the training rank population uses the live bot's minimum history


@pytest.mark.parametrize('seed', [1, 2])
def test_features_from_the_live_window_equal_features_from_the_full_history(seed):
    a, btc = _bars(4800, seed), _bars(4800, 100 + seed)
    rng = np.random.default_rng(seed)
    base = T.base_feature_names()
    for t in rng.integers(config.WINDOW_BARS + 300, 4800, size=4):
        full = W.features_at(a, btc, int(t), None)
        live = W.features_at(a, btc, int(t), config.WINDOW_BARS)
        for n in base:
            x, y = float(full[n]), float(live[n])
            assert (np.isnan(x) and np.isnan(y)) or abs(x - y) <= TOL.get(n, DEFAULT_TOL), (n, t, x, y)


def test_a_coin_with_less_history_than_the_window_is_bit_identical():
    a, btc = _bars(1800, 5), _bars(1800, 6)
    full = W.features_at(a, btc, 1700, None)
    live = W.features_at(a, btc, 1700, config.WINDOW_BARS)
    for n in T.base_feature_names():
        assert (np.isnan(full[n]) and np.isnan(live[n])) or float(full[n]) == float(live[n]), n
