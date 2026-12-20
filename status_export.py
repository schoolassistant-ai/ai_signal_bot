"""A35 read-only status export for the dashboard (STATUS_EXPORT_ENABLED, default OFF). docs/DASHBOARD_ONE_PAGE.md, docs/DESIGN_DASHBOARD.md.

Every STATUS_EXPORT_INTERVAL_S a daemon thread builds ONE snapshot (status.json) from an explicit allow-list, signs it with HMAC-SHA256 and PUTs it
to a private Cloudflare R2 bucket with a credential that can write that one bucket only. Data flows one way: bot -> bucket -> page.

What it reads:
  * the bot's own facts, through facts_fn() that bot.py hands in. bot.py copies them under trades.LOCK (bounded wait), with no network call;
  * GET /fapi/v3/balance (weight 5) + GET /fapi/v2/positionRisk (weight 5) + GET /fapi/v1/openAlgoOrders per open bot symbol (weight 1 each) with the
    READ-ONLY account key (binance_account), ONE try each, none during a Binance ban backoff and none for ACCOUNT_COOLDOWN_S after any failed read;
  * one GET to healthchecks.io with a READ-ONLY API key (HC_READONLY_API_KEY), only when set. Only check name, status and last-ping age are kept;
  * the research / brain / calendar / cost CSV files from the repo checkout on disk (the bot is built from master);
  * A41 (STATUS_EXPORT_BRAIN, default OFF): the brain's monthly files from the trainer's bucket - GET research/brain/latest.json, then ONLY its
    studies_rows.csv / brain_queue_rows.csv, each checked against the sha256 + size latest.json lists; at most once per BRAIN_REFRESH_S, one try,
    BRAIN_COOLDOWN_S after a failure; GET only, only keys under research/brain/. They replace the repo copies of the studies / brain panels.
What it never does: place, cancel or edit an order (no order module is imported; a test pins it), write the bot's state, hold trades.LOCK during a
network call, or export qty, $ (unless STATUS_EXPORT_DOLLARS, or the widget block of STATUS_EXPORT_WIDGET), order/client/chat/account ids, URLs or environment values (the key set is pinned by a test).
Every failure is logged by exception CLASS only and retried at the next tick; nothing here can reach trading.
"""
import csv
import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import binance_account
import config

log = logging.getLogger('status_export')

SCHEMA = 1
OBJECT_KEY = 'status.json'
HC_API_URL = 'https://healthchecks.io/api/v3/checks/'
HC_TIMEOUT_S = 10
MAX_ROWS = 300
MAX_CELL = 200
REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
# review 3: every URL (a healthchecks ping URL IS the secret), e-mails, UUIDs, Telegram bot tokens and long key-like runs are replaced
_REDACT = re.compile(r'([a-zA-Z][a-zA-Z0-9+.-]*://\S+|www\.\S+|[\w.+-]+@[\w-]+\.[\w.-]+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
                     r'|\d{6,}:[\w-]{20,}|(?<![A-Za-z0-9])[A-Za-z0-9]{32,}(?![A-Za-z0-9]))')
ACCOUNT_COOLDOWN_S = 1800          # review 1: after ANY failed exchange read the export makes no exchange request for 30 minutes (never feeds a ban)
MAX_SL_SYMBOLS = 20                # openAlgoOrders reads per export (weight 1 each); QA #21: above the /set_max_trades ceiling (10) so no open position is left without an SL read
_ACCT = {'until': 0.0}
BRAIN_PREFIX = 'research/brain/'
BRAIN_FILES = {'studies': 'studies_rows.csv', 'brain': 'brain_queue_rows.csv'}
BRAIN_REFRESH_S = 3600             # the brain writes once a month: one latest.json read an hour is plenty
BRAIN_COOLDOWN_S = 1800
BRAIN_MAX_LATEST = 64 * 1024
BRAIN_MAX_FILE = 1024 * 1024
BRAIN_DEADLINE_S = 30             # review 4: a whole download, not only one socket read
BRAIN_ENV = ('BRAIN_BUCKET_ENDPOINT', 'BRAIN_BUCKET_NAME', 'BRAIN_BUCKET_ACCESS_KEY_ID', 'BRAIN_BUCKET_SECRET_ACCESS_KEY')
_BRAIN = {'at': 0.0, 'until': 0.0, 'files': None, 'error': None}

