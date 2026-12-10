"""A61: the entry slippage is measured against the REAL fill, and a re-run cycle does not duplicate prediction rows."""
import csv

import pandas as pd

import config
import execution
import research


class _Be:
    def __init__(self, fills):
        self.fills = fills

    def _request(self, *a, **k):
        return self.fills


class _Ctx:
    field_prefix = 'live'

    def __init__(self, fills):
        self.be = _Be(fills)


def test_real_fill_replaces_the_planned_price_slippage(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    sig = {'id': 'X', 'side': 'SHORT', 'live_qty': 2.0, 'live_entry_price': 100.0, 'live_signal_entry': 100.0, 'live_entry_slippage_bps': 0.0}
    execution._record_entry_fill_now(sig, 'XUSDT', {'orderId': 7}, 'planned', _Ctx([{'orderId': 7, 'price': '99.9', 'qty': '2'}]))
    assert sig['live_entry_slippage_bps'] == 10.0                     # a SHORT filled lower = worse
    assert sig['live_entry_price'] == 100.0                           # record only: the position's price is untouched


def test_a_partial_set_of_fills_leaves_the_slippage_alone(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    monkeypatch.setattr(execution, 'ENTRY_FILL_RETRY_S', 0)
    sig = {'id': 'X', 'side': 'SHORT', 'live_qty': 2.0, 'live_entry_price': 100.0, 'live_signal_entry': 100.0, 'live_entry_slippage_bps': 0.0}
    execution._record_entry_fill_now(sig, 'XUSDT', {'orderId': 7}, 'planned', _Ctx([{'orderId': 7, 'price': '99.0', 'qty': '0.5'}]))
    assert sig['live_entry_slippage_bps'] == 0.0


def _frame(symbol='AAAUSDT'):
    return pd.DataFrame([dict(symbol=symbol, pL=0.1, pS=0.2, edge=0.0, side='LONG', atrp=0.01, ret24=0.0)])


def _rows(path):
    with open(path, newline='') as f:
        return list(csv.DictReader(f))


def test_a_rerun_cycle_adds_nothing_except_a_first_sent_flag(monkeypatch, tmp_path):
    path = str(tmp_path / 'predictions.csv')
    monkeypatch.setattr(research, 'PREDICTIONS_CSV', path)
    monkeypatch.setattr(research, 'DIR', str(tmp_path))
    t = pd.Timestamp('2026-12-09 10:00')
    research.log_predictions(_frame(), .1, .2, set(), t, 'a')
    research.log_predictions(_frame(), .1, .2, set(), t, 'b')
    assert len(_rows(path)) == 1
    research.log_predictions(_frame(), .1, .2, {'AAAUSDT'}, t, 'c')    # first time it was sent: kept
    research.log_predictions(_frame(), .1, .2, {'AAAUSDT'}, t, 'd')
    assert [r['sent'] for r in _rows(path)] == ['no', 'yes']
    research.log_predictions(_frame(), .1, .2, set(), t + pd.Timedelta(hours=1), 'e')
    research.log_predictions(_frame('BBBUSDT'), .1, .2, set(), t, 'f')
    assert len(_rows(path)) == 4
