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
import traceback
import warnings

import numpy as np
import pandas as pd

import features as F
import futures_data as fd
import universe as U

HERE = os.path.dirname(os.path.abspath(__file__))
HOUR_MS = fd.HOUR_MS
WARMUP_DAYS = 90
RESEARCH_AUTH_VAR = 'RESEARCH_TG_' + 'TOKEN'        # the JOB's own research bot (never the live bot's TELEGRAM_BOT_* variables)
EXIT_MEMORY = 3                                  # clean abort by the memory guard (state stays resumable)
FORBIDDEN_ENV = ('BINANCE_API_KEY', 'BINANCE_API_SECRET', 'BINANCE_TESTNET_API_KEY', 'BINANCE_TESTNET_API_SECRET',
                 'BINANCE_LIVE_TRADE_API_KEY', 'BINANCE_LIVE_TRADE_API_SECRET', 'TELEGRAM_BOT_TOKEN', 'HEALTHCHECK_URL', 'WATCHDOG_URL',
                 'BACKUP_CHAT_ID', 'RESTORE_VIA_TELEGRAM')
STAGES = ('A', 'B', 'C', 'D', 'E', 'F')
STAGE_NAMES = {'A': 'fetch', 'B': 'features', 'C': 'cross', 'D': 'assemble', 'E': 'train', 'F': 'walkfwd', 'G': 'exits', 'H': 'slmgmt', 'I': 'macro', 'J': 'sigdump', 'K': 'conc', 'L': 'rel', 'M': 'attr'}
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
        wf_policies=[p.strip() for p in os.getenv('WF_POLICIES', 'train_q95,calib30').split(',') if p.strip()], calib_days=30,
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


_CUR = {'cfg': None, 'letter': None}


def note_unit(name):
    """Record the unit (coin / chunk / fold) the stage subprocess is working on, in stage_<X>.last, so the parent can say what
    was being processed when the child died (even on a hard kill: the file is written BEFORE the unit starts)."""
    if _CUR['cfg'] is None:
        return
    try:
        with open(P(_CUR['cfg'], f"stage_{_CUR['letter']}.last"), 'w') as f:
            f.write(str(name))
    except OSError:
        pass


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
fill_gaps = U.fill_gaps          # T1.3: moved to universe.py (shared with the live futures feed)
to_frame = U.to_frame


def base_feature_names():
    meta = _read_json(os.path.join(HERE, 'models', 'meta.json'))
    return [f for f in meta['features'] if f not in F.XS_FEATURES]


def all_feature_names():
    return base_feature_names() + list(F.XS_FEATURES)


