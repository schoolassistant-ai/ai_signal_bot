"""P2 attribute dump: statistics, counting helpers (brute-force cross-checks), the simulation under CURRENT, the table / report, PSI and the spot-membership mapping."""
import calendar

import numpy as np
import pytest

import attr_dump as A
import exit_research as XR
import sl_research as SR

HOUR = 3_600_000
GRID0 = calendar.timegm((2026, 11, 23, 0, 0, 0)) * 1000          # a Monday 00:00 UTC
FEATS = ['atrp', 'btc_d_ema200', 'btc_ret24', 'btc_ret168', 'xs_breadth_ema200', 'xs_mkt_ret24', 'adx', 'rsi14']


def make_world(n_coins=4, n_bars=500, seed=3):
    rng = np.random.default_rng(seed)
    coins, bars = [f'C{i}USDT' for i in range(n_coins)], []
    for _ in range(n_coins):
        c = 100 + np.cumsum(rng.normal(0, 0.6, n_bars))
        o = np.r_[c[0], c[:-1]]
        hi, lo = np.maximum(o, c) + np.abs(rng.normal(0, 0.3, n_bars)), np.minimum(o, c) - np.abs(rng.normal(0, 0.3, n_bars))
        t = GRID0 + np.arange(n_bars) * HOUR
        bars.append(np.column_stack([t, o, hi, lo, c, np.ones(n_bars), np.ones(n_bars) * 1e7]))
    hidx = np.tile(np.arange(n_bars), n_coins)
    cid = np.repeat(np.arange(n_coins), n_bars)
    D = dict(X=rng.normal(size=(len(hidx), len(FEATS))).astype(np.float32), hidx=hidx, cid=cid, V=rng.choice([3e6, 6e6, 12e6, 30e6, 80e6], len(hidx)).astype(np.float32))
    pick = np.nonzero((hidx >= 40) & (hidx < 420) & (rng.random(len(hidx)) < 0.08))[0]
    tr = dict(h=hidx[pick], cid=cid[pick], side=np.where(rng.random(len(pick)) < 0.6, -1, 1), score=rng.random(len(pick)), vol=D['V'][pick].astype(np.float64))
    return coins, bars, D, tr


def test_cluster_se_known_values_and_degenerate_cases():
    mu, se, k = A.cluster_mean_se([1, 1, 3, 3], [0, 0, 1, 1])
    assert mu == 2 and k == 2 and se == pytest.approx(np.sqrt(8) / 4)
    x = np.array([1.0, 2.0, 4.0, 7.0])
    mu, se, k = A.cluster_mean_se(x, np.arange(4))                        # one value per cluster = the plain SE of the mean (ddof 0)
    assert se == pytest.approx(x.std() / np.sqrt(4))
    assert np.isnan(A.cluster_mean_se([1, 2, 3], [5, 5, 5])[1])             # one block: no spread information
    assert A.cluster_mean_se([np.nan, np.nan], [0, 1])[2] == 0
    assert A.cluster_mean_se([1, np.nan, 3], [0, 0, 1])[0] == 2
    assert np.isnan(A.tstat(1.0, np.nan)) and A.tstat(2.0, 1.0) == 2.0


def test_clustering_widens_the_error_when_a_day_has_identical_outcomes():
    x = np.r_[np.full(30, 1.0), np.full(30, -1.0)]                           # two regime days: everything on a day has the same result
    day = np.r_[np.zeros(30), np.ones(30)]
    _, se_c, _ = A.cluster_mean_se(x, day)
    _, se_i, _ = A.cluster_mean_se(x, np.arange(60))                         # the same numbers treated as 60 independent days
    assert se_c == pytest.approx(np.sqrt(1800) / 60) and se_i == pytest.approx(np.sqrt(60) / 60) and se_c > 5 * se_i


def test_spearman_basic():
    assert A.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert A.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert np.isnan(A.spearman([1, 1, 1], [1, 2, 3])) and np.isnan(A.spearman([1, 2], [1, 2]))


def test_open_counts_matches_brute_force():
    rng = np.random.default_rng(1)
    n = 300
    h = np.sort(rng.integers(0, 200, n)); side = rng.choice([1, -1], n); hold = rng.integers(1, 49, n); taken = rng.random(n) < 0.4
    same, allc = A.open_counts(h, side, hold, taken)
    for i in range(n):
        e = h[i] + 1
        o = [j for j in range(n) if taken[j] and j != i and h[j] + 1 <= e <= h[j] + hold[j]]
        assert allc[i] == len(o) and same[i] == sum(side[j] == side[i] for j in o)


