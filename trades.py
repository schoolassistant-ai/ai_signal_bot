"""Signal bookkeeping: open signals, TP/SL/time tracking, results. Stored as JSON in DATA_DIR.

Two layers are tracked per signal:
  A) bot layer (virtual): price-based TP/SL/48h tracking, unchanged from the original logic.
     Every sent signal is tracked this way regardless of what the user does.
  B) user layer (real): user_status ('pending'/'taken'/'skipped'/'expired'/'closed'/'bot_live')
     plus user_exit_price/user_exit_reason/user_R/timestamps, reflecting what the user actually
     traded. 'bot_live' (set only by account_sync.py's phantom-close repair) is deliberately NOT
     'taken' - it marks a position the live execution engine itself executes and owns, which this
     layer must never claim as its own open or closed trade (no auto-take candidacy, no /status
     "taken" listing, no user_stats_text entry, no real_open_count contribution) - it only ever
     shows up via live_status, in the engine's own bookkeeping/views.
Old signals saved before this layer existed have no 'user_status' key; status() treats that as
'taken' (the only behavior that existed back then), so old open trades keep working unchanged.
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import config

log = logging.getLogger('trades')

LOCK = threading.Lock()
PATH = os.path.join(config.DATA_DIR, 'state.json')
TZ = ZoneInfo(config.TIMEZONE)
MAX_HOLD = 48

# ---- exit plans ----
# Which fraction of the position closes at which TP level (1-based), per plan. CURRENT is the
# plan this bot has always used (nothing at TP1, 50% at TP2, 50% at TP3) - every other plan is a
# new, user-selectable alternative. SL (2 ATR) and the 48h exit are identical for every plan.
EXIT_PLAN_LABELS = {'TP1': '🎯 TP1', 'TP2': '🎯 TP2', 'TP3': '🎯 TP3', 'CURRENT': '🎯 الحالية'}
EXIT_PLAN_LEGS = {
    'TP1': [(1, 1.0)],
    'TP2': [(1, 0.5), (2, 0.5)],
    'TP3': [(1, 1 / 3), (2, 1 / 3), (3, 1 / 3)],
    'CURRENT': [(2, 0.5), (3, 0.5)],
}
# Historical win% / avg R per plan (walk-forward backtest constants) - display-only, never used
# for any accounting math.
EXIT_PLAN_STATS = {'TP1': (54, 0.035), 'TP2': (44, 0.062), 'TP3': (43, 0.077), 'CURRENT': (41, 0.099)}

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


# T0.10: leaf lock serialising state.json writes (never acquires another lock, no network inside).
# Without it two saves (cycle thread + a Telegram handler) shared one '.tmp' path and could rename
# each other's half-written file away.
_SAVE_LOCK = threading.Lock()
SAVE_SERIALIZE_ATTEMPTS = 6


def _serialize(st):
    """json.dumps of the live STATE. Engines write signal fields WITHOUT trades.LOCK (T0.9), so a
    dict can change size mid-iteration -> RuntimeError. Serialising to a string first (nothing is
    written yet) makes a retry free and can never leave a torn file; each attempt is a fresh,
    consistent-enough pass (every signal is a complete dict at any instant)."""
    last = None
    for _ in range(SAVE_SERIALIZE_ATTEMPTS):
        try:
            return json.dumps(st, indent=1, default=str)
        except RuntimeError as e:  # 'dictionary changed size during iteration'
            last = e
            time.sleep(0.001)
    raise last


def save(st):
    tmp = PATH + '.tmp'
    with _SAVE_LOCK:
        data = _serialize(st)
        # AUDIT v3 / Layer 6: explicit close (via `with`) before the renames below.
        with open(tmp, 'w') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())                      # the bytes are on disk BEFORE the rename: a power loss can no longer leave a renamed-but-empty state.json
        if os.path.exists(PATH):
            try:
                os.replace(PATH, PATH + '.bak')
            except OSError as e:
                log.warning('rotating state.json.bak failed: %s', e)
        os.replace(tmp, PATH)


def mark_announced(sig, key):
    """Duplicate-message guard: True exactly once per (signal, key). `sig['announced']` is part of the persisted state, so a restart cannot
    announce the same event twice. The caller persists BEFORE it sends (at-most-once) and holds whatever lock protects `sig`."""
    ann = sig.setdefault('announced', {})
    if key in ann:
        return False
    ann[key] = utcnow().isoformat()
    return True


def decimals(tick, price):
    if tick and tick > 0:
        return max(0, int(round(-math.log10(tick))))
    if not price:
        return 2
    return max(2, 6 - int(math.floor(math.log10(abs(price)))))


def fmt(p, d):
    return f'{p:,.{d}f}'


def plain(x, sig=5):
    """A price or quantity as a plain decimal with ~`sig` significant digits - NEVER e-notation (3.34e-06 -> 0.00000334, 1e+06 -> 1000000). Trailing zeros are dropped."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return '؟'
    if x == 0 or not math.isfinite(x):
        return '0' if x == 0 else '؟'
    d = max(0, sig - 1 - int(math.floor(math.log10(abs(x)))))
    s = f'{x:.{d}f}'
    return s.rstrip('0').rstrip('.') if '.' in s else s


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


def exit_plan(sig):
    """Effective exit plan. Missing key (signals predating this feature) behaves as 'CURRENT' -
    the plan this bot always used before plans were selectable."""
    return sig.get('exit_plan') or 'CURRENT'


# ---- inline keyboards ----

def entry_keyboard(sid, plan='CURRENT'):
    """One '✅ دخلت' button per exit plan (sets that plan on take) plus '❌ مدخلتش'. `plan` marks
    which one is the signal's current default (cosmetic '●' prefix only - any button still works)."""
    def label(p):
        prefix = '● ' if p == plan else ''
        return f'{prefix}✅ دخلت {EXIT_PLAN_LABELS[p]}'
    return {'inline_keyboard': [
        [{'text': label('TP1'), 'callback_data': f'take_TP1:{sid}'}, {'text': label('TP2'), 'callback_data': f'take_TP2:{sid}'}],
        [{'text': label('TP3'), 'callback_data': f'take_TP3:{sid}'}, {'text': label('CURRENT'), 'callback_data': f'take_CURRENT:{sid}'}],
        [{'text': '❌ مدخلتش', 'callback_data': f'skip:{sid}'}]]}


def close_keyboard(sid):
    return {'inline_keyboard': [[{'text': '🚪 قفلت الصفقة', 'callback_data': f'close:{sid}'}]]}


