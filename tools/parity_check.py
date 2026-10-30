"""Section D: training/serving feature parity + no-lookahead check.

Methodology note (disclosed in VERIFY_REPORT.md): train.py fetches 3 YEARS of history per
TRAIN_SYMBOL via klines_range; the live cycle fetches WINDOW_BARS (2500) via klines. Re-fetching
3 years x ~90 coins for this audit would mean several hundred thousand candles. Instead this
script fetches WINDOW_BARS (2500, the SAME call bot.py makes) once per coin, caches it to
parity_cache.pkl, and runs three independent checks against that one fetch:

  [1] base-feature warm-up convergence: computes the 57 base features at a fixed target hour from
      several different amounts of trailing history (600/1000/1500/2000/2499 bars) ending at that
      hour, and reports how the EMA/ADX-style long-memory features' values move as warm-up grows.
      These indicators are mathematically infinite-memory (an EMA never fully "forgets" its seed),
      so some residual drift between a 2500-bar warm-up and train.py's 3-year warm-up is expected
      and is NOT a bug by itself - what matters is whether the drift is shrinking (converging) and
      how small it already is at 2500 bars, which bounds how much bigger it could still be at 3
      years.
  [2] xs_* cross-sectional skew: computes cross_sectional() once over the 64 TRAIN_SYMBOLS and
      once over today's live scanned universe (fetching the live-only coins too), and measures how
      much the xs_* values differ for the ~48 coins that are in both - this is a real, expected
      effect (different peer group -> different percentile ranks) and is a model-validity
      observation, not a code bug. Then calls cross_sectional() twice on the identical
      common-coin-set input and confirms byte-identical output (determinism check).
  [3] no-lookahead: appending 50 more (already-fetched, later) candles must not change any of the
      57 base features at random (coin, hour) pairs.
"""
import json
import pickle
import random
import sys
import os

sys.path.insert(0, __file__.rsplit('tools', 1)[0] or '.')
import binance    # noqa: E402
import config     # noqa: E402
import features as F   # noqa: E402

N_HOURS = 20
CACHE = os.path.join(os.path.dirname(__file__), 'parity_cache.pkl')
random.seed(20261030)

BASE_FEATURES = [
    'atrp', 'ret1', 'ret3', 'ret6', 'ret12', 'ret24', 'ret48', 'ret96', 'ret168', 'rsi2', 'rsi14', 'rsi14_d3',
    'd_ema20', 'd_ema50', 'd_ema200', 'ema50_slope', 'ema200_slope', 'adx', 'di_diff', 'chop', 'er14', 'er48',
    'r2_24', 'bbw_rank', 'bb_z', 'atr_ratio', 'vr1', 'vr6', 'pos20', 'pos100', 'd_hh100', 'd_ll100', 'clv',
    'body_atr', 'uwick', 'lwick', 'st1_dir', 'st1_age', 'st1_dist', 'hour', 'dow', 'h4_st_dir', 'h4_st_age',
    'h4_rsi14', 'h4_adx', 'h4_dist_ema50', 'h4_ret6', 'h12_st_dir', 'h12_st_age', 'h12_rsi14', 'h12_adx',
    'h12_dist_ema50', 'h12_ret6', 'btc_ret24', 'btc_ret168', 'btc_d_ema200', 'rs24']


def fetch_all(symbols, bars):
    out = {}
    for s in symbols:
        try:
            out[s] = binance.klines(s, bars)
        except Exception as e:
            print(f'  skip {s}: {e}')
    return out


def load_or_fetch():
    if os.path.exists(CACHE):
        with open(CACHE, 'rb') as f:
            return pickle.load(f)
    train_syms = [s.strip().upper() + 'USDT' for s in config.TRAIN_SYMBOLS if s.strip()]
    live_universe = sorted({r['symbol'] for r in binance.universe()})
    all_syms = list(dict.fromkeys(['BTCUSDT'] + train_syms + live_universe))
    print(f'fetching {config.WINDOW_BARS} bars for {len(all_syms)} symbols (train+live union) ...', flush=True)
    raw = fetch_all(all_syms, config.WINDOW_BARS)
    print(f'fetched {len(raw)}/{len(all_syms)}', flush=True)
    data = {'raw': raw, 'train_syms': set(train_syms), 'live_universe': set(live_universe)}
    with open(CACHE, 'wb') as f:
        pickle.dump(data, f)
    return data


def check1_warmup_convergence(raw, train_syms, btc_full_by_len):
    """For a few coins with known long history, compute base features at one fixed target hour
    using increasing trailing-history lengths and report how the long-memory features move."""
    lengths = [600, 1000, 1500, 2000, 2499]
    coins = [s for s in train_syms if s in raw and len(raw[s]) >= 2500][:5]
    long_memory_feats = ['d_ema200', 'ema200_slope', 'h4_dist_ema50', 'h12_rsi14', 'h12_adx',
                          'h12_dist_ema50', 'h12_ret6', 'btc_d_ema200', 'adx']
    report = {}
    for s in coins:
        df = raw[s]
        target_idx = len(df) - 60  # fixed target hour, same across all warm-up lengths
        vals = {}
        for L in lengths:
            start = max(0, target_idx + 1 - L)
            df_t = df.iloc[start:target_idx + 1].reset_index(drop=True)
            btc_t = btc_full_by_len(start, target_idx + 1)
            try:
                X = F.coin_features(df_t, btc_t, with_labels=False).iloc[-1]
            except Exception:
                continue
            vals[L] = {f: float(X.get(f)) for f in long_memory_feats if X.get(f) is not None}
        report[s] = vals
    return report


