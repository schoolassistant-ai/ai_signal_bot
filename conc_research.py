"""B3 concentration-control research (RESEARCH ONLY: pure numpy functions, no network, no keys, never imports bot.py / execution / trades).

Pre-registered in research/PREREG_B3_CONCENTRATION.md (FROZEN 2026-11-19). Driven by train_futures.stage_K (JOB_MODE=conc). Reuses exit_research's simulator, portfolio order,
equity / MTM, statistics and bootstrap UNCHANGED.

Rules (each tested separately vs CURRENT and TP1 on the same signals; X = 25 %, N = 2):
  h1  at most N new same-direction entries per signal hour (the k-th TAKEN entry of a side in an hour, in the portfolio's own order: score margin desc, coin id)
  h2  the 3rd and later same-direction entries of a signal hour at HALF size (the taken set is unchanged)
  h3  in a burst hour (same-side signal share >= X of the eligible coins, >= MIN_ELIGIBLE eligible) only the single best signal of the bursting side is taken
Reference: c2 (T2.1) = the 4th / 5th concurrent same-direction position at half size.
"""
import numpy as np

import exit_research as XR
from exit_research import BASELINES, MAXB, StudyStop, boot_maxdd_diff, equity, holm, mtm_maxdd, p_two_sided, welch, _half_years, _need_pos, _stats

HOUR_MS = 3_600_000
X_BURST, N_HOUR, MIN_ELIGIBLE, MIN_AFFECTED = 0.25, 2, 10, 40
RULES = ('h1', 'h2', 'h3')
DUMP_HOURS, DUMP_SHARE_GT25 = 17472, (0.0985, 0.0995)       # (None = skip the share check, tests only) the sigdump numbers (2026-11-19): 17472 hours, 9.9 % of the hours with MORE than 25 % of the eligible coins on one side
# what the T2.1 run printed (RESULTS_T2_1.md): the baselines AND c2 must be reproduced before anything else is read
T21_REF = {'CURRENT': dict(n=2081, mean=0.118, mtm=-0.142, mtm_c2=-0.087), 'TP1': dict(n=3316, mean=0.053, mtm=-0.116, mtm_c2=-0.069)}
C_MIN_R_DIFF, C_MIN_DD_BETTER, C2_EXTRA_PT = -0.01, 0.02, 0.01
A_MIN_DIFF, A_MAX_DD_WORSE, A_MAX_TRADES_DROP = 0.02, 0.01, 0.20


# ------------------------------------------------------------------------------------------------ the rules (pure)
def portfolio_rules(h, cid, hold, score, side, cap=5, max_same_hour=None, allowed=None):
    """exit_research.portfolio (same order: signal hour ascending, score descending, coin id; one position per coin; cap concurrent) plus
    * `allowed` (bool mask): signals that are not allowed never enter (h3);
    * `max_same_hour`: the k-th TAKEN entry of a side in one signal hour beyond that number is skipped (h1; a signal rejected by the cap / one-per-coin does not count).
    With both left at None it is bit-identical to exit_research.portfolio. Returns the taken mask."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    open_pos = []                                       # [(last_bar, cid)]
    per_hour = {}
    for i in order:
        if allowed is not None and not allowed[i]:
            continue
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        key = (int(h[i]), int(side[i]))
        if max_same_hour is not None and per_hour.get(key, 0) >= max_same_hour:
            continue
        taken[i] = True
        per_hour[key] = per_hour.get(key, 0) + 1
        open_pos.append((int(h[i] + hold[i]), int(cid[i])))
    return taken


def hourly_half_weights(h, cid, side, score, n=N_HOUR, half=0.5):
    """h2: among the given (TAKEN) trades in the portfolio's own order, the (n+1)-th and later same-direction entry of one signal hour gets weight `half`."""
    w = np.ones(len(h))
    order = np.lexsort((cid, -score, h))
    seen = {}
    for i in order:
        key = (int(h[i]), int(side[i]))
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > n:
            w[i] = half
    return w


