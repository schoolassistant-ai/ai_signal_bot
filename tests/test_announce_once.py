"""Duplicate Telegram messages: the TP/SL event sender (bot.py) and `_finalize_close` (execution.py) must announce each event of a signal AT MOST ONCE, even across a
restart. The marker `sig['announced']` is persisted BEFORE the send (at-most-once: a crash between persist and send loses one message, never duplicates it). No network."""
import json
from datetime import datetime

import pytest

import bot
import config
import execution
import journal
import telegram
import trades

TESTNET = execution._TESTNET_CTX
LIVE = execution._LIVE_CTX


def _sig(prefix='exec', status='open'):
    sig = trades.new_signal('PEPEUSDT', 'PEPE', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 2.0, 0.5, 'PEPEUSDT')
    sig[f'{prefix}_status'] = status
    sig[f'{prefix}_opened_at'] = datetime(2026, 1, 1, 1).isoformat()
    return sig


@pytest.fixture
def env(monkeypatch):
    log = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: log.append(('send', text)) or 1)
    monkeypatch.setattr(execution, '_cancel_all_bot_orders', lambda *a, **k: None)
    monkeypatch.setattr(journal, 'resolve_close', lambda *a, **k: False)
    monkeypatch.setattr(execution, '_PERSIST', None)
    return log


def test_mark_announced_is_true_exactly_once_per_key():
    sig = _sig()
    assert trades.mark_announced(sig, 'ev:sl') is True
    assert trades.mark_announced(sig, 'ev:sl') is False
    assert trades.mark_announced(sig, 'ev:tp1') is True
    assert set(sig['announced']) == {'ev:sl', 'ev:tp1'}
    assert json.loads(json.dumps(sig))['announced'] == sig['announced']                      # survives the state file


# ---------------------------------------------------------------- _finalize_close
@pytest.mark.parametrize('ctx,prefix', [(TESTNET, 'exec'), (LIVE, 'live')])
def test_close_message_is_persisted_before_it_is_sent_and_only_once(env, ctx, prefix):
    sig = _sig(prefix)
    snaps = []
    execution.set_persist(lambda: (snaps.append(json.loads(json.dumps(sig))), env.append(('persist',)))[1])
    execution._finalize_close(sig, 'PEPEUSDT', ctx)
    assert [e[0] for e in env] == ['persist', 'send']                                         # persisted FIRST
    assert snaps[0][f'{prefix}_status'] == 'closed' and snaps[0][f'{prefix}_closed_at'] and f'fin:{prefix}' in snaps[0]['announced']
    execution._finalize_close(sig, 'PEPEUSDT', ctx)
    assert [e[0] for e in env] == ['persist', 'send']                                         # the second call changes nothing


def test_a_restart_after_the_send_replays_nothing(env):
    sig = _sig('exec')
    snaps = []
    execution.set_persist(lambda: snaps.append(json.loads(json.dumps(sig))))
    execution._finalize_close(sig, 'PEPEUSDT', TESTNET)
    assert sum(1 for e in env if e[0] == 'send') == 1
    reloaded = snaps[0]                                                                        # what the process finds after a crash right after the send
    execution._finalize_close(reloaded, 'PEPEUSDT', TESTNET)
    assert sum(1 for e in env if e[0] == 'send') == 1


def test_a_marker_with_a_still_open_status_finishes_the_finalize_without_a_second_message(env):
    sig = _sig('live')
    trades.mark_announced(sig, 'fin:live')                                                    # e.g. restored from a backup taken between the two
    execution._finalize_close(sig, 'PEPEUSDT', LIVE)
    assert sig['live_status'] == 'closed' and sig['live_closed_at'] and env == []


def test_a_failing_or_missing_persist_hook_never_blocks_the_message(env):
    sig = _sig('exec')
    execution.set_persist(lambda: (_ for _ in ()).throw(OSError('disk full')))
    execution._finalize_close(sig, 'PEPEUSDT', TESTNET)
    assert [e[0] for e in env] == ['send']
    sig2 = _sig('exec')
    execution.set_persist(None)
    execution._finalize_close(sig2, 'PEPEUSDT', TESTNET)
    assert [e[0] for e in env] == ['send', 'send']


def test_the_close_message_text_is_unchanged(env):
    sig = _sig('exec')
    sig['exec_realized_pnl_usdt'], sig['exec_realized_R'] = 1.5, 0.3
    execution._finalize_close(sig, 'PEPEUSDT', TESTNET)
    assert env == [('send', '🧪 Testnet 🏁 PEPEUSDT: الصفقة اتقفلت | PnL: قيد التأكيد (هيتحدث لاحقاً) | غير معروف')] or \
        env[0][1].startswith(f'{TESTNET.telegram_prefix} 🏁 PEPEUSDT: الصفقة اتقفلت | PnL: ')


# ---------------------------------------------------------------- the TP/SL event sender
def test_event_is_queued_once_and_never_saved_or_sent_inside_the_loop(monkeypatch, env):
    sig = _sig()
    monkeypatch.setattr(bot, '_safe_save', lambda *a, **k: env.append(('persist',)) or True)
    q = []
    ev = {'kind': 'tp1', 'price': 101.0, 'text': 'TP1 HIT'}
    assert bot._queue_event_once(sig, ev, q) is True
    assert q == ['TP1 HIT'] and env == []                                                   # no mid-loop save (it would persist remaining=0 without bot_event_pending), no send yet
    assert bot._queue_event_once(sig, ev, q) is False and q == ['TP1 HIT']
    assert bot._queue_event_once(sig, {'kind': 'tp2', 'price': 102.0, 'text': 'TP2 HIT'}, q) is True      # another kind is a new announcement
    assert q == ['TP1 HIT', 'TP2 HIT']


def test_event_replayed_after_a_restart_is_not_queued_again(env):
    sig = _sig()
    ev = {'kind': 'sl', 'price': 99.0, 'text': 'SL HIT'}
    q = []
    bot._queue_event_once(sig, ev, q)
    snap = json.loads(json.dumps(sig))                                                      # what the cycle's end-of-loop save wrote
    q2 = []
    assert bot._queue_event_once(snap, ev, q2) is False and q2 == []


def _bot_src():
    with open(bot.__file__, encoding='utf-8') as f:
        return f.read().replace(chr(13) + chr(10), chr(10))


def test_the_cycle_sends_the_queue_after_the_save_and_outside_the_lock():
    src = _bot_src()
    save = src.index("        _safe_save()" + chr(10) + chr(10) + "    for _m in event_msgs:")             # the end-of-loop save (inside the lock) ...
    send = src.index("telegram.send(_m)", save)                                                          # ... then the sends at function level (outside it)
    assert send < src.index("_dispatch_collected_bot_events(bot_events)", save)
    assert "_queue_event_once(sig, ev, event_msgs)" in src


def test_bot_wires_the_persist_hook_and_no_event_text_is_sent_inside_the_loop():
    src = _bot_src()
    assert 'execution.set_persist(_safe_save)' in src
    assert "telegram.send(ev['text'])" not in src and 'telegram.send(_m)' in src
