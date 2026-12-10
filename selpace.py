"""Factor-aware selection study (report only, research/PREREG_DRAFT_SELECTION.md): three ways to CHOOSE entries from the control's own candidate signals - pacing 1 per 3 h,
pacing 2 per 6 h, correlation-adjusted ranking - against F0x. Nothing is refitted per arm; no bot module imports this file.

No look-ahead: every decision at signal hour h reads the arm's own earlier / same-hour openings and, for the correlation, hourly returns up to and including the candle of hour h
(closed when the signal exists; the entry is the next bar)."""
import time

import numpy as np

CORR_WINDOW_H = 720
CORR_MIN_N = 168
ALPHA = 0.025                          # one-sided family level of the Holm step over the three arms
PREREG_FROZEN = '2026-12-10'           # the freeze date of research/PREREG_DRAFT_SELECTION.md; the stage does not run without it
MIN_CHANGED = 40                       # fewer control trades changed in window 0 / seed 7: underpowered, no verdict
NO_LIMIT = 10 ** 9
RR_DD_PTS, RR_MIN_DIFF, RR_LB, RR_TPM_DROP, RR_WIN_NEED = 2.0, -0.01, -0.03, 0.30, 6
ARMS = (('pace1x3', 'P1 PACING: max 1 new same-side entry per 3 h', dict(kind='pace', max_new=1, window_h=3)),
        ('pace2x6', 'P2 PACING: max 2 new same-side entries per 6 h', dict(kind='pace', max_new=2, window_h=6)),
        ('corr', 'P3 CORRELATION-ADJUSTED RANKING', dict(kind='corr')))


class SelStop(RuntimeError):
    pass


def pace_portfolio(h, cid, hold, score, side, max_new, window_h, cap=5):
    """exit_research.portfolio (signal hour ascending, score descending, coin id; one position per coin; cap concurrent) plus pacing: a signal is not opened when `max_new` trades of
    its side were already opened with signal hour in (h - window_h, h]. Returns (taken mask, skipped-by-pacing mask)."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    skipped = np.zeros(len(h), bool)
    open_pos = []                                       # [(last_bar, cid)]
    opened = {}                                         # side -> signal hours of the arm's own openings
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        s = int(side[i])
        recent = [x for x in opened.get(s, []) if x > h[i] - window_h]
        if len(recent) >= max_new:
            skipped[i] = True
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i])))
        opened[s] = recent + [int(h[i])]
    return taken, skipped


class Rho:
    """Pairwise correlation of hourly log returns over the `window` hours ending with the signal hour's candle. r = (coins x hours), NaN where a bar is missing."""

    def __init__(self, r, window=CORR_WINDOW_H, min_n=CORR_MIN_N):
        self.r, self.window, self.min_n = r, window, min_n
        self.cache, self.asked, self.missing = {}, 0, 0

    def pair(self, i, j, h):
        key = (min(i, j), max(i, j), h)
        if key not in self.cache:
            lo = max(0, h + 1 - self.window)
            a, b = self.r[i, lo:h + 1].astype(np.float64), self.r[j, lo:h + 1].astype(np.float64)
            ok = np.isfinite(a) & np.isfinite(b)
            v = None
            if ok.sum() >= self.min_n:
                a, b = a[ok] - a[ok].mean(), b[ok] - b[ok].mean()
                d = float(np.sqrt((a * a).sum() * (b * b).sum()))
                v = float((a * b).sum() / d) if d > 0 else None
            self.cache[key] = v
        return self.cache[key]

    def mean(self, c, others, h):
        """Mean correlation of coin c with the coins `others` (pairs without enough data left out); no pair left: 0."""
        if not others:
            return 0.0
        self.asked += 1
        v = [x for x in (self.pair(c, o, h) for o in others) if x is not None]
        if not v:
            self.missing += 1
            return 0.0
        return float(np.mean(v))


