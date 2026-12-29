"""edgestrata.py (Part A of PLAN_REPORT_EDGE_STRATA): statistics on known inputs and the report on a synthetic book. No network, no model."""
import numpy as np
import pytest

import edgestrata as ES
import pseries_research as PS


def test_candidate_ranks_and_gap_within_hour_and_side():
    h = np.array([5, 5, 5, 5, 6, 5])
    side = np.array([1, 1, -1, 1, 1, 1])
    score = np.array([0.3, 0.9, 0.5, 0.6, 0.2, 0.1])
    rank, gap = ES.candidate_ranks(h, side, score)
    assert list(rank) == [3, 1, 1, 2, 1, 4]                                                # hour 5 longs 0.9, 0.6, 0.3, 0.1 -> ranks 1, 2, 3, 4
    assert gap[1] == pytest.approx(0.3) and gap[3] == pytest.approx(0.3) and np.isnan(gap[2]) and np.isnan(gap[4]) and np.isnan(gap[5])


def test_day_stats_cluster_se_and_degenerate_cases():
    R = np.array([1.0, 1.0, -1.0, -1.0])
    s = ES.day_stats(R, np.array([0, 0, 1, 1]))
    assert s['n'] == 4 and s['mean'] == 0.0 and s['se'] == pytest.approx(np.sqrt(2 ** 2 + 2 ** 2) / 4)       # day sums +2 and -2
    assert s['lb95'] == pytest.approx(-1.96 * s['se'])
    assert ES.day_stats([], [])['n'] == 0 and ES.day_stats([1.0], [0])['se'] is None


def test_slope_and_spearman():
    x = np.arange(20.0)
    day = np.arange(20) // 4
    b, se = ES.slope_cluster(x, 2.0 * x + 1.0, day)
    assert b == pytest.approx(2.0) and se == pytest.approx(0.0, abs=1e-9)
    assert ES.slope_cluster(np.ones(10), np.arange(10.0), np.arange(10)) == (None, None)
    assert ES.spearman([1, 2, 3, 4, 5], [10, 20, 25, 90, 91]) == pytest.approx(1.0)
    assert ES.spearman([1, 2, 3, 4, 5], [5, 4, 3, 2, 1]) == pytest.approx(-1.0)
    assert ES.spearman([1, 1, 1], [1, 2, 3]) is None


def test_edge_scale_per_fold():
    keep = dict(pL=np.array([0.0, 1.0, np.nan, 2.0, 4.0]), pS=np.array([0.0, 1.0, np.nan, 2.0, 4.0]))
    rowh = np.array([0, 1, 2, 10, 11])
    s = ES.edge_scale(keep, rowh, [(0, 3), (10, 12), (20, 30)])
    assert s[0] == pytest.approx(np.std([0.0, 1.0, 0.0, 1.0])) and s[1] == pytest.approx(np.std([2.0, 4.0, 2.0, 4.0])) and np.isnan(s[2])


def _book(rng, planted):
    n = 3000
    h = np.sort(rng.integers(0, 24 * 120, n))
    side = rng.choice([-1, 1], n)
    cid = rng.integers(0, 20, n)
    edge = rng.uniform(0.0, 1.0, n)
    gross = rng.normal(0, 1, n) + (1.5 * edge if planted else 0.0)
    hold = rng.integers(2, 6, n)
    sig = dict(h=h, cid=cid, side=side, score_abs=edge, score=edge, fok=np.ones(n, bool), te=h * 3_600_000, e=np.ones(n), risk=np.ones(n))
    mk = lambda R: dict(R=R, hold=hold, path=[np.linspace(0, R[i], hold[i] + 1) for i in range(n)])
    base = mk(gross - 0.05)
    base['R_nofund'] = gross
    stress = mk(gross - 0.08)
    stress['R_nofund'] = gross - 0.03
    sims = {'base': (sig, base), 'stress': (sig, stress)}
    books = {a: PS.variant(sig, sims[a][1], mask=sig['fok'], score=sig['score_abs']) for a in sims}
    rowh = np.arange(24 * 120)
    keep = dict(pL=rng.normal(0, 0.3, len(rowh)), pS=rng.normal(0, 0.3, len(rowh)))
    return dict(sims=sims, books=books, fk=[(0, 1440), (1440, 2880)], keep=keep), rowh


def test_report_shows_every_stratum_and_a_planted_slope():
    c, rowh = _book(np.random.default_rng(1), planted=True)
    L = ES.report(c, rowh)
    txt = '\n'.join(L)
    assert L[0].startswith('EDGE STRATA (report only, descriptive, no verdict')
    for key in ('[base]', '[stress]', 'net of funding', 'gross (before funding)', 'rank 1:', 'edge (R units) bin 5', 'normalised edge bin 1', 'Spearman(bin, mean R)', 'slope of R on the edge', 'gap to the next candidate'):
        assert key in txt, key
    slope = [x for x in L if 'edge (R units): Spearman' in x][0]
    assert float(slope.split('slope of R on the edge ')[1].split(' ')[0]) > 0.8 and 'Spearman(bin, mean R) +1.00' in slope             # planted: R rises with the edge (slope 1.5)


def test_report_flat_when_nothing_is_planted():
    c, rowh = _book(np.random.default_rng(2), planted=False)
    slope = [x for x in ES.report(c, rowh) if 'edge (R units): Spearman' in x][0]
    assert abs(float(slope.split('slope of R on the edge ')[1].split(' ')[0])) < 0.5
