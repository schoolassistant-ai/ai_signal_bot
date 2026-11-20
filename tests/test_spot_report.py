"""spot_report: funding from the archive only, the funding arithmetic, rolling-start risk, the exploratory SL variants and the batch on a synthetic world. No network (every download is faked)."""
import numpy as np
import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
import spot_report as SRp
from test_monthly_job import (cfg_for, loader_for, small_leaves, world)  # noqa: F401  (fixtures + helpers of the main suite)

H = 3_600_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


# ------------------------------------------------------------------------------------------------ funding
def test_the_funding_csv_parser_handles_the_header_and_microseconds():
    raw = b'calc_time,funding_interval_hours,last_funding_rate\n1700000000000,8,0.0001\n1700028800000,8,-0.00005\n'
    a = SRp.parse_funding_csv(raw)
    assert a.shape == (2, 2) and a[0, 0] == 1_700_000_000_000 and a[1, 1] == pytest.approx(-0.00005)
    assert SRp.parse_funding_csv(b'1700000000000000,8,0.0002\n')[0, 0] == 1_700_000_000_000                    # microseconds
    assert SRp.parse_funding_csv(b'garbage\n').shape == (0, 2)


def test_a_funding_month_needs_its_checksum_and_a_missing_file_is_none(monkeypatch):
    import hashlib
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('x.csv', 'calc_time,funding_interval_hours,last_funding_rate\n1700000000000,8,0.0001\n')
    zbytes = buf.getvalue()
    good = hashlib.sha256(zbytes).hexdigest() + '  x.zip'
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: zbytes if not url.endswith('.CHECKSUM') else good.encode())
    assert SRp.fetch_funding_month('XUSDT', '2026-01').shape == (1, 2)
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: zbytes if not url.endswith('.CHECKSUM') else (('0' * 64) + '  x.zip').encode())
    with pytest.raises(ValueError):
        SRp.fetch_funding_month('XUSDT', '2026-01')                                                       # a checksum mismatch is never used
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: zbytes if not url.endswith('.CHECKSUM') else None)
    with pytest.raises(ValueError, match='checksum'):
        SRp.fetch_funding_month('XUSDT', '2026-01')
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)
    assert SRp.fetch_funding_month('XUSDT', '2026-01') is None
    assert SRp.funding_url('BTCUSDT', '2026-01').endswith('/data/futures/um/monthly/fundingRate/BTCUSDT/BTCUSDT-fundingRate-2026-01.zip')


def test_load_funding_caches_atomically_refetches_a_corrupt_file_and_never_uses_rest(tmp_path, monkeypatch):
    import calendar
    import time as _t
    calls = []

    def fetch(sym, ym):
        calls.append(ym)
        if ym == '2026-03':
            return None                                                                   # not published
        t0 = calendar.timegm(_t.strptime(ym + '-01', '%Y-%m-%d')) * 1000
        return np.column_stack([t0 + np.arange(3) * 8 * H, np.full(3, 0.0001)])
    monkeypatch.setattr(SRp, 'fetch_funding_month', fetch)
    start = calendar.timegm((2026, 1, 1, 0, 0, 0)) * 1000
    end = calendar.timegm((2026, 3, 20, 0, 0, 0)) * 1000
    a = SRp.load_funding('XUSDT', str(tmp_path), start, end)
    assert len(a) == 6 and np.all(np.diff(a[:, 0]) > 0) and calls == ['2026-01', '2026-02', '2026-03']
    calls.clear()
    SRp.load_funding('XUSDT', str(tmp_path), start, end)
    assert calls == ['2026-03']                                                           # months 01 / 02 are cached; the unpublished recent month is asked again, not marked missing
    open(str(tmp_path / 'XUSDT' / '2026-01.npy'), 'wb').write(b'half a file')
    calls.clear()
    assert len(SRp.load_funding('XUSDT', str(tmp_path), start, end)) == 6 and '2026-01' in calls         # corrupt cache: refetched, never trusted
    import os
    assert not [f for f in os.listdir(str(tmp_path / 'XUSDT')) if f.endswith('.part')]
    src = open(SRp.__file__, encoding='utf-8').read()
    assert 'fapi' not in src and 'api.binance' not in src and 'fundingRate?' not in src               # archive only, no REST


