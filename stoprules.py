"""Stop-rule numbers for Ahmed's 2027-01-04 decisions (research/trainer only, REPORT ONLY, nothing here touches the bot or any limit).

What it answers, on the walk-forward book (CURRENT plan, cap 5, one position per coin, the T1.5 signals) with a block bootstrap over weeks of that book:
  1. FALSE-STOP RATE per year of every candidate rule AND of rule combinations while the edge is TRUE (the book as it is): share of simulated years with at least one firing, mean number of
     separate firings per year, days paused per year, and what a false stop costs (R of edge not traded while paused).
  2. DETECTION TIME after the edge has gone, two ways: (shift) a constant moved off every trade so the true mean R per trade becomes 0.00 / -0.10 / -0.25; (cap) the big winners cut at a
     cap (the cap is searched until the mean reaches the same targets), which changes the SHAPE of the book, not just its level. Days and trades until the first firing, share detected within 30/90/180/365 days.
  3. ROLLBACK TABLE for a new model: for n closed trades, the threshold on the mean R of those n trades that is crossed by a model as good as the book in ~10 % of cases (one look at n, and any
     look from 20 trades up to n), the share caught when the true mean is 0.00 / -0.10, and the first n with about 80 % caught at -0.10.
  4. EMPIRICAL numbers on the real book, no bootstrap: how often each rule would have fired, worst rolling 50/100 mean, worst closed-trade drawdown, lowest lb95.
  5. BLOCK-LENGTH SENSITIVITY: 14- and 28-day blocks next to the 7-day weeks.

Rules (the live ones are read from config.py: PERF_GUARD_WINDOW 50 / THRESHOLD -0.15 on bot-layer closed signals, LIVE_ROLLING_WINDOW_TRADES 100 / THRESHOLD -0.10 on live trades):
  a1  mean R of the last 50 trades < -0.15      (PERF_GUARD: pauses new signals)
  a2  mean R of the last 100 trades < -0.10     (live rolling guard: forces MANUAL)
  b   mean R of the last 50 trades < -0.10      (a proposed ALERT)
  c   CLOSED-TRADE drawdown (equity after each closed trade, risk per trade compounded on R; NOT instantaneous equity: up to 5 positions are open at once) from its peak <= -6/-8/-10/-12 %,
      at risk per trade 0.25 / 0.30 / 0.35 % (live RISK_PCT is 0.35 %); peak counted from the start of the year, restarted after a firing
  d   lower 95 % bound (mean - 1.96 x day-clustered SE) of the last 300 trades <= 0, looked at after the last trade of every day

Pause model (assumption, printed): a state rule (a1 a2 b d) pauses while it is in its firing state (the window keeps moving on the paper trades); a drawdown firing pauses PAUSE_DD_DAYS days.

Honest limits (printed with the numbers): the walk-forward book stands in for BOTH the bot-layer signals of a1 and the live trades of a2 (live sends only what the cap lets through, so
the two are close, not equal; Q-030); the "edge gone" books are the real book changed (shift keeps clustering, cap changes the shape); the bootstrap resamples whole blocks of ONE history
(about two years), so it cannot show a regime it never contained; trades are placed on their EXIT day (when a live trade enters the record).
"""
import math

import numpy as np

SEED = 20261226
DRAWS = 1000
BLOCK_DAYS = 7
SENS_BLOCKS = (14, 28)
YEAR_DAYS = 364                      # one year judged = 52 weeks
Z95 = 1.96
RISKS = (0.0025, 0.0030, 0.0035)     # compounding risk per trade for the drawdown rules (spot_report.EQS_RISKS; live RISK_PCT is 0.35 %)
RISK = 0.0035                        # the primary one: the live risk
TARGETS = (0.0, -0.10, -0.25)        # the true mean R per trade after the edge has gone
DD_LEVELS = (0.06, 0.08, 0.10, 0.12)
LB_WINDOW = 300
DETECT_WITHIN_DAYS = (30, 90, 180, 365)
ROLL_NS = (30, 50, 75, 100, 150, 200, 250, 300, 400, 500, 600, 800)
ROLL_NMIN = 20
ROLL_Q = 0.10
ROLL_POWER = 0.80
EQ_LEVELS = (0.10, 0.12, 0.15, 0.20)       # closed-trade drawdown levels of the equity table (15 % = the bot's EQUITY_STOP_PCT)
PAUSE_DD_DAYS = 14                   # assumed pause after a drawdown firing (Ahmed's manual resume)
LIVE_TRADES = 81                     # live trades under the CURRENT plan (Ahmed, 2026-12-27) ...
LIVE_SPAN_DAYS = 24.5                # ... over this many days = 3.3 a day (all 159 live trades over 38 days = 4.2 a day; December 60 in 18.5 days = 3.2 a day)


