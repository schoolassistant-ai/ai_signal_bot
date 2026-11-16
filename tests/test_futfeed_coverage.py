"""T1.3d: futfeed coverage. The archive -> WebSocket gap must be backfilled by REST across SEVERAL paced passes (a denied pass used to end
the hour as a gap), every population coin must be subscribed, and the status line must say why a coin lacks the bar. No network."""
import numpy as np
import pytest

import config
import futfeed as FF
from test_futfeed import FakeSession, T_NOW, HOUR, bars, fill_cache, kline_msg, make_feed  # noqa: F401


@pytest.fixture(autouse=True)
def _quiet_backoff():
    import binance
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()
    yield
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()


NAMES = [f'C{i:02d}USDT' for i in range(8)]


def _behind_feed(tmp_path, names=NAMES, behind=20, per_min=3):
    """Every coin seeded up to `behind` hours ago (the archive's last day); the WS never delivered anything; REST has everything."""
    sess = FakeSession({s: bars(2700, i) for i, s in enumerate(names)})
    feed, clock = make_feed(tmp_path, sess, symbols=names)
    fill_cache(feed, names, end_t=T_NOW - behind * HOUR)
    feed.gov.per_min = per_min
    built = []
    feed.build = lambda t, features=None: (built.append(t), {'status': 'ok'})[1]
    return feed, clock, sess, built


def test_a_denied_pass_is_resumed_until_every_coin_is_caught_up(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path)
    now_ms = int(clock.t * 1000)
    out = []
    for _ in range(12):
        out.append(feed.tick(now_ms=int(clock.t * 1000)))
        if out[-1].startswith('built'):
            break
        clock.t += 61                                                         # the budget window rolls over
    assert out[0] == 'catching_up' and out[-1] == 'built:ok' and built == [T_NOW]
    assert all(feed.cache.last_t(s) == T_NOW for s in NAMES)                  # 100 % - not the 3 coins one pass could afford
    assert now_ms >= T_NOW + HOUR + config.FUTFEED_BUILD_GRACE_S * 1000
    assert len(sess.calls) == len(NAMES)                                      # one request per coin, none repeated


def test_catching_up_stops_at_the_catchup_window_and_builds_the_gap_hour_anyway(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path, per_min=1)
    sess.status = 200
    late = T_NOW + HOUR + (config.FUTFEED_BUILD_GRACE_S + config.FUTFEED_CATCHUP_S + 5) * 1000
    feed.tick(now_ms=int(clock.t * 1000))                                     # inside the window: catching up
    assert built == []
    assert feed.tick(now_ms=late) == 'built:ok' and built == [T_NOW]          # window over: the (low-coverage) hour is built and recorded


def test_a_pass_never_runs_longer_than_its_slice(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path, per_min=10_000)
    r = feed.backfill(T_NOW, max_seconds=1.2)                                 # REST_GAP_S 0.5 -> about 3 requests
    assert 1 <= r['requests'] <= 4 and r['denied'] == 'slice' and feed.last_backfill['left'] == len(NAMES) - r['requests']


def test_backfill_remembers_why_it_stopped(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path)
    r = feed.backfill(T_NOW)
    assert r == {'requests': 3, 'denied': 'budget'}
    assert feed.last_backfill == {'t': T_NOW, 'requests': 3, 'denied': 'budget', 'left': 5}


def test_missing_reasons_name_every_class(tmp_path):
    names = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'DDDUSDT', 'EEEUSDT']
    feed, clock = make_feed(tmp_path, symbols=names)
    fill_cache(feed, ['AAAUSDT'], end_t=T_NOW)                                # has the bar
    fill_cache(feed, ['BBBUSDT'], end_t=T_NOW - HOUR)                         # only bar t missing: the WS was silent
    fill_cache(feed, ['CCCUSDT'], end_t=T_NOW - 30 * HOUR)                    # archive->WS gap not backfilled
    feed.cache.merge('DDDUSDT', bars(50, 3, T_NOW))                           # too young (< MIN_AGE_BARS bars) - has the bar, still young
    feed.cache.merge('EEEUSDT', bars(50, 4, T_NOW - HOUR))                    # young AND missing
    feed._seed_tried.update({'DDDUSDT': 1, 'EEEUSDT': 1})
    have, why = feed.missing_reasons(T_NOW)
    assert have == 2
    assert why == {'too_young': ['EEEUSDT'], 'not_seeded': [], 'gap_not_backfilled': ['CCCUSDT'], 'no_ws_bar': ['BBBUSDT']}
    feed.last_backfill = {'t': T_NOW, 'requests': 3, 'denied': 'budget', 'left': 5}
    assert feed.missing_text(T_NOW) == ('with bar t 2/5, missing: no_ws_bar 1, gap_not_backfilled 1, not_seeded 0, too_young 1, '
                                        'last backfill: 3 req, denied budget, 5 left')


