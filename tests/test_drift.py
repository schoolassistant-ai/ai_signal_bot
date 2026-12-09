"""A37 drift detector (performance part). Pure statistics + the run/send/daily paths with fakes; no network, no Telegram."""
import ast
import inspect
import json
import os
import random
from datetime import datetime, timedelta

import pytest

import config
import drift
import trades

NOW = datetime(2026, 12, 8, 0, 40, 0)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    monkeypatch.setattr(drift, 'LAST', {})
    sent = []

    def send_long(text, **k):
        sent.append(('loud', text))
        return [1]
    monkeypatch.setattr(drift.telegram, 'send_long', send_long)

    class _Q:
        def __enter__(self):
            sent.append(('quiet-on', None))

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(drift.telegram, 'quiet', lambda: _Q())
    return sent


def _rs(n, mean, sd=1.0, seed=7):
    rnd = random.Random(seed)
    return [rnd.gauss(mean, sd) for _ in range(n)]


def _state(rs, start=NOW - timedelta(days=60)):
    closed = [dict(live_status='closed', live_realized_R=r, live_closed_at=(start + timedelta(hours=6 * i)).isoformat()) for i, r in enumerate(rs)]
    return {'open': [], 'closed': closed}


def test_thin_book_makes_no_claim():
    v = drift.evaluate(_rs(29, -1.0), 0.1, 'wf')
    assert v['verdict'] == drift.THIN and v['windows'] == []


def test_healthy_book_is_ok():
    v = drift.evaluate(_rs(120, 0.15, seed=1), 0.1, 'wf')
    assert v['verdict'] == drift.OK and [w['n'] for w in v['windows']] == [30, 60, 100]


def test_mild_shortfall_warns_strong_decay_alerts():
    warn = drift.evaluate([0.1] * 10 + _rs(30, -0.4, sd=1.0, seed=3), 0.1, 'wf')
    assert warn['verdict'] in (drift.WARN, drift.ALERT)
    bad = drift.evaluate(_rs(100, -0.5, sd=1.0, seed=5), 0.1, 'wf')
    assert bad['verdict'] == drift.ALERT and any(r.startswith('D1') or r.startswith('D2') for r in bad['reasons'])


def test_d1_alert_needs_60_trades():
    """z < -2.5 on only 30-59 trades is a WARN (quiet), never a confirmed decay."""
    v = drift.evaluate([-0.6, -0.4] * 20, 0.1, 'wf')            # n = 40, mean -0.5, tiny SE -> z far below -2.5
    d1 = [r for r in v['reasons'] if r.startswith('D1')]
    assert d1 and v['windows'][-1]['n'] == 30
    assert v['verdict'] in (drift.WARN, drift.ALERT)
    if v['verdict'] == drift.ALERT:
        assert any(r.startswith('D2') for r in v['reasons'])      # only the CUSUM may confirm it this early


def test_cusum_detects_a_slow_bleed():
    rs = _rs(60, 0.1, seed=11) + _rs(60, -0.6, seed=12)
    top, first = drift.cusum(rs, 0.1, 1.0)
    assert first is not None and first >= 60
    assert drift.cusum(_rs(120, 0.1, seed=13), 0.1, 1.0)[1] is None


def test_trade_rate_warning():
    v = drift.evaluate(_rs(60, 0.12, seed=2), 0.1, 'wf', trades_30d=2, ref_tpm=20)
    assert v['rate'] == 0.1 and any(r.startswith('D4') for r in v['reasons']) and v['verdict'] in (drift.WARN, drift.ALERT)


def test_reference_zero_when_no_wf():
    assert drift._wf_ref(None) == (0.0, 'zero', None)
    assert drift._wf_ref({'wf': {'summary': {'mean_R': 0.08, 'trades_per_month': 30}}}) == (0.08, 'wf', 30.0)


def test_run_reads_live_without_writing_state():
    st = _state(_rs(70, 0.1, seed=4))
    before = json.dumps(st, sort_keys=True)
    rep = drift.run(st, now=NOW)
    assert json.dumps(st, sort_keys=True) == before
    assert rep['books'][0]['book'] == 'live' and rep['books'][0]['n'] == 70 and rep['books'][0]['ref_src'] == 'zero'
    assert drift.LAST['books'][0]['book'] == 'live'


def test_report_text_exact_and_recommends_only():
    rep = {'at': '2026-12-08T00:40:00', 'error': None, 'books': [
        dict(book='live', n=10, ref=0.0, ref_src='zero', windows=[], cusum=None, cusum_h=None, rate=None, verdict=drift.THIN, reasons=[]),
        dict(book='champion', n=80, ref=0.1, ref_src='wf', windows=[dict(n=60, mean=-0.3, se=0.1, z=-4.0)], cusum=9.0, cusum_h=5.0, rate=None,
             verdict=drift.ALERT, reasons=['D1 z=-4.00 n=60'])]}
    assert drift.report_text(rep) == (
        '📉 <b>فحص التراجع</b> (2026-12-08T00:40:00 UTC)\n'
        '⏳ الحساب الحقيقي: 10 صفقة بس - محتاج 30 على الأقل.\n'
        '🚨 الموديل الحالي (ظل): آخر 60 صفقة متوسط -0.300R (المرجع +0.10R (من الاختبار)) z=-4.00 | D1 z=-4.00 n=60\n'
        '🚨 تراجع مؤكد: راجع الموديل ده (/shadow، /stats). اقتراح بس - مفيش أي حاجة اتغيرت، والقرار ليك (MANUAL أو /rollback_model لو لازم).\n'
        'قراءة بس - مفيش أي تغيير في الموديل أو الحجم أو الـ SL أو الوضع.')


