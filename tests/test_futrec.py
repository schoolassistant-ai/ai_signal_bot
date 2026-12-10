"""A20 futures recorder (first slice): record-only, public endpoints, default off, atomic files, explicit gaps, stops on a ban. No network."""
import ast
import os

import pytest

import futrec

T0 = 1_796_000_000 - (1_796_000_000 % 3600) + 75          # HH:01:15 of some hour


def _info():
    def s(sym, status='TRADING', ct='PERPETUAL', q='USDT'):
        return dict(symbol=sym, status=status, contractType=ct, quoteAsset=q, onboardDate=1, deliveryDate=4133404800000)
    return {'symbols': [s('BTCUSDT'), s('ETHUSDT'), s('AAAUSDT'), s('BBBUSDT'), s('OLDUSDT', status='SETTLING'), s('CCCUSDT', ct='CURRENT_QUARTER'), s('XXXBUSD', q='BUSD')]}


def _tick(**qv):
    return [dict(symbol=k, quoteVolume=str(v), lastPrice='1.5') for k, v in qv.items()]


class Fake:
    def __init__(self, tick, fail=(), ban_after=None):
        self.tick, self.fail, self.ban_after, self.calls, self.ban_until = tick, set(fail), ban_after, [], 0.0
        self.oi_n = 0

    def get(self, path, params=None):
        self.calls.append((path, (params or {}).get('symbol')))
        if path.endswith('exchangeInfo'):
            return _info()
        if path.endswith('ticker/24hr'):
            return self.tick
        if path.endswith('premiumIndex'):
            if 'premium' in self.fail:
                raise RuntimeError('boom')
            return [dict(symbol=s, markPrice='1', indexPrice='1', lastFundingRate='0.0001', nextFundingTime=9, interestRate='0.0001', time=T0 * 1000) for s in ('BTCUSDT', 'ETHUSDT', 'AAAUSDT')]
        if path.endswith('openInterest'):
            self.oi_n += 1
            if self.ban_after is not None and self.oi_n > self.ban_after:
                raise futrec.Banned(T0 + 600, 418)
            if params['symbol'] in self.fail:
                raise RuntimeError('boom')
            return dict(symbol=params['symbol'], openInterest='123', time=T0 * 1000)
        raise AssertionError(path)


def rec(tmp_path, fake, now=T0):
    c = {'t': now}
    return futrec.Recorder(root=str(tmp_path), fetcher=fake, clock=lambda: c['t'], sleep=lambda s: None, floor=5e6, hc_url=''), c


def test_default_off_and_the_module_imports_no_trading_code():
    assert futrec.enabled() is False
    assert futrec.main() == 0
    tree = ast.parse(open(futrec.__file__, encoding='utf-8').read())
    names = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not names & {'bot', 'execution', 'trades', 'telegram', 'journal', 'config', 'binance', 'binance_execution', 'binance_live_execution', 'account_sync'}


def test_only_public_market_data_paths_are_ever_called(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6, BBBUSDT=1e6))
    rec(tmp_path, f)[0].cycle(T0)
    assert {p for p, _ in f.calls} == {'/fapi/v1/exchangeInfo', '/fapi/v1/ticker/24hr', '/fapi/v1/premiumIndex', '/fapi/v1/openInterest'}
    src = open(futrec.__file__, encoding='utf-8').read().lower()
    assert 'signature' not in src and 'x-mbx-apikey' not in src and 'api_key' not in src


def test_the_universe_keeps_every_perpetual_with_its_reason_and_always_btc_eth():
    rows, recd = futrec.select_universe(_info(), _tick(BTCUSDT=1, ETHUSDT=1, AAAUSDT=9e6, BBBUSDT=1e6, OLDUSDT=9e9), 5e6)
    by = {r['symbol']: r for r in rows}
    assert recd == ['AAAUSDT', 'BTCUSDT', 'ETHUSDT'] and set(by) == {'BTCUSDT', 'ETHUSDT', 'AAAUSDT', 'BBBUSDT', 'OLDUSDT'}
    assert by['BBBUSDT']['excluded_reason'] == 'volume' and by['OLDUSDT']['excluded_reason'] == 'not_trading' and by['BTCUSDT']['in_recorded_set'] is True


