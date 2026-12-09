"""QA Q2: /stop_all (plain and extended) reports a close only when it really succeeded; failures are listed; close_reason only on success."""
import execution
from test_execution import _signal


def _sig(sid, sym):
    s = _signal(entry=100.0, atr=2.0)
    s['id'], s['futures'], s['symbol'] = sid, sym, sym
    s['live_status'] = 'open'
    return s


def _run(monkeypatch, fn, outcomes):
    a, b = _sig('A-1', 'AUSDT'), _sig('B-1', 'BUSDT')
    st = {'open': [a, b], 'closed': []}
    monkeypatch.setattr(execution, '_close_flat_then_cancel', lambda sig, fsym, cid, ctx, alert=True: outcomes[fsym])
    monkeypatch.setattr(execution, '_post_panic_reconcile', lambda *a, **k: None)
    monkeypatch.setattr(execution._LIVE_CTX.be, 'position_risk', lambda symbol=None: [], raising=False)
    return a, b, fn(st, execution._LIVE_CTX)


def test_plain_panic_lists_only_real_closes_and_labels_only_those(monkeypatch):
    a, b, res = _run(monkeypatch, execution.panic, {'AUSDT': True, 'BUSDT': False})
    assert list(res) == ['AUSDT'] and res.failed == ['BUSDT']
    assert a.get('live_close_reason') == 'panic' and b.get('live_close_reason') is None
    assert any('BUSDT' in line for line in execution.panic_report_lines(res))


def test_extended_panic_close_reason_only_on_success(monkeypatch):
    a, b, res = _run(monkeypatch, execution.panic_extended, {'AUSDT': False, 'BUSDT': True})
    assert list(res) == ['BUSDT'] and res.failed == ['AUSDT']
    assert a.get('live_close_reason') is None and b.get('live_close_reason') == 'panic'


def test_all_failed_reports_nothing_closed(monkeypatch):
    _, _, res = _run(monkeypatch, execution.panic, {'AUSDT': False, 'BUSDT': False})
    assert list(res) == [] and sorted(res.failed) == ['AUSDT', 'BUSDT']
