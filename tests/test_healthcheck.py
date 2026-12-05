"""AUDIT v3 / Layer 10: the optional dead-man heartbeat. Off entirely unless HEALTHCHECK_URL is
set; never raises; never logs the URL itself (a capability URL - same secret-leak risk class as
the Telegram bot token, fixed the same way)."""
import logging

import requests

import config
import healthcheck


def test_ping_ok_is_a_noop_when_url_is_unset(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', '')
    calls = []
    monkeypatch.setattr(requests, 'get', lambda *a, **k: calls.append(1))
    healthcheck.ping_ok()
    assert calls == []


def test_ping_fail_is_a_noop_when_url_is_unset(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', '')
    calls = []
    monkeypatch.setattr(requests, 'post', lambda *a, **k: calls.append(1))
    healthcheck.ping_fail('boom')
    assert calls == []


def test_ping_ok_gets_the_url_with_the_configured_timeout(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/abc-123-secret-uuid')
    monkeypatch.setattr(config, 'HEALTHCHECK_TIMEOUT_SECONDS', 10)
    captured = {}
    monkeypatch.setattr(requests, 'get', lambda url, timeout=None: captured.update(url=url, timeout=timeout))
    healthcheck.ping_ok()
    assert captured == {'url': 'https://hc-ping.com/abc-123-secret-uuid', 'timeout': 10}


def test_ping_fail_posts_to_the_fail_suffix_with_the_reason_as_body(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/abc-123-secret-uuid')
    monkeypatch.setattr(config, 'HEALTHCHECK_TIMEOUT_SECONDS', 10)
    captured = {}
    monkeypatch.setattr(requests, 'post', lambda url, data=None, timeout=None: captured.update(
        url=url, data=data, timeout=timeout))
    healthcheck.ping_fail('something broke')
    assert captured['url'] == 'https://hc-ping.com/abc-123-secret-uuid/fail'
    assert captured['data'] == 'something broke'
    assert captured['timeout'] == 10


def test_ping_fail_truncates_a_long_reason_body(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/abc')
    captured = {}
    monkeypatch.setattr(requests, 'post', lambda url, data=None, timeout=None: captured.update(data=data))
    healthcheck.ping_fail('x' * 1000)
    assert len(captured['data']) == 500


def test_ping_ok_never_raises_on_network_failure(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/abc')
    monkeypatch.setattr(requests, 'get', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('network down')))
    healthcheck.ping_ok()  # must not raise


def test_ping_fail_never_raises_on_network_failure(monkeypatch):
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/abc')
    monkeypatch.setattr(requests, 'post', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('network down')))
    healthcheck.ping_fail('reason')  # must not raise


def test_ping_ok_never_logs_the_url_on_a_connection_error(monkeypatch, caplog):
    """The real failure mode this guards against: requests' own ConnectionError/Timeout embeds
    the full URL it was trying to reach in its string representation - exactly how the Telegram
    bot token leaked into logs in an earlier audit finding. A healthchecks.io ping URL is just as
    much a secret (a capability URL)."""
    secret_url = 'https://hc-ping.com/super-secret-uuid-do-not-leak'
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', secret_url)

    def boom(*a, **k):
        raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {secret_url}")
    monkeypatch.setattr(requests, 'get', boom)

    with caplog.at_level(logging.WARNING):
        healthcheck.ping_ok()

    assert not any('super-secret-uuid-do-not-leak' in r.message for r in caplog.records)


def test_ping_fail_never_logs_the_url_on_a_connection_error(monkeypatch, caplog):
    secret_url = 'https://hc-ping.com/super-secret-uuid-do-not-leak'
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', secret_url)

    def boom(*a, **k):
        raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {secret_url}/fail")
    monkeypatch.setattr(requests, 'post', boom)

    with caplog.at_level(logging.WARNING):
        healthcheck.ping_fail('reason')

    assert not any('super-secret-uuid-do-not-leak' in r.message for r in caplog.records)


# ---------------- bot.py integration: _run_hourly_cycle ----------------

def test_run_hourly_cycle_pings_ok_after_a_successful_cycle(monkeypatch):
    import bot
    calls = []
    monkeypatch.setattr(bot, 'run_cycle', lambda: None)
    monkeypatch.setattr(healthcheck, 'ping_ok', lambda: calls.append('ok'))
    monkeypatch.setattr(healthcheck, 'ping_fail', lambda reason: calls.append(('fail', reason)))

    bot._run_hourly_cycle()

    assert calls == ['ok']


def test_run_hourly_cycle_pings_fail_with_a_reason_when_the_cycle_raises(monkeypatch):
    import bot
    calls = []
    monkeypatch.setattr(bot, 'run_cycle', lambda: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(healthcheck, 'ping_ok', lambda: calls.append('ok'))
    monkeypatch.setattr(healthcheck, 'ping_fail', lambda reason: calls.append(('fail', reason)))
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: 1)

    bot._run_hourly_cycle()  # must not raise

    assert calls == [('fail', 'boom')]


def test_the_url_path_alone_never_reaches_the_log(monkeypatch, caplog):
    """requests prints the host and the url PATH (the secret uuid), not the full URL - replacing the full URL missed exactly that."""
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc-ping.com/path-only-secret-uuid')

    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("HTTPSConnectionPool(host='hc-ping.com', port=443): Max retries exceeded with url: /path-only-secret-uuid (timed out)")
    monkeypatch.setattr(requests, 'get', boom)
    monkeypatch.setattr(requests, 'post', boom)
    with caplog.at_level(logging.WARNING):
        healthcheck.ping_ok()
        healthcheck.ping_fail('reason')
    assert 'path-only-secret-uuid' not in caplog.text and 'ConnectionError' in caplog.text


def test_ping_alive_posts_the_reason_to_the_success_url_and_is_a_noop_without_url(monkeypatch):
    import config
    import healthcheck
    calls = []
    monkeypatch.setattr(healthcheck.requests, 'post', lambda url, data=None, timeout=0: calls.append((url, data)))
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', '')
    healthcheck.ping_alive('x')
    assert calls == []
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc.example/abc/')
    healthcheck.ping_alive('banned ' + 'y' * 900)
    assert calls == [('https://hc.example/abc/', ('banned ' + 'y' * 900)[:500])]


def test_ping_alive_never_raises_nor_logs_the_url(monkeypatch, caplog):
    import config
    import healthcheck
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', 'https://hc.example/secret-uuid')

    def boom(*a, **k):
        raise ConnectionError('https://hc.example/secret-uuid refused')
    monkeypatch.setattr(healthcheck.requests, 'post', boom)
    healthcheck.ping_alive('r')
    assert 'secret-uuid' not in caplog.text
