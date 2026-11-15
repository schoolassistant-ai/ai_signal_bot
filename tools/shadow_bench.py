"""tools/shadow_bench.py <n_challengers> [hours]  -  G5: wall time and RSS of shadow.run_hour with 0 / 1 / 3 REAL spot-model clones (bundled model) on a representative cycle
(700 scored coins, 2500-bar candle frames, up to 5 open trades per book). Foreground, one process, no network."""
import json
import os
import shutil
import sys
import tempfile
import time

import numpy as np
import pandas as pd
import psutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
tmp = tempfile.mkdtemp(prefix='g5_')
os.environ['DATA_DIR'] = tmp
os.environ['DRY_RUN'] = 'true'
import config  # noqa: E402
import registry as R  # noqa: E402
import shadow as S  # noqa: E402

proc = psutil.Process()
meta = json.load(open(os.path.join(ROOT, 'models', 'meta.json')))
feats = meta['features']
N_COINS, N_BARS, HOURS = 700, 2500, int(sys.argv[2]) if len(sys.argv) > 2 else 24
n_chall = int(sys.argv[1])
rng = np.random.default_rng(1)
syms = [f'C{i:03d}USDT' for i in range(N_COINS)]
info = {s: {'symbol': s, 'base': s[:-4], 'tick': 0.01, 'futures': s, 'min_notional': 5.0, 'step_size': 0.001} for s in syms}
T0 = pd.Timestamp('2026-03-01 00:00:00')
frames = {}
for s in syms:
    c = 100 + np.cumsum(rng.normal(0, 0.1, N_BARS + HOURS))
    o = np.r_[c[0], c[:-1]]
    frames[s] = pd.DataFrame({'time': pd.date_range(T0 - pd.Timedelta(hours=N_BARS - 1), periods=N_BARS + HOURS, freq='h'), 'open': o,
                              'high': np.maximum(o, c) + .2, 'low': np.minimum(o, c) - .2, 'close': c, 'volume': 1.0})
reg = R.Registry(os.path.join(tmp, 'reg'))
for i in range(n_chall):
    art = os.path.join(tmp, f'art{i}')
    os.makedirs(art)
    for fn in ('model_L.txt', 'model_S.txt', 'meta.json'):
        shutil.copy(os.path.join(ROOT, 'models', fn), art)
    reg.register(dict(id=f'clone-{i}', type='entry', kind='spot', feature_set='base', trained_at=f'2026-11-0{i + 1}', data_window=[], universe_hash='h',
                      params={}, thr_policy={'name': 'train_q95'}, wf={'embargo_hours': 48, 'purged': True}, source='g5'), artifacts=art)
runner = S.Runner(reg, root=os.path.join(tmp, 'shadow'), budget_s=60.0, fail_limit=3, max_rss_mb=0)
base_rss = proc.memory_info().rss / 1048576
peak = base_rss
times = []
for h in range(HOURS):
    lc = T0 + pd.Timedelta(hours=h)
    X = pd.DataFrame(rng.normal(size=(N_COINS, len(feats))), columns=feats)
    X['symbol'], X['close'], X['atr'] = syms, 100.0, 1.0
    X['pL'] = rng.normal(0.1, 0.1, N_COINS)
    X['pS'] = rng.normal(0.1, 0.1, N_COINS)
    X['eL'], X['eS'] = X.pL - meta['thr_L'], X.pS - meta['thr_S']
    X['edge'] = X[['eL', 'eS']].max(axis=1)
    X['side'] = np.where(X.eL >= X.eS, 'LONG', 'SHORT')
    data = {s: f[f.time <= lc].reset_index(drop=True) for s, f in frames.items()}
    ctx = dict(cycle_id=lc.strftime('%Y%m%d%H'), last_closed=lc, X=X, data=data, info=info, stale=False, blocked=False, max_open=5, alert_fn=lambda t: None)
    t = time.perf_counter()
    out = runner.run_hour(ctx)
    runner.join(30)
    times.append(time.perf_counter() - t)
    peak = max(peak, proc.memory_info().rss / 1048576)
    assert out['status'] == 'ok', out
    del data
print(f'challengers={n_chall} hours={HOURS} books={1 + n_chall} per-hour seconds: median {np.median(times):.3f} max {max(times):.3f} '
      f'(first hour incl. model load {times[0]:.3f}) | RSS start {base_rss:.0f} MB, peak {peak:.0f} MB, shadow delta {peak - base_rss:.0f} MB')
for b in os.listdir(os.path.join(tmp, 'shadow')):
    st = json.load(open(os.path.join(tmp, 'shadow', b, 'state.json')))
    print(f'  book {b}: open {len(st["open"])} closed {len(st["closed"])} fails {st["fails"]}')
shutil.rmtree(tmp, ignore_errors=True)
