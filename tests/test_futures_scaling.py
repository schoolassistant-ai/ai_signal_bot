"""PART 1: signals are computed on spot prices but traded on USDT-M futures contracts.
a) scaled contracts (1000PEPEUSDT-style): displayed entry/SL/TP/liq are multiplied by the
   futures/spot price ratio (rounded to 1/1000/1000000), and quantity divided by it - tracking
   (TP/SL hits) stays on spot candles exactly as before, only the displayed numbers change.
b) mismatched contracts (different underlying from spot, e.g. RAY/AI): excluded from signals.
Covers binance.nearest_pow10 and trades.sizing/signal_message directly (no network), plus
bot.run_cycle() integration for the per-cycle mismatch exclusion and price_scale propagation,
and PART 2's model_version stamping (these need features.py, so transitively numba).
PART 4: entry_fut anchors the displayed/sized entry/SL/TP/liq to the real live futures price
(basis included), not just the rounded power-of-ten contract-size scale; the mismatch threshold
that gates this is 5% (ordinary futures/spot basis), not 1% (which only real asset mismatches
should trip)."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import config
import binance
import trades

from test_production_bugs import _patch_universe_and_model, _ohlc_series


def _make(side='LONG', entry=100.0, atr=1.0, price_scale=1, min_notional=None, step_size=None, entry_fut=None):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    return trades.new_signal('1000XUSDT', 'X', 0.0001, side, t0, entry, atr, 0.5, '1000XUSDT',
                             min_notional=min_notional, step_size=step_size, price_scale=price_scale,
                             entry_fut=entry_fut)


# ---------------- binance.nearest_pow10 ----------------

def test_nearest_pow10_identifies_1x_contracts():
    assert binance.nearest_pow10(1.0) == 1
    assert binance.nearest_pow10(0.998) == 1   # small real-world noise around parity
    assert binance.nearest_pow10(1.02) == 1


def test_nearest_pow10_identifies_1000x_contracts():
    assert binance.nearest_pow10(1000.0) == 1000
    assert binance.nearest_pow10(950.0) == 1000
    assert binance.nearest_pow10(1080.0) == 1000


def test_nearest_pow10_identifies_1000000x_contracts():
    assert binance.nearest_pow10(1_000_000.0) == 1000000
    assert binance.nearest_pow10(900_000.0) == 1000000


def test_nearest_pow10_handles_non_positive_ratio():
    assert binance.nearest_pow10(0) == 1
    assert binance.nearest_pow10(-5) == 1
    assert binance.nearest_pow10(None) == 1


# ---------------- trades.sizing with price_scale ----------------

def test_sizing_qty_is_divided_by_scale_contract_units(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    unscaled = _make(entry=100.0, atr=1.0, price_scale=1)      # dist=2 -> qty_spot = 2.5/2 = 1.25
    scaled = _make(entry=0.1, atr=0.001, price_scale=1000)      # same risk_usd, dist=0.002 -> qty_spot=1250
    z_un = trades.sizing(unscaled)
    z_sc = trades.sizing(scaled)
    assert abs(z_un['qty'] - 1.25) < 1e-9
    assert abs(z_sc['qty'] - 1.25) < 1e-6   # 1250 spot-units / scale 1000 = 1.25 contracts
    # USD notional/margin/risk are scale-invariant
    assert abs(z_un['notional'] - z_sc['notional']) < 1e-6
    assert abs(z_un['margin'] - z_sc['margin']) < 1e-6


def test_sizing_step_size_rounds_in_contract_units_not_spot_units(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    # risk_usd=2.5, dist=0.002 -> qty_spot=1250 -> qty_contracts=1.25 -> rounded down to step 1.0
    sig = _make(entry=0.1, atr=0.001, price_scale=1000, step_size=1.0)
    z = trades.sizing(sig)
    assert z['qty'] == 1.0
    assert abs(z['notional'] - 1.0 * 1000 * 0.1) < 1e-6  # 1 contract * futures price (0.1*1000)


def test_sizing_min_notional_check_is_scale_invariant(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 0.25)
    unscaled = _make(entry=100.0, atr=1.0, price_scale=1, min_notional=50.0)
    scaled = _make(entry=0.1, atr=0.001, price_scale=1000, min_notional=50.0)
    assert trades.sizing(unscaled)['tp2_too_small'] == trades.sizing(scaled)['tp2_too_small']


# ---------------- trades.signal_message display ----------------

def test_signal_message_multiplies_prices_by_scale():
    sig = _make(side='LONG', entry=0.1, atr=0.001, price_scale=1000)
    text = trades.signal_message(sig)
    # entry=0.1 spot -> displayed futures price = 100.0; SL = (0.1 - 0.002) * 1000 = 98.0
    assert '100' in text
    assert '98' in text
    # tracking (spot) values are untouched on the sig itself
    assert sig['entry'] == 0.1
    assert sig['sl'] == 0.1 - 2 * 0.001


def test_signal_message_quantity_shown_in_contract_units_with_scaled_unit_label():
    sig = _make(side='LONG', entry=0.1, atr=0.001, price_scale=1000)
    text = trades.signal_message(sig)
    assert '1000X' in text  # scaled unit label (1000 * base 'X')


def test_signal_message_unaffected_for_normal_scale_1_coins():
    with_default = trades.new_signal('XUSDT', 'X', 0.0001, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'XUSDT')
    with_explicit_scale_1 = trades.new_signal('XUSDT', 'X', 0.0001, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5,
                                              'XUSDT', price_scale=1)
    assert trades.signal_message(with_default) == trades.signal_message(with_explicit_scale_1)


def test_new_signal_defaults_price_scale_to_1_when_omitted():
    sig = trades.new_signal('XUSDT', 'X', 0.0001, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'XUSDT')
    assert sig['price_scale'] == 1


# ---------------- PART 4: entry_fut anchors displayed/sized levels to the real futures price ----------------

def test_signal_message_anchors_to_futures_price_with_1pt3pct_basis_like_pepe():
    """1000PEPEUSDT-style: spot entry 0.018, contract scale 1000, and the live futures price
    carries a realistic 1.3% premium over spot x scale. The displayed entry/SL/TP must come out
    at entry_fut x (1 +/- the same % distance the spot levels have from the spot entry), not
    spot x scale alone (which would silently ignore the 1.3% basis)."""
    entry, atr = 0.018, 0.0003  # risk=0.0006 -> sl=0.0174, tp=[0.0186, 0.0192, 0.0198]
    expected_no_basis = entry * 1000  # 18.0
    entry_fut = expected_no_basis * 1.013  # 18.234 - the live futures price (1.3% basis)
    sig = _make(entry=entry, atr=atr, price_scale=1000, entry_fut=entry_fut)

    e_disp, sl_disp, tp_disp = trades._futures_anchor(sig)

    assert e_disp == entry_fut
    assert abs(sl_disp - 17.6262) < 1e-6          # 18.234 * (1 - 1/30)
    assert abs(tp_disp[0] - 18.8418) < 1e-6        # 18.234 * (1 + 1/30)
    assert abs(tp_disp[1] - 19.4496) < 1e-6        # 18.234 * (1 + 2/30)
    assert abs(tp_disp[2] - 20.0574) < 1e-6        # 18.234 * (1 + 3/30)
    d = trades.decimals(sig['tick'] * sig['price_scale'], e_disp)
    text = trades.signal_message(sig)
    assert trades.fmt(e_disp, d) in text
    assert trades.fmt(sl_disp, d) in text
    for tp in tp_disp:
        assert trades.fmt(tp, d) in text
    # tracking (spot) values on the sig itself stay exactly as computed from the closed candle
    assert sig['entry'] == entry
    assert sig['sl'] == entry - 2 * atr


def test_sizing_uses_futures_anchored_distance_with_3pct_basis_like_lsk(monkeypatch):
    """LSK-style: no contract multiplier (scale=1) but a real 3% futures/spot basis. qty/
    notional/liq must be computed off the futures-anchored entry/SL distance, not the bare spot
    distance - the 3% basis must show up in the sizing math, not just the displayed price."""
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)
    entry, atr = 1.0, 0.02  # risk=0.04 -> sl=0.96 (LONG)
    entry_fut = entry * 1.03  # 1.03 - 3% basis, scale=1
    sig = _make(side='LONG', entry=entry, atr=atr, price_scale=1, entry_fut=entry_fut)

    z = trades.sizing(sig)

    sl_disp = entry_fut * (1 + (sig['sl'] / entry - 1))  # 1.03 * 0.96 = 0.9888
    dist_disp = entry_fut - sl_disp
    risk_usd = config.ACCOUNT_BALANCE * config.RISK_PCT / 100
    assert abs(z['qty'] - risk_usd / dist_disp) < 1e-9
    assert abs(z['notional'] - z['qty'] * entry_fut) < 1e-9
    mm = config.MAINT_MARGIN / 100
    expected_liq = entry_fut * (1 - 1 / config.LEVERAGE + mm)
    assert abs(z['liq'] - expected_liq) < 1e-9
    assert z['safe'] == (expected_liq < sl_disp)
    # using the bare spot distance (ignoring the 3% basis) would have given a different qty
    assert abs(z['qty'] - risk_usd / abs(entry - sig['sl'])) > 1e-6


def test_futures_anchor_falls_back_to_price_scale_without_entry_fut():
    """No live futures price captured this cycle (e.g. the futures-price endpoint was down) -
    behaves exactly as before: spot price x price_scale, zero assumed basis."""
    sig = _make(side='LONG', entry=0.1, atr=0.001, price_scale=1000, entry_fut=None)
    e_disp, sl_disp, tp_disp = trades._futures_anchor(sig)
    assert e_disp == 0.1 * 1000
    assert abs(sl_disp - sig['sl'] * 1000) < 1e-9
    for tp, disp in zip(sig['tp'], tp_disp):
        assert abs(disp - tp * 1000) < 1e-9


# ---------------- bot.run_cycle() integration (needs features.py -> numba) ----------------

import bot  # noqa: E402  (after the pure trades/binance tests above, which don't need numba)


def test_run_cycle_propagates_live_futures_price_into_new_signal(monkeypatch):
    """bot.run_cycle() must pass this cycle's live futures price into trades.new_signal as
    entry_fut, not just the rounded power-of-ten contract scale."""
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'GOODUSDT': 100.0})
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: {'GOODUSDT': 103.0})  # 3% basis

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1
    assert bot.STATE['open'][0]['entry_fut'] == 103.0


def test_mismatch_threshold_raised_to_5pct_tolerates_real_basis_but_still_catches_different_asset(monkeypatch):
    """A 4% divergence (a plausible real futures/spot basis) must now be tolerated (no exclusion,
    scale/entry_fut recorded as usual); a 50% divergence (a different underlying asset) must
    still be excluded."""
    _patch_universe_and_model(monkeypatch, ['BASISUSDT', 'BADUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'BASISUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0),
            'BADUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'BASISUSDT': 100.0, 'BADUSDT': 100.0})
    monkeypatch.setattr(bot.binance, 'futures_prices',
                        lambda: {'BASISUSDT': 104.0, 'BADUSDT': 150.0})  # 4% basis vs 50% different-asset

    bot.run_cycle()

    syms = {s['symbol'] for s in bot.STATE['open']}
    assert syms == {'BASISUSDT'}, f'a 4% basis must not be excluded; a 50% mismatch still must be: {syms}'


def test_mismatched_futures_coin_excluded_from_signals_this_cycle(monkeypatch):
    """RAY/AI-style case: the futures contract is a different underlying from spot (price
    diverges by more than 1%) - that coin must get no signal this cycle, while an unaffected
    coin still does."""
    _patch_universe_and_model(monkeypatch, ['GOODUSDT', 'BADUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0),
            'BADUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'GOODUSDT': 100.0, 'BADUSDT': 100.0})
    monkeypatch.setattr(bot.binance, 'futures_prices',
                        lambda: {'GOODUSDT': 100.0, 'BADUSDT': 150.0})  # BAD: 50% off spot

    bot.run_cycle()

    syms = {s['symbol'] for s in bot.STATE['open']}
    assert syms == {'GOODUSDT'}, f'BADUSDT should have been excluded for its price mismatch: {syms}'


def test_scaled_futures_coin_gets_correct_price_scale_on_its_signal(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['1000XUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            '1000XUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=0.1)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'1000XUSDT': 0.1})
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: {'1000XUSDT': 100.0})  # 0.1 * 1000

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1
    assert bot.STATE['open'][0]['price_scale'] == 1000


def test_normal_coin_gets_price_scale_1_when_futures_matches_spot(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'GOODUSDT': 100.0})
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: {'GOODUSDT': 100.3})  # within 1%

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1
    assert bot.STATE['open'][0]['price_scale'] == 1


def test_mismatch_check_uses_live_spot_price_not_stale_candle_close(monkeypatch):
    """Regression: the closed candle's close can be up to ~an hour stale. If it drifted from the
    live spot price by itself (ordinary market movement, no mismatch at all), that must NOT
    trigger exclusion - only a genuine live futures-vs-live-spot divergence should."""
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    # the closed candle's close (100.0) is stale/drifted vs the live spot price (105.0) - on its
    # own, with the OLD (buggy) comparison against df.close, this would show as a ~5% "mismatch".
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.binance, 'spot_prices', lambda: {'GOODUSDT': 105.0})   # live spot
    monkeypatch.setattr(bot.binance, 'futures_prices', lambda: {'GOODUSDT': 105.2})  # live futures, matches live spot

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1, 'a stale candle close vs. live futures price must not falsely exclude the coin'
    assert bot.STATE['open'][0]['price_scale'] == 1


def test_futures_prices_unavailable_blocks_all_new_signals_this_cycle(monkeypatch):
    """Finding J-2 fix: if the bulk futures/spot price check itself fails, NO coin's contract
    scale can be verified this cycle, so NO new signal is sent at all (tracking of already-open
    signals is unaffected) - rather than the old behavior of defaulting every coin's scale to 1,
    which silently mis-displayed prices for any coin that actually needs a non-1x scale."""
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    def boom():
        raise RuntimeError('futures API down')
    monkeypatch.setattr(bot.binance, 'futures_prices', boom)

    bot.run_cycle()

    assert len(bot.STATE['open']) == 0


# ---------------- PART 2: cross-sectional features + model_version ----------------

def test_cross_sectional_columns_are_present_before_predict(monkeypatch):
    """bot.py must compute the xs_* cross-sectional features across all scanned coins and merge
    them into X BEFORE calling MODEL.predict - captured here via the predict call's own input."""
    _patch_universe_and_model(monkeypatch, ['AUSDT', 'BUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'AUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0),
            'BUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    seen = {}

    def fake_predict(X):
        seen['columns'] = set(X.columns)
        seen['rows'] = len(X)
        return np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)
    monkeypatch.setattr(bot.MODEL, 'predict', fake_predict)

    bot.run_cycle()

    assert seen['rows'] == 2
    import features as F
    missing = [c for c in F.XS_FEATURES if c not in seen['columns']]
    assert not missing, f'cross-sectional columns missing before predict: {missing}'


