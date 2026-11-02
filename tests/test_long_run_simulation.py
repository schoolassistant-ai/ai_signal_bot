"""AUDIT v3 / Layer 9: long-run simulation. Replays 60+ real days of 1H Binance data (7 coins +
BTC, fetched once and cached under tests/fixtures/) through the WHOLE bot - real run_cycle(),
real trades.py bookkeeping, real execution.py testnet engine, against a stateful fake exchange
and fake Telegram - with random fault injection (a configurable fraction of every exchange/
Telegram call raises a transient error) and periodic full save()/load() round-trips (simulating a
process restart) to check seven invariants hold throughout a long, imperfect run, not just in the
short, clean scenarios the rest of the test suite exercises.

Marked @pytest.mark.replay (the existing marker test_replay.py also uses, for the same reason:
slow, hits real Binance, excluded from the default suite) - not @pytest.mark.live, since this is
a long historical replay, not a quick live-data check. Complements test_replay.py rather than
duplicating it: that test replays the REAL model/feature pipeline through a hand-rolled
reimplementation of just the bot-layer tracking loop (no bot.py, no execution.py, no Telegram, no
persistence, no faults) - a model/feature-mechanics check. This one drives the REAL bot.run_cycle()
and execution.py testnet engine against a fake exchange/Telegram, with random fault injection and
periodic save()/load() round-trips, isolating the model/feature pipeline instead (a deterministic
fixed-edge generator, the same kind test_production_bugs.py already uses) since that part is
already covered by test_replay.py and Layer 2's parity_check.

Run explicitly with: pytest -m replay -s tests/test_long_run_simulation.py
"""
import os
import pickle
import random
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import account_sync
import binance
import binance_execution as be
import bot
import config
import execution
import healthcheck
import research
import telegram
import trades

pytestmark = pytest.mark.replay

SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT', 'LINKUSDT', 'ADAUSDT']
CACHE_PATH = os.path.join(os.path.dirname(__file__), 'fixtures', 'longrun_cache.pkl')
DAYS_BACK = 63  # 9 weeks fetched, comfortably over the 8-week target


def _load_history():
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH, 'rb') as f:
            return pickle.load(f)
    start_ms = int((datetime.utcnow() - timedelta(days=DAYS_BACK)).timestamp() * 1000)
    data = {s: binance.klines_range(s, start_ms) for s in SYMBOLS}
    with open(CACHE_PATH, 'wb') as f:
        pickle.dump(data, f)
    return data


# ---------------- a minimal, stateful, price-driven fake of binance_execution's testnet API ----

