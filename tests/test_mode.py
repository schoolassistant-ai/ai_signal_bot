"""Phase 3: the live-execution mode state machine (MANUAL/CONFIRM/AUTO), /mode, /status, the
two-step confirm for switching to CONFIRM/AUTO, the hard gate (LIVE_TRADING_ENABLED + the live
key's startup permission check), and /panic_live."""
from datetime import timedelta

import config
import bot
import binance_live_execution as live_be
import trades
from test_production_bugs import cq


def _enable_live_gate(monkeypatch, ok=True, reasons=None, balance=None):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'live-key')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 'live-secret')
    monkeypatch.setattr(live_be, 'check_live_key_restrictions', lambda: (ok, reasons or []))
    # The mode_confirm step auto-snapshots the equity baseline (a real balance() call) the first
    # time CONFIRM/AUTO is switched on - give it a default so tests that don't care about the
    # baseline itself don't need to mock this separately just to get past that step.
    bal = balance or {'wallet_balance': 1000.0, 'unrealized_pnl': 0.0}
    monkeypatch.setattr(live_be, 'balance', lambda: bal)


def _capture_telegram(monkeypatch):
    sent, edited, answered = [], [], []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append((text, reply_markup)) or 1)
    monkeypatch.setattr(bot.telegram, 'edit_message',
                        lambda mid, text, reply_markup=None: edited.append((text, reply_markup)))
    monkeypatch.setattr(bot.telegram, 'answer_callback',
                        lambda cid, text=None, show_alert=False: answered.append((text, show_alert)))
    return sent, edited, answered


# ---------------- default mode ----------------

def test_mode_defaults_to_manual():
    assert bot.STATE.get('mode') == 'MANUAL'


# ---------------- /mode command ----------------

def test_mode_command_shows_current_mode_and_three_buttons(monkeypatch):
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/mode', 'chat': {'id': '555'}})
    assert len(sent) == 1
    text, markup = sent[0]
    assert 'MANUAL' in text
    buttons = [b for row in markup['inline_keyboard'] for b in row]
    datas = {b['callback_data'] for b in buttons}
    assert {'mode_select:MANUAL', 'mode_select:CONFIRM', 'mode_select:AUTO'} <= datas
    assert {f'default_plan_select:{p}' for p in ('TP1', 'TP2', 'TP3', 'CURRENT')} <= datas


def test_mode_buttons_mark_only_the_actually_selected_mode(monkeypatch):
    """Real UX bug: CONFIRM's own label used to start with '✅' too, so '✅ 📝 يدوي' (selected)
    and '✅ تأكيد بزر' (not selected) both showed a checkmark - indistinguishable at a glance.
    Exactly one button (the current mode) must carry the selection marker, and no OTHER mode's
    own label may coincidentally contain it."""
    bot.STATE['mode'] = 'MANUAL'
    buttons = {b['callback_data']: b['text'] for row in bot._mode_buttons()['inline_keyboard'] for b in row}

    assert buttons['mode_select:MANUAL'].startswith('● ')
    assert not buttons['mode_select:CONFIRM'].startswith('● ')
    assert not buttons['mode_select:AUTO'].startswith('● ')
    assert '●' not in buttons['mode_select:CONFIRM']
    assert '●' not in buttons['mode_select:AUTO']


