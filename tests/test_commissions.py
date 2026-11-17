"""T0.12: the journal PnL of an exec/live trade must include BOTH commissions (entry + exit) and funding.
Cause 1: the income window started at {p}_opened_at, set AFTER the entry response - the entry COMMISSION row is older.
Cause 2: the first match was final - the exit COMMISSION/FUNDING rows post with a lag and were never picked up.
A fake client filters a fixed row list by [start, end] exactly like Binance, so the window math itself is proven.
No network."""
from datetime import datetime, timedelta, timezone

import pytest

import account_sync
import binance_execution as be
import config
import execution
import journal
import telegram
import trades

T0 = datetime(2026, 1, 1, 10, 0, 0)          # entry order sent
OPEN = T0 + timedelta(seconds=3)             # opened_at (set after the response)
CLOSE = T0 + timedelta(hours=2)              # closed_at


def _ms(dt):
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


class FakeClient:
    INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}

    def __init__(self, rows=None, fail=False):
        self.rows = list(rows or [])
        self.fail = fail
        self.calls = []

    def income_paginated(self, symbol=None, start_ms=None, end_ms=None, page_limit=1000, max_pages=1000):
        self.calls.append((symbol, start_ms, end_ms))
        if self.fail:
            raise RuntimeError('income down')
        return [r for r in self.rows if symbol in (None, r['symbol'])
                and (start_ms is None or r['time'] >= start_ms) and (end_ms is None or r['time'] <= end_ms)]


def _row(t, typ, amt, sym='PEPEUSDT'):
    return {'symbol': sym, 'time': _ms(t), 'incomeType': typ, 'income': str(amt)}


ENTRY_COMM = _row(T0 + timedelta(seconds=1), 'COMMISSION', -0.40)
PNL = _row(CLOSE - timedelta(seconds=5), 'REALIZED_PNL', 10.0)
EXIT_COMM = _row(CLOSE - timedelta(seconds=5), 'COMMISSION', -0.60)
FUNDING = _row(T0 + timedelta(hours=1), 'FUNDING_FEE', -0.25)


def _sig(prefix='live', sent=True, sid='S1', sym='PEPEUSDT', t_open=OPEN, t_close=CLOSE, risk=10.0):
    s = {'id': sid, 'symbol': sym, 'futures': sym, f'{prefix}_status': 'closed',
         f'{prefix}_opened_at': t_open.isoformat(), f'{prefix}_closed_at': t_close.isoformat(),
         f'{prefix}_risk_usd': risk}
    if sent:
        s[f'{prefix}_entry_sent_at'] = (t_open - timedelta(seconds=3)).isoformat()
    return s


@pytest.fixture
def client(monkeypatch):
    c = FakeClient()
    for p in ('exec', 'live'):
        monkeypatch.setitem(journal._RESOLVERS[p], 'client', c)
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(telegram, 'send_long', lambda *a, **k: 1)
    return c


# ---- cause 1: the window must start before the entry fill ----

@pytest.mark.parametrize('prefix', ['exec', 'live'])
def test_entry_commission_is_inside_the_window(client, prefix):
    client.rows = [ENTRY_COMM, PNL, EXIT_COMM]
    sig = _sig(prefix)
    assert journal.resolve_close(sig, prefix, 'PEPEUSDT') is True
    assert sig[f'{prefix}_realized_pnl_usdt'] == pytest.approx(10.0 - 0.40 - 0.60)
    assert sig[f'{prefix}_commission_usdt'] == pytest.approx(-1.0)
    assert sig[f'{prefix}_realized_R'] == pytest.approx(0.9)


def test_legacy_record_without_entry_sent_at_gets_a_short_pad(client):
    client.rows = [ENTRY_COMM, PNL, EXIT_COMM]
    sig = _sig('live', sent=False)
    journal.resolve_close(sig, 'live', 'PEPEUSDT')
    assert sig['live_realized_pnl_usdt'] == pytest.approx(9.0)          # entry commission 2 s before opened_at is caught


def test_legacy_pad_does_not_swallow_the_previous_trades_exit(client):
    prev_exit = _row(OPEN - timedelta(minutes=10), 'COMMISSION', -5.0)  # a different, earlier trade on the same symbol
    client.rows = [prev_exit, ENTRY_COMM, PNL, EXIT_COMM]
    sig = _sig('live', sent=False)
    journal.resolve_close(sig, 'live', 'PEPEUSDT')
    assert sig['live_realized_pnl_usdt'] == pytest.approx(9.0)


