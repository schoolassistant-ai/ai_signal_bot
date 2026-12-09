"""A52: one Telegram message per "needs Ahmed" item of research/lab/brain_queue.csv (needs_ahmed == yes, or status WAITING_AHMED).
Says what decision is needed (title + the note, which Lane B starts with "NEEDS (Ahmed ...)" and a recommendation) - once per item and per note text
(a changed note is a new message). State: DATA_DIR/needs_notice.json {id: sha1(note)[:12]}. Read-only; a no-op unless NEEDS_AHMED_NOTICE. Never raises."""
import csv
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

import config

log = logging.getLogger(__name__)
QUEUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'research', 'lab', 'brain_queue.csv')
MAX_PER_RUN = 3           # a first run with many old items must not flood the chat
BACKOFF_BASE_S = 3600     # QA #4: a failed send waits 1 h, 2 h, 4 h ... (max 24 h) before that item is tried again
BACKOFF_MAX_S = 24 * 3600
_SENT = set()             # QA #9: (id, note hash) sent by THIS process: the duplicate guard even when the state file cannot be written / read
_FAIL = {}                # (id, hash) -> (failures, not_before)
_THREAD = {'t': None}


def _state_path():
    return os.path.join(config.DATA_DIR, 'needs_notice.json')


def _load_state():
    """(state, corrupt). A MISSING file is a first run ({}), an unreadable/corrupt one is NOT: the caller must then treat every item as already sent (fail quiet, QA #9)."""
    try:
        with open(_state_path(), encoding='utf-8') as f:
            d = json.load(f)
        return (d, False) if isinstance(d, dict) else ({}, True)
    except FileNotFoundError:
        return {}, False
    except (OSError, ValueError):
        return {}, True


def _load():
    return _load_state()[0]


def _save(st):
    try:
        tmp = _state_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(st, f)
        os.replace(tmp, _state_path())
        return True
    except OSError as e:
        log.warning('needs-notice state not saved (%s)', e.__class__.__name__)
        return False


def pending_items(path=None, today=None):
    out = []
    today = today or datetime.now(timezone.utc).date()
    try:
        with open(path or QUEUE, encoding='utf-8', newline='') as f:
            for r in csv.DictReader(f):
                st = (r.get('status') or '').strip().upper()
                if st in ('DONE', 'REJECTED', 'DROPPED'):                          # a finished item never notifies (Q-009 after its run)
                    continue
                if (r.get('needs_ahmed') or '').strip().lower() == 'yes' or st == 'WAITING_AHMED':
                    due = _due(r.get('eta'))
                    if due is not None and today < due - timedelta(days=1):         # a future due date: only from one day before it
                        continue
                    out.append(r)
    except OSError:
        pass
    return out


def _due(eta):
    try:
        return datetime.strptime((eta or '').strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None                                                                 # '-' or empty = no due date


REC_WORD = 'توصية Claude:'


def _arabic_part(note):
    """Lane B's note = English research text, then ' || ', then the Egyptian Arabic decision text 'قرار أحمد (...): <what> توصية Claude: <recommendation>'."""
    return note.split('||', 1)[1].strip() if '||' in note else ''


def message(r):
    """Short Egyptian Arabic, two lines: what is needed + Claude's recommendation (taken from the Arabic part after '||' in the note). Without an Arabic part a
    fixed Arabic line is sent: no English research text."""
    head = f"🔔 <b>محتاج قرارك</b> ({html.escape(r.get('id') or '?')})"
    ar = _arabic_part(r.get('note') or '')
    if ar:
        need, _, rec = ar.partition(REC_WORD)
        out = head + chr(10) + 'المطلوب: ' + html.escape(need.strip()[:300])
        if rec.strip():
            out += chr(10) + REC_WORD + ' ' + html.escape(rec.strip()[:300])
        return out
    return head + ' - اسأل Claude عن التفاصيل والتوصية.'


def maybe_send(send, path=None, today=None, now=None):
    """send(text) -> a truthy message id on success, None/False on failure. Returns the number sent. Marks an item (and saves) only after a successful send.
    QA #9: an in-memory sent set backs the state file; a corrupt state file counts as 'already sent' (logged, nothing re-sent). QA #4: a failed item backs off 1 h, 2 h, 4 h ... (max 24 h)."""
    try:
        if not config.NEEDS_AHMED_NOTICE:
            return 0
        now = time.time() if now is None else now
        st, corrupt = _load_state()
        sent = 0
        for r in pending_items(path, today):
            if sent >= MAX_PER_RUN:
                break
            key = r.get('id') or ''
            h = hashlib.sha1((r.get('note') or '').encode('utf-8')).hexdigest()[:12]
            if not key or st.get(key) == h or (key, h) in _SENT:
                continue
            if corrupt:
                log.warning('needs-notice state file unreadable: %s is treated as already sent', key)
                _SENT.add((key, h))
                continue
            fails, not_before = _FAIL.get((key, h), (0, 0))
            if now < not_before:
                continue
            if not send(message(r)):                    # telegram.send returns a message id, or None on a failure: retried later with a growing wait
                _FAIL[(key, h)] = (fails + 1, now + min(BACKOFF_BASE_S * 2 ** fails, BACKOFF_MAX_S))
                continue
            _FAIL.pop((key, h), None)
            _SENT.add((key, h))
            st[key] = h
            sent += 1
            if not _save(st):                           # the state could not be saved: stop; _SENT keeps this process from re-sending it
                break
        return sent
    except Exception as e:  # noqa: BLE001
        log.warning('needs-notice failed (%s)', e.__class__.__name__)
        return 0


def maybe_send_async(send, path=None, today=None):
    """QA #4: the same as maybe_send, in a daemon thread (a slow or failing Telegram can no longer stall the hourly cycle before the entries). One run at a time."""
    t = _THREAD['t']
    if t is not None and t.is_alive():
        return False
    _THREAD['t'] = threading.Thread(target=maybe_send, args=(send, path, today), daemon=True, name='needs-notice')
    _THREAD['t'].start()
    return True
