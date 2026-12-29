"""I-020 positioning filter (research/PREREG_POSITIONING_FILTER.md, FROZEN 2026-12-27; REPORT ONLY, research / trainer only, nothing here is imported by the bot).

Three arms (P1 open interest, P2 taker flow, P3 premium) REMOVE the control's candidate signals that stand on the crowded side of ONE positioning measure; the freed slots are refilled by the
next-ranked signals (pseries_research.variant). The control and every arm are NET of funding (spot_report.set_funding must be on; the gross numbers are printed next to them). The three measures
come from the checksummed archive cache through derivs.py, point in time; they are built ONCE per row of the training matrix (a panel), then looked up per window (nothing is re-read).

Segment = from the first month with >= 80 % coverage of all three measures (window 0 / seed 7 candidates) to the last funding-covered trade; under 120 days = NOT TESTABLE.
Holm: brain.holm_month over THIS study's three arms (alpha = the month level 0.0042), separately per stress arm. The brain's month adds the other ideas of the month; this is the least strict
family, and the report says so. The mirror rules are REPORT ONLY (window 0 / seed 7, no verdict, no Holm)."""
import calendar
import time

import numpy as np

import derivs as DV

PREREG_FROZEN = '2026-12-27'
MARGIN = 0.02                                  # success margin of criterion (i)
MIN_CHANGED = 40                               # fewer of the control's trades changed in the segment: underpowered, no verdict
FLOOR_DAYS = 120
BOOT_N, BOOT_SEED = 2000, 20270105
BLOCK_H = 168
LAST_MONTHS_H = 183 * 24                       # "without the last 6 months"
HOUR_MS = 3_600_000
ARMS = (('P1', 'P1 OPEN INTEREST: remove a signal (either side) when oi24 is in the top tertile'),
        ('P2', 'P2 TAKER FLOW: remove a long when tk24 is in the top tertile, a short when it is in the bottom tertile'),
        ('P3', 'P3 PREMIUM: remove a long when prem is in the top tertile, a short when it is in the bottom tertile'))


class PosStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ panel (built once)
def row_panel(D, mapping, cache, grid0_ms, lo_h, log=print):
    """The three measures at the decision time of EVERY training-matrix row from hour lo_h on whose coin has a futures contract: T = the open of the entry bar = grid0 + (h + 1) hours.
    Returns dict(feat={measure: float64 [n_rows]}, src={measure: int8 [n_rows]}, cov=derivs coverage counters)."""
    coins = D['coins']
    cid, hidx = np.asarray(D['cid'], dtype=np.int64), np.asarray(D['hidx'], dtype=np.int64)
    has = np.array([bool(mapping.get(c)) for c in coins])
    rows = np.nonzero((hidx >= int(lo_h)) & has[cid])[0]
    te = int(grid0_ms) + (hidx[rows] + 1) * HOUR_MS
    sig = dict(cid=cid[rows], te=te)
    f, cov = DV.build_features(sig, coins, mapping, cache, int(te.min()) if len(te) else 0, int(te.max()) + 1 if len(te) else 0, log=log)
    n = len(hidx)
    feat = {k: np.full(n, np.nan) for k in DV.MEASURES}
    src = {k: np.full(n, -1, dtype=np.int8) for k in DV.MEASURES}
    for k in DV.MEASURES:
        feat[k][rows] = f[k]
        src[k][rows] = cov['src'][k]
    cov = {k: v for k, v in cov.items() if k != 'src'}
    return dict(feat=feat, src=src, cov=cov)


def sig_features(panel, ctx, sA, plain_only=False):
    """The panel's values at each candidate signal (cid, h) of a window; NaN where the signal is not a futures-listed candidate (fok False) or has no row."""
    rows = ctx['rowmat'][np.asarray(sA['cid'], dtype=np.int64), np.asarray(sA['h'], dtype=np.int64)]
    ok = (rows >= 0) & np.asarray(sA['fok'], bool)
    out = {}
    for k in DV.MEASURES:
        v = np.full(len(rows), np.nan)
        v[ok] = panel['feat'][k][rows[ok]]
        if plain_only:
            s = np.full(len(rows), -1, dtype=np.int8)
            s[ok] = panel['src'][k][rows[ok]]
            v = np.where(s == 0, v, np.nan)
        out[k] = v
    return out


