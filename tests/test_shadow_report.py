"""T1.3 step 5: /shadow and the daily-report line. Arabic strings asserted by exact equality (logical order), same period for every book,
'coins both scan' vs 'extra coins', 2-SE wording, read-only. No network."""
import json
import os

import pytest

import bot
import config
import registry as R
import shadow
import shadow_report as SR
import telegram
from test_shadow_futures import fut_art, fut_entry
from test_shadow import Env


def trade(sym, entry, net, **kw):
    return dict(symbol=sym, entry_time=entry, net_R=net, realized_R=net + 0.1, **kw)


def write_state(root, book, **kw):
    d = os.path.join(root, book)
    os.makedirs(d, exist_ok=True)
    st = dict(open=[], closed=[], last_cycle='x', last_t=None, first_t=None, fails=0, gaps=[], rate={}, log_pending=[], last_alert_day=None, suppressed=0)
    st.update(kw)
    with open(os.path.join(d, 'state.json'), 'w', encoding='utf-8') as f:
        json.dump(st, f)


@pytest.fixture
def world(tmp_path):
    env = Env(tmp_path, n_chall=0)
    rid = env.reg.register(fut_entry(5), artifacts=fut_art(tmp_path, 'f5'))
    root = env.root
    champ_closed = [trade('AAAUSDT', '2026-11-16T09:00:00', 5.0),            # before the common period start: excluded
                    trade('AAAUSDT', '2026-11-16T13:00:00', 1.0), trade('BBBUSDT', '2026-11-16T14:00:00', -1.0),
                    trade('CCCUSDT', '2026-11-16T15:00:00', 0.5), trade('AAAUSDT', '2026-11-16T16:00:00', -0.5)]
    write_state(root, 'champion', first_t='2026-11-16T10:00:00', last_t='2026-11-17T10:00:00', closed=champ_closed, open=[{'symbol': 'ZZZUSDT'}],
                rate={'last_rate': 0.048}, gaps=[{'t': '2026-11-16T09:00:00', 'reason': 'x'}])
    fut_closed = [trade('AAAUSDT', '2026-11-16T13:00:00', 2.0), trade('1000PEPEUSDT', '2026-11-16T14:00:00', 1.0),
                  trade('XYZUSDT', '2026-11-16T15:00:00', -1.0), trade('NEWUSDT', '2026-11-16T16:00:00', 3.0)]
    write_state(root, rid, first_t='2026-11-16T12:00:00', last_t='2026-11-17T10:00:00', closed=fut_closed, open=[{'symbol': 'QQQUSDT'}, {'symbol': 'RRRUSDT'}],
                rate={'last_rate': 0.12, 'drift': True}, gaps=[{'t': '2026-11-16T20:00:00', 'reason': 'not_ready'}, {'t': '2026-11-16T21:00:00', 'reason': 'not_ready'}])
    env.reg.set_flag(rid, 'drift', True)
    return env, rid


BOTH = {'AAAUSDT', 'BBBUSDT', 'CCCUSDT', '1000PEPEUSDT'}


