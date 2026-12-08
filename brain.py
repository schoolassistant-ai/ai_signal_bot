"""Research brain v1 (docs/RESEARCH_AUTOPILOT.md section 12). REPORT ONLY, research. Never trades, never touches an account, never runs generated code.

An IDEA is a configuration {family, params} of a reviewed family that is already in this repo; the brain only chooses parameters from the family's fixed grid.
  propose()      ledger / studies + the family registry -> ranked ideas + logged rejections (near-duplicates of failed ideas, paused families, repeats)
  freeze()       renders the family's FROZEN template per idea, writes research/autopilot/YYYY-MM/<id>.md + month.json, appends ledger rows (sha256 in `note`)
  verify_month() the trainer refuses an idea whose prereg file is missing, changed after the freeze, or whose sha256 is not in the ledger
  run_month()    all of the month's ideas on ONE shared walk-forward per (window, seed), each under its time guard; Holm across EVERY idea of the month
  report()       the research Telegram text, summary.json (RESEARCH_AUTOPILOT section 8) and the rows for research/lab/studies.csv / brain_queue.csv
Local use (Lane B): `python brain.py propose --month 2026-12` / `python brain.py freeze --month 2026-12 --max 4`; the trainer runs a frozen month with MONTHLY_BRAIN=true."""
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
SEEDS = (7, 11, 13)
ALPHA = 0.05
MAX_IDEAS = 4
IDEA_LIMIT_S = 90 * 60                    # RESEARCH_AUTOPILOT section 6: <= 90 min per idea (its own share; the shared walk-forward is counted once for the month)
MONTH_LIMIT_S = 8 * 3600
FAILED_WORDS = ('NO EVIDENCE', 'NOT PASSED', 'NOT READ', 'WORSE', 'FRAGILE', 'STOP', 'CLOSED', 'DROPPED', 'NOT COMPLETED')

