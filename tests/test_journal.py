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
    pnl, found = journal._real_pnl_window(client, 'PEPEUSDT', T0, T0 + timedelta(hours=1))
    assert pnl == pytest.approx(8.5)
    assert found is True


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
    pnl, found = journal._real_pnl_window(client, 'PEPEUSDT', a_start, a_end, buffer_minutes=10)
    assert pnl == pytest.approx(5.0)
    assert found is True


def test_real_pnl_window_ignores_a_different_symbol():
    """Real incident (ZECUSDT): zero relevant rows in the window must be reported as NOT found
    (pnl=0.0, found=False) - not treated as 'the real PnL is confirmed zero'."""
    rows = [{'symbol': 'ETHUSDT', 'time': _ms(T0), 'incomeType': 'REALIZED_PNL', 'income': '100'}]
    client = FakeClient(rows)
    pnl, found = journal._real_pnl_window(client, 'PEPEUSDT', T0, T0 + timedelta(hours=1))
    assert pnl == 0.0
    assert found is False


def test_real_pnl_window_a_real_trade_that_breaks_exactly_even_is_still_found(monkeypatch):
    """A genuine real trade whose rows happen to sum to exactly 0.0 (e.g. a tiny instant open+
    close) must be distinguished from 'no rows at all' via found=True, not conflated with it."""
    rows = [
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=5)), 'incomeType': 'REALIZED_PNL', 'income': '1'},
        {'symbol': 'PEPEUSDT', 'time': _ms(T0 + timedelta(minutes=6)), 'incomeType': 'COMMISSION', 'income': '-1'},
    ]
    client = FakeClient(rows)
    pnl, found = journal._real_pnl_window(client, 'PEPEUSDT', T0, T0 + timedelta(hours=1))
    assert pnl == 0.0
    assert found is True


def test_real_pnl_window_returns_none_on_fetch_failure_not_zero():
    class Failing:
        INCOME_TYPES_FOR_PNL = {'REALIZED_PNL'}

        def income_paginated(self, **k):
            raise RuntimeError('API down')
    pnl, found = journal._real_pnl_window(Failing(), 'PEPEUSDT', T0, T0 + timedelta(hours=1))
    assert pnl is None
    assert found is False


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
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (25.0, True))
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
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))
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
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (7.0, True))
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['journal_pnl_source'] == 'binance'
    assert sig['journal_pnl_usdt'] == 7.0


def test_resolve_pending_gives_up_as_estimate_final_when_the_last_attempt_errors(monkeypatch):
    """At the deadline, resolve_pending makes ONE final attempt (not zero, as it used to) - if
    THAT attempt is a genuine fetch failure (not a confirmed-empty fetch), it still can't
    conclude 'no real trade ever existed', so it falls back to 'estimate_final' same as before."""
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=journal.PENDING_MATCH_DEADLINE_HOURS + 1)).isoformat()
    calls = []
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: calls.append(1) or (None, False))
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['journal_pnl_source'] == 'estimate_final'
    assert calls == [1]  # one final, real attempt was made before giving up


def test_resolve_pending_resolves_to_paper_when_the_deadline_attempt_confirms_zero_rows(monkeypatch):
    """ZECUSDT-class fix: if the final, deadline attempt's fetch SUCCEEDS but finds zero
    relevant rows (confirmed - not an error), resolve_pending must conclude 'no real trade ever
    existed' -> 'paper', not the old 'estimate_final'."""
    sig = _sig('real')
    sig['real_pnl_source'] = 'estimate'
    sig['real_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=journal.PENDING_MATCH_DEADLINE_HOURS + 1)).isoformat()
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))
    journal.resolve_pending({'open': [], 'closed': [sig]})
    assert sig['real_pnl_source'] == 'paper'
    assert 'real_pnl_pending_since' not in sig
    assert 'real_pnl_usdt' not in sig


