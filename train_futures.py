"""T1.1 futures dataset + training pipeline (research job; NOT part of the live bot).

    python train_futures.py --small            # 20 liquid coins, 1 year (+90 d warm-up), own dir, prints peak RAM per stage
    python train_futures.py --mode full        # Railway job: every USDT perpetual incl. delisted (needs JOB_ENABLED=true)

Stages (each runs in its OWN subprocess, so its peak RAM is measured alone and memory is returned between stages;
every stage is resumable - finished units are skipped):
  A fetch    archive zips -> raw/<SYM>.npy per coin, universe.json (exclusions, time grid)
  B features coin_features() (the live code, unchanged) per coin -> panel.f64 (xs base planes + vol24) + shards/<SYM>.npz
  C cross    xs_chunk() over 1000-hour chunks of the panel -> ranks.f32, breadth.npy, mkt.npy
  D assemble add the 8 xs columns to every shard -> shards/<SYM>.full.npz
  E train    same LightGBM recipe as train.py, thr = 95th pct of the in-sample prediction -> models_fut/<version>/
  F walkfwd  T1.1d walk-forward reproduction (quarterly refits, 48 h purge, portfolio sim) -> compact report in the log + wf_report.txt

Only PUBLIC data (data.binance.vision + public fapi klines for the newest bars). No key, no signed call, no order
endpoint; never imports bot.py. The process refuses to start if any credential-like variable is present.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import numpy as np
import pandas as pd

import features as F
import futures_data as fd
import universe as U

HERE = os.path.dirname(os.path.abspath(__file__))
HOUR_MS = fd.HOUR_MS
WARMUP_DAYS = 90
EXIT_MEMORY = 3                                   # clean abort by the memory guard (state stays resumable)
FORBIDDEN_ENV = ('BINANCE_API_KEY', 'BINANCE_API_SECRET', 'BINANCE_TESTNET_API_KEY', 'BINANCE_TESTNET_API_SECRET',
                 'BINANCE_LIVE_TRADE_API_KEY', 'BINANCE_LIVE_TRADE_API_SECRET', 'TELEGRAM_BOT_TOKEN', 'HEALTHCHECK_URL',
                 'BACKUP_CHAT_ID', 'RESTORE_VIA_TELEGRAM')
STAGES = ('A', 'B', 'C', 'D', 'E', 'F')
STAGE_NAMES = {'A': 'fetch', 'B': 'features', 'C': 'cross', 'D': 'assemble', 'E': 'train', 'F': 'walkfwd'}
SMALL_COINS = ['BTC', 'ETH', 'BNB', 'SOL', 'XRP', 'DOGE', 'ADA', 'AVAX', 'LINK', 'DOT', 'LTC', 'TRX', 'ATOM', 'NEAR',
               'UNI', 'APT', 'ARB', 'OP', 'SUI', 'FIL']
PARAMS = dict(objective='regression', learning_rate=0.03, num_leaves=15, min_data_in_leaf=5000, feature_fraction=0.7,
              bagging_fraction=0.5, bagging_freq=1, lambda_l2=10, verbose=-1, num_threads=2, seed=7)
ROUNDS = 150
STRIDE = 3
SL_ATR, TP_ATR, MAX_HOLD_H, QUANTILE = 2.0, [2.0, 4.0, 6.0], 48, 0.95


class MemoryGuard(RuntimeError):
    pass


# ---------------------------------------------------------------- memory
def _win_mem():
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD), ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    ps = ctypes.WinDLL('psapi', use_last_error=True)
    ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    if not ps.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        return None, None
    return pmc.WorkingSetSize / 1048576.0, pmc.PeakWorkingSetSize / 1048576.0


def mem_mb():
    """(current RSS MB, peak RSS MB) of this process; (None, None) where the OS cannot tell."""
    try:
        if os.name == 'nt':
            return _win_mem()
        cur = peak = None
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    cur = int(line.split()[1]) / 1024.0
                elif line.startswith('VmHWM:'):
                    peak = int(line.split()[1]) / 1024.0
        return cur, peak
    except Exception:  # noqa: BLE001
        return None, None


def guard(max_rss_mb, where=''):
    """Raise MemoryGuard if the current RSS is above the cap. Called between units of work."""
    cur, _ = mem_mb()
    if cur is not None and max_rss_mb and cur > max_rss_mb:
        raise MemoryGuard(f'RSS {cur:.0f} MB > MAX_RSS_MB {max_rss_mb:.0f} at {where}')


def check_env():
    bad = [k for k in FORBIDDEN_ENV if os.getenv(k)]
    if bad:
        raise SystemExit('refusing to start: credential-like variable(s) present in the environment: ' + ', '.join(bad))


# ---------------------------------------------------------------- configuration / paths
def make_cfg(mode, workdir=None, years=None, max_rss_mb=None, threads=None, end_ms=None, coins=None, use_rest=None):
    small = mode == 'small'
    data_dir = os.getenv('DATA_DIR') or os.path.join(HERE, 'state')
    c = dict(
        mode=mode,
        workdir=workdir or os.path.join(data_dir, 'small' if small else 'full'),
        years=float(years if years is not None else (1 if small else float(os.getenv('YEARS', '3')))),
        max_rss_mb=float(max_rss_mb if max_rss_mb is not None else os.getenv('MAX_RSS_MB', '1800' if small else '3500')),
        threads=int(threads if threads is not None else os.getenv('NUM_THREADS', '2')),
        coins=list(coins) if coins is not None else (SMALL_COINS if small else None),
        use_rest=bool(use_rest if use_rest is not None else (not small)),
        wf_min_train_days=120 if small else 365, wf_test_days=30 if small else 91,     # small = correctness only
    )
    if end_ms is None:
        now = int(time.time() * 1000)
        # small mode: stop at midnight two days ago so the result is reproducible and needs no REST tail
        end_ms = (now // (24 * HOUR_MS) - 2) * 24 * HOUR_MS if small else now // HOUR_MS * HOUR_MS
    c['end_ms'] = int(end_ms)
    c['grid_start_ms'] = int(end_ms - (c['years'] * 365 + WARMUP_DAYS) * 24 * HOUR_MS) // HOUR_MS * HOUR_MS
    return c


def P(cfg, *a):
    return os.path.join(cfg['workdir'], *a)


def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def _read_json(path):
    with open(path) as f:
        return json.load(f)


def _save_npz(path, **arrs):
    tmp = path + '.tmp.npz'
    np.savez(tmp, **arrs)
    os.replace(tmp, path)


# ---------------------------------------------------------------- pure helpers (unit-tested)
def fill_gaps(a):
    """a: float64 [n,7] sorted bars (t, o, h, l, c, base_vol, quote_vol). Returns (dense array [n,8] with one row per hour
    from the first to the last bar and a 8th column = 1.0 for a SYNTHETIC bar, number of missing hours). A missing hour
    becomes a flat bar at the previous close with zero volume (never invented range or volume); the flag lets the
    pipeline keep such bars out of the rank population and drop every training row whose windows touch one."""
    if len(a) == 0:
        return np.zeros((0, 8)), 0
    t0, t1 = int(a[0, 0]), int(a[-1, 0])
    n = (t1 - t0) // HOUR_MS + 1
    out = np.zeros((n, 8))
    out[:, 0] = t0 + np.arange(n) * HOUR_MS
    pos = ((a[:, 0] - t0) // HOUR_MS).astype(np.int64)
    have = np.zeros(n, bool)
    have[pos] = True
    out[pos, :7] = a[:, :7]
    last_close = np.nan
    for i in range(n):
        if have[i]:
            last_close = out[i, 4]
        else:
            out[i, 1:5] = last_close
            out[i, 7] = 1.0
    return out, int(n - len(a))


def to_frame(a):
    """Cached array -> the DataFrame coin_features() expects. `volume` is the QUOTE volume (roadmap T1.1)."""
    return pd.DataFrame({'time': pd.to_datetime(a[:, 0].astype(np.int64), unit='ms'), 'open': a[:, 1], 'high': a[:, 2],
                         'low': a[:, 3], 'close': a[:, 4], 'volume': a[:, 6], 'quote_volume': a[:, 6]})


def base_feature_names():
    meta = _read_json(os.path.join(HERE, 'models', 'meta.json'))
    return [f for f in meta['features'] if f not in F.XS_FEATURES]


def all_feature_names():
    return base_feature_names() + list(F.XS_FEATURES)


def universe_hash(coins):
    return hashlib.sha256(','.join(sorted(coins)).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- stage A
def _fetch_one(sym, cfg):
    path = P(cfg, 'raw', sym + '.npy')
    if os.path.exists(path):
        return sym, 'cached', None
    a = fd.load_symbol(sym, P(cfg, 'archive'), cfg['grid_start_ms'], cfg['end_ms'], use_rest_tail=cfg['use_rest'])
    a, gaps = fill_gaps(a)
    info = dict(bars=int(len(a)), gaps=gaps)
    if len(a) == 0:
        return sym, 'empty', info
    np.save(path + '.tmp.npy', a, allow_pickle=False)
    os.replace(path + '.tmp.npy', path)
    return sym, 'ok', info


def stage_A(cfg):
    os.makedirs(P(cfg, 'raw'), exist_ok=True)
    os.makedirs(P(cfg, 'archive'), exist_ok=True)
    if cfg['coins'] is not None:
        syms = [c.upper() + 'USDT' for c in cfg['coins']]
    else:
        syms = fd.list_symbols()
    syms = list(dict.fromkeys(['BTCUSDT'] + syms))
    excluded = {}
    types = {}
    try:
        types = fd.fetch_underlying_types()
    except Exception as e:  # noqa: BLE001
        print(f'  underlyingType lookup failed ({type(e).__name__}); classifying nothing', flush=True)
    todo = []
    for s in syms:
        if U.is_stable_symbol(s):
            excluded[s] = 'stablecoin base'
        elif types.get(s, 'COIN') != 'COIN':
            excluded[s] = f'underlyingType {types[s]}'
        else:
            todo.append(s)
    infos = {}
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_fetch_one, s, cfg) for s in todo]
        for k, fu in enumerate(cf.as_completed(futs)):
            sym, st, info = fu.result()
            if st == 'empty':
                excluded[sym] = 'no data in window'
            if info:
                infos[sym] = info
            if k % 10 == 0:
                print(f'  fetched {k + 1}/{len(todo)}', flush=True)
            guard(cfg['max_rss_mb'], 'A')
    # T1.1b: NO whole-window exclusion (bars / median ATR / gap %): eligibility is decided per hour, causally, in stage B.
    coins = [s for s in sorted(todo) if s not in excluded]
    if 'BTCUSDT' not in coins:
        raise RuntimeError('BTCUSDT missing from the universe: cannot build the BTC features')
    H = int((cfg['end_ms'] - cfg['grid_start_ms']) // HOUR_MS)
    _write_json(P(cfg, 'universe.json'), dict(coins=coins, excluded=excluded, grid_start_ms=cfg['grid_start_ms'],
                                              end_ms=cfg['end_ms'], hours=H, hash=universe_hash(coins),
                                              gap_hours={s: v['gaps'] for s, v in infos.items() if v['gaps']}))
    return dict(coins=len(coins), excluded=len(excluded), hours=H)


# ---------------------------------------------------------------- stage B
def _panel_shape(uni):
    return (len(U.XS_COLS) + 1, uni['hours'], len(uni['coins']))


def stage_B(cfg):
    uni = _read_json(P(cfg, 'universe.json'))
    coins, grid0 = uni['coins'], uni['grid_start_ms']
    os.makedirs(P(cfg, 'shards'), exist_ok=True)
    shape = _panel_shape(uni)
    pp = P(cfg, 'panel.f64')
    mode = 'r+' if os.path.exists(pp) and os.path.getsize(pp) == int(np.prod(shape)) * 8 else 'w+'
    panel = np.memmap(pp, dtype=np.float64, mode=mode, shape=shape)
    if mode == 'w+':
        panel[:] = np.nan
    btc_raw = np.load(P(cfg, 'raw', 'BTCUSDT.npy'), allow_pickle=False)
    btc = F.btc_frame(to_frame(btc_raw)[['time', 'close']])
    base_names = base_feature_names()
    ends, done = {}, 0
    for j, s in enumerate(coins):
        marker = P(cfg, 'shards', s + '.done')
        if os.path.exists(marker):
            ends[s] = _read_json(marker)['end_ms']
            continue
        a = np.load(P(cfg, 'raw', s + '.npy'), allow_pickle=False)
        g = to_frame(a)
        X = F.coin_features(g, btc, with_labels=True, SL_ATR=SL_ATR, TP_ATR=TP_ATR[1], MAXB=MAX_HOLD_H)
        hidx = ((a[:, 0] - grid0) // HOUR_MS).astype(np.int64)
        inside = (hidx >= 0) & (hidx < uni['hours'])
        n = len(a)
        filled = a[:, 7] > 0
        v24 = U.vol24(a[:, 6])
        # rank / breadth population at hour h: the coin has >= MIN_AGE_BARS of history by h and the bar is a real one
        # (live would not have a synthetic bar) - nothing about the coin's future decides this.
        pop = inside & U.age_ok(n) & ~filled
        for i, c in enumerate(U.XS_COLS):
            panel[i, hidx[pop], j] = X[c].to_numpy(np.float64)[pop]
        panel[len(U.XS_COLS), hidx[pop], j] = v24[pop]
        valid = ~(np.isnan(X['RL'].to_numpy()) | np.isnan(X['RS'].to_numpy()) | np.isnan(X['ret168'].to_numpy())) & inside
        vh = valid & U.horizon_ok(n)                  # a label cut short by the end of the data (early barrier hit) is not a 'complete' end
        end_ms = int(a[vh, 0].max()) if vh.any() else 0
        atr_ok = np.nan_to_num(U.trailing_median_atrp(a[:, 2], a[:, 3], a[:, 4]), nan=-1.0) >= U.MIN_MEDIAN_ATRP
        base = valid & pop & atr_ok & U.eligible(v24, U.TRAIN_MIN_VOL_USD)
        fwd_ok = U.horizon_ok(n) & ~U.gap_taint(filled)
        keep = base & fwd_ok
        drop_future = int((base & ~fwd_ok).sum())       # rows lost ONLY to the forward gap/horizon filters (reported by stage F)
        _save_npz(P(cfg, 'shards', s + '.npz'), X=X.loc[keep, base_names].to_numpy(np.float32), hidx=hidx[keep].astype(np.int32),
                  RL=X['RL'].to_numpy(np.float32)[keep], RS=X['RS'].to_numpy(np.float32)[keep],
                  V=v24.astype(np.float32)[keep], HL=X['HL'].to_numpy(np.float32)[keep], HS=X['HS'].to_numpy(np.float32)[keep])
        _write_json(marker, dict(end_ms=end_ms, rows=int(keep.sum()), drop_future=drop_future))
        ends[s] = end_ms
        del a, g, X
        done += 1
        if j % 5 == 0:
            panel.flush()
            print(f'  features {j + 1}/{len(coins)} {s}', flush=True)
        guard(cfg['max_rss_mb'], f'B {s}')
    panel.flush()
    uni['data_end_ms'] = max(ends.values())          # train.py: end = D.time.max() (rows with valid labels)
    _write_json(P(cfg, 'universe.json'), uni)
    return dict(coins_built=done, coins=len(coins))


# ---------------------------------------------------------------- stage C
CHUNK_HOURS = 1000


def stage_C(cfg):
    uni = _read_json(P(cfg, 'universe.json'))
    k, H, C = _panel_shape(uni)
    k -= 1
    panel = np.memmap(P(cfg, 'panel.f64'), dtype=np.float64, mode='r', shape=(k + 1, H, C))
    rp = P(cfg, 'ranks.f32')
    mode = 'r+' if os.path.exists(rp) and os.path.getsize(rp) == k * H * C * 4 else 'w+'
    ranks = np.memmap(rp, dtype=np.float32, mode=mode, shape=(k, H, C))
    breadth = np.full(H, np.nan)
    mkt = np.full(H, np.nan)
    for a in range(0, H, CHUNK_HOURS):
        b = min(a + CHUNK_HOURS, H)
        r, br, mk = U.xs_chunk(np.array(panel[:k, a:b, :]), np.array(panel[k, a:b, :]))
        ranks[:, a:b, :] = r.astype(np.float32)
        breadth[a:b], mkt[a:b] = br, mk
        guard(cfg['max_rss_mb'], f'C {a}')
    ranks.flush()
    np.save(P(cfg, 'breadth.npy'), breadth, allow_pickle=False)
    np.save(P(cfg, 'mkt.npy'), mkt, allow_pickle=False)
    return dict(chunks=-(-H // CHUNK_HOURS))


# ---------------------------------------------------------------- stage D
def stage_D(cfg):
    uni = _read_json(P(cfg, 'universe.json'))
    k, H, C = _panel_shape(uni)
    k -= 1
    ranks = np.memmap(P(cfg, 'ranks.f32'), dtype=np.float32, mode='r', shape=(k, H, C))
    breadth = np.load(P(cfg, 'breadth.npy'), allow_pickle=False)
    mkt = np.load(P(cfg, 'mkt.npy'), allow_pickle=False)
    for j, s in enumerate(uni['coins']):
        out = P(cfg, 'shards', s + '.full.npz')
        if os.path.exists(out):
            continue
        z = np.load(P(cfg, 'shards', s + '.npz'), allow_pickle=False)
        hidx = z['hidx'].astype(np.int64)
        xs = np.empty((len(hidx), k + 2), np.float32)
        for i in range(k):
            xs[:, i] = ranks[i, hidx, j]
        xs[:, k] = breadth[hidx]
        xs[:, k + 1] = mkt[hidx]
        _save_npz(out, X=np.concatenate([z['X'], xs], axis=1), hidx=z['hidx'], RL=z['RL'], RS=z['RS'], V=z['V'], HL=z['HL'], HS=z['HS'])
        guard(cfg['max_rss_mb'], f'D {s}')
    return dict(coins=len(uni['coins']))


# ---------------------------------------------------------------- stage E
def window_hours(uni, years):
    """Training window in grid-hour indices: [end - years, end - 48h) like train.py, end = last row with valid labels."""
    end_h = int((uni['data_end_ms'] - uni['grid_start_ms']) // HOUR_MS)
    return end_h - int(years * 365 * 24), end_h - 48


EMBARGO_HOURS = 48          # >= the label horizon (MAX_HOLD_H); T1.2/T1.4 walk-forward MUST use at least this


def purged_train_mask(hidx, test_lo, test_hi, embargo=EMBARGO_HOURS):
    """Walk-forward purge + embargo. hidx: grid-hour index of each candidate TRAIN row; the test fold is [test_lo, test_hi).
    A train row is kept only if its label window [h, h + MAX_HOLD_H] cannot overlap the test fold (h + embargo < test_lo)
    and it does not sit inside `embargo` hours after the fold (h >= test_hi + embargo), where slow state / overlapping
    labels of the test fold could leak back. Training happens on both sides of the fold only when the caller asks for it."""
    h = np.asarray(hidx, dtype=np.int64)
    return (h + max(embargo, MAX_HOLD_H) < test_lo) | (h >= test_hi + max(embargo, MAX_HOLD_H))


def select_rows(hidx, lo, hi, stride=STRIDE):
    """Rows of one coin (sorted by time) inside [lo, hi), every `stride`-th (per-coin positional stride, as train.py)."""
    idx = np.nonzero((hidx >= lo) & (hidx < hi))[0]
    return idx[::stride]


def stage_E(cfg):
    import lightgbm as lgb
    uni = _read_json(P(cfg, 'universe.json'))
    feats = all_feature_names()
    lo, hi = window_hours(uni, cfg['years'])
    picks, total = [], 0
    for s in uni['coins']:
        z = np.load(P(cfg, 'shards', s + '.full.npz'), allow_pickle=False)
        idx = select_rows(z['hidx'].astype(np.int64), lo, hi)
        picks.append((s, idx))
        total += len(idx)
        del z
    est = total * len(feats) * 4 * 3 / 1048576.0           # matrix + LightGBM bins + working copy
    print(f'  train rows {total}, estimated matrix memory ~{est:.0f} MB', flush=True)
    if total == 0:
        raise RuntimeError('no training rows in the window')
    if cfg['max_rss_mb'] and est > cfg['max_rss_mb']:
        raise MemoryGuard(f'estimated {est:.0f} MB > MAX_RSS_MB {cfg["max_rss_mb"]:.0f} before allocating')
    X = np.empty((total, len(feats)), np.float32)
    y = {'L': np.empty(total, np.float32), 'S': np.empty(total, np.float32)}
    n = 0
    for s, idx in picks:
        z = np.load(P(cfg, 'shards', s + '.full.npz'), allow_pickle=False)
        m = len(idx)
        X[n:n + m] = z['X'][idx]
        y['L'][n:n + m] = z['RL'][idx]
        y['S'][n:n + m] = z['RS'][idx]
        n += m
        guard(cfg['max_rss_mb'], f'E load {s}')
    end = pd.Timestamp(uni['data_end_ms'], unit='ms')
    version = f'fut-{end:%Y%m%d}-{cfg["mode"]}'
    out = P(cfg, 'models_fut', version)
    os.makedirs(out, exist_ok=True)
    params = dict(PARAMS, num_threads=cfg['threads'])
    meta = dict(kind='futures', version=version, feature_set='fut1', trained_at=str(end), train_rows=int(total),
                coins=len(uni['coins']), universe_hash=uni['hash'], features=feats, sl_atr=SL_ATR, tp_atr=TP_ATR,
                max_hold_h=MAX_HOLD_H, embargo_hours=EMBARGO_HOURS, min_age_bars=U.MIN_AGE_BARS, quantile=QUANTILE, years=cfg['years'], rounds=ROUNDS, params=params,
                data_window=[str(pd.Timestamp(uni['grid_start_ms'] + lo * HOUR_MS, unit='ms')), str(end)],
                mode=cfg['mode'], note='small mode = correctness only, never a performance claim' if cfg['mode'] == 'small' else '')
    for side in 'LS':
        guard(cfg['max_rss_mb'], f'E train {side}')
        m = lgb.train(params, lgb.Dataset(X, y[side].clip(-2, 2.2)), ROUNDS)
        m.save_model(os.path.join(out, f'model_{side}.txt'))
        meta['thr_' + side] = float(np.quantile(m.predict(X), QUANTILE))
        del m
    _write_json(os.path.join(out, 'meta.json'), meta)
    return dict(version=version, rows=int(total), thr_L=meta['thr_L'], thr_S=meta['thr_S'])


# ---------------------------------------------------------------- stage F (T1.1d walk-forward reproduction)
def load_all_shards(cfg, uni):
    """All train-eligible rows of all coins in memory (float32): the walk-forward needs them for every fold."""
    import lightgbm  # noqa: F401  (fail early, before allocating)
    feats = all_feature_names()
    sizes = []
    for s in uni['coins']:
        z = np.load(P(cfg, 'shards', s + '.full.npz'), allow_pickle=False)
        sizes.append(len(z['hidx']))
        del z
    total = int(sum(sizes))
    est = total * (len(feats) * 4 + 7 * 4 + 8) / 1048576.0 * 1.3
    print(f'  walk-forward rows {total}, estimated resident ~{est:.0f} MB', flush=True)
    if total == 0:
        raise RuntimeError('no rows for the walk-forward')
    if cfg['max_rss_mb'] and est > cfg['max_rss_mb']:
        raise MemoryGuard(f'estimated {est:.0f} MB > MAX_RSS_MB {cfg["max_rss_mb"]:.0f} before allocating')
    D = dict(X=np.empty((total, len(feats)), np.float32), hidx=np.empty(total, np.int64), cid=np.empty(total, np.int32))
    for k in ('RL', 'RS', 'V', 'HL', 'HS'):
        D[k] = np.empty(total, np.float32)
    n = 0
    for j, s in enumerate(uni['coins']):
        z = np.load(P(cfg, 'shards', s + '.full.npz'), allow_pickle=False)
        m = len(z['hidx'])
        D['X'][n:n + m] = z['X']
        D['hidx'][n:n + m] = z['hidx']
        D['cid'][n:n + m] = j
        for k in ('RL', 'RS', 'V', 'HL', 'HS'):
            D[k][n:n + m] = z[k]
        n += m
        guard(cfg['max_rss_mb'], f'F load {s}')
    return D


def run_walk_forward(D, folds, lo_h, params, rounds, stride=STRIDE, quantile=QUANTILE, guard_fn=None, log=print):
    """Fits L and S per fold on the purged past and returns the signals of every test row.
    D rows are grouped by coin in time order."""
    import lightgbm as lgb
    import wf_futures as W
    out = {k: [] for k in ('h', 'cid', 'side', 'R', 'hold', 'vol', 'score')}
    info = []
    for fi, (t_lo, t_hi) in enumerate(folds):
        tr = np.nonzero((D['hidx'] >= lo_h) & purged_train_mask(D['hidx'], t_lo, t_hi) & (D['hidx'] < t_lo))[0]
        tr = tr[W.per_coin_stride(D['cid'][tr], stride)]
        te = np.nonzero((D['hidx'] >= t_lo) & (D['hidx'] < t_hi))[0]
        if len(tr) == 0 or len(te) == 0:
            continue
        preds, thr = {}, {}
        for side, ycol in (('L', 'RL'), ('S', 'RS')):
            if guard_fn:
                guard_fn(f'F fold {fi} {side}')
            m = lgb.train(params, lgb.Dataset(D['X'][tr], D[ycol][tr].clip(-2, 2.2)), rounds)
            thr[side] = float(np.quantile(m.predict(D['X'][tr]), quantile))     # TRAIN predictions only
            preds[side] = m.predict(D['X'][te])
            del m
        side_arr, score = W.pick_signals(preds['L'], preds['S'], thr['L'], thr['S'])
        sel = side_arr != 0
        idx = te[sel]
        sd = side_arr[sel].astype(np.int64)
        out['h'].append(D['hidx'][idx])
        out['cid'].append(D['cid'][idx])
        out['side'].append(sd)
        out['R'].append(np.where(sd == 1, D['RL'][idx], D['RS'][idx]).astype(np.float64))
        out['hold'].append(np.where(sd == 1, D['HL'][idx], D['HS'][idx]).astype(np.int64))
        out['vol'].append(D['V'][idx].astype(np.float64))
        out['score'].append(score[sel])
        info.append(dict(fold=fi, test=[int(t_lo), int(t_hi)], train_rows=int(len(tr)), test_rows=int(len(te)),
                         signals=int(sel.sum()), thr_L=thr['L'], thr_S=thr['S']))
        log(f'  fold {fi + 1}/{len(folds)} train {len(tr)} test {len(te)} signals {int(sel.sum())} '
            f'thr L {thr["L"]:.3f} S {thr["S"]:.3f}')
    cat = {k: (np.concatenate(v) if v else np.zeros(0)) for k, v in out.items()}
    for i in info:
        i['signal_rate'] = round(i['signals'] / i['test_rows'], 4) if i['test_rows'] else 0.0
    return cat, info


def stage_F(cfg):
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w))
    del D
    kept = dropped = 0
    for s_ in uni['coins']:
        mk = _read_json(P(cfg, 'shards', s_ + '.done'))
        kept += int(mk.get('rows', 0))
        dropped += int(mk.get('drop_future', 0))
    span_h = folds[-1][1] - folds[0][0]
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)

    def ts(h):
        return str(pd.Timestamp(uni['grid_start_ms'] + int(h) * HOUR_MS, unit='ms'))[:10]
    meta = dict(mode=cfg['mode'], n_folds=len(folds), test_from=ts(folds[0][0]), test_to=ts(folds[-1][1]),
                test_days=cfg['wf_test_days'], min_train_days=cfg['wf_min_train_days'], drift_folds=W.drift_folds(info),
                rows_kept=kept, rows_dropped_future=dropped)
    text = W.format_report(res, meta)
    print(text, flush=True)
    with open(P(cfg, 'wf_report.txt'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    _write_json(P(cfg, 'wf_folds.json'), info)
    ok, _ = W.reproduction_verdict(res)
    return dict(folds=len(folds), signals=int(len(tr['h'])), reproduced=bool(ok))


STAGE_FUNCS = {'A': stage_A, 'B': stage_B, 'C': stage_C, 'D': stage_D, 'E': stage_E, 'F': stage_F}


# ---------------------------------------------------------------- driver
def run_stage(letter, cfg):
    """Runs INSIDE the stage subprocess. Writes stage_<X>.json with seconds and peak RSS."""
    t0 = time.time()
    rec = dict(stage=letter, name=STAGE_NAMES[letter], ok=False)
    code = 0
    try:
        rec['result'] = STAGE_FUNCS[letter](cfg)
        rec['ok'] = True
    except MemoryGuard as e:
        rec['error'] = str(e)
        code = EXIT_MEMORY
    except Exception as e:  # noqa: BLE001
        rec['error'] = f'{type(e).__name__}: {e}'
        code = 1
    cur, peak = mem_mb()
    rec.update(seconds=round(time.time() - t0, 1), peak_rss_mb=round(peak, 0) if peak else None)
    _write_json(P(cfg, f'stage_{letter}.json'), rec)
    return code


def reset_if_grid_changed(cfg):
    """Review finding: raw/ and the per-coin .done markers must never be reused under a different grid/window/coin list
    (a finished coin would keep a NaN panel plane, or its column index would shift). The monthly archive cache is kept."""
    sig = dict(schema=3, grid_start_ms=cfg['grid_start_ms'], end_ms=cfg['end_ms'], years=cfg['years'], coins=cfg.get('coins'))
    path = P(cfg, 'run_sig.json')
    if os.path.exists(path) and _read_json(path) != json.loads(json.dumps(sig)):
        print('  window/coin list changed since the last run: discarding raw/shards/panel (archive cache kept)', flush=True)
        for d in os.listdir(cfg['workdir']):
            full = os.path.join(cfg['workdir'], d)
            if d == 'archive' or d == 'cfg.json':
                continue
            shutil.rmtree(full, ignore_errors=True) if os.path.isdir(full) else os.remove(full)
    os.makedirs(cfg['workdir'], exist_ok=True)
    _write_json(path, sig)


def run_all(cfg, first='A', last='F', env=None):
    os.makedirs(cfg['workdir'], exist_ok=True)
    reset_if_grid_changed(cfg)
    cfg_path = P(cfg, 'cfg.json')
    _write_json(cfg_path, cfg)
    letters = [s for s in STAGES if first <= s <= last]
    for s in letters:
        print(f'== stage {s} ({STAGE_NAMES[s]})', flush=True)
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', s, '--cfg', cfg_path], env=env)
        if r.returncode != 0:
            print(f'stage {s} FAILED (exit {r.returncode}); fix and rerun - finished units are kept', flush=True)
            return r.returncode
    print(summary_table(cfg), flush=True)
    return 0


def summary_table(cfg):
    rows = ['stage      seconds  peak RSS MB  result']
    for s in STAGES:
        p = P(cfg, f'stage_{s}.json')
        if os.path.exists(p):
            r = _read_json(p)
            rows.append(f'{s} {r["name"]:<9} {r["seconds"]:>7}  {str(r["peak_rss_mb"]):>11}  {r.get("result", r.get("error"))}')
    return '\n'.join(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--small', action='store_true')
    ap.add_argument('--mode', choices=['small', 'full'])
    ap.add_argument('--stage', choices=STAGES)
    ap.add_argument('--cfg')
    ap.add_argument('--from', dest='first', default='A')
    ap.add_argument('--to', dest='last', default='F')
    ap.add_argument('--workdir')
    a = ap.parse_args(argv)
    check_env()
    if a.stage:
        return run_stage(a.stage, _read_json(a.cfg))
    mode = 'small' if a.small else (a.mode or os.getenv('JOB_MODE', ''))
    if mode not in ('small', 'full'):
        raise SystemExit('give --small or --mode full')
    if mode == 'full' and os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    return run_all(make_cfg(mode, workdir=a.workdir), a.first, a.last)


if __name__ == '__main__':
    sys.exit(main())
