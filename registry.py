"""T1.2: model registry. Pure data on disk: no network, no bot/telegram/execution/trades import.

    DATA_DIR/registry/registry.json          {"version": 1, "entries": [...]}   (atomic tmp+replace, .bak of the previous version)
    DATA_DIR/registry/<id>/model_L.txt ...   artifacts of one version (copied in by register())

Deliberately NOT inside state.json: a registry/shadow problem can never corrupt the live state, and restoring the state does not
rewind the registry. Rules enforced here (tests/test_registry.py):
  * at most MAX_CHALLENGERS challengers; a 4th is REFUSED, never evicts one; 'suspended' still occupies a slot
  * a challenger needs a walk-forward report whose meta says embargo_hours >= 48 and purged = true
  * ids are unique and path-safe; exactly one champion; status changes only through set_status() (promotion belongs to T1.4)
  * a corrupt file never raises into the caller: .bak is tried, the broken file is quarantined (.corrupt-<ts>)
"""
import copy
import json
import logging
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone

import config
import universe as U

log = logging.getLogger('registry')

MAX_CHALLENGERS = config.SHADOW_MAX_CHALLENGERS
TYPES = ('entry', 'exit', 'policy')
KINDS = ('spot', 'futures')
STATUSES = ('challenger', 'champion', 'retired', 'suspended')
_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$')
_ARTIFACT_EXT = ('.txt', '.json')          # same rule as backup._MODEL_EXT: LightGBM text models + json, never pickles
FORMAT_VERSION = 1


class RegistryError(Exception):
    """A registry rule was violated. The message never contains a secret value."""


def _now_iso():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec='seconds')


def default_root():
    return os.path.join(config.DATA_DIR, 'registry')


