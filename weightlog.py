"""Spot request-weight observability (read-only). For every SPOT REST response binance._get sees, this records the X-MBX-USED-WEIGHT-1M the exchange reports and our own
(estimated) contribution, summarised PER MINUTE into DATA_DIR/spot_weight.jsonl (bounded to the last ~48 h). Purpose: tell our own traffic apart from the other tenants of the shared
egress IP (used_max - ours_est) before any rate-limit fix is designed. Never raises, never blocks the request path (one leaf lock, a few dict updates; the file is written only when a
minute rolls over), no network, no order code. SPOT_WEIGHT_LOG=false switches it off."""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

import config

log = logging.getLogger('weightlog')

KEEP_MINUTES = 48 * 60
_LOCK = threading.Lock()                  # leaf lock
_CUR = {}                                 # the minute being collected: {'m', 'used_max', 'n', 'ours', 'c418', 'c429'}
_BAD = {'errors': 0}

# Binance spot request weights (documented): klines 2, exchangeInfo 20, ticker/24hr without symbol 80 (with symbol 2), ticker/price without symbol 4 (with symbol 2).
_WEIGHTS = {'/api/v3/klines': 2, '/api/v3/exchangeInfo': 20}


def path():
    return os.path.join(config.DATA_DIR, 'spot_weight.jsonl')


def est_weight(path_, params=None):
    """Our own estimated weight of one spot request (documented weights; unknown paths count 1)."""
    p = str(path_)
    has_symbol = bool(params and (params.get('symbol') or params.get('symbols')))
    if p == '/api/v3/ticker/24hr':
        return 2 if has_symbol else 80
    if p == '/api/v3/ticker/price':
        return 2 if has_symbol else 4
    return _WEIGHTS.get(p, 1)


def _minute(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M')


def observe(group, path_, params, status, headers, now=None):
    """Called by binance._get for every spot response. Never raises."""
    try:
        if not getattr(config, 'SPOT_WEIGHT_LOG', True) or group != 'spot':
            return
        now = time.time() if now is None else now
        m = _minute(now)
        used = None
        try:
            v = headers.get('X-MBX-USED-WEIGHT-1M') if headers else None
            used = int(v) if v is not None else None
        except Exception:  # noqa: BLE001  (a malformed header or a non-mapping must not lose the request count)
            used = None
        flush = None
        with _LOCK:
            if _CUR and _CUR['m'] != m:
                flush = dict(_CUR)
                _CUR.clear()
            if not _CUR:
                _CUR.update(m=m, used_max=0, n=0, ours=0, c418=0, c429=0)
            _CUR['n'] += 1
            _CUR['ours'] += est_weight(path_, params)
            if used is not None:
                _CUR['used_max'] = max(_CUR['used_max'], used)
            if status == 418:
                _CUR['c418'] += 1
            elif status == 429:
                _CUR['c429'] += 1
        if flush:
            _append(flush)
    except Exception:  # noqa: BLE001
        _BAD['errors'] += 1


def _append(row):
    try:
        p = path()
        os.makedirs(os.path.dirname(p) or '.', exist_ok=True)
        with open(p, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, separators=(',', ':')) + '\n')
        if os.path.getsize(p) > KEEP_MINUTES * 80:                  # prune (about 1.5x the window at most): keep the newest KEEP_MINUTES lines
            with open(p, encoding='utf-8') as f:
                lines = f.readlines()[-KEEP_MINUTES:]
            tmp = p + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        _BAD['errors'] += 1


def flush_current():
    """Writes the minute in progress (for /weight and shutdown)."""
    try:
        with _LOCK:
            cur = dict(_CUR)
            _CUR.clear()
        if cur:
            _append(cur)
    except Exception:  # noqa: BLE001
        _BAD['errors'] += 1


def load(hours=48):
    rows = []
    try:
        with open(path(), encoding='utf-8') as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
    except OSError:
        return []
    cutoff = _minute(time.time() - hours * 3600)
    return [r for r in rows if r.get('m', '') >= cutoff]


def summary_text(rows, top=5):
    """The /weight message (Arabic, exact text tested). Read-only."""
    if not rows:
        return '📊 <b>وزن طلبات السبوت</b>\nلسه مفيش بيانات (التسجيل بيبدأ مع أول طلب).'
    peak = max(rows, key=lambda r: r['used_max'])
    n418 = sum(r.get('c418', 0) for r in rows)
    n429 = sum(r.get('c429', 0) for r in rows)
    others = [(r['used_max'] - r['ours'], r) for r in rows if r['used_max']]
    lines = ['📊 <b>وزن طلبات السبوت</b> (آخر 48 ساعة، الحد 6000 في الدقيقة)',
             f"دقايق فيها طلبات: {len(rows)} | طلبات 418: {n418} | طلبات 429: {n429}",
             f"أعلى وزن مستخدم (1m): {peak['used_max']} الساعة {peak['m']} UTC (إحنا حوالي {peak['ours']})",
             'أعلى دقايق (الوزن المستخدم | تقديرنا | الباقي من غيرنا):']
    for r in sorted(rows, key=lambda r: -r['used_max'])[:top]:
        lines.append(f"• {r['m']} | {r['used_max']} | {r['ours']} | {max(0, r['used_max'] - r['ours'])}")
    if others:
        worst = max(others, key=lambda x: x[0])
        lines.append(f"أعلى وزن من غيرنا: {max(0, worst[0])} الساعة {worst[1]['m']} UTC")
    return '\n'.join(lines)


