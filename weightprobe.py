"""A26 (read-only measurement, WEIGHT_PROBE, default OFF): one weight-1 spot request (/api/v3/ping) at fixed seconds past every hour, so the spot weight log
(weightlog.py, X-MBX-USED-WEIGHT-1M) has a sample for those minutes even when the bot itself sends nothing then. Purpose: choose the hourly fetch time
(~:00:15 vs ~:07) from 48 h of data. No order code, no state, no trades.LOCK; never sends inside a spot ban (binance._get refuses locally) and never raises."""
import logging
import threading
import time

import binance
import config

log = logging.getLogger('weightprobe')

PATH = '/api/v3/ping'                 # weight 1, the reply carries X-MBX-USED-WEIGHT-1M like every /api/v3 answer
_STATE = {'thread': None, 'last': None}


def offsets():
    """WEIGHT_PROBE_OFFSETS_S as sorted unique seconds past the hour (0..3599); malformed parts are ignored."""
    out = set()
    for part in str(config.WEIGHT_PROBE_OFFSETS_S or '').split(','):
        try:
            v = int(part.strip())
        except ValueError:
            continue
        if 0 <= v < 3600:
            out.add(v)
    return sorted(out)


def next_at(now, offs):
    """The epoch second of the next probe strictly after `now` (None when there are no offsets)."""
    if not offs:
        return None
    hour = now - now % 3600
    for base in (hour, hour + 3600):
        for o in offs:
            if base + o > now:
                return base + o
    return None


def probe_once():
    """One probe: 'ok' | 'skipped_ban' (a spot ban is active: nothing is sent) | 'banned' (this request got 418/429) | 'error'. Never raises."""
    try:
        if binance.backoff_remaining('spot') > 0:
            return 'skipped_ban'
        binance._get(PATH, tries=1)
        return 'ok'
    except binance.RateLimited:
        return 'banned'
    except Exception as e:  # noqa: BLE001
        log.debug('weight probe failed (%s)', e.__class__.__name__)
        return 'error'


def run(stop, clock=time.time):
    """The probe loop until `stop` is set."""
    offs = offsets()
    while not stop.is_set():
        t = next_at(clock(), offs)
        if t is None:
            return
        if stop.wait(max(0.0, t - clock())):
            return
        _STATE['last'] = (t, probe_once())


def start(stop):
    """Starts the probe thread when WEIGHT_PROBE and SPOT_WEIGHT_LOG are on (the samples only land in the weight log). Returns the thread or None; never raises."""
    try:
        if not config.WEIGHT_PROBE or not config.SPOT_WEIGHT_LOG or not offsets():
            return None
        th = threading.Thread(target=run, args=(stop,), daemon=True, name='weight-probe')
        th.start()
        _STATE['thread'] = th
        log.info('weight probe on: seconds past the hour %s', offsets())
        return th
    except Exception as e:  # noqa: BLE001
        log.warning('weight probe not started (%s)', e.__class__.__name__)
        return None
