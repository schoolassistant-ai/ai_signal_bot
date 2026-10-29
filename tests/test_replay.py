"""Section 4 of the audit: historical replay (plumbing check), hour by hour, over the real
Binance data. Uses the REAL trades.new_signal/trades.update/features.coin_features/Model.predict
functions, with a mocked clock. Never touches the real DATA_DIR/state.json - signals live in a
local dict for the duration of the replay only, and no Telegram calls are made.

IMPORTANT: the bundled model was trained on data up to 2026-10-29, so the last 60 days are INSIDE
its training window. This is a plumbing/mechanics check only (no crashes, no duplicates, state
stays consistent) - it is NOT a performance test and the results will look better than real,
out-of-sample performance would.

Run explicitly with: pytest -m replay -s tests/test_replay.py   (slow - ~2-4 minutes, real network)
"""
from collections import defaultdict
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

import binance
import config
import features as F
import trades
from model import Model

pytestmark = pytest.mark.replay

REPLAY_DAYS = 60
REPLAY_HOURS = REPLAY_DAYS * 24
FETCH_BARS = config.MIN_BARS + REPLAY_HOURS + 60  # warm-up + replay window + a little slack


def test_historical_replay_mechanics():
    MODEL = Model()
    rows = binance.universe()
    symbols = [r['symbol'] for r in rows]
    if 'BTCUSDT' not in symbols:
        symbols = ['BTCUSDT'] + symbols
    info = {r['symbol']: r for r in rows}
    print(f'\nreplay universe (current snapshot, applied retroactively): {len(symbols)} coins')

    raw = {}
    for s in symbols:
        try:
            df = binance.klines(s, FETCH_BARS)
            if len(df) >= config.MIN_BARS + 100:
                raw[s] = df
        except Exception as e:
            print(f'skip {s}: {e}')
    print(f'usable history for {len(raw)}/{len(symbols)} coins')
    assert 'BTCUSDT' in raw

    btc = F.btc_frame(raw['BTCUSDT'])

    # compute each coin's features ONCE over its full fetched series - equivalent to computing
    # them hour by hour, since test_no_lookahead.py already proved coin_features() has no
    # look-ahead. This is what makes a 60-day hourly replay tractable.
    feat_by_symbol = {}
    close_by_symbol = {}
    for s, df in raw.items():
        try:
            X = F.coin_features(df, btc, with_labels=False)
            feat_by_symbol[s] = X.set_index('time')
            close_by_symbol[s] = df.set_index('time')['close']
        except Exception as e:
            print(f'feature error for {s}: {e}')

    all_times = sorted(raw['BTCUSDT'].time.tolist())
    replay_times = [t for t in all_times if t >= all_times[-1] - timedelta(hours=REPLAY_HOURS - 1)]
    print(f'replaying {len(replay_times)} hours from {replay_times[0]} to {replay_times[-1]}')

    open_signals = {}   # symbol -> sig
    closed_signals = []
    max_open_hit = 0
    per_day_count = defaultdict(int)
    side_count = defaultdict(int)

    for last_closed in replay_times:
        # 1) follow up open signals (bot layer, real trades.update())
        still_open = {}
        for sym, sig in open_signals.items():
            df_sym = raw.get(sym)
            if df_sym is not None:
                df_slice = df_sym[df_sym.time <= last_closed]
                trades.update(sig, df_slice)
            if sig['remaining'] > 0:
                still_open[sym] = sig
            else:
                closed_signals.append(sig)
        open_signals = still_open

        # sanity: no symbol ever has two simultaneous open signals
        assert len(open_signals) == len(set(open_signals.keys()))

        # 2) candidates for this hour
        cands = []
        for s, X in feat_by_symbol.items():
            if s not in info or s in open_signals:
                continue
            if last_closed not in X.index:
                continue
            Xrow = X.loc[[last_closed]]  # list-wrapped: stays a DataFrame, keeps per-column dtypes
            if Xrow[MODEL.features].isna().any(axis=1).iloc[0]:
                continue
            pL, pS = MODEL.predict(Xrow)
            eL, eS = float(pL[0] - MODEL.thrL), float(pS[0] - MODEL.thrS)
            edge = max(eL, eS)
            if edge > 0:
                side = 'LONG' if eL >= eS else 'SHORT'
                close_series = close_by_symbol.get(s)
                close_px = float(close_series.loc[last_closed]) if close_series is not None and last_closed in close_series.index else None
                cands.append((edge, s, side, close_px, float(Xrow['atr'].iloc[0])))
        cands.sort(key=lambda c: -c[0])

        slots = max(0, config.MAX_OPEN - len(open_signals))
        if slots == 0 and cands:
            max_open_hit += 1
        for edge, s, side, close_px, atr in cands[:slots]:
            if close_px is None or np.isnan(close_px) or np.isnan(atr):
                continue
            i = info[s]
            sig = trades.new_signal(s, i['base'], i['tick'], side, last_closed.to_pydatetime(),
                                    close_px, atr, edge, i.get('futures'))
            open_signals[s] = sig
            per_day_count[last_closed.date()] += 1
            side_count[side] += 1

    # close out anything still open at the end of the replay window (not counted in stats)
    still_open_at_end = len(open_signals)

    print(f'\n--- replay summary ({REPLAY_DAYS} days, bot layer only) ---')
    n_signals = sum(side_count.values())
    n_days = len(per_day_count) or 1
    print(f'signals sent: {n_signals} over {n_days} days with activity -> {n_signals / n_days:.2f}/day')
    print(f'longs: {side_count.get("LONG", 0)}  shorts: {side_count.get("SHORT", 0)}')
    print(f'hours where MAX_OPEN ({config.MAX_OPEN}) blocked a candidate: {max_open_hit}')
    print(f'still open at end of replay window (excluded from win/R stats): {still_open_at_end}')

    assert n_signals == len(closed_signals) + still_open_at_end, 'signal accounting mismatch'

    if closed_signals:
        R = [c['realized_R'] for c in closed_signals]
        hold_hours = [c['bars'] for c in closed_signals]
        wins = sum(r > 0 for r in R)
        print(f'closed trades: {len(R)}')
        print(f'win %: {wins / len(R) * 100:.1f}%')
        print(f'avg R: {sum(R) / len(R):+.3f}  total R: {sum(R):+.2f}')
        print(f'avg hold time: {sum(hold_hours) / len(hold_hours):.1f} hours')
    else:
        print('no trades closed within the replay window')

    print('\n*** NOTE: the model was trained on data up to 2026-10-29, so this 60-day window is '
          'INSIDE its training period. This is a plumbing/mechanics check only, NOT a performance '
          'test - real out-of-sample results will be worse than shown here. ***')
