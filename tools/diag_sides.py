"""READ-ONLY diagnostic (Ahmed 2026-12-09): why did the champion take a run of shorts after the market turned?

Run it in the Railway shell of the bot service, from the app folder, during :20-:50 UTC (the bot's own candle fetches run at :00-:08):
    python tools/diag_sides.py [SINCE=2026-12-08]

It writes NOTHING (no files, no state, no orders, no Telegram) and prints no secrets (it reads no key / token / env value).
Network: public Binance spot klines only (about 70 coins x 2 requests, spaced 0.25 s) - it stops at the first error.

Prints:
  A. per UTC day, last 14 days, from DATA_DIR/research/predictions.csv: mean pL / pS of all scored coins, the thresholds, how many coins were above
     the long / short threshold per hour on average, hours with at least one long / short candidate, signals SENT by side, next to BTC 24h / 7d return.
  B. the last 48 hours hour by hour (to see how fast the scores react to a turn).
  C. shadow books by side, last 14 days: closed trades, mean net R (from DATA_DIR/shadow/<book>/state.json).
  D. for every SHORT signal sent since SINCE: the cycle's logged pS, a recomputed pS (parity check) and the top 5 feature contributions
     (LightGBM pred_contrib of the short model) at that cycle.
"""
import glob
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

SINCE = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else '2026-12-08')
PRED = os.path.join(config.DATA_DIR, 'research', 'predictions.csv')


def load_pred():
    df = pd.read_csv(PRED)
    t = pd.to_datetime(df['time'], utc=True)
    df['time'] = t.dt.tz_localize(None)                              # naive UTC, like the klines
    df['sent'] = df.groupby(['time', 'symbol'])['sent'].transform(lambda x: 'yes' if (x == 'yes').any() else 'no')   # a re-run of a cycle logs the same coin again with sent='no': a signal sent in ANY run counts as sent
    df = df.drop_duplicates(['time', 'symbol'], keep='first')      # the first run is the live decision (the scores of the re-runs are identical)
    return df


def btc_returns():
    import binance
    b = binance.klines('BTCUSDT', config.WINDOW_BARS)
    s = b.set_index('time')['close']
    return pd.DataFrame({'ret24': s.pct_change(24) * 100, 'ret168': s.pct_change(168) * 100})


def part_ab(df, btc):
    thrL, thrS = df['thrL'], df['thrS']
    sent = df['sent'] == 'yes'
    df = df.assign(cl=(df['pL'] > thrL), cs=(df['pS'] > thrS), sl=(sent & (df['side'] == 'LONG')), ss=(sent & (df['side'] == 'SHORT')))
    hour = df.groupby('time').agg(pL=('pL', 'mean'), pS=('pS', 'mean'), nL=('cl', 'sum'), nS=('cs', 'sum'), n=('symbol', 'count'),
                                  sentL=('sl', 'sum'), sentS=('ss', 'sum'))
    hour = hour.join(btc, how='left')
    last = hour.index.max()
    h14 = hour[hour.index > last - pd.Timedelta(days=14)]
    print('A. PER DAY (UTC), mean of the hourly means; thresholds thrL/thrS = %.3f / %.3f (latest)' % (thrL.iloc[-1], thrS.iloc[-1]))
    print('day        hrs  mean_pL mean_pS  coins>thrL/hr coins>thrS/hr  hrs_with_L hrs_with_S  sentL sentS  BTC24h%  BTC7d%  (BTC at the last hour of the day)')
    for day, g in h14.groupby(h14.index.normalize()):
        print('%s %3d  %.4f  %.4f   %6.2f        %6.2f        %3d        %3d       %3d   %3d   %7.2f %7.2f' % (
            day.date(), len(g), g.pL.mean(), g.pS.mean(), g.nL.mean(), g.nS.mean(), (g.nL > 0).sum(), (g.nS > 0).sum(), g.sentL.sum(), g.sentS.sum(),
            g.ret24.iloc[-1], g.ret168.iloc[-1]))
    today = h14[h14.index.normalize() == last.normalize()]
    print('TODAY so far: %d hours scored, %d of them with at least one coin above the LONG threshold, %d with at least one above the SHORT threshold' % (
        len(today), int((today.nL > 0).sum()), int((today.nS > 0).sum())))
    print()
    print('B. LAST 48 HOURS (time = last closed candle, UTC)')
    print('time              mean_pL mean_pS  coins>thrL coins>thrS  sentL sentS  BTC24h%  BTC7d%')
    for t, r in hour[hour.index > last - pd.Timedelta(hours=48)].iterrows():
        print('%s  %.4f  %.4f     %3d        %3d       %2d    %2d   %7.2f %7.2f' % (t.strftime('%m-%d %H:%M'), r.pL, r.pS, r.nL, r.nS, r.sentL, r.sentS, r.ret24, r.ret168))
    print()