def test_same_period_for_every_book_both_vs_extra_gaps_drift_and_the_two_se_wording(world):
    env, rid = world
    data = SR.collect(env.root, env.reg, BOTH)
    assert data['hours'] == 23 and str(data['period'][0]) == '2026-11-16 12:00:00'        # the LATEST first_t: the champion's 09:00 trade is out
    text = SR.shadow_text(data)
    assert text == (
        '🧪 ظل | مقارنة الموديلات من 2026-11-16 12:00 لحد 2026-11-17 10:00 UTC (23 ساعة، نفس الفترة لكل الموديلات)\n'
        'خطة الخروج في الظل لكل الموديلات: CURRENT (نص عند TP2 ونص عند TP3، SL 2 ATR، 48 ساعة) - مش خطة TP1\n'
        'الموديل الحالي (الأساسي): صفقات 4 | متوسط صافي R +0.00 (SE 0.46) | فوز 50% | مفتوحة 1 | معدل الإشارات 4.8%\n'
        '  فجوات: 0 من 23 ساعة\n'
        f'{rid}: صفقات 4 | متوسط صافي R +1.25 (SE 0.85) | فوز 75% | مفتوحة 2 | معدل الإشارات 12.0% | ⚠️ drift\n'
        '  ↳ عملات موجودة في الاتنين: صفقات 2 | متوسط صافي R +1.50 (SE 0.50) | فوز 100%\n'
        '  ↳ عملات زيادة (futures بس): صفقات 2 | متوسط صافي R +1.00 (SE 2.00) | فوز 50%\n'
        '  فجوات: 2 من 23 ساعة (آخر سبب: not_ready)\n'
        '  الفرق عن الأساسي: +1.25R - مفيش دليل على فرق (أقل من 2 SE)\n'
        'كل موديل مقابل الأساسي على فترته الخاصة (من أول وقت اشتغلوا فيه الاتنين):\n'
        f'{rid}: من 2026-11-16 12:00 لحد 2026-11-17 10:00 UTC (23 ساعة)\n'
        '  الأساسي: صفقات 4 | متوسط صافي R +0.00 (SE 0.46) | فوز 50%\n'
        f'  {rid}: صفقات 4 | متوسط صافي R +1.25 (SE 0.85) | فوز 75%\n'
        '  الفرق عن الأساسي: +1.25R - مفيش دليل على فرق (أقل من 2 SE)\n'
        'ملحوظة: الإشارات مش نفسها بين الموديلات (مقارنة مش مزدوجة). صافي R بعد التكلفة.\n'
        '⚠️ drift: الموديل بيطلّع إشارات أقل/أكتر من المعتاد لمدة 3 أيام - معلومة بس')
    assert SR.daily_line(data) == f'🧪 ظل | 23س: الأساسي +0.00R (4) | {rid} +1.25R (4)'


def test_clear_difference_is_called_out_only_beyond_two_standard_errors(world):
    env, rid = world
    write_state(env.root, rid, first_t='2026-11-16T12:00:00', last_t='2026-11-17T10:00:00',
                closed=[trade('AAAUSDT', f'2026-11-16T{13 + i}:00:00', 3.0 + 0.1 * (i % 2)) for i in range(6)])
    t = SR.shadow_text(SR.collect(env.root, env.reg, BOTH))
    assert 'أحسن بدليل (فوق 2 SE)' in t
    write_state(env.root, rid, first_t='2026-11-16T12:00:00', last_t='2026-11-17T10:00:00',
                closed=[trade('AAAUSDT', f'2026-11-16T{13 + i}:00:00', -3.0 - 0.1 * (i % 2)) for i in range(6)])
    assert 'أسوأ بدليل (فوق 2 SE)' in SR.shadow_text(SR.collect(env.root, env.reg, BOTH))


def test_not_enough_data_and_missing_files_are_said_plainly(world, tmp_path):
    env, rid = world
    os.remove(os.path.join(env.root, rid, 'state.json'))
    t = SR.shadow_text(SR.collect(env.root, env.reg, BOTH))
    assert f'{rid}: لسه مفيش بيانات' in t
    empty = Env(tmp_path / 'e', n_chall=0) if False else None
    d = SR.collect(str(tmp_path / 'nothing'), R.Registry(str(tmp_path / 'r2')), BOTH)
    assert SR.shadow_text(d) == '🧪 ظل | لسه مفيش بيانات كفاية للمقارنة (الظل بيجمّع).' and SR.daily_line(d) == ''


def test_a_suspended_challenger_still_shows_with_its_status(world):
    env, rid = world
    env.reg.set_status(rid, 'suspended', by='runner')
    assert f'{rid} [suspended]:' in SR.shadow_text(SR.collect(env.root, env.reg, BOTH))


def test_reading_never_writes(world):
    env, rid = world
    before = {p: open(os.path.join(dp, p), 'rb').read() for dp, _, fs in os.walk(env.root) for p in fs}
    SR.shadow_text(SR.collect(env.root, env.reg, BOTH))
    after = {p: open(os.path.join(dp, p), 'rb').read() for dp, _, fs in os.walk(env.root) for p in fs}
    assert before == after


