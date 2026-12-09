"""G-PANEL (PREREG_DRAFT_S0_BTC_PANEL.md, Ahmed 2026-12-08 / 2026-12-09): 12 market-level columns appended to S0's feature matrix, and the paired study arm (S0 + G-PANEL) vs
the control (the same S0 recipe without them, same windows and seeds). RESEARCH ONLY (report only, never imported by the bot, no network, no keys).

Every column is as of the CLOSE of hour h (the same convention as btc_ret24 / btc_ret168 of features.btc_frame): it uses bars whose open time is <= h; the daily EMAs use COMPLETED UTC
days only (the day of h is excluded); the breadth uses the point-in-time members at h (no survivor). The columns are market-level: identical for every coin in the hour."""
import time

import numpy as np

HOUR_MS, DAY_MS = 3_600_000, 86_400_000
BTC, ETH = 'BTCUSDT', 'ETHUSDT'
PANEL_COLS = ('btc_ret1', 'btc_ret2', 'btc_ret6', 'btc_d_ema50d', 'btc_d_ema200d',
              'eth_ret1', 'eth_ret2', 'eth_ret6', 'eth_ret24', 'eth_ret168',
              'xs_up1', 'xs_up4')
MIN_BREADTH = 10                                   # fewer eligible coins in the hour -> the breadth is NaN
R0_SHUFFLES = 3                                    # R-0: three shuffled-target refits of the arm (window 0 / seed 7)
R0_TOL = 0.08                                      # tolerance max(R0_TOL, 3 x block SE) on the mean-R difference arm(shuffled) - control


class GPanelStop(RuntimeError):
    pass


