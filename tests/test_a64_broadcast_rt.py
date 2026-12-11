"""A64: futures klines come from /market/stream (the old route is silent); the spot address is untouched; posts are logged; a new chat gets the disclaimer."""
import logging

import pytest

import broadcast as B
import config
import futfeed as FF

CRED = 'x' * 20


def test_only_the_futures_address_moves_to_the_market_route():
    fut = FF.stream_url(['BTCUSDT'], 'wss://fstream.binance.com')
    assert FF.market_url(fut) == 'wss://fstream.binance.com/market/stream?streams=btcusdt@kline_1h'
    spot = 'wss://stream.binance.com:9443/stream?streams=btcusdt@kline_1h'
    assert FF.market_url(spot) == spot
    assert FF.market_url(FF.market_url(fut)) == FF.market_url(fut)


@pytest.fixture
def chan(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(config, 'BROADCAST_ENABLED', True)
    monkeypatch.setattr(config, 'BROADCAST_BOT_' + 'TOKEN', CRED)
    monkeypatch.setattr(config, 'BROADCAST_CHAT_ID', '-100123')
    B._reset_for_tests()
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {'result': {'message_id': 7, 'chat': {'type': 'channel', 'title': 'Friends'}}}

    monkeypatch.setattr(B.requests, 'post', lambda url, json=None, timeout=None: sent.append(json['text']) or R())
    yield sent
    B._reset_for_tests()


def test_a_post_is_logged_with_its_label_and_destination_and_never_the_ids(chan, caplog):
    caplog.set_level(logging.INFO, logger='broadcast')
    B._LABELS['hello'] = 'tp1 AAA-1 (real-time)'
    assert B.send_one('hello', sleep=lambda s: None)
    assert "sent tp1 AAA-1 (real-time) to channel 'Friends' (message 7)" in caplog.text
    assert CRED not in caplog.text and '-100123' not in caplog.text


def test_a_changed_chat_id_gets_the_disclaimer_again_and_an_old_state_file_does_not(chan, monkeypatch):
    B._load()['disclaimer_ok'] = True                              # a state file from before A64: no chat mark
    B.send_one('a', sleep=lambda s: None)
    assert chan == ['a']
    monkeypatch.setattr(config, 'BROADCAST_CHAT_ID', '-100999')
    B.send_one('b', sleep=lambda s: None)
    B.send_one('c', sleep=lambda s: None)
    assert chan == ['a', B.DISCLAIMER, 'b', 'c']
