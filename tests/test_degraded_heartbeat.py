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


# ---------------------------------------------------------------- A28: ban-only skipped cycles send an 'alive but banned' success ping, the Nth in a row pages
BAN = 'market data unavailable: rate-limited (418) on spot'


@pytest.fixture
def pings3(monkeypatch, pings):
    monkeypatch.setattr(healthcheck, 'ping_alive', lambda reason: pings.append(('alive', reason)))
    monkeypatch.setattr(bot, '_HC_BAN', {'n': 0})
    return pings


def _cycles(monkeypatch, results):
    it = iter(results)
    monkeypatch.setattr(bot, 'run_cycle', lambda: next(it))
    for _ in results:
        bot._run_hourly_cycle()


def test_a28_default_off_keeps_fail_on_every_banned_cycle(monkeypatch, pings3):
    assert config.HEALTHCHECK_BAN_AS_ALIVE is False and 'HEALTHCHECK_BAN_AS_ALIVE' in config.FEATURE_FLAGS and config.HEALTHCHECK_BAN_FAIL_AFTER == 3
    _cycles(monkeypatch, [BAN, BAN])
    assert [p[0] for p in pings3] == ['fail', 'fail']


def test_a28_on_logs_two_banned_cycles_and_pages_on_the_third(monkeypatch, pings3):
    monkeypatch.setattr(config, 'HEALTHCHECK_BAN_AS_ALIVE', True)
    _cycles(monkeypatch, [BAN, BAN, BAN, BAN])
    assert pings3 == [('alive', 'alive but banned (ban 1/3): ' + BAN), ('alive', 'alive but banned (ban 2/3): ' + BAN),
                      ('fail', 'degraded (3 banned cycles in a row): ' + BAN), ('fail', 'degraded (4 banned cycles in a row): ' + BAN)]


def test_a28_a_healthy_or_other_failing_cycle_resets_the_count(monkeypatch, pings3):
    monkeypatch.setattr(config, 'HEALTHCHECK_BAN_AS_ALIVE', True)
    _cycles(monkeypatch, [BAN, BAN, None, BAN, BAN, 'no universe (market data unavailable)', BAN])
    assert [p[0] for p in pings3] == ['alive', 'alive', 'ok', 'alive', 'alive', 'fail', 'alive']


@pytest.mark.parametrize('reason', ['market data unavailable: kline fetch exceeded 240s', 'market data unavailable: no BTC data',
                                    'no universe (market data unavailable)'])
def test_a28_only_a_ban_is_softened(monkeypatch, pings3, reason):
    monkeypatch.setattr(config, 'HEALTHCHECK_BAN_AS_ALIVE', True)
    _cycles(monkeypatch, [reason])
    assert pings3 == [('fail', 'degraded: ' + reason)]


def test_a28_an_exception_still_pages_and_resets(monkeypatch, pings3):
    monkeypatch.setattr(config, 'HEALTHCHECK_BAN_AS_ALIVE', True)
    _cycles(monkeypatch, [BAN, BAN])

    def boom():
        raise RuntimeError('boom')
    monkeypatch.setattr(bot, 'run_cycle', boom)
    bot._run_hourly_cycle()
    assert pings3[-1][0] == 'fail' and bot._HC_BAN['n'] == 0
