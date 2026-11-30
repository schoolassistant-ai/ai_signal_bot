"""A15: the friends' channel (broadcast.py). Three message types only, built from the signal's own market fields; nothing of Ahmed's account/actions; failure isolation; default OFF;
no command handler / no reading of updates. No network (requests.post is faked)."""
import inspect
import logging
import queue

import pytest

import bot
import broadcast as B
import config
import trades
from test_auto_messages import _sig

SECRET = 'SECRETVALUE123:abcdef'


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', True)
    monkeypatch.setattr(config, 'BROADCAST_BOT_TOKEN', SECRET)
    monkeypatch.setattr(config, 'BROADCAST_CHAT_ID', '-1001234567890')
    B._reset_for_tests()
    monkeypatch.setattr(B, '_ensure_thread', lambda: None)               # tests drain the queue by hand: no sender thread
    yield
    B._reset_for_tests()


def _drain():
    out = []
    while True:
        try:
            out.append(B._q.get_nowait())
        except queue.Empty:
            return out


POISON = dict(live_qty=777.77, live_status='open', exec_status='open', user_status='taken', balance_at_entry=424242.0, live_risk_usd=3.14159, live_entry_price=9.87654,
              live_realized_pnl_usdt=55.55, message_text='AUTO live testnet $ رصيد 424242', p1={'balance': 424242}, live_leverage=5, real_pnl_usdt=12.34, mode='AUTO')
BANNED = ['$', 'qty', 'الكمية', 'الهامش', 'التصفية', 'رصيد', 'مخاطرة', 'رافعة', 'AUTO', 'MANUAL', 'CONFIRM', 'testnet', 'Testnet', 'live', 'حقيقي', 'Binance', 'مصدر', 'دخلت', 'مدخلتش',
          'خلصت', 'تتبع', 'تجربة', 'balance', '777.77', '424242', '3.14159', '9.87654', '55.55', '12.34']


def test_default_is_off_and_nothing_happens(monkeypatch):
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', False)
    s = _sig(plan='CURRENT')
    B.on_signal(s)
    B.on_event(s, {'kind': 'sl'})
    assert _drain() == [] and B.enabled() is False
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', True)
    monkeypatch.setattr(config, 'BROADCAST_CHAT_ID', '')
    assert B.enabled() is False                                           # on without a chat id = off
    import os
    assert "BROADCAST_ENABLED = _b('BROADCAST_ENABLED', False)" in open(os.path.join(os.path.dirname(os.path.dirname(__file__)), 'config.py'), encoding='utf-8').read()


def test_the_current_card_has_the_signal_fields_and_the_new_target_names():
    s = _sig(plan='CURRENT')
    B.on_signal(s)
    (t,) = _drain()
    assert t.startswith('🔴 <b>SHORT</b>  <b>NEARUSDT</b>') and '💵 <b>الدخول:</b>' in t and '🛑 <b>Stop Loss:</b>' in t
    assert '🎯 <b>هدف 1:</b>' in t and '، +2R)  ← نص الصفقة' in t and '🎯 <b>هدف 2:</b>' in t and '، +3R)  ← النص التاني' in t
    assert 'لو ما وصلش لحد' in t and 'اقفل اللي فاضل (48 ساعة)' in t and 'TP' not in t
    B.on_signal(s)
    assert _drain() == []                                                 # once per signal


def test_the_card_never_carries_anything_of_ahmeds_account_or_actions():
    s = _sig(plan='CURRENT', **POISON)
    B.on_signal(s)
    B.on_event(s, {'kind': 'tp2', 'price': s['tp'][1], 'text': 'LIVE $ 5 qty'})
    B.on_event(s, {'kind': 'sl', 'price': s['sl'], 'text': 'testnet balance'})
    texts = _drain()
    assert len(texts) == 3
    for t in texts:
        for w in BANNED:
            assert w not in t, (w, t)


def test_the_message_is_built_from_the_view_only():
    s = _sig(plan='CURRENT', **POISON)
    v = B._view(s)
    assert set(v) == set(B._VIEW_KEYS) | {'tp'}
    s2 = {k: s[k] for k in list(B._VIEW_KEYS) + ['tp', 'base', 'remaining']}          # a record with NO other field renders the same card
    assert B.card_text(s2) == B.card_text(s)


