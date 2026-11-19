"""G5 measurement helper for the monthly job: runs the REAL pipeline (build -> walk-forward -> final fit -> gates) on synthetic random-walk coins of the REAL size
(3 y + 90 d of hourly bars per coin, the production window and recipe) for N coins, prints seconds and peak RSS per stage, and extrapolates linearly to 64 coins.
Synthetic data = the cost of the code path, not a performance number. Run it for two N (e.g. 4 and 8) in separate processes to get the slope:

    python tools/measure_monthly.py 4
    python tools/measure_monthly.py 8
The first REAL run on the trainer is a MONTHLY_PUBLISH-less dry run whose log carries the same [G5] lines: that run is the measurement that counts.
"""
import json
import os
import sys
import tempfile
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
HOUR_MS = 3_600_000
COINS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'ADAUSDT', 'DOGEUSDT', 'LINKUSDT', 'AVAXUSDT', 'DOTUSDT', 'LTCUSDT', 'TRXUSDT', 'ATOMUSDT']


def synth(n_coins, years=3.0, warmup=90, end_ms=None):
    end_ms = end_ms or (1_780_000_000_000 // (24 * HOUR_MS)) * 24 * HOUR_MS
    n = int((years * 365 + warmup) * 24)
    t0 = end_ms - n * HOUR_MS
    out = {}
    for j in range(n_coins):
        rng = np.random.default_rng(100 + j)
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.006, n)))
        o = np.r_[c[0], c[:-1]]
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.002, n)))
        l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.002, n)))
        base = rng.uniform(900, 1100, n)
        out[COINS[j]] = np.column_stack([t0 + np.arange(n) * HOUR_MS, o, h, l, c, base, base * c * 2.0]).astype(np.float64)
    return out, end_ms


def main(n_coins):
    import monthly_job as M
    import train_futures as T
    raw, end_ms = synth(n_coins)
    work = tempfile.mkdtemp(prefix='measure_monthly_')
    cfg = dict(workdir=work, years=3.0, warmup_days=90, wf_min_train_days=365, wf_test_days=91, threads=2, max_rss_mb=0, end_ms=end_ms, publish=False,
               champion_dir=os.path.join(work, 'none'), coins=COINS[:n_coins])
    loader = lambda s, cache, start, end, budget: raw[s][(raw[s][:, 0] >= start) & (raw[s][:, 0] + HOUR_MS <= end)]      # noqa: E731
    t0 = time.time()
    r = M.run_monthly(cfg, loader=loader, notify=lambda t: None, log=lambda *a: None)
    total = time.time() - t0
    cur, peak = T.mem_mb()
    bars = len(next(iter(raw.values())))
    print(json.dumps({'coins': n_coins, 'bars_per_coin': bars, 'status': r.get('status'), 'total_seconds': round(total, 1), 'peak_rss_mb': round(peak) if peak else None, 'stages': r.get('g5')}))
    return 0


if __name__ == '__main__':
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 4))
