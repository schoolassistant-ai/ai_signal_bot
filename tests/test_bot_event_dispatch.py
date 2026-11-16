"""T0.5b - incident LTCUSDT-2026111315 (live, 2026-11-13): bot.py fed bot-layer events (sl/tp3/time) ONLY to the testnet engine
(execution.on_bot_event, default ctx), so the live position never got the T0.5 close and rode to its exchange SL; the signal,
bot-layer closed, moved to STATE['closed'], /status listed only STATE['open'] (position invisible) while the position still
counted toward MAX_OPEN_LIVE; nothing alerted. Covers: (1) both engines get every event, each in its own try/except, live
first; (2) /status uses _tracked_open; (3) a real position keeps the signal in STATE['open']; (4) hidden-position alerts."""
import ast
import glob
import os

import pytest

import binance_execution as be
import bot
import execution
import telegram
import trades
from test_entry_race import _signal, _setup  # noqa: F401  (autouse fixture + signal builder)
from test_sl_never_cancelled import Book, _open

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = [p for p in glob.glob(os.path.join(ROOT, '*.py'))]


# ------------------------------------------------------------------ (1)/(6) dispatch
def test_dispatch_feeds_both_engines_live_first(monkeypatch):
    calls = []
    monkeypatch.setattr(execution, 'live_on_bot_event', lambda st, sig, ev: calls.append(('live', ev['kind'])))
    monkeypatch.setattr(execution, 'on_bot_event', lambda st, sig, ev: calls.append(('testnet', ev['kind'])))
    bot._dispatch_bot_event({'id': 'X', 'symbol': 'XUSDT'}, {'kind': 'sl'})
    assert calls == [('live', 'sl'), ('testnet', 'sl')]


@pytest.mark.parametrize('broken', ['live', 'testnet'])
def test_one_engine_raising_never_skips_the_other(monkeypatch, broken):
    calls = []

    def mk(name):
        def f(st, sig, ev):
            if name == broken:
                raise RuntimeError('boom')
            calls.append(name)
        return f
    monkeypatch.setattr(execution, 'live_on_bot_event', mk('live'))
    monkeypatch.setattr(execution, 'on_bot_event', mk('testnet'))
    bot._dispatch_bot_event({'id': 'X', 'symbol': 'XUSDT'}, {'kind': 'tp3'})
    assert calls == [n for n in ('live', 'testnet') if n != broken]


def _calls(tree, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == attr]


def _funcs(tree):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def test_every_on_bot_event_call_site_goes_through_the_one_dispatcher():
    """Regression guard: no module may call an engine's on_bot_event directly - only _dispatch_bot_event, which calls BOTH."""
    for path in SOURCES:
        tree = ast.parse(open(path, encoding='utf-8').read())
        for fn in _funcs(tree):
            inner = {id(c) for f2 in _funcs(fn) if f2 is not fn for c in ast.walk(f2)}
            for attr in ('on_bot_event', 'live_on_bot_event'):
                for c in _calls(fn, attr):
                    if id(c) in inner:
                        continue
                    assert os.path.basename(path) == 'bot.py' and fn.name == '_dispatch_bot_event', (
                        f'{os.path.basename(path)}:{c.lineno} {fn.name} calls {attr} directly - use bot._dispatch_bot_event')
    tree = ast.parse(open(os.path.join(ROOT, 'bot.py'), encoding='utf-8').read())
    disp = next(f for f in _funcs(tree) if f.name == '_dispatch_bot_event')
    src = ast.unparse(disp)
    assert 'execution.on_bot_event' in src and 'execution.live_on_bot_event' in src


def test_every_producer_of_bot_events_dispatches_them():
    """Any bot.py function that runs trades.update (the producer of sl/tp/time events) must hand each event to the dispatcher."""
    tree = ast.parse(open(os.path.join(ROOT, 'bot.py'), encoding='utf-8').read())
    producers = [f for f in _funcs(tree) if _calls(f, 'update') and any(
        isinstance(c.func.value, ast.Name) and c.func.value.id == 'trades' for c in _calls(f, 'update'))]
    assert producers, 'trades.update is no longer called from bot.py: update this guard'
    for f in producers:
        assert any(isinstance(c.func, ast.Name) and c.func.id in ('_dispatch_bot_event', '_dispatch_collected_bot_events')
                   for c in ast.walk(f) if isinstance(c, ast.Call)), f.name


