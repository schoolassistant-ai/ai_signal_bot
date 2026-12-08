"""A43: the quiet weekly summary. Pure text, once per ISO week on Sunday, off by default, read-only. No network, no Telegram."""
import ast
import inspect
import json
import os
from datetime import datetime

import pytest

import config
import weekly_summary as WS

NOW = datetime(2026, 12, 13, 18, 5)          # a Sunday


def _facts(**k):
    d = dict(closed=[dict(R=1.5, usd=12.0, closed_at='2026-12-10T05:00:00', exit='tp'), dict(R=-1.0, usd=-8.0, closed_at='2026-12-12T09:00:00', exit='sl'),
                     dict(R=2.0, usd=20.0, closed_at='2026-12-01T09:00:00', exit='tp')],
             open_n=1, sl_missing=[], mode='AUTO', daily_blocked=False, rolling_R=0.12, rolling_window=100, rolling_threshold=-0.10)
    d.update(k)
    return d


RECON = {'at': '2026-12-13T00:30:00', 'ok': True, 'crit': 0, 'warn': 1, 'info': 2}
DRIFT = {'at': '2026-12-13T00:40:00', 'books': [{'book': 'live', 'verdict': 'OK'}], 'features': {'verdict': 'OK'}}
HC = [{'name': 'bot', 'status': 'up'}, {'name': 'futrec', 'status': 'up'}]
BRAIN = [{'id': 'Q-1', 'title': 'x', 'status': 'DONE', 'needs_ahmed': 'no'}, {'id': 'Q-2', 'title': 'Funding regime', 'status': 'queued', 'needs_ahmed': 'yes'}]


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    sent = []

    class _Q:
        def __enter__(self):
            sent.append('quiet')

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(WS.telegram, 'quiet', lambda: _Q())
    monkeypatch.setattr(WS.telegram, 'send_long', lambda t, **k: sent.append(t) or [1])
    return sent


def test_week_stats_only_counts_the_last_7_days():
    w = WS.week_stats(_facts()['closed'], NOW)
    assert w == dict(n=2, R=0.5, usd=4.0, wins=1, losses=1, best=1.5, worst=-1.0)
    assert WS.week_stats([], NOW)['usd'] is None and WS.week_stats(None, NOW)['n'] == 0


def test_text_exact_clean_week():
    t = WS.text(_facts(), RECON, DRIFT, HC, None, BRAIN, None, NOW)
    assert t == ('🗓 <b>ملخص الأسبوع</b> (آخر 7 أيام لحد 2026-12-13 18:05 UTC)\n\n'
                 '💰 الأسبوع: +0.50R | +4.00$ في 2 صفقة (1 كسبانة / 1 خسرانة)\n'
                 '   أحسن صفقة +1.50R، أسوأ صفقة -1.00R\n'
                 '📈 متوسط آخر 100 صفقة: +0.120R (حد الإيقاف -0.100R)\n'
                 '📂 مفتوح دلوقتي: 1 | الوضع: AUTO\n\n'
                 '🔎 المطابقة (آخر تشغيل 2026-12-13T00:30:00): crit 0، warn 1، info 2\n'
                 '📉 التراجع (آخر تشغيل 2026-12-13T00:40:00): live=OK؛ الخصائص: OK\n'
                 '🩺 healthchecks: 2/2 شغالين\n'
                 '🧠 العقل: 1 شغلانة مفتوحة، 1 مستنية قرارك\n\n'
                 '👉 <b>محتاج منك:</b>\n'
                 '• قرار للعقل: Q-2 Funding regime\n'
                 '(ملخص للقراءة بس - مفيش أي حاجة اتغيرت.)')


def test_text_lists_everything_that_needs_ahmed_and_survives_missing_parts():
    t = WS.text(_facts(mode='MANUAL', daily_blocked=True, sl_missing=['BTCUSDT'], rolling_R=-0.07), dict(RECON, crit=1, at='2026-12-10T00:30:00'),
                {'at': '2026-12-13T00:40:00', 'books': [{'book': 'live', 'verdict': 'ALERT'}], 'features': {}},
                [{'name': 'bot', 'status': 'down'}], None, [], None, NOW)
    for s in ('البوت مش على AUTO (MANUAL)', 'حد الخسارة اليومي واقف', 'من غير SL: BTCUSDT', 'قريب من حد الإيقاف', 'المطابقة لاقت crit',
              'المطابقة اليومية مش شغالة', 'فحص التراجع فيه ALERT', 'فيه check واقف'):
        assert s in t, s
    t = WS.text({}, None, None, None, 'no key', None, 'missing', NOW)
    assert 'مفيش تشغيل من آخر restart' in t and 'healthchecks: مش متاح (no key)' in t and 'العقل: مش متاح (missing)' in t
    assert '✅ مفيش حاجة محتاجاك' in t
    assert '&lt;b&gt;' in WS.text(_facts(mode='<b>'), None, None, None, 'x', [], None, NOW)