def corr_portfolio(h, cid, hold, score, side, rho, cap=5):
    """The same portfolio, but inside one signal hour the next trade is the eligible candidate with the largest score / (1 + max(0, rho)), rho = rho(candidate coin, coins of the open
    SAME-side positions, h) including those opened earlier in this hour; ties: smaller coin id. Never skips for correlation. Scores must not be negative (0 = a prediction tied with its threshold). Returns the taken mask."""
    if len(h) and not (score >= 0).all():
        raise SelStop('corr_portfolio: scores must not be negative (signal margins)')
    taken = np.zeros(len(h), bool)
    order = np.lexsort((cid, -score, h))
    open_pos = []                                       # [(last_bar, cid, side)]
    k = 0
    while k < len(order):
        j = k
        hr = h[order[k]]
        while j < len(order) and h[order[j]] == hr:
            j += 1
        open_pos = [p for p in open_pos if p[0] >= hr + 1]
        pool = list(order[k:j])
        while pool and len(open_pos) < cap:
            busy = {p[1] for p in open_pos}
            pool = [i for i in pool if int(cid[i]) not in busy]
            if not pool:
                break
            best, best_key = None, None
            for i in pool:
                same = [p[1] for p in open_pos if p[2] == int(side[i])]
                key = (score[i] / (1.0 + max(0.0, rho(int(cid[i]), same, int(hr)))), -int(cid[i]))
                if best_key is None or key > best_key:
                    best, best_key = i, key
            taken[best] = True
            open_pos.append((int(h[best] + hold[best]), int(cid[best]), int(side[best])))
            pool.remove(best)
        k = j
    return taken


def arm_book(sig, sim, mask, arm, rho, cap=5):
    """The control's candidates (same mask and score) walked by an arm's rule: (book dict(sig, sim, tk), number of candidates skipped by pacing)."""
    ix = np.nonzero(mask)[0]
    s = {k: np.asarray(v)[ix] for k, v in sig.items()}
    s['score'] = np.asarray(sig['score_abs'], dtype=np.float64)[ix]
    m = dict(R=sim['R'][ix], hold=sim['hold'][ix], path=[sim['path'][i] for i in ix])
    ok = np.nonzero(np.isfinite(m['R']))[0]
    a = (s['h'][ok], s['cid'][ok], m['hold'][ok], s['score'][ok], s['side'][ok])
    skipped = 0
    if arm['kind'] == 'pace':
        tk, sk = pace_portfolio(*a, arm['max_new'], arm['window_h'], cap=cap)
        skipped = int(sk.sum())
    else:
        tk = corr_portfolio(*a, rho, cap=cap)
    return dict(sig=s, sim=m, tk=ok[tk]), skipped


def keys_of(b):
    tk = b['tk']
    return set(zip(b['sig']['cid'][tk].tolist(), b['sig']['side'][tk].tolist(), b['sig']['h'][tk].tolist()))


def identity_check(c, cap):
    """R-0a: with no limit, and with no correlation, the arm code takes exactly the control's trades."""
    for a in ('base', 'stress'):
        sA, mA = c['sims'][a]
        want = keys_of(c['books'][a])
        for arm, rho in ((dict(kind='pace', max_new=NO_LIMIT, window_h=1), None), (dict(kind='corr'), lambda _c, _o, _h: 0.0)):
            b, _n = arm_book(sA, mA, np.asarray(sA['fok'], bool), arm, rho, cap=cap)
            if keys_of(b) != want:
                raise SelStop(f"R-0a identity failed ({arm['kind']}, {a}): {len(keys_of(b) ^ want)} trades differ from the control")


def rr_criteria(sa, sc, boot, holm_ok, windows, seed_means):
    """RISK REDUCTION for ONE stress arm. windows = seed 7's per-window MTM maxDD changes (arm - control, points; positive = better); seed_means = {seed: their 8-window mean},
    seed 7 first. sa / sc = s1rm1 book_stats of the arm and the control."""
    import s1rm1_research as S1
    ca, cc = sa['cells'][S1.CELL], sc['cells'][S1.CELL]
    ratio = lambda c: c['return_pct'] / max(abs(c['maxdd_mtm_pct']), 1e-9)
    means = list(seed_means.values())
    return {'MTM maxDD at 0.35 % better by >= 2 points': round(ca['maxdd_mtm_pct'] - cc['maxdd_mtm_pct'], 2) >= RR_DD_PTS,
            'mean-R paired diff >= -0.01 R': boot['diff'] is not None and boot['diff'] >= RR_MIN_DIFF,
            'lb95 of the paired diff > -0.03 R': boot['lo95'] is not None and boot['lo95'] > RR_LB,
            'return / maxDD better': ratio(ca) > ratio(cc),
            'trades/month not reduced by > 30 %': sa['trades_per_month'] >= (1 - RR_TPM_DROP) * sc['trades_per_month'],
            'maxDD better in >= 6 of 8 windows (seed 7)': sum(1 for d in windows if d is not None and d > 0) >= RR_WIN_NEED,
            "seeds 11 / 13 keep seed 7's sign on the maxDD change": all(v is not None for v in means) and len({float(np.sign(v)) for v in means}) == 1,
            'Holm over the three arms (maxDD bootstrap)': bool(holm_ok)}


