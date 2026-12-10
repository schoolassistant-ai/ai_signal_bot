"""S0L - the selection model trained on the live CURRENT exit plan's net R (RESEARCH ONLY, report only; pre-registered in research/PREREG_S0L_LABEL.md, FROZEN 2026-12-04).

Arms (one run, the same pinned window and PIT universe):
  A0  today's recipe (the Gate-0 PIT arm; D['wf_signals'] of the run, never refit here)
  A1  identical except the regression target RL / RS = the CURRENT plan's net R (plan_labels below; same features, params, seed, folds, purge, train_q95, tier, cap, ranking)
  A2  report only: binary "the CURRENT plan's first leg (2R) fills before the SL" (objective binary, train_q95 on the predicted probability)
Every arm's signals are scored by the SAME simulator (spot_report.simulate_all, plan CURRENT): the arms differ only in WHICH signals they pick.
Nothing here can reach the bot: no network, no keys, nothing published; XR.STOP_SLIP_R is set per arm and always restored.
"""
import hashlib
import os
import time

import numpy as np
from numba import njit

import exit_research as XR

HOUR_MS = 3_600_000
SL_ATR, MAXB, COST = XR.SL_ATR, XR.MAXB, XR.COST
CURRENT_FR = np.array([f for f, _ in XR.PLANS['CURRENT']], dtype=np.float64)
CURRENT_TP = np.array([m for _, m in XR.PLANS['CURRENT']], dtype=np.float64)
LABEL_FR, LABEL_TP = np.array([1.0]), np.array([4.0])           # today's label (features.labels: one target at 4 ATR) - the alignment check
PINNED_END_MS, STRESS_DEFAULT = 1796169600000, 0.03               # PREREG_S0L section 4 / 5 (the Gate-0 window; the P-series 0.7 stress)
A0_EXPECT = dict(n=2290, n_tol=1, mean=0.1111, mean_tol=0.002)   # PREREG_S0L section 4: the Gate-0 PIT arm, CURRENT, taken, c2 off, unstressed
MIN_DIFF, DD_WORSE_PTS, RET_FRAC, TPM_DROP, WIN_NEED, WORSE_DIFF = 0.02, 1.0, 0.10, 0.30, 6, -0.02
DECISION_RISK, DESC_RISKS = 0.0035, (0.0025, 0.003, 0.0035, 0.005)
BOOT_N, BOOT_BLOCK_H, BOOT_SEED = 2000, 168, 20261204
CAP = 5
N_WINDOWS = 8                                                     # PREREG_S0L criterion 8: the paired windows k = 0..7
EXIT_NAMES = ('SL (no leg filled)', 'all legs filled', 'time exit', 'SL after leg 1')
CUR_SPEC = {'CURRENT': dict(plan='CURRENT', moves=(), tie='pess')}
CLIP_LO, CLIP_MARGIN = -2.0, 0.2                                  # training target clip: (-2, plan max + 0.2) (Ahmed 2026-12-04, PREREG_S0L addendum)


def plan_cap(fr, tp):
    """The training cap of a label plan = its gross max R (every leg filled) + 0.2. Today's label (1 x 4 ATR, SL 2 ATR) -> 2.2; CURRENT -> 2.7."""
    return round(float(np.sum(np.asarray(fr) * np.asarray(tp))) / SL_ATR + CLIP_MARGIN, 6)


A0_CLIP = (CLIP_LO, plan_cap(LABEL_FR, LABEL_TP))                 # = (-2, 2.2), today's recipe unchanged
A1_CLIP = (CLIP_LO, plan_cap(CURRENT_FR, CURRENT_TP))             # = (-2, 2.7)
ARM_CLIP = {'A0': A0_CLIP, 'A1': A1_CLIP, 'A2': A0_CLIP}          # A2's 0/1 target is never touched by either clip


class S0LStop(RuntimeError):
    """A pre-registered stop (the A0 baseline or the label alignment does not reproduce): nothing of A1 is read."""


