"""A20 futures data recorder, first slice (docs/DESIGN_FUTURES_RECORDER.md build order 0 + 1): RECORD-ONLY, public endpoints only, no key, default OFF.

Runs as its OWN process / Railway service (`python futrec.py`, start command of that service; the bot never imports it). It imports no bot / execution / trades / telegram / journal module
and no config module: its settings come from FUTREC_* environment variables. Every hour at HH:00 + FUTREC_OFFSET_S it records, point-in-time:
  * universe   every USDT-M perpetual with its status, onboard date, 24 h quote volume / close, whether it is in the recorded set (>= FUTREC_MIN_VOLUME_USD, BTC and ETH always) and why not
  * premium    one premiumIndex call for the recorded set: mark, index, last funding rate, next funding time (funding + basis source)
  * oi         /fapi/v1/openInterest per recorded symbol (paced)
Files: <FUTREC_DATA_DIR>/<series>/dt=YYYY-MM-DD/part-HH.jsonl.gz (gzip JSON lines: parquet needs pyarrow, which is not a dependency; the layout is the design's, the format converts later), written temp ->
fsync -> rename, plus dt=YYYY-MM-DD/manifest.json (rows, gaps, sha256 per file). Every row carries ts_exchange and ts_received (ms); a failed poll writes an explicit gap row, never an interpolation.
A 418/429 stops the cycle at once (the rest of the hour is gap rows) and nothing is sent until the ban's Retry-After has passed. Not in this slice: ratios / taker / liquidations / depth, the bucket upload
and the 14-day volume pruning (nothing is deleted until the upload exists). Never trades, never touches an account.

A42 (Ahmed 2026-12-08): every hour the volume's use is checked after the cycle and reported through the existing healthchecks check (no Telegram in this
service): >= FUTREC_DISK_WARN_PCT (80) a normal ping carrying 'disk N%' in its body (quiet: visible in healthchecks' log) + a log warning, >= FUTREC_DISK_FAIL_PCT (90)
a /fail ping (loud: healthchecks alerts). Optional pruning, OFF by default because deleted research data is lost (there is no upload yet): FUTREC_PRUNE_AT_PCT > 0
deletes the OLDEST whole days (every series + that day's manifest) while the volume is above that percentage, never today or yesterday."""
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time

import requests

log = logging.getLogger('futrec')

SCHEMA_VERSION = 1
BASE = os.getenv('FUTREC_BASE', 'https://fapi.binance.com')
WEIGHT_LIMIT_1M = 2400
WEIGHT_PAUSE_FRAC = 0.5                    # the design's budget: pause at 50 % of the 1-minute limit
SYMBOL_RE = re.compile(r'^[A-Z0-9]{1,20}USDT$')
ALWAYS = ('BTCUSDT', 'ETHUSDT')
OI_GAP_S = 0.5
CATCHUP_MARGIN_S = 600               # no startup catch-up when the next scheduled run is closer than this (a long cycle must not swallow it)


def _env(name, default):
    v = os.getenv(name)
    return default if v is None or v.strip() == '' else v.strip()


def enabled():
    return _env('FUTREC_ENABLED', 'false').lower() in ('1', 'true', 'yes', 'on')


def data_dir():
    return _env('FUTREC_DATA_DIR', os.path.join(_env('DATA_DIR', 'data'), 'futrec'))


def _pct_env(name, default):
    try:
        v = float(_env(name, str(default)))
        return v if 0 <= v <= 100 else default
    except ValueError:
        return default


def disk_pct(root, usage=shutil.disk_usage):
    u = usage(root)
    return 100.0 * u.used / u.total if u.total else 0.0


def day_dirs(root):
    """{'YYYY-MM-DD': [paths]} of every series' dt= folder plus the day's manifest file."""
    out = {}
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for series in names:
        sd = os.path.join(root, series)
        if os.path.islink(sd) or not os.path.isdir(sd):
            continue
        for n in os.listdir(sd):
            if n.startswith('dt=') and re.fullmatch(r'dt=\d{4}-\d{2}-\d{2}(\.json)?', n):
                if not os.path.islink(os.path.join(sd, n)):
                    out.setdefault(n[3:13], []).append(os.path.join(sd, n))
    return out