def maxdd_p(bA, bC, span_h):
    """One-sided bootstrap p of the maxDD change: share of 2000 paired 7-day-block resamples in which the arm's drawdown is NOT smaller than the control's."""
    import s1rm1_research as S1
    book = lambda b: dict(h=b['sig']['h'][b['tk']], hold=b['sim']['hold'][b['tk']], R=b['sim']['R'][b['tk']], w=None)
    if not len(bA['tk']) or not len(bC['tk']):
        return None
    dd, rt = S1.boot_equity(book(bA), book(bC), span_h)
    return float(S1.boot_summary(dd, rt)['p_dd'])


def run_study(D, ctx, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, halves, fut, n_windows, step_h, seeds, log=print):
    """The three arms against one control. Returns (lines, res)."""
    import brain as BR
    import exit_research as XR
    import pseries_research as PS
    import s0l_research as S0
    import s1rm1_research as S1
    t_start = time.time()
    span_h = int(folds[-1][1] - folds[0][0])
    halves = list(halves)
    rho = Rho(ctx['r'])
    names = [n for n, _t, _p in ARMS]
    win = {n: {sd: [] for sd in seeds} for n in names}
    keep, skips = {}, {}
    ddw = {n: {sd: [] for sd in seeds} for n in names}                       # per window: MTM maxDD change vs the control, points, per stress arm
    for sd in seeds:
        for k in range(n_windows):
            t0 = time.time()
            c = BR.build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_ctl, fut, step_h)
            identity_check(c, S0.CAP)
            books = {}
            for name, _title, prm in ARMS:
                books[name] = {}
                for a in ('base', 'stress'):
                    sA, mA = c['sims'][a]
                    books[name][a], n_sk = arm_book(sA, mA, np.asarray(sA['fok'], bool), prm, rho.mean, cap=S0.CAP)
                    if k == 0 and sd == seeds[0] and a == 'base':
                        skips[name] = n_sk
                if keys_of(books[name]['base']) != keys_of(books[name]['stress']):
                    raise SelStop(f'{name}: the stressed arm took a different set of trades than the unstressed one')
                d = {}
                for a in ('base', 'stress'):
                    ra = books[name][a]['sim']['R'][books[name][a]['tk']]
                    rc = c['books'][a]['sim']['R'][c['books'][a]['tk']]
                    d[a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
                win[name][sd].append(d)
                dd = {}
                for a in ('base', 'stress'):
                    sa = S1.book_stats(books[name][a], grid0_ms, span_h, halves)
                    sc = S1.book_stats(c['books'][a], grid0_ms, span_h, halves)
                    dd[a] = None if sa is None or sc is None else float(sa['cells'][S1.CELL]['maxdd_mtm_pct'] - sc['cells'][S1.CELL]['maxdd_mtm_pct'])
                ddw[name][sd].append(dd)
            if k == 0 and sd == seeds[0]:
                keep = dict(books, control=c['books'])
            del c
            rho.cache.clear()
            log(f"  SELECT seed {sd} window {k + 1}/{n_windows}: " + ' | '.join(f"{n} diff base {win[n][sd][-1]['base']}" for n in names) + f' | {time.time() - t0:.0f} s')
    boots, pone, changed = {}, {}, {}
    for name in names:
        boots[name] = {a: S0.paired_block_boot(keep[name][a], keep['control'][a], span_h, seed=S1.BOOT_SEED, with_p_le0=True) for a in ('base', 'stress')}
        ps = [boots[name][a].get('p_le0') for a in ('base', 'stress')]
        changed[name] = len(keys_of(keep['control']['base']) - keys_of(keep[name]['base']))
        pone[name] = 1.0 if changed[name] < MIN_CHANGED or any(p is None for p in ps) else max(ps)
    adj, rej = XR.holm([pone[n] for n in names], alpha=ALPHA)
    holm = {n: (adj[i], rej[i]) for i, n in enumerate(names)}
    prr = {}
    for name in names:
        ps = [maxdd_p(keep[name][a], keep['control'][a], span_h) for a in ('base', 'stress')]
        prr[name] = 1.0 if changed[name] < MIN_CHANGED or any(p is None for p in ps) else max(ps)
    adj_r, rej_r = XR.holm([prr[n] for n in names], alpha=ALPHA)
    holm_rr = {n: (adj_r[i], rej_r[i]) for i, n in enumerate(names)}
    L = [f'FACTOR-AWARE SELECTION (report only; PREREG_DRAFT_SELECTION, frozen {PREREG_FROZEN}): one control, F0x (PIT + exclusion), {n_windows} windows x seeds {", ".join(map(str, seeds))}, stress {stress:g} R; '
         f'full walk-forward span of window 0 / seed {seeds[0]} for the paired gate; Holm over {len(names)} arms at {ALPHA} one-sided; R-0a identity passed in every window',
         f'  correlation lookups with an open same-side position: {rho.asked} calls (all windows, seeds, stress arms), of them with no usable pair: {rho.missing}']
    res = dict(holm={n: dict(p=pone[n], p_adj=holm[n][0], reject=bool(holm[n][1])) for n in names}, boot=boots, changed=changed, skipped=skips,
               windows={n: {str(sd): win[n][sd] for sd in seeds} for n in names}, verdict={}, verdict_rr={},
               holm_rr={n: dict(p=prr[n], p_adj=holm_rr[n][0], reject=bool(holm_rr[n][1])) for n in names})
    for name, title, _prm in ARMS:
        L.append(f'  == {title} ==')
        mean7 = {a: [x[a] for x in win[name][seeds[0]]] for a in ('base', 'stress')}
        cons = {}
        for sd in seeds:
            v = [x['base'] for x in win[name][sd] if x['base'] is not None]
            cons[sd] = float(np.mean(v)) if v else None
        seed_ok = cons[seeds[0]] is not None and all(cons.get(x) is not None and np.sign(cons[x]) == np.sign(cons[seeds[0]]) for x in seeds[1:])
        ci, cr, ok_books = {}, {}, True
        for a in ('base', 'stress'):
            sa = S1.book_stats(keep[name][a], grid0_ms, span_h, halves)
            sc = S1.book_stats(keep['control'][a], grid0_ms, span_h, halves)
            if sa is None or sc is None:
                ok_books = False
                break
            b = boots[name][a]
            crit, _x = PS.crit_imp(sa, sc, b, 1.0, halves, [None if d is None else round(d, 4) for d in mean7[a]])
            for key in [k for k in crit if k.startswith('ii ') or k.startswith('vi return')]:        # replaced / not in the frozen list
                del crit[key]
            crit['ii lb95 of the paired difference > 0 and Holm over the three arms'] = b['lo95'] is not None and b['lo95'] > 0 and bool(holm[name][1])
            crit[f"seeds {' / '.join(map(str, seeds[1:]))}: the 8-window mean difference has seed {seeds[0]}'s sign"] = seed_ok
            ci[a] = crit
            seed_dd = {}
            for sd in seeds:
                v = [x[a] for x in ddw[name][sd] if x[a] is not None]
                seed_dd[sd] = float(np.mean(v)) if v else None
            cr[a] = rr_criteria(sa, sc, b, holm_rr[name][1], [x[a] for x in ddw[name][seeds[0]]], seed_dd)
            ca, cc = sa['cells'][S1.CELL], sc['cells'][S1.CELL]
            L.append(f"  {a}: arm mean R {sa['mean_R']:+.4f} (n {sa['n']}, lb95 {sa['lb95']:+.4f}) vs control {sc['mean_R']:+.4f} (n {sc['n']}, lb95 {sc['lb95']:+.4f}); paired diff {b['diff']} "
                     f"(SE {b['se']}, t {b['t']}, lb95 {b['lo95']}, hi95 {b['hi95']}, p(diff<=0) {b.get('p_le0')})")
            L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit.items()))
            L.append('    RISK-REDUCTION criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in cr[a].items()))
            L.append(f"    at the gate's risk: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %, return / maxDD "
                     f"{ca['return_pct'] / max(abs(ca['maxdd_mtm_pct']), 1e-9):.2f} vs {cc['return_pct'] / max(abs(cc['maxdd_mtm_pct']), 1e-9):.2f}; trades/month {sa['trades_per_month']} vs {sc['trades_per_month']}")
            L.append('    mean R by half-year, arm / control: ' + ' '.join(f"{h} " + '/'.join('n/a' if x['by_half'].get(h) is None else format(x['by_half'][h], '+.3f') for x in (sa, sc)) for h in halves))
            L.append(f"    long n / mean R: arm {sa['long']['n']} / {sa['long']['mean_R']}, control {sc['long']['n']} / {sc['long']['mean_R']}; short: arm {sa['short']['n']} / {sa['short']['mean_R']}, "
                     f"control {sc['short']['n']} / {sc['short']['mean_R']}")
        kc, ka = keys_of(keep['control']['base']), keys_of(keep[name]['base'])
        sg, bk = keep['control']['base']['sig'], keep['control']['base']
        gone = [bk['sim']['R'][i] for i in bk['tk'] if (int(sg['cid'][i]), int(sg['side'][i]), int(sg['h'][i])) not in ka]
        L.append(f"  trades changed (window 0 / seed {seeds[0]}): control trades not taken {len(kc - ka)} (their mean R {'n/a' if not gone else format(float(np.mean(gone)), '+.4f')}), new trades {len(ka - kc)}, "
                 f"candidates skipped by pacing {skips[name]}")
        if not ok_books:
            res['verdict'][name] = 'NO TRADE'
            L.append(f'{title} VERDICT: IMPROVEMENT NO TRADE, RISK REDUCTION NO TRADE')
            res['verdict_rr'][name] = 'NO TRADE'
            continue
        L.append(f'  Holm: p {pone[name]:.4f}, adjusted {holm[name][0]:.4f} -> {"rejects" if holm[name][1] else "does not reject"}')
        for sd in seeds:
            L.append(f"  seed {sd} per window (arm - control mean R, base): " + ' '.join('n/a' if x['base'] is None else f"{x['base']:+.4f}" for x in win[name][sd]))
        L.append(f"  per window seed {seeds[0]} (stress): " + ' '.join('n/a' if x['stress'] is None else f"{x['stress']:+.4f}" for x in win[name][seeds[0]]))
        if changed[name] < MIN_CHANGED:
            verdict = 'UNDERPOWERED (no verdict)'
        else:
            v = PS.verdict('imp', ci['base'], ci['stress'], boots[name]['base'])
            verdict = 'PASS' if v.startswith('PASS') else v.split(' (')[0]
        res['verdict'][name] = verdict
        for sd in seeds:
            L.append(f"  seed {sd} per window (MTM maxDD change, points, positive = better; base): " + ' '.join('n/a' if x['base'] is None else f"{x['base']:+.1f}" for x in ddw[name][sd]))
        L.append(f"  Holm (risk reduction): p {prr[name]:.4f}, adjusted {holm_rr[name][0]:.4f} -> {'rejects' if holm_rr[name][1] else 'does not reject'}")
        if changed[name] < MIN_CHANGED:
            rr = 'UNDERPOWERED (no verdict)'
        elif all(cr['base'].values()) and all(cr['stress'].values()):
            rr = 'PASS'
        elif all(cr['base'].values()):
            rr = 'FRAGILE (passes unstressed, fails under the stress): NOT a pass'
        else:
            rr = 'NO EVIDENCE'
        res['verdict_rr'][name] = rr
        L.append(f'{title} VERDICT: IMPROVEMENT {verdict}')
        L.append(f'{title} VERDICT: RISK REDUCTION {rr}')
    res['seconds'] = int(time.time() - t_start)
    return L, res
