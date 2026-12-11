"""Seed committee and held-out threshold (report only, research/PREREG_DRAFT_COMMITTEE_CALIB.md, frozen 2026-12-11). C1 (enter only when 3 seeds are each at or above their own
threshold) is the one arm with verdicts; C2 (mean score against mean threshold) and T (calib30: threshold from a purged slice the model did not train on) are report only.
No bot module imports this file.

No look-ahead: every arm is built from the walk-forward's own per-row predictions and per-fold thresholds (each model is fitted on the purged past of its fold); nothing is refitted
or fitted on test rows here."""
import time

import numpy as np

PREREG_FROZEN = '2026-12-11'
GROUPS = ((7, 11, 13), (17, 19, 23), (29, 31, 37))      # the first seed of a group names it; group (7, 11, 13) is primary
T_SEEDS = (7, 11, 13)
CALIB_DAYS = 30
MIN_CHANGED = 40
ALPHA = 0.025
ARMS = (('C1', 'C1 COMMITTEE, ALL 3 AGREE'), ('C2', 'C2 COMMITTEE, MEAN (report only)'), ('T', 'T HELD-OUT THRESHOLD, calib30 (report only)'))
HOUR_MS = 3_600_000


class CommitteeStop(RuntimeError):
    pass


def _mean(a):
    """Row mean of the models' values, exact when they are all the same (a0 + mean(a - a0))."""
    a = np.asarray(a, np.float64)
    return a[0] + (a - a[0]).sum(axis=0) / len(a)


def test_rows(folds, hidx):
    """The walk-forward's test rows in the order it emits them: fold by fold, rows ascending."""
    return np.concatenate([np.nonzero((hidx >= lo) & (hidx < hi))[0] for lo, hi in folds])


def committee_signals(D, rows, keeps, kind):
    """The signal table (the walk-forward's own columns) of a committee over the test rows `rows`. keeps = one dict(pL, pS, thrL, thrS) per model (full D rows).
    kind 'all' (C1): a side qualifies when EVERY model has p >= its own thr. kind 'mean' (C2): mean(p) >= mean(thr). Ranking score = mean(p - thr). Both sides: the control's own
    rule (wf_futures.pick_signals: the larger relative margin, long on a tie), applied to the committee's mean margin and mean threshold."""
    ok, e, m = {}, {}, {}
    for s in ('L', 'S'):
        p = np.array([k['p' + s][rows] for k in keeps])
        thr = np.array([k['thr' + s][rows] for k in keeps])
        if not (np.isfinite(p).all() and np.isfinite(thr).all()):
            raise CommitteeStop('a model has no prediction on a test row')
        e[s] = _mean(p - thr)
        mt = _mean(thr)
        if kind == 'all':
            ok[s] = (p >= thr).all(axis=0)
        elif kind == 'mean':
            ok[s] = _mean(p) >= mt
        else:
            raise ValueError(kind)
        m[s] = e[s] / np.maximum(np.abs(mt), 1e-9)
    side = np.zeros(len(rows), np.int64)
    side[ok['L'] & ~(ok['S'] & (m['S'] > m['L']))] = 1
    side[ok['S'] & ~(ok['L'] & (m['L'] >= m['S']))] = -1
    sel = side != 0
    ix, sd = rows[sel], side[sel]
    pick = lambda a, b: np.where(sd == 1, a, b)
    return dict(h=D['hidx'][ix], cid=D['cid'][ix], side=sd, R=pick(D['RL'][ix], D['RS'][ix]).astype(np.float64), hold=pick(D['HL'][ix], D['HS'][ix]).astype(np.int64),
                vol=D['V'][ix].astype(np.float64), score=pick(m['L'][sel], m['S'][sel]), score_abs=pick(e['L'][sel], e['S'][sel]))


def signal_keys(tr):
    return set(zip(tr['cid'].tolist(), tr['side'].tolist(), tr['h'].tolist()))


def identity_check(D, rows, keep, tr):
    """A committee made of the same model three times takes exactly the control's signals with the control's scores (both rules), else STOP."""
    want = {k: v for k, v in zip(zip(tr['cid'].tolist(), tr['side'].tolist(), tr['h'].tolist()), tr['score_abs'].tolist())}
    for kind in ('all', 'mean'):
        c = committee_signals(D, rows, [keep] * 3, kind)
        got = {k: v for k, v in zip(zip(c['cid'].tolist(), c['side'].tolist(), c['h'].tolist()), c['score_abs'].tolist())}
        if got.keys() != want.keys():
            raise CommitteeStop(f'identity failed ({kind}): {len(got.keys() ^ want.keys())} signals differ from the control')
        if any(abs(got[k] - want[k]) > 1e-12 for k in want):
            raise CommitteeStop(f'identity failed ({kind}): the ranking scores differ from the control')


