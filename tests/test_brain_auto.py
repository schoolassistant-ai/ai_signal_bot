"""Research brain v1.1: F-FILTER, the loss autopsy, winners / bucket history and MONTHLY_BRAIN_AUTO (day 4 + day-5 dead-man). Synthetic data, no network."""
import csv
import io
import json
import os

import zipfile
import numpy as np
import pytest

import brain as BR
import futures_data as FD
import monthly_job as M
import s1rm1_research as S1
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

DAY = 86400


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


class StoreS3(FakeS3):
    """FakeS3 that also keeps the objects (get / head)."""
    def __init__(self, fail_on=None):
        super().__init__(fail_on)
        self.store = {}

    def put(self, key, data):
        h = super().put(key, data)
        self.store[key] = bytes(data)
        return h

    def get(self, key):
        return self.store.get(key)


def _world(n=600, feats=('btc_ret24', 'hour', 'dow')):
    """Two coins x n hours; X columns = feats; rowmat maps (coin, hour) -> row."""
    rng = np.random.default_rng(1)
    rows = 2 * n
    X = np.zeros((rows, len(feats)), np.float32)
    cid = np.repeat([0, 1], n)
    h = np.tile(np.arange(n), 2)
    X[:, 0] = rng.normal(size=rows)
    X[:, 1] = h % 24
    X[:, 2] = (h // 24) % 7
    rowmat = np.full((2, n), -1, np.int64)
    rowmat[cid, h] = np.arange(rows)
    return dict(X=X, feats=list(feats)), dict(rowmat=rowmat)


# ------------------------------------------------------------------------------------------------ F-FILTER rules
def test_filter_rules_match_the_bot_clauses_and_cuts_use_only_earlier_folds():
    v = np.array([-2.0, 0.0, 2.0, np.nan])
    side = np.array([1, 1, -1, 1])
    top = dict(feature='btc_ret24', level='top', side='both')
    assert BR.filter_match(v, side, top, (-1.0, 1.0)).tolist() == [False, False, True, False]                 # NaN never matches
    assert BR.filter_match(v, side, dict(top, side='L'), (-1.0, 1.0)).tolist() == [False, False, False, False]
    assert BR.filter_match(v, side, dict(top, level='bottom', side='L'), (-1.0, 1.0)).tolist() == [True, False, False, False]
    hr = np.array([5.0, 6.0, 11.0, 12.0])
    assert BR.filter_match(hr, side, dict(feature='hour', level=1, side='both'), None).tolist() == [False, True, True, False]
    assert BR.filter_match(np.array([4.0, 5.0, 6.0, 0.0]), side, dict(feature='dow', level='weekend', side='both'), None).tolist() == [False, True, True, False]
    assert BR.filter_clauses(dict(top, side='S'), (-1.0, 1.0)) == [dict(f='btc_ret24', op='>=', v=1.0), dict(f='side', op='==', v=-1)]
    assert BR.filter_clauses(dict(feature='hour', level=2, side='both'), None) == [dict(f='hour', op='>=', v=12), dict(f='hour', op='<=', v=17)]
    D, ctx = _world()
    n = 600
    sA = dict(cid=np.repeat([0, 1], n), h=np.tile(np.arange(n), 2), side=np.ones(2 * n, int), fok=np.ones(2 * n, bool))
    folds = [(0, 300), (300, 450), (450, 600)]
    old = BR.MIN_FILTER_FIT
    try:
        BR.MIN_FILTER_FIT = 300
        drop, unf = BR.filter_drop(D, ctx, sA, folds, top)
        assert unf == 600 and not drop[sA['h'] < 300].any()                                     # fold 0: no earlier candidates -> unfiltered
        v_all = BR.feature_values(D, ctx, 'btc_ret24', sA['cid'], sA['h'])
        cut1 = BR.tercile_cuts(v_all[sA['h'] < 300])[1]                                          # fold 1's cut = the candidates BEFORE hour 300 only
        f1 = (sA['h'] >= 300) & (sA['h'] < 450)
        assert np.array_equal(drop[f1], v_all[f1] >= cut1)
        D['X'][ctx['rowmat'][0, 500], 0] = 99.0                                                  # a later value never moves an earlier fold's cut
        assert np.array_equal(BR.filter_drop(D, ctx, sA, folds, top)[0][f1], drop[f1])
    finally:
        BR.MIN_FILTER_FIT = old


def test_split_puts_the_autopsy_on_the_first_two_half_years_only():
    import calendar
    g0 = calendar.timegm((2023, 1, 1, 0, 0, 0)) * 1000
    halves = ['2023H1', '2023H2', '2024H1', '2024H2', '2025H1']
    sp, hc = BR.split_of(halves, [(0, 100), (100, 21000)], g0)
    assert hc == ['2024H1', '2024H2', '2025H1'] and sp == (calendar.timegm((2024, 1, 1, 0, 0, 0)) * 1000 - g0) // 3_600_000


def test_autopsy_flags_a_losing_cluster_in_the_scan_segment_and_counts_every_cluster():
    D, ctx = _world()
    n = 600
    rng = np.random.default_rng(3)
    h = np.sort(rng.choice(np.arange(n), 400, replace=False))
    cid = rng.integers(0, 2, 400)
    side = np.where(rng.random(400) < 0.5, 1, -1)
    v = BR.feature_values(D, ctx, 'btc_ret24', cid, h)
    R = rng.normal(0.05, 0.3, 400)
    bad = v >= np.quantile(v[h < 300], 2 / 3)
    R[bad & (h < 300)] -= 1.0                                                                    # a losing cluster in the scan segment
    R[(v <= np.quantile(v, 1 / 3)) & (h >= 300)] -= 5.0                                           # a loss AFTER the split is never seen
    c0 = dict(T=dict(h=h, side=side, cid=cid), R_b=R)
    old = BR.AUTOPSY_MIN_N
    try:
        BR.AUTOPSY_MIN_N = 10
        aut = BR.autopsy(c0, D, ctx, 300, live=[dict(source='live', symbol='X', side=1, entry_ms=3 * 3600 * 1000, R=-1.0)])
    finally:
        BR.AUTOPSY_MIN_N = old
    assert aut['tested'] == (2 * 3) + (4 * 3) + 3 and aut['n_scan'] == int((h < 300).sum())
    got = [x['params'] for x in aut['flagged']]
    assert dict(feature='btc_ret24', level='top', side='both') in got
    assert dict(feature='btc_ret24', level='bottom', side='both') not in got
    assert aut['ideas'][0]['family'] == 'F-FILTER' and 'clusters scanned' in aut['ideas'][0]['evidence']
    assert BR.live_cluster([dict(side=1, entry_ms=3 * 3600 * 1000, R=-1.0)], dict(feature='hour', level=0, side='L')) == dict(n=1, mean_R=-1.0)
    rows = BR.parse_closed_trades(b'source,symbol,side,entry_ms,exit_ms,R,exit_reason\nlive,BTCUSDT,L,1000,2000,-0.5,sl\nshadow:x,ETHUSDT,S,bad,2,1,tp\n')
    assert rows == [dict(source='live', symbol='BTCUSDT', side=1, entry_ms=1000, R=-0.5)]


def _tpl(tmp_path, filt_frozen=True):
    d = tmp_path / 'tpl'
    d.mkdir(exist_ok=True)
    for f in ('F-SIZE', 'F-FILTER'):
        src = open(os.path.join(BR.TEMPLATES, f + '.md'), encoding='utf-8').read()
        if f == 'F-FILTER':
            assert BR.FROZEN_MARK + ' 2026-12-08' in src                                         # frozen by Ahmed's OK 2026-12-08
            if not filt_frozen:
                src = src.replace(BR.FROZEN_MARK, 'TEMPLATE STATUS: DRAFT')
        (d / (f + '.md')).write_text(src, encoding='utf-8')
    return str(d)


def test_proposer_puts_autopsy_ideas_first_blocks_unfrozen_templates_and_filter_neighbours(tmp_path):
    st = [dict(id='RM1', status='DONE', verdict='NO EVIDENCE'), dict(id='I-001', status='DONE', verdict='NO EVIDENCE')]
    ex = [dict(family='F-FILTER', params=dict(feature='btc_ret24', level='top', side='both'), evidence='e1'),
          dict(family='F-FILTER', params=dict(feature='hour', level=1, side='L'), evidence='e2')]
    ideas, rej = BR.propose([], st, 6, extra=ex, templates_dir=_tpl(tmp_path, filt_frozen=False))
    assert all(x['family'] == 'F-SIZE' for x in ideas) and sum('template not frozen' in r['reason'] for r in rej) == 2
    ideas, rej = BR.propose([], st, 6, extra=ex, templates_dir=_tpl(tmp_path))
    assert [x['family'] for x in ideas[:2]] == ['F-FILTER', 'F-FILTER'] and ideas[0]['evidence'] == 'e1' and len(ideas) == 6
    failed = [dict(id='A-2026-12-01', family='F-FILTER', parameters='brain ' + json.dumps(dict(feature='btc_ret24', level='top', side='L'), sort_keys=True),
                   status='DONE', search_window_result='RR - / IMP NO EVIDENCE')]
    ideas, rej = BR.propose(failed, st, 6, extra=ex + [dict(family='F-FILTER', params=dict(feature='btc_ret24', level='bottom', side='L'))], templates_dir=_tpl(tmp_path))
    got = [x['params'] for x in ideas if x['family'] == 'F-FILTER']
    assert dict(feature='btc_ret24', level='top', side='both') not in got                     # one step (side) from the failed filter
    assert dict(feature='btc_ret24', level='bottom', side='L') in got                          # the opposite tail is another hypothesis
    m = BR.freeze(ideas[:1], '2027-01', '2027-01-04', ledger_path=str(tmp_path / 'l.csv'), months_dir=str(tmp_path / 'm'), templates_dir=_tpl(tmp_path), rel_fmt='bucket x/{month}/{id}.md')
    text = open(tmp_path / 'm' / '2027-01' / 'A-2027-01-01.md', encoding='utf-8').read()
    assert m['ideas'][0]['prereg'] == 'bucket x/2027-01/A-2027-01-01.md' and 'skip LONG signals' in text and '{{' not in text


def test_winners_result_rows_and_bucket_history():
    ideas = [dict(id='A-1', family='F-FILTER', params=dict(feature='hour', level=0, side='both'), sha256='a' * 64, prereg='p1', source='autopsy'),
             dict(id='A-2', family='F-SIZE', params=dict(confidence=1, concentration=0, regime=0, drawdown=0), sha256='b' * 64, prereg='p2'),
             dict(id='A-3', family='F-SIZE', params=dict(confidence=0, concentration=0, regime=1, drawdown=0), sha256='c' * 64, prereg='p3')]
    res = dict(month='2027-01', verdicts={'A-1': dict(RR='-', IMP='PASS'), 'A-2': dict(RR='PASS', IMP='NO EVIDENCE'), 'A-3': dict(RR='NO EVIDENCE', IMP='NO EVIDENCE')},
               holm_p={'A-1 IMP base': 0.01, 'A-1 IMP stress': 0.02}, filter_rules={'A-1': BR.filter_clauses(ideas[0]['params'], None)},
               status={'A-1': 'completed', 'A-2': 'completed', 'A-3': 'not_completed (idea time guard)'})
    w = BR.winners(res, ideas)
    assert w['kind'] == 'brain-winners' and [x['id'] for x in w['winners']] == ['W-2027-01-01'] and [x['idea'] for x in w['not_shadowable']] == ['A-2']
    f = w['winners'][0]
    assert f['kind'] == 'brain-winner' and f['idea'] == 'A-1' and f['month'] == '2027-01' and f['rule'] == dict(kind='filter', when=[dict(f='hour', op='>=', v=0), dict(f='hour', op='<=', v=5)])
    assert BR.winner_file_ok(f)[0] and 'not shadowable' in w['not_shadowable'][0]['note']
    bad = [dict(f, rule=dict(f['rule'], skip=True)), dict(f, rule=dict(kind='filter', when=[dict(f='atrp', op='==', v=1)])),
           dict(f, rule=dict(kind='filter', when=[dict(f='side', op='==', v=1.0)])), dict(f, rule=dict(kind='filter', when=[dict(f='x', op='>', v=1)] * 5)),
           dict(f, rule=dict(kind='size', rules=[dict(when=[dict(f='hour', op='>', v=1)], mult=1.5)])), dict(f, kind='brain-winners')]
    assert not any(BR.winner_file_ok(x)[0] for x in bad)                                         # every rule the bot rejects is never written
    assert BR.winner_file_ok(dict(f, rule=dict(kind='size', rules=[dict(when=[dict(f='side', op='==', v=-1)], mult=0.8)])))[0]
    fr = BR.filter_clauses(dict(feature='btc_ret24', level='top', side='L'), (-1.0, 0.1234567891234))
    assert BR.winner_file_ok(dict(f, rule=dict(kind='filter', when=fr)))[0] and fr[0]['v'] == 0.1234567891234 and json.loads(json.dumps(fr))[0]['v'] == fr[0]['v']   # unrounded, exact
    for nm in ('prob', 'edge', 'pL', 'close'):
        assert not BR.winner_file_ok(dict(f, rule=dict(kind='filter', when=[dict(f=nm, op='>', v=0.5)])))[0]          # A48: only model feature names or side
    assert not BR.winner_file_ok(dict(f, rule=dict(kind='filter', when=fr)), feats=['atrp'])[0] and BR.winner_file_ok(dict(f, rule=dict(kind='filter', when=fr)), feats=['btc_ret24'])[0]
    assert 'REMOVAL-ONLY' in f['shadow_note']
    assert BR.winners(dict(res, verdicts={}), ideas) is None
    rows = BR.result_rows(ideas, res, '2027-01-20')
    assert [r['status'] for r in rows] == ['DONE', 'DONE', 'NOT COMPLETED'] and rows[2]['search_window_result'] == 'NOT COMPLETED'
    hist = BR.history(rows, [])
    assert [(x[3], x[2]) for x in hist] == [('A-1', False), ('A-2', False), ('A-3', True)]   # a failed / not completed idea blocks its neighbours next month
    store = {'research/brain/index.json': json.dumps(dict(months=['2027-01'])).encode(), 'research/brain/2027-01/ledger_rows.csv': BR.rows_csv(rows).encode()}
    got, months = BR.bucket_history(store.get, 'research/brain/')
    assert months == ['2027-01'] and [r['id'] for r in got] == ['A-1', 'A-2', 'A-3']
    assert BR.bucket_history({}.get, 'research/brain/') == ([], [])


# ------------------------------------------------------------------------------------------------ schedule / alerts
def test_brain_schedule_cfg_main_and_dead_man(tmp_path):
    import calendar
    import time as _t
    t4 = calendar.timegm((2027, 1, 4, 3, 20, 0))
    assert _t.strftime('%Y-%m-%d %H:%M', _t.gmtime(t4)) == '2027-01-04 03:20'
    wd = str(tmp_path)
    assert M.brain_schedule(wd, env={}, now=t4) == (False, 'MONTHLY_BRAIN_AUTO is not true')
    on = {'MONTHLY_BRAIN_AUTO': 'true'}
    assert M.brain_schedule(wd, env=on, now=t4)[0] is True
    assert M.brain_schedule(wd, env=on, now=t4 - DAY)[0] is False                              # day 3 = the normal job's dead-man day
    assert M.brain_schedule(wd, env=dict(on, MONTHLY_FORCE_RUN='true'), now=t4)[0] is False   # a forced run is the normal path
    assert M.brain_schedule(wd, env=dict(on, MONTHLY_BRAIN_AUTO_NOW='true'), now=t4 - 9 * DAY)[0] is True
    c = M.brain_cfg(cfg_for(tmp_path, publish=True, pseries=True, batch2=True), env={}, now=t4)
    assert c['report_only'] and not c['publish'] and c['pit_universe'] and c['pit_exclude'] and c['end_ms'] == BR.month_end_ms('2027-01') and c['stability_windows'] == S1.N_WINDOWS
    assert not c['pseries'] and not c['batch2'] and c['brain_auto'] and c['brain_month'] == '2027-01' and c['max_rss_mb'] == 5300
    sent = []
    assert M.brain_main(cfg_for(tmp_path), sent.append, now=t4, run=lambda c, **k: dict(status='report_only', digest='BRAIN: STOPPED - x', batch2={'brain': None})) == 1
    assert 'BRAIN 2027-01 FAILED' in sent[-1] and 'BRAIN: STOPPED - x' in sent[-1]
    assert M.brain_main(cfg_for(tmp_path), sent.append, now=t4, run=lambda c, **k: (_ for _ in ()).throw(MemoryError('rss'))) == 1 and 'MemoryError' in sent[-1]
    t5 = t4 + DAY
    assert 'BRAIN DEAD-MAN' in M.brain_deadman(wd, env=on, now=t5) and M.brain_deadman(wd, env=on, now=t5) is None    # once per month
    assert M.brain_main(cfg_for(tmp_path), sent.append, now=t4, run=lambda c, **k: dict(status='report_only', batch2={'brain': dict(upload_ok=True)})) == 0
    assert json.load(open(os.path.join(wd, M.BRAIN_MARKER)))['month'] == '2027-01' and M.brain_schedule(wd, env=on, now=t4)[0] is False
    assert M.brain_schedule(wd, env=dict(on, MONTHLY_BRAIN_AUTO_NOW='true'), now=t4)[0] is False     # a forgotten by-hand switch does not rerun a completed month
    assert M.brain_deadman(str(tmp_path / 'x'), env={}, now=t5) is None


def test_trainer_healthchecks_ping_and_the_dead_man_test(tmp_path):
    seen = []

    class R:
        status_code = 200
    get = lambda u: seen.append(u) or R()                                                       # noqa: E731
    assert M.hc_ping('/start', env={}, get=get) == 'off' and not seen                          # unset = no ping at all
    env = {M.HC_VAR: 'https://hc.example/abc/'}
    assert M.hc_ping('/start', env=env, get=get) == 'ok' and seen[-1] == 'https://hc.example/abc/start'
    assert M.hc_ping('', env=env, get=get) == 'ok' and seen[-1] == 'https://hc.example/abc'
    assert M.hc_ping('/fail', env=env, get=lambda u: (_ for _ in ()).throw(OSError('down'))) == 'failed'
    assert M.HC_VAR not in __import__('train_futures').FORBIDDEN_ENV and 'HEALTHCHECK_URL' in __import__('train_futures').FORBIDDEN_ENV
    sent, pings = [], []
    assert M.deadman_test(sent.append, env={}) is False and not sent
    assert M.deadman_test(sent.append, env={'MONTHLY_DEADMAN_TEST': 'true'}, ping=lambda s, env=None: pings.append(s) or 'ok') is True
    assert sent[0].startswith('TEST - monthly retrain DEAD-MAN page') and 'REMOVE the variable MONTHLY_DEADMAN_TEST' in sent[0] and pings == ['/fail']
    assert 'hc.example' not in sent[0] and not os.listdir(tmp_path)                             # no URL in the text, nothing written


def test_closed_trades_reader_never_needs_the_variables(tmp_path):
    rows, txt = M._closed_trades({}, env={})
    assert rows is None and 'not set' in txt
    rows, txt = M._closed_trades({'closed_trades_get': lambda k: None})
    assert rows is None and 'not found' in txt
    rows, txt = M._closed_trades({'closed_trades_get': lambda k: b'source,symbol,side,entry_ms,exit_ms,R,exit_reason\nlive,A,L,1,2,0.5,tp\n'})
    assert len(rows) == 1 and '1 rows' in txt
    rows, txt = M._closed_trades({'closed_trades_get': lambda k: b'x' * (M.CLOSED_TRADES_MAX + 1)})
    assert rows is None and 'cap' in txt
    assert M._bucket_from_env({}) is None


# ------------------------------------------------------------------------------------------------ the auto month end to end
def test_the_auto_month_freezes_to_the_bucket_before_running_and_a_retry_reuses_it(world, tmp_path, monkeypatch):
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    import rmodel_research as RM
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    monkeypatch.setattr(BR, 'AUTOPSY_MIN_N', 1)
    monkeypatch.setattr(BR, 'AUTOPSY_T', 1e9)                      # flag every cluster: the filter runner must run end to end on the tiny world
    monkeypatch.setattr(BR, 'MIN_FILTER_FIT', 5)
    monkeypatch.setattr(BR, 'MAX_IDEAS', 3)
    led = tmp_path / 'ledger.csv'
    led.write_text(','.join(BR.LEDGER_COLS) + '\n', encoding='utf-8')
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, brain=True, brain_auto=True, brain_month='2027-01', brain_ledger=str(led),
                  brain_studies=str(tmp_path / 'none.csv'), brain_templates=_tpl(tmp_path), brain_test_unpinned=True, pseries_fut_source=src, batch2=False,
                  stability_windows=2, stop_slip_r=0.03, closed_trades_get=lambda k: None)
    s3 = StoreS3()
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=s3, notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'BRAIN FROZEN 2027-01' in d, '\n'.join(x[:1500] for x in d.splitlines() if 'BRAIN' in x)
    keys = [k for k, _ in s3.puts]
    first_result = min(i for i, k in enumerate(keys) if not k.startswith('research/brain/2027-01/frozen/'))
    assert keys[first_result - 1] == 'research/brain/2027-01/frozen/month.json'                 # the whole frozen record is in the bucket before any result
    assert 'BRAIN CUMULATIVE LOOKS' in d and 'sealed forward holdout' in d
    for s in ('BRAIN LOSS AUTOPSY', 'clusters scanned', 'BRAIN 2027-01: 3 idea(s) verified', 'F-FILTER confirmation segment', 'BRAIN VERDICTS', 'BRAIN WINNERS'):
        assert s in d, (s, d[d.index('BRAIN AUTO'):][:6000])
    assert r['batch2']['brain']['upload_ok'] is True and keys[-1] == 'research/brain/index.json' and keys[-2] == 'research/brain/latest.json'
    assert not any(k.startswith('spot/') for k in keys)
    summ = json.loads(s3.store['research/brain/2027-01/summary.json'])
    assert summ['autopsy']['tested'] > 0 and [x['family'] for x in summ['ideas']].count('F-FILTER') >= 1
    lr = list(csv.DictReader(io.StringIO(s3.store['research/brain/2027-01/ledger_rows.csv'].decode())))
    assert len(lr) == 3 and all(x['status'] in ('DONE', 'NOT COMPLETED') for x in lr)
    assert all('cumulative looks' in x['note'] for x in lr) and json.loads(s3.store['research/brain/2027-01/summary.json'])['cumulative_looks']['ideas'] == 3
    r2 = M.run_monthly(dict(cfg, workdir=str(tmp_path / 'b')), loader=loader_for(raw), s3=s3, notify=lambda t: None, log=lambda *a: None)
    assert 'already has results in the bucket' in r2['digest']                                  # a month runs once
    del s3.store['research/brain/2027-01/summary.json']                                         # a crash after the freeze: the retry reuses the frozen month
    n_frozen = sum(1 for k, _ in s3.puts if '/frozen/' in k)
    r3 = M.run_monthly(dict(cfg, workdir=str(tmp_path / 'c')), loader=loader_for(raw), s3=s3, notify=lambda t: None, log=lambda *a: None)
    assert 'reused unchanged, nothing re-proposed' in r3['digest'] and sum(1 for k, _ in s3.puts if '/frozen/' in k) == n_frozen
    assert r3['batch2']['brain']['upload_ok'] is True


