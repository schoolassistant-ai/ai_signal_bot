"""tools/live_vs_sim.py on a synthetic state and synthetic bars (no network, no files written)."""
import calendar
import os
import sys
import time

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import exit_research as XR  # noqa: E402
import features as F  # noqa: E402
import live_vs_sim as L  # noqa: E402
import sl_research as SR  # noqa: E402

H = 3_600_000
T0 = calendar.timegm((2026, 10, 1, 0, 0, 0)) * 1000
SIGNAL_H = 400                                                          # the signal bar index


def bars(n=500, jump=None):
    rng = np.random.default_rng(1)
    t = T0 + np.arange(n) * H
    c = 100 + rng.normal(0, 0.15, n).cumsum() * 0.1
    o = np.r_[c[0], c[:-1]]
    hi, lo = np.maximum(o, c) + 0.1, np.minimum(o, c) - 0.1
    if jump is not None:                                                # from the entry bar on: a move of `jump` x 5 price units
        c[SIGNAL_H + 1:] += jump
        o[SIGNAL_H + 2:] += jump
        o[SIGNAL_H + 1] = c[SIGNAL_H]
        hi, lo = np.maximum(o, c) + 0.1, np.minimum(o, c) - 0.1
    return np.column_stack([t, o, hi, lo, c, np.ones(n), np.ones(n) * 1e7])


def stamp(ms):
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(ms / 1000))


def trade(tid, side, bar_arr, live_R, live_fill_adj=0.0, closed='closed', opened='2026-11-10T00:01:00', plan='TP1', tracker_R=2.5):
    i = SIGNAL_H
    return dict(id=tid, symbol='XUSDT', side=side, signal_time=stamp(bar_arr[i, 0]), entry_time=stamp(bar_arr[i + 1, 0]), exit_plan=plan, exit='TP3', realized_R=tracker_R, atr=0.5,
                live_status=closed, live_realized_R=live_R, live_entry_price=float(bar_arr[i + 1, 1]) + live_fill_adj, live_opened_at=opened, live_closed_at='2026-11-10T05:01:00', live_risk_usd=1.0,
                live_commission_usdt=-0.02, live_funding_usdt=0.005)


def test_the_simulation_uses_the_research_simulator_on_the_same_signal_and_reads_the_entry_slip_adversely():
    b = bars(jump=8.0)
    s = trade('LONG1', 'LONG', b, 0.9, live_fill_adj=0.05)
    sim = L.simulate_trade(s, b)
    o, hi, lo, cl = (b[:, k] for k in (1, 2, 3, 4))
    atr = F.rma(F.tr(hi, lo, cl), 14)
    ref = XR.simulate(o, hi, lo, cl, SIGNAL_H, atr[SIGNAL_H], 1, SR.PLANS['TP1'])
    assert sim['sim_R'] == ref['R'] and sim['sim_hold'] == ref['hold'] and sim['sim_exit'] == 'TARGET' and sim['sim_R'] > 0.3
    assert sim['entry_slip_bp'] == pytest.approx(0.05 / o[SIGNAL_H + 1] * 1e4)                  # a long filled ABOVE the open: adverse = positive
    sh = trade('SHORT1', 'SHORT', b, -1.0, live_fill_adj=-0.05)
    assert L.simulate_trade(sh, b)['entry_slip_bp'] == pytest.approx(0.05 / o[SIGNAL_H + 1] * 1e4) and L.simulate_trade(sh, b)['sim_exit'] == 'SL'      # a short filled BELOW the open is adverse too; the up-jump stops it
    short_bars = b[:SIGNAL_H + 20]
    assert L.simulate_trade(s, short_bars) is None                                              # not enough bars after the signal
    assert L.simulate_trade(dict(s, signal_time='2026-10-02T03:30:00'), b) is None             # a signal time that is not a bar open


