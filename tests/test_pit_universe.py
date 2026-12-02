"""pit_universe.py (Gate 0 PIT universe, report-only, default off): pure rules, no network, no lookahead, and the build_dataset hook."""
import numpy as np
import pytest

import monthly_job as M
import pit_universe as PU
from test_monthly_job import small_leaves, world  # noqa: F401  (fixtures of the main suite)

H, D = PU.HOUR_MS, PU.DAY_MS
T0 = 1_700_000_000_000 // H * H


def bars(start, n, qv=100.0, price=10.0):
    a = np.zeros((n, 7))
    a[:, 0] = start + np.arange(n) * H
    a[:, 1:5] = price
    a[:, 5] = qv / price
    a[:, 6] = qv
    return a


def test_exclusions_stable_wrapped_leveraged_and_real_coins_kept():
    bases = ['BTC', 'ETH', 'USDC', 'FDUSD', 'WBTC', 'PAXG', 'BTCUP', 'BTCDOWN', 'ETHBULL', 'SETUP', 'GROUP', 'XRP']
    ex = PU.excluded_bases(bases)
    assert set(ex) == {'USDC', 'FDUSD', 'WBTC', 'PAXG', 'BTCUP', 'BTCDOWN', 'ETHBULL'}          # SETUP / GROUP end in UP but SET / GRO are not listed bases: kept
    assert PU.base_of('PEPEUSDT') == 'PEPE' and PU.base_of('X') == 'X'


def test_rank_stats_uses_only_bars_before_t_and_applies_the_eligibility_rules():
    t = T0 + 200 * D
    a = bars(t - 150 * D, 150 * 24 + 50)                                         # listed 150 d before t, bars run past t
    s = PU.rank_stats(a, t)
    assert s == pytest.approx(2400.0)                                            # median daily sum of 24 x 100
    b = a.copy()
    b[b[:, 0] >= t, 6] = 1e12                                                    # the future changes: the score at t must not
    assert PU.rank_stats(b, t) == s
    assert PU.rank_stats(bars(t - 60 * D, 60 * 24), t) is None                  # listed < 90 days
    assert PU.rank_stats(bars(t - 150 * D, 150 * 24 - 10), t) is None            # last bar 10 h before t: not trading any more
    holey = a[a[:, 0] < t].copy()
    holey = holey[(np.arange(len(holey)) % 10) != 0]
    assert PU.rank_stats(np.vstack([holey, a[a[:, 0] >= t][:3]]), t) is None     # 10 % of the hours missing > 5 %
    assert PU.rank_stats(np.empty((0, 7)), t) is None


def test_population_ranking_ties_by_name_and_btc_must_be_in():
    assert PU.population_at({'B': 5.0, 'A': 5.0, 'C': 9.0, 'D': None}, 2) == ['C', 'A']
    t = T0 + 200 * D
    series = {'BTCUSDT': bars(t - 150 * D, 150 * 24 + 5, qv=1.0), 'AAAUSDT': bars(t - 150 * D, 150 * 24 + 5, qv=50.0)}
    with pytest.raises(ValueError):
        PU.membership_schedule(series, [t], n=1)                                 # the rule would select AAA only: loud failure, no silent substitution
    assert PU.membership_schedule(series, [t], n=2)[t] == ['AAAUSDT', 'BTCUSDT']


def test_quarter_starts_are_calendar_quarters_independent_of_the_end_date():
    import calendar
    lo = calendar.timegm((2024, 5, 17, 3, 0, 0)) * 1000
    hi = calendar.timegm((2025, 2, 2, 0, 0, 0)) * 1000
    qs = PU.quarter_starts(lo, hi)
    assert [__import__('time').strftime('%Y-%m-%d', __import__('time').gmtime(q / 1000)) for q in qs] == ['2024-04-01', '2024-07-01', '2024-10-01', '2025-01-01']


