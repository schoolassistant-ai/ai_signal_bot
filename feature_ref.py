"""feature_ref.json: the TRAINING feature reference of a model package, for the drift detector (docs/DESIGN_DRIFT_DETECTOR.md section 3). Pure numpy, no network, no bot imports.

Per feature (in the model's column order): the 9 inner decile edges and the share of the fit rows in each of the 10 bins, from the SAME rows the published model was fitted on
(monthly_job.fit_window_idx). Shared bin rule (the bot must use exactly this one): bin = the number of edges <= x, i.e. numpy.searchsorted(edges, x, side='right'), 0..9; NaN / inf
values are not binned, they are counted in nan_share. A feature with no finite value has edges = share = null. Also the top-10 features by gain of each side's model."""
import numpy as np

SCHEMA = 1
KIND = 'feature-ref'
N_BINS = 10
QS = tuple(k / N_BINS for k in range(1, N_BINS))            # 0.1 .. 0.9
TOP_GAIN = 10


def bin_of(edges, x):
    """The shared bin rule: 0..9 for finite x (NaN / inf -> -1)."""
    x = np.asarray(x, dtype=np.float64)
    out = np.searchsorted(np.asarray(edges, dtype=np.float64), x, side='right').astype(np.int64)
    out[~np.isfinite(x)] = -1
    return out


def column_ref(col):
    """dict(edges, share, nan_share, n, n_finite, min, max) of one feature column (any float dtype)."""
    v = np.asarray(col, dtype=np.float64)
    fin = np.isfinite(v)
    n, nf = int(len(v)), int(fin.sum())
    d = dict(n=n, n_finite=nf, nan_share=round(float(1.0 - nf / n), 6) if n else 1.0)
    if nf == 0:
        d.update(edges=None, share=None, min=None, max=None)
        return d
    x = v[fin]
    edges = [float(e) for e in np.quantile(x, QS)]
    cnt = np.bincount(bin_of(edges, x), minlength=N_BINS)
    d.update(edges=edges, share=[round(float(c) / nf, 6) for c in cnt], min=float(x.min()), max=float(x.max()))
    return d


def build(X, idx, feats, models=None, trained_at=None, chunk=None):
    """X = the job's feature matrix, idx = the fit rows, feats = the column names (model order), models = {'L': booster, 'S': booster} for the gain ranking (optional).
    One column at a time (no copy of the whole fit matrix)."""
    idx = np.asarray(idx, dtype=np.int64)
    out = dict(schema=SCHEMA, kind=KIND, bins=N_BINS, rule="bin = searchsorted(edges, x, side='right') -> 0..9; NaN / inf -> nan_share",
               source=dict(rows=int(len(idx)), what='the fit rows of the published model (monthly_job.fit_window_idx)', trained_at=str(trained_at or '')),
               features=[dict(name=str(f), **column_ref(X[idx, j])) for j, f in enumerate(feats)], gain_top={})
    for side, m in (models or {}).items():
        g = np.asarray(m.feature_importance(importance_type='gain'), dtype=np.float64)
        order = np.argsort(-g, kind='stable')[:TOP_GAIN]
        out['gain_top'][side] = [dict(name=str(feats[i]), gain=round(float(g[i]), 3)) for i in order if g[i] > 0]
    return out
