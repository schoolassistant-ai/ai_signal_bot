"""QA #2/#10/#11/#12: every Telegram update goes through dispatch_update; only the OWNER (sender id) in the owner chat gets through."""
import pytest

import bot
import config

COMMANDS = ['/s', '/status', '/stats', '/close BTCUSDT', '/plan X TP1', '/testtp1', '/testsignal', '/pause', '/resume', '/model', '/account',
            '/orders', '/exec_debug', '/repair_costs apply', '/repair_user_r apply', '/e2e', '/mode', '/reset_baseline', '/stop_all', '/panic_live',
            '/panic', '/help', '/start', '/more', '/trades', '/export_trades', '/health', '/flags', '/export_research', '/research', '/dump',
            '/backup', '/sendlog', '/shadow', '/import_model', '/spotfeed', '/reconcile', '/drift', '/weight', '/promote', '/set_risk 0.2',
            '/set_leverage 5', '/set_max_trades 2', '/reset_risk', '/retire_model x', '/rollback_model', '/restore', '/s@SomeBot', '/set_risk@SomeBot 0.2']
CALLBACKS = ['t_take:1', 't_skip:1', 't_close:1', 't_exit_tp1:1', 't_hold:1', 'panic_confirm', 'panic_live_confirm:yes', 'e2e_confirm_yes', 'e2e_confirm_no',
             'reset_baseline_confirm:yes', 'default_plan_select:TP1', 'mode_select:AUTO', 'mode_confirm:AUTO', 'live_execute_TP1:1', 'take_TP1:1', 'skip:1',
             'close:1', 'restore_confirm', 'import_confirm', 'promote1:x', 'promote2:x', 'close_live_confirm:1', 'close_live_cancel:1']
OWNER = 555


@pytest.fixture
def seen(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', str(OWNER))
    calls = {'msg': [], 'cb': []}
    monkeypatch.setattr(bot, 'handle_message', lambda m: calls['msg'].append(m))
    monkeypatch.setattr(bot, 'handle_callback', lambda c: calls['cb'].append(c))
    monkeypatch.setattr(bot, '_handle_chatid', lambda m: calls.setdefault('chatid', []).append(m))
    return calls


def _msg(text, sender=OWNER, chat=OWNER, **extra):
    m = {'text': text, 'from': {'id': sender}, 'chat': {'id': chat}}
    m.update(extra)
    return {'update_id': 1, 'message': m}


def _cb(data, sender=OWNER, chat=OWNER):
    return {'update_id': 1, 'callback_query': {'id': 'c', 'data': data, 'from': {'id': sender}, 'message': {'message_id': 9, 'chat': {'id': chat}}}}


@pytest.mark.parametrize('text', COMMANDS)
def test_owner_command_passes_and_non_owner_gets_silence(seen, text):
    bot.dispatch_update(_msg(text))
    assert len(seen['msg']) == 1
    bot.dispatch_update(_msg(text, sender=777))               # a non-owner INSIDE the owner chat
    bot.dispatch_update(_msg(text, sender=777, chat=777))     # a non-owner in their own chat
    bot.dispatch_update(_msg(text, chat=-100123))             # the owner in a group
    bot.dispatch_update({'update_id': 1, 'message': {'text': text, 'chat': {'id': OWNER}}})  # no sender at all
    assert len(seen['msg']) == 1


@pytest.mark.parametrize('data', CALLBACKS)
def test_owner_button_passes_and_non_owner_gets_silence(seen, data):
    bot.dispatch_update(_cb(data))
    assert len(seen['cb']) == 1
    bot.dispatch_update(_cb(data, sender=777))
    bot.dispatch_update(_cb(data, sender=777, chat=777))
    bot.dispatch_update(_cb(data, chat=-100123))
    assert len(seen['cb']) == 1


def test_forwarded_messages_are_ignored(seen):
    for key, val in (('forward_origin', {'type': 'user'}), ('forward_from', {'id': 9}), ('forward_from_chat', {'id': 9}), ('forward_date', 1), ('forward_sender_name', 'x')):
        bot.dispatch_update(_msg('/pause', **{key: val}))
    assert seen['msg'] == []


def test_group_owner_id_fails_closed(monkeypatch, seen):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '-100123')
    bot.dispatch_update(_msg('/pause', sender=-100123, chat=-100123))
    bot.dispatch_update(_cb('mode_confirm:AUTO', sender=-100123, chat=-100123))
    assert seen['msg'] == [] and seen['cb'] == []


@pytest.mark.parametrize('owner', ['', '  ', 'abc', '0'])
def test_unset_or_bad_owner_id_dispatches_nothing(monkeypatch, seen, owner):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', owner)
    bot.dispatch_update(_msg('/pause', sender='', chat=''))
    bot.dispatch_update({'update_id': 1, 'callback_query': {'id': 'c', 'data': 'panic_live_confirm:yes'}})   # a message-less callback
    assert seen['msg'] == [] and seen['cb'] == []


def test_handle_callback_itself_fails_closed_without_owner(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '')
    sent = []
    monkeypatch.setattr(bot.telegram, 'answer_callback', lambda *a, **k: sent.append(a), raising=False)
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: sent.append(a))
    bot.handle_callback({'id': 'c', 'data': 'panic_live_confirm:yes'})
    assert sent == []


def test_chatid_stays_sender_only(seen):
    bot.dispatch_update(_msg('/chatid', chat=-100123))
    assert len(seen['chatid']) == 1
