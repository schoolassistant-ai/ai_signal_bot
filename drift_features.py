"""A39 drift detector, FEATURE part (READ-ONLY, under DRIFT_ENABLED, default OFF). docs/DESIGN_DRIFT_DETECTOR.md section 3.

Every hourly cycle the bot hands a COPY of the live feature matrix (the model's columns, BEFORE the NaN-row filter, so a broken feed shows up as NaN) to
note_hour(); a worker thread bins it against the reference decile edges and keeps per-UTC-day integer counts (no raw rows). The daily drift run calls
evaluate(): PSI per feature over the last 7 days vs the reference, and the NaN share of the last complete day.

Reference, in this order:
  1. feature_ref.json of the model the bot trades (its model directory), written by the trainer (Lane B, feature_ref.py) and validated with
     spot_pack.check_feature_ref against the model's feature list. Same bin rule: feature_ref.bin_of.
  2. else a SELF reference: a reservoir sample (RES_K values per feature) of the first SELFREF_DAYS days of live rows after the model went live, frozen
     once into edges/shares with feature_ref.column_ref. Until then the result is NOT_ENOUGH.
A model change (model_version) starts everything again.

Alert (fixed in the design note): >= 3 of the model's top features by gain have PSI > 0.25 on each of the last 3 days, OR any feature's NaN share > 5 %
on the last complete day. WARN: any top feature with PSI > 0.25 today. It reports, it never acts. No network, no order code, no trading state.
"""
import json
import logging
import os
import random
import threading
from datetime import datetime, timedelta, timezone

import numpy as np

import config
import feature_ref as FR

log = logging.getLogger('drift')

N_BINS = FR.N_BINS
PSI_DAYS = 7
PSI_LARGE = 0.25
PSI_ALERT_FEATURES = 3
PSI_ALERT_DAYS = 3
NAN_ALERT = 0.05
MIN_ROWS = 300                      # finite live values per feature over the PSI window before a PSI is computed
SELFREF_DAYS = 30
RES_K = 500
KEEP_DAYS = 14
EPS = 1e-4
OK, WARN, ALERT, THIN = 'OK', 'WARN', 'ALERT', 'NOT_ENOUGH'

_LOCK = threading.Lock()            # one note / evaluate at a time (file + memory state)
_STATE = {'loaded': False, 'd': None}


def _path():
    return os.path.join(config.DATA_DIR, 'drift_features.json')


def _load():
    if _STATE['loaded'] and _STATE.get('path') == _path():
        return _STATE['d']
    d = None
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = None
    except (OSError, ValueError):
        d = None
    _STATE.update(loaded=True, d=d, path=_path())
    return d


def _save(d):
    _STATE.update(loaded=True, d=d, path=_path())
    try:
        p = _path()
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        os.replace(tmp, p)
    except OSError as e:
        log.warning('drift feature state not written (%s)', e.__class__.__name__)


def reset_cache():
    """Tests: forget the in-memory copy."""
    _STATE.update(loaded=False, d=None)


# ------------------------------------------------------------------ reference

def package_ref(model_dir, features):
    """feature_ref.json of the model directory, validated against `features`; None when absent or invalid (logged)."""
    try:
        p = os.path.join(model_dir or '', 'feature_ref.json')
        if not model_dir or not os.path.isfile(p):
            return None
        import spot_pack as SP
        with open(p, 'rb') as f:
            ref = SP.check_feature_ref(f.read(), list(features))
        return {'features': [{'name': x['name'], 'edges': x['edges'], 'share': x['share']} for x in ref['features']],
                'gain_top': ref.get('gain_top') or {}}
    except Exception as e:  # noqa: BLE001  (PackError, OSError ...)
        log.warning('drift: feature_ref.json not used (%s)', e.__class__.__name__)
        return None


def _new_state(version, features, ref, top):
    return {'version': version, 'features': list(features), 'top': list(top), 'ref_src': 'package' if ref else 'building', 'ref': ref,
            'res': None if ref else {f: [] for f in features}, 'res_seen': 0, 'start': None, 'days': {}, 'psi_hist': {}}


def _freeze_self_ref(d):
    feats = []
    for f in d['features']:
        c = FR.column_ref(np.asarray(d['res'].get(f, []), dtype=np.float64))
        feats.append({'name': f, 'edges': c['edges'], 'share': c['share']})
    d.update(ref={'features': feats, 'gain_top': {}}, ref_src='self', res=None)


# ------------------------------------------------------------------ hourly

def note_hour(values, features, version, model_dir, top, now=None, rng=None):
    """values = a float array rows x len(features) (a copy). Never raises."""
    try:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        day = now.date().isoformat()
        v = np.asarray(values, dtype=np.float64)
        if v.ndim != 2 or v.shape[1] != len(features):
            return False
        with _LOCK:
            d = _load()
            if not d or d.get('version') != version or d.get('features') != list(features):
                d = _new_state(version, features, package_ref(model_dir, features), top)
            d['top'] = list(top)
            if d['start'] is None:
                d['start'] = day
            day_d = d['days'].setdefault(day, {})
            fin = np.isfinite(v)
            ref = {x['name']: x for x in (d['ref'] or {}).get('features', [])}
            for j, f in enumerate(features):
                col, ok = v[:, j], fin[:, j]
                c = day_d.setdefault(f, {'n': 0, 'nan': 0, 'bins': [0] * N_BINS})
                c['n'] += int(len(col))
                c['nan'] += int((~ok).sum())
                e = ref.get(f, {}).get('edges')
                if e is not None:
                    b = np.bincount(FR.bin_of(e, col[ok]), minlength=N_BINS)
                    c['bins'] = [int(a) + int(x) for a, x in zip(c['bins'], b[:N_BINS])]
            if d['ref_src'] == 'building':
                _reservoir(d, v, fin, features, rng or random)
                started = datetime.fromisoformat(d['start'])
                if (now - started).days >= SELFREF_DAYS and min(len(d['res'][f]) for f in features) >= 2 * N_BINS:
                    _freeze_self_ref(d)
                    for k in list(d['days']):          # counts before the freeze have no bins against the new edges: start the PSI window clean
                        for c in d['days'][k].values():
                            c['bins'] = [0] * N_BINS
            for k in sorted(d['days'])[:-KEEP_DAYS]:
                d['days'].pop(k, None)
            _save(d)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning('drift feature note failed (%s)', e.__class__.__name__)
        return False


