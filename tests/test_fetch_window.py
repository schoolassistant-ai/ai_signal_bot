"""Task B: the hourly cycle's first spot request is delayed to :03-:05 (shared-IP weight is gone at :00), and a short
Retry-After is waited out once instead of aborting the cycle. No network."""
import threading
import time

import pandas as pd
import pytest

import binance
import bot
import config


class _Ev:
    """Stands in for bot.SHUTDOWN: records waits instead of sleeping."""
    def __init__(self):
        self.waits = []

    def wait(self, t=None):
        self.waits.append(t)
        return False

    def is_set(self):
        return False

    def set(self):
        pass


@pytest.fixture
def ev(monkeypatch):
    e = _Ev()
    monkeypatch.setattr(bot, 'SHUTDOWN', e)
    return e


def _df():
    return pd.DataFrame({'close': [1.0]})


def test_delay_lands_between_3_and_5_minutes_past_the_hour():
    for into in (0, 45, 100, 179):
        for jit in (0, 60, 120):
            d = bot.fetch_window_delay(10 * 3600 + into, jit)
            assert 180 + jit - into == pytest.approx(d)
            assert 180 <= into + d <= 300


def test_no_delay_when_already_past_the_window():
    assert bot.fetch_window_delay(10 * 3600 + 400, 50) == 0.0
    assert bot.fetch_window_delay(10 * 3600 + 3599, 120) == 0.0


def test_wait_only_in_the_hourly_cycle(monkeypatch, ev):
    monkeypatch.setattr(time, 'time', lambda: 10 * 3600 + 45.0)
    monkeypatch.setattr(bot.random, 'uniform', lambda a, b: 30.0)
    bot._HOURLY['on'] = False
    bot._wait_for_fetch_window()
    assert ev.waits == []
    bot._HOURLY['on'] = True
    try:
        bot._wait_for_fetch_window()
    finally:
        bot._HOURLY['on'] = False
    assert ev.waits == [pytest.approx(165.0)]


def test_hourly_wrapper_sets_and_clears_the_flag(monkeypatch):
    seen = []
    monkeypatch.setattr(bot, 'run_cycle', lambda: seen.append(bot._HOURLY['on']))
    monkeypatch.setattr(bot.healthcheck, 'ping_ok', lambda *a, **k: None)
    bot._run_hourly_cycle()
    assert seen == [True] and bot._HOURLY['on'] is False
    monkeypatch.setattr(bot, 'run_cycle', lambda: (_ for _ in ()).throw(RuntimeError('x')))
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: None)
    monkeypatch.setattr(bot.healthcheck, 'ping_fail', lambda *a, **k: None)
    bot._run_hourly_cycle()
    assert bot._HOURLY['on'] is False


def _banned_then_ok(until_offset, lock=None):
    state = {'banned': True, 'calls': 0}
    until = time.time() + until_offset

    def klines(s, n):
        state['calls'] += 1
        if state['banned']:
            raise binance.RateLimited('spot', until, 418)
        return _df()
    return state, klines, until


def test_short_ban_is_waited_out_once_and_everything_is_fetched(monkeypatch, ev):
    state, klines, until = _banned_then_ok(120)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    monkeypatch.setattr(ev, 'wait', lambda t=None: (ev.waits.append(t), state.update(banned=False))[1] and False)
    syms = [f'C{i}USDT' for i in range(20)]
    out = bot.fetch_all(syms)
    assert set(out) == set(syms)
    assert not bot.FETCH_STATE['aborted']
    assert all(100 < w <= 125 for w in ev.waits)          # every waiter waits for the SAME ban end


def test_ban_longer_than_the_cap_aborts_without_waiting(monkeypatch, ev):
    state, klines, _ = _banned_then_ok(config.RETRY_AFTER_WAIT_MAX_SECONDS + 200)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    out = bot.fetch_all(['BTCUSDT', 'ETHUSDT'])
    assert out == {} and bot.FETCH_STATE['aborted']
    assert ev.waits == []


def test_a_second_ban_after_the_wait_aborts(monkeypatch, ev):
    until1 = time.time() + 60
    until2 = time.time() + 200
    calls = {'n': 0}

    def klines(s, n):
        calls['n'] += 1
        raise binance.RateLimited('spot', until1 if calls['n'] == 1 else until2, 418)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    out = bot.fetch_all(['BTCUSDT'])
    assert out == {} and bot.FETCH_STATE['aborted']
    assert len(ev.waits) == 1                              # waited once, never twice


def test_the_wait_extends_the_deadline_only_by_the_wait(monkeypatch, ev):
    state, klines, _ = _banned_then_ok(290)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    monkeypatch.setattr(ev, 'wait', lambda t=None: state.update(banned=False) or False)
    monkeypatch.setattr(config, 'FETCH_MAX_SECONDS', 1)
    out = bot.fetch_all(['BTCUSDT'])
    assert 'BTCUSDT' in out and not bot.FETCH_STATE['aborted']


def test_shutdown_during_the_wait_aborts(monkeypatch, ev):
    state, klines, _ = _banned_then_ok(60)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    monkeypatch.setattr(ev, 'is_set', lambda: True)
    out = bot.fetch_all(['BTCUSDT'])
    assert out == {} and bot.FETCH_STATE['aborted']


def test_main_loop_outwaits_an_extended_deadline_with_a_real_sleep(monkeypatch):
    """Reviewer finding: the main thread's f.result() timeout was computed before the worker extended the deadline."""
    real = threading.Event()
    monkeypatch.setattr(bot, 'SHUTDOWN', real)
    until = time.time() + 1.0
    state = {'n': 0}

    def klines(s, n):
        state['n'] += 1
        if time.time() < until:
            raise binance.RateLimited('spot', until, 418)
        return _df()
    monkeypatch.setattr(bot.binance, 'klines', klines)
    monkeypatch.setattr(config, 'FETCH_MAX_SECONDS', 1)
    out = bot.fetch_all(['BTCUSDT'])
    assert 'BTCUSDT' in out and not bot.FETCH_STATE['aborted']


def test_sigterm_during_the_window_wait_skips_the_rest_of_the_cycle(monkeypatch):
    class Set(_Ev):
        def is_set(self):
            return True
    monkeypatch.setattr(bot, 'SHUTDOWN', Set())
    for n in ('run_exchange_maintenance', 'expire_pending', '_retry_pending_edits'):
        monkeypatch.setattr(bot, n, lambda *a, **k: None)
    monkeypatch.setattr(bot, 'refresh_universe', lambda: (_ for _ in ()).throw(AssertionError('must not refresh')))
    assert bot.run_cycle() is None


def test_exchange_maintenance_runs_before_the_window_wait(monkeypatch):
    order = []
    monkeypatch.setattr(bot, 'run_exchange_maintenance', lambda: order.append('maint'))
    monkeypatch.setattr(bot, 'expire_pending', lambda: None)
    monkeypatch.setattr(bot, '_retry_pending_edits', lambda: None)
    monkeypatch.setattr(bot, '_wait_for_fetch_window', lambda: order.append('wait'))

    class Set(_Ev):
        def is_set(self):
            return True
    monkeypatch.setattr(bot, 'SHUTDOWN', Set())
    bot.run_cycle()
    assert order == ['maint', 'wait']
