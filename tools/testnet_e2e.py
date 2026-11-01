"""Live TESTNET integration check for the order-execution engine (phase 2 of 3): opens the
MINIMUM valid size on one liquid coin, verifies the SL (Algo Order STOP_MARKET) and a TP
(reduceOnly LIMIT) both exist, closes the position, verifies every bot order was cleaned up, and
prints a step-by-step summary. Never touches the live account - this only ever calls
binance_execution.py (testnet-only, HARD-guarded against the live base URL).

Run on Railway, once BINANCE_TESTNET_API_KEY/SECRET are set and EXECUTION_MODE=testnet:
    python tools/testnet_e2e.py [--symbol 1000PEPEUSDT]
Minimum size and current prices come from the exchange's PUBLIC market data (step/minNotional
filters are the same structure on testnet as live; only the account/order calls below are
testnet-specific), so this needs no extra configuration beyond the testnet keys.
"""
import argparse
import math
import sys
import time

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance_execution as be  # noqa: E402
import config                # noqa: E402
import execution             # noqa: E402 - the SAME round_price_for_order/round_qty_for_order the engine uses

DEFAULT_SYMBOL = 'BTCUSDT'
SL_DISTANCE_PCT = 0.10   # 10% away - just needs to be a valid, clearly-non-triggering trigger price
TP_DISTANCE_PCT = 0.10


