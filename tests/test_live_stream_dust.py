"""LIVE_USER_STREAM (one real message per TP leg that fills, live stream started behind the flag) and the dust fix: the last TP leg is the exact Decimal remainder (ARB 2026-11-20 kept
0.1 open for 40 h: 254.7 - 127.3 = 127.39999999999998 floored to 127.3), plus LIVE_DUST_SWEEP (a sub-step remainder after every planned leg filled is closed reduceOnly). No network."""
import random
from datetime import datetime
from decimal import Decimal

import pytest

import bot
import config
import execution
import trades

LIVE = execution._LIVE_CTX


class FakeBe:
    def __init__(self, step=0.1, min_notional=5.0, amt=0.1):
        self.step, self.min_notional, self.amt = step, min_notional, amt

    def position_risk(self, sym=None):
        return [{'position_amt': self.amt}] if self.amt else []

    def symbol_filters(self, sym):
        return {'step_size': self.step, 'min_notional': self.min_notional}


@pytest.fixture(autouse=True)
def fake_be(monkeypatch):
    monkeypatch.setattr(LIVE, 'be', FakeBe(), raising=False)
    monkeypatch.setattr(execution._TESTNET_CTX, 'be', FakeBe(), raising=False)
    yield


def _sig(plan='TP2', side='LONG', sym='ARBUSDT', entry=0.11404, atr=0.002, step=0.1, qty=254.7, **kw):
    s = trades.new_signal(sym, 'ARB', 0.00001, side, datetime(2026, 11, 20, 21, 0), entry, atr, 0.5, sym, step_size=step, exit_plan=plan, entry_fut=entry)
    s.update(live_status='open', live_qty=qty, live_entry_price=entry, live_risk_usd=1.0722, **kw)
    return s


# ---------------------------------------------------------------- (i) the Decimal remainder
def test_the_arb_case_the_last_leg_is_the_exact_remainder():
    s = _sig()
    tp = trades._futures_anchor(s)[2]
    legs = execution._tp_legs(s, 'ARBUSDT', 254.7, tp, LIVE)
    assert [(l[0], l[1]) for l in legs] == [('tp1', 127.3), ('tp2', 127.4)]
    assert 254.7 - 127.3 != 127.4                                     # the float residual that caused it


@pytest.mark.parametrize('plan', ['TP2', 'TP3', 'CURRENT', 'TP1'])
@pytest.mark.parametrize('step', [1.0, 0.1, 0.01, 0.001])
def test_the_legs_always_add_up_to_the_quantity_exactly(plan, step, monkeypatch):
    monkeypatch.setattr(LIVE, 'be', FakeBe(step=step, min_notional=0.0), raising=False)
    rnd = random.Random(f'{plan}{step}')
    for _ in range(300):
        units = rnd.randint(30, 400_000)
        qty = float(Decimal(units) * Decimal(str(step)))
        s = _sig(plan=plan, step=step, qty=qty)
        legs = execution._tp_legs(s, 'ARBUSDT', qty, trades._futures_anchor(s)[2], LIVE)
        assert sum(Decimal(str(l[1])) for l in legs) == Decimal(str(qty)), (plan, step, qty, legs)
        assert all(Decimal(str(l[1])) % Decimal(str(step)) == 0 for l in legs)


# ---------------------------------------------------------------- (h) the TP message
def _wanted(s):
    tp = trades._futures_anchor(s)[2]
    return execution._tp_legs(s, 'ARBUSDT', 254.7, tp, LIVE)


@pytest.fixture
def sent(monkeypatch):
    out = {'msgs': [], 'persisted': []}
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: out['msgs'].append(text) or 1)
    monkeypatch.setattr(execution, '_persist_state', lambda: out['persisted'].append(len(out['msgs'])))
    return out


