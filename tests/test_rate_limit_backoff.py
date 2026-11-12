"""T0.4e: Binance 418/429 handling, bounded kline fetch, and exchange maintenance that never waits for market data.
Incident 2026-11-12 12:00 UTC: a 418/429 on spot was answered with sleep-and-retry on 8 threads x 2 bases x 4 tries per
symbol (Retry-After ignored); the stuck fetch kept the live reconcile from running, so a flat live BTCUSDT stayed
'open'. No network: requests.Session.get, time and every exchange call are mocked."""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import account_sync
import binance
import bot
import config
import execution
import telegram
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


class Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload if payload is not None else [], headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    binance._BACKOFF.clear()
    clock = {'t': 1_000_000.0}
    monkeypatch.setattr(binance, '_now', lambda: clock['t'])
    sleeps = []
    monkeypatch.setattr(binance.time, 'sleep', lambda s: sleeps.append(s))
    binance.BAN_NOTIFIER = None
    yield type('Env', (), {'clock': clock, 'sleeps': sleeps})
    binance._BACKOFF.clear()
    binance.BAN_NOTIFIER = None


def _script(monkeypatch, responses):
    """S.get returns the scripted responses in order (the last one repeats) and records every request."""
    calls = []

    def get(url, params=None, timeout=None):
        calls.append(url)
        i = min(len(calls) - 1, len(responses) - 1)
        r = responses[i]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(binance.S, 'get', get)
    return calls


def test_a_429_stops_everything_after_ONE_request_and_never_sleeps_or_tries_the_other_base(monkeypatch, _clean):
    calls = _script(monkeypatch, [Resp(429, headers={'Retry-After': '30'})])
    with pytest.raises(binance.RateLimited) as ei:
        binance._get('/api/v3/klines')
    assert len(calls) == 1, 'one request only: no retry, no second base'
    assert _clean.sleeps == [], 'never sleep-and-retry inside a ban'
    assert ei.value.until == pytest.approx(_clean.clock['t'] + 30)
    assert binance.backoff_remaining('spot') == pytest.approx(30)


def test_while_banned_no_request_is_sent_at_all_and_it_resumes_after_retry_after(monkeypatch, _clean):
    calls = _script(monkeypatch, [Resp(429, headers={'Retry-After': '30'}), Resp(200, [1])])
    with pytest.raises(binance.RateLimited):
        binance._get('/api/v3/klines')
    for _ in range(20):
        with pytest.raises(binance.RateLimited):
            binance._get('/api/v3/ticker/price')
    assert len(calls) == 1, '20 more calls during the ban sent nothing'
    _clean.clock['t'] += 31
    assert binance._get('/api/v3/ticker/price') == [1]
    assert len(calls) == 2


def test_defaults_without_retry_after_and_escalation_on_consecutive_hits(monkeypatch, _clean):
    _script(monkeypatch, [Resp(418)])
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    assert binance.backoff_remaining('spot') == pytest.approx(config.BAN_DEFAULT_418_SECONDS)
    _clean.clock['t'] += config.BAN_DEFAULT_418_SECONDS + 1
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    assert binance.backoff_remaining('spot') == pytest.approx(config.BAN_DEFAULT_418_SECONDS * 2), 'doubles per consecutive hit'


def test_a_success_resets_the_escalation(monkeypatch, _clean):
    _script(monkeypatch, [Resp(429), Resp(200, [1]), Resp(429)])
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    _clean.clock['t'] += 1000
    assert binance._get('/x') == [1]
    _clean.clock['t'] += 1
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    assert binance.backoff_remaining('spot') == pytest.approx(config.BAN_DEFAULT_429_SECONDS)


def test_futures_market_data_has_its_own_independent_group(monkeypatch, _clean):
    calls = _script(monkeypatch, [Resp(429, headers={'Retry-After': '60'}), Resp(200, [7])])
    with pytest.raises(binance.RateLimited):
        binance._get('/api/v3/klines')
    assert binance._get('/fapi/v1/ticker/price', bases=[config.FUTURES_BASE], tries=1) == [7]
    assert len(calls) == 2 and binance.backoff_remaining(config.FUTURES_BASE) == 0


def test_one_alert_per_ban_not_one_per_hit(monkeypatch, _clean):
    _script(monkeypatch, [Resp(429, headers={'Retry-After': '30'})])
    alerts = []
    binance.BAN_NOTIFIER = lambda group, until, code: alerts.append((group, code))
    for _ in range(30):
        with pytest.raises(binance.RateLimited):
            binance._get('/x')
    assert alerts == [('spot', 429)]
    _clean.clock['t'] += config.BAN_ALERT_MIN_GAP_SECONDS + 100       # a later, separate ban
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    assert len(alerts) == 2


def test_a_failing_notifier_never_breaks_the_request_path(monkeypatch, _clean):
    _script(monkeypatch, [Resp(429)])
    binance.BAN_NOTIFIER = lambda *a: (_ for _ in ()).throw(RuntimeError('telegram down'))
    with pytest.raises(binance.RateLimited):
        binance._get('/x')


