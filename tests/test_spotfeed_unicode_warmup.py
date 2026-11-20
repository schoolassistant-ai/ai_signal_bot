"""Spot feed: (1) a pair with a non-ASCII base (e.g. a CJK-named listing, live-checked 2026-11-20) is a first-class symbol in the SPOT feed only (futfeed untouched): regex,
cache file, percent-encoded lower-case stream name, archive URL, mini-ticker; (2) the post-start warm-up cycles are counted apart from check 2; (3) the symbols behind a
frame / universe difference are persisted in audit.json; (4) execution's 'undersized' info line. No network."""
import json

import numpy as np
import pytest

import binance
import config
import execution
import futfeed as FF
import spotfeed as SF

CJK = '牛来USDT'
H = 3_600_000
END = 1_794_988_800_000
NOW_S = (END + H) / 1000 + 200


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SPOT_FEED', 'audit')
    binance._BACKOFF.clear()
    clock = {'now': NOW_S}
    feed = SF.SpotFeed(root=str(tmp_path / 'spotcache'), clock=lambda: clock['now'], sleep=lambda s: None, fut_fn=lambda: None)
    e = type('E', (), {})()
    e.feed, e.clock, e.tmp = feed, clock, tmp_path
    return e


def _bars(n=5):
    return np.array([[END - (n - 1 - i) * H, 1.0, 2.0, 0.5, 1.5, 10.0, 15.0] for i in range(n)], dtype=np.float64)


# ---------------------------------------------------------------- (1) non-ASCII symbols
@pytest.mark.parametrize('sym', [CJK, 'BTCUSDT', '1000PEPEUSDT', 'AAAUSDT'])
def test_the_spot_symbol_rule_accepts_real_pairs(sym):
    assert SF.SYMBOL_RE.match(sym)


@pytest.mark.parametrize('sym', ['btcusdt', 'A/BUSDT', '../XUSDT', 'A_BUSDT', 'A.BUSDT', 'A BUSDT', 'USDT', '', '牛来/USDT', 'X' * 21 + 'USDT', '牛来usdt', '牛来USDT\n', 'BTCUSDT\n'])
def test_the_spot_symbol_rule_still_refuses_anything_path_like_or_malformed(sym):
    assert not SF.SYMBOL_RE.match(sym)


def test_futfeed_keeps_its_ascii_only_rule():
    assert not FF.SYMBOL_RE.match(CJK) and FF.SYMBOL_RE.match('BTCUSDT')


def test_the_spot_cache_stores_and_reloads_a_non_ascii_pair(env):
    c = env.feed.cache
    assert isinstance(c, SF.SpotKlineCache)
    c.merge(CJK, _bars())
    assert CJK in c.symbols() and np.array_equal(c.load(CJK)[:, 0], _bars()[:, 0])
    with pytest.raises(ValueError):
        c.path('../evil')
    with pytest.raises(ValueError):
        FF.KlineCache(str(env.tmp / 'fut')).path(CJK)                      # the futures cache is unchanged


def test_the_stream_name_is_lower_case_and_percent_encoded_and_ascii_urls_are_unchanged():
    base = config.SPOT_WS_BASE.rstrip('/')
    assert SF.quote_stream_url(FF.stream_url([CJK, 'BTCUSDT'], base=base)) == base + '/stream?streams=%E7%89%9B%E6%9D%A5usdt@kline_1h/btcusdt@kline_1h'
    plain = FF.stream_url(['BTCUSDT', 'AAAUSDT'], base=base)
    assert SF.quote_stream_url(plain) == plain
    assert SF.quote_stream_url('wss://x/ws/!miniTicker@arr') == 'wss://x/ws/!miniTicker@arr'


def test_the_ws_factory_hands_the_encoded_url_to_the_connection(env):
    urls = []
    f = SF.SpotFeed(root=str(env.tmp / 'sc2'), clock=lambda: env.clock['now'], sleep=lambda s: None, ws_factory=lambda url, cb: urls.append(url))
    f._wrap_factory()(FF.stream_url([CJK], base=config.BINANCE_FUTURES_WS_BASE), None)
    assert urls == [config.SPOT_WS_BASE.rstrip('/') + '/stream?streams=%E7%89%9B%E6%9D%A5usdt@kline_1h']


def test_the_archive_url_is_percent_encoded():
    u = SF.spot_archive_url(CJK, '2026-10')
    assert u.endswith('/%E7%89%9B%E6%9D%A5USDT/1h/%E7%89%9B%E6%9D%A5USDT-1h-2026-10.zip') and CJK not in u
    assert SF.spot_archive_url('BTCUSDT', '2026-10').endswith('/BTCUSDT/1h/BTCUSDT-1h-2026-10.zip')


