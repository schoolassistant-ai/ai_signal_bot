"""A39 drift detector, feature part: reference choice (package vs self), the shared bin rule (float32 like the trainer), PSI over complete days, the
non-overlapping 3-day rule without market-wide features, the NaN rule (dropped coins, vs the reference share), the report lines, the bot hook and the
import keeping feature_ref.json. No network."""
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

FEATS = ['f1', 'f2', 'f3', 'btc_r']
T0 = datetime(2026, 12, 1, 0, 5)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'data'))
    os.makedirs(config.DATA_DIR)
    DF.reset_cache()
    yield
    DF.reset_cache()


def _ref_json(rng, features=FEATS, gain=None, nan_col=None):
    X = rng.normal(size=(2000, len(features)))
    if nan_col is not None:
        X[:200, nan_col] = np.nan                                      # 10 % NaN in training
    ref = FR.build(X, np.arange(len(X)), features)
    if gain:
        ref['gain_top'] = {'L': [dict(name=n, gain=1.0) for n in gain]}
    return json.dumps(ref).encode()


def _model_dir(tmp_path, rng, name='model', **k):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    (d / 'feature_ref.json').write_bytes(_ref_json(rng, **k))
    return str(d)


def _hours(days, n_rows, rng, shift=None, nan_col=None, nan_frac=0.0, mdir=None, start=T0, top=('f1', 'f2', 'f3'), **kw):
    for h in range(days * 24):
        v = rng.normal(size=(n_rows, len(FEATS)))
        if shift:
            for j, s in shift.items():
                v[:, j] += s
        if nan_col is not None:
            v[: int(n_rows * nan_frac), nan_col] = np.nan
        assert DF.note_hour(v, FEATS, 'v1', mdir, list(top), now=start + timedelta(hours=h), rng=random.Random(h), **kw)


# ---------------------------------------------------------------- reference

def test_package_reference_is_used_and_binned_with_the_shared_rule(tmp_path):
    rng = np.random.default_rng(1)
    mdir = _model_dir(tmp_path, rng)
    v = np.array([[0.0, 1.0, -1.0, 5.0], [np.nan, 0.0, 0.0, 0.0]])
    assert DF.note_hour(v, FEATS, 'v1', mdir, [], now=T0)
    d = json.load(open(os.path.join(config.DATA_DIR, 'drift_features.json')))
    assert d['ref_src'] == 'package' and d['res'] is None
    edges = json.loads((tmp_path / 'model' / 'feature_ref.json').read_bytes())['features'][0]['edges']
    assert d['days']['2026-12-01']['f1'] == {'n': 2, 'nan': 1, 'bins': list(np.bincount(FR.bin_of(edges, [0.0]), minlength=10))}


def test_package_reference_bins_and_counts_nan_only_on_the_train_coins(tmp_path):
    rng = np.random.default_rng(11)
    mdir = _model_dir(tmp_path, rng)
    v = np.array([[0.0] * 4, [1.0] * 4, [np.nan] * 4])
    DF.note_hour(v, FEATS, 'v1', mdir, [], train_mask=[True, False, False], now=T0)
    c = DF._load()['days']['2026-12-01']['f1']
    assert sum(c['bins']) == 1 and c['n'] == 1 and c['nan'] == 0                # only the train row: the NaN row is a scanned coin
    DF.note_hour(v, FEATS, 'v1', mdir, [], train_mask=[False, False, True], dropped_nan={'rows': 5, 'f1': 5, 't:rows': 1, 't:f1': 1}, now=T0)
    c = DF._load()['days']['2026-12-01']['f1']
    assert c['n'] == 1 + 1 + 1 and c['nan'] == 0 + 1 + 1


def test_invalid_package_reference_falls_back_to_building_and_a_later_valid_one_is_picked_up(tmp_path):
    rng = np.random.default_rng(2)
    mdir = _model_dir(tmp_path, rng, features=['f1', 'f2', 'f3', 'other'])        # does not match the model's features
    assert DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', mdir, [], now=T0)
    assert DF.evaluate(T0)['ref_src'] == 'building'
    assert DF.package_ref(str(tmp_path / 'nope'), FEATS) is None and DF.package_ref(None, FEATS) is None
    _model_dir(tmp_path, rng)                                                       # the valid reference appears for the same model
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', mdir, [], now=T0 + timedelta(hours=1))
    d = DF._load()
    assert d['ref_src'] == 'package' and d['res'] is None


