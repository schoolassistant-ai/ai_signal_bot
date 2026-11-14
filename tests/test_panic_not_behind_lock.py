"""T0.9 - /panic and /panic_live are the emergency stop: they must work exactly when the exchange is slow.
Since T0.5b the live close on a bot-layer exit ran inside the cycle's `with trades.LOCK` (~4+ REST calls per exit, each exposed to
429/ban back-off) and the Telegram command thread needs the same lock, so /panic_live could stall behind a slow close.
Fix: (1) run_cycle only COLLECTS bot events under the lock and dispatches them after releasing it (+ a persisted pending mark that
is re-dispatched after a crash); (2) panic: mode MANUAL first, bounded lock wait, lock-free fallback, follow-up sweep."""
import ast
import os
import threading
import time

import pytest

import binance_execution as be
import bot
import config
import execution
import telegram
import trades
from test_entry_race import _signal, _setup  # noqa: F401  (autouse fixture + signal builder)
from test_sl_never_cancelled import Book, _open

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _fns(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]


# ------------------------------------------------------------------ (1) dispatch after release
def test_run_cycle_never_dispatches_inside_a_trades_lock_block():
    tree = ast.parse(open(os.path.join(ROOT, 'bot.py'), encoding='utf-8').read())
    rc = next(f for f in _fns(tree) if f.name == 'run_cycle')
    forbidden = {'_dispatch_bot_event', '_dispatch_collected_bot_events', 'on_bot_event', 'live_on_bot_event'}
    for w in [n for n in ast.walk(rc) if isinstance(n, ast.With)]:
        if any('LOCK' in ast.unparse(i.context_expr) for i in w.items):
            for c in [n for n in ast.walk(w) if isinstance(n, ast.Call)]:
                name = c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, 'id', '')
                assert name not in forbidden, f'run_cycle line {c.lineno}: {name} called while holding trades.LOCK'
    assert any(isinstance(c.func, ast.Name) and c.func.id == '_dispatch_collected_bot_events'
               for c in ast.walk(rc) if isinstance(c, ast.Call))


def test_collected_events_are_dispatched_without_the_lock_then_marks_cleared_under_it(monkeypatch):
    seen = []
    monkeypatch.setattr(execution, 'live_on_bot_event', lambda st, sig, ev: seen.append(('live', trades.LOCK.locked())))
    monkeypatch.setattr(execution, 'on_bot_event', lambda st, sig, ev: seen.append(('testnet', trades.LOCK.locked())))
    saves = []
    monkeypatch.setattr(bot, '_safe_save', lambda: saves.append(trades.LOCK.locked()))
    sig = _signal()
    sig['bot_event_pending'] = 'sl'
    bot._dispatch_collected_bot_events([(sig, {'kind': 'sl', 'price': 1.0, 'text': ''})])
    assert seen == [('live', False), ('testnet', False)]          # the lock was FREE during both engines' calls
    assert 'bot_event_pending' not in sig and saves == [True]      # cleared + saved under the lock


def test_pending_event_survives_a_crash_and_is_redispatched_once(monkeypatch):
    sig = _signal()
    sig['bot_event_pending'] = 'sl'
    sig['last_known_close'] = 99.0
    monkeypatch.setitem(bot.STATE, 'open', [sig])
    monkeypatch.setitem(bot.STATE, 'closed', [])
    calls = []
    monkeypatch.setattr(execution, 'live_on_bot_event', lambda st, s, ev: calls.append(('live', ev['kind'])))
    monkeypatch.setattr(execution, 'on_bot_event', lambda st, s, ev: calls.append(('testnet', ev['kind'])))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    bot._redispatch_pending_bot_events()
    assert calls == [('live', 'sl'), ('testnet', 'sl')] and 'bot_event_pending' not in sig
    bot._redispatch_pending_bot_events()
    assert len(calls) == 2                                          # nothing pending any more


