"""Parallel archive fetch (6 coins) with a serial REST tail, atomic cache files, and a whole-run stop on 429/418. No network (archive + REST are faked)."""
import os
import threading
import time

import numpy as np
import pytest

import futures_data as FD
import monthly_job as M
import spot_data as SD

HOUR = 3_600_000
START = 1_700_000_000_000 // HOUR * HOUR


def month_arr(t0, n=720):
    t = t0 + np.arange(n) * HOUR
    c = 100 + np.arange(n) * 0.01
    return np.column_stack([t, c, c + 1, c - 1, c, np.ones(n), np.ones(n) * 1e6]).astype(float)


def cfg(tmp_path, **kw):
    c = dict(workdir=str(tmp_path), years=0.5, warmup_days=10, end_ms=1_780_000_000_000 // (24 * HOUR) * 24 * HOUR)
    c.update(kw)
    return c


class Gauge:
    """Counts how many calls are inside the critical section at once."""

    def __init__(self):
        self.now = self.peak = 0
        self.lock = threading.Lock()

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)

    def __exit__(self, *a):
        with self.lock:
            self.now -= 1


def slow_loader(gauge, delay=0.15, bars=3000, order=None):
    def load(s, cache, start, end, budget):
        with gauge:
            time.sleep(delay)
        if order is not None:
            order.append(s)
        t = start + np.arange(bars) * HOUR
        return np.column_stack([t, np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars), np.ones(bars)]).astype(float)
    return load


def test_up_to_six_coins_load_at_once_and_the_dataset_order_is_the_symbol_order(tmp_path):
    g, order = Gauge(), []
    syms = ['BTCUSDT'] + [f'C{i:02d}USDT' for i in range(23)]
    t0 = time.time()
    raw, grid0, skipped = M.fetch_all(cfg(tmp_path), syms, slow_loader(g, 0.15, order=order), SD.RestBudget(), lambda *a: None)
    took = time.time() - t0
    assert 2 <= g.peak <= 6 and took < 24 * 0.15 * 0.6                                      # parallel (24 x 0.15 s serial = 3.6 s), never above 6 workers
    assert list(raw) == syms and skipped == {}                                              # the ORDER of the dict (= the coin order of the training data) is the symbol order
    one = M.fetch_all(cfg(tmp_path / 'one', fetch_workers=1), syms, slow_loader(Gauge(), 0.0), SD.RestBudget(), lambda *a: None)
    assert list(one[0]) == syms


def test_the_rest_tail_stays_serial_under_the_shared_budget(tmp_path, monkeypatch):
    g = Gauge()

    class Resp:
        status_code, headers = 200, {'X-MBX-USED-WEIGHT-1M': '10'}

        def json(self):
            return []

        def raise_for_status(self):
            pass

    class Sess:
        def get(self, *a, **k):
            with g:
                time.sleep(0.05)
            return Resp()
    sess = Sess()
    budget = SD.RestBudget()
    ts = [threading.Thread(target=SD.rest_tail, args=(f'S{i}', 0, 3 * HOUR, budget, sess)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert g.peak == 1 and budget.calls == 8                                                # one REST call at a time, counted exactly (no lost updates)


def test_a_rate_limit_in_one_worker_stops_the_whole_fetch_and_cancels_the_queue(tmp_path):
    started = []

    def loader(s, cache, start, end, budget):
        started.append(s)
        time.sleep(0.05)
        if s == 'C03USDT':
            raise SD.RateLimited('HTTP 418 from the spot REST API, Retry-After 900s: stopping the run (no retry)', status=418, retry_after=900)
        t = start + np.arange(3000) * HOUR
        return np.column_stack([t] + [np.ones(3000)] * 6)
    syms = ['BTCUSDT'] + [f'C{i:02d}USDT' for i in range(60)]
    with pytest.raises(SD.RateLimited) as ei:
        M.fetch_all(cfg(tmp_path), syms, loader, SD.RestBudget(), lambda *a: None)
    assert ei.value.retry_after == 900 and len(started) < len(syms)                         # the queued coins never started


def test_cache_files_are_written_atomically_verified_before_counting_and_a_corrupt_one_is_refetched(tmp_path, monkeypatch):
    d = tmp_path / 'raw' / 'X'
    d.mkdir(parents=True)
    f = str(d / '2026-01.npy')
    # 1. a killed run leaves a *.part file: never read, swept at the next start
    open(str(d / '2026-02.npy.123.456.part'), 'wb').write(b'half a file')
    open(str(d / '2026-03.tmp.npy'), 'wb').write(b'old style temp')
    assert SD.sweep_partials(str(tmp_path / 'raw')) == 2 and os.listdir(str(d)) == []
    # 2. a truncated / corrupt file under the FINAL name is not trusted: deleted and fetched again
    good = month_arr(1_767_225_600_000, 744)
    SD.save_atomic(f, good)
    assert np.array_equal(SD.load_cached(f), good)
    open(f, 'wb').write(open(f, 'rb').read()[:200])                                          # truncated
    assert SD.load_cached(f) is None and not os.path.exists(f)
    for bad in (np.zeros((0, 7)), np.full((3, 7), np.nan), np.ones((4, 6)), month_arr(0, 10)[::-1]):
        np.save(f, bad)
        assert SD.load_cached(f) is None
    # 3. a checksum failure raises BEFORE anything is written: nothing is cached
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: b'x' if url.endswith('.CHECKSUM') is False else b'0' * 64 + b'  file.zip')
    with pytest.raises(ValueError):
        SD.load_symbol('X', str(tmp_path / 'raw'), 1_767_225_600_000, 1_767_225_600_000 + 744 * HOUR, SD.RestBudget())
    assert [n for n in os.listdir(str(d)) if n.endswith('.npy')] == []
    # 4. concurrent writers of DIFFERENT files never share a temp name
    names = set()
    real_open = open

    def spy(path, mode='r', *a, **k):
        if str(path).endswith('.part'):
            names.add(str(path))
        return real_open(path, mode, *a, **k)
    monkeypatch.setattr('builtins.open', spy)
    ts = [threading.Thread(target=SD.save_atomic, args=(str(d / f'm{i}.npy'), good)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    monkeypatch.undo()
    assert len(names) == 6 and sorted(n for n in os.listdir(str(d)) if n.endswith('.part')) == []


def test_load_symbol_from_several_threads_counts_downloads_exactly(tmp_path, monkeypatch):
    end = 1_780_000_000_000 // (24 * HOUR) * 24 * HOUR
    start = end - 100 * 24 * HOUR
    files = {}

    def fetch(url):
        files[url] = files.get(url, 0) + 1
        time.sleep(0.002)
        ym = url.split('-1h-')[1][:7]
        import calendar
        import time as _t
        t0 = calendar.timegm(_t.strptime(ym + '-01', '%Y-%m-%d')) * 1000
        return month_arr(t0, 24 * 28)
    monkeypatch.setattr(FD, 'fetch_archive_file', fetch)
    monkeypatch.setattr(FD, '_is_recent', lambda ym, end_ms: False)
    SD.reset_stats()
    months = len(FD.month_range(start, end - 1))
    ts = [threading.Thread(target=SD.load_symbol, args=(f'S{i}', str(tmp_path), start, end, SD.RestBudget())) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert SD.STATS['files_downloaded'] == 6 * months and sum(files.values()) == 6 * months and SD.STATS['active'] == set()
    SD.reset_stats()
    SD.load_symbol('S0', str(tmp_path), start, end, SD.RestBudget())
    assert SD.STATS['files_cached'] == months and SD.STATS['files_downloaded'] == 0          # the second run uses the cache