def prune(root, at_pct, now, usage=shutil.disk_usage):
    """Delete the oldest whole days while the volume is above at_pct (never today / yesterday UTC). Returns the days deleted. Never raises."""
    gone = []
    if at_pct < 50:                                   # review: a typo (8 for 80) must never wipe the history; below 50 = off
        return gone
    if os.path.abspath(root) in (os.path.abspath(os.sep), os.path.abspath(_env('DATA_DIR', 'data'))):
        log.warning('futrec: pruning refused (the data root is not a futrec folder)')
        return gone
    keep = {_day(now), _day(now - 86400)}
    try:
        for day in sorted(day_dirs(root))[:1]:        # at most ONE day per hourly check
            if disk_pct(root, usage) <= at_pct or day in keep:
                break
            for pth in day_dirs(root).get(day, []):
                if os.path.isdir(pth):
                    shutil.rmtree(pth, ignore_errors=True)
                else:
                    try:
                        os.remove(pth)
                    except OSError:
                        pass
            if day in day_dirs(root):
                log.warning('futrec: day %s could not be deleted - pruning stopped', day)
                break
            gone.append(day)
            log.warning('futrec: pruned day %s (volume above %.0f%%)', day, at_pct)
    except Exception as e:  # noqa: BLE001
        log.warning('futrec: pruning stopped (%s)', e.__class__.__name__)
    return gone


def min_volume():
    try:
        return float(_env('FUTREC_MIN_VOLUME_USD', '5000000'))
    except ValueError:
        return 5_000_000.0


def offset_s():
    try:
        return max(0.0, float(_env('FUTREC_OFFSET_S', '75')))
    except ValueError:
        return 75.0


class Banned(RuntimeError):
    def __init__(self, until, code):
        super().__init__(f'banned ({code}) until {until:.0f}')
        self.until, self.code = until, code


class Fetcher:
    """Public GET client: one request at a time, never a key, stops on the first 418/429, pauses at 50 % of the weight limit."""

    def __init__(self, base=BASE, session=None, clock=time.time, sleep=time.sleep):
        self.base, self.s, self.clock, self.sleep = base, session or requests.Session(), clock, sleep
        self.ban_until = 0.0

    def get(self, path, params=None):
        now = self.clock()
        if now < self.ban_until:
            raise Banned(self.ban_until, 'standing')
        r = self.s.get(self.base + path, params=params, timeout=15)
        if r.status_code in (418, 429):
            try:
                ra = float(r.headers.get('Retry-After') or 0)
            except (TypeError, ValueError):
                ra = 0.0
            self.ban_until = self.clock() + max(ra, 60.0)
            raise Banned(self.ban_until, r.status_code)
        r.raise_for_status()
        try:
            used = int(r.headers.get('X-MBX-USED-WEIGHT-1M') or 0)
        except (TypeError, ValueError):
            used = 0
        if used >= WEIGHT_LIMIT_1M * WEIGHT_PAUSE_FRAC:
            self.sleep(20.0)
        return r.json()


# ---------------------------------------------------------------- files
def _fsync_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _day(ts):
    return time.strftime('%Y-%m-%d', time.gmtime(ts))


def _hh(ts):
    return time.strftime('%H', time.gmtime(ts))


def write_part(root, series, ts, rows):
    """Writes one hour's rows of a series; never overwrites an existing part (a restart inside the hour gets -2, -3, ...). Returns (path, sha256)."""
    d = os.path.join(root, series, f'dt={_day(ts)}')
    base = os.path.join(d, f'part-{_hh(ts)}')
    path, n = base + '.jsonl.gz', 1
    while os.path.exists(path):
        n += 1
        path = f'{base}-{n}.jsonl.gz'
    body = ('\n'.join(json.dumps(r, separators=(',', ':'), sort_keys=True) for r in rows) + '\n').encode('utf-8')
    data = gzip.compress(body, mtime=0)
    _fsync_write(path, data)
    return path, hashlib.sha256(data).hexdigest()


def read_part(path):
    with gzip.open(path, 'rb') as f:
        return [json.loads(l) for l in f.read().decode('utf-8').splitlines() if l.strip()]


def manifest_path(root, ts):
    return os.path.join(root, 'manifest', f'dt={_day(ts)}.json')


def load_manifest(root, ts):
    try:
        with open(manifest_path(root, ts), encoding='utf-8') as f:
            m = json.load(f)
        if isinstance(m, dict) and isinstance(m.get('hours'), dict):
            return m
    except Exception:  # noqa: BLE001
        pass
    return {'schema': SCHEMA_VERSION, 'day': _day(ts), 'hours': {}}


def save_manifest(root, ts, m):
    _fsync_write(manifest_path(root, ts), json.dumps(m, indent=1, sort_keys=True).encode('utf-8'))


