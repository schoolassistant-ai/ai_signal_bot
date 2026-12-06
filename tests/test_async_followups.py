"""Item 8 follow-ups (TELEGRAM_ASYNC_LIVE stays default OFF; these only matter once it is on): 1 the alert thread never waits unboundedly for trades.LOCK, 2 a corrupt / future queued_at never
aborts or blocks the re-send pass, 3 a close message the queue still holds is never re-sent however long the backlog. No network."""
import threading
import time

import pytest

import config
import execution
import telegram
import trades

L = execution._LIVE_CTX


@pytest.fixture(autouse=True)
def quiet_persist(monkeypatch):
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    monkeypatch.setattr(execution, 'ALERT_STATE_LOCK_TIMEOUT_S', 0.2)
    execution._HELD.clear()
    yield
    execution._HELD.clear()


def _closed(pend):
    return {'id': 'C1', 'symbol': 'PEPEUSDT', 'live_status': 'closed', 'live_close_msg_pending': pend}


def _resend(sig, monkeypatch):
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 3)
    execution._resend_pending_close_messages({'open': [], 'closed': [sig]}, L)
    return got


# ---- 1
def test_the_state_write_times_out_instead_of_blocking_behind_a_lock_holder_and_still_writes():
    sig = {}
    trades.LOCK.acquire()
    try:
        t0 = time.monotonic()
        execution._state_write(lambda: sig.__setitem__('k', 1))
        assert time.monotonic() - t0 < 2.0 and sig == {'k': 1}
    finally:
        trades.LOCK.release()


def test_the_state_write_takes_and_releases_the_lock_normally():
    execution._state_write(lambda: None)
    assert trades.LOCK.acquire(blocking=False)
    trades.LOCK.release()


def test_a_refused_queued_close_message_writes_its_marker_even_while_another_thread_holds_the_lock(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', True)
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: None)
    sig = {'id': 'X1', 'symbol': 'AAAUSDT', 'live_status': 'closed'}
    pend = lambda: execution._state_write(lambda: sig.__setitem__('live_close_msg_pending', {'text': 't', 'silent': False, 'tries': 0}))
    trades.LOCK.acquire()
    try:
        assert execution._send_close_message(L, 't', sig, False, on_fail=pend) == execution._QUEUED
        execution._ALERT_Q.join()
    finally:
        trades.LOCK.release()
    assert sig['live_close_msg_pending']['text'] == 't'


# ---- 2
def test_a_corrupt_queued_at_does_not_abort_the_pass_and_is_re_sent(monkeypatch):
    for bad in ('garbage', None, [], {}):
        sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': bad})
        assert _resend(sig, monkeypatch) == ['closed!'] and 'live_close_msg_pending' not in sig


def test_a_future_dated_queued_at_is_re_sent_not_ignored_for_ever(monkeypatch):
    sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': time.time() + 3600})
    assert _resend(sig, monkeypatch) == ['closed!']


def test_a_recent_queued_at_without_an_id_still_waits_its_grace(monkeypatch):
    sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': time.time() - 5})
    assert _resend(sig, monkeypatch) == [] and 'live_close_msg_pending' in sig


# ---- 3
def test_a_message_the_queue_still_holds_is_not_re_sent_after_a_long_backlog(monkeypatch):
    execution._HELD.add('q1')
    sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': time.time() - (execution.CLOSE_MSG_QUEUED_GRACE_S + 400), 'qid': 'q1'})
    assert _resend(sig, monkeypatch) == [] and 'live_close_msg_pending' in sig


def test_a_marker_whose_holder_is_gone_is_re_sent_at_once_after_a_crash(monkeypatch):
    sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': time.time() - 5, 'qid': 'dead'})
    assert _resend(sig, monkeypatch) == ['closed!']


def test_a_hold_older_than_the_cap_is_re_sent_anyway(monkeypatch):
    execution._HELD.add('q1')
    sig = _closed({'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': time.time() - (execution.CLOSE_MSG_HELD_MAX_S + 5), 'qid': 'q1'})
    assert _resend(sig, monkeypatch) == ['closed!']


def test_the_hold_is_released_when_the_queue_is_done_with_the_message(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', True)
    gate = threading.Event()
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: gate.wait(5) and 9)
    sig = {'id': 'X2', 'symbol': 'AAAUSDT'}
    execution._HELD.add('q2')                    # _finalize_close holds it before the marker is written
    assert execution._send_close_message(L, 'x', sig, False, on_fail=lambda: None, on_ok=lambda: None, qid='q2') == execution._QUEUED
    assert 'q2' in execution._HELD
    gate.set()
    execution._ALERT_Q.join()
    assert 'q2' not in execution._HELD


def test_a_refused_message_also_releases_the_hold_and_a_synchronous_send_never_holds(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', True)
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: None)
    execution._send_close_message(L, 'x', {'id': 'X3'}, False, qid='q3')
    execution._ALERT_Q.join()
    assert 'q3' not in execution._HELD
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', False)
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 5)
    assert execution._send_close_message(L, 'x', {'id': 'X4'}, False, qid='q4') == 5 and 'q4' not in execution._HELD


def test_finalize_marks_the_queued_close_message_with_an_id_that_is_held(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', True)
    gate = threading.Event()
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: gate.wait(5) and 9)
    seen = {}
    real = execution._send_close_message
    def spy(ctx, text, sig, silent, **kw):
        seen['qid'] = kw.get('qid'); seen['pend'] = dict(sig.get('live_close_msg_pending') or {}); seen['held'] = kw.get('qid') in execution._HELD
        return real(ctx, text, sig, silent, **kw)
    monkeypatch.setattr(execution, '_send_close_message', spy)
    monkeypatch.setattr(execution.journal, 'resolve_close', lambda *a, **k: None)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_double_flat_on', lambda ctx: False)
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: True)
    sig = {'id': 'F1', 'symbol': 'AAAUSDT', 'futures': 'AAAUSDT', 'side': 'LONG', 'live_status': 'open'}
    execution._finalize_close(sig, 'AAAUSDT', L)
    gate.set()
    execution._ALERT_Q.join()
    assert seen['qid'] and seen['held'] and seen['pend']['qid'] == seen['qid'] and 'queued_at' in seen['pend']
    assert seen['qid'] not in execution._HELD and 'live_close_msg_pending' not in sig