def test_only_closed_live_trades_with_an_exchange_result_since_the_start_are_used():
    b = bars()
    ok = trade('A', 'LONG', b, 0.9)
    state = {'closed': [ok, trade('B', 'LONG', b, 0.9, closed='open'), dict(trade('C', 'LONG', b, 0.9), live_realized_R=None), trade('D', 'LONG', b, 0.9, opened='2026-11-01T00:00:00'),
                        {k: v for k, v in trade('E', 'LONG', b, 0.9).items() if not k.startswith('live_')}], 'open': []}
    assert [s['id'] for s in L.live_trades(state)] == ['A']


def test_the_comparison_numbers_the_exit_classes_and_the_report():
    b = bars(jump=8.0)
    trades = [trade('W1', 'LONG', b, 0.92), trade('W2', 'LONG', b, 0.80, live_fill_adj=0.03), trade('L1', 'LONG', b, -1.05), trade('S1', 'SHORT', b, -1.0)]
    rows, skipped = L.build_rows(trades, lambda s: b)
    assert skipped == 0 and len(rows) == 4
    agg = L.compare(rows)
    live = np.array([0.92, 0.80, -1.05, -1.0])
    sim = np.array([r['sim_R'] for r in rows])
    assert agg['mean_live_R'] == pytest.approx(live.mean()) and agg['mean_sim_R'] == pytest.approx(sim.mean()) and agg['live_minus_sim']['mean'] == pytest.approx((live - sim).mean())
    assert agg['both_hit_target_or_stop_but_different'] == 1 and agg['exit_class_agree_sim_vs_live'] == pytest.approx(3 / 4)       # 'L1' is a STOP live but the up-jump hits the long's target in the simulator
    assert L.live_exit_class(0.9) == 'TARGET' and L.live_exit_class(-1.1) == 'SL' and L.live_exit_class(0.1) == 'TIME'
    assert rows[0]['commission_R'] == pytest.approx(0.02) and rows[0]['funding_R'] == pytest.approx(-0.005)                       # costs positive: paid commission 0.02 USDT, received funding 0.005 USDT
    txt = L.format_report(rows, agg, 0, 3)
    assert 'LIVE vs BACKTEST' in txt and 'LIVE - SIM' in txt and 'for reference only' in txt and 'TARGET in one and a STOP in the other' in txt and txt.count('\n    ') == 3
    rows2, skipped2 = L.build_rows(trades, lambda s: None)
    assert rows2 == [] and skipped2 == 4


def test_the_tool_reads_a_state_json_and_a_backup_and_writes_nothing(tmp_path):
    import json
    import tarfile
    st = {'closed': [], 'open': []}
    (tmp_path / 'state.json').write_text(json.dumps(st))
    assert L.load_state(str(tmp_path / 'state.json')) == st
    with tarfile.open(str(tmp_path / 'b.tar.gz'), 'w:gz') as tf:
        tf.add(str(tmp_path / 'state.json'), arcname='state.json')
    assert L.load_state(str(tmp_path / 'b.tar.gz')) == st
    src = open(L.__file__, encoding='utf-8').read()
    for bad in ('open(', 'import bot', 'import execution', 'import trades', 'new_order', 'requests'):
        if bad == 'open(':
            assert "'w'" not in src and '"w"' not in src                                          # no file is written by the tool itself
        else:
            assert bad not in src, bad


def test_a_scaled_futures_coin_is_compared_in_spot_units():                    # A75: 1000PEPE-style coins store the futures price (x price_scale)
    b = bars(jump=8.0)
    o = b[:, 1]
    s = trade('SCALED1', 'LONG', b, 0.9, live_fill_adj=0.05)
    s['live_entry_price'] = s['live_entry_price'] * 1000.0; s['price_scale'] = 1000
    assert L.simulate_trade(s, b)['entry_slip_bp'] == pytest.approx(0.05 / o[SIGNAL_H + 1] * 1e4)    # not +9,979,189 bp
