"""Research brain v1 (docs/RESEARCH_AUTOPILOT.md section 12). REPORT ONLY, research. Never trades, never touches an account, never runs generated code.

An IDEA is a configuration {family, params} of a reviewed family that is already in this repo; the brain only chooses parameters from the family's fixed grid.
  propose()      ledger / studies + the family registry -> ranked ideas + logged rejections (near-duplicates of failed ideas, paused families, repeats)
  freeze()       renders the family's FROZEN template per idea, writes research/autopilot/YYYY-MM/<id>.md + month.json, appends ledger rows (sha256 in `note`)
  verify_month() the trainer refuses an idea whose prereg file is missing, changed after the freeze, or whose sha256 is not in the ledger
  autopsy()      the loss autopsy (v1.1): clusters of the control's losing trades on the FIRST half-years of the search window -> F-FILTER proposals (counted as a trial batch)
  run_month()    all of the month's ideas on ONE shared walk-forward per (window, seed), each under its time guard; Holm across EVERY idea of the month
  report()       the research Telegram text, summary.json (RESEARCH_AUTOPILOT section 8) and the rows for research/lab/studies.csv / brain_queue.csv
Local use (Lane B): `python brain.py propose --month 2026-12` / `python brain.py freeze --month 2026-12 --max 4`; the trainer runs a frozen month with MONTHLY_BRAIN=true,
or proposes + freezes + runs by itself on day 4 with MONTHLY_BRAIN_AUTO=true (monthly_job._brain_auto: the frozen preregs go to the bucket BEFORE any number of an idea exists)."""
import calendar
import csv
import hashlib
import io
import itertools
import json
import os
import re
import sys
import time

import numpy as np

REPO = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(REPO, 'research', 'lab', 'ledger.csv')
STUDIES = os.path.join(REPO, 'research', 'lab', 'studies.csv')
TEMPLATES = os.path.join(REPO, 'research', 'autopilot', 'templates')
MONTHS = os.path.join(REPO, 'research', 'autopilot')
LEDGER_COLS = ('id', 'family', 'parameters', 'date', 'proposed_by', 'search_window_result', 'holdout_look', 'status', 'note')
FROZEN_MARK = 'TEMPLATE STATUS: FROZEN'
GATE0_END_MS = 1796169600000              # 2026-12-02 00:00 UTC: the Gate-0 pin, used by every brain month up to and including 2026-12
LAST_PINNED_MONTH = '2026-12'


def month_end_ms(month):
    """The data end of a brain month (Ahmed 2026-12-09, QA finding 2): the months up to 2026-12 keep the Gate-0 pin (the frozen 2026-12 prereg says so); every later month ends at the
    START of that month (UTC 00:00 on day 1), so the data advances by itself and the control's window is never older than a month."""
    import calendar
    if not re.match(r'^\d{4}-\d{2}$', month or ''):
        raise BrainStop('month must be YYYY-MM')
    if month <= LAST_PINNED_MONTH:
        return GATE0_END_MS
    y, m = int(month[:4]), int(month[5:])
    return int(calendar.timegm((y, m, 1, 0, 0, 0)) * 1000)


SEEDS = (7, 11, 13)
ALPHA = 0.05                              # the YEARLY family level of the brain (Holm covers one month at a time)
ALPHA_MONTH = ALPHA / 12                  # reviewer round 2026-12-26: each month spends 1/12 of the yearly level, so twelve months of looks do not add up to ~46 % of a false win; the verdict bar of a month
MAX_IDEAS = 6                             # Ahmed 2026-12-08: 4-8 ideas a month
IDEA_LIMIT_S = 90 * 60                    # RESEARCH_AUTOPILOT section 6: <= 90 min per idea (its own share; the shared walk-forward is counted once for the month)
MONTH_LIMIT_S = 8 * 3600
FAILED_WORDS = ('NO EVIDENCE', 'NOT PASSED', 'NOT READ', 'WORSE', 'FRAGILE', 'STOP', 'CLOSED', 'DROPPED', 'NOT COMPLETED')

SIZE_COMPONENTS = ('confidence', 'concentration', 'regime', 'drawdown')       # RM1 (a, b, c, d) = s1rm1_research.fit_and_size(free=...)
FAMILIES = {
    'F-SIZE': dict(status='ACTIVE', runner='size', target='F0x sizing overlay (RM1 components, equal realised mean risk vs flat K0)',
                   grid={c: (0, 1) for c in SIZE_COMPONENTS}, max_on=2, cost_s=10, tests=('RR', 'IMP')),
    'F-FILTER': dict(status='ACTIVE', runner='filter', target='F0x minus the signals that match ONE entry-time rule (the portfolio re-ranked, freed slots refilled) vs F0x',
                     grid=None, cost_s=20, tests=('IMP',)),                 # ideas come ONLY from the loss autopsy (evidence first), never from a blind grid
    'F-COOLDOWN': dict(status='ACTIVE', runner='filter', target='F0x with a cooldown after a stop-loss exit on the same coin + side (the portfolio re-run, freed slots refilled) vs F0x',
                       grid=None, cost_s=25, tests=('IMP',)),            # human-proposed (Ahmed 2026-12-08, entry check I-003), evidence first; never a blind grid
    'F-EXIT': dict(status='PAUSED', why='Ahmed 2026-12-07: exit family closed for the current S0 book (RESULTS_LAB4_PIT); only a NEW family with NEW inputs'),
    'F-MKT': dict(status='HUMAN', why='R-model v3 is human-preregistered (PREREG_DRAFT_R_MODEL_V3); needs the archive downloader'),
    'F-FEAT': dict(status='NO_RUNNER', why='needs the archive downloader + family code'),
    'F-HOR': dict(status='NO_RUNNER', why='family code not built'),
    'F-MR': dict(status='NO_RUNNER', why='family code not built'),
    'F-EVENT': dict(status='NO_RUNNER', why='family code not built'),
}
# studies decided before the brain, as signatures (studies.csv decides whether they failed)
HISTORY = {'RM1': ('F-SIZE', dict(confidence=1, concentration=1, regime=1, drawdown=1)),
           'I-001': ('F-SIZE', dict(confidence=0, concentration=1, regime=0, drawdown=0))}


# F-FILTER / loss autopsy (v1.1). Every feature is a column of the champion's own feature list, read from the trainer's float32 X row of the signal (coin, hour): the bot's shadow
# book reads the SAME value from that cycle's X row (interface agreed with Lane A 2026-12-08; research/brain/winners/<id>.json reaches the bot only through a gated train).
FILTER_FEATURES = ('btc_ret24', 'btc_ret168', 'btc_d_ema200', 'ret24', 'ret168', 'atrp', 'd_ema200', 'rsi14', 'adx', 'bbw_rank')
FILTER_LEVELS = ('bottom', 'top')                 # the bottom / top tercile; cuts fitted per fold on the EARLIER folds' candidate signals (no outcome is used)
HOUR_BLOCKS = (0, 1, 2, 3)                        # UTC hour // 6
SIDES = ('both', 'L', 'S')
MIN_FILTER_FIT = 300                              # earlier candidates needed before a fold's cut exists (else the fold is unfiltered)
AUTOPSY_SCAN_HALVES = 2                           # the autopsy reads only the first 2 half-years of the search window; F-FILTER verdicts read only the half-years after them
AUTOPSY_MIN_N = 50
AUTOPSY_T = -2.0                                  # a cluster is flagged when its mean R is below the book's by a day-clustered t <= -2
AUTOPSY_MAX_IDEAS = 3


class BrainStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ files
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def _failed(text):
    """Failed = a failure word and NO test passed (an idea with RR PASS / IMP NO EVIDENCE is not a failure; 'FRAGILE (passes unstressed ...)' still is)."""
    t = (text or '').upper()
    return any(w in t for w in FAILED_WORDS) and not re.search(r"(?<![A-Z])PASS(?![A-Z])", t)


def sig_key(family, params):
    return family + ' ' + json.dumps({k: params[k] for k in sorted(params)}, sort_keys=True)


def history(ledger_rows, studies_rows):
    """[(family, params, failed, source id)] of everything already tested or frozen."""
    st = {r.get('id'): r for r in studies_rows}
    out = []
    for sid, (fam, prm) in HISTORY.items():
        r = st.get(sid) or next((x for x in ledger_rows if x.get('id') == sid), None)
        if r is not None:
            out.append((fam, dict(prm), _failed((r.get('verdict') or '') + ' ' + (r.get('status') or '')), sid))
    for r in ledger_rows:
        p = r.get('parameters') or ''
        if p.startswith('brain '):
            try:
                prm = json.loads(p[6:])
            except ValueError:
                continue
            out.append((r.get('family'), prm, _failed((r.get('status') or '') + ' ' + (r.get('search_window_result') or '')), r.get('id')))
    return out


# ------------------------------------------------------------------------------------------------ propose
def candidates(family):
    f = FAMILIES[family]
    if not f.get('grid'):
        return
    names = list(f['grid'])
    for combo in itertools.product(*(f['grid'][n] for n in names)):
        prm = dict(zip(names, combo))
        if family == 'F-SIZE' and not (1 <= sum(prm.values()) <= f['max_on']):
            continue
        yield prm


def grid_distance(family, a, b):
    if family == 'F-COOLDOWN':                    # one step per grid window (12 / 24 / 48 h) and one for another side set
        ia, ib = (COOLDOWN_GRID.index(x['cooldown_h']) if x.get('cooldown_h') in COOLDOWN_GRID else 99 for x in (a, b))
        return abs(ia - ib) + int(a.get('side') != b.get('side'))
    if family == 'F-FILTER':                      # another feature = another idea; the same rule on another side or the next hour block = one step; bottom vs top tercile = 2 (opposite tails)
        if a.get('feature') != b.get('feature'):
            return 99
        la, lb = a.get('level'), b.get('level')
        lv = 0 if la == lb else (abs(int(la) - int(lb)) if isinstance(la, int) and isinstance(lb, int) else 2)
        return lv + int(a.get('side') != b.get('side'))
    g = FAMILIES[family]['grid']
    return sum(abs(g[n].index(a[n]) - g[n].index(b[n])) for n in g)


def template_frozen(family, templates_dir=TEMPLATES):
    p = os.path.join(templates_dir, family + '.md')
    return os.path.exists(p) and FROZEN_MARK in open(p, encoding='utf-8').read()


def propose(ledger_rows, studies_rows, max_ideas=MAX_IDEAS, families=None, extra=None, templates_dir=None):
    """Returns (ideas, rejections). An idea is REJECTED when its family is not ACTIVE, when its family template is not frozen yet (templates_dir given), when it repeats an idea
    already tested or frozen, or when it is within ONE grid step of a FAILED idea of the same family (RESEARCH_AUTOPILOT section 4).
    `extra` = evidence-based proposals (the loss autopsy, strongest first; at most AUTOPSY_MAX_IDEAS kept); they rank before the grid ideas. Grid ranking: fewer active components
    first (the simplest change), then the family's component order (deterministic)."""
    fams = families or FAMILIES
    hist = history(ledger_rows, studies_rows)
    seen = {sig_key(f, p) for f, p, _, _ in hist}
    ideas, rej, ev = [], [], []

    def check(fam, prm, source, more):
        if templates_dir is not None and not template_frozen(fam, templates_dir):
            rej.append(dict(family=fam, params=prm, reason="template not frozen yet (Claude review, then Ahmed's OK)"))
            return
        k = sig_key(fam, prm)
        if k in seen:
            rej.append(dict(family=fam, params=prm, reason='already tested or frozen'))
            return
        near = [sid for hf, hp, failed, sid in hist if failed and hf == fam and grid_distance(fam, prm, hp) <= 1]
        if near:
            rej.append(dict(family=fam, params=prm, reason=f"near-duplicate of failed {', '.join(near)} (<= 1 grid step)"))
            return
        seen.add(k)
        more.append(dict(family=fam, params=prm, source=source, cost_s=fams[fam]['cost_s']))

    for x in extra or []:
        f = fams.get(x['family'])
        if f is None or f['status'] != 'ACTIVE':
            rej.append(dict(family=x['family'], params=x['params'], reason='family not ACTIVE'))
            continue
        n0 = len(ev)
        check(x['family'], dict(x['params']), x.get('source', 'autopsy'), ev)
        if len(ev) > n0:
            ev[-1]['evidence'] = x.get('evidence', '')
    for x in ev[AUTOPSY_MAX_IDEAS:]:
        rej.append(dict(family=x['family'], params=x['params'], reason=f'over the autopsy share ({AUTOPSY_MAX_IDEAS} ideas)'))
    ev = ev[:AUTOPSY_MAX_IDEAS]
    for fam, f in fams.items():
        if f['status'] != 'ACTIVE':
            rej.append(dict(family=fam, params=None, reason=f"family {f['status']}: {f.get('why', '')}"))
            continue
        for prm in candidates(fam):
            check(fam, prm, 'ledger', ideas)
    ideas.sort(key=lambda x: (sum(x['params'].values()), x['family'], tuple(i for i, n in enumerate(FAMILIES[x['family']]['grid']) if x['params'][n])))
    ideas = ev + ideas
    for x in ideas[max_ideas:]:
        rej.append(dict(family=x['family'], params=x['params'], reason=f'over the month budget ({max_ideas} ideas)'))
    return ideas[:max_ideas], rej