def purge_check(D, folds, lo_h, info, stride, calib_days=CALIB_DAYS):
    """T: per fold, every training label window (48 h) ends before the calibration slice and the slice ends before the test fold; the row counts are the ones the walk-forward
    trained and calibrated on. Else STOP."""
    import universe as U
    import wf_futures as W
    calib_h = int(calib_days * 24)
    h = np.asarray(D['hidx'], np.int64)
    for i in info:
        t_lo, t_hi = i['test']
        tr = np.nonzero((h >= lo_h) & U.calib_train_mask(h, t_lo, calib_h))[0]
        tr = tr[W.per_coin_stride(D['cid'][tr], stride)]
        ca = np.nonzero(U.calib_slice_mask(h, t_lo, calib_h))[0]
        if not len(tr) or not len(ca) or int(h[tr].max()) + U.LABEL_FWD_BARS >= t_lo - calib_h or int(h[ca].max()) >= t_lo or int(h[ca].min()) < t_lo - calib_h \
                or len(tr) != i['train_rows'] or len(ca) != i['calib_rows'] or i['thr_policy'] != 'calib30':
            raise CommitteeStop(f"T purge check failed on the fold starting at hour {t_lo}")


def thr_by_fold(folds, hidx, keep):
    out = []
    for lo, hi in folds:
        i = np.nonzero((hidx >= lo) & (hidx < hi))[0]
        out.append(None if not len(i) else (float(keep['thrL'][i[0]]), float(keep['thrS'][i[0]])))
    return out


def signal_rates(D, rows, tr, tier_usd, month_of_row):
    """{month: (long signals, short signals)} over the tier test rows, plus {month: tier test rows}."""
    tier = np.asarray(D['V'])[rows] >= tier_usd
    months = month_of_row[rows[tier]]
    base = {str(m): int(n) for m, n in zip(*np.unique(months, return_counts=True))}
    key = {(int(c), int(h)): str(m) for c, h, m in zip(D['cid'][rows[tier]], D['hidx'][rows[tier]], months)}
    out = {m: [0, 0] for m in base}
    for c, h, s in zip(tr['cid'].tolist(), tr['h'].tolist(), tr['side'].tolist()):
        m = key.get((c, h))
        if m is not None:
            out[m][0 if s == 1 else 1] += 1
    return out, base


def lean(book):
    """Keeps the price paths of the TAKEN trades only (all the statistics read): a path per candidate signal of every retained book would not fit in memory."""
    keep = set(np.asarray(book['tk']).tolist())
    book['sim']['path'] = [p if i in keep else None for i, p in enumerate(book['sim']['path'])]
    return book


def rr_verdict(base_ok, stress_ok, boot_base):
    """RISK REDUCTION: PASS needs base and stress; WORSE when diff <= -0.02 R with t <= -2 (base)."""
    import pseries_research as PS
    if all(base_ok.values()) and all(stress_ok.values()):
        return 'PASS'
    if all(base_ok.values()):
        return 'FRAGILE (passes unstressed, fails under the stress): NOT a pass'
    d, t = boot_base['diff'], boot_base['t']
    return 'WORSE' if d is not None and t is not None and d <= PS.WORSE_DIFF and t <= -2 else 'NO EVIDENCE'


