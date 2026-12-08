"""A39 drift detector, feature part: reference choice (package vs self), the shared bin rule, PSI, NaN share, the 3-day alert rule, the report lines,
the bot hook (copy before the NaN filter, off by default) and the import keeping feature_ref.json. No network."""
import ast
import inspect
import json
import os
import random
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import challenger_pack as CP
import config
import drift
import drift_features as DF
import feature_ref as FR

FEATS = ['f1', 'f2', 'f3', 'f4']
T0 = datetime(2026, 12, 1, 0, 5)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    os.makedirs(config.DATA_DIR)
    DF.reset_cache()
    yield
    DF.reset_cache()


def _ref_json(rng, features=FEATS, gain=None):
    X = rng.normal(size=(2000, len(features)))
    ref = FR.build(X, np.arange(len(X)), features)
    if gain:
        ref['gain_top'] = {'L': [dict(name=n, gain=1.0) for n in gain]}
    return json.dumps(ref).encode()


def _model_dir(tmp_path, rng, **k):
    d = tmp_path / 'model'
    d.mkdir(exist_ok=True)
    (d / 'feature_ref.json').write_bytes(_ref_json(rng, **k))
    return str(d)


def _hours(days, n_rows, rng, shift=0.0, nan_col=None, nan_frac=0.0, mdir=None, start=T0, top=('f1', 'f2', 'f3')):
    for h in range(days * 24):
        v = rng.normal(loc=shift, size=(n_rows, len(FEATS)))
        if nan_col is not None:
            v[: int(n_rows * nan_frac), nan_col] = np.nan
        assert DF.note_hour(v, FEATS, 'v1', mdir, list(top), now=start + timedelta(hours=h), rng=random.Random(h))


# ---------------------------------------------------------------- reference

def test_package_reference_is_used_and_binned_with_the_shared_rule(tmp_path):
    rng = np.random.default_rng(1)
    mdir = _model_dir(tmp_path, rng)
    v = np.array([[0.0, 1.0, -1.0, 5.0], [np.nan, 0.0, 0.0, 0.0]])
    assert DF.note_hour(v, FEATS, 'v1', mdir, [], now=T0)
    d = json.load(open(os.path.join(config.DATA_DIR, 'drift_features.json')))
    assert d['ref_src'] == 'package' and d['res'] is None
    edges = json.loads((tmp_path / 'model' / 'feature_ref.json').read_bytes())['features'][0]['edges']
    c = d['days']['2026-12-01']['f1']
    assert c == {'n': 2, 'nan': 1, 'bins': list(np.bincount(FR.bin_of(edges, [0.0]), minlength=10))}


def test_invalid_package_reference_falls_back_to_building(tmp_path):
    rng = np.random.default_rng(2)
    mdir = _model_dir(tmp_path, rng, features=['f1', 'f2', 'f3', 'other'])        # does not match the model's features
    assert DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', mdir, [], now=T0)
    assert DF.evaluate(T0)['ref_src'] == 'building'
    assert DF.package_ref(str(tmp_path / 'nope'), FEATS) is None and DF.package_ref(None, FEATS) is None


def test_self_reference_freezes_after_30_days_then_psi_is_computed():
    rng = np.random.default_rng(3)
    _hours(29, 6, rng)
    r = DF.evaluate(T0 + timedelta(days=29, hours=1))
    assert r['verdict'] == DF.THIN and r['ref_src'] == 'building' and r['reason'] == 'building:29/30'
    _hours(2, 6, rng, start=T0 + timedelta(days=29))
    d = DF._load()
    assert d['ref_src'] == 'self' and d['res'] is None and all(len(x['edges']) == 9 for x in d['ref']['features'])
    _hours(7, 6, rng, start=T0 + timedelta(days=31))
    r = DF.evaluate(T0 + timedelta(days=38))
    assert r['ref_src'] == 'self' and r['verdict'] == DF.OK and len(r['top_psi']) == 4 and all(p < 0.1 for _, p in r['top_psi'])


def test_reservoir_is_bounded():
    rng = np.random.default_rng(4)
    _hours(3, 20, rng)
    d = DF._load()
    assert all(len(d['res'][f]) == DF.RES_K for f in FEATS) and d['res_seen'] == 3 * 24 * 20


def test_a_new_model_version_starts_again(tmp_path):
    rng = np.random.default_rng(5)
    mdir = _model_dir(tmp_path, rng)
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', mdir, [], now=T0)
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v2', None, [], now=T0 + timedelta(hours=1))
    d = DF._load()
    assert d['version'] == 'v2' and d['ref_src'] == 'building' and sum(c['n'] for c in d['days']['2026-12-01'].values()) == 20


