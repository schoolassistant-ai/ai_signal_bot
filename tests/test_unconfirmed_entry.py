"""T0.13: an entry whose order could not be confirmed (timeout + failed/empty lookup) must stay 'entering', never 'error'.
Recovery (and the 10 s SL watchdog tick) adopts + protects a filled position, or closes the signal as an error only on
positive evidence (order canceled/expired/rejected, or not found after ENTRY_UNCONFIRMED_GRACE_SECONDS); a failing lookup
keeps waiting; a filled order with a flat position raises an alert. No network: every exchange call is mocked."""
from datetime import datetime, timedelta

import pytest

import account_sync
import binance_execution as be
import config
import execution
import telegram
import trades

TESTNET = execution._TESTNET_CTX
LIVE = execution._LIVE_CTX


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    monkeypatch.setattr(config, 'LEVERAGE', 10.0)
    monkeypatch.setattr(config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 0.3)
    monkeypatch.setattr(config, 'ENTRY_UNCONFIRMED_GRACE_SECONDS', 120)
    execution._blocked['hedge'] = False
    TESTNET.inflight.clear()
    LIVE.inflight.clear()

    def _no_network(*a, **k):
        raise AssertionError('network access attempted in a test')
    monkeypatch.setattr(be, '_request', _no_network)
    monkeypatch.setattr(execution.live_be, '_request', _no_network)
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    monkeypatch.setattr(be, 'symbol_tradable', lambda symbol: True)
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    monkeypatch.setattr(be, 'set_margin_type', lambda symbol, margin_type='ISOLATED': None)
    monkeypatch.setattr(be, 'set_leverage', lambda symbol, leverage: {'leverage': leverage})
    monkeypatch.setattr(be, 'max_leverage_for_notional', lambda symbol, notional: 50)
    monkeypatch.setattr(be, 'query_algo_order', lambda client_algo_id: None)
    monkeypatch.setattr(be, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(be, 'cancel_all_algo_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'cancel_all_open_orders', lambda symbol: None)
    monkeypatch.setattr(be, 'position_mode', lambda: False)
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
        'min_qty': None, 'max_qty': None, 'min_notional': None,
        'multiplier_up': None, 'multiplier_down': None})
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    return sent


@pytest.fixture
def sent(_setup):
    return _setup


def _signal(symbol='PEPEUSDT'):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal(symbol, symbol[:-4], 0.01, 'LONG', t0, 100.0, 2.0, 0.5, symbol)
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 7
    return sig


def _position(amt):
    return [{'symbol': 'PEPEUSDT', 'position_side': 'BOTH', 'position_amt': amt, 'entry_price': 100.0,
             'mark_price': 100.0, 'liquidation_price': 90.0, 'leverage': 10, 'margin_type': 'ISOLATED',
             'unrealized_pnl': 0.0, 'update_time': 1}]


def _unconfirmed(age_s=0, ctx=TESTNET):
    """A signal that is 'entering' with the T0.13 marker, `age_s` seconds old."""
    p = ctx.field_prefix
    sig = _signal()
    sig[f'{p}_status'] = 'entering'
    sig[f'{p}_client_id'] = f"{sig['id']}-E"
    sig[f'{p}_entry_unconfirmed_at'] = (trades.utcnow() - timedelta(seconds=age_s)).isoformat()
    sig['entry_time'] = trades.utcnow().isoformat()
    return sig


def _timeout_everything(monkeypatch, filled_book=None):
    """The entry call times out AND the by-id lookup fails; `filled_book` (a dict) records that the order really filled."""
    calls = []

    def new_order(symbol, side, otype, **k):
        calls.append(k)
        if k.get('new_client_order_id', '').endswith('-E'):
            if filled_book is not None:
                filled_book['filled'] = True
            raise RuntimeError('timeout')
        return {'orderId': 1}

    def query_order(symbol, client_id):
        raise RuntimeError('lookup down')
    monkeypatch.setattr(be, 'new_order', new_order)
    monkeypatch.setattr(be, 'query_order', query_order)
    return calls


# ---------- the entry path ----------