def risk_pct(sig):
    """The RISK_PCT this trade was opened under (sig['risk_pct_at_entry']); a trade that predates the field (or a corrupt value)
    falls back to the current config.RISK_PCT - the previous behaviour. A later RISK_PCT change never re-scales a past trade's R->$."""
    v = sig.get('risk_pct_at_entry')
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0:
        return float(v)
    return config.RISK_PCT


P1_ROW_FIELDS = ('btc_ret24', 'btc_ret168', 'btc_d_ema200', 'xs_breadth_ema200', 'xs_mkt_ret24')    # the market-state columns of the candidate row (BTC trend, breadth)


def _num(x, nd=6):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def p1_context(row, side, close, atr, price_scale, entry_fut, vol24_spot, vol24_fut, thr, rank, edge_gap, open_signals):
    """A5 / P1 journal (config.JOURNAL_P1, default off): what the market and the book looked like at the moment a signal was created - ATR %, the model's probability and margin over its
    threshold, the edge rank and its gap to the next candidate, same-direction exposure, BTC trend and breadth, futures/spot 24 h volume, futures-vs-spot basis. RECORD-ONLY: stored as
    sig['p1'], never read by any trading decision. Pure (no network, no state); every missing / non-finite input becomes None."""
    edge = _num(getattr(row, 'edge', None))
    same = [o for o in open_signals if o.get('side') == side]
    basis = (entry_fut / (close * (price_scale or 1)) - 1) * 100 if entry_fut and close else None
    out = {'atr_pct': _num(atr / close * 100, 4) if close else None,
           'p_side': _num(getattr(row, 'pL' if side == 'LONG' else 'pS', None)), 'thr_side': _num(thr), 'edge': edge,
           'edge_rank': rank, 'edge_gap_next': _num(edge_gap),
           'same_dir_live': sum(1 for o in same if o.get('live_status') in ('entering', 'open')),
           'same_dir_signals': sum(1 for o in same if status(o) in ('pending', 'taken')),
           'basis_pct': _num(basis, 4), 'vol24_spot_usd': _num(vol24_spot, 0), 'vol24_fut_usd': _num(vol24_fut, 0)}
    for f in P1_ROW_FIELDS:
        out[f] = _num(getattr(row, f, None))
    return out


def new_signal(sym, base, tick, side, t_open, close, atr, edge, futures, min_notional=None, step_size=None,
               price_scale=1, model_version=None, entry_fut=None, exit_plan=None):
    """t_open: open time (UTC, naive) of the signal candle. Entry = its close (= next candle open).
    min_notional/step_size: the futures symbol's exchange limits (if known), used only to size the
    displayed quantity realistically and warn if a 50%-at-TP2 partial close would be too small.
    price_scale: futures_price/spot_price rounded to 1/1000/1000000 (e.g. 1000PEPEUSDT) - fallback
    multiplier for the DISPLAYED entry/SL/TP/liq/quantity when entry_fut (below) isn't available.
    entry_fut: the LIVE futures price at send time (see bot._price_scale_and_mismatches) - when
    present, this (not price_scale) anchors the displayed/sized entry/SL/TP/liq to the real
    futures price, basis included (see _futures_anchor). entry/sl/tp stay in spot terms and TP/SL
    hits are tracked against spot candles exactly as before - never used to change edge.
    exit_plan: one of EXIT_PLAN_LEGS' keys (defaults to config.DEFAULT_EXIT_PLAN) - governs how
    much closes at each TP for the user layer and (if executed) the order-execution engines; the
    bot-wide model-evaluation layer (realized_R/hits/remaining below) always behaves like CURRENT,
    unaffected by this choice."""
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
            'exit_plan': exit_plan or config.DEFAULT_EXIT_PLAN,
            'risk_pct_at_entry': config.RISK_PCT,
            # user layer
            'user_status': 'pending', 'entry_deadline': deadline.isoformat(),
            'user_exit_price': None, 'user_exit_reason': None, 'user_R': None,
            'user_taken_at': None, 'user_closed_at': None,
            'user_banked_R': 0.0, 'user_banked_frac': 0.0, 'user_plan_legs_done': [],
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


def display_price(sig, p):
    """A11: a SPOT-scale price (sig['entry'], sl, tp, last_known_close, a candle price) as the price of the FUTURES contract the message names. Only 1000x / 1,000,000x contracts
    (sig['price_scale'] != 1, e.g. 1000PEPEUSDT) are converted - anchored to the live futures price captured at signal time (entry_fut) like the signal card, else spot x price_scale.
    An ordinary symbol (scale 1) is returned unchanged, so its messages stay byte-identical. None stays None."""
    scale = sig.get('price_scale') or 1
    if p is None or scale == 1:
        return p
    e, fut = sig.get('entry'), sig.get('entry_fut')
    return fut * (p / e) if (fut and e) else p * scale


def spot_price(sig, p):
    """A12: the inverse of display_price - a FUTURES-contract price (what Binance and the messages show for a 1000x / 1,000,000x symbol) as the SPOT-scale price that sig['entry'], sl and
    tp use. Scale 1 (an ordinary symbol) and None are returned unchanged."""
    scale = sig.get('price_scale') or 1
    if p is None or scale == 1:
        return p
    e, fut = sig.get('entry'), sig.get('entry_fut')
    return e * (p / fut) if (fut and e) else p / scale


def display_decimals(sig):
    """Decimals for display_price() values (scale 1: exactly decimals(tick, entry), as before)."""
    scale = sig.get('price_scale') or 1
    if scale == 1:
        return decimals(sig['tick'], sig['entry'])
    return decimals(sig['tick'] * scale if sig.get('tick') else sig.get('tick'), display_price(sig, sig['entry']))