@pytest.mark.parametrize('kind', ['sl', 'tp3'])
def test_live_position_is_closed_on_a_bot_layer_exit_like_testnet(monkeypatch, kind):
    """The incident, end to end through the dispatcher: both engines hold a position, the bot layer exits, BOTH are flat."""
    live, tn = Book(monkeypatch, execution.live_be), Book(monkeypatch, be)
    sig = _open(execution._LIVE_CTX)
    sig['exec_status'], sig['exec_qty'], sig['exec_entry_price'] = 'open', 2.5, 100.0
    live.seed(sig['id'])
    tn.seed(sig['id'])
    monkeypatch.setitem(bot.STATE, 'open', [sig])
    bot._dispatch_bot_event(sig, {'kind': kind})
    assert live.position == 0 and tn.position == 0
    assert live.first('market') < min(i for i, c in enumerate(live.calls) if c[0].startswith('cancel'))     # close first, then cancel


def test_time_exit_also_closes_live(monkeypatch):
    live = Book(monkeypatch, execution.live_be)
    sig = _open(execution._LIVE_CTX)
    live.seed(sig['id'])
    monkeypatch.setitem(bot.STATE, 'open', [sig])
    bot._dispatch_bot_event(sig, {'kind': 'time'})
    assert live.position == 0


# ------------------------------------------------------------------ (3) retention
def test_exchange_active_keeps_a_bot_closed_signal_in_open():
    s = _signal()
    assert not bot._exchange_active(s)
    for field in ('live_status', 'exec_status'):
        for v, expect in (('open', True), ('entering', True), ('closed', False), ('error', False),
                          ('skipped_symbol_occupied', False), (None, False)):
            s2 = dict(s, **{field: v})
            assert bot._exchange_active(s2) is expect, (field, v)


# ------------------------------------------------------------------ (2) /status
def test_status_lists_a_live_position_whose_signal_sits_in_closed(monkeypatch):
    sig = _open(execution._LIVE_CTX)
    sig['remaining'] = 0                                         # bot layer closed it
    sig['user_status'] = 'closed'
    monkeypatch.setitem(bot.STATE, 'open', [])
    monkeypatch.setitem(bot.STATE, 'closed', [sig])
    monkeypatch.setattr(bot, '_open_positions_section', lambda header, sigs, p, ctx, now: f'{header} {p} {[s["id"] for s in sigs]}')
    monkeypatch.setattr(bot, '_liq_status_line', lambda: 'liq')
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t))
    bot.handle_message({'text': '/status'})
    assert sent and sig['id'] in sent[0] and 'مفيش صفقات مفتوحة' not in sent[0]


# ------------------------------------------------------------------ (4) hidden-position alerts
def _st(*sigs, closed=()):
    return {'open': list(sigs), 'closed': list(closed), 'manual_positions': []}


def _capture(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t))
    return sent


def test_healthy_open_position_raises_no_alert(monkeypatch):
    sent = _capture(monkeypatch)
    sig = _open(execution._LIVE_CTX)
    sig['live_seen_amt'] = 2.5
    assert execution.check_hidden_positions(_st(sig), execution._LIVE_CTX, scan_orphans=False) == [] and sent == []


def test_signal_in_closed_with_open_position_alerts_once_and_rearms(monkeypatch):
    sent = _capture(monkeypatch)
    sig = _open(execution._LIVE_CTX)
    sig['remaining'] = 0
    sig['live_seen_amt'] = 2.5
    st = _st(closed=[sig])
    keys = execution.check_hidden_positions(st, execution._LIVE_CTX, scan_orphans=False)
    assert set(keys) == {f'live:{sig["id"]}:hidden', f'live:{sig["id"]}:stuck'} and len(sent) == 2
    assert all('PEPEUSDT' in m and '🚨' in m for m in sent)
    assert execution.check_hidden_positions(st, execution._LIVE_CTX, scan_orphans=False) == [] and len(sent) == 2     # deduplicated
    sig['live_status'] = 'closed'                                                  # cleared ...
    execution.check_hidden_positions(st, execution._LIVE_CTX, scan_orphans=False)
    assert not st['hidden_alerts']
    sig['live_status'], sig['live_seen_amt'] = 'open', 1.0                          # ... and a new episode alerts again
    assert execution.check_hidden_positions(st, execution._LIVE_CTX, scan_orphans=False)


def test_bot_closed_but_position_still_open_alerts_even_when_listed_in_open(monkeypatch):
    sent = _capture(monkeypatch)
    sig = _open(execution._TESTNET_CTX)
    sig['remaining'] = 0
    sig['exec_seen_amt'] = 2.5
    keys = execution.check_hidden_positions(_st(sig), execution._TESTNET_CTX, scan_orphans=False)
    assert keys == [f'exec:{sig["id"]}:stuck'] and 'Testnet' in sent[0]


def test_closed_bot_layer_with_flat_position_is_silent(monkeypatch):
    sent = _capture(monkeypatch)
    sig = _open(execution._LIVE_CTX)
    sig['remaining'] = 0
    sig['live_seen_amt'] = 0.0
    assert execution.check_hidden_positions(_st(sig), execution._LIVE_CTX, scan_orphans=False) == [] and sent == []


