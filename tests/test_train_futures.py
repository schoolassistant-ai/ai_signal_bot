"""T1.1: futures dataset + training pipeline. No network: every download is mocked / synthetic.
Covers the archive helpers, the shared universe/xs definitions (G3 parity), the staged pipeline end to end on
synthetic coins (features == live coin_features, xs == the one shared function, no look-ahead), the memory guard,
resumability and the job's safety rules (credentials refused, JOB_ENABLED, public endpoints only)."""
import hashlib
import io
import json
import os
import re
import zipfile

import numpy as np
import pandas as pd
import pytest

import features as F
import futures_data as fd
import train_futures as T
import universe as U

HOUR = fd.HOUR_MS
T0 = 1_735_689_600_000          # 2025-01-01 00:00 UTC


# ------------------------------------------------------------------ archive helpers
def _zip(csv_text, name='X-1h-2025-01.csv'):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr(name, csv_text)
    return b.getvalue()


def test_checksum_ok_and_mismatch_and_malformed():
    z = _zip('1,2,3\n')
    good = hashlib.sha256(z).hexdigest() + '  X.zip'
    assert fd.verify_and_read_zip(z, good) == b'1,2,3\n'
    with pytest.raises(ValueError, match='sha256 mismatch'):
        fd.verify_and_read_zip(z, '0' * 64 + '  X.zip')
    with pytest.raises(ValueError, match='malformed'):
        fd.verify_and_read_zip(z, 'nonsense')


def test_parse_header_row_and_microseconds():
    hdr = 'open_time,open,high,low,close,volume,close_time,quote_volume,count,tb,tq,ignore\n'
    row = '1735689600000000,1,2,0.5,1.5,10,1735693199999999,15,3,1,1,0\n'
    a = fd._parse_klines_csv((hdr + row).encode())
    assert a.shape == (1, 7)
    assert a[0, 0] == 1735689600000 and a[0, 5] == 10 and a[0, 6] == 15


def test_unpublished_archive_is_none_and_missing_checksum_refused(monkeypatch):
    monkeypatch.setattr(fd, '_http_get', lambda url, **k: None)
    assert fd.fetch_archive_file('u') is None
    calls = {'u': b'zip', 'u.CHECKSUM': None}
    monkeypatch.setattr(fd, '_http_get', lambda url, **k: calls[url])
    with pytest.raises(ValueError, match='without checksum'):
        fd.fetch_archive_file('u')


def test_list_symbols_keeps_delisted_perps_drops_dated_and_non_usdt(monkeypatch):
    xml = ('<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>'
           + ''.join(f'<CommonPrefixes><Prefix>{fd.MONTHLY_PREFIX}{s}/</Prefix></CommonPrefixes>'
                     for s in ('BTCUSDT', 'LUNAUSDT', 'BTCUSDT_240628', 'ETHUSDC', 'BTCDOMUSDT')) + '</ListBucketResult>')
    monkeypatch.setattr(fd, '_http_get', lambda url, **k: xml.encode())
    assert fd.list_symbols() == ['BTCDOMUSDT', 'BTCUSDT', 'LUNAUSDT']


def test_month_range_and_daily_fill_stops_at_first_unpublished_day(monkeypatch):
    assert fd.month_range(T0, T0 + 40 * 24 * HOUR) == ['2025-01', '2025-02']
    seen = []

    def fake(url):
        seen.append(url)
        return np.array([[T0 + len(seen) * 24 * HOUR - 24 * HOUR, 1, 1, 1, 1, 1, 1]], float) if len(seen) < 3 else None
    monkeypatch.setattr(fd, 'fetch_archive_file', fake)
    arr, t = fd._daily_then_rest('X', T0, T0 + 10 * 24 * HOUR, use_rest=False)
    assert len(arr) == 2 and t == T0 + 48 * HOUR and len(seen) == 3


def test_load_symbol_caches_monthly_files_and_never_refetches(monkeypatch, tmp_path):
    bars = np.array([[T0 + i * HOUR, 1, 2, 0.5, 1.5, 3, 4] for i in range(24 * 31)], float)
    n = []

    def fake(url):
        n.append(url)
        return bars if '2025-01' in url else None
    monkeypatch.setattr(fd, 'fetch_archive_file', fake)
    end = T0 + 31 * 24 * HOUR
    a = fd.load_symbol('X', str(tmp_path), T0, end, use_rest_tail=False)
    assert len(a) == 744
    k = len(n)
    b = fd.load_symbol('X', str(tmp_path), T0, end, use_rest_tail=False)
    assert len(n) == k and len(b) == 744                    # cached forever


def test_rest_tail_aborts_on_rate_limit(monkeypatch):
    class R:
        status_code = 429
    monkeypatch.setattr(fd.S, 'get', lambda *a, **k: R())
    monkeypatch.setattr(fd, 'REST_MIN_INTERVAL_S', 0.0)
    with pytest.raises(fd.RateLimited):
        fd.rest_tail('X', T0, T0 + 5 * HOUR)


# ------------------------------------------------------------------ universe / xs definitions (G3)
def test_vol24_is_trailing_sum_of_24_closed_bars_nan_until_24():
    q = np.arange(1, 31, dtype=float)
    v = U.vol24(q)
    assert np.isnan(v[:23]).all() and v[23] == q[:24].sum() and v[29] == q[6:30].sum()
    assert U.eligible(v, 100.0)[23] and not U.eligible(v, 100.0)[0]


def test_stable_symbols():
    assert U.is_stable_symbol('USDCUSDT') and U.is_stable_symbol('FDUSDUSDT') and not U.is_stable_symbol('BTCUSDT')


