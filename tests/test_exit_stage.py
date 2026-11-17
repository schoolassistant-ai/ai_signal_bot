"""T2.0/T2.1 stage G + JOB_MODE=exits: the control/label integrity gates, the end-to-end run on the synthetic job, the one-way mode switch. No network."""
import json
import os

import numpy as np
import pytest

import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401  (fixtures/helpers shared with the T1.1 suite)


def _cfg(job):
    cfg, _ = job
    return dict(cfg, wf_min_train_days=20, wf_test_days=10, max_rss_mb=0)


def _control_of(cfg):
    """The synthetic build's own walk-forward control numbers (what T1.1d is for the real build)."""
    uni = json.load(open(T.P(cfg, 'universe.json')))
    D = T.load_all_shards(cfg, uni)
    folds = W.make_folds(T.WARMUP_DAYS * 24, int(D['hidx'].max()) + 1, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    tr, _ = T.run_walk_forward(D, folds, T.WARMUP_DAYS * 24, dict(T.PARAMS, num_threads=1), T.ROUNDS, log=lambda *a: None)
    r = W.evaluate(tr, uni['grid_start_ms'], folds[-1][1] - folds[0][0])[W.TIERS[0]]
    return dict(n=r['taken']['n'], mean=r['taken']['mean'], maxdd=r['maxdd'])


def test_the_control_integrity_gate_stops_a_build_that_does_not_reproduce_t11d(job):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_G(cfg)                                                                           # the synthetic build is not the T1.1d build
    assert not os.path.exists(T.P(cfg, 'exits_report.txt'))


def test_stage_g_runs_end_to_end_when_the_control_matches(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    ctl = _control_of(cfg)
    assert ctl['n'] > 0
    monkeypatch.setattr(W, 'T11D_CONTROL', ctl)
    r = T.stage_G(cfg)
    txt = capsys.readouterr().out
    assert 'INTEGRITY 2 (control)' in txt and '-> OK' in txt and 'INTEGRITY 2b (portfolio code)' in txt and 'INTEGRITY 1 (label plan)' in txt and 'EXIT RULES STUDY' in txt
    rep = open(T.P(cfg, 'exits_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 2') and 'T2.0' in rep
    assert json.load(open(T.P(cfg, 'exits_results.json')))['n_signals'] > 0
    assert r['signals'] > 0 and os.path.exists(r['report'])
    assert 'G' in T.STAGE_FUNCS and T.STAGE_NAMES['G'] == 'exits' and T.STAGES[-1] == 'F'      # a normal run (A..F) never includes it


def test_the_walk_forward_signals_are_unchanged_by_keeping_the_predictions(job):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    uni = json.load(open(T.P(cfg, 'universe.json')))
    D = T.load_all_shards(cfg, uni)
    folds = W.make_folds(T.WARMUP_DAYS * 24, int(D['hidx'].max()) + 1, 20 * 24, 10 * 24)
    params = dict(T.PARAMS, num_threads=1)
    a, _ = T.run_walk_forward(D, folds, T.WARMUP_DAYS * 24, params, T.ROUNDS, log=lambda *x: None)
    keep = {k: np.full(len(D['hidx']), np.nan, np.float32) for k in ('pL', 'pS', 'thrL', 'thrS')}
    b, _ = T.run_walk_forward(D, folds, T.WARMUP_DAYS * 24, params, T.ROUNDS, log=lambda *x: None, keep=keep)
    for k in a:
        assert np.array_equal(a[k], b[k])
    assert np.isfinite(keep['pL']).any() and np.isfinite(keep['thrS']).any()


# ---------------------------------------------------------------- the job mode
def test_job_mode_exits_is_a_one_way_switch_and_unknown_values_are_refused(monkeypatch):
    calls = []
    monkeypatch.setattr(T, 'run_exits', lambda wd=None: calls.append('exits') or 0)
    monkeypatch.setattr(T, 'run_pack', lambda wd=None: calls.append('pack') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    monkeypatch.setenv('JOB_MODE', 'exits')
    assert T.main(['--mode', 'full']) == 0 and calls == ['exits']                                # the pinned start command cannot start a rebuild
    monkeypatch.setenv('JOB_MODE', 'exit')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.setenv('JOB_MODE', 'full')
    monkeypatch.setenv('JOB_ENABLED', 'true')
    T.main(['--mode', 'exits'])
    assert calls == ['exits', 'exits']


def test_run_exits_needs_job_enabled_and_a_finished_build(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_exits(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_exits(str(tmp_path)) == 2
    assert 'EXITS NOT RUN' in capsys.readouterr().out
    (tmp_path / 'cfg.json').write_text(json.dumps(dict(workdir=str(tmp_path), max_rss_mb=0, threads=1)))
    (tmp_path / 'stage_F.json').write_text(json.dumps(dict(ok=False)))
    assert T.run_exits(str(tmp_path)) == 2                                                       # stage F not ok: the build is unfinished


def test_the_research_module_imports_nothing_from_the_bot_and_touches_no_order_path():
    src = open(os.path.join(os.path.dirname(T.__file__), 'exit_research.py'), encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'new_order', 'requests.', 'urllib'):
        assert bad not in src, bad


def test_a_failing_stage_g_leaves_the_finished_build_untouched(monkeypatch, tmp_path, capsys):
    wd = tmp_path
    (wd / 'cfg.json').write_text(json.dumps(dict(workdir=str(wd), max_rss_mb=0, threads=3)))
    (wd / 'stage_F.json').write_text(json.dumps(dict(ok=True)))
    (wd / 'shards').mkdir()
    (wd / 'shards' / 'AAAUSDT.full.npz').write_bytes(b'x')
    (wd / 'exits_report.txt').write_text('old')                                                   # a previous run's output is removed ...
    before = {p.relative_to(wd).as_posix(): p.read_bytes() for p in wd.rglob('*') if p.is_file()}
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('NUM_THREADS', '9')

    class R:
        returncode = 1
    seen = {}
    monkeypatch.setattr(T.subprocess, 'run', lambda cmd, **k: seen.setdefault('cmd', cmd) and R())
    monkeypatch.setattr(T, 'report_stage_failure', lambda *a, **k: None)
    assert T.run_exits(str(wd)) == 1
    after = {p.relative_to(wd).as_posix(): p.read_bytes() for p in wd.rglob('*') if p.is_file()}
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == {'exits_report.txt', 'cfg_exits.json', 'stage_G.stderr'}                       # nothing of the build (cfg.json, stage_F.json, shards) changed
    assert json.load(open(wd / 'cfg_exits.json'))['threads'] == 3                                    # the build's thread count, NOT NUM_THREADS (the control check needs the same run)
    assert seen['cmd'][-4:-2] == ['--stage', 'G']


def test_a_non_dict_stage_f_file_is_a_clean_not_run(monkeypatch, tmp_path, capsys):
    (tmp_path / 'cfg.json').write_text(json.dumps(dict(workdir=str(tmp_path))))
    (tmp_path / 'stage_F.json').write_text('[1, 2]')
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_exits(str(tmp_path)) == 2 and 'EXITS NOT RUN' in capsys.readouterr().out