def test_member_masks_follow_the_quarter_populations_and_stop_at_the_last_real_bar():
    g0 = T0
    q1, q2 = g0 + 10 * D, g0 + 50 * D
    sched = {q1: ['BTCUSDT', 'AAAUSDT'], q2: ['BTCUSDT', 'BBBUSDT']}
    n = 100 * 24
    last = {'BTCUSDT': g0 + (n - 1) * H, 'AAAUSDT': g0 + 70 * D, 'BBBUSDT': g0 + (n - 1) * H}
    m = PU.member_masks(sched, last, g0, n)
    assert not m['BTCUSDT'][:10 * 24].any() and m['BTCUSDT'][10 * 24:].all()                  # no population before the first quarter start in the schedule
    assert m['AAAUSDT'][10 * 24] and m['AAAUSDT'][50 * 24 - 1] and not m['AAAUSDT'][50 * 24]      # out at the next quarter
    assert m['BBBUSDT'][50 * 24] and m['BBBUSDT'][-1] and not m['BBBUSDT'][49 * 24]
    dead = {'AAAUSDT': g0 + 30 * D}
    m2 = PU.member_masks(sched, dict(last, **dead), g0, n)
    assert m2['AAAUSDT'][30 * 24] and not m2['AAAUSDT'][30 * 24 + 1]                 # a coin that dies inside its quarter stays in until its last real bar only


def test_pad_dead_appends_flat_bars_only_for_a_pair_that_ended():
    a = bars(T0, 500)
    end = T0 + 1000 * H
    p, last, padded = PU.pad_dead(a, end)
    assert padded and last == a[-1, 0] and len(p) == 500 + PU.PAD_BARS
    assert (p[500:, 1:5] == a[-1, 4]).all() and (p[500:, 5:7] == 0).all() and (np.diff(p[:, 0]) == H).all()
    q, last2, padded2 = PU.pad_dead(a, T0 + 500 * H + H)
    assert not padded2 and len(q) == 500


def test_build_dataset_with_everything_a_member_is_identical_to_the_recipe_and_a_partial_mask_removes_rows(world):  # noqa: F811
    raw, feats, grid0 = world['raw'], world['feats'], world['grid0']
    n_h = int((max(a[-1, 0] for a in raw.values()) - grid0) // H) + 10
    ref, _, _ = M.build_dataset(raw, feats, grid0)
    allm = {s: np.ones(n_h, bool) for s in raw}
    got, _, _ = M.build_dataset(raw, feats, grid0, member=allm)
    for k in ('X', 'hidx', 'cid', 'RL', 'RS', 'tms', 'V'):
        assert np.array_equal(ref[k], got[k], equal_nan=True), k
    syms = list(raw)
    part = dict(allm)
    part[syms[1]] = np.zeros(n_h, bool)
    part[syms[2]] = np.arange(n_h) < n_h // 2
    d2, _, _ = M.build_dataset(raw, feats, grid0, member=part)
    j1, j2 = 1, 2
    assert (d2['cid'] == j1).sum() == 0 and 0 < (d2['cid'] == j2).sum() < (ref['cid'] == j2).sum()
    assert (d2['tms'][d2['cid'] == j2] < grid0 + (n_h // 2) * H).all()
    # the cross-sectional ranks of the other coins change only through the population, never through the future: rows of coin 0 keep their base features
    c0 = ref['cid'] == 0
    assert np.array_equal(ref['RL'][c0], d2['RL'][d2['cid'] == 0], equal_nan=True)


def test_the_pit_flag_is_off_by_default_and_refused_outside_a_report_only_run(tmp_path):
    assert M.make_cfg(env={}, workdir=str(tmp_path))['pit_universe'] is False
    cfg = M.make_cfg(env={'MONTHLY_PIT_UNIVERSE': 'true', 'MONTHLY_PUBLISH': 'true'}, workdir=str(tmp_path))
    assert cfg['pit_universe'] and not cfg['report_only']
    r = M.run_monthly(cfg, loader=lambda *a: None, notify=lambda t: None, log=lambda *a: None)
    assert r['status'] == 'failed' and 'REPORT_ONLY' in r['error']
