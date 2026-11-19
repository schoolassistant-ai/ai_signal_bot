"""B3 concentration control: the three rules (pure), the study on a hand-built world, the secondary spot section, stage K and JOB_MODE=conc. No network."""
import json
import os

import numpy as np
import pytest

import conc_research as CR
import exit_research as XR
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401
from test_macro_research import _cfg, _control_of  # noqa: F401  (same synthetic-build helpers)

H = 3_600_000
A0 = (1_700_000_000_000 // H) * H


# ------------------------------------------------------------------------------------------------ the rules
def test_no_rule_is_bit_identical_to_the_t21_portfolio_on_random_signals():
    rng = np.random.default_rng(4)
    for _ in range(30):
        n = 300
        h, cid, side = rng.integers(0, 80, n), rng.integers(0, 25, n), rng.choice([-1, 1], n)
        hold, score = rng.integers(1, 48, n), rng.normal(size=n)
        base = XR.portfolio(h, cid, hold, score, side)
        assert np.array_equal(CR.portfolio_rules(h, cid, hold, score, side), base)
        assert np.array_equal(CR.portfolio_rules(h, cid, hold, score, side, max_same_hour=5, allowed=np.ones(n, bool)), base)       # a per-hour cap of 5 can never bind (the portfolio cap is 5)


def test_h1_caps_the_taken_same_direction_entries_per_hour_in_the_portfolio_order():
    # hour 10: 5 long signals (coins 0-4, scores 5..1) and 2 short (coins 5, 6); hour 11: 2 long (coins 7, 8)
    h = np.array([10] * 7 + [11] * 2)
    cid = np.array([0, 1, 2, 3, 4, 5, 6, 7, 8])
    side = np.array([1, 1, 1, 1, 1, -1, -1, 1, 1])
    score = np.array([5, 4, 3, 2, 1, 2.5, 1.5, 9, 8.0])
    hold = np.full(9, 3)
    t = CR.portfolio_rules(h, cid, hold, score, side, max_same_hour=2)
    assert t.tolist() == [True, True, False, False, False, True, True, True, False]        # hour 10: 2 longs (c0, c1) + 2 shorts; the 3rd+ longs are skipped; hour 11: ONE slot is left (4 open of 5): c7 is taken, c8 hits the portfolio cap
    t2 = CR.portfolio_rules(h, cid, np.full(9, 1), score, side, max_same_hour=2)             # hold 1: the slots are free again at hour 11
    assert t2[:7].tolist() == [True, True, False, False, False, True, True] and t2[7:].tolist() == [True, True]
    base = XR.portfolio(h, cid, hold, score, side)
    assert base.tolist() == [True, True, True, True, False, True, False, False, False]                 # without h1 the cap of 5 decides: 4 longs + 1 short in hour 10


def test_a_signal_rejected_by_the_cap_or_the_one_per_coin_rule_does_not_count_towards_h1():
    # coin 0 is open from hour 10 (hold 5); at hour 11 it signals again (rejected: one per coin), then coins 1, 2, 3 (long): h1 must still allow 2 of them
    h = np.array([10, 11, 11, 11, 11])
    cid = np.array([0, 0, 1, 2, 3])
    side = np.ones(5, int)
    score = np.array([1.0, 9.0, 3.0, 2.0, 1.0])
    t = CR.portfolio_rules(h, cid, np.full(5, 5), score, side, max_same_hour=2)
    assert t.tolist() == [True, False, True, True, False]       # hour 11: coin 0 rejected (does not count), coins 1 and 2 taken, coin 3 over the cap of 2


def test_h2_halves_the_third_and_later_same_direction_entries_of_an_hour_and_only_those():
    h = np.array([10, 10, 10, 10, 10, 11])
    cid = np.arange(6)
    side = np.array([1, 1, 1, -1, 1, 1])
    score = np.array([5, 4, 3, 9, 2, 1.0])
    w = CR.hourly_half_weights(h, cid, side, score, 2)
    assert w.tolist() == [1, 1, 0.5, 1, 0.5, 1]                 # hour 10 longs in score order: 5, 4 | 3, 2 -> halved; the short and hour 11 untouched
    assert (CR.hourly_half_weights(h, cid, side, score, 5) == 1).all()


def test_burst_flags_need_the_share_and_enough_eligible_coins_and_h3_keeps_the_best_signal_of_each_burst():
    lo = 100
    elig = np.array([20, 20, 8, 20])                                   # hours 100..103
    nside = {1: np.array([5, 4, 3, 0]), -1: np.array([0, 0, 0, 6])}     # 25 % of 20 = 5
    h = np.array([100, 100, 100, 101, 102, 103, 103])
    side = np.array([1, 1, 1, 1, 1, -1, -1])
    cid = np.array([3, 1, 2, 0, 0, 4, 5])
    score = np.array([1.0, 2.0, 2.0, 9.0, 9.0, 5.0, 6.0])
    b = CR.burst_flags(h, side, elig, nside, lo, 0.25)
    assert b.tolist() == [True, True, True, False, False, True, True]  # hour 101: 4/20 = 20 %; hour 102: only 8 eligible; hours 100 and 103 are bursts
    a = CR.best_of_burst(h, cid, side, score, b)
    assert a.tolist() == [False, True, False, True, True, False, True]  # hour 100 long: scores 1, 2, 2 -> the tie goes to the LOWEST coin id (1); hour 103 short: 6 beats 5; non-bursts untouched


# ------------------------------------------------------------------------------------------------ the study on a hand-built world
def coin_array(n, seed, drift):
    rng = np.random.default_rng(seed)
    t = A0 + np.arange(n) * H
    c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) * 1.002
    lo = np.minimum(o, c) * 0.998
    return np.column_stack([t, o, hi, lo, c, np.ones(n), np.ones(n) * 1e7, np.zeros(n)])


