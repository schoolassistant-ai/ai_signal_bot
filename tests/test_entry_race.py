"""T0.4c: the entry/recovery race (ONDOUSDT 2026-11-11, BTCUSDT 2026-11-12) and the -4116 handling.
No network: binance_execution (be) is mocked. A "stream thread" is simulated by calling the same functions
(recover_orphaned_entries / handle_user_stream_event) from INSIDE the fake entry order, i.e. exactly in the
window between the fill becoming visible and the entry thread recording it."""
import json
import threading
from datetime import datetime, timedelta

import pytest

import account_sync
import binance_execution as be
import config
import execution
import telegram
import trades


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 0.3)
    execution._blocked['hedge'] = False
    execution._last_stream_reconcile['t'] = 0.0
    execution._TESTNET_CTX.inflight.clear()
    # no test may reach the network: any unpatched exchange call fails loudly instead of connecting
    def _no_network(*a, **k):
        raise AssertionError('network access attempted in a test')
    monkeypatch.setattr(be, '_request', _no_network)
    monkeypatch.setattr(execution.live_be, '_request', _no_network)
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})


def _signal(symbol='PEPEUSDT'):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t0, 100.0, 2.0, 0.5, symbol)
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 7
    return sig


def _position(amt):
    return [{'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': amt, 'entry_price': 100.0,
             'mark_price': 100.0, 'liquidation_price': 90.0, 'leverage': 10, 'margin_type': 'ISOLATED',
             'unrealized_pnl': 0.0, 'update_time': 1}]


class Exchange:
    """Tiny stateful fake: MARKET entry fills at once; algo/limit orders reject a reused id with -4116 like the
    real API; `on_fill` runs inside the entry call (= the stream thread acting in the race window)."""

    def __init__(self, monkeypatch, on_fill=None):
        self.filled = False
        self.algo, self.orders, self.algo_calls, self.order_calls = {}, {}, [], []
        self.on_fill = on_fill
        monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.5) if self.filled else [])
        monkeypatch.setattr(be, 'new_order', self.new_order)
        monkeypatch.setattr(be, 'new_algo_order', self.new_algo_order)
        monkeypatch.setattr(be, 'query_algo_order', lambda cid: self.algo.get(cid))
        monkeypatch.setattr(be, 'query_order', lambda sym, cid: self.orders.get(cid))
        monkeypatch.setattr(be, 'open_algo_orders', lambda sym: [o for o in self.algo.values() if o['algoStatus'] == 'NEW'])
        monkeypatch.setattr(be, 'open_orders', lambda sym: [o for o in self.orders.values() if o['status'] == 'NEW'])

    def new_order(self, symbol, side, order_type, quantity=None, price=None, reduce_only=None, time_in_force=None,
                  new_client_order_id=None, **kw):
        if order_type == 'MARKET':
            self.filled = True
            order = {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(quantity), 'status': 'FILLED',
                     'clientOrderId': new_client_order_id}
            self.orders[new_client_order_id] = order
            if self.on_fill:
                self.on_fill()
            return dict(order)
        if new_client_order_id in self.orders:
            raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        order = {'orderId': 2, 'symbol': symbol, 'side': side, 'type': order_type, 'price': str(price),
                 'reduceOnly': True if reduce_only else False, 'status': 'NEW', 'clientOrderId': new_client_order_id}
        self.orders[new_client_order_id] = order
        self.order_calls.append(new_client_order_id)
        return dict(order)

    def new_algo_order(self, symbol, side, algo_type, trigger_price=None, close_position=None, quantity=None,
                       reduce_only=None, working_type=None, client_algo_id=None, position_side=None):
        if client_algo_id in self.algo:
            raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        self.algo[client_algo_id] = {'algoId': 1, 'clientAlgoId': client_algo_id, 'algoStatus': 'NEW', 'symbol': symbol,
                                     'side': side, 'orderType': algo_type, 'triggerPrice': str(trigger_price),
                                     'closePosition': bool(close_position)}
        self.algo_calls.append(client_algo_id)
        return dict(self.algo[client_algo_id])


@pytest.fixture
def sent(monkeypatch):
    msgs = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: msgs.append(text) or 1)
    return msgs


# ---------------- 1) the race itself ----------------

