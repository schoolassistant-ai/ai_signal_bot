"""A29: the /spotfeed evidence read-out (per-cycle coverage since the pre-warm deploy, timestamped check-3 real differences). Read-only: the promotion checks do not read it. No network."""
import binance
import config
from test_spotfeed import RAW_INFO, env, mini  # noqa: F401  (env is the fixture)


def _cycle(feed, cov, n=100):
    d = feed._day()
    feed._count_cov(d, cov, n, [])


def test_nothing_is_recorded_or_shown_while_prewarm_is_off(env, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', False)
    _cycle(env.feed, 1.0)
    assert 'cyc' not in env.feed._day()
    assert '📈' not in env.feed.status_text()


def test_cycles_since_prewarm_count_min_below_line_streak_and_warm_up(env, monkeypatch):
    monkeypatch.setattr(config, 'SPOTFEED_PREWARM', True)
    monkeypatch.setattr(config, 'SPOTFEED_MIN_COVERAGE', 0.98)
    _cycle(env.feed, 0.90)                       # after a process start: warm-up, apart
    for cov in (0.99, 0.97, 1.0, 0.985, 1.0):
        env.clock['now'] += 3600
        _cycle(env.feed, cov)
    d = env.feed._day()
    d['compared'] = 100                          # the day counts in the promotion window
    ro = env.feed.readout(env.feed.promotion()['days_rows'])
    assert (ro['cycles'], ro['warm'], ro['below'], ro['streak']) == (5, 1, 1, 3)
    assert ro['cov_min'] == 0.97 and ro['since']
    t = env.feed.status_text()
    assert '📈' in t and '5 دورة' in t and '97.0%' in t


def test_real_check3_differences_keep_time_and_coins_boundary_ones_do_not(env, monkeypatch):
    monkeypatch.setattr(config, 'FUTURES_ONLY', False)
    env.feed.info = binance.parse_spot_info(RAW_INFO)
    env.feed.handle_ticker_message(mini({'AAAUSDT': 9e6, 'BBBUSDT': 6e6, 'CCCUSDT': 5.05e6}))
    env.feed.tick_at = env.clock['now']
    BTC = dict(symbol='BTCUSDT', qv=0)
    rows = [dict(symbol='AAAUSDT', qv=9e6), dict(symbol='BBBUSDT', qv=6e6), BTC]          # CCC only on the feed side, at the line: boundary
    env.feed.audit_universe(rows)
    assert 'uni_real' not in env.feed._day()
    env.feed.audit_universe(rows + [dict(symbol='ZZZUSDT', qv=2e7)])
    d = env.feed._day()
    d['compared'] = 100
    assert len(d['uni_real']) == 1 and d['uni_real'][0][1] == ['ZZZUSDT'] and d['uni_real'][0][0].endswith('Z')
    ro = env.feed.readout(env.feed.promotion()['days_rows'])
    assert ro['real'][0]['n'] == 1 and ro['real'][0]['at'][0][1] == ['ZZZUSDT']
    assert '🔎' in env.feed.status_text() and 'ZZZUSDT' in env.feed.status_text()


def test_an_old_record_without_times_still_shows_day_and_coins(env):
    d = env.feed._day()
    d.update(compared=100, uni_checks=5, uni_diff=2, uni_boundary=0, uni_syms=['OLDUSDT'])
    t = env.feed.status_text()
    assert 'الوقت غير مسجل' in t and 'OLDUSDT' in t


def test_a_broken_record_never_breaks_the_status(env):
    d = env.feed._day()
    d.update(compared=100, cyc='garbage')
    assert '🛰' in env.feed.status_text()
