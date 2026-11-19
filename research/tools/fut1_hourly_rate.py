import os, sys, json, time
import numpy as np, pandas as pd
sys.path.insert(0, '/app')
import config, universe as U, features as F
import lightgbm as lgb
fid = 'fut-2026-11-11T170000-fut1'
d = f'/data/registry/{fid}'
meta = json.load(open(d + '/meta.json')); feats = list(meta['features'])
mL = lgb.Booster(model_file=d + '/model_L.txt'); mS = lgb.Booster(model_file=d + '/model_S.txt')
thL, thS = meta['thr_L'], meta['thr_S']
cache = '/data/futcache'
T_END = 1795057200000; H = 480; HM = 3600000
pop = json.load(open(cache + f'/pop_{T_END}.json')); syms = pop['symbols']
hours = [T_END - k * HM for k in range(H - 1, -1, -1)]
arrays = {}
for s in syms:
    p = f'{cache}/{s}.npy'
    if not os.path.exists(p): continue
    a = np.load(p, allow_pickle=False)
    a = a[a[:, 0] <= T_END]                                  # the cache has moved on since the frame: cut at the frame's hour
    if a.ndim != 2 or len(a) < U.MIN_FEATURE_BARS or int(a[-1, 0]) != T_END: continue
    dense, _ = U.fill_gaps(a[-config.WINDOW_BARS:]); arrays[s] = dense
btc = U.btc_features(arrays['BTCUSDT'])
names = list(arrays)
base_names = [n for n in feats if n not in F.XS_FEATURES]
nc = len(names)
base = np.full((len(U.XS_COLS), H, nc), np.nan); v24m = np.full((H, nc), np.nan)
rows = {}; eligm = np.zeros((H, nc), bool); okm = np.zeros((H, nc), bool)
t0 = time.time()
for j, s in enumerate(names):
    a = arrays[s]; cf = U.coin_frame(a, btc, with_labels=False)
    X = cf['X']; n = len(a)
    idx = ((np.array(hours) - int(a[0, 0])) // HM).astype(int)
    valid = (idx >= 0) & (idx < n)
    atr_ok = np.nan_to_num(U.trailing_median_atrp(a[:, 2], a[:, 3], a[:, 4]), nan=-1.0) >= U.MIN_MEDIAN_ATRP
    taint = U.gap_taint(cf['filled'], fwd=0)
    Xb = X[base_names].to_numpy(np.float64)
    for hi in np.nonzero(valid)[0]:
        r = idx[hi]
        if not cf['pop'][r]: continue
        for i, c in enumerate(U.XS_COLS): base[i, hi, j] = X[c].iloc[r]
        v24m[hi, j] = cf['v24'][r]
        okm[hi, j] = not np.isnan(X['ret168'].iloc[r])
        eligm[hi, j] = bool(cf['v24'][r] >= U.TRAIN_MIN_VOL_USD and atr_ok[r] and not taint[r])
    rows[j] = (idx, Xb)
print('features built', round(time.time() - t0), 's coins', nc, flush=True)
ranks, breadth, mkt = U.xs_chunk(base, v24m)
xs_names = [f'xs_rank_{c}' for c in U.XS_COLS]
recs = []; Xall = []
for hi in range(H):
    for j in range(nc):
        if np.isnan(v24m[hi, j]) or not okm[hi, j]: continue
        idx, Xb = rows[j]; r = idx[hi]
        vec = dict(zip(base_names, Xb[r]))
        for i, nme in enumerate(xs_names): vec[nme] = ranks[i, hi, j]
        vec['xs_breadth_ema200'] = breadth[hi]; vec['xs_mkt_ret24'] = mkt[hi]
        Xall.append([vec[f] for f in feats]); recs.append((hi, j))
Xall = np.array(Xall, dtype=np.float32)
pL = mL.predict(Xall); pS = mS.predict(Xall)
rec = np.array(recs); hh = rec[:, 0]; jj = rec[:, 1]
el = eligm[hh, jj]
print('rows', len(Xall), 'elig rows', int(el.sum()), flush=True)

oos0 = pd.Timestamp('2026-11-11 17:00').value // 10**6
# 1) importance: how much of the prediction is market-wide?
mk = [i for i, f in enumerate(feats) if f.startswith('xs_breadth') or f.startswith('xs_mkt') or f.startswith('btc_')]
for nm, m in (('L', mL), ('S', mS)):
    g = m.feature_importance('gain'); g = g / g.sum()
    top = sorted(zip(feats, g), key=lambda x: -x[1])[:8]
    print('importance', nm, [(f, round(float(v), 3)) for f, v in top], 'market-wide share', round(float(g[mk].sum()), 3), [feats[i] for i in mk])
# 2) within-hour vs between-hour variance of the predictions (OOS, eligible rows)
for nm, p in (('PL', pL), ('PS', pS)):
    wi, med = [], []
    for hi in range(H):
        if hours[hi] < oos0: continue
        me = (hh == hi) & el
        if me.sum() < 30: continue
        wi.append(float(np.std(p[me]))); med.append(float(np.median(p[me])))
    print(nm, 'OOS mean within-hour std', round(float(np.mean(wi)), 3), '| std across hours of the hourly median', round(float(np.std(med)), 3), '| hours', len(wi))
# 3) live frames vs training-path rows, per feature
for t in (1795053600000, 1795057200000):
    if not os.path.exists(f'{cache}/x_{t}.npz'): print('frame', t, 'pruned'); continue
    z = np.load(f'{cache}/x_{t}.npz', allow_pickle=False); ls = list(z['symbol']); lf = z['feat']
    hi = hours.index(t); worst = {}; nmatch = 0; relw = {}
    for k, s in enumerate(ls):
        if s not in names: continue
        j = names.index(s); sel = np.nonzero((hh == hi) & (jj == j))[0]
        if not len(sel): continue
        nmatch += 1
        a1 = Xall[sel[0]].astype(float); b1 = lf[k].astype(float)
        both_nan = np.isnan(a1) & np.isnan(b1); dif = np.abs(a1 - b1); dif = np.where(both_nan, 0, np.where(np.isnan(dif), 1e9, dif))
        for fi, f in enumerate(feats): worst[f] = max(worst.get(f, 0), float(dif[fi]))
    print('LIVE frame vs TRAIN-PATH recompute', t, 'coins compared', nmatch, 'of', len(ls), 'max abs diff over every feature', max(worst.values()), 'features with diff>1e-6:', [(f, v) for f, v in worst.items() if v > 1e-6][:6])
# 4) the same hour three ways for 5 coins (feature vector excerpt)
t = 1795057200000
z = np.load(f'{cache}/x_{t}.npz', allow_pickle=False); ls = list(z['symbol']); lf = z['feat']; hi = hours.index(t)
for s in ('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT'):
    k = ls.index(s); j = names.index(s); sel = np.nonzero((hh == hi) & (jj == j))[0][0]
    cols = ['ret24', 'rsi14', 'd_ema200', 'xs_rank_ret24', 'xs_rank_d_ema200', 'xs_breadth_ema200', 'xs_mkt_ret24']
    print(s, 'LIVE', [round(float(lf[k][feats.index(c)]), 4) for c in cols], 'TRAIN-PATH', [round(float(Xall[sel][feats.index(c)]), 4) for c in cols], 'P_S', round(float(pS[sel]), 3))