# the files the research panels read, and the ONLY columns taken from each (any other column is ignored)
FILES = {
    'studies': ('research/lab/studies.csv', ('id', 'title', 'family', 'status', 'verdict', 'opened', 'decided', 'prereg', 'results', 'next_step')),
    'ledger': ('research/lab/ledger.csv', ('id', 'family', 'date', 'proposed_by', 'holdout_look', 'status')),
    'brain': ('research/lab/brain_queue.csv', ('id', 'kind', 'title', 'priority', 'status', 'created', 'eta', 'needs_ahmed')),   # no link column: URLs are never exported
    'calendar': ('docs/calendar.csv', ('date', 'item', 'owner', 'status')),
    'costs': ('docs/costs.csv', ('month', 'service', 'usd', 'source')),
}

# THE allow-list: the exact key set of every object in the snapshot (pinned by tests/test_status_export.py)
TOP_KEYS = ('schema', 'generated_at', 'seq', 'interval_s', 'account', 'positions', 'pnl', 'limits', 'flags', 'services', 'models', 'research', 'brain', 'calendar',
            'costs', 'errors')
ACCOUNT_KEYS = ('mode', 'equity_pct_vs_baseline', 'floor_distance_pct', 'equity_stop_pct', 'balance_fail_streak', 'dollars', 'as_of')
DOLLAR_KEYS = ('equity', 'baseline', 'floor')
POSITION_KEYS = ('symbol', 'side', 'age_h', 'sl_distance_pct', 'sl_on_exchange', 'unrealised_R')
PNL_KEYS = ('today_R', 'trades_today', 'daily_limit_R', 'rolling_R', 'rolling_window', 'rolling_threshold', 'rolling_n', 'recent', 'weekly')
RECENT_KEYS = ('symbol', 'side', 'R', 'exit', 'closed_at')
WEEK_KEYS = ('week', 'R', 'n')
LIMIT_KEYS = ('daily_blocked', 'open_live', 'max_open_live', 'risk_pct', 'max_leverage')
FLAG_KEYS = ('name', 'value', 'source')
SERVICE_KEYS = ('bot', 'checks', 'reconciler')
BOT_KEYS = ('cycle_age_s', 'sl_tick_age_s', 'uptime_s')
CHECK_KEYS = ('name', 'status', 'last_ping_age_s')
RECON_KEYS = ('at', 'crit', 'warn', 'info', 'weight', 'ok')
MODEL_KEYS = ('live_version', 'active_id', 'books')
BOOK_KEYS = ('id', 'status', 'feed', 'n', 'mean_R', 'win', 'rate', 'gaps', 'drift', 'role', 'days', 'trades_window', 'min_days', 'min_trades', 'open', 'agree', 'agree24')
COMMITTEE_STAGE1 = (56, 150)      # A65: PREREG_FORWARD_COMMITTEE Stage 1 = >= 56 days since START and >= 150 closed trades per book (counts only: a committee row never carries a mean R, a win rate or a difference)
HC_CACHE_S = 300                   # A52: the healthchecks.io API is read at most once per 5 minutes (the export itself runs every STATUS_EXPORT_INTERVAL_S)
_HC = {'at': 0.0, 'val': None}
RESEARCH_KEYS = ('studies', 'ledger', 'n_trials')
MARKET_KEYS = ('btc',)                    # A50: the 'market' top key exists ONLY with STATUS_EXPORT_BTC (default snapshot unchanged)
BTC_STALE_S = 2 * 3600

_THREAD = {'t': None}
_STOP = threading.Event()


# ------------------------------------------------------------------ helpers (pure)

