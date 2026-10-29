"""Signal bookkeeping: open signals, TP/SL/time tracking, results. Stored as JSON in DATA_DIR."""
import json
import math
import os
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import config

LOCK = threading.Lock()
PATH = os.path.join(config.DATA_DIR, 'state.json')
TZ = ZoneInfo(config.TIMEZONE)
MAX_HOLD = 48


def load():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    if os.path.exists(PATH):
        return json.load(open(PATH))
    return {'open': [], 'closed': []}


def save(st):
    tmp = PATH + '.tmp'
    json.dump(st, open(tmp, 'w'), indent=1, default=str)
    os.replace(tmp, PATH)


def decimals(tick, price):
    if tick and tick > 0:
        return max(0, int(round(-math.log10(tick))))
    return max(2, 6 - int(math.floor(math.log10(abs(price)))))


def fmt(p, d):
    return f'{p:,.{d}f}'


def local(ts):
    return ts.replace(tzinfo=timezone.utc).astimezone(TZ).strftime('%a %d-%m %H:%M')


def new_signal(sym, base, tick, side, t_open, close, atr, edge, futures):
    """t_open: open time (UTC, naive) of the signal candle. Entry = its close (= next candle open)."""
    risk = 2.0 * atr
    s = 1 if side == 'LONG' else -1
    return {'id': f'{sym}-{t_open:%Y%m%d%H}', 'symbol': sym, 'base': base, 'tick': tick, 'futures': futures,
            'side': side, 'signal_time': t_open.isoformat(), 'entry_time': (t_open + timedelta(hours=1)).isoformat(),
            'entry': close, 'atr': atr, 'sl': close - s * risk,
            'tp': [close + s * k * risk for k in (1, 2, 3)], 'edge': edge,
            'hits': 0, 'remaining': 1.0, 'realized_R': 0.0, 'bars': 0, 'last_checked': t_open.isoformat()}


def sizing(sig):
    e, sl = sig['entry'], sig['sl']
    dist = abs(e - sl)
    risk_usd = config.ACCOUNT_BALANCE * config.RISK_PCT / 100
    qty = risk_usd / dist
    notional = qty * e
    margin = notional / config.LEVERAGE
    mm = config.MAINT_MARGIN / 100
    liq = e * (1 - 1 / config.LEVERAGE + mm) if sig['side'] == 'LONG' else e * (1 + 1 / config.LEVERAGE - mm)
    safe = (liq < sl) if sig['side'] == 'LONG' else (liq > sl)
    max_lev = int(1 / (dist / e + mm + 0.005))
    return dict(risk_usd=risk_usd, qty=qty, notional=notional, margin=margin, liq=liq, safe=safe, max_lev=max(1, max_lev),
                sl_pct=dist / e * 100)


def signal_message(sig):
    d = decimals(sig['tick'], sig['entry'])
    s = 1 if sig['side'] == 'LONG' else -1
    e = sig['entry']
    pct = lambda p: f'{(p / e - 1) * 100 * s:+.2f}%'
    z = sizing(sig)
    t_entry = datetime.fromisoformat(sig['entry_time'])
    expire = t_entry + timedelta(hours=MAX_HOLD)
    head = '🟢 <b>LONG</b>' if s == 1 else '🔴 <b>SHORT</b>'
    fut = sig.get('futures') or sig['symbol']
    qty_d = 0 if z['qty'] >= 100 else (2 if z['qty'] >= 1 else 4)
    lines = [
        f"{head}  <b>{fut}</b>",
        f"🕐 شمعة الإشارة قفلت: {local(t_entry)}",
        '',
        f"💵 <b>الدخول:</b> {fmt(e, d)}  (سعر السوق دلوقتي)",
        f"🛑 <b>Stop Loss:</b> {fmt(sig['sl'], d)}  ({pct(sig['sl'])})",
        f"🎯 <b>TP1:</b> {fmt(sig['tp'][0], d)}  ({pct(sig['tp'][0])})  ← وصلها {config.HIT_TP1}% تاريخياً، متقفلش",
        f"🎯 <b>TP2:</b> {fmt(sig['tp'][1], d)}  ({pct(sig['tp'][1])})  ← اقفل 50%  ({config.HIT_TP2}%)",
        f"🎯 <b>TP3:</b> {fmt(sig['tp'][2], d)}  ({pct(sig['tp'][2])})  ← اقفل الباقي  ({config.HIT_TP3}%)",
        f"⌛ لو موصلتش لحد {local(expire)} اقفل اللي فاضل (48 ساعة)",
        '',
        f"⚙️ <b>الحجم</b> (رصيد {config.ACCOUNT_BALANCE:,.0f}$، مخاطرة {config.RISK_PCT}%، رافعة {config.LEVERAGE:g}x isolated):",
        f"• الكمية: {z['qty']:,.{qty_d}f} {sig['base']}  =  {z['notional']:,.2f}$",
        f"• الهامش: <b>{z['margin']:,.2f}$</b>",
        f"• الخسارة لو ضرب الـ SL: {z['risk_usd']:,.2f}$",
        f"• التصفية التقريبية: {fmt(z['liq'], d)} " + ('✅ أبعد من الـ SL' if z['safe'] else
                                                     f"⚠️ <b>أقرب من الـ SL! خلي الرافعة {z['max_lev']}x أو أقل</b>"),
    ]
    return '\n'.join(lines)


