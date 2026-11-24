"""Opt-in STRESS term: extra stop-market slippage (in R) on the fraction closed by a stop-loss exit. Default 0 = the frozen research convention."""
import numpy as np
import pytest

import exit_research as XR
import monthly_job as M
import sl_research as SR


def bars(n=70, **over):
    o = np.full(n, 100.0); h = np.full(n, 100.5); l = np.full(n, 99.5); c = np.full(n, 100.0)
    for k, (hi, lo) in over.items():
        j = int(k[1:]); h[j], l[j] = hi, lo
    return o, h, l, c


def test_default_is_the_frozen_convention():
    assert XR.STOP_SLIP_R == 0.0
    o, h, l, c = bars(b12=(100.5, 97.0))
    a = XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'])
    b = XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'], stop_slip=0.0)
    assert a['R'] == b['R'] and a['path'] == b['path'] and a['R'] == pytest.approx((-2 - 0.0008 * 198) / 2)


@pytest.mark.parametrize('side', [1, -1])
def test_stop_exit_pays_exactly_the_slip_on_the_whole_position(side):
    o, h, l, c = bars(b12=(103.0, 97.0))
    base = XR.simulate(o, h, l, c, 10, 1.0, side, XR.PLANS['TP1'])
    slipped = XR.simulate(o, h, l, c, 10, 1.0, side, XR.PLANS['TP1'], stop_slip=0.03)
    assert base['R'] < 0 and slipped['R'] == pytest.approx(base['R'] - 0.03) and slipped['hold'] == base['hold']


def test_only_the_remaining_fraction_pays_after_a_target_leg():
    # CURRENT: half at 2R (entry + 4 atr), then the SL on the other half
    o, h, l, c = bars(b12=(104.5, 99.5), b13=(100.5, 97.0))
    base = XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'])
    slipped = XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'], stop_slip=0.03)
    assert slipped['R'] == pytest.approx(base['R'] - 0.03 * 0.5)


def test_targets_and_time_exits_are_untouched():
    o, h, l, c = bars(b12=(102.5, 99.9))
    assert XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'], stop_slip=0.03)['R'] == XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'])['R']
    o, h, l, c = bars()
    assert XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'], stop_slip=0.03)['R'] == XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'])['R']


def test_module_constant_applies_and_restores():
    o, h, l, c = bars(b12=(103.0, 97.0))
    base = XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'])['R']
    XR.STOP_SLIP_R = 0.03
    try:
        assert XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'])['R'] == pytest.approx(base - 0.03)
        assert SR.simulate_sl(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'])['R'] == pytest.approx(base - 0.03)
    finally:
        XR.STOP_SLIP_R = 0.0
    assert XR.simulate(o, h, l, c, 10, 1.0, 1, XR.PLANS['TP1'])['R'] == base


@pytest.mark.parametrize('side', [1, -1])
def test_simulate_sl_without_moves_stays_identical_to_simulate_with_the_slip(side):
    o, h, l, c = bars(b12=(104.5, 99.5), b13=(100.5, 97.0))
    for plan in ('TP1', 'TP2', 'CURRENT'):
        a = XR.simulate(o, h, l, c, 10, 1.0, side, SR.PLANS[plan], stop_slip=0.03)
        b = SR.simulate_sl(o, h, l, c, 10, 1.0, side, SR.PLANS[plan], stop_slip=0.03)
        assert (a['R'], a['hold'], a['path']) == (b['R'], b['hold'], b['path'])


def test_moved_stop_also_slips():
    o, h, l, c = bars(b12=(102.5, 99.9), b13=(100.0, 99.0))
    moves = ((1.0, 0.0),)                                     # at +1 atr move the SL to entry (stop-market)
    a = SR.simulate_sl(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'], moves, stop_slip=0.0)
    b = SR.simulate_sl(o, h, l, c, 10, 1.0, 1, XR.PLANS['CURRENT'], moves, stop_slip=0.03)
    assert a['by_moved_sl'] and b['R'] == pytest.approx(a['R'] - 0.03)


def test_cfg_parsing_and_clamp():
    assert M.make_cfg({})['stop_slip_r'] == 0.0
    assert M.make_cfg({'MONTHLY_STOP_SLIP_R': '0.03'})['stop_slip_r'] == 0.03
    assert M.make_cfg({'MONTHLY_STOP_SLIP_R': '9'})['stop_slip_r'] == 0.5 and M.make_cfg({'MONTHLY_STOP_SLIP_R': '-1'})['stop_slip_r'] == 0.0


def test_run_monthly_sets_the_stress_only_for_report_runs_and_always_restores(tmp_path):
    seen = []

    def loader(*a, **k):
        seen.append(XR.STOP_SLIP_R)
        raise RuntimeError('stop here')
    for report, expect in ((True, 0.03), (False, 0.0)):
        cfg = M.make_cfg({'MONTHLY_STOP_SLIP_R': '0.03', 'MONTHLY_REPORT_ONLY': 'true' if report else '', 'DATA_DIR': str(tmp_path / str(report))}, workdir=str(tmp_path / str(report)))
        r = M.run_monthly(cfg, loader=loader, notify=lambda t: None, log=lambda *a: None)
        assert r['status'] == 'failed' and XR.STOP_SLIP_R == 0.0
        assert seen and seen[-1] == expect
