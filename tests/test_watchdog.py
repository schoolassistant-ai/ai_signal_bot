"""A3: the external watchdog's verifier (watchdog.py). No network: positions, orders and pings are fakes. Pins the hard rules: read-only, no trading imports, no trades.LOCK,
failures never escape, the ping URL is never logged, default off."""
import ast
import inspect
import logging
import os

import pytest

import bot
import config
import execution
import watchdog as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1_800_000_000.0


class Rig:
    def __init__(self, positions=None, stops=None, ignore=(), beats=None):
        self.positions = positions if positions is not None else []
        self.stops = stops if stops is not None else {}
        self.oks, self.fails, self.reads_fail, self.orders_fail = 0, [], False, set()
        self.t = NOW
        self.v = W.Verifier(self._positions, self._algos, lambda: setattr(self, 'oks', self.oks + 1), lambda r: self.fails.append(r),
                            clock=lambda: self.t, ignore=ignore, beats={'cycle': NOW, 'live': NOW} if beats is None else beats, started=NOW)

    def _positions(self):
        if self.reads_fail:
            raise RuntimeError('429')
        return self.positions

    def _algos(self, sym):
        if sym in self.orders_fail:
            raise RuntimeError('boom')
        return self.stops.get(sym, [])

    def tick(self, s=300):
        self.t += s
        for k in list(self.v.beats):
            self.v.beats[k] = self.t                                   # the loops are alive unless a test says otherwise
        return self.v.run_once()


def pos(sym, amt=2.0, age_s=3600):
    return {'symbol': sym, 'position_amt': amt, 'update_time': int((NOW - age_s) * 1000)}


def stop(side='SELL', close=True, kind='STOP_MARKET'):
    return {'orderType': kind, 'closePosition': 'true' if close else 'false', 'side': side, 'algoStatus': 'NEW'}


def test_defaults_are_off_and_nothing_starts(monkeypatch):
    assert config.WATCHDOG_ENABLED is False and config.WATCHDOG_URL == '' and config.WATCHDOG_IGNORE_SYMBOLS == ()
    assert config.WATCHDOG_INTERVAL_S >= 60 and 'WATCHDOG_ENABLED' in config.FEATURE_FLAGS
    assert W.start() is None
    monkeypatch.setattr(config, 'WATCHDOG_ENABLED', True)
    assert W.start() is None                                           # enabled but no URL / key: not started


def test_all_protected_pings_ok_and_nothing_else():
    r = Rig([pos('AAAUSDT'), pos('BBBUSDT', -3.0)], {'AAAUSDT': [stop('SELL')], 'BBBUSDT': [stop('BUY')]})
    assert r.tick() == [] and r.oks == 1 and r.fails == []


def test_a_missing_stop_needs_two_passes_in_a_row():
    r = Rig([pos('AAAUSDT')], {})
    assert r.tick() == [] and r.fails == [] and r.oks == 1             # first pass: could be a stop being replaced
    problems = r.tick()
    assert len(problems) == 1 and 'AAAUSDT' in problems[0] and len(r.fails) == 1 and 'AAAUSDT' in r.fails[0]


def test_a_stop_that_comes_back_clears_the_streak():
    r = Rig([pos('AAAUSDT')], {})
    r.tick()
    r.stops['AAAUSDT'] = [stop('SELL')]
    assert r.tick() == [] and r.v.missing == {}
    r.stops['AAAUSDT'] = []
    assert r.tick() == [] and r.fails == []                            # the streak restarted from zero


@pytest.mark.parametrize('order', [stop('BUY'), stop('SELL', close=False), stop('SELL', kind='TAKE_PROFIT_MARKET'), {'orderType': 'LIMIT', 'side': 'SELL', 'closePosition': 'false'}])
def test_only_a_closing_stop_on_the_closing_side_counts(order):
    r = Rig([pos('AAAUSDT', 2.0)], {'AAAUSDT': [order]})
    r.tick()
    assert r.tick() and r.fails


def test_a_short_needs_a_buy_stop():
    r = Rig([pos('AAAUSDT', -2.0)], {'AAAUSDT': [stop('SELL')]})
    r.tick()
    assert r.tick() and r.fails
    r2 = Rig([pos('AAAUSDT', -2.0)], {'AAAUSDT': [stop('BUY')]})
    assert r2.tick() == [] and r2.tick() == []