def _reservoir(d, v, fin, features, rng):
    """Algorithm R per row (a row is kept or not for all features together; NaN values are skipped per feature)."""
    for i in range(v.shape[0]):
        d['res_seen'] += 1
        k = d['res_seen']
        if k <= RES_K:
            slot = None
        else:
            r = rng.randrange(k)
            if r >= RES_K:
                continue
            slot = r
        for j, f in enumerate(features):
            if not fin[i, j]:
                continue
            res = d['res'][f]
            x = float(v[i, j])
            if slot is None or slot >= len(res):
                if len(res) < RES_K:
                    res.append(x)
            else:
                res[slot] = x


# ------------------------------------------------------------------ daily

def psi(live_counts, ref_share):
    """PSI of live bin counts vs the reference shares (EPS floor on both). None without counts."""
    a = np.asarray(live_counts, dtype=np.float64)
    tot = a.sum()
    if tot <= 0 or ref_share is None:
        return None
    a = np.maximum(a / tot, EPS)
    e = np.maximum(np.asarray(ref_share, dtype=np.float64), EPS)
    return float(((a - e) * np.log(a / e)).sum())


def _top(d):
    gt = ((d.get('ref') or {}).get('gain_top') or {})
    names = []
    for side in ('L', 'S'):
        for x in gt.get(side, []):
            if x['name'] not in names:
                names.append(x['name'])
    return names or list(d.get('top') or [])


def evaluate(now=None):
    """{'verdict', 'ref_src', 'top_psi': [(name, psi)] (5 largest), 'nan_bad': [(name, share)], 'large_top': [...], 'days_ref': n, 'reason'}. Never raises."""
    try:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        with _LOCK:
            d = _load()
            if not d:
                return {'verdict': THIN, 'ref_src': None, 'top_psi': [], 'nan_bad': [], 'large_top': [], 'reason': 'no_data'}
            today = now.date()
            last_full = (today - timedelta(days=1)).isoformat()
            nan_bad = []
            for f, c in (d['days'].get(last_full) or {}).items():
                if c['n'] and c['nan'] / c['n'] > NAN_ALERT:
                    nan_bad.append((f, round(c['nan'] / c['n'], 4)))
            res = {'ref_src': d['ref_src'], 'nan_bad': sorted(nan_bad, key=lambda x: -x[1]), 'top_psi': [], 'large_top': []}
            if d['ref_src'] == 'building':
                started = datetime.fromisoformat(d['start']) if d.get('start') else now
                res.update(verdict=ALERT if nan_bad else THIN, reason=f"building:{min(SELFREF_DAYS, (now - started).days)}/{SELFREF_DAYS}")
                return res
            window = [(today - timedelta(days=k)).isoformat() for k in range(PSI_DAYS)]
            ref = {x['name']: x for x in d['ref']['features']}
            vals = {}
            for f in d['features']:
                counts = np.zeros(N_BINS)
                for k in window:
                    c = (d['days'].get(k) or {}).get(f)
                    if c:
                        counts += np.asarray(c['bins'], dtype=np.float64)
                if counts.sum() >= MIN_ROWS:
                    p = psi(counts, ref.get(f, {}).get('share'))
                    if p is not None:
                        vals[f] = round(p, 4)
            d['psi_hist'][today.isoformat()] = vals
            for k in sorted(d['psi_hist'])[:-KEEP_DAYS]:
                d['psi_hist'].pop(k, None)
            _save(d)
            top = _top(d)
            res['top_psi'] = sorted(vals.items(), key=lambda x: -x[1])[:5]
            res['large_top'] = [f for f in top if vals.get(f, 0) > PSI_LARGE]
            days = [(today - timedelta(days=k)).isoformat() for k in range(PSI_ALERT_DAYS)]
            hist = [d['psi_hist'].get(k) for k in days]
            sustained = all(h is not None for h in hist) and \
                sum(1 for f in top if all(h.get(f, 0) > PSI_LARGE for h in hist)) >= PSI_ALERT_FEATURES
            if not vals:
                verdict, reason = (ALERT if nan_bad else THIN), 'few_rows'
            elif sustained or nan_bad:
                verdict, reason = ALERT, ('psi' if sustained else 'nan')
            elif res['large_top']:
                verdict, reason = WARN, 'psi_today'
            else:
                verdict, reason = OK, ''
            res.update(verdict=verdict, reason=reason)
            return res
    except Exception as e:  # noqa: BLE001
        log.warning('drift feature evaluate failed (%s)', e.__class__.__name__)
        return {'verdict': THIN, 'ref_src': None, 'top_psi': [], 'nan_bad': [], 'large_top': [], 'reason': 'error'}
