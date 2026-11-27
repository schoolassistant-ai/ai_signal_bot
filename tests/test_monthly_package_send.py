"""After a SUCCESSFUL publish (marker written) the verified package.tar.gz goes to the research chat; best effort, never changes publish/marker/exit code. No network."""
import json
import os

import pytest

import monthly_job as M
from test_monthly_schedule import at

AUTH_VAR = 'RESEARCH_TG_' + 'TOKEN'


@pytest.fixture
def pkg(tmp_path):
    d = tmp_path / 'art'
    d.mkdir()
    p = d / 'package.tar.gz'
    p.write_bytes(b'x' * 500_000)
    return str(p), M.SP.sha(p.read_bytes())


def res(pkg, status='published', **kw):
    return dict(status=status, version='spot-v1', package_path=pkg[0], package_sha256=pkg[1], **kw)


def quiet(*a):
    pass


def test_sends_once_with_version_and_sha_in_the_caption(pkg):
    sent = []
    assert M.send_published_package(res(pkg), {'publish': True}, send=lambda p, c: sent.append((p, c)), log=quiet)
    assert sent == [(pkg[0], f'spot-v1\nsha256 {pkg[1]}')]


@pytest.mark.parametrize('status', ['dry_run_ok', 'report_only', 'unpublished_worse', 'no_champion', 'failed'])
def test_no_send_unless_published(pkg, status):
    sent = []
    assert not M.send_published_package(res(pkg, status), {'publish': True}, send=lambda p, c: sent.append(1), log=quiet)
    assert not sent


def test_no_send_when_publish_off_or_report_only(pkg):
    sent = []
    for cfg in ({'publish': False}, {'publish': True, 'report_only': True}):
        assert not M.send_published_package(res(pkg), cfg, send=lambda p, c: sent.append(1), log=quiet)
    assert not sent


def test_size_limit_hash_mismatch_and_missing_file_skip(pkg, monkeypatch):
    sent = []
    monkeypatch.setattr(M, 'SEND_MAX_BYTES', 1000)
    assert not M.send_published_package(res(pkg), {'publish': True}, send=lambda p, c: sent.append(1), log=quiet)
    monkeypatch.setattr(M, 'SEND_MAX_BYTES', 20 * 1024 * 1024)
    assert not M.send_published_package(res((pkg[0], '0' * 64)), {'publish': True}, send=lambda p, c: sent.append(1), log=quiet)
    assert not M.send_published_package(dict(status='published', version='v'), {'publish': True}, send=lambda p, c: sent.append(1), log=quiet)
    assert not sent


def test_unconfigured_chat_skips_without_network(pkg, monkeypatch):
    monkeypatch.delenv(AUTH_VAR, raising=False)
    monkeypatch.delenv('RESEARCH_CHAT_ID', raising=False)
    logs = []
    assert not M.send_published_package(res(pkg), {'publish': True}, log=logs.append)
    assert 'not configured' in logs[0]


def test_a_send_failure_is_logged_without_the_error_text_and_never_raises(pkg):
    logs = []

    def boom(p, c):
        raise RuntimeError('https://api.telegram.org/botHIDDEN/sendDocument failed')
    assert M.send_published_package(res(pkg), {'publish': True}, send=boom, log=logs.append) is False
    assert logs and 'RuntimeError' in logs[0] and 'HIDDEN' not in logs[0]


def test_default_sender_uses_challenger_pack_with_the_jobs_own_credential(pkg, monkeypatch):
    import challenger_pack as CP
    monkeypatch.setenv(AUTH_VAR, 'JOBCRED')
    monkeypatch.setenv('RESEARCH_CHAT_ID', '42')
    calls = []
    monkeypatch.setattr(CP, 'send_document', lambda path, cred, chat, caption='', timeout=60: calls.append((path, cred, chat, caption)))
    assert M.send_published_package(res(pkg), {'publish': True}, log=quiet)
    assert calls == [(pkg[0], 'JOBCRED', '42', f'spot-v1\nsha256 {pkg[1]}')]


def _main_env(monkeypatch, run):
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.delenv('MONTHLY_FORCE_RUN', raising=False)
    monkeypatch.setattr(M, 'telegram_notifier', lambda: (lambda t: None))
    monkeypatch.setattr(M, 'run_monthly', run)
    monkeypatch.setenv(AUTH_VAR, 'JOBCRED')
    monkeypatch.setenv('RESEARCH_CHAT_ID', '1')


def test_main_sends_after_the_marker_and_a_send_failure_changes_neither_marker_nor_exit(monkeypatch, tmp_path, pkg):
    _main_env(monkeypatch, lambda cfg, notify=None, log=None: res(pkg, digest='d'))
    monkeypatch.setenv('MONTHLY_PUBLISH', 'true')
    import challenger_pack as CP
    seen = []

    def boom(path, cred, chat, caption='', timeout=60):
        seen.append(os.path.exists(tmp_path / M.MARKER))
        raise OSError('network down')
    monkeypatch.setattr(CP, 'send_document', boom)
    assert M.main(str(tmp_path), now=at(2026, 12, 2, 3, 20)) == 0
    assert seen == [True]                                                        # the marker already existed when the send ran
    assert json.load(open(tmp_path / M.MARKER))['status'] == 'published'


def test_main_does_not_send_on_dry_or_report_only_runs(monkeypatch, tmp_path, pkg):
    import challenger_pack as CP
    monkeypatch.setattr(CP, 'send_document', lambda *a, **k: pytest.fail('no send unless published'))
    for i, (status, publish) in enumerate((('dry_run_ok', None), ('report_only', None), ('published', 'false'))):
        _main_env(monkeypatch, lambda cfg, notify=None, log=None, s=status: res(pkg, s))
        if publish is None:
            monkeypatch.delenv('MONTHLY_PUBLISH', raising=False)
        else:
            monkeypatch.setenv('MONTHLY_PUBLISH', publish)
        M.main(str(tmp_path / f'w{i}'), now=at(2026, 12, 2, 3, 20))