def part_c():
    print('C. SHADOW BOOKS BY SIDE (closed trades, entry in the last 14 days; net R)')
    root = os.path.join(config.DATA_DIR, 'shadow')
    for f in sorted(glob.glob(os.path.join(root, '*', 'state.json'))):
        book = os.path.basename(os.path.dirname(f))
        try:
            st = json.load(open(f, encoding='utf-8'))
        except Exception as e:  # noqa: BLE001
            print(' ', book, 'unreadable', e.__class__.__name__)
            continue
        rows = [t for t in st.get('closed') or [] if t.get('entry_time')]
        if not rows:
            print(' ', book, 'no closed trades')
            continue
        end = max(pd.Timestamp(t['entry_time']) for t in rows)
        rows = [t for t in rows if pd.Timestamp(t['entry_time']) > end - pd.Timedelta(days=14)]
        out = []
        for side in ('LONG', 'SHORT'):
            r = np.array([t['net_R'] for t in rows if str(t.get('side', '')).upper() == side and t.get('net_R') is not None], float)
            out.append('%s n=%d mean=%s sum=%s' % (side, len(r), '%.2f' % r.mean() if len(r) else '-', '%.2f' % r.sum() if len(r) else '-'))
        print('  %-40s %s | open now: %d' % (book[:40], ' | '.join(out), len(st.get('open') or [])))
    print()


def part_d(df):
    import binance
    import features as F
    from model import Model
    sent = df[(df['side'] == 'SHORT') & (df['sent'] == 'yes') & (df['time'] >= SINCE)].sort_values('time')
    print('D. SHORT SIGNALS SENT since %s: %d' % (SINCE.date(), len(sent)))
    if sent.empty:
        return
    model = Model()
    feats = model.features
    base = [f for f in feats if f not in F.XS_FEATURES]
    train = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
    syms = sorted(set(train) | set(sent['symbol']) | {'BTCUSDT'})
    raw = {}
    for s in syms:
        try:
            raw[s] = binance.klines(s, config.WINDOW_BARS)
        except Exception as e:  # noqa: BLE001
            print('  STOP: kline fetch failed for %s (%s) - printing what exists' % (s, e.__class__.__name__))
            break
        time.sleep(0.25)
    btcf = F.btc_frame(raw['BTCUSDT'])
    full = {}
    for s, d in raw.items():
        try:
            full[s] = F.coin_features(d, btcf, with_labels=False)       # causal features: the row at time t equals the live row at that cycle
        except Exception as e:  # noqa: BLE001
            print('  features failed for', s, e.__class__.__name__)
    print('model %s | short threshold %.4f | pS = the short model score (its meaning, probability or other, is not verified here); a contribution is in the same units as the score, + pushes it UP (towards a short signal)' % (model.model_version, model.thrS))
    for t, g in sent.groupby('time'):
        ref, qry = {}, {}
        for s, X in full.items():
            row = X[X['time'] == t]
            if row.empty or row[base].isna().any(axis=1).iloc[0]:
                continue
            fr = row[['time'] + F.XS_BASE_COLS]
            if s in train:
                ref[s] = fr
            qry[s] = row
        xs = F.cross_sectional_vs_reference(ref, {s: r[['time'] + F.XS_BASE_COLS] for s, r in qry.items()}) if ref else None
        for _, sg in g.iterrows():
            s = sg['symbol']
            if xs is None or s not in qry or s not in xs:
                print('  %s %s: features unavailable at that cycle' % (t, s))
                continue
            X = pd.concat([qry[s].reset_index(drop=True), xs[s].drop(columns='time').reset_index(drop=True)], axis=1)
            xv = X[feats]
            if xv.isna().any(axis=1).iloc[0]:
                print('  %s %s: NaN features' % (t, s))
                continue
            pS = float(model.mS.predict(xv)[0])
            contrib = model.mS.predict(xv, pred_contrib=True)[0]
            top = sorted(zip(feats, contrib[:-1], xv.iloc[0].values), key=lambda z: -abs(z[1]))[:5]
            print('  cycle %s  %-10s logged pS %.4f  recomputed pS %.4f (%s)' % (
                t.strftime('%m-%d %H:%M'), s, sg['pS'], pS, 'MATCH' if abs(pS - sg['pS']) < 1e-3 else 'DIFFERS - read the contributions with care'))
            for name, c, v in top:
                print('        %-22s contrib %+.3f   value %.4g' % (name, c, v))
    print('(contributions plus the bias term add up to the score; a feature named xs_* is a rank among the reference coins)')


def main():
    df = load_pred()
    print('predictions.csv: %d rows, %s .. %s UTC\n' % (len(df), df['time'].min(), df['time'].max()))
    part_ab(df, btc_returns())
    part_c()
    part_d(df)


if __name__ == '__main__':
    main()
