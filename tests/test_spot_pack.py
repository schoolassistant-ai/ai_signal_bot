"""spot_pack: the package / manifest / latest.json formats the bot will read (T1.5b). Pure, no network."""
import io
import json
import tarfile

import pytest

import spot_pack as SP

MODEL = b'tree\nversion=v4\nnum_class=1\n'


def blobs(**over):
    meta = {'features': ['a', 'b'], 'thr_L': 0.2, 'thr_S': 0.3, 'feature_set': 'xs1-ref', 'trained_at': '2026-11-01 00:00:00'}
    wf = {'purged': True, 'embargo_hours': 48, 'policy': 'train_q95', 'evidence_kind': 'refit', 'recipe_ok': {'verdict': 'pass'}, 'superiority': {'verdict': 'n/a'}}
    b = {'model_L.txt': MODEL, 'model_S.txt': MODEL, 'meta.json': SP.dumps(meta), 'wf.json': SP.dumps(wf), 'wf_report.txt': b'report'}
    b.update(over)
    return b


def test_roundtrip_and_deterministic_bytes():
    p1, m1, man = SP.build_package(blobs(), 'spot-20261101-xs1-ref-abcd1234', created_at='2026-11-02T03:20:00Z')
    p2, _, _ = SP.build_package(blobs(), 'spot-20261101-xs1-ref-abcd1234', created_at='2026-11-02T03:20:00Z')
    assert p1 == p2                                                                         # same inputs -> same bytes (the version id carries the hash)
    pkg = SP.verify_package(p1, expect_sha256=SP.sha(p1))
    assert pkg['manifest']['version'] == 'spot-20261101-xs1-ref-abcd1234' and pkg['meta']['thr_L'] == 0.2 and SP.sha(m1) == SP.sha(SP.dumps(man))
    e = SP.entry_fields(pkg)
    assert e['id'] == 'spot-20261101-xs1-ref-abcd1234' and e['kind'] == 'spot' and e['feature_set'] == 'xs1-ref' and e['wf']['evidence_kind'] == 'refit' and e['source'] == 'bucket'


def _retar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, b in members:
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    return buf.getvalue()


def _members(pkg_bytes):
    with tarfile.open(fileobj=io.BytesIO(pkg_bytes), mode='r:gz') as tf:
        return [(m.name, tf.extractfile(m).read()) for m in tf]


def test_tampering_is_refused():
    p, _, _ = SP.build_package(blobs(), 'spot-v1')
    with pytest.raises(SP.PackError, match='differs from latest'):
        SP.verify_package(p, expect_sha256='0' * 64)
    mem = dict(_members(p))
    bad = dict(mem)
    bad['model_L.txt'] = MODEL + b'x'                                                     # sha256 / size differ from the manifest
    with pytest.raises(SP.PackError, match='model_L.txt'):
        SP.verify_package(_retar(list(bad.items())))
    with pytest.raises(SP.PackError, match='unexpected archive member'):
        SP.verify_package(_retar(list(mem.items()) + [('evil.py', b'x')]))
    with pytest.raises(SP.PackError, match='unexpected archive member'):
        SP.verify_package(_retar(list(mem.items()) + [('model_L.txt', MODEL)]))               # duplicate
    with pytest.raises(SP.PackError, match='allow-list'):
        SP.verify_package(_retar([kv for kv in mem.items() if kv[0] != 'wf.json']))
    with pytest.raises(SP.PackError, match='not a valid package'):
        SP.verify_package(b'not a tar')


def test_models_wf_and_meta_must_be_sane():
    for b, msg in ((blobs(**{'model_S.txt': b'import os'}), 'LightGBM'),
                   (blobs(**{'wf.json': SP.dumps({'purged': False, 'embargo_hours': 48})}), 'purged'),
                   (blobs(**{'wf.json': SP.dumps({'purged': True, 'embargo_hours': 24})}), 'embargo'),
                   (blobs(**{'meta.json': SP.dumps({'features': ['a'], 'thr_L': 'x', 'thr_S': 1})}), 'thr_L'),
                   (blobs(**{'meta.json': SP.dumps({'features': [], 'thr_L': 1, 'thr_S': 1})}), 'feature list')):
        p, _, _ = SP.build_package(b, 'spot-v1')
        with pytest.raises(SP.PackError, match=msg):
            SP.verify_package(p)
    for bad in ('', 'a/b', 'x' * 81, '../x'):
        with pytest.raises(SP.PackError, match='invalid version'):
            SP.check_version(bad)
    with pytest.raises(SP.PackError):
        SP.build_package({'model_L.txt': MODEL}, 'spot-v1')


def test_latest_json_shape_and_key_consistency():
    ev = {'kind': 'refit', 'recipe_ok': 'pass', 'superiority': 'n/a'}
    d = SP.read_latest(SP.latest_json('spot-v1', 'a' * 64, 123, 'b' * 64, ev, previous={'version': 'spot-v0', 'package_sha256': 'c' * 64}))
    assert d['package_key'] == 'spot/spot-v1/package.tar.gz' and d['manifest_key'] == 'spot/spot-v1/manifest.json' and d['previous']['version'] == 'spot-v0' and d['evidence'] == ev
    good = json.loads(SP.latest_json('spot-v1', 'a' * 64, 1, 'b' * 64, ev))
    for k, v in (('package_sha256', 'zz'), ('package_key', 'spot/other/package.tar.gz'), ('kind', 'futures-challenger'), ('schema', 2), ('version', '../x')):
        with pytest.raises(SP.PackError):
            SP.read_latest(json.dumps(dict(good, **{k: v})))
    with pytest.raises(SP.PackError):
        SP.read_latest(b'nope')


def test_the_module_has_no_bot_or_network_imports():
    src = open(SP.__file__, encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import requests', 'urllib', 'socket', 'import pickle'):
        assert bad not in src, bad
