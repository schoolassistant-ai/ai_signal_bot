"""A49: the startup waits for the LIVE spot mini-ticker to cover the universe (SPOTFEED_STARTUP_WAIT_S > 0), not for the ticker restored from disk. No network."""
import inspect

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


def _feed(ready_after):
    f = spotfeed.SpotFeed.__new__(spotfeed.SpotFeed)
    clk = _Clock()
    f.universe = lambda: [{'symbol': 'BTCUSDT'}] if clk.t >= ready_after else None
    return f, clk


def test_waits_for_the_live_universe_and_gives_up_at_the_limit():
    f, clk = _feed(3.0)
    assert f.wait_universe(30, sleep=clk.sleep, clock=clk) is True and 3.0 <= clk.t < 4.0
    f, clk = _feed(99.0)
    assert f.wait_universe(30, sleep=clk.sleep, clock=clk) is False and 30.0 <= clk.t < 31.0


def test_a_failing_universe_never_raises():
    f, clk = _feed(0)
    f.universe = lambda: 1 / 0
    assert f.wait_universe(2, sleep=clk.sleep, clock=clk) is False


def test_default_keeps_the_old_wait():
    assert config.SPOTFEED_STARTUP_WAIT_S == 0
    src = inspect.getsource(bot.main)
    assert 'if config.SPOTFEED_STARTUP_WAIT_S > 0:' in src and '_sf.wait_ready(10.0)' in src
