"""T1.3: the trainer -> bot hand-off package for a futures challenger (a small .tar.gz, sent by the JOB over Telegram, imported by the owner
with /import_model). Pure local file work plus (job side only) one Telegram sendDocument; no bot/execution/trades imports.

Package = manifest.json + model_L.txt + model_S.txt + meta.json + wf.json + wf_report.txt, every file sha256-checked, exact name allow-list,
size caps, no links/dirs/duplicates. Nothing in it is ever executed or unpickled (LightGBM text models + JSON only).
"""
import hashlib
import io
import json
import os
import re
import tarfile
import time

import universe as U

FORMAT = 1
KIND = 'futures-challenger'
FILES = ('model_L.txt', 'model_S.txt', 'meta.json', 'wf.json', 'wf_report.txt')
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_PACKAGE_BYTES = 20 * 1024 * 1024          # the Telegram bot download limit
_ID_SAFE = re.compile(r'[^A-Za-z0-9._-]')


class PackageError(Exception):
    pass


def _sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------------------------------------------- walk-forward summary
_TIER10 = re.compile(r'-- trade tier vol24 >= 10M\$ --(.*?)(?=-- trade tier|\Z)', re.S)
_PORT = re.compile(r'PORTFOLIO\s+n=(\d+)\s+meanR=([+-][\d.]+) SE=([\d.]+) win=(\d+)% PF=([\d.]+) /mo=[\d.]+\s+maxDD=([+-][\d.]+)%')
_MTM = re.compile(r'maxDD\(MTM[^)]*\)=([+-][\d.]+)%')
_HALF_LINE = re.compile(r'by half\s*:(.*)')
_PURGE = re.compile(r'purge>=(\d+)h')
_HALF = re.compile(r'(\d{4}H[12]): n=(\d+)(?: ([+-][\d.]+))?')


def parse_wf(report_text, folds):
    """The portfolio headline of the 10M$ tier (the trade tier), half-years and per-fold thresholds/signal rates out of the stage-F report.
    Tolerant: a number that cannot be parsed is None (the report text itself always travels in the package)."""
    s = {'n': None, 'mean_R': None, 'se_R': None, 'win_pct': None, 'pf': None, 'max_dd_realised_pct': None, 'max_dd_mtm_pct': None,
         'by_half': {}, 'folds': []}
    t = _TIER10.search(report_text or '')
    sec = t.group(1) if t else ''
    m = _PORT.search(sec)
    if m:
        s.update(n=int(m.group(1)), mean_R=float(m.group(2)), se_R=float(m.group(3)), win_pct=int(m.group(4)), pf=float(m.group(5)),
                 max_dd_realised_pct=float(m.group(6)))
    mm = _MTM.search(sec)
    if mm:
        s['max_dd_mtm_pct'] = float(mm.group(1))
    hl = _HALF_LINE.search(sec)
    if hl:
        for h in _HALF.finditer(hl.group(1)):
            s['by_half'][h.group(1)] = {'n': int(h.group(2)), 'mean_R': float(h.group(3)) if h.group(3) else None}
    if isinstance(folds, list):
        for f in folds:
            if isinstance(f, dict):
                s['folds'].append({k: f.get(k) for k in ('thr_L', 'thr_S', 'signal_rate', 'signals', 'thr_policy') if k in f})
    return s


# ---------------------------------------------------------------------------------------------------- job side: build
def _find_model_dir(workdir, version=None):
    root = os.path.join(workdir, 'models_fut')
    if not os.path.isdir(root):
        raise PackageError(f'no models_fut directory in {workdir}')
    versions = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, 'meta.json')))
    if version:
        if version not in versions:
            raise PackageError(f'model version {version} not found (have: {", ".join(versions) or "none"})')
        return version, os.path.join(root, version)
    if not versions:
        raise PackageError('no trained model found (stage E has not run)')
    return versions[-1], os.path.join(root, versions[-1])