# ------------------------------------------------------------------ (2) panic
class SlowBook(Book):
    """Blocks the market close of the thread named 'cycle-sim' until released (a slow exchange as the cycle sees it)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.release = threading.Event()
        self.entered = threading.Event()

    def _new_order(self, *a, **k):
        if threading.current_thread().name == 'cycle-sim':
            self.entered.set()
            self.release.wait(30)
        return super()._new_order(*a, **k)


def _panic_env(monkeypatch, book_cls=SlowBook):
    book = book_cls(monkeypatch, execution.live_be)
    sig = _open(execution._LIVE_CTX)
    book.seed(sig['id'])
    monkeypatch.setitem(bot.STATE, 'open', [sig])
    monkeypatch.setitem(bot.STATE, 'closed', [])
    monkeypatch.setitem(bot.STATE, 'mode', 'AUTO')
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=execution._TESTNET_CTX: None)   # panic's post-close reconcile: not under test
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    edited = []
    monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None: edited.append(text))
    monkeypatch.setattr(telegram, 'answer_callback', lambda *a, **k: None)
    return book, sig, edited


def _cq(data):
    return {'id': '1', 'data': data, 'message': {'chat': {'id': '555'}, 'message_id': 9, 'text': ''}}


def _run(fn, name='panic-thread'):
    out = {}

    def target():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001
            out['err'] = e
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t, out


def test_panic_live_completes_while_the_cycle_is_stuck_in_a_slow_close_outside_the_lock(monkeypatch):
    """ACCEPTANCE (exchange blocks): the cycle thread sits inside its live close (the exchange does not answer) - panic still finishes."""
    book, sig, edited = _panic_env(monkeypatch)
    cyc, cout = _run(lambda: bot._dispatch_collected_bot_events([(sig, {'kind': 'sl', 'price': 1.0, 'text': ''})]), 'cycle-sim')
    assert book.entered.wait(5), 'the cycle thread never reached the blocking exchange call'
    assert not trades.LOCK.locked()                                  # the slow close holds NO lock any more
    t0 = time.monotonic()
    p, pout = _run(lambda: bot.handle_callback(_cq('panic_live_confirm:yes')))
    p.join(10)
    assert not p.is_alive() and 'err' not in pout, 'panic_live did not finish while the cycle was blocked'
    assert time.monotonic() - t0 < 5
    assert bot.STATE['mode'] == 'MANUAL' and book.position == 0      # flat by the panic path alone
    assert edited and 'قفلنا' in edited[-1]
    book.release.set()
    cyc.join(10)
    assert not cyc.is_alive() and 'err' not in cout
    assert book.position == 0                                       # the cycle's own close converged (reduceOnly / already flat)


def test_panic_live_does_not_wait_for_a_trades_lock_held_by_the_cycle(monkeypatch):
    """The lock itself is held for a long time (cycle in some other slow section): bounded wait, then lock-free, then a follow-up sweep."""
    monkeypatch.setattr(bot, 'PANIC_LOCK_WAIT_S', 0.3)
    book, sig, edited = _panic_env(monkeypatch)
    hold, held = threading.Event(), threading.Event()

    def holder():
        with trades.LOCK:
            held.set()
            hold.wait(30)
    h, _ = _run(holder, 'cycle-lock-holder')
    assert held.wait(5)
    t0 = time.monotonic()
    p, pout = _run(lambda: bot.handle_callback(_cq('panic_live_confirm:yes')))
    p.join(10)
    assert not p.is_alive() and 'err' not in pout, 'panic_live blocked behind trades.LOCK'
    assert time.monotonic() - t0 < 5
    assert bot.STATE['mode'] == 'MANUAL' and book.position == 0
    assert edited and bot.PANIC_NO_LOCK_NOTE.strip() in edited[-1]
    followups = [t for t in threading.enumerate() if t.name == 'panic-followup']
    assert followups and followups[0].is_alive()                    # waits for the lock, does not block anyone
    hold.set()
    h.join(10)
    followups[0].join(10)
    assert not followups[0].is_alive()


def test_panic_under_a_free_lock_is_the_old_behaviour(monkeypatch):
    book, sig, edited = _panic_env(monkeypatch)
    saves = []
    monkeypatch.setattr(bot, '_safe_save', lambda: saves.append(trades.LOCK.locked()))
    p, pout = _run(lambda: bot.handle_callback(_cq('panic_live_confirm:yes')))
    p.join(10)
    assert 'err' not in pout and book.position == 0 and saves == [True]      # closed + saved under the lock
    assert not any(t.name == 'panic-followup' for t in threading.enumerate())
    assert edited and bot.PANIC_NO_LOCK_NOTE.strip() not in edited[-1]


def test_testnet_panic_uses_the_same_lock_free_path(monkeypatch):
    monkeypatch.setattr(bot, 'PANIC_LOCK_WAIT_S', 0.2)
    calls = []
    monkeypatch.setattr(execution, 'panic', lambda st: calls.append(trades.LOCK.locked()) or ['BTCUSDT'])
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    edited = []
    monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None: edited.append(text))
    monkeypatch.setattr(telegram, 'answer_callback', lambda *a, **k: None)
    hold, held = threading.Event(), threading.Event()

    def holder():
        with trades.LOCK:
            held.set()
            hold.wait(30)
    h, _ = _run(holder)
    assert held.wait(5)
    p, pout = _run(lambda: bot.handle_callback(_cq('panic_confirm:yes')))
    p.join(10)
    assert not p.is_alive() and 'err' not in pout and calls[0] is True   # called while ANOTHER thread holds it (panic did not have it)
    hold.set()
    h.join(10)
    for t in [t for t in threading.enumerate() if t.name == 'panic-followup']:
        t.join(10)


def test_panic_sets_manual_before_anything_else(monkeypatch):
    order = []
    monkeypatch.setattr(bot, '_set_mode', lambda m: order.append(('mode', m)))
    monkeypatch.setattr(execution, 'live_panic', lambda st: order.append(('panic', None)) or [])
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    bot._run_panic(execution.live_panic, set_manual=True)
    assert order == [('mode', 'MANUAL'), ('panic', None)]


def test_followup_sweep_still_runs_when_the_lock_free_panic_raises(monkeypatch):
    monkeypatch.setattr(bot, 'PANIC_LOCK_WAIT_S', 0.1)
    runs = []

    def panic_fn(st):
        runs.append(threading.current_thread().name)
        if len(runs) == 1:
            raise RuntimeError('exchange exploded')
        return []
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    hold, held = threading.Event(), threading.Event()

    def holder():
        with trades.LOCK:
            held.set()
            hold.wait(30)
    h, _ = _run(holder)
    assert held.wait(5)
    with pytest.raises(RuntimeError, match='exploded'):
        bot._run_panic(panic_fn)
    hold.set()
    h.join(10)
    for t in [t for t in threading.enumerate() if t.name == 'panic-followup']:
        t.join(10)
    assert runs[0] != 'panic-followup' and 'panic-followup' in runs      # the sweep ran after the failure


def test_followup_alert_does_not_claim_a_close_and_is_silent_when_nothing_found(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    bot._panic_followup(lambda st: [])
    assert sent == []
    bot._panic_followup(lambda st: ['BTCUSDT'])
    assert len(sent) == 1 and 'BTCUSDT' in sent[0] and '/orders' in sent[0] and 'وقفل كمان' not in sent[0]
