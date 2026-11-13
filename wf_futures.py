"""T1.1d walk-forward evaluation for the futures dataset (research job; no network, no keys, never imports bot.py).

Pure functions on in-memory arrays, driven by train_futures.stage_F. Protocol (pre-registered in PROGRESS.md, T1.1d):
expanding train window, quarterly folds, per-fold refit with the train.py recipe, threshold = 95th percentile of the TRAIN
predictions only, train rows purged >= 48 h before the fold, portfolio sim (cap 5, one position per coin, 0.25 % risk,
compounding, priority = larger (pred - thr)/|thr|). The report is the deliverable: it is printed to the job log."""
import numpy as np
import pandas as pd

HOUR_MS = 3_600_000
CAP = 5
RISK_PCT = 0.0025
TIERS = (10e6, 5e6)                     # primary (trade) tier first
REF_MEAN_R, REF_MAXDD = 0.125, -0.176   # ROADMAP T1.1 research reference (>=10M tier)
REPRO_R = (0.075, 0.175)                # pre-registered tolerance (PROGRESS T1.1d)
REPRO_DD = (-0.25, -0.10)
DRIFT_RATE = 0.15                       # a fold whose signal rate exceeds this is flagged (the 95th-pct train threshold should give ~5 %)


def make_folds(lo_h, end_h, min_train_h, test_h, min_last_h=30 * 24):
    """[(test_lo, test_hi)) hour-index folds: the first starts min_train_h after lo_h, each is test_h long, a shorter last
    fold is kept when it is at least min_last_h."""
    folds, test_lo = [], int(lo_h + min_train_h)
    while test_lo < end_h:
        test_hi = int(min(test_lo + test_h, end_h))
        if test_hi - test_lo < test_h and test_hi - test_lo < min_last_h:
            break
        folds.append((test_lo, test_hi))
        test_lo = test_hi
    return folds


def per_coin_stride(cid_sel, stride):
    """Positions (into the selected rows, which are grouped by coin in time order) kept by a per-coin positional stride -
    the same rule as train_futures.select_rows applied coin by coin."""
    n = len(cid_sel)
    if n == 0:
        return np.zeros(0, np.int64)
    starts = np.r_[0, np.nonzero(np.diff(cid_sel))[0] + 1]
    counts = np.diff(np.r_[starts, n])
    rank = np.arange(n) - np.repeat(starts, counts)
    return np.nonzero(rank % stride == 0)[0]


def margin(p, thr):
    return (p - thr) / max(abs(thr), 1e-9)


def pick_signals(pL, pS, thrL, thrS):
    """Per test row: side (+1 long, -1 short, 0 none) and score. Both sides over threshold: the larger margin wins."""
    mL, mS = margin(pL, thrL), margin(pS, thrS)
    okL, okS = pL >= thrL, pS >= thrS
    side = np.zeros(len(pL), np.int8)
    side[okL & ~(okS & (mS > mL))] = 1
    side[okS & ~(okL & (mL >= mS))] = -1
    score = np.where(side == 1, mL, np.where(side == -1, mS, 0.0))
    return side, score


