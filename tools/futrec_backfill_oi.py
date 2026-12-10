"""One-off: fill hours whose open interest the futrec recorder lost (a redeploy killed it mid-hour) from Binance's openInterestHist (only the last ~30 days are served).

Writes a SEPARATE series, <futrec root>/oi_backfill/dt=D/part-HH.jsonl.gz plus part-HH.meta.json; the recorder's own files and manifests are never touched. Every row says
backfill=true and when it was fetched. The value is the 5-minute point AT HH:00 (before the recorder's own ~HH:01-HH:04 sample, so nothing from the future of that sample).
It is NOT the same measurement as the recorder's: a reader must opt in to it. DRY RUN unless --write. Public endpoint, no key.

    python tools/futrec_backfill_oi.py            # dry run, the default hours
    python tools/futrec_backfill_oi.py --write
"""
import argparse
import calendar
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import futrec          # noqa: E402

SERIES = 'oi_backfill'
HOURS = ('2026-12-08T09', '2026-12-09T17', '2026-12-10T06')       # redeploys at 09:03, 17:02 and 06:02 UTC
PATH = '/futures/data/openInterestHist'
GAP_S = 0.5


def hour_ts(s):
    return calendar.timegm(time.strptime(s, '%Y-%m-%dT%H'))


def recorded_set(root, ts):
    """The coins the recorder had in that hour: the rows of its own premium part(s)."""
    d = os.path.join(root, 'premium', f'dt={futrec._day(ts)}')
    head = f'part-{futrec._hh(ts)}'
    syms = set()
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if n == head + '.jsonl.gz' or (n.startswith(head + '-') and n.endswith('.jsonl.gz')):
            syms.update(r['symbol'] for r in futrec.read_part(os.path.join(d, n)))
    return sorted(syms)


def backfill_hour(root, ts, fetcher, write, clock=time.time, sleep=time.sleep):
    """One hour -> a short status string. A ban raises (nothing of that hour is written)."""
    entry = futrec.load_manifest(root, ts)['hours'].get(futrec._hh(ts)) or {}
    if 'oi' in (entry.get('series') or {}):
        return 'skipped: the recorder has this hour'
    out = os.path.join(root, SERIES, f'dt={futrec._day(ts)}')
    if os.path.exists(os.path.join(out, f'part-{futrec._hh(ts)}.jsonl.gz')):
        return 'skipped: already backfilled'
    syms = recorded_set(root, ts)
    if not syms:
        return 'skipped: no premium rows for the hour, the recorded set is unknown'
    if not write:
        return f'would fetch {len(syms)} coins'
    rows, gaps = [], 0
    for sym in syms:
        at = int(clock() * 1000)
        try:
            raw = fetcher.get(PATH, {'symbol': sym, 'period': '5m', 'startTime': ts * 1000, 'endTime': ts * 1000 + 1, 'limit': 1})
            x = raw[0]
            if int(x['timestamp']) != ts * 1000:
                raise ValueError('no point at the hour')
            rows.append(dict(symbol=sym, open_interest=x['sumOpenInterest'], open_interest_value=x.get('sumOpenInterestValue'), ts_exchange=int(x['timestamp']),
                             ts_received=int(clock() * 1000), backfill=True, source='openInterestHist 5m'))
        except futrec.Banned:
            raise
        except Exception as e:  # noqa: BLE001
            rows.append(dict(gap=True, symbol=sym, reason=f'openInterestHist: {e.__class__.__name__}', ts_received=at, backfill=True))
            gaps += 1
        sleep(GAP_S)
    if gaps == len(rows):
        return f'NOT written: all {gaps} coins failed'
    path, sha = futrec.write_part(root, SERIES, ts, rows)
    meta = dict(hour=futrec._day(ts) + 'T' + futrec._hh(ts), rows=len(rows), gaps=gaps, sha256=sha, fetched_at=int(clock() * 1000), source=PATH, period='5m')
    futrec._fsync_write(os.path.join(out, f'part-{futrec._hh(ts)}.meta.json'), json.dumps(meta, indent=1, sort_keys=True).encode('utf-8'))
    return f'written: {len(rows)} rows, {gaps} gaps -> {os.path.relpath(path, root)}'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--hours', nargs='+', default=list(HOURS), help='YYYY-MM-DDTHH (UTC)')
    ap.add_argument('--root', default=None)
    a = ap.parse_args(argv)
    root = a.root or futrec.data_dir()
    f = futrec.Fetcher()
    print(f"futrec OI backfill, {'WRITE' if a.write else 'dry run'}, root {root}")
    for h in a.hours:
        try:
            print(h, backfill_hour(root, hour_ts(h), f, a.write))
        except futrec.Banned as b:
            print(h, f'stopped: banned until {b.until:.0f}')
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
