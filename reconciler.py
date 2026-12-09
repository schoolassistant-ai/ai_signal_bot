"""A32 Phase 0 reconciler (READ-ONLY, RECONCILER_ENABLED, default OFF).

Compares exchange truth on the LIVE account with what the bot believes, and REPORTS the differences (/reconcile + one daily summary).
It never places, cancels or edits an order, never writes the bot's state and never takes an action on a finding: every request goes through
_get() below, which can only send GET (pinned by tests), with the READ-ONLY account key (binance_account: a write verb to an order endpoint raises
there too), and it imports no module that can place or cancel an order (docs/DESIGN_RECONCILE_MONITORS.md section 1). The bot's state is read from a snapshot copied under trades.LOCK (bounded wait), and
the network reads run with no lock held.

Per run (documented Binance USD-M weights, request weight limit 2,400/min per IP):
  GET /fapi/v2/positionRisk                   weight 5    once
  GET /fapi/v1/openAlgoOrders?symbol=X        weight 1    once per symbol of interest (exchange positions + bot-tracked + bot closes of the last 24 h)
  GET /fapi/v1/income (all symbols, 24 h+)    weight 30   per page of 1,000 rows (at most RECONCILER_INCOME_MAX_PAGES pages)
A typical run is 5 + ~5 + 30 = ~40 weight (under 2 % of one minute's limit). The weight actually spent is reported with every run.
A run with a crit finding re-checks it once (RECONCILER_RECHECK_S later: a second state snapshot, and one more openAlgoOrders read per SL_NONE
symbol, weight 1 each) so a race with an entry, an SL replace or a close is not reported as crit.
Fills are seen through the income rows (REALIZED_PNL / COMMISSION per fill); /fapi/v1/userTrades (weight 5 per symbol) is not called.

Checks (severity: crit = money at risk or the bot is blind to a position; warn = a difference to look at; info = for the record):
  POS_UNTRACKED  crit  a position on the exchange that no bot trade (entering/open) and no account_sync manual/matched position explains
  POS_SIDE       crit  the bot's open trade and the exchange position point in opposite directions
  SL_NONE        crit  a bot position with no open closing STOP order on the exchange (warn for a manual position: the bot does not manage it)
  POS_MISSING    warn  the bot holds a trade as 'open' but the exchange has no position on that symbol
  POS_QTY        warn  the exchange size differs from the bot's last seen size by more than RECONCILER_QTY_TOL
  SL_ID          warn  the bot's stored SL id is not among the open algo orders (another closing STOP is there)
  MULTI          warn  more than one bot trade entering/open on the same symbol, or two position rows (hedge mode) on one symbol
  ORDER_ORPHAN   warn  a bot-owned open algo order on a symbol with no position
  PNL_DIFF       warn  a live trade closed in the last 24 h whose stored Binance PnL differs from the income rows of its window
  PNL_PENDING    info  a live trade closed more than 2 h ago whose PnL is still an estimate
  INCOME_OTHER   info  realized PnL in the last 24 h on a symbol no bot trade explains (normally a manual trade)
"""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import binance_account
import config
import telegram
import trades

log = logging.getLogger('reconciler')

W_POSITION_RISK = 5
W_OPEN_ALGO_SYMBOL = 1
W_INCOME_PAGE = 30
INCOME_TYPES = ('REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE')     # the same rows journal sums for a live trade's PnL
MATCH_BUFFER_MINUTES = 10                                        # = journal.MATCH_BUFFER_MINUTES
SETTLE_MINUTES = 45                                              # = journal.INCOME_SETTLE_MINUTES: a close younger than this is not compared yet
PENDING_INFO_HOURS = 2
LOCK_WAIT_S = 5.0
_RUN_LOCK = threading.Lock()                                     # single flight: /reconcile and the daily run never overlap
LAST = {}                                                        # A35: the last run's summary (at, ok, weight, crit/warn/info counts), read by status_export
SEV_ORDER = {'crit': 0, 'warn': 1, 'info': 2}
SEV_ICON = {'crit': '🚨', 'warn': '⚠️', 'info': 'ℹ️'}
OFF_TEXT = '🧾 المطابقة مقفولة (RECONCILER_ENABLED=false).'
BUSY_TEXT = '🧾 فيه مطابقة شغالة دلوقتي - استنى النتيجة.'


