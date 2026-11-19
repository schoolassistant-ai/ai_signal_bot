"""(d) DESCRIPTIVE dump of the walk-forward signal concentration of the futures model (fut1 = the T1.1d walk-forward) and of its T1.1d portfolio. RESEARCH ONLY: pure numpy,
no network, no keys, never imports bot.py / execution / trades. No performance outcome (R) is used anywhere here: counts of signals and of open positions only.

Per signal hour of the test folds (the tier vol24 >= 10M$ = the trade tier):
  n_eligible  rows (coins) the model scored that hour with vol24 >= tier;  n_long / n_short  signals (the T1.1d pick_signals output) among them;
  open_long / open_short  positions of the T1.1d portfolio (cap 5, one per coin, label plan holds) occupying that hour;  entries_long / entries_short  portfolio entries opened that hour.
Summary: how often more than 10 / 25 / 50 % of the eligible coins signal the SAME side in one hour, how the signals cluster, the distribution of the portfolio's slots and how
often all 5 slots point the same way, by half-year.
"""
import numpy as np
import pandas as pd

import wf_futures as W

HOUR_MS = 3_600_000
SHARE_LEVELS = (0.10, 0.25, 0.50)
MIN_ELIGIBLE = 10                 # hours with fewer eligible coins than this are listed but excluded from the shares (a share of 3 coins means nothing)
CAP = W.CAP


def _bin(x, lo, n):
    x = np.asarray(x, dtype=np.int64) - lo
    x = x[(x >= 0) & (x < n)]
    return np.bincount(x, minlength=n)


def occupancy(h, hold, side, lo, n):
    """Open positions per hour (long, short): a position opened on signal hour h occupies the hours h+1 .. h+hold (the entry bar is h+1)."""
    out = {}
    for nm, sd in (('long', 1), ('short', -1)):
        m = np.asarray(side) == sd
        d = np.zeros(n + 2, np.int64)
        s = np.asarray(h)[m].astype(np.int64) + 1 - lo
        e = np.asarray(h)[m].astype(np.int64) + np.asarray(hold)[m].astype(np.int64) - lo
        s, e = np.clip(s, 0, n), np.clip(e + 1, 0, n)
        np.add.at(d, s, 1)
        np.add.at(d, e, -1)
        out[nm] = np.cumsum(d)[:n]
    return out


def hourly_table(rows_hidx, rows_vol, folds, tr, tier):
    """rows_*: every scored test-candidate row (hour index, vol24); folds: [(test_lo, test_hi)); tr: the walk-forward signals dict (h, cid, side, hold, vol, score).
    Returns (table dict of equal-length arrays, lo) for the hours lo .. hi-1 spanned by the folds."""
    lo, hi = int(min(f[0] for f in folds)), int(max(f[1] for f in folds))
    n = hi - lo
    rh, rv = np.asarray(rows_hidx), np.asarray(rows_vol)
    elig = _bin(rh[rv >= tier], lo, n)
    m = np.asarray(tr['vol']) >= tier
    h, cid, side, hold, score = (np.asarray(tr[k])[m] for k in ('h', 'cid', 'side', 'hold', 'score'))
    n_long, n_short = _bin(h[side == 1], lo, n), _bin(h[side == -1], lo, n)
    taken = W.simulate_portfolio(h, cid, hold, score)
    ht, st, kt = h[taken], side[taken], hold[taken]
    occ = occupancy(ht, kt, st, lo, n)
    return dict(hour=np.arange(lo, hi), n_eligible=elig, n_long=n_long, n_short=n_short, open_long=occ['long'], open_short=occ['short'],
                entries_long=_bin(ht[st == 1], lo, n), entries_short=_bin(ht[st == -1], lo, n)), lo