def conc_world(n_coins=12, hours=400):
    arrays = {i: coin_array(hours + 120, i, 0.0003 * (-1) ** i) for i in range(n_coins)}
    rng = np.random.default_rng(9)
    h, cid, side, score = [], [], [], []
    for hh in range(60, 60 + hours - 60, 3):
        k = int(rng.integers(0, n_coins // 2 + 1))
        sd = int(rng.choice([-1, 1]))
        for c in rng.choice(n_coins, k, replace=False):
            h.append(hh), cid.append(int(c)), side.append(sd), score.append(float(rng.random()))
    sig = dict(h=np.array(h), cid=np.array(cid), side=np.array(side), score=np.array(score))
    lo = 60
    n = hours
    elig = np.full(n, n_coins)
    nl = np.bincount(sig['h'][sig['side'] == 1] - lo, minlength=n)
    ns = np.bincount(sig['h'][sig['side'] == -1] - lo, minlength=n)
    table = dict(n_eligible=elig, n_long=nl, n_short=ns)
    return sig, table, lo, (lambda c: arrays.get(int(c))), arrays


def test_the_study_on_a_hand_built_world_runs_every_gate_and_every_rule_is_consistent(monkeypatch):
    sig, table, lo, loader, _ = conc_world()
    out, text = CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=None)
    assert out['integrity']['i3_bad'] == 0 and 'INTEGRITY 3' in text and 'SKIPPED (tests only)' in text and 'Holm over ALL 6' in text
    for p in ('CURRENT', 'TP1'):
        b = out['baselines'][p]
        assert b['n'] > 0 and set(b['rows']) == {'h1', 'h2', 'h3'}
        assert b['rows']['h2']['n'] == b['n'] and b['rows']['h2']['diff'] == 0.0                         # half size: the same trades, mean R unchanged
        assert b['rows']['h1']['n'] <= b['n'] + 3 and b['rows']['h3']['n'] <= b['rows']['h1']['n'] + b['n']
        for r in b['rows'].values():
            assert r['verdict'] in ('underpowered: no verdict', 'no evidence', 'RISK REDUCTION, adds value over c2', 'RISK REDUCTION, no added value over c2: c2 stays')
    assert out['burst_hours'] > 0 and out['x'] == 0.25 and out['n_hour'] == 2


def test_h3_takes_far_fewer_trades_when_most_signals_sit_in_burst_hours():
    sig, table, lo, loader, _ = conc_world()
    out, _ = CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=None)
    b = out['baselines']['TP1']['rows']
    assert b['h3']['n'] < out['baselines']['TP1']['n']                                                  # a burst keeps only its best signal