def test_self_reference_freezes_after_30_days_then_psi_is_computed():
    rng = np.random.default_rng(3)
    _hours(29, 6, rng)
    r = DF.evaluate(T0 + timedelta(days=29, hours=1))
    assert r['verdict'] == DF.THIN and r['ref_src'] == 'building' and r['reason'] == 'building:29/30'
    _hours(2, 6, rng, start=T0 + timedelta(days=29))
    d = DF._load()
    assert d['ref_src'] == 'self' and d['res'] is None and all(len(x['edges']) == 9 for x in d['ref']['features'])
    _hours(8, 6, rng, start=T0 + timedelta(days=31))
    r = DF.evaluate(T0 + timedelta(days=39))
    assert r['ref_src'] == 'self' and r['verdict'] == DF.OK and len(r['top_psi']) == 4 and all(p < 0.1 for _, p in r['top_psi'])


def test_a_feature_without_values_does_not_block_the_freeze():
    rng = np.random.default_rng(31)
    _hours(31, 6, rng, nan_col=3, nan_frac=1.0)
    d = DF._load()
    assert d['ref_src'] == 'self' and d['ref']['features'][3]['edges'] is None and d['ref']['features'][0]['edges'] is not None


def test_reservoir_is_bounded():
    rng = np.random.default_rng(4)
    _hours(3, 20, rng)
    d = DF._load()
    assert all(len(d['res'][f]) == DF.RES_K for f in FEATS) and d['res_seen'] == 3 * 24 * 20


def test_a_new_model_version_or_directory_starts_again(tmp_path):
    rng = np.random.default_rng(5)
    mdir = _model_dir(tmp_path, rng)
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', mdir, [], now=T0)
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', None, [], now=T0 + timedelta(hours=1))     # same date+tag, another model directory
    d = DF._load()
    assert d['ref_src'] == 'building' and sum(c['n'] for c in d['days']['2026-12-01'].values()) == 20
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v2', None, [], now=T0 + timedelta(hours=2))
    assert DF._load()['key'] == 'v2|'


def test_shape_mismatch_garbage_a_busy_lock_and_a_foreign_file_never_raise():
    assert DF.note_hour(np.zeros((3, 2)), FEATS, 'v1', None, []) is False
    assert DF.note_hour('nonsense', FEATS, 'v1', None, []) is False
    assert DF.note_hour(np.zeros((3, 4)), FEATS, 'v1', None, [], train_mask=[True]) is False
    assert DF.evaluate()['verdict'] == DF.THIN
    with DF._LOCK:
        assert DF.note_hour(np.zeros((3, 4)), FEATS, 'v1', None, []) is False                    # a stalled note never piles up threads
    with open(os.path.join(config.DATA_DIR, 'drift_features.json'), 'w') as f:
        json.dump({'version': 'old'}, f)
    DF.reset_cache()
    assert DF._load() is None
    assert DF.note_hour(np.zeros((3, 4)), FEATS, 'v1', None, [], now=T0) is True


# ---------------------------------------------------------------- statistics + verdicts

def test_psi_basics():
    share = [0.1] * 10
    assert DF.psi([10] * 10, share) == pytest.approx(0.0)
    assert DF.psi([0] * 10, share) is None and DF.psi([1] * 10, None) is None
    assert DF.psi([100] + [0] * 9, share) > 1.0


def test_only_complete_days_count_so_the_hour_of_the_run_does_not_matter(tmp_path):
    rng = np.random.default_rng(12)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'f3'])
    _hours(8, 10, rng, mdir=mdir)
    day8 = T0.replace(hour=0, minute=0) + timedelta(days=8)
    DF.note_hour(rng.normal(loc=5.0, size=(50, 4)), FEATS, 'v1', mdir, [], now=day8 + timedelta(minutes=5))    # a wild partial today
    a = DF.evaluate(day8 + timedelta(minutes=40))
    b = DF.evaluate(day8 + timedelta(hours=18))
    assert a == b and a['verdict'] == DF.OK


