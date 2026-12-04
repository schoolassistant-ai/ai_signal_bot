"""B2 macro-events research (RESEARCH ONLY: pure numpy functions, no network, no keys, never imports bot.py / execution / trades).

Pre-registered in research/PREREG_B2_MACRO_EVENTS.md (FROZEN 2026-11-18). Driven by train_futures.stage_I (JOB_MODE=macro). Reuses exit_research's simulator, portfolio,
equity/MTM, statistics and bootstrap UNCHANGED (neither exit_research.py nor sl_research.py is edited).

Rules (each tested separately vs CURRENT and TP1, on the same signals):
  e1a  no entry with t_e in [T - 2 h, T + 3 h] of any event            e1b  no entry with t_e in [T - 12 h, T + 3 h]
  e2   a trade OPEN at an event whose coin/type rho >= 1.0 (median event-bar range / 1R over that coin's PAST events of the same type, >= 6 of them) is closed at the
       OPEN of the event bar (decided at the close of the previous bar, one extra taker side); entries in [T - 2 h, T + 3 h] of such an event are skipped
  e3   HALF size for a trade whose entry is in [T - 12 h, T + 3 h]
Conventions: signal at the close of bar i, entry t_e = open of bar i+1 = grid0 + (hh+1) h; the event bar is the hourly bar that contains the release (CPI/NFP: floor(T); FOMC: T).
"""
import csv
import hashlib
import os
from datetime import datetime, timezone

import numpy as np

import exit_research as XR
import sl_research as SR
from exit_research import BASELINES, MAXB, StudyStop, boot_maxdd_diff, equity, holm, mtm_maxdd, p_two_sided, paired, welch, _half_years, _need_pos, _stats

HOUR_MS = 3_600_000
EVENT_SHA256 = '3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b'      # research/data/macro_events.csv (LF line endings) as frozen 2026-11-18
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'research', 'data', 'macro_events.csv')
EXPECTED_COUNTS = {('2023', 'FOMC'): 8, ('2023', 'NFP'): 11, ('2023', 'CPI'): 11, ('2024', 'FOMC'): 8, ('2024', 'NFP'): 12, ('2024', 'CPI'): 12,
                   ('2025', 'FOMC'): 8, ('2025', 'NFP'): 11, ('2025', 'CPI'): 11, ('2026', 'FOMC'): 7, ('2026', 'NFP'): 11, ('2026', 'CPI'): 11}
ALLOWED_TIMES = {'FOMC': ('18:00', '19:00'), 'CPI': ('12:30', '13:30'), 'NFP': ('12:30', '13:30')}
TYPES = ('FOMC', 'CPI', 'NFP')
NARROW, WIDE = (2, 3), (12, 3)                           # (hours before, hours after)
RHO_MIN, MIN_HIST = 1.0, 6
COVERED_UNTIL_MS = int(datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc).timestamp() * 1000)      # the first scheduled release NOT in the file (NFP 2026-12-04 13:30 UTC): the data must end before it
RULES = ('e1a', 'e1b', 'e2', 'e3')
MIN_AFFECTED = 40
D_MIN = {'e1a': 0.10, 'e1b': 0.10, 'e2': 0.10, 'e3': 0.05}
B_MEAN_WORSE, B_DD_WORSE, R_DD_BETTER = 0.005, 0.01, 0.02
MIN_HALF_AFFECTED = 5