def test_three_message_types_only():
    s = _sig(plan='CURRENT')
    B.on_signal(s)
    for kind in ('time', 'tp1', 'foo', 'nodata'):
        B.on_event(s, {'kind': kind, 'price': 1.0, 'text': 'x'})          # the 48 h exit, a level the default plan does not close at, anything else: not broadcast
    assert len(_drain()) == 1                                             # only the card
    B.on_event(s, {'kind': 'tp2'})
    B.on_event(s, {'kind': 'tp2'})                                        # twice: once
    B.on_event(s, {'kind': 'tp3'})
    B.on_event(s, {'kind': 'sl'})
    B.on_event(s, {'kind': 'sl'})
    hit1, hit2, sl = _drain()
    assert hit1.startswith('🎯 <b>NEARUSDT</b>: هدف 1 اتحقق عند <code>') and '(+2R) ← نص الصفقة' in hit1
    assert hit2.startswith('🎯 <b>NEARUSDT</b>: هدف 2 اتحقق') and '(+3R) ← النص التاني' in hit2
    assert sl == '🛑 <b>NEARUSDT</b>: ضرب الـ SL (بعد ما هدف 1 و' + 'هدف 2 اتحقق)'


def test_a_plain_sl_says_nothing_about_targets_and_a_signal_without_a_card_is_never_announced():
    s = _sig(plan='CURRENT')
    B.on_event(s, {'kind': 'sl'})                                         # the friends never saw this signal's card
    assert _drain() == []
    B.on_signal(s)
    _drain()
    B.on_event(s, {'kind': 'sl'})
    assert _drain() == ['🛑 <b>NEARUSDT</b>: ضرب الـ SL']


def test_the_plan_is_the_one_on_the_card_even_if_the_plan_changes_later():
    s = _sig(plan='TP2')
    B.on_signal(s)
    _drain()
    s['exit_plan'] = 'TP1'                                                # Ahmed changes his plan: the channel keeps the card's plan
    B.on_event(s, {'kind': 'tp1'})
    B.on_event(s, {'kind': 'tp2'})
    a, b = _drain()
    assert 'هدف 1 اتحقق' in a and 'هدف 2 اتحقق' in b


def test_the_single_target_plan_card_and_hit():
    s = _sig(plan='TP1')
    B.on_signal(s)
    B.on_event(s, {'kind': 'tp1'})
    card, hit = _drain()
    assert '🎯 <b>الهدف:</b>' in card and '، +1R)  ← كل الصفقة' in card and 'الهدف اتحقق' in hit


def test_a_1000x_symbol_shows_the_futures_contract_price():
    s = _sig(sym='PEPEUSDT', plan='CURRENT', entry=0.0033264, atr=0.0001, fut=3.33)
    s['price_scale'] = 1000
    s['tick'] = 1e-7
    B.on_signal(s)
    (t,) = _drain()
    assert '<code>3.33' in t and '0.0033264' not in t


# ---------------------------------------------------------------- the sender
class Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._b = code, body or {}

    def json(self):
        return self._b


def test_the_disclaimer_is_the_first_message_and_only_once(monkeypatch):
    sent = []
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: sent.append(json['text']) or Resp())
    assert B.send_one('card 1', sleep=lambda s: None) is True
    assert B.send_one('card 2', sleep=lambda s: None) is True
    assert sent == [B.DISCLAIMER, 'card 1', 'card 2'] and B.DISCLAIMER == 'مش نصيحة مالية - كل واحد مسؤول عن قراره وفلوسه - النتايج اللي فاتت مش ضمان'
    B._state = None                                                       # a restart: remembered from the file
    assert B.send_one('card 3', sleep=lambda s: None) is True and sent[-2:] == ['card 2', 'card 3'] and sent.count(B.DISCLAIMER) == 1


def test_start_queues_only_the_disclaimer_and_a_queued_disclaimer_is_not_sent_twice(monkeypatch):
    sent = []
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: sent.append(json['text']) or Resp())
    assert B.start() is True
    assert _drain() == [B.DISCLAIMER]
    assert B.send_one(B.DISCLAIMER, sleep=lambda s: None) and B.send_one(B.DISCLAIMER, sleep=lambda s: None) and sent == [B.DISCLAIMER]


