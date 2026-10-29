"""Section 3 of the audit: live read-only check against real Binance data. DRY_RUN is forced by
conftest.py, so nothing is ever sent to Telegram. This reuses bot.py's real functions
(refresh_universe, fetch_all, features, Model.predict) - run explicitly with: pytest -m live -s
tests/test_live_check.py  (the -s flag is needed to see the printed report)."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import bot
import config
import features as F
from model import Model

pytestmark = pytest.mark.live


def test_live_universe_and_edge_distribution():
    MODEL = Model()
    rows = bot.refresh_universe(force=True)
    print(f'\nuniverse size: {len(rows)} coins')
    assert len(rows) > 0

    info = {r['symbol']: r for r in rows}
    symbols = list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows]))
    data = bot.fetch_all(symbols)
    fetched = len(data)
    missing = len(symbols) - fetched
    print(f'fetched klines for {fetched}/{len(symbols)} symbols ({missing} failed/empty)')
    assert 'BTCUSDT' in data, 'BTC data is required every cycle'

    btc = F.btc_frame(data['BTCUSDT'])
    last_closed = data['BTCUSDT'].time.iloc[-1]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    print(f'last closed BTC candle (open time): {last_closed}  |  now (UTC): {now}')
    assert last_closed < now, 'the last candle used must already be closed (in the past)'
    # the candle used should be "recently" closed - at most a couple of hours old in a healthy cycle
    age_hours = (now - last_closed).total_seconds() / 3600
    print(f'candle age: {age_hours:.2f} hours')

    too_short = 0
    stale = 0
    nan_skipped = 0
    rows_out = []
    for s, df in data.items():
        if s not in info and s != 'BTCUSDT':
            continue
        if len(df) < config.MIN_BARS:
            too_short += 1
            continue
        if df.time.iloc[-1] != last_closed:
            stale += 1
            continue
        try:
            X = F.coin_features(df, btc, with_labels=False).iloc[[-1]]
        except Exception as e:
            print(f'feature error for {s}: {e}')
            continue
        if X[MODEL.features].isna().any(axis=1).iloc[0]:
            nan_skipped += 1
            continue
        pL, pS = MODEL.predict(X)
        rows_out.append({'symbol': s, 'eL': float(pL[0] - MODEL.thrL), 'eS': float(pS[0] - MODEL.thrS)})

    print(f'skipped: {too_short} too few bars (<{config.MIN_BARS}), {stale} stale last candle, '
          f'{nan_skipped} NaN features')
    print(f'scorable coins this cycle: {len(rows_out)}')
    assert len(rows_out) > 0, 'no coin produced a scorable feature row this cycle'

    edge_df = pd.DataFrame(rows_out)
    edge_df['edge'] = edge_df[['eL', 'eS']].max(axis=1)
    print('\neL (long edge = pL - thrL) distribution:')
    print(edge_df['eL'].describe())
    print('\neS (short edge = pS - thrS) distribution:')
    print(edge_df['eS'].describe())

    closest = edge_df.assign(dist=lambda d: -d['edge']).sort_values('edge', ascending=False)
    print('\ntop 10 candidates by edge (edge > 0 would be sent as a signal):')
    print(closest[['symbol', 'eL', 'eS', 'edge']].head(10).to_string(index=False))

    n_candidates = int((edge_df['edge'] > 0).sum())
    print(f'\ncoins currently above threshold (candidates): {n_candidates}')
