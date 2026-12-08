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


# ---- A38: FETCH_TIMING=early (Ahmed 2026-12-07): the first spot request at :01:15; a 418/429 there is redone once at :07 ----

class _Stop(Exception):
    pass


def _cycle_stubs(monkeypatch, fetches, ev_cls=None):
    """run_cycle up to the market fetch: `fetches` is a list of (aborted_reason or None, has_btc) answered in order; each call records its wait_out."""
    calls = []
    for n in ('_redispatch_pending_bot_events', '_sync_model', 'run_exchange_maintenance', 'expire_pending', '_retry_pending_edits'):
        monkeypatch.setattr(bot, n, lambda *a, **k: None)
    monkeypatch.setattr(bot, 'refresh_universe', lambda: [{'symbol': 'BTCUSDT'}, {'symbol': 'ETHUSDT'}])
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', [])
    monkeypatch.setitem(bot.STATE, 'open', [])

    def fake(symbols, wait_out=True):
        reason, btc = fetches[len(calls)]
        calls.append({'wait_out': wait_out, 'at': time.time() % 3600})
        bot.FETCH_STATE.update(aborted=reason is not None, reason=reason)
        return {'BTCUSDT': _df()} if btc else {}
    monkeypatch.setattr(bot, '_fetch_market', fake)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: (_ for _ in ()).throw(_Stop()))   # the cycle got its data: stop here
    for k in bot.FETCH_TIMING_STATS:
        monkeypatch.setitem(bot.FETCH_TIMING_STATS, k, 0)
    return calls


@pytest.fixture
def hourly():
    bot._HOURLY['on'] = True
    yield
    bot._HOURLY['on'] = False


@pytest.fixture
def clock(monkeypatch):
    """time.time() advances by every SHUTDOWN.wait."""
    now = {'t': 10 * 3600 + 5.0}
    monkeypatch.setattr(time, 'time', lambda: now['t'])
    return now


@pytest.fixture
def ev_clock(monkeypatch, clock):
    e = _Ev()

    def wait(t=None):
        e.waits.append(t)
        clock['t'] += t or 0
        return False
    e.wait = wait
    monkeypatch.setattr(bot, 'SHUTDOWN', e)
    return e


def test_default_timing_is_unchanged(monkeypatch, ev_clock, hourly):
    assert config.FETCH_TIMING == 'default'
    monkeypatch.setattr(bot.random, 'uniform', lambda a, b: 30.0)
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False)])
    assert bot.run_cycle().startswith('market data unavailable')
    assert ev_clock.waits == [pytest.approx(205.0)]               # :03:30 as before, no :07 retry
    assert [c['wait_out'] for c in calls] == [True]
    assert bot.FETCH_TIMING_STATS == {'early_ok': 0, 'fallback': 0, 'fallback_ok': 0, 'feed_ok': 0, 'feed_fallback': 0}


def test_early_fetches_at_1_15_without_jitter(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    monkeypatch.setattr(bot.random, 'uniform', lambda a, b: (_ for _ in ()).throw(AssertionError('no jitter')))
    calls = _cycle_stubs(monkeypatch, [(None, True)])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert ev_clock.waits == [pytest.approx(70.0)]
    assert calls == [{'wait_out': False, 'at': pytest.approx(75.0)}]
    assert bot.FETCH_TIMING_STATS == {'early_ok': 1, 'fallback': 0, 'fallback_ok': 0, 'feed_ok': 0, 'feed_fallback': 0}


def test_early_ban_is_redone_once_at_7_with_the_normal_rules(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('rate-limited (418) on spot', False), (None, True)])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert [c['wait_out'] for c in calls] == [False, True]
    assert [c['at'] for c in calls] == [pytest.approx(75.0), pytest.approx(420.0)]
    assert bot.FETCH_TIMING_STATS == {'early_ok': 0, 'fallback': 1, 'fallback_ok': 1, 'feed_ok': 0, 'feed_fallback': 0}


