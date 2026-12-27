"""Descriptive, report-only extras of the T1.5 live-setup report (MONTHLY_REPORT_ONLY run): rolling-start risk, exploratory SL-to-entry variants on the SPOT setup, and funding.
RESEARCH ONLY: nothing here is a verdict, a gate or a pre-registered test. No keys; public data only (data.binance.vision archive files, no REST for funding).

Setup everywhere: the xs1 walk-forward signals of the T1.5 job (tier vol24 >= 5M$), cap 5, one position per coin, label cost, plan legs without maker rebate, c2 on / off.
The bot's equity stop (EQUITY_STOP_PCT 15 %) is measured from the START baseline: equity (wallet + unrealised) below 85 % of it.
"""
import os
import threading
import time

import numpy as np

import exit_research as XR
import features as F
import futures_data as FD
import sl_research as SR
import spot_data as SD

HOUR_MS = 3_600_000
FUNDING_PREFIX = 'data/futures/um/monthly/fundingRate'
PLANS = ('TP1', 'TP2', 'TP3', 'CURRENT')
# EXPLORATORY (not pre-registered): s1 / s3 / s5 exactly as in PREREG_B1 (research/PREREG_B1_SL_MANAGEMENT.md), s6 NEW = CURRENT, SL moved to ENTRY for the remaining half once the 2R (TP2) leg fills
SL_SPECS = {'s1': ('TP3', ((2.0, 0.0),)), 's3': ('CURRENT', ((2.0, 0.0),)), 's5': ('TP2', ((2.0, 0.0),)), 's6': ('CURRENT', ((4.0, 0.0),))}
ROLL_RISKS = (0.0025, 0.0035, 0.005, 0.01)
SL_RISKS = (0.0025, 0.0035)
TABLE_RISKS = (0.0025, 0.0035, 0.005, 0.0075, 0.01)
SIX_MONTHS_H = int(6 * 730.5)
STOP_FLOOR = 0.85
EPISODE_GAP_H = 30 * 24                   # stop firings of overlapping windows more than 30 days apart count as separate episodes
EQS_PLAN, EQS_RISKS, EQS_CAP, EQS_STRESS_DEFAULT = 'CURRENT', (0.0025, 0.003, 0.0035), 5, 0.03      # the equity-stop frequency study (report only, 2026-12-04)
CAP_PLAN, CAP_RISKS, CAPS = 'TP2', (0.0025, 0.0035, 0.005), (5, 10)
STAB_PLANS, STAB_CAPS, STAB_RISKS, STAB_STEP_H = ('TP2', 'TP3', 'CURRENT'), (5, 10), (0.0025, 0.0035), 72      # stability windows: the fold offsets move by 3 days per window
MARGIN_RISKS = (0.0025, 0.0035, 0.005, 0.01)
BOT_BALANCE_USD, BOT_LEVERAGE, BOT_MAX_TOTAL_MARGIN_USD, BOT_MAX_NOTIONAL_USD = 305.0, 10.0, 200.0, 300.0


# ------------------------------------------------------------------------------------------------ funding (archive only)
def funding_url(symbol, ym):
    return f'{FD.ARCHIVE_BASE}/{FUNDING_PREFIX}/{symbol}/{symbol}-fundingRate-{ym}.zip'


def parse_funding_csv(raw_bytes):
    """calc_time_ms, funding_interval_hours, last_funding_rate (header optional) -> float64 [n, 2] (time ms, rate), time ordered."""
    rows = []
    for line in raw_bytes.decode('ascii', 'ignore').splitlines():
        p = line.split(',')
        if len(p) < 3 or not p[0].strip().isdigit():
            continue
        rows.append((float(p[0]), float(p[2])))
    a = np.array(rows, dtype=np.float64).reshape(-1, 2)
    if len(a) and a[0, 0] > 1e14:
        a[:, 0] //= 1000
    return a[np.argsort(a[:, 0], kind='stable')] if len(a) else a


def fetch_funding_month(symbol, ym):
    """One monthly funding file (checksum verified) or None when the archive has none."""
    url = funding_url(symbol, ym)
    z = FD._http_get(url)
    if z is None:
        return None
    c = FD._http_get(url + '.CHECKSUM')
    if c is None:
        raise ValueError('funding archive file without checksum: refusing to use it')
    return parse_funding_csv(FD.verify_and_read_zip(z, c.decode('ascii', 'ignore')))


def _sane(a):
    return isinstance(a, np.ndarray) and a.ndim == 2 and a.shape[1] == 2 and len(a) > 0 and bool(np.isfinite(a).all()) and bool(np.all(np.diff(a[:, 0]) > 0))


def load_funding(symbol, cache_dir, start_ms, end_ms):
    """All funding events of a USD-M perpetual in [start_ms, end_ms) from the monthly archive files (cached atomically, a corrupt cache file is refetched). The last month or two are not
    published yet: no REST fallback by design, those events are simply absent (the report says how far the data reaches). Returns float64 [n, 2] (possibly empty)."""
    d = os.path.join(cache_dir, symbol)
    os.makedirs(d, exist_ok=True)
    parts = []
    for ym in FD.month_range(start_ms, end_ms - 1):
        f, miss = os.path.join(d, f'{ym}.npy'), os.path.join(d, f'{ym}.none')
        a = None
        if os.path.exists(f):
            try:
                a = np.load(f, allow_pickle=False)
            except Exception:  # noqa: BLE001
                a = None
            if a is not None and not _sane(a):
                a = None
            if a is None:
                try:
                    os.remove(f)
                except OSError:
                    pass
        if a is not None:
            parts.append(a)
            continue
        if os.path.exists(miss):
            continue
        a = fetch_funding_month(symbol, ym)
        if a is None or not len(a):
            if not FD._is_recent(ym, end_ms):
                open(miss, 'w').close()
            continue
        SD.save_atomic(f, a)
        parts.append(a)
    if not parts:
        return np.zeros((0, 2))
    a = np.concatenate(parts)
    a = a[(a[:, 0] >= start_ms) & (a[:, 0] < end_ms)]
    return a[np.argsort(a[:, 0], kind='stable')]


