"""A43: the quiet weekly Telegram summary (WEEKLY_SUMMARY, default OFF). Ahmed 2026-12-08: once a week, Sunday, quiet - the week's R and P&L, the
trades, the reconciler and drift findings, the healthchecks state, the brain's status and anything that needs Ahmed.
Read-only: it reads the bot's own facts (bot.py hands them in, copied under trades.LOCK with a bounded wait, no network), reconciler.LAST and drift.LAST
(the last daily runs), ONE healthchecks GET with the READ-ONLY key (only when HC_READONLY_API_KEY is set) and the repo's research/lab/brain_queue.csv.
It never places, moves or cancels an order, never writes the bot's state and never changes a mode or a setting (a test pins its imports).
Once per ISO week, the first cycle on Sunday at/after SEND_HOUR_UTC, in a background thread. State: DATA_DIR/weekly_summary.json ({'week'}).
"""
import html
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone

import config
import telegram

log = logging.getLogger('weekly_summary')

SEND_WEEKDAY = 6                    # Sunday (Monday = 0)
SEND_HOUR_UTC = 18                  # 20:00 Cairo: after the day's trading, before the daily report
STALE_MONITOR_H = 36                # a daily monitor whose last run is older than this is reported as "not running"
MAX_LIST = 5
# A86: the walk-forward reference for ANY 6 months, CURRENT exit plan, c2 on, risk 0.35 % (research/RESULTS_SPOT_DECISIONS.md, run 2026-11-19 15:52 UTC, 'CURRENT 6 months forward',
# 78 weekly starts: final return median +5.4 %, worst -18.6 %; the 15 % equity stop fires in 10.3 % of the starts). Later runs of that file give other numbers; these are the ones Ahmed chose.
REF_MEDIAN_PCT, REF_WORST_PCT, REF_STOP_SHARE_PCT = 5.4, -18.6, 10.3
_LOCK = threading.Lock()


def _f(x, nd=2):
    try:
        return f'{float(x):+.{nd}f}'
    except (TypeError, ValueError):
        return '—'


def _parse(s):
    try:
        return datetime.fromisoformat(str(s).replace('Z', '')).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def week_stats(closed, now):
    """Pure: closed = [{'R', 'usd', 'closed_at', 'exit'}] -> the last 7 days' {'n', 'R', 'usd', 'wins', 'losses', 'best', 'worst'}."""
    cut = now - timedelta(days=7)
    rows = [c for c in closed or [] if c.get('R') is not None and (_parse(c.get('closed_at')) or cut) > cut]
    rs = [float(c['R']) for c in rows]
    usd = [float(c['usd']) for c in rows if c.get('usd') is not None]
    return dict(n=len(rs), R=sum(rs), usd=(sum(usd) if usd else None), wins=sum(1 for r in rs if r > 0), losses=sum(1 for r in rs if r < 0),
                best=(max(rs) if rs else None), worst=(min(rs) if rs else None))


def normal_lines(nm, now):
    """A86 (WEEKLY_NORMAL_LINE): the 'is this normal' lines from nm = {'month_R', 'month_n', 'equity_pct', 'baseline_days'} (any value may be None). Descriptive only: a live month against a 6-month
    reference is a rough comparison, and the text says so. Never raises on missing parts."""
    if not nm:
        return []
    pct, days = nm.get('equity_pct'), nm.get('baseline_days')
    pct_txt = 'مش متاح دلوقتي' if pct is None else f'{_f(pct)}% من نقطة البداية'
    days_txt = 'تاريخ نقطة البداية مش متسجل' if days is None else f'من {int(days)} يوم'
    out = [f"📏 هل ده طبيعي؟ الشهر لحد دلوقتي ({now:%Y-%m}): {_f(nm.get('month_R'))}R في {nm.get('month_n', 0)} صفقة | المحفظة {pct_txt} ({days_txt})",
           f'   مرجع الباك-تست لأي 6 شهور: الوسيط {_f(REF_MEDIAN_PCT, 1)}%، الأسوأ {_f(REF_WORST_PCT, 1)}%، {REF_STOP_SHARE_PCT:.1f}% من البدايات لمست خط التوقف 15% (مقارنة تقريبية)']
    if pct is not None and float(pct) <= REF_WORST_PCT:
        out.append('   ⚠️ المحفظة تحت أسوأ حالة في الباك-تست')
    return out