# ------------------------------------------------------------------------------------------------ the event file
def load_events(path=CSV_PATH, sha256=EVENT_SHA256, counts=EXPECTED_COUNTS):
    """Reads the static calendar (no network). Integrity 4: sha256 of the file (CRLF normalised to LF), header, study=1 rows strictly increasing in UTC time, per-year per-type
    counts, a source URL on every row, allowed times of day (study=0 rows are exempt and never read). Returns dict(t_ms int64, typ int8 (index in TYPES), n, lines).
    sha256=None / counts=None skip those two checks (tests only)."""
    raw = open(path, 'rb').read().replace(b'\r\n', b'\n')
    got = hashlib.sha256(raw).hexdigest()
    if sha256 is not None and got != sha256:
        raise ValueError(f'macro_events.csv sha256 {got} != the frozen {sha256}: any change of the file is a NEW pre-registration version')
    rows = list(csv.DictReader(raw.decode('utf-8').splitlines()))
    if not rows or list(rows[0]) != ['date', 'time_utc', 'type', 'source_url', 'note', 'study']:
        raise ValueError('macro_events.csv: unexpected header')
    t, ty, cnt = [], [], {}
    for r in rows:
        if not r['source_url'].startswith('https://'):
            raise ValueError(f'macro_events.csv: row {r["date"]} has no source URL')
        if r['study'] not in ('0', '1'):
            raise ValueError(f'macro_events.csv: row {r["date"]} study={r["study"]!r}')
        if r['study'] != '1':
            continue
        if r['type'] not in TYPES or r['time_utc'] not in ALLOWED_TIMES[r['type']]:
            raise ValueError(f'macro_events.csv: row {r["date"]} {r["type"]} {r["time_utc"]} is not an allowed release time')
        dt = datetime.strptime(r['date'] + ' ' + r['time_utc'], '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc)
        if t and int(dt.timestamp() * 1000) <= t[-1]:
            raise ValueError(f'macro_events.csv: row {r["date"]} is not strictly after the previous one')
        t.append(int(dt.timestamp() * 1000))
        ty.append(TYPES.index(r['type']))
        cnt[(r['date'][:4], r['type'])] = cnt.get((r['date'][:4], r['type']), 0) + 1
    if counts is not None and cnt != counts:
        raise ValueError(f'macro_events.csv: per-year/type counts {sorted(cnt.items())} != the frozen {sorted(counts.items())}')
    return dict(t_ms=np.array(t, dtype=np.int64), typ=np.array(ty, dtype=np.int64), n=len(t), sha256=got,
                lines=[f'INTEGRITY 4 (event file): sha256 {got} OK, {len(t)} study events (' + ', '.join(f'{y} {k} {v}' for (y, k), v in sorted(cnt.items())) + '), strictly increasing, allowed times only -> OK'])


def empty_events():
    return dict(t_ms=np.zeros(0, np.int64), typ=np.zeros(0, np.int64), n=0)


def in_window(t_e, T_ms, before_h, after_h):
    """For every entry time t_e (ms): is there an event with T - before <= t_e <= T + after? Returns (mask, index of the first such event, -1 where none)."""
    t_e = np.asarray(t_e, dtype=np.int64)
    if len(T_ms) == 0:
        return np.zeros(len(t_e), bool), np.full(len(t_e), -1, np.int64)
    idx = np.searchsorted(T_ms + after_h * HOUR_MS, t_e, side='left')
    ok = idx < len(T_ms)
    idc = np.minimum(idx, len(T_ms) - 1)
    ok &= (T_ms[idc] - before_h * HOUR_MS) <= t_e
    return ok, np.where(ok, idc, -1)


def event_ratios(ctx, B_ms, typ):
    """Per event k and ONE coin: ratio_k = (high - low of the event bar) / (2 x ATR14 at the bar before it) (nan where the coin has no genuine bar / ATR there), the number of
    prior same-type ratios, and rho_k = their median (nan below MIN_HIST). Only events of the same type strictly BEFORE k are used (their bars are complete at the decision time)."""
    a = ctx['a']
    a0 = int(a[0, 0])
    n = len(a)
    ratio = np.full(len(B_ms), np.nan)
    for k, b in enumerate(B_ms):
        ib = int((int(b) - a0) // HOUR_MS)
        if 1 <= ib < n and (int(b) - a0) % HOUR_MS == 0 and a[ib, 7] == 0 and np.isfinite(ctx['atr'][ib - 1]) and ctx['atr'][ib - 1] > 0:
            ratio[k] = (ctx['h'][ib] - ctx['l'][ib]) / (2.0 * ctx['atr'][ib - 1])
    rho = np.full(len(B_ms), np.nan)
    nprev = np.zeros(len(B_ms), np.int64)
    for ty in range(len(TYPES)):
        prev = []
        for k in np.nonzero(typ == ty)[0]:
            nprev[k] = len(prev)
            if len(prev) >= MIN_HIST:
                rho[k] = float(np.median(prev))
            if np.isfinite(ratio[k]):
                prev.append(float(ratio[k]))
    return ratio, nprev, rho


# ------------------------------------------------------------------------------------------------ the study
def _calmar(ret, mtm):
    return ret / abs(mtm) if mtm else float('inf')


def _own_taken(mask, h, cid, hold, score, side):
    """Portfolio re-run on the signals in `mask` (skipped signals do not exist): returns the taken mask over ALL signals."""
    out = np.zeros(len(h), bool)
    ix = np.nonzero(mask)[0]
    if len(ix):
        out[ix] = XR.portfolio(h[ix], cid[ix], hold[ix], score[ix], side[ix])
    return out


def run_macro_study(sig, coin_loader, btc, events, grid0_ms, span_h, log=print, guard_fn=None, regression=SR.T21_BASELINE, export=None):
    """sig: dict h, cid, side, score (test-fold signals of the primary tier, vol24 >= 10M$). coin_loader(cid) -> dense float64 [n,8] raw bars or None. btc: the BTCUSDT dense array.
    events: load_events() result (t_ms sorted, typ). regression: the T2.1 numbers for integrity 3 (None = skip, tests only). Returns (results dict, text report)."""
    import features as F
    h, cid, side = (np.asarray(sig[k], dtype=np.int64) for k in ('h', 'cid', 'side'))
    score = np.asarray(sig['score'], dtype=np.float64)
    n = len(h)
    T = np.asarray(events['t_ms'], dtype=np.int64)
    typ = np.asarray(events['typ'], dtype=np.int64)
    B = (T // HOUR_MS) * HOUR_MS                                     # open time of the event bar
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}

    def coin_ctx(c):
        a = coin_loader(int(c))
        if a is None:
            return None
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        return dict(a=a, o=o, h=hi, l=lo, c=cl, atr=F.rma(F.tr(hi, lo, cl), 14))

    def bar_index(a, hh):
        return int((grid0_ms + int(hh) * HOUR_MS - int(a[0, 0])) // HOUR_MS)

    # ---- phase 0: every signal: baselines + the e2 variant of each baseline (only where a qualifying event decision falls inside the trade)
    base = {p: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64)) for p in BASELINES}
    e2 = {p: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64), ehold=np.zeros(n, np.int64), fired=np.zeros(n, bool)) for p in BASELINES}
    skip2 = np.zeros(n, bool)
    nohist = {p: np.zeros(n, bool) for p in BASELINES}
    valid = np.zeros(n, bool)
    qual_by_coin = {}
    for c, idxs in by_coin.items():
        if guard_fn:
            guard_fn(f'I study phase 0 coin {c}')
        ctx = coin_ctx(c)
        if ctx is None:
            continue
        if len(T):
            _ratio, nprev, rho = event_ratios(ctx, B, typ)
            hist_ok = nprev >= MIN_HIST
            qual = hist_ok & np.isfinite(rho) & (rho >= RHO_MIN)
        else:
            hist_ok = qual = np.zeros(0, bool)
        qual_by_coin[c] = qual
        Tq = T[qual]
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            if i < 0 or i + MAXB >= len(ctx['o']) or not np.isfinite(ctx['atr'][i]) or ctx['atr'][i] <= 0:
                continue
            valid[k] = True
            te = grid0_ms + (int(h[k]) + 1) * HOUR_MS
            skip2[k] = bool(in_window(np.array([te]), Tq, *NARROW)[0][0])
            wn, wi = in_window(np.array([te]), T, *NARROW)
            args = (ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]))
            for p in BASELINES:
                r = XR.simulate(*args, XR.PLANS[p])
                base[p]['R'][k], base[p]['hold'][k] = r['R'], r['hold']
                e2[p]['R'][k], e2[p]['hold'][k], e2[p]['ehold'][k] = r['R'], r['hold'], r['ehold']
                lo_ = np.searchsorted(B, te + HOUR_MS, side='left')
                hi_ = np.searchsorted(B, te + (r['hold'] - 1) * HOUR_MS, side='right') if r['hold'] >= 2 else lo_
                ev = np.arange(lo_, hi_)                           # events whose decision bar (= the bar before the event bar) lies inside this trade, still open after it
                dec = {int((B[j] - te) // HOUR_MS) for j in ev if qual[j]}
                nohist[p][k] = bool(any(not hist_ok[j] for j in ev) or (wn[0] and not hist_ok[wi[0]]))
                if dec:
                    r2 = XR.simulate(*args, XR.PLANS[p], rule=lambda m, d=dec: m in d)
                    e2[p]['R'][k], e2[p]['hold'][k], e2[p]['ehold'][k], e2[p]['fired'][k] = r2['R'], r2['hold'], r2['ehold'], r2['fired']
    n_dropped = int(n - valid.sum())
    log(f'  study: {int(valid.sum())} of {n} signals simulated ({n_dropped} dropped: data end within 48 bars / no ATR)')
    keep = np.nonzero(valid)[0]
    h, cid, side, score, skip2 = h[keep], cid[keep], side[keep], score[keep], skip2[keep]
    for p in BASELINES:
        base[p] = {k: v[keep] for k, v in base[p].items()}
        e2[p] = {k: v[keep] for k, v in e2[p].items()}
        nohist[p] = nohist[p][keep]
    n = len(h)
    t_e = (grid0_ms + (h + 1) * HOUR_MS).astype(np.int64)
    # ---- rule inputs for a given event table (the pipeline an EMPTY table must leave identical to the baseline: integrity 3b)
    def rule_inputs(Tm, skip_e2, e2_arrays):
        s1b = in_window(t_e, Tm, *WIDE)[0]
        return dict(e1a=in_window(t_e, Tm, *NARROW)[0], e1b=s1b, e2=skip_e2, w3=np.where(s1b, 0.5, 1.0), e2arr=e2_arrays)

    ri = rule_inputs(T, skip2, e2)
    taken = {p: XR.portfolio(h, cid, base[p]['hold'], score, side) for p in BASELINES}
    own = {}                                                         # own[p][rule] = dict(taken mask, R, hold, ehold, w)
    for p in BASELINES:
        b = base[p]
        own[p] = {
            'e1a': dict(taken=_own_taken(~ri['e1a'], h, cid, b['hold'], score, side), R=b['R'], ehold=b['hold'], w=np.ones(n)),
            'e1b': dict(taken=_own_taken(~ri['e1b'], h, cid, b['hold'], score, side), R=b['R'], ehold=b['hold'], w=np.ones(n)),
            'e2': dict(taken=_own_taken(~ri['e2'], h, cid, e2[p]['hold'], score, side), R=e2[p]['R'], ehold=e2[p]['ehold'], w=np.ones(n)),
            'e3': dict(taken=taken[p].copy(), R=b['R'], ehold=b['hold'], w=ri['w3']),
        }
    # integrity 3b: an EMPTY event table leaves every rule identical to its baseline (taken set, R, hold, ehold, weights)
    z = np.zeros(0, np.int64)
    e0 = rule_inputs(z, np.zeros(n, bool), {p: dict(R=base[p]['R'].copy(), hold=base[p]['hold'].copy(), ehold=base[p]['hold'].copy(), fired=np.zeros(n, bool)) for p in BASELINES})
    bad3b = int(e0['e1a'].any() or e0['e1b'].any() or e0['e2'].any() or not np.all(e0['w3'] == 1.0))
    for p in BASELINES:
        b = base[p]
        for rule, tk, arr in (('e1a', _own_taken(~e0['e1a'], h, cid, b['hold'], score, side), b), ('e1b', _own_taken(~e0['e1b'], h, cid, b['hold'], score, side), b),
                              ('e2', _own_taken(~e0['e2'], h, cid, e0['e2arr'][p]['hold'], score, side), e0['e2arr'][p]), ('e3', taken[p].copy(), b)):
            bad3b += int(not (np.array_equal(tk, taken[p]) and np.array_equal(arr['R'], b['R']) and np.array_equal(arr['hold'], b['hold'])))
    lines = [f'INTEGRITY 3b (a rule with an EMPTY event list == its baseline: taken set, R, hold, weights, both plans, 4 rules): {bad3b} differences -> {"OK" if not bad3b else "FAILED"}']
    if bad3b:
        raise StudyStop('integrity check 3b failed:\n' + '\n'.join(lines))
    # ---- phase 2: paths of every trade the comparisons need
    need = {p: taken[p] | own[p]['e1a']['taken'] | own[p]['e1b']['taken'] | own[p]['e2']['taken'] for p in BASELINES}
    path_b = {p: [None] * n for p in BASELINES}
    path_2 = {p: [None] * n for p in BASELINES}
    union = need['CURRENT'] | need['TP1']
    by_coin2 = {}
    for j in np.nonzero(union)[0]:
        by_coin2.setdefault(int(cid[j]), []).append(j)
    for c, js in by_coin2.items():
        if guard_fn:
            guard_fn(f'I study phase 2 coin {c}')
        ctx = coin_ctx(c)
        qual = qual_by_coin[c]
        for j in js:
            i = bar_index(ctx['a'], h[j])
            te = int(t_e[j])
            args = (ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[j]))
            for p in BASELINES:
                if not need[p][j]:
                    continue
                b = XR.simulate(*args, XR.PLANS[p])
                path_b[p][j] = b['path']
                path_2[p][j] = b['path']
                if e2[p]['fired'][j]:
                    lo_ = np.searchsorted(B, te + HOUR_MS, side='left')
                    hi_ = np.searchsorted(B, te + (b['hold'] - 1) * HOUR_MS, side='right') if b['hold'] >= 2 else lo_
                    dec = {int((B[k] - te) // HOUR_MS) for k in range(lo_, hi_) if qual[k]}
                    r2 = XR.simulate(*args, XR.PLANS[p], rule=lambda m, d=dec: m in d)
                    if (r2['R'], r2['hold'], r2['ehold']) != (e2[p]['R'][j], e2[p]['hold'][j], e2[p]['ehold'][j]):
                        raise StudyStop(f'e2 re-simulation differs from phase 0 on signal {j}')
                    path_2[p][j] = r2['path']
    bad3c = checked3c = 0
    for c, js in by_coin2.items():
        ctx = coin_ctx(c)
        for j in js:
            i = bar_index(ctx['a'], h[j])
            args = (ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[j]))
            for p in BASELINES:
                if need[p][j]:
                    b0 = XR.simulate(*args, XR.PLANS[p])
                    b1 = XR.simulate(*args, XR.PLANS[p], rule=lambda m: False)
                    bad3c += int(not ((b0['R'], b0['hold'], b0['ehold'], b0['fired'], b0['path']) == (b1['R'], b1['hold'], b1['ehold'], b1['fired'], b1['path'])
                                      and b0['R'] == base[p]['R'][j] and b0['hold'] == base[p]['hold'][j]))
                    checked3c += 1
    lines.append(f'INTEGRITY 3c (a never-firing rule == the baseline on every path-simulated trade, R/hold/ehold/fired/path, and == the phase-0 numbers): {checked3c} checks, {bad3c} differences -> {"OK" if not bad3c else "FAILED"}')
    if bad3c:
        raise StudyStop('integrity check 3c failed:\n' + '\n'.join(lines))
    out = dict(n_signals=int(n), n_dropped=n_dropped, baselines={}, integrity=dict(i3b_bad=bad3b, i3c_bad=bad3c, i3c_checked=checked3c, events=int(len(T))))
    grid_half = _half_years(h, grid0_ms)
    span_months = max(span_h / 730.5, 1e-9)
    lines.append(f'B2 MACRO-EVENTS STUDY (pre-registered, research/PREREG_B2_MACRO_EVENTS.md, frozen 2026-11-18): {n} signals (tier >= 10M$; {n_dropped} dropped before it), {len(T)} study events, '
                 f'{int(taken["CURRENT"].sum())} taken under CURRENT / {int(taken["TP1"].sum())} under TP1 (portfolio cap 5, one position per coin, risk 0.25 %)')
    reg = []
    for p in (BASELINES if regression else ()):
        t_idx = np.nonzero(taken[p])[0]
        sb = _stats(base[p]['R'][t_idx])
        mtm = mtm_maxdd(h[t_idx], base[p]['hold'][t_idx], base[p]['R'][t_idx], [path_b[p][k] for k in t_idx])
        ref = regression[p]
        ok = sb['n'] == ref['n'] and abs(sb['mean'] - ref['mean']) < 0.0006 and abs(mtm - ref['mtm']) < 0.0006
        reg.append(f'{p}: n {sb["n"]} (T2.1 {ref["n"]}), mean {sb["mean"]:+.3f} ({ref["mean"]:+.3f}), MTM maxDD {mtm * 100:.1f} % ({ref["mtm"] * 100:.1f} %) -> {"OK" if ok else "FAILED"}')
    lines.append('INTEGRITY 3 (baselines reproduce RESULTS_T2_1): ' + (' | '.join(reg) if reg else 'SKIPPED (tests only)'))
    if any('FAILED' in r for r in reg):
        raise StudyStop('integrity check 3 failed: the baselines do not reproduce RESULTS_T2_1\n' + '\n'.join(lines))
    # ---- the comparison
    p_all, ids_all = [], []
    for p in BASELINES:
        t_idx = np.nonzero(taken[p])[0]
        Rb, hb = base[p]['R'][t_idx], base[p]['hold'][t_idx]
        hy_t = grid_half[t_idx]
        halves = sorted(set(hy_t))
        sd = side[t_idx]
        base_ret, base_dd = equity(h[t_idx], hb, Rb)
        base_mtm = mtm_maxdd(h[t_idx], hb, Rb, [path_b[p][k] for k in t_idx])
        sb = _stats(Rb)
        base_cal = _calmar(base_ret, base_mtm)
        if export is not None:                               # report only (batch1_pit: day-block SEs next to every row); nothing below reads it
            export[(p, 'baseline')] = dict(h=h[t_idx].copy(), R=Rb.copy())
        lines += ['', f'== baseline {p}: n {sb["n"]}, mean R {sb["mean"]:+.3f} (SE {sb["se"]:.3f}), win {sb["win"] * 100:.0f} %, PF {sb["pf"]:.2f}, return {base_ret * 100:+.1f} %, maxDD {base_dd * 100:.1f} %, '
                       f'MTM maxDD {base_mtm * 100:.1f} %, Calmar {base_cal:.2f}, {sb["n"] / span_months:.1f} trades/month']
        te_t = t_e[t_idx]
        wa = in_window(te_t, T, *NARROW)[0]
        wb, wi_w = in_window(te_t, T, *WIDE)
        etype = (typ[np.maximum(wi_w, 0)] if len(typ) else np.full(len(t_idx), -1))
        fired = e2[p]['fired'][t_idx]
        aff = {'e1a': wa, 'e1b': wb, 'e2': fired, 'e3': wb}
        dvec = {'e1a': -Rb, 'e1b': -Rb, 'e2': e2[p]['R'][t_idx] - Rb, 'e3': -0.5 * Rb}
        tests = {r: paired(dvec[r][aff[r]]) for r in RULES}
        pv = [p_two_sided(tests[r]['t']) if aff[r].sum() >= 2 else 1.0 for r in RULES]
        adj, _ = holm(pv)
        holm_p = dict(zip(RULES, adj))
        p_all += pv
        ids_all += [(p, r) for r in RULES]
        lines.append('rule  n-aff  no-hist  aff-meanR  d(mean)  SE     t     Holm-p | own-n  own-meanR  diff    MTM-dd   Calmar  | verdict')
        rows_out = {}
        for r in RULES:
            o = own[p][r]
            oi = np.nonzero(o['taken'])[0]
            Ro, eho, wo = o['R'][oi], o['ehold'][oi], o['w'][oi]
            ret, dd = equity(h[oi], eho, Ro, weight=wo)
            pths = [path_2[p][k] if r == 'e2' else path_b[p][k] for k in oi]
            mtm = mtm_maxdd(h[oi], eho, Ro, pths, weight=wo)
            cal = _calmar(ret, mtm)
            na = int(aff[r].sum())
            d = tests[r]
            dm = dvec[r][aff[r]]
            thr = D_MIN[r]
            a_ok = bool(na >= MIN_AFFECTED and d['mean'] >= thr and d['t'] >= 2 and holm_p[r] < 0.05)
            diff_mean = float(Ro.mean() - sb['mean'])
            b_ok = bool(diff_mean >= -B_MEAN_WORSE and mtm >= base_mtm - B_DD_WORSE)
            half_stats = [(hk, int((aff[r] & (hy_t == hk)).sum()), (float(dvec[r][aff[r] & (hy_t == hk)].mean()) if (aff[r] & (hy_t == hk)).any() else float('nan'))) for hk in halves]
            eff = [x for x in half_stats if x[1] >= MIN_HALF_AFFECTED]
            pos_aff = sum(1 for x in eff if x[2] > 0)
            sides_ok = all(float(dvec[r][aff[r] & (sd == x)].mean()) > 0 for x in (1, -1) if (aff[r] & (sd == x)).any())
            bo = boot_maxdd_diff(h[oi], eho, Ro, wo, h[t_idx], hb, Rb, None, span_h)
            hy_o = grid_half[oi]
            pos_r = 0
            for hk in halves:
                sel = hy_o == hk
                if sel.any():
                    rr, _ = equity(h[oi][sel], eho[sel], Ro[sel], weight=wo[sel])
                    pos_r += int(rr > 0)
            improvement = bool(a_ok and b_ok and cal > base_cal and len(eff) > 0 and pos_aff >= _need_pos(len(eff)) and sides_ok)
            risk_red = bool(a_ok and b_ok and not improvement and (mtm - base_mtm) >= R_DD_BETTER and bo[0] >= R_DD_BETTER and cal > base_cal and pos_r >= _need_pos(len(halves)))
            verdict = 'underpowered: no verdict' if na < MIN_AFFECTED else 'IMPROVEMENT' if improvement else 'RISK REDUCTION' if risk_red else 'no evidence'
            nh = int(nohist[p][t_idx].sum()) if r == 'e2' else 0                  # taken trades the e2 rule could not be applied to (an event in their life / window without 6 prior same-type events)
            am = float(Rb[aff[r]].mean()) if na else float('nan')
            ua = Rb[~aff[r]]
            ot = {TYPES[ty]: int((aff[r] & (etype == ty)).sum()) for ty in range(len(TYPES))} if len(T) else {}
            short_e2 = int((e2[p]['hold'][t_idx][aff[r]] < 3).sum()) if r == 'e2' else 0
            gpo, glo = Ro[Ro > 0].sum(), -Ro[Ro < 0].sum()
            lines.append(f'      {r} extra: own win {(Ro > 0).mean() * 100:.0f} % PF {(gpo / glo if glo > 0 else float("inf")):.2f} | unaffected baseline trades n {len(ua)} mean {(ua.mean() if len(ua) else float("nan")):+.3f} '
                         f'SE {(ua.std(ddof=1) / np.sqrt(len(ua)) if len(ua) > 1 else float("nan")):.3f} | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {ot}'
                         + (f' | e2 flattened with < 3 h of exposure (also removed from the own-portfolio by the entry skip): {short_e2} of {na}' if r == 'e2' else ''))
            lines.append(f'{r:<4} {na:>5} {nh:>7}   {am:+.3f}   {d["mean"]:+.3f}  {d["se"]:.3f} {d["t"]:+.1f}  {holm_p[r]:.3f}  | {len(oi):>5}  {Ro.mean():+.3f}  {diff_mean:+.3f}  {mtm * 100:7.1f} % {cal:6.2f}  | {verdict}')
            hs = ' '.join(f'{hk}:n{nn}/{dv:+.3f}' for hk, nn, dv in half_stats)
            ls = ' '.join(f'{nm}:{(dvec[r][aff[r] & (sd == x)].mean() if (aff[r] & (sd == x)).any() else float("nan")):+.3f}(n{int((aff[r] & (sd == x)).sum())})' for nm, x in (('long', 1), ('short', -1)))
            lines.append(f'      {r} d by half-year (n/d) {hs} | {ls} | Calmar {cal:.2f} vs {base_cal:.2f}, MTM maxDD diff {(mtm - base_mtm) * 100:+.1f} pt, bootstrap maxDD diff median {bo[0] * 100:+.1f} '
                         f'[{bo[1] * 100:+.1f}, {bo[2] * 100:+.1f}] pt | own return {ret * 100:+.1f} % vs {base_ret * 100:+.1f} %, own trades/month {len(oi) / span_months:.1f} | '
                         f'(a) {"Y" if a_ok else "n"} (b) {"Y" if b_ok else "n"} half-years with >= {MIN_HALF_AFFECTED} affected {len(eff)} favourable {pos_aff} | compounded return > 0 in {pos_r} of {len(halves)} half-years')
            if export is not None:
                export[(p, r)] = dict(h=h[t_idx][aff[r]].copy(), d=dm.copy(), own_h=h[oi].copy(), own_R=Ro.copy())
            rows_out[r] = dict(n_aff=na, no_hist=nh, d=d['mean'], se=d['se'], t=d['t'], holm_p=holm_p[r], own_n=int(len(oi)), own_mean=float(Ro.mean()), diff_mean=diff_mean, mtm=mtm, calmar=cal,
                               ret=ret, boot=bo, a_ok=a_ok, b_ok=b_ok, verdict=verdict, pos_aff=pos_aff, eff_halves=len(eff), pos_r=pos_r)
        out['baselines'][p] = dict(n=int(len(t_idx)), mean=sb['mean'], mtm=base_mtm, calmar=base_cal, rows=rows_out)
        # D1 descriptive: mean R of trades entered inside vs outside, open at an event vs not, by event type
        lines.append(f'D1 (descriptive, no verdict) {p}: mean R of baseline-taken trades  inside vs outside (n, mean R, SE; Welch diff inside - outside):')
        te_open = np.zeros(len(t_idx), bool)
        for j, k in enumerate(t_idx):
            te_open[j] = bool(np.any((B >= t_e[k] + HOUR_MS) & (B <= t_e[k] + (base[p]['hold'][k] - 1) * HOUR_MS)))
        _, wi_b = in_window(te_t, T, *WIDE)
        groups = [('entered [-2h,+3h]', wa), ('entered [-12h,+3h]', wb), ('open at an event bar', te_open)] + \
                 [(f'entered [-12h,+3h] {TYPES[ty]}', wb & ((typ[np.maximum(wi_b, 0)] if len(typ) else np.full(len(wi_b), -1)) == ty) & (wi_b >= 0)) for ty in range(len(TYPES))]
        for nm, m in groups:
            a_, b_ = Rb[m], Rb[~m]
            w = welch(a_, b_) if len(a_) > 1 and len(b_) > 1 else dict(mean=float('nan'), t=float('nan'))
            lines.append(f'  {nm:<34} inside n {len(a_):>4} mean {a_.mean() if len(a_) else float("nan"):+.3f} SE {(a_.std(ddof=1) / np.sqrt(len(a_))) if len(a_) > 1 else float("nan"):.3f} | outside n {len(b_):>4} mean {(b_.mean() if len(b_) else float("nan")):+.3f} | diff {w["mean"]:+.3f} (t {w["t"]:+.1f})')
    adj_all, _ = holm(p_all)
    lines.append('')
    lines.append('Holm over ALL 8 tests (information only; verdicts use the 4-test family per baseline): ' + ', '.join(f'{p}/{r} {a:.3f}' for (p, r), a in zip(ids_all, adj_all)))
    # D2: BTC around events
    if len(T) and btc is not None:
        lines += _btc_descriptive(btc, T, B, typ, F)
    lines.append('CAVEATS: ~120 events and few affected trades per half-year (wide intervals; a half-year pattern is weak evidence); normal approximation for p-values; events are clustered and regime dependent; '
                 'the calendar carries no surprise information; scheduled releases only; early exits pay the extra 0.0004 taker side, plan legs no maker rebate; slippage at the release open is NOT modelled; '
                 'MTM = real bar-close paths; the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); BLS rows not machine-verified; a backtest.')
    return out, '\n'.join(lines)


def _btc_descriptive(btc, T, B, typ, F):
    """D2 (descriptive, no verdict): BTC 1H move size around events per type and relative bar -2..+4 vs the same UTC hour on days without any event, and drift/reversal after the release."""
    a0 = int(btc[0, 0])
    o, hi, lo, cl = (btc[:, k].astype(np.float64) for k in (1, 2, 3, 4))
    atr = F.rma(F.tr(hi, lo, cl), 14)
    nb = len(btc)
    hours = (a0 + np.arange(nb) * HOUR_MS)
    day = hours // (24 * HOUR_MS)
    ev_days = set(int(x) for x in (B // (24 * HOUR_MS)))
    quiet = np.array([int(d) not in ev_days for d in day])
    in_span = (hours >= B.min()) & (hours <= B.max())
    out = ['', 'D2 (descriptive, no verdict) BTC 1H around events: per type and relative bar r (event bar = 0): mean |close-open|/open in bp, mean range/ATR14, vs the same UTC hours on days with no event (control); n events']
    for ty, nm in enumerate(TYPES):
        ks = np.nonzero(typ == ty)[0]
        ib = ((B[ks] - a0) // HOUR_MS).astype(int)
        ib = ib[(ib >= 3) & (ib + 4 < nb)]
        if not len(ib):
            continue
        hod = {int(((B[k] // HOUR_MS) % 24)) for k in ks}
        for r in range(-2, 5):
            ii = ib + r
            mv = np.abs(cl[ii] - o[ii]) / o[ii] * 1e4
            rg = (hi[ii] - lo[ii]) / np.maximum(atr[ii - 1], 1e-12)
            ctrl = np.zeros(nb, bool)
            for hh0 in hod:
                ctrl |= ((hours // HOUR_MS) % 24 == (hh0 + r) % 24)
            ctrl &= quiet & in_span & (np.arange(nb) >= 1)
            cm = np.abs(cl[ctrl] - o[ctrl]) / o[ctrl] * 1e4
            cr = (hi[ctrl] - lo[ctrl]) / np.maximum(atr[np.nonzero(ctrl)[0] - 1], 1e-12)
            out.append(f'  {nm:<4} r{r:+d}: |move| {mv.mean():6.1f} bp (median {np.median(mv):5.1f}) range/ATR {rg.mean():.2f} | control |move| {cm.mean():6.1f} bp range/ATR {cr.mean():.2f} | n {len(ii)} (control bars {int(ctrl.sum())})')
        mv0 = (cl[ib] - o[ib]) / np.maximum(atr[ib - 1], 1e-12)
        cont = (cl[ib + 3] - cl[ib]) / np.maximum(atr[ib - 1], 1e-12)
        sg = np.sign(mv0) * cont
        share = float(np.mean(np.sign(cont) == np.sign(mv0)))
        se = float(sg.std(ddof=1) / np.sqrt(len(sg))) if len(sg) > 1 else float('nan')
        out.append(f'  {nm:<4} drift: release-bar move vs the next 3 bars (close of bar 0 to close of bar +3): continues in {share * 100:.0f} % of {len(sg)} events, mean signed continuation {sg.mean():+.3f} ATR (SE {se:.3f})')
    return out
