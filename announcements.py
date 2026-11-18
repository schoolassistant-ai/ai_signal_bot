"""E1: Binance announcements watcher (futures delistings, spot delistings, monitoring tag). PUBLIC endpoints only - no key, no signing, no account call:
  https://www.binance.com/bapi/composite/v1/public/cms/article/list/query   (catalog 161 = Delisting)
  https://www.binance.com/bapi/composite/v1/public/cms/article/detail/query (only for a 'Multiple contracts' notice whose symbols are in the body)
  GET /fapi/v1/exchangeInfo (public, weight 1, at most once per hour) to turn tickers into real USDT perpetual symbols.
Paced: one poll every ANNOUNCE_POLL_S (default 15 min), >= ANNOUNCE_GAP_S between two requests, at most 3 detail fetches per poll, 10 s timeout, no retry storm.
It never places or cancels anything and never touches trades state: it keeps a flag store (DATA_DIR/announcements.json) that others READ:
  flagged(symbol) -> the record or None   (execution refuses to open a flagged symbol, testnet and live)
  flags_text()    -> the /flags listing
and a watcher thread that calls `on_new(records)` for every NEW flag (bot.py sends the alerts, incl. 'open position on a flagged symbol')."""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone

import config

log = logging.getLogger('announcements')

LIST_URL = 'https://www.binance.com/bapi/composite/v1/public/cms/article/list/query'
DETAIL_URL = 'https://www.binance.com/bapi/composite/v1/public/cms/article/detail/query'
CATALOG_DELISTING = 161
HEADERS = {'User-Agent': 'smartbot-announcements/1', 'Accept': 'application/json'}
STORE = os.path.join(config.DATA_DIR, 'announcements.json')
KINDS = {'futures_delist': 'حذف عقد فيوتشرز', 'spot_delist': 'حذف من السبوت', 'monitoring': 'وسم المراقبة'}
SYMBOL_RE = re.compile(r'\b[A-Z0-9]{2,20}USD[TC]\b')
TICKER_RE = re.compile(r'\b[A-Z][A-Z0-9]{1,14}\b')
STOP = {'ON', 'TO', 'AND', 'THE', 'USDT', 'USDC', 'UTC', 'TAG', 'FOR', 'AT', 'ALL', 'OF', 'IN', 'INCLUDE', 'ADD', 'WILL', 'BINANCE', 'DELIST', 'EXTEND',
        'MONITORING', 'SPOT', 'FUTURES', 'USD', 'MARGIN', 'ALPHA', 'BTC', 'ETH', 'BNB', 'FDUSD', 'TRY', 'EUR'}      # BTC..EUR: quote assets of pair-style titles (XYZ/BTC)
MULTIPLIERS = ('', '1000', '10000', '1000000', '1M')              # futures contracts of small-priced tokens carry a multiplier prefix
MAX_DETAILS_PER_POLL = 3
FLAG_TTL_DAYS = 60


def _now():
    return time.time()


def _date(ms):
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime('%Y-%m-%d')


# ------------------------------------------------------------------------------------------------ parsing (pure)
def classify(title):
    """(kind, action) for a catalog-161 title or (None, None). action: 'flag' | 'unflag'."""
    t = title or ''
    low = t.lower()
    if 'monitoring tag' in low:
        return 'monitoring', ('unflag' if re.search(r'remov|delet|lift', low) else 'flag')
    if re.search(r'binance futures will delist', low):
        return 'futures_delist', 'flag'
    if re.match(r'\s*binance will delist\b', low):
        return 'spot_delist', 'flag'
    return None, None


def symbols_in(text):
    """Explicit XXXUSDT / XXXUSDC symbols in a text."""
    return sorted(set(SYMBOL_RE.findall(text or '')))


def tickers_in(title, kind):
    """The base tickers a spot-delist / monitoring-tag title lists (dates, keywords and stop words removed)."""
    t = re.sub(r'\d{4}-\d{2}-\d{2}', ' ', title or '')
    t = re.sub(r'\b([A-Z0-9]{2,15})/[A-Z0-9]{2,10}\b', r'\1', t)                # pair-style 'XYZ/BTC' -> the base only
    m = re.search(r'(?:Include|Add|Delist|Remove)\s+(.*)$', t)
    seg = m.group(1) if m else t
    seg = re.split(r'\s+(?:on|at|effective)\s+|\(|:', seg)[0]
    return [x for x in TICKER_RE.findall(seg) if x not in STOP]


def resolve(tickers, futures_symbols):
    """Tickers -> real futures symbols (any of the multiplier variants that exists). Without an exchange list: the plain TICKERUSDT."""
    out = set()
    for tk in tickers:
        cands = [f'{m}{tk}USDT' for m in MULTIPLIERS]
        if futures_symbols:
            out.update(c for c in cands if c in futures_symbols)
        else:
            out.add(f'{tk}USDT')
    return sorted(out)


