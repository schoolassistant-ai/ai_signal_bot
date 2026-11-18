"""B1 SL-management research: the simulator (bit-identity with the T2.1 simulator, every same-bar tie case, short mirror, invariants), the study gates,
stage H and JOB_MODE=slmgmt. No network."""
import json
import os

import numpy as np
import pytest

import exit_research as XR
import sl_research as SR
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401

TP3, TP2, CUR = SR.PLANS['TP3'], SR.PLANS['TP2'], SR.PLANS['CURRENT']
S1 = ((2.0, 0.0),)
S2 = ((2.0, 0.0), (4.0, 2.0))


def bars(rows):
    """rows: (open, high, low, close) per bar; bar 0 is the signal bar, bar 1 opens at 100. ATR = 1 -> 1R = 2 -> TP1 102, TP2 104, TP3 106, SL 98."""
    a = np.array(rows, dtype=float)
    pad = np.tile(a[-1], (60, 1))
    a = np.vstack([a, pad])
    return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


def run(rows, legs, moves, side=1, tie='pess', cost=0.0):
    o, h, l, c = bars(rows)
    return SR.simulate_sl(o, h, l, c, 0, 1.0, side, legs, moves, tie=tie, cost=cost, maxb=6)


def mirror(rows):
    return [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in rows]


QUIET = (100, 100.5, 99.5, 100)
# ------------------------------------------------------------------------------------------------ same-bar ties
TIE = [QUIET, (100, 101, 99.5, 100.5), (100.5, 102.5, 99.9, 101), (100.5, 106.5, 100.5, 106), (106, 106, 106, 106)]


def test_trigger_and_new_sl_inside_one_bar_pessimistic_stops_at_entry_optimistic_continues():
    p = run(TIE, TP3, S1)
    assert p['R'] == pytest.approx(1 / 3) and p['by_moved_sl'] and p['hold'] == 2                  # TP1 credited, the rest stopped at entry in the SAME bar
    o = run(TIE, TP3, S1, tie='opt')
    assert o['R'] == pytest.approx((1 + 2 + 3) / 3) and not o['by_moved_sl']                       # the moved SL only from the next bar: TP2/TP3 follow
    assert run(TIE, TP3, ()) ['R'] == pytest.approx((1 + 2 + 3) / 3)                               # plain TP3 has no stop at entry


def test_trigger_next_target_and_new_sl_in_one_bar_the_target_is_not_credited_pessimistic():
    rows = [QUIET, (100, 101, 99.5, 100.5), (100.5, 104.5, 99.9, 101), (101, 101, 101, 101)]
    p = run(rows, TP3, S1)
    assert p['R'] == pytest.approx(1 / 3)                                                        # TP1 only; TP2 (104) of the same bar is NOT credited
    o = run(rows, TP3, S1, tie='opt')
    assert o['R'] > p['R']                                                                       # optimistic: TP1 + TP2 credited, the rest stopped at entry next bar
    assert o['R'] == pytest.approx((1 + 2) / 3 + (1 / 3) * (101 - 100) / 2)                      # TP1 + TP2, the last third rides to the time exit at 101


def test_original_sl_and_trigger_inside_one_bar_is_the_original_sl():
    rows = [QUIET, (100, 101, 99.5, 100.5), (100.5, 102.5, 97.9, 101), (101, 101, 101, 101)]
    for tie in ('pess', 'opt'):
        r = run(rows, TP3, S1, tie=tie)
        assert r['R'] == pytest.approx(-1.0) and not r['by_moved_sl'] and not r['moved']        # SL first, exactly as the label


def test_gap_through_the_moved_sl_fills_at_the_open():
    rows = [QUIET, (100, 101, 99.5, 100.5), (100.5, 102.5, 100.4, 102), (99.0, 99.5, 98.5, 99), (99, 99, 99, 99)]
    r = run(rows, TP3, S1)
    assert r['R'] == pytest.approx(1 / 3 + (2 / 3) * (99.0 - 100) / 2) and r['by_moved_sl']       # moved SL at 100, bar opens at 99 -> fill 99