def load_all_funding(symbols, cache_dir, start_ms, end_ms, workers=6, log=print):
    from concurrent.futures import ThreadPoolExecutor
    out, t0 = {}, time.time()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {s: ex.submit(load_funding, s, cache_dir, start_ms, end_ms) for s in symbols}
        for k, (s, f) in enumerate(futs.items(), 1):
            out[s] = f.result()
            if k % 16 == 0 or k == len(futs):
                log(f'  funding {k}/{len(futs)} ({s}): {sum(len(v) for v in out.values())} events, {time.time() - t0:.0f} s')
    return out


def funding_adjust(R, path, side, e, risk, te_ms, ev):
    """Subtract the funding a position pays / receives from its R and from every point of its path: a long pays a positive rate, a short receives it; the full notional is charged for every
    settlement inside the holding time (conservative for plans that close half early). ev = float64 [n,2] of the coin. Returns (R_adj, path_adj, cost_R)."""
    path = np.asarray(path, dtype=np.float64)
    if ev is None or not len(ev) or not len(path):
        return float(R), path, 0.0
    cs = np.r_[0.0, np.cumsum(ev[:, 1])]
    lo = np.searchsorted(ev[:, 0], te_ms, side='right')
    idx = np.searchsorted(ev[:, 0], te_ms + np.arange(1, len(path) + 1) * HOUR_MS, side='right')
    cum = cs[idx] - cs[lo]
    scale = side * e / risk
    return float(R - scale * cum[-1]), path - scale * cum, float(scale * cum[-1])


# ------------------------------------------------------------------------------------------------ funding INSIDE the simulation (B3, research switch, default OFF)
FUNDING_EVENTS = None        # {symbol: float64 [n,2] (time ms, rate)} -> simulate_all charges funding to every trade; None = no funding (default: every frozen study and every number unchanged)
FUND_INTERVAL_MS = 8 * HOUR_MS


def set_funding(events):
    """Turn the funding charge of simulate_all on (a dict of per-symbol events) or off (None). Returns the previous setting so a caller can restore it in a finally."""
    global FUNDING_EVENTS
    prev, FUNDING_EVENTS = FUNDING_EVENTS, events
    return prev


def charge_funding(sig, sims, coins, fund):
    """In place, for every spec: R and path net of funding (funding_adjust: a long pays a positive rate, a short receives it, the FULL notional for the whole hold, an event exactly at the entry
    is not charged). Keeps the old values (sim['R_nofund'], sim['path_nofund']) and the cost in R (sim['fund_cost'], positive = a cost). sig['fund_covered'][k] is True when the coin has funding
    events and the trade ends no later than one funding interval after its last event: a trade past the published archive pays 0 for the missing weeks (understated cost), so a study can drop
    or flag it; nothing here drops a trade."""
    n = len(sig['h'])
    last = np.full(n, -1.0)
    for j in np.unique(sig['cid']):
        ev = fund.get(coins[int(j)])
        if ev is not None and len(ev):
            last[sig['cid'] == j] = float(ev[-1, 0])
    for name, s in sims.items():
        R = s['R']
        s['R_nofund'], s['path_nofund'] = R.copy(), list(s['path'])
        cost = np.zeros(n)
        for k in np.nonzero(np.isfinite(R))[0]:
            ev = fund.get(coins[int(sig['cid'][k])])
            if ev is not None and len(ev):
                R[k], s['path'][k], cost[k] = funding_adjust(R[k], s['path'][k], int(sig['side'][k]), sig['e'][k], sig['risk'][k], int(sig['te'][k]), ev)
        s['fund_cost'] = cost
    te_end = sig['te'] + np.max([s['hold'] for s in sims.values()], axis=0) * HOUR_MS          # the longest hold of any spec
    sig['fund_covered'] = (last >= 0) & (te_end <= last + FUND_INTERVAL_MS)
    sig['fund_on'] = True


# ------------------------------------------------------------------------------------------------ the simulation of every spec on every tier signal
def spec_list():
    out = {p: dict(plan=p, moves=(), tie='pess') for p in PLANS}
    for name, (plan, moves) in SL_SPECS.items():
        out[name + ' pess'] = dict(plan=plan, moves=moves, tie='pess')
        out[name + ' opt'] = dict(plan=plan, moves=moves, tie='opt')
    return out


def simulate_all(D, raw, grid0_ms, specs, tier_usd):
    """Every spec on every tier signal (the T1.5 walk-forward signals). Returns (sig, sims) with sig = h, cid, side, score, te (entry time ms), e (entry price), risk (1R in price) and
    sims[name] = dict(R, hold, path, ok)."""
    tr = D['wf_signals']
    m = np.asarray(tr['vol']) >= tier_usd
    h, cid, side, score = (np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'score'))
    n = len(h)
    sig = dict(h=h, cid=cid, side=side, score=score, te=np.zeros(n, np.int64), e=np.full(n, np.nan), risk=np.full(n, np.nan))
    sims = {k: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64), path=[None] * n) for k in specs}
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
            sig['te'][k], sig['e'][k], sig['risk'][k] = int(t[i + 1]), float(o[i + 1]), 2.0 * float(atr[i])
            for name, sp in specs.items():
                r = SR.simulate_sl(o, hi, lo, cl, i, atr[i], int(side[k]), SR.PLANS[sp['plan']], sp['moves'], tie=sp['tie'])
                s = sims[name]
                s['R'][k], s['hold'][k], s['path'][k] = r['R'], r['hold'], r['path']
    if FUNDING_EVENTS is not None:
        charge_funding(sig, sims, coins, FUNDING_EVENTS)
    return sig, sims


