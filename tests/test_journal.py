"""journal.py (A1-A4): the real-Binance-income window match (pagination + strict time bounds, via
a fake client that filters a fixed row list exactly like a real Binance response would), the
pending/retry bookkeeping (resolve_close/resolve_pending), roi_pct/account_pct, and the /trades +
/export_trades renderers. No real network access - every test uses a fake client object, never
binance_account/binance_execution/binance_live_execution themselves."""
from datetime import datetime, timedelta, timezone

import pytest

import bot
import config
import journal
import trades


class FakeClient:
    """Mimics binance_account/binance_execution/binance_live_execution's income_paginated +
    INCOME_TYPES_FOR_PNL shape, filtering a fixed row list by [start_ms, end_ms] exactly like a
    real Binance response would - so a test can prove _real_pnl_window's own window math (not
    just that it blindly sums whatever a mock hands back)."""
    INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def income_paginated(self, symbol=None, start_ms=None, end_ms=None, page_limit=1000, max_pages=1000):
        self.calls.append((symbol, start_ms, end_ms))
        return [r for r in self.rows if symbol in (None, r['symbol'])
                and (start_ms is None or r['time'] >= start_ms)
                and (end_ms is None or r['time'] <= end_ms)]


def _ms(dt):
    """Naive-UTC datetime -> epoch ms, matching journal._real_pnl_window's own
    dt.replace(tzinfo=timezone.utc) convention exactly - dt.timestamp() alone would interpret a
    naive datetime as LOCAL time, silently misaligning every row on a non-UTC test machine."""
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


T0 = datetime(2026, 1, 1, 0, 0, 0)


# ---- _real_pnl_window: strict time-window matching ----

def test_real_pnl_window_sums_only_pnl_income_types_within_the_window():
    rows = [
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=5)), 'incomeType': 'REALIZED_PNL', 'income': '10'},
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=6)), 'incomeType': 'COMMISSION', 'income': '-1'},
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=7)), 'incomeType': 'FUNDING_FEE', 'income': '-0.5'},
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=8)), 'incomeType': 'TRANSFER', 'income': '1000'},
    ]
    client = FakeClient(rows)
    result = journal._real_pnl_window(client, 'PEPEUSDT', T0, T0 + timedelta(hours=1))
    assert result == pytest.approx(8.5)


def test_real_pnl_window_never_absorbs_a_later_trades_income_on_the_same_symbol():
    """Two back-to-back trades on the same symbol: trade A closes, trade B opens and closes
    later. A's own window (end + buffer) must never see B's income."""
    rows = [
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=30)), 'incomeType': 'REALIZED_PNL', 'income': '5'},
        # trade B's income, well past trade A's close+buffer
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(hours=2)), 'incomeType': 'REALIZED_PNL', 'income': '999'},
    ]
    client = FakeClient(rows)
    a_start, a_end = T0, T0 + timedelta(minutes=35)
    result = journal._real_pnl_window(client, 'PEPEUSDT', a_start, a_end, buffer_minutes=10)
    assert result == pytest.approx(5.0)


def test_real_pnl_window_ignores_a_different_symbol():
    rows = [{'symbol': 'ETHUSDT', 'time': _ms(T0), 'incomeType': 'REALIZED_PNL', 'income': '100'}]
    client = FakeClient(rows)
    assert journal._real_pnl_window(client, 'PEPEUSDT', T0, T0 + timedelta(hours=1)) == 0.0


def test_real_pnl_window_returns_none_on_fetch_failure_not_zero():
    class Failing:
        INCOME_TYPES_FOR_PNL = {'REALIZED_PNL'}

        def income_paginated(self, **k):
            raise RuntimeError('API down')
    assert journal._real_pnl_window(Failing(), 'PEPEUSDT', T0, T0 + timedelta(hours=1)) is None


# ---- resolve_close / resolve_pending: pending/retry bookkeeping ----

def _sig(prefix):
    sig = {'symbol': 'PEPEUSDT', 'futures': 'PEPEUSDT'}
    cfg = journal._RESOLVERS[prefix]
    sig[cfg['start_field']] = T0.isoformat()
    sig[cfg['end_field']] = (T0 + timedelta(hours=1)).isoformat()
    if prefix in ('exec', 'live'):
        sig[f'{prefix}_risk_usd'] = 10.0
    else:
        sig['balance_at_entry'] = 1000.0
    return sig


