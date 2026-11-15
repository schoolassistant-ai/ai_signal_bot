"""T1.2: model registry (registry.py) - max 3 challengers, embargo/purge validation, one champion, atomic write, corrupt file."""
import json
import os

import pytest

import registry as R


def _art(tmp_path, name='art'):
    d = tmp_path / name
    n = 0
    while d.exists():                                       # every call gets a fresh directory
        n += 1
        d = tmp_path / f'{name}_{n}'
    d.mkdir()
    for fn, body in (('model_L.txt', 'L'), ('model_S.txt', 'S'), ('meta.json', json.dumps({'thr_L': 0.3, 'thr_S': 0.3, 'features': ['f1']}))):
        (d / fn).write_text(body)
    return str(d)


def _entry(i=1, **kw):
    e = dict(id=f'fut-2026-11-0{i}-fut1', type='entry', kind='futures', feature_set='fut1', trained_at='2026-11-0%d' % i,
             data_window=['2023-01-01', '2026-11-01'], universe_hash='abc', params={'x': 1}, thr_policy={'name': 'calib30', 'calib_days': 30},
             wf={'n': 10, 'meanR': 0.1, 'embargo_hours': 48, 'purged': True}, source='manual', notes='')
    e.update(kw)
    return e


def test_register_copies_artifacts_and_persists(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    rid = reg.register(_entry(1), artifacts=_art(tmp_path))
    assert reg.get(rid)['status'] == 'challenger' and reg.get(rid)['created_at']
    assert os.path.isfile(os.path.join(reg.model_dir(rid), 'model_L.txt'))
    assert R.Registry(str(tmp_path / 'reg')).get(rid)['kind'] == 'futures'            # survives a reload


def test_fourth_challenger_refused_never_evicts(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    ids = [reg.register(_entry(i), artifacts=_art(tmp_path, f'a{i}')) for i in (1, 2, 3)]
    with pytest.raises(R.RegistryError, match='challenger'):
        reg.register(_entry(4), artifacts=_art(tmp_path, 'a4'))
    assert [e['id'] for e in reg.challengers()] == ids
    assert not os.path.exists(reg.model_dir('fut-2026-11-04-fut1'))                   # nothing of the refused one left behind


def test_suspended_still_counts_toward_the_three_slots(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    ids = [reg.register(_entry(i), artifacts=_art(tmp_path, f'a{i}')) for i in (1, 2, 3)]
    reg.set_status(ids[0], 'suspended', by='runner')
    with pytest.raises(R.RegistryError):
        reg.register(_entry(4), artifacts=_art(tmp_path, 'a4'))
    reg.set_status(ids[0], 'retired', by='human')
    reg.register(_entry(4), artifacts=_art(tmp_path, 'a4'))                            # a retired one frees its slot


@pytest.mark.parametrize('wf', [None, {}, {'embargo_hours': 24, 'purged': True}, {'embargo_hours': 48, 'purged': False},
                                {'embargo_hours': 48}, {'purged': True}])
def test_challenger_needs_wf_report_with_embargo_48_and_purged(tmp_path, wf):
    reg = R.Registry(str(tmp_path / 'reg'))
    with pytest.raises(R.RegistryError, match='embargo|purge|walk'):
        reg.register(_entry(1, wf=wf), artifacts=_art(tmp_path))
    assert reg.entries() == []


def test_ids_unique_and_bad_fields_refused(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    reg.register(_entry(1), artifacts=_art(tmp_path))
    with pytest.raises(R.RegistryError, match='exists'):
        reg.register(_entry(1), artifacts=_art(tmp_path, 'b'))
    for bad in (dict(type='nope'), dict(kind='nope'), dict(id='../evil'), dict(id='a/b'), dict(status='champion')):
        with pytest.raises(R.RegistryError):
            reg.register(_entry(2, **bad), artifacts=_art(tmp_path, 'c'))


def test_exactly_one_champion_and_status_only_through_set_status(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    meta = {'trained_at': '2026-10-30T00:00:00', 'feature_set': 'xs1', 'features': ['f1']}
    c = reg.ensure_champion(meta, kind='spot')
    assert reg.ensure_champion(meta, kind='spot') == c
    assert [e['id'] for e in reg.entries() if e['status'] == 'champion'] == [c]
    cid = reg.register(_entry(1), artifacts=_art(tmp_path))
    with pytest.raises(R.RegistryError, match='champion'):
        reg.set_status(cid, 'champion', by='runner')                                    # T1.4 owns promotion: not via the runner
    with pytest.raises(R.RegistryError):
        reg.set_status(c, 'retired', by='runner')                                       # the champion is read-only here
    with pytest.raises(R.RegistryError):
        reg.set_status(cid, 'bogus', by='human')


def test_new_spot_model_after_retrain_becomes_the_champion_and_the_old_one_is_kept_as_retired(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    a = reg.ensure_champion({'trained_at': '2026-10-30T00:00:00', 'feature_set': 'xs1', 'features': []}, kind='spot')
    b = reg.ensure_champion({'trained_at': '2027-01-30T00:00:00', 'feature_set': 'xs1', 'features': []}, kind='spot')
    assert a != b
    assert [e['id'] for e in reg.entries() if e['status'] == 'champion'] == [b]
    assert reg.get(a)['status'] == 'retired'                                            # one champion at any time; history kept


def test_atomic_write_crash_mid_write_keeps_previous_file(tmp_path, monkeypatch):
    reg = R.Registry(str(tmp_path / 'reg'))
    reg.register(_entry(1), artifacts=_art(tmp_path))
    before = open(reg.path, 'rb').read()
    real = os.replace
    monkeypatch.setattr(os, 'replace', lambda a, b: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError):
        reg.register(_entry(2), artifacts=_art(tmp_path, 'a2'))
    monkeypatch.setattr(os, 'replace', real)
    assert open(reg.path, 'rb').read() == before
    fresh = R.Registry(str(tmp_path / 'reg'))
    assert [e['id'] for e in fresh.entries()] == ['fut-2026-11-01-fut1']               # the failed registration left no entry


def test_corrupt_registry_uses_bak_then_quarantines(tmp_path):
    root = tmp_path / 'reg'
    reg = R.Registry(str(root))
    reg.register(_entry(1), artifacts=_art(tmp_path))
    reg.register(_entry(2), artifacts=_art(tmp_path, 'a2'))                            # now .bak holds the 1-entry version
    open(reg.path, 'w').write('{not json')
    again = R.Registry(str(root))
    assert [e['id'] for e in again.entries()] == ['fut-2026-11-01-fut1'] and again.warning
    assert any(f.startswith('registry.json.corrupt-') for f in os.listdir(root))
    open(again.path, 'w').write('garbage')
    open(again.path + '.bak', 'w').write('garbage too')
    empty = R.Registry(str(root))
    assert empty.entries() == [] and empty.warning                                      # never raises into the bot


def test_entries_are_copies(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    rid = reg.register(_entry(1), artifacts=_art(tmp_path))
    reg.entries()[0]['status'] = 'hacked'
    reg.get(rid)['wf']['n'] = 999
    assert reg.get(rid)['status'] == 'challenger' and reg.get(rid)['wf']['n'] == 10


def test_flags_are_stored_and_do_not_change_status(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    rid = reg.register(_entry(1), artifacts=_art(tmp_path))
    reg.set_flag(rid, 'drift', True)
    assert reg.get(rid)['flags']['drift'] is True and reg.get(rid)['status'] == 'challenger'
    reg.set_flag(rid, 'drift', False)
    assert reg.get(rid)['flags']['drift'] is False


def test_orphan_artifact_dir_from_a_crash_does_not_block_the_id(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    os.makedirs(reg.model_dir('fut-2026-11-01-fut1'))                                   # left behind by a killed registration
    open(os.path.join(reg.model_dir('fut-2026-11-01-fut1'), 'stale.txt'), 'w').write('x')
    reg.register(_entry(1), artifacts=_art(tmp_path))
    assert not os.path.exists(os.path.join(reg.model_dir('fut-2026-11-01-fut1'), 'stale.txt'))


def test_two_models_trained_the_same_day_get_different_champion_ids(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    a = reg.ensure_champion({'trained_at': '2026-10-30T01:00:00', 'feature_set': 'xs1'}, kind='spot')
    b = reg.ensure_champion({'trained_at': '2026-10-30T09:00:00', 'feature_set': 'xs1'}, kind='spot')
    assert a != b and reg.get(a)['status'] == 'retired'