# ------------------------------------------------------------------------------------------------ curves and cells
def mtm_curves(h, hold, R, paths, risks, weight=None):
    """exit_research.mtm_maxdd's curve for several risk levels at once (the unrealised sum does not depend on the risk): (t0, {risk: equity array}, start = 1.0)."""
    h, hold, R = np.asarray(h, dtype=np.int64), np.asarray(hold, dtype=np.int64), np.asarray(R, dtype=np.float64)
    w = np.ones(len(R)) if weight is None else np.asarray(weight, dtype=np.float64)
    t0, t1 = int(h.min()) + 1, int((h + hold).max())
    n = t1 - t0 + 1
    unreal = np.zeros(n)
    for i in range(len(R)):
        p = paths[i]
        e = int(h[i]) + 1
        for k in range(len(p) - 1):
            idx = e + k - t0
            if 0 <= idx < n:
                unreal[idx] += w[i] * p[k]
    out = {}
    for risk in risks:
        logf = np.zeros(n)
        for i in range(len(R)):
            logf[int(h[i] + hold[i]) - t0] += np.log(max(1.0 + risk * w[i] * R[i], 1e-9))
        out[risk] = np.exp(np.cumsum(logf)) * (1.0 + risk * unreal)
    return t0, out


def _date(grid0_ms, hour):
    return time.strftime('%Y-%m-%d', time.gmtime((int(grid0_ms) + int(hour) * HOUR_MS) / 1000))


def cell_stats(t0, eq, grid0_ms, ret_pct):
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    below = np.nonzero(eq < STOP_FLOOR)[0]
    deep = np.nonzero(eq / peak - 1.0 < -0.15)[0]
    return dict(return_pct=round(ret_pct, 1), maxdd_mtm_pct=round(float(np.min(eq / peak - 1.0)) * 100, 2), min_equity_vs_start_pct=round(float(eq.min() - 1.0) * 100, 1),
                stop_first=_date(grid0_ms, t0 + below[0]) if len(below) else None, dd15_first=_date(grid0_ms, t0 + deep[0]) if len(deep) else None)


def plan_cells(sig, sim, risks, grid0_ms, R_override=None, path_override=None, cap=5, c2_modes=('c2_on', 'c2_off')):
    """The decision-table cells (c2 on / off x risk) of ONE spec on the tier signals (optionally with funding-adjusted R / paths)."""
    R = sim['R'] if R_override is None else R_override
    paths = sim['path'] if path_override is None else path_override
    ok = np.isfinite(R)
    ix = np.nonzero(ok)[0]
    taken = XR.portfolio(sig['h'][ix], sig['cid'][ix], sim['hold'][ix], sig['score'][ix], sig['side'][ix], cap=cap)
    tk = ix[taken]
    wc2 = XR.same_direction_weights(sig['h'][tk], sim['hold'][tk], sig['side'][tk], cid=sig['cid'][tk], score=sig['score'][tk])
    st = XR._stats(R[tk])
    out = dict(n=int(len(tk)), mean_R=round(st['mean'], 4), c2_half_size_trades=int((wc2 < 1).sum()), cells={})
    pt = [paths[k] for k in tk]
    for c2name, w in ((c2, ww) for c2, ww in (('c2_on', wc2), ('c2_off', None)) if c2 in c2_modes):
        t0, curves = mtm_curves(sig['h'][tk], sim['hold'][tk], R[tk], pt, risks, w)
        for risk in risks:
            ret, _dd = XR.equity(sig['h'][tk], sim['hold'][tk], R[tk], risk, weight=w)
            out['cells'][f'{c2name}|{risk * 100:g}%'] = cell_stats(t0, curves[risk], grid0_ms, ret * 100)
    return out


def fmt_cells(name, pl, risks):
    L = [f"-- {name}: {pl['n']} trades, mean R {pl['mean_R']:+.3f}, c2 halves {pl['c2_half_size_trades']} --"]
    for c2name in ('c2_on', 'c2_off'):
        for risk in risks:
            c = pl['cells'][f'{c2name}|{risk * 100:g}%']
            L.append(f"  {name:<10} {c2name.replace('_', ' '):<6} risk {risk * 100:g}%".ljust(40) + f": return {c['return_pct']:+8.1f} % | MTM maxDD {c['maxdd_mtm_pct']:6.1f} % | worst vs start {c['min_equity_vs_start_pct']:+6.1f} % | "
                     f"STOP first {c['stop_first'] or 'never'} | DD>15 % from peak first {c['dd15_first'] or 'never'}" + ('  <-- crosses the 15 % stop' if c['stop_first'] else ''))
    return L


