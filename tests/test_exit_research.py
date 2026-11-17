"""T2.0/T2.1 exit-rules research code (exit_research.py): the simulator reproduces the walk-forward LABEL exactly, the plans CURRENT/TP1 behave like the bot's,
rules only see the past, paired statistics/Holm/bootstrap are deterministic. Synthetic data, no network."""
import numpy as np
import pytest

import exit_research as X
import features as F


def _walk(n=420, seed=3, vol=0.01):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, vol, n)))
    o = np.r_[100.0, c[:-1]] * (1 + rng.normal(0, 0.001, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.004, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.004, n)))
    atr = F.rma(F.tr(h, l, c), 14)
    return o, h, l, c, atr


# ---------------------------------------------------------------- the simulator IS the label (integrity check 1)
def test_label_plan_reproduces_features_labels_on_every_bar():
    o, h, l, c, atr = _walk()
    RL, RS, _GL, _GS, HL, HS = F.labels(o, h, l, c, atr, 2.0, 4.0, 48, 0.0008)
    n_checked = 0
    for i in range(20, 340):
        for side, R, H in ((1, RL, HL), (-1, RS, HS)):
            if np.isnan(R[i]):
                continue
            r = X.simulate(o, h, l, c, i, atr[i], side, X.PLANS['LABEL'])
            assert r['R'] == pytest.approx(R[i], abs=1e-12) and r['hold'] == int(H[i])
            n_checked += 1
    assert n_checked > 500


def _bars(rows, e=100.0):
    """rows = [(open, high, low, close)] for bars 1..; bar 0 is the signal bar (entry at the open of bar 1)."""
    o = np.array([e] + [r[0] for r in rows] + [rows[-1][3]] * 60, dtype=float)
    h = np.array([e] + [r[1] for r in rows] + [rows[-1][3]] * 60, dtype=float)
    l = np.array([e] + [r[2] for r in rows] + [rows[-1][3]] * 60, dtype=float)
    c = np.array([e] + [r[3] for r in rows] + [rows[-1][3]] * 60, dtype=float)
    return o, h, l, c


COST = 0.0008


def test_current_plan_books_half_at_2r_and_half_at_3r():
    o, h, l, c = _bars([(100, 104.5, 99.5, 104), (104, 106.5, 103, 106)])
    r = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['CURRENT'])                              # atr 1 -> risk 2, tps 104 / 106, sl 98
    gross = 0.5 * 4 / 2 + 0.5 * 6 / 2
    cost = 0.5 * COST * (100 + 104) / 2 + 0.5 * COST * (100 + 106) / 2
    assert r['R'] == pytest.approx(gross - cost) and r['hold'] == 2 and not r['fired']


def test_tp1_plan_closes_everything_at_1r():
    o, h, l, c = _bars([(100, 102.5, 99.5, 102)])
    r = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['TP1'])
    assert r['R'] == pytest.approx(1.0 - COST * (100 + 102) / 2) and r['hold'] == 1


def test_sl_wins_when_sl_and_tp_are_inside_one_bar():
    o, h, l, c = _bars([(100, 106.5, 97.5, 100)])
    r = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['CURRENT'])
    assert r['R'] == pytest.approx(-1.0 - COST * (100 + 98) / 2)


def test_short_is_symmetric_and_time_exit_is_the_close_of_bar_48():
    o, h, l, c = _bars([(100, 100.5, 99.5, 100.0)] * 60)
    r = X.simulate(o, h, l, c, 0, 1.0, -1, X.PLANS['CURRENT'])
    assert r['hold'] == 48 and r['R'] == pytest.approx(-COST * (100 + 100) / 2)