# ------------------------------------------------------------------------------------------------ freeze / verify
def _sha(text):
    return hashlib.sha256(text.replace('\r\n', '\n').encode('utf-8')).hexdigest()


def filter_text(prm):
    sd = {'both': 'LONG and SHORT', 'L': 'LONG', 'S': 'SHORT'}[prm['side']]
    if 'cooldown_h' in prm:
        return (f"skip a {sd} signal when the book's own last trade on the SAME coin and side ended with a stop-loss exit and the signal hour is within {prm['cooldown_h']} h of that exit "
                '(the stop-loss history of the arm\'s own taken trades; exits that already happened only)')
    f, lv = prm['feature'], prm['level']
    if f == 'hour':
        what = f'whose signal hour is in UTC {6 * int(lv):02d}:00-{6 * int(lv) + 5:02d}:59'
    elif f == 'dow':
        what = 'on Saturday / Sunday (dow >= 5)'
    else:
        what = f"whose {f} is in the {lv.upper()} tercile (cut fitted per fold on the earlier folds' candidate signals, >= {MIN_FILTER_FIT} of them, else the fold is unfiltered)"
    return f'skip {sd} signals {what}'


def idea_label(it):
    if it['family'] == 'F-COOLDOWN':
        return f"cooldown {it['params']['cooldown_h']} h after SL, {it['params']['side']}"
    if it['family'] == 'F-FILTER':
        p = it['params']
        return f"{p['feature']} {p['level']} {p['side']}"
    return '+'.join(c for c, x in it['params'].items() if x)


def render(template, idea, month, n_ideas, n_tests=None):
    if FROZEN_MARK not in template:
        raise BrainStop(f"the {idea['family']} template is not frozen (needs the line '{FROZEN_MARK}', set by a human)")
    on = [n for n, v in idea['params'].items() if v]
    rep = {'{{end_ms}}': str(month_end_ms(month)), '{{id}}': idea['id'], '{{family}}': idea['family'], '{{month}}': month, '{{params}}': json.dumps(idea['params'], sort_keys=True),
           '{{components}}': ', '.join(on) or '-', '{{n_ideas}}': str(n_ideas), '{{holm_size}}': str(n_tests or 2 * n_ideas), '{{target}}': FAMILIES[idea['family']]['target'],
           '{{filter}}': filter_text(idea['params']) if idea['family'] in ('F-FILTER', 'F-COOLDOWN') else '-', '{{evidence}}': idea.get('evidence') or '-'}
    out = template
    for a, b in rep.items():
        out = out.replace(a, b)
    if '{{' in out:
        raise BrainStop('unrendered placeholder in the template: ' + re.findall(r'\{\{[^}]*\}\}', out)[0])
    return out


def freeze(ideas, month, today, ledger_path=LEDGER, months_dir=MONTHS, templates_dir=TEMPLATES, rel_fmt='research/autopilot/{month}/{id}.md'):
    """Writes one prereg per idea + month.json and appends one ledger row per idea (existing columns; the sha256 goes into `note`). Refuses an existing month."""
    if not re.match(r'^\d{4}-\d{2}$', month):
        raise BrainStop('month must be YYYY-MM')
    d = os.path.join(months_dir, month)
    if os.path.exists(os.path.join(d, 'month.json')):
        raise BrainStop(f'{month} is already frozen (a change is a NEW idea next month)')
    os.makedirs(d, exist_ok=True)
    man = dict(schema=1, month=month, frozen_at=today, holm='all ideas of the month: RISK REDUCTION and IMPROVEMENT per idea, base and stress separately', ideas=[])
    rows = []
    n_tests = sum(len(FAMILIES[x['family']].get('tests', ('RR', 'IMP'))) for x in ideas)
    used = [int(m.group(1)) for r in (read_csv(ledger_path) if os.path.exists(ledger_path) else []) for m in [re.match(rf'^A-{month}-(\d+)$', r.get('id') or '')] if m]
    base = max(used, default=0)                      # QA finding 1: a month that already has ids (a human-frozen A-<month>-01 in the ledger) is numbered AFTER them, never again from 01
    for i, idea in enumerate(ideas, 1):
        idea = dict(idea, id=f'A-{month}-{base + i:02d}')
        with open(os.path.join(templates_dir, idea['family'] + '.md'), encoding='utf-8') as f:
            text = render(f.read(), idea, month, len(ideas), n_tests)
        rel = rel_fmt.format(month=month, id=idea['id'])
        with open(os.path.join(d, idea['id'] + '.md'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        h = _sha(text)
        man['ideas'].append(dict(id=idea['id'], family=idea['family'], params=idea['params'], prereg=rel, sha256=h, source=idea.get('source'), evidence=idea.get('evidence')))
        rows.append(dict(id=idea['id'], family=idea['family'], parameters='brain ' + json.dumps(idea['params'], sort_keys=True), date=today,
                         proposed_by=f"brain v1 ({idea.get('source')})", search_window_result='', holdout_look='no', status='FROZEN', note=f'prereg sha256 {h}; {rel}'))
    with open(os.path.join(d, 'month.json'), 'w', encoding='utf-8', newline='\n') as f:
        json.dump(man, f, indent=1, sort_keys=True)
    new = not os.path.exists(ledger_path)
    with open(ledger_path, 'a', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_COLS, lineterminator='\n')
        if new:
            w.writeheader()
        w.writerows(rows)
    return man


def verify_month(month, ledger_path=LEDGER, months_dir=MONTHS):
    """(ideas ok to run, problems). An idea runs only if its prereg file exists, its sha256 equals month.json AND the ledger row's note, and the ledger row is FROZEN."""
    p = os.path.join(months_dir, month, 'month.json')
    if not os.path.exists(p):
        return [], [f'{month}: no frozen month (research/autopilot/{month}/month.json)']
    with open(p, encoding='utf-8') as f:
        man = json.load(f)
    led = {r['id']: r for r in read_csv(ledger_path)}
    ok, bad = [], []
    for it in man.get('ideas', []):
        fp = os.path.join(months_dir, month, it['id'] + '.md')
        if not os.path.exists(fp):
            bad.append(f"{it['id']}: prereg file missing")
            continue
        with open(fp, encoding='utf-8') as f:
            h = _sha(f.read())
        r = led.get(it['id'])
        if h != it['sha256']:
            bad.append(f"{it['id']}: prereg changed after the freeze (sha256 differs from month.json)")
        elif r is None or f'prereg sha256 {h}' not in (r.get('note') or ''):
            bad.append(f"{it['id']}: the prereg sha256 is not in the ledger")
        elif (r.get('status') or '').upper() != 'FROZEN':
            bad.append(f"{it['id']}: ledger status is {r.get('status')!r}, not FROZEN (already run?)")
        elif FAMILIES.get(it['family'], {}).get('status') != 'ACTIVE':
            bad.append(f"{it['id']}: family {it['family']} is {FAMILIES.get(it['family'], {}).get('status')}")
        else:
            ok.append(it)
    return ok, bad


# ------------------------------------------------------------------------------------------------ run (trainer)
def holm_month(pvals):
    """pvals {(idea id, test, arm): p} -> adjusted {key: p}: Holm over ALL ideas' tests of the month, separately per stress arm (base / stress) as the template states."""
    import exit_research as XR
    out = {}
    for arm in sorted({k[2] for k in pvals}):
        keys = [k for k in pvals if k[2] == arm]
        adj, _ = XR.holm([pvals[k] for k in keys], ALPHA_MONTH)
        out.update(zip(keys, adj))
    return out


def free_of(params):
    return tuple(bool(params[c]) for c in SIZE_COMPONENTS)


def size_window(c, ideas, stress_arms=('base', 'stress')):
    """One window's books -> {idea id: {(arm, a): summ}} for the F-SIZE ideas. c = build_window() output."""
    import s1rm1_research as S1
    out = {}
    for it in ideas:
        t0 = time.time()
        w, info = S1.fit_and_size(c['T'], c['R_b'], c['P_b'], c['fk'], free=free_of(it['params']))
        wbk = np.empty(len(w))
        wbk[c['T']['o']] = w
        wk = dict(A=wbk, K=np.full(len(w), float(w.mean())))
        out[it['id']] = dict(summ={(x, a): S1._summ(c['books'][a], wk[x]) for x in wk for a in stress_arms}, w=wk, info=info, seconds=time.time() - t0)
    return out


def build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h):
    """The shared part of a window: the S0 walk-forward (seed sd), the F0x book base / stress and its trade table (s1rm1_research.trade_table), and the simulated candidate
    signals (sims: F-FILTER re-ranks them). Built ONCE for all ideas."""
    import pseries_research as PS
    import s1rm1_research as S1
    coins = D['coins']
    keep = {x: np.full(len(D['hidx']), np.nan) for x in ('pL', 'pS', 'thrL', 'thrS')}
    tr, fk = wf_fn(k * step_h, None if sd == SEEDS[0] else sd, keep, None)
    books, sims = {}, {}
    for a, s in (('base', 0.0), ('stress', stress)):
        sA, mA = PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s)
        sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
        sims[a] = (sA, mA)
        books[a] = PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
    if not np.array_equal(books['stress']['tk'], books['base']['tk']):
        raise BrainStop('BRAIN: the stressed control took a different set of trades than the unstressed one')
    T = S1.trade_table(books['base'], ctx['r'], ctx['btc_r'], fk)
    return dict(books=books, T=T, R_b=books['base']['sim']['R'][T['tk']], P_b=[books['base']['sim']['path'][i] for i in T['tk']], fk=fk, sims=sims, keep=keep)      # keep: the walk-forward's per-row p / threshold (edge strata)


