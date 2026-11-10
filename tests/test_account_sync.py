"""account_sync.py: reconciles real Binance futures positions against the bot's own signals.
No real network access - every test mocks binance_account's functions directly (position_risk,
balance, pnl_since, position_mode, listen_key_*). Telegram is always DRY_RUN (conftest.py)."""
import json
from datetime import datetime, timedelta

import pytest

import account_sync
import binance_account as ba
import config
import journal
import trades


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', 'test-key')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', 'test-secret')


def _signal(symbol='PEPEUSDT', base='PEPE', side='LONG', futures='1000PEPEUSDT', status='pending',
           entry_deadline_hours_ago=None):
    t0 = datetime(2026, 1, 1, 0, 0, 0)
    sig = trades.new_signal(symbol, base, 0.0000001, side, t0, 0.018, 0.0005, 0.5, futures, price_scale=1000)
    sig['user_status'] = status
    sig['message_text'] = 'ORIGINAL'
    sig['message_id'] = 42
    if entry_deadline_hours_ago is not None:
        sig['entry_deadline'] = (trades.utcnow() - timedelta(hours=entry_deadline_hours_ago)).isoformat()
    return sig


def _position(symbol='1000PEPEUSDT', amt=500.0, entry=0.02, mark=0.021, liq=0.015, lev=10, margin='isolated', pnl=5.0):
    return {'symbol': symbol, 'position_side': 'LONG' if amt > 0 else 'SHORT', 'position_amt': amt,
            'entry_price': entry, 'mark_price': mark, 'liquidation_price': liq, 'leverage': lev,
            'margin_type': margin, 'unrealized_pnl': pnl, 'update_time': 1}


# ---------------- feature 3: auto-take ----------------

def test_a_matching_pending_signal_is_auto_marked_taken(monkeypatch):
    sig = _signal(status='pending')
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken'
    assert sig['real_entry_price'] == 0.02
    assert sig['real_qty'] == 500.0
    assert st['binance_matched'] == {'1000PEPEUSDT|LONG': sig['id']}
    assert 'اتسجلت تلقائياً من Binance' in sig['message_text']


def test_1000x_symbol_match_uses_either_the_futures_or_base_token(monkeypatch):
    """A position on 1000PEPEUSDT must match a signal whose base is PEPE even though the position
    symbol itself carries the 1000x prefix."""
    sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', status='pending')
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(symbol='1000PEPEUSDT')])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken'


def test_opposite_side_position_does_not_match(monkeypatch):
    sig = _signal(side='LONG', status='pending')
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(amt=-500.0)])  # SHORT position
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'pending'
    assert st['manual_positions'] and st['manual_positions'][0]['symbol'] == '1000PEPEUSDT'


def test_expired_signal_within_grace_window_is_still_matched(monkeypatch):
    monkeypatch.setattr(config, 'MATCH_WINDOW_EXTRA_HOURS', 1.0)
    sig = _signal(status='expired', entry_deadline_hours_ago=0.5)
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken'


def test_expired_signal_past_grace_window_is_not_matched_and_becomes_manual(monkeypatch):
    monkeypatch.setattr(config, 'MATCH_WINDOW_EXTRA_HOURS', 1.0)
    sig = _signal(status='expired', entry_deadline_hours_ago=5.0)
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'expired'
    assert st['manual_positions'][0]['symbol'] == '1000PEPEUSDT'


def test_a_manually_taken_signal_is_never_touched_by_auto_take(monkeypatch):
    """Once the user has pressed 'take' themselves, the signal is no longer 'pending' - sync()
    must leave it completely alone even if a matching live position exists."""
    sig = _signal(status='taken')
    sig['real_entry_price'] = None  # sentinel: must stay unset
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert sig['real_entry_price'] is None
    assert st.get('binance_matched', {}) == {}


