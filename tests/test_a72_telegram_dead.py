"""A72: Telegram dead-channel alarm (3 failed sends or polls in a row -> healthcheck ping_fail) and the daily report that is marked sent only after a successful send."""
from datetime import datetime

import pytest

import bot
import config
import healthcheck
import telegram
import trades


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    telegram._DEAD.update(send=0, poll=0)
    telegram._DEAD_ALERTED.clear()
    pings = []
    monkeypatch.setattr(healthcheck, 'ping_fail', lambda reason: pings.append(reason))
    monkeypatch.setattr(config, 'TELEGRAM_DEAD_ALARM_N', 3)
    return pings


def test_third_failure_in_a_row_pings_once_then_at_most_hourly(_clean):
    pings = _clean
    telegram._channel_result('send', False, now=1000)
    telegram._channel_result('send', False, now=1001)
    assert pings == []
    telegram._channel_result('send', False, now=1002)
    assert len(pings) == 1 and 'send' in pings[0] and '3' in pings[0]
    telegram._channel_result('send', False, now=1003)
    telegram._channel_result('send', False, now=4000)
    assert len(pings) == 1, 'less than an hour since the last alarm'
    telegram._channel_result('send', False, now=1002 + 3601)
    assert len(pings) == 2


def test_a_success_resets_the_count_and_kinds_are_counted_separately(_clean):
    pings = _clean
    telegram._channel_result('send', False, now=1)
    telegram._channel_result('send', False, now=2)
    telegram._channel_result('send', True, now=3)
    telegram._channel_result('send', False, now=4)
    telegram._channel_result('poll', False, now=5)
    telegram._channel_result('poll', False, now=6)
    assert pings == []


def test_alarm_is_off_when_n_is_zero(monkeypatch, _clean):
    monkeypatch.setattr(config, 'TELEGRAM_DEAD_ALARM_N', 0)
    for i in range(10):
        telegram._channel_result('send', False, now=i)
    assert _clean == []


def test_send_counts_failed_messages_but_not_dry_run(monkeypatch, _clean):
    monkeypatch.setattr(telegram, '_send', lambda text, reply_markup=None: None)
    monkeypatch.setattr(telegram, '_log_sent', lambda *a, **k: None)
    for _ in range(3):
        telegram.send('x')
    assert _clean == [], 'DRY_RUN / no bot key: never counted'
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'dummy')
    for _ in range(3):
        telegram.send('x')
    assert len(_clean) == 1
    monkeypatch.setattr(telegram, '_send', lambda text, reply_markup=None: 7)
    assert telegram.send('x') == 7 and telegram._DEAD['send'] == 0


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._b = code, body

    def json(self):
        return self._b


def test_get_updates_rejected_or_failed_polls_count_and_a_good_poll_resets(monkeypatch, _clean):
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'dummy')
    monkeypatch.setattr(telegram.time, 'sleep', lambda s: None)
    replies = [_Resp(401, {'ok': False}), _Resp(409, {'ok': False}), RuntimeError('net')]

    def fake_get(*a, **k):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(telegram.requests, 'get', fake_get)
    assert [telegram.get_updates(0) for _ in range(3)] == [[], [], []]
    assert len(_clean) == 1 and 'poll' in _clean[0]
    monkeypatch.setattr(telegram.requests, 'get', lambda *a, **k: _Resp(200, {'ok': True, 'result': [{'update_id': 1}]}))
    assert telegram.get_updates(0) == [{'update_id': 1}] and telegram._DEAD['poll'] == 0


def _due(monkeypatch):
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(trades, 'now_local', lambda: datetime(2026, 12, 26, 23, 5, tzinfo=trades.TZ))
    monkeypatch.setitem(bot.STATE, 'last_daily_report_date', None)


def test_daily_report_is_marked_sent_only_after_a_delivered_send(monkeypatch):
    _due(monkeypatch)
    calls = []
    result = {'v': []}
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, *a, **k: calls.append(text) or result['v'])
    bot.maybe_send_daily_report()
    assert len(calls) == 1 and bot.STATE.get('last_daily_report_date') is None, 'failed send: the day is not marked'
    result['v'] = [11]
    bot.maybe_send_daily_report()
    assert len(calls) == 2 and bot.STATE['last_daily_report_date'] == '2026-12-26'
    bot.maybe_send_daily_report()
    assert len(calls) == 2, 'sent once per local day'


def test_quiet_ban_line_survives_a_failed_daily_send(monkeypatch):
    _due(monkeypatch)
    monkeypatch.setattr(bot, '_quiet_ban_line', lambda: 'ban line')
    bot._QUIET_BANS.clear()
    bot._QUIET_BANS.append({'x': 1}) if isinstance(bot._QUIET_BANS, list) else bot._QUIET_BANS.update({'x': 1})
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, *a, **k: [])
    bot.maybe_send_daily_report()
    assert len(bot._QUIET_BANS) == 1
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, *a, **k: [5])
    bot.maybe_send_daily_report()
    assert len(bot._QUIET_BANS) == 0
