"""T1.1b: how much do features at hour t differ between (a) the full history up to t (what train_futures.py computes)
and (b) only the last WINDOW bars up to t (what the live bot has)? Reads the small-mode raw/*.npy cache (public data).
Usage: python tools/warmup_parity.py WORKDIR [--window 2500] [--samples 40] [--seed 7] [--cap N]"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import features as F  # noqa: E402
import train_futures as T  # noqa: E402


def features_at(a, btc_a, t_idx, lookback):
    """Features of the bar a[t_idx] computed from at most `lookback` bars ending there (None = all history)."""
    lo = 0 if lookback is None else max(0, t_idx + 1 - lookback)
    g = T.to_frame(a[lo:t_idx + 1])
    tt = a[lo:t_idx + 1, 0]
    j0 = int(np.searchsorted(btc_a[:, 0], tt[0])); j1 = int(np.searchsorted(btc_a[:, 0], tt[-1], side='right'))
    btc = F.btc_frame(T.to_frame(btc_a[j0:j1])[['time', 'close']])
    X = F.coin_features(g, btc, with_labels=False)
    return X.iloc[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('workdir'); ap.add_argument('--window', type=int, default=2500)
    ap.add_argument('--samples', type=int, default=40); ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--cap', type=int, default=None, help='also test a training lookback of this many bars')
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    raw = os.path.join(a.workdir, 'raw')
    btc_a = np.load(os.path.join(raw, 'BTCUSDT.npy'))
    names = T.base_feature_names()
    coins = sorted(f[:-4] for f in os.listdir(raw) if f.endswith('.npy') and '.tmp' not in f)
    diffs = {n: [] for n in names}
    vals = {n: [] for n in names}
    for _ in range(a.samples):
        s = coins[rng.integers(len(coins))]
        arr = np.load(os.path.join(raw, s + '.npy'))
        if len(arr) < a.window + 400:
            continue
        t = int(rng.integers(a.window + 300, len(arr)))
        full = features_at(arr, btc_a, t, None)
        live = features_at(arr, btc_a, t, a.window)
        for n in names:
            x, y = float(full[n]), float(live[n])
            vals[n].append(x)
            if not (np.isnan(x) and np.isnan(y)):
                diffs[n].append(abs(x - y) if not (np.isnan(x) or np.isnan(y)) else np.inf)
    print(f'window={a.window} samples={a.samples} seed={a.seed}')
    print(f'{"feature":<16}{"n":>4}{"max abs diff":>14}{"mean abs diff":>15}{"max/std":>10}{"n>1e-6":>8}')
    for n in names:
        d = np.array(diffs[n]) if diffs[n] else np.array([0.0])
        sd = float(np.nanstd(vals[n])) or 1.0
        if d.max() > 1e-6 or '--all' in sys.argv:
            print(f'{n:<16}{len(diffs[n]):>4}{d.max():>14.6g}{d.mean():>15.6g}{d.max() / sd:>10.3g}{int((d > 1e-6).sum()):>8}')
    print('(features not listed differ by <= 1e-6 in every sample)')


if __name__ == '__main__':
    main()