def test_a_shift_in_3_top_coin_features_on_3_separate_days_is_a_quiet_warn_until_calibrated(tmp_path, monkeypatch):
    rng = np.random.default_rng(6)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'f3'])
    _hours(4, 20, rng, shift={0: 1.5, 1: 1.5, 2: 1.5}, mdir=mdir)
    end = T0.replace(hour=0, minute=0) + timedelta(days=4, minutes=40)
    r2 = DF.evaluate(end - timedelta(days=2))
    assert r2['verdict'] == DF.WARN and r2['reason'] == 'psi_day' and set(r2['large_top']) == {'f1', 'f2', 'f3'}
    r = DF.evaluate(end)
    assert r['verdict'] == DF.WARN and r['reason'] == 'psi' and set(r['large_top']) == {'f1', 'f2', 'f3'} and r['top_psi'][0][1] > 0.25
    monkeypatch.setattr(DF, 'PSI_LOUD', True)
    assert DF.evaluate(end)['verdict'] == DF.ALERT


def test_market_wide_features_never_count_toward_the_rule(tmp_path):
    rng = np.random.default_rng(7)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'btc_r'])
    _hours(4, 20, rng, shift={0: 1.5, 1: 1.5, 3: 3.0}, mdir=mdir)
    r = DF.evaluate(T0.replace(hour=0, minute=0) + timedelta(days=4, minutes=40))
    assert r['reason'] == 'psi_day' and r['large_top'] == ['f1', 'f2'] and r['top_psi'][0][0] == 'btc_r'


def test_one_extreme_day_does_not_make_3_days(tmp_path):
    rng = np.random.default_rng(8)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'f3'])
    _hours(3, 20, rng, mdir=mdir)
    _hours(1, 20, rng, shift={0: 4.0, 1: 4.0, 2: 4.0}, mdir=mdir, start=T0 + timedelta(days=3))
    _hours(2, 20, rng, mdir=mdir, start=T0 + timedelta(days=4))
    r = DF.evaluate(T0.replace(hour=0, minute=0) + timedelta(days=6, minutes=40))
    assert r['reason'] == '' and r['verdict'] == DF.OK and r['top_psi'][0][1] > 0.1   # the 7-day number still shows it, the rule does not fire


def test_few_rows_is_not_enough(tmp_path):
    rng = np.random.default_rng(9)
    mdir = _model_dir(tmp_path, rng, gain=['f1'])
    DF.note_hour(rng.normal(size=(10, 4)), FEATS, 'v1', mdir, [], now=T0)
    r = DF.evaluate(T0 + timedelta(days=1))
    assert r['verdict'] == DF.THIN and r['reason'] == 'few_rows'


def test_nan_from_dropped_coins_is_an_alert_even_while_building():
    rng = np.random.default_rng(10)
    _hours(1, 20, rng, dropped_nan={'rows': 4, 'f3': 4})             # 4 of 24 coins dropped each hour for a NaN f3: 16.7 %
    r = DF.evaluate(T0 + timedelta(days=1))
    assert r['verdict'] == DF.ALERT and r['nan_bad'] == [('f3', 0.1667)] and r['ref_src'] == 'building'


def test_nan_is_measured_against_the_reference_share(tmp_path):
    rng = np.random.default_rng(13)
    mdir = _model_dir(tmp_path, rng, gain=['f1'], nan_col=2)                     # f3 is 10 % NaN in training
    _hours(1, 20, rng, nan_col=2, nan_frac=0.1, mdir=mdir)
    assert DF.evaluate(T0 + timedelta(days=1))['nan_bad'] == []
    DF.reset_cache()
    os.remove(os.path.join(config.DATA_DIR, 'drift_features.json'))
    _hours(1, 20, rng, nan_col=2, nan_frac=0.2, mdir=mdir)
    assert DF.evaluate(T0 + timedelta(days=1))['nan_bad'] == [('f3', 0.1)]


# ---------------------------------------------------------------- drift report / send

def _fe(verdict, **k):
    return dict(dict(verdict=verdict, ref_src='package', top_psi=[('f1', 0.31), ('f2', 0.12)], nan_bad=[], large_top=[], reason=''), **k)


