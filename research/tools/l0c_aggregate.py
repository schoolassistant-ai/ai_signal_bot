"""Aggregate the spot tier scan (l0c_spot_tier_20261202.jsonl): eligible coin-hours (vol24 >= tier) per half-year,
split into the 64-coin list / alive outside it / dead (last bar > 48 h before the newest last bar).
Also the S7 coverage share: 64-list eligible hours whose coin had >= 24 months of `metrics` before the half-year start."""
import json, sys, datetime as dt, collections
MONTHS = int(sys.argv[1]) if len(sys.argv) > 1 else 24
D = 'research/logs/'
meta = json.load(open(D + 'l0c_spot_tier_meta_20261202.json'))
L64 = set(meta['list64'])
rows = [json.loads(l) for l in open(D + 'l0c_spot_tier_20261202.jsonl', encoding='utf-8') if l.strip()]
end = max(r['res']['last_bar'] for r in rows if r['res'])
cov = json.load(open(D + 'l0b_metrics_cov_64_20261202.json'))
map1000 = json.load(open(D + 'l0b_1000x_mapping_20261202.json'))
def first_metrics(sym):
    c = cov.get(sym)
    if c and c.get('first'): return c['first']
    m = map1000.get(sym) if isinstance(map1000, dict) else None
    if isinstance(m, dict): return m.get('first')
    return None
halves = sorted({h for r in rows if r['res'] for h in r['res']['by_half']})
def half_start(h):
    return dt.date(int(h[:4]), 1 if h[4:] == 'H1' else 7, 1)
grp = {'list64': collections.Counter(), 'alive_out': collections.Counter(), 'dead': collections.Counter()}
npairs = collections.Counter(); cov_hours = collections.Counter(); tot64 = collections.Counter()
dead = []
for r in rows:
    res = r['res']
    if not res: continue
    p = r['pair']
    if p in L64: g = 'list64'
    elif res['last_bar'] < end - 48 * 3600 * 1000: g = 'dead'; dead.append(p)
    else: g = 'alive_out'
    npairs[g] += 1
    for h, n in res['by_half'].items():
        grp[g][h] += n
        if g == 'list64':
            tot64[h] += n
            fm = first_metrics(p)
            if fm:
                f = dt.date.fromisoformat(fm)
                hs = half_start(h)
                if (hs.year - f.year) * 12 + hs.month - f.month >= MONTHS: cov_hours[h] += n
out = ['| half | list64 | alive outside | dead | dead share | 64 share |', '|---|---|---|---|---|---|']
for h in halves:
    a, b, c = grp['list64'][h], grp['alive_out'][h], grp['dead'][h]
    t = a + b + c
    out.append(f'| {h} | {a} | {b} | {c} | {100*c/t:.1f} % | {100*a/t:.1f} % |' if t else f'| {h} | 0 | 0 | 0 | | |')
A = sum(grp['list64'].values()); B = sum(grp['alive_out'].values()); C = sum(grp['dead'].values())
out.append(f'| all | {A} | {B} | {C} | {100*C/(A+B+C):.1f} % | {100*A/(A+B+C):.1f} % |')
print('pairs', dict(npairs), 'newest last bar', dt.datetime.fromtimestamp(end / 1000, dt.UTC))
print('\n'.join(out))
print(f'S7 coverage (64-list eligible hours with >= {MONTHS} mo of metrics before the half start):')
for h in halves:
    if tot64[h]: print(h, f'{100*cov_hours[h]/tot64[h]:.0f} %', tot64[h])
print('dead pairs with eligible hours:', sum(1 for p in dead if any(r['pair'] == p and r['res']['elig_hours'] > 0 for r in rows)), 'of', len(dead))
top = sorted((r for r in rows if r['res'] and r['pair'] in dead), key=lambda r: -r['res']['elig_hours'])[:10]
print('top dead by eligible hours:', [(r['pair'], r['res']['elig_hours']) for r in top])
