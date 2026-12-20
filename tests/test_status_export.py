"""A35 status export (read-only dashboard snapshot). No network: the account, healthchecks and the bucket are fakes."""
import ast
import hashlib
import hmac
import inspect
import json
from datetime import datetime

import pytest


import config
import status_export as se

NOW = datetime(2026, 12, 7, 12, 0, 0)
SECRET = 'test-secret'


def _facts(**over):
    f = dict(mode='AUTO', baseline=1000.0, equity_stop_pct=15.0, balance_fail_streak=0,
             open_live=[dict(symbol='BTCUSDT', futures='BTCUSDT', side='LONG', opened_at='2026-12-07T06:00:00', entry=100.0, sl=98.0, risk_usd=2.5,
                             seen_amt=0.5, sl_bot='unknown')],
             closed_live=[dict(symbol='ETHUSDT', side='SHORT', R=-1.0, exit='SL', closed_at='2026-12-06T10:00:00'),
                          dict(symbol='SOLUSDT', side='LONG', R=1.5, exit='TP3', closed_at='2026-12-07T09:00:00')],
             today_R=1.5, trades_today=1, daily_limit_R=3.0, rolling_R=None, rolling_window=100, rolling_threshold=-0.1, daily_blocked=False,
             max_open_live=5, risk_pct=0.35, max_leverage=5.0, flags=[('RECONCILER_ENABLED', 'false', 'default')],
             beats={'cycle': 120.0, 'live': 3.0}, uptime_s=3600.0, reconciler=dict(at='2026-12-07T00:30:00', ok=True, weight=40, crit=0, warn=1, info=0),
             books=[dict(id='champion', status='champion', feed='spot', all=dict(n=12, mean=0.1, win=0.5), rate=0.02, gaps=0, drift=False)],
             model_version='xs1-ref-2026-12', active_id=None)
    f.update(over)
    return f


ACCOUNT = dict(wallet=1010.0, upnl_total=5.0, upnl={'BTCUSDT': 5.0}, amt={'BTCUSDT': 0.5}, rows={'BTCUSDT': 1}, stops={'BTCUSDT': True})
HC = [dict(name='futrec', status='up', last_ping='2026-12-07T11:58:00+00:00')]


def _files():
    return {name: ([], 'missing') for name in se.FILES}


def _build(**kw):
    return se.build(kw.pop('facts', _facts()), kw.pop('account', ACCOUNT), kw.pop('hc', HC), kw.pop('files', _files()), NOW, **kw)


def test_exact_key_set_is_pinned():
    """The allow-list: a new field can never leak by accident."""
    snap = _build()
    assert tuple(snap) == se.TOP_KEYS
    assert tuple(snap['account']) == se.ACCOUNT_KEYS
    assert tuple(snap['positions'][0]) == se.POSITION_KEYS
    assert tuple(snap['pnl']) == se.PNL_KEYS
    assert tuple(snap['pnl']['recent'][0]) == se.RECENT_KEYS
    assert tuple(snap['pnl']['weekly'][0]) == se.WEEK_KEYS
    assert tuple(snap['limits']) == se.LIMIT_KEYS
    assert tuple(snap['flags'][0]) == se.FLAG_KEYS
    assert tuple(snap['services']) == se.SERVICE_KEYS
    assert tuple(snap['services']['bot']) == se.BOT_KEYS
    assert tuple(snap['services']['checks'][0]) == se.CHECK_KEYS
    assert tuple(snap['services']['reconciler']) == se.RECON_KEYS
    assert tuple(snap['models']) == se.MODEL_KEYS
    assert tuple(snap['models']['books'][0]) == se.BOOK_KEYS
    assert tuple(snap['research']) == se.RESEARCH_KEYS
    assert se.TOP_KEYS == ('schema', 'generated_at', 'seq', 'interval_s', 'account', 'positions', 'pnl', 'limits', 'flags', 'services', 'models', 'research', 'brain',
                           'calendar', 'costs', 'errors')
    assert se.POSITION_KEYS == ('symbol', 'side', 'age_h', 'sl_distance_pct', 'sl_on_exchange', 'unrealised_R')