def test_a_manual_position_without_a_stop_alerts_too():
    r = Rig([pos('MANUSDT')], {})
    r.tick()
    assert r.tick() and 'MANUSDT' in r.fails[0]


def test_ignored_symbols_are_skipped_and_the_default_ignores_nothing():
    r = Rig([pos('MANUSDT')], {}, ignore=('manusdt', ' '))
    assert r.tick() == [] and r.tick() == [] and r.fails == [] and r.oks == 2
    assert Rig().v.ignore == set()


def test_a_position_changed_moments_ago_is_not_judged_yet():
    r = Rig([pos('NEWUSDT', age_s=60)], {})
    r.t = NOW
    assert r.v.run_once() == [] and r.v.run_once() == [] and r.fails == [] and r.v.missing == {}


def test_a_position_that_closed_leaves_no_streak_behind():
    r = Rig([pos('AAAUSDT')], {})
    r.tick()
    r.positions = []
    assert r.tick() == [] and r.v.missing == {}


def test_an_unreadable_account_is_reported_after_two_passes_not_one():
    r = Rig([pos('AAAUSDT')], {'AAAUSDT': [stop()]})
    r.reads_fail = True
    assert r.tick() is None and r.oks == 0 and r.fails == []           # one failed pass: neither green nor red
    p = r.tick()
    assert p and 'cannot read' in p[0] and len(r.fails) == 1
    r.reads_fail = False
    assert r.tick() == [] and r.oks == 1                               # recovered


def test_an_unreadable_order_list_counts_as_unreadable_not_as_missing():
    r = Rig([pos('AAAUSDT')], {})
    r.orders_fail = {'AAAUSDT'}
    assert r.tick() is None and r.tick() and 'cannot read' in r.fails[0] and r.v.missing == {}


def test_a_stale_hourly_cycle_or_sl_tick_fails_at_once():
    r = Rig([], {})
    r.t = NOW + W.HOURLY_STALE_S + 60
    r.v.beats['live'] = r.t                                            # only the cycle is stale
    p = r.v.run_once()
    assert p and 'hourly cycle stale' in p[0]
    r2 = Rig([], {})
    r2.t = NOW + W.SL_TICK_STALE_S + 10
    r2.v.beats['cycle'] = r2.t
    p2 = r2.v.run_once()
    assert p2 and 'SL watchdog stale' in p2[0]


def test_a_missing_live_beat_is_not_judged_when_the_live_engine_never_started():
    r = Rig([], {}, beats={'cycle': NOW})
    r.t = NOW + 3000
    r.v.beats['cycle'] = r.t
    assert r.v.run_once() == [] and r.fails == []


def test_beat_never_raises(monkeypatch):
    class Boom(dict):
        def __setitem__(self, k, v):
            raise RuntimeError('x')
    monkeypatch.setattr(W, '_beats', Boom())
    W.beat('cycle')


# ------------------------------------------------------------------ pings and secrecy
def test_pings_go_to_the_url_and_fail_adds_the_fail_path(monkeypatch):
    monkeypatch.setattr(config, 'WATCHDOG_URL', 'https://hc-ping.com/secret-uuid-123')
    calls = []
    monkeypatch.setattr(W.requests, 'get', lambda url, timeout=0: calls.append(('GET', url, timeout)))
    monkeypatch.setattr(W.requests, 'post', lambda url, data=None, timeout=0: calls.append(('POST', url, data)))
    W.ping_ok()
    W.ping_fail('x' * 900)
    assert calls[0][:2] == ('GET', 'https://hc-ping.com/secret-uuid-123') and calls[1][:2] == ('POST', 'https://hc-ping.com/secret-uuid-123/fail') and len(calls[1][2]) == 500


def test_the_url_never_reaches_a_log_line(monkeypatch, caplog):
    url = 'https://hc-ping.com/secret-uuid-123'
    monkeypatch.setattr(config, 'WATCHDOG_URL', url)

    def boom(*a, **k):
        raise RuntimeError(f'connection to {url} failed')
    def path_only(*a, **k):                                            # what requests really prints: the host and the url PATH, not the full URL
        raise RuntimeError("HTTPSConnectionPool(host='hc-ping.com', port=443): Max retries exceeded with url: /secret-uuid-123 (timed out)")
    with caplog.at_level(logging.DEBUG):
        for fn in (boom, path_only):
            monkeypatch.setattr(W.requests, 'get', fn)
            monkeypatch.setattr(W.requests, 'post', fn)
            W.ping_ok()
            W.ping_fail('x')
    assert 'secret-uuid-123' not in caplog.text and 'RuntimeError' in caplog.text          # only the exception class is logged


