"""execution.py: the testnet order-execution engine. No real network access - every test mocks
binance_execution (be)'s functions directly. Telegram is always DRY_RUN (conftest.py)."""
from datetime import datetime, timedelta

import pytest

import account_sync
import binance_execution as be
import config
import execution
import trades


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)       # risk_usd = 10.0
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 0.3)
    execution._blocked['hedge'] = False
    execution._last_stream_reconcile['t'] = 0.0
    # sensible defaults so a test only needs to override what it cares about
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    # Sizing must use phase-1's real-account balance resolution, not the testnet demo wallet - see
    # the dedicated tests below. be.balance() is deliberately left UNMOCKED (and unused) here: if
    # execution.py ever called it again for sizing, these tests would start hitting a real
    # function with no credentials and fail loudly instead of silently passing.
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.0',
                                                          'executedQty': str(k.get('quantity', a[3] if len(a) > 3 else 1))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: 0.0)


def _signal(side='LONG', entry=100.0, atr=1.0, futures=None, symbol='PEPEUSDT', base='PEPE',
           price_scale=1, step_size=None, entry_fut=None, tick=0.01):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal(symbol, base, tick, side, t0, entry, atr, 0.5, futures or symbol,
                            step_size=step_size, price_scale=price_scale, entry_fut=entry_fut)
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 7
    return sig


def _position(amt):
    return [{'symbol': 'X', 'position_side': 'BOTH', 'position_amt': amt, 'entry_price': 100.0,
            'mark_price': 100.0, 'liquidation_price': 90.0, 'leverage': 10, 'margin_type': 'ISOLATED',
            'unrealized_pnl': 0.0, 'update_time': 1}]


# ---------------- 0) sizing uses the REAL account's balance, not the testnet demo wallet ----------------

def test_entry_sizing_uses_account_sync_balance_not_the_demo_wallet(monkeypatch):
    """Testnet must size exactly like the real account would: account_sync.get_balance_for_sizing
    (phase 1's live balance, falling back to ACCOUNT_BALANCE) - never binance_execution.balance()
    (the testnet demo wallet, typically a large fake balance that would mask real-world
    min-notional/step-size skips)."""
    demo_balance_calls = []
    monkeypatch.setattr(be, 'balance', lambda: demo_balance_calls.append(1) or
                        {'wallet_balance': 999_999.0, 'available_balance': 999_999.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (37.0, 'env'))  # a small real balance
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)  # risk_usd = 37 * 1% = 0.37
    seen_qty = {}

    def fake_new_order(*a, **k):
        if k.get('new_client_order_id', '').endswith('-E'):
            seen_qty['entry'] = k.get('quantity')
        return {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    sig = _signal(entry=100.0, atr=2.0)  # dist=4 -> qty = 0.37/4 = 0.0925
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert demo_balance_calls == []  # the testnet wallet balance was never even fetched
    assert sig['exec_balance_source'] == 'env'
    assert seen_qty['entry'] == pytest.approx(37.0 * 0.01 / 4.0)


def test_entry_sizing_falls_back_to_env_balance_when_the_real_account_is_unavailable(monkeypatch):
    """account_sync.get_balance_for_sizing already falls back to ACCOUNT_BALANCE on its own (see
    its own tests) - this just proves execution.py propagates whatever it returns, including the
    fallback, straight into sizing."""
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (config.ACCOUNT_BALANCE, 'env'))
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 500.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    seen_qty = {}

    def fake_new_order(*a, **k):
        if k.get('new_client_order_id', '').endswith('-E'):
            seen_qty['entry'] = k.get('quantity')
        return {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_balance_source'] == 'env'
    assert seen_qty['entry'] == pytest.approx(500.0 * 0.01 / 4.0)


# ---------------- entry-fill robustness (bugs found by the real testnet e2e run) ----------------

def test_ack_response_with_zero_executed_qty_falls_back_to_position_risk(monkeypatch):
    """Reproduces the real bug: the default ACK response reports executedQty "0" (and avgPrice
    "0") even though the order genuinely filled and opened a real position. The entry must use
    positionRisk as the source of truth for fill size/price instead of trusting the response."""
    calls = {'n': 0}

    def position_risk(symbol=None):
        calls['n'] += 1
        if calls['n'] == 1:
            return []  # pre-entry "already open?" check: nothing yet
        return _position(0.0925)  # post-entry check: the real fill, entry_price=100.0
    monkeypatch.setattr(be, 'position_risk', position_risk)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'status': 'NEW',
                                                          'avgPrice': '0', 'executedQty': '0'})
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'open'
    assert sig['exec_qty'] == pytest.approx(0.0925)
    assert sig['exec_entry_price'] == 100.0