class Registry:
    def __init__(self, root=None):
        self.root = root or default_root()
        self.path = os.path.join(self.root, 'registry.json')
        self.warning = None                 # set when the file had to be recovered/quarantined (the caller may tell a human once)
        self._lock = threading.RLock()
        self._entries = []
        self._load()

    # ------------------------------------------------------------------ persistence
    def _read(self, path):
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get('version') != FORMAT_VERSION or not isinstance(d.get('entries'), list):
            raise ValueError('unexpected registry shape')
        for e in d['entries']:
            if not isinstance(e, dict) or not _ID_RE.match(str(e.get('id', ''))) or e.get('status') not in STATUSES:
                raise ValueError('bad registry entry')
        return d['entries']

    def _quarantine(self, path):
        try:
            os.replace(path, f'{path}.corrupt-{int(time.time())}')
        except OSError:
            pass

    def _load(self):
        with self._lock:
            if not os.path.exists(self.path) and not os.path.exists(self.path + '.bak'):
                self._entries = []
                return
            try:
                self._entries = self._read(self.path)
                return
            except Exception as e:  # noqa: BLE001  (corrupt/unreadable: never raise into the bot)
                log.warning('registry.json unreadable (%s) - trying the .bak', e.__class__.__name__)
                if os.path.exists(self.path):
                    self._quarantine(self.path)
            try:
                self._entries = self._read(self.path + '.bak')
                self.warning = 'registry.json was corrupt; recovered the previous version from registry.json.bak'
                self._save()
                return
            except Exception as e:  # noqa: BLE001
                log.warning('registry.json.bak unusable too (%s) - starting with an empty registry', e.__class__.__name__)
                if os.path.exists(self.path + '.bak'):
                    self._quarantine(self.path + '.bak')
            self._entries = []
            self.warning = 'registry.json and its .bak were corrupt; started empty (the files were quarantined as .corrupt-*)'

    def _save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.path + '.tmp'
        data = json.dumps({'version': FORMAT_VERSION, 'entries': self._entries}, indent=1, sort_keys=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(self.path):
            shutil.copyfile(self.path, self.path + '.bak')
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ queries (always copies)
    def entries(self):
        with self._lock:
            return copy.deepcopy(self._entries)

    def get(self, rid):
        with self._lock:
            for e in self._entries:
                if e['id'] == rid:
                    return copy.deepcopy(e)
        return None

    def champion(self):
        with self._lock:
            for e in self._entries:
                if e['status'] == 'champion':
                    return copy.deepcopy(e)
        return None

    def challengers(self):
        """Every entry that occupies a challenger slot (challenger + suspended)."""
        with self._lock:
            return [copy.deepcopy(e) for e in self._entries if e['status'] in ('challenger', 'suspended')]

    def active_challengers(self):
        with self._lock:
            return [copy.deepcopy(e) for e in self._entries if e['status'] == 'challenger']

    def model_dir(self, rid):
        return os.path.join(self.root, rid)

    # ------------------------------------------------------------------ writes
    def _find(self, rid):
        for e in self._entries:
            if e['id'] == rid:
                return e
        return None

    @staticmethod
    def validate_wf(wf):
        """A walk-forward report is only accepted if its splits were purged with >= EMBARGO_HOURS."""
        if not isinstance(wf, dict) or not wf:
            raise RegistryError('a challenger needs a walk-forward report (wf)')
        emb = wf.get('embargo_hours')
        if not isinstance(emb, (int, float)) or isinstance(emb, bool) or emb < U.EMBARGO_HOURS:
            raise RegistryError(f'walk-forward report must state embargo_hours >= {U.EMBARGO_HOURS}')
        if wf.get('purged') is not True:
            raise RegistryError('walk-forward report must state purged = true')

    @staticmethod
    def _check_model_meta(e, artifacts):
        """T1.3: a model whose meta.json carries a feature_set must match the entry's, and a futures-feature-set model is only ever scored
        on the FUTURES feed (e['feed'] = 'futures'; never on the spot frame: that would be train/serve skew). Entries without a feature_set in
        their meta (the T1.2 test clones) keep the spot feed."""
        e['feed'] = 'spot'
        if not artifacts or not os.path.exists(os.path.join(artifacts, 'meta.json')):
            if e.get('feature_set') == U.FUT_FEATURE_SET:
                raise RegistryError('a futures-feature-set entry needs its meta.json (it could not be routed to the futures feed)')
            return
        try:
            with open(os.path.join(artifacts, 'meta.json'), encoding='utf-8') as f:
                meta = json.load(f)
        except Exception:  # noqa: BLE001
            raise RegistryError('meta.json is not valid JSON')
        fs = meta.get('feature_set')
        if fs is None:
            return
        if fs != e.get('feature_set'):
            raise RegistryError(f"entry feature_set {e.get('feature_set')!r} does not match the model's meta.json ({fs!r})")
        if fs == U.FUT_FEATURE_SET:
            if e.get('kind') != 'futures':
                raise RegistryError(f'feature_set {fs} is a futures model: kind must be futures')
            feats = meta.get('features')
            if not (isinstance(feats, list) and feats and all(isinstance(x, str) for x in feats) and set(U.F.XS_FEATURES) <= set(feats)):
                raise RegistryError('futures model meta.json needs a feature list that includes every xs_* feature')
            for k in ('thr_L', 'thr_S'):
                v = meta.get(k)
                if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
                    raise RegistryError(f'futures model meta.json needs a numeric {k}')
            if meta.get('min_age_bars') not in (None, config.MIN_BARS):
                raise RegistryError('model was trained with a different min_age_bars than the live bot uses')
            e['feed'] = 'futures'

    def register(self, entry, artifacts=None):
        """Adds a CHALLENGER. `artifacts` = a directory whose .txt/.json files are copied to registry/<id>/. Returns the id."""
        with self._lock:
            e = copy.deepcopy(entry)
            rid = str(e.get('id', ''))
            if not _ID_RE.match(rid):
                raise RegistryError('invalid id (letters, digits, . _ - only)')
            if '__' in rid:
                raise RegistryError('invalid id: a double underscore is reserved for the committee books (A65)')
            if self._find(rid):
                raise RegistryError(f'id {rid} already exists')
            if e.get('type') not in TYPES:
                raise RegistryError(f'type must be one of {TYPES}')
            if e.get('kind') not in KINDS:
                raise RegistryError(f'kind must be one of {KINDS}')
            if e.get('status') not in (None, 'challenger'):
                raise RegistryError('a new entry is always a challenger; status changes only through set_status()')
            if len(self.challengers()) >= MAX_CHALLENGERS:
                raise RegistryError(f'at most {MAX_CHALLENGERS} challengers (suspended ones count): retire one first')
            self.validate_wf(e.get('wf'))
            self._check_model_meta(e, artifacts)
            e['status'] = 'challenger'
            e['created_at'] = _now_iso()
            e.setdefault('flags', {})
            dest = self.model_dir(rid)
            copied = False
            try:
                if artifacts:
                    if os.path.isdir(dest):               # orphan of a crash between the copy and the save (the id is not registered)
                        shutil.rmtree(dest, ignore_errors=True)
                    try:
                        os.makedirs(dest, exist_ok=False)
                    except OSError as oe:
                        raise RegistryError(f'cannot create the artifact directory ({oe.__class__.__name__})')
                    copied = True
                    for fn in sorted(os.listdir(artifacts)):
                        src = os.path.join(artifacts, fn)
                        if os.path.isfile(src) and not os.path.islink(src) and fn.lower().endswith(_ARTIFACT_EXT):
                            shutil.copyfile(src, os.path.join(dest, fn))
                self._entries.append(e)
                try:
                    self._save()
                except BaseException:
                    self._entries.pop()
                    raise
            except BaseException:
                if copied:
                    shutil.rmtree(dest, ignore_errors=True)
                raise
            return rid

    def register_committee(self, rid, for_trained_at, member_dirs, champion_seed=7, notes=''):
        """A65: ONE challenger slot holding a seed committee. `member_dirs` = {seed: directory with model_L.txt, model_S.txt, meta.json} for the EXTRA members; the
        champion member is the live model (scored from the cycle frame). Every member's meta.json must carry the same trained_at as `for_trained_at` (the champion
        it was fitted beside) and finite thr_L / thr_S. Files are copied to registry/<rid>/m<seed>/ (whole, via a temp dir). Returns the id. Never promotable."""
        import hashlib
        files = ('model_L.txt', 'model_S.txt', 'meta.json')
        with self._lock:
            rid = str(rid)
            if not _ID_RE.match(rid) or '__' in rid:
                raise RegistryError('invalid id (letters, digits, . _ - only, no double underscore)')
            if self._find(rid):
                raise RegistryError(f'id {rid} already exists')
            if any(e.get('members') and e['status'] in ('challenger', 'suspended') for e in self._entries):
                raise RegistryError('a committee already occupies a slot: retire it first')
            if len(self.challengers()) >= MAX_CHALLENGERS:
                raise RegistryError(f'at most {MAX_CHALLENGERS} challengers (suspended ones count): retire one first')
            if not member_dirs:
                raise RegistryError('a committee needs at least one extra member')
            members = [dict(role='champion', seed=int(champion_seed))]
            copies = []
            fset = None
            for seed in sorted(member_dirs):
                d = member_dirs[seed]
                if not all(os.path.isfile(os.path.join(d, f)) for f in files):
                    raise RegistryError(f'member {seed}: model_L.txt, model_S.txt and meta.json are all needed')
                try:
                    with open(os.path.join(d, 'meta.json'), encoding='utf-8') as f:
                        meta = json.load(f)
                except Exception:  # noqa: BLE001
                    raise RegistryError(f'member {seed}: meta.json is not valid JSON')
                if str(meta.get('trained_at')) != str(for_trained_at):
                    raise RegistryError(f'member {seed}: trained_at does not match the champion it belongs to')
                feats = meta.get('features')
                if not (isinstance(feats, list) and feats and all(isinstance(x, str) for x in feats)):
                    raise RegistryError(f'member {seed}: meta.json needs a feature list')
                for k in ('thr_L', 'thr_S'):
                    v = meta.get(k)
                    if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
                        raise RegistryError(f'member {seed}: meta.json needs a numeric {k}')
                fset = fset or meta.get('feature_set')
                sha = {fn: hashlib.sha256(open(os.path.join(d, fn), 'rb').read()).hexdigest() for fn in files}
                members.append(dict(seed=int(seed), dir=f'm{int(seed)}', sha=sha))
                copies.append((int(seed), d))
            e = dict(id=rid, type='entry', kind='spot', feature_set=str(fset or 'base'), trained_at=str(for_trained_at), for_trained_at=str(for_trained_at),
                     members=members, wf=None, status='challenger', feed='spot', created_at=_now_iso(), source='committee', notes=notes or 'seed committee (C1/C2 books)',
                     flags={})
            dest = self.model_dir(rid)
            tmp = dest + '.tmp'
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.rmtree(dest, ignore_errors=True)
            try:
                for seed, d in copies:
                    td = os.path.join(tmp, f'm{seed}')
                    os.makedirs(td)
                    for fn in files:
                        shutil.copyfile(os.path.join(d, fn), os.path.join(td, fn))
                os.replace(tmp, dest)
                self._entries.append(e)
                try:
                    self._save()
                except BaseException:
                    self._entries.pop()
                    raise
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                shutil.rmtree(dest, ignore_errors=True)
                raise
            return rid

    def active_committee(self):
        """The committee entry that occupies a slot as an ACTIVE challenger (copy), else None."""
        with self._lock:
            for e in self._entries:
                if e.get('members') and e['status'] == 'challenger':
                    return copy.deepcopy(e)
        return None

    def ensure_champion(self, meta, kind='spot'):
        """Registers the model the bot is trading as the read-only champion (idempotent). A NEW model (different trained_at/feature set)
        becomes the champion and the previous champion is kept as 'retired' (history). Artifacts are not copied: the live model lives
        in its own directory. Returns the champion id."""
        with self._lock:
            tag = str(meta.get('feature_set', 'base'))
            rid = f"{kind}-{str(meta.get('trained_at', 'unknown'))}-{tag}"
            rid = re.sub(r'[^A-Za-z0-9._-]', '_', rid)
            cur = self._find(rid)
            if cur and cur['status'] == 'champion':
                return rid
            if cur:                       # same version seen again after a rollback: it becomes champion again
                cur['status'] = 'champion'
            else:
                self._entries.append(dict(id=rid, type='entry', kind=kind, feature_set=tag, trained_at=str(meta.get('trained_at', '')),
                                          data_window=meta.get('data_window'), universe_hash=meta.get('universe_hash'), params={},
                                          thr_policy={'name': 'train_q95'}, wf=None, status='champion', created_at=_now_iso(),
                                          source='bot-start', notes='read-only baseline: the model the bot trades', flags={}))
            for e in self._entries:
                if e['id'] != rid and e['status'] == 'champion':
                    e['status'] = 'retired'
            self._save()
            return rid

    def set_status(self, rid, status, by):
        """Status changes. The runner may only suspend; a human (T1.4) retires/re-enables. 'champion' is never set here."""
        with self._lock:
            e = self._find(rid)
            if e is None:
                raise RegistryError(f'unknown id {rid}')
            if status not in STATUSES:
                raise RegistryError(f'status must be one of {STATUSES}')
            if status == 'champion':
                raise RegistryError('promotion to champion is T1.4 (two-step, human approved), not available here')
            if e['status'] == 'champion':
                raise RegistryError('the champion is read-only here')
            if by == 'runner' and status != 'suspended':
                raise RegistryError('the shadow runner may only suspend a challenger')
            if by == 'runner' and e['status'] != 'challenger':
                raise RegistryError('the shadow runner may only suspend an active challenger (a retired book stays retired)')
            old = e['status']
            e['status'] = status
            try:
                self._save()
            except BaseException:
                e['status'] = old
                raise

    def archive_artifacts(self, rid, src_dir):
        """T1.4a: copies the .txt/.json artifacts of a model that lives OUTSIDE the registry (the live champion in /data/models or the bundled dir) into
        registry/<rid>/ so it can be scored in shadow and rolled back to. Never overwrites an existing complete copy. Returns the target directory."""
        with self._lock:
            if self._find(rid) is None:
                raise RegistryError(f'unknown id {rid}')
            dest = self.model_dir(rid)
            need = ('model_L.txt', 'model_S.txt', 'meta.json')
            if all(os.path.exists(os.path.join(dest, f)) for f in need):
                return dest
            tmp = dest + '.tmp'                                   # copied whole into a temp dir, then renamed: a crash never leaves a half-complete copy that looks complete
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            for fn in sorted(os.listdir(src_dir)):
                src = os.path.join(src_dir, fn)
                if os.path.isfile(src) and not os.path.islink(src) and fn.lower().endswith(_ARTIFACT_EXT):
                    shutil.copyfile(src, os.path.join(tmp, fn))
            if not all(os.path.exists(os.path.join(tmp, f)) for f in need):
                shutil.rmtree(tmp, ignore_errors=True)
                raise RegistryError('the source model directory is incomplete')
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(tmp, dest)
            return dest

    def swap_champion(self, rid, allow_inactive=False):
        """T1.4a (human approved, called only by promotion.apply_pending): `rid` (a challenger) becomes the champion and the previous champion becomes a
        CHALLENGER (it stays in shadow). One atomic save; the challenger count never changes. Idempotent when `rid` already is the champion."""
        with self._lock:
            e = self._find(rid)
            if e is None:
                raise RegistryError(f'unknown id {rid}')
            if e['status'] == 'champion':
                return rid
            if e.get('members'):
                raise RegistryError('a seed committee is never promoted (A65)')
            if e['status'] != 'challenger' and not (allow_inactive and e['status'] in ('suspended', 'retired')):
                raise RegistryError(f'{rid} is {e["status"]}: only an active challenger can become the champion')
            cur = next((x for x in self._entries if x['status'] == 'champion'), None)
            if cur is None:
                raise RegistryError('there is no champion to swap with')
            old = (e['status'], cur['status'], cur.get('feed'))
            e['status'] = 'champion'
            cur['status'] = 'challenger'
            cur.setdefault('feed', 'spot')
            try:
                self._save()
            except BaseException:
                e['status'], cur['status'] = old[0], old[1]
                if old[2] is None:
                    cur.pop('feed', None)
                raise
            return rid

    def set_flag(self, rid, flag, value):
        with self._lock:
            e = self._find(rid)
            if e is None:
                raise RegistryError(f'unknown id {rid}')
            flags = e.setdefault('flags', {})
            old = flags.get(flag, None)
            flags[flag] = value
            try:
                self._save()
            except BaseException:
                if old is None:
                    flags.pop(flag, None)
                else:
                    flags[flag] = old
                raise
