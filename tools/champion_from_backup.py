"""ONE-COMMAND helper for the monthly job's recipe-control gate (T1.5 gate a): extract the live xs1-ref CHAMPION model (model_L.txt, model_S.txt, meta.json) from a daily
Telegram backup (the T0.3 main archive) into research/champion/xs1-ref/, where the job image finds it. Run it on your PC, then commit the folder:

    python tools/champion_from_backup.py path/to/smartbot_backup_YYYYMMDD_HHMMSS.tar.gz
    git add research/champion/xs1-ref && git commit -m "champion xs1-ref artifact"

Nothing else is read out of the archive (state.json etc. are never written anywhere); the archive is fully validated first (backup.read_archive: manifest, sha256 of every file,
no unsafe names). The three files are LightGBM text + JSON only, no secrets. Re-run after every promotion (the job refuses to publish without a matching artifact).
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
WANT = ('model_L.txt', 'model_S.txt', 'meta.json')
FEATURE_SET = 'xs1-ref'


def extract(archive, out_dir, force=False):
    import backup
    import challenger_pack as CP
    manifest, files = backup.read_archive(archive)
    got = {n: files.get('models/' + n) for n in WANT}
    missing = [n for n, b in got.items() if b is None]
    if missing:
        raise SystemExit(f'the archive has no models/{missing[0]}: not a backup of the bot data volume')
    meta = json.loads(got['meta.json'].decode('utf-8'))
    if meta.get('feature_set') != FEATURE_SET or not isinstance(meta.get('features'), list):
        raise SystemExit(f"the model in this backup is not {FEATURE_SET} (feature_set {meta.get('feature_set')!r}): the bundled 57-feature model is not the live champion")
    if os.path.exists(os.path.join(out_dir, 'meta.json')) and not force:
        raise SystemExit(f'{out_dir} already holds a champion: pass --force to replace it')
    os.makedirs(out_dir, exist_ok=True)
    for n, b in got.items():
        with open(os.path.join(out_dir, n), 'wb') as f:                 # bytes: LightGBM text models are line-ending sensitive
            f.write(b)
    try:
        CP.validate_models_in_child(out_dir, len(meta['features']))
    except CP.PackageError as e:
        for n in WANT:
            os.remove(os.path.join(out_dir, n))
        raise SystemExit(f'the extracted models do not load: {e}')
    info = {'feature_set': FEATURE_SET, 'trained_at': meta.get('trained_at'), 'n_features': len(meta['features']), 'thr_L': meta.get('thr_L'), 'thr_S': meta.get('thr_S'),
            'train_rows': meta.get('train_rows'), 'source_archive_created_utc': manifest.get('created_utc'),
            'files': {n: {'sha256': hashlib.sha256(b).hexdigest(), 'size': len(b)} for n, b in got.items()}}
    with open(os.path.join(out_dir, 'CHAMPION.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, indent=1, sort_keys=True)
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('archive')
    ap.add_argument('--out', default=os.path.join(ROOT, 'research', 'champion', FEATURE_SET))
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args(argv)
    info = extract(a.archive, a.out, a.force)
    print(f"champion {info['feature_set']} trained_at {info['trained_at']} ({info['n_features']} features, thr_L {info['thr_L']}, thr_S {info['thr_S']}) written to {a.out}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
