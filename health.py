"""T0.4: bot health - a tiny append-only event log + the daily "صحة البوت" block.

Record-only and fail-safe: nothing here can place/cancel/modify an order, change a risk setting, or
raise into the caller (record() swallows everything). Events live in DATA_DIR/health_events.jsonl,
one JSON object per line: {"t": <UTC iso>, "k": <kind>, ...}. Kinds:
  reject    an order POST that Binance rejected with an API error (ctx 'exec'|'live', code, path)
  watchdog  an SL-watchdog action (ctx, action 'sl_retry'|'sl_giveup_close')
  fetch_fail a market-data fetch that failed (what = e.g. 'klines')
  cycle     one hourly cycle: seconds + peak RSS in MB (None where the OS can't tell)
Skipped entries and SL placement latency are NOT events: they are read from the signal records."""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import config

log = logging.getLogger('health')

PATH = os.path.join(config.DATA_DIR, 'health_events.jsonl')
KEEP_DAYS = 8
MAX_BYTES = 3_000_000  # hard cap: past this a prune is forced even inside the 8-day window
_LOCK = threading.Lock()
_appends = 0
CTX_LABELS = (('live', 'لايف'), ('exec', 'تجريبي'))


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like trades.utcnow()


def _needs_newline():
    """True if the file ends mid-line (a crash tore the last write): the next record must start on
    its own line, or it would be glued to the torn one and lost with it."""
    try:
        with open(PATH, 'rb') as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b'\n'
    except OSError:
        return False


def record(kind, **fields):
    """Append one event. Never raises, never blocks on anything but its own tiny lock."""
    global _appends
    try:
        ev = {'t': _now().isoformat(), 'k': kind}
        ev.update(fields)
        line = json.dumps(ev, ensure_ascii=False, separators=(',', ':'), default=str)
        with _LOCK:
            os.makedirs(os.path.dirname(PATH), exist_ok=True)
            with open(PATH, 'a', encoding='utf-8') as f:
                f.write(('\n' if _needs_newline() else '') + line + '\n')
            _appends += 1
            if _appends % 200 == 0 and os.path.getsize(PATH) > MAX_BYTES:
                _prune_locked(_now() - timedelta(days=KEEP_DAYS), keep_last=2000)
    except Exception as e:  # noqa: BLE001 - health logging must never break trading code
        try:
            log.debug('health.record(%s) failed: %s', kind, e)
        except Exception:
            pass


ORDER_PATH_SUFFIXES = ('order', 'algoorder', 'batchorders')  # suffix match: no endpoint literals in this module
BENIGN_REJECT_CODES = {-2010}  # duplicate clientOrderId: proof the order already exists, not a failure


def record_api_error(ctx, method, path, code):
    """Called from the two order clients when Binance answers an API error. Counts only ORDER
    placements (POST on an order path) and not the benign duplicate-id answer. Never raises."""
    try:
        if method == 'POST' and isinstance(path, str) and path.lower().endswith(ORDER_PATH_SUFFIXES) and code not in BENIGN_REJECT_CODES:
            record('reject', ctx=ctx, code=code, path=path)
    except Exception:  # noqa: BLE001
        pass


def _read_locked():
    out = []
    try:
        with open(PATH, encoding='utf-8') as f:
            for line in f:
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict) and 'k' in ev and 't' in ev:
                        out.append(ev)
                except ValueError:
                    continue  # a torn/garbled line is skipped, never fatal
    except OSError:
        pass
    return out


def _prune_locked(cutoff, keep_last=None):
    evs = [e for e in _read_locked() if e['t'] >= cutoff.isoformat()]
    if keep_last is not None:
        evs = evs[-keep_last:]
    tmp = PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        for e in evs:
            f.write(json.dumps(e, ensure_ascii=False, separators=(',', ':'), default=str) + '\n')
    os.replace(tmp, PATH)


def prune(now=None):
    """Drop events older than KEEP_DAYS. Never raises."""
    try:
        with _LOCK:
            _prune_locked((now or _now()) - timedelta(days=KEEP_DAYS))
    except Exception as e:  # noqa: BLE001
        log.debug('health.prune failed: %s', e)


def events(since, until, kind=None):
    """Events with since <= t < until (naive UTC datetimes)."""
    try:
        with _LOCK:
            evs = _read_locked()
    except Exception:  # noqa: BLE001
        return []
    lo, hi = since.isoformat(), until.isoformat()
    return [e for e in evs if lo <= e['t'] < hi and (kind is None or e['k'] == kind)]


