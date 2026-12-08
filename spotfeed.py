"""Spot kline feed (spot-418 plan, step 3): the 1H candles, the universe and the prices the hourly cycle needs, from WebSockets + a disk cache, so that in normal
operation the cycle makes NO spot REST call and a ban of the shared egress IP cannot stop it.

  SPOT_FEED=off    nothing is started, nothing is called: byte-identical to the REST-only bot (G2 fingerprints prove it).
  SPOT_FEED=audit  the feed runs; every cycle's REST frames are compared with the feed's frames (exact), the REST universe with the universe the feed would have
                   chosen (mini-ticker 24h quote volume vs ticker/24hr), coverage and ban-related gaps are counted per UTC day (spotcache/audit.json). REST drives.
  SPOT_FEED=on     the feed drives: frames for every coin whose cache is complete and current, REST (the existing fetch_all) ONLY for the others; universe and the
                   price snapshot from the streams, REST fallback when they are stale.

Reuses futfeed's building blocks UNCHANGED (KlineCache, WsStreams, Governor, parse_closed_kline); the spot specifics (REST klines, archive URL, universe) are here.
ISOLATION: imports nothing from the order path (execution, binance_*execution, account_sync, trades, telegram, bot); alerts go out through an injected function.
Only CLOSED candles ever enter the cache (WS `x` flag / archive / REST rows whose close time is in the past): no candle of the running hour can leak into a frame.
"""
import collections
import concurrent.futures
import json
import logging
import os
import re
import threading
import time
import urllib.parse

import numpy as np
import pandas as pd
import requests

import binance
import config
import futfeed as FF
import futures_data as fd
import weightlog

log = logging.getLogger('spotfeed')

GROUP = 'spot'
HOUR_MS = FF.HOUR_MS
# A spot pair may carry a non-ASCII base (e.g. a CJK-named listing): ASCII upper-case/digits OR any non-ASCII letter/digit, never '/', '.', '\' or '_' (the name
# becomes a cache file name and a URL path). futfeed's own SYMBOL_RE (futures, ASCII only) is deliberately untouched.
SYMBOL_RE = re.compile(r'^(?:[A-Z0-9]|[^\x00-\x7f\W_]){1,20}USDT\Z')
WARMUP_MAX_S = 3 * 3600               # after a process start, cycles below the coverage line count as warm-up (shown apart, not in check 2) for at most this long
DIFF_SYMS_KEEP = 20                   # symbols stored per day in audit.json for a frame / universe difference


class SpotKlineCache(FF.KlineCache):
    """futfeed's cache with the spot symbol rule (same files, same atomic writes)."""

    def path(self, sym):
        if not SYMBOL_RE.match(sym or ''):
            raise ValueError(f'invalid symbol {sym!r}')
        return os.path.join(self.root, sym + '.npy')


def quote_stream_url(url):
    """Percent-encodes the non-ASCII part of a combined-stream URL (`.../stream?streams=<lowercase name>@kline_1h/...`): the market-data host only answers the encoded,
    lower-case form (live-checked for a CJK pair); ASCII names come out unchanged."""
    head, sep, tail = url.partition('?streams=')
    if not sep:
        return url
    return head + sep + '/'.join(urllib.parse.quote(p, safe='@_!') for p in tail.split('/'))


KLINES_WEIGHT = 2                     # spot /api/v3/klines request weight (documented)
INFO_FILE = 'exchange_info.json'
AUDIT_FILE = 'audit.json'
UNHEALABLE_FILE = 'unhealable.json'
TICKER_FILE = 'ticker.json'
TICK_SYMBOL_MAX_AGE_S = 3600          # a mini-ticker entry older than this is dropped from the universe (a coin that stopped trading must not keep its last 24h volume)
PRICE_MAX_AGE_S = 300                 # per-symbol freshness for the price check
TICK_MIN_COVERAGE = 0.5               # fresh entries needed, as a fraction of the cached exchangeInfo symbols, before the stream may choose the universe
SEED_TRIED_FILE = 'seed_tried.json'
TICK_MAX_AGE_S = 120                  # a mini-ticker snapshot older than this is not used
INFO_TTL_S = 24 * 3600                # exchangeInfo is asked once a day (the stale copy is used on any failure)
AUDIT_KEEP_DAYS = 30
BOUNDARY_FRAC = 0.02                  # a universe difference on a coin within 2 % of MIN_VOLUME_USD is a boundary flicker, not a selection error
FRAME_COLS = ['open_time', 'open', 'high', 'low', 'close', 'volume', 'quote_volume']
PROMO_DAYS = 7
PROMO_MIN_COMPARED_PER_DAY = 12
CYC_KEEP = 60                          # A29: per-cycle coverage entries kept per UTC day
UNI_REAL_KEEP = 10                     # A29: timestamped check-3 real differences kept per UTC day
PREWARM_FUT_TTL_S = 3600               # A27 F1: the futures map of the pre-warm list is reused this long
PREWARM_EVERY_S = 600                  # A27 F1: the pre-warm list is recomputed from the mini-ticker this often
WS_REBUILD_MINUTES = (15, 50)          # A27 F2: a full stream rebuild only in these minutes of the hour (never near the candle close)
WS_MAX_EXTRA_GROUPS = 4                # ... when this many extra connections were opened for added coins
WS_STALE_MIN, WS_STALE_FRAC = 20, 0.25  # ... or when more coins than max(this, this x subscribed) are subscribed but no longer followed
PROMO_MAX_WARM_PER_DAY = 3            # warm-up cycles tolerated per counted day (a restart costs 1-2); more than that fails check 2


