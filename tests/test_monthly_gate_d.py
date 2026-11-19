"""Gate d after the first dry run (2026-11-19): the new model's signal rate is compared with the CHAMPION's on the SAME newest rows (0.5x - 2x, skipped when the champion's own rate is
< 1 %), not with an absolute band; plus the descriptive live-setup block and MONTHLY_REPORT_ONLY. No network."""
import json
import os

import numpy as np
import pytest

import futures_data as FD
import monthly_job as M
from test_monthly_job import (COINS, FakeS3, cfg_for, loader_for, small_leaves, world)  # noqa: F401  (fixtures + helpers of the main suite)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


class Fake:
    """A booster stand-in: predict() returns a fixed array (by row count), so the rates and the rank correlation are exactly controlled."""

    def __init__(self, fn):
        self.fn = fn

    def predict(self, X):
        return self.fn(len(X))


def tiny_world(n_tail=400, n_30d=900):
    rng = np.random.default_rng(1)
    n = n_30d
    end = 10 * M.DAY_MS
    D = {'tms': np.full(n, end - M.DAY_MS, np.int64), 'V': np.full(n, 1e9, np.float32), 'X': rng.normal(size=(n, 3)).astype(np.float32),
         'Xt': rng.normal(size=(n_tail, 3)).astype(np.float32), 'Vt': np.full(n_tail, 1e9, np.float32)}
    return D, end


def ramp(n):
    """The same descending score for every model (rank correlation 1); the SIGNAL RATE is then set by the threshold alone: share of rows with score >= 1 - rate."""
    return 1.0 - np.arange(n) / n


def thr_for(rate):
    return 1.0 - rate - 1e-9 if rate > 0 else 2.0


def run_gate(new_rate, champ_rate, correlated=True, n_tail=400):
    D, end = tiny_world(n_tail)
    ramp_model = Fake(ramp)
    champ = {'meta': {'thr_L': thr_for(champ_rate), 'thr_S': 2.0}, 'L': ramp_model if correlated else Fake(lambda n: np.random.default_rng(5).normal(size=n)),
             'S': ramp_model if correlated else Fake(lambda n: np.random.default_rng(6).normal(size=n))}
    fit = {'L': (ramp_model, thr_for(new_rate)), 'S': (ramp_model, 2.0)}
    return M.gate_d(D, fit, champ, end)


def test_the_first_dry_runs_situation_now_passes():
    g = run_gate(0.0211, 0.020)                                                                # new model 2.1 % vs the champion's 2.0 % on the same newest rows
    assert g['ok'] and g['signal_rate'] == pytest.approx(0.0211, abs=0.003) and g['champion_signal_rate_same_rows'] == pytest.approx(0.02, abs=0.003)
    assert 0.5 <= g['rate_ratio_to_champion'] <= 2.0 and 'ratio to the champion on the same rows' in g['rate_check'] and 'newest 96 h' in g['signal_rate_source']
    assert g['absolute_band_reported_only'] == (0.025, 0.10)                                  # the old band is only reported now


def test_the_ratio_window_is_half_to_double_inclusive_of_the_edges_and_outside_it_fails():
    assert run_gate(0.05, 0.05)['ok']
    assert run_gate(0.10, 0.05)['ok'] and run_gate(0.025, 0.05)['ok']                          # exactly 2.0x and 0.5x
    for new, champ in ((0.13, 0.05), (0.02, 0.05), (0.0, 0.05)):                              # 2.6x, 0.4x, 0x
        g = run_gate(new, champ)
        assert not g['ok'] and g['rate_ratio_to_champion'] is not None and not (0.5 <= g['rate_ratio_to_champion'] <= 2.0)


def test_a_champion_rate_below_one_percent_skips_the_rate_check_and_reports_it():
    g = run_gate(0.30, 0.004)                                                                  # the new model is far above, but the champion has almost no signals there
    assert g['ok'] and g['rate_ratio_to_champion'] is None and g['rate_check'].startswith('skipped') and g['champion_signal_rate_same_rows'] < 0.01


def test_the_rank_correlation_floor_is_unchanged():
    g = run_gate(0.05, 0.05, correlated=False)
    assert not g['ok'] and max(g['rank_corr_champion'].values()) < M.RANK_CORR_FLOOR == 0.8