def test_the_mini_ticker_keeps_a_non_ascii_pair_and_a_closed_kline_message_is_parsed(env):
    env.feed.handle_ticker_message(json.dumps([{'s': CJK, 'c': '0.03', 'q': '6743031.8', 'E': 1}, {'s': 'bad/USDT', 'c': '1', 'q': '1', 'E': 1}]))
    assert CJK in env.feed.tick and 'bad/USDT' not in env.feed.tick
    msg = json.dumps({'stream': '牛来usdt@kline_1h', 'data': {'e': 'kline', 's': CJK, 'k': {'t': END, 'T': END + H - 1, 's': CJK, 'i': '1h', 'o': '1', 'c': '1.5', 'h': '2', 'l': '0.5',
                                                                                           'v': '10', 'q': '15', 'x': True}}})
    got = FF.parse_closed_kline(msg)
    assert got is not None and got[0] == CJK


# ---------------------------------------------------------------- (2) warm-up
def _cycle(f, ready, total, clock_advance=0):
    """One cycle with `ready` of `total` coins served (frames() with a cache of that many seeded coins)."""
    syms = [f'C{i}USDT' for i in range(total)]
    for i in range(ready):
        f.cache.merge(syms[i], np.array([[END - (config.WINDOW_BARS - 1 - k) * H, 1, 2, 0.5, 1.5, 10, 15] for k in range(config.WINDOW_BARS)], dtype=np.float64))
        f._seed_tried.add(syms[i])
    f._clock = (lambda t=f._clock() + clock_advance: t)
    f.frames(syms)
    return f._day()


def test_cycles_below_the_line_right_after_the_start_are_warm_up_not_check_2(env):
    f = env.feed
    d = _cycle(f, 0, 50)                                                # first cycle after a restart: nothing seeded yet
    assert d['warm_cycles'] == 1 and d['warm_min'] == 0.0 and d['cov_min'] == 1.0 and d['cov_sum'] == 0.0
    d = _cycle(f, 25, 50)
    assert d['warm_cycles'] == 2 and d['warm_min'] == 0.0 and d['cov_min'] == 1.0
    d = _cycle(f, 50, 50)                                               # first cycle at/above the line -> warm; counted normally
    assert f._warm is True and d['warm_cycles'] == 2 and d['cov_min'] == 1.0 and d['cov_sum'] == 1.0 and d['cycles'] == 3


def test_a_dip_after_the_feed_has_warmed_up_counts_in_check_2(env):
    f = env.feed
    _cycle(f, 50, 50)
    assert f._warm is True
    syms = [f'C{i}USDT' for i in range(50)] + ['NEWUSDT']
    f.frames(syms)                                                      # one new coin, not seeded: 50/51 = 98.04% -> still above the line
    d = f._day()
    assert d['cov_min'] == pytest.approx(50 / 51) and 'warm_cycles' not in d
    f.frames(syms + ['N2USDT', 'N3USDT'])                               # 50/53 = 94% -> a real dip after warm-up
    assert f._day()['cov_min'] == pytest.approx(50 / 53) and 'warm_cycles' not in f._day()


def test_warm_up_cannot_hide_a_feed_that_never_reaches_the_line(env):
    f = env.feed
    _cycle(f, 10, 50)
    assert f._day()['warm_cycles'] == 1
    d = _cycle(f, 10, 50, clock_advance=SF.WARMUP_MAX_S + 1)           # still below the line long after the start: counted for real
    assert d['warm_cycles'] == 1 and d['cov_min'] == 0.0 and f._warm is False      # (the cache is also an hour+ stale by then)


def test_an_empty_cycle_does_not_end_the_warm_up(env):
    f = env.feed
    f.frames([])
    assert f._warm is False
    d = _cycle(f, 0, 50)
    assert d['warm_cycles'] == 1


def test_the_audit_path_uses_the_same_rule_and_promotion_reports_the_warm_up(env):
    f = env.feed
    f.audit_frames({}, [f'C{i}USDT' for i in range(50)])               # nothing seeded
    d = f._day()
    assert d['warm_cycles'] == 1 and d['cov_min'] == 1.0
    f.days['2026-11-10'] = dict(cycles=24, compared=240, diff=0, cov_sum=23.5, cov_min=0.99, uni_checks=4, uni_diff=0, uni_boundary=0, ban_gaps=0, rest_ban_cycles=0, served=0,
                                warm_cycles=1, warm_min=0.0)
    p = f.promotion()
    assert p['warm_cycles'] == 1 and p['warm_min'] == 0.0 and p['cov_min'] == 0.99 and p['checks'][1] is True
    assert p['cov_mean'] == pytest.approx(23.5 / 23)


