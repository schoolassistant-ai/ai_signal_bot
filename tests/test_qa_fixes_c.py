"""QA Q8: one live reconcile at startup before the SL watchdog (STARTUP_LIVE_RECONCILE)."""
import bot
import config


def test_flag_default_off_and_in_flags():
    assert config.STARTUP_LIVE_RECONCILE is False and 'STARTUP_LIVE_RECONCILE' in config.FEATURE_FLAGS


def test_off_runs_nothing(monkeypatch):
    monkeypatch.setattr(bot.execution, 'live_reconcile', lambda st: (_ for _ in ()).throw(AssertionError('must not run')))
    assert bot._startup_live_reconcile() is False


def test_on_runs_one_reconcile_and_saves(monkeypatch):
    calls = []
    monkeypatch.setattr(config, 'STARTUP_LIVE_RECONCILE', True)
    monkeypatch.setattr(bot.execution, 'live_enabled', lambda: True)
    monkeypatch.setattr(bot.execution, 'live_reconcile', lambda st: calls.append('reconcile'))
    monkeypatch.setattr(bot, '_safe_save', lambda: calls.append('save'))
    assert bot._startup_live_reconcile() is True and calls == ['reconcile', 'save']


def test_on_but_live_engine_off_runs_nothing(monkeypatch):
    monkeypatch.setattr(config, 'STARTUP_LIVE_RECONCILE', True)
    monkeypatch.setattr(bot.execution, 'live_enabled', lambda: False)
    monkeypatch.setattr(bot.execution, 'live_reconcile', lambda st: (_ for _ in ()).throw(AssertionError('must not run')))
    assert bot._startup_live_reconcile() is False


def test_a_failing_reconcile_never_stops_startup(monkeypatch):
    monkeypatch.setattr(config, 'STARTUP_LIVE_RECONCILE', True)
    monkeypatch.setattr(bot.execution, 'live_enabled', lambda: True)
    monkeypatch.setattr(bot.execution, 'live_reconcile', lambda st: (_ for _ in ()).throw(RuntimeError('x')))
    assert bot._startup_live_reconcile() is False
