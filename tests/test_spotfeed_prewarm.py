"""A27 (SPOTFEED_PREWARM, default OFF): F1 the spot feed follows coins above SPOTFEED_PREWARM_FRAC x MIN_VOLUME_USD (its own mini-ticker) BEFORE they enter the universe;
F2 added coins get an extra connection (the running ones are never torn down), a full rebuild only between :15 and :50. Flag off = the old behaviour. No network."""
import time

import pytest

import binance
import config
import spotfeed as SF
from test_spotfeed import FUT, NOW_S, RAW_INFO, mini


class Conn:
    def __init__(self, url, log):
        self.url, self.log, self.closed = url, log, False
        log.append(self)

    def run(self):
        while not self.closed:
            time.sleep(0.01)

    def close(self):
        self.closed = True


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SPOT_FEED', 'audit')
    monkeypatch.setattr(config, 'MIN_VOLUME_USD', 5e6)
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    binance._BACKOFF.clear()
    clock = {'now': NOW_S}
    conns = []
    f = SF.SpotFeed(root=str(tmp_path / 'sc'), clock=lambda: clock['now'], sleep=lambda s: None, fut_fn=lambda: FUT,
                    ws_factory=lambda url, cb: Conn(url, conns), archive_fn=lambda url: None)

    def no_rest(*a, **k):
        raise RuntimeError('no network in tests')
    monkeypatch.setattr(f.rest, 'klines', no_rest)
    monkeypatch.setattr(f.rest, 'exchange_info', no_rest)
    f.info = binance.parse_spot_info(RAW_INFO)
    w = type('W', (), {})()
    w.f, w.clock, w.conns = f, clock, conns

    def ticker(qv):
        f.handle_ticker_message(mini(qv))
    w.ticker = ticker
    yield w
    f.shutdown()


def test_flag_off_population_is_exactly_the_cycle_list_and_nothing_is_prewarmed(world):
    assert config.SPOTFEED_PREWARM is False and 'SPOTFEED_PREWARM' in config.FEATURE_FLAGS
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6, 'CCCUSDT': 2e6})
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    assert world.f.refresh_prewarm() is False and world.f._prewarm == {}
    world.f.tick_once()
    assert world.f.population == ['BTCUSDT', 'AAAUSDT']


def test_universe_from_default_line_is_unchanged():
    info = binance.parse_spot_info(RAW_INFO)
    tick = [{'symbol': 'AAAUSDT', 'quoteVolume': '9e6'}, {'symbol': 'BBBUSDT', 'quoteVolume': '4e6'}]
    assert binance.universe_from(info, tick, None) == binance.universe_from(info, tick, None, min_volume=config.MIN_VOLUME_USD)
    assert [r['symbol'] for r in binance.universe_from(info, tick, None, min_volume=3.5e6)][:2] == ['AAAUSDT', 'BBBUSDT']


def test_prewarm_adds_coins_above_the_lower_line_after_the_cycle_list(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6, 'CCCUSDT': 2e6})              # line 0.7 x 5M = 3.5M: BBB (4M) is pre-warmed, CCC (2M) is not
    assert world.f.refresh_prewarm() is True
    assert world.f.population == ['BTCUSDT', 'AAAUSDT', 'BBBUSDT']
    assert world.f.refresh_prewarm() is False                                    # at most every PREWARM_EVERY_S
    world.f.set_population(['BTCUSDT'])                                           # the cycle list shrinks: the pre-warm coins stay followed
    assert world.f.population == ['BTCUSDT', 'AAAUSDT', 'BBBUSDT']


def test_prewarm_keeps_a_coin_for_keep_s_after_it_fell_below_the_line_and_caps_the_list(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.f.set_population(['BTCUSDT'])
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6})
    world.f.refresh_prewarm()
    world.clock['now'] += SF.PREWARM_EVERY_S
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 1e6})                                # BBB fell below the line
    world.f.refresh_prewarm()
    assert 'BBBUSDT' in world.f.population                                       # kept: seen above the line 10 min ago
    world.clock['now'] += config.SPOTFEED_PREWARM_KEEP_S
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 1e6})
    world.f.refresh_prewarm()
    assert 'BBBUSDT' not in world.f.population and 'AAAUSDT' in world.f.population
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM_MAX', 1)
    world.clock['now'] += SF.PREWARM_EVERY_S
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6, 'CCCUSDT': 8e6})
    world.f.refresh_prewarm()
    assert world.f.population == ['BTCUSDT', 'AAAUSDT']                          # the highest 24h quote volume first


def test_prewarm_waits_for_a_ready_ticker_and_the_futures_map(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    assert world.f.refresh_prewarm() is False                                    # no ticker yet
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6})
    monkeypatch.setattr(config, 'FUTURES_ONLY', True)
    world.f._fut_fn = lambda: None                                               # futures map unavailable: no list without the futures filter
    assert world.f.refresh_prewarm() is False and world.f._prewarm == {}
    world.clock['now'] += SF.PREWARM_EVERY_S                                     # a failed attempt waits the full interval (no retry every 5 s)
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6})
    calls = []
    world.f._fut_fn = lambda: calls.append(1) or {'AAA': FUT['AAA']}              # only AAA has a perpetual: BBB is never pre-warmed
    assert world.f.refresh_prewarm() is True and set(world.f._prewarm) == {'AAAUSDT'}
    world.clock['now'] += SF.PREWARM_EVERY_S
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6})
    assert world.f.refresh_prewarm() is True and calls == [1]                    # the futures map is reused for PREWARM_FUT_TTL_S


