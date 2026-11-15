"""T1.3 step 2: the futures feed (cache, WebSocket input, paced REST backfill, archive seed, child-process build).
No network anywhere: REST goes through a fake session, WebSocket through a fake factory, the seed loader is a fake, the child is a real
local subprocess on a synthetic cache."""
import ast
import json
import os
import re
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import pytest

import binance
import binance_live_execution as ble
import config
import futfeed as FF
import train_futures as T
import universe as U
from test_train_futures import HOUR, T0, _synth

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T_NOW = T0 + 3000 * HOUR          # hour t under test = open time of the last closed bar
LEAK = 'LEAK-' + 'CANARY'         # placed in the parent's environment; must never reach the child


class Clock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload if payload is not None else [], headers or {}
        self.text = 'x'

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class FakeSession:
    """Answers /fapi/v1/klines from a dict {symbol: array [n,7]} like Binance (startTime, limit) and records every call."""

    def __init__(self, bars=None, status=200, headers=None):
        self.bars, self.status, self.headers, self.calls = bars or {}, status, headers or {}, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        if self.status != 200:
            return Resp(self.status, headers=dict(self.headers))
        a = self.bars.get(params['symbol'], np.empty((0, 7)))
        a = a[a[:, 0] >= params['startTime']][:params['limit']]
        rows = [[int(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]), int(r[0]) + HOUR - 1, str(r[6]), 1, '0', '0', '0'] for r in a]
        return Resp(200, rows, dict(self.headers))


def bars(n, seed, end_t=T_NOW):
    a = _synth(n, seed)[:, :7].copy()
    a[:, 0] = end_t - (n - 1 - np.arange(n)) * HOUR
    return a


@pytest.fixture(autouse=True)
def clean_backoff():
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()
    yield
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()


def make_feed(tmp_path, session=None, symbols=('AAAUSDT', 'BBBUSDT')):
    clock = Clock((T_NOW + HOUR + 100_000) / 1000)
    gov = FF.Governor(clock=clock, backoff_fn=lambda: 0)
    rest = FF.RestClient(gov, session=session or FakeSession(), clock=clock, sleep=clock.sleep)
    feed = FF.FutFeed(root=str(tmp_path / 'futcache'), rest=rest, clock=clock, sleep=clock.sleep)
    feed.expected = list(symbols)
    feed.info = {s: {'base': s[:-4], 'tick': 0.01, 'step_size': 1.0, 'min_notional': 5.0, 'futures': s} for s in symbols}
    return feed, clock


def fill_cache(feed, syms, n=2600, end_t=T_NOW):
    for i, s in enumerate(syms):
        feed.cache.merge(s, bars(n, 10 + i, end_t))


def kline_msg(sym, t, closed=True, interval='1h', price=1.0):
    return json.dumps({'stream': f'{sym.lower()}@kline_{interval}', 'data': {'e': 'kline', 's': sym, 'k': {
        't': int(t), 'T': int(t) + HOUR - 1, 'i': interval, 'o': str(price), 'h': str(price * 1.01), 'l': str(price * .99), 'c': str(price),
        'v': '10', 'q': '1000', 'x': closed}}})


# ------------------------------------------------------------------------------------------------ websocket input
def test_only_closed_1h_candles_are_taken_garbage_is_ignored():
    assert FF.parse_closed_kline(kline_msg('AAAUSDT', T_NOW))[0] == 'AAAUSDT'
    assert FF.parse_closed_kline(kline_msg('AAAUSDT', T_NOW, closed=False)) is None
    assert FF.parse_closed_kline(kline_msg('AAAUSDT', T_NOW, interval='5m')) is None
    for junk in ('', 'nope', '{}', '[]', json.dumps({'data': {'e': 'kline'}})):
        assert FF.parse_closed_kline(junk) is None


def test_ws_candle_is_stored_once_open_candle_never_and_a_hole_is_flagged(tmp_path):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT'], end_t=T_NOW - HOUR)
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW, closed=False))
    assert feed.cache.last_t('AAAUSDT') == T_NOW - HOUR
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
    assert feed.cache.last_t('AAAUSDT') == T_NOW - HOUR                         # the WS thread only queues: no file I/O there
    assert feed.flush_pending() == 1
    assert feed.cache.last_t('AAAUSDT') == T_NOW and len(feed.cache.load('AAAUSDT')) == 2600 and not feed.dirty
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW + 3 * HOUR))              # 2 bars never arrived
    feed.flush_pending()
    assert feed.dirty['AAAUSDT'] == T_NOW + HOUR
    feed.handle_ws_message(kline_msg('ZZZUSDT', T_NOW))                       # not in the universe
    assert feed.cache.last_t('ZZZUSDT') is None


