"""T0.4f: a cycle that skipped its signals because market data was unavailable (rate limit / outage) must NOT send a
green heartbeat. No network: healthcheck, fetch_all and the exchange maintenance are mocked."""
from datetime import datetime

import pytest

import account_sync
import binance
import bot
import config
import execution
import healthcheck
from test_production_bugs import _ohlc_series, _patch_universe_and_model


@pytest.fixture
def pings(monkeypatch):
    calls = []
    monkeypatch.setattr(healthcheck, 'ping_ok', lambda: calls.append(('ok',)))
    monkeypatch.setattr(healthcheck, 'ping_fail', lambda reason: calls.append(('fail', reason)))
    monkeypatch.setattr(account_sync, 'sync', lambda st: None)
    monkeypatch.setattr(execution, 'live_enabled', lambda: False)
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: None)
    return calls


def test_a_healthy_cycle_pings_ok(monkeypatch, pings):
    monkeypatch.setattr(bot, 'run_cycle', lambda: None)
    bot._run_hourly_cycle()
    assert pings == [('ok',)]


def test_a_degraded_cycle_pings_fail_with_the_reason(monkeypatch, pings):
    monkeypatch.setattr(bot, 'run_cycle', lambda: 'market data unavailable: rate-limited (429) on spot')
    bot._run_hourly_cycle()
    assert pings == [('fail', 'degraded: market data unavailable: rate-limited (429) on spot')]


def test_a_crashing_cycle_still_pings_fail(monkeypatch, pings):
    monkeypatch.setattr(bot, 'run_cycle', lambda: (_ for _ in ()).throw(RuntimeError('boom')))
    bot._run_hourly_cycle()
    assert pings and pings[0][0] == 'fail' and 'boom' in pings[0][1]


def test_the_real_run_cycle_reports_degraded_when_the_fetch_is_banned(monkeypatch, pings):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])

    def banned(symbols):
        bot.FETCH_STATE.update(aborted=True, reason='rate-limited (429) on spot')
        return {}
    monkeypatch.setattr(bot, 'fetch_all', banned)
    bot._run_hourly_cycle()
    assert len(pings) == 1 and pings[0][0] == 'fail' and 'rate-limited (429) on spot' in pings[0][1]


def test_the_real_run_cycle_is_green_when_data_is_fine(monkeypatch, pings):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {
        'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    bot._run_hourly_cycle()
    assert pings == [('ok',)]


def test_no_cached_universe_and_a_failing_refresh_is_degraded(monkeypatch, pings):
    def boom(force=False):
        raise binance.RateLimited('spot', 1e12, 418)
    monkeypatch.setattr(bot, 'refresh_universe', boom)
    monkeypatch.setitem(bot.UNIVERSE, 'rows', [])
    bot._run_hourly_cycle()
    assert len(pings) == 1 and pings[0][0] == 'fail' and 'no universe' in pings[0][1]