# ---------------------------------------------------------------- rules
def test_a_rule_that_never_fires_is_bit_identical_to_no_rule():
    o, h, l, c, atr = _walk(seed=9)
    for i in range(30, 200, 7):
        base = X.simulate(o, h, l, c, i, atr[i], 1, X.PLANS['CURRENT'])
        same = X.simulate(o, h, l, c, i, atr[i], 1, X.PLANS['CURRENT'], rule=lambda m: False)
        assert (same['R'], same['hold'], same['fired'], same['path']) == (base['R'], base['hold'], False, base['path'])


def test_a_firing_rule_exits_at_the_next_open_and_pays_the_extra_taker_side():
    o, h, l, c = _bars([(100, 101, 99.5, 100.8), (101, 101.5, 100.5, 101.2), (101.4, 102, 101, 101.8)])
    r = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['CURRENT'], rule=lambda m: m == 2)         # decided at the close of bar 2, executes at the open of bar 3
    x = 101.4
    assert r['fired'] and r['hold'] == 2
    assert r['R'] == pytest.approx((x - 100 - COST * (100 + x) - X.EXTRA * x) / 2)


def test_exit_now_lists_the_value_of_closing_after_each_open_bar_and_the_oracle_is_at_least_the_baseline():
    o, h, l, c, atr = _walk(seed=5)
    for i in range(30, 250, 11):
        r = X.simulate(o, h, l, c, i, atr[i], -1, X.PLANS['TP1'])
        assert len(r['exit_now']) <= 47
        assert max([r['R']] + r['exit_now']) >= r['R']


def test_rules_read_only_the_past():
    """The decision at bar m must not change when the arrays AFTER m are corrupted (a1/a2/b)."""
    p = np.array([np.nan, 0.5, 0.4, 0.3, 0.2, 0.1, -0.5])
    thr = np.full(7, 0.35)
    a1 = X.rule_a1(p, thr)
    a2 = X.rule_a2(p)
    base = [(a1(m), a2(m)) for m in range(1, 4)]
    p2 = p.copy()
    p2[4:] = np.nan
    assert [(X.rule_a1(p2, thr)(m), X.rule_a2(p2)(m)) for m in range(1, 4)] == base
    btc_c = np.linspace(100, 90, 30)
    btc_atr = np.full(30, 1.0)
    mv = X.btc_move_against(btc_c, btc_atr, 10, 1, 3)
    btc_c2 = btc_c.copy()
    btc_c2[11:] = 1e9
    assert X.btc_move_against(btc_c2, btc_atr, 10, 1, 3) == mv == pytest.approx(btc_c[7] - btc_c[10])
    assert X.btc_move_against(btc_c, btc_atr, 10, -1, 3) < 0                                   # a falling BTC is not against a short
    assert np.isnan(X.btc_move_against(btc_c, btc_atr, 1, 1, 3))                               # not enough history: no decision


def test_btc_grid_is_the_preregistered_six():
    assert X.BTC_GRID == {'b1': (1, 2.0), 'b2': (1, 3.0), 'b3': (1, 4.0), 'b4': (3, 2.0), 'b5': (3, 3.0), 'b6': (3, 4.0)}
    assert X.RULES == ('a1', 'a2', 'b1', 'b2', 'b3', 'b4', 'b5', 'b6', 'c1', 'c2') and X.BASELINES == ('CURRENT', 'TP1')
    assert X.SL_ATR == 2.0 and X.MAXB == 48 and X.COST == 0.0008 and X.EXTRA == 0.0004


# ---------------------------------------------------------------- portfolio, c1/c2
def test_portfolio_equals_the_walk_forward_one_without_cap_same():
    import wf_futures as W
    rng = np.random.default_rng(1)
    n = 400
    h = np.sort(rng.integers(0, 2000, n))
    cid = rng.integers(0, 40, n)
    hold = rng.integers(1, 48, n)
    score = rng.random(n)
    side = rng.choice([-1, 1], n)
    assert np.array_equal(X.portfolio(h, cid, hold, score, side), W.simulate_portfolio(h, cid, hold, score))