def summarize(t, grid_start_ms):
    """The descriptive numbers (all shares are over hours with >= MIN_ELIGIBLE eligible coins)."""
    el, nl, ns = t['n_eligible'], t['n_long'], t['n_short']
    ok = el >= MIN_ELIGIBLE
    sl, ss = np.where(ok, nl / np.maximum(el, 1), np.nan), np.where(ok, ns / np.maximum(el, 1), np.nan)
    s_any = np.fmax(sl, ss)
    out = {'hours': int(len(el)), 'hours_with_min_eligible': int(ok.sum()), 'eligible_mean': float(el[ok].mean()) if ok.any() else None,
           'signals_total': int(nl.sum() + ns.sum()), 'signals_long': int(nl.sum()), 'signals_short': int(ns.sum()),
           'signal_rate_mean': float(((nl + ns)[ok] / el[ok]).mean()) if ok.any() else None}
    out['hours_with_any_signal_share'] = float(((nl + ns)[ok] > 0).mean()) if ok.any() else None
    for lv in SHARE_LEVELS:
        k = f'{int(lv * 100)}'
        out[f'hours_long_share_gt_{k}pct'] = float((sl[ok] > lv).mean()) if ok.any() else None
        out[f'hours_short_share_gt_{k}pct'] = float((ss[ok] > lv).mean()) if ok.any() else None
        out[f'hours_any_side_share_gt_{k}pct'] = float((s_any[ok] > lv).mean()) if ok.any() else None
        out[f'signals_in_hours_any_side_share_gt_{k}pct'] = float(((nl + ns)[ok & (s_any > lv)]).sum() / max((nl + ns)[ok].sum(), 1)) if ok.any() else None
    q = np.nanquantile(s_any[ok], [0.5, 0.9, 0.95, 0.99, 1.0]) if ok.any() else [None] * 5
    out['same_side_share_quantiles_p50_p90_p95_p99_max'] = [None if v is None else float(v) for v in q]
    # portfolio slots
    ol, os_ = t['open_long'], t['open_short']
    tot = ol + os_
    out['slot_hours'] = {str(k): int((tot == k).sum()) for k in range(0, CAP + 1)}
    full = tot >= CAP
    out['hours_all_slots_full'] = int(full.sum())
    out['full_all_long'] = int((full & (ol == tot)).sum())
    out['full_all_short'] = int((full & (os_ == tot)).sum())
    out['full_mixed'] = int(full.sum() - out['full_all_long'] - out['full_all_short'])
    three = tot >= 3
    out['hours_3plus_open'] = int(three.sum())
    out['three_plus_single_direction'] = int((three & ((ol == tot) | (os_ == tot))).sum())
    out['max_same_direction_open'] = int(max(ol.max(), os_.max())) if len(ol) else 0
    ent = np.fmax(t['entries_long'], t['entries_short'])
    out['entry_hours'] = int(((t['entries_long'] + t['entries_short']) > 0).sum())
    out['max_same_direction_entries_in_one_hour'] = int(ent.max()) if len(ent) else 0
    out['hours_with_2plus_same_direction_entries'] = int((ent >= 2).sum())
    out['hours_with_3plus_same_direction_entries'] = int((ent >= 3).sum())
    # by half-year
    tt = pd.to_datetime(int(grid_start_ms) + t['hour'].astype(np.int64) * HOUR_MS, unit='ms')
    half = (tt.year.astype(str) + 'H' + ((tt.month > 6) + 1).astype(str)).to_numpy()
    by = {}
    for hk in sorted(set(half)):
        m = half == hk
        mk = m & ok
        by[hk] = {'hours': int(m.sum()), 'signals': int((nl + ns)[m].sum()),
                  'hours_any_side_share_gt_25pct': float((s_any[mk] > 0.25).mean()) if mk.any() else None,
                  'hours_any_side_share_gt_50pct': float((s_any[mk] > 0.50).mean()) if mk.any() else None,
                  'hours_all_slots_full': int((full & m).sum()), 'full_all_same_direction': int((full & m & ((ol == tot) | (os_ == tot))).sum())}
    out['by_half'] = by
    # the 10 most concentrated hours
    idx = np.argsort(-np.nan_to_num(s_any, nan=-1))[:10]
    out['top_hours'] = [dict(hour=int(t['hour'][i]), time_utc=str(pd.Timestamp(int(grid_start_ms) + int(t['hour'][i]) * HOUR_MS, unit='ms')), eligible=int(el[i]), long=int(nl[i]), short=int(ns[i]),
                             same_side_share=None if np.isnan(s_any[i]) else round(float(s_any[i]), 3), open_long=int(ol[i]), open_short=int(os_[i])) for i in idx if ok[i]]
    return out


