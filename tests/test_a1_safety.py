"""Branch A1 (HIGH tier): F1 double flat read before the SL/TPs are cancelled, F3 /stop_all (PANIC_EXTENDED), F2 /close on a live position (CLOSE_LIVE_COMMAND).
No network: the exchange modules are replaced by a small stateful fake. Also pins the order-type invariant: no order the bot places can OPEN a position except the entry."""
import ast
import os
import threading
import time

import pytest

import binance_execution as be
import bot
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401  (autouse exchange mocks + signal builder)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTNET, LIVE = execution._TESTNET_CTX, execution._LIVE_CTX
ENGINES = [pytest.param((TESTNET, be, 'testnet'), id='testnet'), pytest.param((LIVE, execution.live_be, 'live'), id='live')]


class Ex:
    """Stateful fake of one exchange module: positions, resting orders and algo orders per symbol; every write is recorded in `calls`."""

    def __init__(self, monkeypatch, mod):
        self.pos, self.orders, self.algos, self.calls, self.reads = {}, {}, {}, [], []
        self.fail_reads = False
        self.fail_listing = False
        self.fail_cancel = False
        self.close_works = True
        for n in ('position_risk', 'open_orders', 'open_algo_orders', 'new_order', 'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders', 'cancel_all_algo_open_orders'):
            monkeypatch.setattr(mod, n, getattr(self, '_' + n))

    def add(self, sym, amt, orders=(), algos=()):
        self.pos[sym] = amt
        for cid in orders:
            self.orders.setdefault(sym, {})[cid] = {'clientOrderId': cid, 'type': 'LIMIT'}
        for cid in algos:
            self.algos.setdefault(sym, {})[cid] = {'clientAlgoId': cid, 'orderType': 'STOP_MARKET', 'algoStatus': 'NEW'}

    def _position_risk(self, symbol=None):
        self.reads.append(symbol)
        if self.fail_reads:
            raise RuntimeError('429')
        return [{'symbol': s, 'position_amt': a, 'entry_price': 100.0, 'mark_price': 101.0, 'unrealized_pnl': 1.5} for s, a in self.pos.items()
                if a and (symbol is None or s == symbol)]

    def _open_orders(self, symbol):
        if self.fail_listing:
            raise RuntimeError('listing down')
        return list(self.orders.get(symbol, {}).values())

    def _open_algo_orders(self, symbol):
        if self.fail_listing:
            raise RuntimeError('listing down')
        return list(self.algos.get(symbol, {}).values())

    def _new_order(self, symbol, side, order_type, quantity=None, reduce_only=None, **k):
        assert order_type == 'MARKET' and reduce_only is True                       # a close is ALWAYS reduceOnly
        self.calls.append(('close', symbol, side, quantity))
        if self.close_works:
            self.pos[symbol] = 0.0
        return {}

    def _cancel_order(self, symbol, cid):
        self.calls.append(('cancel_order', symbol, cid))
        if self.fail_cancel:
            raise RuntimeError('cancel down')
        self.orders.get(symbol, {}).pop(cid, None)

    def _cancel_algo_order(self, cid):
        self.calls.append(('cancel_algo', cid))
        if self.fail_cancel:
            raise RuntimeError('cancel down')
        for d in self.algos.values():
            d.pop(cid, None)

    def _cancel_all_open_orders(self, symbol):
        self.calls.append(('cancel_all_orders', symbol))
        self.orders.pop(symbol, None)

    def _cancel_all_algo_open_orders(self, symbol):
        self.calls.append(('cancel_all_algos', symbol))
        self.algos.pop(symbol, None)

    def cancels(self):
        return [c for c in self.calls if c[0].startswith('cancel')]

    def closes(self):
        return [c for c in self.calls if c[0] == 'close']


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: out.append(text) or 1)
    monkeypatch.setattr(execution, '_record_exit', lambda *a, **k: '')
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    return out


@pytest.fixture
def sleeps(monkeypatch):
    out = []
    monkeypatch.setattr(execution.time, 'sleep', lambda s: out.append(s))
    return out


def _open_sig(ctx, sym='AAAUSDT'):
    s = _signal(symbol=sym, base=sym[:-4])
    s[f'{ctx.field_prefix}_status'] = 'open'
    return s


