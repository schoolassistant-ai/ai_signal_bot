"""Research brain v1 (brain.py + the opt-in monthly stage MONTHLY_BRAIN). Synthetic data, no network."""
import csv
import json
import os

import numpy as np
import pytest

import brain as BR
import exit_research as XR
import futures_data as FD
import monthly_job as M
import s1rm1_research as S1
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


STUDIES = [dict(id='RM1', status='DONE', verdict='NO EVIDENCE (Holm p 0.79)'), dict(id='I-001', status='DONE', verdict='NO EVIDENCE (RR and IMP)')]


def _prm(*on):
    return {c: int(c in on) for c in BR.SIZE_COMPONENTS}


def test_proposer_blocks_repeats_near_duplicates_of_failures_and_paused_families():
    ideas, rej = BR.propose([], STUDIES, max_ideas=10)
    got = [x['params'] for x in ideas]
    assert _prm('concentration') not in got                                             # I-001 itself: already tested
    for near in (_prm('confidence', 'concentration'), _prm('concentration', 'regime'), _prm('concentration', 'drawdown')):
        assert near not in got                                                           # one grid step from the failed I-001
        assert any(r['params'] == near and 'near-duplicate of failed I-001' in r['reason'] for r in rej)
    assert got == [_prm('confidence'), _prm('regime'), _prm('drawdown'), _prm('confidence', 'regime'), _prm('confidence', 'drawdown'), _prm('regime', 'drawdown')]
    assert all(x['family'] == 'F-SIZE' for x in ideas)
    fams = {r['family']: r['reason'] for r in rej if r['params'] is None}
    assert fams['F-EXIT'].startswith('family PAUSED') and fams['F-MKT'].startswith('family HUMAN') and 'F-FILTER' not in fams     # F-FILTER is ACTIVE: its ideas come only from the autopsy
    four, rej4 = BR.propose([], STUDIES, max_ideas=4)
    assert [x['params'] for x in four] == got[:4] and sum('over the month budget' in r['reason'] for r in rej4) == 2
    ok_hist = [dict(id='RM1', status='DONE', verdict='PASS'), dict(id='I-001', status='DONE', verdict='PASS')]
    assert _prm('confidence', 'concentration') in [x['params'] for x in BR.propose([], ok_hist, max_ideas=10)[0]]    # a PASSED neighbour is not blocked


def _frozen_templates(tmp_path):
    d = tmp_path / 'templates'
    d.mkdir()
    src = open(os.path.join(BR.TEMPLATES, 'F-SIZE.md'), encoding='utf-8').read()
    assert BR.FROZEN_MARK + ' 2026-12-08' in src and 'per-trade risk <= 0.5 %' in src   # frozen by Ahmed's OK 2026-12-08, with the live-use limits
    (d / 'F-SIZE.md').write_text(src, encoding='utf-8')
    return str(d)


def _draft_templates(tmp_path):
    d = tmp_path / 'draft_templates'
    d.mkdir()
    src = open(os.path.join(BR.TEMPLATES, 'F-SIZE.md'), encoding='utf-8').read()
    (d / 'F-SIZE.md').write_text(src.replace(BR.FROZEN_MARK, 'TEMPLATE STATUS: DRAFT'), encoding='utf-8')
    return str(d)