def test_values_percent_only_by_default():
    snap = _build()
    a = snap['account']
    assert a['dollars'] is None
    assert a['equity_pct_vs_baseline'] == 1.5                     # (1010 + 5) / 1000 - 1
    assert a['floor_distance_pct'] == round((1015 / 850 - 1) * 100, 2)
    p = snap['positions'][0]
    assert p == dict(symbol='BTCUSDT', side='LONG', age_h=6.0, sl_distance_pct=-2.0, sl_on_exchange='yes', unrealised_R=2.0)
    assert snap['pnl']['recent'][0]['symbol'] == 'SOLUSDT'      # newest first
    assert snap['limits']['open_live'] == 1 and snap['limits']['max_open_live'] == 5
    assert snap['services']['checks'] == [dict(name='futrec', status='up', last_ping_age_s=120.0)]
    assert snap['research']['n_trials'] == 0 and snap['errors']['studies'] == 'missing'


def test_dollars_only_with_flag():
    snap = _build(dollars=True)
    assert snap['account']['dollars'] == dict(equity=1015.0, baseline=1000.0, floor=850.0)
    assert tuple(snap['account']['dollars']) == se.DOLLAR_KEYS


def test_no_ids_qty_or_urls_in_the_snapshot():
    f = _facts()
    f['open_live'][0].update(live_qty=3.0, client_id='BTCUSDT-1765100000-E', live_sl_client_algo_id='X-1')
    text = json.dumps(_build(facts=f))
    for bad in ('qty', 'client', 'algo', 'chat', 'http', '1765100000'):
        assert bad not in text, bad


def test_unavailable_sources_are_reported_not_faked():
    snap = _build(account=None, hc=None, facts=_facts(account_error='RuntimeError', hc_error='no key'))
    assert snap['account']['equity_pct_vs_baseline'] is None
    assert snap['positions'][0]['unrealised_R'] is None
    assert snap['services']['checks'] is None
    assert snap['errors']['account'] == 'RuntimeError' and snap['errors']['healthchecks'] == 'no key'


def test_nan_never_reaches_json():
    snap = _build(facts=_facts(rolling_R=float('nan'), today_R=float('inf')))
    assert snap['pnl']['rolling_R'] is None and snap['pnl']['today_R'] is None
    se.sign(snap, SECRET)                                         # allow_nan=False would raise