def _dd_rules(risks=RISKS):
    return tuple((f"c{int(round(lv * 100))}@{rk * 100:g}", 'dd', lv, rk, f"c  closed-trade drawdown <= -{lv * 100:g} % (risk {rk * 100:g} %)") for rk in risks for lv in DD_LEVELS)


RULES = (('a1', 'mean', 50, -0.15, 'a1 PERF_GUARD: mean of last 50 < -0.15 R'),
         ('a2', 'mean', 100, -0.10, 'a2 live guard: mean of last 100 < -0.10 R'),
         ('b', 'mean', 50, -0.10, 'b  alert: mean of last 50 < -0.10 R'),
         ('d', 'lb', LB_WINDOW, 0.0, f'd  lb95 of last {LB_WINDOW} <= 0')) + _dd_rules()
_PR = f"{RISK * 100:g}"
PRIMARY_IDS = ('a1', 'a2', 'b', 'd') + tuple(f"c{int(round(lv * 100))}@{_PR}" for lv in DD_LEVELS)
COMBOS = (('live now: a1 + a2', ('a1', 'a2')),
          (f'a1 + a2 + c8@{_PR}', ('a1', 'a2', f'c8@{_PR}')),
          (f'a1 + a2 + c10@{_PR}', ('a1', 'a2', f'c10@{_PR}')),
          ('a1 + a2 + d', ('a1', 'a2', 'd')),
          (f'a1 + a2 + b + d + c10@{_PR}', ('a1', 'a2', 'b', 'd', f'c10@{_PR}')))


# ------------------------------------------------------------------------------------------------ the book and its blocks
def make_book(exit_h, R, block_days=BLOCK_DAYS):
    """exit_h: the hour index each trade closed in; R: its result. -> dict(blocks, n, mean_R, per_block, per_week, per_day, R_all, day_all, bd): blocks[w] = (R of the trades closed in block w in
    closing order, day inside the block); empty blocks are kept (they are part of the history)."""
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
    bd = int(block_days)
    wk = (day - d0) // bd
    blocks = []
    for w in range(int(wk.max()) + 1):
        m = wk == w
        blocks.append((R[m].copy(), (day[m] - d0 - bd * w).astype(np.int64)))
    span = (int(day.max()) - d0 + 1)
    return dict(blocks=blocks, n=int(len(R)), mean_R=float(R.mean()), per_block=float(len(R) / len(blocks)), per_week=float(len(R) / span * 7.0), per_day=float(len(R) / span),
                weeks=len(blocks), bd=bd, R_all=R, day_all=(day - d0).astype(np.int64), span_days=span)


def draw_series(book, n_blocks, rng):
    """n_blocks blocks drawn with replacement and glued: (R, day) with day counting from 0 over the whole series."""
    bd = book['bd']
    idx = rng.integers(0, len(book['blocks']), size=n_blocks)
    Rs, Ds = [], []
    for k, i in enumerate(idx):
        r, d = book['blocks'][int(i)]
        Rs.append(r)
        Ds.append(d + bd * k)
    return np.concatenate(Rs), np.concatenate(Ds)


def warm_blocks(book, need_trades=LB_WINDOW + 40):
    """Good blocks before the year judged, enough for the longest window to be full: at least `need_trades` trades expected, at least 18 weeks of days."""
    bd = book['bd']
    return max(int(math.ceil(18 * 7 / bd)), int(math.ceil(need_trades / max(book['per_block'], 0.1) * 1.25)))


def year_blocks(book):
    return int(math.ceil(YEAR_DAYS / book['bd']))