def test_entry_checks_reentry_shock_turn_alignment_on_a_known_book():
    n_h = 24 * 400
    t = np.arange(n_h, dtype=np.float64)
    bc = 100.0 + 0.01 * t                                                                       # BTC slowly UP: above its daily EMAs, weekly return > 0
    bc[24 * 300 + 10] = bc[24 * 300 + 9] + 5.0                                                  # one shock hour (+5 vs ATR 1)
    ctx = dict(btc_c=bc, btc_atr=np.ones(n_h))
    # 4 trades on coin 3 short + 2 longs elsewhere: trade 0 stops out (stress R < base R), trade 1 re-enters 2 h after its exit, trade 2 re-enters 30 h after trade 1's exit (no stop)
    h = np.array([24 * 250, 24 * 250 + 12, 24 * 260, 24 * 300 + 10, 24 * 310, 24 * 320], np.int64)
    hold = np.array([10, 5, 5, 5, 5, 5], np.int64)
    side = np.array([-1, -1, -1, 1, 1, -1], np.int64)
    cid = np.array([3, 3, 3, 1, 2, 4], np.int64)
    Rb = np.array([-1.0, -0.5, 0.4, 0.2, 0.6, -0.3])
    Rs = Rb - np.array([0.03, 0, 0, 0, 0, 0])
    sig = dict(h=h, cid=cid, side=side)
    c0 = dict(books=dict(base=dict(sig=sig, sim=dict(R=Rb, hold=hold), tk=np.arange(6)), stress=dict(sig=sig, sim=dict(R=Rs, hold=hold), tk=np.arange(6))))
    L, cells = BR.entry_checks(c0, ctx, split_h=n_h, scan_months=13.0)
    c = {x['cell']: x for x in cells}
    assert c['re-entry within 6 h']['n'] == 1 and c['re-entry within 6 h']['mean'] == -0.5            # only trade 1 (2 h after the stop at hour 24*250+10)
    assert c['re-entry within 48 h']['n'] == 1                                                        # trade 2 follows a NON-stop exit: not a re-entry after SL
    assert c['|BTC 1 h move| > 3 ATR, longs']['n'] == 1 and c['|BTC 1 h move| > 3 ATR, shorts']['n'] == 0
    al = c['EMA200d only: ALIGNED']
    assert al['n'] == 2 and c['EMA200d only: COUNTER-trend']['n'] == 4                                  # BTC up all along: the 2 longs are aligned, the 4 shorts counter
    assert 'ENTRY CHECKS' in L[0] and any('CLEARLY WORSE' not in x for x in L)
    L2, cells2 = BR.entry_checks(c0, ctx, split_h=24 * 255, scan_months=1.0)                           # the scan segment cut: only the first 2 trades are read
    assert {x['cell']: x for x in cells2}['re-entry within 6 h']['n'] == 1 and 'entries before hour 6120: 2 trades' in L2[0]
    cols = BR.btc_entry_columns(ctx, np.array([24 * 300 + 9]))
    assert np.isfinite(cols['ema200d'][0]) and cols['ema200d'][0] < bc[24 * 299 + 23] + 1e-9           # completed days only: the EMA never uses the signal day


def test_entry_checks_switch_is_off_by_default_pinned_and_off_in_the_brain_month(tmp_path):
    assert M.make_cfg(env={}, workdir=str(tmp_path))['entry_checks'] is False
    assert M.make_cfg(env={'MONTHLY_ENTRY_CHECKS': 'true'}, workdir=str(tmp_path))['entry_checks'] is True
    cfg = M.make_cfg(env={'MONTHLY_ENTRY_CHECKS': 'true'}, workdir=str(tmp_path))
    assert M.brain_cfg(cfg, env={})['entry_checks'] is False                                      # the auto month never runs a look
    assert M._entry_checks(None, None, 0, [(0, 1)], dict(cfg, pit_universe=False), 0.0, None, print).startswith('ENTRY CHECKS: NOT RUN')


def test_batch2_is_off_by_default_and_only_an_explicit_true_runs_it(tmp_path):
    for env, want in (({}, False), ({'MONTHLY_BATCH2': ''}, False), ({'MONTHLY_BATCH2': 'false'}, False), ({'MONTHLY_BATCH2': 'banana'}, False),
                      ({'MONTHLY_BATCH2': 'true'}, True), ({'MONTHLY_BATCH2': 'TRUE'}, True)):
        assert M.make_cfg(env=env, workdir=str(tmp_path))['batch2'] is want, env


# ------------------------------------------------------------------------------------------------ F-COOLDOWN (v1.2)
def _rand_book(n=300, seed=1):
    r = np.random.RandomState(seed)
    return dict(h=r.randint(0, 400, n).astype(np.int64), cid=r.randint(0, 12, n).astype(np.int64), hold=r.randint(1, 49, n).astype(np.int64),
                score=r.rand(n), side=r.choice([-1, 1], n).astype(np.int64), sl=r.rand(n) < 0.5)


def test_cooldown_portfolio_equals_the_plain_portfolio_when_it_never_fires_and_skips_only_after_a_stop():
    import exit_research as XR
    b = _rand_book()
    tk, sk = BR.portfolio_cooldown(b['h'], b['cid'], b['hold'], b['score'], b['side'], b['sl'], -1, cap=5)
    assert np.array_equal(tk, XR.portfolio(b['h'], b['cid'], b['hold'], b['score'], b['side'], cap=5)) and not sk.any()
    tk24, sk24 = BR.portfolio_cooldown(b['h'], b['cid'], b['hold'], b['score'], b['side'], b['sl'], 24, cap=5)
    assert sk24.any() and not (tk24 & sk24).any()                                                # a skipped signal is never taken
    none_sl = np.zeros(len(b['h']), bool)
    tk0, sk0 = BR.portfolio_cooldown(b['h'], b['cid'], b['hold'], b['score'], b['side'], none_sl, 24, cap=5)
    assert np.array_equal(tk0, tk) and not sk0.any()                                             # no stop-loss exit anywhere -> the cooldown never fires


