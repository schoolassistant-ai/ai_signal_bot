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
from datetime import date, datetime, timedelta, timezone

import config

log = logging.getLogger(__name__)
QUEUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'research', 'lab', 'brain_queue.csv')
MAX_PER_RUN = 3           # a first run with many old items must not flood the chat


def _state_path():
    return os.path.join(config.DATA_DIR, 'needs_notice.json')


def _load():
    try:
        with open(_state_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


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


def maybe_send(send, path=None, today=None):
    """send(text) -> a truthy message id on success, None/False on failure. Returns the number sent. Marks an item (and saves) only after a successful send."""
    try:
        if not config.NEEDS_AHMED_NOTICE:
            return 0
        st = _load()
        sent = 0
        for r in pending_items(path, today):
            if sent >= MAX_PER_RUN:
                break
            key = r.get('id') or ''
            h = hashlib.sha1((r.get('note') or '').encode('utf-8')).hexdigest()[:12]
            if not key or st.get(key) == h:
                continue
            if not send(message(r)):                    # telegram.send returns a message id, or None on a failure: retried next hour
                continue
            st[key] = h
            sent += 1
            if not _save(st):                           # the state could not be saved: stop, so the next run cannot re-send a flood
                break
        return sent
    except Exception as e:  # noqa: BLE001
        log.warning('needs-notice failed (%s)', e.__class__.__name__)
        return 0