def test_timeout_and_failed_lookup_stays_entering_never_error(monkeypatch, sent):
    book = {}
    calls = _timeout_everything(monkeypatch, book)
    saves = []
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    execution.on_signal_sent(st, sig, lambda: saves.append(sig['exec_status']))
    assert sig['exec_status'] == 'entering'
    assert sig['exec_entry_unconfirmed_at']
    assert 'exec_skip_reason' not in sig
    assert len([c for c in calls if c.get('new_client_order_id', '').endswith('-E')]) == 1     # never a blind retry
    assert saves == ['entering', 'entering']                                                    # breadcrumb + unconfirmed marker saved
    assert len(sent) == 1


def test_unconfirmed_message_exact_text(monkeypatch, sent):
    _timeout_everything(monkeypatch)
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sent == [f"{TESTNET.telegram_prefix} ⚠️ PEPEUSDT: مقدرناش نأكد أمر الدخول - بنفضل نراقب المركز كل "
                    f"{config.SL_WATCHDOG_INTERVAL_SECONDS} ثواني ولو اتفتح هنحميه فوراً"]


def test_definitive_rejection_is_an_error_immediately(monkeypatch, sent):
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(be.BinanceAPIError(-2019, 'Margin is insufficient.')))
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: (_ for _ in ()).throw(RuntimeError('lookup down')))
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sig['exec_status'] == 'error'
    assert '-2019' in sig['exec_skip_reason'] and 'rejected' in sig['exec_skip_reason']
    assert 'exec_entry_unconfirmed_at' not in sig


@pytest.mark.parametrize('code', [-1007, -1006, -1001, -1000, -9999, -4116])
def test_execution_status_unknown_api_error_stays_entering(monkeypatch, code):
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(be.BinanceAPIError(code, 'status unknown')))
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sig['exec_status'] == 'entering' and sig['exec_entry_unconfirmed_at']


def test_duplicate_client_id_lookup_finding_the_order_still_works(monkeypatch):
    """-4116 on the entry means the order EXISTS: the by-id lookup result is used (not treated as a rejection)."""
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: None)       # pre-entry check: nothing yet
    state = {'n': 0}

    def query(symbol, client_id):
        state['n'] += 1
        return None if state['n'] == 1 else {'orderId': 5, 'avgPrice': '100', 'executedQty': '2.5', 'status': 'FILLED'}
    monkeypatch.setattr(be, 'query_order', query)
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: (_ for _ in ()).throw(be.BinanceAPIError(-4116, 'ClientOrderId is duplicated.'))
                        if k.get('new_client_order_id', '').endswith('-E') else {'orderId': 2})
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1})
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sig['exec_status'] == 'open' and sig['exec_qty'] == 2.5


# ---------- recovery: a filled position is adopted and protected ----------

def test_recovery_adopts_and_protects_a_filled_unconfirmed_entry(monkeypatch, sent):
    algo, orders = [], []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.5))
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo.append(k) or {'algoId': 1})
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: orders.append(k) or {})
    sig = _unconfirmed()
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'open' and sig['exec_qty'] == 2.5 and sig['exec_entry_price'] == 100.0
    assert sent == [f"{TESTNET.telegram_prefix} ⚠️ PEPEUSDT: استرجعنا صفقة حقيقية كانت معلقة من قبل إعادة التشغيل - الحماية مُفعّلة دلوقتي"]
    assert len(algo) == 1 and algo[0]['client_algo_id'] == f"{sig['id']}-SL"          # SL first
    assert len(orders) == 2                                                             # TP legs


def test_watchdog_tick_alone_adopts_within_one_tick(monkeypatch):
    """The 10 s watchdog (not the hourly reconcile) protects the position: the SL invariant is 60 s."""
    algo = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.5))
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo.append(k) or {'algoId': 1})
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})
    sig = _unconfirmed()
    execution.sl_watchdog_tick({'open': [sig], 'closed': []}, TESTNET)
    assert sig['exec_status'] == 'open' and len(algo) == 1


def test_watchdog_tick_is_free_when_nothing_is_unconfirmed(monkeypatch):
    calls = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: calls.append(1) or [])
    monkeypatch.setattr(be, 'query_order', lambda *a: calls.append(1))
    plain = _signal()
    plain['exec_status'] = 'entering'                       # a crash-style breadcrumb WITHOUT the marker: not the watchdog's job
    plain['exec_client_id'] = f"{plain['id']}-E"
    done = _signal('DOGEUSDT')
    done['exec_status'] = 'open'
    execution.sl_watchdog_tick({'open': [plain, done], 'closed': []}, TESTNET)
    assert calls == []