def test_rank_in_hour_and_burst():
    h = np.array([5, 5, 5, 6, 6, 7]); score = np.array([0.1, 0.9, 0.5, 0.3, 0.3, 1.0]); cid = np.array([0, 1, 2, 3, 2, 0])
    rank, cnt = A.rank_in_hour(h, score, cid)
    assert rank.tolist() == [3, 1, 2, 2, 1, 1] and cnt.tolist() == [3, 3, 3, 2, 2, 1]                  # ties by coin id: coin 2 before coin 3
    side = np.array([1, 1, 1, 1, -1, 1])
    b = A.burst_flags(h, side, np.array([12, 12, 12, 40, 40, 5]))
    assert b.tolist() == [True, True, True, False, False, False]                                         # 3 of 12 = 25 % -> burst; 1 of 40 no; < 10 eligible never


def test_calendar_helpers():
    assert A.half_year_labels(calendar.timegm((2025, 6, 30, 23, 0, 0)) * 1000, np.array([0, 1])).tolist() == ['2025H1', '2025H2']
    h = np.array([0, 5, 24, 29])
    c = A.build_table(dict(h=h, cid=np.zeros(4, int), side=np.ones(4, int), score=np.ones(4), vol=np.full(4, 6e6)),
                      dict(valid=np.ones(4, bool), R=np.zeros(4), hold=np.ones(4, int), atrp=np.ones(4)), {}, GRID0, np.full(4, 20), ['X'])
    assert c['hour_utc'].tolist() == [0, 5, 0, 5] and c['dow'].tolist() == [0, 0, 1, 1] and c['liq'].tolist() == ['5-10M'] * 4
    assert A.liquidity_labels([1e6, 5e6, 9.9e6, 10e6, 49e6, 50e6]).tolist() == ['<5M', '5-10M', '5-10M', '10-20M', '20-50M', '>=50M']


def test_row_lookup():
    hidx = np.array([0, 1, 2, 0, 1, 2]); cid = np.array([0, 0, 0, 1, 1, 1])
    assert A.row_lookup(hidx, cid, np.array([1, 2, 0, 9]), np.array([1, 0, 1, 0])).tolist() == [4, 2, 3, -1]


def test_simulate_signals_equals_the_simulator_and_flags_invalid_ones():
    coins, bars, D, tr = make_world()
    sim = A.simulate_signals(tr['h'], tr['cid'], tr['side'], lambda j: bars[j], GRID0)
    import features as F
    k = 7
    a = bars[tr['cid'][k]]; i = int(tr['h'][k])
    atr = F.rma(F.tr(a[:, 2], a[:, 3], a[:, 4]), 14)
    r = XR.simulate(a[:, 1], a[:, 2], a[:, 3], a[:, 4], i, atr[i], int(tr['side'][k]), SR.PLANS['CURRENT'])
    assert sim['R'][k] == r['R'] and sim['hold'][k] == r['hold'] and sim['atrp'][k] == pytest.approx(atr[i] / a[i, 4] * 100)
    late = A.simulate_signals(np.array([480, 5]), np.array([0, 9]), np.array([1, 1]), lambda j: bars[j] if j < 4 else None, GRID0)
    assert not late['valid'].any()                                                                              # fewer than 48 following bars / unknown coin


def test_stress_slip_flows_through_the_dump():
    coins, bars, D, tr = make_world()
    base = A.simulate_signals(tr['h'], tr['cid'], tr['side'], lambda j: bars[j], GRID0)
    XR.STOP_SLIP_R = 0.03
    try:
        slipped = A.simulate_signals(tr['h'], tr['cid'], tr['side'], lambda j: bars[j], GRID0)
    finally:
        XR.STOP_SLIP_R = 0.0
    assert np.all(slipped['R'][slipped['valid']] <= base['R'][base['valid']] + 1e-12) and (slipped['R'] < base['R']).any()


