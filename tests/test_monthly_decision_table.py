"""The ONE decision table for the live spot setup (plans x c2 on/off x risk): the MTM curve, the stop events (the bot's 15 % stop is measured from the START baseline, not from the peak), the table on a
synthetic world, the report-only run and the message splitting. No network."""
import time

import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401  (fixtures + helpers of the main suite)

@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


H = 3_600_000


def random_trades(seed=0, n=40):
    rng = np.random.default_rng(seed)
    h = np.sort(rng.integers(0, 300, n)).astype(np.int64)
    hold = rng.integers(2, 30, n).astype(np.int64)
    paths = [list(np.cumsum(rng.normal(0, 0.4, k)))[:-1] + [float(rng.normal(0, 1.0))] for k in hold]            # the last point is the realised R
    R = np.array([p[-1] for p in paths])
    return h, hold, R, paths


def test_the_mtm_curve_is_the_curve_exit_research_takes_its_drawdown_from():
    for seed in range(5):
        h, hold, R, paths = random_trades(seed)
        w = np.where(np.arange(len(R)) % 3 == 0, 0.5, 1.0)
        for risk in (0.0025, 0.01):
            for weight in (None, w):
                t0, eq = M.mtm_curve(h, hold, R, paths, risk, weight)
                dd = float(np.min(eq / np.maximum.accumulate(np.r_[1.0, eq])[1:] - 1.0))
                assert dd == pytest.approx(XR.mtm_maxdd(h, hold, R, paths, risk, weight=weight), abs=1e-12)
                assert t0 == int(h.min()) + 1 and len(eq) == int((h + hold).max()) - t0 + 1


def test_the_stop_is_measured_from_the_start_baseline_and_the_peak_drawdown_is_a_separate_event():
    grid0 = 1_700_000_000_000 // H * H
    day = lambda k: time.strftime('%Y-%m-%d', time.gmtime((grid0 + k * H) / 1000))      # noqa: E731
    # equity falls to 0.84 of the START: the stop fires at index 2; the peak drawdown (16 %) also exceeds 15 % at index 2
    a = M.stop_events(100, np.array([1.0, 0.9, 0.84, 0.9, 1.0]), grid0)
    assert a['stop_first'] == day(102) and a['dd15_first'] == day(102) and a['min_equity_vs_start_pct'] == -16.0
    # equity first rises to 1.3, then falls to 1.1 = 15.4 % below the PEAK but still 10 % ABOVE the start: the bot's stop does not fire
    b = M.stop_events(100, np.array([1.0, 1.3, 1.1]), grid0)
    assert b['stop_first'] is None and b['dd15_first'] == day(102) and b['min_equity_vs_start_pct'] == 0.0
    # a drawdown of exactly 15 % of the start is not below the floor
    c = M.stop_events(0, np.array([1.0, 0.85, 0.9]), grid0)
    assert c['stop_first'] is None
    d = M.stop_events(0, np.array([1.0, 1.1, 1.2]), grid0)
    assert d['stop_first'] is None and d['dd15_first'] is None
    assert M.STOP_FRACTION == 0.85


