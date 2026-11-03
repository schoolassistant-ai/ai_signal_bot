"""Signal bookkeeping: open signals, TP/SL/time tracking, results. Stored as JSON in DATA_DIR.

Two layers are tracked per signal:
  A) bot layer (virtual): price-based TP/SL/48h tracking, unchanged from the original logic.
     Every sent signal is tracked this way regardless of what the user does.
  B) user layer (real): user_status ('pending'/'taken'/'skipped'/'expired'/'closed') plus
     user_exit_price/user_exit_reason/user_R/timestamps, reflecting what the user actually traded.
Old signals saved before this layer existed have no 'user_status' key; status() treats that as
'taken' (the only behavior that existed back then), so old open trades keep working unchanged.
"""
import json
import logging
import math
import os
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import config

log = logging.getLogger('trades')

LOCK = threading.Lock()
PATH = os.path.join(config.DATA_DIR, 'state.json')
TZ = ZoneInfo(config.TIMEZONE)
MAX_HOLD = 48

# Set by load() when it had to recover from state.json.bak (corrupted/empty state.json) or
# started fresh with no usable file at all - bot.py checks this once at startup (after Telegram
# is up) and sends a warning, since load() itself runs at module-import time, too early to send
# Telegram messages.
LOAD_WARNING = None