def test_run_dump_end_to_end_and_integrity_stop():
    coins, bars, D, tr = make_world()
    info = [dict(test=[0, 500], thr_L=0.2, thr_S=0.3)]
    text, t, psi_rows, ok = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, info, 24, coins, 'synthetic')
    assert ok and 'P2 ATTRIBUTE DUMP: synthetic' in text and 'FEATURE DRIFT (PSI)' in text
    for name in ('side', 'weekday', 'ATR % (terciles)', 'BTC vs EMA200', 'liquidity (vol24)', 'same-direction taken positions open at entry', 'rank inside the signal hour', 'burst hour', 'coin (top 15 by signals)', 'selection'):
        assert name in text
    m = tr['vol'] >= 5e6
    sim = A.simulate_signals(tr['h'][m], tr['cid'][m], tr['side'][m], lambda j: bars[j], GRID0)
    v = sim['valid']
    tk = XR.portfolio(tr['h'][m][v], tr['cid'][m][v], sim['hold'][v], tr['score'][m][v], tr['side'][m][v])
    assert t['taken'].tolist() == tk.tolist() and len(t['h']) == int(v.sum())
    assert np.allclose(t['margin_abs'], t['score'] * np.where(t['side'] > 0, 0.2, 0.3))
    st = XR._stats(t['R'][t['taken']])
    text2, _, _, ok2 = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, info, 24, coins, 'synthetic', reference=dict(n=st['n'], mean=st['mean']))
    assert ok2 and 'OK' in text2
    text3, _, _, ok3 = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, info, 24, coins, 'synthetic', reference=dict(n=st['n'] + 1, mean=st['mean']))
    text4, _, _, ok4 = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, info, 24, coins, 'synthetic', reference=dict(n=st['n'], mean=None))
    assert ok4 and 'OK' in text4 and 'mean 0' not in text4.split('INTEGRITY')[1].split(chr(10))[0].split('simulation')[1]       # mean None = compare the taken set only (a stress run)
    assert not ok3 and 'FAILED' in text3 and 'no cuts are printed' in text3 and 'side --' not in text3


def test_membership_cut_and_selection_fields():
    coins, bars, D, tr = make_world()
    text, t, _, ok = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, [], 24, coins, 'm', member_by_coin=np.array([True, True, False, False]))
    assert ok and 'spot-listed?' in text and 'futures-only' in text and set(t['spot_listed'].tolist()) <= {True, False}
    assert 'within-hour rank IC' in text and 'burst hours' in text


def test_psi():
    rng = np.random.default_rng(0)
    a = rng.normal(size=20000)
    assert A.psi(a, rng.normal(size=20000))[0] < 0.02
    assert A.psi(a, rng.normal(1.5, 1, 20000))[0] > 0.25
    cat_ref = rng.choice([-1.0, 1.0], 5000)
    assert A.psi(cat_ref, rng.choice([-1.0, 1.0], 5000))[0] < 0.02 and A.psi(cat_ref, np.full(5000, 1.0))[0] > 0.25
    p, nr, nn = A.psi(np.r_[a, np.full(100, np.nan)], np.r_[a[:5000], np.full(5000, np.nan)])
    assert nr == pytest.approx(100 / 20100) and nn == pytest.approx(0.5) and p == p
    assert np.isnan(A.psi(a[:10], a[:10])[0])


def test_psi_report_uses_old_rows_as_reference_and_the_newest_30_days_as_new():
    rng = np.random.default_rng(2)
    n_h, n_c = 3000, 3
    hidx = np.tile(np.arange(n_h), n_c)
    X = rng.normal(size=(len(hidx), 2)).astype(np.float32)
    X[hidx >= n_h - 720, 1] += 3.0                                           # only feature 1 shifts, only in the newest 30 days
    lines, rows = A.psi_report(X, ['stable', 'shifted'], hidx, np.full(len(hidx), 6e6), 5e6, lo_h=100)
    by = {r['feature']: r['psi'] for r in rows}
    assert by['stable'] < 0.05 and by['shifted'] > 0.5 and lines[2].split()[0] == 'shifted'


def test_base_asset_and_membership():
    assert [A.base_asset(s) for s in ('1000PEPEUSDT', '1MBABYDOGEUSDT', 'BTCUSDT', '1INCHUSDT', '10000SATSUSDT', '1000000MOGUSDT')] == ['PEPE', 'BABYDOGE', 'BTC', '1INCH', 'SATS', 'MOG']
    assert A.spot_membership(['1000PEPEUSDT', 'FOOUSDT', '1INCHUSDT'], {'PEPE', '1INCH'}).tolist() == [True, False, True]
    assert A.spot_membership(['X'], None) is None


def test_write_outputs(tmp_path):
    coins, bars, D, tr = make_world()
    _, t, psi_rows, _ = A.run_dump(tr, D, FEATS, lambda j: bars[j], GRID0, 5e6, [], 24, coins, 'w')
    p1, p2 = A.write_outputs(t, psi_rows, str(tmp_path / 'o'), 'spot')
    import pandas as pd
    df = pd.read_csv(p1)
    assert len(df) == len(t['h']) and {'coin', 'R', 'taken', 'atrp', 'rank_in_hour', 'n_same_open'} <= set(df.columns)
    assert len(pd.read_csv(p2)) == len(FEATS)