def _flag(sym, kind, art):
    return dict(symbol=sym, kind=kind, title=art['title'], date=_date(art['releaseDate']), code=art.get('code'), release_ms=int(art['releaseDate']),
                first_seen=_now())


# ------------------------------------------------------------------------------------------------ the store
class Store:
    def __init__(self, path=None):
        self.path = path or STORE
        self.lock = threading.Lock()
        self.data = dict(flags={}, seen=[], last_ok=0.0, last_alert={}, blind_alerted=0.0)
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get('flags'), dict):
                self.data.update(d)
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning('announcements store not saved (%s)', e.__class__.__name__)

    def flagged(self, symbol):
        with self.lock:
            r = self.data['flags'].get(str(symbol).upper())
            return dict(r) if r else None

    def all_flags(self):
        with self.lock:
            return sorted((dict(v) for v in self.data['flags'].values()), key=lambda r: (-r['release_ms'], r['symbol']))

    def expire(self, now=None):
        now = now or _now()
        with self.lock:
            dead = [s for s, r in self.data['flags'].items() if now - r['release_ms'] / 1000 > FLAG_TTL_DAYS * 86400]
            for s in dead:
                self.data['flags'].pop(s, None)
        return dead


_STORE = None
_STORE_LOCK = threading.Lock()


def get_store():
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = Store()
        return _STORE


def flagged(symbol):
    """The flag record of a futures symbol, or None. Never raises (a broken store must not stop an entry check from running)."""
    try:
        if not config.ANNOUNCE_WATCHER:
            return None
        return get_store().flagged(symbol)
    except Exception:  # noqa: BLE001
        return None


def flags_text(store=None):
    rows = (store or get_store()).all_flags()
    if not rows:
        return 'لا توجد عملات عليها تحذير دلوقتي ✅ (إعلانات حذف/Monitoring Tag من Binance)'
    lines = [f'🚩 <b>عملات عليها تحذير من Binance</b> ({len(rows)})']
    for r in rows:
        lines.append(f"• {r['symbol']} - {KINDS.get(r['kind'], r['kind'])} - {r['title']} ({r['date']})")
    return '\n'.join(lines)