def peak_rss_mb():
    """Peak resident set of this process in MB (Linux /proc VmHWM; None where unavailable)."""
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmHWM:'):
                    return round(int(line.split()[1]) / 1024, 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def percentile(values, q):
    """Percentile (q in 0..100, linear interpolation) of a non-empty list; q=50 is the median."""
    s = sorted(values)
    pos = max(0.0, min(1.0, q / 100)) * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


# ---- reading the signal records ----

def _parse(iso):
    try:
        dt = datetime.fromisoformat(iso)
    except Exception:  # noqa: BLE001
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo is None else dt.astimezone(timezone.utc).replace(tzinfo=None)


def _in_window(iso, since, until):
    dt = _parse(iso) if iso else None
    return dt is not None and since <= dt < until


def skipped_by_reason(st, since, until, prefix):
    """{reason: count} of entries the `prefix` engine skipped for signals sent in the window."""
    out = {}
    key = f'{prefix}_status'
    for s in st.get('open', []) + st.get('closed', []):
        status = s.get(key)
        if not isinstance(status, str) or not status.startswith('skipped'):
            continue
        if _in_window(s.get('entry_time') or s.get('signal_time'), since, until):
            reason = status[len('skipped_'):] if status.startswith('skipped_') else status
            out[reason] = out.get(reason, 0) + 1
    return out


def sl_latencies(st, since, until, prefix):
    """SL placement latencies (seconds) of `prefix` fills opened in the window."""
    out = []
    for s in st.get('open', []) + st.get('closed', []):
        v = s.get(f'{prefix}_sl_latency_s')
        if isinstance(v, (int, float)) and _in_window(s.get(f'{prefix}_opened_at'), since, until):
            out.append(float(v))
    return out


# ---- the daily block ----

def _fmt_reasons(d):
    return '، '.join(f'{k} {v}' for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0])))


def report_block(st, since, until):
    """The "🩺 صحة البوت" text for the window [since, until) (naive UTC). Arabic stays in logical order."""
    evs = events(since, until)
    lines = ['🩺 <b>صحة البوت</b>']
    for kind, title in (('reject', 'أوامر اترفضت'), ('watchdog', 'تدخلات الـ watchdog')):
        parts = []
        for ctx, label in CTX_LABELS:
            parts.append(f"{label} {sum(1 for e in evs if e['k'] == kind and e.get('ctx') == ctx)}")
        lines.append(f"• {title}: {' | '.join(parts)}")
    codes = {}
    for e in evs:
        if e['k'] == 'reject' and e.get('code') is not None:
            key = (e.get('ctx'), e.get('code'))
            codes[key] = codes.get(key, 0) + 1
    rep = sorted(((n, c, k) for (c, k), n in codes.items() if n >= REPEAT_CODE_MIN), reverse=True)
    if rep:                                                                  # A79: the same Binance error code again and again is a pattern, not noise
        lines.append('• أكواد Binance متكررة: ' + ' | '.join(f"{k} ×{n} ({dict(CTX_LABELS).get(c, c)})" for n, c, k in rep[:5]))
    live_skips = skipped_by_reason(st, since, until, 'live')
    test_skips = sum(skipped_by_reason(st, since, until, 'exec').values())
    lines.append(f"• دخول اتخطى (لايف): {sum(live_skips.values())}"
                 + (f" ({_fmt_reasons(live_skips)})" if live_skips else '') + f" | تجريبي {test_skips}")
    for prefix, label in CTX_LABELS:
        lat = sl_latencies(st, since, until, prefix)
        if lat:
            lines.append(f"• زمن وضع الـ SL ({label}): p50 {percentile(lat, 50):.1f}ث | أقصى {max(lat):.1f}ث ({len(lat)} صفقة)")
        elif prefix == 'live':
            lines.append(f"• زمن وضع الـ SL ({label}): مفيش دخول")
    fails = {}
    for e in evs:
        if e['k'] == 'fetch_fail':
            fails[e.get('what', '?')] = fails.get(e.get('what', '?'), 0) + 1
    lines.append(f"• فشل جلب بيانات: {sum(fails.values())}" + (f" ({_fmt_reasons(fails)})" if fails else ''))
    cyc = [e for e in evs if e['k'] == 'cycle' and isinstance(e.get('s'), (int, float))]
    if cyc:
        secs = [e['s'] for e in cyc]
        rss = [e['rss'] for e in cyc if isinstance(e.get('rss'), (int, float))]
        lines.append(f"• الدورة: p50 {percentile(secs, 50):.0f}ث | أقصى {max(secs):.0f}ث ({len(cyc)} دورة)"
                     + (f" | RAM {max(rss):.0f}MB" if rss else ''))
    return '\n'.join(lines)


# ---- A79: stale alerts (alert-only: nothing here touches an order, the state or a setting) ----

