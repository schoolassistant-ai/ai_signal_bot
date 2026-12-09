"""The equity-stop frequency study (spot_report.equity_stop_study, report only): in-window MTM maxDD vs min equity vs start, stop episodes of overlapping windows, the base / STRESS arms,
the restored slippage global, and the opt-in stage of the report-only monthly run. Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
import spot_report as SRp
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

G0 = 1_700_000_000_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def _series(R):
    n = len(R)
    sig = dict(h=np.arange(n) * 10, cid=np.arange(n), side=np.ones(n, int), score=np.ones(n))
    sim = dict(R=np.asarray(R, float), hold=np.full(n, 5), path=[[0.0, 0.0, 0.0, 0.0, float(r)] for r in R])
    return sig, sim


def test_in_window_drawdown_is_peak_to_trough_not_vs_the_start():
    sig, sim = _series([1.0] * 20 + [-1.0] * 20)                     # up 20 % then down: the peak-to-trough drop is larger than the drop below the start
    r = SRp.rolling_start_risk(sig, sim, (0.01,), G0, 0, 400, horizon_h=400, step_h=1000, c2_modes=('c2_off',))
    c = r['cells']['6m|c2_off|1%']
    assert c['starts'] == 1 and c['n_stop'] == 0 and c['stop_episodes'] == []
    assert c['worst_maxdd_pct'] == pytest.approx((0.99 ** 20 - 1) * 100, abs=0.1)                  # -18.2 % from the peak ...
    assert c['worst_min_equity_pct'] == pytest.approx((1.01 ** 20 * 0.99 ** 20 - 1) * 100, abs=0.1) and c['worst_min_equity_pct'] > -1   # ... while equity barely went below the start: the stop (vs START) cannot fire
    assert c['median_maxdd_pct'] <= c['median_min_equity_pct']


def test_losers_fire_in_every_window_and_overlapping_firings_are_one_episode():
    sig, sim = _series([-1.0] * 95)
    r = SRp.rolling_start_risk(sig, sim, (0.01,), G0, 0, 950, horizon_h=300, step_h=200, c2_modes=('c2_off',))
    c = r['cells']['6m|c2_off|1%']
    assert c['n_stop'] == 4 and c['stop_share'] == 100.0
    assert len(c['stop_episodes']) == 1 and c['stop_episodes'][0][2] == 4                            # first firings 200 h apart (< 30 days): ONE episode of 4 windows
    assert c['median_maxdd_pct'] == pytest.approx(c['median_min_equity_pct'], abs=0.11)               # all losers: the peak is the start


def test_stop_episodes_split_on_the_gap():
    ep = SRp.stop_episodes([10, 20, 20, 20 + 721, 5000], G0)                                          # the gap is measured from the PREVIOUS firing (a chain of close firings is one episode)
    assert [k for _, _, k in ep] == [3, 1, 1]
    assert [k for _, _, k in SRp.stop_episodes([10, 20, 20 + 700, 20 + 1400], G0)] == [4]
    assert SRp.stop_episodes([10, 10 + 720], G0)[0][2] == 2 and SRp.stop_episodes([], G0) == []


def test_the_study_has_a_base_and_a_stress_arm_and_restores_the_global(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    XR.STOP_SLIP_R = 0.07
    try:
        r = SRp.equity_stop_study(D, world['raw'], world['grid0'], folds, M.TIER_USD, stress=0.2, horizon_h=24 * 30)
        assert XR.STOP_SLIP_R == 0.07                                                                 # restored to what it was
    finally:
        XR.STOP_SLIP_R = 0.0
    b, s = r['arms']['base'], r['arms']['stress']
    assert b['slip'] == 0.0 and s['slip'] == 0.2 and b['stats']['n'] > 0
    assert s['stats']['mean_R'] <= b['stats']['mean_R'] and s['stats']['lb95'] <= b['stats']['lb95']
    assert set(r['risks']) == {0.0025, 0.003, 0.0035}
    table = M.decision_table(D, world['raw'], world['grid0'], span_h)                                  # the base arm's full-period cells ARE the decision table's (unstressed) CURRENT cells
    for key in ('c2_off|0.25%', 'c2_off|0.35%'):
        assert b['full']['cells'][key]['maxdd_mtm_pct'] == table['plans']['CURRENT']['cells'][key]['maxdd_mtm_pct']
        assert b['full']['cells'][key]['return_pct'] == table['plans']['CURRENT']['cells'][key]['return_pct']
    text = '\n'.join(SRp.fmt_equity_stop(r))
    assert 'EQUITY-STOP FREQUENCY' in text and '-- arm base:' in text and '-- arm STRESS 0.2 R:' in text and 'risk 0.3% ' in text and 'lb95' in text and 'stop fires in' in text and 'in-window MTM maxDD median' in text


def test_the_monthly_stage_is_opt_in_and_batch2_can_be_skipped(world, tmp_path):
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, eqstop_study=True, batch2=False, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    stages = [g['stage'] for g in r['g5']]
    assert r['status'] == 'report_only' and 'eqstop' in stages and 'batch2' not in stages
    d = r['digest']
    assert 'EQUITY-STOP FREQUENCY' in d and '-- arm STRESS 0.03 R:' in d and 'BATCH 2: skipped' in d and 'eqstop' in r['batch2']
    assert XR.STOP_SLIP_R == 0.0
    (tmp_path / 'b').mkdir()
    r0 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True), loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert 'eqstop' not in [g['stage'] for g in r0['g5']] and 'EQUITY-STOP' not in r0['digest'] and 'batch2' in [g['stage'] for g in r0['g5']]


def test_make_cfg_flags():
    c = M.make_cfg({})
    assert c['eqstop_study'] is False and c['batch2'] is False                               # batch 2 is OFF by default since 2026-12-09 (Ahmed); 'true' turns it on
    c = M.make_cfg({'MONTHLY_EQSTOP_STUDY': 'true', 'MONTHLY_BATCH2': 'true'})
    assert c['eqstop_study'] is True and c['batch2'] is True
