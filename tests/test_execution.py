"""execution.py: the testnet order-execution engine. No real network access - every test mocks
binance_execution (be)'s functions directly. Telegram is always DRY_RUN (conftest.py)."""
import threading
from datetime import datetime, timedelta

import pytest

import account_sync
import binance_execution as be
import config
import execution
import journal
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
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: True)
    # Sizing must use phase-1's real-account balance resolution, not the testnet demo wallet - see
    # the dedicated tests below. be.balance() is deliberately left UNMOCKED (and unused) here: if
    # execution.py ever called it again for sizing, these tests would start hitting a real
    # function with no credentials and fail loudly instead of silently passing.
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.0',
                                                          'executedQty': str(k.get('quantity', a[3] if len(a) > 3 else 1))})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1, 'algoStatus': 'NEW'})
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: 0.0)
    # _finalize_close now resolves real PnL via journal.resolve_close (pagination/window-aware) -
    # not be.pnl_since directly anymore (still mocked above for anything that calls it directly).
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (0.0, True))
    # No real exchangeInfo filters by default - every test falls back to the signal's own
    # tick/step_size exactly as before this was added (dedicated tests below override this).
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})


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


def _closing_position(monkeypatch, amt, events=None, calls=None):
    """T0.5: a position that really goes FLAT once a close order is placed (the close-first order verifies flatness before
    it cancels anything, so a static fake position would look like a failed close). Records 'close' in `events` and the
    order kwargs/side in `calls`."""
    state = {'amt': amt}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(state['amt']) if state['amt'] else [])

    def close(*a, **k):
        if events is not None:
            events.append('close')
        if calls is not None:
            calls.append({'side': a[1], **k})
        state['amt'] = 0.0
        return {}
    monkeypatch.setattr(be, 'new_order', close)
    return state


def _fsym(sig):
    return sig.get('futures') or sig['symbol']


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
    assert sig['exec_real_risk_usd'] == pytest.approx(sig['exec_risk_usd'] * seen_qty['entry'] / (37.0 * 0.01 / 4.0)) and sig['exec_real_risk_usd'] <= sig['exec_risk_usd'] + 1e-12


# ---------------- min_notional pre-check (AUDIT v3) ----------------

def test_btc_with_the_real_production_balance_skips_entry_below_min_notional(monkeypatch):
    """With the REAL production account balance ($268, confirmed via a fresh read-only pull of
    state.json on 2026-11-02) and the default RISK_PCT (0.25%), a BTCUSDT signal's sized position
    rounds to exactly 0 at BTCUSDT's real LOT_SIZE stepSize - the entry must be skipped with a
    specific, actionable reason, and the order must never be placed at all."""
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (268.0, 'binance'))
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100000.0)  # same ballpark as entry below
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': 0.1, 'min_price': None, 'max_price': None, 'step_size': 0.001,
        'min_qty': 0.001, 'max_qty': None, 'min_notional': 100.0,
        'multiplier_up': None, 'multiplier_down': None})
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    # risk_usd = 268 * 0.25% = 0.67$; dist = 2*atr = 3000 -> qty = 0.67/3000 = 0.000223,
    # which floors to 0 at BTCUSDT's real 0.001 stepSize.
    sig = _signal(symbol='BTCUSDT', futures='BTCUSDT', entry=100000.0, atr=1500.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert new_order_calls == [], 'no order of any kind must ever be placed for a too-small size'
    assert sig['exec_status'] == 'skipped_min_notional'


def test_nonzero_qty_still_below_min_notional_is_also_skipped(monkeypatch):
    """The other half of the same check: qty rounds to something >0, but the resulting notional
    is still below the exchange's real minimum - not just the qty<=0 case."""
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (268.0, 'env'))
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': 0.001, 'min_price': None, 'max_price': None, 'step_size': 0.1,
        'min_qty': 0.1, 'max_qty': None, 'min_notional': 20.0,
        'multiplier_up': None, 'multiplier_down': None})
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    # risk_usd = 268 * 0.25% = 0.67$; dist = 2*atr = 2 -> qty = 0.335, floors to 0.3 at step 0.1 ->
    # notional = 0.3 * 50 = 15$, below the 20$ min_notional but NOT zero.
    sig = _signal(symbol='LOWUSDT', futures='LOWUSDT', entry=50.0, atr=1.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert new_order_calls == []
    assert sig['exec_status'] == 'skipped_min_notional'
    assert len(sent) == 1
    assert 'الحجم' in sent[0] and 'أقل من الحد الأدنى' in sent[0] and 'للعملة' in sent[0]
    assert '15.00' in sent[0] and '20.00' in sent[0]


def test_a_normal_sized_entry_well_above_min_notional_is_not_skipped(monkeypatch):
    """Control case: a legitimately-sized entry must never be blocked by this check."""
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (10_000.0, 'env'))
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': 0.01, 'min_price': None, 'max_price': None, 'step_size': 0.01,
        'min_qty': 0.01, 'max_qty': None, 'min_notional': 5.0,
        'multiplier_up': None, 'multiplier_down': None})
    new_order_calls = []

    def fake_new_order(*a, **k):
        if k.get('new_client_order_id', '').endswith('-E'):
            new_order_calls.append(k)
        return {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    sig = _signal(entry=100.0, atr=2.0)  # risk_usd = 100$, dist = 4 -> qty = 25, notional = 2500$
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert len(new_order_calls) == 1
    assert sig['exec_status'] == 'open'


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


def test_untradable_symbol_skips_cleanly_before_any_other_exchange_call(monkeypatch):
    """Real incident: PUMPUSDT was listed in exchangeInfo (symbol_filters never errors) but with
    status SETTLING, not TRADING - ticker_price then returned a malformed response, surfacing as
    a bare 'price check failed: 'price'' KeyError. Checked right before that ticker_price call,
    with a clear skip reason and one Telegram line - never a raw exception, and never reaching
    new_order/symbol_filters/leverage either."""
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: False)
    order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(1))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0, symbol='PUMPUSDT', base='PUMP', futures='PUMPUSDT')
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'skipped_not_tradable'
    assert order_calls == []  # never even attempted to enter
    assert len(sent) == 1 and 'PUMPUSDT' in sent[0] and 'مش متاح للتداول' in sent[0]


def test_symbol_tradable_check_itself_failing_proceeds_cautiously_not_blocking_everything(monkeypatch):
    """A network hiccup on the tradability check itself must not block every entry forever -
    fails open here (the ticker_price call right after is what actually catches a real
    problem)."""
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: (_ for _ in ()).throw(RuntimeError('network down')))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {'orderId': 1, 'avgPrice': '100.0', 'executedQty': '1'})
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'open'  # proceeded despite the tradability check itself failing


def test_existing_position_blocks_a_second_entry_and_adopts_it(monkeypatch):
    """2d/safety: never send a second entry when a real position already exists for the symbol -
    adopt it instead, but ONLY because it carries THIS signal's own filled entry order (a
    previous attempt's entry filled but the process died before protective orders were placed) -
    see test_existing_position_not_ours_is_never_adopted for the "belongs to someone else" case."""
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(1.5))  # already open
    algo_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 1})
    sig = _signal(entry=100.0, atr=2.0)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id:
                        {'executedQty': '1.5'} if client_id == f"{sig['id']}-E" else None)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    entry_calls = [c for c in new_order_calls if c.get('new_client_order_id', '').endswith('-E')]
    assert entry_calls == []  # no second entry was ever placed
    assert sig['exec_status'] == 'open'
    assert sig['exec_qty'] == 1.5
    assert len(algo_calls) == 1  # SL is still placed for the adopted position


def test_existing_position_not_ours_is_never_adopted(monkeypatch):
    """One exchange position <-> exactly one signal, always: a real position that exists but was
    never opened by THIS signal's own entry order (no matching filled order under its own
    client_id) belongs to someone/something else - another tracked signal that still legitimately
    owns it, or a genuine manual position - and must never be silently claimed."""
    new_order_calls, algo_calls, sent = [], [], []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 1})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(1.5))  # already open
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)  # never ours
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert new_order_calls == [] and algo_calls == []  # nothing placed at all
    assert sig['exec_status'] == 'skipped_symbol_occupied'
    assert 'exec_qty' not in sig  # never adopted
    assert any('مركز حقيقي' in t for t in sent)


