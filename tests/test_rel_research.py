"""T1.7r step R0 (feasibility of a market-relative model): the label and its causality, the purge, the per-fold regression, the hourly IC / decile / K / cost arithmetic, the frozen STOP rule,
stage L end to end and JOB_MODE=rel. No network."""
import json
import os

import numpy as np
import pytest

import rel_research as RR
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401
from test_macro_research import _cfg, _control_of  # noqa: F401  (same synthetic-build helpers)

H = 3_600_000
A0 = (1_700_000_000_000 // H) * H


def coin(n, seed, drift=0.0):
    rng = np.random.default_rng(seed)
    t = A0 + np.arange(n) * H
    c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    o = np.r_[c[0], c[:-1]]
    hi, lo = np.maximum(o, c) * 1.002, np.minimum(o, c) * 0.998
    return np.column_stack([t, o, hi, lo, c, np.ones(n), np.ones(n) * 1e7, np.zeros(n)])


def rows_world(n_coins=5, hours=range(100, 160), n=260, vols=None):
    arrays = {j: coin(n, j) for j in range(n_coins)}
    hidx = np.tile(np.arange(hours.start, hours.stop), n_coins)
    cid = np.repeat(np.arange(n_coins), len(hours))
    vol = np.full(len(hidx), 2e7) if vols is None else vols
    return arrays, hidx, cid, vol


def label(arrays, hidx, cid, vol, **kw):
    return RR.forward_labels(hidx, cid, vol, lambda c: arrays.get(int(c)), A0, tier=1e7, min_eligible=3, **kw)


# ------------------------------------------------------------------------------------------------ the label
def test_the_label_is_the_excess_24h_return_from_the_next_open_normalised_by_the_atr():
    import features as F
    arrays, hidx, cid, vol = rows_world()
    lab = label(arrays, hidx, cid, vol)
    j, hh = 2, 120
    a = arrays[j]
    k = np.nonzero((cid == j) & (hidx == hh))[0][0]
    assert lab['r'][k] == pytest.approx(a[hh + 24, 4] / a[hh + 1, 1] - 1)                    # C(t+24) / O(t+1) - 1
    rs = [arrays[c][hh + 24, 4] / arrays[c][hh + 1, 1] - 1 for c in range(5)]
    assert lab['m'][k] == pytest.approx(np.mean(rs))                                         # the equal-weight mean of the eligible coins of THAT hour
    atr = F.rma(F.tr(a[:, 2], a[:, 3], a[:, 4]), 14)
    assert lab['atrp'][k] == pytest.approx(atr[hh] / a[hh, 4])
    assert lab['y'][k] == pytest.approx(np.clip((lab['r'][k] - lab['m'][k]) / lab['atrp'][k], -5, 5))
    ys = np.array([lab['r'][(hidx == 120) & (cid == c)][0] - lab['m'][(hidx == 120) & (cid == c)][0] for c in range(5)])
    assert abs(ys.mean()) < 1e-12                                                          # the excess returns of the eligible coins of an hour sum to zero by construction


def test_the_label_only_looks_at_bars_after_t_up_to_t_plus_24_and_at_the_same_hours_coins():
    arrays, hidx, cid, vol = rows_world()
    base = label(arrays, hidx, cid, vol)
    # (1) scramble every bar AFTER t+24 of the last hour: all earlier rows are unchanged
    late = {j: a.copy() for j, a in arrays.items()}
    for a in late.values():
        a[160 + 24 + 1:, 1:5] = 77.0
    l2 = label(late, hidx, cid, vol)
    assert np.array_equal(np.nan_to_num(l2['y'], nan=9), np.nan_to_num(base['y'], nan=9)) and np.array_equal(np.nan_to_num(l2['r'], nan=9), np.nan_to_num(base['r'], nan=9))
    # (2) scramble the bars BEFORE the entry (<= t): r and m of hour 120 do not move (only the ATR normalisation may)
    early = {j: a.copy() for j, a in arrays.items()}
    for a in early.values():
        a[:100, 1:5] *= 1.37
    l3 = label(early, hidx, cid, vol)
    sel = hidx == 120
    assert np.allclose(l3['r'][sel], base['r'][sel]) and np.allclose(l3['m'][sel], base['m'][sel])
    # (3) a change in another hour's bars that is outside [t+1, t+24] of hour 120 does not touch hour 120's label
    other = {j: a.copy() for j, a in arrays.items()}
    for a in other.values():
        a[146:, 1:5] = a[146:, 1:5] * 1.5                                                   # bars 146+: outside the window 121..144 of hour 120
    l4 = label(other, hidx, cid, vol)
    assert np.allclose(l4['y'][sel], base['y'][sel], equal_nan=True)


def test_the_benchmark_uses_eligible_rows_only_needs_enough_of_them_and_the_end_of_the_data_has_no_label():
    arrays, hidx, cid, vol = rows_world()
    vol = vol.copy()
    vol[(cid == 4)] = 1e6                                                                    # coin 4 is below the tier: it gets a label but is NOT in the benchmark
    lab = label(arrays, hidx, cid, vol)
    sel = (hidx == 120)
    rs = [arrays[c][144, 4] / arrays[c][121, 1] - 1 for c in range(5)]
    assert lab['m'][sel][0] == pytest.approx(np.mean(rs[:4])) and np.isfinite(lab['y'][sel & (cid == 4)]).all() and not lab['eligible'][sel & (cid == 4)].any()
    few = vol.copy()
    few[(cid >= 2)] = 1e6                                                                    # only 2 eligible coins < min_eligible 3: no benchmark, no labels that hour
    assert np.isnan(label(arrays, hidx, cid, few)['y']).all()
    short = {j: a[:140] for j, a in arrays.items()}                                          # hours >= 116 have no t+24 bar
    ls = RR.forward_labels(hidx, cid, vol, lambda c: short.get(int(c)), A0, tier=1e7, min_eligible=3)
    assert np.isnan(ls['y'][hidx >= 116]).all() and np.isfinite(ls['y'][(hidx < 114) & (cid < 4)]).all()
    assert np.nanmax(np.abs(label(arrays, hidx, cid, vol)['y'])) <= 5.0                      # clipped


# ------------------------------------------------------------------------------------------------ the purge and the regression
def test_the_purge_check_rejects_a_training_row_whose_label_window_reaches_the_test_fold():
    hidx = np.array([10, 50, 80, 120])
    RR.check_purge(hidx, np.array([0, 1]), 80)                                               # 50 + 24 = 74 < 80
    with pytest.raises(RuntimeError, match='purge violated'):
        RR.check_purge(hidx, np.array([0, 1, 2]), 80)                                        # 80 + 24 >= 80
    assert T.U.EMBARGO_HOURS >= RR.H_LABEL


def test_the_per_fold_regression_predicts_only_the_test_rows_out_of_sample_and_guards_the_purge(monkeypatch):
    rng = np.random.default_rng(0)
    hours, coins = 400, 12
    hidx = np.tile(np.arange(hours), coins)
    cid = np.repeat(np.arange(coins), hours)
    X = rng.normal(size=(len(hidx), 5)).astype(np.float32)
    y = (X[:, 0] + 0.3 * rng.normal(size=len(hidx))).astype(np.float32)
    folds = [(200, 300), (300, 400)]
    params = dict(objective='regression', learning_rate=0.1, num_leaves=7, min_data_in_leaf=20, verbose=-1, num_threads=1, seed=1)
    pred = RR.fit_predict_folds(X, hidx, cid, y, folds, 0, params, 30, 3, log=lambda *a: None)
    assert np.isnan(pred[hidx < 200]).all() and np.isfinite(pred[hidx >= 200]).all()
    assert np.corrcoef(pred[hidx >= 200], y[hidx >= 200])[0, 1] > 0.6
    monkeypatch.setattr(T, 'purged_train_mask', lambda h, lo, hi: np.ones(len(h), bool))     # a poisoned purge: the assertion must fire
    with pytest.raises(RuntimeError, match='purge violated'):
        RR.fit_predict_folds(X, hidx, cid, y, folds, 0, params, 30, 3, log=lambda *a: None)


# ------------------------------------------------------------------------------------------------ the evaluation arithmetic
def hand_hours():
    """Hour 0: 10 coins, prediction = rank, return r = 0.001 x rank (a perfect ranker). Hour 1: the reverse. Hour 2: only 9 coins (skipped)."""
    n = 10
    hidx = np.r_[np.zeros(n), np.ones(n), np.full(9, 2)].astype(np.int64)
    pred = np.r_[np.arange(n), np.arange(n), np.arange(9)].astype(float)
    r = np.r_[0.001 * np.arange(n), -0.001 * np.arange(n), np.zeros(9)]
    m = np.zeros(len(r))
    atrp = np.full(len(r), 0.01)
    y = r / 0.01
    return hidx, pred, y, r, m, atrp, np.ones(len(r), bool)


def test_ic_decile_k_spreads_and_the_cost_on_hand_built_hours():
    t = RR.hourly_table(*hand_hours())
    assert t['hour'].tolist() == [0, 1] and t['n'].tolist() == [10, 10]                      # the 9-coin hour is skipped
    assert t['ic_y'][0] == pytest.approx(1.0) and t['ic_y'][1] == pytest.approx(-1.0) and t['ic_ex'][0] == pytest.approx(1.0)
    assert t['dec_gross'][0] == pytest.approx(0.009 - 0.0)                                   # 1 coin per decile side: r(top) 0.009 - r(bottom) 0
    assert t['dec_net'][0] == pytest.approx(0.009 - 2 * 0.0008) and t['dec_net'][1] == pytest.approx(-0.009 - 0.0016)
    assert t['dec_net_atr'][0] == pytest.approx((0.009 - 0.0016) / 0.01)
    assert t['k1_net'][0] == pytest.approx(0.009 - 0.0016) and t['k2_net'][0] == pytest.approx((0.0085 - 0.0005) - 0.0016)
    h, p, y, r, m, a, e = hand_hours()
    e[:3] = False                                                                           # ineligible rows are not ranked: hour 0 has 7 coins left -> skipped
    assert RR.hourly_table(h, p, y, r, m, a, e)['hour'].tolist() == [1]
    p2 = p.copy()
    p2[10:12] = np.nan                                                                      # a missing prediction removes the row
    assert RR.hourly_table(h, p2, y, r, m, a, np.ones(len(r), bool))['hour'].tolist() == [0]


def table_for(net, hours_per_half=200, halves=5, noise=0.0004, seed=1):
    rng = np.random.default_rng(seed)
    hours = np.arange(halves * hours_per_half) * 24 * 7 // 4                                    # spread over days
    vals = np.concatenate([rng.normal(mu, noise, hours_per_half) for mu in net])
    n = len(hours)
    return dict(hour=hours + 0, n=np.full(n, 20), ic_y=np.full(n, 0.03), ic_ex=np.full(n, 0.02), dec_gross=vals + 0.0016, dec_net=vals, dec_net_atr=vals / 0.01, k1_net=vals, k2_net=vals)


def test_the_frozen_stop_rule_needs_a_positive_t_ge_2_and_four_of_five_half_years():
    g0 = int(__import__('calendar').timegm((2024, 7, 1, 0, 0, 0)) * 1000)
    # half-years of the table: 200 hours each -> they would all fall in one real half-year; use the real calendar spacing instead
    def stretch(t):
        t = dict(t)
        per = len(t['hour']) // 5
        t['hour'] = np.concatenate([(np.arange(per) * 8) + i * 4400 for i in range(5)])        # 4400 h ~ one half-year apart
        return t
    ok = RR.summarize(stretch(table_for([0.002, 0.002, 0.002, 0.002, 0.002])), g0)
    assert ok['verdict'].startswith('R0 PASS') and ok['criteria']['positive_halves'] == 5 and ok['dec_net']['t'] >= 2
    four = RR.summarize(stretch(table_for([0.002, -0.001, 0.002, 0.002, 0.002])), g0)          # 4 of 5 positive, overall mean > 0
    assert four['criteria']['positive_halves'] == 4 and four['verdict'].startswith('R0 PASS')
    three = RR.summarize(stretch(table_for([0.002, -0.001, 0.002, -0.001, 0.002])), g0)
    assert three['criteria']['positive_halves'] == 3 and three['verdict'].startswith('R0 STOP') and 'only 3 of 5 half-years' in three['verdict']
    noisy = RR.summarize(stretch(table_for([0.0000, 0.0000, 0.0000, 0.0001, 0.0001], noise=0.02)), g0)      # tiny mean, huge noise: t < 2
    assert noisy['verdict'].startswith('R0 STOP') and 'day-block t >= 2' in noisy['verdict']
    empty = RR.summarize(dict(hour=np.array([]), n=np.array([])), g0)
    assert empty['verdict'].startswith('R0 STOP') and 'no evaluable hours' in empty['verdict']
    assert RR._need_pos(5) == 4 and RR._need_pos(3) == 2 and RR._need_pos(1) == 1


def test_day_blocks_use_the_utc_day_as_the_unit_and_the_report_and_csv_are_well_formed():
    hours = np.arange(48)
    v = np.r_[np.full(24, 1.0), np.full(24, 3.0)]
    d = RR.day_block(hours, v)
    assert d['mean'] == pytest.approx(2.0) and d['days'] == 2 and d['se'] == pytest.approx(1.0) and d['t'] == pytest.approx(2.0)
    g0 = A0
    s = RR.summarize(table_for([0.002] * 5), g0)
    txt = RR.format_report(s, 'label info')
    assert 'R0 FEASIBILITY' in txt and 'NET decile spread (the gate)' in txt and 'STOP RULE' in txt and 'top-1 minus bottom-1' in txt and 'overlap' in txt
    lines = list(RR.csv_lines(table_for([0.002] * 5), g0))
    assert lines[0].startswith('hour_index,time_utc,n,ic_y') and len(lines) == 1001


# ------------------------------------------------------------------------------------------------ stage L + the job mode
def test_stage_l_runs_end_to_end_and_stops_on_a_wrong_control(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_L(cfg)
    assert not os.path.exists(T.P(cfg, 'rel_report.txt'))
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    orig_fl = RR.forward_labels
    monkeypatch.setattr(RR, 'forward_labels', lambda hidx, cid, vol, loader, grid0, tier=None, **k: orig_fl(hidx, cid, vol, loader, grid0, 0.0, min_eligible=3))      # the 6-coin synthetic build
    monkeypatch.setattr(RR, 'MIN_ELIGIBLE', 3)
    capsys.readouterr()
    r = T.stage_L(cfg)
    out = capsys.readouterr().out
    assert 'INTEGRITY 2 (control)' in out and 'INTEGRITY L (relative label)' in out and '-> FAILED' not in out and 'R0 FEASIBILITY' in out and ('R0 PASS' in out or 'R0 STOP' in out)
    rep = open(T.P(cfg, 'rel_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 2') and 'STOP RULE' in rep
    rows = open(T.P(cfg, 'rel_hourly.csv'), encoding='utf-8').read().splitlines()
    assert rows[0].startswith('hour_index,') and len(rows) == r['hours'] + 1
    js = json.load(open(T.P(cfg, 'rel_results.json')))
    assert js['hours'] == r['hours'] and js['verdict'] == r['verdict'] and T.STAGE_NAMES['L'] == 'rel' and T.STAGES[-1] == 'F'


def test_job_mode_rel_is_a_one_way_switch_and_needs_a_finished_build(monkeypatch, tmp_path, capsys):
    calls = []
    for nm in ('rel', 'conc', 'sigdump'):
        monkeypatch.setattr(T, 'run_' + nm, (lambda n: lambda wd=None: calls.append(n) or 0)(nm))
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    for mode in ('rel', 'conc', 'sigdump'):
        monkeypatch.setenv('JOB_MODE', mode)
        assert T.main(['--mode', 'full']) == 0
    assert calls == ['rel', 'conc', 'sigdump']
    monkeypatch.setenv('JOB_MODE', 'relative')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.undo()
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_rel(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_rel(str(tmp_path)) == 2 and 'REL NOT RUN' in capsys.readouterr().out


def test_the_module_has_no_bot_network_or_order_code():
    src = open(RR.__file__, encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import requests', 'urllib', 'new_order', 'import telegram'):
        assert bad not in src, bad


# ------------------------------------------------------------------------------------------------ review additions
def test_ties_share_their_average_rank_and_a_constant_prediction_has_no_ic_and_no_order_bias():
    assert RR._rank([1, 2, 2, 3]).tolist() == [1.0, 2.5, 2.5, 4.0]
    n = 12
    h = np.zeros(n, np.int64)
    flat = RR.hourly_table(h, np.zeros(n), np.arange(n, dtype=float), 0.001 * np.arange(n), np.zeros(n), np.full(n, 0.01), np.ones(n, bool))
    assert np.isnan(flat['ic_y'][0]) and np.isnan(flat['ic_ex'][0])                     # a constant prediction ranks nothing


def test_the_gate_reports_the_hour_mean_and_the_block_mean_and_the_sensitivity_and_hours_per_half():
    hours = np.arange(72)                                                                 # blocks of 24 h: 24, 24, 24 hours
    v = np.r_[np.full(24, 1.0), np.full(24, 1.0), np.full(24, -1.0)]
    d = RR.day_block(hours, v)
    assert d['mean'] == pytest.approx(1 / 3) and d['mean_day'] == pytest.approx(1 / 3) and d['days'] == 3
    uneven = RR.day_block(np.r_[np.arange(2), np.arange(24, 72)], np.r_[[5.0, 5.0], np.full(48, -1.0)])    # a 2-hour stub block: the hour mean and the block mean differ
    assert uneven['mean'] < 0 and uneven['mean_day'] > uneven['mean'] and uneven['days'] == 3
    s = RR.summarize(table_for([0.002] * 5), A0)
    assert sum(s['hours_per_half'].values()) == 1000 and 't_2day_sensitivity' in s['dec_net'] and s['dec_net']['mean_day'] == pytest.approx(s['dec_net']['mean'], rel=0.05)
    txt = RR.format_report(s, 'x')
    assert 'hours per half-year' in txt and 'sensitivity (report only)' in txt and 'mean of the 24 h blocks' in txt
