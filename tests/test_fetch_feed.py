"""A45: FETCH_TIMING=feed. At :01 the cycle runs on feed data alone with NO spot REST call when the feed covers it; anything short -> the normal :03-:05
window first. Default modes unchanged. No network."""
import inspect

import pandas as pd
import pytest

import bot
import config

SYMS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT']


class _Ev:
    def __init__(self):
        self.waits = []

    def wait(self, s):
        self.waits.append(round(s))

    def is_set(self):
        return False


class _Feed:
    def __init__(self, served=SYMS, prices=True, universe=True):
        self.served, self._prices, self._uni = set(served), prices, universe

    def target_t(self, now=None):
        return 1

    def _feed_frame(self, s, t):
        return pd.DataFrame({'close': [1.0]}) if s in self.served else None

    def universe(self):
        return [{'symbol': s, 'futures': s} for s in SYMS] if self._uni else None

    def prices(self, required=None):
        return {s: 1.0 for s in SYMS} if self._prices else None

    def set_population(self, s):
        pass

    def flush_pending(self):
        self.flushed = True

    def frames(self, symbols, now=None):
        return ({s: pd.DataFrame({'close': [1.0]}) for s in symbols if s in self.served}, [s for s in symbols if s not in self.served])


@pytest.fixture
def env(monkeypatch):
    ev = _Ev()
    monkeypatch.setattr(bot, 'SHUTDOWN', ev)
    monkeypatch.setattr(config, 'FETCH_TIMING', 'feed')
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', ['ETH'])
    monkeypatch.setattr(config, 'SPOTFEED_MIN_COVERAGE', 0.6)
    monkeypatch.setattr(bot, 'STATE', {'open': [], 'closed': []})
    monkeypatch.setattr(bot, 'UNIVERSE', {'rows': [], 'ts': 0})
    monkeypatch.setattr(bot.random, 'uniform', lambda a, b: 30.0)
    monkeypatch.setattr(bot.time, 'time', lambda: 1_000_000 * 3600 + 10.0)        # :00:10
    monkeypatch.setitem(bot._HOURLY, 'on', True)
    monkeypatch.setitem(bot._FEED_ONLY, 'on', False)
    monkeypatch.setitem(bot._FEED_ONLY, 'shutdown', False)
    monkeypatch.setitem(bot._FEED_ONLY, 'fetched', False)
    for k in bot.FETCH_TIMING_STATS:
        monkeypatch.setitem(bot.FETCH_TIMING_STATS, k, 0)
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: (_ for _ in ()).throw(AssertionError('spot REST')))
    monkeypatch.setattr(bot.binance, 'universe', lambda: (_ for _ in ()).throw(AssertionError('spot REST')))
    monkeypatch.setattr(bot, 'fetch_all', lambda *a, **k: (_ for _ in ()).throw(AssertionError('spot REST')))
    return ev


def test_only_the_hourly_cycle_in_on_mode_uses_it(env, monkeypatch):
    assert bot._feed_timing()
    for name, val in (('SPOT_FEED', 'audit'), ('FETCH_TIMING', 'early'), ('FETCH_TIMING', 'default')):
        monkeypatch.setattr(config, name, val)
        assert not bot._feed_timing()
        monkeypatch.setattr(config, 'SPOT_FEED', 'on')
        monkeypatch.setattr(config, 'FETCH_TIMING', 'feed')
    monkeypatch.setitem(bot._HOURLY, 'on', False)
    assert not bot._feed_timing()


def test_ready_feed_runs_at_01_with_no_rest(env, monkeypatch):
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed())
    bot._wait_for_fetch_window()
    assert env.waits == [50] and bot._FEED_ONLY['on'] is True                      # :00:10 -> :01:00, then no more waiting
    rows = bot.refresh_universe()
    assert [r['symbol'] for r in rows] == SYMS
    data = bot._fetch_market(SYMS)
    assert list(data) == SYMS
    assert bot._spot_prices(SYMS) == {s: 1.0 for s in SYMS}


@pytest.mark.parametrize('feed,why', [
    (_Feed(served=['ETHUSDT', 'SOLUSDT']), 'must-have coins'),
    (_Feed(prices=False), 'prices'),
    (_Feed(universe=False), 'universe'),
    (None, 'no feed'),
])
def test_not_ready_waits_for_the_normal_window(env, monkeypatch, feed, why):
    monkeypatch.setattr(bot, '_spot_feed', lambda: feed)
    assert bot._feed_ready() == (False, why)
    bot._wait_for_fetch_window()
    assert env.waits == [50, 200] and bot._FEED_ONLY['on'] is False               # :01 check, then the same :03-:05 window as default (180 + 30 - 10)
    assert bot.FETCH_TIMING_STATS['feed_fallback'] == 1