def test_an_in_flight_entry_order_for_the_same_symbol_blocks_a_second_entry(monkeypatch):
    """AUDIT v3: second line of defence against an overlapping-process duplicate signal for the
    same symbol - a different signal id (so a different -E clientOrderId) already has an entry
    order resting on the exchange for this symbol, even though positionRisk doesn't show a fill
    yet (the race window right after an entry is placed but before it's reflected there)."""
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k) or {})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])  # no fill yet
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'symbol': symbol, 'clientOrderId': 'some-other-signal-id-E', 'side': 'BUY', 'type': 'MARKET'}])
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert new_order_calls == []  # no entry was placed at all
    assert sig['exec_status'] == 'skipped_duplicate_entry_order'


def test_an_open_order_that_is_not_a_bot_entry_order_does_not_block_entry(monkeypatch):
    """Only orders whose clientOrderId ends in '-E' (the bot's own entry naming) count - any
    other open order on the symbol (e.g. a manual order, or a stale non-bot order) must not
    block a legitimate entry."""
    new_order_calls = []

    def fake_new_order(*a, **k):
        if k.get('new_client_order_id', '').endswith('-E'):
            new_order_calls.append(k)
        return {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'symbol': symbol, 'clientOrderId': 'some-manual-order', 'side': 'SELL', 'type': 'LIMIT'}])
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)

    assert len(new_order_calls) == 1  # the entry went through normally
    assert sig['exec_status'] == 'open'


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
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (30.0, True))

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
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (-10.0, True))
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
    _closing_position(monkeypatch, 5.0, calls=close_calls)
    cancel_calls = []
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(symbol))

    execution.on_bot_event(st, sig, {'kind': 'time', 'price': 101.0, 'text': ''})

    assert len(close_calls) == 1
    kwargs = close_calls[0]
    assert kwargs.get('reduce_only') is True
    assert kwargs.get('quantity') == 5.0
    assert kwargs['side'] == 'SELL'  # closing a LONG
    # T0.5 CLOSE -> VERIFY FLAT -> CANCEL: one cancel pass (algo + plain) AFTER the confirmed-flat close.
    assert len(cancel_calls) == 2
    assert sig['exec_close_reason'] == 'time'


def test_48h_exit_closes_first_then_cancels_after_confirming_flat(monkeypatch):
    """T0.5 (supersedes cancel-first): the exchange SL/TPs are never cancelled while the position exists. reduceOnly
    orders cannot open or flip a position, so a resting TP surviving the close for a moment is harmless."""
    events = []
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 5.0
    st = {'open': [sig], 'closed': []}
    _closing_position(monkeypatch, 5.0, events=events)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))

    execution.on_bot_event(st, sig, {'kind': 'time', 'price': 101.0, 'text': ''})

    assert events == ['close', 'cancel', 'cancel']


def test_market_close_now_closes_first_then_cancels_after_confirming_flat(monkeypatch):
    events = []
    _closing_position(monkeypatch, 2.0, events=events)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._market_close_now(sig, 'PEPEUSDT', 'SELL', f"{sig['id']}-SLNOW")

    assert result is True
    assert events == ['close', 'cancel', 'cancel']


def test_market_close_now_keeps_every_order_after_a_failed_close(monkeypatch):
    """T0.5: when the close fails the position is still open - the SL and TPs must stay exactly where they are."""
    events = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('rejected')))
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._market_close_now(sig, 'PEPEUSDT', 'SELL', f"{sig['id']}-SLNOW")

    assert result is False
    assert events == []  # nothing cancelled: the position is still open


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


def test_entry_timeout_with_order_not_found_stays_entering_not_error_and_never_blind_retries(monkeypatch):
    """T0.13 (was '..._marks_error_not_a_blind_retry'): a timeout + 'order not found' is NOT proof that nothing was
    placed (the request may still be in flight), so the signal stays 'entering' with the unconfirmed marker and
    recovery decides later (tests/test_unconfirmed_entry.py). Still exactly one entry call - never a blind retry."""
    entry_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: entry_calls.append(k) or (_ for _ in ()).throw(RuntimeError('timeout')))
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)  # not visible (yet)
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig)  # must not raise

    assert sig['exec_status'] == 'entering'
    assert sig['exec_entry_unconfirmed_at']
    assert len(entry_calls) == 1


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
    # Not 48h-overdue - this test is isolated to the SL-existence-check's own flaky/recovery
    # behavior, decoupled from _maybe_retry_overdue_48h_exit's own separate cancel-before-close
    # (which has its own dedicated tests elsewhere).
    sig['entry_time'] = trades.utcnow().isoformat()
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
    closed_symbols = set()
    monkeypatch.setattr(be, 'position_risk',
                        lambda symbol=None: [] if symbol in closed_symbols else _position(3.0))

    def fake_new_order(symbol, *a, **k):
        close_calls.append((symbol, a, k))
        closed_symbols.add(symbol)  # reflects reality: after a close, the position is gone
        return {}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: cancel_calls.append(symbol))
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: 0.0)
    sig1 = _signal(symbol='AAAUSDT', base='AAA', futures='AAAUSDT', entry=100.0, atr=2.0)
    sig1['exec_status'] = 'open'
    sig1['exec_opened_at'] = trades.utcnow().isoformat()
    sig2 = _signal(side='SHORT', symbol='BBBUSDT', base='BBB', futures='BBBUSDT', entry=50.0, atr=1.0)
    sig2['exec_status'] = 'open'
    sig2['exec_opened_at'] = trades.utcnow().isoformat()
    st = {'open': [sig1, sig2], 'closed': []}

    closed = execution.panic(st)

    assert set(closed) == {'AAAUSDT', 'BBBUSDT'}
    assert len(close_calls) == 2
    # T0.5: 2 symbols x (algo + plain) = 4 after each confirmed-flat close, then AGAIN (x4) from the reconcile() call
    # at the end of panic() once it sees the now-closed positions and finalizes them - /panic fully finalizes stats.
    assert len(cancel_calls) == 8
    assert sig1['exec_close_reason'] == 'panic'
    assert sig2['exec_close_reason'] == 'panic'
    assert sig1['exec_status'] == 'closed'
    assert sig2['exec_status'] == 'closed'


def test_panic_closes_each_symbol_first_then_cancels_after_confirming_flat(monkeypatch):
    events = []
    closed_symbols = set()
    monkeypatch.setattr(be, 'position_risk',
                        lambda symbol=None: [] if symbol in closed_symbols else _position(3.0))

    def fake_new_order(symbol, *a, **k):
        events.append('close')
        closed_symbols.add(symbol)
        return {}
    monkeypatch.setattr(be, 'new_order', fake_new_order)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'pnl_since', lambda symbol, start_ms, end_ms=None: 0.0)
    sig = _signal(symbol='AAAUSDT', base='AAA', futures='AAAUSDT', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    execution.panic(st)

    # panic()'s own close -> verify flat -> cancel for this symbol, then reconcile() at the end sees it flat and
    # finalizes it (its own cancel pass, no further close).
    assert events[:3] == ['close', 'cancel', 'cancel']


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


# ---------------- AUDIT v3 / Layer 5: crash/restart at every step ----------------

def test_on_signal_sent_saves_a_breadcrumb_before_the_risky_entry_call(monkeypatch):
    """A crash during the entry's network call must leave 'entering' + exec_client_id on disk -
    save_fn is called BEFORE _place_entry_idempotent, not after."""
    calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: calls.append('entry') or
                        {'orderId': 1, 'avgPrice': '100.0', 'executedQty': '2.5'})

    def fake_save():
        calls.append('save')
        assert sig['exec_status'] == 'entering'
        assert sig.get('exec_client_id')
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}

    execution.on_signal_sent(st, sig, save_fn=fake_save)

    assert calls[0] == 'save'  # save happened BEFORE the entry call


def test_on_signal_sent_still_works_without_a_save_fn(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    st = {'open': [sig], 'closed': []}
    execution.on_signal_sent(st, sig)  # no save_fn - must not raise
    assert sig['exec_status'] == 'open'


def test_recover_orphaned_entries_adopts_a_real_position_left_in_entering_state(monkeypatch):
    """Crash-safety for 'after entry, before SL': the process died right after the entry filled
    but before exec_status was ever set to 'open' - a real position exists with no protection and
    no signal marked 'open' to tell the normal reconcile() loop to look at it."""
    algo_calls, order_calls = [], []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.5))
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k) or {'algoId': 1})
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(k) or {})
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    sig['entry_time'] = trades.utcnow().isoformat()  # fresh - not overdue for the 48h check
    st = {'open': [sig], 'closed': []}

    execution.recover_orphaned_entries(st)

    assert sig['exec_status'] == 'open'
    assert sig['exec_qty'] == 2.5
    assert len(algo_calls) == 1  # SL placed
    assert len(order_calls) == 2  # TP2 + TP3 placed