def test_few_tail_rows_fall_back_to_the_30_day_rows_for_both_models():
    g = run_gate(0.05, 0.05, n_tail=20)
    assert 'in sample' in g['signal_rate_source'] and g['ok']


def test_without_a_champion_the_absolute_band_is_only_reported():
    D, end = tiny_world()
    m = Fake(ramp)
    g = M.gate_d(D, {'L': (m, thr_for(0.5)), 'S': (m, 2.0)}, None, end)
    assert g['ok'] and 'no champion' in g['rate_check'] and g['rank_corr_champion'] is None


# ------------------------------------------------------------------------------------------------ the descriptive live-setup block + MONTHLY_REPORT_ONLY
def test_the_live_setup_block_at_1_and_0_25_percent_risk_with_and_without_c2(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    r = M.live_setup_report(D, world['raw'], world['grid0'], span_h)
    assert r['plan'] == 'TP1' and r['cap'] == 5 and r['n'] > 0 and r['signals_simulated'] >= r['n'] and set(r['by_risk']) == {'1%', '0.25%'}
    for risk, row in r['by_risk'].items():
        assert set(row) == {'c2_on', 'c2_off'}
        for x in row.values():
            assert x['maxdd_realised_pct'] <= 0 and x['maxdd_mtm_pct'] <= 0
        assert row['c2_on']['maxdd_mtm_pct'] >= row['c2_off']['maxdd_mtm_pct'] - 1e-9 or r['c2_half_size_trades'] == 0      # halving the 4th/5th position never deepens the drawdown
    assert r['by_risk']['1%']['c2_off']['maxdd_realised_pct'] <= r['by_risk']['0.25%']['c2_off']['maxdd_realised_pct']      # 4x the risk, a deeper drawdown
    txt = M.format_live_setup(r)
    assert 'LIVE SETUP (descriptive, not a verdict)' in txt and "bot's equity stop is 15 %" in txt and 'risk 1% per trade, c2 on' in txt
    assert 'error' in M.live_setup_report({'coins': []}, {}, 0, 100) and 'no walk-forward signals' in M.format_live_setup(M.live_setup_report({'coins': []}, {}, 0, 100))


def test_report_only_stops_after_the_walk_forward_without_fit_gates_or_upload(world, tmp_path):
    said, s3 = [], FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, report_only=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'report_only' and s3.puts == [] and 'REPORT ONLY' in said[-1] and 'LIVE SETUP' in said[-1] and r['live_setup']['n'] > 0
    assert [g['stage'] for g in r['g5']] == ['fetch', 'build', 'wf', 'live_setup', 'decision_table', 'batch2']                # no fit, no gates
    assert not os.path.exists(os.path.join(cfg['workdir'], 'state.json')) and not os.path.isdir(os.path.join(cfg['workdir'], 'out'))


def test_the_live_setup_numbers_travel_in_the_evidence_block_but_never_in_the_verdict(world, tmp_path, monkeypatch):
    seen = {}
    real = M.recipe_ok
    monkeypatch.setattr(M, 'recipe_ok', lambda summary, gates, reference: seen.setdefault('args', (summary, gates, reference)) and real(summary, gates, reference))
    s3 = FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=lambda t: None, log=lambda *a: None)
    out = os.path.join(cfg['workdir'], 'out', r['version'], 'wf.json')
    wf = json.load(open(out))
    assert wf['live_setup_descriptive']['plan'] == 'TP1' and 'live_setup_descriptive' not in wf['recipe_ok']['criteria']
    assert 'live_setup' not in seen['args'][0] and 'live_setup' not in seen['args'][1]            # the verdict inputs do not contain it


def test_main_does_not_write_the_monthly_marker_after_a_report_only_run(monkeypatch, tmp_path):
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('MONTHLY_FORCE_RUN', 'true')
    monkeypatch.setattr(M, 'run_monthly', lambda *a, **k: dict(status='report_only', digest='d'))
    monkeypatch.setattr(M, 'telegram_notifier', lambda: (lambda t: None))
    assert M.main(str(tmp_path)) == 0 and not os.path.exists(os.path.join(str(tmp_path), M.MARKER))        # the scheduled run of the month is not consumed
    assert M.make_cfg({'MONTHLY_REPORT_ONLY': 'true'})['report_only'] is True and M.make_cfg({'MONTHLY_REPORT_ONLY': 'yes'})['report_only'] is False
