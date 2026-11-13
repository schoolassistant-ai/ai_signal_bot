"""T0.5: the exchange SL (and TPs) are NEVER cancelled while the position is non-zero.
Incident (2026-11-13, testnet + live HBARUSDT): on_bot_event('sl') cancelled the exchange SL/TPs without closing the
position; reconcile restored the SL seconds later and the position stayed open ~20 min. New order for every bot-layer
exit: market-close (reduceOnly) -> verify flat -> cancel the rest. A failed/unconfirmed close keeps SL+TPs and alerts.
Also: per-signal reconcile exclusion + 'restored' alert only when this pass placed the SL, and /status shows the
futures-anchored SL. No network: the exchange module is replaced by a stateful fake."""
import threading
from datetime import datetime

import pytest

import binance_execution as be
import config
import execution
import telegram
import trades
from test_entry_race import _signal, _setup  # noqa: F401  (autouse fixture + signal builder)

SYM = 'PEPEUSDT'
CLOSE_FAILED = "{p} 🚨 PEPEUSDT: مقدرناش نقفل الصفقة ونتأكد إنها اتقفلت - سبنا الـ SL والـ TP شغالين زي ما هم، راجعها يدوي"


class Book:
    """Stateful fake for one exchange module. `calls` records writes in order."""

    def __init__(self, monkeypatch, mod=be, position=2.5, close_error=None, partial=False, read_fails_after=None):
        self.mod = mod
        self.position = position
        self.calls = []
        self.orders = {'SIG-TP1': {'clientOrderId': 'SIG-TP1'}}
        self.algos = {'SIG-SL': {'clientAlgoId': 'SIG-SL', 'algoStatus': 'NEW'}}
        self.close_error = close_error
        self.partial = partial            # the first market close only removes half
        self.reads = 0
        self.read_fails_after = read_fails_after
        self.msgs = []
        for name in ('position_risk', 'open_orders', 'open_algo_orders', 'new_order', 'cancel_all_open_orders',
                     'cancel_all_algo_open_orders', 'cancel_order', 'cancel_algo_order', 'query_algo_order',
                     'query_order'):
            monkeypatch.setattr(mod, name, getattr(self, '_' + name))
        monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: self.msgs.append(t))

    def seed(self, sig_id):
        self.orders = {f'{sig_id}-TP1': {'clientOrderId': f'{sig_id}-TP1'}}
        self.algos = {f'{sig_id}-SL': {'clientAlgoId': f'{sig_id}-SL', 'algoStatus': 'NEW'}}

    def first(self, kind):
        return next((i for i, c in enumerate(self.calls) if c[0] == kind), None)

    # reads
    def _position_risk(self, symbol=None):
        self.reads += 1
        if self.read_fails_after is not None and self.reads > self.read_fails_after:
            raise RuntimeError('boom')
        return [{'symbol': SYM, 'position_amt': self.position}] if self.position else []

    def _open_orders(self, symbol):
        return list(self.orders.values())

    def _open_algo_orders(self, symbol):
        return list(self.algos.values())

    def _query_algo_order(self, cid):
        return self.algos.get(cid)

    def _query_order(self, symbol, cid):
        return self.orders.get(cid)

    # writes
    def _new_order(self, symbol, side, order_type, quantity=None, price=None, reduce_only=None, **k):
        assert order_type == 'MARKET' and reduce_only is True
        self.calls.append(('market', side, quantity, k.get('new_client_order_id')))
        if self.close_error:
            raise self.close_error
        if self.partial:
            self.partial = False
            self.position = self.position / 2
        else:
            self.position = 0.0

    def _cancel_all_open_orders(self, symbol):
        self.calls.append(('cancel_orders',))
        self.orders.clear()

    def _cancel_all_algo_open_orders(self, symbol):
        self.calls.append(('cancel_algos',))
        self.algos.clear()

    def _cancel_order(self, symbol, cid):
        self.calls.append(('cancel_order', cid))
        self.orders.pop(cid, None)

    def _cancel_algo_order(self, cid):
        self.calls.append(('cancel_algo', cid))
        self.algos.pop(cid, None)

    def cancelled_anything(self):
        return any(c[0].startswith('cancel') for c in self.calls)


def _open(ctx=execution._TESTNET_CTX):
    sig = _signal()
    p = ctx.field_prefix
    sig[f'{p}_status'] = 'open'
    sig[f'{p}_qty'] = 2.5
    sig[f'{p}_entry_price'] = 100.0
    return sig


CTXS = [pytest.param((execution._TESTNET_CTX, be), id='testnet'),
        pytest.param((execution._LIVE_CTX, execution.live_be), id='live')]


@pytest.fixture(params=CTXS)
def env(request, monkeypatch):
    ctx, mod = request.param
    book = Book(monkeypatch, mod)
    sig = _open(ctx)
    book.seed(sig['id'])
    return ctx, book, sig


