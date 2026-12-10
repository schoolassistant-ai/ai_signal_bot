"""S0 feature studies (report only), frozen 2026-12-10: research/PREREG_DRAFT_S0_FUNDING.md (S0 + 4 per-coin funding columns) and research/PREREG_DRAFT_S0_NO_MARKET.md
(S0 without the 7 market-wide columns). One job, ONE shared control, Holm across the two. Nothing here is imported by the bot."""
import io
import time
import zipfile

import numpy as np
import pandas as pd

HOUR_MS = 3_600_000
DAY_MS = 86_400_000
FUND_COLS = ('fund_last', 'fund_sum24', 'fund_z30', 'xs_rank_fund')
DROP_COLS = ('btc_ret24', 'btc_ret168', 'btc_d_ema200', 'xs_breadth_ema200', 'xs_mkt_ret24', 'hour', 'dow')
FRESH_MS = DAY_MS                    # no settlement in (T - 24 h, T] = no funding at this row
SNAP_MS = 1000                       # prereg v2: a stamp 1..1000 ms after a full hour counts as that hour (the live bot decides at :01)
Z_MS = 30 * DAY_MS
Z_MIN_N = 30
MIN_RANK = 10
WARM_DAYS = 40                       # funding files from this many days before the data start (30 d z window + slack)
R0_SHUFFLES = 3
R0_TOL = 0.08
R0_SEED = 20261210
ALPHA = 0.025                        # one-sided family level of the Holm step over the two studies
M_STUDIES = 2


class S0FeatStop(RuntimeError):
    """The study cannot run as frozen (missing column, bad data): NEEDS DECISION."""


def parse_funding(raw_bytes):
    """calc_time_ms, funding_interval_hours, last_funding_rate (header optional) -> float64 [n, 3] (time ms, interval h, rate), time ordered, one row per time."""
    rows = {}
    for line in raw_bytes.decode('ascii', 'ignore').splitlines():
        p = line.split(',')
        if len(p) < 3 or not p[0].strip().isdigit():
            continue
        t = float(p[0])
        if t > 1e14:                                     # microseconds
            t //= 1000
        iv = float(p[1])
        if not iv > 0:
            raise S0FeatStop(f'funding: a settlement at {int(t)} has interval {p[1]!r}')
        rows[t] = (iv, float(p[2]))
    return np.array([(t,) + rows[t] for t in sorted(rows)], dtype=np.float64).reshape(-1, 3)


def snap(t):
    """Settlement times as the study compares them: a stamp within SNAP_MS after a full hour is moved back to the hour."""
    t = np.asarray(t).astype(np.int64)
    late = t % HOUR_MS
    return np.where(late <= SNAP_MS, t - late, t)


def read_zip(path):
    with zipfile.ZipFile(path) as z:
        return parse_funding(z.read(z.namelist()[0]))


def contract_columns(s, close_ms):
    """One contract's series s [n, 3] and the row close times -> (fresh bool, fund_last, fund_sum24, fund_z30). Only settlements with time <= the close are used."""
    n = len(close_ms)
    nan = np.full(n, np.nan)
    if s is None or not len(s):
        return np.zeros(n, bool), nan, nan.copy(), nan.copy()
    t, iv, rate = snap(s[:, 0]), s[:, 1], s[:, 2]
    f8 = rate * 8.0 / iv
    hi = np.searchsorted(t, close_ms, side='right')                      # settlements <= close
    lo24 = np.searchsorted(t, close_ms - FRESH_MS, side='right')         # > close - 24 h
    lo30 = np.searchsorted(t, close_ms - Z_MS, side='right')
    fresh = hi > lo24
    last, s24, z = nan.copy(), nan.copy(), nan.copy()
    last[fresh] = f8[hi[fresh] - 1]
    cs = np.r_[0.0, np.cumsum(rate)]
    s24[fresh] = cs[hi[fresh]] - cs[lo24[fresh]]
    cache = {}
    for i in np.nonzero(fresh & (hi - lo30 >= Z_MIN_N))[0]:
        key = (int(lo30[i]), int(hi[i]))
        if key not in cache:
            w = f8[key[0]:key[1]]
            sd = float(w.std())
            cache[key] = (w[-1] - w.mean()) / sd if sd > 1e-12 else np.nan
        z[i] = cache[key]
    return fresh, last, s24, z


def coin_columns(series, grid0_ms, n_h):
    """series: the coin's contracts in preference order. At each hour the FIRST contract with a settlement in (T - 24 h, T] is used. T = the close of hour h."""
    close = int(grid0_ms) + (np.arange(n_h, dtype=np.int64) + 1) * HOUR_MS
    out = [np.full(n_h, np.nan) for _ in range(3)]
    taken = np.zeros(n_h, bool)
    for s in series:
        fresh, *cols = contract_columns(s, close)
        use = fresh & ~taken
        for o, c in zip(out, cols):
            o[use] = c[use]
        taken |= use
    return out