# ------------------------------------------------------------------------------------------------ the watcher
class Watcher:
    def __init__(self, store=None, session=None, sleep=time.sleep, clock=_now, on_new=None, on_blind=None, on_tick=None):
        import requests
        self.store = store or get_store()
        self.S = session or requests.Session()
        self._sleep, self._clock = sleep, clock
        self.on_new, self.on_blind, self.on_tick = on_new, on_blind, on_tick
        self._last_req = 0.0
        self._fut_syms = (0.0, set())
        self.stop = threading.Event()

    # ---- paced GET
    def _get(self, url, params):
        wait = max(float(config.ANNOUNCE_GAP_S), 0.5) - (self._clock() - self._last_req)           # never faster than every 0.5 s whatever the env says
        if wait > 0:
            self._sleep(wait)
        self._last_req = self._clock()
        r = self.S.get(url, params=params, headers=HEADERS, timeout=10)
        r.raise_for_status()
        return r.json()

    def _articles(self, page_size):
        j = self._get(LIST_URL, {'type': 1, 'catalogId': CATALOG_DELISTING, 'pageNo': 1, 'pageSize': page_size})
        cats = ((j or {}).get('data') or {}).get('catalogs') or []
        arts = (cats[0] if cats else {}).get('articles') or []
        out = []
        for a in arts:
            if isinstance(a, dict) and isinstance(a.get('title'), str) and a['title'] and isinstance(a.get('releaseDate'), (int, float)) and not isinstance(a.get('releaseDate'), bool):
                out.append(a)
        return out

    def _futures_symbols(self):
        ts, syms = self._fut_syms
        if syms and self._clock() - ts < 3600:
            return syms
        try:
            j = self._get(config.FUTURES_BASE + '/fapi/v1/exchangeInfo', {})
            syms = {s['symbol'] for s in (j or {}).get('symbols', []) if s.get('contractType') == 'PERPETUAL' and s.get('quoteAsset') == 'USDT'}
            self._fut_syms = (self._clock(), syms)
        except Exception as e:  # noqa: BLE001
            log.warning('announcements: futures symbol list unavailable (%s) - plain TICKERUSDT used', e.__class__.__name__)
        return syms

    def _symbols_of(self, art, kind, details_left):
        title = art['title']
        syms = symbols_in(title)
        if kind == 'futures_delist':
            if not syms:
                if details_left[0] <= 0:
                    return None                                       # out of detail fetches for this poll: not marked as seen, retried next poll
                details_left[0] -= 1
                try:
                    j = self._get(DETAIL_URL, {'articleCode': art.get('code')})
                    syms = symbols_in(str(((j or {}).get('data') or {}).get('body') or ''))
                except Exception as e:  # noqa: BLE001
                    log.warning('announcements: detail of %s unavailable (%s)', art.get('code'), e.__class__.__name__)
                    return None                                       # not marked as seen: retried next poll
            return syms
        tk = tickers_in(title, kind)
        return syms or resolve(tk, self._futures_symbols())

    # ---- one poll
    def poll(self):
        """Fetches the catalog once and updates the store. Returns the list of NEW flag records. Never raises."""
        new = []
        try:
            first = not self.store.data['seen']
            arts = self._articles(50 if first else 20)
            if not arts and self.store.data['seen']:
                raise ValueError('empty article list (schema change?)')       # a 200 with nothing in it, after we have seen articles, is a failed poll
        except Exception as e:  # noqa: BLE001
            log.warning('announcements: fetch failed (%s)', e.__class__.__name__)
            self._check_blind()
            return new
        details_left = [MAX_DETAILS_PER_POLL]
        with self.store.lock:
            seen = list(self.store.data['seen'])                          # insertion order: the trim below drops the OLDEST
        seen_set = set(seen)
        for art in sorted(arts, key=lambda a: a['releaseDate']):
            try:
                code = str(art.get('code') or art.get('id'))
                if code in seen_set:
                    continue
                kind, action = classify(art['title'])
                if kind is None:
                    seen.append(code)
                    seen_set.add(code)
                    continue
                syms = self._symbols_of(art, kind, details_left)
                if syms is None:
                    continue
                with self.store.lock:
                    for s in syms:
                        cur = self.store.data['flags'].get(s)
                        if action == 'unflag':
                            if (cur or {}).get('kind') == 'monitoring':            # only a monitoring flag is ever cleared: a delisting stays
                                self.store.data['flags'].pop(s, None)
                            continue
                        if self._clock() - art['releaseDate'] / 1000 > FLAG_TTL_DAYS * 86400:
                            continue                                  # an old announcement is history, not a flag
                        if cur is None or (cur.get('kind') == 'monitoring' and kind != 'monitoring'):      # a delisting replaces a weaker monitoring flag (and is announced)
                            rec = _flag(s, kind, art)
                            self.store.data['flags'][s] = rec
                            new.append(rec)
                seen.append(code)
                seen_set.add(code)
            except Exception as e:  # noqa: BLE001
                log.warning('announcements: one article skipped (%s)', e.__class__.__name__)
        with self.store.lock:
            self.store.data['seen'] = seen[-400:]
            self.store.data['last_ok'] = self._clock()
            self.store.data['blind_alerted'] = 0.0
        self.store.expire(self._clock())
        self.store.save()
        if new and self.on_new:
            try:
                self.on_new(new)
            except Exception as e:  # noqa: BLE001
                log.warning('announcements: alert callback failed (%s)', e.__class__.__name__)
        if self.on_tick:                                              # the reminder pass for positions still open on a flagged symbol
            try:
                self.on_tick(self.store)
            except Exception as e:  # noqa: BLE001
                log.warning('announcements: tick callback failed (%s)', e.__class__.__name__)
        return new

    def _check_blind(self):
        """No successful poll for ANNOUNCE_BLIND_H hours -> one alert per day (the watcher is fail-open: it never blocks trading by itself)."""
        last = self.store.data.get('last_ok') or 0.0
        now = self._clock()
        if not last:                                                  # never succeeded yet: the blindness clock starts now, no alert on the very first failure
            self.store.data['last_ok'] = now
            self.store.save()
            return
        if now - last < config.ANNOUNCE_BLIND_H * 3600:
            return
        if now - self.store.data.get('blind_alerted', 0.0) < 86400:
            return
        self.store.data['blind_alerted'] = now
        self.store.save()
        if self.on_blind:
            try:
                self.on_blind(last)
            except Exception as e:  # noqa: BLE001
                log.warning('announcements: blind callback failed (%s)', e.__class__.__name__)

    def run_forever(self):
        while not self.stop.is_set():
            try:
                self.poll()
            except Exception as e:  # noqa: BLE001
                log.warning('announcements: poll crashed (%s)', e.__class__.__name__)
            self.stop.wait(float(config.ANNOUNCE_POLL_S))


_WATCHER = None


def start(on_new=None, on_blind=None, on_tick=None):
    """Starts the watcher thread (once). A no-op unless config.ANNOUNCE_WATCHER."""
    global _WATCHER
    if not config.ANNOUNCE_WATCHER or _WATCHER is not None:
        return None
    _WATCHER = Watcher(on_new=on_new, on_blind=on_blind, on_tick=on_tick)
    threading.Thread(target=_WATCHER.run_forever, daemon=True, name='announcements').start()
    return _WATCHER