# ------------------------------------------------------------------ bot-layer exits
@pytest.mark.parametrize('kind', ['sl', 'tp3'])
def test_bot_layer_exit_closes_first_then_cancels(env, kind):
    ctx, book, sig = env
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': kind}, ctx)
    m, c = book.first('market'), min(i for i, x in enumerate(book.calls) if x[0].startswith('cancel'))
    assert m is not None and m < c                         # the close is the FIRST write
    assert book.calls[m][1] == 'SELL' and book.position == 0
    assert not book.orders and not book.algos              # rest swept once flat
    assert book.msgs == []


def test_close_failure_keeps_sl_and_tps_and_alerts(env):
    ctx, book, sig = env
    book.close_error = be.BinanceAPIError(-1000, 'down')
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    assert not book.cancelled_anything() and book.algos and book.orders and book.position == 2.5
    assert book.msgs == [CLOSE_FAILED.format(p=ctx.telegram_prefix)]


def test_partial_close_is_retried_with_a_fresh_id_then_cancelled(env):
    ctx, book, sig = env
    book.partial = True
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    markets = [c for c in book.calls if c[0] == 'market']
    assert len(markets) == 2 and markets[0][3] != markets[1][3] and markets[1][2] == 1.25
    assert book.position == 0 and not book.algos and book.msgs == []


def test_still_open_after_two_attempts_keeps_everything(env):
    ctx, book, sig = env
    book._new_order = lambda *a, **k: book.calls.append(('market',) + a[1:2]) or None     # accepted but never fills
    book.mod.new_order = book._new_order
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    assert not book.cancelled_anything() and book.algos and len(book.msgs) == 1


def test_unreadable_position_means_no_close_no_cancel(env):
    ctx, book, sig = env
    book.read_fails_after = 0
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    assert book.calls == [] and book.algos and len(book.msgs) == 1


def test_unreadable_position_after_the_close_keeps_the_orders(env):
    ctx, book, sig = env
    book.read_fails_after = 1                              # first read ok, the verification read fails
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    assert book.first('market') is not None and not book.cancelled_anything() and len(book.msgs) == 1


def test_already_flat_just_cancels(env):
    ctx, book, sig = env
    book.position = 0.0
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'sl'}, ctx)
    assert book.first('market') is None and not book.algos and not book.orders


def test_time_exit_closes_first(env):
    ctx, book, sig = env
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'time'}, ctx)
    m, c = book.first('market'), min(i for i, x in enumerate(book.calls) if x[0].startswith('cancel'))
    assert m < c and book.position == 0 and sig[f'{ctx.field_prefix}_close_reason'] == 'time'


def test_time_exit_failure_keeps_orders(env):
    ctx, book, sig = env
    book.close_error = be.BinanceAPIError(-1000, 'down')
    execution.on_bot_event({'open': [sig], 'closed': []}, sig, {'kind': 'time'}, ctx)
    assert not book.cancelled_anything() and book.algos and CLOSE_FAILED.format(p=ctx.telegram_prefix) in book.msgs


def test_overdue_48h_retry_closes_first(env):
    ctx, book, sig = env
    sig['entry_time'] = '2020-01-01T00:00:00'
    execution._maybe_retry_overdue_48h_exit(sig, SYM, 2.5, ctx)
    m, c = book.first('market'), min(i for i, x in enumerate(book.calls) if x[0].startswith('cancel'))
    assert m < c and book.position == 0