def test_eight_threads_share_one_ban_exactly_one_request_total(monkeypatch, _clean):
    calls = _script(monkeypatch, [Resp(429, headers={'Retry-After': '30'})])
    gate = threading.Barrier(8)
    errs = []

    def worker():
        gate.wait()
        try:
            binance._get('/api/v3/klines')
        except binance.RateLimited as e:
            errs.append(e)
    ts = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(errs) == 8 and len(calls) <= 8, 'at most the 8 simultaneous first requests, never a retry wave'
    assert _clean.sleeps == []
    more = len(calls)
    with pytest.raises(binance.RateLimited):
        binance._get('/x')
    assert len(calls) == more


def test_other_failures_keep_the_old_retry_behaviour(monkeypatch, _clean):
    calls = _script(monkeypatch, [RuntimeError('reset'), Resp(200, [3])])
    assert binance._get('/x') == [3]
    assert len(calls) == 2


# ---------------- bounded fetch ----------------

def test_fetch_all_aborts_on_the_first_ban_and_does_not_ask_for_the_rest(monkeypatch):
    seen = []

    def klines(s, bars):
        seen.append(s)
        raise binance.RateLimited('spot', 1e12, 429)
    monkeypatch.setattr(binance, 'klines', klines)
    out = bot.fetch_all([f'C{i}USDT' for i in range(100)])
    assert out == {} and bot.FETCH_STATE['aborted'] is True and 'rate-limited (429)' in bot.FETCH_STATE['reason']
    assert len(seen) <= 8, f'only the in-flight first wave may have asked: {len(seen)}'


def test_fetch_all_deadline_bounds_the_wall_clock(monkeypatch):
    monkeypatch.setattr(config, 'FETCH_MAX_SECONDS', 0.3)
    release = threading.Event()
    monkeypatch.setattr(binance, 'klines', lambda s, bars: (release.wait(5), None)[1])
    t0 = time.monotonic()
    out = bot.fetch_all([f'C{i}USDT' for i in range(50)])
    took = time.monotonic() - t0
    release.set()
    assert took < 2.5, f'fetch must not run unbounded (took {took:.1f}s)'
    assert bot.FETCH_STATE['aborted'] is True and 'exceeded' in bot.FETCH_STATE['reason'] and out == {}


def test_fetch_all_healthy_is_unchanged(monkeypatch):
    t0 = datetime(2026, 10, 29)
    monkeypatch.setattr(binance, 'klines', lambda s, bars: _ohlc_series(10, t0))
    out = bot.fetch_all(['AUSDT', 'BUSDT'])
    assert set(out) == {'AUSDT', 'BUSDT'} and bot.FETCH_STATE['aborted'] is False


# ---------------- run_cycle: maintenance never waits for market data ----------------

def _cycle_env(monkeypatch, fetch):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    order = []
    monkeypatch.setattr(account_sync, 'sync', lambda st: order.append('sync'))
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: order.append('reconcile'))
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    monkeypatch.setattr(execution, 'live_reconcile', lambda st: order.append('live_reconcile'))
    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {'force_manual': False})

    def fetch_all(symbols):
        order.append('fetch')
        return fetch()
    monkeypatch.setattr(bot, 'fetch_all', fetch_all)
    monkeypatch.setattr(bot, '_now', lambda: datetime(2026, 10, 29, 1, 1))
    return order


def test_maintenance_runs_BEFORE_the_fetch_and_a_banned_fetch_skips_only_the_signals(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, **k: sent.append(t))

    def banned(symbols=None):
        bot.FETCH_STATE.update(aborted=True, reason='rate-limited (429) on spot')
        return {}
    order = _cycle_env(monkeypatch, banned)
    sig = trades.new_signal('ERAUSDT', 'ERA', 0.01, 'LONG', datetime(2026, 10, 28), 100.0, 2.0, 0.5, 'ERAUSDT')
    sig['no_data_count'] = 0
    bot.STATE['open'] = [sig]
    bot.run_cycle()
    assert order[:3] == ['sync', 'reconcile', 'live_reconcile'] and order[3] == 'fetch', order
    assert 'fetch' in order and order.index('fetch') == 3, 'maintenance first, then exactly one fetch'
    assert order.count('live_reconcile') == 1, 'an aborted cycle must not run the second maintenance'
    assert sig['no_data_count'] == 0, 'an infrastructure outage must never count toward the NO_DATA force-close'
    assert bot.STATE['open'] == [sig] and not [m for m in sent if 'بيانات' in m]


