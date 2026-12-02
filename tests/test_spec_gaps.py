"""Phase 0 SPEC gap tests (SPEC_TRACE.md): pins of rules that had no test. TEST-ONLY branch: no production code changes. No network.
E1 the 0.3R entry skip boundary (and that a favourable move is NOT skipped while SIZE_AT_PRICE_NOW is off); D1 the daily limit counts CLOSED trades only;
Q3 the equity baseline is written only by its two allowed paths; T2 a live close message is loud; B-1 the broadcast field allow-list."""
import ast
import glob
import os
import re
from datetime import timedelta

import pytest

import binance_execution as be
import broadcast
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401  (autouse mocks for the testnet module + signal builder)

T, L = execution._TESTNET_CTX, execution._LIVE_CTX
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _enter_at(monkeypatch, frac_of_r):
    """A LONG testnet entry with the price `frac_of_r` x R above (+) / below (-) the signal entry. Returns (sig, [qty sent])."""
    sig = _signal()
    e, sl, _ = trades._futures_anchor(sig)
    sent = []
    monkeypatch.setattr(be, 'ticker_price', lambda s: e + frac_of_r * abs(e - sl))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: sent.append(k.get('quantity')) or {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))})
    execution._execute_entry({'open': [sig], 'closed': []}, sig, None, T)
    return sig, sent


# ---------------- E1 ----------------

def test_e1_an_adverse_move_just_past_the_bound_is_skipped(monkeypatch):
    sig, sent = _enter_at(monkeypatch, -(config.ENTRY_PRICE_MOVE_SKIP_R + 0.02))
    assert sig['exec_status'] == 'skipped_price_move' and sent == []


def test_e1_an_adverse_move_just_inside_the_bound_enters(monkeypatch):
    sig, sent = _enter_at(monkeypatch, -(config.ENTRY_PRICE_MOVE_SKIP_R - 0.02))
    assert sig['exec_status'] != 'skipped_price_move' and sent


def test_e1_a_favourable_move_is_never_skipped_with_the_flag_off(monkeypatch):
    # documents review B4: without SIZE_AT_PRICE_NOW the move in our favour is unbounded and the qty is NOT re-sized
    assert config.SIZE_AT_PRICE_NOW is False
    _, base = _enter_at(monkeypatch, 0.0)
    sig, far = _enter_at(monkeypatch, 3.0)
    assert sig['exec_status'] != 'skipped_price_move' and far == base


# ---------------- D1 ----------------

def _closed(R, when, status='closed'):
    return {'id': f'c{R}{when}', 'symbol': 'XUSDT', 'live_status': status, 'live_realized_R': R, 'live_closed_at': when.isoformat()}


def test_d1_the_daily_limit_sums_closed_trades_of_the_utc_day(monkeypatch):
    now = trades.utcnow()
    st = {'open': [], 'closed': [_closed(-1.6, now), _closed(-1.5, now)]}
    blocked, reason = execution.live_daily_loss_blocked(st)
    assert blocked is True and reason


def test_d1_open_risk_and_yesterdays_losses_do_not_count(monkeypatch):
    """SPEC D1: the worst day is about the limit in CLOSED R plus the risk of positions still open - open positions are NOT counted."""
    now = trades.utcnow()
    open_trade = {'id': 'o1', 'symbol': 'YUSDT', 'live_status': 'open', 'live_realized_R': None, 'live_qty': 5.0}
    old = _closed(-9.0, now - timedelta(days=1, hours=1))
    st = {'open': [open_trade] * 5, 'closed': [old, _closed(-0.5, now)]}
    assert execution.live_daily_realized_R(st) == pytest.approx(-0.5)
    assert execution.live_daily_loss_blocked(st) == (False, None)


# ---------------- Q3 ----------------

def test_q3_the_equity_baseline_is_written_only_by_its_two_allowed_paths():
    src = open(os.path.join(ROOT, 'execution.py'), encoding='utf-8').read()
    writers = set()

    class V(ast.NodeVisitor):
        stack = []

        def visit_FunctionDef(self, n):
            self.stack.append(n.name); self.generic_visit(n); self.stack.pop()

        def _check(self, targets):
            for t in targets:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value in ('live_equity_baseline', 'live_equity_baseline_source'):
                    writers.add(self.stack[-1] if self.stack else '<module>')

        def visit_Assign(self, n):
            self._check(n.targets); self.generic_visit(n)

        def visit_AugAssign(self, n):
            self._check([n.target]); self.generic_visit(n)
    V().visit(ast.parse(src))
    assert writers == {'live_snapshot_equity_baseline', 'live_adjust_baseline_for_transfers'}, writers
    for f in glob.glob(os.path.join(ROOT, '*.py')):                          # no other module assigns it either
        if os.path.basename(f) == 'execution.py':
            continue
        text = open(f, encoding='utf-8', errors='replace').read()
        assert not re.search(r"\[\s*['\"]live_equity_baseline['\"]\s*\]\s*[+\-]?=(?!=)", text), os.path.basename(f)


# ---------------- T2 ----------------

@pytest.mark.parametrize('silent', [False, True])
def test_t2_the_close_message_is_quiet_only_when_the_caller_says_so(monkeypatch, silent):
    seen = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: seen.append(getattr(telegram._quiet, 'v', False)) or 1)
    execution._send_close_message(L, 'closed', {'id': 'T1'}, silent)
    assert seen == [silent]


def test_t2_ahmeds_decision_2026_11_27_every_live_close_message_rings():
    src = open(os.path.join(ROOT, 'execution.py'), encoding='utf-8').read()
    assert re.search(r"^\s*silent = False\b.*2026-11-27", src, re.M), "_finalize_close must keep silent = False (Ahmed 2026-11-27)"


# ---------------- B-1 ----------------

def test_b1_the_broadcast_view_allow_list_is_pinned():
    assert broadcast._VIEW_KEYS == ('id', 'symbol', 'futures', 'side', 'entry', 'sl', 'tick', 'price_scale', 'entry_fut', 'entry_time', 'exit_plan'), \
        'a new field in the broadcast view needs a deliberate decision (SPEC B-1): update this test AND SPEC.md together'


def test_b1_the_view_never_carries_account_fields():
    sig = _signal()
    sig.update(live_qty=5.0, live_status='open', exec_qty=1.0, user_status='taken', balance=1234.5, live_realized_pnl_usdt=9.9, mode='AUTO')
    v = broadcast._view(sig)
    assert set(v) == set(broadcast._VIEW_KEYS) | {'tp'}
    assert not any(k.startswith(('live_', 'exec_', 'user_')) or k in ('balance', 'mode') for k in v)