def test_reconcile_runs_the_check_and_records_the_seen_amount(monkeypatch):
    book = Book(monkeypatch, execution.live_be)
    sent = book.msgs
    monkeypatch.setattr(execution.live_be, 'enabled', lambda: True)
    sig = _open(execution._LIVE_CTX)
    sig['remaining'] = 0                                    # bot layer closed, close never happened
    book.seed(sig['id'])
    st = _st(closed=[sig])
    monkeypatch.setattr(execution, 'recover_orphaned_entries', lambda st, ctx: None)
    monkeypatch.setattr(execution, '_ensure_protective_orders_present', lambda *a, **k: None)
    monkeypatch.setattr(execution, '_maybe_retry_overdue_48h_exit', lambda *a, **k: None)
    monkeypatch.setattr(execution, '_enforce_position_matches_signal', lambda *a, **k: False)
    execution.reconcile(st, execution._LIVE_CTX)
    assert sig['live_seen_amt'] == 2.5
    assert any('البوت اعتبر الصفقة مقفولة' in m for m in sent) and any('مش في قايمة /status' in m for m in sent)


class _OrphanBook:
    def __init__(self, monkeypatch, ctx, positions, ids, manual=()):
        self.rows = [{'symbol': s, 'position_amt': a} for s, a in positions]
        self.ids = ids
        mod = ctx.be
        monkeypatch.setattr(mod, 'enabled', lambda: True)
        monkeypatch.setattr(mod, 'position_risk', lambda symbol=None: list(self.rows))
        monkeypatch.setattr(mod, 'open_algo_orders', lambda sym: [{'clientAlgoId': i} for i in self.ids.get(sym, [])])
        monkeypatch.setattr(mod, 'open_orders', lambda sym: [])


def test_orphan_position_alerts_with_or_without_our_order_ids_but_manual_does_not(monkeypatch):
    """T0.13 (was '..._with_our_order_ids_alerts_but_manual_and_foreign_do_not'): the alert no longer needs bot-prefixed
    orders. LTC (own-prefix orders) AND ETH (only a foreign id) AND AVAX (no orders at all) alert; SOL (manual) does not."""
    sent = _capture(monkeypatch)
    ctx = execution._LIVE_CTX
    _OrphanBook(monkeypatch, ctx, [('LTCUSDT', 1.0), ('ETHUSDT', 2.0), ('SOLUSDT', 3.0), ('AVAXUSDT', 4.0)],
                {'LTCUSDT': ['LTCUSDT-2026111315-SL'], 'ETHUSDT': ['web_abcdef'], 'SOLUSDT': ['SOLUSDT-2026111315-SL']})
    st = _st()
    st['manual_positions'] = [{'symbol': 'SOLUSDT'}]
    keys = execution.check_hidden_positions(st, ctx, scan_orphans=True)
    assert keys == ['live:LTCUSDT:orphan', 'live:ETHUSDT:orphan', 'live:AVAXUSDT:orphan'] and len(sent) == 3
    assert execution.check_hidden_positions(st, ctx, scan_orphans=True) == []             # deduplicated
    execution.live_be.position_risk = lambda symbol=None: []                              # gone -> re-armed
    execution.check_hidden_positions(st, ctx, scan_orphans=True)
    assert not st['hidden_alerts']


def test_tracked_position_is_not_an_orphan(monkeypatch):
    sent = _capture(monkeypatch)
    ctx = execution._LIVE_CTX
    sig = _open(ctx)
    _OrphanBook(monkeypatch, ctx, [('PEPEUSDT', 2.5)], {'PEPEUSDT': [f'{sig["id"]}-SL']})
    sig['live_seen_amt'] = 2.5
    assert execution.check_hidden_positions(_st(sig), ctx, scan_orphans=True) == [] and sent == []


def test_orphan_alert_is_not_rearmed_by_a_failed_position_read(monkeypatch):
    sent = _capture(monkeypatch)
    ctx = execution._LIVE_CTX
    book = _OrphanBook(monkeypatch, ctx, [('LTCUSDT', 1.0)], {'LTCUSDT': ['LTCUSDT-2026111315-SL']})
    st = _st()
    assert execution.check_hidden_positions(st, ctx, scan_orphans=True) == ['live:LTCUSDT:orphan']

    def boom(symbol=None):
        raise RuntimeError('flaky')
    monkeypatch.setattr(ctx.be, 'position_risk', boom)       # T0.13: the orphan scan no longer reads orders; its only read is position_risk
    assert execution.check_hidden_positions(st, ctx, scan_orphans=True) == [] and len(sent) == 1
    assert 'live:LTCUSDT:orphan' in st['hidden_alerts']
