"""posfilter.py (I-020 study) and the monthly_job stage: synthetic windows only, no network, no model. brain.build_window is replaced by a generator of synthetic control windows."""
import calendar
import os

import numpy as np
import pytest

import brain as BR
import derivs as DV
import futarchive as FA
import monthly_job as MJ
import posfilter as PF
import pseries_research as PS
import s1rm1_research as S1
import spot_report as SRp
from test_monthly_job import (cfg_for, small_leaves, world)  # noqa: F401  (fixtures of the main suite)

H = 3_600_000
GRID0 = calendar.timegm((2025, 1, 1, 0, 0, 0)) * 1000
N_H = 24 * 420
NC = 12


class Ctx(dict):
    pass


def synth_window(seed, covered_until=None, planted=True):
    """A control window: candidate signals every hour on random coins, net R with a planted penalty on the top-oi24 tercile (so P1 should improve), funding cost > 0 on longs."""
    rng = np.random.default_rng(seed)
    hs, cs, sd, sc, oi, tk, pr = [], [], [], [], [], [], []
    for h in range(0, N_H - 30, 1):
        for j in rng.choice(NC, size=3, replace=False):
            hs.append(h)
            cs.append(j)
    h, cid = np.array(hs), np.array(cs)
    n = len(h)
    side = rng.choice([-1, 1], size=n)
    score = rng.uniform(0.01, 1.0, n)
    f_oi, f_tk, f_pr = rng.normal(size=n), rng.normal(size=n), rng.normal(size=n)
    hold = rng.integers(2, 7, size=n)
    gross = rng.normal(0.05, 1.0, n) - (0.6 * (f_oi > 0.43) if planted else 0.0)
    cost = np.where(side == 1, 0.02, -0.01) * hold / 4.0
    te = GRID0 + (h + 1) * H
    covered_until = N_H if covered_until is None else covered_until
    sig = dict(h=h, cid=cid, side=side, score=score, score_abs=score, te=te, e=np.ones(n), risk=np.ones(n), fok=np.ones(n, bool), fvol=rng.uniform(1e6, 1e8, n),
               fund_covered=(h + hold) < covered_until, fund_on=True)
    def sim(R):
        return dict(R=R.copy(), hold=hold.copy(), path=[np.linspace(0, R[i], hold[i] + 1) for i in range(n)])
    base = sim(gross - cost)
    base['R_nofund'], base['fund_cost'] = gross.copy(), cost.copy()
    base['path_nofund'] = [np.linspace(0, gross[i], hold[i] + 1) for i in range(n)]
    stress = sim(gross - cost - 0.03)
    stress['R_nofund'], stress['fund_cost'] = gross - 0.03, cost.copy()
    stress['path_nofund'] = base['path_nofund']
    sims = {'base': (sig, base), 'stress': (sig, stress)}
    books = {a: PS.variant(sig, sims[a][1], mask=sig['fok'], score=sig['score_abs']) for a in sims}
    feats = dict(oi24=f_oi, tk24=f_tk, prem=f_pr)
    return dict(sims=sims, books=books, fk=[(0, 2800), (2800, 5600), (5600, 8400), (8400, N_H)], keep={}), feats


@pytest.fixture
def study(monkeypatch):
    state = {}

    def build(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf, fut, step_h):
        c, feats = synth_window(1000 * sd + k, **state.get('kw', {}))
        state['feats'] = feats
        return c
    monkeypatch.setattr(BR, 'build_window', build)

    def sigf(panel, ctx, sA, plain_only=False):
        f = {k: v.copy() for k, v in state['feats'].items()}
        for k in f:
            f[k][np.asarray(sA['h']) < 24 * 40] = np.nan                  # no derivatives archive for the first 40 days
            if state.get('nan'):
                f[k][:] = np.nan
            if plain_only:
                f[k][::2] = np.nan
        return f
    monkeypatch.setattr(PF, 'sig_features', sigf)
    state['panel'] = dict(cov=dict(coins=NC, coins_with_data=NC, metrics_days_found=1, metrics_days_wanted=1, alt_share=0.05))
    state['D'] = dict(coins=[f'C{i}' for i in range(NC)])
    return state