# ---------------------------------------------------------------- pure selection
def select_universe(info, tickers, floor):
    """(rows, recorded): one row per USDT-M perpetual in exchangeInfo, and the sorted list of symbols to record. Pure."""
    vol = {t.get('symbol'): t for t in tickers or [] if isinstance(t, dict)}
    rows, rec = [], []
    for s in (info or {}).get('symbols', []):
        sym = s.get('symbol')
        if not isinstance(sym, str) or not SYMBOL_RE.match(sym) or s.get('contractType') != 'PERPETUAL' or s.get('quoteAsset') != 'USDT':
            continue
        t = vol.get(sym) or {}
        try:
            qv = float(t.get('quoteVolume')) if t.get('quoteVolume') is not None else None
        except (TypeError, ValueError):
            qv = None
        try:
            close = float(t.get('lastPrice')) if t.get('lastPrice') is not None else None
        except (TypeError, ValueError):
            close = None
        trading = s.get('status') == 'TRADING'
        if not trading:
            why = 'not_trading'
        elif sym in ALWAYS:
            why = None
        elif qv is None:
            why = 'no_ticker'
        elif qv < floor:
            why = 'volume'
        else:
            why = None
        if why is None:
            rec.append(sym)
        rows.append(dict(symbol=sym, status=s.get('status'), onboard_date=s.get('onboardDate'), delivery_date=s.get('deliveryDate'), quote_volume_24h=qv, close_24h=close,
                         in_recorded_set=why is None, excluded_reason=why))
    return rows, sorted(rec)


