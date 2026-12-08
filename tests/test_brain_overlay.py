"""A48: frozen brain winners scored in shadow on the champion's own shadow trades. Validation, capture, filter / size overlay with Ahmed's limits,
the /shadow block, the shadow hook (flag off by default, champion book unchanged), read-only module. No network."""
import ast
import inspect
import json

import numpy as np
import pandas as pd
import pytest

import brain_overlay as BO
import config

FEATS = {'atrp', 'ret24', 'hour', 'dow', 'btc_ret24'}


def _w(rule, wid='W-1'):
    return {'schema': 1, 'kind': 'brain-winner', 'id': wid, 'month': '2026-12', 'family': 'F-FILTER', 'prereg_sha256': 'x', 'rule': rule}


FILTER = {'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>=', 'v': 0.03}]}
SIZE = {'kind': 'size', 'rules': [{'when': [{'f': 'side', 'op': '==', 'v': 1}], 'mult': 1.429}, {'when': [{'f': 'ret24', 'op': '<', 'v': 0}], 'mult': 0.714}]}


@pytest.mark.parametrize('rule,why', [
    (FILTER, None), (SIZE, None),
    ({'kind': 'filter', 'when': [{'f': 'nope', 'op': '>', 'v': 1}]}, 'unknown feature nope'),
    ({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '!=', 'v': 1}]}, 'unknown op !='),
    ({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '==', 'v': 1}]}, "'==' only for side / hour / dow with an integer (atrp)"),
    ({'kind': 'filter', 'when': [{'f': 'hour', 'op': '==', 'v': 1.5}]}, "'==' only for side / hour / dow with an integer (hour)"),
    ({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>', 'v': float('nan')}]}, 'bad value for atrp'),
    ({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>', 'v': True}]}, 'bad value for atrp'),
    ({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>', 'v': 1}] * 5}, 'when must be a list of 1-4 clauses'),
    ({'kind': 'size', 'rules': [{'when': [{'f': 'atrp', 'op': '>', 'v': 1}], 'mult': 2.0}]}, 'mult outside 0.714..1.429'),
    ({'kind': 'size', 'rules': [{'when': [{'f': 'atrp', 'op': '>', 'v': 1}], 'mult': 1, 'x': 1}]}, 'a size rule must be {when, mult}'),
    ({'kind': 'exit'}, 'unknown rule kind exit'),
])
def test_validate(rule, why):
    assert BO.validate(_w(rule), FEATS) == why
    assert BO.validate({'schema': 2}, FEATS) == 'not a schema-1 brain-winner'


def test_load_lists_invalid_files_and_never_raises(tmp_path):
    (tmp_path / 'W-1.json').write_text(json.dumps(_w(FILTER)), encoding='utf-8')
    (tmp_path / 'W-2.json').write_text('{bad json', encoding='utf-8')
    (tmp_path / 'W-3.json').write_text(json.dumps(_w({'kind': 'filter', 'when': [{'f': 'zz', 'op': '>', 'v': 1}]}, 'W-3')), encoding='utf-8')
    out = BO.load(FEATS, root=str(tmp_path))
    assert [(x['id'], x['invalid']) for x in out] == [('W-1', None), ('W-2', 'JSONDecodeError'), ('W-3', 'unknown feature zz')]
    assert out[0]['needs'] == ['atrp'] and out[0]['sha'] == BO.rule_sha(_w(FILTER))
    (tmp_path / 'W-4.json').write_text(' ' * (BO.MAX_FILE_BYTES + 1), encoding='utf-8')
    assert BO.load(FEATS, root=str(tmp_path))[-1]['invalid'] == 'too large'
    assert BO.load(FEATS, root=str(tmp_path / 'missing')) == []


def test_capture_float32_side_and_missing():
    row = pd.Series({'atrp': 0.1, 'hour': 7.0, 'ret24': np.nan})
    cap = BO.capture(row, 'SHORT', ['atrp', 'hour', 'ret24', 'side', 'gone'])
    assert cap == {'atrp': float(np.float32(0.1)), 'hour': 7, 'side': -1}
    assert BO.validate(_w({'kind': 'filter', 'when': [{'f': 'prob', 'op': '>', 'v': 0.5}]}), FEATS) == 'unknown feature prob'


STAMP = {'W-1': BO.rule_sha(_w(FILTER)), 'W-S': BO.rule_sha(_w(SIZE))}


def _tr(i, R, cap, close_i=None, rank=1):
    return {'net_R': R, 'entry_time': f'2026-12-0{i}T00:00:00', 'brain_closed_t': f'2026-12-0{close_i or i}T12:00:00', 'brain_cap': cap,
            'brain_w': dict(STAMP), 'rank': rank}


def test_filter_overlay_skips_matching_trades_and_is_forward_only():
    trades = [_tr(1, 1.0, {'atrp': 0.05}), _tr(2, -1.0, {'atrp': 0.01}), _tr(3, 2.0, {'atrp': 0.02}), {'net_R': 5.0, 'entry_time': '2026-11-01'},
              dict(_tr(4, 9.0, {'atrp': 0.01}), brain_w={'W-1': 'other-rule'})]                 # captured under another version of W-1: not scored
    ev = BO.evaluate(_w(FILTER), trades)
    assert ev['n'] == 3 and ev['skipped'] == 1 and ev['base_R'] == pytest.approx(2 / 3) and ev['over_R'] == pytest.approx(0.5)
    assert ev['diff'] == pytest.approx(0.5 - 2 / 3) and ev['dd'] == pytest.approx(1.0)


def test_size_overlay_applies_ahmeds_limits(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    # t1 long win (ask 1.429, at peak -> applied 1.429); t2 long loss; t3 long while below peak -> capped at 1; t4 short with ret24<0 -> 0.714
    trades = [_tr(1, 1.0, {'side': 1, 'ret24': 1}), _tr(2, -2.0, {'side': 1, 'ret24': 1}), _tr(3, 1.0, {'side': 1, 'ret24': 1}),
              _tr(4, 1.0, {'side': -1, 'ret24': -1})]
    ev = BO.evaluate(_w(SIZE, 'W-S'), trades)
    assert ev['n'] == 4 and ev['capped'] == 1
    assert ev['asked_mean'] == pytest.approx((1.429 * 3 + 0.714) / 4)
    assert ev['applied_mean'] == pytest.approx((1.429 + 1.429 + 1.0 + 0.714) / 4)


def test_open_risk_cap(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.5)
    # five long trades all open at the same time (close later): 0.5 % x 1.429 = 0.71 %; the per-trade cap 0.5 % makes it 1.0; open risk 1.75 % lets 3.5 trades
    trades = [_tr(i, 0.1, {'side': 1, 'ret24': 1}, close_i=9) for i in range(1, 6)]
    ev = BO.evaluate(_w(SIZE, 'W-S'), trades)
    assert ev['capped'] == 5 and ev['applied_mean'] == pytest.approx((1 + 1 + 1 + 0.5 + 0) / 5)


def test_report_lines_exact():
    w = [dict(id='W-1', w=_w(FILTER), invalid=None, needs=['atrp']), dict(id='W-<2>', w=None, invalid='unknown feature zz', needs=[])]
    t = BO.report_lines(w, [_tr(1, 1.0, {'atrp': 0.05}), _tr(2, -1.0, {'atrp': 0.01})])
    assert t == ('🧠 <b>أفكار العقل في الظل</b> (على إشارات الموديل الحالي بس، مفيش أي صفقة حقيقية)\n'
                 '• W-1 (فلتر): 2 صفقة | الموديل +0.000R | بالفكرة -1.000R | الفرق -1.000R | DD 1.00R | اتشال 1 (شيل بس، من غير ما حاجة تاخد مكانها)\n'
                 '• W-&lt;2&gt;: ملف مش صالح (unknown feature zz) - مش متطبق')
    assert BO.report_lines([], []) == ''
    assert 'لسه مفيش صفقات' in BO.report_lines(w[:1], [])
    every = BO.report_lines(w[:1], [_tr(1, 1.0, {'atrp': 0.05})])                       # all filtered: no crash, n/a
    assert 'بالفكرة n/a | الفرق n/a' in every


def test_module_is_read_only():
    tree = ast.parse(inspect.getsource(BO))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not imported & {'execution', 'binance', 'trades', 'registry', 'promotion', 'bot', 'shadow', 'telegram', 'requests'}, imported


def test_shadow_capture_only_for_the_champion_with_the_flag(monkeypatch, tmp_path):
    import shadow
    (tmp_path / 'W-1.json').write_text(json.dumps(_w(FILTER)), encoding='utf-8')
    monkeypatch.setattr(BO, 'WINNERS_DIR', str(tmp_path))
    monkeypatch.setitem(BO._CACHE, 'key', None)
    X = pd.DataFrame({'symbol': ['AUSDT'], 'atrp': [0.04], 'close': [1.0], 'atr': [0.1]})
    pred = pd.DataFrame({'pL': [0.7], 'pS': [0.2]})
    sig = {}
    assert config.BRAIN_SHADOW is False
    shadow._brain_capture(sig, X, 0, 'LONG', ['atrp'])
    assert sig['brain_cap'] == {'atrp': float(np.float32(0.04))} and sig['brain_w'] == {'W-1': BO.rule_sha(_w(FILTER))}
    sig0 = {}
    shadow._brain_capture(sig0, X, 0, 'LONG', [])                                       # no model feature list -> nothing captured
    assert sig0 == {}
    src = inspect.getsource(shadow.Runner._open_new)
    assert 'if bid == CHAMPION and config.BRAIN_SHADOW:' in src
    monkeypatch.setattr(BO, 'load', lambda f: (_ for _ in ()).throw(RuntimeError()))
    sig2 = {}
    shadow._brain_capture(sig2, X, 0, 'LONG', ['atrp'])                                   # never raises, nothing stored
    assert sig2 == {}


def test_no_lookahead_open_trades_outcome_never_changes_a_later_multiplier(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    for r_a in (-1.0, 5.0, -5.0):
        a = _tr(1, r_a, {'side': 1, 'ret24': 1}, close_i=3)                               # still open when B enters on day 2
        b = _tr(2, 1.0, {'side': 1, 'ret24': 1}, close_i=4)
        ev = BO.evaluate(_w(SIZE, 'W-S'), [b, a])                                         # list order (close order) must not matter
        assert ev['applied_mean'] == pytest.approx(1.429) and ev['capped'] == 0


def test_below_peak_after_a_realized_loss(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    a = _tr(1, -1.0, {'side': 1, 'ret24': 1}, close_i=1)                                  # closed in the day-1 bar (12:00) before B's day-2 open
    b = _tr(2, 1.0, {'side': 1, 'ret24': 1})
    ev = BO.evaluate(_w(SIZE, 'W-S'), [a, b])
    assert ev['capped'] == 1 and ev['applied_mean'] == pytest.approx((1.429 + 1.0) / 2)


def test_open_risk_counts_a_trade_closing_in_the_new_trades_first_hour(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.5)
    t = [dict(_tr(1, 0.1, {'side': 1, 'ret24': 1}), entry_time='2026-12-01T00:00:00', brain_closed_t='2026-12-01T01:00:00', rank=1),
         dict(_tr(1, 0.1, {'side': 1, 'ret24': 1}), entry_time='2026-12-01T00:00:00', brain_closed_t='2026-12-01T01:00:00', rank=2),
         dict(_tr(1, 0.1, {'side': 1, 'ret24': 1}), entry_time='2026-12-01T00:00:00', brain_closed_t='2026-12-01T05:00:00', rank=3),
         dict(_tr(1, 0.1, {'side': 1, 'ret24': 1}), entry_time='2026-12-01T01:00:00', brain_closed_t='2026-12-01T06:00:00', rank=1)]
    ev = BO.evaluate(_w(SIZE, 'W-S'), t)
    assert ev['applied_mean'] == pytest.approx((1 + 1 + 1 + 0.5) / 4)                  # the 1.5 % opened at 00:00 is all still open at 01:00
    assert BO.evaluate(_w(SIZE, 'W-S'), list(reversed(t))) == ev


def test_a_later_winner_is_not_scored_on_older_trades():
    w2 = _w({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>=', 'v': 0.02}]}, 'W-2')
    assert BO.evaluate(w2, [_tr(1, 1.0, {'atrp': 0.05})])['n'] == 0
    edited = _w({'kind': 'filter', 'when': [{'f': 'atrp', 'op': '>=', 'v': 0.04}]})      # W-1 edited in place: a new hash
    assert BO.evaluate(edited, [_tr(1, 1.0, {'atrp': 0.05})])['n'] == 0


def test_shadow_block_never_quarantines_the_champion_state(monkeypatch, tmp_path):
    import bot
    import shadow

    class _R:
        root = str(tmp_path)
    (tmp_path / shadow.CHAMPION).mkdir()
    bad = tmp_path / shadow.CHAMPION / 'state.json'
    bad.write_text('{corrupt', encoding='utf-8')
    monkeypatch.setattr(shadow, 'get_runner', lambda: _R())
    monkeypatch.setattr(BO, 'load', lambda f: [dict(id='W-1', w=_w(FILTER), invalid=None, needs=['atrp'], sha=STAMP['W-1'])])
    assert 'W-1' in bot._brain_shadow_block() and bad.exists()


def test_duplicate_id_is_invalid(tmp_path):
    (tmp_path / 'A.json').write_text(json.dumps(_w(FILTER)), encoding='utf-8')
    (tmp_path / 'B.json').write_text(json.dumps(_w(SIZE)), encoding='utf-8')
    out = BO.load(FEATS, root=str(tmp_path))
    assert [(x['id'], x['invalid']) for x in out] == [('W-1', None), ('B', 'duplicate id')]
