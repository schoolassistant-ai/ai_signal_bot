"""T1.3 child process of the futures feed: builds the futures feature frame for ONE closed hour from the kline cache.

    python futfeed_build.py --cache DIR --pop pop_<t>.json [--mem-mb N]

Own GIL, own address-space cap (RLIMIT_AS, Linux), the parent kills it on a timeout and gives it a scrubbed environment. It reads files and writes
x_<t>.npz + meta_<t>.json (meta last = the 'ready' marker). It imports only universe/features/config (no telegram, execution, bot, network)."""
import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _limit_memory(mb):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (int(mb) * 1024 * 1024, int(mb) * 1024 * 1024))
    except Exception:  # noqa: BLE001  (Windows / no resource module: the parent's timeout is the only guard)
        pass


def _peak_rss_mb():
    try:
        import resource
        import platform
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / (1024.0 if platform.system() == 'Linux' else 1024.0 * 1024.0)
    except Exception:  # noqa: BLE001
        try:
            import psutil
            return psutil.Process().memory_info().rss / 1e6
        except Exception:  # noqa: BLE001
            return None


def frame_stats(arrays, X, U):
    """T1.3e diagnostics, no extra model of the world: why the hour's frame has the train_elig/trade_ok it has. vol24 is the SAME number live_hour
    uses (U.vol24 on the dense quote volume); `tainted` = a synthetic (filled) bar within the last GAP_BACK_BARS bars (the cache has a hole there)."""
    n_loaded = len(arrays)
    v24, tainted, hole_age = [], 0, []
    tainted_liquid = 0
    for s, a in arrays.items():
        v = float(U.vol24(a[:, 6])[-1])
        v24.append(v)
        filled = a[:, 7] > 0
        if bool(U.gap_taint(filled, fwd=0)[-1]):
            tainted += 1
            tainted_liquid += int(v >= U.TRAIN_MIN_VOL_USD)
            hole_age.append(int(len(filled) - 1 - np.nonzero(filled)[0][-1]))
    v = np.array([x for x in v24 if np.isfinite(x)]) if v24 else np.empty(0)
    n = len(X)
    elig = int(X['train_elig'].sum()) if n else 0
    liquid = int((v >= U.TRAIN_MIN_VOL_USD).sum())
    return dict(loaded=n_loaded, rows=n, train_elig=elig, trade_ok=int(X['trade_ok'].sum()) if n else 0, liquid_5m=liquid,
                tainted=tainted, tainted_liquid=tainted_liquid, atr_or_other=max(0, liquid - tainted_liquid - elig),
                vol24_min=float(v.min()) if len(v) else None, vol24_med=float(np.median(v)) if len(v) else None,
                vol24_max=float(v.max()) if len(v) else None,
                last_hole_age_med=float(np.median(hole_age)) if hole_age else None)


def build(cache_dir, pop_path):
    import config
    import universe as U
    with open(pop_path, encoding='utf-8') as f:
        pop = json.load(f)
    t_ms = int(pop['t_ms'])
    feats = list(pop['features'])
    arrays = {}
    for s in pop['symbols']:
        p = os.path.join(cache_dir, s + '.npy')
        if not os.path.exists(p):
            continue
        a = np.load(p, allow_pickle=False)
        if a.ndim != 2 or a.shape[1] != 7 or len(a) == 0 or int(a[-1, 0]) != t_ms:
            continue
        dense, _ = U.fill_gaps(a[-config.WINDOW_BARS:])
        arrays[s] = dense
    out = U.live_hour(arrays, t_ms, feats)
    pop['stats'] = frame_stats(arrays, out, U)
    return t_ms, feats, arrays, out, pop


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', required=True)
    ap.add_argument('--pop', required=True)
    ap.add_argument('--mem-mb', type=int, default=0)
    a = ap.parse_args(argv)
    if a.mem_mb:
        _limit_memory(a.mem_mb)
    t0 = time.time()
    t_ms, feats, arrays, X, pop = build(a.cache, a.pop)
    n = len(X)
    xp, mp = os.path.join(a.cache, f'x_{t_ms}.npz'), os.path.join(a.cache, f'meta_{t_ms}.json')
    tmpx = xp + '.tmp.npz'
    if n:
        np.savez(tmpx, feat=X[feats].to_numpy(np.float32), names=np.array(feats), symbol=np.array(X['symbol'].tolist()),
                 time_ms=(X['time'].astype('datetime64[ms]').astype(np.int64)).to_numpy(), close=X['close'].to_numpy(np.float64),
                 atr=X['atr'].to_numpy(np.float64), vol24=X['vol24'].to_numpy(np.float64),
                 train_elig=X['train_elig'].to_numpy(bool), trade_ok=X['trade_ok'].to_numpy(bool))
    else:
        np.savez(tmpx, feat=np.empty((0, len(feats)), np.float32), names=np.array(feats), symbol=np.array([], dtype='U1'),
                 time_ms=np.empty(0, np.int64), close=np.empty(0), atr=np.empty(0), vol24=np.empty(0),
                 train_elig=np.empty(0, bool), trade_ok=np.empty(0, bool))
    os.replace(tmpx, xp)
    meta = dict(t_ms=t_ms, features_hash=pop.get('features_hash'), rows=n, loaded=len(arrays), expected=pop.get('expected'), coverage=pop.get('coverage'), seconds=round(time.time() - t0, 2),
                peak_rss_mb=_peak_rss_mb(), n_train_elig=int(X['train_elig'].sum()) if n else 0, n_trade_ok=int(X['trade_ok'].sum()) if n else 0,
                stats=pop.get('stats'), info={s: pop['info'][s] for s in (X['symbol'].tolist() if n else []) if s in pop.get('info', {})})
    tmpm = mp + '.tmp'
    with open(tmpm, 'w', encoding='utf-8') as f:
        json.dump(meta, f)
    os.replace(tmpm, mp)               # meta LAST: its existence means x_<t> is complete
    return 0


if __name__ == '__main__':
    sys.exit(main())
