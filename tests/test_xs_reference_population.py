"""MODEL-CONSISTENCY FIX (Section D finding): the model is trained with xs_* computed over the
64 TRAIN_SYMBOLS peer group, but live they were computed over whatever's in the scanned universe
that cycle (76 coins, 49 overlap) - a real, measured train/serve skew. features.
cross_sectional_vs_reference() fixes this: every coin's xs_* is now ranked against the fixed
TRAIN_SYMBOLS reference population, not the scanned universe.
"""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import features as F


def _frame(times, **cols):
    return pd.DataFrame({'time': times, **cols})


def _one_hour_frames(t, values):
    out = {}
    for sym, v in values.items():
        row = {c: v.get(c, 0.0) for c in F.XS_BASE_COLS}
        out[sym] = _frame([t], **row)
    return out


def test_reference_population_member_matches_plain_cross_sectional_exactly():
    """For a symbol that IS part of the reference population (a training coin), xs_rank_* must be
    computed exactly as train.py's own cross_sectional() call - no re-insertion, same numbers."""
    rng = np.random.default_rng(1)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(40)]
    syms = [f'TRAIN{i}USDT' for i in range(8)]
    frames = {s: _frame(hours, **{c: rng.standard_normal(len(hours)) for c in F.XS_BASE_COLS}) for s in syms}

    truth = F.cross_sectional(frames)  # train.py's exact call, over the reference population itself
    live = F.cross_sectional_vs_reference(ref_frames=frames, query_frames=frames)

    for s in syms:
        for col in F.XS_FEATURES:
            np.testing.assert_allclose(live[s][col].to_numpy(), truth[s][col].to_numpy(),
                                       atol=1e-9, equal_nan=True,
                                       err_msg=f'{s}.{col} must match train.py exactly for a reference coin')


def test_non_reference_coin_uses_insertion_percentile_with_same_tie_convention():
    """A coin NOT in the reference population gets the percentile its value would receive if
    inserted into the reference set, same average-tie-rank convention pandas.rank(pct=True) uses."""
    t = datetime(2026, 1, 1)
    ref = _one_hour_frames(t, {'A': {'ret24': 1.0}, 'B': {'ret24': 2.0}, 'C': {'ret24': 3.0}})
    query = _one_hour_frames(t, {'Q': {'ret24': 2.5}})  # strictly between B and C, no tie

    out = F.cross_sectional_vs_reference(ref_frames=ref, query_frames=query)
    # inserted among {1,2,3}: lt=2 (1,2 < 2.5), eq=0, n=3 -> (2 + 0 + 1) / 4 = 0.75
    assert abs(out['Q']['xs_rank_ret24'].iloc[0] - 0.75) < 1e-9


def test_non_reference_coin_tied_with_a_reference_value_uses_average_tie_rank():
    t = datetime(2026, 1, 1)
    ref = _one_hour_frames(t, {'A': {'ret24': 1.0}, 'B': {'ret24': 2.0}, 'C': {'ret24': 3.0}})
    query = _one_hour_frames(t, {'Q': {'ret24': 2.0}})  # ties with B

    out = F.cross_sectional_vs_reference(ref_frames=ref, query_frames=query)
    # lt=1 (just 1.0), eq=1 (B==2.0), n=3 -> (1 + 0.5*1 + 1) / 4 = 0.625
    assert abs(out['Q']['xs_rank_ret24'].iloc[0] - 0.625) < 1e-9


def test_breadth_and_market_return_come_from_reference_population_only():
    """xs_breadth_ema200/xs_mkt_ret24 must be computed from the reference population alone, and
    be identical for every query coin at that hour - whether or not that coin is itself in the
    reference population."""
    t = datetime(2026, 1, 1)
    ref = _one_hour_frames(t, {'A': {'d_ema200': 1.0, 'ret24': 10.0},
                              'B': {'d_ema200': -1.0, 'ret24': 20.0},
                              'C': {'d_ema200': 1.0, 'ret24': 30.0}})
    # a query coin way outside the reference population's values - must not shift breadth/mkt_ret24
    query = dict(ref, Q=_frame([t], **{c: 0.0 for c in F.XS_BASE_COLS}))
    out = F.cross_sectional_vs_reference(ref_frames=ref, query_frames=query)

    for sym in ('A', 'B', 'C', 'Q'):
        assert abs(out[sym]['xs_breadth_ema200'].iloc[0] - 2 / 3) < 1e-9
        assert abs(out[sym]['xs_mkt_ret24'].iloc[0] - 20.0) < 1e-9


def test_non_reference_coin_with_no_valid_reference_values_that_hour_is_nan():
    t = datetime(2026, 1, 1)
    ref = {'A': _frame([t], **{c: np.nan for c in F.XS_BASE_COLS})}
    query = _one_hour_frames(t, {'Q': {'ret24': 1.0}})
    out = F.cross_sectional_vs_reference(ref_frames=ref, query_frames=query)
    assert np.isnan(out['Q']['xs_rank_ret24'].iloc[0])


def test_output_is_aligned_1to1_with_query_input_order_and_length():
    rng = np.random.default_rng(3)
    hours = [datetime(2026, 1, 1) + timedelta(hours=i) for i in range(10)]
    ref = {s: _frame(hours, **{c: rng.standard_normal(10) for c in F.XS_BASE_COLS}) for s in ('R1', 'R2', 'R3')}
    query = {s: _frame(hours, **{c: rng.standard_normal(10) for c in F.XS_BASE_COLS}) for s in ('Q1', 'Q2')}
    out = F.cross_sectional_vs_reference(ref_frames=ref, query_frames=query)
    for s in ('Q1', 'Q2'):
        assert list(out[s]['time']) == list(query[s]['time'])
        assert len(out[s]) == 10
