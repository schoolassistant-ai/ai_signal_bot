"""T1.5 (trainer side): the MONTHLY retraining job of the SPOT xs1-ref line. JOB_MODE=monthly on the futures-trainer service; own process; never imports bot.py / execution /
trades / telegram; public data only; one-way to the bot through a Railway Bucket (write-only credentials here).

Pipeline (all-or-nothing, every failure = NO publication, champion unchanged):
  1 fetch   spot 1h klines of the live 64-coin list from the data.binance.vision archives (+ at most 3 days of throttled REST), cached on the volume
  2 build   features.coin_features + features.cross_sectional (the SAME code the bot runs), labels, float32
  3 wf      walk-forward evidence (quarterly folds, 365 d min train, purge >= 48 h, thr = 95th pct of TRAIN predictions) = train_futures.run_walk_forward
  4 fit     the final model exactly like train.py (3 y window cut at end - 48 h, stride 3, 150 rounds, thr = 95th pct of train predictions)
  5 gates   a recipe control (the champion window re-fitted == the champion artifact), b feature parity, c no-lookahead, d sanity
  6 verdict recipe_ok (D1) - a retrain that is not recipe_ok is NOT published: summary to the research chat, files stay on the volume
  7 publish package + manifest to the bucket, then latest.json LAST (the single commit point); only with MONTHLY_PUBLISH=true
Design: research/DESIGN_T1.5_TRAINER.md.
"""
import csv
import json
import os
import subprocess
import sys
import threading
import time

import numpy as np
import pandas as pd

import exit_research as XR
import sl_research as SR
import features as F
import futures_data as FD
import spot_data as SD
import spot_pack as SP
import wf_futures as W

HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS
FEATURE_SET = 'xs1-ref'
BTC = 'BTCUSDT'
YEARS, WARMUP_DAYS, PURGE_H = 3, 90, 48
MIN_COIN_BARS = 2000                      # train.py: a coin with fewer bars is skipped
GATE_THREADS = 2                          # the champion was trained with PARAMS num_threads=2: pinned for gate a and recorded in the provenance
TIER_USD = 5_000_000.0                    # config.MIN_VOLUME_USD default: the live spot universe filter (W.TIERS contains it)
TRAIN_ROWS_TOL, THR_TOL, RANK_CORR_FLOOR, SIGNAL_BAND, MAX_NAN_SHARE = 0.005, 0.02, 0.80, (0.025, 0.10), 0.05
MAX_SKIPPED_COINS_SHARE, MAX_MISSING_BARS_SHARE, COINS_TOL = 0.05, 0.005, 3
TAIL_HOURS, MIN_TAIL_ROWS = 96, 100
REF_DD_SLACK_PT = 1.0                     # D1: MTM maxDD no worse than the champion recipe's reference + 1 point
CHAMPION_DIR_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'research', 'champion', FEATURE_SET)


class JobError(RuntimeError):
    def __init__(self, stage, msg):
        super().__init__(f'{stage}: {msg}')
        self.stage = stage


# ------------------------------------------------------------------------------------------------ config / small helpers
def make_cfg(env=None, workdir=None):
    e = os.environ if env is None else env
    data_dir = e.get('DATA_DIR') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state')
    now = int(time.time() * 1000)
    return dict(workdir=workdir or os.path.join(data_dir, 'spot'), years=float(e.get('MONTHLY_YEARS', YEARS)), warmup_days=int(e.get('MONTHLY_WARMUP_DAYS', WARMUP_DAYS)),
                wf_min_train_days=int(e.get('MONTHLY_WF_MIN_TRAIN_DAYS', 365)), wf_test_days=int(e.get('MONTHLY_WF_TEST_DAYS', 91)),
                threads=int(e.get('NUM_THREADS', GATE_THREADS)), max_rss_mb=float(e.get('MAX_RSS_MB', 3000)),
                end_ms=int(e['MONTHLY_END_MS']) if e.get('MONTHLY_END_MS') else now // DAY_MS * DAY_MS,
                publish=e.get('MONTHLY_PUBLISH', '').lower() == 'true', report_only=e.get('MONTHLY_REPORT_ONLY', '').lower() == 'true', champion_dir=e.get('CHAMPION_DIR') or CHAMPION_DIR_DEFAULT,
                coins=[c for c in e.get('MONTHLY_COINS', '').split(',') if c] or None,
                ref_mtm_dd_pct=float(e['RECIPE_REF_MTM_DD_PCT']) if e.get('RECIPE_REF_MTM_DD_PCT') else None,
                pit_universe=(e.get('MONTHLY_PIT_UNIVERSE') or '').lower() == 'true',     # report-only run: the point-in-time universe (pit_universe.py, PREREG_GATE0_PIT), default off
                stability_windows=int(e.get('MONTHLY_STABILITY_WINDOWS', 8)),      # report-only run: shifted walk-forward windows (0 = off)
                attr_dump=(e.get('MONTHLY_ATTR_DUMP') or '').lower() == 'true',      # report-only run: the P2 attribute dump (attr_dump.py), default off
                stoprules=(e.get('MONTHLY_STOPRULES') or '').lower() == 'true',            # report-only run: false-stop rate / detection time / rollback table of the candidate stop rules (stoprules.py, reviewer round 2026-12-26), default off
                eqstop_study=(e.get('MONTHLY_EQSTOP_STUDY') or '').lower() == 'true',      # report-only run: the equity-stop frequency study (spot_report.equity_stop_study), default off
                batch2=(e.get('MONTHLY_BATCH2') or '').lower() == 'true',      # report-only run: batch 2 (rolling starts / SL variants / funding / caps), default OFF since 2026-12-09 (Ahmed): 'true' runs it; the normal monthly run never reaches it
                s0l=(e.get('MONTHLY_S0L') or '').lower() == 'true',      # report-only run: S0L, the label = the live CURRENT plan (s0l_research.py, PREREG_S0L_LABEL), default off
                batch1_pit=(e.get('MONTHLY_BATCH1_PIT') or '').lower() == 'true',      # report-only run: batch 1 (B1 / B2 / B3) on this run's walk-forward (batch1_pit.py, PREREG_BATCH1_PIT), default off
                pseries=(e.get('MONTHLY_PSERIES') or '').lower() == 'true',      # report-only run: the P-series on PIT (pseries_research.py, PREREG_DRAFT_P_SERIES v4), default off
                s1rm1=(e.get('MONTHLY_S1RM1') or '').lower() == 'true',      # report-only run: S1 market-neutral arms + RM1 sizing overlay on PIT (s1rm1_research.py, PREREG_DRAFT_S1 / RM1 FROZEN v2)
                rmodel=(e.get('MONTHLY_RMODEL') or '').lower() == 'true',      # report-only run: the R-model (48 h market direction) as a filter R1 / size input R2 on PIT (rmodel_research.py, PREREG_DRAFT_R_MODEL_REGIME v2 FINAL); default off
                pit_exclude=(e.get('MONTHLY_PIT_EXCLUDE') or '').lower() == 'true',      # report-only run: the research-universe exclusion E1-E3 in the PIT ranking (pit_universe.research_exclusion, addendum 2026-12-07); default off
                exitmodel=(e.get('MONTHLY_EXITMODEL') or '').lower() == 'true',      # report-only run: the exit-model study X1 + H1-H3 (lab4_research.py, PREREG_DRAFT_EXIT_MODEL v1.2 FROZEN); default off
                i001=(e.get('MONTHLY_I001') or '').lower() == 'true',
                brain=(e.get('MONTHLY_BRAIN') or '').lower() == 'true',      # report-only run: the research brain v1 runs the FROZEN ideas of MONTHLY_BRAIN_MONTH (brain.py, docs/RESEARCH_AUTOPILOT 12); default off
                brain_month=(e.get('MONTHLY_BRAIN_MONTH') or '').strip(),
                window_parity=(e.get('MONTHLY_WINDOW_PARITY') or '').lower() == 'true',      # report-only run: windowed feature parity (window_parity.py: W = 1500 / 2500 / 4000 bars vs the full history, champion score differences); default off
                s0feat=(e.get('MONTHLY_S0FEAT') or '').lower() == 'true',                  # report-only run: s0feat.py (S0 + per-coin funding; S0 without the market-wide columns; frozen preregs 2026-12-10)
                select=(e.get('MONTHLY_SELECT') or '').lower() == 'true',                  # report-only run: selpace.py (pacing 1/3h, 2/6h, correlation-adjusted ranking vs F0x); default off
                posfilter=(e.get('MONTHLY_POSFILTER') or '').lower() == 'true',            # report-only run: posfilter.py (I-020 positioning filter P1-P3, net of funding, frozen 2026-12-27); needs the derivatives archive cache; default off
                edgestrata=(e.get('MONTHLY_EDGESTRATA') or '').lower() == 'true',          # report-only run: edgestrata.py (Part A of PLAN_REPORT_EDGE_STRATA: rank / edge strata of the control book, descriptive); default off
                posfilter_hours=float(e.get('MONTHLY_POSFILTER_HOURS') or 8),              # time guard of the positioning study: over it = NOT COMPLETED (counted, no verdict)
                coinsel=(e.get('MONTHLY_COINSEL') or '').lower() == 'true',                # report-only run: coinsel.py (Test 0 + Stage A coin-ranking signals, frozen 2026-12-11); default off
                seedvariants=(e.get('MONTHLY_SEEDVARIANTS') or '').lower() == 'true',      # seedvariants.py: seeds 11 / 13 of the champion recipe as shadow-only packages (with report only: the standalone job on the champion's window; without: after a published refit); default off
                committee=(e.get('MONTHLY_COMMITTEE') or '').lower() == 'true',            # report-only run: committee.py (seed committee C1, C2 / calib30 report arms, frozen 2026-12-11); default off
                gpanel=(e.get('MONTHLY_GPANEL') or '').lower() == 'true',                  # report-only run: G-PANEL (gpanel.py, PREREG_DRAFT_S0_BTC_PANEL): S0 + 12 BTC / ETH / breadth columns vs the same recipe without them, 8 windows x 3 seeds; default off
                entry_checks2=(e.get('MONTHLY_ENTRY_CHECKS2') or '').lower() == 'true',     # report-only run: Ahmed's ideas 1-4 of 2026-12-09 (brain.entry_checks2: loss-streak brake, same-side limit, whipsaw + SL width, time exit; descriptive looks, scan segment only); default off
                entry_checks=(e.get('MONTHLY_ENTRY_CHECKS') or '').lower() == 'true',      # report-only run: Ahmed's entry checks 1-3 (brain.entry_checks, descriptive looks on F0x window 0 / seed 7); default off
                brain_auto=(e.get('MONTHLY_BRAIN_AUTO') or '').lower() == 'true',      # the brain proposes + freezes + runs by itself on day 4 (cron `20 3 2,3,4,5 * *`), report only; default off
                futarchive=(e.get('MONTHLY_FUTARCHIVE_FETCH') or '').lower() == 'true',      # report-only run: download the R-model v3 futures archive data (futarchive.py); default off
                futarchive_metrics_all=(e.get('MONTHLY_FUTARCHIVE_METRICS') or '').lower() == 'all',      # with MONTHLY_FUTARCHIVE_FETCH: also the daily metrics (OI / taker, 5-min rows) of EVERY futures-listed PIT member, not only BTC / ETH (I-020 positioning filter, derivs.py); default off
                futarchive_hours=float(e.get('MONTHLY_FUTARCHIVE_HOURS') or 4),      # report-only run: I-001 concentration-only sizing (lab4_research.py, PREREG_DRAFT_I001); default off
                stop_slip_r=min(max(float(e.get('MONTHLY_STOP_SLIP_R') or 0.0), 0.0), 0.5))      # report-only run: STRESS extra stop-market slippage in R on every stop-loss exit of the simulated cells (0 = off)


def bundled_meta():
    """The bundled model's meta.json (read-only; its base feature list is the head of the xs1-ref list)."""
    import config
    return _json(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json'), {}) or {}


def coin_list(cfg):
    if cfg.get('coins'):
        syms = [s.strip().upper() for s in cfg['coins']]
    else:
        import config
        syms = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
    return list(dict.fromkeys([BTC] + syms))


def ts_ms(x):
    """A naive timestamp string / Timestamp (UTC by convention) -> epoch milliseconds, independent of the pandas datetime resolution."""
    return int(pd.Timestamp(x).tz_localize('UTC').timestamp() * 1000) if pd.Timestamp(x).tzinfo is None else int(pd.Timestamp(x).timestamp() * 1000)


def _json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data if isinstance(data, bytes) else data.encode('utf-8'))
    os.replace(tmp, path)


def code_commit():
    for k in ('RAILWAY_GIT_COMMIT_SHA', 'GIT_COMMIT_SHA'):
        if os.getenv(k):
            return os.getenv(k)[:40]
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, timeout=5, text=True, cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip() or 'unknown'
    except Exception:  # noqa: BLE001
        return 'unknown'


def cgroup_mem(root='/sys/fs/cgroup'):
    """The CONTAINER's memory (cgroup v2, then v1) in MB, best effort: current / peak / limit plus the split of the current value into `anon` (the processes' own memory) and `file` (page cache of the
    files read: archives, shards - reclaimable, not what an OOM kill is about) and the cumulative `oom_kill` count (v2 memory.events). A dashboard shows current/peak INCLUDING the page cache, so
    it can be far above the process RSS (VmHWM) of the G5 lines; anon vs file settles which it is. None where unreadable."""
    def num(pth):
        try:
            with open(os.path.join(root, pth)) as f:
                v = f.read().strip()
            return None if v in ('', 'max') else int(v)
        except (OSError, ValueError):
            return None

    def first(*paths):
        for pth in paths:
            v = num(pth)
            if v is not None:
                return v
        return None

    def stat(*paths, keys):
        for pth in paths:
            try:
                with open(os.path.join(root, pth)) as f:
                    d = {k: int(v) for k, v in (ln.split() for ln in f if len(ln.split()) == 2)}
            except (OSError, ValueError):
                continue
            for k in keys:
                if k in d:
                    return d[k]
        return None

    def mb(x):
        return None if x is None else x / 1048576.0
    oom = None
    try:
        with open(os.path.join(root, 'memory.events')) as f:
            oom = next((int(ln.split()[1]) for ln in f if ln.startswith('oom_kill ')), None)
    except (OSError, ValueError):
        pass
    return {'current': mb(first('memory.current', 'memory/memory.usage_in_bytes')), 'peak': mb(first('memory.peak', 'memory/memory.max_usage_in_bytes')),
            'limit': mb(first('memory.max', 'memory/memory.limit_in_bytes')), 'anon': mb(stat('memory.stat', 'memory/memory.stat', keys=('anon', 'total_rss', 'rss'))),
            'file': mb(stat('memory.stat', 'memory/memory.stat', keys=('file', 'total_cache', 'cache'))), 'oom_kill': oom}


def _mb(x):
    return 'n/a' if x is None else f'{x:.0f}'


class Stages:
    """Seconds + peak RSS per stage (the G5 numbers) + the container (cgroup) memory."""

    def __init__(self, log):
        self.rows, self.log = [], log

    def run(self, name, fn, *a, **k):
        import train_futures as T
        t0 = time.time()
        self.log(f'  [G5] stage {name} started')
        try:
            return fn(*a, **k)
        finally:
            cur, peak = T.mem_mb()
            cg = cgroup_mem()
            self.rows.append(dict(stage=name, seconds=round(time.time() - t0, 1), peak_rss_mb=round(peak) if peak else None, cgroup_peak_mb=None if cg['peak'] is None else round(cg['peak'])))
            self.log(f'  [G5] stage {name}: {self.rows[-1]["seconds"]} s, peak RSS {self.rows[-1]["peak_rss_mb"]} MB, container memory now {_mb(cg["current"])} (anon {_mb(cg["anon"])} + file cache {_mb(cg["file"])}) / peak {_mb(cg["peak"])} / limit {_mb(cg["limit"])} MB, oom kills {cg["oom_kill"]}')


