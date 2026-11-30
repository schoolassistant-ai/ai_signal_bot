"""A14 (display text only): live messages name the targets by the order the bot closes them ('هدف 1', 'هدف 2', a single leg = 'الهدف') with the R level next to each; plan names and internal fields are untouched."""
import pytest

import trades
from test_auto_messages import _card, _sig


@pytest.mark.parametrize('plan,tp,expect', [
    ('CURRENT', 2, 'هدف 1'), ('CURRENT', 3, 'هدف 2'), ('CURRENT', 1, 'TP1'),
    ('TP2', 1, 'هدف 1'), ('TP2', 2, 'هدف 2'), ('TP2', 3, 'TP3'),
    ('TP3', 1, 'هدف 1'), ('TP3', 2, 'هدف 2'), ('TP3', 3, 'هدف 3'),
    ('TP1', 1, 'الهدف'), ('TP1', 2, 'TP2'),
])
def test_target_name(plan, tp, expect):
    assert trades.target_name(plan, tp) == expect


def _target_lines(out):
    return [l for l in out.split('\n') if l.startswith('🎯')]


def test_the_current_card_names_the_two_real_targets_with_their_r_level():
    lines = _target_lines(_card('CURRENT'))
    assert len(lines) == 2
    assert lines[0].startswith('🎯 <b>هدف 1:</b> <code>') and '، +2R)  ← نص الصفقة' in lines[0]
    assert lines[1].startswith('🎯 <b>هدف 2:</b> <code>') and '، +3R)  ← النص التاني' in lines[1]


def test_the_tp2_tp3_tp1_cards():
    l2 = _target_lines(_card('TP2'))
    assert [l.split('</b>')[0] for l in l2] == ['🎯 <b>هدف 1:', '🎯 <b>هدف 2:'] and '+1R)' in l2[0] and '+2R)' in l2[1]
    l3 = _target_lines(_card('TP3'))
    assert [l.split('</b>')[0] for l in l3] == ['🎯 <b>هدف 1:', '🎯 <b>هدف 2:', '🎯 <b>هدف 3:'] and '+1R)' in l3[0] and '+2R)' in l3[1] and '+3R)' in l3[2]
    l1 = _target_lines(_card('TP1'))
    assert len(l1) == 1 and l1[0].startswith('🎯 <b>الهدف:</b> <code>') and l1[0].endswith('، +1R)  ← كل الصفقة')


def test_the_close_message_names_the_legs_by_closing_order():
    legs = [{'label': 'TP2', 'frac': 0.5, 'r': 2.0}, {'label': 'TP3', 'frac': 0.5, 'r': 3.0}]
    assert trades.exit_summary_text(legs, 'TP3', 'CURRENT') == '✅ هدف 1 (نص، +2R) + هدف 2 (نص، +3R)'
    assert trades.exit_summary_text([{'label': 'TP1', 'frac': 1.0, 'r': 1.0}], 'TP1', 'TP1') == '✅ الهدف (كل الصفقة، +1R)'
    mixed = [{'label': 'TP2', 'frac': 0.5, 'r': 2.0}, {'label': 'SL', 'frac': 0.5, 'r': -1.0}]
    assert trades.exit_summary_text(mixed, 'TP+SL', 'CURRENT').startswith('✅ هدف 1 (نص، +2R) + SL (نص')
    assert trades.exit_summary_text(legs, 'TP3') == '✅ TP2 (نص، +2R) + TP3 (نص، +3R)'          # no plan given: the old names


def test_plan_names_and_internal_labels_are_untouched():
    assert set(trades.EXIT_PLAN_LEGS) == {'TP1', 'TP2', 'TP3', 'CURRENT'} and trades.EXIT_PLAN_LABELS['CURRENT'] == '🎯 الحالية' and trades.EXIT_PLAN_LABELS['TP2'] == '🎯 TP2'
    assert trades.exit_plan(_sig(plan='CURRENT')) == 'CURRENT'