def grid_close(a, grid0_ms, n_h):
    """Hourly close of one coin on the grid (NaN where the coin has no bar). a = raw array [time_ms, o, h, l, c, ...]."""
    out = np.full(n_h, np.nan)
    hh = (np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS
    ok = (hh >= 0) & (hh < n_h)
    out[hh[ok]] = np.asarray(a[:, 4], dtype=np.float64)[ok]
    return out


def ret_pct(c, k):
    """(close(h) / close(h - k) - 1) * 100; NaN for the first k hours and wherever either close is missing."""
    out = np.full(len(c), np.nan)
    if len(c) > k:
        with np.errstate(invalid='ignore', divide='ignore'):
            out[k:] = (c[k:] / c[:-k] - 1.0) * 100.0
    return out


def ema_days(x, n):
    """EMA (alpha 2 / (n + 1)) of a daily series; NaN gaps carry the last value; NaN until n days exist (the same rule as brain._ema_days)."""
    out = np.full(len(x), np.nan)
    a, v, seen = 2.0 / (n + 1), np.nan, 0
    for i, xi in enumerate(x):
        if np.isfinite(xi):
            v = xi if not np.isfinite(v) else a * xi + (1 - a) * v
            seen += 1
        if seen >= n:
            out[i] = v
    return out


def daily_ema_prev(c, grid0_ms, n):
    """For every hour h: the EMA_n of the daily closes (last close of each UTC day) of the COMPLETED days before the day of h; NaN while fewer than n completed days exist."""
    n_h = len(c)
    day = (int(grid0_ms) + np.arange(n_h, dtype=np.int64) * HOUR_MS) // DAY_MS
    d = day - day[0]
    n_d = int(d[-1]) + 1
    close_d = np.full(n_d, np.nan)
    for h in range(n_h):                           # ascending: the last finite close of the day stays
        if np.isfinite(c[h]):
            close_d[d[h]] = c[h]
    e = ema_days(close_d, n)
    prev = np.full(n_h, np.nan)
    m = d >= 1
    prev[m] = e[d[m] - 1]
    return prev


def breadth(raw, member, grid0_ms, n_h, tier_usd, ks=(1, 4)):
    """{k: share of the eligible coins whose own k-hour return is > 0}: a coin is eligible at hour h when it is a PIT member at h, has real bars at h and h - k and its 24 h quote volume
    (sum of raw column 6 over the 24 grid hours up to h) is >= tier_usd. NaN where fewer than MIN_BREADTH coins are eligible. member = {symbol: bool[n_hours]} or None (every coin with a bar)."""
    up = {k: np.zeros(n_h) for k in ks}
    cnt = {k: np.zeros(n_h) for k in ks}
    for s, a in raw.items():
        c = grid_close(a, grid0_ms, n_h)
        v = np.zeros(n_h)
        hh = (np.asarray(a[:, 0], dtype=np.int64) - int(grid0_ms)) // HOUR_MS
        ok = (hh >= 0) & (hh < n_h)
        v[hh[ok]] = np.nan_to_num(np.asarray(a[:, 6], dtype=np.float64)[ok])
        cs = np.cumsum(v)
        v24 = cs - np.r_[np.zeros(24), cs[:-24]] if n_h > 24 else cs.copy()
        mk = np.ones(n_h, bool) if member is None else np.zeros(n_h, bool)
        if member is not None:
            m = member.get(s)
            if m is not None:
                mk[:min(len(m), n_h)] = np.asarray(m, bool)[:n_h]
        el = mk & np.isfinite(c) & (v24 >= tier_usd)
        for k in ks:
            r = np.full(n_h, np.nan)
            with np.errstate(invalid='ignore', divide='ignore'):
                r[k:] = c[k:] / c[:-k] - 1.0
            good = el & np.isfinite(r)
            cnt[k][good] += 1.0
            up[k][good & (r > 0)] += 1.0
    out = {}
    for k in ks:
        with np.errstate(invalid='ignore', divide='ignore'):
            sh = up[k] / cnt[k]
        sh[cnt[k] < MIN_BREADTH] = np.nan
        out[k] = sh
    return out


def panel_hourly(raw, grid0_ms, n_h, member, tier_usd):
    """{column: float64[n_h]} for the 12 G-PANEL columns (returns in %, EMA distances in %, breadth as a share 0..1). Raises GPanelStop when BTC or ETH is missing."""
    for s in (BTC, ETH):
        if s not in raw:
            raise GPanelStop(f'G-PANEL: {s} is not in the downloaded data')
    bc, ec = grid_close(raw[BTC], grid0_ms, n_h), grid_close(raw[ETH], grid0_ms, n_h)
    out = {}
    for k in (1, 2, 6):
        out[f'btc_ret{k}'] = ret_pct(bc, k)
    for n in (50, 200):
        e = daily_ema_prev(bc, grid0_ms, n)
        with np.errstate(invalid='ignore', divide='ignore'):
            out[f'btc_d_ema{n}d'] = (bc / e - 1.0) * 100.0
    for k in (1, 2, 6, 24, 168):
        out[f'eth_ret{k}'] = ret_pct(ec, k)
    b = breadth(raw, member, grid0_ms, n_h, tier_usd)
    out['xs_up1'], out['xs_up4'] = b[1], b[4]
    return {k: out[k] for k in PANEL_COLS}


def augment(D, panel):
    """D2 = D with the panel columns appended to X (rows keep their order; every row gets its hour's value). D itself is not changed (shared arrays are not copied)."""
    hidx = np.asarray(D['hidx'], dtype=np.int64)
    n_h = len(next(iter(panel.values())))
    if hidx.max() >= n_h or hidx.min() < 0:
        raise GPanelStop(f'G-PANEL: a row hour ({hidx.min()}..{hidx.max()}) lies outside the panel (0..{n_h - 1})')
    n_c = D['X'].shape[1]
    X2 = np.empty((D['X'].shape[0], n_c + len(PANEL_COLS)), np.float32)         # one allocation, filled column by column (no float64 stack)
    X2[:, :n_c] = D['X']
    for i, c in enumerate(PANEL_COLS):
        X2[:, n_c + i] = panel[c][hidx]
    D2 = dict(D)
    D2.pop('Xt', None)                                                          # the live-tail matrix has the old column count; nothing in the walk-forward reads it
    D2['X'] = X2
    D2['feats'] = list(D['feats']) + list(PANEL_COLS)
    return D2


def gain_share(gain, n_base):
    """{side: share of the total gain that falls on the G-PANEL columns (the last len(PANEL_COLS) columns)} from the walk-forward gain dict."""
    out = {}
    for side, g in (gain or {}).items():
        g = np.asarray(g, dtype=np.float64)
        tot = float(g.sum())
        out[side] = None if tot <= 0 or len(g) < n_base + len(PANEL_COLS) else round(float(g[n_base:].sum()) / tot, 4)
    return out


def run_gpanel(D, D2, ctx, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, wf_arm, wf_shuf, halves, fut, n_windows, step_h, seeds, gain_arm=None, log=print):
    """The paired study. wf_ctl / wf_arm(shift_h, seed, keep, s_gate) -> (signals, folds) on D / D2; wf_shuf(i) -> a wf_fn on D2 with shuffled targets (i = 0..R0_SHUFFLES - 1).
    Returns (lines, res)."""
    import brain as BR
    import pseries_research as PS
    import s0l_research as S0
    import s1rm1_research as S1
    t_start = time.time()
    span_h = int(folds[-1][1] - folds[0][0])
    win = {sd: [] for sd in seeds}
    keep = {}
    for sd in seeds:
        for k in range(n_windows):
            t0 = time.time()
            cc = BR.build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_ctl, fut, step_h)
            ca = BR.build_window(k, sd, ctx, D2, raw, grid0_ms, tier_usd, stress, wf_arm, fut, step_h)
            d = {}
            for a in ('base', 'stress'):
                ra, rc = ca['books'][a]['sim']['R'][ca['books'][a]['tk']], cc['books'][a]['sim']['R'][cc['books'][a]['tk']]
                d[a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
            win[sd].append(d)
            if k == 0 and sd == seeds[0]:
                keep = dict(ctl=cc['books'], arm=ca['books'])
            del cc, ca
            log(f"  G-PANEL seed {sd} window {k + 1}/{n_windows}: diff base {win[sd][-1]['base']} stress {win[sd][-1]['stress']} | {time.time() - t0:.0f} s")
    halves = list(halves)
    nan_sh = {c: float(np.isnan(D2['X'][:, len(D['feats']) + i]).mean()) for i, c in enumerate(PANEL_COLS) if c in ('btc_d_ema200d', 'btc_d_ema50d')} if 'X' in D2 else {}
    L = [f'G-PANEL (report only; PREREG_DRAFT_S0_BTC_PANEL): S0 + {len(PANEL_COLS)} market columns ({", ".join(PANEL_COLS)}) vs the same recipe refitted WITHOUT them; F0x (PIT + exclusion), '
         f'{n_windows} windows x seeds {", ".join(map(str, seeds))}, stress {stress:g} R; full walk-forward span of window 0 / seed 7 for the paired gate']
    ci, bt, st = {}, {}, {}
    L.append('  NaN share of the daily-EMA columns over the training rows (the early rows have no 200 completed days yet): ' + ', '.join(f'{c} {v:.1%}' for c, v in nan_sh.items()))
    for a in ('base', 'stress'):
        A, C = keep['arm'][a], keep['ctl'][a]
        st[a] = (S1.book_stats(A, grid0_ms, span_h, halves), S1.book_stats(C, grid0_ms, span_h, halves))
        bt[a] = S0.paired_block_boot(A, C, span_h, seed=S1.BOOT_SEED)
    mean7 = {a: [x[a] for x in win[seeds[0]]] for a in ('base', 'stress')}
    cons = {}
    for sd in seeds:
        v = [x['base'] for x in win[sd] if x['base'] is not None]
        cons[sd] = float(np.mean(v)) if v else None
    seed_ok = cons[seeds[0]] is not None and all(cons.get(x) is not None and np.sign(cons[x]) == np.sign(cons[seeds[0]]) for x in seeds[1:])
    for a in ('base', 'stress'):
        sa, sc = st[a]
        if sa is None or sc is None:
            L.append(f'  {a}: no trade in one of the books')
            return L, dict(verdict='NO TRADE')
        crit, _x = PS.crit_imp(sa, sc, bt[a], 1.0, halves, [None if d is None else round(d, 4) for d in mean7[a]])
        for key in [k for k in crit if k.startswith('ii ')]:
            del crit[key]
        for key in [k for k in crit if k.startswith('vi return')]:               # crit_imp's return criterion is not in the prereg list: dropped so the gate is exactly the frozen text
            del crit[key]
        crit['ii lb95 of the paired difference > 0 (7-day block bootstrap)'] = bt[a]['lo95'] is not None and bt[a]['lo95'] > 0
        crit["seeds 11 / 13: the 8-window mean difference has seed 7's sign"] = seed_ok
        ci[a] = crit
        b = bt[a]
        L.append(f"  {a}: arm mean R {sa['mean_R']:+.4f} (n {sa['n']}, lb95 {sa['lb95']:+.4f}) vs control {sc['mean_R']:+.4f} (n {sc['n']}, lb95 {sc['lb95']:+.4f}); paired diff {b['diff']} "
                 f"(SE {b['se']}, t {b['t']}, lb95 {b['lo95']}, hi95 {b['hi95']})")
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit.items()))
    for sd in seeds:
        L.append(f"  seed {sd} per window (arm - control mean R, base): " + ' '.join('n/a' if x['base'] is None else f"{x['base']:+.4f}" for x in win[sd]))
    L.append(f"  per window seed {seeds[0]} (stress): " + ' '.join('n/a' if x['stress'] is None else f"{x['stress']:+.4f}" for x in win[seeds[0]]))
    if gain_arm:
        gs = gain_share(gain_arm, len(D['feats']))
        L.append(f"  report only: share of the total gain on the {len(PANEL_COLS)} G-PANEL columns (all arm fits, summed): long model {gs.get('L')}, short model {gs.get('S')}")
    v = PS.verdict('imp', ci['base'], ci['stress'], bt['base'])
    verdict = 'PASS' if v.startswith('PASS') else v.split(' (')[0]
    # R-0: the arm refitted on SHUFFLED targets must not beat the control (a leak in the columns would)
    r0 = []
    for i in range(R0_SHUFFLES):
        cs = BR.build_window(0, seeds[0], ctx, D2, raw, grid0_ms, tier_usd, stress, wf_shuf(i), fut, step_h)
        bk = cs['books']['base']
        d = S0.paired_block_boot(bk, keep['ctl']['base'], span_h, seed=S1.BOOT_SEED)
        tol = max(R0_TOL, 3 * (d['se'] or 0.0))
        r0.append(dict(diff=d['diff'], se=d['se'], tol=round(tol, 4), ok=d['diff'] is not None and d['diff'] <= tol))
        L.append(f"  R-0 shuffled-target refit {i + 1}/{R0_SHUFFLES}: arm(shuffled) - control {d['diff']} (SE {d['se']}), tolerance {tol:.4f} -> {'OK' if r0[-1]['ok'] else 'FAILED (a leak?)'}")
        del cs
    if not all(x['ok'] for x in r0):
        verdict = 'STOP (R-0 failed: NEEDS DECISION)'
    L.append(f'G-PANEL VERDICT: IMPROVEMENT {verdict}')
    return L, dict(verdict=verdict, boot=bt, windows={str(sd): win[sd] for sd in seeds}, r0=r0, seconds=int(time.time() - t_start))
