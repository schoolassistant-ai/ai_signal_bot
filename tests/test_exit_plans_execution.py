"""Execution-engine generalization (B6): per-plan TP legs (_tp_legs), the split-too-small
fallback, and rebalance_tp_legs (plan switch while a position is open - cancels stale legs,
restores newly-wanted ones, never touches an already-filled leg). No real network access - every
test mocks binance_execution (be) directly, same convention as test_execution.py."""
from datetime import datetime

import pytest

import binance_execution as be
import binance_live_execution as live_be
import config
import execution
import trades


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])


def _signal(exit_plan=None, step_size=None):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', t0, 100.0, 1.0, 0.5, 'PEPEUSDT',
                            step_size=step_size, exit_plan=exit_plan)
    sig['exec_qty'] = 9.0
    sig['exec_entry_price'] = 100.0
    return sig


TP_DISP = [102.0, 104.0, 106.0]  # tp1, tp2, tp3


# ---------------- _tp_legs: per-plan split ----------------

def test_tp_legs_current_matches_the_original_50_50_tp2_tp3_split():
    sig = _signal(exit_plan='CURRENT')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert [l[0] for l in legs] == ['tp2', 'tp3']
    assert legs[0][1] == pytest.approx(4.5) and legs[0][2] == 104.0
    assert legs[1][1] == pytest.approx(4.5) and legs[1][2] == 106.0


def test_tp_legs_tp1_plan_is_one_full_qty_leg():
    sig = _signal(exit_plan='TP1')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert legs == [('tp1', pytest.approx(9.0), 102.0)]


def test_tp_legs_tp2_plan_splits_half_at_tp1_and_tp2():
    sig = _signal(exit_plan='TP2')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert [l[0] for l in legs] == ['tp1', 'tp2']
    assert legs[0][1] == pytest.approx(4.5) and legs[1][1] == pytest.approx(4.5)


def test_tp_legs_tp3_plan_splits_into_thirds_with_remainder_on_the_last_leg():
    sig = _signal(exit_plan='TP3')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert [l[0] for l in legs] == ['tp1', 'tp2', 'tp3']
    assert sum(l[1] for l in legs) == pytest.approx(9.0)  # no units lost/duplicated to rounding
    for q in (l[1] for l in legs):
        assert q == pytest.approx(3.0)


def test_tp_legs_works_the_same_for_the_live_ctx():
    sig = _signal(exit_plan='TP3')
    sig['live_qty'] = 9.0
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._LIVE_CTX)
    assert [l[0] for l in legs] == ['tp1', 'tp2', 'tp3']


# ---------------- split-too-small fallback ----------------

def test_tp_legs_falls_back_to_a_single_first_level_leg_when_the_split_is_too_small(monkeypatch):
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': 500.0,  # a split leg's notional < this
        'multiplier_up': None, 'multiplier_down': None})
    sig = _signal(exit_plan='TP3')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert legs == [('tp1', pytest.approx(9.0), 102.0)]  # the plan's FIRST level, full qty
    assert sig['exec_tp_split_fallback'] is True


def test_tp_legs_fallback_alerts_once_not_every_call(monkeypatch):
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': 500.0,
        'multiplier_up': None, 'multiplier_down': None})
    sig = _signal(exit_plan='TP3')
    execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    execution._tp_legs(sig, 'PEPEUSDT', 9.0, TP_DISP, execution._TESTNET_CTX)
    assert len(sent) == 1


def test_tp_legs_zero_qty_is_not_a_split_too_small_situation():
    """A signal with no real fill recorded yet (qty<=0, e.g. a bare test fixture or a position
    not yet confirmed) must never trigger the split-too-small fallback/alert - there is nothing
    to protect yet at all; _ensure_tp's own qty<=0 guard silently skips each leg instead."""
    sig = _signal(exit_plan='TP3')
    legs = execution._tp_legs(sig, 'PEPEUSDT', 0.0, TP_DISP, execution._TESTNET_CTX)
    assert [l[0] for l in legs] == ['tp1', 'tp2', 'tp3']  # the plain (all-zero) split, no fallback
    assert not sig.get('exec_tp_split_fallback')


# ---------------- _place_protective_orders: one order per plan leg ----------------

def test_place_protective_orders_places_one_order_per_plan_leg(monkeypatch):
    calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: calls.append(k.get('quantity')) or {'orderId': 1})
    sig = _signal(exit_plan='TP3')
    execution._place_protective_orders(sig, 'PEPEUSDT', 'SELL', 9.0, 98.0, TP_DISP)
    assert len(calls) == 3
    assert sig['exec_tp1_client_id'] and sig['exec_tp2_client_id'] and sig['exec_tp3_client_id']


# ---------------- rebalance_tp_legs: plan switch while open ----------------

