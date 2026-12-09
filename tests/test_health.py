"""T0.4: health events, SL latency, entry slippage, real commission/funding, daily health block, /health.
No network: every exchange call is mocked."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import binance_execution as be
import binance_live_execution as live_be
import bot
import config
import execution
import health
import journal
import telegram
import trades

T0 = datetime(2026, 11, 12, 10, 0, 0)


@pytest.fixture(autouse=True)
def _health_file(monkeypatch, tmp_path):
    monkeypatch.setattr(health, 'PATH', str(tmp_path / 'health_events.jsonl'))
    monkeypatch.setattr(health, '_appends', 0)
    yield


def _win():
    return datetime(2000, 1, 1), datetime(2100, 1, 1)


# ---- the event log ----

def test_record_appends_json_lines_and_events_filters_by_kind_and_window():
    health.record('reject', ctx='live', code=-2019, path='/fapi/v1/order')
    health.record('fetch_fail', what='klines', symbol='AAAUSDT')
    lo, hi = _win()
    assert [e['k'] for e in health.events(lo, hi)] == ['reject', 'fetch_fail']
    assert [e['k'] for e in health.events(lo, hi, 'reject')] == ['reject']
    assert health.events(datetime(2100, 1, 1), datetime(2101, 1, 1)) == []


def test_record_never_raises_even_if_the_file_cannot_be_written(monkeypatch, tmp_path):
    blocker = tmp_path / 'a_file'
    blocker.write_text('x')
    monkeypatch.setattr(health, 'PATH', str(blocker / 'sub' / 'events.jsonl'))  # parent is a FILE
    health.record('reject', ctx='live')  # must not raise
    assert health.events(*_win()) == []


def test_a_torn_line_in_the_file_is_skipped_not_fatal():
    health.record('reject', ctx='live')
    with open(health.PATH, 'a', encoding='utf-8') as f:
        f.write('{"t": "2026-11-12T10:00:00", "k": "rej')  # crash mid-write
    health.record('reject', ctx='exec')
    assert len(health.events(*_win())) == 2


def test_prune_drops_old_events_only(monkeypatch):
    old = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=health.KEEP_DAYS + 2)).isoformat()
    with open(health.PATH, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'t': old, 'k': 'reject', 'ctx': 'live'}) + '\n')
    health.record('reject', ctx='exec')
    health.prune()
    evs = health.events(*_win())
    assert len(evs) == 1 and evs[0]['ctx'] == 'exec'


# ---- order-rejection hook in the two order clients ----

def test_record_api_error_counts_only_order_posts_and_not_duplicates():
    health.record_api_error('live', 'POST', '/fapi/v1/order', -2019)
    health.record_api_error('exec', 'POST', '/fapi/v1/algoOrder', -4014)
    health.record_api_error('live', 'POST', '/fapi/v1/order', -2010)      # duplicate id: benign
    health.record_api_error('live', 'DELETE', '/fapi/v1/order', -2011)    # cancel of an unknown order
    health.record_api_error('live', 'POST', '/fapi/v1/leverage', -4028)   # not an order
    health.record_api_error('live', 'GET', '/fapi/v1/order', -2013)
    evs = health.events(*_win(), 'reject')
    assert [(e['ctx'], e['code']) for e in evs] == [('live', -2019), ('exec', -4014)]


@pytest.mark.parametrize('client,ctx', [(be, 'exec'), (live_be, 'live')])
def test_a_rejected_order_post_in_the_real_request_function_is_recorded(monkeypatch, client, ctx):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    for name in ('BINANCE_TESTNET_API_KEY', 'BINANCE_TESTNET_API_SECRET',
                 'BINANCE_LIVE_TRADE_API_KEY', 'BINANCE_LIVE_TRADE_API_SECRET'):
        monkeypatch.setattr(config, name, 'k' * 12)

    class Resp:
        status_code = 400
        text = '{"code": -2019, "msg": "Margin is insufficient."}'
        def json(self): return {'code': -2019, 'msg': 'Margin is insufficient.'}
        def raise_for_status(self): raise AssertionError('should not get here')
    monkeypatch.setattr(client.S, 'request', lambda *a, **k: Resp())
    kwargs = {} if client is be else {}
    with pytest.raises(client.BinanceAPIError):
        client._request('POST', '/fapi/v1/order', {'symbol': 'AAAUSDT'}, **kwargs)
    evs = health.events(*_win(), 'reject')
    assert [(e['ctx'], e['code']) for e in evs] == [(ctx, -2019)]


# ---- SL latency + entry slippage on the execution engine ----

def test_sl_latency_is_stored_once_on_first_confirmation(monkeypatch):
    clock = {'t': T0}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    sig = {'exec_opened_at': T0.isoformat()}
    clock['t'] = T0 + timedelta(seconds=3.5)
    execution._mark_sl_confirmed(sig)
    assert sig['exec_sl_latency_s'] == 3.5
    clock['t'] = T0 + timedelta(seconds=900)
    execution._mark_sl_confirmed(sig)  # later confirmations never overwrite the first
    assert sig['exec_sl_latency_s'] == 3.5


@pytest.mark.parametrize('ctx,p', [(execution._TESTNET_CTX, 'exec'), (execution._LIVE_CTX, 'live')])
def test_sl_latency_not_recorded_for_a_position_whose_sl_was_already_confirmed(monkeypatch, ctx, p):
    """Real incident (ONDOUSDT 2026-11-11): opened 18:01:04 by the pre-T0.4 code, SL confirmed at once, then a
    restart at 18:08:19 deployed the metric. The FIRST reconcile of the new process re-confirmed the SL and the
    old code stored now - opened_at = ~452 s as the 'SL placement latency'. A position that already had a
    confirmed SL must never get a latency afterwards."""
    clock = {'t': T0 + timedelta(seconds=452)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    sig = {f'{p}_opened_at': T0.isoformat(), f'{p}_sl_last_confirmed_at': (T0 + timedelta(seconds=1)).isoformat()}
    execution._mark_sl_confirmed(sig, ctx)
    assert f'{p}_sl_latency_s' not in sig
    assert sig[f'{p}_sl_last_confirmed_at'] == clock['t'].isoformat()      # the confirmation clock still advances


@pytest.mark.parametrize('ctx,p', [(execution._TESTNET_CTX, 'exec'), (execution._LIVE_CTX, 'live')])
def test_sl_latency_is_still_recorded_when_the_first_confirmation_is_late(monkeypatch, ctx, p):
    """A REAL gap must still show: fill, SL never confirmed (e.g. placement failed), confirmed 90 s later by a retry."""
    clock = {'t': T0 + timedelta(seconds=90)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    sig = {f'{p}_opened_at': T0.isoformat()}
    execution._mark_sl_confirmed(sig, ctx)
    assert sig[f'{p}_sl_latency_s'] == 90.0


def test_sl_latency_without_an_open_time_is_skipped_and_never_raises():
    sig = {}
    execution._mark_sl_confirmed(sig)
    assert 'exec_sl_latency_s' not in sig


@pytest.mark.parametrize('side,signal,fill,bps', [
    ('LONG', 100.0, 100.5, 50.0),     # paid more than planned = worse = positive
    ('LONG', 100.0, 99.9, -10.0),     # better
    ('SHORT', 100.0, 99.5, 50.0),     # received less than planned = worse = positive
    ('SHORT', 100.0, 100.2, -20.0),
])
def test_entry_slippage_sign_is_positive_when_worse_for_us(side, signal, fill, bps):
    sig = {'side': side}
    execution._record_entry_slippage(sig, 'live', signal, fill)
    assert sig['live_entry_slippage_bps'] == pytest.approx(bps)
    assert sig['live_signal_entry'] == signal


def test_entry_slippage_with_missing_prices_records_nothing():
    sig = {'side': 'LONG'}
    execution._record_entry_slippage(sig, 'live', 0, 100.0)
    execution._record_entry_slippage(sig, 'live', 100.0, None)
    assert not any(k.endswith('slippage_bps') for k in sig)


def test_a_real_testnet_entry_stores_slippage_and_the_fill_is_unchanged(monkeypatch):
    import account_sync
    for k, v in (('EXECUTION_MODE', 'testnet'), ('BINANCE_TESTNET_API_KEY', 'k'), ('BINANCE_TESTNET_API_SECRET', 's'),
                 ('ACCOUNT_BALANCE', 1000.0), ('RISK_PCT', 1.0), ('LEVERAGE', 10.0), ('MAX_OPEN_TESTNET', 5),
                 ('MAX_NOTIONAL_PER_TRADE', 1_000_000.0), ('MAX_TOTAL_MARGIN', 1_000_000.0),
                 ('ENTRY_PRICE_MOVE_SKIP_R', 0.3)):
        monkeypatch.setattr(config, k, v)
    execution._blocked['hedge'] = False
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.3',
                                                          'executedQty': str(k.get('quantity', 1))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None, 'multiplier_up': None, 'multiplier_down': None})
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 2.0, 0.5, 'PEPEUSDT')
    st = {'open': [sig], 'closed': []}
    execution.on_signal_sent(st, sig)
    assert sig['exec_status'] == 'open'
    assert sig['exec_entry_price'] == pytest.approx(100.3)
    assert sig['exec_entry_slippage_bps'] == pytest.approx(30.0)


def test_watchdog_tick_records_one_event_per_missing_sl_signal(monkeypatch):
    sig = {'id': 'X-1', 'symbol': 'AAAUSDT', 'futures': 'AAAUSDT', 'exec_status': 'open', 'exec_sl_missing': True}
    healthy = {'id': 'X-2', 'symbol': 'BBBUSDT', 'futures': 'BBBUSDT', 'exec_status': 'open', 'exec_sl_missing': False}
    monkeypatch.setattr(execution, '_reconcile_one', lambda *a, **k: None)
    execution.sl_watchdog_tick({'open': [sig, healthy], 'closed': []})
    evs = health.events(*_win(), 'watchdog')
    assert [(e['ctx'], e['symbol'], e['action']) for e in evs] == [('exec', 'AAAUSDT', 'sl_retry')]


# ---- real commission + funding from the income rows ----

def _rows(*triples):
    return [{'incomeType': t, 'income': str(v), 'time': 1} for t, v in triples]


class _IncomeClient:
    INCOME_TYPES_FOR_PNL = ('REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE')

    def __init__(self, rows):
        self.rows = rows

    def income_paginated(self, **kw):
        return self.rows


def test_fetch_pnl_window_keeps_the_two_tuple_contract_and_adds_costs():
    res = journal._fetch_pnl_window(_IncomeClient(_rows(('REALIZED_PNL', 5.0), ('COMMISSION', -0.4), ('COMMISSION', -0.3),
                                                        ('FUNDING_FEE', -0.1))), 'AAAUSDT', T0, T0 + timedelta(hours=1), 10)
    pnl, found = res
    assert found is True and pnl == pytest.approx(4.2)
    assert res == (pytest.approx(4.2), True)
    assert res.costs == (pytest.approx(-0.7), pytest.approx(-0.1))


def test_a_close_with_no_commission_rows_stores_zero_costs_not_none():
    res = journal._fetch_pnl_window(_IncomeClient(_rows(('REALIZED_PNL', 5.0))), 'AAAUSDT', T0, T0 + timedelta(hours=1), 10)
    assert res.costs == (0.0, 0.0)


def test_resolve_stores_commission_and_funding_for_a_live_fill(monkeypatch):
    live = _IncomeClient(_rows(('REALIZED_PNL', 5.0), ('COMMISSION', -0.7), ('FUNDING_FEE', -0.1)))
    monkeypatch.setitem(journal._RESOLVERS['live'], 'client', live)
    sig = {'id': 'S-1', 'symbol': 'AAAUSDT', 'futures': 'AAAUSDT', 'side': 'LONG', 'live_opened_at': T0.isoformat(),
           'live_closed_at': (T0 + timedelta(hours=1)).isoformat(), 'live_risk_usd': 10.0}
    assert journal.resolve_close(sig, 'live', 'AAAUSDT') is True
    assert sig['live_realized_pnl_usdt'] == pytest.approx(4.2)
    assert sig['live_commission_usdt'] == pytest.approx(-0.7)
    assert sig['live_funding_usdt'] == pytest.approx(-0.1)


def test_costs_are_not_stored_for_manual_journal_prefixes(monkeypatch):
    client = _IncomeClient(_rows(('REALIZED_PNL', 5.0), ('COMMISSION', -0.7)))
    monkeypatch.setitem(journal._RESOLVERS['real'], 'client', client)
    sig = {'id': 'S-2', 'symbol': 'AAAUSDT', 'side': 'LONG', 'user_taken_at': T0.isoformat(),
           'user_closed_at': (T0 + timedelta(hours=1)).isoformat(), 'user_R': 0.0}
    journal.resolve_close(sig, 'real', 'AAAUSDT')
    assert 'real_commission_usdt' not in sig


def test_a_mocked_plain_tuple_result_still_works(monkeypatch):
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (4.0, True))
    sig = {'id': 'S-3', 'symbol': 'AAAUSDT', 'side': 'LONG', 'live_opened_at': T0.isoformat(),
           'live_closed_at': (T0 + timedelta(hours=1)).isoformat(), 'live_risk_usd': 10.0}
    assert journal.resolve_close(sig, 'live', 'AAAUSDT') is True
    assert sig['live_realized_pnl_usdt'] == 4.0 and 'live_commission_usdt' not in sig


def test_csv_export_gets_the_three_new_columns_at_the_end(monkeypatch, tmp_path):
    monkeypatch.setattr(journal, 'CSV_PATH', str(tmp_path / 'x.csv'))
    assert journal._CSV_COLUMNS[-4:] == ('entry_slippage_bps', 'commission_usd', 'funding_usd', 'exit_reason')
    sig = trades.new_signal('AAAUSDT', 'AAA', 0.01, 'LONG', T0, 100.0, 2.0, 0.5, 'AAAUSDT')
    sig.update({'live_status': 'closed', 'live_entry_price': 100.0, 'live_qty': 1.0, 'live_realized_pnl_usdt': 4.2,
                'live_pnl_source': 'binance', 'live_realized_R': 0.42, 'live_opened_at': T0.isoformat(),
                'live_closed_at': (T0 + timedelta(hours=1)).isoformat(), 'live_entry_slippage_bps': 12.5,
                'live_commission_usdt': -0.7, 'live_funding_usdt': -0.1})
    path = journal.export_csv({'open': [], 'closed': [sig]})
    import csv
    with open(path, encoding='utf-8') as f:
        rows = list(csv.reader(f))
    assert rows[1][-4:-1] == ['12.5', '-0.7', '-0.1'] and rows[1][-1] == ''          # exit_reason: blank when the exit legs were not recorded


def test_csv_export_has_the_exit_reason(monkeypatch, tmp_path):
    monkeypatch.setattr(journal, 'CSV_PATH', str(tmp_path / 'x.csv'))
    sig = trades.new_signal('AAAUSDT', 'AAA', 0.01, 'LONG', T0, 100.0, 2.0, 0.5, 'AAAUSDT')
    sig.update({'live_status': 'closed', 'live_entry_price': 100.0, 'live_qty': 1.0, 'live_realized_pnl_usdt': -4.2, 'live_pnl_source': 'binance',
                'live_realized_R': -1.0, 'live_opened_at': T0.isoformat(), 'live_closed_at': (T0 + timedelta(hours=1)).isoformat(), 'live_exit_reason': 'SL'})
    import csv
    with open(journal.export_csv({'open': [], 'closed': [sig]}), encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    assert rows[0]['exit_reason'] == 'SL'


# ---- the daily "صحة البوت" block ----

def _sig(i, entry_time, **kw):
    s = {'id': f'S-{i}', 'symbol': 'AAAUSDT', 'side': 'LONG', 'entry_time': entry_time.isoformat(),
         'signal_time': entry_time.isoformat()}
    s.update(kw)
    return s


def test_report_block_exact_text_with_data():
    lo, hi = T0 - timedelta(hours=1), T0 + timedelta(hours=12)
    mid = (T0 + timedelta(hours=1)).isoformat()
    for ev in ({'k': 'reject', 'ctx': 'live'}, {'k': 'reject', 'ctx': 'live'}, {'k': 'reject', 'ctx': 'exec'},
               {'k': 'watchdog', 'ctx': 'live'}, {'k': 'fetch_fail', 'what': 'klines'}, {'k': 'fetch_fail', 'what': 'klines'},
               {'k': 'cycle', 's': 24.0, 'rss': 180.4}, {'k': 'cycle', 's': 35.0, 'rss': 210.9}):
        ev.update(t=mid)
        with open(health.PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(ev) + '\n')
    st = {'open': [], 'closed': [
        _sig(1, T0, live_status='skipped_limit'), _sig(2, T0, live_status='skipped_limit'),
        _sig(3, T0, live_status='skipped_symbol_occupied'), _sig(4, T0, exec_status='skipped_limit'),
        _sig(5, T0, live_status='open', live_opened_at=T0.isoformat(), live_sl_latency_s=1.0),
        _sig(6, T0, live_status='open', live_opened_at=T0.isoformat(), live_sl_latency_s=4.0),
        _sig(7, T0 - timedelta(days=3), live_status='skipped_limit'),  # outside the window
    ]}
    assert health.report_block(st, lo, hi) == (
        '🩺 <b>صحة البوت</b>\n'
        '• أوامر اترفضت: لايف 2 | تجريبي 1\n'
        '• تدخلات الـ watchdog: لايف 1 | تجريبي 0\n'
        '• دخول اتخطى (لايف): 3 (limit 2، symbol_occupied 1) | تجريبي 1\n'
        '• زمن وضع الـ SL (لايف): p50 2.5ث | أقصى 4.0ث (2 صفقة)\n'
        '• فشل جلب بيانات: 2 (klines 2)\n'
        '• الدورة: p50 30ث | أقصى 35ث (2 دورة) | RAM 211MB')


def test_report_block_exact_text_when_nothing_happened():
    assert health.report_block({'open': [], 'closed': []}, T0, T0 + timedelta(hours=1)) == (
        '🩺 <b>صحة البوت</b>\n'
        '• أوامر اترفضت: لايف 0 | تجريبي 0\n'
        '• تدخلات الـ watchdog: لايف 0 | تجريبي 0\n'
        '• دخول اتخطى (لايف): 0 | تجريبي 0\n'
        '• زمن وضع الـ SL (لايف): مفيش دخول\n'
        '• فشل جلب بيانات: 0')


def test_daily_report_appends_the_block_and_survives_a_block_failure(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(trades, 'now_local', lambda: datetime(2026, 11, 12, 23, 5, tzinfo=trades.TZ))
    monkeypatch.setitem(bot.STATE, 'last_daily_report_date', None)
    bot.maybe_send_daily_report()
    assert len(sent) == 1 and sent[0].endswith('• فشل جلب بيانات: 0') and '🩺 <b>صحة البوت</b>' in sent[0]

    sent.clear()
    monkeypatch.setitem(bot.STATE, 'last_daily_report_date', None)
    monkeypatch.setattr(health, 'report_block', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))
    bot.maybe_send_daily_report()
    assert len(sent) == 1 and '🩺' not in sent[0] and '📅 <b>تقرير يومي</b>' in sent[0]


# ---- /health ----

def _live(i, exp, act, closed, **kw):
    s = {'id': f'L-{i}', 'live_status': 'closed', 'realized_R': exp, 'live_realized_R': act,
         'live_closed_at': (T0 + timedelta(hours=closed)).isoformat(), 'live_pnl_source': 'binance'}
    s.update(kw)
    return s


def test_health_command_with_no_live_trades():
    assert health.health_command_text({'open': [], 'closed': []}) == 'لسه مفيش صفقات لايف مقفولة أقارنها.'


def test_health_command_exact_text_uses_last_n_only():
    st = {'open': [], 'closed': [
        _live(0, 5.0, -5.0, 0),  # oldest - falls out of the last 2
        _live(1, 1.0, 0.8, 1, live_entry_slippage_bps=10.0, live_commission_usdt=-0.5, live_funding_usdt=-0.1),
        _live(2, -1.0, -1.1, 2, live_pnl_source='estimate', live_entry_slippage_bps=20.0,
              live_commission_usdt=-0.7, live_funding_usdt=0.0),
    ]}
    assert health.health_command_text(st, 2) == (
        '🩺 <b>صحة التنفيذ</b> - آخر 2 صفقة لايف\n'
        'متوقع (تتبع الإشارة): +0.000R\n'
        'فعلي (لايف): -0.150R\n'
        'الفرق: -0.150R لكل صفقة | أرقام حقيقية من Binance: 1/2\n'
        'فرق سعر الدخول عن الإشارة: متوسط +15.0 نقطة أساس (2 صفقة، + = أسوأ)\n'
        'عمولات: -1.20$ | تمويل: -0.10$ (2 صفقة)')


def test_health_command_ignores_trades_without_both_r_values():
    st = {'open': [], 'closed': [_live(1, 1.0, 0.5, 1), {'id': 'X', 'live_status': 'closed', 'live_realized_R': 1.0},
                                 {'id': 'Y', 'live_status': 'open', 'realized_R': 1.0, 'live_realized_R': 1.0}]}
    text = health.health_command_text(st)
    assert text.startswith('🩺 <b>صحة التنفيذ</b> - آخر 1 صفقة لايف')


def test_peak_rss_is_a_number_or_none():
    v = health.peak_rss_mb()
    assert v is None or v > 0
