"""A12: a manual close of a 1000x contract computes R on the spot scale (MANUAL_CLOSE_SPOT_SCALE, default ON) + the /repair_user_r dry-run/apply."""
from datetime import datetime

import pytest

import bot
import config
import journal
import telegram
import trades


def _sig(scale=1000, entry=0.0033264, risk=0.0001, fut=None, **kw):
    s = trades.new_signal('PEPEUSDT', 'PEPE', 1e-7, 'LONG', datetime(2026, 1, 1), entry, entry * 0.01, 0.5, '1000PEPEUSDT', price_scale=scale)
    s['entry'], s['sl'] = entry, entry - risk
    s['tp'] = [entry + risk, entry + 2 * risk, entry + 3 * risk]
    if fut:
        s['entry_fut'] = fut
    s['user_status'] = 'taken'
    s.update(kw)
    return s


def test_default_is_on():
    assert config.MANUAL_CLOSE_SPOT_SCALE is True


def test_spot_price_is_the_inverse_of_display_price():
    for s in (_sig(), _sig(fut=3.3300)):
        for p in (0.0030, 0.0033264, 0.0040):
            assert trades.spot_price(s, trades.display_price(s, p)) == pytest.approx(p)
    ordinary = _sig(scale=1)
    assert trades.spot_price(ordinary, 1.23) == 1.23 and trades.spot_price(_sig(), None) is None


def test_manual_close_of_a_1000x_symbol_gives_a_sane_r():
    s = _sig()                                                     # entry 0.0033264 (spot), stop 1e-4 below -> a +0.5R exit is spot 0.0033764 = futures 3.3764
    r = trades.manual_close(s, 3.3764, 'manual')
    assert r == pytest.approx(0.5, abs=1e-6) and s['user_R'] == r and s['user_exit_price'] == pytest.approx(0.0033764)


def test_manual_close_with_the_futures_anchor():
    s = _sig(fut=3.3300)                                           # futures entry 3.33: +0.5R = spot 0.0033764 = futures 3.33*(0.0033764/0.0033264)
    r = trades.manual_close(s, 3.3300 * (0.0033764 / 0.0033264), 'manual')
    assert r == pytest.approx(0.5, abs=1e-6)


def test_the_old_behaviour_returns_with_the_flag_off(monkeypatch):
    monkeypatch.setattr(config, 'MANUAL_CLOSE_SPOT_SCALE', False)
    s = _sig()
    r = trades.manual_close(s, 3.3764, 'manual')
    assert r > 1000 and s['user_exit_price'] == 3.3764            # the rollback is exactly the previous (wrong) maths


def test_an_ordinary_symbol_is_unchanged():
    s = _sig(scale=1, entry=100.0, risk=2.0)
    assert trades.manual_close(s, 101.0, 'manual') == pytest.approx(0.5) and s['user_exit_price'] == 101.0


def test_the_close_command_stores_a_sane_r_end_to_end(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t) or 1)
    monkeypatch.setattr(telegram, 'edit_message', lambda *a, **k: True)
    monkeypatch.setattr(bot, '_position_price', lambda sig: 3.3764)
    monkeypatch.setattr(bot, '_safe_save', lambda: True)
    s = _sig()
    bot.STATE['open'], bot.STATE['closed'] = [s], []
    bot.handle_message({'text': '/close 1000PEPEUSDT', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert s['user_status'] == 'closed' and s['user_R'] == pytest.approx(0.5, abs=1e-6)
    assert any('+0.50R' in t and '3.3764' in t for t in sent)       # the message still shows the FUTURES price the user knows


# ------------------------------------------------------------------ repair
def _bad(fut_px=3.3764, **kw):
    """A record as the old code left it: futures-scale exit price, R computed against the spot entry."""
    s = _sig(user_status='closed', user_exit_reason='manual', user_exit_price=fut_px, user_closed_at='2026-11-20T10:00:00', **kw)
    s['user_R'] = trades.user_close_r(s, fut_px)
    return s


def test_repair_dry_run_lists_and_changes_nothing_then_apply_fixes_once():
    bad, fine, ordinary = _bad(), _sig(user_status='closed', user_R=0.4, user_exit_price=0.00334), _sig(scale=1, entry=100.0, risk=2.0, user_status='closed', user_R=50.0, user_exit_price=200.0)
    assert abs(bad['user_R']) > 20
    st = {'open': [], 'closed': [bad, fine, ordinary]}
    before = bad['user_R']
    rep = journal.repair_user_r(st)
    assert [r['id'] for r in rep['rows']] == [bad['id']] and not rep['applied'] and bad['user_R'] == before and 'user_R_repaired_at' not in bad
    assert 'apply' in journal.repair_user_r_text(rep)
    rep = journal.repair_user_r(st, apply=True)
    assert bad['user_R'] == pytest.approx(0.5, abs=1e-6) and bad['user_R_before_repair'] == before and bad['user_exit_price_before_repair'] == 3.3764 and bad['user_exit_price'] == pytest.approx(0.0033764)
    assert fine['user_R'] == 0.4 and ordinary['user_R'] == 50.0                      # never touched
    assert journal.repair_user_r(st, apply=True)['rows'] == []                         # a second run is a no-op


def test_repair_skips_what_it_cannot_prove():
    from_binance = _bad(real_pnl_source='binance')
    hopeless = _sig(user_status='closed', user_R=500.0, user_exit_price=0.0033264 * 1e6, user_exit_reason='manual')           # still absurd after the conversion
    st = {'open': [], 'closed': [from_binance, hopeless]}
    rep = journal.repair_user_r(st, apply=True)
    assert rep['rows'] == [] and len(rep['skipped']) == 2 and from_binance['user_R'] > 20 and hopeless['user_R'] == 500.0


def test_repair_command_is_dry_run_by_default(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda t, *a, **k: sent.append(t) or 1)
    monkeypatch.setattr(telegram, 'send_long', lambda t, *a, **k: sent.append(t) or [1])
    monkeypatch.setattr(bot, '_safe_save', lambda: True)
    bad = _bad()
    bot.STATE['open'], bot.STATE['closed'] = [], [bad]
    before = bad['user_R']
    bot.handle_message({'text': '/repair_user_r', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert bad['user_R'] == before and 'للتنفيذ' in sent[-1]
    bot.handle_message({'text': '/repair_user_r apply', 'from': {'id': 555}, 'chat': {'id': 555}})
    assert bad['user_R'] == pytest.approx(0.5, abs=1e-6)


def test_a_stored_exit_price_that_is_not_futures_scale_is_not_repaired():
    s = _sig(user_status='closed', user_exit_reason='manual', user_exit_price=0.0033764, user_R=-30.0)       # already a spot-scale price: converting it again would be wrong
    rep = journal.repair_user_r({'open': [], 'closed': [s]}, apply=True)
    assert rep['rows'] == [] and rep['skipped'][0]['why'].startswith('stored exit price') and s['user_R'] == -30.0


def test_a_real_matched_manual_row_shows_entry_and_exit_on_the_same_scale():
    s = _sig(user_status='closed', user_exit_reason='manual', user_exit_price=0.0033764, user_R=0.5, user_closed_at='2026-11-20T10:00:00', user_taken_at='2026-11-20T09:00:00')
    s['real_entry_price'] = 3.33
    row = journal._manual_row(s)
    assert row['entry'] == 3.33 and row['avg_exit'] == pytest.approx(3.3764)
