"""A32 Phase 0 reconciler (RECONCILER_ENABLED, default OFF): read-only. No network: every request goes through a fake live_be._request."""
import ast
import inspect
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import config
import reconciler
import trades

NOW = datetime(2026, 12, 7, 10, 0, 0)


def _ms(dt):
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


class FakeEx:
    """Answers the three GET reads; records every call. Anything that is not a GET is a test failure."""
    def __init__(self, positions=(), algos=None, income=(), fail=None):
        self.positions = list(positions)
        self.algos = algos or {}
        self.income = list(income)
        self.fail = fail
        self.calls = []

    def __call__(self, method, path, params=None, signed=True, tries=3, base=None):
        self.calls.append((method, path, dict(params or {}), tries))
        assert method == 'GET', f'reconciler sent {method} {path}'
        if self.fail == path:
            raise RuntimeError('Binance live request failed')
        if path == '/fapi/v2/positionRisk':
            return [{'symbol': s, 'positionAmt': str(a), 'entryPrice': '1', 'positionSide': 'BOTH'} for s, a in self.positions]
        if path == '/fapi/v1/openAlgoOrders':
            return self.algos.get(params['symbol'], [])
        if path == '/fapi/v1/income':
            return [r for r in self.income if params['startTime'] <= r['time'] <= params['endTime']][:params['limit']]
        raise AssertionError(path)


def _sl(sym, side, cid, status='NEW'):
    return {'symbol': sym, 'side': side, 'orderType': 'STOP_MARKET', 'closePosition': 'true', 'clientAlgoId': cid, 'algoStatus': status}


def _sig(i, sym, side='LONG', status='open', **kw):
    s = {'id': f'{sym[:-4]}-{1765000000 + i}', 'symbol': sym, 'futures': sym, 'side': side, 'live_status': status, 'live_qty': 10.0,
         'live_seen_amt': 10.0, 'live_sl_client_algo_id': f'{sym[:-4]}-{1765000000 + i}-SL', 'live_opened_at': (NOW - timedelta(hours=3)).isoformat()}
    s.update(kw)
    return s


@pytest.fixture
def fake(monkeypatch):
    f = FakeEx()
    monkeypatch.setattr(reconciler.binance_account, '_request', f)
    monkeypatch.setattr(reconciler.binance_account, 'enabled', lambda: True)
    monkeypatch.setattr(config, 'RECONCILER_ENABLED', True)
    monkeypatch.setattr(config, 'RECONCILER_RECHECK_S', 0)
    return f


def _codes(rep):
    return [(i['sev'], i['code'], i['sym']) for i in rep['items']]


def test_all_matching_reports_nothing_and_counts_weight(fake):
    s = _sig(1, 'BTCUSDT')
    fake.positions = [('BTCUSDT', 10)]
    fake.algos = {'BTCUSDT': [_sl('BTCUSDT', 'SELL', s['live_sl_client_algo_id'])]}
    rep = reconciler.run({'open': [s], 'closed': []}, now=NOW)
    assert rep['ok'] and rep['items'] == []
    assert rep['calls'] == 3 and rep['weight'] == 5 + 1 + 30
    assert all(c[0] == 'GET' and c[3] == 1 for c in fake.calls)          # one try each: no retry loop inside a ban
    assert '✅ كله مطابق.' in reconciler.report_text(rep)
    assert 'طلبات: 3 | وزن: 36 من 2400' in reconciler.report_text(rep)


def test_untracked_position_without_sl_is_critical(fake):
    fake.positions = [('ETHUSDT', -2)]
    rep = reconciler.run({'open': [], 'closed': []}, now=NOW)
    assert _codes(rep) == [('crit', 'POS_UNTRACKED', 'ETHUSDT'), ('crit', 'SL_NONE', 'ETHUSDT')]