# ------------------------------------------------------------------------------------------------ the rules
def _episodes(state, lo):
    """Indices (into the points) where `state` turns True, counted from point `lo` on as if the state before it were False."""
    prev = np.concatenate(([False], state[:-1]))
    if lo < len(prev):
        prev[lo] = False
    ev = np.nonzero(state & ~prev)[0]
    return ev[ev >= lo]


def _lb_values(R, day, w, lo=0):
    """-> (ends, lb): the trade index of the last trade of every day (from trade `lo` on, window full) and mean - 1.96 x day-clustered SE of the last w trades."""
    n = len(R)
    if n < w:
        return np.zeros(0, np.int64), np.zeros(0)
    ends = np.nonzero(np.concatenate((day[1:] != day[:-1], [True])))[0]
    ends = ends[(ends + 1 >= w) & (ends >= lo)]
    lb = np.zeros(len(ends))
    for j, e in enumerate(ends):
        Rw, dw = R[e + 1 - w:e + 1], day[e + 1 - w:e + 1]
        starts = np.concatenate(([0], np.nonzero(dw[1:] != dw[:-1])[0] + 1))
        S = np.add.reduceat(Rw, starts)
        cnt = np.diff(np.concatenate((starts, [w]))).astype(np.float64)
        m = float(Rw.mean())
        se = math.sqrt(float(((S - cnt * m) ** 2).sum())) / w
        lb[j] = m - Z95 * se
    return ends.astype(np.int64), lb


def rule_points(kind, R, day, a, b, risk=RISK, lo=0):
    """-> (pts, state, events): pts = trade index of every look, state = whether the rule is in its firing state at that look; for the drawdown rule `events` is True and pts are the firing
    trades themselves (state all True). For 'dd' the risk is `b` when given (a rule tuple carries it there), else `risk`."""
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
        rk = float(b) if b is not None else float(risk)
        ev, eq, peak = [], 1.0, 1.0
        for i in range(lo, n):
            eq *= 1.0 + rk * float(R[i])
            if eq > peak:
                peak = eq
            elif eq <= peak * (1.0 - level):
                ev.append(i)
                eq, peak = 1.0, 1.0                  # after a firing the peak restarts from the equity then
        ev = np.array(ev, dtype=np.int64)
        return ev, np.ones(len(ev), bool), True
    if kind == 'lb':
        ends, lb = _lb_values(R, day, int(a), lo)
        return ends, lb <= float(b), False
    raise ValueError(kind)


def _eval(rule, R, day, lo, risk, day_hi):
    """-> (first trade index or None, number of separate firings, pause intervals [(start_day, end_day)] from trade `lo` on, clipped to day_hi)."""
    _id, kind, a, b, _txt = rule
    pts, st, events = rule_points(kind, R, day, a, b, risk=risk, lo=lo)
    if events:
        sel = pts[pts >= lo]
        ivs = [(int(day[i]), min(int(day[i]) + PAUSE_DD_DAYS, day_hi)) for i in sel]
        return (int(sel[0]) if len(sel) else None), int(len(sel)), ivs
    after = pts >= lo
    if not after.any():
        return None, 0, []
    first_i = np.nonzero(st & after)[0]
    first = int(pts[first_i[0]]) if len(first_i) else None
    lo_pt = int(np.searchsorted(pts, lo))
    ep = _episodes(st, lo_pt)
    off = np.nonzero(~st)[0]
    ivs = []
    for j in ep:
        k = int(np.searchsorted(off, j))
        end = int(day[pts[off[k]]]) if k < len(off) else day_hi
        ivs.append((int(day[pts[j]]), end))
    return first, int(len(ep)), ivs


def _merge(ivs):
    out = []
    for s, e in sorted(ivs):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def _pause_days(ivs, y0, y1):
    return sum(max(0, min(e, y1) - max(s, y0)) for s, e in ivs)


def cap_for_target(R, target):
    """The cap c on winners so that mean(min(R, c)) == target (bisection); None when the target cannot be reached by capping."""
    R = np.asarray(R, dtype=np.float64)
    if not (float(R.min()) < target < float(R.mean())):
        return None
    lo, hi = float(R.min()), float(R.max())
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if float(np.minimum(R, mid).mean()) > target:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


