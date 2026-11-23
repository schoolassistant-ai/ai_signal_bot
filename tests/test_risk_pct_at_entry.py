"""risk_pct_at_entry: every new trade remembers the RISK_PCT it was opened under; R->$ conversions (account_sync close, journal fallbacks,
reports) use it, so a later RISK_PCT change never skews a past trade. Old trades (no field) fall back to the current config.RISK_PCT."""
from datetime import datetime

import pytest

import account_sync
import bot
import config
import journal
import trades


def _sig(sym='AAAUSDT', **kw):
    s = trades.new_signal(sym, sym[:-4], 0.01, 'LONG', datetime(2026, 11, 18, 5, 0), 100.0, 1.0, 0.5, sym)
    s.update(kw)
    return s


def test_a_new_signal_records_the_risk_pct_in_force(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    assert _sig()['risk_pct_at_entry'] == 0.25


def test_capture_entry_context_overwrites_with_the_value_at_the_moment_it_became_real(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    s = _sig()
    monkeypatch.setattr(config, 'RISK_PCT', 0.5)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    account_sync.capture_entry_context(s)
    assert s['risk_pct_at_entry'] == 0.5 and s['balance_at_entry'] == 1000.0
    monkeypatch.setattr(config, 'RISK_PCT', 2.0)
    account_sync.capture_entry_context(s)                      # idempotent: the first capture is the one that matters
    assert s['risk_pct_at_entry'] == 0.5


@pytest.mark.parametrize('bad', [None, 0, -1, 'x', True, float('nan'), float('inf')])
def test_risk_pct_falls_back_to_the_current_config_for_missing_or_corrupt_values(monkeypatch, bad):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    s = _sig()
    s['risk_pct_at_entry'] = bad
    assert trades.risk_pct(s) == 0.25
    s.pop('risk_pct_at_entry')
    assert trades.risk_pct(s) == 0.25


def test_a_risk_pct_change_does_not_skew_a_past_trade_in_the_journal_fallbacks(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    s = _sig(balance_at_entry=1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    assert journal._account_risk_fn(s) == pytest.approx(2.5)
    assert journal._RESOLVERS['exec']['risk_fn'](s) == pytest.approx(2.5)
    assert journal._RESOLVERS['live']['risk_fn'](s) == pytest.approx(2.5)
    s['exec_risk_usd'] = 7.0
    assert journal._RESOLVERS['exec']['risk_fn'](s) == 7.0     # the recorded dollar risk still wins
    old = _sig('OLDUSDT', balance_at_entry=1000.0)
    old.pop('risk_pct_at_entry')
    assert journal._account_risk_fn(old) == pytest.approx(10.0)  # legacy trade: current RISK_PCT, as before


def test_the_pnl_estimate_uses_the_entry_risk_pct(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    s = _sig(balance_at_entry=1000.0)
    s['user_R'] = 2.0
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    assert journal._manual_pnl_and_source(s)[0] == pytest.approx(5.0)       # 2R x 1000 x 0.25%, not x 1%


def test_the_reports_convert_each_trade_with_its_own_risk_pct(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    a = _sig('AAAUSDT')
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    b = _sig('BBBUSDT')
    for s in (a, b):
        s.update(user_status='closed', user_R=1.0, realized_R=1.0, user_closed_at=datetime(2026, 11, 18, 9, 0).isoformat(),
                 last_checked=datetime(2026, 11, 18, 9, 0).isoformat(), entry_time=datetime(2026, 11, 18, 6, 0).isoformat(),
                 signal_time=datetime(2026, 11, 18, 5, 0).isoformat(), hits=3, remaining=0.0, closed=True)
    monkeypatch.setattr(config, 'RISK_PCT', 5.0)               # changed AFTER both trades were opened
    st = {'open': [], 'closed': [a, b], 'mode': 'AUTO'}
    out = trades.user_stats_text(st)
    assert '≈ +12.50$' in out                                  # 2.5 + 10, not 100 at the new 5%
    rep = trades.daily_report_text(dict(st, mode='CONFIRM'), datetime(2026, 11, 18).date(), 'v1')
    assert '+2.00R ≈ +12.50$' in rep and '+1.00R ≈ +2.50$' in rep and '+1.00R ≈ +10.00$' in rep
    assert '≈ +12.50$' in trades.stats_text(st)                  # the model-layer total uses each trade's own risk_pct too
    old = dict(a); old.pop('risk_pct_at_entry')
    assert '≈ +50.00$' in trades.user_stats_text({'open': [], 'closed': [old], 'mode': 'AUTO'})   # legacy trade -> current 5%


def test_the_flags_text_shows_the_default_plan_and_risk_pct(monkeypatch):
    for k in config.FEATURE_FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv('RISK_PCT', raising=False)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    monkeypatch.setattr(bot, 'STATE', dict(bot.STATE, default_exit_plan='TP1'))
    assert bot._feature_flags_text().endswith('• DEFAULT_EXIT_PLAN (/mode) = TP1\n• RISK_PCT = 0.25 (default)')
    monkeypatch.setenv('RISK_PCT', '0.5')
    monkeypatch.setattr(config, 'RISK_PCT', 0.5)
    assert bot._feature_flags_text().endswith('• RISK_PCT = 0.5 (env)')