def test_cooldown_portfolio_hand_cases():
    # signals: coin 1 long enters h=0, holds 10, STOPS (exit hour 10); then: coin 1 long at 20 (gap 10 <= 24: skipped), coin 1 SHORT at 15 (other side: taken),
    # coin 1 long at 50 (gap 40 > 24: taken), coin 3 long h=0 hold 10 NOT a stop, coin 3 long at 20 (previous exit was not a stop: taken)
    h = np.array([0, 20, 15, 50, 0, 20])
    cid = np.array([1, 1, 1, 1, 3, 3])
    side = np.array([1, 1, -1, 1, 1, 1])
    hold = np.array([10, 5, 3, 5, 10, 5])
    sl = np.array([True, False, False, False, False, False])
    score = np.array([0.5, 0.9, 0.5, 0.5, 0.4, 0.6])
    tk, sk = BR.portfolio_cooldown(h, cid, hold, score, side, sl, 24, cap=5)
    assert tk.tolist() == [True, False, True, True, True, True] and sk.tolist() == [False, True, False, False, False, False]
    tkL, skL = BR.portfolio_cooldown(h, cid, hold, score, side, sl, 24, cap=5, sides={-1})        # rule on shorts only: the long re-entry is allowed
    assert tkL.tolist() == [True, True, True, True, True, True] and not skL.any()
    # a freed slot is refilled: cap 1, same hour, the high-score signal is on the cooled-down coin, the low-score one on another coin -> the low one is taken
    h2, cid2, side2, hold2 = np.array([0, 20, 20]), np.array([1, 1, 4]), np.array([1, 1, 1]), np.array([10, 5, 5])
    tk2, sk2 = BR.portfolio_cooldown(h2, cid2, hold2, np.array([0.5, 0.9, 0.1]), side2, np.array([True, False, False]), 24, cap=1)
    assert tk2.tolist() == [True, False, True] and sk2.tolist() == [False, True, False]


def test_cooldown_portfolio_is_causal_the_later_signals_never_change_an_earlier_decision():
    b = _rand_book(400, seed=2)
    tk, sk = BR.portfolio_cooldown(b['h'], b['cid'], b['hold'], b['score'], b['side'], b['sl'], 24, cap=5)
    for H in (60, 150, 300):
        m = b['h'] <= H
        tkH, skH = BR.portfolio_cooldown(b['h'][m], b['cid'][m], b['hold'][m], b['score'][m], b['side'][m], b['sl'][m], 24, cap=5)
        assert np.array_equal(tkH, tk[m]) and np.array_equal(skH, sk[m])                          # truncating the future changes nothing up to H
    sl2 = b['sl'].copy()
    late = b['h'] + b['hold'] > 200                                                              # flip the stop flag of trades that exit after hour 200
    sl2[late] = ~sl2[late]
    tk2, _ = BR.portfolio_cooldown(b['h'], b['cid'], b['hold'], b['score'], b['side'], sl2, 24, cap=5)
    m = b['h'] <= 199
    assert np.array_equal(tk2[m], tk[m])                                                         # an exit after hour 200 never decides a signal before it


def _synthetic_window(seed=3, n=240):
    import pseries_research as PS
    r = np.random.RandomState(seed)
    h = np.sort(r.randint(0, 600, n)).astype(np.int64)
    sig = dict(h=h, cid=r.randint(0, 10, n).astype(np.int64), side=r.choice([-1, 1], n).astype(np.int64), score=r.rand(n), score_abs=r.rand(n), fok=np.ones(n, bool))
    Rb = r.randn(n) * 0.8
    stop = Rb < -0.7
    mB = dict(R=Rb, hold=r.randint(1, 49, n).astype(np.int64), path=[[0.0]] * n)
    mS = dict(R=np.where(stop, Rb - 0.03, Rb), hold=mB['hold'].copy(), path=[[0.0]] * n)
    books = {a: PS.variant(sig, m, mask=sig['fok'], score=sig['score_abs']) for a, m in (('base', mB), ('stress', mS))}
    return dict(sims=dict(base=(sig, mB), stress=(dict(sig), mS)), books=books, fk=None), stop


def test_cooldown_arms_reuse_the_filter_pipeline_and_equal_the_control_when_no_stop_fires():
    c, stop = _synthetic_window()
    it = dict(id='A-2026-12-01', family='F-COOLDOWN', params=dict(cooldown_h=24, side='both'))
    out = BR.filter_window(c, [it], None, None, 300, keep_books=True)[it['id']]
    assert stop.any() and out['removed'] > 0 and set(out['diff']) == {'base', 'stress'} and out['arm']['base']['tk'].tolist() == out['arm']['stress']['tk'].tolist()
    assert out['diff']['base'] is not None and out['frozen_cuts'] is None
    c2, _ = _synthetic_window()
    c2['sims']['stress'][1]['R'][:] = c2['sims']['base'][1]['R']                                   # no stop slippage anywhere = no stop flagged
    out2 = BR.filter_window(c2, [it], None, None, 300, keep_books=True)[it['id']]
    assert out2['removed'] == 0 and out2['diff']['base'] == 0.0                                    # the arm IS the control


def test_cooldown_family_text_distance_label_and_the_frozen_template_gate(tmp_path):
    prm = dict(cooldown_h=24, side='both')
    assert BR.FAMILIES['F-COOLDOWN']['status'] == 'ACTIVE' and BR.FAMILIES['F-COOLDOWN']['tests'] == ('IMP',)
    assert 'within 24 h' in BR.filter_text(prm) and 'SAME coin and side' in BR.filter_text(prm)
    assert BR.idea_label(dict(family='F-COOLDOWN', params=prm)) == 'cooldown 24 h after SL, both'
    assert BR.grid_distance('F-COOLDOWN', prm, dict(prm, cooldown_h=48)) == 1 and BR.grid_distance('F-COOLDOWN', prm, dict(prm, side='L')) == 1 and BR.grid_distance('F-COOLDOWN', prm, prm) == 0
    src = open(os.path.join(BR.TEMPLATES, 'F-COOLDOWN.md'), encoding='utf-8').read()
    idea = dict(id='A-2026-12-01', family='F-COOLDOWN', params=prm, evidence='test evidence')
    if BR.FROZEN_MARK not in src:                                                                 # the repo template waits for Ahmed's OK
        with pytest.raises(BR.BrainStop):
            BR.render(src, idea, '2026-12', 1, 1)
        src = src.replace('TEMPLATE STATUS: DRAFT', BR.FROZEN_MARK + ' (test copy)')
    text = BR.render(src, idea, '2026-12', 1, 1)
    assert 'within 24 h' in text and 'test evidence' in text and '{{' not in text and 'only declines NEW entries' in text


def test_cooldown_winner_is_listed_as_not_shadowable_until_a_research_pass():
    it = dict(id='A-2026-12-01', family='F-COOLDOWN', params=dict(cooldown_h=24, side='both'), sha256='x' * 64)
    res = dict(month='2026-12', verdicts={it['id']: dict(RR='-', IMP='PASS')}, holm_p={}, filter_rules={})
    w = BR.winners(res, [it])
    assert w['winners'] == [] and w['not_shadowable'][0]['family'] == 'F-COOLDOWN' and 'not shadowable' in w['not_shadowable'][0]['note']


# ---------------------------------------------------------------------------------------------------------------- QA fixes 2026-12-09 (Lane B, Ahmed approved)
def test_month_end_ms_2026_12_keeps_the_gate0_pin_and_later_months_end_at_their_own_start():
    import calendar
    assert BR.month_end_ms('2026-12') == 1796169600000 == S1.PINNED_END_MS and BR.month_end_ms('2026-11') == 1796169600000
    assert BR.month_end_ms('2027-01') == calendar.timegm((2027, 1, 1, 0, 0, 0)) * 1000 and BR.month_end_ms('2027-02') == calendar.timegm((2027, 2, 1, 0, 0, 0)) * 1000
    assert BR.month_end_ms('2028-12') == calendar.timegm((2028, 12, 1, 0, 0, 0)) * 1000
    for bad in ('', '2027-1', 'x', None):
        with pytest.raises(BR.BrainStop):
            BR.month_end_ms(bad)


def test_templates_render_the_month_end_and_the_frozen_2026_12_prereg_text_is_unchanged():
    for f in ('F-SIZE', 'F-FILTER', 'F-COOLDOWN'):
        t = open(os.path.join(BR.TEMPLATES, f + '.md'), encoding='utf-8').read()
        assert 'MONTHLY_END_MS={{end_ms}}' in t and '1796169600000' in t.splitlines()[2] and BR.FROZEN_MARK in t      # v2 note names the old pin; the marker line is kept
    idea = dict(family='F-SIZE', params=dict(confidence=1, concentration=0, regime=0, drawdown=0), source='t', evidence='e')
    tdir = os.path.join(BR.TEMPLATES)
    t = open(os.path.join(tdir, 'F-SIZE.md'), encoding='utf-8').read()
    assert 'MONTHLY_END_MS=1796169600000,' in BR.render(t, dict(idea, id='A-2026-12-09'), '2026-12', 1)
    assert f'MONTHLY_END_MS={BR.month_end_ms("2027-01")},' in BR.render(t, dict(idea, id='A-2027-01-01'), '2027-01', 1)
    repo = open(os.path.join(BR.MONTHS, '2026-12', 'A-2026-12-01.md'), encoding='utf-8', newline='').read()
    assert 'MONTHLY_END_MS=1796169600000' in repo                                                                       # the frozen text is not touched


def test_freeze_numbers_after_the_highest_existing_id_of_the_month(tmp_path):
    led = tmp_path / 'ledger.csv'
    with open(led, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=BR.LEDGER_COLS, lineterminator='\n')
        w.writeheader()
        w.writerow(dict(id='A-2026-12-01', family='F-COOLDOWN', parameters='x', date='2026-12-09', status='FROZEN', note='n'))
        w.writerow(dict(id='A-2027-01-07', family='F-SIZE', parameters='x', date='2027-01-04', status='DONE', note='n'))
    idea = dict(family='F-SIZE', params=dict(confidence=1, concentration=0, regime=0, drawdown=0), source='t', evidence='e')
    man = BR.freeze([idea, dict(idea, params=dict(confidence=0, concentration=1, regime=0, drawdown=0))], '2026-12', '2026-12-11', ledger_path=str(led), months_dir=str(tmp_path / 'm'))
    assert [x['id'] for x in man['ideas']] == ['A-2026-12-02', 'A-2026-12-03']                                           # never a second A-2026-12-01
    ids = [r['id'] for r in BR.read_csv(str(led))]
    assert len(ids) == len(set(ids)) == 4
    man2 = BR.freeze([idea], '2027-01', '2027-01-04', ledger_path=str(led), months_dir=str(tmp_path / 'm'))
    assert man2['ideas'][0]['id'] == 'A-2027-01-08'


def test_cumulative_looks_count_each_brain_idea_once_with_its_family_tests():
    rows = [dict(id='A-2026-12-01', family='F-COOLDOWN'), dict(id='A-2027-01-01', family='F-FILTER'), dict(id='A-2027-01-02', family='F-SIZE'), dict(id='A-2027-01-02', family='F-SIZE'),
            dict(id='I-003', family='entry check'), dict(id='A-2027-02-01', family='NOT-A-FAMILY')]
    t, n, m = BR.cumulative_looks(rows)
    assert (n, m) == (3, 2) and t == len(BR.FAMILIES['F-COOLDOWN']['tests']) + len(BR.FAMILIES['F-FILTER'].get('tests', ('RR', 'IMP'))) + len(BR.FAMILIES['F-SIZE'].get('tests', ('RR', 'IMP')))
    assert 'BRAIN CUMULATIVE LOOKS' in BR.looks_text(rows) and 'sealed forward holdout' in BR.looks_text(rows)
    assert 'cumulative looks 5' in BR.result_rows([dict(id='A-2027-01-01', family='F-SIZE', params={}, source='s', sha256='h', prereg='p')],
                                                  dict(verdicts={}, status={}), '2027-01-04', looks='cumulative looks 5 tests')[0]['note']


def test_monthly_alpha_is_a_twelfth_of_the_yearly_level_and_human_looks_are_counted_from_ledger_markers():
    assert BR.ALPHA == 0.05 and BR.ALPHA_MONTH == pytest.approx(0.05 / 12)
    rows = [dict(id='I-003', note='[looks 36] one run, all 36 cells'), dict(id='I-004', note='same run, counted on I-003'), dict(id='I-008', note='[looks 26] one run'),
            dict(id='A-2027-01-01', family='F-FILTER', note='[looks 99] never counted here'), dict(id='I-015', note=None), dict(id='I-016', note='[looks N] no number')]
    assert BR.human_looks(rows) == 62
    txt = BR.looks_text(rows)
    assert '+ 62 human looks' in txt and '0.0042' in txt and '1 brain ideas' in txt
    repo = BR.read_csv(BR.LEDGER)
    assert BR.human_looks(repo) == 63          # entry checks 1-3 (36 cells) + entry checks 2 (26 cells) + the short autopsy (1 look)


def test_crit_imp_holm_level_defaults_to_0_05_for_every_frozen_study():
    import inspect
    import pseries_research as PS
    assert inspect.signature(PS.crit_imp).parameters['alpha'].default == 0.05


def test_the_auto_path_never_proposes_into_a_month_frozen_by_hand_in_the_repo(tmp_path):
    mdir = tmp_path / 'autopilot' / '2027-01'
    mdir.mkdir(parents=True)
    (mdir / 'month.json').write_text('{"ideas": []}', encoding='utf-8')
    cfg = cfg_for(tmp_path, report_only=True, brain=True, brain_auto=True, brain_month='2027-01', brain_dir=str(tmp_path / 'autopilot'), brain_test_unpinned=True)
    s3 = StoreS3()
    text, res = M._brain_auto(None, None, None, None, cfg, 0.03, None, None, lambda *a: None, str(tmp_path), s3)
    assert res is None and 'already frozen in the repo' in text and 'MONTHLY_BRAIN=true' in text and not s3.puts
    s3.store['research/brain/2027-01/frozen/month.json'] = b'{"ideas": []}'                                               # a bucket-frozen month (a retry) is still reused, not refused
    text2, _ = M._brain_auto(None, None, None, None, cfg, 0.03, None, None, lambda *a: None, str(tmp_path), s3)
    assert 'already frozen in the repo' not in text2


def test_the_by_hand_brain_month_runs_once_and_refuses_a_bad_month_name(tmp_path):
    cfg = cfg_for(tmp_path, report_only=True, brain=True, brain_month='2026-12', pit_universe=True, pit_exclude=True, end_ms=BR.month_end_ms('2026-12'), stability_windows=S1.N_WINDOWS)
    s3 = StoreS3()
    s3.store['research/brain/2026-12/summary.json'] = b'{}'
    text, res = M._brain(None, None, None, None, cfg, 0.03, None, None, lambda *a: None, str(tmp_path), s3)
    assert res is None and 'already has results in the bucket' in text and 'a month runs once' in text
    t2, r2 = M._brain(None, None, None, None, dict(cfg, brain_month='2026-1x'), 0.03, None, None, lambda *a: None, str(tmp_path), StoreS3())
    assert r2 is None and 'NOT RUN' in t2 and 'YYYY-MM' in t2
    t3, _ = M._brain(None, None, None, None, dict(cfg, brain_month='2027-01'), 0.03, None, None, lambda *a: None, str(tmp_path), StoreS3())
    assert 'NOT RUN' in t3 and str(BR.month_end_ms('2027-01')) in t3                                                      # 2027-01 needs ITS end, not the 2026-12 pin


