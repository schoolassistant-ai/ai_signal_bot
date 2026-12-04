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
    c = np.vstack([a[a[:, 0] < t - 10 * H], bars(t + 5 * H, 20)])                    # the pair stopped 10 h before t; bars that open after t must not make it look alive
    assert PU.rank_stats(c, t) is None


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
    assert not m['BTCUSDT'][:10 * 24].any() and m['BTCUSDT'][10 * 24:-1].all() and not m['BTCUSDT'][-1]                  # no population before the first quarter start in the schedule
    assert m['AAAUSDT'][10 * 24] and m['AAAUSDT'][50 * 24 - 1] and not m['AAAUSDT'][50 * 24]      # out at the next quarter
    assert m['BBBUSDT'][50 * 24] and m['BBBUSDT'][-2] and not m['BBBUSDT'][-1] and not m['BBBUSDT'][49 * 24]
    dead = {'AAAUSDT': g0 + 30 * D}
    m2 = PU.member_masks(sched, dict(last, **dead), g0, n)
    assert m2['AAAUSDT'][30 * 24 - 1] and not m2['AAAUSDT'][30 * 24]                 # a coin that dies inside its quarter stays in until the bar BEFORE its last real bar (the last one is not an executable entry)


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


def test_a_lagging_archive_does_not_kill_a_live_pair_and_the_schedule_ignores_the_future(tmp_path):
    a = bars(T0, 500)
    p, last, padded = PU.pad_dead(a, T0 + 500 * H + 20 * H)                        # 20 h late: still alive
    assert not padded and len(p) == 500
    p, last, padded = PU.pad_dead(a, T0 + 500 * H + 60 * H)                        # 60 h: ended
    assert padded
    q = T0 + 200 * D
    s1 = {'BTCUSDT': bars(q - 150 * D, 150 * 24 + 5, qv=1.0), 'AAAUSDT': bars(q - 150 * D, 150 * 24 + 5, qv=50.0)}
    s2 = {k: v.copy() for k, v in s1.items()}
    for v in s2.values():
        v[v[:, 0] >= q, 6] = 1e15
    assert PU.membership_schedule(s1, [q], n=2) == PU.membership_schedule(s2, [q], n=2)
    assert PU.quarter_starts(T0, T0) == [] or PU.quarter_starts(T0, T0)[-1] < T0 + 1


def test_padding_does_not_change_the_features_of_the_real_rows(world):  # noqa: F811
    import features as F
    raw = world['raw']
    s = list(raw)[1]
    a = raw[s][:3000]
    padded, last, _ = PU.pad_dead(a, a[-1, 0] + 100 * H)
    btc = F.btc_frame(M.to_frame(raw[list(raw)[0]]))
    f0 = F.coin_features(M.to_frame(a), btc, with_labels=False)
    f1 = F.coin_features(M.to_frame(padded), btc, with_labels=False)
    cols = [c for c in f0.columns if c != 'time']
    x0, x1 = f0[cols].to_numpy(float), f1[cols].to_numpy(float)[:len(f0)]
    assert np.array_equal(x0, x1, equal_nan=True)


# ---------------------------------------------------------------- Gate 0: forced closes, S-5 / S-30, cut-off row
def test_gate0_block_sensitivities_and_forced_share():
    R = np.array([1.0, -1.0, 0.5, -0.5, 2.0, -0.2])
    forced = np.array([False, False, False, True, False, True])
    expo = np.array([0, 0, 0, 10.0, 0, 10.0])                       # 100 % move = 10 R (SL at 10 % of the price)
    h = np.arange(6) * 24                                           # one trade per day
    g = PU.gate0_block(R, forced, expo, h, 1704067200000)           # 2024-01-01
    assert g['base']['mean_R'] == round(R.mean(), 4) and g['base']['forced']['n'] == 2
    assert abs(g['S-5']['mean_R'] - (R.sum() - 0.05 * 20) / 6) < 1e-3          # 5 % of 10 R = 0.5 R on each forced trade
    assert abs(g['S-30']['mean_R'] - (R.sum() - 0.30 * 20) / 6) < 1e-3
    assert g['base']['forced']['share_of_losses_pct'] == round(100 * 0.7 / 1.7, 2)
    assert g['S-30']['forced']['share_of_losses_pct'] > g['S-5']['forced']['share_of_losses_pct'] > g['base']['forced']['share_of_losses_pct']


def test_arm_stats_day_block_se_is_larger_when_a_day_clusters():
    R = np.array([1.0, 1.0, -1.0, -1.0])
    iid = PU.arm_stats(R, np.array([1, 2, 3, 4]), np.array(['2024H1'] * 4))
    clu = PU.arm_stats(R, np.array([1, 1, 2, 2]), np.array(['2024H1'] * 4))
    assert iid['mean_R'] == 0.0 and clu['se_day'] > iid['se_day'] and clu['halves_pos'] == 0 and clu['lb95'] < 0