def test_once_per_iso_week_sunday_evening_only(monkeypatch, _env):
    hc = lambda: (HC, None)  # noqa: E731
    br = lambda: (BRAIN, None)  # noqa: E731
    monkeypatch.setattr(WS, 'run_once', lambda facts_fn, now, hc_fn=None, brain_fn=None, _r=WS.run_once: _r(facts_fn, now, hc, br))
    assert config.WEEKLY_SUMMARY is False
    assert WS.maybe_weekly(_facts, now=NOW, start_thread=False) is None and _env == []
    monkeypatch.setattr(config, 'WEEKLY_SUMMARY', True)
    assert WS.maybe_weekly(_facts, now=datetime(2026, 12, 12, 20), start_thread=False) is None          # Saturday
    assert WS.maybe_weekly(_facts, now=datetime(2026, 12, 13, 17, 59), start_thread=False) is None      # Sunday, too early
    assert WS.maybe_weekly(_facts, now=NOW, start_thread=False) is True
    assert _env[0] == 'quiet' and len(_env) == 2
    assert WS.maybe_weekly(_facts, now=datetime(2026, 12, 13, 22), start_thread=False) is None and len(_env) == 2
    assert json.load(open(os.path.join(config.DATA_DIR, 'weekly_summary.json'))) == {'week': '2026-W50'}


def test_an_unsent_summary_is_retried_and_a_facts_error_still_sends(monkeypatch, _env):
    monkeypatch.setattr(WS.telegram, 'send_long', lambda t, **k: None)
    assert WS.run_once(_facts, NOW, lambda: (None, 'x'), lambda: ([], None)) is False
    assert not os.path.exists(os.path.join(config.DATA_DIR, 'weekly_summary.json'))
    monkeypatch.setattr(WS.telegram, 'send_long', lambda t, **k: _env.append(t) or [1])
    assert WS.run_once(lambda: (_ for _ in ()).throw(RuntimeError()), NOW, lambda: (None, 'x'), lambda: ([], None)) is True


def test_module_is_read_only():
    tree = ast.parse(inspect.getsource(WS))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'execution', 'binance', 'binance_account', 'trades', 'registry', 'promotion', 'bot', 'journal'}, imported
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not idents & {'place_order', 'cancel', 'set_mode', 'force_manual', '_safe_save', 'request'}


def test_bot_facts_are_read_only_and_need_the_flag(monkeypatch):
    import bot
    st = {'open': [{'live_status': 'open', 'futures': 'ETHUSDT', 'live_sl_missing': True}],
          'closed': [{'live_status': 'closed', 'live_realized_R': 1.0, 'live_realized_pnl_usdt': 5.0, 'live_pnl_source': 'binance', 'live_closed_at': '2026-12-12T00:00:00'},
                     {'live_status': 'closed', 'live_realized_R': 0.5, 'live_realized_pnl_usdt': 9.0, 'live_pnl_source': 'estimate', 'live_closed_at': '2026-12-12T01:00:00'}],
          'mode': 'AUTO'}
    monkeypatch.setattr(bot, 'STATE', st)
    before = json.dumps(st, sort_keys=True)
    f = bot._weekly_summary_facts()
    assert f['open_n'] == 1 and f['sl_missing'] == ['ETHUSDT'] and f['closed'][0]['usd'] == 5.0 and f['closed'][1]['usd'] is None and f['mode'] == 'AUTO'
    assert f['lock_timeout'] is False
    assert json.dumps(st, sort_keys=True) == before
    assert 'if config.WEEKLY_SUMMARY:' in inspect.getsource(bot.run_cycle)


def test_missing_facts_are_never_an_all_clear(_env):
    t = WS.text({'facts_error': 'RuntimeError'}, RECON, DRIFT, HC, None, [], None, NOW)
    assert '• بيانات البوت مش متاحة (RuntimeError) - الأرقام تحت ناقصة، شوف /s' in t and '✅' not in t
    assert 'من غير القفل' in WS.text(_facts(lock_timeout=True), RECON, DRIFT, HC, None, [], None, NOW)
    WS.run_once(lambda: (_ for _ in ()).throw(RuntimeError()), NOW, lambda: (HC, None), lambda: ([], None))
    assert 'بيانات البوت مش متاحة (RuntimeError)' in _env[-1]


def test_failed_monitor_runs_and_reconciler_sl_none_need_ahmed():
    t = WS.text(_facts(), dict(RECON, ok=False, sl_none=['SOLUSDT']), dict(DRIFT, error='KeyError'), HC, None, [], None, NOW)
    for s in ('آخر تشغيل للمطابقة فشل', 'آخر تشغيل لفحص التراجع فشل', 'صفقة مفتوحة من غير SL: SOLUSDT'):
        assert s in t, s


def test_names_and_titles_are_escaped():
    t = WS.text(_facts(), RECON, DRIFT, [{'name': '<x>', 'status': 'down'}], None,
                [{'id': 'Q<1', 'title': '<i>t', 'status': 'queued', 'needs_ahmed': 'yes'}], None, NOW)
    assert '&lt;x&gt;' in t and 'Q&lt;1 &lt;i&gt;t' in t and '<x>' not in t


def test_a_text_error_sends_nothing_and_does_not_mark(monkeypatch, _env):
    monkeypatch.setattr(WS, 'text', lambda *a: (_ for _ in ()).throw(ValueError()))
    assert WS.run_once(_facts, NOW, lambda: (HC, None), lambda: ([], None)) is None and _env == []
    assert not os.path.exists(os.path.join(config.DATA_DIR, 'weekly_summary.json'))


def test_thread_path_and_second_thread_guard(monkeypatch, _env):
    monkeypatch.setattr(config, 'WEEKLY_SUMMARY', True)
    monkeypatch.setattr(WS, 'run_once', lambda facts_fn, now: None)
    th = WS.maybe_weekly(_facts, now=NOW)
    th.join(5)
    assert th.name == 'weekly-summary'
    WS._LOCK.acquire()
    try:
        assert WS.maybe_weekly(_facts, now=NOW) is None
    finally:
        WS._LOCK.release()