def test_oldest_eligible_signal_is_matched_first_when_several_qualify(monkeypatch):
    older = _signal(status='pending')
    older['signal_time'] = datetime(2025, 12, 1).isoformat()
    older['id'] = 'older'
    newer = _signal(status='pending')
    newer['signal_time'] = datetime(2026, 1, 1).isoformat()
    newer['id'] = 'newer'
    st = {'open': [newer, older], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(older) == 'taken'
    assert trades.status(newer) == 'pending'


# ---------------- feature 4: auto-close (full + partial) ----------------

def test_full_close_pulls_real_income_and_computes_real_r(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 1000.0)
    monkeypatch.setattr(config, 'RISK_PCT', 1.0)  # risk_usd = 10.0
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    sig['real_entry_price'] = 0.02
    sig['real_qty'] = 500.0
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}
    # first sync: position still open
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    account_sync.sync(st)
    assert trades.status(sig) == 'taken'
    # second sync: position gone -> fully closed
    monkeypatch.setattr(ba, 'position_risk', lambda: [])
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (25.0, True))
    account_sync.sync(st)

    assert trades.status(sig) == 'closed'
    assert sig['user_exit_reason'] == 'binance'
    assert sig['real_pnl_usdt'] == 25.0
    assert sig['user_R'] == pytest.approx(2.5)  # 25.0 / 10.0 risk_usd
    assert '1000PEPEUSDT' not in st['binance_matched']
    assert 'قفلت على Binance' in sig['message_text']


def test_income_fetch_failure_still_closes_with_a_fallback_r(monkeypatch):
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    sig['last_known_close'] = 0.021
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [])
    # _real_pnl_window itself never raises on a fetch failure (see journal.py) - it returns None,
    # which is exactly the "pending" signal this test exercises.
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (None, False))
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)  # must not raise

    assert trades.status(sig) == 'closed'
    assert sig['real_pnl_usdt'] is None
    assert sig['user_R'] is not None


def test_a_signal_already_closed_manually_is_not_reprocessed_when_the_position_disappears(monkeypatch):
    """The user pressed the manual close button before sync() noticed the real position was
    gone - sync() must leave the already-closed signal completely alone (no double R, no
    overwritten message)."""
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    r = trades.manual_close(sig, 0.025, 'manual')
    sig['message_text'] = 'MANUALLY CLOSED TEXT'
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [])
    monkeypatch.setattr(journal, '_real_pnl_window', lambda *a, **k: (999.0, True))
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert sig['user_exit_reason'] == 'manual'
    assert sig['user_R'] == r
    assert sig['message_text'] == 'MANUALLY CLOSED TEXT'


def test_partial_close_at_roughly_half_size_is_noted_but_does_not_close_the_signal(monkeypatch):
    sig = _signal(status='taken')
    sig['real_qty'] = 500.0
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(amt=240.0)])  # 48% of original
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken'  # still open
    assert sig['real_tp2_seen'] is True
    assert sig['real_qty'] == 240.0
    assert 'TP2' in sig['message_text']


def test_partial_close_is_only_noted_once(monkeypatch):
    sig = _signal(status='taken')
    sig['real_qty'] = 500.0
    sig['real_tp2_seen'] = True  # already noted on a previous sync
    sig['message_text'] = 'UNCHANGED'
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(amt=240.0)])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert sig['message_text'] == 'UNCHANGED'


# ---------------- Layer 4: Hedge Mode - two positions on the SAME symbol ----------------

def test_hedge_mode_long_and_short_on_the_same_symbol_are_both_tracked_independently(monkeypatch):
    """AUDIT v3 / Layer 4: in Hedge Mode, Binance reports a LONG and a SHORT position on the same
    symbol as two separate rows. Keying position tracking by bare symbol alone collapses them
    into one - whichever row wins the dict overwrite silently erases the other from auto-take,
    auto-close and the manual-positions list."""
    long_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='LONG', status='pending')
    short_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='SHORT', status='pending')
    long_sig['id'] = 'long-sig'
    short_sig['id'] = 'short-sig'
    st = {'open': [long_sig, short_sig], 'closed': []}
    long_pos = _position(symbol='1000PEPEUSDT', amt=500.0)
    short_pos = _position(symbol='1000PEPEUSDT', amt=-300.0)
    monkeypatch.setattr(ba, 'position_risk', lambda: [long_pos, short_pos])
    monkeypatch.setattr(ba, 'position_mode', lambda: True)

    account_sync.sync(st)

    assert trades.status(long_sig) == 'taken', 'the LONG side must be auto-taken'
    assert trades.status(short_sig) == 'taken', 'the SHORT side must ALSO be auto-taken, independently'
    assert len(st['binance_matched']) == 2, 'both positions must be tracked - one must not overwrite the other'
    assert st.get('manual_positions', []) == []