def test_zero_fill_with_no_real_position_either_marks_a_genuine_error(monkeypatch):
    """If the response says zero AND positionRisk shows nothing either, that's a real failure
    (not a reporting quirk) - must not fabricate a fill."""
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'status': 'NEW',
                                                          'avgPrice': '0', 'executedQty': '0'})
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)  # must not raise

    assert sig['exec_status'] == 'error'


def test_existing_position_blocks_a_second_entry_and_adopts_it(monkeypatch):
    """2d/safety: never send a second entry when a real position already exists for the symbol -
    adopt it instead."""
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(1.5))  # already open
    algo_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 1})
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    entry_calls = [c for c in new_order_calls if c.get('new_client_order_id', '').endswith('-E')]
    assert entry_calls == []  # no second entry was ever placed
    assert sig['exec_status'] == 'open'
    assert sig['exec_qty'] == 1.5
    assert len(algo_calls) == 1  # SL is still placed for the adopted position


def test_entry_request_asks_for_result_response_type(monkeypatch):
    captured = {}

    def fake_new_order(*a, **k):
        captured.update(k)
        return {'orderId': 1, 'avgPrice': '100.0', 'executedQty': '2.5'}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert captured.get('new_order_resp_type') == 'RESULT'


def test_tp_quantity_rounding_to_zero_is_logged_and_skipped_keeping_sl_only(monkeypatch, caplog):
    """A TP order must never be sent with qty <= 0 (Binance rejects it with -4003) - log it and
    keep the SL only."""
    algo_calls = []
    order_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 1})
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(k) or
                        {'orderId': 1, 'avgPrice': '100.0', 'executedQty': '0.05'})  # a tiny fill
    sig = _signal(entry=100.0, atr=2.0, step_size=1.0)  # half of 0.05 rounds to 0 at step 1.0
    st = {'open': [sig], 'closed': []}

    with caplog.at_level('WARNING'):
        execution.on_signal_sent(st, sig)

    assert len(algo_calls) == 1  # SL still placed
    tp_calls = [c for c in order_calls if '-TP' in c.get('new_client_order_id', '')]
    assert tp_calls == []  # no TP order was ever sent
    assert any('rounds to zero' in r.message for r in caplog.records)


# ---------------- 1) happy path to TP3 ----------------

def test_happy_path_entry_then_tp3_close(monkeypatch):
    calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: calls.append(('order', a, k)) or
                        {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity', 1.0))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: calls.append(('algo', a, k)) or
                        {'algoId': 1, 'algoStatus': 'NEW'})
    sig = _signal(entry=100.0, atr=2.0)  # sl=96, tp=[102,104,106]
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'open'
    assert sig['exec_entry_price'] == 100.0
    assert sig['exec_sl_client_algo_id'] == f"{sig['id']}-SL"
    assert sig['exec_tp2_client_id'] == f"{sig['id']}-TP2"
    assert sig['exec_tp3_client_id'] == f"{sig['id']}-TP3"
    algo_calls = [c for c in calls if c[0] == 'algo']
    assert len(algo_calls) == 1  # one SL algo order
    order_calls = [c for c in calls if c[0] == 'order']
    assert len(order_calls) == 3  # entry + TP2 + TP3

    # TP3 fires on testnet: position goes to 0
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: 30.0)

    execution.reconcile(st)

    assert sig['exec_status'] == 'closed'
    assert sig['exec_realized_pnl_usdt'] == 30.0
    assert sig['exec_realized_R'] == pytest.approx(3.0)  # 30 / risk_usd(10)