def _num(x, nd=3):
    """A finite rounded float, else None (NaN/inf never reach the JSON)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def _iso(dt):
    return dt.replace(tzinfo=None).isoformat(timespec='seconds') + 'Z' if dt else None


def _parse(s):
    try:
        d = datetime.fromisoformat(str(s).replace('Z', ''))
        return d.replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def clean_cell(v):
    """One CSV cell: text, at most MAX_CELL characters, anything that looks like a URL query, an e-mail or a key replaced by '[redacted]'."""
    s = ('' if v is None else str(v).strip())[:4 * MAX_CELL]           # re-review N3: cut BEFORE the regex (a huge cell can never stall the GIL)
    s = _REDACT.sub('[redacted]', s)
    return s[:MAX_CELL]


def read_rows(rel_path, cols, root=None):
    """(rows, error) from one repo CSV: only `cols`, at most MAX_ROWS rows (the LAST ones: newest at the bottom). Never raises."""
    path = os.path.join(root or REPO_ROOT, rel_path)
    try:
        with open(path, encoding='utf-8', newline='') as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return [], 'missing'
    except Exception as e:  # noqa: BLE001
        return [], e.__class__.__name__
    return [{c: clean_cell(r.get(c)) for c in cols} for r in rows[-MAX_ROWS:]], None


def _brain_client():
    import s3sigv4
    e = os.environ
    return s3sigv4.S3Client(e.get(BRAIN_ENV[0], ''), e.get(BRAIN_ENV[1], ''), e.get(BRAIN_ENV[2], ''), e.get(BRAIN_ENV[3], ''), timeout=10,
                            region=e.get('BRAIN_BUCKET_REGION') or 'auto', addressing=e.get('BRAIN_BUCKET_ADDRESSING') or 'path')   # review 3


def brain_configured():
    return all(os.environ.get(k, '').strip() for k in BRAIN_ENV)


def _brain_key_ok(k):
    return isinstance(k, str) and k.startswith(BRAIN_PREFIX) and '..' not in k and '//' not in k and len(k) < 200


def _get_capped(c, key, cap):
    """review 1: the bot process never downloads more than `cap` bytes (a huge object can not push the container out of memory)."""
    import s3sigv4
    try:
        data = c.get_capped(key, cap, BRAIN_DEADLINE_S)
    except s3sigv4.S3TooBig:
        raise ValueError('too_big') from None
    if data is not None and len(data) > cap:
        raise ValueError('too_big')
    return data


def _parse_rows(data, cols):
    rows = list(csv.DictReader(data.decode('utf-8').splitlines()))
    return [{c: clean_cell(r.get(c)) for c in cols} for r in rows[-MAX_ROWS:]]


def read_brain(client=None, now_s=None):
    """({'studies': (rows, None), 'brain': (rows, None)} or None, error or None). Cached BRAIN_REFRESH_S; after a failure nothing is requested
    for BRAIN_COOLDOWN_S and the last good result (if any) is kept. GET only, keys under research/brain/ only, sha256 + size checked. Never raises."""
    now_s = time.time() if now_s is None else now_s
    if _BRAIN['files'] is not None and now_s - _BRAIN['at'] < BRAIN_REFRESH_S:
        return _BRAIN['files'], None
    if now_s < _BRAIN['until']:
        return _BRAIN['files'], _BRAIN['error'] or 'cooldown'
    try:
        c = client or _brain_client()
        raw = _get_capped(c, BRAIN_PREFIX + 'latest.json', BRAIN_MAX_LATEST)
        if raw is None:
            raise ValueError('no_latest')
        latest = json.loads(raw.decode('utf-8'))
        if not isinstance(latest, dict) or latest.get('schema') != 1 or latest.get('kind') != 'brain-month' or not isinstance(latest.get('files'), dict):
            raise ValueError('latest_schema')
        out = {}
        for panel, name in BRAIN_FILES.items():
            meta = latest['files'].get(name)
            if not isinstance(meta, dict) or not _brain_key_ok(meta.get('key')) or meta.get('key') == BRAIN_PREFIX + 'latest.json':
                raise ValueError(f'bad_entry_{panel}')
            size = meta.get('size')
            if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= BRAIN_MAX_FILE:
                raise ValueError(f'bad_size_{panel}')
            data = _get_capped(c, meta['key'], size)
            if data is None or len(data) != size or hashlib.sha256(data).hexdigest() != str(meta.get('sha256', '')).lower():
                raise ValueError(f'integrity_{panel}')
            out[panel] = (_parse_rows(data, FILES[panel][1]), None)
        _BRAIN.update(at=now_s, files=out, error=None, until=0.0)
        return out, None
    except Exception as e:  # noqa: BLE001
        err = str(e) if isinstance(e, ValueError) and re.fullmatch(r'[a-z_]+', str(e) or '') else e.__class__.__name__
        _BRAIN.update(until=now_s + BRAIN_COOLDOWN_S, error=err)
        log.warning('status export: brain files not read (%s)', err)
        return _BRAIN['files'], err


def _week(dt):
    y, w, _ = dt.isocalendar()
    return f'{y}-W{w:02d}'


# ------------------------------------------------------------------ snapshot (pure: facts + reads in, allow-listed dict out)

def build(facts, account, hc, files, now, dollars=False):
    """facts: from bot.py (see bot._status_export_facts). account: {'wallet', 'upnl_total', 'upnl': {futures symbol: $}} or None. hc: [check dicts] or
    None. files: {name: (rows, err)}. Returns the snapshot: exactly the allow-listed keys."""
    errors = {}
    f = facts or {}

    # account + equity: % only unless dollars
    base = f.get('baseline')
    stop_pct = _num(f.get('equity_stop_pct'), 2)
    eq = None
    if account is not None:
        eq = (account.get('wallet') or 0.0) + (account.get('upnl_total') or 0.0)
    else:
        errors['account'] = f.get('account_error') or 'unavailable'
    floor = base * (1 - (stop_pct or 0) / 100) if base else None
    acc = dict(mode=f.get('mode'),
               equity_pct_vs_baseline=_num((eq / base - 1) * 100, 2) if eq is not None and base else None,
               floor_distance_pct=_num((eq / floor - 1) * 100, 2) if eq is not None and floor else None,
               equity_stop_pct=stop_pct,
               balance_fail_streak=int(f.get('balance_fail_streak') or 0),
               dollars=({'equity': _num(eq, 2), 'baseline': _num(base, 2), 'floor': _num(floor, 2)} if dollars else None),
               as_of=_iso(now))

    # positions
    acc_ = account or {}
    upnl, amts, rowcount, stops = acc_.get('upnl') or {}, acc_.get('amt') or {}, acc_.get('rows') or {}, acc_.get('stops') or {}
    open_live = f.get('open_live') or []
    per_sym = {}
    for p in open_live:
        k = p.get('futures') or p.get('symbol')
        per_sym[k] = per_sym.get(k, 0) + 1
    positions, wpos = [], []
    for p in open_live:
        sym = p.get('futures') or p.get('symbol')
        entry, sl, risk = p.get('entry'), p.get('sl'), p.get('risk_usd')
        opened = _parse(p.get('opened_at'))
        # review 2: 'yes' ONLY from a live exchange read (an open closing STOP seen now); 'no' from the exchange or from the bot's own missing-SL marks; else 'unknown'
        ex = stops.get(sym)
        sl_state = 'yes' if ex is True else ('no' if ex is False or p.get('sl_bot') == 'no' else 'unknown')
        # review 7: uR only when the exchange position is exactly this one bot trade (one row, one bot trade, size within 2 % of what the bot saw)
        u, seen, amt = upnl.get(sym), _num(p.get('seen_amt'), 8), amts.get(sym)
        clean = rowcount.get(sym) == 1 and per_sym.get(sym) == 1 and seen and amt is not None and abs(abs(amt) - abs(seen)) <= 0.02 * abs(seen)
        positions.append(dict(symbol=sym, side=p.get('side'),
                              age_h=_num((now - opened).total_seconds() / 3600, 1) if opened else None,
                              sl_distance_pct=_num((sl - entry) / entry * 100, 2) if entry and sl is not None else None,
                              sl_on_exchange=sl_state,
                              unrealised_R=_num(u / risk, 2) if clean and u is not None and risk else None))
        wpos.append(dict(symbol=sym, side=p.get('side'), upnl_usd=_num(u, 2) if clean and u is not None else None, R=positions[-1]['unrealised_R'],
                         age_h=positions[-1]['age_h'], sl_on_exchange=sl_state, tp_hit=p.get('tp_hit'), tp_of=p.get('tp_of')))

    # pnl
    closed = [c for c in f.get('closed_live') or [] if _parse(c.get('closed_at')) is not None and c.get('R') is not None]
    closed.sort(key=lambda c: _parse(c['closed_at']))
    recent = [dict(symbol=c.get('symbol'), side=c.get('side'), R=_num(c['R'], 2), exit=c.get('exit'), closed_at=_iso(_parse(c['closed_at'])))
              for c in closed[-10:]][::-1]
    weeks = {}
    cut = now - timedelta(weeks=8)
    for c in closed:
        d = _parse(c['closed_at'])
        if d >= cut:
            w = weeks.setdefault(_week(d), [0.0, 0])
            w[0] += c['R']
            w[1] += 1
    pnl = dict(today_R=_num(f.get('today_R'), 2), trades_today=int(f.get('trades_today') or 0), daily_limit_R=_num(f.get('daily_limit_R'), 2),
               rolling_R=_num(f.get('rolling_R'), 3), rolling_window=f.get('rolling_window'), rolling_threshold=_num(f.get('rolling_threshold'), 3),
               rolling_n=len(closed), recent=recent,
               weekly=[dict(week=k, R=_num(v[0], 2), n=v[1]) for k, v in sorted(weeks.items())])

    limits = dict(daily_blocked=bool(f.get('daily_blocked')), open_live=len(positions), max_open_live=f.get('max_open_live'),
                  risk_pct=_num(f.get('risk_pct'), 3), max_leverage=_num(f.get('max_leverage'), 1))

    flags = [dict(name=str(n), value=str(v), source=str(s)) for n, v, s in (f.get('flags') or [])]

    # services
    beats = f.get('beats') or {}
    bot = dict(cycle_age_s=_num(beats.get('cycle'), 0), sl_tick_age_s=_num(beats.get('live'), 0), uptime_s=_num(f.get('uptime_s'), 0))
    checks = None
    if hc is not None:
        checks = []
        for c in hc:
            lp = _parse(c.get('last_ping'))
            checks.append(dict(name=clean_cell(c.get('name'))[:60], status=clean_cell(c.get('status'))[:12],
                               last_ping_age_s=_num((now - lp).total_seconds(), 0) if lp else None))
    else:
        errors['healthchecks'] = f.get('hc_error') or 'unavailable'
    r = f.get('reconciler')
    recon = None if not r else dict(at=r.get('at'), crit=int(r.get('crit') or 0), warn=int(r.get('warn') or 0), info=int(r.get('info') or 0),
                                    weight=int(r.get('weight') or 0), ok=bool(r.get('ok')))
    services = dict(bot=bot, checks=checks, reconciler=recon)

    # models
    books = []
    pmin = f.get('promotion_min') or {}
    pairs = {p.get('id'): p for p in f.get('pairs') or []}
    for b in f.get('books') or []:
        a = b.get('all') or {}
        live = b.get('status') == 'champion'
        pr = pairs.get(b.get('id')) or {}                    # a challenger's common window with the champion = what /promote's gates count
        if b.get('committee'):                               # A65: counts only (PREREG_FORWARD_COMMITTEE section 4): closed, open, signal rate, gaps, days since START, agreement; no mean R / win / difference
            cc = b.get('ccount') or {}
            books.append(dict(id=clean_cell(b.get('id'))[:60], status=b.get('status'), feed='spot', n=cc.get('closed'), mean_R=None, win=None, rate=_num(b.get('rate'), 4),
                              gaps=b.get('gaps'), drift=False, role='shadow', days=_num(cc.get('days'), 1), trades_window=cc.get('closed'),
                              min_days=COMMITTEE_STAGE1[0], min_trades=COMMITTEE_STAGE1[1], open=b.get('open'), agree=_num(cc.get('agree'), 3), agree24=_num(cc.get('agree24'), 3)))
            continue
        books.append(dict(id=clean_cell(b.get('id'))[:60], status=b.get('status'), feed=b.get('feed'), n=a.get('n'), mean_R=_num(a.get('mean'), 3),
                          win=_num(a.get('win'), 3), rate=_num(b.get('rate'), 4), gaps=b.get('gaps'), drift=bool(b.get('drift')),
                          role='live' if live else 'shadow', days=None if live else _num((pr.get('hours') or 0) / 24.0, 1),
                          trades_window=None if live else (pr.get('chall') or {}).get('n'),
                          min_days=None if live else _num(pmin.get('min_days'), 1), min_trades=None if live else pmin.get('min_trades'),
                          open=b.get('open'), agree=None, agree24=None))
    models = dict(live_version=clean_cell(f.get('model_version'))[:80] or None, active_id=clean_cell(f.get('active_id'))[:80] or None, books=books)

    def rows(name):
        rws, err = files.get(name, ([], 'missing'))
        if err:
            errors[name] = err
        return rws

    studies, ledger = rows('studies'), rows('ledger')
    research = dict(studies=studies, ledger=ledger, n_trials=len(ledger))
    snap = dict(schema=SCHEMA, generated_at=_iso(now), seq=int(time.time() * 1000), interval_s=_interval_s(), account=acc, positions=positions, pnl=pnl, limits=limits,
                flags=flags, services=services, models=models, research=research, brain=rows('brain'), calendar=rows('calendar'), costs=rows('costs'),
                errors=errors)
    if config.STATUS_EXPORT_WIDGET:                       # A70: the iPhone widget's own block ($ without STATUS_EXPORT_DOLLARS); numbers from the reads above, nothing new is asked of the exchange
        snap['widget'] = dict(balance=_num(account.get('wallet'), 2) if account is not None else None, equity=_num(eq, 2), baseline=_num(base, 2),
                              today_R=pnl['today_R'], mode=acc['mode'], positions=wpos)
        snap['errors'] = snap.pop('errors')               # 'errors' stays the last key
    if config.STATUS_EXPORT_BTC:
        snap = _with_market(snap, f.get('btc'), now)
    return snap


def _with_market(snap, btc, now):
    """A50: insert 'market': {'btc': {...}} before 'errors' (allow-listed keys, numbers only); errors['market'] when missing or older than 2 h."""
    import btc_panel
    m = None
    if isinstance(btc, dict):
        m = {k: (btc.get(k) if k in ('as_of', 'daily_source') else _num(btc.get(k), 8)) for k in btc_panel.KEYS}
        m['daily_source'] = m['daily_source'] if m['daily_source'] in ('1d', '1h') else None
        for k in ('days', 'ema50_needs_days', 'ema200_needs_days'):
            m[k] = int(m[k]) if m[k] is not None else None
        m['as_of'] = str(btc.get('as_of') or '')[:25] or None
        try:
            t = datetime.fromisoformat(m['as_of']).replace(tzinfo=None)             # both naive UTC (as run_once's now)
            if (now - t).total_seconds() > BTC_STALE_S:
                snap['errors']['market'] = 'stale'
        except Exception:  # noqa: BLE001
            snap['errors']['market'] = 'bad time'
    else:
        snap['errors']['market'] = 'no cycle yet'
    errors = snap.pop('errors')
    snap['market'] = {'btc': m}
    snap['errors'] = errors
    return snap


def sign(snap, secret):
    """The uploaded body: {"v": 1, "payload": <canonical JSON text>, "sig": hex HMAC-SHA256(secret, payload)}. The page's Function checks the HMAC over
    the payload TEXT, so no re-canonicalisation is needed in JavaScript."""
    payload = json.dumps(snap, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    sig = hmac.new(secret.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()
    return json.dumps({'v': 1, 'payload': payload, 'sig': sig}, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


# ------------------------------------------------------------------ reads (network, no lock held)

def _get(path, params=None):
    """THE only exchange call of this module: GET, ONE try (no retry into a ban), the READ-ONLY account key."""
    return binance_account._request('GET', path, dict(params or {}), tries=1)


def _banned():
    """True while the bot's shared Binance backoff (a 418/429 ban seen by the trading client) is running."""
    try:
        import binance
        return binance.backoff_remaining(config.FUTURES_BASE) > 0 or binance.backoff_remaining('spot') > 0
    except Exception:  # noqa: BLE001
        return True                                              # unknown = treat as banned: the dashboard can wait, a ban cannot be made longer


