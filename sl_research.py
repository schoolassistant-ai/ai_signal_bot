"""B1 SL-management research (RESEARCH ONLY: pure numpy functions, no network, no keys, never imports bot.py / execution / trades).

Pre-registered in research/PREREG_B1_SL_MANAGEMENT.md (FROZEN 2026-11-18). Driven by train_futures.stage_H (JOB_MODE=slmgmt). Reuses exit_research's simulator
conventions, portfolio, equity/MTM, statistics and bootstrap UNCHANGED (this module adds the SL moves; exit_research.py is not edited, so the T2.1 numbers cannot move).

Units: distances are in ATR14 of the signal bar, 1R = SL_ATR = 2 ATR. A move is (trigger_atr, new_sl_atr): when the price TOUCHES entry +/- trigger_atr (bar high/low) the SL on the
remaining position moves to entry +/- new_sl_atr (0 = entry, 2.0 = +1R). An SL only ever moves toward profit.

Same-bar order (tie='pess', the rule every verdict uses): (1) the SL in force at the START of the bar is tested first (the label rule); if reached the remainder exits there and no
target of that bar is credited. (2) otherwise the favourable levels of the bar (targets and move triggers) are processed in ascending distance (a target before a trigger at the same
level); whenever one moves the SL, the NEW SL is tested against the same bar's range BEFORE any further target is credited (worst case: the bar went to the target first and came back).
tie='opt' (report only): a moved SL takes effect from the NEXT bar; every target of the trigger bar is credited.
A stop (original or moved) is a stop-market: the label cost only, no extra taker side; its fill is min/max(open, SL) (gap).
"""
import numpy as np

import exit_research as XR
from exit_research import (BASELINES, COST, MAXB, SL_ATR, StudyStop, boot_maxdd_diff, equity, holm, mtm_maxdd, p_two_sided, paired, _half_years, _need_pos, _stats)

TP2 = ((0.5, 2.0), (0.5, 4.0))                      # trades.EXIT_PLAN_LEGS['TP2'] in ATR (1R = 2 ATR)
TP3 = ((1 / 3, 2.0), (1 / 3, 4.0), (1 / 3, 6.0))     # trades.EXIT_PLAN_LEGS['TP3']
PLANS = dict(XR.PLANS, TP2=TP2, TP3=TP3)
# id -> (plan, moves)
STRATS = {'s1': ('TP3', ((2.0, 0.0),)),
          's2': ('TP3', ((2.0, 0.0), (4.0, 2.0))),
          's3': ('CURRENT', ((2.0, 0.0),)),
          's4': ('CURRENT', ((2.0, 0.0), (4.0, 2.0))),
          's5': ('TP2', ((2.0, 0.0),))}
SIDS = tuple(STRATS)
REFS = ('TP2', 'TP3', 'CURRENT')                     # plain plans simulated next to the strategies (TP2/TP3 are the reference rows; CURRENT is the plain plan of s3/s4 under the TP1 baseline too)
REF_ROWS = ('TP2', 'TP3')
# the T2.1 baselines as printed in RESULTS_T2_1.md: the regression gate (integrity 3)
T21_BASELINE = {'CURRENT': dict(n=2081, mean=0.118, mtm=-0.142), 'TP1': dict(n=3316, mean=0.053, mtm=-0.116)}
MIN_DIFF, MAX_DD_WORSE, MAX_TRADES_DROP = 0.02, 0.01, 0.20
R_MIN_DIFF, R_MIN_DD_BETTER = -0.01, 0.02