def test_loud_only_on_a_new_alert(_env, monkeypatch):
    sent = _env
    bad = _state(_rs(100, -0.6, seed=21))
    rep = drift.run_and_send(bad)
    assert rep['books'][0]['verdict'] == drift.ALERT
    assert sent[-1][0] == 'loud' and ('quiet-on', None) not in sent          # first time: loud
    sent.clear()
    drift.run_and_send(bad)
    assert sent[0] == ('quiet-on', None)                                    # still in alert: quiet
    sent.clear()
    drift.run_and_send(_state(_rs(70, 0.2, seed=22)))
    assert sent[0] == ('quiet-on', None)                                    # OK: quiet


def test_daily_once_and_only_after_a_send(_env, monkeypatch):
    sent = _env
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    st = _state(_rs(40, 0.1))
    monkeypatch.setattr(drift.telegram, 'send_long', lambda t, **k: [])     # Telegram refused
    drift.maybe_daily(st, now=NOW, start_thread=False)
    assert drift._load_state().get('day') is None                          # not marked: retried next hour
    monkeypatch.setattr(drift.telegram, 'send_long', lambda t, **k: [1])
    drift.maybe_daily(st, now=NOW, start_thread=False)
    assert drift._load_state()['day'] == '2026-12-08'
    calls = []
    monkeypatch.setattr(drift, 'run_and_send', lambda *a, **k: calls.append(1))
    drift.maybe_daily(st, now=NOW + timedelta(hours=1), start_thread=False)
    assert calls == []
    monkeypatch.setattr(config, 'DRIFT_ENABLED', False)
    assert drift.maybe_daily(st, now=NOW + timedelta(days=1), start_thread=False) is None and calls == []


def test_command_off_and_busy(_env, monkeypatch):
    sent = _env
    monkeypatch.setattr(config, 'DRIFT_ENABLED', False)
    drift.command({'open': [], 'closed': []})
    assert sent[-1] == ('loud', drift.OFF_TEXT)
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    drift._RUN_LOCK.acquire()
    try:
        drift.command({'open': [], 'closed': []})
        assert sent[-1] == ('loud', drift.BUSY_TEXT)
    finally:
        drift._RUN_LOCK.release()


def test_live_read_returns_when_the_lock_is_held(monkeypatch):
    import threading
    import time as _t
    monkeypatch.setattr(drift, 'LOCK_WAIT_S', 0.2)
    held, release = threading.Event(), threading.Event()

    def hold():
        with trades.LOCK:
            held.set()
            release.wait(5)
    th = threading.Thread(target=hold, daemon=True)
    th.start()
    held.wait(5)
    try:
        t0 = _t.time()
        rs, _ = drift.live_rs(_state([0.1, 0.2]))
        assert rs == [0.1, 0.2] and _t.time() - t0 < 2
    finally:
        release.set()
        th.join(5)


def test_module_is_read_only_and_offline():
    tree = ast.parse(inspect.getsource(drift))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'execution', 'binance_live_execution', 'binance_execution', 'binance_account', 'binance', 'account_sync', 'journal',
                           'requests', 'registry', 's3sigv4'}, imported
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not {i for i in idents if 'order' in i.lower() or 'cancel' in i.lower() or 'promote' in i.lower() or 'suspend' in i.lower()}
    assert not idents & {'save', '_safe_save', 'set_mode', 'force_manual'}


def test_defaults_off():
    assert config.DRIFT_ENABLED is False and config.DRIFT_DAILY_HOUR_UTC == 0 and config.DRIFT_DAILY_MINUTE == 40


def test_drift_command_is_owner_only(monkeypatch):
    import bot
    calls = []
    monkeypatch.setattr(drift, 'command', lambda st: calls.append(st))
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot.handle_message({'text': '/drift', 'from': {'id': 222}})
    assert calls == []
    bot.handle_message({'text': '/drift', 'from': {'id': 111}})
    assert len(calls) == 1


def test_state_file_lives_in_data_dir():
    assert drift._state_path() == os.path.join(config.DATA_DIR, 'drift_state.json')


# ------------------------------------------------------------------ review fixes

