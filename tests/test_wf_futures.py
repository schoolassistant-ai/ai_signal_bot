"""T1.1d: walk-forward evaluation (wf_futures.py + train_futures stage F). No network, no real training data."""
import json
import os

import numpy as np
import pytest

import train_futures as T
import wf_futures as W
from tests.test_train_futures import HOUR, T0, _run, job  # noqa: F401  (job = pytest fixture)

H = 24


def test_folds_are_quarterly_start_after_min_train_and_keep_a_long_enough_last_fold():
    f = W.make_folds(2160, 2160 + 365 * H + 91 * H * 4 + 40 * H, 365 * H, 91 * H)
    assert f[0][0] == 2160 + 365 * H and len(f) == 5
    assert all(b - a == 91 * H for a, b in f[:-1]) and f[-1][1] - f[-1][0] == 40 * H
    assert all(f[i][1] == f[i + 1][0] for i in range(len(f) - 1))              # no gap, no overlap between test folds
    g = W.make_folds(0, 365 * H + 91 * H * 2 + 10 * H, 365 * H, 91 * H)
    assert len(g) == 2                                                          # a 10-day tail is dropped
    assert W.make_folds(0, 100 * H, 365 * H, 91 * H) == []


def test_per_coin_stride_equals_select_rows_applied_coin_by_coin():
    cid = np.array([0] * 7 + [1] * 4 + [2] * 5)
    pos = W.per_coin_stride(cid, 3)
    assert list(cid[pos]) == [0, 0, 0, 1, 1, 2, 2] and list(pos) == [0, 3, 6, 7, 10, 11, 14]
    assert len(W.per_coin_stride(np.zeros(0, np.int64), 3)) == 0


def test_pick_signals_threshold_and_larger_margin_wins_when_both():
    pL, pS = np.array([1.0, 0.1, 1.0, 0.1]), np.array([0.1, 1.0, 2.0, 0.1])
    side, score = W.pick_signals(pL, pS, 0.5, 0.5)
    assert list(side) == [1, -1, -1, 0] and score[3] == 0 and score[2] == pytest.approx((2.0 - 0.5) / 0.5)
    side2, _ = W.pick_signals(np.array([0.5]), np.array([0.5]), 0.5, 0.5)
    assert list(side2) == [1]                                                   # exact tie: long (>=, stable rule)


def test_portfolio_cap_one_position_per_coin_release_and_priority():
    # 7 signals at the same hour on distinct coins: only the 5 best scores are taken
    h = np.zeros(7, np.int64)
    cid = np.arange(7)
    hold = np.full(7, 10)
    score = np.array([1, 7, 3, 6, 2, 5, 4], float)
    t = W.simulate_portfolio(h, cid, hold, score)
    assert t.sum() == 5 and set(np.nonzero(~t)[0]) == {0, 4}
    # same coin again while its position is still open -> skipped; after it ended (last bar < entry) -> taken
    h2 = np.array([0, 5, 10, 11])
    c2 = np.zeros(4, int)
    hold2 = np.array([10, 10, 10, 10])
    t2 = W.simulate_portfolio(h2, c2, hold2, np.ones(4))
    # trade 0 occupies bars 1..10; signal at h=10 enters at bar 11 -> free (last bar 10 < 11); h=5 and h=11? h=11 enters 12, trade@10 holds 11..20
    assert list(t2) == [True, False, True, False]


def test_equity_stats_compounding_and_drawdown():
    R = np.array([1.0, -1.0, -1.0, 2.0])
    ret, dd = W.equity_stats(np.arange(4), np.ones(4, int), R, risk=0.1)
    eq = np.cumprod(1 + 0.1 * R)
    assert ret == pytest.approx(eq[-1] - 1) and dd == pytest.approx(min(eq / np.maximum.accumulate(eq) - 1))
    assert W.equity_stats(np.zeros(0), np.zeros(0), np.zeros(0)) == (0.0, 0.0)