def fold_of(h, folds):
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    return np.searchsorted(lows, np.asarray(h, dtype=np.int64), side='right') - 1


# ------------------------------------------------------------------------------------------------ books
def make_books(sA, mA, mask):
    """(net book, gross book) of the signals in `mask`, ranked by the live score, cap 5 (pseries_research.variant). The gross book has the same trades and the R before funding."""
    import pseries_research as PS
    if 'R_nofund' not in mA:
        raise PosStop('POSITIONING FILTER: the simulation did not charge funding (spot_report.set_funding is off)')
    net = PS.variant(sA, mA, mask=mask, score=sA['score_abs'])
    return net, gross_of(net, mA, mask)


def gross_of(net, mA, mask):
    """The gross (before funding) twin of a net book built on `mask`: same trades, R before funding."""
    ix = np.nonzero(mask)[0]
    return dict(sig=net['sig'], sim=dict(R=np.asarray(mA['R_nofund'])[ix], hold=net['sim']['hold']), tk=net['tk'])


def seg(b, lo_h, hi_h):
    """The book's taken trades entered in [lo_h, hi_h) whose whole holding period is funding-covered."""
    tk = b['tk']
    h = np.asarray(b['sig']['h'])[tk]
    cov = np.asarray(b['sig']['fund_covered'], bool)[tk]
    return dict(b, tk=tk[(h >= lo_h) & (h < hi_h) & cov])


def keys_of(b):
    tk = b['tk']
    return set(zip(b['sig']['cid'][tk].tolist(), b['sig']['side'][tk].tolist(), b['sig']['h'][tk].tolist()))


def mean_diff(a, c):
    ra, rc = a['sim']['R'][a['tk']], c['sim']['R'][c['tk']]
    return None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())


