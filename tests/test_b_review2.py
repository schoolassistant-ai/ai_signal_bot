"""Independent review - second batch. No network.
S3/S4 gap tests (notional cap, total-margin cap skips); B3 entry block (LIVE_BALANCE_FAIL_BLOCK); B4 re-size at price_now (SIZE_AT_PRICE_NOW);
item 7 (HTML-unsafe dynamic text never loses an alert); item 8 (TELEGRAM_ASYNC_LIVE: bounded queue + sender thread)."""
import html
import queue
import threading

import pytest

import binance_execution as be
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401  (autouse mocks for the testnet module + signal builder)
from test_b_review1 import _risk_env
from test_live_entry_fail_closed import live, _run  # noqa: F401

T, L = execution._TESTNET_CTX, execution._LIVE_CTX


def _enter(monkeypatch, price=None):
    """One testnet entry; returns (sig, [qty sent to new_order])."""
    sent = []
    if price is not None:
        monkeypatch.setattr(be, 'ticker_price', lambda s: price)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: sent.append(k.get('quantity')) or {'orderId': 1, 'avgPrice': '100.0', 'executedQty': str(k.get('quantity'))})
    sig = _signal()
    execution._execute_entry({'open': [sig], 'closed': []}, sig, None, T)
    return sig, sent


# ---------------- S3 / S4 ----------------

def test_s3_notional_over_the_cap_is_skipped(monkeypatch):
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1.0)
    sig, sent = _enter(monkeypatch)
    assert sig['exec_status'] == 'skipped_notional_cap' and sent == []


def test_s4_total_margin_over_the_cap_is_skipped(monkeypatch):
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 0.01)
    sig, sent = _enter(monkeypatch)
    assert sig['exec_status'] == 'skipped_margin_cap' and sent == []


def test_s3_s4_under_the_caps_the_entry_goes_through(monkeypatch):
    sig, sent = _enter(monkeypatch)
    assert sent and sent[0] > 0                                               # sent[0] = the entry; the rest are TP legs


# ---------------- B4 ----------------

def _dist():
    e, sl, _ = trades._futures_anchor(_signal())
    return e, sl, abs(e - sl)


def test_b4_flag_defaults_off():
    assert config.SIZE_AT_PRICE_NOW is False


def test_b4_off_a_favourable_move_keeps_the_original_qty(monkeypatch):
    e, sl, d = _dist()
    _, base = _enter(monkeypatch, price=e)
    _, moved = _enter(monkeypatch, price=e + 0.25 * d)          # LONG: price rose, the stop is farther away
    assert moved == base


def test_b4_on_a_favourable_move_resizes_down_and_keeps_the_risk(monkeypatch):
    monkeypatch.setattr(config, 'SIZE_AT_PRICE_NOW', True)
    e, sl, d = _dist()
    _, base = _enter(monkeypatch, price=e)
    px = e + 0.25 * d
    sig, moved = _enter(monkeypatch, price=px)
    assert moved[0] < base[0] and sig['exec_resized_from_qty'] == base[0]
    assert moved[0] * abs(px - sl) <= 10.0 + 1e-6                # RISK_PCT 1 % of 1000 $ = 10 $: the real risk at price_now stays within it


def test_b4_on_an_adverse_move_never_sizes_up(monkeypatch):
    monkeypatch.setattr(config, 'SIZE_AT_PRICE_NOW', True)
    e, sl, d = _dist()
    _, base = _enter(monkeypatch, price=e)
    sig, moved = _enter(monkeypatch, price=e - 0.2 * d)          # inside the 0.3R skip bound
    assert moved == base and 'exec_resized_from_qty' not in sig


def test_b4_on_the_sl_price_is_unchanged(monkeypatch):
    monkeypatch.setattr(config, 'SIZE_AT_PRICE_NOW', True)
    e, sl, d = _dist()
    trig = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: trig.append(k.get('trigger_price')) or {'algoId': 1, 'algoStatus': 'NEW'})
    _enter(monkeypatch, price=e + 0.25 * d)
    assert trig and all(abs(t - sl) < 0.011 for t in trig)


