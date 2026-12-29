"""monthly_job.chat_send: every message is checked, a 429 waits once, a failed part does not drop the rest, a long report is one document, the credential is never logged. No network."""
import monthly_job as M

AUTH = 'SECRETVALUE123'


class R:
    def __init__(self, code=200, body=None):
        self.status_code, self._b = code, body

    def json(self):
        if self._b is None:
            raise ValueError
        return self._b


def run(text, replies, **kw):
    calls, logs, sleeps = [], [], []

    def post(url, **k):
        calls.append((url, k))
        x = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(x, Exception):
            raise x
        return x
    out = M.chat_send(text, AUTH, '42', post=post, sleep=sleeps.append, log=logs.append, **kw)
    return out, calls, logs, sleeps


def test_short_text_is_one_checked_message():
    out, calls, logs, sleeps = run('hello', [R(200)])
    assert out == dict(parts=1, sent=1, failed=[], as_document=False) and len(calls) == 1 and logs == [] and calls[0][0].endswith('/sendMessage')


def test_http_errors_are_logged_with_telegram_description_and_the_rest_still_goes_out():
    text = '\n'.join('x' * 3000 for _ in range(3))                   # 3 parts
    out, calls, logs, sleeps = run(text, [R(200), R(400, {'description': 'Bad Request: chat not found'}), R(200)])
    assert out['sent'] == 2 and len(calls) == 3 and 'part 2/3: HTTP 400 Bad Request: chat not found' in logs[0] and 'sent 2 of 3 parts' in logs[0]
    assert sleeps == [M.CHAT_PACE_S, M.CHAT_PACE_S]


def test_429_waits_retry_after_once_then_succeeds():
    out, calls, logs, sleeps = run('hello', [R(429, {'description': 'Too Many Requests', 'parameters': {'retry_after': 7}}), R(200)])
    assert out['sent'] == 1 and not out['failed'] and sleeps == [8] and len(calls) == 2


def test_an_exception_logs_only_its_class_never_the_credential():
    err = ConnectionError(f'HTTPSConnectionPool: url /bot{AUTH}/sendMessage failed')
    out, calls, logs, sleeps = run('hello', [err])
    assert out['sent'] == 0 and 'ConnectionError' in logs[0] and AUTH not in logs[0] and AUTH not in str(out)


def test_description_cannot_leak_the_credential():
    out, calls, logs, sleeps = run('hello', [R(401, {'description': f'Unauthorized {AUTH}'})])
    assert AUTH not in logs[0] and 'HTTP 401' in logs[0]


def test_a_long_report_goes_as_one_document_and_falls_back_to_the_head_when_that_fails():
    text = '\n'.join('y' * 3400 for _ in range(30))                  # 30 parts > CHAT_PARTS_MAX
    out, calls, logs, sleeps = run(text, [R(200)])
    assert out['as_document'] and out['sent'] == 30 and len(calls) == 1 and calls[0][0].endswith('/sendDocument') and logs == []
    out2, calls2, logs2, _ = run(text, [R(413, {'description': 'Request Entity Too Large'})] + [R(200)] * M.CHAT_PARTS_MAX)
    assert not out2['as_document'] and out2['sent'] == M.CHAT_PARTS_MAX and out2['failed'][0].startswith('document: HTTP 413') and 'sent 12 of 30 parts' in logs2[0]


def test_the_notifier_never_raises_and_is_silent_without_config(monkeypatch, capsys):
    import train_futures as T
    monkeypatch.delenv(T.RESEARCH_AUTH_VAR, raising=False)
    monkeypatch.delenv('RESEARCH_CHAT_ID', raising=False)
    M.telegram_notifier()('text')
    assert 'research chat not configured' in capsys.readouterr().out