PROFILE_MINUTES = tuple(range(10))       # A26: the minutes of the hour the fetch-time decision is about (:00-:09)


def minute_profile(rows, minutes=PROFILE_MINUTES):
    """A26 (read-only): per minute of the hour, over the rows given: {minute: {'n': minutes with a weight sample, 'med': median of the others' weight (used_max - ours, >= 0),
    'max': the highest, 'bans': 418 + 429 answers}}. 'med'/'max' are None without a sample. The median of an even count is the lower middle value."""
    out = {}
    for mm in minutes:
        sel = [r for r in rows if r.get('m', '')[-2:] == f'{mm:02d}']
        oth = sorted(max(0, r['used_max'] - r.get('ours', 0)) for r in sel if r.get('used_max'))
        out[mm] = dict(n=len(oth), med=oth[(len(oth) - 1) // 2] if oth else None, max=oth[-1] if oth else None,
                       bans=sum(r.get('c418', 0) + r.get('c429', 0) for r in sel))
    return out


def profile_text(rows):
    """The /weight minute table (Arabic, exact text tested): which minutes of the hour the other tenants of the IP are busy in."""
    lines = ['⏱ دقايق الساعة (آخر 48 ساعة): الدقيقة | عينات | وزن غيرنا (الوسيط / الأعلى) | 418+429']
    for mm, p in minute_profile(rows).items():
        w = '-' if p['n'] == 0 else f"{p['med']} / {p['max']}"
        lines.append(f"• :{mm:02d} | {p['n']} | {w} | {p['bans']}")
    return '\n'.join(lines)


# ---------------------------------------------------------------- A33: the fetch-time decision read-out (read-only; the rule is fixed here BEFORE the data is read)
SPOT_LIMIT_1M = 6000                    # Binance spot request weight per minute per IP
DECISION_EARLY = (0, 1)                 # a fetch starting at ~:00:15 runs in these minutes
DECISION_LATE = (7, 8)                  # a fetch starting at ~:07 runs in these minutes
DECISION_P95_MAX = SPOT_LIMIT_1M // 2   # a window whose p95 used weight is above half the limit leaves too little room for our own fetch
DECISION_MIN_SAMPLES = 24               # per window (2 minutes x 12 hours with the probe on) before any recommendation


def _p95(vals):
    """Nearest-rank 95th percentile of a sorted list (None when empty)."""
    if not vals:
        return None
    return vals[max(0, -(-95 * len(vals) // 100) - 1)]


def decision_profile(rows, minutes=PROFILE_MINUTES):
    """Per minute of the hour: {'n', 'med', 'p95', 'bans'} of the USED weight (X-MBX-USED-WEIGHT-1M, everyone on the IP incl. us). Read-only."""
    out = {}
    for mm in minutes:
        sel = [r for r in rows if r.get('m', '')[-2:] == f'{mm:02d}']
        used = sorted(int(r['used_max']) for r in sel if r.get('used_max'))
        out[mm] = dict(n=len(used), med=used[(len(used) - 1) // 2] if used else None, p95=_p95(used),
                       bans=sum(r.get('c418', 0) + r.get('c429', 0) for r in sel))
    return out


def _window(rows, mins):
    sel = [r for r in rows if r.get('m', '')[-2:] in {f'{m:02d}' for m in mins}]
    used = sorted(int(r['used_max']) for r in sel if r.get('used_max'))
    return dict(n=len(used), p95=_p95(used), bans=sum(r.get('c418', 0) + r.get('c429', 0) for r in sel))


def decision(rows):
    """The pre-registered rule: ('early' | 'late' | 'wait', early window, late window). Early (~:00:15) is the default (fresher signals);
    late (~:07) only when the early minutes show bans the late ones do not, or a p95 used weight above half the limit the late ones stay under."""
    e, l = _window(rows, DECISION_EARLY), _window(rows, DECISION_LATE)
    if e['n'] < DECISION_MIN_SAMPLES or l['n'] < DECISION_MIN_SAMPLES:
        return 'wait', e, l
    if e['bans'] > 0 and l['bans'] == 0:
        return 'late', e, l
    if e['p95'] > DECISION_P95_MAX and l['p95'] <= DECISION_P95_MAX:
        return 'late', e, l
    return 'early', e, l


def decision_text(rows):
    """The /weight decision block (Arabic, exact text tested)."""
    since = min((r.get('m', '') for r in rows), default='') or '؟'
    lines = [f'🕐 قرار وقت الجلب - الوزن المستخدم على الـ IP (كله، إحنا وغيرنا) من {since} UTC: الدقيقة | عينات | الوسيط | p95 | 418+429']
    for mm, p in decision_profile(rows).items():
        w = '- | -' if p['n'] == 0 else f"{p['med']} | {p['p95']}"
        lines.append(f"• :{mm:02d} | {p['n']} | {w} | {p['bans']}")
    verdict, e, l = decision(rows)
    lines.append(f"بدري (:00-:01): عينات {e['n']} | p95 {e['p95'] if e['p95'] is not None else '-'} | حظر {e['bans']} ; "
                 f"متأخر (:07-:08): عينات {l['n']} | p95 {l['p95'] if l['p95'] is not None else '-'} | حظر {l['bans']}")
    lines.append({'early': '➡️ القاعدة بتقول: بدري (:00:15)',
                  'late': '➡️ القاعدة بتقول: متأخر (:07)',
                  'wait': f'⏳ عينات أقل من {DECISION_MIN_SAMPLES} في نافذة - لسه بدري على القرار'}[verdict])
    return '\n'.join(lines)