def month_start_h(ym, grid0_ms):
    y, m = int(ym[:4]), int(ym[5:7])
    return int((calendar.timegm((y, m, 1, 0, 0, 0)) * 1000 - int(grid0_ms)) // HOUR_MS)


def block_se(h, R, span_h, n=BOOT_N, block=BLOCK_H, seed=BOOT_SEED):
    """7-day-block bootstrap SE of a book's mean R (the control's own, for the MDE)."""
    h, R = np.asarray(h), np.asarray(R, dtype=np.float64)
    if len(R) < 2:
        return None
    k = h // block
    keys, ix = np.unique(k, return_inverse=True)
    S, N = np.bincount(ix, weights=R, minlength=len(keys)), np.bincount(ix, minlength=len(keys)).astype(float)
    nb = max(1, int(np.ceil(span_h / block)))
    rng = np.random.default_rng(seed)
    m = np.empty(n)
    for r in range(n):
        cnt = np.bincount(rng.integers(0, len(keys), size=nb), minlength=len(keys)).astype(float)
        m[r] = (cnt @ S) / (cnt @ N) if cnt @ N else np.nan
    m = m[np.isfinite(m)]
    return float(m.std(ddof=1)) if len(m) > 1 else None


def month_of(te_ms):
    return time.strftime('%Y-%m', time.gmtime(int(te_ms) / 1000))


# ------------------------------------------------------------------------------------------------ verdict of one arm on one segment
def judge(name, keep, lo_h, hi_h, grid0_ms):
    """One arm on one segment (window 0 / seed 7 books in `keep`): the paired bootstraps (net with p, gross) and the segment's books."""
    import s0l_research as S0
    span_h = int(hi_h - lo_h)
    ctl_k = seg(keep['ctl']['base'][0], lo_h, hi_h)
    _d, half = S0._day_half(np.asarray(ctl_k['sig']['h'])[ctl_k['tk']], grid0_ms)
    halves = sorted(set(half.tolist()))
    sg = {a: (seg(keep['arm'][name][a][0], lo_h, hi_h), seg(keep['ctl'][a][0], lo_h, hi_h)) for a in ('base', 'stress')}
    gg = {a: (seg(keep['arm'][name][a][1], lo_h, hi_h), seg(keep['ctl'][a][1], lo_h, hi_h)) for a in ('base', 'stress')}
    changed = len(keys_of(sg['base'][1]) - keys_of(sg['base'][0]))
    boots = {a: S0.paired_block_boot(sg[a][0], sg[a][1], span_h, n=BOOT_N, seed=BOOT_SEED, with_p_le0=True) for a in ('base', 'stress')}
    gboots = {a: S0.paired_block_boot(gg[a][0], gg[a][1], span_h, n=BOOT_N, seed=BOOT_SEED) for a in ('base', 'stress')}
    return dict(boot=boots, gboot=gboots, changed=changed, sg=sg, halves=halves, span_h=span_h)


def evaluate(names, keep, wins, seeds, lo_h, hi_h, grid0_ms, key='net'):
    """All arms on one segment: bootstrap p, Holm over the arms per stress arm, criteria (i)-(ix), verdict. Returns {name: dict}."""
    import brain as BR
    import pseries_research as PS
    import s1rm1_research as S1
    pre = {n: judge(n, keep, lo_h, hi_h, grid0_ms) for n in names}
    pv = {}
    for n in names:
        for a in ('base', 'stress'):
            p = pre[n]['boot'][a].get('p_le0')
            pv[(n, 'POS', a)] = 1.0 if pre[n]['changed'] < MIN_CHANGED or p is None else float(p)
    adj = BR.holm_month(pv)
    res = {}
    for n in names:
        J = pre[n]
        r = dict(changed=J['changed'], boot=J['boot'], gboot=J['gboot'], holm={a: (pv[(n, 'POS', a)], adj[(n, 'POS', a)]) for a in ('base', 'stress')}, lines=[], crit={}, stats={})
        ok_books = True
        for a in ('base', 'stress'):
            sa = S1.book_stats(J['sg'][a][0], grid0_ms, J['span_h'], J['halves'])
            sc = S1.book_stats(J['sg'][a][1], grid0_ms, J['span_h'], J['halves'])
            if sa is None or sc is None:
                ok_books = False
                break
            w7 = [None if d is None or d[a][key] is None else round(d[a][key], 4) for d in wins[n][seeds[0]]]
            crit, _x = PS.crit_imp(sa, sc, J['boot'][a], adj[(n, 'POS', a)], J['halves'], w7, alpha=BR.ALPHA_MONTH)
            sm = {}
            for sd in seeds:
                v = [d[a][key] for d in wins[n][sd] if d is not None and d[a][key] is not None]
                sm[sd] = float(np.mean(v)) if v else None
            crit[f"viii seeds {' / '.join(map(str, seeds[1:]))}: the 8-window mean difference has seed {seeds[0]}'s sign"] = (
                sm[seeds[0]] is not None and all(sm.get(x) is not None and np.sign(sm[x]) == np.sign(sm[seeds[0]]) for x in seeds[1:]))
            gd = J['gboot'][a]['diff']
            crit['ix gross (before funding) paired diff >= 0'] = gd is not None and gd >= 0
            r['crit'][a], r['stats'][a] = crit, (sa, sc)
        if not ok_books:
            r['verdict'] = 'NO TRADE'
        elif J['changed'] < MIN_CHANGED:
            r['verdict'] = 'UNDERPOWERED (no verdict)'
        else:
            v = PS.verdict('imp', r['crit']['base'], r['crit']['stress'], J['boot']['base'])
            r['verdict'] = 'PASS' if v.startswith('PASS') else v.split(' (')[0]
        res[n] = r
    return res


# ------------------------------------------------------------------------------------------------ the study
def run_study(D, ctx, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, fut, n_windows, step_h, seeds, panel, lo_h_warm, time_limit_s=None, edge_hook=None, log=print):
    """The three arms against one control (+ mirrors, report only). Funding must already be on (spot_report.set_funding). Returns (lines, res)."""
    import brain as BR
    import pseries_research as PS
    import s0l_research as S0
    t_start = time.time()
    names = [n for n, _t in ARMS]
    coins = D['coins']
    wins = {n: {sd: [] for sd in seeds} for n in names}
    keep, seginfo, done = {}, {}, 0
    edge_lines = []
    stopped = None
    for sd in seeds:
        for k in range(n_windows):
            t0 = time.time()
            c = BR.build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_ctl, fut, step_h)
            sA0 = c['sims']['base'][0]
            if 'fund_covered' not in sA0:
                raise PosStop('POSITIONING FILTER: the simulation did not charge funding (spot_report.set_funding is off)')
            first = k == 0 and sd == seeds[0]
            fok = np.asarray(sA0['fok'], bool)
            feat = sig_features(panel, ctx, sA0)
            fold = fold_of(sA0['h'], c['fk'])
            if first:
                cov = DV.coverage_by_month({m: feat[m][fok] for m in DV.MEASURES}, np.asarray(sA0['te'])[fok])
                first_ym = DV.first_covered_month(cov)
                cov_ok = np.asarray(sA0['fund_covered'], bool) & fok & np.isfinite(c['sims']['base'][1]['R'])
                hi = int(np.asarray(sA0['h'])[cov_ok].max()) + 1 if cov_ok.any() else 0
                if first_ym is None:
                    seginfo = dict(cov=cov, status='NOT TESTABLE: no month has >= 80 % coverage of all three measures')
                    break
                lo = month_start_h(first_ym, grid0_ms)
                days = (hi - lo) / 24.0
                seginfo = dict(cov=cov, first=first_ym, lo=lo, hi=hi, days=days, ex6_hi=hi - LAST_MONTHS_H,
                               status=None if days >= FLOOR_DAYS else f'NOT TESTABLE: the funding-covered segment is {days:.0f} days (floor {FLOOR_DAYS})')
                if seginfo['status']:
                    break
                keep['alt_share'] = panel['cov'].get('alt_share', 0.0)
                okr = fok & np.isfinite(c['sims']['base'][1]['R'])
                keep['te_mismatch'] = (int((np.asarray(sA0['te'])[okr] != int(grid0_ms) + (np.asarray(sA0['h'])[okr] + 1) * HOUR_MS).sum()), int(okr.sum()))
            rms = {n: DV.remove_mask(DV.RULES[i], feat, sA0['side'], fold) for i, n in enumerate(names)}
            books = {'ctl': {}, 'arm': {n: {} for n in names}}
            for a in ('base', 'stress'):
                sA, mA = c['sims'][a]
                books['ctl'][a] = (c['books'][a], gross_of(c['books'][a], mA, fok))
                for n in names:
                    books['arm'][n][a] = make_books(sA, mA, fok & ~rms[n])
            wk = {}
            for n in names:
                wk[n] = {a: dict(net=mean_diff(seg(books['arm'][n][a][0], seginfo['lo'], seginfo['hi']), seg(books['ctl'][a][0], seginfo['lo'], seginfo['hi'])),
                                 net_ex6=mean_diff(seg(books['arm'][n][a][0], seginfo['lo'], seginfo['ex6_hi']), seg(books['ctl'][a][0], seginfo['lo'], seginfo['ex6_hi'])),
                                 gross=mean_diff(seg(books['arm'][n][a][1], seginfo['lo'], seginfo['hi']), seg(books['ctl'][a][1], seginfo['lo'], seginfo['hi'])))
                         for a in ('base', 'stress')}
                wins[n][sd].append(wk[n])
            if first:
                keep.update(books)
                keep['rm'] = {n: rms[n][fok] for n in names}                         # indexed like the control book's signals (fok subset)
                keep['sA'] = sA0
                keep['fok'] = fok
                keep['mA'] = c['sims']['base'][1]
                keep['mirror'] = {}
                keep['plain'] = {}
                feat_p = sig_features(panel, ctx, sA0, plain_only=True)
                for i, n in enumerate(names):
                    mir = DV.remove_mask(DV.RULES[i], feat, sA0['side'], fold, mirror=True)
                    keep['mirror'][n] = {a: make_books(c['sims'][a][0], c['sims'][a][1], fok & ~mir)[0] for a in ('base', 'stress')}
                    rp = DV.remove_mask(DV.RULES[i], feat_p, sA0['side'], fold)
                    keep['plain'][n] = {a: make_books(c['sims'][a][0], c['sims'][a][1], fok & ~rp)[0] for a in ('base', 'stress')}
                if edge_hook is not None:
                    edge_lines = edge_hook(c)
            del c
            done += 1
            log(f"  POSFILTER seed {sd} window {k + 1}/{n_windows}: " + ' | '.join(f"{n} net diff base {wk[n]['base']['net']}" for n in names) + f' | {time.time() - t0:.0f} s')
            if time_limit_s and time.time() - t_start > time_limit_s and done < len(seeds) * n_windows:
                stopped = f'time guard {time_limit_s / 3600:.1f} h reached after {done} of {len(seeds) * n_windows} windows'
                break
        if seginfo.get('status') or stopped:
            break
    res = dict(seg=seginfo, windows_done=done, stopped=stopped, verdict={}, seconds=0)
    L = [f'POSITIONING FILTER (report only; PREREG_POSITIONING_FILTER I-020, frozen {PREREG_FROZEN}): control F0x (PIT + exclusion, CURRENT, cap 5, c2 off), NET of funding (gross printed next to it), '
         f'{n_windows} windows x seeds {", ".join(map(str, seeds))}, stress {stress:g} R; p-values on window 0 / seed {seeds[0]}, {BOOT_N} draws, seed {BOOT_SEED}']
    if seginfo.get('cov'):
        L += DV.fmt_coverage(seginfo['cov'], panel['cov'])
    if seginfo.get('status'):
        L.append('POSITIONING FILTER: ' + seginfo['status'] + ' (counted, no verdict)')
        res['seconds'] = int(time.time() - t_start)
        return L + edge_lines, res
    if stopped or done < len(seeds) * n_windows:
        L.append(f"POSITIONING FILTER: NOT COMPLETED - {stopped or 'stopped early'} (counted, no verdict)")
        res['seconds'] = int(time.time() - t_start)
        return L + edge_lines, res
    lo, hi = seginfo['lo'], seginfo['hi']
    span_h = hi - lo
    ctl = seg(keep['ctl']['base'][0], lo, hi)
    se = block_se(np.asarray(ctl['sig']['h'])[ctl['tk']], ctl['sim']['R'][ctl['tk']], span_h)
    mde = None if se is None else 2.0 * np.sqrt(2.0) * se
    note = '' if mde is None or mde <= MARGIN else ' - UNDERPOWERED FOR THE MARGIN'
    L.append(f"MINIMUM DETECTABLE EFFECT (from the control only, before any arm number): control mean net R {float(ctl['sim']['R'][ctl['tk']].mean()):+.4f} over {len(ctl['tk'])} trades, 7-day-block bootstrap SE "
             f"{'n/a' if se is None else format(se, '.4f')}, MDE = 2 x sqrt(2) x SE = {'n/a' if mde is None else format(mde, '.4f')} R vs the success margin {MARGIN:+.2f} R{note}")
    L.append(f"SEGMENT: {time.strftime('%Y-%m-%d', time.gmtime((int(grid0_ms) + lo * HOUR_MS) / 1000))} .. {time.strftime('%Y-%m-%d', time.gmtime((int(grid0_ms) + hi * HOUR_MS) / 1000))} "
             f"({seginfo['days']:.0f} days; starts at the first month with >= 80 % coverage on all three measures: {seginfo['first']}; ends at the last funding-covered trade)")
    mm = keep.get('te_mismatch', (0, 0))
    L.append(f"  decision-time check: {mm[0]} of {mm[1]} simulated candidate signals (window 0 / seed {seeds[0]}) have an entry bar that is not exactly one hour after the signal bar (a data gap); the panel's value is for the grid time")
    full = evaluate(names, keep, wins, seeds, lo, hi, grid0_ms)
    ex6 = evaluate(names, keep, wins, seeds, lo, seginfo['ex6_hi'], grid0_ms, key='net_ex6') if seginfo['ex6_hi'] - lo >= FLOOR_DAYS * 24 else None
    L.append(f"  Holm: brain.holm_month over THIS study's three arms (alpha {alpha_month():.4f}, per stress arm). The month's other ideas are NOT in this run: this is the LEAST strict family; "
             f"a pass here is re-Holmed with the month's ideas before it counts")
    for n, title in ARMS:
        R = full[n]
        L.append(f'  == {title} ==')
        L += arm_lines(n, R, keep, seginfo, grid0_ms, note)
        res['verdict'][n] = R['verdict']
        L += arm_extras(n, keep, lo, hi, grid0_ms, seginfo, panel, ex6[n] if ex6 else None)
        L.append(f"{title.split(':')[0]} VERDICT: IMPROVEMENT {R['verdict']}{note}")
    res['seconds'] = int(time.time() - t_start)
    return L + edge_lines, res