class Recorder:
    def __init__(self, root=None, fetcher=None, clock=time.time, sleep=time.sleep, floor=None, hc_url=None):
        self.root = root or data_dir()
        self.f = fetcher or Fetcher(clock=clock, sleep=sleep)
        self.clock, self.sleep = clock, sleep
        self.floor = min_volume() if floor is None else floor
        self.hc_url = hc_url if hc_url is not None else _env('FUTREC_HEALTHCHECK_URL', '')
        self.last_set = None
        self.stop = threading.Event()
        self.usage = shutil.disk_usage

    def _stamp(self, ts):
        return int(ts * 1000)

    def cycle(self, ts=None):
        """One hourly snapshot. Never raises. Returns the hour's manifest entry (or None when this hour was already recorded)."""
        ts = self.clock() if ts is None else ts
        hh = _hh(ts)
        m = load_manifest(self.root, ts)
        if hh in m['hours'] and m['hours'][hh].get('complete'):
            return None
        entry = {'at': self._stamp(ts), 'series': {}, 'complete': False}
        rows_gap = {'premium': [], 'oi': []}
        recorded = []
        try:
            info = self.f.get('/fapi/v1/exchangeInfo')
            tick = self.f.get('/fapi/v1/ticker/24hr')
            rec_ts = self._stamp(self.clock())
            urows, recorded = select_universe(info, tick, self.floor)
            for r in urows:
                r.update(ts_received=rec_ts, ts_exchange=None)
            changed = recorded != self.last_set
            if hh == '00' or changed or self.last_set is None:
                path, sha = write_part(self.root, 'universe', ts, urows)
                entry['series']['universe'] = dict(rows=len(urows), recorded=len(recorded), file=os.path.relpath(path, self.root), sha256=sha)
            self.last_set = recorded
        except Banned as b:
            self._gap_all(entry, rows_gap, ts, f'banned until {b.until:.0f}')
            self._finish(ts, m, hh, entry)
            self._ping({'gaps': -1})                  # A42: only a full volume pings (/fail) in an hour that recorded nothing
            return entry
        except Exception as e:  # noqa: BLE001
            log.warning('futrec: universe read failed (%s)', e.__class__.__name__)
            self._gap_all(entry, rows_gap, ts, f'universe read failed: {e.__class__.__name__}')
            self._finish(ts, m, hh, entry)
            self._ping({'gaps': -1})
            return entry
        rec = set(recorded)
        prem, prem_gap = [], 0
        try:
            raw = self.f.get('/fapi/v1/premiumIndex')
            now_ms = self._stamp(self.clock())
            seen = set()
            for p in raw if isinstance(raw, list) else []:
                sym = p.get('symbol')
                if sym in rec:
                    seen.add(sym)
                    prem.append(dict(symbol=sym, mark=p.get('markPrice'), index=p.get('indexPrice'), last_funding_rate=p.get('lastFundingRate'), next_funding_time=p.get('nextFundingTime'),
                                     interest_rate=p.get('interestRate'), ts_exchange=p.get('time'), ts_received=now_ms))
            for sym in sorted(rec - seen):
                prem.append(dict(gap=True, symbol=sym, reason='missing in premiumIndex', ts_received=now_ms))
                prem_gap += 1
        except Exception as e:  # noqa: BLE001
            now_ms = self._stamp(self.clock())
            prem = [dict(gap=True, symbol=sym, reason=f'premiumIndex failed: {e.__class__.__name__}', ts_received=now_ms) for sym in recorded]
            prem_gap = len(prem)
        if prem:
            path, sha = write_part(self.root, 'premium', ts, prem)
            entry['series']['premium'] = dict(rows=len(prem), gaps=prem_gap, file=os.path.relpath(path, self.root), sha256=sha)
        oi, oi_gap, banned = [], 0, False
        for sym in recorded:
            now_ms = self._stamp(self.clock())
            if banned:
                oi.append(dict(gap=True, symbol=sym, reason='ban', ts_received=now_ms))
                oi_gap += 1
                continue
            try:
                o = self.f.get('/fapi/v1/openInterest', {'symbol': sym})
                oi.append(dict(symbol=sym, open_interest=o.get('openInterest'), ts_exchange=o.get('time'), ts_received=self._stamp(self.clock())))
            except Banned:
                banned = True
                oi.append(dict(gap=True, symbol=sym, reason='ban', ts_received=now_ms))
                oi_gap += 1
            except Exception as e:  # noqa: BLE001
                oi.append(dict(gap=True, symbol=sym, reason=f'openInterest failed: {e.__class__.__name__}', ts_received=now_ms))
                oi_gap += 1
            self.sleep(OI_GAP_S)
        if oi:
            path, sha = write_part(self.root, 'oi', ts, oi)
            entry['series']['oi'] = dict(rows=len(oi), gaps=oi_gap, file=os.path.relpath(path, self.root), sha256=sha)
        entry['complete'] = True
        entry['gaps'] = prem_gap + oi_gap
        self._finish(ts, m, hh, entry)
        self._ping(entry)
        return entry

    def _gap_all(self, entry, rows_gap, ts, reason):
        entry['gaps'] = -1
        entry['reason'] = reason
        entry['complete'] = True               # the hour is settled as an explicit gap (a later start never double-records it)

    def _finish(self, ts, m, hh, entry):
        try:
            m['hours'][hh] = entry
            save_manifest(self.root, ts, m)
        except Exception as e:  # noqa: BLE001
            log.warning('futrec: manifest not written (%s)', e.__class__.__name__)

    def disk_check(self):
        """A42: (level, pct) with level 'ok' | 'warn' | 'fail'; prunes first when FUTREC_PRUNE_AT_PCT is set. Never raises."""
        try:
            prune(self.root, _pct_env('FUTREC_PRUNE_AT_PCT', 0), self.clock(), self.usage)
            pct = disk_pct(self.root, self.usage)
        except Exception as e:  # noqa: BLE001
            log.warning('futrec: disk check failed (%s)', e.__class__.__name__)
            return 'ok', None
        if pct >= _pct_env('FUTREC_DISK_FAIL_PCT', 90):
            log.error('futrec: volume %.0f%% full', pct)
            return 'fail', pct
        if pct >= _pct_env('FUTREC_DISK_WARN_PCT', 80):
            log.warning('futrec: volume %.0f%% full', pct)
            return 'warn', pct
        return 'ok', pct

    def _ping(self, entry):
        level, pct = self.disk_check()
        if not self.hc_url:
            return
        try:
            if level == 'fail':
                requests.post(self.hc_url.rstrip('/') + '/fail', data=f'futrec disk {pct:.0f}% full'.encode(), timeout=10)
                return                        # loud even in an hour that recorded nothing: a full volume is why it recorded nothing
            if entry.get('gaps', 0) < 0:
                return                        # a ban / a failed universe read: no 'alive' ping for an hour that recorded nothing
            if level == 'warn':
                requests.post(self.hc_url, data=f'futrec disk {pct:.0f}% full'.encode(), timeout=10)
            else:
                requests.get(self.hc_url, timeout=10)
        except Exception as e:  # noqa: BLE001
            log.warning('futrec: healthcheck ping failed (%s)', e.__class__.__name__)       # the class only: the URL is a capability

    def next_at(self, now):
        base = now - (now % 3600)
        t = base + offset_s()
        return t if t > now else t + 3600

    def catch_up(self):
        """At startup: a redeploy / crash mid-hour leaves the current hour unrecorded, so record it now (cycle() skips a complete hour). Never raises."""
        try:
            now = self.clock()
            if now >= (now - now % 3600) + offset_s() and self.next_at(now) - now >= CATCHUP_MARGIN_S:
                if self.cycle(now) is not None:
                    log.info('futrec: startup catch-up recorded the %s:00 UTC hour', _hh(now))
        except Exception as e:  # noqa: BLE001
            log.warning('futrec: startup catch-up failed (%s)', e.__class__.__name__)

    def run(self):
        log.info('futrec: recording to %s (min volume %.0f, offset %.0f s)', self.root, self.floor, offset_s())
        if not self.stop.is_set():
            self.catch_up()
        while not self.stop.is_set():
            now = self.clock()
            at = max(self.next_at(now), self.f.ban_until)
            self.stop.wait(max(0.0, at - now))
            if self.stop.is_set():
                break
            try:
                self.cycle()
            except Exception as e:  # noqa: BLE001
                log.warning('futrec: cycle failed (%s)', e.__class__.__name__)


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    if not enabled():
        log.info('futrec: FUTREC_ENABLED is not true - nothing to do (default off)')
        return 0
    Recorder().run()
    return 0


if __name__ == '__main__':
    sys.exit(main())
