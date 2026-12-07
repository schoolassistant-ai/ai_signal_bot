"""feature_ref.json: the training feature reference in the spot model package (drift detector, docs/DESIGN_DRIFT_DETECTOR.md section 3). Pure, no network."""
import io
import json
import tarfile

import numpy as np
import pytest

import feature_ref as FR
import futures_data as FD
import monthly_job as M
import spot_pack as SP
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world, _ok_block)  # noqa: F401
from test_spot_pack import blobs


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def test_deciles_shares_ties_and_missing():
    rng = np.random.default_rng(0)
    d = FR.column_ref(rng.normal(0, 1, 10000))
    assert len(d['edges']) == 9 and all(abs(s - 0.1) < 0.002 for s in d['share']) and d['nan_share'] == 0.0
    hour = np.tile(np.arange(24, dtype=float), 100)                        # heavy ties: the shares follow the shared bin rule exactly
    d = FR.column_ref(hour)
    b = FR.bin_of(d['edges'], hour)
    assert d['share'] == [round(float((b == k).mean()), 6) for k in range(10)] and abs(sum(d['share']) - 1) < 1e-5
    x = np.r_[np.full(30, np.nan), np.arange(70.0), [np.inf]]
    d = FR.column_ref(x)
    assert d['n'] == 101 and d['n_finite'] == 70 and abs(d['nan_share'] - 31 / 101) < 1e-6
    assert FR.column_ref(np.full(5, np.nan))['edges'] is None
    assert FR.bin_of([1, 2], [np.nan, 0, 1, 5]).tolist() == [-1, 0, 1, 2]


def _ref(features, **over):
    rng = np.random.default_rng(1)
    X = rng.normal(0, 1, (500, len(features))).astype(np.float32)
    d = FR.build(X, np.arange(0, 500, 2), features, trained_at='2026-11-01')
    d.update(over)
    return d


def test_package_with_and_without_the_reference():
    p_old, _, _ = SP.build_package(blobs(), 'v-old')
    assert SP.verify_package(p_old)['feature_ref'] is None                  # packages made before 2026-12-07 stay valid
    ref = _ref(['a', 'b'])
    p, _, man = SP.build_package(blobs(**{'feature_ref.json': SP.dumps(ref)}), 'v-new')
    pkg = SP.verify_package(p)
    assert 'feature_ref.json' in man['files'] and [f['name'] for f in pkg['feature_ref']['features']] == ['a', 'b'] and pkg['feature_ref']['source']['rows'] == 250
    with pytest.raises(SP.PackError, match='differ from meta'):
        SP.build_package(blobs(**{'feature_ref.json': SP.dumps(_ref(['b', 'a']))}), 'v-x')
    bad = _ref(['a', 'b'])
    bad['features'][0]['share'][0] += 0.5
    with pytest.raises(SP.PackError, match='bad shares'):
        SP.build_package(blobs(**{'feature_ref.json': SP.dumps(bad)}), 'v-x')
    with pytest.raises(SP.PackError):
        SP.build_package(blobs(**{'other.json': b'{}'}), 'v-x')


def _members(p):
    with tarfile.open(fileobj=io.BytesIO(p), mode='r:gz') as tf:
        return [(m.name, tf.extractfile(m).read()) for m in tf]


def _retar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for n, b in members:
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    return buf.getvalue()


def test_tampered_or_unlisted_reference_is_rejected():
    p, _, _ = SP.build_package(blobs(**{'feature_ref.json': SP.dumps(_ref(['a', 'b']))}), 'v-new')
    mem = _members(p)
    t = [(n, (b + b' ' if n == 'feature_ref.json' else b)) for n, b in mem]
    with pytest.raises(SP.PackError, match='sha256/size'):
        SP.verify_package(_retar(t))
    dropped = [(n, b) for n, b in mem if n != 'feature_ref.json']              # listed in the manifest but missing
    with pytest.raises(SP.PackError, match='allow-list'):
        SP.verify_package(_retar(dropped))
    p_old, _, _ = SP.build_package(blobs(), 'v-old')
    added = _members(p_old) + [('feature_ref.json', SP.dumps(_ref(['a', 'b'])))]  # present but not in the manifest
    with pytest.raises(SP.PackError, match='allow-list'):
        SP.verify_package(_retar(added))


