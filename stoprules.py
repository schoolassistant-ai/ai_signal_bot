"""Stop-rule numbers for Ahmed's 2027-01-04 decisions (research/trainer only, REPORT ONLY, nothing here touches the bot or any limit).

What it answers, on the walk-forward book (CURRENT plan, cap 5, one position per coin, the T1.5 signals) with a 7-day-block bootstrap over weeks of that book:
  1. FALSE-STOP RATE per year of every candidate rule while the edge is TRUE (the book as it is): the share of simulated years with at least one firing and the mean number of
     separate firings per year.
  2. DETECTION TIME of every rule after the edge has gone: the same book with a constant shifted off every trade so that the true mean R per trade becomes 0.00 / -0.10 / -0.25,
     starting after a warm history of good weeks; days and trades until the first firing, and the share detected within 30 / 90 / 180 / 365 days.
  3. ROLLBACK TABLE for a new model: for n closed trades, the threshold on the mean R of those n trades that is crossed by a model as good as the book in ~10 % of cases (one look
     at n, and any look from 20 trades up to n), with the share caught when the true mean is 0.00 / -0.10.

Rules (the live ones are read from config.py: PERF_GUARD_WINDOW 50 / THRESHOLD -0.15 on bot-layer closed signals, LIVE_ROLLING_WINDOW_TRADES 100 / THRESHOLD -0.10 on live trades):
  a1  mean R of the last 50 trades < -0.15      (PERF_GUARD: pauses new signals)
  a2  mean R of the last 100 trades < -0.10     (live rolling guard: forces MANUAL)
  b   mean R of the last 50 trades < -0.10      (a proposed ALERT)
  c   drawdown of the compounding equity (risk per trade on R) from its peak <= -6 / -8 / -10 / -12 %  (peak counted from the start of the year; after a firing the peak restarts)
  d   lower 95 % bound (mean - 1.96 x day-clustered SE) of the last 300 trades <= 0, looked at after the last trade of every day

Honest limits (printed with the numbers): the walk-forward book stands in for BOTH the bot-layer signals of a1 and the live trades of a2 (live sends only what the cap lets through, so
the two are close, not equal; Q-030); the "edge gone" book is the real book moved by a constant, which keeps its clustering but not a changed shape; the bootstrap resamples whole
weeks of ONE history (about two years), so it cannot show a regime it never contained; trades are placed on their EXIT day (when a live trade enters the record).
"""
import math

import numpy as np

SEED = 20261226
DRAWS = 1000
BLOCK_DAYS = 7
EVAL_WEEKS = 52                      # one year judged
BAD_WEEKS = 52                       # a year of the broken edge
Z95 = 1.96
RISK = 0.0025                        # compounding risk per trade for the drawdown rules (the walk-forward cells' base)
TARGETS = (0.0, -0.10, -0.25)        # the true mean R per trade after the edge has gone
DD_LEVELS = (0.06, 0.08, 0.10, 0.12)
LB_WINDOW = 300
DETECT_WITHIN_DAYS = (30, 90, 180, 365)
ROLL_NS = (30, 50, 75, 100, 150, 200, 300, 400)
ROLL_NMIN = 20
ROLL_Q = 0.10

RULES = (('a1', 'mean', 50, -0.15, 'a1 PERF_GUARD: mean of last 50 < -0.15 R'),
         ('a2', 'mean', 100, -0.10, 'a2 live guard: mean of last 100 < -0.10 R'),
         ('b', 'mean', 50, -0.10, 'b  alert: mean of last 50 < -0.10 R'),
         ('c6', 'dd', 0.06, None, 'c  drawdown from peak <= -6 %'),
         ('c8', 'dd', 0.08, None, 'c  drawdown from peak <= -8 %'),
         ('c10', 'dd', 0.10, None, 'c  drawdown from peak <= -10 %'),
         ('c12', 'dd', 0.12, None, 'c  drawdown from peak <= -12 %'),
         ('d', 'lb', LB_WINDOW, 0.0, f'd  lb95 of last {LB_WINDOW} <= 0'))


