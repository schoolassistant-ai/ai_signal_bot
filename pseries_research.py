"""The P-series on the PIT baseline (research/PREREG_DRAFT_P_SERIES.md, v4 FROZEN 2026-12-05) - RESEARCH ONLY, report only.

  P7 (PRIMARY) seed-bagging: S5 = the mean of 5 models per side (seeds 7, 11, 13, 17, 19) vs S1 = seed 7 (the control A0); non-inferiority + stability
  P4 calendar ablation: A1 = without `hour` and `dow` vs A0; non-inferiority + stability
  P3 liquidity floor on the FUTURES 24 h quote volume: F10 / F20 vs F0 (A0 restricted to coin-hours with a futures contract); IMPROVEMENT
  P5 burst-hour ranking: A1 relative margin, A2 lowest ATR%, A3 highest vol24 vs A0 (absolute margin = the live rule, the re-based control); IMPROVEMENT; A4 seeded random = the null
One Holm family of 7 (0.5a), criterion 8 on the 8 paired refit windows for every comparison, base AND stress (0.03 R per stop-loss exit), lb95 next to every number.
Every arm is traded by the SAME simulator (spot_report.simulate_all, plan CURRENT, cap 5, one per coin, c2 off). Nothing here can reach the bot: no keys, nothing published.
"""
import os
import time

import numpy as np

import exit_research as XR
import s0l_research as S0

HOUR_MS = 3_600_000
PINNED_END_MS = S0.PINNED_END_MS
A0_EXPECT = S0.A0_EXPECT                                           # P-0: the Gate-0 PIT arm (n 2290 +-1, +0.1111 +-0.002)
STRESS_DEFAULT = 0.03
N_WINDOWS, WIN_NEED = 8, 6
SEEDS_S5, SEED_CHECK = (7, 11, 13, 17, 19), 11
CAL_FEATS = ('hour', 'dow')
P3_FLOORS, P3_REPORT_FLOOR = (('F10', 10e6), ('F20', 20e6)), ('F5', 5e6)
P5_RANDOM_SEEDS = 20
MIN_DIFF, DD_WORSE_PTS, RET_FRAC, TPM_DROP, WORSE_DIFF = 0.02, 1.0, 0.10, 0.30, -0.02
NI_MARGIN, NI_LO95, NI_HALF = -0.01, -0.03, -0.02
P7_RHO_GAIN, P4_RHO_GAIN, RATE_BAND = 0.05, 0.02, (0.5, 2.0)
PROBE_DAYS, PROBE_REGION_DAYS = 30, 150
BOOT_SEED = 20261205
DECISION_RISK = S0.DECISION_RISK                                   # 0.35 %
FAMILY = (('P7', 'S5', 'ni'), ('P4', 'A1', 'ni'), ('P3', 'F10', 'imp'), ('P3', 'F20', 'imp'), ('P5', 'A1', 'imp'), ('P5', 'A2', 'imp'), ('P5', 'A3', 'imp'))
FUT_PREFIXES = ('', '1000', '10000', '1000000', '1M')               # the plain contract first; 1000x contracts quote the same USDT volume


class PSeriesStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ inputs
def futures_mapping(coins, listing):
    """spot symbol -> the USDT perpetual symbols of the same base asset in the public archive listing (plain first, then 1000x etc.)."""
    L = set(listing)
    return {c: [p + c[:-4] + 'USDT' for p in FUT_PREFIXES if p + c[:-4] + 'USDT' in L] for c in coins}


