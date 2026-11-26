"""T0.2: CONFIRM/AUTO survive a PLANNED restart (graceful SIGTERM) when every safety gate re-passes;
crash / unknown / stale marker => MANUAL as before. No network: every exchange call is mocked."""
from datetime import datetime, timedelta

import pytest

import bot
import config
import execution
import trades
from test_mode import _capture_telegram, _mock_main_startup


def fresh_stamp(seconds_ago=30):
    return (trades.utcnow() - timedelta(seconds=seconds_ago)).isoformat()


@pytest.fixture
def gates(monkeypatch):
    """All safety gates passing; returns the call log so tests can break one at a time."""
    calls = []
    saved = []
    monkeypatch.setattr(bot, '_live_gate_check', lambda: calls.append('gate') or (True, None))
    monkeypatch.setattr(execution, 'live_startup_check', lambda: calls.append('startup'))
    monkeypatch.setitem(execution._LIVE_CTX.blocked, 'hedge', False)
    monkeypatch.setattr(bot.live_be, 'balance',
                        lambda: calls.append('balance') or {'wallet_balance': 1000.0, 'unrealized_pnl': 0.0})
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: 1000.0)
    monkeypatch.setattr(execution, 'live_risk_check', lambda st: calls.append('risk') or {
        'daily_loss_blocked': False, 'daily_loss_reason': None, 'force_manual': False, 'force_manual_reason': None})
    monkeypatch.setattr(bot, '_safe_save', lambda: saved.append(bot.STATE.get('mode')))
    monkeypatch.setattr(config, 'RESUME_MODE_AFTER_PLANNED_RESTART', True)
    return calls, saved


# ---------------- the happy paths ----------------

@pytest.mark.parametrize('mode', ['AUTO', 'CONFIRM'])
def test_planned_restart_resumes_the_previous_mode_and_saves(gates, mode):
    calls, saved = gates
    assert bot.STATE['mode'] == 'MANUAL'
    assert bot._try_resume_mode(mode, 'deploy', fresh_stamp()) == (True, None)
    assert bot.STATE['mode'] == mode
    assert saved == [mode]
    assert calls[:2] == ['gate', 'startup']  # the live key check ran FIRST and fresh


# ---------------- not a planned restart: untouched old behaviour ----------------

@pytest.mark.parametrize('reason', ['crash', None, 'weird'])
def test_crash_or_unknown_restart_never_resumes(gates, reason):
    calls, _ = gates
    assert bot._try_resume_mode('AUTO', reason, fresh_stamp()) == (False, None)
    assert bot.STATE['mode'] == 'MANUAL' and calls == []  # no gate even consulted


def test_previous_manual_has_nothing_to_resume(gates):
    assert bot._try_resume_mode('MANUAL', 'deploy', fresh_stamp()) == (False, None)
    assert bot.STATE['mode'] == 'MANUAL'


@pytest.mark.parametrize('age_seconds', [None, 'garbage', 601, -600])
def test_missing_unparseable_stale_or_future_marker_is_treated_as_unknown(gates, age_seconds):
    calls, _ = gates
    if age_seconds is None:
        stamp = None
    elif age_seconds == 'garbage':
        stamp = 'garbage'
    else:
        stamp = fresh_stamp(age_seconds)
    assert bot._try_resume_mode('AUTO', 'deploy', stamp) == (False, None)
    assert bot.STATE['mode'] == 'MANUAL' and calls == []


def test_marker_just_inside_the_window_still_counts(gates):
    assert bot._try_resume_mode('AUTO', 'deploy',
                                fresh_stamp(config.SHUTDOWN_MARKER_MAX_AGE_SECONDS - 5)) == (True, None)


def test_kill_switch_off_keeps_the_old_always_manual_behaviour(gates, monkeypatch):
    calls, _ = gates
    monkeypatch.setattr(config, 'RESUME_MODE_AFTER_PLANNED_RESTART', False)
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())
    assert resumed is False and 'RESUME_MODE_AFTER_PLANNED_RESTART' in why
    assert bot.STATE['mode'] == 'MANUAL' and calls == []


# ---------------- every refusal: stays MANUAL, says why ----------------