def test_csv_reader_columns_cap_and_redaction(tmp_path):
    d = tmp_path / 'research' / 'lab'
    d.mkdir(parents=True)
    rows = ['id,title,status,verdict,secret_col']
    rows += [f'S-{i},study {i},DONE,ok,zzz' for i in range(se.MAX_ROWS + 5)]
    rows.append('S-X,see https://x.example/a?token=abc and a@b.com,DONE,' + 'A1' * 20 + ',zzz')
    (d / 'studies.csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
    out, err = se.read_rows('research/lab/studies.csv', se.FILES['studies'][1], root=str(tmp_path))
    assert err is None and len(out) == se.MAX_ROWS
    last = out[-1]
    assert set(last) == set(se.FILES['studies'][1]) and 'secret_col' not in last
    assert 'token' not in last['title'] and 'a@b.com' not in last['title'] and last['verdict'] == '[redacted]'
    assert se.clean_cell('research/PREREG_DRAFT_I001_CONCENTRATION_SIZING.md') == 'research/PREREG_DRAFT_I001_CONCENTRATION_SIZING.md'
    assert se.read_rows('nope.csv', ('a',), root=str(tmp_path)) == ([], 'missing')


def test_repo_files_parse_when_present():
    """The real repo files (those that exist) are readable with the agreed columns."""
    for name, (path, cols) in se.FILES.items():
        rows, err = se.read_rows(path, cols)
        assert err in (None, 'missing'), (name, err)


def test_signature_verifies_over_payload_text():
    body = json.loads(se.sign(_build(), SECRET))
    assert set(body) == {'v', 'payload', 'sig'}
    want = hmac.new(SECRET.encode(), body['payload'].encode('utf-8'), hashlib.sha256).hexdigest()
    assert hmac.compare_digest(body['sig'], want)
    assert json.loads(body['payload'])['schema'] == se.SCHEMA


class _Client:
    def __init__(self, fail=False):
        self.puts, self.fail = [], fail

    def put(self, key, data):
        if self.fail:
            raise RuntimeError('boom')
        self.puts.append((key, data))


def test_run_once_uploads_and_never_raises(monkeypatch):
    monkeypatch.setattr(se, 'read_account', lambda syms=(): (ACCOUNT, None))
    monkeypatch.setattr(se, 'read_healthchecks', lambda s=None: (HC, None))
    monkeypatch.setenv('STATUS_EXPORT_HMAC_SECRET', SECRET)
    c = _Client()
    res = se.run_once(lambda: _facts(), now=NOW, client=c)
    assert res['ok'] and c.puts[0][0] == 'status.json'
    res = se.run_once(lambda: 1 / 0, now=NOW, client=c)            # a failing facts_fn still uploads, with the error named
    assert res['ok'] and res['errors']['facts'] == 'ZeroDivisionError'
    res = se.run_once(lambda: _facts(), now=NOW, client=_Client(fail=True))
    assert res == {'ok': False, 'bytes': 0, 'errors': {'export': 'RuntimeError'}}


def test_healthchecks_read_keeps_name_status_ping_only(monkeypatch):
    class R:
        status_code = 200

        def json(self):
            return {'checks': [{'name': 'bot', 'status': 'down', 'last_ping': None, 'ping_url': 'https://hc-ping.com/secret', 'unique_key': 'k'}]}

    class S:
        def get(self, url, headers, timeout):
            assert headers == {'X-Api-Key': 'ro'} and url == se.HC_API_URL
            return R()
    monkeypatch.setenv('HC_READONLY_API_KEY', 'ro')
    checks, err = se.read_healthchecks(S())
    assert err is None and checks == [{'name': 'bot', 'status': 'down', 'last_ping': None}]
    monkeypatch.setenv('HC_READONLY_API_KEY', '')
    assert se.read_healthchecks(S()) == (None, 'no key')


def test_start_is_a_noop_unless_enabled_and_configured(monkeypatch):
    monkeypatch.setattr(config, 'STATUS_EXPORT_ENABLED', False)
    assert se.start(lambda: {}) is False
    monkeypatch.setattr(config, 'STATUS_EXPORT_ENABLED', True)
    for k in ('DASH_R2_ENDPOINT', 'DASH_R2_BUCKET', 'DASH_R2_ACCESS_KEY_ID', 'DASH_R2_SECRET_ACCESS_KEY', 'STATUS_EXPORT_HMAC_SECRET'):
        monkeypatch.delenv(k, raising=False)
    assert se.start(lambda: {}) is False
    assert se._THREAD['t'] is None


def test_defaults_off():
    assert config.STATUS_EXPORT_ENABLED is False and config.STATUS_EXPORT_DOLLARS is False


def test_module_is_read_only():
    """Structural pin: no order module, the account is read through balance/position_risk only, the only PUT is the bucket client's."""
    tree = ast.parse(inspect.getsource(se))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'execution', 'binance_live_execution', 'binance_execution', 'account_sync', 'journal', 'trades', 'telegram'}, imported
    acct = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == 'binance_account'}
    assert acct == {'enabled', '_request'}
    req = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == '_request']
    assert len(req) == 1 and req[0].args[0].value == 'GET' and any(k.arg == 'tries' and k.value.value == 1 for k in req[0].keywords)
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not {i for i in idents if 'cancel' in i.lower() or 'order' in i.lower()}
    assert not idents & {'save', '_safe_save', 'LOCK'}