def size_verdict(it, c0, res0, win, grid0_ms, span_h, halves):
    """Window 0 / seed 7 books + every window's summaries -> (lines, criteria per arm (Holm filled in later), p-values)."""
    import exit_research as XR
    import s1rm1_research as S1
    books, T, wC = c0['books'], c0['T'], res0['w']
    lines, cr, cm, pv = [], {}, {}, {}

    def wins(sd, a, key):
        return [None if x is None else (x['summ'][('A', a)][key] - x['summ'][('K', a)][key]) for x in win[sd][it['id']]]
    sgn = {key: {sd: (lambda v: float(np.mean(v)) if v else None)([d for d in wins(sd, 'base', key) if d is not None]) for sd in win} for key in ('dd', 'ret')}
    cons = {key: sgn[key][SEEDS[0]] is not None and all(sgn[key].get(x) is not None and np.sign(sgn[key][x]) == np.sign(sgn[key][SEEDS[0]]) for x in SEEDS[1:])
            for key in ('dd', 'ret')}
    for a in ('base', 'stress'):
        Rt = books[a]['sim']['R'][T['tk']]
        wt = wC['A'][T['o']]
        sa = S1.book_stats(books[a], grid0_ms, span_h, halves, wC['A'])
        sc = S1.book_stats(books[a], grid0_ms, span_h, halves, wC['K'])
        dd, rt = S1.boot_equity(dict(h=T['h'], hold=T['hold'], R=Rt, w=wt), dict(h=T['h'], hold=T['hold'], R=Rt, w=np.full(len(wt), float(wt.mean()))), span_h)
        bs = S1.boot_summary(dd, rt)
        ha = S1.half_returns(T['h'], T['hold'], Rt, wt, grid0_ms, halves)
        hc = S1.half_returns(T['h'], T['hold'], Rt, np.full(len(wt), float(wt.mean())), grid0_ms, halves)
        cr[a], _ = S1.crit_rr('rm1', sa, sc, bs, ha, hc, wins(SEEDS[0], a, 'dd'), halves)
        cm[a], _ = S1.crit_imp_rm1(sa, sc, ha, hc, wins(SEEDS[0], a, 'ret'), halves)
        cr[a]["seeds 11 / 13: maxDD difference has seed 7's sign (8-window mean)"] = cons['dd']
        cm[a]["seeds 11 / 13: return difference has seed 7's sign (8-window mean)"] = cons['ret']
        pv[(it['id'], 'RR', a)], pv[(it['id'], 'IMP', a)] = float(bs['p_dd']), float(bs['p_ret'])
        ca, cc = sa['cells'][S1.CELL], sc['cells'][S1.CELL]
        lines.append(f"  {a}: MTM maxDD {ca['maxdd_mtm_pct']:.1f} % vs {cc['maxdd_mtm_pct']:.1f} %, return {ca['return_pct']:+.1f} % vs {cc['return_pct']:+.1f} %; bootstrap maxDD diff median "
                     f"{bs['dd_median']:+.4f}, 5 % quantile {bs['dd_q05']:+.4f}; raw p RR {bs['p_dd']:.4f} / IMP {bs['p_ret']:.4f}")
    for sd in win:
        lines.append(f"  seed {sd} per window (arm - K0, base): maxDD pts {' '.join('n/a' if d is None else f'{d * 100:+.1f}' for d in wins(sd, 'base', 'dd'))}; return pts "
                     f"{' '.join('n/a' if d is None else f'{d * 100:+.1f}' for d in wins(sd, 'base', 'ret'))}")
    m = res0['w']['A']
    lines.insert(0, f"  realised mean risk {float(m.mean()) * S1.RISK * 100:.3f} %; multiplier min {m.min():.2f} / median {np.median(m):.2f} / max {m.max():.2f}; room-clipped "
                    f"{res0['info']['room_clipped']}; params per fold (seed 7, window 0): " + '; '.join(f"{f}: {x['params'] if x['fitted'] else 'flat'}" for f, x in sorted(res0['info']['chosen'].items())))
    return lines, dict(rr=cr, imp=cm), pv


# ------------------------------------------------------------------------------------------------ F-FILTER + loss autopsy (v1.1)
def feature_values(D, ctx, name, cid, h):
    """The champion's own feature `name` at each signal's (coin, hour) row, float32 as the trainer's matrix (NaN where the row does not exist)."""
    j = list(D['feats']).index(name)
    rows = ctx['rowmat'][np.asarray(cid, dtype=np.int64), np.asarray(h, dtype=np.int64)]
    out = np.full(len(rows), np.nan)
    ok = rows >= 0
    out[ok] = np.asarray(D['X'][rows[ok], j], dtype=np.float32).astype(np.float64)
    return out


def needs_cuts(prm):
    return prm['feature'] not in ('hour', 'dow')


def tercile_cuts(v):
    v = v[np.isfinite(v)]
    return (float(np.quantile(v, 1 / 3)), float(np.quantile(v, 2 / 3))) if len(v) else None


def filter_match(v, side, prm, cuts):
    """True where the rule matches (the signal is SKIPPED). cuts = (lo, hi) tercile cuts for a tercile rule."""
    f, lv = prm['feature'], prm['level']
    fin = np.isfinite(v)
    if f == 'hour':
        m = (v >= 6 * int(lv)) & (v <= 6 * int(lv) + 5)
    elif f == 'dow':
        m = v >= 5
    elif cuts is None:
        m = np.zeros(len(v), bool)
    else:
        m = v >= cuts[1] if lv == 'top' else v <= cuts[0]
    if prm['side'] == 'L':
        m = m & (np.asarray(side) == 1)
    elif prm['side'] == 'S':
        m = m & (np.asarray(side) == -1)
    return m & fin


def filter_clauses(prm, cuts):
    """The rule as the bot's shadow book reads it (Lane A interface v1, 2026-12-08): an AND of {f, op, v} on live X-row features / signal fields; skip when all are true."""
    f, lv = prm['feature'], prm['level']
    if f == 'hour':
        cl = [dict(f='hour', op='>=', v=6 * int(lv)), dict(f='hour', op='<=', v=6 * int(lv) + 5)]
    elif f == 'dow':
        cl = [dict(f='dow', op='>=', v=5)]
    else:
        cl = [dict(f=f, op='>=', v=float(cuts[1])) if lv == 'top' else dict(f=f, op='<=', v=float(cuts[0]))]     # UNROUNDED float64 (JSON round-trips it exactly): the number the research compared its float32-cast values against
    if prm['side'] != 'both':
        cl.append(dict(f='side', op='==', v=1 if prm['side'] == 'L' else -1))
    return cl


def filter_drop(D, ctx, sA, folds, prm):
    """Per candidate signal: skipped by the rule? A tercile cut of fold q is fitted on the candidates (futures-listed) of the folds BEFORE q only; < MIN_FILTER_FIT of them = unfiltered fold."""
    v = feature_values(D, ctx, prm['feature'], sA['cid'], sA['h'])
    h = np.asarray(sA['h'], dtype=np.int64)
    if not needs_cuts(prm):
        return filter_match(v, sA['side'], prm, None), 0
    lows = np.array([f[0] for f in folds], dtype=np.int64)
    fold = np.searchsorted(lows, h, side='right') - 1
    drop = np.zeros(len(h), bool)
    unf = 0
    for q in range(len(folds)):
        sel = fold == q
        early = np.asarray(sA['fok'], bool) & (h < lows[q]) & np.isfinite(v)
        if early.sum() < MIN_FILTER_FIT:
            unf += int(sel.sum())
            continue
        drop[sel] = filter_match(v[sel], np.asarray(sA['side'])[sel], prm, tercile_cuts(v[early]))
    return drop, unf


def seg(b, split_h):
    """The book restricted to trades entered at or after split_h (the F-FILTER confirmation segment)."""
    tk = b['tk']
    return dict(b, tk=tk[np.asarray(b['sig']['h'])[tk] >= split_h])