def _is_closing_stop(o, close_side):
    """= reconciler._is_closing_stop: an open STOP order on the closing side with closePosition or reduceOnly."""
    typ = o.get('orderType') or o.get('type')
    status = o.get('algoStatus')
    flag = lambda v: v is True or str(v).lower() == 'true'      # noqa: E731
    return (o.get('side') == close_side and typ in ('STOP_MARKET', 'STOP') and (flag(o.get('closePosition')) or flag(o.get('reduceOnly')))
            and (status is None or status == 'NEW'))


def read_account(symbols=(), now_s=None):
    """(account, error). READ-ONLY key only, one try per request, no request at all during a ban or for ACCOUNT_COOLDOWN_S after any failed read.
    Reads: /fapi/v3/balance (weight 5), /fapi/v2/positionRisk (weight 5), /fapi/v1/openAlgoOrders per open bot symbol (weight 1 each, at most
    MAX_SL_SYMBOLS). account = {'wallet', 'upnl_total', 'upnl', 'amt', 'rows', 'stops'}; 'amt', 'rows' and 'stops' are used by build() and never exported."""
    now_s = time.time() if now_s is None else now_s
    if not binance_account.enabled():
        return None, 'no read-only key'
    if now_s < _ACCT['until']:
        return None, 'paused after a failed read'
    if _banned():
        return None, 'binance ban backoff'
    try:
        wallet = None
        for r in _get('/fapi/v3/balance') or []:
            if r.get('asset') == 'USDT':
                wallet = float(r['balance'])
        if wallet is None:
            raise ValueError('no USDT row')
        upnl, amt, rows = {}, {}, {}
        for r in _get('/fapi/v2/positionRisk') or []:
            a = float(r.get('positionAmt') or 0)
            if a == 0:
                continue
            s = r['symbol']
            upnl[s] = upnl.get(s, 0.0) + float(r.get('unRealizedProfit') or 0)
            amt[s] = a
            rows[s] = rows.get(s, 0) + 1
        stops = {}
        for s in sorted(set(x for x in symbols if x))[:MAX_SL_SYMBOLS]:
            if rows.get(s) != 1:
                stops[s] = None                                  # no exchange position (or hedge rows): the SL state stays as the bot knows it
                continue
            close = 'SELL' if amt[s] > 0 else 'BUY'
            stops[s] = any(_is_closing_stop(o, close) for o in (_get('/fapi/v1/openAlgoOrders', {'symbol': s}) or []))
        return dict(wallet=wallet, upnl_total=sum(upnl.values()), upnl=upnl, amt=amt, rows=rows, stops=stops), None
    except Exception as e:  # noqa: BLE001
        _ACCT['until'] = now_s + ACCOUNT_COOLDOWN_S
        return None, e.__class__.__name__