def test_shape_mismatch_and_garbage_never_raise():
    assert DF.note_hour(np.zeros((3, 2)), FEATS, 'v1', None, []) is False
    assert DF.note_hour('nonsense', FEATS, 'v1', None, []) is False
    assert DF.evaluate()['verdict'] == DF.THIN


# ---------------------------------------------------------------- statistics + verdicts

def test_psi_basics():
    share = [0.1] * 10
    assert DF.psi([10] * 10, share) == pytest.approx(0.0)
    assert DF.psi([0] * 10, share) is None and DF.psi([1] * 10, None) is None
    assert DF.psi([100] + [0] * 9, share) > 1.0


def test_sustained_shift_in_3_top_features_for_3_days_is_an_alert(tmp_path):
    rng = np.random.default_rng(6)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'f3'])
    _hours(7, 10, rng, shift=1.5, mdir=mdir)
    end = T0 + timedelta(days=7)
    r1 = DF.evaluate(end - timedelta(days=2))
    assert r1['verdict'] == DF.WARN and set(r1['large_top']) == {'f1', 'f2', 'f3'}       # large today, not yet 3 days in a row
    DF.evaluate(end - timedelta(days=1))
    r3 = DF.evaluate(end)
    assert r3['verdict'] == DF.ALERT and r3['reason'] == 'psi' and r3['top_psi'][0][1] > 0.25


def test_no_shift_is_ok_and_few_rows_is_not_enough(tmp_path):
    rng = np.random.default_rng(7)
    mdir = _model_dir(tmp_path, rng, gain=['f1'])
    DF.note_hour(rng.normal(size=(10, 4)), FEATS, 'v1', mdir, [], now=T0)
    assert DF.evaluate(T0)['verdict'] == DF.THIN and DF.evaluate(T0)['reason'] == 'few_rows'
    _hours(3, 10, rng, mdir=mdir)
    assert DF.evaluate(T0 + timedelta(days=3))['verdict'] == DF.OK


def test_nan_over_5_percent_yesterday_is_an_alert_even_while_building():
    rng = np.random.default_rng(8)
    _hours(1, 20, rng, nan_col=2, nan_frac=0.1)
    r = DF.evaluate(T0 + timedelta(days=1))
    assert r['verdict'] == DF.ALERT and r['nan_bad'] == [('f3', 0.1)] and r['ref_src'] == 'building'


# ---------------------------------------------------------------- drift report / send

def _fe(verdict, **k):
    return dict(dict(verdict=verdict, ref_src='package', top_psi=[('f1', 0.31), ('f2', 0.12)], nan_bad=[], large_top=[], reason=''), **k)


def test_report_lines_exact():
    assert drift._feature_lines(_fe(DF.OK)) == ['✅ توزيع المدخلات (المرجع من بيانات التدريب): أعلى PSI آخر 7 أيام: f1 0.31، f2 0.12']
    assert drift._feature_lines(_fe(DF.WARN, large_top=['f1'], reason='psi_today'))[1] == \
        '⚠️ تغيّر كبير النهارده في: f1 (التنبيه لو استمر 3 أيام في 3 مدخلات)'
    a = drift._feature_lines(_fe(DF.ALERT, large_top=['f1', 'f2', 'f3'], reason='psi', ref_src='self'))
    assert a == ['🚨 توزيع المدخلات (المرجع أول 30 يوم حي): أعلى PSI آخر 7 أيام: f1 0.31، f2 0.12',
                 '🚨 تغيّر كبير (PSI > 0.25) في 3 من أهم المدخلات 3 أيام ورا بعض: f1، f2، f3']
    assert drift._feature_lines(_fe(DF.THIN, ref_src='building', top_psi=[], reason='building:4/30')) == \
        ['⏳ توزيع المدخلات: مفيش مرجع من التدريب - بنبني مرجع من البيانات الحية (يوم 4/30).']
    assert drift._feature_lines(_fe(DF.ALERT, ref_src='building', top_psi=[], reason='building:4/30', nan_bad=[('f3', 0.1)]))[1] == \
        '🚨 قيم ناقصة (NaN) أكتر من 5% امبارح: f3 10.0% - غالبا مشكلة في مصدر البيانات.'
    assert drift._feature_lines(_fe(DF.THIN, ref_src=None, top_psi=[], reason='no_data')) == ['⏳ توزيع المدخلات: لسه مفيش بيانات.']
    assert drift._feature_lines(_fe(DF.THIN, top_psi=[], reason='few_rows')) == ['⏳ توزيع المدخلات: صفوف قليلة لسه (محتاج 300 في آخر 7 أيام).']