def test_hedge_mode_closing_one_side_does_not_affect_the_other(monkeypatch):
    long_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='LONG', status='taken')
    short_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='SHORT', status='taken')
    long_sig['id'] = 'long-sig'
    short_sig['id'] = 'short-sig'
    long_sig['user_taken_at'] = trades.utcnow().isoformat()
    short_sig['user_taken_at'] = trades.utcnow().isoformat()
    long_pos = _position(symbol='1000PEPEUSDT', amt=500.0)
    short_pos = _position(symbol='1000PEPEUSDT', amt=-300.0)
    st = {'open': [long_sig, short_sig], 'closed': [],
          'binance_matched': {'1000PEPEUSDT|LONG': 'long-sig', '1000PEPEUSDT|SHORT': 'short-sig'}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [long_pos, short_pos])
    monkeypatch.setattr(ba, 'position_mode', lambda: True)
    account_sync.sync(st)  # first pass: both still open, both already matched

    # second pass: only the SHORT side closes on Binance
    monkeypatch.setattr(ba, 'position_risk', lambda: [long_pos])
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (-10.0, True))
    account_sync.sync(st)

    assert trades.status(short_sig) == 'closed', 'the closed SHORT side must be finalized'
    assert trades.status(long_sig) == 'taken', 'the still-open LONG side on the same symbol must be untouched'


def test_old_bare_symbol_matched_key_is_migrated_without_a_false_close(monkeypatch):
    """Deploy safety: st['binance_matched'] persisted from before this fix used bare symbol keys.
    The first sync() after deploying must not mistake a still-open position for closed just
    because its key format changed - it has to recognize and migrate the old key first."""
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT': sig['id']}}  # pre-fix format
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])  # still open on Binance
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken', 'a still-open position must not be falsely closed on migration'
    assert st['binance_matched'] == {'1000PEPEUSDT|LONG': sig['id']}, 'the old key must be migrated to the new format'


# ---------------- feature 5: manual positions ----------------

def test_an_unmatched_position_is_listed_as_manual(monkeypatch):
    st = {'open': [], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position(symbol='ETHUSDT', amt=2.0)])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert len(st['manual_positions']) == 1
    assert st['manual_positions'][0]['symbol'] == 'ETHUSDT'


# ---------------- never affects the signal loop ----------------