# ---------------------------------------------------------------------------------------------------- REST (backfill only)
class SpotRest:
    """The ONLY place the feed sends a spot REST request. Everything goes through the governor first; a 418/429 aborts the rest of the hour and is registered in
    binance's shared spot back-off (one ban window, one alert, every other spot caller stops too)."""

    def __init__(self, governor, session=None, clock=time.time, sleep=time.sleep):
        self.gov, self.S, self._clock, self._sleep = governor, session or requests.Session(), clock, sleep
        self._last = 0.0
        self.calls = []

    def _gap(self, weight):
        wait = config.SPOTFEED_REST_GAP_S - (self._clock() - self._last)
        if wait > 0:
            self._sleep(wait)
            why = self.gov.check(weight)                          # a ban may have started while we spread the calls
            if why:
                raise FF.Denied(why)
        self._last = self._clock()

    def klines(self, symbol, start_ms, limit):
        """Closed 1H bars from start_ms (float64 [n,7]: t,o,h,l,c,base_vol,quote_vol). Raises Denied (nothing sent), binance.RateLimited or RuntimeError."""
        limit = max(1, min(int(limit), 1000))
        why = self.gov.check(KLINES_WEIGHT)
        if why:
            raise FF.Denied(why)
        self._gap(KLINES_WEIGHT)
        self.gov.charge(KLINES_WEIGHT)
        path = '/api/v3/klines'
        params = {'symbol': symbol, 'interval': '1h', 'startTime': int(start_ms), 'limit': limit}
        base = config.SPOT_BASES[0]
        self.calls.append((path, params))
        r = self.S.get(base + path, params=params, timeout=15)
        hdrs = getattr(r, 'headers', None) or {}
        weightlog.observe(GROUP, path, params, r.status_code, hdrs)
        self.gov.observe_used_weight(hdrs.get('X-MBX-USED-WEIGHT-1M'))
        if r.status_code in (418, 429):
            ra = None
            try:
                ra = float(hdrs.get('Retry-After'))
            except (TypeError, ValueError):
                pass
            self.gov.abort_hour(ra)
            raise binance._register_ban(GROUP, r, base, path)
        r.raise_for_status()
        now_ms = self._clock() * 1000
        srv = _server_ms(hdrs)
        if srv is not None:
            now_ms = min(now_ms, srv)                          # a local clock AHEAD of the exchange must not turn the still-running candle into a 'closed' one
        rows = [(float(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), float(k[7])) for k in r.json()
                if k[6] < now_ms and k[0] + HOUR_MS <= FF.hour_floor_ms(now_ms)]
        return np.array(rows, dtype=np.float64).reshape(-1, 7)

    def exchange_info(self):
        """/api/v3/exchangeInfo (weight 20) through binance._get: honours and feeds the shared back-off."""
        why = self.gov.check(20)
        if why:
            raise FF.Denied(why)
        self.gov.charge(20)
        self.calls.append(('/api/v3/exchangeInfo', {}))
        return binance._get('/api/v3/exchangeInfo', {'permissions': 'SPOT'}, tries=1)


# ---------------------------------------------------------------------------------------------------- archive seed (zero API weight)
def _server_ms(headers):
    """The exchange's own time (ms) from the response `Date` header, or None."""
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(headers.get('Date')).timestamp() * 1000
    except Exception:  # noqa: BLE001
        return None


def spot_archive_url(symbol, period, kind='monthly'):
    return f'{fd.ARCHIVE_BASE}/data/spot/{kind}/klines/{urllib.parse.quote(symbol)}/1h/{urllib.parse.quote(symbol)}-1h-{period}.zip'


def load_spot_archive(symbol, start_ms, end_ms, fetch=None):
    """Closed 1h bars of `symbol` from the data.binance.vision SPOT archive (monthly files, daily files for the months not published yet). NO REST: the last
    day or two are left to the paced backfill. float64 [n,7] sorted and de-duplicated; empty when the archive has nothing."""
    fetch = fetch or fd.fetch_archive_file
    parts, gap_from = [], None
    for ym in fd.month_range(start_ms, end_ms - 1):
        a = fetch(spot_archive_url(symbol, ym))
        if a is None:
            if fd._is_recent(ym, end_ms):
                gap_from = gap_from or fd._month_start_ms(ym)
            continue
        parts.append(a)
    if gap_from is not None:
        t, got = gap_from, False
        while t + 24 * HOUR_MS <= end_ms:
            day = time.strftime('%Y-%m-%d', time.gmtime(t / 1000))
            a = fetch(spot_archive_url(symbol, day, 'daily'))
            if a is None:
                if got:
                    break                                  # the archive ends here (today's file is not published yet)
                t += 24 * HOUR_MS                          # days before the coin's listing have no file: keep looking for the first real day
                continue
            got = True
            parts.append(a)
            t += 24 * HOUR_MS
    if not parts:
        return np.empty((0, 7))
    a = np.concatenate(parts)
    a = a[(a[:, 0] >= start_ms) & (a[:, 0] + HOUR_MS <= end_ms)]
    a = a[np.argsort(a[:, 0], kind='stable')]
    return a[np.r_[True, np.diff(a[:, 0]) > 0]] if len(a) else np.empty((0, 7))


def frame_from(a):
    """float64 [n,7] cache rows -> the DataFrame binance.klines() returns for the same candles (same columns, order, dtypes, `time` column)."""
    a = a[-config.WINDOW_BARS:]
    df = pd.DataFrame({'open_time': a[:, 0], 'open': a[:, 1], 'high': a[:, 2], 'low': a[:, 3], 'close': a[:, 4], 'volume': a[:, 5], 'quote_volume': a[:, 6]})
    df['time'] = pd.to_datetime(df.open_time.astype('int64'), unit='ms')
    return df.drop_duplicates('time').reset_index(drop=True)


