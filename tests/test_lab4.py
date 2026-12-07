"""Lab step 4 (lab4_research + the exclusion rules in pit_universe + the opt-in monthly stage MONTHLY_EXITMODEL / MONTHLY_I001). Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import lab4_research as LB
import monthly_job as M
import pit_universe as PU
import s1rm1_research as S1
import sl_research as SR
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

HOUR_MS = 3_600_000
DAY_MS = 86_400_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


# ------------------------------------------------------------------------------------------------ the exclusion addendum
def _bars(t0, n, price=100.0, vol=0.01, seed=0, flat_weekends=False):
    rng = np.random.default_rng(seed)
    a = np.zeros((n, 7))
    a[:, 0] = t0 + np.arange(n) * HOUR_MS
    c = price * np.exp(np.cumsum(rng.normal(0, vol, n)))
    if flat_weekends:
        wd = ((a[:, 0] // DAY_MS) + 4) % 7
        for k in range(1, n):
            if wd[k] >= 5:
                c[k] = c[k - 1]
    a[:, 1] = np.r_[c[0], c[:-1]]
    a[:, 2] = np.maximum(a[:, 1], c) * 1.001
    a[:, 3] = np.minimum(a[:, 1], c) * 0.999
    a[:, 4] = c
    a[:, 6] = 1e6
    return a


def test_the_fixed_lists_and_the_suffix_rule():
    ex = PU.e1e2_fixed(['BTC', 'XUSD', 'FOOUSD', 'BAREUR', 'MSTRB', 'SNDKB', 'ETH', 'USDC', 'USDT0'])
    assert set(ex) == {'XUSD', 'FOOUSD', 'BAREUR', 'MSTRB', 'SNDKB', 'USDC'}
    assert ex['XUSD'].startswith('E1') and ex['MSTRB'].startswith('E2')


def test_e2_data_rule_only_for_late_listings_and_only_its_first_30_days():
    late = PU.E2_RULE_FROM_MS + 5 * DAY_MS
    eq = _bars(late, 40 * 24, flat_weekends=True)
    assert PU.e2_data_rule(eq)
    assert not PU.e2_data_rule(_bars(late, 40 * 24, seed=1))
    assert not PU.e2_data_rule(_bars(PU.E2_RULE_FROM_MS - 400 * DAY_MS, 40 * 24, flat_weekends=True))      # listed before the fixed list: the list decides
    eq2 = eq.copy()
    eq2[30 * 24 + 5:, 4] *= np.linspace(1, 2, len(eq2) - 30 * 24 - 5)      # bars AFTER the first 30 days change: same answer
    assert PU.e2_data_rule(eq2)


def test_e3_peg_detector_reads_only_the_past_30_days():
    t0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
    a = _bars(t0, 90 * 24, vol=0.00005, seed=2)
    q = t0 + 60 * DAY_MS
    assert PU.e3_peg(a, q)
    b = a.copy()
    b[60 * 24:, 4] *= np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.02, len(b) - 60 * 24)))      # the future becomes volatile
    assert PU.e3_peg(b, q)
    assert not PU.e3_peg(_bars(t0, 90 * 24, seed=4), q)


def test_research_exclusion_and_the_reranked_population():
    t0 = 1_700_000_000_000 // DAY_MS * DAY_MS
    series = {'BTCUSDT': _bars(t0, 200 * 24, seed=5), 'AAAUSDT': _bars(t0, 200 * 24, seed=6), 'XUSDUSDT': _bars(t0, 200 * 24, seed=7), 'PEGUSDT': _bars(t0, 200 * 24, vol=0.00001, seed=8),
              'BBBUSDT': _bars(t0, 200 * 24, seed=9)}
    series['BBBUSDT'][:, 6] = 1e3                                       # the smallest: only enters when others are excluded
    q = t0 + 150 * DAY_MS
    fixed, per_q = PU.research_exclusion(series, [q])
    assert set(fixed) == {'XUSDUSDT'} and per_q[q] == {'PEGUSDT': 'E3 peg detector'}
    pop0 = PU.population_at({s: PU.rank_stats(a, q) for s, a in series.items()}, 3)
    pop1 = PU.population_at({s: (None if s in fixed or s in per_q[q] else PU.rank_stats(a, q)) for s, a in series.items()}, 3)
    assert 'BBBUSDT' not in pop0 and 'BBBUSDT' in pop1 and 'XUSDUSDT' not in pop1 and 'PEGUSDT' not in pop1


# ------------------------------------------------------------------------------------------------ the simulator
def _coin(n=400, seed=11):
    a = _bars(1_700_000_000_000 // HOUR_MS * HOUR_MS, n, vol=0.012, seed=seed)
    o, h, l, c = (a[:, k] for k in (1, 2, 3, 4))
    import features as F
    return o, h, l, c, F.rma(F.tr(h, l, c), 14)


def test_simulate_x_is_the_control_without_a_rule_and_an_early_exit_pays_the_stress():
    o, h, l, c, atr = _coin()
    for i in range(20, 300, 7):
        for side in (1, -1):
            x = LB.simulate_x(o, h, l, c, i, atr[i], side)
            y = SR.simulate_sl(o, h, l, c, i, atr[i], side, LB.LEGS)
            z = XR.simulate(o, h, l, c, i, atr[i], side, LB.LEGS)
            assert x['R'] == y['R'] == z['R'] and x['hold'] == y['hold'] and x['path'] == y['path']
            xs = LB.simulate_x(o, h, l, c, i, atr[i], side, slip=0.03)
            ys = SR.simulate_sl(o, h, l, c, i, atr[i], side, LB.LEGS, stop_slip=0.03)
            assert abs(xs['R'] - ys['R']) < 1e-12
            if len(x['exit_now']) >= 3:
                f = LB.simulate_x(o, h, l, c, i, atr[i], side, rule=lambda m: m == 3)
                fs = LB.simulate_x(o, h, l, c, i, atr[i], side, rule=lambda m: m == 3, slip=0.03)
                assert f['fired'] and f['hold'] == 3 and f['ehold'] == 4 and f['R'] == x['exit_now'][2]
                assert fs['R'] < f['R'] and f['path'][:3] == x['path'][:3]


# ------------------------------------------------------------------------------------------------ the review rows: no look-ahead
def _ctx_one(c, n_h, mk_cols=2):
    rng = np.random.default_rng(0)
    return dict(n_h=n_h, rowmat=np.arange(n_h)[None, :].astype(np.int64), btc_c=c.copy(), btc_atr=np.full(n_h, 1.0), cum_u=np.r_[0.0, np.cumsum(rng.normal(0, 0.001, n_h))],
                cum_b=np.r_[0.0, np.cumsum(rng.normal(0, 0.001, n_h))], mk=rng.normal(0, 1, (n_h, mk_cols)).astype(np.float32), coins=['C0USDT'])


def test_review_rows_use_only_bars_up_to_the_review_hour():
    o, h, l, c, atr = _coin(400, seed=12)
    n_h = len(c)
    keep = {k: np.random.default_rng(1).normal(0, 1, n_h) for k in ('pL', 'pS', 'thrL', 'thrS')}
    ctx = _ctx_one(c, n_h)
    found = False
    for i in range(30, 300):
        ctl = LB.simulate_x(o, h, l, c, i, atr[i], 1)
        if len(ctl['exit_now']) < 12:
            continue
        X, own, opp, ag = LB.review_rows(ctx, keep, i, 0, 1, ctl, (o, h, l, c, i, atr[i]))
        mrev = 6
        cut = i + mrev + 1                                              # every bar from i + 7 on changes
        o2, h2, l2, c2 = (x.copy() for x in (o, h, l, c))
        for x in (o2, h2, l2, c2):
            x[cut:] *= 1.07
        k2 = {k: v.copy() for k, v in keep.items()}
        for v in k2.values():
            v[i + mrev + 1:] += 5.0
        ctx2 = _ctx_one(c2, n_h)
        ctx2['mk'][:i + mrev + 1] = ctx['mk'][:i + mrev + 1]
        ctx2['mk'][i + mrev + 1:] += 3.0
        ctx2['cum_u'], ctx2['cum_b'] = ctx['cum_u'].copy(), ctx['cum_b'].copy()
        ctx2['cum_u'][i + mrev + 2:] += 1.0
        ctx2['cum_b'][i + mrev + 2:] += 1.0
        ctl2 = LB.simulate_x(o2, h2, l2, c2, i, atr[i], 1)
        X2 = LB.review_rows(ctx2, k2, i, 0, 1, ctl2, (o2, h2, l2, c2, i, atr[i]))[0]
        assert np.array_equal(X[:mrev], X2[:mrev]), (i, np.argwhere(X[:mrev] != X2[:mrev]))
        found = True
        break
    assert found


# ------------------------------------------------------------------------------------------------ X1 fit: purge and train-only cut
def _fake_W(n=900, seed=3):
    rng = np.random.default_rng(seed)
    W = dict(idx=np.arange(n), rows=[], ctl=[], ctl_s=[], bars=[None] * n, side=[1] * n)
    h = np.sort(rng.integers(0, 6000, n)).astype(np.int64)
    for p in range(n):
        k = int(rng.integers(3, 20))
        X = rng.normal(0, 1, (k, len(LB.FEATS) + 2)).astype(np.float32)
        path = list(np.cumsum(rng.normal(0, 0.1, k + 1)))
        R = float(path[-1] + 0.3 * X[:, 6].mean())
        W['rows'].append(X)
        W['ctl'].append(dict(R=R, hold=k + 1, path=path, exit_now=path[:k]))
    return W, h


def test_x1_trains_only_on_trades_closed_before_the_fold_and_cuts_on_train(monkeypatch):
    monkeypatch.setattr(LB, 'X_MIN_TRADES', 50)
    monkeypatch.setitem(LB.X_PARAMS, 'min_data_in_leaf', 20)
    W, h = _fake_W()
    folds = [(2000, 4000), (4000, 6100)]
    fos = np.searchsorted([2000, 4000], h, side='right') - 1
    tk = list(range(len(h)))
    pred, thr, info = LB.fit_x1(W, tk, h, fos, folds, 7)
    assert info[0]['fitted'] and info[1]['fitted']
    assert all(pred[p] is None for p in range(len(h)) if fos[p] < 0)
    assert all(pred[p] is not None for p in range(len(h)) if fos[p] >= 0)
    W2 = {k: (list(v) if isinstance(v, list) else v) for k, v in W.items()}
    W2['ctl'] = [dict(c) for c in W['ctl']]
    for p in range(len(h)):
        if h[p] + W['ctl'][p]['hold'] >= 2000:                       # every trade NOT closed before fold 0 changes its outcome
            W2['ctl'][p]['R'] = -50.0
    pred2, thr2, _ = LB.fit_x1(W2, tk, h, fos, folds, 7)
    assert thr2[0] == thr[0] and all(np.array_equal(pred[p], pred2[p]) for p in range(len(h)) if fos[p] == 0)
    assert thr2[1] != thr[1]
    pred11, _, _ = LB.fit_x1(W, tk, h, fos, folds, 11)                    # the seed must matter (feature_fraction < 1), else the >= 3 seeds rule is empty
    assert any(not np.array_equal(pred[p], pred11[p]) for p in range(len(h)) if fos[p] >= 0)


def test_block_ic_and_block_diff():
    rng = np.random.default_rng(4)
    x = rng.normal(0, 1, 5000)
    blk = np.arange(5000) // 50
    ic, se = LB.block_ic(x, x + rng.normal(0, 1, 5000), blk, n=200)
    assert 0.6 < ic < 0.75 and 0 < se < 0.05
    ic0, _ = LB.block_ic(x, rng.normal(0, 1, 5000), blk, n=200)
    assert abs(ic0) < 0.05
    fire = x < np.quantile(x, 0.1)
    mf, mr, d, sd = LB.block_diff(x, fire, blk, n=200)
    assert mf < mr and d < 0 and sd > 0


# ------------------------------------------------------------------------------------------------ the monthly stage end to end
def test_the_monthly_stage_is_opt_in_and_runs_end_to_end(world, tmp_path, monkeypatch):
    assert M.make_cfg({})['exitmodel'] is False and M.make_cfg({})['i001'] is False and M.make_cfg({})['pit_exclude'] is False
    assert M.make_cfg({'MONTHLY_EXITMODEL': 'true', 'MONTHLY_I001': 'true', 'MONTHLY_PIT_EXCLUDE': 'true'})['exitmodel'] is True
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    import rmodel_research as RM
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(LB, 'X_MIN_TRADES', 5)
    monkeypatch.setitem(LB.X_PARAMS, 'min_data_in_leaf', 5)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, exitmodel=True, i001=True, lab4_test_unpinned=True, pseries_fut_source=src, batch2=False,
                  stability_windows=2, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'LAB STEP 4' in d, '\n'.join(x[:1500] for x in d.splitlines() if 'LAB4' in x)
    i = d.index('LAB STEP 4')
    blk = d[i:i + 12000]
    for s in ('EXCLUSION BLOCK: NOT APPLIED', 'INTEGRITY E-0 (i)', 'INTEGRITY E-0 (ii)', 'INTEGRITY E-0 (iii)', 'STAGE F-E', 'H1 model flip', 'slot refilled', 'I-001 C1', 'VERDICT I-001',
              'LAB4 VERDICTS', 'X1 PER SEED AND WINDOW'):
        assert s in blk, (s, blk[:6000])
    assert 'E-0 (i)' in blk and '-> OK' in blk.split('INTEGRITY E-0 (i)')[1].split('\n')[0] and '-> OK' in blk.split('INTEGRITY E-0 (ii)')[1].split('\n')[0]
    assert 'lab4' in r['batch2'] and 'lab4' in [g['stage'] for g in r['g5']] and 'stability' not in [g['stage'] for g in r['g5']]
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'b').mkdir()
    r1 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, exitmodel=True, stability_windows=0, batch2=False), loader=loader_for(raw), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'LAB4: NOT RUN - the pre-registered inputs' in r1['digest'] and 'lab4' not in [g['stage'] for g in r1['g5']]
