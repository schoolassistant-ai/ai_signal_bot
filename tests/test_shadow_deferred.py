"""T1.3f: the futures book is not scored inside the hook's fixed 30 s wait any more. A frame that is not written yet DEFERS the hour (nothing persisted, the cycle is
never held); a deferred-hour thread scores the book as soon as the frame exists, with the same caps/costs, or records the gap at the deadline. Fake feed/models, no network."""
import threading
import time

import pandas as pd
import pytest

import config
import shadow as S
from shadow_helpers import T0
from test_shadow_futures import FEATS, Feed, build, ctx_for, fut_frame

H = pd.Timedelta(hours=1)
CLOSE_EPOCH = (T0 + H).tz_localize('UTC').timestamp()


class PollFeed(Feed):
    """take()/poll() like futfeed.take: 'not_ready' until `ready` is set (the frame being written), then the normal frame."""

    def __init__(self, ready=False, **kw):
        super().__init__(**kw)
        self.ready = ready
        self.polls = []

    def poll(self, t_ms, features):
        self.polls.append(threading.current_thread().name)
        if not self.ready:
            return {'status': 'not_ready'}
        return Feed.take(self, t_ms, features)


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_FUT_POLL_S', 0.01)


def mk(tmp_path, **kw):
    env = build(tmp_path, **kw)
    env.runner._clock = lambda: CLOSE_EPOCH + 60                                              # one minute after the hour closed (the test hours are in the past)
    return env


def ctx_poll(feed, last_closed=T0, **kw):
    ctx, sink = ctx_for(feed, last_closed=last_closed, **kw)
    ctx['fut_poll'] = feed.poll
    return ctx, sink


