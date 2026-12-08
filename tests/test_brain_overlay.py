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
    assert out[0]['needs'] == ['atrp']
    assert BO.load(FEATS, root=str(tmp_path / 'missing')) == []


def test_capture_float32_side_prob_and_missing():
    row = pd.Series({'atrp': 0.1, 'hour': 7.0, 'ret24': np.nan})
    cap = BO.capture(row, 'SHORT', 0.61, ['atrp', 'hour', 'ret24', 'side', 'prob', 'gone'])
    assert cap == {'atrp': float(np.float32(0.1)), 'hour': 7, 'side': -1, 'prob': float(np.float32(0.61))}


def _tr(i, R, cap, close_i=None):
    return {'net_R': R, 'entry_time': f'2026-12-0{i}T00:00:00', 'brain_closed_t': f'2026-12-0{close_i or i}T12:00:00', 'brain_cap': cap}


def test_filter_overlay_skips_matching_trades_and_is_forward_only():
    trades = [_tr(1, 1.0, {'atrp': 0.05}), _tr(2, -1.0, {'atrp': 0.01}), _tr(3, 2.0, {'atrp': 0.02}), {'net_R': 5.0, 'entry_time': '2026-11-01'}]
    ev = BO.evaluate(_w(FILTER), trades)
    assert ev['n'] == 3 and ev['skipped'] == 1 and ev['base_R'] == pytest.approx(2 / 3) and ev['over_R'] == pytest.approx(0.5)
    assert ev['diff'] == pytest.approx(0.5 - 2 / 3) and ev['dd'] == pytest.approx(1.0)


def test_size_overlay_applies_ahmeds_limits(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    # t1 long win (ask 1.429, at peak -> applied 1.429); t2 long loss; t3 long while below peak -> capped at 1; t4 short with ret24<0 -> 0.714
    trades = [_tr(1, 1.0, {'side': 1, 'ret24': 1}), _tr(2, -2.0, {'side': 1, 'ret24': 1}), _tr(3, 1.0, {'side': 1, 'ret24': 1}),
              _tr(4, 1.0, {'side': -1, 'ret24': -1})]
    ev = BO.evaluate(_w(SIZE), trades)
    assert ev['n'] == 4 and ev['capped'] == 1
    assert ev['asked_mean'] == pytest.approx((1.429 * 3 + 0.714) / 4)
    assert ev['applied_mean'] == pytest.approx((1.429 + 1.429 + 1.0 + 0.714) / 4)


def test_open_risk_cap(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.5)
    # five long trades all open at the same time (close later): 0.5 % x 1.429 = 0.71 %; the per-trade cap 0.5 % makes it 1.0; open risk 1.75 % lets 3.5 trades
    trades = [_tr(i, 0.1, {'side': 1, 'ret24': 1}, close_i=9) for i in range(1, 6)]
    ev = BO.evaluate(_w(SIZE), trades)
    assert ev['capped'] == 5 and ev['applied_mean'] == pytest.approx((1 + 1 + 1 + 0.5 + 0) / 5)


def test_report_lines_exact():
    w = [dict(id='W-1', w=_w(FILTER), invalid=None, needs=['atrp']), dict(id='W-<2>', w=None, invalid='unknown feature zz', needs=[])]
    t = BO.report_lines(w, [_tr(1, 1.0, {'atrp': 0.05}), _tr(2, -1.0, {'atrp': 0.01})])
    assert t == ('🧠 <b>أفكار العقل في الظل</b> (على إشارات الموديل الحالي بس، مفيش أي صفقة حقيقية)\n'
                 '• W-1 (فلتر): 2 صفقة | الموديل +0.000R | بالفكرة -1.000R | الفرق -1.000R | DD 1.00R | اتشال 1\n'
                 '• W-&lt;2&gt;: ملف مش صالح (unknown feature zz) - مش متطبق')
    assert BO.report_lines([], []) == ''
    assert 'لسه مفيش صفقات' in BO.report_lines(w[:1], [])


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
    shadow._brain_capture(sig, X, 0, 'LONG', pred)
    assert sig['brain_cap'] == {'atrp': float(np.float32(0.04))}
    src = inspect.getsource(shadow.Runner._open_new)
    assert 'if bid == CHAMPION and config.BRAIN_SHADOW:' in src
    monkeypatch.setattr(BO, 'load', lambda f: (_ for _ in ()).throw(RuntimeError()))
    sig2 = {}
    shadow._brain_capture(sig2, X, 0, 'LONG', pred)                                   # never raises, nothing stored
    assert sig2 == {}


def test_below_peak_uses_only_trades_closed_before_the_open(monkeypatch):
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    # t1 wins but closes on day 5; t2 loses and closes on day 2; t3 opens on day 3: realized curve at day 3 = only t2 (-1) -> below peak 0 -> capped to 1.
    # t4 opens on day 6: realized = t2 -1, then t1 +1.429 -> 0.429 = peak -> 1.429 allowed.
    trades = [_tr(1, 1.0, {'side': 1, 'ret24': 1}, close_i=5), _tr(2, -1.0, {'side': 1, 'ret24': 1}, close_i=2),
              _tr(3, 1.0, {'side': 1, 'ret24': 1}, close_i=4), _tr(6, 1.0, {'side': 1, 'ret24': 1}, close_i=7)]
    ev = BO.evaluate(_w(SIZE), trades)
    assert ev['capped'] == 1 and ev['applied_mean'] == pytest.approx((1.429 + 1.429 + 1.0 + 1.429) / 4)