def test_a_cycle_writes_universe_premium_oi_and_a_manifest_with_checksums(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6, BBBUSDT=1e6))
    r, _ = rec(tmp_path, f)
    e = r.cycle(T0)
    assert e['complete'] and e['gaps'] == 0 and set(e['series']) == {'universe', 'premium', 'oi'}
    prem = futrec.read_part(os.path.join(str(tmp_path), e['series']['premium']['file']))
    assert {x['symbol'] for x in prem} == {'BTCUSDT', 'ETHUSDT', 'AAAUSDT'} and all('ts_received' in x and x['ts_exchange'] for x in prem)
    oi = futrec.read_part(os.path.join(str(tmp_path), e['series']['oi']['file']))
    assert len(oi) == 3 and oi[0]['open_interest'] == '123'
    m = futrec.load_manifest(str(tmp_path), T0)
    assert m['hours'][futrec._hh(T0)]['series']['oi']['sha256'] == e['series']['oi']['sha256']
    assert not [n for _, _, fs in os.walk(str(tmp_path)) for n in fs if n.endswith('.tmp')]


def test_an_hour_already_recorded_is_not_recorded_twice_after_a_restart(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6))
    r, _ = rec(tmp_path, f)
    assert r.cycle(T0) is not None
    n = len(f.calls)
    r2, _ = rec(tmp_path, Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6)))
    assert r2.cycle(T0) is None and len(f.calls) == n


def test_a_failed_poll_is_an_explicit_gap_row_never_a_missing_one(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6), fail=('AAAUSDT',))
    e = rec(tmp_path, f)[0].cycle(T0)
    oi = futrec.read_part(os.path.join(str(tmp_path), e['series']['oi']['file']))
    gaps = [x for x in oi if x.get('gap')]
    assert [g['symbol'] for g in gaps] == ['AAAUSDT'] and e['gaps'] == 1 and len(oi) == 3
    f2 = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6), fail=('premium',))
    e2 = rec(tmp_path / 'b', f2)[0].cycle(T0)
    assert e2['series']['premium']['gaps'] == 3


def test_a_ban_stops_the_cycle_at_once_and_the_rest_are_gap_rows(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6), ban_after=1)
    e = rec(tmp_path, f)[0].cycle(T0)
    oi = futrec.read_part(os.path.join(str(tmp_path), e['series']['oi']['file']))
    assert f.oi_n == 2 and [bool(x.get('gap')) for x in oi] == [False, True, True] and e['gaps'] == 2        # no request after the 418


def test_the_fetcher_stops_on_418_and_refuses_until_the_retry_after(monkeypatch):
    class R:
        status_code, headers = 418, {'Retry-After': '120'}
    class S:
        n = 0
        def get(self, *a, **k):
            S.n += 1
            return R()
    c = {'t': 1000.0}
    fe = futrec.Fetcher(session=S(), clock=lambda: c['t'], sleep=lambda s: None)
    with pytest.raises(futrec.Banned):
        fe.get('/x')
    with pytest.raises(futrec.Banned):
        fe.get('/x')
    assert S.n == 1                                                           # the second call never reached the network
    c['t'] += 200
    assert fe.ban_until < c['t']


def test_the_universe_file_is_written_at_hour_zero_and_when_the_set_changes_only(tmp_path):
    f = Fake(_tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6))
    r, c = rec(tmp_path, f, now=T0 + 3600)
    e1 = r.cycle(c['t'])
    assert 'universe' in e1['series']                                         # first run
    c['t'] += 3600
    e2 = r.cycle(c['t'])
    if futrec._hh(c['t']) != '00':
        assert 'universe' not in e2['series']
    f.tick = _tick(BTCUSDT=9e9, ETHUSDT=8e9, AAAUSDT=9e6, BBBUSDT=9e6)
    c['t'] += 3600
    assert 'universe' in r.cycle(c['t'])['series']