def test_low_coverage_is_not_ready(env, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_MIN_COVERAGE', 0.99)
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', [])
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed(served=['BTCUSDT', 'ETHUSDT']))
    assert bot._feed_ready() == (False, 'coverage 2/3')


def test_a_coin_missing_at_fetch_time_gets_no_frame_and_no_rest(env, monkeypatch):
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', [])
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed(served=['BTCUSDT', 'ETHUSDT']))
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    data = bot._fetch_market(SYMS)
    assert list(data) == ['BTCUSDT', 'ETHUSDT'] and bot._FEED_ONLY['on'] is True and env.waits == []


def test_a_race_that_breaks_coverage_waits_for_the_window_then_rests(env, monkeypatch):
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed(served=['ETHUSDT', 'SOLUSDT']))          # BTC gone between the check and the fetch
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    order = []
    monkeypatch.setattr(bot, 'fetch_all', lambda syms, **k: order.append(('rest', list(syms))) or {'BTCUSDT': pd.DataFrame({'close': [1.0]})})
    bot._fetch_market(SYMS)
    assert env.waits == [200] and order == [('rest', ['BTCUSDT'])] and bot._FEED_ONLY['on'] is False
    assert bot.FETCH_TIMING_STATS['feed_fallback'] == 1


def test_prices_and_universe_rest_only_after_the_window(env, monkeypatch):
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed(prices=False, universe=False))
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'BTCUSDT': 2.0})
    assert bot._spot_prices(['BTCUSDT']) == {'BTCUSDT': 2.0} and env.waits == [200]
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    monkeypatch.setattr(bot.binance, 'universe', lambda: [{'symbol': 'BTCUSDT'}])
    monkeypatch.setattr(bot, '_save_universe_cache', lambda rows: None)
    assert bot.refresh_universe() == [{'symbol': 'BTCUSDT'}] and env.waits == [200, 200]


def test_default_and_early_never_check_the_feed(env, monkeypatch):
    monkeypatch.setattr(bot, '_feed_ready', lambda: (_ for _ in ()).throw(AssertionError('not in this mode')))
    for mode in ('default', 'early'):
        monkeypatch.setattr(config, 'FETCH_TIMING', mode)
        bot._wait_for_fetch_window()
    assert bot._FEED_ONLY['on'] is False
    bot._feed_only_release('x')                                                     # a no-op outside a feed-only cycle
    assert env.waits == [200, 65]


def test_hourly_wrapper_clears_the_flag(monkeypatch):
    monkeypatch.setattr(bot, 'run_cycle', lambda: bot._FEED_ONLY.update(on=True))
    monkeypatch.setattr(bot.healthcheck, 'ping_ok', lambda *a, **k: None)
    bot._run_hourly_cycle()
    assert bot._FEED_ONLY['on'] is False


def test_weight_line(env, monkeypatch):
    monkeypatch.setitem(bot.FETCH_TIMING_STATS, 'feed_ok', 5)
    monkeypatch.setitem(bot.FETCH_TIMING_STATS, 'feed_fallback', 1)
    assert bot._fetch_timing_text() == ('⏱️ وقت الجلب الحالي: feed :01 من غير أي طلب spot لو الـ feed مغطي كله، وإلا العادي (:03-:05) - '
                                        'من آخر تشغيل: من الـ feed 5 | رجع للعادي 1')
    monkeypatch.setattr(config, 'SPOT_FEED', 'audit')
    assert bot._fetch_timing_text() == '⏱️ وقت الجلب الحالي: feed - مش شغال لأن SPOT_FEED مش on، فالعادي (:03-:05)'


def test_parser_accepts_feed_and_defaults_to_default(monkeypatch):
    allowed = ('default', 'early', 'feed')
    monkeypatch.delenv('FETCH_TIMING', raising=False)
    assert config._mode('FETCH_TIMING', allowed, 'default') == 'default'
    monkeypatch.setenv('FETCH_TIMING', 'feed')
    assert config._mode('FETCH_TIMING', allowed, 'default') == 'feed'
    assert config.FETCH_FEED_SECOND == 60


