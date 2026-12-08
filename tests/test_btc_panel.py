"""A50 (STATUS_EXPORT_BTC): the dashboard's BTC panel from the cycle's BTC 1H candles + ONE 1d request a UTC day (export thread, :15-:50): returns, daily EMA50 / EMA200 with the 5 % seed rule,
the 'market' snapshot key only with the flag, stale / missing marked. No network."""
import json

import numpy as np
import pandas as pd
import pytest

import btc_panel as BP
import config
import status_export as se
from test_status_export import _build, NOW


def _df(closes, end='2026-12-08 10:00'):
    t = pd.date_range(end=pd.Timestamp(end), periods=len(closes), freq='h')
    return pd.DataFrame({'time': t, 'close': closes})


def test_min_days():
    assert BP.min_days(50) == 75 and BP.min_days(200) == 300


def test_returns_from_closed_candles():
    c = np.linspace(100.0, 200.0, 200)
    p = BP.compute(_df(c))
    assert p['price'] == 200.0 and p['as_of'] == '2026-12-08T11:00:00'
    for k, n in BP.RET_HOURS:
        assert p[k] == pytest.approx(round((c[-1] / c[-1 - n] - 1) * 100, 3))


def test_short_history_leaves_returns_empty_and_bad_input_is_none():
    p = BP.compute(_df([1.0, 2.0, 3.0]))
    assert p['ret_1h'] == pytest.approx(50.0) and p['ret_6h'] is None and p['ret_7d'] is None
    assert BP.compute(None) is None and BP.compute(_df([1.0])) is None and BP.compute(_df([1.0, float('nan')])) is None
    assert BP.compute(pd.DataFrame({'x': [1, 2]})) is None


def test_daily_ema50_shown_ema200_needs_days_with_the_bots_2500_bars():
    c = np.full(2500, 100.0)
    c[-1] = 110.0
    p = BP.compute(_df(c))                                                   # ends 10:00 -> the running day is left out
    assert p['days'] == 104 and p['ema50'] == pytest.approx(100.0) and p['ema50_dist_pct'] == pytest.approx(10.0)
    assert p['ema200'] is None and p['ema200_dist_pct'] is None and p['ema200_needs_days'] == 300 and p['ema50_needs_days'] is None


def test_daily_close_is_the_last_hour_of_each_complete_day():
    t = pd.date_range('2026-01-01 00:00', periods=24 * 80 + 5, freq='h')
    c = np.arange(len(t), dtype=float) + 1
    p = BP.compute(pd.DataFrame({'time': t, 'close': c}))
    assert p['days'] == 80                                                   # 80 complete days, day 81 running (5 h)
    daily = c[23::24][:80]
    a = 2 / 51
    e = daily[0]
    for v in daily[1:]:
        e = a * v + (1 - a) * e
    assert p['ema50'] == pytest.approx(e)


def test_update_keeps_the_last_good_panel():
    BP.LAST = {}
    BP.update(_df(np.linspace(1, 2, 30)))
    good = dict(BP.LAST)
    BP.update(None)
    assert BP.LAST == good and good['price'] == 2.0


def test_snapshot_unchanged_by_default_and_market_key_with_the_flag(monkeypatch):
    assert config.STATUS_EXPORT_BTC is False
    assert tuple(_build()) == se.TOP_KEYS
    monkeypatch.setattr(config, 'STATUS_EXPORT_BTC', True)
    p = BP.compute(_df(np.linspace(100.0, 200.0, 200), end=pd.Timestamp(NOW) - pd.Timedelta(hours=1)))
    from test_status_export import _facts
    f = _facts()
    f['btc'] = dict(p, extra='leak')
    snap = _build(facts=f)
    assert tuple(snap) == se.TOP_KEYS[:-1] + ('market', 'errors')
    assert tuple(snap['market']) == se.MARKET_KEYS and tuple(snap['market']['btc']) == BP.KEYS
    assert 'market' not in snap['errors'] and 'leak' not in json.dumps(snap)
    f['btc'] = dict(p, as_of='2020-01-01T00:00:00')
    assert _build(facts=f)['errors']['market'] == 'stale'
    f['btc'] = None
    s2 = _build(facts=f)
    assert s2['market'] == {'btc': None} and s2['errors']['market'] == 'no cycle yet'


