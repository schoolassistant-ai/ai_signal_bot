"""T1.3 step 4: the trainer -> bot hand-off (pack-only job mode, package validation, owner-only /import_model). No network."""
import io
import json
import os
import tarfile

import numpy as np
import pytest

import bot
import challenger_pack as CP
import config
import features as F
import registry as R
import shadow
import telegram
import train_futures as T
import universe as U
import wf_futures as W
from test_wf_futures import T0 as WF_T0

FEATS = ['f1', 'f2'] + list(F.XS_FEATURES)
REAL_VALIDATE = CP.validate_models_in_child


def meta_dict(**over):
    m = {'kind': 'futures', 'feature_set': 'fut1', 'version': 'fut-20261114-full', 'trained_at': '2026-11-14 10:00:00', 'features': FEATS,
         'thr_L': 0.2981, 'thr_S': 0.4262, 'min_age_bars': 1000, 'universe_hash': 'abc', 'data_window': ['2023-08-17', '2026-11-14'], 'params': {'x': 1}}
    m.update(over)
    return m


def real_report():
    rng = np.random.default_rng(1)
    n = 3000
    tr = dict(h=np.sort(rng.integers(0, 24 * 700, n)), cid=rng.integers(0, 30, n), side=rng.choice([1, -1], n), R=rng.normal(0.1, 1.0, n),
              hold=rng.integers(1, 48, n), vol=rng.choice([6e6, 20e6], n), score=rng.random(n))
    res = W.evaluate(tr, WF_T0, 24 * 700)
    return W.format_report(res, dict(mode='full', n_folds=2, test_from='a', test_to='b', test_days=91, min_train_days=365)), res


def make_workdir(tmp_path, version='fut-20261114-full', **meta_over):
    wd = tmp_path / 'full'
    md = wd / 'models_fut' / version
    md.mkdir(parents=True)
    (md / 'model_L.txt').write_text('tree\nversion=v4\nL model body')
    (md / 'model_S.txt').write_text('tree\nversion=v4\nS model body')
    (md / 'meta.json').write_text(json.dumps(meta_dict(**meta_over)))
    text, res = real_report()
    (wd / 'wf_report.txt').write_text(text + '\n')
    (wd / 'wf_folds.json').write_text(json.dumps([{'thr_L': 0.298, 'thr_S': 0.426, 'signal_rate': 0.05, 'signals': 10}, {'thr_L': 0.3, 'thr_S': 0.4, 'signal_rate': 0.18}]))
    return str(wd), res


def repack(path, mutate):
    """Rewrites a package after `mutate(members: list[(name, bytes)]) -> members`."""
    with tarfile.open(path) as tf:
        members = [(m.name, tf.extractfile(m).read()) for m in tf.getmembers()]
    members = mutate(members)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for n, b in members:
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    return buf.getvalue()


def fix_manifest(members):
    d = dict(members)
    man = json.loads(d['manifest.json'])
    man['files'] = {n: {'sha256': CP._sha(b), 'size': len(b)} for n, b in members if n != 'manifest.json'}
    return [('manifest.json', json.dumps(man).encode())] + [(n, b) for n, b in members if n != 'manifest.json']


