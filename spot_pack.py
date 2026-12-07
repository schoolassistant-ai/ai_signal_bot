"""T1.5: the package + manifest + latest.json formats of the monthly SPOT retraining job (pure, no network, no bot imports). The BOT side (Lane A's T1.5b) uses
`verify_package` / `read_latest` / `entry_fields` to turn a bucket object into a CHALLENGER registry entry; nothing in a package is ever executed or unpickled
(LightGBM text models + JSON only).

SCHEMAS (all JSON, UTF-8, sort_keys):
 latest.json  (bucket key `spot/latest.json`, written LAST = the single commit point)
   {"schema": 1, "kind": "spot-challenger", "version": "<id>", "package_key": "spot/<id>/package.tar.gz", "package_sha256": hex, "package_size": int,
    "manifest_key": "spot/<id>/manifest.json", "manifest_sha256": hex, "created_at": iso, "previous": {"version": id, "package_sha256": hex} | null,
    "evidence": {"kind": "refit", "recipe_ok": "pass", "superiority": "n/a", "sanity_warn": bool, "sanity": {gate d numbers}}}
 manifest.json (also the first member of the package)
   {"schema": 1, "kind": "spot-challenger", "version": id, "created_at": iso, "feature_set": "xs1-ref", "trained_at": str, "files": {name: {"sha256", "size"}},
    "evidence": <wf.json "evidence_summary">, "provenance": {...}}
 wf.json (the walk-forward evidence block, written by the job, never by the bot)
   {"schema": 1, "embargo_hours": 48, "purged": true, "evidence_kind": "refit" | "variant", "policy": "train_q95", "tier_usd": 5000000.0,
    "summary": {"n", "mean_R", "se_R", "win_pct", "pf", "max_dd_realised_pct", "max_dd_mtm_pct", "calmar", "trades_per_month", "by_half": {half: {"n","mean_R"}},
                "long_short": {...}, "folds": [...]},
    "recipe_ok":   {"verdict": "pass" | "fail", "criteria": {"gates_pass", "mean_R_positive", "mtm_maxdd_vs_reference" (true|false|null), "half_years_positive": {...}},
                    "reference": {...} | null, "first_run": bool},
    "superiority": {"verdict": "n/a" | "pass" | "fail", "reason": str},
    "sanity_warn": bool, "sanity": {"signal_rate", "champion_signal_rate_same_rows", "rate_ratio_to_champion", "rank_corr_champion", ...}   (gate d is warning-only since 2026-11-23; recipe_ok.criteria.sanity_warn too)
    "gates": {"a_recipe_control": {...}, "b_feature_parity": {...}, "c_no_lookahead": {...}, "d_sanity": {...}},
    "provenance": {"code_commit", "params", "threads", "window", "coins", "rows", "input_hash"}}
 promotion minimum 7 (T1.4): evidence_kind "refit" -> recipe_ok.verdict == "pass" (superiority is "n/a"); evidence_kind "variant" (T1.7) -> superiority.verdict == "pass".
"""
import hashlib
import io
import json
import re
import tarfile
import time

FORMAT = 1
KIND = 'spot-challenger'
FILES = ('model_L.txt', 'model_S.txt', 'meta.json', 'wf.json', 'wf_report.txt')
OPTIONAL = ('feature_ref.json',)                  # drift detector reference (feature_ref.py); packages built before 2026-12-07 do not have it
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
_ID = re.compile(r'^[A-Za-z0-9._-]{1,80}$')
_HEX = re.compile(r'^[0-9a-f]{64}$')


class PackError(Exception):
    pass


def sha(b):
    return hashlib.sha256(b).hexdigest()


def dumps(obj):
    return json.dumps(obj, indent=1, sort_keys=True, default=str).encode('utf-8')


def check_version(v):
    if not isinstance(v, str) or not _ID.match(v):
        raise PackError('invalid version id (letters, digits, . _ - only)')
    return v