# ------------------------------------------------------------------------------------------------ 1: rolling-start risk
def rolling_start_risk(sig, sim, risks, grid0_ms, lo_h, hi_h, horizon_h=SIX_MONTHS_H, step_h=168, cap=5, c2_modes=('c2_on', 'c2_off')):
    """For every weekly start in [lo_h, hi_h): a FRESH book (cap 5, one per coin) from that hour; the equity (MTM, c2 on / off) is followed for `horizon_h` hours and to the end of the span.
    Per risk: the share of starts where the bot's stop (equity < 85 % of the START) fires, the median and worst minimum equity vs the start, the median and worst final return."""
    R = sim['R']
    ok = np.isfinite(R)
    ix = np.nonzero(ok)[0]
    h = sig['h'][ix]
    order = np.argsort(h, kind='stable')
    ix = ix[order]
    h, cid, side, score, hold = sig['h'][ix], sig['cid'][ix], sig['side'][ix], sig['score'][ix], sim['hold'][ix]
    Rv = R[ix]
    paths = [sim['path'][k] for k in ix]
    res = {hz: {(c2, r): dict(stop=[], minq=[], final=[], mdd=[], fire=[]) for c2 in c2_modes for r in risks} for hz in ('6m', 'to_end')}
    starts = np.arange(lo_h, hi_h, step_h)
    n_used = {'6m': 0, 'to_end': 0}
    for s in starts:
        sel = np.nonzero(h >= s)[0]
        if len(sel) < 5:
            continue
        taken = XR.portfolio(h[sel], cid[sel], hold[sel], score[sel], side[sel], cap=cap)
        tk = sel[taken]
        if len(tk) < 3:
            continue
        wc2 = XR.same_direction_weights(h[tk], hold[tk], side[tk], cid=cid[tk], score=score[tk])
        for hz, end in (('6m', s + horizon_h), ('to_end', hi_h)):
            if hz == '6m' and end > hi_h:
                continue                                                      # a 6-month window must fit inside the span
            use = tk[h[tk] < end]
            if len(use) < 3:
                continue
            w_use = wc2[h[tk] < end]
            n_used[hz] += 1
            for c2name, w in ((c2, ww) for c2, ww in (('c2_on', w_use), ('c2_off', None)) if c2 in c2_modes):
                t0, curves = mtm_curves(h[use], hold[use], Rv[use], [paths[k] for k in use], risks, w)
                last = int(end) - t0                                          # the window's last hour inside the curve
                for risk in risks:
                    eq = curves[risk][:max(last + 1, 1)]
                    cell = res[hz][(c2name, risk)]
                    below = np.nonzero(eq < STOP_FLOOR)[0]
                    cell['stop'].append(bool(len(below)))
                    cell['minq'].append(float(min(1.0, eq.min()) - 1.0))
                    cell['final'].append(float(eq[-1] - 1.0))
                    cell['mdd'].append(float(np.min(eq / np.maximum.accumulate(np.r_[1.0, eq])[1:]) - 1.0))     # in-window MTM maxDD, peak to trough (the peak includes the start)
                    if len(below):
                        cell['fire'].append(int(t0 + below[0]))                       # the hour the stop would first fire in this window
    out = {'starts': n_used, 'horizon_h': horizon_h, 'cells': {}}
    for hz in res:
        for (c2name, risk), v in res[hz].items():
            if not v['stop']:
                continue
            out['cells'][f'{hz}|{c2name}|{risk * 100:g}%'] = dict(starts=len(v['stop']), stop_share=round(float(np.mean(v['stop'])) * 100, 1), median_min_equity_pct=round(float(np.median(v['minq'])) * 100, 1),
                                                                 worst_min_equity_pct=round(float(np.min(v['minq'])) * 100, 1), median_return_pct=round(float(np.median(v['final'])) * 100, 1),
                                                                 worst_return_pct=round(float(np.min(v['final'])) * 100, 1),
                                                                 median_maxdd_pct=round(float(np.median(v['mdd'])) * 100, 1), worst_maxdd_pct=round(float(np.min(v['mdd'])) * 100, 1),
                                                                 n_stop=int(np.sum(v['stop'])), stop_episodes=stop_episodes(v['fire'], grid0_ms))
    return out


def stop_episodes(fire_hours, grid0_ms, gap_h=EPISODE_GAP_H):
    """Overlapping weekly windows share their bad weeks: the first-fire hours of all windows grouped into EPISODES (a new episode when the next first-fire hour is more than `gap_h` after the
    previous one). Returns a list of (first date, last date, number of windows) - the honest count of separate stop events."""
    out = []
    for f in sorted(set(int(x) for x in fire_hours)):
        if out and f - out[-1][1] <= gap_h:
            out[-1][1] = f
        else:
            out.append([f, f])
    n = [sum(1 for x in fire_hours if a <= x <= b) for a, b in out]
    return [(_date(grid0_ms, a), _date(grid0_ms, b), k) for (a, b), k in zip(out, n)]


def fmt_rolling(plan, r, risks, tag=''):
    L = [f"-- plan {plan}{tag}: weekly starts {r['starts']} (6-month windows: {r['starts']['6m']}, to the end: {r['starts']['to_end']}) --"]
    for hz, title in (('6m', '6 months forward'), ('to_end', 'to the end of the span')):
        for c2name in ('c2_on', 'c2_off'):
            for risk in risks:
                c = r['cells'].get(f'{hz}|{c2name}|{risk * 100:g}%')
                if c:
                    L.append(f"  {plan:<7} {title:<24} {c2name.replace('_', ' '):<6} risk {risk * 100:g}%".ljust(62) + f": stop fires in {c['stop_share']:5.1f} % of {c['starts']} starts | min equity vs start median {c['median_min_equity_pct']:+6.1f} %, worst {c['worst_min_equity_pct']:+6.1f} % | "
                             f"final return median {c['median_return_pct']:+7.1f} %, worst {c['worst_return_pct']:+7.1f} %")
    return L


