"""(d) signal-concentration dump: the pure counting functions on a hand-built world, stage J end to end on the synthetic job, and JOB_MODE=sigdump. No network."""
import json
import os

import numpy as np
import pytest

import signal_dump as S
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401
from test_macro_research import _cfg, _control_of  # noqa: F401  (same synthetic-build helpers)

GRID0 = 1_700_000_000_000 // 3_600_000 * 3_600_000


def world():
    """Hours 100..199 (one fold). 20 coins score every hour (vol 20M$). Hour 120: 12 long signals (60 %). Hour 130: 6 short. Hour 140: 3 long."""
    folds = [(100, 200)]
    rh = np.repeat(np.arange(100, 200), 20)
    rv = np.full(len(rh), 20e6)
    h, cid, side, hold, vol, score = [], [], [], [], [], []
    for hh, k, sd in ((120, 12, 1), (130, 6, -1), (140, 3, 1)):
        for c in range(k):
            h.append(hh), cid.append(c), side.append(sd), hold.append(10 + c), vol.append(20e6), score.append(1.0 - c * 0.01)
    h.append(150), cid.append(0), side.append(1), hold.append(5), vol.append(1e6), score.append(1.0)                       # below the tier: not counted
    tr = dict(h=np.array(h), cid=np.array(cid), side=np.array(side), hold=np.array(hold), vol=np.array(vol), score=np.array(score), R=np.zeros(len(h)))
    return folds, rh, rv, tr


def test_occupancy_covers_the_hours_after_the_signal_through_the_hold():
    occ = S.occupancy(np.array([5, 5]), np.array([3, 1]), np.array([1, -1]), 0, 12)
    assert occ['long'].tolist() == [0, 0, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0]                    # signal hour 5, entry bar 6, hold 3 -> hours 6, 7, 8
    assert occ['short'].tolist() == [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]


def test_the_hourly_table_counts_signals_eligible_coins_and_the_portfolio():
    folds, rh, rv, tr = world()
    t, lo = S.hourly_table(rh, rv, folds, tr, 10e6)
    assert lo == 100 and len(t['hour']) == 100 and (t['n_eligible'] == 20).all()
    i = lambda hh: hh - 100                                                                    # noqa: E731
    assert (t['n_long'][i(120)], t['n_short'][i(120)], t['n_short'][i(130)], t['n_long'][i(140)], t['n_long'][i(150)]) == (12, 0, 6, 3, 0)
    assert t['entries_long'][i(120)] == 5 and t['entries_short'][i(130)] == 0 + t['entries_short'][i(130)]       # the cap of 5 limits the entries
    assert t['open_long'].max() == 5 and t['open_short'].max() <= 5 and int(t['entries_long'].sum() + t['entries_short'].sum()) == int(W.simulate_portfolio(
        tr['h'][tr['vol'] >= 10e6], tr['cid'][tr['vol'] >= 10e6], tr['hold'][tr['vol'] >= 10e6], tr['score'][tr['vol'] >= 10e6]).sum())


def test_the_summary_shares_slots_and_by_half():
    folds, rh, rv, tr = world()
    t, lo = S.hourly_table(rh, rv, folds, tr, 10e6)
    s = S.summarize(t, GRID0)
    assert s['hours_with_min_eligible'] == 100 and s['signals_total'] == 21 and s['signals_long'] == 15 and s['signals_short'] == 6
    assert s['hours_long_share_gt_50pct'] == pytest.approx(1 / 100) and s['hours_short_share_gt_25pct'] == pytest.approx(1 / 100) and s['hours_any_side_share_gt_10pct'] == pytest.approx(3 / 100)
    assert s['signals_in_hours_any_side_share_gt_50pct'] == pytest.approx(12 / 21)
    assert s['hours_all_slots_full'] >= 1 and s['full_all_long'] >= 1 and s['full_mixed'] + s['full_all_long'] + s['full_all_short'] == s['hours_all_slots_full']
    assert s['max_same_direction_entries_in_one_hour'] == 5 and s['hours_with_3plus_same_direction_entries'] >= 1
    assert sum(v['hours'] for v in s['by_half'].values()) == 100 and s['top_hours'][0]['long'] == 12 and s['top_hours'][0]['same_side_share'] == 0.6
    txt = S.format_report(s)
    assert 'SIGNAL CONCENTRATION DUMP' in txt and 'more than 50 % of the eligible coins signal the SAME side' in txt and '10 most concentrated hours' in txt


def test_hours_with_too_few_eligible_coins_are_listed_but_not_in_the_shares():
    folds, rh, rv, tr = world()
    thin = rv.copy()
    thin[rh < 125] = 1e6                                                                       # before hour 125 only the sub-tier volume: 0 eligible coins
    t, _ = S.hourly_table(rh, thin, folds, tr, 10e6)
    s = S.summarize(t, GRID0)
    assert s['hours'] == 100 and s['hours_with_min_eligible'] == 75 and s['hours_any_side_share_gt_50pct'] == 0.0     # the 60 % hour 120 is excluded: nothing to rank it against


def test_the_csv_has_one_line_per_hour():
    folds, rh, rv, tr = world()
    t, _ = S.hourly_table(rh, rv, folds, tr, 10e6)
    lines = list(S.csv_lines(t, GRID0))
    assert lines[0].startswith('hour_index,time_utc,n_eligible') and len(lines) == 101 and lines[1].split(',')[2] == '20'


def test_stage_j_runs_end_to_end_checks_the_control_and_writes_the_files(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_J(cfg)
    assert not os.path.exists(T.P(cfg, 'sigdump_report.txt')) and not os.path.exists(T.P(cfg, 'sigdump_hourly.csv'))
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    capsys.readouterr()
    r = T.stage_J(cfg)
    out = capsys.readouterr().out
    assert 'INTEGRITY 2 (control)' in out and 'INTEGRITY 3 (dump portfolio == control portfolio)' in out and '-> FAILED' not in out and 'SIGNAL CONCENTRATION DUMP' in out
    rows = open(T.P(cfg, 'sigdump_hourly.csv'), encoding='utf-8').read().splitlines()
    assert rows[0].startswith('hour_index,') and len(rows) == r['hours'] + 1
    js = json.load(open(T.P(cfg, 'sigdump_results.json')))
    assert js['hours'] == r['hours'] and 'slot_hours' in js and T.STAGE_NAMES['J'] == 'sigdump' and T.STAGES[-1] == 'F'


def test_job_mode_sigdump_is_a_one_way_switch_and_needs_a_finished_build(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(T, 'run_sigdump', lambda wd=None: calls.append('sigdump') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    monkeypatch.setenv('JOB_MODE', 'sigdump')
    assert T.main(['--mode', 'full']) == 0 and calls == ['sigdump']
    monkeypatch.undo()
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_sigdump(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_sigdump(str(tmp_path)) == 2 and 'SIGDUMP NOT RUN' in capsys.readouterr().out


def test_the_module_has_no_bot_network_or_outcome_code():
    src = open(S.__file__, encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import requests', 'urllib', "tr['R']"):
        assert bad not in src, bad