def test_identical_losses_alert_and_report_does_not_crash():
    v = drift.evaluate([-1.0] * 70, 0.1, 'wf')
    assert v['verdict'] == drift.ALERT and v['windows'][-1]['z'] == float('-inf')
    text = drift.report_text({'at': 'x', 'error': None, 'books': [dict(book='live', **v)]})
    assert 'z=-∞' in text
    flat = drift.evaluate([0.5] * 40, 0.1, 'wf')                       # identical WINNING trades: no claim of decay, still printable
    assert flat['verdict'] == drift.OK and 'z=n/a' in drift.report_text({'at': 'x', 'error': None, 'books': [dict(book='live', **flat)]})


def test_bad_and_nan_r_values_are_skipped():
    st = _state([0.1, float('nan'), 0.2])
    st['closed'].append(dict(live_status='closed', live_realized_R='oops', live_closed_at=NOW.isoformat()))
    rs, _ = drift.live_rs(st)
    assert rs == [0.1, 0.2]


def test_an_errored_daily_run_is_sent_once_not_hourly(_env, monkeypatch):
    sent = _env
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    monkeypatch.setattr(drift, 'live_rs', lambda st: 1 / 0)
    drift.maybe_daily({'open': [], 'closed': []}, now=NOW, start_thread=False)
    n = len([x for x in sent if x[0] == 'loud'])
    assert n == 1 and drift._load_state()['day'] == '2026-12-08' and set(drift._load_state().get('verdicts', {})) <= {'features'}   # A39: no book verdicts saved from an errored run
    drift.maybe_daily({'open': [], 'closed': []}, now=NOW + timedelta(hours=1), start_thread=False)
    assert len([x for x in sent if x[0] == 'loud']) == 1


def test_a_second_daily_thread_does_not_send_twice(_env, monkeypatch):
    sent = _env
    monkeypatch.setattr(config, 'DRIFT_ENABLED', True)
    st = _state(_rs(40, 0.1))
    drift.run_and_send(st, daily=True, day='2026-12-08')
    k = len(sent)
    assert drift.run_and_send(st, daily=True, day='2026-12-08') is None and len(sent) == k


def test_never_builds_the_shadow_runner(monkeypatch):
    import shadow
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    monkeypatch.setattr(shadow, '_RUNNER', None)
    monkeypatch.setattr(shadow, 'get_runner', lambda: (_ for _ in ()).throw(AssertionError('built')))
    assert drift.shadow_books() == [] and drift._live_entry() is None


def test_shadow_books_read_from_an_existing_runner(monkeypatch, tmp_path):
    import shadow

    class Reg:
        def entries(self):
            return [{'id': 'c1', 'status': 'challenger', 'wf': {'summary': {'mean_R': 0.05, 'trades_per_month': 20}}},
                    {'id': 'champ', 'status': 'champion'}]

        def challengers(self):
            return [{'id': 'c1', 'status': 'challenger'}]

    class Runner:
        root = str(tmp_path)
        registry = Reg()
    for b, rs in (('champion', [0.1] * 3), ('c1', [0.2, float('nan'), 0.3])):
        os.makedirs(tmp_path / b)
        (tmp_path / b / 'state.json').write_text(json.dumps({'closed': [{'net_R': r, 'entry_time': '2026-12-01T00:00:00'} for r in rs]}).replace('NaN', 'null'))
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    monkeypatch.setattr(shadow, '_RUNNER', Runner())
    books = {b: (rs, e) for b, rs, _, e in drift.shadow_books()}
    assert books['champion'][0] == [0.1] * 3 and books['champion'][1]['id'] == 'champ'
    assert books['c1'][0] == [0.2, 0.3] and books['c1'][1]['wf']['summary']['mean_R'] == 0.05


def test_configured_reference_used_only_without_wf(monkeypatch):
    monkeypatch.setattr(config, 'DRIFT_REF_MEAN_R', 0.0995)
    monkeypatch.setattr(config, 'DRIFT_REF_TPM', None)
    monkeypatch.setattr(config, 'DRIFT_REF_STRESSED_R', 0.0827)
    assert drift._wf_ref(None, allow_cfg=True) == (0.0995, 'cfg', None)
    assert drift._wf_ref(None) == (0.0, 'zero', None)                                     # a challenger never uses it
    assert drift._wf_ref({'wf': {'summary': {'mean_R': 0.08, 'trades_per_month': 30}}}) == (0.08, 'wf', 30.0)     # the entry's own wf figure wins
    monkeypatch.setattr(config, 'DRIFT_REF_TPM', 40.0)
    assert drift._wf_ref(None, allow_cfg=True)[2] == 40.0
    rep = dict(at='2026-12-09 10:00', books=[dict(book='live', n=70, ref=0.0995, ref_src='cfg', verdict=drift.OK if hasattr(drift, 'OK') else drift.THIN,
                                                   windows=[dict(n=70, mean=0.05, z=-0.3)], cusum=None, cusum_h=None, rate=None, reasons=[])])
    txt = drift.report_text(rep)
    assert 'F0x' in txt and '+0.08R' in txt


def test_reference_zero_when_unset(monkeypatch):
    monkeypatch.setattr(config, 'DRIFT_REF_MEAN_R', None)
    assert drift._wf_ref(None) == (0.0, 'zero', None)
