"""Real-money safety: a transient failure of an ALREADY-FILLED order's existence check must never
cause that order to be re-placed and fill a second time.

Root cause (found via the Layer-9 long-run simulation's stress run, 2026-11-04): _ensure_tp's own
existence check (query_order) is explicitly "fail open" - if the check itself errors, it attempts
to place anyway, on the assumption that Binance's own clientOrderId de-duplication would safely
reject a genuine duplicate rather than ever double-executing it for real. That assumption was
correct for the REAL Binance API, but neither the production code (_ensure_tp/_ensure_sl) nor the
long-run simulation's FakeExchange actually modeled Binance's rejection (-2010, "Duplicate order
sent") at all - the FakeExchange's new_order/new_algo_order unconditionally overwrote the stored
order by its client id, silently resurrecting an ALREADY-FILLED order as a fresh resting one,
which could then fill a SECOND time once price crossed its level again - over-committing more
quantity than the real remaining position, and in one observed case, flipping the position short
(after which it could never be properly SL-protected again, since its qty no longer matched
reality). Fixed by: (1) binance_execution.py/binance_live_execution.py gaining
ERR_DUPLICATE_ORDER = -2010; (2) execution.py's _ensure_tp/_ensure_sl treating that specific
rejection as "already handled" (not a failure); (3) the long-run simulation's FakeExchange now
actually raising it for a reused client id, like real Binance does."""
from datetime import datetime, timedelta

import pytest

import binance_execution as be
import config
import execution
import trades
from test_long_run_simulation import FakeExchange, _patch_fake_exchange


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    execution._TESTNET_CTX.blocked['hedge'] = False


def _signal(plan='TP2'):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal('LINKUSDT', 'LINK', 0.01, 'LONG', t0, 12.0, 1.0, 0.5, 'LINKUSDT',
                             exit_plan=plan)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 10.0
    sig['exec_entry_price'] = 12.0
    sig['exec_opened_at'] = t0.isoformat()
    sig['entry'] = 12.0
    sig['sl'] = 11.0
    sig['tp'] = [12.5, 13.0, 13.5]
    return sig


# ---------------- unit: _ensure_tp / _ensure_sl treat ERR_DUPLICATE_ORDER as success ----------------

def test_ensure_tp_treats_duplicate_rejection_as_already_placed_not_a_failure(monkeypatch):
    """The existence check fails/faults (simulated), so _ensure_tp attempts to place anyway - but
    the leg already exists for real (filled or open), so Binance rejects it as a duplicate. This
    must be treated as success (the leg IS protected/handled), never as a genuine failure that
    burns a retry attempt or triggers a false 'give up' alert."""
    sig = _signal()
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: (_ for _ in ()).throw(
        RuntimeError('transient network error')))
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(
        be.BinanceAPIError(be.ERR_DUPLICATE_ORDER, 'Duplicate order sent.')))

    ok = execution._ensure_tp(sig, 'LINKUSDT', 'SELL', 'tp1', 5.0, 12.5, execution._TESTNET_CTX)

    assert ok is True


def test_ensure_sl_treats_duplicate_rejection_as_already_placed_not_a_failure(monkeypatch):
    sig = _signal()
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: (_ for _ in ()).throw(
        RuntimeError('transient network error')))
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(
        be.BinanceAPIError(be.ERR_DUPLICATE_ORDER, 'Duplicate order sent.')))

    result = execution._ensure_sl(sig, 'LINKUSDT', 'SELL', 11.0, execution._TESTNET_CTX)

    assert result == 'exists'
    assert sig.get('exec_sl_missing') is not True


# ---------------- end-to-end: the exact over-commit/short-flip sequence, deterministically ----------------

