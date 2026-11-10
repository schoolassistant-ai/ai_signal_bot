"""T0.1b regression: the long-run simulation's cycle-level 'no exchange position without an SL'
invariant must only apply to signals with a really open position (ADAUSDT-2026100100, 10% faults).
Deterministic - no exchange, no random, no network."""
from test_long_run_simulation import sl_gap_candidates


class _Fake:
    def __init__(self, positions):
        self.positions = positions


def _sig(i, sym):
    return {'id': i, 'symbol': sym, 'futures': sym, 'exec_status': 'open'}


def test_flat_position_with_stale_open_status_is_not_an_sl_gap():
    # SL already fired (position 0), status still 'open' because position_risk faulted 3 cycles.
    fake = _Fake({'ADAUSDT': {'amt': 0.0}})
    assert sl_gap_candidates([_sig('ADAUSDT-2026100100', 'ADAUSDT')], fake) == []


def test_missing_position_entry_is_not_an_sl_gap():
    assert sl_gap_candidates([_sig('X-1', 'XUSDT')], _Fake({})) == []


def test_real_open_position_is_still_checked_long_and_short():
    fake = _Fake({'ADAUSDT': {'amt': 507.3}, 'ETHUSDT': {'amt': -0.5}})
    sigs = [_sig('a', 'ADAUSDT'), _sig('e', 'ETHUSDT')]
    assert sl_gap_candidates(sigs, fake) == sigs


def test_mixed_only_real_positions_returned():
    fake = _Fake({'ADAUSDT': {'amt': 0.0}, 'ETHUSDT': {'amt': 1.0}})
    got = sl_gap_candidates([_sig('a', 'ADAUSDT'), _sig('e', 'ETHUSDT')], fake)
    assert [o['id'] for o in got] == ['e']