def test_early_ban_then_ban_at_7_skips_the_signals_only_once_retried(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), ('rate-limited (418) on spot', False)])
    assert bot.run_cycle() == 'market data unavailable: rate-limited (418) on spot'
    assert len(calls) == 2                                          # never a third attempt
    assert bot.FETCH_TIMING_STATS == {'early_ok': 0, 'fallback': 1, 'fallback_ok': 0, 'feed_ok': 0, 'feed_fallback': 0}


def test_early_non_ban_failure_is_not_retried(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('kline fetch exceeded 240s', False)])
    assert bot.run_cycle().startswith('market data unavailable')
    calls2 = _cycle_stubs(monkeypatch, [(None, False)])            # no BTC, not a ban
    assert bot.run_cycle() == 'market data unavailable: no BTC data'
    assert len(calls) == 1 and len(calls2) == 1


def test_early_retry_when_already_past_7_runs_at_once(monkeypatch, ev_clock, hourly, clock):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    clock['t'] = 10 * 3600 + 500.0                                  # a late cycle (e.g. after a restart): no wait at all
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert ev_clock.waits == [] and len(calls) == 2


def test_shutdown_during_the_7_wait_skips_the_retry(monkeypatch, hourly, clock):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')

    class Ev2(_Ev):
        def wait(self, t=None):
            self.waits.append(t)
            clock['t'] += t or 0
            if len(self.waits) == 2:
                self.stopped = True
            return False

        def is_set(self):
            return getattr(self, 'stopped', False)
    monkeypatch.setattr(bot, 'SHUTDOWN', Ev2())
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    assert bot.run_cycle() is None
    assert len(calls) == 1


def test_early_is_only_for_the_hourly_cycle(monkeypatch, ev_clock):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    bot._HOURLY['on'] = False                                      # RUN_NOW / manual: no wait, normal rules, no :07 retry
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False)])
    assert bot.run_cycle().startswith('market data unavailable')
    assert ev_clock.waits == [] and [c['wait_out'] for c in calls] == [True]


def test_fetch_all_without_wait_out_aborts_on_a_short_ban(monkeypatch, ev):
    state, klines, _ = _banned_then_ok(60)
    monkeypatch.setattr(bot.binance, 'klines', klines)
    out = bot.fetch_all(['BTCUSDT', 'ETHUSDT'], wait_out=False)
    assert out == {} and bot.FETCH_STATE['aborted'] and bot.FETCH_STATE['reason'].startswith('rate-limited')
    assert ev.waits == []


def test_fetch_market_passes_wait_out_to_the_rest_fetch(monkeypatch):
    seen = []
    monkeypatch.setattr(bot, '_spot_feed', lambda: None)
    monkeypatch.setattr(bot, 'fetch_all', lambda syms, wait_out=True: seen.append(wait_out) or {})
    bot._fetch_market(['BTCUSDT'], wait_out=False)
    bot._fetch_market(['BTCUSDT'])
    assert seen == [False, True]


def test_weight_timing_line(monkeypatch):
    assert bot._fetch_timing_text() == '⏱️ وقت الجلب الحالي: العادي (:03-:05)'
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    monkeypatch.setattr(bot, 'FETCH_TIMING_STATS', {'early_ok': 20, 'fallback': 2, 'fallback_ok': 1})
    assert bot._fetch_timing_text() == '⏱️ وقت الجلب الحالي: بدري :01:15 (ولو اتحظر نعيد :07) - من آخر تشغيل: نجح بدري 20 | اتعاد :07 2 (نجح 1)'


def test_unknown_fetch_timing_value_is_the_default(monkeypatch):
    monkeypatch.setenv('FETCH_TIMING', 'earlyy')
    assert config._mode('FETCH_TIMING', ('default', 'early'), 'default') == 'default'


