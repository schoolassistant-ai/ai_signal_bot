"""A9 / T1.5b option B: the monthly SPOT retrain package arrives as a Telegram document and is imported with /import_model (no bucket credential on the bot).
Same owner-only two-step confirm, same shadow-only registration (a CHALLENGER, never a champion)."""
import os

import pytest

import bot
import challenger_pack as CP
import config
import registry as R
import shadow
import spot_pack as SP
from test_challenger_pack import Tg, msg, tap

FEATS = ['a', 'b']
MODEL = b'tree\nversion=v4\nnum_class=1\n'
VERSION = 'spot-20261101-xs1-ref-abcd1234'


def _blobs(features=FEATS):
    meta = {'features': features, 'thr_L': 0.2, 'thr_S': 0.3, 'feature_set': 'xs1-ref', 'trained_at': '2026-11-01 00:00:00', 'data_window': '2024-01..2026-10'}
    wf = {'purged': True, 'embargo_hours': 48, 'policy': 'train_q95', 'evidence_kind': 'refit', 'recipe_ok': {'verdict': 'pass'}, 'superiority': {'verdict': 'n/a'},
          'summary': {'n': 300, 'mean_R': 0.1, 'se_R': 0.05}}
    return {'model_L.txt': MODEL, 'model_S.txt': MODEL, 'meta.json': SP.dumps(meta), 'wf.json': SP.dumps(wf), 'wf_report.txt': b'report'}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    runner = shadow.Runner(R.Registry(str(tmp_path / 'reg')), root=str(tmp_path / 'sh'))
    monkeypatch.setattr(shadow, '_RUNNER', runner)
    monkeypatch.setattr(bot.MODEL, 'features', list(FEATS), raising=False)
    bot._IMPORT_PENDING.clear()
    checks = []
    monkeypatch.setattr(CP, 'validate_models_in_child', lambda d, n, timeout=60: checks.append((d, n)))
    data, _, _ = SP.build_package(_blobs(), VERSION, created_at='2026-11-02T03:20:00Z')
    tg = Tg(monkeypatch, data)
    tg.checks = checks
    return tg, runner


def test_step_one_describes_the_spot_package_and_registers_nothing(env):
    tg, runner = env
    bot.handle_message(msg())
    assert runner.registry.challengers() == [] and len(tg.kb) == 1
    t = tg.msgs[-1]
    assert t.startswith('🧪 <b>موديل مرشّح (Challenger) جديد</b> (سبوت - إعادة التدريب الشهرية)\nالاسم: ' + VERSION + '\n')
    assert 'عدد المميزات: 2' in t and t.endswith('التأكيد؟')


def test_confirm_registers_a_spot_challenger_never_a_champion(env):
    tg, runner = env
    bot.handle_message(msg())
    tap(tg, 'yes')
    (e,) = runner.registry.challengers()
    assert e['id'] == VERSION and e['status'] == 'challenger' and e['kind'] == 'spot' and e['feed'] == 'spot' and e['source'] == 'bucket'
    assert runner.registry.champion() is None
    assert tg.checks and tg.checks[0][1] == len(FEATS)                                   # the model check ran in the child process first
    assert os.path.exists(os.path.join(runner.registry.model_dir(VERSION), 'model_L.txt'))


def test_a_feature_list_different_from_the_live_model_is_refused(env, monkeypatch):
    tg, runner = env
    monkeypatch.setattr(bot.MODEL, 'features', ['a', 'b', 'c'], raising=False)
    bot.handle_message(msg())
    assert tg.msgs[-1] == '⛔ قائمة المميزات في الحزمة مختلفة عن الموديل الحالي (train/serve skew) - مش هسجّلها.'
    assert all(k is None for k in tg.kb) and bot._IMPORT_PENDING == {} and runner.registry.challengers() == []


def test_a_spot_manifest_with_a_tampered_file_is_refused_with_the_spot_reason(env):
    tg, runner = env
    import io
    import tarfile
    src = tarfile.open(fileobj=io.BytesIO(tg.blob), mode='r:gz')
    members = {m.name: src.extractfile(m).read() for m in src}
    members['model_L.txt'] = members['model_L.txt'] + b'x'                               # the manifest sha256/size no longer match
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, b in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    tg.blob = buf.getvalue()
    bot.handle_message(msg())
    assert tg.msgs[-1].startswith('⛔ حزمة السبوت مش سليمة: ') and all(k is None for k in tg.kb) and runner.registry.challengers() == []