# ------------------------------------------------------------------------------------------------ the book and its weeks
def make_book(exit_h, R):
    """exit_h: the hour index each trade closed in; R: its result. -> dict(blocks, n, mean_R, per_week): blocks[w] = (R of the trades closed in week w in closing order, day inside the week 0..6);
    empty weeks are kept (they are part of the history)."""
    exit_h = np.asarray(exit_h, dtype=np.int64)
    R = np.asarray(R, dtype=np.float64)
    ok = np.isfinite(R)
    exit_h, R = exit_h[ok], R[ok]
    if len(R) == 0:
        raise ValueError('no trades in the book')
    o = np.argsort(exit_h, kind='stable')
    exit_h, R = exit_h[o], R[o]
    day = exit_h // 24
    d0 = int(day.min())
    wk = (day - d0) // BLOCK_DAYS
    blocks = []
    for w in range(int(wk.max()) + 1):
        m = wk == w
        blocks.append((R[m].copy(), (day[m] - d0 - BLOCK_DAYS * w).astype(np.int64)))
    return dict(blocks=blocks, n=int(len(R)), mean_R=float(R.mean()), per_week=float(len(R) / len(blocks)), weeks=len(blocks))


def draw_series(book, n_weeks, rng):
    """n_weeks weeks drawn with replacement and glued: (R, day) with day counting from 0 over the whole series."""
    idx = rng.integers(0, len(book['blocks']), size=n_weeks)
    Rs, Ds = [], []
    for k, i in enumerate(idx):
        r, d = book['blocks'][int(i)]
        Rs.append(r)
        Ds.append(d + BLOCK_DAYS * k)
    return np.concatenate(Rs), np.concatenate(Ds)


# ------------------------------------------------------------------------------------------------ the rules
def _episodes(state, lo):
    """Indices (into the points) where `state` turns True, counted from point `lo` on as if the state before it were False."""
    prev = np.concatenate(([False], state[:-1]))
    if lo < len(prev):
        prev[lo] = False
    ev = np.nonzero(state & ~prev)[0]
    return ev[ev >= lo]


def rule_points(kind, R, day, a, b, risk=RISK, lo=0):
    """-> (pts, state, events): pts = trade index of every look, state = whether the rule is in its firing state at that look; for the drawdown rule `events` is True and pts are the firing
    trades themselves (state all True)."""
    n = len(R)
    if kind == 'mean':
        w, thr = int(a), float(b)
        if n < w:
            return np.zeros(0, np.int64), np.zeros(0, bool), False
        c = np.concatenate(([0.0], np.cumsum(R)))
        m = (c[w:] - c[:-w]) / w
        return np.arange(w - 1, n, dtype=np.int64), m < thr, False
    if kind == 'dd':
        level = float(a)
        ev, eq, peak = [], 1.0, 1.0
        for i in range(lo, n):
            eq *= 1.0 + risk * float(R[i])
            if eq > peak:
                peak = eq
            elif eq <= peak * (1.0 - level):
                ev.append(i)
                eq, peak = 1.0, 1.0                  # after a firing the peak restarts from the equity then
        ev = np.array(ev, dtype=np.int64)
        return ev, np.ones(len(ev), bool), True
    if kind == 'lb':
        w = int(a)
        if n < w:
            return np.zeros(0, np.int64), np.zeros(0, bool), False
        ends = np.nonzero(np.concatenate((day[1:] != day[:-1], [True])))[0]
        ends = ends[ends + 1 >= w]
        st = np.zeros(len(ends), bool)
        for j, e in enumerate(ends):
            Rw, dw = R[e + 1 - w:e + 1], day[e + 1 - w:e + 1]
            starts = np.concatenate(([0], np.nonzero(dw[1:] != dw[:-1])[0] + 1))
            S = np.add.reduceat(Rw, starts)
            cnt = np.diff(np.concatenate((starts, [w]))).astype(np.float64)
            m = float(Rw.mean())
            se = math.sqrt(float(((S - cnt * m) ** 2).sum())) / w
            st[j] = (m - Z95 * se) <= float(b)
        return ends.astype(np.int64), st, False
    raise ValueError(kind)


def _first_and_episodes(rule, R, day, lo, risk):
    _id, kind, a, b, _txt = rule
    pts, st, events = rule_points(kind, R, day, a, b, risk=risk, lo=lo)
    if events:
        sel = pts[pts >= lo]
        return (int(sel[0]) if len(sel) else None), int(len(sel))
    after = pts >= lo
    if not after.any():
        return None, 0
    first_i = np.nonzero(st & after)[0]
    first = int(pts[first_i[0]]) if len(first_i) else None
    lo_pt = int(np.searchsorted(pts, lo))
    return first, int(len(_episodes(st, lo_pt)))


def warm_weeks(book, need_trades=LB_WINDOW + 40):
    """Good weeks before the year judged, enough for the longest window to be full: at least `need_trades` trades expected, at least 18 weeks."""
    return max(18, int(math.ceil(need_trades / max(book['per_week'], 0.1) * 1.25)))


