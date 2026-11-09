"""Dedicated, fast (non-@pytest.mark.replay) regression tests for FakeExchange's reduceOnly
enforcement - the simulation harness used by tests/test_long_run_simulation.py's long-run run.
Real Binance NEVER lets a reduceOnly order open, increase, or flip a position: it must be on the
CLOSING side of whatever position currently exists, for at most its current size, or it is
rejected outright with -2022. Before this was enforced here, the fake blindly filled ANY order
regardless of reduce_only, which could silently flip a position in the simulation in a way real
Binance would have refused - found via the investigation into a live position (BTCUSDT) that
flipped SHORT and stayed open for 46+ real days. These tests exercise FakeExchange directly and
are deliberately NOT marked @pytest.mark.replay, unlike the big simulation test in the same
module, so they run in the default suite."""
import binance_execution as be
from test_long_run_simulation import FakeExchange


def _fake_with_long(qty=2.0, price=100.0, symbol='PEPEUSDT'):
    fake = FakeExchange({symbol: price})
    fake.new_order(symbol, 'BUY', 'MARKET', quantity=qty, new_client_order_id='E1')
    return fake


def test_reduce_only_closing_order_is_accepted():
    fake = _fake_with_long(qty=2.0)
    fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=2.0, reduce_only=True, new_client_order_id='X1')
    assert fake.positions['PEPEUSDT']['amt'] == 0.0


def test_reduce_only_partial_close_is_accepted():
    fake = _fake_with_long(qty=2.0)
    fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=1.0, reduce_only=True, new_client_order_id='X1')
    assert fake.positions['PEPEUSDT']['amt'] == 1.0


def test_reduce_only_order_on_the_wrong_side_is_rejected_never_flips():
    """The exact flip bug: a reduceOnly BUY on an already-LONG position (same side, would only
    ever increase it) must be rejected with -2022, never silently filled."""
    fake = _fake_with_long(qty=2.0)
    try:
        fake.new_order('PEPEUSDT', 'BUY', 'MARKET', quantity=1.0, reduce_only=True, new_client_order_id='X1')
        assert False, 'expected a BinanceAPIError'
    except be.BinanceAPIError as e:
        assert e.code == be.ERR_REDUCE_ONLY_REJECT
    assert fake.positions['PEPEUSDT']['amt'] == 2.0  # unchanged - never flipped or increased


def test_reduce_only_order_bigger_than_the_position_is_rejected_never_flips():
    """A reduceOnly order for MORE than the current position would close it and open the
    opposite side (a flip) - real Binance rejects this outright rather than ever doing that."""
    fake = _fake_with_long(qty=2.0)
    try:
        fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=5.0, reduce_only=True, new_client_order_id='X1')
        assert False, 'expected a BinanceAPIError'
    except be.BinanceAPIError as e:
        assert e.code == be.ERR_REDUCE_ONLY_REJECT
    assert fake.positions['PEPEUSDT']['amt'] == 2.0  # unchanged


def test_reduce_only_order_on_an_already_flat_symbol_is_rejected():
    fake = FakeExchange({'PEPEUSDT': 100.0})
    try:
        fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=1.0, reduce_only=True, new_client_order_id='X1')
        assert False, 'expected a BinanceAPIError'
    except be.BinanceAPIError as e:
        assert e.code == be.ERR_REDUCE_ONLY_REJECT
    assert 'PEPEUSDT' not in fake.positions or fake.positions['PEPEUSDT']['amt'] == 0.0


# ---------------- tick()'s resting-order resolution must enforce reduceOnly too ----------------
#
# The exact root cause behind the live BTCUSDT-2026091908 position that flipped SHORT and stayed
# open for 46+ real days: new_order()'s own reduceOnly check (above) only guards an ORDER PLACED
# RIGHT NOW. tick() resolves resting TP/SL orders placed earlier, independently of new_order, and
# used to blindly fill a resting TP for its full ORIGINAL quantity with no check against the
# position's CURRENT state - so a 48h exit (or anything else) closing the position moments
# earlier in the same candle left a stale TP that then filled past a position with nothing left
# to reduce, flipping it. Real Binance's own reduceOnly enforcement never lets this happen.

def test_tick_never_fills_a_stale_resting_tp_past_a_position_already_closed():
    fake = _fake_with_long(qty=2.0, price=100.0, symbol='PEPEUSDT')
    fake.new_order('PEPEUSDT', 'SELL', 'LIMIT', quantity=2.0, price=105.0, reduce_only=True,
                   new_client_order_id='TP1')
    # the position is closed by something else entirely (e.g. a 48h reduceOnly market exit)
    fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=2.0, reduce_only=True, new_client_order_id='T48')
    assert fake.positions['PEPEUSDT']['amt'] == 0.0

    fake.tick('PEPEUSDT', open_=104.0, high=106.0, low=104.0, close=105.5)  # crosses the TP's level

    assert fake.positions['PEPEUSDT']['amt'] == 0.0  # never flipped
    assert fake.orders['TP1']['status'] == 'CANCELED'
    assert fake.orders['TP1']['_open'] is False


def test_tick_clamps_a_resting_tp_fill_to_the_positions_current_size():
    """The TP's original quantity was sized for the FULL position at placement time; if the
    position has since shrunk (e.g. a different leg already reduced it) by the time this one's
    level is crossed, it must fill for the remaining size, never the stale original one."""
    fake = _fake_with_long(qty=2.0, price=100.0, symbol='PEPEUSDT')
    fake.new_order('PEPEUSDT', 'SELL', 'LIMIT', quantity=2.0, price=105.0, reduce_only=True,
                   new_client_order_id='TP1')
    fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=1.0, reduce_only=True, new_client_order_id='PARTIAL')
    assert fake.positions['PEPEUSDT']['amt'] == 1.0

    fake.tick('PEPEUSDT', open_=104.0, high=106.0, low=104.0, close=105.5)

    assert fake.positions['PEPEUSDT']['amt'] == 0.0  # closed exactly, never flipped short
    assert fake.orders['TP1']['status'] == 'FILLED'


def test_tick_still_fills_a_resting_tp_normally_when_the_position_is_unchanged():
    fake = _fake_with_long(qty=2.0, price=100.0, symbol='PEPEUSDT')
    fake.new_order('PEPEUSDT', 'SELL', 'LIMIT', quantity=2.0, price=105.0, reduce_only=True,
                   new_client_order_id='TP1')

    fake.tick('PEPEUSDT', open_=104.0, high=106.0, low=104.0, close=105.5)

    assert fake.positions['PEPEUSDT']['amt'] == 0.0
    assert fake.orders['TP1']['status'] == 'FILLED'


def test_non_reduce_only_order_can_still_flip_a_position():
    """Sanity check that the new reduceOnly check doesn't accidentally block a normal (non-
    reduceOnly) order from flipping a position - that's legitimate for a plain entry order on
    the opposite side, only reduceOnly orders are restricted."""
    fake = _fake_with_long(qty=2.0)
    fake.new_order('PEPEUSDT', 'SELL', 'MARKET', quantity=5.0, new_client_order_id='X1')  # not reduce_only
    assert fake.positions['PEPEUSDT']['amt'] == -3.0