def sizing(sig, balance=None, risk_scale=1.0, leverage=None):
    """qty is returned in FUTURES-CONTRACT units, sized against the futures-anchored entry/SL
    distance (see _futures_anchor - falls back to spot x price_scale with no live futures price),
    rounded to step_size in that same unit - matching how the exchange actually takes the order.
    notional/margin/liq are computed off that same anchored entry, so they match what the
    exchange will actually show; risk_usd stays the plain account-risk amount.
    balance: overrides config.ACCOUNT_BALANCE (e.g. the live Binance wallet balance) - omit for
    the previous, always-identical behavior.
    risk_scale: T2.2 - multiplies the risk amount (0.5 for the same-direction half-size rule); 1.0 = the unchanged behaviour.
    leverage: QA #16 - the leverage margin / liquidation are computed at (the signal card passes the SL-safe one); None = config.LEVERAGE, the unchanged behaviour."""
    e, sl = sig['entry'], sig['sl']
    dist = abs(e - sl)
    risk_pct = config.RISK_PCT                                   # read ONCE: the % this sizing used is returned (QA #13) and stored as risk_pct_at_entry
    risk_usd = (balance if balance is not None else config.ACCOUNT_BALANCE) * risk_pct / 100 * risk_scale
    e_disp, sl_disp, _ = _futures_anchor(sig)
    dist_disp = abs(e_disp - sl_disp)
    qty = risk_usd / dist_disp
    step = sig.get('step_size')
    if step and step > 0:
        rounded = math.floor(qty / step) * step
        if rounded > 0:
            qty = rounded
    notional = qty * e_disp
    lev = float(leverage) if leverage else config.LEVERAGE
    margin = notional / lev
    mm = config.MAINT_MARGIN / 100
    liq = e_disp * (1 - 1 / lev + mm) if sig['side'] == 'LONG' else e_disp * (1 + 1 / lev - mm)
    safe = (liq < sl_disp) if sig['side'] == 'LONG' else (liq > sl_disp)
    max_lev = int(1 / (dist / e + mm + 0.005))
    min_notional = sig.get('min_notional')
    tp2_too_small = bool(min_notional) and (qty / 2 * e_disp) < min_notional
    return dict(risk_usd=risk_usd, qty=qty, notional=notional, margin=margin, liq=liq, safe=safe, max_lev=max(1, max_lev),
                sl_pct=dist / e * 100, tp2_too_small=tp2_too_small, risk_pct=risk_pct)


def _plan_leg_fraction(plan, tp_n):
    """The fraction of the position `plan` closes at TP level `tp_n` (1-based) - 0.0 if that
    plan has nothing at that level."""
    return next((frac for n, frac in EXIT_PLAN_LEGS[plan] if n == tp_n), 0.0)


def target_name(plan, tp_n):
    """A14 (display text only): the name of TP`tp_n` in the order the bot actually CLOSES the plan's legs - 'هدف 1', 'هدف 2' (only legs that close something are numbered;
    CURRENT = TP2 -> 'هدف 1', TP3 -> 'هدف 2'). A plan with a single leg calls it 'الهدف'. A level the plan does not close at keeps its plain name (TPn). Internal
    names (plan keys, order ids, log lines) are never touched."""
    legs = EXIT_PLAN_LEGS.get(plan) or []
    ns = [n for n, _ in legs]
    if tp_n not in ns:
        return f'TP{tp_n}'
    return 'الهدف' if len(ns) == 1 else f'هدف {ns.index(tp_n) + 1}'


def _plan_tp_clause(plan, tp_n, hit_pct):
    """The trailing clause for TP`tp_n`'s line, driven by the signal's chosen plan: what
    fraction closes here (or 'nothing, keep holding') plus the historical hit-rate."""
    frac = _plan_leg_fraction(plan, tp_n)
    if frac <= 0:
        return f'← مفيش قفل هنا (خطة {EXIT_PLAN_LABELS[plan]})، هولد كامل — وصلها {hit_pct}% تاريخياً (داخل العينة)'
    pct_txt = '100%' if frac >= 1.0 - 1e-9 else f'{frac * 100:.0f}%'
    return f'← اقفل {pct_txt}  ({hit_pct}% داخل العينة)'


def _plans_stats_line(plan):
    parts = [f"{EXIT_PLAN_LABELS[p].split()[-1]} {win}%/{r:+.3f}R" for p, (win, r) in EXIT_PLAN_STATS.items()]
    return f"📋 الخطط (أرقام داخل العينة): {' | '.join(parts)}  (مفعّلة: {EXIT_PLAN_LABELS[plan]})"


EXIT_LEG_TOL_R = 0.6          # a closing fill within this many R of a target level (+1/+2/+3 R, SL -1 R) is that leg
EXIT_DUST_FRAC = 0.02         # a closing remainder below this share of the position is not shown as a leg of its own


def classify_exit(sig, closing_fills, entry_px, close_reason=None):
    """The real exit of a trade as legs: [{'label': 'TP1'|'TP2'|'TP3'|'SL'|'TIME'|'PANIC'|'OTHER', 'frac': share of the position, 'r': the leg's price in R, 'px', 'qty'}] and the
    overall reason. Pure: closing_fills = [{'price','qty','time'}] of the fills that REDUCED the position (any order); consecutive fills within 3 s are one leg.
    A fill is matched to the nearest of SL (-1 R) / TP1..3 (+1..+3 R) by its R measured from the real entry over the signal's own risk distance; the last leg of a trade the
    48 h routine closed is 'TIME'; a panic close is 'PANIC'. frac is of the total closed quantity (a dust remainder is merged away, not shown)."""
    e_disp, sl_disp, _ = _futures_anchor(sig)
    dist = abs(e_disp - sl_disp)
    s = 1 if sig['side'] == 'LONG' else -1
    fills = sorted(({'price': float(f['price']), 'qty': float(f['qty']), 'time': int(f.get('time', 0))} for f in closing_fills), key=lambda f: f['time'])
    legs = []
    for f in fills:
        if legs and f['time'] - legs[-1]['t1'] <= 3000:
            g = legs[-1]
            g['px'] = (g['px'] * g['qty'] + f['price'] * f['qty']) / (g['qty'] + f['qty'])
            g['qty'] += f['qty']
            g['t1'] = f['time']
        else:
            legs.append({'px': f['price'], 'qty': f['qty'], 't1': f['time']})
    total = sum(g['qty'] for g in legs)
    if not legs or total <= 0 or dist <= 0 or not entry_px:
        return [], None
    out = []
    for i, g in enumerate(legs):
        r = s * (g['px'] - entry_px) / dist
        frac = g['qty'] / total
        if frac < EXIT_DUST_FRAC:
            continue
        if close_reason == 'panic':
            label = 'PANIC'
        elif close_reason == 'time' and i == len(legs) - 1:
            label = 'TIME'
        elif close_reason == 'manual' and i == len(legs) - 1:
            label = 'MANUAL'                                   # A1/F2: the owner closed it from Telegram (the last leg only: earlier legs were TP/SL fills)
        else:
            label, gap = min((('SL', abs(r + 1.0)), ('TP1', abs(r - 1.0)), ('TP2', abs(r - 2.0)), ('TP3', abs(r - 3.0))), key=lambda x: x[1])
            if gap > EXIT_LEG_TOL_R:
                label = 'OTHER'
        out.append({'label': label, 'frac': frac, 'r': r, 'px': g['px'], 'qty': g['qty']})
    if not out:
        return [], None
    labels = [l['label'] for l in out]
    if 'PANIC' in labels:
        reason = 'PANIC'
    elif all(x == 'SL' for x in labels):
        reason = 'SL'
    elif 'MANUAL' in labels and not any(x.startswith('TP') for x in labels):
        reason = 'MANUAL'
    elif 'TIME' in labels and not any(x.startswith('TP') for x in labels):
        reason = 'TIME'
    elif any(x.startswith('TP') for x in labels):
        reason = max(x for x in labels if x.startswith('TP')) if 'TIME' not in labels and 'MANUAL' not in labels else ('TP+MANUAL' if 'MANUAL' in labels else 'TP+TIME')
    else:
        reason = 'OTHER'
    return out, reason