def test_the_published_package_carries_the_reference_of_its_fit_rows(world, tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    s3 = FakeS3()
    r = M.run_monthly(cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True), loader=loader_for(world['raw']), s3=s3, notify=lambda t: None, log=lambda *a: None)
    assert r['status'] == 'published', r
    blob = dict(s3.puts)
    latest = SP.read_latest(blob['spot/latest.json'])
    pkg = SP.verify_package(blob[latest['package_key']], expect_sha256=latest['package_sha256'])
    fr = pkg['feature_ref']
    assert fr is not None and [f['name'] for f in fr['features']] == pkg['meta']['features'] and fr['source']['rows'] == pkg['meta']['train_rows']
    assert set(fr['gain_top']) == {'L', 'S'} and all(g['name'] in pkg['meta']['features'] for g in fr['gain_top']['L'])
    json.loads(pkg['files']['feature_ref.json'].decode('utf-8'), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))      # strict JSON: no NaN / Infinity


def _pkg_with_raw_ref(ref_bytes):
    """A package whose manifest correctly lists a feature_ref.json with these bytes (build_package would refuse them, so the members are assembled by hand)."""
    p_old, _, man = SP.build_package(blobs(), 'v-raw')
    man = dict(man, files=dict(man['files'], **{'feature_ref.json': {'sha256': SP.sha(ref_bytes), 'size': len(ref_bytes)}}))
    mem = [(n, b) for n, b in _members(p_old) if n != 'manifest.json']
    return _retar([('manifest.json', SP.dumps(man))] + mem + [('feature_ref.json', ref_bytes)])


@pytest.mark.parametrize('ref_bytes', [b'not json', b'[1, 2]', SP.dumps({'schema': 1, 'kind': 'feature-ref', 'features': [{'name': 'a'}, 'b']}),
                                       SP.dumps({'schema': 1, 'kind': 'feature-ref', 'features': [{'name': 'a', 'nan_share': 0, 'edges': 'x', 'share': None}, {'name': 'b', 'nan_share': 0}]}),
                                       SP.dumps(dict(_ref(['a', 'b']), features=[dict(_ref(['a', 'b'])['features'][0], share=[None] * 10), _ref(['a', 'b'])['features'][1]]))])
def test_a_malformed_reference_is_dropped_with_a_warning_never_rejects_the_package(ref_bytes):
    with pytest.raises(SP.PackError):                                         # the check itself only ever raises PackError
        SP.check_feature_ref(ref_bytes, ['a', 'b'])
    pkg = SP.verify_package(_pkg_with_raw_ref(ref_bytes))
    assert pkg['feature_ref'] is None and len(pkg['warnings']) == 1 and pkg['warnings'][0].startswith('feature_ref.json ignored')
    assert SP.entry_fields(pkg)['id'] == 'v-raw'
    assert SP.verify_package(SP.build_package(blobs(), 'v-ok')[0])['warnings'] == []


def test_a_reference_the_strict_check_rejects_is_left_out_and_the_job_still_publishes(world, tmp_path, monkeypatch):
    import feature_ref as FRm
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    real = FRm.build
    monkeypatch.setattr(FRm, 'build', lambda *a, **k: dict(real(*a, **k), features=[]))     # builds fine, but fails check_feature_ref (feature list differs)
    s3, logged = FakeS3(), []
    r = M.run_monthly(cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True), loader=loader_for(world['raw']), s3=s3, notify=lambda t: None, log=lambda *a: logged.append(' '.join(map(str, a))))
    assert r['status'] == 'published', r
    blob = dict(s3.puts)
    pkg = SP.verify_package(blob[SP.read_latest(blob['spot/latest.json'])['package_key']])
    assert pkg['feature_ref'] is None and 'feature_ref.json' not in pkg['manifest']['files'] and pkg['warnings'] == []
    assert any('feature_ref.json not written (PackError' in t for t in logged)