def test_bot_facts_shape_and_sl_state(monkeypatch):
    import bot
    import reconciler
    st = {'mode': 'AUTO', 'open': [dict(symbol='BTCUSDT', futures='BTCUSDT', side='LONG', entry=100.0, sl=98.0, live_status='open', live_opened_at='2026-12-07T06:00:00',
                                       live_risk_usd=2.5, live_sl_client_algo_id='x', live_qty=1.0),
                                  dict(symbol='ETHUSDT', futures='ETHUSDT', side='SHORT', entry=10.0, sl=10.5, live_status='open', live_opened_at='2026-12-07T06:00:00',
                                       live_risk_usd=2.5)],
          'closed': []}
    monkeypatch.setattr(bot, 'STATE', st)
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    monkeypatch.setattr(reconciler, 'LAST', {'at': __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(timespec='seconds'), 'ok': True, 'weight': 1, 'crit': 1, 'warn': 0, 'info': 0, 'sl_none': ['ETHUSDT']})
    before = json.dumps(st, sort_keys=True)
    f = bot._status_export_facts()
    assert json.dumps(st, sort_keys=True) == before                  # the state is never written
    sl = {p['symbol']: p['sl_bot'] for p in f['open_live']}
    assert sl == {'BTCUSDT': 'unknown', 'ETHUSDT': 'no'}               # bot state alone never says 'yes'
    assert all('sl_missing' not in p for p in f['open_live']) and f['lock_timeout'] is False
    snap = se.build(f, None, None, _files(), NOW)
    assert tuple(snap) == se.TOP_KEYS and 'qty' not in json.dumps(snap)


# ------------------------------------------------------------------ review fixes

class _Acct:
    """Fake binance_account: records every call; raise_on = path that fails."""
    def __init__(self, raise_on=None, algos=None):
        self.calls, self.raise_on, self.algos = [], raise_on, algos if algos is not None else []

    def _request(self, method, path, params=None, tries=3):
        self.calls.append((method, path, dict(params or {}), tries))
        if path == self.raise_on:
            raise RuntimeError('HTTP 418')
        if path == '/fapi/v3/balance':
            return [{'asset': 'USDT', 'balance': '1000'}]
        if path == '/fapi/v2/positionRisk':
            return [{'symbol': 'BTCUSDT', 'positionAmt': '0.5', 'unRealizedProfit': '5'}, {'symbol': 'XUSDT', 'positionAmt': '0', 'unRealizedProfit': '0'}]
        if path == '/fapi/v1/openAlgoOrders':
            return self.algos
        raise AssertionError(path)


def _wire(monkeypatch, fake, banned=False):
    import binance
    monkeypatch.setattr(se.binance_account, 'enabled', lambda: True)
    monkeypatch.setattr(se.binance_account, '_request', fake._request)
    monkeypatch.setattr(binance, 'backoff_remaining', lambda g='spot': 30.0 if banned else 0.0)
    monkeypatch.setitem(se._ACCT, 'until', 0.0)


def test_account_read_one_try_get_only_and_sl_from_exchange(monkeypatch):
    stop = {'side': 'SELL', 'orderType': 'STOP_MARKET', 'closePosition': 'true', 'algoStatus': 'NEW'}
    fake = _Acct(algos=[stop])
    _wire(monkeypatch, fake)
    acc, err = se.read_account(['BTCUSDT', 'ETHUSDT'], now_s=1000.0)
    assert err is None and acc['wallet'] == 1000.0 and acc['upnl'] == {'BTCUSDT': 5.0}
    assert acc['stops'] == {'BTCUSDT': True, 'ETHUSDT': None}           # ETH has no exchange position: no read, stays as the bot knows it
    assert all(m == 'GET' and t == 1 for m, _, _, t in fake.calls)
    assert [c[1] for c in fake.calls] == ['/fapi/v3/balance', '/fapi/v2/positionRisk', '/fapi/v1/openAlgoOrders']
    fake.algos = [dict(stop, side='BUY')]                               # a stop on the wrong side is not a closing stop
    assert se.read_account(['BTCUSDT'], now_s=1000.0)[0]['stops'] == {'BTCUSDT': False}


