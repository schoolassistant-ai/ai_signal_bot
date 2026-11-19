"""T1.4a: promotion flow (promotion.py + bot.py /promote, /rollback_model, _sync_model). Every minimum refused below its threshold (incl. same window, same accounting,
safety stops), the two-tap confirm, rollback, open trades untouched across a switch, a restart at each point of a switch, a corrupt artifact refused, flag off. No network:
fake models, fake shadow books, a tmp registry and DATA_DIR."""
import copy
import json
import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import bot
import config
import promotion as P
import registry as R
import telegram
import trades

T0 = pd.Timestamp('2026-11-20 00:00')
GOOD_WF = dict(embargo_hours=48, purged=True, verdict='pass', diff_R=0.03, diff_se=0.012, half_years_pass=4, half_years_total=5, dd_not_worse=True)
NOW_OK = datetime(2026, 12, 10, 12, 30)
LIVE_V = '2026-10-30-xs1'


def trade(i, r):
    et = T0 + pd.Timedelta(hours=3 * i)
    return dict(symbol='AAAUSDT', entry_time=et.isoformat(), last_checked=(et + pd.Timedelta(hours=2)).isoformat(), entry=100.0, sl=98.0,
                realized_R=r, net_R=r - config.SHADOW_COST_FRAC / 0.02)


def book(r_fn, n=80, days=16, gaps=(), fails=0, rate=0.05, drift=False):
    return dict(open=[], closed=[trade(i, r_fn(i)) for i in range(n)], first_t=T0.isoformat(), last_t=(T0 + pd.Timedelta(days=days)).isoformat(), fails=fails,
                gaps=list(gaps), rate=dict(last_rate=rate, drift=drift))


CHAMP_R = lambda i: 0.8 if i % 4 == 0 else -0.2        # noqa: E731  (mean net +0.010)
CHALL_R = lambda i: 1.0 if i % 3 == 0 else -0.3        # noqa: E731  (mean net +0.099)


class FM:
    """Fake loaded model: reads its own directory like the real one (a corrupt artifact raises)."""

    def __init__(self, d):
        self.dir = d
        with open(os.path.join(d, 'model_L.txt'), encoding='utf-8') as f:
            if f.read() != 'L':
                raise ValueError('corrupt model file')
        self.meta = json.load(open(os.path.join(d, 'meta.json'), encoding='utf-8'))
        self.features, self.thrL, self.thrS = list(self.meta['features']), self.meta['thr_L'], self.meta['thr_S']
        self.model_version = f"{self.meta['trained_at'][:10]}-{self.meta.get('feature_set', 'base')}"
        self.nan = bool(self.meta.get('nan'))

    def predict(self, X):
        n = len(X)
        return (np.full(n, np.nan) if self.nan else np.zeros(n)), np.zeros(n)


def write_art(d, trained_at, **extra):
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, 'model_L.txt'), 'w').write('L')
    open(os.path.join(d, 'model_S.txt'), 'w').write('S')
    json.dump(dict(features=['f1', 'f2'], thr_L=0.3, thr_S=0.3, trained_at=trained_at, feature_set='xs1', **extra), open(os.path.join(d, 'meta.json'), 'w'))
    return str(d)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'MODEL_PROMOTION', True)
    reg = R.Registry(str(tmp_path / 'registry'))
    champ = reg.ensure_champion({'trained_at': '2026-10-30', 'feature_set': 'xs1'}, kind='spot')
    rid = reg.register(dict(id='spot-2026-11-20-xs1', type='entry', kind='spot', feature_set='xs1', trained_at='2026-11-20', wf=dict(GOOD_WF), source='manual', notes=''),
                       artifacts=write_art(tmp_path / 'art', '2026-11-20'))
    live_dir = write_art(tmp_path / 'live', '2026-10-30')
    sent, edits, answers = [], [], []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append((text, k.get('reply_markup'))) or 1)
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append((text, None)) or 1)
    monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None, **k: edits.append((text, reply_markup)))
    monkeypatch.setattr(telegram, 'answer_callback', lambda cq, text='', show_alert=False, **k: answers.append((text, show_alert)))
    cur = FM(live_dir)
    monkeypatch.setattr(bot, 'MODEL', cur)
    monkeypatch.setattr(bot, '_ACTIVE_MODEL_ID', None)
    monkeypatch.setattr(bot, '_DEFAULT_FEATURES', ['f1', 'f2'])
    monkeypatch.setattr(bot, '_MODEL_LOADER', FM)
    monkeypatch.setattr(bot, '_promo_registry', lambda: reg)
    monkeypatch.setattr(bot, '_PROMO_ALERTED', set())
    monkeypatch.setattr(bot, '_PROMOTE_PENDING', {})
    real_facts = bot._promotion_facts
    facts = dict(now=NOW_OK, in_flight=0, paused=False, stop_active=False, stop_reason=None, live_version=LIVE_V)
    monkeypatch.setattr(bot, '_promotion_facts', lambda: dict(facts))
    e = type('E', (), {})()
    e.real_facts = real_facts
    e.reg, e.champ, e.rid, e.sent, e.edits, e.answers, e.facts, e.tmp, e.cur = reg, champ, rid, sent, edits, answers, facts, tmp_path, cur
    e.write = lambda bk, st: (os.makedirs(tmp_path / 'shadow' / bk, exist_ok=True), json.dump(st, open(tmp_path / 'shadow' / bk / 'state.json', 'w')))
    e.good = lambda **kw: (e.write('champion', book(CHAMP_R)), e.write(rid, book(CHALL_R, **kw)))
    e.good()
    return e


def evaluate(e, champ_since=None):
    import shadow_report as SR
    root = os.path.join(config.DATA_DIR, 'shadow')
    cmp = P.compare(SR._load(root, 'champion'), SR._load(root, e.rid), champ_since)
    return cmp, P.evaluate(cmp, e.reg.champion(), e.reg.get(e.rid), dict(e.facts)), e.reg.champion(), e.reg.get(e.rid)


