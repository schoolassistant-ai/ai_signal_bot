"""Branch A2 (LOW): /s dashboard, testnet hidden from /status and /stats, /help + /more, quiet (silent) vs loud messages, one startup message."""
import inspect
import re

import pytest

import account_sync
import bot
import config
import execution
import journal
import telegram
import trades
from test_a1_safety import Ex, _open_sig, LIVE  # noqa: F401
from test_execution import _setup, _signal  # noqa: F401


@pytest.fixture
def out(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or [1])
    return sent


def _msg(txt):
    bot.handle_message({'text': txt, 'from': {'id': 555}, 'chat': {'id': 555}})


def _live_open(sym='AAAUSDT', sl=True):
    s = _signal(symbol=sym, base=sym[:-4])
    s['live_status'], s['user_status'] = 'open', 'taken'
    s['entry_time'] = trades.utcnow().isoformat()
    if sl:
        s['live_sl_client_algo_id'] = f"{s['id']}-SL"
    return s


def _row(sym, pnl):
    return {'symbol': sym, 'position_side': 'BOTH', 'position_amt': 2.0, 'entry_price': 100.0, 'mark_price': 101.0, 'liquidation_price': 50.0,
            'leverage': 5, 'margin_type': 'ISOLATED', 'unrealized_pnl': pnl, 'update_time': 1}


# ------------------------------------------------------------------ /s
def test_the_dashboard_is_one_message_with_everything_and_rtl_safe_numbers(monkeypatch, out):
    s, bad = _live_open('AAAUSDT'), _live_open('BBBUSDT', sl=False)
    done = _signal(symbol='CCCUSDT', base='CCC')
    done.update(live_status='closed', live_realized_R=-1.05, live_closed_at='2026-11-25T09:00:00')
    bot.STATE['open'], bot.STATE['closed'] = [s, bad], [done]
    bot.STATE['mode'] = 'AUTO'
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [_row('AAAUSDT', 1.234), _row('BBBUSDT', -0.5)])
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (311.2, 'binance'))
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: 308.15)
    _msg('/s')
    assert len(out) == 1
    t = out[0]
    assert 'AAAUSDT' in t and 'SL ✅' in t and '🚨 من غير SL' in t and '<code>‎+1.23$</code>' in t and '<code>‎-0.50$</code>' in t
    assert '<code>‎2/' in t and '<code>‎-3R</code>' in t and '<code>‎-1.05R</code>' in t and '+1.0%' in t and 'وقف الأمان' in t


@pytest.mark.parametrize('cmd,is_dashboard', [('/s', True), ('/s@mybot', True), ('/S', True), ('/status', False), ('/stats', False), ('/shadow', False), ('/start', False)])
def test_only_the_exact_s_command_opens_the_dashboard(monkeypatch, out, cmd, is_dashboard):
    seen = []
    monkeypatch.setattr(bot, '_dashboard_text', lambda: seen.append(1) or 'DASH')
    monkeypatch.setattr(bot, '_liq_status_line', lambda: 'liq')
    try:
        _msg(cmd)
    except Exception:
        pass                                                                          # the other commands may need a live exchange: only the routing is under test
    assert bool(seen) is is_dashboard


def test_the_dashboard_survives_an_exchange_outage(monkeypatch, out):
    bot.STATE['open'], bot.STATE['closed'] = [_live_open()], []
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('down')))
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (_ for _ in ()).throw(RuntimeError('down')))
    _msg('/s')
    assert 'AAAUSDT' in out[0] and '؟' in out[0]


# ------------------------------------------------------------------ testnet hidden
def test_status_hides_testnet_unless_asked(monkeypatch, out):
    t = _signal(symbol='TTTUSDT', base='TTT')
    t['exec_status'], t['user_status'] = 'open', 'skipped'
    t['entry_time'] = trades.utcnow().isoformat()
    bot.STATE['open'], bot.STATE['closed'] = [t], []
    monkeypatch.setattr(bot, '_liq_status_line', lambda: 'liq')
    monkeypatch.setattr(execution.be, 'position_risk', lambda symbol=None: [_row('TTTUSDT', 0.1)])
    _msg('/status')
    assert 'TTTUSDT' not in out[-1] and 'Testnet' not in out[-1]
    _msg('/status testnet')
    assert 'TTTUSDT' in out[-1] and 'Testnet' in out[-1]


def test_stats_hides_testnet_unless_asked(monkeypatch, out):
    monkeypatch.setattr(execution, 'enabled', lambda ctx=None: True)
    monkeypatch.setattr(execution, 'stats_text', lambda st, days=None, ctx=execution._TESTNET_CTX: 'TESTNET STATS' if ctx is execution._TESTNET_CTX else 'LIVE STATS')
    _msg('/stats')
    assert 'TESTNET STATS' not in out[-1]
    _msg('/stats testnet')
    assert 'TESTNET STATS' in out[-1]


