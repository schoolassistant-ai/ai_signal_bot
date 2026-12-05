"""S0L (s0l_research: the CURRENT-plan label kernel, the arms, the paired bootstrap, the criteria) and batch 1 on the run's walk-forward (batch1_pit: contiguous bars, the signal filter,
the base / STRESS arms, day-block rows), plus the opt-in report-only stages of the monthly job. Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as XR
import features as F
import futures_data as FD
import monthly_job as M
import s0l_research as S0
import batch1_pit as B1P
import train_futures as T
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

HOUR_MS = 3_600_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def _walk(n=3000, seed=1, gap_every=0):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.002, n))          # gaps between close and next open: the "fill at the open" branch is exercised
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.004, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.004, n)))
    return o, h, l, c, F.rma(F.tr(h, l, c), 14)


def test_the_kernel_equals_the_simulator_bit_for_bit():
    o, h, l, c, atr = _walk()
    lab = S0.plan_labels(o, h, l, c, atr, S0.CURRENT_FR, S0.CURRENT_TP, S0.SL_ATR, S0.MAXB, S0.COST)
    RL, RS, HL, HS, EL, ES, YL, YS = lab
    checked = 0
    for i in range(20, len(c) - S0.MAXB - 1):
        for side, R, Hh in ((1, RL, HL), (-1, RS, HS)):
            r = XR.simulate(o, h, l, c, i, atr[i], side, XR.PLANS['CURRENT'], stop_slip=0.0)
            assert R[i] == r['R'] and Hh[i] == r['hold']
            checked += 1
    assert checked > 5000
    ok = np.isfinite(RL)
    assert set(np.unique(EL[ok])) <= {0.0, 1.0, 2.0, 3.0} and set(np.unique(YL[ok])) <= {0.0, 1.0}
    assert np.all(YL[ok][EL[ok] == 0] == 0) and np.all(YL[ok][EL[ok] == 1] == 1) and np.all(YL[ok][EL[ok] == 3] == 1)


def test_the_kernel_with_the_label_plan_is_todays_label():
    o, h, l, c, atr = _walk(seed=5)
    RL, RS, GL, GS, HL, HS = F.labels(o, h, l, c, atr, 2.0, 4.0, 48, 0.0008)
    k = S0.plan_labels(o, h, l, c, atr, S0.LABEL_FR, S0.LABEL_TP, S0.SL_ATR, S0.MAXB, S0.COST)
    for a, b in ((RL, k[0]), (RS, k[1]), (HL, k[2]), (HS, k[3])):
        assert np.array_equal(np.isnan(a), np.isnan(b)) and np.array_equal(a[~np.isnan(a)], b[~np.isnan(b)])


def test_training_clip_is_plan_max_plus_0_2(monkeypatch):
    assert S0.A0_CLIP == (-2.0, 2.2) and S0.A1_CLIP == (-2.0, 2.7) and S0.ARM_CLIP['A2'] == S0.A0_CLIP
    import inspect
    assert inspect.signature(T.run_walk_forward).parameters['y_clip'].default == (-2, 2.2)   # today's recipe unchanged at defaults
    seen = []
    import lightgbm as lgb
    real = lgb.Dataset
    monkeypatch.setattr(lgb, 'Dataset', lambda X, y, *a, **k: (seen.append(float(np.max(y))), real(X, y, *a, **k))[1])
    rng = np.random.default_rng(3)
    n = 4000
    D = dict(X=rng.normal(size=(n, 3)).astype(np.float32), RL=rng.uniform(-3, 3, n).astype(np.float32), RS=rng.uniform(-3, 3, n).astype(np.float32),
             HL=np.ones(n, np.float32), HS=np.ones(n, np.float32), hidx=np.arange(n), cid=np.zeros(n, np.int32), vol=np.ones(n, np.float32))
    for clip, top in ((None, 2.2), (S0.A1_CLIP, 2.7)):
        seen.clear()
        try:
            T.run_walk_forward(D, [(3000, 4000)], 0, dict(T.PARAMS, num_threads=1, verbose=-1), 2, stride=1, log=lambda *a: None, **({} if clip is None else dict(y_clip=clip)))
        except Exception:  # noqa: BLE001 - only the training targets are checked here
            pass
        assert seen and max(seen) == pytest.approx(top, abs=1e-6)


def test_no_label_where_the_bars_end_before_the_trade():
    o, h, l, c, atr = _walk(n=400, seed=2)
    k = S0.plan_labels(o, h, l, c, atr, S0.CURRENT_FR, S0.CURRENT_TP, S0.SL_ATR, S0.MAXB, S0.COST)
    assert np.isnan(k[0][-1]) and np.isnan(k[1][-1])
    tail = k[0][len(c) - S0.MAXB:]                                   # an open trade at the data end has no label; one that already exited has
    assert np.isnan(tail).any()
    full = np.isfinite(k[0][: len(c) - S0.MAXB - 1]) | ~np.isfinite(atr[: len(c) - S0.MAXB - 1])
    assert full.all()


def test_densify_fills_holes_flat_and_flags_them():
    o, h, l, c, _ = _walk(n=50, seed=3)
    t = 1_700_000_000_000 - 1_700_000_000_000 % HOUR_MS + np.arange(50) * HOUR_MS
    a = np.column_stack([t, o, h, l, c, np.ones(50), np.ones(50) * 7])
    a = np.delete(a, [10, 11, 30], axis=0)
    d, nf = B1P.densify(a)
    assert nf == 3 and len(d) == 50 and d.shape[1] == 8
    assert np.all(np.diff(d[:, 0]) == HOUR_MS)
    for i in (10, 11, 30):
        assert d[i, 7] == 1 and d[i, 1] == d[i, 2] == d[i, 3] == d[i, 4] == d[i - 1, 4] and d[i, 5] == d[i, 6] == 0
    keep = d[:, 7] == 0
    assert np.array_equal(d[keep][:, :7], a)


def _book(h, R, side=None):
    n = len(R)
    return dict(sig=dict(h=np.asarray(h), side=np.ones(n, int) if side is None else np.asarray(side), cid=np.arange(n)), sim=dict(R=np.asarray(R, float)), tk=np.arange(n))


def test_the_paired_bootstrap():
    rng = np.random.default_rng(0)
    h = np.sort(rng.integers(0, 24 * 400, 800))
    R = rng.normal(0.1, 1.0, 800)
    b0 = _book(h, R)
    same = S0.paired_block_boot(b0, b0, 24 * 400)
    assert same['diff'] == 0 and same['se'] == 0
    up = S0.paired_block_boot(_book(h, R + 0.5), b0, 24 * 400)
    assert up['diff'] == pytest.approx(0.5) and up['se'] < 1e-9 + 1e-6
    noisy = S0.paired_block_boot(_book(h, rng.normal(0.1, 1.0, 800)), b0, 24 * 400)
    assert noisy['se'] > 0 and noisy['lo95'] < noisy['diff'] < noisy['hi95'] and noisy['p'] is not None
    again = S0.paired_block_boot(_book(h, rng.normal(0.1, 1.0, 800)), b0, 24 * 400)
    assert again['se'] > 0                                            # fixed seed: the resampled blocks are the same in every call


def _stats(mean, n=1000, mdd=-15.0, ret=50.0, long_m=0.1, short_m=0.1, halves=None):
    halves = halves or {'2024H1': mean, '2024H2': mean, '2025H1': mean, '2025H2': mean, '2026H1': mean}
    return dict(n=n, mean_R=mean, trades_per_month=n / 30.0, by_half=halves, long=dict(n=n // 2, mean_R=long_m), short=dict(n=n // 2, mean_R=short_m),
                cells={'c2_off|0.35%': dict(maxdd_mtm_pct=mdd, return_pct=ret)})


def test_criteria_and_outcome():
    H = ['2024H1', '2024H2', '2025H1', '2025H2', '2026H1']
    s0 = _stats(0.10)
    good = _stats(0.15, long_m=0.15, short_m=0.15)
    boot = dict(diff=0.05, t=3.0, p=0.003)
    ok, det = S0.criteria(good, s0, boot, H, [0.04, 0.05, 0.03, 0.06, 0.02, 0.01, 0.05, 0.04])
    assert all(ok.values()) and det['windows_pos'] == 8
    assert S0.outcome(ok, ok, boot).startswith('PASS')
    ok5, _ = S0.criteria(good, s0, boot, H, [0.04, -0.01, 0.03, -0.02, 0.02, 0.01, None, 0.04])      # 5 of 8 positive (a None window is not positive)
    assert not ok5['8 A1_k > A0_k in >= 6 of 8 windows']
    assert S0.outcome(ok, ok5, boot).startswith('FRAGILE')
    worse_dd, _ = S0.criteria(_stats(0.15, mdd=-16.5, long_m=0.2, short_m=0.2), s0, boot, H, [0.1] * 8)
    assert not worse_dd['3 MTM maxDD at 0.35 % not worse by > 1 point']
    fewer, _ = S0.criteria(_stats(0.15, n=600, long_m=0.2, short_m=0.2), s0, boot, H, [0.1] * 8)
    assert not fewer['7 trades/month not reduced by > 30 %']
    bad = dict(diff=-0.03, t=-2.5, p=0.01)
    okb, _ = S0.criteria(_stats(0.07), s0, bad, H, [-0.03] * 8)
    assert S0.outcome(okb, okb, bad) == 'WORSE' and S0.outcome(okb, okb, dict(diff=-0.03, t=-1.0, p=0.3)) == 'NO EVIDENCE'


def test_gain_does_not_change_the_walk_forward(world):
    D = dict(world['D'])
    cfg = cfg_for(world['root'])
    lo_h = cfg['warmup_days'] * 24
    folds = M.W.make_folds(lo_h, int(D['hidx'].max()) + 1, cfg['wf_min_train_days'] * 24, cfg['wf_test_days'] * 24)
    p = dict(T.PARAMS, num_threads=2)
    a, _ = T.run_walk_forward(D, folds, lo_h, p, T.ROUNDS, log=lambda *x: None)
    g = {}
    b, _ = T.run_walk_forward(D, folds, lo_h, p, T.ROUNDS, log=lambda *x: None, gain=g)
    assert all(np.array_equal(a[k], b[k]) for k in a) and set(g) == {'L', 'S'} and len(g['L']) == len(world['feats'])


def test_the_label_alignment_and_the_a1_dataset(world):
    D = dict(world['D'])
    ok, n, bad = S0.label_alignment(D, world['raw'])
    assert ok and n == len(D['hidx']) and bad == 0
    lab = S0.row_labels(D, world['raw'])
    D1, n_drop = S0.arm_dataset(D, lab, 'A1')
    assert D1['X'] is D['X'] and np.all(np.isfinite(D1['RL'])) and n_drop == int((~(np.isfinite(lab['RL']) & np.isfinite(lab['RS']))).sum())
    assert np.all(D1['hidx'][~np.isfinite(lab['RL'])] < -10 ** 8) and np.array_equal(D1['hidx'][np.isfinite(lab['RL']) & np.isfinite(lab['RS'])], D['hidx'][np.isfinite(lab['RL']) & np.isfinite(lab['RS'])])
    D2, _ = S0.arm_dataset(D, lab, 'A2')
    assert set(np.unique(D2['RL'])) <= {0.0, 1.0}
    bad_h = D['hidx'][~(np.isfinite(lab['RL']) & np.isfinite(lab['RS']))]
    S0.arm_dataset(D, lab, 'A1', min_h=int(bad_h.min()))                       # every row without a target at or after the last test fold: allowed
    with pytest.raises(S0.S0LStop):
        S0.arm_dataset(D, lab, 'A1', min_h=int(bad_h.min()) + 1)                # one inside a training range: stop (A1 would not train on A0's rows)


def test_the_pinned_run_needs_8_windows(world, tmp_path):
    cfg = cfg_for(tmp_path, report_only=True, s0l=True, pit_universe=True, end_ms=S0.PINNED_END_MS, stability_windows=3)
    text, r = M._s0l(None, None, None, None, cfg, 0.03, None, None, lambda *a: None)
    assert r is None and 'MONTHLY_STABILITY_WINDOWS=8 (got 3)' in text


def test_the_monthly_stages_are_opt_in_and_restore_the_global(world, tmp_path):
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, s0l=True, s0l_test_unpinned=True, batch1_pit=True, batch2=False, stability_windows=2, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    stages = [g['stage'] for g in r['g5']]
    assert r['status'] == 'report_only' and 's0l' in stages and 'batch1' in stages and 'stability' not in stages
    d = r['digest']
    assert 'S0L VERDICT:' in d and 'INTEGRITY S0L-1' in d and 'OK' in d.split('INTEGRITY S0L-1')[1].split('\n')[0] and 'S0L-2: SKIPPED' in d
    assert 'BATCH 1 ON THE RUN' in d and 'DAY-BLOCK SE AND LOWER BOUNDS' in d and '==== arm STRESS 0.03 R ====' in d and 'G-PIT-1: SKIPPED' in d
    assert 'not run separately (MONTHLY_S0L=true' in d
    s = r['batch2']['s0l']
    assert len(s['windows']) == 2 and set(s['stats']) == {'A0', 'A1', 'A2'} and s['verdict']
    assert s['stats']['A0']['base']['n'] == r['decision_table']['plans']['CURRENT']['n']          # A0's book is the decision table's CURRENT book (the taken set does not depend on the stress)
    b1 = r['batch2']['batch1_pit']
    assert set(b1['arms']) == {'base', 'stress'} and b1['arms']['stress']['results'].get('B1') is not None
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'b').mkdir()
    r0 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, s0l=True, stability_windows=0, batch2=False), loader=loader_for(world['raw']), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'S0L: NOT RUN - the pre-registered inputs' in r0['digest'] and 's0l' not in [g['stage'] for g in r0['g5']] and 'BATCH 1' not in r0['digest']


def test_the_035_rows_leave_every_verdict_identical(world, tmp_path, monkeypatch):
    """PREREG_BATCH1_PIT 7c: the 0.35 % rows are descriptive. The same run with and without them gives identical verdicts, study results and day-block rows."""
    import conc_research as CR
    import macro_research as MR
    import sl_research as SR
    orig = {(m, n): getattr(m, n) for m in (SR, MR, CR) for n in ('equity', 'mtm_maxdd')}
    runs = {}
    for tag, desc in (('off', None), ('on', 0.0035)):
        monkeypatch.setattr(B1P, 'DESC_RISK', desc)
        (tmp_path / tag).mkdir()
        cfg = cfg_for(tmp_path / tag, champion_dir=str(world['cdir']), report_only=True, batch1_pit=True, batch2=False, stability_windows=0, stop_slip_r=0.03)
        r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
        runs[tag] = r['batch2']['batch1_pit']
        assert all(getattr(m, n) is f for (m, n), f in orig.items())          # the tap is always removed
    off, on = runs['off'], runs['on']
    assert on['verdicts'] == off['verdicts'] and on['verdicts']
    for arm in ('base', 'stress'):
        assert on['arms'][arm]['results'] == off['arms'][arm]['results']
        assert on['arms'][arm]['export'] == off['arms'][arm]['export']
        assert not any(off['arms'][arm]['risk'].values())
    rows = [v for e in on['arms']['base']['risk'].values() for v in e.values()]
    assert rows and all(v is not None for v in rows)
    for v in rows:
        a, b = v['0.25%'], v['0.35%']
        assert b['maxdd_pct'] <= a['maxdd_pct'] + 1e-9                          # more risk per trade: a deeper (more negative) drawdown
        assert (b['ret_pct'] > a['ret_pct']) == (a['ret_pct'] > 0) or a['ret_pct'] == 0
    bl = on['arms']['base']['results']['B1']['baselines']['CURRENT']
    assert on['arms']['base']['risk']['B1']['CURRENT/baseline']['0.25%']['mtm_maxdd_pct'] == pytest.approx(bl['mtm'] * 100, abs=0.01)   # the 0.25 % column IS the verdict's number


def test_make_cfg_flags():
    c = M.make_cfg({})
    assert c['s0l'] is False and c['batch1_pit'] is False
    c = M.make_cfg({'MONTHLY_S0L': 'true', 'MONTHLY_BATCH1_PIT': 'TRUE'})
    assert c['s0l'] is True and c['batch1_pit'] is True
