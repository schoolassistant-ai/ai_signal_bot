"""Batch 1 (B1 SL management, B2 macro events, B3 concentration) re-run on the walk-forward of a report-only monthly run (the PIT spot baseline) - RESEARCH ONLY, report only.

research/PREREG_BATCH1_PIT.md: the frozen rules, criteria and Holm families of PREREG_B1 / B2 / B3 are used UNCHANGED (sl_research / macro_research / conc_research are called as they are);
this module only (1) feeds them the run's tier signals and contiguous bars, (2) replaces the futures-era reference numbers by the PIT gates, (3) runs every study twice (base = the frozen
convention, STRESS = extra stop-market slippage on every stop-loss exit) and (4) prints the day-block SE and the 95 % lower bound next to every row. No network, no keys, nothing published.
"""
import time

import numpy as np

import exit_research as XR

HOUR_MS = 3_600_000
STRESS_DEFAULT = 0.03
A0_EXPECT = dict(n=2290, n_tol=1, mean=0.1111, mean_tol=0.002)     # G-PIT-1: the Gate-0 PIT arm (CURRENT taken, c2 off, unstressed)
TABLE_N_TOL, TABLE_MEAN_TOL = 0.005, 0.002                          # G-PIT-2: the stressed baselines vs the same run's decision table
DAYBLOCK_DEMOTES = True                                             # PREREG_BATCH1_PIT 7a (frozen 2026-12-05): a pass with day-block t < 2 is "not robust", not a screen pass
VERDICT_RISK = 0.0025                                               # the frozen verdict risk = exit_research.equity / mtm_maxdd's default (the studies never pass another one)
DESC_RISK = 0.0035                                                  # PREREG_BATCH1_PIT 7c: printed next to the verdict numbers, descriptive only (None = off)
Z95 = 1.96
PASS_WORDS = ('IMPROVEMENT', 'RISK REDUCTION')


class Batch1Stop(RuntimeError):
    pass


def _akey(*arrs):
    import hashlib
    m = hashlib.blake2b(digest_size=16)
    for a in arrs:
        a = np.ascontiguousarray(np.asarray(a, dtype=np.float64))
        m.update(str(a.shape).encode())
        m.update(a.tobytes())
    return m.hexdigest()


class RiskTap:
    """Report only (PREREG_BATCH1_PIT 7c). While installed, every exit_research.equity / mtm_maxdd call a study makes at the verdict risk returns the ORIGINAL result unchanged
    (the verdicts are untouched) and the same call is repeated at `risk` on the same trades, weights and paths; both are recorded by the trade set (entry hours, R) and the weight,
    so a study row is found again from its export (h, R). Nothing a study computes reads these records."""
    NAMES = ('equity', 'mtm_maxdd')

    def __init__(self, risk):
        self.risk = float(risk)
        self.rec = {}
        self._saved = []

    def _put(self, h, R, weight, kind, vals):
        self.rec.setdefault(_akey(h, R), {}).setdefault(None if weight is None else _akey(weight), {})[kind] = vals

    def install(self, modules):
        eq0, mtm0 = XR.equity, XR.mtm_maxdd

        def equity(h, hold, R, risk=VERDICT_RISK, weight=None):
            res = eq0(h, hold, R, risk, weight=weight)
            if risk == VERDICT_RISK:
                self._put(h, R, weight, 'eq', (res, eq0(h, hold, R, self.risk, weight=weight)))
            return res

        def mtm_maxdd(h, hold, R, paths, risk=VERDICT_RISK, weight=None):
            res = mtm0(h, hold, R, paths, risk, weight=weight)
            if risk == VERDICT_RISK:
                self._put(h, R, weight, 'mtm', (res, mtm0(h, hold, R, paths, self.risk, weight=weight)))
            return res
        for mod in modules:
            for nm, fn in (('equity', equity), ('mtm_maxdd', mtm_maxdd)):
                if hasattr(mod, nm):
                    self._saved.append((mod, nm, getattr(mod, nm)))
                    setattr(mod, nm, fn)
        return self

    def remove(self):
        while self._saved:
            mod, nm, fn = self._saved.pop()
            setattr(mod, nm, fn)

    def lookup(self, h, R, w=None):
        """The verdict-risk and `risk` numbers of one row: dict(ret, dd, mtm) per risk, or None. The weight the study used: the export's w if a call used it, else unweighted, else the only one."""
        recs = self.rec.get(_akey(h, R))
        if not recs:
            return None
        wk = None if w is None else _akey(w)
        r = recs.get(wk) if wk in recs else recs.get(None) if None in recs else next(iter(recs.values())) if len(recs) == 1 else None
        if not r or 'eq' not in r:
            return None
        out = {}
        for i, rk in enumerate((VERDICT_RISK, self.risk)):
            (ret, dd) = r['eq'][i]
            out[rk] = dict(ret_pct=round(ret * 100, 2), maxdd_pct=round(dd * 100, 2), mtm_maxdd_pct=round(r['mtm'][i] * 100, 2) if 'mtm' in r else None)
        return out