def run(study, n_windows=2, **kw):
    return PF.run_study(study['D'], {}, {}, GRID0, [], 0, 0.03, None, None, n_windows, 3, (7, 11, 13), study['panel'], 0, log=lambda *_: None, **kw)


def test_report_structure_order_and_planted_effect(study):
    L, res = run(study)
    txt = '\n'.join(L)
    assert 'frozen 2026-12-27' in L[0] and txt.index('MINIMUM DETECTABLE EFFECT') < txt.index('== P1 OPEN INTEREST')
    assert 'SEGMENT: 2025-03-01' in txt                                            # Jan / Feb are < 80 % covered: the segment starts at March
    assert res['windows_done'] == 6 and set(res['verdict']) == {'P1', 'P2', 'P3'}
    for key in ('removed control trades per month by side', 'removed trades in December 2026', 'removed by coin volume tier', 'funding cost of the removed trades vs the kept ones',
                '(1000x) contract: 5.0 %', 'decision-time check: 0 of', 'plain-contract-only sensitivity', 'MIRROR', 'WITHOUT THE LAST 6 MONTHS', 'criteria:', 'Holm: brain.holm_month over THIS study'):
        assert key in txt, key
    assert 'ix gross (before funding) paired diff >= 0' in txt and 'VERDICT: IMPROVEMENT' in txt
    p1 = [x for x in L if x.startswith('  base:')][0]
    assert 'paired net diff 0.' in p1 or 'paired net diff -' in p1


def test_p1_removes_the_planted_bad_trades_and_the_net_diff_is_positive(study):
    c, feats = synth_window(7)
    fok = np.asarray(c['sims']['base'][0]['fok'], bool)
    fold = PF.fold_of(c['sims']['base'][0]['h'], c['fk'])
    rm = DV.remove_mask('P1', feats, c['sims']['base'][0]['side'], fold)
    assert rm.any() and not rm[fold == 0].any()                                    # fold 0 has no earlier fold: unfiltered
    net, gross = PF.make_books(c['sims']['base'][0], c['sims']['base'][1], fok & ~rm)
    assert len(net['tk']) == len(gross['tk']) and np.array_equal(net['tk'], gross['tk'])
    assert PF.mean_diff(net, c['books']['base']) > 0.05
    assert np.allclose(gross['sim']['R'] - net['sim']['R'], c['sims']['base'][1]['fund_cost'][fok & ~rm])


def test_segment_keeps_only_funding_covered_trades_in_range(study):
    c, _f = synth_window(3, covered_until=N_H - 24 * 100)
    b = c['books']['base']
    s = PF.seg(b, 24 * 90, N_H - 24 * 50)
    h = b['sig']['h'][s['tk']]
    assert h.min() >= 24 * 90 and h.max() < N_H - 24 * 50
    assert b['sig']['fund_covered'][s['tk']].all() and len(s['tk']) < len(PF.seg(b, 24 * 90, N_H - 24 * 50 + 10 ** 6)['tk']) + 1


def test_not_testable_when_the_funding_covered_segment_is_short(study):
    study['kw'] = dict(covered_until=24 * 40 + 24 * 90 + 24 * 31)                # covered trades end ~ 90 days after March 1 minus: < 120 days
    L, res = run(study)
    assert 'NOT TESTABLE: the funding-covered segment is' in '\n'.join(L) and res['verdict'] == {} and res['windows_done'] == 0


def test_not_testable_without_coverage(study):
    study['nan'] = True
    L, res = run(study)
    assert 'NOT TESTABLE: no month has >= 80 % coverage' in '\n'.join(L) and res['verdict'] == {}


def test_time_guard_gives_not_completed(study):
    L, res = run(study, time_limit_s=1e-9)
    assert 'NOT COMPLETED' in '\n'.join(L) and res['windows_done'] == 1 and res['verdict'] == {}


def test_a_simulation_without_funding_stops(study, monkeypatch):
    def build(k, sd, ctx, D, raw, grid0_ms, tier_usd, stress, wf, fut, step_h):
        c, feats = synth_window(1)
        for a in c['sims']:
            c['sims'][a][0].pop('fund_covered', None)
        study['feats'] = feats
        return c
    monkeypatch.setattr(BR, 'build_window', build)
    with pytest.raises(PF.PosStop):
        run(study)
    c, _f = synth_window(1)
    mA = dict(c['sims']['base'][1])
    mA.pop('R_nofund')
    with pytest.raises(PF.PosStop):
        PF.make_books(c['sims']['base'][0], mA, np.ones(len(mA['R']), bool))