def test_report_lines_exact():
    assert drift._feature_lines(_fe(DF.OK)) == ['✅ توزيع المدخلات (المرجع من بيانات التدريب): أعلى PSI آخر 7 أيام كاملة: f1 0.31، f2 0.12']
    assert drift._feature_lines(_fe(DF.WARN, large_top=['f1'], reason='psi_day'))[1] == \
        '⚠️ تغيّر كبير امبارح في: f1 (التنبيه لو استمر 3 أيام في 3 مدخلات)'
    assert drift._feature_lines(_fe(DF.WARN, large_top=['f1', 'f2', 'f3'], reason='psi', ref_src='self')) == \
        ['⚠️ توزيع المدخلات (المرجع أول 30 يوم حي): أعلى PSI آخر 7 أيام كاملة: f1 0.31، f2 0.12',
         '⚠️ تغيّر كبير (PSI > 0.25) في 3 من أهم المدخلات 3 أيام ورا بعض: f1، f2، f3 (القاعدة لسه مش متعايرة - للمتابعة بس)']
    assert drift._feature_lines(_fe(DF.THIN, ref_src='building', top_psi=[], reason='building:4/30')) == \
        ['⏳ توزيع المدخلات: مفيش مرجع من التدريب - بنبني مرجع من البيانات الحية (يوم 4/30).']
    assert drift._feature_lines(_fe(DF.ALERT, ref_src='building', top_psi=[], reason='building:4/30', nan_bad=[('f3', 0.1)]))[1] == \
        '🚨 قيم ناقصة (NaN) امبارح أكتر من المرجع بـ 5 نقط: f3 +10.0% - غالبا مشكلة في مصدر البيانات.'
    assert drift._feature_lines(_fe(DF.THIN, ref_src=None, top_psi=[], reason='no_data')) == ['⏳ توزيع المدخلات: لسه مفيش بيانات.']
    assert drift._feature_lines(_fe(DF.THIN, top_psi=[], reason='few_rows')) == ['⏳ توزيع المدخلات: صفوف قليلة لسه (محتاج 300 في آخر 7 أيام كاملة).']
    assert drift._feature_lines(_fe(DF.THIN, ref_src=None, top_psi=[], reason='error')) == ['❌ توزيع المدخلات: الفحص ما كملش (خطأ في الحساب - شوف اللوج).']


def test_a_new_nan_alert_is_loud_once_and_a_psi_warn_is_quiet(monkeypatch):
    sent = []
    monkeypatch.setattr(drift.telegram, 'send_long', lambda t, **k: sent.append('send') or [1])

    class _Q:
        def __enter__(self):
            sent.append('quiet')

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(drift.telegram, 'quiet', lambda: _Q())
    rep = {'at': '2026-12-08T00:40:00', 'books': [], 'error': None, 'features': _fe(DF.ALERT, reason='nan', nan_bad=[('f3', 0.1)])}
    drift._send(rep, True, {})
    drift._send(rep, True, {'features': DF.ALERT})
    warn = {'at': '2026-12-08T00:40:00', 'books': [], 'error': None, 'features': _fe(DF.WARN, reason='psi', large_top=['f1', 'f2', 'f3'])}
    drift._send(warn, True, {})
    assert sent == ['send', 'quiet', 'send', 'quiet', 'send']
    assert '🚨 تراجع مؤكد' in drift.report_text(rep) and '🚨 تراجع مؤكد' not in drift.report_text(warn)


def test_features_verdict_is_saved_even_when_the_books_errored(monkeypatch):
    monkeypatch.setattr(drift, 'live_rs', lambda st: (_ for _ in ()).throw(RuntimeError('x')))
    monkeypatch.setattr(DF, 'evaluate', lambda now=None: _fe(DF.ALERT, reason='nan', nan_bad=[('f3', 0.1)]))
    monkeypatch.setattr(drift.telegram, 'send_long', lambda t, **k: [1])
    rep = drift.run_and_send({}, daily=True, now=datetime(2026, 12, 8, 0, 40), day='2026-12-08')
    assert rep['error'] == 'RuntimeError' and drift._load_state()['verdicts'] == {'features': DF.ALERT}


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