# ------------------------------------------------------------------------------------------------ 1. false stops
def false_stops(book, draws=DRAWS, seed=SEED, rules=RULES, combos=COMBOS):
    rng = np.random.default_rng(seed)
    bd = book['bd']
    ww = warm_blocks(book)
    nb = year_blocks(book)
    y0, y1 = ww * bd, (ww + nb) * bd
    ids = [r[0] for r in rules]
    out = {i: dict(any=0, eps=0, two=0, days=0, first_days=[]) for i in ids}
    cmb = {nm: dict(any=0, eps=0, two=0, days=0) for nm, _m in combos}
    for _ in range(draws):
        R, day = draw_series(book, ww + nb, rng)
        lo = int(np.searchsorted(day, y0))
        ivs_all = {}
        for r in rules:
            first, eps, ivs = _eval(r, R, day, lo, r[3] if r[1] == 'dd' else RISK, y1)
            ivs_all[r[0]] = ivs
            o = out[r[0]]
            o['eps'] += eps
            o['days'] += _pause_days(_merge(ivs), y0, y1)
            if eps:
                o['any'] += 1
                o['first_days'].append(int(day[first]) - y0)
            if eps >= 2:
                o['two'] += 1
        for nm, members in combos:
            mg = _merge([iv for m in members if m in ivs_all for iv in ivs_all[m]])
            c = cmb[nm]
            c['eps'] += len(mg)
            c['days'] += _pause_days(mg, y0, y1)
            c['any'] += 1 if mg else 0
            c['two'] += 1 if len(mg) >= 2 else 0

    def pack(v):
        return dict(p_any=v['any'] / draws, eps_per_year=v['eps'] / draws, p_two=v['two'] / draws, days_paused_per_year=v['days'] / draws,
                    days_per_stop=(v['days'] / v['eps'] if v['eps'] else None), median_first_day=(float(np.median(v['first_days'])) if v.get('first_days') else None))
    return {k: pack(v) for k, v in out.items()}, {nm: pack(v) for nm, v in cmb.items()}, dict(draws=draws, warm_blocks=ww, year_blocks=nb, block_days=bd)


# ------------------------------------------------------------------------------------------------ 2. detection
def detection(book, target, draws=DRAWS, seed=SEED + 1, rules=RULES, mode='shift'):
    """Edge gone from the start of the judged year on. mode 'shift': every trade moved by (target - book mean). mode 'cap': winners cut at the cap that brings the book mean to `target`
    (None when that cannot be done). -> dict per rule; for 'cap' also under key '_cap' the cap used."""
    rng = np.random.default_rng(seed)
    bd = book['bd']
    ww = warm_blocks(book)
    nb = year_blocks(book)
    y0 = ww * bd
    shift = float(target) - book['mean_R']
    cap = cap_for_target(book['R_all'], float(target)) if mode == 'cap' else None
    if mode == 'cap' and cap is None:
        return None
    day_hi = (ww + nb) * bd
    out = {r[0]: dict(days=[], trades=[]) for r in rules}
    for _ in range(draws):
        R, day = draw_series(book, ww + nb, rng)
        lo = int(np.searchsorted(day, y0))
        Rb = R.copy()
        if mode == 'cap':
            Rb[lo:] = np.minimum(Rb[lo:], cap)
        else:
            Rb[lo:] += shift
        for r in rules:
            first, _eps, _iv = _eval(r, Rb, day, lo, r[3] if r[1] == 'dd' else RISK, day_hi)
            if first is not None:
                out[r[0]]['days'].append(int(day[first]) - y0 + 1)
                out[r[0]]['trades'].append(first - lo + 1)
    res = {}
    for r in rules:
        d, t = out[r[0]]['days'], out[r[0]]['trades']
        res[r[0]] = dict(detected=len(d) / draws, within={str(x): sum(1 for v in d if v <= x) / draws for x in DETECT_WITHIN_DAYS},
                         median_days=(float(np.median(d)) if d else None), p25_days=(float(np.percentile(d, 25)) if d else None), p75_days=(float(np.percentile(d, 75)) if d else None),
                         median_trades=(float(np.median(t)) if t else None))
    if mode == 'cap':
        res['_cap'] = cap
    return res


