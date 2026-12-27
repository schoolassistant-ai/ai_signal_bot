"""A78: a failed signed Binance request must not carry '&signature=<hex>' into the error text (logs / Telegram). logsafe.scrub + the three request helpers. No network."""
import pytest

import binance_account as BA
import binance_execution as BE
import binance_live_execution as BL
import logsafe

HEX = 'f3a9c1d27b6e45a08c9d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b'
URL = f'https://fapi.binance.com/fapi/v3/account?timestamp=1&recvWindow=10000&signature={HEX}'


def test_scrub_blanks_only_the_signature_value():
    t = f'HTTPSConnectionPool: Max retries exceeded with url: {URL} (Caused by X)'
    out = logsafe.scrub(t)
    assert HEX not in out and 'signature=***' in out and 'timestamp=1&recvWindow=10000' in out and out.endswith('(Caused by X)')
    assert logsafe.scrub('no sig here') == 'no sig here' and logsafe.scrub(None) == 'None'
    assert logsafe.scrub(f'a SIGNATURE={HEX}&x=1') == 'a SIGNATURE=***&x=1'
    assert logsafe.scrub(ValueError(f'bad {URL}')).count(HEX) == 0


class Bad:
    def __init__(self, *a, **k):
        pass


@pytest.mark.parametrize('mod', [BA, BE, BL])
def test_the_final_error_of_each_request_helper_has_no_signature(monkeypatch, mod):
    monkeypatch.setattr(mod, 'enabled', lambda: True)
    monkeypatch.setattr(mod, '_sign', lambda params, *a, **k: 'timestamp=1&signature=' + HEX)
    monkeypatch.setattr(mod.time, 'sleep', lambda s: None)

    def boom(*a, **k):
        raise RuntimeError(f'500 Server Error for url: {URL}')
    monkeypatch.setattr(mod.S, 'request', boom)
    with pytest.raises(RuntimeError) as ei:
        mod._request('GET', '/fapi/v3/account', tries=2)
    assert HEX not in str(ei.value) and 'signature=***' in str(ei.value) and 'request failed GET /fapi/v3/account' in str(ei.value)