def test_recover_orphaned_entries_marks_error_without_retrying_when_nothing_was_ever_opened(monkeypatch):
    """The entry never actually reached the exchange (crashed before or during the call, no real
    position resulted) - must be marked failed, never silently retried with possibly-stale sizing."""
    order_calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(1))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    st = {'open': [sig], 'closed': []}

    execution.recover_orphaned_entries(st)

    assert sig['exec_status'] == 'error'
    assert order_calls == []  # never retried


def test_recover_orphaned_entries_ignores_signals_not_in_entering_state(monkeypatch):
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(1) or _position(1.0))
    sig_open = _signal(entry=100.0, atr=2.0)
    sig_open['exec_status'] = 'open'
    sig_none = _signal(entry=100.0, atr=2.0, symbol='XUSDT', base='X', futures='XUSDT')
    # exec_status left unset entirely (a signal execution never touched, e.g. MAX_OPEN_TESTNET)
    st = {'open': [sig_open, sig_none], 'closed': []}

    execution.recover_orphaned_entries(st)

    assert calls == []  # neither signal was even looked at


def test_recover_orphaned_entries_requires_the_bot_entry_client_id_not_just_the_status(monkeypatch):
    """Defense in depth: exec_status=='entering' alone is not enough - the signal must ALSO carry
    the bot's own entry clientOrderId breadcrumb ("<sig id>-E", set in the same two lines right
    before the risky call - see _execute_entry). A signal missing it is never adopted, even if a
    real position exists for its symbol."""
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(1) or _position(1.0))
    sig_no_client_id = _signal(entry=100.0, atr=2.0)
    sig_no_client_id['exec_status'] = 'entering'
    # exec_client_id deliberately never set
    sig_wrong_client_id = _signal(entry=100.0, atr=2.0, symbol='XUSDT', base='X', futures='XUSDT')
    sig_wrong_client_id['exec_status'] = 'entering'
    sig_wrong_client_id['exec_client_id'] = 'something-else-entirely'
    st = {'open': [sig_no_client_id, sig_wrong_client_id], 'closed': []}

    execution.recover_orphaned_entries(st)

    assert calls == []  # neither was even looked at
    assert sig_no_client_id['exec_status'] == 'entering'  # left exactly as-is, not adopted or errored
    assert sig_wrong_client_id['exec_status'] == 'entering'


def test_ensure_protective_orders_present_restores_a_missing_tp_independently_of_sl(monkeypatch):
    """Crash-safety for 'after SL, before TPs': the SL exists but TP2/TP3 don't - reconcile must
    restore the missing ones without touching the SL that's already there."""
    algo_calls, order_calls = [], []
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    sig['entry_time'] = trades.utcnow().isoformat()
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sig['exec_sl_client_algo_id']}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])  # neither TP exists
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(k.get('new_client_order_id')))
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)

    assert algo_calls == []  # SL was already there - never touched
    assert set(order_calls) == {sig['exec_tp2_client_id'], sig['exec_tp3_client_id']}


def test_tp_restore_gives_up_after_max_attempts_alerts_once_and_leaves_sl_untouched(monkeypatch):
    """A persistently-failing TP restore must not be retried forever - stop after
    MAX_TP_RESTORE_ATTEMPTS, alert exactly once, and never touch the (already-fine) SL.
    TP3 is pre-stamped AND reported open (real production always stamps both ids together at
    entry time - see _ensure_tp) so this test stays isolated to TP2's own retry-cap behavior."""
    algo_calls, order_calls, sent = [], [], []
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    sig['entry_time'] = trades.utcnow().isoformat()
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sig['exec_sl_client_algo_id']}])
    # TP2 always reported missing; TP3 reported open (confirmed present) throughout.
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': sig['exec_tp3_client_id']}])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(k))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(1) or (_ for _ in ()).throw(
        RuntimeError('rejected')))
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    st = {'open': [sig], 'closed': []}

    for _ in range(execution.MAX_TP_RESTORE_ATTEMPTS + 2):  # a few passes past the cap
        execution.reconcile(st)

    assert len(order_calls) == execution.MAX_TP_RESTORE_ATTEMPTS  # stopped retrying at the cap
    assert algo_calls == []  # the SL (already fine) was never touched by any of this
    assert len(sent) == 1  # alerted exactly once, not once per failed attempt


def test_tp_restore_failure_count_resets_once_it_succeeds(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp2_restore_failures'] = execution.MAX_TP_RESTORE_ATTEMPTS - 1  # one more failure would hit the cap
    sig['entry_time'] = trades.utcnow().isoformat()
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sig['exec_sl_client_algo_id']}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})  # succeeds this time

    execution.reconcile(st := {'open': [sig], 'closed': []})

    assert sig['exec_tp2_restore_failures'] == 0


def test_place_protective_orders_is_idempotent_does_not_double_place_existing_orders(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    monkeypatch.setattr(be, 'query_algo_order', lambda cid: {'algoId': 1, 'algoStatus': 'NEW'})  # SL already exists, still resting
    monkeypatch.setattr(be, 'query_order', lambda sym, cid: {'orderId': 1, 'status': 'NEW'})  # TPs already exist, still resting
    algo_calls, order_calls = [], []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_calls.append(1))

    execution._place_protective_orders(sig, 'PEPEUSDT', 'SELL', 2.0, 96.0, [102.0, 104.0, 106.0])

    assert algo_calls == []
    assert order_calls == []


def test_maybe_retry_overdue_48h_exit_retries_when_deadline_passed_and_position_still_open(monkeypatch):
    close_calls = []
    # AUDIT: re-fetched fresh, never trusted from the caller - see _maybe_retry_overdue_48h_exit's
    # own docstring on why a stale amount (from BEFORE _ensure_protective_orders_present ran
    # earlier in the SAME reconcile pass) must never be blindly re-closed.
    _closing_position(monkeypatch, 5.0, calls=close_calls)
    sig = _signal(side='LONG', entry=100.0, atr=2.0)  # entry_time is 2026-01-01 - long overdue

    execution._maybe_retry_overdue_48h_exit(sig, 'PEPEUSDT', 999.0)  # ignored - re-fetched instead

    assert len(close_calls) == 1
    assert close_calls[0]['reduce_only'] is True
    assert close_calls[0]['quantity'] == 5.0
    assert sig['exec_close_reason'] == 'time'


def test_maybe_retry_overdue_48h_exit_closes_first_then_cancels_after_confirming_flat(monkeypatch):
    events = []
    _closing_position(monkeypatch, 5.0, events=events)
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))
    sig = _signal(side='LONG', entry=100.0, atr=2.0)  # entry_time is 2026-01-01 - long overdue

    execution._maybe_retry_overdue_48h_exit(sig, 'PEPEUSDT', 999.0)

    assert events == ['close', 'cancel', 'cancel']


def test_maybe_retry_overdue_48h_exit_does_nothing_once_already_flat(monkeypatch):
    """The position already closed (e.g. _ensure_protective_orders_present's own SL -2021 branch
    fully closed it earlier in this SAME reconcile pass) - the stale remaining_amt the caller
    still has from before that must never cause a second, over-committing close attempt."""
    close_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append(k))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    execution._maybe_retry_overdue_48h_exit(sig, 'PEPEUSDT', 5.0)

    assert close_calls == []


def test_maybe_retry_overdue_48h_exit_does_nothing_before_the_deadline(monkeypatch):
    close_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append(k))
    sig = _signal(entry=100.0, atr=2.0)
    sig['entry_time'] = trades.utcnow().isoformat()  # just entered - nowhere near 48h yet

    execution._maybe_retry_overdue_48h_exit(sig, 'PEPEUSDT', 5.0)

    assert close_calls == []