def test_up_to_three_challengers_side_by_side(tmp_path):
    env = Env(tmp_path, n_chall=0)
    ids = [env.reg.register(fut_entry(i), artifacts=fut_art(tmp_path, f'f{i}')) for i in (5, 6, 7)]
    write_state(env.root, 'champion', first_t='2026-11-16T10:00:00', last_t='2026-11-16T20:00:00', closed=[trade('AAAUSDT', '2026-11-16T11:00:00', 1.0)])
    for k, rid in enumerate(ids):
        write_state(env.root, rid, first_t='2026-11-16T10:00:00', last_t='2026-11-16T20:00:00', closed=[trade('AAAUSDT', '2026-11-16T11:00:00', float(k))])
    t = SR.shadow_text(SR.collect(env.root, env.reg, {'AAAUSDT'}))
    assert all(f'{rid}:' in t for rid in ids) and t.count('↳ عملات موجودة') == 3
    assert SR.daily_line(SR.collect(env.root, env.reg, {'AAAUSDT'})).count('|') == 4


def test_pairwise_window_is_the_overlap_of_the_two_books_not_the_latest_registered_model(tmp_path):
    env = Env(tmp_path, n_chall=0)
    old = env.reg.register(fut_entry(5), artifacts=fut_art(tmp_path, 'f5'))
    new = env.reg.register(fut_entry(6), artifacts=fut_art(tmp_path, 'f6'))
    write_state(env.root, 'champion', first_t='2026-11-01T00:00:00', last_t='2026-12-02T09:00:00',
                closed=[trade('AAAUSDT', '2026-11-05T00:00:00', 1.0), trade('AAAUSDT', '2026-11-20T00:00:00', 3.0), trade('AAAUSDT', '2026-12-02T08:00:00', 0.0)])
    write_state(env.root, old, first_t='2026-11-11T00:00:00', last_t='2026-12-02T09:00:00',
                closed=[trade('AAAUSDT', '2026-11-12T00:00:00', 2.0), trade('AAAUSDT', '2026-11-25T00:00:00', 4.0)])
    write_state(env.root, new, first_t='2026-12-02T06:00:00', last_t='2026-12-02T09:00:00', closed=[])
    data = SR.collect(env.root, env.reg, {'AAAUSDT'})
    assert data['hours'] == 4 and str(data['period'][0]) == '2026-12-02 06:00:00'                      # the common view IS narrowed by the new model ...
    p = {x['id']: x for x in data['pairs']}
    assert str(p[old]['window'][0]) == '2026-11-11 00:00:00' and p[old]['champ']['n'] == 2 and p[old]['chall']['n'] == 2     # ... the pair view is not (the champion's 11-05 trade is before fut1 existed)
    assert p[new]['window'] and p[new]['hours'] == 4 and p[new]['chall']['n'] == 0
    t = SR.shadow_text(data)
    assert f'{old}: من 2026-11-11 00:00 لحد 2026-12-02 09:00 UTC (514 ساعة)' in t and 'drift' not in t         # no drift flag -> no explanation line


def test_pairwise_start_respects_the_last_applied_switch_and_a_missing_overlap(world):
    env, rid = world
    d = SR.collect(env.root, env.reg, BOTH, champ_since='2026-11-17T00:00:00')
    p = d['pairs'][0]
    assert str(p['window'][0]) == '2026-11-17 00:00:00' and p['champ']['n'] == 0
    d = SR.collect(env.root, env.reg, BOTH, champ_since='2026-12-01T00:00:00')                          # switch after both books ended: no overlap
    assert d['pairs'][0]['window'] is None and f'{rid}: لسه مفيش فترة مشتركة مع الأساسي' in SR.shadow_text(d)


def test_pairwise_with_a_missing_book_is_just_no_window(world):
    env, rid = world
    os.remove(os.path.join(env.root, rid, 'state.json'))
    d = SR.collect(env.root, env.reg, BOTH)
    assert d['pairs'] == [dict(id=rid, window=None)]
    SR.shadow_text(d)