def universe_hash(coins):
    return hashlib.sha256(','.join(sorted(coins)).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- universe change => downstream state is stale
BUILD_HASH = 'build_hash.json'


def _purge_downstream(cfg, keep_shards=False):
    wd = cfg['workdir']
    removed = 0
    for sub in ([] if keep_shards else ['shards']):
        if os.path.isdir(P(cfg, sub)):
            shutil.rmtree(P(cfg, sub), ignore_errors=True)
            removed += 1
    for f in ('panel.f64', 'ranks.f32', 'breadth.npy', 'mkt.npy', 'wf_report.txt', 'wf_folds.json'):
        if os.path.exists(os.path.join(wd, f)):
            os.remove(os.path.join(wd, f))
            removed += 1
    shutil.rmtree(P(cfg, 'models_fut'), ignore_errors=True)
    for st in 'BCDEF':
        pth = P(cfg, f'stage_{st}.json')
        if os.path.exists(pth):
            os.remove(pth)
    return removed


def invalidate_if_universe_changed(cfg, new_hash):
    """The panel's column j, every shard and every cross-sectional rank belong to ONE universe (coin list). If the list changed
    since the last build (e.g. non-crypto symbols are now excluded) all of that is stale: shards/panel/ranks/models are discarded
    here (raw/ and the archive cache are kept: they are per coin and independent of the universe). A build without a recorded
    hash (made by older code) that has shards is discarded too."""
    path = P(cfg, BUILD_HASH)
    prev = _read_json(path).get('hash') if os.path.exists(path) else None
    has_state = os.path.isdir(P(cfg, 'shards')) and bool(os.listdir(P(cfg, 'shards')))
    if (prev is not None and prev != new_hash) or (prev is None and has_state):
        print(f'  universe changed since the last build ({prev} -> {new_hash}): discarding shards/panel/ranks/models '
              f'(raw + archive cache kept)', flush=True)
        _purge_downstream(cfg)
    _write_json(path, dict(hash=new_hash))


# ---------------------------------------------------------------- stage A
def _fetch_one(sym, cfg):
    path = P(cfg, 'raw', sym + '.npy')
    if os.path.exists(path):
        return sym, 'cached', None
    note_unit(sym)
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
    for attempt in range(3):
        try:
            types = fd.fetch_underlying_types()
            break
        except Exception as e:  # noqa: BLE001
            print(f'  underlyingType lookup failed ({type(e).__name__}: {e}) attempt {attempt + 1}/3', flush=True)
            time.sleep(2 * (attempt + 1))
    if not types and cfg['coins'] is None:
        # full mode: classifying nothing would let every stock/ETF/commodity perp into the universe (it did once): refuse.
        raise RuntimeError('exchangeInfo underlyingType lookup failed 3 times; refusing to build an unclassified universe')
    todo = []
    for s in syms:
        why = U.classify_symbol(s, types)
        if why:
            excluded[s] = why
        else:
            todo.append(s)
    unclassified = sorted(s for s in todo if s not in types)       # delisted (or lookup-less small mode): kept, reported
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
    uh = universe_hash(coins)
    invalidate_if_universe_changed(cfg, uh)
    _write_json(P(cfg, 'universe.json'), dict(coins=coins, excluded=excluded, grid_start_ms=cfg['grid_start_ms'],
                                              end_ms=cfg['end_ms'], hours=H, hash=uh, unclassified=unclassified,
                                              gap_hours={s: v['gaps'] for s, v in infos.items() if v['gaps']}))
    by_reason = {}
    for sym, why in sorted(excluded.items()):
        by_reason.setdefault(why, []).append(sym)
    print(f'  universe: {len(coins)} coins kept, {len(excluded)} excluded', flush=True)
    for why, ls in sorted(by_reason.items()):
        print(f'    excluded [{why}] {len(ls)}: {" ".join(ls)}', flush=True)
    print(f'  kept but not in exchangeInfo (delisted, unclassifiable) {len(unclassified)}: {" ".join(unclassified)}', flush=True)
    return dict(coins=len(coins), excluded=len(excluded), hours=H,
                excluded_by_reason={k: len(v) for k, v in sorted(by_reason.items())}, unclassified=len(unclassified))


# ---------------------------------------------------------------- stage B
def _panel_shape(uni):
    return (len(U.XS_COLS) + 1, uni['hours'], len(uni['coins']))


def _empty_shard(cfg, s, nbase):
    z = lambda dt: np.empty(0, dt)  # noqa: E731
    _save_npz(P(cfg, 'shards', s + '.npz'), X=np.empty((0, nbase), np.float32), hidx=z(np.int32), RL=z(np.float32),
              RS=z(np.float32), V=z(np.float32), HL=z(np.float32), HS=z(np.float32))


def _build_coin(cfg, uni, panel, btc, base_names, j, s):
    """Features + panel planes + shard for ONE coin. Returns the .done marker dict."""
    grid0 = uni['grid_start_ms']
    a = np.load(P(cfg, 'raw', s + '.npy'), allow_pickle=False)
    n = len(a)
    if n < U.MIN_FEATURE_BARS:
        # coin_features cannot run on < 168 bars (7-day rolling windows: ValueError) - a perp listed a few days ago. Such a coin
        # has no valid row anyway (ret168 NaN) and < MIN_AGE_BARS so it is never in the rank population: empty shard, panel NaN.
        panel[:, :, j] = np.nan
        _empty_shard(cfg, s, len(base_names))
        return dict(end_ms=0, rows=0, drop_future=0, skipped_short=n)
    cf = U.coin_frame(a, btc, with_labels=True, SL_ATR=SL_ATR, TP_ATR=TP_ATR[1], MAXB=MAX_HOLD_H)
    X, filled, v24, pop_age = cf['X'], cf['filled'], cf['v24'], cf['pop']
    hidx = ((a[:, 0] - grid0) // HOUR_MS).astype(np.int64)
    inside = (hidx >= 0) & (hidx < uni['hours'])
    # rank / breadth population at hour h: the coin has >= MIN_AGE_BARS of history by h and the bar is a real one
    # (live would not have a synthetic bar) - nothing about the coin's future decides this (U.coin_frame).
    pop = inside & pop_age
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
    return dict(end_ms=end_ms, rows=int(keep.sum()), drop_future=drop_future)


def _marker_done(path):
    """A coin is finished iff its marker exists and does not record a failure (failed coins are retried on every rerun)."""
    if not os.path.exists(path):
        return None
    m = _read_json(path)
    return None if m.get('failed') else m


def stage_B(cfg):
    uni = _read_json(P(cfg, 'universe.json'))
    invalidate_if_universe_changed(cfg, uni['hash'])
    coins = uni['coins']
    os.makedirs(P(cfg, 'shards'), exist_ok=True)
    pending = [s for s in coins if _marker_done(P(cfg, 'shards', s + '.done')) is None]
    if pending:
        # any rebuilt coin changes the panel, hence every cross-sectional rank, hence every assembled shard: drop the stale
        # downstream products NOW (before building), so a crash half-way can never leave an old .full.npz next to a new shard.
        for f in os.listdir(P(cfg, 'shards')):
            if f.endswith('.full.npz'):
                os.remove(P(cfg, 'shards', f))
        for f in ('ranks.f32', 'breadth.npy', 'mkt.npy', 'wf_report.txt', 'wf_folds.json'):
            if os.path.exists(P(cfg, f)):
                os.remove(P(cfg, f))
        for st in 'CDEF':
            if os.path.exists(P(cfg, f'stage_{st}.json')):
                os.remove(P(cfg, f'stage_{st}.json'))
        shutil.rmtree(P(cfg, 'models_fut'), ignore_errors=True)
    shape = _panel_shape(uni)
    pp = P(cfg, 'panel.f64')
    mode = 'r+' if os.path.exists(pp) and os.path.getsize(pp) == int(np.prod(shape)) * 8 else 'w+'
    panel = np.memmap(pp, dtype=np.float64, mode=mode, shape=shape)
    if mode == 'w+':
        panel[:] = np.nan
    btc_raw = np.load(P(cfg, 'raw', 'BTCUSDT.npy'), allow_pickle=False)
    btc = U.btc_features(btc_raw)
    base_names = base_feature_names()
    ends, done, failed, short = {}, 0, {}, {}
    for j, s in enumerate(coins):
        marker = P(cfg, 'shards', s + '.done')
        m = _marker_done(marker)
        if m is not None:
            ends[s] = m['end_ms']
            continue
        note_unit(s)
        try:
            m = _build_coin(cfg, uni, panel, btc, base_names, j, s)
        except (MemoryGuard, MemoryError):
            raise
        except Exception as e:  # noqa: BLE001
            # one bad coin must not kill the stage: log the full traceback to STDOUT (Railway keeps it), skip the coin (empty
            # shard, NaN panel plane), count it in the report. BTC is the reference of every feature: that one is fatal.
            err = f'{type(e).__name__}: {e}'
            print(f'  COIN FAILED {s} ({j + 1}/{len(coins)}): {err}\n{traceback.format_exc()}', flush=True)
            if s == 'BTCUSDT':
                raise
            panel[:, :, j] = np.nan
            _empty_shard(cfg, s, len(base_names))
            m = dict(end_ms=0, rows=0, drop_future=0, failed=err)
            failed[s] = err
        if m.get('skipped_short') is not None:
            short[s] = m['skipped_short']
        _write_json(marker, m)
        ends[s] = m['end_ms']
        done += 1
        if j % 5 == 0:
            panel.flush()
            print(f'  features {j + 1}/{len(coins)} {s}', flush=True)
        guard(cfg['max_rss_mb'], f'B {s}')
    panel.flush()
    uni['data_end_ms'] = max(ends.values())          # train.py: end = D.time.max() (rows with valid labels)
    _write_json(P(cfg, 'universe.json'), uni)
    all_failed = {s: _read_json(P(cfg, 'shards', s + '.done')).get('failed') for s in coins}
    all_failed = {s: e for s, e in all_failed.items() if e}
    print(f'  stage B: built {done} coins this run, {len(short)} too short for features (<{U.MIN_FEATURE_BARS} bars: '
          f'{" ".join(f"{k}={v}" for k, v in sorted(short.items()))}), {len(all_failed)} FAILED '
          f'({" ".join(sorted(all_failed))})', flush=True)
    limit = max(10, int(0.02 * len(coins)))
    if len(all_failed) > limit:
        raise RuntimeError(f'{len(all_failed)} coins failed (> {limit}): systematic bug, not a bad coin - see the tracebacks above; '
                           f'first: {sorted(all_failed.items())[:3]}')
    return dict(coins_built=done, coins=len(coins), skipped_short=len(short), failed=len(all_failed), failed_coins=all_failed)


# ---------------------------------------------------------------- stage C
CHUNK_HOURS = 1000


def require_stage_b_complete(cfg, uni):
    miss = [c for c in uni['coins'] if _marker_done(P(cfg, 'shards', c + '.done')) is None and not (
        os.path.exists(P(cfg, 'shards', c + '.done')))]
    if miss:
        raise RuntimeError(f'stage B is incomplete ({len(miss)} coins without a marker, first {miss[:3]}): run stage B first')


def stage_C(cfg):
    uni = _read_json(P(cfg, 'universe.json'))
    require_stage_b_complete(cfg, uni)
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
        note_unit(f'hours {a}-{b}')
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
    require_stage_b_complete(cfg, uni)
    k, H, C = _panel_shape(uni)
    k -= 1
    ranks = np.memmap(P(cfg, 'ranks.f32'), dtype=np.float32, mode='r', shape=(k, H, C))
    breadth = np.load(P(cfg, 'breadth.npy'), allow_pickle=False)
    mkt = np.load(P(cfg, 'mkt.npy'), allow_pickle=False)
    for j, s in enumerate(uni['coins']):
        out = P(cfg, 'shards', s + '.full.npz')
        if os.path.exists(out):
            continue
        note_unit(s)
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


EMBARGO_HOURS = U.EMBARGO_HOURS      # T1.2: the purge/embargo rule lives in universe.py (shared by training, walk-forward and the registry)
purged_train_mask = U.purged_train_mask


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
    meta = dict(kind='futures', version=version, feature_set=U.FUT_FEATURE_SET, trained_at=str(end), train_rows=int(total),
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


THR_POLICIES = ('train_q95', 'calib30')
PREDICT_CHUNK = 100_000


def _predict_rows(model, X, idx, chunk=PREDICT_CHUNK):
    """model.predict on X[idx] in chunks (a 30-day slice of every coin is ~0.5 M rows: never copy it in one piece)."""
    return np.concatenate([model.predict(X[idx[i:i + chunk]]) for i in range(0, len(idx), chunk)]) if len(idx) else np.zeros(0)


def run_walk_forward(D, folds, lo_h, params, rounds, stride=STRIDE, quantile=QUANTILE, guard_fn=None, log=print,
                     thr_policy='train_q95', calib_days=30, keep=None, gain=None, y_clip=(-2, 2.2), seeds=None, feat_idx=None, abs_score=False, s_gate=None):
    """Fits L and S per fold on the purged past and returns the signals of every test row.
    D rows are grouped by coin in time order.
    thr_policy 'train_q95' (T1.1d, unchanged): thr = quantile of the fitted model's predictions on its own TRAIN rows.
    thr_policy 'calib30' (T1.2): the model trains on rows whose 48 h label window ends before the calibration slice (the
    `calib_days` before the test fold) and thr = quantile of its predictions on that slice - out of sample for the model, no
    labels used there - so a shift of the prediction distribution between training and the test period is already in thr.
    Research options (P-series, report only; all off = the original code path, line for line):
      seeds    list of seeds: one model per seed and side, the prediction = their MEAN (train, calibration and test rows alike);
      feat_idx column indices of D['X'] to train / predict on (an ablation);
      abs_score adds 'score_abs' = the ABSOLUTE margin p - thr of the chosen side (the live bot's ranking score) next to 'score';
      s_gate   (S1, report only; train_q95 only) a dict that receives, per fold index, q95 of |(p_L - thr_L) - (p_S - thr_S)| over the fold's TRAIN rows (no test row, no label); nothing else changes."""
    import lightgbm as lgb
    import wf_futures as W
    if thr_policy not in THR_POLICIES:
        raise ValueError(f'unknown threshold policy {thr_policy!r} (use one of {THR_POLICIES})')
    calib_h = int(calib_days * 24)
    research = seeds is not None or feat_idx is not None
    cols = None if feat_idx is None else np.asarray(feat_idx, dtype=np.int64)

    def x_of(rows):
        return D['X'][rows] if cols is None else D['X'][np.ix_(rows, cols)]
    out = {k: [] for k in ('h', 'cid', 'side', 'R', 'hold', 'vol', 'score') + (('score_abs',) if abs_score else ())}
    info = []
    for fi, (t_lo, t_hi) in enumerate(folds):
        if thr_policy == 'calib30':
            tr = np.nonzero((D['hidx'] >= lo_h) & U.calib_train_mask(D['hidx'], t_lo, calib_h))[0]
            ca = np.nonzero(U.calib_slice_mask(D['hidx'], t_lo, calib_h))[0]
        else:
            tr = np.nonzero((D['hidx'] >= lo_h) & purged_train_mask(D['hidx'], t_lo, t_hi) & (D['hidx'] < t_lo))[0]
            ca = np.zeros(0, np.int64)
        tr = tr[W.per_coin_stride(D['cid'][tr], stride)]
        te = np.nonzero((D['hidx'] >= t_lo) & (D['hidx'] < t_hi))[0]
        if len(tr) == 0 or len(te) == 0 or (thr_policy == 'calib30' and len(ca) == 0):
            continue
        preds, thr = {}, {}
        ptr_all = {}
        if research:                                          # P-series (report only): seed-bagged and / or column-subset fit; never the default path
            Xtr = x_of(tr)
            for side, ycol in (('L', 'RL'), ('S', 'RS')):
                if guard_fn:
                    guard_fn(f'F fold {fi} {side}')
                y = D[ycol][tr].clip(*y_clip)
                models = [lgb.train(params if s is None else dict(params, seed=int(s)), lgb.Dataset(Xtr, y), rounds) for s in (seeds or [None])]
                if thr_policy == 'calib30':
                    pc = np.mean([np.concatenate([m.predict(x_of(ca[i:i + PREDICT_CHUNK])) for i in range(0, len(ca), PREDICT_CHUNK)]) for m in models], axis=0)
                    thr[side] = float(np.quantile(pc, quantile))
                else:
                    ptr = np.mean([m.predict(Xtr) for m in models], axis=0)
                    thr[side] = float(np.quantile(ptr, quantile))     # TRAIN predictions only (the mean of the models)
                    if s_gate is not None:
                        ptr_all[side] = ptr
                Xte = x_of(te)
                preds[side] = np.mean([m.predict(Xte) for m in models], axis=0)
                del Xte
                if gain is not None:
                    g = np.sum([np.asarray(m.feature_importance(importance_type='gain'), dtype=np.float64) for m in models], axis=0)
                    gain[side] = g if gain.get(side) is None else gain[side] + g
                del models
            del Xtr
        for side, ycol in ((('L', 'RL'), ('S', 'RS')) if not research else ()):
            if guard_fn:
                guard_fn(f'F fold {fi} {side}')
            m = lgb.train(params, lgb.Dataset(D['X'][tr], D[ycol][tr].clip(*y_clip)), rounds)   # y_clip default = today's (-2, 2.2); only S0L's A1 passes another cap
            if thr_policy == 'calib30':
                thr[side] = float(np.quantile(_predict_rows(m, D['X'], ca), quantile))   # the calibration slice only (no test row, no label)
            else:
                ptr = m.predict(D['X'][tr])
                thr[side] = float(np.quantile(ptr, quantile))     # TRAIN predictions only
                if s_gate is not None:
                    ptr_all[side] = ptr
            preds[side] = m.predict(D['X'][te])
            if gain is not None:                              # report only (S0L): the gain importance summed over folds per side; the model and the signals are unchanged
                g = np.asarray(m.feature_importance(importance_type='gain'), dtype=np.float64)
                gain[side] = g if gain.get(side) is None else gain[side] + g
            del m
        if s_gate is not None and len(ptr_all) == 2:          # S1 (report only): the fold's train-row quantile of |s|, never a test row
            s_gate[fi] = float(np.quantile(np.abs((ptr_all['L'] - thr['L']) - (ptr_all['S'] - thr['S'])), quantile))
        if keep is not None:                                  # T2.0 research: the fold's per-row predictions/thresholds (read-only copy, the signals below are unchanged)
            keep['pL'][te], keep['pS'][te], keep['thrL'][te], keep['thrS'][te] = preds['L'], preds['S'], thr['L'], thr['S']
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
        if abs_score:                                         # the live bot's ranking score (bot.py X['edge'] = p - thr): research only, the signals are unchanged
            out['score_abs'].append(np.where(sd == 1, preds['L'][sel] - thr['L'], preds['S'][sel] - thr['S']).astype(np.float64))
        info.append(dict(fold=fi, test=[int(t_lo), int(t_hi)], train_rows=int(len(tr)), test_rows=int(len(te)),
                         signals=int(sel.sum()), thr_L=thr['L'], thr_S=thr['S'], thr_policy=thr_policy, calib_rows=int(len(ca))))
        log(f'  fold {fi + 1}/{len(folds)} train {len(tr)} test {len(te)} signals {int(sel.sum())} '
            f'thr L {thr["L"]:.3f} S {thr["S"]:.3f}')
    cat = {k: (np.concatenate(v) if v else np.zeros(0)) for k, v in out.items()}
    for i in info:
        i['signal_rate'] = round(i['signals'] / i['test_rows'], 4) if i['test_rows'] else 0.0
    return cat, info


def universe_line(cfg, uni):
    by = {}
    for sym, why in uni.get('excluded', {}).items():
        by[why] = by.get(why, 0) + 1
    failed = [c for c in uni['coins'] if _read_json(P(cfg, 'shards', c + '.done')).get('failed')]
    return (f'UNIVERSE: {len(uni["coins"])} coins in the build; excluded {len(uni.get("excluded", {}))} '
            f'({", ".join(f"{k}: {v}" for k, v in sorted(by.items())) or "none"}); '
            f'{len(uni.get("unclassified", []))} delisted/unclassified kept; {len(failed)} coin(s) FAILED in stage B and were skipped'
            f'{": " + " ".join(failed) if failed else ""}')


def _wf_files(policy):
    """train_q95 keeps the T1.1d file names; every other policy gets its own pair (a second policy never overwrites the first)."""
    return ('wf_report.txt', 'wf_folds.json') if policy == 'train_q95' else (f'wf_report_{policy}.txt', f'wf_folds_{policy}.json')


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
    policies = [p for p in cfg.get('wf_policies', ['train_q95']) if p in THR_POLICIES] or ['train_q95']
    kept = dropped = 0
    for s_ in uni['coins']:
        mk = _read_json(P(cfg, 'shards', s_ + '.done'))
        kept += int(mk.get('rows', 0))
        dropped += int(mk.get('drop_future', 0))
    span_h = folds[-1][1] - folds[0][0]

    def ts(h):
        return str(pd.Timestamp(uni['grid_start_ms'] + int(h) * HOUR_MS, unit='ms'))[:10]
    results, infos, summary = {}, {}, {}
    for policy in policies:
        print(f'== walk-forward threshold policy: {policy}', flush=True)
        tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w),
                                    thr_policy=policy, calib_days=cfg.get('calib_days', 30))
        res = W.evaluate(tr, uni['grid_start_ms'], span_h)
        meta = dict(mode=cfg['mode'], n_folds=len(folds), test_from=ts(folds[0][0]), test_to=ts(folds[-1][1]),
                    test_days=cfg['wf_test_days'], min_train_days=cfg['wf_min_train_days'], drift_folds=W.drift_folds(info),
                    rows_kept=kept, rows_dropped_future=dropped, thr_policy=policy, calib_days=cfg.get('calib_days', 30))
        text = W.format_report(res, meta) + '\n' + universe_line(cfg, uni)
        print(text, flush=True)
        rep, fol = _wf_files(policy)
        with open(P(cfg, rep), 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        _write_json(P(cfg, fol), info)
        results[policy], infos[policy] = res, info
        ok, _ = W.reproduction_verdict(res)
        summary[policy] = dict(signals=int(len(tr['h'])), reproduced=bool(ok))
        del tr
    del D
    out = dict(folds=len(folds), policies=policies, **{k: v for k, v in summary.get(policies[0], {}).items()})
    if 'calib30' in results:
        lines = []
        if 'train_q95' in results:
            lines.append(W.control_line(results['train_q95']))
            lines.append(W.policy_comparison(results['train_q95'], infos['train_q95'], results['calib30'], infos['calib30']))
        ok30, vline = W.calib30_verdict(results['calib30'], infos['calib30'])
        lines.append(vline)
        text = '\n'.join(lines)
        print(text, flush=True)
        with open(P(cfg, 'wf_calib30_verdict.txt'), 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        out['calib30_adopt'] = bool(ok30)
    return out


def stage_G(cfg):
    """T2.0 / T2.1 exit-rules research (pre-registered in PROGRESS.md, frozen 2026-11-17). Runs on the FINISHED build of the workdir (raw/, shards/, universe.json):
    the T1.1d walk-forward unchanged (train_q95) with the per-row predictions kept, integrity checks, then exit_research.run_study. Research only."""
    import exit_research as XR
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    total = len(D['hidx'])
    extra_mb = total * 32 / 1048576.0 * 1.3                  # the 4 float64 `keep` arrays, on top of load_all_shards' own estimate
    if cfg['max_rss_mb']:
        cur, _peak = mem_mb()
        if cur and cur + extra_mb > cfg['max_rss_mb']:
            raise MemoryGuard(f'G: {cur:.0f} MB resident + {extra_mb:.0f} MB for the kept predictions > MAX_RSS_MB {cfg["max_rss_mb"]:.0f}')
    keep = {k: np.full(total, np.nan, np.float64) for k in ('pL', 'pS', 'thrL', 'thrS')}          # float64: a1 compares p >= thr exactly like pick_signals
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95', keep=keep)
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), the rules were not run')
    del D['X']                                             # the feature matrix is no longer needed; the study reads only prices and the kept predictions
    rows = dict(hidx=D['hidx'], cid=D['cid'], **keep)
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    m = tr['vol'] >= W.TIERS[0]
    sig = {k: tr[k][m] for k in ('h', 'cid', 'side', 'score', 'vol')}
    same = np.array_equal(XR.portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score'], sig['side']), W.simulate_portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score']))
    line2b = f"INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the {int(m.sum())} tier signals with the label holds -> {'OK' if same else 'FAILED'}"
    print(line2b, flush=True)
    if not same:
        raise RuntimeError('integrity check 2b failed: the study portfolio differs from the walk-forward portfolio - STOP (NEEDS DECISION)')
    ok1, n1, share, worst, skipped = XR.label_integrity(sig['h'], sig['cid'], sig['side'], tr['R'][m], coin_loader, uni['grid_start_ms'])
    line1 = (f"INTEGRITY 1 (label plan): {n1} signals re-simulated ({skipped} skipped: data end / no ATR / no file), {share * 100:.2f} % identical (<= 1e-4 R), "
             f"worst |diff| {worst:.4f} R -> {'OK' if ok1 else 'FAILED'}")
    print(line1, flush=True)
    if not ok1:
        raise RuntimeError('integrity check 1 failed: the simulator does not reproduce the walk-forward labels - STOP (NEEDS DECISION)')
    btc = coin_loader(coins.index('BTCUSDT'))
    out, text = XR.run_study(sig, rows, coin_loader, btc, uni['grid_start_ms'], span_h, log=lambda *a: print(*a, flush=True),
                             guard_fn=lambda w: guard(cfg['max_rss_mb'], w))
    text = '\n'.join([line2, line2b, line1, text])
    print(text, flush=True)
    with open(P(cfg, 'exits_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'exits_report.txt.tmp'), P(cfg, 'exits_report.txt'))
    _write_json(P(cfg, 'exits_results.json'), json.loads(json.dumps(out, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    return dict(signals=int(len(sig['h'])), stop=bool(out.get('stop')), report=P(cfg, 'exits_report.txt'))


def stage_H(cfg):
    """B1 SL-management research (pre-registered in research/PREREG_B1_SL_MANAGEMENT.md, frozen 2026-11-18). Runs on the FINISHED build of the workdir: the T1.1d walk-forward
    unchanged (train_q95; no per-row predictions are needed), the T2.1 integrity gates 1/2/2b, then sl_research.run_sl_study (gates 3/4/5 inside). Research only."""
    import sl_research as SR
    import wf_futures as W
    import exit_research as XR
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), the strategies were not run')
    del D
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    m = tr['vol'] >= W.TIERS[0]
    sig = {k: tr[k][m] for k in ('h', 'cid', 'side', 'score', 'vol')}
    same = np.array_equal(XR.portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score'], sig['side']), W.simulate_portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score']))
    line2b = f"INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the {int(m.sum())} tier signals with the label holds -> {'OK' if same else 'FAILED'}"
    print(line2b, flush=True)
    if not same:
        raise RuntimeError('integrity check 2b failed: the study portfolio differs from the walk-forward portfolio - STOP (NEEDS DECISION)')
    ok1, n1, share, worst, skipped = XR.label_integrity(sig['h'], sig['cid'], sig['side'], tr['R'][m], coin_loader, uni['grid_start_ms'])
    line1 = (f"INTEGRITY 1 (label plan): {n1} signals re-simulated ({skipped} skipped: data end / no ATR / no file), {share * 100:.2f} % identical (<= 1e-4 R), "
             f"worst |diff| {worst:.4f} R -> {'OK' if ok1 else 'FAILED'}")
    print(line1, flush=True)
    if not ok1:
        raise RuntimeError('integrity check 1 failed: the simulator does not reproduce the walk-forward labels - STOP (NEEDS DECISION)')
    out, text = SR.run_sl_study(sig, coin_loader, uni['grid_start_ms'], span_h, log=lambda *a: print(*a, flush=True), guard_fn=lambda w: guard(cfg['max_rss_mb'], w))
    text = '\n'.join([line2, line2b, line1, text])
    print(text, flush=True)
    with open(P(cfg, 'slmgmt_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'slmgmt_report.txt.tmp'), P(cfg, 'slmgmt_report.txt'))
    _write_json(P(cfg, 'slmgmt_results.json'), json.loads(json.dumps(out, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    return dict(signals=int(len(sig['h'])), report=P(cfg, 'slmgmt_report.txt'))


def datetime_utc(ms):
    import datetime as _dt
    return _dt.datetime.fromtimestamp(ms / 1000, tz=_dt.timezone.utc).strftime('%Y-%m-%d %H:%M')


def stage_I(cfg):
    """B2 macro-events research (pre-registered in research/PREREG_B2_MACRO_EVENTS.md, frozen 2026-11-18). Runs on the FINISHED build of the workdir: the event file is
    read and sha256-checked FIRST (no network), then the T1.1d walk-forward unchanged (train_q95), the T2.1 integrity gates 1/2/2b, then macro_research.run_macro_study
    (gates 3/3b inside). Research only."""
    import macro_research as MR
    import wf_futures as W
    import exit_research as XR
    events = MR.load_events()                                  # integrity 4: sha256 + counts + times, BEFORE any heavy work
    print(events['lines'][0], flush=True)
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), the macro rules were not run')
    del D
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    m = tr['vol'] >= W.TIERS[0]
    sig = {k: tr[k][m] for k in ('h', 'cid', 'side', 'score', 'vol')}
    same = np.array_equal(XR.portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score'], sig['side']), W.simulate_portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score']))
    line2b = f"INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the {int(m.sum())} tier signals with the label holds -> {'OK' if same else 'FAILED'}"
    print(line2b, flush=True)
    if not same:
        raise RuntimeError('integrity check 2b failed: the study portfolio differs from the walk-forward portfolio - STOP (NEEDS DECISION)')
    ok1, n1, share, worst, skipped = XR.label_integrity(sig['h'], sig['cid'], sig['side'], tr['R'][m], coin_loader, uni['grid_start_ms'])
    line1 = (f"INTEGRITY 1 (label plan): {n1} signals re-simulated ({skipped} skipped: data end / no ATR / no file), {share * 100:.2f} % identical (<= 1e-4 R), "
             f"worst |diff| {worst:.4f} R -> {'OK' if ok1 else 'FAILED'}")
    print(line1, flush=True)
    if not ok1:
        raise RuntimeError('integrity check 1 failed: the simulator does not reproduce the walk-forward labels - STOP (NEEDS DECISION)')
    btc = coin_loader(coins.index('BTCUSDT'))
    span_line = (f"EVENT COVERAGE: BTC data {datetime_utc(int(btc[0, 0]))} .. {datetime_utc(int(btc[-1, 0]))}, grid start {datetime_utc(int(uni['grid_start_ms']))}, event file {datetime_utc(int(events['t_ms'][0]))} .. "
                 f"{datetime_utc(int(events['t_ms'][-1]))}; the first release NOT in the file is {datetime_utc(MR.COVERED_UNTIL_MS)}")
    print(span_line, flush=True)
    if int(btc[-1, 0]) >= MR.COVERED_UNTIL_MS:
        raise RuntimeError('the build data runs past the event file (a release after ' + datetime_utc(int(events['t_ms'][-1])) + ' is missing from it): a NEW pre-registration version with an extended file is needed - STOP')
    out, text = MR.run_macro_study(sig, coin_loader, btc, events, uni['grid_start_ms'], span_h, log=lambda *a: print(*a, flush=True), guard_fn=lambda w: guard(cfg['max_rss_mb'], w))
    text = '\n'.join([events['lines'][0], line2, line2b, line1, text])
    print(text, flush=True)
    with open(P(cfg, 'macro_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'macro_report.txt.tmp'), P(cfg, 'macro_report.txt'))
    _write_json(P(cfg, 'macro_results.json'), json.loads(json.dumps(out, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    return dict(signals=int(len(sig['h'])), report=P(cfg, 'macro_report.txt'))


def stage_J(cfg):
    """(d) DESCRIPTIVE signal-concentration dump of the futures walk-forward (research/DESIGN note in PROGRESS): the T1.1d walk-forward unchanged (train_q95), integrity gates 1 / 2,
    then signal_dump (counts only, no R). Writes sigdump_hourly.csv + sigdump_report.txt + sigdump_results.json. Research only."""
    import signal_dump as SDmp
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), nothing was dumped')
    table, lo = SDmp.hourly_table(D['hidx'], D['V'], folds, tr, W.TIERS[0])
    entries = int(table['entries_long'].sum() + table['entries_short'].sum())
    line3 = f"INTEGRITY 3 (dump portfolio == control portfolio): {entries} portfolio entries in the hourly table, control taken n {r0['taken']['n']} -> {'OK' if entries == r0['taken']['n'] else 'FAILED'}"
    print(line3, flush=True)
    if entries != r0['taken']['n']:
        raise RuntimeError('integrity check 3 failed: the dump portfolio differs from the T1.1d portfolio - STOP (NEEDS DECISION)')
    summ = SDmp.summarize(table, uni['grid_start_ms'])
    text = '\n'.join([line2, line3, SDmp.format_report(summ)])
    print(text, flush=True)
    with open(P(cfg, 'sigdump_hourly.csv.tmp'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(SDmp.csv_lines(table, uni['grid_start_ms'])) + '\n')
    os.replace(P(cfg, 'sigdump_hourly.csv.tmp'), P(cfg, 'sigdump_hourly.csv'))
    with open(P(cfg, 'sigdump_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'sigdump_report.txt.tmp'), P(cfg, 'sigdump_report.txt'))
    _write_json(P(cfg, 'sigdump_results.json'), summ)
    return dict(hours=int(len(table['hour'])), report=P(cfg, 'sigdump_report.txt'), csv=P(cfg, 'sigdump_hourly.csv'))


def _spot_secondary(CR):
    """SECONDARY (report only) of B3: the same rules on the live SPOT setup, from the T1.5 pieces (archive cache on the volume, the spot walk-forward). Never raises."""
    import monthly_job as MJ
    import signal_dump as SDmp
    import spot_data as SPD
    import wf_futures as W
    try:
        cfg = MJ.make_cfg()
        champ = MJ.load_champion(cfg['champion_dir'])
        bundled = MJ.bundled_meta()
        feats = champ['meta']['features'] if champ else MJ.base_features(bundled['features']) + list(MJ.F.XS_FEATURES)
        raw, grid0, skipped = MJ.fetch_all(cfg, MJ.coin_list(cfg), SPD.load_symbol, SPD.RestBudget(), lambda *a: print(*a, flush=True))
        D, _xs_in, _xs = MJ.build_dataset(raw, feats, grid0)
        D['feats'] = feats
        res, info, span_h, folds = MJ.wf_run(D, grid0, cfg, lambda *a: print(*a, flush=True), lambda w: guard(cfg['max_rss_mb'], w))
        tr = D['wf_signals']
        tier = MJ.TIER_USD
        table, lo = SDmp.hourly_table(D['hidx'], D['V'], folds, tr, tier)
        m = np.asarray(tr['vol']) >= tier
        sig = {k: np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'score')}
        arrays = {j: raw[sym] for j, sym in enumerate(D['coins'])}
        return CR.secondary_spot(sig, table['n_eligible'], {1: table['n_long'], -1: table['n_short']}, lo, arrays, D['coins'], grid0, span_h)
    except BaseException as e:  # noqa: BLE001  (a failed secondary never stops the primary study)
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return None, f'SECONDARY (report only) NOT AVAILABLE: {e.__class__.__name__}: {str(e)[:200]}'


def stage_K(cfg):
    """B3 concentration-control research (pre-registered in research/PREREG_B3_CONCENTRATION.md, frozen 2026-11-19): the T1.1d walk-forward unchanged (train_q95), gates 1 / 2 / 2b,
    the hourly table of the dump (same code), then conc_research.run_conc_study (gates 2c / 3 inside) and the report-only SECONDARY on the live spot setup. Research only."""
    import conc_research as CR
    import exit_research as XR
    import signal_dump as SDmp
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), the rules were not run')
    table, lo = SDmp.hourly_table(D['hidx'], D['V'], folds, tr, W.TIERS[0])
    entries = int(table['entries_long'].sum() + table['entries_short'].sum())
    summ_dump = SDmp.summarize(table, uni['grid_start_ms'])
    share_gt = summ_dump['hours_any_side_share_gt_25pct']
    ok4 = (entries == r0['taken']['n'] and len(table['hour']) == CR.DUMP_HOURS and (CR.DUMP_SHARE_GT25 is None or (share_gt is not None and CR.DUMP_SHARE_GT25[0] <= share_gt < CR.DUMP_SHARE_GT25[1])))
    line4 = (f"INTEGRITY 4 (the sigdump table reproduces the dump: {len(table['hour'])} hours (dump {CR.DUMP_HOURS}), hours with MORE than 25 % same side {'n/a' if share_gt is None else format(share_gt * 100, '.2f')} % (dump 9.9 %), "
             f"{entries} portfolio entries (control taken n {r0['taken']['n']}); the study's rule uses >= 25 %: {int(CR.burst_hour_count(table, CR.X_BURST))} burst hours) -> {'OK' if ok4 else 'FAILED'}")
    print(line4, flush=True)
    if not ok4:
        raise RuntimeError('integrity check 4 failed: the hourly table does not reproduce the sigdump numbers / the T1.1d portfolio - STOP (NEEDS DECISION)')
    del D['X']
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    m = tr['vol'] >= W.TIERS[0]
    sig = {k: tr[k][m] for k in ('h', 'cid', 'side', 'score', 'vol')}
    same = np.array_equal(XR.portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score'], sig['side']), W.simulate_portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score']))
    line2b = f"INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the {int(m.sum())} tier signals with the label holds -> {'OK' if same else 'FAILED'}"
    print(line2b, flush=True)
    if not same:
        raise RuntimeError('integrity check 2b failed: the study portfolio differs from the walk-forward portfolio - STOP (NEEDS DECISION)')
    tk_label = XR.portfolio(sig['h'], sig['cid'], tr['hold'][m], sig['score'], sig['side'])
    per_hour_ok = all(np.array_equal(np.bincount(sig['h'][tk_label & (sig['side'] == sd)] - lo, minlength=len(table['hour'])), table[key]) for sd, key in ((1, 'entries_long'), (-1, 'entries_short')))
    line4b = f"INTEGRITY 4b (same entries PER HOUR and side: the study's label-plan portfolio == the dump table) -> {'OK' if per_hour_ok else 'FAILED'}"
    print(line4b, flush=True)
    if not per_hour_ok:
        raise RuntimeError('integrity check 4b failed: the entries per hour differ between the study portfolio and the dump table - STOP (NEEDS DECISION)')
    ok1, n1, share, worst, skipped = XR.label_integrity(sig['h'], sig['cid'], sig['side'], tr['R'][m], coin_loader, uni['grid_start_ms'])
    line1 = (f"INTEGRITY 1 (label plan): {n1} signals re-simulated ({skipped} skipped: data end / no ATR / no file), {share * 100:.2f} % identical (<= 1e-4 R), "
             f"worst |diff| {worst:.4f} R -> {'OK' if ok1 else 'FAILED'}")
    print(line1, flush=True)
    if not ok1:
        raise RuntimeError('integrity check 1 failed: the simulator does not reproduce the walk-forward labels - STOP (NEEDS DECISION)')
    del D
    out, text = CR.run_conc_study(sig, table, lo, coin_loader, uni['grid_start_ms'], span_h, log=lambda *a: print(*a, flush=True), guard_fn=lambda w: guard(cfg['max_rss_mb'], w),
                                  regression=CR.T21_REF)
    text = '\n'.join([line2, line4, line4b, line2b, line1, text])
    print(text, flush=True)
    with open(P(cfg, 'conc_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'conc_report.txt.tmp'), P(cfg, 'conc_report.txt'))
    _write_json(P(cfg, 'conc_results.json'), json.loads(json.dumps(out, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    del tr, table
    sec_out, sec_text = _spot_secondary(CR)
    print(sec_text, flush=True)
    with open(P(cfg, 'conc_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n' + sec_text + '\n')
    os.replace(P(cfg, 'conc_report.txt.tmp'), P(cfg, 'conc_report.txt'))
    if sec_out is not None:
        out['secondary_spot'] = sec_out
        _write_json(P(cfg, 'conc_results.json'), json.loads(json.dumps(out, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    return dict(signals=int(len(sig['h'])), report=P(cfg, 'conc_report.txt'))


def stage_L(cfg):
    """T1.7r step R0, FEASIBILITY of a market-relative model (frozen in research/DESIGN_T1.7r_MARKET_RELATIVE.md, 2026-11-19): the T1.1d control must reproduce (gate 2), then the relative
    label, a per-fold regression on the live futures features, the hourly rank correlation and the net-of-cost decile spread with the frozen STOP rule. NO trading study. Research only."""
    import rel_research as RR
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), nothing was computed')
    del tr
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    kept = dropped = 0
    for s_ in uni['coins']:
        try:
            mk = _read_json(P(cfg, 'shards', s_ + '.done'))
            kept += int(mk.get('rows', 0))
            dropped += int(mk.get('drop_future', 0))
        except (OSError, ValueError):
            pass
    surv = (f"SURVIVORSHIP (inherited from the T1.1d build, reported): the shards keep a row only if no synthetic bar lies in [t-300, t+48] and 48 further bars exist; {dropped} of {kept + dropped} "
            f"candidate rows ({dropped / max(kept + dropped, 1) * 100:.1f} %) were dropped by those forward filters, so the ranked population and m(t) exclude future-gap / delisting coins")
    print(surv, flush=True)
    lab = RR.forward_labels(D['hidx'], D['cid'], D['V'], coin_loader, uni['grid_start_ms'], W.TIERS[0])
    n_lab, n_el = int(np.isfinite(lab['y']).sum()), int(lab['eligible'].sum())
    line_l = (f"INTEGRITY L (relative label): {n_lab} of {len(lab['y'])} rows carry a label, {n_el} eligible rows (vol24 >= {W.TIERS[0] / 1e6:.0f}M$), horizon {RR.H_LABEL} h, "
              f"purge {U.EMBARGO_HOURS} h >= horizon -> {'OK' if (n_lab > 0 and U.EMBARGO_HOURS >= RR.H_LABEL) else 'FAILED'}")
    print(line_l, flush=True)
    if not (n_lab > 0 and U.EMBARGO_HOURS >= RR.H_LABEL):
        raise RuntimeError('label check failed: no labelled rows, or the purge is shorter than the label horizon - STOP (NEEDS DECISION)')
    pred = RR.fit_predict_folds(D['X'], D['hidx'], D['cid'], lab['y'], folds, wf_lo, params, ROUNDS, STRIDE, guard_fn=lambda w: guard(cfg['max_rss_mb'], w),
                                log=lambda *a: print(*a, flush=True))
    table = RR.hourly_table(D['hidx'], pred, lab['y'], lab['r'], lab['m'], lab['atrp'], lab['eligible'])
    summ = RR.summarize(table, uni['grid_start_ms'])
    text = '\n'.join([line2, line_l, surv, RR.format_report(summ, f"folds {len(folds)}, test span {span_h} h; the label of every row uses bars t+1..t+{RR.H_LABEL} and the same hour's eligible rows only")])
    print(text, flush=True)
    with open(P(cfg, 'rel_hourly.csv.tmp'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(RR.csv_lines(table, uni['grid_start_ms'])) + '\n')
    os.replace(P(cfg, 'rel_hourly.csv.tmp'), P(cfg, 'rel_hourly.csv'))
    with open(P(cfg, 'rel_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'rel_report.txt.tmp'), P(cfg, 'rel_report.txt'))
    _write_json(P(cfg, 'rel_results.json'), json.loads(json.dumps(summ, default=lambda o: None if isinstance(o, float) and o != o else str(o))))
    return dict(hours=int(summ['hours']), verdict=summ['verdict'], report=P(cfg, 'rel_report.txt'))


SPOT_BASE = os.getenv('BINANCE_SPOT_BASE', 'https://api.binance.com')


def fetch_spot_bases():
    """Base assets that have a TRADING spot USDT market (public exchangeInfo, one request, fail-open: None = unknown). Used only to label futures coins 'also on spot' / 'futures-only' in the P2 dump."""
    try:
        r = fd.S.get(f'{SPOT_BASE}/api/v3/exchangeInfo', params={'permissions': 'SPOT'}, timeout=30)
        r.raise_for_status()
        out = {x['baseAsset'] for x in r.json().get('symbols', []) if x.get('quoteAsset') == 'USDT' and x.get('status') == 'TRADING'}
        return out or None
    except Exception as e:  # noqa: BLE001
        print(f'  spot exchangeInfo unavailable ({e.__class__.__name__}): the spot-listed cut is skipped', flush=True)
        return None


def stage_M(cfg):
    """P2 attribute dump for the FUTURES fut1 line (research/PREREG_DRAFT_P_SERIES.md, report-only): the T1.1d walk-forward unchanged (gate 2: the control must reproduce), every signal of the primary tier
    with its attributes, R under CURRENT and the taken flag, the cuts with day-block standard errors, the feature PSI, and the split of the signals by spot membership (futures-only coins). The CURRENT /
    cap-5 portfolio must reproduce the T2.1 / B1 / B3 reference (n 2081, mean +0.118). Research only."""
    import attr_dump as AD
    import conc_research as CR
    import wf_futures as W
    uni = _read_json(P(cfg, 'universe.json'))
    D = load_all_shards(cfg, uni)
    wf_lo = WARMUP_DAYS * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(wf_lo, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise RuntimeError(f'not enough data for a walk-forward fold ({end_h - wf_lo} h after warm-up)')
    span_h = folds[-1][1] - folds[0][0]
    params = dict(PARAMS, num_threads=cfg['threads'])
    tr, info = run_walk_forward(D, folds, wf_lo, params, ROUNDS, guard_fn=lambda w: guard(cfg['max_rss_mb'], w), thr_policy='train_q95')
    res = W.evaluate(tr, uni['grid_start_ms'], span_h)
    r0 = res[W.TIERS[0]]
    c = W.T11D_CONTROL
    ok2 = (r0['taken']['n'] == c['n'] and abs(r0['taken']['mean'] - c['mean']) < 0.0015 and abs(r0['maxdd'] - c['maxdd']) < 0.004)
    line2 = (f"INTEGRITY 2 (control): taken n {r0['taken']['n']} (T1.1d {c['n']}), mean {r0['taken']['mean']:+.3f} ({c['mean']:+.3f}), maxDD {r0['maxdd'] * 100:.1f} % ({c['maxdd'] * 100:.1f} %) -> "
             f"{'OK' if ok2 else 'FAILED'}")
    print(line2, flush=True)
    if not ok2:
        raise RuntimeError('integrity check 2 failed: this build does not reproduce the T1.1d control - STOP (NEEDS DECISION), nothing was computed')
    coins = uni['coins']

    def coin_loader(cid):
        pth = P(cfg, 'raw', coins[int(cid)] + '.npy')
        return np.load(pth, allow_pickle=False) if os.path.exists(pth) else None
    bases = fetch_spot_bases()
    member = AD.spot_membership(coins, bases)
    ref = CR.T21_REF['CURRENT'] if os.getenv('ATTR_NO_T21_REF', '') != 'true' else None
    text, t, psi_rows, ok = AD.run_dump(tr, D, all_feature_names(), coin_loader, uni['grid_start_ms'], W.TIERS[0], info, wf_lo, coins,
                                        'FUTURES fut1 walk-forward (tier vol24 >= 10M$, plan CURRENT, cap 5, c2 off)', member_by_coin=member, reference=dict(n=ref['n'], mean=ref['mean']) if ref else None)
    text = line2 + '\n' + text + ('' if member is not None else '\nspot membership: UNKNOWN this run (exchangeInfo unavailable)')
    print(text, flush=True)
    with open(P(cfg, 'attr_report.txt.tmp'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(P(cfg, 'attr_report.txt.tmp'), P(cfg, 'attr_report.txt'))
    if ok:
        AD.write_outputs(t, psi_rows, cfg['workdir'], 'attr_fut')
    return dict(signals=int(len(t['h'])), taken=int(t['taken'].sum()), ok=bool(ok), report=P(cfg, 'attr_report.txt'))


STAGE_FUNCS = {'A': stage_A, 'B': stage_B, 'C': stage_C, 'D': stage_D, 'E': stage_E, 'F': stage_F, 'G': stage_G, 'H': stage_H, 'I': stage_I, 'J': stage_J, 'K': stage_K, 'L': stage_L, 'M': stage_M}


# ---------------------------------------------------------------- driver
def run_stage(letter, cfg):
    """Runs INSIDE the stage subprocess. Writes stage_<X>.json with seconds and peak RSS. Any exception's FULL traceback is
    printed to STDOUT (Railway's log export keeps stdout; the parent also prints the captured stderr)."""
    # numpy/pandas RuntimeWarnings (divide by zero / invalid value in feature ratios) drowned the Railway log. Warnings never
    # change a value; only the printing is silenced (other warning categories stay visible).
    warnings.filterwarnings('ignore', category=RuntimeWarning)
    _CUR.update(cfg=cfg, letter=letter)
    t0 = time.time()
    rec = dict(stage=letter, name=STAGE_NAMES[letter], ok=False)
    code = 0
    try:
        rec['result'] = STAGE_FUNCS[letter](cfg)
        rec['ok'] = True
    except MemoryGuard as e:
        rec['error'] = str(e)
        print(f'stage {letter} memory guard: {e}', flush=True)
        code = EXIT_MEMORY
    except BaseException as e:  # noqa: BLE001  (also MemoryError / KeyboardInterrupt: record, print, exit non-zero)
        rec['error'] = f'{type(e).__name__}: {e}'
        rec['traceback'] = traceback.format_exc()
        print(f'stage {letter} EXCEPTION {rec["error"]}\n{rec["traceback"]}', flush=True)
        code = 1
    cur, peak = mem_mb()
    rec.update(seconds=round(time.time() - t0, 1), peak_rss_mb=round(peak, 0) if peak else None)
    _write_json(P(cfg, f'stage_{letter}.json'), rec)
    return code


def _tail(path, max_lines=120, max_bytes=20000):
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - max_bytes))
            lines = f.read().decode('utf-8', 'replace').splitlines()
        return '\n'.join(lines[-max_lines:])
    except OSError:
        return ''


def report_stage_failure(cfg, letter, returncode):
    """Everything the parent knows about a dead stage, printed to stdout: exit code, the unit being processed, the child's
    recorded error + traceback, and the tail of its stderr (crashes outside run_stage's try: import error, hard abort)."""
    print(f'stage {letter} FAILED: exit code {returncode}', flush=True)
    if returncode in (-9, 137):
        print('  exit -9/137 = killed by SIGKILL: almost certainly the container ran out of memory (OOM kill), not a Python error', flush=True)
    last = ''
    try:
        last = open(P(cfg, f'stage_{letter}.last')).read()
    except OSError:
        pass
    print(f'  last unit being processed: {last or "(none recorded)"}', flush=True)
    try:
        rec = _read_json(P(cfg, f'stage_{letter}.json'))
        print(f'  recorded error: {rec.get("error")}', flush=True)
        if rec.get('traceback'):
            print('  traceback (from the stage):\n' + rec['traceback'], flush=True)
    except (OSError, ValueError):
        print('  (the stage wrote no result file: it died outside the guarded block)', flush=True)
    err = _tail(P(cfg, f'stage_{letter}.stderr'))
    print('  stderr tail:\n' + (err if err else '  (empty)'), flush=True)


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


def pin_resume_window(cfg):
    """Full mode takes end_ms = 'now' (hour). A rerun after a failed run would then see a different window every hour and
    reset_if_grid_changed would discard every finished raw/shard ('finished units are kept' would be false). So: if the workdir holds
    an UNFINISHED run (stage F not ok) of the same mode/years/coin list, reuse its window. A finished run is followed by a fresh one."""
    pth = P(cfg, 'cfg.json')
    if not os.path.exists(pth):
        return cfg
    try:
        prev = _read_json(pth)
        fdone = os.path.exists(P(cfg, 'stage_F.json')) and _read_json(P(cfg, 'stage_F.json')).get('ok')
    except (OSError, ValueError):
        return cfg
    reuse = os.getenv('REUSE_WINDOW', '').strip().lower() in ('1', 'true', 'yes')      # T1.2: rerun stage F on the SAME finished build (same data -> the control reproduces T1.1d)
    if (fdone and not reuse) or any(prev.get(k) != cfg.get(k) for k in ('mode', 'years', 'coins')) or 'end_ms' not in prev:
        return cfg
    cfg['end_ms'], cfg['grid_start_ms'] = int(prev['end_ms']), int(prev['grid_start_ms'])
    print(f'  resuming the unfinished run: data window pinned to end_ms {cfg["end_ms"]} '
          f'({pd.Timestamp(cfg["end_ms"], unit="ms")}) so finished units are reused', flush=True)
    return cfg


def run_all(cfg, first='A', last='F', env=None):
    os.makedirs(cfg['workdir'], exist_ok=True)
    reset_if_grid_changed(cfg)
    cfg_path = P(cfg, 'cfg.json')
    _write_json(cfg_path, cfg)
    letters = [s for s in STAGES if first <= s <= last]
    for s in letters:                                         # nothing from a previous run may look like this run's result
        for stale in (f'stage_{s}.json', f'stage_{s}.last', f'stage_{s}.stderr'):
            if os.path.exists(P(cfg, stale)):
                os.remove(P(cfg, stale))
    for s in letters:
        print(f'== stage {s} ({STAGE_NAMES[s]})', flush=True)
        for stale in (f'stage_{s}.json', f'stage_{s}.last', f'stage_{s}.stderr'):
            if os.path.exists(P(cfg, stale)):
                os.remove(P(cfg, stale))                      # a failed rerun must never show the previous run's 'ok'
        with open(P(cfg, f'stage_{s}.stderr'), 'wb') as ef:    # stdout stays live; stderr goes to a file (bounded memory), tail printed on failure
            r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', s, '--cfg', cfg_path], env=env, stderr=ef)
        if r.returncode != 0:
            report_stage_failure(cfg, s, r.returncode)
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
            res = dict(r['result']) if isinstance(r.get('result'), dict) else r.get('result', r.get('error'))
            if isinstance(res, dict) and res.get('failed_coins'):
                res['failed_coins'] = ' '.join(sorted(res['failed_coins']))
            rows.append(f'{s} {r["name"]:<9} {r["seconds"]:>7}  {str(r["peak_rss_mb"]):>11}  {res}')
    return '\n'.join(rows)


def run_pack(workdir=None):
    """PACK-ONLY job mode (T1.3): no retraining, no data fetch. Packages the EXISTING model + meta.json + the walk-forward report/folds of
    the same build into a hand-off .tar.gz (workdir/handoff/) and, if the job's own research-chat variables are set, sends it to that private
    chat with the JOB's own bot (never the live bot's). The bot imports it with /import_model (registered as a challenger, never champion)."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    import challenger_pack as CP
    wd = workdir or make_cfg('full')['workdir']
    try:
        path = CP.build_package(wd, os.path.join(wd, 'handoff'))
    except CP.PackageError as e:
        print(f'PACK FAILED: {e}', flush=True)
        return 2
    sha = hashlib.sha256(open(path, 'rb').read()).hexdigest()
    print(f'PACKAGE {path} {os.path.getsize(path)} bytes sha256={sha}', flush=True)
    auth, chat = os.getenv(RESEARCH_AUTH_VAR, ''), os.getenv('RESEARCH_CHAT_ID', '')
    if auth and chat:
        try:
            CP.send_document(path, auth, chat, caption=f'fut challenger package sha256 {sha[:16]}')
            print('package sent to the research chat', flush=True)
        except Exception as e:  # noqa: BLE001
            print(f'sending failed ({e.__class__.__name__}); the file stays in {os.path.dirname(path)}', flush=True)
            return 3
    else:
        print('research chat not configured: the package was NOT sent (fetch it from the volume)', flush=True)
    return 0


def run_exits(workdir=None):
    """EXITS job mode (T2.0/T2.1 research): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage G in its own
    process on that same build/window and writes exits_report.txt + exits_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    cfg_path = os.path.join(wd, 'cfg.json')
    fdone = os.path.join(wd, 'stage_F.json')
    try:
        cfg = _read_json(cfg_path)
        if not _read_json(fdone).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'EXITS NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    # NUM_THREADS is deliberately NOT applied: the control check compares n exactly, so the walk-forward must run with the thread count the build used
    cfg['threads'] = int(cfg.get('threads', 2))
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_exits.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_G.json', 'stage_G.last', 'stage_G.stderr', 'exits_report.txt', 'exits_results.json'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage G (exits research, pre-registered T2.0/T2.1)', flush=True)
    with open(os.path.join(wd, 'stage_G.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'G', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'G', r.returncode)
        return r.returncode
    print('exits research finished: ' + os.path.join(wd, 'exits_report.txt'), flush=True)
    return 0


def run_slmgmt(workdir=None):
    """SLMGMT job mode (B1 research): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage H in its own
    process on that same build/window and writes slmgmt_report.txt + slmgmt_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'SLMGMT NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_slmgmt.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_H.json', 'stage_H.last', 'stage_H.stderr', 'slmgmt_report.txt', 'slmgmt_results.json'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage H (SL-management research, pre-registered B1)', flush=True)
    with open(os.path.join(wd, 'stage_H.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'H', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'H', r.returncode)
        return r.returncode
    print('SL-management research finished: ' + os.path.join(wd, 'slmgmt_report.txt'), flush=True)
    return 0


def run_macro(workdir=None):
    """MACRO job mode (B2 research): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage I in its own
    process on that same build/window and writes macro_report.txt + macro_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'MACRO NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_macro.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_I.json', 'stage_I.last', 'stage_I.stderr', 'macro_report.txt', 'macro_results.json'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage I (macro-events research, pre-registered B2)', flush=True)
    with open(os.path.join(wd, 'stage_I.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'I', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'I', r.returncode)
        return r.returncode
    print('macro-events research finished: ' + os.path.join(wd, 'macro_report.txt'), flush=True)
    return 0


def run_sigdump(workdir=None):
    """SIGDUMP job mode ((d) signal-concentration dump, descriptive): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage J in its own
    process on that same build/window and writes sigdump_report.txt + sigdump_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'SIGDUMP NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_sigdump.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_J.json', 'stage_J.last', 'stage_J.stderr', 'sigdump_report.txt', 'sigdump_results.json', 'sigdump_hourly.csv'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage J (signal-concentration dump, descriptive (d))', flush=True)
    with open(os.path.join(wd, 'stage_J.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'J', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'J', r.returncode)
        return r.returncode
    print('signal-concentration dump finished: ' + os.path.join(wd, 'sigdump_report.txt'), flush=True)
    return 0


def run_conc(workdir=None):
    """CONC job mode (B3 concentration-control research): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage K in its own
    process on that same build/window and writes conc_report.txt + conc_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'CONC NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_conc.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_K.json', 'stage_K.last', 'stage_K.stderr', 'conc_report.txt', 'conc_results.json'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage K (concentration-control research, pre-registered B3)', flush=True)
    with open(os.path.join(wd, 'stage_K.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'K', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'K', r.returncode)
        return r.returncode
    print('concentration-control research finished: ' + os.path.join(wd, 'conc_report.txt'), flush=True)
    return 0


def run_rel(workdir=None):
    """REL job mode (T1.7r step R0, feasibility of a market-relative model): no fetch, no rebuild, no training of a deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage L in its own
    process on that same build/window and writes rel_report.txt + rel_results.json. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'REL NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_rel.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_L.json', 'stage_L.last', 'stage_L.stderr', 'rel_report.txt', 'rel_results.json', 'rel_hourly.csv'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage L (market-relative feasibility (R0), frozen R0)', flush=True)
    with open(os.path.join(wd, 'stage_L.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'L', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'L', r.returncode)
        return r.returncode
    print('market-relative feasibility (R0) finished: ' + os.path.join(wd, 'rel_report.txt'), flush=True)
    return 0


def run_attr(workdir=None):
    """ATTR job mode (P2 attribute dump for the futures line): no fetch, no rebuild, no deployable model. Needs the FINISHED build in the workdir (stage F ok); runs stage M in its own process on that
    same build and writes attr_report.txt + attr_fut_signals.csv + attr_fut_psi.csv. Research only: nothing here can reach the bot."""
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    wd = workdir or make_cfg('full')['workdir']
    try:
        cfg = _read_json(os.path.join(wd, 'cfg.json'))
        if not _read_json(os.path.join(wd, 'stage_F.json')).get('ok'):
            raise ValueError('stage F not ok')
    except (OSError, ValueError, AttributeError, TypeError):
        print(f'ATTR NOT RUN: {wd} has no finished build (cfg.json + stage_F.json ok). Run the normal full job first.', flush=True)
        return 2
    cfg['max_rss_mb'] = float(os.getenv('MAX_RSS_MB', cfg.get('max_rss_mb', 3500)))
    cfg['threads'] = int(cfg.get('threads', 2))                # NOT NUM_THREADS: the control check compares n exactly (as JOB_MODE=exits)
    cfg['workdir'] = wd
    run_cfg = os.path.join(wd, 'cfg_attr.json')
    _write_json(run_cfg, cfg)
    for stale in ('stage_M.json', 'stage_M.last', 'stage_M.stderr', 'attr_report.txt', 'attr_fut_signals.csv', 'attr_fut_psi.csv'):
        if os.path.exists(os.path.join(wd, stale)):
            os.remove(os.path.join(wd, stale))
    print('== stage M (P2 attribute dump, futures line)', flush=True)
    with open(os.path.join(wd, 'stage_M.stderr'), 'wb') as ef:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--stage', 'M', '--cfg', run_cfg], stderr=ef)
    if r.returncode != 0:
        report_stage_failure(cfg, 'M', r.returncode)
        return r.returncode
    print('P2 attribute dump (futures) finished: ' + os.path.join(wd, 'attr_report.txt'), flush=True)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--small', action='store_true')
    ap.add_argument('--mode', choices=['small', 'full', 'pack', 'exits', 'slmgmt', 'macro', 'monthly', 'sigdump', 'conc', 'rel', 'attr'])
    ap.add_argument('--stage', choices=STAGES + ('G', 'H', 'I', 'J', 'K', 'L', 'M'))
    ap.add_argument('--cfg')
    ap.add_argument('--from', dest='first', default='A')
    ap.add_argument('--to', dest='last', default='F')
    ap.add_argument('--workdir')
    a = ap.parse_args(argv)
    check_env()
    if a.stage:
        return run_stage(a.stage, _read_json(a.cfg))
    env_mode = os.getenv('JOB_MODE', '').strip().lower()
    if env_mode not in ('', 'small', 'full', 'pack', 'exits', 'slmgmt', 'macro', 'monthly', 'sigdump', 'conc', 'rel', 'attr'):
        raise SystemExit(f'JOB_MODE={env_mode!r} is not one of full | pack | exits | slmgmt | macro | monthly | sigdump | conc | rel | attr: refusing to guess')
    # JOB_MODE=pack wins over the start command's --mode full (Railway config-as-code pins the command; the variable is the switch). It is
    # one-way on purpose: no variable can turn a pack/small start command INTO a full rebuild.
    mode = env_mode if env_mode in ('pack', 'exits', 'slmgmt', 'macro', 'monthly', 'sigdump', 'conc', 'rel', 'attr') else ('small' if a.small else (a.mode or env_mode))
    if mode not in ('small', 'full', 'pack', 'exits', 'slmgmt', 'macro', 'monthly', 'sigdump', 'conc', 'rel', 'attr'):
        raise SystemExit('give --small, --mode full, --mode pack, --mode exits, --mode slmgmt, --mode macro, --mode monthly, --mode sigdump, --mode conc, --mode rel or --mode attr')
    if mode == 'pack':
        return run_pack(a.workdir)
    if mode == 'exits':
        return run_exits(a.workdir)
    if mode == 'slmgmt':
        return run_slmgmt(a.workdir)
    if mode == 'macro':
        return run_macro(a.workdir)
    if mode == 'rel':
        return run_rel(a.workdir)
    if mode == 'attr':
        return run_attr(a.workdir)
    if mode == 'conc':
        return run_conc(a.workdir)
    if mode == 'sigdump':
        return run_sigdump(a.workdir)
    if mode == 'monthly':
        import monthly_job
        return monthly_job.main(a.workdir)
    if mode == 'full' and os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    cfg = make_cfg(mode, workdir=a.workdir)
    if mode == 'full':
        cfg = pin_resume_window(cfg)
    return run_all(cfg, a.first, a.last)


if __name__ == '__main__':
    sys.exit(main())