def split_of(halves, folds, grid0_ms):
    """(split hour, confirmation half-years): the autopsy scans the first AUTOPSY_SCAN_HALVES half-years, F-FILTER is judged on the rest. Fewer than 4 half-years: the midpoint."""
    if len(halves) >= AUTOPSY_SCAN_HALVES + 2:
        k = halves[AUTOPSY_SCAN_HALVES]
        ms = calendar.timegm((int(k[:4]), 1 if k.endswith('H1') else 7, 1, 0, 0, 0)) * 1000
        return int((ms - int(grid0_ms)) // 3_600_000), list(halves[AUTOPSY_SCAN_HALVES:])
    sp = int((folds[0][0] + folds[-1][1]) // 2)
    import s0l_research as S0
    lab = set(S0._day_half(np.arange(sp, int(folds[-1][1]), 24), grid0_ms)[1].tolist())
    return sp, [k for k in halves if k in lab]


def filter_window(c, ideas, D, ctx, split_h, keep_books=False):
    """One window's F-FILTER arms -> {idea id: dict(diff {arm: mean R (filter) - mean R (F0x)} on the confirmation segment, ...)}."""
    import pseries_research as PS
    out = {}
    for it in ideas:
        if it['family'] == 'F-COOLDOWN':
            out[it['id']] = cooldown_arms(c, it, split_h, keep_books)
            continue
        t0 = time.time()
        sA0 = c['sims']['base'][0]
        drop, unf = filter_drop(D, ctx, sA0, c['fk'], it['params'])          # the candidate set and its features are the same in both stress arms
        res = dict(diff={}, removed=int((np.asarray(sA0['fok'], bool) & drop).sum()), unfiltered=unf)
        for a in ('base', 'stress'):
            sA, mA = c['sims'][a]
            arm = PS.variant(sA, mA, mask=np.asarray(sA['fok'], bool) & ~drop, score=sA['score_abs'])
            A, C = seg(arm, split_h), seg(c['books'][a], split_h)
            ra, rc = A['sim']['R'][A['tk']], C['sim']['R'][C['tk']]
            res['diff'][a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
            if keep_books:
                res.setdefault('arm', {})[a] = arm
        if keep_books:
            v = feature_values(D, ctx, it['params']['feature'], sA0['cid'], sA0['h'])
            res['frozen_cuts'] = tercile_cuts(v[np.asarray(sA0['fok'], bool)]) if needs_cuts(it['params']) else None    # ONE cut on the whole search window (the winner file's v)
        res['seconds'] = time.time() - t0
        out[it['id']] = res
    return out


def filter_pre(it, c0, r0, win, grid0_ms, split_h, span_c, halves_c):
    """Window 0 / seed 7 statistics on the confirmation segment + the raw p-values (Holm later)."""
    import s0l_research as S0
    import s1rm1_research as S1
    st, bt, pv = {}, {}, {}
    for a in ('base', 'stress'):
        A, C = seg(r0['arm'][a], split_h), seg(c0['books'][a], split_h)
        st[a] = (S1.book_stats(A, grid0_ms, span_c, halves_c), S1.book_stats(C, grid0_ms, span_c, halves_c))
        bt[a] = S0.paired_block_boot(A, C, span_c, seed=S1.BOOT_SEED)
        pv[(it['id'], 'IMP', a)] = 1.0 if bt[a]['p'] is None else float(bt[a]['p'])
    return dict(st=st, bt=bt), pv


def filter_verdict(it, pre, r0, win, adj, halves_c):
    import pseries_research as PS
    seeds = list(win)
    w7 = {a: [x['diff'][a] for x in win[seeds[0]][it['id']]] for a in ('base', 'stress')}
    mean = {sd: (lambda v: float(np.mean(v)) if v else None)([x['diff']['base'] for x in win[sd][it['id']] if x['diff']['base'] is not None]) for sd in seeds}
    cons = mean[seeds[0]] is not None and all(mean.get(x) is not None and np.sign(mean[x]) == np.sign(mean[seeds[0]]) for x in seeds[1:])
    ci, L = {}, []
    for a in ('base', 'stress'):
        sa, sc = pre['st'][a]
        if sa is None or sc is None:
            return [f'  {a}: no trade in the confirmation segment'], 'NO TRADE'
        ci[a], _ = PS.crit_imp(sa, sc, pre['bt'][a], float(adj[(it['id'], 'IMP', a)]), halves_c, [None if d is None else round(d, 4) for d in w7[a]], alpha=ALPHA_MONTH)
        ci[a]["seeds 11 / 13: mean R difference has seed 7's sign (8-window mean)"] = cons
        b = pre['bt'][a]
        L.append(f"  {a} (confirmation segment {', '.join(halves_c)}): mean R {sa['mean_R']:+.4f} (n {sa['n']}) vs F0x {sc['mean_R']:+.4f} (n {sc['n']}); diff {b['diff']} "
                 f"(paired 7-day-block SE {b['se']}, t {b['t']}), month-Holm p {float(adj[(it['id'], 'IMP', a)]):.4f}")
        L.append('    IMPROVEMENT criteria: ' + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in ci[a].items()))
    for sd in seeds:
        L.append(f"  seed {sd} per window (filter - F0x mean R, base, confirmation segment): " + ' '.join('n/a' if x['diff']['base'] is None else f"{x['diff']['base']:+.4f}" for x in win[sd][it['id']]))
    if it['family'] == 'F-COOLDOWN':
        L.insert(0, f"  rule: {filter_text(it['params'])}; skipped {r0['removed']} candidate signals by the cooldown (window 0 / seed 7)")
    else:
        L.insert(0, f"  rule: {filter_text(it['params'])}; removed {r0['removed']} futures-listed candidate signals (window 0 / seed 7; {r0['unfiltered']} in folds without a cut)")
    v = PS.verdict('imp', ci['base'], ci['stress'], pre['bt']['base'])
    return L, ('PASS' if v.startswith('PASS') else v.split(' (')[0])


def _day_t(dev, day):
    """t of the sum of deviations with day clusters: sum / sqrt(sum over days of the day sum squared)."""
    if not len(dev):
        return None
    _, inv = np.unique(day, return_inverse=True)
    s = np.bincount(inv, weights=dev)
    q = float(np.sqrt((s ** 2).sum()))
    return float(dev.sum() / q) if q > 0 else None


def autopsy(c0, D, ctx, split_h, live=None, feats=FILTER_FEATURES):
    """LOSS AUTOPSY on the control's walk-forward trades (window 0 / seed 7, base) entered BEFORE split_h (the scan segment): every cluster {feature tercile or hour block or
    weekend} x {both / long / short} with >= AUTOPSY_MIN_N trades whose mean R is below the scan book's by a day-clustered t <= AUTOPSY_T is flagged and becomes an F-FILTER
    proposal (its verdict is read only AFTER split_h). Every cluster scanned is counted (ledger note). live = closed live / shadow trades (rank evidence only, never a verdict)."""
    T, R = c0['T'], np.asarray(c0['R_b'], dtype=np.float64)
    h, side = np.asarray(T['h'], dtype=np.int64), np.asarray(T['side'])
    scan = h < split_h
    m = float(R[scan].mean()) if scan.any() else 0.0
    day = h // 24
    rows, n_tested = [], 0
    names = [f for f in feats if f in list(D['feats'])] + [f for f in ('hour', 'dow') if f in list(D['feats'])]
    for f in names:
        v = feature_values(D, ctx, f, T['cid'], h)
        levels = HOUR_BLOCKS if f == 'hour' else (('weekend',) if f == 'dow' else FILTER_LEVELS)
        cuts = tercile_cuts(v[scan]) if f not in ('hour', 'dow') else None
        for lv in levels:
            for sd in SIDES:
                prm = dict(feature=f, level=lv, side=sd)
                mk = scan & filter_match(v, side, prm, cuts)
                n_tested += 1
                if mk.sum() < AUTOPSY_MIN_N:
                    continue
                t = _day_t(R[mk] - m, day[mk])
                rows.append(dict(params=prm, n=int(mk.sum()), mean_R=round(float(R[mk].mean()), 4), book_mean_R=round(m, 4), t=None if t is None else round(t, 2)))
    flagged = sorted([x for x in rows if x['t'] is not None and x['t'] <= AUTOPSY_T], key=lambda x: x['t'])
    for x in flagged:
        x['live'] = live_cluster(live, x['params']) if live is not None else None
    ideas = [dict(family='F-FILTER', params=x['params'], source='autopsy',
                  evidence=f"loss autopsy scan segment: n {x['n']}, mean R {x['mean_R']:+.4f} vs book {x['book_mean_R']:+.4f}, day-clustered t {x['t']:+.2f}; "
                           f"{n_tested} clusters scanned" + ('' if not x.get('live') else f"; live/shadow n {x['live']['n']} mean R {x['live']['mean_R']}")) for x in flagged]
    return dict(n_scan=int(scan.sum()), book_mean_R=round(m, 4), tested=n_tested, rows=rows, flagged=flagged, ideas=ideas)


def parse_closed_trades(data):
    """research/live/closed_trades.csv (Lane A interface v1: source, symbol, side, entry_ms, exit_ms, R, exit_reason; R only) -> list of dicts. Bad rows are skipped."""
    out = []
    for r in csv.DictReader(io.StringIO(data.decode('utf-8', 'replace') if isinstance(data, bytes) else data)):
        try:
            out.append(dict(source=r['source'], symbol=r['symbol'], side=1 if r['side'].strip().upper() in ('L', 'LONG', '1') else -1, entry_ms=int(float(r['entry_ms'])),
                            R=float(r['R'])))
        except (KeyError, ValueError, AttributeError):
            continue
    return out


def live_cluster(live, prm):
    """n and mean R of the closed live / shadow trades in the cluster, for the rules that need no X row (side, UTC hour block, weekend); None otherwise. Ranking evidence only."""
    if prm['feature'] not in ('hour', 'dow'):
        return None
    sel = []
    for x in live:
        g = time.gmtime(x['entry_ms'] / 1000)
        v = np.array([float(g.tm_hour if prm['feature'] == 'hour' else g.tm_wday)])
        if filter_match(v, np.array([x['side']]), prm, None)[0]:
            sel.append(x['R'])
    return dict(n=len(sel), mean_R=round(float(np.mean(sel)), 4) if sel else None)


# ------------------------------------------------------------------------------------------------ F-COOLDOWN (v1.2, Ahmed 2026-12-08 / entry check I-003)
COOLDOWN_GRID = (12, 24, 48)                       # hours; ONE idea is frozen at a time (the entry check found the 24 h cell; the window is fixed BEFORE the confirmation segment is read)


def portfolio_cooldown(h, cid, hold, score, side, sl, cooldown_h, cap=5, sides=None):
    """exit_research.portfolio (signal hour ascending, score descending, coin id; one position per coin; cap concurrent) PLUS a cooldown: a signal is NOT opened when the book's own
    last TAKEN trade on the same coin and side ended with a stop-loss exit (sl[i]) and the signal hour is within `cooldown_h` hours of that exit hour (h + hold). The rule reads only
    trades that have already exited: the one-position-per-coin test runs first, so a previous trade of the coin has exited (exit hour <= this signal hour) whenever the cooldown is
    looked at; nothing later is read (tested: the decisions up to hour H do not change when the signals after H are removed). sides = None (both) or a set of sides the rule applies to.
    Returns (taken mask, skipped-by-cooldown mask). cooldown_h < 0 never skips = exit_research.portfolio exactly (tested)."""
    order = np.lexsort((cid, -score, h))
    taken = np.zeros(len(h), bool)
    skipped = np.zeros(len(h), bool)
    open_pos = []                                       # [(last_bar, cid, side)]
    last_sl = {}                                        # (cid, side) -> exit hour of the last stop-loss exit of a taken trade
    for i in order:
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        k = (int(cid[i]), int(side[i]))
        if (sides is None or int(side[i]) in sides) and k in last_sl and h[i] - last_sl[k] <= cooldown_h:
            skipped[i] = True
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i]), int(side[i])))
        if sl[i]:
            last_sl[k] = int(h[i] + hold[i])
    return taken, skipped


def cooldown_variant(sig, sim, mask, score, sl, cooldown_h, sides=None):
    """pseries_research.variant with the cooldown portfolio: (book dict(sig, sim, tk), number of candidate signals skipped by the cooldown)."""
    import s0l_research as S0
    ix = np.nonzero(mask)[0]
    s = {k: np.asarray(v)[ix] for k, v in sig.items()}
    s['score'] = np.asarray(score, dtype=np.float64)[ix]
    m = dict(R=sim['R'][ix], hold=sim['hold'][ix], path=[sim['path'][i] for i in ix])
    ok = np.nonzero(np.isfinite(m['R']))[0]
    tk_mask, sk = portfolio_cooldown(s['h'][ok], s['cid'][ok], m['hold'][ok], s['score'][ok], s['side'][ok], np.asarray(sl)[ix][ok], cooldown_h, cap=S0.CAP, sides=sides)
    return dict(sig=s, sim=m, tk=ok[tk_mask]), int(sk.sum())


def cooldown_arms(c, it, split_h, keep_books=False):
    """One window's F-COOLDOWN arm: the same candidate signals as the control, the portfolio re-run with the cooldown (a skipped signal frees its slot for the next-ranked one).
    The stop-loss flag of a signal = its stressed R is below its base R (the 0.03 R stop slippage is charged only when the stop fires), the same flag in both stress arms, so both arms
    take the same trades (checked)."""
    t0 = time.time()
    prm = it['params']
    sides = {'both': None, 'L': {1}, 'S': {-1}}[prm['side']]
    RB, RS = np.asarray(c['sims']['base'][1]['R'], np.float64), np.asarray(c['sims']['stress'][1]['R'], np.float64)
    sl = np.isfinite(RB) & np.isfinite(RS) & (RS < RB - 1e-9)
    res = dict(diff={}, unfiltered=0)
    arms = {}
    for a in ('base', 'stress'):
        sA, mA = c['sims'][a]
        arms[a], skipped = cooldown_variant(sA, mA, np.asarray(sA['fok'], bool), sA['score_abs'], sl, prm['cooldown_h'], sides)
        if a == 'base':
            res['removed'] = skipped
        A, C = seg(arms[a], split_h), seg(c['books'][a], split_h)
        ra, rc = A['sim']['R'][A['tk']], C['sim']['R'][C['tk']]
        res['diff'][a] = None if not len(ra) or not len(rc) else float(ra.mean() - rc.mean())
    if not np.array_equal(arms['base']['tk'], arms['stress']['tk']):
        raise BrainStop(f"BRAIN: the stressed cooldown arm of {it['id']} took a different set of trades than the unstressed one")
    if keep_books:
        res['arm'] = arms
        res['frozen_cuts'] = None
    res['seconds'] = time.time() - t0
    return res



# ------------------------------------------------------------------------------------------------ entry checks (descriptive looks, Ahmed 2026-12-08)
EC_REENTRY_H = (6, 12, 24, 48)
EC_SHOCK_K = (1, 2, 3)
EC_TURN = ((4, 24), (4, 168), (6, 24), (6, 168))
EC_CLEAR = (-0.05, -2.0, 50)                                    # what the report calls CLEARLY WORSE: diff <= -0.05 R AND day-clustered t <= -2 AND n >= 50 (a look, never a verdict)


def _ema_days(x, n):
    """EMA (alpha 2 / (n + 1)) of a daily series with NaN gaps carried forward; NaN until n days exist."""
    out = np.full(len(x), np.nan)
    a, v, seen = 2.0 / (n + 1), np.nan, 0
    for i, xi in enumerate(x):
        if np.isfinite(xi):
            v = xi if not np.isfinite(v) else a * xi + (1 - a) * v
            seen += 1
        if seen >= n:
            out[i] = v
    return out


def btc_entry_columns(ctx, h):
    """BTC columns at the signal hour h (the bar of hour h is CLOSED; entry is at the open of h + 1): nothing after h is read. The daily EMAs use COMPLETED days only (day of h excluded)."""
    bc, ba = np.asarray(ctx['btc_c'], np.float64), np.asarray(ctx['btc_atr'], np.float64)
    n_h = len(bc)
    h = np.asarray(h, np.int64)

    def at(k):
        k = np.asarray(k, np.int64)
        return np.where((k >= 0) & (k < n_h), bc[np.clip(k, 0, n_h - 1)], np.nan)

    c = at(h)
    with np.errstate(invalid='ignore', divide='ignore'):
        out = dict(move1=c - at(h - 1), atr_prev=np.where(h >= 1, ba[np.clip(h - 1, 0, n_h - 1)], np.nan), ret168=c / at(h - 168) - 1)
        for w, L in EC_TURN:
            out[f'r{w}'] = c / at(h - w) - 1
            out[f'pre{w}_{L}'] = at(h - w) / at(h - w - L) - 1
    n_d = n_h // 24
    dclose = np.array([bc[24 * d + 23] for d in range(n_d)]) if n_d else np.zeros(0)
    for n in (50, 200):
        e = _ema_days(dclose, n)
        d_prev = h // 24 - 1
        out[f'ema{n}d'] = np.where((d_prev >= 0) & (d_prev < len(e)), e[np.clip(d_prev, 0, max(len(e) - 1, 0))] if len(e) else np.nan, np.nan)
    out['c'] = c
    return out


