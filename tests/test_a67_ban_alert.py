"""A67: BAN_ALERT_QUIET - a spot ban that ends before :57 of its hour is logged and counted, not alerted. No network."""
import time

import pytest

import bot
import config

HOUR = 10 * 3600


@pytest.fixture(autouse=True)
def _fx(monkeypatch):
    monkeypatch.setattr(bot, '_QUIET_BANS', [])
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda t, *a, **k: sent.append(t))
    return sent


def _at(monkeypatch, sec):
    monkeypatch.setattr(time, 'time', lambda: float(HOUR + sec))


def test_flag_off_alerts_exactly_as_before(monkeypatch, _fx):
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', False)
    _at(monkeypatch, 53 * 60 + 3)
    bot._notify_ban('spot', HOUR + 59 * 60, 418)
    assert len(_fx) == 1 and 'مفيش إشارات جديدة' in _fx[0] and bot._QUIET_BANS == []


def test_short_spot_ban_inside_the_hour_is_quiet(monkeypatch, _fx):
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', True)
    _at(monkeypatch, 53 * 60 + 3)
    bot._notify_ban('spot', HOUR + 56 * 60, 418)
    assert _fx == [] and len(bot._QUIET_BANS) == 1
    assert 'حظر السبوت' in bot._quiet_ban_line()


def test_ban_reaching_the_cycle_window_still_alerts(monkeypatch, _fx):
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', True)
    _at(monkeypatch, 53 * 60 + 3)
    bot._notify_ban('spot', HOUR + 59 * 60, 418)                       # ends at :59 -> reaches :57+
    assert len(_fx) == 1 and bot._QUIET_BANS == []
    assert 'مفيش إشارات جديدة' not in _fx[0]                              # the wrong text is gone
    bot._notify_ban('spot', HOUR + 3600 + 100, 418)                    # crosses the hour
    assert len(_fx) == 2


def test_futures_ban_is_never_quiet(monkeypatch, _fx):
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', True)
    _at(monkeypatch, 10 * 60)
    bot._notify_ban('https://fapi.binance.com', HOUR + 12 * 60, 429)
    assert len(_fx) == 1 and bot._QUIET_BANS == []


def test_daily_line_lists_and_is_empty_when_off(monkeypatch):
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', True)
    assert bot._quiet_ban_line() == ''
    bot._QUIET_BANS.extend([('16:53', 3, 418), ('18:53', 7, 418)])
    line = bot._quiet_ban_line()
    assert '16:53' in line and '18:53' in line and '2' in line
    monkeypatch.setattr(config, 'BAN_ALERT_QUIET', False)
    assert bot._quiet_ban_line() == ''


def test_flag_default_off_and_listed():
    src = open('config.py', encoding='utf-8').read()
    assert "BAN_ALERT_QUIET = _b('BAN_ALERT_QUIET', False)" in src
    assert 'BAN_ALERT_QUIET' in config.FEATURE_FLAGS