def test_stream_chunks_and_urls():
    syms = [f'C{i}USDT' for i in range(500)]
    parts = FF.chunk(syms, config.FUTFEED_WS_STREAMS_PER_CONN)
    assert [len(p) for p in parts] == [200, 200, 100]
    u = FF.stream_url(parts[2])
    assert u.startswith(config.BINANCE_FUTURES_WS_BASE) and u.count('@kline_1h') == 100 and 'c499usdt@kline_1h' in u


def test_reconnect_backoff_grows_and_resets_after_a_stable_connection():
    clock = Clock(1000)
    sleeps, runs = [], []

    class W:
        def __init__(self, life):
            self.life = life

        def run(self):
            clock.t += self.life
            runs.append(self.life)
            if len(runs) >= 8:
                ws.stop.set()

    lives = iter([1, 1, 1, 1, 400, 1, 1, 1])
    ws = FF.WsStreams(lambda raw: None, ws_factory=lambda url, cb: W(next(lives)), sleep=lambda s: sleeps.append(s), clock=clock)
    ws._loop(['AAAUSDT'])
    assert sleeps[:4] == [1, 2, 4, 8] and sleeps[4:7] == [1, 1, 2]       # a stable connection (> 300 s) resets the schedule
    assert max(sleeps) <= 60


def test_ws_input_never_issues_a_rest_call(tmp_path):
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess)
    fill_cache(feed, ['AAAUSDT'], end_t=T_NOW - HOUR)
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
    assert sess.calls == []


# ------------------------------------------------------------------------------------------------ cache
def test_cache_atomic_trim_dedupe_and_no_tmp_left(tmp_path):
    c = FF.KlineCache(str(tmp_path / 'c'), bars=100)
    c.merge('XUSDT', bars(150, 1))
    a = c.load('XUSDT')
    assert len(a) == 100 and a[-1, 0] == T_NOW and not [f for f in os.listdir(c.root) if '.tmp' in f]
    c.merge('XUSDT', bars(10, 99))                                              # duplicates keep the stored bars
    assert np.array_equal(c.load('XUSDT'), a)
    assert c.holes('XUSDT') == []
    c.merge('YUSDT', a[np.r_[0:50, 52:100]])
    assert c.holes('YUSDT') == [(int(a[49, 0]) + HOUR, 2)]


def test_corrupt_file_is_quarantined_and_only_that_coin_is_reseeded(tmp_path):
    c = FF.KlineCache(str(tmp_path / 'c'))
    c.merge('XUSDT', bars(300, 1))
    c.merge('YUSDT', bars(300, 2))
    with open(c.path('XUSDT'), 'wb') as f:
        f.write(b'garbage')
    assert len(c.load('XUSDT')) == 0 and any('.corrupt-' in f for f in os.listdir(c.root))
    assert len(c.load('YUSDT')) == 300
    c.merge('XUSDT', bars(5, 3))                                                # the file is simply rebuilt
    assert len(c.load('XUSDT')) == 5


def test_prune_keeps_three_builds_deletes_absent_coins_after_7_days_and_old_tmp(tmp_path):
    feed, clock = make_feed(tmp_path)
    for t in (1, 2, 3, 4, 5):
        for pre, ext in (('x_', '.npz'), ('meta_', '.json'), ('pop_', '.json')):
            open(os.path.join(feed.root, f'{pre}{t}{ext}'), 'w').close()
    feed.cache.merge('GONEUSDT', bars(10, 1))
    feed.absent['GONEUSDT'] = clock() - 8 * 86400
    feed.cache.merge('NEWGONEUSDT', bars(10, 2))
    feed.absent['NEWGONEUSDT'] = clock() - 2 * 86400
    old = os.path.join(feed.root, 'stale.tmp')
    open(old, 'w').close()
    os.utime(old, (clock() - 7200, clock() - 7200))
    feed.prune()
    assert sorted(f for f in os.listdir(feed.root) if f.startswith('x_')) == ['x_3.npz', 'x_4.npz', 'x_5.npz']
    assert not os.path.exists(feed.cache.path('GONEUSDT')) and os.path.exists(feed.cache.path('NEWGONEUSDT')) and not os.path.exists(old)


def test_disk_cap_stops_seeding_and_building(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT'])
    monkeypatch.setattr(config, 'FUTFEED_MAX_DISK_MB', 0)
    assert feed.seed_symbol('BBBUSDT') == 'disk_full'
    assert feed.build(T_NOW, features=['ret1'])['status'] == 'disk_full'


# ------------------------------------------------------------------------------------------------ seed (archive only)
def test_seed_uses_the_archive_loader_without_rest_and_a_restart_never_reseeds(tmp_path):
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess)
    seen = []

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        seen.append(use_rest_tail)
        return bars(2700, 5, end_t=end - HOUR)

    feed._loader = loader
    assert feed.needs_seed('AAAUSDT') and feed.seed_symbol('AAAUSDT') == 'seeded'
    assert seen == [False] and sess.calls == []
    assert len(feed.cache.load('AAAUSDT')) == config.FUTFEED_CACHE_BARS and not os.path.exists(os.path.join(feed.root, 'tmp_seed_AAAUSDT'))
    feed2, _ = make_feed(tmp_path, sess)                                         # "restart": new object, same directory
    feed2._loader = lambda *a, **k: pytest.fail('a complete cache must never be re-seeded')
    feed2.expected = ['AAAUSDT']
    assert not feed2.needs_seed('AAAUSDT') and feed2.seed_some(5) == 0


