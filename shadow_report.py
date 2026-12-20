"""T1.3: read-only shadow statistics for /shadow and the daily report line. Reads the per-book state files the runner wrote; never writes,
never touches the live state, trades.LOCK, execution or the network. Texts are Arabic (logical order) and always start with the shadow label."""
import json
import math
import os

import numpy as np
import pandas as pd

import config
import registry as R
import shadow_committee as SCM

LABEL = '🧪 ظل | '
CHAMPION = 'champion'
CHAMPION_NAME = 'الموديل الحالي (الأساسي)'
HOUR = pd.Timedelta(hours=1)
# the exit plan EVERY shadow book (the champion's too) is scored with: shadow.py opens its hypothetical trades with exit_plan='CURRENT' (trades.EXIT_PLAN_LEGS: half at TP2,
# half at TP3, SL 2 ATR, 48 h) - NOT the TP1 plan. Shown in the header so a comparison with live results is read with the right plan.
DRIFT_NOTE = '⚠️ drift: الموديل بيطلّع إشارات أقل/أكتر من المعتاد لمدة 3 أيام - معلومة بس'
PLAN_LINE = 'خطة الخروج في الظل لكل الموديلات: CURRENT (نص عند TP2 ونص عند TP3، SL 2 ATR، 48 ساعة) - مش خطة TP1'


