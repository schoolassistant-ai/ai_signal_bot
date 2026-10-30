"""PART 2: cross-sectional ("coin vs market") features. The percentile rank of a feature among
coins at a given hour must only depend on that hour's cross-section (pandas .rank(pct=True),
ties='average', NaN ignored) - never on history - so the SAME features.cross_sectional() call
used by train.py (many hours x many coins) and bot.py (one hour x the coins scanned that cycle)
is guaranteed to produce identical numbers for a given hour. The parity test below is the one
that matters most: it proves the live single-hour call reproduces exactly what a full-history
call would have produced for that hour."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import features as F


def _frame(times, **cols):
    return pd.DataFrame({'time': times, **cols})


def _one_hour_frames(t, values):
    """values: {symbol: {col: val}}. One-row-per-symbol frames for a single hour, with every
    XS_BASE_COLS present (defaulting missing ones to 0.0 unless explicitly NaN)."""
    out = {}
    for sym, v in values.items():
        row = {c: v.get(c, 0.0) for c in F.XS_BASE_COLS}
        out[sym] = _frame([t], **row)
    return out


def test_rank_with_distinct_values_no_ties():
    t = datetime(2026, 1, 1)
    frames = _one_hour_frames(t, {'A': {'ret24': 1.0}, 'B': {'ret24': 2.0}, 'C': {'ret24': 3.0}})
    out = F.cross_sectional(frames)
    assert abs(out['A']['xs_rank_ret24'].iloc[0] - 1 / 3) < 1e-9
    assert abs(out['B']['xs_rank_ret24'].iloc[0] - 2 / 3) < 1e-9
    assert abs(out['C']['xs_rank_ret24'].iloc[0] - 3 / 3) < 1e-9


def test_rank_ignores_nan_peers():
    t = datetime(2026, 1, 1)
    frames = _one_hour_frames(t, {'A': {'ret24': 1.0}, 'B': {'ret24': 2.0}, 'C': {'ret24': np.nan}})
    out = F.cross_sectional(frames)
    # C had NaN -> its own rank is NaN, and it's excluded from A/B's ranking population (n=2)
    assert pd.isna(out['C']['xs_rank_ret24'].iloc[0])
    assert abs(out['A']['xs_rank_ret24'].iloc[0] - 1 / 2) < 1e-9
    assert abs(out['B']['xs_rank_ret24'].iloc[0] - 2 / 2) < 1e-9


def test_breadth_ema200_is_share_of_valid_coins_above_zero():
    t = datetime(2026, 1, 1)
    frames = _one_hour_frames(t, {'A': {'d_ema200': 1.0}, 'B': {'d_ema200': -1.0}, 'C': {'d_ema200': np.nan}})
    out = F.cross_sectional(frames)
    # 1 of 2 valid coins (A) is above zero; C (NaN) doesn't count toward the denominator
    for sym in ('A', 'B'):
        assert abs(out[sym]['xs_breadth_ema200'].iloc[0] - 0.5) < 1e-9


def test_mkt_ret24_is_median_across_coins():
    t = datetime(2026, 1, 1)
    frames = _one_hour_frames(t, {'A': {'ret24': 1.0}, 'B': {'ret24': 5.0}, 'C': {'ret24': 9.0}})
    out = F.cross_sectional(frames)
    for sym in ('A', 'B', 'C'):
        assert abs(out[sym]['xs_mkt_ret24'].iloc[0] - 5.0) < 1e-9


def test_parity_live_single_hour_matches_full_history_slice():
    """The important one: build a multi-hour, multi-coin history (like train.py would), compute
    cross_sectional over all of it, then separately compute cross_sectional with ONLY that one
    hour's row per coin (like bot.py's live cycle would) - the two must match exactly for coins
    present in both."""
    rng = np.random.default_rng(3)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(50)]
    symbols = ['A', 'B', 'C', 'D', 'E']
    full = {}
    for sym in symbols:
        cols = {c: rng.standard_normal(len(hours)) for c in F.XS_BASE_COLS}
        full[sym] = _frame(hours, **cols)
    target_hour = hours[30]

    full_out = F.cross_sectional(full)

    live_frames = {sym: df[df.time == target_hour].reset_index(drop=True) for sym, df in full.items()}
    live_out = F.cross_sectional(live_frames)

    for sym in symbols:
        full_row = full_out[sym][full_out[sym].time == target_hour].iloc[0]
        live_row = live_out[sym].iloc[0]
        for col in F.XS_FEATURES:
            a, b = full_row[col], live_row[col]
            if pd.isna(a) and pd.isna(b):
                continue
            assert abs(a - b) < 1e-12, f'{sym}.{col}: full={a} live={b}'


def test_no_lookahead_appending_future_hours_does_not_change_past_rows():
    """The rank/breadth/median at hour t must only depend on the cross-section AT hour t - never
    on hours after it. Compute cross_sectional over a short history, then again over the same
    history with 20 more (random) future hours appended, and confirm every earlier hour's xs_*
    values are unchanged."""
    rng = np.random.default_rng(11)
    hours_short = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(30)]
    hours_long = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(50)]
    symbols = ['A', 'B', 'C', 'D']

    short = {}
    long_ = {}
    for sym in symbols:
        base_cols = {c: rng.standard_normal(30) for c in F.XS_BASE_COLS}
        extra_cols = {c: rng.standard_normal(20) for c in F.XS_BASE_COLS}
        short[sym] = _frame(hours_short, **base_cols)
        long_[sym] = _frame(hours_long, **{c: np.r_[base_cols[c], extra_cols[c]] for c in F.XS_BASE_COLS})

    out_short = F.cross_sectional(short)
    out_long = F.cross_sectional(long_)

    for sym in symbols:
        for t in hours_short:
            row_s = out_short[sym][out_short[sym].time == t].iloc[0]
            row_l = out_long[sym][out_long[sym].time == t].iloc[0]
            for col in F.XS_FEATURES:
                a, b = row_s[col], row_l[col]
                if pd.isna(a) and pd.isna(b):
                    continue
                assert abs(a - b) < 1e-12, f'{sym}.{col} at {t}: short={a} long={b} (look-ahead!)'


def test_cross_sectional_handles_warm_up_rows_with_nan_time():
    """Regression: coin_features() blanks its first N warm-up rows entirely to NaN, including
    'time' - so several coins' real frames have many duplicate-NaN-labeled rows. This must not
    raise (pandas refuses to set_index on an axis with duplicate labels), and those warm-up rows
    must come back as NaN rather than being silently dropped or misaligned."""
    rng = np.random.default_rng(9)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(10)]
    times_a = [pd.NaT] * 3 + hours[3:]   # coin A has a 3-row NaN warm-up, like real coin_features()
    times_b = [pd.NaT] * 5 + hours[5:]   # coin B's warm-up is longer
    frames = {
        'A': _frame(times_a, **{c: rng.standard_normal(10) for c in F.XS_BASE_COLS}),
        'B': _frame(times_b, **{c: rng.standard_normal(10) for c in F.XS_BASE_COLS}),
    }

    out = F.cross_sectional(frames)  # must not raise

    for sym, t_list in (('A', times_a), ('B', times_b)):
        assert len(out[sym]) == 10
        for i, t in enumerate(t_list):
            if pd.isna(t):
                row = out[sym].iloc[i]
                assert pd.isna(row['xs_rank_ret24']) and pd.isna(row['xs_mkt_ret24'])


def test_cross_sectional_output_columns_are_float_dtype_not_object():
    """Regression: masking a boolean frame with .where() before casting to float upcasts to
    'object' dtype even though every value is numeric - LightGBM's pandas dtype check rejects
    'object' columns outright. All xs_* outputs must be float64."""
    rng = np.random.default_rng(4)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(10)]
    frames = {s: _frame(hours, **{c: rng.standard_normal(10) for c in F.XS_BASE_COLS})
              for s in ('A', 'B', 'C')}
    out = F.cross_sectional(frames)
    for sym, df in out.items():
        for col in F.XS_FEATURES:
            assert df[col].dtype == np.float64, f'{sym}.{col} has dtype {df[col].dtype}, expected float64'


def test_cross_sectional_output_is_aligned_1to1_with_input_order():
    rng = np.random.default_rng(1)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(10)]
    frames = {s: _frame(hours, **{c: rng.standard_normal(len(hours)) for c in F.XS_BASE_COLS})
              for s in ('A', 'B')}
    out = F.cross_sectional(frames)
    for s in ('A', 'B'):
        assert list(out[s]['time']) == hours
        assert len(out[s]) == len(hours)
