"""Position sizing: qty = (balance*risk%)/|entry-SL|; margin = notional/leverage;
liquidation estimate is on the correct side; the unsafe-leverage warning triggers correctly."""
from datetime import datetime
import config
import trades


def _make(side, entry=100.0, atr=1.0):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    return trades.new_signal('XUSDT', 'X', 0.01, side, t0, entry, atr, 0.5, 'XUSDT')


def test_qty_matches_formula(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    sig = _make('LONG', entry=100.0, atr=1.0)  # dist = 2
    z = trades.sizing(sig)
    risk_usd = 1000.0 * 0.25 / 100  # 2.5
    assert abs(z['risk_usd'] - risk_usd) < 1e-9
    assert abs(z['qty'] - risk_usd / 2.0) < 1e-9


def test_margin_is_notional_over_leverage(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(config, 'LEVERAGE', 5.0)
    sig = _make('LONG', entry=100.0, atr=1.0)
    z = trades.sizing(sig)
    assert abs(z['margin'] - z['notional'] / 5.0) < 1e-9
    assert abs(z['notional'] - z['qty'] * sig['entry']) < 1e-9


def test_liquidation_is_below_entry_for_long(monkeypatch):
    monkeypatch.setattr(config, 'LEVERAGE', 5.0)
    monkeypatch.setattr(config, 'MAINT_MARGIN', 0.5)
    sig = _make('LONG', entry=100.0, atr=1.0)
    z = trades.sizing(sig)
    assert z['liq'] < sig['entry']


def test_liquidation_is_above_entry_for_short(monkeypatch):
    monkeypatch.setattr(config, 'LEVERAGE', 5.0)
    monkeypatch.setattr(config, 'MAINT_MARGIN', 0.5)
    sig = _make('SHORT', entry=100.0, atr=1.0)
    z = trades.sizing(sig)
    assert z['liq'] > sig['entry']


def test_safe_when_liq_further_than_sl_long(monkeypatch):
    # small ATR (tight SL) + low leverage -> liq should be far beyond the SL -> safe
    monkeypatch.setattr(config, 'LEVERAGE', 3.0)
    monkeypatch.setattr(config, 'MAINT_MARGIN', 0.5)
    sig = _make('LONG', entry=100.0, atr=0.3)  # SL at 99.4, tight
    z = trades.sizing(sig)
    assert z['safe'] is True
    assert z['liq'] < sig['sl']


def test_unsafe_when_leverage_pushes_liq_inside_sl(monkeypatch):
    # wide ATR (far SL) + high leverage -> liquidation happens before the SL -> unsafe
    monkeypatch.setattr(config, 'LEVERAGE', 20.0)
    monkeypatch.setattr(config, 'MAINT_MARGIN', 0.5)
    sig = _make('LONG', entry=100.0, atr=5.0)  # SL at 90, far; 20x liq is close to entry
    z = trades.sizing(sig)
    assert z['safe'] is False
    assert z['liq'] > sig['sl']  # liquidated (from above) before SL is reached
    assert z['max_lev'] < 20


def test_max_lev_recommendation_would_be_safe(monkeypatch):
    monkeypatch.setattr(config, 'MAINT_MARGIN', 0.5)
    for atr in (0.3, 1.0, 5.0):
        sig = _make('LONG', entry=100.0, atr=atr)
        z = trades.sizing(sig)
        dist = abs(sig['entry'] - sig['sl'])
        mm = config.MAINT_MARGIN / 100
        recommended_liq = sig['entry'] * (1 - 1 / z['max_lev'] + mm)
        assert recommended_liq <= sig['sl'] + 1e-6
