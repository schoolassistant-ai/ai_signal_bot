"""T0.3: backup archive building, secret scanning, restore safety, scheduling, /chatid, /backup, /restore.
No network: telegram.* is mocked everywhere."""
import io
import json
import os
import tarfile
from datetime import datetime, timedelta, timezone

import pytest

import backup
import bot
import config
import telegram
import trades

SENTINELS = {
    'TELEGRAM_BOT_TOKEN': '123456789:AAF-sentinel-telegram-token-xyz',
    'BINANCE_API_KEY': 'sentinelBinanceApiKey1234567890',
    'BINANCE_API_SECRET': 'sentinelBinanceApiSecret0987654321',
    'BINANCE_LIVE_TRADE_API_KEY': 'sentinelLiveTradeKeyABCDEFGH',
    'BINANCE_LIVE_TRADE_API_SECRET': 'sentinelLiveTradeSecretJKLMNOP',
    'HEALTHCHECK_URL': 'https://hc-ping.example/sentinel-uuid-0001',
}
UTC = timezone.utc


@pytest.fixture
def secrets_env(monkeypatch):
    for k, v in SENTINELS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', SENTINELS['TELEGRAM_BOT_TOKEN'])
    return SENTINELS


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / 'data'
    (d / 'models').mkdir(parents=True)
    (d / 'research').mkdir()
    (d / 'state.json').write_text(json.dumps({'open': [{'id': 'BTCUSDT-1', 'symbol': 'BTCUSDT'}], 'closed': [{'id': 'x'}],
                                              'mode': 'MANUAL'}), encoding='utf-8')
    (d / 'state.json.bak').write_text('{"open": [], "closed": []}', encoding='utf-8')
    (d / 'state.json.tmp').write_text('partial', encoding='utf-8')
    (d / 'bot.lock').write_text('12345', encoding='utf-8')
    (d / 'trades_export.csv').write_text('id,pnl\nBTCUSDT-1,1.5\n', encoding='utf-8')
    (d / 'models' / 'model_L.txt').write_text('tree L', encoding='utf-8')
    (d / 'models' / 'meta.json').write_text('{"v": 1}', encoding='utf-8')
    (d / 'models' / 'weird.exe').write_text('not a model', encoding='utf-8')
    (d / 'models_new').mkdir()
    (d / 'models_new' / 'half.txt').write_text('half trained', encoding='utf-8')
    (d / 'research' / 'predictions.csv').write_text('a,b\n1,2\n', encoding='utf-8')
    return d


def _names(path):
    with tarfile.open(path, 'r:gz') as t:
        return sorted(t.getnames())


# ------------------------------------------------------------------------------ contents / secrets

def test_main_archive_contains_exactly_the_allowlist(tmp_path, data_dir, secrets_env):
    p = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 12, 0, 1, tzinfo=UTC), str(data_dir))
    assert _names(p) == sorted(['manifest.json', 'state.json', 'trades_export.csv', 'models/model_L.txt', 'models/meta.json'])


def test_backup_files_contain_no_secrets(tmp_path, data_dir, secrets_env):
    """Every byte of every member of both archive kinds is checked against every secret value in the env."""
    now = datetime(2026, 11, 12, 0, 1, tzinfo=UTC)
    main = backup.build_main_archive(str(tmp_path), now, str(data_dir))
    research, skipped = backup.build_research_archives(str(tmp_path), now, str(data_dir))
    assert research and not skipped
    secrets = backup.secret_values()
    assert set(SENTINELS.values()) <= secrets
    for archive in [main] + research:
        raw = open(archive, 'rb').read()
        with tarfile.open(archive, 'r:gz') as t:
            for ti in t:
                body = t.extractfile(ti).read()
                for s in SENTINELS.values():
                    assert s.encode() not in body, (archive, ti.name)
        for s in SENTINELS.values():  # also the compressed container itself (member names / headers)
            assert s.encode() not in raw


def test_secret_planted_in_state_json_refuses_the_backup_without_echoing_it(tmp_path, data_dir, secrets_env):
    st = json.loads((data_dir / 'state.json').read_text(encoding='utf-8'))
    st['oops'] = 'key=' + SENTINELS['BINANCE_API_SECRET']
    (data_dir / 'state.json').write_text(json.dumps(st), encoding='utf-8')
    with pytest.raises(backup.BackupError) as ei:
        backup.build_main_archive(str(tmp_path), None, str(data_dir))
    assert 'state.json' in str(ei.value)
    for s in SENTINELS.values():
        assert s not in str(ei.value)
    assert not [f for f in os.listdir(tmp_path) if f.endswith('.tar.gz')]


def test_secret_in_a_research_file_refuses_the_research_backup(tmp_path, data_dir, secrets_env):
    (data_dir / 'research' / 'predictions.csv').write_text('a\n' + SENTINELS['HEALTHCHECK_URL'] + '\n', encoding='utf-8')
    with pytest.raises(backup.BackupError) as ei:
        backup.build_research_archives(str(tmp_path), None, str(data_dir))
    assert 'predictions.csv' in str(ei.value) and SENTINELS['HEALTHCHECK_URL'] not in str(ei.value)


