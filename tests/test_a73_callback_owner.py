"""A73: handle_callback re-checks the owner (sender and chat) at the top: a button press from anyone else does nothing, whichever confirm it carries."""
import pytest

import bot
import config

OWNER = 555          # conftest: TELEGRAM_CHAT_ID=555


def _cq(data, sender, chat=OWNER):
    cq = {'id': 'cb1', 'data': data, 'message': {'message_id': 9, 'chat': {'id': chat}, 'text': 'x'}}
    if sender is not None:
        cq['from'] = {'id': sender}
    return cq


@pytest.fixture
def spy(monkeypatch):
    calls = {'answer': [], 'edit': [], 'send': [], 'panic': [], 'baseline': [], 'mode': []}
    monkeypatch.setattr(bot.telegram, 'answer_callback', lambda *a, **k: calls['answer'].append(a))
    monkeypatch.setattr(bot.telegram, 'edit_message', lambda *a, **k: calls['edit'].append(a))
    monkeypatch.setattr(bot.telegram, 'send', lambda *a, **k: calls['send'].append(a) or 1)
    monkeypatch.setattr(bot, '_safe_save', lambda: calls['baseline'].append('save'))
    before = dict(bot.STATE)
    yield calls, before


@pytest.mark.parametrize('data', ['panic_live_confirm:yes', 'reset_baseline_confirm:yes', 'mode_confirm:AUTO', 'mode_confirm:MANUAL', 'panic_confirm:yes', 'take:abc'])
@pytest.mark.parametrize('sender', [999, None])
def test_a_non_owner_press_does_nothing(spy, data, sender):
    calls, before = spy
    bot.handle_callback.__wrapped__(_cq(data, sender))
    assert calls['answer'] == [] and calls['edit'] == [] and calls['send'] == [] and calls['baseline'] == []
    assert dict(bot.STATE) == before


def test_owner_sender_in_a_foreign_chat_does_nothing(spy):
    calls, _ = spy
    bot.handle_callback.__wrapped__(_cq('reset_baseline_confirm:yes', OWNER, chat=-100123))
    assert calls['answer'] == [] and calls['edit'] == []


def test_the_owner_still_gets_an_answer(spy):
    calls, _ = spy
    bot.handle_callback.__wrapped__(_cq('t_hold:x', OWNER))
    assert len(calls['answer']) == 1, 'the owner path is unchanged'


def test_a_group_style_negative_owner_id_is_refused(monkeypatch, spy):
    calls, _ = spy
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '-100777')
    bot.handle_callback.__wrapped__(_cq('t_hold:x', -100777, chat=-100777))
    assert calls['answer'] == []
