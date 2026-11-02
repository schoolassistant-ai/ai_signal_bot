"""Tests for the round-2 verification fixes that don't already have a natural home in an
existing test file: A-1 (utcnow() helper), A-2 (pending signal resolves to expired when layer A
closes it first), A-3 (liquidation aggregator restart-safety), the three MINOR guards
(decimals() zero-price, auto_close_from_bot() None-price, predictions.csv cycle_id /
research/cycles.csv), and Section I.1's untested defensive branches in run_cycle's feature loop.
"""
import json
import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import bot
import config
import research
import trades
from test_production_bugs import _ohlc_series, _patch_universe_and_model


# ---------------- A-1: a single utcnow() helper, naive UTC, same behavior as before ------------

def test_utcnow_is_naive_utc_matching_the_old_datetime_utcnow_semantics():
    t = trades.utcnow()
    assert t.tzinfo is None
    # must be within a couple seconds of "real now" in UTC - sanity, not an exact-equality race
    assert abs((t - datetime.utcnow()).total_seconds()) < 5


def test_bot_now_uses_the_shared_utcnow_helper():
    assert bot._now().tzinfo is None
    assert abs((bot._now() - trades.utcnow()).total_seconds()) < 5


# ---------------- A-2: a signal closed by layer A before being answered resolves to 'expired' --

def test_pending_signal_that_hits_sl_before_being_answered_resolves_to_expired(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    sig = trades.new_signal('ERAUSDT', 'ERA', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'ERAUSDT')
    assert trades.status(sig) == 'pending'
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    t0 = datetime.fromisoformat(sig['last_checked'])
    df = pd.DataFrame([{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 100.5, 'low': 97.5, 'close': 98}])
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': df})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    edits = []
    monkeypatch.setattr(bot.telegram, 'edit_message',
                         lambda mid, text, reply_markup=None: edits.append((mid, text, reply_markup)) or True)
    sig['message_id'] = 5
    sig['message_text'] = 'original entry message'

    bot.run_cycle()

    assert sig['remaining'] == 0 and sig['exit'] == 'SL'
    assert trades.status(sig) == 'expired', \
        'a signal must not stay stuck at pending forever once layer A closes it first'
    assert any(e[0] == 5 and e[2] is None for e in edits), 'the original message must be edited, buttons cleared'


def test_pending_signal_force_closed_by_no_data_also_resolves_to_expired(monkeypatch):
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    sig = trades.new_signal('ERAUSDT', 'ERA', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'ERAUSDT')
    sig['no_data_count'] = config.MIN_BARS * 0 + 5  # one below NO_DATA_CYCLES threshold
    sig['last_known_close'] = 100.0
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    t0 = datetime(2026, 1, 1, 5)
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0)})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert sig['remaining'] == 0 and sig['exit'] == 'NODATA'
    assert trades.status(sig) == 'expired'


def test_taken_signal_hitting_sl_is_unaffected_by_the_a2_fix(monkeypatch):
    """The A-2 fix only applies to user_status == 'pending' - a taken signal's existing
    auto_close_from_bot()-based path (user_status -> 'closed') must be completely unaffected."""
    _patch_universe_and_model(monkeypatch, ['ERAUSDT'])
    sig = trades.new_signal('ERAUSDT', 'ERA', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'ERAUSDT')
    sig['user_status'] = 'taken'
    bot.STATE['open'] = [sig]
    bot.STATE['closed'] = []

    t0 = datetime.fromisoformat(sig['last_checked'])
    df = pd.DataFrame([{'time': t0 + timedelta(hours=1), 'open': 100, 'high': 100.5, 'low': 97.5, 'close': 98}])
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0), 'ERAUSDT': df})
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    bot.run_cycle()

    assert trades.status(sig) == 'closed'


# ---------------- A-3: liquidation aggregator restart-safety ------------------------------------

@pytest.fixture(autouse=True)
def _liq_tmp_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(research, 'DIR', str(tmp_path))
    monkeypatch.setattr(research, 'LIQUIDATIONS_CSV', str(tmp_path / 'liquidations_hourly.csv'))
    monkeypatch.setattr(research, 'LIQ_PARTIAL_PATH', str(tmp_path / 'liq_partial.json'))
    research._liq_agg.clear()
    research._liq_last_persist['t'] = 0.0
    yield
    research._liq_agg.clear()


def _liq_msg(symbol, side, qty, price):
    return json.dumps({'e': 'forceOrder', 'o': {'s': symbol, 'S': side, 'q': str(qty), 'ap': str(price)}})