# ------------------------------------------------------------------------------------------------ the equity-stop frequency study (report only)
def equity_stop_study(D, raw, grid0_ms, folds, tier_usd, stress=EQS_STRESS_DEFAULT, plan=EQS_PLAN, risks=EQS_RISKS, cap=EQS_CAP, halves=None, horizon_h=SIX_MONTHS_H):
    """How often the bot's 15 % equity stop (equity below 85 % of the START) would fire for a fresh book started on every weekly date, 6 months forward, plan `plan`, cap `cap`, c2 off, no funding;
    per risk: stop share, episodes (stop_episodes), in-window MTM maxDD and min equity vs start (median / worst), final return (median / worst); plus the full-period cell and the trades' mean R
    with its day-block 95 % lower bound. Two arms: 'base' (the frozen convention, no slippage) and 'stress' (`stress` R extra stop-market slippage on every stop-loss exit). XR.STOP_SLIP_R is
    set per arm and ALWAYS restored."""
    import pit_universe as PU
    lo_h, hi_h = int(folds[0][0]), int(folds[-1][1])
    spec = {plan: dict(plan=plan, moves=(), tie='pess')}
    prev = XR.STOP_SLIP_R
    out = dict(plan=plan, cap=cap, risks=list(risks), stress=float(stress), horizon_h=int(horizon_h), arms={})
    try:
        for arm, slip in (('base', 0.0), ('stress', float(stress))):
            XR.STOP_SLIP_R = slip
            sig, sims = simulate_all(D, raw, grid0_ms, spec, tier_usd)
            sim = sims[plan]
            full = plan_cells(sig, sim, risks, grid0_ms, cap=cap, c2_modes=('c2_off',))
            roll = rolling_start_risk(sig, sim, risks, grid0_ms, lo_h, hi_h, horizon_h=horizon_h, cap=cap, c2_modes=('c2_off',))
            ix = np.nonzero(np.isfinite(sim['R']))[0]
            tk = ix[XR.portfolio(sig['h'][ix], sig['cid'][ix], sim['hold'][ix], sig['score'][ix], sig['side'][ix], cap=cap)]
            ts = (int(grid0_ms) + sig['h'][tk].astype(np.int64) * HOUR_MS) // 1000
            gm = [time.gmtime(int(t)) for t in ts]
            st = PU.arm_stats(sim['R'][tk], [int(t) // 86400 for t in ts], [f"{g.tm_year}H{1 if g.tm_mon <= 6 else 2}" for g in gm], halves)
            out['arms'][arm] = dict(slip=slip, stats=st, full=full, rolling=roll)
    finally:
        XR.STOP_SLIP_R = prev
    return out


def fmt_equity_stop(r):
    n6 = next(iter(r['arms'].values()))['rolling']['starts']['6m']
    L = [f"EQUITY-STOP FREQUENCY (descriptive, report only; risk changes are Ahmed's decision): plan {r['plan']}, cap {r['cap']}, one position per coin, c2 off, label cost, no funding. A fresh book from every "
         f"WEEKLY start, followed {r['horizon_h'] / 730.5:.3g} months forward ({n6} starts); the bot's stop = MTM equity below 85 % of the START (execution.live_equity_baseline). 'in-window MTM maxDD' = peak to trough inside the window "
         f"(the peak includes the start; it is NOT what the stop measures). The windows overlap (weekly starts, 26-week windows): 'episodes' groups the first firings that are at most 30 days apart, "
         f"the count of SEPARATE stop events. Arms: base = no stop slippage (the frozen convention); STRESS = {r['stress']:g} R extra stop-market slippage on every stop-loss exit."]
    for arm, a in r['arms'].items():
        s = a['stats']
        L.append(f"-- arm {'STRESS ' + format(a['slip'], 'g') + ' R' if arm == 'stress' else 'base'}: {s['n']} trades, mean R {s['mean_R']:+.3f}, day-block SE {s['se_day']:.3f}, lb95 {s['lb95']:+.3f}, "
                 f"half-years positive {s['halves_pos']}/{s['halves_n']} --")
        for risk in r['risks']:
            key = f'{risk * 100:g}%'
            c = a['rolling']['cells'].get(f'6m|c2_off|{key}')
            f = a['full']['cells'][f'c2_off|{key}']
            if not c:
                L.append(f"  risk {key}: no 6-month window")
                continue
            ep = c['stop_episodes']
            L.append(f"  risk {key:<5}: stop fires in {c['stop_share']:5.1f} % of {c['starts']} starts ({c['n_stop']} starts, {len(ep)} episode{'s' if len(ep) != 1 else ''}"
                     + (': ' + ', '.join(f'{a0}..{b0} ({k} starts)' if a0 != b0 else f'{a0} ({k})' for a0, b0, k in ep) if ep else '') + ')'
                     + f" | in-window MTM maxDD median {c['median_maxdd_pct']:+6.1f} %, worst {c['worst_maxdd_pct']:+6.1f} % | min equity vs start median {c['median_min_equity_pct']:+6.1f} %, worst {c['worst_min_equity_pct']:+6.1f} %"
                     + f" | 6-month return median {c['median_return_pct']:+6.1f} %, worst {c['worst_return_pct']:+6.1f} % | full period: return {f['return_pct']:+.1f} %, MTM maxDD {f['maxdd_mtm_pct']:.1f} %, "
                     f"worst vs start {f['min_equity_vs_start_pct']:+.1f} %, STOP first {f['stop_first'] or 'never'}")
    return L


# ------------------------------------------------------------------------------------------------ 3: the bot's margin / notional caps at cap 10
def margin_cap_model(sig, sim, risk, cap=10, c2=False, balance=BOT_BALANCE_USD, lev=BOT_LEVERAGE, max_margin=BOT_MAX_TOTAL_MARGIN_USD, max_notional=BOT_MAX_NOTIONAL_USD):
    """The bot's two money caps (execution.py: skipped_notional_cap, then skipped_margin_cap) applied to the portfolio's trades in the portfolio's own order. Sizing as trades.sizing:
    risk_usd = balance x risk (x 0.5 for a c2 half-size trade), notional = risk_usd / (1R / entry), margin = notional / leverage. A trade is skipped when its notional is above `max_notional`
    (checked first) or when the margin already in use plus its own margin is above `max_margin`; a skipped trade opens nothing (no margin, no slot). The balance is fixed (no compounding).
    FIRST-ORDER only: the freed slot of a skipped trade is not given to a later signal, exchange minimum notionals / step sizes are ignored."""
    R = sim['R']
    ix = np.nonzero(np.isfinite(R))[0]
    taken = XR.portfolio(sig['h'][ix], sig['cid'][ix], sim['hold'][ix], sig['score'][ix], sig['side'][ix], cap=cap)
    tk = ix[taken]
    w = XR.same_direction_weights(sig['h'][tk], sim['hold'][tk], sig['side'][tk], cid=sig['cid'][tk], score=sig['score'][tk]) if c2 else np.ones(len(tk))
    order = np.lexsort((sig['cid'][tk], -sig['score'][tk], sig['h'][tk]))
    open_pos, rows = [], []                                     # open: (last_bar, margin)
    for j in order:
        k = tk[j]
        e_bar = int(sig['h'][k]) + 1
        open_pos = [q for q in open_pos if q[0] >= e_bar]
        notional = balance * risk * w[j] * sig['e'][k] / sig['risk'][k]
        margin = notional / lev
        in_use = sum(q[1] for q in open_pos)
        by_notional = bool(notional > max_notional)
        by_margin = (not by_notional) and bool(in_use + margin > max_margin)
        rows.append((len(open_pos) + 1, by_notional, by_margin, notional, in_use))
        if not (by_notional or by_margin):
            open_pos.append((int(sig['h'][k] + sim['hold'][k]), margin))
    if not rows:
        return dict(n=0)
    pos, bn, bm, notional, in_use = (np.array([r[i] for r in rows], dtype=float) for i in range(5))
    blocked = (bn + bm) > 0
    hi = pos >= 6
    return dict(n=len(rows), blocked_pct=round(float(blocked.mean()) * 100, 2), blocked_notional_pct=round(float(bn.mean()) * 100, 2), blocked_margin_pct=round(float(bm.mean()) * 100, 2),
                n_6_to_10=int(hi.sum()), blocked_6_to_10_pct=round(float(blocked[hi].mean()) * 100, 2) if hi.any() else None, blocked_1_to_5_pct=round(float(blocked[~hi].mean()) * 100, 2) if (~hi).any() else None,
                median_notional_usd=round(float(np.median(notional)), 1), p95_notional_usd=round(float(np.percentile(notional, 95)), 1), max_notional_usd=round(float(notional.max()), 1),
                median_margin_in_use_usd=round(float(np.median(in_use)), 1), max_margin_in_use_usd=round(float(in_use.max()), 1), max_open=int(pos.max()))


def fmt_margin_caps(r):
    L = [f"BOT MONEY CAPS at cap 10 (descriptive, report only): balance {BOT_BALANCE_USD:g}$ (fixed), leverage {BOT_LEVERAGE:g}x, MAX_TOTAL_MARGIN {BOT_MAX_TOTAL_MARGIN_USD:g}$, MAX_NOTIONAL_PER_TRADE {BOT_MAX_NOTIONAL_USD:g}$; "
         "sizing as trades.sizing (risk $ = balance x risk, notional = risk $ / (1R / entry), margin = notional / leverage); a trade is skipped when its notional is above the notional cap, else when the margin in use + its own margin is above the margin cap "
         "(execution.py order). 'pos 6-10' = trades that would be the 6th..10th open position. First-order: a skipped trade frees no slot for a later signal; exchange minimum notionals are ignored. "
         "NOTE the live bot's own position limit MAX_OPEN_LIVE (config default 3; Railway value 5 as of 2026-11-23, so the 6th-10th rows below cannot occur live today) comes before all of this."]
    for p, by_risk in r.items():
        for key, m in by_risk.items():
            if not m.get('n'):
                continue
            L.append(f"  {p:<8} {key:<22}: {m['n']} trades | blocked {m['blocked_pct']:5.2f} % (notional cap {m['blocked_notional_pct']:5.2f} %, margin cap {m['blocked_margin_pct']:5.2f} %) | "
                     f"pos 6-10: {m['n_6_to_10']} trades, blocked {('%.2f %%' % m['blocked_6_to_10_pct']) if m['blocked_6_to_10_pct'] is not None else 'n/a'} (pos 1-5: {('%.2f %%' % m['blocked_1_to_5_pct']) if m['blocked_1_to_5_pct'] is not None else 'n/a'}) | "
                     f"notional median {m['median_notional_usd']}$ p95 {m['p95_notional_usd']}$ max {m['max_notional_usd']}$ | margin in use median {m['median_margin_in_use_usd']}$ max {m['max_margin_in_use_usd']}$ | max open {m['max_open']}")
    return L


# ------------------------------------------------------------------------------------------------ 2: stability over shifted windows
def _med_min_max(vals):
    a = np.array([v for v in vals if v is not None and np.isfinite(v)], dtype=float)
    return (float(np.median(a)), float(a.min()), float(a.max())) if len(a) else (None, None, None)


def _signal_overlap(sig_a, sig_b, lo_h):
    """Share of window A's signals (coin, hour) at hours >= lo_h that window B also signals, and the same for B in A (identical models would give 1.0 / 1.0)."""
    a = {(int(c), int(h)) for c, h in zip(sig_a['cid'], sig_a['h']) if h >= lo_h}
    b = {(int(c), int(h)) for c, h in zip(sig_b['cid'], sig_b['h']) if h >= lo_h}
    return (len(a & b) / len(a) if a else None, len(a & b) / len(b) if b else None, len(a), len(b))


def run_stability(D, raw, grid0_ms, wf_fn, tier_usd, base_tr, n_windows=8, step_h=STAB_STEP_H, log=print, plans=STAB_PLANS, caps=STAB_CAPS, risks=STAB_RISKS):
    """The key cells on `n_windows` shifted windows. Window k moves the training start and EVERY fold boundary k x 3 days later (end of the data unchanged), exactly what one more / one fewer
    day of data does to a monthly run (grid0 moves, the folds are anchored to it); each window is a full pinned walk-forward (wf_fn(shift_h) -> (signals, folds), same recipe, thread count and
    seed as the main run). Window 0 is RECOMPUTED and compared with the main run's signals bit for bit (the reproducibility check). Per cell and metric: median / min / max over windows."""
    specs = {p: dict(plan=p, moves=(), tie='pess') for p in plans}
    wins, sig0, folds0, repro = [], None, None, None
    for k in range(n_windows):
        t_start = time.time()
        tr_k, folds_k = wf_fn(k * step_h)
        if k == 0:
            repro = all(np.array_equal(np.asarray(tr_k[f]), np.asarray(base_tr[f])) for f in ('h', 'cid', 'side', 'R', 'hold', 'vol', 'score'))
        Dk = {'coins': D['coins'], 'wf_signals': tr_k}
        sig, sims = simulate_all(Dk, raw, grid0_ms, specs, tier_usd)
        lo_h, hi_h = int(folds_k[0][0]), int(folds_k[-1][1])
        if k == 0:
            sig0, folds0 = sig, folds_k
        ov = _signal_overlap(sig0, sig, max(int(folds0[0][0]), lo_h))
        w = dict(k=k, shift_days=k * step_h / 24.0, folds=len(folds_k), span_days=round((hi_h - lo_h) / 24.0, 1), n_signals=int(len(sig['h'])), overlap_vs_w0=ov[0], overlap_of_w0=ov[1], cells={})
        for p in plans:
            for cap in caps:
                pl = plan_cells(sig, sims[p], risks, grid0_ms, cap=cap, c2_modes=('c2_off',))
                ro = rolling_start_risk(sig, sims[p], risks, grid0_ms, lo_h, hi_h, cap=cap, c2_modes=('c2_off',))
                for r in risks:
                    c = pl['cells'][f'c2_off|{r * 100:g}%']
                    q = ro['cells'].get(f'6m|c2_off|{r * 100:g}%')
                    w['cells'][f'{p}|cap{cap}|{r * 100:g}%'] = dict(n=pl['n'], mean_R=pl['mean_R'], maxdd_mtm_pct=c['maxdd_mtm_pct'], return_pct=c['return_pct'],
                                                                  stop6_pct=q['stop_share'] if q else None, median_return6_pct=q['median_return_pct'] if q else None, starts6=q['starts'] if q else 0)
        w['seconds'] = round(time.time() - t_start)
        wins.append(w)
        log(f"  stability window {k + 1}/{n_windows} (shift {w['shift_days']:g} d): {w['n_signals']} signals, {w['seconds']} s")
    agg = {}
    for key in wins[0]['cells']:
        agg[key] = {m: _med_min_max([w['cells'][key][m] for w in wins]) for m in ('mean_R', 'maxdd_mtm_pct', 'stop6_pct', 'median_return6_pct')}
    rank_first = {p: 0 for p in plans}
    for cap in caps:
        for w in wins:
            best = max(plans, key=lambda p: w['cells'][f'{p}|cap{cap}|{risks[0] * 100:g}%']['mean_R'])
            rank_first[best] += 1
    return dict(windows=wins, agg=agg, reproduced=repro, step_days=step_h / 24.0, rank_first_counts=rank_first, plans=list(plans), caps=list(caps), risks=list(risks))


def fmt_stability(r, threads=None):
    n = len(r['windows'])
    L = [f"STABILITY OVER SHIFTED WINDOWS (descriptive, report only): {n} full walk-forwards (same recipe, seed 7, {threads} threads, train_q95, label cost; pinned), window k = the training start and EVERY quarterly fold boundary "
         f"moved {r['step_days']:g} x k days later (end of the data unchanged); this is the effect of one more or fewer day of data on a monthly run (the 3-year window start, and with it the folds, is anchored to the end date). "
         f"Reproducibility: window 0 recomputed vs the main run's signals = {'IDENTICAL' if r['reproduced'] else 'DIFFERENT (the run is NOT reproducible - read nothing into the spread below)'}. "
         "c2 off, no funding. Per cell: median [min .. max] over windows."]
    L.append('  per window: ' + ' | '.join(f"k={w['k']}: {w['n_signals']} sig, {w['folds']} folds, span {w['span_days']:g} d, overlap with w0 {'-' if w['overlap_vs_w0'] is None else '%.0f %%' % (w['overlap_vs_w0'] * 100)}" for w in r['windows']))
    L.append(f"  best mean R at risk {r['risks'][0] * 100:g}% by window and cap (count of windows x caps where the plan has the highest mean R): " + ', '.join(f'{p} {c}' for p, c in r['rank_first_counts'].items()))

    def f(t, d=3, sign=True):
        return 'n/a' if t[0] is None else (f'{t[0]:+.{d}f} [{t[1]:+.{d}f} .. {t[2]:+.{d}f}]' if sign else f'{t[0]:.{d}f} [{t[1]:.{d}f} .. {t[2]:.{d}f}]')
    for key, a in r['agg'].items():
        p, cap, risk = key.split('|')
        L.append(f"  {p:<8} {cap:<6} risk {risk:>5}: mean R {f(a['mean_R'])} | MTM maxDD {f(a['maxdd_mtm_pct'], 1)} % | 6-month stop share {f(a['stop6_pct'], 1, False)} % | 6-month median return {f(a['median_return6_pct'], 1)} %")
    return L


# ------------------------------------------------------------------------------------------------ the batch (each part isolated: a failing part never stops the others)
def run_batch2(D, raw, grid0_ms, span_h, folds, workdir, tier_usd, log=print, loader=load_all_funding):
    """Returns (dict, text). Parts: sl_variants (exploratory), funding (decision table with funding), rolling (rolling-start risk)."""
    specs = spec_list()
    out, text = {}, []
    prev_fund = set_funding(None)                    # this batch charges funding itself (with / without next to each other): never twice
    try:
        sig, sims = simulate_all(D, raw, grid0_ms, specs, tier_usd)
    finally:
        set_funding(prev_fund)
    n = len(sig['h'])
    log(f'  batch2: {n} tier signals simulated under {len(specs)} specs')
    # ---- 3: funding
    try:
        symbols = list(D['coins'])
        start_ms = int(grid0_ms)
        end_ms = int(grid0_ms) + (int(sig['h'].max()) + 60) * HOUR_MS
        fund = loader(symbols, os.path.join(workdir, 'funding'), start_ms, end_ms, log=log)
        cover = {s: (float(a[-1, 0]) if len(a) else None) for s, a in fund.items()}
        have = sum(1 for v in cover.values() if v is not None)
        last_cover = max((v for v in cover.values() if v is not None), default=None)
        te_end = sig['te'] + sims['TP1']['hold'] * HOUR_MS
        coin_cover = np.array([cover[symbols[int(c)]] if cover[symbols[int(c)]] is not None else -1.0 for c in sig['cid']])
        covered = np.isfinite(sig['e']) & (te_end <= coin_cover)
        fres = {'coins_with_funding': have, 'coins': len(symbols), 'data_until': time.strftime('%Y-%m-%d', time.gmtime(last_cover / 1000)) if last_cover else None,
                'trades_fully_covered_pct': round(float(covered[np.isfinite(sig['e'])].mean()) * 100, 1) if np.isfinite(sig['e']).any() else None, 'plans': {}}
        text += [f"FUNDING (descriptive, report only): historical USD-M funding rates from the data.binance.vision monthly archive (no REST), charged to every trade by holding time and side (a long pays a positive rate, a short receives it), "
                 f"in R at the trade's own 1R; the full notional is charged for the whole hold (conservative for plans that close half early). {have} of {len(symbols)} coins have a perpetual funding file; data until {fres['data_until']}; "
                 f"{fres['trades_fully_covered_pct']} % of the TP1 trades lie fully inside the covered period (the rest pay 0 for the missing weeks: understated for the newest trades)."]
        for p in PLANS:
            sim = sims[p]
            R_adj = sim['R'].copy()
            p_adj = list(sim['path'])
            costs = np.zeros(n)
            for k in np.nonzero(np.isfinite(sim['R']))[0]:
                ev = fund.get(symbols[int(sig['cid'][k])])
                if ev is not None and len(ev):
                    R_adj[k], p_adj[k], costs[k] = funding_adjust(sim['R'][k], sim['path'][k], int(sig['side'][k]), sig['e'][k], sig['risk'][k], int(sig['te'][k]), ev)
            pl = plan_cells(sig, sim, TABLE_RISKS, grid0_ms, R_adj, p_adj)
            base = plan_cells(sig, sim, TABLE_RISKS, grid0_ms)
            fres['plans'][p] = {'with_funding': pl, 'without_funding': base, 'mean_funding_cost_R_per_trade': round(float(np.nanmean(costs[np.isfinite(sim['R'])])), 4)}
            text.append(f"-- plan {p}: mean funding cost {fres['plans'][p]['mean_funding_cost_R_per_trade']:+.4f} R per trade (positive = a cost); mean R without funding {base['mean_R']:+.3f}, WITH funding {pl['mean_R']:+.3f} --")
            for line in fmt_cells(p + ' +fund', pl, TABLE_RISKS)[1:]:
                text.append(line)
        out['funding'] = fres
    except Exception as e:  # noqa: BLE001
        text.append(f'FUNDING (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
    # ---- 1: rolling starts
    try:
        lo_h, hi_h = int(folds[0][0]), int(folds[-1][1])
        roll = {}
        text += [f"ROLLING-START RISK (descriptive, report only): a fresh book (cap 5) from every WEEKLY start date in the walk-forward span ({lo_h}..{hi_h} h); the equity (MTM) is followed 6 months forward and to the end of the span; "
                 "the bot's stop = equity below 85 % of the START. Per cell: the share of starts where the stop fires, the minimum equity vs the start (median / worst over starts) and the final return (median / worst). No funding."]
        for p in PLANS:
            roll[p] = rolling_start_risk(sig, sims[p], ROLL_RISKS, grid0_ms, lo_h, hi_h)
            text += fmt_rolling(p, roll[p], ROLL_RISKS)
        out['rolling'] = roll
    except Exception as e:  # noqa: BLE001
        text.append(f'ROLLING-START RISK (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
    # ---- 4: cap 5 vs cap 10 (TP2)
    try:
        capres = {'plan': CAP_PLAN, 'decision': {}, 'rolling': {}}
        text += [f"CAP 5 vs CAP 10 (descriptive, report only, plan {CAP_PLAN}, risk 0.25 / 0.35 / 0.5 %, c2 off and on, no funding): the same walk-forward signals and the same simulator, only the portfolio cap (maximum concurrent positions, one per coin) differs. "
                 "c2 keeps its definition (the 4th, 5th, ... concurrent same-direction position at half size), so at cap 10 it halves up to seven positions per side, not two. The cap 5 rows equal the decision table and the rolling-start block."]
        lo_h, hi_h = int(folds[0][0]), int(folds[-1][1])
        for cap in CAPS:
            pl = plan_cells(sig, sims[CAP_PLAN], CAP_RISKS, grid0_ms, cap=cap)
            capres['decision'][cap] = pl
            text += fmt_cells(f'{CAP_PLAN} cap {cap}', pl, CAP_RISKS)
        for cap in CAPS:
            r = rolling_start_risk(sig, sims[CAP_PLAN], CAP_RISKS, grid0_ms, lo_h, hi_h, cap=cap)
            capres['rolling'][cap] = r
            text += fmt_rolling(CAP_PLAN, r, CAP_RISKS, tag=f' cap {cap}')
        out['cap_compare'] = capres
    except Exception as e:  # noqa: BLE001
        text.append(f'CAP 5 vs CAP 10 (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
    # ---- 3: the bot's money caps at cap 10
    try:
        mc = {}
        for p in PLANS:
            mc[p] = {}
            for risk in MARGIN_RISKS:
                for c2 in (False, True):
                    mc[p][f"risk {risk * 100:g}% c2 {'on' if c2 else 'off'}"] = margin_cap_model(sig, sims[p], risk, cap=10, c2=c2)
        out['margin_caps'] = mc
        text += fmt_margin_caps(mc)
    except Exception as e:  # noqa: BLE001
        text.append(f'BOT MONEY CAPS (descriptive): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
    # ---- 2: exploratory SL-to-entry variants
    try:
        sl = {}
        text += ['SL-TO-ENTRY VARIANTS on the live SPOT setup - EXPLORATORY, NOT PRE-REGISTERED, descriptive only (B1 was on futures and found no evidence for s1-s5): s1 = TP3 + SL to entry after TP1, s3 = CURRENT + SL to entry at +1R, '
                 's5 = TP2 + SL to entry after TP1 (as in PREREG_B1); s6 = NEW: CURRENT with the SL moved to ENTRY for the remaining half after the 2R (TP2) leg fills. "pess" = the moved SL is live inside the trigger bar (the worst-case '
                 'same-bar rule), "opt" = from the next bar (bracket). Same cells as the decision table at 0.25 % and 0.35 % risk, no funding. References = the plain plans.']
        for name in list(PLANS) + [k for k in specs if k not in PLANS]:
            sl[name] = plan_cells(sig, sims[name], SL_RISKS, grid0_ms)
            text += fmt_cells(name, sl[name], SL_RISKS)
        out['sl_variants'] = sl
    except Exception as e:  # noqa: BLE001
        text.append(f'SL VARIANTS (exploratory): NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:160]})')
    return out, chr(10).join(text)
