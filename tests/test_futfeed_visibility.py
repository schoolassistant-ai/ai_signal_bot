"""T1.3c: futfeed visibility (status line, child-failure warnings, gap reason, /shadow feed line), restart-proof seeding and the parallel
seeding pool. No network: REST is a fake session, the archive loader is a fake, the child process is faked where a failure must be forced."""
import json
import logging
import os
import threading
import time

import pandas as pd
import pytest

import config
import futfeed as FF
import futures_data as fd
import shadow_report as SR
from test_futfeed import Clock, FakeSession, T_NOW, HOUR, bars, fill_cache, kline_msg, make_feed  # noqa: F401  (fixtures/helpers shared with the T1.3 suite)


@pytest.fixture(autouse=True)
def _quiet_backoff():
    import binance
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()
    yield
    with binance._BACKOFF_LOCK:
        binance._BACKOFF.clear()


def _feed3(tmp_path, full=('AAAUSDT',)):
    feed, clock = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    fill_cache(feed, list(full), n=2600, end_t=T_NOW)
    return feed, clock


# ------------------------------------------------------------------------------------------------ status line
def test_status_text_while_seeding_exact(tmp_path):
    feed, clock = _feed3(tmp_path)
    t = FF.hour_floor_ms(clock() * 1000) - HOUR
    feed.handle_ws_message(kline_msg('AAAUSDT', t))
    feed.handle_ws_message(kline_msg('BBBUSDT', t))
    feed.handle_ws_message(kline_msg('AAAUSDT', t + HOUR, closed=True))
    txt = feed.status_text()
    mb = feed.cache.disk_bytes() / 1048576
    assert txt == (f'futfeed status: seeded 1/3 coins (33%) - still seeding, cache {mb:.0f} MB, '
                   f'ws bars: hour {t} -> 2, current hour so far 1, coverage n/a (seeding), ws: not started, frame ready: none yet (shadow deadline +3000s), last build: none yet, last gap reason: none yet')