# ------------------------------------------------------------------------------------------------ REST backfill
def test_steady_state_with_ws_delivering_sends_zero_rest_requests(tmp_path):
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess)
    fill_cache(feed, ['AAAUSDT', 'BBBUSDT'])
    assert feed.backfill(T_NOW) == {'requests': 0, 'denied': None} and sess.calls == []


def test_a_gap_is_fetched_exactly_once_with_a_small_limit_never_2500_bars(tmp_path):
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(['AAAUSDT', 'BBBUSDT'])})
    feed, _ = make_feed(tmp_path, sess)
    fill_cache(feed, ['AAAUSDT'], end_t=T_NOW - 3 * HOUR)
    fill_cache(feed, ['BBBUSDT'])
    assert feed.backfill(T_NOW) == {'requests': 1, 'denied': None}
    (url, p), = sess.calls
    assert p['symbol'] == 'AAAUSDT' and p['startTime'] == T_NOW - 2 * HOUR and p['limit'] == 3 + 2 and FF.klines_weight(p['limit']) == 1
    assert feed.cache.last_t('AAAUSDT') == T_NOW and feed.cache.holes('AAAUSDT') == []


def test_a_ws_hole_is_backfilled_as_exactly_that_gap(tmp_path):
    sess = FakeSession({'AAAUSDT': bars(2700, 1)})
    feed, _ = make_feed(tmp_path, sess, symbols=('AAAUSDT',))
    a = bars(2600, 1)
    feed.cache.merge('AAAUSDT', a[np.r_[0:2400, 2403:2600]])                      # two bars never arrived, later ones did
    feed.dirty['AAAUSDT'] = int(a[2400, 0])
    feed.backfill(T_NOW)
    assert feed.cache.holes('AAAUSDT') == [] and len(sess.calls) == 1 and sess.calls[0][1]['startTime'] == int(a[2400, 0])


def test_unseeded_coins_are_not_a_rest_job(tmp_path):
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess)
    feed.cache.merge('AAAUSDT', bars(50, 1, end_t=T_NOW - 5 * HOUR))
    assert feed.backfill(T_NOW)['requests'] == 0 and sess.calls == []


def test_rest_calls_are_spread_never_a_burst(tmp_path):
    names = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT']
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(names)})
    feed, clock = make_feed(tmp_path, sess, symbols=names)
    fill_cache(feed, names, end_t=T_NOW - 2 * HOUR)
    stamps, orig = [], sess.get
    sess.get = lambda *a, **k: (stamps.append(clock()), orig(*a, **k))[1]
    feed.backfill(T_NOW)
    assert len(stamps) == 3 and all(b - a >= config.FUTFEED_REST_GAP_S - 1e-9 for a, b in zip(stamps, stamps[1:]))


def test_governor_budget_is_20_percent_per_minute_and_rolls():
    clock = Clock(1000)
    g = FF.Governor(per_min=480, limit=2400, clock=clock, backoff_fn=lambda: 0)
    for _ in range(480):
        assert g.check(1) is None
        g.charge(1)
    assert g.check(1) == 'budget'
    clock.t += 61
    assert g.check(1) is None
    assert config.FUTFEED_WEIGHT_PER_MIN * 5 == config.FUTFEED_WEIGHT_LIMIT


def test_self_pause_at_half_the_limit_until_the_minute_rolls(tmp_path):
    names = ['AAAUSDT', 'BBBUSDT']
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(names)}, headers={'X-MBX-USED-WEIGHT-1M': '1300'})
    feed, clock = make_feed(tmp_path, sess)
    fill_cache(feed, names, end_t=T_NOW - 2 * HOUR)
    res = feed.backfill(T_NOW)
    assert res['requests'] == 1 and res['denied'] == 'paused_high_usage' and len(sess.calls) == 1
    clock.t += 61
    sess.headers = {'X-MBX-USED-WEIGHT-1M': '10'}
    assert feed.backfill(T_NOW)['requests'] == 1