# ------------------------------------------------------------------------------------------------ one trade
def simulate_sl(o, h, l, c, i, atr_i, side, legs, moves=(), tie='pess', cost=COST, maxb=MAXB, stop_slip=None):
    """ONE trade, signal bar i, entry at o[i+1]. legs ((fraction, tp_atr), ...), moves ((trigger_atr, new_sl_atr), ...).
    Returns dict(R, hold, ehold, fired=False, path, moved, by_moved_sl, sl_off, inv_ok). With no moves it is bit-identical to exit_research.simulate (same
    arithmetic in the same order); R/hold/ehold/path have exactly its meaning."""
    if tie not in ('pess', 'opt'):
        raise ValueError(f'tie must be pess or opt, not {tie!r}')
    s = 1 if side > 0 else -1
    slip = XR.STOP_SLIP_R if stop_slip is None else float(stop_slip)           # stop-market slippage in R on the fraction closed by a stop (original or moved); 0 = the frozen convention
    e = float(o[i + 1])
    atr_i = float(atr_i)
    risk = SL_ATR * atr_i
    sl = e - s * risk
    sl_off = -SL_ATR
    legs = tuple(legs)
    fr = [f for f, _ in legs]
    done = [False] * len(legs)
    mdone = [False] * len(moves)
    rem, banked = 1.0, 0.0
    path = []
    hold = 0
    moved = by_moved = False
    inv_ok = True
    trig_bar1 = fill_open = False
    worst_moved_exit = 0.0                              # min over moved-SL exits of s*(fill - entry)/risk: must be >= -1 (a moved stop is never worse than the original)

    def leg_net(f, ex):
        return f * (s * (ex - e) - cost * (e + ex)) / risk

    def reached(j, dist):
        lvl = e + s * dist * atr_i
        return (h[j] >= lvl) if s == 1 else (l[j] <= lvl)

    def sl_hit(j, level):
        return (l[j] <= level) if s == 1 else (h[j] >= level)

    def sl_fill(j, level):
        return min(o[j], level) if s == 1 else max(o[j], level)

    for m in range(1, maxb + 1):
        j = i + m
        hold = m
        if sl_hit(j, sl):
            fx = sl_fill(j, sl)
            if moved:
                worst_moved_exit = min(worst_moved_exit, s * (fx - e) / risk)
                fill_open = fill_open or fx != sl
            banked += leg_net(rem, fx) - slip * rem
            by_moved = by_moved or moved
            rem = 0.0
            path.append(banked)
            break
        events = sorted([(legs[k][1], 0, k) for k in range(len(legs)) if not done[k]] + [(moves[k][0], 1, k) for k in range(len(moves)) if not mdone[k]])
        pending = None                                    # tie='opt': the SL to apply after this bar
        stopped = False
        for dist, kind, k in events:
            if not reached(j, dist):
                break                                    # ascending distance: nothing further is reached either
            if kind == 0:
                lvl = e + s * dist * atr_i
                ex = max(o[j], lvl) if s == 1 else min(o[j], lvl)
                banked += leg_net(fr[k], ex)
                rem -= fr[k]
                done[k] = True
            else:
                mdone[k] = True
                off = moves[k][1]
                new = e + s * off * atr_i
                if s * (new - sl) > 0:                   # only toward profit
                    if tie == 'opt':
                        if pending is None or s * (new - pending[0]) > 0:
                            pending = (new, off)
                    else:
                        sl, sl_off, moved = new, off, True
                        trig_bar1 = trig_bar1 or m == 1
                        if rem > 1e-12 and sl_hit(j, sl):
                            fx = sl_fill(j, sl)
                            worst_moved_exit = min(worst_moved_exit, s * (fx - e) / risk)
                            fill_open = fill_open or fx != sl
                            banked += leg_net(rem, fx) - slip * rem
                            by_moved = True
                            rem = 0.0
                            stopped = True
                            break
        if stopped:
            path.append(banked)
            break
        if pending is not None:
            sl, sl_off, moved = pending[0], pending[1], True
            trig_bar1 = trig_bar1 or m == 1
        if rem <= 1e-12:
            rem = 0.0
            path.append(banked)
            break
        if m >= maxb:
            banked += leg_net(rem, c[j])
            rem = 0.0
            path.append(banked)
            break
        path.append(banked + leg_net(rem, c[j]))
    inv_ok = bool(rem == 0.0 and sl_off >= -SL_ATR - 1e-12 and np.isfinite(banked) and sum(f for f, d in zip(fr, done) if d) <= 1.0 + 1e-9
                and (not by_moved or worst_moved_exit >= -1.0 - 1e-9))
    return dict(R=float(banked), hold=int(hold), ehold=int(hold), fired=False, path=path, moved=moved, by_moved_sl=by_moved, sl_off=sl_off, inv_ok=inv_ok, trig_bar1=trig_bar1, fill_open=fill_open)


