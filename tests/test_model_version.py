"""PART 2: model_version stamped on every signal (trained_at + a feature-set tag), and
Model._dir() prefers /data/models over the bundled model UNLESS /data/models is older than
what's bundled in this deploy (so a code update's newer base model isn't shadowed by a stale
retrain from before it shipped)."""
import json
import os
import shutil
from datetime import datetime

import pytest

import config
import trades
from model import Model


def test_model_version_combines_trained_at_and_feature_set():
    m = Model()
    m.meta = dict(m.meta, trained_at='2026-10-30 00:00:00', feature_set='xs1')
    assert m.model_version == '2026-10-30-xs1'


def test_model_version_defaults_feature_set_to_base_when_absent():
    m = Model()
    meta = dict(m.meta)
    meta.pop('feature_set', None)
    meta['trained_at'] = '2026-01-01 00:00:00'
    m.meta = meta
    assert m.model_version == '2026-01-01-base'


def _write_meta(path, trained_at):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({'trained_at': trained_at, 'features': ['atrp'], 'thr_L': 0.1, 'thr_S': 0.1}, open(path, 'w'))


def test_dir_prefers_data_models_when_newer_than_bundled(tmp_path, monkeypatch):
    bundled = tmp_path / 'bundled'
    bundled.mkdir()
    for f in ('model_L.txt', 'model_S.txt'):
        shutil.copy(os.path.join(config.BUNDLED_MODEL_DIR, f), bundled / f)
    _write_meta(str(bundled / 'meta.json'), '2026-01-01 00:00:00')
    monkeypatch.setattr(config, 'BUNDLED_MODEL_DIR', str(bundled))

    data_dir = tmp_path / 'data'
    _write_meta(str(data_dir / 'models' / 'meta.json'), '2026-06-01 00:00:00')  # newer retrain
    monkeypatch.setattr(config, 'DATA_DIR', str(data_dir))

    m = Model.__new__(Model)
    assert m._dir() == str(data_dir / 'models')


def test_dir_falls_back_to_bundled_when_data_models_is_older(tmp_path, monkeypatch):
    bundled = tmp_path / 'bundled'
    bundled.mkdir()
    for f in ('model_L.txt', 'model_S.txt'):
        shutil.copy(os.path.join(config.BUNDLED_MODEL_DIR, f), bundled / f)
    _write_meta(str(bundled / 'meta.json'), '2026-06-01 00:00:00')  # a newer code update shipped
    monkeypatch.setattr(config, 'BUNDLED_MODEL_DIR', str(bundled))

    data_dir = tmp_path / 'data'
    _write_meta(str(data_dir / 'models' / 'meta.json'), '2026-01-01 00:00:00')  # stale retrain
    monkeypatch.setattr(config, 'DATA_DIR', str(data_dir))

    m = Model.__new__(Model)
    assert m._dir() == str(bundled)


def test_dir_falls_back_to_bundled_when_data_models_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path / 'empty_data'))
    m = Model.__new__(Model)
    assert m._dir() == config.BUNDLED_MODEL_DIR


# ---------------- /stats: current model version vs. old history ----------------

def _closed(realized_R, model_version, user_R=None, user_status='taken'):
    now = datetime.utcnow().isoformat()
    c = {'realized_R': realized_R, 'last_checked': now, 'user_status': user_status,
        'model_version': model_version}
    if user_R is not None:
        c['user_R'] = user_R
        c['user_closed_at'] = now
    return c


def test_stats_text_include_version_only_counts_that_version():
    st = {'open': [], 'closed': [_closed(1.0, 'v2'), _closed(-1.0, 'v1'), _closed(2.0, 'v2')]}
    txt = trades.stats_text(st, include_version='v2')
    assert 'صفقات: 2' in txt


def test_stats_text_exclude_version_counts_everything_else_including_legacy():
    legacy = _closed(1.0, None)   # pre-this-feature signal, no model_version key at all
    st = {'open': [], 'closed': [_closed(1.0, 'v2'), _closed(-1.0, 'v1'), legacy]}
    txt = trades.stats_text(st, exclude_version='v2')
    assert 'صفقات: 2' in txt  # v1 + legacy, not v2


def test_stats_text_with_no_version_filter_is_unaffected():
    st = {'open': [], 'closed': [_closed(1.0, 'v2'), _closed(-1.0, 'v1')]}
    assert trades.stats_text(st) == trades.stats_text(st, include_version=None, exclude_version=None)


def test_user_stats_text_respects_version_filter_too():
    st = {'open': [], 'closed': [_closed(1.0, 'v2', user_R=1.0, user_status='closed'),
                                 _closed(-1.0, 'v1', user_R=-1.0, user_status='closed')]}
    txt = trades.user_stats_text(st, include_version='v2')
    assert 'صفقات: 1' in txt