class _Meter:
    """Counts the requests and the documented weight of one run."""
    def __init__(self):
        self.calls = 0
        self.weight = 0


def _get(meter, path, params, weight):
    """THE only network call of this module: always GET, one try (no retry loop on a ban), signed with the read-only account key."""
    meter.calls += 1
    meter.weight += weight
    return binance_account._request('GET', path, dict(params or {}), tries=1)


def _ms(dt):
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _iso(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _truthy(v):
    return v is True or str(v).lower() == 'true'


_BOT_ID_RE = re.compile(r'^([A-Z0-9]+-\d{10})(?:-|$)')          # = execution._BOT_ID_RE (pinned equal by a test; copied so no order module is imported)


def _bot_prefix(client_id):
    m = _BOT_ID_RE.match(client_id or '')
    return m.group(1) if m else None


# ------------------------------------------------------------------ snapshot (bot side)

_FIELDS = ('id', 'symbol', 'futures', 'side', 'live_status', 'live_qty', 'live_seen_amt', 'live_sl_client_algo_id', 'live_opened_at',
           'live_entry_sent_at', 'live_closed_at', 'live_realized_pnl_usdt', 'live_pnl_source')


def snapshot(st, now):
    """The bot side, copied under trades.LOCK (waits at most LOCK_WAIT_S, then copies without it: a read-only report may be a moment stale,
    it must never block). Only live trades that are entering/open or closed within 24 h (+ the 48 h hold) matter."""
    got = trades.LOCK.acquire(timeout=LOCK_WAIT_S)
    try:
        rows = list(st.get('open') or []) + list(st.get('closed') or [])
        cut = now - timedelta(hours=24)
        sigs = []
        for s in rows:
            stt = s.get('live_status')
            closed = _iso(s.get('live_closed_at'))
            if stt in ('entering', 'open') or (stt == 'closed' and closed is not None and closed >= cut):
                sigs.append({k: s.get(k) for k in _FIELDS})
        manual = [dict(m) for m in (st.get('manual_positions') or [])]
        # review 1: a manual position account_sync matched to a signal (binance_matched, 'SYMBOL|side' keys) is left out of manual_positions on purpose; it is explained too
        manual += [{'symbol': str(k).split('|')[0], 'matched': True} for k in (st.get('binance_matched') or {})]
    finally:
        if got:
            trades.LOCK.release()
    return sigs, manual


def _fsym(s):
    return s.get('futures') or s.get('symbol')


# ------------------------------------------------------------------ exchange side

def fetch(sigs, manual, now, meter):
    """All reads of one run. Raises on a failed read (the run reports the error; nothing partial is compared)."""
    pos_rows = _get(meter, '/fapi/v2/positionRisk', None, W_POSITION_RISK)
    positions, multi = {}, set()
    for r in pos_rows or []:
        amt = _f(r.get('positionAmt'))
        if amt != 0:
            if r['symbol'] in positions:
                multi.add(r['symbol'])                                   # review 3: hedge mode (LONG and SHORT rows): reported, not silently overwritten
            positions[r['symbol']] = {'amt': amt, 'side': r.get('positionSide', 'BOTH'), 'entry': _f(r.get('entryPrice'))}
    others = {_fsym(s) for s in sigs if _fsym(s)} - set(positions)
    syms = (sorted(positions) + sorted(others))[:max(1, int(config.RECONCILER_MAX_SYMBOLS))]   # positions first: their SL check never falls off the cap
    algos = {}
    for sym in syms:
        algos[sym] = list(_get(meter, '/fapi/v1/openAlgoOrders', {'symbol': sym}, W_OPEN_ALGO_SYMBOL) or [])
    starts = [st for st in (_trade_start(s) for s in sigs if s.get('live_status') == 'closed') if st is not None]
    since = min([now - timedelta(hours=24)] + starts)
    income, truncated = [], False
    cursor, end_ms = _ms(since), _ms(now)
    for page in range(max(1, int(config.RECONCILER_INCOME_MAX_PAGES))):
        rows = list(_get(meter, '/fapi/v1/income', {'startTime': cursor, 'endTime': end_ms, 'limit': 1000}, W_INCOME_PAGE) or [])
        income.extend(rows)
        if len(rows) < 1000:
            break
        last = max(int(r.get('time', 0)) for r in rows)
        if last < cursor:
            break
        cursor = last + 1
        if page == int(config.RECONCILER_INCOME_MAX_PAGES) - 1:
            truncated = True
    return {'positions': positions, 'algos': algos, 'income': income, 'income_truncated': truncated, 'symbols': syms, 'multi': multi}


def _trade_start(s):
    sent = _iso(s.get('live_entry_sent_at'))
    if sent is not None:
        return sent
    opened = _iso(s.get('live_opened_at'))
    return opened - timedelta(seconds=90) if opened is not None else None   # = journal.LEGACY_ENTRY_PAD_S


# ------------------------------------------------------------------ comparison (pure)

def _is_closing_stop(o, close_side):
    typ = o.get('orderType') or o.get('type')
    status = o.get('algoStatus')
    return (o.get('side') == close_side and typ in ('STOP_MARKET', 'STOP') and (_truthy(o.get('closePosition')) or _truthy(o.get('reduceOnly')))
            and (status is None or status == 'NEW'))


def compare(sigs, manual, ex, now):
    """Pure: the findings [{'sev', 'code', 'sym', 'text'}] from the bot snapshot and the exchange reads."""
    items = []

    def add(sev, code, sym, text):
        items.append({'sev': sev, 'code': code, 'sym': sym, 'text': text})

    positions, algos = ex['positions'], ex['algos']
    tracked = {}
    for s in sigs:
        if s.get('live_status') in ('entering', 'open'):
            tracked.setdefault(_fsym(s), []).append(s)
    manual_syms = {m.get('symbol') for m in manual}
    tol = float(config.RECONCILER_QTY_TOL)

    for sym in sorted(ex.get('multi') or ()):
        add('warn', 'MULTI', sym, f'{sym}: أكتر من مركز على نفس العملة (Hedge mode: LONG و SHORT) - الفحص هنا شاف واحد بس')
    for sym, p in sorted(positions.items()):
        close_side = 'SELL' if p['amt'] > 0 else 'BUY'
        stops = [o for o in algos.get(sym, []) if _is_closing_stop(o, close_side)]
        mine = tracked.get(sym) or []
        if not mine:
            if sym in manual_syms:
                if not stops and sym in algos:
                    add('warn', 'SL_NONE', sym, f'{sym}: مركز يدوي ({p["amt"]:g}) من غير SL على المنصة - البوت مش بيديره')
            else:
                add('crit', 'POS_UNTRACKED', sym, f'{sym}: مركز على المنصة ({p["amt"]:g}) مفيش صفقة بوت ولا مركز يدوي متسجل بيفسّره')
                if not stops and sym in algos:
                    add('crit', 'SL_NONE', sym, f'{sym}: المركز ده كمان مفيش عليه SL على المنصة')
            continue
        sig = mine[0]
        want = 1 if sig.get('side') == 'LONG' else -1
        if p['amt'] * want < 0:
            add('crit', 'POS_SIDE', sym, f'{sym}: البوت {sig.get("side")} ({sig.get("id")}) والمنصة {"LONG" if p["amt"] > 0 else "SHORT"} ({p["amt"]:g})')
        if sig.get('live_status') == 'open':
            seen = _f(sig.get('live_seen_amt')) or _f(sig.get('live_qty'))
            if seen > 0 and abs(abs(p['amt']) - seen) > tol * seen:
                add('warn', 'POS_QTY', sym, f'{sym}: الكمية على المنصة {abs(p["amt"]):g} والبوت آخر مرة شاف {seen:g} ({sig.get("id")})')
        if sym in algos:
            if not stops:
                add('crit', 'SL_NONE', sym, f'{sym}: صفقة البوت ({sig.get("id")}) مفيش عليها أمر SL مفتوح على المنصة')
            elif sig.get('live_status') == 'open' and sig.get('live_sl_client_algo_id') and not any(
                    o.get('clientAlgoId') == sig.get('live_sl_client_algo_id') for o in stops):
                add('warn', 'SL_ID', sym, f'{sym}: رقم الـ SL المتسجل ({sig.get("live_sl_client_algo_id")}) مش مفتوح - فيه SL تاني: '
                                          f'{", ".join(str(o.get("clientAlgoId")) for o in stops)}')
        if len(mine) > 1:
            add('warn', 'MULTI', sym, f'{sym}: أكتر من صفقة بوت على نفس العملة: {", ".join(str(x.get("id")) for x in mine)}')

    for sym, lst in sorted(tracked.items()):
        if sym in positions:
            continue
        for s in lst:
            if s.get('live_status') == 'open':
                add('warn', 'POS_MISSING', sym, f'{sym}: البوت شايف الصفقة {s.get("id")} مفتوحة والمنصة مفيهاش مركز (فحص القفل هيكمّلها)')

    for sym, lst in sorted(algos.items()):
        if sym in positions:
            continue
        for o in lst:
            cid = o.get('clientAlgoId') or ''
            if _bot_prefix(cid):
                add('warn', 'ORDER_ORPHAN', sym, f'{sym}: أمر بوت مفتوح ({cid}, {o.get("orderType") or o.get("type")}) من غير مركز')

    inc = ex['income']
    explained = set()
    for s in sigs:
        if s.get('live_status') != 'closed':
            explained.add(_fsym(s))
            continue
        sym = _fsym(s)
        explained.add(sym)
        closed = _iso(s.get('live_closed_at'))
        start = _trade_start(s)
        if closed is None or start is None or (now - closed) < timedelta(minutes=SETTLE_MINUTES):
            continue
        if s.get('live_pnl_source') != 'binance' or s.get('live_realized_pnl_usdt') is None:
            if now - closed >= timedelta(hours=PENDING_INFO_HOURS):
                add('info', 'PNL_PENDING', sym, f'{sym}: الصفقة {s.get("id")} مقفولة من {(now - closed).total_seconds() / 3600:.1f} ساعة وربحها لسه تقديري')
            continue
        if ex.get('income_truncated'):
            continue
        lo, hi = _ms(start), _ms(closed + timedelta(minutes=MATCH_BUFFER_MINUTES))
        real = sum(_f(r.get('income')) for r in inc if r.get('symbol') == sym and r.get('incomeType') in INCOME_TYPES and lo <= int(r.get('time', 0)) <= hi)
        stored = _f(s.get('live_realized_pnl_usdt'))
        if abs(real - stored) > max(float(config.RECONCILER_PNL_TOL_USDT), 0.05 * abs(real)):
            add('warn', 'PNL_DIFF', sym, f'{sym}: ربح الصفقة {s.get("id")} المتسجل {stored:+.2f}$ ودخل Binance في نفس الفترة {real:+.2f}$')
    cut = _ms(now - timedelta(hours=24))
    other = {}
    for r in inc:
        sym = r.get('symbol')
        if r.get('incomeType') == 'REALIZED_PNL' and sym and sym not in explained and int(r.get('time', 0)) >= cut:
            other[sym] = other.get(sym, 0.0) + _f(r.get('income'))
    for sym, v in sorted(other.items()):
        add('info', 'INCOME_OTHER', sym, f'{sym}: ربح متحقق {v:+.2f}$ آخر 24 ساعة من غير صفقة بوت (غالباً صفقة يدوي)')
    items.sort(key=lambda x: (SEV_ORDER[x['sev']], x['sym'] or '', x['code']))
    return items


# ------------------------------------------------------------------ run + report

def _live_sig(sigs):
    out = {}
    for s in sigs:
        if s.get('live_status') in ('entering', 'open'):
            out.setdefault(_fsym(s), set()).add((s.get('id'), s.get('live_status')))
    return out


def recheck(st, sigs, ex, items, meter, now):
    """Review 2: a crit finding can be a race (an entry filling, an SL being replaced, a close) between the snapshot and the reads. Before it is
    reported: wait RECONCILER_RECHECK_S, take a second snapshot and drop the crit findings of a symbol whose bot trades changed; then re-read the open
    algo orders of each remaining SL_NONE symbol once (weight 1 each) and drop it if a closing stop is there now. Read-only like the rest."""
    wait = float(config.RECONCILER_RECHECK_S)
    if wait > 0:
        time.sleep(wait)
    sigs2, _ = snapshot(st, now)
    before, after = _live_sig(sigs), _live_sig(sigs2)
    out = []
    for i in items:
        if i['sev'] == 'crit' and before.get(i['sym']) != after.get(i['sym']):
            log.info('reconcile: %s %s dropped (the bot trade changed during the run)', i['code'], i['sym'])
            continue
        if i['sev'] == 'crit' and i['code'] == 'SL_NONE' and i['sym'] in ex['positions']:
            p = ex['positions'][i['sym']]
            again = list(_get(meter, '/fapi/v1/openAlgoOrders', {'symbol': i['sym']}, W_OPEN_ALGO_SYMBOL) or [])
            if any(_is_closing_stop(o, 'SELL' if p['amt'] > 0 else 'BUY') for o in again):
                log.info('reconcile: SL_NONE %s dropped (a closing stop is there on the second read)', i['sym'])
                continue
        out.append(i)
    return out


def run(st, now=None):
    """One reconciliation. Never raises; returns the report dict."""
    now = now or trades.utcnow()
    meter = _Meter()
    rep = {'at': now.isoformat(timespec='seconds'), 'ok': False, 'error': None, 'items': [], 'calls': 0, 'weight': 0,
           'positions': 0, 'bot_live': 0, 'algo_symbols': 0, 'income_rows': 0, 'income_truncated': False}
    try:
        if not binance_account.enabled():
            raise RuntimeError('read-only account key not configured')
        sigs, manual = snapshot(st, now)
        rep['bot_live'] = sum(1 for s in sigs if s.get('live_status') in ('entering', 'open'))
        ex = fetch(sigs, manual, now, meter)
        rep.update(positions=len(ex['positions']), algo_symbols=len(ex['algos']), income_rows=len(ex['income']), income_truncated=ex['income_truncated'])
        rep['items'] = compare(sigs, manual, ex, now)
        if any(i['sev'] == 'crit' for i in rep['items']):
            rep['items'] = recheck(st, sigs, ex, rep['items'], meter, now)
        rep['ok'] = True
    except Exception as e:  # noqa: BLE001
        rep['error'] = e.__class__.__name__
        log.warning('reconcile failed (%s: %s)', e.__class__.__name__, str(e)[:200])
    rep['calls'], rep['weight'] = meter.calls, meter.weight
    n = {k: sum(1 for i in rep['items'] if i['sev'] == k) for k in SEV_ORDER}
    log.info('reconcile: ok=%s calls=%d weight=%d positions=%d bot_live=%d crit=%d warn=%d info=%d%s', rep['ok'], rep['calls'], rep['weight'],
             rep['positions'], rep['bot_live'], n['crit'], n['warn'], n['info'], f" error={rep['error']}" if rep['error'] else '')
    for i in rep['items']:
        log.info('reconcile %s %s %s', i['sev'], i['code'], i['sym'])
    global LAST
    LAST = dict(at=rep['at'], ok=rep['ok'], weight=rep['weight'], sl_none=sorted({i['sym'] for i in rep['items'] if i['code'] == 'SL_NONE'}), **n)   # A35: rebound, never mutated (a reader never sees it half-written)
    _save_last(LAST)
    return rep


def report_text(rep, daily=False):
    """The /reconcile and daily message (Arabic; exact text tested)."""
    head = '🧾 <b>مطابقة يومية: البوت مقابل Binance</b>' if daily else '🧾 <b>مطابقة: البوت مقابل Binance</b>'
    lines = [head + f" ({rep['at']} UTC)"]
    if not rep['ok']:
        lines.append(f"❌ مقدرتش أقرا من Binance ({rep['error']}) - مفيش مقارنة المرة دي.")
    else:
        n = {k: sum(1 for i in rep['items'] if i['sev'] == k) for k in SEV_ORDER}
        lines.append(f"مراكز على المنصة: {rep['positions']} | صفقات بوت مفتوحة/بتدخل: {rep['bot_live']} | سطور دخل 24 ساعة: {rep['income_rows']}")
        if not rep['items']:
            lines.append('✅ كله مطابق.')
        else:
            lines.append(f"🚨 {n['crit']} | ⚠️ {n['warn']} | ℹ️ {n['info']}")
            for i in rep['items'][:30]:
                lines.append(f"{SEV_ICON[i['sev']]} {i['code']} {i['text']}")
            if len(rep['items']) > 30:
                lines.append(f"... و{len(rep['items']) - 30} كمان")
        if rep.get('income_truncated'):
            lines.append('ℹ️ سطور الدخل كتير (اتقطعت) - مقارنة الربح اتسابت المرة دي.')
    lines.append(f"طلبات: {rep['calls']} | وزن: {rep['weight']} من 2400 في الدقيقة | قراءة بس - مفيش أي أمر اتبعت أو اتلغى.")
    return '\n'.join(lines)


def _send(rep, daily):
    text = report_text(rep, daily)
    crit = any(i['sev'] == 'crit' for i in rep['items'])
    if daily and not crit:
        with telegram.quiet():
            return telegram.send_long(text)
    return telegram.send_long(text)


def run_and_send(st, daily=False):
    """Single flight; returns the report or None when another run is in progress. Never raises."""
    if not _RUN_LOCK.acquire(blocking=False):
        return None
    try:
        rep = run(st)
        rep['sent'] = False
        try:
            rep['sent'] = bool(_send(rep, daily))
        except Exception as e:  # noqa: BLE001
            log.warning('reconcile report not sent (%s)', e.__class__.__name__)
        return rep
    finally:
        _RUN_LOCK.release()


def command(st):
    """/reconcile: answers at once and runs in the background (the Telegram loop never waits on Binance)."""
    if not config.RECONCILER_ENABLED:
        telegram.send_long(OFF_TEXT)
        return None
    if _RUN_LOCK.locked():
        telegram.send_long(BUSY_TEXT)
        return None
    th = threading.Thread(target=run_and_send, args=(st,), daemon=True, name='reconcile')
    th.start()
    return th


# ------------------------------------------------------------------ last summary (A55)

def _last_path():
    return os.path.join(config.DATA_DIR, 'reconcile_last.json')


def _save_last(d):
    try:
        tmp = _last_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        os.replace(tmp, _last_path())
    except (OSError, TypeError, ValueError):
        pass


SUMMARY_MAX_AGE_S = 26 * 3600     # QA #19: the daily run is every 24 h; a summary older than 26 h is not shown as current (a stale sl_none would mark a NEW position)


def _fresh(d, now=None):
    try:
        at = datetime.fromisoformat(str(d.get('at')))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        return ((now or datetime.now(timezone.utc)) - at).total_seconds() <= SUMMARY_MAX_AGE_S
    except (TypeError, ValueError):
        return False


def last_summary(now=None):
    """The last run's summary: the in-memory one, else the one saved by the last run before a restart (the dashboard showed 'no run yet' after every deploy until the 00:30 run).
    QA #19: None when it is older than 26 h."""
    if LAST:
        return dict(LAST) if _fresh(LAST, now) else None
    try:
        with open(_last_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get('at') and _fresh(d, now) else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ daily

def _day_path():
    return os.path.join(config.DATA_DIR, 'reconcile_daily.json')


def _last_day():
    try:
        with open(_day_path(), encoding='utf-8') as f:
            return json.load(f).get('day')
    except (OSError, ValueError, AttributeError):
        return None


def _mark_day(day, rep):
    try:
        p = _day_path()
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'day': day, 'ok': rep.get('ok'), 'weight': rep.get('weight'),
                       'counts': {k: sum(1 for i in rep.get('items', []) if i['sev'] == k) for k in SEV_ORDER}}, f)
        os.replace(tmp, p)
    except OSError as e:
        log.warning('reconcile day marker not written (%s)', e.__class__.__name__)


