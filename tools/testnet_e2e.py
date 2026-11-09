"""Live integration check for the order-execution engine: opens the MINIMUM valid size on one
liquid coin, verifies the SL (Algo Order STOP_MARKET) and a TP (reduceOnly LIMIT) both exist,
closes the position, verifies every bot order was cleaned up, and prints a step-by-step summary.

Runs through execution.py's OWN internal functions (_place_entry_idempotent, _ensure_sl,
_ensure_tp, _cancel_all_bot_orders), not separate ad-hoc calls - this script and the real engine
are provably the same code (phase 3's whole point: "testnet_e2e exercises exactly the live code
path"). The only thing that differs between the two modes is which `ctx` is passed
(execution._TESTNET_CTX vs execution._LIVE_CTX) - same functions, same call sequence either way.

The core logic lives in run_e2e(ctx, client, symbol), reused by bot.py's own /e2e command (runs
it in-process, testnet-only, behind a two-step confirm) so there is exactly ONE place this
"place a real order, verify, close it" sequence is implemented - never a second, divergent copy.

TESTNET (default): only ever calls binance_execution.py (HARD-guarded against the live base URL).
    python tools/testnet_e2e.py [--symbol 1000PEPEUSDT]
    Needs BINANCE_TESTNET_API_KEY/SECRET and EXECUTION_MODE=testnet.

LIVE (--live): places a REAL minimum-size order with REAL money on the REAL account. Requires
BOTH --live AND --i-understand-this-is-real-money (no env var can substitute for a human
explicitly typing this on the command line) - this script refuses to run otherwise. Needs
LIVE_TRADING_ENABLED=true and BINANCE_LIVE_TRADE_API_KEY/SECRET, exactly like CONFIRM/AUTO mode.
    python tools/testnet_e2e.py --live --i-understand-this-is-real-money [--symbol BTCUSDT]
"""
import argparse
import math
import sys
import time

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance_execution as be  # noqa: E402
import binance_live_execution as live_be  # noqa: E402
import config                # noqa: E402
import execution             # noqa: E402 - runs execution.py's OWN internal functions, see module docstring

DEFAULT_SYMBOL = 'BTCUSDT'
SL_DISTANCE_PCT = 0.10   # 10% away - just needs to be a valid, clearly-non-triggering trigger price
TP_DISTANCE_PCT = 0.10


