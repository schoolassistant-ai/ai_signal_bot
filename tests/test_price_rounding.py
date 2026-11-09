"""AUDIT v3: the shared price/qty rounding helpers (execution.round_price_for_order,
execution._round_price_toward_entry, execution._round_step/round_qty_for_order) must ALWAYS
produce an exact Decimal multiple of tick/step, on the correct side of entry - never float math.
This is the fix for a real production incident: a MARKET-filled BTCUSDT entry at 77850.5 produced
a TP of 85635.55 that round(x, 1) 'fixed' to a float that did not reliably serialize as an exact
multiple of the real futures tick (0.1), and Binance rejected it with -4014 'Price not increased
by tick size' - a previous day's run only happened to pass because that day's numbers
coincidentally landed on a tick boundary in float arithmetic too."""
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import execution


# ---------------- the exact regression that was caught live ----------------

def test_btc_regression_tp_rounds_down_toward_entry_to_an_exact_tick():
    entry = 77850.5
    raw_tp = entry * 1.1  # 85635.55 - the real value that triggered -4014
    tick = 0.1

    rounded = execution._round_price_toward_entry(raw_tp, tick, entry)

    assert rounded == 85635.5  # floored toward entry, not 85635.6 (nearest) or 85635.55 (unrounded)
    assert Decimal(str(rounded)) % Decimal(str(tick)) == 0


def test_btc_regression_sl_rounds_up_toward_entry_to_an_exact_tick():
    entry = 77850.5
    raw_sl = entry * 0.9  # 70065.45
    tick = 0.1

    rounded = execution._round_price_toward_entry(raw_sl, tick, entry)

    assert rounded == 70065.5  # ceiled toward entry (smaller risk than planned, never larger)
    assert Decimal(str(rounded)) % Decimal(str(tick)) == 0


def test_btc_regression_via_the_public_shared_helper(monkeypatch):
    """The same regression, through the actual public entry point every call site uses."""
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'tick_size': 0.1, 'min_price': None,
                                                               'max_price': None, 'multiplier_up': None,
                                                               'multiplier_down': None})
    entry = 77850.5
    tp = execution.round_price_for_order('BTCUSDT', entry * 1.1, entry)
    sl = execution.round_price_for_order('BTCUSDT', entry * 0.9, entry)
    assert tp == 85635.5
    assert sl == 70065.5


# ---------------- property tests: exact multiple, correct side, across many ticks ----------------

TICK_SIZES = [0.1, 0.01, 0.001, 0.0001, 1e-7, 1.0, 1000.0]  # 1000.0 stands in for a 1000x-contract-style coarse tick


@given(
    entry=st.floats(min_value=1e-6, max_value=1e9, allow_nan=False, allow_infinity=False),
    offset_pct=st.floats(min_value=-0.5, max_value=0.5, allow_nan=False, allow_infinity=False),
    tick=st.sampled_from(TICK_SIZES),
)
@settings(max_examples=300)
def test_rounded_price_is_always_an_exact_multiple_of_tick(entry, offset_pct, tick):
    raw = entry * (1 + offset_pct)
    rounded = execution._round_price_toward_entry(raw, tick, entry)
    # exact Decimal multiple - the whole point of the fix (float math can silently fail this)
    remainder = Decimal(str(rounded)) % Decimal(str(tick))
    assert remainder == 0, f'{rounded} is not an exact multiple of tick {tick} (raw={raw}, entry={entry})'


@given(
    entry=st.floats(min_value=1.0, max_value=1e9, allow_nan=False, allow_infinity=False),
    offset_pct=st.floats(min_value=0.0001, max_value=0.5, allow_nan=False, allow_infinity=False),
    tick=st.sampled_from(TICK_SIZES),
)
@settings(max_examples=300)
def test_a_price_above_entry_rounds_down_never_further_from_entry(entry, offset_pct, tick):
    raw = entry * (1 + offset_pct)  # strictly above entry
    if raw - entry <= tick * 2:
        return  # degenerate: the tick itself is coarser than the planned distance - no valid
        # tick-aligned price can stay strictly between entry and target at all (not a realistic
        # trading scenario - a real signal's risk distance is always many ticks wide)
    rounded = execution._round_price_toward_entry(raw, tick, entry)
    assert rounded <= raw + 1e-9  # never rounds AWAY from entry (never overshoots the target)
    assert rounded >= entry - 1e-9  # never rounds past entry to the other side