def test_manual_position_is_not_untracked_but_its_missing_sl_is_a_warning(fake):
    fake.positions = [('ETHUSDT', -2)]
    rep = reconciler.run({'open': [], 'closed': [], 'manual_positions': [{'symbol': 'ETHUSDT'}]}, now=NOW)
    assert _codes(rep) == [('warn', 'SL_NONE', 'ETHUSDT')]
    fake.algos = {'ETHUSDT': [_sl('ETHUSDT', 'BUY', 'manual-1')]}
    assert reconciler.run({'open': [], 'closed': [], 'manual_positions': [{'symbol': 'ETHUSDT'}]}, now=NOW)['items'] == []


def test_bot_position_without_sl_side_and_qty(fake):
    s = _sig(1, 'SOLUSDT', side='LONG')
    fake.positions = [('SOLUSDT', -7)]                                    # wrong side and wrong size
    fake.algos = {'SOLUSDT': [_sl('SOLUSDT', 'SELL', s['live_sl_client_algo_id'])]}   # a SELL stop does not close a short
    rep = reconciler.run({'open': [s], 'closed': []}, now=NOW)
    assert set(_codes(rep)) == {('crit', 'POS_SIDE', 'SOLUSDT'), ('crit', 'SL_NONE', 'SOLUSDT'), ('warn', 'POS_QTY', 'SOLUSDT')}
    assert [i['sev'] for i in rep['items']][:2] == ['crit', 'crit']        # crit first


def test_cancelled_stop_does_not_count_as_sl(fake):
    s = _sig(1, 'BTCUSDT')
    fake.positions = [('BTCUSDT', 10)]
    fake.algos = {'BTCUSDT': [_sl('BTCUSDT', 'SELL', s['live_sl_client_algo_id'], status='CANCELED')]}
    assert ('crit', 'SL_NONE', 'BTCUSDT') in _codes(reconciler.run({'open': [s], 'closed': []}, now=NOW))


def test_sl_under_another_id_and_orphan_bot_order_and_missing_position(fake):
    a, b = _sig(1, 'BTCUSDT'), _sig(2, 'XRPUSDT')
    fake.positions = [('BTCUSDT', 10)]
    fake.algos = {'BTCUSDT': [_sl('BTCUSDT', 'SELL', 'BTC-1765000001-SL-g1')],
                  'XRPUSDT': [_sl('XRPUSDT', 'SELL', 'XRP-1765000002-SL')]}
    rep = reconciler.run({'open': [a, b], 'closed': []}, now=NOW)
    assert _codes(rep) == [('warn', 'SL_ID', 'BTCUSDT'), ('warn', 'ORDER_ORPHAN', 'XRPUSDT'), ('warn', 'POS_MISSING', 'XRPUSDT')]


def test_entering_without_position_is_normal(fake):
    rep = reconciler.run({'open': [_sig(1, 'BTCUSDT', status='entering')], 'closed': []}, now=NOW)
    assert rep['items'] == []