def _frac_word(frac):
    if frac >= 0.97:
        return 'كل الصفقة'
    if 0.40 <= frac <= 0.60:
        return 'نص'
    if 0.28 <= frac <= 0.40:
        return 'تلت'
    return f'{frac * 100:.0f}%'


_LEG_NOMINAL_R = {'TP1': 1, 'TP2': 2, 'TP3': 3}


def exit_summary_text(legs, reason, plan=None):
    """'✅ هدف 1 (نص، +2R) + هدف 2 (نص، +3R)' (plan given: A14 names by closing order; without a plan the old 'TP2 (نص، +2R)') / '🛑 SL (كل الصفقة، -1.1R)' / '⌛ 48 ساعة' - the REAL exit legs of a closed trade, '' when unknown."""
    if not legs:
        return ''
    parts = []
    for l in legs:
        if l['label'] in _LEG_NOMINAL_R:
            name = target_name(plan, int(l['label'][2:])) if plan else l['label']
            parts.append(f"{name} ({_frac_word(l['frac'])}، +{_LEG_NOMINAL_R[l['label']]}R)")
        elif l['label'] == 'SL':
            parts.append(f"SL ({_frac_word(l['frac'])}، {l['r']:+.1f}R)")
        elif l['label'] == 'TIME':
            parts.append(f"48 ساعة ({_frac_word(l['frac'])}، {l['r']:+.1f}R)")
        elif l['label'] == 'PANIC':
            parts.append(f"قفل طوارئ ({_frac_word(l['frac'])}، {l['r']:+.1f}R)")
        elif l['label'] == 'MANUAL':
            parts.append(f"قفل يدوي ({_frac_word(l['frac'])}، {l['r']:+.1f}R)")
        else:
            parts.append(f"خروج ({_frac_word(l['frac'])}، {l['r']:+.1f}R)")
    icon = {'SL': '🛑', 'TIME': '⌛', 'PANIC': '🚨', 'OTHER': 'ℹ️', 'MANUAL': '🚪', 'TP+MANUAL': '🚪'}.get(reason, '✅')
    return f"{icon} " + ' + '.join(parts)


_LEG_WORDS = {1: ['كل الصفقة'], 2: ['نص الصفقة', 'النص التاني'], 3: ['تلت الصفقة', 'التلت التاني', 'التلت الأخير']}


def _auto_signal_message(sig, head, fut, t_entry, expire, disp, pct, z, bal_disp, unit, qty_d, e_disp, sl_disp, tp_disp, plan, balance_source):
    card_lev = min(float(config.LEVERAGE), float(z['max_lev']))             # QA #16: the SL-safe leverage (z was sized at it by signal_message)
    legs = EXIT_PLAN_LEGS[plan]
    words = _LEG_WORDS.get(len(legs), [f'{f * 100:.0f}%' for _, f in legs])
    lines = [f"{head}  <b>{fut}</b>",
             f"🕐 شمعة الإشارة قفلت: {local(t_entry)}",
             '',
             f"💵 <b>الدخول:</b> <code>{disp(e_disp)}</code>  (سعر السوق دلوقتي)",
             f"🛑 <b>Stop Loss:</b> <code>{disp(sl_disp)}</code>  ({pct(sig['sl'])})"]
    for (n, _frac), word in zip(legs, words):
        lines.append(f"🎯 <b>{target_name(plan, n)}:</b> <code>{disp(tp_disp[n - 1])}</code>  ({pct(sig['tp'][n - 1])}، +{n}R)  ← {word}")
    lines += [f"⌛ لو موصلتش لحد {local(expire)} هقفلها تلقائي (48 ساعة)",
              '',
              f"⚙️ <b>الحجم</b> (رصيد {bal_disp:,.0f}$، مخاطرة {config.RISK_PCT}%، رافعة {card_lev:g}x isolated):",
              f"• الكمية: <code>{z['qty']:,.{qty_d}f}</code> {unit}  =  {z['notional']:,.2f}$",
              f"• الهامش: <b>{z['margin']:,.2f}$</b>",
              f"• الخسارة لو ضرب الـ SL: {z['risk_usd']:,.2f}$",
              f"• التصفية التقريبية: {disp(z['liq'])} " + ('✅ أبعد من الـ SL' if z['safe'] else
                                                           f"⚠️ <b>أقرب من الـ SL! خلي الرافعة {z['max_lev']}x أو أقل</b>")]
    if z['tp2_too_small'] and len(legs) > 1:
        lines.append('⚠️ الصفقة صغيرة: هتتقفل كلها عند أول هدف')
    if balance_source is not None:
        lines.append(f"💳 مصدر الرصيد: {'Binance (مباشر)' if balance_source == 'binance' else 'env (ثابت)'}")
    return '\n'.join(lines)