def test_secret_straddling_a_read_chunk_boundary_is_still_found(tmp_path, data_dir, secrets_env):
    big = 'x' * ((1 << 20) - 10) + SENTINELS['BINANCE_API_KEY'] + 'y' * 100
    (data_dir / 'research' / 'predictions.csv').write_text(big, encoding='utf-8')
    with pytest.raises(backup.BackupError):
        backup.build_research_archives(str(tmp_path), None, str(data_dir))


def test_short_values_are_not_treated_as_secrets(monkeypatch):
    monkeypatch.setenv('SOME_API_KEY', 'abc')
    assert 'abc' not in backup.secret_values()


# ------------------------------------------------------------------------------ research parts

def test_research_is_split_into_parts_under_the_limit_and_oversize_is_reported(tmp_path, data_dir, secrets_env):
    import random
    rnd = random.Random(1)
    for i in range(3):   # incompressible-ish data so the gz size ~ raw size
        (data_dir / 'research' / f'f{i}.csv').write_bytes(bytes(rnd.getrandbits(8) for _ in range(40_000)))
    (data_dir / 'research' / 'huge.csv').write_bytes(bytes(rnd.getrandbits(8) for _ in range(150_000)))
    paths, skipped = backup.build_research_archives(str(tmp_path), datetime(2026, 11, 12, tzinfo=UTC), str(data_dir),
                                                    max_part_bytes=100_000)
    assert skipped == ['research/huge.csv']
    assert len(paths) >= 2
    assert all(os.path.getsize(p) <= 100_000 for p in paths)
    seen = []
    for p in paths:
        manifest, files = backup.read_archive(p)
        assert manifest['kind'] == 'research' and manifest['parts'] == len(paths)
        seen += list(files)
    assert sorted(seen) == sorted(['research/f0.csv', 'research/f1.csv', 'research/f2.csv', 'research/predictions.csv'])


# ------------------------------------------------------------------------------ restore safety

def test_round_trip_restore_into_a_copy(tmp_path, data_dir, secrets_env):
    p = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 12, tzinfo=UTC), str(data_dir))
    dest = tmp_path / 'copy'
    (dest / 'models').mkdir(parents=True)
    (dest / 'state.json').write_text('{"open": [], "closed": [], "old": true}', encoding='utf-8')
    (dest / 'state.json.bak').write_text('{"open": [], "closed": [], "bak": true}', encoding='utf-8')
    manifest, files = backup.read_archive(p)
    pre = backup.apply_restore(manifest, files, str(dest), datetime(2026, 11, 12, 1, tzinfo=UTC))
    assert json.loads((dest / 'state.json').read_text(encoding='utf-8'))['open'][0]['id'] == 'BTCUSDT-1'
    assert (dest / 'models' / 'model_L.txt').read_text(encoding='utf-8') == 'tree L'
    assert (dest / 'trades_export.csv').read_text(encoding='utf-8').startswith('id,pnl')
    assert json.loads(open(os.path.join(pre, 'state.json'), encoding='utf-8').read())['old'] is True   # pre-restore copy
    assert json.loads(open(os.path.join(pre, 'state.json.bak'), encoding='utf-8').read())['bak'] is True
    assert not (dest / 'state.json.bak').exists()           # a stale .bak must not outrank the restored state
    assert not [f for f in os.listdir(dest) if f.endswith('.restore_tmp')]


def _craft(tmp_path, members, manifest_files=None, kind='main', fmt=1, name='evil.tar.gz'):
    path = tmp_path / name
    mf = manifest_files if manifest_files is not None else [
        {'name': n, 'size': len(b), 'sha256': backup._sha256(b)} for n, b in members if n != 'manifest.json']
    manifest = json.dumps({'format': fmt, 'kind': kind, 'created_utc': '2026-11-12T00:00:00', 'files': mf}).encode()
    with tarfile.open(path, 'w:gz') as t:
        for n, b in [('manifest.json', manifest)] + members:
            ti = tarfile.TarInfo(n); ti.size = len(b); t.addfile(ti, io.BytesIO(b))
    return str(path)


GOOD_STATE = json.dumps({'open': [], 'closed': []}).encode()


@pytest.mark.parametrize('bad', ['../evil.json', '/etc/passwd', 'models/../../x.txt', 'C:/x.txt', 'a\\b.txt', 'models//x.txt'])
def test_path_traversal_members_are_rejected(tmp_path, bad):
    p = _craft(tmp_path, [('state.json', GOOD_STATE), (bad, b'x')])
    with pytest.raises(backup.BackupError):
        backup.read_archive(p)


