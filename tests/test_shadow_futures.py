"""T1.3 step 3: the second (futures) feed of the shadow runner + the registry feed/feature-set checks. Fake models, fake feed, no network."""
import json

import numpy as np
import pandas as pd
import pytest

import features as F
import registry as R
import shadow as S
import universe as U
from shadow_helpers import FakeModel, T0, candles, make_ctx, make_info
from test_shadow import Env, _art

H = pd.Timedelta(hours=1)
FUT = ['AAAUSDT', 'BBBUSDT', 'CCCUSDT', 'DDDUSDT']
SPOT = ['AAAUSDT', 'BBBUSDT']
FEATS = ['f1', 'f2']


def fut_entry(i, feature_set='fut1', kind='futures'):
    return dict(id=f'fut-2026-11-0{i}-fut1', type='entry', kind=kind, feature_set=feature_set, trained_at=f'2026-11-0{i}', data_window=['a', 'b'],
                universe_hash='h', params={}, thr_policy={'name': 'train_q95'}, wf={'embargo_hours': 48, 'purged': True}, source='test', notes='')


def fut_art(tmp_path, name, **over):
    d = tmp_path / name
    d.mkdir()
    for fn in ('model_L.txt', 'model_S.txt'):
        (d / fn).write_text('x')
    meta = {'thr_L': 0.3, 'thr_S': 0.3, 'features': FEATS + list(F.XS_FEATURES), 'feature_set': 'fut1', 'kind': 'futures', 'min_age_bars': 1000}
    meta.update(over)
    (d / 'meta.json').write_text(json.dumps(meta))
    return str(d)


def fut_frame(symbols=FUT, t=T0, elig=None, trade=None, edges=None, price=50.0):
    rows = []
    for i, s in enumerate(symbols):
        rows.append(dict(f1=0.1 * i, f2=1.0, symbol=s, time=t, close=price, atr=0.5, vol24=2e7, train_elig=True if elig is None else elig[i],
                         trade_ok=True if trade is None else trade[i]))
    return pd.DataFrame(rows)


class Feed:
    """What futfeed.FutFeed.take / data_fn look like to the runner."""

    def __init__(self, result=None, symbols=FUT, **kw):
        self.result = result
        self.symbols, self.kw = symbols, kw
        self.takes, self.data_calls = [], []
        self.candles = {}

    def take(self, t_ms, features):
        self.takes.append((t_ms, tuple(features)))
        if self.result is not None:
            r = self.result() if callable(self.result) else self.result
            if isinstance(r, Exception):
                raise r
            return r
        t = pd.Timestamp(t_ms, unit='ms')
        return {'status': 'ok', 'X': fut_frame(self.symbols, t=t, **self.kw), 'info': make_info(self.symbols), 'coverage': 1.0}

    def data_fn(self, symbols, upto_ms=None):
        self.data_calls.append(list(symbols))
        self.upto = upto_ms
        return {s: self.candles[s] for s in symbols if s in self.candles}


def build(tmp_path, n_fut=1, n_spot=0, **kw):
    env = Env(tmp_path, n_chall=n_spot)
    for i in range(5, 5 + n_fut):
        rid = env.reg.register(fut_entry(i), artifacts=fut_art(tmp_path, f'f{i}'))
        env.ids.append(rid)
        env.fakes[rid] = FakeModel(features=FEATS, **kw)
    return env


def ctx_for(feed, last_closed=T0, **kw):
    ctx, sink = make_ctx(SPOT, last_closed=last_closed, **kw)
    ctx['fut_take'], ctx['fut_data'] = feed.take, feed.data_fn
    return ctx, sink


