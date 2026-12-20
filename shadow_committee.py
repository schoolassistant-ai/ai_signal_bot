"""A65: the seed committee (research/PREREG_FORWARD_COMMITTEE.md, frozen 2026-12-14) for the SHADOW runner and for the optional live C1 filter.

PURE: numpy / pandas / json / hashlib / lightgbm (lazy) / os / threading only. No telegram, execution, bot, trades, binance, requests or any other network
module (tests/test_a65_committee.py reads this file's imports and fails on any other). It can not place an order: it only turns model scores into booleans/frames.

One committee = ONE registry entry (one challenger slot) holding 3 members: the live champion (seed 7, scored by the live model, its p / threshold come from the
cycle frame) and two same-recipe re-fits (seeds 11 and 13, files under registry/<id>/m<seed>/). Each member keeps its OWN thresholds (meta.json thr_L / thr_S).
  C1 (all agree): a side qualifies when EVERY member has p >= its own threshold on that side.
  C2 (mean):      a side qualifies when mean(p) >= mean(thr).
Side and ranking exactly as committee.py (frozen I-018 code): committee margin e = mean(p - thr), mean threshold; the side with the larger relative margin
e / |mean thr| wins (long on a tie); ranking score = e on the chosen side.
Live C1 filter: a CHAMPION signal (its own side) is kept only if the OTHER members are >= their own threshold on that side. It never adds a trade.

Members belong to ONE champion (`for_trained_at`): once the live champion is another model the members are stale (members_stale) - scored by nobody.
"""
import hashlib
import json
import logging
import os
import threading

import numpy as np
import pandas as pd

log = logging.getLogger('shadow_committee')

KINDS = ('C1', 'C2')
SEP = '__'
_FILES = ('model_L.txt', 'model_S.txt', 'meta.json')
_LOCK = threading.Lock()
_CACHE = {}


class CommitteeError(Exception):
    """A committee problem. `reason` is a short code (never a path, never a secret)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- book ids
def book_id(entry_id, kind):
    return f'{entry_id}{SEP}{kind}'


def split_book_id(bid):
    """(entry_id, kind) for a committee book id, else None."""
    for k in KINDS:
        suf = SEP + k
        if isinstance(bid, str) and bid.endswith(suf) and len(bid) > len(suf):
            return bid[:-len(suf)], k
    return None


def is_committee(entry):
    return bool(entry) and isinstance(entry.get('members'), list) and bool(entry.get('members'))


# ---------------------------------------------------------------- members
def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def member_dir(root, entry, m):
    return os.path.join(root, entry['id'], m['dir'])


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float('inf')


class _Member:
    def __init__(self, d, seed):
        import lightgbm as lgb
        for fn in _FILES:
            if not os.path.isfile(os.path.join(d, fn)):
                raise CommitteeError('member_files_missing')
        with open(os.path.join(d, 'meta.json'), encoding='utf-8') as f:
            meta = json.load(f)
        feats = meta.get('features')
        if not (isinstance(feats, list) and feats and all(isinstance(x, str) for x in feats)):
            raise CommitteeError('member_meta_bad')
        if not (_finite(meta.get('thr_L')) and _finite(meta.get('thr_S'))):
            raise CommitteeError('member_meta_bad')
        self.seed, self.meta, self.features = int(seed), meta, list(feats)
        self.thrL, self.thrS = float(meta['thr_L']), float(meta['thr_S'])
        self.sha = {fn: file_sha256(os.path.join(d, fn)) for fn in _FILES}
        self._mL = lgb.Booster(model_file=os.path.join(d, 'model_L.txt'))
        self._mS = lgb.Booster(model_file=os.path.join(d, 'model_S.txt'))

    def predict(self, X):
        miss = [f for f in self.features if f not in X.columns]
        if miss:
            raise CommitteeError('features_missing')
        Z = X[self.features]
        pL, pS = np.asarray(self._mL.predict(Z), dtype=float), np.asarray(self._mS.predict(Z), dtype=float)
        if pL.shape != (len(X),) or pS.shape != (len(X),):
            raise CommitteeError('bad_output_shape')
        if not (np.isfinite(pL).all() and np.isfinite(pS).all()):
            raise CommitteeError('nan_output')
        return pL, pS


class Committee:
    """The EXTRA members (everything but the champion) of one registry entry, loaded and checked."""

    def __init__(self, root, entry, loader=None):
        mem = entry.get('members')
        if not is_committee(entry):
            raise CommitteeError('not_a_committee')
        self.entry_id = entry['id']
        self.for_trained_at = str(entry.get('for_trained_at', ''))
        load = loader or _Member
        self.extras = []
        for m in mem:
            if m.get('role') == 'champion':
                continue
            d = member_dir(root, entry, m)
            mm = load(d, m.get('seed'))
            if str((getattr(mm, 'meta', None) or {}).get('trained_at', '')) != self.for_trained_at:
                raise CommitteeError('member_other_fit')
            self.extras.append(mm)
        if not self.extras:
            raise CommitteeError('no_members')

    def sha_info(self):
        return {str(m.seed): getattr(m, 'sha', {}) for m in self.extras}

    def score(self, X):
        """[(pL, pS, thrL, thrS), ...] for the extra members, on X's rows."""
        return [(*m.predict(X), m.thrL, m.thrS) for m in self.extras]


