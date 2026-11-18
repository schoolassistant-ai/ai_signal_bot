"""B2 macro-events research: the event file gate (sha256/counts/times), the window arithmetic (DST), the causal rho, the four rules on a hand-built world, the empty-event identity,
stage I and JOB_MODE=macro. No network."""
import csv
import json
import os
import shutil

import numpy as np
import pytest

import exit_research as XR
import macro_research as MR
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401

H = MR.HOUR_MS
A0 = (1_700_000_000_000 // H) * H


# ------------------------------------------------------------------------------------------------ the event file
def test_the_frozen_event_file_passes_every_check_and_the_counts_are_the_documented_ones():
    ev = MR.load_events()
    assert ev['n'] == 121 and 'sha256 3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b OK' in ev['lines'][0]
    assert np.all(np.diff(ev['t_ms']) > 0)
    ms = lambda s: int(np.datetime64(s, 'ms').astype('int64'))                      # noqa: E731
    t = set(ev['t_ms'].tolist())
    assert ms('2024-03-08T13:30') in t and ms('2024-03-12T12:30') in t                  # NFP before / CPI after the 2024-03-10 US DST change: 13:30 -> 12:30 UTC
    assert ms('2024-03-20T18:00') in t and ms('2023-02-01T19:00') in t                  # FOMC 14:00 ET: 18:00 UTC in summer, 19:00 in winter
    assert ms('2025-08-22T14:00') not in t                                              # the notation vote is study=0, never read
    assert ms('2025-10-24T12:30') in t and ms('2025-11-20T13:30') in t and ms('2025-12-16T13:30') in t and ms('2025-12-18T13:30') in t     # the 2025 lapse rows, actual dates


def test_a_changed_file_is_refused_but_crlf_line_endings_are_not_a_change(tmp_path):
    raw = open(MR.CSV_PATH, 'rb').read().replace(b'\r\n', b'\n')
    crlf = tmp_path / 'crlf.csv'
    crlf.write_bytes(raw.replace(b'\n', b'\r\n'))
    assert MR.load_events(str(crlf))['n'] == 121
    bad = tmp_path / 'bad.csv'
    bad.write_bytes(raw.replace(b'2024-03-08,13:30', b'2024-03-08,13:31', 1))
    with pytest.raises(ValueError, match='sha256'):
        MR.load_events(str(bad))


def _csv(tmp_path, rows):
    p = tmp_path / 'ev.csv'
    with open(p, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['date', 'time_utc', 'type', 'source_url', 'note', 'study'])
        w.writerows(rows)
    return str(p)


def test_the_file_checks_times_order_urls_counts_and_ignores_study_zero_rows(tmp_path):
    ok = [('2024-03-08', '13:30', 'NFP', 'https://x/a', '', '1'), ('2024-03-12', '12:30', 'CPI', 'https://x/b', '', '1'), ('2025-08-22', '14:00', 'FOMC', 'https://x/c', 'vote', '0')]
    ev = MR.load_events(_csv(tmp_path, ok), sha256=None, counts={('2024', 'NFP'): 1, ('2024', 'CPI'): 1})
    assert ev['n'] == 2 and ev['typ'].tolist() == [2, 1]                                  # the study=0 row (even at an odd time) is not read
    with pytest.raises(ValueError, match='allowed release time'):
        MR.load_events(_csv(tmp_path, [('2024-03-08', '14:00', 'NFP', 'https://x/a', '', '1')]), sha256=None, counts=None)
    with pytest.raises(ValueError, match='strictly after'):
        MR.load_events(_csv(tmp_path, [ok[1], ok[0]]), sha256=None, counts=None)
    with pytest.raises(ValueError, match='source URL'):
        MR.load_events(_csv(tmp_path, [('2024-03-08', '13:30', 'NFP', '', '', '1')]), sha256=None, counts=None)
    with pytest.raises(ValueError, match='counts'):
        MR.load_events(_csv(tmp_path, ok), sha256=None, counts={('2024', 'NFP'): 2})
    with pytest.raises(ValueError, match='header'):
        p = tmp_path / 'h.csv'
        p.write_text('a,b\n1,2\n')
        MR.load_events(str(p), sha256=None, counts=None)


# ------------------------------------------------------------------------------------------------ windows
def test_window_boundaries_are_inclusive_and_events_are_found_on_either_side():
    T_ = np.array([100 * H + 30 * 60_000, 200 * H], dtype=np.int64)
    te = np.array([T_[0] - 2 * H - 1, T_[0] - 2 * H, T_[0], T_[0] + 3 * H, T_[0] + 3 * H + 1, T_[1] - 12 * H, T_[1] - 12 * H - 1], dtype=np.int64)
    m, idx = MR.in_window(te, T_, 2, 3)
    assert m.tolist() == [False, True, True, True, False, False, False] and idx[1] == 0
    m, idx = MR.in_window(te, T_, 12, 3)
    assert m.tolist() == [True, True, True, True, False, True, False] and idx[5] == 1
    assert not MR.in_window(te, np.zeros(0, np.int64), 2, 3)[0].any()


# ------------------------------------------------------------------------------------------------ a hand-built world
def _coin(n=620, flat=True, seed=0, wide=()):
    """Flat price ~100 with a tiny range (ATR ~0.1, 1R = 0.2, TP1 at 100.2) and WIDE bars (range 1.2 = 6R) at the bar indexes in `wide`."""
    rng = np.random.default_rng(seed)
    t = A0 + np.arange(n) * H
    c = 100 + rng.uniform(-0.03, 0.03, n)
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) + 0.03
    lo = np.minimum(o, c) - 0.03
    for k in wide:
        hi[k], lo[k] = 100.6, 99.4
    a = np.column_stack([t, o, hi, lo, c, np.ones(n), np.ones(n) * 1e6, np.zeros(n)])
    return a


