"""Visibility of the monthly job: a start banner with the guard decision (no secret values), per-stage start lines, archive progress every 10 coins, a heartbeat while one
coin is slow, and the SD.STATS counters it reads. Everything uses flush=True prints (PYTHONUNBUFFERED=1 is also set in the Dockerfile). No network."""
import time

import numpy as np

import monthly_job as M
import spot_data as SD

HOUR = 3_600_000


def fake_loader(delay=0.0, bars=3000):
    def load(s, cache, start, end, budget):
        with SD._STATS_LOCK:
            SD.STATS['active'].add(s)
        SD.bump('files_downloaded', 2)
        time.sleep(delay)
        with SD._STATS_LOCK:
            SD.STATS['active'].discard(s)
        t = start + np.arange(bars) * HOUR
        return np.column_stack([t, np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars)]).astype(float)
    return load


def cfg(tmp_path):
    return dict(workdir=str(tmp_path), years=0.5, warmup_days=10, end_ms=1_780_000_000_000 // (24 * HOUR) * 24 * HOUR)


def test_progress_lines_every_ten_coins_and_the_counters(tmp_path):
    log = []
    syms = ['BTCUSDT'] + [f'C{i}USDT' for i in range(24)]
    M.fetch_all(cfg(tmp_path), syms, fake_loader(), SD.RestBudget(), log.append)
    text = '\n'.join(log)
    assert text.startswith('  fetch: 25 coins with 6 parallel archive workers, window ') and 'archive files cached under' in log[0]
    for n in (10, 20, 25):
        assert f'fetch {n}/25 (' in text
    assert 'fetch 5/25' not in text and 'fetch 11/25' not in text and 'fetch 21/25' not in text
    assert '50 files downloaded' in log[-1] and 'elapsed' in log[-1]


def test_a_slow_coin_gets_its_own_line_and_a_heartbeat_runs_while_it_loads(tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'HEARTBEAT_S', 0.05)
    log = []
    M.fetch_all(cfg(tmp_path), ['BTCUSDT'], fake_loader(delay=0.4), SD.RestBudget(), log.append)
    beats = [l for l in log if 'fetch heartbeat' in l]
    assert len(beats) >= 3 and '0/1 coins done, in flight BTCUSDT' in beats[0] and 'files downloaded' in beats[0]
    n = len(log)
    time.sleep(0.3)
    assert len(log) == n                                                                    # the heartbeat stops with the fetch


def test_stages_announce_their_start(tmp_path):
    log = []
    st = M.Stages(log.append)
    st.run('fetch', lambda: None)
    assert log[0] == '  [G5] stage fetch started' and log[1].startswith('  [G5] stage fetch:')


def test_the_banner_shows_the_guard_decision_and_never_a_secret_value(tmp_path):
    env = {'MONTHLY_FORCE_RUN': 'true', 'AWS_ENDPOINT_URL': 'https://x.example', 'AWS_S3_BUCKET_NAME': 'b', 'AWS_ACCESS_KEY_ID': 'ACCESSVALUE123',
           'AWS_SECRET_ACCESS_' + 'KEY': 'SECRETVALUE456', 'RESEARCH_CHAT_ID': '123456', 'RESEARCH_TG_' + 'TOKEN': 'TOKENVALUE789'}
    c = M.make_cfg(env, workdir=str(tmp_path))
    lines = M.startup_summary(c, True, 'MONTHLY_FORCE_RUN=true', env)
    text = '\n'.join(lines)
    assert 'schedule decision = RUN (MONTHLY_FORCE_RUN=true)' in text and 'bucket variables set' in text and 'research chat set' in text and 'publish=False' in text
    for secret in ('ACCESSVALUE123', 'SECRETVALUE456', 'TOKENVALUE789', '123456'):
        assert secret not in text
    off = '\n'.join(M.startup_summary(c, False, 'outside the window', {}))
    assert 'decision = EXIT (outside the window)' in off and 'bucket variables not set' in off and 'research chat not set' in off


def test_main_prints_the_banner_before_anything_else_and_when_it_exits(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.delenv('MONTHLY_FORCE_RUN', raising=False)
    monkeypatch.setattr(M, 'run_monthly', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not run')))
    assert M.main(str(tmp_path), now=1_780_000_000) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith('monthly: start ') and 'schedule decision = EXIT' in out[1] and out[-1].startswith('monthly: not scheduled, exit')
