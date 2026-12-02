"""L0 listing probe (read-only, public S3 listing of data.binance.vision, paced). Writes JSON to the out dir given as argv[1]."""
import json, re, sys, time, xml.etree.ElementTree as ET
import requests
BASE = 'https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
NS = {'s': 'http://s3.amazonaws.com/doc/2006-03-01/'}
S = requests.Session(); S.headers['User-Agent'] = 'research-job'
def ls(prefix, delim='/'):
    keys, pre, marker = [], [], ''
    while True:
        url = f'{BASE}?prefix={prefix}' + (f'&delimiter={delim}' if delim else '') + (f'&marker={marker}' if marker else '')
        for a in range(4):
            try:
                r = S.get(url, timeout=30); r.raise_for_status(); break
            except Exception:
                time.sleep(2 * (a + 1))
        else:
            raise RuntimeError(url)
        root = ET.fromstring(r.content)
        keys += [k.find('s:Key', NS).text for k in root.findall('s:Contents', NS)]
        pre += [p.find('s:Prefix', NS).text for p in root.findall('s:CommonPrefixes', NS)]
        if root.find('s:IsTruncated', NS).text != 'true': break
        nx = root.find('s:NextMarker', NS)
        marker = nx.text if nx is not None else (keys[-1] if keys else pre[-1])
        time.sleep(0.15)
    return keys, pre
def months(keys):
    m = sorted(re.search(r'-(\d{4}-\d{2})\.zip$', k).group(1) for k in keys if re.search(r'-(\d{4}-\d{2})\.zip$', k))
    return m
def days(keys):
    return sorted(re.search(r'-(\d{4}-\d{2}-\d{2})\.zip$', k).group(1) for k in keys if re.search(r'-(\d{4}-\d{2}-\d{2})\.zip$', k))
out = {}
out_dir = sys.argv[1]
# 1. datasets available under futures/um monthly + daily
for freq in ('monthly', 'daily'):
    _, pre = ls(f'data/futures/um/{freq}/')
    out[f'um_{freq}_datasets'] = [p.split('/')[-2] for p in pre]
_, pre = ls('data/spot/monthly/')
out['spot_monthly_datasets'] = [p.split('/')[-2] for p in pre]
# 2. symbol universe + first/last month of 1h klines
def universe(root, quote_re):
    _, pre = ls(root + 'klines/')
    syms = [p.split('/')[-2] for p in pre]
    res = {}
    for i, s in enumerate(syms):
        if not re.match(quote_re, s): continue
        keys, _ = ls(f'{root}klines/{s}/1h/')
        m = months(keys)
        dkeys = []
        if m:
            res[s] = {'first': m[0], 'last_month': m[-1], 'n_months': len(m)}
        else:
            res[s] = {'first': None, 'last_month': None, 'n_months': 0}
        if i % 100 == 0: print(root, i, len(syms), flush=True)
        time.sleep(0.1)
    return res
out['um_klines_1h'] = universe('data/futures/um/monthly/', r'^[A-Z0-9]+USDT$')
json.dump(out, open(out_dir + '/l0_um.json', 'w'))
out2 = {'spot_klines_1h': universe('data/spot/monthly/', r'^[A-Z0-9]+USDT$')}
json.dump(out2, open(out_dir + '/l0_spot.json', 'w'))
# 3. coverage of the futures-data datasets for sample symbols (BTCUSDT, ETHUSDT + 2 early-delisted-looking symbols are picked later from the universe)
samples = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'DOGEUSDT']
cov = {}
for ds in ('fundingRate', 'premiumIndexKlines', 'markPriceKlines', 'indexPriceKlines', 'metrics', 'bookDepth', 'liquidationSnapshot', 'bookTicker', 'aggTrades'):
    for freq in ('monthly', 'daily'):
        for s in samples:
            sub = '1h/' if 'Klines' in ds else ''
            try:
                keys, _ = ls(f'data/futures/um/{freq}/{ds}/{s}/{sub}')
            except Exception as e:
                keys = []
            d = months(keys) if freq == 'monthly' else days(keys)
            cov[f'{ds}|{freq}|{s}'] = {'n': len(d), 'first': d[0] if d else None, 'last': d[-1] if d else None}
json.dump(cov, open(out_dir + '/l0_cov.json', 'w'))
print('DONE', flush=True)
