"""T1.3: coverage default 0.98 and the daily WebSocket-vs-archive candle check (compare, log, one report line, alert). No network."""
import time

import numpy as np
import pytest

import bot
import config
import futfeed as FF
import futfeed_audit as AU
import futures_data as fd
from test_futfeed import HOUR, T_NOW, bars, fill_cache, kline_msg, make_feed
import test_futfeed as TF

DAY = time.strftime('%Y-%m-%d', time.gmtime((T_NOW - 12 * HOUR) / 1000))
LO, HI = AU.day_bounds_ms(DAY)


def day_bars(a):
    return a[(a[:, 0] >= LO) & (a[:, 0] < HI)]


# ------------------------------------------------------------------------------------------------ coverage default
def test_coverage_guard_default_is_98_percent_and_one_missing_coin_in_ten_is_a_gap(tmp_path):
    assert config.FUTFEED_MIN_COVERAGE == 0.98
    names = ['BTCUSDT'] + [f'C{i}USDT' for i in range(9)]
    feed, _ = make_feed(tmp_path, symbols=names)
    TF.synth_cache(feed, names)
    a = feed.cache.load('C8USDT')
    feed.cache.delete('C8USDT')
    feed.cache.merge('C8USDT', a[:-1])                                         # 9 of 10 coins have the bar: 0.90 passed the old guard
    assert feed.build(T_NOW, features=TF.T.all_feature_names())['status'] == 'ok'
    assert feed.take(T_NOW, wait_s=0)['status'] == 'low_coverage'


# ------------------------------------------------------------------------------------------------ comparison
def test_identical_bars_differ_by_nothing_and_rounding_is_not_a_difference():
    a = day_bars(bars(100, 1))
    r = AU.compare_coin(a, a.copy(), DAY)
    assert r['compared'] == len(a) > 0 and r['bad'] == 0 and r['max_rel'] == 0.0 and r['missing_in_cache'] == r['missing_in_archive'] == 0
    b = a.copy()
    b[:, 1:7] *= 1 + 1e-9                                                         # float formatting noise
    assert AU.compare_coin(a, b, DAY)['bad'] == 0


def test_a_real_difference_in_any_column_is_counted_and_the_maximum_reported():
    a = day_bars(bars(100, 1))
    for col in range(1, 7):
        b = a.copy()
        b[3, col] *= 1.001
        r = AU.compare_coin(a, b, DAY)
        assert r['bad'] == 1 and r['max_rel'] == pytest.approx(0.001 / 1.001, rel=1e-3), col


def test_only_websocket_delivered_bars_are_compared_the_rest_came_from_the_archive_or_rest():
    a = day_bars(bars(100, 1))
    b = a.copy()
    b[0, 4] *= 1.5                                                                # a bar the cache did NOT get from the WS
    ws = {int(t) for t in a[1:, 0]}
    assert AU.compare_coin(a, b, DAY, ws_times=ws)['bad'] == 0 and AU.compare_coin(a, b, DAY, ws_times=ws)['compared'] == len(a) - 1
    assert AU.compare_coin(a, b, DAY)['bad'] == 1


def test_missing_bars_on_either_side_are_counted_and_other_days_are_ignored():
    a = day_bars(bars(100, 1))
    r = AU.compare_coin(a[:-2], a, DAY)
    assert r['missing_in_cache'] == 2 and r['missing_in_archive'] == 0
    r = AU.compare_coin(a, a[1:], DAY)
    assert r['missing_in_archive'] == 1
    other = bars(100, 1)
    assert AU.compare_coin(other, other, DAY)['bars_cache'] == len(day_bars(other))


# ------------------------------------------------------------------------------------------------ the daily run
def feed_with_ws_day(tmp_path, archive):
    names = ['BTCUSDT', 'AAAUSDT', 'BBBUSDT']
    feed, clock = make_feed(tmp_path, symbols=names)
    alerts = []
    feed.alert_fn = alerts.append
    feed._archive_fn = archive
    for i, s in enumerate(names):
        a = bars(300, 40 + i)
        feed.cache.merge(s, a[a[:, 0] < LO])                                       # history before the day (seed)
        for r in day_bars(a):                                                      # the day itself arrives over the WebSocket
            feed.handle_ws_message(kline_msg(s, r[0], price=r[4]))
    feed.flush_pending()
    return feed, alerts