def test_funding_arithmetic_long_pays_short_receives_and_the_path_follows():
    ev = np.column_stack([[8 * H, 16 * H, 40 * H], [0.0001, 0.0002, 0.0003]])
    te, e, risk = 0, 100.0, 2.0
    path = [0.1] * 23 + [0.5]                                                              # a 24-bar hold: events at 8h and 16h inside, 40h outside
    R, p2, cost = SRp.funding_adjust(0.5, path, 1, e, risk, te, ev)
    assert cost == pytest.approx(1 * 100 / 2 * 0.0003) and R == pytest.approx(0.5 - 0.015) and p2[0] == pytest.approx(0.1) and p2[7] == pytest.approx(0.1 - 0.005) and p2[-1] == pytest.approx(R)
    Rs, ps, costs = SRp.funding_adjust(0.5, path, -1, e, risk, te, ev)
    assert costs == pytest.approx(-0.015) and Rs == pytest.approx(0.515)                  # the short RECEIVES the positive rate
    assert SRp.funding_adjust(0.5, path, 1, e, risk, te, np.zeros((0, 2)))[2] == 0.0 and SRp.funding_adjust(0.5, [], 1, e, risk, te, ev)[2] == 0.0
    # an event exactly at entry is not charged (the position opens after it); one exactly at the last bar close is
    ev2 = np.column_stack([[0, 24 * H], [0.001, 0.001]])
    assert SRp.funding_adjust(0.0, path, 1, e, risk, te, ev2)[2] == pytest.approx(100 / 2 * 0.001)


# ------------------------------------------------------------------------------------------------ the curves and rolling starts
def test_the_multi_risk_curves_equal_the_single_curve_of_the_decision_table():
    rng = np.random.default_rng(3)
    n = 40
    h = np.sort(rng.integers(0, 300, n)).astype(np.int64)
    hold = rng.integers(2, 30, n).astype(np.int64)
    paths = [list(np.cumsum(rng.normal(0, 0.4, k)))[:-1] + [float(rng.normal(0, 1.0))] for k in hold]
    R = np.array([p[-1] for p in paths])
    w = np.where(np.arange(n) % 4 == 0, 0.5, 1.0)
    risks = (0.0025, 0.01)
    for weight in (None, w):
        t0, curves = SRp.mtm_curves(h, hold, R, paths, risks, weight)
        for r in risks:
            t0b, eq = M.mtm_curve(h, hold, R, paths, r, weight)
            assert t0 == t0b and np.allclose(curves[r], eq, rtol=0, atol=1e-12)


def test_rolling_starts_on_a_hand_built_series_of_losers():
    n = 95
    h = np.arange(n) * 10
    sig = dict(h=h, cid=np.arange(n), side=np.ones(n, int), score=np.ones(n))
    sim = dict(R=np.full(n, -1.0), hold=np.full(n, 5), path=[[-0.1, -0.1, -0.1, -0.1, -1.0] for _ in range(n)])
    r = SRp.rolling_start_risk(sig, sim, (0.01,), 1_700_000_000_000, 0, 950, horizon_h=300, step_h=200)
    assert r['starts'] == {'6m': 4, 'to_end': 5}
    c = r['cells']
    assert c['6m|c2_on|1%']['stop_share'] == 100.0 and c['6m|c2_on|1%']['starts'] == 4                # 30 losers in a row: 0.99^30 = 0.74 < 0.85
    assert c['to_end|c2_on|1%']['stop_share'] == pytest.approx(80.0)                                  # starts 0..600 fire; the start at 800 has 15 losers left = 0.86 (> 0.85)
    assert c['to_end|c2_on|1%']['worst_min_equity_pct'] < -30 and c['to_end|c2_on|1%']['median_return_pct'] < -20
    assert c['6m|c2_off|1%']['stop_share'] == 100.0                                                   # no 4th concurrent same-direction trade here: c2 changes nothing
    lines = SRp.fmt_rolling('TP1', r, (0.01,))
    assert 'stop fires in 100.0 % of 4 starts' in '\n'.join(lines) and 'to the end of the span' in '\n'.join(lines)