def burst_flags(h, side, elig_by_hour, nside_by_hour, lo, x=X_BURST, min_eligible=MIN_ELIGIBLE):
    """Per signal: its hour is a burst hour for ITS side (same-side signal share of the eligible coins >= x, at least `min_eligible` eligible). elig_by_hour / nside_by_hour = {1: array,
    -1: array} aligned to hours lo.."""
    idx = np.asarray(h, dtype=np.int64) - lo
    out = np.zeros(len(h), bool)
    for sd in (1, -1):
        m = np.asarray(side) == sd
        el, ns = elig_by_hour[idx[m]], nside_by_hour[sd][idx[m]]
        out[m] = (el >= min_eligible) & (ns >= x * np.maximum(el, 1))
    return out


def burst_hour_count(table, x=X_BURST, min_eligible=MIN_ELIGIBLE):
    """Hours (either side) that are burst hours under the rule's definition (share >= x, >= min_eligible eligible coins)."""
    el = np.asarray(table['n_eligible'])
    ns = np.maximum(np.asarray(table['n_long']), np.asarray(table['n_short']))
    return int(((el >= min_eligible) & (ns >= x * np.maximum(el, 1))).sum())


def combined_weight(c2_weight, h2_weight):
    """A trade halved by c2 AND by h2 has weight 0.5, not 0.25 (the secondary section's rule, fixed in the prereg before freezing)."""
    return np.minimum(c2_weight, h2_weight)


def best_of_burst(h, cid, side, score, burst):
    """h3: `allowed` = every non-burst signal, plus the single best-scored signal (ties: lowest coin id) of each (hour, side) that IS a burst."""
    allowed = ~burst
    best = {}
    for i in np.nonzero(burst)[0]:
        key = (int(h[i]), int(side[i]))
        j = best.get(key)
        if j is None or (score[i], -cid[i]) > (score[j], -cid[j]):
            best[key] = i
    for i in best.values():
        allowed[i] = True
    return allowed


# ------------------------------------------------------------------------------------------------ one variant's numbers
def _calmar(ret, mtm):
    return ret / abs(mtm) if mtm else float('inf')


def variant(h, hold, R, side, paths, halves_of, weight=None):
    """equity / MTM numbers of one set of trades (weights optional)."""
    ret, dd = equity(h, hold, R, weight=weight)
    mtm = mtm_maxdd(h, hold, R, paths, weight=weight)
    pos = 0
    for hk in sorted(set(halves_of)):
        sel = halves_of == hk
        r_h, _ = equity(h[sel], hold[sel], R[sel], weight=None if weight is None else weight[sel])
        pos += int(r_h > 0)
    return dict(ret=ret, dd=dd, mtm=mtm, calmar=_calmar(ret, mtm), pos_halves=pos, n_halves=len(set(halves_of)))


def apply_risk_row(h, hold, R, paths, weight, risk):
    ret, dd = equity(h, hold, R, risk, weight=weight)
    mtm = mtm_maxdd(h, hold, R, paths, risk, weight=weight)
    return dict(return_pct=round(ret * 100, 1), maxdd_realised_pct=round(dd * 100, 2), maxdd_mtm_pct=round(mtm * 100, 2))