def test_day5_page_says_it_is_the_same_month_after_a_day4_failure_and_the_test_page_says_not_sent(tmp_path, monkeypatch, capsys):
    import calendar
    on = {'MONTHLY_BRAIN_AUTO': 'true'}
    t5 = calendar.timegm((2027, 1, 5, 3, 20, 0))
    txt = M.brain_deadman(str(tmp_path), env=on, now=t5)
    assert 'still no completed brain month' in txt and 'BRAIN FAILED' in txt and '`20 3 2,3,4,5 * *`' in txt
    import train_futures as T
    monkeypatch.delenv(T.RESEARCH_AUTH_VAR, raising=False)
    monkeypatch.delenv('RESEARCH_CHAT_ID', raising=False)
    assert M.research_chat_set() is False
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('MONTHLY_DEADMAN_TEST', 'true')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setattr(M, 'hc_ping', lambda *a, **k: 'off')
    assert M.main(workdir=str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert 'TEST page NOT SENT' in out and 'TEST page sent' not in out
    monkeypatch.setenv(T.RESEARCH_AUTH_VAR, 'x')
    monkeypatch.setenv('RESEARCH_CHAT_ID', '1')
    assert M.research_chat_set() is True


def test_gitattributes_keeps_the_frozen_autopilot_files_byte_exact():
    root = os.path.dirname(os.path.abspath(BR.__file__))
    ga = open(os.path.join(root, '.gitattributes'), encoding='utf-8').read()
    assert 'research/autopilot/**/*.md -text' in ga and 'research/autopilot/**/*.json -text' in ga and 'research/autopilot/templates/*.md -text' in ga


# ------------------------------------------------------------------------------------------------ entry checks 2 (Ahmed 2026-12-09, ideas 1-4)
def test_brake_portfolio_equals_the_plain_portfolio_when_off_and_hand_cases():
    import exit_research as XR
    b = _rand_book()
    tk, sk = BR.portfolio_brake(b['h'], b['cid'], b['hold'], b['score'], b['side'], b['sl'], 0, 24, cap=5)
    assert np.array_equal(tk, XR.portfolio(b['h'], b['cid'], b['hold'], b['score'], b['side'], cap=5)) and not sk.any()
    tkn, skn = BR.portfolio_brake(b['h'], b['cid'], b['hold'], b['score'], b['side'], np.zeros(len(b['h']), bool), 2, 24, cap=5)
    assert np.array_equal(tkn, tk) and not skn.any()                                              # no stop-loss exit anywhere -> never fires
    # shorts on 3 different coins stop at hours 5, 6, 7 (exits are known at hour 7+): K=2 -> the long at 8 is untouched, the short at 9 (exit hours 5 and 6 are the last two) is declined
    h = np.array([0, 1, 2, 8, 9, 40])
    cid = np.array([1, 2, 3, 4, 5, 6])
    side = np.array([-1, -1, -1, 1, -1, -1])
    hold = np.array([5, 5, 5, 3, 3, 3])
    sl = np.array([True, True, False, False, False, False])           # exits: coin1 h5, coin2 h6 (both SL), coin3 h7 (not a stop)
    sc = np.ones(6)
    tk, sk = BR.portfolio_brake(h, cid, hold, sc, side, sl, 2, 12, cap=5)
    assert sk.tolist() == [False, False, False, False, False, False]                              # the third short exit (h7) was NOT a stop: the streak is broken before hour 9
    sl2 = np.array([True, True, True, False, False, False])
    tk2, sk2 = BR.portfolio_brake(h, cid, hold, sc, side, sl2, 2, 12, cap=5)
    assert sk2.tolist() == [False, False, False, False, True, False]                              # 3 stops in a row on the short side: the short at 9 is declined, the long is not
    tk3, sk3 = BR.portfolio_brake(h, cid, hold, sc, side, sl2, 2, 12, cap=5)
    assert not sk3[5]                                                                             # hour 40 is more than H = 12 h after the last stop exit (7)
    tk4, sk4 = BR.portfolio_brake(h, cid, hold, sc, side, sl2, 4, 12, cap=5)
    assert not sk4.any()                                                                          # K = 4 needs four stops in a row


def test_brake_portfolio_is_causal_later_signals_and_later_exits_never_change_an_earlier_decision():
    b = _rand_book(400, seed=5)
    tk, sk = BR.portfolio_brake(b['h'], b['cid'], b['hold'], b['score'], b['side'], b['sl'], 2, 12, cap=5)
    assert sk.any()
    for H in (60, 150, 300):
        m = b['h'] <= H
        tkH, skH = BR.portfolio_brake(b['h'][m], b['cid'][m], b['hold'][m], b['score'][m], b['side'][m], b['sl'][m], 2, 12, cap=5)
        assert np.array_equal(tkH, tk[m]) and np.array_equal(skH, sk[m])
    sl2 = b['sl'].copy()
    late = b['h'] + b['hold'] > 200
    sl2[late] = ~sl2[late]
    tk2, sk2 = BR.portfolio_brake(b['h'], b['cid'], b['hold'], b['score'], b['side'], sl2, 2, 12, cap=5)
    m = b['h'] <= 199
    assert np.array_equal(tk2[m], tk[m]) and np.array_equal(sk2[m], sk[m])


def test_touch_and_first_touch_hand_cases_and_the_daily_diff():
    o = np.array([10.0] * 8)
    hi = np.array([10, 10, 10, 10, 13, 10, 10, 10.0])
    lo = np.array([10, 10, 10, 10, 10, 6, 10, 10.0])
    # long, entry open o[1] = 10, atr 1: i = 0; bar 4 reaches +3 ATR, bar 5 reaches -4 ATR
    assert BR._touch(o, hi, lo, 0, 1, 1.0, 3.0, 1, 7) and not BR._touch(o, hi, lo, 0, 1, 1.0, 3.0, 5, 7) and not BR._touch(o, hi, lo, 0, 1, 1.0, 4.0, 1, 7)
    assert BR._first_touch(o, hi, lo, 0, 1, 1.0, 3.0, 2.0, 1, 7) == 'tp' and BR._first_touch(o, hi, lo, 0, 1, 1.0, 3.0, 2.0, 5, 7) == 'sl'
    assert BR._first_touch(o, hi, lo, 0, 1, 1.0, 9.0, 9.0, 1, 7) == 'none'
    hi2, lo2 = hi.copy(), lo.copy()
    hi2[4], lo2[4] = 13, 7                                                                        # one bar touches both: the stop counts first
    assert BR._first_touch(o, hi2, lo2, 0, 1, 1.0, 3.0, 2.0, 1, 7) == 'sl'
    d, t = BR._daily_diff((np.array([0, 24, 48]), np.array([0, 24, 48])), np.array([1.0, 1.0, 1.0]), np.array([0.0, 0.0, 0.0]))
    assert d == 3.0 and t is None                                                                 # a constant daily difference has no spread
    d2, t2 = BR._daily_diff((np.array([0, 24]), np.array([0, 24, 48])), np.array([1.0, -1.0]), np.array([0.0, 0.0, 1.0]))
    assert d2 == -1.0 and t2 is not None


def _ec2_world(seed=11, n_coin=4, n_bar=2600, n_sig=260):
    import exit_research as XR
    import pseries_research as PS
    r = np.random.RandomState(seed)
    grid0 = 1_700_000_000_000 - (1_700_000_000_000 % 3_600_000)
    raw, coins = {}, []
    for c in range(n_coin):
        name = f'C{c}USDT'
        coins.append(name)
        cl = 100 * np.exp(np.cumsum(r.randn(n_bar) * 0.01))
        op = np.r_[cl[0], cl[:-1]]
        hi = np.maximum(op, cl) * (1 + np.abs(r.randn(n_bar)) * 0.004)
        lo = np.minimum(op, cl) * (1 - np.abs(r.randn(n_bar)) * 0.004)
        raw[name] = np.column_stack([grid0 + np.arange(n_bar) * 3_600_000, op, hi, lo, cl, np.ones(n_bar)])
    import features as F
    hs = np.sort(r.randint(40, n_bar - 140, n_sig)).astype(np.int64)
    cid = r.randint(0, n_coin, n_sig).astype(np.int64)
    side = r.choice([-1, 1], n_sig).astype(np.int64)
    Rb, Rs, hold = np.zeros(n_sig), np.zeros(n_sig), np.zeros(n_sig, np.int64)
    for k in range(n_sig):
        a = raw[coins[cid[k]]]
        o, hi, lo, cl = (a[:, j] for j in (1, 2, 3, 4))
        atr = F.rma(F.tr(hi, lo, cl), 14)
        r0 = XR.simulate(o, hi, lo, cl, int(hs[k]), atr[hs[k]], int(side[k]), XR.PLANS['CURRENT'], stop_slip=0.0)
        r1 = XR.simulate(o, hi, lo, cl, int(hs[k]), atr[hs[k]], int(side[k]), XR.PLANS['CURRENT'], stop_slip=0.03)
        Rb[k], Rs[k], hold[k] = r0['R'], r1['R'], r0['hold']
    sig = dict(h=hs, cid=cid, side=side, score=r.rand(n_sig), fok=np.ones(n_sig, bool))
    sig['score_abs'] = sig['score']
    mB, mS = dict(R=Rb, hold=hold, path=[[0.0]] * n_sig), dict(R=Rs, hold=hold, path=[[0.0]] * n_sig)
    books = {a: PS.variant(sig, m, mask=sig['fok'], score=sig['score_abs']) for a, m in (('base', mB), ('stress', mS))}
    c0 = dict(sims=dict(base=(sig, mB), stress=(dict(sig), mS)), books=books)
    return c0, dict(coins=coins), raw, grid0


def test_entry_checks2_runs_on_a_synthetic_book_and_every_arm_is_consistent():
    c0, ctx, raw, grid0 = _ec2_world()
    split_h = 2000
    L, cells = BR.entry_checks2(c0, ctx, None, raw, grid0, split_h, 3.0)
    c = {x['cell']: x for x in cells}
    assert 'ENTRY CHECKS 2' in L[0] and L[-1].startswith('ENTRY CHECKS 2:') and len(cells) == len(c)
    for K in BR.EC2_BRAKE_K:
        for H in BR.EC2_BRAKE_H:
            assert f'brake K={K} H={H} h' in c
    for N in BR.EC2_SAME:
        assert f'max {N} same-side open' in c
    assert 'half size from the 2nd same-side' in c and all(f'SL {k:g} ATR' in c for k in BR.EC2_WIDTH)
    assert all(f'time exit {T} h, portfolio re-run' in c for T in BR.EC2_HORIZON)
    for lv in ('back to the entry price', 'reached +1R (2 ATR)', 'reached TP1 (+2R, 4 ATR)'):
        assert 0.0 <= c[f'whipsaw: {lv}']['share'] <= 1.0
    assert c['whipsaw: back to the entry price']['share'] >= c['whipsaw: reached TP1 (+2R, 4 ATR)']['share']     # a higher level is reached no more often than a lower one
    # a limit that never binds (cap_same 5 = the portfolio cap) would equal the control; the tightest limit removes trades but never adds any beyond the freed slots' replacements
    assert c['max 2 same-side open']['n'] <= c['max 4 same-side open']['n'] + 5
    ctl_n = int(L[1].split('control book: ')[1].split(' trades')[0])
    assert c['half size from the 2nd same-side']['n'] == ctl_n                                   # the same trades, only the size differs
    assert c['half size from the 2nd same-side']['removed'] == 0 and c['half size from the 2nd same-side']['added'] == 0
    L2, cells2 = BR.entry_checks2(c0, ctx, None, raw, grid0, 500, 1.0)                           # a shorter scan segment reads fewer signals
    assert int(L2[1].split('control book: ')[1].split(' trades')[0]) < ctl_n


def test_entry_checks2_stops_when_the_control_does_not_match_the_resimulation():
    c0, ctx, raw, grid0 = _ec2_world(seed=12)
    sA, mA = c0['sims']['base']
    mA['R'][5] += 0.5                                                                            # the book says something the bars do not
    sig_idx = np.nonzero(np.asarray(sA['h']) < 2000)[0]
    with pytest.raises(BR.BrainStop):
        BR.entry_checks2(c0, ctx, None, raw, grid0, 2000, 3.0)
    assert sig_idx.size > 0


def test_entry_checks2_switch_is_off_by_default(tmp_path):
    assert M.make_cfg(env={}, workdir=str(tmp_path))['entry_checks2'] is False
    assert M.make_cfg(env={'MONTHLY_ENTRY_CHECKS2': 'true'}, workdir=str(tmp_path))['entry_checks2'] is True
    cfg = M.make_cfg(env={'MONTHLY_ENTRY_CHECKS2': 'true'}, workdir=str(tmp_path))
    assert M.brain_cfg(cfg, env={})['entry_checks2'] is False
    assert M._entry_checks(None, None, 0, [(0, 1)], dict(cfg, pit_universe=False), 0.0, None, print).startswith('ENTRY CHECKS: NOT RUN')


def test_entry_checks2_one_population_and_the_run_stress_and_losing_stops_only():
    c0, ctx, raw, grid0 = _ec2_world(seed=13)
    raw['C0USDT'] = raw['C0USDT'][:900]                                                          # a coin whose bars end early (delisting): signals after hour ~800 cannot reach 96 h
    c0b, ctx, raw2, g = _ec2_world(seed=13)
    sig = c0b['sims']['base'][0]
    late = int(((np.asarray(sig['cid']) == 0) & (np.asarray(sig['h']) > 800) & (np.asarray(sig['h']) < 2000)).sum())
    assert late > 0
    # the control book is built on the full bars, the job's own book would be built on the short ones: here only the population rule is under test
    L, cells = BR.entry_checks2(c0b, ctx, None, dict(raw2, C0USDT=raw2['C0USDT'][:900]), g, 2000, 3.0)
    assert f'{late} candidates left out of every arm' in L[0]
    n_ctl = int(L[1].split('control book: ')[1].split(' trades')[0])
    assert {x['cell']: x for x in cells}['half size from the 2nd same-side']['n'] == n_ctl
    # the stress slippage is the run's own: a different slippage in the book than the one passed -> the integrity check stops
    with pytest.raises(BR.BrainStop):
        BR.entry_checks2(c0b, ctx, None, raw2, g, 2000, 3.0, stress=0.10)
    # a stop that follows a banked TP1 is not a "stop-loss exit" of the streak: R > 0 with Rs < Rb
    tk, sk = BR.portfolio_brake(np.array([0, 1, 8]), np.array([1, 2, 3]), np.array([3, 3, 3]), np.ones(3), np.array([-1, -1, -1]), np.array([False, False, False]), 2, 12)
    assert not sk.any()


# ------------------------------------------------------------------------------------------------ G-PANEL (gpanel.py)
def _gp_raw(n_h=24 * 420, n_coin=14, seed=21):
    r = np.random.RandomState(seed)
    grid0 = 1_700_000_000_000 - (1_700_000_000_000 % 3_600_000)
    raw = {}
    for i, s in enumerate(['BTCUSDT', 'ETHUSDT'] + [f'C{k}USDT' for k in range(n_coin - 2)]):
        c = 100 * np.exp(np.cumsum(r.randn(n_h) * 0.01))
        vol = np.full(n_h, 1e6)
        raw[s] = np.column_stack([grid0 + np.arange(n_h) * 3_600_000, c, c, c, c, np.zeros(n_h), vol])
    return raw, grid0, n_h


def _nan_eq(a, b):
    return np.array_equal(np.isnan(a), np.isnan(b)) and np.allclose(a[~np.isnan(a)], b[~np.isnan(b)], rtol=1e-12, atol=1e-12)


def test_gpanel_columns_are_as_of_the_hour_nothing_after_it_is_read():
    import gpanel as GP
    raw, g, n_h = _gp_raw()
    tier = 5e6 / 24 * 0                                                # every coin is eligible
    full = GP.panel_hourly(raw, g, n_h, None, tier)
    assert tuple(full) == GP.PANEL_COLS and len(GP.PANEL_COLS) == 12
    cut = 24 * 300 + 7
    short = {s: a[:cut] for s, a in raw.items()}                        # the future removed
    part = GP.panel_hourly(short, g, cut, None, tier)
    for c in GP.PANEL_COLS:
        assert _nan_eq(full[c][:cut], part[c]), c                      # every value up to the cut is the same with and without the future
    spiked = {s: a.copy() for s, a in raw.items()}
    h = 24 * 200 + 5
    for s in ('BTCUSDT', 'ETHUSDT', 'C0USDT'):
        spiked[s][h + 1:, 4] *= 3.0                                     # a regime break from hour h + 1 on
    sp = GP.panel_hourly(spiked, g, n_h, None, tier)
    for c in GP.PANEL_COLS:
        assert _nan_eq(full[c][:h + 1], sp[c][:h + 1]), c               # nothing at or before h moved


def test_gpanel_returns_daily_ema_on_completed_days_and_the_breadth_rule():
    import gpanel as GP
    n_h = 24 * 10
    g = 1_700_000_000_000 - (1_700_000_000_000 % 86_400_000)            # midnight-aligned grid
    c = np.arange(1.0, n_h + 1.0)                                       # close(h) = h + 1
    assert np.allclose(GP.ret_pct(c, 2)[2:], (c[2:] / c[:-2] - 1) * 100) and np.isnan(GP.ret_pct(c, 2)[:2]).all()
    e = GP.daily_ema_prev(c, g, 3)
    d_close = np.array([24.0 * (d + 1) for d in range(10)])             # last close of each day
    want = GP.ema_days(d_close, 3)
    assert np.isnan(e[:24 * 3]).all()                                   # 3 completed days needed: day 3 is the first with an EMA of days 0..2
    for h in (24 * 3, 24 * 3 + 11, 24 * 3 + 23):
        assert e[h] == want[2]                                          # constant within the day, = the EMA of the completed days before it
    assert e[24 * 4] == want[3] and e[24 * 4] != e[24 * 3]
    # breadth: 12 coins, 11 rise and 1 falls every hour -> 11 / 12; with only 9 eligible (volume tier) -> NaN
    raw = {}
    for k in range(12):
        cc = np.cumprod(np.full(n_h, 1.01)) if k < 11 else np.cumprod(np.full(n_h, 0.99))
        vol = np.full(n_h, 1e6 if k < 9 else 1.0)
        raw[f'C{k}USDT'] = np.column_stack([g + np.arange(n_h) * 3_600_000, cc, cc, cc, cc, np.zeros(n_h), vol])
    b = GP.breadth(raw, None, g, n_h, 0.0)
    assert np.isnan(b[1][:1]).all() and abs(b[1][30] - 11 / 12) < 1e-12 and abs(b[4][30] - 11 / 12) < 1e-12 and np.isnan(b[4][:4]).all()
    b9 = GP.breadth(raw, None, g, n_h, 24 * 1e6)                        # only the 9 coins with 1e6 / h volume pass the 24 h tier
    assert np.isnan(b9[1][48:]).all()                                   # 9 < MIN_BREADTH
    member = {f'C{k}USDT': np.ones(n_h, bool) for k in range(12)}
    member['C0USDT'][:] = False                                         # a non-member never counts
    bm = GP.breadth(raw, member, g, n_h, 0.0)
    assert abs(bm[1][30] - 10 / 11) < 1e-12


def test_gpanel_augment_maps_every_row_to_its_hour_and_keeps_the_rest():
    import gpanel as GP
    n_h = 50
    panel = {c: np.arange(n_h, dtype=np.float64) + 100 * i for i, c in enumerate(GP.PANEL_COLS)}
    D = dict(X=np.arange(12, dtype=np.float32).reshape(6, 2), hidx=np.array([3, 3, 9, 20, 20, 49]), feats=['a', 'b'], cid=np.zeros(6, np.int32), coins=['x'])
    D2 = GP.augment(D, panel)
    assert D2['X'].shape == (6, 14) and D2['feats'] == ['a', 'b'] + list(GP.PANEL_COLS)
    assert np.array_equal(D2['X'][:, :2], D['X']) and D['X'].shape == (6, 2) and D['feats'] == ['a', 'b']
    assert D2['X'][2, 2] == 9 and D2['X'][5, 3] == 49 + 100 and D2['X'][0, 2] == D2['X'][1, 2] == 3        # the hour's value, the same for every coin
    assert D2['X'].dtype == np.float32 and D2['cid'] is D['cid']
    with pytest.raises(GP.GPanelStop):
        GP.augment(dict(D, hidx=np.array([0, 1, 2, 3, 4, 50])), panel)
    g = GP.gain_share({'L': np.array([1.0, 1.0] + [0.5] * 12), 'S': np.array([2.0, 0.0] + [0.0] * 12)}, 2)
    assert g['L'] == round(6.0 / 8.0, 4) and g['S'] == 0.0


def test_gpanel_study_verdict_and_r0_on_fake_windows(monkeypatch):
    import gpanel as GP
    base, _ = _synthetic_window(seed=3)
    better, _ = _synthetic_window(seed=3)
    sA, mA = better['sims']['base']
    calls = []

    def fake_build(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h):
        calls.append((k, sd, len(D['feats'])))
        return base if len(D['feats']) == 2 else better                 # the arm has 2 + 12 features
    monkeypatch.setattr(BR, 'build_window', fake_build)
    D = dict(feats=['a', 'b'])
    D2 = dict(feats=['a', 'b'] + list(GP.PANEL_COLS))
    L, res = GP.run_gpanel(D, D2, None, None, 0, [(0, 100), (100, 700)], 5e6, 0.03, None, None, lambda i: None, ['2020H1', '2020H2'], None, 2, 72, (7, 11), log=lambda *a: None)
    assert len(calls) == 2 * 2 * 2 + GP.R0_SHUFFLES                                             # control + arm per window and seed, plus the shuffled refits
    assert any('G-PANEL VERDICT' in x for x in L) and sum('R-0 shuffled-target refit' in x for x in L) == GP.R0_SHUFFLES
    assert res['verdict'] in ('NO EVIDENCE', 'PASS', 'FRAGILE', 'WORSE') or res['verdict'].startswith('STOP')
    assert any('ii lb95 of the paired difference > 0' in x for x in L)                            # the gate of Ahmed's answer 3
    assert 'stress' in ' '.join(L)


def test_gpanel_switch_is_off_by_default_and_needs_the_pin(tmp_path):
    assert M.make_cfg(env={}, workdir=str(tmp_path))['gpanel'] is False
    cfg = M.make_cfg(env={'MONTHLY_GPANEL': 'true'}, workdir=str(tmp_path))
    assert cfg['gpanel'] is True and M.brain_cfg(cfg, env={})['gpanel'] is False
    assert M._gpanel(None, None, 0, [(0, 1)], dict(cfg, pit_universe=False), 0.0, None, print, None).startswith('G-PANEL: NOT RUN')


def test_gpanel_stage_runs_end_to_end_on_the_tiny_world(world, tmp_path, monkeypatch):
    import gpanel as GP
    raw = world['raw']
    assert 'BTCUSDT' in raw and 'ETHUSDT' in raw
    src = (list(raw), lambda s: raw.get(s))
    import rmodel_research as RM
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'N_WINDOWS', 2)
    monkeypatch.setattr(GP, 'R0_SHUFFLES', 1)
    monkeypatch.setattr(GP, 'MIN_BREADTH', 3)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, gpanel=True, brain_test_unpinned=True, pseries_fut_source=src, batch2=False,
                  stability_windows=0, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=StoreS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'G-PANEL (report only' in d, d[-3000:]
    for s in ('IMPROVEMENT criteria', 'R-0 shuffled-target refit 1/1', 'G-PANEL VERDICT', 'share of the total gain'):
        assert s in d, (s, d[d.index('G-PANEL'):][:4000])