def test_a_429_or_418_aborts_the_hour_and_registers_the_shared_backoff(tmp_path):
    for code in (429, 418):
        with binance._BACKOFF_LOCK:
            binance._BACKOFF.clear()
        sess = FakeSession({}, status=code, headers={'Retry-After': '30'})
        feed, clock = make_feed(tmp_path / str(code), sess)
        fill_cache(feed, feed.expected, end_t=T_NOW - 2 * HOUR)
        res = feed.backfill(T_NOW)
        assert res['requests'] == 0 and res['denied'] == 'rate_limited' and len(sess.calls) == 1
        assert binance._BACKOFF[FF.GROUP]['code'] == code
        assert feed.gov.aborted_until >= (int(clock()) // 3600 + 1) * 3600          # until the next hour, not just Retry-After
        clock.t = (int(clock()) // 3600 + 1) * 3600 - 5
        n = len(sess.calls)
        assert feed.backfill(T_NOW)['requests'] == 0 and len(sess.calls) == n       # still nothing later in the same hour


# ------------------------------------------------------------------------------------------------ REQUIRED test 1
def test_REQUIRED_no_rest_call_while_a_fapi_backoff_is_active(tmp_path, monkeypatch):
    import requests
    names = ['AAAUSDT', 'BBBUSDT']
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(names)})
    feed, clock = make_feed(tmp_path, sess)
    feed.gov._backoff_fn = lambda: binance.backoff_remaining(FF.GROUP)           # the production wiring
    fill_cache(feed, names, end_t=T_NOW - 2 * HOUR)
    with binance._BACKOFF_LOCK:
        binance._BACKOFF[FF.GROUP] = {'until': time.time() + 600, 'hits': 1, 'alerted_at': 0.0, 'code': 429}
    monkeypatch.setattr(requests.Session, 'get', lambda *a, **k: pytest.fail('a real HTTP call was made'))
    assert feed.backfill(T_NOW) == {'requests': 0, 'denied': 'fapi_backoff'} and sess.calls == []
    with pytest.raises(FF.Denied):
        feed.rest.klines('AAAUSDT', T_NOW, 3)
    with pytest.raises(FF.Denied):
        feed.rest.exchange_info()
    assert sess.calls == [] and feed.rest.calls == []
    # the seed path is archive-only (not a REST call, no fapi weight) and stays allowed
    feed._loader = lambda sym, d, s, e, use_rest_tail=True: bars(10, 1, end_t=e - HOUR)
    assert feed.seed_symbol('CCCUSDT') == 'seeded'
    with binance._BACKOFF_LOCK:                                                   # ... and REST resumes the moment the back-off ends
        binance._BACKOFF[FF.GROUP]['until'] = time.time() - 1
    assert feed.backfill(T_NOW)['requests'] == 2


# ------------------------------------------------------------------------------------------------ REQUIRED test 2
ORDER_PATH_MODULES = ['execution', 'binance_execution', 'binance_live_execution', 'binance_account', 'account_sync', 'trades', 'telegram', 'bot']
FEED_MODULES = ['futfeed', 'futfeed_build']


def _imports(path):
    out = set()
    for n in ast.walk(ast.parse(open(path, encoding='utf-8').read())):
        if isinstance(n, ast.Import):
            out |= {a.name.split('.')[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module.split('.')[0])
    return out


def test_REQUIRED_the_feed_imports_nothing_from_the_order_path_and_the_order_path_nothing_from_the_feed():
    for m in FEED_MODULES:
        assert not (_imports(os.path.join(HERE, m + '.py')) & set(ORDER_PATH_MODULES)), m
    for m in ORDER_PATH_MODULES:
        if m != 'bot':                     # bot.main() starts the feed through ONE guarded call (pinned below)
            assert not (_imports(os.path.join(HERE, m + '.py')) & set(FEED_MODULES)), m


def test_REQUIRED_live_order_calls_are_never_gated_by_the_feed(tmp_path, monkeypatch):
    sent = []

    class LiveSession:
        def request(self, method, url, headers=None, timeout=None, params=None):
            sent.append((method, url.split('?')[0]))
            r = Resp(200, {'ok': True})
            r.text = '{"ok": true}'
            return r

    monkeypatch.setattr(ble, 'S', LiveSession())
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 's')
    feed, clock = make_feed(tmp_path, FakeSession(status=429, headers={'Retry-After': '3600'}))
    fill_cache(feed, ['AAAUSDT'], end_t=T_NOW - 2 * HOUR)
    feed.expected = ['AAAUSDT']
    feed.backfill(T_NOW)                                               # a 429: hour aborted + the shared fapi back-off registered
    feed.gov.paused_until = clock() + 3600                             # ... and paused, budget gone, feed stopped
    feed.stop.set()
    with binance._BACKOFF_LOCK:
        binance._BACKOFF[FF.GROUP]['until'] = time.time() + 3600
    assert feed.gov.check(1) is not None and binance.backoff_remaining(FF.GROUP) > 0
    # reads, the order write and the cancel all still go out: none of them consults the feed or its back-off
    ble._request('GET', '/fapi/v3/positionRisk')
    ble._request('POST', '/fapi/v1/order', {'symbol': 'AAAUSDT', 'side': 'SELL', 'type': 'MARKET', 'quantity': '1', 'reduceOnly': 'true'})
    ble._request('DELETE', '/fapi/v1/order', {'symbol': 'AAAUSDT', 'orderId': 1})
    assert [m for m, _ in sent] == ['GET', 'POST', 'DELETE']
    monkeypatch.setattr(FF, '_FEED', object())                          # a broken feed object changes nothing either
    ble._request('GET', '/fapi/v3/positionRisk')
    assert len(sent) == 4


