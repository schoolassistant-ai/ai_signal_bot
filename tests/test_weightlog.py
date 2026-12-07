"""Spot weight observability (weightlog.py + the hook in binance._get + /weight). Read-only: no behaviour change, never raises, spot only, bounded file. No network (fake session)."""
import json
import os

import pytest

import binance
import bot
import config
import telegram
import weightlog as W


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SPOT_WEIGHT_LOG', True)
    W._CUR.clear()
    W._BAD['errors'] = 0
    binance._BACKOFF.clear()
    yield
    W._CUR.clear()


T = 1_794_996_000.0          # 2026-11-18 10:00:00 UTC


def rows(tmp_path):
    p = tmp_path / 'spot_weight.jsonl'
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_default_is_on_and_the_flag_is_listed():
    assert config.SPOT_WEIGHT_LOG is True and 'SPOT_WEIGHT_LOG' in config.FEATURE_FLAGS


def test_estimated_weights_follow_the_documented_table():
    assert W.est_weight('/api/v3/klines', {'symbol': 'X'}) == 2
    assert W.est_weight('/api/v3/exchangeInfo') == 20
    assert W.est_weight('/api/v3/ticker/24hr') == 80 and W.est_weight('/api/v3/ticker/24hr', {'symbol': 'X'}) == 2
    assert W.est_weight('/api/v3/ticker/price') == 4 and W.est_weight('/api/v3/ticker/price', {'symbol': 'X'}) == 2
    assert W.est_weight('/api/v3/other') == 1


def test_a_minute_is_aggregated_and_written_when_the_next_minute_starts(tmp_path):
    W.observe('spot', '/api/v3/klines', {'symbol': 'A'}, 200, {'X-MBX-USED-WEIGHT-1M': '100'}, now=T + 5)
    W.observe('spot', '/api/v3/klines', {'symbol': 'B'}, 200, {'X-MBX-USED-WEIGHT-1M': '840'}, now=T + 20)
    W.observe('spot', '/api/v3/exchangeInfo', None, 418, {'X-MBX-USED-WEIGHT-1M': '846'}, now=T + 30)
    assert rows(tmp_path) == []                                                       # the minute is still open
    W.observe('spot', '/api/v3/klines', {'symbol': 'A'}, 429, {'X-MBX-USED-WEIGHT-1M': '10'}, now=T + 65)
    assert rows(tmp_path) == [dict(m='2026-11-18T10:00', used_max=846, n=3, ours=24, c418=1, c429=0)]
    W.flush_current()
    assert rows(tmp_path)[1] == dict(m='2026-11-18T10:01', used_max=10, n=1, ours=2, c418=0, c429=1)


def test_only_spot_is_observed_and_the_flag_off_records_nothing(tmp_path, monkeypatch):
    W.observe('https://fapi.binance.com', '/fapi/v1/klines', None, 200, {'X-MBX-USED-WEIGHT-1M': '5'}, now=T)
    monkeypatch.setattr(config, 'SPOT_WEIGHT_LOG', False)
    W.observe('spot', '/api/v3/klines', None, 200, {'X-MBX-USED-WEIGHT-1M': '5'}, now=T)
    W.flush_current()
    assert rows(tmp_path) == [] and W._CUR == {}


@pytest.mark.parametrize('headers', [None, {}, {'X-MBX-USED-WEIGHT-1M': 'abc'}, {'X-MBX-USED-WEIGHT-1M': None}, 'not a dict'])
def test_bad_headers_never_raise_and_still_count_the_request(tmp_path, headers):
    W.observe('spot', '/api/v3/klines', None, 200, headers, now=T)
    W.flush_current()
    r = rows(tmp_path)
    assert len(r) == 1 and r[0]['n'] == 1 and r[0]['used_max'] == 0


