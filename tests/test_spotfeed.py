"""Spot kline WebSocket feed (spotfeed.py + its wiring in bot.py): frame parity with the REST path (bit for bit), closed candles only, holes/currency/young coins, universe and
prices from the mini-ticker, governed REST backfill that never sends inside a ban, audit counters + promotion checks, flag handling (off = untouched), isolation. No network."""
import os

import numpy as np
import pandas as pd
import pytest

import binance
import bot
import config
import futfeed as FF
import spotfeed as SF

H = 3_600_000
END = 1_794_988_800_000                          # a closed hour in the past (UTC)
NOW_S = (END + H) / 1000 + 200                   # 200 s after that hour closed: target_t == END


def rest_rows(sym_i, n, end_t=END, start_price=100.0):
    out = []
    for i in range(n):
        t = end_t - (n - 1 - i) * H
        p = start_price + sym_i + i * 0.01
        out.append([t, f'{p:.8f}', f'{p + 1:.8f}', f'{p - 1:.8f}', f'{p + 0.5:.8f}', f'{10 + i:.8f}', t + H - 1, f'{(10 + i) * p:.8f}', 100, '0', '0', '0'])
    return out


def to_cache(rows):
    return np.array([[float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[7])] for r in rows], dtype=np.float64)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    binance._BACKOFF.clear()
    clock = {'now': NOW_S}
    feed = SF.SpotFeed(root=str(tmp_path / 'spotcache'), clock=lambda: clock['now'], sleep=lambda s: None, fut_fn=lambda: None)
    e = type('E', (), {})()
    e.feed, e.clock, e.tmp = feed, clock, tmp_path
    return e


def seed(feed, sym, n=3000, end_t=END, i=0):
    feed.cache.merge(sym, to_cache(rest_rows(i, n, end_t)))
    feed._seed_tried.add(sym)


# ---------------------------------------------------------------- parity with the REST path
def test_the_feed_frame_equals_the_rest_frame_bit_for_bit(env, monkeypatch):
    rows = rest_rows(1, 3000)

    def fake_get(path, params=None, bases=None, tries=4):
        sel = [r for r in rows if params.get('endTime') is None or r[0] <= params['endTime']]
        return sel[-params['limit']:]
    monkeypatch.setattr(binance, '_get', fake_get)
    rest = binance.klines('AAAUSDT', config.WINDOW_BARS)
    seed(env.feed, 'AAAUSDT', 3000, i=1)
    fr = env.feed._feed_frame('AAAUSDT', END)
    pd.testing.assert_frame_equal(rest, fr, check_exact=True)
    assert list(fr.columns) == SF.FRAME_COLS + ['time'] and len(fr) == config.WINDOW_BARS and int(fr.open_time.iloc[-1]) == END


def test_a_ws_message_is_parsed_queued_flushed_and_idempotent(env):
    env.feed.set_population(['AAAUSDT'])
    seed(env.feed, 'AAAUSDT', 2600, end_t=END - H)
    k = {'e': 'kline', 's': 'AAAUSDT', 'k': {'t': END, 'i': '1h', 'x': True, 'o': '100.5', 'h': '101', 'l': '99', 'c': '100.7', 'v': '12.5', 'q': '1250.5'}}
    import json
    raw = json.dumps({'stream': 'aaausdt@kline_1h', 'data': k})
    env.feed.handle_ws_message(raw)
    env.feed.handle_ws_message(raw)                                             # the same closed candle twice
    env.feed.handle_ws_message(json.dumps({'data': dict(k, k=dict(k['k'], x=False))}))     # an OPEN candle is never accepted
    env.feed.handle_ws_message(json.dumps({'data': dict(k, s='ZZZUSDT')}))      # not in the population
    assert env.feed.flush_pending() == 1
    a = env.feed.cache.load('AAAUSDT')
    assert int(a[-1, 0]) == END and a[-1, 4] == 100.7 and len(a) == 2600 and env.feed.dirty == {}


def test_a_candle_after_a_hole_marks_the_coin_for_backfill_and_the_coin_is_not_served(env):
    env.feed.set_population(['AAAUSDT'])
    seed(env.feed, 'AAAUSDT', 2600, end_t=END - 3 * H)
    import json
    k = {'e': 'kline', 's': 'AAAUSDT', 'k': {'t': END, 'i': '1h', 'x': True, 'o': '1', 'h': '2', 'l': '0.5', 'c': '1.5', 'v': '3', 'q': '4'}}
    env.feed.handle_ws_message(json.dumps(k))
    env.feed.flush_pending()
    assert env.feed.dirty == {'AAAUSDT': END - 2 * H}
    assert env.feed._feed_frame('AAAUSDT', END) is None                         # last bar is current but there is a hole: REST decides


def test_current_complete_young_and_future_bars(env):
    f = env.feed
    seed(f, 'OKUSDT')
    assert f._feed_frame('OKUSDT', END) is not None
    seed(f, 'OLDUSDT', end_t=END - H)
    assert f._feed_frame('OLDUSDT', END) is None                                # one bar behind
    f.cache.merge('AHEADUSDT', to_cache(rest_rows(2, 3000, END + H)))
    f._seed_tried.add('AHEADUSDT')
    assert f._feed_frame('AHEADUSDT', END) is None                              # a bar beyond the last CLOSED hour never leaks into a frame
    f.cache.merge('NEWUSDT', to_cache(rest_rows(3, 300)))
    assert f._feed_frame('NEWUSDT', END) is None                                # young coin not yet seeded: incomplete
    f._seed_tried.add('NEWUSDT')
    fr = f._feed_frame('NEWUSDT', END)
    assert fr is not None and len(fr) == 300                                    # a seeded young coin is served with everything it has (REST returns the same)
    assert f._feed_frame('NOCACHEUSDT', END) is None and f._feed_frame('bad symbol', END) is None