def test_freeze_needs_a_frozen_template_writes_hashes_and_verify_refuses_any_change(tmp_path):
    ideas, _ = BR.propose([], STUDIES, max_ideas=2)
    led, months = str(tmp_path / 'ledger.csv'), str(tmp_path / 'autopilot')
    with pytest.raises(BR.BrainStop, match='not frozen'):
        BR.freeze(ideas, '2026-12', '2026-12-08', ledger_path=led, months_dir=months, templates_dir=_draft_templates(tmp_path))   # a DRAFT template is refused
    man = BR.freeze(ideas, '2026-12', '2026-12-08', ledger_path=led, months_dir=months, templates_dir=_frozen_templates(tmp_path))
    assert [x['id'] for x in man['ideas']] == ['A-2026-12-01', 'A-2026-12-02']
    rows = list(csv.DictReader(open(led, encoding='utf-8')))
    assert [r['status'] for r in rows] == ['FROZEN', 'FROZEN'] and rows[0]['note'].startswith('prereg sha256 ' + man['ideas'][0]['sha256'])
    text = open(os.path.join(months, '2026-12', 'A-2026-12-01.md'), encoding='utf-8').read()
    assert 'components confidence' in text and '{{' not in text and '2 ideas x RR and IMP = 4 tests' in text
    ok, bad = BR.verify_month('2026-12', ledger_path=led, months_dir=months)
    assert [x['id'] for x in ok] == ['A-2026-12-01', 'A-2026-12-02'] and bad == []
    with pytest.raises(BR.BrainStop, match='already frozen'):
        BR.freeze(ideas, '2026-12', '2026-12-09', ledger_path=led, months_dir=months)
    p = os.path.join(months, '2026-12', 'A-2026-12-02.md')
    open(p, 'a', encoding='utf-8').write('\nan edit after the freeze\n')
    ok, bad = BR.verify_month('2026-12', ledger_path=led, months_dir=months)
    assert [x['id'] for x in ok] == ['A-2026-12-01'] and 'changed after the freeze' in bad[0]
    rows[0]['status'] = 'NO EVIDENCE'
    with open(led, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=BR.LEDGER_COLS)
        w.writeheader()
        w.writerows(rows)
    ok, bad = BR.verify_month('2026-12', ledger_path=led, months_dir=months)
    assert ok == [] and any('not FROZEN' in b for b in bad)
    nxt, rej = BR.propose(rows, STUDIES, max_ideas=10)                                    # the failed brain idea now blocks its own neighbours
    assert _prm('confidence') not in [x['params'] for x in nxt] and any('near-duplicate of failed A-2026-12-01' in r['reason'] for r in rej)
    assert BR.verify_month('2027-01', ledger_path=led, months_dir=months)[1][0].startswith('2027-01: no frozen month')


def test_holm_runs_over_every_idea_of_the_month_per_stress_arm():
    pv = {('A', 'RR', 'base'): 0.01, ('A', 'IMP', 'base'): 0.04, ('B', 'RR', 'base'): 0.03, ('B', 'IMP', 'base'): 0.5, ('A', 'RR', 'stress'): 0.01}
    adj = BR.holm_month(pv)
    assert adj[('A', 'RR', 'base')] == pytest.approx(0.04) and adj[('B', 'RR', 'base')] == pytest.approx(0.09) and adj[('A', 'RR', 'stress')] == pytest.approx(0.01)
    assert adj[('A', 'IMP', 'base')] == pytest.approx(0.09)                              # 4 tests per arm, not a family of 2 per idea


def test_time_guard_marks_an_idea_not_completed_and_the_report_counts_it(monkeypatch):
    import lab4_research as LB
    monkeypatch.setattr(LB, 'context', lambda *a: {})
    monkeypatch.setattr(BR, 'build_window', lambda *a: dict(T=dict(tk=np.arange(5))))
    monkeypatch.setattr(BR, 'size_window', lambda c, ideas: {it['id']: dict(seconds=10.0, summ={}, w=None, info=None) for it in ideas})
    ideas = [dict(id='A-2026-12-01', family='F-SIZE', params=_prm('regime'), prereg='p1', sha256='a' * 64), dict(id='A-2026-12-02', family='F-SIZE', params=_prm('drawdown'), prereg='p2', sha256='b' * 64)]
    D = dict(hidx=np.arange(10))
    res, L = BR.run_month('2026-12', ideas, D, {}, 0, [(0, 10)], 5e6, 0.03, None, [], None, 8, 72, log=lambda *a: None, idea_limit_s=15)
    assert res['status'] == {'A-2026-12-01': 'not_completed (idea time guard)', 'A-2026-12-02': 'not_completed (idea time guard)'}
    assert res['verdicts']['A-2026-12-01']['RR'] == 'NOT COMPLETED' and 'BRAIN VERDICTS' in L[-1]
    tg, summ, studies, queue = BR.report(res, ideas, [dict(family='F-EXIT', params=None, reason='family PAUSED')], '2026-12-20')
    assert summ['ideas'][0]['status'] == 'not_completed' and summ['rejected'][0]['reason'] == 'family PAUSED' and studies[0]['status'] == 'DROPPED'
    assert set(studies[0]) == {'id', 'title', 'family', 'status', 'verdict', 'opened', 'decided', 'prereg', 'results', 'next_step', 'log'}
    assert set(queue[0]) == {'id', 'kind', 'title', 'priority', 'status', 'created', 'eta', 'needs_ahmed', 'note'} and queue[0]['kind'] == 'run' and queue[0]['note'].endswith('; p1')
    assert BR.rows_csv(studies).splitlines()[0].startswith('id,title,family,status,verdict')