def _atomic_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------------------- the feed
class SpotFeed:
    def __init__(self, root=None, rest=None, cache=None, clock=time.time, sleep=time.sleep, alert_fn=None, archive_fn=None, ws_factory=None, fut_fn=None):
        self.root = root or os.path.join(config.DATA_DIR, 'spotcache')
        os.makedirs(self.root, exist_ok=True)
        self.cache = cache or SpotKlineCache(self.root, bars=config.SPOTFEED_CACHE_BARS)
        gov = FF.Governor(per_min=config.SPOTFEED_WEIGHT_PER_MIN, limit=config.SPOTFEED_WEIGHT_LIMIT, pause_frac=config.SPOTFEED_PAUSE_FRAC, clock=clock,
                          backoff_fn=lambda: binance.backoff_remaining(GROUP))
        self.rest = rest or SpotRest(gov, clock=clock, sleep=sleep)
        self.gov = self.rest.gov
        self._clock, self._sleep = clock, sleep
        self._t0, self._warm = clock(), False                # warm-up: cycles below the coverage line right after a process start are counted apart (check 2)
        self.alert_fn = alert_fn
        self._archive_fn = archive_fn or fd.fetch_archive_file
        self._ws_factory = ws_factory
        self._fut_fn = fut_fn or binance.futures_bases
        self.population, self._pop_set = [], frozenset()
        self._cycle_syms = []                                # A27: the cycle's own list (set_population); population = this + the pre-warm coins
        self._prewarm = {}                                   # A27: symbol -> (24h quote volume, last time seen above the pre-warm line)
        self._prewarm_at = 0.0
        self._prewarm_fut = (0.0, None)                      # A27: (time, futures map) - the fapi exchangeInfo is asked at most every PREWARM_FUT_TTL_S
        self._pop_lock = threading.Lock()                    # A27: leaf lock - population / _pop_set / _cycle_syms / _prewarm / _ws_dirty writes
        self._ws_symbols, self._ws_dirty, self._ws_started = (), False, 0.0
        self.ws = None
        self._ws_groups = []                                 # A27 F2: extra connections opened for added coins (the first set keeps running)
        self._ticker_thread = None
        self.tick = {}                                       # symbol -> (last price, 24h quote volume)
        self.tick_at = 0.0
        self._tick_lock = threading.Lock()
        self.info, self.info_at, self.info_error = {}, 0.0, None
        self._pending = collections.defaultdict(list)
        self._pending_lock = threading.Lock()
        self.dirty = {}                                      # symbol -> first missing bar (ms) the WS did not deliver
        self._lock = threading.Lock()
        self._unhealable = self._load_unhealable()           # (symbol, first hole bar) the REST backfill could not fill (no trades that hour); persisted
        self._bf_empty = (None, set())
        self._seed_tried = self._load_json_set(SEED_TRIED_FILE)
        self._seed_pause_until = 0.0
        self._seed_retry = {}                                # symbol -> epoch before which an unverified/incomplete seed is not tried again
        self._info_next_try, self._info_fails = 0.0, 0
        self._audit_lock = threading.RLock()
        self._hole_scan_t = None
        self.tick_first_at = 0.0
        self.days = self._load_audit()
        self._alerted = set()
        self.last_audit = {}
        self.last_backfill = {}
        self.stop = threading.Event()
        self._thread = None
        self._status_t = 0.0
        self._load_info()
        self._load_ticker()

    # ---------------------------------------------------------------- small persistence helpers
    def _load_json_set(self, name):
        try:
            with open(os.path.join(self.root, name), encoding='utf-8') as f:
                return {s for s in json.load(f) if isinstance(s, str) and SYMBOL_RE.match(s)}
        except Exception:  # noqa: BLE001
            return set()

    def _load_unhealable(self):
        try:
            with open(os.path.join(self.root, UNHEALABLE_FILE), encoding='utf-8') as f:
                return {(str(s), int(t)) for s, t in json.load(f) if SYMBOL_RE.match(str(s))}
        except Exception:  # noqa: BLE001
            return set()

    def _save_unhealable(self):
        try:
            _atomic_json(os.path.join(self.root, UNHEALABLE_FILE), sorted([s, t] for s, t in self._unhealable)[-5000:])
        except Exception:  # noqa: BLE001
            pass

    def _load_audit(self):
        try:
            with open(os.path.join(self.root, AUDIT_FILE), encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _save_audit(self):
        try:
            with self._audit_lock:                           # the loop thread (backfill) and the cycle thread (frames/audit) both write it
                for k in sorted(self.days)[:-AUDIT_KEEP_DAYS]:
                    self.days.pop(k, None)
                _atomic_json(os.path.join(self.root, AUDIT_FILE), self.days)
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed: audit file not written (%s)', e.__class__.__name__)

    def _load_info(self):
        try:
            with open(os.path.join(self.root, INFO_FILE), encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d.get('symbols'), dict) and d['symbols']:
                self.info, self.info_at = d['symbols'], float(d.get('at', 0))
        except Exception:  # noqa: BLE001
            pass

    def _day(self):
        key = time.strftime('%Y-%m-%d', time.gmtime(self._clock()))
        with self._audit_lock:
            return self._day_locked(key)

    def _day_locked(self, key):
        return self.days.setdefault(key, dict(cycles=0, compared=0, diff=0, cov_sum=0.0, cov_min=1.0, uni_checks=0, uni_diff=0, uni_boundary=0, ban_gaps=0,
                                              rest_ban_cycles=0, served=0))

    def _is_warm(self):
        """The warm-up rule of check 2: warm from the first cycle at or above SPOTFEED_MIN_COVERAGE, or WARMUP_MAX_S after the process start."""
        return self._warm or self._clock() - self._t0 >= WARMUP_MAX_S

    def _count_cov(self, d, cov, n_symbols, missing=None):
        """Adds one cycle's coverage to the day record. After a process start the cycles below SPOTFEED_MIN_COVERAGE are warm-up (the cache is still being seeded): counted in
        warm_cycles / warm_min, NOT in cov_sum / cov_min, until the first cycle at or above the line or WARMUP_MAX_S after the start. Every later dip counts."""
        with self._audit_lock:                                  # _save_audit dumps the day dicts under this lock: no key may appear mid-dump
            if n_symbols and not self._warm:
                if cov >= config.SPOTFEED_MIN_COVERAGE:
                    self._warm = True
                elif self._clock() - self._t0 < WARMUP_MAX_S:
                    d['warm_cycles'] = d.get('warm_cycles', 0) + 1
                    if cov < d.get('warm_min', 1.0):
                        self._mark_min(d, 'warm_min', cov, n_symbols, missing)
                    self._note_cyc(d, cov, True)
                    return
            self._note_cyc(d, cov, False)
            d['cov_sum'] += cov
            if cov < d['cov_min']:
                self._mark_min(d, 'cov_min', cov, n_symbols, missing)

    def _note_cyc(self, d, cov, warm):
        """A29 (read-out only, never read by the promotion checks): one [UTC time, coverage, warm-up 0/1] entry per cycle, recorded only while SPOTFEED_PREWARM is on (so the
        list starts at the pre-warm deploy). Capped per day. Caller holds _audit_lock."""
        if not getattr(config, 'SPOTFEED_PREWARM', False):
            return
        lst = d.setdefault('cyc', [])
        if len(lst) < CYC_KEEP:
            lst.append([time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self._clock())), round(float(cov), 4), 1 if warm else 0])

    def readout(self, days):
        """A29 (read-only): the coverage of the cycles since the pre-warm deploy (warm-up cycles apart) and every check-3 'real difference' of the given days (with the time and
        the coins where they were recorded: older records only have the day and the coins)."""
        line = config.SPOTFEED_MIN_COVERAGE
        cyc = sorted((c for _, v in days for c in v.get('cyc', [])), key=lambda c: c[0])
        counted = [c for c in cyc if not c[2]]
        streak = 0
        for c in reversed(counted):
            if c[1] < line:
                break
            streak += 1
        real = []
        for k, v in days:
            n = v.get('uni_diff', 0) - v.get('uni_boundary', 0)
            if n > 0:
                real.append(dict(day=k, n=n, syms=list(v.get('uni_syms', [])), at=list(v.get('uni_real', []))))
        return dict(since=cyc[0][0] if cyc else None, cycles=len(counted), warm=len(cyc) - len(counted), cov_min=min((c[1] for c in counted), default=None),
                    below=sum(1 for c in counted if c[1] < line), streak=streak, real=real)

    def _mark_min(self, d, key, cov, n_symbols, missing):
        """A13 (diagnostic only, never read by the checks): a new daily minimum remembers WHEN it happened and WHICH coins the feed could not serve. Caller holds _audit_lock."""
        d[key] = cov
        d[key + '_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self._clock()))
        d[key + '_pop'] = n_symbols
        d[key + '_missing'] = sorted(str(s) for s in (missing or []))[:DIFF_SYMS_KEEP]

    def note_effective(self, got, n_symbols):
        """A13 (diagnostic only): the cycle's coverage AFTER the REST fallback - symbols that ended up with a frame, from the feed or from REST. Never raises."""
        try:
            if not n_symbols:
                return
            eff = min(1.0, got / n_symbols)
            d = self._day()
            with self._audit_lock:
                d['eff_cycles'] = d.get('eff_cycles', 0) + 1
                d.setdefault('eff_min', 1.0)
                if eff < d.get('eff_min', 1.0):
                    d['eff_min'] = eff
                    d['eff_min_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self._clock()))
            self._save_audit()
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed: effective coverage not noted (%s)', e.__class__.__name__)

    def _keep_syms(self, d, key, syms):
        """Remembers (per UTC day, capped) which symbols differed, so a failed check can be explained from audit.json."""
        with self._audit_lock:
            have = d.setdefault(key, [])
            for s in syms:
                if s not in have and len(have) < DIFF_SYMS_KEEP:
                    have.append(s)

    # ---------------------------------------------------------------- population + websocket
    def target_t(self, now=None):
        """Open time (ms) of the last CLOSED 1H candle."""
        return FF.hour_floor_ms((self._clock() if now is None else now) * 1000) - HOUR_MS

    def set_population(self, symbols):
        cyc = [s for s in dict.fromkeys(symbols) if SYMBOL_RE.match(s or '')]
        with self._pop_lock:                                 # A27: the cycle thread and the feed loop (pre-warm) both rebuild the population
            self._cycle_syms = cyc
            self._apply_population()

    def _apply_population(self):
        """population = the cycle's list, then (SPOTFEED_PREWARM only) the pre-warm coins by 24h quote volume. Flag off: exactly the cycle's list, as before.
        Caller holds _pop_lock."""
        new = list(self._cycle_syms)
        if config.SPOTFEED_PREWARM and self._prewarm:
            have = set(new)
            new += [s for s, _v in sorted(self._prewarm.items(), key=lambda kv: (-kv[1][0], kv[0])) if s not in have]
        if frozenset(new) != self._pop_set:
            self.population, self._pop_set = new, frozenset(new)
            self._ws_dirty = True

    def refresh_prewarm(self, now=None):
        """A27 F1: every PREWARM_EVERY_S, the coins above SPOTFEED_PREWARM_FRAC x MIN_VOLUME_USD by the feed's OWN mini-ticker (same selection code and filters as the
        universe, a lower line) join the population, so they are streamed and seeded before they cross MIN_VOLUME_USD. A coin stays SPOTFEED_PREWARM_KEEP_S after it
        was last above the line; at most SPOTFEED_PREWARM_MAX coins. Nothing changes while the ticker / exchangeInfo / futures map is not ready. Never raises."""
        now = self._clock() if now is None else now
        try:
            if not config.SPOTFEED_PREWARM or now - self._prewarm_at < PREWARM_EVERY_S:
                return False
            if not self.info or not self.ticker_fresh(now):
                return False
            snap = self._fresh_ticks(TICK_SYMBOL_MAX_AGE_S, now)
            if sum(1 for s in snap if s in self.info) < TICK_MIN_COVERAGE * len(self.info):
                return False
            self._prewarm_at = now                               # one attempt per PREWARM_EVERY_S, whatever happens below (no retry every 5 s on a futures outage)
            fut = None
            if config.FUTURES_ONLY:
                if self._prewarm_fut[1] is None or now - self._prewarm_fut[0] >= PREWARM_FUT_TTL_S:
                    got = self._fut_fn()
                    if got is not None:
                        self._prewarm_fut = (now, got)
                fut = self._prewarm_fut[1]
                if fut is None:
                    return False                                 # without the futures map the list would include coins the universe never takes
            tick = [{'symbol': s, 'quoteVolume': str(q)} for s, (_p, q, _t) in snap.items() if s in self.info]
            new = dict(self._prewarm)                            # built apart, published once under the lock
            for r in binance.universe_from(self.info, tick, fut, min_volume=config.SPOTFEED_PREWARM_FRAC * config.MIN_VOLUME_USD):
                if r['qv'] > 0:
                    new[r['symbol']] = (r['qv'], now)
            keep = sorted(((s, v) for s, v in new.items() if now - v[1] <= config.SPOTFEED_PREWARM_KEEP_S), key=lambda kv: (-kv[1][0], kv[0]))
            with self._pop_lock:
                self._prewarm = dict(keep[:max(0, config.SPOTFEED_PREWARM_MAX)])
                self._apply_population()
            return True
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed: pre-warm list not refreshed (%s)', e.__class__.__name__)
            return False

    def _wrap_factory(self):
        base_factory = self._ws_factory or FF.WsStreams._default_factory

        def factory(url, on_message):
            fut = config.BINANCE_FUTURES_WS_BASE.rstrip('/')
            if url.startswith(fut):                              # futfeed's stream_url builds the futures host: swap in the spot market-data host
                url = config.SPOT_WS_BASE.rstrip('/') + url[len(fut):]
            return base_factory(quote_stream_url(url), on_message)
        return factory

    def ensure_ws(self, now=None):
        """(Re)starts the kline streams when the population changed (at most every 10 minutes) or never started."""
        now = self._clock() if now is None else now
        if not self.population:
            return
        if self.ws is not None and config.SPOTFEED_PREWARM:
            self._ensure_ws_incremental(now)
            return
        if self.ws is not None and not (self._ws_dirty and now - self._ws_started >= 600):
            return
        self._ws_full_start(now)

    def _ws_full_start(self, now):
        for g in [self.ws] + self._ws_groups:
            if g is not None:
                g.shutdown()
        self._ws_groups = []
        with self._pop_lock:
            syms = tuple(sorted(self.population))
            self._ws_dirty = False                               # a population change after this snapshot marks it dirty again
        self.ws = self._new_ws()
        try:
            self.ws.start(list(syms))
        except Exception:
            self._ws_dirty = True                                # a failed start is retried (as before the snapshot moved)
            raise
        self._ws_symbols, self._ws_started = syms, now

    def _new_ws(self):
        return FF.WsStreams(self.handle_ws_message, ws_factory=self._wrap_factory(), per_conn=config.SPOTFEED_STREAMS_PER_CONN, clock=self._clock)

    def _ensure_ws_incremental(self, now):
        """A27 F2: a coin added to the population gets its stream on an EXTRA connection at once - the running connections (and the closed candles they are about to
        deliver) are never torn down for it. Coins that left stay subscribed (their messages are ignored). A full rebuild (drops the leftovers, merges the extra
        connections) happens only between WS_REBUILD_MINUTES - never around the candle close - and only when there are too many extra connections or leftovers."""
        if not self._ws_dirty:
            return
        with self._pop_lock:
            pop, pop_set = list(self.population), self._pop_set
            self._ws_dirty = False                               # a set_population after this snapshot sets it again (never lost)
        subscribed = set(self._ws_symbols)
        added = sorted(s for s in pop if s not in subscribed)
        stale = subscribed - pop_set
        if added:
            g = self._new_ws()
            try:
                g.start(added)
            except Exception:
                self._ws_dirty = True                            # retried on the next tick
                raise
            self._ws_groups.append(g)
            self._ws_symbols = tuple(sorted(subscribed | set(added)))
            log.info('spotfeed: %d coin(s) added on an extra connection (no reconnect): %s', len(added), ', '.join(added[:10]))
        lo, hi = WS_REBUILD_MINUTES
        too_many = len(self._ws_groups) >= WS_MAX_EXTRA_GROUPS or len(stale) > max(WS_STALE_MIN, WS_STALE_FRAC * len(self._ws_symbols))
        if too_many and lo <= time.gmtime(now).tm_min < hi and now - self._ws_started >= 600:
            log.info('spotfeed: stream rebuild (%d extra connection(s), %d coin(s) no longer followed)', len(self._ws_groups), len(stale))
            self._ws_full_start(now)
            return
        if stale:
            self._ws_dirty = True

    def handle_ws_message(self, raw):
        p = FF.parse_closed_kline(raw)
        if p is None:
            return
        sym, bar = p
        if sym not in self._pop_set:
            return
        with self._pending_lock:
            self._pending[sym].append(bar)                   # memory only: the WS thread does no file I/O

    def flush_pending(self):
        """Writes the queued candles, one merge per coin. A candle after a hole marks the hole for the paced backfill. Returns the number of coins written."""
        with self._pending_lock:
            batch, self._pending = self._pending, collections.defaultdict(list)
        n = 0
        for sym, bars in batch.items():
            try:
                last = self.cache.last_t(sym)
                first_new = min(b[0] for b in bars)
                if last is not None and first_new > last + HOUR_MS:
                    with self._lock:
                        self.dirty.setdefault(sym, last + HOUR_MS)
                self.cache.merge(sym, np.array(bars, dtype=np.float64))
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning('spotfeed: merge %s failed (%s)', sym, e.__class__.__name__)
        return n

    # ---------------------------------------------------------------- mini-ticker stream (universe volume + prices)
    def handle_ticker_message(self, raw):
        try:
            d = json.loads(raw)
            d = d.get('data', d) if isinstance(d, dict) else d
            now = self._clock()
            upd = {}
            for x in d:
                s = x.get('s')
                if s and SYMBOL_RE.match(s):
                    upd[s] = (float(x['c']), float(x['q']), now)
            if upd:
                with self._tick_lock:
                    self.tick.update(upd)
                    self.tick_at = now
                    self.tick_first_at = self.tick_first_at or now
        except Exception:  # noqa: BLE001
            pass

    def _ticker_loop(self):
        attempt = 0
        factory = self._wrap_factory()
        while not self.stop.is_set():
            started = self._clock()
            try:
                conn = factory(config.SPOT_WS_BASE.rstrip('/') + '/ws/!miniTicker@arr', self.handle_ticker_message)
                self._ticker_conn = conn
                conn.run()
            except Exception as e:  # noqa: BLE001
                log.warning('spotfeed ticker stream failed: %s', e.__class__.__name__)
            if self.stop.is_set():
                return
            attempt = 0 if self._clock() - started > 300 else attempt + 1
            self._sleep(FF.WS_BACKOFF[min(max(attempt, 1), len(FF.WS_BACKOFF)) - 1])

    def ticker_fresh(self, now=None):
        now = self._clock() if now is None else now
        return bool(self.tick) and now - self.tick_at <= TICK_MAX_AGE_S

    def _fresh_ticks(self, max_age, now=None):
        now = self._clock() if now is None else now
        with self._tick_lock:
            return {s: v for s, v in self.tick.items() if now - v[2] <= max_age}

    def universe(self):
        """The universe the REST path would choose, from the mini-ticker 24h quote volume + the cached exchangeInfo. The stream only carries symbols that changed in a
        second, so it must have SEEN most pairs (TICK_MIN_COVERAGE of the cached exchangeInfo, each entry no older than TICK_SYMBOL_MAX_AGE_S) before it may choose.
        None when a stream/cache is not ready (the caller then uses REST)."""
        if not self.info or not self.ticker_fresh():
            return None
        snap = self._fresh_ticks(TICK_SYMBOL_MAX_AGE_S)
        if sum(1 for s in snap if s in self.info) < TICK_MIN_COVERAGE * len(self.info):
            return None
        tick = [{'symbol': s, 'quoteVolume': str(q)} for s, (_p, q, _t) in snap.items() if s in self.info]
        fut = self._fut_fn() if config.FUTURES_ONLY else None
        return binance.universe_from(self.info, tick, fut)

    def prices(self, required=None):
        """{symbol: last price} from the mini-ticker (entries no older than PRICE_MAX_AGE_S), or None when the stream is stale or ANY `required` symbol has no fresh
        price (the caller then uses REST: a coin silently missing from the price check would lose its contract-scale verification)."""
        if not self.ticker_fresh():
            return None
        out = {s: v[0] for s, v in self._fresh_ticks(PRICE_MAX_AGE_S).items()}
        if required and any(s not in out for s in required):
            return None
        return out

    def save_ticker(self):
        """Persists the mini-ticker snapshot (per-symbol timestamps kept) so a restart can choose the universe without a REST call."""
        try:
            with self._tick_lock:
                snap = {s: list(v) for s, v in self.tick.items()}
            _atomic_json(os.path.join(self.root, TICKER_FILE), snap)
        except Exception:  # noqa: BLE001
            pass

    def _load_ticker(self):
        try:
            with open(os.path.join(self.root, TICKER_FILE), encoding='utf-8') as f:
                d = json.load(f)
            snap = {s: (float(v[0]), float(v[1]), float(v[2])) for s, v in d.items() if SYMBOL_RE.match(s)}
            if snap:
                self.tick = snap
                self.tick_at = max(v[2] for v in snap.values())
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------- exchangeInfo (once a day, stale copy on failure)
    def info_due(self, now=None):
        now = self._clock() if now is None else now
        return (not self.info or now - self.info_at >= INFO_TTL_S) and now >= self._info_next_try

    def refresh_info(self):
        try:
            raw = self.rest.exchange_info()
            parsed = binance.parse_spot_info(raw)
            if not parsed:
                raise ValueError('empty exchangeInfo')
            self.info, self.info_at, self.info_error = parsed, self._clock(), None
            self._info_fails, self._info_next_try = 0, 0.0
            _atomic_json(os.path.join(self.root, INFO_FILE), {'at': self.info_at, 'symbols': parsed})
            return True
        except Exception as e:  # noqa: BLE001  (Denied / RateLimited / network / parse: keep the stale copy, never empty the universe)
            self.info_error = getattr(e, 'reason', None) or e.__class__.__name__
            self._info_fails += 1
            self._info_next_try = self._clock() + min(3600, 300 * 2 ** (self._info_fails - 1))      # 5, 10, 20 ... minutes: never every loop tick
            return False

    # ---------------------------------------------------------------- seeding (archive only: zero API weight)
    def disk_ok(self):
        return self.cache.disk_bytes() < config.SPOTFEED_MAX_DISK_MB * 1024 * 1024

    def needs_seed(self, sym):
        return (self.cache.index(sym)[0] < config.WINDOW_BARS and sym not in self._seed_tried and self._clock() >= self._seed_retry.get(sym, 0.0))

    def is_seeded(self, sym):
        n = self.cache.index(sym)[0]
        return n >= config.WINDOW_BARS or (n > 0 and sym in self._seed_tried)

    def seed_symbol(self, sym, now_ms=None):
        now_ms = FF.hour_floor_ms(now_ms if now_ms is not None else self._clock() * 1000)
        if not self.disk_ok():
            return 'disk_full'
        start = now_ms - (self.cache.bars + 100) * HOUR_MS
        a = load_spot_archive(sym, start, now_ms, fetch=self._archive_fn)
        if len(a):
            self.cache.merge(sym, a[:, :7])                       # the bars are on disk FIRST: a crash before the next line re-seeds the coin
        if len(a) < self.cache.bars:
            # a young coin (or a short/failed archive): it may only be SERVED with fewer than WINDOW_BARS bars when its first bar IS the exchange's first bar,
            # otherwise REST would return history the feed does not have. One governed REST call (startTime=0, limit=1) settles it.
            try:
                first = self.rest.klines(sym, 0, 1)
            except Exception:  # noqa: BLE001  (Denied / ban / network: unverified -> not served, asked again later)
                self._seed_retry[sym] = self._clock() + 3600
                return 'unverified'
            if not len(first) or not len(a) or a[0, 0] > first[0, 0]:
                self._seed_retry[sym] = self._clock() + 3600
                return 'incomplete'
        with self._lock:
            self._seed_tried.add(sym)
        try:
            _atomic_json(os.path.join(self.root, SEED_TRIED_FILE), sorted(self._seed_tried))
        except Exception:  # noqa: BLE001
            pass
        return 'seeded'

    def seed_some(self, max_seconds=30.0):
        """Seeds coins in population order with a small pool until the slice is used. Returns the number still needing a seed."""
        left = [s for s in self.population if self.needs_seed(s)]
        if not left or self._clock() < self._seed_pause_until:
            return len(left)
        t0, halt = self._clock(), threading.Event()

        def work(sym):
            if halt.is_set() or self.stop.is_set() or self._clock() - t0 > max_seconds:
                return
            try:
                if self.seed_symbol(sym) == 'disk_full':
                    halt.set()
            except fd.RateLimited:
                self._seed_pause_until = self._clock() + 300
                halt.set()
            except Exception as e:  # noqa: BLE001
                log.warning('spotfeed: seed %s failed (%s)', sym, e.__class__.__name__)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, config.SPOTFEED_SEED_WORKERS), thread_name_prefix='spotseed') as ex:
            list(ex.map(work, left[:200]))
        return len([s for s in self.population if self.needs_seed(s)])

    # ---------------------------------------------------------------- REST backfill (gaps only, governed)
    def backfill(self, target_t, max_seconds=25.0):
        """Fetches exactly the missing bars up to target_t for seeded coins that are behind or have WS holes. The first Denied/ban ends the pass. Returns
        {'requests','denied'}; self.last_backfill also carries `left` = coins still behind."""
        self.flush_pending()
        sent, denied, fails = 0, None, 0
        t_end = self._clock() + max_seconds
        if self._bf_empty[0] != target_t:
            self._bf_empty = (target_t, set())
        empty = self._bf_empty[1]
        if self._hole_scan_t != target_t:                          # once per hour: holes inside the cache the WS never noticed go back to the paced backfill
            self._hole_scan_t = target_t
            for s in self.population:
                if self.is_seeded(s):
                    h = [x for x in self.cache.holes(s) if (s, x[0]) not in self._unhealable]
                    if h:
                        with self._lock:
                            self.dirty.setdefault(s, h[0][0])
        for s in self.population:
            if s in empty or not self.is_seeded(s):
                continue
            if self._clock() >= t_end:
                denied = denied or 'slice'
                break
            last = self.cache.last_t(s)
            with self._lock:
                frm = self.dirty.get(s)
            if last is None or (frm is None and last >= target_t):
                continue
            start = frm if frm is not None else last + HOUR_MS
            missing = int((target_t - start) // HOUR_MS) + 1
            if missing <= 0:
                with self._lock:
                    self.dirty.pop(s, None)
                continue
            try:
                bars = self.rest.klines(s, start, min(missing + 2, 1000))
            except FF.Denied as d:
                denied = d.reason
                break
            except binance.RateLimited:
                denied = 'rate_limited'
                break
            except Exception as e:  # noqa: BLE001
                log.warning('spotfeed: backfill %s failed (%s)', s, e.__class__.__name__)
                fails += 1
                if fails >= 5:
                    denied = 'errors'
                    break
                continue
            fails = 0
            sent += 1
            if len(bars):
                self.cache.merge(s, bars)
            else:
                empty.add(s)
            capped = missing + 2 > 1000 and len(bars) >= 1000
            reach = int(bars[-1, 0]) if len(bars) else None
            if frm is not None and reach is not None:           # an EMPTY answer proves nothing (lag, a skewed clock): only bars that span the hole do
                for h_from, _k in self.cache.holes(s):
                    if h_from >= frm and h_from < reach and (not capped or h_from <= reach):
                        self._unhealable.add((s, h_from))
                        self._save_unhealable()
            with self._lock:
                if capped:
                    self.dirty[s] = reach + HOUR_MS
                elif len(bars) < missing + 2 or self.cache.holes(s) == []:
                    self.dirty.pop(s, None)
        counted = self._cycle_syms if config.SPOTFEED_PREWARM else self.population      # A27: a pre-warm coin still behind is not a ban gap of the cycle (check 4)
        left = sum(1 for s in counted if s not in empty and self.is_seeded(s) and (self.cache.last_t(s) or 0) < target_t)
        self.last_backfill = {'t': target_t, 'requests': sent, 'denied': denied, 'left': left}
        if left and denied in ('fapi_backoff', 'hour_aborted', 'rate_limited'):
            self._day()['ban_gaps'] += 1                           # a gap the feed could not heal because of a ban (promotion check 4)
            self._save_audit()
        return {'requests': sent, 'denied': denied}

    # ---------------------------------------------------------------- frames for the cycle
    def _feed_frame(self, sym, target_t):
        """The coin's frame when its cache is current (last bar == target_t), complete (WINDOW_BARS rows or a seeded young coin) and without holes (except the
        ones REST proved empty); else None (the caller fetches it by REST)."""
        if not SYMBOL_RE.match(sym or ''):
            return None
        n, last = self.cache.index(sym)
        if last != target_t or n == 0:
            return None
        if n < config.WINDOW_BARS and sym not in self._seed_tried:
            return None
        a = self.cache.load(sym)[-config.WINDOW_BARS:]
        if not len(a) or not np.isfinite(a).all():
            return None
        if len(a) >= 2:
            d = np.diff(a[:, 0])
            for i in np.nonzero(d != HOUR_MS)[0]:
                if d[i] <= 0 or (sym, int(a[i, 0]) + HOUR_MS) not in self._unhealable:
                    return None
        return frame_from(a)

    def frames(self, symbols, now=None):
        """({symbol: DataFrame}, [symbols the feed cannot serve]) in the order of `symbols`. Never raises into the cycle's data path (the caller wraps it)."""
        self.flush_pending()                              # WS candles queued in the last seconds are visible to this cycle
        target = self.target_t(now)
        out, missing = {}, []
        for s in symbols:
            fr = self._feed_frame(s, target)
            if fr is None:
                missing.append(s)
            else:
                out[s] = fr
        d = self._day()
        d['cycles'] += 1
        d['served'] += len(out)
        cov = len(out) / len(symbols) if symbols else 1.0
        self._count_cov(d, cov, len(symbols), missing)
        self._save_audit()
        return out, missing

    # ---------------------------------------------------------------- audit (SPOT_FEED=audit)
    def audit_frames(self, data, symbols, rest_failed=False, now=None):
        """Compares the REST frames the cycle used with the frames the feed would have served: exact equality on every column of every row. Never raises."""
        target = int(data['BTCUSDT'].open_time.iloc[-1]) if 'BTCUSDT' in data and len(data['BTCUSDT']) else self.target_t(now)
        d = self._day()
        d['cycles'] += 1
        ready, compared, diffs, not_ready, got = 0, 0, [], [], 0
        for s in symbols:
            fr = self._feed_frame(s, target)
            if s in data and len(data[s]):
                got += 1                                  # A13: REST (which drives in audit) has a frame for it, whatever the feed has
            if fr is None:
                not_ready.append(s)
                continue
            ready += 1
            df = data.get(s)
            if df is None or not len(df):
                continue
            compared += 1
            a, b = fr[FRAME_COLS].to_numpy(), df[FRAME_COLS].to_numpy()
            if a.shape != b.shape or not np.array_equal(a, b):
                diffs.append(s)
        cov = ready / len(symbols) if symbols else 1.0
        d['compared'] += compared
        d['diff'] += len(diffs)
        if diffs:
            self._keep_syms(d, 'diff_syms', diffs)
        self._count_cov(d, cov, len(symbols), not_ready)
        self.note_effective(got, len(symbols))
        if rest_failed:
            d['rest_ban_cycles'] += 1
        self.last_audit = dict(t=target, symbols=len(symbols), ready=ready, compared=compared, diffs=diffs[:10], coverage=cov)
        self._save_audit()
        if diffs and 'frames' not in self._alerted and self.alert_fn:
            self._alerted.add('frames')
            self.alert_fn(f"⚠️ سبوت فيد (audit): {len(diffs)} عملة اتختلفت شموعها عن REST: {', '.join(diffs[:5])}")
        return self.last_audit

    def audit_universe(self, rest_rows):
        """Compares the REST universe with the one the feed would have chosen at the same moment (mini-ticker quote volume vs ticker/24hr)."""
        if config.SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM and not self._is_warm():
            d = self._day()
            d['uni_warm_skips'] = d.get('uni_warm_skips', 0) + 1                      # not a check: the feed is still filling its ticker snapshot after a start
            self._save_audit()
            log.info('spotfeed universe audit skipped: feed not warm yet (%.0f s since start)', self._clock() - self._t0)
            return None
        mine = self.universe()
        if mine is None:
            return None
        a, b = {r['symbol']: r['qv'] for r in rest_rows}, {r['symbol']: r['qv'] for r in mine}
        diff = sorted(set(a) ^ set(b))
        thr = config.MIN_VOLUME_USD
        boundary = [s for s in diff if abs((a.get(s) if s in a else b.get(s)) - thr) <= BOUNDARY_FRAC * thr or
                    abs((b.get(s) if s in b else a.get(s)) - thr) <= BOUNDARY_FRAC * thr]
        if diff:                                                                                  # report only: the proof for the next check-3 difference is in the log
            log.warning('spotfeed universe audit difference (%s, line %.0f): %s', 'boundary only' if len(boundary) == len(diff) else 'REAL', thr,
                        '; '.join(f"{s} rest_qv={a.get(s)} feed_qv={b.get(s)}" for s in diff[:20]))
        d = self._day()
        d['uni_checks'] += 1
        d['uni_diff'] += 1 if diff else 0
        d['uni_boundary'] += 1 if diff and len(boundary) == len(diff) else 0
        if diff and len(boundary) != len(diff):
            real = [s for s in diff if s not in boundary]
            self._keep_syms(d, 'uni_syms', real)
            with self._audit_lock:                                                                  # A29 (read-out only): WHEN and WHICH coins, per real difference
                lst = d.setdefault('uni_real', [])
                if len(lst) < UNI_REAL_KEEP:
                    lst.append([time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self._clock())), real[:DIFF_SYMS_KEEP]])
        self._save_audit()
        res = dict(rest=len(a), feed=len(b), diff=diff[:10], boundary_only=bool(diff) and len(boundary) == len(diff))
        self.last_audit['universe'] = res
        if diff and not res['boundary_only'] and 'universe' not in self._alerted and self.alert_fn:
            self._alerted.add('universe')
            self.alert_fn(f"⚠️ سبوت فيد (audit): اختيار العملات اختلف عن REST: {', '.join(diff[:5])}")
        return res

    def promotion(self):
        """The four promotion checks over the last PROMO_DAYS UTC days that have data (Ahmed 2026-11-18)."""
        days = [(k, v) for k, v in sorted(self.days.items()) if v.get('compared', 0) >= PROMO_MIN_COMPARED_PER_DAY][-PROMO_DAYS:]
        compared = sum(v['compared'] for _, v in days)
        diff = sum(v['diff'] for _, v in days)
        covs = [v['cov_min'] for _, v in days]
        cov_min = min(covs) if covs else None
        warm = sum(v.get('warm_cycles', 0) for _, v in days)
        warm_min = min([v['warm_min'] for _, v in days if 'warm_min' in v], default=None)
        cov_mean = (sum(v['cov_sum'] for _, v in days) / max(1, sum(v['cycles'] - v.get('warm_cycles', 0) for _, v in days))) if days else None
        uni_checks = sum(v['uni_checks'] for _, v in days)
        uni_bad = sum(v['uni_diff'] - v['uni_boundary'] for _, v in days)
        ban_gaps = sum(v['ban_gaps'] for _, v in days)
        c1 = compared > 0 and diff == 0
        c2 = cov_min is not None and cov_min >= config.SPOTFEED_MIN_COVERAGE
        c3 = uni_checks > 0 and uni_bad == 0
        c4 = ban_gaps == 0
        counted = sum(v['cycles'] - v.get('warm_cycles', 0) for _, v in days)
        c2 = c2 and counted > 0 and warm <= PROMO_MAX_WARM_PER_DAY * len(days)            # a feed that keeps restarting / never warms up is not 'ready'
        worst = min(days, key=lambda kv: kv[1]['cov_min'])[1] if days else {}
        effs = [v['eff_min'] for _, v in days if 'eff_min' in v]
        return dict(days_rows=days, min_at=worst.get('cov_min_at'), min_pop=worst.get('cov_min_pop'), min_missing=worst.get('cov_min_missing') or [], eff_min=min(effs) if effs else None,
                    days=len(days), compared=compared, diff=diff, cov_min=cov_min, cov_mean=cov_mean, warm_cycles=warm, warm_min=warm_min, uni_checks=uni_checks, uni_bad=uni_bad, ban_gaps=ban_gaps,
                    checks=(c1, c2, c3, c4), ready=len(days) >= PROMO_DAYS and c1 and c2 and c3 and c4)

    def status_text(self):
        """/spotfeed (Arabic; exact text tested)."""
        pr = self.promotion()
        age = (self._clock() - self.tick_at) if self.tick_at else None
        la = self.last_audit or {}
        mk = lambda ok: '✅' if ok else '❌'  # noqa: E731
        cov = '؟' if pr['cov_min'] is None else f"{pr['cov_min'] * 100:.1f}%"
        wcov = '؟' if pr['warm_min'] is None else f"{pr['warm_min'] * 100:.1f}%"
        lines = [f"🛰 <b>فيد السبوت</b> (الوضع: {config.SPOT_FEED})",
                 f"ملفات الكاش / العملات المتابَعة: {len(self.cache.symbols())} / {len(self.population)} | WS: {len(self._ws_symbols)} عملة | آخر تيكر: {'؟' if age is None else f'{age:.0f} ث'}",
                 f"آخر دورة: تغطية {la.get('ready', 0)}/{la.get('symbols', 0)} | قورنت {la.get('compared', 0)} | مختلفة {len(la.get('diffs', []))}",
                 f"التدقيق (آخر {PROMO_DAYS} أيام فيها بيانات): {pr['days']}/{PROMO_DAYS} يوم",
                 f"{mk(pr['checks'][0])} 1. الشموع المقفولة مطابقة لـ REST: قورنت {pr['compared']} | مختلفة {pr['diff']}",
                 f"{mk(pr['checks'][1])} 2. التغطية ≥ {config.SPOTFEED_MIN_COVERAGE * 100:.0f}%: أقل تغطية {cov}",
                 f"   إحماء بعد التشغيل (مش محسوب في الفحص 2): {pr['warm_cycles']} دورة | أقل تغطية {wcov}",
                 f"{mk(pr['checks'][2])} 3. اختيار العملات مطابق (24h quote volume مقابل ticker/24hr): فحوصات {pr['uni_checks']} | اختلافات حقيقية {pr['uni_bad']}",
                 f"{mk(pr['checks'][3])} 4. مفيش فجوات بسبب حظر: {pr['ban_gaps']}",
                 '✅ جاهز للتحويل من audit إلى on' if pr['ready'] else '⏳ لسه مش جاهز للتحويل إلى on']
        if pr.get('min_at'):                                         # A13: shown only once a minimum has been recorded
            lines.append(f"   أقل تغطية حصلت: {pr['min_at']} من {pr['min_pop']} عملة | ناقص: {', '.join(pr['min_missing']) or '؟'}")
        if pr.get('eff_min') is not None:
            lines.append(f"   أقل تغطية فعلية بعد REST: {pr['eff_min'] * 100:.1f}% (للمعلومة فقط - مش داخلة في الفحص 2)")
        try:
            lines.extend(self._readout_lines(pr))
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed: read-out failed (%s)', e.__class__.__name__)
        return '\n'.join(lines)

    def _readout_lines(self, pr):
        """A29: the evidence lines of /spotfeed (nothing is shown when there is nothing to show)."""
        ro = self.readout(pr['days_rows'])
        out = []
        if ro['since']:
            mn = '؟' if ro['cov_min'] is None else f"{ro['cov_min'] * 100:.1f}%"
            out.append(f"📈 دورات منذ تفعيل pre-warm ({ro['since']}): {ro['cycles']} دورة | أقل تغطية {mn} | دورات أقل من {config.SPOTFEED_MIN_COVERAGE * 100:.0f}%: {ro['below']} | "
                       f"آخر سلسلة نظيفة: {ro['streak']} دورة | إحماء: {ro['warm']}")
        for r in ro['real']:
            when = ' ; '.join(f"{t} {', '.join(c)}" for t, c in r['at']) if r['at'] else f"الوقت غير مسجل | {', '.join(r['syms']) or '؟'}"
            out.append(f"🔎 اختلاف حقيقي (الفحص 3) {r['day']} × {r['n']}: {when}")
        return out

    # ---------------------------------------------------------------- loop
    def tick_once(self):
        """One loop iteration; never raises."""
        try:
            now = self._clock()
            self.flush_pending()
            self.refresh_prewarm(now)                         # A27 F1: no-op unless SPOTFEED_PREWARM
            self.ensure_ws(now)
            if self.info_due(now) and (not self.info or time.gmtime(now).tm_min >= 30):
                self.refresh_info()
            if any(self.needs_seed(s) for s in self.population):
                self.seed_some(20.0)
            into = now % 3600
            if into >= config.SPOTFEED_BUILD_GRACE_S:
                self.backfill(self.target_t(now), max_seconds=20.0)
            if now - getattr(self, '_tick_saved', 0.0) >= 300:
                self._tick_saved = now
                self.save_ticker()
            if now - self._status_t >= 3600:
                self._status_t = now
                log.info('spotfeed: %s', self.status_text().replace('\n', ' | '))
        except Exception as e:  # noqa: BLE001
            log.warning('spotfeed loop error (%s)', e.__class__.__name__)

    def _loop(self):
        while not self.stop.is_set():
            self.tick_once()
            self.stop.wait(5.0)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True, name='spotfeed')
        self._thread.start()
        self._ticker_thread = threading.Thread(target=self._ticker_loop, daemon=True, name='spotfeed-ticker')
        self._ticker_thread.start()
        return self

    def shutdown(self):
        self.stop.set()
        for g in [self.ws] + self._ws_groups:
            if g is not None:
                g.shutdown()
        try:
            self._ticker_conn.close()
        except Exception:  # noqa: BLE001
            pass

    def wait_universe(self, seconds, sleep=time.sleep, clock=time.monotonic, stop=None):
        """A49 (startup only, SPOTFEED_STARTUP_WAIT_S > 0): waits until the LIVE stream can choose the universe (universe() is not None). The ticker
        restored from disk makes self.tick non-empty at once, so wait_ready() returns before any fresh data after a deploy gap > TICK_MAX_AGE_S and the
        startup universe went to REST (12-08: a refused REST call left 0 coins). True when ready."""
        end = clock() + seconds
        while clock() < end:
            if stop is not None and stop.is_set():
                return False                                   # SIGTERM: the shutdown cleanup must run
            try:
                if self.info and self.ticker_fresh():           # the cheap checks of universe(), no futures exchangeInfo call (review)
                    snap = self._fresh_ticks(TICK_SYMBOL_MAX_AGE_S)
                    if sum(1 for s in snap if s in self.info) >= TICK_MIN_COVERAGE * len(self.info):
                        return True
            except Exception:  # noqa: BLE001
                pass
            sleep(0.5)
        return False

    def wait_ready(self, seconds=10.0):
        """Waits (startup only) for the first mini-ticker snapshot. True when the streams delivered something."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.tick:
                return True
            time.sleep(0.2)
        return bool(self.tick)


_FEED = None
_FEED_LOCK = threading.Lock()


def start(alert_fn=None):
    """Creates and starts the process-wide feed (a no-op returning None when SPOT_FEED=off). Never raises."""
    global _FEED
    try:
        if config.SPOT_FEED == 'off':
            return None
        with _FEED_LOCK:
            if _FEED is None:
                _FEED = SpotFeed(alert_fn=alert_fn).start()
            return _FEED
    except Exception as e:  # noqa: BLE001
        log.warning('spotfeed start failed (%s)', e.__class__.__name__)
        return None


def get_feed():
    return _FEED if config.SPOT_FEED != 'off' else None