def test_funding_is_included_and_stored(client):
    client.rows = [ENTRY_COMM, FUNDING, PNL, EXIT_COMM]
    sig = _sig('live')
    journal.resolve_close(sig, 'live', 'PEPEUSDT')
    assert sig['live_realized_pnl_usdt'] == pytest.approx(8.75)
    assert sig['live_funding_usdt'] == pytest.approx(-0.25)


# ---- cause 2: late rows ----

def _first_match_with_lagging_rows(client, prefix='live'):
    client.rows = [ENTRY_COMM, PNL]                                    # exit COMMISSION not posted yet
    sig = _sig(prefix)
    journal.resolve_close(sig, prefix, 'PEPEUSDT')
    assert sig[f'{prefix}_realized_pnl_usdt'] == pytest.approx(9.6)    # frozen at the partial figure (what master did forever)
    return sig


def test_first_match_sets_a_settle_deadline(client):
    sig = _first_match_with_lagging_rows(client)
    assert datetime.fromisoformat(sig['live_income_settle_until']) == CLOSE + timedelta(minutes=journal.INCOME_SETTLE_MINUTES)


@pytest.mark.parametrize('prefix', ['exec', 'live'])
def test_late_exit_commission_is_picked_up_on_a_later_cycle(client, prefix, monkeypatch):
    sig = _first_match_with_lagging_rows(client, prefix)
    client.rows.append(EXIT_COMM)                                      # the lagging row has now posted
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=20))
    st = {'open': [], 'closed': [sig]}
    journal.resolve_pending(st, send=False)
    assert sig[f'{prefix}_realized_pnl_usdt'] == pytest.approx(9.0)
    assert sig[f'{prefix}_realized_R'] == pytest.approx(0.9)
    assert sig[f'{prefix}_commission_usdt'] == pytest.approx(-1.0)


def test_settling_stops_after_the_deadline_and_never_fetches_again(client, monkeypatch):
    sig = _first_match_with_lagging_rows(client)
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=journal.INCOME_SETTLE_MINUTES + 5))
    client.rows.append(EXIT_COMM)
    journal.resolve_pending(st, send=False)                            # final fetch
    assert sig['live_realized_pnl_usdt'] == pytest.approx(9.0)
    assert 'live_income_settle_until' not in sig
    n = len(client.calls)
    journal.resolve_pending(st, send=False)
    assert len(client.calls) == n                                      # no more income calls for this trade


def test_settling_with_a_failed_fetch_changes_nothing_and_retries(client, monkeypatch):
    sig = _first_match_with_lagging_rows(client)
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=20))
    client.fail = True
    journal.resolve_pending(st, send=False)
    assert sig['live_realized_pnl_usdt'] == pytest.approx(9.6)
    assert 'live_income_settle_until' in sig


def test_settling_is_served_by_the_prefetch_path_not_the_network_under_the_lock(client, monkeypatch):
    sig = _first_match_with_lagging_rows(client)
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=20))
    queries = journal.collect_pending_queries(st)
    assert len(queries) == 1                                           # the settling trade is a candidate
    client.rows.append(EXIT_COMM)
    results = journal.fetch_queries(queries)
    calls = len(client.calls)
    journal.resolve_pending_prefetched(st, results, send=False)
    assert len(client.calls) == calls                                  # applying the results made no network call
    assert sig['live_realized_pnl_usdt'] == pytest.approx(9.0)


def test_a_settled_trade_without_any_commission_row_logs_a_warning(client, monkeypatch, caplog):
    client.rows = [PNL]                                                # gross only: the exact production symptom
    sig = _sig('live')
    journal.resolve_close(sig, 'live', 'PEPEUSDT')
    st = {'open': [], 'closed': [sig]}
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=journal.INCOME_SETTLE_MINUTES + 5))
    with caplog.at_level('WARNING', logger='journal'):
        journal.resolve_pending(st, send=False)
    assert any('no COMMISSION row' in r.getMessage() for r in caplog.records)


# ---- the entry path records the window start ----