def entry_checks(c0, ctx, split_h, scan_months):
    """Ahmed's quick checks 1-3 (2026-12-08), DESCRIPTIVE LOOKS on the control F0x book (window 0 / seed 7, PIT + exclusion) entered BEFORE split_h (the autopsy's scan segment, so a
    later F-FILTER verdict on the confirmation segment stays clean). Per cell: n, mean R (base), mean R (stressed), win rate, and the difference to all OTHER scan trades with a
    day-clustered t. A stop-loss exit = the stressed R is below the base R (the stress is charged only when the stop fires). Returns (lines, cells)."""
    import attr_dump as AD
    bb, bs = c0['books']['base'], c0['books']['stress']
    tk = np.asarray(bb['tk'], np.int64)
    h = np.asarray(bb['sig']['h'], np.int64)[tk]
    o = np.argsort(h, kind='stable')
    tk, h = tk[o], h[o]
    cid = np.asarray(bb['sig']['cid'], np.int64)[tk]
    side = np.asarray(bb['sig']['side'], np.int64)[tk]
    hold = np.asarray(bb['sim']['hold'], np.int64)[tk]
    Rb = np.asarray(bb['sim']['R'], np.float64)[tk]
    Rs = np.asarray(bs['sim']['R'], np.float64)[tk]
    sl = Rs < Rb - 1e-9
    scan = h < split_h
    day = h // 24
    cells = []

    def cell(name, m, base=None):
        base = scan if base is None else base
        m = m & base
        r = base & ~m
        n = int(m.sum())
        row = dict(cell=name, n=n)
        if n:
            mi, sei, _ = AD.cluster_mean_se(Rb[m], day[m])
            mo, seo, _ = AD.cluster_mean_se(Rb[r], day[r]) if r.any() else (np.nan, np.nan, 0)
            d = mi - mo
            se = float(np.sqrt((sei if np.isfinite(sei) else 0) ** 2 + (seo if np.isfinite(seo) else 0) ** 2))
            t = d / se if se > 0 else np.nan
            row.update(mean=round(float(mi), 4), mean_stress=round(float(Rs[m].mean()), 4), win=round(float((Rb[m] > 0).mean()), 3),
                       others=round(float(mo), 4), diff=round(float(d), 4), t=None if not np.isfinite(t) else round(float(t), 2))
            row['clear'] = bool(row['diff'] <= EC_CLEAR[0] and row['t'] is not None and row['t'] <= EC_CLEAR[1] and n >= EC_CLEAR[2])
        cells.append(row)
        return row

    def fmt(r):
        if not r['n']:
            return f"  {r['cell']:<44} n 0"
        return (f"  {r['cell']:<44} n {r['n']:>5}  mean {r['mean']:+.3f}  stress {r['mean_stress']:+.3f}  win {r['win']:.0%}  vs others {r['others']:+.3f}: "
                f"diff {r['diff']:+.3f} t {r['t'] if r['t'] is not None else '-'}{'  << CLEARLY WORSE' if r.get('clear') else ''}")

    n_scan = int(scan.sum())
    L = [f"ENTRY CHECKS (descriptive looks, Ahmed 2026-12-08): control F0x, window 0 / seed 7, PIT + exclusion; scan segment only (entries before hour {split_h}: {n_scan} trades, "
         f"{scan_months:.1f} months); 'others' = all other scan trades; t = day-clustered; CLEARLY WORSE = diff <= {EC_CLEAR[0]} R and t <= {EC_CLEAR[1]:g} and n >= {EC_CLEAR[2]}. "
         'Every cell below is counted as a look in the ledger; a rule from it needs its own frozen F-FILTER prereg, judged on the confirmation segment.',
         f"  scan book: mean {Rb[scan].mean():+.3f} R, stressed {Rs[scan].mean():+.3f} R, win {(Rb[scan] > 0).mean():.0%}, SL exits {int((sl & scan).sum())}" if n_scan else '  scan book: no trade']
    # 1. re-entry on the same coin + side after a stop-loss exit
    gap = np.full(len(h), np.inf)
    last = {}
    for i in range(len(h)):
        k = (int(cid[i]), int(side[i]))
        if k in last:
            gap[i] = h[i] - last[k]
        if sl[i]:
            last[k] = int(h[i] + hold[i])                              # the hour the stopped trade stopped occupying its slot (the live 'open' test)
    L.append('1. RE-ENTRY on the same coin and side after a stop-loss exit of the book (gap = entry hour - the stopped trade\'s exit hour)')
    for W in EC_REENTRY_H:
        L.append(fmt(cell(f're-entry within {W} h', (gap >= 0) & (gap <= W))))
    L.append(fmt(cell('re-entry within 6 h, shorts', (gap >= 0) & (gap <= 6) & (side < 0))))
    L.append(fmt(cell('re-entry within 6 h, longs', (gap >= 0) & (gap <= 6) & (side > 0))))
    b = btc_entry_columns(ctx, h)
    with np.errstate(invalid='ignore'):
        L.append('2a. ENTRY in the hour after a large BTC 1 h move (|close - previous close| > k x BTC 1 h ATR14 of the previous bar)')
        for k in EC_SHOCK_K:
            big = np.abs(b['move1']) > k * b['atr_prev']
            L.append(fmt(cell(f'|BTC 1 h move| > {k} ATR, both sides', big)))
            for nm, sd in (('longs', 1), ('shorts', -1)):
                L.append(fmt(cell(f'|BTC 1 h move| > {k} ATR, {nm}', big & (side == sd))))
            L.append(fmt(cell(f'  ... move AGAINST the trade, > {k} ATR', big & (np.sign(b['move1']) == -side))))
        L.append('2b. BTC TURN against the trade: shorts while BTC w h return > 0 after a drop over the L h before it (longs: the mirror)')
        for w, L_ in EC_TURN:
            r, p = b[f'r{w}'], b[f'pre{w}_{L_}']
            s_ = (side < 0) & (r > 0) & (p < 0)
            l_ = (side > 0) & (r < 0) & (p > 0)
            L.append(fmt(cell(f'turn {w} h after {L_} h: shorts', s_)))
            L.append(fmt(cell(f'turn {w} h after {L_} h: longs', l_)))
            L.append(fmt(cell(f'turn {w} h after {L_} h: both', s_ | l_)))
        L.append('3. HIGHER-TIMEFRAME ALIGNMENT with BTC (daily EMAs on completed days, weekly = 168 h return)')
        for nm, up, dn in (('EMA200d only', b['c'] > b['ema200d'], b['c'] < b['ema200d']),
                           ('EMA50d + EMA200d + weekly', (b['c'] > b['ema50d']) & (b['c'] > b['ema200d']) & (b['ret168'] > 0),
                            (b['c'] < b['ema50d']) & (b['c'] < b['ema200d']) & (b['ret168'] < 0))):
            al = ((side > 0) & up) | ((side < 0) & dn)
            co = ((side > 0) & dn) | ((side < 0) & up)
            ra = cell(f'{nm}: ALIGNED', al)
            L.append(fmt(ra))
            L.append(fmt(cell(f'{nm}: COUNTER-trend', co)))
            L.append(fmt(cell(f'{nm}: neither', ~al & ~co & np.isfinite(b['ema200d']))))
            lost = (n_scan - ra['n']) / scan_months if scan_months > 0 else float('nan')
            L.append(f"  {nm}: an aligned-only rule would drop {n_scan - ra['n']} of {n_scan} scan trades = {lost:.1f} trades / month")
    L.append(f'ENTRY CHECKS: {len(cells)} cells looked at (ledger: count them as looks; none is a test)')
    return L, cells



# ------------------------------------------------------------------------------------------------ entry checks 2 (descriptive looks, Ahmed 2026-12-09, ideas 1-4)
EC2_BRAKE_K = (2, 3, 4)                                         # consecutive stop-loss exits of the book on one side
EC2_BRAKE_H = (6, 12, 24)                                       # hours without new entries on that side
EC2_SAME = (2, 3, 4)                                            # max same-side open positions
EC2_WIDTH = (2.5, 3.0, 4.0)                                     # SL width at entry in ATR (control 2.0); targets stay at 2R / 3R of the NEW risk
EC2_HORIZON = (72, 96)                                          # time exit in hours (control 48)
EC2_STRESS_PRICE_R = 0.03 * 2.0   # default only; entry_checks2 takes the run's own stress                                # the stop-market slippage of the stress arm in ATR units (0.03 R at the 2 ATR risk): the SAME price slippage at a wider stop is fewer R


def portfolio_brake(h, cid, hold, score, side, sl, K, H, cap=5):
    """exit_research.portfolio (signal hour ascending, score descending, coin id; one position per coin; cap concurrent) PLUS a loss-streak brake: a signal is NOT opened when the
    book's last K EXITED trades on the same side (taken trades whose exit hour h + hold is <= this signal's hour, in exit order) were all stop-loss exits (sl[i]) and the last of
    them exited within H hours. Only trades that have already exited are read (decisions up to hour X do not change when later signals are removed: tested). K < 1 never skips.
    Returns (taken mask, skipped-by-brake mask)."""
    import heapq
    order = np.lexsort((cid, -score, h))
    taken, skipped = np.zeros(len(h), bool), np.zeros(len(h), bool)
    open_pos, pend, n_push = [], [], 0
    streak, last = {1: 0, -1: 0}, {1: None, -1: None}
    for i in order:
        while pend and pend[0][0] <= h[i]:                              # exits known at the close of the signal bar
            x, _, sd, was_sl = heapq.heappop(pend)
            streak[sd] = streak[sd] + 1 if was_sl else 0
            last[sd] = x
        e = h[i] + 1
        open_pos = [p for p in open_pos if p[0] >= e]
        if len(open_pos) >= cap or any(p[1] == cid[i] for p in open_pos):
            continue
        sd = int(side[i])
        if K >= 1 and streak[sd] >= K and last[sd] is not None and h[i] - last[sd] <= H:
            skipped[i] = True
            continue
        taken[i] = True
        open_pos.append((int(h[i] + hold[i]), int(cid[i])))
        heapq.heappush(pend, (int(h[i] + hold[i]), n_push, sd, bool(sl[i])))
        n_push += 1
    return taken, skipped


def _daily_diff(h, Ra, Rb, wa=None, wb=None):
    """(sum difference, day-block t of the daily total R difference arm - control by ENTRY day): the two books take different trades, so the paired unit is the day."""
    d_a, d_b = np.asarray(h[0]) // 24, np.asarray(h[1]) // 24
    lo = int(min(d_a.min() if len(d_a) else 0, d_b.min() if len(d_b) else 0))
    hi = int(max(d_a.max() if len(d_a) else 0, d_b.max() if len(d_b) else 0))
    n = hi - lo + 1
    wa = np.ones(len(Ra)) if wa is None else wa
    wb = np.ones(len(Rb)) if wb is None else wb
    sa = np.bincount(d_a - lo, weights=wa * Ra, minlength=n) if len(Ra) else np.zeros(n)
    sb = np.bincount(d_b - lo, weights=wb * Rb, minlength=n) if len(Rb) else np.zeros(n)
    d = sa - sb
    sd = float(d.std(ddof=1)) if n > 1 else 0.0
    return float(d.sum()), (float(d.mean() / (sd / np.sqrt(n))) if sd > 0 else None)


def _touch(o, hi, lo, i, side, atr, level_atr, m0, m1):
    """True when bars i+m0 .. i+m1 reach the level_atr (ATR from the entry open o[i+1], in the trade's favour)."""
    e = float(o[i + 1])
    a, b = i + m0, i + m1 + 1
    if a >= b:
        return False
    return bool((hi[a:b].max() >= e + level_atr * atr) if side > 0 else (lo[a:b].min() <= e - level_atr * atr))


