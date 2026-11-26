"""T0.3: daily backups of the bot's persistent data, delivered to a private Telegram group.

What goes in an archive is an ALLOWLIST (never a denylist): state.json, trades_export.csv (the journal
export) and the retrained models/ directory. Research data is a separate weekly archive. Nothing else
in DATA_DIR (bot.lock, *.tmp, models_new/, pre_restore_*) can enter, and before anything is sent every
member is scanned for the value of every secret in the process environment - a hit refuses the backup.

This module never talks to the exchange and never places orders. Telegram sending is injected
(`telegram.send_document`) so tests mock it. Nothing here logs a chat id or a secret value.
"""
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone

import config

log = logging.getLogger('backup')

FORMAT_VERSION = 1
MANIFEST_NAME = 'manifest.json'
MAX_PART_BYTES = 45 * 1024 * 1024          # Telegram bot upload limit is 50 MB; stay under it
MAX_RESTORE_BYTES = 20 * 1024 * 1024       # Telegram bot DOWNLOAD limit (getFile)
MAX_UNPACKED_BYTES = 400 * 1024 * 1024     # decompression-bomb guard on restore
_SECRET_WORDS = ('KEY', 'SECRET', 'TOKEN', 'PASSWORD', 'PASSWD', 'HEALTHCHECK')
_MIN_SECRET_LEN = 8
_MODEL_EXT = ('.txt', '.json')   # LightGBM text models + meta only (no pickles: restore must never deserialize code)

# archive-relative names that a MAIN backup may contain / a restore may write
MAIN_FILES = ('state.json', 'trades_export.csv')
MODEL_DIR = 'models'
RESEARCH_DIR = 'research'
REGISTRY_DIR = 'registry'      # T1.2: registry.json + registry/<id>/{model_L.txt, model_S.txt, meta.json, wf_report.txt, wf_folds.json}
REGISTRY_FILE = 'registry.json'
_REGISTRY_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$')


class BackupError(Exception):
    """A backup/restore step failed. The message never contains a secret value or a chat id."""


# --------------------------------------------------------------------------- secrets

def secret_values():
    """Every secret VALUE the process knows (env vars whose name has a credential word, plus the
    config copies). Short values are ignored (a 3-char 'secret' would match random bytes)."""
    vals = set()
    for name, v in os.environ.items():
        if v and any(w in name.upper() for w in _SECRET_WORDS):
            vals.add(v.strip())
    for name in ('TELEGRAM_BOT_TOKEN', 'BINANCE_API_KEY', 'BINANCE_API_SECRET', 'BINANCE_TESTNET_API_KEY',
                 'BINANCE_TESTNET_API_SECRET', 'BINANCE_LIVE_TRADE_API_KEY', 'BINANCE_LIVE_TRADE_API_SECRET',
                 'HEALTHCHECK_URL', 'WATCHDOG_URL'):
        v = getattr(config, name, '')
        if v:
            vals.add(str(v).strip())
    return {v for v in vals if len(v) >= _MIN_SECRET_LEN}


def find_secret_in(data, secrets=None):
    """True if any secret value occurs in `data` (bytes)."""
    secrets = secret_values() if secrets is None else secrets
    for s in secrets:
        if s.encode('utf-8', 'ignore') in data:
            return True
    return False


# --------------------------------------------------------------------------- building

def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _aware(now):
    """The bot's clock (trades.utcnow) is NAIVE UTC; make it tz-aware UTC so .timestamp() is right."""
    now = now or datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def _utc_stamp(now):
    return now.strftime('%Y%m%dT%H%M%SZ')


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


def collect_main_files(data_dir=None, state_bytes=None):
    """[(archive_name, bytes)] for the main backup. Missing files are simply absent. `state_bytes`
    (a snapshot the caller took under trades.LOCK) replaces reading state.json from disk."""
    data_dir = data_dir or config.DATA_DIR
    out = []
    for name in MAIN_FILES:
        if name == 'state.json' and state_bytes is not None:
            out.append((name, state_bytes))
            continue
        p = os.path.join(data_dir, name)
        if os.path.isfile(p):
            out.append((name, _read(p)))
    mdir = os.path.join(data_dir, MODEL_DIR)
    if os.path.isdir(mdir):
        for fn in sorted(os.listdir(mdir)):
            p = os.path.join(mdir, fn)
            if os.path.isfile(p) and not os.path.islink(p) and fn.lower().endswith(_MODEL_EXT):
                out.append((f'{MODEL_DIR}/{fn}', _read(p)))
    out.extend(_collect_registry(data_dir))
    return out