# ------------------------------------------------------------------------------------------------ the label kernel
@njit(cache=True)
def plan_labels(o, h, l, c, atr, fr, tp, sl_atr, maxb, cost):
    """Per bar i and side: the net R of a multi-leg plan entered at o[i+1] (legs fr[k] at entry +/- tp[k] ATR, SL at entry -/+ sl_atr ATR, SL tested BEFORE any target in the same bar,
    a gap through a level fills at the bar open, the rest closed at the close of bar i+maxb, label cost per side on every leg), the bars held, the exit type
    (0 SL with no leg filled, 1 all legs filled, 2 time exit, 3 SL after leg 1) and Y = 1 if leg 0 filled (before the SL), 0 if the trade ended without it.
    NaN where the bars needed to finish the trade do not exist. Same arithmetic, in the same order, as exit_research.simulate (tested bit for bit)."""
    n = len(c)
    nk = len(fr)
    RL = np.full(n, np.nan); RS = np.full(n, np.nan); HL = np.full(n, np.nan); HS = np.full(n, np.nan)
    EL = np.full(n, np.nan); ES = np.full(n, np.nan); YL = np.full(n, np.nan); YS = np.full(n, np.nan)
    done = np.zeros(nk, np.bool_)
    for i in range(n - 1):
        a = atr[i]
        if np.isnan(a) or a <= 0:
            continue
        e = o[i + 1]
        risk = sl_atr * a
        for s in (1, -1):
            sl = e - s * risk
            for k in range(nk):
                done[k] = False
            rem = 1.0
            banked = 0.0
            fin = False
            ext = -1
            nb = 0
            for m in range(1, maxb + 1):
                j = i + m
                if j >= n:
                    break
                nb = m
                if (l[j] <= sl) if s == 1 else (h[j] >= sl):
                    ex = min(o[j], sl) if s == 1 else max(o[j], sl)
                    banked += rem * (s * (ex - e) - cost * (e + ex) - 0.0) / risk - 0.0 * rem
                    ext = 3 if done[0] else 0
                    fin = True
                    break
                for k in range(nk):
                    lvl = e + s * tp[k] * a
                    if not done[k] and ((h[j] >= lvl) if s == 1 else (l[j] <= lvl)):
                        ex = max(o[j], lvl) if s == 1 else min(o[j], lvl)
                        banked += fr[k] * (s * (ex - e) - cost * (e + ex) - 0.0) / risk
                        rem -= fr[k]
                        done[k] = True
                if rem <= 1e-12:
                    ext = 1
                    fin = True
                    break
                if m >= maxb:
                    banked += rem * (s * (c[j] - e) - cost * (e + c[j]) - 0.0) / risk
                    ext = 2
                    fin = True
                    break
            if not fin:
                continue
            y = 1.0 if done[0] else 0.0
            if s == 1:
                RL[i] = banked; HL[i] = nb; EL[i] = ext; YL[i] = y
            else:
                RS[i] = banked; HS[i] = nb; ES[i] = ext; YS[i] = y
    return RL, RS, HL, HS, EL, ES, YL, YS


def row_labels(D, raw, fr=CURRENT_FR, tp=CURRENT_TP):
    """The plan labels of every row of D (coin cid, open time tms): computed per coin on the raw bars positionally (as features.coin_features does), then picked by open time.
    Returns dict RL, RS, HL, HS, EL, ES, YL, YS (float64, aligned with D's rows; NaN where the coin's bars end before the trade does)."""
    import features as F
    n = len(D['hidx'])
    out = {k: np.full(n, np.nan) for k in ('RL', 'RS', 'HL', 'HS', 'EL', 'ES', 'YL', 'YS')}
    cid = np.asarray(D['cid'])
    for j, s in enumerate(D['coins']):
        rows = np.nonzero(cid == j)[0]
        if not len(rows):
            continue
        a = raw[s]
        t = a[:, 0].astype(np.int64)
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        res = plan_labels(o, hi, lo, cl, atr, np.asarray(fr, np.float64), np.asarray(tp, np.float64), SL_ATR, MAXB, COST)
        pos = np.searchsorted(t, np.asarray(D['tms'])[rows])
        ok = (pos < len(t))
        ok[ok] = t[pos[ok]] == np.asarray(D['tms'])[rows][ok]
        if not ok.all():
            raise S0LStop(f'{s}: {int((~ok).sum())} rows of D have no bar with their open time in the raw array')
        for key, arr in zip(('RL', 'RS', 'HL', 'HS', 'EL', 'ES', 'YL', 'YS'), res):
            out[key][rows] = arr[pos]
    return out


def label_alignment(D, raw):
    """INTEGRITY (S0L-1): the kernel with today's label plan (one leg at 4 ATR) reproduces D's RL / RS / HL / HS on every row (float32, as the build stores them). Returns (ok, n_rows, n_diff)."""
    lab = row_labels(D, raw, LABEL_FR, LABEL_TP)
    bad = 0
    for k in ('RL', 'RS', 'HL', 'HS'):
        bad += int(np.sum(lab[k].astype(np.float32) != np.asarray(D[k])))
    return bad == 0, int(len(D['hidx'])), bad