# ------------------------------------------------------------------------------------------------ 3. rollback table
def rollback_table(book, ns=ROLL_NS, draws=DRAWS, seed=SEED + 2, targets=(0.0, -0.10), n_min=ROLL_NMIN, q=ROLL_Q):
    rng = np.random.default_rng(seed)
    nmax = int(max(ns))
    blocks = int(math.ceil(nmax / max(book['per_block'], 0.1) * 1.6)) + 4
    G = np.zeros((draws, nmax))
    for i in range(draws):
        while True:
            R, _d = draw_series(book, blocks, rng)
            if len(R) >= nmax:
                break
            blocks += 4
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


def first_n_power(rows, target='-0.1', power=ROLL_POWER):
    """-> (first n with >= power caught at one look, first n with >= power caught at any look); None when the table never gets there."""
    f = [r['n'] for r in rows if r['caught_fixed'][target] >= power]
    a = [r['n'] for r in rows if r['caught_any_look'][target] >= power]
    return (f[0] if f else None), (a[0] if a else None)


# ------------------------------------------------------------------------------------------------ 4. empirical (no bootstrap)
def empirical(book, rules=RULES):
    R, day = book['R_all'], book['day_all']
    n = len(R)
    out = dict(trades=n, days=book['span_days'], rules={}, worst={})
    day_hi = int(day.max()) + 1
    for r in rules:
        first, eps, ivs = _eval(r, R, day, 0, r[3] if r[1] == 'dd' else RISK, day_hi)
        out['rules'][r[0]] = dict(firings=eps, first_day=(int(day[first]) if first is not None else None), days_paused=_pause_days(_merge(ivs), 0, day_hi))
    c = np.concatenate(([0.0], np.cumsum(R)))
    for w in (50, 100):
        out['worst'][f'mean{w}'] = float(((c[w:] - c[:-w]) / w).min()) if n >= w else None
    for rk in RISKS:
        eq = np.cumprod(1.0 + rk * R)
        peak = np.maximum.accumulate(np.concatenate(([1.0], eq)))[1:]
        out['worst'][f'dd@{rk * 100:g}'] = float((eq / peak - 1.0).min())
    ends, lb = _lb_values(R, day, LB_WINDOW)
    out['worst']['lb300'] = float(lb.min()) if len(lb) else None
    out['worst']['lb300_last'] = float(lb[-1]) if len(lb) else None
    return out


# ------------------------------------------------------------------------------------------------ the whole study
def _scenarios(book, draws, seed, rules, with_cap=True, targets=TARGETS):
    fs, cmb, meta = false_stops(book, draws, seed, rules)
    det = {str(t): detection(book, t, draws, seed + 1, rules, 'shift') for t in targets}
    cap = {str(t): detection(book, t, draws, seed + 1, tuple(r for r in rules if r[0] in PRIMARY_IDS), 'cap') for t in targets} if with_cap else {}
    return dict(false_stops=fs, combos=cmb, meta=meta, detection=det, detection_cap=cap)


def equity_table(exit_h, R, draws=DRAWS, seed=SEED + 3, risks=RISKS, levels=EQ_LEVELS):
    """Closed-trade equity of ONE book (R = the result per trade already multiplied by its size weight: c2 on = R * w, c2 off = R): per risk the EMPIRICAL worst drawdown from the peak and the
    worst equity vs the start, and over `draws` simulated years of 7-day blocks (no warm-up: every year starts at its baseline) the share of years in which (a) the drawdown FROM THE PEAK
    reaches each level, (b) the equity falls that far BELOW THE START (the bot's EQUITY_STOP_PCT reads a fixed baseline, so (b) is the real stop), and the median / 5th-worst-percentile
    maximum drawdown. Trades sit on their exit day; equity updates after each closed trade (not intraday)."""
    book = make_book(exit_h, R)
    nb = year_blocks(book)
    rng = np.random.default_rng(seed)
    years = [draw_series(book, nb, rng)[0] for _ in range(draws)]
    out = {}
    for rk in risks:
        def stats(Rs):
            eq = np.cumprod(1.0 + rk * Rs)
            pk = np.maximum.accumulate(np.concatenate(([1.0], eq)))[1:]
            return float((eq / pk - 1.0).min()), float(eq.min() - 1.0)
        e_dd, e_vs = stats(book['R_all'])
        sims = np.array([stats(y) for y in years])
        dd, vs = sims[:, 0], sims[:, 1]
        out[f"{rk * 100:g}"] = dict(emp_dd=e_dd, emp_vs_start=e_vs, med_dd=float(np.median(dd)), q05_dd=float(np.quantile(dd, 0.05)), med_vs_start=float(np.median(vs)),
                                    p_dd={f"{lv * 100:g}": float((dd <= -lv).mean()) for lv in levels}, p_stop={f"{lv * 100:g}": float((vs <= -lv).mean()) for lv in levels})
    return out