def test_in_flight_entry_is_never_touched_by_the_watchdog(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: _position(2.5))
    algo = []
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: algo.append(k) or {'algoId': 1})
    sig = _unconfirmed()
    execution._inflight_begin(sig, TESTNET)
    execution.sl_watchdog_tick({'open': [sig], 'closed': []}, TESTNET)
    assert sig['exec_status'] == 'entering' and algo == []


def test_position_read_failure_keeps_waiting(monkeypatch):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: (_ for _ in ()).throw(RuntimeError('down')))
    sig = _unconfirmed(age_s=10_000)
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'entering'


# ---------- recovery: flat position ----------

def test_flat_lookup_failure_keeps_waiting_even_after_the_grace(monkeypatch):
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: (_ for _ in ()).throw(RuntimeError('lookup down')))
    sig = _unconfirmed(age_s=10_000)
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'entering'


def test_flat_order_not_found_waits_until_the_grace_then_errors(monkeypatch, sent):
    sig = _unconfirmed(age_s=119)
    st = {'open': [sig], 'closed': []}
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering'
    sig['exec_entry_unconfirmed_at'] = (trades.utcnow() - timedelta(seconds=121)).isoformat()
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'error' and 'not found' in sig['exec_skip_reason']


@pytest.mark.parametrize('status', ['CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'])
def test_flat_order_canceled_expired_rejected_errors_at_once(monkeypatch, status):
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'status': status, 'executedQty': '0'})
    sig = _unconfirmed(age_s=1)
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'error' and status.lower() in sig['exec_skip_reason']


def test_flat_but_order_filled_alerts_once_and_errors_only_after_the_grace(monkeypatch, sent):
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'status': 'FILLED', 'executedQty': '2.5', 'avgPrice': '100'})
    sig = _unconfirmed(age_s=5)
    st = {'open': [sig], 'closed': []}
    execution.recover_orphaned_entries(st)
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering'
    assert sent == [f"{TESTNET.telegram_prefix} 🚨 PEPEUSDT: أمر الدخول اتنفذ على المنصة بس المركز مسطح - "
                    f"اتقفل برة البوت أو القراءة متأخرة. راجعه يدوي"]                 # exactly one alert
    sig['exec_entry_unconfirmed_at'] = (trades.utcnow() - timedelta(seconds=500)).isoformat()
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'error' and 'filled but the position is flat' in sig['exec_skip_reason']


def test_filled_but_position_read_lags_then_shows_the_position_is_adopted(monkeypatch):
    """The position read lagging the fill (flat first, real next tick) must end as an adopted position, not an error."""
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'status': 'FILLED', 'executedQty': '2.5'})
    pos = {'rows': []}
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: pos['rows'])
    monkeypatch.setattr(be, 'new_algo_order', lambda *a, **k: {'algoId': 1})
    monkeypatch.setattr(be, 'new_order', lambda *a, **k: {})
    sig = _unconfirmed(age_s=10)
    st = {'open': [sig], 'closed': []}
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering'
    pos['rows'] = _position(2.5)
    execution.sl_watchdog_tick(st, TESTNET)
    assert sig['exec_status'] == 'open'


def test_flat_order_still_working_waits_and_alerts_once_after_the_grace(monkeypatch, sent):
    monkeypatch.setattr(be, 'query_order', lambda symbol, client_id: {'status': 'NEW', 'executedQty': '0'})
    sig = _unconfirmed(age_s=60)
    st = {'open': [sig], 'closed': []}
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering' and sent == []
    sig['exec_entry_unconfirmed_at'] = (trades.utcnow() - timedelta(seconds=300)).isoformat()
    execution.recover_orphaned_entries(st)
    execution.recover_orphaned_entries(st)
    assert sig['exec_status'] == 'entering'
    assert sent == [f"{TESTNET.telegram_prefix} ⚠️ PEPEUSDT: أمر الدخول لسه شغال على المنصة (NEW) "
                    f"بعد 120 ثانية - لسه بنراقبه"]                                   # G7: exact text, exactly one alert


def test_unreadable_marker_is_treated_as_fresh_never_as_expired(monkeypatch):
    sig = _unconfirmed()
    sig['exec_entry_unconfirmed_at'] = 'garbage'
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'entering'