@pytest.mark.parametrize('prefix', ['journal', 'real', 'exec', 'live'])
def test_resolve_close_succeeds_sets_pnl_and_r_and_clears_pending(monkeypatch, prefix):
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: 25.0)
    sig = _sig(prefix)
    cfg = journal._RESOLVERS[prefix]
    found = journal.resolve_close(sig, prefix, 'PEPEUSDT')
    assert found is True
    assert sig[cfg['pnl_field']] == 25.0
    assert sig[cfg['source_field']] == 'binance'
    assert cfg['pending_field'] not in sig
    risk_usd = cfg['risk_fn'](sig)
    assert sig[cfg['r_field']] == pytest.approx(25.0 / risk_usd)


@pytest.mark.parametrize('prefix', ['journal', 'real', 'exec', 'live'])
def test_resolve_close_pending_marks_estimate_and_starts_the_clock(monkeypatch, prefix):
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: None)
    sig = _sig(prefix)
    cfg = journal._RESOLVERS[prefix]
    found = journal.resolve_close(sig, prefix, 'PEPEUSDT')
    assert found is False
    assert sig[cfg['source_field']] == 'estimate'
    assert cfg['pending_field'] in sig


def test_resolve_pending_retries_and_upgrades_to_binance_once_found(monkeypatch):
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = trades.utcnow().isoformat()
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: 7.0)
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['journal_pnl_source'] == 'binance'
    assert sig['journal_pnl_usdt'] == 7.0


def test_resolve_pending_gives_up_after_the_deadline(monkeypatch):
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=journal.PENDING_MATCH_DEADLINE_HOURS + 1)).isoformat()
    calls = []
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: calls.append(1) or None)
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['journal_pnl_source'] == 'estimate_final'
    assert calls == []  # gave up BEFORE even trying again


def test_resolve_pending_keeps_retrying_before_the_deadline(monkeypatch):
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: None)
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['journal_pnl_source'] == 'estimate'  # still trying, not given up


def test_resolve_pending_skips_signals_that_are_not_pending():
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'binance'  # already resolved - nothing to retry
    journal.resolve_pending({'open': [], 'closed': [sig]})  # must not raise / touch anything
    assert sig['journal_pnl_source'] == 'binance'


def test_resolve_pending_never_raises_on_a_resolve_failure(monkeypatch):
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = trades.utcnow().isoformat()
    monkeypatch.setattr(journal, 'resolve_close', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    journal.resolve_pending({'open': [], 'closed': [sig]})  # must not raise


# ---- roi_pct / account_pct ----

def test_roi_pct_uses_the_prefixes_own_entry_qty_leverage():
    sig = {'exec_entry_price': 100.0, 'exec_qty': 2.0, 'exec_leverage': 10}
    # margin = 100*2/10 = 20; pnl 5 -> 25%
    assert journal.roi_pct(sig, 'exec', 5.0) == pytest.approx(25.0)


def test_roi_pct_falls_back_to_sizing_estimate_for_a_pure_button_trade():
    sig = trades.new_signal('XUSDT', 'X', 0.01, 'LONG', T0, 100.0, 1.0, 0.5, 'XUSDT')
    expected_margin = trades.sizing(sig)['margin']
    assert journal.roi_pct(sig, 'journal', 5.0) == pytest.approx(5.0 / expected_margin * 100)


def test_account_pct_uses_balance_at_entry():
    sig = {'balance_at_entry': 2000.0}
    assert journal.account_pct(sig, 20.0) == pytest.approx(1.0)


def test_account_pct_falls_back_to_env_account_balance(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 500.0)
    sig = {}
    assert journal.account_pct(sig, 5.0) == pytest.approx(1.0)


# ---- trades_text / export_csv (A4) ----

def _live_closed_sig(sym='XUSDT', pnl=10.0, r=1.0, exit_plan='CURRENT', closed_at=None, also_user_closed=False):
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, 'LONG', T0, 100.0, 1.0, 0.5, sym, exit_plan=exit_plan)
    sig['live_status'] = 'closed'
    sig['live_entry_price'] = 100.0
    sig['live_qty'] = 2.0
    sig['live_realized_pnl_usdt'] = pnl
    sig['live_realized_R'] = r
    sig['live_pnl_source'] = 'binance'
    sig['live_opened_at'] = T0.isoformat()
    sig['live_closed_at'] = (closed_at or (T0 + timedelta(hours=2))).isoformat()
    if also_user_closed:  # independent layer-B tracking too - must not cause a second count
        sig['user_status'] = 'closed'
        sig['user_R'] = 0.5
        sig['user_closed_at'] = sig['live_closed_at']
        sig['balance_at_entry'] = 1000.0
    return sig