def _planes(rng, H=50, C=7):
    base = rng.normal(size=(len(U.XS_COLS), H, C))
    base[:, :5, 0] = np.nan                         # coin 0 starts late
    base[:, 30:, 3] = np.nan                        # coin 3 delisted
    v24 = rng.uniform(0.5e6, 20e6, size=(H, C))
    v24[np.isnan(base[0])] = np.nan
    return base, v24


def test_xs_chunk_any_chunking_and_single_hour_equal_full_history():
    base, v24 = _planes(np.random.default_rng(1))
    r, b, m = U.xs_chunk(base, v24)
    for a, z in ((0, 13), (13, 29), (29, 50)):
        r2, b2, m2 = U.xs_chunk(base[:, a:z], v24[a:z])
        assert np.array_equal(r[:, a:z], r2, equal_nan=True) and np.array_equal(b[a:z], b2, equal_nan=True)
        assert np.array_equal(m[a:z], m2, equal_nan=True)
    for h in (7, 31, 49):                           # the live call: ONE hour
        r1, b1, m1 = U.xs_chunk(base[:, h:h + 1], v24[h:h + 1])
        assert np.array_equal(r[:, h], r1[:, 0], equal_nan=True)
        assert np.array_equal(b[h:h + 1], b1, equal_nan=True) and np.array_equal(m[h:h + 1], m1, equal_nan=True)


def _frames(base, times):
    C = base.shape[2]
    out = {}
    for j in range(C):
        d = pd.DataFrame({'time': times})
        for i, c in enumerate(U.XS_COLS):
            d[c] = base[i, :, j]
        out[f'S{j}'] = d
    return out


def test_with_mask_disabled_equals_the_spot_cross_sectional_function_exactly():
    base, v24 = _planes(np.random.default_rng(2))
    times = pd.date_range('2025-01-01', periods=base.shape[1], freq='h')
    frames = _frames(base, times)
    ours = U.cross_sectional_futures(frames, {s: v24[:, j] for j, s in enumerate(frames)}, breadth_min_vol=-np.inf)
    ref = F.cross_sectional(frames)
    for s in frames:
        pd.testing.assert_frame_equal(ours[s], ref[s], check_exact=False, rtol=0, atol=1e-12)


def test_breadth_and_market_return_use_only_coins_above_1m():
    base, v24 = _planes(np.random.default_rng(3))
    v24[:, 1] = 0.2e6                               # coin 1 never qualifies
    r, b, m = U.xs_chunk(base, v24)
    h = 20
    ok = (~np.isnan(base[3, h])) & (v24[h] >= U.BREADTH_MIN_VOL_USD)
    assert ok.sum() < base.shape[2]
    assert b[h] == pytest.approx(((base[3, h] > 0) & ok).sum() / ok.sum())
    assert m[h] == pytest.approx(np.median(base[0, h][ok]))
    assert not np.isnan(r[0, h, 1])                 # ranked anyway: the rank population ignores volume


# ------------------------------------------------------------------ synthetic pipeline
def _synth(n, seed, price0=10.0, vol=2e6):
    rng = np.random.default_rng(seed)
    c = price0 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[price0, c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.003, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.003, n)))
    q = vol * (1 + 0.3 * rng.random(n))
    return np.column_stack([T0 + np.arange(n) * HOUR, o, h, l, c, q / c, q])


@pytest.fixture
def job(tmp_path, monkeypatch):
    names = ['BTC', 'AAA', 'BBB', 'CCC', 'DDD', 'EEE']
    N = 3000
    data = {f'{s}USDT': _synth(N, i + 10) for i, s in enumerate(names)}
    data['CCCUSDT'] = data['CCCUSDT'][400:]                       # listed later
    data['DDDUSDT'] = data['DDDUSDT'][:2600]                      # delisted earlier
    state = {'data': data}
    monkeypatch.setattr(fd, 'fetch_underlying_types', lambda: {})
    monkeypatch.setattr(fd, 'load_symbol', lambda sym, cache, s, e, use_rest_tail=True: state['data'][sym][
        (state['data'][sym][:, 0] >= s) & (state['data'][sym][:, 0] + HOUR <= e)].copy())
    monkeypatch.setattr(T, 'PARAMS', dict(T.PARAMS, min_data_in_leaf=50))
    monkeypatch.setattr(T, 'ROUNDS', 5)
    end = T0 + N * HOUR
    cfg = T.make_cfg('small', workdir=str(tmp_path / 'w'), years=0.12, max_rss_mb=0, threads=1, end_ms=end,
                     coins=names, use_rest=False)
    os.makedirs(cfg['workdir'], exist_ok=True)
    return cfg, state


def _run(cfg, letters='ABCDE'):
    return {s: T.STAGE_FUNCS[s](cfg) for s in letters}


def _population_frames(raw, btc, with_labels):
    """The reference the live side would build: coin_features per coin, then the CAUSAL rank population (age >= MIN_AGE_BARS
    so far, real bar) masked into the XS columns, then the one shared xs function."""
    X = {s: F.coin_features(T.to_frame(a), btc, with_labels=with_labels) for s, a in raw.items()}
    v24 = {s: U.vol24(a[:, 6]) for s, a in raw.items()}
    fr = {}
    for s, a in raw.items():
        pop = U.age_ok(len(a)) & (a[:, 7] == 0)
        f = X[s][['time'] + F.XS_BASE_COLS].copy()
        f.loc[~pop, F.XS_BASE_COLS] = np.nan
        fr[s] = f
    return X, v24, fr