def test_crash_style_entering_without_the_marker_keeps_the_old_immediate_error(monkeypatch):
    sig = _signal()
    sig['exec_status'] = 'entering'
    sig['exec_client_id'] = f"{sig['id']}-E"
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'error'


def test_no_order_is_ever_placed_or_cancelled_while_waiting(monkeypatch):
    forbidden = []
    for name in ('new_order', 'new_algo_order', 'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders',
                 'cancel_all_algo_open_orders'):
        monkeypatch.setattr(be, name, lambda *a, _n=name, **k: forbidden.append(_n))
    sig = _unconfirmed(age_s=500)
    execution.recover_orphaned_entries({'open': [sig], 'closed': []})
    assert sig['exec_status'] == 'error' and forbidden == []


# ---------- the same logic on the LIVE engine ----------

def test_live_engine_adopts_and_protects_the_same_way(monkeypatch):
    live = execution.live_be
    algo = []
    monkeypatch.setattr(live, 'enabled', lambda: True)
    monkeypatch.setattr(live, 'position_risk', lambda symbol=None: _position(2.5))
    monkeypatch.setattr(live, 'new_algo_order', lambda *a, **k: algo.append(k) or {'algoId': 1})
    monkeypatch.setattr(live, 'new_order', lambda *a, **k: {})
    monkeypatch.setattr(live, 'query_algo_order', lambda *a, **k: None)
    monkeypatch.setattr(live, 'open_orders', lambda symbol: [])
    monkeypatch.setattr(live, 'open_algo_orders', lambda symbol: [])
    monkeypatch.setattr(live, 'symbol_filters', lambda symbol: {
        'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None, 'min_qty': None, 'max_qty': None,
        'min_notional': None, 'multiplier_up': None, 'multiplier_down': None})
    sig = _unconfirmed(ctx=LIVE)
    execution.sl_watchdog_tick({'open': [sig], 'closed': []}, LIVE)
    assert sig['live_status'] == 'open' and len(algo) == 1


def test_live_engine_flat_not_found_errors_only_after_the_grace(monkeypatch):
    live = execution.live_be
    monkeypatch.setattr(live, 'enabled', lambda: True)
    monkeypatch.setattr(live, 'position_risk', lambda symbol=None: [])
    monkeypatch.setattr(live, 'query_order', lambda symbol, client_id: None)
    sig = _unconfirmed(age_s=30, ctx=LIVE)
    st = {'open': [sig], 'closed': []}
    execution.live_recover_orphaned_entries(st)
    assert sig['live_status'] == 'entering'
    sig['live_entry_unconfirmed_at'] = (trades.utcnow() - timedelta(seconds=121)).isoformat()
    execution.live_recover_orphaned_entries(st)
    assert sig['live_status'] == 'error'


# ---------- the orphan alert (positions with no signal) ----------

def test_untracked_position_with_no_orders_at_all_alerts_and_is_never_touched(monkeypatch, sent):
    touched = []
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [{'symbol': 'ICPUSDT', 'position_amt': 3.0}])
    for name in ('new_order', 'new_algo_order', 'cancel_order', 'cancel_algo_order'):
        monkeypatch.setattr(be, name, lambda *a, _n=name, **k: touched.append(_n))
    st = {'open': [], 'closed': [], 'manual_positions': []}
    keys = execution.check_hidden_positions(st, TESTNET, scan_orphans=True)
    assert keys == ['exec:ICPUSDT:orphan']
    assert sent == [f"{TESTNET.telegram_prefix} 🚨 ICPUSDT: مركز حقيقي مفتوح ومفيش إشارة بتتابعه ومش مسجل كمركز يدوي - "
                    f"البوت مش بيديره ومفيش ضمان إن عليه SL. راجعه فوراً"]
    assert touched == []


def test_an_entering_signal_and_a_manual_position_are_not_orphans(monkeypatch, sent):
    monkeypatch.setattr(be, 'position_risk', lambda symbol=None: [{'symbol': 'PEPEUSDT', 'position_amt': 3.0},
                                                                  {'symbol': 'SOLUSDT', 'position_amt': -1.0}])
    sig = _unconfirmed()
    st = {'open': [sig], 'closed': [], 'manual_positions': [{'symbol': 'SOLUSDT'}]}
    assert execution.check_hidden_positions(st, TESTNET, scan_orphans=True) == [] and sent == []