def test_sync_is_a_noop_when_not_enabled(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    called = []
    monkeypatch.setattr(ba, 'position_risk', lambda: called.append(1))
    st = {'open': [], 'closed': []}

    account_sync.sync(st)  # must not raise, must not call position_risk

    assert called == []


def test_sync_survives_position_risk_api_failure(monkeypatch):
    monkeypatch.setattr(ba, 'position_risk', lambda: (_ for _ in ()).throw(RuntimeError('API down')))
    st = {'open': [_signal(status='pending')], 'closed': []}

    account_sync.sync(st)  # must not raise

    assert trades.status(st['open'][0]) == 'pending'  # untouched


def test_get_balance_for_sizing_falls_back_to_env_on_api_failure(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE_SOURCE', 'binance')
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 777.0)
    monkeypatch.setattr(ba, 'balance', lambda: (_ for _ in ()).throw(RuntimeError('API down')))

    bal, source = account_sync.get_balance_for_sizing()

    assert (bal, source) == (777.0, 'env')


def test_get_balance_for_sizing_uses_live_balance_when_configured(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE_SOURCE', 'binance')
    monkeypatch.setattr(ba, 'balance', lambda: {'wallet_balance': 1234.0, 'available_balance': 1000.0,
                                                'unrealized_pnl': 0.0})

    bal, source = account_sync.get_balance_for_sizing()

    assert (bal, source) == (1234.0, 'binance')


def test_get_balance_for_sizing_uses_env_when_source_is_env(monkeypatch):
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE_SOURCE', 'env')
    monkeypatch.setattr(config, 'ACCOUNT_BALANCE', 555.0)
    called = []
    monkeypatch.setattr(ba, 'balance', lambda: called.append(1))

    bal, source = account_sync.get_balance_for_sizing()

    assert (bal, source) == (555.0, 'env')
    assert called == []


# ---------------- real-time stream (debounced trigger only) ----------------

def test_stream_event_triggers_a_sync(monkeypatch):
    calls = []
    monkeypatch.setattr(account_sync, 'sync', lambda st: calls.append(st))
    account_sync._last_stream_sync['t'] = 0.0
    st = {'open': []}

    account_sync.handle_user_stream_event(st, json.dumps({'e': 'ACCOUNT_UPDATE'}))

    assert calls == [st]


def test_stream_event_is_debounced(monkeypatch):
    calls = []
    monkeypatch.setattr(account_sync, 'sync', lambda st: calls.append(st))
    account_sync._last_stream_sync['t'] = 0.0
    st = {'open': []}

    account_sync.handle_user_stream_event(st, json.dumps({'e': 'ORDER_TRADE_UPDATE'}))
    account_sync.handle_user_stream_event(st, json.dumps({'e': 'ORDER_TRADE_UPDATE'}))

    assert len(calls) == 1


def test_malformed_stream_message_is_ignored(monkeypatch):
    calls = []
    monkeypatch.setattr(account_sync, 'sync', lambda st: calls.append(st))

    account_sync.handle_user_stream_event({}, 'not json at all {{{')
    account_sync.handle_user_stream_event({}, json.dumps({'e': 'SOMETHING_ELSE'}))

    assert calls == []


def test_sync_failure_inside_stream_handler_never_raises(monkeypatch):
    monkeypatch.setattr(account_sync, 'sync', lambda st: (_ for _ in ()).throw(RuntimeError('boom')))
    account_sync._last_stream_sync['t'] = 0.0

    account_sync.handle_user_stream_event({}, json.dumps({'e': 'ACCOUNT_UPDATE'}))  # must not raise


# ---------------- live key must be read-only (Layer 8) ----------------

def test_check_key_permissions_is_empty_for_a_correctly_read_only_key(monkeypatch):
    monkeypatch.setattr(ba, 'api_restrictions', lambda: {
        'enableReading': True, 'enableFixReadOnly': True, 'enableSpotAndMarginTrading': False,
        'enableWithdrawals': False, 'enableFutures': False, 'ipRestrict': False})
    assert account_sync.check_key_permissions() == []


def test_check_key_permissions_flags_any_risky_permission(monkeypatch):
    monkeypatch.setattr(ba, 'api_restrictions', lambda: {
        'enableReading': True, 'enableSpotAndMarginTrading': True, 'enableWithdrawals': True,
        'enableFutures': False})
    risky = account_sync.check_key_permissions()
    assert set(risky) == {'enableSpotAndMarginTrading', 'enableWithdrawals'}


def test_warn_if_live_key_is_not_read_only_sends_an_alert_when_risky(monkeypatch):
    monkeypatch.setattr(ba, 'api_restrictions', lambda: {'enableWithdrawals': True})
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    account_sync.warn_if_live_key_is_not_read_only()

    assert len(sent) == 1
    assert 'enableWithdrawals' in sent[0]


def test_warn_if_live_key_is_not_read_only_stays_silent_when_safe(monkeypatch):
    monkeypatch.setattr(ba, 'api_restrictions', lambda: {'enableReading': True})
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    account_sync.warn_if_live_key_is_not_read_only()

    assert sent == []


def test_warn_if_live_key_check_never_raises_on_api_failure(monkeypatch):
    monkeypatch.setattr(ba, 'api_restrictions', lambda: (_ for _ in ()).throw(RuntimeError('API down')))
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)

    account_sync.warn_if_live_key_is_not_read_only()  # must not raise

    assert len(sent) == 1  # still reports that the check itself failed


def test_warn_if_live_key_check_is_a_noop_when_not_enabled(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    called = []
    monkeypatch.setattr(ba, 'api_restrictions', lambda: called.append(1))

    account_sync.warn_if_live_key_is_not_read_only()

    assert called == []


# ---------------- /account text ----------------

def test_account_text_when_disabled(monkeypatch):
    monkeypatch.setattr(config, 'BINANCE_API_KEY', '')
    monkeypatch.setattr(config, 'BINANCE_API_SECRET', '')
    text = account_sync.account_text({'open': []})
    assert 'متوقفة' in text


def test_account_text_shows_balance_and_manual_positions(monkeypatch):
    monkeypatch.setattr(ba, 'balance', lambda: {'wallet_balance': 1000.0, 'available_balance': 900.0,
                                                 'unrealized_pnl': 10.0})
    st = {'open': [], 'manual_positions': [_position(symbol='ETHUSDT', amt=2.0)], 'binance_matched': {},
          'dual_side_position': False}

    text = account_sync.account_text(st)

    assert '1,000.00' in text or '1000.00' in text
    assert 'ETHUSDT' in text


# ---- item 3 of the XPLUSDT follow-up: /account's own "🤖 صفقات البوت" section ----

def test_sync_populates_live_bot_positions_for_account_text(monkeypatch):
    """sync() itself must expose the live-engine-owned positions it deliberately excludes from
    matched/manual_positions - otherwise they're invisible to /account entirely."""
    sig = _signal(symbol='XPLUSDT', base='XPL', futures='XPLUSDT', side='SHORT', status='taken')
    sig['live_status'] = 'open'
    st = {'open': [sig], 'closed': []}
    bot_pos = _position(symbol='XPLUSDT', amt=-396.0, entry=0.05176, pnl=3.21)
    monkeypatch.setattr(ba, 'position_risk', lambda: [bot_pos])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert len(st['live_bot_positions']) == 1 and st['live_bot_positions'][0]['symbol'] == 'XPLUSDT'
    assert st['manual_positions'] == [], 'a bot position must never also appear as manual'


def test_account_text_shows_bot_positions_in_their_own_section(monkeypatch):
    monkeypatch.setattr(ba, 'balance', lambda: {'wallet_balance': 1000.0, 'available_balance': 900.0,
                                                 'unrealized_pnl': 3.21})
    bot_pos = _position(symbol='XPLUSDT', amt=-396.0, entry=0.05176, pnl=3.21)
    st = {'open': [], 'manual_positions': [], 'live_bot_positions': [bot_pos], 'binance_matched': {},
          'dual_side_position': False}

    text = account_sync.account_text(st)

    assert 'صفقات البوت' in text and 'XPLUSDT' in text
    assert '396' in text  # qty shown
    assert '+3.21' in text  # the bot position's own unrealized PnL
    assert 'مفيش صفقات بوت' not in text


def test_account_text_shows_no_bot_positions_message_when_there_are_none(monkeypatch):
    monkeypatch.setattr(ba, 'balance', lambda: {'wallet_balance': 1000.0, 'available_balance': 900.0,
                                                 'unrealized_pnl': 0.0})
    st = {'open': [], 'manual_positions': [], 'live_bot_positions': [], 'binance_matched': {},
          'dual_side_position': False}

    text = account_sync.account_text(st)

    assert 'مفيش صفقات بوت حقيقية مفتوحة' in text


def test_account_text_unrealized_pnl_total_is_the_whole_account_figure_not_recomputed(monkeypatch):
    """The balance line's 'PnL غير محقق' must be the real, whole-account figure straight from
    Binance - already inclusive of bot positions - never something summed from the lists below
    it (which could silently drift if a position were missing from either list)."""
    monkeypatch.setattr(ba, 'balance', lambda: {'wallet_balance': 1000.0, 'available_balance': 900.0,
                                                 'unrealized_pnl': 99.99})
    bot_pos = _position(symbol='XPLUSDT', amt=-396.0, entry=0.05176, pnl=3.21)
    manual_pos = _position(symbol='ETHUSDT', amt=2.0, pnl=1.0)
    st = {'open': [], 'manual_positions': [manual_pos], 'live_bot_positions': [bot_pos],
          'binance_matched': {}, 'dual_side_position': False}

    text = account_sync.account_text(st)

    assert '99.99' in text  # the real account-wide figure, not 3.21+1.0=4.21


def test_account_text_handles_balance_fetch_failure_gracefully(monkeypatch):
    monkeypatch.setattr(ba, 'balance', lambda: (_ for _ in ()).throw(RuntimeError('down')))
    text = account_sync.account_text({'open': []})
    assert 'فشل جلب الرصيد' in text


# ---------------- real production bug: account_sync vs. the live execution engine on the SAME
# account (XPLUSDT, 2026-11-10) - sync()'s own heuristic matcher raced attribute_live_fill and
# produced a phantom Binance-close while the real position was still open. See account_sync.py's
# _live_engine_owned_symbols/_repair_phantom_binance_closes docstrings for the exact race. ------

def test_sync_never_auto_takes_a_symbol_the_live_engine_is_still_entering(monkeypatch):
    """The exact race: the live engine has already set live_status='entering' (done BEFORE the
    entry order is even placed) but attribute_live_fill hasn't run yet, so user_status is still
    'pending'. A stream-triggered sync() landing in this window must do nothing at all - no
    auto-take, no phantom manual listing - leaving attribute_live_fill as the sole authority."""
    sig = _signal(status='pending')
    sig['live_status'] = 'entering'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])  # the fill already landed on Binance
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'pending', 'sync() must not guess at a live-engine-owned symbol'
    assert st.get('binance_matched', {}) == {}
    assert st.get('manual_positions', []) == [], 'must not appear as a phantom manual position either'