def test_an_unwritable_directory_never_raises(monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', os.path.join(str(os.sep), 'nonexistent_dir_for_test', 'x\0y'))
    W.observe('spot', '/api/v3/klines', None, 200, {'X-MBX-USED-WEIGHT-1M': '1'}, now=T)
    W.flush_current()
    assert W._BAD['errors'] >= 1


def test_the_file_is_bounded_to_the_newest_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(W, 'KEEP_MINUTES', 10)
    for i in range(40):
        W._append(dict(m=f'2026-11-18T10:{i:02d}', used_max=i, n=1, ours=2, c418=0, c429=0))
    got = rows(tmp_path)
    assert len(got) <= 20 and got[-1]['used_max'] == 39


class FakeResp:
    def __init__(self, status, headers=None):
        self.status_code, self.headers = status, headers or {}

    def raise_for_status(self):
        pass

    def json(self):
        return {'ok': 1}


def test_binance_get_feeds_the_log_on_success_and_on_a_ban_and_behaviour_is_unchanged(tmp_path, monkeypatch):
    seq = [FakeResp(200, {'X-MBX-USED-WEIGHT-1M': '300'}), FakeResp(418, {'X-MBX-USED-WEIGHT-1M': '846', 'Retry-After': '524'})]
    monkeypatch.setattr(binance.S, 'get', lambda url, params=None, timeout=0: seq.pop(0))
    monkeypatch.setattr(binance, 'BAN_NOTIFIER', None)
    assert binance._get('/api/v3/klines', {'symbol': 'A'}) == {'ok': 1}
    with pytest.raises(binance.RateLimited):
        binance._get('/api/v3/exchangeInfo')
    W.flush_current()
    r = rows(tmp_path)
    assert len(r) == 1 and r[0]['used_max'] == 846 and r[0]['n'] == 2 and r[0]['c418'] == 1 and r[0]['ours'] == 22
    assert binance.backoff_remaining() > 400                                           # the ban handling is exactly as before


def test_futures_requests_are_not_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(binance.S, 'get', lambda url, params=None, timeout=0: FakeResp(200, {'X-MBX-USED-WEIGHT-1M': '9'}))
    binance._get('/fapi/v1/ticker/price', {'symbol': 'A'}, bases=[config.FUTURES_BASE], tries=1)
    W.flush_current()
    assert rows(tmp_path) == []


def test_summary_text_exact():
    data = [dict(m='2026-11-18T10:03', used_max=846, n=900, ours=120, c418=1, c429=0), dict(m='2026-11-18T10:04', used_max=300, n=40, ours=250, c418=0, c429=0)]
    assert W.summary_text(data) == ('📊 <b>وزن طلبات السبوت</b> (آخر 48 ساعة، الحد 6000 في الدقيقة)\n'
                                    'دقايق فيها طلبات: 2 | طلبات 418: 1 | طلبات 429: 0\n'
                                    'أعلى وزن مستخدم (1m): 846 الساعة 2026-11-18T10:03 UTC (إحنا حوالي 120)\n'
                                    'أعلى دقايق (الوزن المستخدم | تقديرنا | الباقي من غيرنا):\n'
                                    '• 2026-11-18T10:03 | 846 | 120 | 726\n'
                                    '• 2026-11-18T10:04 | 300 | 250 | 50\n'
                                    'أعلى وزن من غيرنا: 726 الساعة 2026-11-18T10:03 UTC')
    assert W.summary_text([]) == '📊 <b>وزن طلبات السبوت</b>\nلسه مفيش بيانات (التسجيل بيبدأ مع أول طلب).'


def test_the_weight_command_is_owner_only_and_read_only(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot.handle_message({'text': '/weight', 'from': {'id': 999}})
    assert sent == []
    bot.handle_message({'text': '/weight', 'from': {'id': 111}})
    assert sent[-1].startswith('📊 <b>وزن طلبات السبوت</b>')


# ---------------------------------------------------------------- A26: minute view + WEIGHT_PROBE (read-only measurement)
def _r(m, used, ours=0, c418=0, c429=0):
    return dict(m=m, used_max=used, n=1, ours=ours, c418=c418, c429=c429)


def test_minute_profile_median_max_and_bans_per_minute_of_the_hour():
    data = [_r('2026-11-18T10:00', 2100, 100), _r('2026-11-18T11:00', 900, 0), _r('2026-11-18T12:00', 4000, 0, c429=2),
            _r('2026-11-18T10:03', 6000, 600, c418=1), _r('2026-11-18T10:13', 9999, 0), _r('2026-11-18T10:01', 0, 5)]
    p = W.minute_profile(data)
    assert p[0] == dict(n=3, med=2000, max=4000, bans=2)            # others 2000, 900, 4000 -> lower middle of [900, 2000, 4000]
    assert p[3] == dict(n=1, med=5400, max=5400, bans=1)
    assert p[1] == dict(n=0, med=None, max=None, bans=0)              # no X-MBX header seen in that minute: no sample
    assert 13 not in p and set(p) == set(range(10))


def test_profile_text_exact_and_the_weight_command_appends_it(tmp_path, monkeypatch):
    data = [_r('2026-11-18T10:00', 2100, 100), _r('2026-11-18T10:07', 300, 50, c429=1)]
    assert W.profile_text(data) == ('⏱ دقايق الساعة (آخر 48 ساعة): الدقيقة | عينات | وزن غيرنا (الوسيط / الأعلى) | 418+429\n'
                                    '• :00 | 1 | 2000 / 2000 | 0\n• :01 | 0 | - | 0\n• :02 | 0 | - | 0\n• :03 | 0 | - | 0\n• :04 | 0 | - | 0\n'
                                    '• :05 | 0 | - | 0\n• :06 | 0 | - | 0\n• :07 | 1 | 250 / 250 | 1\n• :08 | 0 | - | 0\n• :09 | 0 | - | 0')
    (tmp_path / 'spot_weight.jsonl').write_text(json.dumps(_r(W._minute(__import__('time').time() - 60), 700, 20)) + '\n')
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot.handle_message({'text': '/weight', 'from': {'id': 111}})
    assert sent[-1].startswith('📊 <b>وزن طلبات السبوت</b>') and '\n\n⏱ دقايق الساعة' in sent[-1] and '\n\n🕐 قرار وقت الجلب' in sent[-1]


def test_weight_probe_is_off_by_default_and_listed():
    import weightprobe
    assert config.WEIGHT_PROBE is False and 'WEIGHT_PROBE' in config.FEATURE_FLAGS
    assert weightprobe.start(__import__('threading').Event()) is None


def test_weight_probe_offsets_and_next_time():
    import weightprobe as P
    config_off = '420, 10,x,3600,-1,30,10'
    old = config.WEIGHT_PROBE_OFFSETS_S
    try:
        config.WEIGHT_PROBE_OFFSETS_S = config_off
        assert P.offsets() == [10, 30, 420]
    finally:
        config.WEIGHT_PROBE_OFFSETS_S = old
    assert P.next_at(T, [10, 30, 420]) == T + 10                       # T is exactly HH:00:00
    assert P.next_at(T + 10, [10, 30, 420]) == T + 30                  # strictly after now
    assert P.next_at(T + 500, [10, 30, 420]) == T + 3600 + 10          # past the last offset: next hour
    assert P.next_at(T, []) is None


def test_weight_probe_sends_one_weight_1_request_that_lands_in_the_log(tmp_path, monkeypatch):
    import weightprobe as P
    calls = []
    monkeypatch.setattr(binance.S, 'get', lambda url, params=None, timeout=0: calls.append(url) or FakeResp(200, {'X-MBX-USED-WEIGHT-1M': '2222'}))
    assert P.probe_once() == 'ok'
    assert len(calls) == 1 and calls[0].endswith('/api/v3/ping')
    W.flush_current()
    assert rows(tmp_path)[-1]['used_max'] == 2222 and rows(tmp_path)[-1]['ours'] == 1


def test_weight_probe_never_sends_inside_a_ban_and_never_raises(tmp_path, monkeypatch):
    import weightprobe as P
    calls = []
    monkeypatch.setattr(binance.S, 'get', lambda url, params=None, timeout=0: calls.append(url) or FakeResp(200))
    binance._BACKOFF['spot'] = {'until': __import__('time').time() + 300, 'hits': 1, 'code': 418}
    assert P.probe_once() == 'skipped_ban' and calls == []
    binance._BACKOFF.clear()
    monkeypatch.setattr(binance.S, 'get', lambda url, params=None, timeout=0: FakeResp(429, {'Retry-After': '5'}))
    monkeypatch.setattr(binance, 'BAN_NOTIFIER', None)
    assert P.probe_once() == 'banned'
    binance._BACKOFF.clear()

    def boom(url, params=None, timeout=0):
        raise OSError('x')
    monkeypatch.setattr(binance.S, 'get', boom)
    monkeypatch.setattr(binance.time, 'sleep', lambda s: None)
    assert P.probe_once() == 'error'


def test_weight_probe_loop_fires_at_the_offsets_and_stops(monkeypatch):
    import threading
    import weightprobe as P
    monkeypatch.setattr(config, 'WEIGHT_PROBE_OFFSETS_S', '10,30')
    now = [T + 5]
    fired = []

    class Stop:
        def __init__(self):
            self.n = 0

        def is_set(self):
            return self.n >= 3

        def wait(self, s):
            now[0] += s
            self.n += 1
            return self.n > 3
    monkeypatch.setattr(P, 'probe_once', lambda: fired.append(now[0]) or 'ok')
    P.run(Stop(), clock=lambda: now[0])
    assert fired == [T + 10, T + 30, T + 3610]
    assert isinstance(threading.Event(), object)


# ---------------------------------------------------------------- A33: fetch-time decision read-out (median / p95 used weight, bans, pre-registered rule)
def _hours(minute, used, n=24, **kw):
    return [_r(f'2026-12-0{1 + h // 24}T{h % 24:02d}:{minute:02d}', used, **kw) for h in range(n)]


def test_decision_profile_median_p95_of_used_weight():
    data = [_r(f'2026-12-01T{h:02d}:00', 100 * (h + 1)) for h in range(20)]          # used 100..2000
    p = W.decision_profile(data)
    assert p[0] == dict(n=20, med=1000, p95=1900, bans=0)                             # nearest rank: ceil(0.95*20)=19th value
    assert p[5] == dict(n=0, med=None, p95=None, bans=0)


def test_decision_rule_wait_early_late():
    assert W.decision(_hours(0, 500) + _hours(7, 500, n=10))[0] == 'wait'             # late window has < 24 samples
    quiet = _hours(0, 800) + _hours(1, 700) + _hours(7, 900) + _hours(8, 600)
    assert W.decision(quiet)[0] == 'early'
    banned_early = quiet + [_r('2026-12-02T05:01', 5900, c429=1)]
    assert W.decision(banned_early)[0] == 'late'
    assert W.decision(banned_early + [_r('2026-12-02T05:07', 5900, c418=1)])[0] == 'early'   # bans in both: no reason to move
    busy_early = _hours(0, 3500) + _hours(1, 3400) + _hours(7, 900) + _hours(8, 600)
    assert W.decision(busy_early)[0] == 'late'
    assert W.decision(_hours(0, 3500) + _hours(1, 3400) + _hours(7, 3100) + _hours(8, 3100))[0] == 'early'


def test_decision_text_exact():
    data = _hours(0, 800) + _hours(1, 700) + _hours(7, 900) + _hours(8, 600)
    t = W.decision_text(data)
    lines = t.split('\n')
    assert lines[0] == '🕐 قرار وقت الجلب - الوزن المستخدم على الـ IP (كله، إحنا وغيرنا) من 2026-12-01T00:00 UTC: الدقيقة | عينات | الوسيط | p95 | 418+429'
    assert lines[1] == '• :00 | 24 | 800 | 800 | 0' and lines[3] == '• :02 | 0 | - | - | 0'
    assert lines[-2] == 'بدري (:00-:01): عينات 48 | p95 800 | حظر 0 ; متأخر (:07-:08): عينات 48 | p95 900 | حظر 0'
    assert lines[-1] == '➡️ القاعدة بتقول: بدري (:00:15)'
    assert W.decision_text([]).split('\n')[-1] == '⏳ عينات أقل من 24 في نافذة - لسه بدري على القرار'
