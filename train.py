"""Retrain the long/short models on the last 3 years of 1H data (same recipe that was validated walk-forward)."""
import json
import os
import shutil
import sys
import time

import lightgbm as lgb
import numpy as np
import pandas as pd

import binance
import config
import features as F

YEARS = 3
PARAMS = dict(objective='regression', learning_rate=0.03, num_leaves=15, min_data_in_leaf=5000, feature_fraction=0.7,
              bagging_fraction=0.5, bagging_freq=1, lambda_l2=10, verbose=-1, num_threads=2, seed=7)


def main():
    t0 = time.time()
    start = pd.Timestamp.utcnow().tz_localize(None) - pd.Timedelta(days=YEARS * 365 + 90)   # +90d warm-up
    start_ms = int(start.timestamp() * 1000)
    syms = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
    raw = {}
    for s in dict.fromkeys(['BTCUSDT'] + syms):
        try:
            df = binance.klines_range(s, start_ms)
            if len(df) >= 2000:
                raw[s] = df
            print(s, len(df), flush=True)
        except Exception as e:
            print('skip', s, e, flush=True)
    btc = F.btc_frame(raw['BTCUSDT'])
    per_coin = {s: F.coin_features(df, btc, with_labels=True) for s, df in raw.items()}
    # cross-sectional ("coin vs market") features: computed once across every training coin's
    # full history, per hour - the live bot computes the identical function for just the last
    # closed hour across the coins it scans (see features.cross_sectional's docstring for why
    # the two are guaranteed to match: the rank at an hour only depends on that hour).
    xs = F.cross_sectional({s: X[['time'] + F.XS_BASE_COLS] for s, X in per_coin.items()})
    parts = []
    for s, X in per_coin.items():
        xcols = xs[s].drop(columns='time').reset_index(drop=True)
        X = pd.concat([X.reset_index(drop=True), xcols], axis=1)
        X = X.dropna(subset=['RL', 'RS', 'ret168'])
        num = X.select_dtypes('float64').columns
        X[num] = X[num].astype(np.float32)
        parts.append(X)
    D = pd.concat(parts, ignore_index=True)
    meta_old = json.load(open(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json')))
    FEATS = meta_old['features']
    if not all(f in FEATS for f in F.XS_FEATURES):
        FEATS = FEATS + [f for f in F.XS_FEATURES if f not in FEATS]
    end = D.time.max()
    tr = D[(D.time >= end - pd.Timedelta(days=YEARS * 365)) & (D.time < end - pd.Timedelta('48h'))].iloc[::3]
    out = os.path.join(config.DATA_DIR, 'models_new')
    os.makedirs(out, exist_ok=True)
    meta = dict(meta_old, trained_at=str(end), train_rows=len(tr), coins=len(raw), features=FEATS,
               feature_set='xs1-ref')
    for side in 'LS':
        m = lgb.train(PARAMS, lgb.Dataset(tr[FEATS], tr['R' + side].clip(-2, 2.2)), 150)
        m.save_model(os.path.join(out, f'model_{side}.txt'))
        meta['thr_' + side] = float(np.quantile(m.predict(tr[FEATS]), 0.95))
    json.dump(meta, open(os.path.join(out, 'meta.json'), 'w'), indent=1)
    final = os.path.join(config.DATA_DIR, 'models')
    if os.path.exists(final):
        shutil.rmtree(final)
    os.replace(out, final)
    print(f'done: {len(tr)} rows, {len(raw)} coins, {time.time() - t0:.0f}s', flush=True)


if __name__ == '__main__':
    sys.exit(main())
