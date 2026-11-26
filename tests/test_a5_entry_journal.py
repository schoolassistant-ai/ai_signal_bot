"""A5 (HIGH-adjacent, both flags default OFF, record-only): the P1 journal fields at signal time (config.JOURNAL_P1) and the real average entry fill (config.ENTRY_FILL_RECORD, F6).
Nothing here may change an order, a size, an SL or an entry_price. No network: exchange calls are fakes."""
import inspect
import types

import pytest

import binance
import bot
import config
import execution
from test_execution import _setup, _signal  # noqa: F401  (autouse exchange mocks + signal builder)
import trades

LIVE = execution._LIVE_CTX


def test_defaults_are_off_and_listed():
    assert config.JOURNAL_P1 is False and config.ENTRY_FILL_RECORD is False
    assert 'JOURNAL_P1' in config.FEATURE_FLAGS and 'ENTRY_FILL_RECORD' in config.FEATURE_FLAGS


# ------------------------------------------------------------------ P1 context
def _row(**k):
    base = dict(edge=0.031, pL=0.62, pS=0.41, btc_ret24=-1.5, btc_ret168=4.2, btc_d_ema200=2.0, xs_breadth_ema200=0.55, xs_mkt_ret24=-0.8)
    base.update(k)
    return types.SimpleNamespace(**base)


def test_p1_context_has_every_field_with_the_right_numbers():
    open_sigs = [{'side': 'LONG', 'live_status': 'open', 'user_status': 'taken'}, {'side': 'LONG', 'live_status': 'closed', 'user_status': 'pending'},
                 {'side': 'SHORT', 'live_status': 'open'}, {'side': 'LONG', 'live_status': 'entering', 'user_status': 'skipped'}]
    c = trades.p1_context(_row(), 'LONG', 100.0, 2.0, 1, 100.4, 5_000_000.0, 7_500_000.0, 0.58, 2, 0.004, open_sigs)
    assert c == {'atr_pct': 2.0, 'p_side': 0.62, 'thr_side': 0.58, 'edge': 0.031, 'edge_rank': 2, 'edge_gap_next': 0.004, 'same_dir_live': 2, 'same_dir_signals': 2,
                 'basis_pct': 0.4, 'vol24_spot_usd': 5000000.0, 'vol24_fut_usd': 7500000.0, 'btc_ret24': -1.5, 'btc_ret168': 4.2, 'btc_d_ema200': 2.0,
                 'xs_breadth_ema200': 0.55, 'xs_mkt_ret24': -0.8}


def test_p1_context_short_uses_ps_and_a_price_scale_in_the_basis():
    c = trades.p1_context(_row(), 'SHORT', 0.001, 0.00002, 1000, 1.01, None, None, 0.5, 1, None, [])
    assert c['p_side'] == 0.41 and c['basis_pct'] == 1.0 and c['vol24_spot_usd'] is None and c['edge_gap_next'] is None and c['atr_pct'] == 2.0


def test_p1_context_turns_missing_and_non_finite_inputs_into_none():
    c = trades.p1_context(types.SimpleNamespace(edge=float('nan')), 'LONG', 100.0, 2.0, 1, None, float('inf'), None, None, 1, None, [])
    assert c['edge'] is None and c['p_side'] is None and c['basis_pct'] is None and c['vol24_spot_usd'] is None and c['btc_ret24'] is None and c['same_dir_live'] == 0


def test_futures_vol24_parses_the_bulk_ticker(monkeypatch):
    monkeypatch.setattr(binance, '_get', lambda path, params=None, bases=None, tries=1: [{'symbol': 'AAAUSDT', 'quoteVolume': '1234.5'}, {'symbol': 'BBBUSDT', 'quoteVolume': '9'}])
    assert binance.futures_vol24() == {'AAAUSDT': 1234.5, 'BBBUSDT': 9.0}


def test_the_signal_loop_wiring_is_flagged_failsafe_and_outside_the_lock():
    src = inspect.getsource(bot.run_cycle)
    assert src.index('binance.futures_vol24()') < src.index('with trades.LOCK:', src.index('binance.futures_vol24()'))          # the network read happens BEFORE the lock
    wired = src[src.index("if config.JOURNAL_P1:             # A5"):]
    assert "sig['p1'] = trades.p1_context(" in wired[:700] and 'except Exception' in wired[:1400]                               # inside a try: a failure never touches the signal
    assert src.count('config.JOURNAL_P1') == 2


# ------------------------------------------------------------------ entry fill record
def _sig_with_entry(qty=10.0, price=100.0):
    s = _signal()
    s['live_qty'], s['live_entry_price'] = qty, price
    return s


def _trade(oid, price, qty):
    return {'orderId': oid, 'price': str(price), 'qty': str(qty)}


def test_off_nothing_is_stored_and_no_call_is_made(monkeypatch):
    called = []
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: called.append(1) or [])
    s = _sig_with_entry()
    execution._record_entry_fill(s, 'AAAUSDT', {'orderId': 5}, 'order_avg', LIVE)
    execution._record_entry_fill_now(s, 'AAAUSDT', {'orderId': 5}, 'order_avg', LIVE) if config.ENTRY_FILL_RECORD else None
    assert called == [] and not [k for k in s if 'entry_price_source' in k or 'avg_fill' in k]


