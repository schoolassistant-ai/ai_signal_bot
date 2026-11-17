"""T1.3e: why the futures shadow books saw gaps (not_ready) and a signal rate '?' with 0 trades.
(1) train == live for vol24 whichever path delivered the bar (archive / WebSocket / REST); (2) a hole in the last GAP_BACK_BARS bars of a coin is a synthetic
bar that taints train_elig - holes are scanned hourly and healed through the paced REST backfill; (3) the frame's own numbers (rows, train_elig, trade_ok,
vol24) are in the build meta, the status line and a WARNING when train_elig is 0; (4) the build no longer waits for coins that cannot matter (illiquid
coins whose closed-candle event only arrives with their next trade). No network."""
import json
import logging

import numpy as np
import pytest

import config
import futfeed as FF
import train_futures as T
import universe as U
from test_futfeed import FakeSession, T_NOW, HOUR, bars, fill_cache, make_feed, synth_cache  # noqa: F401


@pytest.fixture(autouse=True)
def _quiet_backoff():
    import binance
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()
    yield
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()


NAMES = ['BTCUSDT'] + [f'C{i}USDT' for i in range(7)]


def ws_msg(sym, row):
    """A closed 1h kline event carrying exactly the bar `row` (t,o,h,l,c,base_vol,quote_vol)."""
    return json.dumps({'stream': f'{sym.lower()}@kline_1h', 'data': {'e': 'kline', 's': sym, 'k': {
        't': int(row[0]), 'T': int(row[0]) + HOUR - 1, 'i': '1h', 'o': repr(float(row[1])), 'h': repr(float(row[2])), 'l': repr(float(row[3])),
        'c': repr(float(row[4])), 'v': repr(float(row[5])), 'q': repr(float(row[6])), 'x': True}}})


# ---------------------------------------------------------------- (1) train == live for vol24
def test_vol24_is_identical_whichever_path_delivered_the_bars(tmp_path):
    full = bars(2600, 77)
    expected = float(full[-24:, 6].sum())
    # archive path: everything merged as the archive loader delivers it
    f_arch, _ = make_feed(tmp_path / 'a', symbols=('AAAUSDT',))
    f_arch.cache.merge('AAAUSDT', full)
    # WebSocket path: the archive part, then the last 30 bars as closed-candle events
    f_ws, _ = make_feed(tmp_path / 'w', symbols=('AAAUSDT',))
    f_ws.cache.merge('AAAUSDT', full[:-30])
    for row in full[-30:]:
        f_ws.handle_ws_message(ws_msg('AAAUSDT', row))
    f_ws.flush_pending()
    # REST path: the last 30 bars from a fake /klines answer (Binance's index 7 = quote volume)
    sess = FakeSession({'AAAUSDT': full})
    f_rest, _ = make_feed(tmp_path / 'r', sess, symbols=('AAAUSDT',))
    f_rest.cache.merge('AAAUSDT', full[:-30])
    f_rest.gov.per_min = 10_000
    f_rest.backfill(T_NOW)
    for f in (f_arch, f_ws, f_rest):
        a = f.cache.load('AAAUSDT')
        assert np.array_equal(a[:, 6], full[:, 6]) and a[-1, 0] == T_NOW                    # the quote-volume column is the same number
        dense, _n = U.fill_gaps(a[-config.WINDOW_BARS:])
        assert float(U.vol24(dense[:, 6])[-1]) == pytest.approx(expected)


def test_a_ws_bar_with_the_wrong_volume_column_would_be_caught_by_the_frame_check(tmp_path):
    """the WS 'v' is BASE volume and 'q' the QUOTE volume; the cache must hold q in column 6 (a swap would make vol24 ~ price times too small)."""
    full = bars(2600, 5)
    row = full[-1]
    assert FF.parse_closed_kline(ws_msg('AAAUSDT', row))[1][6] == pytest.approx(row[6]) and row[5] != row[6]


# ---------------------------------------------------------------- (2) holes taint train_elig; scan + heal
def _frame_stats(feed, t=T_NOW):
    res = feed.build(t, features=T.all_feature_names())
    assert res['status'] == 'ok', res
    return res


def test_a_recent_hole_taints_train_elig_and_the_hourly_scan_heals_it(tmp_path):
    sess = FakeSession({s: bars(2700, 30 + i) for i, s in enumerate(NAMES)})
    feed, clock = make_feed(tmp_path, sess, symbols=NAMES)
    synth_cache(feed, NAMES)
    feed.gov.per_min = 10_000
    a = feed.cache.load('C0USDT')
    feed.cache.delete('C0USDT')
    feed.cache.merge('C0USDT', np.delete(a, [-40, -39, -38], axis=0))                       # 3 bars missing 37-39 hours ago
    feed._seed_tried.update(NAMES)
    res = _frame_stats(feed)
    fr = res['frame']
    assert fr['tainted'] == 1 and fr['tainted_liquid'] == 1 and fr['train_elig'] == fr['rows'] - 1
    assert feed.mark_recent_holes(T_NOW) == 1 and feed.dirty['C0USDT'] == T_NOW - 39 * HOUR
    feed.backfill(T_NOW)
    assert feed.cache.holes('C0USDT') == [] and not feed.dirty
    feed._hole_scan_t = None
    res2 = _frame_stats(feed)
    assert res2['frame']['tainted'] == 0 and res2['frame']['train_elig'] == res2['frame']['rows']