def test_a_non_package_keeps_the_futures_error_text_exactly(env):
    tg, runner = env
    tg.blob = b'garbage'
    bot.handle_message(msg())
    assert tg.msgs[-1] == '⛔ الملف ده مش حزمة موديل سليمة: not a valid .tar.gz'


def test_the_sniff_never_raises_and_only_accepts_the_spot_kind():
    assert bot._is_spot_package(b'') is False and bot._is_spot_package(b'x' * 50) is False
    data, _, _ = SP.build_package(_blobs(), VERSION)
    assert bot._is_spot_package(data) is True


# ---- a FORWARDED document: the trainer posts to the RESEARCH chat, the owner forwards it to the trading bot and replies /import_model ----
def _forwarded(env, caption=None):
    """The reply_to_message the trading bot sees for a forwarded document: its OWN file_id (file ids are per bot), the forward markers, and the trainer's caption."""
    tg, runner = env
    sha = SP.sha(tg.blob)
    m = msg()
    m['reply_to_message'] = {'document': {'file_id': 'TRADING-BOT-FILE-ID', 'file_name': 'package.tar.gz', 'file_size': len(tg.blob)},
                             'forward_origin': {'type': 'user', 'date': 1795000000, 'sender_user': {'id': 111, 'is_bot': True}},
                             'forward_date': 1795000000, 'forward_from': {'id': 111, 'is_bot': True},
                             'caption': caption if caption is not None else f'{VERSION}\nsha256 {sha}'}
    return m, sha


def test_a_forwarded_document_is_downloaded_with_the_trading_bots_own_file_id_and_accepted(env, monkeypatch):
    tg, runner = env
    seen = []
    monkeypatch.setattr(bot.telegram, 'download_file', lambda fid, mx: seen.append((fid, mx)) or tg.blob)
    m, _ = _forwarded(env)
    bot.handle_message(m)
    assert seen == [('TRADING-BOT-FILE-ID', CP.MAX_PACKAGE_BYTES)]
    assert tg.msgs[-1].startswith('🧪 <b>موديل مرشّح (Challenger) جديد</b> (سبوت') and VERSION in tg.msgs[-1]
    tap(tg, 'yes')
    (e,) = runner.registry.challengers()
    assert e['id'] == VERSION and e['feed'] == 'spot' and runner.registry.champion() is None


def test_the_caption_sha256_must_match_the_downloaded_bytes(env):
    tg, runner = env
    m, sha = _forwarded(env, caption=f'{VERSION}\nsha256 ' + ('0' * 64))
    bot.handle_message(m)
    assert tg.msgs[-1] == '⛔ الملف اللي نزلته مش مطابق للـ sha256 اللي في تعليق الرسالة (اتبدّل أو اتقطع) - مش هسجّله.'
    assert all(k is None for k in tg.kb) and runner.registry.challengers() == []


def test_a_forward_without_a_caption_still_works_the_strict_package_check_is_the_gate(env):
    tg, runner = env
    m, _ = _forwarded(env, caption='')
    bot.handle_message(m)
    assert tg.msgs[-1].startswith('🧪') and len(tg.kb) >= 1 and tg.kb[-1] is not None


def test_the_caption_parser(env):
    tg, _ = env
    sha = SP.sha(tg.blob)
    assert bot._caption_sha256({'reply_to_message': {'caption': f'v\nsha256 {sha.upper()}'}}) == sha
    assert bot._caption_sha256({'reply_to_message': {'caption': 'no hash here'}}) is None
    assert bot._caption_sha256({}) is None and bot._caption_sha256({'reply_to_message': {}}) is None


def test_a_forwarded_non_owner_is_ignored(env):
    tg, runner = env
    m, _ = _forwarded(env)
    m['from'] = {'id': 999}
    m['chat'] = {'id': 999}
    bot.handle_message(m)
    assert tg.msgs == [] and runner.registry.challengers() == []
