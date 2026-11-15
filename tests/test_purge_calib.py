"""T1.2: purge/embargo shared in universe.py (property test), calibration-slice geometry, calib30 walk-forward policy."""
import numpy as np
import pytest

import train_futures as T
import universe as U
import wf_futures as W

PARAMS = dict(objective='regression', learning_rate=0.1, num_leaves=7, min_data_in_leaf=20, verbose=-1, num_threads=1, seed=1)
QUIET = dict(log=lambda *a: None)


def test_purged_train_mask_lives_in_universe_and_train_futures_reexports_it():
    assert T.purged_train_mask is U.purged_train_mask and T.EMBARGO_HOURS == U.EMBARGO_HOURS == 48


@pytest.mark.parametrize('seed', range(40))
def test_property_no_train_label_window_reaches_the_test_fold(seed):
    rng = np.random.default_rng(seed)
    h = np.arange(0, 4000)
    lo = int(rng.integers(200, 3000))
    hi = lo + int(rng.integers(24, 800))
    emb = int(rng.integers(0, 120))
    keep = U.purged_train_mask(h, lo, hi, embargo=emb)
    k = h[keep]
    eff = max(emb, U.LABEL_FWD_BARS)
    assert not np.any((k + U.LABEL_FWD_BARS >= lo) & (k < hi))              # a kept row's [h, h+48] never touches the fold
    assert np.all((k + eff < lo) | (k >= hi + eff))                           # >= 48 h on both sides, whatever embargo is asked for


def test_calib_geometry_train_slice_test_are_ordered_with_a_48h_gap():
    t_lo, c = 10_000, 720
    cl, ch = U.calib_slice(t_lo, c)
    assert (cl, ch) == (t_lo - c, t_lo)
    h = np.arange(0, t_lo + 500)
    tr = U.calib_train_mask(h, t_lo, c)
    assert tr.any() and h[tr].max() + U.LABEL_FWD_BARS < cl                    # no label window of a train row reaches the slice
    assert h[tr].max() + U.EMBARGO_HOURS < cl
    sl = U.calib_slice_mask(h, t_lo, c)
    assert h[sl].min() == cl and h[sl].max() == ch - 1                         # slice precedes the test fold
    assert not np.any(tr & sl)


def test_calib_embargo_cannot_be_weakened_below_the_label_horizon():
    h = np.arange(0, 5000)
    tr = U.calib_train_mask(h, 3000, 720, embargo=0)
    assert h[tr].max() + U.LABEL_FWD_BARS < 3000 - 720


def _synthetic_D(n_coins=6, n_h=1800, seed=0):
    rng = np.random.default_rng(seed)
    rows = n_coins * n_h
    hidx = np.tile(np.arange(n_h), n_coins).astype(np.int64)
    cid = np.repeat(np.arange(n_coins), n_h).astype(np.int32)
    x = rng.normal(size=(rows, 3)).astype(np.float32)
    drift = (hidx / n_h * 2.0 - 1.0).astype(np.float32)                         # the prediction distribution shifts over time
    X = np.c_[x, drift].astype(np.float32)
    y = (0.4 * x[:, 0] + 0.1 * rng.normal(size=rows)).astype(np.float32)
    return dict(X=X, hidx=hidx, cid=cid, RL=y, RS=-y, V=np.full(rows, 2e7, np.float32),
                HL=np.full(rows, 10, np.float32), HS=np.full(rows, 10, np.float32))


def test_run_walk_forward_calib30_threshold_comes_from_the_slice_and_default_is_unchanged():
    D = _synthetic_D()
    folds = [(1000, 1300), (1300, 1600)]
    out_q, info_q = T.run_walk_forward(D, folds, 0, PARAMS, 20, stride=2, **QUIET)
    out_c, info_c = T.run_walk_forward(D, folds, 0, PARAMS, 20, stride=2, thr_policy='calib30', calib_days=1, **QUIET)
    assert all(i['thr_policy'] == 'train_q95' for i in info_q) and all(i['thr_policy'] == 'calib30' for i in info_c)
    assert info_c[0]['calib_rows'] > 0 and info_c[0]['train_rows'] < info_q[0]['train_rows']      # calibration costs training rows
    out_q2, _ = T.run_walk_forward(D, folds, 0, PARAMS, 20, stride=2, **QUIET)
    assert np.array_equal(out_q['h'], out_q2['h']) and np.array_equal(out_q['R'], out_q2['R'])    # train_q95 path deterministic
    assert info_c[0]['thr_L'] != info_q[0]['thr_L']


def test_calib30_train_rows_never_reach_the_calibration_slice():
    D = _synthetic_D()
    seen = {}
    real = U.calib_train_mask

    def spy(h, t_lo, c, embargo=U.EMBARGO_HOURS):
        m = real(h, t_lo, c, embargo)
        seen[t_lo] = (int(h[m].max()), t_lo - c)
        return m
    U.calib_train_mask = spy
    try:
        T.run_walk_forward(D, [(1000, 1300)], 0, PARAMS, 10, stride=2, thr_policy='calib30', calib_days=1, **QUIET)
    finally:
        U.calib_train_mask = real
    mx, cl = seen[1000]
    assert mx + 48 < cl


def test_unknown_policy_refused():
    with pytest.raises(ValueError):
        T.run_walk_forward(_synthetic_D(2, 300), [(200, 250)], 0, {}, 1, thr_policy='nope', **QUIET)


# ---- calib30 verdict (pre-registered criteria, PROGRESS T1.2) ----
def _res(mean=0.12, maxdd_mtm=-0.12, halves=(0.1, 0.1, 0.1, 0.1, -0.05)):
    by_half = {f'2025H{i}': dict(n=50, mean=m, se=0.05, win=0.5) for i, m in enumerate(halves, 1)}
    return {W.TIERS[0]: dict(taken=dict(n=500, mean=mean, se=0.03), maxdd_mtm=maxdd_mtm, by_half=by_half)}


def _info(rates):
    return [dict(fold=i, test_rows=1000, signals=int(r * 1000), signal_rate=r) for i, r in enumerate(rates)]


GOOD = [0.05, 0.06, 0.04, 0.05, 0.07, 0.05, 0.04, 0.06]


def test_calib30_verdict_adopt_when_c1_and_c2_hold():
    ok, line = W.calib30_verdict(_res(), _info(GOOD))
    assert ok and line.startswith('CALIB30 VERDICT: ADOPT') and 'C1 ok' in line and 'C2 ok' in line


@pytest.mark.parametrize('rates,res,why', [
    (GOOD[:4] + [0.16] + GOOD[5:], _res(), 'C1'),                                    # a fold above 15%
    ([0.05, 0.12, 0.11, 0.05, 0.05, 0.05, 0.05, 0.05], _res(), 'C1'),                # 2 folds outside [2.5%, 10%]
    (GOOD, _res(mean=0.08), 'C2'),                                                   # below +0.081
    (GOOD, _res(halves=(0.1, -0.1, -0.1, 0.1, -0.05)), 'C2'),                        # positive in < 4 half-years
    (GOOD, _res(maxdd_mtm=-0.30), 'C2'),                                             # MTM maxDD worse than -25%
])
def test_calib30_verdict_do_not_adopt(rates, res, why):
    ok, line = W.calib30_verdict(res, _info(rates))
    assert not ok and line.startswith('CALIB30 VERDICT: DO NOT ADOPT') and f'{why} FAIL' in line


def test_calib30_verdict_one_fold_outside_band_is_still_ok():
    ok, _ = W.calib30_verdict(_res(), _info([0.05, 0.11] + GOOD[2:]))
    assert ok
