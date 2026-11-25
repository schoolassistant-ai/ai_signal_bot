"""Branch A2 (LOW): save() fsyncs before the rename; /flags lists every behaviour flag and a float env value is not reported as ignored."""
import os

import config
import trades


def test_save_fsyncs_the_tmp_file_before_the_rename(monkeypatch, tmp_path):
    monkeypatch.setattr(trades, 'PATH', str(tmp_path / 'state.json'))
    order = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, 'fsync', lambda fd: order.append('fsync') or real_fsync(fd))
    monkeypatch.setattr(os, 'replace', lambda a, b: order.append('replace') or real_replace(a, b))
    trades.save({'open': [], 'closed': []})
    assert order[0] == 'fsync' and order[-1] == 'replace' and (tmp_path / 'state.json').exists()


def test_feature_flags_are_complete_and_all_resolve():
    for n in ('RESUME_MODE_AFTER_PLANNED_RESTART', 'DAILY_LOSS_LIMIT_R', 'EQUITY_STOP_PCT', 'RESTORE_VIA_TELEGRAM'):
        assert n in config.FEATURE_FLAGS and hasattr(config, n)
    assert [n for n, _, _ in config.effective_flags()] == list(config.FEATURE_FLAGS)


def test_a_float_env_value_is_not_reported_as_ignored(monkeypatch):
    monkeypatch.setenv('DAILY_LOSS_LIMIT_R', '3')
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    got = {n: s for n, _, s in config.effective_flags()}
    assert got['DAILY_LOSS_LIMIT_R'] == 'env'