def test_the_feed_never_signs_or_sends_an_order_and_uses_public_endpoints_only():
    src = ''.join(open(os.path.join(HERE, m + '.py'), encoding='utf-8').read() for m in FEED_MODULES)
    for forbidden in ('X-MBX-APIKEY', 'signature', 'hmac', 'timestamp', 'API_KEY', 'API_SECRET', 'TELEGRAM', '/fapi/v1/order', 'algoOrder', 'listenKey', 'reduceOnly'):
        assert forbidden not in src, forbidden
    assert set(re.findall(r"/fapi/v1/\w+", src)) <= {'/fapi/v1/klines', '/fapi/v1/exchangeInfo'}


# ------------------------------------------------------------------------------------------------ universe
def test_exchange_info_keeps_trading_crypto_perps_only(tmp_path, monkeypatch):
    def sym(name, ct='PERPETUAL', ut='COIN', status='TRADING', base=None):
        return {'symbol': name, 'contractType': ct, 'underlyingType': ut, 'status': status, 'quoteAsset': 'USDT', 'baseAsset': base or name[:-4],
                'filters': [{'filterType': 'PRICE_FILTER', 'tickSize': '0.01'}, {'filterType': 'LOT_SIZE', 'stepSize': '1'},
                            {'filterType': 'MIN_NOTIONAL', 'notional': '5'}]}
    raw = {'symbols': [sym('BTCUSDT'), sym('1000PEPEUSDT', base='1000PEPE'), sym('TSLAUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'), sym('XAUUSDT', ut='COMMODITY'),
                       sym('USDCUSDT'), sym('OLDUSDT', status='SETTLING'), sym('FAKEUSDT', 'TRADIFI_PERPETUAL', 'COIN'), sym('BTCUSDT_240628', 'CURRENT_QUARTER')]}
    feed, _ = make_feed(tmp_path)
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=4: raw)
    assert feed.refresh_universe() == ['1000PEPEUSDT', 'BTCUSDT']
    assert feed.info['1000PEPEUSDT'] == {'base': '1000PEPE', 'tick': 0.01, 'step_size': 1.0, 'min_notional': 5.0, 'futures': '1000PEPEUSDT'}


# ------------------------------------------------------------------------------------------------ child build
def synth_cache(feed, names, n=2600):
    for i, s in enumerate(names):
        feed.cache.merge(s, bars(n, 30 + i))


def test_child_build_equals_the_in_process_live_hour_and_take_returns_it(tmp_path):
    names = ['BTCUSDT'] + [f'C{i}USDT' for i in range(7)]
    feed, _ = make_feed(tmp_path, symbols=names)
    synth_cache(feed, names)
    feats = T.all_feature_names()
    res = feed.build(T_NOW, features=feats)
    assert res['status'] == 'ok' and res['coverage'] == 1.0, res
    got = feed.take(T_NOW, wait_s=0)
    assert got['status'] == 'ok'
    ref = U.live_hour({s: U.fill_gaps(feed.cache.load(s)[-config.WINDOW_BARS:])[0] for s in names}, T_NOW, feats)
    X = got['X']
    assert list(X['symbol']) == list(ref['symbol']) and len(X) >= 6
    assert np.array_equal(X[feats].to_numpy(np.float32), ref[feats].to_numpy(np.float32), equal_nan=True)
    assert np.array_equal(X['trade_ok'].to_numpy(), ref['trade_ok'].to_numpy()) and np.allclose(X['close'], ref['close'])
    assert set(got['info']) == set(X['symbol']) and got['info']['C0USDT']['tick'] == 0.01
    assert got['meta']['loaded'] == len(names) and got['meta']['seconds'] < config.FUTFEED_CHILD_TIMEOUT_S
    d = feed.data_fn(['C0USDT'], bars=120)['C0USDT']
    assert len(d) == 120 and {'time', 'open', 'high', 'low', 'close'} <= set(d.columns) and d.time.iloc[-1] == pd.Timestamp(T_NOW, unit='ms')


def test_coverage_guard_not_ready_and_bad_file(tmp_path):
    names = ['BTCUSDT'] + [f'C{i}USDT' for i in range(9)]
    feed, clock = make_feed(tmp_path, symbols=names)
    synth_cache(feed, names)
    for s in names[-2:]:                                                         # 2 of 10 coins have no bar for t -> coverage 0.8 < 0.9
        a = feed.cache.load(s)
        feed.cache.delete(s)
        feed.cache.merge(s, a[:-1])
    res = feed.build(T_NOW, features=T.all_feature_names())
    assert res['status'] == 'ok' and abs(res['coverage'] - 0.8) < 1e-9
    assert feed.take(T_NOW, wait_s=0)['status'] == 'low_coverage'
    t0 = clock()
    assert feed.take(T_NOW + HOUR, wait_s=30)['status'] == 'not_ready' and clock() - t0 >= 30        # waits (fake clock), never forever
    open(os.path.join(feed.root, f'x_{T_NOW + 2 * HOUR}.npz'), 'w').write('junk')
    open(os.path.join(feed.root, f'meta_{T_NOW + 2 * HOUR}.json'), 'w').write('{}')
    assert feed.take(T_NOW + 2 * HOUR, wait_s=0)['status'] == 'bad_file'


