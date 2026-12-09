"""A47 (BROADCAST_REALTIME): the friends' channel announces a signal's own target / SL from the futures kline stream, in real-time order; each event once
(shared with the candle-close fallback); SL before a target inside one update; nothing after the SL; built only from the signal's view. No network."""
import json
import queue

import pytest

import broadcast as B
import config
import futfeed
from test_a15_broadcast import POISON, BANNED
from test_auto_messages import _sig

START = 1795158000000                                   # 2026-11-20 07:00 UTC = the signal's entry_time
CRED = 'X:Y'


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', True)
    monkeypatch.setattr(config, 'BROADCAST_BOT_' + 'TOKEN', CRED)
    monkeypatch.setattr(config, 'BROADCAST_CHAT_ID', '-100123')
    monkeypatch.setattr(config, 'BROADCAST_REALTIME', True)
    B._reset_for_tests()
    B._W.clear()
    monkeypatch.setattr(B, '_ensure_thread', lambda: None)
    yield
    B._reset_for_tests()
    B._W.clear()


def _drain():
    out = []
    while True:
        try:
            out.append(B._q.get_nowait())
            B._UNSENT.pop(out[-1], None)                                 # the test plays the sender: this message counts as sent
        except queue.Empty:
            return out


def _long():
    s = _sig(side='LONG', sym='NEARUSDT', plan='TP3', entry=3.0, atr=0.05, fut=3.0, **POISON)
    B.on_signal(s)
    _drain()
    B.rt_sync([s])
    return s, B._W['NEARUSDT'][s['id']]


def test_flag_default_off_and_off_means_no_watchers(monkeypatch):
    assert "BROADCAST_REALTIME = _b('BROADCAST_REALTIME', False)" in open('config.py', encoding='utf-8').read()
    monkeypatch.setattr(config, 'BROADCAST_REALTIME', False)
    s = _sig(side='LONG', plan='TP3', entry=3.0, atr=0.05, fut=3.0)
    B.on_signal(s)
    B.rt_sync([s])
    assert B._W == {}
    B.on_tick('NEARUSDT', START, 99.0, 0.001)
    assert len(_drain()) == 1                                           # the card only


def test_real_time_order_target_then_sl_each_once_and_the_fallback_is_silent():
    s, w = _long()
    assert w['start'] == START and w['k'] == 0
    B.on_tick('NEARUSDT', START - 3600000, 99.0, 0.001)                  # the bar before the entry hour: ignored
    assert _drain() == []
    B.on_tick('NEARUSDT', START, w['tps'][0] + 1e-9, 2.99)               # target 1 touched
    m1 = _drain()
    assert len(m1) == 1 and 'هدف 1' in m1[0]
    B.on_tick('NEARUSDT', START, w['tps'][0] + 1e-9, 2.99)               # the same update again: nothing
    B.on_tick('NEARUSDT', START, w['tps'][0], w['sl'])                   # then the SL in the same hour
    m2 = _drain()
    assert len(m2) == 1 and 'SL' in m2[0] and 'هدف 1' in m2[0]
    B.on_event(s, {'kind': 'tp1'})                                       # the candle-close tracker reports the same hour later
    B.on_event(s, {'kind': 'sl'})
    B.on_event(s, {'kind': 'tp2'})                                       # never a target after the SL
    assert _drain() == []
    assert B._W['NEARUSDT'] == {}
    for t in m1 + m2:
        assert not [b for b in BANNED if b in t], t


def test_sl_first_inside_one_update_and_short_side():
    s = _sig(side='SHORT', sym='NEARUSDT', plan='TP3', entry=3.0, atr=0.05, fut=3.0)
    B.on_signal(s)
    _drain()
    B.rt_sync([s])
    w = B._W['NEARUSDT'][s['id']]
    B.on_tick('NEARUSDT', START + 3600000, w['sl'], w['tps'][2])         # both touched in one message
    out = _drain()
    assert len(out) == 1 and 'SL' in out[0]


def test_all_three_targets_then_the_watcher_ends():
    _s, w = _long()
    B.on_tick('NEARUSDT', START, w['tps'][2], 2.99)
    out = _drain()
    assert [('هدف 1' in t, 'هدف 2' in t, 'هدف 3' in t) for t in out] == [(True, False, False), (False, True, False), (False, False, True)]
    assert B._W['NEARUSDT'] == {}


def test_after_48_hours_nothing_and_resync_resumes_from_the_hits():
    s, w = _long()
    B.on_tick('NEARUSDT', START + 48 * 3600000, 99.0, 0.001)
    assert _drain() == [] and B._W['NEARUSDT'] == {}
    s['hits'] = 1                                                        # a restart: the tracker already counted target 1
    B.rt_sync([s])
    w = B._W['NEARUSDT'][s['id']]
    assert w['k'] == 1
    B.on_tick('NEARUSDT', START, w['tps'][1], 2.99)
    out = _drain()
    assert len(out) == 1 and 'هدف 2' in out[0]