# ------------------------------------------------------------------------------------------------ the monthly stage end to end
def test_the_brain_stage_is_opt_in_refuses_unverified_months_and_runs_end_to_end(world, tmp_path, monkeypatch):
    assert M.make_cfg({})['brain'] is False and M.make_cfg({'MONTHLY_BRAIN': 'true', 'MONTHLY_BRAIN_MONTH': '2026-12'})['brain_month'] == '2026-12'
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    import rmodel_research as RM
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    led, months = str(tmp_path / 'ledger.csv'), str(tmp_path / 'autopilot')
    ideas, _ = BR.propose([], STUDIES, max_ideas=2)
    BR.freeze(ideas, '2026-12', '2026-12-08', ledger_path=led, months_dir=months, templates_dir=_frozen_templates(tmp_path))
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, brain=True, brain_month='2026-12', brain_dir=months, brain_ledger=led, brain_test_unpinned=True,
                  pseries_fut_source=src, batch2=False, stability_windows=2, stop_slip_r=0.03)
    s3 = FakeS3()
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=s3, notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'BRAIN v1.1 2026-12' in d, '\n'.join(x[:1500] for x in d.splitlines() if 'BRAIN' in x)
    for s in ('BRAIN 2026-12: 2 idea(s) verified', '== A-2026-12-01 F-SIZE', '== A-2026-12-02 F-SIZE', 'month-Holm p', 'VERDICT A-2026-12-01', 'BRAIN VERDICTS',
              'BRAIN DASHBOARD ROWS (studies.csv):', 'MONTHLY_BRAIN=true: the brain refits its control'):
        assert s in d, (s, d[d.index('BRAIN v1'):][:5000])
    out = r['batch2']['brain']['out_dir']
    summ = json.load(open(os.path.join(out, 'summary.json'), encoding='utf-8'))
    assert summ['month'] == '2026-12' and [x['id'] for x in summ['ideas']] == ['A-2026-12-01', 'A-2026-12-02'] and all(x['status'] == 'completed' for x in summ['ideas'])
    assert len(list(csv.DictReader(open(os.path.join(out, 'studies_rows.csv'), encoding='utf-8')))) == 2
    assert 'brain' in [g['stage'] for g in r['g5']] and 'stability' not in [g['stage'] for g in r['g5']] and XR.STOP_SLIP_R == 0.0
    keys = [k for k, _ in s3.puts]
    assert keys[-1] == 'research/brain/latest.json' and 'research/brain/2026-12/summary.json' in keys and 'research/brain/2026-12/studies_rows.csv' in keys
    assert 'BRAIN UPLOAD: 4 files to research/brain/2026-12/' in d and not any(k.startswith('spot/') for k in keys)
    open(os.path.join(months, '2026-12', 'A-2026-12-01.md'), 'a', encoding='utf-8').write('tampered')
    (tmp_path / 'b').mkdir()
    r1 = M.run_monthly(dict(cfg, workdir=str(tmp_path / 'b')), loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert 'BRAIN 2026-12: 1 idea(s) verified | REFUSED: A-2026-12-01: prereg changed after the freeze' in r1['digest']
    (tmp_path / 'c').mkdir()
    r2 = M.run_monthly(cfg_for(tmp_path / 'c', champion_dir=str(world['cdir']), report_only=True, brain=True, brain_month='2026-12', stability_windows=0, batch2=False),
                       loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert 'BRAIN: NOT RUN - the templates pin' in r2['digest'] and 'brain' not in [g['stage'] for g in r2['g5']]
