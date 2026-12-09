"""QA 2026-12-09 fixes, part B: config clamps/tolerant parse (#20), reconciler summary age (#19)."""
import importlib
from datetime import datetime, timedelta, timezone

import config
import reconciler


def _reload(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    try:
        return importlib.reload(config)
    finally:
        pass


def test_fetch_feed_second_is_clamped_and_junk_falls_back(monkeypatch):
    try:
        for raw, want in (('3600', 170), ('5', 45), ('abc', 60), ('90', 90), ('', 60)):
            c = _reload(monkeypatch, FETCH_FEED_SECOND=raw)
            assert c.FETCH_FEED_SECOND == want, raw
    finally:
        monkeypatch.delenv('FETCH_FEED_SECOND', raising=False)
        importlib.reload(config)


def test_drift_reference_junk_does_not_stop_the_import(monkeypatch):
    try:
        c = _reload(monkeypatch, DRIFT_REF_MEAN_R='abc', DRIFT_REF_STRESSED_R='nan', DRIFT_REF_TPM='inf')
        assert c.DRIFT_REF_MEAN_R is None and c.DRIFT_REF_STRESSED_R is None and c.DRIFT_REF_TPM is None
        c = _reload(monkeypatch, DRIFT_REF_MEAN_R='0.0995')
        assert c.DRIFT_REF_MEAN_R == 0.0995
    finally:
        for k in ('DRIFT_REF_MEAN_R', 'DRIFT_REF_STRESSED_R', 'DRIFT_REF_TPM'):
            monkeypatch.delenv(k, raising=False)
        importlib.reload(config)


def test_last_summary_older_than_26h_is_not_current(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(reconciler, 'LAST', {})
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    reconciler._save_last({'at': (now - timedelta(hours=25)).isoformat(timespec='seconds'), 'ok': True, 'sl_none': ['AUSDT']})
    assert reconciler.last_summary(now)['sl_none'] == ['AUSDT']
    reconciler._save_last({'at': (now - timedelta(hours=27)).isoformat(timespec='seconds'), 'ok': True, 'sl_none': ['AUSDT']})
    assert reconciler.last_summary(now) is None
    monkeypatch.setattr(reconciler, 'LAST', {'at': (now - timedelta(hours=30)).isoformat(timespec='seconds'), 'ok': True})
    assert reconciler.last_summary(now) is None