def check2_xs_skew(raw, train_syms, live_universe):
    common = train_syms & live_universe
    btc_full = F.btc_frame(raw['BTCUSDT'])

    def xsbase_for(coinset):
        out = {}
        for s in coinset:
            if s not in raw:
                continue
            try:
                Xi = F.coin_features(raw[s], btc_full, with_labels=False)
            except Exception:
                continue
            out[s] = Xi[['time'] + F.XS_BASE_COLS]
        return out

    xs_train = F.cross_sectional(xsbase_for(train_syms))
    xs_live = F.cross_sectional(xsbase_for(live_universe))

    diffs = []
    for s in common:
        if s not in xs_train or s not in xs_live:
            continue
        a, b = xs_train[s].iloc[-1], xs_live[s].iloc[-1]
        for f in F.XS_FEATURES:
            va, vb = a.get(f), b.get(f)
            if va != va or vb != vb:  # NaN
                continue
            diffs.append({'symbol': s, 'feature': f, 'train': float(va), 'live': float(vb), 'abs_diff': abs(va - vb)})

    # determinism check: restrict to common, compute twice, must be byte-identical
    common_base = xsbase_for(common)
    run1 = F.cross_sectional(common_base)
    run2 = F.cross_sectional(common_base)
    determinism_mismatches = 0
    for s in common_base:
        for f in F.XS_FEATURES:
            v1, v2 = run1[s].iloc[-1].get(f), run2[s].iloc[-1].get(f)
            if v1 != v2 and not (v1 != v1 and v2 != v2):
                determinism_mismatches += 1

    return diffs, determinism_mismatches, len(common)


def check3_no_lookahead(raw, train_syms):
    mismatches = []
    checked = 0
    btc_df = raw['BTCUSDT']
    coins = [s for s in train_syms if s in raw and len(raw[s]) > 1300][:15]
    for s in coins:
        df = raw[s]
        idxs = random.sample(range(1000, len(df) - 60), min(2, max(0, len(df) - 60 - 1000)))
        for idx in idxs:
            cut = df.iloc[:idx + 1].reset_index(drop=True)
            extended = df.iloc[:idx + 1 + 50].reset_index(drop=True)
            btc_cut = F.btc_frame(btc_df.iloc[:idx + 1].reset_index(drop=True))
            btc_ext = F.btc_frame(btc_df.iloc[:idx + 1 + 50].reset_index(drop=True))
            try:
                X_cut = F.coin_features(cut, btc_cut, with_labels=False).iloc[-1]
                X_ext = F.coin_features(extended, btc_ext, with_labels=False).iloc[idx]
            except Exception:
                continue
            checked += 1
            for f in BASE_FEATURES:
                a, b = X_cut.get(f), X_ext.get(f)
                if a is None or b is None:
                    continue
                a_nan, b_nan = (a != a), (b != b)
                if a_nan and b_nan:
                    continue
                if a_nan != b_nan or abs(a - b) > 1e-6 * max(1, abs(a)):
                    mismatches.append({'symbol': s, 'idx': idx, 'feature': f, 'cut': a, 'extended': b})
    return checked, mismatches


def main():
    data = load_or_fetch()
    raw, train_syms, live_universe = data['raw'], data['train_syms'], data['live_universe']
    print(f'train_syms={len(train_syms)} live_universe={len(live_universe)} common={len(train_syms & live_universe)}')

    def btc_full_by_len(start, end):
        return F.btc_frame(raw['BTCUSDT'].iloc[start:end].reset_index(drop=True))

    print('\n[1] warm-up convergence of long-memory features:')
    rep1 = check1_warmup_convergence(raw, train_syms, btc_full_by_len)
    for s, vals in rep1.items():
        print(f'  {s}:')
        lengths = sorted(vals.keys())
        for f in vals.get(lengths[-1], {}):
            series = [vals[L].get(f) for L in lengths]
            if series[0] is None:
                continue
            spread = max(v for v in series if v is not None) - min(v for v in series if v is not None)
            rel_spread = spread / max(1e-9, abs(series[-1]))
            print(f'    {f:16s} ' + ' -> '.join(f'{v:.6f}' if v is not None else 'NA' for v in series)
                  + f'   spread={spread:.2e} rel={rel_spread:.2e}')

    print('\n[2] xs_* cross-sectional skew (train coin-set vs live coin-set):')
    diffs, determinism_mismatches, n_common = check2_xs_skew(raw, train_syms, live_universe)
    if diffs:
        import statistics
        by_feat = {}
        for d in diffs:
            by_feat.setdefault(d['feature'], []).append(d['abs_diff'])
        for f, vals in by_feat.items():
            print(f'  {f:20s} n={len(vals):3d} mean_abs_diff={statistics.mean(vals):.4f} max_abs_diff={max(vals):.4f}')
    print(f'  determinism check (same coinset, called twice): {determinism_mismatches} mismatches')
    print(f'  common coins compared: {n_common}')

    print('\n[3] no-lookahead:')
    checked, la_mismatches = check3_no_lookahead(raw, train_syms)
    print(f'  {checked} (coin,hour) pairs checked, {len(la_mismatches)} mismatches')
    for m in la_mismatches[:10]:
        print('   ', m)

    report = {
        'warmup_convergence': rep1,
        'xs_skew_n_diffs': len(diffs),
        'xs_skew_max_abs_diff': max((d['abs_diff'] for d in diffs), default=0),
        'xs_determinism_mismatches': determinism_mismatches,
        'common_coins': n_common,
        'lookahead_checked': checked,
        'lookahead_mismatches': len(la_mismatches),
    }
    with open(os.path.join(os.path.dirname(__file__), '..', 'parity_report.json'), 'w') as f:
        json.dump(report, f, indent=1, default=str)


if __name__ == '__main__':
    main()