def archive_from(feed, tweak=None, unpublished=False):
    def fn(sym, day):
        if unpublished:
            return None
        a = feed.cache.load(sym).copy()
        a = day_bars(a)
        if tweak:
            tweak(sym, a)
        return a
    return fn


def test_daily_audit_clean_day_one_line_no_alert_and_the_result_is_stored(tmp_path):
    feed, alerts = feed_with_ws_day(tmp_path, None)
    assert sum(len(v) for v in feed._ws_seen.values()) > 0
    def exact(sym, day):
        a = day_bars(feed.cache.load(sym)).copy()
        return a
    feed._archive_fn = exact
    res = feed.run_audit(DAY)
    assert res['day'] == DAY and res['coins'] == 3 and res['bad'] == 0 and res['max_rel'] == 0.0 and res['missing'] == 0 and not res['alert'] and alerts == []
    assert feed.audit_result()['day'] == DAY and AU.load_latest(feed.root)['bars'] == res['bars']
    n = res['bars']
    assert AU.line(res) == f'🧪 ظل | فحص الشموع (WS مقابل الأرشيف) {DAY}: 3 عملة، {n} شمعة، أقصى فرق 0.0e+00 | ناقص 0 ✅'


def test_a_differing_candle_alerts_once_per_day_and_the_line_says_which_coin(tmp_path):
    feed, alerts = feed_with_ws_day(tmp_path, None)

    def tweak(sym, a):
        if sym == 'AAAUSDT':
            a[2, 4] *= 1.01

    feed._archive_fn = archive_from(feed, tweak=tweak)
    res = feed.run_audit(DAY)
    assert res['alert'] and res['bad'] == 1 and res['worst'][0][0] == 'AAAUSDT' and res['max_rel'] > 1e-3
    assert len(alerts) == 1 and alerts[0].startswith('🧪 ظل | ⚠️ فرق بين شموع الـ WebSocket وأرشيف Binance ليوم ' + DAY)
    assert AU.line(res).startswith(f'🧪 ظل | فحص الشموع (WS مقابل الأرشيف) {DAY}: 3 عملة،') and '⚠️ شموع مختلفة 1' in AU.line(res) and 'أسوأ AAAUSDT' in AU.line(res)
    feed.run_audit(DAY)
    assert len(alerts) == 1                                                       # one alert per day


def test_many_missing_bars_alert_even_when_the_values_match(tmp_path):
    feed, alerts = feed_with_ws_day(tmp_path, None)
    full = {s: day_bars(feed.cache.load(s)).copy() for s in ('BTCUSDT', 'AAAUSDT', 'BBBUSDT')}
    a = feed.cache.load('BBBUSDT')
    feed.cache.delete('BBBUSDT')
    feed.cache.merge('BBBUSDT', np.vstack([a[:-10], a[-5:]]))                      # the cache lost 5 bars of the day that the archive has
    feed._archive_fn = lambda sym, day: full[sym]
    res = feed.run_audit(DAY)
    assert res['bad'] == 0 and res['missing'] == 5 and res['alert'] and len(alerts) == 1


def test_archive_not_published_yet_is_not_a_result_and_is_retried_hourly_once_per_day(tmp_path):
    feed, alerts = feed_with_ws_day(tmp_path, None)
    feed._archive_fn = archive_from(feed, unpublished=True)
    res = feed.run_audit(DAY)
    assert res == {'day': DAY, 'unavailable': True} and alerts == []
    assert AU.line(res) == f'🧪 ظل | فحص الشموع (WS مقابل الأرشيف) {DAY}: الأرشيف لسه مش منشور - هنحاول تاني.'
    feed._seeded_all = True
    now = time.mktime(time.strptime(DAY, '%Y-%m-%d')) + 86400 + 5 * 3600 - time.timezone
    assert feed.audit_day_for(now) == DAY and feed.audit_due(now) == DAY
    feed._audit_last_try = now - 600
    assert feed.audit_due(now) is None                                             # tried 10 minutes ago: not again within the hour
    feed._audit_last_try = now - 4000
    assert feed.audit_due(now) == DAY
    feed._audit_day = DAY
    assert feed.audit_due(now) is None                                             # done for that day
    assert feed.audit_due(now + 86400) == time.strftime('%Y-%m-%d', time.gmtime(now))
    feed._seeded_all = False
    feed._audit_day = None
    assert feed.audit_due(now) is None                                             # never before the cache is seeded


