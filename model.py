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
        d = self._dir()
        self.dir = d
        self.meta = json.load(open(os.path.join(d, 'meta.json')))
        self.features = self.meta['features']
        self.mL = lgb.Booster(model_file=os.path.join(d, 'model_L.txt'))
        self.mS = lgb.Booster(model_file=os.path.join(d, 'model_S.txt'))
        self.thrL = self.meta['thr_L']
        self.thrS = self.meta['thr_S']

    @property
    def age_days(self):
        return (pd.Timestamp.utcnow().tz_localize(None) - pd.Timestamp(self.meta['trained_at'])).days

    def predict(self, X):
        X = X[self.features]
        return self.mL.predict(X), self.mS.predict(X)
