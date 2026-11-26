"""A3: the external watchdog's 5-minute verifier (config.WATCHDOG_ENABLED, default OFF).

Every WATCHDOG_INTERVAL_S it reads the live account through the READ-ONLY guarded client (binance_account: GETs only, a write verb to an order path raises) and tells a second
healthchecks.io check (WATCHDOG_URL) either "all good" (GET) or what is wrong (POST <url>/fail). healthchecks.io - outside Railway - alerts by e-mail when the pings stop or fail.

It proves, per pass:
  * every non-zero position (the bot's AND manual ones, minus WATCHDOG_IGNORE_SYMBOLS) has an open closing stop order (STOP_MARKET closePosition on the closing side);
  * the bot's own loops are alive: the hourly cycle finished within HOURLY_STALE_S, the live SL watchdog ticked within SL_TICK_STALE_S (timestamps set by watchdog.beat()).
Anti-false-alarm rules: a position changed less than YOUNG_S ago is not judged (its SL is being placed); a symbol must lack a stop in TWO passes in a row; an unreadable account is
reported after two failed passes in a row.

HARD RULES (each is pinned by a test): READ-ONLY - this module places, cancels and edits nothing and imports no trading module; it never takes trades.LOCK and never touches bot state;
every failure inside it is caught here and can never reach the trading loop; the ping URL is a secret and is never logged (redacted from every exception text)."""
import logging
import threading
import time

import requests

import config

log = logging.getLogger('watchdog')

HOURLY_STALE_S = 75 * 60
SL_TICK_STALE_S = 120
YOUNG_S = 180
_STARTED = time.time()
_beats = {}


def beat(name):
    """Called by the trading loops (one dict write; never raises) so the verifier can see they are alive: 'cycle' (hourly cycle finished), 'live' (live SL watchdog tick)."""
    try:
        _beats[name] = time.time()
    except Exception:  # noqa: BLE001
        pass


def _redact(exc):
    """Only the exception CLASS is ever logged: a requests error text carries the URL path (= the secret uuid) even when it does not contain the full URL."""
    return exc.__class__.__name__


def ping_ok():
    if not config.WATCHDOG_URL:
        return
    try:
        requests.get(config.WATCHDOG_URL, timeout=10)
    except Exception as e:  # noqa: BLE001
        log.warning('watchdog ping failed: %s', _redact(e))


def ping_fail(reason):
    if not config.WATCHDOG_URL:
        return
    try:
        requests.post(config.WATCHDOG_URL.rstrip('/') + '/fail', data=str(reason)[:500].encode('utf-8'), timeout=10)
    except Exception as e:  # noqa: BLE001
        log.warning('watchdog fail-ping failed: %s', _redact(e))


def _is_closing_stop(order, amt):
    kind = order.get('orderType') or order.get('type')
    closing_side = 'SELL' if amt > 0 else 'BUY'
    return (kind in ('STOP_MARKET', 'STOP') and str(order.get('closePosition')).lower() == 'true' and order.get('side') == closing_side)