def test_on_the_real_weighted_average_is_stored_and_entry_price_is_untouched(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    seen = []
    monkeypatch.setattr(execution.live_be, '_request', lambda m, path, params=None: seen.append((m, path, params)) or [_trade(5, 100.0, 4), _trade(5, 101.0, 6), _trade(9, 50.0, 3)])
    s = _sig_with_entry()
    execution._record_entry_fill_now(s, 'AAAUSDT', {'orderId': 5}, 'order_avg', LIVE)
    assert seen == [('GET', '/fapi/v1/userTrades', {'symbol': 'AAAUSDT', 'orderId': 5, 'limit': 1000})]
    assert s['live_entry_avg_fill'] == pytest.approx(100.6) and s['live_entry_fill_qty'] == 10.0 and s['live_entry_fills_n'] == 2        # the other order's fill is ignored
    assert s['live_entry_fill_source'] == 'trades' and s['live_entry_price_source'] == 'order_avg' and s['live_entry_fill_diff_bps'] == pytest.approx(60.0)
    assert s['live_entry_price'] == 100.0 and s['live_qty'] == 10.0                                                                      # NOTHING that trading uses changed


def test_fills_that_do_not_add_up_are_read_again_once(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    naps, reads = [], []
    monkeypatch.setattr(execution.time, 'sleep', lambda x: naps.append(x))
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (reads.append(1), [_trade(5, 100.0, 4)] if len(reads) == 1 else [_trade(5, 100.0, 4), _trade(5, 102.0, 6)])[1])
    s = _sig_with_entry()
    execution._record_entry_fill_now(s, 'AAAUSDT', {'orderId': 5}, 'position', LIVE)
    assert len(reads) == 2 and naps == [execution.ENTRY_FILL_RETRY_S] and s['live_entry_fill_qty'] == 10.0 and s['live_entry_price_source'] == 'position'


def test_a_failing_or_empty_listing_leaves_only_the_source_and_never_raises(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    monkeypatch.setattr(execution.time, 'sleep', lambda x: None)
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('429')))
    s = _sig_with_entry()
    execution._record_entry_fill_now(s, 'AAAUSDT', {'orderId': 5}, 'planned', LIVE)
    assert s['live_entry_price_source'] == 'planned' and 'live_entry_avg_fill' not in s
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: [])
    s2 = _sig_with_entry()
    execution._record_entry_fill_now(s2, 'AAAUSDT', {'orderId': 5}, 'planned', LIVE)
    assert s2['live_entry_fill_source'] == 'unavailable'


def test_an_order_without_an_id_makes_no_call(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (_ for _ in ()).throw(AssertionError('no call expected')))
    s = _sig_with_entry()
    execution._record_entry_fill_now(s, 'AAAUSDT', {}, 'order_avg', LIVE)
    assert s['live_entry_price_source'] == 'order_avg'


def test_the_record_runs_after_the_protection_is_placed():
    src = inspect.getsource(execution._execute_entry_inner)
    assert src.index('_place_protective_orders(sig, fsym, opp_side, filled_qty') < src.index('_record_entry_fill(')


def test_the_real_entry_path_with_the_flag_on_changes_only_the_new_fields(monkeypatch):
    """Testnet engine through the real entry code: the same entry with the flag off and on gives the same entry_price/qty/orders; the on-run adds the new fields."""
    results = {}
    for flag in (False, True):
        monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', flag)
        orders = []
        monkeypatch.setattr(execution.be, 'new_order', lambda *a, **k: orders.append((a[:3], k.get('quantity'), k.get('reduce_only'))) or {'orderId': 77, 'avgPrice': '100.5', 'executedQty': str(k.get('quantity', 1))})
        monkeypatch.setattr(execution.be, '_request', lambda m, path, params=None: [_trade(77, 100.5, 1e9)] if 'userTrades' in path else [])
        monkeypatch.setattr(execution.time, 'sleep', lambda x: None)
        sig = _signal(entry=100.0, atr=2.0)
        execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
        import threading
        for t in [t for t in threading.enumerate() if t.name == 'entry-fill-record']:
            t.join(5)
        results[flag] = (sig, orders)
    off, on = results[False][0], results[True][0]
    assert off['exec_status'] == on['exec_status'] == 'open' and off['exec_entry_price'] == on['exec_entry_price'] == 100.5 and off['exec_qty'] == on['exec_qty']
    assert results[False][1] == results[True][1]                                                           # the very same orders were sent
    assert 'exec_entry_avg_fill' not in off and on['exec_entry_price_source'] == 'order_avg' and on['exec_entry_avg_fill'] == pytest.approx(100.5)


def test_the_network_read_never_runs_on_the_callers_thread(monkeypatch):
    """The entry runs inside bot.run_cycle's trades.LOCK: _record_entry_fill must only store the source and hand the read to a daemon thread."""
    import threading
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    reader = []
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: reader.append(threading.current_thread()) or [_trade(5, 100.0, 10)])
    s = _sig_with_entry()
    execution._record_entry_fill(s, 'AAAUSDT', {'orderId': 5}, 'order_avg', LIVE)
    assert s['live_entry_price_source'] == 'order_avg'                                  # stored at once, no network
    for t in [t for t in threading.enumerate() if t.name == 'entry-fill-record']:
        t.join(5)
    assert reader and all(t is not threading.main_thread() and t.name == 'entry-fill-record' and t.daemon for t in reader)
    assert s['live_entry_avg_fill'] == 100.0


def test_a_thread_that_cannot_start_never_raises(monkeypatch):
    monkeypatch.setattr(config, 'ENTRY_FILL_RECORD', True)
    monkeypatch.setattr(execution.threading, 'Thread', lambda *a, **k: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
    execution._record_entry_fill(_sig_with_entry(), 'AAAUSDT', {'orderId': 5}, 'order_avg', LIVE)
