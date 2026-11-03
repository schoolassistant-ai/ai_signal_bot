"""Exit plans (B1-B4): per-plan TP legs, the plan-aware user-layer (layer B) R accounting
(trades.apply_plan_leg/user_close_r/auto_close_from_bot), the real-Binance-position guard, and
the take_{PLAN}/live_execute_{PLAN} button wiring in bot.py. The bot-wide layer A
(realized_R/hits/remaining - trades.update()) is untouched by all of this and always behaves like
CURRENT - asserted explicitly below."""
from datetime import datetime, timedelta

import pandas as pd
import pytest

import bot
import config
import trades

T0 = datetime(2026, 1, 1, 0, 0, 0)


def make_sig(side='LONG', entry=100.0, atr=1.0, t0=T0, exit_plan=None):
    return trades.new_signal('XUSDT', 'X', 0.01, side, t0, entry, atr, 0.5, 'XUSDT', exit_plan=exit_plan)


def candle(h, o, hi, lo, c, start=None):
    start = start or (T0 + timedelta(hours=1))
    return pd.DataFrame([{'time': start + timedelta(hours=h), 'open': o, 'high': hi, 'low': lo, 'close': c}])


def cq(sid, action, chat_id='555'):
    return {'id': f'cqid-{action}-{sid}', 'data': f'{action}:{sid}',
            'message': {'message_id': 999, 'chat': {'id': chat_id}, 'text': 'x'}}


def take_and_feed(sig, plan, rows):
    """Takes sig under `plan`, then runs every row through trades.update(), mirroring
    bot.run_cycle()'s own apply_plan_leg/auto_close_from_bot gating exactly."""
    sig['user_status'] = 'taken'
    sig['exit_plan'] = plan
    sig['user_taken_at'] = trades.utcnow().isoformat()
    for ev in trades.update(sig, rows):
        if trades.status(sig) != 'taken':
            continue
        if ev['kind'] in ('tp1', 'tp2', 'tp3'):
            trades.apply_plan_leg(sig, {'tp1': 1, 'tp2': 2, 'tp3': 3}[ev['kind']])
        if ev['kind'] in bot.BOT_EXIT_REASON and trades.status(sig) == 'taken':
            trades.auto_close_from_bot(sig, ev['price'], bot.BOT_EXIT_REASON[ev['kind']])
    return sig


# ---- EXIT_PLAN_LEGS sum to 1.0, CURRENT matches the bot's pre-existing hardcoded split ----

def test_every_plans_legs_sum_to_one():
    for plan, legs in trades.EXIT_PLAN_LEGS.items():
        assert abs(sum(frac for _, frac in legs) - 1.0) < 1e-9, plan


def test_current_plan_matches_the_original_hardcoded_tp2_tp3_split():
    assert trades.EXIT_PLAN_LEGS['CURRENT'] == [(2, 0.5), (3, 0.5)]


# ---- apply_plan_leg: banking + final-leg auto-close, per plan ----

def test_tp1_plan_closes_fully_right_at_tp1():
    sig = make_sig(exit_plan='TP1')
    sig['user_status'] = 'taken'
    closed = trades.apply_plan_leg(sig, 1)
    assert closed is True
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'plan_tp1'
    assert sig['user_exit_price'] == sig['tp'][0]
    assert sig['user_R'] == pytest.approx(1.0)  # 1.0 frac * tp_n(1)


def test_tp2_plan_banks_half_at_tp1_then_closes_at_tp2():
    sig = make_sig(exit_plan='TP2')
    sig['user_status'] = 'taken'
    assert trades.apply_plan_leg(sig, 1) is False  # 50% banked, not final
    assert sig['user_status'] == 'taken'
    assert sig['user_banked_R'] == pytest.approx(0.5)
    assert sig['user_banked_frac'] == pytest.approx(0.5)
    assert trades.apply_plan_leg(sig, 2) is True  # the other 50%, now final
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'plan_tp2'
    assert sig['user_R'] == pytest.approx(0.5 * 1 + 0.5 * 2)  # 1.5


def test_tp3_plan_banks_a_third_at_each_level():
    sig = make_sig(exit_plan='TP3')
    sig['user_status'] = 'taken'
    assert trades.apply_plan_leg(sig, 1) is False
    assert trades.apply_plan_leg(sig, 2) is False
    assert sig['user_banked_R'] == pytest.approx(1 / 3 * 1 + 1 / 3 * 2)
    assert trades.apply_plan_leg(sig, 3) is True
    assert sig['user_exit_reason'] == 'plan_tp3'
    assert sig['user_R'] == pytest.approx(1 / 3 * 1 + 1 / 3 * 2 + 1 / 3 * 3)  # 2.0