@given(
    entry=st.floats(min_value=1.0, max_value=1e9, allow_nan=False, allow_infinity=False),
    offset_pct=st.floats(min_value=0.0001, max_value=0.5, allow_nan=False, allow_infinity=False),
    tick=st.sampled_from(TICK_SIZES),
)
@settings(max_examples=300)
def test_a_price_below_entry_rounds_up_never_further_from_entry(entry, offset_pct, tick):
    raw = entry * (1 - offset_pct)  # strictly below entry
    if raw <= 0 or entry - raw <= tick * 2:
        return  # same degenerate case as above, mirrored
    rounded = execution._round_price_toward_entry(raw, tick, entry)
    assert rounded >= raw - 1e-9  # never rounds AWAY from entry
    assert rounded <= entry + 1e-9  # never rounds past entry to the other side


@given(
    qty=st.floats(min_value=1e-6, max_value=1e9, allow_nan=False, allow_infinity=False),
    step=st.sampled_from([0.001, 0.01, 1.0, 0.1, 1e-7, 1000.0]),
)
@settings(max_examples=300)
def test_rounded_quantity_is_always_an_exact_multiple_of_step_and_never_rounds_up(qty, step):
    rounded = execution._round_step(qty, step)
    remainder = Decimal(str(rounded)) % Decimal(str(step))
    assert remainder == 0, f'{rounded} is not an exact multiple of step {step} (qty={qty})'
    assert rounded <= qty + 1e-9  # quantities only ever round DOWN


def test_zero_or_negative_tick_is_a_no_op():
    assert execution._round_price_toward_entry(123.456, 0, 100.0) == 123.456
    assert execution._round_price_toward_entry(123.456, -1, 100.0) == 123.456
    assert execution._round_price_toward_entry(123.456, None, 100.0) == 123.456


def test_zero_or_negative_step_is_a_no_op():
    assert execution._round_step(1.2345, 0) == 1.2345
    assert execution._round_step(1.2345, None) == 1.2345


# ---------------- min_price/max_price clamping ----------------

def test_clamp_price_respects_min_and_max():
    assert execution._clamp_price(5.0, 10.0, 100.0) == 10.0
    assert execution._clamp_price(500.0, 10.0, 100.0) == 100.0
    assert execution._clamp_price(50.0, 10.0, 100.0) == 50.0
    assert execution._clamp_price(50.0, None, None) == 50.0


def test_round_price_for_order_applies_min_max_clamp(monkeypatch):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'tick_size': 0.1, 'min_price': 100.0,
                                                               'max_price': 1000.0, 'multiplier_up': None,
                                                               'multiplier_down': None})
    assert execution.round_price_for_order('XUSDT', 50.0, 50.0) == 100.0
    assert execution.round_price_for_order('XUSDT', 5000.0, 5000.0) == 1000.0


# ---------------- PERCENT_PRICE: best-effort warning, never blocks ----------------

def test_check_percent_price_warns_but_never_raises_when_out_of_band(monkeypatch, caplog):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'multiplier_up': 1.05, 'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    with caplog.at_level('WARNING'):
        execution._check_percent_price('XUSDT', 200.0)  # way outside the 0.95x-1.05x band
    assert any('PERCENT_PRICE' in r.message for r in caplog.records)


def test_check_percent_price_never_raises_on_api_failure(monkeypatch):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: (_ for _ in ()).throw(RuntimeError('down')))
    execution._check_percent_price('XUSDT', 100.0)  # must not raise


# ---------------- PERCENT_PRICE: side-aware (the real UNIUSDT false alarm) ----------------
#
# Binance only ever enforces ONE side of the band depending on the order's OWN side: a BUY can
# only ever risk paying too much (upper bound), a SELL can only ever risk selling too cheap
# (lower bound) - the opposite bound is never checked by Binance for that side. Checking both
# bounds regardless of side (the pre-fix behavior) produced a real false alarm: a perfectly
# normal UNIUSDT SELL TP at 7.154 against mark 6.658 (up=1.05) warned "outside the band" purely
# because 7.154 > 6.658*1.05 - a bound Binance never even applies to a SELL.