@pytest.mark.parametrize('how', ['recover', 'stream_event', 'reconcile'])
def test_a_stream_triggered_pass_in_the_fill_window_leaves_the_in_flight_entry_alone(monkeypatch, sent, how):
    sig = _signal()
    st = {'open': [sig], 'closed': []}

    def stream_thread():
        if how == 'recover':
            execution.recover_orphaned_entries(st)
        elif how == 'stream_event':
            execution.handle_user_stream_event(st, json.dumps({'e': 'ORDER_TRADE_UPDATE'}))
        else:
            execution.reconcile(st)
    ex = Exchange(monkeypatch, on_fill=stream_thread)

    execution.on_signal_sent(st, sig)

    assert sig['exec_status'] == 'open'
    assert ex.algo_calls == [f"{sig['id']}-SL"], 'exactly ONE SL placement: the entry thread\'s own'
    assert len(ex.order_calls) == len(set(ex.order_calls)), 'no TP placed twice'
    assert sig.get('exec_sl_missing') is False
    assert not [m for m in sent if 'URGENT' in m or 'استرجعنا' in m], sent
    assert execution._TESTNET_CTX.inflight == {}, 'the in-flight registration is always released'


def test_in_flight_registration_is_released_even_when_the_entry_raises(monkeypatch):
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    execution.on_signal_sent(st, sig)
    assert execution._TESTNET_CTX.inflight == {}


def test_orphan_recovery_still_adopts_when_nothing_is_in_flight(monkeypatch):
    sig = _signal()
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}
    ex = Exchange(monkeypatch)
    ex.filled = True
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'open' and sig['exec_qty'] == 2.5
    assert ex.algo_calls == [f"{sig['id']}-SL"]


def test_in_flight_skip_expires_after_the_cap(monkeypatch):
    """A hung entry thread must not keep recovery/watchdog away: after ENTRY_INFLIGHT_MAX_SECONDS they act."""
    sig = _signal()
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    sig['entry_time'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': []}
    ex = Exchange(monkeypatch)
    ex.filled = True
    execution._inflight_begin(sig, execution._TESTNET_CTX)
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering' and ex.algo_calls == []          # inside the window: skipped
    monkeypatch.setattr(config, 'ENTRY_INFLIGHT_MAX_SECONDS', 0)
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'open' and ex.algo_calls == [f"{sig['id']}-SL"]   # window over: protection resumes


def test_cap_default_is_well_under_the_sl_deadline():
    assert config.ENTRY_INFLIGHT_MAX_SECONDS == 30
    assert config.ENTRY_INFLIGHT_MAX_SECONDS < config.SL_PROTECTION_DEADLINE_SECONDS


def test_watchdog_and_reconcile_skip_an_in_flight_signal_but_not_others(monkeypatch):
    a, b = _signal('PEPEUSDT'), _signal('DOGEUSDT')
    for s in (a, b):
        s['exec_status'] = 'open'
        s['exec_qty'] = 2.5
        s['exec_sl_missing'] = True
    st = {'open': [a, b], 'closed': []}
    seen = []
    monkeypatch.setattr(execution, '_reconcile_one', lambda sig, fsym, ctx, **k: seen.append(sig['id']))
    execution._inflight_begin(a, execution._TESTNET_CTX)
    execution.sl_watchdog_tick(st)
    execution.reconcile(st)
    assert seen == [b['id'], b['id']]


def test_entry_inside_trades_lock_does_not_deadlock(monkeypatch):
    """bot.py runs the whole signal loop INSIDE trades.LOCK (a plain, non-reentrant Lock): the in-flight/CAS
    machinery must never take it."""
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    Exchange(monkeypatch)

    def run():
        with trades.LOCK:
            execution.on_signal_sent(st, sig)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive(), 'deadlock: the entry flow blocked on trades.LOCK'
    assert sig['exec_status'] == 'open'


def test_a_concurrent_thread_does_not_block_behind_the_entry_and_does_not_touch_it(monkeypatch, sent):
    """Real threads: the 'stream thread' runs a full reconcile while the entry thread is parked inside the entry call."""
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    gate, parked, result = threading.Event(), threading.Event(), {}
    ex = Exchange(monkeypatch)
    real_new_order = ex.new_order

    def parked_new_order(*a, **k):
        out = real_new_order(*a, **k)
        if k.get('new_client_order_id', '').endswith('-E'):
            parked.set()
            gate.wait(10)
        return out
    monkeypatch.setattr(be, 'new_order', parked_new_order)
    entry = threading.Thread(target=lambda: execution.on_signal_sent(st, sig), daemon=True)
    entry.start()
    assert parked.wait(10)

    other = threading.Thread(target=lambda: (execution.recover_orphaned_entries(st), execution.reconcile(st)), daemon=True)
    other.start()
    other.join(5)
    result['other_done'] = not other.is_alive()
    gate.set()
    entry.join(10)

    assert result['other_done'], 'the stream-side pass must not wait for the entry thread'
    assert sig['exec_status'] == 'open'
    assert ex.algo_calls == [f"{sig['id']}-SL"]
    assert not [m for m in sent if 'URGENT' in m], sent


# ---------------- 2) compare-and-set transitions ----------------

def test_mark_error_with_expect_does_not_overwrite_a_status_that_changed():
    sig = _signal()
    sig['exec_status'] = 'open'
    execution._mark_error(sig, 'late failure', expect=('entering',))
    assert sig['exec_status'] == 'open' and 'exec_skip_reason' not in sig
    sig['exec_status'] = 'entering'
    execution._mark_error(sig, 'real failure', expect=('entering',))
    assert sig['exec_status'] == 'error' and sig['exec_skip_reason'] == 'real failure'


def test_commit_open_states(sent):
    ctx = execution._TESTNET_CTX
    s1 = _signal(); s1['exec_status'] = 'entering'
    assert execution._commit_open(s1, ctx, 'X') and s1['exec_status'] == 'open'
    s2 = _signal(); s2['exec_status'] = 'open'                       # recovery adopted it first
    assert execution._commit_open(s2, ctx, 'X') and s2['exec_status'] == 'open'
    s3 = _signal(); s3['exec_status'] = 'error'                      # wrongly errored, but our fill exists
    assert execution._commit_open(s3, ctx, 'X') and s3['exec_status'] == 'open'
    s4 = _signal(); s4['exec_status'] = 'closed'                     # anything else is NOT overwritten
    assert not execution._commit_open(s4, ctx, 'X') and s4['exec_status'] == 'closed'
    assert f"{ctx.telegram_prefix} 🚨 X: حالة الصفقة اتغيرت أثناء الدخول (closed) - راجعها يدوي" in sent     # G7: exact string


def test_recovery_never_marks_an_in_flight_signal_as_never_confirmed(monkeypatch):
    """The other race direction: recovery runs before the fill is visible -> must NOT write 'entry never confirmed'."""
    sig = _signal()
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    st = {'open': [sig], 'closed': []}
    Exchange(monkeypatch)           # nothing filled yet
    execution._inflight_begin(sig, execution._TESTNET_CTX)
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering'
    execution._inflight_end(sig, execution._TESTNET_CTX)
    execution.recover_orphaned_entries(st)                           # a true orphan with nothing on the exchange
    assert sig['exec_status'] == 'error'


# ---------------- 3) -4116 on the SL ----------------

def _sl_call(monkeypatch, found, lookup_raises=False, fail_places=True):
    sig = _signal()
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.5
    placed = {}

    def dup(*a, **k):
        placed['trigger'] = k['trigger_price']
        raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
    monkeypatch.setattr(be, 'new_algo_order', dup)

    def lookup(cid):
        if lookup_raises:
            raise RuntimeError('timeout')
        if found is None:
            return None
        o = {'clientAlgoId': cid, 'algoStatus': 'NEW', 'symbol': 'PEPEUSDT', 'side': 'SELL', 'orderType': 'STOP_MARKET',
             'triggerPrice': str(placed['trigger']), 'closePosition': True}
        o.update(found)
        return o
    # the existence check at the top of _ensure_sl must still say "not there" so that it tries to place
    calls = {'n': 0}

    def query(cid):
        calls['n'] += 1
        return None if calls['n'] == 1 else lookup(cid)
    monkeypatch.setattr(be, 'query_algo_order', query)
    _, sl_disp, _ = trades._futures_anchor(sig)
    return sig, execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp)