def test_no_url_means_no_ping(monkeypatch):
    called = []
    monkeypatch.setattr(W.requests, 'get', lambda *a, **k: called.append(1))
    monkeypatch.setattr(W.requests, 'post', lambda *a, **k: called.append(1))
    W.ping_ok()
    W.ping_fail('x')
    assert called == []


def test_the_url_is_a_secret_everywhere_secrets_are_listed():
    assert "'WATCHDOG_URL'" in open(os.path.join(ROOT, 'backup.py'), encoding='utf-8').read()
    assert "'WATCHDOG_URL'" in open(os.path.join(ROOT, 'train_futures.py'), encoding='utf-8').read()


# ------------------------------------------------------------------ hard rules
def test_the_module_is_read_only_and_imports_no_trading_code():
    tree = ast.parse(open(os.path.join(ROOT, 'watchdog.py'), encoding='utf-8').read())
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported |= {a.name.split('.')[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            imported.add((n.module or '').split('.')[0])
    assert imported <= {'logging', 'threading', 'time', 'requests', 'config', 'binance_account'}, imported
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {'trades', 'execution', 'bot', 'LOCK'} and not attrs & {'LOCK', 'new_order', 'new_algo_order', 'cancel_order', 'cancel_algo_order', 'delete', 'put'}
    http = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == 'requests'}
    assert http == {'get', 'post'}                                      # only the heartbeat pings


def test_the_exchange_reads_are_gets_through_the_guarded_read_only_client(monkeypatch):
    import binance_account
    seen = []
    monkeypatch.setattr(binance_account, '_request', lambda method, path, params=None, **k: seen.append((method, path, params)) or [])
    W._algos('AAAUSDT')
    assert seen == [('GET', '/fapi/v1/openAlgoOrders', {'symbol': 'AAAUSDT'})]


def test_a_failing_pass_never_stops_the_loop(monkeypatch):
    class Stop(Exception):
        pass
    naps, runs = [], []

    class V:
        def run_once(self):
            runs.append(1)
            raise RuntimeError('anything at all')
    monkeypatch.setattr(W.time, 'sleep', lambda s: (naps.append(s), (_ for _ in ()).throw(Stop()) if len(naps) >= 4 else None)[0])
    with pytest.raises(Stop):
        W._loop(V())
    assert len(runs) == 3                                               # it kept going after every failure


def test_the_hooks_are_in_place_and_cheap():
    loop = inspect.getsource(execution._sl_watchdog_loop)
    assert "if ctx is _LIVE_CTX:" in loop and "watchdog.beat('live')" in loop
    hourly = inspect.getsource(bot._run_hourly_cycle)
    assert "watchdog.beat('cycle')" in hourly
    main = inspect.getsource(bot.main)
    assert main.index('live_start_sl_watchdog') < main.index('watchdog.start()')


def test_a_configured_live_engine_that_never_beat_is_stale_not_green():
    r = Rig([], {}, beats={'cycle': NOW})
    r.v.live_expected = True
    r.t = NOW + W.SL_TICK_STALE_S + 30
    r.v.beats['cycle'] = r.t
    p = r.v.run_once()
    assert p and 'live SL watchdog stale' in p[0] and r.oks == 0


def test_hedge_mode_rows_of_one_symbol_do_not_mask_each_other():
    long_row = dict(pos('AAAUSDT', 2.0), position_side='LONG')
    short_row = dict(pos('AAAUSDT', -2.0), position_side='SHORT')
    r = Rig([long_row, short_row], {'AAAUSDT': [stop('BUY')]})          # only the SHORT is protected
    r.tick()
    p = r.tick()
    assert p and 'AAAUSDT' in p[0] and set(r.v.missing) == {'AAAUSDT/LONG'}
    r.stops['AAAUSDT'] = [stop('BUY'), stop('SELL')]
    assert r.tick() == [] and r.v.missing == {}