def test_signals_without_a_card_or_closed_are_not_watched():
    s = _sig(side='LONG', plan='TP3', entry=3.0, atr=0.05, fut=3.0)      # no card queued for the friends
    B.rt_sync([s])
    assert B._W == {}
    s2, _ = _long()
    s2['remaining'] = 0
    B.rt_sync([s2])
    assert B._W == {}


def test_the_watcher_holds_only_the_signals_own_view():
    _s, w = _long()
    assert set(w['v']) == set(B._VIEW_KEYS) | {'tp'}


def test_futfeed_hands_running_and_closed_klines_to_the_hook(monkeypatch):
    got = []
    monkeypatch.setattr(futfeed, 'TICK_HOOK', lambda *a: got.append(a))

    def msg(x):
        return json.dumps({'stream': 'nearusdt@kline_1h', 'data': {'e': 'kline', 's': 'NEARUSDT', 'k': {'t': START, 'i': '1h', 'x': x, 'o': '3', 'h': '3.2',
                                                                                                  'l': '2.9', 'c': '3.1', 'v': '1', 'q': '3'}}})

    class _F:
        info = {}
    futfeed.FutFeed.handle_ws_message(_F(), msg(False))
    assert got == [('NEARUSDT', START, 3.2, 2.9)]
    assert futfeed.parse_kline_hl('junk') is None and futfeed.parse_closed_kline(msg(False)) is None
    monkeypatch.setattr(futfeed, 'TICK_HOOK', lambda *a: 1 / 0)
    futfeed.FutFeed.handle_ws_message(_F(), msg(False))                     # a failing hook never breaks the feed


def test_on_tick_never_raises():
    B._W['X'] = {'bad': {}}
    B.on_tick('X', START, 1.0, 1.0)


def test_flag_off_keeps_the_old_on_event(monkeypatch):
    s, _ = _long()
    B.on_event(s, {'kind': 'sl'})
    _drain()
    monkeypatch.setattr(config, 'BROADCAST_REALTIME', False)
    B.on_event(s, {'kind': 'tp2'})                                       # the guard is gated on the flag
    assert len(_drain()) == 1


def test_no_hook_means_no_hl_parse_and_the_closed_bar_is_unchanged(monkeypatch):
    calls = []
    monkeypatch.setattr(futfeed, 'TICK_HOOK', None)
    monkeypatch.setattr(futfeed, '_hl_from', lambda d: calls.append(d))
    raw = json.dumps({'data': {'e': 'kline', 's': 'NEARUSDT', 'k': {'t': START, 'i': '1h', 'x': True, 'o': '3', 'h': '3.2', 'l': '2.9', 'c': '3.1',
                                                                    'v': '1', 'q': '3'}}})
    assert futfeed.parse_closed_kline(raw) == ('NEARUSDT', [float(START), 3.0, 3.2, 2.9, 3.1, 1.0, 3.0])

    class _F:
        info = {}
    futfeed.FutFeed.handle_ws_message(_F(), raw)
    assert calls == []


def test_bot_sync_is_a_noop_with_the_flag_off_and_syncs_with_it_on(monkeypatch):
    import bot
    s, _ = _long()
    B._W.clear()
    monkeypatch.setattr(bot, 'STATE', {'open': [s], 'closed': []})
    monkeypatch.setattr(config, 'BROADCAST_REALTIME', False)
    bot._broadcast_rt_sync()
    assert B._W == {}
    monkeypatch.setattr(config, 'BROADCAST_REALTIME', True)
    bot._broadcast_rt_sync()
    assert s['id'] in B._W['NEARUSDT']


def test_restart_reads_the_announced_hits_from_disk():
    s, w = _long()
    B.on_tick('NEARUSDT', START, w['tps'][0], 2.99)
    _drain()
    B._save()
    B._reset_for_tests()
    B._W.clear()
    B.rt_sync([s])                                                       # sig['hits'] is still 0: k must come from the saved state
    assert B._W['NEARUSDT'][s['id']]['k'] == 1


def test_one_bad_signal_does_not_stop_the_sync():
    s, _ = _long()
    bad = dict(s, id='BAD', entry_time='not a time')
    B.on_signal(dict(s, id='BAD'))
    _drain()
    B.rt_sync([bad, s])
    assert list(B._W['NEARUSDT']) == [s['id']]


def test_a_queued_unsent_hit_is_not_written_to_disk_but_a_sent_one_is():
    """QA #18: the flag is persisted only after its message was attempted; a crash with the message still queued leaves it unmarked (the candle-close check announces it)."""
    s, w = _long()
    B.on_tick('NEARUSDT', START, w['tps'][0], 2.99)                      # queued, NOT sent yet
    B._save()
    import json
    on_disk = json.load(open(B._path(), encoding='utf-8'))
    assert on_disk['sigs'][s['id']]['hits'] == []                        # not marked while unsent
    assert B._state['sigs'][s['id']]['hits'] == [1]                      # memory is unchanged: never twice in this process
    _drain()                                                             # now "sent"
    B._save()
    on_disk = json.load(open(B._path(), encoding='utf-8'))
    assert on_disk['sigs'][s['id']]['hits'] == [1]