# ---------------- 2) TP2 then SL ----------------

def test_tp2_event_does_not_cancel_orders_but_sl_event_does(monkeypatch):
    cancel_calls = []
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(symbol))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}

    execution.on_bot_event(st, sig, {'kind': 'tp2', 'price': 104.0, 'text': ''})
    assert cancel_calls == []

    execution.on_bot_event(st, sig, {'kind': 'sl', 'price': 96.0, 'text': ''})
    assert len(cancel_calls) == 2  # algo + plain orders cancelled


# ---------------- 3) SL straight away ----------------

def test_sl_immediately_after_entry_finalizes_with_negative_pnl(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}
    execution.on_signal_sent(st, sig)
    assert sig['exec_status'] == 'open'

    execution.on_bot_event(st, sig, {'kind': 'sl', 'price': 96.0, 'text': ''})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: -10.0)
    execution.reconcile(st)

    assert sig['exec_status'] == 'closed'
    assert sig['exec_realized_R'] == pytest.approx(-1.0)


# ---------------- 4) 48h exit ----------------

def test_48h_exit_closes_remainder_with_reduce_only_market_and_cancels_orders(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 5.0
    st = {'open': [sig], 'closed': []}
    close_calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(5.0))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append((a, k)) or {})
    cancel_calls = []
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(symbol))

    execution.on_bot_event(st, sig, {'kind': 'time', 'price': 101.0, 'text': ''})

    assert len(close_calls) == 1
    args, kwargs = close_calls[0]
    assert kwargs.get('reduce_only') is True
    assert kwargs.get('quantity') == 5.0
    assert args[1] == 'SELL'  # closing a LONG
    assert len(cancel_calls) == 2
    assert sig['exec_close_reason'] == 'time'


# ---------------- 5) timeout on entry: no double entry ----------------

def test_entry_timeout_checks_by_client_order_id_before_retrying_never_double_enters(monkeypatch):
    new_order_calls = []

    def flaky_new_order(*a, **k):
        new_order_calls.append((a, k))
        raise RuntimeError('timeout')
    monkeypatch.setattr(be, 'new_order', flaky_new_order)
    # pre-check (call 1): not placed yet -> proceeds to place, which times out.
    # post-failure check (call 2): the order actually DID go through on Binance's side.
    query_calls = {'n': 0}

    def query_order(symbol, client_id):
        query_calls['n'] += 1
        if query_calls['n'] == 1:
            return None
        return {'orderId': 9, 'avgPrice': '100.0', 'executedQty': '1.0'}
    monkeypatch.setattr(be, 'query_order', query_order)
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    entry_calls = [c for c in new_order_calls if c[1].get('new_client_order_id', '').endswith('-E')]
    assert len(entry_calls) == 1  # the ENTRY was placed exactly once (TP2/TP3 attempts are separate)
    assert sig['exec_status'] == 'open'  # recovered via the post-failure clientOrderId lookup


def test_entry_already_placed_is_never_re_placed(monkeypatch):
    """The pre-entry idempotency check finds an existing order for this clientOrderId - new_order
    for the ENTRY must never be called at all (TP2/TP3 protective orders are still placed
    normally afterward, regardless of whether the entry was fresh or idempotently recovered)."""
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'orderId': 9, 'avgPrice': '99.5',
                                                                       'executedQty': '1.0'})
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    entry_calls = [c for c in new_order_calls if c.get('new_client_order_id', '').endswith('-E')]
    assert entry_calls == []
    assert sig['exec_entry_price'] == 99.5


def test_entry_timeout_with_order_truly_not_found_marks_error_not_a_blind_retry(monkeypatch):
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('timeout')))
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)  # genuinely never placed
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)  # must not raise

    assert sig['exec_status'] == 'error'