def test_sl_placement_rejected_as_already_triggered_closes_at_market_instead(monkeypatch):
    """Price already beyond SL at entry (-2021): a conditional stop there is meaningless -
    close the position at market immediately instead of retrying the same rejected order. This
    is SL-only - _ensure_tp's own -2021 handling never calls _market_close_now (see the dedicated
    'is SL-only' test below)."""
    close_calls = []

    def fake_new_algo_order(*a, **k):
        raise be.BinanceAPIError(be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER, 'Order would immediately trigger.')
    monkeypatch.setattr(be, 'new_algo_order', fake_new_algo_order)
    _closing_position(monkeypatch, 2.0, calls=close_calls)
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 96.0)

    assert result == 'closed_at_market'
    assert len(close_calls) == 1
    assert close_calls[0]['reduce_only'] is True
    assert close_calls[0]['quantity'] == 2.0
    assert sig['exec_sl_missing'] is False


def test_sl_placement_rejected_as_already_triggered_but_market_close_also_fails(monkeypatch):
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(
        be.BinanceAPIError(be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER, 'Order would immediately trigger.')))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('API down')))
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 96.0)

    assert result == 'failed'
    assert sig['exec_sl_missing'] is True


# ---------------- stale "exists" checks must not hide a genuinely dead order (the 46-day bug) ----------------
#
# Found the hard way: a single-order existence query (query_order/query_algo_order) returns a
# CANCELLED/EXPIRED/REJECTED order by id forever, just as readily as a still-resting one -
# Binance never forgets a clientOrderId once used. Treating "exists at all" as "still confirmed
# protecting" let _ensure_sl/_ensure_tp report false success on every reconcile pass forever for
# a position whose real SL/TP had been cancelled for an unrelated reason, never re-placing the
# real missing protection.

def test_ensure_sl_treats_a_cancelled_existing_order_as_dead_and_re_places_it(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    monkeypatch.setattr(be, 'query_algo_order', lambda cid: {'algoId': 1, 'algoStatus': 'CANCELLED'})
    placed = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: placed.append(k) or {})

    result = execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 96.0)

    assert result == 'exists'
    assert len(placed) == 1  # actually re-placed - a dead status must never be trusted as still-protecting


def test_ensure_sl_trusts_a_genuinely_still_resting_existing_order(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    monkeypatch.setattr(be, 'query_algo_order', lambda cid: {'algoId': 1, 'algoStatus': 'NEW'})
    placed = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: placed.append(k) or {})

    result = execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', 96.0)

    assert result == 'exists'
    assert placed == []  # genuinely still there - never redundantly re-placed


def test_ensure_tp_treats_a_cancelled_existing_order_as_dead_and_re_places_it(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    monkeypatch.setattr(be, 'query_order', lambda sym, cid: {'orderId': 1, 'status': 'CANCELED'})
    placed = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(k) or {})

    result = execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'TP2', 1.0, 104.0)

    assert result is True
    assert len(placed) == 1


def test_ensure_tp_trusts_a_genuinely_still_resting_existing_order(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    monkeypatch.setattr(be, 'query_order', lambda sym, cid: {'orderId': 1, 'status': 'NEW'})
    placed = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: placed.append(k) or {})

    result = execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'TP2', 1.0, 104.0)

    assert result is True
    assert placed == []


# ---------------- market closes must act on the position's OWN real, freshly-read direction ----------------
#
# The exact BTCUSDT-2026091908 bug: every close attempt derived its closing side from sig['side']
# (what the bot INTENDED to open) rather than the real exchange position (what is actually there
# right now). Once the real position had, for whatever reason, already flipped, that kept closing
# in a direction that could never reach flat - or could deepen the flip further.

def test_fresh_close_side_and_qty_reads_the_real_position_not_the_signals_side(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(-3.0))  # really SHORT
    side, qty = execution._fresh_close_side_and_qty('PEPEUSDT')
    assert side == 'BUY' and qty == 3.0  # closes the SHORT, regardless of what any signal says


def test_fresh_close_side_and_qty_returns_none_once_already_flat(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    assert execution._fresh_close_side_and_qty('PEPEUSDT') == (None, 0.0)


def test_fresh_close_side_and_qty_raises_rather_than_swallowing_a_read_failure(monkeypatch):
    """A failed read is NOT the same thing as a confirmed-flat position - must propagate, never
    collapse into the same (None, 0.0) a genuinely-flat position returns. Each caller decides
    for itself what a failed read should mean for its own contract (see _market_close_now vs.
    the other, best-effort callers)."""
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('API down')))
    with pytest.raises(RuntimeError):
        execution._fresh_close_side_and_qty('PEPEUSDT')


def test_market_close_now_closes_in_the_positions_real_direction_even_when_opp_side_is_stale(monkeypatch):
    """sig['side'] is LONG (so the caller's own opp_side would normally be 'SELL'), but the real
    position has already flipped SHORT - market-close-now must close with BUY (the real
    position's own closing side), never the stale 'SELL' passed in."""
    close_calls = []
    _closing_position(monkeypatch, -5.0, calls=close_calls)
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._market_close_now(sig, 'PEPEUSDT', 'SELL', f"{sig['id']}-SLNOW")

    assert result is True
    assert len(close_calls) == 1
    assert close_calls[0]['side'] == 'BUY'
    assert close_calls[0]['reduce_only'] is True
    assert close_calls[0]['quantity'] == 5.0


def test_market_close_now_treats_a_duplicate_rejection_as_already_handled(monkeypatch):
    """The id was already used by an earlier attempt that filled (the verification read shows flat) = success."""
    state = {'amt': 2.0}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(state['amt']) if state['amt'] else [])

    def dup(*a, **k):
        state['amt'] = 0.0
        raise be.BinanceAPIError(be.ERR_DUPLICATE_ORDER, 'Duplicate order sent.')
    monkeypatch.setattr(be, 'new_order', dup)
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._market_close_now(sig, 'PEPEUSDT', 'SELL', f"{sig['id']}-SLNOW")

    assert result is True


def test_market_close_now_fails_rather_than_reporting_success_when_the_read_itself_fails(monkeypatch):
    """A position_risk failure is NOT the same thing as a confirmed-flat position - must return
    False (a real failure, so the caller never marks the SL confirmed/protected on an
    unconfirmed real position), never True. This is the SL -2021 path specifically: that trigger
    price has already been passed, so there is no conditional stop left protecting anything - a
    False positive here would leave a still-open position looking safe with nothing actually
    guarding it."""
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('API down')))
    new_order_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: new_order_calls.append(k))
    sig = _signal(side='LONG', entry=100.0, atr=2.0)

    result = execution._market_close_now(sig, 'PEPEUSDT', 'SELL', f"{sig['id']}-SLNOW")

    assert result is False
    assert new_order_calls == []


# ---------------- reconcile invariant: the real position must match what THIS signal intended ----------------
#
# The exact BTCUSDT-2026091908 bug, caught structurally: if the real exchange position is ever on
# the OPPOSITE side from what this signal's own side intended, or bigger than what this signal
# itself actually entered, something (a bug, a race, a double-fill) pushed it somewhere this
# signal never authorized. This must alert urgently and immediately reduce it back - in the
# position's OWN real direction, never derived from sig['side'].

def test_enforce_position_matches_signal_does_nothing_when_side_and_size_match(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    close_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append(k))

    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', 2.0)

    assert sent == []
    assert close_calls == []
    assert 'exec_position_mismatch_alerted' not in sig


def test_enforce_position_matches_signal_detects_a_flip_and_reduces_it_back_in_the_real_direction(monkeypatch):
    """BTCUSDT-2026091908: sig['side'] says LONG but the real exchange position is now SHORT -
    must alert urgently and close it back toward flat with BUY (the real SHORT's own closing
    side), never SELL (which would only deepen the flip)."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    close_calls = []
    _closing_position(monkeypatch, -2.0, calls=close_calls)  # flipped short!

    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)

    assert len(sent) == 1 and 'URGENT' in sent[0]
    assert len(close_calls) == 1
    assert close_calls[0]['side'] == 'BUY'
    assert close_calls[0]['reduce_only'] is True
    assert close_calls[0]['quantity'] == 2.0
    assert sig['exec_position_mismatch_alerted'] is True


def test_enforce_position_matches_signal_corrects_first_then_cancels_after_confirming_flat(monkeypatch):
    events = []
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: 1)
    _closing_position(monkeypatch, -2.0, events=events)  # flipped short!
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: events.append('cancel'))
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: events.append('cancel'))

    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)

    assert events == ['close', 'cancel', 'cancel']


def test_enforce_position_matches_signal_trims_an_oversized_same_side_position(monkeypatch):
    """Same side as intended, but bigger than this signal itself ever entered (e.g. a duplicate-
    order resurrection stacked a second fill on top) - trims the excess back to what this signal
    actually opened, reduceOnly, in the position's own (already-correct) direction."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(4.0))  # double the intended qty
    close_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_calls.append({'side': a[1], **k}) or {})

    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', 4.0)

    assert len(sent) == 1 and 'URGENT' in sent[0]
    assert len(close_calls) == 1
    assert close_calls[0]['side'] == 'SELL'  # trims a LONG
    assert close_calls[0]['quantity'] == 2.0  # 4.0 actual - 2.0 intended