def run_study(D, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, wf_cal, halves, fut, n_windows, step_h, log=print, groups=None, t_seeds=None):
    """wf_ctl / wf_cal(shift_h, seed, keep, None) -> (signal table, folds[, info]): S0's walk-forward with train_q95 / calib30 thresholds. Returns (lines, res)."""
    import exit_research as XR
    import pseries_research as PS
    import s0l_research as S0
    import s1rm1_research as S1
    import selpace as SP
    import train_futures as T
    t_start = time.time()
    groups, t_seeds = groups or GROUPS, t_seeds or T_SEEDS
    coins, hidx = D['coins'], np.asarray(D['hidx'], np.int64)
    halves = list(halves)
    span_h = int(folds[-1][1] - folds[0][0])
    month_of_row = (int(grid0_ms) + hidx * HOUR_MS).astype('datetime64[ms]').astype('datetime64[M]')
    primary = groups[0]
    keys = dict(C1=[g[0] for g in groups], C2=[g[0] for g in groups], T=list(t_seeds))
    p0 = primary[0]
    win = {a: {s: [] for s in keys[a]} for a, _t in ARMS}             # per window: arm - control mean R, per stress arm
    ddw = {a: {s: [] for s in keys[a]} for a, _t in ARMS}             # per window: MTM maxDD change, points
    vs_mean = {'base': [], 'stress': []}                             # C1 (primary group) - the mean of the primary group's three controls
    keep_books, rates, thrs, kept_share = {}, {}, {}, {}

    def books_of(tr):
        out = {}
        for a, s in (('base', 0.0), ('stress', stress)):
            sA, mA = PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s)
            sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
            out[a] = lean(PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs']))
        if not np.array_equal(out['stress']['tk'], out['base']['tk']):
            raise CommitteeStop('the stressed book took a different set of trades than the unstressed one')
        return out

    def walk(k, seed, wf):
        keep = {x: np.full(len(hidx), np.nan) for x in ('pL', 'pS', 'thrL', 'thrS')}
        out = wf(k * step_h, None if seed == p0 else seed, keep, None)
        return out, keep

    def compare(arm, seed, k, books, ctl):
        d, dd = {}, {}
        for a in ('base', 'stress'):
            ra, rc = books[a]['sim']['R'][books[a]['tk']], ctl[a]['sim']['R'][ctl[a]['tk']]
            d[a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
            sa, sc = S1.book_stats(books[a], grid0_ms, span_h, halves), S1.book_stats(ctl[a], grid0_ms, span_h, halves)
            dd[a] = None if sa is None or sc is None else float(sa['cells'][S1.CELL]['maxdd_mtm_pct'] - sc['cells'][S1.CELL]['maxdd_mtm_pct'])
        win[arm][seed].append(d)
        ddw[arm][seed].append(dd)

    for k in range(n_windows):
        t0 = time.time()
        for gi, group in enumerate(groups):
            head = group[0]
            keeps, ctls, rows = [], {}, None
            for seed in group:
                (tr, f), keep = walk(k, seed, wf_ctl)
                rows = test_rows(f, hidx)
                identity_check(D, rows, keep, tr)
                keeps.append(keep)
                if seed == head or gi == 0:                    # controls: every primary seed (T's replicates, C1 vs their mean) and the other groups' first seed
                    ctls[seed] = (books_of(tr), tr)
            ctl, ctl_tr = ctls[head]
            arm_books = {}
            for arm, kind in (('C1', 'all'), ('C2', 'mean')):
                ctr = committee_signals(D, rows, keeps, kind)
                arm_books[arm] = books_of(ctr)
                compare(arm, head, k, arm_books[arm], ctl)
                if k == 0 and gi == 0:
                    rates[arm] = signal_rates(D, rows, ctr, tier_usd, month_of_row)[0]
                    tier = lambda t: signal_keys({x: np.asarray(t[x])[np.asarray(t['vol']) >= tier_usd] for x in ('cid', 'side', 'h')})
                    kept_share[arm] = len(tier(ctr) & tier(ctl_tr)) / max(len(tier(ctl_tr)), 1)
            if gi == 0:
                for a in ('base', 'stress'):
                    m3 = [float(c[0][a]['sim']['R'][c[0][a]['tk']].mean()) for c in ctls.values()]
                    vs_mean[a].append(float(arm_books['C1'][a]['sim']['R'][arm_books['C1'][a]['tk']].mean() - np.mean(m3)) if len(arm_books['C1'][a]['tk']) else None)
                if k == 0:
                    keep_books = dict(control=ctl, C1=arm_books['C1'], C2=arm_books['C2'])
                    rates['control'], rates['rows'] = signal_rates(D, rows, ctl_tr, tier_usd, month_of_row)
                    thrs['control'] = thr_by_fold(f, hidx, keeps[0])
                for seed in t_seeds:                           # T: the same windows, calib30 walk-forwards, against the control of the same seed
                    (ttr, tf, info), tkeep = walk(k, seed, wf_cal)
                    if len(info) != len(tf):
                        raise CommitteeStop(f'T: {len(tf) - len(info)} fold(s) were skipped (empty training or calibration rows)')
                    purge_check(D, tf, wf_cal.lo_h + k * step_h, info, T.STRIDE)
                    books = books_of(ttr)
                    compare('T', seed, k, books, ctls[seed][0])
                    if k == 0 and seed == p0:
                        keep_books['T'] = books
                        rates['T'] = signal_rates(D, test_rows(tf, hidx), ttr, tier_usd, month_of_row)[0]
                        thrs['T'] = thr_by_fold(tf, hidx, tkeep)
            del keeps, ctls, arm_books
        log(f"  COMMITTEE window {k + 1}/{n_windows}: " + ' | '.join(f"{a} diff base {win[a][p0][-1]['base']}" for a, _t in ARMS) + f' | {time.time() - t0:.0f} s')

    seeds_text = ', '.join(f'({", ".join(map(str, g))})' for g in groups)
    L = [f'SEED COMMITTEE AND HELD-OUT THRESHOLD (report only; PREREG_DRAFT_COMMITTEE_CALIB, frozen {PREREG_FROZEN}): control F0x (PIT + exclusion), {n_windows} windows, committees {seeds_text}, '
         f'T seeds {", ".join(map(str, t_seeds))}, stress {stress:g} R; verdicts for C1 only; identity check passed in every window, T purge check passed on every fold']
    res = dict(arms={}, verdict=None, verdict_rr=None)
    f3 = lambda x, s='+.3f': 'n/a' if x is None else format(x, s)
    for arm, title in ARMS:
        head7 = keys[arm][0]
        verdicts = arm == 'C1'
        books = keep_books[arm]
        ctl = keep_books['control']
        boot = {a: S0.paired_block_boot(books[a], ctl[a], span_h, seed=S1.BOOT_SEED, with_p_le0=True) for a in ('base', 'stress')}
        changed = len(SP.keys_of(ctl['base']) - SP.keys_of(books['base']))
        ps = [boot[a].get('p_le0') for a in ('base', 'stress')]
        p = 1.0 if changed < MIN_CHANGED or any(x is None for x in ps) else max(ps)
        prr = [SP.maxdd_p(books[a], ctl[a], span_h) for a in ('base', 'stress')]
        pr = 1.0 if changed < MIN_CHANGED or any(x is None for x in prr) else max(prr)
        res['arms'][arm] = dict(boot=boot, changed=changed, p=p, p_rr=pr, windows={str(s): win[arm][s] for s in keys[arm]})
        L.append(f'  == {title} ==')
        ci, cr, have = {}, {}, True
        for a in ('base', 'stress'):
            sa, sc = S1.book_stats(books[a], grid0_ms, span_h, halves), S1.book_stats(ctl[a], grid0_ms, span_h, halves)
            if sa is None or sc is None:
                have = False
                break
            b = boot[a]
            ca, cc = sa['cells'][S1.CELL], sc['cells'][S1.CELL]
            L.append(f"  {a}: arm mean R {sa['mean_R']:+.4f} (n {sa['n']}, lb95 {sa['lb95']:+.4f}) vs control {sc['mean_R']:+.4f} (n {sc['n']}, lb95 {sc['lb95']:+.4f}); paired diff {b['diff']} "
                     f"(SE {b['se']}, t {b['t']}, lb95 {b['lo95']}, hi95 {b['hi95']}, p(diff<=0) {b.get('p_le0')})")
            L.append(f"    at the gate's risk: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %, return / maxDD "
                     f"{ca['return_pct'] / max(abs(ca['maxdd_mtm_pct']), 1e-9):.2f} vs {cc['return_pct'] / max(abs(cc['maxdd_mtm_pct']), 1e-9):.2f}; trades/month {sa['trades_per_month']} vs {sc['trades_per_month']}")
            L.append('    mean R by half-year, arm / control: ' + ' '.join(f"{h} {f3(sa['by_half'].get(h))}/{f3(sc['by_half'].get(h))}" for h in halves))
            L.append(f"    long n / mean R: arm {sa['long']['n']} / {sa['long']['mean_R']}, control {sc['long']['n']} / {sc['long']['mean_R']}; short: arm {sa['short']['n']} / {sa['short']['mean_R']}, "
                     f"control {sc['short']['n']} / {sc['short']['mean_R']}")
            if not verdicts:
                continue
            mean7 = [x[a] for x in win[arm][head7]]
            crit, _x = PS.crit_imp(sa, sc, b, 1.0, halves, [None if d is None else round(d, 4) for d in mean7])
            for key in [x for x in crit if x.startswith('ii ') or x.startswith('vi return')]:        # replaced / not in the frozen list
                del crit[key]
            crit['ii lb95 of the paired difference > 0 and p < 0.025 (one test)'] = b['lo95'] is not None and b['lo95'] > 0 and p < ALPHA
            means = {s: (float(np.mean([x[a] for x in win[arm][s] if x[a] is not None])) if any(x[a] is not None for x in win[arm][s]) else None) for s in keys[arm]}
            crit["both seed replicates: the 8-window mean difference has seed 7's sign"] = all(v is not None for v in means.values()) and len({float(np.sign(v)) for v in means.values()}) == 1
            ci[a] = crit
            seed_dd = {}
            for s in keys[arm]:
                v = [x[a] for x in ddw[arm][s] if x[a] is not None]
                seed_dd[s] = float(np.mean(v)) if v else None
            rr = SP.rr_criteria(sa, sc, b, pr < ALPHA, [x[a] for x in ddw[arm][head7]], seed_dd)
            rr['both seed replicates keep the sign of the maxDD change'] = rr.pop("seeds 11 / 13 keep seed 7's sign on the maxDD change")
            rr['p < 0.025 on the maxDD bootstrap (one test)'] = rr.pop('Holm over the three arms (maxDD bootstrap)')
            cr[a] = rr
            L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit.items()))
            L.append('    RISK-REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in rr.items()))
        kc, ka = SP.keys_of(ctl['base']), SP.keys_of(books['base'])
        L.append(f'  trades changed (window 0): control trades not taken {len(kc - ka)}, new trades {len(ka - kc)}; p(diff) {p:.4f}, p(maxDD) {pr:.4f}'
                 + (f'; control signals kept {kept_share[arm] * 100:.1f} % (tier rows)' if arm in kept_share else ''))
        for s in keys[arm]:
            L.append(f"  seed {s} per window (arm - control mean R, base): " + ' '.join(f3(x['base'], '+.4f') for x in win[arm][s]))
            L.append(f"  seed {s} per window (MTM maxDD change, points, positive = better; base): " + ' '.join(f3(x['base'], '+.1f') for x in ddw[arm][s]))
        L.append(f"  per window seed {head7} (stress): " + ' '.join(f3(x['stress'], '+.4f') for x in win[arm][head7]))
        if not verdicts:
            continue
        if not have:
            res['verdict'] = res['verdict_rr'] = 'NO TRADE'
        elif changed < MIN_CHANGED:
            res['verdict'] = res['verdict_rr'] = 'UNDERPOWERED (no verdict)'
        else:
            v = PS.verdict('imp', ci['base'], ci['stress'], boot['base'])
            res['verdict'] = 'PASS' if v.startswith('PASS') else v.split(' (')[0]
            res['verdict_rr'] = rr_verdict(cr['base'], cr['stress'], boot['base'])
        L.append(f"C1 VERDICT: IMPROVEMENT {res['verdict']}")
        L.append(f"C1 VERDICT: RISK REDUCTION {res['verdict_rr']}")
    L.append(f"  C1 minus the mean of the controls {', '.join(map(str, primary))}, per window (base): " + ' '.join(f3(x, '+.4f') for x in vs_mean['base']))
    L.append(f"  C1 minus the mean of the controls, per window (stress): " + ' '.join(f3(x, '+.4f') for x in vs_mean['stress']))
    L.append('  == threshold per fold (window 0, long / short) ==')
    for name in ('control', 'T'):
        L.append(f'  {name} seed {p0}: ' + ' '.join('n/a' if x is None else f'{x[0]:.3f}/{x[1]:.3f}' for x in thrs[name]))
    L.append(f'  == signal rate per month, long % / short % of the tier test rows (vol24 >= {tier_usd / 1e6:g} M$; window 0; last test hour {np.datetime_as_string(np.datetime64(int(grid0_ms) + (int(folds[-1][1]) - 1) * HOUR_MS, "ms"), unit="h")} UTC: later days of the pinned window are in no test fold) ==')
    for m in sorted(rates['rows']):
        n = rates['rows'][m]
        L.append(f"  {m} (rows {n}): " + ' | '.join(
            f"{name} {100 * rates[name].get(m, [0, 0])[0] / n:.2f}/{100 * rates[name].get(m, [0, 0])[1] / n:.2f}" for name in ('control', 'C1', 'C2', 'T')))
    res['rates'] = rates
    res['seconds'] = int(time.time() - t_start)
    return L, res