def maybe_daily(st, now=None, start_thread=True):
    """Called every hourly cycle: once per UTC day, at/after RECONCILER_DAILY_HOUR_UTC, runs in the background (waiting until minute
    RECONCILER_DAILY_MINUTE of the hour, out of the :00-:10 request rush) and sends the summary (silent unless something is crit). The day is marked in DATA_DIR/reconcile_daily.json, never in the bot's state. Never raises."""
    try:
        if not config.RECONCILER_ENABLED:
            return None
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        if now.hour < int(config.RECONCILER_DAILY_HOUR_UTC):
            return None
        day = now.date().isoformat()
        if _last_day() == day or _RUN_LOCK.locked():
            return None

        def _job(wait=0.0):
            if wait > 0:
                time.sleep(wait)
            rep = run_and_send(st, daily=True)
            if rep is not None and rep.get('ok') and rep.get('sent'):
                _mark_day(day, rep)                                  # a failed read or a failed send is retried next hour

        if not start_thread:
            _job()
            return None
        wait = max(0.0, int(config.RECONCILER_DAILY_MINUTE) * 60 - (now.minute * 60 + now.second))
        th = threading.Thread(target=_job, args=(wait,), daemon=True, name='reconcile-daily')
        th.start()
        return th
    except Exception as e:  # noqa: BLE001
        log.warning('reconcile daily skipped (%s)', e.__class__.__name__)
        return None

