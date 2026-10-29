"""models/meta.json's feature list must match what features.coin_features() actually produces
(names, and the set used for prediction), and a coin with >=1000 bars must have no NaN in its
last row for any feature the model reads."""
import json
import os

import pytest

import features as F
import config

META_PATH = os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json')


def _load_meta():
    return json.load(open(META_PATH))


@pytest.mark.live
def test_meta_features_are_a_subset_of_coin_features_columns(real_klines, real_btc_frame):
    meta = _load_meta()
    df = real_klines['BTCUSDT']
    X = F.coin_features(df, real_btc_frame, with_labels=False)
    missing = [f for f in meta['features'] if f not in X.columns]
    assert not missing, f'meta.json lists features coin_features() does not produce: {missing}'


def test_meta_features_no_duplicates_and_reasonable_count():
    meta = _load_meta()
    feats = meta['features']
    assert len(feats) == len(set(feats)), 'duplicate feature names in meta.json'
    assert len(feats) == 57


def test_meta_features_exclude_label_and_bookkeeping_columns():
    meta = _load_meta()
    forbidden = {'RL', 'RS', 'GL', 'GS', 'HL', 'HS', 'time', 'close_t', 'atr'}
    leaked = forbidden & set(meta['features'])
    assert not leaked, f'meta.json features include non-feature/label columns: {leaked}'


@pytest.mark.live
def test_no_nan_in_last_row_for_coin_with_enough_bars(real_klines, real_btc_frame):
    import numpy as np
    meta = _load_meta()
    for sym in ('BTCUSDT', 'ETHUSDT'):
        df = real_klines[sym]
        assert len(df) >= config.MIN_BARS
        X = F.coin_features(df, real_btc_frame, with_labels=False)
        last = X[meta['features']].iloc[-1]
        nan_cols = [c for c in meta['features'] if np.isnan(last[c])]
        assert not nan_cols, f'{sym}: NaN in last row for features {nan_cols} despite {len(df)} bars'