# ------------------------------------------------------------------------------------------------ 1 fetch
def fetch_all(cfg, symbols, loader, budget, log, guard_fn=None):
    """Returns (raw, grid0, skipped). The archive files of up to FETCH_WORKERS coins are downloaded IN PARALLEL (public archive host, no rate limit; the REST tail inside
    the loader stays serial under the weight budget); the results are processed in the ORIGINAL symbol order (the coin order of the dataset is part of the recipe).
    A coin is SKIPPED (and the skip recorded in the provenance) when it has < MIN_COIN_BARS bars, a data gap the archive cannot fill (SD.DataGap: delisted / halted / just
    listed), or more than MAX_MISSING_BARS_SHARE missing hourly bars (the features are positional, a hole misaligns them). BTCUSDT must load; more than
    MAX_SKIPPED_COINS_SHARE of the coin list skipped = the job stops. Any RateLimited / other error stops the whole fetch (queued coins are cancelled)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    grid0 = int(cfg['end_ms'] - (cfg['years'] * 365 + cfg['warmup_days']) * DAY_MS) // HOUR_MS * HOUR_MS
    cache = os.path.join(cfg['workdir'], 'raw')
    os.makedirs(cache, exist_ok=True)
    swept = SD.sweep_partials(cache)
    SD.reset_stats()
    workers = max(1, int(cfg.get('fetch_workers', FETCH_WORKERS)))
    t_start, state = time.time(), {'done': 0, 'stop': False}
    log(f'  fetch: {len(symbols)} coins with {workers} parallel archive workers, window {pd.Timestamp(grid0, unit="ms")} .. {pd.Timestamp(cfg["end_ms"], unit="ms")} UTC '
        f'(archive files cached under {cache}; {swept} stale temp files removed)')

    def heartbeat():                                          # a line every 2 minutes even while a coin is slow: "still fetching" vs "hung"
        while not state['stop']:
            time.sleep(HEARTBEAT_S)
            if not state['stop']:
                act = sorted(SD.STATS['active'])
                log(f'  fetch heartbeat: {state["done"]}/{len(symbols)} coins done, in flight {",".join(act[:8])}{"..." if len(act) > 8 else ""}, {SD.STATS["files_downloaded"]} files downloaded, '
                    f'{SD.STATS["files_cached"]} from cache, {SD.STATS["rest_calls"]} REST calls, {time.time() - t_start:.0f} s elapsed')
    threading.Thread(target=heartbeat, daemon=True).start()

    def one(s):
        t0 = time.time()
        try:
            return s, loader(s, cache, grid0, cfg['end_ms'], budget), None, time.time() - t0
        except SD.DataGap as e:
            return s, None, e, time.time() - t0

    results = {}
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='fetch')
    try:
        futs = [pool.submit(one, s) for s in symbols]
        for fut in as_completed(futs):
            s, a, err, secs = fut.result()                        # a RateLimited / network error raised in a worker surfaces here and stops everything
            results[s] = (a, err)
            state['done'] += 1
            if guard_fn:
                guard_fn(f'fetch {s}')
            if state['done'] % 10 == 0 or state['done'] == len(symbols) or secs > 60:
                log(f'  fetch {state["done"]}/{len(symbols)} ({s}, {secs:.0f} s): {SD.STATS["files_downloaded"]} files downloaded, {SD.STATS["files_cached"]} from cache, '
                    f'{SD.STATS["rest_calls"]} REST calls, {time.time() - t_start:.0f} s elapsed')
    except BaseException:
        for f in futs:
            f.cancel()                                            # queued coins never start; in-flight files finish their atomic write
        raise
    finally:
        state['stop'] = True
        pool.shutdown(wait=True, cancel_futures=True)
    raw, skipped = {}, {}
    for s in symbols:                                             # the ORIGINAL order
        a, err = results[s]
        if err is not None:
            if s == BTC:
                raise JobError('fetch', f'BTCUSDT: {err}')
            skipped[s] = f'data gap: {err}'
            log(f'  skip {s}: {skipped[s]}')
            continue
        gap = SD.missing_share(a) if len(a) else 0.0
        if s == BTC and (len(a) < MIN_COIN_BARS or gap > MAX_MISSING_BARS_SHARE):
            raise JobError('fetch', 'BTCUSDT has too little or too holey history')
        if len(a) < MIN_COIN_BARS:
            skipped[s] = f'only {len(a)} bars'
        elif gap > MAX_MISSING_BARS_SHARE:
            skipped[s] = f'{gap * 100:.2f} % of the hourly bars are missing'
        else:
            raw[s] = a
            continue
        log(f'  skip {s}: {skipped[s]}')
    if len(skipped) > MAX_SKIPPED_COINS_SHARE * len(symbols):
        raise JobError('fetch', f'{len(skipped)} of {len(symbols)} coins skipped ({", ".join(sorted(skipped))}): the training population would differ from the live one')
    return raw, grid0, skipped


# ------------------------------------------------------------------------------------------------ 2 build
def to_frame(a):
    return pd.DataFrame({'time': pd.to_datetime(a[:, 0].astype('int64'), unit='ms'), 'open': a[:, 1], 'high': a[:, 2], 'low': a[:, 3], 'close': a[:, 4],
                         'volume': a[:, 5], 'quote_volume': a[:, 6]})


def base_features(meta_feats):
    return [f for f in meta_feats if f not in F.XS_FEATURES]


def build_dataset(raw, feats, grid0_ms, guard_fn=None, member=None):
    """Per coin (in the dict order train.py uses): features + labels, the cross-sectional columns over ALL coins, rows with RL/RS/ret168 present, float32.
    Returns D (X, hidx, cid, RL, RS, HL, HS, V, tms) + the xs inputs for the parity gate.
    member (default None = the recipe unchanged): {symbol: bool[n_hours]} of the point-in-time universe (pit_universe.py). A row is kept, and enters the cross-sectional ranks, only in the
    hours where its coin is a member; the labels still look at the bars after the hour (padded flat bars for a dead coin), the features only at the bars up to it."""
    syms = list(raw)
    btc = F.btc_frame(to_frame(raw[BTC]))
    base_cols = [c for c in feats if c not in F.XS_FEATURES]
    parts, xs_in, inpops = {}, {}, {}
    for s in syms:
        if guard_fn:
            guard_fn(f'build {s}')
        X = F.coin_features(to_frame(raw[s]), btc, with_labels=True)
        X['vol24'] = pd.Series(raw[s][:, 6]).rolling(24).sum().to_numpy()
        xs_in[s] = X[['time'] + F.XS_BASE_COLS].copy()
        if member is not None:
            tt = X['time'].to_numpy('datetime64[ms]').astype('int64')          # NaT (the blanked warm-up rows) -> int64 min; minus grid0 it wraps to a huge POSITIVE number, which the `hh < len(mk)` guard below excludes: not a member hour
            hh = (tt - grid0_ms) // HOUR_MS
            mk = member.get(s)
            inpop = np.zeros(len(X), bool)
            if mk is not None:
                okh = (hh >= 0) & (hh < len(mk))
                inpop[okh] = mk[hh[okh]]
            xs_in[s].loc[~inpop, F.XS_BASE_COLS] = np.nan                       # non-member hours do not enter the ranks / breadth / market return
            inpops[s] = inpop
        keep = list(dict.fromkeys(base_cols + ['time', 'RL', 'RS', 'HL', 'HS', 'vol24', 'ret168']))
        P = X[keep].copy()
        num = [c for c in keep if c != 'time']
        P[num] = P[num].astype(np.float32)                   # float32 as soon as the coin is done (train.py casts the same way): halves the build's memory
        parts[s] = P
        del X, P
    xs = F.cross_sectional(xs_in)
    cols = {k: [] for k in ('X', 'hidx', 'cid', 'RL', 'RS', 'HL', 'HS', 'V', 'tms')}
    tail_x, tail_v = [], []
    for j, s in enumerate(syms):
        X = pd.concat([parts.pop(s).reset_index(drop=True), xs[s].drop(columns='time').reset_index(drop=True).astype(np.float32)], axis=1)
        if member is not None:
            X = X[inpops[s]]
        last_t = X['time'].max()
        tl = X[(X['time'] >= last_t - pd.Timedelta(hours=TAIL_HOURS - 1)) & X['ret168'].notna()]       # the newest bars: features exist, labels do not (out of sample for the fit)
        tail_x.append(tl[feats].to_numpy(np.float32))
        tail_v.append(tl['vol24'].to_numpy(np.float32))
        X = X.dropna(subset=['RL', 'RS', 'ret168'])
        tms = X['time'].to_numpy('datetime64[ms]').astype('int64')
        cols['X'].append(X[feats].to_numpy(np.float32))
        cols['hidx'].append(((tms - grid0_ms) // HOUR_MS).astype(np.int64))
        cols['cid'].append(np.full(len(X), j, np.int32))
        for k in ('RL', 'RS', 'HL', 'HS'):
            cols[k].append(X[k].to_numpy(np.float32))
        cols['V'].append(X['vol24'].to_numpy(np.float32))
        cols['tms'].append(tms)
    D = {k: np.concatenate(v) for k, v in cols.items()}
    D['coins'] = syms
    D['Xt'], D['Vt'] = np.concatenate(tail_x), np.concatenate(tail_v)
    return D, xs_in, xs


# ------------------------------------------------------------------------------------------------ 3 walk-forward evidence
def wf_run(D, grid0_ms, cfg, log, guard_fn=None):
    import train_futures as T
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(lo_h, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise JobError('wf', f'not enough data for a walk-forward fold ({end_h - lo_h} h after warm-up)')
    params = dict(T.PARAMS, num_threads=cfg['threads'])
    gain = {} if cfg.get('s0l') else None                      # report-only S0L: the gain importance of today's recipe (A0); the models and signals are unchanged
    tr, info = T.run_walk_forward(D, folds, lo_h, params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=log, gain=gain)
    span_h = folds[-1][1] - folds[0][0]
    res = W.evaluate(tr, grid0_ms, span_h)
    D['wf_signals'] = tr                                       # the walk-forward signals (for the descriptive live-setup block)
    if gain is not None:
        D['wf_gain'], D['wf_info'] = gain, info
    return res, info, span_h, folds


def _attr_dump(D, raw, grid0, info, cfg, workdir, table=None):
    """P2 (report-only): every walk-forward signal of the tier with its attributes, R under CURRENT and the taken flag; the cuts with day-block SEs; the feature PSI. The CURRENT / cap-5 portfolio is
    cross-checked against the decision table printed by the same run (n and mean R); on a mismatch NO cuts are printed. Files: out/attr_spot_signals.csv, out/attr_spot_psi.csv, out/attr_spot_report.txt."""
    import attr_dump as AD
    coins = D['coins']
    stress = XR.STOP_SLIP_R                                      # a combined report-only run may carry the stop-slippage STRESS for its cells; the dump itself is always the frozen convention
    ref = None
    cur = ((table or {}).get('plans') or {}).get('CURRENT')
    if cur:
        ref = dict(n=cur['n'], mean=cur['mean_R'] if not stress else None)      # under a stress the table's mean R differs by construction; the taken SET (n) is identical (a stop slip changes no exit time)
    XR.STOP_SLIP_R = 0.0
    try:
        text, t, psi_rows, ok = AD.run_dump(D['wf_signals'], D, D['feats'], lambda j: raw[coins[j]], grid0, TIER_USD, info, cfg['warmup_days'] * 24, coins,
                                            'SPOT xs1-ref walk-forward (tier vol24 >= 5M$, plan CURRENT, cap 5, c2 off)', reference=ref)
    finally:
        XR.STOP_SLIP_R = stress
    if stress:
        text += chr(10) + f'(this run carries a {stress:g} R stop-slippage STRESS in its decision-table cells; the attribute dump above is NOT stressed and was cross-checked on the taken set only)'
    out_dir = os.path.join(workdir, 'out')
    os.makedirs(out_dir, exist_ok=True)
    _atomic(os.path.join(out_dir, 'attr_spot_report.txt'), text + chr(10))
    if ok:
        paths = AD.write_outputs(t, psi_rows, out_dir, 'attr_spot')
        text += chr(10) + 'files on the trainer volume: ' + ', '.join(paths) + ', ' + os.path.join(out_dir, 'attr_spot_report.txt')
    return text


def _stability(D, raw, grid0, cfg, log, guard_fn=None):
    import spot_report as SRp
    r = SRp.run_stability(D, raw, grid0, lambda shift_h: wf_shifted(D, cfg, shift_h, guard_fn), TIER_USD, D['wf_signals'], n_windows=int(cfg['stability_windows']), log=log)
    return r, chr(10).join(SRp.fmt_stability(r, cfg['threads']))


def _pseries_futures(D, grid0, cfg, log):
    """P3 input (public archive only, no key, no REST): the futures 24 h quote volume per coin on the build's hour grid. Cached in the futures trainer's archive folder
    (DATA_DIR/full/archive, the same monthly .npy files). Returns the fut dict of pseries_research or None (P3 then NOT AVAILABLE)."""
    import futures_data as FD
    import pseries_research as PS
    src = cfg.get('pseries_fut_source')                            # tests only: (listing, load)
    if src:
        listing, load = src
    else:
        cache = os.path.join(os.path.dirname(os.path.abspath(cfg['workdir'])), 'full', 'archive')
        listing = FD.list_symbols()

        def load(sym):
            return FD.load_symbol(sym, cache, int(grid0), int(cfg['end_ms']), use_rest_tail=False)
    mapping = PS.futures_mapping(D['coins'], listing)
    if not any(mapping.values()):
        log('  P3: the futures archive listing is empty or matches no coin: P3 NOT AVAILABLE')
        return None
    t0 = time.time()
    vol = PS.futures_vol24(D['coins'], grid0, int(D['hidx'].max()) + 1, load, mapping)
    log(f"  P3: futures vol24 for {sum(1 for v in mapping.values() if v)} of {len(mapping)} coins in {int(time.time() - t0)} s")
    return dict(vol24={c: v[0] for c, v in vol.items()}, present={c: v[1] for c, v in vol.items()}, mapping=mapping)


def _pseries(D, raw, grid0, folds, cfg, slip, guard_fn, st, log):
    """The P-series stage (report only, PREREG_DRAFT_P_SERIES v4): returns (text, results or None). Never raises; XR.STOP_SLIP_R is restored by the caller."""
    import pseries_research as PS
    import s0l_research as S0
    import train_futures as T
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == PS.PINNED_END_MS
    if not pinned and not cfg.get('pseries_test_unpinned'):
        return f'P-SERIES: NOT RUN - the pre-registered inputs are MONTHLY_PIT_UNIVERSE=true and MONTHLY_END_MS={PS.PINNED_END_MS}', None
    if pinned and int(cfg.get('stability_windows', 0)) != PS.N_WINDOWS:
        return f'P-SERIES: NOT RUN - the pre-registered run has MONTHLY_STABILITY_WINDOWS={PS.N_WINDOWS} (got {cfg.get("stability_windows")})', None
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1
    nocal = [i for i, f in enumerate(D['feats']) if f not in PS.CAL_FEATS]

    def wf_fn(arm, shift_h, keep=None, gain=None):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        kw = {}
        if arm == 'P4':
            kw['feat_idx'] = nocal
        elif arm == 'P7':
            kw['seeds'] = list(PS.SEEDS_S5)
        elif arm == 'SEED11':
            params['seed'] = PS.SEED_CHECK
        tr, _info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, keep=keep, gain=gain, abs_score=True, **kw)
        return tr, f
    try:
        fut = _pseries_futures(D, grid0, cfg, log)
    except Exception as e:  # noqa: BLE001  (P3 is isolated: the other studies still run)
        log(f'  P3: futures volume NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
        fut = None
    try:
        r, lines = st.run('pseries', PS.run_pseries, D, raw, grid0, folds, cfg, TIER_USD, slip or PS.STRESS_DEFAULT, wf_fn, expected_halves(folds, grid0), fut,
                          n_windows=max(int(cfg.get('stability_windows', 0)), 1), log=log, expect=S0.A0_EXPECT if pinned else None)
        return chr(10).join(lines), r
    except Exception as e:  # noqa: BLE001
        import traceback
        where = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return f'P-SERIES: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(where)[:600]}', None


def _s1rm1(D, raw, grid0, folds, cfg, slip, guard_fn, st, log):
    """The S1 + RM1 stage (report only, PREREG_DRAFT_S1_MARKET_NEUTRAL / PREREG_DRAFT_RM1_RISK, FROZEN v2): returns (text, results or None). Never raises."""
    import pseries_research as PS
    import s0l_research as S0
    import s1rm1_research as S1
    import train_futures as T
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == S1.PINNED_END_MS
    if not pinned and not cfg.get('s1rm1_test_unpinned'):
        return f'S1 + RM1: NOT RUN - the pre-registered inputs are MONTHLY_PIT_UNIVERSE=true and MONTHLY_END_MS={S1.PINNED_END_MS}', None
    if pinned and int(cfg.get('stability_windows', 0)) != S1.N_WINDOWS:
        return f'S1 + RM1: NOT RUN - the pre-registered run has MONTHLY_STABILITY_WINDOWS={S1.N_WINDOWS} (got {cfg.get("stability_windows")})', None
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1

    def wf_fn(shift_h, seed, keep, s_gate):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        if seed is not None:
            params['seed'] = int(seed)
        tr, _info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, keep=keep, abs_score=True, s_gate=s_gate)
        return tr, f
    try:
        fut = _pseries_futures(D, grid0, cfg, log)
    except Exception as e:  # noqa: BLE001
        return f'S1 + RM1: NOT AVAILABLE (the futures listing / volume could not be loaded: {e.__class__.__name__}: {str(e)[:160]})', None
    try:
        r, lines = st.run('s1rm1', S1.run_s1rm1, D, raw, grid0, folds, cfg, TIER_USD, slip or S1.STRESS_DEFAULT, wf_fn, expected_halves(folds, grid0), fut,
                          n_windows=max(int(cfg.get('stability_windows', 0)), 1), log=log, expect=S1.F0_EXPECT if pinned else None)
        return chr(10).join(lines), r
    except Exception as e:  # noqa: BLE001
        import traceback
        where = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return f'S1 + RM1: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(where)[:600]}', None


def _rmodel(D, raw, grid0, folds, cfg, slip, guard_fn, st, log):
    """The R-model stage (report only, PREREG_DRAFT_R_MODEL_REGIME v2 FINAL): returns (text, results or None). Never raises."""
    import pseries_research as PS
    import s0l_research as S0
    import rmodel_research as RM
    import s1rm1_research as S1
    import train_futures as T
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == S1.PINNED_END_MS
    if not pinned and not cfg.get('rmodel_test_unpinned'):
        return f'R-model: NOT RUN - the pre-registered inputs are MONTHLY_PIT_UNIVERSE=true and MONTHLY_END_MS={S1.PINNED_END_MS}', None
    if pinned and int(cfg.get('stability_windows', 0)) != S1.N_WINDOWS:
        return f'R-model: NOT RUN - the pre-registered run has MONTHLY_STABILITY_WINDOWS={S1.N_WINDOWS} (got {cfg.get("stability_windows")})', None
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1

    def wf_fn(shift_h, seed, keep, s_gate):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        if seed is not None:
            params['seed'] = int(seed)
        tr, _info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, keep=keep, abs_score=True, s_gate=s_gate)
        return tr, f
    try:
        fut = _pseries_futures(D, grid0, cfg, log)
    except Exception as e:  # noqa: BLE001
        return f'R-model: NOT AVAILABLE (the futures listing / volume could not be loaded: {e.__class__.__name__}: {str(e)[:160]})', None
    try:
        r, lines = st.run('rmodel', RM.run_rmodel, D, raw, grid0, folds, cfg, TIER_USD, slip or S1.STRESS_DEFAULT, wf_fn, expected_halves(folds, grid0), fut, lo_h,
                          n_windows=max(int(cfg.get('stability_windows', 0)), 1), log=log, expect=S1.F0_EXPECT if pinned else None)
        return chr(10).join(lines), r
    except Exception as e:  # noqa: BLE001
        import traceback
        where = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return f'R-model: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(where)[:600]}', None


def _lab4(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, pit):
    """Lab step 4 (report only): the exit-model study and / or I-001 on PIT + the exclusion. Returns (text, results or None). Never raises."""
    import lab4_research as LB
    import s1rm1_research as S1
    import train_futures as T
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == S1.PINNED_END_MS
    if not pinned and not cfg.get('lab4_test_unpinned'):
        return f'LAB4: NOT RUN - the pre-registered inputs are MONTHLY_PIT_UNIVERSE=true and MONTHLY_END_MS={S1.PINNED_END_MS}', None
    if pinned and int(cfg.get('stability_windows', 0)) != S1.N_WINDOWS:
        return f'LAB4: NOT RUN - the pre-registered run has MONTHLY_STABILITY_WINDOWS={S1.N_WINDOWS} (got {cfg.get("stability_windows")})', None
    if not cfg.get('pit_exclude') and not cfg.get('lab4_test_unpinned'):
        return 'LAB4: NOT RUN - the pre-registered universe is PIT WITH the exclusion (MONTHLY_PIT_EXCLUDE=true): the control is F0x', None
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1

    def wf_fn(shift_h, seed, keep, s_gate):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        if seed is not None:
            params['seed'] = int(seed)
        tr, _info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, keep=keep, abs_score=True, s_gate=s_gate)
        return tr, f
    try:
        fut = _pseries_futures(D, grid0, cfg, log)
    except Exception as e:  # noqa: BLE001
        return f'LAB4: NOT AVAILABLE (the futures listing / volume could not be loaded: {e.__class__.__name__}: {str(e)[:160]})', None
    try:
        r, lines = st.run('lab4', LB.run_lab4, D, raw, grid0, folds, cfg, TIER_USD, slip or S1.STRESS_DEFAULT, wf_fn, expected_halves(folds, grid0), fut, lo_h,
                          (pit or {}).get('research_exclusion'), n_windows=max(int(cfg.get('stability_windows', 0)), 1), do_exit=bool(cfg.get('exitmodel')), do_i001=bool(cfg.get('i001')), log=log)
        return chr(10).join(lines), r
    except Exception as e:  # noqa: BLE001
        import traceback
        where = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return f'LAB4: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(where)[:600]}', None


FUTARCHIVE_METRICS = ('BTCUSDT', 'ETHUSDT')                         # PREREG_DRAFT_R_MODEL_V3 (Ahmed 2026-12-08): OI / taker for BTC and ETH only


def _futarchive(raw, grid0, cfg, log):
    """Download-only stage: funding + premium for the futures contracts of every PIT member, metrics for BTC / ETH (all members with cfg futarchive_metrics_all), into DATA_DIR/futarchive. Returns (text, stats)."""
    import futarchive as FA
    import futures_data as FD
    import pseries_research as PS
    src = cfg.get('pseries_fut_source')                            # tests only: (listing, load)
    listing = src[0] if src else FD.list_symbols()
    mapping = PS.futures_mapping(list(raw), listing)
    syms = sorted({s for v in mapping.values() for s in v})
    start_ms, end_ms = int(grid0) - 30 * FA.DAY_MS, int(cfg['end_ms'])
    cache = cfg.get('futarchive_dir') or os.path.join(os.path.dirname(os.path.abspath(cfg['workdir'])), 'futarchive')
    met = syms if cfg.get('futarchive_metrics_all') else [s for s in FUTARCHIVE_METRICS if s in set(listing)]      # I-020: metrics for every member, whole span (resumable, time-limited)
    items = FA.plan(syms, met, start_ms, end_ms)
    stats = FA.fetch(items, cache, time_limit_s=cfg.get('futarchive_hours', 4) * 3600, get=cfg.get('futarchive_get'), log=log)
    text = chr(10).join(FA.report(stats, len(syms), len(met), start_ms, end_ms) + [f'  cache {cache}'])
    if stats['bad']:                                                   # R-0g (QA finding 8): a checksum failure after one refetch STOPS the job (NEEDS DECISION), it is not carried on past
        log(text)
        raise JobError('futarchive', f"checksum failure(s) after one refetch (NEEDS DECISION): {', '.join(stats['failures'][:5])}")
    return text, stats


BRAIN_PREFIX = 'research/brain/'                                     # bucket keys read by Lane A's status export (to agree with Lane A)


def _brain_upload(s3, month, files, log):
    """summary.json + the dashboard rows to the bucket, then research/brain/latest.json LAST (the commit point). Failures are reported, never raised."""
    if s3 is None:
        return 'BRAIN UPLOAD: skipped (no bucket client)'
    try:
        keys = {}
        for name, data in files.items():
            k = f'{BRAIN_PREFIX}{month}/{name}'
            s3.put(k, data)
            keys[name] = dict(key=k, sha256=SP.sha(data), size=len(data))
        s3.put(BRAIN_PREFIX + 'latest.json', SP.dumps(dict(schema=1, kind='brain-month', month=month, files=keys, created_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))))
        return f"BRAIN UPLOAD: {len(keys)} files to {BRAIN_PREFIX}{month}/ + {BRAIN_PREFIX}latest.json"
    except Exception as e:  # noqa: BLE001
        return f'BRAIN UPLOAD: FAILED ({e.__class__.__name__}: {str(e)[:160]}); the files stay in the job out dir'


def _bucket_from_env(env=None):
    """The trainer's bucket client from its own variables (for the brain's research/brain/ files), or None when they are not all set. Values are never printed."""
    e = os.environ if env is None else env
    if not all(e.get(k) for k in ('AWS_ENDPOINT_URL', 'AWS_S3_BUCKET_NAME', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_' + 'KEY')):
        return None
    import s3sigv4
    return s3sigv4.S3Client.from_env(e)


DASH_R2_VARS = ('MONTHLY_DASH_R2_ENDPOINT', 'MONTHLY_DASH_R2_BUCKET', 'MONTHLY_DASH_R2_READ_' + 'KEY_ID', 'MONTHLY_DASH_R2_READ_' + 'SECRET')
CLOSED_TRADES_KEY = 'research/live/closed_trades.csv'
CLOSED_TRADES_MAX = 20_000_000                                      # bytes; the bot caps its own reads the same way (Lane A review 2026-12-08)


def _closed_trades(cfg, env=None):
    """The bot's closed live / shadow trades (Lane A interface v1) from the DASHBOARD bucket with a READ-ONLY key (4 trainer variables, DASH_R2_VARS). (rows or None, text).
    Missing variables or file = None: the autopsy then runs on walk-forward trades only. Never raises; never prints a value."""
    import brain as BR
    try:
        get = cfg.get('closed_trades_get')
        if get is None:
            e = os.environ if env is None else env
            if not all(e.get(k) for k in DASH_R2_VARS):
                return None, 'closed live / shadow trades: not read (the dashboard read-only variables are not set) - walk-forward trades only'
            import s3sigv4
            cl = s3sigv4.S3Client(e[DASH_R2_VARS[0]], e[DASH_R2_VARS[1]], e[DASH_R2_VARS[2]], e[DASH_R2_VARS[3]])
            hd = cl.head(CLOSED_TRADES_KEY)
            if hd is None:
                return None, f'closed live / shadow trades: {CLOSED_TRADES_KEY} not found - walk-forward trades only'
            size = int({k.lower(): v for k, v in hd.items()}.get('content-length') or 0)
            if size > CLOSED_TRADES_MAX:
                return None, f'closed live / shadow trades: NOT read ({size} bytes > the {CLOSED_TRADES_MAX} cap) - walk-forward trades only'
            get = cl.get
        b = get(CLOSED_TRADES_KEY)
        if not b:
            return None, f'closed live / shadow trades: {CLOSED_TRADES_KEY} not found - walk-forward trades only'
        if len(b) > CLOSED_TRADES_MAX:
            return None, f'closed live / shadow trades: NOT read ({len(b)} bytes > the {CLOSED_TRADES_MAX} cap) - walk-forward trades only'
        rows = BR.parse_closed_trades(b)
        return rows, f'closed live / shadow trades: {len(rows)} rows (rank evidence only, never a verdict)'
    except Exception as e:  # noqa: BLE001
        return None, f'closed live / shadow trades: not read ({e.__class__.__name__}) - walk-forward trades only'


def _brain_wf(D, cfg, guard_fn, gain=None, feat_idx=None):
    import train_futures as T
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1

    def wf_fn(shift_h, seed, keep, s_gate):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        if seed is not None:
            params['seed'] = int(seed)
        tr, _info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, keep=keep, abs_score=True, s_gate=s_gate, gain=gain, feat_idx=feat_idx)
        return tr, f
    return wf_fn


def _brain_auto(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, wd, s3):
    """MONTHLY_BRAIN_AUTO (day 4, report only): window 0 / seed 7 of the control -> loss autopsy (scan segment only) -> proposals (repo ledger + every earlier brain month in the
    bucket, near-duplicate block) -> freeze: the preregs + ledger rows + month.json go to research/brain/<month>/frozen/ BEFORE any number of an idea exists (an upload failure
    STOPS the month) -> verify -> run_month -> results, winners.json, ledger_rows.csv, then latest.json, then index.json. A retry of a month reuses its frozen files (never
    re-proposes); a month with results is never run again. Returns (text, results or None); never raises."""
    import shutil
    import brain as BR
    import lab4_research as LB
    import s1rm1_research as S1
    import spot_report as SRp
    month = cfg.get('brain_month') or time.strftime('%Y-%m', time.gmtime())
    head = [f'BRAIN AUTO {month} (MONTHLY_BRAIN_AUTO): autopsy -> propose -> freeze to the bucket -> run -> report']
    want_end = BR.month_end_ms(month)                                  # QA finding 2: 2026-12 = the Gate-0 pin; every later month ends at the START of that month
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == want_end and bool(cfg.get('pit_exclude')) and int(cfg.get('stability_windows', 0)) == S1.N_WINDOWS
    if not pinned and not cfg.get('brain_test_unpinned'):
        return chr(10).join(head + [f'BRAIN: STOPPED - the auto run must be pinned (PIT + exclusion, END_MS {want_end} = the start of {month}, {S1.N_WINDOWS} windows)']), None
    if s3 is None:
        return chr(10).join(head + ['BRAIN: STOPPED - no bucket client: the frozen preregs must be in the bucket before any idea runs']), None
    where = 'start'
    try:
        pre = f'{BRAIN_PREFIX}{month}/'
        where = 'bucket read'
        if s3.get(pre + 'summary.json'):
            return chr(10).join(head + [f'BRAIN: NOT RUN - {month} already has results in the bucket ({pre}summary.json); a month runs once']), None
        repo_month = os.path.join(cfg.get('brain_dir') or BR.MONTHS, month, 'month.json')
        if not s3.get(pre + 'frozen/month.json') and os.path.exists(repo_month):     # QA finding 1: a month frozen by hand in the repo is run by hand (MONTHLY_BRAIN), never re-proposed by the auto path
            return chr(10).join(head + [f'BRAIN: NOT RUN - {month} is already frozen in the repo ({repo_month}): run it by hand with MONTHLY_BRAIN=true, MONTHLY_BRAIN_MONTH={month}; the auto path never proposes into it']), None
        tpl = cfg.get('brain_templates') or BR.TEMPLATES
        fdir = os.path.join(wd, 'out', 'brain_frozen')
        shutil.rmtree(fdir, ignore_errors=True)                        # the bucket is the record; a local leftover of a crashed attempt is never trusted
        os.makedirs(fdir)
        led = os.path.join(fdir, 'ledger.csv')
        hist, hmonths = BR.bucket_history(s3.get, BRAIN_PREFIX)
        repo_rows = BR.read_csv(cfg.get('brain_ledger') or BR.LEDGER)
        with open(led, 'w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=BR.LEDGER_COLS, lineterminator='\n', extrasaction='ignore')
            w.writeheader()
            w.writerows(repo_rows + [r for r in hist if r.get('id')])
        head.append(f'BRAIN history: {len(repo_rows)} repo ledger rows + {len(hist)} rows of {len(hmonths)} earlier brain month(s) in the bucket')
        where = 'window 0'
        wf_fn = _brain_wf(D, cfg, guard_fn)
        fut = _pseries_futures(D, grid0, cfg, log)
        stress = slip or S1.STRESS_DEFAULT
        n_h = int(D['hidx'].max()) + 1
        ctx = LB.context(D, raw, grid0, n_h)
        c0 = BR.build_window(0, BR.SEEDS[0], ctx, D, raw, grid0, TIER_USD, stress, wf_fn, fut, SRp.STAB_STEP_H)
        halves = expected_halves(folds, grid0)
        split_h, _hc = BR.split_of(halves, folds, grid0)
        old = s3.get(pre + 'frozen/month.json')
        if old:
            where = 'reuse frozen'
            man = json.loads(old.decode('utf-8'))
            os.makedirs(os.path.join(fdir, month))
            for it in man['ideas']:
                b = s3.get(f"{pre}frozen/{it['id']}.md")
                if b is None:
                    raise JobError('brain', f"frozen prereg {it['id']} missing in the bucket")
                with open(os.path.join(fdir, month, it['id'] + '.md'), 'wb') as f:
                    f.write(b)
            lr = (s3.get(pre + 'frozen/ledger_rows.csv') or b'').decode('utf-8')
            with open(led, 'a', encoding='utf-8', newline='') as f:
                f.write(lr.split('\n', 1)[1] if '\n' in lr else '')
            with open(os.path.join(fdir, month, 'month.json'), 'wb') as f:
                f.write(old)
            prop = json.loads((s3.get(pre + 'frozen/proposals.json') or b'{}').decode('utf-8'))
            head.append(f"BRAIN: {month} was frozen by an earlier attempt ({len(man['ideas'])} ideas): reused unchanged, nothing re-proposed")
        else:
            where = 'autopsy'
            live, ltxt = _closed_trades(cfg)
            aut = BR.autopsy(c0, D, ctx, split_h, live)
            head.append(f"BRAIN LOSS AUTOPSY (scan segment = entries before hour {split_h}, {aut['n_scan']} control trades, book mean R {aut['book_mean_R']:+.4f}): "
                        f"{aut['tested']} clusters scanned (counted), {len(aut['flagged'])} flagged (day-clustered t <= {BR.AUTOPSY_T:g}); {ltxt}")
            for x in aut['flagged'][:10]:
                head.append(f"  flagged {json.dumps(x['params'], sort_keys=True)}: n {x['n']}, mean R {x['mean_R']:+.4f}, t {x['t']:+.2f}" + ('' if not x.get('live') else f", live/shadow {x['live']}"))
            where = 'propose'
            ideas, rej = BR.propose(BR.read_csv(led), BR.read_csv(cfg.get('brain_studies') or BR.STUDIES), BR.MAX_IDEAS, extra=aut['ideas'], templates_dir=tpl)
            for r_ in rej:
                if r_.get('params') is not None and r_['family'] == 'F-FILTER':
                    head.append(f"  autopsy proposal rejected {json.dumps(r_['params'], sort_keys=True)}: {r_['reason']}")
            if not ideas:
                return chr(10).join(head + ['BRAIN: NOT RUN - no idea survived the proposer (all repeats / near-duplicates / templates not frozen)']), None
            where = 'freeze'
            pre_ids = {r_['id'] for r_ in BR.read_csv(led)}
            man = BR.freeze(ideas, month, time.strftime('%Y-%m-%d', time.gmtime()), ledger_path=led, months_dir=fdir, templates_dir=tpl,
                            rel_fmt='bucket research/brain/{month}/frozen/{id}.md')
            prop = dict(schema=1, month=month, autopsy=dict((k, aut[k]) for k in ('n_scan', 'book_mean_R', 'tested', 'flagged')), split_h=split_h,
                        rejected=[dict(family=r_['family'], params=r_.get('params'), reason=r_['reason']) for r_ in rej])
            new = [r_ for r_ in BR.read_csv(led) if r_['id'].startswith(f'A-{month}-') and r_['id'] not in pre_ids]
            where = 'freeze upload'
            for it in man['ideas']:                                    # the frozen record goes to the bucket BEFORE any number of an idea exists; a failure here STOPS the month
                with open(os.path.join(fdir, month, it['id'] + '.md'), 'rb') as f:
                    s3.put(f"{pre}frozen/{it['id']}.md", f.read())
            s3.put(pre + 'frozen/ledger_rows.csv', BR.rows_csv(new).encode('utf-8'))
            s3.put(pre + 'frozen/proposals.json', json.dumps(prop, indent=1, sort_keys=True, default=str).encode('utf-8'))
            with open(os.path.join(fdir, month, 'month.json'), 'rb') as f:
                s3.put(pre + 'frozen/month.json', f.read())
            head.append(f"BRAIN FROZEN {month}: {', '.join(x['id'] + ' ' + x['family'] for x in man['ideas'])} -> {pre}frozen/ (before any number of an idea); "
                        f"{len(rej)} proposals rejected")
        looks = BR.looks_text(BR.read_csv(led))
        head.append(looks)
        where = 'verify'
        ok, bad = BR.verify_month(month, ledger_path=led, months_dir=fdir)
        head.append(f'BRAIN {month}: {len(ok)} idea(s) verified' + ('' if not bad else ' | REFUSED: ' + ' / '.join(bad)))
        if not ok:
            return chr(10).join(head + ['BRAIN: STOPPED - no verified idea']), None
        where = 'run'
        r, lines = st.run('brain', BR.run_month, month, ok, D, raw, grid0, folds, TIER_USD, stress, wf_fn, halves, fut, max(int(cfg.get('stability_windows', 0)), 1),
                          SRp.STAB_STEP_H, log=log, prebuilt={(BR.SEEDS[0], 0): c0}, ctx=ctx)
        where = 'report'
        today = time.strftime('%Y-%m-%d', time.gmtime())
        tg, summ, studies, queue = BR.report(r, ok, [dict(family=x['family'], params=x.get('params'), reason=x['reason']) for x in prop.get('rejected', [])], today)
        summ['autopsy'] = prop.get('autopsy')
        summ['cumulative_looks'] = dict(zip(('tests', 'ideas', 'months'), BR.cumulative_looks(BR.read_csv(led))))
        summ['cumulative_looks']['human_looks'] = BR.human_looks(BR.read_csv(led))
        files = {'RESULTS.txt': chr(10).join(head + lines).encode('utf-8'), 'summary.json': json.dumps(summ, indent=1, sort_keys=True, default=str).encode('utf-8'),
                 'studies_rows.csv': BR.rows_csv(studies).encode('utf-8'), 'brain_queue_rows.csv': BR.rows_csv(queue).encode('utf-8'),
                 'ledger_rows.csv': BR.rows_csv(BR.result_rows(ok, r, today, looks=looks.replace('BRAIN CUMULATIVE LOOKS: ', 'cumulative looks ').split(' (Holm')[0])).encode('utf-8')}
        wn = BR.winners(r, ok)
        if wn:
            files['winners.json'] = json.dumps(wn, indent=1, sort_keys=True).encode('utf-8')
            for w_ in wn['winners']:                                   # the bot's exact file per shadowable winner (Lane B commits it unchanged; the bot never reads the bucket)
                files[f"winners/{w_['id']}.json"] = json.dumps(w_, indent=1, sort_keys=True).encode('utf-8')
        out = os.path.join(wd, 'out', 'brain', month)
        for name, data in files.items():
            _atomic(os.path.join(out, name), data)
        r['out_dir'] = out
        where = 'upload'
        up = _brain_upload(s3, month, files, log)
        r['upload_ok'] = not up.startswith('BRAIN UPLOAD: FAILED')
        if r['upload_ok']:
            try:
                s3.put(BRAIN_PREFIX + 'index.json', json.dumps(dict(schema=1, months=sorted(set(hmonths) | {month})), sort_keys=True).encode('utf-8'))
            except Exception as e:  # noqa: BLE001
                r['upload_ok'] = False
                up += f' | index.json FAILED ({e.__class__.__name__}): next month would not see this month in its near-duplicate block'
        wl = ([f"BRAIN WINNERS: {len(wn['winners'])} shadow file(s) -> {pre}winners/ (Lane B commits each unchanged as research/brain/winners/<id>.json for a gated train), "
               f"{len(wn['not_shadowable'])} passed but not shadowable (v1); forward holdout + shadow before Ahmed"] if wn else ['BRAIN WINNERS: none'])
        return chr(10).join(head + lines + [up] + wl + [tg, 'BRAIN DASHBOARD ROWS (studies.csv):', BR.rows_csv(studies).rstrip(), 'BRAIN DASHBOARD ROWS (brain_queue.csv):',
                                                       BR.rows_csv(queue).rstrip()]), r
    except Exception as e:  # noqa: BLE001
        import traceback
        tb = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return chr(10).join(head + [f'BRAIN: NOT AVAILABLE / STOPPED at {where} ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(tb)[:600]}']), None


def _entry_checks(D, raw, grid0, folds, cfg, slip, guard_fn, log):
    """MONTHLY_ENTRY_CHECKS (report only): Ahmed's entry checks 1-3 on the brain's control book (window 0 / seed 7, F0x). Pinned like the brain (PIT + exclusion + END_MS), else NOT RUN."""
    import brain as BR
    import lab4_research as LB
    import s1rm1_research as S1
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS) and not cfg.get('brain_test_unpinned'):
        return f'ENTRY CHECKS: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    fut = _pseries_futures(D, grid0, cfg, log)
    n_h = int(D['hidx'].max()) + 1
    ctx = LB.context(D, raw, grid0, n_h)
    c0 = BR.build_window(0, BR.SEEDS[0], ctx, D, raw, grid0, TIER_USD, slip or S1.STRESS_DEFAULT, _brain_wf(D, cfg, guard_fn), fut, SRp.STAB_STEP_H)
    split_h, _hc = BR.split_of(expected_halves(folds, grid0), folds, grid0)
    scan_months = max(0, split_h - int(folds[0][0])) / (24 * 30.44)
    out = []
    if cfg.get('entry_checks'):
        lines, _cells = BR.entry_checks(c0, ctx, split_h, scan_months)
        out += lines
    if cfg.get('entry_checks2'):                                        # the same control book (built once), the new descriptive looks of 2026-12-09
        lines2, _cells2 = BR.entry_checks2(c0, ctx, D, raw, grid0, split_h, scan_months, log=log, stress=slip or S1.STRESS_DEFAULT)
        out += lines2
    return chr(10).join(out)


def _gpanel(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_GPANEL (report only): the G-PANEL study (gpanel.run_gpanel). Pinned like the brain (PIT + exclusion + END_MS), else NOT RUN. The control and the arm see the same rows, windows, seeds
    and costs; the arm has the 12 extra columns. Returns the report text."""
    import brain as BR
    import gpanel as GP
    import lab4_research as LB
    import s1rm1_research as S1
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'G-PANEL: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    n_h = int(D['hidx'].max()) + 1
    panel = GP.panel_hourly(raw, grid0, n_h, (pit or {}).get('member'), TIER_USD)
    D2 = GP.augment(D, panel)
    fut = _pseries_futures(D, grid0, cfg, log)
    ctx = LB.context(D, raw, grid0, n_h)
    gain = {}
    wf_ctl, wf_arm = _brain_wf(D, cfg, guard_fn), _brain_wf(D2, cfg, guard_fn, gain=gain)

    def wf_shuf(i):
        rng = np.random.default_rng(20261209 + i)
        D3 = dict(D2, RL=np.asarray(D2['RL'])[rng.permutation(len(D2['RL']))], RS=np.asarray(D2['RS'])[rng.permutation(len(D2['RS']))])
        return _brain_wf(D3, cfg, guard_fn)
    lines, _res = GP.run_gpanel(D, D2, ctx, raw, grid0, folds, TIER_USD, slip or S1.STRESS_DEFAULT, wf_ctl, wf_arm, wf_shuf, expected_halves(folds, grid0), fut, S1.N_WINDOWS,
                                SRp.STAB_STEP_H, BR.SEEDS, gain_arm=gain, log=log)
    return chr(10).join(lines)