def funding_panel(coins, funding, mapping, raw, member, grid0_ms, n_h):
    """{column: float32[n_coins, n_h]} (rows in the order of `coins` = the cid of D). funding = {contract: [n, 3]}; member = {spot symbol: bool[n]} or None."""
    mats = {c: np.full((len(coins), n_h), np.nan, np.float32) for c in FUND_COLS}
    elig = np.zeros((len(coins), n_h), bool)
    for i, c in enumerate(coins):
        series = [funding[s] for s in mapping.get(c, []) if s in funding]
        last, s24, z = coin_columns(series, grid0_ms, n_h)
        mats['fund_last'][i], mats['fund_sum24'][i], mats['fund_z30'][i] = last, s24, z
        a = raw.get(c)
        if a is None:
            continue
        h = (a[:, 0].astype(np.int64) - int(grid0_ms)) // HOUR_MS
        ok = (h >= 0) & (h < n_h)
        elig[i, h[ok]] = True
        if member is not None:
            m = np.zeros(n_h, bool)
            mk = member.get(c)
            if mk is not None:
                m[:min(n_h, len(mk))] = np.asarray(mk, bool)[:n_h]
            elig[i] &= m
    v = np.where(elig, mats['fund_last'], np.nan)
    cnt = np.isfinite(v).sum(axis=0)
    rank = np.array(pd.DataFrame(v).rank(axis=0, method='average', pct=True).to_numpy())          # a writable copy
    rank[:, cnt < MIN_RANK] = np.nan
    mats['xs_rank_fund'] = rank.astype(np.float32)
    return mats


def augment(D, mats):
    """D2 = D with the 4 funding columns appended to X (D itself is not changed)."""
    cid, h = np.asarray(D['cid'], np.int64), np.asarray(D['hidx'], np.int64)
    n_coin, n_h = mats[FUND_COLS[0]].shape
    if h.min() < 0 or h.max() >= n_h or cid.min() < 0 or cid.max() >= n_coin:
        raise S0FeatStop('funding: a row lies outside the panel')
    n_c = D['X'].shape[1]
    X2 = np.empty((D['X'].shape[0], n_c + len(FUND_COLS)), np.float32)
    X2[:, :n_c] = D['X']
    for i, c in enumerate(FUND_COLS):
        X2[:, n_c + i] = mats[c][cid, h]
    D2 = dict(D)
    D2.pop('Xt', None)
    D2['X'] = X2
    D2['feats'] = list(D['feats']) + list(FUND_COLS)
    return D2


def keep_idx(feats):
    """Column indices of the ablation arm: everything but the 7 market-wide columns, which must all exist."""
    missing = [c for c in DROP_COLS if c not in feats]
    if missing:
        raise S0FeatStop(f'ablation: columns not in the recipe: {missing}')
    return [i for i, f in enumerate(feats) if f not in DROP_COLS]


def halves_of(tms):
    t = pd.to_datetime(np.asarray(tms, np.int64), unit='ms')
    return np.char.add(t.year.to_numpy().astype(str), np.where(t.month.to_numpy() <= 6, 'H1', 'H2'))


def funding_paid_R(book, T, D, funding, mapping, grid0_ms, atrp_col):
    """Mean funding in R over the book's taken trades (negative = paid): -side x sum(raw rates settled after entry up to the exit) / (2 x ATR % at the signal), full size to the final exit."""
    sig, tk = book['sig'], np.asarray(T['tk'], np.int64)
    if not len(tk):
        return None
    n_h = int(np.max(D['hidx'])) + 1
    key = np.asarray(D['cid'], np.int64) * n_h + np.asarray(D['hidx'], np.int64)
    order = np.argsort(key, kind='stable')
    want = np.asarray(sig['cid'], np.int64)[tk] * n_h + np.asarray(sig['h'], np.int64)[tk]
    pos = np.searchsorted(key[order], want)
    rows = order[np.minimum(pos, len(order) - 1)]
    if not np.array_equal(key[rows], want):
        raise S0FeatStop('funding: a taken trade has no row in the matrix')
    atrp = D['X'][rows, atrp_col].astype(np.float64)
    out = []
    for j, i in enumerate(tk):
        h, side, c = int(sig['h'][i]), int(sig['side'][i]), D['coins'][int(sig['cid'][i])]
        entry = int(grid0_ms) + (h + 1) * HOUR_MS
        leave = entry + int(T['hold'][j]) * HOUR_MS
        paid = None                                   # no usable contract at the signal: left out of the mean, not counted as zero
        for s in mapping.get(c, []):
            a = funding.get(s)
            if a is None:
                continue
            t = snap(a[:, 0])
            if not np.any((t > entry - FRESH_MS) & (t <= entry)):
                continue
            paid = float(a[(t > entry) & (t <= leave), 2].sum())
            break
        if paid is not None and atrp[j] > 0:
            out.append(-side * paid / (2.0 * atrp[j]))
    return float(np.mean(out)) if out else None