def signal_message(sig, balance=None, balance_source=None, auto=False):
    """balance/balance_source: the live Binance wallet balance and where it came from ('binance'/
    'env'), for sizing and the footer line - both omitted (the default) reproduces the previous
    message text exactly, byte for byte. auto=True (AUTO mode only): the card describes the REAL trade the bot is about to place - only the legs of the signal's own exit
    plan, no 'close 50%' / 'hold everything' / unused TP3 / plan-statistics lines."""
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
    card_lev = min(float(config.LEVERAGE), float(z['max_lev']))             # QA #16: the leverage the engine really uses (SL-safe)
    if card_lev < float(config.LEVERAGE):
        z = sizing(sig, balance, leverage=card_lev)
    bal_disp = balance if balance is not None else config.ACCOUNT_BALANCE
    t_entry = datetime.fromisoformat(sig['entry_time'])
    expire = t_entry + timedelta(hours=MAX_HOLD)
    head = '🟢 <b>LONG</b>' if s == 1 else '🔴 <b>SHORT</b>'
    fut = sig.get('futures') or sig['symbol']
    unit = sig['base'] if scale == 1 else f'{int(scale)}{sig["base"]}'
    qty_d = 0 if z['qty'] >= 100 else (2 if z['qty'] >= 1 else 4)
    plan = exit_plan(sig)
    if auto:
        return _auto_signal_message(sig, head, fut, t_entry, expire, disp, pct, z, bal_disp, unit, qty_d, e_disp, sl_disp, tp_disp, plan, balance_source)
    lines = [
        f"{head}  <b>{fut}</b>",
        f"🕐 شمعة الإشارة قفلت: {local(t_entry)}",
        '',
        f"💵 <b>الدخول:</b> <code>{disp(e_disp)}</code>  (سعر السوق دلوقتي)",
        f"🛑 <b>Stop Loss:</b> <code>{disp(sl_disp)}</code>  ({pct(sig['sl'])})",
        f"🎯 <b>TP1:</b> <code>{disp(tp_disp[0])}</code>  ({pct(sig['tp'][0])})  {_plan_tp_clause(plan, 1, config.HIT_TP1)}",
        f"🎯 <b>TP2:</b> <code>{disp(tp_disp[1])}</code>  ({pct(sig['tp'][1])})  {_plan_tp_clause(plan, 2, config.HIT_TP2)}",
        f"🎯 <b>TP3:</b> <code>{disp(tp_disp[2])}</code>  ({pct(sig['tp'][2])})  {_plan_tp_clause(plan, 3, config.HIT_TP3)}",
        f"⌛ لو موصلتش لحد {local(expire)} اقفل اللي فاضل (48 ساعة)",
        _plans_stats_line(plan),
        '',
        f"⚙️ <b>الحجم</b> (رصيد {bal_disp:,.0f}$، مخاطرة {config.RISK_PCT}%، رافعة {card_lev:g}x isolated):",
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
    d = display_decimals(sig)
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
                       'text': f"❌ <b>{sym}</b> ضرب الـ Stop Loss عند {fmt(display_price(sig, px), d)}\nنتيجة الصفقة: <b>{sig['realized_R']:+.2f}R</b>"})
            break
        while sig['hits'] < 3:
            tp = sig['tp'][sig['hits']]
            if (s == 1 and hi >= tp) or (s == -1 and lo <= tp):
                sig['hits'] += 1
                k = sig['hits']
                if k == 1:
                    ev.append({'kind': 'tp1', 'price': tp,
                               'text': f"✅ <b>{sym}</b> وصل TP1 ({fmt(display_price(sig, tp), d)}) +1R\nخليك ماسك الصفقة كاملة، والـ SL زي ما هو."})
                elif k == 2:
                    sig['realized_R'] += 0.5 * 2
                    sig['remaining'] = 0.5
                    ev.append({'kind': 'tp2', 'price': tp,
                               'text': f"✅✅ <b>{sym}</b> وصل TP2 ({fmt(display_price(sig, tp), d)}) +2R\n<b>اقفل 50% دلوقتي</b>، وسيب الباقي لـ TP3."})
                else:
                    sig['realized_R'] += 0.5 * 3
                    sig['remaining'] = 0
                    sig['exit'] = 'TP3'
                    ev.append({'kind': 'tp3', 'price': tp,
                               'text': f"🏆 <b>{sym}</b> وصل TP3 ({fmt(display_price(sig, tp), d)}) +3R\nالصفقة اتقفلت. النتيجة: <b>{sig['realized_R']:+.2f}R</b>"})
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
                       'text': f"⌛ <b>{sym}</b> عدّت 48 ساعة. <b>اقفل اللي فاضل دلوقتي</b> (حوالي {fmt(display_price(sig, px), d)})\nالنتيجة: <b>{sig['realized_R']:+.2f}R</b>"})
            break
    return ev


# ---- user layer (layer B) ----

def user_close_r(sig, exit_price):
    """R for a manual/plan-driven close at exit_price, crediting whatever fraction the signal's
    chosen exit_plan has already banked (user_banked_R/user_banked_frac - see apply_plan_leg)
    against the remaining, still-open fraction at exit_price.
    Legacy signals (predate per-plan banking - no 'user_plan_legs_done' key at all) fall back to
    the original hits>=2 special case unchanged, since they never populated user_banked_*."""
    s = 1 if sig['side'] == 'LONG' else -1
    risk = abs(sig['entry'] - sig['sl'])
    r_now = s * (exit_price - sig['entry']) / risk
    if 'user_plan_legs_done' not in sig:
        if sig['hits'] >= 2:
            return 0.5 * 2 + 0.5 * r_now
        return r_now
    banked_R = sig.get('user_banked_R', 0.0)
    banked_frac = sig.get('user_banked_frac', 0.0)
    return banked_R + (1.0 - banked_frac) * r_now


def apply_plan_leg(sig, tp_n):
    """Called from the bot-layer event loop (run_cycle) when price touches TP`tp_n` (1/2/3) for a
    signal with user_status=='taken'. Banks whatever fraction the signal's CHOSEN exit_plan closes
    at this level (independent of the bot layer's own, always-CURRENT-shaped realized_R/hits -
    see trades.update(), unaffected by this function) and auto-closes the user layer the instant
    the plan has nothing left open. Idempotent (tp_n recorded in user_plan_legs_done).
    Real Binance positions (sig['real_entry_price'] set by account_sync's auto-take/auto-close -
    see account_sync.py) are NEVER touched here: once a signal is matched to a real position,
    account_sync._finish_binance_close is the sole authority for when it closes and for how much,
    driven by the position actually going flat on Binance - not by a candle touching a TP price.
    Returns True if this call closed the trade (caller should edit the message/clear buttons),
    False otherwise (nothing to bank, already banked, or a real-position signal)."""
    if sig.get('real_entry_price') is not None:
        return False
    frac = _plan_leg_fraction(exit_plan(sig), tp_n)
    if frac <= 0:
        return False
    done = sig.setdefault('user_plan_legs_done', [])
    if tp_n in done:
        return False
    done.append(tp_n)
    sig['user_banked_R'] = sig.get('user_banked_R', 0.0) + frac * tp_n
    sig['user_banked_frac'] = sig.get('user_banked_frac', 0.0) + frac
    if sig['user_banked_frac'] >= 1.0 - 1e-9:
        sig['user_status'] = 'closed'
        sig['user_exit_price'] = sig['tp'][tp_n - 1]
        sig['user_exit_reason'] = f'plan_tp{tp_n}'
        sig['user_R'] = sig['user_banked_R']
        sig['user_closed_at'] = utcnow().isoformat()
        return True
    return False