def _collect_registry(data_dir):
    """T1.2 (decision 3): the registry is on the daily allowlist - registry.json and ONE level of per-version files (.txt/.json).
    .bak / .tmp / .corrupt-* files, subdirectories, symlinks and anything else are not included. Shadow books are not backed up."""
    rdir = os.path.join(data_dir, REGISTRY_DIR)
    out = []
    if not os.path.isdir(rdir):
        return out
    p = os.path.join(rdir, REGISTRY_FILE)
    if os.path.isfile(p) and not os.path.islink(p):
        out.append((f'{REGISTRY_DIR}/{REGISTRY_FILE}', _read(p)))
    for vid in sorted(os.listdir(rdir)):
        vdir = os.path.join(rdir, vid)
        if not (os.path.isdir(vdir) and not os.path.islink(vdir) and _REGISTRY_ID_RE.match(vid)):
            continue
        for fn in sorted(os.listdir(vdir)):
            fp = os.path.join(vdir, fn)
            if os.path.isfile(fp) and not os.path.islink(fp) and fn.lower().endswith(_MODEL_EXT) and '/' not in fn:
                out.append((f'{REGISTRY_DIR}/{vid}/{fn}', _read(fp)))
    return out


def _write_archive(path, members, kind, now, extra=None):
    """members = [(name, bytes)]. Writes a .tar.gz with manifest.json FIRST."""
    manifest = {'format': FORMAT_VERSION, 'kind': kind, 'created_utc': now.isoformat(),
                'files': [{'name': n, 'size': len(b), 'sha256': _sha256(b)} for n, b in members]}
    if extra:
        manifest.update(extra)
    mbytes = json.dumps(manifest, indent=1, sort_keys=True).encode('utf-8')
    with tarfile.open(path, 'w:gz') as tar:
        for name, data in [(MANIFEST_NAME, mbytes)] + list(members):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = int(now.timestamp())
            ti.mode = 0o600
            tar.addfile(ti, io.BytesIO(data))
    return path


def build_main_archive(out_dir, now=None, data_dir=None, secrets=None, state_bytes=None):
    """Builds DATA backup. Raises BackupError (no secret value in the message) if any member
    contains a secret. Returns the archive path."""
    now = _aware(now)
    members = collect_main_files(data_dir, state_bytes)
    if not any(n == 'state.json' for n, _ in members):
        raise BackupError('state.json is missing - nothing meaningful to back up')
    _refuse_secrets(members, secrets)
    path = os.path.join(out_dir, f'smartbot_backup_{_utc_stamp(now)}.tar.gz')
    return _write_archive(path, members, 'main', now)


def _refuse_secrets(members, secrets=None):
    secrets = secret_values() if secrets is None else secrets
    for name, data in members:
        if find_secret_in(data, secrets):
            raise BackupError(f'a secret value was found inside {name} - backup refused (the file is NOT sent)')


def _file_sha_and_secret_scan(path, secrets):
    """Streams a (frozen) file once: returns (sha256, has_secret). Memory stays at one chunk."""
    h = hashlib.sha256()
    needles = [s.encode('utf-8', 'ignore') for s in secrets]
    keep = max((len(n) for n in needles), default=1) - 1
    tail, hit = b'', False
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            if not hit:
                window = tail + chunk
                hit = any(n in window for n in needles)
                tail = window[-keep:] if keep > 0 else b''
    return h.hexdigest(), hit


def _gz_size(path):
    import gzip
    total = 0
    with open(path, 'rb') as f, gzip.GzipFile(fileobj=_Counter(), mode='wb') as gz:
        counter = gz.fileobj
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            gz.write(chunk)
    return counter.n