# ---------------------------------------------------------------- the minimums
def test_all_minimums_met_and_the_exact_check_lines(env):
    cmp, ev, ce, he = evaluate(env)
    assert ev['ok'] and ev['unmet'] == []
    ch = np.array([CHALL_R(i) for i in range(80)]) - 0.04
    cm = np.array([CHAMP_R(i) for i in range(80)]) - 0.04

    def dd(a):
        c = np.r_[0.0, np.cumsum(a)]
        return float((np.maximum.accumulate(c) - c).max())
    assert P.checks_text(ev).split('\n') == [
        '✅ 1. بيانات كافية: 16.0 يوم و80 صفقة (الحد الأدنى 14 يوم و60 صفقة)',
        '✅ 2. تغطية الساعات: ساعات متقيّمة 385 من 385 للأساسي (الحد 90%)',
        f'✅ 3. متوسط R: {ch.mean():+.3f}R مقابل {cm.mean():+.3f}R للأساسي (الحد: مش أقل بأكتر من 0.05R ولازم فوق صفر)',
        f'✅ 4. أقصى سحب: {dd(ch):.1f}R مقابل {dd(cm):.1f}R للأساسي (الحد: مش أسوأ بأكتر من 5.0 R (= {5.0 * config.RISK_PCT:g}% equity at RISK_PCT {config.RISK_PCT:g}%))',
        '✅ 5. معدل الإشارات: متوسط 7 أيام 5.0% (النطاق 2.5-17%) | ساعات اندفاع (>50% من العملات) ؟%',
        '✅ 6. سلامة المرشّح: الحالة challenger | إخفاقات 0 | فجوات not_ready آخر 7 أيام: 0',
        '✅ 7. دليل walk-forward: فرق +0.030R (t=2.5) | نصف سنوي 4/5 | سحب مش أسوأ: نعم | الحكم: pass',
        '✅ 8. التوقيت: دخول جاري: 0 | الدقيقة 30 (مرفوض في أول وآخر 10 دقايق من الساعة)',
        '✅ 9. نوع الفيد: فيد المرشّح spot والأساسي spot (لازم الاتنين spot لحد T1.4b)',
        '✅ 10. نفس الفترة: نفس التواريخ للدفترين',
        '✅ 11. نفس المحاسبة: نفس دالة التكلفة على كل صفقة في الدفترين',
        '✅ 12. حدود الأمان: مفيش حد أمان شغّال',
        '✅ 13. إصدار مختلف: إصدار المرشّح 2026-11-20-xs1 والحالي 2026-10-30-xs1 (لازم يختلفوا)']


def _mut_book(env, which, fn):
    st = book(CHALL_R) if which == 'chall' else book(CHAMP_R)
    fn(st)
    env.write(env.rid if which == 'chall' else 'champion', st)


def _refused(env, n):
    cmp, ev, *_ = evaluate(env)
    assert not ev['ok'] and n in ev['unmet'], (n, ev['unmet'])
    return ev


def test_minimum_1_too_little_data(env):
    env.write(env.rid, book(CHALL_R, days=5))
    env.write('champion', book(CHAMP_R, days=5))
    _refused(env, 1)
    env.write(env.rid, book(CHALL_R, n=40))
    env.write('champion', book(CHAMP_R))
    ev = _refused(env, 1)
    assert [c for c in ev['checks'] if c['n'] == 1][0]['text'] == '16.0 يوم و40 صفقة (الحد الأدنى 14 يوم و60 صفقة)'


def test_minimum_2_coverage_gaps(env):
    gaps = [dict(t=(T0 + pd.Timedelta(hours=h)).isoformat(), reason='stale') for h in range(60)]
    env.write(env.rid, book(CHALL_R, gaps=gaps))
    ev = _refused(env, 2)
    assert [c for c in ev['checks'] if c['n'] == 2][0]['text'] == 'ساعات متقيّمة 325 من 385 للأساسي (الحد 90%)'


def test_minimum_3_mean_r_not_inferior_and_positive(env):
    env.write(env.rid, book(lambda i: 0.8 if i % 4 == 0 else -0.25))          # mean -0.0125 net -0.0525 < champion 0.010 - 0.05
    _refused(env, 3)
    env.write('champion', book(lambda i: -0.5))                               # the champion is worse, the challenger still must be > 0
    env.write(env.rid, book(lambda i: 0.04))                                  # net 0.0 -> not above zero
    _refused(env, 3)


def test_minimum_4_drawdown_not_worse_than_5r(env):
    env.write(env.rid, book(lambda i: -1.0 if i < 30 else 2.0))
    _refused(env, 4)


@pytest.mark.parametrize('rate,drift', [(0.001, False), (0.2, False), (0.18, True), (None, False)])
def test_minimum_5_signal_rate_band_and_drift(env, rate, drift):
    st = book(CHALL_R, rate=rate, drift=drift)
    if rate is None:
        st['rate'] = {}
    env.write(env.rid, st)
    _refused(env, 5)


def test_minimum_6_challenger_health(env):
    env.write(env.rid, book(CHALL_R, fails=2))
    _refused(env, 6)
    env.write(env.rid, book(CHALL_R, gaps=[dict(t=(T0 + pd.Timedelta(days=15)).isoformat(), reason='not_ready')]))
    _refused(env, 6)
    env.write(env.rid, book(CHALL_R))
    env.reg.set_status(env.rid, 'suspended', by='human')
    _refused(env, 6)


@pytest.mark.parametrize('wf', [None, {}, dict(GOOD_WF, verdict='fail'), dict(GOOD_WF, diff_R=0.019), dict(GOOD_WF, diff_se=0.02), dict(GOOD_WF, half_years_pass=3),
                                dict(GOOD_WF, half_years_total=4, half_years_pass=4), dict(GOOD_WF, dd_not_worse=False), {k: v for k, v in GOOD_WF.items() if k != 'diff_se'}])
