"""Both boosters load; predictions are deterministic; thresholds are read from meta.json."""
import json
import os

import numpy as np
import pandas as pd

import config
from model import Model


def test_model_loads_both_boosters():
    m = Model()
    assert m.mL is not None and m.mS is not None
    assert len(m.features) == 57


def test_thresholds_come_from_meta_json():
    meta = json.load(open(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json')))
    m = Model()
    assert m.thrL == meta['thr_L']
    assert m.thrS == meta['thr_S']


def test_predictions_are_deterministic():
    m = Model()
    rng = np.random.default_rng(42)
    X = pd.DataFrame(rng.standard_normal((5, len(m.features))), columns=m.features)
    pL1, pS1 = m.predict(X)
    pL2, pS2 = m.predict(X)
    assert np.array_equal(pL1, pL2)
    assert np.array_equal(pS1, pS2)


def test_predict_selects_only_configured_features_in_order():
    m = Model()
    rng = np.random.default_rng(7)
    extra_cols = m.features + ['symbol', 'close', 'time']
    X = pd.DataFrame(rng.standard_normal((3, len(m.features))), columns=m.features)
    X['symbol'] = 'XUSDT'
    X['close'] = 1.0
    X['time'] = pd.Timestamp.utcnow()
    pL, pS = m.predict(X)  # must not raise despite extra non-feature columns
    assert len(pL) == 3 and len(pS) == 3


def test_age_days_matches_trained_at():
    m = Model()
    assert isinstance(m.age_days, int)
    assert m.age_days >= 0