def test_liquidation_message_persists_to_disk_rate_limited(monkeypatch):
    t = {'now': 1000.0}
    monkeypatch.setattr(research.time, 'time', lambda: t['now'])

    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    assert os.path.exists(research.LIQ_PARTIAL_PATH), 'the first message must persist immediately'
    first_mtime = os.path.getmtime(research.LIQ_PARTIAL_PATH)

    t['now'] += 1  # well inside the 60s cooldown
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 5, 2.0))
    assert os.path.getmtime(research.LIQ_PARTIAL_PATH) == first_mtime, \
        'a second message inside the cooldown must not re-persist'

    t['now'] += research.LIQ_PERSIST_INTERVAL_SECONDS + 1
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 1, 2.0))
    d = json.load(open(research.LIQ_PARTIAL_PATH))
    assert d['agg']['AUSDT']['long_count'] == 3


def test_load_liq_partial_restores_same_hour_aggregate(monkeypatch):
    now = datetime(2026, 1, 1, 5, 30)
    monkeypatch.setattr(research, '_current_hour_iso', lambda: now.replace(minute=0, second=0).isoformat())
    snapshot = {'hour': now.replace(minute=0, second=0).isoformat(),
                'agg': {'AUSDT': {'long_count': 2, 'long_usd': 40.0, 'short_count': 0, 'short_usd': 0.0}}}
    json.dump(snapshot, open(research.LIQ_PARTIAL_PATH, 'w'))

    research.load_liq_partial()

    assert research._liq_agg == snapshot['agg']


def test_load_liq_partial_discards_a_stale_hour(monkeypatch):
    monkeypatch.setattr(research, '_current_hour_iso', lambda: '2026-01-01T06:00:00')
    snapshot = {'hour': '2026-01-01T05:00:00',  # a different (earlier) hour
                'agg': {'AUSDT': {'long_count': 2, 'long_usd': 40.0, 'short_count': 0, 'short_usd': 0.0}}}
    json.dump(snapshot, open(research.LIQ_PARTIAL_PATH, 'w'))

    research.load_liq_partial()

    assert research._liq_agg == {}


def test_load_liq_partial_handles_missing_file_gracefully():
    research.load_liq_partial()  # must not raise
    assert research._liq_agg == {}


def test_flush_removes_the_partial_file_since_the_hour_is_complete():
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    assert os.path.exists(research.LIQ_PARTIAL_PATH)
    research.flush_liquidations_hourly(datetime(2026, 1, 1))
    assert not os.path.exists(research.LIQ_PARTIAL_PATH)


def test_sigterm_handler_force_persists_liquidations_without_exiting(monkeypatch):
    """AUDIT v3: the SIGTERM flush moved to bot._handle_sigterm (consolidated there so there's
    only ONE SIGTERM handler for the whole process - see instance_lock.py/bot.py's single-
    instance-lock work). It no longer calls sys.exit() itself - that would skip the state-save-
    and-lock-release cleanup in the `if __name__ == '__main__':` block; it just sets bot.SHUTDOWN,
    which main()'s own loop checks between cycles."""
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    os.remove(research.LIQ_PARTIAL_PATH)  # pretend nothing has been persisted yet

    bot._handle_sigterm(15, None)  # must not raise SystemExit

    assert os.path.exists(research.LIQ_PARTIAL_PATH), 'SIGTERM must force a persist before exiting'
    assert bot.SHUTDOWN.is_set()


# ---------------- MINOR: decimals() zero-price guard --------------------------------------------

def test_decimals_zero_price_with_no_tick_does_not_raise():
    assert trades.decimals(0, 0) == 2
    assert trades.decimals(None, 0.0) == 2


def test_decimals_unaffected_for_normal_inputs():
    assert trades.decimals(0.01, 123.45) == 2
    assert trades.decimals(0, 0.000018) == 6 - int(np.floor(np.log10(0.000018)))


# ---------------- MINOR: auto_close_from_bot() None-price guard --------------------------------

def test_auto_close_from_bot_with_none_price_falls_back_to_last_known_close():
    sig = trades.new_signal('XUSDT', 'X', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'XUSDT')
    sig['last_known_close'] = 97.5
    sig['realized_R'] = -1.0
    trades.auto_close_from_bot(sig, None, 'bot_sl')
    assert sig['user_exit_price'] == 97.5


def test_auto_close_from_bot_with_none_price_and_no_last_known_close_falls_back_to_entry():
    sig = trades.new_signal('XUSDT', 'X', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'XUSDT')
    sig['realized_R'] = 0.0
    trades.auto_close_from_bot(sig, None, 'bot_closed')
    assert sig['user_exit_price'] == 100.0


