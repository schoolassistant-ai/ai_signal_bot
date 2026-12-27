"""B3: funding charged INSIDE the research simulation (spot_report.set_funding / charge_funding): default off, sign, coverage, no double charge in batch 2. No network."""
import numpy as np
import pytest

import futures_data as FD
import monthly_job as M
import spot_report as SRp
from test_monthly_job import (cfg_for, small_leaves, world)  # noqa: F401  (fixtures of the main suite)

H = 3_600_000
SPEC = {'CURRENT': dict(plan='CURRENT', moves=(), tie='pess')}


@pytest.fixture(autouse=True)
def no_network_and_switch_off(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)
    prev = SRp.set_funding(None)
    yield
    SRp.set_funding(prev)


def _events(world, rate, until_h=None, skip=()):
    coins = world['D']['coins']
    end = int(world['grid0']) + (int(until_h) if until_h is not None else 24 * 400) * H
    t = np.arange(int(world['grid0']), end, 8 * H, dtype=np.float64)
    return {s: np.column_stack([t, np.full(len(t), rate)]) for s in coins if s not in skip}


def _wf(world, tmp_path):
    """D with the walk-forward signals (wf_run fills D['wf_signals'] in place), raw and the grid start."""
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    return D, world['raw'], world['grid0']


def test_the_switch_is_off_by_default_and_set_funding_returns_the_previous_setting():
    assert SRp.FUNDING_EVENTS is None
    ev = {'X': np.zeros((1, 2))}
    assert SRp.set_funding(ev) is None and SRp.FUNDING_EVENTS is ev
    assert SRp.set_funding(None) is ev and SRp.FUNDING_EVENTS is None


def test_off_the_simulation_is_untouched_and_on_it_is_net_of_funding(world, tmp_path):
    D, raw, g0 = _wf(world, tmp_path)
    sig0, sims0 = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    assert 'fund_cost' not in sims0['CURRENT'] and 'fund_covered' not in sig0
    SRp.set_funding(_events(world, 0.0003))
    sig1, sims1 = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    a, b = sims0['CURRENT'], sims1['CURRENT']
    ok = np.isfinite(a['R'])
    assert ok.sum() > 0 and np.array_equal(np.isfinite(b['R']), ok)
    assert np.allclose(b['R_nofund'][ok], a['R'][ok])                                  # the unadjusted R is exactly the old one
    assert np.allclose(b['R'][ok], a['R'][ok] - b['fund_cost'][ok])                    # net = gross - cost
    side = sig1['side']
    paid = ok & (b['fund_cost'] != 0)
    assert paid.sum() > 0 and np.all(np.sign(b['fund_cost'][paid]) == np.sign(side[paid]))      # a positive rate: longs pay, shorts receive
    assert np.array_equal(sig1['te'], sig0['te']) and np.array_equal(sims1['CURRENT']['hold'], a['hold'])   # funding changes no entry or exit
    k = int(np.nonzero(paid)[0][0])
    assert len(b['path'][k]) == len(a['path'][k]) and b['path_nofund'][k][-1] == pytest.approx(a['path'][k][-1])
    assert b['path'][k][-1] == pytest.approx(a['path'][k][-1] - b['fund_cost'][k])          # the whole path moves by the funding paid over the hold


def test_a_negative_rate_flips_who_pays(world, tmp_path):
    D, raw, g0 = _wf(world, tmp_path)
    SRp.set_funding(_events(world, 0.0003))
    _s, pos = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    SRp.set_funding(_events(world, -0.0003))
    _s, neg = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    assert np.allclose(pos['CURRENT']['fund_cost'], -neg['CURRENT']['fund_cost'])


def test_coverage_flag_marks_coins_without_events_and_trades_past_the_last_event(world, tmp_path):
    D, raw, g0 = _wf(world, tmp_path)
    coins = D['coins']
    sig0, _ = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    SRp.set_funding(_events(world, 0.0001, skip=(coins[0],)))
    sig, sims = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    ok = np.isfinite(sims['CURRENT']['R'])
    cov = sig['fund_covered']
    assert not cov[sig['cid'] == 0].any() and cov[ok & (sig['cid'] != 0)].all()
    mid = int(np.median(sig0['h'][ok]))
    SRp.set_funding(_events(world, 0.0001, until_h=mid))                              # the archive stops half way
    sig2, sims2 = SRp.simulate_all(D, raw, g0, SPEC, M.TIER_USD)
    te_end = sig2['te'] + sims2['CURRENT']['hold'] * H
    last = int(g0) + mid * H
    late = ok & (te_end > last + 8 * H)
    assert late.any() and not sig2['fund_covered'][late].any() and sig2['fund_covered'][ok & (te_end <= last)].all()
    assert np.isfinite(sims2['CURRENT']['fund_cost']).all()                            # past the archive the cost is just what the covered part charged, never NaN


def test_charge_funding_on_two_hand_built_trades():
    sig = dict(h=np.array([0, 0]), cid=np.array([0, 1]), side=np.array([1, -1]), te=np.array([0, 0], np.int64), e=np.array([100.0, 100.0]), risk=np.array([2.0, 2.0]))
    path = [0.1] * 23 + [0.5]
    sims = {'x': dict(R=np.array([0.5, 0.5]), hold=np.array([24, 24]), path=[list(path), list(path)])}
    ev = np.column_stack([[8 * H, 16 * H], [0.0001, 0.0002]])
    SRp.charge_funding(sig, sims, ['A', 'B'], {'A': ev, 'B': ev})
    s = sims['x']
    assert s['fund_cost'] == pytest.approx([100 / 2 * 0.0003, -100 / 2 * 0.0003])
    assert s['R'] == pytest.approx([0.5 - 0.015, 0.5 + 0.015]) and s['R_nofund'] == pytest.approx([0.5, 0.5])
    assert list(sig['fund_covered']) == [True, True] and sig['fund_on'] is True


def test_batch2_does_not_charge_funding_twice_when_the_switch_is_on(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)

    def fake_funding(symbols, cache, start, end, log=print):
        t = np.arange(start, end, 8 * H, dtype=np.float64)
        return {s: np.column_stack([t, np.full(len(t), 0.0001)]) for s in symbols}
    off, _t = SRp.run_batch2(D, world['raw'], world['grid0'], span_h, folds, str(tmp_path), M.TIER_USD, log=lambda *a: None, loader=fake_funding)
    SRp.set_funding(_events(world, 0.0005))
    on, _t = SRp.run_batch2(D, world['raw'], world['grid0'], span_h, folds, str(tmp_path), M.TIER_USD, log=lambda *a: None, loader=fake_funding)
    assert SRp.FUNDING_EVENTS is not None                                               # restored after the batch
    for p in SRp.PLANS:
        assert on['funding']['plans'][p]['mean_funding_cost_R_per_trade'] == off['funding']['plans'][p]['mean_funding_cost_R_per_trade']
        assert on['funding']['plans'][p]['without_funding']['mean_R'] == off['funding']['plans'][p]['without_funding']['mean_R']