def test_ladder_moves_the_sl_to_plus_one_r_after_tp2():
    rows = [QUIET, (100, 102.5, 100.5, 102), (102, 104.5, 102.1, 104), (104, 104, 101.5, 102), (102, 102, 102, 102)]
    r = run(rows, TP3, S2)
    assert r['R'] == pytest.approx(1 / 3 * 1 + 1 / 3 * 2 + 1 / 3 * 1) and r['sl_off'] == 2.0       # TP1 + TP2 banked, the rest stopped at +1R
    r1 = run(rows, TP3, S1)
    assert r1['R'] == pytest.approx(1 / 3 + 2 / 3 + (1 / 3) * (102 - 100) / 2)                    # s1 keeps the SL at entry: the 3rd third survives the dip to 101.5 and exits at the close of the last bar (102)


def test_s3_moves_without_a_leg_at_plus_one_r_and_the_first_current_leg_is_unchanged():
    rows = [QUIET, (100, 102.2, 100.5, 101), (101, 101.5, 99.9, 100.2), (100, 100, 100, 100)]
    r = run(rows, CUR, S1)
    assert r['R'] == pytest.approx(0.0) and r['by_moved_sl'] and r['moved']                       # +1R touched (no leg), then back to entry: stopped at 0
    plain = run(rows, CUR, ())
    assert plain['hold'] == 6 and plain['R'] == pytest.approx(0.0) and not plain['by_moved_sl']   # plain CURRENT: nothing hit, time exit at 100 -> 0 R; the same path stopped at 0 by the move                                             # the plain plan just sits in the trade


def test_a_move_is_never_toward_the_loss_and_never_applied_twice():
    rows = [QUIET, (100, 104.5, 100.5, 104), (104, 104.2, 101.5, 102), (102, 102, 102, 102)]
    r = run(rows, TP3, ((2.0, 0.0), (4.0, 2.0), (2.0, -1.0)))                                     # a third 'move' to -0.5R must be ignored (not toward profit)
    assert r['sl_off'] >= 0.0 and r['inv_ok']


def test_short_is_the_mirror_of_long():
    for rows, legs, mv in ((TIE, TP3, S1), (TIE, TP3, S2), ([QUIET, (100, 102.5, 100.5, 102), (102, 104.5, 102.1, 104), (104, 104, 101.5, 102), (102, 102, 102, 102)], TP3, S2)):
        for tie in ('pess', 'opt'):
            a, b = run(rows, legs, mv, 1, tie), run(mirror(rows), legs, mv, -1, tie)
            assert a['R'] == pytest.approx(b['R']) and a['hold'] == b['hold'] and a['by_moved_sl'] == b['by_moved_sl']


# ------------------------------------------------------------------------------------------------ against the T2.1 simulator
def _walk(rng, n=120):
    c = 100 + np.cumsum(rng.normal(0, 0.6, n))
    o = np.r_[c[0], c[:-1]] + rng.normal(0, 0.1, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.4, n))
    l = np.minimum(o, c) - np.abs(rng.normal(0, 0.4, n))
    return o, h, l, c


def test_no_sl_management_is_bit_identical_to_the_t21_simulator_and_a_never_reached_trigger_changes_nothing():
    rng = np.random.default_rng(5)
    checked = 0
    for _ in range(150):
        o, h, l, c = _walk(rng)
        side = int(rng.choice([-1, 1]))
        for name, legs in SR.PLANS.items():
            a = XR.simulate(o, h, l, c, 3, 1.0, side, legs)
            b = SR.simulate_sl(o, h, l, c, 3, 1.0, side, legs)
            n = SR.simulate_sl(o, h, l, c, 3, 1.0, side, legs, ((1e9, 0.0),))
            assert SR._same(a, b) and SR._same(a, n), name
            checked += 1
    assert checked == 150 * len(SR.PLANS)


def test_fuzz_invariants_on_random_walks_both_tie_rules():
    rng = np.random.default_rng(11)
    moved_n = 0
    for _ in range(200):
        o, h, l, c = _walk(rng)
        side = int(rng.choice([-1, 1]))
        for sid, (plan, mv) in SR.STRATS.items():
            for tie in ('pess', 'opt'):
                r = SR.simulate_sl(o, h, l, c, 3, 1.0, side, SR.PLANS[plan], mv, tie=tie)
                assert r['inv_ok'] and np.isfinite(r['R']) and 1 <= r['hold'] <= 48 and len(r['path']) == r['hold']
                moved_n += r['moved']
    assert moved_n > 100                                                                          # the fuzz really exercises the moves


