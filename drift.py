"""A37 drift detector, performance part (READ-ONLY, DRIFT_ENABLED, default OFF). docs/DESIGN_DRIFT_DETECTOR.md.

Per book (the live account, the champion in shadow, every challenger in shadow) it compares the closed trades with what the model was expected to do
and REPORTS. It never changes a model, a threshold, a size, an SL or a mode, never promotes/demotes/suspends, never sends an order, and makes NO network
call (the live trades are copied under trades.LOCK with a bounded wait; the shadow books are read from their files on disk).
Ahmed's decisions (2026-12-07): warnings are QUIET, a confirmed decay is LOUD, there is NO automatic action (the rolling-100 guard stays the only automatic
pause); an alert recommends, Ahmed decides.

Checks (thresholds fixed in the design note, never tuned on live data):
  D1  mean-R shortfall: z = (mean - ref) / SE over the last N (30 / 60 / 100) closed trades. WARN z < -2.0 at N >= 30; ALERT z < -2.5 at N >= 60.
  D2  CUSUM (one-sided, downward) on R_i: S = max(0, S + (ref - R_i) - k), k = 0.5 sd, ALERT when S > h = 5 sd (sd = the book's own R SD, >= 30 trades).
  D4  trade rate: trades in the last 30 days vs wf.trades_per_month: WARN outside [0.4x, 2.5x] (only when the book has a WF reference).
ref = wf.summary.mean_R of the book's registry entry when it has one, else 0 ("the model loses money"); the report always says which.
Feature part (A39): drift_features.py - PSI of the live feature distribution vs the model's training reference (feature_ref.json) or a frozen self reference.
D3 (live vs shadow on the same signals) follows in the next step of the design note.
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import config
import drift_features
import telegram
import trades

log = logging.getLogger('drift')

LOCK_WAIT_S = 5.0
WINDOWS = (30, 60, 100)
D1_WARN_Z, D1_ALERT_Z, D1_ALERT_MIN_N = -2.0, -2.5, 60
MIN_N = 30
CUSUM_K_SD, CUSUM_H_SD = 0.5, 5.0
RATE_LO, RATE_HI = 0.4, 2.5
LIVE = 'live'
OK, WARN, ALERT, THIN = 'OK', 'WARN', 'ALERT', 'NOT_ENOUGH'
_RUN_LOCK = threading.Lock()
LAST = {}                                                        # the last result (rebound, never mutated) - read by the dashboard export

OFF_TEXT = '📉 كاشف التراجع مقفول (DRIFT_ENABLED=false).'
BUSY_TEXT = '📉 فيه فحص تراجع شغال دلوقتي - استنى النتيجة.'
ICON = {OK: '✅', WARN: '⚠️', ALERT: '🚨', THIN: '⏳'}
BOOK_AR = {LIVE: 'الحساب الحقيقي', 'champion': 'الموديل الحالي (ظل)'}


# ------------------------------------------------------------------ pure statistics

def _mean_se(rs):
    n = len(rs)
    if n < 2:
        return None, None
    m = sum(rs) / n
    var = sum((r - m) ** 2 for r in rs) / (n - 1)
    return m, math.sqrt(var / n)


def _sd(rs):
    m, se = _mean_se(rs)
    return None if se is None else se * math.sqrt(len(rs))


def cusum(rs, ref, sd):
    """Downward one-sided CUSUM; returns (max S reached, the trade index of the first alarm or None)."""
    if not sd or sd <= 0:
        return 0.0, None
    k, h = CUSUM_K_SD * sd, CUSUM_H_SD * sd
    s, top, first = 0.0, 0.0, None
    for i, r in enumerate(rs):
        s = max(0.0, s + (ref - r) - k)
        top = max(top, s)
        if first is None and s > h:
            first = i
    return top, first


def evaluate(rs, ref, ref_src, trades_30d=None, ref_tpm=None):
    """rs: the book's closed-trade R, oldest first. Returns the book's verdict dict (pure)."""
    out = dict(n=len(rs), ref=ref, ref_src=ref_src, windows=[], cusum=None, cusum_h=None, rate=None, verdict=THIN, reasons=[])
    if len(rs) < MIN_N:
        return out
    verdict = OK
    for w in WINDOWS:
        if len(rs) < w:
            break
        m, se = _mean_se(rs[-w:])
        z = (m - ref) / se if se else None
        if z is None and m < ref:
            z = float('-inf')                                    # review 2: identical losing trades (SE 0) are the clearest shortfall, not 'no data'
        out['windows'].append(dict(n=w, mean=m, se=se, z=z))
        if z is not None and z < D1_ALERT_Z and w >= D1_ALERT_MIN_N:
            verdict = ALERT
            out['reasons'].append(f'D1 z={z:.2f} n={w}')
        elif z is not None and z < D1_WARN_Z and verdict == OK:
            verdict = WARN
            out['reasons'].append(f'D1 z={z:.2f} n={w}')
    sd = _sd(rs)
    top, first = cusum(rs, ref, sd)
    out['cusum'], out['cusum_h'] = top, (CUSUM_H_SD * sd if sd else None)
    if first is not None:
        verdict = ALERT
        out['reasons'].append(f'D2 CUSUM {top:.1f} > {CUSUM_H_SD * sd:.1f}')
    if trades_30d is not None and ref_tpm:
        ratio = trades_30d / ref_tpm
        out['rate'] = ratio
        if not (RATE_LO <= ratio <= RATE_HI):
            if verdict == OK:
                verdict = WARN
            out['reasons'].append(f'D4 rate x{ratio:.2f}')
    out['verdict'] = verdict
    return out


# ------------------------------------------------------------------ inputs (no network)

def _iso(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '')).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _finite(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def live_rs(st):
    """The live closed trades' R (oldest first) and their close times, copied under trades.LOCK (bounded wait, then without it)."""
    got = trades.LOCK.acquire(timeout=LOCK_WAIT_S)
    try:
        rows = [(s.get('live_closed_at'), s.get('live_realized_R')) for s in list(st.get('open') or []) + list(st.get('closed') or [])
                if s.get('live_status') == 'closed' and s.get('live_realized_R') is not None]
    finally:
        if got:
            trades.LOCK.release()
    rows = [(t, r) for t, r in ((_iso(a), _finite(b)) for a, b in rows) if t is not None and r is not None]   # review 1/2: bad or NaN R values are skipped
    rows.sort(key=lambda x: x[0])
    return [r for _, r in rows], [t for t, _ in rows]