def test_check_percent_price_side_aware_sell_above_upper_is_not_a_false_alarm(monkeypatch, caplog):
    """The exact UNIUSDT case: price 7.154 is above mark*up (6.658*1.05 ~= 6.99), which WOULD
    warn under the old side-blind check - but a SELL never risks that bound, so no warning."""
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'multiplier_up': 1.05, 'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 6.658)
    with caplog.at_level('WARNING'):
        execution._check_percent_price('UNIUSDT', 7.154, side='SELL')
    assert not any('PERCENT_PRICE' in r.message for r in caplog.records)


def test_check_percent_price_side_aware_buy_above_upper_still_warns(monkeypatch, caplog):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'multiplier_up': 1.05, 'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 6.658)
    with caplog.at_level('WARNING'):
        execution._check_percent_price('UNIUSDT', 7.154, side='BUY')
    assert any('PERCENT_PRICE' in r.message for r in caplog.records)


def test_check_percent_price_side_aware_sell_below_lower_still_warns(monkeypatch, caplog):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'multiplier_up': 1.05, 'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    with caplog.at_level('WARNING'):
        execution._check_percent_price('XUSDT', 90.0, side='SELL')  # below mark*down (95.0)
    assert any('PERCENT_PRICE' in r.message for r in caplog.records)


def test_check_percent_price_side_aware_buy_below_lower_is_not_a_false_alarm(monkeypatch, caplog):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'multiplier_up': 1.05, 'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 100.0)
    with caplog.at_level('WARNING'):
        execution._check_percent_price('XUSDT', 90.0, side='BUY')  # below mark*down - irrelevant for BUY
    assert not any('PERCENT_PRICE' in r.message for r in caplog.records)


def test_round_price_for_order_passes_side_through_to_the_percent_price_check(monkeypatch, caplog):
    """The real call sites (_ensure_sl/_ensure_tp) must thread their own order side all the way
    through round_price_for_order - not just _check_percent_price in isolation."""
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: {'tick_size': 0.001, 'min_price': None,
                                                               'max_price': None, 'multiplier_up': 1.05,
                                                               'multiplier_down': 0.95})
    monkeypatch.setattr(be, 'ticker_price', lambda symbol: 6.658)
    with caplog.at_level('WARNING'):
        execution.round_price_for_order('UNIUSDT', 7.154, 6.5, side='SELL')
    assert not any('PERCENT_PRICE' in r.message for r in caplog.records)


# ---------------- resolve_price_filters: falls back gracefully ----------------

def test_resolve_price_filters_falls_back_to_signal_tick_on_failure(monkeypatch):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: (_ for _ in ()).throw(RuntimeError('exchangeInfo down')))
    tick, min_p, max_p = execution.resolve_price_filters('XUSDT', fallback_tick=0.01)
    assert tick == 0.01
    assert min_p is None and max_p is None


def test_round_qty_for_order_falls_back_to_signal_step_on_failure(monkeypatch):
    import binance_execution as be
    monkeypatch.setattr(be, 'symbol_filters', lambda symbol: (_ for _ in ()).throw(RuntimeError('down')))
    assert execution.round_qty_for_order('XUSDT', 1.2345, fallback_step=0.01) == 1.23


# ---------------- 1000x-style symbol (tiny tick, large nominal price) ----------------

def test_1000x_symbol_with_a_very_fine_tick_rounds_exactly():
    entry = 0.018  # a 1000PEPEUSDT-style futures-anchored entry
    tick = 0.0001
    tp = execution._round_price_toward_entry(entry * 1.03, tick, entry)   # above entry
    sl = execution._round_price_toward_entry(entry * 0.97, tick, entry)   # below entry
    assert Decimal(str(tp)) % Decimal(str(tick)) == 0
    assert Decimal(str(sl)) % Decimal(str(tick)) == 0
    assert tp <= entry * 1.03
    assert sl >= entry * 0.97