def test_cutoff_row():
    sv = dict(mean_R=0.14)
    ok = dict(mean_R=0.12, lb95=0.05, halves_pos=4)
    assert PU.cutoff_row(ok, sv)['row'] == 'EDGE HOLDS'
    assert PU.cutoff_row(dict(ok, mean_R=0.08), sv)['row'] == 'EDGE SHRINKS A LOT'
    assert PU.cutoff_row(dict(ok, lb95=-0.01), sv)['row'] == 'EDGE SHRINKS A LOT'
    assert PU.cutoff_row(dict(ok, mean_R=0.105), sv)['row'] == 'PARTLY SURVIVORSHIP'
    assert PU.cutoff_row(dict(ok, halves_pos=3), sv)['row'] == 'PARTLY SURVIVORSHIP'
    assert PU.cutoff_row(dict(ok, halves_pos=2), sv)['row'] == 'EDGE SHRINKS A LOT'


def test_simulate_reports_the_fraction_closed_by_the_time_exit():
    import exit_research as XR
    n = 80
    o = h = l = c = np.full(n, 100.0)                               # flat: no TP, no stop -> the whole position is closed by the 48 h time exit
    r = XR.simulate(o, h, l, c, 5, 1.0, 1, XR.PLANS['CURRENT'])
    assert r['hold'] == 48 and r['tfrac'] == 1.0
    h2 = np.full(n, 100.0); h2[10] = 104.0                          # CURRENT leg 1 (0.5 at 2R = 4 ATR) hits, leg 2 stays
    r2 = XR.simulate(o, h2, l, c, 5, 1.0, 1, XR.PLANS['CURRENT'])
    assert r2['tfrac'] == 0.5


def test_compare_logs_refuses_unequal_half_year_counts():
    import json
    def log(hn):
        a = dict(n=1, mean_R=0.1, se_day=0.1, lb95=0.1, by_half={}, halves_pos=4, halves_n=hn, forced=dict(n=0, mean_R=None, share_of_losses_pct=0.0, entry_in_padding=0))
        return 'GATE0_JSON ' + json.dumps({'arm': 'x', 'g0': {'base': a, 'S-5': a, 'S-30': a}})
    assert 'EDGE HOLDS' in PU.compare_logs(log(5), log(5))
    with pytest.raises(ValueError):
        PU.compare_logs(log(5), log(6))


def test_stop_slip_zero_override_gives_the_frozen_r():
    import exit_research as XR
    n = 80
    o = np.full(n, 100.0); hi = np.full(n, 100.0); lo = np.full(n, 100.0); cl = np.full(n, 100.0)
    lo[10] = 90.0                                                   # a stop-out at bar 10
    XR.STOP_SLIP_R = 0.03
    try:
        a = XR.simulate(o, hi, lo, cl, 5, 1.0, 1, XR.PLANS['CURRENT'])['R']
        b = XR.simulate(o, hi, lo, cl, 5, 1.0, 1, XR.PLANS['CURRENT'], stop_slip=0.0)['R']
    finally:
        XR.STOP_SLIP_R = 0.0
    assert abs((b - a) - 0.03) < 1e-9


def test_tail_possible_early_in_the_month():
    end = 1796169600000                                             # 2026-12-02: the 2026-11 monthly file is not published yet
    assert PU.tail_possible('2026-10', end) and PU.tail_possible('2026-11', end)
    assert not PU.tail_possible('2026-09', end)


def test_loader_reads_the_daily_tail_after_the_last_monthly_file(tmp_path, monkeypatch):
    import futures_data as FD
    H = 3600 * 1000
    oct1, nov1, end = 1790812800000, 1793491200000, 1796169600000   # 2026-10-01, 2026-11-01, 2026-12-02
    asked = []

    def fake(url):
        asked.append(url)
        if url.endswith('-2026-10.zip'):
            t0 = oct1
            n = (nov1 - oct1) // H
        else:
            day = url.rsplit('-1h-', 1)[1][:-4]
            import calendar, time as _t
            t0 = calendar.timegm(_t.strptime(day, '%Y-%m-%d')) * 1000
            n = 24
        a = np.zeros((n, 7)); a[:, 0] = t0 + np.arange(n) * H; a[:, 1:5] = 1.0
        return a
    monkeypatch.setattr(FD, 'fetch_archive_file', fake)
    a = PU.load_bars_archive('BTCUSDT', str(tmp_path), oct1, end, ['2026-10'])
    assert any('daily' in u and '2026-11-01' in u for u in asked)
    assert int(a[-1, 0]) == end - H                                  # through 2026-12-01 23:00