def manual_close(sig, exit_price, reason='manual'):
    """Closes the user layer right now at exit_price, crediting whatever the chosen plan has
    already banked (see user_close_r) against the remaining fraction. `reason` is just a label
    stored on the signal ('manual' for /close and the standing close button).
    exit_price is the FUTURES-contract price (bot._position_price / what the user typed); for a 1000x symbol it is converted to the spot scale of sig['entry'] first
    (A12, MANUAL_CLOSE_SPOT_SCALE) - without it a 0.0036 spot entry against a 3.6 futures price read as ~+1000x the real R."""
    if config.MANUAL_CLOSE_SPOT_SCALE:
        exit_price = spot_price(sig, exit_price)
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
    to the last known close, then the entry, so user_exit_price is never left as None.
    user_R uses user_close_r (the signal's own banked plan progress + this exit price) rather
    than copying the bot layer's realized_R directly - the bot layer is always CURRENT-shaped
    (trades.update()), while the user's actual banked progress depends on their chosen plan; for
    plan=='CURRENT' (or a legacy signal) the two agree exactly, by construction."""
    effective_price = price if price is not None else sig.get('last_known_close', sig['entry'])
    sig['user_status'] = 'closed'
    sig['user_exit_price'] = effective_price
    sig['user_exit_reason'] = reason
    sig['user_R'] = user_close_r(sig, effective_price)
    sig['user_closed_at'] = utcnow().isoformat()


def expire_unanswered(sig):
    """A sent signal nobody answered take/skip before layer A's own terminal exit (SL/TP3/48h/
    no-data) fired first: there's no manual decision left to make, so resolve it to 'expired'
    (not 'closed' - the user never took a position) instead of leaving user_status stuck at
    'pending' forever (Finding A-2)."""
    sig['user_status'] = 'expired'


def _token_candidates(sig):
    cands = {c for c in (sig['symbol'], sig['base'], sig.get('futures') or '') if c}
    cands |= {c[:-4] for c in cands if c.endswith('USDT')}
    return cands


def find_taken(st, token):
    """Find an open signal with user_status == 'taken' matching a symbol/base/futures token
    (case-insensitive, USDT suffix optional), for the /close command."""
    token = token.strip().upper()
    for sig in st['open']:
        if status(sig) != 'taken':
            continue
        if token in _token_candidates(sig):
            return sig
    return None


def find_live_open(st, token):
    """The signal with a REAL live position (live_status 'open' or 'entering', tracked in open or closed) matching a symbol/base/futures token - for /close, which must never claim a
    close of such a position (A1/F2). None when there is none."""
    token = token.strip().upper()
    for sig in st['open'] + st['closed']:
        if sig.get('live_status') in ('open', 'entering') and token in _token_candidates(sig):
            return sig
    return None


def find_open_for_plan(st, token):
    """Find an open signal matching a symbol/base/futures token that is "real" in some sense -
    taken (layer B) OR already has an open testnet/live engine position - for the /plan command.
    Broader than find_taken: an AUTO-mode signal can have a real open position before the user
    ever presses take/skip at all (execution.live_on_signal_sent fires at send time, independent
    of the take/skip buttons), so find_taken alone would miss it."""
    token = token.strip().upper()
    for sig in st['open']:
        if not (status(sig) == 'taken' or sig.get('exec_status') == 'open' or sig.get('live_status') == 'open'):
            continue
        if token in _token_candidates(sig):
            return sig
    return None


def symbol_claimed_by_engine(st, fsym, field_prefix):
    """True if any signal (scanning BOTH open and closed - the bot layer's own candle-based close
    and an execution engine's real settlement happen independently and can land on different
    cycles; a bot-layer close with the real exchange position still open is normal, not a bug -
    see execution.py's own _tracked_open docstring) has THIS SPECIFIC execution engine
    (field_prefix: 'exec' for testnet, 'live' for live - never both at once) currently entering
    or holding a real position on fsym. Used by bot.py's candidate filter so a NEW signal is
    never even created for a symbol some OTHER signal already owns on THAT SAME real exchange -
    the other half of this defense is execution._execute_entry's own ownership-checked adopt
    guard, for the position-already-exists-at-entry-time case this can't catch (the symbol
    becomes occupied AFTER this check but before the entry call actually lands).

    Deliberately checks ONLY field_prefix's own status field, never the other engine's -
    testnet and live are separate real-money accounts/positions, tracked completely
    independently (see execution._TESTNET_CTX/_LIVE_CTX). Checking both used to mean a signal's
    OWN just-opened testnet position (exec_status='open', set moments earlier at send time)
    made this return True when checking the SAME signal's live attempt right after - a signal
    blocking itself, and any testnet-open signal blocking an unrelated symbol's live entry (or
    vice versa) - found via the long-run simulation showing ~85% of live entries skipped as
    'symbol_occupied', nowhere close to plausible for 48h max holds."""
    field = f'{field_prefix}_status'
    for sig in st['open'] + st['closed']:
        if (sig.get('futures') or sig['symbol']) != fsym:
            continue
        if sig.get(field) in ('entering', 'open'):
            return True
    return False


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
    usd = sum(c['realized_R'] * risk_pct(c) for c in closed) * config.ACCOUNT_BALANCE / 100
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
             else c['user_R'] * config.ACCOUNT_BALANCE * risk_pct(c) / 100 for c in closed)
    n_real = sum(1 for c in closed if c.get('user_exit_reason') == 'binance')
    real_line = f"\nمن Binance مباشر: {n_real} | بالأزرار: {len(closed) - n_real}" if n_real else ''
    return (f"👤 <b>صفقاتي {label}</b>\n"
            f"صفقات: {len(R)} | كسبانة: {wins} ({wins / len(R) * 100:.0f}%)\n"
            f"متوسط الصفقة: {sum(R) / len(R):+.3f}R | المجموع: <b>{sum(R):+.2f}R</b> (≈ {usd:+,.2f}$ بإعداداتك){real_line}")


def stats_by_plan_text(closed):
    """One line per exit plan among `closed` trades (the same user_stats_text-eligible list:
    closed, status=='closed', user_R not None) - count/win%/avg R, skipping any plan with zero
    trades. Legacy signals (predate per-plan tracking) group under exit_plan()'s 'CURRENT'
    default, same as everywhere else. None if `closed` is empty or every plan is empty."""
    if not closed:
        return None
    lines = ['📊 <b>حسب الخطة</b>']
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        group = [c for c in closed if exit_plan(c) == plan]
        if not group:
            continue
        R = [c['user_R'] for c in group]
        wins = sum(r > 0 for r in R)
        lines.append(f"{EXIT_PLAN_LABELS[plan]}: {len(R)} صفقة | كسبانة {wins} ({wins / len(R) * 100:.0f}%) | "
                     f"متوسط {sum(R) / len(R):+.3f}R")
    return '\n'.join(lines) if len(lines) > 1 else None


# ---- daily report ----

DAILY_LIVE_LINES_MAX = 30


def _live_and_tracker_lines(all_sigs, day):
    """The top of the daily report: the REAL live result of the local day first (count, R, $ - $ only from Binance income, an estimate stays out of
    the dollar total), then the tracker line, labelled as hypothetical (no execution behind it)."""
    out = []
    if any(s.get('live_status') for s in all_sigs):
        live = [s for s in all_sigs if s.get('live_status') == 'closed' and s.get('live_closed_at') and s.get('live_realized_R') is not None
                and local_dt(s['live_closed_at']).date() == day]
        live.sort(key=lambda s: s['live_closed_at'])
        if live:
            def is_real(s):
                return s.get('live_pnl_source') == 'binance' and s.get('live_realized_pnl_usdt') is not None
            real = [s for s in live if is_real(s)]
            total_r = sum(s['live_realized_R'] for s in live)
            total_usd = sum(s['live_realized_pnl_usdt'] for s in real)
            head = f"🤖 <b>لايف - النتيجة الحقيقية</b> ({len(live)} صفقة): {total_r:+.2f}R | {total_usd:+,.2f}$"
            if len(real) < len(live):
                head += f" (منها {len(live) - len(real)} قيد التأكيد - مش داخلة في الـ$)"
            out.append(head)
            for s in live[:DAILY_LIVE_LINES_MAX]:
                usd = f"{s['live_realized_pnl_usdt']:+,.2f}$" if is_real(s) else '$ قيد التأكيد'
                out.append(f"• {s.get('futures') or s['symbol']} {s['side']} | {s['live_realized_R']:+.2f}R | {usd}")
            if len(live) > DAILY_LIVE_LINES_MAX:
                out.append(f"... و {len(live) - DAILY_LIVE_LINES_MAX} صفقة كمان (المجموع فوق شامل كلها)")
        else:
            out.append('🤖 لايف: مفيش صفقات اتقفلت النهاردة.')
        out.append('')
    tracked = [s for s in all_sigs if s.get('remaining', 1) <= 0 and s.get('exit') and local_dt(s.get('last_checked') or s['signal_time']).date() == day]
    if tracked:
        out.append(f"📊 <b>تتبع الإشارات</b> (افتراضي - مش حقيقي): {len(tracked)} إشارة خلصت | {sum(s.get('realized_R', 0.0) for s in tracked):+.2f}R")
    else:
        out.append('📊 تتبع الإشارات (افتراضي - مش حقيقي): مفيش إشارات خلصت النهاردة.')
    return out


def _legs_done(sig):
    plan_legs = EXIT_PLAN_LEGS[exit_plan(sig)]
    return sum(1 for n, _ in plan_legs if sig.get(f'live_tp{n}_filled_at')), len(plan_legs)


def _auto_daily_report(st, all_sigs, day, model_version, extra):
    """AUTO mode: ONE section about the REAL trades (no tracker / virtual totals). Closed today with exit reason, R and $; the wallet at the start and end of the day when known;
    open trades with real entry, legs done 'k/N' of the trade's own plan, next target, SL and unrealised $."""
    lines = [f"📅 <b>تقرير يومي</b> ({day.strftime('%a %d-%m-%Y')})", f"الموديل: {model_version}", '']
    w = extra.get('wallet')
    if w:
        lines.append(f"💰 الرصيد: بداية اليوم {w[0]:,.2f}$ ← نهاية اليوم {w[1]:,.2f}$ ({w[1] - w[0]:+,.2f}$)")
        lines.append('')
    live = sorted([s for s in all_sigs if s.get('live_status') == 'closed' and s.get('live_closed_at') and s.get('live_realized_R') is not None
                   and local_dt(s['live_closed_at']).date() == day], key=lambda s: s['live_closed_at'])
    sent_today = sum(1 for s in all_sigs if local_dt(s.get('entry_time') or s['signal_time']).date() == day)
    opened_today = sum(1 for s in all_sigs if s.get('live_opened_at') and local_dt(s['live_opened_at']).date() == day)
    lines.append(f"📨 إشارات النهاردة: {sent_today} | دخلت حقيقي: {opened_today}")
    lines.append('')
    if live:
        real = [s for s in live if s.get('live_pnl_source') == 'binance' and s.get('live_realized_pnl_usdt') is not None]
        head = f"🏁 <b>اتقفل النهاردة</b> ({len(live)} صفقة): {sum(s['live_realized_R'] for s in live):+.2f}R | {sum(s['live_realized_pnl_usdt'] for s in real):+,.2f}$"
        if len(real) < len(live):
            head += f" (منها {len(live) - len(real)} قيد التأكيد - مش داخلة في الـ$)"
        lines.append(head)
        for s in live[:DAILY_LIVE_LINES_MAX]:
            legs = [{'label': l[0], 'frac': l[1], 'r': l[2]} for l in (s.get('live_exit_legs') or [])]
            why = exit_summary_text(legs, s.get('live_exit_reason'), exit_plan(s)) if legs else {'TIME': '⌛ 48 ساعة', 'PANIC': '🚨 قفل طوارئ', 'MANUAL': '🚪 قفل يدوي'}.get(s.get('live_exit_reason'), 'السبب غير مسجل')
            usd = f"{s['live_realized_pnl_usdt']:+,.2f}$" if s in real else '$ قيد التأكيد'
            lines.append(f"• {s.get('futures') or s['symbol']} {s['side']} | {why} | {s['live_realized_R']:+.2f}R | {usd}")
        if len(live) > DAILY_LIVE_LINES_MAX:
            lines.append(f"... و {len(live) - DAILY_LIVE_LINES_MAX} صفقة كمان (المجموع فوق شامل كلها)")
    else:
        lines.append('🏁 مفيش صفقات اتقفلت النهاردة.')
    lines.append('')
    lines += _utc_limit_lines(all_sigs)
    lines += _open_live_lines(all_sigs, extra)
    return '\n'.join(lines)


