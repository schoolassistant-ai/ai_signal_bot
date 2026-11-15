"""T1.2 decision 3: the registry (registry.json + per-version model/report files) is on the daily backup ALLOWLIST - and nothing
else under registry/ or shadow/ can slip in."""
import io
import json
import os
import tarfile
from datetime import datetime, timezone

import pytest

import backup

UTC = timezone.utc
STATE = json.dumps({'open': [], 'closed': []}).encode()


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / 'data'
    (d / 'registry' / 'fut-2026-11-01-fut1').mkdir(parents=True)
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'sub').mkdir()
    (d / 'shadow' / 'champion').mkdir(parents=True)
    (d / 'state.json').write_bytes(STATE)
    (d / 'registry' / 'registry.json').write_text('{"version": 1, "entries": []}', encoding='utf-8')
    (d / 'registry' / 'registry.json.bak').write_text('{"version": 1, "entries": []}', encoding='utf-8')
    (d / 'registry' / 'registry.json.corrupt-20261101').write_text('junk', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'model_L.txt').write_text('tree L', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'model_S.txt').write_text('tree S', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'meta.json').write_text('{"thr_L": 0.3}', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'wf_report.txt').write_text('report', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'wf_folds.json').write_text('[]', encoding='utf-8')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'evil.pkl').write_bytes(b'pickle')
    (d / 'registry' / 'fut-2026-11-01-fut1' / 'sub' / 'deep.json').write_text('{}', encoding='utf-8')
    (d / 'shadow' / 'champion' / 'state.json').write_text('{}', encoding='utf-8')
    return d


def _names(path):
    with tarfile.open(path, 'r:gz') as t:
        return sorted(t.getnames())


def test_registry_files_are_in_the_main_archive_and_nothing_else_from_registry_or_shadow(tmp_path, data_dir):
    p = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 15, tzinfo=UTC), str(data_dir))
    assert _names(p) == sorted([
        'manifest.json', 'state.json', 'registry/registry.json',
        'registry/fut-2026-11-01-fut1/model_L.txt', 'registry/fut-2026-11-01-fut1/model_S.txt', 'registry/fut-2026-11-01-fut1/meta.json',
        'registry/fut-2026-11-01-fut1/wf_report.txt', 'registry/fut-2026-11-01-fut1/wf_folds.json'])


def test_no_registry_dir_means_the_old_archive_is_unchanged(tmp_path):
    d = tmp_path / 'data'
    d.mkdir()
    (d / 'state.json').write_bytes(STATE)
    p = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 15, tzinfo=UTC), str(d))
    assert _names(p) == ['manifest.json', 'state.json']


def test_round_trip_restore_brings_the_registry_back(tmp_path, data_dir):
    p = backup.build_main_archive(str(tmp_path), datetime(2026, 11, 15, tzinfo=UTC), str(data_dir))
    dest = tmp_path / 'copy'
    dest.mkdir()
    (dest / 'state.json').write_bytes(STATE)
    manifest, files = backup.read_archive(p)
    backup.apply_restore(manifest, files, str(dest), datetime(2026, 11, 15, 1, tzinfo=UTC))
    assert (dest / 'registry' / 'registry.json').read_text(encoding='utf-8').startswith('{"version"')
    assert (dest / 'registry' / 'fut-2026-11-01-fut1' / 'model_S.txt').read_text(encoding='utf-8') == 'tree S'


def test_a_secret_inside_a_registry_file_refuses_the_backup(tmp_path, data_dir, monkeypatch):
    monkeypatch.setenv('HEALTHCHECK_URL', 'https://hc-ping.example/sentinel-uuid-0001')
    (data_dir / 'registry' / 'fut-2026-11-01-fut1' / 'wf_report.txt').write_text('see https://hc-ping.example/sentinel-uuid-0001', encoding='utf-8')
    with pytest.raises(backup.BackupError) as e:
        backup.build_main_archive(str(tmp_path), datetime(2026, 11, 15, tzinfo=UTC), str(data_dir))
    assert 'sentinel-uuid' not in str(e.value) and 'registry/' in str(e.value)


def _craft(tmp_path, members):
    mf = [{'name': n, 'size': len(b), 'sha256': backup._sha256(b)} for n, b in members]
    manifest = json.dumps({'format': 1, 'kind': 'main', 'created_utc': '2026-11-15T00:00:00', 'files': mf}).encode()
    path = tmp_path / 'x.tar.gz'
    with tarfile.open(path, 'w:gz') as t:
        for n, b in [('manifest.json', manifest)] + members:
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            t.addfile(ti, io.BytesIO(b))
    return str(path)


@pytest.mark.parametrize('bad', ['registry/../state.json2', 'registry/evil.py', 'registry/a/b/c.json', 'registry/a/model.pkl',
                                 'registry//x.json', 'registry/', 'registryx/a.json', 'shadow/champion/state.json', 'registry/.json'])
def test_crafted_registry_members_outside_the_allowlist_are_rejected(tmp_path, bad):
    with pytest.raises(backup.BackupError):
        backup.read_archive(_craft(tmp_path, [('state.json', STATE), (bad, b'{}')]))


@pytest.mark.parametrize('ok', ['registry/registry.json', 'registry/fut-1/model_L.txt', 'registry/fut-1/meta.json'])
def test_well_formed_registry_members_are_accepted(tmp_path, ok):
    manifest, files = backup.read_archive(_craft(tmp_path, [('state.json', STATE), (ok, b'{}')]))
    assert ok in files