def run_e2e(ctx, client, symbol, printer=print):
    """Runs the full 13-check sequence against `ctx`/`client` for `symbol`, calling `printer`
    for each step (defaults to stdout for the CLI; bot.py passes a no-op and builds its own
    Telegram-formatted report from the returned list instead). Returns (ok, results) where
    results is [(passed: bool, label: str, detail: str), ...] - never raises; every real call is
    wrapped so one failing step is recorded and the function returns rather than crashing."""
    results = []

    def step(ok, label, detail=''):
        mark = '✅' if ok else '❌'
        printer(f'{mark} {label}' + (f' - {detail}' if detail else ''))
        results.append((ok, label, detail))
        return ok

    try:
        hedge = client.position_mode()
    except Exception as e:
        step(False, 'query position mode', str(e))
        return False, results
    if not step(not hedge, 'account is in One-way mode', 'Hedge mode - aborting' if hedge else ''):
        return False, results

    try:
        price = client.ticker_price(symbol)
    except Exception as e:
        step(False, f'fetch {symbol} ticker price', str(e))
        return False, results
    step(True, f'fetch {symbol} ticker price', f'{price:g}')

    # minimum valid size, from THIS instance's own exchangeInfo (never the live/spot one when
    # testing testnet, and vice versa - see round_price_for_order's docstring for why that
    # distinction is exactly what this script is here to catch).
    try:
        filters = client.symbol_filters(symbol)
        step_size = filters.get('step_size') or 0.001
        min_notional = filters.get('min_notional') or 5.0
    except Exception as e:
        step_size, min_notional = 0.001, 5.0
        printer(f'(could not fetch exchange filters, using fallbacks: {e})')
    # ceil (not the usual round-down) is deliberate here: this qty must come out >= min_notional,
    # so a conservative 20% margin is rounded UP to the nearest valid step - the one place in this
    # script qty is intentionally NOT floored.
    qty = execution.round_qty_for_order(symbol, math.ceil((min_notional * 1.2 / price) / step_size) * step_size,
                                        step_size, ctx)
    step(True, 'compute minimum valid order size', f'qty={qty:g} (~{qty * price:.2f}$ notional)')

    try:
        client.set_margin_type(symbol, 'ISOLATED')
        client.set_leverage(symbol, 5)
        step(True, 'set margin type ISOLATED and leverage 5x')
    except Exception as e:
        step(False, 'set margin type / leverage', str(e))
        return False, results

    client_tag = f'e2e{int(time.time())}'
    entry_id = f'{client_tag}-E'
    # execution.py's OWN entry function, not a separate client.new_order() call - this is the
    # exact function _execute_entry calls, with the exact same idempotency-by-clientOrderId logic.
    try:
        order = execution._place_entry_idempotent(symbol, 'BUY', qty, entry_id, ctx)
        if order is None:
            step(False, 'open MARKET entry (execution._place_entry_idempotent)', 'could not be confirmed')
            return False, results
        entry_price = float(order.get('avgPrice') or 0) or price
        filled_qty = float(order.get('executedQty') or 0)
        if filled_qty <= 0:
            # positionRisk is the source of truth for fill size, same as execution.py - a plain
            # ACK response (or an unexpectedly empty RESULT) must never be trusted as "filled 0".
            positions = client.position_risk(symbol)
            filled_qty = abs(positions[0]['position_amt']) if positions else 0.0
            if positions:
                entry_price = positions[0].get('entry_price') or entry_price
        if not step(filled_qty > 0, 'open MARKET entry (execution._place_entry_idempotent)',
                    f'filled {filled_qty:g} @ {entry_price:g}'):
            return False, results
    except Exception as e:
        step(False, 'open MARKET entry (execution._place_entry_idempotent)', str(e))
        return False, results

    # A minimal signal-shaped dict - just enough for execution.py's own _ensure_sl/_ensure_tp to
    # do their real bookkeeping (sig[f'{p}_sl_client_algo_id'] etc.) exactly as they would for a
    # real signal.
    sig = {'id': client_tag, 'entry': entry_price, 'tick': None, 'step_size': step_size}
    sl_disp = entry_price * (1 - SL_DISTANCE_PCT)
    tp_disp = entry_price * (1 + TP_DISTANCE_PCT)

    try:
        sl_result = execution._ensure_sl(sig, symbol, 'SELL', sl_disp, ctx)
        step(sl_result == 'exists', 'place SL (execution._ensure_sl)', sl_result)
    except Exception as e:
        step(False, 'place SL (execution._ensure_sl)', str(e))
    try:
        tp_ok = execution._ensure_tp(sig, symbol, 'SELL', 'tp', filled_qty, tp_disp, ctx)
        step(tp_ok, 'place TP (execution._ensure_tp)')
    except Exception as e:
        step(False, 'place TP (execution._ensure_tp)', str(e))

    time.sleep(1)
    sl_id = sig.get(f'{ctx.field_prefix}_sl_client_algo_id')
    tp_id = sig.get(f'{ctx.field_prefix}_tp_client_id')
    try:
        algos = client.open_algo_orders(symbol)
        plain = client.open_orders(symbol)
        has_sl = any(a.get('clientAlgoId') == sl_id for a in algos)
        has_tp = any(o.get('clientOrderId') == tp_id for o in plain)
        step(has_sl, 'verify SL exists on the exchange')
        step(has_tp, 'verify TP exists on the exchange')
    except Exception as e:
        step(False, 'verify SL/TP exist', str(e))

    try:
        positions = client.position_risk(symbol)
        remaining = abs(positions[0]['position_amt']) if positions else 0.0
        if remaining > 0:
            client.new_order(symbol, 'SELL', 'MARKET', quantity=remaining, reduce_only=True,
                             new_client_order_id=f'{client_tag}-CLOSE')
        step(True, 'close the position', f'closed {remaining:g}')
    except Exception as e:
        step(False, 'close the position', str(e))

    # execution.py's OWN cleanup function - on --live this exercises the scoped-cancel path
    # (clientOrderId-prefix-filtered, never a blanket per-symbol cancel) that batch 2 added
    # specifically because a blanket cancel would be unsafe on an account that may also carry
    # the user's own manual orders.
    try:
        execution._cancel_all_bot_orders(sig, symbol, ctx)
        step(True, 'cancel all remaining bot orders (execution._cancel_all_bot_orders)')
    except Exception as e:
        step(False, 'cancel all remaining bot orders (execution._cancel_all_bot_orders)', str(e))

    time.sleep(1)
    try:
        algos_after = client.open_algo_orders(symbol)
        step(not algos_after, 'verify no algo (conditional) orders remain',
            '' if not algos_after else f'algos={algos_after}')
    except Exception as e:
        step(False, 'verify no algo (conditional) orders remain', str(e))
    try:
        positions_after = client.position_risk(symbol)
        plain_after = client.open_orders(symbol)
        clean = not positions_after and not plain_after
        step(clean, 'verify no position and no plain orders remain',
            '' if clean else f'positions={positions_after} orders={plain_after}')
    except Exception as e:
        step(False, 'verify no position and no plain orders remain', str(e))

    ok = all(r[0] for r in results)
    return ok, results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--symbol', default=DEFAULT_SYMBOL, help='futures symbol to test with (default: BTCUSDT)')
    ap.add_argument('--live', action='store_true',
                    help='run against the REAL account with REAL money instead of testnet')
    ap.add_argument('--i-understand-this-is-real-money', action='store_true', dest='confirmed',
                    help='required alongside --live - typed confirmation that this places a real order')
    args = ap.parse_args()
    symbol = args.symbol.upper()

    if args.live and not args.confirmed:
        print('--live requires --i-understand-this-is-real-money too - refusing to run.')
        return 1

    ctx = execution._LIVE_CTX if args.live else execution._TESTNET_CTX
    client = live_be if args.live else be

    if args.live:
        if not config.LIVE_TRADING_ENABLED:
            print('LIVE_TRADING_ENABLED is not true - refusing to run.')
            return 1
    elif config.EXECUTION_MODE != 'testnet':
        print(f'EXECUTION_MODE={config.EXECUTION_MODE!r} - refusing to run (must be "testnet").')
        return 1
    if not client.enabled():
        print(f'{"BINANCE_LIVE_TRADE_API_KEY/SECRET" if args.live else "BINANCE_TESTNET_API_KEY/SECRET"} '
              'not set (or the flag is off) - refusing to run.')
        return 1

    ok, results = run_e2e(ctx, client, symbol)
    print(f"\n{'ALL CHECKS PASSED' if ok else 'SOME CHECKS FAILED'} ({sum(r[0] for r in results)}/{len(results)}) "
          f"[{'LIVE - real money' if args.live else 'testnet'}]")
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