# ------------------------------------------------------------------ help
def test_help_is_short_and_more_has_the_rest(out):
    _msg('/help')
    cmds = re.findall(r'^/(\w+)', out[-1], re.M)
    assert cmds == ['s', 'status', 'stats', 'close', 'mode', 'pause', 'resume', 'stop_all', 'more']
    assert '/import_model' not in out[-1] and len(out[-1]) < 700
    _msg('/start')
    assert out[-1] == out[-2]
    _msg('/more')
    assert '/import_model' in out[-1] and '/reset_baseline' in out[-1] and '/stop_all' in out[-1] and '/mode' in out[-1]


# ------------------------------------------------------------------ loud vs quiet
def test_quiet_sets_disable_notification_only_inside_the_block(monkeypatch):
    posted = []

    class R:
        status_code = 200

        def json(self):
            return {'result': {'message_id': 7}}
    monkeypatch.setattr(config, 'DRY_RUN', False)
    monkeypatch.setattr(config, 'TELEGRAM_BOT_TOKEN', 'x')
    monkeypatch.setattr(telegram.requests, 'post', lambda url, json=None, timeout=0: posted.append(json) or R())
    monkeypatch.setattr(telegram, '_log_sent', lambda *a, **k: None)
    telegram.send('loud 1')
    with telegram.quiet():
        telegram.send('quiet')
        with telegram.quiet():
            telegram.send('quiet nested')
        telegram.send('still quiet')
    telegram.send('loud 2')
    assert [bool(p.get('disable_notification')) for p in posted] == [False, True, True, True, False]


def _close_env(monkeypatch, r):
    flags = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: flags.append((text, getattr(telegram._quiet, 'v', False))) or 1)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    monkeypatch.setattr(journal, 'resolve_close', lambda sig, p, fsym: sig.update({f'{p}_realized_R': r, f'{p}_realized_pnl_usdt': r}))
    Ex(monkeypatch, execution.live_be)
    return flags


@pytest.mark.parametrize('r', [1.5, 0.0, -1.05, None])
def test_every_live_close_message_rings_win_or_loss(monkeypatch, r):
    """Ahmed's decision 2026-11-27 (it replaces 'a winning close is silent'): the 🏁 close message is never inside telegram.quiet(); only partial TP-leg messages stay quiet."""
    flags = _close_env(monkeypatch, r)
    s = _open_sig(LIVE)
    execution._finalize_close(s, 'AAAUSDT', LIVE)
    assert [q for t, q in flags if '🏁' in t] == [False]


def test_an_unknown_result_still_rings(monkeypatch):
    flags = _close_env(monkeypatch, None)
    s = _open_sig(LIVE)
    execution._finalize_close(s, 'AAAUSDT', LIVE)
    assert [q for t, q in flags if '🏁' in t] == [False]


def test_alerts_are_never_inside_a_quiet_block():
    """The words of an alert must not sit under telegram.quiet() anywhere in the code (a muted alert is the one failure this must never cause)."""
    for mod in (bot, execution):
        src = inspect.getsource(mod)
        for m in re.finditer(r'with \(?telegram\.quiet\(\)[^\n]*:\n((?:[ ]{8,}[^\n]*\n)+)', src):
            assert not re.search(r'🚨|URGENT|SL missing|مقدرناش', m.group(1)), m.group(1)[:200]


# ------------------------------------------------------------------ one startup message
def test_main_sends_one_startup_message_not_two():
    src = inspect.getsource(bot.main)
    block = src[src.index('if _STARTUP_MODE_RESET:'):src.index('startup_text = ')]
    assert 'telegram.send' not in block                          # the resume / reset notice is built there, folded into startup_text, never sent on its own
    assert src.count('telegram.send(startup_text)') == 1
    assert 'startup_mode_note' in src[src.index('startup_text = '):src.index('telegram.send(startup_text)')]


# ------------------------------------------------------------------ safety-review fixes
def test_the_dashboard_never_does_network_work_while_holding_the_trades_lock(monkeypatch, out):
    """live_equity_baseline can page through the income history and updates the baseline cursor: it must run outside trades.LOCK."""
    bot.STATE['open'], bot.STATE['closed'] = [_live_open()], []
    held = []
    monkeypatch.setattr(execution, 'live_equity_baseline', lambda st: held.append(trades.LOCK.locked()) or 308.15)
    monkeypatch.setattr(execution.live_be, 'position_risk', lambda symbol=None: [_row('AAAUSDT', 1.0)])
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (310.0, 'binance'))
    _msg('/s')
    assert held == [False] and out


def test_a_startup_message_that_did_not_arrive_keeps_the_mode_notice_for_a_separate_send():
    src = inspect.getsource(bot.main)
    k = src.index('sent_id = telegram.send(startup_text)')
    tail = src[k:k + 600]
    assert 'if sent_id:' in tail and tail.index('if sent_id:') < tail.index('startup_mode_note = None')          # the note is cleared ONLY when the send really returned a message id
    assert 'if startup_mode_note:' in src[k:] and 'telegram.send(startup_mode_note)' in src[k:]


def test_the_daily_report_is_quiet_and_the_shadow_command_is_not_wrapped():
    daily = inspect.getsource(bot.maybe_send_daily_report)
    assert 'with telegram.quiet()' in daily and daily.index('with telegram.quiet()') < daily.index('send_long(text)')
    assert 'telegram.quiet' not in inspect.getsource(bot._cmd_shadow)