def test_pipeline_end_to_end_features_equal_live_code_and_xs_equal_shared_function(job):
    cfg, state = job
    out = _run(cfg)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    assert uni['coins'] == sorted(uni['coins']) and 'BTCUSDT' in uni['coins'] and len(uni['coins']) == 6
    # reference computed the way the live side would: coin_features per coin, then the one shared xs function
    raw = {s: np.load(T.P(cfg, 'raw', s + '.npy')) for s in uni['coins']}
    btc = F.btc_frame(T.to_frame(raw['BTCUSDT'])[['time', 'close']])
    X, v24, fr = _population_frames(raw, btc, True)
    xs = U.cross_sectional_futures(fr, v24)
    base = T.base_feature_names()
    for j, s in enumerate(uni['coins']):
        z = np.load(T.P(cfg, 'shards', s + '.full.npz'))
        hidx = z['hidx'].astype(np.int64)
        assert len(hidx) > 100
        t_ms = uni['grid_start_ms'] + hidx * HOUR
        pos = ((t_ms - raw[s][0, 0]) // HOUR).astype(int)
        assert np.all(raw[s][pos, 0] == t_ms)
        assert np.all(v24[s][pos] >= U.TRAIN_MIN_VOL_USD)
        ref = X[s][base].to_numpy(np.float32)[pos]
        assert np.array_equal(z['X'][:, :len(base)], ref, equal_nan=True)                  # live feature code, unchanged
        refxs = xs[s].drop(columns='time').to_numpy(np.float32)[pos]
        assert np.allclose(z['X'][:, len(base):], refxs, atol=1e-6, equal_nan=True)         # shared xs definition
        assert np.array_equal(z['RL'], X[s]['RL'].to_numpy(np.float32)[pos], equal_nan=True)
        assert not np.isnan(z['X'][:, base.index('ret168')]).any() and not np.isnan(z['RL']).any()
    assert out['E']['rows'] > 100
    meta = json.load(open(T.P(cfg, 'models_fut', out['E']['version'], 'meta.json')))
    assert meta['features'] == T.all_feature_names() and len(meta['features']) == 65
    assert os.path.exists(T.P(cfg, 'models_fut', out['E']['version'], 'model_L.txt'))
    # the delisted and the late coin are IN the universe (no survivorship bias)
    assert {'CCCUSDT', 'DDDUSDT'} <= set(uni['coins'])


def test_single_hour_live_style_call_reproduces_the_training_row(job):
    cfg, _ = job
    _run(cfg, 'AB')
    uni = json.load(open(T.P(cfg, 'universe.json')))
    raw = {s: np.load(T.P(cfg, 'raw', s + '.npy')) for s in uni['coins']}
    btc = F.btc_frame(T.to_frame(raw['BTCUSDT'])[['time', 'close']])
    X, v24, fr = _population_frames(raw, btc, False)
    full = U.cross_sectional_futures(fr, v24)
    t = pd.Timestamp(T0 + 2500 * HOUR, unit='ms')
    one, one_v = {}, {}
    for s in X:
        i = int(np.nonzero(X[s]['time'].to_numpy() == t.to_datetime64())[0][0])
        one[s] = fr[s].iloc[i:i + 1].reset_index(drop=True)
        one_v[s] = v24[s][i:i + 1]
    live = U.cross_sectional_futures(one, one_v)
    for s in X:
        i = int(np.nonzero(X[s]['time'].to_numpy() == t.to_datetime64())[0][0])
        a = live[s].drop(columns='time').to_numpy()[0]
        b = full[s].drop(columns='time').to_numpy()[i]
        assert np.allclose(a, b, equal_nan=True, atol=1e-12)


def test_no_lookahead_features_at_hour_t_do_not_change_when_the_future_is_removed(job):
    cfg, state = job
    _run(cfg, 'ABCD')
    z_full = {s: np.load(T.P(cfg, 'shards', s + '.full.npz')) for s in json.load(open(T.P(cfg, 'universe.json')))['coins']}
    cut = T0 + 2300 * HOUR        # CCC then has 1900 bars: the old whole-window MIN_BARS=2000 filter would have dropped it
    for s in state['data']:
        state['data'][s] = state['data'][s][state['data'][s][:, 0] < cut]
    # same grid origin (hidx is relative to grid_start_ms), only the data end moves back
    cfg2 = dict(cfg, workdir=cfg['workdir'] + '2', end_ms=cut)
    os.makedirs(cfg2['workdir'], exist_ok=True)
    _run(cfg2, 'ABCD')
    assert json.load(open(T.P(cfg2, 'universe.json')))['coins'] == sorted(z_full)
    for s, zf in z_full.items():
        zc = np.load(T.P(cfg2, 'shards', s + '.full.npz'))
        hf, hc = zf['hidx'].astype(int), zc['hidx'].astype(int)
        # compare every hour that closes well before the cut (labels need up to 48 h of future, features need none)
        cut_h = int((cut - cfg['grid_start_ms']) // HOUR) - 60
        keep_f = np.isin(hf, hc) & (hf < cut_h)
        keep_c = np.isin(hc, hf) & (hc < cut_h)
        assert keep_f.sum() > 100
        assert np.array_equal(zf['X'][keep_f], zc['X'][keep_c], equal_nan=True), s


def test_resumable_finished_units_are_skipped(job, monkeypatch):
    cfg, _ = job
    _run(cfg, 'AB')
    calls = []
    real = F.coin_features
    monkeypatch.setattr(F, 'coin_features', lambda *a, **k: calls.append(1) or real(*a, **k))
    T.stage_B(cfg)
    assert calls == []                              # every coin already has its .done marker
    os.remove(T.P(cfg, 'shards', 'AAAUSDT.done'))
    T.stage_B(cfg)
    assert len(calls) == 1                          # only the unfinished coin is rebuilt


def test_only_stablecoins_and_non_coin_underlyings_are_excluded_short_and_flat_coins_stay_but_yield_no_rows(job, monkeypatch):
    cfg, state = job
    state['data']['USDCUSDT'] = _synth(3000, 99)
    state['data']['TINYUSDT'] = _synth(3000, 98)[:500]
    flat = _synth(3000, 97)
    flat[:, 1:5] = 10.0 * (1 + 1e-5 * np.sin(np.arange(3000)))[:, None]
    state['data']['FLATUSDT'] = flat
    state['data']['EQUITYUSDT'] = _synth(3000, 96)
    monkeypatch.setattr(fd, 'fetch_underlying_types', lambda: {'EQUITYUSDT': 'EQUITY', 'AAAUSDT': 'COIN'})
    cfg = dict(cfg, coins=['BTC', 'AAA', 'USDC', 'TINY', 'FLAT', 'EQUITY'])
    T.stage_A(cfg)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    assert uni['coins'] == ['AAAUSDT', 'BTCUSDT', 'FLATUSDT', 'TINYUSDT']      # no whole-window filter any more
    ex = uni['excluded']
    assert set(ex) == {'USDCUSDT', 'EQUITYUSDT'} and 'stablecoin' in ex['USDCUSDT'] and 'EQUITY' in ex['EQUITYUSDT']
    T.stage_B(cfg)
    rows = {s: len(np.load(T.P(cfg, 'shards', s + '.npz'))['hidx']) for s in uni['coins']}
    assert rows['TINYUSDT'] == 0 and rows['FLATUSDT'] == 0 and rows['AAAUSDT'] > 100   # per-hour causal rules, not coin bans


def test_causal_helpers_age_atr_gap_horizon():
    assert not U.age_ok(1500)[U.MIN_AGE_BARS - 2] and U.age_ok(1500)[U.MIN_AGE_BARS - 1]
    assert not U.horizon_ok(100)[100 - 1 - 47] and U.horizon_ok(100)[100 - 1 - 48] and U.horizon_ok(100)[0]
    f = np.zeros(1000, bool)
    f[500] = True
    t = U.gap_taint(f)
    assert not t[500 - U.LABEL_FWD_BARS - 1] and t[500 - U.LABEL_FWD_BARS] and t[500 + U.GAP_BACK_BARS] and not t[500 + U.GAP_BACK_BARS + 1]
    # the trailing ATR% median at hour t does not change when the future is removed
    a = _synth(3000, 4)
    full = U.trailing_median_atrp(a[:, 2], a[:, 3], a[:, 4])
    cut = U.trailing_median_atrp(a[:2000, 2], a[:2000, 3], a[:2000, 4])
    assert np.array_equal(full[:2000], cut, equal_nan=True) and np.isnan(full[:U.ATR_TRAIL_MIN]).all()


def test_gap_rows_are_dropped_and_the_synthetic_bar_is_not_in_the_rank_population(job):
    cfg, state = job
    gap_at = 1500                                       # absolute bar index in the synth series
    state['data']['AAAUSDT'] = np.delete(state['data']['AAAUSDT'], np.arange(gap_at, gap_at + 5), axis=0)
    _run(cfg, 'AB')
    uni = json.load(open(T.P(cfg, 'universe.json')))
    g0 = int((T0 + gap_at * HOUR - uni['grid_start_ms']) // HOUR)
    h = np.load(T.P(cfg, 'shards', 'AAAUSDT.npz'))['hidx'].astype(int)
    assert len(h) > 100
    assert not np.any((h >= g0 - U.LABEL_FWD_BARS) & (h <= g0 + 4 + U.GAP_BACK_BARS))     # every row touching the gap is gone
    k, H, C = T._panel_shape(uni)
    panel = np.memmap(T.P(cfg, 'panel.f64'), dtype=np.float64, mode='r', shape=(k, H, C))
    j = uni['coins'].index('AAAUSDT')
    assert np.isnan(panel[:, g0:g0 + 5, j]).all()                       # live would not have those bars
    assert not np.isnan(panel[:6, g0 + 6, j]).all()                     # but the real bar right after is in the population
    other = np.load(T.P(cfg, 'shards', 'BBBUSDT.npz'))['hidx'].astype(int)
    assert np.any((other >= g0) & (other < g0 + 5))                     # other coins keep those hours


def test_delisted_coin_has_no_rows_whose_label_horizon_passes_its_last_bar(job):
    cfg, state = job
    _run(cfg, 'AB')
    uni = json.load(open(T.P(cfg, 'universe.json')))
    last_h = int((state['data']['DDDUSDT'][-1, 0] - uni['grid_start_ms']) // HOUR)
    h = np.load(T.P(cfg, 'shards', 'DDDUSDT.npz'))['hidx'].astype(int)
    assert h.max() <= last_h - 48 and h.max() > last_h - 48 - 5          # kept right up to the censoring edge, not beyond


def test_purged_train_mask_embargo_at_least_the_label_horizon():
    h = np.arange(0, 1000)
    m = T.purged_train_mask(h, 400, 500)
    assert T.EMBARGO_HOURS >= T.MAX_HOLD_H >= 48
    assert m[:352].all() and not m[352:548].any() and m[548:].all()
    assert not T.purged_train_mask(h, 400, 500, embargo=0)[400 - T.MAX_HOLD_H + 1]      # never below the label horizon


def test_float32_vs_float64_inputs_do_not_move_the_threshold_decisions(job):
    import lightgbm as lgb
    cfg, _ = job
    out = _run(cfg)
    ver = out['E']['version']
    meta = json.load(open(T.P(cfg, 'models_fut', ver, 'meta.json')))
    z = np.load(T.P(cfg, 'shards', 'AAAUSDT.full.npz'))
    X32 = z['X'].astype(np.float32)
    for side in 'LS':
        m = lgb.Booster(model_file=T.P(cfg, 'models_fut', ver, f'model_{side}.txt'))
        p32, p64 = m.predict(X32), m.predict(X32.astype(np.float64))
        thr = meta['thr_' + side]
        assert np.mean((p32 >= thr) != (p64 >= thr)) <= 1e-3
        assert np.allclose(p32, p64, atol=1e-6)
    assert meta['embargo_hours'] >= 48 and meta['min_age_bars'] == U.MIN_AGE_BARS


def test_gap_fill_flat_bar_zero_volume_and_counted(job):
    a = _synth(10, 5)
    b = np.delete(a, [3, 4], axis=0)
    d, n = T.fill_gaps(b)
    assert d.shape == (10, 8) and list(d[:, 7]) == [0, 0, 0, 1, 1, 0, 0, 0, 0, 0]
    assert n == 2 and len(d) == 10 and np.array_equal(d[:, 0], a[:, 0])
    assert d[3, 1] == d[3, 2] == d[3, 3] == d[3, 4] == b[2, 4] and d[3, 5] == 0 and d[3, 6] == 0
    assert T.fill_gaps(a)[1] == 0 and T.fill_gaps(a)[0][:, 7].sum() == 0 and T.fill_gaps(np.empty((0, 7)))[1] == 0


def test_window_and_stride_match_train_py_semantics():
    uni = {'data_end_ms': T0 + 10_000 * HOUR, 'grid_start_ms': T0}
    lo, hi = T.window_hours(uni, 0.5)
    assert hi == 10_000 - 48 and lo == 10_000 - 4380
    h = np.arange(0, 10_000)
    idx = T.select_rows(h, lo, hi)
    assert h[idx].min() >= lo and h[idx].max() < hi and np.all(np.diff(idx) == 3)


# ------------------------------------------------------------------ memory guard
def test_memory_guard_aborts_cleanly_and_reports(job, monkeypatch):
    cfg, _ = job
    cfg = dict(cfg, max_rss_mb=1)                   # far below any python process
    code = T.run_stage('A', cfg)
    rec = json.load(open(T.P(cfg, 'stage_A.json')))
    assert code == T.EXIT_MEMORY and rec['ok'] is False and 'MAX_RSS_MB' in rec['error']
    cur, peak = T.mem_mb()
    assert cur and peak and peak >= cur * 0.5


def test_train_stage_refuses_before_allocating_when_the_estimate_exceeds_the_cap(job):
    cfg, _ = job
    _run(cfg, 'ABCD')
    with pytest.raises(T.MemoryGuard, match='before allocating'):
        T.stage_E(dict(cfg, max_rss_mb=0.01))


# ------------------------------------------------------------------ job safety
@pytest.mark.parametrize('var', T.FORBIDDEN_ENV)
def test_refuses_to_start_with_any_credential_like_variable(var, monkeypatch):
    monkeypatch.setenv(var, 'x')
    with pytest.raises(SystemExit, match=var):
        T.main(['--small'])


def test_full_mode_does_nothing_unless_job_enabled(monkeypatch, capsys):
    for v in T.FORBIDDEN_ENV:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: pytest.fail('must not run'))
    assert T.main(['--mode', 'full']) == 0
    assert 'JOB_ENABLED' in capsys.readouterr().out


def test_sources_use_public_endpoints_only_and_never_import_the_bot():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fn in ('train_futures.py', 'futures_data.py', 'universe.py'):
        src = open(os.path.join(root, fn), encoding='utf-8').read()
        code = re.sub(r'""".*?"""', '', src, flags=re.S)
        assert not re.search(r'^\s*(import|from)\s+(bot|binance_execution|binance_live_execution|binance_account|execution|telegram|trades|config)\b', code, re.M), fn
        # the credential-refusal tuple names the forbidden variables on purpose - strip it before scanning
        code_wo_env = re.sub(r'FORBIDDEN_ENV\s*=\s*\([^)]*\)', '', code, flags=re.S)
        for bad in ('signature', 'X-MBX-APIKEY', 'hmac', '/order', 'algoOrder', 'listenKey', 'api_secret', 'API_KEY'):
            assert bad not in code_wo_env, (fn, bad)
        assert 'POST' not in code and '.post(' not in code, fn


def test_railway_settings_doc_records_the_trainer_cron_and_restart_policy():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert not os.path.exists(os.path.join(root, 'railway.json')) and not os.path.exists(os.path.join(root, 'railway.job.json'))      # config-as-code files are gone (T0.8)
    doc = open(os.path.join(root, 'docs', 'RAILWAY_SETTINGS.md'), encoding='utf-8').read()
    assert '`20 3 2,3 * *`' in doc and 'Never' in doc and 'python train_futures.py --mode full' in doc


def test_changed_window_discards_stale_shards_but_keeps_the_archive_cache(job):
    cfg, _ = job
    os.makedirs(os.path.join(cfg['workdir'], 'archive'), exist_ok=True)
    open(os.path.join(cfg['workdir'], 'archive', 'keep.zip'), 'w').write('x')
    T.reset_if_grid_changed(cfg)
    _run(cfg, 'AB')
    assert os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.done'))
    T.reset_if_grid_changed(cfg)                                  # same window: nothing is discarded
    assert os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.done'))
    T.reset_if_grid_changed(dict(cfg, end_ms=cfg['end_ms'] - HOUR))
    assert not os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.done'))
    assert not os.path.exists(T.P(cfg, 'raw', 'AAAUSDT.npy'))
    assert os.path.exists(os.path.join(cfg['workdir'], 'archive', 'keep.zip'))


def test_old_schema_build_is_discarded_on_resume_even_with_the_same_window(job):
    """Regression: shards built before V/HL/HS existed were reused silently (stage F: KeyError 'V')."""
    cfg, _ = job
    os.makedirs(os.path.join(cfg['workdir'], 'archive'), exist_ok=True)
    open(os.path.join(cfg['workdir'], 'archive', 'keep.zip'), 'w').write('x')
    T.reset_if_grid_changed(cfg)
    _run(cfg, 'AB')
    sig_path = T.P(cfg, 'run_sig.json')
    sig = json.load(open(sig_path))
    assert sig['schema'] == 3
    sig['schema'] = 2                                             # what an old build left behind; window/coins identical
    json.dump(sig, open(sig_path, 'w'))
    T.reset_if_grid_changed(cfg)
    assert not os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.done'))
    assert os.path.exists(os.path.join(cfg['workdir'], 'archive', 'keep.zip'))


# ------------------------------------------------------------------ T1.1d Railway findings: universe / robustness / diagnostics
class _Resp:
    def __init__(self, js):
        self._js = js

    def raise_for_status(self):
        pass

    def json(self):
        return self._js


def _info(rows):
    return {'symbols': [dict(symbol=s, contractType=c, underlyingType=u, status='TRADING') for s, c, u in rows]}


def test_tradifi_perpetuals_are_returned_by_the_underlying_type_lookup_and_excluded(monkeypatch):
    """The Railway bug: the lookup kept only contractType == PERPETUAL, so every TRADIFI_PERPETUAL (stocks) was 'unknown' -> COIN."""
    rows = [('BTCUSDT', 'PERPETUAL', 'COIN'), ('NOTUSDT', 'PERPETUAL', 'COIN'), ('AMZNUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'),
            ('BABAUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'), ('NKEUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'), ('BYDUSDT', 'TRADIFI_PERPETUAL', 'HK_EQUITY'),
            ('ASTSUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'), ('BITOUSDT', 'TRADIFI_PERPETUAL', 'EQUITY'), ('XAUUSDT', 'TRADIFI_PERPETUAL', 'COMMODITY'),
            ('NEWTFUSDT', 'TRADIFI_PERPETUAL', 'COIN'),            # tradfi contract that claims COIN: still not crypto
            ('BTCDOMUSDT', 'PERPETUAL', 'INDEX'), ('PREDICTUSDT', 'PERPETUAL', 'PREMARKET')]
    monkeypatch.setattr(fd.S, 'get', lambda *a, **k: _Resp(_info(rows)))
    types = fd.fetch_underlying_types()
    assert set(types) == {r[0] for r in rows}
    for sym in ('AMZNUSDT', 'BABAUSDT', 'NKEUSDT', 'BYDUSDT', 'ASTSUSDT', 'BITOUSDT', 'XAUUSDT', 'NEWTFUSDT', 'BTCDOMUSDT', 'PREDICTUSDT'):
        assert U.classify_symbol(sym, types) is not None, sym
    assert U.classify_symbol('NOTUSDT', types) is None and U.classify_symbol('BTCUSDT', types) is None


def test_delisted_non_crypto_symbols_are_excluded_by_the_maintained_list():
    # delisted symbols are absent from exchangeInfo: only the list can exclude them
    assert U.NON_CRYPTO_DELISTED and all(s.endswith('USDT') and not U.is_stable_symbol(s) for s in U.NON_CRYPTO_DELISTED)
    for sym in U.NON_CRYPTO_DELISTED:
        assert 'delisted' in U.classify_symbol(sym, {})
    assert U.classify_symbol('EOSUSDT', {}) is None          # a delisted CRYPTO coin stays (no survivorship bias)
    assert U.classify_symbol('USDCUSDT', {}) == 'stablecoin base'


def test_full_mode_refuses_to_build_when_the_underlying_type_lookup_fails(job, monkeypatch):
    cfg, state = job

    def boom():
        raise ConnectionError('451')
    monkeypatch.setattr(fd, 'fetch_underlying_types', boom)
    monkeypatch.setattr(T.time, 'sleep', lambda s: None)
    monkeypatch.setattr(fd, 'list_symbols', lambda: sorted(state['data']))
    with pytest.raises(RuntimeError, match='unclassified universe'):
        T.stage_A(dict(cfg, coins=None))


def test_stage_a_reports_exclusions_by_reason_and_lists_unclassified(job, monkeypatch, capsys):
    cfg, state = job
    state['data']['AMZNUSDT'] = _synth(3000, 61)
    state['data']['FOOTBALLUSDT'] = _synth(3000, 62)
    monkeypatch.setattr(fd, 'fetch_underlying_types', lambda: {'AMZNUSDT': 'EQUITY', 'AAAUSDT': 'COIN'})
    monkeypatch.setattr(fd, 'list_symbols', lambda: sorted(state['data']))
    r = T.stage_A(dict(cfg, coins=None))
    out = capsys.readouterr().out
    uni = json.load(open(T.P(cfg, 'universe.json')))
    assert 'AMZNUSDT' not in uni['coins'] and 'FOOTBALLUSDT' not in uni['coins']
    assert 'excluded [underlyingType EQUITY] 1: AMZNUSDT' in out and 'FOOTBALLUSDT' in out
    assert r['excluded'] == 2 and 'BBBUSDT' in uni['unclassified']


def test_coin_features_needs_168_bars_and_short_coins_are_skipped_not_fatal(job):
    a = _synth(400, 5)
    btc = F.btc_frame(T.to_frame(_synth(400, 6))[['time', 'close']])
    with pytest.raises(ValueError):
        F.coin_features(T.to_frame(a[:U.MIN_FEATURE_BARS - 1]), btc, with_labels=True)
    F.coin_features(T.to_frame(a[:U.MIN_FEATURE_BARS]), btc, with_labels=True)        # pins the constant to the real behaviour
    cfg, state = job
    state['data']['NEWUSDT'] = _synth(3000, 7)[-45:]                                   # NUUSDT on Railway: 45 bars
    cfg = dict(cfg, coins=cfg['coins'] + ['NEW'])
    T.stage_A(cfg)
    res = T.stage_B(cfg)
    assert res['skipped_short'] == 1 and res['failed'] == 0
    z = np.load(T.P(cfg, 'shards', 'NEWUSDT.npz'))
    assert len(z['hidx']) == 0 and z['X'].shape[1] == len(T.base_feature_names())
    T.stage_C(cfg), T.stage_D(cfg)                                                      # downstream tolerates the empty shard


def test_a_failing_coin_is_logged_with_traceback_skipped_counted_and_retried_on_rerun(job, monkeypatch, capsys):
    cfg, _ = job
    T.stage_A(cfg)
    real = F.coin_features

    def flaky(g, btc, **k):
        if float(g['close'].iloc[0]) == _first_close['BBBUSDT']:
            raise KeyError('boom-BBB')
        return real(g, btc, **k)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    _first_close = {s: float(np.load(T.P(cfg, 'raw', s + '.npy'))[0, 4]) for s in uni['coins']}
    monkeypatch.setattr(F, 'coin_features', flaky)
    res = T.stage_B(cfg)
    out = capsys.readouterr().out
    assert res['failed'] == 1 and list(res['failed_coins']) == ['BBBUSDT']
    assert 'COIN FAILED BBBUSDT' in out and 'Traceback (most recent call last)' in out and "KeyError: 'boom-BBB'" in out
    j = uni['coins'].index('BBBUSDT')
    panel = np.memmap(T.P(cfg, 'panel.f64'), dtype=np.float64, mode='r', shape=T._panel_shape(uni))
    assert np.isnan(np.array(panel[:, :, j])).all()
    assert len(np.load(T.P(cfg, 'shards', 'BBBUSDT.npz'))['hidx']) == 0
    T.stage_C(cfg)
    T.stage_D(cfg)
    assert os.path.exists(T.P(cfg, 'shards', 'BBBUSDT.full.npz'))
    assert 'FAILED in stage B' in T.universe_line(cfg, json.load(open(T.P(cfg, 'universe.json')))) and 'BBBUSDT' in T.universe_line(cfg, uni)
    # rerun with the bug fixed: only the failed coin is rebuilt, and EVERY assembled shard is dropped (ranks changed)
    monkeypatch.setattr(F, 'coin_features', real)
    res2 = T.stage_B(cfg)
    assert res2['coins_built'] == 1 and res2['failed'] == 0
    assert not [f for f in os.listdir(T.P(cfg, 'shards')) if f.endswith('.full.npz')]
    assert not os.path.exists(T.P(cfg, 'ranks.f32'))
    assert len(np.load(T.P(cfg, 'shards', 'BBBUSDT.npz'))['hidx']) > 100


def test_a_systematic_failure_is_not_swallowed_and_btc_failure_is_fatal(job, monkeypatch):
    cfg, state = job
    extra = [f'X{i:02d}' for i in range(12)]
    for i, b in enumerate(extra):
        state['data'][b + 'USDT'] = _synth(1500, 200 + i)
    cfg = dict(cfg, coins=cfg['coins'] + extra)
    T.stage_A(cfg)
    real = F.coin_features
    broken = {b + 'USDT' for b in extra}
    first_close = {s: float(np.load(T.P(cfg, 'raw', s + '.npy'))[0, 4]) for s in broken}

    def bad(g, btc, **k):
        if float(g['close'].iloc[0]) in first_close.values():
            raise RuntimeError('systematic')
        return real(g, btc, **k)
    monkeypatch.setattr(F, 'coin_features', bad)
    with pytest.raises(RuntimeError, match=r'12 coins failed \(> 10\)'):
        T.stage_B(cfg)                                     # 12 > max(10, 2%): a bug, not a bad coin
    monkeypatch.setattr(F, 'coin_features', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('btc broke')))
    cfg2 = dict(cfg, workdir=cfg['workdir'] + '_b')
    os.makedirs(cfg2['workdir'])
    T.stage_A(cfg2)
    with pytest.raises(RuntimeError, match='btc broke'):
        T.stage_B(cfg2)                                    # BTC is every coin's reference: never skipped


def test_a_changed_universe_invalidates_shards_ranks_and_models_but_keeps_raw(job, monkeypatch):
    cfg, state = job
    _run(cfg, 'ABCD')
    raw_before = sorted(os.listdir(T.P(cfg, 'raw')))
    monkeypatch.setattr(fd, 'fetch_underlying_types', lambda: {'EEEUSDT': 'EQUITY'})      # EEE is now classified non-crypto
    T.stage_A(cfg)
    uni = json.load(open(T.P(cfg, 'universe.json')))
    assert 'EEEUSDT' not in uni['coins'] and uni['excluded'] == {'EEEUSDT': 'underlyingType EQUITY'}
    assert not os.path.exists(T.P(cfg, 'shards')) and not os.path.exists(T.P(cfg, 'panel.f64')) and not os.path.exists(T.P(cfg, 'ranks.f32'))
    assert sorted(os.listdir(T.P(cfg, 'raw'))) == raw_before
    out = _run(cfg, 'BCD')
    assert out['B']['coins_built'] == 5
    # identical to a fresh build of the 5-coin universe (no stale column index / rank / assembled shard survived)
    cfg_f = dict(cfg, workdir=cfg['workdir'] + '_fresh')
    os.makedirs(cfg_f['workdir'])
    _run(cfg_f, 'ABCD')
    for s in uni['coins']:
        a, b = np.load(T.P(cfg, 'shards', s + '.full.npz')), np.load(T.P(cfg_f, 'shards', s + '.full.npz'))
        assert np.array_equal(a['X'], b['X'], equal_nan=True) and np.array_equal(a['hidx'], b['hidx']), s


def test_build_without_a_recorded_hash_made_by_older_code_is_discarded(job):
    cfg, _ = job
    _run(cfg, 'AB')
    os.remove(T.P(cfg, T.BUILD_HASH))                      # what the Railway state looks like: shards, no hash
    T.stage_A(cfg)
    assert not os.path.exists(T.P(cfg, 'shards'))


def test_unchanged_universe_keeps_everything_on_rerun(job):
    cfg, _ = job
    _run(cfg, 'ABCD')
    T.stage_A(cfg)
    assert os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.done')) and os.path.exists(T.P(cfg, 'shards', 'AAAUSDT.full.npz'))


def test_parent_prints_exit_code_last_unit_and_the_childs_traceback(job, capfd):
    cfg, _ = job
    _run(cfg, 'A')
    cfg = dict(cfg, max_rss_mb=1)                          # the guard trips after the first coin -> exit 3 with a known last unit
    assert T.run_all(cfg, 'B', 'B') == T.EXIT_MEMORY
    out = capfd.readouterr().out
    assert 'stage B FAILED: exit code 3' in out and 'last unit being processed: AAAUSDT' in out and 'memory guard' in out
    # a real exception inside the child: unreadable BTC raw
    cfg = dict(cfg, max_rss_mb=0)
    with open(T.P(cfg, 'raw', 'BTCUSDT.npy'), 'wb') as f:
        f.write(b'garbage')
    assert T.run_all(cfg, 'B', 'B') == 1
    out = capfd.readouterr().out
    assert 'stage B FAILED: exit code 1' in out and 'Traceback (most recent call last)' in out and 'stage B EXCEPTION' in out
    assert 'stderr tail' in out and 'last unit being processed' in out


def test_stage_subprocess_silences_runtime_warnings_without_changing_values():
    import warnings
    a = _synth(400, 3)
    a[200:230, 5:7] = 0.0                                   # zero volume stretch -> 0/0 and x/0 in the volume ratios
    btc = F.btc_frame(T.to_frame(_synth(400, 4))[['time', 'close']])
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        ref = F.coin_features(T.to_frame(a), btc, with_labels=True)
    with warnings.catch_warnings():
        warnings.simplefilter('always')
        with warnings.catch_warnings(record=True) as before:
            F.coin_features(T.to_frame(a), btc, with_labels=True)
        assert any(issubclass(w.category, RuntimeWarning) for w in before)               # the noise exists...
        warnings.filterwarnings('ignore', category=RuntimeWarning)                        # ...what run_stage installs
        with warnings.catch_warnings(record=True) as after:
            warnings.simplefilter('always')
            warnings.filterwarnings('ignore', category=RuntimeWarning)
            got = F.coin_features(T.to_frame(a), btc, with_labels=True)
        assert not [w for w in after if issubclass(w.category, RuntimeWarning)]
    assert ref.equals(got) or np.array_equal(ref.to_numpy(float), got.to_numpy(float), equal_nan=True)
    assert 'filterwarnings' in open(T.__file__, encoding='utf-8').read().split('def run_stage')[1].split('def _tail')[0]


def test_unfinished_full_run_reuses_its_data_window_so_finished_units_survive(job):
    cfg, _ = job
    T.run_all(dict(cfg, max_rss_mb=0), 'A', 'A')
    later = T.make_cfg('full', workdir=cfg['workdir'], years=cfg['years'], coins=cfg['coins'], use_rest=False, end_ms=cfg['end_ms'] + 5 * HOUR)
    later['coins'] = cfg['coins']
    later['mode'] = cfg['mode']
    pinned = T.pin_resume_window(dict(later))
    assert pinned['end_ms'] == cfg['end_ms'] and pinned['grid_start_ms'] == cfg['grid_start_ms']
    json.dump(dict(stage='F', ok=True), open(T.P(cfg, 'stage_F.json'), 'w'))            # a FINISHED run is followed by a fresh window
    assert T.pin_resume_window(dict(later))['end_ms'] == later['end_ms']


def test_reuse_window_env_pins_the_window_of_a_finished_run_for_a_stage_f_rerun(job, monkeypatch):
    cfg, _ = job
    T.run_all(dict(cfg, max_rss_mb=0), 'A', 'A')
    later = T.make_cfg('full', workdir=cfg['workdir'], years=cfg['years'], coins=cfg['coins'], use_rest=False, end_ms=cfg['end_ms'] + 5 * HOUR)
    later['coins'], later['mode'] = cfg['coins'], cfg['mode']
    json.dump(dict(stage='F', ok=True), open(T.P(cfg, 'stage_F.json'), 'w'))
    monkeypatch.setenv('REUSE_WINDOW', 'true')
    assert T.pin_resume_window(dict(later))['end_ms'] == cfg['end_ms']                  # same data -> the control can reproduce T1.1d
    monkeypatch.setenv('REUSE_WINDOW', 'false')
    assert T.pin_resume_window(dict(later))['end_ms'] == later['end_ms']                # default unchanged


def test_stages_c_and_d_refuse_a_partial_stage_b_and_a_rebuild_drops_old_models(job):
    cfg, _ = job
    _run(cfg, 'ABCDE')
    assert os.path.isdir(T.P(cfg, 'models_fut'))
    os.remove(T.P(cfg, 'shards', 'AAAUSDT.done'))
    for st in (T.stage_C, T.stage_D):
        with pytest.raises(RuntimeError, match='stage B is incomplete'):
            st(cfg)
    T.stage_B(cfg)
    assert not os.path.exists(T.P(cfg, 'models_fut'))          # a model trained on the old ranks must not survive a rebuild