def test_resolve_pending_keeps_retrying_before_the_deadline(monkeypatch):
    sig = _sig('journal')
    sig['journal_pnl_source'] = 'estimate'
    sig['journal_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))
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


# ---- mark_paper (item 2: a pure button close with no real position at all) ----

def test_mark_paper_sets_paper_source_clears_pnl_and_pending_leaves_r_alone():
    sig = _sig('journal')
    sig['user_R'] = 1.23  # already set by trades.manual_close before this is ever called
    sig['journal_pnl_usdt'] = 999.0  # must never happen in practice, but prove it's cleared anyway
    sig['journal_pnl_pending_since'] = T0.isoformat()
    journal.mark_paper(sig, 'journal')
    assert sig['journal_pnl_source'] == 'paper'
    assert 'journal_pnl_usdt' not in sig
    assert 'journal_pnl_pending_since' not in sig
    assert sig['user_R'] == 1.23, "R tracking must stay untouched - 'their R stays as estimated tracking'"


def test_bot_resolve_journal_pnl_marks_a_pure_button_trade_as_paper_without_calling_binance(monkeypatch):
    """Integration: bot.py's own close-time hook for a pure button trade (no real_entry_price at
    all) must go straight to 📝 paper and never even attempt the Binance income lookup - there's
    structurally no real position behind it to look up."""
    sig = trades.new_signal('ZUSDT', 'Z', 0.01, 'LONG', T0, 100.0, 1.0, 0.5, 'ZUSDT')
    sig['user_status'] = 'closed'
    sig['user_R'] = 1.0
    calls = []
    monkeypatch.setattr(journal, 'resolve_close', lambda *a, **k: calls.append(a) or True)

    bot._resolve_journal_pnl(sig)

    assert sig['journal_pnl_source'] == 'paper'
    assert calls == [], 'a pure button trade with no real position must never call the Binance income API'


def test_bot_resolve_journal_pnl_still_queries_binance_for_an_account_sync_matched_trade(monkeypatch):
    sig = trades.new_signal('ZUSDT', 'Z', 0.01, 'LONG', T0, 100.0, 1.0, 0.5, 'ZUSDT')
    sig['user_status'] = 'closed'
    sig['user_R'] = 1.0
    sig['real_entry_price'] = 100.0  # account_sync DID match a real position
    calls = []
    monkeypatch.setattr(journal, 'resolve_close', lambda *a, **k: calls.append(a) or True)

    bot._resolve_journal_pnl(sig)

    assert len(calls) == 1 and calls[0][1] == 'real'


# ---- _repair_phantom_zero_binance_pnl (the ZECUSDT incident) ----

def _repair_and_send(st):
    """The repair returns its (batched) alert texts; resolve_pending sends them. Mirror that."""
    for m in journal._repair_phantom_zero_binance_pnl(st):
        journal.telegram.send_long(m)


def _zec_like_sig():
    """A SHORT trade conflated as a confirmed real '+0.00$' by the old bug - real entry/exit
    prices reconstructed from the actual incident (1300.48 -> 1195.04, a real win)."""
    sig = _sig('real')
    sig['id'] = 'ZECUSDT-2026110913'
    sig['side'] = 'SHORT'
    sig['entry'] = 1300.48
    sig['sl'] = 1320.0
    sig['hits'] = 0
    sig['user_exit_price'] = 1195.04
    sig['real_pnl_usdt'] = 0.0
    sig['real_pnl_source'] = 'binance'
    sig['user_R'] = 0.0  # clobbered by the old bug's own `real / risk_usd` = 0.0 / risk_usd
    return sig


def test_repair_phantom_zero_binance_pnl_reverts_zec_to_paper_and_recomputes_r(monkeypatch):
    sig = _zec_like_sig()
    st = {'open': [sig], 'closed': []}
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))  # re-check: still zero rows

    _repair_and_send(st)

    assert sig['real_pnl_source'] == 'paper'
    assert 'real_pnl_usdt' not in sig
    expected_r = trades.user_close_r(sig, 1195.04)
    assert expected_r > 2.0, 'sanity: this really was a real win on price, not a breakeven'
    assert sig['user_R'] == pytest.approx(expected_r), 'the clobbered 0.0 must be replaced with the real price-based R'
    assert any('اتصحح' in t for t in sent), 'the repair must be reported, not silently applied'


def test_repair_phantom_zero_binance_pnl_leaves_a_genuinely_real_zero_alone(monkeypatch):
    """If re-checking now finds actual income rows (even summing to 0.0 - a real breakeven),
    the record must be left exactly as it was - this migration must never touch a real trade."""
    sig = _zec_like_sig()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, True))  # genuinely real, found=True

    journal._repair_phantom_zero_binance_pnl(st)

    assert sig['real_pnl_source'] == 'binance'
    assert sig['real_pnl_usdt'] == 0.0
    assert sig['user_R'] == 0.0