class _Counter:
    """File-like sink that only counts bytes written (to size a gzip without holding it)."""
    def __init__(self):
        self.n = 0

    def write(self, b):
        self.n += len(b)
        return len(b)

    def flush(self):
        pass


def build_research_archives(out_dir, now=None, data_dir=None, secrets=None, max_part_bytes=MAX_PART_BYTES):
    """Weekly research backup, split into parts that each stay under max_part_bytes COMPRESSED.
    Files are first FROZEN (copied to a scratch dir) because the research CSVs are appended to by
    the live bot; everything after works on the frozen copy and streams (low RAM).
    Returns (list_of_paths, list_of_skipped_names). A file that cannot fit in a part by itself is
    reported as skipped (never silently dropped)."""
    now = _aware(now)
    data_dir = data_dir or config.DATA_DIR
    secrets = secret_values() if secrets is None else secrets
    rdir = os.path.join(data_dir, RESEARCH_DIR)
    if not os.path.isdir(rdir):
        return [], []
    frozen_dir = tempfile.mkdtemp(prefix='smartbot_rs_', dir=out_dir)
    try:
        entries = []  # (archive_name, frozen_path, size, sha, gzsize)
        for fn in sorted(os.listdir(rdir)):
            src = os.path.join(rdir, fn)
            if not (os.path.isfile(src) and not os.path.islink(src) and fn.lower().endswith(('.csv', '.json'))):
                continue
            dst = os.path.join(frozen_dir, fn)
            shutil.copyfile(src, dst)
            sha, hit = _file_sha_and_secret_scan(dst, secrets)
            if hit:
                raise BackupError(f'a secret value was found inside {RESEARCH_DIR}/{fn} - backup refused (the file is NOT sent)')
            entries.append((f'{RESEARCH_DIR}/{fn}', dst, os.path.getsize(dst), sha, _gz_size(dst)))
        if not entries:
            return [], []
        skipped = [e[0] for e in entries if e[4] > max_part_bytes]
        fit = [e for e in entries if e[4] <= max_part_bytes]
        groups, cur, cur_sz = [], [], 0
        for e in fit:
            if cur and cur_sz + e[4] > max_part_bytes * 0.95:   # headroom: per-file gz sizes are an estimate
                groups.append(cur)
                cur, cur_sz = [], 0
            cur.append(e)
            cur_sz += e[4]
        if cur:
            groups.append(cur)
        paths, stamp = [], _utc_stamp(now)
        for idx, grp in enumerate(groups, 1):
            p = os.path.join(out_dir, f'smartbot_research_{stamp}_part{idx}of{len(groups)}.tar.gz')
            manifest = {'format': FORMAT_VERSION, 'kind': 'research', 'created_utc': now.isoformat(),
                        'part': idx, 'parts': len(groups),
                        'files': [{'name': n, 'size': sz, 'sha256': sha} for n, _, sz, sha, _ in grp]}
            mbytes = json.dumps(manifest, indent=1, sort_keys=True).encode('utf-8')
            with tarfile.open(p, 'w:gz') as tar:
                ti = tarfile.TarInfo(MANIFEST_NAME); ti.size = len(mbytes); ti.mtime = int(now.timestamp()); ti.mode = 0o600
                tar.addfile(ti, io.BytesIO(mbytes))
                for n, fp, sz, _, _ in grp:
                    ti = tarfile.TarInfo(n); ti.size = sz; ti.mtime = int(now.timestamp()); ti.mode = 0o600
                    with open(fp, 'rb') as f:
                        tar.addfile(ti, f)
            paths.append(p)
        return paths, skipped
    finally:
        shutil.rmtree(frozen_dir, ignore_errors=True)


# --------------------------------------------------------------------------- reading / restoring

def _safe_name(name):
    if not name or name.startswith(('/', '\\')) or '\\' in name or re.match(r'^[A-Za-z]:', name):
        return False
    parts = name.split('/')
    return all(p not in ('', '.', '..') for p in parts)