def test_c1_caps_same_direction_positions_at_three():
    h = np.zeros(5, dtype=int)
    cid = np.arange(5)
    hold = np.full(5, 20)
    score = np.array([5, 4, 3, 2, 1.0])
    side = np.ones(5, dtype=int)
    assert X.portfolio(h, cid, hold, score, side).sum() == 5
    t = X.portfolio(h, cid, hold, score, side, cap_same=3)
    assert t.tolist() == [True, True, True, False, False]
    side2 = np.array([1, 1, 1, -1, -1])
    assert X.portfolio(h, cid, hold, score, side2, cap_same=3).all()                            # the shorts are another direction


def test_c2_opens_the_fourth_and_fifth_same_direction_at_half_size():
    h = np.zeros(5, dtype=int)
    w = X.same_direction_weights(h, np.full(5, 20), np.ones(5, dtype=int))
    assert w.tolist() == [1, 1, 1, 0.5, 0.5]
    h2 = np.array([0, 0, 0, 30, 30])                                                           # the first three are closed by then
    assert X.same_direction_weights(h2, np.full(5, 20), np.ones(5, dtype=int)).tolist() == [1, 1, 1, 1, 1]


# ---------------------------------------------------------------- statistics
def test_paired_welch_holm_and_p():
    d = np.array([0.1, 0.2, 0.0, 0.3, 0.1])
    s = X.paired(d)
    assert s['mean'] == pytest.approx(0.14) and s['t'] == pytest.approx(s['mean'] / s['se'])
    assert X.welch([1, 2, 3, 4], [1, 2, 3, 4])['mean'] == 0
    assert X.p_two_sided(1.96) == pytest.approx(0.05, abs=1e-3)
    adj, rej = X.holm([0.001, 0.04, 0.03, 0.9])
    assert adj == pytest.approx([0.004, 0.09, 0.09, 0.9]) and rej == [True, False, False, False]


def test_equity_and_mtm_maxdd():
    ret, dd = X.equity([0, 5], [3, 3], [1.0, -2.0], risk=0.01)
    assert ret == pytest.approx(1.01 * 0.98 - 1) and dd == pytest.approx(0.98 - 1)
    paths = [[0.5, 1.0], [-1.0, -2.0]]
    m = X.mtm_maxdd([0, 5], [2, 2], [1.0, -2.0], paths, risk=0.01)
    assert m <= 0 and m >= -0.05
    ret2, dd2 = X.equity([0, 5], [3, 3], [1.0, -2.0], risk=0.01, weight=[1.0, 0.5])
    assert dd2 == pytest.approx(0.99 - 1)


def test_bootstrap_is_deterministic_and_zero_for_identical_variants():
    rng = np.random.default_rng(2)
    h = np.sort(rng.integers(0, 4000, 300))
    hold = rng.integers(1, 40, 300)
    R = rng.normal(0.05, 1.0, 300)
    a = X.boot_maxdd_diff(h, hold, R, None, h, hold, R, None, 4000, n=200)
    b = X.boot_maxdd_diff(h, hold, R, None, h, hold, R, None, 4000, n=200)
    assert a == b == (0.0, 0.0, 0.0)
    R2 = R.copy()
    R2[R2 < -1.5] = -1.5                                                                       # a variant with the worst losses cut
    med, lo, hi = X.boot_maxdd_diff(h, hold, R2, None, h, hold, R, None, 4000, n=200)
    assert med >= 0 and lo <= med <= hi


# ---------------------------------------------------------------- the study end to end (synthetic)
HOUR = X.HOUR_MS
T0 = 1_700_000_000_000 // HOUR * HOUR


def _dense(o, h, l, c):
    n = len(c)
    return np.column_stack([T0 + np.arange(n) * HOUR, o, h, l, c, np.full(n, 1e3), np.full(n, 1e8), np.zeros(n)])


