"""AUDIT v3 / Layer 7: telegram.send_long() splits a message over Telegram's 4096-char hard limit
into multiple sends. /account is the one message in this bot whose length is driven entirely by
how many real positions the user has open on Binance (unbounded by any config cap), so this is
the one place a single sendMessage could be outright rejected without it."""
import telegram


def test_short_text_sends_once_with_its_reply_markup(monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: calls.append((text, reply_markup)) or 1)

    ids = telegram.send_long('short', reply_markup={'inline_keyboard': []})

    assert ids == [1]
    assert calls == [('short', {'inline_keyboard': []})]


def test_long_text_is_split_into_chunks_each_under_the_chunk_size(monkeypatch):
    calls = []

    def fake_send(text, reply_markup=None):
        calls.append((text, reply_markup))
        return len(calls)
    monkeypatch.setattr(telegram, 'send', fake_send)
    text = 'x' * 10000

    ids = telegram.send_long(text, chunk_size=3500)

    assert len(calls) == 3  # 3500 + 3500 + 3000
    assert all(len(c[0]) <= 3500 for c in calls)
    assert ''.join(c[0] for c in calls) == text
    assert ids == [1, 2, 3]


def test_only_the_last_chunk_gets_the_reply_markup(monkeypatch):
    calls = []
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: calls.append((text, reply_markup)) or 1)
    rm = {'inline_keyboard': [[{'text': 'x', 'callback_data': 'y'}]]}

    telegram.send_long('x' * 7000, reply_markup=rm, chunk_size=3500)

    assert len(calls) == 2
    assert calls[0][1] is None
    assert calls[1][1] == rm


def test_a_failed_middle_chunk_does_not_abort_the_rest(monkeypatch):
    responses = iter([1, None, 3])
    monkeypatch.setattr(telegram, 'send', lambda text, reply_markup=None: next(responses))

    ids = telegram.send_long('x' * 10000, chunk_size=3500)

    assert ids == [1, 3]  # the middle chunk's failed send is skipped, not fatal