def _age_h(at, now):
    d = _parse(at)
    return None if d is None else (now - d).total_seconds() / 3600


def text(facts, recon, drift_last, hc, hc_err, brain_rows, brain_err, now):
    """The summary (Arabic; exact text tested). Every input may be missing; a missing part says so, it never breaks the message."""
    f = facts or {}
    w = week_stats(f.get('closed'), now)
    need = []
    lines = [f'🗓 <b>ملخص الأسبوع</b> (آخر 7 أيام لحد {now:%Y-%m-%d %H:%M} UTC)', '']
    blind = False
    if f.get('facts_error'):                                        # review 1: never an "all clear" built on missing facts
        blind = True
        need.append(f"بيانات البوت مش متاحة ({html.escape(str(f['facts_error']))}) - الأرقام تحت ناقصة، شوف /s")
    elif f.get('lock_timeout'):
        need.append('بيانات البوت اتقرت من غير القفل - ممكن تكون متأخرة لحظة')

    # P&L + trades
    usd = '' if w['usd'] is None else f" | {_f(w['usd'])}$"
    lines.append(f"💰 الأسبوع: {_f(w['R'])}R{usd} في {w['n']} صفقة ({w['wins']} كسبانة / {w['losses']} خسرانة)")
    if w['n']:
        lines.append(f"   أحسن صفقة {_f(w['best'])}R، أسوأ صفقة {_f(w['worst'])}R")
    lines.extend(normal_lines(f.get('normal'), now))                    # A86 (only when the bot handed the facts in: WEEKLY_NORMAL_LINE)
    roll, thr = f.get('rolling_R'), f.get('rolling_threshold')
    lines.append(f"📈 متوسط آخر {f.get('rolling_window', '—')} صفقة: {_f(roll, 3)}R (حد الإيقاف {_f(thr, 3)}R)")
    if roll is not None and thr is not None and float(roll) < float(thr) + 0.05:
        need.append('متوسط الصفقات قريب من حد الإيقاف')
    lines.append(f"📂 مفتوح دلوقتي: {f.get('open_n', 0)} | الوضع: {html.escape(str(f.get('mode', '—')))}")
    if f.get('mode') not in (None, 'AUTO'):
        need.append(f"البوت مش على AUTO ({html.escape(str(f.get('mode')))})")
    if f.get('daily_blocked'):
        need.append('حد الخسارة اليومي واقف')
    sl_bad = sorted(set(f.get('sl_missing') or []) | set((recon or {}).get('sl_none') or []))       # review 5: the reconciler's SL_NONE too
    if sl_bad:
        need.append('صفقة مفتوحة من غير SL: ' + ', '.join(html.escape(str(s)) for s in sl_bad[:MAX_LIST]))

    # reconciler
    lines.append('')
    if not recon:
        lines.append('🔎 المطابقة: مفيش تشغيل من آخر restart')
    else:
        age = _age_h(recon.get('at'), now)
        stale = age is None or age > STALE_MONITOR_H
        lines.append(f"🔎 المطابقة (آخر تشغيل {html.escape(str(recon.get('at', '—')))}): crit {recon.get('crit', 0)}، warn {recon.get('warn', 0)}، info {recon.get('info', 0)}"
                     + (' - ⚠️ قديم، المطابقة اليومية مش شغالة' if stale else ''))
        if recon.get('crit'):
            need.append('المطابقة لاقت crit - شوف /reconcile')
        if recon.get('ok') is False:
            need.append('آخر تشغيل للمطابقة فشل - شوف /reconcile')
        if stale:
            need.append('المطابقة اليومية مش شغالة')

    # drift
    if not drift_last:
        lines.append('📉 التراجع: مفيش تشغيل من آخر restart')
    else:
        books = ', '.join(f"{html.escape(str(b.get('book')))}={html.escape(str(b.get('verdict')))}" for b in (drift_last.get('books') or [])[:MAX_LIST]) or '—'
        fe = (drift_last.get('features') or {}).get('verdict', '—')
        age = _age_h(drift_last.get('at'), now)
        lines.append(f"📉 التراجع (آخر تشغيل {html.escape(str(drift_last.get('at', '—')))}): {books}؛ الخصائص: {html.escape(str(fe))}"
                     + (' - ⚠️ قديم' if age is None or age > STALE_MONITOR_H else ''))
        if any(b.get('verdict') == 'ALERT' for b in drift_last.get('books') or []) or fe == 'ALERT':
            need.append('فحص التراجع فيه ALERT - شوف /drift')
        if drift_last.get('error'):
            need.append('آخر تشغيل لفحص التراجع فشل - شوف /drift')

    # healthchecks
    if hc is None:
        lines.append(f"🩺 healthchecks: مش متاح ({html.escape(str(hc_err or '—'))})")
    else:
        down = [c for c in hc if c.get('status') not in ('up', 'new', 'paused')]
        lines.append(f'🩺 healthchecks: {len(hc) - len(down)}/{len(hc)} شغالين'
                     + ('' if not down else ' - واقف: ' + ', '.join(html.escape(str(c.get('name'))) for c in down[:MAX_LIST])))
        if down:
            need.append('فيه check واقف في healthchecks')

    # brain
    if brain_err:
        lines.append(f'🧠 العقل: مش متاح ({html.escape(str(brain_err))})')
    else:
        rows = brain_rows or []
        active = [r for r in rows if str(r.get('status', '')).upper() not in ('DONE', 'CLOSED', 'DROPPED')]
        asks = [r for r in rows if str(r.get('needs_ahmed', '')).lower() == 'yes' and r in active]
        lines.append(f'🧠 العقل: {len(active)} شغلانة مفتوحة، {len(asks)} مستنية قرارك')
        for r in asks[:MAX_LIST]:
            need.append(f"قرار للعقل: {html.escape(str(r.get('id')))} {html.escape(str(r.get('title'))[:80])}")

    lines.append('')
    if need or blind:
        lines.append('👉 <b>محتاج منك:</b>')
        lines.extend(f'• {n}' for n in need)
    else:
        lines.append('✅ مفيش حاجة محتاجاك الأسبوع ده.')
    lines.append('(ملخص للقراءة بس - مفيش أي حاجة اتغيرت.)')
    return '\n'.join(lines)