# ------------------------------------------------------------------------------------------------ the study
def run_conc_study(sig, table, lo, coin_loader, grid0_ms, span_h, log=print, guard_fn=None, regression=None, x=X_BURST, n_hour=N_HOUR, export=None):
    """sig: dict h, cid, side, score (test-fold signals of the primary tier, vol24 >= 10M$). table / lo: signal_dump.hourly_table output (n_eligible, n_long, n_short per hour from lo).
    coin_loader(cid) -> dense float64 [n,8] raw bars or None. regression: the T2.1 numbers the baselines AND c2 must reproduce (tests pass None to skip). Returns (results, text)."""
    import features as F
    h, cid, side = (np.asarray(sig[k], dtype=np.int64) for k in ('h', 'cid', 'side'))
    score = np.asarray(sig['score'], dtype=np.float64)
    n = len(h)
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}

    def coin_ctx(c):
        a = coin_loader(int(c))
        if a is None:
            return None
        o, hi, lo_, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        return dict(a=a, o=o, h=hi, l=lo_, c=cl, atr=F.rma(F.tr(hi, lo_, cl), 14))

    def bar_index(a, hh):
        return int((grid0_ms + int(hh) * HOUR_MS - int(a[0, 0])) // HOUR_MS)

    # ---- phase 1: every signal under both baselines (R, hold)
    base = {p: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64)) for p in BASELINES}
    valid = np.zeros(n, bool)
    for c, idxs in by_coin.items():
        if guard_fn:
            guard_fn(f'K study phase 1 coin {c}')
        ctx = coin_ctx(c)
        if ctx is None:
            continue
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            if i < 0 or i + MAXB >= len(ctx['o']) or not np.isfinite(ctx['atr'][i]) or ctx['atr'][i] <= 0:
                continue
            valid[k] = True
            for p in BASELINES:
                r = XR.simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]), XR.PLANS[p])
                base[p]['R'][k], base[p]['hold'][k] = r['R'], r['hold']
    n_dropped = int(n - valid.sum())
    log(f'  study: {int(valid.sum())} of {n} signals simulated ({n_dropped} dropped: data end within 48 bars / no ATR)')
    keep = np.nonzero(valid)[0]
    h, cid, side, score = h[keep], cid[keep], side[keep], score[keep]
    for p in BASELINES:
        base[p] = {k: v[keep] for k, v in base[p].items()}
    n = len(h)
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}
    # ---- the burst flags from the dump table (the same table code as the dump)
    elig = np.asarray(table['n_eligible'])
    nside = {1: np.asarray(table['n_long']), -1: np.asarray(table['n_short'])}
    burst = burst_flags(h, side, elig, nside, lo, x)
    allowed3 = best_of_burst(h, cid, side, score, burst)
    burst_hours = burst_hour_count(table, x)
    total_hours = int(len(elig))
    # ---- the taken sets per baseline and rule
    taken, rules = {}, {}
    for p in BASELINES:
        b = base[p]
        t0 = XR.portfolio(h, cid, b['hold'], score, side)
        taken[p] = t0
        t1 = portfolio_rules(h, cid, b['hold'], score, side, max_same_hour=n_hour)
        t3 = portfolio_rules(h, cid, b['hold'], score, side, allowed=allowed3)
        ix0 = np.nonzero(t0)[0]
        w2 = np.ones(n)
        w2[ix0] = hourly_half_weights(h[ix0], cid[ix0], side[ix0], score[ix0], n_hour)
        wc2 = np.ones(n)
        wc2[ix0] = XR.same_direction_weights(h[ix0], b['hold'][ix0], side[ix0], cid=cid[ix0], score=score[ix0])
        rules[p] = dict(h1=dict(taken=t1, w=np.ones(n)), h2=dict(taken=t0.copy(), w=w2), h3=dict(taken=t3, w=np.ones(n)), c2=dict(taken=t0.copy(), w=wc2))
    # integrity 3: an empty trigger set (no cap, nothing disallowed) == the baseline portfolio, bit for bit; integrity 4 (burst share) printed below
    bad3 = 0
    for p in BASELINES:
        b = base[p]
        bad3 += int(not np.array_equal(portfolio_rules(h, cid, b['hold'], score, side, max_same_hour=None, allowed=None), taken[p]))
        bad3 += int(not np.array_equal(portfolio_rules(h, cid, b['hold'], score, side, max_same_hour=5, allowed=np.ones(n, bool)), taken[p]))     # cap 5 per hour can never bind (the portfolio cap is 5)
        bad3 += int(not np.all(hourly_half_weights(h[taken[p]], cid[taken[p]], side[taken[p]], score[taken[p]], 5) == 1.0))
    lines = [f'INTEGRITY 3 (empty rule == baseline: no cap / nothing disallowed / half beyond 5; both plans): {bad3} differences -> {"OK" if not bad3 else "FAILED"}']
    if bad3:
        raise StudyStop('integrity check 3 failed:\n' + '\n'.join(lines))
    # ---- phase 2: paths of every trade any variant takes
    need = {p: taken[p] | rules[p]['h1']['taken'] | rules[p]['h3']['taken'] for p in BASELINES}
    paths = {p: [None] * n for p in BASELINES}
    union = need['CURRENT'] | need['TP1']
    by_coin2 = {}
    for j in np.nonzero(union)[0]:
        by_coin2.setdefault(int(cid[j]), []).append(j)
    for c, js in by_coin2.items():
        if guard_fn:
            guard_fn(f'K study phase 2 coin {c}')
        ctx = coin_ctx(c)
        for j in js:
            i = bar_index(ctx['a'], h[j])
            for p in BASELINES:
                if need[p][j]:
                    r = XR.simulate(ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[j]), XR.PLANS[p])
                    paths[p][j] = r['path']
    grid_half = _half_years(h, grid0_ms)
    span_months = max(span_h / 730.5, 1e-9)
    out = dict(n_signals=int(n), n_dropped=n_dropped, x=x, n_hour=n_hour, burst_hours=burst_hours, total_hours=total_hours, integrity=dict(i3_bad=bad3), baselines={})
    lines.append(f'B3 CONCENTRATION STUDY (pre-registered, research/PREREG_B3_CONCENTRATION.md, frozen 2026-11-19): {n} signals (tier >= 10M$; {n_dropped} dropped before it), X = {x * 100:.0f} %, N = {n_hour}, '
                 f'burst hours {burst_hours} of {total_hours} ({burst_hours / max(total_hours, 1) * 100:.1f} %), signals in burst hours {burst.mean() * 100:.1f} %, '
                 f'{int(taken["CURRENT"].sum())} taken under CURRENT / {int(taken["TP1"].sum())} under TP1')
    reg = []
    for p in (BASELINES if regression else ()):
        ix = np.nonzero(taken[p])[0]
        sb = _stats(base[p]['R'][ix])
        mtm = mtm_maxdd(h[ix], base[p]['hold'][ix], base[p]['R'][ix], [paths[p][k] for k in ix])
        mtm_c2 = mtm_maxdd(h[ix], base[p]['hold'][ix], base[p]['R'][ix], [paths[p][k] for k in ix], weight=rules[p]['c2']['w'][ix])
        ref = regression[p]
        ok = sb['n'] == ref['n'] and abs(sb['mean'] - ref['mean']) < 0.0006 and abs(mtm - ref['mtm']) < 0.0006 and abs(mtm_c2 - ref['mtm_c2']) < 0.0006
        reg.append(f'{p}: n {sb["n"]} (T2.1 {ref["n"]}), mean {sb["mean"]:+.3f} ({ref["mean"]:+.3f}), MTM {mtm * 100:.1f} % ({ref["mtm"] * 100:.1f} %), c2 MTM {mtm_c2 * 100:.1f} % ({ref["mtm_c2"] * 100:.1f} %) -> {"OK" if ok else "FAILED"}')
    lines.append('INTEGRITY 2c (baselines AND c2 reproduce RESULTS_T2_1): ' + (' | '.join(reg) if reg else 'SKIPPED (tests only)'))
    if any('FAILED' in r for r in reg):
        raise StudyStop('integrity check 2c failed: the baselines / c2 do not reproduce RESULTS_T2_1\n' + '\n'.join(lines))
    # ---- the comparison
    p_all, ids_all = [], []
    for p in BASELINES:
        b = base[p]
        t_idx = np.nonzero(taken[p])[0]
        Rb, hb = b['R'][t_idx], b['hold'][t_idx]
        hy_b = grid_half[t_idx]
        bv = variant(h[t_idx], hb, Rb, side[t_idx], [paths[p][k] for k in t_idx], hy_b)
        sb = _stats(Rb)
        if export is not None:                               # report only (batch1_pit: day-block SEs next to every row); nothing below reads it
            export[(p, 'baseline')] = dict(h=h[t_idx].copy(), R=Rb.copy())
        c2 = variant(h[t_idx], hb, Rb, side[t_idx], [paths[p][k] for k in t_idx], hy_b, rules[p]['c2']['w'][t_idx])
        lines += ['', f'== baseline {p}: n {sb["n"]}, mean R {sb["mean"]:+.3f} (SE {sb["se"]:.3f}), win {sb["win"] * 100:.0f} %, PF {sb["pf"]:.2f}, return {bv["ret"] * 100:+.1f} %, maxDD {bv["dd"] * 100:.1f} %, '
                       f'MTM maxDD {bv["mtm"] * 100:.1f} %, Calmar {bv["calmar"]:.2f}, {sb["n"] / span_months:.1f} trades/month',
                  f'   reference c2 (T2.1): return {c2["ret"] * 100:+.1f} %, MTM maxDD {c2["mtm"] * 100:.1f} %, Calmar {c2["calmar"]:.2f}']
        tests = {}
        for r in RULES:
            ti = np.nonzero(rules[p][r]['taken'])[0]
            tests[r] = welch(b['R'][ti], Rb) if r != 'h2' else dict(n=len(t_idx), mean=0.0, se=0.0, t=0.0)
        pv = [p_two_sided(tests[r]['t']) for r in RULES]
        adj, _ = holm(pv)
        holm_p = dict(zip(RULES, adj))
        p_all += pv
        ids_all += [(p, r) for r in RULES]
        lines.append('rule  n     meanR   diff    SE     t     Holm-p  affected  trades/mo  MTM-dd   Calmar  | verdict')
        rows_out = {}
        for r in RULES:
            rule = rules[p][r]
            ti = np.nonzero(rule['taken'])[0]
            Rr, hr, wr = b['R'][ti], b['hold'][ti], rule['w'][ti]
            wopt = None if r != 'h2' else wr
            v = variant(h[ti], hr, Rr, side[ti], [paths[p][k] for k in ti], grid_half[ti], wopt)
            d = tests[r]
            removed = int((taken[p] & ~rule['taken']).sum())
            half_sized = int((wr < 1).sum())
            affected = {'h1': removed, 'h2': half_sized, 'h3': removed}[r]
            power_n = burst_hours if r == 'h3' else affected
            bo = boot_maxdd_diff(h[ti], hr, Rr, wopt, h[t_idx], hb, Rb, None, span_h)
            bo_c2 = boot_maxdd_diff(h[ti], hr, Rr, wopt, h[t_idx], hb, Rb, rules[p]['c2']['w'][t_idx], span_h)
            crit = [d['mean'] >= C_MIN_R_DIFF, (v['mtm'] - bv['mtm']) >= C_MIN_DD_BETTER and bo[0] >= C_MIN_DD_BETTER, v['calmar'] > bv['calmar'],
                    v['pos_halves'] >= _need_pos(v['n_halves']), True]
            rr = all(crit)
            extra = ((v['mtm'] - c2['mtm']) >= C2_EXTRA_PT and bo_c2[0] >= C2_EXTRA_PT and v['calmar'] >= c2['calmar'])
            halves = sorted(set(hy_b))
            sides_ok = all((Rr[side[ti] == sd].mean() - Rb[side[t_idx] == sd].mean()) >= 0 for sd in (1, -1) if (side[ti] == sd).any() and (side[t_idx] == sd).any())
            pos_h = sum(1 for hk in halves if (grid_half[ti] == hk).any() and Rr[grid_half[ti] == hk].mean() > Rb[hy_b == hk].mean())
            imp = [d['mean'] >= A_MIN_DIFF, abs(d['mean']) >= 2 * d['se'] and d['t'] > 0 and holm_p[r] < 0.05, v['mtm'] >= bv['mtm'] - A_MAX_DD_WORSE, pos_h >= _need_pos(len(halves)),
                   bool(sides_ok), len(ti) >= (1 - A_MAX_TRADES_DROP) * len(t_idx)]
            if power_n < MIN_AFFECTED:
                verdict = 'underpowered: no verdict'
            elif rr and extra:
                verdict = 'RISK REDUCTION, adds value over c2'
            elif rr:
                verdict = 'RISK REDUCTION, no added value over c2: c2 stays'
            else:
                verdict = 'no evidence'
            lines.append(f'{r:<4} {len(ti):>5} {Rr.mean():+.3f} {d["mean"]:+.3f} {d["se"]:.3f} {d["t"]:+.1f}  {holm_p[r]:.3f}  {affected:>7}  {len(ti) / span_months:8.1f}  {v["mtm"] * 100:7.1f} %  {v["calmar"]:6.2f}  | {verdict}')
            lines.append(f'      {r} MTM maxDD diff vs baseline {(v["mtm"] - bv["mtm"]) * 100:+.1f} pt (bootstrap median {bo[0] * 100:+.1f} [{bo[1] * 100:+.1f}, {bo[2] * 100:+.1f}]); vs c2 {(v["mtm"] - c2["mtm"]) * 100:+.1f} pt '
                         f'(bootstrap median {bo_c2[0] * 100:+.1f} [{bo_c2[1] * 100:+.1f}, {bo_c2[2] * 100:+.1f}]); return {v["ret"] * 100:+.1f} % vs {bv["ret"] * 100:+.1f} % (c2 {c2["ret"] * 100:+.1f} %); '
                         f'half-years with positive return {v["pos_halves"]}/{v["n_halves"]}; power count {power_n} ({"burst hours" if r == "h3" else "affected trades"}); '
                         f'criteria c-i..c-v {"".join("Y" if x_ else "n" for x_ in crit)} | IMPROVEMENT test (report) {"".join("Y" if x_ else "n" for x_ in imp)}{" = IMPROVEMENT" if all(imp) else ""}')
            if export is not None:
                export[(p, r)] = dict(h=h[ti].copy(), R=Rr.copy(), w=wr.copy())
            rows_out[r] = dict(n=int(len(ti)), mean=float(Rr.mean()), diff=d['mean'], se=d['se'], t=d['t'], holm_p=holm_p[r], affected=affected, power_n=int(power_n), mtm=v['mtm'], calmar=v['calmar'], ret=v['ret'],
                               boot=bo, boot_vs_c2=bo_c2, crit=[bool(c_) for c_ in crit], adds_over_c2=bool(extra), improvement_report=bool(all(imp)), verdict=verdict, trades_per_month=len(ti) / span_months)
        out['baselines'][p] = dict(n=int(len(t_idx)), mean=sb['mean'], mtm=bv['mtm'], calmar=bv['calmar'], c2=dict(mtm=c2['mtm'], calmar=c2['calmar'], ret=c2['ret']), rows=rows_out)
    adj_all, _ = holm(p_all)
    lines += ['', 'Holm over ALL 6 tests (information only; verdicts use the 3-test family per baseline): ' + ', '.join(f'{p}/{r} {a:.3f}' for (p, r), a in zip(ids_all, adj_all)),
              'CAVEATS: same period and baselines as T2.1; the rules were designed after c2\'s result was known (h4, the nearest variant of c2, was dropped for that reason); burst hours are the NORM for this model '
              '(most signals sit in them), so h3 changes the trade set a lot; within-hour ordering = score margin as the portfolio does; h3 allows only the single best-scored signal of a bursting side BEFORE the cap / one-per-coin rules (if that coin is already open or the cap is full nothing from that side is taken that hour, no substitute: slightly more restrictive than h1); half-size rules change exposure, not R per trade; MTM = real bar-close paths; '
              'the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); a backtest.']
    return out, '\n'.join(lines)