def build_package(workdir, out_dir, version=None):
    """PACK-ONLY (no retraining): the existing model + its meta + the walk-forward report/folds of the SAME build. Returns the path."""
    ver, mdir = _find_model_dir(workdir, version)
    with open(os.path.join(mdir, 'meta.json'), 'rb') as f:
        meta_b = f.read()
    meta = json.loads(meta_b)
    if meta.get('feature_set') != U.FUT_FEATURE_SET or meta.get('kind') != 'futures':
        raise PackageError(f'meta.json is not a {U.FUT_FEATURE_SET} futures model')
    rp, fp = os.path.join(workdir, 'wf_report.txt'), os.path.join(workdir, 'wf_folds.json')
    if not (os.path.isfile(rp) and os.path.isfile(fp)):
        raise PackageError('wf_report.txt / wf_folds.json missing: the model needs the walk-forward report of its own build')
    report = open(rp, encoding='utf-8').read()
    folds = json.load(open(fp, encoding='utf-8'))
    pm = _PURGE.search(report)
    if not pm:
        raise PackageError('the walk-forward report does not state its purge/embargo (purge>=Nh): refusing to attest it')
    wf = {'embargo_hours': int(pm.group(1)), 'purged': True, 'policy': 'train_q95', 'model_version': ver, 'data_window': meta.get('data_window'),
          'summary': parse_wf(report, folds.get('folds') if isinstance(folds, dict) else folds), 'source': 'stage F of the same job build'}
    blobs = {'model_L.txt': open(os.path.join(mdir, 'model_L.txt'), 'rb').read(), 'model_S.txt': open(os.path.join(mdir, 'model_S.txt'), 'rb').read(),
             'meta.json': meta_b, 'wf.json': json.dumps(wf, indent=1).encode(), 'wf_report.txt': report.encode('utf-8')}
    return _write(blobs, out_dir, ver)


def _write(blobs, out_dir, ver):
    manifest = {'format': FORMAT, 'kind': KIND, 'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'files': {n: {'sha256': _sha(b), 'size': len(b)} for n, b in blobs.items()}}
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f'fut_challenger_{_ID_SAFE.sub("_", ver)}.tar.gz')
    members = [('manifest.json', json.dumps(manifest, indent=1).encode())] + [(n, blobs[n]) for n in FILES]
    tmp = path + '.tmp'
    with tarfile.open(tmp, 'w:gz') as tf:
        for name, b in members:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode = len(b), int(time.time()), 0o644
            tf.addfile(ti, io.BytesIO(b))
    os.replace(tmp, path)
    return path


def send_document(path, token, chat_id, caption='', timeout=60):
    """Job side only: ONE sendDocument with the JOB's own token (never the live bot's)."""
    import requests
    with open(path, 'rb') as f:
        r = requests.post(f'https://api.telegram.org/bot{token}/sendDocument', data={'chat_id': chat_id, 'caption': caption[:900]},
                          files={'document': (os.path.basename(path), f)}, timeout=timeout)
    r.raise_for_status()
    return True


# ---------------------------------------------------------------------------------------------------- bot side: verify
def read_package(data):
    """bytes of a .tar.gz -> {'manifest', 'files': {name: bytes}, 'meta', 'wf'}. Raises PackageError on ANYTHING unexpected."""
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackageError('package too large')
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode='r:gz')
    except Exception:  # noqa: BLE001
        raise PackageError('not a valid .tar.gz')
    try:
        return _read_open(tf)
    except PackageError:
        raise
    except (ValueError, RecursionError, TypeError, KeyError, OSError, EOFError, tarfile.TarError) as e:
        raise PackageError(f'unreadable package ({e.__class__.__name__})')