class _Stop(_Ev):
    def wait(self, s):
        self.waits.append(round(s))
        self.stopped = True

    def is_set(self):
        return getattr(self, 'stopped', False)


@pytest.mark.parametrize('feed', [None, 'raises'])
def test_no_feed_or_a_failing_frames_waits_before_rest(env, monkeypatch, feed):
    class _Bad(_Feed):
        def frames(self, symbols, now=None):
            raise OSError('disk')
    monkeypatch.setattr(bot, '_spot_feed', lambda: None if feed is None else _Bad())
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    calls = []
    monkeypatch.setattr(bot, 'fetch_all', lambda syms, **k: calls.append(list(syms)) or {})
    bot._fetch_market(SYMS)
    assert env.waits == [200] and calls == [SYMS] and bot._FEED_ONLY['on'] is False


def test_sigterm_during_the_fallback_wait_sends_nothing(env, monkeypatch):
    stop = _Stop()
    monkeypatch.setattr(bot, 'SHUTDOWN', stop)
    monkeypatch.setattr(bot, '_spot_feed', lambda: None)
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    bot.FETCH_STATE.update(aborted=False, reason=None)
    assert bot._fetch_market(SYMS) == {} and bot.FETCH_STATE['reason'] == 'shutdown' and bot._FEED_ONLY['shutdown'] is True
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    with pytest.raises(RuntimeError):
        bot._spot_prices(['BTCUSDT'])
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    with pytest.raises(RuntimeError):
        bot.refresh_universe()
    src = inspect.getsource(bot.run_cycle)
    assert src.count("if _FEED_ONLY['shutdown']:") == 2


def test_an_open_positions_coin_missing_means_rest_not_a_dropped_frame(env, monkeypatch):
    monkeypatch.setattr(bot, 'STATE', {'open': [{'symbol': 'SOLUSDT'}], 'closed': []})
    monkeypatch.setattr(config, 'SPOTFEED_MIN_COVERAGE', 0.5)
    monkeypatch.setattr(bot, '_spot_feed', lambda: _Feed(served=['BTCUSDT', 'ETHUSDT']))
    assert bot._feed_ready() == (False, 'must-have coins')
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    calls = []
    monkeypatch.setattr(bot, 'fetch_all', lambda syms, **k: calls.append(list(syms)) or {'SOLUSDT': pd.DataFrame({'close': [1.0]})})
    data = bot._fetch_market(SYMS)
    assert calls == [['SOLUSDT']] and 'SOLUSDT' in data and env.waits == [200]


def test_feed_only_price_check_reads_spot_before_futures(env, monkeypatch):
    order = []
    monkeypatch.setitem(bot._FEED_ONLY, 'on', True)
    monkeypatch.setattr(bot, '_spot_prices', lambda req=None: order.append('spot') or {})
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: order.append('fut') or {})
    bot._price_scale_and_mismatches({'BTCUSDT': {'futures': 'BTCUSDT'}}, {'BTCUSDT': pd.DataFrame({'close': [1.0]})})
    monkeypatch.setitem(bot._FEED_ONLY, 'on', False)
    bot._price_scale_and_mismatches({'BTCUSDT': {'futures': 'BTCUSDT'}}, {'BTCUSDT': pd.DataFrame({'close': [1.0]})})
    assert order == ['spot', 'fut', 'fut', 'spot']                     # default order unchanged


def test_feed_ok_counts_only_cycles_that_stayed_feed_only(monkeypatch):
    monkeypatch.setattr(bot.healthcheck, 'ping_ok', lambda *a, **k: None)
    for k in bot.FETCH_TIMING_STATS:
        monkeypatch.setitem(bot.FETCH_TIMING_STATS, k, 0)
    monkeypatch.setattr(bot, 'run_cycle', lambda: bot._FEED_ONLY.update(on=True, fetched=True))
    bot._run_hourly_cycle()
    monkeypatch.setattr(bot, 'run_cycle', lambda: bot._FEED_ONLY.update(on=False, fetched=True))    # released later in the cycle
    bot._run_hourly_cycle()
    assert bot.FETCH_TIMING_STATS['feed_ok'] == 1 and bot._FEED_ONLY == {'on': False, 'shutdown': False, 'fetched': False}


def test_ready_flushes_the_ws_queue_first(env, monkeypatch):
    f = _Feed()
    monkeypatch.setattr(bot, '_spot_feed', lambda: f)
    bot._feed_ready()
    assert f.flushed