def test_sync_never_auto_takes_a_symbol_the_live_engine_already_opened(monkeypatch):
    """Same race, slightly later: the entry has already filled (live_status='open') but
    attribute_live_fill still hasn't run on the main thread yet."""
    sig = _signal(status='pending')
    sig['live_status'] = 'open'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'pending'
    assert st.get('manual_positions', []) == []


def test_attribute_live_fill_still_works_normally_right_after_the_race_window(monkeypatch):
    """Once the main thread catches up and calls attribute_live_fill (the deterministic path),
    the signal must end up correctly 'taken' and matched - the gate above only blocks sync()'s
    OWN guesswork, never the real attribution call."""
    sig = _signal(status='pending')
    sig['live_status'] = 'open'
    sig['live_entry_price'] = 0.05176
    sig['live_qty'] = 396.0
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    account_sync.sync(st)  # races in first, must be a no-op (previous two tests)

    account_sync.attribute_live_fill(st, sig, '1000PEPEUSDT')

    assert trades.status(sig) == 'taken'
    assert sig['real_entry_price'] == 0.05176
    assert st['binance_matched'] == {'1000PEPEUSDT|BOTH': sig['id']}


def test_sync_never_closes_a_symbol_the_live_engine_still_holds_open(monkeypatch):
    """Even once matched (attribute_live_fill already ran), a sync() pass must never finalize a
    'Binance close' for a symbol the live engine still reports as entering/open - that decision
    belongs exclusively to the live engine's own real-close flow, which flips live_status to a
    terminal state FIRST, under the lock, before any slower finalization (see execution.py's
    comment on that status flip). Simulated here as a position that has (for whatever reason -
    a stale/incomplete read, in production) disappeared from this one position_risk() snapshot
    while live_status is still 'open'."""
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    sig['live_status'] = 'open'
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT|LONG': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [])  # position missing from THIS snapshot
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(sig) == 'taken', 'must not be falsely closed while the live engine still owns it'
    assert st['binance_matched'] == {'1000PEPEUSDT|LONG': sig['id']}, 'the match must be preserved, not popped'