def test_current_plan_has_nothing_at_tp1_and_closes_at_tp2_and_tp3_split():
    sig = make_sig(exit_plan='CURRENT')
    sig['user_status'] = 'taken'
    assert trades.apply_plan_leg(sig, 1) is False  # CURRENT banks nothing at TP1
    assert sig['user_banked_frac'] == 0.0
    assert trades.apply_plan_leg(sig, 2) is False  # 50% banked, TP3 still outstanding
    assert sig['user_status'] == 'taken'
    assert trades.apply_plan_leg(sig, 3) is True
    assert sig['user_exit_reason'] == 'plan_tp3'
    assert sig['user_R'] == pytest.approx(0.5 * 2 + 0.5 * 3)  # 2.5


def test_apply_plan_leg_is_idempotent():
    sig = make_sig(exit_plan='TP3')
    sig['user_status'] = 'taken'
    trades.apply_plan_leg(sig, 1)
    banked_after_first = sig['user_banked_R']
    assert trades.apply_plan_leg(sig, 1) is False  # already banked - no-op, not a double credit
    assert sig['user_banked_R'] == banked_after_first


def test_apply_plan_leg_noop_for_a_level_the_plan_has_nothing_at():
    sig = make_sig(exit_plan='TP1')
    sig['user_status'] = 'taken'
    assert trades.apply_plan_leg(sig, 1) is True  # closes immediately
    # a later tp2/tp3 touch (bot layer A keeps tracking independently) must not reopen/rebank it
    assert trades.apply_plan_leg(sig, 2) is False
    assert sig['user_status'] == 'closed'


# ---- real Binance positions: account_sync is the sole authority, never price-touch banking ----

def test_apply_plan_leg_is_a_noop_for_a_real_matched_position():
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        sig = make_sig(exit_plan=plan)
        sig['user_status'] = 'taken'
        sig['real_entry_price'] = 100.0  # account_sync._try_auto_take already matched this signal
        for tp_n in (1, 2, 3):
            assert trades.apply_plan_leg(sig, tp_n) is False
        assert sig['user_status'] == 'taken'
        assert sig.get('user_banked_R', 0.0) == 0.0
        assert sig.get('user_banked_frac', 0.0) == 0.0


# ---- user_close_r: plan-aware, with the legacy (pre-feature) fallback ----

def test_user_close_r_tp2_plan_before_and_after_tp1_banked():
    sig = make_sig(entry=100.0, atr=1.0, exit_plan='TP2')  # risk=2, tp1=102, tp2=104
    sig['user_status'] = 'taken'
    # before any leg banked: closing now is 100% at the live price
    assert trades.user_close_r(sig, 101.0) == pytest.approx(0.5)
    trades.apply_plan_leg(sig, 1)  # banks 0.5*1 = 0.5R, 50% remaining
    # banked 0.5R + 50% of the live move from entry
    assert trades.user_close_r(sig, 103.0) == pytest.approx(0.5 + 0.5 * 1.5)


def test_user_close_r_legacy_signal_uses_the_old_hits_based_formula():
    sig = make_sig(entry=100.0, atr=1.0)
    for k in ('user_plan_legs_done', 'user_banked_R', 'user_banked_frac', 'exit_plan'):
        sig.pop(k, None)
    sig['hits'] = 2  # pre-feature state: hits>=2 implied 1.0R already banked at TP2
    assert trades.user_close_r(sig, 105.0) == pytest.approx(0.5 * 2 + 0.5 * 2.5)
    sig['hits'] = 0
    assert trades.user_close_r(sig, 101.0) == pytest.approx(0.5)


# ---- auto_close_from_bot: mirrors the bot layer's terminal exit via user_close_r, not realized_R ----

def test_auto_close_from_bot_uses_banked_progress_not_bot_realized_r():
    """A TP3-plan trade that only ever banked TP1's third before the bot layer's OWN SL fires
    (price reverses after a partial take) must credit the USER's own banked progress against the
    SL price - not the bot layer's realized_R, which is always CURRENT-shaped and would report a
    different (here: a plain -1R, since CURRENT banks nothing at TP1) number."""
    sig = make_sig(entry=100.0, atr=1.0, exit_plan='TP3')  # sl=98, tp1=102
    sig['user_status'] = 'taken'
    trades.apply_plan_leg(sig, 1)  # bank 1/3 R at TP1
    assert sig['user_status'] == 'taken'
    trades.auto_close_from_bot(sig, 98.0, 'bot_sl')  # bot layer's own SL hit on the remainder
    assert sig['user_status'] == 'closed'
    assert sig['user_exit_reason'] == 'bot_sl'
    # banked_R(1/3) + remaining_frac(2/3) * r_at_98 (-1R) = 1/3 - 2/3 = -1/3
    assert sig['user_R'] == pytest.approx(1 / 3 - 2 / 3)