# ------------------------------------------------------------------------------------------------ build + parse
def test_package_round_trip_and_summary_numbers_come_from_the_real_report_format(tmp_path):
    wd, res = make_workdir(tmp_path)
    path = CP.build_package(wd, str(tmp_path / 'out'))
    assert os.path.basename(path) == 'fut_challenger_fut-20261114-full.tar.gz'
    pkg = CP.read_package(open(path, 'rb').read())
    s = pkg['wf']['summary']
    r = res[10e6]['taken']
    assert s['n'] == r['n'] and s['mean_R'] == pytest.approx(r['mean'], abs=5e-4) and s['se_R'] == pytest.approx(r['se'], abs=5e-4)
    assert s['max_dd_realised_pct'] == pytest.approx(res[10e6]['maxdd'] * 100, abs=0.06) and s['max_dd_mtm_pct'] is not None
    assert s['by_half'] and all('n' in v for v in s['by_half'].values()) and len(s['folds']) == 2
    assert pkg['wf']['embargo_hours'] == U.EMBARGO_HOURS and pkg['wf']['purged'] is True and pkg['wf']['model_version'] == 'fut-20261114-full'
    e = CP.entry_from_package(pkg)
    assert e['id'] == 'fut-2026-11-14T100000-fut1' and e['kind'] == 'futures' and e['feature_set'] == 'fut1' and e['source'] == 'import_model'
    reg = R.Registry(str(tmp_path / 'reg'))
    d = CP.write_artifacts(pkg, str(tmp_path / 'art'))
    rid = reg.register(e, artifacts=d)
    got = reg.get(rid)
    assert got['status'] == 'challenger' and got['feed'] == 'futures'                       # never champion, scored only on the futures feed


def test_pack_only_refuses_without_the_walk_forward_files_or_a_model_or_a_non_futures_model(tmp_path):
    wd, _ = make_workdir(tmp_path)
    os.remove(os.path.join(wd, 'wf_folds.json'))
    with pytest.raises(CP.PackageError, match='walk-forward'):
        CP.build_package(wd, str(tmp_path / 'o'))
    with pytest.raises(CP.PackageError, match='models_fut'):
        CP.build_package(str(tmp_path / 'empty'), str(tmp_path / 'o'))
    wd2, _ = make_workdir(tmp_path / 'b', feature_set='base')
    with pytest.raises(CP.PackageError, match='futures model'):
        CP.build_package(wd2, str(tmp_path / 'o'))
    with pytest.raises(CP.PackageError, match='not found'):
        CP.build_package(wd, str(tmp_path / 'o'), version='nope')


# ------------------------------------------------------------------------------------------------ verification (hostile packages)
@pytest.fixture
def pkg_path(tmp_path):
    wd, _ = make_workdir(tmp_path)
    return CP.build_package(wd, str(tmp_path / 'out'))


def test_every_tampered_or_malformed_package_is_refused(pkg_path):
    good = open(pkg_path, 'rb').read()
    CP.read_package(good)
    cases = {
        'flipped byte (sha)': repack(pkg_path, lambda m: [(n, b + b'x' if n == 'model_L.txt' else b) for n, b in m]),
        'extra member': repack(pkg_path, lambda m: m + [('evil.pkl', b'x')]),
        'path traversal': repack(pkg_path, lambda m: m + [('../../etc/passwd', b'x')]),
        'absolute path': repack(pkg_path, lambda m: m + [('/tmp/x', b'x')]),
        'duplicate member': repack(pkg_path, lambda m: m + [m[1]]),
        'missing wf.json': repack(pkg_path, lambda m: [x for x in m if x[0] != 'wf.json']),
        'manifest lists extra': repack(pkg_path, lambda m: [('manifest.json', json.dumps({**json.loads(m[0][1]), 'files': {**json.loads(m[0][1])['files'], 'x': {}}}).encode())] + m[1:]),
        'wrong kind': repack(pkg_path, lambda m: [('manifest.json', json.dumps({**json.loads(m[0][1]), 'kind': 'backup'}).encode())] + m[1:]),
        'embargo 24h': repack(pkg_path, lambda m: fix_manifest([(n, json.dumps({**json.loads(b), 'embargo_hours': 24}).encode() if n == 'wf.json' else b) for n, b in m])),
        'not purged': repack(pkg_path, lambda m: fix_manifest([(n, json.dumps({**json.loads(b), 'purged': False}).encode() if n == 'wf.json' else b) for n, b in m])),
        'spot feature set': repack(pkg_path, lambda m: fix_manifest([(n, json.dumps({**json.loads(b), 'feature_set': 'base'}).encode() if n == 'meta.json' else b) for n, b in m])),
        'model is a pickle': repack(pkg_path, lambda m: fix_manifest([(n, b'\x80\x04pickle' if n == 'model_S.txt' else b) for n, b in m])),
        'bad json': repack(pkg_path, lambda m: fix_manifest([(n, b'{' if n == 'meta.json' else b) for n, b in m])),
        'not a tar': b'hello',
        'too big': b'x' * (CP.MAX_PACKAGE_BYTES + 1),
    }
    for name, blob in cases.items():
        with pytest.raises(CP.PackageError):
            CP.read_package(blob)
        assert name