def test_stats_and_report_shape_and_verdict_rules():
    s = W.stats([1.0, -1.0, 2.0, -0.5], 730.5 * 2)
    assert s['n'] == 4 and s['mean'] == pytest.approx(0.375) and s['win'] == 0.5 and s['pf'] == pytest.approx(3 / 1.5)
    assert s['per_month'] == pytest.approx(2.0)
    rng = np.random.default_rng(1)
    n = 3000
    tr = dict(h=np.sort(rng.integers(0, 24 * 700, n)), cid=rng.integers(0, 30, n), side=rng.choice([1, -1], n),
              R=rng.normal(0.1, 1.0, n), hold=rng.integers(1, 48, n), vol=rng.choice([6e6, 20e6], n), score=rng.random(n))
    res = W.evaluate(tr, T0, 24 * 700)
    meta = dict(mode='small', n_folds=3, test_from='2025-01-01', test_to='2026-12-01', test_days=91, min_train_days=365)
    txt = W.format_report(res, meta)
    for must in ('T1.1d WALK-FORWARD REPORT', 'trade tier vol24 >= 10M$', 'trade tier vol24 >= 5M$', 'PORTFOLIO', 'by year', 'by half',
                 'long/short', 'REFERENCE +0.125R', 'VERDICT', 'SMALL MODE'):
        assert must in txt
    assert len(txt.splitlines()) < 30                                          # compact
    assert res[10e6]['taken']['n'] <= res[10e6]['signals']['n'] and res[5e6]['signals']['n'] >= res[10e6]['signals']['n']
    ok, _ = W.reproduction_verdict(res)
    good = {10e6: dict(taken=dict(mean=0.125), maxdd=-0.176, by_half={'a': dict(n=5, mean=0.1)})}
    bad = {10e6: dict(taken=dict(mean=0.036), maxdd=-0.176, by_half={'a': dict(n=5, mean=0.1)})}
    bad2 = {10e6: dict(taken=dict(mean=0.125), maxdd=-0.40, by_half={'a': dict(n=5, mean=0.1)})}
    assert W.reproduction_verdict(good)[0] and not W.reproduction_verdict(bad)[0] and not W.reproduction_verdict(bad2)[0]


# ------------------------------------------------------------- no-lookahead of the fold loop
class _FakeBooster:
    def __init__(self, X):
        self.X = X

    def predict(self, X):
        return np.asarray(X)[:, 0].astype(np.float64)


def _synth_D(n_coin=3, per=600):
    rng = np.random.default_rng(0)
    N = n_coin * per
    D = dict(X=rng.normal(size=(N, 4)).astype(np.float32), hidx=np.tile(np.arange(per), n_coin).astype(np.int64),
             cid=np.repeat(np.arange(n_coin), per).astype(np.int32))
    for k in ('RL', 'RS'):
        D[k] = rng.normal(size=N).astype(np.float32)
    D['V'] = np.full(N, 20e6, np.float32)
    D['HL'] = np.full(N, 5, np.float32)
    D['HS'] = np.full(N, 6, np.float32)
    return D


def test_fold_training_rows_are_purged_and_the_threshold_uses_train_predictions_only(monkeypatch):
    import lightgbm as lgb
    seen = []

    def fake_train(params, ds, rounds):
        seen.append(ds)
        return _FakeBooster(ds)
    monkeypatch.setattr(lgb, 'train', fake_train)
    monkeypatch.setattr(lgb, 'Dataset', lambda X, y: np.asarray(X))
    D = _synth_D()
    folds = [(300, 400), (400, 500)]
    sig, info = T.run_walk_forward(D, folds, 0, {}, 1, stride=1, log=lambda *a: None)
    # training matrices: for fold (300,400) they hold only rows with hidx + 48 < 300
    trained = seen[0]
    expected = D['X'][(D['hidx'] + 48 < 300)][:, 0]
    assert np.array_equal(np.sort(trained[:, 0]), np.sort(expected))
    # threshold = 95th pct of the TRAIN predictions (here column 0 of the train rows), unaffected by test rows
    assert info[0]['thr_L'] == pytest.approx(float(np.quantile(expected, 0.95)))
    D2 = {k: v.copy() for k, v in D.items()}
    D2['X'][(D2['hidx'] >= 300)] = 99.0                                          # poison every test-period feature
    _, info2 = T.run_walk_forward(D2, folds, 0, {}, 1, stride=1, log=lambda *a: None)
    assert info2[0]['thr_L'] == pytest.approx(info[0]['thr_L'])
    # signals only come from the fold's test hours
    assert sig['h'].min() >= 300 and sig['h'].max() < 500