def test_symlink_member_is_rejected(tmp_path):
    path = tmp_path / 'l.tar.gz'
    with tarfile.open(path, 'w:gz') as t:
        ti = tarfile.TarInfo('state.json'); ti.type = tarfile.SYMTYPE; ti.linkname = '/etc/passwd'; t.addfile(ti)
    with pytest.raises(backup.BackupError):
        backup.read_archive(str(path))


def test_non_allowlisted_file_even_with_a_valid_manifest_is_rejected(tmp_path):
    p = _craft(tmp_path, [('state.json', GOOD_STATE), ('bot.py', b'print(1)')])
    with pytest.raises(backup.BackupError):
        backup.read_archive(p)


def test_sha_mismatch_is_rejected(tmp_path):
    p = _craft(tmp_path, [('state.json', GOOD_STATE)], manifest_files=[{'name': 'state.json', 'size': len(GOOD_STATE), 'sha256': '0' * 64}])
    with pytest.raises(backup.BackupError, match='checksum'):
        backup.read_archive(p)


def test_file_not_in_manifest_and_missing_manifest_are_rejected(tmp_path):
    p = _craft(tmp_path, [('state.json', GOOD_STATE), ('trades_export.csv', b'x')],
               manifest_files=[{'name': 'state.json', 'size': len(GOOD_STATE), 'sha256': backup._sha256(GOOD_STATE)}])
    with pytest.raises(backup.BackupError):
        backup.read_archive(p)
    path = tmp_path / 'nomanifest.tar.gz'
    with tarfile.open(path, 'w:gz') as t:
        ti = tarfile.TarInfo('state.json'); ti.size = len(GOOD_STATE); t.addfile(ti, io.BytesIO(GOOD_STATE))
    with pytest.raises(backup.BackupError):
        backup.read_archive(str(path))


def test_garbage_and_wrong_state_shape_are_rejected(tmp_path):
    g = tmp_path / 'g.tar.gz'
    g.write_bytes(b'this is not a tarball')
    with pytest.raises(backup.BackupError):
        backup.read_archive(str(g))
    p = _craft(tmp_path, [('state.json', b'{"open": 5}')])
    with pytest.raises(backup.BackupError, match='shape'):
        backup.read_archive(p)


def test_cli_check_and_restore(tmp_path, data_dir, secrets_env, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location('restore_backup_tool', os.path.join(os.path.dirname(backup.__file__), 'tools', 'restore_backup.py'))
    tool = importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)
    p = backup.build_main_archive(str(tmp_path), None, str(data_dir))
    dest = tmp_path / 'copy'; dest.mkdir()
    assert tool.main([p, '--dest', str(dest), '--check']) == 0
    assert not (dest / 'state.json').exists()
    assert tool.main([p, '--dest', str(dest)]) == 0
    assert (dest / 'state.json').exists()
    bad = tmp_path / 'bad.tar.gz'; bad.write_bytes(b'nope')
    assert tool.main([str(bad), '--dest', str(dest)]) == 2
    assert tool.main([p, '--dest', str(tmp_path / 'missing')]) == 2


# ------------------------------------------------------------------------------ scheduling

class Sent:
    """Collects telegram.send / send_document calls made by bot code."""
    def __init__(self, monkeypatch, doc_ok=True):
        self.msgs, self.docs = [], []
        monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: self.msgs.append(text) or 1)
        monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: self.msgs.append(text) or [1])

        def send_document(path, caption=None, chat_id=None, timeout=30):
            self.docs.append((os.path.basename(path), chat_id))
            return doc_ok
        monkeypatch.setattr(telegram, 'send_document', send_document)


@pytest.fixture
def live_state(monkeypatch, data_dir, secrets_env):
    monkeypatch.setattr(config, 'DATA_DIR', str(data_dir))
    monkeypatch.setattr(trades, 'PATH', str(data_dir / 'state.json'))
    snap = dict(bot.STATE)
    bot.STATE.clear(); bot.STATE.update({'open': [], 'closed': [], 'mode': 'MANUAL'})
    monkeypatch.setattr(bot, '_safe_save', lambda: (trades.save(bot.STATE), True)[1])
    yield bot.STATE
    bot.STATE.clear(); bot.STATE.update(snap)


def _utc(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi)   # trades.utcnow() style: naive UTC


def test_backup_runs_once_per_utc_day_after_the_midnight_cycle(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))
    assert [d[1] for d in sent.docs][0] == '-100777'
    assert live_state['last_backup_date'] == '2026-11-12'
    n = len(sent.docs)
    bot.maybe_run_backup(_utc(2026, 11, 12, 1, 1))     # later cycles the same UTC day: nothing
    bot.maybe_run_backup(_utc(2026, 11, 12, 23, 1))
    assert len(sent.docs) == n
    bot.maybe_run_backup(_utc(2026, 11, 13, 0, 1))      # next UTC day: again
    assert len(sent.docs) > n and live_state['last_backup_date'] == '2026-11-13'


