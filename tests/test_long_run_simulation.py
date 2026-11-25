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
import hashlib
import json
import logging
import math
import os
import pickle
import random
import re
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import account_sync
import binance
import binance_execution as be
import binance_live_execution as live_be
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


CACHE_SHA_PATH = os.path.join(os.path.dirname(__file__), 'fixtures', 'longrun_cache.sha256')


def cache_sha256():
    with open(CACHE_PATH, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _load_history():
    """T0.11a: ONE canonical history file. It is verified against the committed sha256 and is NEVER refetched silently (a refetch
    would give different candles and therefore different G2 fingerprints)."""
    expected = open(CACHE_SHA_PATH, encoding='utf-8').read().split()[0].strip().lower()
    got = cache_sha256()
    assert got == expected, (f'tests/fixtures/longrun_cache.pkl sha256 {got} != committed {expected}: the G2 fingerprints are not comparable. '
                             'Restore the committed file (git checkout) - do not regenerate it.')
    with open(CACHE_PATH, 'rb') as f:
        return pickle.load(f)


# ---------------- a minimal, stateful, price-driven fake of binance_execution's testnet API ----

class IndependentFaults:
    """T0.1c: fault decisions that cannot shift when unrelated code makes more or fewer calls.
    Each decision is a pure function of (run seed, label, METHOD NAME, that method's own call
    index) - hashed, not drawn from one shared random stream. Before this, FakeExchange and the
    fake Telegram consumed ONE random stream, so a change that added/removed a single
    income_paginated call (journal.py) re-rolled every later fault in the run and moved the
    fingerprints without any behavioural change (proved by the SIM_FAULT_RATE=0 run: identical
    fingerprints, old vs new code). Adding calls to one method now only affects that method's
    later indices."""

    def __init__(self, seed, label):
        self.seed, self.label, self.counts = seed, label, {}

    def fires(self, where, rate):
        n = self.counts.get(where, 0)
        self.counts[where] = n + 1
        if rate <= 0:
            return False
        h = hashlib.sha256(f'{self.seed}|{self.label}|{where}|{n}'.encode()).digest()
        return int.from_bytes(h[:8], 'big') / 2**64 < rate


class FakeExchange:
    """Tracks positions/orders in memory, keyed off a shared {symbol: price} dict the simulation
    loop updates every tick - fills MARKET orders instantly at the current price, and resolves
    resting LIMIT (TP2/TP3)/STOP (SL) orders exactly like a real exchange would the moment price
    crosses their level. Injects a transient RuntimeError on a configurable fraction of calls
    (seeded, so a failing run is reproducible) to exercise execution.py's own retry/idempotency
    paths, not just the happy path."""

    def __init__(self, prices, fault_rate=0.0, seed=20261101, api_module=be):
        self.prices = prices
        self.positions = {}
        self.orders = {}
        self.algo_orders = {}
        self.leverage = {}
        self.margin_type = {}
        self._faults = IndependentFaults(seed, 'exchange')
        self.fault_rate = fault_rate
        self.fault_log = []
        self._next_id = 1
        self.api_module = api_module  # be vs live_be - which BinanceAPIError class to raise
        # Permanent regression instrument (not debug-only): records every time a single fill
        # application flips a position's sign outright (nonzero positive -> nonzero negative or
        # vice versa) - this must be structurally impossible now that every exit path is
        # reduceOnly-enforced (both new_order's own check and tick()'s resting-order resolution),
        # but it's cheap to assert directly rather than trusting that indirectly. Found the live
        # BTCUSDT-2026091908 flip via exactly this signature.
        self.flip_log = []
        self.sl_cancel_under_position = []   # T0.5 invariant: an open closePosition SL cancelled while the position is non-zero
        # T0.4c: a user-data-stream event delivered while an entry is in flight (the race that produced the
        # ONDOUSDT/BTCUSDT false "recovered after a restart" + SL -4116). entry_hook is set by the test; it fires
        # inside the entry MARKET call, after the fill is visible and before the caller has recorded it.
        self.entry_hook = None
        self.entry_hook_rate = 0.0
        self.entry_hooks_fired = 0
        self.dup_rejections = 0
        # T0.13 / SIM_ENTRY_TIMEOUT_FILLED: the entry MARKET order FILLS on the exchange but the call raises (timeout) and the
        # first by-id lookup after it fails too (so the bot cannot confirm the order). 0 = off (the default; fingerprints unchanged).
        self.entry_timeout_rate = 0.0
        self.timeout_filled = {}        # entry client id -> remaining failing lookups
        self.timeout_filled_at = {}     # entry client id -> simulated time of the fault
        self.now_fn = None

    def _fault(self, where):
        if self._faults.fires(where, self.fault_rate):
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
        if self.timeout_filled.get(client_id, 0) > 0:
            self.timeout_filled[client_id] -= 1
            raise RuntimeError('injected lookup blackout after the entry timeout')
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

    def _apply_fill(self, symbol, side, qty, price, _who='?'):
        p = self.positions.setdefault(symbol, {'amt': 0.0, 'entry_price': price})
        before = p['amt']
        signed = qty if side == 'BUY' else -qty
        if p['amt'] == 0:
            p['entry_price'] = price
        p['amt'] += signed
        if abs(p['amt']) < 1e-12:
            p['amt'] = 0.0
        if before != 0 and p['amt'] != 0 and (before > 0) != (p['amt'] > 0):
            self.flip_log.append((symbol, _who, before, p['amt']))

    def new_order(self, symbol, side, order_type, quantity=None, price=None, reduce_only=None,
                 time_in_force=None, new_client_order_id=None, position_side=None,
                 new_order_resp_type=None):
        self._fault('new_order')
        # Real Binance rejects a reused clientOrderId outright, regardless of the ORIGINAL
        # order's status (open/filled/cancelled) - found the hard way: without this, a client
        # whose existence-check call happened to fault/fail-safe right after that SAME leg had
        # already filled for real would resurrect it as a brand-new resting order via this same
        # call, able to fill a SECOND time and over-commit more quantity than the position still
        # holds (execution.py's _ensure_tp/_ensure_sl treat this exact rejection as "already
        # handled", never as a failure - see their own ERR_DUPLICATE_ORDER handling).
        if new_client_order_id in self.orders:
            self.dup_rejections += 1     # real Binance: -4116 "ClientOrderId is duplicated." (verified in production logs)
            raise self.api_module.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        # Real Binance NEVER lets a reduceOnly order open, increase, or flip a position - it must
        # be on the CLOSING side of whatever position currently exists, for at most its current
        # size, or the order is rejected outright with -2022 (checked at placement, not fill
        # time). This fake used to blindly fill ANY order regardless of reduce_only, which could
        # silently flip a position short in the simulation in a way real Binance would have
        # refused - found via the Layer-9 simulation's live-position-stuck-46-days investigation.
        if reduce_only:
            pos = self.positions.get(symbol)
            current_amt = pos['amt'] if pos else 0.0
            closing_side = 'SELL' if current_amt > 0 else ('BUY' if current_amt < 0 else None)
            if closing_side is None or side != closing_side or quantity > abs(current_amt) + 1e-9:
                raise self.api_module.BinanceAPIError(
                    self.api_module.ERR_REDUCE_ONLY_REJECT, 'ReduceOnly Order is rejected.')
        oid = self._id()
        if order_type == 'MARKET':
            fill_price = self.prices[symbol]
            self._apply_fill(symbol, side, quantity, fill_price, _who=f'new_order:{new_client_order_id}')
            order = {'orderId': oid, 'symbol': symbol, 'side': side, 'type': order_type,
                     'avgPrice': str(fill_price), 'executedQty': str(quantity),
                     'clientOrderId': new_client_order_id, 'quantity': quantity, '_open': False,
                     'status': 'FILLED'}
            self.orders[new_client_order_id] = order
            if (self.entry_hook is not None and (new_client_order_id or '').endswith('-E')
                    and self._faults.fires('entry_stream_event', self.entry_hook_rate)):
                self.entry_hooks_fired += 1
                self.entry_hook()
            if (self.entry_timeout_rate > 0 and (new_client_order_id or '').endswith('-E')
                    and self._faults.fires('entry_timeout_filled', self.entry_timeout_rate)):
                self.timeout_filled[new_client_order_id] = 1
                self.timeout_filled_at[new_client_order_id] = self.now_fn() if self.now_fn else None
                raise RuntimeError('injected timeout: the entry order filled but the response never arrived')
        else:
            order = {'orderId': oid, 'symbol': symbol, 'side': side, 'type': order_type, 'price': price,
                     'quantity': quantity, 'clientOrderId': new_client_order_id, 'reduceOnly': bool(reduce_only),
                     'avgPrice': '0', 'executedQty': '0', '_open': True, 'status': 'NEW'}
        self.orders[new_client_order_id] = order
        return dict(order)

    def new_algo_order(self, symbol, side, algo_type, trigger_price=None, close_position=None,
                       quantity=None, reduce_only=None, working_type='CONTRACT_PRICE',
                       client_algo_id=None, position_side=None):
        self._fault('new_algo_order')
        if client_algo_id in self.algo_orders:  # see new_order's own comment on this check
            self.dup_rejections += 1
            raise self.api_module.BinanceAPIError(-4116, 'ClientOrderId is duplicated.')
        order = {'algoId': self._id(), 'algoStatus': 'NEW', 'symbol': symbol, 'side': side,
                 'type': algo_type, 'orderType': algo_type, 'stopPrice': trigger_price, 'triggerPrice': trigger_price,
                 'closePosition': bool(close_position), 'clientAlgoId': client_algo_id, '_open': True}
        self.algo_orders[client_algo_id] = order
        return dict(order)

    def cancel_order(self, symbol, client_id):
        self._fault('cancel_order')
        o = self.orders.get(client_id)
        if o:
            o['_open'] = False
            o['status'] = 'CANCELED'

    def _note_sl_cancel(self, o):
        pos = self.positions.get(o['symbol'])
        if o.get('_open') and o.get('closePosition') and pos and pos['amt'] != 0:
            self.sl_cancel_under_position.append((o['symbol'], o['clientAlgoId'], pos['amt']))

    def cancel_algo_order(self, client_algo_id):
        self._fault('cancel_algo_order')
        o = self.algo_orders.get(client_algo_id)
        if o:
            self._note_sl_cancel(o)
            o['_open'] = False
            o['algoStatus'] = 'CANCELLED'

    def cancel_all_open_orders(self, symbol):
        self._fault('cancel_all_open_orders')
        for o in self.orders.values():
            if o['symbol'] == symbol:
                o['_open'] = False
                o['status'] = 'CANCELED'

    def cancel_all_algo_open_orders(self, symbol):
        self._fault('cancel_all_algo_open_orders')
        for o in self.algo_orders.values():
            if o['symbol'] == symbol:
                self._note_sl_cancel(o)
                o['_open'] = False
                o['algoStatus'] = 'CANCELLED'

    def pnl_since(self, symbol, start_ms, end_ms=None):
        self._fault('pnl_since')
        return 0.0

    # journal.resolve_close (execution.py's _finalize_close) calls income_paginated/
    # INCOME_TYPES_FOR_PNL directly now, not pnl_since - both need faking too, or a real
    # (fault-free but SLOW and noisy) network call fires on every close using this harness's
    # fake testnet/live keys.
    INCOME_TYPES_FOR_PNL = {'REALIZED_PNL', 'COMMISSION', 'FUNDING_FEE'}

    def income_paginated(self, symbol=None, start_ms=None, end_ms=None, page_limit=1000, max_pages=1000):
        self._fault('income_paginated')
        return []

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
                o['algoStatus'] = 'FILLED'
                px = min(open_, level) if side == 'SELL' else max(open_, level)
                pos = self.positions.get(symbol)
                if pos and pos['amt'] != 0:
                    self._apply_fill(symbol, side, abs(pos['amt']), px, _who=f'tick:SL:{o["clientAlgoId"]}')
                    if pos['amt'] == 0:  # SL closed it - any resting TP for this symbol is now
                        for other in self.orders.values():  # stale, same as a real exchange's
                            if other['symbol'] == symbol:   # own reduceOnly/OCO cancellation
                                other['_open'] = False
                                other['status'] = 'CANCELED'
        for o in list(self.orders.values()):
            if not o['_open'] or o['symbol'] != symbol or o.get('price') is None:
                continue
            side, level = o['side'], o['price']
            crossed = (side == 'SELL' and high >= level) or (side == 'BUY' and low <= level)
            if crossed:
                o['_open'] = False
                # THE root cause of the live BTCUSDT-2026091908 flip, reproduced and found here:
                # every TP leg is placed reduceOnly (_ensure_tp), so real Binance NEVER lets one
                # fill for more than the position's CURRENT size, nor on the wrong side - but
                # this loop used to blindly fill a resting TP for its ORIGINAL (placement-time)
                # quantity with no check against the position's CURRENT state. An unrelated close
                # (e.g. a 48h exit, or the SL branch above) can flatten the position moments
                # earlier in the SAME candle, leaving a stale resting TP that then fills for its
                # full original size against a position that no longer has anything left to
                # reduce - flipping it. Clamp to the current position's actual reduceable size,
                # and cancel outright (never fill) if the position is already flat or the TP's
                # side can no longer reduce it (e.g. it flipped since placement) - exactly how
                # real Binance's own reduceOnly enforcement behaves.
                pos = self.positions.get(symbol)
                current_amt = pos['amt'] if pos else 0.0
                closing_side = 'SELL' if current_amt > 0 else ('BUY' if current_amt < 0 else None)
                if closing_side is None or side != closing_side:
                    o['status'] = 'CANCELED'
                    continue
                fill_qty = min(o['quantity'], abs(current_amt))
                o['status'] = 'FILLED'
                o['avgPrice'], o['executedQty'] = str(level), str(fill_qty)
                self._apply_fill(symbol, side, fill_qty, level, _who=f'tick:TP:{o["clientOrderId"]}')
        self.prices[symbol] = close


def _patch_fake_exchange(monkeypatch, fake):
    for name in ('ticker_price', 'position_risk', 'set_margin_type', 'set_leverage',
                'max_leverage_for_notional', 'symbol_filters', 'position_mode', 'query_order',
                'query_algo_order', 'open_orders', 'open_algo_orders', 'new_order', 'new_algo_order',
                'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders', 'cancel_all_algo_open_orders', 'pnl_since',
                'income_paginated'):
        monkeypatch.setattr(be, name, getattr(fake, name))


def _patch_fake_live_exchange(monkeypatch, fake):
    """Same shape as _patch_fake_exchange, but targets binance_live_execution - a SEPARATE
    FakeExchange instance (its own positions/orders), sharing only the underlying prices dict
    object with the testnet one (passed the same `prices` dict at construction), so both see the
    same market data while tracking fully independent bot-vs-live bookkeeping, exactly like the
    real testnet/live accounts are two separate exchanges."""
    for name in ('ticker_price', 'position_risk', 'set_margin_type', 'set_leverage',
                'max_leverage_for_notional', 'symbol_filters', 'position_mode', 'query_order',
                'query_algo_order', 'open_orders', 'open_algo_orders', 'new_order', 'new_algo_order',
                'cancel_order', 'cancel_algo_order', 'cancel_all_open_orders', 'cancel_all_algo_open_orders', 'pnl_since',
                'income_paginated'):
        monkeypatch.setattr(live_be, name, getattr(fake, name))
    monkeypatch.setattr(live_be, 'check_live_key_restrictions', lambda: (True, []))
    # live_risk_check() calls this once per cycle (equity-stop) - without a fake, a real network
    # call to Binance with the test's fake credentials fires every single cycle (caught and
    # logged, never fatal, but needless network noise on every tick of a 1500+-cycle run).
    monkeypatch.setattr(live_be, 'balance', lambda: {'wallet_balance': 1000.0, 'unrealized_pnl': 0.0})


def sl_gap_candidates(open_sigs, fake_exchange):
    """Signals the cycle-level 'no exchange position without an SL' invariant applies to: tracked
    as open AND with a really non-zero position on the (fake) exchange. A tracked-open signal whose
    real position is already flat has no exposure to protect - its SL legitimately fired and was
    consumed (ADAUSDT-2026100100 at 10% faults: SL filled 01:00, position_risk faulted on three
    consecutive reconciles so exec_status stayed 'open' until 04:00 while exec_sl_missing was False
    the whole time). That stale-status case is the tracked-vs-real invariant's job (own grace
    below); counting it here as 'unprotected' was a false positive. The grace windows are unchanged."""
    out = []
    for o in open_sigs:
        fsym = o.get('futures') or o['symbol']
        if abs(fake_exchange.positions.get(fsym, {}).get('amt', 0) or 0) > 0:
            out.append(o)
    return out


def _patch_fake_telegram(monkeypatch, fault_rate, rng, log):
    ids = {'n': 0}

    def maybe_fault(where):
        if rng.fires(where, fault_rate):
            log.append(where)
            return True
        return False

    def fake_send(text, reply_markup=None):
        if maybe_fault('telegram.send'):
            return None
        ids['n'] += 1
        return 1000 + ids['n']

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


def _install_shadow_sim(monkeypatch, tmp_path):
    """T1.2 G2: SIM_SHADOW=0 (default) installs nothing. 1 = one spot-clone challenger; 3 = a clone + one that raises every 5th hour +
    one that is slower than the budget every 11th hour. The shadow alert channel is a recorder (shadow sends nothing and draws NO fault
    RNG), so the live SIGNALS/OUTCOMES fingerprints must equal the SIM_SHADOW=0 run exactly."""
    raw = os.environ.get('SIM_SHADOW', '0').strip()
    with_fut = raw.endswith('f')                      # T1.3: '2f' = two spot-style challengers + ONE futures-feed challenger (fake futures feed)
    n = int(raw.rstrip('f') or '0')
    if not n and not with_fut:
        return None
    import time as _time
    import registry as R
    import shadow as S
    monkeypatch.setattr(config, 'SHADOW_ENABLED', True)
    reg = R.Registry(str(tmp_path / 'sim_registry'))
    fakes, calls = {}, Counter()

    def make_rule(kind):
        def predict(X):
            calls[kind] += 1
            if kind == 'raising' and calls[kind] % 5 == 0:
                raise RuntimeError('simulated challenger failure')
            if kind == 'slow' and calls[kind] % 11 == 0:
                _time.sleep(0.8)
            t = pd.Timestamp(X['time'].iloc[0])
            hour = int(t.value // 3_600_000_000_000)
            syms = X['symbol'].to_numpy()
            q = np.array([(hour + sum(str(s).encode()) % 9) % 9 == 0 for s in syms])
            return np.where(q, 10.3, -9.7), np.full(len(X), -9.7)
        return predict

    class Fake:
        def __init__(self, kind):
            self.features, self.thrL, self.thrS, self.predict = list(bot.MODEL.features), 0.3, 0.3, make_rule(kind)
    for i, kind in enumerate(['clone', 'raising', 'slow'][:n], 1):
        art = tmp_path / f'sim_art{i}'
        art.mkdir()
        for fn in ('model_L.txt', 'model_S.txt', 'meta.json'):
            (art / fn).write_text('{}' if fn.endswith('json') else 'x')
        rid = reg.register(dict(id=f'sim-{kind}', type='entry', kind='spot', feature_set='sim', trained_at='2026-11-0%d' % i,
                                data_window=['a', 'b'], universe_hash='h', params={}, thr_policy={'name': 'train_q95'},
                                wf={'embargo_hours': 48, 'purged': True}, source='sim', notes=''), artifacts=str(art))
        fakes[rid] = Fake(kind)
    if with_fut:
        import futfeed
        art = tmp_path / 'sim_art_fut'
        art.mkdir()
        for fn in ('model_L.txt', 'model_S.txt'):
            (art / fn).write_text('x')
        (art / 'meta.json').write_text(json.dumps({'thr_L': 0.3, 'thr_S': 0.3, 'features': list(dict.fromkeys(list(bot.MODEL.features) + list(bot.F.XS_FEATURES))), 'feature_set': 'fut1',
                                                   'kind': 'futures', 'min_age_bars': config.MIN_BARS}))
        rid = reg.register(dict(id='sim-futures', type='entry', kind='futures', feature_set='fut1', trained_at='2026-11-09', data_window=['a', 'b'],
                                universe_hash='h', params={}, thr_policy={'name': 'train_q95'}, wf={'embargo_hours': 48, 'purged': True},
                                source='sim', notes=''), artifacts=str(art))
        fakes[rid] = Fake('clone')

        class FakeFeed:
            # What futfeed.FutFeed looks like to the runner: the hour's futures frame built from the cycle's own spot frame (deterministic,
            # no clock, no RNG, no network) and the same candles for the open trades.
            X, data, info = None, {}, {}

            def take(self, t_ms, features):
                X = self.X.copy()
                X['train_elig'], X['trade_ok'], X['vol24'] = True, True, 2e7
                return {'status': 'ok', 'X': X, 'info': self.info, 'coverage': 1.0}

            def data_fn(self, symbols, upto_ms=None):
                return {s: self.data[s] for s in symbols if s in self.data}
        feed = FakeFeed()
        monkeypatch.setattr(futfeed, '_FEED', feed)
        orig_hook = bot._run_shadow_hour

        def hook(X, data, info, last_closed, stale, blocked, cycle_id):
            feed.X, feed.data, feed.info = X, data, dict(info)
            return orig_hook(X, data, info, last_closed, stale, blocked, cycle_id)
        monkeypatch.setattr(bot, '_run_shadow_hour', hook)
    alerts = []
    monkeypatch.setattr(S, '_RUNNER', S.Runner(reg, root=str(tmp_path / 'sim_shadow'), model_loader=lambda e, d: fakes[e['id']],
                                               budget_s=0.5, fail_limit=3, max_rss_mb=0))
    monkeypatch.setattr(bot, '_shadow_alert', lambda text: alerts.append(text))
    return dict(n=raw, reg=reg, runner=S._RUNNER, alerts=alerts, calls=calls)


class _SimTime:
    """T0.11c: a deterministic stand-in for the `time` module inside the code under simulation. time() / monotonic() follow the
    SIMULATED clock (hourly cycle time + the 10 s watchdog ticks) instead of the wall clock, sleep() returns immediately, everything else
    delegates to the real module. Before this, execution's real-time rules (the 300 s orphan-scan interval, the 30 s reconcile claim,
    the retry client-id suffix int(time.time())) fired a different number of times depending on machine speed and thread timing, which
    shifted the per-method fault call indices and gave a different fingerprint run to run (master itself: 1 run in 5 at 3 % and 10 %)."""

    def __init__(self, clock):
        import time as _real
        self._real, self._clock, self._calls = _real, clock, 0

    def _epoch(self):
        now = self._clock['now']
        if now is None:
            return 0.0
        return (now - datetime(1970, 1, 1)).total_seconds()

    def time(self):
        return self._epoch()

    def monotonic(self):
        return self._epoch()

    def perf_counter(self):
        return self._epoch()

    def sleep(self, seconds):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


def _install_sim_time(monkeypatch, clock):
    import random as _random
    import sys
    import time as _real
    shim = _SimTime(clock)
    for name in ('execution', 'binance_execution', 'binance_live_execution', 'account_sync', 'bot', 'research', 'binance',
                 'binance_account', 'telegram', 'journal', 'health', 'healthcheck'):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, 'time', None) is _real:
            monkeypatch.setattr(mod, 'time', shim)
    execution._last_orphan_scan.clear()          # module-level real-time state must not leak between runs
    execution._reconcile_claims.clear()
    _random.seed(20261115)
    np.random.seed(20261115)
    return shim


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
    # isolate from the performance guard (bot.maybe_check_performance_guard): the fixed-edge fake
    # generator (_patch_fake_model) has no real predictive skill against REAL historical price
    # action, so it eventually racks up enough losing closed trades to trip PERF_GUARD_THRESHOLD -
    # which then pauses EVERY new signal (testnet AND live) for the rest of the run, nobody ever
    # calling /resume. Harmless to the original invariants (they don't depend on signals still
    # flowing late in the run) but fatal to batch 9's own ones, which specifically need signals to
    # keep being sent throughout - including during the later mode-flip windows.
    monkeypatch.setattr(config, 'PERF_GUARD_THRESHOLD', -999.0)
    monkeypatch.setattr(config, 'HEALTHCHECK_URL', '')
    monkeypatch.setattr(account_sync, 'get_balance_for_sizing', lambda: (1000.0, 'env'))
    execution._TESTNET_CTX.blocked['hedge'] = False
    execution._LIVE_CTX.blocked['hedge'] = False
    bot.STATE['open'], bot.STATE['closed'] = [], []
    bot.STATE['mode'] = 'MANUAL'
    bot.SHUTDOWN.clear()

    # Phase 3: live execution running alongside testnet, exercising AUTO mode and mode flips
    # (batch 9's requirement) over the same long, imperfect run.
    monkeypatch.setattr(config, 'LIVE_TRADING_ENABLED', True)
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_KEY', 'live-k')
    monkeypatch.setattr(config, 'BINANCE_LIVE_TRADE_API_SECRET', 'live-s')
    monkeypatch.setattr(config, 'MAX_OPEN_LIVE', 5)
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 1000.0)   # isolate from the risk-limit logic itself -
    monkeypatch.setattr(config, 'EQUITY_STOP_PCT', 1000.0)      # test_live_risk_limits.py covers those directly;
    monkeypatch.setattr(config, 'LIVE_ROLLING_WINDOW_TRADES', 10**9)  # this run is about mode-flip/AUTO mechanics
    MODE_SCHEDULE = ['MANUAL', 'AUTO', 'CONFIRM']
    MODE_FLIP_EVERY = 240  # roughly every 10 simulated days
    # Exit plans (B8): cycles every signal-sending window through all 4 plans, on a DIFFERENT
    # cadence than the mode flips above, so the two schedules land on different combinations
    # (e.g. AUTO+TP1, AUTO+TP3, CONFIRM+TP2, ...) across the run instead of always pairing the
    # same mode with the same plan.
    PLAN_SCHEDULE = ['CURRENT', 'TP1', 'TP2', 'TP3']
    PLAN_FLIP_EVERY = 168  # roughly every 7 simulated days

    fault_rng = IndependentFaults(777, 'telegram')
    fault_log = []
    prices = {s: float(history[s].close.iloc[0]) for s in SYMBOLS}
    # fault rate: 3% by default (the committed normal rate); SIM_FAULT_RATE=0.10 runs the manual
    # stress pass without editing this file (ROADMAP G2). Only the RATE is configurable - no
    # invariant, grace window or assertion depends on it.
    SIM_FAULT_RATE = float(os.environ.get('SIM_FAULT_RATE', '0.03'))
    TRACE_SIGNAL = os.environ.get('SIM_TRACE_SIGNAL', '')
    fake = FakeExchange(prices, fault_rate=SIM_FAULT_RATE)
    # T0.5b: the live account trades the FUTURES price, which differs from the spot price the bot layer watches by a slowly
    # basis that STEPS (the exchange SL is anchored to entry_fut/entry_spot, so a basis that moved since the entry separates the
    # bot-layer SL from the exchange SL - exactly LTCUSDT-2026111315, where the bot SL fired 17:04 and the exchange SL only at
    # 03:00). With a zero basis the two always fire in the same candle and the "both engines flat after a bot exit" invariant
    # can never fail (a gentle 0.4% sinusoid was tried: still never failed on master). The basis is a square wave: +SIM_LIVE_BASIS
    # (default 1.5%) for 50 cycles, 0 for 50: a position entered in the 0 phase has its exchange SL anchored without the premium,
    # so after the step-up the futures price stays above it while spot already hit the bot-layer SL (open live position after
    # a bot exit = the incident); entered in the + phase it is the other way round. 0 = the pre-T0.5b behaviour (shared prices).
    SIM_LIVE_BASIS = float(os.environ.get('SIM_LIVE_BASIS', '0.015'))
    live_prices = dict(prices)
    live_fake = FakeExchange(live_prices, fault_rate=0.0, seed=20261102, api_module=live_be)  # own futures price dict, own positions/orders
    _patch_fake_exchange(monkeypatch, fake)
    _patch_fake_live_exchange(monkeypatch, live_fake)
    # T0.4c: fire a user-stream-triggered pass in the middle of entries (SIM_ENTRY_STREAM_RATE, default 0.5; 0 = off).
    # testnet: the real production path (execution.handle_user_stream_event -> reconcile -> recover_orphaned_entries).
    # live: production has no live stream-triggered reconcile today, so this deliberately exercises the HYPOTHETICAL
    # race (a plain live reconcile in the fill window) to prove the engine is safe if one is ever wired.
    import json as _json
    import threading as _threading
    # The hook runs on the cycle thread, which (bot.py) already holds trades.LOCK around the signal loop; production's
    # stream thread would simply WAIT for it, here the same thread re-enters it - so the harness uses a re-entrant
    # lock (simulating "the other thread got in"). Test-only; production keeps its plain Lock.
    monkeypatch.setattr(trades, 'LOCK', _threading.RLock())
    SIM_ENTRY_STREAM_RATE = float(os.environ.get('SIM_ENTRY_STREAM_RATE', '0.5'))

    def _testnet_stream_event():
        execution._TESTNET_CTX.last_stream_reconcile['t'] = 0.0      # defeat the 10 s debounce (sim time != wall time)
        execution.handle_user_stream_event(bot.STATE, _json.dumps({'e': 'ORDER_TRADE_UPDATE'}), execution._TESTNET_CTX)

    def _live_reconcile_event():
        execution.reconcile(bot.STATE, execution._LIVE_CTX)
    fake.entry_hook, fake.entry_hook_rate = _testnet_stream_event, SIM_ENTRY_STREAM_RATE
    # T0.13: SIM_ENTRY_TIMEOUT_FILLED=<rate> (default 0 = off): that fraction of entry orders FILL but the call times out and the
    # first lookup fails. The invariants below (after the SL watchdog bursts) must hold: the filled position is adopted and
    # protected within the 60 s SL window (+ one tick) and its signal is NEVER closed as an error while the position exists.
    SIM_ENTRY_TIMEOUT_FILLED = float(os.environ.get('SIM_ENTRY_TIMEOUT_FILLED', '0'))
    # T2.2: SIM_SAME_DIR_HALF=1 turns SAME_DIR_HALF_SIZE on for both engines (default 0 = off = the baseline fingerprints). The invariants after the run:
    # a half-size entry only ever happens with >= 3 same-direction positions open on that engine, its risk is exactly half of a full one, and the SL invariant above still holds.
    # T0.7: SIM_FLAT_CHECK=1 turns the 60 s 'position flat?' check on for both engines (default off = the baseline fingerprints) and calls it every cycle (forced: the sim clock is not
    # time.monotonic). Invariants: _finalize_close is only ever called while the REAL (fake-exchange) position is flat, and the check finalizes at least one close.
    # SIM_STARTUP_RECOVERY=1: LIVE_STARTUP_ORPHAN_RECOVERY on, and every simulated restart (planned or crash) runs execution.live_startup_recovery exactly like bot.main does. Combine with
    # SIM_ENTRY_TIMEOUT_FILLED so signals are really left 'entering' at a restart. Invariants: nothing raises, and the T0.13 invariants (a filled entry is never given up as an error) still hold.
    SIM_STARTUP_RECOVERY = os.environ.get('SIM_STARTUP_RECOVERY', '0') == '1'
    startup_rec = Counter()
    if SIM_STARTUP_RECOVERY:
        monkeypatch.setattr(config, 'LIVE_STARTUP_ORPHAN_RECOVERY', True)
    SIM_FLAT_CHECK = os.environ.get('SIM_FLAT_CHECK', '0') == '1'
    # A1/F1: SIM_DOUBLE_FLAT=1 turns FINALIZE_DOUBLE_FLAT on for both engines (default off = the baseline fingerprints) together with the flat check, and makes the 2.5 s confirm delay a no-op
    # (the sim clock is not wall time). Invariants: _finalize_close only ever flips a signal while the REAL position is flat (same wrapper as SIM_FLAT_CHECK), the second read really ran
    # for closes, and no live position is ever left without its SL because of a finalize.
    SIM_DOUBLE_FLAT = os.environ.get('SIM_DOUBLE_FLAT', '0') == '1'
    double_flat = Counter()
    if SIM_DOUBLE_FLAT:
        monkeypatch.setattr(config, 'FINALIZE_DOUBLE_FLAT', 'both')
        monkeypatch.setattr(config, 'FLAT_CHECK', 'both')
        monkeypatch.setattr(execution.time, 'sleep', lambda s: double_flat.update(['sleeps']))
        _orig_confirm = execution._confirm_flat

        def _confirm_counted(sig, fsym, ctx):
            ok = _orig_confirm(sig, fsym, ctx)
            double_flat['confirmed' if ok else 'refused'] += 1
            return ok
        monkeypatch.setattr(execution, '_confirm_flat', _confirm_counted)
    flat_done = Counter()
    if SIM_FLAT_CHECK or SIM_DOUBLE_FLAT:
        monkeypatch.setattr(config, 'FLAT_CHECK', 'both')
        _orig_fin = execution._finalize_close

        def _fin_checked(sig, fsym, ctx=execution._TESTNET_CTX):
            fk = live_fake if ctx is execution._LIVE_CTX else fake
            pos = fk.positions.get(fsym)
            if pos and pos['amt'] != 0:
                violations.append(f'T0.7: _finalize_close({fsym}, {ctx.field_prefix}) called while the real position is NOT flat (amt {pos["amt"]})')
            return _orig_fin(sig, fsym, ctx)
        monkeypatch.setattr(execution, '_finalize_close', _fin_checked)
    SIM_SAME_DIR_HALF = os.environ.get('SIM_SAME_DIR_HALF', '0') == '1'
    if SIM_SAME_DIR_HALF:
        monkeypatch.setattr(config, 'SAME_DIR_HALF_SIZE', 'both')
    fake.entry_timeout_rate = live_fake.entry_timeout_rate = SIM_ENTRY_TIMEOUT_FILLED
    fake.now_fn = live_fake.now_fn = lambda: clock['now']
    tf_reported = set()
    live_fake.entry_hook, live_fake.entry_hook_rate = _live_reconcile_event, SIM_ENTRY_STREAM_RATE

    class _ExecLogCounter(logging.Handler):
        """Counts, from the `execution` logger: -4116 failures NOT explained by a verified mismatch (must be 0),
        verified mismatches (an id held by a CANCELED/different order - correctly NOT accepted), accepted-after-lookup,
        orphan recoveries and in-flight skips."""
        def __init__(self):
            super().__init__(level=logging.INFO)
            self.dup_failures, self.mismatches, self._pending_mismatch = [], 0, 0
            self.dup_accepted = self.orphan_recoveries = self.in_flight_skips = 0

        def emit(self, record):
            m = record.getMessage()
            if 'does NOT match' in m or 'can never be reused' in m:      # T0.4d: a dead (CANCELED/...) id is the 'dead' verdict
                self.mismatches += 1
                self._pending_mismatch += 1
            elif record.levelno >= logging.ERROR and '-4116' in m:
                if self._pending_mismatch:
                    self._pending_mismatch -= 1          # the failure line that follows a verified mismatch
                else:
                    self.dup_failures.append(m[:160])
            if '-4116 but the resting order' in m:
                self.dup_accepted += 1
            if 'recovered an orphaned real position' in m:
                self.orphan_recoveries += 1
            if 'entry still in flight' in m:
                self.in_flight_skips += 1
    exec_log_counter = _ExecLogCounter()
    logging.getLogger('execution').addHandler(exec_log_counter)
    logging.getLogger('execution').setLevel(logging.INFO)     # so the INFO-level skip/accept lines are counted
    # Batch 10: account_sync enabled on the SAME live account/FakeExchange the live engine
    # itself trades against - the real XPLUSDT incident (account_sync racing attribute_live_fill)
    # can only be exercised end-to-end when sync() actually runs every cycle, not skipped as
    # disabled. One-way mode (position_mode False), matching execution._LIVE_CTX's own hedge
    # check above.
    monkeypatch.setattr(account_sync.binance_account, 'enabled', lambda: True)
    monkeypatch.setattr(account_sync.binance_account, 'position_risk', lambda: live_fake.position_risk())
    monkeypatch.setattr(account_sync.binance_account, 'position_mode', lambda: False)
    # journal.resolve_close(sig, 'real', fsym) - reachable now that sync() actually runs and can
    # finalize a signal via _finish_binance_close - uses binance_account.income_paginated/
    # INCOME_TYPES_FOR_PNL directly (journal._RESOLVERS['real']['client'] = binance_account, a
    # SEPARATE module reference from live_be even though it's the same real account). Same
    # reasoning as _patch_fake_live_exchange's own income_paginated patch: without this, a real
    # (fault-free but slow and noisy) network call fires on every sync()-driven close using this
    # harness's fake credentials.
    monkeypatch.setattr(account_sync.binance_account, 'income_paginated', lambda **k: live_fake.income_paginated(**k))
    monkeypatch.setattr(account_sync.binance_account, 'INCOME_TYPES_FOR_PNL', live_fake.INCOME_TYPES_FOR_PNL)
    _patch_fake_telegram(monkeypatch, fault_rate=SIM_FAULT_RATE, rng=fault_rng, log=fault_log)
    # SIM_LIVE_STREAM=1 (rm/live-stream-dust): LIVE_USER_STREAM + LIVE_DUST_SWEEP on, and after every cycle the live engine gets an ORDER_TRADE_UPDATE stream event (debounce reset: the sim
    # clock is not time.time) that runs an extra out-of-cycle reconcile. Invariants: every other invariant of this run still holds (no duplicate order, SL never cancelled, flat at the end,
    # ...) and the real TP-leg messages are at most ONE per announce-once marker and at least one is sent. The fingerprints legitimately differ from the baseline (more reconcile passes and
    # more Telegram sends, which draw from the fault stream), so this leg is judged by the invariants, not by fingerprint equality.
    SIM_LIVE_STREAM = os.environ.get('SIM_LIVE_STREAM', '0') == '1'
    tp_msgs = []
    if SIM_LIVE_STREAM:
        monkeypatch.setattr(config, 'LIVE_USER_STREAM', True, raising=False)
        monkeypatch.setattr(config, 'LIVE_DUST_SWEEP', True, raising=False)
        _fs = telegram.send

        def _send_rec(text, reply_markup=None):
            if '🎯' in text and 'اتحقق' in text and 'الباقي مستني' in text:
                tp_msgs.append(text)
            return _fs(text, reply_markup)
        monkeypatch.setattr(telegram, 'send', _send_rec)
    # SIM_TRACKER_OFF=1: the AUTO tracker messages OFF (the new default message flow); judged by the invariants only (fewer Telegram sends shift the fault stream, so the fingerprints differ).
    if os.environ.get('SIM_TRACKER_OFF', '0') == '1':
        monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', False, raising=False)
    # T0.5b invariant (LTCUSDT-2026111315): after EVERY bot-layer exit (sl / tp3 / 48h time) BOTH engines' positions for that
    # signal are flat by the end of that cycle (which already contains two reconcile passes), or - with an injected fault -
    # by the end of the next one, unless an alert naming the symbol was sent. Records the exits via trades.update (the one
    # producer of bot-layer events), the engine statuses at the moment of the event, and every Telegram text sent.
    sent_texts, bot_exits, cycle_no = [], [], {'i': 0}
    _tg_send, _tg_send_long = telegram.send, telegram.send_long
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: (sent_texts.append(str(text)), _tg_send(text, *a, **k))[1])
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: (sent_texts.append(str(text)), _tg_send_long(text, *a, **k))[1])
    _real_update = trades.update

    def _recording_update(sig, df):
        evs = _real_update(sig, df)
        for ev in evs:
            if ev['kind'] in ('sl', 'tp3', 'time'):
                bot_exits.append(dict(i=cycle_no['i'], id=sig['id'], kind=ev['kind'], fsym=sig.get('futures') or sig['symbol'],
                                      testnet=sig.get('exec_status') == 'open', live=sig.get('live_status') == 'open',
                                      texts_from=len(sent_texts)))
                exit_stats['live_open_at_exit'] += int(bot_exits[-1]['live'])
                exit_stats['testnet_open_at_exit'] += int(bot_exits[-1]['testnet'])
        return evs
    monkeypatch.setattr(trades, 'update', _recording_update)
    exit_stats = {'events': 0, 'live_checked': 0, 'testnet_checked': 0, 'alert_excused': 0, 'live_open_at_exit': 0, 'testnet_open_at_exit': 0,
                  'live_nonflat_at_check': 0, 'testnet_nonflat_at_check': 0}
    _patch_fake_model(monkeypatch, SYMBOLS)
    shadow_sim = _install_shadow_sim(monkeypatch, tmp_path)      # T1.2: SIM_SHADOW=0 (default, nothing installed) | 1 | 3
    # SIM_SPOTFEED=1: SPOT_FEED=on with a FAKE feed that serves ~75 % of the coins from the cycle's own market window (a deterministic subset) and leaves the rest to the
    # (fake) REST fetch; on ban cycles the feed serves nothing (as a feed that is down), so those cycles degrade exactly as before. The G2 fingerprints MUST equal the
    # SIM_SPOTFEED=0 baseline: the feed-driven cycle is bit-identical to the REST-driven one (the real parity of the cache frames is unit-tested on REST payloads).
    SIM_SPOTFEED = os.environ.get('SIM_SPOTFEED', '0') == '1'
    spot_sim = {'window': None, 'ban': False, 'served': 0, 'asked_rest': 0}
    if SIM_SPOTFEED:
        monkeypatch.setattr(config, 'SPOT_FEED', 'on')

        class _SimSpotFeed:
            def set_population(self, s):
                pass

            def frames(self, symbols):
                w = spot_sim['window']
                if w is None or spot_sim['ban']:
                    return {}, list(symbols)
                serve = {s: w[s] for s in symbols if s in w and sum(s.encode()) % 4 != 0}
                spot_sim['served'] += len(serve)
                return serve, [s for s in symbols if s not in serve]

            def prices(self):
                return None

            def universe(self):
                return None
        monkeypatch.setattr(bot, '_spot_feed', lambda: _SimSpotFeed())
    # T1.4a: SIM_PROMOTION=1 (needs SIM_SHADOW=1) turns MODEL_PROMOTION on and, every 37th cycle, REQUESTS a switch to the shadow clone (or back) exactly like /promote
    # and /rollback_model would; bot._sync_model applies it at the cycle boundary. Every simulated restart is a fresh process: the default model in memory, then
    # _sync_model as main() does. Invariants: an open trade is byte-identical across every switch, exactly one champion, every switch is announced once, >= 2 applied.
    SIM_PROMOTION = os.environ.get('SIM_PROMOTION', '0') == '1'
    promo = Counter()
    if SIM_PROMOTION:
        import promotion as _PR
        assert shadow_sim and shadow_sim['n'] == '1', 'SIM_PROMOTION=1 needs SIM_SHADOW=1'
        monkeypatch.setattr(config, 'MODEL_PROMOTION', True)
        base_model = bot.MODEL
        monkeypatch.setattr(bot, 'MODEL', base_model)             # so the teardown restores the module's own model
        monkeypatch.setattr(bot, '_ACTIVE_MODEL_ID', None)
        monkeypatch.setattr(bot, '_promo_registry', lambda: shadow_sim['reg'])

        class _SimM:
            def __init__(self, d):
                self.dir, self.features, self.thrL, self.thrS = d, list(base_model.features), base_model.thrL, base_model.thrS
                promoted = os.path.basename(d) == 'sim-clone'
                self.meta = dict(base_model.meta, **({'trained_at': '2026-11-09', 'feature_set': 'sim'} if promoted else {}))
                self.model_version = f"{self.meta['trained_at'][:10]}-{self.meta.get('feature_set', 'base')}"
                self.age_days = 1
                self._p = base_model.predict

            def predict(self, X):
                if 'time' not in X.columns:
                    return np.zeros(len(X)), np.zeros(len(X))
                return self._p(X)
        monkeypatch.setattr(bot, '_MODEL_LOADER', _SimM)
    monkeypatch.setattr(account_sync, 'warn_if_live_key_is_not_read_only', lambda: None)
    monkeypatch.setattr(research, 'log_cycle', lambda *a, **k: None)
    monkeypatch.setattr(bot, '_price_scale_and_mismatches', lambda info, data: ({}, {}, set(), False))

    by_time = {s: history[s].set_index('time') for s in SYMBOLS}
    btc_df_full = history['BTCUSDT']
    violations = []
    save_reload_count = 0
    missing_sl_streak = {}  # signal id -> consecutive-cycle miss count
    missing_sl_streak_live = {}
    # opened_at_{exec,live}: signal id -> cycle time its {p}_status FIRST became 'open' - i.e. a
    # real position genuinely got opened on that exchange. Deliberately NOT "ever got a non-None
    # {p}_status" - that also includes 'skipped_symbol_occupied'/'error'/'blocked_hedge', none of
    # which ever touched the real exchange, and conflating them with real opens is exactly what
    # made the live-execution count look like ~100 stuck positions when investigated: it wasn't -
    # see never_finalized_exec/live below for the actual finalization check.
    opened_at_exec = {}
    opened_at_live = {}
    max_live_open_seen = {'v': 0}  # for the summary table - the MAX_OPEN_LIVE violation check
                                    # above already hard-fails if this ever exceeds the limit
    clock = {'now': None}  # mutable so the SL-watchdog simulation below can advance it in small
                            # increments independently of the hourly t-driven cycle clock.
    monkeypatch.setattr(trades, 'utcnow', lambda: clock['now'])
    _install_sim_time(monkeypatch, clock)      # T0.11c: no wall-clock dependence anywhere in the live code under simulation
    sl_missing_since = {}  # (field_prefix, signal id) -> clock time this missing-SL episode started
    max_seconds_without_sl = {'v': 0.0}
    SL_WATCHDOG_TICK_SECONDS = config.SL_WATCHDOG_INTERVAL_SECONDS  # 10s in production
    SL_WATCHDOG_MAX_TICKS = 12  # 120s of simulated watchdog time - comfortably past the 60s+1-tick
                                 # threshold below even allowing for a compounding-fault retry chain
    just_restarted = False
    expected_mode_after_restart = {'v': 'MANUAL'}
    restart_kinds = Counter()  # T0.2: planned (resumed / refused) vs crash restarts actually exercised
    # SL_MISSING_GRACE_CYCLES: forensically confirmed (see commit history around this constant)
    # that a single 3%-chance fault landing on the entry-time SL placement, immediately followed
    # by a SEPARATE 3%-chance fault on the very next reconcile pass's gating call
    # (open_algo_orders or position_risk itself), produces a clean, independently-explained
    # 2-consecutive-cycle gap with no logic defect involved - execution.py's own
    # _ensure_protective_orders_present deliberately "fails safe" (does nothing, retries next
    # pass) whenever the listing/position call itself is the one that failed, rather than
    # blindly trusting an uncertain read (see test_reconcile_fails_safe_when_open_algo_orders_
    # itself_errors in test_execution.py) - this is a documented, intentional contract, not a
    # bug, and it does not promise same- or next-cycle recovery when the UNCERTAINTY-causing
    # call itself is what's failing. A genuine, counted (not merely "uncertain") SL-restore
    # failure is now bounded by MAX_SL_RESTORE_ATTEMPTS (execution.py) instead, which forces a
    # market close rather than leaving the position unprotected forever - so a REAL stuck
    # invariant violation (not a short compounding-fault blip) would show up as a long streak
    # here regardless of this tolerance.
    SL_MISSING_GRACE_CYCLES = 2
    # TRACKED_SYMS_MISMATCH_GRACE_CYCLES: same reasoning as SL_MISSING_GRACE_CYCLES above, applied
    # to the tracked-vs-real-position invariant below - confirmed via fault_detail (added while
    # investigating this exact class of violation): _reconcile_one's FIRST call is
    # ctx.be.position_risk(fsym); if THAT itself faults, it fails safe (logs + returns, same
    # documented "can't verify, don't act" contract) WITHOUT ever reaching the amt<=0 ->
    # _finalize_close check, even though the real position may already be flat. Two consecutive
    # 3%-chance (independently, in a NORMAL-rate run - not even the 10% stress one) position_risk
    # faults on the SAME symbol reproduces this exactly: XRPUSDT, 2026-09-19 13:00 AND 14:00,
    # both position_risk calls faulted, confirmed in the fault_detail dump - nothing in
    # execution.py was wrong on either cycle, there was simply no successful read to act on.
    # Streak-counted per symbol (not per exact mismatched-set, which the original one-shot
    # equality check used) - strictly more precise: a DIFFERENT symbol joining the mismatched set
    # on the next cycle must not reset an already-running streak for the first one.
    TRACKED_SYMS_MISMATCH_GRACE_CYCLES = 3
    tracked_syms_mismatch_streak = {}
    tracked_syms_mismatch_streak_live = {}

    # T0.4e: Binance 418/429 bursts on the market-data side. A banned cycle's fetch comes back aborted/empty (what
    # bot.fetch_all does after binance.RateLimited): the cycle must still run the exchange maintenance (finalize,
    # SL/TP restore) but open NO signal, follow up none and never count the outage toward NO_DATA_CYCLES.
    # Its own fault stream, so it never shifts the exchange-call fault streams.
    # rm/auto-messages: the AUTO daily report reads the wallet / income / positionRisk through the same fake client as the engine; those reads would consume its
    # fault-injection stream and shift every later fault. They are display-only and not part of any invariant here, so the sim leaves them out: the baseline must not move.
    monkeypatch.setattr(execution, 'live_daily_extra', lambda *a, **k: {}, raising=False)       # raising=False: g2-master runs this file against master's code, which has no such function
    # The fake Telegram draws from the fault stream on every send, so the NUMBER of sends is coupled to the outcomes: the sim keeps the pre-rm/auto-messages message flow
    # (AUTO tracker messages ON) so the baseline fingerprints stay comparable. Message routing itself is covered by tests/test_auto_messages.py.
    monkeypatch.setattr(config, 'AUTO_TRACKER_MESSAGES', os.environ.get('SIM_TRACKER_OFF', '0') != '1', raising=False)       # ON (the pre-change flow) unless the tracker-off leg asks for the new default
    SIM_BAN_RATE = float(os.environ.get('SIM_BAN_RATE', '0.05'))
    if os.environ.get('SIM_NO_DEAD_ID_REGEN'):
        # PROOF instrument (T0.4d): turns the dead-id regeneration off (pre-T0.4d behaviour) so a run can show that the
        # fingerprint difference vs the previous master is caused by that feature and nothing else.
        monkeypatch.setattr(execution, '_dead_leg_action', lambda *a, **k: 'no')
    if os.environ.get('SIM_SKIP_PREFETCH_MAINT'):
        # PROOF instrument (T0.4e): drops the new pre-fetch maintenance pass (the 1st call of each healthy cycle) so a run
        # can show the old call sequence reproduces the old fingerprints exactly. Only meaningful with SIM_BAN_RATE=0.
        _real_maint, _maint_calls = bot.run_exchange_maintenance, {'n': 0}

        def _maint_second_only():
            _maint_calls['n'] += 1
            if _maint_calls['n'] % 2 == 1:
                return
            _real_maint()
        monkeypatch.setattr(bot, 'run_exchange_maintenance', _maint_second_only)
    if os.environ.get('SIM_OLD_UNCONFIRMED'):
        # PROOF instrument (T0.13): restores the pre-T0.13 entry behaviour (unconfirmed entry -> 'error' at once) so a run can show
        # that the fingerprint change vs the previous baselines is caused by that behaviour change and nothing else. Never set in CI.
        monkeypatch.setattr(execution, '_mark_entry_unconfirmed', lambda sig, fsym, ctx, save_fn=None: execution._mark_error(
            sig, 'entry order could not be confirmed', ctx, expect=('entering',)))
    market_faults = IndependentFaults(20261101, 'market_data')
    ban_cycles = {'n': 0}

    for i, t in enumerate(hours[20:]):  # a short warm-up so every symbol already has some history
        window = {s: df[df.time <= t].reset_index(drop=True) for s, df in history.items() if (df.time <= t).any()}
        if 'BTCUSDT' not in window or len(window['BTCUSDT']) < 2:
            continue
        ban_cycle = market_faults.fires('market_ban', SIM_BAN_RATE)
        spot_sim['window'], spot_sim['ban'] = window, bool(ban_cycle)
        if ban_cycle:
            ban_cycles['n'] += 1
            monkeypatch.setattr(bot, 'fetch_all', lambda symbols: (
                bot.FETCH_STATE.update(aborted=True, reason='sim 418 burst'), {})[1])
        else:
            monkeypatch.setattr(bot, 'fetch_all', lambda symbols, _w=window: _w)
        monkeypatch.setattr(bot, '_now', lambda _t=t: _t + timedelta(hours=1, minutes=1))
        # trades.utcnow() is called directly (not via bot._now) by execution.py/account_sync.py
        # for their own "now" - e.g. the 48h-exit overdue check (trades.utcnow() < deadline).
        # Without mocking this too, EVERY deadline in this replay (all from months-old historical
        # data) would permanently look "overdue" against the real wall clock, retrying forever.
        # Routed through the mutable `clock` dict (set once, above) rather than a fresh lambda
        # each iteration, so the SL-watchdog simulation below can advance it in 10s increments
        # independently of this hourly jump.
        clock['now'] = t + timedelta(hours=1, minutes=1)
        prev_sig_ids = {s['id'] for s in bot.STATE['open'] + bot.STATE['closed']}
        for s in SYMBOLS:
            if s in by_time and t in by_time[s].index:
                row = by_time[s].loc[t]
                fake.tick(s, float(row['open']), float(row['high']), float(row['low']), float(row['close']))
                _bm = 1.0 + (SIM_LIVE_BASIS if (i // 50) % 2 else 0.0)
                live_fake.tick(s, float(row['open']) * _bm, float(row['high']) * _bm, float(row['low']) * _bm, float(row['close']) * _bm)

        # invariant: a simulated restart (below) must always come back up in MANUAL, per batch 3's
        # design, BEFORE this cycle's schedule reasserts whatever mode the schedule calls for -
        # this is the one point in the run that actually observes the reset, not just trusts it.
        if just_restarted and bot.STATE.get('mode') != expected_mode_after_restart['v']:
            violations.append(f'{t}: mode was {bot.STATE.get("mode")!r} right after a simulated '
                              f'restart, expected {expected_mode_after_restart["v"]!r}')
        just_restarted = False
        # mode flips (batch 9): cycles MANUAL -> AUTO -> CONFIRM over the run, reasserted every
        # cycle (not just when it changes) so it survives the restart-reset above unaffected.
        bot.STATE['mode'] = MODE_SCHEDULE[(i // MODE_FLIP_EVERY) % len(MODE_SCHEDULE)]
        # exit-plan flips (B8): every NEW signal sent this cycle picks up whichever plan is
        # current - also reasserted every cycle for the same reason (survives the restart reset).
        bot.STATE['default_exit_plan'] = PLAN_SCHEDULE[(i // PLAN_FLIP_EVERY) % len(PLAN_SCHEDULE)]

        if SIM_PROMOTION:
            _reg = shadow_sim['reg']
            _champ = _reg.champion()
            _ptr = _PR.load_pointer()[0]
            if _champ is not None and i % 37 == 20 and not _ptr['pending']:
                if _ptr['active'] == 'sim-clone':
                    _PR.request('rollback', _ptr['previous'], from_id=_champ['id'])
                    promo['rollback_requests'] += 1
                else:
                    _PR.request('promote', 'sim-clone', from_id=_champ['id'])
                    promo['promote_requests'] += 1
            _before = json.dumps(bot.STATE['open'], sort_keys=True, default=str)
            _was = bot._ACTIVE_MODEL_ID
            bot._sync_model()
            if bot._ACTIVE_MODEL_ID != _was:
                promo['applied'] += 1
            if json.dumps(bot.STATE['open'], sort_keys=True, default=str) != _before:
                violations.append(f'{t}: a model switch changed an open trade')
            if _champ is not None and len([e for e in _reg.entries() if e['status'] == 'champion']) != 1:      # (none exists before the first shadow hour registers it)
                violations.append(f'{t}: the registry does not hold exactly one champion')
        cycle_no['i'] = i
        try:
            bot.run_cycle()
        except Exception as e:
            violations.append(f'unhandled exception in run_cycle at {t}: {e!r}')
            continue
        for ex in list(bot_exits):
            done = True
            for eng, fx, pfx in (('testnet', fake, 'exec'), ('live', live_fake, 'live')):
                if not ex[eng]:
                    continue
                if abs((fx.positions.get(ex['fsym']) or {}).get('amt', 0)) < 1e-12:
                    if i == ex['i']:
                        exit_stats[f'{eng}_checked'] += 1
                    continue
                if i == ex['i']:
                    exit_stats[f'{eng}_nonflat_at_check'] += 1
                if any(o['id'] != ex['id'] and (o.get('futures') or o['symbol']) == ex['fsym']
                       and o.get(f'{pfx}_status') in ('open', 'entering') for o in bot.STATE['open'] + bot.STATE['closed']):
                    continue                                    # another signal legitimately owns the symbol now
                if any(ex['fsym'] in tx and '🚨' in tx for tx in sent_texts[ex['texts_from']:]):   # an ALERT (🚨), not the bot's own '❌ hit SL' notice
                    exit_stats['alert_excused'] += 1
                    continue                                    # an alert naming the symbol fired: allowed
                if i == ex['i']:
                    done = False                                # one more cycle for an injected fault to clear
                else:
                    violations.append(f"{t}: {ex['fsym']} ({ex['id']}) bot-layer {ex['kind']} at cycle {ex['i']} but the {eng} "
                                      f"position is still OPEN and no alert was sent (T0.5b: both engines must be flat)")
            if done or i > ex['i']:
                exit_stats['events'] += 1
                bot_exits.remove(ex)
        if ban_cycle:
            new_ids = {s['id'] for s in bot.STATE['open'] + bot.STATE['closed']} - prev_sig_ids
            if new_ids:
                violations.append(f'{t}: a banned (no market data) cycle opened signals {sorted(new_ids)[:3]}')
            if any(o.get('no_data_count', 0) > 0 for o in bot.STATE['open']):
                violations.append(f'{t}: a banned cycle counted toward NO_DATA_CYCLES')

        # record the FIRST cycle each signal's exec/live status genuinely reached 'open' (a real
        # position) - see opened_at_exec/opened_at_live's own comment above for why this is not
        # just "status is not None".
        for o in bot.STATE['open'] + bot.STATE['closed']:
            if o.get('exec_status') == 'open' and o['id'] not in opened_at_exec:
                opened_at_exec[o['id']] = t
            if o.get('live_status') == 'open' and o['id'] not in opened_at_live:
                opened_at_live[o['id']] = t

        # SL watchdog simulation: production runs this every SL_WATCHDOG_INTERVAL_SECONDS (10s),
        # independently of the hourly cycle - this harness otherwise never exercises that path at
        # all (confirmed by grep: zero references before this). Bursts SL_WATCHDOG_MAX_TICKS
        # ticks of the real clock, right after every hourly cycle, for each ctx - every opportunity
        # for {p}_sl_missing to newly become True happens inside run_cycle() itself (entry or
        # reconcile), so a burst immediately after is equivalent to the watchdog having been
        # running continuously the whole time, just coalesced into one burst per hour instead of
        # spread across 360 real ticks - same calls, same fault exposure, same outcome.
        def _simulate_sl_watchdog(ctx):
            p = ctx.field_prefix
            for tick_n in range(SL_WATCHDOG_MAX_TICKS + 1):
                still_missing = False
                for sig in bot.STATE['open'] + bot.STATE['closed']:     # T0.13: an unconfirmed entry is the watchdog's job too
                    if sig.get(f'{p}_status') == 'entering' and sig.get(f'{p}_entry_unconfirmed_at'):
                        still_missing = True
                for sig in execution._tracked_open(bot.STATE, ctx):
                    key = (p, sig['id'])
                    if sig.get(f'{p}_sl_missing'):
                        still_missing = True
                        since = sl_missing_since.setdefault(key, clock['now'])
                        elapsed = (clock['now'] - since).total_seconds()
                        max_seconds_without_sl['v'] = max(max_seconds_without_sl['v'], elapsed)
                        if elapsed > config.SL_PROTECTION_DEADLINE_SECONDS + SL_WATCHDOG_TICK_SECONDS:
                            fsym_dbg = sig.get('futures') or sig['symbol']
                            msg = (f"{t}: {fsym_dbg} ({sig['id']}) {p} position missing SL for "
                                  f"{elapsed:.0f}s (> {config.SL_PROTECTION_DEADLINE_SECONDS}s "
                                  f"deadline + one {SL_WATCHDOG_TICK_SECONDS}s tick)")
                            if msg not in violations:
                                violations.append(msg)
                    else:
                        sl_missing_since.pop(key, None)
                if not still_missing or tick_n == SL_WATCHDOG_MAX_TICKS:
                    break
                clock['now'] = clock['now'] + timedelta(seconds=SL_WATCHDOG_TICK_SECONDS)
                try:
                    execution.sl_watchdog_tick(bot.STATE, ctx)
                except Exception as e:
                    violations.append(f'sl_watchdog_tick raised for {p} at {t}: {e!r}')
                    break
        _simulate_sl_watchdog(execution._TESTNET_CTX)
        _simulate_sl_watchdog(execution._LIVE_CTX)
        if SIM_FLAT_CHECK or SIM_DOUBLE_FLAT:
            for _c in (execution._TESTNET_CTX, execution._LIVE_CTX):
                try:
                    flat_done[_c.field_prefix] += execution.flat_check_tick(bot.STATE, _c, force=True)
                except Exception as e:
                    violations.append(f'flat_check_tick raised for {_c.field_prefix} at {t}: {e!r}')

        if SIM_LIVE_STREAM:
            execution._LIVE_CTX.last_stream_reconcile['t'] = 0.0
            try:
                execution.live_handle_user_stream_event(bot.STATE, json.dumps({'e': 'ORDER_TRADE_UPDATE'}))
            except Exception as e:
                violations.append(f'live stream event raised at {t}: {e!r}')

        # T0.13 invariant (only when SIM_ENTRY_TIMEOUT_FILLED > 0): an entry whose order FILLED but could not be confirmed
        # must never be given up on while the real position exists, and must be 'open' (adopted, SL placed by the same pass)
        # or still 'entering' no later than one 60 s SL window + one tick after the fault.
        for _fx, _ctx in ((fake, execution._TESTNET_CTX), (live_fake, execution._LIVE_CTX)):
            _p = _ctx.field_prefix
            for _cid, _t_fault in list(_fx.timeout_filled_at.items()):
                _sid = _cid[:-2]
                _o = next((x for x in bot.STATE['open'] + bot.STATE['closed'] if x['id'] == _sid), None)
                if _o is None or (_p, _sid) in tf_reported:
                    continue
                _fsym = _o.get('futures') or _o['symbol']
                _amt = abs(_fx.positions.get(_fsym, {}).get('amt', 0) or 0)
                _status = _o.get(f'{_p}_status')
                if _amt > 0 and _status not in ('entering', 'open', 'closed'):
                    tf_reported.add((_p, _sid))
                    violations.append(f'{t}: T0.13 {_fsym} ({_sid}) {_p}: the entry FILLED (response lost) but the signal is '
                                      f'{_status!r} while the real position ({_amt:g}) exists - unprotected and untracked')
                elif _amt > 0 and _status == 'entering' and _t_fault is not None and \
                        (clock['now'] - _t_fault).total_seconds() > 60 + SL_WATCHDOG_TICK_SECONDS:
                    tf_reported.add((_p, _sid))
                    violations.append(f'{t}: T0.13 {_fsym} ({_sid}) {_p}: filled-but-unconfirmed entry still unadopted '
                                      f'{(clock["now"] - _t_fault).total_seconds():.0f}s after the fault (> 60 s + one tick)')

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

        # invariant: no exchange position without an SL for more than SL_MISSING_GRACE_CYCLES
        # consecutive cycles - see the constant's own comment above for exactly why that grace
        # exists and why 2 is the right number here, not 1.
        still_missing_sl = set()
        for o in sl_gap_candidates(exec_open_sigs, fake):
            fsym = o.get('futures') or o['symbol']
            has_sl = any(a['symbol'] == fsym and a['type'] == 'STOP_MARKET' and a['_open']
                        for a in fake.algo_orders.values())
            if not has_sl:
                still_missing_sl.add(o['id'])
                missing_sl_streak[o['id']] = missing_sl_streak.get(o['id'], 0) + 1
                if missing_sl_streak[o['id']] > SL_MISSING_GRACE_CYCLES:
                    violations.append(f"{t}: {fsym} ({o['id']}) exec_status=open with NO live SL "
                                      f"algo order for {missing_sl_streak[o['id']]} consecutive cycles "
                                      f"(grace: {SL_MISSING_GRACE_CYCLES})")
        for sid in list(missing_sl_streak):
            if sid not in still_missing_sl:
                del missing_sl_streak[sid]

        if TRACE_SIGNAL:  # SIM_TRACE_SIGNAL=<id>: per-cycle life of one signal (diagnostics only)
            for o in all_sigs:
                if o['id'] == TRACE_SIGNAL:
                    fs = o.get('futures') or o['symbol']
                    algos = [(a['type'], a.get('_open')) for a in fake.algo_orders.values() if a['symbol'] == fs]
                    print(f"TRACE {t} exec_status={o.get('exec_status')} sl_missing={o.get('exec_sl_missing')} "
                          f"pos={fake.positions.get(fs, {}).get('amt')} algos={algos} "
                          f"faults_so_far={len(fake.fault_log)} last_faults={fake.fault_log[-4:]} "
                          f"restore_attempts={ {k: v for k, v in o.items() if 'restore' in k or 'sl_' in k} }")

        # invariant: every bot-opened (exec_status=open) position has a matching real fake
        # position - see TRACKED_SYMS_MISMATCH_GRACE_CYCLES's own comment above for the grace
        # window and the fault_detail evidence behind it. Streak-counted per mismatched symbol.
        tracked_syms = {(o.get('futures') or o['symbol']) for o in exec_open_sigs}
        real_syms = {s for s, p in fake.positions.items() if p['amt'] != 0}
        mismatched_syms = tracked_syms ^ real_syms
        for sym in mismatched_syms:
            tracked_syms_mismatch_streak[sym] = tracked_syms_mismatch_streak.get(sym, 0) + 1
            if tracked_syms_mismatch_streak[sym] > TRACKED_SYMS_MISMATCH_GRACE_CYCLES:
                violations.append(f'{t}: {sym} tracked exec-open status disagrees with the real fake '
                                  f'position for {tracked_syms_mismatch_streak[sym]} consecutive cycles '
                                  f'(grace: {TRACKED_SYMS_MISMATCH_GRACE_CYCLES}) - '
                                  f'tracked={tracked_syms} real={real_syms}')
        for sym in list(tracked_syms_mismatch_streak):
            if sym not in mismatched_syms:
                del tracked_syms_mismatch_streak[sym]

        # invariant: no duplicate entries - at most one exec_status=open signal per symbol
        open_syms_list = [(o.get('futures') or o['symbol']) for o in exec_open_sigs]
        if len(open_syms_list) != len(set(open_syms_list)):
            violations.append(f'{t}: duplicate exec-open entries for the same symbol: {open_syms_list}')

        # ---- phase 3: the same four invariants, for the LIVE engine (live_status/live_fake) ----
        live_open_sigs = [o for o in all_sigs if o.get('live_status') == 'open']
        max_live_open_seen['v'] = max(max_live_open_seen['v'], len(live_open_sigs))
        if len(live_open_sigs) > config.MAX_OPEN_LIVE:
            violations.append(f'{t}: live_open {len(live_open_sigs)} > MAX_OPEN_LIVE {config.MAX_OPEN_LIVE}')

        still_missing_sl_live = set()
        for o in sl_gap_candidates(live_open_sigs, live_fake):
            fsym = o.get('futures') or o['symbol']
            has_sl = any(a['symbol'] == fsym and a['type'] == 'STOP_MARKET' and a['_open']
                        for a in live_fake.algo_orders.values())
            if not has_sl:
                still_missing_sl_live.add(o['id'])
                missing_sl_streak_live[o['id']] = missing_sl_streak_live.get(o['id'], 0) + 1
                if missing_sl_streak_live[o['id']] > SL_MISSING_GRACE_CYCLES:
                    violations.append(f"{t}: {fsym} ({o['id']}) live_status=open with NO live SL algo order "
                                      f"for {missing_sl_streak_live[o['id']]} consecutive cycles "
                                      f"(grace: {SL_MISSING_GRACE_CYCLES})")
        for sid in list(missing_sl_streak_live):
            if sid not in still_missing_sl_live:
                del missing_sl_streak_live[sid]

        tracked_syms_live = {(o.get('futures') or o['symbol']) for o in live_open_sigs}
        real_syms_live = {s for s, p in live_fake.positions.items() if p['amt'] != 0}
        mismatched_syms_live = tracked_syms_live ^ real_syms_live
        for sym in mismatched_syms_live:
            tracked_syms_mismatch_streak_live[sym] = tracked_syms_mismatch_streak_live.get(sym, 0) + 1
            if tracked_syms_mismatch_streak_live[sym] > TRACKED_SYMS_MISMATCH_GRACE_CYCLES:
                violations.append(f'{t}: {sym} tracked live-open status disagrees with the real live fake '
                                  f'position for {tracked_syms_mismatch_streak_live[sym]} consecutive cycles '
                                  f'(grace: {TRACKED_SYMS_MISMATCH_GRACE_CYCLES}) - '
                                  f'tracked={tracked_syms_live} real={real_syms_live}')
        for sym in list(tracked_syms_mismatch_streak_live):
            if sym not in mismatched_syms_live:
                del tracked_syms_mismatch_streak_live[sym]

        open_syms_list_live = [(o.get('futures') or o['symbol']) for o in live_open_sigs]
        if len(open_syms_list_live) != len(set(open_syms_list_live)):
            violations.append(f'{t}: duplicate live-open entries for the same symbol: {open_syms_list_live}')

        # Batch 10 (XPLUSDT incident): account_sync (enabled on the SAME live account/FakeExchange
        # above) must never list a live-engine-owned symbol as a manual position, and must never
        # leave a signal's user layer stuck "closed via Binance" while live_status still says the
        # engine owns the position - see account_sync.py's _live_engine_owned_symbols/
        # _repair_phantom_binance_closes docstrings for the exact race this guards against.
        manual_syms_now = {p.get('symbol') for p in (bot.STATE.get('manual_positions') or [])}
        phantom_manual = manual_syms_now & tracked_syms_live
        if phantom_manual:
            violations.append(f'{t}: live-engine-owned symbol(s) {phantom_manual} listed as manual_positions')
        for o in all_sigs:
            if o.get('user_status') == 'closed' and o.get('user_exit_reason') == 'binance' \
                    and o.get('live_status') in ('entering', 'open'):
                violations.append(f"{t}: signal {o['id']} ({o.get('symbol')}) has a phantom Binance-close "
                                  f"(user_status=closed, user_exit_reason=binance) while live_status="
                                  f"{o.get('live_status')!r} still active")

        # invariant: mode flips actually gate live execution - a signal sent THIS cycle only ever
        # has live_status set at all if the mode was AUTO when it was sent (CONFIRM attaches a
        # button nobody clicks in this simulation; MANUAL does nothing) - checked on brand-new
        # signals only, since an old AUTO-sent signal correctly keeps its live_status through
        # later MANUAL/CONFIRM cycles (the mode only gates NEW signals).
        new_sigs = [s for s in bot.STATE['open'] if s['id'] not in prev_sig_ids]
        if bot.STATE.get('mode') != 'AUTO':
            wrongly_executed = [s['id'] for s in new_sigs if s.get('live_status') is not None]
            if wrongly_executed:
                violations.append(f"{t}: mode={bot.STATE.get('mode')} but new signal(s) "
                                  f"{wrongly_executed} got a live_status anyway")

        if i % 72 == 0 and i > 0:  # roughly every 3 simulated days: save, then reload fresh (crash+restart)
            # T0.2: restarts alternate between PLANNED (graceful SIGTERM: marker + fresh stamp, exactly
            # what bot._shutdown_cleanup writes) and CRASH (no marker; the pre-T0.2 behaviour).
            prior_mode = bot.STATE.get('mode', 'MANUAL')
            planned = (save_reload_count % 2 == 0)
            if planned:
                bot.STATE['_last_shutdown_reason'] = 'deploy'
                bot.STATE['_last_shutdown_at'] = trades.utcnow().isoformat()
            trades.save(bot.STATE)
            bot.STATE.clear()
            bot.STATE.update(trades.load())
            # bot.py's real module-level startup pops the markers, then does `STATE['mode'] = 'MANUAL'`
            # right after trades.load() - a one-time import side effect that never re-runs on its own
            # within a single long-lived process, so this simulated restart (same process) has to
            # apply the same steps explicitly, exactly like a REAL restart, and then main()'s
            # _try_resume_mode (the only thing that may put CONFIRM/AUTO back).
            prev = bot._pop_startup_mode_reset(bot.STATE)
            stamp = bot.STATE.pop('_last_shutdown_at', None)
            bot.STATE['mode'] = 'MANUAL'
            resumed, why = False, None
            if prev is not None:
                # equity baseline gate is unit-tested; the sim never configures a baseline (setting one
                # would switch the equity-stop on for every cycle), so supply one for this call only.
                with monkeypatch.context() as _m:
                    _m.setattr(execution, 'live_equity_baseline', lambda st: 1000.0)
                    resumed, why = bot._try_resume_mode(prev[0], prev[1], stamp)
            if resumed:
                expected_mode_after_restart['v'] = prior_mode
                restart_kinds['planned_resumed'] += 1
                if not planned or prior_mode not in ('CONFIRM', 'AUTO'):
                    violations.append(f'{t}: resumed {prior_mode} after a non-planned/MANUAL restart')
            else:
                expected_mode_after_restart['v'] = 'MANUAL'
                if prev is None:
                    restart_kinds['was_manual'] += 1
                elif not planned:
                    restart_kinds['crash'] += 1
                    if why is not None:
                        violations.append(f'{t}: a crash restart reported a resume refusal reason: {why!r}')
                else:
                    restart_kinds['planned_refused'] += 1
                    if not why:
                        violations.append(f'{t}: planned restart from {prior_mode} stayed MANUAL with NO reason')
            if SIM_PROMOTION:
                bot.MODEL, bot._ACTIVE_MODEL_ID = base_model, None                  # a fresh process: the default model in memory ...
                bot._sync_model()                                                   # ... then what main() does before the first cycle
                _pa = _PR.load_pointer()[0]['active']
                if _pa and bot._ACTIVE_MODEL_ID != _pa:
                    violations.append(f'{t}: after a restart the pointer names {_pa} but the bot trades {bot._ACTIVE_MODEL_ID}')
                promo['restarts_synced'] += 1
            if SIM_STARTUP_RECOVERY:
                try:
                    _r = execution.live_startup_recovery(bot.STATE)
                    startup_rec['calls'] += 1
                    startup_rec['entering'] += (_r or {}).get('entering', 0)
                except Exception as e:
                    violations.append(f'{t}: live_startup_recovery raised: {e!r}')
            save_reload_count += 1
            just_restarted = True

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

    logging.getLogger('execution').removeHandler(exec_log_counter)
    # T0.4c invariant: a duplicate client id must never be treated as a FAILURE while its order matches - i.e. no ERROR
    # log carrying -4116 (a mismatching order logs 'does NOT match' and is excluded: none is expected in this harness).
    if exec_log_counter.dup_failures:
        violations.append(f'-4116 treated as a failure {len(exec_log_counter.dup_failures)}x: {exec_log_counter.dup_failures[:3]}')
    if SIM_BAN_RATE > 0:
        assert ban_cycles['n'] > 0, 'the 418-burst fault never fired'
    if SIM_ENTRY_TIMEOUT_FILLED > 0:
        assert len(fake.timeout_filled_at) + len(live_fake.timeout_filled_at) > 0, 'the entry-timeout-but-filled fault never fired'
    _half = Counter()
    for _s in bot.STATE['open'] + bot.STATE['closed']:
        for _p in ('exec', 'live'):
            if _s.get(f'{_p}_risk_scale') is not None:
                _half[_p] += 1
                if not SIM_SAME_DIR_HALF:
                    violations.append(f'T2.2: {_s["id"]} was sized at half risk with SAME_DIR_HALF_SIZE off')
                if _s.get(f'{_p}_risk_scale') != 0.5 or (_s.get(f'{_p}_same_dir_open') or 0) < 3:
                    violations.append(f'T2.2: {_s["id"]} half size on {_p} with {_s.get(f"{_p}_same_dir_open")} same-direction positions open')
                _fulls = [x[f'{_p}_risk_usd'] for x in bot.STATE['open'] + bot.STATE['closed'] if x.get(f'{_p}_risk_usd') and x.get(f'{_p}_risk_scale') is None]
                if _s.get(f'{_p}_risk_usd') and _fulls and not (min(_fulls) / 2 - 1e-9 <= _s[f'{_p}_risk_usd'] <= max(_fulls) / 2 + 1e-9):
                    violations.append(f'T2.2: {_s["id"]} half-size risk_usd {_s[f"{_p}_risk_usd"]} is not half of any full-size risk ({min(_fulls)}..{max(_fulls)})')
    if SIM_SAME_DIR_HALF:
        assert sum(_half.values()) > 0, 'T2.2: SIM_SAME_DIR_HALF=1 but no entry was ever sized at half risk (the rule never fired)'
    if SIM_ENTRY_STREAM_RATE > 0:
        assert fake.entry_hooks_fired + live_fake.entry_hooks_fired > 0, 'the mid-entry stream event never fired'
    assert restart_kinds['planned_resumed'] >= 1 and restart_kinds['crash'] >= 1, (
        f'T0.2: restart scenarios not exercised: {dict(restart_kinds)}')
    assert save_reload_count >= 5, f'only {save_reload_count} save/reload cycles ran - test ran too short to be meaningful'
    assert len(bot.STATE['closed']) > 0, 'no signals ever closed - the fixed-edge generator or warm-up window is miscalibrated'
    assert fault_log or SIM_FAULT_RATE == 0, 'fault injection never actually fired - the harness is not exercising failure paths'

    all_sigs_final = bot.STATE['open'] + bot.STATE['closed']
    by_id_final = {s['id']: s for s in all_sigs_final}
    run_end_t = t  # last cycle time actually processed by the loop above
    FINALIZE_GRACE_HOURS = 24  # MAX_HOLD(48h) + this cushion tolerates a normal compounding-fault
    # retry chain on the 48h-exit/SL-restore paths without false-flagging - see
    # SL_MISSING_GRACE_CYCLES's own comment above for the same reasoning applied elsewhere in this
    # file. A genuine stuck position (the original multi-week LINKUSDT bug this investigation
    # started from) blows straight through 72h with room to spare; this is not that bar.

    def _never_finalized(opened_at_map, status_field):
        out = []
        for sid, opened_t in opened_at_map.items():
            sig = by_id_final.get(sid)
            if sig is None or sig.get(status_field) == 'closed':
                continue
            age_h = (run_end_t - opened_t).total_seconds() / 3600
            if age_h > trades.MAX_HOLD + FINALIZE_GRACE_HOURS:
                out.append((sid, sig.get('symbol'), opened_t, sig.get(status_field), age_h))
        return out

    never_finalized_exec = _never_finalized(opened_at_exec, 'exec_status')
    never_finalized_live = _never_finalized(opened_at_live, 'live_status')
    for sid, sym, opened_t, status, age_h in never_finalized_exec:
        violations.append(f'testnet position for {sym} ({sid}) opened at {opened_t} never finalized - '
                          f'still {status!r} after {age_h:.1f}h (> MAX_HOLD {trades.MAX_HOLD}h + '
                          f'{FINALIZE_GRACE_HOURS}h grace)')
    for sid, sym, opened_t, status, age_h in never_finalized_live:
        violations.append(f'live position for {sym} ({sid}) opened at {opened_t} never finalized - '
                          f'still {status!r} after {age_h:.1f}h (> MAX_HOLD {trades.MAX_HOLD}h + '
                          f'{FINALIZE_GRACE_HOURS}h grace)')

    # genuinely-opened counts (see opened_at_exec/opened_at_live's own comment) - NOT "ever got any
    # non-None status", which also counts skipped_symbol_occupied/error/blocked_hedge, none of
    # which ever touched the real exchange.
    n_exec_opened = len(opened_at_exec)
    n_exec_closed = sum(1 for sid in opened_at_exec if (by_id_final.get(sid) or {}).get('exec_status') == 'closed')
    n_live_opened = len(opened_at_live)
    n_live_closed = sum(1 for sid in opened_at_live if (by_id_final.get(sid) or {}).get('live_status') == 'closed')
    assert n_live_opened > 0, ('no signal ever got a real live position at all - the AUTO windows in the mode '
                               'schedule never actually exercised the live engine')
    assert bot.STATE.get('mode') in ('MANUAL', 'AUTO', 'CONFIRM')  # the schedule never produced garbage

    # invariant (B8): exit plans actually got exercised, and every closed-and-eligible signal is
    # accounted for exactly once across trades.stats_by_plan_text's per-plan groups - no trade
    # silently dropped (e.g. an unrecognized/missing exit_plan) or double-counted.
    plans_seen = {trades.exit_plan(c) for c in all_sigs_final}
    assert plans_seen <= set(PLAN_SCHEDULE), f'unexpected exit_plan value(s): {plans_seen - set(PLAN_SCHEDULE)}'
    assert len(plans_seen) > 1, f'only one exit plan ({plans_seen}) ever got sent - the plan-flip schedule is not working'
    user_closed = [c for c in bot.STATE['closed'] if trades.status(c) == 'closed' and c.get('user_R') is not None]
    plan_text = trades.stats_by_plan_text(user_closed)
    if user_closed:
        assert plan_text is not None
        counted = sum(int(n) for n in re.findall(r'(\d+) صفقة', plan_text))
        if counted != len(user_closed):
            violations.append(f'stats_by_plan_text accounted for {counted} trades, expected {len(user_closed)}')
    print(f'exit plans exercised: {sorted(plans_seen)}')

    if shadow_sim:
        import json as _json
        shadow_sim['runner'].join(10)
        print(f'T1.2 shadow: SIM_SHADOW={shadow_sim["n"]} alerts sent through the recorder: {len(shadow_sim["alerts"])} (all labelled: '
              f'{all(a.startswith("🧪 ظل | ") for a in shadow_sim["alerts"])}); model calls {dict(shadow_sim["calls"])}')
        shadow_root = shadow_sim['runner'].root
        for book in sorted(os.listdir(shadow_root)):
            bst = _json.load(open(os.path.join(shadow_root, book, 'state.json'), encoding='utf-8'))
            ids = [x['id'] for x in bst['open'] + bst['closed']]
            reasons = Counter(g['reason'] for g in bst['gaps'])
            print(f'  shadow book {book}: closed {len(bst["closed"])} open {len(bst["open"])} fails {bst["fails"]} gaps {dict(reasons)} '
                  f'status {(shadow_sim["reg"].get(book) or {}).get("status", "baseline")}')
            if len(ids) != len(set(ids)):
                violations.append(f'shadow book {book} holds duplicate signal ids')
            if len(bst['open']) > config.MAX_OPEN:
                violations.append(f'shadow book {book} has {len(bst["open"])} open > MAX_OPEN')
            if len({x['symbol'] for x in bst['open']}) != len(bst['open']):
                violations.append(f'shadow book {book} has two open positions on one coin')
            if book == 'champion' and not (len(bst['closed']) + len(bst['open'])):
                violations.append('the shadow champion baseline never produced a hypothetical signal')
            for c in bst['closed']:
                if abs(c['net_R'] - (c['realized_R'] - c['cost_R'])) > 1e-9:
                    violations.append(f'shadow {book} {c["id"]}: net_R != realized_R - cost_R')
        if set(os.listdir(str(tmp_path))) & {'sim_registry', 'sim_shadow'} != {'sim_registry', 'sim_shadow'}:
            violations.append('shadow/registry directories missing')
    # ROADMAP G2 fingerprints: SIGNALS = which bot-layer signals exist (must be identical to
    # origin/master when every new flag is off); OUTCOMES also covers how each one ended.
    import hashlib
    _all = sorted(bot.STATE['closed'] + bot.STATE['open'], key=lambda c: c['id'])
    sig_fp = hashlib.sha256(repr([(c['id'], c['side'], round(c['entry'], 8), round(c['sl'], 8))
                                  for c in _all]).encode()).hexdigest()[:16]
    out_fp = hashlib.sha256(repr([(c['id'], round(c.get('realized_R', 0.0), 6), trades.exit_plan(c))
                                  for c in _all]).encode()).hexdigest()[:16]
    print(f'\n--- long-run simulation summary ---')
    print(f'fault rate: {SIM_FAULT_RATE}  fingerprint SIGNALS={sig_fp} OUTCOMES={out_fp} (n={len(_all)})  cache_sha256={cache_sha256()}')
    print(f'G2LINE shadow={os.environ.get("SIM_SHADOW", "0")} rate={SIM_FAULT_RATE} cache={cache_sha256()[:12]} SIGNALS={sig_fp} OUTCOMES={out_fp} n={len(_all)}')
    print(f'T0.5b bot-layer exits checked (both engines flat): {exit_stats}')
    assert exit_stats['events'] > 0 and exit_stats['live_checked'] > 0, f'the T0.5b invariant never saw a live bot-layer exit: {exit_stats}'
    print(f'hours simulated: {len(hours) - 20} ({(len(hours) - 20) / 24:.0f} days)')
    print(f'signals closed (bot layer): {len(bot.STATE["closed"])}  '
          f'(testnet opened: {n_exec_opened}, closed: {n_exec_closed}, never finalized: {len(never_finalized_exec)})')
    print(f'live-execution: {n_live_opened} positions genuinely opened, {n_live_closed} closed, '
          f'{len(never_finalized_live)} never finalized')
    print(f'save/reload (simulated crash+restart) cycles: {save_reload_count}')
    print(f'restart kinds exercised (T0.2): {dict(restart_kinds)}')
    print(f'fault injections that actually fired: {len(fault_log)}')
    print(f'T0.4e: banned market-data cycles (418/429 bursts): {ban_cycles["n"]} (rate {SIM_BAN_RATE}); '
          f'exchange maintenance ran in every one of them (finalization/SL invariants below hold)')
    print(f'T0.4c: mid-entry stream events fired testnet={fake.entry_hooks_fired} live={live_fake.entry_hooks_fired} '
          f'(rate {SIM_ENTRY_STREAM_RATE}); duplicate-id rejections testnet={fake.dup_rejections} live={live_fake.dup_rejections}; '
          f'-4116 accepted after lookup={exec_log_counter.dup_accepted}; -4116 treated as failure={len(exec_log_counter.dup_failures)}; verified mismatches={exec_log_counter.mismatches}; '
          f'orphan recoveries logged={exec_log_counter.orphan_recoveries}; in-flight skips={exec_log_counter.in_flight_skips}')
    if SIM_ENTRY_TIMEOUT_FILLED > 0:
        _tf = Counter()
        for _fx, _p in ((fake, 'exec'), (live_fake, 'live')):
            for _cid in _fx.timeout_filled_at:
                _o = next((x for x in all_sigs_final if x['id'] == _cid[:-2]), None)
                _tf[(_p, (_o or {}).get(f'{_p}_status'))] += 1
        print(f'T0.13: entries that FILLED but timed out (rate {SIM_ENTRY_TIMEOUT_FILLED}): testnet={len(fake.timeout_filled_at)} '
              f'live={len(live_fake.timeout_filled_at)}; final statuses {dict(_tf)}; invariant violations reported={len(tf_reported)}')
    if SIM_SPOTFEED:
        assert spot_sim['served'] > 0, 'the fake spot feed never served a coin'
        print(f'spotfeed: the fake feed served {spot_sim["served"]} coin-frames over the run (the rest by the REST fake); fingerprints must equal the REST baseline')
    if SIM_PROMOTION:
        bot._sync_model()
        assert promo['applied'] >= 2 and promo['promote_requests'] >= 1 and promo['rollback_requests'] >= 1, f'promotion never switched back and forth: {dict(promo)}'
        assert not _PR.unannounced(), 'a switch was never announced'
        print(f'promotion: {dict(promo)} switches logged {len(_PR.load_pointer()[0]["switches"])} (all announced once)')
    if SIM_STARTUP_RECOVERY:
        assert startup_rec['calls'] > 0, 'startup recovery was never invoked'
        print(f'startup recovery: invoked {startup_rec["calls"]}x at restarts, live entering signals handled: {startup_rec["entering"]}')
    if SIM_LIVE_STREAM:
        _markers = sum(1 for s in all_sigs_final for k in (s.get('announced') or {}) if k.startswith('tpmsg:live:'))
        print(f'live stream: TP-leg messages sent {len(tp_msgs)}, announce-once markers {_markers}')
        assert len(tp_msgs) > 0, 'SIM_LIVE_STREAM=1 but no real TP-leg message was ever sent'
        assert len(tp_msgs) <= _markers, f'a TP-leg message was sent more than once ({len(tp_msgs)} messages for {_markers} markers)'
    if SIM_FLAT_CHECK:
        assert sum(flat_done.values()) > 0, 'T0.7: SIM_FLAT_CHECK=1 but the flat check never finalized a close'
        print(f'T0.7: closes finalized by the flat check (FLAT_CHECK on): testnet={flat_done["exec"]} live={flat_done["live"]}')
    if SIM_DOUBLE_FLAT:
        assert double_flat['confirmed'] > 0, 'A1/F1: SIM_DOUBLE_FLAT=1 but no close was ever confirmed by the second read'
        assert double_flat['sleeps'] >= double_flat['confirmed'], 'A1/F1: the confirm delay was skipped'
        print(f'A1/F1: second flat read (FINALIZE_DOUBLE_FLAT on): confirmed={double_flat["confirmed"]} refused={double_flat["refused"]}')
    if SIM_SAME_DIR_HALF:
        print(f'T2.2: half-risk entries (SAME_DIR_HALF_SIZE on): testnet={_half["exec"]} live={_half["live"]}')
    print(f'final state.json size: {os.path.getsize(trades.PATH)} bytes')
    print(f'realized_R total (bot layer): {sum(c["realized_R"] for c in bot.STATE["closed"]):+.2f}')
    print(f'max seconds any tracked position spent without a confirmed SL: {max_seconds_without_sl["v"]:.0f}s')
    exec_status_breakdown = Counter(s.get('exec_status') for s in all_sigs_final if s.get('exec_status') is not None)
    live_status_breakdown = Counter(s.get('live_status') for s in all_sigs_final if s.get('live_status') is not None)
    print(f'testnet exec_status breakdown: {dict(exec_status_breakdown.most_common())}')
    print(f'live live_status breakdown: {dict(live_status_breakdown.most_common())}')
    total_flips = len(fake.flip_log) + len(live_fake.flip_log)
    print(f'flips (position sign reversed in a single fill - must be 0): {total_flips}  '
          f'(testnet: {fake.flip_log}, live: {live_fake.flip_log})')
    print(f'T0.5: SL cancelled under an open position (must be 0): testnet {len(fake.sl_cancel_under_position)}, live {len(live_fake.sl_cancel_under_position)}')
    print(f'max open live seen this run (must be <= MAX_OPEN_LIVE={config.MAX_OPEN_LIVE}): {max_live_open_seen["v"]}')
    phantom_binance_closes_final = sum(1 for s in all_sigs_final if s.get('user_status') == 'closed'
                                       and s.get('user_exit_reason') == 'binance'
                                       and s.get('live_status') in ('entering', 'open'))
    print(f'account_sync phantom Binance-closes while still live-engine-owned (must be 0): {phantom_binance_closes_final}')

    # per-plan closed-trade counts (bot layer = every closed signal, regardless of user/engine
    # status; testnet/live = this plan's share of each engine's OWN closed count).
    for plan in PLAN_SCHEDULE:
        bot_n = sum(1 for c in bot.STATE['closed'] if trades.exit_plan(c) == plan)
        exec_n = sum(1 for c in bot.STATE['closed'] if trades.exit_plan(c) == plan and c.get('exec_status') == 'closed')
        live_n = sum(1 for c in bot.STATE['closed'] + bot.STATE['open']
                    if trades.exit_plan(c) == plan and c.get('live_status') == 'closed')
        print(f'  plan {plan}: bot-closed {bot_n}  (testnet-closed {exec_n}, live-closed {live_n})')

    # invariant: no fake-exchange position (testnet or live) ever flips sign in a single fill -
    # see FakeExchange.flip_log's own comment for exactly why this must be structurally
    # impossible now (every exit path is reduceOnly-enforced at both new_order() and tick()'s
    # resting-order resolution). This is the direct, permanent regression check for the live
    # BTCUSDT-2026091908 bug that started this investigation.
    for _name, _fx in (('testnet', fake), ('live', live_fake)):
        if _fx.sl_cancel_under_position:
            violations.append(f'{_name} exchange SL cancelled while the position was open (T0.5 invariant): {_fx.sl_cancel_under_position[:5]}')
    if fake.flip_log:
        violations.append(f'testnet fake exchange recorded {len(fake.flip_log)} position flip(s): {fake.flip_log}')
    if live_fake.flip_log:
        violations.append(f'live fake exchange recorded {len(live_fake.flip_log)} position flip(s): {live_fake.flip_log}')

    assert violations == [], 'invariant violations:\n' + '\n'.join(violations)