def test_no_request_during_a_ban(monkeypatch):
    fake = _Acct()
    _wire(monkeypatch, fake, banned=True)
    assert se.read_account(['BTCUSDT'], now_s=1000.0) == (None, 'binance ban backoff')
    assert fake.calls == []


def test_a_failed_read_pauses_all_reads(monkeypatch):
    """review 1: a 418 costs exactly one request (one try, no retry), then nothing is sent for ACCOUNT_COOLDOWN_S."""
    fake = _Acct(raise_on='/fapi/v3/balance')
    _wire(monkeypatch, fake)
    acc, err = se.read_account(['BTCUSDT'], now_s=1000.0)
    assert acc is None and err == 'RuntimeError' and len(fake.calls) == 1
    assert se.read_account(['BTCUSDT'], now_s=1000.0 + se.ACCOUNT_COOLDOWN_S - 1) == (None, 'paused after a failed read')
    assert len(fake.calls) == 1
    fake.raise_on = None
    assert se.read_account(['BTCUSDT'], now_s=1000.0 + se.ACCOUNT_COOLDOWN_S + 1)[1] is None


def test_sl_state_yes_only_from_the_exchange():
    f = _facts()
    snap = _build(facts=f, account=dict(ACCOUNT, stops={}))
    assert snap['positions'][0]['sl_on_exchange'] == 'unknown'
    snap = _build(facts=f, account=dict(ACCOUNT, stops={'BTCUSDT': False}))
    assert snap['positions'][0]['sl_on_exchange'] == 'no'
    f['open_live'][0]['sl_bot'] = 'no'
    assert _build(facts=f, account=None)['positions'][0]['sl_on_exchange'] == 'no'


def test_unrealised_R_only_for_a_clean_one_to_one_position():
    assert _build()['positions'][0]['unrealised_R'] == 2.0
    assert _build(account=dict(ACCOUNT, amt={'BTCUSDT': 0.8}))['positions'][0]['unrealised_R'] is None      # a manual add on the same symbol
    f = _facts()
    f['open_live'].append(dict(f['open_live'][0]))
    assert all(p['unrealised_R'] is None for p in _build(facts=f)['positions'])                             # two bot trades on one symbol


@pytest.mark.parametrize('text', ['see https://hc-ping.com/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b now', 'http://x.example/a',
                                  'www.example.com/x', '0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b', '123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw_x-y',
                                  'mail a.b@c.io', 'k' + 'A1b2' * 10])
def test_redaction_patterns(text):
    out = se.clean_cell(text)
    assert '[redacted]' in out
    for frag in ('hc-ping', '0f1e2d3c', 'AAHdq', 'a.b@c.io', 'example', 'A1b2A1b2'):
        assert frag not in out


def test_huge_cell_is_cut_before_the_regex():
    import time as _t
    t0 = _t.time()
    out = se.clean_cell('a-' * 60000)
    assert len(out) <= se.MAX_CELL and _t.time() - t0 < 1.0


def test_brain_link_column_is_not_exported():
    assert 'link' not in se.FILES['brain'][1]


def test_bot_facts_return_when_the_lock_is_held(monkeypatch):
    """review 4/6: another thread holds trades.LOCK: the facts come back after the bounded wait, marked, and nothing blocks."""
    import threading
    import time as _t
    import bot
    import trades
    monkeypatch.setattr(bot, 'STATE', {'mode': 'MANUAL', 'open': [], 'closed': []})
    monkeypatch.setattr(bot, 'STATUS_EXPORT_LOCK_WAIT_S', 0.2)
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    held, release = threading.Event(), threading.Event()

    def hold():
        with trades.LOCK:
            held.set()
            release.wait(5)
    t = threading.Thread(target=hold, daemon=True)
    t.start()
    held.wait(5)
    try:
        t0 = _t.time()
        f = bot._status_export_facts()
        assert _t.time() - t0 < 2 and f['lock_timeout'] is True
    finally:
        release.set()
        t.join(5)
    assert trades.LOCK.acquire(timeout=1)
    trades.LOCK.release()