def test_sl_4116_with_a_matching_order_is_accepted(monkeypatch):
    sig, result = _sl_call(monkeypatch, found={})
    assert result == 'exists' and sig['exec_sl_missing'] is False and sig['exec_sl_last_confirmed_at']


@pytest.mark.parametrize('bad', [
    {'triggerPrice': '1.0'}, {'side': 'BUY'}, {'symbol': 'OTHERUSDT'}, {'orderType': 'STOP'},
    {'closePosition': False}, {'algoStatus': 'CANCELED'}, {'algoStatus': 'FINISHED'}, {'algoStatus': None}])
def test_sl_4116_with_a_mismatching_order_stays_a_failure(monkeypatch, bad):
    sig, result = _sl_call(monkeypatch, found=bad)
    assert result == 'failed' and sig['exec_sl_missing'] is True


def test_sl_4116_whose_lookup_call_fails_is_unknown_not_a_failure(monkeypatch):
    sig, result = _sl_call(monkeypatch, found={}, lookup_raises=True)
    assert result == 'unknown' and sig['exec_sl_missing'] is True       # watchdog keeps looking


def test_sl_4116_with_nothing_found_is_an_inconsistency_and_counts_as_a_failure(monkeypatch):
    sig, result = _sl_call(monkeypatch, found=None)
    assert result == 'failed' and sig['exec_sl_missing'] is True