def alpha_month():
    import brain as BR
    return BR.ALPHA_MONTH


# ------------------------------------------------------------------------------------------------ printing
def arm_lines(n, R, keep, seginfo, grid0_ms, note):
    L = []
    for a in ('base', 'stress'):
        if a not in R['stats']:
            continue
        sa, sc = R['stats'][a]
        b, g = R['boot'][a], R['gboot'][a]
        L.append(f"  {a}: arm mean net R {sa['mean_R']:+.4f} (n {sa['n']}, day-block SE {sa['se_day']:.4f}, lb95 {sa['lb95']:+.4f}) vs control {sc['mean_R']:+.4f} (n {sc['n']}, SE {sc['se_day']:.4f}, lb95 {sc['lb95']:+.4f}); "
                 f"paired net diff {b['diff']} (SE {b['se']}, t {b['t']}, lb95 {b['lo95']}, hi95 {b['hi95']}, p(diff<=0) {b.get('p_le0')}); gross (before funding) diff {g['diff']} (t {g['t']}, lb95 {g['lo95']})")
        L.append(f"    Holm: p {R['holm'][a][0]:.4f}, adjusted {R['holm'][a][1]:.4f}")
        L.append('    criteria: ' + ' | '.join(f"{k}: {'yes' if ok else 'NO'}" for k, ok in R['crit'][a].items()))
    L.append(f"  trades changed in the segment (control trades not taken by the arm): {R['changed']}{' (< 40: underpowered)' if R['changed'] < MIN_CHANGED else ''}")
    return L


