"""The P-series (pseries_research + the research options of train_futures.run_walk_forward + the opt-in monthly stage). Synthetic data, no network."""
import inspect

import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
import pseries_research as PS
import train_futures as T
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

HOUR_MS = 3_600_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def _D(n=6000, coins=3, seed=4):
    rng = np.random.default_rng(seed)
    per = n // coins
    hidx = np.tile(np.arange(per), coins)
    cid = np.repeat(np.arange(coins), per).astype(np.int32)
    X = rng.normal(size=(per * coins, 5)).astype(np.float32)
    RL = (X[:, 0] * 0.5 + rng.normal(0, 1, per * coins)).astype(np.float32)
    RS = (-X[:, 0] * 0.5 + rng.normal(0, 1, per * coins)).astype(np.float32)
    return dict(X=X, RL=RL, RS=RS, HL=np.full(per * coins, 5, np.float32), HS=np.full(per * coins, 5, np.float32), hidx=hidx, cid=cid,
                V=np.full(per * coins, 1e7, np.float32))


def _wf(D, **kw):
    return T.run_walk_forward(D, [(1200, 1600), (1600, 2000)], 0, dict(T.PARAMS, num_threads=1, min_data_in_leaf=50), 20, stride=1, log=lambda *a: None, **kw)


def test_research_options_leave_the_default_path_unchanged():
    D = _D()
    sig = inspect.signature(T.run_walk_forward).parameters
    assert sig['seeds'].default is None and sig['feat_idx'].default is None and sig['abs_score'].default is False
    a, ia = _wf(D)
    b, ib = _wf(D, seeds=[T.PARAMS['seed']], feat_idx=list(range(D['X'].shape[1])), abs_score=True)    # the research path with the recipe's seed and all columns = the default
    assert 'score_abs' not in a and 'score_abs' in b and len(a['h']) > 50
    for k in a:
        assert np.array_equal(a[k], b[k])
    assert [i['thr_L'] for i in ia] == [i['thr_L'] for i in ib]
    # score_abs is the absolute margin of the chosen side, and orders like the live bot (p - thr)
    keep = {c: np.full(len(D['hidx']), np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
    c, _ = _wf(D, abs_score=True, keep=keep, seeds=[T.PARAMS['seed']])
    rows = np.array([np.nonzero((D['hidx'] == h) & (D['cid'] == j))[0][0] for h, j in zip(c['h'], c['cid'])])
    want = np.where(c['side'] == 1, keep['pL'][rows] - keep['thrL'][rows], keep['pS'][rows] - keep['thrS'][rows])
    assert np.allclose(c['score_abs'], want)


def test_seed_bag_and_column_subset_change_the_models():
    D = _D()
    a, _ = _wf(D)
    b, _ = _wf(D, seeds=[7, 11, 13])
    g = {}
    c, _ = _wf(D, feat_idx=[0, 1, 2], gain=g)
    assert not (len(a['h']) == len(b['h']) and np.array_equal(a['score'], b['score']))
    assert len(g['L']) == 3 and len(g['S']) == 3


def test_futures_vol24_and_mapping():
    grid0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
    m = PS.futures_mapping(['PEPEUSDT', 'BTCUSDT', 'XYZUSDT'], ['1000PEPEUSDT', 'BTCUSDT', '1000BTCUSDT'])
    assert m == {'PEPEUSDT': ['1000PEPEUSDT'], 'BTCUSDT': ['BTCUSDT', '1000BTCUSDT'], 'XYZUSDT': []}
    n = 60

    def bars(hours, v):
        a = np.zeros((len(hours), 7))
        a[:, 0] = grid0 + np.asarray(hours) * HOUR_MS
        a[:, 6] = v
        return a
    data = {'BTCUSDT': bars(range(10, 60), 1.0), '1000BTCUSDT': bars(range(0, 30), 100.0), '1000PEPEUSDT': bars([5, 6, 7], 2.0)}
    out = PS.futures_vol24(['BTCUSDT', 'PEPEUSDT', 'XYZUSDT'], grid0, n, lambda s: data.get(s), m)
    v, p = out['BTCUSDT']
    assert p[0] and p[59] and v[5] == 600.0                     # before the plain contract exists: the 1000x one (6 bars x 100)
    assert v[40] == 24.0 and v[12] == 3.0                       # the plain contract wins where it exists: its own 24 closed bars (3 bars by hour 12)
    vp, pp = out['PEPEUSDT']
    assert pp.sum() == 3 and vp[7] == 6.0 and not pp[8]
    assert not out['XYZUSDT'][1].any()


def test_stability_jaccard_and_stats():
    rng = np.random.default_rng(1)
    base = rng.normal(size=500)
    probes = [dict(pL=base + rng.normal(0, 0.1, 500), pS=-base + rng.normal(0, 0.1, 500), thrL=np.full(500, 1.0), thrS=np.full(500, 1.0)) for _ in range(4)]
    s = PS.stability(probes)
    assert s['rho_median'] > 0.9 and len(s['rhos']) == 3 and s['ratios_in_band'] and s['rate_spread'] >= 1.0
    k1 = np.array([[1, 1, 10], [2, -1, 11], [3, 1, 50]])
    k2 = np.array([[1, 1, 10], [4, 1, 12]])
    assert PS.jaccard_mean([k1, k2], 0, 20) == pytest.approx(1 / 3, abs=1e-4)
    assert PS.spearman(np.arange(10.0), np.arange(10.0) ** 3) == 1.0
    assert PS.p_one_sided_above(0.0, 0.005, -0.01) == pytest.approx(0.0228, abs=1e-3)
    assert PS.p_one_sided_above(-0.02, 0.005, -0.01) > 0.9


def test_variant_books_reselect_under_the_cap():
    """8 signals in one hour on 8 coins, cap 5: the ranking score decides who is taken; a mask removes signals before the cap."""
    n = 8
    sig = dict(h=np.zeros(n, np.int64), cid=np.arange(n), side=np.ones(n, np.int64), score=np.arange(n, dtype=float), score_abs=-np.arange(n, dtype=float),
               vol=np.arange(n, dtype=float) * 1e6)
    sim = dict(R=np.arange(n, dtype=float) / 10, hold=np.full(n, 10, np.int64), path=[None] * n)
    rel = PS.variant(sig, sim)
    ab = PS.variant(sig, sim, score=sig['score_abs'])
    hv = PS.variant(sig, sim, score=sig['vol'])
    fl = PS.variant(sig, sim, mask=sig['vol'] >= 6e6, score=sig['score_abs'])
    assert sorted(rel['sig']['cid'][rel['tk']]) == [3, 4, 5, 6, 7] and sorted(ab['sig']['cid'][ab['tk']]) == [0, 1, 2, 3, 4]
    assert sorted(hv['sig']['cid'][hv['tk']]) == [3, 4, 5, 6, 7] and sorted(fl['sig']['cid'][fl['tk']]) == [6, 7]
    assert PS.taken_mean(rel) == 0.5 and PS.taken_mean(ab) == 0.2


def test_verdict_rules():
    ok = {'a': True, 'b': True}
    bad = {'a': True, 'b': False}
    assert PS.verdict('ni', ok, ok, dict(diff=0.0, t=0.0)).startswith('PASS: NON-INFERIOR')
    assert PS.verdict('imp', ok, bad, dict(diff=0.05, t=3)).startswith('FRAGILE')
    assert PS.verdict('imp', bad, bad, dict(diff=-0.05, t=-3)) == 'WORSE'
    assert PS.verdict('ni', bad, bad, dict(diff=-0.05, t=-3)) == 'NO EVIDENCE'
    assert [f[:2] for f in PS.FAMILY] == [('P7', 'S5'), ('P4', 'A1'), ('P3', 'F10'), ('P3', 'F20'), ('P5', 'A1'), ('P5', 'A2'), ('P5', 'A3')]


def test_the_monthly_stage_is_opt_in_and_runs_end_to_end(world, tmp_path):
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))                      # the futures volume of a coin = its spot quote volume (column 6), tests only
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, pseries=True, pseries_test_unpinned=True, pseries_fut_source=src, batch2=False,
                  stability_windows=2, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    stages = [g['stage'] for g in r['g5']]
    assert r['status'] == 'report_only' and 'pseries' in stages and 'stability' not in stages
    d = r['digest']
    import os
    if os.getenv('PSERIES_DUMP'):                                  # local reading aid only
        open(os.getenv('PSERIES_DUMP'), 'w', encoding='utf-8').write(d)
    assert 'P-SERIES PRIMARY (P7 seed-bagging):' in d and 'INTEGRITY P-0: SKIPPED' in d, '\n'.join(x[:2000] for x in d.splitlines() if 'P-SERIES' in x)       # on a failure: the stage's own error line
    assert 'INTEGRITY P-0b' in d and 'OK' in d.split('INTEGRITY P-0b')[1].split('\n')[0]
    assert 'MONTHLY_PSERIES=true: the P-series block refits' in d and 'PSERIES_JSON' in d and 'P7 (e) taken-trade stability' in d
    probe = d.split('probe hours: the newest ')[1].split(' hours')[0]
    assert 0 < int(probe) <= PS.PROBE_DAYS * 24                   # only hours that every window of every arm predicts out of sample
    ps = r['batch2']['pseries']
    assert set(ps['comparisons']) == {'P7 S5', 'P4 A1', 'P3 F10', 'P3 F20', 'P5 A1', 'P5 A2', 'P5 A3'}
    assert all(len(v['detail']['base']['windows']) == 2 for v in ps['comparisons'].values() if 'detail' in v)
    assert all('NO EVIDENCE' in v['verdict'] or 'WORSE' in v['verdict'] or 'NOT AVAILABLE' in v['verdict'] for v in ps['comparisons'].values())   # 2 windows: criterion 8 cannot pass
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'b').mkdir()
    r0 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, pseries=True, stability_windows=0, batch2=False), loader=loader_for(raw), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'P-SERIES: NOT RUN - the pre-registered inputs' in r0['digest'] and 'pseries' not in [g['stage'] for g in r0['g5']]


def test_the_pinned_run_needs_8_windows_and_the_flag_defaults_off(tmp_path):
    cfg = cfg_for(tmp_path, report_only=True, pseries=True, pit_universe=True, end_ms=PS.PINNED_END_MS, stability_windows=3)
    text, r = M._pseries(None, None, None, None, cfg, 0.03, None, None, lambda *a: None)
    assert r is None and 'MONTHLY_STABILITY_WINDOWS=8 (got 3)' in text
    assert M.make_cfg({})['pseries'] is False and M.make_cfg({'MONTHLY_PSERIES': 'true'})['pseries'] is True