def test_pnl_diff_pending_and_other_income(fake):
    closed_at = NOW - timedelta(hours=3)
    good = _sig(1, 'BTCUSDT', status='closed', live_opened_at=(closed_at - timedelta(hours=5)).isoformat(), live_closed_at=closed_at.isoformat(),
                live_realized_pnl_usdt=4.0, live_pnl_source='binance')
    bad = _sig(2, 'ADAUSDT', status='closed', live_opened_at=(closed_at - timedelta(hours=5)).isoformat(), live_closed_at=closed_at.isoformat(),
               live_realized_pnl_usdt=9.0, live_pnl_source='binance')
    pend = _sig(3, 'DOTUSDT', status='closed', live_closed_at=closed_at.isoformat(), live_realized_pnl_usdt=None, live_pnl_source='estimate')
    young = _sig(4, 'LTCUSDT', status='closed', live_closed_at=(NOW - timedelta(minutes=10)).isoformat(), live_realized_pnl_usdt=1.0, live_pnl_source='binance')
    t = _ms(closed_at)
    fake.income = [{'symbol': 'BTCUSDT', 'incomeType': 'REALIZED_PNL', 'income': '4.3', 'time': t},
                   {'symbol': 'BTCUSDT', 'incomeType': 'COMMISSION', 'income': '-0.3', 'time': t},
                   {'symbol': 'ADAUSDT', 'incomeType': 'REALIZED_PNL', 'income': '5.0', 'time': t},
                   {'symbol': 'ADAUSDT', 'incomeType': 'REALIZED_PNL', 'income': '50.0', 'time': t + 3600_000},   # after the window: not this trade
                   {'symbol': 'LINKUSDT', 'incomeType': 'REALIZED_PNL', 'income': '-1.25', 'time': t},
                   {'symbol': 'LINKUSDT', 'incomeType': 'COMMISSION', 'income': '-0.1', 'time': t}]
    rep = reconciler.run({'open': [], 'closed': [good, bad, pend, young]}, now=NOW)
    assert _codes(rep) == [('warn', 'PNL_DIFF', 'ADAUSDT'), ('info', 'PNL_PENDING', 'DOTUSDT'), ('info', 'INCOME_OTHER', 'LINKUSDT')]
    assert '+9.00$' in rep['items'][0]['text'] and '+5.00$' in rep['items'][0]['text']


def test_old_closes_are_not_read(fake):
    old = _sig(1, 'BTCUSDT', status='closed', live_closed_at=(NOW - timedelta(days=3)).isoformat(), live_realized_pnl_usdt=1, live_pnl_source='binance')
    rep = reconciler.run({'open': [], 'closed': [old]}, now=NOW)
    assert rep['ok'] and rep['calls'] == 2                                 # positionRisk + income only: no symbol to read algo orders for


def test_failed_read_reports_the_error_and_compares_nothing(fake):
    fake.fail = '/fapi/v1/income'
    fake.positions = [('ETHUSDT', 1)]
    rep = reconciler.run({'open': [], 'closed': []}, now=NOW)
    assert not rep['ok'] and rep['items'] == [] and rep['error'] == 'RuntimeError'
    assert 'مقدرتش أقرا من Binance (RuntimeError)' in reconciler.report_text(rep)


def test_income_pagination_is_capped_and_marks_truncation(fake, monkeypatch):
    monkeypatch.setattr(config, 'RECONCILER_INCOME_MAX_PAGES', 2)
    base = _ms(NOW - timedelta(hours=20))
    fake.income = [{'symbol': 'BTCUSDT', 'incomeType': 'FUNDING_FEE', 'income': '0', 'time': base + i} for i in range(2500)]
    rep = reconciler.run({'open': [], 'closed': []}, now=NOW)
    assert rep['income_truncated'] and rep['calls'] == 1 + 2 and rep['weight'] == 5 + 60


def test_symbol_cap_keeps_positions_first(fake, monkeypatch):
    monkeypatch.setattr(config, 'RECONCILER_MAX_SYMBOLS', 1)
    fake.positions = [('ZECUSDT', 1)]
    rep = reconciler.run({'open': [_sig(1, 'AAVEUSDT', status='entering')], 'closed': []}, now=NOW)
    assert {c[2]['symbol'] for c in fake.calls if c[1] == '/fapi/v1/openAlgoOrders'} == {'ZECUSDT'}   # AAVEUSDT fell off the cap (the 2nd ZEC read is the crit recheck)
    assert ('crit', 'SL_NONE', 'ZECUSDT') in _codes(rep)


def test_snapshot_does_not_block_on_a_held_lock_and_never_mutates_state(fake, monkeypatch):
    monkeypatch.setattr(reconciler, 'LOCK_WAIT_S', 0.05)
    s = _sig(1, 'BTCUSDT')
    st = {'open': [s], 'closed': []}
    before = json.dumps(st, sort_keys=True)
    fake.positions = [('BTCUSDT', 10)]
    with trades.LOCK:
        rep = reconciler.run(st, now=NOW)
    assert rep['ok'] and json.dumps(st, sort_keys=True) == before