def _allowed_name(name, kind):
    if kind == 'main':
        if name in MAIN_FILES:
            return True
        if name == f'{REGISTRY_DIR}/{REGISTRY_FILE}':
            return True
        parts = name.split('/')
        if len(parts) == 3 and parts[0] == REGISTRY_DIR and _REGISTRY_ID_RE.match(parts[1]) and len(parts[2]) > 5                 and parts[2].lower().endswith(_MODEL_EXT) and not parts[2].startswith('.'):
            return True
        return name.startswith(MODEL_DIR + '/') and name.count('/') == 1 and name.lower().endswith(_MODEL_EXT)
    if kind == 'research':
        return name.startswith(RESEARCH_DIR + '/') and name.count('/') == 1 and name.lower().endswith(('.csv', '.json'))
    return False


def read_archive(path):
    """Opens and fully VALIDATES an archive without touching DATA_DIR. Returns
    (manifest, {name: bytes}). Raises BackupError on anything unsafe or inconsistent."""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        raise BackupError(f'cannot read the archive: {e.__class__.__name__}')
    if size > MAX_PART_BYTES + 5 * 1024 * 1024:
        raise BackupError('archive is larger than any backup this bot produces')
    files, manifest, total = {}, None, 0
    try:
        with tarfile.open(path, 'r:gz') as tar:
            for ti in tar:
                if not ti.isreg():
                    raise BackupError(f'unsafe archive member type: {ti.name!r}')
                if not _safe_name(ti.name):
                    raise BackupError(f'unsafe archive member name: {ti.name!r}')
                total += ti.size
                if total > MAX_UNPACKED_BYTES:
                    raise BackupError('archive unpacks to more than the allowed size')
                data = tar.extractfile(ti).read()
                if ti.name in files or (ti.name == MANIFEST_NAME and manifest is not None):
                    raise BackupError(f'duplicate archive member: {ti.name!r}')
                if ti.name == MANIFEST_NAME:
                    manifest = json.loads(data.decode('utf-8'))
                else:
                    files[ti.name] = data
    except BackupError:
        raise
    except (tarfile.TarError, OSError, EOFError, ValueError) as e:
        raise BackupError(f'not a valid backup archive ({e.__class__.__name__})')
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT_VERSION:
        raise BackupError('missing or unsupported manifest')
    kind = manifest.get('kind')
    listed = manifest.get('files')
    if kind not in ('main', 'research') or not isinstance(listed, list):
        raise BackupError('malformed manifest')
    names = []
    for entry in listed:
        n = entry.get('name') if isinstance(entry, dict) else None
        if not isinstance(n, str) or not _safe_name(n) or not _allowed_name(n, kind):
            raise BackupError(f'manifest lists a file that is not allowed: {n!r}')
        if n not in files:
            raise BackupError(f'file listed in the manifest is missing: {n}')
        if _sha256(files[n]) != entry.get('sha256') or len(files[n]) != entry.get('size'):
            raise BackupError(f'checksum mismatch for {n}')
        names.append(n)
    if set(files) != set(names) or len(names) != len(set(names)):
        raise BackupError('archive contains files that are not in the manifest')
    if kind == 'main':
        try:
            st = json.loads(files['state.json'].decode('utf-8'))
        except (KeyError, ValueError):
            raise BackupError('state.json inside the archive is missing or not valid JSON')
        if not isinstance(st, dict) or not isinstance(st.get('open'), list) or not isinstance(st.get('closed'), list):
            raise BackupError('state.json inside the archive has an unexpected shape')
    return manifest, files


