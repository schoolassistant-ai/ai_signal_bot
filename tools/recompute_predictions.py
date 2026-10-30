"""Section D.3: recompute predictions.csv's logged pL/pS offline from real Binance data + the
real production model (fetched read-only from /data/models via `railway ssh`, see
VERIFY_REPORT.md for the exact commands), and diff against what's stored, per cycle."""
import json
import pickle
import sys
import os
from collections import defaultdict

import lightgbm as lgb
import pandas as pd

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance   # noqa: E402
import features as F  # noqa: E402

HERE = os.path.dirname(__file__)
CACHE = os.path.join(HERE, 'parity_cache.pkl')


def main():
    meta = json.load(open(os.path.join(HERE, '..', 'prod_models', 'meta.json')))
    mL = lgb.Booster(model_file=os.path.join(HERE, '..', 'prod_models', 'model_L.txt'))
    mS = lgb.Booster(model_file=os.path.join(HERE, '..', 'prod_models', 'model_S.txt'))
    feats = meta['features']

    df = pd.read_csv(os.path.join(HERE, '..', 'prod_predictions.csv'))
    df['time'] = pd.to_datetime(df['time'])
    last_time = df['time'].max()
    cycle_all = df[df['time'] == last_time]
    # A restart mid-hour makes the bot reprocess the same already-closed candle again (harmless -
    # see VERIFY_REPORT Section A.1), which can log >1 row per (time, symbol): the CSV is
    # append-only, so the LAST physical occurrence is the most recent real cycle run and is what
    # production actually acted on - keep only that one per symbol before comparing.
    cycle = cycle_all.drop_duplicates('symbol', keep='last')
    if len(cycle) < len(cycle_all):
        print(f'note: {len(cycle_all)} rows at this timestamp, {len(cycle_all) - len(cycle)} were '
              f'duplicate (time,symbol) rows from an overlapping restart - kept the latest of each')
    symbols = sorted(cycle['symbol'].unique())
    print(f'recomputing cycle {last_time}, {len(symbols)} symbols')

    with open(CACHE, 'rb') as f:
        cached = pickle.load(f)
    raw = cached['raw']
    missing = [s for s in symbols if s not in raw]
    if missing:
        print(f'fetching {len(missing)} symbols not in cache: {missing[:5]}...')
        for s in missing:
            try:
                raw[s] = binance.klines(s, 2500)
            except Exception as e:
                print(f'  skip {s}: {e}')
    if 'BTCUSDT' not in raw:
        raw['BTCUSDT'] = binance.klines('BTCUSDT', 2500)

    btc = F.btc_frame(raw['BTCUSDT'])
    per_coin = {}
    for s in symbols:
        if s not in raw:
            continue
        d = raw[s]
        if not (d['time'] == last_time).any():
            continue
        try:
            Xi = F.coin_features(d, btc, with_labels=False)
        except Exception as e:
            print(f'  feature calc failed for {s}: {e}')
            continue
        per_coin[s] = Xi.assign(symbol=s)

    xs = F.cross_sectional({s: Xi[['time'] + F.XS_BASE_COLS] for s, Xi in per_coin.items()})
    rows = []
    for s, Xi in per_coin.items():
        xcols = xs[s].drop(columns='time').reset_index(drop=True)
        rows.append(pd.concat([Xi.reset_index(drop=True), xcols], axis=1))
    X = pd.concat(rows, ignore_index=True)
    X = X[X['time'] == last_time]

    missing_feats = [f for f in feats if f not in X.columns]
    if missing_feats:
        print('MISSING feature columns:', missing_feats)
        return 1

    Xf = X[X[feats].notna().all(axis=1)]
    pL = mL.predict(Xf[feats])
    pS = mS.predict(Xf[feats])
    recomputed = dict(zip(Xf['symbol'], zip(pL, pS)))

    mismatches = []
    checked = 0
    for _, row in cycle.iterrows():
        s = row['symbol']
        if s not in recomputed:
            continue
        rpL, rpS = recomputed[s]
        checked += 1
        if abs(rpL - row['pL']) > 1e-6 or abs(rpS - row['pS']) > 1e-6:
            mismatches.append({'symbol': s, 'stored_pL': row['pL'], 'recomputed_pL': rpL,
                                'stored_pS': row['pS'], 'recomputed_pS': rpS})

    print(f'checked {checked}/{len(cycle)} symbols (others skipped - NaN features or missing data)')
    print(f'mismatches (>1e-6): {len(mismatches)}')
    for m in mismatches[:15]:
        print('  ', m)
    return 1 if mismatches else 0


if __name__ == '__main__':
    sys.exit(main())
