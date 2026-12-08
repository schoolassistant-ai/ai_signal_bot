"""A40: the quiet "ready for /promote" notice (PROMOTE_READY_NOTICE, default OFF). Ahmed 2026-12-08: refit policy (a) - a new model goes to shadow and
Ahmed approves a promotion with /promote; this only TELLS him, once, the first day a challenger meets every model gate.

Read-only: it evaluates the same promotion.evaluate() checks /promote shows, never requests or applies a switch, never touches trades or the live model.
"Ready" = every MODEL gate passes: data, coverage, mean_r, drawdown, rate, health, wf, feed, same_window, accounting, version. The momentary gates
(8 timing = not near the hour / no entry in flight, 12 safety_stop) are left out: /promote re-checks all 13 when Ahmed acts.
One quiet message per challenger per readiness episode (a challenger that falls back below a gate and passes again is announced again).
Once a UTC day at/after READY_HOUR_UTC, in a background thread. State: DATA_DIR/promote_ready.json.
"""
import html
import json
import logging
import os
import threading
from datetime import datetime, timezone

import config
import telegram

log = logging.getLogger('promotion')

READY_GATES = ('data', 'coverage', 'mean_r', 'drawdown', 'rate', 'health', 'wf', 'feed', 'same_window', 'accounting', 'version')
READY_HOUR_UTC = 1                  # 01:xx UTC: after the reconciler (00:30) and the drift report (00:40)
_LOCK = threading.Lock()


def is_ready(ev):
    """True when every READY_GATES check exists and passes."""
    if not ev or not ev.get('checks'):
        return False
    by_key = {c['key']: c['ok'] for c in ev['checks']}
    return all(by_key.get(k) is True for k in READY_GATES)


def text(rid, promotion_on):
    """The notice (Arabic; exact text tested)."""
    rid = html.escape(str(rid))
    t = (f"🔔 المرشّح {rid} عدّى كل شروط الموديل للترقية (البيانات، النتائج، الـ drawdown، معدل الإشارات، الاختبار walk-forward). "
         f"شوف الجدول: /promote {rid} - مفيش أي حاجة اتغيرت لوحدها والقرار ليك.")
    if not promotion_on:
        t += ' (الترقية نفسها مقفولة MODEL_PROMOTION=off - لازم تتفتح الأول لو قررت تبدّل.)'
    return t


def step(evals, notified):
    """Pure: evals = {rid: ev or None}; notified = ids already announced. Returns (ids to announce now, new notified list)."""
    now_ready = {rid for rid, ev in evals.items() if is_ready(ev)}
    announce = sorted(now_ready - set(notified))
    keep = sorted(now_ready)                     # a challenger no longer ready (or gone) drops out -> announced again on its next ready episode
    return announce, keep


def _path():
    return os.path.join(config.DATA_DIR, 'promote_ready.json')


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get('notified', []), list):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _save(d):
    try:
        tmp = _path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        os.replace(tmp, _path())
    except OSError as e:
        log.warning('promote notice state not written (%s)', e.__class__.__name__)


def run_once(challenger_ids_fn, eval_fn, day):
    """challenger_ids_fn() -> ids; eval_fn(rid) -> ev or None. Sends the notices, then marks the day (only after the sends were attempted). Never raises."""
    if not _LOCK.acquire(blocking=False):
        return None
    try:
        st = _load()
        if st.get('day') == day:
            return None
        notified = list(st.get('notified', []))
        evals, errored = {}, []
        for rid in challenger_ids_fn():
            try:
                evals[rid] = eval_fn(rid)
            except Exception as e:  # noqa: BLE001
                log.warning('promote notice: %s not evaluated (%s)', rid, e.__class__.__name__)
                errored.append(rid)                                  # review: a failed read is not "fell below a gate"
        announce, keep = step(evals, notified)
        keep = sorted(set(keep) - set(announce) | {r for r in errored if r in notified})
        sent = []
        for rid in announce:
            try:
                with telegram.quiet():
                    if telegram.send_long(text(rid, config.MODEL_PROMOTION)):
                        sent.append(rid)
                        keep = sorted(set(keep) | {rid})
                        _save({'day': st.get('day'), 'notified': keep})     # review: saved right after each send (a crash before the day mark cannot repeat it)
            except Exception as e:  # noqa: BLE001
                log.warning('promote notice not sent (%s)', e.__class__.__name__)
        _save({'day': day, 'notified': keep})                          # an unsent notice is not in keep: retried tomorrow
        return sent
    except Exception as e:  # noqa: BLE001
        log.warning('promote notice failed (%s)', e.__class__.__name__)
        return None
    finally:
        _LOCK.release()


def maybe_daily(challenger_ids_fn, eval_fn, now=None, start_thread=True):
    """Called every hourly cycle; a no-op unless PROMOTE_READY_NOTICE. Never raises."""
    try:
        if not config.PROMOTE_READY_NOTICE:
            return None
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        if now.hour < READY_HOUR_UTC:
            return None
        day = now.date().isoformat()
        if _load().get('day') == day or _LOCK.locked():
            return None
        if not start_thread:
            return run_once(challenger_ids_fn, eval_fn, day)
        th = threading.Thread(target=run_once, args=(challenger_ids_fn, eval_fn, day), daemon=True, name='promote-notice')
        th.start()
        return th
    except Exception as e:  # noqa: BLE001
        log.warning('promote notice skipped (%s)', e.__class__.__name__)
        return None