def read_healthchecks(session=None):
    """(checks, error class) with the READ-ONLY healthchecks API key; None when it is not set. Ping URLs are never read out of the response."""
    key = os.getenv('HC_READONLY_API_KEY', '').strip()
    if not key:
        return None, 'no key'
    try:
        if session is None:
            import requests
            session = requests
        r = session.get(HC_API_URL, headers={'X-Api-Key': key}, timeout=HC_TIMEOUT_S)
        if r.status_code != 200:
            return None, f'HTTP {r.status_code}'
        return [{'name': c.get('name'), 'status': c.get('status'), 'last_ping': c.get('last_ping')} for c in (r.json().get('checks') or [])], None
    except Exception as e:  # noqa: BLE001
        return None, e.__class__.__name__


def _client():
    import s3sigv4
    e = os.environ
    return s3sigv4.S3Client(e.get('DASH_R2_ENDPOINT', ''), e.get('DASH_R2_BUCKET', ''), e.get('DASH_R2_ACCESS_KEY_ID', ''), e.get('DASH_R2_SECRET_ACCESS_KEY', ''))


def configured():
    e = os.environ
    return all(e.get(k, '').strip() for k in ('DASH_R2_ENDPOINT', 'DASH_R2_BUCKET', 'DASH_R2_ACCESS_KEY_ID', 'DASH_R2_SECRET_ACCESS_KEY', 'STATUS_EXPORT_HMAC_SECRET'))