EVENT_BARS = [60 + 40 * j for j in range(9)]                                           # 9 CPI releases at xx:30 of bar 60, 100, ..., 380
EVENTS = dict(t_ms=np.array([A0 + b * H + 30 * 60_000 for b in EVENT_BARS], dtype=np.int64), typ=np.ones(9, dtype=np.int64), n=9)


def _world():
    coins = {i: _coin(wide=EVENT_BARS, seed=i) for i in range(3)}
    # coin 0: signal at bar 290 (entry bar 291, open at the event of bar 300 = the 7th CPI, the first with 6 prior ones); coin 1: bar 298 (entry 299, inside [T-2h, T+3h] of bar 300);
    # coin 2: bar 80 (entry 81: outside every window)
    sig = dict(h=np.array([290, 298, 80]), cid=np.array([0, 1, 2]), side=np.array([1, 1, 1]), score=np.array([1.0, 0.9, 0.8]))
    return coins, sig


def _run_study(events, coins=None, sig=None, **kw):
    w_coins, w_sig = _world()
    coins = coins or w_coins
    return MR.run_macro_study(sig or w_sig, lambda c: coins.get(int(c)), coins[0], events, A0, 600, log=lambda *a: None, regression=None, **kw)


def _ctx(a):
    import features as F
    o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
    return dict(a=a, o=o, h=hi, l=lo, c=cl, atr=F.rma(F.tr(hi, lo, cl), 14))


