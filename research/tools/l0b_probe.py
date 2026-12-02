"""L0 part two (read-only): (1) per-coin futures `metrics` coverage for the 64-list; (2) per spot USDT pair alive inside the window, hours with vol24 >= 5M$ (closed bars, rolling 24 h quote volume) per half-year, flagged in/out of the 64-list and ended/alive. Nothing is stored except the summaries."""
import json, sys, time, re, os
from concurrent.futures import ThreadPoolExecutor
import numpy as np
REPO = r'C:\Users\ahmed\OneDrive\Desktop\ai_signal_bot_research'
sys.path.insert(0, REPO)
import futures_data as FD, config
import l0_probe_lib as L
OUT = sys.argv[1]
TIER = 5_000_000.0
HOUR = 3_600_000
coins = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
coins = list(dict.fromkeys(['BTCUSDT'] + coins))
# (1) metrics coverage
cov = {}
for s in ([] if os.path.exists(OUT + '/l0b_metrics_cov_64.json') else coins):
    keys, _ = L.ls(f'data/futures/um/daily/metrics/{s}/')
    d = L.days(keys)
    cov[s] = {'n_days': len(d), 'first': d[0] if d else None, 'last': d[-1] if d else None}
if cov: json.dump(cov, open(OUT + '/l0b_metrics_cov_64.json', 'w'))
print('metrics done', flush=True)
# (2) spot volume tier
sp = json.load(open(REPO + r'\research\logs\l0_spot_listing_20261202.json'))['spot_klines_1h']
pairs = [s for s, v in sp.items() if v['last_month'] and v['last_month'] >= '2023-09']
G0 = int(np.datetime64('2023-08-01T00:00').astype('datetime64[ms]').astype(np.int64))
def months_for(s):
    f = max(sp[s]['first'], '2023-08'); l = sp[s]['last_month']
    y, m = map(int, f.split('-')); y2, m2 = map(int, l.split('-'))
    while (y, m) <= (y2, m2):
        yield f'{y:04d}-{m:02d}'
        m += 1
        if m == 13: y, m = y + 1, 1
def one(s):
    rows = []
    for ym in months_for(s):
        try:
            a = FD.fetch_archive_file(f'{FD.ARCHIVE_BASE}/data/spot/monthly/klines/{s}/1h/{s}-1h-{ym}.zip')
        except Exception as e:
            a = None
        if a is not None and len(a): rows.append(a)
    if not rows: return s, None
    a = np.vstack(rows)
    t, qv = a[:, 0].astype(np.int64), a[:, 6]
    n = int((t.max() - G0) // HOUR) + 1
    v = np.zeros(n); idx = ((t - G0) // HOUR).astype(np.int64); ok = (idx >= 0) & (idx < n); v[idx[ok]] = qv[ok]
    c = np.cumsum(np.r_[0.0, v]); r24 = c[24:] - c[:-24]           # r24[i] = sum of hours i..i+23 -> known at the close of hour i+23
    elig_t = G0 + (np.nonzero(r24 >= TIER)[0] + 23) * HOUR
    halves = {}
    for x in elig_t:
        d = np.datetime64(int(x), 'ms'); y = int(str(d)[:4]); h = 'H1' if int(str(d)[5:7]) <= 6 else 'H2'
        if x >= int(np.datetime64('2023-09-04T00:00').astype('datetime64[ms]').astype(np.int64)):
            halves[f'{y}{h}'] = halves.get(f'{y}{h}', 0) + 1
    return s, {'elig_hours': int(sum(halves.values())), 'by_half': halves, 'first_bar': int(t.min()), 'last_bar': int(t.max()), 'n_bars': int(len(t))}
# resume-safe: every pair is appended to a JSONL file the moment it is done (a kill loses at most the pair in flight)
jl = OUT + '/l0b_spot_tier.jsonl'
done = set()
if os.path.exists(jl):
    done = {json.loads(l)['pair'] for l in open(jl, encoding='utf-8') if l.strip()}
todo = [p for p in pairs if p not in done]
print('pairs', len(pairs), 'already done', len(done), flush=True)
t0 = time.time()
with ThreadPoolExecutor(2) as ex, open(jl, 'a', encoding='utf-8') as f:
    for i, (s, r) in enumerate(ex.map(one, todo)):
        f.write(json.dumps({'pair': s, 'res': r}) + chr(10)); f.flush()
        if i % 25 == 0: print(i, len(todo), round(time.time() - t0), flush=True)
json.dump({'tier': TIER, 'list64': coins}, open(OUT + '/l0b_spot_tier_meta.json', 'w'))
print('DONE', flush=True)