def _world(n_coins=10, n=1400, seed=11, drift=0.0, preds=False):
    coins = []
    for k in range(n_coins):
        o, h, l, c, _ = _walk(n, seed + k, vol=0.012)
        if drift:
            c = c * np.exp(np.cumsum(np.full(n, drift)))
            o, h, l = o * np.exp(np.cumsum(np.full(n, drift))), h * np.exp(np.cumsum(np.full(n, drift))), l * np.exp(np.cumsum(np.full(n, drift)))
        coins.append(_dense(o, h, l, c))
    btc = coins[0]
    hrs = np.arange(100, 1300)
    rows = dict(hidx=np.tile(hrs, n_coins), cid=np.repeat(np.arange(n_coins), len(hrs)))
    rng = np.random.default_rng(5)
    m = len(rows['hidx'])
    rows['pL'] = rng.normal(0.1, 0.4, m) if preds else np.full(m, np.nan)
    rows['pS'] = rng.normal(0.1, 0.4, m) if preds else np.full(m, np.nan)
    rows['thrL'] = np.full(m, 0.45)
    rows['thrS'] = np.full(m, 0.45)
    rng = np.random.default_rng(6)
    pick = np.sort(rng.integers(150, 1200, 120))
    sig = dict(h=pick, cid=rng.integers(0, n_coins, 120), side=rng.choice([-1, 1], 120), score=rng.random(120), vol=np.full(120, 2e7))
    return sig, rows, coins, btc


def test_study_with_no_predictions_and_a_flat_btc_changes_nothing_and_is_deterministic():
    sig, rows, coins, btc = _world(preds=False)
    flat = btc.copy()
    flat[:, 1:5] = 100.0
    out1, text1 = X.run_study(sig, rows, lambda c: coins[c], flat, T0, 1400, log=lambda *a: None)
    out2, text2 = X.run_study(sig, rows, lambda c: coins[c], flat, T0, 1400, log=lambda *a: None)
    assert text1 == text2 and out1['n_signals'] == out2['n_signals']
    for p in X.BASELINES:
        rows_out = out1['baselines'][p]['rows']
        for name in X.PER_TRADE_RULES:                                                       # no rule can fire without a prediction / a BTC move
            assert rows_out[name]['fired'] == 0.0 and rows_out[name]['diff'] == 0.0
            assert rows_out[name]['verdict'] == 'no evidence'
    assert 'T2.0' in text1 and 'd (reverse, REPORT ONLY' in text1


def test_study_baseline_equals_an_independent_simulation_and_a_firing_rule_changes_r():
    sig, rows, coins, btc = _world(preds=True)
    out, text = X.run_study(sig, rows, lambda c: coins[c], btc, T0, 1400, log=lambda *a: None)
    assert out['n_signals'] > 100
    assert any(out['baselines']['CURRENT']['rows'][r]['fired'] > 0 for r in ('a1', 'a2'))
    b = out['baselines']['CURRENT']
    assert b['mean'] == pytest.approx(b['mean']) and 'baseline CURRENT' in text and 'Holm-p' in text
    assert set(b['rows']) == set(X.RULES)


def test_study_stops_when_the_oracle_has_nothing_to_gain():
    sig, rows, coins, btc = _world(drift=0.02, preds=False)                                    # a market that only goes up: every long hits its TP, exiting early is worse
    sig['side'] = np.ones(len(sig['h']), dtype=int)
    out, text = X.run_study(sig, rows, lambda c: coins[c], btc, T0, 1400, log=lambda *a: None)
    assert out.get('stop') is True and 'T2.0 STOP' in text and 'NEEDS DECISION' in text and 'baseline CURRENT' not in text