def test_enforce_position_matches_signal_alerts_only_once_per_episode(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(-2.0))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})

    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)
    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)

    assert len(sent) == 1  # not re-sent on the second still-mismatched pass


def test_enforce_position_matches_signal_rearms_once_resolved(monkeypatch):
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})

    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(-2.0))
    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)
    assert sig['exec_position_mismatch_alerted'] is True

    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))  # back to normal
    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', 2.0)
    assert 'exec_position_mismatch_alerted' not in sig

    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(-2.0))
    execution._enforce_position_matches_signal(sig, 'PEPEUSDT', -2.0)
    assert len(sent) == 2  # re-armed - alerts again for a NEW mismatch episode


def test_reconcile_one_calls_the_position_mismatch_enforcement(monkeypatch):
    """Integration point: _reconcile_one must run this check on every pass, before protective
    orders/48h retry - a flipped position must be caught even if everything else about the
    signal's own bookkeeping looks normal."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_qty'] = 2.0
    sig['exec_status'] = 'open'
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(-2.0))
    calls = []
    monkeypatch.setattr(execution, '_enforce_position_matches_signal',
                        lambda s, f, amt, ctx=execution._TESTNET_CTX: calls.append((s['id'], amt)))
    monkeypatch.setattr(execution, '_ensure_protective_orders_present', lambda *a, **k: None)
    monkeypatch.setattr(execution, '_maybe_retry_overdue_48h_exit', lambda *a, **k: None)

    execution._reconcile_one(sig, 'PEPEUSDT')

    assert calls == [(sig['id'], -2.0)]


def test_the_2021_market_close_path_is_sl_only_never_triggered_by_a_tp():
    """_ensure_tp's own -2021 handling must never call _market_close_now - a missing TP doesn't
    put the position at risk the way a missing SL does, so it's only reported, never closed."""
    import inspect
    src = inspect.getsource(execution._ensure_tp)
    assert '_market_close_now' not in src


def test_sl_restore_via_reconcile_retries_every_pass_but_alerts_only_once_below_the_cap(monkeypatch):
    """Below MAX_SL_RESTORE_ATTEMPTS, a genuine (not just "couldn't verify") SL-restore failure is
    retried on every reconcile pass and alerted only once (a repeat-failure dedup flag, distinct
    from the TP's attempt-capped alert) - even if the -2021-triggered market-close fallback
    itself also keeps failing."""
    algo_calls, sent = [], []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1) or (_ for _ in ()).throw(
        be.BinanceAPIError(be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER, 'Order would immediately trigger.')))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))  # market-close-now also fails: no amt==0 ever reported...
    # ^ position_risk is used both for the missing-SL market-close-now AND the outer "is the
    # position still open" check in reconcile - keep it non-zero throughout so the SL check path
    # keeps running every pass.
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('close rejected too')))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])  # SL never shows up as present
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = trades.utcnow().isoformat()  # not 48h-overdue
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)
    execution.reconcile(st)  # 2 failures - still below MAX_SL_RESTORE_ATTEMPTS (3)

    assert len(algo_calls) == 2  # retried every single pass while below the cap
    assert len(sent) == 1  # but alerted only once across both identical failures
    assert sig['exec_sl_restore_failures'] == 2


def test_sl_restore_gives_up_and_force_closes_at_market_after_the_attempt_cap(monkeypatch):
    """Past MAX_SL_RESTORE_ATTEMPTS genuine failures, the SL is the one thing that must never
    simply stay missing forever - reconcile now forces a market close instead of retrying
    indefinitely, alerts distinctly (whether that close itself succeeds or - as here, matching
    the previous test's scenario - also fails), and resets the counter so a later signal isn't
    permanently stuck re-triggering this branch."""
    algo_calls, close_attempts, sent = [], [], []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1) or (_ for _ in ()).throw(
        be.BinanceAPIError(be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER, 'Order would immediately trigger.')))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_attempts.append(1) or (_ for _ in ()).throw(
        RuntimeError('close rejected too')))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    for _ in range(execution.MAX_SL_RESTORE_ATTEMPTS):
        execution.reconcile(st)

    assert len(algo_calls) == execution.MAX_SL_RESTORE_ATTEMPTS
    # each of the 3 failures already attempts its OWN market-close (the -2021 branch inside
    # _ensure_sl, independent of the cap) - plus one more from the give-up branch itself.
    # T0.5: a close that leaves the position open is retried ONCE with a fresh id (2 order attempts per close).
    assert len(close_attempts) == (execution.MAX_SL_RESTORE_ATTEMPTS + 1) * 2
    assert len(sent) == 2  # one dedup'd "still failing" alert + one distinct "giving up" alert
    assert 'محاولات' in sent[-1] and 'فشلت' in sent[-1]
    assert sig['exec_sl_restore_failures'] == 0  # reset - a later streak starts counting fresh


def test_sl_restore_cap_resets_on_success_so_a_later_streak_starts_fresh(monkeypatch):
    """A success at any point (even after several failures) must reset the failure counter - the
    cap is about a SUSTAINED failure streak, not a lifetime total."""
    attempts = {'n': 0}

    def flaky_new_algo_order(*a, **k):
        attempts['n'] += 1
        if attempts['n'] <= 2:
            raise be.BinanceAPIError(-9999, 'transient')
        return {'algoId': 1, 'clientAlgoId': k.get('client_algo_id')}
    monkeypatch.setattr(be, 'new_algo_order', flaky_new_algo_order)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # fails: 1
    execution.reconcile(st)  # fails: 2 (still below the cap of 3)
    execution.reconcile(st)  # succeeds this time

    assert sig['exec_sl_restore_failures'] == 0
    assert not any('قفلنا الصفقة فوراً للحماية' in t for t in sent)  # never escalated to a close


def test_open_algo_orders_failing_never_counts_toward_the_sl_attempt_cap(monkeypatch):
    """The listing call failing is a DIFFERENT, more conservative case than a genuine _ensure_sl
    failure (see test_reconcile_fails_safe_when_open_algo_orders_itself_errors) - it must never
    advance the attempt counter, let alone trigger a force-close, no matter how many times it
    happens in a row."""
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(
        be.BinanceAPIError(-2014, 'API-key format invalid.')))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    close_attempts = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_attempts.append(1))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    for _ in range(execution.MAX_SL_RESTORE_ATTEMPTS + 5):  # well past the cap, if it counted
        execution.reconcile(st)

    assert close_attempts == []  # never force-closed
    assert sent == []  # never even alerted - fails exactly as safe as before
    assert sig.get('exec_sl_restore_failures', 0) == 0