def _manual_closed_sig(sym='YUSDT', user_r=1.0, closed_at=None, real_entry=None):
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, 'LONG', T0, 100.0, 1.0, 0.5, sym)
    sig['user_status'] = 'closed'
    sig['user_R'] = user_r
    sig['user_exit_price'] = 101.0
    sig['user_exit_reason'] = 'manual'
    sig['balance_at_entry'] = 1000.0
    sig['user_taken_at'] = T0.isoformat()
    sig['user_closed_at'] = (closed_at or (T0 + timedelta(hours=1))).isoformat()
    if real_entry is not None:
        sig['real_entry_price'] = real_entry
        sig['real_pnl_usdt'] = 5.0
        sig['real_pnl_source'] = 'binance'
    return sig


def _testnet_closed_sig(sym='ZUSDT', pnl=3.0, r=0.3, closed_at=None):
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, 'LONG', T0, 100.0, 1.0, 0.5, sym)
    sig['exec_status'] = 'closed'
    sig['exec_entry_price'] = 100.0
    sig['exec_qty'] = 1.0
    sig['exec_realized_pnl_usdt'] = pnl
    sig['exec_realized_R'] = r
    sig['exec_pnl_source'] = 'binance'
    sig['exec_opened_at'] = T0.isoformat()
    sig['exec_closed_at'] = (closed_at or (T0 + timedelta(hours=1))).isoformat()
    return sig


def test_trades_text_bot_section_never_double_counted_with_manual():
    sig = _live_closed_sig(also_user_closed=True)
    st = {'open': [], 'closed': [sig]}
    bot_rows, manual_rows = journal._rows_for_scope(st, 'real')
    assert len(bot_rows) == 1 and len(manual_rows) == 0


def _repaired_bot_live_sig(sym='XPLUSDT'):
    """Mirrors account_sync._repair_phantom_binance_closes's output (the XPLUSDT incident's
    correction): user_status='bot_live', no user_exit_*/user_R/real_pnl_usdt fields at all - the
    user layer makes no claim on this signal, open or closed; it only exists via live_status."""
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.0001, 'SHORT', T0, 0.05176, 0.001, 0.5, sym)
    sig['user_status'] = 'bot_live'
    sig['live_status'] = 'open'
    sig['live_entry_price'] = 0.05176
    sig['live_qty'] = 396.0
    sig['live_opened_at'] = T0.isoformat()
    return sig


def test_a_repaired_bot_live_signal_is_invisible_to_trades_and_stats_while_still_open():
    """account_sync correction: right after repair (still open), it must show up ONLY via
    /status's own live-engine section (bot.py, tested separately) - never in /trades or /stats,
    which only ever render CLOSED trades anyway."""
    sig = _repaired_bot_live_sig()
    st = {'open': [sig], 'closed': []}
    bot_rows, manual_rows = journal._rows_for_scope(st, 'real')
    assert bot_rows == [] and manual_rows == [], 'not closed yet - must not appear in /trades at all'
    assert 'لسه مفيش صفقات دخلتها وقفلت' in trades.user_stats_text(st), '/stats must show it as empty, not claimed'


def test_a_repaired_bot_live_signal_closes_only_under_bot_never_under_manual():
    """Item 3 of the correction: once the live engine itself closes the real position for good,
    exactly ONE closed record must exist (bot) - no manual close record, ever, structurally (a
    'bot_live' signal can never become user_status=='closed' - see
    account_sync._finish_binance_close's own 'taken' guard)."""
    sig = _repaired_bot_live_sig()
    sig['live_status'] = 'closed'
    sig['live_closed_at'] = (T0 + timedelta(hours=5)).isoformat()
    sig['live_realized_pnl_usdt'] = 12.34
    sig['live_realized_R'] = 1.1
    sig['live_pnl_source'] = 'binance'
    st = {'open': [], 'closed': [sig]}

    bot_rows, manual_rows = journal._rows_for_scope(st, 'real')

    assert len(bot_rows) == 1 and bot_rows[0]['symbol'] == 'XPLUSDT'
    assert manual_rows == [], 'no manual close row must ever be produced for a bot_live signal'
    assert 'لسه مفيش صفقات دخلتها وقفلت' in trades.user_stats_text(st), \
        '/stats (my own manual trades) must never include it either, even after it closes'


def test_trades_text_manual_section_includes_pure_button_and_account_sync_matched():
    pure = _manual_closed_sig(sym='YUSDT')
    matched = _manual_closed_sig(sym='WUSDT', real_entry=100.0)
    st = {'open': [], 'closed': [pure, matched]}
    bot_rows, manual_rows = journal._rows_for_scope(st, 'real')
    assert bot_rows == []
    assert {r['symbol'] for r in manual_rows} == {'YUSDT', 'WUSDT'}