# ---------------- 6) partial fill ----------------

def test_partial_fill_sizes_protective_orders_off_the_actual_filled_quantity(monkeypatch):
    protective_qtys = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: protective_qtys.append(k.get('quantity')) or
                        {'orderId': 1, 'avgPrice': '100.0', 'executedQty': '4.0'})  # requested 2.5, only 4.0 filled
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_qty'] == 4.0
    # protective_qtys[0] is the entry call's own quantity (the requested size); the TP2/TP3 calls
    # that follow must be sized off the ACTUAL filled 4.0, i.e. halves of 4.0, not the request.
    tp_qtys = protective_qtys[1:]
    assert sum(tp_qtys) == pytest.approx(4.0)


# ---------------- 7) insufficient-margin error ----------------

def test_insufficient_margin_error_marks_error_and_skips_protective_orders(monkeypatch):
    algo_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(
        be.BinanceAPIError(-2019, 'Margin is insufficient.')))
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)  # must not raise

    assert sig['exec_status'] == 'error'
    assert algo_calls == []  # never reached protective-order placement


# ---------------- 8) missing SL restored by the reconciler ----------------

def test_reconcile_restores_a_missing_sl_and_sends_an_urgent_alert(monkeypatch):
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    algo_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 2})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(5.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])  # SL missing!
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)

    assert len(algo_calls) == 1
    assert algo_calls[0]['close_position'] is True
    assert any('URGENT' in t for t in sent)


def test_reconcile_does_nothing_when_sl_is_present(monkeypatch):
    algo_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(5.0))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sig['exec_sl_client_algo_id']}])
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)

    assert algo_calls == []


# ---------------- 9) orphan-order cleanup ----------------

def test_reconcile_cancels_orphan_orders_once_the_position_is_gone(monkeypatch):
    cancel_calls = []
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(('algo', symbol)))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(('plain', symbol)))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])  # position already gone
    sig = _signal(entry=100.0, atr=2.0, futures='PEPEUSDT')
    sig['exec_status'] = 'open'
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)

    assert ('algo', 'PEPEUSDT') in cancel_calls
    assert ('plain', 'PEPEUSDT') in cancel_calls
    assert sig['exec_status'] == 'closed'


def test_reconcile_never_touches_a_position_not_opened_by_the_bot(monkeypatch):
    """A symbol with no tracked signal at all must never be inspected/cancelled by reconcile()."""
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or [])
    st = {'open': [], 'closed': []}  # nothing tracked

    execution.reconcile(st)

    assert calls == []  # reconcile never even looked at any symbol


def test_reconcile_fails_safe_when_open_algo_orders_itself_errors(monkeypatch):
    """The algoOpenOrders GET path was inferred by REST convention, not independently confirmed
    in the docs (see binance_execution.py's module docstring) - if it 404s/errors, reconcile must
    fail SAFE: never cancel or re-place the SL just because the LISTING call failed, never raise,
    never send a Telegram message, and log exactly one clear error for that reconcile pass."""
    algo_write_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_write_calls.append(k))
    monkeypatch.setattr(be, 'cancel_algo_order', lambda *a, **k: algo_write_calls.append(('cancel', a, k)))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(5.0))  # position still open
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(
        be.BinanceAPIError(-2014, 'API-key format invalid.')))  # simulates a bad/404'd endpoint
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # must not raise

    assert algo_write_calls == []       # no SL cancel, no SL re-place - the write side was never touched
    assert sent == []                   # no Telegram spam
    assert sig['exec_status'] == 'open'  # left exactly as-is, to be retried on the next reconcile


