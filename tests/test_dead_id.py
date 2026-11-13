"""T0.4d: a leg whose client id is held by a finished-without-fill order (CANCELED / EXPIRED / REJECTED) can never be
re-placed under that id (Binance answers -4116 to every reuse). The restore must use a FRESH id, exactly once, and
must never do so for a FILLED leg. No network: binance_execution is mocked."""
import pytest

import binance_execution as be
import execution
import trades
from test_entry_race import _signal, _setup  # noqa: F401  (autouse fixture + signal builder)


class Book:
    """Tiny order book: ids in `dead` answer lookups with a terminal status and reject reuse with -4116."""

    def __init__(self, monkeypatch, dead_status='CANCELED', dead_ids=(), filled_ids=(), lookup_misses_dead=False):
        self.placed, self.algo_placed = [], []
        self.dead = {i: dead_status for i in dead_ids}
        self.filled = set(filled_ids)
        self.miss = lookup_misses_dead     # the existence check "fails safe" (None) while the placement still hits -4116
        self.first_lookup = True
        monkeypatch.setattr(be, 'query_order', self._query)
        monkeypatch.setattr(be, 'query_algo_order', self._query_algo)
        monkeypatch.setattr(be, 'new_order', self._new)
        monkeypatch.setattr(be, 'new_algo_order', self._new_algo)
        monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
        monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
        self.position = 2.5                 # signed real position the guard reads (LONG, so a SELL exit is valid)
        monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (
            [{'symbol': 'PEPEUSDT', 'position_amt': self.position}] if self.position else []))

    def _row(self, cid, status):
        return {'clientOrderId': cid, 'symbol': 'PEPEUSDT', 'side': 'SELL', 'type': 'LIMIT', 'reduceOnly': True,
                'price': '103', 'status': status}

    def _query(self, symbol, cid):
        if self.miss and self.first_lookup:
            self.first_lookup = False
            return None
        if cid in self.dead:
            return self._row(cid, self.dead[cid])
        if cid in self.filled:
            return self._row(cid, 'FILLED')
        return None

    def _new(self, symbol, side, order_type, quantity=None, price=None, reduce_only=None, time_in_force=None,
             new_client_order_id=None, **k):
        self.placed.append(new_client_order_id)
        if new_client_order_id in self.dead or new_client_order_id in self.filled:
            raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        assert reduce_only is True and order_type == 'LIMIT'

    def _query_algo(self, cid):
        if cid in self.dead:
            return {'clientAlgoId': cid, 'symbol': 'PEPEUSDT', 'side': 'SELL', 'orderType': 'STOP_MARKET',
                    'closePosition': True, 'triggerPrice': '90', 'algoStatus': self.dead[cid]}
        return None

    def _new_algo(self, symbol, side, algo_type, trigger_price=None, close_position=None, client_algo_id=None, **k):
        self.algo_placed.append(client_algo_id)
        if client_algo_id in self.dead:
            raise be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        assert close_position is True and algo_type == 'STOP_MARKET'


def _open_sig():
    sig = _signal()
    sig['exec_status'] = 'open'
    sig['exec_qty'] = 2.5
    sig['exec_entry_price'] = 100.0
    return sig


# ---------------- TP ----------------

@pytest.mark.parametrize('status', ['CANCELED', 'EXPIRED', 'REJECTED'])
def test_tp_held_by_a_dead_order_is_replaced_under_a_fresh_id(monkeypatch, status):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_status=status, dead_ids=[old])
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is True
    assert book.placed == [f"{sig['id']}-TP2-g1"], 'one placement, under a never-used id (the dead id is not retried)'
    assert sig['exec_tp2_client_id'] == f"{sig['id']}-TP2-g1" and sig['exec_order_gen'] == 1


def test_tp_4116_whose_lookup_first_missed_but_finds_a_dead_order_also_gets_a_fresh_id(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old], lookup_misses_dead=True)
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is True
    assert book.placed == [old, f"{sig['id']}-TP2-g1"]


