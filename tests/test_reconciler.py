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

    def __call__(self, method, path, params=None, base=None, signed=True, tries=3):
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
    monkeypatch.setattr(reconciler.live_be, '_request', f)
    monkeypatch.setattr(config, 'RECONCILER_ENABLED', True)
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
    assert [c[2]['symbol'] for c in fake.calls if c[1] == '/fapi/v1/openAlgoOrders'] == ['ZECUSDT']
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
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and isinstance(n.func.value, ast.Name) and n.func.value.id == 'live_be']
    assert len(calls) == 1 and calls[0].func.attr == '_request'
    assert isinstance(calls[0].args[0], ast.Constant) and calls[0].args[0].value == 'GET'
    for word in ('new_order', 'cancel', 'new_algo_order', "'POST'", "'DELETE'", "'PUT'", 'trades.save', '_safe_save'):
        assert word not in src.replace('never places, cancels', ''), word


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
    monkeypatch.setattr(reconciler.telegram, 'send_long', lambda t, **k: sent.append(t))
    monkeypatch.setattr(reconciler.telegram, 'quiet', lambda: Q())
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
    monkeypatch.setattr(reconciler.live_be, '_request', boom)
    assert reconciler.maybe_daily({'open': [], 'closed': []}, now=NOW, start_thread=False) is None