def test_a_new_feature_alert_is_loud_once(monkeypatch):
    sent = []
    monkeypatch.setattr(drift.telegram, 'send_long', lambda t, **k: sent.append('loud') or [1])

    class _Q:
        def __enter__(self):
            sent.append('quiet-on')

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(drift.telegram, 'quiet', lambda: _Q())
    rep = {'at': '2026-12-08T00:40:00', 'books': [], 'error': None, 'features': _fe(DF.ALERT, reason='psi', large_top=['f1', 'f2', 'f3'])}
    drift._send(rep, True, {})
    drift._send(rep, True, {'features': DF.ALERT})
    assert sent == ['loud', 'quiet-on', 'loud']
    assert '🚨 تراجع مؤكد' in drift.report_text(rep)


def test_run_carries_features_into_LAST(monkeypatch):
    monkeypatch.setattr(drift, 'live_rs', lambda st: ([], []))
    monkeypatch.setattr(drift, 'shadow_books', lambda: [])
    monkeypatch.setattr(drift, '_live_entry', lambda: None)
    monkeypatch.setattr(DF, 'evaluate', lambda now=None: _fe(DF.WARN, top_psi=[('f1', float('inf'))]))
    rep = drift.run({}, now=datetime(2026, 12, 8, 0, 40))
    assert rep['features']['verdict'] == DF.WARN
    assert drift.LAST['features'] == {'verdict': DF.WARN, 'ref_src': 'package', 'top_psi': [['f1', None]]}


def test_module_is_read_only_and_offline():
    tree = ast.parse(inspect.getsource(DF))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'execution', 'binance_live_execution', 'binance_execution', 'binance_account', 'binance', 'account_sync', 'journal', 'trades',
                           'requests', 'registry', 's3sigv4', 'telegram', 'bot'}, imported
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not {i for i in idents if 'order' in i.lower() or 'cancel' in i.lower() or 'promote' in i.lower()}
    assert not idents & {'save', '_safe_save', 'set_mode', 'force_manual', 'STATE'}


# ---------------------------------------------------------------- bot hook + import

class _B:
    def __init__(self, g):
        self.g = g

    def feature_importance(self, importance_type='gain'):
        return np.asarray(self.g, dtype=float)


class _M:
    features = FEATS
    model_version = 'v1'
    dir = None
    mL = _B([5, 0, 1, 2])
    mS = _B([0, 9, 0, 0])


def test_bot_hook_is_off_by_default_and_copies_before_the_nan_filter(monkeypatch):
    import bot
    calls = []

    class _T:
        def __init__(self, target, args, **k):
            self.args = args

        def start(self):
            calls.append(self.args)
    monkeypatch.setattr(bot.threading, 'Thread', _T)
    monkeypatch.setattr(bot, 'MODEL', _M())
    X = pd.DataFrame({'f1': [1.0, np.nan], 'f2': [2.0, 3.0], 'f3': [0.0, 0.0], 'f4': [1.0, 1.0], 'extra': ['a', 'b']})
    assert config.DRIFT_ENABLED is False
    bot._drift_features_hook(X)
    assert calls == []
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    bot._drift_features_hook(X)
    vals, feats, ver, mdir, top = calls[0]
    assert vals.shape == (2, 4) and np.isnan(vals[1, 0]) and feats == FEATS and ver == 'v1' and top == ['f1', 'f4', 'f3', 'f2']
    vals[0, 0] = 99.0
    assert X['f1'].iloc[0] == 1.0                                  # a copy: nothing is shared with the cycle
    monkeypatch.setattr(bot, 'MODEL', None)
    bot._drift_features_hook(X)                                    # never raises


def test_import_keeps_only_a_validated_feature_ref(tmp_path):
    base = {n: b'x' for n in ('model_L.txt', 'model_S.txt', 'meta.json', 'wf.json', 'wf_report.txt')}
    d1 = CP.write_artifacts({'files': dict(base, **{'feature_ref.json': b'{}'}), 'feature_ref': {'schema': 1}}, str(tmp_path / 'a'))
    assert os.path.isfile(os.path.join(d1, 'feature_ref.json'))
    d2 = CP.write_artifacts({'files': dict(base, **{'feature_ref.json': b'{}'}), 'feature_ref': None}, str(tmp_path / 'b'))     # malformed: dropped by spot_pack
    d3 = CP.write_artifacts({'files': dict(base)}, str(tmp_path / 'c'))                                                           # futures / old package
    assert not os.path.exists(os.path.join(d2, 'feature_ref.json')) and not os.path.exists(os.path.join(d3, 'feature_ref.json'))