# ---------------- B3 block ----------------

def test_b3_flag_defaults_off():
    assert config.LIVE_BALANCE_FAIL_BLOCK is False


def test_b3_block_off_a_failing_balance_does_not_block_entries(monkeypatch, live):
    calls, sent = live
    execution._BAL_FAIL['streak'] = 5
    try:
        assert _run()['live_status'] == 'error' and calls['ticker'] == 1
    finally:
        execution._BAL_FAIL['streak'] = 0


def test_b3_block_on_new_live_entries_are_skipped_until_a_read_succeeds(monkeypatch, live):
    calls, sent = live
    monkeypatch.setattr(config, 'LIVE_BALANCE_FAIL_BLOCK', True)
    _risk_env(monkeypatch, fail=True)
    for _ in range(config.BALANCE_FAIL_ALERT_N):
        execution.live_risk_check_cycle({})
    assert execution.live_balance_blocked() is True
    sig = _run()
    assert sig['live_status'] == 'skipped_balance_unreadable' and calls['ticker'] == 0 and calls['orders'] == []
    monkeypatch.setattr(execution.live_be, 'balance', lambda: {'wallet_balance': 100.0, 'unrealized_pnl': 0.0})
    out = execution.live_risk_check_cycle({})
    assert out['balance_recovered'] is True and execution.live_balance_blocked() is False
    assert _run()['live_status'] == 'error' and calls['ticker'] == 1          # lifted: the entry goes on (the fake stops it at the price step)
    execution._BAL_FAIL['streak'] = 0


def test_b3_block_never_applies_to_testnet(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_BALANCE_FAIL_BLOCK', True)
    execution._BAL_FAIL['streak'] = 9
    try:
        sig, sent = _enter(monkeypatch)
        assert sent and sent[0] > 0
    finally:
        execution._BAL_FAIL['streak'] = 0


# ---------------- item 7 ----------------

class _Resp:
    def __init__(self, code, text='', body=None):
        self.status_code, self.text, self._b = code, text, body or {}

    def json(self):
        return self._b


def _real_send_mode(monkeypatch):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_' + 'BOT_' + 'TOKEN', 'x')


def test_item7_a_400_parse_error_is_retried_once_as_plain_text(monkeypatch):
    _real_send_mode(monkeypatch)
    posts = []

    def post(url, json=None, timeout=None):
        posts.append(json)
        return _Resp(400, "Bad Request: can't parse entities: Unsupported start tag") if len(posts) == 1 else _Resp(200, body={'result': {'message_id': 42}})
    monkeypatch.setattr(telegram.requests, 'post', post)
    mid = telegram._send('<b>⚠️ فشل</b> <Response [502]> a & b')
    assert mid == 42 and len(posts) == 2
    assert posts[0]['parse_mode'] == 'HTML' and 'parse_mode' not in posts[1]
    assert '<Response [502]>' in posts[1]['text'] and '<b>' not in posts[1]['text'] and 'a & b' in posts[1]['text']


def test_item7_other_400s_are_not_retried_as_plain_text(monkeypatch):
    _real_send_mode(monkeypatch)
    monkeypatch.setattr(telegram.time, 'sleep', lambda s: None)
    posts = []
    monkeypatch.setattr(telegram.requests, 'post', lambda url, json=None, timeout=None: posts.append(json) or _Resp(400, 'Bad Request: chat not found'))
    assert telegram._send('x') is None
    assert all(p.get('parse_mode') == 'HTML' for p in posts)


@pytest.mark.parametrize('msg', ['<Response [502]>', 'notional < min & more', 'x' * 195 + '<script>alert</script>'])
def test_item7_mark_error_escapes_the_dynamic_text(monkeypatch, msg):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'on')
    execution._mark_error(_signal(), msg, T)
    assert len(sent) == 1 and '<' not in sent[0] and '>' not in sent[0]       # nothing Telegram could read as a tag


def test_item7_the_truncation_never_leaves_half_an_entity(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'on')
    execution._mark_error(_signal(), 'a' * 196 + '&<<<', T)                   # the 200-char cut lands right after the '&'
    body = sent[0].split('فشل التنفيذ - ')[1]
    assert html.unescape(body) == 'a' * 196 + '&<<<'