def _s0feat(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_S0FEAT (report only): the two frozen S0 feature studies (s0feat.run_study: S0 + per-coin funding, S0 without the market-wide columns) against one control. Pinned like the
    brain (PIT + exclusion + END_MS), else NOT RUN. Downloads only the monthly fundingRate files (checksummed, cached next to the futarchive). Returns the report text."""
    import brain as BR
    import futarchive as FA
    import futures_data as FD
    import lab4_research as LB
    import pseries_research as PS
    import s0feat as SF
    import s1rm1_research as S1
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'S0 FEATURE STUDIES: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    keep = SF.keep_idx(D['feats'])                                          # fail before any download
    n_h = int(D['hidx'].max()) + 1
    src = cfg.get('pseries_fut_source')                                     # tests only: (listing, load)
    mapping = PS.futures_mapping(list(D['coins']), src[0] if src else FD.list_symbols())
    syms = sorted({s for v in mapping.values() for s in v})
    items = [x for x in FA.plan(syms, [], int(grid0) - SF.WARM_DAYS * SF.DAY_MS, int(cfg['end_ms'])) if x[0] == 'funding']
    cache = cfg.get('futarchive_dir') or os.path.join(os.path.dirname(os.path.abspath(cfg['workdir'])), 'futarchive')
    st = FA.fetch(items, cache, time_limit_s=cfg.get('futarchive_hours', 4) * 3600, get=cfg.get('futarchive_get'), log=log)
    if st['bad'] or st['stopped_by_time']:
        raise JobError('s0feat', f"funding files incomplete: {st['bad']} checksum failure(s), stopped by time: {bool(st['stopped_by_time'])} (NEEDS DECISION)")
    funding = {}
    for _ds, key, _fb in items:
        if st['by_key'].get(key) in ('ok', 'cached', 'repaired'):
            funding.setdefault(key.split('/')[-2], []).append(SF.read_zip(os.path.join(cache, *key.split('/'))))
    funding = {s: a[np.argsort(a[:, 0], kind='stable')] for s, a in ((s, np.concatenate(v)) for s, v in funding.items())}
    holes = FA.holes(st['by_key'])
    head = [f"FUNDING DATA: {len(funding)} of {len(syms)} contracts have files ({sum(1 for c in D['coins'] if any(s in funding for s in mapping.get(c, [])))} of {len(D['coins'])} coins); "
            f"new {st['ok']}, cached {st['cached']}, not published {st['missing']}; {len(holes)} missing month(s) inside a coin's history (kept missing)"]
    log(head[0])
    mats = SF.funding_panel(list(D['coins']), funding, mapping, raw, (pit or {}).get('member'), grid0, n_h)
    D2 = SF.augment(D, mats)
    del mats
    fut = _pseries_futures(D, grid0, cfg, log)
    ctx = LB.context(D, raw, grid0, n_h)
    wf_ctl, wf_fund, wf_abl = _brain_wf(D, cfg, guard_fn), _brain_wf(D2, cfg, guard_fn), _brain_wf(D, cfg, guard_fn, feat_idx=keep)

    def wf_shuf(i):
        rng = np.random.default_rng(SF.R0_SEED + i)
        D3 = dict(D2, RL=np.asarray(D2['RL'])[rng.permutation(len(D2['RL']))], RS=np.asarray(D2['RS'])[rng.permutation(len(D2['RS']))])
        return _brain_wf(D3, cfg, guard_fn)
    lines, _res = SF.run_study(D, D2, ctx, raw, grid0, folds, TIER_USD, slip or S1.STRESS_DEFAULT, wf_ctl, wf_fund, wf_abl, wf_shuf, expected_halves(folds, grid0), fut, S1.N_WINDOWS,
                               SRp.STAB_STEP_H, BR.SEEDS, funding=funding, mapping=mapping, log=log)
    return chr(10).join(head + lines)


def _select(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_SELECT (report only): the factor-aware selection study (selpace.run_study: three entry-choice rules against one control). Pinned like the brain, else NOT RUN."""
    import brain as BR
    import lab4_research as LB
    import s1rm1_research as S1
    import selpace as SP
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'FACTOR-AWARE SELECTION: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    if not SP.PREREG_FROZEN and not cfg.get('brain_test_unpinned'):
        return 'FACTOR-AWARE SELECTION: NOT RUN - the prereg is still a DRAFT (selpace.PREREG_FROZEN is not set)'
    n_h = int(D['hidx'].max()) + 1
    fut = _pseries_futures(D, grid0, cfg, log)
    ctx = LB.context(D, raw, grid0, n_h)
    lines, _res = SP.run_study(D, ctx, raw, grid0, folds, TIER_USD, S1.STRESS_DEFAULT, _brain_wf(D, cfg, guard_fn), expected_halves(folds, grid0), fut, S1.N_WINDOWS,
                               SRp.STAB_STEP_H, BR.SEEDS, log=log)
    return chr(10).join(lines)


def _funding_events(coins, mapping, cache, grid0, end_ms):
    """{coin: float64 [n, 2] (time ms, rate)} of the plain (first) contract that has funding files in the cache; reads the cache only (no download). Coins without a file are absent."""
    import futarchive as FA
    import s0feat as SF
    syms = sorted({s for v in mapping.values() for s in v})
    items = [x for x in FA.plan(syms, [], int(grid0) - SF.WARM_DAYS * SF.DAY_MS, int(end_ms)) if x[0] == 'funding']
    per = {}
    for _ds, key, _fb in items:
        path = os.path.join(cache, *key.split('/'))
        if os.path.isfile(path):
            per.setdefault(key.split('/')[-2], []).append(SF.read_zip(path))
    ev = {s: np.concatenate(v)[:, [0, 2]].astype(np.float64) for s, v in per.items() if v}
    ev = {s: a[np.argsort(a[:, 0], kind='stable')] for s, a in ev.items()}
    out = {}
    for c in coins:
        for s in mapping.get(c, []):
            if s in ev and len(ev[s]):
                out[c] = ev[s]
                break
    return out


def _posfilter(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_POSFILTER / MONTHLY_EDGESTRATA (report only): posfilter.run_study (I-020: three positioning filters against one control, NET of funding) with the edge-strata report (Part A)
    on the control's window 0 / seed 7. Reads the derivatives + funding archive CACHE only (no download; the futarchive stage fills it). Pinned like the brain, else NOT RUN."""
    import brain as BR
    import derivs as DV
    import edgestrata as ES
    import futures_data as FD
    import lab4_research as LB
    import posfilter as PF
    import pseries_research as PS
    import s1rm1_research as S1
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'POSITIONING FILTER: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    n_h = int(D['hidx'].max()) + 1
    src = cfg.get('pseries_fut_source')                                     # tests only: (listing, load)
    mapping = PS.futures_mapping(list(D['coins']), src[0] if src else FD.list_symbols())
    cache = cfg.get('futarchive_dir') or DV.cache_dir_of(cfg['workdir'])
    events = _funding_events(list(D['coins']), mapping, cache, grid0, cfg['end_ms'])
    head = [f"FUNDING IN THE SIMULATION: {len(events)} of {len(D['coins'])} coins have funding files in the cache (read only, nothing downloaded); the control and every arm are charged funding"]
    log(head[0])
    if not events:
        return chr(10).join(head + ['POSITIONING FILTER: NOT TESTABLE - no funding file in the cache'])
    lo_h = cfg['warmup_days'] * 24
    t0 = time.time()
    panel = PF.row_panel(D, mapping, cache, grid0, lo_h, log=log)
    head.append(f"DERIVATIVES PANEL: built once for {int((np.asarray(D['hidx']) >= lo_h).sum())} rows in {time.time() - t0:.0f} s; {panel['cov']['coins_with_data']} of {panel['cov']['coins']} coins have a derivatives file")
    log(head[-1])
    fut = _pseries_futures(D, grid0, cfg, log)
    ctx = LB.context(D, raw, grid0, n_h)
    prev = SRp.set_funding(events)
    try:
        hook = (lambda c: ES.report(c, D['hidx'])) if cfg.get('edgestrata') else None
        lines, _res = PF.run_study(D, ctx, raw, grid0, folds, TIER_USD, slip or S1.STRESS_DEFAULT, _brain_wf(D, cfg, guard_fn), fut, S1.N_WINDOWS, SRp.STAB_STEP_H, BR.SEEDS, panel, lo_h,
                                   time_limit_s=cfg.get('posfilter_hours', 8) * 3600, edge_hook=hook, log=log)
    finally:
        SRp.set_funding(prev)
    return chr(10).join(head + lines)


def _coinsel(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_COINSEL (report only): coinsel.run_study (Test 0: S0's coin against random coins of the same hour; Stage A: five ranking signals). Pinned like the brain, else NOT RUN.
    Downloads only the monthly fundingRate and premiumIndex files (checksummed, cached next to the futarchive)."""
    import brain as BR
    import coinsel as CS
    import futarchive as FA
    import futures_data as FD
    import lab4_research as LB
    import pseries_research as PS
    import s0feat as SF
    import s1rm1_research as S1
    import spot_report as SRp
    import train_futures as T
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'COIN SELECTION: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    n_h = int(D['hidx'].max()) + 1
    src = cfg.get('pseries_fut_source')                                     # tests only: (listing, load)
    mapping = PS.futures_mapping(list(D['coins']), src[0] if src else FD.list_symbols())
    syms = sorted({s for v in mapping.values() for s in v})
    items = FA.plan(syms, [], int(grid0) - SF.WARM_DAYS * SF.DAY_MS, int(cfg['end_ms']))
    cache = cfg.get('futarchive_dir') or os.path.join(os.path.dirname(os.path.abspath(cfg['workdir'])), 'futarchive')
    st = FA.fetch(items, cache, time_limit_s=cfg.get('futarchive_hours', 4) * 3600, get=cfg.get('futarchive_get'), log=log)
    if st['bad'] or st['stopped_by_time']:
        raise JobError('coinsel', f"funding / premium files incomplete: {st['bad']} checksum failure(s), stopped by time: {bool(st['stopped_by_time'])} (NEEDS DECISION)")
    funding, premium = {}, {}
    for key, res in sorted(st['by_key'].items()):
        if res not in ('ok', 'cached', 'repaired'):
            continue
        parts = key.split('/')
        if 'fundingRate' in parts:
            funding.setdefault(parts[-2], []).append(SF.read_zip(os.path.join(cache, *parts)))
        elif 'premiumIndexKlines' in parts:
            premium.setdefault(parts[-3], []).append(CS.read_premium_zip(os.path.join(cache, *parts)))
    funding = {s: a[np.argsort(a[:, 0], kind='stable')] for s, a in ((s, np.concatenate(v)) for s, v in funding.items())}
    premium = {s: a[np.argsort(a[:, 0], kind='stable')] for s, a in ((s, np.concatenate(v)) for s, v in premium.items())}
    head = [f"FUNDING / PREMIUM DATA: funding for {len(funding)}, premium for {len(premium)} of {len(syms)} contracts; new {st['ok']}, cached {st['cached']}, not published {st['missing']}; "
            f"{len(FA.holes(st['by_key']))} missing month(s) inside a coin's history (kept missing)"]
    log(head[0])
    fund_sum24 = SF.funding_panel(list(D['coins']), funding, mapping, raw, pit and pit.get('member'), grid0, n_h)['fund_sum24']
    prem24 = CS.premium_matrix(list(D['coins']), premium, mapping, grid0, n_h)
    del funding, premium
    fut = _pseries_futures(D, grid0, cfg, log)
    ctx = LB.context(D, raw, grid0, n_h)
    lines, _res = CS.run_study(D, ctx, raw, grid0, folds, TIER_USD, S1.STRESS_DEFAULT, _brain_wf(D, cfg, guard_fn), expected_halves(folds, grid0), fut, S1.N_WINDOWS, SRp.STAB_STEP_H,
                               BR.SEEDS, fund_sum24, prem24, dict(T.PARAMS, num_threads=cfg['threads']), T.ROUNDS, cfg['warmup_days'] * 24, log=log)
    return chr(10).join(head + lines)


def _wf_calib30(D, cfg, guard_fn):
    """_brain_wf with the calib30 threshold policy (committee.py's report arm T): (shift_h, seed, keep, s_gate) -> (signals, folds, fold info)."""
    import committee as CM
    import train_futures as T
    lo_h = cfg['warmup_days'] * 24
    end_h = int(D['hidx'].max()) + 1

    def wf_fn(shift_h, seed, keep, s_gate):
        f = W.make_folds(lo_h + int(shift_h), end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        params = dict(T.PARAMS, num_threads=cfg['threads'])
        if seed is not None:
            params['seed'] = int(seed)
        tr, info = T.run_walk_forward(D, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='calib30', calib_days=CM.CALIB_DAYS, log=lambda *a: None, keep=keep, abs_score=True)
        return tr, f, info
    wf_fn.lo_h = lo_h
    return wf_fn


def _committee(D, raw, grid0, folds, cfg, slip, guard_fn, log, pit):
    """MONTHLY_COMMITTEE (report only): committee.run_study. Pinned like the brain, else NOT RUN."""
    import committee as CM
    import s1rm1_research as S1
    import spot_report as SRp
    if not (cfg.get('pit_universe') and cfg.get('pit_exclude') and cfg.get('end_ms') == S1.PINNED_END_MS and pit) and not cfg.get('brain_test_unpinned'):
        return f'SEED COMMITTEE: NOT RUN - pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true and MONTHLY_END_MS={S1.PINNED_END_MS} (the brain control)'
    fut = _pseries_futures(D, grid0, cfg, log)
    lines, _res = CM.run_study(D, raw, grid0, folds, TIER_USD, S1.STRESS_DEFAULT, _brain_wf(D, cfg, guard_fn), _wf_calib30(D, cfg, guard_fn), expected_halves(folds, grid0), fut,
                               S1.N_WINDOWS, SRp.STAB_STEP_H, log=log)
    return chr(10).join(lines)


def _brain(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, wd, s3=None):
    """Research brain v1 (report only): runs the verified frozen ideas of cfg['brain_month'] on PIT + the exclusion. Writes RESULTS.txt, summary.json and the dashboard rows to
    <workdir>/out/brain/<month>/. Returns (text, results or None). Never raises."""
    import brain as BR
    import s1rm1_research as S1
    if s3 is None:
        s3 = _bucket_from_env()
    if cfg.get('brain_auto'):
        return _brain_auto(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, wd, s3)
    month = cfg.get('brain_month') or ''
    if not month:
        return 'BRAIN: NOT RUN - MONTHLY_BRAIN_MONTH (YYYY-MM of a frozen month under research/autopilot/) is not set', None
    try:
        want_end = BR.month_end_ms(month)
    except BR.BrainStop as e:
        return f'BRAIN: NOT RUN - MONTHLY_BRAIN_MONTH {month!r}: {e}', None
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == want_end and bool(cfg.get('pit_exclude')) and int(cfg.get('stability_windows', 0)) == S1.N_WINDOWS
    if not pinned and not cfg.get('brain_test_unpinned'):
        return (f'BRAIN: NOT RUN - the templates pin MONTHLY_PIT_UNIVERSE=true, MONTHLY_PIT_EXCLUDE=true, MONTHLY_END_MS={want_end} (month {month}) and MONTHLY_STABILITY_WINDOWS={S1.N_WINDOWS}'), None
    if s3 is not None:                                                  # a month runs once (the auto path has the same guard): a second look at the same confirmation segment is never silent
        try:
            done_b = s3.get(f'{BRAIN_PREFIX}{month}/summary.json')
        except Exception:  # noqa: BLE001
            done_b = None
        if done_b:
            return f'BRAIN: NOT RUN - {month} already has results in the bucket ({BRAIN_PREFIX}{month}/summary.json); a month runs once', None
    ok, bad = BR.verify_month(month, ledger_path=cfg.get('brain_ledger') or BR.LEDGER, months_dir=cfg.get('brain_dir') or BR.MONTHS)
    head = [f'BRAIN {month}: {len(ok)} idea(s) verified' + ('' if not bad else ' | REFUSED: ' + ' / '.join(bad))]
    if not ok:
        return chr(10).join(head + ['BRAIN: NOT RUN - no verified idea']), None
    wf_fn = _brain_wf(D, cfg, guard_fn)
    try:
        fut = _pseries_futures(D, grid0, cfg, log)
    except Exception as e:  # noqa: BLE001
        return chr(10).join(head + [f'BRAIN: NOT AVAILABLE (the futures listing / volume could not be loaded: {e.__class__.__name__}: {str(e)[:160]})']), None
    try:
        import spot_report as SRp
        r, lines = st.run('brain', BR.run_month, month, ok, D, raw, grid0, folds, TIER_USD, slip or S1.STRESS_DEFAULT, wf_fn, expected_halves(folds, grid0), fut,
                          max(int(cfg.get('stability_windows', 0)), 1), SRp.STAB_STEP_H, log=log)
        tg, summ, studies, queue = BR.report(r, ok, [dict(family='-', params=None, reason=b) for b in bad], time.strftime('%Y-%m-%d', time.gmtime()))
        out = os.path.join(wd, 'out', 'brain', month)
        files = {'RESULTS.txt': chr(10).join(head + lines).encode('utf-8'), 'summary.json': json.dumps(summ, indent=1, sort_keys=True, default=str).encode('utf-8'),
                 'studies_rows.csv': BR.rows_csv(studies).encode('utf-8'), 'brain_queue_rows.csv': BR.rows_csv(queue).encode('utf-8')}
        for name, data in files.items():
            _atomic(os.path.join(out, name), data)
        r['out_dir'] = out
        up = _brain_upload(s3, month, files, log)
        lines = lines + [up]
        return chr(10).join(head + lines + [tg, 'BRAIN DASHBOARD ROWS (studies.csv):', BR.rows_csv(studies).rstrip(), 'BRAIN DASHBOARD ROWS (brain_queue.csv):', BR.rows_csv(queue).rstrip()]), r
    except Exception as e:  # noqa: BLE001
        import traceback
        where = [x.strip() for x in traceback.format_exc().splitlines() if x.strip().startswith('File') and 'site-packages' not in x][-3:]
        return chr(10).join(head + [f'BRAIN: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]} | at: {" / ".join(where)[:600]}']), None


def _s0l(D, raw, grid0, folds, cfg, slip, guard_fn, st, log):
    """The S0L stage (report only, PREREG_S0L_LABEL): returns (text, results or None). Never raises; XR.STOP_SLIP_R is restored."""
    import s0l_research as S0
    import train_futures as T
    lo_h = cfg['warmup_days'] * 24

    def wf_fn(Dx, params, y_clip):
        g = {}
        tr, info = T.run_walk_forward(Dx, folds, lo_h, params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, gain=g, y_clip=y_clip)
        return tr, info, g

    def wf_shift_fn(Dx, shift_h, params, y_clip):
        f = W.make_folds(lo_h + int(shift_h), int(D['hidx'].max()) + 1, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
        if not f:
            raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
        tr, _info = T.run_walk_forward(Dx, f, lo_h + int(shift_h), params, T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None, y_clip=y_clip)
        return tr, f
    pinned = bool(cfg.get('pit_universe')) and cfg.get('end_ms') == S0.PINNED_END_MS
    if not pinned and not cfg.get('s0l_test_unpinned'):                   # the pre-registered inputs (PREREG_S0L section 4); tests only may run it on a synthetic world
        return f'S0L: NOT RUN - the pre-registered inputs are MONTHLY_PIT_UNIVERSE=true and MONTHLY_END_MS={S0.PINNED_END_MS}', None
    if pinned and int(cfg.get('stability_windows', 0)) != S0.N_WINDOWS:                # criterion 8 is ">= 6 of 8": any other count would make the verdict silently NO EVIDENCE
        return f'S0L: NOT RUN - the pre-registered run has MONTHLY_STABILITY_WINDOWS={S0.N_WINDOWS} (got {cfg.get("stability_windows")})', None
    try:
        r, lines = st.run('s0l', S0.run_s0l, D, raw, grid0, folds, cfg, TIER_USD, slip or S0.STRESS_DEFAULT, wf_fn, wf_shift_fn, expected_halves(folds, grid0),
                          n_windows=max(int(cfg.get('stability_windows', 0)), 1), log=log, a0_info=D.get('wf_info'),
                          expect=S0.A0_EXPECT if pinned else None)
        return chr(10).join(lines), r
    except Exception as e:  # noqa: BLE001
        return f'S0L: NOT AVAILABLE / STOPPED ({e.__class__.__name__}): {str(e)[:1500]}', None
    finally:
        XR.STOP_SLIP_R = slip


def wf_shifted(D, cfg, shift_h, guard_fn=None):
    """The same walk-forward as wf_run with the training start and every fold boundary moved `shift_h` hours later (report-only stability windows). Returns (signals, folds). Does not touch D."""
    import train_futures as T
    lo_h = cfg['warmup_days'] * 24 + int(shift_h)
    end_h = int(D['hidx'].max()) + 1
    folds = W.make_folds(lo_h, end_h, int(cfg['wf_min_train_days'] * 24), int(cfg['wf_test_days'] * 24))
    if not folds:
        raise JobError('wf', f'not enough data for a shifted walk-forward fold (shift {shift_h} h)')
    tr, _info = T.run_walk_forward(D, folds, lo_h, dict(T.PARAMS, num_threads=cfg['threads']), T.ROUNDS, guard_fn=guard_fn, thr_policy='train_q95', log=lambda *a: None)
    return tr, folds


def expected_halves(folds, grid0_ms):
    out = set()
    for t_lo, t_hi in folds:
        for hh in range(int(t_lo), int(t_hi), 24):
            t = pd.Timestamp(int(grid0_ms) + hh * HOUR_MS, unit='ms')
            out.add(f'{t.year}H{1 if t.month <= 6 else 2}')
    return sorted(out)


def summarize(res, info, span_h, halves=None):
    r = res[TIER_USD]
    t = r['taken']
    h = lambda s: {'n': int(s['n']), 'mean_R': None if not s['n'] or s['mean'] != s['mean'] else round(float(s['mean']), 4)}      # noqa: E731
    return {'n': int(t['n']), 'mean_R': round(float(t['mean']), 4), 'se_R': round(float(t['se']), 4), 'win_pct': round(float(t['win']) * 100, 1), 'pf': round(float(t['pf']), 3),
            'max_dd_realised_pct': round(float(r['maxdd']) * 100, 2), 'max_dd_mtm_pct': round(float(r['maxdd_mtm']) * 100, 2),
            'calmar': round(float(r['ret'] / abs(r['maxdd_mtm'])), 3) if r['maxdd_mtm'] else None, 'return_pct': round(float(r['ret']) * 100, 1),
            'trades_per_month': round(float(t['per_month']), 1), 'by_half': {k: (h(r['by_half'][k]) if k in r['by_half'] else {'n': 0, 'mean_R': None}) for k in (halves or sorted(r['by_half']))}, 'long_short': {k: h(v) for k, v in r['by_side'].items()},
            'folds': [{k: i.get(k) for k in ('fold', 'thr_L', 'thr_S', 'signal_rate', 'signals', 'train_rows', 'test_rows')} for i in info], 'span_h': int(span_h)}


def format_wf_report(summary, meta_line):
    L = ['=== T1.5 SPOT xs1-ref WALK-FORWARD REPORT ===', meta_line,
         f"train_q95 thresholds, purge>={PURGE_H}h, quarterly folds, vol24 >= {TIER_USD / 1e6:.0f}M$ tier, portfolio cap {W.CAP}, risk {W.RISK_PCT * 100:.2f}%/trade, label cost 0.0008",
         f"PORTFOLIO n={summary['n']} meanR={summary['mean_R']:+.3f} SE={summary['se_R']:.3f} win={summary['win_pct']:.0f}% PF={summary['pf']:.2f} /mo={summary['trades_per_month']:.1f} "
         f"maxDD={summary['max_dd_realised_pct']:+.1f}% maxDD(MTM)={summary['max_dd_mtm_pct']:+.1f}% return={summary['return_pct']:+.0f}% Calmar={summary['calmar']}",
         'by half: ' + ' | '.join(f"{k}: n={v['n']} {v['mean_R']}" for k, v in summary['by_half'].items()),
         'long/short: ' + ' | '.join(f"{k}: n={v['n']} {v['mean_R']}" for k, v in summary['long_short'].items()),
         'folds: ' + ' | '.join(f"{f['fold'] + 1}: thrL {f['thr_L']:.3f} thrS {f['thr_S']:.3f} rate {f['signal_rate']}" for f in summary['folds'])]
    return '\n'.join(L)


# ------------------------------------------------------------------------------------------------ 4 final fit (train.py recipe, exactly)
def fit_window_idx(D, end_ms, years=YEARS, upto_ms=None):
    """train.py: tr = D[(time >= end - years*365d) & (time < end - 48h)].iloc[::3]  (global stride over the coin-ordered rows). upto_ms restricts D to rows <= it
    first (gate a re-creates the champion's data cut)."""
    tms = D['tms']
    ok = (tms >= end_ms - int(years * 365) * DAY_MS) & (tms < end_ms - PURGE_H * HOUR_MS)
    if upto_ms is not None:
        ok &= tms <= upto_ms
    return np.nonzero(ok)[0][::3]


def fit_models(D, idx, feats, threads, rounds=None, seed=None):
    import lightgbm as lgb
    import train_futures as T
    params = dict(T.PARAMS, num_threads=threads)
    if seed is not None:                                   # seedvariants.py only: the LightGBM seed is the one thing that changes; None = the recipe unchanged (seed 7)
        params['seed'] = int(seed)
    out = {}
    for side in 'LS':
        y = D['R' + side][idx].clip(-2, 2.2)
        m = lgb.train(params, lgb.Dataset(D['X'][idx], y, feature_name=list(feats)), rounds or T.ROUNDS)      # named columns: a column-order mismatch on the bot side cannot go unnoticed
        out[side] = (m, float(np.quantile(m.predict(D['X'][idx]), 0.95)))
    return out


# ------------------------------------------------------------------------------------------------ descriptive: the LIVE setup on the walk-forward signals
LIVE_RISKS = (0.0035, 0.0025)             # the live risk per trade (0.35 % since 2026-11-19; was 1.0 % before) and the research convention (0.25 %)


def live_setup_report(D, raw, grid0_ms, span_h, risks=LIVE_RISKS):
    """DESCRIPTIVE, never part of a verdict: the walk-forward signals (tier vol24 >= 5M$) traded the way the live bot trades them - plan TP1 (all at 1R), cap 5, one position per coin,
    c2 (the 4th / 5th same-direction position at HALF size) - simulated bar by bar on the raw spot bars with the label cost (limit legs get no maker rebate), compounding equity at the
    live risk (0.35 % per trade) and at 0.25 %: mean R per trade, realised-close maxDD and mark-to-market maxDD in EQUITY %, with and without c2. The bot's equity stop is a
    drawdown of the account, so these are the numbers to read against it."""
    tr = D.get('wf_signals')
    if tr is None:
        return {'error': 'no walk-forward signals'}
    m = np.asarray(tr['vol']) >= TIER_USD
    h, cid, side, score = (np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'score'))
    n_sig = len(h)
    R, hold = np.full(n_sig, np.nan), np.zeros(n_sig, np.int64)
    paths = [None] * n_sig
    coins = D['coins']
    for j in np.unique(cid):
        a = raw[coins[int(j)]]
        t = a[:, 0]
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        for k in np.nonzero(cid == j)[0]:
            ts = int(grid0_ms) + int(h[k]) * HOUR_MS
            i = int(np.searchsorted(t, ts))
            if i >= len(t) or int(t[i]) != ts or i + XR.MAXB + 1 >= len(t) or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            r = XR.simulate(o, hi, lo, cl, i, atr[i], int(side[k]), XR.PLANS['TP1'])
            R[k], hold[k], paths[k] = r['R'], r['hold'], r['path']
    ok = np.isfinite(R)
    ix = np.nonzero(ok)[0]
    taken = XR.portfolio(h[ix], cid[ix], hold[ix], score[ix], side[ix])
    tk = ix[taken]
    w = XR.same_direction_weights(h[tk], hold[tk], side[tk], cid=cid[tk], score=score[tk])
    months = max(span_h / 730.5, 1e-9)
    st = XR._stats(R[tk])
    out = {'plan': 'TP1', 'cap': W.CAP, 'signals_in_tier': int(n_sig), 'signals_simulated': int(ok.sum()), 'n': int(len(tk)), 'trades_per_month': round(len(tk) / months, 1),
           'mean_R': round(st['mean'], 4), 'se_R': round(st['se'], 4), 'win_pct': round(st['win'] * 100, 1), 'c2_half_size_trades': int((w < 1).sum()), 'by_risk': {}}
    for risk in risks:
        row = {}
        for label, wt in (('c2_on', w), ('c2_off', None)):
            ret, dd = XR.equity(h[tk], hold[tk], R[tk], risk, weight=wt)
            mtm = XR.mtm_maxdd(h[tk], hold[tk], R[tk], [paths[k] for k in tk], risk, weight=wt)
            row[label] = {'return_pct': round(ret * 100, 1), 'maxdd_realised_pct': round(dd * 100, 2), 'maxdd_mtm_pct': round(mtm * 100, 2)}
        out['by_risk'][f'{risk * 100:g}%'] = row
    return out


def format_live_setup(r):
    if 'error' in r:
        return 'LIVE SETUP (descriptive): ' + r['error']
    L = [f"LIVE SETUP (descriptive, not a verdict): the walk-forward signals (vol24 >= {TIER_USD / 1e6:.0f}M$) traded like the live bot: plan {r['plan']}, cap {r['cap']}, one position per coin, label cost; "
         f"{r['n']} trades ({r['trades_per_month']}/month), mean R {r['mean_R']:+.3f} (SE {r['se_R']:.3f}), win {r['win_pct']:.0f} %, c2 halved {r['c2_half_size_trades']} of them"]
    for risk, row in r['by_risk'].items():
        for label in ('c2_on', 'c2_off'):
            x = row[label]
            L.append(f"  risk {risk} per trade, {label.replace('_', ' ')}: return {x['return_pct']:+.1f} %, maxDD realised {x['maxdd_realised_pct']:.1f} %, MTM maxDD {x['maxdd_mtm_pct']:.1f} % (equity %; the bot's equity stop is 15 %)")
    return '\n'.join(L)


# ------------------------------------------------------------------------------------------------ descriptive: ONE decision table (plans x risk x c2) for the live spot setup
DT_PLANS = ('TP1', 'TP2', 'TP3', 'CURRENT')
DT_RISKS = (0.0025, 0.0035, 0.005, 0.0075, 0.01)
STOP_FRACTION = 0.85                       # the bot's EQUITY_STOP_PCT = 15 %: equity (wallet + unrealised) BELOW 85 % of the BASELINE (the equity at the switch to CONFIRM/AUTO or /reset_baseline)


def mtm_curve(h, hold, R, paths, risk, weight=None):
    """The mark-to-market equity curve of exit_research.mtm_maxdd (same construction, one value per hour from t0), returned instead of only its drawdown: (t0, equity array, start = 1.0)."""
    h, hold, R = np.asarray(h, dtype=np.int64), np.asarray(hold, dtype=np.int64), np.asarray(R, dtype=np.float64)
    w = np.ones(len(R)) if weight is None else np.asarray(weight, dtype=np.float64)
    t0, t1 = int(h.min()) + 1, int((h + hold).max())
    n = t1 - t0 + 1
    unreal, logf = np.zeros(n), np.zeros(n)
    for i in range(len(R)):
        p = paths[i]
        e = int(h[i]) + 1
        for k in range(len(p) - 1):
            idx = e + k - t0
            if 0 <= idx < n:
                unreal[idx] += w[i] * p[k]
        logf[int(h[i] + hold[i]) - t0] += np.log(max(1.0 + risk * w[i] * R[i], 1e-9))
    return t0, np.exp(np.cumsum(logf)) * (1.0 + risk * unreal)


def stop_events(t0, eq, grid0_ms, floor=STOP_FRACTION, dd=0.15):
    """When the bot's equity stop would FIRST have fired (equity below `floor` x the starting baseline) and when the drawdown from the running peak first exceeded `dd`."""
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    when = lambda k: time.strftime('%Y-%m-%d', time.gmtime((int(grid0_ms) + (t0 + int(k)) * HOUR_MS) / 1000))      # noqa: E731
    below = np.nonzero(eq < floor)[0]
    deep = np.nonzero(eq / peak - 1.0 < -dd)[0]
    return dict(min_equity_vs_start_pct=round(float(eq.min() - 1.0) * 100, 1), stop_first=when(below[0]) if len(below) else None, dd15_first=when(deep[0]) if len(deep) else None)


def plan_stats_safe(R, w):
    """REPORT ONLY (EXIT_PLAN_STATS): n, win % (R > 0), mean R, median R of the TAKEN trades of one plan, plus the c2-size-weighted mean R (sum(w*R)/sum(w)). Same trades as the table's n and mean R. Can never raise:
    on any failure it returns {'error': ...} so the decision table and the publish path are untouched."""
    try:
        R = np.asarray(R, dtype=np.float64)
        w = np.asarray(w, dtype=np.float64)
        if not len(R) or len(w) != len(R):
            return {'error': 'no trades' if not len(R) else 'weights do not match the trades'}
        return {'n': int(len(R)), 'win_pct': round(float((R > 0).mean()) * 100, 1), 'mean_R': round(float(R.mean()), 4), 'median_R': round(float(np.median(R)), 4),
                'mean_R_c2_weighted': round(float((w * R).sum() / w.sum()), 4)}
    except Exception as e:  # noqa: BLE001
        return {'error': f'{e.__class__.__name__}: {str(e)[:120]}'}


def format_exit_plan_stats(r):
    """The EXIT_PLAN_STATS block (report only). Never raises: a failure prints one line and nothing else changes."""
    try:
        L = ["EXIT_PLAN_STATS (report only; the SAME taken trades as the decision table above: cap 5, one position per coin, label cost, no maker rebate). n | win % (R > 0) | mean R | median R are PER TRADE and do NOT include the c2 halving "
             "(c2 only scales the size of the 4th/5th same-direction trade; it cannot change a trade's R) and do not depend on the risk per trade; 'mean R c2-weighted' = sum(w*R)/sum(w) with the c2 sizes (c2 on). "
             "The table's 'c2 off' rows are the live setup (c2 off); every c2-off row has these n / win / mean / median."]
        for p, pl in r['plans'].items():
            s = pl.get('stats') or {'error': 'missing'}
            if 'error' in s:
                L.append(f"  {p:<7} stats unavailable: {s['error']}")
                continue
            L.append(f"  {p:<7} n={s['n']} | win {s['win_pct']:.1f} % | mean R {s['mean_R']:+.3f} | median R {s['median_R']:+.3f} | mean R c2-weighted {s['mean_R_c2_weighted']:+.3f}")
        L.append("c2 OFF at risk 0.35 % (the live setting; rows repeated from the table above):")
        for p, pl in r['plans'].items():
            c = pl['cells']['c2_off|0.35%']
            L.append(f"  {p:<7} c2 off risk 0.35%: return {c['return_pct']:+.1f} % | MTM maxDD {c['maxdd_mtm_pct']:.1f} % | worst vs start {c['min_equity_vs_start_pct']:+.1f} % | STOP first {c['stop_first'] or 'never'} | DD>15 % from peak first {c['dd15_first'] or 'never'}")
        return chr(10).join(L)
    except Exception as e:  # noqa: BLE001
        return f"EXIT_PLAN_STATS unavailable: {e.__class__.__name__}: {str(e)[:120]}"


def decision_table(D, raw, grid0_ms, span_h, plans=DT_PLANS, risks=DT_RISKS, pit_last=None, halves=None):
    """DESCRIPTIVE, never part of a verdict: ONE table for the live spot setup (the walk-forward signals of the xs1 recipe, tier vol24 >= 5M$, cap 5, one position per coin), for each exit plan
    (TP1, TP2, TP3, CURRENT), c2 on and off, and each risk per trade: compounded return, MTM maxDD in EQUITY %, the worst equity against the START (the bot measures its 15 % stop from the baseline,
    not from the peak), the date that stop would first have fired, and the date the drawdown from the running peak first exceeded 15 %. Plan legs get no maker rebate; label cost in every R. pit_last = {symbol: open time of the pair's last REAL bar} of a PIT run: the CURRENT plan then also gets the Gate-0 block (forced closes of dead pairs, S-5 / S-30)."""
    tr = D.get('wf_signals')
    if tr is None:
        return {'error': 'no walk-forward signals'}
    m = np.asarray(tr['vol']) >= TIER_USD
    h, cid, side, score = (np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'score'))
    n_sig = len(h)
    R = {p: np.full(n_sig, np.nan) for p in plans}
    hold = {p: np.zeros(n_sig, np.int64) for p in plans}
    paths = {p: [None] * n_sig for p in plans}
    forced = np.zeros(n_sig, dtype=bool)                 # CURRENT only: the 48 h time exit falls AFTER the pair's last real bar (a delisted pair: closed at the last close)
    entry_pad = np.zeros(n_sig, dtype=bool)              # CURRENT only: the ENTRY bar is already padding (must stay empty: the last real bar is not an executable entry)
    R0 = np.full(n_sig, np.nan)                          # CURRENT only: R under the FROZEN convention (no stop slippage) when a STRESS is set; the Gate-0 cut-offs are judged on it
    expo = np.zeros(n_sig)                               # R value of a 100 % move at that forced close (fraction closed * exit price / (SL_ATR * ATR))
    coins = D['coins']
    for j in np.unique(cid):
        a = raw[coins[int(j)]]
        last_real = (pit_last or {}).get(coins[int(j)])
        t = a[:, 0]
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        for k in np.nonzero(cid == j)[0]:
            ts = int(grid0_ms) + int(h[k]) * HOUR_MS
            i = int(np.searchsorted(t, ts))
            if i >= len(t) or int(t[i]) != ts or i + XR.MAXB + 1 >= len(t) or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            for p in plans:
                r = XR.simulate(o, hi, lo, cl, i, atr[i], int(side[k]), SR.PLANS[p])
                R[p][k], hold[p][k], paths[p][k] = r['R'], r['hold'], r['path']
                if p == 'CURRENT':
                    R0[k] = XR.simulate(o, hi, lo, cl, i, atr[i], int(side[k]), SR.PLANS[p], stop_slip=0.0)['R'] if XR.STOP_SLIP_R else r['R']
                if p == 'CURRENT' and last_real is not None and int(t[i + 1]) > last_real:
                    entry_pad[k] = True
                if p == 'CURRENT' and last_real is not None and r.get('tfrac', 0.0) > 0 and int(t[i + r['hold']]) > last_real:
                    forced[k], expo[k] = True, r['tfrac'] * cl[i + r['hold']] / (XR.SL_ATR * atr[i])
    months = max(span_h / 730.5, 1e-9)
    out = {'signals_in_tier': int(n_sig), 'plans': {}}
    for p in plans:
        ok = np.isfinite(R[p])
        ix = np.nonzero(ok)[0]
        taken = XR.portfolio(h[ix], cid[ix], hold[p][ix], score[ix], side[ix])
        tk = ix[taken]
        wc2 = XR.same_direction_weights(h[tk], hold[p][tk], side[tk], cid=cid[tk], score=score[tk])
        st = XR._stats(R[p][tk])
        pl = {'n': int(len(tk)), 'trades_per_month': round(len(tk) / months, 1), 'mean_R': round(st['mean'], 4), 'c2_half_size_trades': int((wc2 < 1).sum()), 'cells': {}}
        pl['stats'] = plan_stats_safe(R[p][tk], wc2)
        if p == 'CURRENT':
            try:
                import pit_universe as PU
                pl['gate0'] = PU.gate0_block(R0[tk], forced[tk], expo[tk], h[tk], grid0_ms, halves, entry_pad[tk])
                if XR.STOP_SLIP_R:
                    pl['gate0_stress'] = PU.gate0_block(R[p][tk], forced[tk], expo[tk], h[tk], grid0_ms, halves, entry_pad[tk])
            except Exception as e:  # noqa: BLE001
                pl['gate0'] = {'error': f'{e.__class__.__name__}: {str(e)[:120]}'}
        for c2name, w in (('c2_on', wc2), ('c2_off', None)):
            for risk in risks:
                ret, dd = XR.equity(h[tk], hold[p][tk], R[p][tk], risk, weight=w)
                t0, eq = mtm_curve(h[tk], hold[p][tk], R[p][tk], [paths[p][k] for k in tk], risk, w)
                mtm = float(np.min(eq / np.maximum.accumulate(np.r_[1.0, eq])[1:] - 1.0))
                cell = {'return_pct': round(ret * 100, 1), 'maxdd_realised_pct': round(dd * 100, 2), 'maxdd_mtm_pct': round(mtm * 100, 2)}
                cell.update(stop_events(t0, eq, grid0_ms))
                pl['cells'][f'{c2name}|{risk * 100:g}%'] = cell
        out['plans'][p] = pl
    return out


def format_decision_table(r):
    if 'error' in r:
        return 'DECISION TABLE (descriptive): ' + r['error']
    L = [f"DECISION TABLE (descriptive, not a verdict) - the LIVE SPOT setup: the xs1 walk-forward signals (vol24 >= {TIER_USD / 1e6:.0f}M$, {r['signals_in_tier']} signals), cap 5, one position per coin, label cost, plan legs without maker rebate. "
         "Per cell: compounded return | MTM maxDD in equity % (peak to trough) | worst equity vs the START | the date the bot's 15 % stop (equity below 85 % of the START baseline) would FIRST have fired | the date the drawdown from the PEAK first exceeded 15 %."]
    for p, pl in r['plans'].items():
        L.append(f"-- plan {p}: {pl['n']} trades ({pl['trades_per_month']}/month), mean R {pl['mean_R']:+.3f}, c2 halves {pl['c2_half_size_trades']} of them --")
        for key, c in pl['cells'].items():
            c2name, risk = key.split('|')
            stop = c['stop_first'] if c['stop_first'] else 'never'
            dd15 = c['dd15_first'] if c['dd15_first'] else 'never'
            L.append(f"  {p:<7} {c2name.replace('_', ' '):<6} risk {risk:>5}: return {c['return_pct']:+8.1f} % | MTM maxDD {c['maxdd_mtm_pct']:6.1f} % | worst vs start {c['min_equity_vs_start_pct']:+6.1f} % | STOP first {stop} | DD>15 % from peak first {dd15}"
                     + ('  <-- crosses the 15 % stop' if c['stop_first'] else ''))
    try:
        L.append(format_exit_plan_stats(r))
    except Exception as e:  # noqa: BLE001      # belt and braces: the block is report-only and must never reach the publish path
        L.append(f"EXIT_PLAN_STATS unavailable: {e.__class__.__name__}")
    return chr(10).join(L)


# ------------------------------------------------------------------------------------------------ 5 gates
def load_champion(champion_dir):
    """The xs1-ref champion artifact (committed under research/champion/xs1-ref by tools/champion_from_backup.py, or CHAMPION_DIR). None when absent/invalid."""
    import lightgbm as lgb
    meta = _json(os.path.join(champion_dir, 'meta.json'))
    if not (isinstance(meta, dict) and meta.get('feature_set') == FEATURE_SET and isinstance(meta.get('features'), list) and meta.get('trained_at')):
        return None
    try:
        import challenger_pack as CP
        CP.validate_models_in_child(champion_dir, len(meta['features']))              # LightGBM ABORTS the process on a damaged model file: look at it in a child first
        return dict(meta=meta, L=lgb.Booster(model_file=os.path.join(champion_dir, 'model_L.txt')), S=lgb.Booster(model_file=os.path.join(champion_dir, 'model_S.txt')))
    except Exception:  # noqa: BLE001
        return None


def _spearman(a, b):
    if len(a) < 10:
        return float('nan')
    ra, rb = pd.Series(a).rank().to_numpy(), pd.Series(b).rank().to_numpy()
    return float(np.corrcoef(ra, rb)[0, 1])


def gate_a(D, champion, threads=GATE_THREADS):
    """RECIPE CONTROL: re-fit the champion's own window with the job's code and compare with the champion artifact (rows, thresholds, prediction rank correlation).
    The thread count is pinned and recorded (LightGBM determinism)."""
    meta = champion['meta']
    end_c = ts_ms(meta['trained_at'])
    idx = fit_window_idx(D, end_c, upto_ms=end_c)
    feats_ok = D['feats'] == meta['features']
    if not len(idx) or not feats_ok:
        return dict(ok=False, reason='no rows in the champion window' if not len(idx) else 'feature list differs from the champion', threads=threads)
    fit = fit_models(D, idx, meta['features'], threads)
    tail = np.nonzero((D['tms'] > end_c - 30 * DAY_MS) & (D['tms'] <= end_c))[0]
    if len(tail) > 100_000:
        tail = tail[:: max(1, len(tail) // 100_000)]
    corr = {s: _spearman(fit[s][0].predict(D['X'][tail]), champion[s].predict(D['X'][tail])) for s in 'LS'}
    rows_diff = abs(len(idx) - int(meta.get('train_rows', 0))) / max(int(meta.get('train_rows', 1)), 1)
    thr_diff = {s: abs(fit[s][1] - float(meta['thr_' + s])) / max(abs(float(meta['thr_' + s])), 1e-9) for s in 'LS'}
    n_coins, champ_coins = len(D['coins']), meta.get('coins')
    coins_ok = champ_coins is None or abs(n_coins - int(champ_coins)) <= COINS_TOL
    ok = rows_diff <= TRAIN_ROWS_TOL and all(v <= THR_TOL for v in thr_diff.values()) and all(c >= 0.99 for c in corr.values()) and coins_ok
    return dict(ok=bool(ok), threads=threads, coins=n_coins, champion_coins=champ_coins, coins_ok=bool(coins_ok), train_rows=int(len(idx)), champion_train_rows=int(meta.get('train_rows', 0)), rows_diff=round(rows_diff, 5),
                thr_diff={k: round(v, 5) for k, v in thr_diff.items()}, rank_corr={k: round(v, 5) for k, v in corr.items()},
                tolerances=dict(rows=TRAIN_ROWS_TOL, thr=THR_TOL, rank_corr=0.99), last_data_time=str(pd.Timestamp(D['tms'].max(), unit='ms')))


def windowed_parity(raw, D, bars=2500, n=3, back=100):
    """REPORT ONLY (never gates): the live bot computes features on the last WINDOW_BARS (2500) candles; training uses the full history. For a few coins, features at the bar
    `back` hours before the end computed on a 2500-bar window ending there vs the full-history row: the largest absolute differences per feature."""
    feats = D['feats']
    base = [f for f in feats if f not in F.XS_FEATURES]
    out = {}
    btc_full = raw[BTC]
    for s in list(raw)[:n]:
        a = raw[s]
        k = len(a) - back
        t_star = int(a[k, 0])
        if k < bars:
            continue
        bt = btc_full[btc_full[:, 0] <= t_star][-bars:]
        win = F.coin_features(to_frame(a[k - bars + 1:k + 1]), F.btc_frame(to_frame(bt)), with_labels=False)
        row_w = win.iloc[-1]
        j = D['coins'].index(s)
        sel = np.nonzero((D['cid'] == j) & (D['tms'] == t_star))[0]
        if not len(sel):
            continue
        full = D['X'][sel[0]]
        for f in base:
            v, w = float(full[feats.index(f)]), float(row_w[f])
            if np.isfinite(v) and np.isfinite(w):
                out[f] = max(out.get(f, 0.0), abs(v - w) / max(1.0, abs(v)))
    return {'max_rel_diff': round(max(out.values()), 6) if out else None, 'features_over_1e-3': sorted(f for f, d in out.items() if d > 1e-3), 'coins_checked': n}


def gate_b(D, xs_in, xs, feats, lo_h=0, raw=None):
    """FEATURE PARITY (train/serve skew): the cross-sectional columns of the latest hour from the FULL history == the way the bot computes them (one row per coin, ranked against the
    fixed reference population: features.cross_sectional_vs_reference, the live function); no +-inf and a bounded NaN share after the warm-up. The 2500-bar window parity is
    reported, not gated."""
    t_all = pd.concat([f['time'].dropna() for f in xs_in.values()])
    counts = t_all.value_counts()
    cand = counts[counts >= max(2, int(0.5 * len(xs_in)))]
    last = cand.index.max() if len(cand) else None
    mism = mism_ref = checked = 0
    if last is not None:
        rows = {s: f[f['time'] == last] for s, f in xs_in.items() if (f['time'] == last).any()}
        single = F.cross_sectional(rows)
        live = F.cross_sectional_vs_reference(rows, rows)
        for s in single:
            full = xs[s][xs[s]['time'] == last]
            if len(full) == 1 and len(single[s]) == 1:
                b = full.drop(columns='time').to_numpy(float)
                checked += 1
                mism += int(not np.allclose(single[s].drop(columns='time').to_numpy(float), b, rtol=0, atol=1e-12, equal_nan=True))
                mism_ref += int(not np.allclose(live[s].drop(columns='time').to_numpy(float), b, rtol=0, atol=1e-9, equal_nan=True))
    X = D['X'][D['hidx'] >= lo_h]                                    # after the warm-up period: the features must be complete there
    sample = X[:: max(1, len(X) // 200_000)]
    inf = bool(np.isinf(sample).any())
    nan_share = float(np.isnan(sample).mean(axis=0).max()) if len(sample) else 1.0
    out = dict(ok=bool(checked > 0 and mism == 0 and mism_ref == 0 and not inf and nan_share <= MAX_NAN_SHARE), xs_hour=str(last), xs_coins_checked=checked, xs_mismatches=mism,
               xs_vs_reference_mismatches=mism_ref, has_inf=inf, max_nan_share=round(nan_share, 4))
    if raw is not None:
        try:
            out['windowed_2500_report_only'] = windowed_parity(raw, dict(D, feats=feats))
        except Exception as e:  # noqa: BLE001
            out['windowed_2500_report_only'] = {'error': e.__class__.__name__}
    return out


def gate_c(D, idx, end_ms, folds=None, lo_h=0):
    """NO LOOKAHEAD: (1) the final fit - every training row's 48 h label window ends before the cut (train.py: time < end - 48 h); (2) the walk-forward - for EVERY fold the
    training rows (the same mask run_walk_forward builds) end at least 48 h before the test fold starts."""
    import train_futures as T
    last_train = int(D['tms'][idx].max()) if len(idx) else 0
    fit_ok = bool(len(idx) and last_train + PURGE_H * HOUR_MS <= end_ms)
    wf_ok, worst = True, None
    for t_lo, t_hi in (folds or []):
        m = np.nonzero((D['hidx'] >= lo_h) & T.purged_train_mask(D['hidx'], t_lo, t_hi) & (D['hidx'] < t_lo))[0]
        if len(m):
            gap = int(t_lo) - int(D['hidx'][m].max())
            worst = gap if worst is None else min(worst, gap)
            wf_ok &= gap > PURGE_H
    return dict(ok=bool(fit_ok and wf_ok), fit_ok=fit_ok, wf_purge_ok=bool(wf_ok), min_hours_train_end_to_test_start=worst, folds_checked=len(folds or []),
                last_train_time=str(pd.Timestamp(last_train, unit='ms')) if len(idx) else None, embargo_hours=PURGE_H)


RATE_RATIO = (0.5, 2.0)                   # gate d: the new model's signal rate must be within 0.5x - 2x of the CHAMPION's on the SAME rows
RATE_MIN_CHAMPION = 0.01                  # a champion rate below 1 % on those rows: the ratio is meaningless, the rate check is skipped and only reported


def gate_d(D, fit, champion, end_ms):
    """SANITY of the new fit: finite thresholds; the signal rate compared with the CHAMPION's rate on the SAME newest rows (the last ~4 days: features exist, labels do not, so they
    are out of sample for the fit; the last 30 labelled days when there are too few); rank correlation with the champion on the last 30 days.
    CHANGED after the first dry run (2026-11-19): the first version required an ABSOLUTE band [2.5 %, 10 %] on the newest 96 h and failed a healthy refit in a quiet regime (new
    model 2.1 % on the newest 96 h, 11.7 % over 30 days, rank correlation 0.91 / 0.85) - the band measures the market regime, not the model. The new rule compares with the
    champion on identical rows: ratio within 0.5x - 2x; if the champion's own rate there is < 1 % the check is skipped and the numbers are reported. Without a champion
    (which already stops publication) the old absolute band is only reported."""
    thr_ok = all(np.isfinite(fit[s][1]) for s in 'LS')
    tail = np.nonzero((D['tms'] > end_ms - 30 * DAY_MS) & (D['V'] >= TIER_USD))[0]
    out = dict(thr_L=fit['L'][1], thr_S=fit['S'][1], rows_30d=int(len(tail)))
    if not len(tail):
        return dict(ok=False, hard_ok=False, sanity_warn=True, reason='no rows in the last 30 days', **out)
    pL, pS = fit['L'][0].predict(D['X'][tail]), fit['S'][0].predict(D['X'][tail])
    rate30 = float(np.mean((pL >= fit['L'][1]) | (pS >= fit['S'][1])))
    X_rate, thr_rows, source = D['X'][tail], None, 'last 30 labelled days (in sample)'
    new_rate = rate30
    if 'Xt' in D:
        sel = np.nonzero(D['Vt'] >= TIER_USD)[0]
        if len(sel) >= MIN_TAIL_ROWS:
            X_rate, source = D['Xt'][sel], f'newest {TAIL_HOURS} h, unlabelled (out of sample), {len(sel)} rows'
            tL, tS = fit['L'][0].predict(X_rate), fit['S'][0].predict(X_rate)
            new_rate = float(np.mean((tL >= fit['L'][1]) | (tS >= fit['S'][1])))
            out['rows_tail'] = int(len(sel))
    corr = champ_rate = ratio = None
    rate_check, rate_ok = 'absolute band (no champion; reported only)', True
    if champion is not None:
        corr = {s: _spearman(p, champion[s].predict(D['X'][tail])) for s, p in (('L', pL), ('S', pS))}
        cL, cS = champion['L'].predict(X_rate), champion['S'].predict(X_rate)
        champ_rate = float(np.mean((cL >= float(champion['meta']['thr_L'])) | (cS >= float(champion['meta']['thr_S']))))
        if champ_rate < RATE_MIN_CHAMPION:
            rate_check = f'skipped: the champion\'s own rate on these rows is {champ_rate * 100:.2f} % (< {RATE_MIN_CHAMPION * 100:.0f} %); numbers reported'
        else:
            ratio = new_rate / champ_rate
            rate_ok = bool(RATE_RATIO[0] <= ratio <= RATE_RATIO[1])
            rate_check = f'ratio to the champion on the same rows {ratio:.2f}x (allowed {RATE_RATIO[0]}x - {RATE_RATIO[1]}x)'
    corr_ok = corr is None or all(c >= RANK_CORR_FLOOR for c in corr.values())
    ok = thr_ok and rate_ok and corr_ok
    # DECIDED 2026-11-23 (design note, "d_sanity is warning-only"): only the thresholds being finite is a HARD condition (a defect); a signal-rate ratio outside 0.5x-2x or a rank correlation below the floor is regime
    # sensitivity (two dry runs failed it in opposite directions) and sets `sanity_warn`, which is published, never blocks. `ok` keeps its old meaning (all three) for the reports.
    return dict(ok=bool(ok), hard_ok=bool(thr_ok), sanity_warn=bool(not (rate_ok and corr_ok)), warning_only=True, signal_rate=round(new_rate, 4), signal_rate_source=source, champion_signal_rate_same_rows=None if champ_rate is None else round(champ_rate, 4),
                rate_ratio_to_champion=None if ratio is None else round(ratio, 3), rate_check=rate_check, signal_rate_30d_in_sample=round(rate30, 4),
                absolute_band_reported_only=SIGNAL_BAND, rank_corr_champion=None if corr is None else {k: round(v, 4) for k, v in corr.items()}, rank_corr_floor=RANK_CORR_FLOOR, **out)


# ------------------------------------------------------------------------------------------------ 6 verdict
def recipe_ok(summary, gates, reference):
    """D1: gates a-c pass and gate d's HARD part (finite thresholds); gate d's rate / rank-correlation checks are WARNING-ONLY since 2026-11-23 (criteria.sanity_warn), mean R > 0, MTM maxDD no worse than the reference recipe numbers + 1 point (null when there is no reference: first run), >= 4 of 5
    half-years positive (all but one when fewer exist)."""
    halves = [v['mean_R'] if v['n'] else None for v in summary['by_half'].values()]        # an EMPTY half-year is not positive
    n_pos = sum(1 for m in halves if m is not None and m > 0)
    need = 4 if len(halves) >= 5 else max(len(halves) - 1, 1)
    sanity = gates.get('d_sanity') or {}
    crit = {'gates_pass': bool(all(g.get('hard_ok', g.get('ok')) for g in gates.values())), 'sanity_warn': bool(sanity.get('sanity_warn', False)), 'mean_R_positive': bool(summary['mean_R'] > 0),
            'mtm_maxdd_vs_reference': None if not reference else bool(summary['max_dd_mtm_pct'] >= reference['max_dd_mtm_pct'] - REF_DD_SLACK_PT),
            'half_years_positive': {'n_pos': n_pos, 'n_total': len(halves), 'need': need, 'ok': bool(n_pos >= need)}}
    ok = crit['gates_pass'] and crit['mean_R_positive'] and crit['mtm_maxdd_vs_reference'] is not False and crit['half_years_positive']['ok']
    return {'verdict': 'pass' if ok else 'fail', 'criteria': crit, 'reference': reference, 'first_run': reference is None}


def sanity_numbers(gates):
    """The numbers behind gate d's warning (published with the package whether or not it warned)."""
    d = gates.get('d_sanity') or {}
    return {k: d.get(k) for k in ('signal_rate', 'signal_rate_source', 'champion_signal_rate_same_rows', 'rate_ratio_to_champion', 'rate_check', 'rank_corr_champion', 'rank_corr_floor', 'signal_rate_30d_in_sample')}


def sanity_text(ok_block, gates):
    """One clear sentence for the research chat when gate d warned ('' when it did not)."""
    if not ok_block['criteria'].get('sanity_warn'):
        return ''
    n = sanity_numbers(gates)
    rc = n['rank_corr_champion'] or {}
    return (f"SANITY WARNING (gate d, warning-only: does not block publishing): new-model signal rate {n['signal_rate']} vs champion {n['champion_signal_rate_same_rows']} on the same rows "
            f"(ratio {n['rate_ratio_to_champion']}, allowed {RATE_RATIO[0]}-{RATE_RATIO[1]}), rank corr L {rc.get('L')} / S {rc.get('S')} (floor {n['rank_corr_floor']}). Regime sensitivity until shadow shows otherwise; promotion is unchanged (shadow minimums + two-tap /promote).")


def evidence_block(summary, gates, ok_block, provenance):
    crit = ok_block.get('criteria') or {}
    hy = crit.get('half_years_positive') or {}
    return {'verdict': ok_block['verdict'], 'half_years_pass': hy.get('n_pos'), 'half_years_total': hy.get('n_total'),        # A76: the fields /promote check 7 reads for a refit; copied from the refit's own recipe_ok, additive only
            'dd_not_worse': True if crit.get('mtm_maxdd_vs_reference') is True else (False if crit.get('mtm_maxdd_vs_reference') is False else None),      # None = no reference yet (first run) = not passing
            'schema': 1, 'embargo_hours': PURGE_H, 'purged': True, 'evidence_kind': 'refit', 'policy': 'train_q95', 'tier_usd': TIER_USD, 'summary': summary, 'recipe_ok': ok_block,
            'sanity_warn': bool(ok_block['criteria'].get('sanity_warn')), 'sanity': sanity_numbers(gates),
            'superiority': {'verdict': 'n/a', 'reason': 'same-recipe refit: the walk-forward difference to the champion recipe is 0 by construction (judged in shadow)'},
            'gates': gates, 'provenance': provenance}


# ------------------------------------------------------------------------------------------------ 7 publish
def version_id(trained_at, package_hash):
    return 'spot-' + pd.Timestamp(trained_at).strftime('%Y%m%d') + '-' + FEATURE_SET + '-' + package_hash[:8]


def upload(s3, version, package, manifest_bytes, latest_bytes, log):
    """package + manifest first, `latest.json` LAST. Railway Buckets give ONE full-access key pair (no write-only keys), but the job never reads
    back: each PUT's ETag is checked against the md5 of what was sent when the store returns one; the bot re-verifies the sha256 of what it downloads."""
    import hashlib
    for key, data in ((f'spot/{version}/package.tar.gz', package), (f'spot/{version}/manifest.json', manifest_bytes)):
        s3.put(key, data)
        log(f'  uploaded {key} ({len(data)} bytes, sha256 {SP.sha(data)[:12]})')
    s3.put('spot/latest.json', latest_bytes)
    log(f'  committed spot/latest.json -> {version}')
    return hashlib.md5(package).hexdigest()


# ------------------------------------------------------------------------------------------------ the whole job
def run_monthly(cfg, loader=SD.load_symbol, s3=None, notify=None, log=print, budget=None):
    """Returns dict(status, ...). status: published | unpublished_worse | no_champion | dry_run_ok | failed. Never raises for a job-level failure (alerts instead)."""
    import train_futures as T
    wd = cfg['workdir']
    os.makedirs(wd, exist_ok=True)
    notify = notify or (lambda text: None)
    st = Stages(log)
    guard_fn = lambda w: T.guard(cfg['max_rss_mb'], w)       # noqa: E731
    state = _json(os.path.join(wd, 'state.json'), {}) or {}
    now = time.time()
    if state.get('rate_limited_until', 0) > now:
        msg = f"monthly retrain NOT started: the spot REST API asked us to wait until {time.strftime('%Y-%m-%d %H:%M', time.gmtime(state['rate_limited_until']))} UTC; champion unchanged"
        notify(msg)
        return dict(status='failed', stage='fetch', error='rate limited earlier')
    stage = 'start'
    slip = cfg.get('stop_slip_r', 0.0) if cfg.get('report_only') else 0.0       # a stress sensitivity of the DESCRIPTIVE cells: never in a run that can publish
    XR.STOP_SLIP_R = slip
    try:
        symbols = coin_list(cfg)
        if cfg.get('pit_universe') and not cfg.get('report_only'):
            raise JobError('start', 'MONTHLY_PIT_UNIVERSE is only allowed in a MONTHLY_REPORT_ONLY run: a published model is never trained on the research universe')
        champion = load_champion(cfg['champion_dir'])
        import config as _config                                       # read-only: the bundled model's feature list (train.py does the same)
        bundled = _json(os.path.join(_config.BUNDLED_MODEL_DIR, 'meta.json'), {}) or {}
        feats = champion['meta']['features'] if champion else base_features(bundled.get('features', [])) + list(F.XS_FEATURES)
        stage = 'fetch'
        budget = budget or SD.RestBudget()
        pit, pit_text = None, ''
        if cfg.get('pit_universe'):
            import pit_universe as PU
            raw, grid0, skipped, pit = st.run('fetch', PU.fetch_pit, cfg, log, guard_fn, None, PU.N_POP, symbols)
            pit_text = PU.report_text(pit, symbols)
            log(pit_text)
        else:
            raw, grid0, skipped = st.run('fetch', fetch_all, cfg, symbols, loader, budget, log, guard_fn)
        text_fa = ''
        if cfg.get('futarchive'):
            if not cfg.get('report_only'):
                raise JobError('start', 'MONTHLY_FUTARCHIVE_FETCH is only allowed in a MONTHLY_REPORT_ONLY run')
            stage = 'futarchive'
            try:
                text_fa, _fa = st.run('futarchive', _futarchive, raw, grid0, cfg, log)
            except JobError:
                raise
            except Exception as e:  # noqa: BLE001
                text_fa = f'FUTARCHIVE: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
            log(text_fa)
        stage = 'build'
        D, xs_in, xs = st.run('build', build_dataset, raw, feats, grid0, guard_fn, pit['member'] if pit else None)
        D['feats'] = feats
        log(f'  rows {len(D["tms"])}, coins {len(raw)}, features {len(feats)}')
        stage = 'wf'
        res, info, span_h, folds = st.run('wf', wf_run, D, grid0, cfg, log, guard_fn)
        summary = summarize(res, info, span_h, expected_halves(folds, grid0))
        try:
            live = st.run('live_setup', live_setup_report, D, raw, grid0, span_h)
        except Exception as e:  # noqa: BLE001
            live = {'error': f'{e.__class__.__name__}: {str(e)[:120]}'}
        log(format_live_setup(live))
        if cfg.get('report_only'):
            try:
                table = st.run('decision_table', lambda: decision_table(D, raw, grid0, span_h, pit_last=(pit['last_bar_ms'] if pit else None), halves=expected_halves(folds, grid0)))
            except Exception as e:  # noqa: BLE001
                table = {'error': f'{e.__class__.__name__}: {str(e)[:120]}'}
            text_table = format_decision_table(table)
            try:
                g0 = table['plans']['CURRENT']['gate0']
                import pit_universe as PU
                text_table += chr(10) + (PU.format_gate0(g0, 'PIT' if pit else 'SV') + ((chr(10) + PU.format_gate0(table['plans']['CURRENT']['gate0_stress'], 'STRESS ' + ('PIT' if pit else 'SV')).replace('GATE0_JSON', 'GATE0_STRESS_JSON')) if 'gate0_stress' in table['plans']['CURRENT'] else '') if 'error' not in g0 else f"GATE 0 NUMBERS: NOT AVAILABLE ({g0['error']})")
            except Exception as e:  # noqa: BLE001
                text_table += chr(10) + f'GATE 0 NUMBERS: NOT AVAILABLE ({e.__class__.__name__})'
            log(text_table)
            text_eqs, eqs = '', None
            if cfg.get('eqstop_study'):
                try:
                    import spot_report as SRp
                    eqs = st.run('eqstop', SRp.equity_stop_study, D, raw, grid0, folds, TIER_USD, slip or SRp.EQS_STRESS_DEFAULT, halves=expected_halves(folds, grid0))
                    text_eqs = chr(10).join(SRp.fmt_equity_stop(eqs))
                except Exception as e:  # noqa: BLE001
                    text_eqs = f'EQUITY-STOP FREQUENCY (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_eqs)
            text_sr, srs = '', None
            if cfg.get('stoprules'):
                try:
                    import stoprules as SRU
                    srs = st.run('stoprules', SRU.stoprules_study, D, raw, grid0, folds, TIER_USD, slip or 0.03)
                    text_sr = chr(10).join(SRU.fmt_study(srs))
                except Exception as e:  # noqa: BLE001
                    text_sr = f'STOP-RULE NUMBERS (report only): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_sr)
            text_s0l, s0l = '', None
            if cfg.get('s0l'):
                text_s0l, s0l = _s0l(D, raw, grid0, folds, cfg, slip, guard_fn, st, log)
                log(text_s0l)
            text_b1, b1 = '', None
            if cfg.get('batch1_pit'):
                try:
                    import batch1_pit as B1P
                    import s0l_research as S0
                    pinned = bool(pit) and cfg.get('end_ms') == S0.PINNED_END_MS
                    b1, text_b1 = st.run('batch1', B1P.run_batch1, D, raw, grid0, span_h, folds, TIER_USD, slip or B1P.STRESS_DEFAULT, table, log=log, guard_fn=guard_fn, pit=bool(pit),
                                         expect=B1P.A0_EXPECT if pinned else None)
                except Exception as e:  # noqa: BLE001
                    text_b1 = f'BATCH 1 ON PIT: NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:200]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_b1)
            text_ps, ps = '', None
            if cfg.get('pseries'):
                try:
                    text_ps, ps = _pseries(D, raw, grid0, folds, cfg, slip, guard_fn, st, log)
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_ps)
            text_s1, s1r = '', None
            if cfg.get('s1rm1'):
                try:
                    text_s1, s1r = _s1rm1(D, raw, grid0, folds, cfg, slip, guard_fn, st, log)
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_s1)
            text_rm, rmr = '', None
            if cfg.get('rmodel'):
                try:
                    text_rm, rmr = _rmodel(D, raw, grid0, folds, cfg, slip, guard_fn, st, log)
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_rm)
            text_lb, lbr = '', None
            if cfg.get('exitmodel') or cfg.get('i001'):
                try:
                    text_lb, lbr = _lab4(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, pit)
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_lb)
            text_br, brr = '', None
            if cfg.get('brain'):
                try:
                    text_br, brr = _brain(D, raw, grid0, folds, cfg, slip, guard_fn, st, log, wd, s3)
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_br)
            text_ec = ''
            if cfg.get('entry_checks') or cfg.get('entry_checks2'):
                try:
                    text_ec = st.run('entry_checks', _entry_checks, D, raw, grid0, folds, cfg, slip, guard_fn, log)
                except Exception as e:  # noqa: BLE001
                    text_ec = f'ENTRY CHECKS: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_ec)
            text_wp = ''
            if cfg.get('window_parity'):
                try:
                    import window_parity as WPy
                    text_wp = chr(10).join(st.run('window_parity', lambda: WPy.run_parity(D, raw, load_champion(cfg['champion_dir']), log=log)[0]))
                except Exception as e:  # noqa: BLE001
                    text_wp = f'WINDOW PARITY: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                log(text_wp)
            text_gp = ''
            if cfg.get('gpanel'):
                try:
                    text_gp = st.run('gpanel', _gpanel, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_gp = f'G-PANEL: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_gp)
            text_sf = ''
            if cfg.get('s0feat'):
                try:
                    text_sf = st.run('s0feat', _s0feat, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_sf = f'S0 FEATURE STUDIES: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_sf)
            text_sel = ''
            if cfg.get('select'):
                try:
                    text_sel = st.run('select', _select, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_sel = f'FACTOR-AWARE SELECTION: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_sel)
            text_cs = ''
            if cfg.get('coinsel'):
                try:
                    text_cs = st.run('coinsel', _coinsel, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_cs = f'COIN SELECTION: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_cs)
            text_pf = ''
            if cfg.get('posfilter') or cfg.get('edgestrata'):
                try:
                    text_pf = st.run('posfilter', _posfilter, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_pf = f'POSITIONING FILTER: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_pf)
            text_cm = ''
            if cfg.get('committee'):
                try:
                    text_cm = st.run('committee', _committee, D, raw, grid0, folds, cfg, slip, guard_fn, log, pit)
                except Exception as e:  # noqa: BLE001
                    text_cm = f'SEED COMMITTEE: NOT AVAILABLE / STOPPED ({e.__class__.__name__}: {str(e)[:300]})'
                finally:
                    XR.STOP_SLIP_R = slip
                log(text_cm)
            batch2, text_b2 = {}, ''
            if cfg.get('batch2', True):
                try:
                    import spot_report as SRp
                    batch2, text_b2 = st.run('batch2', SRp.run_batch2, D, raw, grid0, span_h, folds, wd, TIER_USD, log)
                except Exception as e:  # noqa: BLE001
                    text_b2 = f'BATCH 2 (rolling starts / SL variants / funding): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})'
            else:
                text_b2 = 'BATCH 2: skipped (default off; MONTHLY_BATCH2=true runs it)'
            log(text_b2)
            if eqs is not None:
                batch2['eqstop'] = eqs
            if srs is not None:
                batch2['stoprules'] = srs
            if s0l is not None:
                batch2['s0l'] = s0l
            if b1 is not None:
                batch2['batch1_pit'] = b1
            if ps is not None:
                batch2['pseries'] = ps
            if s1r is not None:
                batch2['s1rm1'] = s1r
            if rmr is not None:
                batch2['rmodel'] = rmr
            if lbr is not None:
                batch2['lab4'] = lbr
            if brr is not None:
                batch2['brain'] = brr
            text_attr = ''
            if cfg.get('attr_dump'):
                try:
                    text_attr = st.run('attr', _attr_dump, D, raw, grid0, info, cfg, wd, table)
                except Exception as e:  # noqa: BLE001
                    text_attr = f'P2 ATTRIBUTE DUMP: NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})'
                log(text_attr)
            text_stab = ''
            if int(cfg.get('stability_windows', 0)) > 0 and cfg.get('brain') and not (cfg.get('s0l') or cfg.get('pseries') or cfg.get('s1rm1') or cfg.get('rmodel') or cfg.get('exitmodel') or cfg.get('i001')):
                text_stab = 'STABILITY OVER SHIFTED WINDOWS: not run separately (MONTHLY_BRAIN=true: the brain refits its control on the same shifted windows)'
                log(text_stab)
            elif int(cfg.get('stability_windows', 0)) > 0 and (cfg.get('s0l') or cfg.get('pseries') or cfg.get('s1rm1') or cfg.get('rmodel') or cfg.get('exitmodel') or cfg.get('i001')):
                text_stab = ('STABILITY OVER SHIFTED WINDOWS: not run separately (' + ('MONTHLY_S0L=true: the S0L block refits A0 and A1' if cfg.get('s0l') else ('MONTHLY_PSERIES=true: the P-series block refits its control and arms' if cfg.get('pseries') else ('MONTHLY_S1RM1=true: the S1 / RM1 block refits its control' if cfg.get('s1rm1') else ('MONTHLY_RMODEL=true: the R-model block refits its control' if cfg.get('rmodel') else 'MONTHLY_EXITMODEL / MONTHLY_I001=true: the lab4 block refits its control'))))
                             + ' on the same shifted windows; its A0_k are those windows)')
                log(text_stab)
            elif int(cfg.get('stability_windows', 0)) > 0:
                try:
                    stab, text_stab = st.run('stability', lambda: _stability(D, raw, grid0, cfg, log, guard_fn))
                    batch2['stability'] = stab
                except Exception as e:  # noqa: BLE001
                    text_stab = f'STABILITY OVER SHIFTED WINDOWS (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})'
                log(text_stab)
            digest = ('REPORT ONLY (MONTHLY_REPORT_ONLY=true; no fit, no gates, nothing published)' + (f' - STRESS: {slip:g} R extra stop-market slippage on every stop-loss exit of the simulated cells below (the walk-forward block above is unchanged)' if slip else '') + ': ' + format_wf_report(summary, f'{len(raw)} coins') + chr(10) + format_live_setup(live) + chr(10) + text_table
                      + (chr(10) + text_eqs if text_eqs else '') + (chr(10) + text_sr if text_sr else '') + (chr(10) + text_s0l if text_s0l else '') + (chr(10) + text_b1 if text_b1 else '') + (chr(10) + text_ps if text_ps else '') + (chr(10) + text_s1 if text_s1 else '') + (chr(10) + text_rm if text_rm else '') + (chr(10) + text_lb if text_lb else '') + (chr(10) + text_br if text_br else '') + (chr(10) + text_ec if text_ec else '') + (chr(10) + text_wp if text_wp else '') + (chr(10) + text_gp if text_gp else '') + (chr(10) + text_sf if text_sf else '') + (chr(10) + text_sel if text_sel else '') + (chr(10) + text_cs if text_cs else '') + (chr(10) + text_cm if text_cm else '') + (chr(10) + text_pf if text_pf else '') + (chr(10) + text_fa if text_fa else '') + chr(10) + text_b2 + (chr(10) + text_attr if text_attr else '') + (chr(10) + text_stab if text_stab else '') + (chr(10) + pit_text if pit_text else ''))
            notify(digest)
            return dict(status='report_only', digest=digest, g5=st.rows, live_setup=live, decision_table=table, batch2=batch2, summary=summary)
        stage = 'fit'
        end_ms = int(D['tms'].max())
        idx = fit_window_idx(D, end_ms, cfg['years'])
        fit = st.run('fit', fit_models, D, idx, feats, cfg['threads'])
        stage = 'gates'
        gates = {'a_recipe_control': st.run('gate_a', gate_a, D, champion) if champion else {'ok': False, 'reason': 'no xs1-ref champion artifact (research/champion/xs1-ref or CHAMPION_DIR)'},
                 'b_feature_parity': st.run('gate_b', gate_b, D, xs_in, xs, feats, cfg['warmup_days'] * 24, raw), 'c_no_lookahead': st.run('gate_c', gate_c, D, idx, end_ms, folds, cfg['warmup_days'] * 24),
                 'd_sanity': st.run('gate_d', gate_d, D, fit, champion, end_ms)}
        reference = ({'max_dd_mtm_pct': cfg['ref_mtm_dd_pct'], 'source': 'RECIPE_REF_MTM_DD_PCT'} if cfg.get('ref_mtm_dd_pct') is not None else state.get('reference'))
        stage = 'verdict'
        ok_block = recipe_ok(summary, gates, reference)
        trained_at = str(pd.Timestamp(end_ms, unit='ms'))
        meta = dict(bundled, trained_at=trained_at, train_rows=int(len(idx)), coins=len(raw), features=feats, feature_set=FEATURE_SET, thr_L=fit['L'][1], thr_S=fit['S'][1],
                    recipe=FEATURE_SET, params_threads=cfg['threads'])
        prov = {'code_commit': code_commit(), 'threads': cfg['threads'], 'gate_a_threads': GATE_THREADS, 'window': {'grid_start_ms': int(grid0), 'end_ms': int(cfg['end_ms']), 'last_label_time': trained_at,
                'years': cfg['years'], 'purge_h': PURGE_H}, 'coins': list(raw), 'skipped_coins': skipped, 'rows': int(len(D['tms'])), 'train_rows': int(len(idx)),
                'input_hash': SP.sha(json.dumps([(s, int(len(a)), float(a[:, 4].sum())) for s, a in raw.items()]).encode())}
        wf = evidence_block(summary, gates, ok_block, prov)
        wf['live_setup_descriptive'] = live                          # reported, never part of recipe_ok
        report = format_wf_report(summary, f'trained_at {trained_at}, {len(raw)} coins, {len(idx)} fit rows, threads {cfg["threads"]}, code {prov["code_commit"][:8]}')
        blobs = {'model_L.txt': fit['L'][0].model_to_string().encode(), 'model_S.txt': fit['S'][0].model_to_string().encode(), 'meta.json': SP.dumps(meta), 'wf.json': SP.dumps(wf),
                 'wf_report.txt': report.encode('utf-8')}
        try:                                                             # drift detector reference (feature_ref.py): the fit rows of THIS model; a failure leaves it out (the package stays valid) and is reported
            import feature_ref as FR
            fr_blob = SP.dumps(FR.build(D['X'], idx, feats, {'L': fit['L'][0], 'S': fit['S'][0]}, trained_at))
            SP.check_feature_ref(fr_blob, feats)                         # the SAME strict check build_package applies: a reference it would reject is dropped here, never stops the publish
            blobs['feature_ref.json'] = fr_blob
            log(f'feature_ref.json: included and accepted by spot_pack.check_feature_ref ({len(feats)} features, sha256 {SP.sha(fr_blob)[:16]})')
        except Exception as e:  # noqa: BLE001
            blobs.pop('feature_ref.json', None)
            log(f'feature_ref.json not written ({e.__class__.__name__}: {str(e)[:160]})')
        h8 = SP.sha(b''.join(blobs[n] for n in SP.FILES))
        version = version_id(trained_at, h8)
        package, manifest_bytes, manifest = SP.build_package(blobs, version, evidence_summary={'kind': 'refit', 'recipe_ok': ok_block['verdict'], 'superiority': 'n/a', 'sanity_warn': bool(ok_block['criteria'].get('sanity_warn'))}, provenance=prov)
        out_dir = os.path.join(wd, 'out', version)
        for n, b in blobs.items():
            _atomic(os.path.join(out_dir, n), b)
        _atomic(os.path.join(out_dir, 'g5.json'), json.dumps(st.rows, indent=1))        # timings/RSS stay OUT of the package: the same inputs must give the same bytes
        _atomic(os.path.join(out_dir, 'package.tar.gz'), package)
        _atomic(os.path.join(out_dir, 'manifest.json'), manifest_bytes)
        crit = ok_block['criteria']
        digest = (f"{version}: n {summary['n']} meanR {summary['mean_R']:+.3f} (SE {summary['se_R']:.3f}), MTM maxDD {summary['max_dd_mtm_pct']:+.1f}%, recipe_ok {ok_block['verdict']} "
                  f"(gates {'OK' if crit['gates_pass'] else 'FAILED: ' + ','.join(k for k, g in gates.items() if not g.get('hard_ok', g.get('ok')))}, half-years {crit['half_years_positive']['n_pos']}/"
                  f"{crit['half_years_positive']['n_total']}, vs reference {crit['mtm_maxdd_vs_reference']})" + (chr(10) + sanity_text(ok_block, gates) if crit.get('sanity_warn') else ''))
        log(report)
        log(json.dumps({'gates': gates, 'recipe_ok': ok_block}, default=str)[:3000])
        if not champion:
            notify('monthly retrain: ran WITHOUT a champion artifact (gate a not available) - NOT published. ' + digest)
            return dict(status='no_champion', version=version, digest=digest, g5=st.rows)
        if ok_block['verdict'] != 'pass':
            notify('monthly retrain WORSE / failed its gates - NOT published, files kept on the job volume. ' + digest)
            return dict(status='unpublished_worse', version=version, digest=digest, g5=st.rows)
        if not cfg['publish']:
            notify('monthly retrain DRY RUN OK (MONTHLY_PUBLISH is not true) - nothing uploaded. ' + digest)
            return dict(status='dry_run_ok', version=version, digest=digest, g5=st.rows)
        stage = 'upload'
        client = s3
        if client is None:
            import s3sigv4
            client = s3sigv4.S3Client.from_env()
        prev = state.get('last_published')
        latest = SP.latest_json(version, SP.sha(package), len(package), SP.sha(manifest_bytes), {'kind': 'refit', 'recipe_ok': 'pass', 'superiority': 'n/a', 'sanity_warn': bool(ok_block['criteria'].get('sanity_warn')), 'sanity': sanity_numbers(gates)},
                                previous={'version': prev['version'], 'package_sha256': prev['package_sha256']} if prev else None)
        upload(client, version, package, manifest_bytes, latest, log)
        state['last_published'] = {'version': version, 'package_sha256': SP.sha(package), 'max_dd_mtm_pct': summary['max_dd_mtm_pct'], 'mean_R': summary['mean_R'], 'at': time.time()}
        state.setdefault('reference', {'version': version, 'max_dd_mtm_pct': summary['max_dd_mtm_pct'], 'mean_R': summary['mean_R'], 'source': 'first published run (anchor, never ratcheted)'})
        try:
            _atomic(os.path.join(wd, 'state.json'), json.dumps(state, indent=1))
        except OSError as e:
            notify(f'monthly retrain PUBLISHED {version} but state.json could not be written ({e.__class__.__name__}): the next run will lack the previous/reference numbers')
            return dict(status='published', version=version, digest=digest, g5=st.rows, warning='state not saved', package_path=os.path.join(out_dir, 'package.tar.gz'), package_sha256=SP.sha(package))
        notify('monthly retrain PUBLISHED as a challenger for shadow. ' + digest)
        ship = None
        if cfg.get('seedvariants') and not cfg.get('report_only'):         # run by main() AFTER the marker, the package send and the healthchecks ping (a failure or an OOM kill there changes nothing that was published)
            import seedvariants as SV
            ship = lambda: SV.ship_for_refit_safe(D, idx, feats, meta, fit, cfg, notify, log=log, version=version, guard_fn=guard_fn)      # noqa: E731
        return dict(status='published', ship_variants=ship, version=version, digest=digest, g5=st.rows, package_path=os.path.join(out_dir, 'package.tar.gz'), package_sha256=SP.sha(package))
    except FD.RateLimited as e:
        wait = getattr(e, 'retry_after', None) or (86400 if getattr(e, 'status', None) == 418 else 3600)
        state['rate_limited_until'] = time.time() + min(max(int(wait), 3600), 7 * 86400)         # honour Retry-After (at least an hour, at most a week)
        _atomic(os.path.join(wd, 'state.json'), json.dumps(state, indent=1))
        notify(f'monthly retrain FAILED at {stage}: {e}. Champion unchanged; no new attempt before {time.strftime("%Y-%m-%d %H:%M", time.gmtime(state["rate_limited_until"]))} UTC.')
        return dict(status='failed', stage=stage, error=str(e))
    except BaseException as e:  # noqa: BLE001  (also MemoryGuard): alert, never publish
        msg = f'{e.__class__.__name__}: {e}'
        notify(f'monthly retrain FAILED at {stage}: {msg[:300]}. Champion unchanged; workdir kept.')
        log(f'monthly retrain FAILED at {stage}: {msg}')
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return dict(status='failed', stage=stage, error=msg)
    finally:
        XR.STOP_SLIP_R = 0.0


def split_message(text, limit=3500):
    """Whole lines per message, each at most `limit` characters (a single longer line is cut)."""
    parts, cur = [], ''
    for line in str(text).split(chr(10)):
        line = line[:limit]
        if cur and len(cur) + 1 + len(line) > limit:
            parts.append(cur)
            cur = line
        else:
            cur = line if not cur else cur + chr(10) + line
    if cur:
        parts.append(cur)
    return parts or ['']


def research_chat_set():
    import train_futures as T
    return bool(os.getenv(T.RESEARCH_AUTH_VAR, '') and os.getenv('RESEARCH_CHAT_ID', ''))


CHAT_PARTS_MAX = 12                                          # more 3500-character messages than this: the WHOLE text goes as ONE .txt document (one request) plus a short head message
CHAT_PACE_S = 1.2                                            # pause between messages (Telegram allows about one message a second to one chat and about 20 a minute to a group)


def chat_send(text, auth, chat, post=None, sleep=time.sleep, log=print):
    """Best-effort delivery of a report to the research chat; NEVER raises and NEVER logs the credential (a request error text carries it in the URL: only the error CLASS, the HTTP status
    and Telegram's own `description` are logged). The old sender dropped everything after one exception and ignored HTTP 400 / 401 / 429 silently. Now: each message is checked
    (HTTP 200), a 429 waits `retry_after` (<= 30 s) and retries once, a failed part is logged with its number and the rest still goes out; a long text goes as one document.
    Returns dict(parts, sent, failed (list of 'part i: reason'), as_document)."""
    out = dict(parts=0, sent=0, failed=[], as_document=False)
    try:
        if post is None:
            import requests
            post = requests.post

        def clean(x):
            return str(x).replace(auth, '***')

        def one(method, **kw):
            for attempt in (1, 2):
                files = kw.get('files_factory')
                args = {k: v for k, v in kw.items() if k != 'files_factory'}
                try:
                    r = post(f'https://api.telegram.org/bot{auth}/{method}', timeout=30, **args, **({'files': files()} if files else {}))
                except Exception as e:  # noqa: BLE001
                    return False, e.__class__.__name__
                if r.status_code == 200:
                    return True, ''
                desc, wait = '', 0
                try:
                    j = r.json()
                    desc, wait = clean(j.get('description', ''))[:120], int((j.get('parameters') or {}).get('retry_after', 0) or 0)
                except Exception:  # noqa: BLE001
                    pass
                if r.status_code == 429 and attempt == 1 and 0 < wait <= 30:
                    sleep(wait + 1)
                    continue
                return False, f'HTTP {r.status_code} {desc}'.strip()
            return False, 'gave up'
        parts = split_message(text)
        out['parts'] = len(parts)
        if len(parts) > CHAT_PARTS_MAX:
            import tempfile
            d = tempfile.mkdtemp(prefix='chatsend_')
            fp = os.path.join(d, 'monthly_report.txt')
            with open(fp, 'w', encoding='utf-8') as f:
                f.write(str(text))
            ok, why = one('sendDocument', data={'chat_id': chat, 'caption': (str(text)[:700] + f'\n[full report: {len(parts)} parts as a file]')[:900]},
                          files_factory=lambda: {'document': (os.path.basename(fp), open(fp, 'rb'))})
            if ok:
                out.update(sent=len(parts), as_document=True)
                return out
            out['failed'].append(f'document: {why}')
            parts = parts[:CHAT_PARTS_MAX]                       # fall back to the head of the report
        for i, part in enumerate(parts, 1):
            ok, why = one('sendMessage', data={'chat_id': chat, 'text': part})
            if ok:
                out['sent'] += 1
            else:
                out['failed'].append(f'part {i}/{len(parts)}: {why}')
            if i < len(parts):
                sleep(CHAT_PACE_S)
    except Exception as e:  # noqa: BLE001
        out['failed'].append(f'sender error: {e.__class__.__name__}')
    if out['failed']:
        try:
            log(f"research chat send failed (not retried beyond one 429 wait): sent {out['sent']} of {out['parts']} parts; " + '; '.join(out['failed'][:6]) + f' | text starts: {str(text)[:120]}')
        except Exception:  # noqa: BLE001
            pass
    return out


def telegram_notifier():
    """The JOB's own research bot (never the live bot's token): best effort, no secret in the text or in the log (see chat_send)."""
    import train_futures as T
    auth, chat = os.getenv(T.RESEARCH_AUTH_VAR, ''), os.getenv('RESEARCH_CHAT_ID', '')
    if not (auth and chat):
        return lambda text: print('research chat not configured: ' + text[:300], flush=True)

    def send(text):
        chat_send(text, auth, chat, log=lambda m: print(m, flush=True))
    return send


SEND_MAX_BYTES = 20 * 1024 * 1024                            # Telegram bot sendDocument limit (the package is ~0.5 MB)


def send_published_package(r, cfg, send=None, log=print):
    """After a SUCCESSFUL publish (and after the marker): the verified package.tar.gz to Ahmed's chat, caption = version + sha256, so /import_model works without a bucket key on
    the bot. Best effort: any problem is logged and swallowed; it never changes the publish, the marker or the exit code. Returns True only if sent."""
    try:
        if r.get('status') != 'published' or not cfg.get('publish') or cfg.get('report_only'):
            return False
        path, want = r.get('package_path'), r.get('package_sha256')
        if not (path and want and os.path.isfile(path)):
            log('package send skipped: no package file / hash in the result')
            return False
        size = os.path.getsize(path)
        if size > SEND_MAX_BYTES:
            log(f'package send skipped: {size} bytes > {SEND_MAX_BYTES}')
            return False
        with open(path, 'rb') as f:
            got = SP.sha(f.read())
        if got != want:
            log('package send skipped: the file on disk does not match the published sha256')
            return False
        if send is None:
            import train_futures as T
            import challenger_pack as CP
            auth, chat = os.getenv(T.RESEARCH_AUTH_VAR, ''), os.getenv('RESEARCH_CHAT_ID', '')
            if not (auth and chat):
                log('package send skipped: research chat not configured')
                return False
            send = lambda pth, cap: CP.send_document(pth, auth, chat, cap)    # noqa: E731
        send(path, f"{r.get('version')}\nsha256 {want}")
        log(f'package sent to the research chat ({size} bytes)')
        return True
    except Exception as e:  # noqa: BLE001
        try:
            log(f'package send failed (ignored): {e.__class__.__name__}')   # class only: a request error text can carry the bot credential in its URL
        except Exception:  # noqa: BLE001
            pass
        return False


SCHEDULE_DAY, SCHEDULE_HOURS = 2, (3, 6)                    # day 2 of the month, 03:00 <= hour < 06:00 UTC (the cron is 03:20)
MARKER = 'last_run.json'
HEARTBEAT_S = 120
FETCH_WORKERS = 6                                           # parallel coins for the ARCHIVE downloads only (REST stays serial)


def schedule_check(workdir, env=None, now=None):
    """Redeploy guard: every push to master redeploys the trainer, and JOB_ENABLED=true + JOB_MODE=monthly would then start a run. The job runs only in its window
    (day 2 UTC, 03:00-06:00) and at most once per calendar month (a marker written only after a FINISHED run), unless MONTHLY_FORCE_RUN=true. Returns (run, reason)."""
    e = os.environ if env is None else env
    t = time.gmtime(time.time() if now is None else now)
    month = f'{t.tm_year:04d}-{t.tm_mon:02d}'
    if (e.get('MONTHLY_FORCE_RUN') or '').lower() == 'true':
        return True, 'MONTHLY_FORCE_RUN=true'
    if not (t.tm_mday == SCHEDULE_DAY and SCHEDULE_HOURS[0] <= t.tm_hour < SCHEDULE_HOURS[1]):
        return False, f'outside the window (day {SCHEDULE_DAY} UTC, {SCHEDULE_HOURS[0]:02d}:00-{SCHEDULE_HOURS[1]:02d}:00); now {time.strftime("%Y-%m-%d %H:%M", t)} UTC'
    done = _json(os.path.join(workdir, MARKER), {}) or {}
    if done.get('month') == month:
        return False, f'already ran for {month} (marker {MARKER})'
    return True, 'in the window'


DEADMAN_DAY = 3                                             # the day AFTER the scheduled one (the Railway cron is `20 3 2,3 * *`): this run never trains, it only checks the month's marker
DEADMAN_FILE = 'deadman.json'


def deadman_check(workdir, env=None, now=None):
    """DEAD-MAN alert (LOW, trainer only): the failures that print nothing - a start after the day-2 window (delayed container / skipped cron), a run killed by the OS (no Python handler runs),
    a month where nothing finished, or a finished run that did not publish because MONTHLY_PUBLISH is not true - are caught on day 3 by looking at the marker file, and once at the very start
    of a day-2 process that is already past its window. At most ONE alert per month and kind (deadman.json). Returns (text or None, kind or None); never raises. A forced run is never judged."""
    try:
        e = os.environ if env is None else env
        if (e.get('MONTHLY_FORCE_RUN') or '').lower() == 'true':
            return None, None
        t = time.gmtime(time.time() if now is None else now)
        month = f'{t.tm_year:04d}-{t.tm_mon:02d}'
        done = _json(os.path.join(workdir, MARKER), {}) or {}
        sent = _json(os.path.join(workdir, DEADMAN_FILE), {}) or {}
        last = f"last finished run: {done.get('month')} / {done.get('status')} / {done.get('version')}" if done else 'no finished run is recorded on this volume at all'
        how = 'Run it by hand: docs/RAILWAY_SETTINGS.md, section "Running the trainer by hand" (MONTHLY_FORCE_RUN=true, MONTHLY_PUBLISH=true, then `railway cron run --yes`, then REMOVE the one-off variables).'
        kind = text = None
        if t.tm_mday == SCHEDULE_DAY and t.tm_hour >= SCHEDULE_HOURS[1] and done.get('month') != month:
            kind, text = 'late_start', (f'monthly retrain DEAD-MAN: this container started on {month}-02 at {time.strftime("%H:%M", t)} UTC, AFTER the {SCHEDULE_HOURS[0]:02d}:00-{SCHEDULE_HOURS[1]:02d}:00 window, and no run is recorded '
                                        f'for {month}: nothing will train this month unless you run it. {last}. {how}')
        elif t.tm_mday == DEADMAN_DAY and SCHEDULE_HOURS[0] <= t.tm_hour < SCHEDULE_HOURS[1]:
            if done.get('month') != month:
                kind, text = 'no_run', (f'monthly retrain DEAD-MAN: no finished run for {month} on day 3 (the job was killed, never started or crashed without a marker; a failed run is retried only by hand). '
                                        f'Champion unchanged. {last}. {how}')
            elif done.get('status') == 'dry_run_ok':
                kind, text = 'not_published', (f'monthly retrain DEAD-MAN: the {month} run finished as a DRY RUN (MONTHLY_PUBLISH is not true), nothing was uploaded to the bucket. {last}. Set MONTHLY_PUBLISH=true '
                                               f'for the next scheduled run, or run it by hand. {how}')
        if text is None or sent.get(kind) == month:
            return None, None
        return text, kind
    except Exception:  # noqa: BLE001  (a watcher must never be the thing that fails)
        return None, None


def deadman_run(workdir, notify, env=None, now=None):
    """Sends the dead-man alert once (the marker is written BEFORE the send: a crash after it can only lose the alert, never repeat it). Returns the kind sent or None."""
    text, kind = deadman_check(workdir, env, now)
    if not text:
        return None
    t = time.gmtime(time.time() if now is None else now)
    try:
        sent = _json(os.path.join(workdir, DEADMAN_FILE), {}) or {}
        sent[kind] = f'{t.tm_year:04d}-{t.tm_mon:02d}'
        _atomic(os.path.join(workdir, DEADMAN_FILE), json.dumps(sent))
    except OSError:
        pass
    notify(text)
    return kind


def startup_summary(cfg, go, why, env=None):
    """One banner group at the very start (no secret value is ever printed: the bucket / chat variables show only whether they are set)."""
    import shutil
    e = os.environ if env is None else env
    champ = None
    try:
        champ = (_json(os.path.join(cfg['champion_dir'], 'meta.json')) or {}).get('trained_at')
    except Exception:  # noqa: BLE001
        pass
    try:
        probe = cfg['workdir'] if os.path.isdir(cfg['workdir']) else (os.path.dirname(cfg['workdir']) or '.')
        free_gb = shutil.disk_usage(probe).free / 1e9
    except Exception:  # noqa: BLE001
        free_gb = float('nan')
    raw_dir = os.path.join(cfg['workdir'], 'raw')
    cached = sum(len(fs) for _, _, fs in os.walk(raw_dir)) if os.path.isdir(raw_dir) else 0
    bucket = all(e.get(k) for k in ('AWS_ENDPOINT_URL', 'AWS_S3_BUCKET_NAME', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_' + 'KEY'))
    chat = bool(e.get('RESEARCH_CHAT_ID') and e.get('RESEARCH_TG_' + 'TOKEN'))
    return [f'monthly: start {time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())} UTC, python {sys.version.split()[0]}, code {code_commit()[:8]}',
            f'monthly: schedule decision = {"RUN" if go else "EXIT"} ({why}); MONTHLY_FORCE_RUN={e.get("MONTHLY_FORCE_RUN", "")!r}, MONTHLY_PUBLISH={e.get("MONTHLY_PUBLISH", "")!r} (publish={cfg["publish"]})',
            f'monthly: workdir {cfg["workdir"]} (free {free_gb:.1f} GB, {cached} cached archive files), threads {cfg["threads"]}, MAX_RSS_MB {cfg["max_rss_mb"]:.0f}, years {cfg["years"]} + {cfg["warmup_days"]} d warm-up',
            f'monthly: champion artifact {"present, trained_at " + str(champ) if champ else "MISSING (gate a cannot run)"}; bucket variables {"set" if bucket else "not set"}; research chat {"set" if chat else "not set"}']


BRAIN_DAY, BRAIN_DEADMAN_DAY = 4, 5                            # MONTHLY_BRAIN_AUTO: the cron must be `20 3 2,3,4,5 * *` (Ahmed's dashboard; days 2-3 unchanged)
BRAIN_MARKER = 'brain_last.json'
BRAIN_STUDY_FLAGS = ('attr_dump', 'eqstop_study', 'stoprules', 's0l', 'batch1_pit', 'pseries', 's1rm1', 'rmodel', 'exitmodel', 'i001', 'futarchive', 'entry_checks', 'entry_checks2', 'gpanel', 'window_parity', 'select', 'coinsel', 'committee', 's0feat', 'seedvariants', 'posfilter', 'edgestrata')


def brain_schedule(workdir, env=None, now=None):
    """(run the brain month now?, reason). Only with MONTHLY_BRAIN_AUTO=true: day 4 UTC 03:00-06:00 when this month has no finished brain run on this volume (BRAIN_MARKER), or at
    once with MONTHLY_BRAIN_AUTO_NOW=true (a by-hand month, e.g. the QA dry run; remove it afterwards). MONTHLY_FORCE_RUN alone never starts the brain."""
    e = os.environ if env is None else env
    if (e.get('MONTHLY_BRAIN_AUTO') or '').lower() != 'true':
        return False, 'MONTHLY_BRAIN_AUTO is not true'
    t = time.gmtime(time.time() if now is None else now)
    month = f'{t.tm_year:04d}-{t.tm_mon:02d}'
    done = (_json(os.path.join(workdir, BRAIN_MARKER), {}) or {}).get('month') == month
    if (e.get('MONTHLY_BRAIN_AUTO_NOW') or '').lower() == 'true':
        if done:                                                   # a forgotten by-hand switch must not rerun hours of work on every redeploy
            return False, f'MONTHLY_BRAIN_AUTO_NOW=true but the brain already completed {month} ({BRAIN_MARKER}): remove MONTHLY_BRAIN_AUTO_NOW'
        return True, 'MONTHLY_BRAIN_AUTO_NOW=true (by hand)'
    if (e.get('MONTHLY_FORCE_RUN') or '').lower() == 'true':
        return False, 'MONTHLY_FORCE_RUN=true runs the normal monthly path, not the brain'
    if not (t.tm_mday == BRAIN_DAY and SCHEDULE_HOURS[0] <= t.tm_hour < SCHEDULE_HOURS[1]):
        return False, f'outside the brain window (day {BRAIN_DAY} UTC, {SCHEDULE_HOURS[0]:02d}:00-{SCHEDULE_HOURS[1]:02d}:00)'
    if done:
        return False, f'the brain already ran for {month} ({BRAIN_MARKER})'
    return True, 'in the brain window'


def brain_cfg(cfg, env=None, now=None):
    """The auto month's settings, whatever the dashboard says: report only, never publishes, the pinned research inputs (PIT + exclusion, END_MS, 8 windows), every other study off."""
    import brain as BR
    import s1rm1_research as S1
    e = os.environ if env is None else env
    t = time.gmtime(time.time() if now is None else now)
    c = dict(cfg, report_only=True, publish=False, pit_universe=True, pit_exclude=True, end_ms=BR.month_end_ms(f'{t.tm_year:04d}-{t.tm_mon:02d}'), stability_windows=S1.N_WINDOWS, batch2=False, brain=True,
             brain_auto=True, brain_month=f'{t.tm_year:04d}-{t.tm_mon:02d}', stop_slip_r=0.0, max_rss_mb=float(e.get('MONTHLY_BRAIN_MAX_RSS_MB') or 5300))
    for k in BRAIN_STUDY_FLAGS:
        c[k] = False
    return c


def brain_main(cfg, notify, log=print, now=None, run=None, s3=None):
    """Runs one brain month; writes BRAIN_MARKER only after a completed, uploaded month; any other outcome is a research-channel ALERT. Returns the process exit code."""
    t = time.gmtime(time.time() if now is None else now)
    month = f'{t.tm_year:04d}-{t.tm_mon:02d}'
    c = brain_cfg(cfg, now=now)
    try:
        r = (run or run_monthly)(c, notify=notify, log=log, s3=s3)
    except Exception as e:  # noqa: BLE001
        r = dict(status='failed', error=f'{e.__class__.__name__}: {str(e)[:300]}')
    b = (r.get('batch2') or {}).get('brain') if isinstance(r, dict) else None
    if b is not None and b.get('upload_ok'):
        _atomic(os.path.join(cfg['workdir'], BRAIN_MARKER), json.dumps({'month': month, 'status': 'completed', 'at': time.time()}))
        return 0
    lines = [x for x in str(r.get('digest') or r.get('error') or '').splitlines() if x.startswith('BRAIN')][:6]
    notify(f'🧠 BRAIN {month} FAILED / NOT COMPLETED (MONTHLY_BRAIN_AUTO; job status {r.get("status")}). Nothing is published and the live bot is untouched. '
           + (' | '.join(lines)[:1500] or f"no BRAIN line: the job stopped before the brain stage ({str(r.get('error') or r.get('stage') or '')[:300]})") + ' | A retry reuses the frozen month: set MONTHLY_BRAIN_AUTO_NOW=true once, then remove it.')
    return 1


def brain_deadman(workdir, env=None, now=None):
    """Day 5 (03:00-06:00 UTC), MONTHLY_BRAIN_AUTO=true: no completed brain month on this volume -> ONE alert per month (deadman.json kind 'brain'). Catches the runs that print
    nothing (killed by the OS, never started). Returns the text or None; never raises."""
    try:
        e = os.environ if env is None else env
        if (e.get('MONTHLY_BRAIN_AUTO') or '').lower() != 'true':
            return None
        t = time.gmtime(time.time() if now is None else now)
        month = f'{t.tm_year:04d}-{t.tm_mon:02d}'
        if not (t.tm_mday == BRAIN_DEADMAN_DAY and SCHEDULE_HOURS[0] <= t.tm_hour < SCHEDULE_HOURS[1]):
            return None
        if (_json(os.path.join(workdir, BRAIN_MARKER), {}) or {}).get('month') == month:
            return None
        sent = _json(os.path.join(workdir, DEADMAN_FILE), {}) or {}
        if sent.get('brain') == month:
            return None
        sent['brain'] = month
        _atomic(os.path.join(workdir, DEADMAN_FILE), json.dumps(sent))
        return (f'🧠 BRAIN DEAD-MAN: still no completed brain month for {month} on day {BRAIN_DEADMAN_DAY}. If the day-{BRAIN_DAY} run sent a "BRAIN FAILED" page, this is the same month (no retry has run since); '
                f'otherwise the run was killed or never started (check the cron `20 3 2,3,4,5 * *`). Nothing is published and the live bot is untouched. Retry: MONTHLY_BRAIN_AUTO_NOW=true once (the frozen month is reused), then remove it.')
    except Exception:  # noqa: BLE001
        return None


HC_VAR = 'TRAINER_HEALTHCHECK_URL'                            # the TRAINER's own healthchecks check (never the bot's HEALTHCHECK_URL, which check_env refuses); unset = no ping


def hc_ping(suffix='', env=None, get=None):
    """One best-effort ping of the trainer's healthchecks check: '/start', '' (success) or '/fail'. Returns 'off' | 'ok' | 'failed'. The URL is never printed or put in a message."""
    e = os.environ if env is None else env
    url = (e.get(HC_VAR) or '').strip()
    if not url:
        return 'off'
    try:
        if get is None:
            import requests
            get = lambda u: requests.get(u, timeout=10)          # noqa: E731
        r = get(url.rstrip('/') + suffix)
        return 'ok' if getattr(r, 'status_code', 200) < 400 else 'failed'
    except Exception:  # noqa: BLE001  (a ping must never be the thing that fails)
        return 'failed'


def deadman_test(notify, env=None, ping=None):
    """MONTHLY_DEADMAN_TEST=true (one-off, QA 5): sends a page clearly marked TEST through the same research-chat path as the real dead-man, plus a healthchecks /fail, and
    nothing else: no training, no bucket write, no marker or deadman.json change. Turned off by REMOVING the variable. Returns True when it ran."""
    e = os.environ if env is None else env
    if (e.get('MONTHLY_DEADMAN_TEST') or '').lower() != 'true':
        return False
    hc = (ping or hc_ping)('/fail', env=e)
    notify('TEST - monthly retrain DEAD-MAN page (MONTHLY_DEADMAN_TEST=true). This is what a real page looks like: "monthly retrain DEAD-MAN: no finished run for <month> on day 3 ..." '
           f'Nothing ran, nothing was uploaded. Healthchecks /fail ping: {hc}. REMOVE the variable MONTHLY_DEADMAN_TEST now (the next healthy monthly run turns the check green again).')
    return True


def main(workdir=None, now=None):
    import train_futures as T
    T.check_env()                                              # the same refusal as train_futures.main: never start where the bot's secrets exist
    if os.getenv('JOB_ENABLED', '').lower() != 'true':
        print('JOB_ENABLED is not true: exiting without doing anything', flush=True)
        return 0
    if deadman_test(telegram_notifier()):
        chat_ok = research_chat_set()
        print('monthly: MONTHLY_DEADMAN_TEST=true - ' + ('TEST page sent' if chat_ok else 'TEST page NOT SENT (RESEARCH_CHAT_ID or the research bot variable is not set: the page only went to this log)')
              + ', nothing else done; remove the variable', flush=True)
        return 0
    cfg = make_cfg(workdir=workdir)
    bgo, bwhy = brain_schedule(cfg['workdir'], now=now)
    if bgo:
        print(f'monthly: BRAIN month (MONTHLY_BRAIN_AUTO): {bwhy}; report only, nothing is published', flush=True)
        return brain_main(cfg, telegram_notifier(), log=lambda *a: print(*a, flush=True), now=now)
    go, why = schedule_check(cfg['workdir'], now=now)
    for line in startup_summary(cfg, go, why):
        print(line, flush=True)
    if not go:
        print(f'monthly: not scheduled, exit ({why})', flush=True)
        kind = deadman_run(cfg['workdir'], telegram_notifier(), now=now)
        if kind:
            print(f'monthly: dead-man alert sent ({kind})', flush=True)
        btxt = brain_deadman(cfg['workdir'], now=now)
        if btxt:
            telegram_notifier()(btxt)
            print('monthly: brain dead-man alert sent', flush=True)
        return 0
    if cfg.get('seedvariants') and cfg.get('report_only'):      # the standalone seed-variant job (seedvariants.py): the champion's window, two packages to the research chat, nothing published
        import seedvariants as SV
        print('monthly: MONTHLY_SEEDVARIANTS + REPORT_ONLY = the seed-variant job only; every other study switch in this run is ignored', flush=True)
        r = SV.standalone(cfg, notify=telegram_notifier(), log=lambda *a: print(*a, flush=True))
        print(f"monthly: seed variants {r.get('status')}", flush=True)
        return 0 if r.get('status') == 'shipped' else 1
    real = not cfg.get('report_only')                          # the healthchecks check watches the monthly retrain only, never a research (report-only) run
    if real:
        print(f"monthly: healthchecks /start ping: {hc_ping('/start')}", flush=True)
    r = run_monthly(cfg, notify=telegram_notifier(), log=lambda *a: print(*a, flush=True))
    print(f"monthly job finished: {r.get('status')} {r.get('digest', r.get('error', ''))}", flush=True)
    finished = r.get('status') in ('published', 'dry_run_ok', 'unpublished_worse', 'no_champion')
    if real:
        print(f"monthly: healthchecks {'success' if finished else '/fail'} ping: {hc_ping('' if finished else '/fail')}", flush=True)
    if finished:                                               # the marker only after a finished run: a failed run may be retried inside the window
        t = time.gmtime(time.time() if now is None else now)
        _atomic(os.path.join(cfg['workdir'], MARKER), json.dumps({'month': f'{t.tm_year:04d}-{t.tm_mon:02d}', 'status': r.get('status'), 'version': r.get('version'), 'at': time.time()}))
        send_published_package(r, cfg, log=lambda *a: print(*a, flush=True))
    if callable(r.get('ship_variants')):                       # MONTHLY_SEEDVARIANTS: generation 2 of the seed committee, after everything else is done and recorded
        r['ship_variants']()
    return 0 if finished or r.get('status') == 'report_only' else 1


if __name__ == '__main__':
    sys.exit(main())