def test_repair_phantom_zero_binance_pnl_ignores_a_genuinely_nonzero_real_record(monkeypatch):
    sig = _zec_like_sig()
    sig['real_pnl_usdt'] = 42.0  # not zero - never a candidate for this migration at all
    st = {'open': [sig], 'closed': []}
    calls = []
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: calls.append(1) or (0.0, False))

    journal._repair_phantom_zero_binance_pnl(st)

    assert calls == [], 'must not even re-check a nonzero real record'
    assert sig['real_pnl_usdt'] == 42.0 and sig['real_pnl_source'] == 'binance'


def test_resolve_pending_runs_the_phantom_zero_repair_every_cycle(monkeypatch):
    sig = _zec_like_sig()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'paper'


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


def test_trades_text_shows_a_paper_trade_as_labelled_not_a_dollar_figure_and_excluded_from_totals():
    """Item 2: a manual trade with no real Binance position at all must be labelled 📝 ورقية,
    excluded from both the real-$ and estimated-$ totals, and counted separately."""
    real_sig = _manual_closed_sig(sym='YUSDT', real_entry=100.0)
    real_sig['real_pnl_usdt'] = 20.0
    real_sig['real_pnl_source'] = 'binance'
    paper_sig = _manual_closed_sig(sym='PAPERUSDT')
    paper_sig['journal_pnl_source'] = 'paper'
    st = {'open': [], 'closed': [real_sig, paper_sig]}

    text = journal.trades_text(st)

    assert '📝 ورقية (مفيش صفقة على Binance)' in text
    assert 'PAPERUSDT' in text
    assert 'حقيقي/تقديري: 1' in text and '📝 ورقي (مفيش صفقة): 1' in text  # 1 real, 1 paper
    # the real total must reflect ONLY the real trade's $20 - the paper trade contributes nothing
    assert '+20.00$' in text


def test_section_text_omits_the_paper_count_line_when_there_are_no_paper_trades():
    sig = _manual_closed_sig(sym='YUSDT', real_entry=100.0)
    sig['real_pnl_usdt'] = 5.0
    sig['real_pnl_source'] = 'binance'
    rows = [journal._manual_row(sig)]
    text = journal._section_text(rows, '👤 يدوي')
    assert 'ورقي' not in text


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


# ---- T0.1c: safe phantom-zero repair, late-income upgrade, checked marker, batched alerts ----

class _Client429:
    INCOME_TYPES_FOR_PNL = ('REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE')

    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.calls = rows or [], fail, 0

    def income_paginated(self, **k):
        self.calls += 1
        if self.fail:
            raise RuntimeError('HTTP 429 Too Many Requests')
        return self.rows


def _use_client(monkeypatch, client):
    for key in ('real', 'journal'):
        monkeypatch.setitem(journal._RESOLVERS[key], 'client', client)


def test_breakeven_real_trade_survives_a_429_then_is_confirmed_and_never_rechecked(monkeypatch):
    """Safety-reviewer finding 1: a genuine break-even real close must not be reverted to paper
    while Binance is failing; once a fetch succeeds with rows it is marked checked (finding 3)."""
    sig = _zec_like_sig()
    sig['real_pnl_usdt'] = 0.0
    st = {'open': [], 'closed': [sig]}
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    client = _Client429(fail=True)
    _use_client(monkeypatch, client)
    r_before = sig['user_R']

    journal.resolve_pending(st)  # 429
    journal.resolve_pending(st)  # 429 again
    assert sig['real_pnl_source'] == 'binance' and sig['real_pnl_usdt'] == 0.0
    assert sig['user_R'] == r_before and sent == []
    assert 'real_zero_checked_at' not in sig  # unknown -> still to be retried

    client.fail = False
    client.rows = [{'incomeType': 'REALIZED_PNL', 'income': '1.5'}, {'incomeType': 'COMMISSION', 'income': '-1.5'}]
    journal.resolve_pending(st)  # success, rows found, sums to 0.0
    assert sig['real_pnl_source'] == 'binance' and sig['real_pnl_usdt'] == 0.0
    assert sig['real_zero_checked_at'] and sent == []
    n = client.calls
    journal.resolve_pending(st)
    journal.resolve_pending(st)
    assert client.calls == n, 'a settled record must not cost a network call every cycle'