# =============================================================== defaults
def test_defaults_are_safe():
    assert config.FINALIZE_DOUBLE_FLAT == 'off' and config.PANIC_EXTENDED is False
    assert config.CLOSE_LIVE_COMMAND == 'refuse'                       # a "closed" reply that leaves a live position open must not exist with nothing configured
    assert config.FLAT_CONFIRM_DELAY_S >= 2.0 and config.CLOSE_CONFIRM_TTL_S == 60
    for n in ('FINALIZE_DOUBLE_FLAT', 'PANIC_EXTENDED', 'CLOSE_LIVE_COMMAND'):
        assert n in config.FEATURE_FLAGS


# =============================================================== F1
@pytest.mark.parametrize('eng', ENGINES)
def test_f1_both_reads_flat_finalizes_once_and_cancels_only_the_signals_own_orders(eng, monkeypatch, sent, sleeps):
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', name)
    ex = Ex(monkeypatch, mod)
    s = _open_sig(ctx)
    sid = s['id']
    ex.add('AAAUSDT', 0.0, orders=[f'{sid}-TP2', 'manual-limit-1', 'OTHERUSDT-2026010100-TP1'], algos=[f'{sid}-SL', 'manual-stop'])
    s[f'{ctx.field_prefix}_sl_client_algo_id'] = f'{sid}-SL'
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'closed' and sum('🏁 AAAUSDT' in m for m in sent) == 1
    assert sleeps and min(sleeps) >= 2.0                                # the second read is >= 2 s after the first
    assert set(ex.orders['AAAUSDT']) == {'manual-limit-1', 'OTHERUSDT-2026010100-TP1'}      # nothing that is not this signal's own id was touched
    assert set(ex.algos['AAAUSDT']) == {'manual-stop'}
    assert not any(c[0] in ('cancel_all_orders', 'cancel_all_algos') for c in ex.calls)     # never a blanket per-symbol cancel on this path (also on testnet)
    assert ex.closes() == []                                            # finalize never closes anything
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert sum('🏁 AAAUSDT' in m for m in sent) == 1                    # idempotent


@pytest.mark.parametrize('eng', ENGINES)
def test_f1_a_wrong_first_read_leaves_the_position_protected(eng, monkeypatch, sent, sleeps):
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
    ex = Ex(monkeypatch, mod)
    s = _open_sig(ctx)
    ex.add('AAAUSDT', 3.0, orders=[f"{s['id']}-TP2"], algos=[f"{s['id']}-SL"])          # the first read said flat, the position is really there
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'open' and ex.cancels() == [] and sent == []
    assert ex.algos['AAAUSDT'] and ex.orders['AAAUSDT']                 # SL and TP untouched
    assert s[f'{ctx.field_prefix}_seen_amt'] == 3.0 and s.get(f'{ctx.field_prefix}_flat_misread') is True


@pytest.mark.parametrize('eng', ENGINES)
def test_f1_the_account_wide_list_alone_can_veto(eng, monkeypatch, sent, sleeps):
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
    ex = Ex(monkeypatch, mod)
    s = _open_sig(ctx)
    ex.add('AAAUSDT', 0.0, algos=[f"{s['id']}-SL"])
    real = ex._position_risk
    mod.position_risk = lambda symbol=None: [] if symbol else [{'symbol': 'AAAUSDT', 'position_amt': -2.0}]    # per-symbol says flat, the full list shows a short
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'open' and ex.cancels() == []


@pytest.mark.parametrize('eng', ENGINES)
def test_f1_a_failed_second_read_changes_nothing(eng, monkeypatch, sent, sleeps):
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
    ex = Ex(monkeypatch, mod)
    ex.fail_reads = True
    s = _open_sig(ctx)
    ex.add('AAAUSDT', 0.0, algos=[f"{s['id']}-SL"])
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'open' and ex.cancels() == [] and sent == []


@pytest.mark.parametrize('eng', ENGINES)
def test_f1_a_failed_order_listing_keeps_the_signal_open(eng, monkeypatch, sent, sleeps):
    """The old code treated a failed listing as 'nothing to cancel' and closed the signal, leaving a stale closePosition SL behind."""
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
    ex = Ex(monkeypatch, mod)
    s = _open_sig(ctx)
    ex.add('AAAUSDT', 0.0, algos=[f"{s['id']}-SL"])
    ex.fail_listing = True
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'open' and sent == []
    ex.fail_listing = False                                             # next pass: listing works -> finalized and the SL is gone
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'closed' and not ex.algos['AAAUSDT']


