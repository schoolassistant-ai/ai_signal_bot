"""Trainer dead-man alert (day-3 check of the monthly marker, late-start alert) and the container-memory reader."""
import calendar
import json
import os

import monthly_job as M


def ts(y, mo, d, h=3, mi=20):
    return calendar.timegm((y, mo, d, h, mi, 0))


def marker(tmp_path, month, status='published', version='v1'):
    (tmp_path / M.MARKER).write_text(json.dumps({'month': month, 'status': status, 'version': version}))


def test_day3_no_marker_alerts(tmp_path):
    text, kind = M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 3))
    assert kind == 'no_run' and 'DEAD-MAN' in text and '2026-12' in text and 'Champion unchanged' in text
    assert 'no finished run is recorded' in text


def test_day3_marker_of_an_older_month_alerts_and_names_it(tmp_path):
    marker(tmp_path, '2026-11')
    text, kind = M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 3))
    assert kind == 'no_run' and '2026-11 / published / v1' in text


def test_day3_finished_months_are_silent(tmp_path):
    for status in ('published', 'unpublished_worse', 'no_champion'):
        marker(tmp_path, '2026-12', status)
        assert M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 3)) == (None, None)


def test_day3_dry_run_means_nothing_was_published(tmp_path):
    marker(tmp_path, '2026-12', 'dry_run_ok')
    text, kind = M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 3))
    assert kind == 'not_published' and 'MONTHLY_PUBLISH' in text


def test_late_start_on_day2_alerts_only_after_the_window(tmp_path):
    assert M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 2, 4, 0)) == (None, None)       # inside the window: the job runs, nothing to say
    text, kind = M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 2, 7, 5))
    assert kind == 'late_start' and 'AFTER' in text
    marker(tmp_path, '2026-12')
    assert M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 2, 7, 5)) == (None, None)       # a run is recorded: no alert


def test_other_days_and_hours_are_silent(tmp_path):
    for now in (ts(2026, 12, 1), ts(2026, 12, 4), ts(2026, 12, 3, 8, 0), ts(2026, 12, 3, 1, 0), ts(2026, 12, 15)):
        assert M.deadman_check(str(tmp_path), env={}, now=now) == (None, None)


def test_forced_run_is_never_judged(tmp_path):
    assert M.deadman_check(str(tmp_path), env={'MONTHLY_FORCE_RUN': 'true'}, now=ts(2026, 12, 3)) == (None, None)


def test_once_per_month_and_kind_and_marker_before_send(tmp_path):
    sent = []
    assert M.deadman_run(str(tmp_path), sent.append, env={}, now=ts(2026, 12, 3)) == 'no_run'
    assert M.deadman_run(str(tmp_path), sent.append, env={}, now=ts(2026, 12, 3, 4, 0)) is None
    assert len(sent) == 1
    # a later month alerts again
    assert M.deadman_run(str(tmp_path), sent.append, env={}, now=ts(2027, 1, 3)) == 'no_run' and len(sent) == 2

    def boom(_):
        raise RuntimeError('telegram down')
    other = tmp_path / 'b'
    other.mkdir()
    try:
        M.deadman_run(str(other), boom, env={}, now=ts(2026, 12, 3))
    except RuntimeError:
        pass
    assert M.deadman_check(str(other), env={}, now=ts(2026, 12, 3)) == (None, None)               # the marker was written first: a crashing send is never repeated


def test_never_raises_on_garbage(tmp_path):
    (tmp_path / M.MARKER).write_text('{not json')
    assert M.deadman_check(str(tmp_path), env={}, now=ts(2026, 12, 3))[1] == 'no_run'
    assert M.deadman_check(str(tmp_path), env=None, now='not a time') == (None, None)


def test_main_not_scheduled_calls_the_deadman(tmp_path, monkeypatch):
    import train_futures as T
    monkeypatch.setattr(T, 'check_env', lambda: None)
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.delenv('MONTHLY_FORCE_RUN', raising=False)
    sent = []
    monkeypatch.setattr(M, 'telegram_notifier', lambda: sent.append)
    assert M.main(workdir=str(tmp_path), now=ts(2026, 12, 3)) == 0
    assert len(sent) == 1 and 'DEAD-MAN' in sent[0]
    assert M.main(workdir=str(tmp_path), now=ts(2026, 12, 3)) == 0 and len(sent) == 1               # second start the same month: silent


def test_cgroup_mem_v2_splits_anon_and_file_cache_and_missing(tmp_path):
    (tmp_path / 'memory.current').write_text(str(3 * 1048576))
    (tmp_path / 'memory.peak').write_text(str(11 * 1048576))
    (tmp_path / 'memory.max').write_text('max')
    (tmp_path / 'memory.stat').write_text('anon 1048576\nfile 2097152\nkernel_stack 4096\n')
    (tmp_path / 'memory.events').write_text('low 0\nhigh 0\nmax 0\noom 1\noom_kill 2\n')
    got = M.cgroup_mem(str(tmp_path))
    assert got == {'current': 3.0, 'peak': 11.0, 'limit': None, 'anon': 1.0, 'file': 2.0, 'oom_kill': 2}
    assert M.cgroup_mem(str(tmp_path / 'nope')) == {'current': None, 'peak': None, 'limit': None, 'anon': None, 'file': None, 'oom_kill': None}


def test_cgroup_mem_v1_layout(tmp_path):
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'memory.usage_in_bytes').write_text(str(5 * 1048576))
    (tmp_path / 'memory' / 'memory.max_usage_in_bytes').write_text(str(9 * 1048576))
    (tmp_path / 'memory' / 'memory.limit_in_bytes').write_text(str(8192 * 1048576))
    (tmp_path / 'memory' / 'memory.stat').write_text('cache 4194304\nrss 1048576\ntotal_rss 1048576\n')
    got = M.cgroup_mem(str(tmp_path))
    assert got['current'] == 5.0 and got['peak'] == 9.0 and got['limit'] == 8192.0 and got['anon'] == 1.0 and got['file'] == 4.0 and got['oom_kill'] is None


def test_stages_logs_the_container_memory_split(monkeypatch):
    lines = []
    monkeypatch.setattr(M, 'cgroup_mem', lambda root=None: {'current': 100.0, 'peak': 250.0, 'limit': 8192.0, 'anon': 40.0, 'file': 60.0, 'oom_kill': 0})
    st = M.Stages(lines.append)
    assert st.run('x', lambda: 7) == 7
    assert st.rows[0]['cgroup_peak_mb'] == 250
    assert 'container memory now 100 (anon 40 + file cache 60) / peak 250 / limit 8192 MB, oom kills 0' in lines[-1]
