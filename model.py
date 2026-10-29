import json
import os
import lightgbm as lgb
import pandas as pd
import config


class Model:
    def __init__(self):
        self.load()

    def _dir(self):
        d = os.path.join(config.DATA_DIR, 'models')
        if os.path.exists(os.path.join(d, 'meta.json')):
            return d
        return config.BUNDLED_MODEL_DIR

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

    def predict(self, X):
        X = X[self.features]
        return self.mL.predict(X), self.mS.predict(X)