def utcnow():
    """Naive UTC 'now' - the one place this is computed, so every module uses the identical
    clock (datetime.utcnow() is deprecated but its naive-UTC behavior is relied on everywhere
    timestamps are stored/compared; this reproduces it exactly without the deprecation warning)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _read_json_file(path):
    """Raises on a missing/empty/corrupted file; never silently returns a default."""
    with open(path) as f:
        data = f.read()
    if not data.strip():
        raise ValueError(f'{path} is empty')
    return json.loads(data)


def load():
    """AUDIT v3 / Layer 6: a MISSING state.json must fall back to state.json.bak exactly like a
    corrupted one does - save()'s own rotation is two separate os.replace() calls (old state.json
    -> .bak, then new tmp -> state.json), so a crash in the narrow window between them leaves
    state.json genuinely absent, with a perfectly good .bak sitting right next to it. Treating
    'missing' and 'corrupted/empty' as two different cases (the original bug: 'missing' returned
    an empty state immediately, never trying .bak at all) would silently discard every open
    signal in exactly the situation save() itself can produce."""
    global LOAD_WARNING
    os.makedirs(config.DATA_DIR, exist_ok=True)
    bak = PATH + '.bak'
    if not os.path.exists(PATH) and not os.path.exists(bak):
        return {'open': [], 'closed': []}  # a genuinely fresh start - nothing to warn about
    if os.path.exists(PATH):
        try:
            return _read_json_file(PATH)
        except (ValueError, json.JSONDecodeError) as e:
            err = str(e)
            log.warning('state.json unreadable (%s) - trying state.json.bak', err)
    else:
        err = 'state.json does not exist'
        log.warning('%s - trying state.json.bak', err)
    if os.path.exists(bak):
        try:
            st = _read_json_file(bak)
            LOAD_WARNING = (f'state.json was missing/corrupted/empty ({err}) - recovered from '
                            f'state.json.bak. Check for any signals sent in the last few '
                            f'minutes before the corruption that the backup may be missing.')
            log.warning(LOAD_WARNING)
            return st
        except (ValueError, json.JSONDecodeError) as e2:
            log.warning('state.json.bak also unreadable (%s)', e2)
    LOAD_WARNING = (f'state.json was missing/corrupted/empty ({err}) and no usable state.json.bak '
                    f'exists - starting with EMPTY state. Any open signals are lost.')
    log.error(LOAD_WARNING)
    return {'open': [], 'closed': []}


def save(st):
    tmp = PATH + '.tmp'
    # AUDIT v3 / Layer 6: explicit close (via `with`) before the renames below, rather than
    # relying on the un-named file object's refcount dropping to 0 and CPython's GC closing it
    # implicitly - that happens to work today, but isn't guaranteed by the language and would be
    # a silent, hard-to-diagnose corruption risk (data still buffered, not yet flushed to disk)
    # if it ever didn't.
    with open(tmp, 'w') as f:
        json.dump(st, f, indent=1, default=str)
    if os.path.exists(PATH):
        try:
            os.replace(PATH, PATH + '.bak')
        except OSError as e:
            log.warning('rotating state.json.bak failed: %s', e)
    os.replace(tmp, PATH)


def decimals(tick, price):
    if tick and tick > 0:
        return max(0, int(round(-math.log10(tick))))
    if not price:
        return 2
    return max(2, 6 - int(math.floor(math.log10(abs(price)))))


def fmt(p, d):
    return f'{p:,.{d}f}'


def local(ts):
    return ts.replace(tzinfo=timezone.utc).astimezone(TZ).strftime('%a %d-%m %H:%M')


def local_dt(iso):
    """Parses a naive-UTC ISO timestamp string and returns it as a timezone-aware local datetime."""
    return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).astimezone(TZ)


def now_local():
    return datetime.now(timezone.utc).astimezone(TZ)


def status(sig):
    """Effective user-layer status. Missing key (pre-existing signals) behaves as 'taken'."""
    return sig.get('user_status', 'taken')


# ---- inline keyboards ----

def entry_keyboard(sid):
    return {'inline_keyboard': [[{'text': '✅ دخلت', 'callback_data': f'take:{sid}'},
                                  {'text': '❌ مدخلتش', 'callback_data': f'skip:{sid}'}]]}


def close_keyboard(sid):
    return {'inline_keyboard': [[{'text': '🚪 قفلت الصفقة', 'callback_data': f'close:{sid}'}]]}


def tp1_keyboard(sid):
    return {'inline_keyboard': [[{'text': '🚪 خرجت هنا (TP1)', 'callback_data': f'exit_tp1:{sid}'},
                                  {'text': '👍 مكمل', 'callback_data': f'hold:{sid}'}]]}


def tp2_keyboard(sid):
    return {'inline_keyboard': [[{'text': '🚪 قفلت الكل هنا (TP2)', 'callback_data': f'exit_tp2:{sid}'}]]}


def new_signal(sym, base, tick, side, t_open, close, atr, edge, futures, min_notional=None, step_size=None,
               price_scale=1, model_version=None, entry_fut=None):
    """t_open: open time (UTC, naive) of the signal candle. Entry = its close (= next candle open).
    min_notional/step_size: the futures symbol's exchange limits (if known), used only to size the
    displayed quantity realistically and warn if a 50%-at-TP2 partial close would be too small.
    price_scale: futures_price/spot_price rounded to 1/1000/1000000 (e.g. 1000PEPEUSDT) - fallback
    multiplier for the DISPLAYED entry/SL/TP/liq/quantity when entry_fut (below) isn't available.
    entry_fut: the LIVE futures price at send time (see bot._price_scale_and_mismatches) - when
    present, this (not price_scale) anchors the displayed/sized entry/SL/TP/liq to the real
    futures price, basis included (see _futures_anchor). entry/sl/tp stay in spot terms and TP/SL
    hits are tracked against spot candles exactly as before - never used to change edge."""
    risk = 2.0 * atr
    s = 1 if side == 'LONG' else -1
    entry_time = t_open + timedelta(hours=1)
    deadline = entry_time + timedelta(hours=config.ENTRY_WINDOW_HOURS)
    return {'id': f'{sym}-{t_open:%Y%m%d%H}', 'symbol': sym, 'base': base, 'tick': tick, 'futures': futures,
            'side': side, 'signal_time': t_open.isoformat(), 'entry_time': entry_time.isoformat(),
            'entry': close, 'atr': atr, 'sl': close - s * risk,
            'tp': [close + s * k * risk for k in (1, 2, 3)], 'edge': edge,
            'hits': 0, 'remaining': 1.0, 'realized_R': 0.0, 'bars': 0, 'last_checked': t_open.isoformat(),
            'min_notional': min_notional, 'step_size': step_size, 'price_scale': price_scale or 1,
            'entry_fut': entry_fut, 'model_version': model_version,
            # user layer
            'user_status': 'pending', 'entry_deadline': deadline.isoformat(),
            'user_exit_price': None, 'user_exit_reason': None, 'user_R': None,
            'user_taken_at': None, 'user_closed_at': None,
            'message_id': None, 'message_text': None, 'msgs': {},
            'reminder_48h_sent': False}


def _futures_anchor(sig):
    """The displayed/sized entry, SL and TP1-3: anchored to the live futures price captured at
    signal time (sig['entry_fut']) rather than assumed from the spot close - SL/TP are
    entry_fut x (1 + the same % distance the spot levels have from the spot entry), so the real
    futures/spot basis (and any contract-size multiplier) is reflected exactly instead of assumed
    to be zero. Falls back to spot price x price_scale (no live futures price captured this
    cycle, e.g. the futures-price endpoint was down) - the previous, basis-less behavior.
    Returns (entry_disp, sl_disp, [tp1_disp, tp2_disp, tp3_disp])."""
    e = sig['entry']
    fut = sig.get('entry_fut')
    if fut:
        anchor = lambda p: fut * (1 + (p / e - 1))
        return fut, anchor(sig['sl']), [anchor(tp) for tp in sig['tp']]
    scale = sig.get('price_scale') or 1
    return e * scale, sig['sl'] * scale, [tp * scale for tp in sig['tp']]


def sizing(sig, balance=None):
    """qty is returned in FUTURES-CONTRACT units, sized against the futures-anchored entry/SL
    distance (see _futures_anchor - falls back to spot x price_scale with no live futures price),
    rounded to step_size in that same unit - matching how the exchange actually takes the order.
    notional/margin/liq are computed off that same anchored entry, so they match what the
    exchange will actually show; risk_usd stays the plain account-risk amount.
    balance: overrides config.ACCOUNT_BALANCE (e.g. the live Binance wallet balance) - omit for
    the previous, always-identical behavior."""
    e, sl = sig['entry'], sig['sl']
    dist = abs(e - sl)
    risk_usd = (balance if balance is not None else config.ACCOUNT_BALANCE) * config.RISK_PCT / 100
    e_disp, sl_disp, _ = _futures_anchor(sig)
    dist_disp = abs(e_disp - sl_disp)
    qty = risk_usd / dist_disp
    step = sig.get('step_size')
    if step and step > 0:
        rounded = math.floor(qty / step) * step
        if rounded > 0:
            qty = rounded
    notional = qty * e_disp
    margin = notional / config.LEVERAGE
    mm = config.MAINT_MARGIN / 100
    liq = e_disp * (1 - 1 / config.LEVERAGE + mm) if sig['side'] == 'LONG' else e_disp * (1 + 1 / config.LEVERAGE - mm)
    safe = (liq < sl_disp) if sig['side'] == 'LONG' else (liq > sl_disp)
    max_lev = int(1 / (dist / e + mm + 0.005))
    min_notional = sig.get('min_notional')
    tp2_too_small = bool(min_notional) and (qty / 2 * e_disp) < min_notional
    return dict(risk_usd=risk_usd, qty=qty, notional=notional, margin=margin, liq=liq, safe=safe, max_lev=max(1, max_lev),
                sl_pct=dist / e * 100, tp2_too_small=tp2_too_small)


def signal_message(sig, balance=None, balance_source=None):
    """balance/balance_source: the live Binance wallet balance and where it came from ('binance'/
    'env'), for sizing and the footer line - both omitted (the default) reproduces the previous
    message text exactly, byte for byte."""
    scale = sig.get('price_scale') or 1
    tick = sig['tick'] * scale if sig['tick'] else sig['tick']
    s = 1 if sig['side'] == 'LONG' else -1
    e = sig['entry']
    e_disp, sl_disp, tp_disp = _futures_anchor(sig)
    d = decimals(tick, e_disp)
    disp = lambda p: fmt(p, d)
    # pct is a ratio of two (unscaled, spot) prices - the same % distance the futures-anchored
    # SL/TP are built from, so it's correct whether or not entry_fut is set.
    pct = lambda p: f'{(p / e - 1) * 100 * s:+.2f}%'
    z = sizing(sig, balance)
    bal_disp = balance if balance is not None else config.ACCOUNT_BALANCE
    t_entry = datetime.fromisoformat(sig['entry_time'])
    expire = t_entry + timedelta(hours=MAX_HOLD)
    head = '🟢 <b>LONG</b>' if s == 1 else '🔴 <b>SHORT</b>'
    fut = sig.get('futures') or sig['symbol']
    unit = sig['base'] if scale == 1 else f'{int(scale)}{sig["base"]}'
    qty_d = 0 if z['qty'] >= 100 else (2 if z['qty'] >= 1 else 4)
    lines = [
        f"{head}  <b>{fut}</b>",
        f"🕐 شمعة الإشارة قفلت: {local(t_entry)}",
        '',
        f"💵 <b>الدخول:</b> <code>{disp(e_disp)}</code>  (سعر السوق دلوقتي)",
        f"🛑 <b>Stop Loss:</b> <code>{disp(sl_disp)}</code>  ({pct(sig['sl'])})",
        f"🎯 <b>TP1:</b> <code>{disp(tp_disp[0])}</code>  ({pct(sig['tp'][0])})  ← وصلها {config.HIT_TP1}% تاريخياً، متقفلش",
        f"🎯 <b>TP2:</b> <code>{disp(tp_disp[1])}</code>  ({pct(sig['tp'][1])})  ← اقفل 50%  ({config.HIT_TP2}%)",
        f"🎯 <b>TP3:</b> <code>{disp(tp_disp[2])}</code>  ({pct(sig['tp'][2])})  ← اقفل الباقي  ({config.HIT_TP3}%)",
        f"⌛ لو موصلتش لحد {local(expire)} اقفل اللي فاضل (48 ساعة)",
        '',
        f"⚙️ <b>الحجم</b> (رصيد {bal_disp:,.0f}$، مخاطرة {config.RISK_PCT}%، رافعة {config.LEVERAGE:g}x isolated):",
        f"• الكمية: <code>{z['qty']:,.{qty_d}f}</code> {unit}  =  {z['notional']:,.2f}$",
        f"• الهامش: <b>{z['margin']:,.2f}$</b>",
        f"• الخسارة لو ضرب الـ SL: {z['risk_usd']:,.2f}$",
        f"• التصفية التقريبية: {disp(z['liq'])} " + ('✅ أبعد من الـ SL' if z['safe'] else
                                                     f"⚠️ <b>أقرب من الـ SL! خلي الرافعة {z['max_lev']}x أو أقل</b>"),
    ]
    if z['tp2_too_small']:
        lines.append('⚠️ الصفقة صغيرة: مش هتقدر تقفل 50% عند TP2 — اقفل الكل عند TP2')
    if balance_source is not None:
        lines.append(f"💳 مصدر الرصيد: {'Binance (مباشر)' if balance_source == 'binance' else 'env (ثابت)'}")
    return '\n'.join(lines)


def update(sig, df):
    """df: closed 1H candles (time = open time, UTC naive). Returns a list of bot-layer events:
    {'kind': 'sl'|'tp1'|'tp2'|'tp3'|'time', 'price': float, 'text': str}. Same price logic/text as
    before; only the return shape changed so callers can gate Telegram sends on user_status and
    attach buttons to tp1/tp2 messages."""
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
            ev.append({'kind': 'sl', 'price': px,
                       'text': f"❌ <b>{sym}</b> ضرب الـ Stop Loss عند {fmt(px, d)}\nنتيجة الصفقة: <b>{sig['realized_R']:+.2f}R</b>"})
            break
        while sig['hits'] < 3:
            tp = sig['tp'][sig['hits']]
            if (s == 1 and hi >= tp) or (s == -1 and lo <= tp):
                sig['hits'] += 1
                k = sig['hits']
                if k == 1:
                    ev.append({'kind': 'tp1', 'price': tp,
                               'text': f"✅ <b>{sym}</b> وصل TP1 ({fmt(tp, d)}) +1R\nخليك ماسك الصفقة كاملة، والـ SL زي ما هو."})
                elif k == 2:
                    sig['realized_R'] += 0.5 * 2
                    sig['remaining'] = 0.5
                    ev.append({'kind': 'tp2', 'price': tp,
                               'text': f"✅✅ <b>{sym}</b> وصل TP2 ({fmt(tp, d)}) +2R\n<b>اقفل 50% دلوقتي</b>، وسيب الباقي لـ TP3."})
                else:
                    sig['realized_R'] += 0.5 * 3
                    sig['remaining'] = 0
                    sig['exit'] = 'TP3'
                    ev.append({'kind': 'tp3', 'price': tp,
                               'text': f"🏆 <b>{sym}</b> وصل TP3 ({fmt(tp, d)}) +3R\nالصفقة اتقفلت. النتيجة: <b>{sig['realized_R']:+.2f}R</b>"})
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
            ev.append({'kind': 'time', 'price': px,
                       'text': f"⌛ <b>{sym}</b> عدّت 48 ساعة. <b>اقفل اللي فاضل دلوقتي</b> (حوالي {fmt(px, d)})\nالنتيجة: <b>{sig['realized_R']:+.2f}R</b>"})
            break
    return ev


# ---- user layer (layer B) ----

def user_close_r(sig, exit_price):
    """R for a manual close at exit_price, crediting the 50% already banked at TP2 (+2R) if the
    bot layer had already reached TP2 before the user pressed close."""
    s = 1 if sig['side'] == 'LONG' else -1
    risk = abs(sig['entry'] - sig['sl'])
    r_now = s * (exit_price - sig['entry']) / risk
    if sig['hits'] >= 2:
        return 0.5 * 2 + 0.5 * r_now
    return r_now


def manual_close(sig, exit_price, reason):
    """reason: 'manual' (uses user_close_r), 'tp1' (fixed +1R), 'tp2' (fixed +2R)."""
    if reason == 'tp1':
        r = 1.0
    elif reason == 'tp2':
        r = 2.0
    else:
        r = user_close_r(sig, exit_price)
    sig['user_status'] = 'closed'
    sig['user_exit_price'] = exit_price
    sig['user_exit_reason'] = reason
    sig['user_R'] = r
    sig['user_closed_at'] = utcnow().isoformat()
    return r


def close_no_data(sig, price):
    """Bot layer: force-close a signal whose market data has been unavailable for too many
    consecutive cycles (delisted/unreachable coin), crediting the remaining R at `price` (the
    last known close). Same R math as the other terminal exits in update(); only the trigger
    (missing data instead of SL/TP/48h) is different."""
    s = 1 if sig['side'] == 'LONG' else -1
    r = s * (price - sig['entry']) / abs(sig['entry'] - sig['sl'])
    sig['realized_R'] += sig['remaining'] * r
    sig['remaining'] = 0
    sig['exit'] = 'NODATA'
    return sig['realized_R']


def auto_close_from_bot(sig, price, reason):
    """Mirrors the bot layer's own terminal exit (SL/TP3/48h) into the user layer, for a signal
    the user took but never manually exited. reason: 'bot_sl'/'bot_tp3'/'bot_time'. price may be
    None (e.g. the live-price fetch for the "already happened" note itself failed) - falls back
    to the last known close, then the entry, so user_exit_price is never left as None."""
    sig['user_status'] = 'closed'
    sig['user_exit_price'] = price if price is not None else sig.get('last_known_close', sig['entry'])
    sig['user_exit_reason'] = reason
    sig['user_R'] = sig['realized_R']
    sig['user_closed_at'] = utcnow().isoformat()


def expire_unanswered(sig):
    """A sent signal nobody answered take/skip before layer A's own terminal exit (SL/TP3/48h/
    no-data) fired first: there's no manual decision left to make, so resolve it to 'expired'
    (not 'closed' - the user never took a position) instead of leaving user_status stuck at
    'pending' forever (Finding A-2)."""
    sig['user_status'] = 'expired'


def find_taken(st, token):
    """Find an open signal with user_status == 'taken' matching a symbol/base/futures token
    (case-insensitive, USDT suffix optional), for the /close command."""
    token = token.strip().upper()
    for sig in st['open']:
        if status(sig) != 'taken':
            continue
        cands = {c for c in (sig['symbol'], sig['base'], sig.get('futures') or '') if c}
        cands |= {c[:-4] for c in cands if c.endswith('USDT')}
        if token in cands:
            return sig
    return None


def _filter_by_version(closed, include_version=None, exclude_version=None):
    """include_version: only signals stamped with that exact model_version (current model).
    exclude_version: every OTHER signal, including legacy ones with no model_version at all
    (sent before this feature existed) - so /stats can separate current-model results from
    everything older without losing that history."""
    if include_version is not None:
        return [c for c in closed if c.get('model_version') == include_version]
    if exclude_version is not None:
        return [c for c in closed if c.get('model_version') != exclude_version]
    return closed


def stats_text(st, days=None, include_version=None, exclude_version=None):
    """Layer A: every closed signal (taken, skipped or expired alike)."""
    closed = _filter_by_version(st['closed'], include_version, exclude_version)
    if days:
        cut = utcnow() - timedelta(days=days)
        closed = [c for c in closed if datetime.fromisoformat(c['last_checked']) >= cut]
    label = f'(آخر {days} يوم)' if days else '(من الأول)'
    if not closed:
        return f'📊 <b>كل إشارات البوت {label}</b>\nلسه مفيش صفقات اتقفلت.'
    R = [c['realized_R'] for c in closed]
    wins = sum(r > 0 for r in R)
    usd = sum(R) * config.ACCOUNT_BALANCE * config.RISK_PCT / 100
    return (f"📊 <b>كل إشارات البوت {label}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ بإعداداتك)")


def user_stats_text(st, days=None, include_version=None, exclude_version=None):
    """Layer B: only trades the user actually marked taken and that later closed. The $ total
    prefers each trade's real Binance USDT result (real_pnl_usdt, set by account_sync's auto-close
    - see Finding/feature 'account sync') where available, falling back to the R x account-size
    approximation for button-based trades exactly as before."""
    closed = [c for c in st['closed'] if status(c) == 'closed' and c.get('user_R') is not None]
    closed = _filter_by_version(closed, include_version, exclude_version)
    if days:
        cut = utcnow() - timedelta(days=days)
        closed = [c for c in closed if datetime.fromisoformat(c.get('user_closed_at') or c['last_checked']) >= cut]
    label = f'(آخر {days} يوم)' if days else '(من الأول)'
    if not closed:
        return f'👤 <b>صفقاتي {label}</b>\nلسه مفيش صفقات دخلتها وقفلت.'
    R = [c['user_R'] for c in closed]
    wins = sum(r > 0 for r in R)
    usd = sum(c['real_pnl_usdt'] if c.get('real_pnl_usdt') is not None
             else c['user_R'] * config.ACCOUNT_BALANCE * config.RISK_PCT / 100 for c in closed)
    n_real = sum(1 for c in closed if c.get('user_exit_reason') == 'binance')
    real_line = f"\nمن Binance مباشر: {n_real} | بالأزرار: {len(closed) - n_real}" if n_real else ''
    return (f"👤 <b>صفقاتي {label}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ بإعداداتك){real_line}")


# ---- daily report ----

def daily_report_text(st, day, model_version):
    """day: a local (TIMEZONE) date. Covers signals SENT that local day, their current
    user-decision breakdown, trades the user actually closed that local day (layer B, with R and
    $), and every taken trade still open right now.

    Bucketed by entry_time (effectively the real send time - the signal is actually sent at
    candle CLOSE, i.e. entry_time = signal_time + 1h), NOT signal_time (the candle's OPEN time,
    one hour EARLIER). A real incident: a signal whose candle opened just before local midnight
    (signal_time still "yesterday") but was actually sent just after local midnight (entry_time
    already "today") was bucketed into YESTERDAY's report by signal_time - silently missing from
    the day it was actually sent, undercounting that day's total."""
    all_sigs = st['open'] + st['closed']
    sent_today = [s for s in all_sigs if local_dt(s.get('entry_time') or s['signal_time']).date() == day]
    by_status = {'pending': 0, 'taken': 0, 'skipped': 0, 'expired': 0, 'closed': 0}
    for s in sent_today:
        by_status[status(s)] = by_status.get(status(s), 0) + 1
    taken_total = by_status['taken'] + by_status['closed']  # 'closed' trades were taken, then exited
    # sent_today == taken_total + skipped + expired + pending always (status() is a closed enum -
    # every signal is in exactly one of these 5 buckets) - shown explicitly so the numbers in the
    # report visibly add up, instead of 'pending' silently vanishing from the displayed line.

    closed_today = [c for c in st['closed'] if status(c) == 'closed' and c.get('user_R') is not None
                    and local_dt(c.get('user_closed_at') or c['last_checked']).date() == day]

    open_taken = [o for o in st['open'] if status(o) == 'taken']

    lines = [f"📅 <b>تقرير يومي</b> ({day.strftime('%a %d-%m-%Y')})",
             f"الموديل: {model_version}",
             '',
             f"📨 إشارات النهاردة: {len(sent_today)} | دخل: {taken_total} | "
             f"تخطى: {by_status['skipped']} | خلصت بدون رد: {by_status['expired']} | "
             f"لسه منتظر: {by_status['pending']}"]

    lines.append('')
    if closed_today:
        total_r = sum(c['user_R'] for c in closed_today)
        total_usd = total_r * config.ACCOUNT_BALANCE * config.RISK_PCT / 100
        lines.append(f"🏁 <b>صفقات قفلتها النهاردة</b> ({len(closed_today)}، المجموع {total_r:+.2f}R ≈ {total_usd:+,.2f}$)")
        for c in closed_today:
            usd = c['user_R'] * config.ACCOUNT_BALANCE * config.RISK_PCT / 100
            lines.append(f"• {c.get('futures') or c['symbol']} {c['side']} | {c['user_R']:+.2f}R ≈ {usd:+,.2f}$")
    else:
        lines.append('🏁 مفيش صفقات قفلتها النهاردة.')

    lines.append('')
    if open_taken:
        now = utcnow()
        lines.append(f"📂 <b>صفقات داخلها دلوقتي</b> ({len(open_taken)})")
        for o in open_taken:
            hrs = (now - datetime.fromisoformat(o['entry_time'])).total_seconds() / 3600
            lines.append(f"• {o.get('futures') or o['symbol']} {o['side']} | دخول {o['entry']:.6g} | "
                         f"أهداف اتحققت {o['hits']}/3 | {hrs:.1f} ساعة")
    else:
        lines.append('📂 مفيش صفقات داخلها دلوقتي.')

    return '\n'.join(lines)


# ---- performance guard ----

def recent_closed_by_version(st, model_version, window):
    """The most recent `window` closed signals (bot layer, ordered by when they closed) stamped
    with model_version, oldest first. May return fewer than `window` if not enough exist yet."""
    closed = _filter_by_version(st['closed'], include_version=model_version)
    closed = sorted(closed, key=lambda c: c['last_checked'])
    return closed[-window:]


def performance_guard_check(st, model_version, window, threshold):
    """Bot-layer performance guard: looks at the last `window` closed signals for the CURRENT
    model_version and returns (should_pause, avg_r, n). should_pause is True only once a full
    window's worth of closed signals exists and their average realized_R is below threshold -
    never on a partial window, so a brand-new model isn't judged on too little data."""
    recent = recent_closed_by_version(st, model_version, window)
    if len(recent) < window:
        return False, None, len(recent)
    avg_r = sum(c['realized_R'] for c in recent) / len(recent)
    return avg_r < threshold, avg_r, len(recent)