def test_status_text_after_seeding_has_coverage_last_build_rss_and_gap_reason(tmp_path):
    feed, clock = _feed3(tmp_path, full=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    feed._seeded_all = True
    t = FF.hour_floor_ms(clock() * 1000) - HOUR
    feed.last_build = {'t': t, 'status': 'ok', 'seconds': 31.2, 'rss_mb': 276.4}
    feed.take(t, wait_s=0)                                                    # no x file -> not_ready
    txt = feed.status_text()
    assert 'seeded 3/3 coins (100%), cache' in txt and 'still seeding' not in txt
    assert f'coverage 1.000 (3/3)' in txt
    assert f'last build hour {t}: ok 31.2s rss 276.4 MB' in txt
    assert txt.endswith(f'last gap reason: not_ready (hour {t})')


def test_status_tick_cadence_seed_five_minutes_then_hourly_and_logs_at_info(tmp_path, caplog):
    feed, clock = _feed3(tmp_path)
    caplog.set_level(logging.INFO, logger='futfeed')
    assert feed.status_tick(1000.0)                                           # first call always logs
    assert feed.status_tick(1000.0 + config.FUTFEED_STATUS_SEED_S - 1) is None
    assert feed.status_tick(1000.0 + config.FUTFEED_STATUS_SEED_S)
    feed._seeded_all = True
    assert feed.status_tick(1000.0 + config.FUTFEED_STATUS_SEED_S + 600) is None          # hourly once seeded
    assert feed.status_tick(1000.0 + config.FUTFEED_STATUS_SEED_S + config.FUTFEED_STATUS_S)
    lines = [r for r in caplog.records if r.name == 'futfeed' and r.levelno == logging.INFO and r.getMessage().startswith('futfeed status: ')]
    assert len(lines) == 3


def test_status_tick_never_raises(tmp_path, monkeypatch):
    feed, _ = _feed3(tmp_path)
    monkeypatch.setattr(feed, 'status_text', lambda now=None: (_ for _ in ()).throw(RuntimeError('boom')))
    assert feed.status_tick(5000.0) is None


def test_the_loop_logs_the_status_even_though_seeding_never_finishes(tmp_path, monkeypatch, caplog):
    """The 2026-11-16 incident: 3 silent hours. run_forever must call status_tick before (and regardless of) seeding."""
    feed, clock = _feed3(tmp_path)
    caplog.set_level(logging.INFO, logger='futfeed')
    monkeypatch.setattr(feed, 'refresh_universe', lambda: feed.expected)
    monkeypatch.setattr(feed, 'start_ws', lambda: None)
    feed.ws = object()
    monkeypatch.setattr(feed, 'seed_some', lambda max_seconds=20, workers=None: 2)         # still 2 coins to go
    ticks = []
    monkeypatch.setattr(feed, 'tick', lambda *a, **k: ticks.append(1))
    feed._sleep = lambda s: feed.stop.set()                                                 # one pass
    feed.run_forever()
    assert ticks == []
    assert any(r.getMessage().startswith('futfeed status: seeded 1/3') for r in caplog.records)


# ------------------------------------------------------------------------------------------------ child failures
class _Run:
    def __init__(self, rc=1, err=b'', write_meta=None, root=None, t=None):
        self.rc, self.err, self.meta, self.root, self.t = rc, err, write_meta, root, t

    def __call__(self, cmd, **kw):
        if self.meta is not None:
            with open(os.path.join(self.root, f'meta_{self.t}.json'), 'w', encoding='utf-8') as f:
                json.dump(self.meta, f)

        class R:
            returncode, stdout = self.rc, b''
            stderr = self.err
        return R()


def test_child_failure_is_a_warning_with_the_stderr_tail_and_is_kept_as_last_build(tmp_path, monkeypatch, caplog):
    feed, _ = _feed3(tmp_path, full=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    caplog.set_level(logging.WARNING, logger='futfeed')
    monkeypatch.setattr(FF.subprocess, 'run', _Run(rc=137, err=b'Traceback...\nMemoryError: cannot allocate'))
    res = feed.build(T_NOW, features=['ret1'])
    assert res['status'] == 'child_exit_137' and feed.last_build is res and res['t'] == T_NOW
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(msgs) == 1
    assert 'child build FAILED' in msgs[0] and 'child_exit_137' in msgs[0] and 'MemoryError: cannot allocate' in msgs[0] and '\n' not in msgs[0]


@pytest.mark.parametrize('exc,status', [(FF.subprocess.TimeoutExpired('x', 1), 'timeout'), (OSError('no exec'), 'spawn_failed:OSError')])
def test_child_timeout_and_spawn_failure_are_warnings(tmp_path, monkeypatch, caplog, exc, status):
    feed, _ = _feed3(tmp_path, full=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    caplog.set_level(logging.WARNING, logger='futfeed')

    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(FF.subprocess, 'run', boom)
    res = feed.build(T_NOW, features=['ret1'])
    assert res['status'] == status
    assert sum(1 for r in caplog.records if r.levelno == logging.WARNING and 'child build FAILED' in r.getMessage() and status in r.getMessage()) == 1


def test_no_futures_challenger_is_idle_not_a_failure(tmp_path, monkeypatch, caplog):
    feed, _ = _feed3(tmp_path)
    caplog.set_level(logging.INFO, logger='futfeed')
    feed._features_fn = lambda: None
    assert feed.build(T_NOW)['status'] == 'no_features'
    assert any('idle' in r.getMessage() and r.levelno == logging.INFO for r in caplog.records)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    feed._seeded_all = True
    monkeypatch.setattr(feed, 'seed_progress', lambda io=False: (1, 1))
    assert feed.status_line() == 'فيد الفيوتشرز: خامل - مفيش قايمة features لـ challenger فيوتشرز'


def test_ok_build_records_the_child_peak_rss_from_its_meta_and_does_not_warn(tmp_path, monkeypatch, caplog):
    feed, _ = _feed3(tmp_path, full=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    caplog.set_level(logging.WARNING, logger='futfeed')
    monkeypatch.setattr(FF.subprocess, 'run', _Run(rc=0, write_meta={'peak_rss_mb': 123.4}, root=feed.root, t=T_NOW))
    res = feed.build(T_NOW, features=['ret1'])
    assert res['status'] == 'ok' and res['rss_mb'] == 123.4 and feed.last_build is res
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_take_remembers_the_latest_verdict_as_the_gap_reason(tmp_path):
    feed, _ = _feed3(tmp_path)
    assert feed.take(T_NOW, wait_s=0)['status'] == 'not_ready'
    assert feed.last_take == {'t': T_NOW, 'status': 'not_ready', 'detail': None}


# ------------------------------------------------------------------------------------------------ /shadow lines
def test_status_line_exact_arabic_for_every_state(tmp_path):
    feed, _ = _feed3(tmp_path)
    feed.expected = []
    assert feed.status_line() == 'فيد الفيوتشرز: لسه بيجهّز قايمة العملات'
    feed.expected = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT']
    assert feed.status_line() == 'فيد الفيوتشرز: بيحمّل البيانات الأولية 1/3 عملة (33%) - الفجوات لحد ما يخلص طبيعية'
    feed._seeded_all = True
    assert feed.status_line() == 'فيد الفيوتشرز: جاهز، مستني أول بناء'
    feed.last_build = {'t': 1, 'status': 'timeout'}
    assert feed.status_line() == 'فيد الفيوتشرز: آخر بناء فشل (timeout)'
    feed.last_build = {'t': 1, 'status': 'ok', 'seconds': 31.2, 'coverage': 0.975, 'have': 468, 'expected': 480}
    assert feed.status_line() == 'فيد الفيوتشرز: جاهز | تغطية 97.5% (468/480) | آخر بناء 31.2ث'


def _data(period, feed_line=None, gaps=0, last_gap=None):
    d = dict(period=period, hours=3, books=[dict(id='champion', name='الموديل الحالي (الأساسي)', status='champion', feed='spot', drift=False, has_state=True,
                                                 all=dict(n=0, mean=0.0, se=float('nan'), win=0.0), open=0, rate=0.052, gaps=gaps, fails=0, last_gap=last_gap)])
    if feed_line:
        d['feed_line'] = feed_line
    return d


def test_shadow_text_prints_the_feed_line_with_and_without_a_period_and_the_gap_reason():
    line = 'فيد الفيوتشرز: بيحمّل البيانات الأولية 474/541 عملة (87%) - الفجوات لحد ما يخلص طبيعية'
    assert SR.shadow_text(_data(None, line)) == SR.LABEL + 'لسه مفيش بيانات كفاية للمقارنة (الظل بيجمّع).\n' + line
    assert SR.shadow_text(_data(None)) == SR.LABEL + 'لسه مفيش بيانات كفاية للمقارنة (الظل بيجمّع).'
    p = (pd.Timestamp('2026-11-16 07:00'), pd.Timestamp('2026-11-16 09:00'))
    text = SR.shadow_text(_data(p, line, gaps=3, last_gap='not_ready'))
    lines = text.split('\n')
    assert lines[1] == SR.PLAN_LINE and lines[2] == line                         # the exit-plan line sits right under the header, then the feed line
    assert 'فجوات: 3 من 3 ساعة (آخر سبب: not_ready)' in text
    assert 'فجوات: 0 من 3 ساعة\n' in SR.shadow_text(_data(p, None, gaps=0, last_gap=None)) + '\n'


# ------------------------------------------------------------------------------------------------ restart-proof seeding
def test_a_young_coin_asked_once_is_never_asked_again_after_a_restart(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('NEWUSDT',))
    calls = []

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        calls.append(sym)
        return bars(300, 3, end_t=end - HOUR)
    feed._loader = loader
    assert feed.needs_seed('NEWUSDT') and feed.seed_symbol('NEWUSDT') == 'seeded'
    assert os.path.exists(os.path.join(feed.root, FF.SEED_TRIED_FILE))
    feed2, _ = make_feed(tmp_path, symbols=('NEWUSDT',))                       # "push / restart": new object, same volume
    feed2._loader = lambda *a, **k: pytest.fail('a coin already asked for must not be downloaded again after a restart')
    assert not feed2.needs_seed('NEWUSDT') and feed2.is_seeded('NEWUSDT') and feed2.seed_some(5) == 0


def test_a_corrupt_seed_tried_file_is_ignored(tmp_path):
    feed, _ = make_feed(tmp_path)
    with open(os.path.join(feed.root, FF.SEED_TRIED_FILE), 'w') as f:
        f.write('{not json')
    feed2, _ = make_feed(tmp_path)
    assert feed2._seed_tried == set()


def test_fully_seeded_coins_are_never_requested_after_a_restart(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    fill_cache(feed, ['AAAUSDT', 'BBBUSDT', 'CCCUSDT'], n=config.WINDOW_BARS)
    feed2, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    feed2._loader = lambda *a, **k: pytest.fail('474 seeded coins must not be downloaded again')
    assert feed2.seed_some(5) == 0 and not any(feed2.needs_seed(s) for s in feed2.expected)


def test_archive_month_files_survive_a_failed_attempt_are_dropped_on_success_and_pruned_by_age(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT',))
    arch = os.path.join(feed.root, FF.ARCHIVE_DIR)
    state = {'fail': True}

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        assert cache_dir == arch and use_rest_tail is False
        os.makedirs(os.path.join(cache_dir, sym), exist_ok=True)
        open(os.path.join(cache_dir, sym, '2026-09.npy'), 'wb').write(b'x' * 1000)
        if state['fail']:
            raise RuntimeError('download failed')
        return bars(2700, 5, end_t=end - HOUR)
    feed._loader = loader
    with pytest.raises(RuntimeError):
        feed.seed_symbol('AAAUSDT')
    assert os.path.exists(os.path.join(arch, 'AAAUSDT', '2026-09.npy'))               # kept: the retry does not re-download the months
    assert feed.cache.disk_bytes() >= 1000                                            # and it counts against the disk cap
    state['fail'] = False
    assert feed.seed_symbol('AAAUSDT') == 'seeded'
    assert not os.path.exists(os.path.join(arch, 'AAAUSDT'))                          # answered: redundant now
    old = os.path.join(arch, 'OLDUSDT')
    os.makedirs(old)
    open(os.path.join(old, 'x.npy'), 'wb').write(b'x')
    t = time.time() - FF.ARCHIVE_MAX_AGE_S - 10
    os.utime(old, (t, t))
    feed._clock = time.time
    feed.prune()
    assert not os.path.exists(old)


# ------------------------------------------------------------------------------------------------ parallel seeding
def test_seed_some_runs_a_pool_of_four_archive_only_and_seeds_everything(tmp_path):
    syms = tuple(f'C{i}USDT' for i in range(12))
    sess = FakeSession()
    feed, _ = make_feed(tmp_path, sess, symbols=syms)
    lock, state = threading.Lock(), {'now': 0, 'max': 0, 'rest': []}

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        with lock:
            state['now'] += 1
            state['max'] = max(state['max'], state['now'])
            state['rest'].append(use_rest_tail)
        time.sleep(0.05)
        with lock:
            state['now'] -= 1
        return bars(2700, 5, end_t=end - HOUR)
    feed._loader = loader
    assert feed.seed_some(max_seconds=30) == 0
    assert state['max'] == config.FUTFEED_SEED_WORKERS == 4
    assert state['rest'] == [False] * 12 and sess.calls == []                            # archive only: zero fapi weight
    assert all(feed.is_seeded(s) for s in syms)


def test_a_failing_coin_does_not_stop_the_others_and_is_retried(tmp_path, caplog):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    caplog.set_level(logging.WARNING, logger='futfeed')

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        if sym == 'BBBUSDT':
            raise RuntimeError('download failed')
        return bars(2700, 5, end_t=end - HOUR)
    feed._loader = loader
    assert feed.seed_some(5) == 1
    assert feed.is_seeded('AAAUSDT') and feed.is_seeded('CCCUSDT') and feed.needs_seed('BBBUSDT')
    assert any('seed BBBUSDT failed (RuntimeError)' in r.getMessage() for r in caplog.records)


def test_archive_rate_limit_halts_the_slice_pauses_seeding_and_resumes(tmp_path, caplog):
    syms = tuple(f'C{i}USDT' for i in range(8))
    feed, clock = make_feed(tmp_path, symbols=syms)
    caplog.set_level(logging.WARNING, logger='futfeed')
    calls = []

    def loader(sym, cache_dir, start, end, use_rest_tail=True):
        calls.append(sym)
        raise fd.RateLimited('HTTP 429')
    feed._loader = loader
    left = feed.seed_some(5)
    assert left == 8 and len(calls) <= config.FUTFEED_SEED_WORKERS                        # nothing new is submitted after the first 429
    assert any('418/429' in r.getMessage() for r in caplog.records)
    n = len(calls)
    assert feed.seed_some(5) == 8 and len(calls) == n                                      # paused: no request at all
    clock.t += FF.RATE_PAUSE_S + 1
    feed._loader = lambda sym, d, s, e, use_rest_tail=True: bars(2700, 5, end_t=e - HOUR)
    assert feed.seed_some(5) == 0


def test_disk_full_halts_seeding(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT'))
    monkeypatch.setattr(config, 'FUTFEED_MAX_DISK_MB', 0)
    feed._loader = lambda *a, **k: pytest.fail('no download once the disk cap is reached')
    assert feed.seed_some(5) == 2


def test_the_loader_never_sees_the_order_path_or_the_futfeed_status_a_raising_status_cannot_stop_seeding(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT',))
    feed._loader = lambda sym, d, s, e, use_rest_tail=True: bars(2700, 5, end_t=e - HOUR)
    monkeypatch.setattr(feed, 'status_text', lambda now=None: (_ for _ in ()).throw(RuntimeError('x')))
    assert feed.status_tick(10.0) is None
    assert feed.seed_some(5) == 0


# ------------------------------------------------------------------------------------------------ safety-review fixes (T1.3c)
def test_a_crash_between_the_download_and_the_cache_write_never_loses_the_coin(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path, symbols=('NEWUSDT',))
    feed._loader = lambda sym, d, s, e, use_rest_tail=True: bars(300, 3, end_t=e - HOUR)
    monkeypatch.setattr(feed.cache, 'merge', lambda *a, **k: (_ for _ in ()).throw(OSError('disk error')))
    with pytest.raises(OSError):
        feed.seed_symbol('NEWUSDT')
    assert 'NEWUSDT' not in feed._seed_tried and not os.path.exists(os.path.join(feed.root, FF.SEED_TRIED_FILE))
    feed2, _ = make_feed(tmp_path, symbols=('NEWUSDT',))                       # restart: the coin is asked again
    assert feed2.needs_seed('NEWUSDT')


def test_an_empty_archive_answer_is_asked_once_per_process_but_never_persisted(tmp_path):
    feed, _ = make_feed(tmp_path, symbols=('NEWUSDT',))
    feed._loader = lambda sym, d, s, e, use_rest_tail=True: bars(0, 3, end_t=e - HOUR) if False else __import__('numpy').empty((0, 7))
    assert feed.seed_symbol('NEWUSDT') == 'empty' and not feed.needs_seed('NEWUSDT')
    assert not os.path.exists(os.path.join(feed.root, FF.SEED_TRIED_FILE))
    feed2, _ = make_feed(tmp_path, symbols=('NEWUSDT',))
    assert feed2.needs_seed('NEWUSDT')


def test_concurrent_seed_tried_saves_always_leave_a_valid_file(tmp_path):
    feed, _ = make_feed(tmp_path)
    for i in range(40):
        feed._seed_tried.add(f'C{i}USDT')
    errs = []

    def go():
        try:
            for _ in range(25):
                feed._save_seed_tried()
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with open(os.path.join(feed.root, FF.SEED_TRIED_FILE), encoding='utf-8') as f:
        assert sorted(json.load(f)) == sorted(feed._seed_tried)
    assert errs == [] and not os.path.exists(os.path.join(feed.root, FF.SEED_TRIED_FILE + '.tmp'))


def test_index_never_overwrites_a_newer_merge_and_status_line_does_no_file_io(tmp_path, monkeypatch):
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'BBBUSDT'))
    fill_cache(feed, ['AAAUSDT'], n=config.WINDOW_BARS)
    feed.cache._idx.clear()
    assert feed.cache.peek('AAAUSDT') is None
    monkeypatch.setattr(feed.cache, 'load', lambda s: pytest.fail('the command thread must not load a coin file'))
    assert feed.status_line() == 'فيد الفيوتشرز: بيحمّل البيانات الأولية 0/2 عملة (0%) - الفجوات لحد ما يخلص طبيعية'
    monkeypatch.undo()
    feed.cache._idx['AAAUSDT'] = (config.WINDOW_BARS, 123)             # a merge() landed first
    assert feed.cache.index('AAAUSDT') == (config.WINDOW_BARS, 123)
    assert feed.seed_progress(io=False) == (1, 2) and feed.status_line().startswith('فيد الفيوتشرز: بيحمّل البيانات الأولية 1/2 عملة (50%)')


def test_ws_candles_are_flushed_while_a_slow_archive_download_is_running(tmp_path, monkeypatch):
    monkeypatch.setattr(FF, 'SEED_WAIT_S', 0.05)
    feed, _ = make_feed(tmp_path, symbols=('AAAUSDT', 'SLOWUSDT'))
    fill_cache(feed, ['AAAUSDT'], n=2600, end_t=T_NOW - HOUR)
    done = threading.Event()

    def loader(sym, d, s, e, use_rest_tail=True):
        feed.handle_ws_message(kline_msg('AAAUSDT', T_NOW))
        deadline = time.time() + 5
        while time.time() < deadline and feed.cache.last_t('AAAUSDT') != T_NOW:      # only the seeding loop's flush can store it
            time.sleep(0.02)
        done.set()
        return bars(2700, 5, end_t=e - HOUR)
    feed._loader = loader
    feed.seed_some(30)
    assert done.is_set() and feed.cache.last_t('AAAUSDT') == T_NOW


def test_stop_flag_ends_the_slice_without_starting_new_coins(tmp_path):
    syms = tuple(f'C{i}USDT' for i in range(10))
    feed, _ = make_feed(tmp_path, symbols=syms)
    calls = []

    def loader(sym, d, s, e, use_rest_tail=True):
        calls.append(sym)
        feed.stop.set()
        return bars(2700, 5, end_t=e - HOUR)
    feed._loader = loader
    feed.seed_some(30, workers=1)
    assert len(calls) == 1


def test_stderr_tail_is_redacted_before_it_reaches_the_log(tmp_path, monkeypatch, caplog):
    assert FF.redact_text('boom api_key=abc123 SECRET: s3cr3t') == 'boom api_key=*** SECRET: ***'
    assert '***' in FF.redact_text('x ' + 'A1' * 25) and 'A1A1A1A1A1A1A1A1A1A1A1A1A1' not in FF.redact_text('x ' + 'A1' * 25)
    feed, _ = _feed3(tmp_path, full=('AAAUSDT', 'BBBUSDT', 'CCCUSDT'))
    caplog.set_level(logging.WARNING, logger='futfeed')
    monkeypatch.setattr(FF.subprocess, 'run', _Run(rc=1, err=b'File "x.py"\nValueError: token=LEAK-CANARY-123 failed'))
    feed.build(T_NOW, features=['ret1'])
    msgs = ' '.join(r.getMessage() for r in caplog.records)
    assert 'ValueError' in msgs and 'LEAK-CANARY-123' not in msgs and 'token=***' in msgs