def simulate_portfolio(h, cid, hold, score, cap=CAP):
    """h: signal hour index, hold: bars held (entry = open of bar h+1, last occupied bar = h+hold). Returns a bool mask of
    the signals that are taken. Order: signal hour ascending, score descending (ties by coin id)."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    open_pos = []                                   # [(last_bar, cid)]
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i])))
    return taken


def equity_stats(h, hold, R, risk=RISK_PCT):
    """Compounding equity on exit order. Returns (final return, maxDD (negative fraction))."""
    if len(R) == 0:
        return 0.0, 0.0
    exit_h = np.asarray(h) + np.asarray(hold)
    o = np.argsort(exit_h, kind='stable')
    eq = np.cumprod(1.0 + risk * np.asarray(R, dtype=np.float64)[o])
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    return float(eq[-1] - 1.0), float(np.min(eq / peak - 1.0))


def stats(R, span_h):
    R = np.asarray(R, dtype=np.float64)
    n = len(R)
    if n == 0:
        return dict(n=0, mean=np.nan, se=np.nan, win=np.nan, pf=np.nan, per_month=0.0)
    gp, gl = R[R > 0].sum(), -R[R < 0].sum()
    return dict(n=n, mean=float(R.mean()), se=float(R.std(ddof=1) / np.sqrt(n)) if n > 1 else np.nan,
                win=float((R > 0).mean()), pf=float(gp / gl) if gl > 0 else np.inf, per_month=float(n / max(span_h / 730.5, 1e-9)))


def evaluate(tr, grid_start_ms, span_h):
    """tr: dict of equal-length arrays h, cid, side, R, hold, vol, score (all test-fold signals).
    Returns {tier: {...uncapped & portfolio stats, by year/half-year/side}}."""
    t = pd.to_datetime(grid_start_ms + tr['h'].astype(np.int64) * HOUR_MS, unit='ms')
    year = t.year.to_numpy()
    half = (t.year.astype(str) + 'H' + ((t.month > 6) + 1).astype(str)).to_numpy()
    out = {}
    for tier in TIERS:
        m = tr['vol'] >= tier
        d = {k: v[m] for k, v in tr.items()}
        y, hf = year[m], half[m]
        taken = simulate_portfolio(d['h'], d['cid'], d['hold'], d['score'])
        res = dict(signals=stats(d['R'], span_h), taken=stats(d['R'][taken], span_h))
        ret, dd = equity_stats(d['h'][taken], d['hold'][taken], d['R'][taken])
        res['ret'], res['maxdd'] = ret, dd
        r1, dd1 = equity_stats(d['h'][taken], d['hold'][taken], d['R'][taken], risk=0.01)       # report only: live setting
        res['risk1'] = dict(ret=r1, maxdd=dd1)
        res['hold'] = float(d['hold'][taken].mean()) if taken.any() else np.nan
        res['by_year'] = {int(k): stats(d['R'][taken & (y == k)], span_h) for k in sorted(set(y[taken]))}
        res['by_half'] = {str(k): stats(d['R'][taken & (hf == k)], span_h) for k in sorted(set(hf[taken]))}
        res['by_side'] = {nm: stats(d['R'][taken & (d['side'] == s)], span_h) for nm, s in (('long', 1), ('short', -1))}
        out[tier] = res
    return out


def reproduction_verdict(res):
    r = res[TIERS[0]]
    mean, dd = r['taken']['mean'], r['maxdd']
    ok = (not np.isnan(mean)) and REPRO_R[0] <= mean <= REPRO_R[1] and REPRO_DD[0] <= dd <= REPRO_DD[1]
    pos = [v['mean'] > 0 for v in r['by_half'].values() if v['n']]
    return ok, (sum(pos), len(pos))


def _row(label, s):
    se = 'n/a' if np.isnan(s['se']) else f"{s['se']:.3f}"
    mean = 'n/a' if np.isnan(s['mean']) else f"{s['mean']:+.3f}"
    win = 'n/a' if np.isnan(s['win']) else f"{s['win'] * 100:.0f}%"
    pf = 'n/a' if np.isnan(s['pf']) else f"{s['pf']:.2f}"
    return f"  {label:<10} n={s['n']:<6} meanR={mean} SE={se} win={win} PF={pf} /mo={s['per_month']:.1f}"


def format_report(res, meta):
    L = ['=== T1.1d WALK-FORWARD REPORT ===',
         f"mode={meta['mode']} folds={meta['n_folds']} test={meta['test_from']}..{meta['test_to']} train>=5M$ refit every "
         f"{meta['test_days']}d (min train {meta['min_train_days']}d) purge>=48h thr=95th pct of TRAIN preds; costs=label 0.0008 flat",
         f"portfolio: cap {CAP}, risk {RISK_PCT * 100:.2f}%/trade compounding, one pos/coin, priority=score margin"]
    if meta['mode'] != 'full':
        L.append('*** SMALL MODE: correctness only, NOT a performance claim ***')
    for tier in TIERS:
        r = res[tier]
        L.append(f"-- trade tier vol24 >= {tier / 1e6:.0f}M$ --")
        L.append(_row('signals', r['signals']) + '   (uncapped; consecutive hours overlap, SE too small)')
        L.append(_row('PORTFOLIO', r['taken']) + f"   maxDD={r['maxdd'] * 100:+.1f}% total={r['ret'] * 100:+.0f}% avg hold={r['hold']:.1f}h")
        for title, key in (('by year', 'by_year'), ('by half', 'by_half'), ('long/short', 'by_side')):
            L.append(f'  {title:<10}: ' + ' | '.join(f"{k}: n={v['n']} {v['mean']:+.3f} SE={v['se']:.3f} win={v['win'] * 100:.0f}%" if v['n'] > 1 else f"{k}: n={v['n']}" for k, v in r[key].items()))
    if meta.get('rows_kept') is not None:
        tot = meta['rows_kept'] + meta['rows_dropped_future']
        L.append(f"CAVEATS: {meta['rows_dropped_future']} of {tot} eligible rows ({meta['rows_dropped_future'] / max(tot, 1) * 100:.1f}%) "
                 f"were dropped by the forward gap/delisting filters, test rows included (small optimistic bias); maxDD uses realised "
                 f"closes only (open trades not marked to market); flat label cost 0.0008, no spread model")
    if meta.get('drift_folds'):
        L.append(f"WARNING threshold drift in fold(s) {meta['drift_folds']}: signal rate > {DRIFT_RATE * 100:.0f}% of test rows (expected ~5%, pred distribution shifted vs train)")
    ok, (npos, nh) = reproduction_verdict(res)
    r = res[TIERS[0]]
    L.append(f"REFERENCE {REF_MEAN_R:+.3f}R maxDD {REF_MAXDD * 100:.1f}% (>=10M) vs OURS {r['taken']['mean']:+.3f}R maxDD "
             f"{r['maxdd'] * 100:+.1f}% | accepted R {REPRO_R[0]:+.3f}..{REPRO_R[1]:+.3f}, DD {REPRO_DD[0] * 100:.0f}%..{REPRO_DD[1] * 100:.0f}%")
    sec = nh > 0 and npos / nh >= 0.75
    L.append(f"SECONDARY (report only): mean R > 0 in {npos}/{nh} half-years (>= 75% needed: {'yes' if sec else 'NO'}; edge halves can be partial/tiny n - see n per half); "
             f"a difference to the reference below 2 SE is 'no evidence of a difference', not a match")
    L.append(f"RISK 1.0% per trade (live setting, report only, same trade list, not a criterion): maxDD={r['risk1']['maxdd'] * 100:+.1f}% final equity={(1 + r['risk1']['ret']) * 100:.0f}% of start "
             f"(at 0.25%: maxDD={r['maxdd'] * 100:+.1f}% final equity={(1 + r['ret']) * 100:.0f}%)")
    L.append(f"NOTE priority = (pred-thr)/|thr| (same ranking as pred/thr when thr > 0); signal-rate per fold is in wf_folds.json (expected ~5% or lower out of sample)")
    L.append(f"VERDICT: {'REPRODUCED' if ok else 'NOT REPRODUCED -> NEEDS DECISION (no tuning)'} | positive half-years {npos}/{nh}"
             f"{'' if meta['mode'] == 'full' else ' (small mode: ignore)'}")
    return '\n'.join(L)


def drift_folds(info):
    """1-based fold numbers whose signals exceed DRIFT_RATE of their test rows (diagnostic only - never changes the result)."""
    return [i['fold'] + 1 for i in info if i['test_rows'] and i['signals'] / i['test_rows'] > DRIFT_RATE]