def test_tp_retry_is_bounded_when_the_fresh_id_is_dead_too(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old, f"{old}-g1"])
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False
    assert len(book.placed) <= 1, 'at most one regeneration: no loop'


def test_a_FILLED_leg_is_never_replaced(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, filled_ids=[old])
    sig['exec_tp2_client_id'] = old
    # FILLED is "already handled" (True, as before T0.4d): nothing placed, no fresh id (that would double-execute)
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is True
    assert book.placed == [] and 'exec_order_gen' not in sig and sig['exec_tp2_client_id'] == old


def test_a_FILLED_leg_whose_existence_check_missed_is_still_not_replaced(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, filled_ids=[old], lookup_misses_dead=True)
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False     # -4116, FILLED = mismatch
    assert book.placed == [old] and 'exec_order_gen' not in sig


def test_a_healthy_tp_is_untouched(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch)
    monkeypatch.setattr(be, 'query_order', lambda s, c: book._row(c, 'NEW'))
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is True
    assert book.placed == [] and 'exec_order_gen' not in sig


def test_rebalance_restores_a_tp_whose_id_is_canceled_on_the_first_attempt_without_alerts(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    Book(monkeypatch, dead_ids=[old])
    sig['exec_tp2_client_id'] = old
    sent = []
    monkeypatch.setattr(execution.telegram, 'send', lambda t, **k: sent.append(t))
    execution.rebalance_tp_legs(sig, 'PEPEUSDT', opp_side='SELL', tp_disp=trades._futures_anchor(sig)[2], remaining_amt=2.5)
    assert sig['exec_tp2_client_id'].startswith(f"{sig['id']}-TP2-g")
    assert sig.get('exec_tp2_restore_failures', 0) == 0 and not sent


def test_a_partially_filled_then_cancelled_tp_is_not_replaced_in_full(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old])
    row = book._row
    monkeypatch.setattr(book, '_row', lambda cid, status: dict(row(cid, status), executedQty='0.4'))
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False   # old behaviour: counted failure -> alert
    assert 'exec_order_gen' not in sig and all(not x.endswith('-g1') for x in book.placed)


# ---------------- SL ----------------

def test_sl_held_by_a_dead_algo_order_is_replaced_under_a_fresh_id(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-SL"
    book = Book(monkeypatch, dead_ids=[old])
    sig['exec_sl_client_algo_id'] = old
    _, sl_disp, _ = trades._futures_anchor(sig)
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp) == 'exists'
    assert book.algo_placed == [f"{sig['id']}-SL-g1"] and sig['exec_sl_client_algo_id'] == f"{sig['id']}-SL-g1"
    assert sig['exec_sl_missing'] is False and sig['exec_order_gen'] == 1


def test_sl_4116_finding_a_dead_order_gets_a_fresh_id_once(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-SL"
    book = Book(monkeypatch, dead_ids=[old])
    calls = {'n': 0}
    real = book._query_algo

    def first_miss(cid):                       # existence check fails safe once, the placement then hits -4116
        calls['n'] += 1
        return None if calls['n'] == 1 else real(cid)
    monkeypatch.setattr(be, 'query_algo_order', first_miss)
    _, sl_disp, _ = trades._futures_anchor(sig)
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp) == 'exists'
    assert book.algo_placed == [old, f"{sig['id']}-SL-g1"]


def test_sl_retry_is_bounded_when_the_fresh_id_is_dead_too(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-SL"
    book = Book(monkeypatch, dead_ids=[old, f"{old}-g1"])
    sig['exec_sl_client_algo_id'] = old
    _, sl_disp, _ = trades._futures_anchor(sig)
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp) == 'failed'
    assert sig['exec_sl_missing'] is True and len(book.algo_placed) <= 2