def _wf_ref(entry, allow_cfg=False):
    s = ((entry or {}).get('wf') or {}).get('summary') or {}
    try:
        return float(s['mean_R']), 'wf', (float(s['trades_per_month']) if s.get('trades_per_month') else None)
    except (KeyError, TypeError, ValueError):
        if allow_cfg and config.DRIFT_REF_MEAN_R is not None and math.isfinite(config.DRIFT_REF_MEAN_R):                  # A53: the configured research reference
            tpm = config.DRIFT_REF_TPM
            return float(config.DRIFT_REF_MEAN_R), 'cfg', (float(tpm) if tpm and math.isfinite(tpm) and tpm > 0 else None)
        return 0.0, 'zero', None


def shadow_books():
    """[(book id, rs, times, registry entry)] from the shadow runner's files (read-only). [] when shadow is off or unreadable."""
    if not config.SHADOW_ENABLED:
        return []
    out = []
    try:
        import shadow
        runner = shadow._RUNNER                                  # review 4: never BUILD the runner here (building it may rewrite a corrupt registry file)
        if runner is None:
            return []
        ents = {e['id']: e for e in runner.registry.entries()}
        ids = ['champion'] + [e['id'] for e in runner.registry.challengers()]
        for b in ids:
            try:
                with open(os.path.join(runner.root, b, 'state.json'), encoding='utf-8') as f:
                    st = json.load(f)
            except (OSError, ValueError):
                continue
            closed = [c for c in st.get('closed') or [] if _finite(c.get('net_R')) is not None]
            times = [_iso(c.get('closed_at') or c.get('entry_time')) for c in closed]
            champ = next((e for e in ents.values() if e.get('status') == 'champion'), None)
            out.append((b, [_finite(c['net_R']) for c in closed], times, champ if b == 'champion' else ents.get(b)))
    except Exception as e:  # noqa: BLE001
        log.warning('drift: shadow books unavailable (%s)', e.__class__.__name__)
    return out


def _live_entry():
    """The registry entry of the model that trades live (the promoted one, else the champion), for its WF reference. None when unknown."""
    if not config.SHADOW_ENABLED:
        return None
    try:
        import promotion
        import shadow
        rid = promotion.load_pointer()[0].get('active')
        if shadow._RUNNER is None:                               # review 4: only an existing runner's registry, never a new one
            return None
        reg = shadow._RUNNER.registry
        return reg.get(rid) if rid else reg.champion()
    except Exception:  # noqa: BLE001
        return None


def _count_30d(times, now):
    cut = now - timedelta(days=30)
    return sum(1 for t in times if t is not None and t >= cut)


# ------------------------------------------------------------------ one run