def test_reconciler_last_is_rebound_not_mutated(monkeypatch):
    import reconciler
    monkeypatch.setattr(reconciler, 'LAST', {})                         # restored after the test (re-review N1)
    first = reconciler.LAST
    monkeypatch.setattr(reconciler.binance_account, 'enabled', lambda: False)
    reconciler.run({'open': [], 'closed': []})
    assert reconciler.LAST is not first and reconciler.LAST['ok'] is False and set(reconciler.LAST) == {'at', 'ok', 'weight', 'sl_none', 'crit', 'warn', 'info'}


def test_committee_books_are_counts_only_and_carry_the_stage1_minimums():
    cm = [dict(id='committee-g1__C1', status='challenger', feed='spot', committee='C1', rate=0.031, gaps=2, drift=False, open=3,
               ccount=dict(closed=41, first_t=None, days=12.34, agree=0.683, agree24=0.5, hours=290, cands=88)),
          dict(id='committee-g1__C2', status='challenger', feed='spot', committee='C2', has_state=False)]
    snap = _build(facts=_facts(books=_facts()['books'] + cm))
    b = {x['id']: x for x in snap['models']['books']}
    c1, c2, ch = b['committee-g1__C1'], b['committee-g1__C2'], b['champion']
    assert tuple(c1) == se.BOOK_KEYS and tuple(c2) == se.BOOK_KEYS and tuple(ch) == se.BOOK_KEYS
    assert (c1['n'], c1['open'], c1['days'], c1['agree'], c1['agree24'], c1['gaps'], c1['rate']) == (41, 3, 12.3, 0.683, 0.5, 2, 0.031)
    assert c1['mean_R'] is None and c1['win'] is None and c1['role'] == 'shadow' and (c1['min_days'], c1['min_trades']) == (56, 150)
    assert c2['n'] is None and c2['mean_R'] is None and c2['agree'] is None
    assert ch['agree'] is None and ch['mean_R'] == 0.1


def test_a70_widget_block_only_with_its_flag_and_without_new_reads(monkeypatch):
    now = datetime(2026, 12, 20, 12, 0)
    pos = dict(symbol='HYPEUSDT', side='LONG', entry=62.23, sl=60.3, risk_usd=1.0, seen_amt=0.29, opened_at='2026-12-20T09:00:00', sl_bot='unknown', tp_hit=1, tp_of=2)
    facts = dict(mode='AUTO', baseline=300.0, today_R=0.5, open_live=[pos])
    account = dict(wallet=320.0, upnl_total=1.5, upnl={'HYPEUSDT': 1.5}, amt={'HYPEUSDT': 0.29}, rows={'HYPEUSDT': 1}, stops={'HYPEUSDT': True})
    monkeypatch.setattr(config, 'STATUS_EXPORT_WIDGET', False)
    off = se.build(facts, account, None, {}, now)
    assert 'widget' not in off and '320' not in json.dumps(off['account'])
    monkeypatch.setattr(config, 'STATUS_EXPORT_WIDGET', True)
    on = se.build(facts, account, None, {}, now)
    w = on['widget']
    assert (w['balance'], w['equity'], w['baseline'], w['today_R']) == (320.0, 321.5, 300.0, 0.5)
    assert w['positions'] == [dict(symbol='HYPEUSDT', side='LONG', upnl_usd=1.5, R=1.5, age_h=3.0, sl_on_exchange='yes', tp_hit=1, tp_of=2)]
    assert on['account']['dollars'] is None and list(on)[-1] == 'errors'
    none = se.build(facts, None, None, {}, now)['widget']
    assert none['balance'] is None and none['positions'][0]['upnl_usd'] is None


def test_a70_widget_targets_count_the_plans_filled_legs():
    import bot
    assert bot._widget_targets({'exit_plan': 'CURRENT'}) == dict(tp_hit=0, tp_of=2)
    assert bot._widget_targets({'exit_plan': 'CURRENT', 'live_tp2_filled_at': 'x', 'live_tp1_filled_at': 'x'}) == dict(tp_hit=1, tp_of=2)