def run_study(D, D2, ctx, raw, grid0_ms, folds, tier_usd, stress, wf_ctl, wf_fund, wf_abl, wf_shuf, halves, fut, n_windows, step_h, seeds, funding=None, mapping=None, log=print):
    """The two paired studies against one control. wf_*(shift_h, seed, keep, s_gate) -> (signals, folds); wf_shuf(i) -> a wf_fn on D2 with shuffled targets. Returns (lines, res)."""
    import brain as BR
    import exit_research as XR
    import pseries_research as PS
    import s0l_research as S0
    import s1rm1_research as S1
    t_start = time.time()
    span_h = int(folds[-1][1] - folds[0][0])
    arms = dict(funding=(D2, wf_fund), ablation=(D, wf_abl))
    win = {a: {sd: [] for sd in seeds} for a in arms}
    keep = {}
    for sd in seeds:
        for k in range(n_windows):
            t0 = time.time()
            built = {'control': BR.build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_ctl, fut, step_h)}
            for name, (data, wf) in arms.items():
                built[name] = BR.build_window(k, sd, ctx, data, raw, grid0_ms, tier_usd, stress, wf, fut, step_h)
            cc = built['control']
            for name in arms:
                d = {}
                for a in ('base', 'stress'):
                    ra = built[name]['books'][a]['sim']['R'][built[name]['books'][a]['tk']]
                    rc = cc['books'][a]['sim']['R'][cc['books'][a]['tk']]
                    d[a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
                win[name][sd].append(d)
            if k == 0 and sd == seeds[0]:
                keep = {n: dict(books=b['books'], T=b.get('T')) for n, b in built.items()}
            del built, cc
            log(f"  S0FEAT seed {sd} window {k + 1}/{n_windows}: " + ' | '.join(f"{n} diff base {win[n][sd][-1]['base']} stress {win[n][sd][-1]['stress']}" for n in arms) + f' | {time.time() - t0:.0f} s')
    halves = list(halves)
    boots, pone = {}, {}
    for name in arms:
        boots[name] = {a: S0.paired_block_boot(keep[name]['books'][a], keep['control']['books'][a], span_h, seed=S1.BOOT_SEED, with_p_le0=True) for a in ('base', 'stress')}
        ps = [boots[name][a].get('p_le0') for a in ('base', 'stress')]
        pone[name] = 1.0 if any(p is None for p in ps) else max(ps)
    r0, r0_lines = [], []
    for i in range(R0_SHUFFLES):
        cs = BR.build_window(0, seeds[0], ctx, D2, raw, grid0_ms, tier_usd, stress, wf_shuf(i), fut, step_h)
        d = S0.paired_block_boot(cs['books']['base'], keep['control']['books']['base'], span_h, seed=S1.BOOT_SEED)
        tol = max(R0_TOL, 3 * (d['se'] or 0.0))
        r0.append(d['diff'] is not None and d['diff'] <= tol)
        r0_lines.append(f"  R-0 shuffled-target refit {i + 1}/{R0_SHUFFLES}: arm(shuffled) - control {d['diff']} (SE {d['se']}), tolerance {tol:.4f} -> {'OK' if r0[-1] else 'FAILED (a leak?)'}")
        del cs
    r0_ok = all(r0)
    if not r0_ok:
        pone['funding'] = 1.0                              # a stopped study still counts as one of the two, but its p cannot reject
    adj, rej = XR.holm([pone[n] for n in arms], alpha=ALPHA)
    holm = {n: (adj[i], rej[i]) for i, n in enumerate(arms)}
    L = [f'S0 FEATURE STUDIES (report only; PREREG_DRAFT_S0_FUNDING + PREREG_DRAFT_S0_NO_MARKET, frozen 2026-12-10): one control, F0x (PIT + exclusion), {n_windows} windows x seeds '
         f'{", ".join(map(str, seeds))}, stress {stress:g} R; full walk-forward span of window 0 / seed 7 for the paired gate; Holm over {M_STUDIES} studies at {ALPHA} one-sided']
    hy = halves_of(D['tms'])
    for i, c in enumerate(FUND_COLS):
        col = D2['X'][:, len(D['feats']) + i] if 'X' in D2 else np.zeros(0)
        if len(col) == len(hy):
            L.append(f'  NaN share of {c} by half-year: ' + ', '.join(f'{h} {float(np.isnan(col[hy == h]).mean()):.1%}' for h in sorted(set(hy))))
    res = dict(r0=r0, holm={n: dict(p=pone[n], p_adj=holm[n][0], reject=bool(holm[n][1])) for n in arms}, boot=boots, windows={n: {str(sd): win[n][sd] for sd in seeds} for n in arms}, verdict={})
    for name in arms:
        label = 'S0 + FUNDING' if name == 'funding' else 'S0 WITHOUT MARKET-WIDE COLUMNS'
        L.append(f'  == {label} ==')
        mean7 = {a: [x[a] for x in win[name][seeds[0]]] for a in ('base', 'stress')}
        cons = {}
        for sd in seeds:
            v = [x['base'] for x in win[name][sd] if x['base'] is not None]
            cons[sd] = float(np.mean(v)) if v else None
        seed_ok = cons[seeds[0]] is not None and all(cons.get(x) is not None and np.sign(cons[x]) == np.sign(cons[seeds[0]]) for x in seeds[1:])
        ci, ok_books = {}, True
        for a in ('base', 'stress'):
            sa = S1.book_stats(keep[name]['books'][a], grid0_ms, span_h, halves)
            sc = S1.book_stats(keep['control']['books'][a], grid0_ms, span_h, halves)
            if sa is None or sc is None:
                ok_books = False
                break
            b = boots[name][a]
            crit, _x = PS.crit_imp(sa, sc, b, 1.0, halves, [None if d is None else round(d, 4) for d in mean7[a]])
            for key in [k for k in crit if k.startswith('ii ') or k.startswith('vi return')]:        # replaced / not in the frozen list
                del crit[key]
            crit['ii lb95 of the paired difference > 0 and Holm over the two studies'] = b['lo95'] is not None and b['lo95'] > 0 and bool(holm[name][1])
            crit["seeds 11 / 13: the 8-window mean difference has seed 7's sign"] = seed_ok
            ci[a] = crit
            L.append(f"  {a}: arm mean R {sa['mean_R']:+.4f} (n {sa['n']}, lb95 {sa['lb95']:+.4f}) vs control {sc['mean_R']:+.4f} (n {sc['n']}, lb95 {sc['lb95']:+.4f}); paired diff {b['diff']} "
                     f"(SE {b['se']}, t {b['t']}, lb95 {b['lo95']}, hi95 {b['hi95']}, p(diff<=0) {b.get('p_le0')})")
            L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit.items()))
            L.append(f"    mean R by half-year, arm / control: " + ' '.join(f"{h} " + '/'.join('n/a' if x['by_half'].get(h) is None else format(x['by_half'][h], '+.3f') for x in (sa, sc)) for h in halves))
            L.append(f"    long / short n: arm {sa['long']['n']} / {sa['short']['n']}, control {sc['long']['n']} / {sc['short']['n']}; mean R by half-year arm - control: "
                     + ' '.join(f"{h} {'n/a' if sa['by_half'].get(h) is None or sc['by_half'].get(h) is None else format(sa['by_half'][h] - sc['by_half'][h], '+.3f')}" for h in halves))
        if not ok_books:
            L.append(f'{label} VERDICT: IMPROVEMENT NO TRADE')
            res['verdict'][name] = 'NO TRADE'
            continue
        L.append(f'  Holm: p {pone[name]:.4f}, adjusted {holm[name][0]:.4f} -> {"rejects" if holm[name][1] else "does not reject"}')
        for sd in seeds:
            L.append(f"  seed {sd} per window (arm - control mean R, base): " + ' '.join('n/a' if x['base'] is None else f"{x['base']:+.4f}" for x in win[name][sd]))
        L.append(f"  per window seed {seeds[0]} (stress): " + ' '.join('n/a' if x['stress'] is None else f"{x['stress']:+.4f}" for x in win[name][seeds[0]]))
        v = PS.verdict('imp', ci['base'], ci['stress'], boots[name]['base'])
        verdict = 'PASS' if v.startswith('PASS') else v.split(' (')[0]
        if name == 'funding':
            L += r0_lines
            if not r0_ok:
                verdict = 'STOP (R-0 failed: NEEDS DECISION)'
        elif not r0_ok:
            L.append('  WARNING: the funding arm failed R-0, the check of the shared evaluation path: read this verdict as unconfirmed (NEEDS DECISION)')
        res['verdict'][name] = verdict
        L.append(f'{label} VERDICT: IMPROVEMENT {verdict}')
    if funding is not None and 'atrp' in D['feats']:
        col = list(D['feats']).index('atrp')
        for name in ('control', 'funding', 'ablation'):
            if keep[name].get('T') is not None:
                v = funding_paid_R(keep[name]['books']['base'], keep[name]['T'], D, funding, mapping, grid0_ms, col)
                L.append(f"  report only: mean funding per trade, {name}: {'n/a' if v is None else format(v, '+.4f')} R (negative = paid; not charged in any R above)")
    res['seconds'] = int(time.time() - t_start)
    return L, res