# ---------------- item 8 ----------------

@pytest.fixture
def asyncq(monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_ASYNC_LIVE', True)
    yield
    execution._ALERT_Q.join()


def test_item8_flag_defaults_off_and_off_is_synchronous(monkeypatch):
    assert config.TELEGRAM_ASYNC_LIVE is False
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 7)
    assert execution._tg(L, 'hello') == 7 and got == ['hello']


def test_item8_on_the_caller_is_not_blocked_by_a_slow_telegram(monkeypatch, asyncq):
    gate, got = threading.Event(), []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: gate.wait(5) and got.append(text) or 1)
    r = execution._tg(L, 'alert 1')
    assert r == execution._QUEUED and got == []                               # returned while the send is still stuck
    gate.set()
    execution._ALERT_Q.join()
    assert got == ['alert 1']


def test_item8_order_and_quiet_are_kept(monkeypatch, asyncq):
    seen = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: seen.append((text, getattr(telegram._quiet, 'v', False))) or 1)
    with telegram.quiet():
        execution._tg(L, 'routine')
    execution._tg(L, 'loud')
    execution._ALERT_Q.join()
    assert seen == [('routine', True), ('loud', False)]


def test_item8_a_refused_send_runs_on_fail(monkeypatch, asyncq):
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: None)
    hit = []
    execution._tg(L, 'close msg', on_fail=lambda: hit.append(1))
    execution._ALERT_Q.join()
    assert hit == [1]


def test_item8_a_refused_close_message_becomes_the_a10_pending_resend(monkeypatch, asyncq):
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: None)
    sig = {'id': 'X1'}
    pend = lambda: sig.__setitem__('live_close_msg_pending', {'text': 't', 'silent': False, 'tries': 0})
    assert execution._send_close_message(L, 't', sig, False, on_fail=pend) == execution._QUEUED
    execution._ALERT_Q.join()
    assert sig['live_close_msg_pending'] == {'text': 't', 'silent': False, 'tries': 0}


def test_item8_the_testnet_engine_is_never_queued(monkeypatch, asyncq):
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'on')
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: 5)
    assert execution._tg(T, 'x') == 5


def _tiny_queue(monkeypatch, n):
    stub = threading.Thread(target=lambda: threading.Event().wait(5), daemon=True)
    stub.start()
    monkeypatch.setattr(execution, '_ALERT_THREAD', {'t': stub})              # "a worker exists": nothing drains the tiny queue
    q = queue.Queue(maxsize=n)
    monkeypatch.setattr(execution, '_ALERT_Q', q)
    return q


def _put(text, quiet, on_fail=None):
    if quiet:
        with telegram.quiet():
            execution._enqueue_alert(text, None, {}, on_fail)
    else:
        execution._enqueue_alert(text, None, {}, on_fail)


def test_item8_a_full_queue_drops_quiet_messages_first_never_a_loud_one(monkeypatch):
    q = _tiny_queue(monkeypatch, 3)
    _put('loud1', False); _put('quiet1', True); _put('loud2', False)
    _put('loud3', False)                                                       # full: the quiet one goes, all loud stay
    assert [x[0] for x in list(q.queue)] == ['loud1', 'loud2', 'loud3']
    assert q.unfinished_tasks == 3


def test_item8_a_full_queue_drops_the_oldest_quiet_first(monkeypatch):
    q = _tiny_queue(monkeypatch, 2)
    _put('q0', True); _put('q1', True); _put('q2', True)
    assert [x[0] for x in list(q.queue)] == ['q1', 'q2']


def test_item8_all_loud_and_full_a_new_loud_message_is_sent_synchronously(monkeypatch):
    q = _tiny_queue(monkeypatch, 2)
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 1)
    _put('L1', False); _put('L2', False); _put('URGENT: SL missing', False)
    assert got == ['URGENT: SL missing'] and [x[0] for x in list(q.queue)] == ['L1', 'L2']