def test_a_proven_empty_hole_does_not_block_a_coin(env):
    f = env.feed
    rows = rest_rows(1, 3000)
    del rows[1500]                                                              # an hour without trades
    f.cache.merge('HOLEUSDT', to_cache(rows))
    f._seed_tried.add('HOLEUSDT')
    assert f._feed_frame('HOLEUSDT', END) is None
    f._unhealable.add(('HOLEUSDT', rows[1499][0] + H))
    assert f._feed_frame('HOLEUSDT', END) is not None


def test_frames_keep_the_order_report_missing_and_count_coverage(env):
    f = env.feed
    for i, s in enumerate(['AAAUSDT', 'CCCUSDT']):
        seed(f, s, i=i)
    data, missing = f.frames(['CCCUSDT', 'BBBUSDT', 'AAAUSDT'])
    assert list(data) == ['CCCUSDT', 'AAAUSDT'] and missing == ['BBBUSDT']
    d = f._day()
    assert d['cycles'] == 1 and d['served'] == 2 and d['warm_cycles'] == 1 and abs(d['warm_min'] - 2 / 3) < 1e-9 and d['cov_min'] == 1.0     # right after the start: warm-up, not check 2


# ---------------------------------------------------------------- bot._fetch_market
class FakeFeed:
    def __init__(self, serve):
        self.serve, self.pop, self.audit = serve, None, []

    def set_population(self, s):
        self.pop = list(s)

    def frames(self, symbols):
        return ({s: self.serve[s] for s in symbols if s in self.serve}, [s for s in symbols if s not in self.serve])

    def audit_frames(self, data, symbols, rest_failed=False):
        self.audit.append((sorted(data), rest_failed))


def df(tag):
    return pd.DataFrame({'open_time': [float(tag)], 'close': [float(tag)]})


def test_off_calls_fetch_all_only(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'off')
    calls = []
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: calls.append(list(syms)) or {s: df(1) for s in syms})
    assert list(bot._fetch_market(['A', 'B'])) == ['A', 'B'] and calls == [['A', 'B']]
    assert bot._spot_feed() is None


def test_audit_lets_rest_drive_and_only_compares(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'audit')
    ff = FakeFeed({'A': df(9)})
    monkeypatch.setattr(bot, '_spot_feed', lambda: ff)
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: {s: df(1) for s in syms})
    out = bot._fetch_market(['A', 'B'])
    assert all(out[s].close.iloc[0] == 1.0 for s in out) and ff.audit == [(['A', 'B'], False)] and ff.pop == ['A', 'B']


def test_on_serves_from_the_feed_and_asks_rest_only_for_the_rest_in_symbol_order(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    ff = FakeFeed({'A': df(9), 'C': df(9)})
    monkeypatch.setattr(bot, '_spot_feed', lambda: ff)
    asked = []
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: asked.append(list(syms)) or {s: df(1) for s in syms})
    bot.FETCH_STATE.update(aborted=False, reason=None)
    out = bot._fetch_market(['A', 'B', 'C', 'D'])
    assert list(out) == ['A', 'B', 'C', 'D'] and asked == [['B', 'D']]
    assert out['A'].close.iloc[0] == 9.0 and out['B'].close.iloc[0] == 1.0


def test_on_with_everything_served_sends_no_rest_at_all(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    monkeypatch.setattr(bot, '_spot_feed', lambda: FakeFeed({'A': df(9), 'B': df(9)}))
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: (_ for _ in ()).throw(AssertionError('REST used although the feed served everything')))
    assert list(bot._fetch_market(['A', 'B'])) == ['A', 'B']


def _abort(syms):
    bot.FETCH_STATE.update(aborted=True, reason='rate-limited (418) on spot')
    return {}


