"""PART 3: research-only data collection (predictions.csv, futures_hourly.csv,
liquidations_hourly.csv). Must never raise into the main loop, must write the right headers, and
the liquidation aggregator must sum long/short count+USD correctly. Pure module - no numba, no
network (futures/binance calls are monkeypatched)."""
import csv
import json
import os

import pandas as pd
import pytest

import research


@pytest.fixture(autouse=True)
def _tmp_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(research, 'DIR', str(tmp_path))
    monkeypatch.setattr(research, 'PREDICTIONS_CSV', str(tmp_path / 'predictions.csv'))
    monkeypatch.setattr(research, 'FUTURES_CSV', str(tmp_path / 'futures_hourly.csv'))
    monkeypatch.setattr(research, 'LIQUIDATIONS_CSV', str(tmp_path / 'liquidations_hourly.csv'))
    research._liq_agg.clear()
    yield
    research._liq_agg.clear()


def _read_csv(path):
    with open(path, newline='') as f:
        return list(csv.reader(f))


def _predictions_frame(rows):
    """rows: list of dicts with symbol/pL/pS/edge/side/atrp/ret24."""
    return pd.DataFrame(rows)


# ---------------- predictions.csv ----------------

def test_log_predictions_writes_header_once_and_all_rows():
    X = _predictions_frame([
        {'symbol': 'AUSDT', 'pL': 0.3, 'pS': -0.1, 'edge': 0.1, 'side': 'LONG', 'atrp': 0.02, 'ret24': 1.5},
        {'symbol': 'BUSDT', 'pL': 0.1, 'pS': -0.2, 'edge': 0.05, 'side': 'LONG', 'atrp': 0.01, 'ret24': -0.5},
    ])
    import datetime
    t = datetime.datetime(2026, 1, 1)
    research.log_predictions(X, 0.15, 0.2, {'AUSDT'}, t)
    research.log_predictions(X.iloc[[0]], 0.15, 0.2, set(), t + datetime.timedelta(hours=1))   # a later cycle (a re-run of the same one adds nothing, A61)

    rows = _read_csv(research.PREDICTIONS_CSV)
    assert rows[0] == research.PREDICTIONS_HEADER
    assert len(rows) == 1 + 2 + 1  # header + first call's 2 rows + second call's 1 row
    assert rows[1][-3] == 'yes'   # AUSDT was sent in the first call
    assert rows[2][-3] == 'no'    # BUSDT was not


def test_log_predictions_never_raises_on_malformed_input():
    bad_X = _predictions_frame([{'symbol': 'AUSDT'}])  # missing pL/pS/edge/side/atrp/ret24
    import datetime
    research.log_predictions(bad_X, 0.15, 0.2, set(), datetime.datetime(2026, 1, 1))  # must not raise
    assert not os.path.exists(research.PREDICTIONS_CSV)


# ---------------- _append_csv: refuses to append to a mismatched header, for every CSV ----------------

@pytest.mark.parametrize('header', [
    research.PREDICTIONS_HEADER, research.FUTURES_HEADER, research.LIQUIDATIONS_HEADER, research.CYCLES_HEADER])
def test_append_csv_refuses_when_the_existing_header_differs(tmp_path, caplog, header):
    """A column added to a *_HEADER list (like cycle_id was to PREDICTIONS_HEADER) must never
    silently misalign every row of a file that already exists with the OLD header - this is
    exactly the bug found in predictions.csv (see tools/migrate_predictions_csv.py)."""
    path = str(tmp_path / 'x.csv')
    old_header = header[:-1]  # one column short, like the real predictions.csv bug
    with open(path, 'w', newline='') as f:
        csv.writer(f).writerow(old_header)
        csv.writer(f).writerow(['x'] * len(old_header))
    with caplog.at_level('ERROR'):
        research._append_csv(path, header, [['y'] * len(header)])
    rows = _read_csv(path)
    assert len(rows) == 2  # nothing appended
    assert any('refusing to append' in r.message for r in caplog.records)


def test_append_csv_appends_normally_once_the_header_matches(tmp_path):
    path = str(tmp_path / 'x.csv')
    header = ['a', 'b']
    research._append_csv(path, header, [['1', '2']])
    research._append_csv(path, header, [['3', '4']])
    rows = _read_csv(path)
    assert rows == [header, ['1', '2'], ['3', '4']]


def test_append_csv_refuses_on_an_empty_existing_file(tmp_path, caplog):
    """An existing-but-empty file has no header at all to compare against - refuse rather than
    guess (and never raise)."""
    path = str(tmp_path / 'x.csv')
    open(path, 'w').close()  # exists, 0 bytes, no header line
    with caplog.at_level('ERROR'):
        research._append_csv(path, ['a', 'b'], [['1', '2']])  # must not raise
    rows = _read_csv(path)
    assert rows == []  # left exactly as it was
    assert any('refusing to append' in r.message for r in caplog.records)