def test_a_restart_inside_the_hour_never_overwrites_an_existing_part(tmp_path):
    p1, _ = futrec.write_part(str(tmp_path), 'oi', T0, [{'a': 1}])
    p2, _ = futrec.write_part(str(tmp_path), 'oi', T0, [{'a': 2}])
    assert p1 != p2 and futrec.read_part(p1) == [{'a': 1}] and futrec.read_part(p2) == [{'a': 2}]


def test_next_at_is_the_next_hour_offset(tmp_path, monkeypatch):
    monkeypatch.setenv('FUTREC_OFFSET_S', '75')
    r, _ = rec(tmp_path, Fake([]))
    base = T0 - 75
    assert r.next_at(base + 10) == base + 75 and r.next_at(base + 100) == base + 3675


# ---------------------------------------------------------------- A63: startup catch-up and the OI backfill tool
def test_startup_catch_up_records_an_incomplete_current_hour_once(tmp_path, monkeypatch):
    monkeypatch.delenv('FUTREC_OFFSET_S', raising=False)
    fake = Fake(_tick(BTCUSDT=1e9, ETHUSDT=1e9))
    r, c = rec(tmp_path, fake, now=T0 + 120)                       # HH:03, the old instance died mid-hour
    r.catch_up()
    assert futrec.load_manifest(str(tmp_path), T0)['hours'][futrec._hh(T0)]['complete']
    n = len(fake.calls)
    r.catch_up()                                                   # a second restart: the hour is complete, nothing is fetched
    assert len(fake.calls) == n


@pytest.mark.parametrize('off', [-45, 3600 - 75 - 100])            # before the offset; too close to the next run
def test_startup_catch_up_leaves_the_scheduled_run_alone(tmp_path, monkeypatch, off):
    monkeypatch.delenv('FUTREC_OFFSET_S', raising=False)
    fake = Fake(_tick(BTCUSDT=1e9))
    r, _c = rec(tmp_path, fake, now=T0 + off)
    r.catch_up()
    assert fake.calls == []


def _tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location('futrec_backfill_oi', os.path.join(os.path.dirname(futrec.__file__), 'tools', 'futrec_backfill_oi.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Hist:
    def __init__(self, hour):
        self.hour, self.calls = hour, 0

    def get(self, path, params=None):
        self.calls += 1
        if params['symbol'] == 'BBBUSDT':
            return []
        return [dict(symbol=params['symbol'], sumOpenInterest='5', sumOpenInterestValue='50', timestamp=self.hour * 1000)]


def test_the_backfill_writes_a_separate_marked_series_and_touches_nothing_else(tmp_path):
    t = _tool()
    hour = T0 - T0 % 3600
    root = str(tmp_path)
    futrec.write_part(root, 'premium', hour, [dict(symbol='AAAUSDT'), dict(symbol='BBBUSDT')])
    h = Hist(hour)
    assert t.backfill_hour(root, hour, h, write=False) == 'would fetch 2 coins' and h.calls == 0
    before = sorted(os.listdir(root))
    assert t.backfill_hour(root, hour, h, write=True, sleep=lambda s: None).startswith('written: 2 rows, 1 gaps')
    assert sorted(os.listdir(root)) == sorted(before + ['oi_backfill'])          # no manifest, no oi series
    d = os.path.join(root, 'oi_backfill', f'dt={futrec._day(hour)}')
    rows = futrec.read_part(os.path.join(d, f'part-{futrec._hh(hour)}.jsonl.gz'))
    assert rows[0]['backfill'] is True and rows[0]['ts_exchange'] == hour * 1000 and rows[1]['gap'] is True
    assert t.backfill_hour(root, hour, h, write=True) == 'skipped: already backfilled'


def test_the_backfill_leaves_a_recorded_hour_alone(tmp_path):
    t = _tool()
    hour = T0 - T0 % 3600
    futrec.save_manifest(str(tmp_path), hour, {'hours': {futrec._hh(hour): {'series': {'oi': {}}, 'complete': True}}})
    assert t.backfill_hour(str(tmp_path), hour, Hist(hour), write=True) == 'skipped: the recorder has this hour'
