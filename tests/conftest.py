"""Shared test setup. Sets env vars BEFORE importing any project module, since config.py
reads os.environ at import time. Every test gets an isolated temp DATA_DIR (no real state.json
is ever touched) and DRY_RUN=true (no real Telegram calls are ever made)."""
import os
import shutil
import sys
import tempfile

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

_TEST_DATA_DIR = tempfile.mkdtemp(prefix='signal_bot_test_')
os.environ.setdefault('DRY_RUN', 'true')
os.environ.setdefault('DATA_DIR', _TEST_DATA_DIR)
os.environ.setdefault('TELEGRAM_CHAT_ID', '555')
os.environ.setdefault('TELEGRAM_BOT_TOKEN', '')
os.environ.setdefault('MAX_OPEN', '5')
os.environ.setdefault('MAX_PENDING', '5')
os.environ.setdefault('ENTRY_WINDOW_HOURS', '2')


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


@pytest.fixture
def fresh_state():
    """A clean {'open': [], 'closed': []} dict, independent of the module-level bot.STATE."""
    return {'open': [], 'closed': []}


@pytest.fixture(scope='session')
def real_klines():
    """Real closed 1H candles for BTC + a few liquid alts, fetched once per test session.
    Used by the no-lookahead and feature/meta tests. Needs network access to Binance."""
    import binance
    import config
    symbols = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT']
    out = {}
    for s in symbols:
        out[s] = binance.klines(s, config.MIN_BARS + 400)
    return out


@pytest.fixture(scope='session')
def real_btc_frame(real_klines):
    import features as F
    return F.btc_frame(real_klines['BTCUSDT'])


@pytest.fixture(autouse=True)
def _stub_futures_prices(request, monkeypatch):
    """bot.run_cycle() fetches futures AND spot prices every cycle (for the scale/mismatch
    check). Real network access must stay opt-in (via a 'live' test explicitly mocking/calling
    it), so every other test gets empty price maps by default - meaning price_scale defaults to
    1 and nothing is excluded, exactly matching pre-this-feature behavior."""
    if 'live' in request.keywords or 'replay' in request.keywords:
        yield
        return
    import binance
    monkeypatch.setattr(binance, 'futures_prices', lambda: {})
    monkeypatch.setattr(binance, 'spot_prices', lambda: {})
    yield


@pytest.fixture(autouse=True)
def _telegram_defaults(monkeypatch, tmp_path):
    """The testnet engine's Telegram messages are OFF by default in production (TESTNET_NOTIFY=off); the existing engine tests assert on those messages, so they run with it ON
    (tests of the OFF behaviour set it explicitly). The send log never writes into the real state directory during a test."""
    import config
    monkeypatch.setattr(config, 'TESTNET_NOTIFY', 'on')
    monkeypatch.setattr(config, 'TELEGRAM_SEND_LOG', False)
    yield


@pytest.fixture(autouse=True)
def _callbacks_come_from_the_owner(monkeypatch):
    """A73: handle_callback itself now requires the sender (callback.from) to be the owner; real Telegram always sends it, but most older tests build a bare callback. Those get the
    owner as sender here; a test that sets 'from' itself (a non-owner) is passed through untouched, and `bot.handle_callback.__wrapped__` is the real function."""
    import bot
    import config
    orig = bot.handle_callback

    def wrapped(cq):
        if isinstance(cq, dict) and 'from' not in cq and str(config.TELEGRAM_CHAT_ID or '').strip().isdigit():
            cq = dict(cq, **{'from': {'id': int(str(config.TELEGRAM_CHAT_ID).strip())}})
        return orig(cq)
    wrapped.__wrapped__ = orig
    monkeypatch.setattr(bot, 'handle_callback', wrapped)
    yield


@pytest.fixture(autouse=True)
def isolate_bot_state():
    """bot.STATE is a module-level singleton loaded once at import time. Tests that import bot
    and use its handlers should not leak signals (or pause/report bookkeeping) between tests, so
    reset it before each test."""
    try:
        import bot
        bot.STATE['open'] = []
        bot.STATE['closed'] = []
        bot.STATE.pop('paused', None)
        bot.STATE.pop('pause_reason', None)
        bot.STATE.pop('last_daily_report_date', None)
        bot.STATE.pop('last_price_check_warning', None)
        bot.STATE.pop('manual_positions', None)
        bot.STATE['mode'] = 'MANUAL'  # phase 3: never sticky across tests either, same as a restart
        bot.STATE.pop('default_exit_plan', None)  # exit plans: same reasoning, never sticky across tests
        bot.STATE.pop('_last_shutdown_reason', None)
        bot.STATE.pop('_last_shutdown_at', None)
        bot.STATE.pop('live_equity_baseline', None)
        bot.STATE.pop('live_equity_baseline_set_at_ms', None)
        bot.STATE.pop('live_equity_baseline_source', None)
        bot.SHUTDOWN.clear()  # a test that simulates SIGTERM must not leak it into the next test
        bot._SIGTERM_RECEIVED['v'] = False
        bot._STARTUP_MODE_RESET = None
        bot._STARTUP_SHUTDOWN_AT = None
        bot._save_failed_alerted['v'] = False
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _reset_status_export_hc_cache():
    """A52: the healthchecks read is cached for 5 minutes in production; every test starts with an empty cache."""
    try:
        import status_export
        status_export._HC.update(at=0.0, val=None)
    except Exception:  # noqa: BLE001
        pass
    yield