def _refused(why_contains):
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())
    assert resumed is False and why, 'a refused planned restart must say why'
    assert bot.STATE['mode'] == 'MANUAL'
    assert why_contains in why
    return why


def test_refused_when_the_live_key_check_fails(gates, monkeypatch):
    calls, _ = gates
    monkeypatch.setattr(bot, '_live_gate_check', lambda: (False, 'المفتاح الحقيقي مرفوض: withdrawals enabled'))
    _refused('المفتاح الحقيقي مرفوض')
    assert 'balance' not in calls and 'risk' not in calls  # stops at the first failure


def test_refused_when_the_live_key_check_itself_raises(gates, monkeypatch):
    def boom():
        raise RuntimeError('binance down')
    monkeypatch.setattr(bot, '_live_gate_check', boom)
    _refused('binance down')


def test_refused_when_live_trading_is_not_enabled_in_env_real_gate(gates, monkeypatch):
    # exercise the REAL _live_gate_check (the fixture mocked it): env flag off must refuse
    monkeypatch.setattr(bot, '_live_gate_check', _real_gate)
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    _refused('LIVE_TRADING_ENABLED')


_real_gate = bot._live_gate_check


def test_refused_when_the_account_is_in_hedge_mode_or_unverifiable(gates, monkeypatch):
    monkeypatch.setitem(execution._LIVE_CTX.blocked, 'hedge', True)
    _refused('One-way')


def test_refused_when_the_balance_fetch_fails_even_though_live_risk_check_would_swallow_it(gates, monkeypatch):
    calls, _ = gates

    def boom():
        raise RuntimeError('HTTP 429')
    monkeypatch.setattr(bot.live_be, 'balance', boom)
    _refused('429')
    assert 'risk' not in calls


def test_refused_when_there_is_no_equity_baseline(gates, monkeypatch):
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: None)
    _refused('نقطة بداية')


def test_refused_when_the_equity_stop_or_rolling_r_limit_is_tripped(gates, monkeypatch):
    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {
        'daily_loss_blocked': False, 'daily_loss_reason': None,
        'force_manual': True, 'force_manual_reason': 'الرأس مال نزل تحت حد التوقف'})
    _refused('الرأس مال نزل تحت حد التوقف')


def test_refused_when_the_daily_loss_limit_is_tripped(gates, monkeypatch):
    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {
        'daily_loss_blocked': True, 'daily_loss_reason': 'خسارة اليوم -3.2R',
        'force_manual': False, 'force_manual_reason': None})
    _refused('خسارة اليوم')


def test_refused_when_the_risk_check_raises_and_nothing_is_saved(gates, monkeypatch):
    _, saved = gates

    def boom(st):
        raise RuntimeError('boom')
    monkeypatch.setattr(execution, 'live_risk_check', boom)
    _refused('boom')
    assert saved == []


# ---------------- the shutdown marker ----------------

def test_shutdown_cleanup_writes_deploy_reason_and_a_fresh_stamp_on_a_clean_sigterm(monkeypatch):
    bot._SIGTERM_RECEIVED['v'] = True
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: None)
    bot._shutdown_cleanup('h')
    assert bot.STATE['_last_shutdown_reason'] == 'deploy'
    age = (trades.utcnow() - datetime.fromisoformat(bot.STATE['_last_shutdown_at'])).total_seconds()
    assert 0 <= age < 30


def test_sigterm_followed_by_an_exception_out_of_main_is_a_crash_not_a_planned_restart(monkeypatch):
    bot._SIGTERM_RECEIVED['v'] = True
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: None)
    bot._shutdown_cleanup('h', clean_exit=False)
    assert bot.STATE['_last_shutdown_reason'] == 'crash'


def test_marker_roundtrip_a_real_shutdown_then_startup_resumes(gates, monkeypatch):
    bot._SIGTERM_RECEIVED['v'] = True
    monkeypatch.setattr(bot.instance_lock, 'release', lambda h: None)
    bot.STATE['mode'] = 'AUTO'
    bot._shutdown_cleanup('h')
    persisted = dict(bot.STATE)  # what the next process would load
    prev = bot._pop_startup_mode_reset(persisted)
    stamp = persisted.pop('_last_shutdown_at')
    bot.STATE['mode'] = 'MANUAL'  # the import-time reset of the next process
    assert prev == ('AUTO', 'deploy')
    assert bot._try_resume_mode(*prev, stamp) == (True, None)
    assert bot.STATE['mode'] == 'AUTO'