def build_package(blobs, version, created_at=None, evidence_summary=None, provenance=None):
    """blobs: {name: bytes} for exactly FILES plus any of OPTIONAL. Returns (package_bytes, manifest_bytes, manifest dict)."""
    check_version(version)
    if not set(FILES) <= set(blobs) <= set(FILES + OPTIONAL):
        raise PackError(f'package needs exactly {FILES} (+ optional {OPTIONAL})')
    names = FILES + tuple(n for n in OPTIONAL if n in blobs)
    if 'feature_ref.json' in blobs:
        check_feature_ref(blobs['feature_ref.json'], json.loads(blobs['meta.json']).get('features'))
    manifest = {'schema': FORMAT, 'kind': KIND, 'version': version, 'created_at': created_at or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'feature_set': json.loads(blobs['meta.json']).get('feature_set'), 'trained_at': str(json.loads(blobs['meta.json']).get('trained_at', '')),
                'files': {n: {'sha256': sha(blobs[n]), 'size': len(blobs[n])} for n in names},
                'evidence': evidence_summary or {}, 'provenance': provenance or {}}
    mb = dumps(manifest)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz', format=tarfile.PAX_FORMAT) as tf:
        for name, b in [('manifest.json', mb)] + [(n, blobs[n]) for n in names]:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode, ti.uid, ti.gid = len(b), 0, 0o644, 0, 0          # mtime 0: the same inputs give the same bytes (the version id carries the hash)
            tf.addfile(ti, io.BytesIO(b))
    data = buf.getvalue()
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackError('package too large')
    return data, mb, manifest


def verify_package(data, expect_sha256=None):
    """bytes of a .tar.gz -> {'manifest', 'files', 'meta', 'wf'}. Raises PackError on ANYTHING unexpected: size, member names (exact allow-list), types, duplicates,
    manifest schema, a sha256 or size mismatch, models that do not look like LightGBM text, an evidence block without embargo/purge."""
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackError('package too large')
    if expect_sha256 is not None and sha(data) != expect_sha256:
        raise PackError('package sha256 differs from latest.json')
    files, total = {}, 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tf:
            for m in tf:
                if not m.isreg() or m.name not in (('manifest.json',) + FILES + OPTIONAL) or m.name in files:
                    raise PackError(f'unexpected archive member {m.name!r}')
                if m.size > MAX_FILE_BYTES:
                    raise PackError(f'{m.name} too large')
                total += m.size
                if total > MAX_PACKAGE_BYTES:
                    raise PackError('package unpacks to too much')
                files[m.name] = tf.extractfile(m).read(MAX_FILE_BYTES + 1)
    except PackError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PackError(f'not a valid package ({e.__class__.__name__})') from None
    if not set(('manifest.json',) + FILES) <= set(files) <= set(('manifest.json',) + FILES + OPTIONAL):
        raise PackError('package members differ from the allow-list')
    try:
        manifest = json.loads(files.pop('manifest.json'))
    except ValueError:
        raise PackError('manifest.json is not valid JSON') from None
    if not isinstance(manifest, dict) or manifest.get('schema') != FORMAT or manifest.get('kind') != KIND:
        raise PackError('unsupported manifest')
    check_version(manifest.get('version'))
    listed = manifest.get('files')
    if not isinstance(listed, dict) or set(listed) != set(files):
        raise PackError('manifest file list differs from the allow-list')
    for n in listed:
        e = listed[n]
        if not (isinstance(e, dict) and _HEX.match(str(e.get('sha256'))) and e.get('size') == len(files[n]) and e['sha256'] == sha(files[n])):
            raise PackError(f'{n}: sha256/size differs from the manifest')
    for n in ('model_L.txt', 'model_S.txt'):
        if not files[n][:64].decode('utf-8', 'replace').startswith('tree'):
            raise PackError(f'{n} is not a LightGBM text model')
    try:
        meta, wf = json.loads(files['meta.json']), json.loads(files['wf.json'])
    except ValueError:
        raise PackError('meta.json / wf.json is not valid JSON') from None
    if not (isinstance(meta, dict) and isinstance(meta.get('features'), list) and meta['features']):
        raise PackError('meta.json needs a feature list')
    for k in ('thr_L', 'thr_S'):
        if not isinstance(meta.get(k), (int, float)) or isinstance(meta.get(k), bool) or meta[k] != meta[k]:
            raise PackError(f'meta.json needs a numeric {k}')
    if not (isinstance(wf, dict) and wf.get('purged') is True and isinstance(wf.get('embargo_hours'), (int, float)) and wf['embargo_hours'] >= 48):
        raise PackError('wf.json must state purged = true and embargo_hours >= 48')
    fref, warnings = None, []
    if 'feature_ref.json' in files:                     # integrity (manifest sha256 / size) was checked above like every member; a malformed CONTENT is only dropped:
        try:                                            # the bot does not trade on it (drift detector input), so it never blocks an otherwise valid package
            fref = check_feature_ref(files['feature_ref.json'], meta.get('features'))
        except PackError as e:
            warnings.append(f'feature_ref.json ignored: {e}')
    return {'manifest': manifest, 'files': files, 'meta': meta, 'wf': wf, 'feature_ref': fref, 'warnings': warnings}


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x not in (float('inf'), float('-inf'))