def test_unknown_does_not_count_as_a_failed_restore_attempt_but_the_deadline_still_applies(monkeypatch, sent):
    sig = _signal()
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.5
    sig['exec_entry_price'] = 100.0
    sig['exec_opened_at'] = trades.utcnow().isoformat()
    Exchange(monkeypatch).filled = True
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(be.BinanceAPIError(-4116, 'dup')))
    monkeypatch.setattr(be, 'query_algo_order', lambda cid: (_ for _ in ()).throw(RuntimeError('timeout')))
    closed = []
    monkeypatch.setattr(execution, '_market_close_now', lambda *a, **k: closed.append(1) or True)
    for _ in range(6):                                                    # far more than MAX_SL_RESTORE_ATTEMPTS
        execution._ensure_protective_orders_present(sig, 'PEPEUSDT', remaining_amt=2.5)
    assert sig.get('exec_sl_restore_failures', 0) == 0
    assert closed == [], 'no force-close while the deadline has not passed'
    assert not [m for m in sent if 'Stop Loss' in m and 'وفشلنا' in m], 'no false "could not restore" alert'
    sig['exec_sl_last_confirmed_at'] = (trades.utcnow() - timedelta(seconds=config.SL_PROTECTION_DEADLINE_SECONDS + 5)).isoformat()
    execution._ensure_protective_orders_present(sig, 'PEPEUSDT', remaining_amt=2.5)
    assert closed == [1], 'the 60 s deadline still force-closes a position whose SL cannot be confirmed'


# ---------------- 4) -4116 on a TP ----------------

def _tp_call(monkeypatch, found, lookup_raises=False):
    sig = _signal()
    sig['exec_status'] = 'open'
    state = {'n': 0, 'px': None}

    def dup(symbol, side, order_type, quantity=None, price=None, **k):
        state['px'] = price
        raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
    monkeypatch.setattr(be, 'new_order', dup)

    def query(symbol, cid):
        state['n'] += 1
        if state['n'] == 1:
            return None
        if lookup_raises:
            raise RuntimeError('timeout')
        if found is None:
            return None
        o = {'symbol': 'PEPEUSDT', 'side': 'SELL', 'type': 'LIMIT', 'reduceOnly': True, 'price': str(state['px']),
             'status': 'NEW', 'clientOrderId': cid}
        o.update(found)
        return o
    monkeypatch.setattr(be, 'query_order', query)
    return sig, execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0)


def test_tp_4116_matching_is_accepted(monkeypatch):
    assert _tp_call(monkeypatch, found={})[1] is True


@pytest.mark.parametrize('bad', [{'price': '1'}, {'side': 'BUY'}, {'type': 'MARKET'}, {'reduceOnly': False},
                                 {'status': 'CANCELED'}, {'status': 'FILLED'}, {'symbol': 'X'}])
def test_tp_4116_mismatching_stays_a_failure(monkeypatch, bad):
    assert _tp_call(monkeypatch, found=bad)[1] is False


def test_tp_4116_with_nothing_found_is_a_failure(monkeypatch):
    assert _tp_call(monkeypatch, found=None)[1] is False


def test_tp_4116_whose_lookup_call_fails_is_none_and_rebalance_does_not_count_it(monkeypatch):
    sig, result = _tp_call(monkeypatch, found={}, lookup_raises=True)
    assert result is None
    # rebalance: a None result must not bump the restore-failure counter
    sig['exec_qty'] = 2.5
    monkeypatch.setattr(execution, '_ensure_tp', lambda *a, **k: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'query_order', lambda symbol, cid: None)
    execution.rebalance_tp_legs(sig, 'PEPEUSDT', opp_side='SELL', tp_disp=trades._futures_anchor(sig)[2], remaining_amt=2.5)
    assert not any(k.endswith('_restore_failures') and sig[k] for k in sig)


def test_inflight_guard_is_released_as_soon_as_the_entrys_own_sl_step_fails(monkeypatch):
    """A failed/unknown SL must not be shielded from the watchdog while the TP legs and the Telegram message follow."""
    sig = _signal()
    sig['exec_status'] = 'open'
    execution._inflight_begin(sig, execution._TESTNET_CTX)
    monkeypatch.setattr(execution, '_ensure_sl', lambda *a, **k: 'failed')
    monkeypatch.setattr(execution, '_tp_legs', lambda *a, **k: [])
    execution._place_protective_orders(sig, 'PEPEUSDT', 'SELL', 2.5, 98.0, [101.0, 102.0, 103.0])
    assert not execution.is_entry_in_flight(sig)


def test_inflight_guard_stays_while_the_sl_is_confirmed(monkeypatch):
    sig = _signal()
    execution._inflight_begin(sig, execution._TESTNET_CTX)
    monkeypatch.setattr(execution, '_ensure_sl', lambda *a, **k: 'exists')
    monkeypatch.setattr(execution, '_tp_legs', lambda *a, **k: [])
    execution._place_protective_orders(sig, 'PEPEUSDT', 'SELL', 2.5, 98.0, [101.0, 102.0, 103.0])
    assert execution.is_entry_in_flight(sig)