def test_child_environment_is_scrubbed_and_secrets_never_reach_it(tmp_path, monkeypatch):
    for k in ('TELEGRAM_BOT_TOKEN', 'BINANCE_LIVE_TRADE_API_SECRET', 'BINANCE_API_KEY', 'HEALTHCHECK_URL', 'BACKUP_CHAT_ID'):
        monkeypatch.setenv(k, LEAK)
    feed, _ = make_feed(tmp_path)
    env = feed._scrubbed_env()
    allowed = set(FF.CHILD_ENV_KEYS) | {'PYTHONHASHSEED', 'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'}
    assert set(env) <= allowed and LEAK not in ' '.join(env.values())
    names = ['BTCUSDT', 'C0USDT', 'C1USDT']
    feed2, _ = make_feed(tmp_path / 'b', symbols=names)
    synth_cache(feed2, names)
    captured, real = {}, subprocess.run
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: (captured.update(k), real(*a, **k))[1])
    assert feed2.build(T_NOW, features=T.all_feature_names())['status'] == 'ok'
    assert LEAK not in ' '.join(captured['env'].values()) and captured['timeout'] == config.FUTFEED_CHILD_TIMEOUT_S


def test_a_hung_child_is_killed_at_the_timeout_and_a_crashing_child_is_a_status_not_an_exception(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT'])
    monkeypatch.setattr(config, 'FUTFEED_CHILD_TIMEOUT_S', 2)
    monkeypatch.setattr(FF, 'HERE', str(tmp_path))
    (tmp_path / 'futfeed_build.py').write_text('import time\ntime.sleep(60)\n')
    t0 = time.time()
    assert feed.build(T_NOW, features=['ret1'])['status'] == 'timeout' and time.time() - t0 < 20
    (tmp_path / 'futfeed_build.py').write_text('raise SystemExit(7)\n')
    assert feed.build(T_NOW, features=['ret1'])['status'] == 'child_exit_7'
    assert feed.build(T_NOW, features=[])['status'] == 'no_features'


@pytest.mark.skipif(sys.platform == 'win32', reason='RLIMIT_AS is Linux-only')
def test_child_memory_cap_turns_an_oversized_build_into_a_failed_hour(tmp_path):
    names = ['BTCUSDT', 'C0USDT', 'C1USDT']
    feed, _ = make_feed(tmp_path, symbols=names)
    synth_cache(feed, names)
    res = feed.build(T_NOW, features=T.all_feature_names())
    assert res['status'] == 'ok'
    feed.cache.merge('C2USDT', bars(2600, 77))
    feed.expected.append('C2USDT')
    import config as C
    old = C.FUTFEED_CHILD_MEM_MB
    C.FUTFEED_CHILD_MEM_MB = 64                                                   # cannot even import pandas
    try:
        r = feed.build(T_NOW, features=T.all_feature_names())
    finally:
        C.FUTFEED_CHILD_MEM_MB = old
    assert r['status'].startswith('child_exit_')


# ------------------------------------------------------------------------------------------------ scheduler
def test_tick_waits_for_the_ws_then_backfills_and_builds_once_per_hour(tmp_path, monkeypatch):
    names = ['AAAUSDT', 'BBBUSDT']
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(names)})
    feed, clock = make_feed(tmp_path, sess)
    fill_cache(feed, names, end_t=T_NOW - HOUR)
    built = []
    monkeypatch.setattr(feed, 'build', lambda t, features=None: (built.append(t), {'status': 'ok'})[1])
    assert feed.tick(now_ms=T_NOW + HOUR + 5_000) == 'waiting_ws' and built == []              # t just closed, WS not yet delivered
    feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
    feed.handle_ws_message(kline_msg('BBBUSDT', T_NOW))
    assert feed.tick(now_ms=T_NOW + HOUR + 8_000) == 'built:ok' and built == [T_NOW] and sess.calls == []
    assert feed.tick(now_ms=T_NOW + HOUR + 9_000) == 'idle'
    feed2, _ = make_feed(tmp_path / 'b', sess)                                  # a coin the WS never delivered: backfilled after the grace period
    fill_cache(feed2, names, end_t=T_NOW - HOUR)
    feed2.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
    monkeypatch.setattr(feed2, 'build', lambda t, features=None: (built.append(t), {'status': 'ok'})[1])
    assert feed2.tick(now_ms=T_NOW + HOUR + 30_000) == 'waiting_ws'
    assert feed2.tick(now_ms=T_NOW + HOUR + (config.FUTFEED_BUILD_GRACE_S + 1) * 1000) == 'built:ok'
    assert len(sess.calls) == 1 and sess.calls[0][1]['symbol'] == 'BBBUSDT' and feed2.cache.last_t('BBBUSDT') == T_NOW