def test_failures_are_isolated_logged_by_class_only_and_never_leak_the_credential(monkeypatch, caplog):
    def boom(url, json=None, timeout=0):
        raise RuntimeError(f'connection to {url} failed')                 # the URL carries the credential
    monkeypatch.setattr(B.requests, 'post', boom)
    with caplog.at_level(logging.DEBUG):
        assert B.send_one('card', sleep=lambda s: None) is False         # returns, never raises
    assert 'RuntimeError' in caplog.text and SECRET not in caplog.text and 'connection to' not in caplog.text
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: Resp(403))
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        assert B.send_one('card', sleep=lambda s: None) is False
    assert 'HTTP 403' in caplog.text and SECRET not in caplog.text


def test_a_429_waits_the_requested_time_then_succeeds(monkeypatch):
    seq = [Resp(429, {'parameters': {'retry_after': 7}}), Resp(200)]
    waits = []
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: seq.pop(0))
    B._state = {'disclaimer_ok': True, 'sigs': {}}
    assert B.send_one('card', sleep=waits.append) is True and waits == [7.0]


def test_the_hooks_never_raise_and_a_full_queue_drops_the_oldest(monkeypatch):
    B.on_signal({'id': 'broken'})                                         # missing fields: swallowed
    B.on_event({'id': 'x'}, {'kind': 'sl'})
    B.on_event({}, {})
    for i in range(B.QUEUE_MAX + 5):
        B._enqueue(f'm{i}')
    q = _drain()
    assert len(q) == B.QUEUE_MAX and q[-1] == f'm{B.QUEUE_MAX + 4}' and 'm0' not in q


def test_the_bot_hooks_are_flag_gated_and_swallow_any_error(monkeypatch):
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', False)
    monkeypatch.setattr(B, 'on_signal', lambda s: (_ for _ in ()).throw(AssertionError('must not be called')))
    bot._broadcast_signal(_sig())
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', True)
    monkeypatch.setattr(B, 'on_signal', lambda s: (_ for _ in ()).throw(RuntimeError('x')))
    monkeypatch.setattr(B, 'on_event', lambda s, e: (_ for _ in ()).throw(RuntimeError('x')))
    bot._broadcast_signal(_sig())
    bot._broadcast_event(_sig(), {'kind': 'sl'})                          # no exception reaches the trading cycle


def test_no_command_handler_and_no_reading_of_updates():
    src = inspect.getsource(B).split('"""', 2)[2]                       # the code, not the module docstring that explains the rule
    for word in ('getUpdates', 'getupdates', 'webhook', 'handle_message', 'handle_callback', 'callback_query', 'answerCallbackQuery', 'poll'):
        assert word not in src, word
    code = [l for l in src.split('\n') if 'requests.' in l and not l.lstrip().startswith('#')]
    assert code and all('post' in l or 'import' in l for l in code)       # the only network call is the one sendMessage post
    assert 'sendMessage' in B.API and 'getUpdates' not in B.API


def test_the_hooks_sit_after_the_card_is_sent_and_next_to_the_tracker_events():
    src = inspect.getsource(bot.run_cycle)
    assert src.index("STATE['open'].append(sig)") < src.index('_broadcast_signal(sig)') < src.index('execution.on_signal_sent')
    assert src.index('bot_events.append((sig, ev))') < src.index('_broadcast_event(sig, ev)')


def test_the_flag_is_listed_the_credential_and_chat_id_never_are():
    assert 'BROADCAST_ENABLED' in config.FEATURE_FLAGS and 'BROADCAST_BOT_TOKEN' not in config.FEATURE_FLAGS and 'BROADCAST_CHAT_ID' not in config.FEATURE_FLAGS
    assert 'BROADCAST_ENABLED' in config.flags_text() if hasattr(config, 'flags_text') else True


def test_a16_a_refusal_logs_telegrams_reason_without_the_credential(monkeypatch, caplog):
    body = {'ok': False, 'description': f'Bad Request: chat not found {SECRET}'}
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: Resp(400, body))
    with caplog.at_level(logging.INFO):
        assert B.send_one('card', sleep=lambda s: None) is False
    assert 'HTTP 400' in caplog.text and 'chat not found' in caplog.text and SECRET not in caplog.text
    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=0: Resp(200))
    B._state = None
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert B.send_one('card', sleep=lambda s: None) is True
    assert 'disclaimer delivered' in caplog.text