def test_module_only_ever_sends_get():
    """Structural pin: the module calls the live client in exactly one place (_get), with method 'GET', and references no order function."""
    src = inspect.getsource(reconciler)
    tree = ast.parse(src)
    calls = sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and isinstance(n.func.value, ast.Name) and n.func.value.id == 'binance_account'), key=lambda n: n.lineno)
    assert sorted(c.func.attr for c in calls) == ['_request', 'enabled']
    req = next(c for c in calls if c.func.attr == '_request')
    assert isinstance(req.args[0], ast.Constant) and req.args[0].value == 'GET'
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names} | \
        {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {'execution', 'binance_live_execution', 'binance_execution', 'account_sync', 'journal'}, imported
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert not {i for i in idents if 'cancel' in i.lower() or 'order' in i.lower() and i != '_is_closing_stop'} - {'SEV_ORDER'}, idents
    assert not idents & {'save', '_safe_save', 'new_algo_order', 'new_order'}
    assert not consts & {'POST', 'PUT', 'DELETE'}


def test_command_off_and_busy(monkeypatch):
    sent = []
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: sent.append(t))
    monkeypatch.setattr(config, 'RECONCILER_ENABLED', False)
    assert reconciler.command({'open': [], 'closed': []}) is None and sent == [reconciler.OFF_TEXT]
    monkeypatch.setattr(config, 'RECONCILER_ENABLED', True)
    reconciler._RUN_LOCK.acquire()
    try:
        assert reconciler.command({'open': [], 'closed': []}) is None and sent[-1] == reconciler.BUSY_TEXT
    finally:
        reconciler._RUN_LOCK.release()


def test_command_runs_in_background_and_sends_the_report(fake, monkeypatch):
    sent = []
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: sent.append(t))
    th = reconciler.command({'open': [], 'closed': []})
    th.join(5)
    assert len(sent) == 1 and sent[0].startswith('🧾 <b>مطابقة: البوت مقابل Binance</b>')


def test_daily_once_per_day_after_the_hour_and_silent_without_crit(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    sent, quiet = [], []

    class Q:
        def __enter__(self):
            quiet.append(1)

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: sent.append(t) or [1])
    monkeypatch.setattr(reconciler.telegram, 'quiet', lambda: Q())
    monkeypatch.setattr(config, 'RECONCILER_DAILY_HOUR_UTC', 6)
    st = {'open': [], 'closed': []}
    reconciler.maybe_daily(st, now=NOW.replace(hour=5), start_thread=False)
    assert sent == []                                                       # before RECONCILER_DAILY_HOUR_UTC
    reconciler.maybe_daily(st, now=NOW, start_thread=False)
    reconciler.maybe_daily(st, now=NOW + timedelta(hours=1), start_thread=False)
    assert len(sent) == 1 and quiet == [1] and sent[0].startswith('🧾 <b>مطابقة يومية')
    assert json.load(open(os.path.join(str(tmp_path), 'reconcile_daily.json')))['day'] == '2026-12-07'
    fake.positions = [('ETHUSDT', 1)]                                       # next day, a crit finding: sent with sound
    reconciler.maybe_daily(st, now=NOW + timedelta(days=1), start_thread=False)
    assert len(sent) == 2 and quiet == [1]


def test_daily_failed_read_is_retried_next_hour(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: None)
    fake.fail = '/fapi/v2/positionRisk'
    reconciler.maybe_daily({'open': [], 'closed': []}, now=NOW, start_thread=False)
    assert not os.path.exists(os.path.join(str(tmp_path), 'reconcile_daily.json'))