def fmt_equity(eq, title):
    """eq = {'c2 off': equity_table(...), 'c2 on': ...}."""
    L = [f"6) {title}EQUITY AND THE 15 % EQUITY STOP, closed-trade equity of the walk-forward book, c2 OFF (the live setting) vs c2 ON (same-direction trades beyond 3 at half size): worst drawdown from the peak / worst equity vs the START of the history (the bot's equity stop reads a fixed start baseline), and over simulated years of 7-day blocks the share of years whose drawdown from the peak reaches 10 / 12 / 15 / 20 % and the share whose equity falls 10 / 12 / 15 / 20 % below the START (= the equity stop at 15 %); median and 5th-worst-percentile yearly drawdown"]
    for name, tb in eq.items():
        for rk, v in tb.items():
            L.append(f"   {name:<7} risk {rk:>4} %: history {v['emp_dd'] * 100:6.1f} % / {v['emp_vs_start'] * 100:6.1f} % | from peak "
                     + ' / '.join(f"{v['p_dd'][k] * 100:4.0f} %" for k in v['p_dd']) + ' | below start ' + ' / '.join(f"{v['p_stop'][k] * 100:4.0f} %" for k in v['p_stop'])
                     + f" | year dd median {v['med_dd'] * 100:.1f} % / 5th worst {v['q05_dd'] * 100:.1f} %")
    return L


def study(exit_h, R, draws=DRAWS, seed=SEED, block_sens=SENS_BLOCKS):
    book = make_book(exit_h, R)
    main = _scenarios(book, draws, seed, RULES)
    rb = rollback_table(book, draws=draws, seed=seed + 2)
    res = dict(book=dict(trades=book['n'], weeks=book['weeks'], mean_R=book['mean_R'], per_week=book['per_week'], per_day=book['per_day'], days=book['span_days']),
               meta=main['meta'], false_stops=main['false_stops'], combos=main['combos'], detection=main['detection'], detection_cap=main['detection_cap'],
               rollback=rb, first_n=dict(zip(('one_look', 'any_look'), first_n_power(rb))), empirical=empirical(book), sens={})
    prim = tuple(r for r in RULES if r[0] in PRIMARY_IDS)
    for bd in block_sens:
        b2 = make_book(exit_h, R, block_days=bd)
        sc = _scenarios(b2, draws, seed, prim, with_cap=False, targets=(0.0, -0.10))
        rb2 = rollback_table(b2, ns=(100, 200, 300, 400, 500, 600, 800), draws=draws, seed=seed + 2)
        sc['first_n'] = dict(zip(('one_look', 'any_look'), first_n_power(rb2)))
        res['sens'][str(bd)] = sc
    return res


def _row_fs(label, f):
    return (f"   {label:<42}: {f['p_any'] * 100:5.1f} % | {f['eps_per_year']:.2f} | {f['p_two'] * 100:5.1f} % | {f['days_paused_per_year']:5.1f} | "
            + ('-' if f['days_per_stop'] is None else f"{f['days_per_stop']:.1f}"))


def _row_det(label, d):
    w = d['within']
    return (f"   {label:<42}: {d['detected'] * 100:5.1f} % | " + ' / '.join(f"{w[str(x)] * 100:.0f} %" for x in DETECT_WITHIN_DAYS) + ' | '
            + ('never' if d['median_days'] is None else f"{d['median_days']:.0f} ({d['p25_days']:.0f}-{d['p75_days']:.0f})") + ' | ' + ('-' if d['median_trades'] is None else f"{d['median_trades']:.0f}"))


