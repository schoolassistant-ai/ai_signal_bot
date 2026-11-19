"""T1.2: shadow runner (shadow.py). Isolation, hard budget, hypothetical book == bot-layer rules, idempotency, cost model,
signal-rate monitor, one labelled health message per challenger per day. No network; fake models."""
import ast
import copy
import hashlib
import json
import os
import threading
import time

import numpy as np
import pandas as pd
import pytest

import config
import registry as R
import shadow as S
import trades
from shadow_helpers import FakeModel, T0, candles, make_ctx, make_info, make_X

H = pd.Timedelta(hours=1)


def _art(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    for fn in ('model_L.txt', 'model_S.txt'):
        (d / fn).write_text('x')
    (d / 'meta.json').write_text(json.dumps({'thr_L': 0.3, 'thr_S': 0.3, 'features': ['f1', 'f2']}))
    return str(d)


def _entry(i):
    return dict(id=f'fut-2026-11-0{i}-fut1', type='entry', kind='futures', feature_set='fut1', trained_at=f'2026-11-0{i}',
                data_window=['a', 'b'], universe_hash='h', params={}, thr_policy={'name': 'calib30'},
                wf={'embargo_hours': 48, 'purged': True}, source='test', notes='')


class Env:
    """registry + runner in a tmp dir, with fake models keyed by registry id."""

    def __init__(self, tmp_path, n_chall=0, **runner_kw):
        self.tmp = tmp_path
        self.reg = R.Registry(str(tmp_path / 'reg'))
        self.fakes = {}
        self.ids = []
        for i in range(1, n_chall + 1):
            rid = self.reg.register(_entry(i), artifacts=_art(tmp_path, f'a{i}'))
            self.ids.append(rid)
            self.fakes[rid] = FakeModel()
        self.root = str(tmp_path / 'shadow')
        self.runner_kw = dict(budget_s=5.0, fail_limit=3, max_rss_mb=0)
        self.runner_kw.update(runner_kw)
        self.runner = self.new_runner()

    def new_runner(self):
        return S.Runner(self.reg, root=self.root, model_loader=lambda entry, d: self.fakes[entry['id']], **self.runner_kw)

    def state(self, book):
        return json.load(open(os.path.join(self.root, book, 'state.json')))


SYMS = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT']


# ------------------------------------------------------------------ the module never reaches the live side
def test_shadow_imports_no_telegram_execution_bot():
    tree = ast.parse(open(os.path.join(os.path.dirname(S.__file__), 'shadow.py'), encoding='utf-8').read())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split('.')[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split('.')[0])
    forbidden = {'telegram', 'execution', 'bot', 'binance', 'binance_execution', 'binance_live_execution', 'binance_account',
                 'account_sync', 'requests', 'urllib', 'http', 'socket', 'subprocess', 'journal', 'research'}
    assert not (mods & forbidden), mods & forbidden
    src = open(S.__file__, encoding='utf-8').read()
    assert 'STATE' not in src.replace('SHADOW_STATE', '') and 'trades.LOCK' not in src and 'trades.save' not in src


def test_registry_module_is_pure_data():
    tree = ast.parse(open(R.__file__, encoding='utf-8').read())
    mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not (mods & {'bot', 'telegram', 'execution', 'requests', 'trades', 'binance'})


def test_run_hour_works_while_trades_lock_is_held_and_never_takes_it(tmp_path):
    env = Env(tmp_path, 1, budget_s=2.0)
    ctx, _ = make_ctx(SYMS)
    with trades.LOCK:                                   # the live thread sits inside trades.LOCK: shadow must not need it
        out = env.runner.run_hour(ctx)
    assert out['status'] == 'ok'


def test_ctx_inputs_are_not_mutated(tmp_path):
    env = Env(tmp_path, 1)
    ctx, _ = make_ctx(SYMS)
    X0, data0 = ctx['X'].copy(), {k: v.copy() for k, v in ctx['data'].items()}
    env.runner.run_hour(ctx)
    pd.testing.assert_frame_equal(ctx['X'], X0)
    for k in data0:
        pd.testing.assert_frame_equal(ctx['data'][k], data0[k])


# ------------------------------------------------------------------ the hypothetical book
def test_baseline_book_signals_follow_the_live_rules_caps_and_rank(tmp_path):
    env = Env(tmp_path, 0)
    syms = [f'C{i}USDT' for i in range(8)]
    X = make_X(syms, edges=[0.05, 0.9, -0.1, 0.5, 0.3, 0.7, 0.2, 0.6])         # 7 candidates (edge > 0), the 3rd has none
    ctx, _ = make_ctx(syms, X=X, max_open=5)
    env.runner.run_hour(ctx)
    st = env.state('champion')
    got = [s['symbol'] for s in st['open']]
    assert got == ['C1USDT', 'C5USDT', 'C7USDT', 'C3USDT', 'C4USDT']          # best 5 by edge, MAX_OPEN cap inside the book
    sig = open(os.path.join(env.root, 'champion', 'signals.jsonl')).read().splitlines()
    rec = [json.loads(x) for x in sig]
    assert [r['symbol'] for r in rec] == got and rec[0]['rank'] == 1 and rec[0]['cycle_id'] == ctx['cycle_id']
    assert set(rec[0]) >= {'symbol', 'side', 'edge', 'thr', 'rank', 'cycle_id', 'book'}


def test_one_position_per_coin_and_candidates_without_atr_are_skipped(tmp_path):
    env = Env(tmp_path, 0)
    X = make_X(SYMS)
    X.loc[1, 'atr'] = 0.0
    X.loc[2, 'atr'] = np.nan
    ctx, _ = make_ctx(SYMS, X=X)
    env.runner.run_hour(ctx)
    assert [s['symbol'] for s in env.state('champion')['open']] == ['AAAUSDT']
    ctx2, _ = make_ctx(SYMS, last_closed=T0 + H, X=make_X(SYMS, last_closed=T0 + H))
    ctx2['data'] = {s: candles(111, start=T0 + H - pd.Timedelta(hours=110), seed=i) for i, s in enumerate(SYMS)}
    env.runner.run_hour(ctx2)
    assert sorted(s['symbol'] for s in env.state('champion')['open']) == ['AAAUSDT', 'BBBUSDT', 'CCCUSDT']
    assert len({s['symbol'] for s in env.state('champion')['open']}) == len(env.state('champion')['open'])


def test_stale_or_blocked_cycle_opens_nothing_but_still_advances_open_trades(tmp_path):
    env = Env(tmp_path, 0)
    ctx, _ = make_ctx(SYMS[:1])
    env.runner.run_hour(ctx)
    assert len(env.state('champion')['open']) == 1
    ctx2, _ = make_ctx(SYMS, last_closed=T0 + H, stale=True)
    ctx2['data'] = {s: candles(111, start=T0 + H - pd.Timedelta(hours=110), seed=i) for i, s in enumerate(SYMS)}
    env.runner.run_hour(ctx2)
    st = env.state('champion')
    assert [s['symbol'] for s in st['open']] == ['AAAUSDT'] and st['open'][0]['bars'] >= 1
    ctx3, _ = make_ctx(SYMS, last_closed=T0 + 2 * H, blocked=True)
    ctx3['data'] = {s: candles(112, start=T0 + 2 * H - pd.Timedelta(hours=111), seed=i) for i, s in enumerate(SYMS)}
    env.runner.run_hour(ctx3)
    assert len(env.state('champion')['open']) == 1


@pytest.mark.parametrize('seed', range(6))
def test_shadow_book_outcome_equals_trades_update_on_the_same_candles(tmp_path, seed):
    """The hypothetical trade is tracked with the literal bot-layer code: same candles -> same SL/TP/48 h result."""
    env = Env(tmp_path, 0)
    n_hist, n_fwd = 110, 60
    rng = np.random.default_rng(seed)
    path = 100 + np.cumsum(rng.normal(0, 1.2, n_hist + n_fwd))
    full = candles(n_hist + n_fwd, start=T0 - pd.Timedelta(hours=n_hist - 1), path=path)
    # the reference: new_signal at T0 on the close of the T0 candle, then trades.update on all later bars at once
    entry_close = float(full.close.iloc[n_hist - 1])
    ref = trades.new_signal('AAAUSDT', 'AAA', 0.01, 'LONG', T0.to_pydatetime(), entry_close, 1.0, 0.3, 'AAAUSDT', 5.0, 0.001, 1, 'x')
    trades.update(ref, full)
    # the shadow: one run_hour per closed bar
    for k in range(n_fwd):
        lc = T0 + k * H
        frame = full[full.time <= lc].reset_index(drop=True)
        X = make_X(['AAAUSDT'], close=float(frame.close.iloc[-1]), last_closed=lc) if k == 0 else make_X(['AAAUSDT'], pL=0.0, last_closed=lc)
        ctx, _ = make_ctx(['AAAUSDT'], last_closed=lc, X=X, data={'AAAUSDT': frame})
        env.runner.run_hour(ctx)
    st = env.state('champion')
    assert not st['open'] and len(st['closed']) == 1
    got = st['closed'][0]
    assert got['exit'] == ref['exit'] and got['bars'] == ref['bars'] and got['hits'] == ref['hits']
    assert got['realized_R'] == pytest.approx(ref['realized_R'])


def test_cost_model_is_one_function_net_r_is_realized_minus_cost_over_risk(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_COST_FRAC', 0.0008, raising=False)
    sig = trades.new_signal('AAAUSDT', 'AAA', 0.01, 'LONG', T0.to_pydatetime(), 100.0, 1.0, 0.3, 'AAAUSDT', 5.0, 0.001, 1, 'x')
    sig['realized_R'] = 1.0
    risk_frac = abs(sig['entry'] - sig['sl']) / sig['entry']                      # 2 ATR / entry = 0.02
    assert S.cost_r(sig) == pytest.approx(0.0008 / risk_frac)
    assert S.net_r(sig) == pytest.approx(1.0 - 0.0008 / risk_frac)
    monkeypatch.setattr(config, 'SHADOW_COST_FRAC', 0.0, raising=False)
    assert S.net_r(sig) == pytest.approx(1.0)


def test_closed_trades_carry_cost_and_net_r_for_every_book(tmp_path):
    env = Env(tmp_path, 1)
    n = 90
    down = candles(n + 60, start=T0 - pd.Timedelta(hours=n - 1), path=np.r_[np.full(n, 100.0), 100 - np.arange(1, 61) * 1.5])
    for k in range(60):
        lc = T0 + k * H
        frame = down[down.time <= lc].reset_index(drop=True)
        ctx, _ = make_ctx(['AAAUSDT'], last_closed=lc, X=make_X(['AAAUSDT'], last_closed=lc, pL=0.6 if k == 0 else 0.0),
                          data={'AAAUSDT': frame})
        env.runner.run_hour(ctx)
        env.fakes[env.ids[0]]._pL = 0.0                                          # enter once, then stay out
    for book in ('champion', env.ids[0]):
        c = env.state(book)['closed']
        assert len(c) == 1 and c[0]['exit'] == 'SL'
        assert c[0]['cost_R'] == pytest.approx(S.cost_r(c[0])) and c[0]['net_R'] == pytest.approx(c[0]['realized_R'] - c[0]['cost_R'])


# ------------------------------------------------------------------ idempotency, gaps, restart
def test_same_cycle_twice_never_duplicates_a_signal(tmp_path):
    env = Env(tmp_path, 1)
    ctx, _ = make_ctx(SYMS)
    env.runner.run_hour(ctx)
    out = env.runner.run_hour(ctx)
    assert set(out['books'].values()) == {'idempotent'}
    for book in ('champion', env.ids[0]):
        assert len(env.state(book)['open']) == 3
        assert len(open(os.path.join(env.root, book, 'signals.jsonl')).read().splitlines()) == 3


def test_restart_mid_hour_after_state_save_does_not_duplicate_the_signal_log(tmp_path, monkeypatch):
    env = Env(tmp_path, 0)
    ctx, _ = make_ctx(SYMS)
    real = S._append_lines
    monkeypatch.setattr(S, '_append_lines', lambda *a, **k: (_ for _ in ()).throw(OSError('killed before the log flush')))
    env.runner.run_hour(ctx)                                    # state saved (log_pending kept), jsonl flush failed -> counted as a failure
    monkeypatch.setattr(S, '_append_lines', real)
    env2 = env.new_runner()                                      # "restart"
    ctx2, _ = make_ctx(SYMS, last_closed=T0 + H)
    ctx2['data'] = {s: candles(111, start=T0 + H - pd.Timedelta(hours=110), seed=i) for i, s in enumerate(SYMS)}
    env2.run_hour(ctx2)
    ids = [json.loads(x)['id'] for x in open(os.path.join(env.root, 'champion', 'signals.jsonl')).read().splitlines()]
    assert len(ids) == len(set(ids)) == 3


def test_hours_missed_while_down_are_a_recorded_gap_not_backfilled(tmp_path):
    env = Env(tmp_path, 0)
    ctx, _ = make_ctx(SYMS[:1])
    env.runner.run_hour(ctx)
    later = T0 + 5 * H
    ctx2, _ = make_ctx(SYMS, last_closed=later)
    ctx2['data'] = {s: candles(115, start=later - pd.Timedelta(hours=114), seed=i) for i, s in enumerate(SYMS)}
    env.runner.run_hour(ctx2)
    st = env.state('champion')
    assert any(g['reason'] == 'missed_hours' and g['hours'] == 4 for g in st['gaps'])
    rec = [json.loads(x) for x in open(os.path.join(env.root, 'champion', 'signals.jsonl')).read().splitlines()]
    assert {r['cycle_id'] for r in rec} == {T0.strftime('%Y%m%d%H'), later.strftime('%Y%m%d%H')}


def test_open_hypothetical_trades_keep_resolving_after_a_restart(tmp_path):
    env = Env(tmp_path, 0)
    ctx, _ = make_ctx(SYMS[:1])
    env.runner.run_hour(ctx)
    env2 = env.new_runner()
    lc = T0 + 60 * H
    ctx2, _ = make_ctx(SYMS[:1], last_closed=lc, X=make_X(SYMS[:1], pL=0.0, last_closed=lc))
    ctx2['data'] = {'AAAUSDT': candles(170, start=lc - pd.Timedelta(hours=169), seed=0)}
    env2.run_hour(ctx2)
    st = env.state('champion')
    assert not st['open'] and len(st['closed']) == 1 and st['closed'][0]['exit'] in ('SL', 'TP3', 'TIME')


# ------------------------------------------------------------------ isolation: failures never leak
def test_raising_challenger_does_not_affect_the_others_or_the_baseline(tmp_path):
    env = Env(tmp_path, 3)
    env.fakes[env.ids[1]] = FakeModel(raises=RuntimeError('boom'))
    ctx, _ = make_ctx(SYMS)
    out = env.runner.run_hour(ctx)
    assert out['books']['champion'] == 'ok' and out['books'][env.ids[0]] == 'ok' and out['books'][env.ids[2]] == 'ok'
    assert out['books'][env.ids[1]].startswith('fail')
    assert len(env.state(env.ids[0])['open']) == 3 and len(env.state(env.ids[2])['open']) == 3
    assert env.state(env.ids[1])['fails'] == 1 and env.state(env.ids[1])['open'] == []


@pytest.mark.parametrize('bad', ['nan', 'inf', 'short', 'missing_feature', 'garbage_type'])
def test_bad_model_outputs_are_failures_not_signals(tmp_path, bad):
    env = Env(tmp_path, 1)
    rid = env.ids[0]
    if bad == 'nan':
        env.fakes[rid] = FakeModel(fn=lambda X: (np.full(len(X), np.nan), np.zeros(len(X))))
    elif bad == 'inf':
        env.fakes[rid] = FakeModel(fn=lambda X: (np.full(len(X), np.inf), np.zeros(len(X))))
    elif bad == 'short':
        env.fakes[rid] = FakeModel(fn=lambda X: (np.zeros(1), np.zeros(1)))
    elif bad == 'missing_feature':
        env.fakes[rid] = FakeModel(features=('f1', 'nope'))
    else:
        env.fakes[rid] = FakeModel(fn=lambda X: 'not arrays')
    ctx, _ = make_ctx(SYMS)
    out = env.runner.run_hour(ctx)
    assert out['books'][rid].startswith('fail') and env.state(rid)['open'] == []
    assert out['books']['champion'] == 'ok'


def test_shadow_run_leaves_live_state_and_files_byte_identical(tmp_path):
    state_path = trades.PATH
    trades.save({'open': [], 'closed': [], 'marker': 1})
    before_file = hashlib.sha256(open(state_path, 'rb').read()).hexdigest()
    env = Env(tmp_path, 3)
    env.fakes[env.ids[0]] = FakeModel(raises=RuntimeError('boom'))
    env.fakes[env.ids[1]] = FakeModel(fn=lambda X: (np.full(len(X), np.nan), np.zeros(len(X))))
    ctx, _ = make_ctx(SYMS)
    env.runner.run_hour(ctx)
    assert hashlib.sha256(open(state_path, 'rb').read()).hexdigest() == before_file
    assert not os.path.exists(state_path + '.tmp')


def test_corrupt_challenger_state_is_quarantined_and_only_that_book_restarts_empty(tmp_path):
    env = Env(tmp_path, 2)
    ctx, _ = make_ctx(SYMS)
    env.runner.run_hour(ctx)
    bad = os.path.join(env.root, env.ids[0], 'state.json')
    open(bad, 'w').write('{garbage')
    ctx2, _ = make_ctx(SYMS, last_closed=T0 + H)
    ctx2['data'] = {s: candles(111, start=T0 + H - pd.Timedelta(hours=110), seed=i) for i, s in enumerate(SYMS)}
    out = env.runner.run_hour(ctx2)
    assert any(f.startswith('state.json.corrupt-') for f in os.listdir(os.path.join(env.root, env.ids[0])))
    st = env.state(env.ids[0])
    assert any(g['reason'] == 'state_corrupt' for g in st['gaps']) and len(st['open']) == 3
    assert out['books'][env.ids[1]] == 'ok' and len(env.state(env.ids[1])['open']) == 3 and len(env.state('champion')['open']) == 3


# ------------------------------------------------------------------ budget (hard) and RSS
def test_slow_challenger_cannot_hold_the_live_cycle_beyond_the_budget(tmp_path):
    env = Env(tmp_path, 1, budget_s=0.3)
    env.fakes[env.ids[0]] = FakeModel(sleep=1.5)
    ctx, _ = make_ctx(SYMS)
    t0 = time.monotonic()
    out = env.runner.run_hour(ctx)
    took = time.monotonic() - t0
    assert out['status'] == 'timeout' and took < 1.0, took
    assert out['books'].get('champion') == 'ok'                                  # the baseline ran first and finished
    # the next hour while the abandoned worker is still alive: skipped, never a second worker, never a hang
    ctx2, _ = make_ctx(SYMS, last_closed=T0 + H)
    t1 = time.monotonic()
    assert env.runner.run_hour(ctx2)['status'] == 'busy' and time.monotonic() - t1 < 0.2
    env.runner.join(5)                                                          # worker finishes its predict, sees the abort flag
    st = env.state(env.ids[0])
    assert st['fails'] == 1 and any(g['reason'] == 'budget' for g in st['gaps']) and st['open'] == []     # nothing persisted from the aborted hour
    ctx3, _ = make_ctx(SYMS, last_closed=T0 + 2 * H)
    ctx3['data'] = {s: candles(112, start=T0 + 2 * H - pd.Timedelta(hours=111), seed=i) for i, s in enumerate(SYMS)}
    env.fakes[env.ids[0]] = FakeModel()
    env.runner._models.clear()
    assert env.runner.run_hour(ctx3)['status'] == 'ok'


def test_rss_over_cap_abandons_the_hour_as_a_gap(tmp_path):
    env = Env(tmp_path, 1, max_rss_mb=500, rss_fn=lambda: 900.0)
    ctx, _ = make_ctx(SYMS)
    out = env.runner.run_hour(ctx)
    assert out['books'][env.ids[0]].startswith('fail') and any(g['reason'] == 'rss' for g in env.state(env.ids[0])['gaps'])


def test_rss_unavailable_does_not_block(tmp_path):
    env = Env(tmp_path, 1, max_rss_mb=500, rss_fn=lambda: None)
    ctx, _ = make_ctx(SYMS)
    assert env.runner.run_hour(ctx)['books'][env.ids[0]] == 'ok'


# ------------------------------------------------------------------ failure counter, suspension, health message
def test_three_consecutive_failures_suspend_and_send_one_labelled_message(tmp_path):
    env = Env(tmp_path, 1)
    rid = env.ids[0]
    env.fakes[rid] = FakeModel(raises=RuntimeError('boom'))
    sink = []
    for k in range(4):
        lc = T0 + k * H
        ctx, _ = make_ctx(SYMS, last_closed=lc, alerts=sink)
        ctx['data'] = {s: candles(110 + k, start=lc - pd.Timedelta(hours=109 + k), seed=i) for i, s in enumerate(SYMS)}
        env.runner.run_hour(ctx)
    assert env.reg.get(rid)['status'] == 'suspended'
    assert env.fakes[rid].calls == 3                                             # a suspended challenger is no longer run
    assert sink == [f'🧪 ظل | {rid}: اتوقف تلقائي بعد 3 مرات فشل ورا بعض. مفيش أي تأثير على التداول الحقيقي.']


def test_a_success_resets_the_consecutive_failure_counter(tmp_path):
    env = Env(tmp_path, 1)
    rid = env.ids[0]
    seq = [True, True, False, True, True, False, True]
    for k, bad in enumerate(seq):
        env.fakes[rid] = FakeModel(raises=RuntimeError('boom')) if bad else FakeModel()
        env.runner._models.clear()                                                # the runner caches the loaded model per id
        lc = T0 + k * H
        ctx, _ = make_ctx(SYMS, last_closed=lc)
        ctx['data'] = {s: candles(110 + k, start=lc - pd.Timedelta(hours=109 + k), seed=i) for i, s in enumerate(SYMS)}
        env.runner.run_hour(ctx)
    assert env.reg.get(rid)['status'] == 'challenger' and env.state(rid)['fails'] == 1          # the last hour of the sequence failed: 1, not 3


def test_at_most_one_health_message_per_book_per_day(tmp_path):
    env = Env(tmp_path, 1)
    st_alerts = []
    ts = pd.Timestamp('2026-03-01 08:00:00')
    for k in range(3):
        env.runner._alert(env.ids[0], 'x', f'🧪 ظل | m{k}', st_alerts.append, ts + k * H)
    assert st_alerts == ['🧪 ظل | m0']
    env.runner._alert(env.ids[0], 'x', '🧪 ظل | next day', st_alerts.append, ts + pd.Timedelta(days=1))
    assert st_alerts == ['🧪 ظل | m0', '🧪 ظل | next day']
    env.runner._alert('champion', 'x', '🧪 ظل | other book', st_alerts.append, ts)       # the cap is per book
    assert st_alerts[-1] == '🧪 ظل | other book'
    assert env.state(env.ids[0])['suppressed'] == 2


def test_health_messages_always_carry_the_shadow_label(tmp_path):
    env = Env(tmp_path, 1)
    sent = []
    env.runner._alert(env.ids[0], 'x', 'plain text without a label', sent.append, T0)
    assert sent and sent[0].startswith('🧪 ظل | ')


def test_failing_alert_function_never_raises_into_the_runner(tmp_path):
    env = Env(tmp_path, 1)
    env.runner._alert(env.ids[0], 'x', '🧪 ظل | m', lambda t: (_ for _ in ()).throw(OSError('telegram down')), T0)


# ------------------------------------------------------------------ signal-rate monitor
def _feed(state, days, rate, start='2026-03-01', cycles=24, elig=100):
    ev = []
    t = pd.Timestamp(start)
    for d in range(days):
        for hh in range(cycles):
            e = S.rate_observe(state, t + pd.Timedelta(days=d, hours=hh), int(round(rate * elig)), elig, 0.025, 0.10, 3, 12)
            if e:
                ev.append((d, e))
    return ev


def test_rate_monitor_in_band_never_fires():
    assert _feed({}, 10, 0.05) == []


def test_rate_monitor_fires_once_after_three_consecutive_judged_days_outside_the_band():
    st = {}
    ev = _feed(st, 7, 0.15)
    assert ev == [(4, 'drift')]                       # the window needs >= 48 scored hours (2 days) before it is judged; then 3 judged days in a row


def test_rate_monitor_low_side_and_not_enough_judged_days():
    assert _feed({}, 4, 0.01) == []
    assert _feed({}, 5, 0.01) == [(4, 'drift')]


def test_rate_monitor_rearms_after_the_window_is_back_in_band():
    st = {}
    ev = _feed(st, 6, 0.15)
    ev += [(d + 6, e) for d, e in _feed(st, 9, 0.05, start='2026-03-07')]
    ev += [(d + 15, e) for d, e in _feed(st, 9, 0.15, start='2026-03-16')]
    assert [e for _, e in ev] == ['drift', 'recovered', 'drift']


def test_rate_monitor_ignores_days_with_too_few_cycles():
    st = {}
    ev = _feed(st, 6, 0.15, cycles=5)                                            # restarts / outages: partial days are unknown
    assert ev == [] and st.get('win') is None


def _burst_feed(state, days, burst_every=3, burst_hours=4, elig=100):
    """A regime-timing book: `burst_hours` hours at 100 % of the eligible coins on one day out of `burst_every`, 0 % otherwise."""
    ev = []
    t = pd.Timestamp('2026-03-01')
    for d in range(days):
        for hh in range(24):
            hot = d % burst_every == 0 and hh < burst_hours
            e = S.rate_observe(state, t + pd.Timedelta(days=d, hours=hh), elig if hot else 0, elig, 0.025, 0.10, 3, 12)
            if e:
                ev.append((d, e))
    return ev


def test_a_bursty_regime_timing_model_with_a_normal_mean_is_not_flagged_and_the_burst_share_is_recorded():
    st = {}
    assert _burst_feed(st, 14) == []                                             # the OLD daily band would have flagged every day (16.7 % on burst days, 0 % between)
    assert abs(st['last_rate'] - 4 / 72) < 0.02
    assert 0.04 < st['burst_share'] < 0.09                                       # ~ 4 burst hours in 72


def test_the_window_is_seven_calendar_days_an_outage_does_not_stretch_it():
    st = {}
    t = pd.Timestamp('2026-03-01')
    for d in (0, 1, 2):                                                          # three good days at 5 %
        for hh in range(24):
            S.rate_observe(st, t + pd.Timedelta(days=d, hours=hh), 5, 100, 0.025, 0.10, 3, 12)
    for d in (20, 21):                                                           # ... then a 17-day outage and two days at 20 %
        for hh in range(24):
            S.rate_observe(st, t + pd.Timedelta(days=d, hours=hh), 20, 100, 0.025, 0.10, 3, 12)
    S.rate_observe(st, t + pd.Timedelta(days=22), 20, 100, 0.025, 0.10, 3, 12)    # day 21 is finalised
    assert [w[0] for w in st['win']] == ['2026-03-21', '2026-03-22']             # the March 1-3 days aged out of the 7-calendar-day window
    assert abs(st['last_rate'] - 0.20) < 1e-9


def test_the_mean_over_the_window_is_what_is_judged_a_constantly_hot_book_still_drifts():
    st = {}
    assert [e for _, e in _burst_feed(st, 12, burst_every=1, burst_hours=24)] == ['drift']


def test_drift_event_sets_the_registry_flag_and_alerts_once(tmp_path):
    env = Env(tmp_path, 1)
    rid = env.ids[0]
    env.fakes[rid] = FakeModel(pL=0.9)                                           # edge > 0 on every coin-hour: rate 100% (way over the band)
    sink = []
    lc0 = T0
    for k in range(24 * 4 + 1):
        lc = lc0 + k * H
        ctx, _ = make_ctx(SYMS[:1], last_closed=lc, alerts=sink)
        ctx['data'] = {SYMS[0]: candles(110, start=lc - pd.Timedelta(hours=109))}
        env.runner.run_hour(ctx)
    assert env.reg.get(rid)['flags']['drift'] is True
    msgs = [m for m in sink if 'برّه النطاق' in m]
    assert len(msgs) >= 1 and all(m.startswith('🧪 ظل | ') for m in msgs)
    assert len([m for m in msgs if rid in m]) == 1                              # one per challenger per day


def test_drift_message_text_for_the_champion_and_for_a_challenger():
    assert S.drift_text('champion', 0.153, 0.025, 0.10, 3) == '🧪 ظل | الموديل الحالي: معدل الإشارات (متوسط 7 أيام) 15.3% برّه النطاق (2.5%–10.0%) من 3 أيام ورا بعض. للمراقبة بس.'
    assert S.drift_text('champion', 0.153, 0.025, 0.10, 3, 0.42) == '🧪 ظل | الموديل الحالي: معدل الإشارات (متوسط 7 أيام) 15.3% برّه النطاق (2.5%–10.0%) من 3 أيام ورا بعض. ساعات الاندفاع (أكتر من 50% من العملات): 42%. للمراقبة بس.'
    assert S.drift_text('fut-x', 0.01, 0.025, 0.10, 3) == '🧪 ظل | fut-x: معدل الإشارات (متوسط 7 أيام) 1.0% برّه النطاق (2.5%–10.0%) من 3 أيام ورا بعض. للمراقبة بس.'


# ------------------------------------------------------------------ flag, limits, registry interplay
def test_module_run_hour_is_a_noop_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', False, raising=False)
    monkeypatch.setattr(S, '_RUNNER', None)
    ctx, sink = make_ctx(SYMS)
    before = set(os.listdir(config.DATA_DIR))
    assert S.run_hour(ctx) == {'status': 'disabled'}
    assert set(os.listdir(config.DATA_DIR)) == before and sink == []


def test_module_run_hour_never_raises_even_on_garbage_ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True, raising=False)
    monkeypatch.setattr(S, '_RUNNER', S.Runner(R.Registry(str(tmp_path / 'reg')), root=str(tmp_path / 'shadow'), budget_s=1.0, fail_limit=3, max_rss_mb=0))
    for bad in (None, {}, {'X': 1}, {'cycle_id': 'x', 'X': 'nope', 'data': None}):
        out = S.run_hour(bad)
        assert out['status'] in ('error', 'ok', 'disabled')


def test_three_challengers_plus_baseline_all_run_and_a_suspended_one_is_skipped(tmp_path):
    env = Env(tmp_path, 3)
    ctx, _ = make_ctx(SYMS)
    out = env.runner.run_hour(ctx)
    assert set(out['books']) == {'champion', *env.ids}
    env.reg.set_status(env.ids[2], 'suspended', by='runner')
    lc = T0 + H
    ctx2, _ = make_ctx(SYMS, last_closed=lc)
    ctx2['data'] = {s: candles(111, start=lc - pd.Timedelta(hours=110), seed=i) for i, s in enumerate(SYMS)}
    out2 = env.runner.run_hour(ctx2)
    assert set(out2['books']) == {'champion', env.ids[0], env.ids[1]}


def test_book_stats_summary(tmp_path):
    env = Env(tmp_path, 0)
    st = {'closed': [{'realized_R': 1.0, 'net_R': 0.9}, {'realized_R': -1.0, 'net_R': -1.1}, {'realized_R': 0.5, 'net_R': 0.45}], 'open': [1]}
    s = S.book_stats(st)
    assert s['n'] == 3 and s['open'] == 1 and s['mean_R'] == pytest.approx(0.5 / 3) and s['mean_net_R'] == pytest.approx(0.25 / 3)
    assert S.book_stats({'closed': [], 'open': []})['n'] == 0