# ------------------------------------------------------------------------------------------------ registry
def test_a_futures_feature_set_model_is_routed_to_the_futures_feed_and_a_clone_without_one_stays_on_spot(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    rid = reg.register(fut_entry(1), artifacts=fut_art(tmp_path, 'a'))
    assert reg.get(rid)['feed'] == 'futures'
    env = Env(tmp_path / 'e', n_chall=0) if False else None
    clone = dict(fut_entry(2), feature_set='clone')
    d = tmp_path / 'c'
    d.mkdir()
    (d / 'meta.json').write_text(json.dumps({'thr_L': 0.3, 'thr_S': 0.3, 'features': FEATS}))
    assert reg.get(reg.register(clone, artifacts=str(d)))['feed'] == 'spot'


@pytest.mark.parametrize('over,why', [
    ({'feature_set': 'base'}, 'does not match'),
    ({'features': FEATS}, 'xs_'),
    ({'features': 'nope'}, 'xs_'),
    ({'thr_L': 'x'}, 'thr_L'),
    ({'thr_S': float('nan')}, 'thr_S'),
    ({'min_age_bars': 300}, 'min_age_bars'),
])
def test_registry_refuses_a_futures_model_that_the_live_builder_cannot_serve(tmp_path, over, why):
    reg = R.Registry(str(tmp_path / 'reg'))
    with pytest.raises(R.RegistryError, match=why):
        reg.register(fut_entry(1), artifacts=fut_art(tmp_path, 'a', **over))
    assert reg.challengers() == []


def test_registry_refuses_the_futures_feature_set_on_a_spot_entry(tmp_path):
    reg = R.Registry(str(tmp_path / 'reg'))
    with pytest.raises(R.RegistryError, match='kind must be futures'):
        reg.register(fut_entry(1, kind='spot'), artifacts=fut_art(tmp_path, 'a'))


# ------------------------------------------------------------------------------------------------ the futures book
def test_futures_book_trades_the_futures_frame_only_the_trade_tier_with_futures_info_and_caps(tmp_path):
    env = build(tmp_path)
    rid = env.ids[0]
    feed = Feed(trade=[True, True, False, True], elig=[True, True, True, True])
    ctx, _ = ctx_for(feed)
    out = env.runner.run_hour(ctx)
    assert out['books'][rid] == 'ok' and out['status'] == 'ok'
    st = env.state(rid)
    assert sorted(s['symbol'] for s in st['open']) == ['AAAUSDT', 'BBBUSDT', 'DDDUSDT']          # CCC is a training row but not in the 10M$ trade tier
    assert all(s['book'] == rid and s['entry'] == 50.0 for s in st['open'])                      # futures close, not the spot frame's 100
    assert feed.takes == [(int(T0.value // 10**6), tuple(FEATS))]


def test_max_open_and_one_position_per_coin_hold_in_the_futures_book(tmp_path):
    env = build(tmp_path)
    syms = [f'C{i}USDT' for i in range(8)]
    feed = Feed(symbols=syms)
    for h in range(2):
        ctx, _ = ctx_for(feed, last_closed=T0 + h * H)
        env.runner.run_hour(ctx)
    st = env.state(env.ids[0])
    assert len(st['open']) == 5 and len({s['symbol'] for s in st['open']}) == 5


def test_the_spot_baseline_and_spot_challengers_never_see_the_futures_feed(tmp_path):
    env = build(tmp_path, n_fut=1, n_spot=1)
    feed = Feed()
    ctx, _ = ctx_for(feed)
    out = env.runner.run_hour(ctx)
    assert set(out['books']) == {S.CHAMPION, *env.ids}
    spot_id = [i for i in env.ids if env.reg.get(i)['feed'] == 'spot'][0]
    assert {s['entry'] for s in env.state(S.CHAMPION)['open']} == {100.0} or env.state(S.CHAMPION)['open'] == []
    assert {s['symbol'] for s in env.state(spot_id)['open']} <= set(SPOT)
    assert len(feed.takes) == 1                                      # asked once, only for the futures book


def test_futures_books_with_the_same_feature_list_share_one_take(tmp_path):
    env = build(tmp_path, n_fut=3)
    feed = Feed()
    ctx, _ = ctx_for(feed)
    out = env.runner.run_hour(ctx)
    assert all(v == 'ok' for k, v in out['books'].items()) and len(feed.takes) == 1


@pytest.mark.parametrize('res', [{'status': 'not_ready'}, {'status': 'low_coverage', 'coverage': 0.5}, {'status': 'bad_file'},
                                 {'status': 'stale_features'}, RuntimeError('boom')])
def test_a_missing_hour_is_a_gap_never_a_failure_and_never_a_suspension(tmp_path, res):
    env = build(tmp_path)
    rid = env.ids[0]
    feed = Feed(result=res)
    for h in range(6):                                              # more than SHADOW_FAIL_LIMIT consecutive unusable hours
        ctx, _ = ctx_for(feed, last_closed=T0 + h * H)
        out = env.runner.run_hour(ctx)
        assert out['books'][rid].startswith('gap:')
    st = env.state(rid)
    assert st['fails'] == 0 and len(st['gaps']) == 6 and env.reg.get(rid)['status'] == 'challenger' and st['open'] == []
    assert env.state(S.CHAMPION)['last_cycle'] == (T0 + 5 * H).strftime('%Y%m%d%H')           # the baseline kept running


def test_no_futures_feed_at_all_is_a_gap_too(tmp_path):
    env = build(tmp_path)
    ctx, _ = make_ctx(SPOT)                                         # FUTFEED off: bot passes fut_take=None
    ctx['fut_take'] = None
    out = env.runner.run_hour(ctx)
    assert out['books'][env.ids[0]] == 'gap:no_futures_feed' and env.state(env.ids[0])['fails'] == 0


def test_a_frame_for_another_hour_is_a_gap(tmp_path):
    env = build(tmp_path)
    feed = Feed(result=lambda: {'status': 'ok', 'X': fut_frame(t=T0 - H), 'info': make_info(FUT)})
    ctx, _ = ctx_for(feed)
    assert env.runner.run_hour(ctx)['books'][env.ids[0]] == 'gap:time_mismatch'


def test_open_trades_advance_on_futures_candles_even_in_a_gap_hour_and_close_with_net_r(tmp_path):
    env = build(tmp_path)
    rid = env.ids[0]
    feed = Feed(symbols=['AAAUSDT'])
    ctx, _ = ctx_for(feed)
    env.runner.run_hour(ctx)
    sig = env.state(rid)['open'][0]
    assert sig['entry'] == 50.0 and sig['side'] == 'LONG'
    # next hour the feed has NO frame, but the cache has candles that cross the stop
    crash = candles(3, start=T0 + H, path=[50.0, 40.0, 40.0], seed=1)
    feed.candles['AAAUSDT'] = crash
    feed.result = {'status': 'not_ready'}
    ctx2, _ = ctx_for(feed, last_closed=T0 + H)
    out = env.runner.run_hour(ctx2)
    assert out['books'][rid] == 'gap:not_ready'
    st = env.state(rid)
    assert st['open'] == [] and st['closed'][0]['exit'] == 'SL' and st['closed'][0]['net_R'] < st['closed'][0]['realized_R']
    assert feed.data_calls[-1] == ['AAAUSDT']


def test_signal_rate_uses_the_train_row_population_as_denominator(tmp_path):
    env = build(tmp_path)
    rid = env.ids[0]
    feed = Feed(symbols=FUT, elig=[True, True, False, False], trade=[True, False, False, False])
    ctx, _ = ctx_for(feed)
    env.runner.run_hour(ctx)
    cur = env.state(rid)['rate']['cur']
    assert cur['elig'] == 2 and cur['cand'] == 2          # 2 training rows, both above the threshold; the non-training rows are not counted at all


def test_same_cycle_twice_is_idempotent_for_a_futures_book(tmp_path):
    env = build(tmp_path)
    feed = Feed()
    ctx, _ = ctx_for(feed)
    env.runner.run_hour(ctx)
    n = len(env.state(env.ids[0])['open'])
    ctx2, _ = ctx_for(feed)
    out = env.runner.run_hour(ctx2)
    assert out['books'][env.ids[0]] == 'idempotent' and len(env.state(env.ids[0])['open']) == n


def test_live_shadow_baseline_state_is_identical_with_and_without_a_futures_book(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    a = build(tmp_path / 'a', n_fut=1)
    b = Env(tmp_path / 'b', n_chall=0)
    for h in range(4):
        ca, _ = ctx_for(Feed(), last_closed=T0 + h * H)
        cb, _ = make_ctx(SPOT, last_closed=T0 + h * H)
        a.runner.run_hour(ca)
        b.runner.run_hour(cb)
    sa, sb = a.state(S.CHAMPION), b.state(S.CHAMPION)
    for k in ('open', 'closed', 'gaps', 'fails', 'last_cycle'):
        assert sa[k] == sb[k], k


def test_a_raising_futures_model_fails_only_its_own_book(tmp_path):
    env = build(tmp_path, n_fut=2)
    env.fakes[env.ids[1]] = FakeModel(features=FEATS, raises=RuntimeError('model bug'))
    ctx, _ = ctx_for(Feed())
    out = env.runner.run_hour(ctx)
    assert out['books'][env.ids[0]] == 'ok' and out['books'][env.ids[1]].startswith('fail:') and out['books'][S.CHAMPION] == 'ok'


def test_the_runner_bounds_the_futures_candles_at_the_decision_hour(tmp_path):
    env = build(tmp_path)
    feed = Feed(symbols=['AAAUSDT'])
    ctx, _ = ctx_for(feed)
    env.runner.run_hour(ctx)
    ctx2, _ = ctx_for(feed, last_closed=T0 + H)
    env.runner.run_hour(ctx2)
    assert feed.upto == int((T0 + H).value // 10**6)