def describe(manifest, files):
    """Arabic-free neutral summary used by both the CLI and the Telegram confirm message."""
    st = None
    if 'state.json' in files:
        st = json.loads(files['state.json'].decode('utf-8'))
    parts = [f"kind={manifest['kind']}", f"created={manifest['created_utc'][:19]}Z", f'files={len(files)}']
    if st is not None:
        parts += [f"open={len(st['open'])}", f"closed={len(st['closed'])}"]
    return ' | '.join(parts)


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.restore_tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def apply_restore(manifest, files, dest_dir, now=None):
    """Writes the validated archive into dest_dir. A copy of everything it is about to replace is
    first saved under dest_dir/pre_restore_<stamp>/. Returns the pre-restore directory path."""
    now = _aware(now)
    pre = os.path.join(dest_dir, f'pre_restore_{_utc_stamp(now)}')
    n = 1
    while os.path.exists(pre):
        n += 1
        pre = os.path.join(dest_dir, f'pre_restore_{_utc_stamp(now)}_{n}')
    os.makedirs(pre)
    for name in files:
        cur = os.path.join(dest_dir, *name.split('/'))
        if os.path.isfile(cur):
            tgt = os.path.join(pre, *name.split('/'))
            os.makedirs(os.path.dirname(tgt), exist_ok=True)
            shutil.copy2(cur, tgt)
    try:
        if manifest['kind'] == 'main':
            # state.json.bak would otherwise hold the pre-restore state and win if state.json is later damaged
            cur_state = os.path.join(dest_dir, 'state.json')
            for extra in (cur_state + '.bak',):
                if os.path.isfile(extra):
                    shutil.copy2(extra, os.path.join(pre, os.path.basename(extra)))
        for name, data in files.items():
            if name == 'state.json':
                continue  # last: it is the file everything else is consistent with
            _atomic_write(os.path.join(dest_dir, *name.split('/')), data)
        if 'state.json' in files:
            _atomic_write(os.path.join(dest_dir, 'state.json'), files['state.json'])
            bak = os.path.join(dest_dir, 'state.json.bak')
            if os.path.isfile(bak):
                os.remove(bak)
    except BaseException:
        # a half-applied restore must not stay on disk: put every replaced file back, then re-raise
        for root, _, names in os.walk(pre):
            for n in names:
                rel = os.path.relpath(os.path.join(root, n), pre)
                shutil.copy2(os.path.join(root, n), os.path.join(dest_dir, rel))
        raise
    return pre


# --------------------------------------------------------------------------- scheduling / sending

def utc_today(now=None):
    return _aware(now).date().isoformat()


def iso_week(now=None):
    y, w, _ = _aware(now).isocalendar()
    return f'{y}-W{w:02d}'


def _chat_id():
    return (os.getenv('BACKUP_CHAT_ID') or '').strip()


def run_backup(send_document, now=None, kind='main', data_dir=None, state_bytes=None):
    """Builds and uploads ONE kind of backup ('main' or 'research'). send_document(path, caption,
    chat_id) -> bool. Returns (ok, detail); detail is a short string with no secret value and no chat
    id. Never raises."""
    now = _aware(now)
    chat = _chat_id()
    if not chat:
        return False, 'BACKUP_CHAT_ID not set'
    tmpdir = tempfile.mkdtemp(prefix='smartbot_bk_')
    try:
        skipped = []
        if kind == 'research':
            paths, skipped = build_research_archives(tmpdir, now, data_dir)
            if not paths and not skipped:
                return True, 'no research files yet'
        else:
            paths = [build_main_archive(tmpdir, now, data_dir, state_bytes=state_bytes)]
        for p in paths:
            if os.path.getsize(p) > 50 * 1024 * 1024:
                raise BackupError(f'{os.path.basename(p)} is larger than the Telegram upload limit')
        for i, p in enumerate(paths, 1):
            if not send_document(p, f'smartbot {kind} backup {_utc_stamp(now)} ({i}/{len(paths)})', chat):
                raise BackupError(f'upload of {os.path.basename(p)} to Telegram failed')
        detail = f'{len(paths)} file(s), {sum(os.path.getsize(p) for p in paths) // 1024} KB'
        if skipped:
            detail += f'; too large to send: {", ".join(skipped)}'
        return True, detail
    except BackupError as e:
        return False, str(e)
    except Exception as e:  # never let a backup problem escape; the class name is enough (no values)
        log.exception('backup crashed')
        return False, f'unexpected error ({e.__class__.__name__})'
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def due(state, now=None):
    """(daily_due, research_due) for a scheduler tick."""
    now = _aware(now)
    daily = state.get('last_backup_date') != utc_today(now)
    research = daily and state.get('last_research_backup_week') != iso_week(now)
    return daily, research