def test_panic_closes_first_and_keeps_orders_when_the_close_fails(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    book.seed(sig['id'])
    st = {'open': [sig], 'closed': []}
    book.close_error = be.BinanceAPIError(-1000, 'down')
    execution.panic(st, execution._TESTNET_CTX)
    assert not book.cancelled_anything() and book.algos
    book.close_error = None
    execution.panic(st, execution._TESTNET_CTX)
    m, c = book.first('market'), book.first('cancel_algos')
    assert m is not None and c is not None and book.position == 0


def test_market_close_now_after_minus_2021_closes_first(env):
    ctx, book, sig = env
    assert execution._market_close_now(sig, SYM, 'SELL', f"{sig['id']}-SLNOW", ctx) is True
    m, c = book.first('market'), min(i for i, x in enumerate(book.calls) if x[0].startswith('cancel'))
    assert m < c and book.position == 0
    book2_ok = execution._market_close_now  # failure path returns False and cancels nothing
    book.position, book.calls = 2.5, []
    book.orders = {f"{sig['id']}-TP1": {}}
    book.close_error = be.BinanceAPIError(-1000, 'down')
    assert book2_ok(sig, SYM, 'SELL', f"{sig['id']}-SLNOW2", ctx) is False
    assert not book.cancelled_anything()


def test_wrong_side_position_is_closed_before_cancelling_and_oversized_is_only_trimmed(monkeypatch):
    book = Book(monkeypatch, position=-2.5)                # LONG signal, real position short
    sig = _open()
    book.seed(sig['id'])
    execution._enforce_position_matches_signal(sig, SYM, -2.5, execution._TESTNET_CTX)
    assert book.first('market') < min(i for i, x in enumerate(book.calls) if x[0].startswith('cancel')) and book.position == 0
    book = Book(monkeypatch, position=3.0)                 # same side, bigger than the 2.5 the signal entered
    sig = _open()
    book.seed(sig['id'])
    execution._enforce_position_matches_signal(sig, SYM, 3.0, execution._TESTNET_CTX)
    assert book.calls == [('market', 'SELL', pytest.approx(0.5), book.calls[0][3])] and book.algos and book.orders


# ------------------------------------------------------------------ the structural guard
def test_cancel_all_refuses_while_a_position_is_open(env):
    ctx, book, sig = env
    sig[f'{ctx.field_prefix}_sl_client_algo_id'] = f"{sig['id']}-SL"
    assert execution._cancel_all_bot_orders(sig, SYM, ctx) is False
    assert book.calls == [] and book.algos and book.orders
    assert f'{ctx.field_prefix}_order_gen' not in sig and sig[f'{ctx.field_prefix}_sl_client_algo_id'] == f"{sig['id']}-SL"


def test_cancel_all_refuses_when_the_position_cannot_be_read(env):
    ctx, book, sig = env
    book.read_fails_after = 0
    assert execution._cancel_all_bot_orders(sig, SYM, ctx) is False and book.calls == []


def test_cancel_all_works_when_flat_or_when_the_caller_proved_flat(env):
    ctx, book, sig = env
    book.position = 0.0
    assert execution._cancel_all_bot_orders(sig, SYM, ctx) is True and not book.algos
    book.algos = {f"{sig['id']}-SL": {'clientAlgoId': f"{sig['id']}-SL"}}
    book.position = 1.0
    assert execution._cancel_all_bot_orders(sig, SYM, ctx, known_flat=True) is True and not book.algos


def test_finalize_close_of_a_flat_position_still_cancels_leftovers(env):
    ctx, book, sig = env
    book.position = 0.0
    execution._reconcile_one(sig, SYM, ctx)
    assert not book.algos and not book.orders and sig[f'{ctx.field_prefix}_status'] == 'closed'


# ------------------------------------------------------------------ duplicate alert
def test_second_concurrent_reconcile_of_the_same_signal_is_skipped(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    sig['entry_time'] = trades.utcnow().isoformat()
    ctx = execution._TESTNET_CTX
    inside, release, n = threading.Event(), threading.Event(), []
    real = execution._ensure_protective_orders_present

    def slow(*a, **k):
        n.append(1)
        inside.set()
        release.wait(5)
    monkeypatch.setattr(execution, '_ensure_protective_orders_present', slow)
    t = threading.Thread(target=execution._reconcile_one, args=(sig, SYM, ctx))
    t.start()
    assert inside.wait(5)
    execution._reconcile_one(sig, SYM, ctx)                # a second pass while the first is in progress
    release.set()
    t.join(5)
    assert n == [1]
    execution._reconcile_one(sig, SYM, ctx)                # claim released afterwards
    assert n == [1, 1]
    monkeypatch.setattr(execution, '_ensure_protective_orders_present', real)


def test_a_stale_claim_is_taken_over_and_a_stale_pass_cannot_release_the_newer_claim():
    sig = _open()
    ctx = execution._TESTNET_CTX
    t1 = execution._claim_reconcile(sig, ctx)
    assert t1 and execution._claim_reconcile(sig, ctx) is None
    k = (ctx.field_prefix, sig['id'])
    execution._reconcile_claims[k] = (execution._reconcile_claims[k][0] - config.RECONCILE_CLAIM_MAX_SECONDS - 1, execution._reconcile_claims[k][1])
    t2 = execution._claim_reconcile(sig, ctx)
    assert t2 and t2 is not t1
    execution._release_reconcile(sig, ctx, t1)                   # the stale pass finishes late: must NOT drop t2
    assert execution._claim_reconcile(sig, ctx) is None
    execution._release_reconcile(sig, ctx, t2)
    t3 = execution._claim_reconcile(sig, ctx)
    assert t3
    execution._release_reconcile(sig, ctx, t3)


def test_the_claim_takeover_is_shorter_than_the_sl_protection_deadline():
    assert config.RECONCILE_CLAIM_MAX_SECONDS < config.SL_PROTECTION_DEADLINE_SECONDS


def test_the_sl_watchdog_ignores_a_held_claim(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    sig['exec_sl_missing'] = True
    ctx = execution._TESTNET_CTX
    seen = []
    monkeypatch.setattr(execution, '_reconcile_one_inner', lambda s, f, c: seen.append(1))
    token = execution._claim_reconcile(sig, ctx)                  # a slow cycle pass holds the claim
    execution.sl_watchdog_tick({'open': [sig], 'closed': []}, ctx)
    assert seen == [1]                                            # the watchdog still ran
    execution._reconcile_one(sig, SYM, ctx)                       # a normal pass is skipped
    assert seen == [1]
    execution._release_reconcile(sig, ctx, token)


def test_a_retry_after_a_duplicate_id_uses_a_fresh_id_and_still_closes(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    book.seed(sig['id'])
    used = set()

    def new_order(symbol, side, order_type, quantity=None, reduce_only=None, **k):
        cid = k['new_client_order_id']
        book.calls.append(('market', side, quantity, cid))
        if cid in used or cid == f"{sig['id']}-T48":
            raise be.BinanceAPIError(be.ERR_DUPLICATE_ORDER, 'dup')      # the deterministic id was spent by an earlier partial close
        used.add(cid)
        book.position = 0.0
    monkeypatch.setattr(be, 'new_order', new_order)
    assert execution._close_flat_then_cancel(sig, SYM, f"{sig['id']}-T48", execution._TESTNET_CTX) is True
    ids = [c[3] for c in book.calls if c[0] == 'market']
    assert ids[0] == f"{sig['id']}-T48" and ids[1].startswith(f"{sig['id']}-T48-r") and book.position == 0 and not book.algos


def test_wrong_side_correction_ends_the_reconcile_pass_without_re_protecting_a_flat_account(monkeypatch):
    book = Book(monkeypatch, position=-2.5)
    sig = _open()
    book.seed(sig['id'])
    placed = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: placed.append(k))
    monkeypatch.setattr(execution, 'rebalance_tp_legs', lambda *a, **k: placed.append('tp'))
    execution._reconcile_one(sig, SYM, execution._TESTNET_CTX)
    assert book.position == 0 and placed == []


def test_sl_giveup_close_failure_alerts_once_per_episode(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    book.algos = {}
    book.close_error = be.BinanceAPIError(-1000, 'down')
    monkeypatch.setattr(execution, '_sl_protection_deadline_exceeded', lambda s, c: True)
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x')))
    monkeypatch.setattr(execution, 'rebalance_tp_legs', lambda *a, **k: None)
    for _ in range(4):
        execution._ensure_protective_orders_present(sig, SYM, execution._TESTNET_CTX)
    assert sum('URGENT' in m and '🚨🚨' in m for m in book.msgs) == 1


def test_restored_alert_only_when_this_pass_placed_the_sl(monkeypatch):
    book = Book(monkeypatch)
    sig = _open()
    book.algos = {}
    placed = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: placed.append(k.get('client_algo_id')) or
                        book.algos.update({k['client_algo_id']: {'clientAlgoId': k['client_algo_id'], 'algoStatus': 'NEW'}}))
    monkeypatch.setattr(execution, 'rebalance_tp_legs', lambda *a, **k: None)
    execution._ensure_protective_orders_present(sig, SYM, execution._TESTNET_CTX)
    assert len(placed) == 1 and len(book.msgs) == 1 and 'رجعناه تلقائياً' in book.msgs[0]
    # another actor placed it between the listing and our placement: found by the existence check -> no alert, no placement
    book.msgs.clear()
    sig2 = _open()
    sig2['id'] = 'OTHER-1'
    sig2['exec_sl_client_algo_id'] = 'OTHER-1-SL'
    listing = iter([[], [{'clientAlgoId': 'OTHER-1-SL'}]])
    monkeypatch.setattr(be, 'open_algo_orders', lambda s: next(listing))
    book.algos = {'OTHER-1-SL': {'clientAlgoId': 'OTHER-1-SL', 'algoStatus': 'NEW'}}
    before = len(placed)
    execution._ensure_protective_orders_present(sig2, SYM, execution._TESTNET_CTX)
    assert len(placed) == before and book.msgs == []


# ------------------------------------------------------------------ /status
def test_status_row_shows_the_futures_anchored_sl(monkeypatch):
    import bot
    t0 = datetime(2026, 1, 1)
    sig = trades.new_signal(SYM, 'PEPE', 0.01, 'LONG', t0, 100.0, 2.0, 0.5, SYM, entry_fut=99.6)
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.5
    sig['exec_entry_price'] = 99.6
    ctx = execution._TESTNET_CTX
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    anchored = trades._futures_anchor(sig)[1]
    assert anchored != sig['sl']
    txt = bot._open_positions_section('H', [sig], 'exec', ctx, trades.utcnow())
    assert f"SL {anchored:.6g}" in txt and f"SL {sig['sl']:.6g}" not in txt