def test_rebalance_cancels_a_stale_leg_no_longer_in_the_new_plan(monkeypatch):
    sig = _signal(exit_plan='CURRENT')
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    sig['exit_plan'] = 'TP1'  # switched: only TP1 should remain
    sig['exit_plan_version'] = 1
    cancelled = []
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': sig['exec_tp2_client_id']}, {'clientOrderId': sig['exec_tp3_client_id']}])
    monkeypatch.setattr(be, 'cancel_order', lambda symbol, cid: cancelled.append(cid))
    placed = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(k.get('new_client_order_id')) or {'orderId': 1})

    execution.rebalance_tp_legs(sig, 'PEPEUSDT')

    assert set(cancelled) == {f"{sig['id']}-TP2", f"{sig['id']}-TP3"}
    assert 'exec_tp2_client_id' not in sig and 'exec_tp3_client_id' not in sig
    assert len(placed) == 1 and placed[0] == sig['exec_tp1_client_id']


def test_rebalance_places_a_newly_wanted_leg_that_never_existed_before(monkeypatch):
    sig = _signal(exit_plan='TP1')
    sig['exec_tp1_client_id'] = f"{sig['id']}-TP1"
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': sig['exec_tp1_client_id']}])
    sig['exit_plan'] = 'TP2'  # now wants tp1 (already there) + tp2 (brand new)
    sig['exit_plan_version'] = 1
    placed = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(k.get('new_client_order_id')) or {'orderId': 1})

    execution.rebalance_tp_legs(sig, 'PEPEUSDT')

    assert len(placed) == 1
    assert sig['exec_tp2_client_id'] in placed


def test_rebalance_never_re_places_a_leg_that_already_filled(monkeypatch):
    """A filled TP1 (TP3 plan, price already passed it) is gone from open_orders - but
    _ensure_tp's own query_order check (not just the open_orders bulk list) must recognize the
    FILLED order by its client id and skip re-placing it, never duplicating a real position's
    exit."""
    sig = _signal(exit_plan='TP3')
    sig['exec_tp1_client_id'] = f"{sig['id']}-TP1"  # already filled - absent from open_orders
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': sig['exec_tp2_client_id']}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, cid:
                        {'orderId': 1, 'status': 'FILLED'} if cid == sig['exec_tp1_client_id'] else None)
    placed = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(k.get('new_client_order_id')) or {'orderId': 1})

    execution.rebalance_tp_legs(sig, 'PEPEUSDT')

    assert sig['exec_tp1_client_id'] not in placed  # never re-placed
    assert len(placed) == 1 and placed[0] == sig['exec_tp3_client_id']  # only the genuinely missing leg


def test_rebalance_is_a_noop_when_the_real_orders_already_match_the_plan(monkeypatch):
    sig = _signal(exit_plan='CURRENT')
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': sig['exec_tp2_client_id']}, {'clientOrderId': sig['exec_tp3_client_id']}])
    cancelled, placed = [], []
    monkeypatch.setattr(be, 'cancel_order', lambda symbol, cid: cancelled.append(cid))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(1) or {'orderId': 1})

    execution.rebalance_tp_legs(sig, 'PEPEUSDT')

    assert cancelled == [] and placed == []


# ---------------- client-id versioning: no collision with a cancelled order ----------------

def test_client_id_is_unsuffixed_when_the_plan_was_never_switched(monkeypatch):
    sig = _signal(exit_plan='CURRENT')
    execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 4.5, 104.0, execution._TESTNET_CTX)
    assert sig['exec_tp2_client_id'] == f"{sig['id']}-TP2"  # unchanged format - no version suffix


def test_client_id_gets_a_version_suffix_after_a_plan_switch_to_avoid_reusing_a_cancelled_id(monkeypatch):
    sig = _signal(exit_plan='TP1')
    sig['exit_plan_version'] = 1
    execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp1', 9.0, 102.0, execution._TESTNET_CTX)
    assert sig['exec_tp1_client_id'] == f"{sig['id']}-TP1-1"


# ---------------- stats_text's per-plan breakdown (B7) ----------------

def _closed_result(plan, r, pnl=10.0):
    sig = _signal(exit_plan=plan)
    sig['exec_status'] = 'closed'
    sig['exec_realized_R'] = r
    sig['exec_realized_pnl_usdt'] = pnl
    sig['exec_closed_at'] = trades.utcnow().isoformat()
    return sig


def test_stats_text_includes_a_per_plan_breakdown_when_more_than_one_plan_is_represented():
    st = {'open': [], 'closed': [_closed_result('TP1', 1.0), _closed_result('CURRENT', 2.0)]}
    text = execution.stats_text(st)
    assert trades.EXIT_PLAN_LABELS['TP1'] in text and trades.EXIT_PLAN_LABELS['CURRENT'] in text


def test_stats_text_omits_the_breakdown_when_only_one_plan_is_represented():
    st = {'open': [], 'closed': [_closed_result('CURRENT', 1.0), _closed_result('CURRENT', -1.0)]}
    text = execution.stats_text(st)
    assert trades.EXIT_PLAN_LABELS['TP1'] not in text and trades.EXIT_PLAN_LABELS['TP2'] not in text