def test_off_by_default_does_nothing(monkeypatch):
    monkeypatch.setattr(config, 'RECONCILER_ENABLED', False)

    def boom(*a, **k):
        raise AssertionError('network while off')
    monkeypatch.setattr(reconciler.binance_account, '_request', boom)
    assert reconciler.maybe_daily({'open': [], 'closed': []}, now=NOW, start_thread=False) is None


def test_bot_id_rule_equals_the_engine_rule_and_key_missing_is_an_error(monkeypatch):
    import execution
    assert reconciler._BOT_ID_RE.pattern == execution._BOT_ID_RE.pattern
    monkeypatch.setattr(reconciler.binance_account, 'enabled', lambda: False)
    rep = reconciler.run({'open': [], 'closed': []}, now=NOW)
    assert not rep['ok'] and rep['calls'] == 0 and rep['error'] == 'RuntimeError'


def test_daily_thread_waits_for_the_configured_minute(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    waits = []
    monkeypatch.setattr(reconciler.time, 'sleep', lambda s: waits.append(s))
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: [1])
    th = reconciler.maybe_daily({'open': [], 'closed': []}, now=NOW.replace(hour=0, minute=4, second=0))
    th.join(5)
    assert waits == [26 * 60]


# ---------------------------------------------------------------- safety-review fixes
def test_matched_manual_position_is_explained(fake):
    fake.positions = [('ENAUSDT', 50)]
    fake.algos = {'ENAUSDT': [_sl('ENAUSDT', 'SELL', 'web_123')]}
    assert reconciler.run({'open': [], 'closed': [], 'binance_matched': {'ENAUSDT|BOTH': 'ENA-1765000001'}}, now=NOW)['items'] == []


def test_crit_dropped_when_the_bot_trade_changed_during_the_run(fake, monkeypatch):
    st = {'open': [], 'closed': []}
    fake.positions = [('BTCUSDT', 10)]
    monkeypatch.setattr(reconciler.time, 'sleep', lambda s: st['open'].append(_sig(1, 'BTCUSDT', status='entering')))   # the entry is recorded while we wait
    monkeypatch.setattr(config, 'RECONCILER_RECHECK_S', 10)
    rep = reconciler.run(st, now=NOW)
    assert rep['ok'] and rep['items'] == []


def test_sl_none_dropped_when_the_second_read_finds_the_stop(fake, monkeypatch):
    s = _sig(1, 'BTCUSDT')
    fake.positions = [('BTCUSDT', 10)]
    monkeypatch.setattr(reconciler.time, 'sleep', lambda x: fake.algos.update({'BTCUSDT': [_sl('BTCUSDT', 'SELL', s['live_sl_client_algo_id'])]}))
    monkeypatch.setattr(config, 'RECONCILER_RECHECK_S', 10)
    rep = reconciler.run({'open': [s], 'closed': []}, now=NOW)
    assert rep['items'] == [] and rep['calls'] == 4 and rep['weight'] == 5 + 1 + 30 + 1


def test_sl_none_kept_when_the_second_read_agrees(fake, monkeypatch):
    monkeypatch.setattr(reconciler.time, 'sleep', lambda x: None)
    monkeypatch.setattr(config, 'RECONCILER_RECHECK_S', 10)
    s = _sig(1, 'BTCUSDT')
    fake.positions = [('BTCUSDT', 10)]
    assert _codes(reconciler.run({'open': [s], 'closed': []}, now=NOW)) == [('crit', 'SL_NONE', 'BTCUSDT')]


def test_hedge_rows_on_one_symbol_are_reported(fake):
    fake.positions = [('ETHUSDT', 1), ('ETHUSDT', -1)]
    fake.algos = {'ETHUSDT': [_sl('ETHUSDT', 'BUY', 'm1'), _sl('ETHUSDT', 'SELL', 'm2')]}
    rep = reconciler.run({'open': [], 'closed': [], 'manual_positions': [{'symbol': 'ETHUSDT'}]}, now=NOW)
    assert _codes(rep) == [('warn', 'MULTI', 'ETHUSDT')]


