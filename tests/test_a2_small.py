"""Branch A2 (LOW): save() fsyncs before the rename; /flags lists every behaviour flag and a float env value is not reported as ignored."""
import os

import config
import trades


def test_save_fsyncs_the_tmp_file_before_the_rename(monkeypatch, tmp_path):
    monkeypatch.setattr(trades, 'PATH', str(tmp_path / 'state.json'))
    order = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, 'fsync', lambda fd: order.append('fsync') or real_fsync(fd))
    monkeypatch.setattr(os, 'replace', lambda a, b: order.append('replace') or real_replace(a, b))
    trades.save({'open': [], 'closed': []})
    assert order[0] == 'fsync' and order[-1] == 'replace' and (tmp_path / 'state.json').exists()


def test_feature_flags_are_complete_and_all_resolve():
    for n in ('RESUME_MODE_AFTER_PLANNED_RESTART', 'DAILY_LOSS_LIMIT_R', 'EQUITY_STOP_PCT', 'RESTORE_VIA_TELEGRAM'):
        assert n in config.FEATURE_FLAGS and hasattr(config, n)
    assert [n for n, _, _ in config.effective_flags()] == list(config.FEATURE_FLAGS)


def test_a_float_env_value_is_not_reported_as_ignored(monkeypatch):
    monkeypatch.setenv('DAILY_LOSS_LIMIT_R', '3')
    monkeypatch.setattr(config, 'DAILY_LOSS_LIMIT_R', 3.0)
    got = {n: s for n, _, s in config.effective_flags()}
    assert got['DAILY_LOSS_LIMIT_R'] == 'env'


# ---- F5: the close message is built only from closing fills that add up to the position ----
from datetime import datetime, timedelta  # noqa: E402

import execution  # noqa: E402
from test_execution import _setup, _signal  # noqa: E402,F401


def _f5_sig():
    s = _signal(symbol='AAAUSDT', base='AAA')
    e, sl, tp = trades._futures_anchor(s)
    dist = abs(e - sl)
    s['live_qty'], s['live_entry_price'] = 10.0, e
    s['live_closed_at'] = datetime(2026, 1, 1, 5, 0, 0).isoformat()
    return s, e, dist


def _fill(price, qty, t):
    return {'side': 'SELL', 'price': str(price), 'qty': str(qty), 'time': t}


def test_f5_a_missing_leg_is_awaited_then_the_summary_is_complete(monkeypatch):
    s, e, dist = _f5_sig()
    monkeypatch.setattr(execution.journal, '_start_of', lambda sig, p: datetime(2026, 1, 1, 0, 0, 0))
    reads, naps = [], []
    first = [_fill(e + 2 * dist, 5.0, 1_000)]                                       # only the TP2 half is visible at first
    full = first + [_fill(e + 3 * dist, 5.0, 90_000)]
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (reads.append(1), first if len(reads) == 1 else full)[1])
    monkeypatch.setattr(execution.time, 'sleep', lambda x: naps.append(x))
    txt = execution._record_exit(s, 'AAAUSDT', execution._LIVE_CTX)
    assert len(reads) == 2 and naps == [execution.EXIT_FILLS_RETRY_S]
    assert 'هدف 1 (نص، +2R)' in txt and 'هدف 2 (نص، +3R)' in txt and s['live_exit_reason'] == 'TP3' and 'live_exit_incomplete' not in s


def test_f5_legs_that_never_add_up_give_the_plain_message_not_a_guess(monkeypatch):
    s, e, dist = _f5_sig()
    monkeypatch.setattr(execution.journal, '_start_of', lambda sig, p: datetime(2026, 1, 1, 0, 0, 0))
    reads = []
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (reads.append(1), [_fill(e + 2 * dist, 5.0, 1_000)])[1])
    monkeypatch.setattr(execution.time, 'sleep', lambda x: None)
    assert execution._record_exit(s, 'AAAUSDT', execution._LIVE_CTX) == ''
    assert len(reads) == execution.EXIT_FILLS_ATTEMPTS and s['live_exit_incomplete'] is True and 'live_exit_reason' not in s


def test_f5_a_dust_remainder_and_a_complete_listing_cost_one_read(monkeypatch):
    s, e, dist = _f5_sig()
    monkeypatch.setattr(execution.journal, '_start_of', lambda sig, p: datetime(2026, 1, 1, 0, 0, 0))
    reads = []
    monkeypatch.setattr(execution.live_be, '_request', lambda *a, **k: (reads.append(1), [_fill(e + 2 * dist, 5.0, 1_000), _fill(e + 3 * dist, 4.9, 90_000)])[1])
    assert '+3R' in execution._record_exit(s, 'AAAUSDT', execution._LIVE_CTX) and len(reads) == 1      # 9.9 of 10 = within the 3 % tolerance
