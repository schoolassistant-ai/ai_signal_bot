"""A85 (flag PEAK_DD_ALERT, default off): alert-only peak-drawdown watch on the live equity (death conditions, level 2).

The equity is the equity stop's own measure (execution._stop_equity). The peak is the highest equity seen since the last baseline snapshot (/reset_baseline or the first switch to
CONFIRM/AUTO); it is kept in DATA_DIR/peak_equity.json (atomic write, NOT in state.json) so a restart keeps it. A wallet transfer moves the baseline, so it moves the peak by the same amount
(a withdrawal must not look like a drawdown). Alert at -10 % from the peak, then once more for each new 2 % lower step; it re-arms when the drawdown is back under 8 %.
Nothing here pauses, closes or changes a mode, and the equity stop and its baseline are not touched. If the file is missing (first run) the peak starts at max(equity now, baseline)."""
import json
import logging
import math
import os
import threading
import time

import config

log = logging.getLogger('peakdd')
_LOCK = threading.Lock()          # one read-modify-write of the file at a time (tick on the cycle thread, reset / adjust on command and maintenance threads); never held across a Telegram send
FIRST_PCT = 10.0
STEP_PCT = 2.0
REARM_BELOW_PCT = 8.0


def _path():
    return os.path.join(config.DATA_DIR, 'peak_equity.json')


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    tmp = _path() + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _path())


def reset(equity):
    """A new baseline was snapshotted: the peak restarts at that equity. Never raises."""
    try:
        with _LOCK:
            _save({'peak': float(equity), 'alerted': 0.0, 'since': time.time()})
    except Exception as e:  # noqa: BLE001
        log.warning('peak equity not reset (%s)', e.__class__.__name__)


def adjust(delta):
    """A wallet transfer moved the baseline by `delta`: move the peak with it. Never raises."""
    try:
        with _LOCK:
            d = _load()
            if isinstance(d.get('peak'), (int, float)):
                d['peak'] = float(d['peak']) + float(delta)
                _save(d)
    except Exception as e:  # noqa: BLE001
        log.warning('peak equity not adjusted (%s)', e.__class__.__name__)


def level_of(dd_pct):
    """0.0 under the first level, else the highest alert level reached: 10, 12, 14, ..."""
    if dd_pct < FIRST_PCT:
        return 0.0
    return FIRST_PCT + STEP_PCT * math.floor((dd_pct - FIRST_PCT) / STEP_PCT)


def alert_text(peak, equity, dd, level, floor=None):
    stop = '' if floor is None else f'\nحد التوقف (equity stop) عند {floor:.2f}$ - الحد ده نفسه متغيرش.'
    return (f'🚨 <b>بص دلوقتي: الرأس مال نزل {dd:.1f}% من القمة</b> (مستوى {level:.0f}%)\n'
            f'القمة {peak:.2f}$ | الحالي {equity:.2f}$' + stop + '\nتنبيه فقط (PEAK_DD_ALERT): مفيش إيقاف ولا تغيير وضع. القرار ليك.')


def tick(equity, baseline, send):
    """One hourly reading. `send(text)` must return None when the message was NOT delivered (telegram.send does): the level counts as alerted only after a delivered send.
    Returns the alert text it tried to send (or None). Never raises."""
    try:
        if equity is None or not equity > 0:
            return None
        equity = float(equity)
        with _LOCK:
            d = _load()
        peak = d.get('peak')
        if not isinstance(peak, (int, float)) or peak <= 0:
            peak = max(equity, float(baseline or 0.0))
        peak = max(float(peak), equity)
        dd = (peak - equity) / peak * 100.0
        alerted = float(d.get('alerted') or 0.0)
        if dd < REARM_BELOW_PCT:
            alerted = 0.0
        level = level_of(dd)
        text = None
        if level > alerted:
            floor = (float(baseline) * (1 - config.EQUITY_STOP_PCT / 100.0)) if baseline else None
            text = alert_text(peak, equity, dd, level, floor)
            if send(text) is not None:
                alerted = level
        with _LOCK:
            cur = _load()                    # re-read: a /reset_baseline during the send must win over the values computed before it
            if cur.get('since') != d.get('since') or cur.get('peak') != d.get('peak'):
                if text is not None and alerted:
                    cur['alerted'] = alerted
                    _save(cur)
                return text
            new = dict(d, peak=peak, alerted=alerted)
            if new != d:
                _save(new)
        return text
    except Exception as e:  # noqa: BLE001
        log.warning('peak drawdown check failed (%s)', e.__class__.__name__)
        return None