def _stamp(root, entry):
    out = []
    for m in entry.get('members') or []:
        if m.get('role') == 'champion':
            continue
        for fn in _FILES:
            try:
                st = os.stat(os.path.join(member_dir(root, entry, m), fn))
                out.append((m.get('seed'), fn, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((m.get('seed'), fn, None, None))
    return tuple(out)


def get_committee(root, entry, loader=None):
    """Cached per (entry id, files' mtime/size): the models are loaded once, reloaded when a member file changes. Raises CommitteeError."""
    key = (entry.get('id'), _stamp(root, entry), str(entry.get('for_trained_at')), tuple(str(m.get('seed')) for m in entry.get('members') or []))
    with _LOCK:
        c = _CACHE.get(key)
    if c is not None:
        return c
    c = Committee(root, entry, loader)                           # loaded OUTSIDE the lock: a slow first load never blocks the other thread's cache read
    with _LOCK:
        for k in [k for k in _CACHE if k[0] == key[0]]:
            _CACHE.pop(k, None)
        _CACHE[key] = c
    return c


def clear_cache():
    with _LOCK:
        _CACHE.clear()


def check_champion(entry, champion_trained_at):
    """Raises CommitteeError('members_stale') when the live champion is not the model the members were fitted beside."""
    if str(champion_trained_at or '') != str(entry.get('for_trained_at', '')):
        raise CommitteeError('members_stale')


# ---------------------------------------------------------------- the books (shadow)
def champion_thr(X):
    """The champion's thresholds from its own frame columns (thr = p - e); the frame must carry pL, eL, pS, eS."""
    for c in ('pL', 'pS', 'eL', 'eS'):
        if c not in X.columns:
            raise CommitteeError('champion_columns_missing')
    if not len(X):
        raise CommitteeError('empty_frame')
    return float((X['pL'] - X['eL']).iloc[0]), float((X['pS'] - X['eS']).iloc[0])


def committee_frames(X, extras_scores):
    """{'C1': frame, 'C2': frame}; each frame has pL, pS, eL, eS, edge, side like shadow._predict (edge <= 0 = no signal). p columns are the
    committee means, eL / eS the mean margins, so shadow's thr = p - e is the MEAN threshold."""
    thrL, thrS = champion_thr(X)
    pL = np.vstack([np.asarray(X['pL'], float)] + [s[0] for s in extras_scores])
    pS = np.vstack([np.asarray(X['pS'], float)] + [s[1] for s in extras_scores])
    tL = np.array([[thrL]] + [[s[2]] for s in extras_scores], float)
    tS = np.array([[thrS]] + [[s[3]] for s in extras_scores], float)
    if not (np.isfinite(pL).all() and np.isfinite(pS).all()):
        raise CommitteeError('nan_output')
    e = {'L': (pL - tL).mean(axis=0), 'S': (pS - tS).mean(axis=0)}
    mt = {'L': float(tL.mean()), 'S': float(tS.mean())}
    rel = {s: e[s] / max(abs(mt[s]), 1e-9) for s in ('L', 'S')}
    out = {}
    for kind in KINDS:
        if kind == 'C1':
            ok = {'L': (pL >= tL).all(axis=0), 'S': (pS >= tS).all(axis=0)}
        else:
            ok = {'L': pL.mean(axis=0) >= mt['L'], 'S': pS.mean(axis=0) >= mt['S']}
        long_ = ok['L'] & ~(ok['S'] & (rel['S'] > rel['L']))
        short = ok['S'] & ~(ok['L'] & (rel['L'] >= rel['S']))
        sel = long_ | short
        edge = np.where(long_, e['L'], np.where(short, e['S'], -1.0))
        out[kind] = pd.DataFrame({'pL': pL.mean(axis=0), 'pS': pS.mean(axis=0), 'eL': e['L'], 'eS': e['S'], 'edge': np.where(sel, edge, -1.0),
                                  'side': np.where(long_, 'LONG', 'SHORT')}, index=X.index)
    return out


def agreement(X, valid, extras_scores):
    """(candidates, kept): among the champion's own candidates (`valid` rows, champion edge > 0) how many the other members confirm on the champion's side."""
    v = np.asarray(valid, bool)
    n = int(v.sum())
    if not n:
        return 0, 0
    keep = live_mask(X, extras_scores)
    return n, int((keep & v).sum())


def candidate_rows(X, valid, extras_scores, seeds, champion_seed):
    """A69: one plain dict per champion candidate (`valid` rows): symbol, side, and every member's probability on that side with that member's OWN threshold.
    Pure record-keeping for the shadow books: nothing reads it back."""
    v = np.asarray(valid, bool)
    if not v.any():
        return []
    thr = dict(zip(('L', 'S'), champion_thr(X)))
    side_long = (X['side'].astype(str).to_numpy() == 'LONG')
    out = []
    for i in np.flatnonzero(v):
        k = 'L' if side_long[i] else 'S'
        members = [dict(seed=int(champion_seed), p=float(X['p' + k].iloc[i]), thr=thr[k])]
        members += [dict(seed=int(s), p=float((pL if k == 'L' else pS)[i]), thr=float(tL if k == 'L' else tS)) for s, (pL, pS, tL, tS) in zip(seeds, extras_scores)]
        out.append(dict(symbol=str(X['symbol'].iloc[i]), side='LONG' if side_long[i] else 'SHORT', members=members,
                        confirmed=all(m['p'] >= m['thr'] for m in members[1:])))
    return out


def live_mask(X, extras_scores):
    """Boolean per row of X: every extra member is >= its OWN threshold on the champion's side of that row."""
    side_long = (X['side'].astype(str).to_numpy() == 'LONG')
    ok = np.ones(len(X), bool)
    for pL, pS, tL, tS in extras_scores:
        ok &= np.where(side_long, pL >= tL, pS >= tS)
    return ok


# ---------------------------------------------------------------- the live C1 filter
def live_c1(root, entry, X, champion_trained_at, loader=None):
    """(mask over X's rows, extras sha). Raises CommitteeError on ANY problem (the caller then keeps the champion's behaviour). Needs an ACTIVE entry."""
    if not is_committee(entry):
        raise CommitteeError('no_committee_entry')
    if entry.get('status') != 'challenger':
        raise CommitteeError('entry_not_active')
    check_champion(entry, champion_trained_at)
    cm = get_committee(root, entry, loader)
    return live_mask(X, cm.score(X))