def test_auto_close_from_bot_with_a_real_price_is_unaffected():
    sig = trades.new_signal('XUSDT', 'X', 0.01, 'LONG', datetime(2026, 1, 1), 100.0, 1.0, 0.5, 'XUSDT')
    sig['realized_R'] = 3.0
    trades.auto_close_from_bot(sig, 106.0, 'bot_tp3')
    assert sig['user_exit_price'] == 106.0


# ---------------- MINOR: predictions.csv cycle_id + research/cycles.csv ------------------------

@pytest.fixture(autouse=True)
def _research_tmp_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(research, 'PREDICTIONS_CSV', str(tmp_path / 'predictions.csv'))
    monkeypatch.setattr(research, 'CYCLES_CSV', str(tmp_path / 'cycles.csv'))
    yield


def test_predictions_csv_includes_a_cycle_id_column(tmp_path):
    X = pd.DataFrame([{'symbol': 'AUSDT', 'pL': 0.3, 'pS': -0.1, 'edge': 0.1, 'side': 'LONG',
                       'atrp': 0.02, 'ret24': 1.5}])
    research.log_predictions(X, 0.15, 0.2, {'AUSDT'}, datetime(2026, 1, 1), cycle_id='2026010100')

    import csv
    rows = list(csv.reader(open(research.PREDICTIONS_CSV)))
    assert rows[0] == research.PREDICTIONS_HEADER
    assert 'cycle_id' in rows[0]
    assert rows[1][rows[0].index('cycle_id')] == '2026010100'


def test_log_cycle_meta_writes_the_reference_coin_list():
    research.log_cycle_meta('2026010100', datetime(2026, 1, 1), ['BTCUSDT', 'ETHUSDT', 'AUSDT'])

    import csv
    rows = list(csv.reader(open(research.CYCLES_CSV)))
    assert rows[0] == research.CYCLES_HEADER
    assert rows[1][1] == '2026010100'
    assert rows[1][2] == '3'
    assert rows[1][3] == 'AUSDT;BTCUSDT;ETHUSDT'


# ---------------- Section I.1: previously-untested defensive branches in run_cycle -------------

def test_one_coins_feature_exception_does_not_stop_the_other_coins(monkeypatch):
    """bot.py:293-294 (per-coin try/except around F.coin_features): one coin raising must not
    stop the rest of the cycle from scoring and sending other candidates."""
    _patch_universe_and_model(monkeypatch, ['BADUSDT', 'GOODUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'BADUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0),
            'GOODUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    def fake_coin_features(df, btc, with_labels=False):
        if df is data['BADUSDT']:
            raise RuntimeError('simulated feature computation failure')
        n = len(df)
        out = {f: np.full(n, 0.5) for f in bot.MODEL.features}
        out['atr'] = np.full(n, 1.0)
        out['time'] = df.time.to_numpy()
        return pd.DataFrame(out)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    monkeypatch.setattr(bot.MODEL, 'predict',
                         lambda X: (np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)))
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()  # must not raise

    assert {s['symbol'] for s in bot.STATE['open']} == {'GOODUSDT'}