def check_feature_ref(b, features):
    """feature_ref.json bytes -> dict, or PackError (never any other exception): schema 1, kind feature-ref, one entry per meta feature IN ORDER, each with 9 finite
    non-decreasing edges and 10 shares >= 0 summing to 1 (or both null when the feature had no finite value), nan_share in [0, 1]."""
    try:
        return _check_feature_ref(b, features)
    except PackError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PackError(f'feature_ref.json is malformed ({e.__class__.__name__})') from None


def _check_feature_ref(b, features):
    try:
        d = json.loads(b)
    except ValueError:
        raise PackError('feature_ref.json is not valid JSON') from None
    if not isinstance(d, dict) or d.get('schema') != 1 or d.get('kind') != 'feature-ref' or not isinstance(d.get('features'), list):
        raise PackError('unsupported feature_ref.json')
    if [f.get('name') if isinstance(f, dict) else None for f in d['features']] != list(features or []):
        raise PackError('feature_ref.json features differ from meta.json')
    for f in d['features']:
        e, s, ns = f.get('edges'), f.get('share'), f.get('nan_share')
        if not (_num(ns) and 0 <= ns <= 1):
            raise PackError(f"feature_ref.json: bad nan_share for {f['name']}")
        if e is None and s is None:
            continue
        if not (isinstance(e, list) and len(e) == 9 and all(_num(x) for x in e) and all(e[i] <= e[i + 1] for i in range(8))):
            raise PackError(f"feature_ref.json: bad edges for {f['name']}")
        if not (isinstance(s, list) and len(s) == 10 and all(_num(x) and x >= 0 for x in s) and abs(sum(s) - 1.0) < 1e-4):
            raise PackError(f"feature_ref.json: bad shares for {f['name']}")
    return d


def read_latest(data):
    """latest.json bytes -> dict (validated shape). The bot compares package_sha256 / manifest_sha256 with the downloaded bytes."""
    try:
        d = json.loads(data)
    except ValueError:
        raise PackError('latest.json is not valid JSON') from None
    if not isinstance(d, dict) or d.get('schema') != FORMAT or d.get('kind') != KIND:
        raise PackError('unsupported latest.json')
    check_version(d.get('version'))
    for k in ('package_sha256', 'manifest_sha256'):
        if not _HEX.match(str(d.get(k))):
            raise PackError(f'latest.json: bad {k}')
    for k, want in (('package_key', 'package.tar.gz'), ('manifest_key', 'manifest.json')):
        if d.get(k) != f"spot/{d['version']}/{want}":
            raise PackError(f'latest.json: {k} does not match the version')
    return d


def latest_json(version, package_sha256, package_size, manifest_sha256, evidence, previous=None, created_at=None):
    return dumps({'schema': FORMAT, 'kind': KIND, 'version': check_version(version), 'package_key': f'spot/{version}/package.tar.gz', 'package_sha256': package_sha256,
                  'package_size': int(package_size), 'manifest_key': f'spot/{version}/manifest.json', 'manifest_sha256': manifest_sha256,
                  'created_at': created_at or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'previous': previous, 'evidence': evidence})


def entry_fields(pkg):
    """What the bot-side import needs to build a registry entry (a CHALLENGER only; never a champion pointer)."""
    meta, wf, man = pkg['meta'], pkg['wf'], pkg['manifest']
    return dict(id=man['version'], type='entry', kind='spot', feature_set=meta.get('feature_set'), trained_at=str(meta.get('trained_at', '')),
                thr_policy={'name': wf.get('policy', 'train_q95'), 'thr_L': meta.get('thr_L'), 'thr_S': meta.get('thr_S')}, wf=dict(wf), source='bucket',
                notes=f"package sha256 {sha(dumps(man))[:12]}")