def test_one_message_per_leg_exact_text_and_the_marker_is_persisted_before_the_send(monkeypatch, sent):
    monkeypatch.setattr(config, 'LIVE_USER_STREAM', True)
    s = _sig(side='LONG', plan='TP2', entry=0.9181, atr=0.0087, qty=50.3, step=0.1)
    s['live_risk_usd'] = 1.075
    wanted = execution._tp_legs(s, 'XRPUSDT', 50.3, trades._futures_anchor(s)[2], LIVE)
    probed = {'avgPrice': '0.93920', 'executedQty': '25.1'}
    execution._announce_tp_fill(s, 'XRPUSDT', 'tp1', probed, wanted, 25.2, LIVE)
    assert len(sent['msgs']) == 1 and sent['persisted'] == [0]                       # persisted while nothing had been sent yet
    assert sent['msgs'][0] == ('🤖 حقيقي 🎯 XRPUSDT: الهدف الأول اتحقق — اتقفل نص الصفقة (+0.5R | +0.53$). '
                               'الباقي مستني TP2 عند 0.95290، والـ SL عند 0.90070.')
    execution._announce_tp_fill(s, 'XRPUSDT', 'tp1', probed, wanted, 25.2, LIVE)       # a second recording of the same leg: nothing
    assert len(sent['msgs']) == 1 and 'tpmsg:live:tp1' in s['announced']


def test_no_message_for_the_last_leg_a_flat_position_the_flag_off_or_the_testnet_engine(monkeypatch, sent):
    s = _sig()
    wanted = _wanted(s)
    monkeypatch.setattr(config, 'LIVE_USER_STREAM', False)
    execution._announce_tp_fill(s, 'ARBUSDT', 'tp1', None, wanted, 127.0, LIVE)
    assert sent['msgs'] == []
    monkeypatch.setattr(config, 'LIVE_USER_STREAM', True)
    execution._announce_tp_fill(s, 'ARBUSDT', 'tp2', None, wanted, 100.0, LIVE)       # the last planned leg -> the close message covers it
    execution._announce_tp_fill(s, 'ARBUSDT', 'tp1', None, wanted, 0.0, LIVE)         # flat -> the close message
    execution._announce_tp_fill(s, 'ARBUSDT', 'tp1', None, wanted, 127.0, execution._TESTNET_CTX)
    assert sent['msgs'] == [] and 'announced' not in s
    execution._announce_tp_fill(s, 'ARBUSDT', 'tp1', None, wanted, 127.0, LIVE)
    assert len(sent['msgs']) == 1