def test_bot_hook_is_off_by_default_copies_casts_and_masks(monkeypatch):
    import bot
    calls = []

    class _T:
        def __init__(self, target, args, kwargs=None, **k):
            self.args, self.kwargs = args, kwargs

        def start(self):
            calls.append((self.args, self.kwargs))
    monkeypatch.setattr(bot.threading, 'Thread', _T)
    monkeypatch.setattr(bot, 'MODEL', _M())
    X = pd.DataFrame({'f1': [np.log1p(3.0), np.nan], 'f2': [2.0, 3.0], 'f3': [0.0, 0.0], 'btc_r': [1.0, 1.0], 'symbol': ['AUSDT', 'BUSDT']})
    assert config.DRIFT_ENABLED is False
    bot._drift_features_hook(X, ['BUSDT'], {'rows': 1, 'f2': 1})
    assert calls == []
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    bot._drift_features_hook(X, ['BUSDT'], {'rows': 1, 'f2': 1})
    (vals, feats, ver, mdir, top), kw = calls[0]
    assert vals.shape == (2, 4) and np.isnan(vals[1, 0]) and feats == FEATS and ver == 'v1' and top == ['f1', 'btc_r', 'f3', 'f2']
    assert vals[0, 0] == float(np.float32(np.log1p(3.0)))                   # float32 like the trainer's matrix
    assert list(kw['train_mask']) == [False, True] and kw['dropped_nan'] == {'rows': 1, 'f2': 1}
    vals[0, 0] = 99.0
    assert X['f1'].iloc[0] == np.log1p(3.0)                                 # a copy: nothing is shared with the cycle
    monkeypatch.setattr(bot, 'MODEL', None)
    bot._drift_features_hook(X)                                            # never raises


def test_dropped_coin_counter():
    import bot
    acc = {'rows': 0}
    bot._drift_note_dropped(acc, pd.DataFrame({'a': [np.nan], 'b': [1.0]}), ['a', 'b'])
    bot._drift_note_dropped(acc, pd.DataFrame({'a': [np.nan], 'b': [np.nan]}), ['a', 'b'], True)
    bot._drift_note_dropped(acc, 'garbage', ['a'])                         # never raises
    assert acc == {'rows': 2, 'a': 2, 'b': 1, 't:rows': 1, 't:a': 1, 't:b': 1}


def test_import_keeps_only_a_validated_feature_ref(tmp_path):
    base = {n: b'x' for n in ('model_L.txt', 'model_S.txt', 'meta.json', 'wf.json', 'wf_report.txt')}
    d1 = CP.write_artifacts({'files': dict(base, **{'feature_ref.json': b'{}'}), 'feature_ref': {'schema': 1}}, str(tmp_path / 'a'))
    assert os.path.isfile(os.path.join(d1, 'feature_ref.json'))
    d2 = CP.write_artifacts({'files': dict(base, **{'feature_ref.json': b'{}'}), 'feature_ref': None}, str(tmp_path / 'b'))     # malformed: dropped by spot_pack
    d3 = CP.write_artifacts({'files': dict(base)}, str(tmp_path / 'c'))                                                           # futures / old package
    assert not os.path.exists(os.path.join(d2, 'feature_ref.json')) and not os.path.exists(os.path.join(d3, 'feature_ref.json'))


def test_a_package_ref_arriving_after_the_self_freeze_clears_the_old_bins(tmp_path):
    rng = np.random.default_rng(20)
    _hours(32, 6, rng, mdir=str(tmp_path / 'model'))
    d = DF._load()
    assert d['ref_src'] == 'self' and any(sum(c['bins']) for c in d['days'][max(d['days'])].values())
    _model_dir(tmp_path, rng)
    DF.note_hour(rng.normal(size=(5, 4)), FEATS, 'v1', str(tmp_path / 'model'), [], now=T0 + timedelta(days=32, hours=1))
    d = DF._load()
    today = (T0 + timedelta(days=32)).date().isoformat()
    assert d['ref_src'] == 'package'
    assert all(sum(c['bins']) == 0 for k, day in d['days'].items() if k != today for c in day.values())
    assert d['hours'][today] == 1 and all(h == 0 for k, h in d['hours'].items() if k != today)


def test_a_partial_day_does_not_count(tmp_path):
    rng = np.random.default_rng(21)
    mdir = _model_dir(tmp_path, rng, gain=['f1', 'f2', 'f3'])
    _hours(3, 20, rng, shift={0: 1.5, 1: 1.5, 2: 1.5}, mdir=mdir)
    d = DF._load()
    d['hours'][(T0 + timedelta(days=1)).date().isoformat()] = 12                 # e.g. the bot was down half that day
    r = DF.evaluate(T0.replace(hour=0, minute=0) + timedelta(days=3, minutes=40))
    assert r['reason'] == 'psi_day' and r['verdict'] == DF.WARN                  # not 'psi': only 2 of the last 3 days are complete