def test_minimum_7_walk_forward_evidence(env, wf):
    e = env.reg._find(env.rid)
    e['wf'] = wf
    _refused(env, 7)


def test_minimum_8_timing_and_entries_in_flight(env):
    env.facts['in_flight'] = 1
    _refused(env, 8)
    env.facts['in_flight'] = 0
    for minute in (0, 5, 9, 50, 59):
        env.facts['now'] = datetime(2026, 12, 10, 12, minute)
        _refused(env, 8)
    env.facts['now'] = datetime(2026, 12, 10, 12, 10)
    assert evaluate(env)[1]['ok']
    env.facts['now'] = datetime(2026, 12, 10, 12, 49)
    assert evaluate(env)[1]['ok']


def test_minimum_9_feed_must_be_spot(env):
    env.reg._find(env.rid)['feed'] = 'futures'
    _refused(env, 9)


def test_minimum_10_same_window_not_each_ones_full_history(env):
    older = book(CHAMP_R)
    older['first_t'] = (T0 - pd.Timedelta(days=60)).isoformat()
    older['closed'] = [dict(trade(i, -5.0), entry_time=(T0 - pd.Timedelta(days=50, hours=i)).isoformat()) for i in range(40)] + older['closed']
    env.write('champion', older)
    cmp, ev, *_ = evaluate(env)
    assert cmp['champ']['n'] == 80 and cmp['window'][0] == T0                      # the champion's old history is outside the common dates
    assert ev['ok']
    env.write('champion', dict(book(CHAMP_R), last_t=(T0 - pd.Timedelta(days=1)).isoformat()))          # no overlap at all
    cmp, ev, *_ = evaluate(env)
    assert cmp['window'] is None and 10 in ev['unmet']
    env.write('champion', book(CHAMP_R, n=0))                                      # no champion trade in the window
    _refused(env, 10)


def test_champion_book_before_the_last_switch_is_excluded(env):
    cmp, ev, *_ = evaluate(env, champ_since=T0 + pd.Timedelta(days=5))
    assert cmp['window'][0] == T0 + pd.Timedelta(days=5) and cmp['champ']['n'] < 80 and cmp['chall']['n'] < 80


def test_minimum_11_same_accounting_tampered_trade(env):
    st = book(CHALL_R)
    st['closed'][3]['net_R'] += 0.5                                                # a book written under a different cost model
    env.write(env.rid, st)
    _refused(env, 11)
    env.write(env.rid, book(CHALL_R))
    st = book(CHAMP_R)
    st['closed'][0]['net_R'] -= 0.1
    env.write('champion', st)
    _refused(env, 11)


@pytest.mark.parametrize('field,val,txt', [('paused', True, 'البوت متوقف مؤقتاً (/pause أو حارس الأداء)'), ('stop_active', None, 'تعذّر التحقق من حدود الأمان'),
                                           ('stop_active', True, 'حد أمان شغّال: حد الخسارة اليومي')])
def test_minimum_12_no_safety_stop_active(env, field, val, txt):
    env.facts[field] = val
    env.facts['stop_reason'] = 'حد الخسارة اليومي'
    ev = _refused(env, 12)
    assert [c for c in ev['checks'] if c['n'] == 12][0]['text'] == txt


def test_minimum_13_same_version_as_the_live_model(env):
    env.facts['live_version'] = '2026-11-20-xs1'
    _refused(env, 13)


def test_the_table_text_header_verdicts_and_flag_off_note(env):
    cmp, ev, ce, he = evaluate(env)
    t = P.table_text(cmp, ev, ce, he, True)
    assert t.startswith('🔁 <b>مقارنة للترقية</b>\nR صافي = R المحقق − تكلفة الظل الثابتة (0.08% من السعر ذهاب وعودة)، نفس الدالة للدفترين؛ مش عمولات دفتر اليوميات الفعلية.\n')
    assert t.endswith('✅ كل الحدود الدنيا متحققة')
    assert P.table_text(cmp, ev, ce, he, False).endswith('✅ كل الحدود الدنيا متحققة\n⚙️ الترقية مقفولة (MODEL_PROMOTION=off) - ده عرض بس.')
    env.facts['in_flight'] = 2
    env.facts['paused'] = True
    cmp, ev, ce, he = evaluate(env)
    assert P.table_text(cmp, ev, ce, he, True).endswith('⛔ مرفوض: 2 شرط مش متحقق (8, 12)')


# ---------------------------------------------------------------- the switch, rollback, restarts
def cur_info(env):
    return dict(dir=env.cur.dir, version=env.cur.model_version)


def apply(env, now=None, loader=FM, known=('f1', 'f2')):
    return P.apply_pending(env.reg, loader, cur_info(env), set(known), now or datetime.utcnow(), None)


def test_promote_applies_swaps_roles_keeps_the_old_model_and_commits_the_pointer(env):
    P.request('promote', env.rid, by='owner', from_id=env.champ)
    assert P.load_pointer()[0]['pending']['to'] == env.rid
    res = apply(env)
    assert res['status'] == 'applied' and res['model'].dir == env.reg.model_dir(env.rid)
    assert env.reg.champion()['id'] == env.rid
    assert env.reg.get(env.champ)['status'] == 'challenger'                             # D4: the old champion stays in shadow
    assert os.path.isfile(os.path.join(env.reg.model_dir(env.champ), 'model_L.txt'))     # ... and is loadable again (its artifacts were archived)
    ptr = P.load_pointer()[0]
    assert ptr['active'] == env.rid and ptr['previous'] == env.champ and ptr['pending'] is None and not ptr['switches'][-1]['announced']
    assert len(env.reg.challengers()) == 1                                              # the slot count never changed