def test_sl_restore_force_closes_on_deadline_even_if_attempts_are_still_below_cap(monkeypatch):
    """The two triggers are independent - a wall-clock deadline since the SL was last confirmed
    can force a close well before MAX_SL_RESTORE_ATTEMPTS failures accumulate, exactly the
    scenario of widely-spaced reconcile passes (e.g. the stream is down and only the hourly
    cycle, or only a slow-to-recover watchdog, is retrying)."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('transient')))
    close_attempts = []
    _closing_position(monkeypatch, 2.0, calls=close_attempts)  # the close succeeds and the position goes flat
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = clock['t'].isoformat()
    sig['exec_opened_at'] = clock['t'].isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # failure 1 of MAX_SL_RESTORE_ATTEMPTS (3) - well below the cap
    assert sig['exec_sl_restore_failures'] == 1

    clock['t'] = clock['t'] + timedelta(seconds=config.SL_PROTECTION_DEADLINE_SECONDS + 1)
    execution.reconcile(st)  # failure 2 - attempts still below cap, but the DEADLINE has passed

    assert sig['exec_sl_restore_failures'] == 0  # reset by the give-up branch
    assert len(close_attempts) == 1
    assert 'ثانية' in sent[-1] and 'من غير تأكيد' in sent[-1]  # the deadline trigger fired, not the attempt-count one


def test_sl_confirmation_resets_the_deadline_anchor_not_just_the_attempt_counter(monkeypatch):
    """A position healthy for a long time, then hit by one transient failure, must NOT look like
    it's been unprotected since the original fill - the deadline clock anchors to the LAST
    confirmation, not the fill time, once at least one confirmation has happened."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': 'SIG-SL'}])  # confirmed present
    close_attempts = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_attempts.append(1))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = 'SIG-SL'
    sig['entry_time'] = clock['t'].isoformat()
    sig['exec_opened_at'] = clock['t'].isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # confirmed present - anchors exec_sl_last_confirmed_at to NOW
    assert sig['exec_sl_last_confirmed_at'] == clock['t'].isoformat()

    clock['t'] = clock['t'] + timedelta(hours=2)  # long healthy run (well under 48h, so the
    sig['entry_time'] = clock['t'].isoformat()    # unrelated 48h-exit retry never fires and can't
                                                   # be mistaken for an SL force-close attempt)
    execution.reconcile(st)  # still confirmed present - the anchor moves forward with it

    assert sig['exec_sl_last_confirmed_at'] == clock['t'].isoformat()
    assert close_attempts == []  # never force-closed - it has been confirmed present this whole time


def test_gating_call_failure_alerts_once_after_five_minutes_without_force_closing(monkeypatch):
    """open_algo_orders failing persistently (Binance itself being unreachable, not a genuine
    SL-restore failure) must eventually tell the operator - exactly once - but never force a
    close, since the bot genuinely doesn't know whether the SL is actually still there."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(config, 'SL_LISTING_FAILURE_ALERT_SECONDS', 300)
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(
        be.BinanceAPIError(-2014, 'API-key format invalid.')))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    close_attempts = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: close_attempts.append(1))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = clock['t'].isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # listing fails - starts the uncertainty clock, no alert yet
    assert sent == []

    clock['t'] = clock['t'] + timedelta(seconds=299)
    execution.reconcile(st)  # still under 5 minutes
    assert sent == []

    clock['t'] = clock['t'] + timedelta(seconds=2)
    execution.reconcile(st)  # now past 5 minutes - alerts exactly once
    assert len(sent) == 1
    assert _fsym(sig) in sent[0] and 'راجع الصفقة يدوي' in sent[0]

    execution.reconcile(st)  # still failing - must not alert again
    assert len(sent) == 1
    assert close_attempts == []  # never force-closed - this is an uncertainty alert, not a cap


def test_position_risk_failure_alerts_once_after_five_minutes_without_force_closing(monkeypatch):
    """Same contract as the open_algo_orders case above, but for position_risk - the OTHER
    gating call, which fails even earlier in _reconcile_one (before _ensure_protective_orders_
    present is ever reached)."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(config, 'SL_LISTING_FAILURE_ALERT_SECONDS', 300)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(
        be.BinanceAPIError(-1021, 'Timestamp outside recvWindow.')))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = clock['t'].isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)
    assert sent == []

    clock['t'] = clock['t'] + timedelta(seconds=301)
    execution.reconcile(st)
    assert len(sent) == 1
    assert 'راجع الصفقة يدوي' in sent[0]

    execution.reconcile(st)  # dedup'd
    assert len(sent) == 1


def test_reconcile_eventually_finalizes_close_despite_repeated_position_risk_failures(monkeypatch):
    """Regression test for a long-run-simulation finding: the 'tracked exec-open status disagrees
    with the real position for N consecutive cycles' check tripped at a NORMAL (3%) fault rate,
    traced via fault_detail instrumentation to two CONSECUTIVE position_risk faults on the same
    symbol (XRPUSDT, 2026-09-19 13:00 and 14:00) while the real position was already flat.
    _reconcile_one's first call is position_risk(fsym); if that itself faults, it fails safe
    (logs + returns) WITHOUT ever reaching the amt<=0 -> _finalize_close check - by design, same
    documented contract as test_reconcile_fails_safe_when_open_algo_orders_itself_errors. This
    locks down the other half of that contract: once position_risk succeeds again, reporting the
    position already flat, the VERY NEXT reconcile pass must finalize the close - nothing stays
    stuck just because earlier reads were uncertain."""
    state = {'fail_calls': 2}

    def flaky_position_risk(symbol=None):
        if state['fail_calls'] > 0:
            state['fail_calls'] -= 1
            raise be.BinanceAPIError(-1021, 'Timestamp outside recvWindow.')
        return []  # flat - already closed on the real exchange
    monkeypatch.setattr(be, 'position_risk', flaky_position_risk)
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # 1st position_risk call faults - fails safe, stays 'open'
    assert sig['exec_status'] == 'open'
    execution.reconcile(st)  # 2nd CONSECUTIVE fault - still fails safe, not stuck or corrupted
    assert sig['exec_status'] == 'open'
    execution.reconcile(st)  # 3rd call succeeds (flat) - must finalize NOW, not stay stuck forever
    assert sig['exec_status'] == 'closed'
    assert any('اتقفلت' in s for s in sent)  # the close notification actually went out


