"""No look-ahead in features.coin_features() (the most important check): for several coins and
random bars t, features computed on data up to t must equal features computed on data up to
t+50, at row t, within tolerance. Uses real Binance data (read-only, no Telegram)."""
import numpy as np
import pandas as pd
import pytest

import features as F

pytestmark = pytest.mark.live

SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT']
TEST_POINTS = [700, 850, 1000, 1100]  # bar indices, well past the 300-bar warm-up blanking


def _compare_row(df_short, df_long, btc_short, btc_long, t):
    x_short = F.coin_features(df_short, btc_short, with_labels=False)
    x_long = F.coin_features(df_long, btc_long, with_labels=False)
    target_time = df_short.time.iloc[t]
    # look up by timestamp on both sides - never assume positional order survives
    # coin_features()'s internal sort_values/merge_asof/merge calls
    row_s = x_short.loc[x_short.time == target_time].iloc[0]
    row_t = x_long.loc[x_long.time == target_time].iloc[0]
    num_cols = [c for c in x_short.columns if c not in ('time', 'close_t')]
    for c in num_cols:
        a, b = row_s[c], row_t[c]
        if pd.isna(a) and pd.isna(b):
            continue
        assert not pd.isna(a) and not pd.isna(b), f'{c} NaN mismatch at t={t}: short={a} long={b}'
        assert abs(a - b) < 1e-9, f'{c} differs at t={t}: short={a} long={b} (look-ahead!)'


@pytest.mark.parametrize('symbol', SYMBOLS)
def test_no_lookahead_vs_longer_future_window(real_klines, real_btc_frame, symbol):
    df_full = real_klines[symbol]
    assert len(df_full) > 1200, f'{symbol}: not enough history fetched for this test'
    btc_full = real_btc_frame
    for t in TEST_POINTS:
        df_short = df_full.iloc[:t + 1].reset_index(drop=True)
        df_long = df_full.iloc[:t + 51].reset_index(drop=True)
        btc_short = btc_full[btc_full.time <= df_short.time.iloc[-1]].reset_index(drop=True)
        btc_long = btc_full[btc_full.time <= df_long.time.iloc[-1]].reset_index(drop=True)
        _compare_row(df_short, df_long, btc_short, btc_long, t)


def test_no_lookahead_btc_context_features(real_klines):
    """btc_frame() itself (btc_ret24/btc_ret168/btc_d_ema200) must not look ahead either."""
    btc_df = real_klines['BTCUSDT']
    assert len(btc_df) > 1200
    for t in TEST_POINTS:
        target_time = btc_df.time.iloc[t]
        short = F.btc_frame(btc_df.iloc[:t + 1].reset_index(drop=True))
        long_ = F.btc_frame(btc_df.iloc[:t + 51].reset_index(drop=True))
        row_s = short.loc[short.time == target_time].iloc[0]
        row_l = long_.loc[long_.time == target_time].iloc[0]
        for c in ('btc_ret24', 'btc_ret168', 'btc_d_ema200'):
            a, b = row_s[c], row_l[c]
            if pd.isna(a) and pd.isna(b):
                continue
            assert abs(a - b) < 1e-9, f'{c} differs at t={t}: short={a} long={b}'


def test_no_lookahead_4h_12h_context(real_klines, real_btc_frame):
    """The resampled 4h/12h context columns specifically (tf_context) must not change when
    future 1h bars are appended."""
    df_full = real_klines['ETHUSDT']
    assert len(df_full) > 1200
    ctx_cols = [c for c in F.coin_features(df_full.iloc[:1001], real_btc_frame, with_labels=False).columns
                if c.startswith('h4_') or c.startswith('h12_')]
    for t in TEST_POINTS:
        df_short = df_full.iloc[:t + 1].reset_index(drop=True)
        df_long = df_full.iloc[:t + 51].reset_index(drop=True)
        btc_short = real_btc_frame[real_btc_frame.time <= df_short.time.iloc[-1]].reset_index(drop=True)
        btc_long = real_btc_frame[real_btc_frame.time <= df_long.time.iloc[-1]].reset_index(drop=True)
        x_short = F.coin_features(df_short, btc_short, with_labels=False)
        x_long = F.coin_features(df_long, btc_long, with_labels=False)
        target_time = df_short.time.iloc[t]
        row_s = x_short.loc[x_short.time == target_time].iloc[0]
        row_l = x_long.loc[x_long.time == target_time].iloc[0]
        for c in ctx_cols:
            a, b = row_s[c], row_l[c]
            if pd.isna(a) and pd.isna(b):
                continue
            assert abs(a - b) < 1e-9, f'{c} differs at t={t}: short={a} long={b}'