# ------------------------------------------------------------------------------------------------ 1. false stops
def false_stops(book, draws=DRAWS, seed=SEED, risk=RISK, rules=RULES):
    rng = np.random.default_rng(seed)
    ww = warm_weeks(book)
    out = {r[0]: dict(any=0, eps=0, two=0, first_days=[]) for r in rules}
    for _ in range(draws):
        R, day = draw_series(book, ww + EVAL_WEEKS, rng)
        lo = int(np.searchsorted(day, ww * BLOCK_DAYS))
        for r in rules:
            first, eps = _first_and_episodes(r, R, day, lo, risk)
            o = out[r[0]]
            o['eps'] += eps
            if eps:
                o['any'] += 1
                o['first_days'].append(int(day[first]) - ww * BLOCK_DAYS)
            if eps >= 2:
                o['two'] += 1
    return {k: dict(p_any=v['any'] / draws, eps_per_year=v['eps'] / draws, p_two=v['two'] / draws,
                    median_first_day=(float(np.median(v['first_days'])) if v['first_days'] else None)) for k, v in out.items()}, dict(draws=draws, warm_weeks=ww, eval_weeks=EVAL_WEEKS)


# ------------------------------------------------------------------------------------------------ 2. detection
def detection(book, target, draws=DRAWS, seed=SEED + 1, risk=RISK, rules=RULES):
    """Edge gone: from week `warm` on every trade is moved by (target - book mean) so the true mean R per trade is `target`."""
    rng = np.random.default_rng(seed)
    ww = warm_weeks(book)
    shift = float(target) - book['mean_R']
    out = {r[0]: dict(days=[], trades=[]) for r in rules}
    for _ in range(draws):
        R, day = draw_series(book, ww + BAD_WEEKS, rng)
        lo = int(np.searchsorted(day, ww * BLOCK_DAYS))
        Rb = R.copy()
        Rb[lo:] += shift
        for r in rules:
            first, _eps = _first_and_episodes(r, Rb, day, lo, risk)
            if first is not None:
                out[r[0]]['days'].append(int(day[first]) - ww * BLOCK_DAYS + 1)
                out[r[0]]['trades'].append(first - lo + 1)
    res = {}
    for r in rules:
        d, t = out[r[0]]['days'], out[r[0]]['trades']
        res[r[0]] = dict(detected=len(d) / draws, within={str(x): sum(1 for v in d if v <= x) / draws for x in DETECT_WITHIN_DAYS},
                         median_days=(float(np.median(d)) if d else None), p25_days=(float(np.percentile(d, 25)) if d else None), p75_days=(float(np.percentile(d, 75)) if d else None),
                         median_trades=(float(np.median(t)) if t else None))
    return res


# ------------------------------------------------------------------------------------------------ 3. rollback table
def rollback_table(book, ns=ROLL_NS, draws=DRAWS, seed=SEED + 2, targets=(0.0, -0.10), n_min=ROLL_NMIN, q=ROLL_Q):
    rng = np.random.default_rng(seed)
    nmax = int(max(ns))
    weeks = int(math.ceil(nmax / max(book['per_week'], 0.1) * 1.6)) + 4
    G = np.zeros((draws, nmax))
    for i in range(draws):
        while True:
            R, _d = draw_series(book, weeks, rng)
            if len(R) >= nmax:
                break
            weeks += 4
        G[i] = R[:nmax]
    k = np.arange(1, nmax + 1, dtype=np.float64)

    def run_means(M):
        return np.cumsum(M, axis=1) / k

    base = run_means(G)
    shifted = {t: run_means(G + (float(t) - book['mean_R'])) for t in targets}
    rows = []
    for n in ns:
        n = int(n)
        thr_fix = float(np.quantile(base[:, n - 1], q))
        lo_k = min(n_min, n)
        seq = base[:, lo_k - 1:n].min(axis=1)
        thr_seq = float(np.quantile(seq, q))
        row = dict(n=n, thr_fixed=thr_fix, thr_any_look=thr_seq, caught_fixed={}, caught_any_look={})
        for t in targets:
            S = shifted[t]
            row['caught_fixed'][str(t)] = float((S[:, n - 1] < thr_fix).mean())
            row['caught_any_look'][str(t)] = float((S[:, lo_k - 1:n].min(axis=1) < thr_seq).mean())
        rows.append(row)
    return rows


# ------------------------------------------------------------------------------------------------ the whole study
def study(exit_h, R, draws=DRAWS, seed=SEED, risk=RISK):
    book = make_book(exit_h, R)
    fs, meta = false_stops(book, draws, seed, risk)
    det = {str(t): detection(book, t, draws, seed + 1, risk) for t in TARGETS}
    return dict(book=dict(trades=book['n'], weeks=book['weeks'], mean_R=book['mean_R'], per_week=book['per_week']), meta=meta, risk=risk, false_stops=fs, detection=det,
                rollback=rollback_table(book, draws=draws, seed=seed + 2))