def is_bot_owned(sig):
    """The bot itself holds (or held) a REAL position for this signal (live_status entering / open / closed): its real result is shown ONCE, from the live record."""
    return sig.get('live_status') in ('entering', 'open', 'closed')


def _utc_limit_lines(all_sigs, as_of=None):
    """The figure the DAILY LOSS LIMIT uses, shown next to the report: the sum of live_realized_R of live trades closed on the CURRENT UTC date (the limit's own window - the report itself covers
    the local day, which can differ by the timezone offset). Same arithmetic as execution.live_daily_realized_R (pinned by a test)."""
    as_of = as_of or utcnow()
    rows = []
    for s in all_sigs:
        if s.get('live_status') == 'closed' and s.get('live_realized_R') is not None and s.get('live_closed_at'):
            try:
                if datetime.fromisoformat(s['live_closed_at']).date() == as_of.date():
                    rows.append(s['live_realized_R'])
            except ValueError:
                continue
    if not rows:
        return []
    return [f"📏 حد الخسارة اليومي (يوم UTC {as_of.date().isoformat()}): {sum(rows):+.2f}R من {len(rows)} صفقة | الحد {config.DAILY_LOSS_LIMIT_R:g}R", '']


def _open_live_lines(all_sigs, extra):
    """The open REAL trades: real entry, legs done 'k/N' of the trade's own plan, next target, SL and unrealised $ (shared by the AUTO and the non-AUTO report)."""
    lines = []
    open_live = [s for s in all_sigs if s.get('live_status') == 'open']
    if open_live:
        lines.append(f"📂 <b>صفقات مفتوحة دلوقتي</b> ({len(open_live)})")
        upnl = (extra or {}).get('upnl') or {}
        for s in open_live:
            fsym = s.get('futures') or s['symbol']
            done, n_legs = _legs_done(s)
            _e, sl_disp, tp_disp = _futures_anchor(s)
            d = decimals(s['tick'] * (s.get('price_scale') or 1) if s.get('tick') else s.get('tick'), _e)
            plan_legs = EXIT_PLAN_LEGS[exit_plan(s)]
            nxt = next((n for n, _ in plan_legs if not s.get(f'live_tp{n}_filled_at')), None)
            nxt_txt = f"الهدف الجاي: {target_name(exit_plan(s), nxt)} {fmt(tp_disp[nxt - 1], d)} (+{nxt}R)" if nxt else 'مفيش أهداف تانية'
            u = upnl.get(fsym)
            u_txt = f"{u:+,.2f}$" if u is not None else '؟'
            entry = s.get('live_entry_price') or s['entry']
            lines.append(f"• {fsym} {s['side']} | دخول {fmt(entry, d)} | أهداف {done}/{n_legs} | {nxt_txt} | SL {fmt(sl_disp, d)} | غير محقق {u_txt}")
    else:
        lines.append('📂 مفيش صفقات مفتوحة دلوقتي.')
    return lines


