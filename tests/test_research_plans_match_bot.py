"""The research exit plans equal the bot's trades.EXIT_PLAN_LEGS (parsed as TEXT: the trainer never imports trades.py)."""
import ast
import os
import re

import pytest

import sl_research as SR

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(ROOT, 'trades.py'), encoding='utf-8').read()


def bot_legs():
    for node in ast.parse(SRC).body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', '') == 'EXIT_PLAN_LEGS' for t in node.targets):
            return eval(compile(ast.Expression(node.value), '', 'eval'), {'__builtins__': {}})   # a literal dict of tuples with 1 / 3 only
    raise AssertionError('EXIT_PLAN_LEGS not found')


def test_all_four_research_plans_equal_the_bot_legs_with_1R_equal_2_ATR():
    legs = bot_legs()
    assert set(legs) == {'TP1', 'TP2', 'TP3', 'CURRENT'}
    assert re.search(r'^\s*risk = 2\.0 \* atr\s*$', SRC, re.M)                                  # 1R = 2 ATR in the bot
    assert re.search(r"'tp': \[close \+ s \* k \* risk for k in \(1, 2, 3\)\]", SRC)             # TPn = n x R
    for plan, bl in legs.items():
        research = [(pytest.approx(frac), pytest.approx(2.0 * n)) for n, frac in bl]            # bot (n, frac) -> research (frac, ATR distance = n x 2)
        got = list(SR.PLANS[plan])
        assert len(got) == len(research), plan
        for (f, d), (rf, rd) in zip(got, research):
            assert f == rf and d == rd, plan
        assert sum(f for f, _ in got) == pytest.approx(1.0)
