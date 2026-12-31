"""A84 (flag LIVE_SIDE_MONITOR, default off): alert-only monitor of the rolling mean R of the last 30 and the last 100 LIVE trades, short and long separately.

Pure functions, no network, no state, no orders. The caller (bot._side_monitor_tick) sends the throttled Telegram alert; nothing is paused and no mode is changed.
A side is judged only once it has the full window (at least 30 / 100 closed live trades of that side): a partial window never alerts."""

SIDES = ('SHORT', 'LONG')
WINDOWS = (30, 100)
SHORT_MEAN100_BELOW = 0.0          # alert if the short side's last-100 mean R is below this
SHORT_MEAN30_BELOW = -0.30         # ... or its last-30 mean R is below this


def side_stats(closed, side):
    """{'n': trades of that side, 30: mean R of the last 30 (None if fewer), 100: mean R of the last 100 (None if fewer)}. `closed` = closed live trades (live_realized_R set)."""
    rows = sorted((c for c in closed if str(c.get('side', '')).upper() == side and c.get('live_realized_R') is not None),
                  key=lambda c: str(c.get('live_closed_at') or ''))
    out = {'n': len(rows)}
    for w in WINDOWS:
        out[w] = (sum(float(r['live_realized_R']) for r in rows[-w:]) / w) if len(rows) >= w else None
    return out


def short_alert(closed):
    """(stats_by_side, triggers) where triggers is a list of the short-side rules that fired ([] = nothing to say)."""
    stats = {s: side_stats(closed, s) for s in SIDES}
    sh = stats['SHORT']
    trig = []
    if sh[100] is not None and sh[100] < SHORT_MEAN100_BELOW:
        trig.append(100)
    if sh[30] is not None and sh[30] < SHORT_MEAN30_BELOW:
        trig.append(30)
    return stats, trig


def _fmt(v):
    return 'مش كفاية صفقات' if v is None else f'{v:+.3f}R'


def alert_text(stats, trig):
    sh, lo = stats['SHORT'], stats['LONG']
    why = []
    if 100 in trig:
        why.append(f'متوسط آخر 100 شورت {sh[100]:+.3f}R (أقل من {SHORT_MEAN100_BELOW:+.2f}R)')
    if 30 in trig:
        why.append(f'متوسط آخر 30 شورت {sh[30]:+.3f}R (أقل من {SHORT_MEAN30_BELOW:+.2f}R)')
    return ('🔔 <b>تنبيه مراقبة الشورت (تنبيه فقط)</b>\n' + '\n'.join(why) + '\n'
            f'الشورت: آخر 30 = {_fmt(sh[30])} | آخر 100 = {_fmt(sh[100])} | العدد {sh["n"]}\n'
            f'اللونج: آخر 30 = {_fmt(lo[30])} | آخر 100 = {_fmt(lo[100])} | العدد {lo["n"]}\n'
            'مفيش إيقاف ولا تغيير وضع (LIVE_SIDE_MONITOR). القرار ليك.')