def test_the_table_has_every_cell_and_internally_consistent_numbers(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    r = M.decision_table(D, world['raw'], world['grid0'], span_h)
    assert set(r['plans']) == {'TP1', 'TP2', 'TP3', 'CURRENT'}
    keys = {f'{c}|{x}%' for c in ('c2_on', 'c2_off') for x in ('0.25', '0.35', '0.5', '0.75', '1')}
    for p, pl in r['plans'].items():
        assert set(pl['cells']) == keys and pl['n'] > 0
        for k, c in pl['cells'].items():
            assert c['maxdd_mtm_pct'] <= 0 and c['maxdd_realised_pct'] <= 0 and c['min_equity_vs_start_pct'] <= 0
            assert c['stop_first'] is None or c['min_equity_vs_start_pct'] <= -14.95                                  # the stop needs equity below 85 % of the start (the printed percent is rounded)
            if c['stop_first'] is None:
                assert c['min_equity_vs_start_pct'] > -15.05
            else:
                assert len(c['stop_first']) == 10
            if c['dd15_first'] is None:
                assert c['maxdd_mtm_pct'] >= -15.0 - 1e-9
        offs = [pl['cells'][f'c2_off|{x}%']['maxdd_mtm_pct'] for x in ('0.25', '0.35', '0.5', '0.75', '1')]
        assert offs == sorted(offs, reverse=True)                                                      # more risk per trade, a deeper (more negative) drawdown
        on = pl['cells']['c2_on|1%']['maxdd_mtm_pct']
        assert on >= pl['cells']['c2_off|1%']['maxdd_mtm_pct'] - 1e-9 or pl['c2_half_size_trades'] == 0   # halving the 4th / 5th position never deepens it
    # the TP1 / CURRENT cells use the same simulator as the T1.5 live-setup block: the same TP1 numbers
    live = M.live_setup_report(D, world['raw'], world['grid0'], span_h)
    t1 = r['plans']['TP1']['cells']
    assert t1['c2_on|0.35%']['maxdd_mtm_pct'] == live['by_risk']['0.35%']['c2_on']['maxdd_mtm_pct'] and t1['c2_off|0.25%']['return_pct'] == live['by_risk']['0.25%']['c2_off']['return_pct']
    txt = M.format_decision_table(r)
    assert 'DECISION TABLE (descriptive, not a verdict)' in txt and "bot's 15 % stop (equity below 85 % of the START baseline)" in txt
    assert txt.count(chr(10)) >= 44 and 'plan CURRENT' in txt and 'risk 0.35%' in txt
    assert 'error' in M.decision_table({'coins': []}, {}, 0, 100) and 'no walk-forward signals' in M.format_decision_table(M.decision_table({'coins': []}, {}, 0, 100))


def test_exit_plan_stats_come_from_the_same_trades_and_cannot_break_anything(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    r = M.decision_table(D, world['raw'], world['grid0'], span_h)
    for p, pl in r['plans'].items():
        s = pl['stats']
        assert s['n'] == pl['n'] and s['mean_R'] == pl['mean_R'] and 0 <= s['win_pct'] <= 100 and 'error' not in s
        assert s['median_R'] == s['median_R'] and s['mean_R_c2_weighted'] == s['mean_R_c2_weighted']
        if pl['c2_half_size_trades'] == 0:
            assert s['mean_R_c2_weighted'] == pytest.approx(s['mean_R'], abs=1e-4)
    txt = M.format_decision_table(r)
    assert 'EXIT_PLAN_STATS' in txt and 'do NOT include the c2 halving' in txt and txt.count('c2 off risk 0.35%') >= 4 + 4 and 'median R' in txt
    # exact numbers on a known sample: R = [-1, -1, 2, 0.5], weights [1, 1, 0.5, 1]
    s = M.plan_stats_safe([-1, -1, 2, 0.5], [1, 1, 0.5, 1])
    assert s == {'n': 4, 'win_pct': 50.0, 'mean_R': 0.125, 'median_R': -0.25, 'mean_R_c2_weighted': -0.1429}
    # nothing can raise: bad input, a missing / failed stats entry, a broken result
    assert 'error' in M.plan_stats_safe(['x'], [1]) and 'error' in M.plan_stats_safe([], []) and 'error' in M.plan_stats_safe([1.0, 2.0], [1.0])
    for p in r['plans']:
        r['plans'][p]['stats'] = {'error': 'boom'} if p == 'TP2' else None
    txt = M.format_decision_table(r)
    assert 'stats unavailable: boom' in txt and 'stats unavailable: missing' in txt and 'plan CURRENT' in txt
    assert M.format_exit_plan_stats(None).startswith('EXIT_PLAN_STATS unavailable') and M.format_exit_plan_stats({'plans': {'TP1': {}}}).startswith('EXIT_PLAN_STATS unavailable')


def test_a_failing_stats_block_does_not_change_the_report_only_run(world, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('stats exploded')
    monkeypatch.setattr(M, 'plan_stats_safe', lambda R, w: {'error': 'x'})
    monkeypatch.setattr(M, 'format_exit_plan_stats', boom)
    # the formatter raising inside format_decision_table is the one path NOT wrapped by the caller: it must be caught inside the formatter itself
    said, s3 = [], FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, report_only=True)
    try:
        r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    except RuntimeError:
        pytest.fail('a failing EXIT_PLAN_STATS block reached the run')
    assert r['status'] == 'report_only' and s3.puts == []


def test_report_only_carries_the_decision_table_and_nothing_is_published(world, tmp_path):
    said, s3 = [], FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, report_only=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'report_only' and s3.puts == [] and set(r['decision_table']['plans']) == {'TP1', 'TP2', 'TP3', 'CURRENT'}
    assert 'DECISION TABLE' in said[-1] and 'LIVE SETUP' in said[-1]
    assert [g['stage'] for g in r['g5']] == ['fetch', 'build', 'wf', 'live_setup', 'decision_table', 'batch2']


def test_long_messages_are_split_on_line_boundaries():
    text = chr(10).join(f'line {i:03d} ' + 'x' * 100 for i in range(80))
    parts = M.split_message(text, 3500)
    assert len(parts) >= 3 and all(len(p) <= 3500 for p in parts) and chr(10).join(parts) == text
    assert M.split_message('short') == ['short'] and M.split_message('') == ['']
    assert max(len(p) for p in M.split_message('y' * 9000, 3500)) == 3500                            # one over-long line is cut, never sent whole
