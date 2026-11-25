"""Stage M / JOB_MODE=attr: the P2 attribute dump of the futures line on the synthetic job (no network)."""
import os

import numpy as np
import pytest

import attr_dump as AD
import conc_research as CR
import train_futures as T
import wf_futures as W
from test_train_futures import job, _run  # noqa: F401
from test_macro_research import _cfg, _control_of  # noqa: F401


def test_stage_m_runs_end_to_end_and_stops_on_a_wrong_control_or_reference(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    coins = T._read_json(T.P(cfg, 'universe.json'))['coins']
    monkeypatch.setattr(T, 'fetch_spot_bases', lambda: {AD.base_asset(c) for c in coins[:2]})
    with pytest.raises(RuntimeError, match='integrity check 2 failed'):
        T.stage_M(cfg)
    assert not os.path.exists(T.P(cfg, 'attr_report.txt'))
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    capsys.readouterr()
    r = T.stage_M(cfg)                                                                       # the T2.1 reference (n 2081) cannot hold on the synthetic build: the dump stops, prints no cuts
    out = capsys.readouterr().out
    assert r['ok'] is False and 'FAILED' in out and 'no cuts are printed' in out and 'side --' not in out
    assert not os.path.exists(T.P(cfg, 'attr_fut_signals.csv'))
    monkeypatch.setenv('ATTR_NO_T21_REF', 'true')
    capsys.readouterr()
    r = T.stage_M(cfg)
    out = capsys.readouterr().out
    assert r['ok'] and r['signals'] > 0 and 'INTEGRITY 2 (control)' in out and 'P2 ATTRIBUTE DUMP: FUTURES fut1' in out and 'FEATURE DRIFT (PSI)' in out and '-> FAILED' not in out
    rep = open(T.P(cfg, 'attr_report.txt'), encoding='utf-8').read()
    assert rep.startswith('INTEGRITY 2') and 'spot-listed?' in rep and 'futures-only' in rep and 'also on spot' in rep
    assert os.path.exists(T.P(cfg, 'attr_fut_signals.csv')) and os.path.exists(T.P(cfg, 'attr_fut_psi.csv')) and T.STAGE_NAMES['M'] == 'attr'


def test_stage_m_without_spot_exchange_info_still_reports(job, monkeypatch, capsys):
    cfg = _cfg(job)
    _run(cfg, 'ABCD')
    monkeypatch.setattr(W, 'T11D_CONTROL', _control_of(cfg))
    monkeypatch.setenv('ATTR_NO_T21_REF', 'true')
    monkeypatch.setattr(T, 'fetch_spot_bases', lambda: None)
    capsys.readouterr()
    assert T.stage_M(cfg)['ok']
    rep = open(T.P(cfg, 'attr_report.txt'), encoding='utf-8').read()
    assert 'spot membership: UNKNOWN' in rep and 'spot-listed?' not in rep


def test_fetch_spot_bases_is_fail_open(monkeypatch):
    class R:
        def raise_for_status(self): pass
        def json(self): return {'symbols': [{'baseAsset': 'BTC', 'quoteAsset': 'USDT', 'status': 'TRADING'}, {'baseAsset': 'OLD', 'quoteAsset': 'USDT', 'status': 'BREAK'}, {'baseAsset': 'ETH', 'quoteAsset': 'BTC', 'status': 'TRADING'}]}
    monkeypatch.setattr(T.fd.S, 'get', lambda *a, **k: R())
    assert T.fetch_spot_bases() == {'BTC'}
    monkeypatch.setattr(T.fd.S, 'get', lambda *a, **k: (_ for _ in ()).throw(ConnectionError('down')))
    assert T.fetch_spot_bases() is None


def test_job_mode_attr_is_a_one_way_switch_and_needs_a_finished_build(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(T, 'run_attr', lambda wd=None: calls.append('attr') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setattr(T, 'check_env', lambda: None)
    monkeypatch.setenv('JOB_MODE', 'attr')
    assert T.main(['--mode', 'full']) == 0 and calls == ['attr']
    monkeypatch.setenv('JOB_MODE', 'attribute')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.undo()
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    assert T.run_attr(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out
    monkeypatch.setenv('JOB_ENABLED', 'true')
    assert T.run_attr(str(tmp_path)) == 2 and 'ATTR NOT RUN' in capsys.readouterr().out