def test_unseeded_coin_is_reported_as_not_seeded(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT',))
    fill_cache(feed, ['AAAUSDT'], n=1500, end_t=T_NOW - 5 * HOUR)             # enough history for coverage, below the seeded threshold
    _, why = feed.missing_reasons(T_NOW)
    assert why['not_seeded'] == ['AAAUSDT']


def test_the_status_line_carries_subscription_and_missing_breakdown(tmp_path):
    feed, clock = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT'))
    fill_cache(feed, ['AAAUSDT', 'BBBUSDT'], end_t=T_NOW - HOUR)
    feed._seeded_all = True
    assert feed.ws_text() == 'ws: not started'
    msg = feed.status_text()
    assert 'ws: not started' in msg
    assert 'with bar t 0/2, missing: no_ws_bar 2, gap_not_backfilled 0, not_seeded 0, too_young 0' in msg


def test_every_population_coin_is_subscribed_across_the_connections():
    syms = [f'S{i:03d}USDT' for i in range(513)]
    urls = []

    class Conn:
        def __init__(self, url):
            self.url = url

        def run(self):
            if self.url not in urls:
                urls.append(self.url)
            if len(urls) >= -(-513 // config.FUTFEED_WS_STREAMS_PER_CONN):
                ws.stop.set()                                   # every connection has connected once: end the reconnect loops

        def close(self):
            pass
    ws = FF.WsStreams(lambda raw: None, ws_factory=lambda url, cb: Conn(url), sleep=lambda s: None)
    ws.start(syms)
    for t in ws._threads:
        t.join(5)
    streams = [x for u in urls for x in u.split('streams=')[1].split('/')]
    assert sorted(streams) == sorted(f'{s.lower()}@kline_1h' for s in syms)         # nothing dropped, nothing duplicated
    assert len(urls) == len(ws._threads) == -(-513 // config.FUTFEED_WS_STREAMS_PER_CONN)
    assert max(len(u.split('streams=')[1].split('/')) for u in urls) <= config.FUTFEED_WS_STREAMS_PER_CONN


def test_start_ws_records_how_many_symbols_it_subscribed(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path, symbols=NAMES)
    started = []

    class FakeWs:
        connects, last_message_at, _threads = 0, None, [1, 2, 3]

        def __init__(self, cb):
            pass

        def start(self, syms):
            started.append(list(syms))

        def shutdown(self):
            pass
    monkeypatch.setattr(FF, 'WsStreams', FakeWs)
    feed.start_ws()
    assert started == [NAMES] and feed.ws_subscribed == len(NAMES)
    assert feed.ws_text() == 'ws: 8 symbols subscribed in 3 connections (connects 0, last message never)'


def test_ws_candles_and_the_backfill_together_cover_the_population(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path, per_min=10_000)
    for s in NAMES[:5]:                                                      # the WS delivered 5 coins: an archive->WS hole for them
        feed.handle_ws_message(kline_msg(s, T_NOW))
    assert feed.tick(now_ms=int(clock.t * 1000)) in ('built:ok', 'catching_up')
    for _ in range(5):
        if built:
            break
        feed.tick(now_ms=int(clock.t * 1000))
    assert built == [T_NOW]
    assert all(feed.cache.last_t(s) == T_NOW for s in NAMES)
    assert feed.cache.holes(NAMES[0]) == [] or feed.dirty.get(NAMES[0]) is not None


# ---- safety-review follow-ups ----

def test_a_coin_with_no_bar_for_the_hour_is_asked_once_not_every_pass(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path, per_min=10_000)
    sess.bars['C00USDT'] = bars(2700, 0)[bars(2700, 0)[:, 0] < T_NOW - 5 * HOUR]   # halted: REST has nothing newer
    feed.backfill(T_NOW)                                                        # pass 1: the bars REST has (no bar for t)
    feed.backfill(T_NOW)                                                        # pass 2: nothing newer -> remembered as empty
    n = sum(1 for c in sess.calls if c[1]['symbol'] == 'C00USDT')
    feed.backfill(T_NOW)
    feed.backfill(T_NOW)
    assert n == 2 and sum(1 for c in sess.calls if c[1]['symbol'] == 'C00USDT') == 2
    assert feed.last_backfill['left'] == 0                                      # an empty-answer coin is not 'left'


def test_a_failed_pass_waits_a_minute_before_the_next(tmp_path):
    feed, clock, sess, built = _behind_feed(tmp_path, per_min=10_000)

    def boom(url, params=None, timeout=None):
        sess.calls.append((url, dict(params or {})))
        raise OSError('down')
    sess.get = boom
    assert feed.tick(now_ms=int(clock.t * 1000)) == 'catching_up'
    n = len(sess.calls)
    assert n == 5                                                               # five consecutive failures end the pass
    assert feed.tick(now_ms=int(clock.t * 1000)) == 'catching_up' and len(sess.calls) == n      # still inside the one-minute wait
    clock.t += 61
    feed.tick(now_ms=int(clock.t * 1000))
    assert len(sess.calls) > n
