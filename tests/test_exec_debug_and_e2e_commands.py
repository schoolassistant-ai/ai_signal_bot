"""bot.py's /exec_debug (read-only diagnostic) and /e2e (testnet-only, confirm-gated integration
check) commands - added after a real incident where a redeploy couldn't be diagnosed without
railway CLI access. /exec_debug must never place or cancel anything; /e2e must never run outside
testnet and must never run without an explicit confirm."""
import binance_execution as be
import bot
import config
import execution
from test_mode import _capture_telegram
from test_production_bugs import cq


def _signal(symbol='PEPEUSDT', entry=100.0):
    import trades
    from datetime import timedelta
    t0 = trades.utcnow() - timedelta(minutes=30)
    return trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t0, entry, 2.0, 0.5, symbol)


# ---------------- /exec_debug ----------------

def test_exec_debug_with_no_args_shows_usage(monkeypatch):
    sent, _, _ = _capture_telegram(monkeypatch)
    bot.handle_message({'text': '/exec_debug', 'chat': {'id': '555'}})
    assert len(sent) == 1
    assert 'SYMBOL' in sent[0][0]


def test_exec_debug_defaults_to_testnet(monkeypatch):
    sent, _, _ = _capture_telegram(monkeypatch)
    calls = []
    monkeypatch.setattr(execution, 'debug_orders_text',
                        lambda symbol, st, ctx=execution._TESTNET_CTX: calls.append((symbol, ctx)) or 'REPORT')
    bot.handle_message({'text': '/exec_debug PEPEUSDT', 'chat': {'id': '555'}})
    assert calls == [('PEPEUSDT', execution._TESTNET_CTX)]
    assert sent[0][0] == 'REPORT'


def test_exec_debug_live_arg_uses_live_ctx(monkeypatch):
    sent, _, _ = _capture_telegram(monkeypatch)
    calls = []
    monkeypatch.setattr(execution, 'debug_orders_text',
                        lambda symbol, st, ctx=execution._TESTNET_CTX: calls.append((symbol, ctx)) or 'REPORT')
    bot.handle_message({'text': '/exec_debug pepeusdt live', 'chat': {'id': '555'}})
    assert calls == [('PEPEUSDT', execution._LIVE_CTX)]


def test_exec_debug_command_never_writes_to_the_exchange(monkeypatch):
    """Integration-level proof, on top of debug_orders_text's own dedicated test: going through
    the full /exec_debug command path never risks a write."""
    def _boom(*a, **k):
        raise AssertionError('/exec_debug must never call a write-capable function')
    for name in ('new_order', 'new_algo_order', 'cancel_order', 'cancel_all_open_orders',
                'cancel_all_algo_open_orders', 'set_margin_type', 'set_leverage'):
        monkeypatch.setattr(be, name, _boom)
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    _capture_telegram(monkeypatch)

    bot.handle_message({'text': '/exec_debug PEPEUSDT', 'chat': {'id': '555'}})  # must not raise


# ---------------- /e2e ----------------

def test_e2e_refuses_outside_testnet_mode(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'off')
    sent, _, _ = _capture_telegram(monkeypatch)

    bot.handle_message({'text': '/e2e', 'chat': {'id': '555'}})

    assert len(sent) == 1
    assert sent[0][1] is None  # no confirm buttons - refused outright
    assert "EXECUTION_MODE" in sent[0][0]


def test_e2e_in_testnet_mode_asks_for_confirmation_first(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    sent, _, _ = _capture_telegram(monkeypatch)
    run_calls = []
    import testnet_e2e
    monkeypatch.setattr(testnet_e2e, 'run_e2e', lambda *a, **k: run_calls.append(1) or (True, []))

    bot.handle_message({'text': '/e2e BTCUSDT', 'chat': {'id': '555'}})

    assert run_calls == []  # NOT run yet - only asked
    assert len(sent) == 1
    buttons = sent[0][1]['inline_keyboard'][0]
    assert buttons[0]['callback_data'] == 'e2e_confirm_yes:BTCUSDT'
    assert buttons[1]['callback_data'] == 'e2e_confirm_no:x'


def test_e2e_picks_a_free_symbol_automatically_with_no_symbol_given(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    sent, _, _ = _capture_telegram(monkeypatch)

    bot.handle_message({'text': '/e2e', 'chat': {'id': '555'}})

    assert sent[0][1]['inline_keyboard'][0][0]['callback_data'] == 'e2e_confirm_yes:AUTO'
    assert sent[0][0] == ('🧪 هيفتح صفقة تستنت صغيرة حقيقية على عملة فاضية (من غير أي صفقة أو أوامر) هيختارها تلقائياً '
                          'عشان يتأكد من السلسلة كاملة (دخول/SL/TP/قفل/تنضيف) وهيقفلها تاني فوراً. مؤكد؟')


def test_e2e_confirm_yes_runs_it_and_reports_the_checks(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    sent, edited, answered = _capture_telegram(monkeypatch)
    import testnet_e2e
    fake_results = [(True, 'step one', ''), (False, 'step two', 'boom')]
    monkeypatch.setattr(testnet_e2e, 'run_e2e', lambda ctx, client, symbol, printer=None: (False, fake_results))

    bot.handle_callback(cq('PEPEUSDT', 'e2e_confirm_yes'))

    assert len(edited) == 1
    text = edited[0][0]
    assert 'PEPEUSDT' in text
    assert 'step one' in text and 'step two' in text
    assert 'SOME FAILED' in text


def test_e2e_confirm_no_cancels_without_running_anything(monkeypatch):
    sent, edited, answered = _capture_telegram(monkeypatch)
    import testnet_e2e
    run_calls = []
    monkeypatch.setattr(testnet_e2e, 'run_e2e', lambda *a, **k: run_calls.append(1) or (True, []))

    bot.handle_callback(cq('x', 'e2e_confirm_no'))

    assert run_calls == []
    assert len(edited) == 1
    assert 'إلغاء' in edited[0][0] or 'الغاء' in edited[0][0]


def test_e2e_confirm_yes_never_raises_when_run_e2e_itself_crashes(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    sent, edited, answered = _capture_telegram(monkeypatch)
    import testnet_e2e
    monkeypatch.setattr(testnet_e2e, 'run_e2e', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('network down')))

    bot.handle_callback(cq('PEPEUSDT', 'e2e_confirm_yes'))  # must not raise

    assert len(edited) == 1
    assert 'crashed' in edited[0][0]


def test_e2e_confirm_yes_is_refused_when_the_mode_is_no_longer_testnet(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'off')
    sent, edited, answered = _capture_telegram(monkeypatch)
    import testnet_e2e
    run_calls = []
    monkeypatch.setattr(testnet_e2e, 'run_e2e', lambda *a, **k: run_calls.append(1) or (True, []))

    bot.handle_callback(cq('PEPEUSDT', 'e2e_confirm_yes'))

    assert run_calls == []
    assert len(edited) == 1 and "EXECUTION_MODE='off'" in edited[0][0]
