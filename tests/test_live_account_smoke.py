"""Live, read-only smoke test for the Binance account-sync feature: calls balance, positionRisk
and positionSide/dual with the REAL keys (if present) and prints only non-sensitive shapes/counts
- never the key/secret values themselves, never raw position/balance numbers beyond a count.
Run explicitly with: pytest -m live -s tests/test_live_account_smoke.py
Skipped automatically if BINANCE_API_KEY/BINANCE_API_SECRET aren't set."""
import pytest

import binance_account as ba
import config

pytestmark = pytest.mark.live


def test_live_account_endpoints_are_reachable_and_read_only():
    if not ba.enabled():
        pytest.skip('BINANCE_API_KEY/BINANCE_API_SECRET not set - skipping live account smoke test')

    bal = ba.balance()
    print(f"\nbalance: wallet/available/unrealized present = "
          f"{sorted(bal.keys())}")
    assert set(bal.keys()) == {'wallet_balance', 'available_balance', 'unrealized_pnl'}
    assert isinstance(bal['wallet_balance'], float)

    positions = ba.position_risk()
    print(f'open positions: {len(positions)}')
    for p in positions[:3]:
        print(f"  {p['symbol']} {p['position_side']} lev={p['leverage']} margin_type={p['margin_type']}")
    for p in positions:
        assert set(p.keys()) >= {'symbol', 'position_side', 'position_amt', 'entry_price', 'mark_price',
                                 'liquidation_price', 'leverage', 'margin_type'}

    mode = ba.position_mode()
    print(f'dualSidePosition (hedge mode): {mode}')
    assert isinstance(mode, bool)


def test_live_order_guard_actually_blocks_against_the_real_endpoint_shape():
    """Even with real keys configured, a write call to an order endpoint must never reach the
    network - this re-proves the guard with the real FUTURES_BASE in play, not just a mock."""
    if not ba.enabled():
        pytest.skip('BINANCE_API_KEY/BINANCE_API_SECRET not set - skipping live account smoke test')
    with pytest.raises(ba.OrderPlacementBlocked):
        ba._request('POST', '/fapi/v1/order', {'symbol': 'BTCUSDT', 'side': 'BUY', 'type': 'MARKET', 'quantity': 0.001})
