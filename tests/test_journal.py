"""journal.py core (A1-A3): the real-Binance-income window match (pagination + strict time
bounds, via a fake client that filters a fixed row list exactly like a real Binance response
would), the pending/retry bookkeeping (resolve_close/resolve_pending), and roi_pct/account_pct.
No real network access - every test uses a fake client object, never binance_account/
binance_execution/binance_live_execution themselves."""
from datetime import datetime, timedelta, timezone

import pytest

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