def test_a_failed_send_never_repeats_the_message(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_USER_STREAM', True)
    monkeypatch.setattr(execution, '_persist_state', lambda: None)
    calls = []
    monkeypatch.setattr(execution.telegram, 'send', lambda text, reply_markup=None: calls.append(text) or None)    # Telegram down: send returns None
    s = _sig()
    wanted = _wanted(s)
    for _ in range(3):
        execution._announce_tp_fill(s, 'ARBUSDT', 'tp1', None, wanted, 127.0, LIVE)
    assert len(calls) == 1                                           # at-most-once: the marker was persisted before the (failed) send


def test_the_message_is_driven_by_the_reconcile_exactly_once(monkeypatch, sent):
    """rebalance_tp_legs: TP1 FILLED on the exchange, TP2 still resting -> one message however many passes see it."""
    monkeypatch.setattr(config, 'LIVE_USER_STREAM', True)
    s = _sig(plan='TP2', qty=254.7)
    s['live_tp1_client_id'], s['live_tp2_client_id'] = f"{s['id']}-TP1", f"{s['id']}-TP2"

    class Be(FakeBe):
        def open_orders(self, sym):
            return [{'clientOrderId': s['live_tp2_client_id']}]

        def query_order(self, sym, cid):
            return {'status': 'FILLED', 'avgPrice': '0.1098', 'executedQty': '127.3'} if cid.endswith('TP1') else None

        def cancel_order(self, *a, **k):
            raise AssertionError('no order may be cancelled')

        def new_order(self, *a, **k):
            raise AssertionError('no order may be placed')
    monkeypatch.setattr(LIVE, 'be', Be(), raising=False)
    for _ in range(3):
        execution.rebalance_tp_legs(s, 'ARBUSDT', LIVE, opp_side='BUY' if s['side'] == 'SHORT' else 'SELL',
                                    tp_disp=trades._futures_anchor(s)[2], remaining_amt=127.4)
    assert s['live_tp1_filled_at'] and len(sent['msgs']) == 1 and sent['msgs'][0].startswith('🤖 حقيقي 🎯 ARBUSDT: الهدف الأول اتحقق')


def test_the_stream_is_started_only_behind_its_flag():
    src = open(bot.__file__, encoding='utf-8').read().replace('\r\n', '\n')
    assert 'if config.LIVE_USER_STREAM:' in src and src.index('if config.LIVE_USER_STREAM:') < src.index('execution.live_start_user_stream(STATE)')
    assert src.count('live_start_user_stream(') == 1
    assert config.LIVE_USER_STREAM is False and config.LIVE_DUST_SWEEP is False


# ---------------------------------------------------------------- (i) the dust sweep
def _dust_sig(**kw):
    s = _sig(plan='TP2', qty=254.7)
    s.update(live_tp1_filled_at='2026-11-21T04:00:47', live_tp2_filled_at='2026-11-21T07:00:49')
    s.update(kw)
    return s


def test_the_sweep_closes_a_sub_step_remainder_once_after_every_leg_filled(monkeypatch):
    monkeypatch.setattr(config, 'LIVE_DUST_SWEEP', True)
    closed = []
    monkeypatch.setattr(execution, '_close_flat_then_cancel', lambda sig, fsym, cid, ctx=None, alert=True: closed.append((fsym, cid)) or True)
    s = _dust_sig()
    LIVE.be.amt = 0.1
    execution._maybe_sweep_dust(s, 'ARBUSDT', 0.1, LIVE)
    execution._maybe_sweep_dust(s, 'ARBUSDT', 0.1, LIVE)
    assert closed == [('ARBUSDT', f"{s['id']}-DUST")] and s['live_dust_sweep_tried'] is True


@pytest.mark.parametrize('case', ['flag_off', 'testnet', 'not_all_legs', 'too_big', 'above_one_step', 'no_step', 'grew_since_read', 'flat_now', 'reread_fails'])
def test_the_sweep_never_touches_anything_else(monkeypatch, case):
    monkeypatch.setattr(config, 'LIVE_DUST_SWEEP', case != 'flag_off')
    closed = []
    monkeypatch.setattr(execution, '_close_flat_then_cancel', lambda *a, **k: closed.append(a) or True)
    s = _dust_sig()
    amt, ctx = 0.1, LIVE
    if case == 'testnet':
        ctx = execution._TESTNET_CTX
    if case == 'not_all_legs':
        s.pop('live_tp2_filled_at')
    if case == 'too_big':
        amt = 100.0
    if case == 'above_one_step':
        amt = 0.25
    if case == 'no_step':
        s['step_size'] = None
    LIVE.be.amt = 0.1
    if case == 'grew_since_read':                                          # the close would take ALL of it: the position grew after the pass read 0.1
        LIVE.be.amt = 25.0
    if case == 'flat_now':
        LIVE.be.amt = 0.0
    if case == 'reread_fails':
        LIVE.be.position_risk = lambda sym=None: (_ for _ in ()).throw(RuntimeError('boom'))
    execution._maybe_sweep_dust(s, 'ARBUSDT', amt, ctx)
    assert closed == [] and 'live_dust_sweep_tried' not in s


def test_the_listen_key_never_reaches_the_log():
    assert execution._redact_stream('Handshake status 403 url=wss://fstream.binance.com/ws/AbC123xyz?listenKey=AbC123xyz&x=1') == 'Handshake status 403 url=wss://fstream.binance.com/ws/AbC123xyz?listenKey=*** x=1'.replace('*** x=1', '***&x=1')
    assert 'listenKey=***' in execution._redact_stream(RuntimeError('connect ?listenKey=SECRET'))
