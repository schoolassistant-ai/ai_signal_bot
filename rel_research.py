"""T1.7r step R0 - FEASIBILITY of a market-relative model (RESEARCH ONLY: numpy / lightgbm, no network, no keys, never imports bot.py / execution / trades).

Frozen in research/DESIGN_T1.7r_MARKET_RELATIVE.md ("R0 - exact definition", 2026-11-19). Driven by train_futures.stage_L (JOB_MODE=rel).
Label  y = clip((r - m) / atr%, -5, 5),  r = C(t+24) / O(t+1) - 1,  m(t) = equal-weight mean of r over the ELIGIBLE rows (vol24 >= tier, >= MIN_ELIGIBLE of them) of that hour.
Evaluation: per hour one cohort, top decile minus bottom decile of the eligible coins by prediction, net of 2 x 0.0008; day-block standard errors.
"""
import numpy as np
import pandas as pd

H_LABEL = 24
MIN_ELIGIBLE = 10
CLIP = 5.0
COST = 0.0008                              # one round-trip label cost per leg
TIER = 10_000_000.0
KS = (1, 2)
HOUR_MS = 3_600_000


# ------------------------------------------------------------------------------------------------ the label
def forward_labels(hidx, cid, vol, coin_loader, grid0_ms, tier=None, horizon=H_LABEL, min_eligible=None):
    """hidx / cid / vol: the rows (grouped by coin in time order, as the walk-forward shards). coin_loader(cid) -> dense float64 [n,8] raw bars (t,o,h,l,c,bv,qv,filled) or None.
    Returns dict(r, atrp, m, y, eligible) aligned to the rows (NaN where a value does not exist). r only looks at bars t+1 .. t+horizon; m(t) only at the same hour's eligible rows."""
    import features as F
    tier = TIER if tier is None else tier
    min_eligible = MIN_ELIGIBLE if min_eligible is None else min_eligible
    hidx = np.asarray(hidx, dtype=np.int64)
    cid = np.asarray(cid)
    n = len(hidx)
    r, atrp = np.full(n, np.nan), np.full(n, np.nan)
    for j in np.unique(cid):
        idx = np.nonzero(cid == j)[0]
        a = coin_loader(int(j))
        if a is None or not len(idx):
            continue
        o, hi, lo, cl = (a[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        i = (int(grid0_ms) + hidx[idx] * HOUR_MS - int(a[0, 0])) // HOUR_MS
        ok = (i >= 0) & (i + horizon < len(cl))
        ii, jj = i[ok], idx[ok]
        good = (o[ii + 1] > 0) & np.isfinite(atr[ii]) & (atr[ii] > 0) & (cl[ii] > 0)
        ii, jj = ii[good], jj[good]
        r[jj] = cl[ii + horizon] / o[ii + 1] - 1.0
        atrp[jj] = atr[ii] / cl[ii]
    elig = (np.asarray(vol) >= tier) & np.isfinite(r) & np.isfinite(atrp)
    lo_h = int(hidx.min()) if n else 0
    span = int(hidx.max()) - lo_h + 1 if n else 0
    s = np.bincount(hidx[elig] - lo_h, weights=r[elig], minlength=span)
    c = np.bincount(hidx[elig] - lo_h, minlength=span)
    mh = np.where(c >= min_eligible, s / np.maximum(c, 1), np.nan)
    m = mh[hidx - lo_h]
    y = np.clip((r - m) / atrp, -CLIP, CLIP)
    return dict(r=r, atrp=atrp, m=m, y=y, eligible=elig)


# ------------------------------------------------------------------------------------------------ the walk-forward
def check_purge(hidx, train_idx, test_lo, horizon=H_LABEL):
    """Every training row's label window (hours h+1 .. h+horizon) must end before the test fold starts."""
    if len(train_idx) and int(np.asarray(hidx)[train_idx].max()) + horizon >= test_lo:
        raise RuntimeError(f'purge violated: a training row at hour {int(np.asarray(hidx)[train_idx].max())} has its {horizon} h label window inside the test fold starting at {test_lo}')


def fit_predict_folds(X, hidx, cid, y, folds, lo_h, params, rounds, stride=3, guard_fn=None, log=print):
    """One regression per fold on the purged past (train_futures.purged_train_mask, per-coin stride); returns the out-of-sample predictions (NaN outside the test folds)."""
    import lightgbm as lgb
    import train_futures as T
    import wf_futures as W
    pred = np.full(len(hidx), np.nan)
    for fi, (t_lo, t_hi) in enumerate(folds):
        tr = np.nonzero((hidx >= lo_h) & T.purged_train_mask(hidx, t_lo, t_hi) & (hidx < t_lo) & np.isfinite(y))[0]
        tr = tr[W.per_coin_stride(cid[tr], stride)]
        te = np.nonzero((hidx >= t_lo) & (hidx < t_hi))[0]
        if not len(tr) or not len(te):
            continue
        check_purge(hidx, tr, t_lo)
        if guard_fn:
            guard_fn(f'L fold {fi}')
        m = lgb.train(params, lgb.Dataset(X[tr], y[tr]), rounds)
        pred[te] = T._predict_rows(m, X, te)
        del m
        log(f'  fold {fi + 1}/{len(folds)} train {len(tr)} test {len(te)}')
    return pred


# ------------------------------------------------------------------------------------------------ the evaluation
def _rank(x):
    """Average ranks (ties share their mean rank): the y label is clipped at +-5, so ties are common."""
    return pd.Series(np.asarray(x, dtype=np.float64)).rank(method='average').to_numpy()


def _spearman(a, b):
    if len(a) < 3:
        return np.nan
    ra, rb = _rank(a), _rank(b)
    sa, sb = ra.std(), rb.std()
    return float(np.mean((ra - ra.mean()) * (rb - rb.mean())) / (sa * sb)) if sa > 0 and sb > 0 else np.nan


def hourly_table(hidx, pred, y, r, m, atrp, eligible, min_eligible=None, ks=KS, cost=COST):
    """Per hour (>= min_eligible eligible rows with a prediction and a label): the rank correlation of the prediction with y and with the plain excess return r - m, the top-decile minus
    bottom-decile spread (gross, net of 2 x cost, in ATR units) and the net spread of the top-K minus bottom-K coins. Returns a dict of equal-length arrays."""
    min_eligible = MIN_ELIGIBLE if min_eligible is None else min_eligible
    ok = eligible & np.isfinite(pred) & np.isfinite(y) & np.isfinite(r) & np.isfinite(atrp)
    ix = np.nonzero(ok)[0]
    order = ix[np.argsort(hidx[ix], kind='stable')]
    hs = hidx[order]
    bounds = np.r_[0, np.nonzero(np.diff(hs))[0] + 1, len(hs)]
    cols = {k: [] for k in ('hour', 'n', 'ic_y', 'ic_ex', 'dec_gross', 'dec_net', 'dec_net_atr') + tuple(f'k{k}_net' for k in ks)}
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b - a < min_eligible:
            continue
        rows = order[a:b]
        p, rr, at = pred[rows], r[rows], atrp[rows]
        o = np.argsort(p, kind='stable')
        k = max(1, (b - a) // 10)
        top, bot = o[-k:], o[:k]
        gross = rr[top].mean() - rr[bot].mean()
        net = gross - 2 * cost
        cols['hour'].append(int(hs[a]))
        cols['n'].append(b - a)
        cols['ic_y'].append(_spearman(p, y[rows]))
        cols['ic_ex'].append(_spearman(p, rr - m[rows]))
        cols['dec_gross'].append(gross)
        cols['dec_net'].append(net)
        cols['dec_net_atr'].append(net / max(float((at[top].mean() + at[bot].mean()) / 2), 1e-12))
        for kk in ks:
            cols[f'k{kk}_net'].append(rr[o[-kk:]].mean() - rr[o[:kk]].mean() - 2 * cost)
    return {k: np.array(v) for k, v in cols.items()}


def _need_pos(n_half):
    return 4 if n_half >= 5 else max(n_half - 1, 1)


def day_block(hours, values, block=24):
    """`mean` = the mean over all hours (the frozen gate's 'mean > 0'), `mean_day` = the mean of the block means, `se` and `t` (= mean_day / se) with 24-hour blocks (hours // 24, NOT calendar days: the grid
    is hour-aligned) as the independent units; block=48 gives the 2-day sensitivity."""
    v = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(v)
    if not ok.any():
        return dict(mean=np.nan, se=np.nan, t=np.nan, days=0)
    d = np.asarray(hours)[ok] // block
    vv = v[ok]
    days = np.unique(d)
    dm = np.array([vv[d == x].mean() for x in days])
    se = float(dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 1 else np.nan
    mean = float(vv.mean())
    return dict(mean=mean, mean_day=float(dm.mean()), se=se, t=(float(dm.mean() / se) if se and se > 0 else np.nan), days=int(len(days)), pos_days=float((dm > 0).mean()))


def summarize(t, grid0_ms):
    """The frozen R0 numbers and verdict from an hourly table."""
    out = {'hours': int(len(t['hour'])), 'eligible_mean': float(t['n'].mean()) if len(t['hour']) else None}
    if not len(t['hour']):
        out['verdict'] = 'R0 STOP (NEEDS DECISION): no evaluable hours'
        out['criteria'] = dict(net_positive_t2=False, halves_ok=False)
        return out
    tt = pd.to_datetime(int(grid0_ms) + t['hour'].astype(np.int64) * HOUR_MS, unit='ms')
    half = (tt.year.astype(str) + 'H' + ((tt.month > 6) + 1).astype(str)).to_numpy()
    for key in ('dec_gross', 'dec_net', 'dec_net_atr', 'ic_y', 'ic_ex') + tuple(k for k in t if k.startswith('k') and k.endswith('_net')):
        out[key] = day_block(t['hour'], t[key])
        out[key]['by_half'] = {hk: float(np.nanmean(t[key][half == hk])) for hk in sorted(set(half))}
    halves = sorted(set(half))
    out['hours_per_half'] = {hk: int((half == hk).sum()) for hk in halves}
    out['dec_net']['t_2day_sensitivity'] = day_block(t['hour'], t['dec_net'], 48)['t']
    pos = sum(1 for hk in halves if out['dec_net']['by_half'][hk] > 0)
    c1 = bool(out['dec_net']['mean'] > 0 and np.isfinite(out['dec_net']['t']) and out['dec_net']['t'] >= 2)
    c2 = bool(pos >= _need_pos(len(halves)))
    out['criteria'] = dict(net_positive_t2=c1, halves_ok=c2, positive_halves=pos, n_halves=len(halves), need=_need_pos(len(halves)))
    out['verdict'] = 'R0 PASS (the frozen criteria are met)' if (c1 and c2) else 'R0 STOP (NEEDS DECISION): ' + ', '.join(
        x for x, bad in (('mean net decile spread not > 0 with a day-block t >= 2', not c1), (f'net decile spread > 0 in only {pos} of {len(halves)} half-years (need {_need_pos(len(halves))})', not c2)) if bad)
    return out


def format_report(s, label_info):
    pct = lambda v: 'n/a' if v is None or not np.isfinite(v) else f'{v * 1e4:+.1f} bp'          # noqa: E731
    f3 = lambda v: 'n/a' if v is None or not np.isfinite(v) else f'{v:+.3f}'                      # noqa: E731
    L = ['R0 FEASIBILITY of a market-relative model (frozen 2026-11-19, research/DESIGN_T1.7r_MARKET_RELATIVE.md): label = (r - m)/atr% with r = C(t+24)/O(t+1) - 1, m = equal-weight mean of the eligible coins; '
         'one cohort per hour = top decile minus bottom decile by prediction, net of 2 x 0.0008',
         label_info,
         f"hours evaluated {s['hours']}, mean eligible coins per hour {s['eligible_mean'] if s['eligible_mean'] is None else round(s['eligible_mean'], 1)}"]
    if s['hours'] == 0:
        return '\n'.join(L + [s['verdict']])
    for key, title in (('dec_gross', 'GROSS decile spread'), ('dec_net', 'NET decile spread (the gate)')):
        d = s[key]
        L.append(f"{title}: mean {pct(d['mean'])} per hourly cohort (mean of the 24 h blocks {pct(d['mean_day'])}, block SE {pct(d['se'])}, t {f3(d['t'])}, {d['days']} blocks, positive blocks {d.get('pos_days', float('nan')) * 100:.0f} %); by half-year: "
                 + ' | '.join(f'{hk} {pct(v)}' for hk, v in d['by_half'].items()))
    L.append(f"hours per half-year: " + ' | '.join(f'{hk} {v}' for hk, v in s['hours_per_half'].items()) + f"; sensitivity (report only): t of the NET decile spread with 48 h blocks {f3(s['dec_net']['t_2day_sensitivity'])} (the cohorts overlap 24 h)")
    d = s['dec_net_atr']
    L.append(f"NET decile spread in ATR units of the legs: mean {f3(d['mean'])} (t {f3(d['t'])})")
    for key, title in (('ic_y', 'rank IC prediction vs the relative label y'), ('ic_ex', 'rank IC prediction vs the plain excess return r - m')):
        d = s[key]
        L.append(f"HOURLY {title}: mean {f3(d['mean'])} (day-block t {f3(d['t'])}, positive days {d.get('pos_days', float('nan')) * 100:.0f} %); by half-year: " + ' | '.join(f'{hk} {f3(v)}' for hk, v in d['by_half'].items()))
    for k in KS:
        d = s[f'k{k}_net']
        L.append(f"NET spread top-{k} minus bottom-{k} (reported, not gated): mean {pct(d['mean'])} (t {f3(d['t'])}); by half-year: " + ' | '.join(f'{hk} {pct(v)}' for hk, v in d['by_half'].items()))
    c = s['criteria']
    L.append(f"STOP RULE: mean NET decile spread > 0 with t >= 2: {'yes' if c['net_positive_t2'] else 'NO'}; NET > 0 in {c['positive_halves']} of {c['n_halves']} half-years (need {c['need']}): {'yes' if c['halves_ok'] else 'NO'}")
    L.append(s['verdict'])
    L.append('CAVEATS: cohorts overlap (one per hour, 24 h holds): the day-block standard error is used; the spread is a price spread of equal-weight baskets (no stop, no exit plan, no portfolio cap); '
             'costs = 0.0008 per leg round trip, no spread / slippage model beyond it; a backtest.')
    return '\n'.join(L)


def csv_lines(t, grid0_ms):
    cols = ('n', 'ic_y', 'ic_ex', 'dec_gross', 'dec_net', 'dec_net_atr') + tuple(k for k in t if k.startswith('k') and k.endswith('_net'))
    yield 'hour_index,time_utc,' + ','.join(cols)
    for i in range(len(t['hour'])):
        ts = pd.Timestamp(int(grid0_ms) + int(t['hour'][i]) * HOUR_MS, unit='ms').strftime('%Y-%m-%d %H:%M')
        yield f"{int(t['hour'][i])},{ts}," + ','.join(f'{t[c][i]:.6g}' for c in cols)