def _first_touch(o, hi, lo, i, side, atr, tp_atr, sl_atr, m0, m1):
    """First of TP (tp_atr in favour) / SL (sl_atr against) over bars i+m0 .. i+m1; a bar that touches both counts as the SL (the books' tie rule). 'tp' / 'sl' / 'none'."""
    e = float(o[i + 1])
    for m in range(m0, m1 + 1):
        j = i + m
        if (lo[j] <= e - sl_atr * atr) if side > 0 else (hi[j] >= e + sl_atr * atr):
            return 'sl'
        if (hi[j] >= e + tp_atr * atr) if side > 0 else (lo[j] <= e - tp_atr * atr):
            return 'tp'
    return 'none'


def entry_checks2(c0, ctx, D, raw, grid0_ms, split_h, scan_months, log=print, stress=0.03):
    """Ahmed's ideas 1-4 (2026-12-09), DESCRIPTIVE LOOKS on the control F0x book (window 0 / seed 7, PIT + exclusion), scan segment only (signals before split_h). Every arm is the
    portfolio RE-RUN on the same candidate signals (a skipped signal frees its slot for the next-ranked one), base and stressed; the comparison is the control re-run on the same
    candidates. Never a verdict. Returns (lines, cells)."""
    import attr_dump as AD
    import exit_research as XR
    import lab4_research as LB
    sA, mA = c0['sims']['base']
    sS, mS = c0['sims']['stress']
    cand = np.nonzero(np.asarray(sA['fok'], bool) & (np.asarray(sA['h']) < split_h) & np.isfinite(mA['R']) & np.isfinite(mS['R']))[0]
    h, cid, side = (np.asarray(sA[k])[cand].astype(np.int64) for k in ('h', 'cid', 'side'))
    score = np.asarray(sA['score_abs'], np.float64)[cand]
    Rb, Rs, hold = np.asarray(mA['R'], np.float64)[cand], np.asarray(mS['R'], np.float64)[cand], np.asarray(mA['hold'], np.int64)[cand]
    coins = ctx['coins']
    cache = {}
    CAP = 5
    cells = []
    stress_atr = 2.0 * float(stress)                                       # the stress slippage in ATR (the control's own: 0.03 R at the 2 ATR risk)

    ctl_tk = np.nonzero(XR.portfolio(h, cid, hold, score, side, cap=CAP))[0]
    # integrity: the control re-run on the candidates is the brain's control book on the scan segment
    bb = c0['books']['base']
    tk_ref = np.asarray(bb['tk'], np.int64)
    tk_ref = tk_ref[np.asarray(bb['sig']['h'])[tk_ref] < split_h]                     # the scan segment (seg() is the confirmation side)
    n_ref = len(tk_ref)
    mean_ref = float(np.asarray(bb['sim']['R'])[tk_ref].mean()) if n_ref else float('nan')
    if len(ctl_tk) != n_ref or (n_ref and abs(float(Rb[ctl_tk].mean()) - mean_ref) > 1e-9):
        raise BrainStop(f'ENTRY CHECKS 2: the re-run control book ({len(ctl_tk)} trades, mean {Rb[ctl_tk].mean() if len(ctl_tk) else float("nan"):.6f}) is not the control book of the scan segment ({n_ref} trades, mean {mean_ref:.6f})')
    key = lambda hh, cc, ss: set(zip(map(int, hh), map(int, cc), map(int, ss)))   # noqa: E731
    if key(h[ctl_tk], cid[ctl_tk], side[ctl_tk]) != key(np.asarray(bb['sig']['h'])[tk_ref], np.asarray(bb['sig']['cid'])[tk_ref], np.asarray(bb['sig']['side'])[tk_ref]):
        raise BrainStop('ENTRY CHECKS 2: the re-run control book takes other trades than the brain control book on the scan segment')
    months = max(scan_months, 1e-9)
    # ONE population for the control and every arm: a candidate whose bars end before the longest horizon (e.g. a delisting) is left out of all of them
    horizon_max = max(EC2_HORIZON)
    keep = np.zeros(len(cand), bool)
    for ix in range(len(cand)):
        b = LB.bars_of(raw, coins[int(cid[ix])], grid0_ms, int(h[ix]), cache)
        keep[ix] = b is not None and b[4] + horizon_max + 1 < len(b[0])
    n_dropped = int((~keep).sum())
    if n_dropped:
        cand, h, cid, side, score, Rb, Rs, hold = (x[keep] for x in (cand, h, cid, side, score, Rb, Rs, hold))
        ctl_tk = np.nonzero(XR.portfolio(h, cid, hold, score, side, cap=CAP))[0]
    sl = (Rs < Rb - 1e-9) & (Rb < 0)                                      # a stop-loss exit that LOST money: a stop on the rest of a position that already banked TP1 is not one

    def line(name, tk, R_b, R_s, hold_v, wts=None, extra=''):
        """One arm vs the control: n, mean R (base / stressed; weighted by size when wts), total R per month, removed / added trades, daily-block t of the R difference."""
        tk = np.asarray(tk, np.int64)
        w = np.ones(len(tk)) if wts is None else wts
        n = len(tk)
        mb = float((w * R_b[tk]).sum() / w.sum()) if n else float('nan')
        ms = float((w * R_s[tk]).sum() / w.sum()) if n else float('nan')
        tot_b = float((w * R_b[tk]).sum())
        tot_s = float((w * R_s[tk]).sum())
        ref_b, ref_s = float(Rb[ctl_tk].sum()), float(Rs[ctl_tk].sum())
        dsum, t = _daily_diff((h[tk], h[ctl_tk]), R_b[tk], Rb[ctl_tk], w, None)
        dsum_s, t_s = _daily_diff((h[tk], h[ctl_tk]), R_s[tk], Rs[ctl_tk], w, None)
        s_arm, s_ctl = set(map(int, tk)), set(map(int, ctl_tk))
        rem = np.array(sorted(s_ctl - s_arm), np.int64)
        add = np.array(sorted(s_arm - s_ctl), np.int64)
        row = dict(cell=name, n=n, mean=round(mb, 4), mean_stress=round(ms, 4), total_per_month=round(tot_b / months, 2), total_diff_per_month=round(dsum / months, 2),
                   total_diff_per_month_stress=round(dsum_s / months, 2), t=None if t is None else round(t, 2), t_stress=None if t_s is None else round(t_s, 2),
                   removed=int(len(rem)), removed_mean=None if not len(rem) else round(float(Rb[rem].mean()), 3), added=int(len(add)),
                   added_mean=None if not len(add) else round(float(R_b[add].mean()), 3))
        cells.append(row)
        return (f"  {name:<34} n {n:>4} mean {mb:+.3f} (stress {ms:+.3f})  R/month {tot_b / months:+.1f} vs control {ref_b / months:+.1f}: diff {dsum / months:+.2f} (t {row['t']}; stressed {dsum_s / months:+.2f}, t {row['t_stress']})"
                f"  removed {row['removed']} (mean {row['removed_mean']}) added {row['added']} (mean {row['added_mean']}){extra}")

    n_c = len(cand)
    L = [f"ENTRY CHECKS 2 (descriptive looks, Ahmed 2026-12-09 ideas 1-4): control F0x, window 0 / seed 7, PIT + exclusion; scan segment only (signals before hour {split_h}: {n_c} candidate signals, "
         f"{len(ctl_tk)} control trades, {scan_months:.1f} months; {n_dropped} candidates left out of every arm: bars end before the {horizon_max} h horizon). Each arm = the portfolio re-run on the same candidates (a skipped signal frees its slot); diff = R per month vs the control re-run; t = day-block t of the daily R difference. "
         'Every cell is counted as a look in the ledger; none is a test or a verdict; a rule from it needs its own frozen prereg judged on the confirmation segment.',
         f"  control book: {len(ctl_tk)} trades, mean {Rb[ctl_tk].mean():+.3f} R, stressed {Rs[ctl_tk].mean():+.3f} R, {int(sl[ctl_tk].sum())} stop-loss exits, {Rb[ctl_tk].sum() / months:+.1f} R / month"]
    # 1. loss-streak brake
    L.append('1. LOSS-STREAK BRAKE: after K consecutive stop-loss exits (stop-loss exits that lost money) of the book on one side, no new entries on that side for H hours')
    for K in EC2_BRAKE_K:
        for H in EC2_BRAKE_H:
            tk, skipped = portfolio_brake(h, cid, hold, score, side, sl, K, H, cap=CAP)
            L.append(line(f'brake K={K} H={H} h', np.nonzero(tk)[0], Rb, Rs, hold, extra=f'  declined {int(skipped.sum())}'))
    # 2. max same-side open positions / half size from the 2nd
    L.append('2. SAME-SIDE LIMIT: max N open positions on one side (a signal over the limit is skipped; the slot goes to the next-ranked); or half size from the 2nd same-side position')
    for N in EC2_SAME:
        L.append(line(f'max {N} same-side open', np.nonzero(XR.portfolio(h, cid, hold, score, side, cap=CAP, cap_same=N))[0], Rb, Rs, hold))
    w = XR.same_direction_weights(h[ctl_tk], hold[ctl_tk], side[ctl_tk], cap_same=1, half=0.5, cid=cid[ctl_tk], score=score[ctl_tk])
    L.append(line('half size from the 2nd same-side', ctl_tk, Rb, Rs, hold, wts=w, extra='  (size-weighted mean; R / month is in units of one full-size trade)'))
    # per-trade bars of the control's taken trades (whipsaw, time exit) and of every candidate (re-run arms)
    prev_sl = XR.SL_ATR

    def bars(ix):
        return LB.bars_of(raw, coins[int(cid[ix])], grid0_ms, int(h[ix]), cache)

    def resim(k, maxb, slip_atr):
        """base and stressed R / hold / unfilled-fraction of every candidate under SL width k ATR, targets 2R / 3R of the new risk, time exit maxb; (None for a candidate whose bars end early)."""
        XR.SL_ATR = float(k)
        try:
            legs = ((0.5, 2.0 * k), (0.5, 3.0 * k))
            out = dict(Rb=np.full(n_c, np.nan), Rs=np.full(n_c, np.nan), hold=np.zeros(n_c, np.int64), tf=np.zeros(n_c))
            for ix in range(n_c):
                b = bars(ix)
                if b is None:
                    continue
                o, hi, lo, cl, i, atr = b
                if i + maxb + 1 >= len(o):
                    continue
                r0 = XR.simulate(o, hi, lo, cl, i, atr, int(side[ix]), legs, maxb=maxb, stop_slip=0.0)
                r1 = XR.simulate(o, hi, lo, cl, i, atr, int(side[ix]), legs, maxb=maxb, stop_slip=slip_atr / k)
                out['Rb'][ix], out['Rs'][ix], out['hold'][ix], out['tf'][ix] = r0['R'], r1['R'], r0['hold'], r0['tfrac']
            return out
        finally:
            XR.SL_ATR = prev_sl
    t0 = time.time()
    base_sim = resim(2.0, 48, stress_atr)
    have = np.isfinite(base_sim['Rb'])
    dif = int((np.abs(base_sim['Rb'][have] - Rb[have]) > 1e-9).sum())
    dif_s = int((np.abs(base_sim['Rs'][have] - Rs[have]) > 1e-9).sum())
    if dif or dif_s:
        raise BrainStop(f'ENTRY CHECKS 2: the re-simulation at SL 2.0 ATR / 48 h differs from the control book (base {dif}, stressed {dif_s} of {int(have.sum())} candidates)')
    L.append(f'  (integrity: the re-simulation at SL 2.0 ATR / 48 h equals the control book on all {int(have.sum())} candidates with bars; {n_c - int(have.sum())} without enough bars are left out of the re-run arms; {time.time() - t0:.0f} s)')
    # 3. whipsaw and SL width
    L.append('3a. WHIPSAW: control trades that exited at the stop-loss: did the price LATER (bars after the stop, up to the 48 h window) reach the entry price / +1R / TP1 (+2R = CURRENT first leg, 4 ATR)?')
    sl_ix = [int(x) for x in ctl_tk if sl[x] and have[x]]
    all_ix = [int(x) for x in ctl_tk if have[x]]
    reach = {lv: 0 for lv in (0.0, 2.0, 4.0)}
    any2r = 0
    for ix in sl_ix:
        o, hi, lo, cl, i, atr = bars(ix)
        for lv in reach:
            reach[lv] += _touch(o, hi, lo, i, int(side[ix]), atr, lv, int(hold[ix]) + 1, 48)
    for ix in all_ix:
        o, hi, lo, cl, i, atr = bars(ix)
        any2r += _touch(o, hi, lo, i, int(side[ix]), atr, 4.0, 1, 48)
    ns = max(len(sl_ix), 1)
    nm = {0.0: 'back to the entry price', 2.0: 'reached +1R (2 ATR)', 4.0: 'reached TP1 (+2R, 4 ATR)'}
    for lv in reach:
        cells.append(dict(cell=f'whipsaw: {nm[lv]}', n=len(sl_ix), share=round(reach[lv] / ns, 3)))
        L.append(f'  SL exits n {len(sl_ix)}: price later {nm[lv]} within the 48 h window: {reach[lv]} = {reach[lv] / ns:.0%}')
    cells.append(dict(cell='whipsaw: base rate TP1 touched at any time in 48 h', n=len(all_ix), share=round(any2r / max(len(all_ix), 1), 3)))
    L.append(f'  for scale: all {len(all_ix)} control trades touched +2R at some point inside 48 h (stop ignored): {any2r / max(len(all_ix), 1):.0%} (a price that moved 2 ATR against you has mechanically a decent chance to come back)')
    L.append('3b. SL WIDTH AT ENTRY (entry design, not a live SL change): SL k ATR, same R risk per trade (smaller size), targets 2R / 3R of the NEW risk, 48 h; same candidates, portfolio re-run; stress = the same price slippage as the control (0.03 R at 2 ATR)')
    for k in EC2_WIDTH:
        v = resim(k, 48, stress_atr)
        ok = np.isfinite(v['Rb'])
        h_k = np.where(ok, v['hold'], 0)
        tk = np.nonzero(XR.portfolio(h[ok], cid[ok], h_k[ok], score[ok], side[ok], cap=CAP))[0]
        idx = np.nonzero(ok)[0][tk]
        L.append(line(f'SL {k:g} ATR', idx, v['Rb'], v['Rs'], v['hold'], extra=f"  stop-loss exits {int(((v['Rs'] < v['Rb'] - 1e-9)[idx]).sum())}"))
    # 4. time exit
    L.append('4. TIME EXIT: control trades closed by the 48 h time exit (no stop, remaining fraction closed at the 48th close): what would 72 h / 96 h have done? (first touch after bar 48, the SL counts first in a bar)')
    to_ix = [int(x) for x in ctl_tk if have[x] and base_sim['tf'][x] > 1e-12]
    pure = [x for x in to_ix if base_sim['tf'][x] > 0.999]
    L.append(f'  time exits n {len(to_ix)} of {len(all_ix)} control trades ({len(to_ix) / max(len(all_ix), 1):.0%}); of them {len(pure)} had not touched TP1 (whole position open at 48 h), {len(to_ix) - len(pure)} had banked TP1')
    for T in EC2_HORIZON:
        res = {'tp': 0, 'sl': 0, 'none': 0}
        for ix in pure:
            o, hi, lo, cl, i, atr = bars(ix)
            if i + T + 1 < len(o):
                res[_first_touch(o, hi, lo, i, int(side[ix]), atr, 4.0, 2.0, 49, T)] += 1
        n_p = max(sum(res.values()), 1)
        cells.append(dict(cell=f'time exit {T} h: pure timeouts first touch', n=sum(res.values()), tp1=res['tp'], sl=res['sl'], none=res['none']))
        L.append(f"  {T} h, the {sum(res.values())} timeouts without TP1: reach TP1 first {res['tp']} ({res['tp'] / n_p:.0%}), SL first {res['sl']} ({res['sl'] / n_p:.0%}), neither {res['none']} ({res['none'] / n_p:.0%})")
        v = resim(2.0, T, stress_atr)
        ok = np.isfinite(v['Rb'])
        both = [x for x in to_ix if ok[x]]
        if both:
            d_b, d_s = float(np.mean([v['Rb'][x] - Rb[x] for x in both])), float(np.mean([v['Rs'][x] - Rs[x] for x in both]))
            L.append(f'  {T} h, same {len(both)} trades: mean R 48 h {np.mean([Rb[x] for x in both]):+.3f} -> {T} h {np.mean([v["Rb"][x] for x in both]):+.3f} (diff {d_b:+.3f}; stressed {d_s:+.3f})')
            cells.append(dict(cell=f'time exit {T} h: R change of the timeouts', n=len(both), diff=round(d_b, 4), diff_stress=round(d_s, 4)))
        h_v = np.where(ok, v['hold'], 0)
        tk = np.nonzero(XR.portfolio(h[ok], cid[ok], h_v[ok], score[ok], side[ok], cap=CAP))[0]
        L.append(line(f'time exit {T} h, portfolio re-run', np.nonzero(ok)[0][tk], v['Rb'], v['Rs'], v['hold']))
    L.append(f'ENTRY CHECKS 2: {len(cells)} cells looked at (ledger: count them as looks; none is a test)')
    return L, cells



