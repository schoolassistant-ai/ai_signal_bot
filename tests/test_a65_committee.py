"""A65: the seed committee - shadow books C1/C2 (SHADOW_COMMITTEE) and the live C1 filter (LIVE_COMMITTEE_C1). No network, no lightgbm (fake members)."""
import ast
import json
import os

import numpy as np
import pandas as pd
import pytest

import bot
import config
import registry as R
import shadow as S
import shadow_committee as SC
import shadow_report as SR
from shadow_helpers import T0, make_X, make_ctx

REAL_MEMBER = SC._Member                                  # the fixture below swaps in a fake; this test needs the real loader
FOR = '2026-10-30 17:00:00'
FEATS = ['f1', 'f2']
SYMS = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'DDDUSDT']


# ---------------------------------------------------------------- fakes
class FakeMember:
    """Stands in for _Member. TABLE[seed] = (pL list, pS list, thrL, thrS) per frame row, or a callable(X)."""
    TABLE = {}
    BROKEN = set()

    def __init__(self, d, seed):
        if int(seed) in FakeMember.BROKEN:
            raise SC.CommitteeError('member_files_missing')
        self.seed = int(seed)
        self.meta = {'trained_at': FOR}
        self.features = FEATS
        self.sha = {'model_L.txt': 'a' * 64}
        pl, ps, self.thrL, self.thrS = FakeMember.TABLE[self.seed]
        self._pl, self._ps = pl, ps

    def predict(self, X):
        return np.asarray(self._pl, float)[:len(X)], np.asarray(self._ps, float)[:len(X)]


@pytest.fixture(autouse=True)
def fake_members(monkeypatch):
    monkeypatch.setattr(SC, '_Member', FakeMember)
    FakeMember.TABLE = {11: ([0.5, 0.5, 0.1, 0.5], [0.0, 0.0, 0.0, 0.0], 0.3, 0.3), 13: ([0.5, 0.2, 0.5, 0.5], [0.0, 0.0, 0.0, 0.0], 0.3, 0.3)}
    FakeMember.BROKEN = set()
    SC.clear_cache()
    monkeypatch.setattr(config, 'SHADOW_COMMITTEE', True)
    yield
    SC.clear_cache()


def _member_dirs(tmp_path, seeds=(11, 13), trained_at=FOR):
    out = {}
    for sd in seeds:
        d = tmp_path / f'src{sd}'
        d.mkdir()
        for fn in ('model_L.txt', 'model_S.txt'):
            (d / fn).write_text(f'x{sd}')
        (d / 'meta.json').write_text(json.dumps({'features': FEATS, 'thr_L': 0.3, 'thr_S': 0.3, 'trained_at': trained_at, 'feature_set': 'base'}))
        out[sd] = str(d)
    return out


def _reg(tmp_path, register=True):
    reg = R.Registry(str(tmp_path / 'reg'))
    if register:
        reg.register_committee('committee-g1', FOR, _member_dirs(tmp_path))
    return reg


