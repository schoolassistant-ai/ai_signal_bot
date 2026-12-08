"""A42: futrec volume check (quiet at 80 %, loud /fail at 90 % through the existing healthchecks URL) and the optional pruning (off by default,
never today / yesterday, oldest whole days first). No network: requests is stubbed."""
import collections
import os

import futrec

U = collections.namedtuple('U', 'total used free')
NOW = 1765195200.0                                     # 2025-12-08 12:00 UTC


def _usage(pct):
    return lambda root: U(100, pct, 100 - pct)


class _Req:
    def __init__(self):
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(('get', url, None))

    def post(self, url, data=None, timeout=None):
        self.calls.append(('post', url, data))


def _rec(tmp_path, pct, monkeypatch):
    r = futrec.Recorder(root=str(tmp_path), fetcher=object(), clock=lambda: NOW, sleep=lambda s: None, floor=5e6, hc_url='https://hc.example/abc')
    r.usage = _usage(pct)
    req = _Req()
    monkeypatch.setattr(futrec, 'requests', req)
    return r, req


def test_levels_and_pings(tmp_path, monkeypatch):
    for pct, want in ((50, [('get', 'https://hc.example/abc', None)]),
                      (82, [('post', 'https://hc.example/abc', b'futrec disk 82% full')]),
                      (91, [('post', 'https://hc.example/abc/fail', b'futrec disk 91% full')])):
        r, req = _rec(tmp_path, pct, monkeypatch)
        r._ping({'gaps': 0})
        assert req.calls == want, pct


def test_full_volume_is_loud_even_in_an_hour_that_recorded_nothing(tmp_path, monkeypatch):
    r, req = _rec(tmp_path, 95, monkeypatch)
    r._ping({'gaps': -1})
    assert req.calls == [('post', 'https://hc.example/abc/fail', b'futrec disk 95% full')]
    r, req = _rec(tmp_path, 50, monkeypatch)
    r._ping({'gaps': -1})
    assert req.calls == []


def test_thresholds_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv('FUTREC_DISK_WARN_PCT', '60')
    monkeypatch.setenv('FUTREC_DISK_FAIL_PCT', 'junk')
    r, _ = _rec(tmp_path, 65, monkeypatch)
    assert r.disk_check() == ('warn', 65.0)
    r.usage = _usage(90)
    assert r.disk_check() == ('fail', 90.0)


def _days(root, days):
    for d in days:
        for series in ('oi', 'premium'):
            p = os.path.join(root, series, f'dt={d}')
            os.makedirs(p)
            open(os.path.join(p, 'part-00.jsonl.gz'), 'wb').close()
        os.makedirs(os.path.join(root, 'manifest'), exist_ok=True)
        open(os.path.join(root, 'manifest', f'dt={d}.json'), 'w').close()


def test_prune_off_by_default(tmp_path, monkeypatch):
    _days(str(tmp_path), ['2025-12-01', '2025-12-02'])
    r, _ = _rec(tmp_path, 99, monkeypatch)
    r.disk_check()
    assert sorted(futrec.day_dirs(str(tmp_path))) == ['2025-12-01', '2025-12-02']


def test_prune_oldest_first_until_below_and_never_today_or_yesterday(tmp_path):
    root = str(tmp_path)
    _days(root, ['2025-12-01', '2025-12-02', '2025-12-03', '2025-12-07', '2025-12-08'])
    left = {'n': 0}

    def usage(_):
        n = len(futrec.day_dirs(root))
        left['n'] = n
        return U(100, 60 + 5 * n, 0)                    # 5 days -> 85 %, each day 5 %
    assert futrec.prune(root, 75, NOW, usage) == ['2025-12-01']             # one day per check
    assert futrec.prune(root, 75, NOW, usage) == ['2025-12-02']
    assert futrec.prune(root, 75, NOW, usage) == []                          # 75 % reached
    assert sorted(futrec.day_dirs(root)) == ['2025-12-03', '2025-12-07', '2025-12-08']
    assert futrec.prune(root, 8, NOW, usage) == []                           # a threshold below 50 is off
    assert futrec.prune(root, 50, NOW, usage) == ['2025-12-03']
    assert futrec.prune(root, 50, NOW, usage) == []                          # never yesterday / today
    assert sorted(futrec.day_dirs(root)) == ['2025-12-07', '2025-12-08']
    assert not os.path.exists(os.path.join(root, 'manifest', 'dt=2025-12-01.json'))
    assert futrec.prune(root, 0, NOW, usage) == []