def _risk_rows(study, ex, tap):
    if tap is None:
        return {}
    out = {}
    for (p, row), e in ex.items():
        h, R = (e['own_h'], e['own_R']) if study == 'B2' and row != 'baseline' else (e['h'], e['R'])
        out[(p, row)] = tap.lookup(h, R, e.get('w'))
    return out


def _fmt_risk(x):
    if not x:
        return 'n/a'
    return ' ; '.join(f"{rk * 100:g} %{' (verdict)' if rk == VERDICT_RISK else ''}: return {v['ret_pct']:+.1f} %, maxDD {v['maxdd_pct']:.1f} %, MTM maxDD "
                      f"{'n/a' if v['mtm_maxdd_pct'] is None else format(v['mtm_maxdd_pct'], '.1f') + ' %'}" for rk, v in x.items())


def densify(a):
    """A spot array (t, o, h, l, c, base vol, quote vol; holes allowed) on a contiguous hourly grid with the futures cache's column 7 = filled flag: a missing hour is a flat bar at the
    previous close with zero volume and flag 1. Returns (dense [n, 8] float64, number of filled bars)."""
    t = a[:, 0].astype(np.int64)
    t0 = int(t[0])
    n = int((int(t[-1]) - t0) // HOUR_MS) + 1
    out = np.zeros((n, 8), dtype=np.float64)
    out[:, 0] = t0 + np.arange(n, dtype=np.int64) * HOUR_MS
    out[:, 7] = 1.0
    idx = (t - t0) // HOUR_MS
    out[idx, 1:7] = a[:, 1:7]
    out[idx, 7] = 0.0
    miss = np.nonzero(out[:, 7] == 1.0)[0]
    for i in miss:                                          # ascending: a run of missing hours carries the last real close forward
        out[i, 1:5] = out[i - 1, 4]
    return out, int(len(miss))


def tier_signals(D, raw, grid0_ms, tier_usd):
    """The run's tier signals that the decision-table simulator can simulate (spot_report.simulate_all's own check: the signal bar exists, 49 bars after it, a positive ATR), so every study sees
    the decision table's signal set. Returns (sig dict h, cid, side, score, vol, hold (label holds), keep mask over the tier signals, mask over ALL walk-forward signals)."""
    import features as F
    tr = D['wf_signals']
    vol = np.asarray(tr['vol'])
    m = vol >= tier_usd
    h, cid = np.asarray(tr['h'])[m], np.asarray(tr['cid'])[m]
    ok = np.zeros(len(h), bool)
    for j in np.unique(cid):
        a = raw[D['coins'][int(j)]]
        t = a[:, 0].astype(np.int64)
        atr = F.rma(F.tr(a[:, 2].astype(np.float64), a[:, 3].astype(np.float64), a[:, 4].astype(np.float64)), 14)
        for k in np.nonzero(cid == j)[0]:
            ts = int(grid0_ms) + int(h[k]) * HOUR_MS
            i = int(np.searchsorted(t, ts))
            ok[k] = i < len(t) and int(t[i]) == ts and i + XR.MAXB + 1 < len(t) and np.isfinite(atr[i]) and atr[i] > 0
    sig = {k: np.asarray(tr[k])[m][ok] for k in ('h', 'cid', 'side', 'score', 'vol', 'hold')}
    full = np.zeros(len(vol), bool)
    full[np.nonzero(m)[0][ok]] = True
    return sig, ok, full | ~m                                   # non-tier signals are kept for the B3 hourly table (it filters the tier itself)


def _day_half(h, grid0_ms):
    ts = (int(grid0_ms) + np.asarray(h, dtype=np.int64) * HOUR_MS) // 1000
    gm = [time.gmtime(int(t)) for t in ts]
    return np.array([int(t) // 86400 for t in ts], dtype=np.int64), np.array([f"{g.tm_year}H{1 if g.tm_mon <= 6 else 2}" for g in gm])


def day_block(x, h, grid0_ms):
    """mean, day-block SE (cluster sums by UTC signal day) and t / lb95 of the values x (R or a paired difference)."""
    import pit_universe as PU
    x = np.asarray(x, dtype=np.float64)
    if not len(x):
        return dict(n=0, mean=None, se=None, t=None, lb95=None)
    day, half = _day_half(h, grid0_ms)
    s = PU.arm_stats(x, day, half)
    se = s['se_day']
    return dict(n=int(len(x)), mean=s['mean_R'], se=se, t=round(s['mean_R'] / se, 2) if se else None, lb95=s['lb95'])


def _check(name, got, ref, n_tol_abs, mean_tol):
    ok = abs(got['n'] - ref['n']) <= n_tol_abs and abs(got['mean'] - ref['mean']) <= mean_tol
    return ok, f"{name}: n {got['n']} (ref {ref['n']} +-{n_tol_abs:g}), mean R {got['mean']:+.4f} (ref {ref['mean']:+.4f} +-{mean_tol}) -> {'OK' if ok else 'FAILED'}"


def _summ(study, ex, grid0_ms):
    """Day-block rows of one study's export: {(plan, row): dict(level=..., diff=...)}."""
    out = {}
    for (p, row), e in ex.items():
        if study == 'B2' and row != 'baseline':
            out[(p, row)] = dict(level=day_block(e['own_R'], e['own_h'], grid0_ms), diff=day_block(e['d'], e['h'], grid0_ms), diff_kind='affected-trade d')
        elif 'd' in e:
            out[(p, row)] = dict(level=day_block(e['R'], e['h'], grid0_ms), diff=day_block(e['d'], e['h'], grid0_ms), diff_kind='paired diff')
        else:
            out[(p, row)] = dict(level=day_block(e['R'], e['h'], grid0_ms), diff=None, diff_kind=None)
    if study == 'B3':                                          # unpaired (the rule re-runs the portfolio): diff = mean(rule) - mean(baseline), SE = sqrt(se_rule^2 + se_base^2), both day-block
        for (p, row), v in out.items():
            b = out.get((p, 'baseline'))
            if row != 'baseline' and b and v['level']['mean'] is not None and b['level']['mean'] is not None:
                se = float(np.hypot(v['level']['se'] or 0.0, b['level']['se'] or 0.0))
                d = v['level']['mean'] - b['level']['mean']
                v['diff'] = dict(n=v['level']['n'], mean=round(d, 4), se=round(se, 4), t=round(d / se, 2) if se else None, lb95=round(d - Z95 * se, 4))
                v['diff_kind'] = 'unpaired diff'
    return out


def _verdicts(study, res):
    if not res or 'baselines' not in res:
        return {}
    return {(p, row): v.get('verdict') for p, b in res['baselines'].items() for row, v in (b.get('rows') or {}).items()}


def _fmt_db(x):
    if not x or x.get('mean') is None:
        return 'n/a'
    return f"n {x['n']}, mean {x['mean']:+.4f}, day-block SE {x['se']:.4f}, t {x['t'] if x['t'] is not None else 'n/a'}, lb95 {x['lb95']:+.4f}"


def run_batch1(D, raw, grid0_ms, span_h, folds, tier_usd, stress, table=None, log=print, guard_fn=None, pit=False, expect=A0_EXPECT, studies=('B1', 'B2', 'B3')):
    """Returns (results, text). Raises Batch1Stop if G-PIT-1 fails (nothing of batch 1 is read then)."""
    import conc_research as CR
    import macro_research as MR
    import signal_dump as SDmp
    import sl_research as SR
    coins = D['coins']
    sig, _ok_tier, keep_all = tier_signals(D, raw, grid0_ms, tier_usd)
    n_tier = int(len(_ok_tier))
    dense, filled = {}, {}

    def loader(cid):
        s = coins[int(cid)]
        if s not in dense:
            dense[s], filled[s] = densify(raw[s])
        return dense[s]
    L = [f"BATCH 1 ON THE RUN'S WALK-FORWARD (B1 / B2 / B3, frozen rules unchanged; research/PREREG_BATCH1_PIT.md; report only): {len(sig['h'])} of {n_tier} tier signals (vol24 >= {tier_usd / 1e6:g}M$; "
         f"{n_tier - len(sig['h'])} dropped: no 49 bars after them / no ATR, as the decision table), bars on a contiguous hourly grid (missing hours = flat filled bars, flagged), "
         f"{'PIT universe' if pit else 'survivor list'}. Two arms: base (the frozen convention; THE VERDICT) and STRESS {stress:g} R extra stop-market slippage on every stop-loss exit (original or moved); "
         "a pass that does not survive the stress is FRAGILE (not a pass). Next to every row: the day-block SE and 95 % lower bound (P-series 0.4), base and stress."]
    tr_all = D['wf_signals']
    tr_b3 = {k: np.asarray(tr_all[k])[keep_all] for k in ('h', 'cid', 'side', 'hold', 'vol', 'score')}
    out = dict(stress=float(stress), n_signals=int(len(sig['h'])), arms={})
    prev = XR.STOP_SLIP_R
    try:
        for arm, slip in (('base', 0.0), ('stress', float(stress))):
            XR.STOP_SLIP_R = slip
            A = dict(results={}, text={}, export={}, gates=[], risk={})
            out['arms'][arm] = A
            for study in studies:
                ex = {}
                t0 = time.time()
                tap = RiskTap(DESC_RISK).install((SR, MR, CR)) if DESC_RISK else None
                try:
                    if study == 'B1':
                        res, text = SR.run_sl_study(sig, loader, grid0_ms, span_h, log=log, guard_fn=guard_fn, regression=None, export=ex)
                    elif study == 'B2':
                        events = MR.load_events()
                        btc = loader(coins.index('BTCUSDT'))
                        if int(btc[-1, 0]) >= MR.COVERED_UNTIL_MS:
                            raise Batch1Stop('the data runs past the event file (a release after its last row is missing): B2 needs a new prereg version')
                        res, text = MR.run_macro_study(sig, loader, btc, events, grid0_ms, span_h, log=log, guard_fn=guard_fn, regression=None, export=ex)
                        text = events['lines'][0] + '\n' + text
                    else:
                        tab, lo = SDmp.hourly_table(D['hidx'], D['V'], folds, tr_b3, tier_usd)
                        tk = XR.portfolio(sig['h'], sig['cid'], sig['hold'], sig['score'], sig['side'])
                        per_hour = all(np.array_equal(np.bincount(sig['h'][tk & (sig['side'] == sd)] - lo, minlength=len(tab['hour'])), tab[key]) for sd, key in ((1, 'entries_long'), (-1, 'entries_short')))
                        g4 = (f"INTEGRITY 4b (same entries PER HOUR and side: the study's label-plan portfolio == the hourly table) -> {'OK' if per_hour else 'FAILED'}; "
                              f"burst hours at X = {CR.X_BURST * 100:g} %: {int(CR.burst_hour_count(tab, CR.X_BURST))} of {len(tab['hour'])}")
                        if not per_hour:
                            raise Batch1Stop(g4)
                        res, text = CR.run_conc_study(sig, tab, lo, loader, grid0_ms, span_h, log=log, guard_fn=guard_fn, regression=None, export=ex)
                        text = g4 + '\n' + text
                    A['results'][study], A['text'][study], A['export'][study] = res, text, _summ(study, ex, grid0_ms)
                    A['risk'][study] = _risk_rows(study, ex, tap)
                except Exception as e:  # noqa: BLE001  (each study isolated)
                    if isinstance(e, Batch1Stop) and study == 'B1':
                        raise
                    A['results'][study], A['text'][study] = None, f'{study}: NOT AVAILABLE ({e.__class__.__name__}: {str(e)[:300]})'
                    continue
                finally:
                    if tap is not None:
                        tap.remove()
                log(f'  batch1 {arm} {study}: {int(time.time() - t0)} s')
                # the PIT gates on this study's baselines
                bl = res.get('baselines') or {}
                if arm == 'base' and expect and 'CURRENT' in bl:
                    ok, line = _check(f'G-PIT-1 {study} CURRENT vs the Gate-0 PIT arm', bl['CURRENT'], expect, expect['n_tol'], expect['mean_tol'])
                    A['gates'].append(line)
                    if not ok:
                        raise Batch1Stop('\n'.join(A['gates']))
                if arm == 'stress' and table and 'plans' in table:
                    for p in ('CURRENT', 'TP1'):
                        if p in bl and p in table['plans']:
                            ref = dict(n=table['plans'][p]['n'], mean=table['plans'][p]['mean_R'])
                            ok, line = _check(f'G-PIT-2 {study} {p} vs this run\'s decision table (stressed)', bl[p], ref, max(1.0, TABLE_N_TOL * ref['n']), TABLE_MEAN_TOL)
                            A['gates'].append(line)
                            if not ok:
                                A['text'][study] = 'STRESS ARM INVALID (G-PIT-2 failed; the numbers below are NOT valid)\n' + A['text'][study]
            if arm == 'base' and not expect:
                A['gates'].append('G-PIT-1: SKIPPED (not the pinned PIT window, or tests)')
    finally:
        XR.STOP_SLIP_R = prev
    out['filled_bars'] = {s: n for s, n in filled.items() if n}
    out['verdicts'] = {}
    for arm in ('base', 'stress'):
        A = out['arms'][arm]
        L.append(f'==== arm {arm if arm == "base" else "STRESS " + format(stress, "g") + " R"} ====')
        L += A['gates']
        for study in studies:
            L.append(A['text'].get(study, f'{study}: not run'))
    L.append(f"filled (missing) hours on the coins the studies read: {sum(out['filled_bars'].values())} on {len(out['filled_bars'])} coins")
    L.append('DAY-BLOCK SE AND LOWER BOUNDS (P-series 0.4; every row, base | STRESS) and the combined verdict:')
    for study in studies:
        vb, vs = _verdicts(study, out['arms']['base']['results'].get(study)), _verdicts(study, out['arms']['stress']['results'].get(study))
        eb, es = out['arms']['base']['export'].get(study, {}), out['arms']['stress']['export'].get(study, {})
        for key in sorted(set(eb) | set(es), key=lambda k: (k[0], k[1] != 'baseline', k[1])):
            b, s = eb.get(key), es.get(key)
            line = f"  {study} {key[0]}/{key[1]}: level base {_fmt_db(b and b['level'])} | STRESS {_fmt_db(s and s['level'])}"
            if b and b.get('diff'):
                line += f" || {b['diff_kind']} base {_fmt_db(b['diff'])} | STRESS {_fmt_db(s and s.get('diff'))}"
            L.append(line)
            if DESC_RISK:
                rb = out['arms']['base']['risk'].get(study, {}).get(key)
                rs = out['arms']['stress']['risk'].get(study, {}).get(key)
                L.append(f"      risk {VERDICT_RISK * 100:g} % (verdict) vs {DESC_RISK * 100:g} % (descriptive, never a verdict): base {_fmt_risk(rb)} | STRESS {_fmt_risk(rs)}")
            if key[1] == 'baseline':
                continue
            v0, v1 = vb.get(key), vs.get(key)
            final = v0 or 'n/a'
            passed = bool(v0) and any(w in v0 for w in PASS_WORDS)
            if passed and not (v1 and any(w in v1 for w in PASS_WORDS)):
                final = f'FRAGILE (base: {v0}; STRESS: {v1}): NOT a pass'
            elif passed and DAYBLOCK_DEMOTES and b and b.get('diff') and (b['diff']['t'] is None or abs(b['diff']['t']) < 2):
                final = f'NOT ROBUST TO DAY CLUSTERING (base: {v0}; day-block t {b["diff"]["t"]}): NOT a screen pass'
            elif passed:
                final = f'{v0} (SCREEN pass: shadow candidate only; live change only by Ahmed)'
            out['verdicts'][f'{study} {key[0]}/{key[1]}'] = final
            L.append(f"    -> {study} {key[0]}/{key[1]}: base verdict {v0} | STRESS verdict {v1} | FINAL {final}")
    for arm in out['arms'].values():                           # the per-trade exports are large: keep only the summaries in the results
        arm.pop('text', None)
        arm['export'] = {st: {f'{k[0]}/{k[1]}': v for k, v in e.items()} for st, e in arm['export'].items()}
        arm['risk'] = {st: {f'{k[0]}/{k[1]}': (None if v is None else {f'{rk * 100:g}%': x for rk, x in v.items()}) for k, v in e.items()} for st, e in arm['risk'].items()}
        arm['results'] = {st: (None if r is None else {k: v for k, v in r.items() if k != 'baselines'} | {'baselines': {p: {kk: vv for kk, vv in b.items() if kk != 'rows'} | {'rows': {rr: {kk: vv for kk, vv in rv.items() if kk in ('verdict', 'mean', 'diff', 'd', 'se', 't', 'holm_p', 'mtm', 'calmar', 'n', 'n_aff')} for rr, rv in (b.get('rows') or {}).items()}} for p, b in (r.get('baselines') or {}).items()}})
                          for st, r in arm['results'].items()}
    return out, '\n'.join(L)