def step(ok, label, detail=''):
    mark = '✅' if ok else '❌'
    print(f'{mark} {label}' + (f' - {detail}' if detail else ''))
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--symbol', default=DEFAULT_SYMBOL, help='futures symbol to test with (default: BTCUSDT)')
    args = ap.parse_args()
    symbol = args.symbol.upper()

    results = []

    if config.EXECUTION_MODE != 'testnet':
        print(f'EXECUTION_MODE={config.EXECUTION_MODE!r} - refusing to run (must be "testnet").')
        return 1
    if not be.enabled():
        print('BINANCE_TESTNET_API_KEY/SECRET not set - refusing to run.')
        return 1

    try:
        hedge = be.position_mode()
    except Exception as e:
        return not step(False, 'query position mode', str(e)) and 1
    results.append(step(not hedge, 'account is in One-way mode', 'Hedge mode - aborting' if hedge else ''))
    if hedge:
        return 1

    try:
        price = be.ticker_price(symbol)
    except Exception as e:
        results.append(step(False, f'fetch {symbol} ticker price', str(e)))
        return 1
    results.append(step(True, f'fetch {symbol} ticker price', f'{price:g}'))

    # minimum valid size, from THIS testnet instance's own exchangeInfo (never the live/spot one -
    # see round_price_for_order's docstring for why that distinction is exactly what this script
    # is here to catch).
    try:
        filters = be.symbol_filters(symbol)
        step_size = filters.get('step_size') or 0.001
        min_notional = filters.get('min_notional') or 5.0
    except Exception as e:
        step_size, min_notional = 0.001, 5.0
        print(f'(could not fetch exchange filters, using fallbacks: {e})')
    # ceil (not the usual round-down) is deliberate here: this qty must come out >= min_notional,
    # so a conservative 20% margin is rounded UP to the nearest valid step - the one place in this
    # script qty is intentionally NOT floored.
    qty = execution.round_qty_for_order(symbol, math.ceil((min_notional * 1.2 / price) / step_size) * step_size, step_size)
    results.append(step(True, 'compute minimum valid order size', f'qty={qty:g} (~{qty * price:.2f}$ notional)'))

    try:
        be.set_margin_type(symbol, 'ISOLATED')
        be.set_leverage(symbol, 5)
        results.append(step(True, 'set margin type ISOLATED and leverage 5x'))
    except Exception as e:
        results.append(step(False, 'set margin type / leverage', str(e)))
        return 1

    client_tag = f'e2e{int(time.time())}'
    entry_id = f'{client_tag}-E'
    try:
        order = be.new_order(symbol, 'BUY', 'MARKET', quantity=qty, new_client_order_id=entry_id,
                             new_order_resp_type='RESULT')
        entry_price = float(order.get('avgPrice') or 0) or price
        filled_qty = float(order.get('executedQty') or 0)
        if filled_qty <= 0:
            # positionRisk is the source of truth for fill size, same as execution.py - a plain
            # ACK response (or an unexpectedly empty RESULT) must never be trusted as "filled 0".
            positions = be.position_risk(symbol)
            filled_qty = abs(positions[0]['position_amt']) if positions else 0.0
            if positions:
                entry_price = positions[0].get('entry_price') or entry_price
        results.append(step(filled_qty > 0, 'open MARKET entry', f'filled {filled_qty:g} @ {entry_price:g}'))
        if filled_qty <= 0:
            return 1
    except Exception as e:
        results.append(step(False, 'open MARKET entry', str(e)))
        return 1

    # THE shared helper (also used by execution.py itself) - Decimal-exact, rounded toward entry,
    # using THIS symbol's real futures tick size. A naive round(x, 6) here is exactly the bug this
    # script exists to catch: it ignores the actual tick size entirely, and failed for real on
    # BTCUSDT (tick 0.1) with -4014 "Price not increased by tick size".
    sl_price = execution.round_price_for_order(symbol, entry_price * (1 - SL_DISTANCE_PCT), entry_price)
    tp_price = execution.round_price_for_order(symbol, entry_price * (1 + TP_DISTANCE_PCT), entry_price)
    sl_id = f'{client_tag}-SL'
    tp_id = f'{client_tag}-TP'
    try:
        be.new_algo_order(symbol, 'SELL', 'STOP_MARKET', trigger_price=sl_price, close_position=True,
                          working_type='CONTRACT_PRICE', client_algo_id=sl_id)
        results.append(step(True, 'place SL (Algo Order STOP_MARKET closePosition)', f'trigger {sl_price:g}'))
    except Exception as e:
        results.append(step(False, 'place SL', str(e)))
    try:
        be.new_order(symbol, 'SELL', 'LIMIT', quantity=filled_qty, price=tp_price, reduce_only=True,
                    time_in_force='GTC', new_client_order_id=tp_id)
        results.append(step(True, 'place TP (reduceOnly LIMIT)', f'price {tp_price:g}'))
    except Exception as e:
        results.append(step(False, 'place TP', str(e)))

    time.sleep(1)
    try:
        algos = be.open_algo_orders(symbol)
        plain = be.open_orders(symbol)
        has_sl = any(a.get('clientAlgoId') == sl_id for a in algos)
        has_tp = any(o.get('clientOrderId') == tp_id for o in plain)
        results.append(step(has_sl, 'verify SL exists on the exchange'))
        results.append(step(has_tp, 'verify TP exists on the exchange'))
    except Exception as e:
        results.append(step(False, 'verify SL/TP exist', str(e)))

    try:
        positions = be.position_risk(symbol)
        remaining = abs(positions[0]['position_amt']) if positions else 0.0
        if remaining > 0:
            be.new_order(symbol, 'SELL', 'MARKET', quantity=remaining, reduce_only=True,
                        new_client_order_id=f'{client_tag}-CLOSE')
        results.append(step(True, 'close the position', f'closed {remaining:g}'))
    except Exception as e:
        results.append(step(False, 'close the position', str(e)))

    try:
        be.cancel_all_algo_open_orders(symbol)
        be.cancel_all_open_orders(symbol)
        results.append(step(True, 'cancel all remaining orders'))
    except Exception as e:
        results.append(step(False, 'cancel all remaining orders', str(e)))

    time.sleep(1)
    try:
        algos_after = be.open_algo_orders(symbol)  # GET /fapi/v1/openAlgoOrders - confirmed path
        results.append(step(not algos_after, 'verify no algo (conditional) orders remain',
                            '' if not algos_after else f'algos={algos_after}'))
    except Exception as e:
        results.append(step(False, 'verify no algo (conditional) orders remain', str(e)))
        algos_after = None
    try:
        positions_after = be.position_risk(symbol)
        plain_after = be.open_orders(symbol)
        clean = not positions_after and not plain_after
        results.append(step(clean, 'verify no position and no plain orders remain',
                            '' if clean else f'positions={positions_after} orders={plain_after}'))
    except Exception as e:
        results.append(step(False, 'verify no position and no plain orders remain', str(e)))

    ok = all(results)
    print(f"\n{'ALL CHECKS PASSED' if ok else 'SOME CHECKS FAILED'} ({sum(results)}/{len(results)})")
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
