"""A39 drift detector, FEATURE part (READ-ONLY, under DRIFT_ENABLED, default OFF). docs/DESIGN_DRIFT_DETECTOR.md section 3.

Every hourly cycle the bot hands note_hour() a COPY of the model's feature columns (cast through float32 like the trainer's matrix, so values on a decile
edge land in the same bin on both sides), a mask of the TRAIN_SYMBOLS rows, and the per-feature NaN counts of the coins the cycle DROPPED for a missing base
feature (those never reach X, so a broken feed is only visible through them). A worker thread bins the values against the reference decile edges and keeps
per-UTC-day integer counts (no raw rows). evaluate() (the daily drift run) reads COMPLETE days only.

Reference, in this order:
  1. feature_ref.json of the model the bot trades (its model directory), written by the trainer (Lane B, feature_ref.py) and validated with
     spot_pack.check_feature_ref against the model's feature list. Same bin rule (feature_ref.bin_of). Its rows are the TRAIN coins, so only the live
     TRAIN_SYMBOLS rows are binned against it (the scanned universe is a different, more volatile population).
  2. else a SELF reference: a reservoir sample (RES_K values per feature) of ALL live rows over the first SELFREF_DAYS days after the model went live,
     frozen once (feature_ref.column_ref). Until then NOT_ENOUGH. All live rows are binned against it (same population it was built on).
     A package reference that appears later replaces it and the stored bins are cleared (never two references in one window).
Days with fewer than MIN_DAY_HOURS noted hours do not count. Known blind spot: coins the cycle skips BEFORE the features (too few bars, stale candle,
price mismatch) are visible only as fewer rows, not as NaN.
A model change (model_version + model directory) starts everything again.

Verdicts (reviewed 2026-12-08):
  * NaN: a feature's live NaN share on yesterday's rows exceeds the reference NaN share by more than 5 points -> ALERT (a data-source problem; loud once).
  * PSI: each of the last 3 complete days, separately (non-overlapping), has >= 3 of the model's top-gain PER-COIN features with a one-day PSI > 0.25.
    Market-wide features (btc_*, hour, dow) are shown but never counted: a trending week moves them for every coin at once. Until this rule is calibrated
    on a replay of the training rows (Lane B), a PSI finding is a QUIET WARN, never a loud ALERT (PSI_LOUD).
  * The 7-day PSI of every feature (complete days) is shown, top 5.
It reports, it never acts. No network, no order code, no trading state.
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
PSI_LOUD = False                    # a PSI finding is a quiet WARN until the rule is calibrated on a training-row replay (no-lookahead review 2026-12-08)
NAN_ALERT = 0.05                    # live NaN share minus the reference NaN share
MIN_ROWS = 300                      # binned live values per feature (7-day window) before a PSI is shown
MIN_DAY_ROWS = 300                  # ... and per single day for the 3-day rule
MIN_DAY_HOURS = 20                  # a day enters the PSI window / the 3-day rule only with >= this many noted hours (downtime, a skipped hour, the
                                    # partial day of a freeze, a reference switch or a model change would skew intraday-seasonal features)
SELFREF_DAYS = 30
SELFREF_MIN_VALUES = 2 * N_BINS
RES_K = 500
KEEP_DAYS = 14
EPS = 1e-4
MARKET_PREFIXES = ('btc_',)
MARKET_NAMES = ('hour', 'dow')
OK, WARN, ALERT, THIN = 'OK', 'WARN', 'ALERT', 'NOT_ENOUGH'
_KEYS = ('key', 'features', 'top', 'ref_src', 'ref', 'res', 'res_seen', 'start', 'days')

_LOCK = threading.Lock()            # one note / evaluate at a time (file + memory state)
_STATE = {'loaded': False, 'd': None, 'path': None}


def _path():
    return os.path.join(config.DATA_DIR, 'drift_features.json')


def _load():
    if _STATE['loaded'] and _STATE.get('path') == _path():
        return _STATE['d']
    d = None
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        if not isinstance(d, dict) or not all(k in d for k in _KEYS) or not isinstance(d['days'], dict):
            d = None                                               # another schema / a partial file: start again rather than fail every hour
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
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError as e:
        log.warning('drift feature state not written (%s)', e.__class__.__name__)


def reset_cache():
    """Tests: forget the in-memory copy."""
    _STATE.update(loaded=False, d=None, path=None)


def is_market(name):
    return name in MARKET_NAMES or any(name.startswith(p) for p in MARKET_PREFIXES)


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
        return {'features': [{'name': x['name'], 'edges': x['edges'], 'share': x['share'], 'nan_share': x.get('nan_share', 0.0)} for x in ref['features']],
                'gain_top': ref.get('gain_top') or {}}
    except Exception as e:  # noqa: BLE001  (PackError, OSError ...)
        log.warning('drift: feature_ref.json not used (%s)', e.__class__.__name__)
        return None


def _new_state(key, features, ref, top):
    return {'key': key, 'features': list(features), 'top': list(top), 'ref_src': 'package' if ref else 'building', 'ref': ref,
            'res': None if ref else {f: [] for f in features}, 'res_seen': 0, 'start': None, 'days': {}}


def _freeze_self_ref(d):
    feats = []
    for f in d['features']:
        vals = d['res'].get(f, [])
        c = FR.column_ref(np.asarray(vals, dtype=np.float64)) if len(vals) >= SELFREF_MIN_VALUES else {'edges': None, 'share': None}
        feats.append({'name': f, 'edges': c['edges'], 'share': c['share'], 'nan_share': 0.0})
    d.update(ref={'features': feats, 'gain_top': {}}, ref_src='self', res=None)


# ------------------------------------------------------------------ hourly

def note_hour(values, features, version, model_dir, top, train_mask=None, dropped_nan=None, now=None, rng=None):
    """values = a float array rows x len(features) (a copy); train_mask = bool per row (TRAIN_SYMBOLS rows); dropped_nan = {'rows': n, feature: NaN count}
    of the coins dropped before X. Never raises; skips the hour when another note/evaluate holds the lock (a stalled disk never piles up threads)."""
    if not _LOCK.acquire(blocking=False):
        return False
    try:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        day = now.date().isoformat()
        v = np.asarray(values, dtype=np.float64)
        if v.ndim != 2 or v.shape[1] != len(features):
            return False
        tm = np.ones(v.shape[0], dtype=bool) if train_mask is None else np.asarray(train_mask, dtype=bool)
        if tm.shape != (v.shape[0],):
            return False
        key = f'{version}|{model_dir or ""}'
        d = _load()
        if not d or d.get('key') != key or d.get('features') != list(features):
            d = _new_state(key, features, package_ref(model_dir, features), top)
        elif d['ref_src'] != 'package':                                # a validated reference that appeared later for the same model is used from now on
            ref = package_ref(model_dir, features)
            if ref:
                d.update(ref=ref, ref_src='package', res=None)
                _clear_bins(d)                                         # re-review: bins counted against the self edges must never mix with the package edges
        d['top'] = list(top)
        if d['start'] is None:
            d['start'] = day
        day_d = d['days'].setdefault(day, {})
        hours = d.setdefault('hours', {})
        hours[day] = hours.get(day, 0) + 1
        fin = np.isfinite(v)
        rows = tm if d['ref_src'] == 'package' else np.ones(v.shape[0], dtype=bool)
        ref = {x['name']: x for x in (d['ref'] or {}).get('features', [])}
        dn = dropped_nan or {}
        pre = 't:' if d['ref_src'] == 'package' else ''                 # package: NaN on the TRAIN coins only (its nan_share's population); else every row
        for j, f in enumerate(features):
            col, ok = v[:, j], fin[:, j]
            c = day_d.setdefault(f, {'n': 0, 'nan': 0, 'bins': [0] * N_BINS})
            c['n'] += int(rows.sum()) + int(dn.get(pre + 'rows', 0))
            c['nan'] += int((~ok & rows).sum()) + int(dn.get(pre + f, 0))
            e = ref.get(f, {}).get('edges')
            if e is not None:
                b = np.bincount(FR.bin_of(e, col[ok & rows]), minlength=N_BINS)
                c['bins'] = [int(a) + int(x) for a, x in zip(c['bins'], b[:N_BINS])]
        if d['ref_src'] == 'building':
            _reservoir(d, v, fin, features, rng or random)
            if (now - datetime.fromisoformat(d['start'])).days >= SELFREF_DAYS:
                _freeze_self_ref(d)
                _clear_bins(d)                                          # no bins existed before the freeze (no edges): the PSI window starts clean
        for k in sorted(d['days'])[:-KEEP_DAYS]:
            d['days'].pop(k, None)
        for k in [k for k in hours if k not in d['days']]:
            hours.pop(k, None)
        _save(d)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning('drift feature note failed (%s)', e.__class__.__name__)
        return False
    finally:
        _LOCK.release()


def _clear_bins(d):
    """Zero every stored day's bins and mark those days as partial (their hours no longer count), so the PSI window starts clean."""
    for k in d['days']:
        for c in d['days'][k].values():
            c['bins'] = [0] * N_BINS
    d['hours'] = {k: 0 for k in d['days']}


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


