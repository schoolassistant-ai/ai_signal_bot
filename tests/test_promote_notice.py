"""A40: the quiet "ready for /promote" notice. Pure readiness rule, once-per-episode announcing, once-a-day scheduling, off by default, never
switches anything. No network, no Telegram."""
import ast
import inspect
import json
import os
from datetime import datetime

import pytest

import config
import promote_notice as PN

ALL_KEYS = ('data', 'coverage', 'mean_r', 'drawdown', 'rate', 'health', 'wf', 'timing', 'feed', 'same_window', 'accounting', 'safety_stop', 'version')


def _ev(fail=()):
    return {'ok': not fail, 'checks': [{'n': i + 1, 'key': k, 'ok': k not in fail, 'text': ''} for i, k in enumerate(ALL_KEYS)]}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    sent = []

    class _Q:
        def __enter__(self):
            sent.append('quiet')

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(PN.telegram, 'quiet', lambda: _Q())
    monkeypatch.setattr(PN.telegram, 'send_long', lambda t, **k: sent.append(t) or [1])
    return sent


def test_ready_means_every_model_gate_and_ignores_the_momentary_ones():
    assert PN.is_ready(_ev())
    assert PN.is_ready(_ev(fail=('timing', 'safety_stop')))
    for k in PN.READY_GATES:
        assert not PN.is_ready(_ev(fail=(k,)))
    assert not PN.is_ready(None) and not PN.is_ready({'checks': []})
    assert not PN.is_ready({'checks': [{'key': 'data', 'ok': True}]})               # a missing gate is not a pass


def test_step_announces_once_per_ready_episode():
    a, keep = PN.step({'c1': _ev(), 'c2': _ev(fail=('wf',))}, [])
    assert a == ['c1'] and keep == ['c1']
    a, keep = PN.step({'c1': _ev(), 'c2': _ev(fail=('wf',))}, keep)
    assert a == [] and keep == ['c1']
    a, keep = PN.step({'c1': _ev(fail=('mean_r',))}, keep)                        # fell back below a gate
    assert a == [] and keep == []
    a, keep = PN.step({'c1': _ev()}, keep)                                         # ready again -> announced again
    assert a == ['c1']


def test_text_exact():
    assert PN.text('spot-2026-12', True) == ('🔔 المرشّح spot-2026-12 عدّى كل شروط الموديل للترقية (البيانات، النتائج، الـ drawdown، معدل الإشارات، '
                                             'الاختبار walk-forward). شوف الجدول: /promote spot-2026-12 - مفيش أي حاجة اتغيرت لوحدها والقرار ليك.')
    assert PN.text('a<b', False).endswith(' (الترقية نفسها مقفولة MODEL_PROMOTION=off - لازم تتفتح الأول لو قررت تبدّل.)')
    assert 'a&lt;b' in PN.text('a<b', False)


def test_run_once_sends_quietly_and_marks_the_day(_env):
    evs = {'c1': _ev(), 'c2': _ev(fail=('data',))}
    assert PN.run_once(lambda: list(evs), evs.get, '2026-12-20') == ['c1']
    assert _env[0] == 'quiet' and '/promote c1' in _env[1] and len(_env) == 2
    st = json.load(open(os.path.join(config.DATA_DIR, 'promote_ready.json')))
    assert st == {'day': '2026-12-20', 'notified': ['c1']}
    assert PN.run_once(lambda: list(evs), evs.get, '2026-12-20') is None            # same day: nothing
    assert PN.run_once(lambda: list(evs), evs.get, '2026-12-21') == [] and len(_env) == 2


def test_an_unsent_notice_is_retried_and_a_failing_eval_is_skipped(monkeypatch, _env):
    monkeypatch.setattr(PN.telegram, 'send_long', lambda t, **k: None)
    evs = {'c1': _ev()}

    def bad(rid):
        if rid == 'c2':
            raise RuntimeError('x')
        return evs[rid]
    assert PN.run_once(lambda: ['c1', 'c2'], bad, '2026-12-20') == []
    assert json.load(open(os.path.join(config.DATA_DIR, 'promote_ready.json')))['notified'] == []
    monkeypatch.setattr(PN.telegram, 'send_long', lambda t, **k: [1])
    assert PN.run_once(lambda: ['c1'], evs.get, '2026-12-21') == ['c1']