def test_sync_resumes_normal_closing_once_the_live_engine_marks_the_position_closed(monkeypatch):
    """Once the live engine itself flips live_status to a terminal state (its own real close
    confirmed), sync() must resume its normal role and finalize the user layer with the real
    USDT result on the very next pass - this is the intended, correct continuation, not a bug."""
    sig = _signal(status='taken')
    sig['user_taken_at'] = trades.utcnow().isoformat()
    sig['live_status'] = 'closed'  # the live engine already confirmed the real close
    st = {'open': [sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT|LONG': sig['id']}}
    monkeypatch.setattr(ba, 'position_risk', lambda: [])  # genuinely gone now
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    monkeypatch.setattr(journal, '_real_pnl_window', lambda client, fsym, start_dt, end_dt, **k: (12.0, True))

    account_sync.sync(st)

    assert trades.status(sig) == 'closed'
    assert st['binance_matched'] == {}


def test_migration_a_phantom_binance_close_is_reverted_while_the_live_engine_still_owns_it(monkeypatch):
    """The exact production incident: an OLDER deployment's sync() raced attribute_live_fill,
    guessed wrong, and left the user layer permanently 'closed via Binance' at a provisional
    $0.00 while the real position was (and still is) open and fully managed by the live engine.
    The very next sync() pass after this fix deploys must self-heal it - without ever touching
    any live_*/exec_* field, and WITHOUT reopening it as a 'taken' (manual) trade - see
    account_sync._repair_phantom_binance_closes's own docstring for why 'taken' would be wrong
    too (it would double-count the eventual real close under both 🤖 and 👤)."""
    sig = _signal(status='closed')
    sig['user_exit_reason'] = 'binance'
    sig['user_exit_price'] = 0.05176
    sig['user_closed_at'] = trades.utcnow().isoformat()
    sig['real_pnl_usdt'] = 0.0
    sig['user_R'] = 0.0
    sig['live_status'] = 'open'  # the live engine never actually closed it
    sig['live_entry_price'] = 0.05176
    sig['live_qty'] = 396.0
    sig['message_text'] = 'ORIGINAL'
    st = {'open': [sig], 'closed': [], 'binance_matched': {}}
    sent = []
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: sent.append(text) or 1)
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])  # still open on Binance
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert sig['user_status'] == 'bot_live', 'the phantom close must be reverted to a NEUTRAL status, never taken'
    assert trades.status(sig) != 'taken', 'must never be claimed as a manual/taken trade'
    assert 'user_exit_reason' not in sig and 'user_exit_price' not in sig and 'user_closed_at' not in sig
    assert 'real_pnl_usdt' not in sig and 'user_R' not in sig
    assert sig['live_status'] == 'open' and sig['live_entry_price'] == 0.05176 and sig['live_qty'] == 396.0, \
        'live_* fields must never be touched by the repair'
    assert any('اتصحح' in t for t in sent), 'the repair must be reported, not silently applied'