def test_every_coins_features_invalid_skips_the_cycle_cleanly(monkeypatch):
    """bot.py's `if not per_coin: ... return` - every coin failing/invalid must end the cycle
    quietly (no new signals, no crash), not raise."""
    _patch_universe_and_model(monkeypatch, ['BADUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'BADUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    def fake_coin_features(df, btc, with_labels=False):
        raise RuntimeError('every coin fails this cycle')
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()  # must not raise

    assert bot.STATE['open'] == []


def test_run_cycle_ranks_xs_features_against_the_train_symbols_reference_population(monkeypatch):
    """MODEL-CONSISTENCY FIX end-to-end: a TRAIN_SYMBOLS coin that is NOT in the scanned universe
    is still fetched, used as part of the xs_* reference population, and never itself becomes a
    signal candidate; the scanned coin's xs_* values are what cross_sectional_vs_reference()
    would produce against that same reference population - not the old scanned-universe-only
    ranking."""
    import features as F

    train_sym = (config.TRAIN_SYMBOLS[0].strip().upper() + 'USDT')
    # universe does NOT include train_sym - and F.coin_features/btc_frame are left REAL (not
    # faked to a constant) so QUERYUSDT and train_sym get genuinely different feature values,
    # the only way this test can tell "ranked against the right population" apart from a tie.
    rows = [{'symbol': 'QUERYUSDT', 'base': 'QUERY', 'tick': 0.0001, 'qv': 1e9, 'futures': 'QUERYUSDT',
             'step_size': None, 'min_notional': None}]
    monkeypatch.setattr(bot, 'refresh_universe', lambda force=False: rows)
    t0 = datetime(2026, 10, 29, 0, 0)
    rng = np.random.default_rng(42)

    def series_with_feature_variety(seed_offset):
        df = _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)
        # give close a little real variation so ret24/rsi14/etc. aren't all identical NaN-free
        # constants (a perfectly flat series makes several indicators NaN/undefined).
        noise = rng.normal(0, 0.5, size=len(df)) + seed_offset
        df['close'] = df['close'] + np.cumsum(noise) * 0.01
        df['high'] = df[['open', 'close']].max(axis=1) + 0.1
        df['low'] = df[['open', 'close']].min(axis=1) - 0.1
        df['volume'] = 1000.0
        df['quote_volume'] = 100000.0
        return df

    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'QUERYUSDT': series_with_feature_variety(0),
            train_sym: series_with_feature_variety(5)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))
    # MODEL.predict is NOT mocked to a constant here - capture what xs_* values it actually sees.
    seen = {}
    real_predict = bot.MODEL.predict

    def capturing_predict(X):
        seen['X'] = X.copy()
        return np.full(len(X), bot.MODEL.thrL + 10), np.full(len(X), -10.0)
    monkeypatch.setattr(bot.MODEL, 'predict', capturing_predict)
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()

    assert train_sym not in {s['symbol'] for s in bot.STATE['open']}, \
        'a reference-population coin not in the scanned universe must never itself be signalled'
    assert 'X' in seen and len(seen['X']) == 1  # just QUERYUSDT was scored

    # recompute the expected xs_* independently via the real production function, using exactly
    # the reference population run_cycle should have built (the train coin + QUERYUSDT, since
    # QUERYUSDT is also in the scanned universe and thus reuses its own per_coin row as part of
    # being query-only - it is NOT part of ref_frames here, only train_sym is).
    btc = F.btc_frame(data['BTCUSDT'])
    q_feat = F.coin_features(data['QUERYUSDT'], btc, with_labels=False).iloc[[-1]]
    ref_feat = F.coin_features(data[train_sym], btc, with_labels=False).iloc[[-1]]
    ref_frames = {train_sym: ref_feat[['time'] + F.XS_BASE_COLS]}
    query_frames = {'QUERYUSDT': q_feat[['time'] + F.XS_BASE_COLS]}
    expected_xs = F.cross_sectional_vs_reference(ref_frames, query_frames)['QUERYUSDT']

    row = seen['X'].iloc[0]
    for col in F.XS_FEATURES:
        expected_val = expected_xs[col].iloc[0]
        if np.isnan(expected_val):
            assert np.isnan(row[col])
        else:
            assert abs(row[col] - expected_val) < 1e-9, f'{col}: {row[col]} != {expected_val}'


def test_x_empty_after_cross_sectional_merge_skips_the_cycle_cleanly(monkeypatch):
    """bot.py's `if X.empty: ... return` after the xs_* merge - every row coming back all-NaN on
    a model feature must end the cycle quietly, not raise or send a garbage signal."""
    _patch_universe_and_model(monkeypatch, ['AUSDT'])
    t0 = datetime(2026, 10, 29, 0, 0)
    data = {'BTCUSDT': _ohlc_series(config.MIN_BARS + 5, t0),
            'AUSDT': _ohlc_series(config.MIN_BARS + 5, t0, close=100.0)}
    monkeypatch.setattr(bot, 'fetch_all', lambda symbols: data)
    monkeypatch.setattr(bot, '_now', lambda: t0 + timedelta(hours=1, minutes=1))

    import features as F

    def fake_coin_features(df, btc, with_labels=False):
        n = len(df)
        out = {f: np.full(n, 0.5) for f in bot.MODEL.features if f not in F.XS_FEATURES}
        out['atr'] = np.full(n, 1.0)
        out['time'] = df.time.to_numpy()
        # every xs_* base column is NaN -> cross_sectional_vs_reference/cross_sectional produce
        # NaN xs_* columns -> X.empty after dropping any-NaN rows on MODEL.features.
        for c in F.XS_BASE_COLS:
            out[c] = np.full(n, np.nan)
        return pd.DataFrame(out)
    monkeypatch.setattr(bot.F, 'coin_features', fake_coin_features)
    bot.STATE['open'] = []
    bot.STATE['closed'] = []

    bot.run_cycle()  # must not raise

    assert bot.STATE['open'] == []