def futures_vol24(coins, grid0_ms, n_hours, load, mapping):
    """Per coin (vol24, present) on the build's hour grid: present[h] = a futures bar with open time grid0 + h exists; vol24[h] = the quote volume of the closed futures
    bars h-23 .. h of that contract (the T1.1b rule; bar h closes when the signal of hour h is made). Where two contracts exist, the plain one wins at every hour it has a bar
    (the contract the bot trades); in the plain contract's first 23 hours its vol24 counts only its own bars (understated, never look-ahead; no-lookahead review 2026-12-05, LOW)."""
    out = {}
    for c in coins:
        vol, pres = np.zeros(n_hours), np.zeros(n_hours, bool)
        for sym in reversed(mapping.get(c, [])):
            a = load(sym)
            if a is None or not len(a):
                continue
            hh = ((np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS)
            ok = (hh >= 0) & (hh < n_hours)
            v, p = np.zeros(n_hours), np.zeros(n_hours, bool)
            v[hh[ok]], p[hh[ok]] = a[ok, 6], True
            cs = np.cumsum(np.r_[0.0, v])
            v24 = cs[1:] - cs[np.maximum(np.arange(1, n_hours + 1) - 24, 0)]
            vol, pres = np.where(p, v24, vol), pres | p
        out[c] = (vol, pres)
    return out


def fut_lookup(fut, coins, cid, h):
    """Per signal (futures vol24 at the signal hour, a futures bar exists at that hour)."""
    fv, ok = np.zeros(len(h)), np.zeros(len(h), bool)
    for j in np.unique(cid):
        v, p = fut['vol24'][coins[int(j)]], fut['present'][coins[int(j)]]
        k = np.nonzero(cid == j)[0]
        hh = np.asarray(h[k], dtype=np.int64)
        inside = (hh >= 0) & (hh < len(v))
        fv[k[inside]], ok[k[inside]] = v[hh[inside]], p[hh[inside]]
    return fv, ok


def signal_atrp(sig, raw, coins, grid0_ms):
    """ATR14 / close at the signal bar (known at the signal time), per simulated tier signal; NaN where the bar is missing."""
    import features as F
    out = np.full(len(sig['h']), np.nan)
    for j in np.unique(sig['cid']):
        a = raw[coins[int(j)]]
        t = a[:, 0].astype(np.int64)
        cl = a[:, 4].astype(np.float64)
        atr = F.rma(F.tr(a[:, 2].astype(np.float64), a[:, 3].astype(np.float64), cl), 14)
        k = np.nonzero(sig['cid'] == j)[0]
        ts = int(grid0_ms) + sig['h'][k].astype(np.int64) * HOUR_MS
        i = np.clip(np.searchsorted(t, ts), 0, len(t) - 1)
        hit = t[i] == ts
        out[k[hit]] = atr[i[hit]] / cl[i[hit]]
    return out


# ------------------------------------------------------------------------------------------------ books
def simulate(coins, tr, raw, grid0_ms, tier_usd, slip):
    """(sig, sim) of the CURRENT plan for every tier signal of `tr` under `slip` R stop slippage; sig carries every extra per-signal field of tr in the simulator's order."""
    import spot_report as SRp
    prev = XR.STOP_SLIP_R
    XR.STOP_SLIP_R = float(slip)
    try:
        sig, sims = SRp.simulate_all({'coins': coins, 'wf_signals': tr}, raw, grid0_ms, S0.CUR_SPEC, tier_usd)
    finally:
        XR.STOP_SLIP_R = prev
    m = np.asarray(tr['vol']) >= tier_usd
    for k in tr:
        if k not in sig:
            sig[k] = np.asarray(tr[k])[m]
    return sig, sims['CURRENT']


def variant(sig, sim, mask=None, score=None):
    """A book on a subset of the signals (mask) ranked by `score` (default: the signal's own score): dict(sig, sim, tk) as s0l_research's books."""
    ix = np.arange(len(sig['h'])) if mask is None else np.nonzero(mask)[0]
    s = {k: (np.asarray(v)[ix] if np.ndim(v) else v) for k, v in sig.items()}      # a scalar flag (sig['fund_on'] with funding on) is carried as it is
    if score is not None:
        s['score'] = np.asarray(score, dtype=np.float64)[ix]
    m = dict(R=sim['R'][ix], hold=sim['hold'][ix], path=[sim['path'][i] for i in ix])
    ok = np.nonzero(np.isfinite(m['R']))[0]
    tk = ok[XR.portfolio(s['h'][ok], s['cid'][ok], m['hold'][ok], s['score'][ok], s['side'][ok], cap=S0.CAP)]
    return dict(sig=s, sim=m, tk=tk)


def taken_mean(b):
    R = b['sim']['R'][b['tk']]
    return round(float(R.mean()), 4) if len(R) else None


def taken_keys(b):
    tk = b['tk']
    return np.stack([b['sig']['cid'][tk].astype(np.int64), b['sig']['side'][tk].astype(np.int64), b['sig']['h'][tk].astype(np.int64)], axis=1) if len(tk) else np.zeros((0, 3), np.int64)


def jaccard_mean(key_sets, lo_h, hi_h):
    """Average over all window pairs of the Jaccard overlap of the taken-trade sets (cid, side, entry hour), counted on hours in [lo_h, hi_h)."""
    sets = [set(map(tuple, k[(k[:, 2] >= lo_h) & (k[:, 2] < hi_h)].tolist())) for k in key_sets]
    vals = [len(a & b) / len(a | b) for i, a in enumerate(sets) for b in sets[i + 1:] if (a | b)]
    return round(float(np.mean(vals)), 4) if vals else None


def _rank(x):
    r = np.empty(len(x))
    r[np.argsort(x, kind='stable')] = np.arange(len(x))
    return r


def spearman(a, b):
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 3:
        return None
    ra, rb = _rank(a[ok]), _rank(b[ok])
    sa, sb = ra.std(), rb.std()
    return round(float(((ra - ra.mean()) * (rb - rb.mean())).mean() / (sa * sb)), 4) if sa > 0 and sb > 0 else None


def stability(probes):
    """P7 (a)-(c) / P4 (a)-(b) on the probe rows (the newest PROBE_DAYS of labelled rows): probes[k] = dict(pL, pS, thrL, thrS) of window k.
    rho = median over consecutive windows of the mean (L, S) Spearman correlation; rate_k = share of probe rows that window k would signal."""
    rates, rhos = [], []
    for k, p in enumerate(probes):
        ok = np.isfinite(p['pL']) & np.isfinite(p['pS'])
        sig = (p['pL'][ok] >= p['thrL'][ok]) | (p['pS'][ok] >= p['thrS'][ok])        # = wf_futures.pick_signals(...) != 0 with each row's own fold thresholds
        rates.append(float(sig.mean()) if ok.any() else None)
        if k:
            q = probes[k - 1]
            r = [spearman(q[s], p[s]) for s in ('pL', 'pS')]
            rhos.append(None if None in r else round(float(np.mean(r)), 4))
    rr = [r for r in rhos if r is not None]
    good = [r for r in rates if r]
    ratios = [round(rates[k] / rates[k - 1], 3) if rates[k] is not None and rates[k - 1] else None for k in range(1, len(rates))]
    return dict(rho_median=round(float(np.median(rr)), 4) if rr else None, rhos=rhos, rates=[None if r is None else round(r, 4) for r in rates],
                rate_spread=round(max(good) / min(good), 3) if good and min(good) > 0 else None, ratios=ratios,
                ratios_in_band=bool(ratios) and all(r is not None and RATE_BAND[0] <= r <= RATE_BAND[1] for r in ratios))


# ------------------------------------------------------------------------------------------------ statistics and criteria
def p_one_sided_above(diff, se, margin):
    """One-sided p of H0: true difference <= margin (non-inferiority), normal approximation on the paired bootstrap SE."""
    if diff is None or not se:
        return 1.0
    z = (diff - margin) / se
    p2 = XR.p_two_sided(z)
    return p2 / 2 if z > 0 else 1 - p2 / 2


def _cells(s):
    return s['cells'][f'c2_off|{DECISION_RISK * 100:g}%']


def crit_imp(sa, sc, boot, holm_p, halves, wins, alpha=0.05):
    """P-series 0.5 (i)-(viii) for ONE stress arm. `alpha` is the Holm level of criterion (ii): 0.05 for every frozen study (unchanged); the brain passes its monthly level (yearly 0.05 / 12)."""
    ca, cc = _cells(sa), _cells(sc)
    need_h = XR._need_pos(len(halves))
    pos_h = sum(1 for k in halves if sa['by_half'].get(k) is not None and sc['by_half'].get(k) is not None and sa['by_half'][k] - sc['by_half'][k] > 0)
    dl = None if sa['long']['mean_R'] is None or sc['long']['mean_R'] is None else sa['long']['mean_R'] - sc['long']['mean_R']
    ds = None if sa['short']['mean_R'] is None or sc['short']['mean_R'] is None else sa['short']['mean_R'] - sc['short']['mean_R']
    wpos = sum(1 for d in wins if d is not None and d > 0)
    out = {'i diff >= +0.02 R': boot['diff'] is not None and boot['diff'] >= MIN_DIFF,
           ('ii t >= 2 and Holm p < 0.05' if alpha == 0.05 else f'ii t >= 2 and Holm p < {alpha:.4f}'): boot['t'] is not None and boot['t'] >= 2 and holm_p < alpha,
           'iii MTM maxDD at 0.35 % not worse by > 1 point': ca['maxdd_mtm_pct'] >= cc['maxdd_mtm_pct'] - DD_WORSE_PTS,
           f'iv diff > 0 in >= {need_h} of {len(halves)} half-years': pos_h >= need_h,
           'v not negative on long and on short': (dl is None or dl >= 0) and (ds is None or ds >= 0),
           'vi return at 0.35 % not lower by > 10 % of itself': ca['return_pct'] >= cc['return_pct'] - RET_FRAC * abs(cc['return_pct']),
           'vii trades/month not reduced by > 30 %': sa['trades_per_month'] >= (1 - TPM_DROP) * sc['trades_per_month'],
           f'viii beats the control in >= {WIN_NEED} of {len(wins)} windows': len(wins) >= WIN_NEED and wpos >= WIN_NEED}
    return out, dict(halves_pos=pos_h, long_diff=dl, short_diff=ds, windows_pos=wpos, mtm=(ca['maxdd_mtm_pct'], cc['maxdd_mtm_pct']), ret=(ca['return_pct'], cc['return_pct']),
                     tpm=(sa['trades_per_month'], sc['trades_per_month']))


def crit_ni(sa, sc, boot, holm_p, halves, wins, stab_ok, stab_name):
    """P-series 0.6 non-inferiority (+ criterion 8 in its non-inferiority form) + the study's stability criterion, for ONE stress arm."""
    ca, cc = _cells(sa), _cells(sc)
    need_h = XR._need_pos(len(halves))
    ok_h = sum(1 for k in halves if sa['by_half'].get(k) is not None and sc['by_half'].get(k) is not None and sa['by_half'][k] - sc['by_half'][k] >= NI_HALF)
    wok = sum(1 for d in wins if d is not None and d >= NI_MARGIN)
    out = {'diff >= -0.01 R': boot['diff'] is not None and boot['diff'] >= NI_MARGIN,
           'lower end of the 95 % interval >= -0.03 R': boot['lo95'] is not None and boot['lo95'] >= NI_LO95,
           'non-inferiority Holm p < 0.05': holm_p < 0.05,
           'MTM maxDD at 0.35 % not worse by > 1 point': ca['maxdd_mtm_pct'] >= cc['maxdd_mtm_pct'] - DD_WORSE_PTS,
           f'diff >= -0.02 R in >= {need_h} of {len(halves)} half-years': ok_h >= need_h,
           f'criterion 8: diff >= -0.01 R in >= {WIN_NEED} of {len(wins)} windows': len(wins) >= WIN_NEED and wok >= WIN_NEED,
           stab_name: bool(stab_ok)}
    return out, dict(halves_ok=ok_h, windows_ok=wok, mtm=(ca['maxdd_mtm_pct'], cc['maxdd_mtm_pct']))


def verdict(kind, base_ok, stress_ok, boot_base):
    if all(base_ok.values()) and all(stress_ok.values()):
        return ('PASS: NON-INFERIOR AND MORE STABLE' if kind == 'ni' else 'PASS: IMPROVEMENT') + ' (a SCREEN pass: challenger in shadow, live change only by Ahmed)'
    if all(base_ok.values()):
        return 'FRAGILE (passes unstressed, fails under the stress): NOT a pass'
    d, t = boot_base['diff'], boot_base['t']
    if kind == 'imp' and d is not None and t is not None and d <= WORSE_DIFF and t <= -2:
        return 'WORSE'
    return 'NO EVIDENCE'


def _fmt_stats(name, s):
    c = _cells(s)
    return (f"  {name}: n {s['n']}, {s['trades_per_month']} trades/month, mean R {s['mean_R']:+.4f}, day-block SE {s['se_day']:.4f}, lb95 {s['lb95']:+.4f}, win {s['win_pct']} %, PF {s['pf']}, "
            f"long {s['long']['n']} {s['long']['mean_R']} / short {s['short']['n']} {s['short']['mean_R']}, half-years + {s['halves_pos']}/{s['halves_n']}; 0.35 %: return {c['return_pct']:+.1f} %, MTM maxDD {c['maxdd_mtm_pct']:.1f} %")


# ------------------------------------------------------------------------------------------------ the run
def run_pseries(D, raw, grid0_ms, folds, cfg, tier_usd, stress, wf_fn, halves, fut, n_windows=N_WINDOWS, step_h=None, expect=A0_EXPECT, log=print):
    """wf_fn(arm, shift_h, keep=None, gain=None) -> (signals with score_abs, folds_k): arm in 'A0' (the recipe), 'P4' (no hour / dow), 'P7' (5 seeds), 'SEED11' (seed check).
    fut = dict(vol24 per coin, present per coin, mapping) of futures_vol24 / futures_mapping (None = P3 not available). Returns (results, text lines). Raises PSeriesStop on a failed integrity check."""
    import spot_report as SRp
    step_h = SRp.STAB_STEP_H if step_h is None else step_h
    span_h = int(folds[-1][1] - folds[0][0])
    coins = D['coins']
    t_start = time.time()
    out = dict(stress=float(stress), commit=os.getenv('RAILWAY_GIT_COMMIT_SHA', 'local')[:12], input_hash=S0.input_hash(D), halves=list(halves))
    L = [f"P-SERIES ON PIT (pre-registered, research/PREREG_DRAFT_P_SERIES.md v4, FROZEN 2026-12-05; report only): commit {out['commit']}, input hash {out['input_hash']}, {len(D['hidx'])} rows, {len(coins)} coins, "
         f"{len(folds)} folds; CURRENT, cap 5, one per coin, c2 off, decision risk {DECISION_RISK * 100:g} %; P7 is the PRIMARY test; ONE Holm family of 7; criterion 8 on {n_windows} paired refit windows; "
         f"STRESS = {stress:g} R extra stop-market slippage on every stop-loss exit; lb95 = mean - 1.96 day-block SE next to every result."]
    # ---- P-0: the main run's book (old relative ranking) reproduces Gate 0
    b_old = S0.arm_book(coins, D['wf_signals'], raw, grid0_ms, tier_usd, 0.0)
    s_old = S0.book_stats(b_old, grid0_ms, span_h, halves)
    if expect:
        ok0 = abs(s_old['n'] - expect['n']) <= expect['n_tol'] and abs(s_old['mean_R'] - expect['mean']) <= expect['mean_tol']
        L.append(f"INTEGRITY P-0 (the control reproduces the Gate-0 PIT arm before the re-base: n {expect['n']} +-{expect['n_tol']}, mean R {expect['mean']:+.4f} +-{expect['mean_tol']}): "
                 f"n {s_old['n']}, mean R {s_old['mean_R']:+.4f} -> {'OK' if ok0 else 'FAILED'}")
        if not ok0:
            raise PSeriesStop('\n'.join(L))
    else:
        L.append('INTEGRITY P-0: SKIPPED (tests only)')
    # ---- probe rows for the stability criteria: the newest PROBE_DAYS of labelled hours that EVERY window of every arm predicts out of sample. A shifted window whose
    # last fold would be < 30 days drops it (wf_futures.make_folds), so its newest rows have no prediction; the candidates are the newest PROBE_REGION_DAYS, kept in float32.
    hmax = int(D['hidx'].max())
    probe = np.nonzero(D['hidx'] > hmax - PROBE_REGION_DAYS * 24)[0]
    n_rows = len(D['hidx'])
    mask_feats = [i for i, f in enumerate(D['feats']) if f not in CAL_FEATS]
    if len(mask_feats) != len(D['feats']) - len(CAL_FEATS):
        raise PSeriesStop(f'P4: the feature list does not contain both {CAL_FEATS}')
    arms = ('A0', 'P4', 'P7')
    probes = {a: [] for a in arms}
    keysets = {a: [] for a in arms}
    spans = []
    win = []                                                   # per window: {comparison: {arm: (mean arm, mean control)}}
    books0, gains = {}, {}
    extra0 = {}
    for k in range(n_windows):
        t0 = time.time()
        w = dict(k=k, shift_days=k * step_h / 24.0)
        sims = {}
        for arm in arms:
            keep = {c: np.full(n_rows, np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
            g = {} if k == 0 else None
            tr, fk = wf_fn(arm, k * step_h, keep=keep, gain=g)
            if k == 0 and g:
                gains[arm] = g
            if arm == 'A0':
                spans.append((int(fk[0][0]), int(fk[-1][1])))
                if k == 0:                                     # P-0b: the re-run control IS the main run's walk-forward
                    same = all(np.array_equal(np.asarray(tr[c]), np.asarray(D['wf_signals'][c])) for c in ('h', 'cid', 'side'))
                    L.append(f"INTEGRITY P-0b (the P-series control re-run equals the main walk-forward: same signals, hours, sides): {len(tr['h'])} signals -> {'OK' if same else 'FAILED'}")
                    if not same:
                        raise PSeriesStop('\n'.join(L))
            probes[arm].append({c: keep[c][probe].astype(np.float32) for c in keep})
            del keep
            sims[arm] = {a: simulate(coins, tr, raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
            if arm == 'A0':                                    # the selection arms (P3 / P5) re-select from the control's signals of THIS window
                for a in ('base', 'stress'):
                    sg = sims[arm][a][0]
                    sg['atrp'] = signal_atrp(sg, raw, coins, grid0_ms)
                    if fut:
                        sg['fvol'], sg['fok'] = fut_lookup(fut, coins, sg['cid'], sg['h'])
        # the books of this window: every arm ranks by the ABSOLUTE margin (the re-base), except P5 A1-A3
        bk = {}
        for a in ('base', 'stress'):
            sA, mA = sims['A0'][a]
            ctl = variant(sA, mA, score=sA['score_abs'])
            bk[('A0', a)] = ctl
            bk[('P4', a)] = variant(*sims['P4'][a], score=sims['P4'][a][0]['score_abs'])
            bk[('P7', a)] = variant(*sims['P7'][a], score=sims['P7'][a][0]['score_abs'])
            bk[('P5A1', a)] = variant(sA, mA, score=sA['score'])
            bk[('P5A2', a)] = variant(sA, mA, score=-np.nan_to_num(sA['atrp'], nan=np.inf))
            bk[('P5A3', a)] = variant(sA, mA, score=np.asarray(sA['vol'], dtype=np.float64))
            if fut:
                bk[('P3F0', a)] = variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
                for nm, fl in P3_FLOORS + (P3_REPORT_FLOOR,):
                    bk[(f'P3{nm}', a)] = variant(sA, mA, mask=sA['fok'] & (sA['fvol'] >= fl), score=sA['score_abs'])
        comp = {('P7', 'S5'): ('P7', 'A0'), ('P4', 'A1'): ('P4', 'A0'), ('P5', 'A1'): ('P5A1', 'A0'), ('P5', 'A2'): ('P5A2', 'A0'), ('P5', 'A3'): ('P5A3', 'A0')}
        if fut:
            comp.update({('P3', 'F10'): ('P3F10', 'P3F0'), ('P3', 'F20'): ('P3F20', 'P3F0')})
        for (st, arm), (ba, bc) in comp.items():
            w[f'{st} {arm}'] = {a: (taken_mean(bk[(ba, a)]), taken_mean(bk[(bc, a)])) for a in ('base', 'stress')}
        for arm in arms:
            keysets[arm].append(taken_keys(bk[(arm, 'base')]))
        w['A0_mean'] = {a: taken_mean(bk[('A0', a)]) for a in ('base', 'stress')}
        w['P7_mean'] = {a: taken_mean(bk[('P7', a)]) for a in ('base', 'stress')}
        if k == 0:
            books0 = bk
            extra0 = dict(sims_A0=sims['A0'])
            # the seed check: S1 refit with seed 11 on window 0 (report only)
            kp = {c: np.full(n_rows, np.nan) for c in ('pL', 'pS', 'thrL', 'thrS')}
            trs, _ = wf_fn('SEED11', 0, keep=kp)
            ss = simulate(coins, trs, raw, grid0_ms, tier_usd, 0.0)
            b11 = variant(*ss, score=ss[0]['score_abs'])
            p11 = {c: kp[c][probe] for c in kp}
            extra0['seed_check'] = dict(mean_seed7=taken_mean(bk[('A0', 'base')]), mean_seed11=taken_mean(b11),
                                        jaccard=jaccard_mean([taken_keys(bk[('A0', 'base')]), taken_keys(b11)], -10**9, 10**9),
                                        rho=[spearman(probes['A0'][0][s], p11[s]) for s in ('pL', 'pS')])
            del kp, ss, b11
        else:
            del bk
        del sims
        w['seconds'] = int(time.time() - t0)
        win.append(w)
        log(f"  P-series window {k + 1}/{n_windows} (shift {w['shift_days']:g} d): A0 {w['A0_mean']['base']} | P7 {w['P7_mean']['base']} | {w['seconds']} s")
    # ---- the common probe hours, then the window-0 statistics, the family, the criteria
    ph = np.asarray(D['hidx'][probe], dtype=np.int64)
    cov = np.ones(len(probe), bool)
    for arm in arms:
        for p in probes[arm]:
            cov &= np.isfinite(p['pL']) & np.isfinite(p['pS'])
    hours = np.unique(ph)
    full = np.array([cov[ph == h].all() for h in hours], dtype=bool) if len(hours) else np.zeros(0, bool)
    use_h = hours[full][-PROBE_DAYS * 24:]
    sel = np.isin(ph, use_h)
    probes = {arm: [{c: p[c][sel].astype(np.float64) for c in p} for p in probes[arm]] for arm in arms}
    probe_line = (f"probe hours: the newest {len(use_h)} hours ({len(use_h) / 24:.1f} days, {int(sel.sum())} rows) that every window of every arm predicts out of sample, "
                  f"hour index {int(use_h.min()) if len(use_h) else None}..{int(use_h.max()) if len(use_h) else None} (the data ends at {hmax}; of the newest {PROBE_REGION_DAYS} days {int(full.sum())} hours are covered by all)")
    stab = {arm: stability(probes[arm]) for arm in arms}
    lo_c, hi_c = max(s[0] for s in spans), min(s[1] for s in spans)
    jac = {arm: jaccard_mean(keysets[arm], lo_c, hi_c) for arm in arms}
    stats = {key: S0.book_stats(b, grid0_ms, span_h, halves) for key, b in books0.items() if len(b['tk'])}     # a book without any trade has no statistics
    pairs = {('P7', 'S5'): ('P7', 'A0'), ('P4', 'A1'): ('P4', 'A0'), ('P5', 'A1'): ('P5A1', 'A0'), ('P5', 'A2'): ('P5A2', 'A0'), ('P5', 'A3'): ('P5A3', 'A0')}
    if fut:
        pairs.update({('P3', 'F10'): ('P3F10', 'P3F0'), ('P3', 'F20'): ('P3F20', 'P3F0')})
    empty = {c for c, (ba, bc) in pairs.items() if any((x, a) not in stats for x in (ba, bc) for a in ('base', 'stress'))}
    boots = {(st, arm, a): S0.paired_block_boot(books0[(ba, a)], books0[(bc, a)], span_h, seed=BOOT_SEED) for (st, arm), (ba, bc) in pairs.items() if (st, arm) not in empty
             for a in ('base', 'stress')}
    res = dict(comparisons={}, family=[f'{s} {a}' for s, a, _ in FAMILY])
    holm = {}
    for a in ('base', 'stress'):
        pv = []
        for st, arm, kind in FAMILY:
            b = boots.get((st, arm, a))
            if b is None:
                pv.append(1.0)                                 # a study that could not run (P3 without futures data) keeps its place in the family: p = 1
            elif kind == 'ni':
                pv.append(p_one_sided_above(b['diff'], b['se'], NI_MARGIN))
            else:
                pv.append(b['p'] if b['p'] is not None else 1.0)
        adj, _ = XR.holm(pv)
        holm[a] = {(st, arm): (round(float(p), 4), round(float(q), 4)) for (st, arm, _), p, q in zip(FAMILY, pv, adj)}
    stab_ok = {('P7', 'S5'): (stab['P7']['rho_median'] is not None and stab['A0']['rho_median'] is not None and stab['P7']['rho_median'] >= stab['A0']['rho_median'] + P7_RHO_GAIN
                              and stab['P7']['rate_spread'] is not None and stab['A0']['rate_spread'] is not None and stab['P7']['rate_spread'] < stab['A0']['rate_spread']
                              and stab['P7']['ratios_in_band']),
               ('P4', 'A1'): (stab['P4']['rho_median'] is not None and stab['A0']['rho_median'] is not None and stab['P4']['rho_median'] >= stab['A0']['rho_median'] + P4_RHO_GAIN
                              and stab['P4']['rate_spread'] is not None and stab['A0']['rate_spread'] is not None and stab['P4']['rate_spread'] <= stab['A0']['rate_spread'])}
    stab_name = {('P7', 'S5'): f'stability (a) rho >= control + {P7_RHO_GAIN}, (b) rate spread smaller, (c) every window-to-window rate ratio in 0.5x-2x',
                 ('P4', 'A1'): f'stability (a) rho >= control + {P4_RHO_GAIN}, (b) rate spread not larger'}
    order = [('P7', 'S5'), ('P4', 'A1'), ('P3', 'F10'), ('P3', 'F20'), ('P5', 'A1'), ('P5', 'A2'), ('P5', 'A3')]
    names = {('P7', 'S5'): 'P7 S5 (5-seed bag) vs S1 (seed 7)', ('P4', 'A1'): 'P4 A1 (no hour / dow) vs A0', ('P3', 'F10'): 'P3 F10 (futures vol24 >= 10M$) vs F0',
             ('P3', 'F20'): 'P3 F20 (futures vol24 >= 20M$) vs F0', ('P5', 'A1'): 'P5 A1 (relative margin) vs A0 (absolute margin)', ('P5', 'A2'): 'P5 A2 (lowest ATR% first) vs A0',
             ('P5', 'A3'): 'P5 A3 (highest vol24 first) vs A0'}
    kinds = {(s, a): k for s, a, k in FAMILY}
    # ---- the report
    L.append(f"RE-BASE (0.11): the control ranks by the ABSOLUTE margin p - thr (the live rule) from here on. Old relative-margin book: n {s_old['n']}, mean R {s_old['mean_R']:+.4f}, lb95 {s_old['lb95']:+.4f}; "
             f"re-based A0: n {stats[('A0', 'base')]['n']}, mean R {stats[('A0', 'base')]['mean_R']:+.4f}, lb95 {stats[('A0', 'base')]['lb95']:+.4f} (stressed {stats[('A0', 'stress')]['mean_R']:+.4f}, lb95 {stats[('A0', 'stress')]['lb95']:+.4f})")
    for a in ('base', 'stress'):
        L.append(f'-- {"unstressed" if a == "base" else "STRESS " + format(stress, "g") + " R"} --')
        for key, nm in (('A0', 'A0 control (seed 7, 65 features, absolute margin)'), ('P7', 'P7 S5'), ('P4', 'P4 A1'), ('P5A1', 'P5 A1'), ('P5A2', 'P5 A2'), ('P5A3', 'P5 A3'),
                        ('P3F0', 'P3 F0 (restricted control)'), ('P3F10', 'P3 F10'), ('P3F20', 'P3 F20'), ('P3F5', 'P3 F5 (report only)')):
            if (key, a) in stats:
                L.append(_fmt_stats(nm, stats[(key, a)]))
    for c in order:
        if (c[0], c[1], 'base') not in boots:
            why = 'an arm took no trade' if c in empty else 'no futures volume data'
            L.append(f"== {names[c]}: NOT AVAILABLE ({why}; p = 1 in the family) ==")
            res['comparisons'][f'{c[0]} {c[1]}'] = dict(verdict='NOT AVAILABLE')
            continue
        st, arm = c
        ba, bc = pairs[c]
        kind = kinds[c]
        crit, det = {}, {}
        for a in ('base', 'stress'):
            wins = [None if w[f'{st} {arm}'][a][0] is None or w[f'{st} {arm}'][a][1] is None else round(w[f'{st} {arm}'][a][0] - w[f'{st} {arm}'][a][1], 4) for w in win]
            if kind == 'ni':
                crit[a], det[a] = crit_ni(stats[(ba, a)], stats[(bc, a)], boots[(st, arm, a)], holm[a][c][1], halves, wins, stab_ok[c], stab_name[c])
            else:
                crit[a], det[a] = crit_imp(stats[(ba, a)], stats[(bc, a)], boots[(st, arm, a)], holm[a][c][1], halves, wins)
            det[a]['windows'] = wins
        v = verdict(kind, crit['base'], crit['stress'], boots[(st, arm, 'base')])
        wd = [d for d in det['base']['windows'] if d is not None]
        spread = (min(wd), float(np.median(wd)), max(wd)) if wd else (None, None, None)
        b0 = boots[(st, arm, 'base')]
        noise = b0['diff'] is not None and spread[0] is not None and abs(b0['diff']) < (spread[2] - spread[0])
        L.append(f"== {names[c]} ({'NON-INFERIORITY' if kind == 'ni' else 'IMPROVEMENT'}{', PRIMARY' if st == 'P7' else ''}) ==")
        for a in ('base', 'stress'):
            b = boots[(st, arm, a)]
            L.append(f"  {a}: diff {b['diff']} R, paired 7-day-block SE {b['se']}, t {b['t']}, 95 % [{b['lo95']} .. {b['hi95']}], lb95 of the diff "
                     f"{None if b['diff'] is None or b['se'] is None else round(b['diff'] - 1.96 * b['se'], 4)}; {'non-inferiority ' if kind == 'ni' else ''}p {holm[a][c][0]}, Holm p (family of 7) {holm[a][c][1]}")
            L.append('    criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit[a].items()))
            L.append(f"    windows (arm - control): {' '.join(str(d) for d in det[a]['windows'])}")
        L.append(f"  refit spread of the difference (unstressed): min {spread[0]} / median {spread[1]} / max {spread[2]}" + (' -> NOT distinguishable from refit noise' if noise else ''))
        L.append(f"  VERDICT {st} {arm}: {v}")
        res['comparisons'][f'{st} {arm}'] = dict(verdict=v, kind=kind, boot={a: boots[(st, arm, a)] for a in ('base', 'stress')}, holm={a: holm[a][c] for a in ('base', 'stress')},
                                                 criteria={a: crit[a] for a in crit}, detail=det, spread=spread, refit_noise=bool(noise))
    # ---- reported, not gated
    L.append('STABILITY (P7 / P4; rho = median Spearman of consecutive windows, rate = share of probe rows signalled); ' + probe_line)
    for arm, nm in (('A0', 'A0 / S1'), ('P7', 'P7 S5'), ('P4', 'P4 A1')):
        s = stab[arm]
        L.append(f"  {nm}: rho median {s['rho_median']} ({' '.join(str(x) for x in s['rhos'])}); rates {' '.join(str(x) for x in s['rates'])}; spread {s['rate_spread']}; window-to-window ratios {' '.join(str(x) for x in s['ratios'])} (all in 0.5x-2x: {s['ratios_in_band']})")
    rng0 = {arm: [w[f'{arm}_mean']['base'] for w in win if w[f'{arm}_mean']['base'] is not None] for arm in ('A0', 'P7')}
    L.append(f"P7 (d) refit spread of the CURRENT cap-5 mean R over the {n_windows} windows (reported, not a gate): S1 {min(rng0['A0'], default=None)} .. {max(rng0['A0'], default=None)}, "
             f"S5 {min(rng0['P7'], default=None)} .. {max(rng0['P7'], default=None)}")
    L.append(f"P7 (e) taken-trade stability (reported): average pairwise Jaccard of the taken sets over the {n_windows} windows, hours {lo_c}..{hi_c}: S1 {jac['A0']}, S5 {jac['P7']} (P4 A1 {jac['P4']})")
    sc = extra0.get('seed_check', {})
    L.append(f"P7 seed check (report only): S1 seed 7 mean R {sc.get('mean_seed7')} vs seed 11 {sc.get('mean_seed11')}; Jaccard of the taken sets {sc.get('jaccard')}; Spearman of the probe predictions L / S {sc.get('rho')}")
    # P5 extras: the random null and the within-hour rank IC
    sA, mA = extra0['sims_A0']['base']
    rnd = []
    for s in range(P5_RANDOM_SEEDS):
        br = variant(sA, mA, score=np.random.default_rng(BOOT_SEED + s).random(len(sA['h'])))
        rnd.append((taken_mean(br), S0.paired_block_boot(books0[('A0', 'base')], br, span_h, n=400, seed=BOOT_SEED + s)))
    d_r = [b['diff'] for _, b in rnd if b['diff'] is not None]
    se_r = [b['se'] for _, b in rnd if b['se']]
    t_r = (np.mean(d_r) / np.mean(se_r)) if d_r and se_r else None
    ranks = not (d_r and t_r is not None and np.mean(d_r) >= MIN_DIFF and t_r >= 2)
    L.append(f"P5 A4 null (seeded random order, {P5_RANDOM_SEEDS} seeds): mean R {round(float(np.mean([m for m, _ in rnd if m is not None])), 4)}; A0 - random {round(float(np.mean(d_r)), 4) if d_r else None} R, t {None if t_r is None else round(float(t_r), 2)}"
             + (' -> "the margin does not rank" (no change proposed on that alone)' if ranks else ' -> the margin ranks'))
    ok = np.isfinite(mA['R'])
    hh, sc_abs, rr = sA['h'][ok], sA['score_abs'][ok], mA['R'][ok]
    ics, days = [], []
    for h in np.unique(hh):
        m = hh == h
        if m.sum() >= 3:
            v = spearman(sc_abs[m], rr[m])
            if v is not None:
                ics.append(v)
                days.append(int(h) // 24)
    if ics:
        ic, dd = np.asarray(ics), np.asarray(days)
        dm = np.array([ic[dd == d].mean() for d in np.unique(dd)])
        L.append(f"P5 within-hour rank IC (absolute margin vs CURRENT R, hours with >= 3 tier signals): mean {ic.mean():+.4f} over {len(ic)} hours, day-block t {dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))):+.2f}")
    if fut:
        n_all, n_ok = len(sA['h']), int(sA['fok'].sum())
        Rx = mA['R'][~sA['fok'] & ok]
        late = int((~sA['fok'] & (sA['h'] > hmax - 48)).sum())
        L.append(f"P3 exclusion: {n_all - n_ok} of {n_all} tier signals have no futures contract at the signal hour (mean R CURRENT {round(float(Rx.mean()), 4) if len(Rx) else None}); "
                 f"coins without any futures contract: {sum(1 for c in coins if not fut['mapping'].get(c))}; of the excluded, {late} in the last 48 h of the data (archive tail not published, no REST)")
        fv = sA['fvol'][sA['fok'] & ok]
        rv = mA['R'][sA['fok'] & ok]
        cuts = ((0, 5e6), (5e6, 10e6), (10e6, 20e6), (20e6, 50e6), (50e6, np.inf))
        parts = []
        for lo, hi in cuts:
            m = (fv >= lo) & (fv < hi)
            parts.append(f"{'>= ' + format(lo / 1e6, 'g') if hi == np.inf else format(lo / 1e6, 'g') + '-' + format(hi / 1e6, 'g')}M$: n {int(m.sum())} mean {round(float(rv[m].mean()), 4) if m.any() else None}")
        L.append('P3 all tier signals with a contract by futures vol24 bucket (CURRENT R, not the portfolio): ' + ' | '.join(parts))
        vv = np.asarray(sA['vol'])[sA['fok']]
        L.append(f"P3 spot vs futures vol24 of the signals: Spearman {spearman(vv, sA['fvol'][sA['fok']])}")
        for nm in ('F10', 'F20'):
            o = S0.overlap(books0[(f'P3{nm}', 'base')], books0[('P3F0', 'base')])
            L.append(f"P3 {nm} vs F0 taken trades: shared {o['shared']}, only {nm} {o['only_A1']}, only F0 {o['only_A0']}")
    for arm in ('A0', 'P4', 'P7'):
        g = gains.get(arm) or {}
        top = S0._gain_top((np.asarray(g['L']) + np.asarray(g['S'])).tolist() if 'L' in g and 'S' in g else None,
                           [f for i, f in enumerate(D['feats']) if arm != 'P4' or i in mask_feats], 10)
        if top:
            L.append(f"  {arm} gain share top 10 (window 0): " + ', '.join(f'{n} {s} %' for n, s in top))
    head = res['comparisons'].get('P7 S5', {}).get('verdict')
    L.insert(1, f"P-SERIES PRIMARY (P7 seed-bagging): {head}")
    L.append('P-SERIES VERDICTS: ' + ' | '.join(f"{k}: {v['verdict']}" for k, v in res['comparisons'].items()))
    res.update(stats={f'{k[0]}|{k[1]}': v for k, v in stats.items()}, stability=stab, jaccard=jac, seed_check=sc, windows=win, rebase=dict(old=dict(n=s_old['n'], mean_R=s_old['mean_R'])),
               seconds=int(time.time() - t_start))
    import json
    L.append('PSERIES_JSON ' + json.dumps({k: res['comparisons'][k]['verdict'] for k in res['comparisons']}, sort_keys=True))
    L.append(f"P-series: {int(time.time() - t_start)} s")
    return res, L
