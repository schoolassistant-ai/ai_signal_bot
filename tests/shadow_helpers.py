"""Shared builders for the T1.2 shadow/registry tests (no network, no lightgbm: fake models)."""
import numpy as np
import pandas as pd

T0 = pd.Timestamp('2026-03-01 00:00:00')


class FakeModel:
    """Mimics the loaded-model surface the runner uses: .features, .thrL, .thrS, .predict(X) -> (pL, pS)."""

    def __init__(self, pL=0.5, pS=0.0, thrL=0.3, thrS=0.3, features=('f1', 'f2'), fn=None, sleep=0.0, raises=None):
        self.features, self.thrL, self.thrS = list(features), thrL, thrS
        self._pL, self._pS, self._fn, self.sleep, self.raises = pL, pS, fn, sleep, raises
        self.calls = 0

    def predict(self, X):
        import time
        self.calls += 1
        if self.sleep:
            time.sleep(self.sleep)
        if self.raises:
            raise self.raises
        if self._fn:
            return self._fn(X)
        n = len(X)
        return np.full(n, self._pL, float), np.full(n, self._pS, float)


def make_info(symbols):
    return {s: {'symbol': s, 'base': s[:-4], 'tick': 0.01, 'futures': s, 'min_notional': 5.0, 'step_size': 0.001}
            for s in symbols}


def candles(n_bars, start=T0 - pd.Timedelta(hours=100), base=100.0, path=None, seed=0):
    """n_bars closed 1H candles starting at `start` (time = open time, UTC naive). `path` overrides the closes."""
    rng = np.random.default_rng(seed)
    close = np.array(path, float) if path is not None else base + rng.normal(0, 0.05, n_bars)        # flat: stays inside the SL/TP1 band
    open_ = np.r_[close[0], close[:-1]]
    hi = np.maximum(open_, close) + 0.2
    lo = np.minimum(open_, close) - 0.2
    return pd.DataFrame({'time': pd.date_range(start, periods=n_bars, freq='h'), 'open': open_, 'high': hi, 'low': lo,
                         'close': close, 'volume': 1.0})


def make_X(symbols, close=100.0, atr=1.0, pL=0.6, pS=0.0, thr=0.3, last_closed=T0, edges=None):
    rows = []
    for i, s in enumerate(symbols):
        eL = (edges[i] if edges else pL - thr)
        rows.append(dict(symbol=s, close=close, atr=atr, f1=0.1 * i, f2=1.0, time=last_closed, pL=eL + thr, pS=pS,
                         eL=eL, eS=pS - thr, edge=max(eL, pS - thr), side='LONG' if eL >= pS - thr else 'SHORT'))
    return pd.DataFrame(rows)


def make_ctx(symbols, last_closed=T0, n_hist=110, X=None, data=None, alerts=None, stale=False, blocked=False, max_open=5, **kw):
    data = data if data is not None else {s: candles(n_hist, start=last_closed - pd.Timedelta(hours=n_hist - 1), seed=i)
                                          for i, s in enumerate(symbols)}
    X = X if X is not None else make_X(symbols, last_closed=last_closed, **kw)
    sink = alerts if alerts is not None else []
    return dict(cycle_id=last_closed.strftime('%Y%m%d%H'), last_closed=last_closed, X=X, data=data, info=make_info(symbols),
                stale=stale, blocked=blocked, max_open=max_open, alert_fn=lambda text: sink.append(text)), sink