# ------------------------------------------------------------------------------------------------ the batch on a synthetic world
def test_the_batch_runs_every_part_and_agrees_with_the_decision_table(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)

    def fake_funding(symbols, cache, start, end, log=print):
        t = np.arange(start, end, 8 * H, dtype=np.float64)
        return {s: np.column_stack([t, np.full(len(t), 0.0001)]) for s in symbols}
    out, text = SRp.run_batch2(D, world['raw'], world['grid0'], span_h, folds, str(tmp_path), M.TIER_USD, log=lambda *a: None, loader=fake_funding)
    assert set(out) == {'funding', 'rolling', 'sl_variants', 'cap_compare', 'margin_caps'}
    table = M.decision_table(D, world['raw'], world['grid0'], span_h)
    for p in SRp.PLANS:
        base = out['funding']['plans'][p]['without_funding']['cells']['c2_on|1%']
        assert base['maxdd_mtm_pct'] == table['plans'][p]['cells']['c2_on|1%']['maxdd_mtm_pct'] and base['return_pct'] == table['plans'][p]['cells']['c2_on|1%']['return_pct']      # same numbers as the decision table
        assert out['funding']['plans'][p]['mean_funding_cost_R_per_trade'] != 0.0
        assert p in out['rolling'] and set(out['rolling'][p]['starts']) == {'6m', 'to_end'}
        assert out['sl_variants'][p]['cells']['c2_on|0.25%'] == out['funding']['plans'][p]['without_funding']['cells']['c2_on|0.25%']
    assert set(out['sl_variants']) == set(SRp.PLANS) | {f'{s} {t}' for s in ('s1', 's3', 's5', 's6') for t in ('pess', 'opt')}
    for s in ('s1', 's3', 's5', 's6'):
        assert out['sl_variants'][f'{s} pess']['n'] > 0 and set(out['sl_variants'][f'{s} opt']['cells']) == {f'{c}|{r}%' for c in ('c2_on', 'c2_off') for r in ('0.25', '0.35')}
    assert 'EXPLORATORY, NOT PRE-REGISTERED' in text and 'FUNDING (descriptive' in text and 'ROLLING-START RISK' in text and 's6 = NEW' in text
    assert out['funding']['coins_with_funding'] == out['funding']['coins']


def test_a_failing_part_does_not_stop_the_others(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)

    def broken(*a, **k):
        raise RuntimeError('archive host unreachable')
    out, text = SRp.run_batch2(D, world['raw'], world['grid0'], span_h, folds, str(tmp_path), M.TIER_USD, log=lambda *a: None, loader=broken)
    assert 'funding' not in out and 'FUNDING (descriptive): NOT AVAILABLE (RuntimeError: archive host unreachable)' in text and {'rolling', 'sl_variants'} <= set(out)