def test_a_hole_the_exchange_does_not_have_is_asked_once_not_every_hour(tmp_path):
    names = ['AAAUSDT']
    data = bars(2700, 9)
    sess = FakeSession({'AAAUSDT': np.delete(data, [-40, -39], axis=0)})                   # REST has no bars there either (no trades)
    feed, clock = make_feed(tmp_path, sess, symbols=names)
    feed.cache.merge('AAAUSDT', np.delete(data[-2600:], [-40, -39], axis=0))
    feed._seed_tried.add('AAAUSDT')
    feed.gov.per_min = 10_000
    assert feed.mark_recent_holes(T_NOW) == 1
    feed.backfill(T_NOW)
    n = len(sess.calls)
    assert n >= 1 and ('AAAUSDT', T_NOW - 39 * HOUR) in feed._unhealable
    feed._hole_scan_t = None
    assert feed.mark_recent_holes(T_NOW + HOUR) == 0                                        # remembered: not queued again
    assert len(sess.calls) == n


def test_between_builds_the_loop_heals_queued_holes(tmp_path):
    sess = FakeSession({s: bars(2700, 30 + i) for i, s in enumerate(NAMES)})
    feed, clock = make_feed(tmp_path, sess, symbols=NAMES)
    synth_cache(feed, NAMES)
    feed.gov.per_min = 10_000
    a = feed.cache.load('C1USDT')
    feed.cache.delete('C1USDT')
    feed.cache.merge('C1USDT', np.delete(a, [-10], axis=0))
    feed._seed_tried.update(NAMES)
    feed.built_t = T_NOW                                                                     # this hour is already built
    feed.mark_recent_holes(T_NOW)
    assert feed.tick(now_ms=T_NOW + HOUR + 600_000) == 'idle'
    assert feed.cache.holes('C1USDT') == []


# ---------------------------------------------------------------- (3) the frame's own numbers
def test_meta_status_and_warning_carry_the_frame_numbers(tmp_path, caplog):
    feed, _ = make_feed(tmp_path, symbols=NAMES)
    synth_cache(feed, NAMES)
    res = _frame_stats(feed)
    fr = res['frame']
    assert fr['loaded'] == 8 and fr['rows'] == fr['train_elig'] == fr['liquid_5m'] and fr['tainted'] == 0 and fr['trade_ok'] == fr['rows']
    assert fr['vol24_min'] > 4e7 and fr['vol24_min'] <= fr['vol24_med'] <= fr['vol24_max']
    feed._seeded_all = True
    msg = feed.status_text()
    assert (f"frame: rows {fr['rows']}, train_elig {fr['train_elig']}, trade_ok {fr['trade_ok']}, liquid {fr['liquid_5m']}, tainted 0 (liquid 0), "
            f"vol24 min/med/max {fr['vol24_min'] / 1e6:.1f}M/{fr['vol24_med'] / 1e6:.1f}M/{fr['vol24_max'] / 1e6:.1f}M") in msg
    with caplog.at_level(logging.WARNING, logger='futfeed'):
        feed._warn_empty_frame(T_NOW, dict(fr, train_elig=0, tainted=8, tainted_liquid=8))
        feed._warn_empty_frame(T_NOW, dict(fr, train_elig=0))                                 # once per hour
    msgs = [r.getMessage() for r in caplog.records if 'train_elig=0' in r.getMessage()]
    assert len(msgs) == 1 and 'tainted(hole in last 300 bars) 8 of them liquid 8' in msgs[0]