def test_mode_buttons_selection_marker_moves_with_the_current_mode(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    buttons = {b['callback_data']: b['text'] for row in bot._mode_buttons()['inline_keyboard'] for b in row}

    assert buttons['mode_select:CONFIRM'].startswith('● ')
    assert not buttons['mode_select:MANUAL'].startswith('● ')
    assert not buttons['mode_select:AUTO'].startswith('● ')


def test_confirm_label_itself_never_contains_a_checkmark_emoji(monkeypatch):
    """The actual root cause: CONFIRM's label used '✅' as decoration, colliding with the
    selection-marker emoji used elsewhere - regardless of which mode is selected, CONFIRM's own
    label must never contain '✅'."""
    assert '✅' not in bot.MODE_LABELS['CONFIRM']


# ---------------- switching to MANUAL: no confirm needed ----------------

def test_switching_to_manual_applies_immediately_no_confirm_step(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'AUTO'
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('MANUAL', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert len(edited) == 1  # applied directly, not a confirm prompt
    assert 'mode_confirm' not in str(edited[0][1])


def test_selecting_the_already_current_mode_is_a_no_op(monkeypatch):
    bot.STATE['mode'] = 'MANUAL'
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('MANUAL', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert edited == []  # nothing re-sent, just an answered toast
    assert len(answered) == 1


# ---------------- switching to CONFIRM/AUTO: two-step confirm ----------------

def test_switching_to_confirm_shows_a_two_step_prompt_and_does_not_apply_yet(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'MANUAL'
    _, edited, _ = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('CONFIRM', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'  # NOT applied yet
    assert len(edited) == 1
    text, markup = edited[0]
    buttons = {b['callback_data'] for row in markup['inline_keyboard'] for b in row}
    assert buttons == {'mode_confirm:CONFIRM', 'mode_confirm:cancel'}


def test_confirming_the_second_step_actually_applies_the_mode(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'MANUAL'
    _, edited, _ = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'AUTO'
    assert 'AUTO' in edited[-1][0]


def test_cancelling_the_second_step_leaves_mode_unchanged(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('cancel', 'mode_confirm'))
    assert bot.STATE['mode'] == 'MANUAL'


# ---------------- the hard gate: LIVE_TRADING_ENABLED ----------------

def test_switching_to_confirm_is_refused_when_live_trading_disabled(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    bot.STATE['mode'] = 'MANUAL'
    sent, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('CONFIRM', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert edited == []  # never reaches the confirm-prompt step
    assert any('LIVE_TRADING_ENABLED' in t for t, _ in sent)


def test_switching_to_auto_is_refused_when_live_trading_disabled(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    bot.STATE['mode'] = 'MANUAL'
    sent, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert any('LIVE_TRADING_ENABLED' in t for t, _ in sent)


def test_switching_is_refused_when_the_live_key_check_fails(monkeypatch):
    _enable_live_gate(monkeypatch, ok=False, reasons=['withdrawals are enabled on this key'])
    bot.STATE['mode'] = 'MANUAL'
    sent, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('CONFIRM', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert edited == []
    assert any('withdrawals are enabled' in t for t, _ in sent)


def test_switching_is_refused_when_live_keys_are_missing(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', '')
    bot.STATE['mode'] = 'MANUAL'
    sent, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('CONFIRM', 'mode_select'))
    assert bot.STATE['mode'] == 'MANUAL'


def test_the_confirm_step_itself_re_checks_the_gate_defensively(monkeypatch):
    """Simulates the gate flipping to false in the window between step 1 and step 2 (e.g. the key
    somehow lost a permission) - the confirm step must refuse too, not just trust that step 1
    already passed."""
    _enable_live_gate(monkeypatch, ok=False, reasons=['IP restriction was just removed'])
    bot.STATE['mode'] = 'MANUAL'
    _, edited, _ = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))  # jump straight to the confirm step
    assert bot.STATE['mode'] == 'MANUAL'
    assert any('IP restriction' in t for t, _ in edited)


# ---------------- gated to TELEGRAM_CHAT_ID ----------------

def test_mode_callback_from_a_different_chat_is_ignored_entirely(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'MANUAL'
    sent, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_select', chat_id='999'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert sent == [] and edited == [] and answered == []


# ---------------- /status shows the mode ----------------

def test_status_shows_the_current_mode(monkeypatch):
    bot.STATE['mode'] = 'CONFIRM'
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/status', 'chat': {'id': '555'}})
    assert any('CONFIRM' in t for t, _ in sent)


# ---------------- /panic_live ----------------

def test_panic_live_when_disabled_tells_the_user(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', False)
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/panic_live', 'chat': {'id': '555'}})
    assert len(sent) == 1 and 'متوقف' in sent[0][0]


def test_panic_live_two_step_confirm_closes_only_live_and_sets_manual(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'AUTO'
    monkeypatch.setattr(bot.execution, 'live_panic', lambda st: ['BTCUSDT'])
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('yes', 'panic_live_confirm'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert any('BTCUSDT' in t for t, _ in edited)


def test_panic_live_cancel_leaves_mode_and_positions_untouched(monkeypatch):
    _enable_live_gate(monkeypatch)
    bot.STATE['mode'] = 'AUTO'
    calls = []
    monkeypatch.setattr(bot.execution, 'live_panic', lambda st: calls.append(1))
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('no', 'panic_live_confirm'))
    assert bot.STATE['mode'] == 'AUTO'
    assert calls == []


# ---------------- startup mode-reset alert: never silently come back CONFIRM/AUTO ----------------

def test_pop_startup_mode_reset_returns_none_when_previous_mode_was_manual():
    assert bot._pop_startup_mode_reset({'mode': 'MANUAL'}) is None


def test_pop_startup_mode_reset_returns_none_for_a_fresh_state_with_no_mode_key_at_all():
    assert bot._pop_startup_mode_reset({'open': [], 'closed': []}) is None


def test_pop_startup_mode_reset_captures_auto_and_consumes_a_known_deploy_reason():
    state = {'mode': 'AUTO', '_last_shutdown_reason': 'deploy'}
    assert bot._pop_startup_mode_reset(state) == ('AUTO', 'deploy')
    assert '_last_shutdown_reason' not in state  # one-shot: must not leak into a later restart


def test_pop_startup_mode_reset_captures_confirm_with_no_reason_known():
    state = {'mode': 'CONFIRM'}
    assert bot._pop_startup_mode_reset(state) == ('CONFIRM', None)


def test_startup_mode_reset_text_mentions_previous_mode_reason_and_the_mode_command():
    text = bot._startup_mode_reset_text('AUTO', 'deploy')
    assert bot.MODE_LABELS['AUTO'] in text
    assert 'deploy' in text
    assert '/mode' in text


def test_startup_mode_reset_text_treats_an_unknown_reason_the_same_as_a_crash():
    crash_text = bot._startup_mode_reset_text('CONFIRM', 'crash')
    unknown_text = bot._startup_mode_reset_text('CONFIRM', None)
    assert 'crash' in crash_text and 'crash' in unknown_text
    assert bot.MODE_LABELS['CONFIRM'] in unknown_text


def _mock_main_startup(monkeypatch):
    """Everything test_graceful_shutdown.py's main()-skips-the-loop test mocks, reused here so
    bot.main() can run to completion (with SHUTDOWN already set) without touching the network."""
    class _NoOpThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(bot.threading, 'Thread', _NoOpThread)
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: [])
    monkeypatch.setattr(bot.research, 'start_liquidation_stream', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(bot.account_sync, 'start_user_stream', lambda st: None)
    monkeypatch.setattr(bot.execution, 'startup_check', lambda: None)
    monkeypatch.setattr(bot.execution, 'recover_orphaned_entries', lambda st: None)
    monkeypatch.setattr(bot.execution, 'start_user_stream', lambda st: None)
    monkeypatch.delenv('RUN_NOW', raising=False)


def test_main_sends_the_mode_reset_alert_on_startup_when_the_previous_mode_was_auto(monkeypatch):
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', ('AUTO', 'deploy'))
    bot.SHUTDOWN.set()

    bot.main()

    texts = [t for t, _ in sent]
    assert any(bot.MODE_LABELS['AUTO'] in t and '/mode' in t and 'deploy' in t for t in texts)


def test_main_sends_no_mode_reset_alert_when_the_previous_mode_was_already_manual(monkeypatch):
    _mock_main_startup(monkeypatch)
    sent, _, _ = _capture_telegram(monkeypatch)
    monkeypatch.setattr(bot, '_STARTUP_MODE_RESET', None)
    bot.SHUTDOWN.set()

    bot.main()

    texts = [t for t, _ in sent]
    assert not any('رجع يدوي' in t for t in texts)


# ---------------- default exit plan (B5): /mode's extra row + default_plan_select ----------------

def test_default_plan_defaults_to_config_value():
    assert bot._default_plan() == config.DEFAULT_EXIT_PLAN


def test_default_plan_select_updates_state_and_marker(monkeypatch):
    bot.STATE.pop('default_exit_plan', None)
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('TP2', 'default_plan_select'))
    assert bot.STATE['default_exit_plan'] == 'TP2'
    assert answered
    buttons = {b['callback_data']: b['text'] for row in edited[-1][1]['inline_keyboard'] for b in row}
    assert buttons['default_plan_select:TP2'].startswith('● ')
    assert not buttons['default_plan_select:TP1'].startswith('● ')


def test_default_plan_select_rejects_an_unknown_plan(monkeypatch):
    bot.STATE.pop('default_exit_plan', None)
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('NOTAPLAN', 'default_plan_select'))
    assert 'default_exit_plan' not in bot.STATE


# ---------------- /plan command ----------------

def _open_signal(sym='PLANUSDT', status='taken', exec_status=None, live_status=None):
    sig = trades.new_signal(sym, sym.replace('USDT', ''), 0.01, 'LONG', trades.utcnow() - timedelta(hours=1),
                            100.0, 1.0, 0.5, sym)
    sig['user_status'] = status
    if exec_status:
        sig['exec_status'] = exec_status
    if live_status:
        sig['live_status'] = live_status
    bot.STATE['open'].append(sig)
    return sig


def test_plan_command_changes_a_taken_signals_plan(monkeypatch):
    sig = _open_signal()
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/plan PLAN TP1', 'chat': {'id': '555'}})
    assert sig['exit_plan'] == 'TP1'
    assert any('TP1' in t for t, _ in sent)


def test_plan_command_finds_an_auto_opened_signal_never_taken_at_layer_b(monkeypatch):
    """AUTO-mode executes at send time, before the user ever presses take/skip - the signal is
    still 'pending' at layer B, but find_open_for_plan must still find it via live_status=='open',
    and /plan must call the live engine's own rebalance immediately (not just update the stored
    plan and wait for the next scheduled reconcile)."""
    sig = _open_signal(status='pending', live_status='open')
    calls = []
    monkeypatch.setattr(bot.execution, 'live_rebalance_tp_legs', lambda s, fsym: calls.append((s['id'], fsym)))
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/plan PLAN TP3', 'chat': {'id': '555'}})
    assert sig['exit_plan'] == 'TP3'
    assert calls == [(sig['id'], 'PLANUSDT')]
    assert any('✅' in t for t, _ in sent)


def test_plan_command_reports_when_the_immediate_rebalance_itself_fails(monkeypatch):
    sig = _open_signal(status='pending', exec_status='open')
    monkeypatch.setattr(bot.execution, 'rebalance_tp_legs',
                        lambda s, fsym: (_ for _ in ()).throw(RuntimeError('exchange down')))
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/plan PLAN TP3', 'chat': {'id': '555'}})
    assert sig['exit_plan'] == 'TP3'  # the stored plan still changes even if the live rebalance fails
    assert any('⚠️' in t for t, _ in sent)


def test_plan_command_rejects_an_unknown_plan(monkeypatch):
    sig = _open_signal()
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/plan PLAN NOTAPLAN', 'chat': {'id': '555'}})
    assert sig['exit_plan'] == config.DEFAULT_EXIT_PLAN  # unchanged
    assert any('استخدم' in t for t, _ in sent)


def test_plan_command_reports_no_signal_found(monkeypatch):
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/plan NOPE TP1', 'chat': {'id': '555'}})
    assert any('مفيش' in t for t, _ in sent)


def test_plan_command_does_not_find_a_pending_signal_with_no_real_position():
    _open_signal(status='pending')
    assert trades.find_open_for_plan(bot.STATE, 'PLAN') is None


# ---------------- QA Q5: MODE_SWITCH_SAFETY_GATES ----------------

def test_q5_flag_defaults_off():
    assert config.MODE_SWITCH_SAFETY_GATES is False and 'MODE_SWITCH_SAFETY_GATES' in config.FEATURE_FLAGS


def test_q5_manual_switch_is_refused_while_a_safety_gate_is_active(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(config, 'MODE_SWITCH_SAFETY_GATES', True)
    monkeypatch.setattr(bot, '_resume_safety_gates', lambda: (False, 'حد الخسارة اليومي متفعّل: test', True))
    bot.STATE['mode'] = 'MANUAL'
    _, edited, answered = _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'MANUAL'
    assert 'حد الخسارة اليومي' in edited[-1][0] and answered[-1][1] is True


def test_q5_manual_switch_passes_when_the_gates_are_clear(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(config, 'MODE_SWITCH_SAFETY_GATES', True)
    monkeypatch.setattr(bot, '_resume_safety_gates', lambda: (True, None, False))
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('CONFIRM', 'mode_confirm'))
    assert bot.STATE['mode'] == 'CONFIRM'


def test_q5_flag_off_does_not_run_the_gates(monkeypatch):
    _enable_live_gate(monkeypatch)
    monkeypatch.setattr(bot, '_resume_safety_gates', lambda: (_ for _ in ()).throw(AssertionError('gates must not run')))
    bot.STATE['mode'] = 'MANUAL'
    _capture_telegram(monkeypatch)
    bot.handle_callback(cq('AUTO', 'mode_confirm'))
    assert bot.STATE['mode'] == 'AUTO'