def _load(root, book):
    try:
        with open(os.path.join(root, book, 'state.json'), encoding='utf-8') as f:
            st = json.load(f)
        return st if isinstance(st, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _first_t(st):
    if st.get('first_t'):
        return pd.Timestamp(st['first_t'])
    ts = [pd.Timestamp(x['entry_time']) for x in (st.get('closed') or []) + (st.get('open') or []) if x.get('entry_time')]
    return min(ts) if ts else None


def _stats(trades):
    n = len(trades)
    if not n:
        return dict(n=0, mean=float('nan'), se=float('nan'), win=float('nan'))
    r = np.array([t['net_R'] for t in trades], float)
    return dict(n=n, mean=float(r.mean()), se=float(r.std(ddof=1) / math.sqrt(n)) if n > 1 else float('nan'), win=float((r > 0).mean()))


def _rate(st):
    rs = st.get('rate') or {}
    if rs.get('last_rate') is not None:
        return float(rs['last_rate'])
    cur = rs.get('cur')
    return cur['cand'] / cur['elig'] if cur and cur.get('elig') else None


def gap_hours(gaps, start, end=None):
    """The set of UNSCORED hours the gap records stand for, clipped to [start, end]: a 'missed_hours' record (t = the hour at which the missing cycles were noticed,
    `hours` = how many hours before t never ran) stands for t-hours .. t-1h; every other record is the single hour t. (/shadow used to count RECORDS: 6 records
    were 23 hours.)"""
    out = set()
    for g in gaps or []:
        t = pd.Timestamp(g['t'])
        if g.get('reason') == 'missed_hours':
            try:
                n = max(1, int(g.get('hours', 1) or 1))
            except (TypeError, ValueError):
                n = 1
            out.update(t - k * HOUR for k in range(1, n + 1))
        else:
            out.add(t)
    return {h for h in out if h >= start and (end is None or h <= end)}


def collect(root, registry, both_futures=None, champ_since=None):
    """{'period': (start, end) | None, 'hours': int, 'books': [row, ...]} - champion first, then every challenger slot (suspended too)."""
    ids, meta = [CHAMPION], {}
    for e in registry.challengers():
        if SCM.is_committee(e):                           # A65: one entry = the books C1 / C2 (counts only, see the forward prereg)
            for k in SCM.KINDS:
                b = SCM.book_id(e['id'], k)
                ids.append(b)
                meta[b] = dict(e, committee=k)
        else:
            ids.append(e['id'])
            meta[e['id']] = e
    raw = {b: _load(root, b) for b in ids}
    base_raw = [st for b, st in raw.items() if st and not (meta.get(b) or {}).get('committee')]   # the comparison period never shrinks to a committee's start
    firsts = [_first_t(st) for st in base_raw]
    firsts = [f for f in firsts if f is not None]
    ends = [pd.Timestamp(st['last_t']) for st in base_raw if st.get('last_t')]
    period = (max(firsts), max(ends)) if firsts and ends and max(ends) >= max(firsts) else None
    hours = int((period[1] - period[0]) / HOUR) + 1 if period else 0
    rows = []
    for b in ids:
        st = raw[b]
        e = meta.get(b)
        row = dict(id=b, name=CHAMPION_NAME if b == CHAMPION else b, status='champion' if b == CHAMPION else e['status'],
                   feed='spot' if b == CHAMPION else e.get('feed', 'spot'), drift=bool((e or {}).get('flags', {}).get('drift')) if e else bool((st or {}).get('rate', {}).get('drift')),
                   has_state=st is not None)
        if e and e.get('committee') and st:
            row.update(committee=e['committee'], name=f"لجنة {e['committee']} ({e['id']})", ccount=_committee_counts(st), open=len(st.get('open') or []), drift=False,      # A69: the champion's rate band does not apply to a filter book (a flag stored before A69 is ignored)
                       rate=_rate(st), gaps=len(gap_hours(st.get('gaps'), _first_t(st))) if _first_t(st) is not None else 0)
        elif e and e.get('committee'):
            row.update(committee=e['committee'], name=f"لجنة {e['committee']} ({e['id']})")
        elif st and period:
            closed = [t for t in st.get('closed') or [] if pd.Timestamp(t['entry_time']) >= period[0]]
            row.update(all=_stats(closed), open=len(st.get('open') or []), rate=_rate(st), burst=(st.get('rate') or {}).get('burst_share'),
                       gaps=len(gap_hours(st.get('gaps'), period[0], period[1])), fails=st.get('fails', 0))
            in_period = [g for g in st.get('gaps') or [] if pd.Timestamp(g['t']) >= period[0]]
            row['last_gap'] = in_period[-1].get('reason') if in_period else None
            if row['feed'] == 'futures' and both_futures is not None:
                row['both'] = _stats([t for t in closed if t['symbol'] in both_futures])
                row['extra'] = _stats([t for t in closed if t['symbol'] not in both_futures])
        rows.append(row)
    return dict(period=period, hours=hours, books=rows, pairs=_pairs(raw, ids, meta, champ_since))


def _committee_counts(st):
    """Counts only (PREREG_FORWARD_COMMITTEE section 4): closed trades, days since START, agreement of the other members with the champion's candidates."""
    ag = st.get('agree') or []
    tot_n, tot_k = sum(a[1] for a in ag), sum(a[2] for a in ag)
    last = [a for a in ag[-24:]]
    n24, k24 = sum(a[1] for a in last), sum(a[2] for a in last)
    ft = _first_t(st)
    days = None
    if ft is not None and st.get('last_t'):
        days = (pd.Timestamp(st['last_t']) - ft) / pd.Timedelta(days=1)
    return dict(closed=len(st.get('closed') or []), first_t=ft, days=days, agree=(tot_k / tot_n if tot_n else None), agree24=(k24 / n24 if n24 else None),
                hours=len(ag), cands=tot_n)


def _pairs(raw, ids, meta, champ_since=None):
    """Each challenger vs the champion over THEIR OWN overlap (same start logic as promotion.compare: the later first_t of the two, and for the
    champion only after the last applied switch; end = the earlier last_t). Registering another model never shortens this window. Display only."""
    champ = raw.get(CHAMPION)
    out = []
    for b in ids[1:]:
        if (meta.get(b) or {}).get('committee'):
            continue                                       # A65: no comparison lines for the committee books (counts only until the prereg's Stage 1)
        st = raw.get(b)
        row = dict(id=b, window=None)
        if champ and st:
            f1, f2 = _first_t(champ), _first_t(st)
            if f1 is not None and f2 is not None and champ.get('last_t') and st.get('last_t'):
                start = max([f1, f2] + ([pd.Timestamp(champ_since)] if champ_since is not None else []))
                end = min(pd.Timestamp(champ['last_t']), pd.Timestamp(st['last_t']))
                if end >= start:
                    def view(x):
                        return _stats([t for t in x.get('closed') or [] if t.get('entry_time') and start <= pd.Timestamp(t['entry_time']) <= end])
                    row.update(window=(start, end), hours=int((end - start) / HOUR) + 1, champ=view(champ), chall=view(st))
        out.append(row)
    return out


def _fmt(s):
    if not s['n']:
        return 'صفقات 0'
    se = '؟' if math.isnan(s['se']) else f"{s['se']:.2f}"
    return f"صفقات {s['n']} | متوسط صافي R {s['mean']:+.2f} (SE {se}) | فوز {s['win'] * 100:.0f}%"


def _verdict(a, b):
    """vs the champion: |difference| below 2 combined SE = 'no evidence of a difference' (the two books' signals are NOT the same set)."""
    if not a['n'] or not b['n'] or math.isnan(a['se']) or math.isnan(b['se']):
        return 'الفرق عن الأساسي: لسه بدري (عينة صغيرة)'
    d = a['mean'] - b['mean']
    se = math.sqrt(a['se'] ** 2 + b['se'] ** 2)
    tail = 'مفيش دليل على فرق (أقل من 2 SE)' if abs(d) < 2 * se else ('أحسن بدليل (فوق 2 SE)' if d > 0 else 'أسوأ بدليل (فوق 2 SE)')
    return f'الفرق عن الأساسي: {d:+.2f}R - {tail}'


def _committee_line(r):
    c = r.get('ccount')
    st = '' if r['status'] in ('champion', 'challenger') else f" [{r['status']}]"
    if not r.get('has_state') or not c:
        return f"{r['name']}{st}: لسه مفيش بيانات"
    pc = lambda x: '؟' if x is None else f'{x * 100:.0f}%'
    start = '؟' if c['first_t'] is None else f"{c['first_t']:%Y-%m-%d %H:%M}"
    days = '؟' if c['days'] is None else f"{c['days']:.1f}"
    return (f"{r['name']}{st}: عدد بس - صفقات مقفولة {c['closed']} | مفتوحة {r['open']} | معدل الإشارات {pc(r['rate'])} | فجوات {r['gaps']} | "
            f"البداية {start} UTC ({days} يوم) | أعضاء اللجنة وافقوا على {pc(c['agree'])} من مرشّحي الأساسي (آخر 24س {pc(c['agree24'])}، {c['cands']} مرشّح)")


def shadow_text(data):
    if not data['period']:
        return LABEL + 'لسه مفيش بيانات كفاية للمقارنة (الظل بيجمّع).' + (f"\n{data['feed_line']}" if data.get('feed_line') else '')
    s, e = data['period']
    lines = [f"{LABEL}مقارنة الموديلات من {s:%Y-%m-%d %H:%M} لحد {e:%Y-%m-%d %H:%M} UTC ({data['hours']} ساعة، نفس الفترة لكل الموديلات)"]
    lines.append(PLAN_LINE)
    if data.get('feed_line'):
        lines.append(data['feed_line'])
    champ = next((r for r in data['books'] if r['id'] == CHAMPION), None)
    for r in data['books']:
        if r.get('committee'):
            lines.append(_committee_line(r))
            continue
        if not r['has_state'] or 'all' not in r:
            lines.append(f"{r['name']}: لسه مفيش بيانات")
            continue
        rate = '؟' if r['rate'] is None else f"{r['rate'] * 100:.1f}%"
        status = '' if r['status'] in ('champion', 'challenger') else f" [{r['status']}]"
        burst = '' if r.get('burst') is None else f" | ساعات اندفاع (>50% من العملات) {r['burst'] * 100:.0f}%"
        lines.append(f"{r['name']}{status}: {_fmt(r['all'])} | مفتوحة {r['open']} | معدل الإشارات {rate}{burst}" + (' | ⚠️ drift' if r['drift'] else ''))
        if 'both' in r:
            lines.append(f"  ↳ عملات موجودة في الاتنين: {_fmt(r['both'])}")
            lines.append(f"  ↳ عملات زيادة (futures بس): {_fmt(r['extra'])}")
        lines.append(f"  فجوات: {r['gaps']} من {data['hours']} ساعة" + (f" (آخر سبب: {r['last_gap']})" if r['gaps'] and r.get('last_gap') else ''))
        if r['id'] != CHAMPION and champ and 'all' in champ:
            lines.append('  ' + _verdict(r['all'], champ['all']))
    pairs = data.get('pairs') or []
    if pairs:
        lines.append('كل موديل مقابل الأساسي على فترته الخاصة (من أول وقت اشتغلوا فيه الاتنين):')
        for p in pairs:
            if not p.get('window'):
                lines.append(f"{p['id']}: لسه مفيش فترة مشتركة مع الأساسي")
                continue
            ps, pe = p['window']
            lines.append(f"{p['id']}: من {ps:%Y-%m-%d %H:%M} لحد {pe:%Y-%m-%d %H:%M} UTC ({p['hours']} ساعة)")
            lines.append(f"  الأساسي: {_fmt(p['champ'])}")
            lines.append(f"  {p['id']}: {_fmt(p['chall'])}")
            lines.append('  ' + _verdict(p['chall'], p['champ']))
    if any(r.get('committee') for r in data['books']):
        lines.append('اللجنة (C1/C2): أرقام عدد بس لحد المرحلة 1 من الـ prereg (PREREG_FORWARD_COMMITTEE) - مفيش متوسط R ولا فرق ولا حكم قبلها.')
    lines.append('ملحوظة: الإشارات مش نفسها بين الموديلات (مقارنة مش مزدوجة). صافي R بعد التكلفة.')
    if any(r.get('drift') for r in data['books']):
        lines.append(DRIFT_NOTE)
    return '\n'.join(lines)


def daily_line(data):
    """ONE line for the daily report (empty string when there is nothing to say)."""
    if not data['period']:
        return ''
    parts = []
    for r in data['books']:
        if 'all' not in r:
            continue
        a = r['all']
        nm = 'الأساسي' if r['id'] == CHAMPION else r['id']
        parts.append(f"{nm} {a['mean']:+.2f}R ({a['n']})" if a['n'] else f'{nm} (0)')
    return f"{LABEL}{data['hours']}س: " + ' | '.join(parts) if parts else ''


def build(registry=None, root=None, both_futures=None):
    registry = registry or R.Registry()
    return collect(root or os.path.join(config.DATA_DIR, 'shadow'), registry, both_futures)