def test_gating_call_recovery_clears_its_own_uncertainty_clock(monkeypatch):
    """Once the gating call succeeds again, a LATER failing streak must be timed fresh, not as a
    continuation of the earlier one."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(config, 'SL_LISTING_FAILURE_ALERT_SECONDS', 300)
    state = {'fail': True}

    def flaky_open_algo_orders(symbol):
        if state['fail']:
            raise be.BinanceAPIError(-2014, 'API-key format invalid.')
        return [{'clientAlgoId': 'SIG-SL'}]
    monkeypatch.setattr(be, 'open_algo_orders', flaky_open_algo_orders)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = 'SIG-SL'
    sig['entry_time'] = clock['t'].isoformat()
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)  # fails - streak starts
    clock['t'] = clock['t'] + timedelta(seconds=200)
    state['fail'] = False
    execution.reconcile(st)  # recovers before 5 minutes - clears the streak
    assert 'exec_open_algo_orders_failing_since' not in sig

    state['fail'] = True
    clock['t'] = clock['t'] + timedelta(seconds=299)
    execution.reconcile(st)  # a NEW streak, 299s old - must not look like 499s old
    assert sent == []


def test_sl_watchdog_tick_ignores_signals_whose_sl_is_not_believed_missing(monkeypatch):
    """Zero extra API calls for a healthy position - the watchdog only touches signals already
    flagged exec_sl_missing."""
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(1) or _position(2.0))
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_missing'] = False
    st = {'open': [sig], 'closed': []}

    execution.sl_watchdog_tick(st)

    assert calls == []


def test_sl_watchdog_tick_retries_a_flagged_signal_independently_of_the_user_stream(monkeypatch):
    """The watchdog never touches telegram/handle_user_stream_event at all - it must still
    successfully restore a missing SL purely through its own tick, exactly as it would with the
    user-data stream fully down."""
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {})
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_sl_missing'] = True
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}

    execution.sl_watchdog_tick(st)  # no stream event of any kind involved

    assert sig['exec_sl_missing'] is False


def test_sl_watchdog_reaches_the_deadline_close_on_its_own_fast_cadence(monkeypatch):
    """End-to-end: with the stream down (never simulated here at all) and only the watchdog
    ticking every SL_WATCHDOG_INTERVAL_SECONDS, a persistently-failing SL still gets force-closed
    once SL_PROTECTION_DEADLINE_SECONDS passes - well before an hourly reconcile ever would."""
    clock = {'t': datetime(2026, 1, 1, 0, 0, 0)}
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['t'])
    monkeypatch.setattr(config, 'SL_PROTECTION_DEADLINE_SECONDS', 60)
    monkeypatch.setattr(config, 'SL_WATCHDOG_INTERVAL_SECONDS', 10)
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('transient')))
    position_state = {'amt': 2.0}  # a real exchange would zero this out once the close succeeds
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(position_state['amt']))
    close_attempts = []

    def fake_close(*a, **k):
        close_attempts.append(1)
        position_state['amt'] = 0.0
        return {}
    monkeypatch.setattr(be, 'new_order', fake_close)
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['entry_time'] = clock['t'].isoformat()
    sig['exec_opened_at'] = clock['t'].isoformat()
    sig['exec_sl_missing'] = True
    st = {'open': [sig], 'closed': []}

    for _ in range(7):  # 7 x 10s ticks = 70s of watchdog-only retrying, past the 60s deadline
        execution.sl_watchdog_tick(st)
        clock['t'] = clock['t'] + timedelta(seconds=config.SL_WATCHDOG_INTERVAL_SECONDS)

    assert len(close_attempts) == 1  # closed exactly once - position_risk correctly reports flat afterward
    assert sig['exec_sl_restore_failures'] == 0


def test_entry_time_sl_failure_compounded_by_next_cycle_listing_failure_still_self_heals(monkeypatch):
    """Deterministic reproduction of the exact scenario Layer 9's long-run simulation found by
    chance (two independent fault-injection draws: entry-time SL placement, then the very next
    reconcile pass's own open_algo_orders check): a position can legitimately go 2 consecutive
    cycles without an SL - the entry attempt failed, and the next cycle couldn't even verify
    whether it exists - with NO bug involved, self-healing the moment either call succeeds
    again. This locks the scenario in independently of random luck, rather than relying on it
    recurring in the long-run simulation."""
    sig = _signal(entry=100.0, atr=2.0)
    sig['entry_time'] = trades.utcnow().isoformat()
    algo_calls = []

    # Cycle 0 (entry): SL placement itself fails.
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1) or (_ for _ in ()).throw(
        RuntimeError('transient entry-time fault')))
    execution._place_protective_orders(sig, 'PEPEUSDT', 'SELL', 2.0, 96.0, [None, 102.0, 104.0])
    assert sig['exec_sl_missing'] is True

    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])

    # Cycle 1 (first reconcile pass since entry): the gating listing call itself fails - fails
    # safe, does not even attempt _ensure_sl (see test_reconcile_fails_safe_when_open_algo_orders_
    # itself_errors) - this is the SECOND independent fault, compounding with cycle 0's.
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: (_ for _ in ()).throw(
        be.BinanceAPIError(-2014, 'API-key format invalid.')))
    execution.reconcile(st)
    assert sig['exec_sl_missing'] is True  # still missing - 2 consecutive cycles now, same as Layer 9 found
    assert len(algo_calls) == 1  # _ensure_sl was never even attempted this pass

    # Cycle 2: the listing call AND the placement call both recover - self-heals immediately,
    # exactly as designed.
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_calls.append(1))
    execution.reconcile(st)
    assert sig['exec_sl_missing'] is False
    assert len(algo_calls) == 2  # _ensure_sl retried (and succeeded) the moment it could run again


def test_finalize_close_sends_exactly_one_message_under_concurrent_callers(monkeypatch):
    """Real production bug: the hourly cycle's own reconcile and a stream-triggered one (e.g. a
    48h-exit's own market close firing an ORDER_TRADE_UPDATE the stream thread picks up almost
    instantly, while that SAME cycle's later reconcile step sees the identical now-flat position
    a moment after) raced past the old unlocked `if status == 'closed': return` check and both
    finalized - sending the "🏁 ... الصفقة اتقفلت" close message twice for one real close. The
    status flip is now claimed atomically under trades.LOCK before any of the slower per-close
    work runs, so only the thread that actually wins ever does that work."""
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    pnl_calls = []
    monkeypatch.setattr(journal, '_real_pnl_window',
                        lambda client, fsym, start_dt, end_dt, **k: pnl_calls.append(1) or (5.0, True))
    cancel_calls = []
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda s, f, ctx=execution._TESTNET_CTX, **k: cancel_calls.append(1))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    threads = [threading.Thread(target=execution._finalize_close, args=(sig, 'PEPEUSDT')) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert len(sent) == 1  # exactly one close message, no matter how many threads raced in
    assert len(pnl_calls) == 1  # income fetched exactly once, not once per racing thread
    assert len(cancel_calls) == 1
    assert sig['exec_status'] == 'closed'


def test_reconcile_recovers_orphans_before_processing_tracked_signals(monkeypatch):
    """reconcile() must run recover_orphaned_entries() first, every pass - not just at startup,
    since a stream-triggered reconcile can fire well before the next hourly cycle."""
    order = []
    monkeypatch.setattr(execution, 'recover_orphaned_entries', lambda st, ctx=None: order.append('recover'))
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: order.append('position_risk') or [])
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}

    execution.reconcile(st)

    assert order[0] == 'recover'


# ---------------- migration: orders placed by a pre-trades-plans deployment ----------------
#
# Real incident: after deploying trades-plans, a redeploy's reconcile pass logged UNIUSDT's SL,
# TP2, and TP3 as all "missing" and began restoring them - right next to orders an OLDER
# deployment had already placed and left resting on the real exchange, because that older
# deployment's signal never had exec_sl_client_algo_id/exec_tp2_client_id/exec_tp3_client_id
# persisted into state at all (whether from an older field-naming scheme, or a gap in what got
# saved). _adopt_existing_by_prefix (see its own docstring) fixes this at BOTH layers: the crude
# listing pre-check in _ensure_protective_orders_present/rebalance_tp_legs (which gates the
# "missing"/"NO stop-loss" log lines and alerts themselves) and _ensure_sl/_ensure_tp's own
# exact-id existence check (which gates the actual placement call).

def test_migration_old_deployment_orders_are_recognized_not_duplicated(monkeypatch, caplog):
    """State + exchange orders exactly as a pre-trades-plans deployment would have left them
    (no stored client ids at all, real orders resting under the oldest unsuffixed id format
    this module has ever used), then the current code reconciles. Expect NO missing-order log
    lines, NO duplicate placement, and the real ids adopted into state."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()  # not 48h-overdue - isolates this to migration
    # Deliberately NOT set: exec_sl_client_algo_id, exec_tp2_client_id, exec_tp3_client_id - the
    # pre-trades-plans persistence gap this test reproduces.
    st = {'open': [sig], 'closed': []}
    old_sl_id = f"{sig['id']}-SL"
    old_tp2_id = f"{sig['id']}-TP2"
    old_tp3_id = f"{sig['id']}-TP3"
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [
        {'clientAlgoId': old_sl_id, 'algoStatus': 'NEW', 'type': 'STOP_MARKET'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': old_tp2_id, 'status': 'NEW'},
        {'clientOrderId': old_tp3_id, 'status': 'NEW'}])
    algo_write_calls, order_write_calls = [], []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_write_calls.append(k))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_write_calls.append(k))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    with caplog.at_level('WARNING'):
        execution.reconcile(st)

    assert algo_write_calls == []  # no duplicate SL placed
    assert order_write_calls == []  # no duplicate TP placed
    assert sent == []  # no false "NO stop loss"/"missing" alert sent
    assert not any('NO stop-loss' in r.message or 'order missing' in r.message for r in caplog.records)
    assert sig['exec_sl_client_algo_id'] == old_sl_id  # the REAL resting id, adopted
    assert sig['exec_tp2_client_id'] == old_tp2_id
    assert sig['exec_tp3_client_id'] == old_tp3_id