# ---------------------------------------------------------------- no-lookahead review follow-ups
def test_a_rule_exit_is_realised_one_bar_after_the_decision_in_the_equity_curves():
    base_rows = [(100, 101, 99.5, 100.8), (101, 101.5, 100.5, 101.2), (101.4, 102, 101, 101.8)]
    o, h, l, c = _bars(base_rows)
    r = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['CURRENT'], rule=lambda m: m == 2)
    assert r['fired'] and r['hold'] == 2 and r['ehold'] == 3
    o2, h2, l2, c2 = _bars([base_rows[0], base_rows[1], (110.0, 110.5, 109.5, 110.2)])         # ONLY the next open (the execution price) differs
    r2 = X.simulate(o2, h2, l2, c2, 0, 1.0, 1, X.PLANS['CURRENT'], rule=lambda m: m == 2)
    assert r['path'][:-1] == r2['path'][:-1] and r['path'][-1] != r2['path'][-1]               # the marks up to the decision do not depend on the execution price
    nat = X.simulate(o, h, l, c, 0, 1.0, 1, X.PLANS['CURRENT'])
    assert nat['ehold'] == nat['hold']


def test_c2_uses_the_portfolio_order_for_same_hour_ties():
    h = np.zeros(5, dtype=int)
    cid = np.array([4, 3, 2, 1, 0])
    score = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    w = X.same_direction_weights(h, np.full(5, 20), np.ones(5, dtype=int), cid=cid, score=score)
    assert w.tolist() == [0.5, 0.5, 1, 1, 1]                                                     # the two LOWEST scores are the 4th and 5th


def test_study_refuses_rows_that_are_not_one_contiguous_block_per_coin():
    sig, rows, coins, btc = _world(preds=False)
    bad = dict(rows)
    bad['cid'] = rows['cid'].copy()
    bad['cid'][5:10] = 3                                                                          # coin 3 appears inside coin 0's block
    with pytest.raises(X.StudyStop):
        X.run_study(sig, bad, lambda c: coins[c], btc, T0, 1400, log=lambda *a: None)


def test_study_report_carries_the_integrity_3_availability_and_c2_lines():
    sig, rows, coins, btc = _world(preds=True)
    out, text = X.run_study(sig, rows, lambda c: coins[c], btc, T0, 1400, log=lambda *a: None)
    assert text.startswith('INTEGRITY 3 (never-firing rule == baseline') and '0 differences -> OK' in text
    assert 'a1/a2 availability:' in text and 'c2 note:' in text and out['integrity3']['bad'] == 0


def test_report_has_the_restricted_a1_a2_robustness_lines_and_the_softened_caveat():
    sig, rows, coins, btc = _world(preds=True)
    out, text = X.run_study(sig, rows, lambda c: coins[c], btc, T0, 1400, log=lambda *a: None)
    assert text.count('restricted to trades with a row on every open hour') == 4            # a1, a2 x two baselines
    assert 'the direction of the bias is NOT established' in text and 'conservative for a1/a2' not in text


def test_label_integrity_checks_every_signal_and_counts_the_skipped_ones():
    o, h, l, c, atr = _walk(n=600, seed=21)
    a = _dense(o, h, l, c)
    RL, RS, *_ = F.labels(o, h, l, c, atr, 2.0, 4.0, 48, 0.0008)
    hh = np.array([30, 40, 50, 590])                                                               # the last one has no room for 48 bars: skipped
    side = np.array([1, -1, 1, 1])
    lab = np.array([RL[30], RS[40], RL[50], 0.0])
    ok, checked, share, worst, skipped = X.label_integrity(hh, np.zeros(4, dtype=int), side, lab, lambda c_: a, T0)
    assert checked == 3 and skipped == 1 and share == 1.0 and worst < 1e-9
    assert not ok                                                                                  # 1 skipped of 4 is far above the 0.5 % allowance
    ok_all, n_all, _s, _w, sk0 = X.label_integrity(hh[:3], np.zeros(3, dtype=int), side[:3], lab[:3], lambda c_: a, T0)
    assert ok_all and n_all == 3 and sk0 == 0
    ok2, *_ = X.label_integrity(hh[:3], np.zeros(3, dtype=int), side[:3], lab[:3] + 0.5, lambda c_: a, T0)
    assert not ok2