def test_mde_is_printed_from_the_control_only_and_flags_the_margin(study):
    L, _res = run(study)
    line = [x for x in L if x.startswith('MINIMUM DETECTABLE EFFECT')][0]
    assert 'control mean net R' in line and 'MDE = 2 x sqrt(2) x SE' in line and ('UNDERPOWERED FOR THE MARGIN' in line) == (float(line.split('MDE = 2 x sqrt(2) x SE = ')[1].split(' ')[0]) > PF.MARGIN)
    h = np.arange(0, 24 * 300)
    R = np.random.default_rng(0).normal(0, 1, len(h))
    se = PF.block_se(h, R, len(h))
    assert 0.008 < se < 0.02 and PF.block_se(h[:1], R[:1], 1) is None


def test_edge_hook_lines_are_appended(study):
    L, _res = run(study, edge_hook=lambda c: ['EDGE STRATA marker'])
    assert L[-1] == 'EDGE STRATA marker'


# ------------------------------------------------------------------------------------------------ the panel and the stage
D0 = calendar.timegm((2026, 12, 1, 0, 0, 0)) * 1000
DAY = 86_400_000


def _stamp(ms):
    return np.datetime64(int(ms // 1000), 's').astype(str).replace('T', ' ')


def _put(cache, key, zbytes):
    import hashlib
    p = FA._local(cache, key)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(zbytes)
    with open(p + '.sha256', 'w') as f:
        f.write(hashlib.sha256(zbytes).hexdigest())


def _zip(name, data):
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr(name, data)
    return b.getvalue()


def test_row_panel_is_the_derivs_value_at_the_entry_bar_open(tmp_path):
    cache = str(tmp_path / 'fa')
    head = 'create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio'
    for d in (D0, D0 + DAY):
        rows = [(d + k * 300_000, 100.0 + (d + k * 300_000 - D0) / H, 3.0) for k in range(288)]
        csv = (head + '\n' + '\n'.join(f'{_stamp(t)},X,{oi},0,1,1,1,{r}' for t, oi, r in rows) + '\n').encode()
        _put(cache, FA.path('metrics', 'AAAUSDT', _stamp(d)[:10]), _zip('m.csv', csv))
    # grid0 = D0; rows at hours 30 and 31 of coin AAA; coin BBB has no contract
    D = dict(coins=['AAA', 'BBB'], cid=np.array([0, 0, 1]), hidx=np.array([30, 31, 30]))
    panel = PF.row_panel(D, {'AAA': ['AAAUSDT'], 'BBB': []}, cache, D0, 0, log=lambda *_: None)
    T = D0 + 31 * H                                                              # the entry bar of hour 30 opens at grid0 + 31 h
    now = ((T - 300_000 - D0) // 300_000) * 300_000
    old = ((T - DAY - 300_000 - D0) // 300_000) * 300_000
    assert panel['feat']['oi24'][0] == pytest.approx((100 + now / H) / (100 + old / H) - 1)
    assert panel['feat']['tk24'][0] == pytest.approx(0.5)
    assert np.isnan(panel['feat']['oi24'][2]) and panel['src']['oi24'][2] == -1 and panel['src']['oi24'][0] == 0
    assert 'src' not in panel['cov'] and panel['cov']['coins'] == 1


def test_sig_features_lookup_and_plain_only(tmp_path):
    n = 4
    panel = dict(feat={k: np.array([1.0, 2.0, 3.0, 4.0]) for k in DV.MEASURES}, src={k: np.array([0, 1, 0, -1], dtype=np.int8) for k in DV.MEASURES}, cov={})
    rowmat = np.full((2, 10), -1, np.int64)
    rowmat[0, 3], rowmat[0, 4], rowmat[1, 3], rowmat[1, 5] = 0, 1, 2, 3
    ctx = dict(rowmat=rowmat)
    sA = dict(cid=np.array([0, 0, 1, 1, 0]), h=np.array([3, 4, 3, 5, 9]), fok=np.array([True, True, True, False, True]))
    f = PF.__dict__['sig_features'](panel, ctx, sA)
    assert np.allclose(f['oi24'][:3], [1, 2, 3]) and np.isnan(f['oi24'][3]) and np.isnan(f['oi24'][4])     # not a candidate (fok False) / no row
    fp = PF.sig_features(panel, ctx, sA, plain_only=True)
    assert fp['oi24'][0] == 1 and np.isnan(fp['oi24'][1]) and fp['oi24'][2] == 3


def test_funding_events_reads_the_cache_only_and_uses_the_plain_contract_first(tmp_path):
    cache = str(tmp_path / 'fa')
    csv = 'calc_time,funding_interval_hours,last_funding_rate\n' + '\n'.join(f'{D0 + k * 8 * H},8,{0.0001 * (k + 1)}' for k in range(5)) + '\n'
    _put(cache, FA.path('funding', 'AAAUSDT', '2026-12'), _zip('f.csv', csv.encode()))
    _put(cache, FA.path('funding', '1000BBBUSDT', '2026-12'), _zip('f.csv', csv.encode()))
    mp = {'AAA': ['AAAUSDT'], 'BBB': ['BBBUSDT', '1000BBBUSDT'], 'CCC': ['CCCUSDT']}
    ev = MJ._funding_events(['AAA', 'BBB', 'CCC'], mp, cache, D0, D0 + 20 * DAY)
    assert set(ev) == {'AAA', 'BBB'} and ev['AAA'].shape == (5, 2) and ev['AAA'][2, 1] == pytest.approx(0.0003) and ev['AAA'][0, 0] == D0      # (time ms, rate); BBB from the 1000x contract
    assert list(os.listdir(cache)) == ['data']                                    # nothing was written or downloaded


def test_switches_default_off_pinned_and_in_the_study_flags():
    assert M_cfg({})['posfilter'] is False and M_cfg({})['edgestrata'] is False and M_cfg({})['posfilter_hours'] == 8
    assert M_cfg({'MONTHLY_POSFILTER': 'true', 'MONTHLY_EDGESTRATA': 'true', 'MONTHLY_POSFILTER_HOURS': '5'})['posfilter'] is True
    assert M_cfg({'MONTHLY_POSFILTER_HOURS': '5'})['posfilter_hours'] == 5.0
    assert 'posfilter' in MJ.BRAIN_STUDY_FLAGS and 'edgestrata' in MJ.BRAIN_STUDY_FLAGS
    assert 'NOT RUN' in MJ._posfilter(None, None, 0, None, M_cfg({'MONTHLY_POSFILTER': 'true'}), 0.0, None, print, None)


def M_cfg(env):
    return MJ.make_cfg(env=env)


def test_real_simulation_with_funding_on_feeds_variant_and_the_gross_twin(world, tmp_path):
    """The real simulator with funding on (sig['fund_on'] is a scalar flag) through pseries_research.variant and posfilter.make_books / seg: no crash, gross - net = the funding cost."""
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']))
    D = dict(world['D'])
    MJ.wf_run(D, world['grid0'], cfg, lambda *a: None)
    coins = D['coins']
    t = np.arange(int(world['grid0']), int(world['grid0']) + 24 * 400 * H, 8 * H, dtype=np.float64)
    prev = SRp.set_funding({s: np.column_stack([t, np.full(len(t), 0.0003)]) for s in coins})
    try:
        sig, sims = SRp.simulate_all(D, world['raw'], world['grid0'], {'CURRENT': dict(plan='CURRENT', moves=(), tie='pess')}, MJ.TIER_USD)
    finally:
        SRp.set_funding(prev)
    sig['score_abs'] = np.asarray(sig['score'], dtype=np.float64)
    mA = sims['CURRENT']
    assert sig['fund_on'] is True
    fok = np.ones(len(sig['h']), bool)
    net, gross = PF.make_books(sig, mA, fok)
    assert net['sig']['fund_on'] is True and len(net['tk']) > 0
    ix = np.nonzero(fok)[0]
    assert np.allclose(gross['sim']['R'][net['tk']] - net['sim']['R'][net['tk']], mA['fund_cost'][ix][net['tk']], equal_nan=True)
    s = PF.seg(net, 0, 10 ** 9)
    assert set(s['tk'].tolist()) <= set(net['tk'].tolist())
