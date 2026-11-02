"""Reconciles a state.json snapshot against independently-fetched real Binance 1H spot data.

Re-simulates every signal's bot-layer (layer A) outcome FROM SCRATCH - SL checked first
(conservative fill when SL and a TP sit in the same candle), TP1 (+1R, no partial close),
TP2 (+1R more, 50% closed), TP3 (+1.5R more, fully closed), else a 48-bar time exit at that
bar's close - using freshly downloaded candles, and diffs the result (exit reason, exit time,
realized_R) against what is stored in state.json.

Deliberately does NOT import trades.update() or call it: the point of this script is independent
verification against live market data, not re-running the exact same code against the same
cached inputs (which would trivially match). A real bug in trades.update(), or in how bot.py
feeds it data, should show up here as a mismatch even though both sides are implementing the
same documented rule. Re-run this any time (e.g. weekly) against a fresh state.json to catch
drift between production and this independent replay.

Usage:
    python tools/reconcile.py path/to/state.json
    python tools/reconcile.py path/to/state.json --symbol BTCUSDT --symbol ETHUSDT
    python tools/reconcile.py path/to/state.json --json report.json

To pull the live production state.json read-only (no writes, no restarts):
    railway ssh -- sh -c "cat /data/state.json" > state_prod.json
    (strip the "Using SSH key..." banner line this prints before the first '{')
"""
import argparse
import json
import sys
from datetime import datetime, timedelta

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance  # noqa: E402

MAX_HOLD = 48  # must match trades.MAX_HOLD - re-stated here deliberately, not imported


def simulate(entry, sl, tp, side, rows):
    """rows: closed 1H candles strictly after the signal's open time, oldest first, each exposing
    .time/.open/.high/.low/.close. Returns a dict describing the terminal outcome reached within
    `rows` (exit reason, exit time, realized_R, bars-to-exit), or None if no terminal condition
    was reached within the supplied candles (still open, or not enough data fetched yet)."""
    s = 1 if side == 'LONG' else -1
    hits = 0
    remaining = 1.0
    realized_R = 0.0
    bars = 0
    for row in rows:
        bars += 1
        hi, lo = row.high, row.low
        if (s == 1 and lo <= sl) or (s == -1 and hi >= sl):
            px = min(row.open, sl) if s == 1 else max(row.open, sl)
            r = s * (px - entry) / abs(entry - sl)
            realized_R += remaining * r
            return {'exit': 'SL', 'exit_time': row.time, 'realized_R': realized_R, 'bars': bars}
        while hits < 3:
            t = tp[hits]
            if (s == 1 and hi >= t) or (s == -1 and lo <= t):
                hits += 1
                if hits == 2:
                    realized_R += 0.5 * 2
                    remaining = 0.5
                elif hits == 3:
                    realized_R += 0.5 * 3
                    remaining = 0
            else:
                break
        if remaining <= 0:
            return {'exit': 'TP3', 'exit_time': row.time, 'realized_R': realized_R, 'bars': bars}
        if bars >= MAX_HOLD:
            px = row.close
            r = s * (px - entry) / abs(entry - sl)
            realized_R += remaining * r
            return {'exit': 'TIME', 'exit_time': row.time, 'realized_R': realized_R, 'bars': bars}
    return None


def _candles_after(symbol, after_dt, cache):
    """AUDIT v3 / Layer 11: found via a real mismatch against production data - two signals on
    the same symbol can need DIFFERENT start windows (an older closed signal needs much earlier
    history than a newer open one), and main()'s signal order is state['open'] + state['closed'],
    so a currently-open (hence usually more recent) signal is processed before older closed ones
    on the same symbol. The cache used to be keyed by symbol alone with no record of how far back
    it actually reaches - once populated by the later signal's narrower start_ms, an earlier
    signal processed afterward silently reused that too-late-starting cache and missed its own
    real SL/TP-hit candle entirely, producing a false "never reaches a terminal condition" or a
    wrong, much-later exit. Now tracks the earliest after_dt the cache currently covers and
    re-fetches (extending backward) whenever a call needs data from before that point, so the
    result is correct regardless of what order signals on the same symbol are processed in."""
    cached = cache.get(symbol)
    if cached is None or (cached[0] == 'OK' and after_dt < cached[2]):
        start_ms = int(after_dt.timestamp() * 1000) - 3600_000 * 2
        try:
            df = binance.klines_range(symbol, start_ms)
        except Exception as e:
            cache[symbol] = ('ERROR', str(e), after_dt)
            return cache[symbol][0], cache[symbol][1]
        cache[symbol] = ('OK', df, after_dt)
    kind, payload, _ = cache[symbol]
    if kind == 'ERROR':
        return kind, payload
    df = payload[payload.time > after_dt]
    return 'OK', list(df.itertuples())