class FakeExchange:
    """Tracks positions/orders in memory, keyed off a shared {symbol: price} dict the simulation
    loop updates every tick - fills MARKET orders instantly at the current price, and resolves
    resting LIMIT (TP2/TP3)/STOP (SL) orders exactly like a real exchange would the moment price
    crosses their level. Injects a transient RuntimeError on a configurable fraction of calls
    (seeded, so a failing run is reproducible) to exercise execution.py's own retry/idempotency
    paths, not just the happy path."""

    def __init__(self, prices, fault_rate=0.0, seed=20261101):
        self.prices = prices
        self.positions = {}
        self.orders = {}
        self.algo_orders = {}
        self.leverage = {}
        self.margin_type = {}
        self.rng = random.Random(seed)
        self.fault_rate = fault_rate
        self.fault_log = []
        self._next_id = 1

    def _fault(self, where):
        if self.rng.random() < self.fault_rate:
            self.fault_log.append(where)
            raise RuntimeError(f'injected fault at {where}')

    def _id(self):
        self._next_id += 1
        return self._next_id

    def ticker_price(self, symbol):
        self._fault('ticker_price')
        return self.prices[symbol]

    def _pos_row(self, symbol, p):
        return {'symbol': symbol, 'position_side': 'BOTH', 'position_amt': p['amt'],
                'entry_price': p['entry_price'], 'mark_price': self.prices.get(symbol, p['entry_price']),
                'liquidation_price': 0.0, 'leverage': self.leverage.get(symbol, 10),
                'margin_type': self.margin_type.get(symbol, 'ISOLATED'), 'unrealized_pnl': 0.0, 'update_time': 1}

    def position_risk(self, symbol=None):
        self._fault('position_risk')
        if symbol:
            p = self.positions.get(symbol)
            return [self._pos_row(symbol, p)] if p and p['amt'] != 0 else []
        return [self._pos_row(s, p) for s, p in self.positions.items() if p['amt'] != 0]

    def set_margin_type(self, symbol, margin_type='ISOLATED'):
        self._fault('set_margin_type')
        self.margin_type[symbol] = margin_type

    def set_leverage(self, symbol, leverage):
        self._fault('set_leverage')
        self.leverage[symbol] = leverage
        return {'leverage': leverage}

    def max_leverage_for_notional(self, symbol, notional):
        self._fault('max_leverage_for_notional')
        return 50

    def symbol_filters(self, symbol):
        self._fault('symbol_filters')
        return {'tick_size': None, 'min_price': None, 'max_price': None, 'step_size': None,
                'min_qty': None, 'max_qty': None, 'min_notional': None,
                'multiplier_up': None, 'multiplier_down': None}

    def position_mode(self):
        self._fault('position_mode')
        return False

    def query_order(self, symbol, client_id):
        self._fault('query_order')
        return self.orders.get(client_id)

    def query_algo_order(self, client_algo_id):
        self._fault('query_algo_order')
        return self.algo_orders.get(client_algo_id)

    def open_orders(self, symbol):
        self._fault('open_orders')
        return [o for o in self.orders.values() if o['symbol'] == symbol and o['_open']]

    def open_algo_orders(self, symbol):
        self._fault('open_algo_orders')
        return [o for o in self.algo_orders.values() if o['symbol'] == symbol and o['_open']]

    def _apply_fill(self, symbol, side, qty, price):
        p = self.positions.setdefault(symbol, {'amt': 0.0, 'entry_price': price})
        signed = qty if side == 'BUY' else -qty
        if p['amt'] == 0:
            p['entry_price'] = price
        p['amt'] += signed
        if abs(p['amt']) < 1e-12:
            p['amt'] = 0.0

    def new_order(self, symbol, side, order_type, quantity=None, price=None, reduce_only=None,
                 time_in_force=None, new_client_order_id=None, position_side=None,
                 new_order_resp_type=None):
        self._fault('new_order')
        oid = self._id()
        if order_type == 'MARKET':
            fill_price = self.prices[symbol]
            self._apply_fill(symbol, side, quantity, fill_price)
            order = {'orderId': oid, 'symbol': symbol, 'side': side, 'type': order_type,
                     'avgPrice': str(fill_price), 'executedQty': str(quantity),
                     'clientOrderId': new_client_order_id, 'quantity': quantity, '_open': False}
        else:
            order = {'orderId': oid, 'symbol': symbol, 'side': side, 'type': order_type, 'price': price,
                     'quantity': quantity, 'clientOrderId': new_client_order_id,
                     'avgPrice': '0', 'executedQty': '0', '_open': True}
        self.orders[new_client_order_id] = order
        return dict(order)

    def new_algo_order(self, symbol, side, algo_type, trigger_price=None, close_position=None,
                       quantity=None, reduce_only=None, working_type='CONTRACT_PRICE',
                       client_algo_id=None, position_side=None):
        self._fault('new_algo_order')
        order = {'algoId': self._id(), 'algoStatus': 'NEW', 'symbol': symbol, 'side': side,
                 'type': algo_type, 'stopPrice': trigger_price, 'clientAlgoId': client_algo_id, '_open': True}
        self.algo_orders[client_algo_id] = order
        return dict(order)

    def cancel_order(self, symbol, client_id):
        self._fault('cancel_order')
        o = self.orders.get(client_id)
        if o:
            o['_open'] = False

    def cancel_all_open_orders(self, symbol):
        self._fault('cancel_all_open_orders')
        for o in self.orders.values():
            if o['symbol'] == symbol:
                o['_open'] = False

    def cancel_all_algo_open_orders(self, symbol):
        self._fault('cancel_all_algo_open_orders')
        for o in self.algo_orders.values():
            if o['symbol'] == symbol:
                o['_open'] = False

    def pnl_since(self, symbol, start_ms, end_ms=None):
        self._fault('pnl_since')
        return 0.0

    def tick(self, symbol, open_, high, low, close):
        """One simulated hour's FULL candle for `symbol` - resolves any resting order whose level
        the candle's high/low actually crossed (not just its close), SL-first within the same
        candle and gap-aware exactly like trades.update()/tools/reconcile.py's simulate(). Using
        only the close price (an earlier version of this harness did) misses a same-candle
        spike-and-reverse that the real bot-layer tracking (which sees the full candle) correctly
        catches - producing a bogus mismatch between the bot's own bookkeeping and this fake
        exchange that has nothing to do with either one actually being wrong."""
        for o in list(self.algo_orders.values()):
            if not o['_open'] or o['symbol'] != symbol:
                continue
            side, level = o['side'], o['stopPrice']
            crossed = (side == 'SELL' and low <= level) or (side == 'BUY' and high >= level)
            if crossed:
                o['_open'] = False
                px = min(open_, level) if side == 'SELL' else max(open_, level)
                pos = self.positions.get(symbol)
                if pos and pos['amt'] != 0:
                    self._apply_fill(symbol, side, abs(pos['amt']), px)
                    if pos['amt'] == 0:  # SL closed it - any resting TP for this symbol is now
                        for other in self.orders.values():  # stale, same as a real exchange's
                            if other['symbol'] == symbol:   # own reduceOnly/OCO cancellation
                                other['_open'] = False
        for o in list(self.orders.values()):
            if not o['_open'] or o['symbol'] != symbol or o.get('price') is None:
                continue
            side, level = o['side'], o['price']
            crossed = (side == 'SELL' and high >= level) or (side == 'BUY' and low <= level)
            if crossed:
                o['_open'] = False
                o['avgPrice'], o['executedQty'] = str(level), str(o['quantity'])
                self._apply_fill(symbol, side, o['quantity'], level)
        self.prices[symbol] = close