# ------------------------------------------------------------------------------------------------ bot wiring
def test_shadow_command_is_owner_only_and_the_daily_line_is_off_when_shadow_is_off(world, monkeypatch):
    env, rid = world
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text))
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')
    runner = shadow.Runner(env.reg, root=env.root)
    monkeypatch.setattr(shadow, '_RUNNER', runner)
    monkeypatch.setitem(bot.UNIVERSE, 'rows', [{'symbol': s, 'futures': s} for s in BOTH])
    bot.handle_message({'text': '/shadow', 'from': {'id': 999}, 'chat': {'id': 999}})
    assert sent == []
    bot.handle_message({'text': '/shadow', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert sent[-1].startswith('🧪 ظل | مقارنة الموديلات من 2026-11-16 12:00') and '↳ عملات زيادة (futures بس): صفقات 2' in sent[-1]
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    assert bot._shadow_daily_line() == ''
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    assert bot._shadow_daily_line() == f'🧪 ظل | 23س: الأساسي +0.00R (4) | {rid} +1.25R (4)'


def test_a_broken_state_file_never_breaks_the_daily_report_or_the_command(world, monkeypatch):
    env, rid = world
    with open(os.path.join(env.root, rid, 'state.json'), 'w') as f:
        f.write('{garbage')
    monkeypatch.setattr(shadow, '_RUNNER', shadow.Runner(env.reg, root=env.root))
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    assert bot._shadow_daily_line().startswith('🧪 ظل |')
    monkeypatch.setattr(SR, 'collect', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x')))
    assert bot._shadow_daily_line() == ''
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text))
    bot._cmd_shadow()
    assert sent == ['🧪 ظل | مقدرتش أقرا بيانات الظل دلوقتي.']


def test_the_header_names_the_exit_plan_the_shadow_books_really_use():
    import trades
    assert SR.PLAN_LINE.startswith('خطة الخروج في الظل لكل الموديلات: CURRENT') and trades.EXIT_PLAN_LEGS['CURRENT'] == [(2, 0.5), (3, 0.5)]
    src = open(os.path.join(os.path.dirname(SR.__file__), 'shadow.py'), encoding='utf-8').read()
    assert "exit_plan='CURRENT'" in src                                  # if shadow.py ever scores with another plan this test forces the header to change


def test_gap_hours_count_the_hours_a_missed_hours_record_stands_for():
    import pandas as pd
    g = [dict(t='2026-11-17T03:00:00', reason='missed_hours', hours=7), dict(t='2026-11-17T04:00:00', reason='not_ready'), dict(t='2026-11-18T20:00:00', reason='missed_hours', hours=11)]
    hs = SR.gap_hours(g, pd.Timestamp('2026-11-16 06:00'))
    assert len(hs) == 7 + 1 + 11 and pd.Timestamp('2026-11-16 20:00') in hs and pd.Timestamp('2026-11-17 03:00') not in hs and pd.Timestamp('2026-11-18 19:00') in hs
    assert len(SR.gap_hours(g, pd.Timestamp('2026-11-17 00:00'), pd.Timestamp('2026-11-17 12:00'))) == 3 + 1       # clipped: 00:00-02:00 of the first record + the not_ready hour
    assert SR.gap_hours([dict(t='2026-11-17T03:00:00', reason='missed_hours')], pd.Timestamp('2026-11-01')) == {pd.Timestamp('2026-11-17 02:00')}      # no `hours` field = 1
    assert SR.gap_hours(None, pd.Timestamp('2026-11-01')) == set()


def test_the_shadow_text_shows_hours_and_the_burst_share(world):
    env, rid = world
    st = json.load(open(os.path.join(env.root, rid, 'state.json'), encoding='utf-8'))
    st['gaps'] = [dict(t='2026-11-17T08:00:00', reason='missed_hours', hours=5)]
    st['rate'] = dict(last_rate=0.08, burst_share=0.3)
    json.dump(st, open(os.path.join(env.root, rid, 'state.json'), 'w', encoding='utf-8'))
    text = SR.shadow_text(SR.collect(env.root, env.reg, BOTH))
    assert 'معدل الإشارات 8.0% | ساعات اندفاع (>50% من العملات) 30%' in text and 'فجوات: 5 من 23 ساعة (آخر سبب: missed_hours)' in text


def test_a_garbage_hours_field_counts_as_one_hour():
    import pandas as pd
    assert SR.gap_hours([dict(t='2026-11-17T03:00:00', reason='missed_hours', hours='x')], pd.Timestamp('2026-11-01')) == {pd.Timestamp('2026-11-17 02:00')}