def daily_report_text(st, day, model_version, live_extra=None):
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
    if st.get('mode') == 'AUTO':
        return _auto_daily_report(st, all_sigs, day, model_version, live_extra or {})
    sent_today = [s for s in all_sigs if local_dt(s.get('entry_time') or s['signal_time']).date() == day]
    by_status = {'pending': 0, 'taken': 0, 'skipped': 0, 'expired': 0, 'closed': 0}
    for s in sent_today:
        by_status[status(s)] = by_status.get(status(s), 0) + 1
    taken_total = by_status['taken'] + by_status['closed']  # 'closed' trades were taken, then exited
    # sent_today == taken_total + skipped + expired + pending always (status() is a closed enum -
    # every signal is in exactly one of these 5 buckets) - shown explicitly so the numbers in the
    # report visibly add up, instead of 'pending' silently vanishing from the displayed line.

    # A7: a trade the BOT holds (or held) is reported ONCE, in the live block above, with its real Binance numbers - never a second time here with the signal-layer estimate
    closed_today = [c for c in st['closed'] if status(c) == 'closed' and c.get('user_R') is not None and not is_bot_owned(c)
                    and local_dt(c.get('user_closed_at') or c['last_checked']).date() == day]

    open_taken = [o for o in st['open'] if status(o) == 'taken' and not is_bot_owned(o)]

    lines = [f"📅 <b>تقرير يومي</b> ({day.strftime('%a %d-%m-%Y')})",
             f"الموديل: {model_version}",
             '']
    try:
        lines += _live_and_tracker_lines(all_sigs, day)
        if any(s.get('live_status') for s in all_sigs):
            lines += _utc_limit_lines(all_sigs)
    except Exception as e:  # noqa: BLE001  (a malformed stored field must never cost the whole daily report)
        log.warning('daily report: live/tracker block skipped (%s)', e.__class__.__name__)
        lines.append('⚠️ تعذر عرض نتيجة اللايف في التقرير - التفاصيل في اللوج')
    if st.get('mode') == 'AUTO':             # AUTO: nothing waits for a decision - the 'waiting' / 'ended unanswered' counters would only confuse
        lines += ['', f"📨 إشارات النهاردة: {len(sent_today)} | دخل: {taken_total} | تخطى: {by_status['skipped']}"]
    else:
        lines += ['',
                 f"📨 إشارات النهاردة: {len(sent_today)} | دخل: {taken_total} | "
                 f"تخطى: {by_status['skipped']} | خلصت بدون رد: {by_status['expired']} | "
                 f"لسه منتظر: {by_status['pending']}"]

    lines.append('')
    if closed_today:
        total_r = sum(c['user_R'] for c in closed_today)
        total_usd = sum(c['user_R'] * risk_pct(c) for c in closed_today) * config.ACCOUNT_BALANCE / 100
        lines.append(f"🏁 <b>صفقات قفلتها النهاردة</b> ({len(closed_today)}، المجموع {total_r:+.2f}R ≈ {total_usd:+,.2f}$)")
        for c in closed_today:
            usd = c['user_R'] * config.ACCOUNT_BALANCE * risk_pct(c) / 100
            lines.append(f"• {c.get('futures') or c['symbol']} {c['side']} | {c['user_R']:+.2f}R ≈ {usd:+,.2f}$")
    else:
        lines.append('🏁 مفيش صفقات قفلتها النهاردة.')

    lines.append('')
    if open_taken:
        now = utcnow()
        lines.append(f"📂 <b>صفقات داخلها دلوقتي</b> ({len(open_taken)})")
        for o in open_taken:
            hrs = (now - datetime.fromisoformat(o['entry_time'])).total_seconds() / 3600
            lines.append(f"• {o.get('futures') or o['symbol']} {o['side']} | دخول {plain(display_price(o, o['entry']))} | "
                         f"أهداف اتحققت {o['hits']}/3 | {hrs:.1f} ساعة")
    else:
        lines.append('📂 مفيش صفقات داخلها دلوقتي.')
    if any(s.get('live_status') == 'open' for s in all_sigs):
        lines.append('')
        lines += _open_live_lines(all_sigs, live_extra)                   # the bot's real open trades, with real entry / SL / unrealised $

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
