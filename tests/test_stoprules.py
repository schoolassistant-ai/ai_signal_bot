"""stoprules.py (report only): the candidate stop rules on a bootstrapped walk-forward book. Synthetic trades, no network."""
import numpy as np
import pytest

import monthly_job as M
import stoprules as SR


def _book(weeks=80, per_week=12, mean=0.10, sd=1.0, seed=3):
    rng = np.random.default_rng(seed)
    n = weeks * per_week
    exit_h = np.sort(rng.integers(0, weeks * 7 * 24, size=n))
    return exit_h, rng.normal(mean, sd, size=n)


def test_make_book_keeps_weeks_order_and_empty_weeks():
    eh = np.array([5, 30, 24 * 15, 24 * 15 + 1])            # days 0, 1, 15, 15 -> weeks 0, 0, 2, 2; week 1 is empty
    b = SR.make_book(eh, np.array([1.0, 2.0, 3.0, 4.0]))
    assert b['weeks'] == 3 and b['n'] == 4 and len(b['blocks'][1][0]) == 0
    assert list(b['blocks'][0][0]) == [1.0, 2.0] and list(b['blocks'][2][1]) == [1, 1]
    with pytest.raises(ValueError):
        SR.make_book([1], [float('nan')])


def test_draw_series_days_count_on_over_the_glued_weeks():
    b = SR.make_book(*_book(weeks=6))
    R, day = SR.draw_series(b, 10, np.random.default_rng(1))
    assert len(R) == len(day) and np.all(np.diff(day) >= 0) and day.max() <= 69


def test_mean_rule_points_and_episodes():
    R = np.array([0.0] * 5 + [-1.0] * 5 + [0.0] * 10)
    pts, st, ev = SR.rule_points('mean', R, np.arange(20), 5, -0.3)
    assert not ev and pts[0] == 4 and len(pts) == 16
    # windows of 5: the mean is below -0.3 while at least 2 of the 5 are -1 (looks 6..12)
    assert list(pts[st]) == list(range(6, 13))
    assert len(SR._episodes(st, 0)) == 1
    assert SR.rule_points('mean', R[:3], np.arange(3), 5, -0.3)[0].size == 0


def test_drawdown_rule_fires_on_the_peak_to_trough_and_restarts_the_peak():
    R = np.array([1.0] * 4 + [-10.0] * 6 + [1.0] * 2)       # risk 1 % per trade: +1 % four times, then -10 % a trade
    pts, st, ev = SR.rule_points('dd', R, np.arange(len(R)), 0.06, None, risk=0.01)
    assert ev and st.all() and list(pts) == [4, 5, 6, 7, 8, 9]       # every -10 % trade breaches -6 % from the (restarted) peak
    pts2, _s, _e = SR.rule_points('dd', R, np.arange(len(R)), 0.06, None, risk=0.01, lo=5)
    assert list(pts2) == [5, 6, 7, 8, 9]                              # the peak counts from `lo`
    assert SR.rule_points('dd', np.ones(10), np.arange(10), 0.06, None, risk=0.01)[0].size == 0


def test_lb_rule_is_false_for_a_strong_edge_and_true_for_a_losing_one():
    rng = np.random.default_rng(0)
    day = np.repeat(np.arange(200), 3)
    good = rng.normal(0.5, 0.5, size=600)
    bad = rng.normal(-0.5, 0.5, size=600)
    for R, want in ((good, False), (bad, True)):
        pts, st, ev = SR.rule_points('lb', R, day, 300, 0.0)
        assert not ev and len(pts) > 0 and bool(st[-1]) is want


def test_study_structure_and_monotone_sanity():
    eh, R = _book()
    res = SR.study(eh, R, draws=40, seed=11, block_sens=())
    fs = res['false_stops']
    assert set(fs) == {r[0] for r in SR.RULES}
    assert fs['c6@0.35']['p_any'] >= fs['c12@0.35']['p_any'] and all(0.0 <= v['p_any'] <= 1.0 for v in fs.values())
    d0, dm = res['detection']['0.0'], res['detection']['-0.25']
    assert dm['a2']['detected'] >= d0['a2']['detected'] and dm['c6@0.35']['detected'] >= d0['c6@0.35']['detected']
    assert dm['a1']['detected'] > 0.9                         # a mean of -0.25 R is far under -0.15 on 50 trades
    rb = res['rollback']
    assert [r['n'] for r in rb] == list(SR.ROLL_NS)
    assert rb[-1]['thr_fixed'] > rb[0]['thr_fixed'] and all(r['thr_any_look'] <= r['thr_fixed'] + 1e-12 for r in rb)
    assert rb[-1]['caught_fixed']['-0.1'] >= rb[-1]['caught_fixed']['0.0']
    txt = '\n'.join(SR.fmt(res))
    for s in ('STOP-RULE NUMBERS', '1) FALSE STOPS', '1b) COMBINATIONS', '2) DETECTION (shift)', '2b) DETECTION (cap', '3) ROLLBACK TABLE', '4) EMPIRICAL', 'a1 PERF_GUARD', 'd  lb95',
              'CLOSED-TRADE drawdown', 'first n with about 80 %'):
        assert s in txt