def test_an_all_tainted_frame_is_explained_not_silent(tmp_path, caplog):
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess, symbols=NAMES)
    for i, s in enumerate(NAMES):                                                            # every coin has a hole 20 bars back
        a = bars(2600, 30 + i)
        feed.cache.merge(s, np.delete(a, [-20], axis=0))
    with caplog.at_level(logging.WARNING, logger='futfeed'):
        res = _frame_stats(feed)
    assert res['frame']['train_elig'] == 0 and res['frame']['tainted'] == 8 and res['frame']['tainted_liquid'] == 8
    assert any('train_elig=0' in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- (4) the build does not wait for coins that cannot matter
def _illiquid(feed, names, end_t):
    for i, s in enumerate(names):
        a = bars(2600, 70 + i, end_t)
        a[:, 6] = 1000.0                                                                     # 24 x 1k$ = far below the 1M$ breadth population
        a[:, 5] = a[:, 6] / a[:, 4]
        feed.cache.merge(s, a)


def test_illiquid_coins_without_a_bar_do_not_hold_the_build(tmp_path, monkeypatch):
    liquid = ['BTCUSDT'] + [f'C{i}USDT' for i in range(9)]
    dead = ['Z0USDT', 'Z1USDT', 'Z2USDT']                                                    # no closed-candle event yet: they only get one with their next trade
    feed, clock = make_feed(tmp_path, symbols=liquid + dead)
    synth_cache(feed, liquid)
    _illiquid(feed, dead, T_NOW - HOUR)
    built = []
    monkeypatch.setattr(feed, 'build', lambda t, features=None: (built.append(t), {'status': 'ok'})[1])
    feed._seed_tried.update(liquid + dead)
    assert feed.coverage(T_NOW)[:2] == (1.0, 10)                                              # 10/10 liquid coins have the bar (13 coins in all)
    assert feed.tick(now_ms=T_NOW + HOUR + 8_000) == 'built:ok' and built == [T_NOW]          # 8 s after the close: no 90 s wait for the three


def test_a_liquid_coin_missing_still_holds_the_build_until_the_grace_period(tmp_path, monkeypatch):
    liquid = ['BTCUSDT'] + [f'C{i}USDT' for i in range(9)]
    feed, clock = make_feed(tmp_path, FakeSession({}), symbols=liquid)
    synth_cache(feed, liquid)
    a = feed.cache.load('C3USDT')
    feed.cache.delete('C3USDT')
    feed.cache.merge('C3USDT', a[:-1])                                                        # a liquid coin without the bar: 9/10 = 0.9 < 0.98
    built = []
    monkeypatch.setattr(feed, 'build', lambda t, features=None: (built.append(t), {'status': 'ok'})[1])
    assert feed.tick(now_ms=T_NOW + HOUR + 8_000) == 'waiting_ws' and built == []


def test_the_build_gate_is_the_same_threshold_take_applies(tmp_path):
    assert config.FUTFEED_MIN_COVERAGE == 0.98
    src = open(FF.__file__, encoding='utf-8').read()
    assert 'if cov < config.FUTFEED_MIN_COVERAGE:\n                return \'waiting_ws\'' in src.replace('\r\n', '\n')


def test_status_line_shows_how_many_rows_are_train_eligible(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT',))
    feed._seeded_all = True
    feed.cache.merge('AAAUSDT', bars(2600, 1))
    feed.last_build = {'status': 'ok', 'coverage': 1.0, 'have': 1, 'expected': 1, 'seconds': 10.4, 'frame': {'train_elig': 0, 'rows': 480}}
    assert feed.status_line() == 'فيد الفيوتشرز: جاهز | تغطية 100.0% (1/1) | آخر بناء 10.4ث | مؤهل 0/480'


# ---------------------------------------------------------------- safety-review follow-ups
def test_a_capped_range_keeps_the_coin_marked_and_never_marks_beyond_the_cap_unhealable(tmp_path):
    full = bars(3200, 4)
    sess = FakeSession({'AAAUSDT': full})
    feed, _ = make_feed(tmp_path, sess, symbols=('AAAUSDT',))
    old = full[full[:, 0] <= T_NOW - 2100 * HOUR]
    near = full[(full[:, 0] > T_NOW - 2100 * HOUR) & (full[:, 0] <= T_NOW - 41 * HOUR)]
    keep = np.concatenate([old[-300:], np.delete(near, [-1], axis=0)[-300:], full[full[:, 0] > T_NOW - 41 * HOUR][2:]])
    feed.cache.merge('AAAUSDT', keep[np.argsort(keep[:, 0])])
    feed._seed_tried.add('AAAUSDT')
    feed.gov.per_min = 10_000
    feed.dirty['AAAUSDT'] = int(old[-1, 0]) + HOUR                                         # the OLDEST hole: more than 1500 bars back
    feed.backfill(T_NOW)
    assert feed.dirty.get('AAAUSDT') is not None and feed.dirty['AAAUSDT'] > int(old[-1, 0])      # still marked, resuming after what was answered
    assert not any(h > int(full[full[:, 0] <= T_NOW - 2100 * HOUR + 1500 * HOUR][-1, 0]) for (_s, h) in feed._unhealable)


def test_a_tiny_liquid_set_fails_closed_to_all_coins(tmp_path):
    names = ['BTCUSDT'] + [f'C{i}USDT' for i in range(9)]
    feed, _ = make_feed(tmp_path, symbols=names)
    synth_cache(feed, names)
    for s in names[:7]:                                                                      # 7 of 10 lose liquidity -> only 3 coins would define the gate
        a = feed.cache.load(s)
        a[-30:, 6] = 1.0
        feed.cache.delete(s)
        feed.cache.merge(s, a)
    assert len(feed.liquid_set(T_NOW)) == 3
    a = feed.cache.load('C8USDT')
    feed.cache.delete('C8USDT')
    feed.cache.merge('C8USDT', a[:-1])                                                       # one of the 3 liquid coins lacks the bar: 2/3 over the liquid set...
    cov, have, n = feed.coverage(T_NOW)
    assert n == 10 and have == 9 and cov == pytest.approx(0.9)                               # ...but all 10 count, so 0.9 < 0.98 is not hidden