def test_feed_is_off_by_default_and_start_is_a_noop():
    assert config.FUTFEED_ENABLED is False
    FF._FEED = None
    FF.start()
    assert FF.get_feed() is None


def test_bot_starts_the_feed_only_from_main_behind_the_flag():
    src = open(os.path.join(HERE, 'bot.py'), encoding='utf-8').read()
    assert src.count('futfeed.start()') == 1 and src.index('futfeed.start()') > src.index('def main')


# ------------------------------------------------------------------------------------------------ review fixes (safety-reviewer, step 2)
def test_ws_handler_does_no_file_io_and_writes_are_batched_one_merge_per_coin(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT', 'BBBUSDT'], end_t=T_NOW - 2 * HOUR)
    merges = []
    orig = feed.cache.merge
    monkeypatch.setattr(feed.cache, 'merge', lambda sym, rows: (merges.append((sym, len(rows))), orig(sym, rows))[1])
    for t in (T_NOW - HOUR, T_NOW):
        for s in ('AAAUSDT', 'BBBUSDT'):
            feed.handle_ws_message(kline_msg(s, t))
    assert merges == []
    assert feed.flush_pending() == 2 and sorted(merges) == [('AAAUSDT', 2), ('BBBUSDT', 2)]
    assert feed.cache.last_t('AAAUSDT') == T_NOW


def test_shutdown_closes_the_sockets_not_just_the_flag():
    closed = []

    class W:
        def run(self):
            while not ws.stop.is_set():
                time.sleep(0.01)

        def close(self):
            closed.append(1)
            ws.stop.set()

    ws = FF.WsStreams(lambda raw: None, ws_factory=lambda url, cb: W(), sleep=lambda s: None)
    ws.start(['AAAUSDT', 'BBBUSDT'])
    deadline = time.time() + 5
    while len(ws._live) < 1 and time.time() < deadline:
        time.sleep(0.01)
    ws.shutdown()
    for t in ws._threads:
        t.join(5)
    assert closed and not any(t.is_alive() for t in ws._threads)


def test_a_seeded_cache_costs_no_file_loads_in_the_seed_loop(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT', 'BBBUSDT'])
    feed2, _ = make_feed(tmp_path)                                                # fresh object: the index is built by ONE load per coin
    loads = []
    real = np.load
    monkeypatch.setattr(np, 'load', lambda *a, **k: (loads.append(a), real(*a, **k))[1])
    assert feed2.seed_some(5) == 0 and len(loads) == 2
    for _ in range(50):
        assert feed2.seed_some(5) == 0
        feed2.coverage(T_NOW)
    assert len(loads) == 2


def test_pop_files_and_stale_seed_dirs_are_pruned_even_when_no_x_file_exists(tmp_path):
    feed, clock = make_feed(tmp_path)
    old_pop, new_pop = os.path.join(feed.root, 'pop_1.json'), os.path.join(feed.root, 'pop_2.json')
    seed_dir = os.path.join(feed.root, 'tmp_seed_AAAUSDT')
    for p in (old_pop, new_pop):
        open(p, 'w').close()
    os.makedirs(seed_dir)
    open(os.path.join(seed_dir, 'f'), 'w').close()
    for p in (old_pop, seed_dir):
        os.utime(p, (clock() - 5 * 3600, clock() - 5 * 3600))
    feed.prune()
    assert not os.path.exists(old_pop) and not os.path.exists(seed_dir) and os.path.exists(new_pop)


def test_symbol_names_are_validated_everywhere_they_become_paths(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path)
    for bad in ('../EVILUSDT', 'a/bUSDT', '', 'btcusdt', 'X' * 30 + 'USDT', 'BTCUSDC'):
        with pytest.raises(ValueError):
            feed.cache.path(bad)
    feed.expected = ['../EVILUSDT']
    feed.info = {'../EVILUSDT': {}}
    feed.handle_ws_message(kline_msg('../EVILUSDT', T_NOW))
    assert feed.flush_pending() == 0 and not os.path.exists(os.path.join(str(tmp_path), 'EVILUSDT.npy'))
    raw = {'symbols': [{'symbol': '../EVILUSDT', 'contractType': 'PERPETUAL', 'underlyingType': 'COIN', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'X', 'filters': []},
                       {'symbol': 'BTCUSDT', 'contractType': 'PERPETUAL', 'underlyingType': 'COIN', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'BTC', 'filters': []}]}
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=4: raw)
    assert feed.refresh_universe() == ['BTCUSDT']


def test_take_refuses_output_built_with_another_feature_list_and_build_replaces_old_files(tmp_path):
    names = ['BTCUSDT'] + [f'C{i}USDT' for i in range(4)]
    feed, _ = make_feed(tmp_path, symbols=names)
    synth_cache(feed, names)
    feats = T.all_feature_names()
    assert feed.build(T_NOW, features=feats)['status'] == 'ok'
    assert feed.take(T_NOW, wait_s=0, features=feats)['status'] == 'ok'
    assert feed.take(T_NOW, wait_s=0, features=feats[:-1])['status'] == 'stale_features'
    m0 = os.path.getmtime(os.path.join(feed.root, f'meta_{T_NOW}.json'))
    time.sleep(0.05)
    assert feed.build(T_NOW, features=feats[:-1])['status'] == 'ok'
    assert feed.take(T_NOW, wait_s=0, features=feats[:-1])['status'] == 'ok' and os.path.getmtime(os.path.join(feed.root, f'meta_{T_NOW}.json')) > m0


def test_holes_in_a_restarted_cache_go_back_to_the_backfill(tmp_path):
    sess = FakeSession({'AAAUSDT': bars(2700, 1)})
    feed, _ = make_feed(tmp_path, sess, symbols=('AAAUSDT',))
    a = bars(2600, 1)
    feed.cache.merge('AAAUSDT', a[np.r_[0:2000, 2003:2600]])
    feed2, _ = make_feed(tmp_path, sess, symbols=('AAAUSDT',))                      # restart: the in-memory dirty map is empty
    assert feed2.dirty == {} and feed2.scan_holes() == 1
    feed2.backfill(T_NOW)
    assert feed2.cache.holes('AAAUSDT') == [] and len(sess.calls) == 1


def test_five_consecutive_rest_errors_stop_the_pass(tmp_path):
    names = [f'C{i}USDT' for i in range(8)]

    class Boom(FakeSession):
        def get(self, url, params=None, timeout=None):
            self.calls.append((url, dict(params)))
            raise ConnectionError('down')

    sess = Boom()
    feed, _ = make_feed(tmp_path, sess, symbols=names)
    fill_cache(feed, names, end_t=T_NOW - 2 * HOUR)
    res = feed.backfill(T_NOW)
    assert res['denied'] == 'errors' and len(sess.calls) == 5


# ------------------------------------------------------------------------------------------------ review fixes (no-lookahead-reviewer, steps 2-3)
def test_a_young_coin_never_blocks_the_feed_is_seeded_once_and_still_gets_ws_hole_repairs(tmp_path):
    sess = FakeSession({'NEWUSDT': bars(1300, 3), 'AAAUSDT': bars(2700, 1)})
    feed, _ = make_feed(tmp_path, sess, symbols=('AAAUSDT', 'NEWUSDT'))
    fill_cache(feed, ['AAAUSDT'])
    calls = []

    def loader(sym, d, s, e, use_rest_tail=True):
        calls.append(sym)
        return bars(1200, 3, end_t=e - HOUR)                       # listed ~1200 h ago: the archive can never give 2500 bars

    feed._loader = loader
    assert feed.needs_seed('NEWUSDT') and feed.seed_some(5) == 0 and calls == ['NEWUSDT']      # 0 left: the loop proceeds to tick()
    assert feed.seed_some(5) == 0 and calls == ['NEWUSDT'] and feed.is_seeded('NEWUSDT')         # never asked twice in this process
    a = feed.cache.load('NEWUSDT')
    feed.cache.merge('NEWUSDT', a[:-1])
    feed.cache.delete('NEWUSDT')
    feed.cache.merge('NEWUSDT', a[:-3])                                                         # a young coin missing its last bars
    res = feed.backfill(feed.cache.last_t('AAAUSDT'))
    assert res['requests'] >= 1 and any(c[1]['symbol'] == 'NEWUSDT' for c in sess.calls)
    assert feed.coverage(T_NOW)[2] == 2                                                         # it counts in the coverage denominator (>= 1000 bars)


def test_data_fn_never_returns_bars_after_the_decision_hour_and_skips_a_coin_with_a_recent_hole(tmp_path):
    feed, _ = make_feed(tmp_path)
    fill_cache(feed, ['AAAUSDT'])
    d = feed.data_fn(['AAAUSDT'], bars=120, upto_ms=T_NOW - 5 * HOUR)['AAAUSDT']
    assert d.time.iloc[-1] == pd.Timestamp(T_NOW - 5 * HOUR, unit='ms') and len(d) == 120
    a = feed.cache.load('AAAUSDT')
    feed.cache.delete('BBBUSDT')
    feed.cache.merge('BBBUSDT', np.delete(a, 2590, axis=0))                                     # one missing hour 10 bars back
    assert 'BBBUSDT' not in feed.data_fn(['AAAUSDT', 'BBBUSDT'])
    assert 'AAAUSDT' in feed.data_fn(['AAAUSDT', 'BBBUSDT'])
