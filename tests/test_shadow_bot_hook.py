"""T1.2: the ONE call in bot.run_cycle. After all live work, outside trades.LOCK, never raises into the cycle, off by default."""
import ast
import os

import pandas as pd
import pytest

import bot
import config

BOT_SRC = open(bot.__file__, encoding='utf-8').read()


def _run_cycle_fn():
    tree = ast.parse(BOT_SRC)
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run_cycle')


def test_shadow_flags_default_off_and_budget_is_bounded():
    assert config.SHADOW_ENABLED is False
    assert config.SHADOW_MAX_CHALLENGERS == 3 and 0 < config.SHADOW_BUDGET_S <= 60 and config.SHADOW_FAIL_LIMIT == 3
    assert config.SHADOW_COST_FRAC == 0.0008


def test_run_cycle_calls_the_shadow_hook_exactly_once_as_the_last_statement_outside_any_lock():
    fn = _run_cycle_fn()
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == '_run_shadow_hour']
    assert len(calls) == 1
    last = fn.body[-1]
    assert isinstance(last, ast.Expr) and isinstance(last.value, ast.Call) and last.value.func.id == '_run_shadow_hour'
    # not inside a `with trades.LOCK:` block, and no other shadow reference in run_cycle
    for w in [n for n in ast.walk(fn) if isinstance(n, ast.With)]:
        assert not any(isinstance(c, ast.Call) and getattr(c.func, 'id', '') == '_run_shadow_hour' for c in ast.walk(w))
    assert 'shadow.' not in ast.get_source_segment(BOT_SRC, fn)


def test_hook_is_a_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False)
    import shadow
    called = []
    monkeypatch.setattr(shadow, 'run_hour', lambda ctx: called.append(ctx))
    bot._run_shadow_hour(pd.DataFrame(), {}, {}, pd.Timestamp('2026-03-01'), False, False, '2026030100')
    assert called == []


def test_hook_swallows_everything_the_runner_raises(monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    import shadow
    monkeypatch.setattr(shadow, 'run_hour', lambda ctx: (_ for _ in ()).throw(RuntimeError('boom')))
    bot._run_shadow_hour(pd.DataFrame(), {}, {}, pd.Timestamp('2026-03-01'), False, False, '2026030100')      # must not raise


def test_hook_builds_a_read_only_ctx_with_the_alert_function_and_the_live_max_open(monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    import shadow
    seen = {}
    monkeypatch.setattr(shadow, 'run_hour', lambda ctx: seen.update(ctx))
    X = pd.DataFrame({'symbol': ['AAAUSDT'], 'f': [1.0]})
    data = {'AAAUSDT': pd.DataFrame({'time': [1]})}
    bot._run_shadow_hour(X, data, {'AAAUSDT': {}}, pd.Timestamp('2026-03-01'), True, False, '2026030100')
    assert seen['cycle_id'] == '2026030100' and seen['stale'] is True and seen['blocked'] is False and seen['max_open'] == config.MAX_OPEN
    assert seen['X'] is not X and seen['data'] is not data and callable(seen['alert_fn'])        # copies, never the live objects


def test_alert_function_sends_only_labelled_text_without_buttons(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, *a, **k: sent.append((text, a, k)) or 1)
    bot._shadow_alert('🧪 ظل | x: test')
    assert sent == [('🧪 ظل | x: test', (), {})]
    bot._shadow_alert('no label')
    assert sent[-1][0].startswith('🧪 ظل | ')


def test_live_cycle_survives_a_shadow_module_that_is_broken(monkeypatch):
    """Even if `import shadow` itself fails, the hook must not raise into run_cycle."""
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    import sys
    monkeypatch.setitem(sys.modules, 'shadow', None)           # makes `import shadow` raise ImportError
    bot._run_shadow_hour(pd.DataFrame(), {}, {}, pd.Timestamp('2026-03-01'), False, False, '2026030100')