def test_rollback_restores_the_previous_model_even_with_the_flag_off(env, monkeypatch):
    P.request('promote', env.rid, from_id=env.champ)
    first = apply(env)
    env.cur = first['model']
    monkeypatch.setattr(config, 'MODEL_PROMOTION', False)
    bot._cmd_rollback_model({'text': '/rollback_model'})                                # works whenever a switch happened
    assert env.sent[-1][0] == f'↩️ اتسجّل طلب الرجوع للموديل السابق: {env.champ}. هيتطبق من بداية دورة الساعة الجاية.'
    res = apply(env)
    assert res['status'] == 'applied' and res['model'].dir == env.reg.model_dir(env.champ) and res['model'].meta['trained_at'] == '2026-10-30'
    assert env.reg.champion()['id'] == env.champ and env.reg.get(env.rid)['status'] == 'challenger'
    ptr = P.load_pointer()[0]
    assert ptr['active'] == env.champ and ptr['previous'] == env.rid


def test_rollback_without_a_previous_model_and_a_second_pending_are_refused(env):
    bot._cmd_rollback_model({'text': '/rollback_model'})
    assert env.sent[-1][0] == 'مفيش موديل سابق للرجوع له (مفيش ترقية حصلت).'
    P.request('promote', env.rid, from_id=env.champ)
    with pytest.raises(P.PromotionError, match='pending'):
        P.request('promote', env.rid)


def test_a_corrupt_artifact_refuses_the_switch_and_changes_nothing(env):
    open(os.path.join(env.reg.model_dir(env.rid), 'model_L.txt'), 'w').write('garbage')
    P.request('promote', env.rid, from_id=env.champ)
    res = apply(env)
    assert res['status'] == 'refused' and res['record']['reason'] == 'load_failed:ValueError'
    assert env.reg.champion()['id'] == env.champ and env.reg.get(env.rid)['status'] == 'challenger'
    ptr = P.load_pointer()[0]
    assert ptr['active'] is None and ptr['pending'] is None and not os.path.exists(env.reg.model_dir(env.champ))


@pytest.mark.parametrize('meta_extra,reason', [({'nan': True}, 'bad_prediction'), ({'features': ['f1', 'zzz']}, 'unknown_features'), ({'thr_L': float('nan')}, 'bad_threshold')])
def test_a_model_that_cannot_predict_is_refused(env, meta_extra, reason):
    d = env.reg.model_dir(env.rid)
    meta = json.load(open(os.path.join(d, 'meta.json')))
    meta.update(meta_extra)
    json.dump(meta, open(os.path.join(d, 'meta.json'), 'w'))
    P.request('promote', env.rid, from_id=env.champ)
    res = apply(env)
    assert res['status'] == 'refused' and res['record']['reason'] == reason and env.reg.champion()['id'] == env.champ


def test_a_stale_request_is_discarded_not_applied(env):
    P.request('promote', env.rid, now=datetime(2026, 12, 10, 12, 30), from_id=env.champ)
    res = apply(env, now=datetime(2026, 12, 10, 15, 0))
    assert res['status'] == 'expired' and env.reg.champion()['id'] == env.champ and P.load_pointer()[0]['pending'] is None


def test_restart_after_the_registry_swap_but_before_the_pointer_commit_completes_the_switch(env):
    P.request('promote', env.rid, from_id=env.champ)
    env.reg.archive_artifacts(env.champ, env.cur.dir)
    env.reg.swap_champion(env.rid)                                                      # the crash happened right here: roles flipped, pointer not written
    assert P.load_pointer()[0]['active'] is None
    res = apply(env)
    assert res['status'] == 'applied'
    ptr = P.load_pointer()[0]
    assert ptr['active'] == env.rid and ptr['previous'] == env.champ and env.reg.champion()['id'] == env.rid          # nothing flipped twice


def test_restart_before_anything_was_written_leaves_the_old_model(env):
    assert apply(env)['status'] == 'none' and P.load_pointer()[0]['active'] is None and env.reg.champion()['id'] == env.champ


def test_pointer_write_is_atomic_and_a_corrupt_file_falls_back_to_bak(env):
    P.request('promote', env.rid, from_id=env.champ)
    apply(env)
    P.request('rollback', env.champ)
    path = P.pointer_path()
    assert os.path.exists(path + '.bak') and not os.path.exists(path + '.tmp')
    open(path, 'w').write('{not json')
    ptr, warn = P.load_pointer()
    assert warn == 'bak' and ptr['active'] == env.rid
    open(path + '.bak', 'w').write('{also not json')
    ptr, warn = P.load_pointer()
    assert warn == 'corrupt' and ptr['active'] is None                                  # the default model trades; the bot alerts


def test_announce_once_survives_a_restart_between_commit_and_announcement(env):
    P.request('promote', env.rid, from_id=env.champ)
    apply(env)
    rec = P.unannounced()[0]
    assert P.mark_announced(rec) is True and P.mark_announced(rec) is False and P.unannounced() == []


def test_switch_texts_are_exact(env):
    P.request('promote', env.rid, from_id=env.champ)
    rec = apply(env)['record']
    assert P.switch_text(rec) == ('🔁 <b>تبديل الموديل (دخول الصفقات)</b>: تمت الترقية\n'
                                  f'من: {env.champ} (2026-10-30-xs1)\nإلى: {env.rid} (2026-11-20-xs1)\n'
                                  'بيشتغل من دورة الساعة دي. الصفقات المفتوحة ما اتلمستش (خطتها وSL/TP بتاعتها زي ما هي). حدود الأمان مكملة. '
                                  'حارس الأداء بيعدّ من الصفر للإصدار الجديد. الرجوع: /rollback_model إعادة التدريب التلقائي واقفة طول ما موديل متبدّل شغال.')
    assert P.switch_text(dict(op='rollback', result='expired')) == '⌛ طلب الرجوع للموديل السابق انتهت مهلته قبل ما يتطبّق وتم تجاهله - مفيش حاجة اتغيرت.'
    assert P.switch_text(dict(op='promote', result='refused', reason='load_failed:ValueError')) == \
        '⛔ طلب الترقية اتمنع وقت التطبيق (load_failed:ValueError) - الموديل الحالي مكمل ومفيش حاجة اتغيرت.'