def test_stats_command_separates_current_and_old_model_versions(monkeypatch):
    bot.STATE['open'] = []
    bot.STATE['closed'] = [  # no model_version key -> a legacy signal sent before this feature
        {'realized_R': 1.0, 'last_checked': datetime.utcnow().isoformat(), 'user_status': 'taken'}]
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    bot.handle_message({'text': '/stats'})

    text = sent[0]
    assert 'نتايج الموديل الحالي' in text
    assert 'نتايج موديلات قديمة' in text


def test_new_signal_is_stamped_with_current_model_version(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert len(bot.STATE['open']) == 1
    assert bot.STATE['open'][0]['model_version'] == bot.MODEL.model_version


# ---------------- PART 3: research logging never breaks the signal loop ----------------

def test_run_cycle_survives_research_logging_exception(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    monkeypatch.setattr(bot.research, 'log_cycle',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('research db is down')))

    bot.run_cycle()  # must not raise

    assert len(bot.STATE['open']) == 1  # the signal still went out despite research logging failing


def test_research_command_sends_status_text(monkeypatch):
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(bot.research, 'status_text', lambda: 'STATUS-TEXT-HERE')
    bot.handle_message({'text': '/research'})
    assert sent == ['STATUS-TEXT-HERE']


def test_export_research_sends_only_existing_files(monkeypatch, tmp_path):
    existing = tmp_path / 'predictions.csv'
    existing.write_text('time,symbol\n')
    monkeypatch.setattr(bot.research, 'PREDICTIONS_CSV', str(existing))
    monkeypatch.setattr(bot.research, 'FUTURES_CSV', str(tmp_path / 'missing_futures.csv'))
    monkeypatch.setattr(bot.research, 'LIQUIDATIONS_CSV', str(tmp_path / 'missing_liq.csv'))
    docs = []
    monkeypatch.setattr(bot.telegram, 'send_document', lambda path, caption=None: docs.append(path) or True)

    bot.handle_message({'text': '/export_research'})

    assert docs == [str(existing)]


def test_export_research_with_no_files_tells_user(monkeypatch, tmp_path):
    monkeypatch.setattr(bot.research, 'PREDICTIONS_CSV', str(tmp_path / 'a.csv'))
    monkeypatch.setattr(bot.research, 'FUTURES_CSV', str(tmp_path / 'b.csv'))
    monkeypatch.setattr(bot.research, 'LIQUIDATIONS_CSV', str(tmp_path / 'c.csv'))
    sent = []
    monkeypatch.setattr(bot.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    docs = []
    monkeypatch.setattr(bot.telegram, 'send_document', lambda path, caption=None: docs.append(path) or True)

    bot.handle_message({'text': '/export_research'})

    assert docs == []
    assert any('مفيش' in t for t in sent)


# ---------------- PART 2: the OLD (currently bundled) model must ignore xs_* columns ----------------
# The bundled model stays the old 57-feature one for now (retrain is a separate, deliberate step).
# Model.predict() must keep working exactly as before and must never be affected by the new
# cross-sectional columns bot.py now computes and merges into X every cycle.

def test_bundled_model_has_no_xs_features_yet():
    import features as F
    assert not any(f in F.XS_FEATURES for f in bot.MODEL.features), \
        'bundled model already has xs_* features - the "old model" assumption below no longer holds'


def test_model_predict_ignores_extra_xs_columns_not_in_its_feature_list():
    """Direct Model-level proof: predictions are identical whether or not xs_* columns (NaN or
    any other garbage) are present on X, because predict() only ever selects self.features."""
    import features as F
    from model import Model
    m = Model()
    rng = np.random.default_rng(5)
    X = pd.DataFrame(rng.standard_normal((4, len(m.features))), columns=m.features)
    pL1, pS1 = m.predict(X)

    X_with_xs = X.copy()
    for c in F.XS_FEATURES:
        X_with_xs[c] = np.nan  # exactly what a real cycle would hand it: valid base features + NaN/garbage xs
    pL2, pS2 = m.predict(X_with_xs)

    assert np.array_equal(pL1, pL2) and np.array_equal(pS1, pS2)


def test_run_cycle_with_real_old_model_and_xs_columns_present_does_not_crash(monkeypatch):
    """End-to-end: run_cycle() computes and merges xs_* columns into X every cycle regardless of
    whether the loaded model uses them. With the currently-bundled (old) model, MODEL.predict is
    NOT mocked here - the real booster runs against X, and must not be affected by the extra
    xs_* columns it doesn't know about."""
    assert not any(f.startswith('xs_') for f in bot.MODEL.features)  # still the old model
    rows = [{'symbol': 'AUSDT', 'base': 'A', 'tick': 0.0001, 'qv': 1e9, 'futures': 'AUSDT'}]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    monkeypatch.setattr(bot.F, 'btc_frame', lambda df: object())

    def fake_coin_features(df, btc, with_labels=False):
        n = len(df)
        data = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        data['atr'] = np.full(n, 1.0)
        data['time'] = df.time.to_numpy()
        return pd.DataFrame(data)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    # MODEL.predict is intentionally left real (not monkeypatched) for this test.

    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'AUSDT': _ohlc_series(config.MIN_BARS + 5, t0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()  # must not raise despite xs_* columns being present in X but absent from meta['features']