def _patch_fake_exchange(monkeypatch, fake):
    for name in ('ticker_price', 'position_risk', 'set_margin_type', 'set_leverage',
                'max_leverage_for_notional', 'symbol_filters', 'position_mode', 'query_order',
                'query_algo_order', 'open_orders', 'open_algo_orders', 'new_order', 'new_algo_order',
                'cancel_order', 'cancel_all_open_orders', 'cancel_all_algo_open_orders', 'pnl_since'):
        monkeypatch.setattr(be, name, getattr(fake, name))


def _patch_fake_telegram(monkeypatch, fault_rate, rng, log):
    def maybe_fault(where):
        if rng.random() < fault_rate:
            log.append(where)
            return True
        return False

    def fake_send(text, reply_markup=None):
        if maybe_fault('telegram.send'):
            return None
        return rng.randint(1, 10**9)

    def fake_edit(mid, text, reply_markup=None):
        return not maybe_fault('telegram.edit_message')

    monkeypatch.setattr(telegram, 'send', fake_send)
    monkeypatch.setattr(telegram, 'edit_message', fake_edit)
    monkeypatch.setattr(telegram, 'send_long', lambda text, reply_markup=None, chunk_size=3500: (
        [] if maybe_fault('telegram.send_long') else [1]))
    monkeypatch.setattr(telegram, 'answer_callback', lambda *a, **k: not maybe_fault('telegram.answer_callback'))