def _path():
    return os.path.join(config.DATA_DIR, 'weekly_summary.json')


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    try:
        tmp = _path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _path())
    except OSError as e:
        log.warning('weekly summary state not written (%s)', e.__class__.__name__)


def _week(now):
    y, wk, _ = now.isocalendar()
    return f'{y}-W{wk:02d}'


def run_once(facts_fn, now, hc_fn=None, brain_fn=None):
    """Builds and sends the summary once for `now`'s ISO week; the week is marked only after a send that Telegram accepted. Never raises."""
    if not _LOCK.acquire(blocking=False):
        return None
    try:
        week = _week(now)
        if _load().get('week') == week:
            return None
        try:
            facts = facts_fn() or {}
        except Exception as e:  # noqa: BLE001
            log.warning('weekly summary: facts unavailable (%s)', e.__class__.__name__)
            facts = {'facts_error': e.__class__.__name__}
        import drift
        import reconciler
        import status_export
        recon, drift_last = reconciler.last_summary(), dict(drift.LAST) or None      # QA #19: survives a restart, None when older than 26 h
        hc, hc_err = (hc_fn or status_export.read_healthchecks)()
        brain_rows, brain_err = (brain_fn or (lambda: status_export.read_rows(*status_export.FILES['brain'])))()
        msg = text(facts, recon, drift_last, hc, hc_err, brain_rows, brain_err, now)
        with telegram.quiet():
            ok = telegram.send_long(msg)
        if ok:
            _save({'week': week})
        return bool(ok)
    except Exception as e:  # noqa: BLE001
        log.warning('weekly summary failed (%s)', e.__class__.__name__)
        return None
    finally:
        _LOCK.release()


def maybe_weekly(facts_fn, now=None, start_thread=True):
    """Called every hourly cycle; a no-op unless WEEKLY_SUMMARY, and outside Sunday at/after SEND_HOUR_UTC. Never raises."""
    try:
        if not config.WEEKLY_SUMMARY:
            return None
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        if now.weekday() != SEND_WEEKDAY or now.hour < SEND_HOUR_UTC:
            return None
        if _load().get('week') == _week(now) or _LOCK.locked():
            return None
        if not start_thread:
            return run_once(facts_fn, now)
        th = threading.Thread(target=run_once, args=(facts_fn, now), daemon=True, name='weekly-summary')
        th.start()
        return th
    except Exception as e:  # noqa: BLE001
        log.warning('weekly summary hook failed (%s)', e.__class__.__name__)
        return None