def test_missed_midnight_cycle_is_made_up_on_the_next_cycle(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    live_state['last_backup_date'] = '2026-11-11'
    bot.maybe_run_backup(_utc(2026, 11, 12, 3, 1))      # the 00:00-02:00 cycles never ran (e.g. restart)
    assert sent.docs and live_state['last_backup_date'] == '2026-11-12'


def test_schedule_survives_a_restart(monkeypatch, live_state, data_dir):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))
    n = len(sent.docs)
    reloaded = trades.load()                              # what a restarted process reads
    bot.STATE.clear(); bot.STATE.update(reloaded)
    bot.maybe_run_backup(_utc(2026, 11, 12, 5, 1))
    assert len(sent.docs) == n


def test_unset_backup_chat_id_alerts_once_and_is_not_a_failure(monkeypatch, live_state):
    monkeypatch.delenv('BACKUP_CHAT_ID', raising=False)
    sent = Sent(monkeypatch)
    for h in range(0, 5):
        bot.maybe_run_backup(_utc(2026, 11, 12, h, 1))
    bot.maybe_run_backup(_utc(2026, 11, 13, 0, 1))
    assert sent.msgs == [bot.BACKUP_UNCONFIGURED_TEXT] and not sent.docs
    assert 'last_backup_date' not in live_state and 'backup_fail_alert_date' not in live_state
    # persisted: a restart does not alert again
    bot.STATE.clear(); bot.STATE.update(trades.load())
    bot.maybe_run_backup(_utc(2026, 11, 14, 0, 1))
    assert len(sent.msgs) == 1


def test_setting_the_chat_id_later_starts_backups_and_rearms_the_alert(monkeypatch, live_state):
    monkeypatch.delenv('BACKUP_CHAT_ID', raising=False)
    sent = Sent(monkeypatch)
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    bot.maybe_run_backup(_utc(2026, 11, 12, 1, 1))
    assert sent.docs and 'backup_unconfigured_alerted' not in live_state


def test_failed_upload_retries_next_cycle_and_alerts_once_per_day(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch, doc_ok=False)
    for h in range(0, 4):
        bot.maybe_run_backup(_utc(2026, 11, 12, h, 1))
    assert len(sent.docs) == 4                       # retried every cycle
    assert len(sent.msgs) == 1 and 'فشل النسخ الاحتياطي' in sent.msgs[0]
    assert 'last_backup_date' not in live_state
    sent.docs.clear()
    monkeypatch.setattr(telegram, 'send_document', lambda p, caption=None, chat_id=None, timeout=30: sent.docs.append(1) or True)
    bot.maybe_run_backup(_utc(2026, 11, 12, 4, 1))
    assert live_state['last_backup_date'] == '2026-11-12'
    # next day failing again alerts again (once per day)
    monkeypatch.setattr(telegram, 'send_document', lambda p, caption=None, chat_id=None, timeout=30: False)
    bot.maybe_run_backup(_utc(2026, 11, 13, 0, 1)); bot.maybe_run_backup(_utc(2026, 11, 13, 1, 1))
    assert len(sent.msgs) == 2


def test_backup_exception_never_escapes_into_the_cycle(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    monkeypatch.setattr(backup, 'build_main_archive', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('disk exploded')))
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))      # must not raise
    assert len(sent.msgs) == 1 and 'RuntimeError' in sent.msgs[0]