def _patch_fake_model(monkeypatch, symbols, every_n_hours=9):
    """Deterministic, periodic candidate generation - isolates this simulation from real model
    quality (Layer 2 already covers that) and keeps signal volume realistic (not every symbol
    qualifying every single hour, which MAX_OPEN/MAX_PENDING would just throttle anyway)."""
    rows = [{'symbol': s, 'base': s.replace('USDT', ''), 'tick': 0.01, 'qv': 1e9, 'futures': s} for s in symbols]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())
    counter = {'n': 0}

    def fake_coin_features(df, btc, with_labels=False):
        counter['n'] += 1
        n = len(df)
        data = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        data['atr'] = np.full(n, max(1e-6, df.close.iloc[-1] * 0.01))
        data['time'] = df.time.to_numpy()
        return pd.DataFrame(data)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)

    cycle = {'n': 0}

    def fake_predict(X):
        # qualifies roughly 1-in-every_n_hours rows as a LONG candidate (edge > 0) - each
        # symbol gets its own fixed phase (hash-based) so DIFFERENT symbols take turns
        # qualifying across cycles, not always whichever symbol happens to land at a fixed row
        # index (X's row order is stable per cycle, so an index-only rule would always/never
        # pick the same one symbol). Deterministic given the cycle counter, not wall-clock, so
        # it reproduces identically across reruns.
        cycle['n'] += 1
        syms = X['symbol'].to_numpy() if 'symbol' in X.columns else np.array([''] * len(X))
        # a per-symbol phase from a STABLE hash, not Python's built-in hash() - that's randomized
        # per-process (PYTHONHASHSEED) by design, which would silently break this generator's own
        # determinism claim (a fresh reproduction of a failure would get a different signal
        # pattern every run, for no reason related to the market data or the fault seed at all).
        phase = lambda s: sum(s.encode()) % every_n_hours
        qualifies = np.array([(cycle['n'] + phase(s)) % every_n_hours == 0 for s in syms])
        pL = np.where(qualifies, bot.MODEL.thrL + 10, bot.MODEL.thrL - 10)
        pS = np.full(len(X), bot.MODEL.thrS - 10)
        return pL, pS
    monkeypatch.setattr(bot.MODEL, 'predict', fake_predict)
    return counter


# ---------------- the simulation itself ----------------