def test_pop_startup_mode_reset_signature_is_unchanged():
    assert bot._pop_startup_mode_reset({'mode': 'AUTO', '_last_shutdown_reason': 'deploy'}) == ('AUTO', 'deploy')


# ---------------- exact Arabic text (G7) ----------------

def test_planned_resume_text_exact():
    assert bot._planned_resume_text('AUTO') == (
        "✅ البوت اتعمله restart عادي (deploy) والوضع رجع زي ما كان: 🤖 تلقائي كامل (AUTO).\n"
        "كل شروط الأمان اتفحصت من جديد وعدّت.")


def test_reset_text_with_a_refusal_reason_exact_and_without_is_unchanged():
    base = bot._startup_mode_reset_text('AUTO', 'deploy')
    assert bot._startup_mode_reset_text('AUTO', 'deploy', why=None) == base
    assert bot._startup_mode_reset_text('AUTO', 'deploy', why='X') == (
        "⚠️ البوت اتعمله restart والوضع رجع يدوي (كان: 🤖 تلقائي كامل (AUTO)).\n"
        "السبب: تم عمل deploy/إعادة تشغيل عادية.\nمنع الرجوع التلقائي للوضع: X\nاستخدم /mode لو عايز ترجّعه.")


# ---------------- through main(): what the user actually sees ----------------

def test_main_resumes_auto_after_a_planned_restart_and_says_so(gates, monkeypatch):
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', fresh_stamp())
    bot.SHUTDOWN.set()
    bot.main()
    texts = [t for t, _ in sent]
    assert bot.STATE['mode'] == 'AUTO'
    assert any(bot._planned_resume_text('AUTO') in t for t in texts)                        # A2: folded into the ONE startup message
    assert [t for t in texts if 'بوت الإشارات اشتغل' in t] == [t for t in texts if bot._planned_resume_text('AUTO') in t] and len([t for t in texts if 'بوت الإشارات اشتغل' in t]) == 1    # the same single message
    assert not any('رجع يدوي' in t for t in texts)


def test_main_stays_manual_and_explains_when_a_gate_fails_on_a_planned_restart(gates, monkeypatch):
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_live_gate_check', lambda: (False, 'المفتاح الحقيقي مرفوض'))
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', fresh_stamp())
    bot.SHUTDOWN.set()
    bot.main()
    texts = [t for t, _ in sent]
    assert bot.STATE['mode'] == 'MANUAL'
    assert any('رجع يدوي' in t and 'منع الرجوع التلقائي للوضع: المفتاح الحقيقي مرفوض' in t for t in texts)


def test_main_after_a_crash_is_the_old_manual_plus_alert(gates, monkeypatch):
    calls, _ = gates
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'crash'))
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', fresh_stamp())
    bot.SHUTDOWN.set()
    bot.main()
    texts = [t for t, _ in sent]
    assert bot.STATE['mode'] == 'MANUAL'
    assert any('رجع يدوي' in t and 'منع الرجوع' not in t for t in texts)
    assert calls == []


# ---------------- review fixes (safety-reviewer on T0.2) ----------------

def test_main_persists_the_consumed_marker_before_anything_else_and_resumes_after_startup(gates, monkeypatch):
    """Finding (marker): the early save comes first. The resume sits at its original late position,
    so the command thread and watchdogs are NOT delayed by its network calls (review finding 1)."""
    order = []
    monkeypatch.setattr(bot, '_safe_save', lambda: order.append('save'))
    monkeypatch.setattr(bot, '_live_gate_check', lambda: order.append('gate') or (True, None))
    _mock_main_startup(monkeypatch)

    class _Recorder:
        def __init__(self, *a, **k):
            pass

        def start(self):
            order.append('thread_start')
    monkeypatch.setattr(bot.threading, 'Thread', _Recorder)
    _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', fresh_stamp())
    bot.SHUTDOWN.set()
    bot.main()
    assert order[0] == 'save', 'the consumed marker must be persisted before anything else'
    assert order.index('thread_start') < order.index('gate'), 'the command thread must not wait for the gates'
    assert bot.STATE['mode'] == 'AUTO'