@pytest.mark.parametrize('eng', ENGINES)
def test_f1_a_failed_cancel_keeps_the_signal_open_so_a_stale_sl_is_retried(eng, monkeypatch, sent, sleeps):
    ctx, mod, name = eng
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
    ex = Ex(monkeypatch, mod)
    s = _open_sig(ctx)
    ex.add('AAAUSDT', 0.0, algos=[f"{s['id']}-SL"])
    ex.fail_cancel = True
    execution._finalize_close(s, 'AAAUSDT', ctx)
    assert s[f'{ctx.field_prefix}_status'] == 'open' and sent == []


def test_f1_flag_off_is_the_old_behaviour_exactly(monkeypatch, sent, sleeps):
    assert config.FINALIZE_DOUBLE_FLAT == 'off'
    ex = Ex(monkeypatch, be)
    s = _open_sig(TESTNET)
    ex.add('AAAUSDT', 0.0, orders=[f"{s['id']}-TP2"], algos=[f"{s['id']}-SL"])
    execution._finalize_close(s, 'AAAUSDT', TESTNET)
    assert s['exec_status'] == 'closed' and sleeps == [] and ex.reads == []        # no extra read, no delay
    assert ('cancel_all_orders', 'AAAUSDT') in ex.calls                           # the testnet blanket cancel, unchanged


def test_f1_the_flag_names_the_engine(monkeypatch, sent, sleeps):
    monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'live')
    ex = Ex(monkeypatch, be)
    s = _open_sig(TESTNET)
    ex.add('AAAUSDT', 5.0, algos=[f"{s['id']}-SL"])
    execution._finalize_close(s, 'AAAUSDT', TESTNET)                              # testnet not named: old single-read behaviour
    assert s['exec_status'] == 'closed' and sleeps == []


def test_f1_the_delay_has_a_floor_of_two_seconds():
    import importlib
    old = os.environ.get('FLAT_CONFIRM_DELAY_S')
    os.environ['FLAT_CONFIRM_DELAY_S'] = '0.1'
    try:
        assert importlib.reload(config).FLAT_CONFIRM_DELAY_S == 2.0
    finally:
        if old is None:
            os.environ.pop('FLAT_CONFIRM_DELAY_S')
        else:
            os.environ['FLAT_CONFIRM_DELAY_S'] = old
        importlib.reload(config)


# =============================================================== order-type invariant (point 2)
def test_every_order_the_bot_places_is_reduce_only_or_close_position_except_the_entry():
    """A leftover order can never OPEN a position: the only non-reduceOnly order in execution.py is the entry itself."""
    tree = ast.parse(open(os.path.join(ROOT, 'execution.py'), encoding='utf-8').read())
    seen = {'new_order': 0, 'new_algo_order': 0}
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        for c in [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in seen]:
            seen[c.func.attr] += 1
            kw = {k.arg: k.value for k in c.keywords}
            if c.func.attr == 'new_algo_order':
                assert isinstance(kw.get('close_position'), ast.Constant) and kw['close_position'].value is True, f'{fn.name}:{c.lineno} algo order without closePosition'
            elif fn.name != '_place_entry_idempotent':
                assert isinstance(kw.get('reduce_only'), ast.Constant) and kw['reduce_only'].value is True, f'{fn.name}:{c.lineno} order without reduceOnly'
    assert seen['new_order'] >= 4 and seen['new_algo_order'] >= 1       # the scan really found the call sites


# =============================================================== F3
def _bot_id(sym='BBBUSDT', hour='2026112405', suffix='-SL'):
    return f'{sym}-{hour}{suffix}'


