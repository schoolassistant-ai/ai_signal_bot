"""spot_data: archive-first history, REST only for a few missing days under a weight budget, stop on 429/418. No network (archive + REST are faked)."""
import calendar
import time

import numpy as np
import pytest

import futures_data as FD
import spot_data as SD

H = SD.HOUR_MS


def ms(s):
    return calendar.timegm(time.strptime(s, '%Y-%m-%d %H:%M')) * 1000


def bars(t0, n, base=100.0):
    t = t0 + np.arange(n) * H
    c = base + np.arange(n) * 0.01
    return np.column_stack([t, c, c + 1, c - 1, c, np.ones(n), np.ones(n) * 1e6]).astype(np.float64)


class Fake:
    """fetch_archive_file stand-in: {url: array}; anything else = not published (None)."""

    def __init__(self, files):
        self.files, self.asked = files, []

    def __call__(self, url):
        self.asked.append(url)
        return self.files.get(url)


class Resp:
    def __init__(self, status=200, rows=None, headers=None):
        self.status_code, self._rows, self.headers = status, rows or [], headers or {}

    def json(self):
        return self._rows

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class Sess:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params)))
        return self.responses.pop(0)


def krows(arr):
    return [[int(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]), int(r[0]) + H - 1, str(r[6])] for r in arr]


def test_urls_are_the_spot_archive_paths():
    assert SD.spot_url('BTCUSDT', '2026-09') == f'{FD.ARCHIVE_BASE}/data/spot/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2026-09.zip'
    assert SD.spot_url('BTCUSDT', '2026-11-03', 'daily').endswith('/data/spot/daily/klines/BTCUSDT/1h/BTCUSDT-1h-2026-11-03.zip')


def test_microsecond_spot_rows_are_converted_to_milliseconds():
    row = f'1767225600000000,1,2,0.5,1.5,10,1767229199999999,15,3,4,5,0\n'.encode()
    a = FD._parse_klines_csv(row)
    assert a[0, 0] == 1767225600000 and a[0, 6] == 15


def test_months_then_daily_files_then_rest_for_the_last_missing_day(monkeypatch, tmp_path):
    end = ms('2026-11-03 00:00')
    sep, octo = bars(ms('2026-09-01 00:00'), 30 * 24), bars(ms('2026-10-01 00:00'), 31 * 24)
    nov1, nov2 = bars(ms('2026-11-01 00:00'), 24), bars(ms('2026-11-02 00:00'), 24)
    fake = Fake({SD.spot_url('X', '2026-09'): sep, SD.spot_url('X', '2026-10'): octo, SD.spot_url('X', '2026-11-01', 'daily'): nov1})
    monkeypatch.setattr(FD, 'fetch_archive_file', fake)
    sess = Sess([Resp(rows=krows(nov2))])
    a = SD.load_symbol('X', str(tmp_path), ms('2026-09-01 00:00'), end, SD.RestBudget(), session=sess)
    assert len(a) == (30 + 31 + 2) * 24 and np.all(np.diff(a[:, 0]) == H) and a[-1, 0] + H == end
    assert len(sess.calls) == 1 and sess.calls[0][1]['startTime'] == ms('2026-11-02 00:00')          # REST only for the one missing day
    n_ask = len(fake.asked)
    SD.load_symbol('X', str(tmp_path), ms('2026-09-01 00:00'), end, SD.RestBudget(), session=Sess([Resp(rows=krows(nov2))]))
    assert all('2026-09' not in u and '2026-10' not in u for u in fake.asked[n_ask:])                   # the monthly files were cached forever


def test_more_than_three_missing_days_is_a_gap_and_rest_is_never_called(monkeypatch, tmp_path):
    end = ms('2026-11-08 00:00')
    monkeypatch.setattr(FD, 'fetch_archive_file', Fake({SD.spot_url('X', '2026-10'): bars(ms('2026-10-01 00:00'), 31 * 24)}))
    sess = Sess([])
    with pytest.raises(SD.DataGap, match='archive'):
        SD.load_symbol('X', str(tmp_path), ms('2026-10-01 00:00'), end, SD.RestBudget(), session=sess)
    assert sess.calls == []


def test_a_429_or_418_stops_at_once_with_retry_after_and_no_retry():
    for code in (429, 418):
        sess = Sess([Resp(code, headers={'Retry-After': '120'}), Resp(200)])
        with pytest.raises(SD.RateLimited, match='Retry-After 120s'):
            SD.rest_tail('X', ms('2026-11-02 00:00'), ms('2026-11-03 00:00'), SD.RestBudget(), session=sess)
        assert len(sess.calls) == 1


def test_the_budget_throttles_at_sixty_percent_and_caps_the_number_of_calls():
    slept, now = [], [1000.0]
    b = SD.RestBudget(sleep=lambda s: slept.append(s), clock=lambda: now[0])
    b.before()
    b.after({'X-MBX-USED-WEIGHT-1M': '719'})
    b.before()                                                    # 719 + 2 > 720: wait for the next minute window
    assert len(slept) == 1 and 60 <= slept[0] <= 61 and b.used == 0
    b.after({})                                                    # no header: counted by the known weight
    assert b.used == SD.KLINE_WEIGHT
    capped = SD.RestBudget(max_calls=2)
    capped.before()
    capped.before()
    with pytest.raises(SD.DataGap, match='cap'):
        capped.before()
    assert SD.THROTTLE_FRACTION == 0.60 and SD.WEIGHT_LIMIT_1M == 1200


def test_rest_rows_after_the_end_are_dropped_and_only_closed_bars_are_kept():
    end = ms('2026-11-03 00:00')
    rows = krows(bars(ms('2026-11-02 00:00'), 24))
    rows.append([end, '1', '1', '1', '1', '1', end + H - 1, '1'])                                         # an hour that is not closed before `end`
    a = SD.rest_tail('X', ms('2026-11-02 00:00'), end, SD.RestBudget(), session=Sess([Resp(rows=rows)]))
    assert len(a) == 24 and a[-1, 0] + H == end


def test_the_loader_imports_no_bot_trading_or_signed_code():
    src = open(SD.__file__, encoding='utf-8').read()
    for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'import binance', 'newOrder', 'signature', 'X-MBX-APIKEY'):
        assert bad not in src, bad