def test_operator_mode_change_during_the_gate_checks_is_never_overwritten(gates, monkeypatch):
    """Review HIGH: /panic_live or /mode MANUAL arriving while the resume's network calls run."""
    calls, saved = gates
    gen0 = bot._MODE_GEN['v']

    def balance_while_operator_acts():
        bot._set_mode('MANUAL')  # what panic_live_confirm / mode_select do on the command thread
        return {'wallet_balance': 1000.0, 'unrealized_pnl': 0.0}
    monkeypatch.setattr(bot.live_be, 'balance', balance_while_operator_acts)
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp(), gen0)
    assert resumed is False
    assert why == 'الوضع اتغير يدوي (أو بحد أمان) أثناء التحقق - مش هنرجّعه تلقائي.'
    assert bot.STATE['mode'] == 'MANUAL' and saved == []


def test_every_runtime_mode_setter_bumps_the_generation_counter(monkeypatch):
    g = bot._MODE_GEN['v']
    bot._set_mode('CONFIRM')
    assert bot.STATE['mode'] == 'CONFIRM' and bot._MODE_GEN['v'] == g + 1
    bot._set_mode('MANUAL')
    assert bot._MODE_GEN['v'] == g + 2


def test_unchanged_generation_still_resumes(gates):
    gen0 = bot._MODE_GEN['v']
    assert bot._try_resume_mode('CONFIRM', 'deploy', fresh_stamp(), gen0) == (True, None)
    assert bot.STATE['mode'] == 'CONFIRM'


def test_failed_early_save_skips_the_resume_and_says_so(gates, monkeypatch):
    calls, _ = gates
    monkeypatch.setattr(bot, '_safe_save', lambda: False)  # _safe_save swallows disk errors and returns False
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    monkeypatch.setattr(bot, '_STARTUP_SHUTDOWN_AT', fresh_stamp())
    bot.SHUTDOWN.set()
    bot.main()
    assert bot.STATE['mode'] == 'MANUAL' and calls == []
    assert any(bot._startup_mode_reset_text('AUTO', 'deploy', why='مقدرناش نحفظ حالة البوت على الديسك.') in t for t, _ in sent)


def test_main_persists_the_consumed_marker_even_when_there_is_nothing_to_resume(gates, monkeypatch):
    order = []
    monkeypatch.setattr(bot, '_safe_save', lambda: order.append('save'))
    _mock_main_startup(monkeypatch)
    _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'crash'))
    bot.SHUTDOWN.set()
    bot.main()
    assert order and order[0] == 'save'


def test_a_timezone_aware_or_odd_stamp_never_raises_and_is_treated_as_unknown(gates):
    calls, _ = gates
    aware = datetime.fromisoformat('2026-11-11T10:00:00+00:00').isoformat()
    for bad in (aware, '2026-13-45T99:99', 12345):
        assert bot._try_resume_mode('AUTO', 'deploy', bad) == (False, None)
    assert bot.STATE['mode'] == 'MANUAL' and calls == []


def test_refused_through_the_REAL_one_way_check_when_the_position_mode_call_fails(gates, monkeypatch):
    """The fixture mocks live_startup_check; put the real one back (explicitly, no monkeypatch.undo())
    and make the position-mode call fail - blocked['hedge'] is set True on any failure to verify."""
    monkeypatch.setattr(execution, 'live_startup_check', _real_live_startup_check)
    monkeypatch.setattr(execution.live_be, 'enabled', lambda: True)

    def boom():
        raise RuntimeError('timeout')
    monkeypatch.setattr(execution.live_be, 'position_mode', boom)
    monkeypatch.setattr(execution.telegram, 'send', lambda *a, **k: 1)
    monkeypatch.setitem(execution._LIVE_CTX.blocked, 'hedge', False)
    _refused('One-way')


_real_live_startup_check = execution.live_startup_check


# ---------------- G7: exact text of every refusal reason ----------------