def run_month(month, ideas, D, raw, grid0_ms, folds, tier_usd, stress, wf_fn, halves, fut, n_windows, step_h, seeds=SEEDS, log=print, clock=time.time,
              idea_limit_s=IDEA_LIMIT_S, month_limit_s=MONTH_LIMIT_S, prebuilt=None, ctx=None):
    """Runs the verified ideas (F-SIZE, F-FILTER). Returns (results dict, text lines). An idea over its time guard is NOT COMPLETED (counted); the month guard stops the rest.
    prebuilt {(seed, window): build_window output} reuses a window already built (the day-4 run builds window 0 / seed 7 for the autopsy before the freeze)."""
    import lab4_research as LB
    import s1rm1_research as S1
    t_start = clock()
    span_h = int(folds[-1][1] - folds[0][0])
    n_h = int(D['hidx'].max()) + 1
    ctx = ctx or LB.context(D, raw, grid0_ms, n_h)
    prebuilt = prebuilt or {}
    size = [it for it in ideas if FAMILIES[it['family']].get('runner') == 'size']
    filt = [it for it in ideas if FAMILIES[it['family']].get('runner') == 'filter']
    split_h, halves_c = split_of(halves, folds, grid0_ms)
    status = {it['id']: 'running' for it in ideas}
    spent = {it['id']: 0.0 for it in ideas}
    win = {sd: {it['id']: [] for it in size + filt} for sd in seeds}
    c0, r0 = None, {}
    L = [f"BRAIN v1.1 {month} (report only; docs/RESEARCH_AUTOPILOT.md section 12): {len(ideas)} frozen ideas, {n_windows} windows x seeds {', '.join(map(str, seeds))}, control F0x "
         f"(PIT + exclusion), stress {stress:g} R; Holm across ALL ideas of the month; time guard {idea_limit_s / 60:.0f} min per idea, {month_limit_s / 3600:.0f} h per month"]
    if filt:
        L.append(f"F-FILTER confirmation segment: entries from hour {split_h} ({', '.join(halves_c)}); the loss autopsy read only the hours before it")
    for sd in seeds:
        for k in range(n_windows):
            live_s = [it for it in size if status[it['id']] == 'running']
            live_f = [it for it in filt if status[it['id']] == 'running']
            if not live_s and not live_f:
                break
            if clock() - t_start > month_limit_s:
                for it in live_s + live_f:
                    status[it['id']] = 'not_completed (month time guard)'
                break
            t0 = clock()
            c = prebuilt.get((sd, k)) or build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h)
            shared = clock() - t0
            first = k == 0 and sd == seeds[0]
            out = size_window(c, live_s) if live_s else {}
            if live_f:
                out.update(filter_window(c, live_f, D, ctx, split_h, keep_books=first))
            for it in live_s + live_f:
                win[sd][it['id']].append(out[it['id']])
                spent[it['id']] += out[it['id']]['seconds'] + shared / len(live_s + live_f)
                if spent[it['id']] > idea_limit_s:
                    status[it['id']] = 'not_completed (idea time guard)'
            if first:
                c0, r0 = c, out
            log(f"  BRAIN seed {sd} window {k + 1}/{n_windows}: F0x n {len(c['T']['tk'])} | shared {shared:.0f} s | " + ' | '.join(f"{i} {out[i]['seconds']:.0f} s" for i in out))
    for it in ideas:
        if status[it['id']] == 'running':
            status[it['id']] = 'completed' if it in size or it in filt else 'skipped (no runner)'
    crit, pv, blocks, fpre = {}, {}, {}, {}
    for it in size:
        if status[it['id']] != 'completed':
            continue
        lines, crit[it['id']], p = size_verdict(it, c0, r0[it['id']], win, grid0_ms, span_h, halves)
        pv.update(p)
        blocks[it['id']] = lines
    span_c = max(int(folds[-1][1]) - split_h, 1)
    for it in filt:
        if status[it['id']] != 'completed':
            continue
        fpre[it['id']], p = filter_pre(it, c0, r0[it['id']], win, grid0_ms, split_h, span_c, halves_c)
        pv.update(p)
    adj = holm_month(pv) if pv else {}
    verdicts, rules = {}, {}
    for it in ideas:
        i = it['id']
        L.append(f"== {i} {it['family']} {json.dumps(it['params'], sort_keys=True)} (prereg {it['prereg']}, sha256 {it['sha256'][:16]}) - {status[i]} ==")
        if i in fpre:
            lines, v = filter_verdict(it, fpre[i], r0[i], win, adj, halves_c)
            L += lines
            verdicts[i] = dict(RR='-', IMP=v)
            if it['family'] == 'F-FILTER' and (r0[i].get('frozen_cuts') is not None or not needs_cuts(it['params'])):
                rules[i] = filter_clauses(it['params'], r0[i].get('frozen_cuts'))
            L.append(f"  VERDICT {i}: IMPROVEMENT {v}")
            continue
        if i not in crit:
            verdicts[i] = dict(RR='NOT COMPLETED' if status[i].startswith('not_completed') else 'NOT RUN', IMP='-')
            continue
        L += blocks[i]
        v = {}
        for test, key in (('RR', 'rr'), ('IMP', 'imp')):
            for a in ('base', 'stress'):
                crit[i][key][a][f'Holm p < {ALPHA_MONTH:.4f} (yearly {ALPHA} / 12; month family of {len(pv) // 2} per arm)'] = adj[(i, test, a)] < ALPHA_MONTH
            v[test] = S1._pass(crit[i][key]['base'], crit[i][key]['stress']).split(' (')[0]
            L.append(f"    {test} criteria (base): " + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit[i][key]['base'].items()))
            L.append(f"    {test} month-Holm p: base {adj[(i, test, 'base')]:.4f}, stress {adj[(i, test, 'stress')]:.4f}")
        verdicts[i] = v
        L.append(f"  VERDICT {i}: RISK REDUCTION {v['RR']} | IMPROVEMENT {v['IMP']}")
    L.append('BRAIN VERDICTS: ' + ' | '.join(f"{i} RR {v['RR']} IMP {v['IMP']}" for i, v in verdicts.items()))
    res = dict(month=month, status=status, verdicts=verdicts, holm_p={f'{k[0]} {k[1]} {k[2]}': float(x) for k, x in adj.items()}, raw_p={f'{k[0]} {k[1]} {k[2]}': float(x) for k, x in pv.items()},
               runtime_s={i: round(spent[i]) for i in spent}, seconds=int(clock() - t_start), filter_rules=rules, split_h=split_h, feats=list(D.get('feats') or []) or None)
    return res, L