def test_report_text_exact():
    ok = {'at': '2026-12-07T10:00:00', 'ok': True, 'error': None, 'calls': 4, 'weight': 37, 'positions': 1, 'bot_live': 1, 'income_rows': 12,
          'income_truncated': True, 'items': [{'sev': 'crit', 'code': 'SL_NONE', 'sym': 'BTCUSDT', 'text': 'BTCUSDT: x'},
                                              {'sev': 'info', 'code': 'INCOME_OTHER', 'sym': 'LINKUSDT', 'text': 'LINKUSDT: y'}]}
    assert reconciler.report_text(ok) == ('🧾 <b>مطابقة: البوت مقابل Binance</b> (2026-12-07T10:00:00 UTC)\n'
                                          'مراكز على المنصة: 1 | صفقات بوت مفتوحة/بتدخل: 1 | سطور دخل 24 ساعة: 12\n'
                                          '🚨 1 | ⚠️ 0 | ℹ️ 1\n'
                                          '🚨 SL_NONE BTCUSDT: x\n'
                                          'ℹ️ INCOME_OTHER LINKUSDT: y\n'
                                          'ℹ️ سطور الدخل كتير (اتقطعت) - مقارنة الربح اتسابت المرة دي.\n'
                                          'طلبات: 4 | وزن: 37 من 2400 في الدقيقة | قراءة بس - مفيش أي أمر اتبعت أو اتلغى.')
    bad = dict(ok, ok=False, error='RuntimeError', items=[], income_truncated=False, calls=1, weight=5)
    assert reconciler.report_text(bad, daily=True) == ('🧾 <b>مطابقة يومية: البوت مقابل Binance</b> (2026-12-07T10:00:00 UTC)\n'
                                                       '❌ مقدرتش أقرا من Binance (RuntimeError) - مفيش مقارنة المرة دي.\n'
                                                       'طلبات: 1 | وزن: 5 من 2400 في الدقيقة | قراءة بس - مفيش أي أمر اتبعت أو اتلغى.')


def test_daily_not_marked_when_the_send_failed(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: [])                    # Telegram refused
    reconciler.maybe_daily({'open': [], 'closed': []}, now=NOW, start_thread=False)
    assert not os.path.exists(os.path.join(str(tmp_path), 'reconcile_daily.json'))


def test_reconcile_command_is_owner_only(monkeypatch):
    import bot
    import telegram
    calls = []
    monkeypatch.setattr(reconciler, 'command', lambda st: calls.append(st))
    monkeypatch.setattr(telegram, 'send_long', lambda *a, **k: [1])
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot.handle_message({'text': '/reconcile', 'from': {'id': 222}})
    assert calls == []
    bot.handle_message({'text': '/reconcile', 'from': {'id': 111}})
    assert len(calls) == 1


def test_last_summary_survives_a_restart(tmp_path, monkeypatch):
    """A55: the dashboard showed 'no run yet' after every deploy: the summary is saved by each run and read back when the in-memory one is empty."""
    import json
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)                                        # relative: a fixed date goes stale after SUMMARY_MAX_AGE_S (26 h)
    first, second = [(now - timedelta(hours=h)).isoformat(timespec='seconds') for h in (2, 1)]
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(reconciler, 'LAST', {})
    assert reconciler.last_summary() is None
    reconciler._save_last(dict(at=first, ok=True, weight=40, crit=0, warn=1, info=0, sl_none=[]))
    assert reconciler.last_summary()['at'] == first
    monkeypatch.setattr(reconciler, 'LAST', dict(at=second, ok=True))
    assert reconciler.last_summary()['at'] == second
    (tmp_path / 'reconcile_last.json').write_text('{bad', encoding='utf-8')
    monkeypatch.setattr(reconciler, 'LAST', {})
    assert reconciler.last_summary() is None