def test_a_ban_on_the_rest_remainder_is_tolerated_only_with_btc_and_enough_coverage(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    served = {f'S{i}USDT': df(9) for i in range(99)}
    served['BTCUSDT'] = df(9)
    syms = ['BTCUSDT'] + [f'S{i}USDT' for i in range(99)] + ['MISSUSDT']
    monkeypatch.setattr(bot, '_spot_feed', lambda: FakeFeed(served))
    monkeypatch.setattr(bot, '_must_have_frames', lambda: {'BTCUSDT'})
    monkeypatch.setattr(bot, 'fetch_all', _abort)
    bot.FETCH_STATE.update(aborted=False, reason=None)
    out = bot._fetch_market(syms)
    assert len(out) == 100 and bot.FETCH_STATE['aborted'] is False                    # 100/101 = 99% >= 98%: the cycle goes on
    served2 = {f'S{i}USDT': df(9) for i in range(10)}
    monkeypatch.setattr(bot, '_spot_feed', lambda: FakeFeed(served2))
    monkeypatch.setattr(bot, '_must_have_frames', lambda: {'BTCUSDT'})
    bot.FETCH_STATE.update(aborted=False, reason=None)
    bot._fetch_market(['BTCUSDT'] + list(served2) + ['XUSDT'])
    assert bot.FETCH_STATE['aborted'] is True                                           # no BTC / low coverage: degraded exactly as before


def test_a_feed_that_raises_falls_back_to_rest_for_everything(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')

    class Boom(FakeFeed):
        def frames(self, symbols):
            raise RuntimeError('x')
    monkeypatch.setattr(bot, '_spot_feed', lambda: Boom({}))
    monkeypatch.setattr(bot, 'fetch_all', lambda syms: {s: df(1) for s in syms})
    assert list(bot._fetch_market(['A', 'B'])) == ['A', 'B']


# ---------------------------------------------------------------- universe + prices
RAW_INFO = {'symbols': [
    {'symbol': 'AAAUSDT', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'AAA', 'filters': [{'filterType': 'PRICE_FILTER', 'tickSize': '0.01'}]},
    {'symbol': 'BBBUSDT', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'BBB', 'filters': [{'filterType': 'PRICE_FILTER', 'tickSize': '0.001'}]},
    {'symbol': 'CCCUSDT', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'CCC', 'filters': [{'filterType': 'PRICE_FILTER', 'tickSize': '0.1'}]},
    {'symbol': 'USDCUSDT', 'status': 'TRADING', 'quoteAsset': 'USDT', 'baseAsset': 'USDC', 'filters': []},
    {'symbol': 'OLDUSDT', 'status': 'BREAK', 'quoteAsset': 'USDT', 'baseAsset': 'OLD', 'filters': []}]}
FUT = {'AAA': {'symbol': 'AAAUSDT', 'step_size': 1.0, 'min_notional': 5.0}, 'BBB': {'symbol': 'BBBUSDT', 'step_size': 1.0, 'min_notional': 5.0},
       'BTC': {'symbol': 'BTCUSDT', 'step_size': 0.001, 'min_notional': 5.0}}
QV = {'AAAUSDT': 9e6, 'BBBUSDT': 6e6, 'CCCUSDT': 8e6, 'USDCUSDT': 9e9}


def mini(qv):
    import json
    return json.dumps([{'s': s, 'c': '1.5', 'q': str(v), 'E': 1} for s, v in qv.items()])


def test_the_universe_from_the_stream_equals_the_rest_universe(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', True)
    monkeypatch.setattr(binance, 'futures_bases', lambda: FUT)
    env.feed._fut_fn = lambda: FUT
    env.feed.info = binance.parse_spot_info(RAW_INFO)
    env.feed.handle_ticker_message(mini(QV))
    tick24 = [{'symbol': s, 'quoteVolume': str(v)} for s, v in QV.items()]
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=4: RAW_INFO if 'exchangeInfo' in path else tick24)
    rest_rows_ = binance.universe()
    assert env.feed.universe() == rest_rows_ and [r['symbol'] for r in rest_rows_] == ['AAAUSDT', 'BBBUSDT', 'BTCUSDT']
    assert {'USDCUSDT', 'OLDUSDT', 'CCCUSDT'}.isdisjoint(r['symbol'] for r in rest_rows_)         # stable / not trading / no perpetual


def test_universe_is_none_when_the_stream_or_the_info_is_not_ready_and_prices_follow_freshness(env):
    assert env.feed.universe() is None and env.feed.prices() is None
    env.feed.info = binance.parse_spot_info(RAW_INFO)
    env.feed.handle_ticker_message(mini(QV))
    env.feed.tick_at = env.clock['now']
    assert env.feed.universe() is not None and env.feed.prices()['AAAUSDT'] == 1.5
    env.clock['now'] += SF.TICK_MAX_AGE_S + 1
    assert env.feed.universe() is None and env.feed.prices() is None


def test_audit_universe_counts_differences_and_boundary_flicker(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    env.feed.info = binance.parse_spot_info(RAW_INFO)
    env.feed.handle_ticker_message(mini({'AAAUSDT': 9e6, 'BBBUSDT': 6e6, 'CCCUSDT': 5.05e6}))
    env.feed.tick_at = env.clock['now']
    BTC = dict(symbol='BTCUSDT', qv=0)                                             # universe() always adds BTC (both paths)
    same = [dict(symbol='AAAUSDT', qv=9e6), dict(symbol='BBBUSDT', qv=6e6), dict(symbol='CCCUSDT', qv=5.05e6), BTC]
    r = env.feed.audit_universe(same)
    assert r['diff'] == [] and env.feed._day()['uni_checks'] == 1 and env.feed._day()['uni_diff'] == 0
    flicker = [same[0], same[1], BTC]                                              # REST saw CCC just under the 5M line, the stream just over: boundary only
    r = env.feed.audit_universe(flicker)
    assert r['diff'] == ['CCCUSDT'] and r['boundary_only'] is True
    real = [same[0], same[1], BTC, dict(symbol='ZZZUSDT', qv=2e7)]
    r = env.feed.audit_universe(real)
    assert r['boundary_only'] is False and set(r['diff']) == {'CCCUSDT', 'ZZZUSDT'}
    d = env.feed._day()
    assert d['uni_checks'] == 3 and d['uni_diff'] == 2 and d['uni_boundary'] == 1


def _uni_world(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    env.feed.info = binance.parse_spot_info(RAW_INFO)
    env.feed.handle_ticker_message(mini({'AAAUSDT': 9e6, 'BBBUSDT': 6e6}))
    env.feed.tick_at = env.clock['now']
    BTC = dict(symbol='BTCUSDT', qv=0)
    return [dict(symbol='AAAUSDT', qv=9e6), dict(symbol='BBBUSDT', qv=6e6), BTC]


def test_universe_audit_waits_for_warm_up_when_the_flag_is_on_and_is_unchanged_when_off(env, monkeypatch):
    rest = _uni_world(env, monkeypatch)
    real = rest + [dict(symbol='ZZZUSDT', qv=2e7)]
    assert config.SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM is False                               # default off: the audit runs at once, as before
    assert env.feed.audit_universe(real)['boundary_only'] is False and env.feed._day()['uni_checks'] == 1
    monkeypatch.setattr(config, 'SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM', True)
    assert env.feed.audit_universe(real) is None                                           # just started, no warm cycle yet: no check, no difference counted
    d = env.feed._day()
    assert d['uni_checks'] == 1 and d['uni_diff'] == 1 and d['uni_warm_skips'] == 1
    env.feed._warm = True                                                                  # the first cycle at the coverage line (check 2's rule)
    assert env.feed.audit_universe(real)['boundary_only'] is False and env.feed._day()['uni_checks'] == 2


def test_universe_audit_also_starts_after_the_warm_up_time_limit(env, monkeypatch):
    rest = _uni_world(env, monkeypatch)
    monkeypatch.setattr(config, 'SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM', True)
    assert env.feed.audit_universe(rest) is None
    env.clock['now'] += SF.WARMUP_MAX_S                                                    # a feed that never warms is audited after the same limit check 2 uses
    env.feed.handle_ticker_message(mini({'AAAUSDT': 9e6, 'BBBUSDT': 6e6}))
    env.feed.tick_at = env.clock['now']
    assert env.feed.audit_universe(rest)['diff'] == [] and env.feed._day()['uni_checks'] == 1


def test_a_universe_difference_logs_both_volumes_per_coin(env, monkeypatch, caplog):
    rest = _uni_world(env, monkeypatch)
    real = rest + [dict(symbol='ZZZUSDT', qv=2e7)]
    with caplog.at_level('WARNING', logger='spotfeed'):
        env.feed.audit_universe(real)
    msg = next(r.getMessage() for r in caplog.records if 'universe audit difference' in r.getMessage())
    assert 'REAL' in msg and 'ZZZUSDT rest_qv=20000000.0 feed_qv=None' in msg
    caplog.clear()
    with caplog.at_level('WARNING', logger='spotfeed'):
        env.feed.audit_universe(rest)                                                      # no difference: nothing logged
    assert not [r for r in caplog.records if 'universe audit difference' in r.getMessage()]


def test_exchange_info_is_asked_once_a_day_and_the_stale_copy_survives_a_failure(env, monkeypatch):
    f = env.feed
    calls = []
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=4: calls.append(path) or RAW_INFO)
    assert f.info_due() and f.refresh_info() is True and set(f.info) == {'AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'USDCUSDT'} and calls == ['/api/v3/exchangeInfo']
    assert not f.info_due()
    env.clock['now'] += 25 * 3600
    assert f.info_due()
    monkeypatch.setattr(binance, '_get', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down')))
    assert f.refresh_info() is False and set(f.info) >= {'AAAUSDT'} and f.info_error == 'RuntimeError'          # the universe is never emptied by a failed refresh
    again = SF.SpotFeed(root=str(env.tmp / 'spotcache'), clock=lambda: env.clock['now'], sleep=lambda s: None)
    assert set(again.info) >= {'AAAUSDT'}                                                                       # a restart reads the cached copy


# ---------------------------------------------------------------- governed REST backfill
class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._b, self.headers = status, body or [], headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        return self._b


def test_backfill_fetches_exactly_the_missing_bars_within_the_budget(env, monkeypatch):
    f = env.feed
    f.set_population(['AAAUSDT'])
    seed(f, 'AAAUSDT', 2600, end_t=END - 2 * H)
    monkeypatch.setattr(f.rest.S, 'get', lambda url, params=None, timeout=0: Resp(200, rest_rows(0, 3, END)[-2:] if params['startTime'] == END - H else [], {'X-MBX-USED-WEIGHT-1M': '100'}))
    res = f.backfill(END, max_seconds=5)
    assert res == {'requests': 1, 'denied': None} and f.cache.last_t('AAAUSDT') == END
    assert f.rest.calls == [('/api/v3/klines', {'symbol': 'AAAUSDT', 'interval': '1h', 'startTime': END - H, 'limit': 4})]


def test_a_418_aborts_the_hour_registers_the_shared_ban_and_nothing_more_is_sent(env, monkeypatch):
    f = env.feed
    f.set_population(['AAAUSDT', 'BBBUSDT'])
    for s in f.population:
        seed(f, s, 2600, end_t=END - H)
    sent = []
    monkeypatch.setattr(f.rest.S, 'get', lambda url, params=None, timeout=0: sent.append(params['symbol']) or Resp(418, [], {'Retry-After': '600', 'X-MBX-USED-WEIGHT-1M': '846'}))
    monkeypatch.setattr(binance, 'BAN_NOTIFIER', None)
    res = f.backfill(END, max_seconds=5)
    assert res['denied'] == 'rate_limited' and sent == ['AAAUSDT']                       # the second coin was never asked
    assert binance.backoff_remaining('spot') > 500
    assert f.backfill(END, max_seconds=5)['requests'] == 0 and sent == ['AAAUSDT']       # inside the ban nothing leaves the process
    assert f._day()['ban_gaps'] == 2                                                      # both passes ended with coins behind because of the ban


def test_high_used_weight_pauses_the_feed_for_the_rest_of_the_minute(env, monkeypatch):
    f = env.feed
    f.set_population(['AAAUSDT', 'BBBUSDT'])
    for s in f.population:
        seed(f, s, 2600, end_t=END - H)
    sent = []
    monkeypatch.setattr(f.rest.S, 'get', lambda url, params=None, timeout=0: sent.append(params['symbol']) or Resp(200, rest_rows(0, 2, END), {'X-MBX-USED-WEIGHT-1M': '3500'}))
    res = f.backfill(END, max_seconds=5)
    assert res['denied'] == 'paused_high_usage' and sent == ['AAAUSDT']


def test_the_weight_budget_per_minute_is_enforced(env, monkeypatch):
    f = env.feed
    monkeypatch.setattr(config, 'SPOTFEED_WEIGHT_PER_MIN', 4)
    f.gov.per_min = 4
    f.set_population(['AAAUSDT', 'BBBUSDT', 'CCCUSDT'])
    for s in f.population:
        seed(f, s, 2600, end_t=END - H)
    monkeypatch.setattr(f.rest.S, 'get', lambda url, params=None, timeout=0: Resp(200, rest_rows(0, 2, END), {}))
    res = f.backfill(END, max_seconds=5)
    assert res == {'requests': 2, 'denied': 'budget'}                                     # 2 requests x weight 2 = the 4 weight/min budget


# ---------------------------------------------------------------- seeding from the SPOT archive
def test_spot_archive_urls_microsecond_timestamps_and_no_rest(env):
    urls = []
    start = END - 100 * H

    def fetch(url):
        urls.append(url)
        if 'monthly' in url:
            return None
        t0 = END - 100 * H
        return to_cache(rest_rows(0, 100, END))[:, :] if 'daily' in url and url.endswith('2026-11-10.zip') else None
    a = SF.load_spot_archive('AAAUSDT', start, END + H, fetch=fetch)
    assert all('/data/spot/' in u and '/data/futures/' not in u for u in urls) and any('daily' in u for u in urls)
    assert len(a) == 0 or a.shape[1] == 7
    from futures_data import _parse_klines_csv
    us = (str(END * 1000) + ',1,2,0.5,1.5,3,0,4,5,6,7,8\n').encode()
    assert int(_parse_klines_csv(us)[0, 0]) == END                                        # the newer archive files carry microseconds: normalised to ms


def test_seeding_fills_the_cache_and_a_young_coin_is_marked_tried(env):
    f = env.feed
    f.set_population(['AAAUSDT', 'NEWUSDT'])
    arrays = {'AAAUSDT': to_cache(rest_rows(1, 3000)), 'NEWUSDT': to_cache(rest_rows(2, 120))}
    f._archive_fn = lambda url: None
    f.rest.klines = lambda sym, start, limit: arrays[sym][:1]                    # the exchange's first bar (young-coin verification)
    import spotfeed
    orig = spotfeed.load_spot_archive
    spotfeed.load_spot_archive = lambda sym, start, end, fetch=None: arrays[sym]
    try:
        assert f.seed_symbol('AAAUSDT', now_ms=END + H) == 'seeded' and f.seed_symbol('NEWUSDT', now_ms=END + H) == 'seeded'
    finally:
        spotfeed.load_spot_archive = orig
    assert f.is_seeded('AAAUSDT') and f.is_seeded('NEWUSDT') and not f.needs_seed('NEWUSDT')
    assert SF.SpotFeed(root=str(env.tmp / 'spotcache'), clock=lambda: env.clock['now']).is_seeded('NEWUSDT')      # persisted: a restart does not re-ask


# ---------------------------------------------------------------- audit + promotion + status
def test_audit_frames_counts_equal_and_different_coins_and_coverage(env):
    f = env.feed
    for i, s in enumerate(['BTCUSDT', 'AAAUSDT', 'BBBUSDT']):
        seed(f, s, i=i)
    rest = {s: SF.frame_from(to_cache(rest_rows(i, 3000))) for i, s in enumerate(['BTCUSDT', 'AAAUSDT', 'BBBUSDT'])}
    rest['BBBUSDT'] = rest['BBBUSDT'].copy()
    rest['BBBUSDT'].loc[100, 'close'] += 1e-9                                           # one tiny difference anywhere is a difference
    alerts = []
    f.alert_fn = alerts.append
    r = f.audit_frames(rest, ['BTCUSDT', 'AAAUSDT', 'BBBUSDT', 'CCCUSDT'])
    assert r['ready'] == 3 and r['compared'] == 3 and r['diffs'] == ['BBBUSDT'] and abs(r['coverage'] - 0.75) < 1e-9
    d = f._day()
    assert d['compared'] == 3 and d['diff'] == 1 and len(alerts) == 1
    f.audit_frames(rest, ['BTCUSDT', 'AAAUSDT', 'BBBUSDT'])
    assert len(alerts) == 1                                                              # one alert per kind per process


def _days(f, n, **over):
    for i in range(n):
        f.days[f'2026-11-{10 + i:02d}'] = dict(dict(cycles=24, compared=240, diff=0, cov_sum=24 * 0.995, cov_min=0.99, uni_checks=4, uni_diff=0, uni_boundary=0, ban_gaps=0,
                                                   rest_ban_cycles=0, served=0), **over)


def test_promotion_needs_seven_days_and_all_four_checks(env):
    f = env.feed
    _days(f, 6)
    assert f.promotion()['ready'] is False and f.promotion()['days'] == 6
    _days(f, 7)
    p = f.promotion()
    assert p['ready'] is True and p['checks'] == (True, True, True, True)
    for field, val, idx in (('diff', 1, 0), ('cov_min', 0.97, 1), ('uni_diff', 1, 2), ('ban_gaps', 1, 3)):
        _days(f, 7)
        f.days['2026-11-12'][field] = val
        pr = f.promotion()
        assert pr['ready'] is False and pr['checks'][idx] is False and sum(pr['checks']) == 3, field


def test_a_boundary_only_universe_difference_does_not_fail_check_3(env):
    f = env.feed
    _days(f, 7, uni_diff=2, uni_boundary=2)
    assert f.promotion()['checks'][2] is True
    _days(f, 7, uni_diff=2, uni_boundary=1)
    assert f.promotion()['checks'][2] is False


def test_days_with_too_few_comparisons_do_not_count(env):
    f = env.feed
    _days(f, 7, compared=3)
    assert f.promotion()['days'] == 0 and f.promotion()['ready'] is False


def test_status_text_exact(env, monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'audit')
    f = env.feed
    _days(f, 7)
    f.population = ['A' + 'USDT'] * 0 + ['AAAUSDT', 'BBBUSDT']
    f.last_audit = dict(ready=2, symbols=2, compared=2, diffs=[])
    seed(f, 'AAAUSDT')
    assert f.status_text() == ('🛰 <b>فيد السبوت</b> (الوضع: audit)\n'
                               'ملفات الكاش / العملات المتابَعة: 1 / 2 | WS: 0 عملة | آخر تيكر: ؟\n'
                               'آخر دورة: تغطية 2/2 | قورنت 2 | مختلفة 0\n'
                               'التدقيق (آخر 7 أيام فيها بيانات): 7/7 يوم\n'
                               '✅ 1. الشموع المقفولة مطابقة لـ REST: قورنت 1680 | مختلفة 0\n'
                               '✅ 2. التغطية ≥ 98%: أقل تغطية 99.0%\n'
                               '   إحماء بعد التشغيل (مش محسوب في الفحص 2): 0 دورة | أقل تغطية ؟\n'
                               '✅ 3. اختيار العملات مطابق (24h quote volume مقابل ticker/24hr): فحوصات 28 | اختلافات حقيقية 0\n'
                               '✅ 4. مفيش فجوات بسبب حظر: 0\n'
                               '✅ جاهز للتحويل من audit إلى on')


def test_the_spotfeed_command_is_owner_only_and_reports_off(monkeypatch):
    import telegram
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    monkeypatch.setattr(config, 'SPOT_FEED', 'off')
    bot.handle_message({'text': '/spotfeed', 'from': {'id': 999}})
    assert sent == []
    bot.handle_message({'text': '/spotfeed', 'from': {'id': 111}})
    assert sent == ['🛰 فيد السبوت مقفول (SPOT_FEED=off).']


# ---------------------------------------------------------------- the flag, ws wiring, isolation
def test_flag_defaults_and_strict_parsing(monkeypatch):
    assert config.SPOT_FEED == 'off' and 'SPOT_FEED' in config.FEATURE_FLAGS
    monkeypatch.setenv('SPOT_FEED', 'On')
    assert config._mode('SPOT_FEED', ('off', 'audit', 'on'), 'off') == 'on'
    monkeypatch.setenv('SPOT_FEED', 'both')
    assert config._mode('SPOT_FEED', ('off', 'audit', 'on'), 'off') == 'off'            # an unknown value is never guessed


def test_off_starts_nothing(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'off')
    monkeypatch.setattr(SF, '_FEED', None)
    assert SF.start() is None and SF.get_feed() is None and SF._FEED is None


def test_the_kline_streams_use_the_spot_market_data_host_and_the_ticker_stream_url(env):
    urls = []

    class Conn:
        def __init__(self, url):
            urls.append(url)

        def run(self):
            return None

        def close(self):
            pass
    f = SF.SpotFeed(root=str(env.tmp / 'sc2'), clock=lambda: env.clock['now'], sleep=lambda s: None, ws_factory=lambda url, cb: Conn(url))
    f.set_population(['BTCUSDT', 'AAAUSDT'])
    f.ensure_ws()
    import time
    time.sleep(0.3)
    f.ws.shutdown()
    assert urls and all(u.startswith(config.SPOT_WS_BASE.rstrip('/') + '/stream?streams=') and 'fstream' not in u for u in urls)
    assert 'aaausdt@kline_1h' in urls[0] and 'btcusdt@kline_1h' in urls[0]


def test_isolation_no_order_path_imports_and_only_closed_candles():
    src = open(SF.__file__, encoding='utf-8').read()
    for bad in ('import execution', 'import trades', 'import telegram', 'import bot', 'import account_sync', 'binance_execution', 'binance_live_execution', 'new_order'):
        assert bad not in src, bad
    assert "k[6] < now_ms" in src and "FF.parse_closed_kline" in src                      # REST rows are filtered on their close time; the WS only passes x == true


# ---------------------------------------------------------------- review fixes
def test_a_tolerated_ban_needs_every_open_position_and_every_train_coin(monkeypatch):
    monkeypatch.setattr(config, 'SPOT_FEED', 'on')
    served = {f'S{i}USDT': df(9) for i in range(99)}
    served['BTCUSDT'] = df(9)
    syms = ['BTCUSDT'] + [f'S{i}USDT' for i in range(99)] + ['MISSUSDT']
    monkeypatch.setattr(bot, '_spot_feed', lambda: FakeFeed(served))
    monkeypatch.setattr(bot, 'fetch_all', _abort)
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, open=[{'symbol': 'MISSUSDT'}]))
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', ['S1'])
    bot.FETCH_STATE.update(aborted=False, reason=None)
    bot._fetch_market(syms)
    assert bot.FETCH_STATE['aborted'] is True                                       # an open position's coin is missing: the cycle degrades as before
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, open=[{'symbol': 'S2USDT'}]))
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', ['S1', 'MISS'])
    bot.FETCH_STATE.update(aborted=False, reason=None)
    bot._fetch_market(syms)
    assert bot.FETCH_STATE['aborted'] is True                                       # a train reference coin is missing (xs ranks)
    monkeypatch.setattr(config, 'TRAIN_SYMBOLS', ['S1'])
    bot.FETCH_STATE.update(aborted=False, reason=None)
    bot._fetch_market(syms)
    assert bot.FETCH_STATE['aborted'] is False


def test_the_daily_archive_loop_skips_days_before_a_mid_month_listing():
    got = []

    def fetch(url):
        got.append(url)
        if 'monthly' in url:
            return None
        return to_cache(rest_rows(0, 24, END))[:24] if url.endswith('2026-11-16.zip') or url.endswith('2026-11-17.zip') else None
    start = END - 20 * 24 * H
    a = SF.load_spot_archive('NEWUSDT', start, END + H, fetch=fetch)
    assert len(a) > 0 and any(u.endswith('2026-11-01.zip') for u in got)                 # it walked past the days before the listing instead of stopping at day 1


def test_a_young_coin_is_served_only_after_its_first_bar_is_verified(env, monkeypatch):
    f = env.feed
    arr = to_cache(rest_rows(2, 300))
    monkeypatch.setattr(SF, 'load_spot_archive', lambda sym, start, end, fetch=None: arr)
    f.rest.klines = lambda sym, start, limit: (_ for _ in ()).throw(FF.Denied('hour_aborted'))
    assert f.seed_symbol('NEWUSDT', now_ms=END + H) == 'unverified' and 'NEWUSDT' not in f._seed_tried
    assert f._feed_frame('NEWUSDT', END) is None and not f.needs_seed('NEWUSDT')              # cooling down, not hammered every tick
    env.clock['now'] += 3601
    assert f.needs_seed('NEWUSDT')
    f.rest.klines = lambda sym, start, limit: arr[:1] - np.array([[H, 0, 0, 0, 0, 0, 0]])     # the exchange has an EARLIER first bar: the archive is truncated
    assert f.seed_symbol('NEWUSDT', now_ms=END + H) == 'incomplete' and f._feed_frame('NEWUSDT', END) is None
    env.clock['now'] += 3601
    f.rest.klines = lambda sym, start, limit: arr[:1]
    assert f.seed_symbol('NEWUSDT', now_ms=END + H) == 'seeded' and f._feed_frame('NEWUSDT', END) is not None


def test_exchange_info_failures_back_off_instead_of_retrying_every_tick(env, monkeypatch):
    f = env.feed
    calls = []
    monkeypatch.setattr(binance, '_get', lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(RuntimeError('503')))
    assert f.info_due() and f.refresh_info() is False
    assert not f.info_due()                                                          # 5 minute cooldown
    env.clock['now'] += 301
    assert f.info_due() and f.refresh_info() is False
    env.clock['now'] += 301
    assert not f.info_due()                                                          # the second failure doubled it
    assert len(calls) == 2


def test_the_stream_may_choose_the_universe_only_with_enough_fresh_coverage(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    f = env.feed
    f.info = binance.parse_spot_info(RAW_INFO)                                       # 4 symbols
    f.handle_ticker_message(mini({'AAAUSDT': 9e6}))                                  # one message with ONE coin (the first second of a stream)
    assert f.universe() is None                                                      # 1 of 4 < 50 %: REST decides
    f.handle_ticker_message(mini({'BBBUSDT': 6e6, 'CCCUSDT': 8e6}))
    assert f.universe() is not None
    env.clock['now'] += SF.TICK_SYMBOL_MAX_AGE_S + 1
    f.handle_ticker_message(mini({'AAAUSDT': 9e6}))
    assert f.universe() is None                                                      # the other entries aged out (a coin that stopped trading keeps no volume)


def test_prices_need_every_required_symbol_fresh(env):
    f = env.feed
    f.handle_ticker_message(mini({'AAAUSDT': 1, 'BBBUSDT': 1}))
    assert f.prices(['AAAUSDT'])['AAAUSDT'] == 1.5 and f.prices(['AAAUSDT', 'ZZZUSDT']) is None
    env.clock['now'] += SF.PRICE_MAX_AGE_S + 1
    f.handle_ticker_message(mini({'AAAUSDT': 1}))
    assert f.prices(['AAAUSDT']) is not None and f.prices(['BBBUSDT']) is None


def test_the_ticker_snapshot_survives_a_restart(env):
    f = env.feed
    f.handle_ticker_message(mini(QV))
    f.save_ticker()
    again = SF.SpotFeed(root=str(env.tmp / 'spotcache'), clock=lambda: env.clock['now'], sleep=lambda s: None)
    assert set(again.tick) >= {'AAAUSDT', 'BBBUSDT'} and again.ticker_fresh()


def test_an_unseen_hole_is_found_by_the_hourly_scan_and_healed_and_an_empty_answer_blesses_nothing(env, monkeypatch):
    f = env.feed
    f.set_population(['AAAUSDT'])
    rows = rest_rows(1, 2600)
    hole_t = rows[1000][0]
    del rows[1000]
    f.cache.merge('AAAUSDT', to_cache(rows))
    f._seed_tried.add('AAAUSDT')
    assert f._feed_frame('AAAUSDT', END) is None
    f.rest.klines = lambda sym, start, limit: np.empty((0, 7))                         # REST answers with nothing (lag / skewed clock)
    f.backfill(END, max_seconds=5)
    assert ('AAAUSDT', hole_t) not in f._unhealable and f._feed_frame('AAAUSDT', END) is None
    f._hole_scan_t, f._bf_empty = None, (None, set())
    f.rest.klines = lambda sym, start, limit: to_cache(rest_rows(1, 2600))[1000:1002]        # now REST returns the missing bar
    f.backfill(END, max_seconds=5)
    assert f._feed_frame('AAAUSDT', END) is not None


def test_a_hole_proven_empty_by_a_spanning_answer_is_persisted(env):
    f = env.feed
    f.set_population(['AAAUSDT'])
    rows = rest_rows(1, 2600)
    hole_t = rows[1000][0]
    del rows[1000]
    f.cache.merge('AAAUSDT', to_cache(rows))
    f._seed_tried.add('AAAUSDT')
    f.rest.klines = lambda sym, start, limit: to_cache(rows)[999:1003]                  # REST has the neighbours and no bar for that hour: an hour without trades
    f.backfill(END, max_seconds=5)
    assert ('AAAUSDT', hole_t) in f._unhealable and f._feed_frame('AAAUSDT', END) is not None
    again = SF.SpotFeed(root=str(env.tmp / 'spotcache'), clock=lambda: env.clock['now'], sleep=lambda s: None)
    assert ('AAAUSDT', hole_t) in again._unhealable


def test_rest_never_returns_the_running_candle_even_when_the_local_clock_is_ahead(env, monkeypatch):
    f = env.feed
    env.clock['now'] = (END + 2 * H) / 1000 + 30                                         # LOCAL clock: 30 s into the NEXT hour (ahead of the exchange)
    running = rest_rows(0, 3, END + H)                                                    # includes the candle that opened at END+H (running on the exchange)
    server_date = 'Wed, 18 Nov 2026 09:59:50 GMT'                                         # the exchange still says 09:59:50 (the 09:00 candle is running)
    monkeypatch.setattr(f.rest.S, 'get', lambda url, params=None, timeout=0: Resp(200, running, {'Date': server_date}))
    from email.utils import parsedate_to_datetime
    srv = parsedate_to_datetime(server_date).timestamp() * 1000
    got = f.rest.klines('AAAUSDT', END - H, 10)
    assert len(got) and got[:, 0].max() + H <= SF.FF.hour_floor_ms(min(env.clock['now'] * 1000, srv))
    assert got[:, 0].max() < END + H


def test_frames_sees_candles_queued_in_the_last_seconds(env):
    import json
    f = env.feed
    f.set_population(['AAAUSDT'])
    seed(f, 'AAAUSDT', 2600, end_t=END - H)
    k = {'e': 'kline', 's': 'AAAUSDT', 'k': {'t': END, 'i': '1h', 'x': True, 'o': '1', 'h': '2', 'l': '0.5', 'c': '1.5', 'v': '3', 'q': '4'}}
    f.handle_ws_message(json.dumps(k))
    data, missing = f.frames(['AAAUSDT'])
    assert list(data) == ['AAAUSDT'] and missing == []


def test_concurrent_audit_writes_leave_a_valid_file(env):
    import json
    import threading
    f = env.feed

    def hammer():
        for _ in range(40):
            f._day()['cycles'] += 1
            f._save_audit()
    ts = [threading.Thread(target=hammer) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    d = json.load(open(os.path.join(f.root, SF.AUDIT_FILE), encoding='utf-8'))
    assert sum(v['cycles'] for v in d.values()) >= 1