def test_bot_hook_is_flag_gated():
    import inspect
    import bot
    assert "if config.STATUS_EXPORT_BTC and 'BTCUSDT' in data:" in inspect.getsource(bot.run_cycle)
    assert bot._btc_panel_facts() is None


def test_a_missing_hour_leaves_its_return_empty():
    d = _df(np.linspace(100.0, 200.0, 200))
    d = d.drop(index=len(d) - 7).reset_index(drop=True)                 # the candle 6 h before the last one is missing
    p = BP.compute(d)
    assert p['ret_6h'] is None and p['ret_1h'] is not None and p['ret_24h'] is not None


DAY = 86400000
T0 = 1765195200 + 20 * 60                                                # 2025-12-08 12:20 UTC (a quiet minute)


def _rows(n, last_open_ms):
    return [[last_open_ms - (n - 1 - i) * DAY, '0', '0', '0', str(100.0 + i), '0'] for i in range(n)]


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(BP, 'DAILY', {})
    monkeypatch.setattr(BP, '_TRY', {'next': 0.0, 'day': None, 'n': 0})


def test_daily_fetch_once_a_day_at_a_quiet_minute_and_drops_the_running_day(fresh):
    calls = []
    today0 = 1765152000000                                              # 2025-12-08 00:00 UTC
    get = lambda: calls.append(1) or _rows(400, today0)                 # the last row is the running day
    assert BP.maybe_fetch_daily(1765152000 + 3 * 60, get) == 'skip:minute'          # 00:03: the rush
    assert BP.maybe_fetch_daily(1765152000 + 52 * 60, get) == 'skip:minute'
    assert BP.maybe_fetch_daily(T0, get) == 'fetched' and len(BP.DAILY['closes']) == 399 and BP.DAILY['closes'][-1] == 100.0 + 398
    assert BP.maybe_fetch_daily(T0 + 600, get) == 'skip:done' and calls == [1]


def test_daily_fetch_failure_waits_an_hour(fresh):
    def boom():
        raise RuntimeError('ban')
    assert BP.maybe_fetch_daily(T0, boom) == 'error:RuntimeError'
    assert BP.maybe_fetch_daily(T0 + 300, boom) == 'skip:retry'
    assert BP.maybe_fetch_daily(T0 + 3600, lambda: [[1, 0, 0, 0, 'nan', 0]] * 3) == 'error:bad_rows'
    assert BP.DAILY == {}


def test_compute_uses_the_daily_candles_for_both_emas(fresh, monkeypatch):
    monkeypatch.setattr(BP, 'DAILY', {'day': '2026-12-08', 'closes': [100.0] * 399})
    c = np.full(2500, 100.0)
    c[-1] = 90.0
    p = BP.compute(_df(c))
    assert p['daily_source'] == '1d' and p['days'] == 399
    assert p['ema200'] == pytest.approx(100.0) and p['ema200_dist_pct'] == pytest.approx(-10.0) and p['ema50_dist_pct'] == pytest.approx(-10.0)
    monkeypatch.setattr(BP, 'DAILY', {})
    assert BP.compute(_df(c))['daily_source'] == '1h'


def test_compute_and_the_cycle_never_send_a_request():
    import inspect
    assert 'binance' not in inspect.getsource(BP.compute)


def test_at_most_three_tries_a_day(fresh):
    n = []

    def boom():
        n.append(1)
        raise RuntimeError('x')
    for h in range(6):
        BP.maybe_fetch_daily(T0 + h * 3600, boom)
    assert len(n) == 3 and BP.maybe_fetch_daily(T0 + 7 * 3600, boom) == 'skip:max_tries'


def test_stale_daily_closes_fall_back_to_hourly(fresh, monkeypatch):
    monkeypatch.setattr(BP, 'DAILY', {'day': '2026-12-01', 'closes': [100.0] * 399})
    assert BP.compute(_df(np.full(2500, 100.0)))['daily_source'] == '1h'


def test_the_request_uses_the_first_base_only(fresh, monkeypatch):
    import binance
    seen = {}
    monkeypatch.setattr(config, 'SPOT_BASES', ['https://a.example', 'https://b.example'])
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=4: seen.update(bases=bases, tries=tries) or [])
    BP.maybe_fetch_daily(T0)
    assert seen == {'bases': ['https://a.example'], 'tries': 1}