def test_the_day_record_of_an_old_audit_file_without_the_new_keys_still_promotes(env):
    f = env.feed
    for i in range(7):
        f.days[f'2026-11-{10 + i:02d}'] = dict(cycles=24, compared=240, diff=0, cov_sum=23.8, cov_min=0.99, uni_checks=4, uni_diff=0, uni_boundary=0, ban_gaps=0, rest_ban_cycles=0, served=0)
    p = f.promotion()
    assert p['ready'] is True and p['warm_cycles'] == 0 and p['warm_min'] is None


def test_too_many_warm_up_cycles_or_none_counted_fail_check_2(env):
    f = env.feed
    for i in range(7):
        f.days[f'2026-11-{10 + i:02d}'] = dict(cycles=24, compared=240, diff=0, cov_sum=23.8, cov_min=0.99, uni_checks=4, uni_diff=0, uni_boundary=0, ban_gaps=0,
                                               rest_ban_cycles=0, served=0, warm_cycles=3, warm_min=0.0)
    assert f.promotion()['checks'][1] is True and f.promotion()['ready'] is True        # 3 per day is tolerated
    f.days['2026-11-12']['warm_cycles'] = 4 + 3 * 6
    assert f.promotion()['checks'][1] is False and f.promotion()['ready'] is False
    for k in f.days:
        f.days[k]['warm_cycles'] = f.days[k]['cycles']                                  # a day made only of warm-up cycles has nothing counted
        f.days[k]['cov_min'] = 1.0
    assert f.promotion()['checks'][1] is False


# ---------------------------------------------------------------- (3) the symbols behind a difference are persisted
def test_a_universe_difference_persists_its_symbols_in_audit_json(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    f = env.feed
    f.info = {'AAAUSDT': {'base': 'AAA', 'tick': 0.01}, 'BBBUSDT': {'base': 'BBB', 'tick': 0.01}, CJK: {'base': '牛来', 'tick': 0.0001}}
    f.handle_ticker_message(json.dumps([{'s': 'AAAUSDT', 'c': '1', 'q': '9000000', 'E': 1}, {'s': 'BBBUSDT', 'c': '1', 'q': '9000000', 'E': 1}]))
    f.tick_at = env.clock['now']
    BTC = dict(symbol='BTCUSDT', qv=0)
    rest = [dict(symbol='AAAUSDT', qv=9e6), dict(symbol='BBBUSDT', qv=9e6), dict(symbol=CJK, qv=6.74e6), BTC]
    r = f.audit_universe(rest)
    assert r['diff'] == [CJK] and r['boundary_only'] is False
    saved = json.load(open(env.tmp / 'spotcache' / SF.AUDIT_FILE, encoding='utf-8'))
    day = next(iter(saved.values()))
    assert day['uni_syms'] == [CJK] and day['uni_diff'] == 1
    f.audit_universe(rest)
    assert f._day()['uni_syms'] == [CJK]                                # no duplicates


def test_a_frame_difference_persists_its_symbols_capped(env):
    f = env.feed
    syms = [f'C{i:02d}USDT' for i in range(30)]
    for s in syms:
        f.cache.merge(s, np.array([[END - (config.WINDOW_BARS - 1 - k) * H, 1, 2, 0.5, 1.5, 10, 15] for k in range(config.WINDOW_BARS)], dtype=np.float64))
        f._seed_tried.add(s)
    import pandas as pd
    data = {}
    for s in syms:
        fr = f._feed_frame(s, END).copy()
        fr.loc[fr.index[-1], 'close'] += 1.0                            # REST disagrees on the last bar
        data[s] = fr
    data['BTCUSDT'] = data[syms[0]]
    f.audit_frames(data, syms)
    got = f._day()['diff_syms']
    assert got == syms[:SF.DIFF_SYMS_KEEP] and len(got) == 20


# ---------------------------------------------------------------- (4) execution: undersized info line
class _Ctx:
    telegram_prefix = '[LIVE]'


def _sig(real, target, p='live'):
    return {f'{p}_real_risk_usd': real, f'{p}_risk_usd': target}


def test_the_undersized_note_appears_only_below_half_of_the_target():
    assert execution._undersized_note(_sig(0.47, 1.0), 'live', 'QNTUSDT', _Ctx) == \
        '[LIVE] ℹ️ QNTUSDT: الكمية اتقرّبت لأقرب خطوة للعملة - المخاطرة الفعلية 0.47$ (47% من المستهدف 1.00$)'
    assert execution._undersized_note(_sig(0.5, 1.0), 'live', 'X', _Ctx) is None
    assert execution._undersized_note(_sig(0.99, 1.0), 'live', 'X', _Ctx) is None
    assert execution._undersized_note({}, 'live', 'X', _Ctx) is None
    assert execution._undersized_note(_sig(None, 1.0), 'live', 'X', _Ctx) is None
    assert execution._undersized_note(_sig(0.1, 0), 'live', 'X', _Ctx) is None