def update(sig, df):
    """df: closed 1H candles (time = open time, UTC naive). Returns list of event messages."""
    ev = []
    s = 1 if sig['side'] == 'LONG' else -1
    d = decimals(sig['tick'], sig['entry'])
    last = datetime.fromisoformat(sig['last_checked'])
    sym = sig.get('futures') or sig['symbol']
    for row in df[df.time > last].itertuples():
        sig['bars'] += 1
        sig['last_checked'] = row.time.isoformat()
        hi, lo = row.high, row.low
        # stop first (conservative when SL and TP are inside the same candle)
        if (s == 1 and lo <= sig['sl']) or (s == -1 and hi >= sig['sl']):
            px = min(row.open, sig['sl']) if s == 1 else max(row.open, sig['sl'])
            r = s * (px - sig['entry']) / abs(sig['entry'] - sig['sl'])
            sig['realized_R'] += sig['remaining'] * r
            sig['remaining'] = 0
            sig['exit'] = 'SL'
            ev.append(f"❌ <b>{sym}</b> ضرب الـ Stop Loss عند {fmt(px, d)}\nنتيجة الصفقة: <b>{sig['realized_R']:+.2f}R</b>")
            break
        while sig['hits'] < 3:
            tp = sig['tp'][sig['hits']]
            if (s == 1 and hi >= tp) or (s == -1 and lo <= tp):
                sig['hits'] += 1
                k = sig['hits']
                if k == 1:
                    ev.append(f"✅ <b>{sym}</b> وصل TP1 ({fmt(tp, d)}) +1R\nخليك ماسك الصفقة كاملة، والـ SL زي ما هو.")
                elif k == 2:
                    sig['realized_R'] += 0.5 * 2
                    sig['remaining'] = 0.5
                    ev.append(f"✅✅ <b>{sym}</b> وصل TP2 ({fmt(tp, d)}) +2R\n<b>اقفل 50% دلوقتي</b>، وسيب الباقي لـ TP3.")
                else:
                    sig['realized_R'] += 0.5 * 3
                    sig['remaining'] = 0
                    sig['exit'] = 'TP3'
                    ev.append(f"🏆 <b>{sym}</b> وصل TP3 ({fmt(tp, d)}) +3R\nالصفقة اتقفلت. النتيجة: <b>{sig['realized_R']:+.2f}R</b>")
            else:
                break
        if sig['remaining'] <= 0:
            break
        if sig['bars'] >= MAX_HOLD:
            px = row.close
            r = s * (px - sig['entry']) / abs(sig['entry'] - sig['sl'])
            sig['realized_R'] += sig['remaining'] * r
            sig['remaining'] = 0
            sig['exit'] = 'TIME'
            ev.append(f"⌛ <b>{sym}</b> عدّت 48 ساعة. <b>اقفل اللي فاضل دلوقتي</b> (حوالي {fmt(px, d)})\nالنتيجة: <b>{sig['realized_R']:+.2f}R</b>")
            break
    return ev


def stats_text(st, days=None):
    closed = st['closed']
    if days:
        cut = datetime.utcnow() - timedelta(days=days)
        closed = [c for c in closed if datetime.fromisoformat(c['last_checked']) >= cut]
    if not closed:
        return 'لسه مفيش صفقات اتقفلت.'
    R = [c['realized_R'] for c in closed]
    wins = sum(r > 0 for r in R)
    usd = sum(R) * config.ACCOUNT_BALANCE * config.RISK_PCT / 100
    return (f"📊 <b>النتايج{' آخر ' + str(days) + ' يوم' if days else ''}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ بإعداداتك)")