def test_stage_F_end_to_end_on_the_synthetic_job_prints_a_compact_report(job, capsys):
    cfg, _ = job
    cfg = dict(cfg, wf_min_train_days=20, wf_test_days=10)
    out = _run(cfg, 'ABCD')
    assert set(out) == {'A', 'B', 'C', 'D'}
    r = T.stage_F(dict(cfg, max_rss_mb=0))
    txt = capsys.readouterr().out
    assert 'T1.1d WALK-FORWARD REPORT' in txt and 'VERDICT' in txt and 'SMALL MODE' in txt and 'CAVEATS:' in txt
    assert r['folds'] >= 2 and r['signals'] > 0
    assert os.path.exists(T.P(cfg, 'wf_report.txt')) and json.load(open(T.P(cfg, 'wf_folds.json')))


def test_stage_list_and_default_range_include_the_walk_forward():
    assert T.STAGES[-1] == 'F' and 'F' in T.STAGE_FUNCS and T.STAGE_NAMES['F'] == 'walkfwd'
    assert T.make_cfg('full', workdir='x')['wf_min_train_days'] == 365 and T.make_cfg('full', workdir='x')['wf_test_days'] == 91


# ------------------------------------------------------------- Railway environment
RAILWAY_ENV = {'RAILWAY_ENVIRONMENT': 'production', 'RAILWAY_ENVIRONMENT_NAME': 'production', 'RAILWAY_ENVIRONMENT_ID': 'x',
               'RAILWAY_PROJECT_ID': 'x', 'RAILWAY_PROJECT_NAME': 'p', 'RAILWAY_SERVICE_ID': 'x', 'RAILWAY_SERVICE_NAME': 'futures-trainer',
               'RAILWAY_PRIVATE_DOMAIN': 'x.railway.internal', 'RAILWAY_PUBLIC_DOMAIN': 'x.up.railway.app', 'RAILWAY_STATIC_URL': 'x',
               'RAILWAY_REPLICA_ID': 'x', 'RAILWAY_DEPLOYMENT_ID': 'x', 'RAILWAY_SNAPSHOT_ID': 'x', 'RAILWAY_GIT_COMMIT_SHA': 'x',
               'RAILWAY_GIT_BRANCH': 'master', 'RAILWAY_VOLUME_NAME': 'v', 'RAILWAY_VOLUME_MOUNT_PATH': '/data', 'RAILWAY_TCP_PROXY_DOMAIN': 'x',
               'RAILWAY_TOKEN': 'x', 'RAILWAY_API_TOKEN': 'x', 'RAILWAY_SECRET_THING': 'x', 'RAILWAY_API_KEY': 'x'}


def test_credential_guard_ignores_railway_injected_variables_but_still_trips_on_ours(monkeypatch):
    for k in T.FORBIDDEN_ENV:
        monkeypatch.delenv(k, raising=False)
    for k, v in RAILWAY_ENV.items():
        monkeypatch.setenv(k, v)
    T.check_env()                                                               # does not raise: exact names only
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')
    with pytest.raises(SystemExit):
        T.check_env()