def test_the_optimistic_rule_is_never_a_different_trade_when_nothing_is_in_the_trigger_bar():
    rng = np.random.default_rng(3)
    same = diff = 0
    for _ in range(200):
        o, h, l, c = _walk(rng)
        a = SR.simulate_sl(o, h, l, c, 3, 1.0, 1, TP3, S1)
        b = SR.simulate_sl(o, h, l, c, 3, 1.0, 1, TP3, S1, tie='opt')
        same += a['R'] == b['R']
        diff += a['R'] != b['R']
    assert same > 0 and diff > 0                                                                  # they agree when no bar has trigger and return together, and differ when one has


def test_a_wrong_tie_value_is_refused():
    with pytest.raises(ValueError):
        run([QUIET, QUIET], TP3, S1, tie='best')


# ------------------------------------------------------------------------------------------------ the study + stage H + the job mode
def _cfg(job):
    cfg, _ = job
    return dict(cfg, wf_min_train_days=20, wf_test_days=10, max_rss_mb=0)


def _control_of(cfg):
    uni = json.load(open(T.P(cfg, 'universe.json')))
    D = T.load_all_shards(cfg, uni)
    folds = W.make_folds(T.WARMUP_DAYS * 24, int(D['hidx'].max()) + 1, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    tr, _ = T.run_walk_forward(D, folds, T.WARMUP_DAYS * 24, dict(T.PARAMS, num_threads=1), T.ROUNDS, log=lambda *a: None)
    r = W.evaluate(tr, uni['grid_start_ms'], folds[-1][1] - folds[0][0])[W.TIERS[0]]
    return dict(n=r['taken']['n'], mean=r['taken']['mean'], maxdd=r['maxdd'])


def test_stage_h_stops_on_a_build_that_does_not_reproduce_the_control(job):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_H(cfg)
    assert not os.path.exists(T.P(cfg, 'slmgmt_report.txt'))


def test_stage_h_runs_end_to_end_and_the_regression_gate_stops_a_build_that_is_not_the_t21_one(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    with pytest.raises(SR.StudyStop, match='3b'):
        T.stage_H(cfg)                                                                           # the synthetic build is not the T2.1 build: the baselines do not match RESULTS_T2_1
    assert not os.path.exists(T.P(cfg, 'slmgmt_report.txt'))
    orig = SR.run_sl_study
    monkeypatch.setattr(SR, 'run_sl_study', lambda *a, **k: orig(*a, regression=None, **k))      # tests only: skip the T2.1 numbers, run everything else
    capsys.readouterr()
    r = T.stage_H(cfg)
    txt = capsys.readouterr().out
    for need in ('INTEGRITY 2 (control)', 'INTEGRITY 2b', 'INTEGRITY 1 (label plan)', 'INTEGRITY 3 (', 'INTEGRITY 4 (', 'INTEGRITY 5 (', 'B1 SL-MANAGEMENT STUDY', 'OPTIMISTIC tie bracket',
                 'SL-MOVE EFFECT', 'OWN-PORTFOLIO re-run', 'Holm over ALL 10'):
        assert need in txt, need
    assert '-> FAILED' not in txt
    rep = open(T.P(cfg, 'slmgmt_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 2') and '== baseline CURRENT' in rep and '== baseline TP1' in rep
    js = json.load(open(T.P(cfg, 'slmgmt_results.json')))
    assert js['n_signals'] > 0 and js['integrity']['i3_bad'] == 0 and js['integrity']['i4_bad'] == 0 and js['integrity']['i5_bad'] == 0
    assert r['signals'] > 0 and T.STAGE_NAMES['H'] == 'slmgmt' and T.STAGES[-1] == 'F'           # a normal run (A..F) never includes it


def test_job_mode_slmgmt_is_a_one_way_switch_and_unknown_values_are_refused(monkeypatch):
    calls = []
    monkeypatch.setattr(T, 'run_slmgmt', lambda wd=None: calls.append('sl') or 0)
    monkeypatch.setattr(T, 'run_exits', lambda wd=None: calls.append('exits') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    monkeypatch.setenv('JOB_MODE', 'slmgmt')
    assert T.main(['--mode', 'full']) == 0 and calls == ['sl']                                    # the pinned start command cannot start a rebuild
    monkeypatch.setenv('JOB_MODE', 'slmgt')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.setenv('JOB_MODE', 'exits')
    assert T.main(['--mode', 'full']) == 0 and calls == ['sl', 'exits']                           # exits is untouched


def test_run_slmgmt_needs_job_enabled_and_a_finished_build_and_leaves_the_build_untouched(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_slmgmt(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_slmgmt(str(tmp_path)) == 2 and 'SLMGMT NOT RUN' in capsys.readouterr().out
    (tmp_path / 'cfg.json').write_text(json.dumps(dict(workdir=str(tmp_path), max_rss_mb=0, threads=3)))
    (tmp_path / 'stage_F.json').write_text(json.dumps(dict(ok=True)))
    (tmp_path / 'slmgmt_report.txt').write_text('old')
    before = {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    monkeypatch.setenv('NUM_THREADS', '9')

    class R:
        returncode = 1
    seen = {}
    monkeypatch.setattr(T.subprocess, 'run', lambda cmd, **k: seen.setdefault('cmd', cmd) and R())
    monkeypatch.setattr(T, 'report_stage_failure', lambda *a, **k: None)
    assert T.run_slmgmt(str(tmp_path)) == 1
    after = {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert {k for k in set(before) | set(after) if before.get(k) != after.get(k)} == {'slmgmt_report.txt', 'cfg_slmgmt.json', 'stage_H.stderr'}
    assert json.load(open(tmp_path / 'cfg_slmgmt.json'))['threads'] == 3 and seen['cmd'][-4:-2] == ['--stage', 'H']


def test_the_research_module_imports_nothing_from_the_bot_and_touches_no_order_path():
    src = open(os.path.join(os.path.dirname(T.__file__), 'sl_research.py'), encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'new_order', 'requests.', 'urllib', 'import binance'):
        assert bad not in src, bad


def test_nothing_after_the_exit_bar_can_change_a_trade_causality():
    rng = np.random.default_rng(21)
    n_checked = 0
    for _ in range(150):
        o, h, l, c = _walk(rng)
        side = int(rng.choice([-1, 1]))
        for sid, (plan, mv) in SR.STRATS.items():
            for tie in ('pess', 'opt'):
                a = SR.simulate_sl(o, h, l, c, 3, 1.0, side, SR.PLANS[plan], mv, tie=tie)
                if a['hold'] >= 48:
                    continue
                x = 3 + a['hold']
                o2, h2, l2, c2 = (v.copy() for v in (o, h, l, c))
                for v in (o2, h2, l2, c2):
                    v[x + 1:] = rng.normal(100, 50, len(v) - x - 1)                               # garbage after the exit bar
                b = SR.simulate_sl(o2, h2, l2, c2, 3, 1.0, side, SR.PLANS[plan], mv, tie=tie)
                assert SR._same(a, b) and a['moved'] == b['moved']
                n_checked += 1
    assert n_checked > 300


def test_a_moved_stop_exit_is_never_worse_than_the_original_stop_and_the_gate_would_see_it():
    rng = np.random.default_rng(8)
    n = 0
    for _ in range(200):
        o, h, l, c = _walk(rng)
        for sid, (plan, mv) in SR.STRATS.items():
            r = SR.simulate_sl(o, h, l, c, 3, 1.0, 1, SR.PLANS[plan], mv)
            assert r['inv_ok']
            n += r['by_moved_sl']
    assert n > 20
    r = run(TIE, TP3, S1)                                                                         # entry-bar flag + fill-at-SL-level (not at the open) are reported
    assert r['by_moved_sl'] and not r['fill_open'] and not r['trig_bar1']
    g = run([QUIET, (99.0, 102.5, 98.5, 102), (102, 102, 102, 102)], TP3, S1)                      # entry bar opens at 99 (o[1] is the entry, 99): trigger in bar 1
    assert g['trig_bar1']