def arm_extras(n, keep, lo, hi, grid0_ms, seginfo, panel, ex6):
    """Reviewer items c-e of the prereg: December 2026 removals, tiers, funding cost of removed vs kept, plain-only sensitivity, mirror, removed per month by side, the result without the last 6 months."""
    import s0l_research as S0
    L = []
    ctl = keep['ctl']['base'][0]
    tk = ctl['tk']
    sg = ctl['sig']
    rm_sub = np.asarray(keep['rm'][n], bool)
    h = np.asarray(sg['h'])[tk]
    inseg = (h >= lo) & (h < hi) & np.asarray(sg['fund_covered'], bool)[tk]
    t = tk[inseg]
    gone = rm_sub[t]
    side = np.asarray(sg['side'])[t]
    te = np.asarray(sg['te'])[t]
    months = np.array([month_of(x) for x in te], dtype=object)
    per = []
    for ym in sorted(set(months.tolist())):
        m = (months == ym) & gone
        per.append(f"{ym} {int((m & (side == 1)).sum())}L/{int((m & (side == -1)).sum())}S")
    L.append(f"  removed control trades per month by side ({int(gone.sum())} of {len(t)}): " + ', '.join(per))
    L.append(f"  removed trades in December 2026 (the 12-10 autopsy that gave the idea is in that month, so it is not independent evidence): {int((gone & (months == '2026-12')).sum())}")
    fv = np.asarray(sg['fvol'])[t]
    if len(fv) >= 3:
        c1, c2 = np.quantile(fv, [1 / 3, 2 / 3])
        tier = np.where(fv <= c1, 0, np.where(fv <= c2, 1, 2))
        L.append('  removed by coin volume tier (vol24 terciles of the control book, low / mid / high): removed ' + ' / '.join(str(int((gone & (tier == i)).sum())) for i in range(3))
                 + ', of the control ' + ' / '.join(str(int((tier == i).sum())) for i in range(3)))
    mA = keep['mA']
    ixf = np.nonzero(keep['fok'])[0]
    cost = np.asarray(mA['fund_cost'])[ixf][t]
    Rn = ctl['sim']['R'][t]
    Rg = np.asarray(mA['R_nofund'])[ixf][t]
    if gone.any() and (~gone).any():
        L.append(f"  funding cost of the removed trades vs the kept ones (R per trade, positive = a cost): removed {cost[gone].mean():+.4f} vs kept {cost[~gone].mean():+.4f}; mean net R removed {Rn[gone].mean():+.4f} vs kept {Rn[~gone].mean():+.4f}; "
                 f"mean gross R removed {Rg[gone].mean():+.4f} vs kept {Rg[~gone].mean():+.4f}")
        if Rg[gone].mean() >= Rg[~gone].mean():
            L.append('  NOTE: the removed trades are NOT worse before funding: any net gain of this rule comes from avoiding funding, which is NOT a signal')
    L.append(f"  share of the feature values taken from a later (1000x) contract: {100 * keep.get('alt_share', 0):.1f} %")
    span_h = hi - lo
    pl = []
    for a in ('base', 'stress'):
        d = mean_diff(seg(keep['plain'][n][a], lo, hi), seg(keep['ctl'][a][0], lo, hi))
        pl.append(f"{a} net diff {'n/a' if d is None else format(d, '+.4f')}")
    L.append('  plain-contract-only sensitivity (window 0 / seed 7, features from the plain contract only): ' + ', '.join(pl))
    mi = []
    for a in ('base', 'stress'):
        b = S0.paired_block_boot(seg(keep['mirror'][n][a], lo, hi), seg(keep['ctl'][a][0], lo, hi), span_h, n=BOOT_N, seed=BOOT_SEED)
        mi.append(f"{a} diff {b['diff']} (t {b['t']})")
    L.append('  MIRROR (keep only the crowded side; REPORT ONLY, no verdict, not in Holm): ' + ', '.join(mi))
    if ex6 is None:
        L.append('  without the last 6 months: segment shorter than the floor, not printed')
    else:
        b, g = ex6['boot']['base'], ex6['gboot']['base']
        bs, gs = ex6['boot']['stress'], ex6['gboot']['stress']
        L.append(f"  WITHOUT THE LAST 6 MONTHS (segment to {time.strftime('%Y-%m-%d', time.gmtime((int(grid0_ms) + seginfo['ex6_hi'] * HOUR_MS) / 1000))}): net diff base {b['diff']} (t {b['t']}), stress {bs['diff']} (t {bs['t']}); "
                 f"gross diff base {g['diff']}, stress {gs['diff']}; changed {ex6['changed']}; verdict {ex6['verdict']}")
    return L