def _full_hours(d, k):
    return d.get('hours', {}).get(k, 0) >= MIN_DAY_HOURS


def _window_psi(d, ref, days, min_rows):
    days = [k for k in days if _full_hours(d, k)]
    out = {}
    for f in d['features']:
        counts = np.zeros(N_BINS)
        for k in days:
            c = (d['days'].get(k) or {}).get(f)
            if c:
                counts += np.asarray(c['bins'], dtype=np.float64)
        if counts.sum() >= min_rows:
            p = psi(counts, ref.get(f, {}).get('share'))
            if p is not None:
                out[f] = round(p, 4)
    return out


def evaluate(now=None):
    """{'verdict', 'ref_src', 'top_psi': [(name, psi)] (5 largest, 7 complete days), 'nan_bad': [(name, excess share)], 'large_top': [...], 'reason'}.
    Reads complete UTC days only, so the result is the same at 00:40 and at 18:00. Never raises."""
    try:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        with _LOCK:
            d = _load()
            if not d:
                return {'verdict': THIN, 'ref_src': None, 'top_psi': [], 'nan_bad': [], 'large_top': [], 'reason': 'no_data'}
            today = now.date()
            full = [(today - timedelta(days=k)).isoformat() for k in range(1, PSI_DAYS + 1)]
            ref = {x['name']: x for x in (d['ref'] or {}).get('features', [])}
            nan_bad = []
            for f, c in (d['days'].get(full[0]) or {}).items():
                if c['n']:
                    excess = c['nan'] / c['n'] - float(ref.get(f, {}).get('nan_share') or 0.0)
                    if excess > NAN_ALERT:
                        nan_bad.append((f, round(excess, 4)))
            res = {'ref_src': d['ref_src'], 'nan_bad': sorted(nan_bad, key=lambda x: -x[1]), 'top_psi': [], 'large_top': []}
            if d['ref_src'] == 'building':
                started = datetime.fromisoformat(d['start']) if d.get('start') else now
                res.update(verdict=ALERT if nan_bad else THIN, reason=f"building:{min(SELFREF_DAYS, (now - started).days)}/{SELFREF_DAYS}")
                return res
            vals = _window_psi(d, ref, full, MIN_ROWS)
            top = [f for f in _top(d) if not is_market(f)]
            daily = [_window_psi(d, ref, [k], MIN_DAY_ROWS) for k in full[:PSI_ALERT_DAYS]]
            sustained_feats = [f for f in top if all(h.get(f, 0) > PSI_LARGE for h in daily)]     # a partial day has no PSI -> the rule cannot fire
            res['top_psi'] = sorted(vals.items(), key=lambda x: -x[1])[:5]
            res['large_top'] = [f for f in top if daily[0].get(f, 0) > PSI_LARGE]
            sustained = len(sustained_feats) >= PSI_ALERT_FEATURES
            if nan_bad:
                verdict, reason = ALERT, 'nan'
            elif sustained:
                verdict, reason = (ALERT if PSI_LOUD else WARN), 'psi'
                res['large_top'] = sustained_feats
            elif not vals:
                verdict, reason = THIN, 'few_rows'
            elif res['large_top']:
                verdict, reason = WARN, 'psi_day'
            else:
                verdict, reason = OK, ''
            res.update(verdict=verdict, reason=reason)
            return res
    except Exception as e:  # noqa: BLE001
        log.warning('drift feature evaluate failed (%s)', e.__class__.__name__)
        return {'verdict': THIN, 'ref_src': None, 'top_psi': [], 'nan_bad': [], 'large_top': [], 'reason': 'error'}