def test_a_lower_risk_gives_shallower_closed_trade_drawdowns_and_fewer_firings():
    R = np.array([1.0] * 3 + [-1.0] * 12 + [1.0] * 3)
    day = np.arange(len(R))
    n = {rk: len(SR.rule_points('dd', R, day, 0.03, rk)[0]) for rk in SR.RISKS}
    assert n[0.0025] <= n[0.003] <= n[0.0035]
    assert SR.rule_points('dd', R, day, 0.03, 0.0035)[0].size > 0 and SR.rule_points('dd', R, day, 0.03, 0.0025)[0].size == 0


def test_pause_intervals_merge_and_combination_never_pauses_less_than_a_member():
    eh, R = _book(weeks=70)
    book = SR.make_book(eh, R)
    fs, cmb, _m = SR.false_stops(book, draws=30, seed=2)
    members = dict(SR.COMBOS)
    for nm, mem in members.items():
        for m in mem:
            assert cmb[nm]['days_paused_per_year'] + 1e-9 >= fs[m]['days_paused_per_year']
            assert cmb[nm]['p_any'] + 1e-12 >= fs[m]['p_any']
    assert SR._merge([(0, 5), (4, 9), (20, 22)]) == [[0, 9], [20, 22]]
    assert SR._pause_days([(0, 10), (30, 40)], 5, 35) == 10


def test_cap_scenario_hits_the_target_mean_and_is_none_when_unreachable():
    rng = np.random.default_rng(4)
    R = rng.normal(0.1, 1.0, size=2000)
    for t in (0.0, -0.10, -0.25):
        c = SR.cap_for_target(R, t)
        assert c is not None and abs(float(np.minimum(R, c).mean()) - t) < 1e-6
    assert SR.cap_for_target(R, 0.5) is None and SR.cap_for_target(R, float(R.min()) - 1.0) is None
    eh, R2 = _book()
    det = SR.detection(SR.make_book(eh, R2), -0.10, draws=10, seed=3, rules=SR.RULES[:4], mode='cap')
    assert det['_cap'] < float(R2.max()) and det['a1']['detected'] >= 0.0


def test_empirical_numbers_match_a_hand_check_and_block_sensitivity_runs():
    R = np.array([0.0] * 5 + [-1.0] * 5 + [0.0] * 90)
    eh = np.arange(len(R)) * 6
    book = SR.make_book(eh, R)
    em = SR.empirical(book)
    assert abs(em['worst']['mean50'] - (-0.1)) < 1e-12 and abs(em['worst']['mean100'] - (-0.05)) < 1e-12
    assert abs(em['worst']['dd@0.35'] - ((1 - 0.0035) ** 5 - 1)) < 1e-12
    assert em['rules']['a1']['firings'] == 0 and em['rules']['a2']['firings'] == 0       # -0.10 is not under -0.15 and -0.05 is not under -0.10
    assert em['rules']['c6@0.35']['firings'] == 0 and em['days'] == 25
    eh2, R2 = _book(weeks=60)
    res = SR.study(eh2, R2, draws=6, seed=9, block_sens=(14, 28))
    assert set(res['sens']) == {'14', '28'} and 'first_n' in res['sens']['14']
    assert any('BLOCK-LENGTH SENSITIVITY, 28-day' in x for x in SR.fmt(res))


def test_same_seed_same_numbers():
    eh, R = _book(weeks=30)
    a = SR.study(eh, R, draws=10, seed=5, block_sens=())
    b = SR.study(eh, R, draws=10, seed=5, block_sens=())
    assert a == b


def test_the_monthly_flag_is_off_by_default_and_registered_as_a_study_switch():
    assert M.make_cfg({})['stoprules'] is False
    assert M.make_cfg({'MONTHLY_STOPRULES': 'true'})['stoprules'] is True
    assert 'stoprules' in M.BRAIN_STUDY_FLAGS