def test_prewarm_futures_outage_is_asked_once_per_interval(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    monkeypatch.setattr(config, 'FUTURES_ONLY', True)
    world.ticker({'AAAUSDT': 9e6, 'BBBUSDT': 4e6})
    calls = []
    world.f._fut_fn = lambda: calls.append(1)
    assert world.f.refresh_prewarm() is False and world.f.refresh_prewarm() is False and calls == [1]


def test_a_prewarm_coin_still_behind_is_not_a_ban_gap(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.f.set_population(['AAAUSDT'])
    with world.f._pop_lock:
        world.f._prewarm = {'BBBUSDT': (4e6, world.clock['now'])}
        world.f._apply_population()
    for s in ('AAAUSDT', 'BBBUSDT'):
        world.f.cache.merge(s, __import__('numpy').array([[float(world.f.target_t() - 5 * SF.HOUR_MS), 1, 1, 1, 1, 1, 1]]))
        world.f._seed_tried.add(s)
    world.f.cache.merge('AAAUSDT', __import__('numpy').array([[float(world.f.target_t()), 1, 1, 1, 1, 1, 1]]))
    with world.f._lock:
        world.f.dirty.pop('AAAUSDT', None)
    monkeypatch.setattr(world.f.rest, 'klines', lambda *a, **k: (_ for _ in ()).throw(binance.RateLimited('spot', 0, 418)))
    world.f.backfill(world.f.target_t(), max_seconds=5)
    assert world.f.last_backfill['left'] == 0 and world.f._day()['ban_gaps'] == 0


def test_prewarm_never_raises(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.ticker({'AAAUSDT': 9e6})
    monkeypatch.setattr(binance, 'universe_from', lambda *a, **k: 1 / 0)
    assert world.f.refresh_prewarm() is False


def _wait(pred):
    for _ in range(200):
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_f2_an_added_coin_gets_an_extra_connection_and_the_running_one_stays_open(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 1)
    first = world.conns[0]
    world.f.set_population(['BTCUSDT', 'AAAUSDT', 'BBBUSDT'])
    world.f.ensure_ws()                                                          # no 10-minute wait for an addition
    assert _wait(lambda: len(world.conns) == 2)
    assert first.closed is False                                                 # never torn down for an added coin
    assert 'bbbusdt@kline_1h' in world.conns[1].url and 'aaausdt' not in world.conns[1].url
    assert world.f._ws_symbols == ('AAAUSDT', 'BBBUSDT', 'BTCUSDT') and world.f._ws_dirty is False


def test_f2_a_removed_coin_stays_subscribed_and_ignored_no_rebuild_outside_the_window(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    monkeypatch.setattr(SF, 'WS_STALE_MIN', 0)
    world.f.set_population(['BTCUSDT', 'AAAUSDT', 'BBBUSDT'])
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 1)
    world.f.set_population(['BTCUSDT'])                                          # 2 of 3 left: above the stale limit
    base = world.clock['now'] - world.clock['now'] % 3600 + 3600
    world.clock['now'] = base + 2 * 60                                           # :02 - near the candle close: no rebuild
    world.f.ensure_ws()
    assert world.conns[0].closed is False and world.f._ws_dirty is True
    world.f.handle_ws_message('{"data":{"e":"kline","s":"AAAUSDT","k":{"i":"1h","x":true,"t":1,"o":"1","h":"1","l":"1","c":"1","v":"1","q":"1"}}}')
    assert dict(world.f._pending) == {}                                          # a coin no longer followed is ignored
    world.clock['now'] = base + 20 * 60                                          # :20 - inside the rebuild window
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 2) and world.conns[0].closed is True
    assert world.f._ws_symbols == ('BTCUSDT',) and world.f._ws_groups == [] and world.f._ws_dirty is False


def test_f2_too_many_extra_connections_rebuild_only_inside_the_window(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    monkeypatch.setattr(SF, 'WS_MAX_EXTRA_GROUPS', 1)
    base = world.clock['now'] - world.clock['now'] % 3600 + 3600
    world.clock['now'] = base + 60                                               # :01
    world.f.set_population(['BTCUSDT'])
    world.f.ensure_ws()
    world.clock['now'] += 700
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    world.f.ensure_ws()                                                          # :12 - one extra connection, at the limit but outside the window
    assert _wait(lambda: len(world.conns) == 2) and len(world.f._ws_groups) == 1 and not any(c.closed for c in world.conns)
    world.clock['now'] = base + 30 * 60
    world.f.set_population(['BTCUSDT', 'AAAUSDT', 'BBBUSDT'])
    world.f.ensure_ws()                                                          # :30 - a new extra connection, then the rebuild merges everything
    assert _wait(lambda: sum(not c.closed for c in world.conns) == 1)
    assert world.f._ws_groups == [] and world.f._ws_symbols == ('AAAUSDT', 'BBBUSDT', 'BTCUSDT')


def test_flag_off_ensure_ws_rebuilds_as_before(world):
    world.f.set_population(['BTCUSDT'])
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 1)
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    world.f.ensure_ws()
    assert len(world.conns) == 1                                                 # within 10 minutes: unchanged (the old rule)
    world.clock['now'] += 600
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 2) and world.conns[0].closed is True and world.f._ws_groups == []


def test_shutdown_closes_the_extra_connections_too(world, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    world.f.set_population(['BTCUSDT'])
    world.f.ensure_ws()
    world.f.set_population(['BTCUSDT', 'AAAUSDT'])
    world.f.ensure_ws()
    assert _wait(lambda: len(world.conns) == 2)
    world.f.shutdown()
    assert all(c.closed for c in world.conns)