def test_maybe_daily_is_off_by_default_and_waits_for_its_hour(monkeypatch, _env):
    evs = {'c1': _ev()}
    assert config.PROMOTE_READY_NOTICE is False
    assert PN.maybe_daily(lambda: ['c1'], evs.get, now=datetime(2026, 12, 20, 5), start_thread=False) is None and _env == []
    monkeypatch.setattr(config, 'PROMOTE_READY_NOTICE', True)
    assert PN.maybe_daily(lambda: ['c1'], evs.get, now=datetime(2026, 12, 20, 0, 50), start_thread=False) is None
    assert PN.maybe_daily(lambda: ['c1'], evs.get, now=datetime(2026, 12, 20, 1, 5), start_thread=False) == ['c1']
    assert PN.maybe_daily(lambda: (_ for _ in ()).throw(RuntimeError()), evs.get, now=datetime(2026, 12, 21, 1, 5), start_thread=False) is None


def test_module_never_switches_anything():
    tree = ast.parse(inspect.getsource(PN))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'promotion', 'execution', 'binance', 'binance_account', 'trades', 'registry', 'shadow', 'bot'}, imported
    idents = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not idents & {'request', 'apply_pending', 'register', 'set_mode', 'force_manual'}


def test_bot_light_eval_reads_no_live_facts(monkeypatch):
    import bot
    import promotion

    class _Reg:
        def champion(self):
            return {'id': 'champ', 'status': 'champion'}

        def get(self, rid):
            return {'id': rid, 'status': 'challenger'} if rid == 'c1' else None

        def challengers(self):
            return [{'id': 'c1'}]
    monkeypatch.setattr(bot, '_promo_registry', lambda: _Reg())
    monkeypatch.setattr(bot, '_promotion_facts', lambda: (_ for _ in ()).throw(AssertionError('no live facts / balance call')))
    monkeypatch.setattr(bot.execution, 'live_risk_check', lambda *a, **k: (_ for _ in ()).throw(AssertionError('no balance call')))
    monkeypatch.setattr(promotion, 'compare', lambda a, b, c: {'cmp': 1})
    seen = {}
    monkeypatch.setattr(promotion, 'evaluate', lambda cmp, ce, he, facts: seen.setdefault('facts', facts) and _ev())
    assert PN.is_ready(bot._promotion_eval_light('c1'))
    assert seen['facts']['in_flight'] == 0 and seen['facts']['live_version'] == bot.MODEL.model_version
    assert bot._promotion_eval_light('nope') is None and bot._promo_challenger_ids() == ['c1']


def test_a_failed_read_keeps_an_announced_challenger(_env):
    evs = {'c1': _ev()}
    PN.run_once(lambda: ['c1'], evs.get, '2026-12-20')

    def boom(rid):
        raise OSError('registry busy')
    assert PN.run_once(lambda: ['c1'], boom, '2026-12-21') == []
    assert json.load(open(os.path.join(config.DATA_DIR, 'promote_ready.json')))['notified'] == ['c1']
    assert PN.run_once(lambda: ['c1'], evs.get, '2026-12-22') == []            # no second notice


def test_the_notice_is_recorded_right_after_the_send(monkeypatch, _env):
    seen = []

    def send(t, **k):
        seen.append(t)
        return [1]
    monkeypatch.setattr(PN.telegram, 'send_long', send)
    real_save = PN._save
    saves = []
    monkeypatch.setattr(PN, '_save', lambda d: (saves.append(dict(d)), real_save(d)))
    PN.run_once(lambda: ['c1'], {'c1': _ev()}.get, '2026-12-20')
    assert saves[0] == {'day': None, 'notified': ['c1']} and saves[-1] == {'day': '2026-12-20', 'notified': ['c1']}


def test_bot_hook_needs_both_flags(monkeypatch):
    import bot
    import promote_notice
    calls = []
    monkeypatch.setattr(promote_notice, 'maybe_daily', lambda *a, **k: calls.append(1))
    src = inspect.getsource(bot.run_cycle)
    assert 'config.PROMOTE_READY_NOTICE and config.SHADOW_ENABLED' in src
    for notice, shadow_on in ((False, False), (True, False), (False, True)):
        monkeypatch.setattr(config, 'PROMOTE_READY_NOTICE', notice)
        monkeypatch.setattr(config, 'SHADOW_ENABLED', shadow_on)
        if config.PROMOTE_READY_NOTICE and config.SHADOW_ENABLED:
            promote_notice.maybe_daily(None, None)
    assert calls == []