def test_repair_reverts_only_on_a_successful_empty_fetch(monkeypatch):
    sig = _zec_like_sig()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))  # failed fetch
    journal._repair_phantom_zero_binance_pnl(st)
    assert sig['real_pnl_source'] == 'binance'
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))  # confirmed empty
    journal._repair_phantom_zero_binance_pnl(st)
    assert sig['real_pnl_source'] == 'paper'


def test_repair_alerts_are_batched_into_one_message(monkeypatch):
    sigs = []
    for i in range(3):
        s = _zec_like_sig()
        s['id'] = f'S{i}USDT-1'
        s['symbol'] = s['futures'] = f'S{i}USDT'
        sigs.append(s)
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))
    _repair_and_send({'open': [], 'closed': sigs})
    assert all(s['real_pnl_source'] == 'paper' for s in sigs)
    assert len(sent) == 1 and all(f'S{i}USDT' in sent[0] for i in range(3))


def _deadline_sig():
    sig = _sig('real')
    sig['real_pnl_source'] = 'estimate'
    sig['real_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=journal.PENDING_MATCH_DEADLINE_HOURS + 1)).isoformat()
    return sig


def test_deadline_paper_sets_a_bounded_late_check_window_and_late_income_upgrades_it(monkeypatch):
    sig = _deadline_sig()
    st = {'open': [], 'closed': [sig]}
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (0.0, False))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'paper' and sig['real_late_check_until']

    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))  # 429: nothing changes
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'paper'

    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (12.0, True))  # income finally posted
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'binance' and sig['real_pnl_usdt'] == 12.0
    assert sig['user_R'] == pytest.approx(12.0 / journal._account_risk_fn(sig))
    assert 'real_late_check_until' not in sig
    assert len(sent) == 1  # one upgrade alert


def test_failed_final_fetch_estimate_final_can_also_upgrade_late(monkeypatch):
    sig = _deadline_sig()
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'estimate_final'
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (-3.0, True))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'binance' and sig['real_pnl_usdt'] == -3.0


def test_late_check_window_expires_and_structural_paper_is_never_rechecked(monkeypatch):
    sig = _deadline_sig()
    sig['real_pnl_source'] = 'paper'
    sig['real_late_check_until'] = (trades.utcnow() - timedelta(minutes=1)).isoformat()
    structural = _sig('journal')
    journal.mark_paper(structural, 'journal')
    calls = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: calls.append(1) or (5.0, True))
    journal.resolve_pending({'open': [], 'closed': [sig, structural]})
    assert calls == [] and sig['real_pnl_source'] == 'paper' and 'real_late_check_until' not in sig
    assert structural['journal_pnl_source'] == 'paper'


def test_t01c_arabic_alert_strings_exact(monkeypatch):
    """G7: exact text of the two T0.1c alerts (logical order, no drift)."""
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    a, b = _zec_like_sig(), _zec_like_sig()
    a['symbol'] = a['futures'] = 'AUSDT'
    b['symbol'] = b['futures'] = 'BUSDT'
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a_, **k: (0.0, False))
    _repair_and_send({'open': [], 'closed': [a, b]})
    assert sent == ["⚠️ اتصحح خطأ قديم في 2 صفقة (AUSDT، BUSDT) - كانت باينة 'ربح/خسارة حقيقي +0.00$' غلط، "
                    "ومفيش صفقة حقيقية على Binance في التوقيت ده أصلاً. اتحولت لـ 📝 ورقية."]

    sent.clear()
    s = _deadline_sig()
    s['real_pnl_source'] = 'paper'
    s['real_late_check_until'] = (trades.utcnow() + timedelta(hours=1)).isoformat()
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a_, **k: (4.0, True))
    journal.resolve_pending({'open': [], 'closed': [s]})
    assert sent == ["✅ ظهر الربح/الخسارة الحقيقي متأخر لـ 1 صفقة (PEPEUSDT) - اتحولت من ورقية/تقديرية لحقيقية."]


# ---- T0.1c decisions A1 / A4 / A2 ----

def _rows(*types_amounts):
    return [{'incomeType': t, 'income': str(a)} for t, a in types_amounts]


def test_lone_funding_fee_is_not_a_real_trade_in_the_window():
    c = _Client429(rows=_rows(('FUNDING_FEE', -0.02)))
    assert journal._real_pnl_window(c, 'XUSDT', T0, T0 + timedelta(hours=1)) == (0.0, False)


