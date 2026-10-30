"""Per-coin futures contract audit (Section C). For every coin in the CURRENT live-scanned
universe: spot symbol, futures symbol, price_scale, live basis %, stepSize, minNotional, tickSize,
and whether it's excluded by the mismatch check - then builds a representative sample signal for
every non-excluded coin (both sides) and independently re-derives the futures-anchored entry/SL/TP
from raw price_scale/entry_fut arithmetic (NOT by calling trades._futures_anchor) to cross-check
what trades.signal_message()/trades.sizing() actually produce.

Usage: python tools/futures_audit.py [--json report.json]
"""
import argparse
import json
import sys
from datetime import datetime

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance   # noqa: E402
import config    # noqa: E402
import trades    # noqa: E402

MISMATCH_THRESHOLD = 0.05  # must match bot._price_scale_and_mismatches - restated deliberately


def independent_anchor(entry, sl, tp, entry_fut):
    """Re-derives the futures-anchored displayed levels from scratch (own arithmetic, not
    trades._futures_anchor), to cross-check the production formula with a second implementation."""
    rel_sl = sl / entry - 1
    sl_disp = entry_fut * (1 + rel_sl)
    tp_disp = [entry_fut * (1 + (t / entry - 1)) for t in tp]
    return entry_fut, sl_disp, tp_disp


def audit_coin(row, sp, fp):
    out = {'symbol': row['symbol'], 'base': row['base'], 'futures': row.get('futures'),
           'step_size': row.get('step_size'), 'min_notional': row.get('min_notional'), 'tick': row['tick']}
    if not row.get('futures') or sp is None or fp is None or sp <= 0:
        out['excluded'] = None
        out['reason'] = 'no futures symbol or missing live price'
        return out
    scale = binance.nearest_pow10(fp / sp)
    expected = sp * scale
    basis_pct = (fp - expected) / expected * 100 if expected else None
    excluded = abs(basis_pct) > MISMATCH_THRESHOLD * 100 if basis_pct is not None else None
    out.update(price_scale=scale, spot=sp, futures_price=fp, basis_pct=basis_pct, excluded=excluded)
    if excluded:
        return out

    checks = []
    for side in ('LONG', 'SHORT'):
        atr = sp * 0.015  # representative 1.5% ATR
        risk = 2.0 * atr
        s = 1 if side == 'LONG' else -1
        entry = sp
        sl = entry - s * risk
        tp = [entry + s * k * risk for k in (1, 2, 3)]
        sig = trades.new_signal(row['symbol'], row['base'], row['tick'], side, datetime(2026, 1, 1),
                                 entry, atr, 0.5, row.get('futures'), row.get('min_notional'),
                                 row.get('step_size'), price_scale=scale, entry_fut=fp)

        ind_entry, ind_sl, ind_tp = independent_anchor(entry, sl, tp, fp)
        prod_entry, prod_sl, prod_tp = trades._futures_anchor(sig)
        entry_err = abs(prod_entry - ind_entry) / ind_entry if ind_entry else 0
        sl_err = abs(prod_sl - ind_sl) / abs(ind_sl) if ind_sl else 0
        tp_errs = [abs(p - i) / abs(i) if i else 0 for p, i in zip(prod_tp, ind_tp)]
        anchor_ok = entry_err < 0.005 and sl_err < 0.005 and all(e < 0.005 for e in tp_errs)

        z = trades.sizing(sig)
        notional_ok = abs(z['notional'] - z['qty'] * prod_entry) < max(1e-6, z['notional'] * 1e-9)
        step = row.get('step_size')
        step_ok = True
        if step and step > 0:
            remainder = z['qty'] / step - round(z['qty'] / step)
            step_ok = abs(remainder) < 1e-6
        min_notional = row.get('min_notional')
        expected_tp2_small = bool(min_notional) and (z['qty'] / 2 * prod_entry) < min_notional
        tp2_ok = z['tp2_too_small'] == expected_tp2_small
        liq_side_ok = (z['liq'] < prod_entry) if side == 'LONG' else (z['liq'] > prod_entry)
        expected_safe = (z['liq'] < prod_sl) if side == 'LONG' else (z['liq'] > prod_sl)
        safe_ok = z['safe'] == expected_safe

        checks.append({'side': side, 'anchor_ok': anchor_ok, 'entry_err_pct': entry_err * 100,
                        'sl_err_pct': sl_err * 100, 'tp_err_pct': [e * 100 for e in tp_errs],
                        'notional_ok': notional_ok, 'step_ok': step_ok, 'tp2_warning_ok': tp2_ok,
                        'liq_side_ok': liq_side_ok, 'liq_safe_calc_ok': safe_ok,
                        'all_ok': anchor_ok and notional_ok and step_ok and tp2_ok and liq_side_ok and safe_ok})
    out['checks'] = checks
    out['all_ok'] = all(c['all_ok'] for c in checks)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', default=None)
    args = ap.parse_args()

    rows = binance.universe()
    sp_map = binance.spot_prices()
    fp_map = binance.futures_prices()

    results = []
    for row in rows:
        sp = sp_map.get(row['symbol'])
        fp = fp_map.get(row.get('futures')) if row.get('futures') else None
        results.append(audit_coin(row, sp, fp))

    excluded = [r for r in results if r.get('excluded')]
    included = [r for r in results if r.get('excluded') is False]
    no_price = [r for r in results if r.get('excluded') is None]
    failing = [r for r in included if not r.get('all_ok', True)]

    print(f'universe size: {len(rows)}')
    print(f'excluded by mismatch (>{MISMATCH_THRESHOLD*100:.0f}%): {len(excluded)}')
    print(f'no live price this instant (skipped): {len(no_price)}')
    print(f'audited (non-excluded): {len(included)}')
    print(f'failing one or more checks: {len(failing)}\n')

    if excluded:
        print('EXCLUDED coins (basis %):')
        for r in excluded:
            print(f"  {r['symbol']:16s} basis={r['basis_pct']:+.2f}%  scale={r['price_scale']}")
    if failing:
        print('\nFAILING coins:')
        for r in failing:
            print(f"  {r['symbol']}: {json.dumps(r['checks'])}")

    basis_vals = [r['basis_pct'] for r in results if r.get('basis_pct') is not None]
    if basis_vals:
        print(f"\nbasis %% range across universe: {min(basis_vals):+.2f}% .. {max(basis_vals):+.2f}%")

    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=1, default=str, ensure_ascii=False)
        print(f'\nfull report written to {args.json}')

    return 1 if failing else 0


if __name__ == '__main__':
    sys.exit(main())