def reconcile_signal(sig, cache):
    symbol = sig['symbol']
    side = sig['side']
    entry = sig['entry']
    sl = sig['sl']
    tp = sig['tp']
    signal_time = datetime.fromisoformat(sig['signal_time'])
    kind, rows_or_err = _candles_after(symbol, signal_time, cache)
    if kind == 'ERROR':
        return {'id': sig['id'], 'symbol': symbol, 'status': 'SKIPPED', 'reason': f'fetch failed: {rows_or_err}'}

    result = simulate(entry, sl, tp, side, rows_or_err)
    stored_closed = sig.get('exit') is not None and sig.get('remaining', 1) <= 0
    stored = {
        'exit': sig.get('exit'),
        'realized_R': sig.get('realized_R'),
        'exit_time': sig.get('last_checked'),
    }

    if result is None:
        if stored_closed:
            return {'id': sig['id'], 'symbol': symbol, 'status': 'MISMATCH',
                     'reason': 'production says closed, but replaying real candles from signal '
                               'time to now never reaches a terminal condition (not enough real '
                               'candles were available, or the stored exit/R is wrong)',
                     'stored': stored, 'replayed': None}
        return {'id': sig['id'], 'symbol': symbol, 'status': 'OK', 'reason': 'still open in both', 'stored': stored, 'replayed': None}

    replayed = {'exit': result['exit'], 'realized_R': round(result['realized_R'], 6),
                'exit_time': result['exit_time'].isoformat()}

    if not stored_closed:
        return {'id': sig['id'], 'symbol': symbol, 'status': 'MISMATCH',
                 'reason': 'production still shows this signal as open, but replaying real '
                           'candles shows it should already have closed',
                 'stored': stored, 'replayed': replayed}

    mismatches = []
    if stored['exit'] != replayed['exit']:
        mismatches.append(f"exit reason {stored['exit']!r} != replayed {replayed['exit']!r}")
    if stored['realized_R'] is None or abs(stored['realized_R'] - replayed['realized_R']) > 1e-6:
        mismatches.append(f"realized_R {stored['realized_R']!r} != replayed {replayed['realized_R']!r}")
    stored_exit_dt = datetime.fromisoformat(stored['exit_time']) if stored['exit_time'] else None
    replayed_exit_dt = result['exit_time']
    if stored_exit_dt is None or stored_exit_dt.replace(tzinfo=None) != replayed_exit_dt.replace(tzinfo=None):
        mismatches.append(f"exit_time {stored['exit_time']!r} != replayed {replayed['exit_time']!r}")

    if mismatches:
        return {'id': sig['id'], 'symbol': symbol, 'status': 'MISMATCH', 'reason': '; '.join(mismatches),
                 'stored': stored, 'replayed': replayed}
    return {'id': sig['id'], 'symbol': symbol, 'status': 'OK', 'reason': 'matches', 'stored': stored, 'replayed': replayed}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('state_path', help='path to a state.json snapshot (production or local)')
    ap.add_argument('--symbol', action='append', default=None, help='restrict to this symbol (repeatable)')
    ap.add_argument('--json', default=None, help='also write the full report as JSON to this path')
    args = ap.parse_args()

    with open(args.state_path, encoding='utf-8') as f:
        raw = f.read()
    state = json.loads(raw[raw.index('{'):])
    signals = state['open'] + state['closed']
    if args.symbol:
        wanted = set(s.upper() for s in args.symbol)
        signals = [s for s in signals if s['symbol'].upper() in wanted]
    # Oldest signal_time first, regardless of open/closed - _candles_after() is now correct
    # either way (see its docstring), but sorting means each symbol's cache is populated by its
    # own earliest signal first, so later ones on the same symbol never trigger a re-fetch at all.
    signals = sorted(signals, key=lambda s: s['signal_time'])

    cache = {}
    results = [reconcile_signal(s, cache) for s in signals]

    ok = [r for r in results if r['status'] == 'OK']
    mismatches = [r for r in results if r['status'] == 'MISMATCH']
    skipped = [r for r in results if r['status'] == 'SKIPPED']

    print(f'reconciled {len(results)} signals: {len(ok)} OK, {len(mismatches)} MISMATCH, {len(skipped)} SKIPPED\n')
    for r in mismatches:
        print(f"MISMATCH {r['id']}: {r['reason']}")
        print(f"  stored:   {r['stored']}")
        print(f"  replayed: {r['replayed']}")
    for r in skipped:
        print(f"SKIPPED {r['id']}: {r['reason']}")

    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=1, default=str)
        print(f'\nfull report written to {args.json}')

    return 1 if mismatches else 0


if __name__ == '__main__':
    sys.exit(main())
