"""READ-ONLY parity check (Ahmed 2026-12-09): recompute the short score of logged signals from fresh Binance klines with N bars per coin
(the live bot uses config.WINDOW_BARS = 2500) and compare with what the bot logged / decided. Writes nothing, prints no secrets.
Run in the Railway shell during :20-:50 UTC:   python tools/diag_parity.py 2026-12-08 1500 2500
args: SINCE (UTC date), then one or more bar counts to try. About 140 public spot-kline requests per bar count, 0.25 s apart."""
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import binance  # noqa: E402
import config  # noqa: E402
import features as F  # noqa: E402
from model import Model  # noqa: E402

SINCE = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else '2026-12-08')
BARS = [int(x) for x in sys.argv[2:]] or [1500, 2500]
df = pd.read_csv(os.path.join(config.DATA_DIR, 'research', 'predictions.csv'))
df['time'] = pd.to_datetime(df['time'], utc=True).dt.tz_localize(None)
df['sent'] = df.groupby(['time', 'symbol'])['sent'].transform(lambda x: 'yes' if (x == 'yes').any() else 'no')
df = df.drop_duplicates(['time', 'symbol'], keep='first')                  # the first row is the live decision; sent in ANY copy counts as sent
sent = df[(df['side'] == 'SHORT') & (df['time'] >= SINCE) & (df['pS'] > df['thrS'])].sort_values('time')
sent = sent[sent['sent'] == 'yes']
model = Model()
feats = model.features
base = [f for f in feats if f not in F.XS_FEATURES]
train = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
syms = sorted(set(train) | set(sent['symbol']) | {'BTCUSDT'})
print('signals compared: %d | bar counts: %s | model %s' % (len(sent), BARS, model.model_version))
res = {}
for nb in BARS:
    raw = {}
    for s in syms:
        try:
            raw[s] = binance.klines(s, nb)
        except Exception as e:  # noqa: BLE001
            print('STOP: kline fetch failed for', s, e.__class__.__name__)
            sys.exit(1)
        time.sleep(0.25)
    btcf = F.btc_frame(raw['BTCUSDT'])
    full = {s: F.coin_features(d, btcf, with_labels=False) for s, d in raw.items()}
    for t, g in sent.groupby('time'):
        ref, qry = {}, {}
        for s, X in full.items():
            row = X[X['time'] == t]
            if row.empty or row[base].isna().any(axis=1).iloc[0]:
                continue
            (ref if s in train else {})[s] = row[['time'] + F.XS_BASE_COLS]
            qry[s] = row
        xs = F.cross_sectional_vs_reference(ref, {s: r[['time'] + F.XS_BASE_COLS] for s, r in qry.items()})
        for _, sg in g.iterrows():
            s = sg['symbol']
            if s not in xs:
                res[(t, s, nb)] = None
                continue
            X = pd.concat([qry[s].reset_index(drop=True), xs[s].drop(columns='time').reset_index(drop=True)], axis=1)
            res[(t, s, nb)] = (float(model.mS.predict(X[feats])[0]), len(ref), int((raw[s]['time'] <= t).sum()))
print('cycle        symbol      logged  ' + '  '.join('pS@%d(refs,bars)' % b for b in BARS))
for _, sg in sent.iterrows():
    cells = []
    for nb in BARS:
        r = res.get((sg['time'], sg['symbol'], nb))
        cells.append('%.4f%s(%d,%d)' % (r[0], '=' if abs(r[0] - sg['pS']) < 1e-4 else '!', r[1], r[2]) if r else 'n/a')
    print('%s  %-10s %.4f  %s' % (sg['time'].strftime('%m-%d %H:%M'), sg['symbol'], sg['pS'], '  '.join(cells)))
