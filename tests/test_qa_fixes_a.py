"""QA 2026-12-09 fixes, part A: sizing % stored (#13), the card shows the SL-safe leverage (#16)."""
from datetime import datetime

import account_sync
import config
import trades


def _sig(entry=100.0, atr=1.0):
    return trades.new_signal('XUSDT', 'X', 0.0001, 'LONG', datetime(2026, 1, 1), entry, atr, 0.5, 'XUSDT')


def test_sizing_returns_the_risk_pct_it_used(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.35)
    assert trades.sizing(_sig(), balance=1000.0)['risk_pct'] == 0.35


def test_capture_entry_context_keeps_the_sized_pct_not_a_later_config_read(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.35)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    sig = _sig()
    sig['risk_pct_sized'] = 0.35
    monkeypatch.setattr(config, 'RISK_PCT', 0.10)                     # a /set_risk (or a restart that dropped the override) after the sizing
    account_sync.capture_entry_context(sig)
    assert sig['risk_pct_at_entry'] == 0.35


def test_capture_entry_context_falls_back_to_config_without_a_sized_pct(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    sig = _sig()
    account_sync.capture_entry_context(sig)
    assert sig['risk_pct_at_entry'] == 0.25


def test_card_shows_the_sl_safe_leverage_when_the_configured_one_is_too_high(monkeypatch):
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    sig = _sig(entry=100.0, atr=20.0)                                   # a wide SL: max_lev is far below 10
    z = trades.sizing(sig)
    assert z['max_lev'] < 10 and z['safe'] is False
    text = trades.signal_message(sig)
    assert f"رافعة {z['max_lev']:g}x" in text and 'رافعة 10x' not in text
    assert '✅ أبعد من الـ SL' in text                                   # at the SL-safe leverage the liquidation is beyond the SL


def test_card_is_unchanged_when_the_configured_leverage_is_already_safe(monkeypatch):
    monkeypatch.setattr(config, 'LEVERAGE', 2.0)
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    text = trades.signal_message(_sig())
    assert 'رافعة 2x' in text


def test_card_labels_the_hit_rates_as_in_sample(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    text = trades.signal_message(_sig())
    assert 'داخل العينة' in text and text.count('داخل العينة') >= 3          # QA L5: TP1/TP2/TP3 hit rates + the plan statistics line