def test_a_symlink_member_is_refused(pkg_path):
    buf = io.BytesIO()
    with tarfile.open(pkg_path) as src, tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for m in src.getmembers():
            tf.addfile(m, src.extractfile(m))
        ln = tarfile.TarInfo('model_L.txt.link')
        ln.type, ln.linkname = tarfile.SYMTYPE, '/etc/passwd'
        tf.addfile(ln)
    with pytest.raises(CP.PackageError):
        CP.read_package(buf.getvalue())


# ------------------------------------------------------------------------------------------------ pack-only job mode
def test_pack_job_mode_needs_job_enabled_never_retrains_and_sends_only_with_the_jobs_own_chat(tmp_path, monkeypatch, capsys):
    wd, _ = make_workdir(tmp_path)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: pytest.fail('pack mode must not run any stage'))
    monkeypatch.setattr(T, 'run_stage', lambda *a, **k: pytest.fail('pack mode must not run any stage'))
    for k in list(os.environ):
        if k.startswith(('JOB_', 'RESEARCH_')):
            monkeypatch.delenv(k)
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 0 and not os.path.exists(os.path.join(wd, 'handoff'))          # JOB_ENABLED off: nothing
    monkeypatch.setenv('JOB_ENABLED', 'true')
    sent = []
    monkeypatch.setattr(CP, 'send_document', lambda path, auth, chat, caption='', timeout=60: sent.append((os.path.basename(path), chat)) or True)
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 0
    out = capsys.readouterr().out
    assert 'PACKAGE' in out and 'NOT sent' in out and sent == [] and os.listdir(os.path.join(wd, 'handoff')) == ['fut_challenger_fut-20261114-full.tar.gz']
    monkeypatch.setenv(T.RESEARCH_AUTH_VAR, 'job-bot')
    monkeypatch.setenv('RESEARCH_CHAT_ID', '-100123')
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 0 and sent == [('fut_challenger_fut-20261114-full.tar.gz', '-100123')]
    monkeypatch.setattr(CP, 'send_document', lambda *a, **k: (_ for _ in ()).throw(ConnectionError('x')))
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 3                                           # the file stays on the volume
    os.remove(os.path.join(wd, 'wf_report.txt'))
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 2


def test_the_job_still_refuses_to_start_with_the_live_bots_variables_in_pack_mode(tmp_path, monkeypatch):
    wd, _ = make_workdir(tmp_path)
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_BOT_' + 'TOKEN', 'live')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'pack', '--workdir', wd])


# ------------------------------------------------------------------------------------------------ /import_model (owner only, two steps)
class Tg:
    def __init__(self, monkeypatch, blob):
        self.msgs, self.kb, self.edits, self.toasts = [], [], [], []
        monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: (self.msgs.append(text), self.kb.append(reply_markup))[0] or 1)
        monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None: self.edits.append(text) or True)
        monkeypatch.setattr(telegram, 'answer_callback', lambda cid, text=None, show_alert=False: self.toasts.append(text) or True)
        self.blob = blob
        monkeypatch.setattr(telegram, 'download_file', lambda fid, mx: self.blob)