def test_secret_in_state_blocks_the_scheduled_backup_and_alert_has_no_secret(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    live_state['note'] = SENTINELS['BINANCE_API_SECRET']
    bot.maybe_run_backup(_utc(2026, 11, 12, 0, 1))
    assert not sent.docs
    assert len(sent.msgs) == 1 and 'state.json' in sent.msgs[0]
    assert all(s not in sent.msgs[0] for s in SENTINELS.values())


def test_research_goes_weekly_and_a_research_failure_does_not_undo_the_daily(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    bot.maybe_run_backup(_utc(2026, 11, 9, 0, 1))       # Monday, ISO week 46
    names = [d[0] for d in sent.docs]
    assert any('research' in n for n in names) and any('backup' in n and 'research' not in n for n in names)
    assert live_state['last_research_backup_week'] == '2026-W46'
    sent.docs.clear()
    bot.maybe_run_backup(_utc(2026, 11, 10, 0, 1))      # next day, same week: main only
    assert not any('research' in d[0] for d in sent.docs) and sent.docs
    # failing research upload: daily still recorded, alert sent
    sent.docs.clear(); sent.msgs.clear()
    calls = []

    def send_document(path, caption=None, chat_id=None, timeout=30):
        calls.append(os.path.basename(path))
        return 'research' not in os.path.basename(path)
    monkeypatch.setattr(telegram, 'send_document', send_document)
    bot.maybe_run_backup(_utc(2026, 11, 16, 0, 1))      # ISO week 47
    assert live_state['last_backup_date'] == '2026-11-16'
    assert live_state['last_research_backup_week'] == '2026-W46'
    assert len(sent.msgs) == 1


def test_manual_backup_command_does_not_move_the_schedule(monkeypatch, live_state):
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    sent = Sent(monkeypatch)
    bot.handle_message({'text': '/backup', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert sent.docs and 'last_backup_date' not in live_state
    assert sent.msgs[-1].startswith('✅ النسخة الاحتياطية اتبعتت')


def test_manual_backup_without_chat_id_says_so(monkeypatch, live_state):
    monkeypatch.delenv('BACKUP_CHAT_ID', raising=False)
    sent = Sent(monkeypatch)
    bot.handle_message({'text': '/backup', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert sent.msgs == [bot.BACKUP_UNCONFIGURED_TEXT] and not sent.docs


def test_arabic_alert_strings_exact():
    assert bot.BACKUP_UNCONFIGURED_TEXT == ('⚠️ النسخ الاحتياطي اليومي مش شغال: BACKUP_CHAT_ID مش متحدد.\n'
                                            'اعمل جروب خاص، ضيف البوت فيه، ابعت فيه /chatid وحط الرقم اللي يرجع في BACKUP_CHAT_ID.')
    assert bot._backup_failed_text('boom') == '⚠️ فشل النسخ الاحتياطي اليومي: boom\nهنحاول تاني في الدورة الجاية.'


# ------------------------------------------------------------------------------ /chatid

OWNER = 555   # conftest sets TELEGRAM_CHAT_ID=555


def test_chatid_replies_with_the_chat_id_only_when_the_sender_is_the_owner(monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, 'send_to', lambda chat_id, text: calls.append((chat_id, text)) or True)
    bot._handle_chatid({'text': '/chatid', 'from': {'id': OWNER}, 'chat': {'id': -1001234567890}})
    assert calls == [(-1001234567890, '-1001234567890')]


def test_chatid_is_silent_for_other_senders_even_in_the_owner_chat(monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, 'send_to', lambda *a: calls.append(a) or True)
    bot._handle_chatid({'text': '/chatid', 'from': {'id': 999}, 'chat': {'id': OWNER}})        # a stranger in the owner's chat id
    bot._handle_chatid({'text': '/chatid', 'from': {'id': 999}, 'chat': {'id': -100500}})      # a stranger in a group
    bot._handle_chatid({'text': '/chatid', 'chat': {'id': -100500}})                            # no sender at all
    bot._handle_chatid({'text': '/chatid', 'from': {'id': OWNER}})                              # no chat
    assert calls == []


def test_chatid_is_silent_when_no_owner_is_configured(monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, 'send_to', lambda *a: calls.append(a) or True)
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '')
    bot._handle_chatid({'text': '/chatid', 'from': {'id': ''}, 'chat': {'id': -100500}})
    assert calls == []


@pytest.mark.parametrize('text,expected', [('/chatid', True), ('/chatid@MyBot', True), ('/CHATID', True), ('/chatid extra', True),
                                           ('/chatidx', False), ('chatid', False), ('/status', False), ('', False)])
def test_chatid_command_detection(text, expected):
    assert bot._is_chatid_command({'text': text}) is expected


def test_chatid_in_a_non_owner_chat_reaches_the_handler_and_other_commands_in_it_do_not(monkeypatch):
    """Drive commands() for two updates: the group /chatid from the owner is answered; a group /status is ignored."""
    got, handled = [], []
    monkeypatch.setattr(telegram, 'send_to', lambda c, t: got.append((c, t)) or True)
    monkeypatch.setattr(bot, 'handle_message', lambda m: handled.append(m))
    updates = [[{'update_id': 1, 'message': {'text': '/chatid', 'from': {'id': OWNER}, 'chat': {'id': -100500}}},
                {'update_id': 2, 'message': {'text': '/status', 'from': {'id': OWNER}, 'chat': {'id': -100500}}}]]

    class Stop(Exception):
        pass

    def get_updates(offset):
        if updates:
            return updates.pop()
        raise Stop
    monkeypatch.setattr(telegram, 'get_updates', get_updates)
    with pytest.raises(Stop):
        bot.commands()
    assert got == [(-100500, '-100500')] and handled == []


def test_chatid_never_logs_the_id(monkeypatch, caplog):
    monkeypatch.setattr(telegram, 'send_to', lambda *a: True)
    with caplog.at_level('DEBUG'):
        bot._handle_chatid({'text': '/chatid', 'from': {'id': OWNER}, 'chat': {'id': -1009876543210}})
        bot._handle_chatid({'text': '/chatid', 'from': {'id': 4242}, 'chat': {'id': -1009876543210}})
    assert '1009876543210' not in caplog.text and '4242' not in caplog.text


def test_telegram_send_to_does_not_log_the_chat_id(monkeypatch, caplog):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'tok-123456789')

    class R:
        status_code = 400
        text = 'bad'
    monkeypatch.setattr(telegram.requests, 'post', lambda *a, **k: R())
    with caplog.at_level('DEBUG'):
        assert telegram.send_to(-1005550001, '-1005550001') is False
    assert '1005550001' not in caplog.text and 'tok-123456789' not in caplog.text


def test_send_document_defaults_to_the_owner_chat_and_honours_chat_id(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'tok-123456789')
    seen = []

    class R:
        status_code = 200
    monkeypatch.setattr(telegram.requests, 'post', lambda url, data=None, files=None, timeout=None, **k: seen.append((data['chat_id'], timeout)) or R())
    f = tmp_path / 'a.txt'; f.write_text('x')
    assert telegram.send_document(str(f)) is True
    assert telegram.send_document(str(f), chat_id='-100777', timeout=120) is True
    assert seen == [('555', 30), ('-100777', 120)]


# ------------------------------------------------------------------------------ /restore (two-step)

@pytest.fixture
def restore_env(monkeypatch, live_state, data_dir, tmp_path, secrets_env):
    sent = Sent(monkeypatch)
    monkeypatch.setattr(config, 'RESTORE_VIA_TELEGRAM', True)
    edits, toasts = [], []
    monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None: edits.append(text) or True)
    monkeypatch.setattr(telegram, 'answer_callback', lambda cid, text=None, show_alert=False: toasts.append(text) or True)
    keyboards = []
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: (sent.msgs.append(text), keyboards.append(reply_markup))[0] or 1)
    # an archive of a DIFFERENT state than the live one
    src = tmp_path / 'src'; src.mkdir()
    (src / 'state.json').write_text(json.dumps({'open': [], 'closed': [{'id': 'old1'}, {'id': 'old2'}], 'mode': 'AUTO',
                                                '_last_shutdown_reason': 'deploy', '_last_shutdown_at': '2026-11-01T00:00:00'}), encoding='utf-8')
    archive = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 1, tzinfo=UTC), str(src))
    blob = open(archive, 'rb').read()
    monkeypatch.setattr(telegram, 'download_file', lambda fid, mx: blob)
    live_state.update({'open': [{'id': 'LIVE-1', 'futures': 'ETHUSDT', 'live_status': 'closed'}], 'closed': [], 'mode': 'AUTO'})
    trades.save(live_state)
    return sent, edits, toasts, keyboards, blob