# ------------------------------------------------------------------------------------------------ SECONDARY (report only): the same rules on the live SPOT setup
SECONDARY_RISKS = (0.0025, 0.01)
EQUITY_STOP_PCT = 15.0


def secondary_spot(sig, spot_elig, spot_nside, lo, coin_arrays, coins, grid0_ms, span_h, log=print, x=X_BURST, n_hour=N_HOUR):
    """REPORT ONLY (no verdict, not in any family): h1 / h2 / h3 on top of the live spot setup (plan TP1, cap 5, c2 ON in every row, tier vol24 >= 5M$). sig: h, cid, side, score of the spot
    walk-forward signals of that tier; spot_elig / spot_nside: per-hour eligible and same-side signal counts (hours lo..); coin_arrays[cid] = dense spot bars [n,7] (t,o,h,l,c,base,quote);
    coins = symbols by cid. A trade that is half-sized by c2 and by h2 has weight 0.5 (not 0.25). Returns (dict, text)."""
    import features as F
    h, cid, side = (np.asarray(sig[k], dtype=np.int64) for k in ('h', 'cid', 'side'))
    score = np.asarray(sig['score'], dtype=np.float64)
    n = len(h)
    R, hold = np.full(n, np.nan), np.zeros(n, np.int64)
    paths = [None] * n
    for j in np.unique(cid):
        a = coin_arrays[int(j)]
        t = a[:, 0]
        o, hi, lo_, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo_, cl), 14)
        for k in np.nonzero(cid == j)[0]:
            ts = int(grid0_ms) + int(h[k]) * HOUR_MS
            i = int(np.searchsorted(t, ts))
            if i >= len(t) or int(t[i]) != ts or i + MAXB + 1 >= len(t) or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            r = XR.simulate(o, hi, lo_, cl, i, atr[i], int(side[k]), XR.PLANS['TP1'])
            R[k], hold[k], paths[k] = r['R'], r['hold'], r['path']
    ok = np.isfinite(R)
    ix = np.nonzero(ok)[0]
    h, cid, side, score, R, hold = h[ix], cid[ix], side[ix], score[ix], R[ix], hold[ix]
    paths = [paths[k] for k in ix]
    nsig = len(h)
    burst = burst_flags(h, side, np.asarray(spot_elig), {1: np.asarray(spot_nside[1]), -1: np.asarray(spot_nside[-1])}, lo, x)
    allowed3 = best_of_burst(h, cid, side, score, burst)
    rows = {}
    base_t = XR.portfolio(h, cid, hold, score, side)
    sets = {'live setup (c2 on)': (base_t, None), '+ h1 (max %d per hour)' % n_hour: (portfolio_rules(h, cid, hold, score, side, max_same_hour=n_hour), None),
            '+ h2 (half beyond %d per hour)' % n_hour: (base_t, 'h2'), '+ h3 (burst hour: top-1)': (portfolio_rules(h, cid, hold, score, side, allowed=allowed3), None)}
    months = max(span_h / 730.5, 1e-9)
    text = [f'SECONDARY (report only, no verdict): the same rules on the live SPOT setup (xs1 walk-forward signals, tier vol24 >= 5M$, TP1, cap 5, c2 ON in every row), {nsig} signals, '
            f'burst share {burst.mean() * 100:.1f} % of them; equity % at the bot\'s {EQUITY_STOP_PCT:.0f} % stop']
    for name, (tk, kind) in sets.items():
        ti = np.nonzero(tk)[0]
        w = np.ones(len(ti))
        w *= XR.same_direction_weights(h[ti], hold[ti], side[ti], cid=cid[ti], score=score[ti])                  # c2 on
        if kind == 'h2':
            w = combined_weight(w, hourly_half_weights(h[ti], cid[ti], side[ti], score[ti], n_hour))              # 0.5 if halved by either rule, not 0.25
        st = _stats(R[ti])
        row = dict(n=int(len(ti)), trades_per_month=round(len(ti) / months, 1), mean_R=round(st['mean'], 4), half_sized=int((w < 1).sum()), by_risk={})
        for risk in SECONDARY_RISKS:
            row['by_risk'][f'{risk * 100:g}%'] = apply_risk_row(h[ti], hold[ti], R[ti], [paths[k] for k in ti], w, risk)
        rows[name] = row
        parts = []
        for rk, v in row['by_risk'].items():
            flag = ' (DEEPER than the stop)' if -v['maxdd_mtm_pct'] > EQUITY_STOP_PCT else ''
            parts.append(f"risk {rk}: return {v['return_pct']:+.1f} %, maxDD {v['maxdd_realised_pct']:.1f} %, MTM maxDD {v['maxdd_mtm_pct']:.1f} %{flag}")
        text.append(f"  {name:<32} n {row['n']:>5} ({row['trades_per_month']}/mo), mean R {row['mean_R']:+.3f}, half-sized {row['half_sized']} | " + ' | '.join(parts))
    text.append('  note: the live-setup row uses the cached spot archive up to the last closed day of THIS run, so it need not equal the T1.5 report row to the digit (no gate compares them).')
    return dict(signals=int(nsig), burst_share=float(burst.mean()), rows=rows), '\n'.join(text)