def test_apply_refuses_a_promote_when_the_flag_was_turned_off_after_the_request(env, monkeypatch):
    P.request('promote', env.rid, from_id=env.champ)
    monkeypatch.setattr(config, 'MODEL_PROMOTION', False)
    res = apply(env)
    assert res['status'] == 'refused' and res['record']['reason'] == 'flag_off' and env.reg.champion()['id'] == env.champ and P.load_pointer()[0]['active'] is None


def test_a_rollback_target_that_was_suspended_or_retired_is_still_accepted(env):
    P.request('promote', env.rid, from_id=env.champ)
    env.cur = apply(env)['model']
    env.reg.set_status(env.champ, 'suspended', by='runner')
    P.request('rollback', env.champ)
    res = apply(env)
    assert res['status'] == 'applied' and env.reg.champion()['id'] == env.champ
    env.cur = res['model']
    P.request('promote', env.rid, from_id=env.champ)                      # a promote of a suspended challenger stays refused
    env.reg.set_status(env.rid, 'suspended', by='runner')
    assert apply(env)['record']['reason'] == 'status_suspended'


def test_a_half_copied_archive_is_never_treated_as_complete_and_a_foreign_live_model_is_refused(env):
    d = env.reg.model_dir(env.champ)
    os.makedirs(d)
    open(os.path.join(d, 'model_L.txt'), 'w').write('L')
    open(os.path.join(d, 'meta.json'), 'w').write('{}')                 # model_S.txt missing: looks half done
    env.reg.archive_artifacts(env.champ, env.cur.dir)
    assert os.path.isfile(os.path.join(d, 'model_S.txt')) and not os.path.exists(d + '.tmp')
    import shutil
    shutil.rmtree(d)
    other = write_art(env.tmp / 'other', '2026-09-01')                  # the model in memory is NOT the registered champion (e.g. a retrain was loaded)
    P.request('promote', env.rid, from_id=env.champ)
    res = P.apply_pending(env.reg, FM, dict(dir=other, version='2026-09-01-xs1'), {'f1', 'f2'}, datetime.utcnow(), None)
    assert res['status'] == 'refused' and res['record']['reason'] == 'champion_mismatch' and env.reg.champion()['id'] == env.champ and not os.path.exists(d)


def test_an_interrupted_switch_is_completed_even_after_the_request_went_stale(env):
    P.request('promote', env.rid, now=datetime(2026, 12, 10, 1, 0), from_id=env.champ)
    env.reg.archive_artifacts(env.champ, env.cur.dir)
    env.reg.swap_champion(env.rid)                                       # crash after the registry swap, restart 5 hours later
    res = apply(env, now=datetime(2026, 12, 10, 6, 0))
    assert res['status'] == 'applied' and P.load_pointer()[0]['active'] == env.rid and P.load_pointer()[0]['previous'] == env.champ


def test_the_rollback_announcement_does_not_claim_a_zero_start(env):
    P.request('promote', env.rid, from_id=env.champ)
    env.cur = apply(env)['model']
    P.request('rollback', env.champ)
    t = P.switch_text(apply(env)['record'])
    assert 'من الصفر' not in t and 'من تاريخها' in t


# ---------------------------------------------------------------- bot level: sync, open trades, restart, commands
def _open_state():
    s = trades.new_signal('AAAUSDT', 'AAA', 0.01, 'LONG', datetime(2026, 12, 10, 5, 0), 100.0, 1.0, 0.5, 'AAAUSDT')
    s.update(live_status='open', live_client_id=f"{s['id']}-E", live_sl_algo_id=77, live_tp_ids=[5, 6], exec_status='entering', exec_client_id=f"{s['id']}-E")
    return {'open': [s], 'closed': [], 'mode': 'AUTO', 'paused': False}


def test_open_trades_are_byte_identical_across_a_switch_and_no_order_call_is_made(env, monkeypatch):
    import binance_live_execution as live_be
    import execution
    st = _open_state()
    monkeypatch.setattr(bot, 'STATE', st)
    for mod in (live_be, execution.be):
        for fn in ('new_order', 'new_algo_order', 'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders', 'close_position_market'):
            if hasattr(mod, fn):
                monkeypatch.setattr(mod, fn, lambda *a, **k: (_ for _ in ()).throw(AssertionError('order call during a model switch')))
    before = json.dumps(st, sort_keys=True, default=str)
    P.request('promote', env.rid, from_id=env.champ)
    bot._sync_model()
    assert bot._ACTIVE_MODEL_ID == env.rid and bot.MODEL.dir == env.reg.model_dir(env.rid)
    assert json.dumps(st, sort_keys=True, default=str) == before
    bot._cmd_rollback_model({'text': '/rollback_model'})
    bot._sync_model()
    assert bot.MODEL.meta['trained_at'] == '2026-10-30' and json.dumps(st, sort_keys=True, default=str) == before


def test_sync_applies_and_announces_exactly_once_across_cycles_and_a_restart(env):
    P.request('promote', env.rid, from_id=env.champ)
    bot._sync_model()
    bot._sync_model()
    msgs = [t for t, _ in env.sent if t.startswith('🔁 <b>تبديل الموديل')]
    assert len(msgs) == 1
    # a RESTART: a fresh process has the default model in memory and no active id; the pointer says the promoted one
    bot.MODEL, bot._ACTIVE_MODEL_ID = FM(env.cur.dir), None
    bot._sync_model()
    assert bot._ACTIVE_MODEL_ID == env.rid and bot.MODEL.dir == env.reg.model_dir(env.rid)
    assert len([t for t, _ in env.sent if t.startswith('🔁 <b>تبديل الموديل')]) == 1