def arm_dataset(D, lab, target, min_h=None):
    """A shallow copy of D with the A1 / A2 target (no copy of X). Rows whose target is NaN (the trade cannot finish inside the coin's bars: the last hours of the data) are kept in place but
    given an hour index far below the walk-forward start, so they are in no training set and no test fold. Returns (D1, n_dropped)."""
    if target == 'A1':
        yL, yS = lab['RL'], lab['RS']
    elif target == 'A2':
        yL, yS = lab['YL'], lab['YS']
    else:
        raise ValueError(target)
    bad = ~(np.isfinite(yL) & np.isfinite(yS))
    hidx = np.asarray(D['hidx']).copy()
    if min_h is not None and bad.any() and int(hidx[bad].min()) < int(min_h):       # review 2026-12-04: a row without a target inside a training range would shift A1's stride phase
        raise S0LStop(f'{target}: {int((hidx[bad] < int(min_h)).sum())} rows without a finished target lie before the last test fold (hour {int(min_h)}): A1 would not train on the same rows as A0')
    hidx[bad] = -10 ** 9
    D1 = dict(D)
    D1.update(hidx=hidx, RL=np.where(bad, 0.0, yL).astype(np.float32), RS=np.where(bad, 0.0, yS).astype(np.float32),
              HL=np.where(bad, 1.0, lab['HL']).astype(np.float32), HS=np.where(bad, 1.0, lab['HS']).astype(np.float32))
    D1.pop('wf_signals', None)
    return D1, int(bad.sum())


# ------------------------------------------------------------------------------------------------ evaluation of one arm (the same simulator for every arm)
def arm_book(coins, tr, raw, grid0_ms, tier_usd, slip):
    """The CURRENT-plan book (cap 5, one per coin, c2 off) of one arm's walk-forward signals under `slip` R stop slippage. Returns dict(sig, sim, tk)."""
    import spot_report as SRp
    prev = XR.STOP_SLIP_R
    XR.STOP_SLIP_R = float(slip)
    try:
        sig, sims = SRp.simulate_all({'coins': coins, 'wf_signals': tr}, raw, grid0_ms, CUR_SPEC, tier_usd)
    finally:
        XR.STOP_SLIP_R = prev
    sim = sims['CURRENT']
    ix = np.nonzero(np.isfinite(sim['R']))[0]
    tk = ix[XR.portfolio(sig['h'][ix], sig['cid'][ix], sim['hold'][ix], sig['score'][ix], sig['side'][ix], cap=CAP)]
    return dict(sig=sig, sim=sim, tk=tk)