def test_threshold_drift_folds_are_flagged_in_the_report():
    info = [dict(fold=0, test_rows=1000, signals=1000), dict(fold=1, test_rows=1000, signals=60), dict(fold=2, test_rows=0, signals=0)]
    assert W.drift_folds(info) == [1]
    rng = np.random.default_rng(2)
    n = 200
    tr = dict(h=np.sort(rng.integers(0, 24 * 300, n)), cid=rng.integers(0, 10, n), side=rng.choice([1, -1], n), R=rng.normal(0, 1, n),
              hold=rng.integers(1, 48, n), vol=np.full(n, 20e6), score=rng.random(n))
    meta = dict(mode='full', n_folds=1, test_from='a', test_to='b', test_days=91, min_train_days=365, drift_folds=[1])
    assert 'WARNING threshold drift in fold(s) [1]' in W.format_report(W.evaluate(tr, T0, 24 * 300), meta)


def test_signal_rate_per_fold_is_logged_and_future_dropped_rows_are_counted(job):
    cfg, _ = job
    cfg = dict(cfg, wf_min_train_days=20, wf_test_days=10, max_rss_mb=0)
    _run(cfg, 'ABCD')
    T.stage_F(cfg)
    folds = json.load(open(T.P(cfg, 'wf_folds.json')))
    assert all('signal_rate' in f and 0.0 <= f['signal_rate'] <= 1.0 for f in folds)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    marks = [json.load(open(T.P(cfg, 'shards', s + '.done'))) for s in uni['coins']]
    assert all('drop_future' in m for m in marks) and any(m['drop_future'] > 0 for m in marks)      # DDD ends early: its tail is counted


def test_report_has_secondary_line_and_se_in_breakdowns():
    rng = np.random.default_rng(5)
    n = 4000
    tr = dict(h=np.sort(rng.integers(0, 24 * 700, n)), cid=rng.integers(0, 10, n), side=rng.choice([1, -1], n), R=rng.normal(0.05, 1, n),
              hold=rng.integers(1, 48, n), vol=np.full(n, 20e6), score=rng.random(n))
    res = W.evaluate(tr, 1_600_000_000_000, 24 * 700)
    txt = W.format_report(res, dict(mode='full', n_folds=2, test_from='a', test_to='b', test_days=91, min_train_days=365))
    assert 'SECONDARY' in txt and 'SE=' in txt.split('by half')[1] and 'VERDICT' in txt


def test_portfolio_taken_flags_do_not_depend_on_later_signals():
    rng = np.random.default_rng(6)
    n = 300
    h = np.sort(rng.integers(0, 400, n)); cid = rng.integers(0, 8, n); hold = rng.integers(1, 48, n); sc = rng.random(n)
    full = W.simulate_portfolio(h, cid, hold, sc)
    k = 200
    part = W.simulate_portfolio(h[:k], cid[:k], hold[:k], sc[:k])
    assert (full[:k][h[:k] < h[k]] == part[h[:k] < h[k]]).all()


def test_report_shows_maxdd_and_final_equity_at_1pct_risk_on_the_same_trades():
    rng = np.random.default_rng(8)
    n = 3000
    tr = dict(h=np.sort(rng.integers(0, 24 * 700, n)), cid=rng.integers(0, 10, n), side=rng.choice([1, -1], n), R=rng.normal(0.05, 1, n),
              hold=rng.integers(1, 48, n), vol=np.full(n, 20e6), score=rng.random(n))
    res = W.evaluate(tr, 1_600_000_000_000, 24 * 700)
    r = res[W.TIERS[0]]
    assert r['risk1']['maxdd'] <= r['maxdd'] <= 0 and r['risk1']['ret'] != r['ret']
    txt = W.format_report(res, dict(mode='full', n_folds=2, test_from='a', test_to='b', test_days=91, min_train_days=365))
    assert 'RISK 1.0%' in txt and txt.index('RISK 1.0%') < txt.index('VERDICT')