def test_log_predictions_refuses_to_corrupt_an_old_format_file_end_to_end(caplog):
    """Reproduces the real incident end to end: an existing predictions.csv with the OLD
    (pre-cycle_id) 11-column header must never receive new 12-column rows under it."""
    with open(research.PREDICTIONS_CSV, 'w', newline='') as f:
        old_header = research.PREDICTIONS_HEADER[:1] + research.PREDICTIONS_HEADER[2:]  # no cycle_id
        csv.writer(f).writerow(old_header)
        csv.writer(f).writerow(['2026-01-01T00:00:00', 'AUSDT', '0.1', '-0.1', '0.05', '0.05', '0.05',
                                'LONG', 'no', '0.01', '0.0'])
    X = _predictions_frame([{'symbol': 'BUSDT', 'pL': 0.3, 'pS': -0.1, 'edge': 0.1, 'side': 'LONG',
                             'atrp': 0.02, 'ret24': 1.5}])
    import datetime
    with caplog.at_level('ERROR'):
        research.log_predictions(X, 0.15, 0.2, set(), datetime.datetime(2026, 1, 1), cycle_id='2026010100')

    rows = _read_csv(research.PREDICTIONS_CSV)
    assert len(rows) == 2  # still just the header + the one pre-existing row - BUSDT was never appended
    assert any('refusing to append' in r.message for r in caplog.records)


# ---------------- futures_hourly.csv ----------------

def test_log_futures_hourly_writes_rows_for_coins_with_futures(monkeypatch):
    import binance
    import datetime
    monkeypatch.setattr(binance, 'funding_rates', lambda: {'AUSDT': 0.0001})
    monkeypatch.setattr(binance, 'open_interest', lambda s: (1000.0, 50000.0))
    monkeypatch.setattr(binance, 'long_short_ratio', lambda s: 1.5)
    info = {'AUSDT': {'futures': 'AUSDT'}, 'BUSDT': {'futures': None}}  # BUSDT has no futures

    research.log_futures_hourly(['AUSDT', 'BUSDT'], info, datetime.datetime(2026, 1, 1))

    rows = _read_csv(research.FUTURES_CSV)
    assert rows[0] == research.FUTURES_HEADER
    assert len(rows) == 2  # header + AUSDT only
    assert rows[1][1] == 'AUSDT'


def test_log_futures_hourly_never_raises_when_futures_api_is_down(monkeypatch):
    import binance
    import datetime

    def boom(*a, **k):
        raise RuntimeError('futures API down')
    monkeypatch.setattr(binance, 'funding_rates', boom)
    monkeypatch.setattr(binance, 'open_interest', boom)
    monkeypatch.setattr(binance, 'long_short_ratio', boom)
    info = {'AUSDT': {'futures': 'AUSDT'}}

    research.log_futures_hourly(['AUSDT'], info, datetime.datetime(2026, 1, 1))  # must not raise

    rows = _read_csv(research.FUTURES_CSV)
    assert rows[0] == research.FUTURES_HEADER
    assert rows[1][1] == 'AUSDT'
    assert rows[1][2] == ''  # open_interest failed -> blank, not a crash
    assert rows[1][4] == ''  # funding_rates failed -> blank


def test_log_futures_hourly_skips_coins_with_no_futures_symbol():
    import datetime
    info = {'BUSDT': {'futures': None}}
    research.log_futures_hourly(['BUSDT'], info, datetime.datetime(2026, 1, 1))
    assert not os.path.exists(research.FUTURES_CSV)


# ---------------- liquidations websocket aggregation ----------------

def _liq_msg(symbol, side, qty, price):
    return json.dumps({'e': 'forceOrder', 'o': {'s': symbol, 'S': side, 'q': str(qty), 'ap': str(price)}})


def test_liquidation_aggregator_sums_long_and_short_correctly():
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))   # long liq: $20
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 5, 2.0))    # long liq: $10
    research.handle_liquidation_message(_liq_msg('AUSDT', 'BUY', 1, 100.0))   # short liq: $100
    research.handle_liquidation_message(_liq_msg('BUSDT', 'BUY', 2, 50.0))    # short liq: $100 (other symbol)

    agg = research._liq_agg
    assert agg['AUSDT']['long_count'] == 2
    assert abs(agg['AUSDT']['long_usd'] - 30.0) < 1e-9
    assert agg['AUSDT']['short_count'] == 1
    assert abs(agg['AUSDT']['short_usd'] - 100.0) < 1e-9
    assert agg['BUSDT']['short_count'] == 1
    assert abs(agg['BUSDT']['short_usd'] - 100.0) < 1e-9


def test_liquidation_handler_never_raises_on_malformed_message():
    research.handle_liquidation_message('not json at all')
    research.handle_liquidation_message(json.dumps({'o': {'s': 'AUSDT'}}))  # missing side
    research.handle_liquidation_message(json.dumps({}))