def test_rho_uses_only_prior_same_type_events_needs_six_and_never_the_events_own_bar():
    a = _coin(wide=EVENT_BARS)
    B = (EVENTS['t_ms'] // H) * H
    ratio, nprev, rho = MR.event_ratios(_ctx(a), B, EVENTS['typ'])
    assert nprev.tolist() == list(range(9)) and np.isnan(rho[:6]).all() and np.isfinite(rho[6:]).all() and (rho[6:] >= MR.RHO_MIN).all()
    # causality 1: garbage in every bar after the 7th event leaves rho of events 0..6 unchanged
    b = a.copy()
    b[301:, 1:5] = 55.0
    r2 = MR.event_ratios(_ctx(b), B, EVENTS['typ'])[2]
    assert np.array_equal(np.isnan(rho[:7]), np.isnan(r2[:7])) and np.allclose(rho[6], r2[6])
    # causality 2: changing the event bar of event 6 itself changes ratio[6] but NOT rho[6] (only earlier events enter it); it does change the later rho
    c = a.copy()
    c[EVENT_BARS[6], 2], c[EVENT_BARS[6], 3] = 130.0, 70.0
    r3 = MR.event_ratios(_ctx(c), B, EVENTS['typ'])
    assert r3[0][6] != ratio[6] and r3[2][6] == rho[6] and r3[2][8] != rho[8]
    # a different type does not feed this type's history
    mixed = np.array([0, 1] * 4 + [1])
    assert MR.event_ratios(_ctx(a), B, mixed)[1].max() < MR.MIN_HIST
    assert np.isnan(MR.event_ratios(_ctx(a), B, mixed)[2]).all()                          # at most 5 prior of each type: never applied
    # an event on a gap-filled bar gives no ratio
    f = a.copy()
    f[EVENT_BARS[2], 7] = 1.0
    assert np.isnan(MR.event_ratios(_ctx(f), B, EVENTS['typ'])[0][2])


def test_the_four_rules_on_a_hand_built_world():
    out, text = _run_study(EVENTS)
    for p in ('CURRENT', 'TP1'):
        rows = out['baselines'][p]['rows']
        assert out['baselines'][p]['n'] == 3
        assert rows['e1a']['n_aff'] == 1                                                  # only the coin-1 entry (t_e = bar 299) lies in [T-2h, T+3h] of the bar-300 event
        assert rows['e1b']['n_aff'] == 2 and rows['e3']['n_aff'] == 2                     # coin 0 (entry 291) is in the wide window too; coin 2 (entry 81) is not
        assert rows['e1a']['own_n'] == 2 and rows['e1b']['own_n'] == 1                    # skipped signals do not exist in the own-portfolio
        assert rows['e3']['own_n'] == 3 and rows['e3']['own_mean'] == pytest.approx(out['baselines'][p]['mean'])    # half size: same trades, same mean R
        assert rows['e2']['n_aff'] == 2 and rows['e2']['no_hist'] == 1                    # coins 0 and 1 are both open at the 7th event bar (coin 1 entered the bar before it) and flattened at its open; coin 2 lives through event #2 (no 6 prior CPIs): 'no history'
        for r in MR.RULES:
            assert rows[r]['verdict'] == 'underpowered: no verdict'                       # < 40 affected trades
    assert 'INTEGRITY 3b' in text and '-> OK' in text and 'D1 (descriptive' in text and 'D2 (descriptive' in text and 'Holm over ALL 8' in text
    assert 'SKIPPED (tests only)' in text


def test_e2_closes_at_the_open_of_the_event_bar_with_the_extra_taker_side_and_matches_the_simulator():
    coins, sig = _world()
    ctx = _ctx(coins[0])
    i = 290
    base = XR.simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], 1, XR.PLANS['TP1'])
    assert base['hold'] == 10 and base['R'] < -1.0                                      # without the rule the wide event bar (low 99.4) stops the trade out (SL first, label rule)
    m = (A0 + EVENT_BARS[6] * H - (A0 + (i + 1) * H)) // H
    assert m == 9
    r = XR.simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], 1, XR.PLANS['TP1'], rule=lambda k: k == m)
    assert r['fired'] and r['hold'] == 9 and r['ehold'] == 10 and r['R'] > base['R']
    ctx1 = _ctx(coins[1])
    base1 = XR.simulate(ctx1['o'], ctx1['h'], ctx1['l'], ctx1['c'], 298, ctx1['atr'][298], 1, XR.PLANS['TP1'])
    r1 = XR.simulate(ctx1['o'], ctx1['h'], ctx1['l'], ctx1['c'], 298, ctx1['atr'][298], 1, XR.PLANS['TP1'], rule=lambda k: k == 1)       # coin 1: entry bar 299, decision at its close
    out, _ = _run_study(EVENTS)
    row = out['baselines']['TP1']['rows']['e2']
    assert row['n_aff'] == 2 and row['d'] == pytest.approx(((r['R'] - base['R']) + (r1['R'] - base1['R'])) / 2)     # the study's paired d is exactly the simulator's difference


def test_an_empty_event_list_leaves_every_rule_identical_to_its_baseline():
    out, text = _run_study(MR.empty_events())
    assert out['integrity']['i3b_bad'] == 0
    for p in ('CURRENT', 'TP1'):
        base = out['baselines'][p]
        for r in MR.RULES:
            row = base['rows'][r]
            assert row['n_aff'] == 0 and row['own_n'] == base['n'] and row['own_mean'] == base['mean'] and row['mtm'] == base['mtm'] and row['diff_mean'] == 0.0
            assert row['verdict'] == 'underpowered: no verdict'


def test_the_verdict_logic_needs_both_the_affected_test_and_the_portfolio_gate(monkeypatch):
    """Force enough power (MIN_AFFECTED=1) on the hand-built world: e1 skips a profitable trade -> d = -R < 0 -> never an improvement; the verdict cannot be IMPROVEMENT/RISK REDUCTION
    unless (a) and (b) both hold."""
    monkeypatch.setattr(MR, 'MIN_AFFECTED', 1)
    out, _ = _run_study(EVENTS)
    for p in ('CURRENT', 'TP1'):
        for r in MR.RULES:
            row = out['baselines'][p]['rows'][r]
            if row['verdict'] in ('IMPROVEMENT', 'RISK REDUCTION'):
                assert row['a_ok'] and row['b_ok']
            if r in ('e1a', 'e1b', 'e3') and out['baselines'][p]['rows'][r]['d'] < 0:
                assert row['verdict'] == 'no evidence'


# ------------------------------------------------------------------------------------------------ stage I + the job mode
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


def test_stage_i_reads_and_checks_the_event_file_before_any_heavy_work(job, monkeypatch):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')

    def boom(*a, **k):
        raise ValueError('macro_events.csv sha256 differs')
    monkeypatch.setattr(MR, 'load_events', boom)
    monkeypatch.setattr(T, 'run_walk_forward', lambda *a, **k: pytest.fail('the walk-forward started before the event file was checked'))
    with pytest.raises(ValueError, match='sha256'):
        T.stage_I(cfg)
    assert not os.path.exists(T.P(cfg, 'macro_report.txt'))