def test_the_power_gate_and_the_verdict_logic(monkeypatch):
    sig, table, lo, loader, _ = conc_world()
    out, _ = CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=None)
    assert all(r['verdict'] == 'underpowered: no verdict' or r['power_n'] >= CR.MIN_AFFECTED for p in out['baselines'].values() for r in p['rows'].values())
    monkeypatch.setattr(CR, 'MIN_AFFECTED', 1)
    out2, text = CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=None)
    for p in out2['baselines'].values():
        for r in p['rows'].values():
            assert r['verdict'] != 'underpowered: no verdict'
            if r['verdict'].startswith('RISK REDUCTION'):
                assert all(r['crit'])                                                                # the verdict needs every c-criterion
            if 'adds value' in r['verdict']:
                assert r['adds_over_c2']


def test_the_regression_gate_stops_a_world_that_does_not_reproduce_t21():
    sig, table, lo, loader, _ = conc_world()
    with pytest.raises(XR.StudyStop, match='2c'):
        CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=CR.T21_REF)
    assert CR.T21_REF['CURRENT'] == dict(n=2081, mean=0.118, mtm=-0.142, mtm_c2=-0.087) and CR.T21_REF['TP1']['mtm_c2'] == -0.069


# ------------------------------------------------------------------------------------------------ the secondary (report only)
def test_the_secondary_spot_section_rows_risks_and_the_stop_flag(monkeypatch):
    sig, table, lo, loader, arrays = conc_world()
    spot_arrays = {c: a[:, :7] for c, a in arrays.items()}
    res, text = CR.secondary_spot(sig, table['n_eligible'], {1: table['n_long'], -1: table['n_short']}, lo, spot_arrays, [f'C{i}' for i in range(12)], A0, 340, log=lambda *a: None)
    assert set(res['rows']) == {'live setup (c2 on)', '+ h1 (max 2 per hour)', '+ h2 (half beyond 2 per hour)', '+ h3 (burst hour: top-1)'}
    for row in res['rows'].values():
        assert set(row['by_risk']) == {'0.25%', '1%'} and row['by_risk']['1%']['maxdd_realised_pct'] <= row['by_risk']['0.25%']['maxdd_realised_pct'] + 1e-9
    assert res['rows']['+ h2 (half beyond 2 per hour)']['n'] == res['rows']['live setup (c2 on)']['n'] and res['rows']['+ h2 (half beyond 2 per hour)']['half_sized'] >= res['rows']['live setup (c2 on)']['half_sized']
    assert 'SECONDARY (report only, no verdict)' in text and "15 % stop" in text and 'c2 ON' in text
    monkeypatch.setattr(CR, 'apply_risk_row', lambda *a, **k: dict(return_pct=-5.0, maxdd_realised_pct=-18.0, maxdd_mtm_pct=-20.0))
    _, text2 = CR.secondary_spot(sig, table['n_eligible'], {1: table['n_long'], -1: table['n_short']}, lo, spot_arrays, [f'C{i}' for i in range(12)], A0, 340, log=lambda *a: None)
    assert 'DEEPER than the stop' in text2