def test_repaired_signal_is_never_an_auto_take_candidate_or_counted_as_manual_taken(monkeypatch):
    """A 'bot_live' signal must behave as fully inert to every status(sig)=='taken'-gated path in
    this module - real_open_count, auto-take candidacy - even once the owned-symbol gate itself
    is no longer the thing protecting it (e.g. a later sync() pass, belt-and-suspenders)."""
    sig = _signal(status='closed')
    sig['live_status'] = 'open'
    sig['user_status'] = 'bot_live'
    st = {'open': [sig], 'closed': []}

    assert account_sync.real_open_count(st) == 0, 'a bot_live signal must not inflate the legacy MAX_OPEN count'
    assert account_sync._candidate_signals(st, '1000PEPEUSDT', 'LONG') == [], \
        'must never be picked up again as an auto-take candidate'


def test_after_repair_the_live_engine_closing_it_produces_no_manual_close(monkeypatch):
    """Item 3 of the correction: once the live engine itself later closes a repaired position
    (live_status -> 'closed', its own real PnL fields set), account_sync must never produce a
    SECOND, manual close record - _finish_binance_close's own 'taken' guard makes this
    structural, not timing-dependent: a 'bot_live' signal can never re-enter 'taken'."""
    sig = _signal(status='closed')
    sig['user_exit_reason'] = 'binance'
    sig['real_pnl_usdt'] = 0.0
    sig['user_R'] = 0.0
    sig['live_status'] = 'open'
    sig['live_entry_price'] = 0.05176
    sig['live_qty'] = 396.0
    st = {'open': [sig], 'closed': [], 'binance_matched': {}}
    monkeypatch.setattr(account_sync.telegram, 'send', lambda text, reply_markup=None: 1)
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    account_sync.sync(st)  # repairs it: user_status -> 'bot_live'
    assert sig['user_status'] == 'bot_live'

    # the live engine itself later closes the real position for good
    sig['live_status'] = 'closed'
    sig['live_closed_at'] = trades.utcnow().isoformat()
    sig['live_realized_pnl_usdt'] = 12.34
    sig['live_realized_R'] = 1.1
    monkeypatch.setattr(ba, 'position_risk', lambda: [])  # genuinely gone now

    account_sync.sync(st)

    assert sig['user_status'] == 'bot_live', 'must never flip to taken/closed - no manual close path exists for it'
    assert 'user_closed_at' not in sig and sig.get('real_pnl_usdt') is None, \
        'no manual close record must ever be produced for a bot_live signal'