def test_a_missing_frame_defers_the_hour_without_waiting_or_persisting(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    t0 = time.monotonic()
    out = env.runner.run_hour(ctx)
    assert time.monotonic() - t0 < 5 and out['status'] == 'ok' and out['books'][rid] == 'deferred'
    assert feed.takes == []                                                                   # the blocking take is never used when a probe exists
    assert env.runner._deferred                                                              # one pending hour
    st = env.state(rid) if (tmp_path / 'shadow' / rid / 'state.json').exists() else None
    assert st is None or (not st['gaps'] and st.get('last_cycle') is None)                    # nothing persisted for the deferred hour
    env.runner._deferred.clear()
    env.runner.join(5)


def test_the_deferred_hour_is_scored_by_its_own_thread_when_the_frame_lands(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    assert env.runner.run_hour(ctx)['books'][rid] == 'deferred'
    time.sleep(0.05)
    assert not (tmp_path / 'shadow' / rid / 'state.json').exists()                            # still nothing: no frame yet
    feed.ready = True                                                                         # the frame is written
    env.runner.join(10)
    st = env.state(rid)
    assert st['last_cycle'] == ctx['cycle_id'] and st['gaps'] == []
    assert sorted(s['symbol'] for s in st['open']) == ['AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'DDDUSDT'][:len(st['open'])] and len(st['open']) > 0
    assert all(s['entry'] == 50.0 for s in st['open'])                                        # scored on the FUTURES frame, same as the inline path
    assert 'shadow-deferred' in feed.polls and not env.runner._deferred
    again, _ = ctx_poll(feed)
    again['cycle_id'] = ctx['cycle_id']
    assert env.runner.run_hour(again)['books'][rid] == 'idempotent'


def test_same_trades_as_the_inline_path(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    inline = mk(tmp_path / 'a')
    deferred = mk(tmp_path / 'b')
    f1, f2 = PollFeed(ready=True, trade=[True, True, False, True]), PollFeed(ready=False, trade=[True, True, False, True])
    c1, _ = ctx_poll(f1)
    c2, _ = ctx_poll(f2)
    inline.runner.run_hour(c1)
    deferred.runner.run_hour(c2)
    f2.ready = True
    deferred.runner.join(10)
    a, b = inline.state(inline.ids[0]), deferred.state(deferred.ids[0])
    assert [(s['symbol'], s['side'], s['entry'], s['rank']) for s in a['open']] == [(s['symbol'], s['side'], s['entry'], s['rank']) for s in b['open']]


def test_the_deadline_records_a_gap_not_a_failure(tmp_path, monkeypatch):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    env.runner.run_hour(ctx)
    env.runner._clock = lambda: CLOSE_EPOCH + config.SHADOW_FUT_DEADLINE_S + 1                 # :50 has passed
    env.runner.join(10)
    st = env.state(rid)
    assert [g['reason'] for g in st['gaps']] == ['not_ready'] and st['last_cycle'] == ctx['cycle_id'] and st.get('fails', 0) == 0
    assert st['open'] == [] and not env.runner._deferred
    assert env.reg.get(rid)['status'] == 'challenger' or env.reg.get(rid)['status'] != 'suspended'


def test_the_poller_never_blocks_the_next_hour_and_a_late_old_frame_is_superseded(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    c_old, _ = ctx_poll(feed)
    env.runner.run_hour(c_old)                                                                # hour T0 deferred (frame never lands in time)
    f_new = PollFeed(ready=True)
    c_new, _ = ctx_poll(f_new, last_closed=T0 + H)
    c_new['cycle_id'] = 'cycle-next'
    assert env.runner.run_hour(c_new)['books'][rid] == 'ok'                                   # the NEXT hour is scored inline, immediately
    feed.ready = True                                                                         # now the OLD hour's frame appears
    env.runner.join(10)
    st = env.state(rid)
    assert st['last_cycle'] == 'cycle-next'                                                   # the old hour did not open anything at stale prices
    assert not env.runner._deferred


def test_the_old_blocking_path_is_unchanged_when_there_is_no_probe(tmp_path):
    env = mk(tmp_path)
    feed = Feed()
    ctx, _ = ctx_for(feed)                                                                    # no fut_poll: the legacy ctx (tests, flag off paths)
    assert env.runner.run_hour(ctx)['books'][env.ids[0]] == 'ok' and feed.takes


def test_spot_books_and_the_champion_are_never_deferred(tmp_path):
    env = mk(tmp_path, n_spot=1)
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    out = env.runner.run_hour(ctx)
    assert out['books'][S.CHAMPION] == 'ok' and sum(1 for v in out['books'].values() if v == 'deferred') == 1
    env.runner._deferred.clear()
    env.runner.join(5)


def test_bot_passes_a_non_blocking_probe_to_the_runner():
    import bot
    src = open(bot.__file__, encoding='utf-8').read().replace(chr(13) + chr(10), chr(10))
    assert "fut_poll = lambda t, feats: _feed.take(t, wait_s=0, features=feats)" in src and 'fut_poll=fut_poll' in src


def test_futfeed_status_line_shows_when_the_frames_landed_against_the_deadline(tmp_path, monkeypatch):
    from test_futfeed import make_feed, T_NOW
    feed, clock = make_feed(tmp_path)
    assert feed.ready_text() == 'frame ready: none yet (shadow deadline +3000s)'
    monkeypatch.setattr(feed, '_build', lambda t, features=None: {'status': 'ok', 'seconds': 1.0})
    res = feed.build(T_NOW)                                                                   # the fake clock is 100 s after the hour closed
    assert res['ready_s'] == 100.0
    clock.t += 50
    feed.build(T_NOW)
    assert feed.ready_text() == 'frame ready +150s after the hour (last 2 builds: median +150s, max +150s; shadow deadline +3000s)'
    feed._seeded_all = True
    assert 'frame ready +150s after the hour' in feed.status_text()
    monkeypatch.setattr(feed, '_build', lambda t, features=None: {'status': 'child_exit_1'})
    feed.build(T_NOW)
    assert len(feed.ready_hist) == 2                                                          # a failed build is not a margin sample


# ---------------------------------------------------------------- safety-review follow-ups
def test_a_frame_that_lands_after_the_deadline_is_still_a_gap(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    env.runner.run_hour(ctx)
    env.runner._clock = lambda: CLOSE_EPOCH + config.SHADOW_FUT_DEADLINE_S + 5
    feed.ready = True                                                                         # it lands, but after :50
    env.runner.join(10)
    st = env.state(rid)
    assert [g['reason'] for g in st['gaps']] == ['not_ready'] and st['open'] == []


def test_a_broken_model_in_the_deferred_thread_is_counted_like_an_inline_failure(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    feed = PollFeed(ready=False)
    ctx, _ = ctx_poll(feed)
    env.runner.run_hour(ctx)
    orig = env.runner._model
    calls = {'n': 0}

    def boom(entry):
        calls['n'] += 1
        if calls['n'] >= 1:
            raise RuntimeError('artifact missing')
    env.runner._model = boom
    env.runner.join(10)
    st = env.state(rid)
    assert st.get('fails') == 1 and [g['reason'] for g in st['gaps']] == ['error:RuntimeError'] and not env.runner._deferred
    env.runner._model = orig


def test_the_hourly_worker_does_not_hang_on_a_book_the_poller_is_scoring(tmp_path):
    env = mk(tmp_path)
    rid = env.ids[0]
    lock = env.runner._book_lock(rid)
    feed = PollFeed(ready=True)
    ctx, _ = ctx_poll(feed)
    env.runner.budget_s_override = None
    abort = threading.Event()
    abort.set()
    lock.acquire()                                                                            # the deferred thread "holds" the book
    try:
        t0 = time.monotonic()
        status, stop = env.runner._guarded(rid, env.runner._prepare(ctx), abort, time.monotonic() + 60)
        assert status == 'fail:book_busy' and not stop and time.monotonic() - t0 < 5
    finally:
        lock.release()
    assert not (tmp_path / 'shadow' / rid / 'state.json').exists()                             # nothing counted, nothing written


def test_a_timezone_aware_hour_is_handled(tmp_path):
    env = mk(tmp_path)
    assert env.runner._hour_close_epoch(T0.tz_localize('UTC')) == env.runner._hour_close_epoch(T0) == CLOSE_EPOCH


def test_two_threads_load_a_model_only_once(tmp_path):
    env = mk(tmp_path)
    entry = env.reg.get(env.ids[0])
    loads = []
    real = env.runner._loader
    env.runner._models.clear()
    env.runner._loader = lambda e, d: (loads.append(1), time.sleep(0.05), real(e, d))[2]
    ts = [threading.Thread(target=env.runner._model, args=(entry,)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert len(loads) == 1


def test_the_ready_text_survives_a_deque_mutated_while_it_is_read(tmp_path):
    from test_futfeed import make_feed

    class Boom(list):
        def __iter__(self):
            raise RuntimeError('deque mutated during iteration')
    feed, _ = make_feed(tmp_path)
    feed.ready_hist = Boom([1.0])
    assert feed.ready_text() == 'frame ready: none yet (shadow deadline +3000s)'