def test_migration_still_detects_a_genuinely_missing_sl_with_no_stored_id(monkeypatch):
    """The flip side: no stored id AND nothing resting under any prefix-matching id either -
    this must still be caught and restored, not silently treated as fine."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])  # genuinely nothing resting
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    algo_write_calls = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo_write_calls.append(k) or {})

    execution.reconcile(st)

    assert len(algo_write_calls) == 1  # genuinely missing - correctly restored
    assert sig['exec_sl_client_algo_id'] == f"{sig['id']}-SL"


def test_adopt_existing_by_prefix_ignores_an_unrelated_orders_id():
    sig = {'id': 'AAAUSDT-2026010100'}
    listing = [{'clientAlgoId': 'BBBUSDT-2026010100-SL'}]  # a different signal's SL
    found = execution._adopt_existing_by_prefix(sig, 'exec_sl_client_algo_id',
                                                f"{sig['id']}-SL", listing, 'clientAlgoId')
    assert found is None
    assert 'exec_sl_client_algo_id' not in sig


def test_adopt_existing_by_prefix_matches_any_old_suffix_variant():
    sig = {'id': 'AAAUSDT-2026010100'}
    old_id = f"{sig['id']}-SL-g3-oldscheme"  # any suffix this module has ever appended
    listing = [{'clientAlgoId': old_id}]
    found = execution._adopt_existing_by_prefix(sig, 'exec_sl_client_algo_id',
                                                f"{sig['id']}-SL", listing, 'clientAlgoId')
    assert found is not None
    assert sig['exec_sl_client_algo_id'] == old_id


# ---------------- /exec_debug: READ-ONLY diagnostic ----------------

def test_debug_orders_text_never_places_or_cancels_anything(monkeypatch):
    """The core safety guarantee: /exec_debug must be able to run on a REAL account without
    ever risking a write. Every write-capable call raises if even attempted."""
    def _boom(*a, **k):
        raise AssertionError('debug_orders_text must never call a write-capable function')
    for name in ('new_order', 'new_algo_order', 'cancel_order', 'cancel_all_open_orders',
                'cancel_all_algo_open_orders', 'set_margin_type', 'set_leverage'):
        monkeypatch.setattr(be, name, _boom)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': 'X-TP2', 'status': 'NEW'}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': 'X-SL', 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)  # a read - legitimately called
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}

    execution.debug_orders_text('PEPEUSDT', st)  # must not raise


def test_debug_orders_text_recognizes_a_tracked_signals_own_orders(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.0
    sl_id, tp2_id, tp3_id = f"{sig['id']}-SL", f"{sig['id']}-TP2", f"{sig['id']}-TP3"
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': tp2_id, 'status': 'NEW'}, {'clientOrderId': tp3_id, 'status': 'NEW'}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sl_id, 'algoStatus': 'NEW'}])

    text = execution.debug_orders_text('PEPEUSDT', st)

    assert 'FOUND' in text
    assert 'missing' not in text
    assert 'Unrecognized' not in text
    assert 'DUPLICATES' not in text
    assert '✅ no unrecognized orders, no duplicates' in text


def test_debug_orders_text_flags_an_unrecognized_order(monkeypatch):
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': 'SOME-MANUAL-ORDER', 'status': 'NEW'}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)

    text = execution.debug_orders_text('PEPEUSDT', st)

    assert 'Unrecognized orders (1)' in text
    assert 'SOME-MANUAL-ORDER' in text


def test_debug_orders_text_flags_a_duplicate_leg(monkeypatch):
    """The exact UNIUSDT-class scenario: two TP2 orders both resting for the same signal."""
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': f"{sig['id']}-TP2", 'status': 'NEW'},
        {'clientOrderId': f"{sig['id']}-TP2-g1", 'status': 'NEW'}])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)

    text = execution.debug_orders_text('PEPEUSDT', st)

    assert 'DUPLICATES (1)' in text
    assert 'TP2' in text


def test_debug_orders_text_shows_filled_instead_of_missing_with_price_and_time(monkeypatch):
    """The exact UNIUSDT fix: a leg already recorded as filled (by a prior rebalance_tp_legs
    pass) must show FILLED with its price, never 'missing' - and the position size must be
    reported as consistent with that leg being gone."""
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp2_filled_at'] = '2026-11-09T12:00:00'
    sig['exec_tp2_filled_price'] = '104.0'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))  # half remains
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': sig['exec_sl_client_algo_id'], 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': f"{sig['id']}-TP3", 'status': 'NEW'}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)

    text = execution.debug_orders_text('PEPEUSDT', st)

    assert 'TP2: expected~' in text and 'FILLED at 2026-11-09T12:00:00 @ 104.0' in text
    assert 'missing' not in text  # SL found, TP2 filled, TP3 found - nothing genuinely missing
    assert '✅ position size matches accounted legs' in text


def test_debug_orders_text_flags_a_position_size_mismatch(monkeypatch):
    """If the real position doesn't match what the accounted-for (found/filled) legs predict,
    that's worth a human looking at - flag it instead of silently reporting everything fine."""
    sig = _signal(entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    st = {'open': [sig], 'closed': []}
    # nothing found open, nothing filled, yet the real position is already down to 1 (should be
    # 4, since nothing is accounted for as closed) - a genuine mismatch.
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(1.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': f"{sig['id']}-SL", 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)

    text = execution.debug_orders_text('PEPEUSDT', st)

    assert '⚠️ position size mismatch' in text


# ---------------- a filled TP leg must never look like a missing one ----------------
#
# Real incident: a UNIUSDT TP2 filled (took profit on half the position) while the bot was down.
# On restart, rebalance_tp_legs's own open-orders listing check can't tell "filled" apart from
# "missing" (a FILLED order is just as absent from that listing as a cancelled one) - it logged
# "TP2 order missing - restoring" on every startup. _ensure_tp's own SEPARATE exact-id lookup
# (query_order, which DOES return FILLED orders) happened to catch it before any real duplicate
# was placed - but the false alarm itself (the log line, the wasted lookup) is still a real bug:
# rebalance_tp_legs must recognize FILLED directly, not rely on a downstream function to save it.

def test_rebalance_recognizes_a_filled_tp_leg_never_attempts_to_restore_it(monkeypatch, caplog):
    """TP2 filled (half the position, CURRENT plan's own 50/50 split) while the bot was down;
    TP3 and the SL are both still genuinely resting. On reconcile: no restore attempt for TP2,
    no 'missing' log line, and the fill gets recorded for /exec_debug to show."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_tp3_client_id'] = f"{sig['id']}-TP3"
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))  # half remains
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [
        {'clientAlgoId': sig['exec_sl_client_algo_id'], 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [
        {'clientOrderId': sig['exec_tp3_client_id'], 'status': 'NEW'}])  # TP2 NOT in the listing

    def fake_query_order(symbol, client_id):
        if client_id == sig['exec_tp2_client_id']:
            return {'orderId': 1, 'status': 'FILLED', 'avgPrice': '104.0', 'executedQty': '2.0'}
        return None
    monkeypatch.setattr(be, 'query_order', fake_query_order)
    order_write_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_write_calls.append(k))
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    with caplog.at_level('WARNING'):
        execution.reconcile(st)

    assert order_write_calls == []  # never attempted to re-place the filled TP2
    assert not any('TP2' in r.message and 'missing' in r.message for r in caplog.records)
    assert sent == []  # no false alert
    assert sig['exec_tp2_filled_at'] is not None
    assert sig['exec_tp2_filled_price'] == '104.0'
    assert 'exec_tp2_restore_failures' not in sig or sig['exec_tp2_restore_failures'] == 0


def test_rebalance_recognizes_a_filled_leg_via_position_size_even_with_no_id_at_all(monkeypatch):
    """The migration-gap case: no stored id, and the real order record for this leg predates
    this deployment (query_order finds nothing under any id we know) - the real remaining
    position size alone (already smaller than intended minus this leg's own share) is enough to
    recognize it as filled, since reduceOnly can never have shrunk it any other way."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': f"{sig['id']}-SL", 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': f"{sig['id']}-TP3", 'status': 'NEW'}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)  # no record at all for TP2
    order_write_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_write_calls.append(k))

    execution.reconcile(st)

    assert order_write_calls == []
    assert sig['exec_tp2_filled_at'] is not None


def test_rebalance_still_restores_a_genuinely_missing_tp_when_position_size_doesnt_corroborate(monkeypatch):
    """The flip side: no id, no listing match, AND the real position is still the FULL intended
    size - nothing corroborates a fill, so this must still be treated as genuinely missing and
    restored, not silently skipped."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(4.0))  # full size - nothing filled
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': f"{sig['id']}-SL", 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': f"{sig['id']}-TP3", 'status': 'NEW'}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    order_write_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_write_calls.append(k) or {})

    execution.reconcile(st)

    assert len(order_write_calls) == 1  # genuinely missing - correctly restored
    assert 'exec_tp2_filled_at' not in sig


def test_rebalance_treats_a_definitively_cancelled_leg_as_missing_not_filled(monkeypatch):
    """A CANCELED status (a real, not-filled, not-missing-data answer) must never be confused
    with FILLED - it's still genuinely missing and must be restored."""
    sig = _signal(side='LONG', entry=100.0, atr=2.0)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 4.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(4.0))
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': f"{sig['id']}-SL", 'algoStatus': 'NEW'}])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': f"{sig['id']}-TP3", 'status': 'NEW'}])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id:
                        {'orderId': 1, 'status': 'CANCELED'} if client_id == sig['exec_tp2_client_id'] else None)
    order_write_calls = []
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: order_write_calls.append(k) or {})

    execution.reconcile(st)

    assert len(order_write_calls) == 1
    assert 'exec_tp2_filled_at' not in sig