def test_entry_records_entry_sent_at_before_the_order(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    seen = {}
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 2.0, 0.5, 'PEPEUSDT')

    def new_order(symbol, side, otype, **k):
        seen['at_order'] = sig.get('exec_entry_sent_at')
        raise RuntimeError('timeout')
    for name, fn in [('new_order', new_order), ('query_order', lambda s, c: None), ('ticker_price', lambda s: 100.0),
                     ('symbol_tradable', lambda s: True), ('set_margin_type', lambda s, m='ISOLATED': None),
                     ('set_leverage', lambda s, l: {}), ('max_leverage_for_notional', lambda s, n: 50),
                     ('position_mode', lambda: False), ('open_orders', lambda s: []), ('position_risk', lambda s=None: []),
                     ('symbol_filters', lambda s: {k: None for k in ('tick_size', 'min_price', 'max_price', 'step_size', 'min_qty',
                                                                     'max_qty', 'min_notional', 'multiplier_up', 'multiplier_down')})]:
        monkeypatch.setattr(be, name, fn)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig, lambda: None)
    assert seen['at_order']                                            # already set when the order call happens
    assert sig['exec_entry_sent_at'] <= trades.utcnow().isoformat()


# ---- the one-off repair ----

def _repair_fixture(client):
    """Two closed live trades on different symbols, both frozen at gross figures; the real rows are all there."""
    s1 = _sig('live', sid='A', sym='PEPEUSDT')
    s2 = _sig('live', sid='B', sym='ETHUSDT', t_open=OPEN + timedelta(days=1), t_close=CLOSE + timedelta(days=1))
    for s, g in ((s1, 10.0), (s2, 20.0)):
        s['live_realized_pnl_usdt'] = g
        s['live_realized_R'] = g / 10.0
        s['live_pnl_source'] = 'binance'
    client.rows = [ENTRY_COMM, PNL, EXIT_COMM,
                   _row(T0 + timedelta(days=1, seconds=1), 'COMMISSION', -1.0, 'ETHUSDT'),
                   _row(CLOSE + timedelta(days=1, seconds=-5), 'REALIZED_PNL', 20.0, 'ETHUSDT'),
                   _row(CLOSE + timedelta(days=1, seconds=-5), 'COMMISSION', -1.5, 'ETHUSDT')]
    return {'open': [], 'closed': [s1, s2]}, s1, s2


def test_repair_dry_run_reports_and_changes_nothing(client):
    st, s1, s2 = _repair_fixture(client)
    rep = journal.repair_costs(st, apply=False)
    assert s1['live_realized_pnl_usdt'] == 10.0 and s2['live_realized_pnl_usdt'] == 20.0
    assert 'live_costs_repaired_at' not in s1
    assert rep['changed'] == 2 and rep['applied'] is False
    assert rep['delta_usd'] == pytest.approx(-1.0 - 2.5)


def test_repair_apply_writes_keeps_the_old_value_and_is_idempotent(client):
    st, s1, s2 = _repair_fixture(client)
    rep = journal.repair_costs(st, apply=True)
    assert rep['applied'] is True and rep['changed'] == 2
    assert s1['live_realized_pnl_usdt'] == pytest.approx(9.0) and s1['live_realized_R'] == pytest.approx(0.9)
    assert s1['live_pnl_before_repair'] == 10.0
    assert s1['live_commission_usdt'] == pytest.approx(-1.0)
    assert s2['live_realized_pnl_usdt'] == pytest.approx(17.5)
    again = journal.repair_costs(st, apply=True)
    assert again['changed'] == 0
    assert s1['live_realized_pnl_usdt'] == pytest.approx(9.0)


def test_repair_leaves_a_trade_alone_when_the_fetch_fails(client):
    st, s1, s2 = _repair_fixture(client)
    client.fail = True
    rep = journal.repair_costs(st, apply=True)
    assert rep['failed'] == 2 and rep['changed'] == 0
    assert s1['live_realized_pnl_usdt'] == 10.0


def test_repair_skips_a_trade_whose_window_overlaps_another_on_the_same_symbol(client):
    st, s1, s2 = _repair_fixture(client)
    s3 = _sig('live', sid='C', sym='PEPEUSDT', t_open=OPEN + timedelta(minutes=30), t_close=CLOSE + timedelta(minutes=30))
    s3['live_realized_pnl_usdt'] = 5.0
    s3['live_pnl_source'] = 'binance'
    st['closed'].append(s3)
    rep = journal.repair_costs(st, apply=True)
    assert rep['ambiguous'] == 2                                       # A and C overlap -> neither is rewritten
    assert s1['live_realized_pnl_usdt'] == 10.0 and s3['live_realized_pnl_usdt'] == 5.0
    assert s2['live_realized_pnl_usdt'] == pytest.approx(17.5)