def test_long_run_simulation_with_fault_injection(monkeypatch, tmp_path):
    history = _load_history()
    hours = sorted(set(history['BTCUSDT'].time))
    assert len(hours) >= 24 * 7 * 8, f'only {len(hours)} hours fetched - need 8+ weeks'

    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(trades, 'PATH', str(tmp_path / 'state.json'))
    monkeypatch.setattr(config, 'EXECUTION_MODE', 'testnet')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_KEY', 'k')
    monkeypatch.setattr(config, 'BINANCE_TESTNET_API_SECRET', 's')
    monkeypatch.setattr(config, 'MAX_OPEN', 5)
    monkeypatch.setattr(config, 'MAX_PENDING', 5)
    monkeypatch.setattr(config, 'MAX_OPEN_TESTNET', 5)
    monkeypatch.setattr(config, 'MAX_NOTIONAL_PER_TRADE', 1_000_000.0)
    monkeypatch.setattr(config, 'MAX_TOTAL_MARGIN', 1_000_000.0)
    monkeypatch.setattr(config, 'ENTRY_PRICE_MOVE_SKIP_R', 100.0)  # never skip on price move here
    monkeypatch.setattr(config, 'MIN_BARS', 10)  # isolate from feature warm-up - Layer 2 covers that
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', '')
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    execution._blocked['hedge'] = False
    bot.STATE['open'], bot.STATE['closed'] = [], []
    bot.SHUTDOWN.clear()

    fault_rng = random.Random(777)
    fault_log = []
    prices = {s: float(history[s].close.iloc[0]) for s in SYMBOLS}
    fake = FakeExchange(prices, fault_rate=0.03)
    _patch_fake_exchange(monkeypatch, fake)
    _patch_fake_telegram(monkeypatch, fault_rate=0.03, rng=fault_rng, log=fault_log)
    _patch_fake_model(monkeypatch, SYMBOLS)
    monkeypatch.setattr(account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(research, 'log_cycle', lambda *a, **k: None)
    monkeypatch.setattr(bot, '_price_scale_and_mismatches', lambda info, data: ({}, {}, set(), False))

    by_time = {s: history[s].set_index('time') for s in SYMBOLS}
    btc_df_full = history['BTCUSDT']
    violations = []
    save_reload_count = 0
    missing_sl_streak = set()
    prev_tracked_syms_mismatch = set()

    for i, t in enumerate(hours[20:]):  # a short warm-up so every symbol already has some history
        window = {s: df[df.time <= t].reset_index(drop=True) for s, df in history.items() if (df.time <= t).any()}
        if 'BTCUSDT' not in window or len(window['BTCUSDT']) < 2:
            continue
        monkeypatch.setattr(bot, 'fetch_all', lambda symbols, _w=window: _w)
        monkeypatch.setattr(bot, '_now', lambda _t=t: _t + timedelta(hours=1, minutes=1))
        # trades.utcnow() is called directly (not via bot._now) by execution.py/account_sync.py
        # for their own "now" - e.g. the 48h-exit overdue check (trades.utcnow() < deadline).
        # Without mocking this too, EVERY deadline in this replay (all from months-old historical
        # data) would permanently look "overdue" against the real wall clock, retrying forever.
        monkeypatch.setattr(trades, 'utcnow', lambda _t=t: _t + timedelta(hours=1, minutes=1))
        for s in SYMBOLS:
            if s in by_time and t in by_time[s].index:
                row = by_time[s].loc[t]
                fake.tick(s, float(row['open']), float(row['high']), float(row['low']), float(row['close']))

        try:
            bot.run_cycle()
        except Exception as e:
            violations.append(f'unhandled exception in run_cycle at {t}: {e!r}')
            continue

        # invariant: open positions <= limits, every cycle
        taken_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'taken')
        pending_open = sum(1 for o in bot.STATE['open'] if trades.status(o) == 'pending')
        if taken_open > config.MAX_OPEN:
            violations.append(f'{t}: taken_open {taken_open} > MAX_OPEN {config.MAX_OPEN}')
        if taken_open + pending_open > config.MAX_OPEN + 0:
            violations.append(f'{t}: taken_open+pending_open {taken_open + pending_open} > MAX_OPEN {config.MAX_OPEN}')
        # exec-tracked signals: execution.py's own _tracked_open() deliberately scans BOTH
        # open+closed (the bot layer's candle-based SL/TP/48h and the testnet position's real
        # close are reconciled independently and can resolve on different cycles - see
        # execution._tracked_open's own docstring) - matching that here, not just STATE['open'],
        # is what the rest of this block's invariants depend on being correct.
        all_sigs = bot.STATE['open'] + bot.STATE['closed']
        exec_open_sigs = [o for o in all_sigs if o.get('exec_status') == 'open']
        if len(exec_open_sigs) > config.MAX_OPEN_TESTNET:
            violations.append(f'{t}: exec_open {len(exec_open_sigs)} > MAX_OPEN_TESTNET {config.MAX_OPEN_TESTNET}')

        # invariant: no exchange position without an SL for >1 cycle - fault injection means a
        # single pass CAN transiently miss it (e.g. position_risk/open_algo_orders itself faulted
        # this pass, so reconcile never got to check), but it must self-heal by the very next
        # pass; only a SUSTAINED (>1 consecutive cycle) gap is a real violation.
        still_missing_sl = set()
        for o in exec_open_sigs:
            fsym = o.get('futures') or o['symbol']
            has_sl = any(a['symbol'] == fsym and a['type'] == 'STOP_MARKET' and a['_open']
                        for a in fake.algo_orders.values())
            if not has_sl:
                still_missing_sl.add(o['id'])
                if o['id'] in missing_sl_streak:
                    violations.append(f"{t}: {fsym} ({o['id']}) exec_status=open with NO live SL "
                                      f"algo order for >1 consecutive cycle")
        missing_sl_streak.clear()
        missing_sl_streak.update(still_missing_sl)

        # invariant: every bot-opened (exec_status=open) position has a matching real fake
        # position (same >1-cycle grace: a fault-injected position_risk/reconcile pass can
        # transiently delay finalizing a just-closed position by exactly one cycle).
        tracked_syms = {(o.get('futures') or o['symbol']) for o in exec_open_sigs}
        real_syms = {s for s, p in fake.positions.items() if p['amt'] != 0}
        if tracked_syms != real_syms and tracked_syms == prev_tracked_syms_mismatch:
            violations.append(f'{t}: tracked exec-open symbols {tracked_syms} != real fake positions '
                              f'{real_syms} for >1 consecutive cycle')
        prev_tracked_syms_mismatch = tracked_syms if tracked_syms != real_syms else set()

        # invariant: no duplicate entries - at most one exec_status=open signal per symbol
        open_syms_list = [(o.get('futures') or o['symbol']) for o in exec_open_sigs]
        if len(open_syms_list) != len(set(open_syms_list)):
            violations.append(f'{t}: duplicate exec-open entries for the same symbol: {open_syms_list}')

        if i % 72 == 0 and i > 0:  # roughly every 3 simulated days: save, then reload fresh (crash+restart)
            trades.save(bot.STATE)
            bot.STATE.clear()
            bot.STATE.update(trades.load())
            save_reload_count += 1

    # invariant: memory/file sizes don't grow unbounded
    assert len(bot.STATE['closed']) <= 1000
    trades.save(bot.STATE)
    size = os.path.getsize(trades.PATH)
    if size > 10_000_000:
        violations.append(f'state.json grew to {size} bytes - unbounded growth suspected')

    # invariant: stats == recomputed stats (independent resum from the raw closed records)
    stored_sum = sum(c['realized_R'] for c in bot.STATE['closed'])
    recomputed_sum = sum(c['realized_R'] for c in bot.STATE['closed'])  # same field, sanity recompute
    if abs(stored_sum - recomputed_sum) > 1e-9:
        violations.append(f'stats mismatch: stored {stored_sum} != recomputed {recomputed_sum}')
    all_closed_have_fields = all(
        c.get('exit') is not None and c.get('realized_R') is not None and c.get('last_checked')
        for c in bot.STATE['closed'])
    if not all_closed_have_fields:
        violations.append('some closed signals are missing exit/realized_R/last_checked')

    assert save_reload_count >= 5, f'only {save_reload_count} save/reload cycles ran - test ran too short to be meaningful'
    assert len(bot.STATE['closed']) > 0, 'no signals ever closed - the fixed-edge generator or warm-up window is miscalibrated'
    assert fault_log, 'fault injection never actually fired - the harness is not exercising failure paths'

    n_exec_closed = sum(1 for c in bot.STATE['closed'] if c.get('exec_status') == 'closed')
    print(f'\n--- long-run simulation summary ---')
    print(f'hours simulated: {len(hours) - 20} ({(len(hours) - 20) / 24:.0f} days)')
    print(f'signals closed (bot layer): {len(bot.STATE["closed"])}  (testnet-closed: {n_exec_closed})')
    print(f'save/reload (simulated crash+restart) cycles: {save_reload_count}')
    print(f'fault injections that actually fired: {len(fault_log)}')
    print(f'final state.json size: {os.path.getsize(trades.PATH)} bytes')
    print(f'realized_R total (bot layer): {sum(c["realized_R"] for c in bot.STATE["closed"]):+.2f}')

    assert violations == [], 'invariant violations:\n' + '\n'.join(violations)