def test_a_pending_request_that_survived_a_restart_is_applied_at_startup(env):
    P.request('promote', env.rid, from_id=env.champ)                                    # written, then the process died before the next cycle
    bot._sync_model()                                                                    # main() calls this before the first cycle
    assert bot._ACTIVE_MODEL_ID == env.rid and env.reg.champion()['id'] == env.rid


def test_an_active_model_that_fails_to_load_at_startup_keeps_trading_the_default_and_alerts_once(env, monkeypatch):
    P.request('promote', env.rid, from_id=env.champ)
    bot._sync_model()
    bot.MODEL, bot._ACTIVE_MODEL_ID = FM(env.cur.dir), None
    open(os.path.join(env.reg.model_dir(env.rid), 'model_L.txt'), 'w').write('garbage')
    env.sent.clear()
    bot._sync_model()
    bot._sync_model()
    assert bot._ACTIVE_MODEL_ID is None and bot.MODEL.meta['trained_at'] == '2026-10-30'
    alerts = [t for t, _ in env.sent if t.startswith('⚠️ الموديل النشط')]
    assert alerts == [f'⚠️ الموديل النشط {env.rid} فشل تحميله - البوت بيتداول بالموديل الافتراضي لحد ما تتصلّح (/rollback_model).']


def test_the_shadow_hook_stops_passing_champion_meta_once_a_switch_happened(env):
    assert bot._shadow_champion_meta() == dict(env.cur.meta)
    P.request('promote', env.rid, from_id=env.champ)
    bot._sync_model()
    assert bot._shadow_champion_meta() is None                                          # the registry is authoritative: the runner cannot flip the roles back


def test_auto_retrain_is_skipped_while_a_promoted_model_is_active(env, monkeypatch):
    monkeypatch.setattr(config, 'AUTO_RETRAIN', True)
    monkeypatch.setattr(bot, 'RETRAIN', {'running': False})
    started = []
    monkeypatch.setattr(bot.threading, 'Thread', lambda *a, **k: started.append(1) or type('T', (), {'start': lambda s: None})())
    monkeypatch.setattr(type(env.cur), 'age_days', 999, raising=False)
    monkeypatch.setattr(bot, '_ACTIVE_MODEL_ID', env.rid)
    bot.maybe_retrain()
    assert started == []


def msg(text, sender=None):
    return {'text': text, 'from': {'id': sender if sender is not None else config.TELEGRAM_CHAT_ID}}


