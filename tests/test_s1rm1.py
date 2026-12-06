"""S1 + RM1 (s1rm1_research + the s_gate option of train_futures.run_walk_forward + the opt-in monthly stage). Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
import pseries_research as PS
import s1rm1_research as S1
import train_futures as T
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401
from test_pseries import _D, _wf

HOUR_MS = 3_600_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def test_s_gate_is_a_pure_addition():
    D = _D()
    a, ia = _wf(D)
    g = {}
    b, ib = _wf(D, s_gate=g)
    for k in a:
        assert np.array_equal(a[k], b[k])
    assert [i['thr_L'] for i in ia] == [i['thr_L'] for i in ib]
    assert set(g) == {0, 1} and all(v > 0 for v in g.values())
    g2 = {}
    _wf(D, s_gate=g2, seeds=[7, 11])                                       # the research path gives one too
    assert set(g2) == {0, 1}


def test_select_pairs_needs_both_legs_and_a_cohort():
    # hour 0: 12 coins, s = -6 .. +5 ; hour 1: 5 coins only
    s = np.r_[np.arange(-6, 6, dtype=float), np.arange(5, dtype=float)]
    hh = np.r_[np.zeros(12, int), np.ones(5, int)]
    g = np.full(len(s), 3.0)
    sel = S1.select_pairs(hh, s, g, min_cohort=10)
    assert list(sel['h']) == [0, 0] and list(sel['j']) == [0, 1]
    assert s[sel['top']].tolist() == [5.0, 4.0] and s[sel['bot']].tolist() == [-6.0, -5.0]
    g2 = np.full(len(s), 5.5)                                                # only the top / bottom clear the gate on the long side? 5 < 5.5 -> no long leg
    assert len(S1.select_pairs(hh, s, g2, min_cohort=10)['h']) == 0
    leg = S1.legs_tr(sel, np.arange(len(s)), np.full(len(s), 1e7))
    assert list(leg['side']) == [1, -1, 1, -1] and list(leg['pid']) == [0, 0, 1, 1]


def test_net_cap_and_pair_portfolios():
    h = np.zeros(6, int)
    cid = np.arange(6)
    side = np.array([1, 1, 1, -1, -1, -1])
    hold = np.full(6, 10)
    score = np.arange(6, 0, -1, dtype=float)
    plain = XR.portfolio(h, cid, hold, score, side, cap=5)
    net = S1.net_cap_portfolio(h, cid, hold, score, side)
    assert plain.sum() == 5 and net.sum() == 3 and abs(int((side[net] == 1).sum()) - int((side[net] == -1).sum())) <= 1     # long, long skipped, short, ...
    # pairs: 3 pairs in one hour, cap 5 -> two pairs fit (4 slots), the third (2 more) does not; a pair whose coin is already open is skipped as a whole
    pid = np.repeat(np.arange(3), 2)
    cidp = np.array([0, 1, 2, 3, 4, 5])
    tk = S1.pair_portfolio(np.zeros(6, int), cidp, np.full(6, 10), pid, np.array([3.0, 3.0, 2.0, 2.0, 1.0, 1.0]))
    assert tk.tolist() == [True, True, True, True, False, False]
    cid_dup = np.array([0, 1, 0, 3, 4, 5])                                   # pair 1 wants coin 0 again
    tk2 = S1.pair_portfolio(np.zeros(6, int), cid_dup, np.full(6, 10), pid, np.array([3.0, 3.0, 2.0, 2.0, 1.0, 1.0]))
    assert tk2.tolist() == [True, True, False, False, True, True]


def _trades(n=420, seed=3):
    rng = np.random.default_rng(seed)
    h = np.sort(rng.integers(0, 4000, n)).astype(np.int64)
    hold = rng.integers(6, 48, n).astype(np.int64)
    R = rng.normal(0.05, 1.0, n)
    paths = [np.r_[np.cumsum(rng.normal(0, 0.1, int(x) - 1)), R[i]] for i, x in enumerate(hold)]
    T_ = dict(h=h, hold=hold, side=rng.choice([-1, 1], n), cid=rng.integers(0, 20, n), fold=np.minimum(h // 800, 4), margin=rng.random(n), rho=rng.normal(0, 0.5, n), vol=rng.random(n),
              tk=np.arange(n), o=np.arange(n))
    return T_, R, paths


def test_size_seq_and_the_rm1_invariants():
    T_, R, paths = _trades()
    n = len(R)
    ms = np.full(n, 1.2)
    w0, md0, dd0, _ = S1.size_seq(T_, R, paths, ms, 0.0)
    assert np.all(md0 == 1.0) and np.all(w0 <= S1.W_HI + 1e-9) and np.all(w0 >= 0)
    w, md, dd, clipped = S1.size_seq(T_, R, paths, ms, 0.3)
    assert md.min() < 1.0 and np.all(md <= 1.0)                              # the drawdown state only ever reduces
    for i in range(n):                                                      # the open-risk room
        open_w = sum(w[j] for j in range(i) if T_['h'][j] + T_['hold'][j] > T_['h'][i])
        assert open_w + w[i] <= S1.OPEN_ROOM_W + 1e-9
    for i in range(1, n):                                                   # no martingale: a deeper drawdown never raises the multiplier
        if dd[i] >= dd[i - 1]:
            assert md[i] <= md[i - 1] + 1e-12
    mult = np.random.default_rng(1).uniform(0.6, 1.6, 300)
    c = S1.calibrate(mult)
    assert abs(np.clip(c * mult, S1.W_LO, S1.W_HI).mean() - 1.0) < 1e-3


def test_fit_and_size_is_flat_until_300_earlier_trades_and_never_uses_the_future():
    T_, R, paths = _trades(n=1200, seed=5)
    T_['fold'] = np.minimum(T_['h'] // 800, 4)
    w, info = S1.fit_and_size(T_, R, paths, [(i * 800, (i + 1) * 800) for i in range(5)])
    ch = info['chosen']
    assert not ch[0]['fitted'] and ch[0]['params'] == (0.0, 0.0, 0.0, 0.0)
    assert all(c['n_fit'] >= 300 for c in ch.values() if c['fitted'])
    assert len(w) == len(R) and w.min() >= 0 and w.max() <= S1.W_HI + 1e-9
    # changing the future (the last fold's R) cannot change any earlier trade's weight
    R2 = R.copy()
    last = T_['fold'] == 4
    R2[last] = R2[last] * -3
    paths2 = [np.r_[p[:-1], R2[i]] if last[i] else p for i, p in enumerate(paths)]
    w2, _ = S1.fit_and_size(T_, R2, paths2, [(i * 800, (i + 1) * 800) for i in range(5)])
    assert np.allclose(w[~last], w2[~last])
    wa, ia = S1.fit_and_size(T_, R, paths, [(i * 800, (i + 1) * 800) for i in range(5)], free=(True, False, False, False))
    assert all(c['params'][1:] == (0.0, 0.0, 0.0) for c in ia['chosen'].values())


def test_grid_returns_market_series_and_exposure():
    grid0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
    n = 100
    raw = {}
    for j, c in enumerate(['AAAUSDT', 'BTCUSDT']):
        a = np.zeros((n, 7))
        a[:, 0] = grid0 + np.arange(n) * HOUR_MS
        a[:, 4] = 100 * np.exp(np.cumsum(np.full(n, 0.001 * (j + 1))))
        raw[c] = a
    r = S1.grid_returns(raw, ['AAAUSDT', 'BTCUSDT'], grid0, n)
    assert np.isnan(r[0, 0]) and abs(float(r[1, 5]) - 0.002) < 1e-6
    m = S1.market_series(r)
    assert abs(m[5] - 0.0015) < 1e-6 and m[0] == 0.0


def test_no_futures_breakdown_and_decomposition():
    grid0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
    coins = ['AUSDT', 'BUSDT', 'CUSDT']
    n = 400
    pres = {'AUSDT': np.ones(n, bool), 'BUSDT': np.r_[np.zeros(100, bool), np.ones(300, bool)], 'CUSDT': np.zeros(n, bool)}
    fut = dict(present=pres, vol24={c: np.full(n, 1e7) for c in coins}, mapping={c: [c] for c in coins})
    sig = dict(h=np.array([10, 50, 200, 20, 300]), cid=np.array([0, 1, 1, 2, 0]), side=np.array([1, 1, -1, 1, -1]), risk=np.full(5, 2.0), e=np.full(5, 100.0))
    sim = dict(R=np.array([0.5, -1.0, 0.3, -1.3, 0.2]), hold=np.full(5, 20))
    L = S1.no_futures_breakdown(sig, sim, fut, coins, tk_a0=np.array([0, 1, 2]))
    txt = '\n'.join(L)
    assert 'coin never has a futures contract: n 1' in txt and "before the coin's first contract bar: n 1" in txt and 'A0 taken trades without a contract: 1 of 3' in txt
    rng = np.random.default_rng(0)
    r = rng.normal(0, 0.01, (3, n)).astype(np.float32)
    m = S1.market_series(r)
    b = dict(sig=dict(h=np.array([300, 310]), cid=np.array([0, 1]), side=np.array([1, -1]), risk=np.full(2, 2.0), e=np.full(2, 100.0)),
             sim=dict(R=np.array([0.4, -0.2]), hold=np.array([20, 20])), tk=np.array([0, 1]))
    out = S1.edge_decomposition(b, m, r, grid0, 'test')
    assert out[0].startswith('EDGE DECOMPOSITION') and len(out) == 4


def test_the_monthly_stage_is_opt_in_and_runs_end_to_end(world, tmp_path, monkeypatch):
    assert M.make_cfg({})['s1rm1'] is False and M.make_cfg({'MONTHLY_S1RM1': 'true'})['s1rm1'] is True
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    monkeypatch.setattr(S1, 'MIN_COHORT', 3)
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, s1rm1=True, s1rm1_test_unpinned=True, pseries_fut_source=src, batch2=False, stability_windows=2,
                  stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    import os
    if os.getenv('S1RM1_DUMP'):                                    # local reading aid only
        open(os.getenv('S1RM1_DUMP'), 'w', encoding='utf-8').write(d)
    stages = [g['stage'] for g in r['g5']]
    assert 's1rm1' in stages and 'stability' not in stages, '\n'.join(x[:1500] for x in d.splitlines() if 'S1' in x)
    assert 'S1 + RM1 ON PIT' in d and 'INTEGRITY S1-0: SKIPPED' in d and 'INTEGRITY RM1-0' in d and 'STAGE F' in d and 'VERDICT RM1 RISK REDUCTION' in d
    assert 'EDGE DECOMPOSITION' in d and 'NO-FUTURES SIGNALS' in d and 'MULTI-SEED CHECK' in d and 'seed 11' in d and 'seed 13' in d
    assert 'OK' in d.split('INTEGRITY RM1-0')[1].split('\n')[0]
    assert 'S1RM1 VERDICTS' in d and 's1rm1' in r['batch2']
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'b').mkdir()
    r0 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, s1rm1=True, stability_windows=0, batch2=False), loader=loader_for(raw), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'S1 + RM1: NOT RUN - the pre-registered inputs' in r0['digest'] and 's1rm1' not in [g['stage'] for g in r0['g5']]


def test_the_pinned_run_needs_8_windows(tmp_path):
    cfg = cfg_for(tmp_path, report_only=True, s1rm1=True, pit_universe=True, end_ms=S1.PINNED_END_MS, stability_windows=3)
    text, r = M._s1rm1(None, None, None, None, cfg, 0.03, None, None, lambda *a: None)
    assert r is None and 'MONTHLY_STABILITY_WINDOWS=8 (got 3)' in text