def test_fresh_ids_keep_the_signal_prefix_so_scoped_cancels_still_own_them(monkeypatch):
    sig = _open_sig()
    book = Book(monkeypatch, dead_ids=[f"{sig['id']}-TP2", f"{sig['id']}-SL"])
    sig['exec_tp2_client_id'] = f"{sig['id']}-TP2"
    sig['exec_sl_client_algo_id'] = f"{sig['id']}-SL"
    execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0)
    _, sl_disp, _ = trades._futures_anchor(sig)
    execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp)
    ids = book.placed + book.algo_placed
    assert all(i.startswith(sig['id']) for i in ids)
    assert len(set(ids)) == len(ids)


# ---------------- the flat / wrong-side guard ----------------

@pytest.mark.parametrize('position', [0.0, -2.5], ids=['flat', 'wrong-side'])
def test_no_regeneration_against_a_flat_or_flipped_position(monkeypatch, position):
    sig = _open_sig()
    old_tp, old_sl = f"{sig['id']}-TP2", f"{sig['id']}-SL"
    book = Book(monkeypatch, dead_ids=[old_tp, old_sl])
    book.position = position
    sig['exec_tp2_client_id'], sig['exec_sl_client_algo_id'] = old_tp, old_sl
    _, sl_disp, _ = trades._futures_anchor(sig)
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp) == 'failed'
    assert 'exec_order_gen' not in sig, 'no fresh id may be generated'
    assert all(not i.endswith('-g1') for i in book.placed + book.algo_placed)
    assert sig['exec_tp2_client_id'] == old_tp and sig['exec_sl_client_algo_id'] == old_sl


def test_an_unreadable_position_fails_closed(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old])
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('timeout')))
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False
    assert 'exec_order_gen' not in sig and all(not i.endswith('-g1') for i in book.placed)


def test_a_short_position_allows_a_BUY_exit_regeneration(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old])
    book.position = -2.5
    monkeypatch.setattr(book, '_row', lambda cid, status: {'clientOrderId': cid, 'symbol': 'PEPEUSDT', 'side': 'BUY', 'type': 'LIMIT',
                                                          'reduceOnly': True, 'price': '97', 'status': status})
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'BUY', 'tp2', 1.0, 97.0) is True
    assert book.placed == [f"{sig['id']}-TP2-g1"]


# ---------------- a live twin under another id (crash between placement and save) ----------------

def test_a_live_twin_tp_is_adopted_not_stacked(monkeypatch):
    sig = _open_sig()
    old, twin = f"{sig['id']}-TP2", f"{sig['id']}-TP2-g2"
    book = Book(monkeypatch, dead_ids=[old])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [{'clientOrderId': twin, 'status': 'NEW'}])
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is True
    assert book.placed == [] and sig['exec_tp2_client_id'] == twin and 'exec_order_gen' not in sig


def test_a_live_twin_sl_is_adopted_not_stacked(monkeypatch):
    sig = _open_sig()
    old, twin = f"{sig['id']}-SL", f"{sig['id']}-SL-g2"
    book = Book(monkeypatch, dead_ids=[old])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [{'clientAlgoId': twin, 'algoStatus': 'NEW'}])
    sig['exec_sl_client_algo_id'] = old
    _, sl_disp, _ = trades._futures_anchor(sig)
    assert execution._ensure_sl(sig, 'PEPEUSDT', 'SELL', sl_disp) == 'exists'
    assert book.algo_placed == [] and sig['exec_sl_client_algo_id'] == twin and sig['exec_sl_missing'] is False


def test_an_unreadable_open_order_listing_blocks_regeneration(monkeypatch):
    sig = _open_sig()
    old = f"{sig['id']}-TP2"
    book = Book(monkeypatch, dead_ids=[old])
    monkeypatch.setattr(be, 'open_orders', lambda symbol: (_ for _ in ()).throw(RuntimeError('timeout')))
    sig['exec_tp2_client_id'] = old
    assert execution._ensure_tp(sig, 'PEPEUSDT', 'SELL', 'tp2', 1.0, 103.0) is False
    assert 'exec_order_gen' not in sig and all(not i.endswith('-g1') for i in book.placed)