def test_retry_at_7_refreshes_the_universe_again(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    unis = iter([[{'symbol': 'BTCUSDT'}], [{'symbol': 'BTCUSDT'}, {'symbol': 'SOLUSDT'}]])
    monkeypatch.setattr(bot, 'refresh_universe', lambda: next(unis))
    seen = []
    fake = bot._fetch_market
    monkeypatch.setattr(bot, '_fetch_market', lambda symbols, wait_out=True: (seen.append(list(symbols)), fake(symbols, wait_out))[1])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert seen == [['BTCUSDT'], ['BTCUSDT', 'SOLUSDT']] and len(calls) == 2


def test_retry_at_7_keeps_the_cached_universe_when_the_refresh_fails_again(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    n = {'k': 0}

    def uni():
        n['k'] += 1
        if n['k'] == 2:
            raise binance.RateLimited('spot', time.time() + 30, 429)
        return [{'symbol': 'BTCUSDT'}]
    monkeypatch.setattr(bot, 'refresh_universe', uni)
    seen = []
    fake = bot._fetch_market
    monkeypatch.setattr(bot, '_fetch_market', lambda symbols, wait_out=True: (seen.append(list(symbols)), fake(symbols, wait_out))[1])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert len(calls) == 2
    assert seen == [['BTCUSDT'], ['BTCUSDT']]                       # A39 review: the second fetch reuses the cached coins


def test_retry_at_7_with_a_refresh_not_due_keeps_the_same_coins(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    rows = [{'symbol': 'BTCUSDT'}, {'symbol': 'ETHUSDT'}]
    monkeypatch.setattr(bot, 'refresh_universe', lambda: rows)     # not due: the SAME object comes back, nothing is rebuilt
    seen = []
    fake = bot._fetch_market
    monkeypatch.setattr(bot, '_fetch_market', lambda symbols, wait_out=True: (seen.append(list(symbols)), fake(symbols, wait_out))[1])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert seen == [['BTCUSDT', 'ETHUSDT'], ['BTCUSDT', 'ETHUSDT']] and len(calls) == 2


def test_ban_alert_mentions_the_7_retry_only_in_early_mode(monkeypatch, clock):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda t, *a, **k: sent.append(t))
    note = ' (الجلب البدري: لو الحظر خلص قبل :07 هنجيب الشموع تاني الساعة :07 والإشارات تكمل عادي)'
    bot._notify_ban('spot', clock['t'] + 120, 429)
    assert not sent[-1].endswith(note)
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    bot._HOURLY['on'] = True
    try:
        bot._notify_ban('spot', clock['t'] + 120, 429)
        assert not sent[-1].endswith(note)                          # A39: no early attempt running (e.g. it already succeeded) -> no promise
        bot._EARLY_ATTEMPT['on'] = True
        bot._notify_ban('spot', clock['t'] + 120, 429)
        assert sent[-1].endswith(note)
        bot._notify_ban('futures', clock['t'] + 120, 429)
        assert not sent[-1].endswith(note)
        clock['t'] = 10 * 3600 + 430.0                             # the :07 retry itself was banned: no promise of another retry
        bot._notify_ban('spot', clock['t'] + 120, 429)
        assert not sent[-1].endswith(note)
        clock['t'] = 10 * 3600 + 100.0
        monkeypatch.setattr(config, 'FETCH_FALLBACK_SECOND', 450)
        bot._notify_ban('spot', clock['t'] + 120, 429)
        assert sent[-1].endswith(' (الجلب البدري: لو الحظر خلص قبل :07:30 هنجيب الشموع تاني الساعة :07:30 والإشارات تكمل عادي)')
    finally:
        bot._HOURLY['on'] = False
        bot._EARLY_ATTEMPT['on'] = False


def test_early_attempt_flag_is_set_by_the_window_and_cleared_after_the_first_fetch(monkeypatch, ev_clock, hourly):
    monkeypatch.setattr(config, 'FETCH_TIMING', 'early')
    flags = []
    calls = _cycle_stubs(monkeypatch, [('rate-limited (429) on spot', False), (None, True)])
    fake = bot._fetch_market
    monkeypatch.setattr(bot, '_fetch_market', lambda symbols, wait_out=True: (flags.append(bot._EARLY_ATTEMPT['on']), fake(symbols, wait_out))[1])
    with pytest.raises(_Stop):
        bot.run_cycle()
    assert flags == [True, False] and len(calls) == 2 and not bot._EARLY_ATTEMPT['on']


def test_mmss():
    assert bot._mmss(420) == ':07' and bot._mmss(450) == ':07:30' and bot._mmss(75) == ':01:15'
