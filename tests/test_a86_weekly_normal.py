"""A86: WEEKLY_NORMAL_LINE (default off): the 'is this normal' lines in the weekly summary. Read-only; memory only; the equity-stop code only gains two metadata writes behind the flag."""
from datetime import datetime, timedelta

import bot
import config
import execution
import weekly_summary as WS
import binance_live_execution as live_be

NOW = datetime(2026, 12, 13, 18, 5)


def _facts(**k):
    d = dict(closed=[], open_n=1, sl_missing=[], mode='AUTO', daily_blocked=False, rolling_R=0.12, rolling_window=100, rolling_threshold=-0.10)
    d.update(k)
    return d


def _text(facts):
    return WS.text(facts, None, None, [], None, [], None, NOW)


def test_flag_off_by_default_and_listed():
    assert config.WEEKLY_NORMAL_LINE is False and 'WEEKLY_NORMAL_LINE' in config.FEATURE_FLAGS


def test_no_normal_facts_means_no_line():
    assert 'هل ده طبيعي' not in _text(_facts())


def test_the_line_shows_month_r_wallet_pct_days_and_the_reference():
    t = _text(_facts(normal=dict(month_R=2.5, month_n=9, equity_pct=3.2, baseline_days=40.4)))
    assert 'هل ده طبيعي' in t and '2026-12' in t and '+2.50R' in t and '9 صفقة' in t
    assert '+3.20% من نقطة البداية' in t and 'من 40 يوم' in t
    assert '+5.4%' in t and '-18.6%' in t and '10.3%' in t
    assert 'تحت أسوأ حالة' not in t


def test_missing_parts_say_so_and_never_break():
    t = _text(_facts(normal=dict(month_R=0.0, month_n=0, equity_pct=None, baseline_days=None)))
    assert 'مش متاح دلوقتي' in t and 'تاريخ نقطة البداية مش متسجل' in t


def test_below_the_worst_reference_is_marked():
    t = _text(_facts(normal=dict(month_R=-9.0, month_n=30, equity_pct=-19.0, baseline_days=10)))
    assert 'تحت أسوأ حالة' in t


def _bot_state(monkeypatch, **st):
    monkeypatch.setattr(bot, 'STATE', {**bot.STATE, 'open': [], 'closed': [], **st})
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', None)


def test_bot_normal_facts_month_only_and_equity_from_memory(monkeypatch):
    now = bot.trades.utcnow()
    since = execution._to_ms(now - timedelta(days=12))      # the same conversion the baseline code uses
    _bot_state(monkeypatch, live_equity_baseline=300.0, live_equity_baseline_since_ms=since)
    import time
    monkeypatch.setitem(execution._LAST_EQUITY, 'v', 309.0)
    monkeypatch.setitem(execution._LAST_EQUITY, 'ts', time.time())
    closed = [dict(R=1.0, closed_at=f'{now:%Y-%m}-01T01:00:00'), dict(R=-0.5, closed_at=f'{now:%Y-%m}-02T01:00:00'), dict(R=9.0, closed_at='2020-01-01T00:00:00')]
    f = bot._weekly_normal_facts(closed)
    assert f['month_n'] == 2 and abs(f['month_R'] - 0.5) < 1e-9
    assert abs(f['equity_pct'] - 3.0) < 1e-9 and 11.9 < f['baseline_days'] < 12.1


def test_stale_or_missing_equity_is_not_used(monkeypatch):
    _bot_state(monkeypatch, live_equity_baseline=300.0)
    monkeypatch.setitem(execution._LAST_EQUITY, 'v', None)
    monkeypatch.setitem(execution._LAST_EQUITY, 'ts', None)
    f = bot._weekly_normal_facts([])
    assert f['equity_pct'] is None and f['baseline_days'] is None
    import time
    monkeypatch.setitem(execution._LAST_EQUITY, 'v', 310.0)
    monkeypatch.setitem(execution._LAST_EQUITY, 'ts', time.time() - 7 * 3600)
    assert bot._weekly_normal_facts([])['equity_pct'] is None


def test_risk_check_remembers_equity_only_with_the_flag(monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 301.0, 'unrealized_pnl': 1.0})
    for flag in (False, True):
        monkeypatch.setattr(config, 'WEEKLY_NORMAL_LINE', flag)
        monkeypatch.setitem(execution._LAST_EQUITY, 'v', None)
        monkeypatch.setitem(execution._LAST_EQUITY, 'ts', None)
        execution.live_risk_check({'open': [], 'closed': []})
        assert (execution._LAST_EQUITY['v'] is not None) is flag


def test_baseline_since_is_written_only_with_the_flag(monkeypatch):
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 300.0, 'unrealized_pnl': 0.0})
    for flag in (False, True):
        monkeypatch.setattr(config, 'WEEKLY_NORMAL_LINE', flag)
        st = {}
        execution.live_snapshot_equity_baseline(st, 'manual_reset')
        assert st['live_equity_baseline'] == 300.0
        assert ('live_equity_baseline_since_ms' in st) is flag
        if flag:
            assert st['live_equity_baseline_since_ms'] == st['live_equity_baseline_set_at_ms']


def test_facts_builder_only_adds_normal_with_the_flag(monkeypatch):
    monkeypatch.setattr(config, 'WEEKLY_NORMAL_LINE', False)
    assert bot._weekly_summary_facts()['normal'] is None
    monkeypatch.setattr(config, 'WEEKLY_NORMAL_LINE', True)
    assert isinstance(bot._weekly_summary_facts()['normal'], dict)


def test_a_fixed_start_equity_override_has_no_baseline_date(monkeypatch):
    import time
    _bot_state(monkeypatch, live_equity_baseline=300.0, live_equity_baseline_since_ms=1)
    monkeypatch.setattr(config, 'LIVE_START_EQUITY', 250.0)
    monkeypatch.setitem(execution._LAST_EQUITY, 'v', 275.0)
    monkeypatch.setitem(execution._LAST_EQUITY, 'ts', time.time())
    f = bot._weekly_normal_facts([])
    assert abs(f['equity_pct'] - 10.0) < 1e-9 and f['baseline_days'] is None