def test_commission_only_fill_counts_as_real_and_sums_all_types():
    c = _Client429(rows=_rows(('COMMISSION', -0.05), ('FUNDING_FEE', 0.01)))
    pnl, found = journal._real_pnl_window(c, 'XUSDT', T0, T0 + timedelta(hours=1))
    assert found is True and pnl == pytest.approx(-0.04)
    c = _Client429(rows=_rows(('REALIZED_PNL', 2.0)))
    assert journal._real_pnl_window(c, 'XUSDT', T0, T0 + timedelta(hours=1)) == (2.0, True)


def test_lone_funding_keeps_a_deadline_paper_record_paper(monkeypatch):
    sig = _deadline_sig()
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    _use_client(monkeypatch, _Client429(rows=_rows(('FUNDING_FEE', -0.02))))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'paper'
    journal.resolve_pending(st)  # late re-check also sees only funding
    assert sig['real_pnl_source'] == 'paper' and 'real_pnl_usdt' not in sig


def test_commission_only_late_income_upgrades_to_real(monkeypatch):
    sig = _deadline_sig()
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    client = _Client429(rows=[])
    _use_client(monkeypatch, client)
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'paper'
    client.rows = _rows(('COMMISSION', -0.1))
    journal.resolve_pending(st)
    assert sig['real_pnl_source'] == 'binance' and sig['real_pnl_usdt'] == pytest.approx(-0.1)


def test_repair_corrects_a_stored_zero_when_rows_sum_to_nonzero(monkeypatch):
    sig = _zec_like_sig()
    st = {'open': [sig], 'closed': []}
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    _use_client(monkeypatch, _Client429(rows=_rows(('REALIZED_PNL', -4.2))))
    journal.resolve_pending(st)
    assert sig['real_pnl_usdt'] == pytest.approx(-4.2) and sig['real_pnl_source'] == 'binance'
    assert sig['user_R'] == pytest.approx(-4.2 / journal._account_risk_fn(sig))
    assert sig['real_zero_checked_at'] and len(sent) == 1


def test_prefetched_flow_does_no_network_under_the_lock_and_matches_the_plain_flow(monkeypatch):
    """collect (lock) -> fetch (no lock) -> apply (lock) must equal plain resolve_pending, and the
    apply step must never call the client."""
    def build():
        a, b = _deadline_sig(), _zec_like_sig()
        a['id'] = 'A-1'
        late = _deadline_sig()
        late['id'] = 'L-1'
        late['real_pnl_source'] = 'paper'
        late['real_late_check_until'] = (trades.utcnow() + timedelta(hours=2)).isoformat()
        return {'open': [], 'closed': [a, b, late]}
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    rows = _rows(('REALIZED_PNL', 3.0))

    plain = build()
    _use_client(monkeypatch, _Client429(rows=rows))
    journal.resolve_pending(plain)

    split = build()
    client = _Client429(rows=rows)
    _use_client(monkeypatch, client)
    import copy
    snapshot = copy.deepcopy(split)
    queries = journal.collect_pending_queries(split)
    assert client.calls == 0, 'the recording pass must not fetch'
    assert split == snapshot, 'the recording pass must not mutate the real state'
    results = journal.fetch_queries(queries)
    n = client.calls
    assert n == len(queries) > 0
    journal.resolve_pending_prefetched(split, results, send=False)
    assert client.calls == n, 'the apply step must not touch the network'
    def stable(st):  # drop wall-clock stamps (they differ between the two runs by microseconds)
        return [{k: v for k, v in c.items() if not k.endswith(('_at', '_until', '_since'))} for c in st['closed']]
    assert stable(split) == stable(plain)


def test_prefetched_apply_leaves_a_record_untouched_when_its_window_was_not_prefetched(monkeypatch):
    """Reviewer finding 3: no fetch made -> never give up at the deadline; retry next cycle."""
    sig = _deadline_sig()
    pending_before = sig['real_pnl_pending_since']
    client = _Client429(rows=[])
    _use_client(monkeypatch, client)
    journal.resolve_pending_prefetched({'open': [], 'closed': [sig]}, {}, send=False)
    assert client.calls == 0
    assert sig['real_pnl_source'] == 'estimate' and sig['real_pnl_pending_since'] == pending_before
    assert 'real_late_check_until' not in sig