def test_cap_10_next_to_cap_5_for_tp2_and_cap_5_is_unchanged(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    out, text = SRp.run_batch2(D, world['raw'], world['grid0'], span_h, folds, str(tmp_path), M.TIER_USD, log=lambda *a: None, loader=lambda syms, c, s, e, log=print: {x: np.zeros((0, 2)) for x in syms})
    cc = out['cap_compare']
    assert cc['plan'] == 'TP2' and set(cc['decision']) == {5, 10} and set(cc['rolling']) == {5, 10}
    keys = {f'{c}|{r}%' for c in ('c2_on', 'c2_off') for r in ('0.25', '0.35', '0.5')}
    assert set(cc['decision'][5]['cells']) == keys == set(cc['decision'][10]['cells'])
    table = M.decision_table(D, world['raw'], world['grid0'], span_h)['plans']['TP2']
    for k in keys:                                                                   # cap 5 is exactly the decision table / the rolling block
        assert cc['decision'][5]['cells'][k]['maxdd_mtm_pct'] == table['cells'][k]['maxdd_mtm_pct'] and cc['decision'][5]['cells'][k]['return_pct'] == table['cells'][k]['return_pct']
    assert cc['decision'][5]['n'] == table['n'] and cc['decision'][10]['n'] >= cc['decision'][5]['n']
    for k, v in cc['rolling'][5]['cells'].items():
        assert out['rolling']['TP2']['cells'][k] == v
    assert 'CAP 5 vs CAP 10' in text and 'TP2 cap 10' in text and 'plan TP2 cap 10' in text


def test_the_portfolio_cap_is_what_the_cap_argument_says():
    h = np.zeros(8, np.int64)
    sig = dict(h=h, cid=np.arange(8), side=np.ones(8, int), score=np.arange(8, 0, -1.0), te=np.zeros(8, np.int64), e=np.ones(8), risk=np.ones(8))
    sim = dict(R=np.full(8, 0.5), hold=np.full(8, 20), path=[[0.1] * 19 + [0.5] for _ in range(8)])
    assert SRp.plan_cells(sig, sim, (0.01,), 1_700_000_000_000)['n'] == 5
    assert SRp.plan_cells(sig, sim, (0.01,), 1_700_000_000_000, cap=10)['n'] == 8
    assert SRp.plan_cells(sig, sim, (0.01,), 1_700_000_000_000, cap=10)['c2_half_size_trades'] == 5       # 4th..8th same-direction trade at half size


# ------------------------------------------------------------------------------------------------ the bot's money caps at cap 10
def _book(n, e=100.0, risk=2.0, hold=30):
    sig = dict(h=np.zeros(n, np.int64), cid=np.arange(n), side=np.ones(n, int), score=np.arange(n, 0, -1.0), te=np.zeros(n, np.int64), e=np.full(n, e), risk=np.full(n, risk))
    sim = dict(R=np.full(n, 0.5), hold=np.full(n, hold), path=[[0.1] * (hold - 1) + [0.5] for _ in range(n)])
    return sig, sim


def test_margin_cap_blocks_the_positions_above_the_margin_limit_and_the_notional_cap_comes_first():
    # risk 1 % of 305 = 3.05 $ ; 1R = 2 on a price of 100 -> notional 152.5 $, margin 15.25 $ at 10x: 13 positions fit under 200 $, the 14th would not
    sig, sim = _book(12)
    r = SRp.margin_cap_model(sig, sim, 0.01, cap=10)
    assert r['n'] == 10 and r['blocked_pct'] == 0.0 and r['median_notional_usd'] == pytest.approx(152.5) and r['max_open'] == 10 and r['n_6_to_10'] == 5
    r = SRp.margin_cap_model(sig, sim, 0.01, cap=10, max_margin=76.0)                    # room for 4 x 15.25 = 61 $: the 5th (76.25 $ > 76 $) and every later one are blocked
    assert r['blocked_margin_pct'] == pytest.approx(60.0) and r['blocked_notional_pct'] == 0.0 and r['max_open'] == 5
    assert r['n_6_to_10'] == 0 and r['blocked_6_to_10_pct'] is None and r['blocked_1_to_5_pct'] == pytest.approx(60.0)       # a blocked trade opens nothing: it never reaches the 6th position
    r = SRp.margin_cap_model(sig, sim, 0.01, cap=10, max_margin=15.25 * 5 + 0.01)         # five fit; the 6th arrives as the 6th position and is blocked, as are the rest
    assert r['n_6_to_10'] == 5 and r['blocked_6_to_10_pct'] == 100.0 and r['blocked_1_to_5_pct'] == 0.0
    big = SRp.margin_cap_model(sig, sim, 0.02, cap=10)                                    # notional 305 $ > 300 $: every trade is blocked by the notional cap, none by the margin cap
    assert big['blocked_pct'] == 100.0 and big['blocked_notional_pct'] == 100.0 and big['blocked_margin_pct'] == 0.0
    half = SRp.margin_cap_model(sig, sim, 0.02, cap=10, c2=True)                           # c2: the 4th.. trade has half size (152.5 $): only the first three are over the notional cap
    assert half['blocked_notional_pct'] == pytest.approx(30.0)


# ------------------------------------------------------------------------------------------------ the stability windows
def test_stability_windows_are_reproducible_and_report_median_min_max(world, tmp_path):
    import monthly_job as MJ
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    res, info, span_h, folds = M.wf_run(D, world['grid0'], cfg, lambda *a: None)
    base = D['wf_signals']
    calls = []

    def wf_fn(shift_h):
        calls.append(shift_h)
        return MJ.wf_shifted(D, cfg, shift_h)
    r = SRp.run_stability(D, world['raw'], world['grid0'], wf_fn, M.TIER_USD, base, n_windows=3, step_h=72, log=lambda *a: None)
    assert calls == [0, 72, 144] and r['reproduced'] is True                                # window 0 = the main run, bit for bit
    assert D['wf_signals'] is base                                                           # the main run's signals are untouched
    assert r['windows'][0]['overlap_vs_w0'] == 1.0 and r['windows'][1]['overlap_vs_w0'] is not None
    assert r['windows'][1]['folds'] <= r['windows'][0]['folds'] and r['windows'][0]['cells'].keys() == r['windows'][2]['cells'].keys()
    assert len(r['windows'][0]['cells']) == 3 * 2 * 2                                        # plans x caps x risks
    key = 'TP2|cap5|0.25%'
    vals = [w['cells'][key]['mean_R'] for w in r['windows']]
    assert r['agg'][key]['mean_R'] == (float(np.median(vals)), min(vals), max(vals))
    # window 0 cap 5 equals the decision table
    t = M.decision_table(D, world['raw'], world['grid0'], span_h)['plans']['TP2']['cells']['c2_off|0.25%']
    assert r['windows'][0]['cells'][key]['maxdd_mtm_pct'] == t['maxdd_mtm_pct']
    txt = chr(10).join(SRp.fmt_stability(r, 2))
    assert 'STABILITY OVER SHIFTED WINDOWS' in txt and 'IDENTICAL' in txt and 'TP3' in txt and 'cap10' in txt
    # a second shifted run gives the same numbers (pinned)
    r2 = SRp.run_stability(D, world['raw'], world['grid0'], wf_fn, M.TIER_USD, base, n_windows=3, step_h=72, log=lambda *a: None)
    assert [w['cells'] for w in r2['windows']] == [w['cells'] for w in r['windows']]


def test_the_stability_stage_is_off_by_default_and_the_cfg_key_reads_the_env():
    import monthly_job as MJ
    assert MJ.make_cfg(env={})['stability_windows'] == 8 and MJ.make_cfg(env={'MONTHLY_STABILITY_WINDOWS': '0'})['stability_windows'] == 0


def test_report_only_runs_the_stability_stage_when_enabled_and_a_failure_is_isolated(world, tmp_path, monkeypatch):
    from test_monthly_job import FakeS3
    said = []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, report_only=True, stability_windows=2)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r['status'] == 'report_only' and [g['stage'] for g in r['g5']][-2:] == ['batch2', 'stability'] and r['batch2']['stability']['reproduced'] is True
    assert 'STABILITY OVER SHIFTED WINDOWS' in said[-1] and 'BOT MONEY CAPS' in said[-1]
    monkeypatch.setattr(SRp, 'run_stability', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    said.clear()
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r['status'] == 'report_only' and 'STABILITY OVER SHIFTED WINDOWS (descriptive): NOT AVAILABLE (RuntimeError: boom)' in said[-1]