def _day_half(h, grid0_ms):
    ts = (int(grid0_ms) + np.asarray(h, dtype=np.int64) * HOUR_MS) // 1000
    gm = [time.gmtime(int(t)) for t in ts]
    return np.array([int(t) // 86400 for t in ts], dtype=np.int64), np.array([f"{g.tm_year}H{1 if g.tm_mon <= 6 else 2}" for g in gm])


def book_stats(b, grid0_ms, span_h, halves):
    import pit_universe as PU
    import spot_report as SRp
    tk = b['tk']
    R = b['sim']['R'][tk]
    h = b['sig']['h'][tk]
    side = b['sig']['side'][tk]
    day, half = _day_half(h, grid0_ms)
    st = PU.arm_stats(R, day, half, halves)
    base = XR._stats(R)
    cells = SRp.plan_cells(b['sig'], b['sim'], DESC_RISKS, grid0_ms, cap=CAP, c2_modes=('c2_off',))
    return dict(n=int(len(tk)), mean_R=st['mean_R'], se_day=st['se_day'], lb95=st['lb95'], by_half=st['by_half'], halves_pos=st['halves_pos'], halves_n=st['halves_n'],
                win_pct=None if not len(R) else round(base['win'] * 100, 1), pf=None if not len(R) else round(float(base['pf']), 3),
                trades_per_month=round(len(tk) / max(span_h / 730.5, 1e-9), 1),
                long=dict(n=int((side == 1).sum()), mean_R=round(float(R[side == 1].mean()), 4) if (side == 1).any() else None),
                short=dict(n=int((side == -1).sum()), mean_R=round(float(R[side == -1].mean()), 4) if (side == -1).any() else None),
                cells=cells['cells'])


def paired_block_boot(bA, bB, span_h, n=BOOT_N, block=BOOT_BLOCK_H, seed=BOOT_SEED, with_p_le0=False):
    """mean R(A) - mean R(B) of two books' taken trades with both arms resampled on the SAME 7-day calendar blocks (by signal hour), `n` resamples, fixed seed.
    Returns dict(diff, se, t, p, lo95, hi95)."""
    hA, RA = bA['sig']['h'][bA['tk']], bA['sim']['R'][bA['tk']]
    hB, RB = bB['sig']['h'][bB['tk']], bB['sim']['R'][bB['tk']]
    if not len(RA) or not len(RB):
        return dict(diff=None, se=None, t=None, p=None, lo95=None, hi95=None)
    d0 = float(RA.mean() - RB.mean())
    kA, kB = np.asarray(hA) // block, np.asarray(hB) // block
    keys = np.unique(np.r_[kA, kB])
    ia, ib = np.searchsorted(keys, kA), np.searchsorted(keys, kB)
    SA, NA = np.bincount(ia, weights=RA, minlength=len(keys)), np.bincount(ia, minlength=len(keys)).astype(float)
    SB, NB = np.bincount(ib, weights=RB, minlength=len(keys)), np.bincount(ib, minlength=len(keys)).astype(float)
    nb = max(1, int(np.ceil(span_h / block)))
    rng = np.random.default_rng(seed)
    diffs = np.empty(n)
    for r in range(n):
        cnt = np.bincount(rng.integers(0, len(keys), size=nb), minlength=len(keys)).astype(float)
        na, nbb = cnt @ NA, cnt @ NB
        diffs[r] = (cnt @ SA / na if na else np.nan) - (cnt @ SB / nbb if nbb else np.nan)
    diffs = diffs[np.isfinite(diffs)]
    se = float(diffs.std(ddof=1)) if len(diffs) > 1 else float('nan')
    t = d0 / se if se and np.isfinite(se) and se > 0 else float('nan')
    out = dict(diff=round(d0, 4), se=round(se, 4), t=round(t, 3) if np.isfinite(t) else None, p=round(XR.p_two_sided(t), 4) if np.isfinite(t) else None,
               lo95=round(float(np.quantile(diffs, 0.025)), 4), hi95=round(float(np.quantile(diffs, 0.975)), 4))
    if with_p_le0:                                          # one-sided bootstrap p: the share of resampled differences <= 0 (Holm across studies, s0feat.py)
        out['p_le0'] = float((diffs <= 0).mean()) if len(diffs) else None
    return out


def criteria(s1, s0, boot, halves, win_diffs):
    """PREREG_S0L section 5, criteria 1-8 for ONE stress arm. s1 / s0 = book_stats of A1 / A0; win_diffs = the paired A1_k - A0_k over the windows (None = a window where either arm took no trade)."""
    key = f'c2_off|{DECISION_RISK * 100:g}%'
    c1, c0 = s1['cells'][key], s0['cells'][key]
    pos_h = sum(1 for k in halves if s1['by_half'].get(k) is not None and s0['by_half'].get(k) is not None and s1['by_half'][k] - s0['by_half'][k] > 0)
    need_h = XR._need_pos(len(halves))
    dl = None if s1['long']['mean_R'] is None or s0['long']['mean_R'] is None else s1['long']['mean_R'] - s0['long']['mean_R']
    ds = None if s1['short']['mean_R'] is None or s0['short']['mean_R'] is None else s1['short']['mean_R'] - s0['short']['mean_R']
    wpos = sum(1 for d in win_diffs if d is not None and d > 0)
    out = {
        '1 diff >= +0.02 R': boot['diff'] is not None and boot['diff'] >= MIN_DIFF,
        '2 t >= 2 and p < 0.05': boot['t'] is not None and boot['t'] >= 2 and boot['p'] < 0.05,
        '3 MTM maxDD at 0.35 % not worse by > 1 point': c1['maxdd_mtm_pct'] >= c0['maxdd_mtm_pct'] - DD_WORSE_PTS,
        f'4 diff > 0 in >= {need_h} of {len(halves)} half-years': pos_h >= need_h,
        '5 diff not negative on long and on short': (dl is None or dl >= 0) and (ds is None or ds >= 0),
        '6 return at 0.35 % not lower by > 10 % of itself': c1['return_pct'] >= c0['return_pct'] - RET_FRAC * abs(c0['return_pct']),
        '7 trades/month not reduced by > 30 %': s1['trades_per_month'] >= (1 - TPM_DROP) * s0['trades_per_month'],
        f'8 A1_k > A0_k in >= {WIN_NEED} of {len(win_diffs)} windows': len(win_diffs) >= WIN_NEED and wpos >= WIN_NEED,
    }
    detail = dict(halves_pos=pos_h, halves_need=need_h, long_diff=dl, short_diff=ds, windows_pos=wpos, windows_n=len(win_diffs), mtm=(c1['maxdd_mtm_pct'], c0['maxdd_mtm_pct']),
                  ret=(c1['return_pct'], c0['return_pct']), tpm=(s1['trades_per_month'], s0['trades_per_month']))
    return out, detail


def outcome(base_ok, stress_ok, boot_base):
    """PASS (all 8, unstressed AND stressed) / FRAGILE (all 8 unstressed only: not a pass) / WORSE (diff <= -0.02 and t <= -2, unstressed) / NO EVIDENCE."""
    if all(base_ok.values()) and all(stress_ok.values()):
        return 'PASS (a SCREEN pass: challenger in shadow, live change only by Ahmed)'
    if all(base_ok.values()):
        return 'FRAGILE (passes unstressed, fails under the stress): NOT a pass'
    d, t = boot_base['diff'], boot_base['t']
    if d is not None and t is not None and d <= WORSE_DIFF and t <= -2:
        return 'WORSE'
    return 'NO EVIDENCE'


def overlap(b1, b0):
    """Taken trades shared by A1 and A0 (same coin, signal hour and side), only-A1, only-A0, with the mean R of each group (the book's own R)."""
    def keys(b):
        tk = b['tk']
        return {(int(c), int(h), int(s)): float(r) for c, h, s, r in zip(b['sig']['cid'][tk], b['sig']['h'][tk], b['sig']['side'][tk], b['sim']['R'][tk])}
    k1, k0 = keys(b1), keys(b0)
    sh, o1, o0 = k1.keys() & k0.keys(), k1.keys() - k0.keys(), k0.keys() - k1.keys()

    def m(ks, src):
        return (len(ks), round(float(np.mean([src[k] for k in ks])), 4) if ks else None)
    return dict(shared=m(sh, k1), only_A1=m(o1, k1), only_A0=m(o0, k0))


def label_distribution(lab, D1_bad):
    ok = ~D1_bad
    R = np.r_[lab['RL'][ok], lab['RS'][ok]]
    E = np.r_[lab['EL'][ok], lab['ES'][ok]]
    Y = np.r_[lab['YL'][ok], lab['YS'][ok]]
    q = np.quantile(R, (0.05, 0.25, 0.5, 0.75, 0.95)) if len(R) else [np.nan] * 5
    return dict(n=int(len(R)), mean=round(float(R.mean()), 4) if len(R) else None, q05_25_50_75_95=[round(float(x), 3) for x in q],
                exit_share_pct={EXIT_NAMES[k]: round(float((E == k).mean()) * 100, 2) for k in range(4)}, leg1_share_pct=round(float(Y.mean()) * 100, 2) if len(Y) else None)


def _gain_top(gain, feats, k=15):
    if not gain:
        return []
    g = np.asarray(gain, dtype=np.float64)
    share = g / g.sum() if g.sum() > 0 else g
    order = np.argsort(-share)[:k]
    return [(feats[i], round(float(share[i]) * 100, 2)) for i in order]


def input_hash(D):
    hsh = hashlib.sha256()
    for k in ('hidx', 'cid', 'RL', 'RS'):
        hsh.update(np.ascontiguousarray(D[k]).tobytes())
    return hsh.hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ the run
def run_s0l(D, raw, grid0_ms, folds, cfg, tier_usd, stress, wf_fn, wf_shift_fn, halves, n_windows=8, step_h=None, expect=A0_EXPECT, log=print, a0_info=None):
    """The whole S0L step. wf_fn(Dx, params, y_clip) -> (signals, info, gain{'L','S'}) is the walk-forward of the main run's folds; wf_shift_fn(Dx, shift_h, params, y_clip) -> (signals, folds) one shifted window.
    y_clip = ARM_CLIP[arm]: A0 (-2, 2.2) as today, A1 (-2, 2.7) = the CURRENT plan's max + 0.2.
    Returns (results dict, text lines). Raises S0LStop on a failed pre-registered check (the caller prints it; nothing of A1 is read)."""
    import spot_report as SRp
    import train_futures as T
    step_h = SRp.STAB_STEP_H if step_h is None else step_h
    span_h = int(folds[-1][1] - folds[0][0])
    t_start = time.time()
    coins = D['coins']
    out = dict(stress=float(stress), commit=os.getenv('RAILWAY_GIT_COMMIT_SHA', 'local')[:12], input_hash=input_hash(D), halves=list(halves))
    L = [f"S0L - LABEL = THE LIVE CURRENT PLAN (pre-registered, research/PREREG_S0L_LABEL.md, FROZEN 2026-12-04; report only): commit {out['commit']}, input hash {out['input_hash']}, "
         f"{len(D['hidx'])} rows, {len(coins)} coins, {len(folds)} folds; every arm traded by the SAME CURRENT simulator (cap 5, one per coin, c2 off); decision risk {DECISION_RISK * 100:g} %; training target clip A0 {A0_CLIP}, A1 {A1_CLIP} (plan max + 0.2); "
         f"STRESS = {stress:g} R extra stop-market slippage on every stop-loss exit; the stress-adjusted lower bound (lb95 = mean - 1.96 day-block SE) is printed next to every result."]
    # ---- integrity: the label kernel reproduces today's labels on every row; A0 reproduces the Gate-0 PIT arm
    ok_al, n_rows, n_bad = label_alignment(D, raw)
    L.append(f"INTEGRITY S0L-1 (the plan-label kernel with today's label plan reproduces D's RL/RS/HL/HS on every row): {n_rows} rows, {n_bad} differences -> {'OK' if ok_al else 'FAILED'}")
    if not ok_al:
        raise S0LStop('\n'.join(L))
    books = {'A0': {a: arm_book(coins, D['wf_signals'], raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}}
    s0b = book_stats(books['A0']['base'], grid0_ms, span_h, halves)
    if expect:
        ok0 = abs(s0b['n'] - expect['n']) <= expect['n_tol'] and abs(s0b['mean_R'] - expect['mean']) <= expect['mean_tol']
        L.append(f"INTEGRITY S0L-2 (A0 reproduces the Gate-0 PIT arm, CURRENT taken c2 off unstressed: n {expect['n']} +-{expect['n_tol']}, mean R {expect['mean']:+.4f} +-{expect['mean_tol']}): "
                 f"n {s0b['n']}, mean R {s0b['mean_R']:+.4f} -> {'OK' if ok0 else 'FAILED'}")
        if not ok0:
            raise S0LStop('\n'.join(L))
    else:
        L.append('INTEGRITY S0L-2: SKIPPED (tests only)')
    # ---- the arms
    lab = row_labels(D, raw)
    feats = D.get('feats') or []
    arms_sig, arms_info, arms_gain = {'A0': D['wf_signals']}, {'A0': a0_info or []}, {}
    datasets = {}
    for arm in ('A1', 'A2'):
        Dx, n_drop = arm_dataset(D, lab, arm, min_h=int(folds[-1][0]))
        datasets[arm] = (Dx, n_drop)
        params = dict(T.PARAMS, num_threads=cfg['threads'], **({'objective': 'binary'} if arm == 'A2' else {}))
        t0 = time.time()
        arms_sig[arm], arms_info[arm], arms_gain[arm] = wf_fn(Dx, params, ARM_CLIP[arm])
        log(f'  S0L {arm}: walk-forward {int(time.time() - t0)} s, {len(arms_sig[arm]["h"])} signals ({n_drop} rows without a finished target left out)')
        books[arm] = {a: arm_book(coins, arms_sig[arm], raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
    if datasets['A2'][0] is not None:
        datasets['A2'] = (None, datasets['A2'][1])                       # A2 has no windows: free its copy of the index
    stats = {arm: {a: book_stats(books[arm][a], grid0_ms, span_h, halves) for a in ('base', 'stress')} for arm in books}
    boots = {a: paired_block_boot(books['A1'][a], books['A0'][a], span_h) for a in ('base', 'stress')}
    # ---- the paired windows (criterion 8): window 0 = the main walk-forward, windows 1.. = shifted folds, both arms refit on the same folds
    params1 = dict(T.PARAMS, num_threads=cfg['threads'])
    D1 = datasets['A1'][0]
    wins = []
    for k in range(n_windows):
        t0 = time.time()
        if k == 0:
            pair = {'A0': books['A0'], 'A1': books['A1']}
        else:
            pair = {}
            for arm, Dx in (('A0', D), ('A1', D1)):
                trk, _fk = wf_shift_fn(Dx, k * step_h, params1, ARM_CLIP[arm])
                pair[arm] = {a: arm_book(coins, trk, raw, grid0_ms, tier_usd, s) for a, s in (('base', 0.0), ('stress', stress))}
        w = dict(k=k, shift_days=k * step_h / 24.0)
        for a in ('base', 'stress'):
            m1, m0 = (pair[arm][a]['sim']['R'][pair[arm][a]['tk']] for arm in ('A1', 'A0'))
            w[a] = dict(A1=round(float(m1.mean()), 4) if len(m1) else None, A0=round(float(m0.mean()), 4) if len(m0) else None)
            w[a]['diff'] = None if w[a]['A1'] is None or w[a]['A0'] is None else round(w[a]['A1'] - w[a]['A0'], 4)
        w['seconds'] = int(time.time() - t0)
        wins.append(w)
        log(f"  S0L window {k + 1}/{n_windows} (shift {w['shift_days']:g} d): A1 - A0 base {w['base']['diff']}, stress {w['stress']['diff']}, {w['seconds']} s")
    del D1, datasets
    crit = {a: criteria(stats['A1'][a], stats['A0'][a], boots[a], halves, [w[a]['diff'] for w in wins]) for a in ('base', 'stress')}
    verdict = outcome(crit['base'][0], crit['stress'][0], boots['base'])
    wd = [w['base']['diff'] for w in wins if w['base']['diff'] is not None]
    spread = (min(wd), float(np.median(wd)), max(wd)) if wd else (None, None, None)
    noise = boots['base']['diff'] is not None and spread[0] is not None and abs(boots['base']['diff']) < (spread[2] - spread[0])
    out.update(stats=stats, boot=boots, windows=wins, criteria={a: dict(ok=crit[a][0], detail=crit[a][1]) for a in crit}, verdict=verdict, window_spread=spread, refit_noise=bool(noise),
               overlap={a: overlap(books['A1'][a], books['A0'][a]) for a in ('base',)}, label=label_distribution(lab, ~(np.isfinite(lab['RL']) & np.isfinite(lab['RS']))),
               info={k: [dict(fold=i['fold'], signal_rate=i.get('signal_rate'), thr_L=round(float(i['thr_L']), 4), thr_S=round(float(i['thr_S']), 4)) for i in v] for k, v in arms_info.items()},
               gain_top15={arm: _gain_top(_sum_gain(g), feats) for arm, g in (('A0', D.get('wf_gain')), ('A1', arms_gain.get('A1')), ('A2', arms_gain.get('A2')))},
               seconds=int(time.time() - t_start))
    try:
        out['eqstop'] = {arm: SRp.equity_stop_study({'coins': coins, 'wf_signals': arms_sig[arm]}, raw, grid0_ms, folds, tier_usd, stress, halves=halves) for arm in ('A0', 'A1')}
    except Exception as e:  # noqa: BLE001  (descriptive: never stops the verdict)
        out['eqstop'] = {'error': f'{e.__class__.__name__}: {str(e)[:160]}'}
    return out, L + fmt_s0l(out)


def _sum_gain(g):
    if not g:
        return []
    a = [np.asarray(v, dtype=np.float64) for v in g.values() if v is not None and len(v)]
    return (np.sum(a, axis=0) if a else np.zeros(0)).tolist()


# ------------------------------------------------------------------------------------------------ the report
def _f(x, d=3, sign=True):
    return 'n/a' if x is None else (f'{x:+.{d}f}' if sign else f'{x:.{d}f}')


def fmt_s0l(r):
    L = []
    for a in ('base', 'stress'):
        tag = 'unstressed' if a == 'base' else f"STRESS {r['stress']:g} R"
        L.append(f'-- {tag} --')
        for arm in ('A0', 'A1', 'A2'):
            s = r['stats'][arm][a]
            c = s['cells']
            L.append(f"  {arm}{' (report only)' if arm == 'A2' else ''}: n {s['n']}, {s['trades_per_month']} trades/month, mean R {_f(s['mean_R'])}, day-block SE {_f(s['se_day'], 3, False)}, lb95 {_f(s['lb95'])}, "
                     f"win {s['win_pct']} %, PF {s['pf']}, long {s['long']['n']} {_f(s['long']['mean_R'])} / short {s['short']['n']} {_f(s['short']['mean_R'])}, half-years positive {s['halves_pos']}/{s['halves_n']} "
                     + ' '.join(f"{k} {_f(v)}" for k, v in s['by_half'].items()))
            L.append('      ' + ' | '.join(f"risk {k.split('|')[1]}: return {v['return_pct']:+.1f} %, MTM maxDD {v['maxdd_mtm_pct']:.1f} %, worst vs start {v['min_equity_vs_start_pct']:+.1f} %, STOP first {v['stop_first'] or 'never'}"
                                           for k, v in c.items()))
        b = r['boot'][a]
        L.append(f"  A1 - A0: diff {_f(b['diff'], 4)} R, paired 7-day-block bootstrap SE {_f(b['se'], 4, False)}, t {_f(b['t'], 2)}, p {_f(b['p'], 4, False)}, 95 % interval [{_f(b['lo95'], 4)} .. {_f(b['hi95'], 4)}], "
                 f"lb95 of the diff {_f(None if b['diff'] is None or b['se'] is None else b['diff'] - 1.96 * b['se'], 4)}")
        ok, det = r['criteria'][a]['ok'], r['criteria'][a]['detail']
        L.append('  criteria: ' + ' | '.join(f"{k}: {'yes' if v else 'NO'}" for k, v in ok.items()))
        L.append(f"    (half-years positive {det['halves_pos']} need {det['halves_need']}; long diff {_f(det['long_diff'], 4)}, short diff {_f(det['short_diff'], 4)}; MTM maxDD A1 {det['mtm'][0]} vs A0 {det['mtm'][1]}; "
                 f"return A1 {det['ret'][0]} vs A0 {det['ret'][1]}; trades/month A1 {det['tpm'][0]} vs A0 {det['tpm'][1]}; windows A1 > A0 {det['windows_pos']} of {det['windows_n']})")
    L.append('  windows (A1 - A0 mean R, base / stress): ' + ' | '.join(f"k={w['k']}: {_f(w['base']['diff'], 4)} / {_f(w['stress']['diff'], 4)}" for w in r['windows']))
    sp = r['window_spread']
    L.append(f"  refit spread of A1 - A0 over the windows (unstressed): min {_f(sp[0], 4)} / median {_f(sp[1], 4)} / max {_f(sp[2], 4)}"
             + (' -> the difference is NOT distinguishable from refit noise' if r['refit_noise'] else ''))
    s1 = r['stats']['A1']['stress']
    L.append(f"S0L VERDICT: {r['verdict']} | A1 stressed lb95 {_f(s1['lb95'])} (printed, not a criterion; item 10c)")
    o = r['overlap']['base']
    L.append(f"  overlap of the taken trades (unstressed): shared {o['shared'][0]} (mean R {_f(o['shared'][1])}), only A1 {o['only_A1'][0]} ({_f(o['only_A1'][1])}), only A0 {o['only_A0'][0]} ({_f(o['only_A0'][1])})")
    lb = r['label']
    L.append(f"  A1 label (both sides, rows with a finished trade): n {lb['n']}, mean {_f(lb['mean'])}, q05/25/50/75/95 {lb['q05_25_50_75_95']}, exits " + ', '.join(f'{k} {v} %' for k, v in lb['exit_share_pct'].items())
             + f", leg 1 filled {lb['leg1_share_pct']} % (the A2 target)")
    for arm, rows in r['info'].items():
        if rows:
            L.append(f"  {arm} folds (signal rate, thr L / S): " + ' | '.join(f"{i['fold']}: {i['signal_rate']} {i['thr_L']:+.3f}/{i['thr_S']:+.3f}" for i in rows))
    for arm, top in r['gain_top15'].items():
        if top:
            L.append(f"  {arm} gain share top 15 (L + S models summed over folds): " + ', '.join(f'{n} {v} %' for n, v in top))
    eq = r.get('eqstop') or {}
    if 'error' in eq:
        L.append(f"  equity-stop block: NOT AVAILABLE ({eq['error']})")
    else:
        import spot_report as SRp
        for arm, e in eq.items():
            L += [f'  [{arm}] ' + x for x in SRp.fmt_equity_stop(e)[1:]]
    L.append(f"S0L_JSON {{\"verdict\": \"{r['verdict'].split(' ')[0]}\", \"diff\": {r['boot']['base']['diff']}, \"t\": {r['boot']['base']['t']}, \"diff_stress\": {r['boot']['stress']['diff']}, "
             f"\"t_stress\": {r['boot']['stress']['t']}, \"windows_pos\": {r['criteria']['base']['detail']['windows_pos']}, \"seconds\": {r['seconds']}}}")
    return L