def test_other_threads_always_use_the_real_network_path_while_a_mode_is_active(monkeypatch):
    """Reviewer finding 1: _finalize_close's resolve_close runs on stream/watchdog threads WITHOUT
    the lock; the hourly cycle's record/serve mode must never answer for them."""
    import threading
    client = _Client429(rows=_rows(('REALIZED_PNL', 5.0)))
    out = {}

    def other_thread():
        out['r'] = journal._real_pnl_window(client, 'XUSDT', T0, T0 + timedelta(hours=1))

    journal._CTX.update(mode='serve', queries={}, results={}, owner=threading.get_ident())
    try:
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
    finally:
        journal._CTX.update(mode=None, queries={}, results={}, owner=None)
    assert out['r'] == (5.0, True) and client.calls == 1

    journal._CTX.update(mode='record', queries={}, results={}, owner=threading.get_ident())
    try:
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
        assert journal._CTX['queries'] == {}, 'a foreign thread must not pollute the recorded set'
    finally:
        journal._CTX.update(mode=None, queries={}, results={}, owner=None)
    assert out['r'] == (5.0, True)


def test_collect_copies_only_candidate_records_and_never_mutates_real_state(monkeypatch):
    import copy
    plain = _sig('real')
    plain['real_pnl_source'] = 'binance'
    plain['real_pnl_usdt'] = 7.0  # settled real - not a candidate
    pend = _deadline_sig()
    zero = _zec_like_sig()
    zero['symbol'] = zero['futures'] = 'ZUSDT'  # distinct window key from `pend`
    st = {'open': [plain], 'closed': [pend, zero]}
    assert not journal._is_candidate(plain) and journal._is_candidate(pend) and journal._is_candidate(zero)
    snap = copy.deepcopy(st)
    client = _Client429(rows=[])
    _use_client(monkeypatch, client)
    q = journal.collect_pending_queries(st)
    assert st == snap and client.calls == 0 and len(q) == 2



def test_t01c_correction_alert_arabic_exact(monkeypatch):
    """G7: exact text of the nonzero-correction alert (A4)."""
    sent = []
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    s1, s2 = _zec_like_sig(), _zec_like_sig()
    s1['symbol'] = s1['futures'] = 'AUSDT'
    s2['symbol'] = s2['futures'] = 'BUSDT'
    _use_client(monkeypatch, _Client429(rows=_rows(('REALIZED_PNL', -4.2))))
    journal.resolve_pending({'open': [], 'closed': [s1, s2]})
    assert sent == ["⚠️ اتصحح الربح/الخسارة الحقيقي في 2 صفقة (AUSDT، BUSDT) - كان متسجل +0.00$ غلط."]


# ---- follow-up (a): serve mode with NOTHING prefetched must leave every path's record untouched ----

def _serve_with_nothing_prefetched(monkeypatch, sig):
    import copy
    client = _Client429(rows=_rows(('REALIZED_PNL', 9.0)))  # would change the record if it were ever read
    _use_client(monkeypatch, client)
    monkeypatch.setattr(journal.telegram, 'send', lambda text, reply_markup=None: 1)
    before = copy.deepcopy(sig)
    journal.resolve_pending_prefetched({'open': [], 'closed': [sig]}, {}, send=False)
    assert client.calls == 0, 'serve mode must never touch the network'
    assert sig == before, 'an unprefetched window must leave the record exactly as it was'


def test_serve_unprefetched_repair_path_leaves_the_record_untouched(monkeypatch):
    _serve_with_nothing_prefetched(monkeypatch, _zec_like_sig())


def test_serve_unprefetched_late_recheck_path_leaves_the_record_untouched(monkeypatch):
    sig = _deadline_sig()
    sig['real_pnl_source'] = 'paper'
    sig.pop('real_pnl_pending_since', None)
    sig['real_late_check_until'] = (trades.utcnow() + timedelta(hours=3)).isoformat()
    _serve_with_nothing_prefetched(monkeypatch, sig)


def test_serve_unprefetched_plain_pending_path_leaves_the_record_untouched(monkeypatch):
    sig = _sig('real')
    sig['real_pnl_source'] = 'estimate'
    sig['real_pnl_pending_since'] = (trades.utcnow() - timedelta(hours=1)).isoformat()  # well inside the window
    _serve_with_nothing_prefetched(monkeypatch, sig)