def run(st, now=None):
    """All books. Never raises; returns {'at', 'books': [...], 'error'}."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    rep = {'at': now.isoformat(timespec='seconds'), 'books': [], 'error': None}
    try:
        rs, times = live_rs(st)
        ref, src, tpm = _wf_ref(_live_entry(), allow_cfg=True)          # the configured research reference is for the live book and the champion's book only
        rep['books'].append(dict(book=LIVE, **evaluate(rs, ref, src, _count_30d(times, now) if tpm else None, tpm)))
        for b, brs, btimes, entry in shadow_books():
            ref, src, tpm = _wf_ref(entry, allow_cfg=(b == 'champion'))
            rep['books'].append(dict(book=b, **evaluate(brs, ref, src, _count_30d(btimes, now) if tpm else None, tpm)))
    except Exception as e:  # noqa: BLE001
        rep['error'] = e.__class__.__name__
        log.warning('drift run failed (%s)', e.__class__.__name__)
    rep['features'] = drift_features.evaluate(now)                  # A39: never raises
    global LAST
    fe = rep['features']
    LAST = {'at': rep['at'], 'error': rep['error'],
            'books': [{k: b[k] for k in ('book', 'n', 'verdict', 'ref_src')} | {'z': (_finite(b['windows'][-1]['z']) if b['windows'] else None)} for b in rep['books']],
            'features': {'verdict': fe['verdict'], 'ref_src': fe['ref_src'], 'top_psi': [[n, _finite(p)] for n, p in fe['top_psi']]}}
    return rep


def _book_name(b):
    return BOOK_AR.get(b, b)


def report_text(rep, daily=False):
    """The /drift and daily message (Arabic; exact text tested). It recommends, it never acts."""
    head = '📉 <b>فحص التراجع اليومي</b>' if daily else '📉 <b>فحص التراجع</b>'
    lines = [head + f" ({rep['at']} UTC)"]
    if rep.get('error'):
        lines.append(f"❌ الفحص ما كملش ({rep['error']}).")
    for b in rep['books']:
        name = _book_name(b['book'])
        ref = f"{b['ref']:+.2f}R ({'من الاختبار' if b['ref_src'] == 'wf' else ('من بحث F0x (مرجع مُعدّ)' if b['ref_src'] == 'cfg' else 'صفر - مفيش مرجع')})"
        if b['ref_src'] == 'cfg' and config.DRIFT_REF_STRESSED_R is not None and math.isfinite(config.DRIFT_REF_STRESSED_R):
            ref += f" | مجهد {config.DRIFT_REF_STRESSED_R:+.2f}R"
        if b['verdict'] == THIN:
            lines.append(f"{ICON[THIN]} {name}: {b['n']} صفقة بس - محتاج {MIN_N} على الأقل.")
            continue
        w = b['windows'][-1]
        z = 'n/a' if w['z'] is None else ('-∞' if w['z'] == float('-inf') else f"{w['z']:+.2f}")
        lines.append(f"{ICON[b['verdict']]} {name}: آخر {w['n']} صفقة متوسط {w['mean']:+.3f}R (المرجع {ref}) z={z}"
                     + (f" | {'، '.join(b['reasons'])}" if b['reasons'] else ''))
    fe = rep.get('features')
    if fe:
        lines.extend(_feature_lines(fe))
    if any(b['verdict'] == ALERT for b in rep['books']) or (fe and fe['verdict'] == ALERT):
        lines.append('🚨 تراجع مؤكد: راجع الموديل ده (/shadow، /stats). اقتراح بس - مفيش أي حاجة اتغيرت، والقرار ليك (MANUAL أو /rollback_model لو لازم).')
    lines.append('قراءة بس - مفيش أي تغيير في الموديل أو الحجم أو الـ SL أو الوضع.')
    return '\n'.join(lines)


FEAT_REF_AR = {'package': 'من بيانات التدريب', 'self': 'أول 30 يوم حي'}


def _feature_lines(fe):
    """A39: the input-distribution lines of the report (Arabic; exact text tested)."""
    out = []
    reason = fe.get('reason') or ''
    DF = drift_features
    if reason == 'error':
        out.append('❌ توزيع المدخلات: الفحص ما كملش (خطأ في الحساب - شوف اللوج).')
    elif reason.startswith('building'):
        out.append(f"{ICON[THIN]} توزيع المدخلات: مفيش مرجع من التدريب - بنبني مرجع من البيانات الحية (يوم {reason.split(':', 1)[1]}).")
    elif fe['ref_src'] is None:
        out.append(f"{ICON[THIN]} توزيع المدخلات: لسه مفيش بيانات.")
    elif reason == 'few_rows' or (fe['verdict'] == THIN):
        out.append(f"{ICON[THIN]} توزيع المدخلات: صفوف قليلة لسه (محتاج {DF.MIN_ROWS} في آخر {DF.PSI_DAYS} أيام كاملة).")
    else:
        top = '، '.join(f"{n} {p:.2f}" for n, p in fe['top_psi']) or '-'
        out.append(f"{ICON[fe['verdict']]} توزيع المدخلات (المرجع {FEAT_REF_AR.get(fe['ref_src'], fe['ref_src'])}): أعلى PSI آخر {DF.PSI_DAYS} أيام كاملة: {top}")
        if reason == 'psi':
            out.append(f"{'🚨' if fe['verdict'] == ALERT else '⚠️'} تغيّر كبير (PSI > {DF.PSI_LARGE}) في {len(fe['large_top'])} من أهم المدخلات "
                       f"{DF.PSI_ALERT_DAYS} أيام ورا بعض: {'، '.join(fe['large_top'])}"
                       + ('' if DF.PSI_LOUD else ' (القاعدة لسه مش متعايرة - للمتابعة بس)'))
        elif fe['large_top']:
            out.append(f"⚠️ تغيّر كبير امبارح في: {'، '.join(fe['large_top'])} (التنبيه لو استمر {DF.PSI_ALERT_DAYS} أيام في {DF.PSI_ALERT_FEATURES} مدخلات)")
    if fe['nan_bad']:
        out.append(f"🚨 قيم ناقصة (NaN) امبارح أكتر من المرجع بـ {DF.NAN_ALERT * 100:.0f} نقط: " + '، '.join(f"{n} +{v * 100:.1f}%" for n, v in fe['nan_bad'][:5])
                   + ' - غالبا مشكلة في مصدر البيانات.')
    return out


def _state_path():
    return os.path.join(config.DATA_DIR, 'drift_state.json')


def _load_state():
    try:
        with open(_state_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(d):
    try:
        p = _state_path()
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        os.replace(tmp, p)
    except OSError as e:
        log.warning('drift state not written (%s)', e.__class__.__name__)


def _send(rep, daily, prev):
    """LOUD only when a book NEWLY reaches ALERT (a confirmed decay); everything else (OK, WARN, a still-running alert) is quiet."""
    text = report_text(rep, daily)
    new_alert = any(b['verdict'] == ALERT and prev.get(b['book']) != ALERT for b in rep['books'])
    fe = rep.get('features')
    new_alert = new_alert or bool(fe and fe['verdict'] == ALERT and prev.get('features') != ALERT)
    if new_alert:
        return telegram.send_long(text)
    with telegram.quiet():
        return telegram.send_long(text)


def run_and_send(st, daily=False, now=None, day=None):
    """Single flight; returns the report or None when another run is in progress. Never raises."""
    if not _RUN_LOCK.acquire(blocking=False):
        return None
    try:
        state = _load_state()
        if daily and day and state.get('day') == day:
            return None                                              # review 3: a second daily thread that woke later finds the day already done
        prev = state.get('verdicts') or {}
        rep = run(st, now=now)
        rep['sent'] = False
        try:
            rep['sent'] = bool(_send(rep, daily, prev))
        except Exception as e:  # noqa: BLE001
            log.warning('drift report not sent (%s)', e.__class__.__name__)
        if rep['sent']:
            if not rep['error']:
                state['verdicts'] = {b['book']: b['verdict'] for b in rep['books']}
            if rep.get('features') and rep['features'].get('reason') != 'error':
                state.setdefault('verdicts', {})['features'] = rep['features']['verdict']     # A39 review: saved even when the books part errored
            if daily:
                state['day'] = day or rep['at'][:10]                 # review 1: marked after a successful SEND (an errored run is reported once a day, not hourly)
            _save_state(state)
        return rep
    finally:
        _RUN_LOCK.release()


def command(st):
    """/drift: answers at once, computes in the background."""
    if not config.DRIFT_ENABLED:
        telegram.send_long(OFF_TEXT)
        return None
    if _RUN_LOCK.locked():
        telegram.send_long(BUSY_TEXT)
        return None
    th = threading.Thread(target=run_and_send, args=(st,), daemon=True, name='drift')
    th.start()
    return th


def maybe_daily(st, now=None, start_thread=True):
    """Called every hourly cycle: once per UTC day, at/after DRIFT_DAILY_HOUR_UTC, waits until minute DRIFT_DAILY_MINUTE and sends the summary. The day
    is marked in DATA_DIR/drift_state.json only after a successful run AND send (otherwise retried next hour). Never raises."""
    try:
        if not config.DRIFT_ENABLED:
            return None
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        if now.hour < int(config.DRIFT_DAILY_HOUR_UTC):
            return None
        day = now.date().isoformat()
        if _load_state().get('day') == day or _RUN_LOCK.locked():
            return None

        def _job(wait=0.0):
            if wait > 0:
                time.sleep(wait)
            run_and_send(st, daily=True, day=day)

        if not start_thread:
            _job()
            return None
        wait = max(0.0, int(config.DRIFT_DAILY_MINUTE) * 60 - (now.minute * 60 + now.second))
        th = threading.Thread(target=_job, args=(wait,), daemon=True, name='drift-daily')
        th.start()
        return th
    except Exception as e:  # noqa: BLE001
        log.warning('drift daily skipped (%s)', e.__class__.__name__)
        return None