# ------------------------------------------------------------------------------------------------ windowed feature parity (window_parity.py)
def test_a_full_history_row_equals_the_prefix_row_so_only_the_window_start_can_differ():
    import features as F
    import window_parity as WP
    from monthly_job import to_frame
    r = np.random.RandomState(4)
    n = 1500
    c = 100 * np.exp(np.cumsum(r.randn(n) * 0.01))
    a = np.column_stack([1_700_000_000_000 + np.arange(n) * 3_600_000, c, c * 1.004, c * 0.996, c, np.ones(n) * 5.0, np.ones(n) * 5e6])
    btc = F.btc_frame(to_frame(a))
    full = F.coin_features(to_frame(a), btc, with_labels=False)
    k = 1100
    pre = F.coin_features(to_frame(a[:k + 1]), F.btc_frame(to_frame(a[:k + 1])), with_labels=False)
    cols = [f for f in full.columns if f not in ('time', 'close_t', 'atr')]
    assert np.allclose(full.iloc[k][cols].to_numpy(float), pre.iloc[-1][cols].to_numpy(float), rtol=1e-9, atol=1e-9, equal_nan=True)   # nothing after bar k enters the row
    assert 'WINDOWS' in dir(WP) and 2500 in WP.WINDOWS and 1500 in WP.WINDOWS


def test_window_parity_report_on_the_tiny_world(world, monkeypatch):
    import window_parity as WP
    raw = world['raw']
    syms = list(raw)
    import monthly_job as MJ
    feats = MJ.base_features(MJ.bundled_meta()['features']) + list(MJ.F.XS_FEATURES)
    D, _xs_in, _xs = MJ.build_dataset(raw, feats, int(min(a[0, 0] for a in raw.values())))
    D['feats'] = feats
    n_bars = min(len(a) for a in raw.values())
    L, res = WP.run_parity(D, raw, None, windows=(400, 600), n_rows=20, log=lambda *a: None)
    if res['rows'] == 0:
        pytest.skip(f'tiny world ({n_bars} bars) has no row with 600 bars of history')
    assert L[0].startswith('WINDOW PARITY') and set(res['windows']) == {400, 600} and any(x.startswith('W = 400') for x in L)


def test_gpanel_r0_failure_stops_the_verdict_and_the_gate_has_no_return_criterion(monkeypatch):
    import gpanel as GP
    base, _ = _synthetic_window(seed=3)
    other, _ = _synthetic_window(seed=8)
    state = {'n': 0}

    def fake_build(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h):
        if len(D['feats']) == 2:
            return base
        if wf_fn == 'SHUF':                                                                   # the shuffled-target refit "beats" the control: a leak signature
            b = dict(base, books={a: dict(base['books'][a], sim=dict(base['books'][a]['sim'], R=np.asarray(base['books'][a]['sim']['R']) + 0.5)) for a in ('base', 'stress')})
            return b
        return other
    monkeypatch.setattr(BR, 'build_window', fake_build)
    D, D2 = dict(feats=['a', 'b']), dict(feats=['a', 'b'] + list(GP.PANEL_COLS), X=np.zeros((4, 14), np.float32))
    L, res = GP.run_gpanel(D, D2, None, None, 0, [(0, 100), (100, 700)], 5e6, 0.03, None, None, lambda i: 'SHUF', ['2020H1', '2020H2'], None, 2, 72, (7,), log=lambda *a: None)
    assert res['verdict'].startswith('STOP') and any('FAILED' in x for x in L)
    assert not any('vi return' in x for x in L) and any('vi trades/month' in x or 'vii trades' in x for x in L)


def test_gpanel_truncation_with_members_a_volume_tier_and_an_unaligned_grid():
    import gpanel as GP
    raw, g0, n_h = _gp_raw(n_h=24 * 300, n_coin=16, seed=5)
    g = g0 + 7 * 3_600_000                                                                     # a grid that does not start at midnight (07:00 UTC)
    for a in raw.values():
        a[:, 0] += 7 * 3_600_000
    r = np.random.RandomState(1)
    member = {s: (r.rand(n_h) < 0.9) for s in raw}
    for k, s in enumerate(raw):
        raw[s][:, 6] = 1e6 * (1 + (k % 3))                                                     # 1 / 2 / 3 M per hour: the 36 M tier keeps the 2 and 3 M coins
    tier = 36e6
    full = GP.panel_hourly(raw, g, n_h, member, tier)
    cut = 24 * 200 + 5
    part = GP.panel_hourly({s: a[:cut] for s, a in raw.items()}, g, cut, {s: m[:cut] for s, m in member.items()}, tier)
    for c in GP.PANEL_COLS:
        assert _nan_eq(full[c][:cut], part[c]), c
    # independent reference of the daily EMA on the unaligned grid: closes of whole UTC days, completed days only
    bt = raw['BTCUSDT']
    day = (bt[:, 0].astype(np.int64)) // 86_400_000
    closes = {}
    for t, cl, d in zip(bt[:, 0], bt[:, 4], day):
        closes[int(d)] = cl
    days = sorted(closes)
    e = GP.ema_days(np.array([closes[d] for d in days]), 50)
    h = 24 * 120 + 3
    d_h = int(bt[h, 0]) // 86_400_000
    want = (bt[h, 4] / e[days.index(d_h - 1)] - 1) * 100
    assert abs(full['btc_d_ema50d'][h] - want) < 1e-9


def test_gpanel_columns_on_real_build_dataset_rows_equal_the_raw_close_ratio(world):
    import gpanel as GP
    import monthly_job as MJ
    raw = world['raw']
    feats = MJ.base_features(MJ.bundled_meta()['features']) + list(MJ.F.XS_FEATURES)
    g = int(min(a[0, 0] for a in raw.values()))
    D, _x, _y = MJ.build_dataset(raw, feats, g)
    D['feats'] = feats
    n_h = int(D['hidx'].max()) + 1
    panel = GP.panel_hourly(raw, g, n_h, None, 0.0)
    D2 = GP.augment(D, panel)
    i = len(D['feats']) + GP.PANEL_COLS.index('btc_ret1')
    j = len(D['feats']) + GP.PANEL_COLS.index('eth_ret6')
    btc, eth = raw['BTCUSDT'], raw['ETHUSDT']
    for r in np.random.RandomState(0).choice(len(D['tms']), 30, replace=False):
        t = int(D['tms'][r])
        kb, ke = int(np.searchsorted(btc[:, 0], t)), int(np.searchsorted(eth[:, 0], t))
        if kb >= 1 and ke >= 6 and int(btc[kb, 0]) == t and int(eth[ke, 0]) == t:
            assert abs(D2['X'][r, i] - (btc[kb, 4] / btc[kb - 1, 4] - 1) * 100) < 1e-3
            assert abs(D2['X'][r, j] - (eth[ke, 4] / eth[ke - 6, 4] - 1) * 100) < 1e-3