def test_stage_i_stops_on_a_build_that_does_not_reproduce_the_control_then_runs_end_to_end(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_I(cfg)
    assert not os.path.exists(T.P(cfg, 'macro_report.txt'))
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    with pytest.raises(XR.StudyStop, match='3 failed'):
        T.stage_I(cfg)                                                                       # not the T2.1 build: the baselines do not match RESULTS_T2_1
    orig = MR.run_macro_study
    monkeypatch.setattr(MR, 'run_macro_study', lambda *a, **k: orig(*a, regression=None, **k))
    capsys.readouterr()
    r = T.stage_I(cfg)
    txt = capsys.readouterr().out
    for need in ('INTEGRITY 4 (event file)', 'INTEGRITY 2 (control)', 'INTEGRITY 2b', 'INTEGRITY 1 (label plan)', 'INTEGRITY 3b', 'B2 MACRO-EVENTS STUDY', 'D1 (descriptive', 'Holm over ALL 8'):
        assert need in txt, need
    assert '-> FAILED' not in txt
    rep = open(T.P(cfg, 'macro_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 4') and '== baseline CURRENT' in rep and '== baseline TP1' in rep
    js = json.load(open(T.P(cfg, 'macro_results.json')))
    assert js['n_signals'] > 0 and js['integrity']['i3b_bad'] == 0 and js['integrity']['events'] == 121
    assert r['signals'] > 0 and T.STAGE_NAMES['I'] == 'macro' and T.STAGES[-1] == 'F'


def test_job_mode_macro_is_a_one_way_switch_and_the_other_modes_are_untouched(monkeypatch):
    calls = []
    for nm in ('macro', 'slmgmt', 'exits'):
        monkeypatch.setattr(T, 'run_' + nm, (lambda n: lambda wd=None: calls.append(n) or 0)(nm))
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    for mode in ('macro', 'slmgmt', 'exits'):
        monkeypatch.setenv('JOB_MODE', mode)
        assert T.main(['--mode', 'full']) == 0                                                 # the pinned start command cannot start a rebuild
    assert calls == ['macro', 'slmgmt', 'exits']
    monkeypatch.setenv('JOB_MODE', 'macros')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])


def test_run_macro_needs_job_enabled_and_a_finished_build_and_leaves_the_build_untouched(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_macro(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_macro(str(tmp_path)) == 2 and 'MACRO NOT RUN' in capsys.readouterr().out
    (tmp_path / 'cfg.json').write_text(json.dumps(dict(workdir=str(tmp_path), max_rss_mb=0, threads=3)))
    (tmp_path / 'stage_F.json').write_text(json.dumps(dict(ok=True)))
    (tmp_path / 'macro_report.txt').write_text('old')
    before = {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    monkeypatch.setenv('NUM_THREADS', '9')

    class R:
        returncode = 1
    seen = {}
    monkeypatch.setattr(T.subprocess, 'run', lambda cmd, **k: seen.setdefault('cmd', cmd) and R())
    monkeypatch.setattr(T, 'report_stage_failure', lambda *a, **k: None)
    assert T.run_macro(str(tmp_path)) == 1
    after = {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert {k for k in set(before) | set(after) if before.get(k) != after.get(k)} == {'macro_report.txt', 'cfg_macro.json', 'stage_I.stderr'}
    assert json.load(open(tmp_path / 'cfg_macro.json'))['threads'] == 3 and seen['cmd'][-4:-2] == ['--stage', 'I']


def test_the_research_module_imports_nothing_from_the_bot_and_makes_no_network_call():
    src = open(os.path.join(os.path.dirname(T.__file__), 'macro_research.py'), encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'new_order', 'requests', 'urllib', 'import binance', 'socket', 'http'):
        assert bad not in src.replace('https://', ''), bad


def test_stage_i_refuses_a_build_whose_data_runs_past_the_event_file(job, monkeypatch):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    monkeypatch.setattr(MR, 'COVERED_UNTIL_MS', 1)                                          # every build is "past the file"
    with pytest.raises(RuntimeError, match='runs past the event file'):
        T.stage_I(cfg)
    assert not os.path.exists(T.P(cfg, 'macro_report.txt'))


def test_the_report_carries_the_review_additions_and_gate_3c():
    out, text = _run_study(EVENTS)
    assert 'INTEGRITY 3c' in text and '0 differences -> OK' in text and out['integrity']['i3c_bad'] == 0 and out['integrity']['i3c_checked'] > 0
    assert 'e2 flattened with < 3 h of exposure' in text and 'unaffected baseline trades n' in text and 'affected by type of the entry-window event' in text
