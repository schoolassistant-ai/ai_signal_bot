"""A49: the startup waits for the LIVE spot mini-ticker to cover the universe (SPOTFEED_STARTUP_WAIT_S > 0), not for the ticker restored from disk.
No network: the readiness check is the cheap part of universe() (no futures exchangeInfo call)."""
import inspect
import threading

import bot
import config
import spotfeed


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _feed(ready_after, n=4):
    f = spotfeed.SpotFeed.__new__(spotfeed.SpotFeed)
    clk = _Clock()
    f.info = {f'C{i}USDT': {} for i in range(n)}
    f.ticker_fresh = lambda: clk.t >= ready_after                      # the restored copy is stale until live data arrives
    f._fresh_ticks = lambda age: {s: (1.0, 1.0, 0.0) for s in f.info}
    f.universe = lambda: (_ for _ in ()).throw(AssertionError('universe() must not be called: it may send /fapi exchangeInfo'))
    return f, clk


def test_waits_for_the_live_ticker_and_gives_up_at_the_limit():
    f, clk = _feed(3.0)
    assert f.wait_universe(30, sleep=clk.sleep, clock=clk) is True and 3.0 <= clk.t < 4.0
    f, clk = _feed(99.0)
    assert f.wait_universe(30, sleep=clk.sleep, clock=clk) is False and 30.0 <= clk.t < 31.0


def test_coverage_and_missing_info_keep_waiting():
    f, clk = _feed(0.0)
    f._fresh_ticks = lambda age: {'C0USDT': (1.0, 1.0, 0.0)}           # 1 of 4 < 50 %
    assert f.wait_universe(2, sleep=clk.sleep, clock=clk) is False
    f, clk = _feed(0.0)
    f.info = {}
    assert f.wait_universe(2, sleep=clk.sleep, clock=clk) is False


def test_sigterm_ends_the_wait_and_errors_never_raise():
    f, clk = _feed(99.0)
    stop = threading.Event()
    stop.set()
    assert f.wait_universe(60, sleep=clk.sleep, clock=clk, stop=stop) is False and clk.t == 0.0
    f, clk = _feed(0.0)
    f.ticker_fresh = lambda: 1 / 0
    assert f.wait_universe(2, sleep=clk.sleep, clock=clk) is False


def test_default_keeps_the_old_wait_and_the_value_is_capped(monkeypatch):
    assert config.SPOTFEED_STARTUP_WAIT_S == 0
    assert "SPOTFEED_STARTUP_WAIT_S = min(max(_i('SPOTFEED_STARTUP_WAIT_S', 0), 0), 120)" in open('config.py', encoding='utf-8').read()
    src = inspect.getsource(bot.main)
    assert 'if config.SPOTFEED_STARTUP_WAIT_S > 0:' in src and '_sf.wait_ready(10.0)' in src and 'stop=SHUTDOWN' in src