def test_a_healthy_cycle_runs_maintenance_before_AND_after_step_one(monkeypatch):
    t0 = datetime(2026, 10, 29, 0, 0)
    order = _cycle_env(monkeypatch, lambda: {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
                                              'ERAUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    bot.run_cycle()
    assert order.count('live_reconcile') == 2 and order.index('fetch') > order.index('live_reconcile')


def test_missing_btc_without_a_ban_also_skips_signals_but_keeps_maintenance(monkeypatch):
    order = _cycle_env(monkeypatch, lambda: {'ERAUSDT': _ohlc_series(10, datetime(2026, 10, 29))})
    bot.run_cycle()
    assert order == ['sync', 'reconcile', 'live_reconcile', 'fetch']


def test_a_failing_universe_refresh_uses_the_cache_or_stops_after_maintenance(monkeypatch):
    order = _cycle_env(monkeypatch, lambda: {})

    def boom(force=False):
        raise binance.RateLimited('spot', 1e12, 418)
    monkeypatch.setattr(bot, 'refresh_universe', boom)
    monkeypatch.setitem(bot.UNIVERSE, 'rows', [])
    bot.run_cycle()
    assert order == ['sync', 'reconcile', 'live_reconcile'], 'no cached universe: maintenance only, no fetch'
    order.clear()
    monkeypatch.setitem(bot.UNIVERSE, 'rows', [{'symbol': 'ERAUSDT', 'base': 'ERA', 'tick': 0.01}])
    bot.run_cycle()
    assert order[3] == 'fetch', 'a stale cached universe still lets the cycle continue'


def test_the_incident_a_flat_live_position_is_finalized_while_spot_is_banned(monkeypatch):
    """live BTCUSDT-2026111200: tracked 'open', exchange flat, spot banned -> finalized by the pre-fetch maintenance."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, **k: sent.append(t))
    monkeypatch.setattr(account_sync, 'sync', lambda st: None)
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {'force_manual': False})
    live = execution._LIVE_CTX.be
    monkeypatch.setattr(live, 'enabled', lambda: True)
    monkeypatch.setattr(live, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(live, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(live, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(live, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(live, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(execution.journal, 'resolve_close', lambda sig, p, fsym: None)
    sig = trades.new_signal('BTCUSDT', 'BTC', 0.1, 'SHORT', datetime(2026, 11, 12), 74015.6, 500.0, 0.5, 'BTCUSDT')
    sig['live_status'] = 'open'
    sig['live_qty'] = 0.002
    bot.STATE['open'] = [sig]

    def banned(symbols=None):
        bot.FETCH_STATE.update(aborted=True, reason='rate-limited (429) on spot')
        return {}
    monkeypatch.setattr(bot, 'fetch_all', banned)
    monkeypatch.setattr(bot, '_now', lambda: datetime(2026, 11, 12, 12, 1))
    bot.run_cycle()
    assert sig['live_status'] == 'closed' and sig['live_closed_at']
    assert any('🏁' in m for m in sent)


def test_ban_alert_text_is_exact(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, **k: sent.append(t))
    monkeypatch.setattr(bot.time, 'time', lambda: 1_000_000.0)
    bot._notify_ban('spot', 1_000_000.0 + 125 * 60, 429)
    until = datetime.fromtimestamp(1_000_000.0 + 125 * 60, timezone.utc).strftime('%H:%M')
    assert sent == [f"⚠️ Binance رفض الطلبات (429) على السبوت (شموع السوق) - وقفنا كل الطلبات لمدة ~125 دقيقة (لحد {until} UTC). "
                    f"الصفقات المفتوحة والـ SL مش متأثرة، بس مفيش إشارات جديدة لحد ما تخلص."]


# ---------------- exec_debug fill time ----------------

def test_exec_debug_prints_the_exchange_fill_time_for_a_leg_no_reconcile_has_recorded(monkeypatch):
    import binance_execution as be
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(be, 'enabled', lambda: True)
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', datetime(2026, 11, 12), 100.0, 2.0, 0.5, 'PEPEUSDT')
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    bot.STATE['open'] = [sig]
    fill_ms = int(datetime(2026, 11, 12, 11, 36, 12).replace(tzinfo=__import__('datetime').timezone.utc).timestamp() * 1000)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'query_algo_order', lambda cid: None)
    monkeypatch.setattr(be, 'query_order', lambda symbol, cid: {'status': 'FILLED', 'avgPrice': '104.0', 'updateTime': fill_ms})
    text = execution.debug_orders_text('PEPEUSDT', bot.STATE)
    assert 'not yet recorded by a reconcile pass' in text
    assert 'exchange fill time 2026-11-12 11:36:12 UTC' in text
    assert 'just now' not in text


def test_simultaneous_in_flight_429s_do_not_inflate_the_escalation(monkeypatch, _clean):
    class R:
        status_code, headers = 429, {}
    for _ in range(8):                      # 8 threads whose requests were already in flight when the ban started
        binance._register_ban('spot', R())
    assert binance.backoff_remaining('spot') == pytest.approx(config.BAN_DEFAULT_429_SECONDS)


def test_every_ban_logs_status_retry_after_and_used_weight(monkeypatch, _clean, caplog):
    import logging
    _script(monkeypatch, [Resp(429, headers={'Retry-After': '45', 'X-MBX-USED-WEIGHT-1M': '6123'})])
    with caplog.at_level(logging.WARNING, logger='binance'):
        with pytest.raises(binance.RateLimited):
            binance._get('/api/v3/klines')
    msg = ' '.join(r.getMessage() for r in caplog.records)
    assert 'HTTP 429' in msg and "Retry-After='45'" in msg and '6123' in msg and '/api/v3/klines' in msg