def fmt(res, title=''):
    b = res['book']
    L = [f"STOP-RULE NUMBERS {title}(report only; every limit and every rule stays Ahmed's decision): walk-forward book of {b['trades']} trades over {b['weeks']} weeks "
         f"(mean R {b['mean_R']:+.3f} per trade, {b['per_week']:.1f} trades a week); 7-day-block bootstrap, {res['meta']['draws']} draws, seed {SEED}; a year judged after {res['meta']['warm_weeks']} warm weeks; "
         f"drawdown rules compound {res['risk'] * 100:g} % per trade on R, peak counted from the start of the year and restarted after a firing.",
         "LIMITS: the book stands in for both the bot-layer signals (a1) and the live trades (a2); 'edge gone' = the real book moved by a constant (clustering kept, shape not); one history, "
         "about two years of weeks; trades sit on their exit day; the drawdown rules count their peak from the start of the judged year (false stops) or from the change (detection), "
         "which can only make a late detection look later than a peak counted over a long good run."]
    L.append('1) FALSE STOPS while the edge is TRUE (per simulated year): share of years with at least one firing | firings per year | share with 2 or more | median day of the first firing')
    for r in RULES:
        f = res['false_stops'][r[0]]
        L.append(f"   {r[4]:<42}: {f['p_any'] * 100:5.1f} % | {f['eps_per_year']:.2f} | {f['p_two'] * 100:5.1f} % | " + ('-' if f['median_first_day'] is None else f"day {f['median_first_day']:.0f}"))
    for t, det in res['detection'].items():
        L.append(f"2) DETECTION when the true mean R per trade is {float(t):+.2f} (from the change): detected in the year | within 30 / 90 / 180 / 365 days | median days (25-75 %) | median trades")
        for r in RULES:
            d = det[r[0]]
            w = d['within']
            L.append(f"   {r[4]:<42}: {d['detected'] * 100:5.1f} % | " + ' / '.join(f"{w[str(x)] * 100:.0f} %" for x in DETECT_WITHIN_DAYS) + ' | '
                     + ('never' if d['median_days'] is None else f"{d['median_days']:.0f} ({d['p25_days']:.0f}-{d['p75_days']:.0f})") + ' | ' + ('-' if d['median_trades'] is None else f"{d['median_trades']:.0f}"))
    L.append(f"3) ROLLBACK TABLE for a new model (threshold on the mean R of its first n closed trades; a model as good as the book falls under it in about {ROLL_Q * 100:.0f} % of cases): "
             f"one look at n | any look from {ROLL_NMIN} trades up to n | caught when the true mean is 0.00 / -0.10 (one look; any look)")
    for r in res['rollback']:
        c1, c2 = r['caught_fixed'], r['caught_any_look']
        L.append(f"   n {r['n']:>3}: one look {r['thr_fixed']:+.3f} | any look {r['thr_any_look']:+.3f} | caught " + ' / '.join(f"{c1[k] * 100:.0f} %" for k in c1) + ' ; ' + ' / '.join(f"{c2[k] * 100:.0f} %" for k in c2))
    return L


def stoprules_study(D, raw, grid0_ms, folds, tier_usd, stress, draws=DRAWS):
    """Trainer entry: base and stress book (the same convention as spot_report.equity_stop_study; XR.STOP_SLIP_R restored)."""
    import exit_research as XR
    import spot_report as SRp
    prev = XR.STOP_SLIP_R
    out = {}
    try:
        for arm, slip in (('base', 0.0), ('stress', float(stress))):
            XR.STOP_SLIP_R = slip
            sig, sims = SRp.simulate_all(D, raw, grid0_ms, {'CURRENT': dict(plan='CURRENT', moves=(), tie='pess')}, tier_usd)
            sim = sims['CURRENT']
            ix = np.nonzero(np.isfinite(sim['R']))[0]
            tk = ix[XR.portfolio(sig['h'][ix], sig['cid'][ix], sim['hold'][ix], sig['score'][ix], sig['side'][ix], cap=SRp.EQS_CAP)]
            out[arm] = study(sig['h'][tk] + sim['hold'][tk], sim['R'][tk], draws=draws)
            out[arm]['slip'] = slip
    finally:
        XR.STOP_SLIP_R = prev
    return out


def fmt_study(r):
    L = []
    for arm, res in r.items():
        L += fmt(res, title=('BASE ' if arm == 'base' else f"STRESS {res.get('slip', 0):g} R "))
    return L