def test_auto_close_from_bot_matches_bot_realized_r_for_current_plan():
    """For the default CURRENT plan (nothing banked differently from the bot layer's own
    accounting), auto_close_from_bot's user_R must agree exactly with the bot layer's realized_R -
    verifying B4's claim that this is a strict generalization, not a behavior change, for CURRENT."""
    sig = make_sig(entry=100.0, atr=1.0, exit_plan='CURRENT')  # tp3=106
    rows = candle(1, 100, 106.5, 99.5, 106.2)
    take_and_feed(sig, 'CURRENT', rows)
    assert sig['user_status'] == 'closed'
    assert sig['user_R'] == pytest.approx(sig['realized_R'])


# ---- layer A (bot-wide model stats) is unaffected by exit_plan - always CURRENT-shaped ----

def test_bot_layer_realized_r_is_identical_regardless_of_chosen_plan():
    results = {}
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        sig = make_sig(entry=100.0, atr=1.0, exit_plan=plan)
        rows = candle(1, 100, 106.5, 99.5, 106.2)  # touches TP1, TP2, TP3 in one candle
        trades.update(sig, rows)
        results[plan] = (sig['realized_R'], sig['hits'], sig['remaining'])
    assert len(set(results.values())) == 1, f'bot layer diverged across plans: {results}'


# ---- buttons: take_{PLAN} and live_execute_{PLAN} set sig['exit_plan'] ----

def test_take_button_sets_the_clicked_plan():
    sig = make_sig()
    sig['message_id'] = 1
    sig['message_text'] = 'entry'
    bot.STATE['open'].append(sig)
    bot.handle_callback(cq(sig['id'], 'take_TP3'))
    assert trades.status(sig) == 'taken'
    assert sig['exit_plan'] == 'TP3'


def test_take_button_rejects_an_unknown_plan():
    sig = make_sig()
    sig['message_id'] = 1
    sig['message_text'] = 'entry'
    bot.STATE['open'].append(sig)
    bot.handle_callback(cq(sig['id'], 'take_NOTAPLAN'))
    assert trades.status(sig) == 'pending'  # rejected, not silently accepted


def test_entry_keyboard_has_one_button_per_plan_plus_skip():
    kb = trades.entry_keyboard('SOMEID')
    datas = [b['callback_data'] for row in kb['inline_keyboard'] for b in row]
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        assert f'take_{plan}:SOMEID' in datas
    assert 'skip:SOMEID' in datas


def test_signal_message_shows_the_active_plan_and_all_four_plans_stats():
    for plan in ('TP1', 'TP2', 'TP3', 'CURRENT'):
        sig = make_sig(exit_plan=plan)
        text = trades.signal_message(sig)
        assert trades.EXIT_PLAN_LABELS[plan] in text.split('📋')[-1]  # marked active in the stats line
        for p in ('TP1', 'TP2', 'TP3'):
            assert p in text  # every plan's label appears somewhere in the stats line


# ---- stats_by_plan_text (B7) ----

def _closed(plan, r):
    sig = make_sig(exit_plan=plan)
    sig['user_status'] = 'closed'
    sig['user_R'] = r
    return sig


def test_stats_by_plan_returns_none_for_an_empty_list():
    assert trades.stats_by_plan_text([]) is None


def test_stats_by_plan_breaks_down_each_represented_plan_only():
    closed = [_closed('TP1', 1.0), _closed('TP1', -1.0), _closed('CURRENT', 2.5)]
    text = trades.stats_by_plan_text(closed)
    assert trades.EXIT_PLAN_LABELS['TP1'] in text and '2 صفقة' in text
    assert trades.EXIT_PLAN_LABELS['CURRENT'] in text and '1 صفقة' in text
    assert trades.EXIT_PLAN_LABELS['TP2'] not in text
    assert trades.EXIT_PLAN_LABELS['TP3'] not in text


def test_stats_by_plan_groups_legacy_signals_under_current():
    sig = _closed('TP1', 1.0)
    legacy = _closed('CURRENT', 0.5)
    legacy.pop('exit_plan', None)
    text = trades.stats_by_plan_text([sig, legacy])
    assert '1 صفقة' in text.split(trades.EXIT_PLAN_LABELS['CURRENT'])[1]


# ---- /stats includes the per-plan breakdown ----

def test_stats_command_includes_a_per_plan_breakdown_when_multiple_plans_are_represented(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    for plan, r in (('TP1', 1.0), ('CURRENT', 2.0)):
        sig = make_sig(exit_plan=plan)
        sig['user_status'] = 'closed'
        sig['user_R'] = r
        sig['model_version'] = bot.MODEL.model_version
        sig['user_closed_at'] = trades.utcnow().isoformat()
        bot.STATE['closed'].append(sig)

    bot.handle_message({'text': '/stats', 'chat': {'id': '555'}})

    assert any('📊 <b>حسب الخطة</b>' in t for t in sent)
