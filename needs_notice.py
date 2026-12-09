"""A52: one Telegram message per "needs Ahmed" item of research/lab/brain_queue.csv (needs_ahmed == yes, or status WAITING_AHMED).
Says what decision is needed (title + the note, which Lane B starts with "NEEDS (Ahmed ...)" and a recommendation) - once per item and per note text
(a changed note is a new message). State: DATA_DIR/needs_notice.json {id: sha1(note)[:12]}. Read-only; a no-op unless NEEDS_AHMED_NOTICE. Never raises."""
import csv
import hashlib
import html
import json
import logging
import os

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


def pending_items(path=None):
    out = []
    try:
        with open(path or QUEUE, encoding='utf-8', newline='') as f:
            for r in csv.DictReader(f):
                if (r.get('needs_ahmed') or '').strip().lower() == 'yes' or (r.get('status') or '').strip().upper() == 'WAITING_AHMED':
                    out.append(r)
    except OSError:
        pass
    return out


def message(r):
    note = (r.get('note') or '').strip()
    return (f"🔔 <b>محتاج قرارك</b> ({html.escape(r.get('id') or '?')})\n{html.escape((r.get('title') or '').strip())}\n"
            f"{html.escape(note[:700])}\n(القرار + التوصية في الملاحظة فوق. الردّ بقرارك لـ Claude.)")


def maybe_send(send, path=None):
    """send(text) -> bool-ish. Returns the number sent. Marks an item only after a successful send."""
    try:
        if not config.NEEDS_AHMED_NOTICE:
            return 0
        st = _load()
        sent = 0
        for r in pending_items(path):
            if sent >= MAX_PER_RUN:
                break
            key = r.get('id') or ''
            h = hashlib.sha1((r.get('note') or '').encode('utf-8')).hexdigest()[:12]
            if not key or st.get(key) == h:
                continue
            if send(message(r)) is False:
                continue
            st[key] = h
            sent += 1
        if sent:
            tmp = _state_path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(st, f)
            os.replace(tmp, _state_path())
        return sent
    except Exception as e:  # noqa: BLE001
        log.warning('needs-notice failed (%s)', e.__class__.__name__)
        return 0