def test_non_owner_gets_silence(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    for cmd in ('/promote', f'/promote {env.rid}', '/rollback_model'):
        bot.handle_message(msg(cmd, sender=999))
    assert env.sent == [] and P.load_pointer()[0]['pending'] is None


def test_promote_without_a_name_lists_the_candidates(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot.handle_message(msg('/promote', sender=111))
    assert env.sent[-1][0] == ('🔁 <b>الترقية</b>\nالموديل النشط: الافتراضي | السابق: -\nالمرشّحين:\n'
                               f'• {env.rid} (spot) - 0 شرط مش متحقق\n/promote <الاسم> للمقارنة والترقية - /rollback_model للرجوع للموديل السابق')


def test_promote_with_the_flag_off_shows_the_table_but_offers_no_buttons(env, monkeypatch):
    monkeypatch.setattr(config, 'MODEL_PROMOTION', False)
    bot._cmd_promote({'text': f'/promote {env.rid}'})
    text, kb = env.sent[-1]
    assert kb is None and text.endswith('⚙️ الترقية مقفولة (MODEL_PROMOTION=off) - ده عرض بس.')
    assert bot.config.MODEL_PROMOTION is False and P.load_pointer()[0]['pending'] is None


def test_promote_below_the_minimums_is_refused_with_no_buttons(env):
    env.write(env.rid, book(CHALL_R, n=40))
    bot._cmd_promote({'text': f'/promote {env.rid}'})
    text, kb = env.sent[-1]
    assert kb is None and '⛔ مرفوض:' in text and '❌ 1. بيانات كافية' in text
    bot._cmd_promote({'text': '/promote nosuch'})
    assert env.sent[-1][0] == 'مفيش مرشّح بالاسم ده. استخدم /promote من غير اسم لعرض المرشّحين.'


def _two_taps(env, tap2_short=None):
    bot._cmd_promote({'text': f'/promote {env.rid}'})
    text, kb = env.sent[-1]
    token = next(iter(bot._PROMOTE_PENDING))
    assert 'تأكيد 1 من 2' in text and kb['inline_keyboard'][0][0]['callback_data'] == f'promote1:yes|{token}'
    bot.handle_callback({'id': 'c1', 'message': {'chat': {'id': config.TELEGRAM_CHAT_ID}, 'message_id': 7}, 'data': f'promote1:yes|{token}',
                         'from': {'id': config.TELEGRAM_CHAT_ID}})
    t2, kb2 = env.edits[-1]
    short = bot._promote_short(env.reg.get(env.rid))
    assert t2 == (f'⚠️ تأكيد أخير (2/2): ترقية {env.rid} (رمز {short}). هتتطبق من دورة الساعة الجاية. الصفقات المفتوحة ما بتتلمسش، والرجوع بـ /rollback_model.')
    assert kb2['inline_keyboard'][0][0]['callback_data'] == f'promote2:yes|{token}|{short}'
    return token, short


def test_two_taps_write_one_request_and_nothing_is_applied_by_the_commands(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    token, short = _two_taps(env)
    assert P.load_pointer()[0]['pending'] is None                                        # one tap is not enough
    bot.handle_callback({'id': 'c2', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote2:yes|{token}|{short}', 'from': {'id': 111}})
    assert env.edits[-1][0] == (f'✅ اتسجّل طلب الترقية: {env.rid}. هيتطبق من بداية دورة الساعة الجاية (لو لسه صالح خلال ساعتين). الرجوع: /rollback_model')
    ptr = P.load_pointer()[0]
    assert ptr['pending']['to'] == env.rid and ptr['active'] is None and env.reg.champion()['id'] == env.champ and bot._ACTIVE_MODEL_ID is None


def test_tap_2_is_refused_when_the_short_id_the_token_or_the_conditions_changed(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    token, short = _two_taps(env)
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote2:yes|{token}|zzzzzz', 'from': {'id': 111}})
    assert P.load_pointer()[0]['pending'] is None and env.edits[-1][0].startswith('⛔ الترقية اتمنعت (الشروط اتغيرت)')
    token, short = _two_taps(env)
    env.facts['paused'] = True                                                           # a safety stop appeared between the taps
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote2:yes|{token}|{short}', 'from': {'id': 111}})
    assert P.load_pointer()[0]['pending'] is None and env.edits[-1][0] == '⛔ الترقية اتمنعت (الشروط اتغيرت): 12'


def test_the_confirm_taps_expire_after_five_minutes_and_non_owner_taps_are_ignored(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot._cmd_promote({'text': f'/promote {env.rid}'})
    token = next(iter(bot._PROMOTE_PENDING))
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote1:yes|{token}', 'from': {'id': 999}})
    assert env.edits == []                                                               # a non-owner tap does nothing
    real = trades.utcnow
    monkeypatch.setattr(trades, 'utcnow', lambda: real() + timedelta(minutes=6))
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote1:yes|{token}', 'from': {'id': 111}})
    assert env.edits[-1][0] == 'انتهت مهلة التأكيد - ابعت /promote <الاسم> تاني.' and P.load_pointer()[0]['pending'] is None


def test_cancel_and_a_second_pending_request(env, monkeypatch):
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '111')
    bot._cmd_promote({'text': f'/promote {env.rid}'})
    token = next(iter(bot._PROMOTE_PENDING))
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote1:no|{token}', 'from': {'id': 111}})
    assert env.edits[-1][0] == 'تم الإلغاء - مفيش حاجة اتغيرت.' and bot._PROMOTE_PENDING == {}
    P.request('promote', env.rid, from_id=env.champ)
    token, short = _two_taps(env)
    bot.handle_callback({'id': 'c', 'message': {'chat': {'id': '111'}, 'message_id': 7}, 'data': f'promote2:yes|{token}|{short}', 'from': {'id': 111}})
    assert env.edits[-1][0] == 'في طلب تبديل معلّق لسه ما اتطبقش - استنى دورة الساعة الجاية.'


def test_promotion_facts_reads_the_live_safety_stops(env, monkeypatch):
    import execution
    st = _open_state()
    monkeypatch.setattr(bot, 'STATE', dict(st, paused=True))
    monkeypatch.setattr(execution, 'live_risk_check', lambda s: dict(force_manual=False, daily_loss_blocked=True, daily_loss_reason='r', force_manual_reason=None))
    f = env.real_facts()
    assert f['in_flight'] == 1 and f['paused'] is True and f['stop_active'] is True and f['stop_reason'] == 'r' and f['live_version'] == env.cur.model_version
    monkeypatch.setattr(execution, 'live_risk_check', lambda s: dict(force_manual=True, daily_loss_blocked=False, daily_loss_reason=None, force_manual_reason='eq'))
    assert env.real_facts()['stop_active'] is True and env.real_facts()['stop_reason'] == 'eq'
    monkeypatch.setattr(execution, 'live_risk_check', lambda s: dict(force_manual=False, daily_loss_blocked=False, daily_loss_reason=None, force_manual_reason=None))
    assert env.real_facts()['stop_active'] is False
    monkeypatch.setattr(execution, 'live_risk_check', lambda s: (_ for _ in ()).throw(RuntimeError('x')))
    assert env.real_facts()['stop_active'] is None                                       # unknown -> minimum 12 refuses


# ---------------------------------------------------------------- static guarantees
def test_promotion_module_has_no_order_network_or_telegram_imports():
    src = open(P.__file__, encoding='utf-8').read()
    for bad in ('import execution', 'import binance', 'import telegram', 'import requests', 'import urllib', 'import trades', 'live_be', 'new_order'):
        assert bad not in src, bad


def test_sync_runs_at_the_start_of_run_cycle_before_any_fetch_and_in_main_before_the_first_cycle():
    src = open(bot.__file__, encoding='utf-8').read().replace('\r\n', '\n')
    body = src[src.index('def run_cycle():'):]
    assert body.index('_sync_model()') < body.index('run_exchange_maintenance()') < body.index('_fetch_market(symbols)')
    main = src[src.index('def main():'):]
    assert main.index('_sync_model()') < main.index('futfeed.start(')


def test_flag_default_and_listing():
    assert config.MODEL_PROMOTION is False and 'MODEL_PROMOTION' in config.FEATURE_FLAGS


def test_model_can_be_pinned_to_a_directory():
    from model import Model
    m = Model(dir_=config.BUNDLED_MODEL_DIR)
    assert m.dir == config.BUNDLED_MODEL_DIR and m.fixed_dir == config.BUNDLED_MODEL_DIR


def test_the_table_shows_the_live_journal_mean_r_as_info_only(env):
    cmp, ev, ce, he = evaluate(env)
    t = P.table_text(cmp, ev, ce, he, True, journal=dict(n=12, mean=0.0834))
    assert 'للمعلومة بس (مش شرط): متوسط R الفعلي لصفقات اللايف بعد العمولات الحقيقية: +0.083 (n=12)\n' in t
    assert P.table_text(cmp, ev, ce, he, True, journal=dict(n=0, mean=None)).count('؟ (n=0)') == 1
    assert 'للمعلومة بس (مش شرط): متوسط R الفعلي' not in P.table_text(cmp, ev, ce, he, True)
    assert len(P.checks_text(ev).split('\n')) == 13 and ev['ok']                      # the info line is never one of the checks


def test_the_live_journal_info_reads_only_binance_sourced_closed_live_trades(env, monkeypatch):
    def s(r, src, st='closed'):
        return dict(live_status=st, live_realized_R=r, live_pnl_source=src)
    monkeypatch.setattr(bot, 'STATE', {'open': [], 'closed': [s(1.0, 'binance'), s(-0.5, 'binance'), s(9.0, 'estimate'), s(5.0, 'binance', 'open')]})
    assert bot._live_journal_info() == dict(n=2, mean=0.25)


# ---------------------------------------------------------------- 7-day mean rate, burst share, unscored hours, correlation info rows
def test_minimum_5_judges_the_7_day_mean_so_a_bursty_book_with_a_normal_mean_passes(env):
    st = book(CHALL_R, rate=0.07)
    st['rate']['burst_share'] = 0.31                                                   # a third of the hours are burst hours: information, not a refusal
    env.write(env.rid, st)
    cmp, ev, ce, he = evaluate(env)
    assert ev['ok'] and [c for c in ev['checks'] if c['n'] == 5][0]['text'] == 'متوسط 7 أيام 7.0% (النطاق 2.5-17%) | ساعات اندفاع (>50% من العملات) 31%'
    st['rate']['last_rate'] = 0.31                                                     # a 7-day MEAN that high is out of band
    env.write(env.rid, st)
    _refused(env, 5)


def test_unscored_hours_come_from_the_records_hours_and_are_clipped_to_the_window(env):
    gaps = [dict(t=(T0 + pd.Timedelta(hours=100)).isoformat(), reason='missed_hours', hours=7),
            dict(t=(T0 + pd.Timedelta(hours=3)).isoformat(), reason='missed_hours', hours=11),         # hours -8 .. 2: only hours 0..2 are inside the window
            dict(t=(T0 + pd.Timedelta(hours=50)).isoformat(), reason='low_coverage')]
    env.write('champion', dict(book(CHAMP_R), gaps=gaps))
    cmp, ev, *_ = evaluate(env)
    assert cmp['champ']['gaps'] == 7 + 3 + 1 and cmp['champ']['scored'] == cmp['hours'] - 11


def test_correlation_info_rows_max_same_direction_and_worst_cluster():
    st = {'closed': [dict(entry_time='2026-11-20T00:00', last_checked='2026-11-20T10:00', side='SHORT', net_R=-1.0),
                     dict(entry_time='2026-11-20T05:00', last_checked='2026-11-20T12:00', side='SHORT', net_R=-1.0),      # overlaps the first: one cluster
                     dict(entry_time='2026-11-20T06:00', last_checked='2026-11-20T08:00', side='LONG', net_R=0.5),
                     dict(entry_time='2026-11-21T00:00', last_checked='2026-11-21T02:00', side='SHORT', net_R=0.4)],        # separate, later
          'open': [dict(entry_time='2026-11-20T07:00', side='SHORT')]}
    r = P.cluster_stats(st, pd.Timestamp('2026-11-19'), pd.Timestamp('2026-11-22'))
    assert r['maxdir'] == 3 and r['worst_cluster'] == (4, 'SHORT', -1.6)                  # 3 shorts open together; the still-open short runs on and chains the 11-21 short into the same cluster (closed members: -1 -1 +0.4)
    assert P.cluster_stats({}, pd.Timestamp('2026-11-19'), pd.Timestamp('2026-11-22')) == dict(maxdir=0, worst_cluster=None)
    assert P._cl(None) == 'مفيش' and P._cl((3, 'SHORT', -2.0)) == '3 صفقة SHORT -2.00R'


def test_the_table_shows_burst_share_hours_and_the_correlation_rows(env):
    st = book(CHALL_R)
    st['rate']['burst_share'] = 0.25
    env.write(env.rid, st)
    cmp, ev, ce, he = evaluate(env)
    t = P.table_text(cmp, ev, ce, he, True)
    assert 'ساعات اندفاع (>50% من العملات): ؟% | 25%' in t and 'فجوات التغطية (ساعات): 0 | 0 (من 385 ساعة)' in t
    assert 'للمعلومة بس: أقصى صفقات مفتوحة بنفس الاتجاه معًا:' in t and 'للمعلومة بس: أكبر عنقود خسارة مترابط:' in t
    assert len(P.checks_text(ev).split('\n')) == 13                                          # the info rows are never checks


def test_a_broken_cluster_computation_never_breaks_the_evaluation(env):
    st = book(CHALL_R)
    st['closed'][3]['entry_time'] = 'not a date'
    st['closed'][3]['side'] = 'SHORT'
    env.write(env.rid, st)
    assert P._safe_clusters(st, T0, T0 + pd.Timedelta(days=20)) == dict(maxdir=0, worst_cluster=None)
    assert P.cluster_stats({'closed': [dict(entry_time='2026-11-20T00:00', last_checked='2026-11-20T02:00', side='SHORT', net_R=None)], 'open': []},
                           pd.Timestamp('2026-11-19'), pd.Timestamp('2026-11-22'))['worst_cluster'] == (1, 'SHORT', 0.0)


def test_minimum_5_band_is_the_seven_day_mean_up_to_the_walk_forward_maximum_and_the_drift_flag_alone_never_refuses(env):
    assert P.MINIMUMS['rate_lo'] == 0.025 and P.MINIMUMS['rate_hi'] == 0.17
    for rate in (0.025, 0.098, 0.12, 0.17):
        env.write(env.rid, book(CHALL_R, rate=rate, drift=(rate > 0.10)))               # the shadow monitor (band 2.5-10 %) may flag drift: information, not a refusal
        cmp, ev, *_ = evaluate(env)
        assert [c for c in ev['checks'] if c['n'] == 5][0]['ok'] is True, rate
    for rate in (0.024, 0.171):
        env.write(env.rid, book(CHALL_R, rate=rate))
        _refused(env, 5)


def test_the_shadow_monitor_alert_band_follows_minimum_5(env):
    assert config.SHADOW_RATE_BAND_LO == P.MINIMUMS['rate_lo'] == 0.025 and config.SHADOW_RATE_BAND_HI == P.MINIMUMS['rate_hi'] == 0.17