def test_repair_never_touches_non_binance_sources_or_open_trades(client):
    st, s1, s2 = _repair_fixture(client)
    s1['live_pnl_source'] = 'estimate'
    s2['live_status'] = 'open'
    rep = journal.repair_costs(st, apply=True)
    assert rep['changed'] == 0
    assert s1['live_realized_pnl_usdt'] == 10.0 and s2['live_realized_pnl_usdt'] == 20.0


def test_repair_text_exact(client):
    st, s1, s2 = _repair_fixture(client)
    rep = journal.repair_costs(st, apply=False)
    text = journal.repair_text(rep)
    lines = text.split('\n')
    assert lines[0] == '🧾 إصلاح العمولات (تجربة بدون تنفيذ - ولا حاجة اتغيرت)'
    assert lines[1] == 'صفقات اتفحصت: 2 | هتتغير: 2 | من غير تغيير: 0 | غامضة (تداخل): 0 | فشل الجلب: 0'
    assert lines[2] == 'فرق إجمالي: -3.50$'
    assert lines[3] == 'PEPEUSDT live: +10.00$ → +9.00$ (-1.00$) | عمولات: 2'
    assert lines[4] == 'ETHUSDT live: +20.00$ → +17.50$ (-2.50$) | عمولات: 2'
    assert lines[-1] == 'للتنفيذ الفعلي ابعت: /repair_costs apply'
    applied = journal.repair_text(journal.repair_costs(st, apply=True))
    assert applied.split('\n')[0] == '🧾 إصلاح العمولات (اتنفذ)'
    assert applied.split('\n')[-1] != 'للتنفيذ الفعلي ابعت: /repair_costs apply'


# ---- safety-review follow-ups ----

def test_repair_ignores_a_late_realized_pnl_row_such_as_a_manual_close(client):
    st, s1, s2 = _repair_fixture(client)
    client.rows.append(_row(CLOSE + timedelta(minutes=40), 'REALIZED_PNL', 50.0))      # manual close on the same symbol
    journal.repair_costs(st, apply=True)
    assert s1['live_realized_pnl_usdt'] == pytest.approx(9.0)


def test_settling_skips_a_trade_that_overlaps_another_on_the_same_symbol(client, monkeypatch):
    a = _first_match_with_lagging_rows(client)
    b = _sig('live', sid='B', t_open=CLOSE + timedelta(minutes=3), t_close=CLOSE + timedelta(hours=1))
    b['live_realized_pnl_usdt'], b['live_pnl_source'] = 1.0, 'binance'
    client.rows.append(EXIT_COMM)
    monkeypatch.setattr(trades, 'utcnow', lambda: CLOSE + timedelta(minutes=20))
    journal.resolve_pending({'open': [], 'closed': [a, b]}, send=False)
    assert a['live_realized_pnl_usdt'] == pytest.approx(9.6)           # untouched
    assert 'live_income_settle_until' not in a


def test_repair_command_is_dry_run_by_default_and_apply_saves(monkeypatch):
    import bot
    seen, saves, msgs = [], [], []
    rep = dict(applied=False, rows=[], delta_usd=0.0, checked=0, changed=0, unchanged=0, ambiguous=0, failed=0)

    class _T:
        def __init__(self, target, name=None, daemon=None):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(bot.threading, 'Thread', _T)
    monkeypatch.setattr(bot.journal, 'repair_costs', lambda st, apply=False: seen.append(apply) or dict(rep, applied=apply))
    monkeypatch.setattr(bot, '_safe_save', lambda *a, **k: saves.append(1))
    monkeypatch.setattr(bot.telegram, 'send', lambda t, *a, **k: msgs.append(t) or 1)
    monkeypatch.setattr(bot.telegram, 'send_long', lambda t, *a, **k: msgs.append(t) or 1)
    bot.handle_message({'text': '/repair_costs'})
    assert seen == [False] and saves == []
    assert msgs[0] == '🧾 بفحص العمولات الحقيقية... (تجربة بدون تنفيذ)'
    bot.handle_message({'text': '/repair_costs apply'})
    assert seen == [False, True] and saves == [1]
    assert msgs[2] == '🧾 بفحص العمولات الحقيقية... (تنفيذ فعلي)'


# ---- T0.12b: the exit commission was dropped by the income client's own de-duplication ----
# A closing fill's REALIZED_PNL and COMMISSION rows share the same tranId (the trade id) and the same time; the paginator de-duplicated on
# (tranId, time) only, so the second of the two rows (the exit COMMISSION) vanished. The entry fill has no REALIZED_PNL row, so only the
# ENTRY commission ever survived.