def fmt(res, title='', live_rate=LIVE_TRADES / LIVE_SPAN_DAYS):
    b = res['book']
    txt = {r[0]: r[4] for r in RULES}
    L = [f"STOP-RULE NUMBERS {title}(report only; every limit and every rule stays Ahmed's decision): walk-forward book of {b['trades']} trades over {b['days']} days / {b['weeks']} weeks "
         f"(mean R {b['mean_R']:+.3f} per trade, {b['per_week']:.1f} trades a week = {b['per_day']:.2f} a day); block bootstrap (7-day weeks; 14 / 28-day below), {res['meta']['draws']} draws, seed {SEED}; "
         f"a year judged after {res['meta']['warm_blocks']} warm blocks; rule c = CLOSED-TRADE drawdown (equity after each closed trade, not intraday; up to 5 positions open), risk per trade "
         f"{' / '.join(f'{x * 100:g}' for x in RISKS)} % (live 0.35 %), peak counted from the start of the year and restarted after a firing; pause model: a state rule pauses while firing, a drawdown "
         f"firing pauses {PAUSE_DD_DAYS} days (assumption).",
         "LIMITS: the book stands in for both the bot-layer signals (a1) and the live trades (a2); 'edge gone' = shift (constant, clustering kept) or cap (big winners cut, shape changed); one history, "
         "about two years of weeks; trades sit on their exit day; the drawdown rules count their peak from the start of the judged year (false stops) or from the change (detection)."]
    hdr = 'share of years with at least one firing | firings per year | share with 2 or more | days paused per year | days per stop'
    L.append('1) FALSE STOPS while the edge is TRUE (per simulated year): ' + hdr)
    for r in RULES:
        L.append(_row_fs(r[4], res['false_stops'][r[0]]))
    L.append('1b) COMBINATIONS (any member fires = pause; overlapping pauses merged): ' + hdr)
    for nm, f in res['combos'].items():
        L.append(_row_fs(nm, f))
    ev = b['mean_R'] * b['per_day']
    L.append(f"   cost of a false stop in R (edge not traded while paused = days per stop x {b['per_day']:.2f} trades a day x {b['mean_R']:+.3f} R): "
             + '; '.join(f"{nm} {f['days_per_stop'] * ev:+.2f} R" for nm, f in res['combos'].items() if f['days_per_stop'] is not None))
    for t, det in res['detection'].items():
        L.append(f"2) DETECTION (shift) when the true mean R per trade is {float(t):+.2f} (from the change): detected in the year | within 30 / 90 / 180 / 365 days | median days (25-75 %) | median trades")
        for r in RULES:
            L.append(_row_det(r[4], det[r[0]]))
    for t, det in res['detection_cap'].items():
        if det is None:
            L.append(f"2b) DETECTION (cap) for a true mean {float(t):+.2f}: cannot be reached by cutting winners")
            continue
        L.append(f"2b) DETECTION (cap: winners cut at +{det['_cap']:.2f} R, true mean R per trade {float(t):+.2f}): detected in the year | within 30 / 90 / 180 / 365 days | median days (25-75 %) | median trades")
        for r in RULES:
            if r[0] in PRIMARY_IDS:
                L.append(_row_det(r[4], det[r[0]]))
    L.append(f"3) ROLLBACK TABLE for a new model (threshold on the mean R of its first n closed trades; a model as good as the book falls under it in about {ROLL_Q * 100:.0f} % of cases): "
             f"one look at n | any look from {ROLL_NMIN} trades up to n | caught when the true mean is 0.00 / -0.10 (one look; any look) | days at the live rate {live_rate:.2f} trades a day "
             f"({LIVE_TRADES} live trades of the CURRENT plan over {LIVE_SPAN_DAYS:g} days, Ahmed's figure) / at the book rate {b['per_day']:.2f}")
    for r in res['rollback']:
        c1, c2 = r['caught_fixed'], r['caught_any_look']
        L.append(f"   n {r['n']:>3}: one look {r['thr_fixed']:+.3f} | any look {r['thr_any_look']:+.3f} | caught " + ' / '.join(f"{c1[k] * 100:.0f} %" for k in c1) + ' ; '
                 + ' / '.join(f"{c2[k] * 100:.0f} %" for k in c2) + f" | {r['n'] / live_rate:.0f} d / {r['n'] / b['per_day']:.0f} d")
    fn = res['first_n']
    L.append(f"   first n with about {ROLL_POWER * 100:.0f} % caught at a true mean of -0.10 (about {ROLL_Q * 100:.0f} % false rollbacks): one look "
             + (f"n {fn['one_look']} ({fn['one_look'] / live_rate:.0f} d at the live rate)" if fn['one_look'] else f"not reached by n {max(ROLL_NS)}")
             + '; any look ' + (f"n {fn['any_look']} ({fn['any_look'] / live_rate:.0f} d at the live rate)" if fn['any_look'] else f"not reached by n {max(ROLL_NS)}"))
    em = res['empirical']
    wst = em['worst']
    L.append(f"4) EMPIRICAL on the real book ({em['trades']} trades, {em['days']} days, no bootstrap): worst rolling mean of 50 {wst['mean50']:+.3f} / of 100 {wst['mean100']:+.3f} R; worst closed-trade drawdown "
             + ' / '.join(f"{wst[f'dd@{rk * 100:g}'] * 100:.1f} % (risk {rk * 100:g} %)" for rk in RISKS)
             + f"; lowest lb95 of 300 {wst['lb300']:+.3f} (latest {wst['lb300_last']:+.3f}). Times each rule would have fired over the whole book (separate firings; days paused; first firing on day):")
    for r in RULES:
        e = em['rules'][r[0]]
        L.append(f"   {r[4]:<42}: {e['firings']} firings | {e['days_paused']} days paused | " + ('never' if e['first_day'] is None else f"day {e['first_day']}"))
    for bd, sc in res['sens'].items():
        L.append(f"5) BLOCK-LENGTH SENSITIVITY, {bd}-day blocks (same rules, primary risk {RISK * 100:g} % only): false stops | combinations | detection (shift) at 0.00 and -0.10 | first n for 80 % at -0.10")
        L.append('   false stops: ' + hdr)
        for r in RULES:
            if r[0] in PRIMARY_IDS:
                L.append(_row_fs(r[4], sc['false_stops'][r[0]]))
        for nm, f in sc['combos'].items():
            L.append(_row_fs(nm, f))
        for t, det in sc['detection'].items():
            L.append(f"   detection (shift) true mean {float(t):+.2f}: detected | within 30 / 90 / 180 / 365 days | median days | median trades")
            for r in RULES:
                if r[0] in PRIMARY_IDS:
                    L.append(_row_det(r[4], det[r[0]]))
        f2 = sc['first_n']
        L.append(f"   first n with about 80 % caught at -0.10: one look {f2['one_look'] or 'not reached'}; any look {f2['any_look'] or 'not reached'}")
    return L