def _same(a, b):
    return (a['R'], a['hold'], a['ehold'], a['fired'], a['path']) == (b['R'], b['hold'], b['ehold'], b['fired'], b['path'])


# ------------------------------------------------------------------------------------------------ the study
def _calmar(ret, mtm):
    return ret / abs(mtm) if mtm else float('inf')


def run_sl_study(sig, coin_loader, grid0_ms, span_h, log=print, guard_fn=None, regression=T21_BASELINE, export=None):
    """sig: dict h, cid, side, score (test-fold signals of the primary tier, vol24 >= 10M$). coin_loader(cid) -> dense float64 [n,8] raw bars or None.
    regression: the T2.1 baseline numbers the gate 3b compares with (tests only pass None to skip it on synthetic data).
    Returns (results dict, text report). Raises StudyStop on a failed integrity gate."""
    import features as F
    h, cid, side = (np.asarray(sig[k], dtype=np.int64) for k in ('h', 'cid', 'side'))
    score = np.asarray(sig['score'], dtype=np.float64)
    n = len(h)
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}

    def coin_ctx(c):
        a = coin_loader(int(c))
        if a is None:
            return None
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        return dict(a=a, o=o, h=hi, l=lo, c=cl, atr=F.rma(F.tr(hi, lo, cl), 14))

    def bar_index(a, hh):
        return int((grid0_ms + int(hh) * XR.HOUR_MS - int(a[0, 0])) // XR.HOUR_MS)

    # ---- phase 1: every signal: the T2.1 baselines (they decide who is taken) and the 5 strategies (pessimistic) for their own-portfolio re-run
    base = {p: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64)) for p in BASELINES}
    own = {s: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64)) for s in SIDS}
    valid = np.zeros(n, bool)
    bad_inv = 0
    for c, idxs in by_coin.items():
        if guard_fn:
            guard_fn(f'H study phase 1 coin {c}')
        ctx = coin_ctx(c)
        if ctx is None:
            continue
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            if i < 0 or i + MAXB >= len(ctx['o']) or not np.isfinite(ctx['atr'][i]) or ctx['atr'][i] <= 0:
                continue
            valid[k] = True
            args = (ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]))
            for p in BASELINES:
                r = XR.simulate(*args, XR.PLANS[p])
                base[p]['R'][k], base[p]['hold'][k] = r['R'], r['hold']
            for sid, (plan, mv) in STRATS.items():
                r = simulate_sl(*args, PLANS[plan], mv)
                own[sid]['R'][k], own[sid]['hold'][k] = r['R'], r['hold']
                bad_inv += int(not r['inv_ok'])
    n_dropped = int(n - valid.sum())
    log(f'  study: {int(valid.sum())} of {n} signals simulated ({n_dropped} dropped: data end within 48 bars / no ATR)')
    keep = np.nonzero(valid)[0]
    h, cid, side, score = h[keep], cid[keep], side[keep], score[keep]
    for p in BASELINES:
        base[p] = {k: v[keep] for k, v in base[p].items()}
    for s in SIDS:
        own[s] = {k: v[keep] for k, v in own[s].items()}
    by_coin = {int(c): np.nonzero(cid == c)[0] for c in np.unique(cid)}
    n = len(h)
    taken = {p: XR.portfolio(h, cid, base[p]['hold'], score, side) for p in BASELINES}
    own_taken = {s: XR.portfolio(h, cid, own[s]['hold'], score, side) for s in SIDS}
    need = taken['CURRENT'] | taken['TP1']

    # ---- phase 2: per-trade results (paths) on every trade of either baseline's taken set; integrity 3/4/5 on the way
    VARS = ('base',) + SIDS + tuple('o_' + s for s in SIDS) + REFS
    res = {p: {v: dict(R=np.full(n, np.nan), hold=np.zeros(n, np.int64), path=[None] * n, moved=np.zeros(n, bool), trig1=np.zeros(n, bool), fillopen=np.zeros(n, bool), bymoved=np.zeros(n, bool)) for v in VARS} for p in BASELINES}
    bad3 = bad4 = checked3 = checked4 = 0
    for c, idxs in by_coin.items():
        idxs = idxs[need[idxs]]
        if not len(idxs):
            continue
        if guard_fn:
            guard_fn(f'H study phase 2 coin {c}')
        ctx = coin_ctx(c)
        for k in idxs:
            i = bar_index(ctx['a'], h[k])
            args = (ctx['o'], ctx['h'], ctx['l'], ctx['c'], i, ctx['atr'][i], int(side[k]))
            sims = {}
            for sid, (plan, mv) in STRATS.items():
                sims[sid] = simulate_sl(*args, PLANS[plan], mv)
                sims['o_' + sid] = simulate_sl(*args, PLANS[plan], mv, tie='opt')
                bad_inv += int(not sims[sid]['inv_ok']) + int(not sims['o_' + sid]['inv_ok'])
            for ref in REFS:
                sims[ref] = simulate_sl(*args, PLANS[ref])
            for p in BASELINES:
                if not taken[p][k]:
                    continue
                b = XR.simulate(*args, XR.PLANS[p])
                # integrity 3: no SL management == the T2.1 simulator, bit for bit
                bad3 += int(not _same(b, simulate_sl(*args, XR.PLANS[p])))
                checked3 += 1
                sims['base'] = b
                for v in VARS:
                    r = sims[v]
                    res[p][v]['R'][k], res[p][v]['hold'][k], res[p][v]['path'][k] = r['R'], r['hold'], r['path']
                    res[p][v]['moved'][k] = bool(r.get('moved', False))
                    res[p][v]['trig1'][k], res[p][v]['fillopen'][k], res[p][v]['bymoved'][k] = (bool(r.get(x, False)) for x in ('trig_bar1', 'fill_open', 'by_moved_sl'))
            # integrity 4: a trigger that can never be reached == the plain plan (and the plain plan == the T2.1 simulator on the same legs)
            for sid, (plan, mv) in STRATS.items():
                if not (taken['CURRENT'][k] or taken['TP1'][k]):
                    continue
                plain = simulate_sl(*args, PLANS[plan])
                never = simulate_sl(*args, PLANS[plan], tuple((1e9, off) for _, off in mv))
                bad4 += int(not (_same(plain, never) and _same(plain, XR.simulate(*args, PLANS[plan]))))
                checked4 += 1
    out = dict(n_signals=int(n), n_dropped=n_dropped, baselines={}, integrity=dict(i3_checked=int(checked3), i3_bad=int(bad3), i4_checked=int(checked4), i4_bad=int(bad4), i5_bad=int(bad_inv)))
    lines = [f'INTEGRITY 3 (no SL management == the T2.1 simulator, R/hold/ehold/fired/path, every taken trade of both baselines): {checked3} checks, {bad3} differences -> {"OK" if not bad3 else "FAILED"}',
             f'INTEGRITY 4 (a never-reached trigger == the plain plan == the T2.1 simulator on the same legs): {checked4} checks, {bad4} differences -> {"OK" if not bad4 else "FAILED"}',
             f'INTEGRITY 5 (invariants on every simulated trade, both tie rules: SL never moved away from profit, all legs/remainder accounted): {bad_inv} violations -> {"OK" if not bad_inv else "FAILED"}']
    if bad3 or bad4 or bad_inv:
        raise StudyStop('integrity check failed:\n' + '\n'.join(lines))
    grid_half = _half_years(h, grid0_ms)
    span_months = max(span_h / 730.5, 1e-9)
    lines.append(f'B1 SL-MANAGEMENT STUDY (pre-registered, research/PREREG_B1_SL_MANAGEMENT.md, frozen 2026-11-18): {n} signals (tier >= 10M$; {n_dropped} dropped before it), '
                 f'{int(taken["CURRENT"].sum())} taken under CURRENT / {int(taken["TP1"].sum())} under TP1 (portfolio cap 5, one position per coin, risk 0.25 %); '
                 f'verdicts use the PESSIMISTIC same-bar rule, the optimistic variant is a bracket only')
    # the regression gate (integrity 3b): the baselines reproduce RESULTS_T2_1
    reg = []
    for p in (BASELINES if regression else ()):
        t_idx = np.nonzero(taken[p])[0]
        B = res[p]['base']
        sb = _stats(B['R'][t_idx])
        mtm = mtm_maxdd(h[t_idx], B['hold'][t_idx] + 0, B['R'][t_idx], [B['path'][k] for k in t_idx])
        ref = regression[p]
        ok = sb['n'] == ref['n'] and abs(sb['mean'] - ref['mean']) < 0.0006 and abs(mtm - ref['mtm']) < 0.0006
        reg.append(f'{p}: n {sb["n"]} (T2.1 {ref["n"]}), mean {sb["mean"]:+.3f} ({ref["mean"]:+.3f}), MTM maxDD {mtm * 100:.1f} % ({ref["mtm"] * 100:.1f} %) -> {"OK" if ok else "FAILED"}')
        out['integrity'][f'regression_{p}'] = bool(ok)
    lines.append('INTEGRITY 3b (baselines reproduce RESULTS_T2_1): ' + (' | '.join(reg) if reg else 'SKIPPED (tests only)'))
    if any('FAILED' in r for r in reg):
        raise StudyStop('integrity check 3b failed: the baselines do not reproduce RESULTS_T2_1\n' + '\n'.join(lines))
    # ---- the comparison
    p10, ids10 = [], []                                  # the 10-test Holm, information only
    cache = {}
    for p in BASELINES:
        t_idx = np.nonzero(taken[p])[0]
        B = res[p]['base']
        hy_t = grid_half[t_idx]
        halves = sorted(set(hy_t))
        sd = side[t_idx]
        base_ret, base_dd = equity(h[t_idx], B['hold'][t_idx], B['R'][t_idx])
        base_mtm = mtm_maxdd(h[t_idx], B['hold'][t_idx], B['R'][t_idx], [B['path'][k] for k in t_idx])
        sb = _stats(B['R'][t_idx])
        base_tpm = sb['n'] / span_months
        base_cal = _calmar(base_ret, base_mtm)
        if export is not None:                               # report only (batch1_pit: day-block SEs next to every row); nothing below reads it
            export[(p, 'baseline')] = dict(h=h[t_idx].copy(), R=B['R'][t_idx].copy())
        lines += ['', f'== baseline {p}: n {sb["n"]}, mean R {sb["mean"]:+.3f} (SE {sb["se"]:.3f}), win {sb["win"] * 100:.0f} %, PF {sb["pf"]:.2f}, return {base_ret * 100:+.1f} %, maxDD {base_dd * 100:.1f} %, '
                       f'MTM maxDD {base_mtm * 100:.1f} %, Calmar {base_cal:.2f}, {base_tpm:.1f} trades/month']
        tests = {s: paired(res[p][s]['R'][t_idx] - B['R'][t_idx]) for s in SIDS}
        pv = [p_two_sided(tests[s]['t']) for s in SIDS]
        adj, _ = holm(pv)
        holm_p = dict(zip(SIDS, adj))
        cache[p] = dict(pv=pv)
        p10 += pv
        ids10 += [(p, s) for s in SIDS]
        lines.append('id  n    meanR   diff   SE    t     Holm-p  win%  MTM-dd   Calmar  own-tr/mo  changed  chg-diff  verdict')
        rows_out = {}
        for s in SIDS:
            Rs, hs = res[p][s]['R'][t_idx], res[p][s]['hold'][t_idx]
            d = tests[s]
            diff_i = Rs - B['R'][t_idx]
            ret, dd = equity(h[t_idx], hs, Rs)
            mtm = mtm_maxdd(h[t_idx], hs, Rs, [res[p][s]['path'][k] for k in t_idx])
            cal = _calmar(ret, mtm)
            pos_h = sum(1 for hk in halves if diff_i[hy_t == hk].mean() > 0)
            sides_ok = all((diff_i[sd == x].mean() >= 0) for x in (1, -1) if (sd == x).any())
            own_tpm = int(own_taken[s].sum()) / span_months
            tpm_ok = own_tpm >= (1 - MAX_TRADES_DROP) * base_tpm
            crit = [d['mean'] >= MIN_DIFF, abs(d['mean']) >= 2 * d['se'] and d['t'] > 0 and holm_p[s] < 0.05, mtm >= base_mtm - MAX_DD_WORSE,
                    pos_h >= _need_pos(len(halves)), bool(sides_ok), bool(tpm_ok)]
            bo = boot_maxdd_diff(h[t_idx], hs, Rs, None, h[t_idx], B['hold'][t_idx], B['R'][t_idx], None, span_h)
            pos_r = 0
            for hk in halves:
                sel = hy_t == hk
                r_h, _ = equity(h[t_idx][sel], hs[sel], Rs[sel])
                pos_r += int(r_h > 0)
            rcrit = [d['mean'] >= R_MIN_DIFF, (mtm - base_mtm) >= R_MIN_DD_BETTER and bo[0] >= R_MIN_DD_BETTER, cal > base_cal, pos_r >= _need_pos(len(halves)), True]
            if all(crit):
                verdict = 'IMPROVEMENT'
            elif all(rcrit):
                verdict = 'RISK REDUCTION'
            else:
                verdict = 'no evidence' if not (crit[0] and crit[1]) else 'fails ' + ','.join(str(k + 1) for k, v in enumerate(crit) if not v)
            plain_R = _plain_R(res[p], s, t_idx)
            chg = res[p][s]['moved'][t_idx] & (np.abs(Rs - plain_R) > 1e-12)
            cd = float(np.mean(Rs[chg] - plain_R[chg])) if chg.any() else float('nan')
            lines.append(f'{s:<3} {len(t_idx):>4} {Rs.mean():+.3f} {d["mean"]:+.3f} {d["se"]:.3f} {d["t"]:+.1f} {holm_p[s]:.3f}  {(Rs > 0).mean() * 100:3.0f}  {mtm * 100:6.1f} % {cal:6.2f}  '
                         f'{own_tpm:6.1f}   {chg.mean() * 100:5.1f} %  {cd:+.3f}  {verdict}')
            if export is not None:
                export[(p, s)] = dict(h=h[t_idx].copy(), R=Rs.copy(), d=diff_i.copy())
            rows_out[s] = dict(mean=float(Rs.mean()), diff=d['mean'], se=d['se'], t=d['t'], holm_p=holm_p[s], win=float((Rs > 0).mean()), mtm=mtm, calmar=cal, ret=ret, maxdd=dd,
                               own_tpm=own_tpm, crit=crit, rcrit=rcrit, boot=bo, pos_halves=pos_h, n_halves=len(halves), verdict=verdict, changed=float(chg.mean()), changed_diff=cd)
            half_d = ' '.join(f'{hk}:{diff_i[hy_t == hk].mean():+.3f}' for hk in halves)
            ls_d = ' '.join(f'{nm}:{diff_i[sd == x].mean():+.3f}(n{int((sd == x).sum())})' for nm, x in (('long', 1), ('short', -1)) if (sd == x).any())
            lines.append(f'      {s} diff by half-year {half_d} | {ls_d} | Calmar {cal:.2f} vs {base_cal:.2f}, MTM maxDD diff {(mtm - base_mtm) * 100:+.1f} pt, bootstrap maxDD diff median {bo[0] * 100:+.1f} '
                         f'[{bo[1] * 100:+.1f}, {bo[2] * 100:+.1f}] pt | criteria {"".join("Y" if x else "n" for x in crit)} risk-red {"".join("Y" if x else "n" for x in rcrit)}')
        out['baselines'][p] = dict(n=int(len(t_idx)), mean=sb['mean'], maxdd=base_dd, mtm=base_mtm, calmar=base_cal, rows=rows_out)
        # the bracket: optimistic tie rule, REPORT ONLY
        lines.append('OPTIMISTIC tie bracket (moved SL only from the next bar; REPORT ONLY, no verdict):  id  meanR   diff   MTM-dd   Calmar   | pessimistic meanR / MTM-dd / Calmar')
        for s in SIDS:
            Ro, ho = res[p]['o_' + s]['R'][t_idx], res[p]['o_' + s]['hold'][t_idx]
            ret, _dd = equity(h[t_idx], ho, Ro)
            mtm = mtm_maxdd(h[t_idx], ho, Ro, [res[p]['o_' + s]['path'][k] for k in t_idx])
            r = rows_out[s]
            lines.append(f'  {s}  {Ro.mean():+.3f} {Ro.mean() - sb["mean"]:+.3f} {mtm * 100:7.1f} % {_calmar(ret, mtm):6.2f}   | {r["mean"]:+.3f} / {r["mtm"] * 100:.1f} % / {r["calmar"]:.2f}')
            r['opt'] = dict(mean=float(Ro.mean()), diff=float(Ro.mean() - sb['mean']), mtm=mtm, calmar=_calmar(ret, mtm))
        # reference rows (plain plans, not tested) and the SL-move effect (strategy minus its own plain plan)
        lines.append('REFERENCE plain plans (descriptive, not tested):  plan  meanR   diff-vs-baseline  MTM-dd   Calmar')
        for ref in REF_ROWS:
            Rr, hr = res[p][ref]['R'][t_idx], res[p][ref]['hold'][t_idx]
            ret, _dd = equity(h[t_idx], hr, Rr)
            mtm = mtm_maxdd(h[t_idx], hr, Rr, [res[p][ref]['path'][k] for k in t_idx])
            lines.append(f'  {ref:<5} {Rr.mean():+.3f} {Rr.mean() - sb["mean"]:+.3f} {mtm * 100:7.1f} % {_calmar(ret, mtm):6.2f}')
        lines.append('SL-MOVE EFFECT (strategy minus its own plain plan, paired, descriptive):')
        for s in SIDS:
            plain_R = _plain_R(res[p], s, t_idx)
            e_ = paired(res[p][s]['R'][t_idx] - plain_R)
            lines.append(f'  {s} vs {STRATS[s][0]}: {e_["mean"]:+.3f} R/trade (SE {e_["se"]:.3f}, t {e_["t"]:+.1f}); the move was triggered on {res[p][s]["moved"][t_idx].mean() * 100:.1f} % of trades, '
                         f'on the ENTRY BAR (bar 1) on {res[p][s]["trig1"][t_idx].mean() * 100:.1f} % (pessimistic rule: the rest is stopped at entry in that same bar); '
                         f'{int(res[p][s]["bymoved"][t_idx].sum())} exits by the moved SL, {int(res[p][s]["fillopen"][t_idx].sum())} of them filled at the bar OPEN (gap / open beyond the moved SL) rather than at the SL level')
        # own-portfolio re-run (each strategy with its OWN occupancy), descriptive + criterion (vi)
        lines.append('OWN-PORTFOLIO re-run (each strategy with its own holds; descriptive + criterion vi):  id  n  trades/month  meanR  return  maxDD')
        for s in SIDS:
            ot = np.nonzero(own_taken[s])[0]
            Ro_ = own[s]['R'][ot]
            ret, dd = equity(h[ot], own[s]['hold'][ot], Ro_)
            lines.append(f'  {s}  {len(ot)}  {len(ot) / span_months:.1f}  {Ro_.mean():+.3f}  {ret * 100:+.1f} %  {dd * 100:.1f} %  (baseline {p}: {base_tpm:.1f}/month)')
            out['baselines'][p]['rows'][s]['own'] = dict(n=int(len(ot)), mean=float(Ro_.mean()), ret=ret, maxdd=dd)
    adj10, _ = holm(p10)
    lines.append('')
    lines.append('Holm over ALL 10 tests (information only; verdicts use the 5-test family per baseline): ' + ', '.join(f'{p}/{s} {a:.3f}' for (p, s), a in zip(ids10, adj10)))
    lines.append('CAVEATS: normal approximation for p-values; same-entries comparison on the baseline\'s taken set (a strategy with other hold times does not change who is taken; see the own-portfolio re-run); '
                 'MTM = real bar-close paths; the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); the moved stop is a stop-market, its slippage is NOT modelled; '
                 'plan legs get no maker rebate; the pessimistic tie rule assumes the bar went to the target first and then back to the moved SL; a backtest: live fills can differ.')
    return out, '\n'.join(lines)


def _plain_R(resp, s, t_idx):
    """R of the strategy's own plain plan (no SL move) on the same trades."""
    plan = STRATS[s][0]
    return resp[plan]['R'][t_idx]