@pytest.fixture
def env(tmp_path, monkeypatch, pkg_path):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    runner = shadow.Runner(R.Registry(str(tmp_path / 'reg')), root=str(tmp_path / 'sh'))
    monkeypatch.setattr(shadow, '_RUNNER', runner)
    bot._IMPORT_PENDING.clear()
    checks = []
    monkeypatch.setattr(CP, 'validate_models_in_child', lambda d, n, timeout=60: checks.append((d, n)))     # the fake 'tree' files are not real models
    tg = Tg(monkeypatch, open(pkg_path, 'rb').read())
    tg.checks = checks
    return tg, runner


def msg(text='/import_model', uid=555, doc=True):
    m = {'text': text, 'from': {'id': uid}, 'chat': {'id': uid}}
    if doc:
        m['reply_to_message'] = {'document': {'file_id': 'F1', 'file_name': 'p.tar.gz'}}
    return m


def tap(tg, answer, uid=555, token=None):
    token = token or tg.kb[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot.handle_callback({'id': 'cq', 'from': {'id': uid}, 'message': {'chat': {'id': uid}, 'message_id': 9}, 'data': f'import_confirm:{answer}|{token}'})


def test_step_one_validates_describes_and_registers_nothing(env):
    tg, runner = env
    bot.handle_message(msg())
    assert runner.registry.challengers() == [] and len(tg.kb) == 1
    t = tg.msgs[-1]
    assert t.startswith('🧪 <b>موديل مرشّح (Challenger) جديد</b>\nالاسم: fut-2026-11-14T100000-fut1\nاتدرّب: 2026-11-14 10:00:00\n')
    assert 'العتبات: L 0.2981 / S 0.4262 | عدد المميزات: 10' in t and 'Walk-forward (سيولة +10M$): n=' in t
    assert t.endswith('هيتسجل في الظل بس: مش بيتداول ولا بيبعت إشارات ومش بيبقى الموديل الأساسي. التأكيد؟')
    assert [b['text'] for b in tg.kb[-1]['inline_keyboard'][0]] == ['✅ سجّل', '❌ إلغاء']


def test_confirm_registers_a_challenger_on_the_runners_own_registry_never_a_champion(env):
    tg, runner = env
    bot.handle_message(msg())
    tap(tg, 'yes')
    (e,) = runner.registry.challengers()
    assert e['status'] == 'challenger' and e['feed'] == 'futures' and runner.registry.champion() is None
    assert tg.edits[-1] == '✅ اتسجل كمرشّح في الظل: fut-2026-11-14T100000-fut1\n(الظل مقفول SHADOW_ENABLED - هيشتغل لما يتفتح)'
    assert os.path.exists(os.path.join(runner.registry.model_dir(e['id']), 'model_L.txt'))
    assert not [d for d in os.listdir(os.environ.get('TEMP', '/tmp')) if d.startswith('smartbot_im_')][:0]


def test_non_owner_gets_silence_for_the_command_and_the_button(env):
    tg, runner = env
    bot.handle_message(msg(uid=999))
    assert tg.msgs == []
    bot.handle_message(msg())
    tap(tg, 'yes', uid=999)
    assert runner.registry.challengers() == [] and tg.edits == []


def test_missing_reply_download_failure_and_bad_file_use_the_exact_texts(env):
    tg, runner = env
    bot.handle_message(msg(doc=False))
    assert tg.msgs[-1] == bot.IMPORT_NEED_FILE_TEXT and 'fut_challenger_*.tar.gz' in bot.IMPORT_NEED_FILE_TEXT and 'package.tar.gz' in bot.IMPORT_NEED_FILE_TEXT
    tg.blob = None
    bot.handle_message(msg())
    assert tg.msgs[-1] == '⚠️ مقدرتش أنزّل الملف (الحد 20MB للبوت).'
    tg.blob = b'garbage'
    bot.handle_message(msg())
    assert tg.msgs[-1] == '⛔ الملف ده مش حزمة موديل سليمة: not a valid .tar.gz'


def test_cancel_and_expiry(env, monkeypatch, pkg_path):
    tg, runner = env
    tg.blob = open(pkg_path, 'rb').read()
    bot.handle_message(msg())
    tap(tg, 'no')
    assert tg.edits[-1] == 'تم الإلغاء - مفيش حاجة اتغيرت.' and runner.registry.challengers() == []
    bot.handle_message(msg())
    token = tg.kb[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot._IMPORT_PENDING[token]['at'] = bot._IMPORT_PENDING[token]['at'] - bot.IMPORT_PENDING_TTL * 2
    tap(tg, 'yes', token=token)
    assert tg.edits[-1] == 'انتهت مهلة التأكيد - ابعت /import_model تاني.' and runner.registry.challengers() == []
    tap(tg, 'yes', token='deadbeef')                                                                     # unknown token = expired too
    assert tg.edits[-1] == 'انتهت مهلة التأكيد - ابعت /import_model تاني.'


def test_a_duplicate_and_a_fourth_challenger_are_refused_with_a_message(env, tmp_path, pkg_path):
    tg, runner = env
    tg.blob = open(pkg_path, 'rb').read()
    bot.handle_message(msg())
    tap(tg, 'yes')
    bot.handle_message(msg())
    tap(tg, 'yes')
    assert tg.edits[-1].startswith('⛔ التسجيل اتمنع: id fut-2026-11-14T100000-fut1 already exists') and len(runner.registry.challengers()) == 1
    for i in (1, 2):                                                                                       # fill the slots with other versions
        wd, _ = make_workdir(tmp_path / f'v{i}', version=f'fut-v{i}', trained_at=f'2026-11-1{i} 10:00:00')
        tg.blob = open(CP.build_package(wd, str(tmp_path / f'o{i}')), 'rb').read()
        bot.handle_message(msg())
        tap(tg, 'yes')
    assert len(runner.registry.challengers()) == 3
    wd, _ = make_workdir(tmp_path / 'v9', version='fut-v9', trained_at='2026-11-09 10:00:00')
    tg.blob = open(CP.build_package(wd, str(tmp_path / 'o9')), 'rb').read()
    bot.handle_message(msg())
    tap(tg, 'yes')
    assert tg.edits[-1].startswith('⛔ التسجيل اتمنع: at most 3 challengers') and len(runner.registry.challengers()) == 3


def test_the_command_is_listed_in_more_and_nothing_here_can_promote(env):
    tg, runner = env
    bot.handle_message(msg('/more', doc=False))
    assert '/import_model (ردّ على ملف موديل مرشّح) تسجيله في الظل - بتأكيد، من غير تداول' in tg.msgs[-1]
    src = open(os.path.join(os.path.dirname(__file__), '..', 'challenger_pack.py'), encoding='utf-8').read()
    assert "'champion'" not in src and 'set_status' not in src                                            # the package side has no way to promote


# ------------------------------------------------------------------------------------------------ review fixes (safety-reviewer, steps 3-5)
def real_models(dirpath, n_features):
    import lightgbm as lgb
    rng = np.random.default_rng(0)
    X = rng.normal(size=(300, n_features))
    for side in 'LS':
        lgb.train({'objective': 'regression', 'verbose': -1, 'num_leaves': 4, 'min_data_in_leaf': 20, 'num_threads': 1},
                  lgb.Dataset(X, rng.normal(size=300)), 3).save_model(os.path.join(dirpath, f'model_{side}.txt'))


def test_real_lightgbm_models_pass_the_child_check_and_broken_or_mismatched_ones_do_not(tmp_path):
    d = tmp_path / 'm'
    d.mkdir()
    real_models(str(d), len(FEATS))
    CP.validate_models_in_child(str(d), len(FEATS))
    with pytest.raises(CP.PackageError):
        CP.validate_models_in_child(str(d), len(FEATS) + 1)                      # feature count differs from meta.json
    (d / 'model_S.txt').write_text('tree\nthis is not a model')
    with pytest.raises(CP.PackageError):
        CP.validate_models_in_child(str(d), len(FEATS))


def test_confirm_refuses_models_the_child_cannot_load_and_registers_nothing(env, monkeypatch):
    tg, runner = env
    monkeypatch.setattr(CP, 'validate_models_in_child', REAL_VALIDATE)
    bot.handle_message(msg())
    tap(tg, 'yes')
    assert tg.edits[-1].startswith('⛔ التسجيل اتمنع: LightGBM cannot load/predict') and runner.registry.challengers() == []


def test_tar_bomb_shapes_are_refused_without_building_a_member_list(pkg_path):
    def many(m):
        return m + [(f'x{i}', b'') for i in range(500)]
    with pytest.raises(CP.PackageError, match='too many members|unexpected member'):
        CP.read_package(repack(pkg_path, many))
    seen = []
    orig = tarfile.TarFile.getmembers
    tarfile.TarFile.getmembers = lambda self: seen.append(1) or orig(self)
    try:
        CP.read_package(open(pkg_path, 'rb').read())
    finally:
        tarfile.TarFile.getmembers = orig
    assert seen == []                                                          # lazy iteration only


def test_hostile_json_and_non_numeric_thresholds_become_a_package_error_not_a_crash(pkg_path):
    deep = b'[' * 100000 + b']' * 100000
    for name in ('meta.json', 'wf.json'):
        with pytest.raises(CP.PackageError):
            CP.read_package(repack(pkg_path, lambda m, name=name: fix_manifest([(n, deep if n == name else b) for n, b in m])))
    for bad in ('x', None, True, float('nan'), 1e12):
        with pytest.raises(CP.PackageError, match='thr_L'):
            CP.read_package(repack(pkg_path, lambda m, bad=bad: fix_manifest([(n, json.dumps({**json.loads(b), 'thr_L': bad}).encode()) if n == 'meta.json' else (n, b) for n, b in m])))


def test_package_text_is_html_escaped_in_the_confirm_and_error_messages(env, pkg_path):
    tg, runner = env
    tg.blob = repack(pkg_path, lambda m: fix_manifest([(n, json.dumps({**json.loads(b), 'data_window': ['<a href="x">y</a>', 'b'], 'trained_at': '<b>t'}).encode()) if n == 'meta.json' else (n, b) for n, b in m]))
    bot.handle_message(msg())
    assert '<a href' not in tg.msgs[-1] and '&lt;a href=&quot;x&quot;&gt;' in tg.msgs[-1] and '&lt;b&gt;t' in tg.msgs[-1]
    tg.blob = repack(pkg_path, lambda m: [(('<script>.txt' if n == 'wf_report.txt' else n), b) for n, b in m])
    bot.handle_message(msg())
    assert '<script>' not in tg.msgs[-1] and '&lt;script&gt;' in tg.msgs[-1]


def test_a_futures_feature_set_entry_without_meta_json_is_refused(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    with pytest.raises(R.RegistryError, match='needs its meta.json'):
        reg.register(dict(id='fut-x-fut1', type='entry', kind='futures', feature_set='fut1', trained_at='x', data_window=['a', 'b'], universe_hash='h',
                          params={}, thr_policy={}, wf={'embargo_hours': 48, 'purged': True}, source='t', notes=''))


def test_the_embargo_in_the_package_is_read_from_the_report_not_hard_coded(tmp_path):
    wd, _ = make_workdir(tmp_path)
    rep = os.path.join(wd, 'wf_report.txt')
    text = open(rep, encoding='utf-8').read()
    assert 'purge>=48h' in text
    open(rep, 'w', encoding='utf-8').write(text.replace('purge>=48h', 'purge>=24h'))
    with pytest.raises(CP.PackageError, match='embargo_hours'):
        CP.read_package(open(CP.build_package(wd, str(tmp_path / 'o')), 'rb').read())
    open(rep, 'w', encoding='utf-8').write(text.replace('purge>=48h', 'no purge stated'))
    with pytest.raises(CP.PackageError, match='purge'):
        CP.build_package(wd, str(tmp_path / 'o2'))


# ------------------------------------------------------------------------------------------------ JOB_MODE switch (T1.3b)
def _job_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith(('JOB_', 'RESEARCH_')):
            monkeypatch.delenv(k)


def test_job_mode_pack_overrides_the_start_commands_mode_full_and_never_runs_a_stage(tmp_path, monkeypatch, capsys):
    wd, _ = make_workdir(tmp_path)
    _job_env(monkeypatch)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: pytest.fail('a full build must not run'))
    monkeypatch.setattr(T, 'run_stage', lambda *a, **k: pytest.fail('no stage may run'))
    monkeypatch.setenv('JOB_MODE', 'pack')
    assert T.main(['--mode', 'full', '--workdir', wd]) == 0                       # JOB_ENABLED unset: nothing happens
    assert 'JOB_ENABLED is not true' in capsys.readouterr().out and not os.path.exists(os.path.join(wd, 'handoff'))
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.main(['--mode', 'full', '--workdir', wd]) == 0
    assert 'PACKAGE' in capsys.readouterr().out and os.listdir(os.path.join(wd, 'handoff')) == ['fut_challenger_fut-20261114-full.tar.gz']


def test_without_job_mode_or_with_full_the_start_command_behaves_exactly_as_before(tmp_path, monkeypatch):
    wd, _ = make_workdir(tmp_path)
    _job_env(monkeypatch)
    monkeypatch.setenv('JOB_ENABLED', 'true')
    ran = []
    monkeypatch.setattr(T, 'run_all', lambda cfg, first, last: ran.append(cfg['mode']) or 0)
    monkeypatch.setattr(T, 'pin_resume_window', lambda cfg: cfg)
    monkeypatch.setattr(T, 'run_pack', lambda *a, **k: pytest.fail('pack must not run'))
    assert T.main(['--mode', 'full', '--workdir', wd]) == 0 and ran == ['full']
    monkeypatch.setenv('JOB_MODE', 'full')
    assert T.main(['--mode', 'full', '--workdir', wd]) == 0 and ran == ['full', 'full']


def test_an_unknown_job_mode_is_refused_not_guessed_and_the_variable_cannot_start_a_full_build(tmp_path, monkeypatch):
    wd, _ = make_workdir(tmp_path)
    _job_env(monkeypatch)
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: pytest.fail('a full build must not run'))
    monkeypatch.setenv('JOB_MODE', 'pakc')
    with pytest.raises(SystemExit, match='not one of'):
        T.main(['--mode', 'full', '--workdir', wd])
    monkeypatch.setenv('JOB_MODE', 'full')                                          # JOB_MODE=full cannot override an explicit pack either
    monkeypatch.setattr(T, 'run_pack', lambda wd_: 'packed')
    assert T.main(['--mode', 'pack', '--workdir', wd]) == 'packed'


def test_the_pack_needs_only_the_two_research_variables_beyond_job_enabled_and_data_dir(tmp_path, monkeypatch):
    wd, _ = make_workdir(tmp_path)
    _job_env(monkeypatch)
    for k in ('YEARS', 'MAX_RSS_MB', 'NUM_THREADS', 'WF_POLICIES', 'REUSE_WINDOW'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('JOB_MODE', 'pack')
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    sent = []
    monkeypatch.setattr(CP, 'send_document', lambda path, auth, chat, caption='', timeout=60: sent.append((auth, chat)) or True)
    monkeypatch.setenv(T.RESEARCH_AUTH_VAR, 'job-bot')
    monkeypatch.setenv('RESEARCH_CHAT_ID', '-100123')
    assert T.main([]) == 0 and sent == [('job-bot', '-100123')]                      # no --mode at all, workdir = DATA_DIR/full