def test_item8_all_loud_and_full_a_new_quiet_message_is_the_one_dropped(monkeypatch):
    q = _tiny_queue(monkeypatch, 2)
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 1)
    _put('L1', False); _put('L2', False); _put('routine', True)
    assert got == [] and [x[0] for x in list(q.queue)] == ['L1', 'L2']


def test_item8_the_a10_resend_is_synchronous_even_with_the_flag_on(monkeypatch, asyncq):
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 9)
    assert execution._send_close_message(L, 'again', {'id': 'X2'}, False, sync=True) == 9 and got == ['again']


def test_item8_a_dropped_quiet_message_runs_its_on_fail(monkeypatch):
    _tiny_queue(monkeypatch, 1)
    hit = []
    _put('old routine', True, lambda: hit.append('pending'))
    _put('newer', False)
    assert hit == ['pending']


def test_item8_flush_alerts_waits_for_the_queue(monkeypatch, asyncq):
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 1)
    execution._tg(L, 'last words')
    assert execution.flush_alerts(5.0) is True and got == ['last words']


def test_review_a_command_path_balance_check_on_another_thread_never_counts(monkeypatch):
    _risk_env(monkeypatch, fail=True)
    execution._BAL_TL.v = True                                                 # "the cycle thread is inside live_risk_check_cycle"
    try:
        t = threading.Thread(target=lambda: execution.live_risk_check({}))
        t.start(); t.join()
        assert execution._BAL_FAIL['streak'] == 0
    finally:
        execution._BAL_TL.v = False


def _closed_sig(queued_age):
    import time as _t
    return {'id': 'C1', 'symbol': 'PEPEUSDT', 'live_status': 'closed',
            'live_close_msg_pending': {'text': 'closed!', 'silent': False, 'tries': 0, 'queued_at': _t.time() - queued_age}}


def test_review_a_pending_marker_of_a_message_still_in_the_queue_is_not_re_sent(monkeypatch):
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 3)
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    sig = _closed_sig(5)
    execution._resend_pending_close_messages({'open': [], 'closed': [sig]}, L)
    assert got == [] and 'live_close_msg_pending' in sig


def test_review_an_old_marker_of_a_queued_close_message_is_re_sent_after_a_crash(monkeypatch):
    got = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: got.append(text) or 3)
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    sig = _closed_sig(execution.CLOSE_MSG_QUEUED_GRACE_S + 60)
    execution._resend_pending_close_messages({'open': [], 'closed': [sig]}, L)
    assert got == ['closed!'] and 'live_close_msg_pending' not in sig


def test_review_on_ok_runs_when_the_queued_message_is_accepted(monkeypatch, asyncq):
    monkeypatch.setattr(telegram, 'send', lambda *a, **k: 11)
    hit = []
    execution._tg(L, 'closed', on_ok=lambda: hit.append('ok'))
    execution._ALERT_Q.join()
    assert hit == ['ok']


# ---------------- QA Q3: MARGIN_CAP_REAL_LEVERAGE ----------------

def test_q3_flag_defaults_off():
    assert config.MARGIN_CAP_REAL_LEVERAGE is False and 'MARGIN_CAP_REAL_LEVERAGE' in config.FEATURE_FLAGS


def test_q3_margin_cap_uses_the_real_leverage_when_on(monkeypatch):
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(execution, '_safe_leverage', lambda *a, **k: 2)            # the SL-safe / bracket cap lowers it to 2x
    sig, sent = _enter(monkeypatch)
    notional = sent[0] * 100.0
    cap = notional / 10 * 1.5                                                      # fits at 10x (margin = notional/10), not at the real 2x (notional/2)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', cap)
    monkeypatch.setattr(config, 'MARGIN_CAP_REAL_LEVERAGE', False)
    sig_off, sent_off = _enter(monkeypatch)
    assert sig_off['exec_status'] != 'skipped_margin_cap' and sent_off                # the old check lets it through
    monkeypatch.setattr(config, 'MARGIN_CAP_REAL_LEVERAGE', True)
    sig_on, sent_on = _enter(monkeypatch)
    assert sig_on['exec_status'] == 'skipped_margin_cap' and sent_on == []