def _fill_rows(sym='HBARUSDT'):
    t_in, t_out = _ms(T0 + timedelta(seconds=1)), _ms(CLOSE - timedelta(seconds=5))
    return [
        {'symbol': sym, 'incomeType': 'COMMISSION', 'income': '-0.0590', 'asset': 'USDT', 'time': t_in, 'tranId': 111, 'info': '111'},
        {'symbol': sym, 'incomeType': 'REALIZED_PNL', 'income': '1.2000', 'asset': 'USDT', 'time': t_out, 'tranId': 222, 'info': '222'},
        {'symbol': sym, 'incomeType': 'COMMISSION', 'income': '-0.0580', 'asset': 'USDT', 'time': t_out, 'tranId': 222, 'info': '222'},
    ]


@pytest.mark.parametrize('mod', ['binance_account', 'binance_execution', 'binance_live_execution'])
def test_income_paginated_keeps_the_commission_row_that_shares_tranid_and_time_with_realized_pnl(mod, monkeypatch):
    m = __import__(mod)
    rows = _fill_rows()
    monkeypatch.setattr(m, 'income', lambda symbol=None, start_ms=None, end_ms=None, limit=1000: list(rows))
    got = m.income_paginated(symbol='HBARUSDT', start_ms=0, end_ms=2 ** 60)
    assert sorted(r['incomeType'] for r in got) == ['COMMISSION', 'COMMISSION', 'REALIZED_PNL']


@pytest.mark.parametrize('mod', ['binance_account', 'binance_execution', 'binance_live_execution'])
def test_income_paginated_still_drops_a_row_repeated_across_two_pages(mod, monkeypatch):
    m = __import__(mod)
    rows = _fill_rows()
    pages = [[rows[0], rows[1]], [rows[1], rows[2]]]                       # the boundary row (rows[1]) comes back on both pages
    monkeypatch.setattr(m, 'income', lambda symbol=None, start_ms=None, end_ms=None, limit=1000: pages.pop(0) if pages else [])
    got = m.income_paginated(symbol='HBARUSDT', start_ms=0, end_ms=2 ** 60, page_limit=2)
    assert [r['tranId'] for r in got] == [111, 222, 222]


def test_hbar_like_trade_gets_both_commissions_through_the_real_paginator(monkeypatch):
    import binance_live_execution as lbe
    rows = _fill_rows()
    monkeypatch.setattr(lbe, 'income', lambda symbol=None, start_ms=None, end_ms=None, limit=1000:
                        [r for r in rows if start_ms <= r['time'] <= end_ms])
    monkeypatch.setitem(journal._RESOLVERS['live'], 'client', lbe)
    sig = _sig('live', sym='HBARUSDT')
    journal.resolve_close(sig, 'live', 'HBARUSDT')
    assert sig['live_realized_pnl_usdt'] == pytest.approx(1.2 - 0.059 - 0.058)
    assert sig['live_commission_usdt'] == pytest.approx(-0.117)


def test_repair_reports_the_commission_row_count_per_trade(client):
    client.rows = [ENTRY_COMM, PNL, EXIT_COMM]
    sig = _sig('live')
    sig['live_realized_pnl_usdt'], sig['live_realized_R'], sig['live_pnl_source'] = 10.0, 1.0, 'binance'
    rep = journal.repair_costs({'open': [], 'closed': [sig]}, apply=False)
    assert rep['rows'][0]['ncomm'] == 2
    assert journal.repair_text(rep).split('\n')[3] == 'PEPEUSDT live: +10.00$ → +9.00$ (-1.00$) | عمولات: 2'


def test_repair_rows_lists_every_income_row_and_the_window(client):
    client.rows = [ENTRY_COMM, PNL, EXIT_COMM, FUNDING]
    for r in client.rows:
        r['asset'] = 'USDT'
    sig = _sig('live')
    sig['live_realized_pnl_usdt'], sig['live_pnl_source'] = 10.0, 'binance'
    text = journal.repair_rows_text({'open': [], 'closed': [sig]}, 'pepeusdt')
    lines = text.split('\n')
    assert lines[0] == '🔎 صفوف الدخل - PEPEUSDT (آخر 3 صفقات)'
    assert lines[1] == 'live S1: من 2026-01-01T10:00:00 إلى 2026-01-01T13:00:00 (UTC) | 4 صف'
    assert lines[2] == '  2026-01-01 10:00:01 COMMISSION USDT -0.4'
    assert lines[3] == '  2026-01-01 11:00:00 FUNDING_FEE USDT -0.25'
    assert lines[4] == '  2026-01-01 11:59:55 REALIZED_PNL USDT 10.0'
    assert lines[5] == '  2026-01-01 11:59:55 COMMISSION USDT -0.6'
    assert journal.repair_rows_text({'open': [], 'closed': [sig]}, 'ETHUSDT') == '🔎 صفوف الدخل - ETHUSDT: مفيش صفقات لايف/تستنت مقفولة على العملة دي'