def test_reconcile_retries_cleanly_on_the_next_pass_once_the_listing_call_recovers(monkeypatch):
    """Confirms the failure above is transient, not a stuck/poisoned state: once open_algo_orders
    starts working again, the very next reconcile() call behaves completely normally."""
    calls = {'n': 0}

    def flaky_open_algo_orders(symbol):
        calls['n'] += 1
        if calls['n'] == 1:
            raise be.BinanceAPIError(-2014, 'API-key format invalid.')
        return [{'clientAlgoId': 'SIG-SL'}]
    monkeypatch.setattr(be, 'open_algo_orders', flaky_open_algo_orders)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(5.0))
    algo_write_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_write_calls.append(k))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = 'SIG-SL'
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # pass 1: listing fails -> no-op
    execution.reconcile(st)  # pass 2: listing recovers, SL is present -> still no-op (nothing broken)

    assert algo_write_calls == []
    assert sig['exec_status'] == 'open'


# ---------------- 10) Hedge-mode refusal ----------------

def test_startup_check_blocks_all_trading_in_hedge_mode(monkeypatch):
    monkeypatch.setattr(be, 'position_mode', lambda: True)  # Hedge
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    execution.startup_check()
    assert execution._blocked['hedge'] is True
    assert any('Hedge' in t for t in sent)

    order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(1))
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}
    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'blocked_hedge'
    assert order_calls == []


def test_startup_check_clears_the_block_in_one_way_mode():
    execution._blocked['hedge'] = True
    execution.startup_check()
    assert execution._blocked['hedge'] is False


# ---------------- 11) the live-URL guard, exercised end to end via the engine's own base ----------------

def test_engine_never_targets_a_non_testnet_base():
    """execution.py never passes an explicit `base` to any binance_execution call - so every
    write it makes goes through the default (testnet) base, and the guard in binance_execution.py
    would catch it immediately if that ever changed."""
    import inspect
    src = inspect.getsource(execution)
    assert 'FUTURES_BASE' not in src  # the live base is never even named in this module


# ---------------- 12) /panic ----------------

def test_panic_closes_all_tracked_positions_and_cancels_orders(monkeypatch):
    close_calls, cancel_calls = [], []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(3.0))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append((a, k)) or {})
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(symbol))
    sig1 = _signal(symbol='AAAUSDT', base='AAA', futures='AAAUSDT', entry=100.0, atr=2.0)
    sig1['exec_status'] = 'open'
    sig2 = _signal(side='SHORT', symbol='BBBUSDT', base='BBB', futures='BBBUSDT', entry=50.0, atr=1.0)
    sig2['exec_status'] = 'open'
    st = {'open': [sig1, sig2], 'closed': []}

    closed = execution.panic(st)

    assert set(closed) == {'AAAUSDT', 'BBBUSDT'}
    assert len(close_calls) == 2
    assert len(cancel_calls) == 4  # 2 symbols x (algo + plain)
    assert sig1['exec_close_reason'] == 'panic'
    assert sig2['exec_close_reason'] == 'panic'


def test_panic_does_not_touch_a_manual_or_untracked_position(monkeypatch):
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(symbol) or [])
    st = {'open': [], 'closed': []}  # nothing tracked -> no symbol should even be queried

    closed = execution.panic(st)

    assert closed == []
    assert calls == []


# ---------------- 13) a 1000x symbol ----------------

def test_1000x_symbol_uses_the_futures_symbol_and_scaled_sizing_throughout(monkeypatch):
    order_symbols = []
    algo_symbols = []
    monkeypatch.setattr(be, 'new_order', lambda symbol, *a, **k: order_symbols.append(symbol) or
                        {'orderId': 1, 'avgPrice': '18.0', 'executedQty': str(k.get('quantity', 1))})
    monkeypatch.setattr(be, 'new_algo_order', lambda symbol, *a, **k: algo_symbols.append(symbol) or {'algoId': 1})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 18.0)
    # 1000PEPEUSDT-style: spot entry 0.018, scale 1000 -> futures-anchored entry ~18.0
    sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', entry=0.018, atr=0.0003,
                 price_scale=1000, entry_fut=18.0, tick=0.0001)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'open'
    assert order_symbols and all(s == '1000PEPEUSDT' for s in order_symbols)
    assert algo_symbols and all(s == '1000PEPEUSDT' for s in algo_symbols)
    assert sig['exec_entry_price'] == 18.0