def stoprules_study(D, raw, grid0_ms, folds, tier_usd, stress, draws=DRAWS):
    """Trainer entry: base and stress book (the same convention as spot_report.equity_stop_study; XR.STOP_SLIP_R restored). Block sensitivity on the base arm only (cost)."""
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
            eh, Rk = sig['h'][tk] + sim['hold'][tk], sim['R'][tk]
            out[arm] = study(eh, Rk, draws=draws, block_sens=(SENS_BLOCKS if arm == 'base' else ()))
            wc2 = XR.same_direction_weights(sig['h'][tk], sim['hold'][tk], sig['side'][tk], cid=sig['cid'][tk], score=sig['score'][tk])
            out[arm]['eq'] = {'c2 off': equity_table(eh, Rk, draws=draws), 'c2 on': equity_table(eh, Rk * wc2, draws=draws)}
            out[arm]['c2_halved'] = int((wc2 < 1).sum())
            out[arm]['slip'] = slip
    finally:
        XR.STOP_SLIP_R = prev
    return out


def fmt_study(r):
    L = []
    for arm, res in r.items():
        ttl = 'BASE ' if arm == 'base' else f"STRESS {res.get('slip', 0):g} R "
        L += fmt(res, title=ttl)
        if res.get('eq'):
            L += fmt_equity(res['eq'], ttl) + [f"   (c2 halves {res.get('c2_halved')} of {res['book']['trades']} trades; the weights are fixed per trade and carried through the block shuffle, so the concurrency that triggers them is not re-simulated)"]
    return L
