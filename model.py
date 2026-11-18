import json
import os
import lightgbm as lgb
import pandas as pd
import config


class Model:
    fixed_dir = None          # class default: objects built without __init__ (tests) keep the normal /data/models-vs-bundled choice

    def __init__(self, dir_=None):
        # T1.4a: dir_ pins the model to ONE directory (a promoted model in the registry); None = the usual /data/models-vs-bundled choice.
        self.fixed_dir = dir_
        self.load()

    def _dir(self):
        """Prefers a retrained /data/models over the bundled one - UNLESS /data/models is older
        than what's bundled in this deploy (e.g. a code update ships a newer base model while
        /data still holds a stale retrain from before it), in which case the bundled model wins."""
        if self.fixed_dir:
            return self.fixed_dir
        d = os.path.join(config.DATA_DIR, 'models')
        data_meta = os.path.join(d, 'meta.json')
        if not os.path.exists(data_meta):
            return config.BUNDLED_MODEL_DIR
        try:
            data_trained = json.load(open(data_meta))['trained_at']
            bundled_trained = json.load(open(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json')))['trained_at']
            if pd.Timestamp(data_trained) < pd.Timestamp(bundled_trained):
                return config.BUNDLED_MODEL_DIR
        except Exception:
            return config.BUNDLED_MODEL_DIR
        return d

    def load(self):
        """Loads everything into locals first and only assigns to self at the end, so a failure
        partway through (e.g. a corrupt retrained model_S.txt) leaves the previously loaded,
        working model fully intact instead of a mixed old/new state."""
        d = self._dir()
        meta = json.load(open(os.path.join(d, 'meta.json')))
        features = meta['features']
        mL = lgb.Booster(model_file=os.path.join(d, 'model_L.txt'))
        mS = lgb.Booster(model_file=os.path.join(d, 'model_S.txt'))
        thrL = meta['thr_L']
        thrS = meta['thr_S']
        self.dir, self.meta, self.features = d, meta, features
        self.mL, self.mS, self.thrL, self.thrS = mL, mS, thrL, thrS

    @property
    def age_days(self):
        return (pd.Timestamp.utcnow().tz_localize(None) - pd.Timestamp(self.meta['trained_at'])).days

    @property
    def model_version(self):
        """trained_at date + a short feature-set tag (e.g. '2026-10-30-xs1'), stamped on every
        signal so /stats can separate results under the current model from older history."""
        tag = self.meta.get('feature_set', 'base')
        return f"{self.meta['trained_at'][:10]}-{tag}"

    def predict(self, X):
        X = X[self.features]
        return self.mL.predict(X), self.mS.predict(X)