# ------------------------------------------------------------------ one run + the thread

def _hc_cached(session):
    """A52: read_healthchecks at most once per HC_CACHE_S (a failed read is cached too, so a broken key is not retried every minute). A test session bypasses the cache."""
    if session is not None:
        return read_healthchecks(session)
    t = time.time()
    if _HC['val'] is None or t - _HC['at'] >= HC_CACHE_S:
        _HC['val'], _HC['at'] = read_healthchecks(None), t
    return _HC['val']


def run_once(facts_fn, now=None, client=None, hc_session=None, root=None, brain_client=None):
    """Build, sign, upload. Returns {'ok', 'bytes', 'errors'}; never raises."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        try:
            facts = facts_fn() or {}
        except Exception as e:  # noqa: BLE001
            facts = {'facts_error': e.__class__.__name__}
        account, aerr = read_account([p.get('futures') or p.get('symbol') for p in facts.get('open_live') or []])
        facts['account_error'] = aerr
        hc, herr = _hc_cached(hc_session)
        facts['hc_error'] = herr
        files = {name: read_rows(p, cols, root) for name, (p, cols) in FILES.items()}
        brain_err = None
        if config.STATUS_EXPORT_BRAIN:
            if brain_configured() or brain_client is not None:
                bfiles, brain_err = read_brain(brain_client)
                if bfiles:
                    files.update(bfiles)                         # the bucket's monthly rows replace the repo copies (the last good ones on a failure)
            else:
                brain_err = 'not_configured'
        snap = build(facts, account, hc, files, now, dollars=config.STATUS_EXPORT_DOLLARS)
        if brain_err:
            snap['errors']['brain_bucket'] = brain_err
        if facts.get('facts_error'):
            snap['errors']['facts'] = facts['facts_error']
        elif facts.get('lock_timeout'):
            snap['errors']['facts'] = 'lock_timeout'             # review 6: read without trades.LOCK after the bounded wait; may be a moment inconsistent
        body = sign(snap, os.environ.get('STATUS_EXPORT_HMAC_SECRET', ''))
        (client or _client()).put(OBJECT_KEY, body)
        return {'ok': True, 'bytes': len(body), 'errors': snap['errors']}
    except Exception as e:  # noqa: BLE001
        log.warning('status export failed (%s)', e.__class__.__name__)
        return {'ok': False, 'bytes': 0, 'errors': {'export': e.__class__.__name__}}


def _interval_s():
    """QA #17: the real export interval (never below 60 s); it goes into the snapshot so the page can mark it stale after 2x that, whatever Ahmed sets."""
    return max(60, int(config.STATUS_EXPORT_INTERVAL_S))


def _loop(facts_fn, stop):
    while not stop.is_set():
        t0 = time.time()
        res = run_once(facts_fn)
        if res['ok'] and res['errors']:
            log.info('status export: uploaded with unavailable panels %s', sorted(res['errors']))
        stop.wait(max(1.0, _interval_s() - (time.time() - t0)))            # QA #17: a fixed cadence - the run time is part of the interval, not added to it


def start(facts_fn, stop=None):
    """Starts the export thread once. A no-op (returns False) unless STATUS_EXPORT_ENABLED and every DASH_R2_* variable + the HMAC secret is set.
    Never raises."""
    try:
        if not config.STATUS_EXPORT_ENABLED:
            return False
        if not configured():
            log.warning('status export: STATUS_EXPORT_ENABLED but the DASH_R2_* variables or STATUS_EXPORT_HMAC_SECRET are missing - not started')
            return False
        if _THREAD['t'] is not None and _THREAD['t'].is_alive():
            return True
        t = threading.Thread(target=_loop, args=(facts_fn, stop or _STOP), name='status-export', daemon=True)
        _THREAD['t'] = t
        t.start()
        return True
    except Exception as e:  # noqa: BLE001
        log.warning('status export not started (%s)', e.__class__.__name__)
        return False