def format_report(s):
    pc = lambda v: 'n/a' if v is None else f'{v * 100:.1f} %'      # noqa: E731
    L = ['SIGNAL CONCENTRATION DUMP (descriptive, no outcome R used; tier vol24 >= 10M$, the T1.1d walk-forward signals and portfolio)',
         f"hours {s['hours']} ({s['hours_with_min_eligible']} with >= {MIN_ELIGIBLE} eligible coins, mean {'n/a' if s['eligible_mean'] is None else format(s['eligible_mean'], '.1f')} eligible coins); signals {s['signals_total']} "
         f"(long {s['signals_long']}, short {s['signals_short']}); mean signal rate {pc(s['signal_rate_mean'])} of the eligible coins per hour; hours with any signal {pc(s['hours_with_any_signal_share'])}"]
    for lv in SHARE_LEVELS:
        k = int(lv * 100)
        L.append(f"hours where more than {k} % of the eligible coins signal the SAME side: long {pc(s[f'hours_long_share_gt_{k}pct'])}, short {pc(s[f'hours_short_share_gt_{k}pct'])}, either {pc(s[f'hours_any_side_share_gt_{k}pct'])} "
                 f"(those hours hold {pc(s[f'signals_in_hours_any_side_share_gt_{k}pct'])} of all signals)")
    q = s['same_side_share_quantiles_p50_p90_p95_p99_max']
    L.append('same-side signal share per hour: p50 %s, p90 %s, p95 %s, p99 %s, max %s' % tuple(pc(v) for v in q))
    L.append(f"PORTFOLIO slot-hours (open positions 0..{CAP}): " + ', '.join(f"{k}: {v}" for k, v in s['slot_hours'].items()))
    L.append(f"hours with all {CAP} slots full: {s['hours_all_slots_full']} - all long {s['full_all_long']}, all short {s['full_all_short']}, mixed {s['full_mixed']}; "
             f"hours with >= 3 positions open: {s['hours_3plus_open']}, of which one single direction {s['three_plus_single_direction']}; max same-direction positions open at once {s['max_same_direction_open']}")
    L.append(f"portfolio entries: {s['entry_hours']} entry hours; hours with >= 2 same-direction entries {s['hours_with_2plus_same_direction_entries']}, >= 3: {s['hours_with_3plus_same_direction_entries']}, "
             f"max in one hour {s['max_same_direction_entries_in_one_hour']}")
    L.append('by half-year: ' + ' | '.join(f"{k}: signals {v['signals']}, share>25% {pc(v['hours_any_side_share_gt_25pct'])}, share>50% {pc(v['hours_any_side_share_gt_50pct'])}, "
                                            f"slots full {v['hours_all_slots_full']} (same direction {v['full_all_same_direction']})" for k, v in s['by_half'].items()))
    L.append('10 most concentrated hours: ' + ' ; '.join(f"{x['time_utc']} {x['long']}L/{x['short']}S of {x['eligible']} ({x['same_side_share']}), open {x['open_long']}L/{x['open_short']}S" for x in s['top_hours']))
    return '\n'.join(L)


def csv_lines(t, grid_start_ms):
    yield 'hour_index,time_utc,n_eligible,n_long,n_short,open_long,open_short,entries_long,entries_short'
    for i in range(len(t['hour'])):
        ts = pd.Timestamp(int(grid_start_ms) + int(t['hour'][i]) * HOUR_MS, unit='ms').strftime('%Y-%m-%d %H:%M')
        yield f"{int(t['hour'][i])},{ts},{int(t['n_eligible'][i])},{int(t['n_long'][i])},{int(t['n_short'][i])},{int(t['open_long'][i])},{int(t['open_short'][i])},{int(t['entries_long'][i])},{int(t['entries_short'][i])}"