REPEAT_CODE_MIN = 3
STALE_REPEAT_S = 6 * 3600          # the same alert again at most every 6 h while it persists
STALE_TICK_S = 600                 # the check itself runs at most every 10 min
_STARTED = time.time()
_STALE = {'sent': {}, 'last': 0.0}


def _backup_ts(now_ts, backup_date):
    """Time of the latest successful backup: the newest 'backup_ok' event, or (fallback after a deploy, before the first event) 01:00 UTC of state's last_backup_date; None if unknown."""
    cands = []
    try:
        evs = events(datetime.fromtimestamp(now_ts - 8 * 86400, timezone.utc).replace(tzinfo=None), datetime.fromtimestamp(now_ts + 3600, timezone.utc).replace(tzinfo=None), 'backup_ok')
        if evs:
            cands.append(datetime.fromisoformat(evs[-1]['t']).replace(tzinfo=timezone.utc).timestamp())
    except Exception:  # noqa: BLE001
        pass
    try:
        if backup_date:
            cands.append(datetime.strptime(str(backup_date), '%Y-%m-%d').replace(hour=1, tzinfo=timezone.utc).timestamp())
    except Exception:  # noqa: BLE001
        pass
    return max(cands) if cands else None


def stale_findings(now_ts, cycle_ts, backup_date, backup_configured):
    """[(key, text)] for the conditions that hold now. cycle_ts = time.time() of the last finished hourly cycle (None since the start = age counted from the process start)."""
    out = []
    ch = config.STALE_CYCLE_ALERT_H
    if ch > 0:
        age = (now_ts - (cycle_ts or _STARTED)) / 3600
        if age >= ch:
            out.append(('cycle', f"🚨 مفيش دورة إشارات اتكمّلت من {age:.1f} ساعة (الحد {ch:g}). البوت شغّال بس الدورة الساعية واقفة أو بطيئة جداً - راجع اللوج."))
    bh = config.STALE_BACKUP_ALERT_H
    if bh > 0 and backup_configured:
        ts = _backup_ts(now_ts, backup_date)
        age = (now_ts - (ts or _STARTED)) / 3600
        if age >= bh:
            out.append(('backup', f"🚨 آخر نسخة احتياطية ناجحة من {age:.0f} ساعة (الحد {bh:g}). افحص BACKUP_CHAT_ID و/backup."))
    return out


def stale_tick(now_ts, cycle_ts, backup_date, backup_configured, send):
    """Throttled (every 10 min), never raises: sends each alert once, again every 6 h while it persists, and forgets it when the condition clears."""
    try:
        if now_ts - _STALE['last'] < STALE_TICK_S:
            return []
        _STALE['last'] = now_ts
        found = stale_findings(now_ts, cycle_ts, backup_date, backup_configured)
        keys = {k for k, _ in found}
        for k in [k for k in _STALE['sent'] if k not in keys]:
            _STALE['sent'].pop(k, None)
        sent = []
        for k, text in found:
            if now_ts - _STALE['sent'].get(k, 0) >= STALE_REPEAT_S:
                _STALE['sent'][k] = now_ts
                send(text)
                sent.append(k)
        return sent
    except Exception as e:  # noqa: BLE001
        log.warning('stale tick failed: %s', e.__class__.__name__)
        return []


# ---- /health ----

HEALTH_DEFAULT_N = 20
HEALTH_NO_TRADES_TEXT = 'لسه مفيش صفقات لايف مقفولة أقارنها.'
HEALTH_NO_TRADES_TESTNET_TEXT = 'لسه مفيش صفقات تستنت مقفولة أقارنها.'


EXIT_SLIP_OUTLIER_R = 3.0


def exit_slippage_r(sig, prefix):
    """Exit slippage of one closed trade in R (+ = the exit was worse than the tracker assumed), or None when any input is unknown.
    gross_R = (real pnl - commission - funding) / risk_usd; entry_R = adverse (fill - signal entry) x qty / risk_usd;
    R = tracker realized_R - gross_R - entry_R. Only real Binance income counts; nothing is ever guessed."""
    try:
        if sig.get(f'{prefix}_pnl_source') != 'binance':
            return None
        pnl, comm, fund = (sig.get(f'{prefix}_realized_pnl_usdt'), sig.get(f'{prefix}_commission_usdt'), sig.get(f'{prefix}_funding_usdt'))
        risk, qty = sig.get(f'{prefix}_risk_usd'), sig.get(f'{prefix}_qty')
        fill, signal, exp_r = sig.get(f'{prefix}_entry_price'), sig.get(f'{prefix}_signal_entry'), sig.get('realized_R')
        vals = (pnl, comm, fund, risk, qty, fill, signal, exp_r)
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in vals) or risk <= 0 or qty <= 0 or sig.get('side') not in ('LONG', 'SHORT'):
            return None
        adverse = (fill - signal) if sig['side'] == 'LONG' else (signal - fill)
        gross_r = (pnl - comm - fund) / risk
        entry_r = adverse * qty / risk
        return {'R': exp_r - gross_r - entry_r, 'gross_R': gross_r, 'entry_R': entry_r}
    except Exception:  # noqa: BLE001
        return None