# ------------------------------------------------------------------------------------------------ report
def report(res, ideas, rejected, today, hours_cap=MONTH_LIMIT_S / 3600):
    """-> (telegram text, summary.json dict, studies rows, brain_queue rows). Rows use the columns of docs/DASHBOARD_ONE_PAGE.md v2 (+ log / note; brain_queue has NO link column - the prereg path goes into note)."""
    month = res['month']
    summ = dict(schema=1, month=month, budget=dict(hours_used=round(res['seconds'] / 3600, 2), hours_cap=hours_cap), ideas=[], rejected=[dict(proposal=r.get('params'), family=r['family'],
                reason=r['reason']) for r in rejected])
    studies, queue = [], []
    tg = [f"🧠 brain {month}: {len(ideas)} ideas run, {len(rejected)} proposals rejected, {res['seconds'] / 3600:.1f} h used"]
    for n, it in enumerate(ideas, 1):
        i, v, s = it['id'], res['verdicts'].get(it['id'], {}), res['status'].get(it['id'], '')
        win = v.get('RR') == 'PASS' or v.get('IMP') == 'PASS'
        hp = {k: res['holm_p'].get(f'{i} {k}') for k in ('RR base', 'RR stress', 'IMP base', 'IMP stress')}
        verdict = f"RR {v.get('RR')} / IMP {v.get('IMP')}"
        if it['family'] in ('F-FILTER', 'F-COOLDOWN'):
            verdict = f"IMP {v.get('IMP')}"
        metric = 'mean R vs F0x (confirmation segment)' if it['family'] in ('F-FILTER', 'F-COOLDOWN') else 'maxDD / return vs K0'
        summ['ideas'].append(dict(id=i, family=it['family'], params=it['params'], source=it.get('source'), prereg_sha256=it['sha256'],
                                  status=s.split(' ')[0], primary=dict(metric=metric, holm_p=hp), verdict=verdict,
                                  next='forward holdout + shadow' if win else 'none', runtime_s=res['runtime_s'].get(i)))
        tg.append(f"{i} {it['family']} {idea_label(it)}: {verdict} ({s})")
        studies.append(dict(id=i, title=f"brain {it['family']}: {idea_label(it)}"[:200], family=it['family'], status='DONE' if s == 'completed' else 'DROPPED',
                            verdict=verdict[:80], opened=month + '-01', decided=today, prereg=it['prereg'], results=f'research/autopilot/{month}/RESULTS.md',
                            next_step='forward holdout + shadow before Ahmed' if win else '-', log=''))
        queue.append(dict(id=f'B-{month}-{n:02d}', kind='run', title=f"{i} {it['family']}"[:200], priority=str(n), status='DONE', created=month + '-01', eta=today,
                          needs_ahmed='yes' if win else 'no', note=f"{verdict}; {it['prereg']}"[:200]))      # no link column: the A35 export's allow-list has none (DASHBOARD_ONE_PAGE v2)
    return '\n'.join(tg), summ, studies, queue


WINNER_OPS = ('<', '<=', '>', '>=', '==')
WINNER_INT_EQ = ('side', 'hour', 'dow')


def winner_file_ok(w, feats=None):
    """The bot's accept rules for research/brain/winners/<id>.json (Lane A rm/A48-brain-shadow, 2026-12-08): kind brain-winner; rule = EXACTLY {kind, when} (filter) or
    {kind, rules} (size); when = 1-4 clauses {f, op, v}; '==' only for side / hour / dow with an integer v; size: 1-8 rules {when, mult}, mult in 0.714..1.429.
    Extra keys inside `rule` make the file INVALID on the bot; top-level extra keys are allowed. f must be a column of the champion model's meta feature list or `side`
    (A48 11f16d3: prob / edge / pL / close are INVALID); feats = that list (None = the F-FILTER feature set). Returns (ok, reason)."""
    names = set(feats if feats is not None else FILTER_FEATURES + ('hour', 'dow')) | {'side'}
    def clauses_ok(cl):
        if not isinstance(cl, list) or not 1 <= len(cl) <= 4:
            return False
        for c in cl:
            if not isinstance(c, dict) or set(c) != {'f', 'op', 'v'} or c['op'] not in WINNER_OPS or not isinstance(c['f'], str) or c['f'] not in names:
                return False
            if isinstance(c['v'], bool) or not isinstance(c['v'], (int, float)):
                return False
            if c['op'] == '==' and (c['f'] not in WINNER_INT_EQ or not isinstance(c['v'], int)):
                return False
        return True
    r = w.get('rule')
    if w.get('schema') != 1 or w.get('kind') != 'brain-winner' or not isinstance(r, dict):
        return False, 'header'
    if r.get('kind') == 'filter':
        return (set(r) == {'kind', 'when'} and clauses_ok(r['when'])), 'filter rule'
    if r.get('kind') == 'size':
        ok = set(r) == {'kind', 'rules'} and isinstance(r['rules'], list) and 1 <= len(r['rules']) <= 8 and all(
            isinstance(x, dict) and set(x) == {'when', 'mult'} and clauses_ok(x['when']) and isinstance(x['mult'], (int, float)) and 0.714 <= x['mult'] <= 1.429 for x in r['rules'])
        return ok, 'size rule'
    return False, 'rule kind'


def winners(res, ideas):
    """winners.json (the month's record in the bucket) or None when no idea passed. Each shadowable winner is ALSO a ready file in the bot's exact format
    (research/brain/<month>/winners/<W-id>.json, checked by winner_file_ok): Lane B commits it unchanged as research/brain/winners/<W-id>.json on an rm/B branch, pushed in a
    gated train; the bot never reads the bucket. A winner must still pass the forward holdout AND shadow before Ahmed sees it as a result.
    Rules the bot cannot reproduce from a live X row (F-SIZE: concentration, drawdown, regime, and the margin terciles) are listed as 'not shadowable (v1)' (no file)."""
    files, nots = [], []
    for it in ideas:
        v = res['verdicts'].get(it['id'], {})
        if 'PASS' not in (v.get('RR'), v.get('IMP')):
            continue
        hp = {k: res['holm_p'].get(f"{it['id']} {k}") for k in ('RR base', 'RR stress', 'IMP base', 'IMP stress') if f"{it['id']} {k}" in res['holm_p']}
        if it['family'] == 'F-FILTER' and it['id'] in res.get('filter_rules', {}):
            w = dict(schema=1, kind='brain-winner', id=f"W-{res['month']}-{len(files) + 1:02d}", idea=it['id'], month=res['month'], family=it['family'],
                     prereg_sha256=it['sha256'], verdict=v, holm_p=hp,
                     definition=filter_text(it['params']) + '; features = the champion own X-row columns at the signal (coin, hour), float32; side +1 long / -1 short; '
                                'the frozen v = the tercile cut over ALL futures-listed candidate signals of the search window (window 0 / seed 7)',
                     shadow_note='the bot shows this filter REMOVAL-ONLY (skipped trades, no refill); the research IMP test refilled the freed slots with the next-ranked '
                                 'signals, so shadow and research are not the same book. A winner id is never reused with another rule (the bot keys its forward-only scoring '
                                 'on the rule hash).',
                     rule=dict(kind='filter', when=res['filter_rules'][it['id']]))
            ok, why = winner_file_ok(w, res.get('feats'))
            if ok:
                files.append(w)
                continue
            nots.append(dict(idea=it['id'], family=it['family'], verdict=v, holm_p=hp, note=f'not written: the bot would reject the file ({why})'))
        else:
            nots.append(dict(idea=it['id'], family=it['family'], verdict=v, holm_p=hp, note='not shadowable (v1): the rule needs state the live X row does not carry'))
    return dict(schema=1, kind='brain-winners', month=res['month'], winners=files, not_shadowable=nots) if files or nots else None


def cumulative_looks(ledger_rows):
    """(tests, ideas, months): every brain idea (id A-YYYY-MM-NN, counted once per id, whatever its status) times the tests of its family. Holm is per month only, so this running count
    (QA finding 2) is printed with every month and written into the ledger note; the sealed forward holdout + shadow stay the final judge. Human looks are counted by human_looks (ledger [looks N] markers), reported next to this number."""
    seen = {}
    for r in ledger_rows:
        m = re.match(r'^A-(\d{4}-\d{2})-\d+$', r.get('id') or '')
        if m and (r.get('family') in FAMILIES):
            seen[r['id']] = (m.group(1), r['family'])
    tests = sum(len(FAMILIES[f].get('tests', ('RR', 'IMP'))) for _m, f in seen.values())
    return tests, len(seen), len({m for m, _f in seen.values()})


HUMAN_LOOK_RE = re.compile(r'\[looks (\d+)\]')


def human_looks(ledger_rows):
    """Looks taken by humans outside the brain (entry-check cells, autopsies): the sum of the `[looks N]` markers in the NOTE of every non-brain ledger row (one marker per row; a group of
    rows from one run carries the marker once, on its first row). Brain ids (A-YYYY-MM-NN) are counted by cumulative_looks, never here. No marker = not counted (a row must say how many)."""
    n = 0
    for r in ledger_rows:
        if re.match(r'^A-\d{4}-\d{2}-\d+$', r.get('id') or ''):
            continue
        m = HUMAN_LOOK_RE.search(r.get('note') or '')
        if m:
            n += int(m.group(1))
    return n


def looks_text(ledger_rows):
    t, n, m = cumulative_looks(ledger_rows)
    h = human_looks(ledger_rows)
    return (f'BRAIN CUMULATIVE LOOKS: {t} tests in {n} brain ideas over {m} month(s) so far + {h} human looks (entry-check cells, autopsies) '
            f'(Holm covers one month at a time at yearly alpha {ALPHA} / 12 = {ALPHA_MONTH:.4f}; the sealed forward holdout + shadow are the final judge, not any single month)')


def result_rows(ideas, res, today, looks=None):
    """The ledger rows of the month AFTER the run (status DONE, the verdict in search_window_result): next month's proposer reads them from the bucket (near-duplicate block)."""
    out = []
    for it in ideas:
        v = res['verdicts'].get(it['id'], {})
        st = res['status'].get(it['id'], '')
        out.append(dict(id=it['id'], family=it['family'], parameters='brain ' + json.dumps(it['params'], sort_keys=True), date=today, proposed_by=f"brain v1.1 ({it.get('source')})",
                        search_window_result=('NOT COMPLETED' if st.startswith('not_completed') else f"RR {v.get('RR')} / IMP {v.get('IMP')}"), holdout_look='no',
                        status='DONE' if st == 'completed' else 'NOT COMPLETED', note=f"prereg sha256 {it['sha256']}; {it['prereg']}" + (f'; {looks}' if looks else '')))
    return out


def bucket_history(get, prefix):
    """Ledger rows of every earlier brain month in the bucket (research/brain/index.json -> <month>/ledger_rows.csv). get(key) -> bytes or None. Missing files = no rows."""
    raw = get(prefix + 'index.json')
    if not raw:
        return [], []
    months = json.loads(raw.decode('utf-8')).get('months', [])
    rows = []
    for m in months:
        b = get(f'{prefix}{m}/ledger_rows.csv')
        if b:
            rows += list(csv.DictReader(io.StringIO(b.decode('utf-8'))))
    return rows, months


def rows_csv(rows):
    if not rows:
        return ''
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ CLI (Lane B, local)
def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog='brain.py')
    ap.add_argument('cmd', choices=('propose', 'freeze'))
    ap.add_argument('--month', required=True)
    ap.add_argument('--max', type=int, default=MAX_IDEAS)
    ap.add_argument('--today', default=time.strftime('%Y-%m-%d', time.gmtime()))
    a = ap.parse_args(argv)
    ideas, rej = propose(read_csv(LEDGER), read_csv(STUDIES), a.max)
    for x in ideas:
        print('PROPOSE', x['family'], json.dumps(x['params'], sort_keys=True))
    for r in rej:
        print('REJECT ', r['family'], json.dumps(r['params'], sort_keys=True) if r['params'] else '', '-', r['reason'])
    if a.cmd == 'freeze':
        man = freeze(ideas, a.month, a.today)
        print('FROZEN', a.month, [x['id'] for x in man['ideas']])


if __name__ == '__main__':
    _main(sys.argv[1:])