def test_f3_untracked_bot_position_is_closed_and_a_missing_sl_is_reported_loudly(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    ex.add('BBBUSDT', 4.0, orders=[_bot_id(suffix='-TP2')])                        # a bot TP order, but NO stop order at all
    known = _signal(symbol='BBBUSDT', base='BBB')                                  # the state knows this signal (status error = not closed) -> that IS proof
    known['id'] = 'BBBUSDT-2026112405'
    known['live_status'] = 'error'
    res = execution.panic_extended({'open': [known], 'closed': []}, LIVE)
    assert list(res) == ['BBBUSDT'] and len(res.no_sl) == 1 and ex.pos['BBBUSDT'] == 0.0
    text = '\n'.join(execution.panic_report_lines(res))
    assert '🚨🚨' in text and 'BBBUSDT' in text and 'من غير SL' in text
    assert [c[2] for c in ex.cancels()] == [_bot_id(suffix='-TP2')]                 # only its own prefix cancelled


def test_f3_a_bare_bot_tp_of_a_signal_the_state_does_not_know_is_no_proof(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    ex.add('BBBUSDT', 4.0, orders=[_bot_id(suffix='-TP2')])                        # state lost/pruned + only a TP left: may be a manual position opened later
    res = execution.panic_extended({'open': [], 'closed': []}, LIVE)
    assert list(res) == [] and ex.calls == [] and ex.pos['BBBUSDT'] == 4.0        # NOT closed ...
    text = '\n'.join(execution.panic_report_lines(res))
    assert '🚨🚨' in text and 'BBBUSDT' in text and 'متقفلش' in text                 # ... but reported loudly


def test_f3_untracked_bot_position_with_its_sl_is_closed_quietly(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    ex.add('BBBUSDT', -4.0, orders=[_bot_id(suffix='-TP2')], algos=[_bot_id()])
    res = execution.panic_extended({'open': [], 'closed': []}, LIVE)
    assert list(res) == ['BBBUSDT'] and res.no_sl == [] and ex.closes()[0][2] == 'BUY'      # a SHORT is closed by a BUY, from the REAL position side
    assert execution.panic_report_lines(res) == []


def test_f3_a_manual_position_is_never_touched(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    ex.add('MANUSDT', 10.0, orders=['my-own-tp'], algos=['my-own-sl'])             # the user's orders: no bot id pattern anywhere
    ex.add('NOSLUSDT', 1.0)                                                         # a position with no orders at all
    res = execution.panic_extended({'open': [], 'closed': []}, LIVE)
    assert list(res) == [] and ex.calls == [] and ex.pos['MANUSDT'] == 10.0 and ex.pos['NOSLUSDT'] == 1.0
    lines = '\n'.join(execution.panic_report_lines(res))
    assert 'MANUSDT' in lines and 'NOSLUSDT' in lines and 'متلمستش' in lines


def test_f3_stale_bot_orders_of_a_closed_signal_are_no_proof_the_position_is_the_bots(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    old = _signal(symbol='BBBUSDT', base='BBB')
    old['live_status'] = 'closed'
    ex.add('BBBUSDT', 7.0, algos=[f"{old['id']}-SL"])                              # a leftover SL of a closed trade + a position the user opened by hand later
    res = execution.panic_extended({'open': [old], 'closed': []}, LIVE)
    assert list(res) == [] and ex.calls == [] and 'BBBUSDT' in '\n'.join(execution.panic_report_lines(res))


def test_f3_a_failed_close_is_reported_and_not_called_closed(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    ex.close_works = False
    s = _open_sig(LIVE)
    ex.add('AAAUSDT', 2.0, orders=[f"{s['id']}-TP2"], algos=[f"{s['id']}-SL"])
    ex.add('BBBUSDT', 4.0, algos=[_bot_id()])
    res = execution.panic_extended({'open': [s], 'closed': []}, LIVE)
    assert list(res) == [] and set(res.failed) == {'AAAUSDT', 'BBBUSDT'}
    assert ex.cancels() == [] and ex.algos['AAAUSDT'] and ex.algos['BBBUSDT']      # SL and TPs stay when a close is not confirmed
    assert 'لسه شغالين' in '\n'.join(execution.panic_report_lines(res))


def test_f3_an_entering_signal_with_a_real_position_is_adopted_then_closed(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    s = _signal(symbol='AAAUSDT', base='AAA')
    s['live_status'] = 'entering'
    ex.add('AAAUSDT', 2.0, algos=[f"{s['id']}-SL"])

    def adopt(st, sig, ctx):                                                       # the real recovery is covered by its own tests: here it adopts the position
        sig['live_status'] = 'open'
    monkeypatch.setattr(execution, '_recover_entering_one', adopt)
    res = execution.panic_extended({'open': [s], 'closed': []}, LIVE)
    assert list(res) == ['AAAUSDT'] and ex.pos['AAAUSDT'] == 0.0 and s['live_close_reason'] == 'panic'


def test_f3_an_entering_signal_with_no_position_is_settled_not_closed(monkeypatch, sent):
    monkeypatch.setattr(execution, 'reconcile', lambda st, ctx=None: None)
    ex = Ex(monkeypatch, execution.live_be)
    s = _signal(symbol='AAAUSDT', base='AAA')
    s['live_status'] = 'entering'
    monkeypatch.setattr(execution, '_recover_entering_one', lambda st, sig, ctx: sig.__setitem__('live_status', 'error'))
    res = execution.panic_extended({'open': [s], 'closed': []}, LIVE)
    assert list(res) == [] and res.failed == [] and ex.calls == []


def test_f3_live_panic_uses_the_extension_only_when_the_flag_is_on(monkeypatch):
    seen = []
    monkeypatch.setattr(execution, 'panic_extended', lambda st, ctx: seen.append('ext') or [])
    monkeypatch.setattr(execution, 'panic', lambda st, ctx=TESTNET: seen.append('old') or [])
    execution.live_panic({})
    monkeypatch.setattr(config, 'PANIC_EXTENDED', True)
    execution.live_panic({})
    assert seen == ['old', 'ext']


@pytest.mark.parametrize('cmd', ['/stop_all', '/panic_live'])
def test_f3_both_command_names_ask_for_the_same_confirmation(monkeypatch, cmd):
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    out = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: out.append((text, k.get('reply_markup'))) or 1)
    bot.handle_message({'text': cmd, 'from': {'id': 555}, 'chat': {'id': 555}})
    assert 'panic_live_confirm:yes' in str(out[0][1]) and 'MANUAL' in out[0][0]


def test_f3_testnet_panic_text_points_to_stop_all(monkeypatch):
    monkeypatch.setattr(execution, 'enabled', lambda ctx=None: True)
    out = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: out.append(text) or 1)
    bot.handle_message({'text': '/panic', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert '/stop_all' in out[0]


def test_f3_auto_is_switched_off_before_anything_is_closed_and_followups_are_scheduled(monkeypatch):
    order = []
    monkeypatch.setattr(bot, '_set_mode', lambda m: order.append(('mode', m)))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(bot, '_scheduled_followups', lambda fn, delays: order.append(('followups', tuple(delays))))
    monkeypatch.setattr(execution, 'live_panic', lambda st: order.append(('panic', bot.STATE.get('mode'))) or [])
    bot._run_panic(execution.live_panic, set_manual=True, followup_delays=bot.PANIC_FOLLOWUP_DELAYS_S)
    assert order[0] == ('mode', 'MANUAL') and order[-1][0] == 'panic' and ('followups', (15, 45)) in order


def test_f3_followup_sweeps_run_at_the_scheduled_delays(monkeypatch):
    slept, runs = [], []
    monkeypatch.setattr(bot.time, 'sleep', lambda s: slept.append(s))
    monkeypatch.setattr(bot, '_panic_followup', lambda fn, quiet_if_empty=False: runs.append(quiet_if_empty))
    threads = []
    real_thread = threading.Thread
    monkeypatch.setattr(bot.threading, 'Thread', lambda target=None, **k: threads.append(real_thread(target=target)) or threads[-1])
    bot._scheduled_followups(lambda st: [], (15, 45))                              # starts its own daemon thread
    threads[0].join(5)
    assert slept == [15, 30] and runs == [True, True]


def test_f3_the_loud_lines_reach_a_quiet_followup(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    res = execution.PanicResult()
    res.no_sl.append('BBBUSDT')
    monkeypatch.setattr(execution, 'live_panic', lambda st: res)
    bot._panic_followup(execution.live_panic, quiet_if_empty=True)
    assert len(sent) == 1 and 'BBBUSDT' in sent[0]
    res.no_sl.clear()
    res.untouched.append('MANUSDT (x)')
    sent.clear()
    bot._panic_followup(execution.live_panic, quiet_if_empty=True)
    assert sent == []                                                              # an info-only line stays quiet in a follow-up


# =============================================================== F2
def _live_sig(status='open', taken=True):
    s = _signal(symbol='AAAUSDT', base='AAA')
    s['live_status'] = status
    s['user_status'] = 'taken' if taken else 'pending'
    s['entry_time'] = trades.utcnow().isoformat()
    return s


@pytest.fixture
def chat(monkeypatch):
    out = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: out.append((text, k.get('reply_markup'))) or 1)
    edits = []
    monkeypatch.setattr(telegram, 'edit_message', lambda mid, text, reply_markup=None: edits.append(text))
    toasts = []
    monkeypatch.setattr(telegram, 'answer_callback', lambda cq_id, text='', **k: toasts.append(text))
    monkeypatch.setattr(bot, '_safe_save', lambda: None)
    monkeypatch.setattr(bot, '_position_price', lambda sig: 101.0)
    monkeypatch.setattr(bot, '_edit_or_retry_later', lambda *a, **k: None)
    bot._CLOSE_CONFIRMS.clear()
    return out, edits, toasts


def _cmd(txt='/close AAAUSDT'):
    bot.handle_message({'text': txt, 'from': {'id': 555}, 'chat': {'id': 555}})


def _cq(data, sender=555, chat_id='555'):
    return {'id': '1', 'data': data, 'from': {'id': sender}, 'message': {'chat': {'id': chat_id}, 'message_id': 9, 'text': ''}}


def test_f2_default_refuses_and_changes_nothing(monkeypatch, chat):
    out, edits, toasts = chat
    s = _live_sig()
    bot.STATE['open'] = [s]
    closed_calls = []
    monkeypatch.setattr(bot, '_close_and_report', lambda *a, **k: closed_calls.append(a))
    _cmd()
    assert closed_calls == [] and s['user_status'] == 'taken' and trades.status(s) == 'taken'
    assert 'حقيقية' in out[0][0] and 'مبيقفلهاش' in out[0][0] and 'قفلت' not in out[0][0]


def test_f2_the_old_claim_is_still_there_only_with_the_flag_off(monkeypatch, chat):
    out, edits, toasts = chat
    monkeypatch.setattr(config, 'CLOSE_LIVE_COMMAND', 'off')
    s = _live_sig()
    bot.STATE['open'] = [s]
    _cmd()
    assert trades.status(s) != 'taken' and '✅ قفلت' in out[-1][0]


def test_f2_a_signal_without_a_live_position_is_closed_as_before(monkeypatch, chat):
    out, edits, toasts = chat
    s = _live_sig(status='skipped_limit')
    bot.STATE['open'] = [s]
    _cmd()
    assert trades.status(s) != 'taken' and '✅ قفلت' in out[-1][0]


def test_f2_a_live_position_without_user_taken_is_also_refused(monkeypatch, chat):
    out, edits, toasts = chat
    s = _live_sig(taken=False)
    bot.STATE['open'] = [s]
    _cmd()
    assert 'مبيقفلهاش' in out[0][0] and 'مفيش صفقة' not in out[0][0]


def test_f2_the_signal_message_close_button_refuses_too(monkeypatch, chat):
    out, edits, toasts = chat
    s = _live_sig()
    bot.STATE['open'] = [s]
    bot.handle_callback(_cq(f"close:{s['id']}"))
    assert trades.status(s) == 'taken' and toasts and 'حقيقية' in toasts[-1]


def test_f2_confirm_shows_the_numbers_and_a_button_that_expires(monkeypatch, chat):
    out, edits, toasts = chat
    monkeypatch.setattr(config, 'CLOSE_LIVE_COMMAND', 'confirm')
    ex = Ex(monkeypatch, execution.live_be)
    s = _live_sig()
    ex.add('AAAUSDT', 2.0)
    bot.STATE['open'] = [s]
    _cmd()
    text, markup = out[0]
    assert 'AAAUSDT' in text and '101' in text and '+1.50$' in text and '60' in text
    assert f"close_live_confirm:{s['id']}" in str(markup) and len(f"close_live_confirm:{s['id']}".encode()) <= 64
    assert ex.calls == []                                                          # showing the question orders nothing


def _armed(monkeypatch, chat, closes=None, ok=True):
    out, edits, toasts = chat
    monkeypatch.setattr(config, 'CLOSE_LIVE_COMMAND', 'confirm')
    s = _live_sig()
    bot.STATE['open'] = [s]
    bot._CLOSE_CONFIRMS[s['id']] = time.monotonic() + 60
    calls = [] if closes is None else closes
    monkeypatch.setattr(execution, '_close_flat_then_cancel', lambda sig, fsym, cid, ctx, alert=True: calls.append((fsym, cid, ctx is LIVE, alert)) or ok)
    monkeypatch.setattr(execution, 'live_reconcile', lambda st: None)
    return s, calls, edits, toasts


def test_f2_a_valid_tap_closes_through_the_standard_path_then_the_signal_record(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert calls == [('AAAUSDT', f"{s['id']}-MANUAL", True, False)]
    assert s['live_close_reason'] == 'manual' and trades.status(s) != 'taken' and 'اتقفلت على Binance' in edits[-1]
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert len(calls) == 1                                                         # single use: a second tap does nothing


def test_f2_a_failed_close_leaves_the_signal_record_alone_and_says_so(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat, ok=False)
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert len(calls) == 1 and trades.status(s) == 'taken' and 'live_close_reason' not in s
    assert 'لسه شغالين' in edits[-1]


def test_f2_an_expired_button_does_nothing(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    bot._CLOSE_CONFIRMS[s['id']] = time.monotonic() - 1
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert calls == [] and trades.status(s) == 'taken' and 'انتهت' in edits[-1]


def test_f2_a_button_that_was_never_issued_does_nothing(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    bot._CLOSE_CONFIRMS.clear()                                                    # e.g. the bot restarted since the question was asked
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert calls == [] and trades.status(s) == 'taken'


def test_f2_only_the_owner_can_press_it_and_a_stranger_does_not_consume_it(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}", sender=999))          # right chat, wrong user (e.g. a group member)
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}", chat_id='999'))       # wrong chat
    assert calls == [] and edits == [] and s['id'] in bot._CLOSE_CONFIRMS
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert len(calls) == 1


def test_f2_a_stale_confirm_for_a_position_that_is_already_closed_sends_no_order(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    s['live_status'] = 'closed'
    bot.handle_callback(_cq(f"close_live_confirm:{s['id']}"))
    assert calls == [] and 'مش مفتوحة' in edits[-1]


def test_f2_cancel_button_closes_nothing(monkeypatch, chat):
    s, calls, edits, toasts = _armed(monkeypatch, chat)
    bot.handle_callback(_cq(f"close_live_cancel:{s['id']}"))
    assert calls == [] and trades.status(s) == 'taken' and s['id'] not in bot._CLOSE_CONFIRMS


def test_f2_an_entry_still_in_flight_is_not_closable_from_here(monkeypatch, chat):
    out, edits, toasts = chat
    monkeypatch.setattr(config, 'CLOSE_LIVE_COMMAND', 'confirm')
    s = _live_sig(status='entering')
    bot.STATE['open'] = [s]
    _cmd()
    assert bot._CLOSE_CONFIRMS == {} and 'لسه جاري' in out[0][0]


# =============================================================== the MANUAL exit label (rendered text, point 6)
def test_the_manual_close_text_is_stored_in_logical_order_so_telegram_renders_it_right():
    legs = [{'label': 'MANUAL', 'frac': 1.0, 'r': 0.4}]
    txt = trades.exit_summary_text(legs, 'MANUAL')
    assert 'قفل يدوي' in txt                    # ق ف ل  ي د و ي = "قفل يدوي" in reading order
    assert txt.startswith('🚪 ') and '+0.4R' in txt


def test_classify_exit_labels_only_the_last_leg_manual():
    s = _signal()
    s['id'] = 'X-1'
    e, sl, tp = trades._futures_anchor(s)
    dist = abs(e - sl)
    fills = [{'price': e + dist, 'qty': 1.0, 'time': 1_000}, {'price': e + 0.4 * dist, 'qty': 1.0, 'time': 60_000}]
    legs, reason = trades.classify_exit(s, fills, e, 'manual')
    assert [l['label'] for l in legs] == ['TP1', 'MANUAL'] and reason == 'TP+MANUAL'
    legs, reason = trades.classify_exit(s, fills[1:], e, 'manual')
    assert [l['label'] for l in legs] == ['MANUAL'] and reason == 'MANUAL'