# ---------------------------------------------------------------------------------------------- s0feat (funding + ablation)
H = 3_600_000
T0 = 1_700_006_400_000                                                       # a UTC midnight


def _settlements(n_days=60, every=8, seed=0, start=T0):
    r = np.random.RandomState(seed)
    t = start + np.arange(1, n_days * 24 // every + 1) * every * H
    return np.column_stack([t.astype(float), np.full(len(t), float(every)), r.randn(len(t)) * 1e-4])


def _eq(a, b):
    return np.array_equal(np.isnan(a), np.isnan(b)) and np.allclose(a[~np.isnan(a)], b[~np.isnan(b)])


def test_funding_uses_only_settlements_up_to_the_hour_close_and_handles_an_interval_change():
    import s0feat as SF
    a = _settlements(40, 8)
    # the contract switches from 8 h to 4 h settlements at day 40
    b = _settlements(20, 4, seed=1, start=int(a[-1, 0]))
    s = np.concatenate([a, b])
    n_h = 24 * 60
    full = SF.coin_columns([s], T0, n_h)
    for cut_h in (24 * 15 + 7, 24 * 40 - 1, 24 * 40, 24 * 40 + 3, 24 * 55 + 5):
        close = T0 + cut_h * H                                                # close of hour cut_h - 1
        part = SF.coin_columns([s[s[:, 0] <= close]], T0, cut_h)
        for f, p in zip(full, part):
            assert _eq(f[:cut_h], p), cut_h
    # prereg v2: a stamp up to 1000 ms after the close still counts for that row, 1001 ms later it belongs to the next one; it stays for exactly 24 hourly rows
    for off, row in ((0, 95), (1, 95), (1000, 95), (1001, 96)):
        one = np.array([[T0 + 96 * H + off, 8.0, 0.001]])
        last = SF.coin_columns([one], T0, 24 * 6)[0]
        assert np.isnan(last[row - 1]) and np.all(last[row:row + 24] == 0.001) and np.isnan(last[row + 24]), off
    # 8 h equivalent per settlement: right after the change the 4 h rate is doubled
    h = 24 * 40 + 4 - 1                                                       # first 4 h settlement
    assert np.isclose(full[0][h], b[0, 2] * 2) and np.isclose(full[0][h - 1], a[-1, 2])
    # independent reference of sum24 and z30 at one row after the change
    h = 24 * 50 + 2
    close = T0 + (h + 1) * H
    w24 = s[(s[:, 0] > close - 24 * H) & (s[:, 0] <= close)]
    w30 = s[(s[:, 0] > close - 30 * 24 * H) & (s[:, 0] <= close)]
    f8 = w30[:, 2] * 8 / w30[:, 1]
    assert np.isclose(full[1][h], w24[:, 2].sum()) and np.isclose(full[2][h], (f8[-1] - f8.mean()) / f8.std())
    assert np.isnan(full[2][24 * 5])                                          # fewer than 30 settlements


def test_funding_panel_rank_members_contract_choice_and_truncation():
    import s0feat as SF
    n_h = 24 * 40
    coins = [f'C{i:02d}USDT' for i in range(12)]
    mapping = {c: [c, '1000' + c] for c in coins}
    funding = {c: _settlements(40, 8, seed=i) for i, c in enumerate(coins)}
    funding['C00USDT'] = funding['C00USDT'][:30]                              # the plain contract stops at day 10: the 1000x one takes over
    funding['1000C00USDT'] = _settlements(40, 8, seed=99)
    raw = {c: np.column_stack([T0 + np.arange(n_h) * H] + [np.ones(n_h)] * 6).astype(float) for c in coins}
    member = {c: np.ones(n_h, bool) for c in coins}
    member['C01USDT'][:] = False
    P = SF.funding_panel(coins, funding, mapping, raw, member, T0, n_h)
    assert np.isclose(P['fund_last'][0, 24 * 5], SF.coin_columns([funding['C00USDT']], T0, n_h)[0][24 * 5])   # both contracts fresh: the plain one wins
    assert not np.isclose(P['fund_last'][0, 24 * 5], SF.coin_columns([funding['1000C00USDT']], T0, n_h)[0][24 * 5])
    few = SF.funding_panel(coins[:9], funding, mapping, raw, member, T0, n_h)
    assert np.isnan(few['xs_rank_fund']).all()                              # fewer than 10 coins: no rank
    raw2 = dict(raw, C03USDT=np.delete(raw['C03USDT'], 24 * 20, axis=0))
    gap = SF.funding_panel(coins, funding, mapping, raw2, member, T0, n_h)
    assert np.isnan(gap['xs_rank_fund'][3, 24 * 20]) and np.isfinite(gap['xs_rank_fund'][3, 24 * 20 + 1])     # no spot candle at h: no rank
    h = 24 * 20
    assert np.isclose(P['fund_last'][0, h], SF.coin_columns([funding['1000C00USDT']], T0, n_h)[0][h])
    assert np.isnan(P['xs_rank_fund'][1, h]) and np.isfinite(P['fund_last'][1, h])          # not a member: no rank, the own columns stay
    vals = {i: P['fund_last'][i, h] for i in range(12) if i != 1}
    want = (sum(v <= vals[3] for v in vals.values())) / len(vals)
    assert np.isclose(P['xs_rank_fund'][3, h], want)
    cut = 24 * 25 + 9
    Q = SF.funding_panel(coins, {k: v[v[:, 0] <= T0 + cut * H] for k, v in funding.items()}, mapping, {c: a[:cut] for c, a in raw.items()}, {c: m[:cut] for c, m in member.items()}, T0, cut)
    for c in SF.FUND_COLS:
        assert _eq(P[c][:, :cut], Q[c]), c
    D = dict(X=np.zeros((3, 2), np.float32), cid=np.array([0, 3, 1]), hidx=np.array([h, h, 5]), feats=['a', 'b'])
    D2 = SF.augment(D, P)
    assert D2['X'].shape == (3, 6) and D['X'].shape == (3, 2) and np.isclose(D2['X'][1, 5], P['xs_rank_fund'][3, h])


def test_s0feat_ablation_columns_and_subset_path_equals_the_default_path(world):
    import monthly_job as MJ
    import s0feat as SF
    feats = MJ.base_features(MJ.bundled_meta()['features']) + list(MJ.F.XS_FEATURES)
    keep = SF.keep_idx(feats)
    assert len(feats) == 65 and len(keep) == 58 and not set(SF.DROP_COLS) & {feats[i] for i in keep}
    with pytest.raises(SF.S0FeatStop):
        SF.keep_idx([f for f in feats if f != 'dow'])
    import train_futures as T
    r = np.random.RandomState(0)
    n = 4000
    D = dict(X=r.randn(n, 3).astype(np.float32), hidx=np.arange(n) // 2, cid=np.arange(n) % 2, RL=r.randn(n).astype(np.float32), RS=r.randn(n).astype(np.float32),
             HL=np.full(n, 5.0), HS=np.full(n, 5.0), V=np.full(n, 1e9), feats=['a', 'b', 'c'])
    D['X'] = D['X'][np.lexsort((D['hidx'], D['cid']))]
    order = np.lexsort((D['hidx'], D['cid']))
    D['hidx'], D['cid'] = D['hidx'][order], D['cid'][order]
    params = dict(T.PARAMS, num_threads=1, min_data_in_leaf=50)
    folds = [(1200, 1600), (1600, 2000)]
    kw = dict(guard_fn=None, log=lambda *a: None, thr_policy='train_q95', abs_score=True)
    a, _ = T.run_walk_forward(D, folds, 0, params, 20, **kw)
    b, _ = T.run_walk_forward(D, folds, 0, params, 20, feat_idx=[0, 1, 2], **kw)
    assert len(a['h']) and all(np.array_equal(a[k], b[k]) for k in a)


def test_s0feat_holm_verdicts_and_r0_on_fake_windows(monkeypatch):
    import s0feat as SF
    base, _ = _synthetic_window(seed=3)
    good = dict(base, books={a: dict(base['books'][a], sim=dict(base['books'][a]['sim'], R=np.asarray(base['books'][a]['sim']['R']) + 0.3)) for a in ('base', 'stress')})
    state = {'shuf_leaks': False}

    def fake_build(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf_fn, fut, step_h):
        if wf_fn == 'FUND':
            return good
        if wf_fn == 'SHUF':
            return good if state['shuf_leaks'] else base
        return base                                                            # control and ablation: identical books
    monkeypatch.setattr(BR, 'build_window', fake_build)
    D = dict(feats=['a', 'b'], tms=np.arange(4) * H)
    D2 = dict(feats=['a', 'b'] + list(SF.FUND_COLS), X=np.zeros((4, 6), np.float32))
    run = lambda: SF.run_study(D, D2, None, None, 0, [(0, 100), (100, 700)], 5e6, 0.03, 'CTL', 'FUND', 'ABL', lambda i: 'SHUF', ['2020H1', '2020H2'], None, 2, 72, (7,), log=lambda *a: None)
    L, res = run()
    assert res['holm']['funding']['reject'] and not res['holm']['ablation']['reject'] and res['holm']['ablation']['p'] == 1.0
    assert res['verdict']['ablation'] == 'NO EVIDENCE' and not res['verdict']['funding'].startswith('STOP') and res['r0'] == [True] * 3
    assert not any('vi return' in x for x in L) and any('Holm over the two studies: yes' in x for x in L)
    state['shuf_leaks'] = True
    L, res = run()
    assert res['verdict']['funding'].startswith('STOP') and res['holm']['funding']['p'] == 1.0 and not res['holm']['funding']['reject']
    assert any('read this verdict as unconfirmed' in x for x in L)


def test_s0feat_switch_pin_and_default_off():
    import monthly_job as MJ
    assert M.make_cfg(env={})['s0feat'] is False and M.make_cfg(env={'MONTHLY_S0FEAT': 'true'})['s0feat'] is True and 's0feat' in MJ.BRAIN_STUDY_FLAGS
    assert 'NOT RUN' in MJ._s0feat(None, None, 0, None, M.make_cfg(env={'MONTHLY_S0FEAT': 'true'}), 0.0, None, print, None)


def test_s0feat_stage_runs_end_to_end_on_the_tiny_world(world, tmp_path, monkeypatch):
    import zlib
    import pandas as pd
    import futarchive as FA
    import rmodel_research as RM
    import s0feat as SF
    raw = world['raw']
    src = (list(raw), lambda s: raw.get(s))
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'N_WINDOWS', 2)
    monkeypatch.setattr(SF, 'R0_SHUFFLES', 1)
    monkeypatch.setattr(SF, 'MIN_RANK', 3)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    g0 = int(min(a[0, 0] for a in raw.values()))
    end = int(max(a[-1, 0] for a in raw.values()))

    def fake_fetch(items, cache, time_limit_s=None, get=None, log=print):
        assert items and all(ds == 'funding' for ds, _k, _f in items)         # no premium / metrics download
        by = {}
        for _ds, key, _fb in items:
            sym, ym = key.split('/')[-2], key[-11:-4]
            lo = int(pd.Timestamp(ym + '-01').value // 10**6)
            hi = int((pd.Timestamp(ym + '-01') + pd.offsets.MonthBegin(1)).value // 10**6)
            r = np.random.RandomState(zlib.crc32(f'{sym} {ym}'.encode()) % 2**31)
            rows = ''.join(f'{t},8,{r.randn() * 1e-4:.8f}\n' for t in range(lo, hi, 8 * H))
            path = os.path.join(cache, *key.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('f.csv', 'calc_time,funding_interval_hours,last_funding_rate\n' + rows)
            by[key] = 'ok'
        return dict(by_key=by, ok=len(by), cached=0, missing=0, bad=0, stopped_by_time=False, failures=[])
    monkeypatch.setattr(FA, 'fetch', fake_fetch)
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, s0feat=True, brain_test_unpinned=True, pseries_fut_source=src, batch2=False,
                  stability_windows=0, stop_slip_r=0.03, end_ms=end, futarchive_dir=str(tmp_path / 'fa'))
    assert g0 < end
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=StoreS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'S0 FEATURE STUDIES (report only' in d, d[-3000:]
    for s in ('FUNDING DATA:', 'NaN share of fund_last', 'S0 + FUNDING VERDICT', 'S0 WITHOUT MARKET-WIDE COLUMNS VERDICT', 'Holm: p', 'R-0 shuffled-target refit 1/1', 'mean funding per trade, ablation'):
        assert s in d, (s, d[d.index('S0 FEATURE'):][:6000])


def test_s0feat_funding_columns_land_on_the_right_rows_of_a_real_build(world):
    import monthly_job as MJ
    import s0feat as SF
    raw = world['raw']
    feats = MJ.base_features(MJ.bundled_meta()['features']) + list(MJ.F.XS_FEATURES)
    g = int(min(a[0, 0] for a in raw.values()))
    D, _x, _y = MJ.build_dataset(raw, feats, g)
    D['feats'] = feats
    n_h = int(D['hidx'].max()) + 1
    funding = {}
    for c in D['coins']:                                                     # the rate encodes its own settlement hour, so a row shows which settlement it got
        t = g + np.arange(0, n_h + 1, 8) * H + 3
        funding[c] = np.column_stack([t.astype(float), np.full(len(t), 8.0), (t - 3 - g) / H * 1e-7])
    mats = SF.funding_panel(list(D['coins']), funding, {c: [c] for c in D['coins']}, raw, None, g, n_h)
    D2 = SF.augment(D, mats)
    j = len(feats) + SF.FUND_COLS.index('fund_last')
    for r in np.random.RandomState(0).choice(len(D['tms']), 40, replace=False):
        close_h = (int(D['tms'][r]) - g) // H + 1                            # tms = the open of the signal candle
        assert abs(D2['X'][r, j] - (close_h // 8 * 8) * 1e-7) < 1e-9, (close_h, D2['X'][r, j])


def test_s0feat_funding_paid_sign_units_and_window():
    import s0feat as SF
    g = T0
    funding = {'AUSDT': np.array([[g + 8 * H + 2, 8, 0.5], [g + 16 * H + 4, 8, 0.001], [g + 24 * H, 8, 0.002], [g + 32 * H, 8, 0.4]])}
    D = dict(hidx=np.array([7, 7]), cid=np.array([0, 1]), X=np.array([[0.01], [0.01]], np.float32), coins=['AUSDT', 'BUSDT'])
    sig = dict(h=np.array([7, 7]), cid=np.array([0, 1]), side=np.array([1, 1]))
    T = dict(tk=np.array([0, 1]), hold=np.array([16, 16]))                    # entry = hour 8, exit = hour 24: the entry stamp is excluded, the exit stamp included
    v = SF.funding_paid_R(dict(sig=sig), T, D, funding, {'AUSDT': ['AUSDT'], 'BUSDT': []}, g, 0)
    assert np.isclose(v, -(0.001 + 0.002) / (2 * 0.01), rtol=1e-5)           # a long pays a positive rate; the coin without a contract is left out
    v = SF.funding_paid_R(dict(sig=dict(sig, side=np.array([-1, -1]))), T, D, funding, {'AUSDT': ['AUSDT'], 'BUSDT': []}, g, 0)
    assert v > 0


# ------------------------------------------------------------------------------------------------ factor-aware selection (selpace.py)
def _sel_args(rows):
    """rows of (h, cid, hold, score, side) -> the portfolio arrays."""
    a = np.array(rows, float)
    return a[:, 0].astype(np.int64), a[:, 1].astype(np.int64), a[:, 2].astype(np.int64), a[:, 3], a[:, 4].astype(np.int64)


def test_selection_pacing_window_side_and_cap():
    import selpace as SP
    h, cid, hold, score, side = _sel_args([(10, 0, 48, 3, 1), (10, 1, 48, 2, 1), (10, 2, 48, 1, -1), (12, 3, 48, 1, 1), (13, 4, 48, 1, 1), (16, 5, 48, 1, 1)])
    tk, sk = SP.pace_portfolio(h, cid, hold, score, side, 1, 3)
    assert tk.tolist() == [True, False, True, False, True, True]             # hour 10: best long + the short; hour 12 is inside (9, 12], hour 13 is outside (10, 13]
    assert sk.tolist() == [False, True, False, True, False, False]
    tk2, _ = SP.pace_portfolio(h, cid, hold, score, side, 2, 6)
    assert tk2.tolist() == [True, True, True, False, False, True]            # two longs at hour 10, the next only after hour 16 - 6 >= 10
    tk3, _ = SP.pace_portfolio(h, cid, hold, score, side, SP.NO_LIMIT, 1, cap=2)
    assert int(tk3.sum()) == 2                                               # the cap still holds


def test_selection_no_limit_equals_the_control_portfolio():
    import exit_research as XR
    import selpace as SP
    rng = np.random.default_rng(5)
    for _ in range(20):
        n = 400
        h = np.sort(rng.integers(0, 300, n))
        cid, hold = rng.integers(0, 12, n), rng.integers(1, 49, n)
        score, side = rng.random(n) + 0.01, rng.choice([-1, 1], n)
        want = XR.portfolio(h, cid, hold, score, side, cap=5)
        assert np.array_equal(SP.pace_portfolio(h, cid, hold, score, side, SP.NO_LIMIT, 1, cap=5)[0], want)
        assert np.array_equal(SP.corr_portfolio(h, cid, hold, score, side, lambda _c, _o, _h: 0.0, cap=5), want)


def test_selection_correlation_reorders_only_against_the_same_side():
    import selpace as SP
    rho = lambda c, others, _h: 0.9 if c == 1 and 0 in others else 0.0
    h, cid, hold, score, side = _sel_args([(10, 0, 48, 3, 1), (11, 1, 48, 2, 1), (11, 2, 48, 1.5, 1)])
    assert SP.corr_portfolio(h, cid, hold, score, side, rho, cap=2).tolist() == [True, False, True]     # 2 / 1.9 < 1.5
    side[0] = -1
    assert SP.corr_portfolio(h, cid, hold, score, side, rho, cap=2).tolist() == [True, True, False]     # the open position is on the other side
    with pytest.raises(SP.SelStop):
        SP.corr_portfolio(h, cid, hold, -score, side, rho)


def test_selection_decisions_and_correlations_ignore_later_data():
    import selpace as SP
    rng = np.random.default_rng(9)
    r = rng.normal(size=(8, 1200)).astype(np.float32)
    r[1] = r[0] + 0.1 * r[1]
    n = 500
    h = np.sort(rng.integers(800, 1150, n))
    cid, hold = rng.integers(0, 8, n), rng.integers(1, 49, n)
    score, side = rng.random(n) + 0.01, rng.choice([-1, 1], n)
    cut = 1000
    early = h <= cut
    r2 = r.copy()
    r2[:, cut + 1:] = 99.0                                                    # later candles changed
    for fn in (lambda hh, c, ho, sc, sd, m: SP.corr_portfolio(hh, c, ho, sc, sd, SP.Rho(m).mean),
               lambda hh, c, ho, sc, sd, m: SP.pace_portfolio(hh, c, ho, sc, sd, 1, 3)[0],
               lambda hh, c, ho, sc, sd, m: SP.pace_portfolio(hh, c, ho, sc, sd, 2, 6)[0]):
        full = fn(h, cid, hold, score, side, r)
        cutd = fn(h[early], cid[early], hold[early], score[early], side[early], r2)
        assert np.array_equal(full[early], cutd)
        later = np.where(h + hold > cut, cut - h + 1, hold)                   # a trade still open at the cut exits at another later hour
        assert np.array_equal(fn(h, cid, later, score, side, r)[early], full[early])
    assert SP.corr_portfolio(h, cid, hold, np.zeros(n), side, SP.Rho(r).mean).any()   # a score of exactly 0 does not stop the study
    rho = SP.Rho(r)
    assert rho.pair(0, 1, 900) > 0.9 and abs(rho.pair(0, 2, 900)) < 0.2 and rho.pair(0, 1, 900) == SP.Rho(r2).pair(0, 1, 900)
    assert rho.pair(0, 1, 100) is None and rho.mean(0, [1], 100) == 0.0 and rho.missing == 1 and rho.mean(0, [], 900) == 0.0
    want = np.corrcoef(r[0, 900 - 719:901], r[1, 900 - 719:901])[0, 1]
    assert np.isclose(rho.pair(0, 1, 900), want, atol=1e-6)


def test_selection_risk_reduction_rule():
    import selpace as SP
    cell = lambda dd, ret: {'cells': {S1.CELL: dict(maxdd_mtm_pct=dd, return_pct=ret)}, 'trades_per_month': 100.0}
    boot = dict(diff=0.0, lo95=-0.02)
    ok = SP.rr_criteria(cell(-12.0, 60.0), cell(-15.0, 60.0), boot, True, [1.0] * 6 + [-1.0] * 2, {7: 1.0, 11: 0.5, 13: 2.0})
    assert all(ok.values()), ok
    bad = SP.rr_criteria(cell(-13.5, 40.0), cell(-15.0, 60.0), dict(diff=-0.02, lo95=-0.05), False, [1.0] * 5 + [-1.0] * 3, {7: 1.0, 11: -0.5, 13: 2.0})
    assert [v for k, v in bad.items() if k != 'trades/month not reduced by > 30 %'] == [False] * 7, bad
    assert SP.PREREG_FROZEN == '2026-12-10'
    exact = SP.rr_criteria(cell(-13.01, 60.0), cell(-15.01, 60.0), boot, True, [1.0] * 8, {7: 1.0})
    assert exact['MTM maxDD at 0.35 % better by >= 2 points']                # exactly 2.00 points passes
    h = np.arange(0, 4000, 20, dtype=np.int64)
    book = lambda R: dict(sig=dict(h=h), sim=dict(R=R, hold=np.full(len(h), 10)), tk=np.arange(len(h)))
    mild, deep = book(np.where(np.arange(len(h)) % 2, 1.5, -1.0)), book(np.where(np.arange(len(h)) % 2, 1.5, -3.0))
    assert SP.maxdd_p(mild, deep, 4000) < 0.05 and SP.maxdd_p(deep, mild, 4000) > 0.95      # small p = the arm's drawdown is smaller


def test_selection_switch_pin_and_default_off():
    import monthly_job as MJ
    assert M.make_cfg(env={})['select'] is False and M.make_cfg(env={'MONTHLY_SELECT': 'true'})['select'] is True and 'select' in MJ.BRAIN_STUDY_FLAGS
    assert 'NOT RUN' in MJ._select(None, None, 0, None, M.make_cfg(env={'MONTHLY_SELECT': 'true'}), 0.0, None, print, None)


def test_selection_stage_runs_end_to_end_on_the_tiny_world(world, tmp_path, monkeypatch):
    import rmodel_research as RM
    import selpace as SP
    raw = world['raw']
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'N_WINDOWS', 2)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    monkeypatch.setattr(SP, 'MIN_CHANGED', 1)
    end = int(max(a[-1, 0] for a in raw.values()))
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, select=True, brain_test_unpinned=True, pseries_fut_source=(list(raw), lambda s: raw.get(s)),
                  batch2=False, stability_windows=0, stop_slip_r=0.03, end_ms=end)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=StoreS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'FACTOR-AWARE SELECTION (report only' in d, d[-3000:]
    for s in ('R-0a identity passed', 'P1 PACING: max 1 new same-side entry per 3 h VERDICT', 'P2 PACING: max 2 new same-side entries per 6 h VERDICT',
              'P3 CORRELATION-ADJUSTED RANKING VERDICT', 'VERDICT: RISK REDUCTION', 'RISK-REDUCTION criteria', 'Holm (risk reduction)', 'trades changed', 'Holm: p'):
        assert s in d, (s, d[d.index('FACTOR-AWARE'):][:6000])


# ------------------------------------------------------------------------------------------------ cross-sectional coin selection (coinsel.py)
def test_coinsel_statistics_and_reading_table():
    import pandas as pd
    import coinsel as CS
    rng = np.random.default_rng(3)
    for _ in range(20):
        a, b = rng.integers(0, 5, 30).astype(float), rng.normal(size=30)
        assert np.isclose(CS.spearman(a, b), pd.Series(a).corr(pd.Series(b), method='spearman'))
        assert np.allclose(CS.rank_avg(a), pd.Series(a).rank().to_numpy())
    m, t = CS.cluster_t(np.r_[np.full(50, 1.0), np.full(50, 3.0), np.nan], np.r_[np.zeros(50), np.ones(50), 2])
    assert m == 2.0 and np.isclose(t, 2.0 / (np.sqrt(2 * 50.0 ** 2 * 2) / 100))
    assert CS.cluster_t([1.0, 2.0], [0, 0]) == (1.5, None) and CS.cluster_t([np.nan], [0]) == (None, None)
    assert CS.reading(-0.03, -2.0).endswith('HURTS') and CS.reading(0.019, 9.0).endswith('NEUTRAL') and CS.reading(0.03, 2.0).endswith('WELL')
    assert all(CS.reading(d, t) == 'INCONCLUSIVE' for d, t in ((-0.05, -1.9), (0.025, 5.0), (0.05, 1.0), (None, None)))


def test_coinsel_signals_and_labels_ignore_later_data():
    import coinsel as CS
    rng = np.random.default_rng(4)
    n_c, n_h, cut = 12, 1400, 1100
    r = rng.normal(0, 0.01, (n_c, n_h))
    r[3, 500:520] = np.nan
    qv = rng.lognormal(10, 1, (n_c, n_h))
    fs, pm = rng.normal(size=(n_c, n_h)).astype(np.float32), rng.normal(size=(n_c, n_h)).astype(np.float32)
    member = np.ones((n_c, n_h), bool)
    a = CS.build_signals(r, 0, member, qv, fs, pm)
    r2, q2 = r.copy(), qv.copy()
    r2[:, cut + 1:], q2[:, cut + 1:] = 0.5, 1.0
    m2 = member.copy()
    m2[:, cut + 1:] = False
    b = CS.build_signals(r2, 0, m2, q2, fs, pm)
    for key in ('X2', 'X3'):
        for name in a[key]:
            np.testing.assert_array_equal(a[key][name][:, :cut + 1], b[key][name][:, :cut + 1])
            assert np.isfinite(a[key][name][1:, cut]).all()
    np.testing.assert_array_equal(a['X4'][:, :cut + 1], b['X4'][:, :cut + 1])
    assert np.isnan(a['X2']['btc_6h'][0]).all() and np.isfinite(a['X2']['pool_6h'][0, cut])      # BTC has no residual against itself
    assert np.isnan(a['X2']['btc_24h'][3, 500:543]).all() and np.isfinite(a['X2']['btc_24h'][3, 544])  # a sum with a missing hour is NaN
    # the residual itself, by hand
    x, y = r[0, cut - 719:cut + 1], r[1, cut - 719:cut + 1]
    beta = np.cov(x, y, bias=True)[0, 1] / x.var()
    res_var = y.var() - beta ** 2 * x.var()
    want = (y[-6:].sum() - beta * x[-6:].sum()) / np.sqrt(res_var * 6)
    assert np.isclose(a['X2']['btc_6h'][1, cut], want, rtol=1e-5)
    # volume shock: 6 hours against the 168 before them
    s = CS.volume_shock(qv)
    assert np.isclose(s[1, cut], np.log(qv[1, cut - 5:cut + 1].sum() / (qv[1, cut - 173:cut - 5].sum() * 6 / 168))) and np.isnan(s[1, :173]).all() and np.isfinite(s[1, 173])
    # premium: mean of the last 24 hourly candles, nothing later
    prem = {'AUSDT': np.stack([np.arange(100) * 3_600_000.0, np.arange(100.0)], axis=1)}
    P = CS.premium_matrix(['A', 'B'], prem, {'A': ['AUSDT'], 'B': []}, 0, 120)
    assert P[0, 50] == np.arange(27, 51).mean() and np.isnan(P[1]).all() and np.isnan(P[0, 5]) and P[0, 11] == 5.5
    assert CS.parse_premium(b'open_time,open,high,low,close\n3600000,1,2,0,1.5,0\n').tolist() == [[3600000.0, 1.5]]
    # the X1 label: gap = no label, never a shifted one
    O, C = np.full((n_c, 100), 10.0), np.tile(np.arange(100.0) + 10.0, (n_c, 1))
    C[2, 34] = np.nan
    cid, hidx = np.repeat(np.arange(n_c), 2), np.tile([10, 90], n_c)
    y = CS.x1_labels(O, C, np.full(len(cid), 0.1), cid, hidx, np.ones(len(cid), bool))
    assert np.isnan(y[hidx == 90]).all() and np.isnan(y[(cid == 2) & (hidx == 10)]).all() and np.allclose(y[(cid != 2) & (hidx == 10)], 0.0)


def test_coinsel_funding_premium_x1_and_outcomes_ignore_later_data(monkeypatch):
    import coinsel as CS
    import rel_research as REL
    import s0feat as SF
    n_h, cut = 600, 400
    rng = np.random.default_rng(5)
    # premium and funding: rows after the cut removed -> nothing up to the cut changes
    prem = np.stack([np.arange(n_h) * 3_600_000.0, rng.normal(size=n_h)], axis=1)
    a = CS.premium_matrix(['A'], {'AUSDT': prem}, {'A': ['AUSDT']}, 0, n_h)
    b = CS.premium_matrix(['A'], {'AUSDT': prem[:cut + 1]}, {'A': ['AUSDT']}, 0, n_h)
    np.testing.assert_array_equal(a[:, :cut + 1], b[:, :cut + 1])
    assert np.isfinite(a[0, cut])
    t = np.arange(0, n_h, 8) * 3_600_000.0
    fund = np.stack([t, np.full(len(t), 8.0), rng.normal(size=len(t)) * 1e-4], axis=1)
    fa = SF.funding_panel(['A'], {'AUSDT': fund}, {'A': ['AUSDT']}, {}, None, 0, n_h)['fund_sum24']
    fb = SF.funding_panel(['A'], {'AUSDT': fund[t <= (cut + 1) * 3_600_000]}, {'A': ['AUSDT']}, {}, None, 0, n_h)['fund_sum24']
    np.testing.assert_array_equal(fa[:, :cut + 1], fb[:, :cut + 1])
    assert np.isfinite(fa[0, cut])
    # X1: labels and features at or after a fold's start changed -> that fold's and the earlier folds' predictions at earlier rows are unchanged
    n = 4000
    hidx = np.tile(np.arange(1000), 4)
    cid = np.repeat(np.arange(4), 1000)
    X, y = rng.normal(size=(n, 3)).astype(np.float32), rng.normal(size=n)
    folds, params = [(600, 800), (800, 1000)], dict(objective='regression', min_data_in_leaf=20, num_leaves=4, verbose=-1, num_threads=1, seed=7)
    p1 = REL.fit_predict_folds(X, hidx, cid, y, folds, 0, params, 5, log=lambda *a: None)
    y2, X2 = y.copy(), X.copy()
    y2[hidx >= 600 - 47] += 10.0                                                         # inside the 48 h purge and later: never trained on by the first fold
    X2[hidx >= 800] += 1.0
    p2 = REL.fit_predict_folds(X2, hidx, cid, y2, folds, 0, params, 5, log=lambda *a: None)
    m = (hidx >= 600) & (hidx < 800)
    np.testing.assert_array_equal(p1[m], p2[m])
    # outcomes: bars after h + 49 do not touch the R of an entry at h
    bars = np.zeros((n_h, 7))
    bars[:, 0] = np.arange(n_h) * 3_600_000
    c = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, n_h)))
    bars[:, 1], bars[:, 4] = np.r_[100.0, c[:-1]], c
    bars[:, 2], bars[:, 3] = np.maximum(bars[:, 1], c) * 1.004, np.minimum(bars[:, 1], c) * 0.996
    elig = np.zeros((1, n_h), bool)
    elig[0, 50:cut] = True
    other = bars.copy()
    other[cut + 49:, 1:5] *= 3.0
    r1 = CS.pool_table(['A'], elig, {'A': bars}, 0, 50, 0.03, 5e6, log=lambda *a: None)
    r2 = CS.pool_table(['A'], elig, {'A': other}, 0, 50, 0.03, 5e6, log=lambda *a: None)
    for arm in ('base', 'stress'):
        for side in ('long', 'short'):
            assert np.isfinite(r1[arm][side][0, 50:cut]).all()
            np.testing.assert_array_equal(r1[arm][side], r2[arm][side])


