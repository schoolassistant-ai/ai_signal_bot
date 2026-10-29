"""SL = entry ∓ 2*ATR, TP1/TP2/TP3 = 1R/2R/3R on the correct side, for LONG and SHORT."""
from datetime import datetime
import trades


def _make(side, entry=100.0, atr=1.0):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    return trades.new_signal('XUSDT', 'X', 0.01, side, t0, entry, atr, 0.5, 'XUSDT')


def test_long_sl_is_entry_minus_2atr():
    sig = _make('LONG', entry=100.0, atr=3.0)
    assert sig['sl'] == 100.0 - 2 * 3.0  # 94.0


def test_short_sl_is_entry_plus_2atr():
    sig = _make('SHORT', entry=100.0, atr=3.0)
    assert sig['sl'] == 100.0 + 2 * 3.0  # 106.0


def test_long_tp_levels_are_1r_2r_3r_above():
    sig = _make('LONG', entry=100.0, atr=1.0)  # risk = 2
    assert sig['tp'] == [102.0, 104.0, 106.0]


def test_short_tp_levels_are_1r_2r_3r_below():
    sig = _make('SHORT', entry=100.0, atr=1.0)  # risk = 2
    assert sig['tp'] == [98.0, 96.0, 94.0]


def test_risk_distance_is_atr_scaled():
    for atr in (0.5, 1.0, 2.5, 10.0):
        sig = _make('LONG', entry=100.0, atr=atr)
        assert abs(sig['entry'] - sig['sl']) == 2 * atr
        assert abs(sig['tp'][0] - sig['entry']) == 1 * (2 * atr)
        assert abs(sig['tp'][1] - sig['entry']) == 2 * (2 * atr)
        assert abs(sig['tp'][2] - sig['entry']) == 3 * (2 * atr)
