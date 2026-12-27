"""A79: health block shows a repeated Binance order-error code; alert-only Telegram messages when no hourly cycle finished for N hours or the latest backup is older than 26 h. No network."""
from datetime import datetime, timedelta, timezone

import pytest

import config
import health


@pytest.fixture(autouse=True)
def tmp_health(tmp_path, monkeypatch):
    monkeypatch.setattr(health, 'PATH', str(tmp_path / 'health_events.jsonl'))
    monkeypatch.setattr(health, '_STALE', {'sent': {}, 'last': 0.0})
    monkeypatch.setattr(health, '_STARTED', 1_000_000.0)
    monkeypatch.setattr(config, 'STALE_CYCLE_ALERT_H', 3.0)
    monkeypatch.setattr(config, 'STALE_BACKUP_ALERT_H', 26.0)


def ts(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp()


def test_defaults():
    assert config.__dict__['STALE_CYCLE_ALERT_H'] == 3.0 and config.__dict__['STALE_BACKUP_ALERT_H'] == 26.0


def test_the_health_block_names_a_code_that_repeats_but_not_a_one_off():
    for _ in range(4):
        health.record('reject', ctx='live', code=-2019, path='/fapi/v1/order')
    health.record('reject', ctx='live', code=-1111, path='/fapi/v1/order')
    health.record('reject', ctx='exec', code=-2027, path='/fapi/v1/order')
    health.record('reject', ctx='exec', code=-2027, path='/fapi/v1/order')
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    txt = health.report_block({}, now - timedelta(hours=1), now + timedelta(hours=1))
    assert 'أكواد Binance متكررة' in txt and '-2019 ×4' in txt and '-1111' not in txt and '-2027' not in txt
    health.record('reject', ctx='exec', code=-2027, path='/fapi/v1/order')
    assert '-2027 ×3' in health.report_block({}, now - timedelta(hours=1), now + timedelta(hours=1))


def test_no_repeat_line_when_nothing_repeats():
    health.record('reject', ctx='live', code=-2019, path='/fapi/v1/order')
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert 'أكواد Binance متكررة' not in health.report_block({}, now - timedelta(hours=1), now + timedelta(hours=1))


def test_cycle_alert_after_n_hours_counted_from_the_last_cycle_or_the_process_start():
    now = ts(2026, 12, 28, 12)
    assert health.stale_findings(now, now - 2.9 * 3600, None, False) == []
    f = health.stale_findings(now, now - 3.2 * 3600, None, False)
    assert [k for k, _ in f] == ['cycle'] and '3.2' in f[0][1]
    monkey = health._STARTED
    assert monkey == 1_000_000.0
    assert [k for k, _ in health.stale_findings(1_000_000.0 + 4 * 3600, None, None, False)] == ['cycle']        # no cycle ever since the start
    assert health.stale_findings(1_000_000.0 + 1 * 3600, None, None, False) == []


def test_backup_alert_uses_the_newest_backup_event_then_the_state_date_and_only_when_configured():
    now = ts(2026, 12, 28, 12)
    c = now - 600
    assert health.stale_findings(now, c, '2026-12-28', True) == []                              # 28th 01:00 -> 11 h
    assert [k for k, _ in health.stale_findings(now, c, '2026-12-27', True)] == ['backup']      # 27th 01:00 -> 35 h
    assert health.stale_findings(now, c, '2026-12-27', False) == []                             # no BACKUP_CHAT_ID: never an alert
    assert health.stale_findings(ts(2026, 12, 28, 2), ts(2026, 12, 28, 1, 50), '2026-12-27', True) == []   # 25 h: inside the 26 h limit
    assert [k for k, _ in health.stale_findings(ts(2026, 12, 28, 3, 30), ts(2026, 12, 28, 3, 20), '2026-12-27', True)] == ['backup']   # 26.5 h
    monkey_now = datetime.now(timezone.utc).timestamp()
    health.record('backup_ok')                                                       # a fresh event beats an old state date
    assert health.stale_findings(monkey_now + 60, monkey_now, '2026-12-01', True) == []


def test_no_backup_known_counts_from_the_process_start(monkeypatch):
    monkeypatch.setattr(config, 'STALE_BACKUP_ALERT_H', 2.0)
    assert health.stale_findings(1_000_000.0 + 3600, 1_000_000.0 + 3500, None, True) == []
    assert [k for k, _ in health.stale_findings(1_000_000.0 + 3 * 3600, 1_000_000.0 + 3 * 3600 - 60, None, True)] == ['backup']


def test_zero_turns_each_alert_off(monkeypatch):
    monkeypatch.setattr(config, 'STALE_CYCLE_ALERT_H', 0)
    monkeypatch.setattr(config, 'STALE_BACKUP_ALERT_H', 0)
    assert health.stale_findings(ts(2026, 12, 28, 12), 1.0, '2020-01-01', True) == []


def test_tick_sends_once_repeats_after_six_hours_and_forgets_when_fixed():
    sent = []
    now = ts(2026, 12, 28, 12)
    old = now - 5 * 3600
    assert health.stale_tick(now, old, None, False, sent.append) == ['cycle'] and len(sent) == 1
    assert health.stale_tick(now + 60, old, None, False, sent.append) == [] and len(sent) == 1                  # throttled
    assert health.stale_tick(now + 700, old, None, False, sent.append) == [] and len(sent) == 1                 # same alert, inside 6 h
    assert health.stale_tick(now + 6 * 3600 + 800, old, None, False, sent.append) == ['cycle'] and len(sent) == 2
    t = now + 7 * 3600 + 2000
    assert health.stale_tick(t, t - 60, None, False, sent.append) == [] and health._STALE['sent'] == {}          # cleared
    assert health.stale_tick(t + 700, t - 5 * 3600, None, False, sent.append) == ['cycle'] and len(sent) == 3  # a new episode alerts at once


def test_tick_never_raises_even_if_the_send_fails():
    def boom(text):
        raise RuntimeError('telegram down')
    assert health.stale_tick(ts(2026, 12, 28, 12), 1.0, None, False, boom) == []


from test_backup import Sent, data_dir, live_state, secrets_env, _utc   # noqa: E402,F401  (fixtures + helpers of the backup suite)


def test_a_successful_backup_leaves_a_backup_ok_event(monkeypatch, live_state):
    import bot
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    Sent(monkeypatch)
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))
    assert live_state['last_backup_date'] == '2026-11-12'
    assert len(health.events(datetime(2000, 1, 1), datetime(2100, 1, 1), 'backup_ok')) == 1


def test_the_bot_tick_sends_the_alert_through_telegram_and_never_raises(monkeypatch):
    import bot
    import telegram
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text))
    monkeypatch.setattr(bot.watchdog, '_beats', {'cycle': 1.0})                         # the last cycle finished at the epoch
    monkeypatch.setenv('BACKUP_CHAT_ID', '')
    bot._stale_alert_tick()
    assert len(got) == 1 and 'دورة إشارات' in got[0]
    monkeypatch.setattr(health, 'stale_tick', lambda *a, **k: 1 / 0)
    bot._stale_alert_tick()                                                              # a broken tick is swallowed