SIZE_COMPONENTS = ('confidence', 'concentration', 'regime', 'drawdown')       # RM1 (a, b, c, d) = s1rm1_research.fit_and_size(free=...)
FAMILIES = {
    'F-SIZE': dict(status='ACTIVE', runner='size', target='F0x sizing overlay (RM1 components, equal realised mean risk vs flat K0)',
                   grid={c: (0, 1) for c in SIZE_COMPONENTS}, max_on=2, cost_s=10),
    'F-FILTER': dict(status='NO_RUNNER', why='family code not built (brain v1.1)'),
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


class BrainStop(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ files
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def _failed(text):
    t = (text or '').upper()
    return any(w in t for w in FAILED_WORDS)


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
    names = list(f['grid'])
    for combo in itertools.product(*(f['grid'][n] for n in names)):
        prm = dict(zip(names, combo))
        if family == 'F-SIZE' and not (1 <= sum(prm.values()) <= f['max_on']):
            continue
        yield prm


def grid_distance(family, a, b):
    g = FAMILIES[family]['grid']
    return sum(abs(g[n].index(a[n]) - g[n].index(b[n])) for n in g)


def propose(ledger_rows, studies_rows, max_ideas=MAX_IDEAS, families=None):
    """Returns (ideas, rejections). An idea is REJECTED when its family is not ACTIVE, when it repeats an idea already tested or frozen, or when it is within ONE grid step of a
    FAILED idea of the same family (RESEARCH_AUTOPILOT section 4). Ranking: fewer active components first (the simplest change), then the family's component order (deterministic)."""
    hist = history(ledger_rows, studies_rows)
    seen = {sig_key(f, p) for f, p, _, _ in hist}
    ideas, rej = [], []
    for fam, f in (families or FAMILIES).items():
        if f['status'] != 'ACTIVE':
            rej.append(dict(family=fam, params=None, reason=f"family {f['status']}: {f.get('why', '')}"))
            continue
        for prm in candidates(fam):
            k = sig_key(fam, prm)
            if k in seen:
                rej.append(dict(family=fam, params=prm, reason='already tested or frozen'))
                continue
            near = [sid for hf, hp, failed, sid in hist if failed and hf == fam and grid_distance(fam, prm, hp) <= 1]
            if near:
                rej.append(dict(family=fam, params=prm, reason=f"near-duplicate of failed {', '.join(near)} (<= 1 grid step)"))
                continue
            ideas.append(dict(family=fam, params=prm, source='ledger', cost_s=f['cost_s']))
    ideas.sort(key=lambda x: (sum(x['params'].values()), x['family'], tuple(i for i, n in enumerate(FAMILIES[x['family']]['grid']) if x['params'][n])))
    for x in ideas[max_ideas:]:
        rej.append(dict(family=x['family'], params=x['params'], reason=f'over the month budget ({max_ideas} ideas)'))
    return ideas[:max_ideas], rej


# ------------------------------------------------------------------------------------------------ freeze / verify
def _sha(text):
    return hashlib.sha256(text.replace('\r\n', '\n').encode('utf-8')).hexdigest()


def render(template, idea, month, n_ideas):
    if FROZEN_MARK not in template:
        raise BrainStop(f"the {idea['family']} template is not frozen (needs the line '{FROZEN_MARK}', set by a human)")
    on = [n for n, v in idea['params'].items() if v]
    rep = {'{{id}}': idea['id'], '{{family}}': idea['family'], '{{month}}': month, '{{params}}': json.dumps(idea['params'], sort_keys=True),
           '{{components}}': ', '.join(on) or '-', '{{n_ideas}}': str(n_ideas), '{{holm_size}}': str(2 * n_ideas), '{{target}}': FAMILIES[idea['family']]['target']}
    out = template
    for a, b in rep.items():
        out = out.replace(a, b)
    if '{{' in out:
        raise BrainStop('unrendered placeholder in the template: ' + re.findall(r'\{\{[^}]*\}\}', out)[0])
    return out


def freeze(ideas, month, today, ledger_path=LEDGER, months_dir=MONTHS, templates_dir=TEMPLATES):
    """Writes one prereg per idea + month.json and appends one ledger row per idea (existing columns; the sha256 goes into `note`). Refuses an existing month."""
    if not re.match(r'^\d{4}-\d{2}$', month):
        raise BrainStop('month must be YYYY-MM')
    d = os.path.join(months_dir, month)
    if os.path.exists(os.path.join(d, 'month.json')):
        raise BrainStop(f'{month} is already frozen (a change is a NEW idea next month)')
    os.makedirs(d, exist_ok=True)
    man = dict(schema=1, month=month, frozen_at=today, holm='all ideas of the month: RISK REDUCTION and IMPROVEMENT per idea, base and stress separately', ideas=[])
    rows = []
    for i, idea in enumerate(ideas, 1):
        idea = dict(idea, id=f'A-{month}-{i:02d}')
        with open(os.path.join(templates_dir, idea['family'] + '.md'), encoding='utf-8') as f:
            text = render(f.read(), idea, month, len(ideas))
        rel = f"research/autopilot/{month}/{idea['id']}.md"
        with open(os.path.join(d, idea['id'] + '.md'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        h = _sha(text)
        man['ideas'].append(dict(id=idea['id'], family=idea['family'], params=idea['params'], prereg=rel, sha256=h, source=idea.get('source')))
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
        adj, _ = XR.holm([pvals[k] for k in keys], ALPHA)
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
    """The shared part of a window: the S0 walk-forward (seed sd), the F0x book base / stress and its trade table (s1rm1_research.trade_table). Built ONCE for all ideas."""
    import pseries_research as PS
    import s1rm1_research as S1
    coins = D['coins']
    keep = {x: np.full(len(D['hidx']), np.nan) for x in ('pL', 'pS', 'thrL', 'thrS')}
    tr, fk = wf_fn(k * step_h, None if sd == SEEDS[0] else sd, keep, None)
    books = {}
    for a, s in (('base', 0.0), ('stress', stress)):
        sA, mA = PS.simulate(coins, tr, raw, grid0_ms, tier_usd, s)
        sA['fvol'], sA['fok'] = PS.fut_lookup(fut, coins, sA['cid'], sA['h'])
        books[a] = PS.variant(sA, mA, mask=sA['fok'], score=sA['score_abs'])
    if not np.array_equal(books['stress']['tk'], books['base']['tk']):
        raise BrainStop('BRAIN: the stressed control took a different set of trades than the unstressed one')
    T = S1.trade_table(books['base'], ctx['r'], ctx['btc_r'], fk)
    return dict(books=books, T=T, R_b=books['base']['sim']['R'][T['tk']], P_b=[books['base']['sim']['path'][i] for i in T['tk']], fk=fk)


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


def run_month(month, ideas, D, raw, grid0_ms, folds, tier_usd, stress, wf_fn, halves, fut, n_windows, step_h, seeds=SEEDS, log=print, clock=time.time,
              idea_limit_s=IDEA_LIMIT_S, month_limit_s=MONTH_LIMIT_S):
    """Runs the verified ideas (F-SIZE in v1). Returns (results dict, text lines). An idea over its time guard is NOT COMPLETED (counted); the month guard stops the rest."""
    import lab4_research as LB
    import s1rm1_research as S1
    t_start = clock()
    span_h = int(folds[-1][1] - folds[0][0])
    n_h = int(D['hidx'].max()) + 1
    ctx = LB.context(D, raw, grid0_ms, n_h)
    size = [it for it in ideas if FAMILIES[it['family']]['runner'] == 'size']
    status = {it['id']: 'running' for it in ideas}
    spent = {it['id']: 0.0 for it in ideas}
    win = {sd: {it['id']: [] for it in size} for sd in seeds}
    c0, r0 = None, {}
    L = [f"BRAIN v1 {month} (report only; docs/RESEARCH_AUTOPILOT.md section 12): {len(ideas)} frozen ideas, {n_windows} windows x seeds {', '.join(map(str, seeds))}, control F0x "
         f"(PIT + exclusion), stress {stress:g} R; Holm across ALL ideas of the month; time guard {idea_limit_s / 60:.0f} min per idea, {month_limit_s / 3600:.0f} h per month"]
    for sd in seeds:
        for k in range(n_windows):
            live = [it for it in size if status[it['id']] == 'running']
            if not live:
                break
            if clock() - t_start > month_limit_s:
                for it in live:
                    status[it['id']] = 'not_completed (month time guard)'
                break
            t0 = clock()
            c = build_window(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h)
            shared = clock() - t0
            out = size_window(c, live)
            for it in live:
                win[sd][it['id']].append(out[it['id']])
                spent[it['id']] += out[it['id']]['seconds'] + shared / len(live)
                if spent[it['id']] > idea_limit_s:
                    status[it['id']] = 'not_completed (idea time guard)'
            if k == 0 and sd == seeds[0]:
                c0, r0 = c, out
            log(f"  BRAIN seed {sd} window {k + 1}/{n_windows}: F0x n {len(c['T']['tk'])} | shared {shared:.0f} s | " + ' | '.join(f"{i} {out[i]['seconds']:.0f} s" for i in out))
    for it in ideas:
        if status[it['id']] == 'running':
            status[it['id']] = 'completed' if it in size else 'skipped (no runner)'
    crit, pv, blocks = {}, {}, {}
    for it in size:
        if status[it['id']] != 'completed':
            continue
        lines, crit[it['id']], p = size_verdict(it, c0, r0[it['id']], win, grid0_ms, span_h, halves)
        pv.update(p)
        blocks[it['id']] = lines
    adj = holm_month(pv)
    verdicts = {}
    for it in ideas:
        i = it['id']
        L.append(f"== {i} {it['family']} {json.dumps(it['params'], sort_keys=True)} (prereg {it['prereg']}, sha256 {it['sha256'][:16]}) - {status[i]} ==")
        if i not in crit:
            verdicts[i] = dict(RR='NOT COMPLETED' if status[i].startswith('not_completed') else 'NOT RUN', IMP='-')
            continue
        L += blocks[i]
        v = {}
        for test, key in (('RR', 'rr'), ('IMP', 'imp')):
            for a in ('base', 'stress'):
                crit[i][key][a][f'Holm p < {ALPHA} (month family of {len(pv) // 2} per arm)'] = adj[(i, test, a)] < ALPHA
            v[test] = S1._pass(crit[i][key]['base'], crit[i][key]['stress']).split(' (')[0]
            L.append(f"    {test} criteria (base): " + ' | '.join(f"{n}: {'yes' if ok else 'NO'}" for n, ok in crit[i][key]['base'].items()))
            L.append(f"    {test} month-Holm p: base {adj[(i, test, 'base')]:.4f}, stress {adj[(i, test, 'stress')]:.4f}")
        verdicts[i] = v
        L.append(f"  VERDICT {i}: RISK REDUCTION {v['RR']} | IMPROVEMENT {v['IMP']}")
    L.append('BRAIN VERDICTS: ' + ' | '.join(f"{i} RR {v['RR']} IMP {v['IMP']}" for i, v in verdicts.items()))
    res = dict(month=month, status=status, verdicts=verdicts, holm_p={f'{k[0]} {k[1]} {k[2]}': float(x) for k, x in adj.items()}, raw_p={f'{k[0]} {k[1]} {k[2]}': float(x) for k, x in pv.items()},
               runtime_s={i: round(spent[i]) for i in spent}, seconds=int(clock() - t_start))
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
        summ['ideas'].append(dict(id=i, family=it['family'], params=it['params'], source=it.get('source'), prereg_sha256=it['sha256'],
                                  status=s.split(' ')[0], primary=dict(metric='maxDD / return vs K0', holm_p=hp), verdict=verdict,
                                  next='shadow' if win else 'none', runtime_s=res['runtime_s'].get(i)))
        tg.append(f"{i} {it['family']} {'+'.join(c for c, x in it['params'].items() if x)}: {verdict} ({s})")
        studies.append(dict(id=i, title=f"brain {it['family']}: {'+'.join(c for c, x in it['params'].items() if x)}"[:200], family=it['family'], status='DONE' if s == 'completed' else 'DROPPED',
                            verdict=verdict[:80], opened=month + '-01', decided=today, prereg=it['prereg'], results=f'research/autopilot/{month}/RESULTS.md',
                            next_step='shadow (Ahmed)' if win else '-', log=''))
        queue.append(dict(id=f'B-{month}-{n:02d}', kind='run', title=f"{i} {it['family']}"[:200], priority=str(n), status='DONE', created=month + '-01', eta=today,
                          needs_ahmed='yes' if win else 'no', note=f"{verdict}; {it['prereg']}"[:200]))      # no link column: the A35 export's allow-list has none (DASHBOARD_ONE_PAGE v2)
    return '\n'.join(tg), summ, studies, queue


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
