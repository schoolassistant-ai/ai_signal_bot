"""Windowed-feature parity study (report only; Lane Q's L2, Lane A's live parity check 2026-12-09). The trainer computes every feature on a coin's FULL history; the live bot computes
them on the last WINDOW_BARS candles (config.WINDOW_BARS = 2500). For a random sample of training rows (coin, hour) the features are recomputed on a window of the last W bars ending at
that hour (the BTC frame cut the same way) and compared with the training row; the champion's L / S models then score both versions of the row (the cross-sectional columns are kept from
the training row: they do not depend on the window). RESEARCH ONLY: nothing is trained, written or published; never imported by the bot."""
import time

import numpy as np

HOUR_MS = 3_600_000
WINDOWS = (1500, 2500, 4000)                       # 2500 = live today; 1500 = the case Lane A saw differ; 4000 = would a longer window converge
N_ROWS = 600
SEED = 20261209
REL_TOL = 1e-3                                     # a feature "differs" when |window - full| / max(1, |full|) > 1e-3
MATERIAL_DP = 0.02                                 # a score difference worth a line: |p_window - p_full| > 0.02 (the champion thresholds are 0.18 / 0.24)


def sample_rows(D, raw, min_bars, n, seed):
    """Random training rows (coin, bar index k in raw, row index in D) with at least `min_bars` + 1 bars of history, spread over the whole span and over the coins."""
    rng = np.random.default_rng(seed)
    coins = D['coins']
    idx = []
    cid = np.asarray(D['cid'])
    tms = np.asarray(D['tms'])
    order = rng.permutation(len(cid))
    per_coin = {}
    cap = max(3, 2 * n // max(len(coins), 1))
    for r in order:
        j = int(cid[r])
        if per_coin.get(j, 0) >= cap:
            continue
        a = raw[coins[j]]
        k = int(np.searchsorted(a[:, 0], int(tms[r])))
        if k >= len(a) or int(a[k, 0]) != int(tms[r]) or k < min_bars:
            continue
        per_coin[j] = per_coin.get(j, 0) + 1
        idx.append((j, k, int(r)))
        if len(idx) >= n:
            break
    return idx


def run_parity(D, raw, champion=None, windows=WINDOWS, n_rows=N_ROWS, seed=SEED, log=print, clock=time.time):
    """-> (lines, result dict). D = the job's dataset (X in feature order D['feats'], cid, tms); champion = monthly_job.load_champion() or None (then no score comparison)."""
    import features as F
    from monthly_job import BTC, to_frame
    t0 = clock()
    feats = list(D['feats'])
    base = [f for f in feats if f not in F.XS_FEATURES]
    bi = [feats.index(f) for f in base]
    rows = sample_rows(D, raw, max(windows), n_rows, seed)
    if not rows:
        return ['WINDOW PARITY: NOT RUN - no training row with enough history'], dict(rows=0)
    btc = raw[BTC]
    stats = {w: {f: [] for f in base} for w in windows}
    dp = {w: dict(L=[], S=[], flipL=0, flipS=0) for w in windows}
    can_score = champion is not None and list(champion['meta']['features']) == feats
    thrL, thrS = (float(champion['meta']['thr_L']), float(champion['meta']['thr_S'])) if can_score else (None, None)
    X_full = np.asarray(D['X'][[r for _, _, r in rows]], dtype=np.float64)
    pL0 = champion['L'].predict(X_full.astype(np.float32)) if can_score else None
    pS0 = champion['S'].predict(X_full.astype(np.float32)) if can_score else None
    for n, (j, k, r) in enumerate(rows):
        a = raw[D['coins'][j]]
        t_star = int(a[k, 0])
        bt_all = btc[btc[:, 0] <= t_star]
        for w in windows:
            win = F.coin_features(to_frame(a[k - w + 1:k + 1]), F.btc_frame(to_frame(bt_all[-w:])), with_labels=False)
            last = win.iloc[-1]
            xw = X_full[n].copy()
            for f, c in zip(base, bi):
                v, u = float(X_full[n, c]), float(last[f])
                if np.isfinite(v) and np.isfinite(u):
                    stats[w][f].append(abs(u - v) / max(1.0, abs(v)))
                elif np.isfinite(v) != np.isfinite(u):
                    stats[w][f].append(np.inf)                          # defined in one version only
                xw[c] = u if np.isfinite(u) else np.nan
            if can_score:
                xa = xw.astype(np.float32)[None, :]
                pl, ps = float(champion['L'].predict(xa)[0]), float(champion['S'].predict(xa)[0])
                dp[w]['L'].append(abs(pl - pL0[n]))
                dp[w]['S'].append(abs(ps - pS0[n]))
                dp[w]['flipL'] += int((pl >= thrL) != (pL0[n] >= thrL))
                dp[w]['flipS'] += int((ps >= thrS) != (pS0[n] >= thrS))
        if (n + 1) % 100 == 0:
            log(f'  window parity: {n + 1}/{len(rows)} rows, {clock() - t0:.0f} s')
    coins_n = len({j for j, _, _ in rows})
    L = [f'WINDOW PARITY (report only; Lane Q L2 / Lane A live parity check 2026-12-09): {len(rows)} random training rows of {coins_n} coins, features recomputed on the last W bars ending at the row '
         f'(W = {", ".join(map(str, windows))}; live = 2500) vs the full-history row; "differs" = relative difference > {REL_TOL:g}; the cross-sectional columns are taken from the training row']
    res = dict(rows=len(rows), coins=coins_n, windows={}, seconds=0)
    for w in windows:
        per = {}
        for f, v in stats[w].items():
            v = np.asarray(v, dtype=np.float64)
            if len(v):
                per[f] = dict(n=int(len(v)), share=float((v > REL_TOL).mean()), max=float(v.max()), p99=float(np.quantile(v[np.isfinite(v)], 0.99)) if np.isfinite(v).any() else None)
        bad = sorted(((f, x) for f, x in per.items() if x['share'] > 0), key=lambda t: -t[1]['max'])
        L.append(f'W = {w}: {len(bad)} of {len(base)} features differ on at least one row' + ('' if not bad else ':'))
        for f, x in bad[:15]:
            L.append(f"  {f:<14} differs on {x['share']:.1%} of {x['n']} rows, max rel diff {x['max']:.4g}, p99 {x['p99'] if x['p99'] is None else format(x['p99'], '.3g')}")
        if len(bad) > 15:
            L.append(f'  ... and {len(bad) - 15} more')
        row = dict(features=per)
        if can_score:
            a, b = np.asarray(dp[w]['L']), np.asarray(dp[w]['S'])
            L.append(f"  champion score |p(window) - p(full)|: long median {np.median(a):.4f}, p95 {np.quantile(a, 0.95):.4f}, max {a.max():.4f}, {int((a > MATERIAL_DP).sum())} rows > {MATERIAL_DP}; "
                     f"short median {np.median(b):.4f}, p95 {np.quantile(b, 0.95):.4f}, max {b.max():.4f}, {int((b > MATERIAL_DP).sum())} rows > {MATERIAL_DP}; "
                     f"above-threshold flips: long {dp[w]['flipL']} of {len(a)} rows, short {dp[w]['flipS']} of {len(b)} rows (thr L {thrL:.3f}, S {thrS:.3f})")
            row.update(L_median=float(np.median(a)), L_p95=float(np.quantile(a, 0.95)), L_max=float(a.max()), S_median=float(np.median(b)), S_p95=float(np.quantile(b, 0.95)), S_max=float(b.max()),
                       flipL=dp[w]['flipL'], flipS=dp[w]['flipS'])
        res['windows'][w] = row
    if not can_score:
        L.append('  (no champion artifact with the same feature list: score differences not computed)')
    res['seconds'] = int(clock() - t0)
    L.append(f'WINDOW PARITY: done in {res["seconds"]} s')
    return L, res