def test_audit_tick_runs_in_a_thread_marks_the_day_only_on_success_and_never_blocks(tmp_path, monkeypatch):
    feed, _ = feed_with_ws_day(tmp_path, None)
    feed._seeded_all = True
    now = time.mktime(time.strptime(DAY, '%Y-%m-%d')) + 86400 + 5 * 3600 - time.timezone
    results = iter([{'day': DAY, 'unavailable': True}, {'day': DAY, 'bars': 5, 'coins': 1, 'max_rel': 0.0, 'missing': 0, 'alert': False, 'bad': 0}])
    monkeypatch.setattr(feed, 'run_audit', lambda day: next(results))
    assert feed.audit_tick(now) == 'started'
    feed._audit_thread.join(5)
    assert feed._audit_day is None and feed.audit_result()['unavailable']
    assert feed.audit_tick(now + 7200) == 'started'
    feed._audit_thread.join(5)
    assert feed._audit_day == DAY and feed.audit_tick(now + 14400) == 'idle'


def test_the_audit_uses_only_the_public_archive_and_no_fapi_weight(tmp_path, monkeypatch):
    import ast
    feed, _ = feed_with_ws_day(tmp_path, None)
    feed._archive_fn = archive_from(feed)
    feed.run_audit(DAY)
    assert feed.rest.calls == []                                                   # not one fapi request
    imports = set()
    for n in ast.walk(ast.parse(open(AU.__file__, encoding='utf-8').read())):
        if isinstance(n, ast.Import):
            imports |= {a.name.split('.')[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            imports.add(n.module.split('.')[0])
    assert imports <= {'json', 'os', 'numpy', 'calendar', 'time'}
    seen = []
    monkeypatch.setattr(fd, 'fetch_archive_file', lambda url: seen.append(url) or None)
    f2, _ = make_feed(tmp_path / 'b')                                              # the DEFAULT archive function: a daily-file URL on the public CDN
    f2._archive_fn('BTCUSDT', DAY)
    assert seen == [fd.month_url('BTCUSDT', DAY, kind='daily')] and '/daily/klines/BTCUSDT/1h/' in seen[0]


# ------------------------------------------------------------------------------------------------ report wiring
class FakeFeed:
    def audit_line(self):
        return '🧪 ظل | فحص الشموع: x'


def test_the_daily_report_gets_the_audit_line_even_when_the_shadow_comparison_is_off(monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    monkeypatch.setattr(FF, '_FEED', FakeFeed())
    assert bot._shadow_daily_line() == '🧪 ظل | فحص الشموع: x'
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    import shadow_report
    monkeypatch.setattr(shadow_report, 'daily_line', lambda d: '🧪 ظل | 23س: y')
    monkeypatch.setattr(bot, '_shadow_book_data', lambda: {})
    assert bot._shadow_daily_line() == '🧪 ظل | 23س: y\n🧪 ظل | فحص الشموع: x'
    monkeypatch.setattr(FF, '_FEED', None)
    assert bot._shadow_daily_line() == '🧪 ظل | 23س: y'


def test_a_broken_audit_never_breaks_the_daily_report(monkeypatch):
    class Boom:
        def audit_line(self):
            raise RuntimeError('x')
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    monkeypatch.setattr(FF, '_FEED', Boom())
    assert bot._shadow_daily_line() == ''


def test_start_passes_the_labelled_alert_channel_and_nothing_else(monkeypatch):
    seen = {}
    monkeypatch.setattr(config, 'FUTFEED_ENABLED', True)
    monkeypatch.setattr(FF, '_FEED', None)
    monkeypatch.setattr(FF.FutFeed, 'run_forever', lambda self: seen.update(alert=self.alert_fn))
    marker = lambda text: None  # noqa: E731
    FF.start(alert_fn=marker)
    for t in __import__('threading').enumerate():
        if t.name == 'futfeed':
            t.join(2)
    assert seen['alert'] is marker
    monkeypatch.setattr(FF, '_FEED', None)