# ---------------------------------------------------------------- purity: it can not place an order
def test_committee_module_imports_nothing_that_can_trade_or_talk():
    src = open(SC.__file__, encoding='utf-8').read()
    names = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            names |= {a.name.split('.')[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names.add((n.module or '').split('.')[0])
    assert names <= {'hashlib', 'json', 'logging', 'os', 'threading', 'numpy', 'pandas', 'lightgbm'}, names
    for word in ('execution', 'telegram', 'binance', 'requests', 'trades', 'place_order', 'new_order'):
        assert word not in {n.id for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Name)}


def test_flags_default_off():
    src = open(config.__file__, encoding='utf-8').read()
    assert "_b('SHADOW_COMMITTEE', False)" in src and "_b('LIVE_COMMITTEE_C1', False)" in src


# ---------------------------------------------------------------- the rules
def _frame(pl, ps, thr=0.3):
    X = make_X(SYMS[:len(pl)], pL=0.5)
    X['pL'], X['pS'] = pl, ps
    X['eL'], X['eS'] = X['pL'] - thr, X['pS'] - thr
    X['edge'] = X[['eL', 'eS']].max(axis=1)
    X['side'] = np.where(X.eL >= X.eS, 'LONG', 'SHORT')
    return X


def test_c1_needs_every_member_c2_needs_the_mean():
    X = _frame([0.5, 0.5, 0.5, 0.5], [0.0] * 4)
    sc = [(np.array([0.5, 0.5, 0.1, 0.5]), np.zeros(4), 0.3, 0.3), (np.array([0.5, 0.2, 0.5, 0.5]), np.zeros(4), 0.3, 0.3)]
    f = SC.committee_frames(X, sc)
    assert (f['C1']['edge'] > 0).tolist() == [True, False, False, True]            # coins 2 and 3 each have one dissenter
    assert (f['C2']['edge'] > 0).tolist() == [True, True, True, True]               # mean(p) 0.4 >= mean(thr) 0.3
    assert f['C1'].loc[0, 'side'] == 'LONG'
    assert f['C1'].loc[0, 'edge'] == pytest.approx(0.2)                              # mean(p - thr)
    assert f['C1'].loc[0, 'pL'] - f['C1'].loc[0, 'eL'] == pytest.approx(0.3)        # shadow's thr = p - e is the mean threshold


def test_side_is_the_larger_relative_margin_and_long_wins_a_tie():
    X = _frame([0.6], [0.6])
    X['eL'], X['eS'] = 0.6 - 0.3, 0.6 - 0.3
    sc = [(np.array([0.6]), np.array([0.6]), 0.3, 0.3)]
    f = SC.committee_frames(X, sc)
    assert f['C1'].loc[0, 'side'] == 'LONG'
    sc = [(np.array([0.6]), np.array([0.9]), 0.3, 0.3)]
    f = SC.committee_frames(X, sc)
    assert f['C1'].loc[0, 'side'] == 'SHORT' and f['C1'].loc[0, 'edge'] > 0


def test_live_mask_checks_the_champions_own_side_only():
    X = _frame([0.5, 0.0], [0.0, 0.5])
    sc = [(np.array([0.5, 0.9]), np.array([0.9, 0.2]), 0.3, 0.3)]                      # coin 0 LONG: p_L 0.5 ok; coin 1 SHORT: p_S 0.2 < thr
    assert SC.live_mask(X, sc).tolist() == [True, False]


def test_agreement_counts_champion_candidates_only():
    X = _frame([0.5, 0.5, 0.1, 0.0], [0.0] * 4)
    sc = [(np.array([0.5, 0.2, 0.9, 0.9]), np.zeros(4), 0.3, 0.3)]
    valid = (X['edge'] > 0).to_numpy()
    assert SC.agreement(X, valid, sc) == (2, 1)


# ---------------------------------------------------------------- the registry slot
def test_register_committee_validates_and_takes_one_slot(tmp_path):
    reg = _reg(tmp_path)
    e = reg.active_committee()
    assert e['id'] == 'committee-g1' and [m.get('role') or m['seed'] for m in e['members']] == ['champion', 11, 13] and e['status'] == 'challenger'
    assert len(reg.challengers()) == 1
    assert os.path.isfile(tmp_path / 'reg' / 'committee-g1' / 'm11' / 'model_L.txt')
    (tmp_path / 'more').mkdir()
    with pytest.raises(R.RegistryError):                                                   # one committee at a time
        reg.register_committee('committee-g2', FOR, _member_dirs(tmp_path / 'more'))
    (tmp_path / 'other').mkdir()
    with pytest.raises(R.RegistryError):                                                   # members of another fit are refused
        R.Registry(str(tmp_path / 'reg2')).register_committee('c', 'other-fit', _member_dirs(tmp_path / 'other'))
    with pytest.raises(R.RegistryError):
        reg.swap_champion('committee-g1')


def test_a_committee_is_never_listed_for_promotion(tmp_path, monkeypatch):
    reg = _reg(tmp_path)
    monkeypatch.setattr(bot, '_promo_registry', lambda: reg)
    assert bot._promo_challenger_ids() == []


# ---------------------------------------------------------------- the shadow books
def _runner(tmp_path, reg):
    return S.Runner(reg, root=str(tmp_path / 'shadow'), budget_s=5.0, fail_limit=3, max_rss_mb=0)


def _ctx(trained_at=FOR, hour=0, **kw):
    lc = T0 + pd.Timedelta(hours=hour)
    X = _frame([0.5, 0.5, 0.5, 0.5], [0.0] * 4)
    X['time'] = lc
    ctx, sink = make_ctx(SYMS, last_closed=lc, X=X, **kw)
    ctx['champion_trained_at'] = trained_at
    return ctx, sink


def test_flag_on_scores_both_books_and_records_members_and_agreement(tmp_path, caplog):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    ctx, _ = _ctx()
    with caplog.at_level('INFO', logger='shadow'):
        out = rn.run_hour(ctx)
    assert out['books']['committee-g1__C1'] == 'ok' and out['books']['committee-g1__C2'] == 'ok'
    c1 = json.load(open(tmp_path / 'shadow' / 'committee-g1__C1' / 'state.json', encoding='utf-8'))
    c2 = json.load(open(tmp_path / 'shadow' / 'committee-g1__C2' / 'state.json', encoding='utf-8'))
    assert sorted(c1['members']) == ['11', '13'] and c1['first_t']
    assert sorted(o['symbol'] for o in c1['open']) == ['AAAUSDT', 'DDDUSDT']                  # all three agree only on coins 0 and 3
    assert sorted(o['symbol'] for o in c2['open']) == SYMS                                      # mean rule: all four
    assert c1['agree'][0][1:] == [4, 2]
    assert all(o['book'] == 'committee-g1__C1' and o['exit_plan'] == 'CURRENT' for o in c1['open'])
    assert any("2 of the champion's 4" in r.getMessage() for r in caplog.records)
    assert os.path.exists(tmp_path / 'shadow' / 'champion' / 'state.json')


def test_flag_off_the_committee_entry_is_neither_scored_nor_suspended(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_COMMITTEE', False)
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    for h in range(4):
        out = rn.run_hour(_ctx(hour=h)[0])
        assert set(out['books']) == {'champion'}
    assert reg.get('committee-g1')['status'] == 'challenger'
    assert not os.path.exists(tmp_path / 'shadow' / 'committee-g1__C1')


def test_stale_members_record_a_gap_and_the_entry_is_suspended_after_three_hours(tmp_path):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    for h in range(3):
        out = rn.run_hour(_ctx(trained_at='2027-01-02 17:00:00', hour=h)[0])
        assert out['books']['committee-g1__C1'] == 'fail:members_stale'
    assert reg.get('committee-g1')['status'] == 'suspended'
    assert reg.active_committee() is None


def test_a_broken_member_never_breaks_the_champion_book(tmp_path):
    FakeMember.BROKEN = {13}
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    out = rn.run_hour(_ctx()[0])
    assert out['books']['champion'] == 'ok' and out['books']['committee-g1__C1'].startswith('fail:')


def test_second_run_of_the_same_hour_is_idempotent(tmp_path):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    ctx, _ = _ctx()
    rn.run_hour(ctx)
    out = rn.run_hour(_ctx()[0])
    assert out['books']['committee-g1__C1'] == 'idempotent'


# ---------------------------------------------------------------- /shadow: counts only
def test_shadow_text_shows_counts_only_for_the_committee(tmp_path):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    for h in range(3):
        rn.run_hour(_ctx(hour=h)[0])
    data = SR.collect(str(tmp_path / 'shadow'), reg)
    txt = SR.shadow_text(data)
    assert 'لجنة C1' in txt and 'لجنة C2' in txt and 'عدد بس' in txt and 'PREREG_FORWARD_COMMITTEE' in txt
    cm_lines = [ln for ln in txt.splitlines() if 'لجنة C' in ln and 'عدد بس -' in ln]
    assert len(cm_lines) == 2
    for ln in cm_lines:
        assert 'متوسط' not in ln and 'الفرق' not in ln and 'R' not in ln.replace('UTC', '')
    assert 'committee-g1' not in SR.daily_line(data)
    assert data['pairs'] == []                                                           # no comparison lines for the committee books


def test_a_committee_book_never_raises_the_champions_rate_band_alert(tmp_path, monkeypatch):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    rn.run_hour(_ctx()[0])
    alerts = []
    monkeypatch.setattr(rn, '_alert', lambda book, kind, *a, **k: alerts.append((book, kind)))
    monkeypatch.setattr(rn, '_save', lambda *a, **k: None)
    st = {'rate': {'last_rate': 0.013, 'drift': True}}
    for kind in ('C1', 'C2'):
        rn._after(f'committee-g1__{kind}', st, {'last_closed': T0}, ['drift'])
    assert alerts == [] and not reg.get('committee-g1').get('flags', {}).get('drift')
    reg.set_flag('committee-g1', 'drift', True)                                       # a flag stored before A69 is ignored by the report
    data = SR.collect(str(tmp_path / 'shadow'), reg)
    assert [r['drift'] for r in data['books'] if r.get('committee')] == [False, False]
    assert SR.DRIFT_NOTE not in SR.shadow_text(data)
    rn._after('champion', st, {'last_closed': T0}, ['drift'])                            # the champion keeps its alert
    assert alerts == [('champion', 'drift')]


def test_member_probabilities_are_logged_once_per_champion_candidate(tmp_path):
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    rn.run_hour(_ctx()[0])
    rn.run_hour(_ctx()[0])                                                              # same hour again: no duplicate lines
    with open(tmp_path / 'shadow' / 'committee-g1' / 'members.jsonl', encoding='utf-8') as f:
        rows = [json.loads(ln) for ln in f]
    assert sorted(r['symbol'] for r in rows) == SYMS and len({r['id'] for r in rows}) == 4
    assert all([m['seed'] for m in r['members']] == [7, 11, 13] and r['side'] in ('LONG', 'SHORT') for r in rows)
    assert all(r['confirmed'] == all(m['p'] >= m['thr'] for m in r['members'][1:]) for r in rows)
    assert sum(r['confirmed'] for r in rows) == 2                                        # = the hour's agreement count


def test_a_failing_member_log_never_fails_the_books(tmp_path, monkeypatch):
    monkeypatch.setattr(SC, 'candidate_rows', lambda *a, **k: 1 / 0)
    reg = _reg(tmp_path)
    rn = _runner(tmp_path, reg)
    out = rn.run_hour(_ctx()[0])
    assert out['books']['committee-g1__C1'] == 'ok' and out['books']['committee-g1__C2'] == 'ok'
    assert not os.path.exists(tmp_path / 'shadow' / 'committee-g1' / 'members.jsonl')


# ---------------------------------------------------------------- the live C1 filter
class _FakeReg:
    def __init__(self, entry, root):
        self._e, self.root = entry, root

    def active_committee(self):
        return self._e


@pytest.fixture
def live(tmp_path, monkeypatch):
    reg = _reg(tmp_path)
    monkeypatch.setattr(bot, '_promo_registry', lambda: reg)
    monkeypatch.setattr(bot.MODEL, 'meta', {'trained_at': FOR}, raising=False)
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, *a, **k: sent.append(text))
    bot._COMMITTEE_ALERT['since'] = None
    X = _frame([0.5, 0.5, 0.5, 0.5], [0.0] * 4)
    cand = X.sort_values('edge', ascending=False)
    return dict(reg=reg, sent=sent, X=X, cand=cand, mp=monkeypatch)


def test_live_flag_off_returns_the_same_object_and_touches_nothing(live, monkeypatch):
    monkeypatch.setattr(config, 'LIVE_COMMITTEE_C1', False)
    monkeypatch.setattr(bot, '_promo_registry', lambda: (_ for _ in ()).throw(AssertionError('registry read with the flag off')))
    assert bot._committee_c1_filter(live['X'], live['cand'], T0) is live['cand']


def test_live_filter_keeps_only_confirmed_candidates_in_the_champions_order(live, monkeypatch, caplog):
    monkeypatch.setattr(config, 'LIVE_COMMITTEE_C1', True)
    with caplog.at_level('INFO', logger='bot'):
        out = bot._committee_c1_filter(live['X'], live['cand'], T0)
    assert out.symbol.tolist() == [s for s in live['cand'].symbol if s in ('AAAUSDT', 'DDDUSDT')]
    assert set(out.index) <= set(live['cand'].index)                                      # it never adds a candidate
    assert live['sent'] == []
    assert any('2 confirmed' in r.getMessage() and 'BBBUSDT(LONG)' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize('problem', ['no_entry', 'stale', 'broken_member', 'suspended'])
def test_live_filter_fails_safe_to_the_champions_candidates_with_one_alert(live, monkeypatch, problem):
    monkeypatch.setattr(config, 'LIVE_COMMITTEE_C1', True)
    if problem == 'no_entry':
        monkeypatch.setattr(bot, '_promo_registry', lambda: _FakeReg(None, str(live['reg'].root)))
    elif problem == 'stale':
        monkeypatch.setattr(bot.MODEL, 'meta', {'trained_at': '2027-01-02 17:00:00'}, raising=False)
    elif problem == 'broken_member':
        FakeMember.BROKEN = {11}
    else:
        live['reg'].set_status('committee-g1', 'suspended', by='human')
        monkeypatch.setattr(bot, '_promo_registry', lambda: _FakeReg(dict(live['reg'].get('committee-g1')), str(live['reg'].root)))
    for _ in range(3):                                                                     # three hours in a row: ALL candidates every time, ONE alert
        out = bot._committee_c1_filter(live['X'], live['cand'], T0)
        assert out is live['cand'] and len(out) == 4
    import time
    for _ in range(50):
        if live['sent']:
            break
        time.sleep(0.02)
    assert len(live['sent']) == 1


def test_live_alert_comes_again_after_24_hours_and_recovery_resets_it(live, monkeypatch):
    monkeypatch.setattr(config, 'LIVE_COMMITTEE_C1', True)
    FakeMember.BROKEN = {11}
    bot._committee_c1_filter(live['X'], live['cand'], T0)
    bot._COMMITTEE_ALERT['since'] -= 90000
    bot._committee_c1_filter(live['X'], live['cand'], T0)
    import time
    for _ in range(50):
        if len(live['sent']) == 2:
            break
        time.sleep(0.02)
    assert len(live['sent']) == 2
    FakeMember.BROKEN = set()
    SC.clear_cache()
    assert len(bot._committee_c1_filter(live['X'], live['cand'], T0)) == 2
    assert bot._COMMITTEE_ALERT['since'] is None


def test_live_filter_is_called_once_in_the_cycle_right_after_the_candidates_are_built():
    src = open(bot.__file__, encoding='utf-8').read()
    assert src.count('cand = _committee_c1_filter(X, cand, last_closed)') == 1
    i, j = src.index("sort_values('edge', ascending=False)"), src.index('cand = _committee_c1_filter(')
    assert 0 < j - i < 400
    assert src.index('cand_edges = [float(x)') > j


def test_real_lightgbm_member_loads_scores_and_hashes_its_files(tmp_path):
    import lightgbm as lgb
    rng = np.random.default_rng(1)
    Xtr = pd.DataFrame({'f1': rng.normal(size=300), 'f2': rng.normal(size=300)})
    d = tmp_path / 'real'
    d.mkdir()
    for fn, y in (('model_L.txt', Xtr.f1 > 0), ('model_S.txt', Xtr.f2 > 0)):
        lgb.train({'objective': 'binary', 'verbose': -1, 'num_leaves': 4}, lgb.Dataset(Xtr, y.astype(int)), num_boost_round=5).save_model(str(d / fn))
    (d / 'meta.json').write_text(json.dumps({'features': FEATS, 'thr_L': 0.6, 'thr_S': 0.7, 'trained_at': FOR}))
    m = REAL_MEMBER(str(d), 11)
    pL, pS = m.predict(Xtr.assign(extra=1.0).head(10))
    assert pL.shape == (10,) and np.isfinite(pL).all() and (m.thrL, m.thrS) == (0.6, 0.7)
    assert sorted(m.sha) == ['meta.json', 'model_L.txt', 'model_S.txt'] and all(len(v) == 64 for v in m.sha.values())
    with pytest.raises(SC.CommitteeError):
        m.predict(Xtr[['f1']])                                                             # a missing feature is an error, never a silent default
    (d / 'meta.json').write_text(json.dumps({'features': FEATS, 'thr_L': float('nan'), 'thr_S': 0.7, 'trained_at': FOR}))
    with pytest.raises(SC.CommitteeError):
        REAL_MEMBER(str(d), 11)


def test_register_tool_is_a_dry_run_until_write(tmp_path, capsys):
    sys_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools')
    import importlib.util
    spec = importlib.util.spec_from_file_location('register_committee_tool', os.path.join(sys_path, 'register_committee.py'))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    dirs = _member_dirs(tmp_path)
    args = ['--for-trained-at', FOR, '--root', str(tmp_path / 'reg'), '--member', f'11={dirs[11]}', '--member', f'13={dirs[13]}']
    assert tool.main(args) == 0 and 'DRY RUN' in capsys.readouterr().out
    assert R.Registry(str(tmp_path / 'reg')).active_committee() is None
    assert tool.main(args + ['--write']) == 0 and 'Restart the bot' in capsys.readouterr().out
    assert R.Registry(str(tmp_path / 'reg')).active_committee()['id'] == 'committee-g1'


def test_an_ordinary_challenger_id_cannot_collide_with_a_committee_book_id(tmp_path):
    reg = R.Registry(str(tmp_path / 'r'))
    with pytest.raises(R.RegistryError):
        reg.register(dict(id='x__C1', type='entry', kind='spot', wf={'embargo_hours': 99, 'purged': True}))


def test_both_committee_flags_are_in_flags_and_the_live_one_defaults_off():
    assert 'SHADOW_COMMITTEE' in config.FEATURE_FLAGS and 'LIVE_COMMITTEE_C1' in config.FEATURE_FLAGS
    rows = {n: (v, src) for n, v, src in config.effective_flags()}
    assert 'LIVE_COMMITTEE_C1' in rows and 'SHADOW_COMMITTEE' in rows
    if not os.environ.get('LIVE_COMMITTEE_C1'):
        assert rows['LIVE_COMMITTEE_C1'] == ('false', 'default')
