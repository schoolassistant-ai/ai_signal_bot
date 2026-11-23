"""Redeploy guard of the monthly job: only on day 2 UTC between 03:00 and 06:00, at most once per calendar month (marker written only after a FINISHED run), unless
MONTHLY_FORCE_RUN=true; any other start logs 'monthly: not scheduled, exit' and exits 0. No network."""
import calendar
import json
import os

import pytest

import monthly_job as M


def at(y, mo, d, h=3, mi=20):
    return calendar.timegm((y, mo, d, h, mi, 0))


@pytest.fixture
def job(monkeypatch, tmp_path):
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.delenv('MONTHLY_FORCE_RUN', raising=False)
    calls = []

    def fake(cfg, notify=None, log=None):
        calls.append(cfg['workdir'])
        return dict(status=fake.status, version='spot-v1', digest='d')
    fake.status = 'dry_run_ok'
    monkeypatch.setattr(M, 'run_monthly', fake)
    monkeypatch.setattr(M, 'telegram_notifier', lambda: (lambda t: None))
    return fake, calls, str(tmp_path)


def test_the_window_is_day_two_between_0300_and_0600_utc():
    for ts, ok in ((at(2026, 12, 2, 3, 0), True), (at(2026, 12, 2, 3, 20), True), (at(2026, 12, 2, 5, 59), True), (at(2026, 12, 2, 2, 59), False), (at(2026, 12, 2, 6, 0), False),
                   (at(2026, 12, 1, 3, 20), False), (at(2026, 12, 3, 3, 20), False), (at(2026, 12, 18, 12, 0), False)):
        assert M.schedule_check('/nonexistent', env={}, now=ts)[0] is ok, ts


def test_a_redeploy_outside_the_window_exits_zero_without_running(job, capsys):
    fake, calls, wd = job
    assert M.main(wd, now=at(2026, 12, 9, 14, 5)) == 0                                       # a master push on day 9: the trainer redeploys, nothing starts
    out = capsys.readouterr().out
    assert 'monthly: not scheduled, exit' in out and 'outside the window' in out and calls == []
    assert not os.path.exists(os.path.join(wd, M.MARKER))


def test_one_run_per_calendar_month_marker_only_after_a_finished_run(job, capsys):
    fake, calls, wd = job
    now = at(2026, 12, 2, 3, 20)
    fake.status = 'failed'
    assert M.main(wd, now=now) == 1 and len(calls) == 1 and not os.path.exists(os.path.join(wd, M.MARKER))    # a failed run leaves no marker
    assert M.main(wd, now=at(2026, 12, 2, 4, 30)) == 1 and len(calls) == 2                                    # ... so a retry inside the window is allowed
    fake.status = 'published'
    assert M.main(wd, now=at(2026, 12, 2, 5, 0)) == 0 and len(calls) == 3
    marker = json.load(open(os.path.join(wd, M.MARKER)))
    assert marker['month'] == '2026-12' and marker['status'] == 'published'
    capsys.readouterr()
    assert M.main(wd, now=at(2026, 12, 2, 5, 30)) == 0 and len(calls) == 3                                    # a redeploy later the same morning: already ran
    assert 'already ran for 2026-12' in capsys.readouterr().out
    assert M.main(wd, now=at(2027, 1, 2, 3, 20)) == 0 and len(calls) == 4                                     # the next month runs again


def test_every_finished_status_writes_the_marker_and_force_run_overrides_the_window_and_the_marker(job, monkeypatch):
    fake, calls, wd = job
    for i, status in enumerate(('dry_run_ok', 'unpublished_worse', 'no_champion')):
        sub = os.path.join(wd, status)
        fake.status = status
        assert M.main(sub, now=at(2026, 12, 2, 3, 20)) == 0
        assert json.load(open(os.path.join(sub, M.MARKER)))['status'] == status
    monkeypatch.setenv('MONTHLY_FORCE_RUN', 'true')
    n = len(calls)
    assert M.main(os.path.join(wd, 'dry_run_ok'), now=at(2026, 12, 20, 15, 0)) == 0 and len(calls) == n + 1      # forced: outside the window AND already ran this month
    monkeypatch.setenv('MONTHLY_FORCE_RUN', 'yes')
    assert M.main(os.path.join(wd, 'dry_run_ok'), now=at(2026, 12, 20, 15, 0)) == 0 and len(calls) == n + 1      # only the literal 'true' forces


def test_job_enabled_and_the_environment_guard_still_come_first(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(M, 'run_monthly', lambda *a, **k: pytest.fail('must not run'))
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert M.main(str(tmp_path), now=at(2026, 12, 2, 3, 20)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_BOT_' + 'TOKEN', 'x')
    with pytest.raises(SystemExit, match='refusing to start'):
        M.main(str(tmp_path), now=at(2026, 12, 2, 3, 20))


def test_a_forced_november_dry_run_writes_the_november_marker_and_leaves_december_free(job, monkeypatch):
    fake, calls, wd = job
    monkeypatch.setenv('MONTHLY_FORCE_RUN', 'true')
    assert M.main(wd, now=at(2026, 11, 25, 10, 0)) == 0 and len(calls) == 1
    assert json.load(open(os.path.join(wd, M.MARKER)))['month'] == '2026-11'                                   # the marker month is the month the run FINISHED in
    monkeypatch.delenv('MONTHLY_FORCE_RUN')
    assert M.schedule_check(wd, env={}, now=at(2026, 12, 2, 3, 20)) == (True, 'in the window')                  # the scheduled 12-02 run is not consumed
    assert M.main(wd, now=at(2026, 12, 2, 3, 20)) == 0 and len(calls) == 2