def _read_open(tf):
    files, names = {}, []
    total = 0
    with tf:
        for m in tf:                                   # LAZY: never build the whole member list of a hostile archive
            if len(names) >= len(FILES) + 1:
                raise PackageError('too many members')
            if not m.isreg() or m.name not in ('manifest.json',) + FILES or m.name in names:
                raise PackageError(f'unexpected member {m.name!r}')
            if m.size > MAX_FILE_BYTES:
                raise PackageError(f'{m.name} is too large')
            total += m.size
            if total > MAX_PACKAGE_BYTES:
                raise PackageError('package expands to too much data')
            names.append(m.name)
            files[m.name] = tf.extractfile(m).read(MAX_FILE_BYTES + 1)
            if len(files[m.name]) != m.size:
                raise PackageError(f'{m.name} is truncated')
    missing = [n for n in ('manifest.json',) + FILES if n not in files]
    if missing:
        raise PackageError(f'missing files: {", ".join(missing)}')
    try:
        manifest = json.loads(files.pop('manifest.json'))
    except ValueError:
        raise PackageError('manifest.json is not valid JSON')
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT or manifest.get('kind') != KIND or not isinstance(manifest.get('files'), dict):
        raise PackageError('not a futures-challenger package (format/kind)')
    if set(manifest['files']) != set(FILES):
        raise PackageError('manifest does not list exactly the expected files')
    for n in FILES:
        ent = manifest['files'][n]
        if not isinstance(ent, dict) or ent.get('sha256') != _sha(files[n]) or ent.get('size') != len(files[n]):
            raise PackageError(f'{n}: sha256/size does not match the manifest')
    try:
        meta, wf = json.loads(files['meta.json']), json.loads(files['wf.json'])
    except ValueError:
        raise PackageError('meta.json / wf.json is not valid JSON')
    if not isinstance(meta, dict) or not isinstance(wf, dict):
        raise PackageError('meta.json / wf.json have the wrong shape')
    if meta.get('feature_set') != U.FUT_FEATURE_SET or meta.get('kind') != 'futures':
        raise PackageError(f'the model is not a {U.FUT_FEATURE_SET} futures model')
    if not isinstance(wf.get('embargo_hours'), (int, float)) or wf['embargo_hours'] < U.EMBARGO_HOURS or wf.get('purged') is not True:
        raise PackageError(f'the walk-forward report must state embargo_hours >= {U.EMBARGO_HOURS} and purged = true')
    for k in ('thr_L', 'thr_S'):
        v = meta.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v or abs(v) > 1e6:
            raise PackageError(f'meta.json needs a numeric {k}')
    if not (isinstance(meta.get('features'), list) and all(isinstance(x, str) for x in meta['features'])):
        raise PackageError('meta.json needs a feature list')
    for n in ('model_L.txt', 'model_S.txt'):
        head = files[n][:64].decode('utf-8', 'replace')
        if not head.startswith('tree'):
            raise PackageError(f'{n} is not a LightGBM text model')
    return {'manifest': manifest, 'files': files, 'meta': meta, 'wf': wf}


def model_id(meta):
    """fut-<trained_at>-fut1 (registry id rules: letters, digits, . _ -)."""
    ta = _ID_SAFE.sub('', str(meta.get('trained_at', 'unknown')).replace(' ', 'T').replace(':', ''))
    return f'fut-{ta}-{U.FUT_FEATURE_SET}'


def entry_from_package(pkg):
    meta, wf = pkg['meta'], pkg['wf']
    return dict(id=model_id(meta), type='entry', kind='futures', feature_set=U.FUT_FEATURE_SET, trained_at=str(meta.get('trained_at', '')),
                data_window=meta.get('data_window'), universe_hash=meta.get('universe_hash'), params=meta.get('params') or {},
                thr_policy={'name': wf.get('policy', 'train_q95'), 'thr_L': meta.get('thr_L'), 'thr_S': meta.get('thr_S')},
                wf=dict(wf), source='import_model', notes=f"package sha256 {_sha(json.dumps(pkg['manifest'], sort_keys=True).encode())[:12]}")


def write_artifacts(pkg, dest):
    os.makedirs(dest, exist_ok=True)
    for n in ('model_L.txt', 'model_S.txt', 'meta.json', 'wf.json', 'wf_report.txt'):
        with open(os.path.join(dest, n), 'wb') as f:
            f.write(pkg['files'][n])
    if pkg.get('feature_ref') is not None and 'feature_ref.json' in pkg['files']:      # A39: a spot package's VALIDATED drift reference (spot_pack dropped a malformed one); read by drift_features only
        with open(os.path.join(dest, 'feature_ref.json'), 'wb') as f:
            f.write(pkg['files']['feature_ref.json'])
    return dest


_VALIDATE = "import sys\nimport numpy as np\nimport lightgbm as lgb\nd, n = sys.argv[1], int(sys.argv[2])\nfor side in 'LS':\n    b = lgb.Booster(model_file=d + '/model_' + side + '.txt')\n    if b.num_feature() != n:\n        sys.exit(3)\n    if not np.isfinite(b.predict(np.zeros((2, n)))).all():\n        sys.exit(4)\n"
_CHILD_ENV = ('PATH', 'SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR', 'HOME', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH')


def validate_models_in_child(dirpath, n_features, timeout=60):
    """A crafted LightGBM text file must not be parsed by the live bot's own process first: load both models and predict one dummy row in a
    CHILD process (scrubbed environment, timeout). Raises PackageError on any failure."""
    import subprocess
    import sys
    env = {k: os.environ[k] for k in _CHILD_ENV if k in os.environ}
    try:
        r = subprocess.run([sys.executable, '-c', _VALIDATE, dirpath, str(int(n_features))], env=env, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PackageError('model check timed out')
    except Exception as e:  # noqa: BLE001
        raise PackageError(f'model check could not run ({e.__class__.__name__})')
    if r.returncode != 0:
        raise PackageError(f'LightGBM cannot load/predict with these models (exit {r.returncode})')
