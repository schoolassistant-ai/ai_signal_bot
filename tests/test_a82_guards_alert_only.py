"""A82: GUARDS_ALERT_ONLY (default off). With it on, the a1 PERF_GUARD and the a2 live rolling-R guard only send a throttled alert; they pause nothing and force nothing.
The equity stop is unchanged. With it off both guards act exactly as before."""
import config
import bot
import execution
import trades
import binance_live_execution as live_be
from test_mode import _capture_telegram
from test_live_risk_limits import _closed_live_trade


def _bad_rolling_state(monkeypatch, wallet=267.0):
    monkeypatch.setattr(config, 'LIVE_ROLLING_WINDOW_TRADES', 3)
    monkeypatch.setattr(config, 'LIVE_ROLLING_AVG_R_THRESHOLD', -0.10)
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': wallet, 'unrealized_pnl': 0.0})
    return {'open': [], 'closed': [_closed_live_trade('A', -1.0), _closed_live_trade('B', -1.0), _closed_live_trade('C', -1.0)]}


def test_flag_is_off_by_default_and_listed():
    assert config.GUARDS_ALERT_ONLY is False and 'GUARDS_ALERT_ONLY' in config.FEATURE_FLAGS


def test_a2_flag_off_still_forces_manual(monkeypatch):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', False)
    risk = execution.live_risk_check(_bad_rolling_state(monkeypatch))
    assert risk['force_manual'] is True and risk['rolling_alert'] is None


def test_a2_flag_on_only_alerts(monkeypatch):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', True)
    risk = execution.live_risk_check(_bad_rolling_state(monkeypatch))
    assert risk['force_manual'] is False and risk['force_manual_reason'] is None
    assert 'متوسط آخر' in risk['rolling_alert']


def test_a2_flag_on_does_not_touch_the_equity_stop(monkeypatch):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', True)
    st = _bad_rolling_state(monkeypatch, wallet=100.0)                 # far below any baseline-based floor
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda s: 300.0)
    risk = execution.live_risk_check(st)
    assert risk['force_manual'] is True and 'حد التوقف' in risk['force_manual_reason']
    assert 'متوسط آخر' not in risk['force_manual_reason'] and risk['rolling_alert']


def _a1(monkeypatch, flag):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', flag)
    monkeypatch.setattr(trades, 'performance_guard_check', lambda *a, **k: (True, -0.5, 50))
    monkeypatch.setattr(bot, '_safe_save', lambda *a, **k: None)
    monkeypatch.setitem(bot.STATE, 'paused', False)
    monkeypatch.delitem(bot.STATE, 'pause_reason', raising=False)
    monkeypatch.setattr(bot, '_GUARD_ALERT_AT', {})
    sent, _, _ = _capture_telegram(monkeypatch)
    return sent


def test_a1_flag_off_pauses_as_before(monkeypatch):
    sent = _a1(monkeypatch, False)
    bot.maybe_check_performance_guard()
    assert bot.STATE['paused'] is True and bot.STATE['pause_reason'] == 'guard'
    assert len(sent) == 1 and '/resume' in sent[0][0]


def test_a1_flag_on_only_alerts_once_a_day(monkeypatch):
    sent = _a1(monkeypatch, True)
    bot.maybe_check_performance_guard()
    bot.maybe_check_performance_guard()
    assert bot.STATE['paused'] is False and 'pause_reason' not in bot.STATE
    assert len(sent) == 1 and 'GUARDS_ALERT_ONLY' in sent[0][0]
    bot._GUARD_ALERT_AT['a1'] -= bot.GUARD_ALERT_REPEAT_S + 1             # a day later the alert repeats
    bot.maybe_check_performance_guard()
    assert len(sent) == 2


def test_guard_alert_never_raises(monkeypatch):
    monkeypatch.setattr(bot, '_GUARD_ALERT_AT', {})

    def boom(text, reply_markup=None):
        raise RuntimeError('telegram down')
    monkeypatch.setattr(bot.telegram, 'send', boom)
    bot._guard_alert('a2', 'x')


def test_a_failed_send_is_retried_next_cycle(monkeypatch):
    monkeypatch.setattr(bot, '_GUARD_ALERT_AT', {})
    calls = []

    def flaky(text, reply_markup=None):
        calls.append(text)
        if len(calls) == 1:
            return None                      # the real telegram.send never raises: it returns None after its retries
        return 1
    monkeypatch.setattr(bot.telegram, 'send', flaky)
    bot._guard_alert('a2', 'x')
    bot._guard_alert('a2', 'x')
    assert len(calls) == 2


def test_promotion_facts_still_count_a_bad_rolling_average_with_the_flag_on(monkeypatch):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', True)
    st = _bad_rolling_state(monkeypatch)
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda s: None)
    monkeypatch.setattr(execution, 'live_daily_loss_blocked', lambda s: (False, None))      # isolate the rolling condition from the daily limit
    monkeypatch.setattr(bot, 'STATE', {**bot.STATE, 'open': [], 'closed': st['closed']})
    facts = bot._promotion_facts()
    assert facts['stop_active'] is True and 'متوسط آخر' in facts['stop_reason']


def test_resume_and_mode_gates_do_not_refuse_on_rolling_with_the_flag_on(monkeypatch):
    monkeypatch.setattr(config, 'GUARDS_ALERT_ONLY', True)
    risk = execution.live_risk_check(_bad_rolling_state(monkeypatch))
    assert not risk.get('force_manual')                                   # _resume_safety_gates reads force_manual only (Ahmed 2026-12-30: alert only there too)
