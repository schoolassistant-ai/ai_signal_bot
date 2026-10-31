"""AUDIT v3 / Layer 8: the Telegram bot token must never appear in logs. Telegram's API embeds
the token directly in the request URL path (https://api.telegram.org/bot<TOKEN>/<method>), and
requests' own network-exception string representations (ConnectionError, Timeout, ...) include
the full URL they were trying to reach - so logging a raw exception object leaks the token in
plaintext on any connection error. Every function below must redact it before logging."""
import logging

import requests

import config
import telegram


def _install_fake_token(monkeypatch):
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', '123456:SUPER-SECRET-TOKEN')
    monkeypatch.setattr(config, 'TELEGRAM_CHAT_ID', '555')


def _boom(*a, **k):
    raise requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded with url: "
        "/bot123456:SUPER-SECRET-TOKEN/sendMessage (Caused by ConnectTimeoutError(...))")


def test_send_never_logs_the_token_on_a_connection_error(monkeypatch, caplog):
    _install_fake_token(monkeypatch)
    monkeypatch.setattr(requests, 'post', _boom)
    monkeypatch.setattr(telegram.time, 'sleep', lambda *_: None)

    with caplog.at_level(logging.WARNING):
        telegram.send('hello')

    assert not any('SUPER-SECRET-TOKEN' in r.message for r in caplog.records)


def test_edit_message_never_logs_the_token_on_a_connection_error(monkeypatch, caplog):
    _install_fake_token(monkeypatch)
    monkeypatch.setattr(requests, 'post', _boom)

    with caplog.at_level(logging.WARNING):
        telegram.edit_message(1, 'hello')

    assert not any('SUPER-SECRET-TOKEN' in r.message for r in caplog.records)


def test_send_document_never_logs_the_token_on_a_connection_error(monkeypatch, caplog, tmp_path):
    _install_fake_token(monkeypatch)
    monkeypatch.setattr(requests, 'post', _boom)
    f = tmp_path / 'x.csv'
    f.write_text('a,b\n1,2\n')

    with caplog.at_level(logging.WARNING):
        telegram.send_document(str(f))

    assert not any('SUPER-SECRET-TOKEN' in r.message for r in caplog.records)


def test_answer_callback_never_logs_the_token_on_a_connection_error(monkeypatch, caplog):
    _install_fake_token(monkeypatch)
    monkeypatch.setattr(requests, 'post', _boom)

    with caplog.at_level(logging.WARNING):
        telegram.answer_callback('cq1', 'ok')

    assert not any('SUPER-SECRET-TOKEN' in r.message for r in caplog.records)
