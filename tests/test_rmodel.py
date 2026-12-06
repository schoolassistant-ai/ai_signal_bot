"""R-model (rmodel_research + the opt-in monthly stage MONTHLY_RMODEL). Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
import rmodel_research as RM
import s1rm1_research as S1
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

HOUR_MS = 3_600_000
G0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def test_auc_ties_and_missing_class():
    assert RM.auc(np.zeros(10), np.arange(10) % 2 == 0) == 0.5
    assert RM.auc(np.arange(10.0), np.arange(10) >= 5) == 1.0
    assert RM.auc(np.arange(10.0), np.arange(10) < 5) == 0.0
    assert RM.auc(np.arange(5.0), np.ones(5, bool)) is None


def _D(n_h=300, n_c=12, seed=0):
    rng = np.random.default_rng(seed)
    coins = [f'C{j}USDT' for j in range(n_c)]
    raw = {}
    for j, c in enumerate(coins):
        a = np.zeros((n_h, 7))
        a[:, 0] = G0 + np.arange(n_h) * HOUR_MS
        a[:, 4] = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n_h)))
        raw[c] = a
    hidx = np.tile(np.arange(n_h), n_c)
    cid = np.repeat(np.arange(n_c), n_h)
    mk = rng.normal(0, 1, (n_h, 3))                                     # 3 market-level columns (identical across coins) + 2 coin-level
    X = np.concatenate([mk[hidx], rng.normal(0, 1, (len(hidx), 2))], axis=1).astype(np.float32)
    return dict(coins=coins, hidx=hidx, cid=cid, V=np.full(len(hidx), 1e7), X=X, feats=['btc_d_ema200', 'm2', 'm3', 'c1', 'c2']), raw


def test_market_columns_are_the_ones_identical_across_coins():
    D, _ = _D()
    assert RM.market_columns(D, n_hours=50, min_rows=5) == [0, 1, 2]
    hs, Xh, bad = RM.hourly_table(D, [0, 1, 2], 300)
    assert len(hs) == 300 and Xh.shape == (300, 3) and bad.max() == 0
    assert RM.hourly_table(D, [0, 3], 300)[2][1] > 0.9            # a coin-level column is flagged as not constant
    assert np.array_equal(Xh[:, 0], D['X'][:300, 0])


def test_the_target_reads_only_bars_after_the_hour_and_never_beyond_h_plus_48():
    D, raw = _D()
    M0, btc0, cnt0 = RM.forward_targets(D, raw, G0, 300, 5e6)
    assert np.isnan(M0[252:]).all() and np.isfinite(M0[:252]).all() and (cnt0[:252] == 12).all()
    h = 100
    c = np.array([raw[x][:, 4] for x in D['coins']])
    assert abs(M0[h] - np.mean(c[:, h + 48] / c[:, h] - 1)) < 1e-9
    raw2 = {k: v.copy() for k, v in raw.items()}
    for v in raw2.values():
        v[h + 49:, 4] *= 3.0                                           # bars AFTER h + 48 change
    M1, _, _ = RM.forward_targets(D, raw2, G0, 300, 5e6)
    assert M1[h] == M0[h] and not np.array_equal(M1[200], M0[200])
    raw3 = {k: v.copy() for k, v in raw.items()}
    for v in raw3.values():
        v[:h, 4] *= 5.0                                                # bars BEFORE h change (the ratio of later bars is unchanged)
    M2, _, _ = RM.forward_targets(D, raw3, G0, 300, 5e6)
    assert abs(M2[h] - M0[h]) < 1e-9
    assert np.isnan(RM.forward_targets(D, raw, G0, 300, 5e8)[0]).all()      # tier volume filter: nobody qualifies


def test_walk_q_is_out_of_sample_and_ignores_the_purge_zone_and_the_future():
    rng = np.random.default_rng(1)
    n_h = 1400
    hs = np.arange(n_h)
    Xh = rng.normal(0, 1, (n_h, 4)).astype(np.float32)
    M = np.where(Xh[:, 0] + rng.normal(0, 0.5, n_h) > 0, 0.01, -0.01)
    M[n_h - 48:] = np.nan
    folds = [(900, 1100), (1100, 1300)]
    old = RM.MIN_TRAIN_HOURS
    RM.MIN_TRAIN_HOURS = 100
    try:
        q, info = RM.walk_q(hs, Xh, M, folds, 0)
        assert np.isnan(q[:900]).all() and np.isfinite(q[900:1300]).all() and np.isnan(q[1300:]).all() and set(info) == {0, 1}
        auc_ = RM.auc(q[900:1300], M[900:1300] > 0)
        assert auc_ > 0.8
        M2 = M.copy()
        M2[900 - 48:] = -M2[900 - 48:]                                  # the purge zone and everything after the fold start flips
        q2, _ = RM.walk_q(hs, Xh, M2, folds, 0)
        assert np.array_equal(q[900:1100], q2[900:1100])                # fold 0 is fitted on hours <= 851 only
        assert not np.array_equal(q[1100:1300], q2[1100:1300])
        qs, _ = RM.walk_q(hs, Xh, M, folds, 0, shuffle=True)
        assert abs(RM.auc(qs[900:1300], M[900:1300] > 0) - 0.5) < 0.2
    finally:
        RM.MIN_TRAIN_HOURS = old


def test_r1_keep_and_agree_rules():
    q = np.full(100, np.nan)
    q[10], q[20], q[30], q[40], q[150 - 100] = 0.7, 0.3, 0.5, 0.8, 0.45
    folds = [(0, 60), (60, 120)]
    info = {0: dict(m=0.5, cuts=(0.4, 0.6))}
    h = np.array([10, 10, 20, 20, 30, 40, 50])
    side = np.array([1, -1, 1, -1, 1, -1, 1])
    keep, n_noq = RM.r1_keep(h, side, q, info, folds)
    assert keep.tolist() == [True, False, False, True, True, False, False] and n_noq == 0
    T = dict(h=np.array([10, 20, 40]), side=np.array([1, 1, -1]), fold=np.array([0, 0, 0]))
    ag = RM.agree_of(T, q, info)
    assert ag.tolist() == [1.0, -1.0, -1.0]                             # long@0.7 up-tercile +1; long@0.3 bottom -1; short@0.8 top -1


def test_fit_and_size_r2_invariants_and_flat_until_enough_trades():
    rng = np.random.default_rng(2)
    n = 900
    h = np.sort(rng.integers(0, 6000, n)).astype(np.int64)
    hold = rng.integers(5, 40, n).astype(np.int64)
    side = rng.choice([-1, 1], n)
    agree = rng.choice([-1.0, 0.0, 1.0], n)
    R = rng.normal(0.05, 1.0, n) + 0.2 * agree
    paths = [np.cumsum(rng.normal(0, 0.1, k)) for k in hold]
    folds = [(0, 2000), (2000, 4000), (4000, 6100)]
    T = dict(h=h, hold=hold, side=side, fold=np.searchsorted([0, 2000, 4000], h, side='right') - 1)
    w, info = RM.fit_and_size_r2(T, R, paths, folds, agree)
    assert len(w) == n and w.min() >= 0 and w.max() <= S1.W_HI + 1e-9
    assert not info['chosen'][0]['fitted']                              # nothing earlier than fold 0
    f0 = w[T['fold'] == 0]
    assert np.all(f0 <= 1.0 + 1e-9) and (np.abs(f0 - 1.0) < 1e-9).mean() > 0.8      # flat there (only the 1.75 % open-risk room may cut a trade)
    fitted = [c for c in info['chosen'].values() if c['fitted']]
    assert fitted and all(c['a'] in RM.GRID_A for c in fitted)


def test_the_monthly_stage_is_opt_in_and_runs_end_to_end(world, tmp_path, monkeypatch):
    assert M.make_cfg({})['rmodel'] is False and M.make_cfg({'MONTHLY_RMODEL': 'true'})['rmodel'] is True
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    monkeypatch.setattr(RM, 'MIN_COINS', 2)
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(RM, 'MIN_TRAIN_HOURS', 50)
    monkeypatch.setattr(RM, 'BOOT_N', 40)
    monkeypatch.setattr(RM, 'CTRL_BOOT_N', 20)
    real = RM.stage_f

    def forced(*a, **k):
        g = real(*a, **k)
        g['passed'] = True                                              # the pass path (the real gate would stop on synthetic noise)
        return g
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, rmodel=True, rmodel_test_unpinned=True, pseries_fut_source=src, batch2=False, stability_windows=2,
                  stop_slip_r=0.03)
    r0 = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    d0 = r0['digest']
    assert 'R-MODEL ON PIT' in d0, '\n'.join(x[:1500] for x in d0.splitlines() if 'R-model' in x or 'R-MODEL' in x)
    assert 'INTEGRITY R-0a: SKIPPED' in d0 and 'INTEGRITY R-0c' in d0 and 'INTEGRITY R-0d' in d0 and 'STAGE F-R' in d0 and 'MULTI-SEED CHECK' in d0 and 'RMODEL VERDICTS' in d0 and 'rmodel' in r0['batch2'], d0[d0.index('R-MODEL ON PIT'):][:6000]
    monkeypatch.setattr(RM, 'stage_f', forced)
    (tmp_path / 'b').mkdir()
    cfg2 = cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, rmodel=True, rmodel_test_unpinned=True, pseries_fut_source=src, batch2=False, stability_windows=2,
                   stop_slip_r=0.03)
    r = M.run_monthly(cfg2, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'R1 removes' in d and 'VERDICT R1 IMPROVEMENT' in d and 'VERDICT R2 RISK REDUCTION' in d and 'seed 11' in d and 'seed 13' in d and 'RMODEL VERDICTS: Stage F-R PASSED' in d
    stages = [g['stage'] for g in r['g5']]
    assert 'rmodel' in stages and 'stability' not in stages
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'c').mkdir()
    r1 = M.run_monthly(cfg_for(tmp_path / 'c', champion_dir=str(world['cdir']), report_only=True, rmodel=True, stability_windows=0, batch2=False), loader=loader_for(raw), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'R-model: NOT RUN - the pre-registered inputs' in r1['digest'] and 'rmodel' not in [g['stage'] for g in r1['g5']]