def _restore_msg():
    return {'text': '/restore', 'from': {'id': 555}, 'chat': {'id': 555}, 'reply_to_message': {'document': {'file_id': 'F1', 'file_name': 'b.tar.gz'}}}


def _tap(answer, keyboards):
    token = keyboards[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot.handle_callback({'id': 'cq', 'from': {'id': 555}, 'message': {'chat': {'id': 555}, 'message_id': 9}, 'data': f'restore_confirm:{answer}|{token}'})


def test_restore_step_one_changes_nothing(restore_env, live_state, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    before = (data_dir / 'state.json').read_bytes()
    bot.handle_message(_restore_msg())
    assert keyboards[-1] and 'تأكيد؟' in sent.msgs[-1]
    assert (data_dir / 'state.json').read_bytes() == before and live_state['open'][0]['id'] == 'LIVE-1'


def test_restore_confirmed_replaces_state_in_place_forces_manual_and_keeps_a_pre_restore_copy(restore_env, live_state, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    same_obj = live_state
    bot.handle_message(_restore_msg())
    _tap('yes', keyboards)
    assert bot.STATE is same_obj and [c['id'] for c in live_state['closed']] == ['old1', 'old2']
    assert live_state['open'] == [] and live_state['mode'] == 'MANUAL'
    assert '_last_shutdown_reason' not in live_state and '_last_shutdown_at' not in live_state
    assert json.loads((data_dir / 'state.json').read_text(encoding='utf-8'))['mode'] == 'MANUAL'
    pre = [p for p in os.listdir(data_dir) if p.startswith('pre_restore_')]
    assert len(pre) == 1
    assert json.loads(open(data_dir / pre[0] / 'state.json', encoding='utf-8').read())['open'][0]['id'] == 'LIVE-1'
    assert edits[-1].startswith('✅ اتسترجعت النسخة: 0 مفتوحة، 2 مقفولة. الوضع MANUAL.')


def test_restore_cancel_changes_nothing(restore_env, live_state, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    _tap('no', keyboards)
    assert live_state['open'][0]['id'] == 'LIVE-1' and edits[-1] == 'تم الإلغاء - مفيش حاجة اتغيرت.'
    assert not [p for p in os.listdir(data_dir) if p.startswith('pre_restore_')]


@pytest.mark.parametrize('field,val', [('live_status', 'open'), ('exec_status', 'open'), ('live_status', 'entering')])
def test_restore_refused_while_a_position_is_open_at_step_one(restore_env, live_state, field, val):
    sent, edits, toasts, keyboards, _ = restore_env
    live_state['open'][0][field] = val
    bot.handle_message(_restore_msg())
    assert 'مش هينفع استرجاع' in sent.msgs[-1] and 'ETHUSDT' in sent.msgs[-1]
    assert not keyboards[-1]


def test_restore_refused_if_a_position_opened_between_step_one_and_the_tap(restore_env, live_state, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    live_state['open'][0]['live_status'] = 'open'      # an entry filled while the confirm message was on screen
    _tap('yes', keyboards)
    assert 'مش هينفع استرجاع' in edits[-1]
    assert live_state['open'][0]['id'] == 'LIVE-1' and not [p for p in os.listdir(data_dir) if p.startswith('pre_restore_')]


def test_restore_confirm_expires_and_cannot_be_used_twice(restore_env, live_state, monkeypatch):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    token = keyboards[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot._RESTORE_PENDING[token]['at'] -= timedelta(minutes=11)
    _tap('yes', keyboards)
    assert edits[-1] == 'انتهت مهلة التأكيد - ابعت /restore تاني.' and live_state['open']
    _tap('yes', keyboards)                                # token already consumed
    assert edits[-1] == 'انتهت مهلة التأكيد - ابعت /restore تاني.'


def test_restore_callback_from_a_foreign_chat_is_ignored(restore_env, live_state):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    token = keyboards[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot.handle_callback({'id': 'cq', 'message': {'chat': {'id': 999}, 'message_id': 9}, 'data': f'restore_confirm:yes|{token}'})
    assert live_state['open'][0]['id'] == 'LIVE-1' and token in bot._RESTORE_PENDING


def test_restore_rejects_a_bad_file_without_touching_anything(restore_env, live_state, monkeypatch, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    monkeypatch.setattr(telegram, 'download_file', lambda fid, mx: b'not a backup')
    bot.handle_message(_restore_msg())
    assert 'مش نسخة احتياطية سليمة' in sent.msgs[-1] and live_state['open'][0]['id'] == 'LIVE-1'
    monkeypatch.setattr(telegram, 'download_file', lambda fid, mx: None)
    bot.handle_message(_restore_msg())
    assert 'مقدرتش أنزّل الملف' in sent.msgs[-1]


def test_restore_without_a_replied_file_shows_usage(restore_env):
    sent, *_ = restore_env
    bot.handle_message({'text': '/restore', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert sent.msgs[-1] == 'ردّ بـ /restore على ملف النسخة الاحتياطية (smartbot_backup_*.tar.gz).'


# ------------------------------------------------------------------------------ safety-review follow-ups

@pytest.mark.parametrize('live,exe,busy', [('closed', 'closed', False), (None, None, False), ('skipped_limit', 'skipped_symbol_occupied', False),
                                           ('error', None, True), (None, 'error', True), ('partially_filled', None, True), ('weird', 'closed', True)])
def test_restore_guard_refuses_unless_every_status_is_known_terminal(restore_env, live_state, live, exe, busy):
    sent, edits, toasts, keyboards, _ = restore_env
    live_state['open'][0]['live_status'] = live
    live_state['open'][0]['exec_status'] = exe
    with trades.LOCK:
        assert bool(bot._open_exchange_positions()) is busy


def test_restore_writes_manual_to_disk_before_loading(restore_env, live_state, data_dir, monkeypatch):
    sent, edits, toasts, keyboards, _ = restore_env
    seen = {}
    real_load = trades.load

    def spy_load():
        seen['disk'] = json.loads((data_dir / 'state.json').read_text(encoding='utf-8'))
        return real_load()
    monkeypatch.setattr(trades, 'load', spy_load)
    bot.handle_message(_restore_msg())
    _tap('yes', keyboards)
    assert seen['disk']['mode'] == 'MANUAL' and '_last_shutdown_at' not in seen['disk']


def test_restore_load_failure_rolls_the_files_back_and_keeps_memory(restore_env, live_state, data_dir, monkeypatch):
    sent, edits, toasts, keyboards, _ = restore_env
    before = (data_dir / 'state.json').read_bytes()
    monkeypatch.setattr(trades, 'load', lambda: (_ for _ in ()).throw(ValueError('boom')))
    bot.handle_message(_restore_msg())
    _tap('yes', keyboards)
    assert (data_dir / 'state.json').read_bytes() == before and live_state['open'][0]['id'] == 'LIVE-1'
    assert edits[-1] == '⚠️ فشل الاسترجاع (ValueError) - رجّعنا الملفات القديمة.'


def test_restore_refused_while_a_cycle_is_running(restore_env, live_state, data_dir):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    bot._CYCLE_RUNNING['v'] = True
    try:
        _tap('yes', keyboards)
    finally:
        bot._CYCLE_RUNNING['v'] = False
    assert edits[-1].startswith('⏳') and live_state['open'][0]['id'] == 'LIVE-1'


def test_apply_restore_rolls_back_if_a_write_fails(tmp_path, data_dir, secrets_env, monkeypatch):
    p = backup.build_main_archive(str(tmp_path), None, str(data_dir))
    manifest, files = backup.read_archive(p)
    dest = tmp_path / 'copy'; (dest / 'models').mkdir(parents=True)
    (dest / 'models' / 'model_L.txt').write_text('OLD', encoding='utf-8')
    (dest / 'state.json').write_text('{"open": [], "closed": [], "old": 1}', encoding='utf-8')
    real = backup._atomic_write
    def flaky(path, data):
        if path.endswith('state.json'):
            raise OSError('disk full')
        real(path, data)
    monkeypatch.setattr(backup, '_atomic_write', flaky)
    with pytest.raises(OSError):
        backup.apply_restore(manifest, files, str(dest))
    assert (dest / 'models' / 'model_L.txt').read_text(encoding='utf-8') == 'OLD'
    assert json.loads((dest / 'state.json').read_text(encoding='utf-8'))['old'] == 1


def test_pickle_model_files_are_not_backed_up_or_restorable(tmp_path, data_dir, secrets_env):
    (data_dir / 'models' / 'evil.pkl').write_bytes(b'pickle')
    p = backup.build_main_archive(str(tmp_path), None, str(data_dir))
    assert 'models/evil.pkl' not in _names(p)
    q = _craft(tmp_path, [('state.json', GOOD_STATE), ('models/evil.pkl', b'x')])
    with pytest.raises(backup.BackupError):
        backup.read_archive(q)


def test_backup_runs_in_a_worker_thread_and_does_not_overlap(monkeypatch):
    import threading
    gate, started = threading.Event(), []
    monkeypatch.setattr(bot, 'maybe_run_backup', lambda: (started.append(1), gate.wait(5)))
    bot._BACKUP_THREAD['t'] = None
    bot._start_backup_thread(); bot._start_backup_thread()
    import time; time.sleep(0.2)
    assert started == [1]                       # second call saw a live thread
    gate.set(); bot._BACKUP_THREAD['t'].join(2)
    bot._start_backup_thread(); bot._BACKUP_THREAD['t'].join(2)
    assert started == [1, 1]


# ------------------------------------------------------------------------------ sender gate + RESTORE_VIA_TELEGRAM flag

def test_restore_flag_defaults_off():
    src = open(config.__file__, encoding='utf-8').read()
    assert "RESTORE_VIA_TELEGRAM = _b('RESTORE_VIA_TELEGRAM', False)" in src


def test_restore_disabled_replies_one_line_and_does_nothing(restore_env, live_state, data_dir, monkeypatch):
    sent, edits, toasts, keyboards, _ = restore_env
    monkeypatch.setattr(config, 'RESTORE_VIA_TELEGRAM', False)
    downloads = []
    monkeypatch.setattr(telegram, 'download_file', lambda *a: downloads.append(a))
    before = (data_dir / 'state.json').read_bytes()
    n = len(sent.msgs)
    bot.handle_message(_restore_msg())
    assert sent.msgs[n:] == ['⛔ الاسترجاع من تليجرام مقفول (RESTORE_VIA_TELEGRAM). استخدم tools/restore_backup.py.']
    assert bot.RESTORE_DISABLED_TEXT == sent.msgs[-1]
    assert not downloads and not bot._RESTORE_PENDING and (data_dir / 'state.json').read_bytes() == before


def test_restore_confirm_tap_is_refused_when_the_flag_is_off(restore_env, live_state, monkeypatch):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    monkeypatch.setattr(config, 'RESTORE_VIA_TELEGRAM', False)
    _tap('yes', keyboards)
    assert edits[-1] == bot.RESTORE_DISABLED_TEXT and live_state['open'][0]['id'] == 'LIVE-1'


def test_restore_enabled_still_works(restore_env, live_state):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    _tap('yes', keyboards)
    assert edits[-1].startswith('✅ اتسترجعت النسخة')


@pytest.mark.parametrize('cmd', ['/backup', '/restore'])
def test_non_owner_sender_gets_silence_even_in_the_owner_chat(restore_env, live_state, monkeypatch, cmd):
    sent, edits, toasts, keyboards, _ = restore_env
    monkeypatch.setenv('BACKUP_CHAT_ID', '-100777')
    n_msgs, n_docs = len(sent.msgs), len(sent.docs)
    base = {'text': cmd, 'chat': {'id': 555}, 'reply_to_message': {'document': {'file_id': 'F1'}}}
    bot.handle_message({**base, 'from': {'id': 999}})
    bot.handle_message(base)                                   # no sender at all
    assert len(sent.msgs) == n_msgs and len(sent.docs) == n_docs and not bot._RESTORE_PENDING


def test_restore_confirm_from_a_non_owner_sender_is_ignored(restore_env, live_state):
    sent, edits, toasts, keyboards, _ = restore_env
    bot.handle_message(_restore_msg())
    token = keyboards[-1]['inline_keyboard'][0][0]['callback_data'].split('|')[1]
    bot.handle_callback({'id': 'cq', 'from': {'id': 999}, 'message': {'chat': {'id': 555}, 'message_id': 9}, 'data': f'restore_confirm:yes|{token}'})
    assert live_state['open'][0]['id'] == 'LIVE-1' and token in bot._RESTORE_PENDING and not edits