def test_a_manual_position_and_a_live_bot_position_on_different_symbols_are_each_attributed_correctly(monkeypatch):
    """Item 6, bullet 3: a manual position and a bot live position on DIFFERENT symbols at the
    same time must each be attributed correctly - the owned-symbol gate must only ever apply to
    the symbol the live engine actually owns, never bleed into an unrelated symbol."""
    bot_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='LONG', status='taken')
    bot_sig['user_taken_at'] = trades.utcnow().isoformat()
    bot_sig['live_status'] = 'open'
    st = {'open': [bot_sig], 'closed': [], 'binance_matched': {'1000PEPEUSDT|LONG': bot_sig['id']}}
    bot_pos = _position(symbol='1000PEPEUSDT', amt=500.0)
    manual_pos = _position(symbol='ETHUSDT', amt=2.0)
    monkeypatch.setattr(ba, 'position_risk', lambda: [bot_pos, manual_pos])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(bot_sig) == 'taken', 'the bot-owned symbol must be left exactly as-is'
    assert len(st['manual_positions']) == 1 and st['manual_positions'][0]['symbol'] == 'ETHUSDT', \
        'only the genuinely unmatched, different symbol must be listed as manual'


def test_stream_event_arriving_before_the_engine_records_the_fill_is_a_noop(monkeypatch):
    """Drives the race through its real entrypoint (handle_user_stream_event -> debounced sync())
    instead of calling sync() directly - the ORDER_TRADE_UPDATE push can reach this process before
    execution.py's own _fire_on_fill call (which runs AFTER the fill, before SL/TP placement)."""
    sig = _signal(status='pending')
    sig['live_status'] = 'entering'
    st = {'open': [sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)
    account_sync._last_stream_sync['t'] = 0.0

    account_sync.handle_user_stream_event(st, json.dumps({'e': 'ORDER_TRADE_UPDATE'}))

    assert trades.status(sig) == 'pending'
    assert st.get('manual_positions', []) == []


def test_an_older_stale_pending_signal_on_the_same_symbol_is_not_misattributed_during_the_race(monkeypatch):
    """Even with a DIFFERENT, genuinely-stale pending signal sitting on the exact same symbol+side
    (the pre-existing misattribution risk _try_auto_take's own docstring already warns about), the
    owned-symbol gate is keyed on the symbol itself, not on which signal happens to be the
    candidate - so it protects the real entering signal regardless of what else is pending."""
    stale_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='LONG', status='pending')
    stale_sig['id'] = 'stale-old-signal'
    entering_sig = _signal(symbol='PEPEUSDT', base='PEPE', futures='1000PEPEUSDT', side='LONG', status='pending')
    entering_sig['id'] = 'entering-new-signal'
    entering_sig['live_status'] = 'entering'
    st = {'open': [stale_sig, entering_sig], 'closed': []}
    monkeypatch.setattr(ba, 'position_risk', lambda: [_position()])
    monkeypatch.setattr(ba, 'position_mode', lambda: False)

    account_sync.sync(st)

    assert trades.status(stale_sig) == 'pending'
    assert trades.status(entering_sig) == 'pending'
    assert st.get('manual_positions', []) == []