def test_trades_text_testnet_scope_is_separate_from_real():
    live = _live_closed_sig()
    testnet = _testnet_closed_sig()
    st = {'open': [], 'closed': [live, testnet]}
    real_rows = journal._rows_for_scope(st, 'real')
    testnet_rows = journal._rows_for_scope(st, 'testnet')
    assert sum(len(x) for x in real_rows) == 1
    assert len(testnet_rows) == 1 and testnet_rows[0]['symbol'] == 'ZUSDT'


def test_trades_text_renders_both_sections_and_the_active_plan():
    sig = _live_closed_sig(exit_plan='TP1')
    st = {'open': [], 'closed': [sig]}
    text = journal.trades_text(st)
    assert '🤖 البوت (حقيقي)' in text and '👤 يدوي' in text
    assert trades.EXIT_PLAN_LABELS['TP1'] in text
    assert 'XUSDT' in text


def test_trades_text_marks_an_estimate_clearly_and_separates_totals():
    sig = _manual_closed_sig()  # no real_entry_price, no real/journal pnl -> pure R-based estimate
    st = {'open': [], 'closed': [sig]}
    text = journal.trades_text(st)
    assert 'تقديري' in text
    assert 'التقديري:' in text


# ---- period filtering (_apply_period) ----

def test_apply_period_last_n_keeps_the_most_recent_n():
    rows = [{'date': (T0 + timedelta(hours=h)).isoformat(), 'r': 1.0} for h in range(5)]
    picked = journal._apply_period(rows, 2)
    assert [r['date'] for r in picked] == [rows[3]['date'], rows[4]['date']]


def test_apply_period_all_keeps_everything_oldest_first():
    rows = [{'date': (T0 + timedelta(hours=h)).isoformat(), 'r': 1.0} for h in range(3)]
    picked = journal._apply_period(rows, 'all')
    assert [r['date'] for r in picked] == [r['date'] for r in rows]


def test_apply_period_week_excludes_older_rows(monkeypatch):
    monkeypatch.setattr(trades, 'utcnow', lambda: T0 + timedelta(days=10))
    recent = {'date': (T0 + timedelta(days=9)).isoformat(), 'r': 1.0}
    old = {'date': T0.isoformat(), 'r': 1.0}
    picked = journal._apply_period([recent, old], 'week')
    assert picked == [recent]


def test_apply_period_keeps_undated_rows_regardless_of_period():
    undated = {'date': None, 'r': 1.0}
    picked = journal._apply_period([undated], 5)
    assert picked == [undated]


# ---- /trades, /export_trades command dispatch ----

def test_trades_command_parses_testnet_and_period(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, reply_markup=None, chunk_size=3500: sent.append(text) or [1])
    calls = []
    monkeypatch.setattr(journal, 'trades_text', lambda st, scope='real', count_or_period=20: calls.append((scope, count_or_period)) or 'x')
    bot.handle_message({'text': '/trades testnet week', 'chat': {'id': '555'}})
    assert calls == [('testnet', 'week')]
    assert sent == ['x']


def test_trades_command_defaults_to_real_scope_and_last_20(monkeypatch):
    calls = []
    monkeypatch.setattr(bot.telegram, 'send_long', lambda text, reply_markup=None, chunk_size=3500: [1])
    monkeypatch.setattr(journal, 'trades_text',
                        lambda st, scope='real', count_or_period=20: calls.append((scope, count_or_period)) or 'x')
    bot.handle_message({'text': '/trades', 'chat': {'id': '555'}})
    assert calls == [('real', 20)]


def test_trades_command_rejects_an_unrecognized_period_arg(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    bot.handle_message({'text': '/trades nonsense', 'chat': {'id': '555'}})
    assert any('استخدم' in t for t in sent)


def test_export_trades_sends_a_document(monkeypatch):
    sig = _manual_closed_sig()
    bot.STATE['closed'].append(sig)
    sent_docs = []
    monkeypatch.setattr(bot.telegram, 'send_document', lambda path, caption=None: sent_docs.append(path) or True)
    bot.handle_message({'text': '/export_trades', 'chat': {'id': '555'}})
    assert sent_docs == [journal.CSV_PATH]


# ---- export_csv ----

def test_export_csv_writes_every_closed_real_trade(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, 'CSV_PATH', str(tmp_path / 'export.csv'))
    bot_sig = _live_closed_sig(sym='XUSDT', pnl=10.0)
    manual_sig = _manual_closed_sig(sym='YUSDT')
    st = {'open': [], 'closed': [bot_sig, manual_sig]}

    path = journal.export_csv(st)

    import csv as csv_module
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv_module.reader(f))
    assert rows[0] == list(journal._CSV_COLUMNS)
    assert len(rows) == 3  # header + 2 trades
    symbols = {r[2] for r in rows[1:]}
    assert symbols == {'XUSDT', 'YUSDT'}