def test_flush_liquidations_writes_and_resets_aggregator():
    import datetime
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    research.flush_liquidations_hourly(datetime.datetime(2026, 1, 1))

    rows = _read_csv(research.LIQUIDATIONS_CSV)
    assert rows[0] == research.LIQUIDATIONS_HEADER
    assert rows[1][1] == 'AUSDT'
    assert rows[1][2] == '1'   # long_count
    assert research._liq_agg == {}  # reset after flush

    research.flush_liquidations_hourly(datetime.datetime(2026, 1, 1, 1))  # nothing new since reset
    rows_after = _read_csv(research.LIQUIDATIONS_CSV)
    assert len(rows_after) == len(rows)  # no extra rows appended


def test_flush_liquidations_never_raises_on_write_failure(monkeypatch):
    import datetime
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    monkeypatch.setattr(research, '_append_csv', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    research.flush_liquidations_hourly(datetime.datetime(2026, 1, 1))  # must not raise


# ---------------- AUDIT v3 / Layer 10: the liquidation stream must use a LIVE gateway path ----------------

def test_liq_minutes_since_last_message_is_none_before_any_message_ever_arrives():
    research._liq_last_message_at['t'] = None
    assert research.liq_minutes_since_last_message() is None


def test_handle_liquidation_message_marks_received_even_for_a_malformed_message():
    """The transport-level signal must fire regardless of whether the payload parses - that's
    exactly what proves frames are actually arriving at all (the real incident: the socket
    reported 'connected' for months while delivering nothing)."""
    research._liq_last_message_at['t'] = None
    research.handle_liquidation_message('not valid json at all {{{')
    assert research.liq_minutes_since_last_message() is not None
    assert research.liq_minutes_since_last_message() < 0.01


def test_handle_liquidation_message_marks_received_for_a_well_formed_message():
    research._liq_last_message_at['t'] = None
    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))
    assert research.liq_minutes_since_last_message() is not None


def test_check_liq_staleness_warns_once_after_the_threshold_and_resets_on_a_new_message(caplog):
    import time as time_mod
    research._liq_last_message_at['t'] = time_mod.time() - (research.LIQ_STALE_THRESHOLD_SECONDS + 1)
    research._liq_stale_warned['v'] = False

    with caplog.at_level('WARNING'):
        research._check_liq_staleness()
        research._check_liq_staleness()  # a second check right after must NOT warn again

    warnings = [r for r in caplog.records if 'no messages received' in r.message]
    assert len(warnings) == 1

    research.handle_liquidation_message(_liq_msg('AUSDT', 'SELL', 10, 2.0))  # a fresh message arrives
    assert research._liq_stale_warned['v'] is False  # the warning flag is cleared


def test_check_liq_staleness_does_not_warn_before_the_threshold():
    import time as time_mod
    research._liq_last_message_at['t'] = time_mod.time()  # just now
    research._liq_stale_warned['v'] = False
    research._check_liq_staleness()
    assert research._liq_stale_warned['v'] is False


def test_check_liq_staleness_is_a_noop_before_any_message_has_ever_arrived():
    """Startup grace: no message yet (e.g. right after a fresh deploy) must never be treated as
    'stale' - there's nothing to compare against."""
    research._liq_last_message_at['t'] = None
    research._liq_stale_warned['v'] = False
    research._check_liq_staleness()  # must not raise, must not warn
    assert research._liq_stale_warned['v'] is False


def test_liquidation_ws_url_uses_the_market_gateway_not_the_decommissioned_legacy_path():
    """Confirmed dead in production: the legacy bare /ws/!forceOrder@arr path still completes the
    WS handshake ('connected' logs every time) but silently delivers nothing - !forceOrder@arr is
    a MARKET-category stream, and only /public-category connections still flow over the legacy
    path after Binance's 2026-04-23 gateway-split cutoff. liquidations_hourly.csv had never been
    created at all despite the stream reporting itself connected the whole time."""
    assert research.WS_URL.startswith('wss://fstream.binance.com/market/ws/')
    assert research.WS_URL != 'wss://fstream.binance.com/ws/!forceOrder@arr'
    assert '!forceOrder@arr' in research.WS_URL


# ---------------- /research status text ----------------

def test_status_text_reports_no_data_before_anything_logged():
    text = research.status_text()
    assert 'لسه مفيش' in text


def test_status_text_reports_row_counts_after_logging():
    import datetime
    X = _predictions_frame([{'symbol': 'AUSDT', 'pL': 0.3, 'pS': -0.1, 'edge': 0.1, 'side': 'LONG',
                            'atrp': 0.02, 'ret24': 1.5}])
    research.log_predictions(X, 0.15, 0.2, set(), datetime.datetime(2026, 1, 1))
    text = research.status_text()
    assert 'predictions: 1' in text or '1 صف' in text