# ------------------------------------------------------------------------------------------------ stage K + the job mode
def test_stage_k_runs_end_to_end_stops_on_a_wrong_control_or_baseline_and_a_failing_secondary_never_stops_it(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_K(cfg)
    assert not os.path.exists(T.P(cfg, 'conc_report.txt'))
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    with pytest.raises(RuntimeError, match='integrity check 4 failed'):
        T.stage_K(cfg)                                                                          # the synthetic build does not reproduce the sigdump numbers (17472 hours, 9.9 %)
    assert not os.path.exists(T.P(cfg, 'conc_report.txt'))
    hours = int(__import__('re').search(r"the sigdump table reproduces the dump: (\d+) hours", capsys.readouterr().out).group(1))
    monkeypatch.setattr(CR, 'DUMP_HOURS', hours)
    monkeypatch.setattr(CR, 'DUMP_SHARE_GT25', None)                                                 # a 6-coin synthetic build has no hour with >= 10 eligible coins
    with pytest.raises(XR.StudyStop, match='2c'):
        T.stage_K(cfg)                                                                          # the baselines / c2 are checked against RESULTS_T2_1
    monkeypatch.setattr(CR, 'T21_REF', None)
    monkeypatch.setattr(T, '_spot_secondary', lambda CR_: (None, 'SECONDARY (report only) NOT AVAILABLE: RuntimeError: no spot data on this machine'))
    capsys.readouterr()
    r = T.stage_K(cfg)
    out = capsys.readouterr().out
    for need in ('INTEGRITY 2 (control)', 'INTEGRITY 4 (the sigdump table reproduces', 'INTEGRITY 4b', 'INTEGRITY 2b', 'INTEGRITY 1 (label plan)', 'INTEGRITY 3 (empty rule', 'B3 CONCENTRATION STUDY', 'SECONDARY (report only) NOT AVAILABLE'):
        assert need in out, need
    assert '-> FAILED' not in out
    rep = open(T.P(cfg, 'conc_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 2') and '== baseline CURRENT' in rep and rep.rstrip().endswith('on this machine')
    js = json.load(open(T.P(cfg, 'conc_results.json')))
    assert js['n_signals'] > 0 and js['x'] == 0.25 and 'secondary_spot' not in js
    assert r['signals'] > 0 and T.STAGE_NAMES['K'] == 'conc' and T.STAGES[-1] == 'F'


def test_job_mode_conc_is_a_one_way_switch_and_needs_a_finished_build(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(T, 'run_conc', lambda wd=None: calls.append('conc') or 0)
    monkeypatch.setattr(T, 'run_sigdump', lambda wd=None: calls.append('sigdump') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    for mode in ('conc', 'sigdump'):
        monkeypatch.setenv('JOB_MODE', mode)
        assert T.main(['--mode', 'full']) == 0
    assert calls == ['conc', 'sigdump']
    monkeypatch.setenv('JOB_MODE', 'conc2')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.undo()
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_conc(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_conc(str(tmp_path)) == 2 and 'CONC NOT RUN' in capsys.readouterr().out


def test_the_module_has_no_bot_network_or_order_code():
    src = open(CR.__file__, encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'import requests', 'urllib', 'new_order'):
        assert bad not in src, bad


# ------------------------------------------------------------------------------------------------ review additions
def test_the_burst_count_follows_the_rule_and_differs_from_the_dumps_more_than_only_at_exactly_25_percent():
    import signal_dump as S
    table = dict(n_eligible=np.array([20, 20, 20, 8, 20]), n_long=np.array([5, 6, 4, 8, 0]), n_short=np.array([0, 0, 0, 0, 5]), hour=np.arange(5), n_eligible_=None)
    assert CR.burst_hour_count(table, 0.25) == 3                       # 5/20 (exactly 25 %), 6/20, short 5/20; the 8-coin hour is excluded (< 10 eligible)
    ok = table['n_eligible'] >= 10
    strictly_more = ((np.maximum(table['n_long'], table['n_short']) / np.maximum(table['n_eligible'], 1)) > 0.25)[ok].sum()
    assert strictly_more == 1                                           # the dump counts only "MORE than 25 %": hour 2 (6/20); the two exact-25 % hours are the difference


def test_h3_with_an_empty_trigger_set_and_the_no_substitute_behaviour():
    lo = 0
    h = np.array([5, 5, 5, 6])
    cid = np.array([0, 1, 2, 3])
    side = np.ones(4, int)
    score = np.array([3.0, 2.0, 1.0, 1.0])
    elig = np.full(10, 12)
    nside = {1: np.array([0, 0, 0, 0, 0, 3, 1, 0, 0, 0]), -1: np.zeros(10, int)}
    none = CR.burst_flags(h, side, elig, nside, lo, x=np.inf)
    assert not none.any() and CR.best_of_burst(h, cid, side, score, none).all()
    assert np.array_equal(CR.portfolio_rules(h, cid, np.full(4, 3), score, side, allowed=CR.best_of_burst(h, cid, side, score, none)), XR.portfolio(h, cid, np.full(4, 3), score, side))
    # a REAL burst (3 of 12 = 25 %) at hour 5: only coin 0 (best) is allowed - if coin 0 is already open the side takes NOTHING that hour (no substitute)
    b = CR.burst_flags(h, side, elig, nside, lo, x=0.25)
    assert b.tolist() == [True, True, True, False]
    h2 = np.concatenate([[4], h]); cid2 = np.concatenate([[0], cid]); side2 = np.ones(5, int); score2 = np.concatenate([[0.1], score]); hold2 = np.array([9, 3, 3, 3, 3])
    b2 = np.concatenate([[False], b])
    t = CR.portfolio_rules(h2, cid2, hold2, score2, side2, allowed=CR.best_of_burst(h2, cid2, side2, score2, b2))
    assert t.tolist() == [True, False, False, False, True]              # coin 0 opened at hour 4 and still open: its hour-5 signal is rejected, coins 1 and 2 were never allowed; hour 6 (not a burst) is untouched


def test_earlier_hours_do_not_depend_on_later_batches_or_later_outcomes():
    rng = np.random.default_rng(2)
    n = 200
    h, cid, side = np.sort(rng.integers(0, 60, n)), rng.integers(0, 15, n), rng.choice([-1, 1], n)
    hold, score = rng.integers(1, 20, n), rng.normal(size=n)
    elig = np.full(80, 15)
    nl, ns = np.bincount(h[side == 1], minlength=80), np.bincount(h[side == -1], minlength=80)
    flags = CR.burst_flags(h, side, elig, {1: nl, -1: ns}, 0, 0.25)
    t = CR.portfolio_rules(h, cid, hold, score, side, max_same_hour=2, allowed=CR.best_of_burst(h, cid, side, score, flags))
    cut = 30
    # (a) append a later batch: the flags / allowed / taken of the earlier hours are identical
    h2, cid2, side2 = np.r_[h, np.full(8, 70)], np.r_[cid, np.arange(8)], np.r_[side, np.ones(8, int)]
    hold2, score2 = np.r_[hold, np.full(8, 5)], np.r_[score, np.arange(8) / 10.0]
    nl2, ns2 = np.bincount(h2[side2 == 1], minlength=80), np.bincount(h2[side2 == -1], minlength=80)
    flags2 = CR.burst_flags(h2, side2, elig, {1: nl2, -1: ns2}, 0, 0.25)
    t2 = CR.portfolio_rules(h2, cid2, hold2, score2, side2, max_same_hour=2, allowed=CR.best_of_burst(h2, cid2, side2, score2, flags2))
    e = h < cut
    assert np.array_equal(flags2[:n][e], flags[e]) and np.array_equal(t2[:n][e], t[e])
    # (b) scramble the holds and scores of every LATER signal: the earlier decisions do not move
    hold3, score3 = hold.copy(), score.copy()
    hold3[~e] = rng.integers(1, 48, (~e).sum())
    score3[~e] = rng.normal(size=(~e).sum())
    t3 = CR.portfolio_rules(h, cid, hold3, score3, side, max_same_hour=2, allowed=CR.best_of_burst(h, cid, side, score3, flags))
    assert np.array_equal(t3[e], t[e])


def test_a_trade_halved_by_c2_and_by_h2_has_weight_one_half_not_a_quarter_and_the_json_has_real_booleans():
    assert CR.combined_weight(np.array([0.5, 0.5, 1.0, 1.0]), np.array([0.5, 1.0, 0.5, 1.0])).tolist() == [0.5, 0.5, 0.5, 1.0]
    sig, table, lo, loader, _ = conc_world()
    out, _ = CR.run_conc_study(sig, table, lo, loader, A0, 340, log=lambda *a: None, regression=None)
    json.dumps(out)                                                                                   # no numpy booleans left in the results (they would have become the strings "True"/"False")
    assert all(isinstance(c, bool) for p in out['baselines'].values() for r in p['rows'].values() for c in r['crit'])