def exit_slippage_text(st, prefix, n=HEALTH_DEFAULT_N, rows=None):
    """Mean/median exit slippage (R) over the last `n` closed trades of one engine; |R| > EXIT_SLIP_OUTLIER_R are listed separately and never enter
    the statistics. '' when nothing is known."""
    if rows is None:
        rows = [s for s in st.get('closed', []) + st.get('open', []) if s.get(f'{prefix}_status') == 'closed']
        rows.sort(key=lambda s: s.get(f'{prefix}_closed_at') or '')
        rows = rows[-n:]
    vals = []
    for s in rows:
        r = exit_slippage_r(s, prefix)
        if r is not None:
            vals.append((s.get('futures') or s.get('symbol'), r['R']))
    ok = sorted(v for _, v in vals if abs(v) <= EXIT_SLIP_OUTLIER_R)
    out = [(sym, v) for sym, v in vals if abs(v) > EXIT_SLIP_OUTLIER_R]
    lines = []
    if ok:
        med = ok[len(ok) // 2] if len(ok) % 2 else (ok[len(ok) // 2 - 1] + ok[len(ok) // 2]) / 2
        lines.append(f"فرق الخروج عن المتوقع (R، + = أسوأ): متوسط {sum(ok) / len(ok):+.3f}R | وسيط {med:+.3f}R ({len(ok)} صفقة)")
    if out:
        lines.append('قيم شاذة (أكتر من 3R) مش داخلة في المتوسط: ' + '، '.join(f'{sym} {v:+.2f}R' for sym, v in out))
    return '\n'.join(lines)


def health_command_text(st, n=HEALTH_DEFAULT_N, prefix='live'):
    """Expected vs actual R over the last `n` closed LIVE trades. Expected = the bot-layer signal's
    realized_R under the same exit plan (what the signal tracker says the trade should have made);
    actual = what the live account got (live_realized_R, real income when resolved). Read-only."""
    rows = [s for s in st.get('closed', []) + st.get('open', [])
            if s.get(f'{prefix}_status') == 'closed' and isinstance(s.get(f'{prefix}_realized_R'), (int, float))
            and isinstance(s.get('realized_R'), (int, float))]
    rows.sort(key=lambda s: s.get(f'{prefix}_closed_at') or '')
    rows = rows[-n:]
    if not rows:
        return HEALTH_NO_TRADES_TEXT if prefix == 'live' else HEALTH_NO_TRADES_TESTNET_TEXT
    k = len(rows)
    exp = sum(s['realized_R'] for s in rows) / k
    act = sum(s[f'{prefix}_realized_R'] for s in rows) / k
    real = sum(1 for s in rows if s.get(f'{prefix}_pnl_source') == 'binance')
    lines = [f"🩺 <b>صحة التنفيذ</b> - آخر {k} صفقة لايف" if prefix == 'live' else f"🩺 <b>صحة التنفيذ (تستنت)</b> - آخر {k} صفقة",
             f"متوقع (تتبع الإشارة): {exp:+.3f}R",
             f"فعلي (لايف): {act:+.3f}R",
             f"الفرق: {act - exp:+.3f}R لكل صفقة | أرقام حقيقية من Binance: {real}/{k}"]
    slip = [s[f'{prefix}_entry_slippage_bps'] for s in rows if isinstance(s.get(f'{prefix}_entry_slippage_bps'), (int, float))]
    if slip:
        lines.append(f"فرق سعر الدخول عن الإشارة: متوسط {sum(slip) / len(slip):+.1f} نقطة أساس ({len(slip)} صفقة، + = أسوأ)")
    comm = [s[f'{prefix}_commission_usdt'] for s in rows if isinstance(s.get(f'{prefix}_commission_usdt'), (int, float))]
    fund = [s[f'{prefix}_funding_usdt'] for s in rows if isinstance(s.get(f'{prefix}_funding_usdt'), (int, float))]
    if comm or fund:
        lines.append(f"عمولات: {sum(comm):+.2f}$ | تمويل: {sum(fund):+.2f}$ ({max(len(comm), len(fund))} صفقة)")
    ex = exit_slippage_text(st, prefix, n, rows)       # the SAME window as the header above
    if ex:
        lines.append(ex)
    return '\n'.join(lines)
