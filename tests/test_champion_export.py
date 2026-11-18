"""tools/champion_from_backup.py: extracts ONLY the three model files from a validated backup archive, refuses the wrong model / a damaged one / an overwrite."""
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import backup  # noqa: E402
import champion_from_backup as C  # noqa: E402


def _models(feature_set='xs1-ref', n=65):
    import lightgbm as lgb
    rng = np.random.default_rng(0)
    X = rng.normal(size=(300, n))
    out = {}
    for s in 'LS':
        out[f'model_{s}.txt'] = lgb.train(dict(objective='regression', verbose=-1, num_threads=1, min_data_in_leaf=20), lgb.Dataset(X, rng.normal(size=300)), 5).model_to_string().encode()
    out['meta.json'] = json.dumps({'features': [f'f{i}' for i in range(n)], 'feature_set': feature_set, 'trained_at': '2026-10-29 00:00:00', 'thr_L': 0.1768, 'thr_S': 0.2402,
                                   'train_rows': 456100}).encode()
    return out


def _data_dir(tmp, models):
    d = tmp / 'data'
    (d / 'models').mkdir(parents=True)
    for n, b in models.items():
        (d / 'models' / n).write_bytes(b)
    (d / 'state.json').write_text(json.dumps({'open': [{'id': 'secret-trade'}], 'closed': []}))
    return d


def test_extracts_only_the_three_model_files_and_records_their_sha256(tmp_path):
    d = _data_dir(tmp_path, _models())
    arch = backup.build_main_archive(str(tmp_path), data_dir=str(d), secrets=[])
    out = tmp_path / 'champ'
    info = C.extract(arch, str(out))
    assert sorted(os.listdir(out)) == ['CHAMPION.json', 'meta.json', 'model_L.txt', 'model_S.txt']          # state.json (trades) is never written
    assert info['n_features'] == 65 and info['trained_at'] == '2026-10-29 00:00:00' and info['files']['model_L.txt']['size'] == len((d / 'models' / 'model_L.txt').read_bytes())
    assert (out / 'model_L.txt').read_bytes() == (d / 'models' / 'model_L.txt').read_bytes()                # byte for byte: no line-ending change
    import monthly_job as M
    assert M.load_champion(str(out)) is not None                                                           # the job accepts it


def test_refuses_the_bundled_model_a_missing_model_a_damaged_model_and_an_overwrite(tmp_path):
    arch = backup.build_main_archive(str(tmp_path), data_dir=str(_data_dir(tmp_path / 'a', _models('other'))), secrets=[])
    with pytest.raises(SystemExit, match='not xs1-ref'):
        C.extract(arch, str(tmp_path / 'o1'))
    (tmp_path / 'b').mkdir()
    d2 = tmp_path / 'b' / 'data'
    d2.mkdir()
    (d2 / 'state.json').write_text(json.dumps({'open': [], 'closed': []}))
    arch2 = backup.build_main_archive(str(tmp_path / 'b'), data_dir=str(d2), secrets=[])
    with pytest.raises(SystemExit, match='no models/'):
        C.extract(arch2, str(tmp_path / 'o2'))
    bad = _models()
    bad['model_S.txt'] = bad['model_S.txt'].replace(bytes([10]), bytes([13, 10]))
    (tmp_path / 'c').mkdir()
    arch3 = backup.build_main_archive(str(tmp_path / 'c'), data_dir=str(_data_dir(tmp_path / 'c', bad)), secrets=[])
    with pytest.raises(SystemExit, match='do not load'):
        C.extract(arch3, str(tmp_path / 'o3'))
    assert not os.path.exists(tmp_path / 'o3' / 'model_L.txt')                                              # nothing half-written is left behind
    (tmp_path / 'd').mkdir()
    good = backup.build_main_archive(str(tmp_path / 'd'), data_dir=str(_data_dir(tmp_path / 'd', _models())), secrets=[])
    C.extract(good, str(tmp_path / 'o4'))
    with pytest.raises(SystemExit, match='--force'):
        C.extract(good, str(tmp_path / 'o4'))
    C.extract(good, str(tmp_path / 'o4'), force=True)