def _why(gates_fixture, monkeypatch, **patches):
    for name, value in patches.items():
        obj, attr = name.split('__')
        monkeypatch.setattr({'bot': bot, 'execution': execution, 'config': config}[obj], attr, value)
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())
    assert resumed is False
    return why


def test_refusal_texts_exact(gates, monkeypatch):
    assert _why(gates, monkeypatch, config__RESUME_MODE_AFTER_PLANNED_RESTART=False) ==         'الرجوع التلقائي مقفول (RESUME_MODE_AFTER_PLANNED_RESTART=false).'
    monkeypatch.setattr(config, 'RESUME_MODE_AFTER_PLANNED_RESTART', True)

    monkeypatch.setitem(execution._LIVE_CTX.blocked, 'hedge', True)
    assert bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1] ==         'حساب Binance الحقيقي مش في One-way Mode (أو معرفناش نتحقق).'
    monkeypatch.setitem(execution._LIVE_CTX.blocked, 'hedge', False)

    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: None)
    assert bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1] == 'نقطة بداية رأس المال مش متحددة.'
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: 1000.0)

    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {
        'daily_loss_blocked': False, 'daily_loss_reason': None, 'force_manual': True, 'force_manual_reason': 'R1'})
    assert bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1] == 'حد أمان متفعّل: R1'

    monkeypatch.setattr(execution, 'live_risk_check', lambda st: {
        'daily_loss_blocked': True, 'daily_loss_reason': 'R2', 'force_manual': False, 'force_manual_reason': None})
    monkeypatch.setattr(config, 'DAILY_LIMIT_AUTO_RESUME', False)                       # flag off = the old text exactly, nothing remembered
    assert bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1] == 'حد الخسارة اليومي متفعّل: R2'
    assert 'pending_daily_resume' not in bot.STATE
    monkeypatch.setattr(config, 'DAILY_LIMIT_AUTO_RESUME', True)                        # default ON: the same reason, plus the promise to come back at 00:00 UTC
    why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1]
    assert why.startswith('حد الخسارة اليومي متفعّل: R2\n') and 'تلقائي بعد 00:00 UTC' in why and bot.STATE['pending_daily_resume']['mode'] == 'AUTO'
    bot.STATE.pop('pending_daily_resume', None)

    def boom(st):
        raise RuntimeError('boom')
    monkeypatch.setattr(execution, 'live_risk_check', boom)
    assert bot._try_resume_mode('AUTO', 'deploy', fresh_stamp())[1] == 'فشل التحقق من شروط الأمان (boom).'


def test_unexpected_crash_of_the_resume_in_main_is_reported_exactly(gates, monkeypatch):
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)

    def boom(*a):
        raise RuntimeError('kaboom')
    monkeypatch.setattr(bot, '_try_resume_mode', boom)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    bot.SHUTDOWN.set()
    bot.main()
    assert bot.STATE['mode'] == 'MANUAL'
    assert any(bot._startup_mode_reset_text('AUTO', 'deploy', why='فشل غير متوقع (kaboom).') in t for t, _ in sent)


def test_explicit_manual_tap_while_already_manual_vetoes_a_resume_still_checking(gates, monkeypatch):
    """Safety-reviewer finding: 'stay MANUAL' pressed during a planned restart must not be undone."""
    _, edited, answered = _capture_telegram(monkeypatch)
    gen0 = bot._MODE_GEN['v']
    from test_mode import cq
    bot.handle_callback(cq('MANUAL', 'mode_select'))
    assert bot._MODE_GEN['v'] == gen0 + 1
    resumed, why = bot._try_resume_mode('AUTO', 'deploy', fresh_stamp(), gen0)
    assert resumed is False and bot.STATE['mode'] == 'MANUAL'


def test_failed_early_save_on_a_crash_restart_does_not_blame_the_disk_in_the_alert(gates, monkeypatch):
    monkeypatch.setattr(bot, '_safe_save', lambda: False)
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'crash'))
    bot.SHUTDOWN.set()
    bot.main()
    texts = [t for t, _ in sent]
    assert any(bot._startup_mode_reset_text('AUTO', 'crash') in t for t in texts)
    assert not any('مقدرناش نحفظ' in t for t in texts)