def test_a_filled_leg_whose_existence_check_faults_is_never_resurrected_and_refilled(monkeypatch):
    """Direct reproduction of the simulation's actual failure: a TP2-plan signal's TP1 leg fills
    for real (price crosses its level). A LATER reconcile pass's existence check for that SAME
    leg transiently fails (simulated network blip), which used to make _ensure_tp blindly re-place
    it - resurrecting a FILLED order as a fresh resting one. With the fix, FakeExchange itself now
    rejects the re-placement as a duplicate (matching real Binance), and _ensure_tp correctly
    treats that as 'already handled' - so when price later crosses TP1's level AGAIN, there must
    be no second fill, and the position must never go negative (short) from over-committed legs."""
    fake = FakeExchange({'LINKUSDT': 12.0}, fault_rate=0.0)
    _patch_fake_exchange(monkeypatch, fake)
    sig = _signal(plan='TP2')
    monkeypatch.setattr(trades, 'utcnow',
                        lambda: datetime.fromisoformat(sig['entry_time']) + timedelta(hours=2))
    fake.positions['LINKUSDT'] = {'amt': 10.0, 'entry_price': 12.0}
    st = {'open': [], 'closed': [sig]}

    execution.reconcile(st, execution._TESTNET_CTX)  # places SL + TP1(5.0) + TP2(5.0)
    assert fake.orders[f"{sig['id']}-TP1"]['_open'] is True

    # TP1's level crosses for real - it fills, reducing the position by its own 5.0 leg.
    fake.tick('LINKUSDT', 12.4, 12.6, 12.3, 12.55)
    assert fake.positions['LINKUSDT']['amt'] == pytest.approx(5.0)
    assert fake.orders[f"{sig['id']}-TP1"]['_open'] is False

    # A later reconcile pass's existence check for the (now-filled) TP1 leg transiently fails -
    # _ensure_tp attempts to place it again, but FakeExchange rejects it as a duplicate (the SAME
    # client id already has a stored order under it, filled or not) - exactly like real Binance.
    real_query_order = be.query_order
    def flaky_query_order(symbol, client_id):
        if client_id == f"{sig['id']}-TP1":
            raise RuntimeError('simulated transient network error')
        return real_query_order(symbol, client_id)
    monkeypatch.setattr(be, 'query_order', flaky_query_order)

    execution.reconcile(st, execution._TESTNET_CTX)

    # TP1 must still be exactly as it was after its real fill - never resurrected as open again.
    assert fake.orders[f"{sig['id']}-TP1"]['_open'] is False
    assert fake.positions['LINKUSDT']['amt'] == pytest.approx(5.0)

    # Price later crosses TP1's level AGAIN (a later candle spike) - since the order is correctly
    # still closed (not resurrected), this must NOT trigger a second fill.
    fake.tick('LINKUSDT', 12.6, 12.7, 12.5, 12.65)
    assert fake.positions['LINKUSDT']['amt'] == pytest.approx(5.0), \
        'TP1 must never fill a second time - the position must not over-commit or flip short'

    # TP2 (still genuinely open) fills normally afterward, bringing the position to exactly flat.
    fake.tick('LINKUSDT', 12.9, 13.1, 12.85, 13.05)
    assert fake.positions['LINKUSDT']['amt'] == pytest.approx(0.0)


# ---------------- a second, distinct bug found in the same investigation: a reconcile pass must
# never act on a STALE position size from before its OWN earlier steps already changed it ----------------

def test_48h_retry_never_over_closes_a_position_the_same_reconcile_pass_already_flattened(monkeypatch):
    """_reconcile_one reads the position size ONCE at the top of its own pass, then calls
    _ensure_protective_orders_present (which can itself fully close the position for real - e.g.
    _ensure_sl's own -2021 "trigger already passed" branch, via _market_close_now) BEFORE calling
    _maybe_retry_overdue_48h_exit with that SAME now-stale size. Found via the Layer-9 simulation:
    this over-committed a reduceOnly MARKET close past an already-flat position, flipping it
    short, from which it could never be SL-protected again (a negative amount is still "amt != 0"
    to every check that follows). _maybe_retry_overdue_48h_exit now re-fetches the position
    itself instead of trusting the caller's value - this exercises that fix through the real
    reconcile() entrypoint, not just the unit-level call in test_execution.py."""
    sig = _signal(plan='CURRENT')
    sig['entry_time'] = (trades.utcnow() - timedelta(hours=72)).isoformat()  # well past 48h
    close_calls = []
    state = {'amt': 10.0}  # a real position - closing it actually reduces this, like Binance would

    def flaky_new_algo_order(*a, **k):
        raise be.BinanceAPIError(be.ERR_ORDER_WOULD_IMMEDIATELY_TRIGGER, 'Order would immediately trigger.')
    monkeypatch.setattr(be, 'new_algo_order', flaky_new_algo_order)
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])  # SL never shows up as present
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'orderId': 1, 'status': 'NEW'})  # TPs already exist, still resting
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])

    def fake_position_risk(symbol=None):
        if state['amt'] <= 0:
            return []
        return [{'symbol': 'LINKUSDT', 'position_side': 'BOTH', 'position_amt': state['amt'],
                  'entry_price': 12.0, 'mark_price': 12.0, 'liquidation_price': 10.0,
                  'leverage': 10, 'margin_type': 'ISOLATED', 'unrealized_pnl': 0.0, 'update_time': 1}]
    monkeypatch.setattr(be, 'position_risk', fake_position_risk)

    def fake_new_order(*a, **k):
        close_calls.append(k)
        state['amt'] -= k['quantity']  # a REAL reduceOnly close actually reduces the position
        return {}
    monkeypatch.setattr(be, 'new_order', fake_new_order)

    execution._reconcile_one(sig, 'LINKUSDT', execution._TESTNET_CTX)

    # _ensure_sl's -2021 branch closes via _market_close_now first (qty=10.0, its own fresh
    # read), flattening the real position to exactly 0. _maybe_retry_overdue_48h_exit - called
    # right after, in the SAME pass, with the now-stale amt=10.0 _reconcile_one captured BEFORE
    # that happened - must re-check for itself and see there is nothing left to close, rather than
    # blindly firing a second reduceOnly MARKET order that would flip the position short.
    assert len(close_calls) == 1, \
        'the 48h retry must not fire a second, over-committing close in the same reconcile pass'
    assert close_calls[0]['quantity'] == 10.0
    assert state['amt'] == pytest.approx(0.0), 'the position must end up exactly flat, never short'
