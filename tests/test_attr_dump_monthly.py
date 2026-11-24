"""The P2 attribute dump inside the report-only monthly run (synthetic world, no network): opt-in, cross-checked against the decision table, files written, never in a publishing run, STRESS header."""
import os

import pytest

import exit_research as XR
import futures_data as FD
import monthly_job as M
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(FD, '_http_get', lambda url, **k: None)


def test_default_run_has_no_attr_stage(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert r['status'] == 'report_only' and 'attr' not in [g['stage'] for g in r['g5']] and 'P2 ATTRIBUTE DUMP' not in r['digest']


def test_attr_dump_in_a_report_only_run(world, tmp_path):
    said = []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, attr_dump=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r['status'] == 'report_only' and [g['stage'] for g in r['g5']][-2:] == ['batch2', 'attr']
    d = r['digest']
    assert 'P2 ATTRIBUTE DUMP: SPOT xs1-ref' in d and 'INTEGRITY (this dump' in d and '-> OK' in d and 'FEATURE DRIFT (PSI)' in d
    cur = r['decision_table']['plans']['CURRENT']
    assert f"taken n {cur['n']}, mean R {cur['mean_R']:+.3f}" in d                                    # the dump's portfolio IS the decision table's CURRENT portfolio
    out = tmp_path / 'out'
    assert (out / 'attr_spot_signals.csv').exists() and (out / 'attr_spot_psi.csv').exists() and (out / 'attr_spot_report.txt').exists()
    assert not (tmp_path / 'out' / 'attr_spot_signals.csv.tmp').exists()


def test_a_failing_dump_never_stops_the_report(world, tmp_path, monkeypatch):
    import attr_dump as AD
    monkeypatch.setattr(AD, 'run_dump', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, attr_dump=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert r['status'] == 'report_only' and 'P2 ATTRIBUTE DUMP: NOT AVAILABLE (RuntimeError: boom)' in r['digest'] and 'DECISION TABLE' in r['digest']


def test_stress_header_and_the_dump_use_the_same_slip(world, tmp_path):
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, attr_dump=True, stop_slip_r=0.03)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert 'STRESS: 0.03 R extra stop-market slippage' in r['digest'] and 'STRESS stop slippage 0.03 R' in r['digest'] and '-> OK' in r['digest']
    assert XR.STOP_SLIP_R == 0.0


def test_make_cfg_flag():
    assert M.make_cfg({})['attr_dump'] is False and M.make_cfg({'MONTHLY_ATTR_DUMP': 'true'})['attr_dump'] is True