def test_coinsel_test0_pool_identity_and_held_coins():
    import coinsel as CS
    n_c, n_h = 30, 200
    R = {a: {s: np.tile(np.arange(n_c, dtype=float)[:, None], (1, n_h)) * (1 if s == 'long' else -1) for s in ('long', 'short')} for a in ('base', 'stress')}
    pool = {s: np.ones((n_c, n_h), bool) for s in ('long', 'short')}
    atrp = np.tile(np.linspace(0.01, 0.04, n_c)[:, None], (1, n_h))
    book = dict(sig=dict(h=np.array([10, 20]), cid=np.array([5, 7]), side=np.array([1, 1])), sim=dict(R=np.array([5.0, 7.0]), hold=np.array([48, 48])), tk=np.array([0, 1]))
    out = CS.test0_trades(book, book, R, pool, atrp, np.random.default_rng(0))
    assert np.isclose(out['plain_base'][0], 5.0 - (sum(range(30)) - 5) / 29)               # the chosen coin is not in its own pool
    assert np.isclose(out['plain_base'][1], 7.0 - (sum(range(30)) - 5 - 7) / 28)           # coin 5 is still held at hour 20
    near = [c for c in range(30) if c != 5 and 0.8 <= atrp[c, 0] / atrp[5, 0] <= 1.25]
    assert len(near) < 10 and np.isfinite(out['atr_base'][0])                              # the 10 nearest in log ATR
    bad = dict(book, sim=dict(book['sim'], R=np.array([5.5, 7.0])))
    with pytest.raises(CS.CoinSelStop):
        CS.test0_trades(bad, bad, R, pool, atrp, np.random.default_rng(0))