def test_repair_rows_command_only_lists_and_never_repairs(monkeypatch):
    import bot
    calls, msgs = [], []

    class _T:
        def __init__(self, target, name=None, daemon=None):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(bot.threading, 'Thread', _T)
    monkeypatch.setattr(bot.journal, 'repair_rows_text', lambda st, sym, *a, **k: calls.append(('rows', sym)) or 'LISTING')
    monkeypatch.setattr(bot.journal, 'repair_costs', lambda st, apply=False: calls.append(('repair', apply)) or {})
    monkeypatch.setattr(bot, '_safe_save', lambda *a, **k: calls.append(('save',)))
    monkeypatch.setattr(bot.telegram, 'send', lambda t, *a, **k: msgs.append(t) or 1)
    monkeypatch.setattr(bot.telegram, 'send_long', lambda t, *a, **k: msgs.append(t) or 1)
    bot.handle_message({'text': '/repair_costs apply rows hbarusdt'})              # both words: the listing wins, nothing is written
    assert calls == [('rows', 'HBARUSDT')] and msgs[-1] == 'LISTING'


def test_repair_rows_reports_a_failed_fetch_without_the_error_text(client):
    class Boom(FakeClient):
        def income_paginated(self, *a, **k):
            raise RuntimeError('https://secret.example/?key=abc')
    b = Boom()
    import journal as J
    J._RESOLVERS['live']['client'] = b
    sig = _sig('live')
    text = journal.repair_rows_text({'open': [], 'closed': [sig]}, 'PEPEUSDT')
    assert text.split('\n')[1] == 'live S1: فشل جلب الدخل (RuntimeError)' and 'secret' not in text


def test_two_entry_fills_and_two_exit_fills_sum_all_four_commissions(monkeypatch):
    """HBAR-like: the entry filled in 2 pieces and the exit in 2 pieces -> 4 COMMISSION rows (+ 2 REALIZED_PNL rows sharing the exit tranIds)."""
    import binance_live_execution as lbe
    t = lambda s: _ms(T0 + timedelta(seconds=s))
    rows = [
        {'symbol': 'HBARUSDT', 'incomeType': 'COMMISSION', 'income': '-0.0300', 'asset': 'USDT', 'time': t(1), 'tranId': 11},
        {'symbol': 'HBARUSDT', 'incomeType': 'COMMISSION', 'income': '-0.0290', 'asset': 'USDT', 'time': t(1), 'tranId': 12},
        {'symbol': 'HBARUSDT', 'incomeType': 'REALIZED_PNL', 'income': '0.7000', 'asset': 'USDT', 'time': t(7000), 'tranId': 21},
        {'symbol': 'HBARUSDT', 'incomeType': 'COMMISSION', 'income': '-0.0290', 'asset': 'USDT', 'time': t(7000), 'tranId': 21},
        {'symbol': 'HBARUSDT', 'incomeType': 'REALIZED_PNL', 'income': '0.5000', 'asset': 'USDT', 'time': t(7000), 'tranId': 22},
        {'symbol': 'HBARUSDT', 'incomeType': 'COMMISSION', 'income': '-0.0290', 'asset': 'USDT', 'time': t(7000), 'tranId': 22},
    ]
    monkeypatch.setattr(lbe, 'income', lambda symbol=None, start_ms=None, end_ms=None, limit=1000:
                        [r for r in rows if start_ms <= r['time'] <= end_ms])
    monkeypatch.setitem(journal._RESOLVERS['live'], 'client', lbe)
    sig = _sig('live', sym='HBARUSDT')
    sig['live_realized_pnl_usdt'], sig['live_realized_R'], sig['live_pnl_source'] = 1.2, 0.12, 'binance'
    rep = journal.repair_costs({'open': [], 'closed': [sig]}, apply=True)
    assert rep['rows'][0]['ncomm'] == 4
    assert sig['live_commission_usdt'] == pytest.approx(-0.1170)
    assert sig['live_realized_pnl_usdt'] == pytest.approx(1.2 - 0.117)
