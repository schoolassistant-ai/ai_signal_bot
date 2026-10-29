"""/stats and /status text, for empty and non-empty states."""
from datetime import datetime, timedelta
import trades


def test_stats_text_empty():
    st = {'open': [], 'closed': []}
    txt = trades.stats_text(st)
    assert 'كل إشارات البوت' in txt
    assert 'مفيش' in txt or 'لسه' in txt


def test_user_stats_text_empty():
    st = {'open': [], 'closed': []}
    txt = trades.user_stats_text(st)
    assert 'صفقاتي' in txt
    assert 'مفيش' in txt or 'لسه' in txt


def test_stats_text_counts_all_closed_regardless_of_user_status():
    now = datetime.utcnow().isoformat()
    closed = [
        {'realized_R': 1.0, 'last_checked': now, 'user_status': 'skipped'},
        {'realized_R': -1.0, 'last_checked': now, 'user_status': 'expired'},
        {'realized_R': 2.5, 'last_checked': now, 'user_status': 'closed', 'user_R': 2.5},
    ]
    st = {'open': [], 'closed': closed}
    txt = trades.stats_text(st)
    assert 'صفقات: 3' in txt


def test_user_stats_text_only_counts_closed_with_user_r():
    now = datetime.utcnow().isoformat()
    closed = [
        {'realized_R': 1.0, 'last_checked': now, 'user_status': 'skipped'},          # not mine
        {'realized_R': -1.0, 'last_checked': now, 'user_status': 'expired'},          # not mine
        {'realized_R': 2.5, 'last_checked': now, 'user_status': 'closed', 'user_R': 2.5,
         'user_closed_at': now},
    ]
    st = {'open': [], 'closed': closed}
    txt = trades.user_stats_text(st)
    assert 'صفقات: 1' in txt
    assert '+2.500R' in txt or '2.500' in txt  # average R shown


def test_stats_text_30_day_window_excludes_old_trades():
    old = (datetime.utcnow() - timedelta(days=60)).isoformat()
    recent = datetime.utcnow().isoformat()
    closed = [
        {'realized_R': 1.0, 'last_checked': old, 'user_status': 'taken'},
        {'realized_R': 2.0, 'last_checked': recent, 'user_status': 'taken'},
    ]
    st = {'open': [], 'closed': closed}
    txt_all = trades.stats_text(st)
    txt_30 = trades.stats_text(st, 30)
    assert 'صفقات: 2' in txt_all
    assert 'صفقات: 1' in txt_30


def test_status_grouping_taken_vs_pending():
    import bot
    bot.STATE['open'] = []
    sig1 = trades.new_signal('GONEUSDT', 'GONE', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                             100.0, 1.0, 0.5, 'GONEUSDT')
    sig1['user_status'] = 'taken'
    sig2 = trades.new_signal('GTWOUSDT', 'GTWO', 0.01, 'LONG', datetime.utcnow() - timedelta(hours=1),
                             100.0, 1.0, 0.5, 'GTWOUSDT')
    sig2['user_status'] = 'pending'
    sig2['entry_deadline'] = (datetime.utcnow() + timedelta(hours=1)).isoformat()
    bot.STATE['open'] = [sig1, sig2]
    bot.handle_message({'text': '/status'})  # must not raise; DRY_RUN prints to console