class Verifier:
    """positions_fn() -> [{'symbol','position_amt','update_time'(ms)}] (non-zero only); algos_fn(symbol) -> [open algo order dicts]; ok_fn()/fail_fn(reason) ping the check.
    run_once() returns the list of problems it reported ([] = all good, or None when the pass was inconclusive and nothing was sent)."""

    def __init__(self, positions_fn, algos_fn, ok_fn=ping_ok, fail_fn=ping_fail, clock=time.time, ignore=(), beats=None, started=None, live_expected=None):
        self.positions_fn, self.algos_fn, self.ok_fn, self.fail_fn, self.clock = positions_fn, algos_fn, ok_fn, fail_fn, clock
        self.ignore = {s.strip().upper() for s in ignore if s.strip()}
        self.beats = _beats if beats is None else beats
        self.started = _STARTED if started is None else started
        # a live engine that is configured MUST be ticking its SL loop: a missing beat then counts as stale (age since start), never as green
        self.live_expected = bool(config.LIVE_TRADING_ENABLED and config.BINANCE_LIVE_TRADE_API_KEY) if live_expected is None else live_expected
        self.missing = {}
        self.unreadable = 0

    def _age(self, name):
        return self.clock() - self.beats.get(name, self.started)

    def run_once(self):
        problems = []
        readable = True
        try:
            rows = [r for r in self.positions_fn() if r.get('position_amt')]
        except Exception as e:  # noqa: BLE001
            rows, readable = [], False
            log.warning('watchdog: cannot read the positions (%s)', e.__class__.__name__)
        seen = set()
        for r in rows:
            sym = r['symbol']
            if sym in self.ignore:
                continue
            key = f"{sym}/{r.get('position_side', 'BOTH')}"             # a hedge-mode LONG and SHORT row of one symbol are two positions
            seen.add(key)
            if self.clock() * 1000 - (r.get('update_time') or 0) < YOUNG_S * 1000:
                continue                                                  # opened / changed moments ago: its SL is still being placed
            try:
                has_stop = any(_is_closing_stop(o, r['position_amt']) for o in (self.algos_fn(sym) or []))
            except Exception as e:  # noqa: BLE001
                readable = False
                log.warning('watchdog: cannot read the orders of %s (%s)', sym, e.__class__.__name__)
                continue
            if has_stop:
                self.missing.pop(key, None)
            else:
                self.missing[key] = self.missing.get(key, 0) + 1
        if readable:
            self.unreadable = 0
            for sym in [s for s in self.missing if s not in seen]:
                self.missing.pop(sym, None)                               # the position is gone
        else:
            self.unreadable += 1
        problems += [f'no closing stop order on {k.split("/")[0]} ({n} passes)' for k, n in sorted(self.missing.items()) if n >= 2]
        if self.unreadable >= 2:
            problems.append('cannot read the account or its orders')
        if self._age('cycle') > HOURLY_STALE_S:
            problems.append(f"hourly cycle stale: {self._age('cycle') / 60:.0f} min")
        if (self.live_expected or 'live' in self.beats) and self._age('live') > SL_TICK_STALE_S:
            problems.append(f"live SL watchdog stale: {self._age('live'):.0f} s")
        if problems:
            self.fail_fn('; '.join(problems))
            return problems
        if self.unreadable == 1:
            return None                                                   # one unreadable pass: neither green nor red (the check's own grace covers it)
        self.ok_fn()
        return []


def _positions():
    import binance_account
    return binance_account.position_risk()


def _algos(symbol):
    import binance_account
    return binance_account._request('GET', '/fapi/v1/openAlgoOrders', {'symbol': symbol})


def _loop(v):
    time.sleep(60)                                                        # let the bot settle after a start
    while True:
        try:
            v.run_once()
        except Exception as e:  # noqa: BLE001 - nothing in here may ever propagate
            log.warning('watchdog pass failed: %s', _redact(e))
        time.sleep(config.WATCHDOG_INTERVAL_S)


def start():
    """Starts the verifier thread. A no-op unless WATCHDOG_ENABLED, WATCHDOG_URL and the read-only key are all set. Never raises; returns the thread or None."""
    try:
        if not config.WATCHDOG_ENABLED:
            return None
        import binance_account
        if not config.WATCHDOG_URL or not binance_account.enabled():
            log.warning('watchdog: WATCHDOG_ENABLED but WATCHDOG_URL or the read-only key is missing - not started')
            return None
        v = Verifier(_positions, _algos, ignore=config.WATCHDOG_IGNORE_SYMBOLS)
        t = threading.Thread(target=_loop, args=(v,), name='watchdog', daemon=True)
        t.start()
        log.info('watchdog started: every %d s, ignoring %s', config.WATCHDOG_INTERVAL_S, sorted(v.ignore) or 'nothing')
        return t
    except Exception as e:  # noqa: BLE001
        log.warning('watchdog could not start: %s', _redact(e))
        return None