def test_coinsel_switch_pin_and_default_off():
    import monthly_job as MJ
    assert M.make_cfg(env={})['coinsel'] is False and M.make_cfg(env={'MONTHLY_COINSEL': 'true'})['coinsel'] is True and 'coinsel' in MJ.BRAIN_STUDY_FLAGS
    assert 'NOT RUN' in MJ._coinsel(None, None, 0, None, M.make_cfg(env={'MONTHLY_COINSEL': 'true'}), 0.0, None, print, None)


def test_coinsel_stage_runs_end_to_end_on_the_tiny_world(world, tmp_path, monkeypatch):
    import zlib
    import pandas as pd
    import coinsel as CS
    import futarchive as FA
    import rel_research as REL
    import rmodel_research as RM
    raw = world['raw']
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'N_WINDOWS', 2)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    monkeypatch.setattr(CS, 'MIN_POOL', 2)
    monkeypatch.setattr(CS, 'TOP', 1)
    monkeypatch.setattr(CS, 'ATR_NEAREST', 2)
    monkeypatch.setattr(REL, 'MIN_ELIGIBLE', 2)
    end = int(max(a[-1, 0] for a in raw.values()))

    def fake_fetch(items, cache, time_limit_s=None, get=None, log=print):
        assert {ds for ds, _k, _f in items} == {'funding', 'premium'}
        by = {}
        for ds, key, _fb in items:
            ym = key[-11:-4]
            lo = int(pd.Timestamp(ym + '-01').value // 10**6)
            hi = int((pd.Timestamp(ym + '-01') + pd.offsets.MonthBegin(1)).value // 10**6)
            rng = np.random.RandomState(zlib.crc32(key.encode()) % 2**31)
            if ds == 'funding':
                rows = 'calc_time,funding_interval_hours,last_funding_rate\n' + ''.join(f'{t},8,{rng.randn() * 1e-4:.8f}\n' for t in range(lo, hi, 8 * H))
            else:
                rows = ''.join(f'{t},0,0,0,{rng.randn() * 1e-3:.8f},0\n' for t in range(lo, hi, H))
            path = os.path.join(cache, *key.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('f.csv', rows)
            by[key] = 'ok'
        return dict(by_key=by, ok=len(by), cached=0, missing=0, bad=0, stopped_by_time=False, failures=[])
    monkeypatch.setattr(FA, 'fetch', fake_fetch)
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, coinsel=True, brain_test_unpinned=True, pseries_fut_source=(list(raw), lambda s: raw.get(s)),
                  batch2=False, stability_windows=0, stop_slip_r=0.03, end_ms=end, futarchive_dir=str(tmp_path / 'fa'))
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=StoreS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'COIN SELECTION (report only' in d, d[-3000:]
    for s in ('FUNDING / PREMIUM DATA:', 'TEST 0 VERDICT:', 'X1 shuffled-target check, long', 'X1 long VERDICT', 'X5 short VERDICT', 'Holm over the 10 tests', 'single X2 variants, short', 'STAGE A:'):
        assert s in d, (s, d[d.index('COIN SELECTION'):][:6000])


# ------------------------------------------------------------------------------------------------ seed committee and held-out threshold (committee.py)
def _cm_world():
    n = 6
    D = dict(hidx=np.array([10, 10, 11, 11, 12, 12]), cid=np.array([0, 1, 0, 1, 0, 1]), RL=np.arange(n) * 1.0, RS=-np.arange(n) * 1.0, HL=np.full(n, 5), HS=np.full(n, 7), V=np.full(n, 1e7))
    thr = np.full(n, 0.10)
    keep = lambda pL, pS: dict(pL=np.array(pL), pS=np.array(pS), thrL=thr.copy(), thrS=thr.copy())
    return D, np.arange(n), keep


def test_coinsel_committee_rules_and_identity():
    import committee as CM
    import wf_futures as W
    D, rows, keep = _cm_world()
    #      row:      0     1     2     3     4     5
    a = keep([0.30, 0.30, 0.10, 0.05, 0.40, 0.05], [0.0, 0.0, 0.0, 0.00, 0.50, 0.30])
    b = keep([0.20, 0.05, 0.10, 0.05, 0.40, 0.05], [0.0, 0.0, 0.0, 0.00, 0.50, 0.30])
    c = keep([0.12, 0.30, 0.10, 0.05, 0.40, 0.05], [0.0, 0.0, 0.0, 0.00, 0.50, 0.00])
    one = CM.committee_signals(D, rows, [a, b, c], 'all')
    assert CM.signal_keys(one) == {(0, 1, 10), (0, 1, 11), (0, -1, 12)}                  # row 1: one seed below -> no signal; row 5: one seed's short is below
    assert np.isclose(one['score_abs'][0], (0.20 + 0.10 + 0.02) / 3) and one['score_abs'][1] == 0.0          # a tie with the threshold counts (>=), as in the control
    assert one['side'][2] == -1 and np.isclose(one['score_abs'][2], 0.40) and one['R'][2] == -4.0 and one['hold'][2] == 7      # both sides qualify: the larger margin
    two = CM.committee_signals(D, rows, [a, b, c], 'mean')
    assert CM.signal_keys(two) == {(0, 1, 10), (1, 1, 10), (0, 1, 11), (0, -1, 12), (1, -1, 12)}
    for k in (a, b):
        side, score = W.pick_signals(k['pL'], k['pS'], 0.10, 0.10)
        sel = side != 0
        tr = dict(h=D['hidx'][sel], cid=D['cid'][sel], side=side[sel].astype(np.int64), score_abs=np.where(side[sel] == 1, k['pL'][sel] - 0.10, k['pS'][sel] - 0.10))
        CM.identity_check(D, rows, k, tr)
        with pytest.raises(CM.CommitteeStop):
            CM.identity_check(D, rows, k, {x: v[1:] for x, v in tr.items()})
    bad = dict(a, pL=a['pL'].copy())
    bad['pL'][0] = np.nan
    with pytest.raises(CM.CommitteeStop):
        CM.committee_signals(D, rows, [a, b, bad], 'all')


def test_coinsel_committee_calib_purge_and_truncation():
    import committee as CM
    import train_futures as T
    rng = np.random.default_rng(6)
    n_h = 2400
    D = dict(hidx=np.tile(np.arange(n_h), 3), cid=np.repeat(np.arange(3), n_h), X=rng.normal(size=(3 * n_h, 4)).astype(np.float32), V=np.full(3 * n_h, 1e7))
    D['RL'], D['RS'] = rng.normal(size=3 * n_h), rng.normal(size=3 * n_h)
    D['HL'] = D['HS'] = np.full(3 * n_h, 48)
    params = dict(T.PARAMS, min_data_in_leaf=20, num_threads=1)
    folds = [(1800, 2100), (2100, 2400)]
    run = lambda d, f: T.run_walk_forward(d, f, 0, params, 5, thr_policy='calib30', calib_days=CM.CALIB_DAYS, log=lambda *a: None)[1]
    info = run(D, folds)
    CM.purge_check(D, folds, 0, info, T.STRIDE)
    with pytest.raises(CM.CommitteeStop):
        CM.purge_check(D, folds, 0, [dict(info[0], train_rows=info[0]['train_rows'] + 1)], T.STRIDE)
    m = D['hidx'] < 1800 + 1                                                            # the first fold's test rows but one, and everything later, removed
    cut = {k: v[m] for k, v in D.items()}
    c0 = run(cut, [folds[0]])[0]
    assert (c0['thr_L'], c0['thr_S']) == (info[0]['thr_L'], info[0]['thr_S'])
    q = lambda d, f: T.run_walk_forward(d, f, 0, params, 5, thr_policy='train_q95', log=lambda *a: None)[1][0]   # the control's thresholds too
    full, short = q(D, folds), q(cut, [folds[0]])
    assert (full['thr_L'], full['thr_S']) == (short['thr_L'], short['thr_S'])


def test_coinsel_committee_lean_books_and_rr_verdicts():
    import committee as CM
    book = dict(sig={}, sim=dict(path=[[1.0], [2.0], [3.0]]), tk=np.array([2, 0]))
    assert CM.lean(book)['sim']['path'] == [[1.0], None, [3.0]]
    yes, no, flat = dict(a=True), dict(a=False), dict(diff=0.0, t=0.0)
    assert CM.rr_verdict(yes, yes, flat) == 'PASS' and CM.rr_verdict(yes, no, flat).startswith('FRAGILE') and CM.rr_verdict(no, no, flat) == 'NO EVIDENCE'
    assert CM.rr_verdict(no, no, dict(diff=-0.05, t=-3.0)) == 'WORSE' and CM.rr_verdict(no, no, dict(diff=-0.05, t=-1.0)) == 'NO EVIDENCE'


def test_coinsel_committee_switch_pin_and_default_off():
    import monthly_job as MJ
    assert M.make_cfg(env={})['committee'] is False and M.make_cfg(env={'MONTHLY_COMMITTEE': 'true'})['committee'] is True and 'committee' in MJ.BRAIN_STUDY_FLAGS
    assert 'NOT RUN' in MJ._committee(None, None, 0, None, M.make_cfg(env={'MONTHLY_COMMITTEE': 'true'}), 0.0, None, print, None)


def test_coinsel_committee_stage_runs_end_to_end_on_the_tiny_world(world, tmp_path, monkeypatch):
    import committee as CM
    import rmodel_research as RM
    raw = world['raw']
    monkeypatch.setattr(RM, 'CHECK_MIN_ROWS', 2)
    monkeypatch.setattr(S1, 'N_WINDOWS', 2)
    monkeypatch.setattr(S1, 'MIN_FIT_TRADES', 10)
    monkeypatch.setattr(CM, 'GROUPS', ((7, 11, 13), (17, 19, 23)))
    monkeypatch.setattr(CM, 'T_SEEDS', (7, 11))
    monkeypatch.setattr(CM, 'MIN_CHANGED', 1)
    end = int(max(a[-1, 0] for a in raw.values()))
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, committee=True, brain_test_unpinned=True, pseries_fut_source=(list(raw), lambda s: raw.get(s)),
                  batch2=False, stability_windows=0, stop_slip_r=0.03, end_ms=end)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=StoreS3(), notify=lambda t: None, log=lambda *a: None)
    d = r['digest']
    assert 'SEED COMMITTEE AND HELD-OUT THRESHOLD (report only' in d, d[-3000:]
    for s in ('C1 VERDICT: IMPROVEMENT', 'C1 VERDICT: RISK REDUCTION', 'C2 COMMITTEE, MEAN (report only)', 'T HELD-OUT THRESHOLD', 'signal rate per month', 'threshold per fold', 'control signals kept'):
        assert s in d, (s, d[d.index('SEED COMMITTEE'):][:6000])
    assert d.count('VERDICT: IMPROVEMENT') == 1 and 'C2 VERDICT' not in d and 'T VERDICT' not in d
    assert 'last test hour 20' in d and 'tier rows' in d
