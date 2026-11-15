"""T1.2: mark-to-market maxDD next to the realised-close one (pure addition; linear-path approximation)."""
import numpy as np
import pytest

import wf_futures as W


def test_mtm_single_losing_trade_ends_at_the_same_equity_as_realised():
    dd_mtm = W.mtm_maxdd(np.array([0]), np.array([4]), np.array([-1.0]), risk=0.1)
    _, dd_real = W.equity_stats(np.array([0]), np.array([4]), np.array([-1.0]), risk=0.1)
    assert dd_mtm == pytest.approx(-0.1) and dd_real == pytest.approx(-0.1)


def test_mtm_differs_from_realised_closes_when_trades_overlap():
    # A: +2R held 10 bars; B (one bar later): -2R held 8 bars. Realised-only: B's loss is booked at bar 9, A's gain only at bar 10,
    # so the realised curve dips to -20%. The MTM curve carries A's open gain meanwhile and dips far less.
    h, hold, R = np.array([0, 1]), np.array([10, 8]), np.array([2.0, -2.0])
    dd_mtm = W.mtm_maxdd(h, hold, R, risk=0.1)
    _, dd_real = W.equity_stats(h, hold, R, risk=0.1)
    assert dd_real == pytest.approx(-0.2)
    assert -0.2 < dd_mtm < 0


def test_mtm_hand_computed_two_trades():
    # A: h=0 hold=2 R=-1 (bars 1..2). bar1: unrealised -0.5R -> 0.95; bar2: realised 0.9.
    # B: h=2 hold=2 R=+1 (bars 3..4). bar3: 0.9 * (1 + .1*.5) = .945; bar4: .9*1.1 = .99.  Worst = 0.9.
    dd = W.mtm_maxdd(np.array([0, 2]), np.array([2, 2]), np.array([-1.0, 1.0]), risk=0.1)
    assert dd == pytest.approx(0.9 - 1.0)


def test_mtm_empty_and_does_not_change_existing_numbers():
    assert W.mtm_maxdd(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)) == 0.0
    h, hold, R = np.arange(5), np.full(5, 3), np.array([1.0, -1.0, 2.0, -1.0, 0.5])
    before = W.equity_stats(h, hold, R)
    W.mtm_maxdd(h, hold, R)
    assert W.equity_stats(h, hold, R) == before


def test_evaluate_adds_maxdd_mtm_and_format_report_shows_it_without_touching_old_lines():
    rng = np.random.default_rng(3)
    n = 300
    tr = dict(h=np.sort(rng.integers(0, 5000, n)).astype(np.int64), cid=rng.integers(0, 40, n), side=rng.choice([1, -1], n),
              R=rng.normal(0.1, 1.0, n), hold=rng.integers(1, 48, n), vol=np.full(n, 2e7), score=rng.random(n))
    res = W.evaluate(tr, 1_700_000_000_000, 5000)
    r = res[W.TIERS[0]]
    assert 'maxdd_mtm' in r and r['maxdd_mtm'] <= 0
    meta = dict(mode='full', n_folds=1, test_from='a', test_to='b', test_days=91, min_train_days=365)
    txt = W.format_report(res, meta)
    assert 'maxDD(MTM' in txt and 'linear-path approximation' in txt
    assert 'maxDD=' in txt                                                             # the realised-close line is still there
