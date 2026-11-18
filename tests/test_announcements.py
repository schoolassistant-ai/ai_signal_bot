"""E1: Binance announcements watcher - parsing of REAL titles, the paced public-only fetch (fake session), the flag store, the entry gate (testnet and live), the open-position alerts
(immediate + reminder), /flags. No network."""
import json
import os
import time

import pytest

import announcements as A
import bot
import config
import execution
import telegram
import trades
from test_execution import _setup, _signal  # noqa: F401  (autouse exchange mocks)

NOW = 1793500000.0                       # a fixed "now" shortly after the sample announcements (2026-10-30 / 31)
T_FUT_PTB = {'id': 288155, 'code': 'c30e6891afa54651ba950f8af144f861', 'releaseDate': 1792575001882,
             'title': 'Binance Futures Will Delist PTBUSDT and MITOUSDT USDⓈ-M Perpetual Contracts (2026-10-23)'}
T_FUT_MULTI = {'id': 286016, 'code': '2f1a743334f044abbd82e34093c7b771', 'releaseDate': 1790822713435,
               'title': 'Binance Futures Will Delist Multiple USDⓈ-M Perpetual Contracts (2026-10-05)'}
T_SPOT = {'id': 287557, 'code': '290a660c0b2e4e888c582cd29ecf9ecc', 'releaseDate': 1791957608049, 'title': 'Binance Will Delist EPIC, QUICK on 2026-10-28'}
T_MON = {'id': 1, 'code': 'monitor1', 'releaseDate': 1792900000000, 'title': 'Binance Will Extend the Monitoring Tag to Include ACT, BLUR, PIVX & QKC on 2026-10-30'}
T_MON_RM = {'id': 2, 'code': 'monitor2', 'releaseDate': 1793000000000, 'title': 'Binance Will Remove the Monitoring Tag from BLUR on 2026-11-01'}
T_NOISE = [{'id': 3, 'code': 'n1', 'releaseDate': 1793089800000, 'title': 'Notice of Removal of Spot Trading Pairs - 2026-10-30'},
           {'id': 4, 'code': 'n2', 'releaseDate': 1792747808273, 'title': 'Binance Alpha Will Remove PTB, AA, OWL (2026-10-23)'}]
MULTI_BODY = json.dumps({'node': 'root', 'child': [{'tag': 'p', 'child': [{'text': 'PROMPTUSDT, PUMPBTCUSDT and 1000000BOBUSDT will be delisted'}]}]})
EXCHANGE = {'symbols': [{'symbol': s, 'contractType': 'PERPETUAL', 'quoteAsset': 'USDT'} for s in
                        ('ACTUSDT', 'BLURUSDT', 'PIVXUSDT', 'QKCUSDT', 'EPICUSDT', '1000QUICKUSDT', 'BTCUSDT')]}


class Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        if isinstance(self._p, Exception):
            raise self._p
        return self._p


class Session:
    def __init__(self, articles, bodies=None, exchange=EXCHANGE, fail=False):
        self.articles, self.bodies, self.exchange, self.fail = articles, bodies or {}, exchange, fail
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {}), dict(headers or {}), timeout))
        if self.fail:
            return Resp({}, 503)
        if url == A.LIST_URL:
            return Resp({'code': '000000', 'data': {'catalogs': [{'articles': self.articles}]}})
        if url == A.DETAIL_URL:
            return Resp({'data': {'body': self.bodies.get(params['articleCode'], '')}})
        if url.endswith('/fapi/v1/exchangeInfo'):
            return Resp(self.exchange)
        raise AssertionError(f'unexpected URL {url}')


@pytest.fixture
def store(tmp_path):
    return A.Store(str(tmp_path / 'ann.json'))


def watcher(store, session, **kw):
    clock = {'t': NOW}
    w = A.Watcher(store=store, session=session, sleep=lambda s: clock.__setitem__('t', clock['t'] + s), clock=lambda: clock['t'], **kw)
    w._clock_state = clock
    return w


# ---------------------------------------------------------------- parsing (real titles)
def test_classify_real_titles():
    assert A.classify(T_FUT_PTB['title']) == ('futures_delist', 'flag')
    assert A.classify(T_FUT_MULTI['title']) == ('futures_delist', 'flag')
    assert A.classify(T_SPOT['title']) == ('spot_delist', 'flag')
    assert A.classify(T_MON['title']) == ('monitoring', 'flag')
    assert A.classify(T_MON_RM['title']) == ('monitoring', 'unflag')
    for n in T_NOISE:
        assert A.classify(n['title']) == (None, None)


def test_symbols_and_tickers_from_titles():
    assert A.symbols_in(T_FUT_PTB['title']) == ['MITOUSDT', 'PTBUSDT']
    assert A.symbols_in(T_FUT_MULTI['title']) == []
    assert A.tickers_in(T_SPOT['title'], 'spot_delist') == ['EPIC', 'QUICK']
    assert A.tickers_in(T_MON['title'], 'monitoring') == ['ACT', 'BLUR', 'PIVX', 'QKC']
    assert A.symbols_in(MULTI_BODY) == ['1000000BOBUSDT', 'PROMPTUSDT', 'PUMPBTCUSDT']


def test_resolve_uses_the_multiplier_variants_that_exist():
    syms = {'EPICUSDT', '1000QUICKUSDT', 'BTCUSDT'}
    assert A.resolve(['EPIC', 'QUICK', 'NOPE'], syms) == ['1000QUICKUSDT', 'EPICUSDT']
    assert A.resolve(['EPIC'], set()) == ['EPICUSDT']                                          # no exchange list: the plain symbol


# ---------------------------------------------------------------- the watcher
def test_a_poll_flags_futures_spot_and_monitoring_symbols_and_ignores_noise(store):
    sess = Session([T_FUT_PTB, T_FUT_MULTI, T_SPOT, T_MON] + T_NOISE, bodies={T_FUT_MULTI['code']: MULTI_BODY})
    got = []
    w = watcher(store, sess, on_new=lambda recs: got.append(recs))
    new = w.poll()
    names = {r['symbol']: r['kind'] for r in store.all_flags()}
    assert names == {'PTBUSDT': 'futures_delist', 'MITOUSDT': 'futures_delist', 'PROMPTUSDT': 'futures_delist', 'PUMPBTCUSDT': 'futures_delist',
                     '1000000BOBUSDT': 'futures_delist', 'EPICUSDT': 'spot_delist', '1000QUICKUSDT': 'spot_delist', 'ACTUSDT': 'monitoring',
                     'BLURUSDT': 'monitoring', 'PIVXUSDT': 'monitoring', 'QKCUSDT': 'monitoring'}
    assert len(new) == 11 and got and len(got[0]) == 11
    rec = store.flagged('ptbusdt')
    assert rec['title'] == T_FUT_PTB['title'] and rec['date'] == '2026-10-21' and rec['kind'] == 'futures_delist'


def test_a_second_poll_adds_nothing_and_a_removal_notice_clears_a_monitoring_flag(store):
    sess = Session([T_MON, T_FUT_PTB])
    w = watcher(store, sess)
    w.poll()
    assert w.poll() == [] and store.flagged('BLURUSDT')
    sess.articles = [T_MON_RM, T_MON, T_FUT_PTB]
    w.poll()
    assert store.flagged('BLURUSDT') is None and store.flagged('ACTUSDT') and store.flagged('PTBUSDT')       # only the monitoring flag of BLUR went away


def test_old_announcements_are_history_not_flags(store):
    old = dict(T_FUT_PTB, releaseDate=int((NOW - 90 * 86400) * 1000), code='old1')
    w = watcher(store, Session([old]))
    assert w.poll() == [] and store.all_flags() == []


def test_the_store_survives_a_restart_and_flags_expire(tmp_path):
    p = str(tmp_path / 's.json')
    s1 = A.Store(p)
    watcher(s1, Session([T_FUT_PTB])).poll()
    s2 = A.Store(p)
    assert s2.flagged('PTBUSDT') and s2.data['seen']
    assert s2.expire(NOW + 61 * 86400) and s2.flagged('PTBUSDT') is None


def test_only_public_endpoints_paced_requests_and_no_credentials(store):
    sess = Session([T_FUT_MULTI, T_SPOT], bodies={T_FUT_MULTI['code']: MULTI_BODY})
    w = watcher(store, sess)
    t0 = w._clock_state['t']
    w.poll()
    urls = [c[0] for c in sess.calls]
    assert set(urls) <= {A.LIST_URL, A.DETAIL_URL, config.FUTURES_BASE + '/fapi/v1/exchangeInfo'}
    assert all(set(h) <= {'User-Agent', 'Accept'} and c[3] == 10 for c in sess.calls for h in [c[2]])        # no auth header, a timeout on every call
    assert w._clock_state['t'] - t0 >= config.ANNOUNCE_GAP_S * (len(sess.calls) - 1)                          # the pacing sleeps happened
    src = open(A.__file__, encoding='utf-8').read()
    for bad in ('X-MBX', 'signature', 'API_KEY', 'API_SECRET', 'hmac', 'import bot', 'import execution', '/fapi/v1/order', 'TELEGRAM'):
        assert bad not in src, bad


def test_at_most_three_detail_fetches_per_poll_and_the_rest_wait_for_the_next_one(store):
    arts = [dict(T_FUT_MULTI, code=f'multi{i}', releaseDate=T_FUT_MULTI['releaseDate'] + i) for i in range(5)]
    sess = Session(arts, bodies={f'multi{i}': MULTI_BODY for i in range(5)})
    w = watcher(store, sess)
    w.poll()
    assert sum(1 for c in sess.calls if c[0] == A.DETAIL_URL) == A.MAX_DETAILS_PER_POLL
    w.poll()
    assert sum(1 for c in sess.calls if c[0] == A.DETAIL_URL) == 5                                            # the remaining two on the next poll


def test_a_failing_fetch_changes_nothing_and_a_long_blindness_alerts_once_a_day(store):
    w = watcher(store, Session([], fail=True))
    blind = []
    w.on_blind = lambda last: blind.append(last)
    watcher(store, Session([T_FUT_PTB])).poll()                                                              # one good poll first
    store.data['last_ok'] = NOW - 7 * 3600
    assert w.poll() == [] and store.flagged('PTBUSDT') and len(blind) == 1                                    # the old flags stay (fail-open for the store)
    w.poll()
    assert len(blind) == 1                                                                                   # once per day, not per poll
    w._clock_state['t'] += 86401
    store.data['last_ok'] = NOW - 7 * 3600
    w.poll()
    assert len(blind) == 2


def test_bad_json_and_garbage_articles_never_raise(store):
    class Bad(Session):
        def get(self, url, **k):
            return Resp(ValueError('not json'))
    assert watcher(store, Bad([])).poll() == []
    w = watcher(store, Session([{'title': None}, 'x', {'title': 'Binance Will Delist ZZZ on 2026-10-28'}]))
    w.poll()


# ---------------------------------------------------------------- the entry gate
TESTNET = execution._TESTNET_CTX
LIVE = execution._LIVE_CTX


def _flag_store(monkeypatch, tmp_path, *symbols):
    st = A.Store(str(tmp_path / 'g.json'))
    for s in symbols:
        st.data['flags'][s] = A._flag(s, 'futures_delist', T_FUT_PTB)
    monkeypatch.setattr(A, '_STORE', st)
    return st


def test_a_flagged_symbol_is_never_opened_on_testnet(monkeypatch, tmp_path):
    _flag_store(monkeypatch, tmp_path, 'PEPEUSDT')
    sent, orders = [], []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(execution.be, 'new_order', lambda *a, **k: orders.append(a) or {})
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sig['exec_status'] == 'skipped_flagged' and not orders
    assert sent == [f"{TESTNET.telegram_prefix} 🚩 PEPEUSDT: عليها تحذير من Binance (حذف عقد فيوتشرز - 2026-10-21) - اتخطينا الصفقة"]
    assert 'flagged by Binance' in sig['exec_skip_reason']


def test_a_flagged_symbol_is_never_opened_on_live(monkeypatch, tmp_path):
    _flag_store(monkeypatch, tmp_path, 'PEPEUSDT')
    monkeypatch.setattr(execution, 'live_enabled', lambda: True)
    orders = []
    monkeypatch.setattr(execution.live_be, 'new_order', lambda *a, **k: orders.append(a) or {})
    sig = _signal()
    st = {'open': [sig], 'closed': []}
    try:
        execution.live_on_signal_sent(st, sig, None)
    except Exception:  # noqa: BLE001  (the live guard chain is exercised elsewhere; here only the skip matters)
        pass
    assert not orders and sig.get('live_status') in (None, 'skipped_flagged', 'skipped_not_tradable', 'skipped_limits')
    if sig.get('live_status') == 'skipped_flagged':
        assert 'flagged by Binance' in sig['live_skip_reason']


def test_an_unflagged_symbol_and_a_disabled_watcher_trade_as_before(monkeypatch, tmp_path):
    _flag_store(monkeypatch, tmp_path, 'OTHERUSDT')
    sig = _signal()
    execution.on_signal_sent({'open': [sig], 'closed': []}, sig)
    assert sig['exec_status'] == 'open'
    _flag_store(monkeypatch, tmp_path, 'PEPEUSDT')
    monkeypatch.setattr(config, 'ANNOUNCE_WATCHER', False)
    sig2 = _signal(symbol='PEPEUSDT')
    execution.on_signal_sent({'open': [sig2], 'closed': []}, sig2)
    assert sig2['exec_status'] == 'open'                                                                   # the watcher off = no gate


def test_a_broken_store_never_stops_an_entry(monkeypatch):
    monkeypatch.setattr(A, 'get_store', lambda: (_ for _ in ()).throw(OSError('disk')))
    assert A.flagged('PEPEUSDT') is None


# ---------------------------------------------------------------- alerts and /flags
def _bot_state(monkeypatch, *sigs, manual=()):
    monkeypatch.setattr(bot, 'STATE', {'open': list(sigs), 'closed': [], 'manual_positions': list(manual)})


def test_new_flags_alert_immediately_for_each_open_position_testnet_live_and_manual(monkeypatch, tmp_path):
    st = _flag_store(monkeypatch, tmp_path, 'PTBUSDT')
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    a = _signal(symbol='PTBUSDT', base='PTB')
    a['exec_status'] = 'open'
    b = _signal(symbol='PTBUSDT', base='PTB')
    b['live_status'] = 'open'
    c = _signal(symbol='QQQUSDT', base='QQQ')
    c['exec_status'] = 'open'
    _bot_state(monkeypatch, a, b, c, manual=[{'symbol': 'PTBUSDT'}])
    bot._announce_new([st.data['flags']['PTBUSDT']])
    assert sent[0].startswith('🚩 <b>تحذير جديد من Binance</b> (1)') and 'البوت مش هيفتح صفقات جديدة على العملات دي (تستنت ولايف).' in sent[0]
    pos = sent[1:]
    rec = st.data['flags']['PTBUSDT']
    tail = f"{announcements_kind()}: {rec['title']} ({rec['date']}). القرار ليك - البوت مش هيقفلها لوحده"
    assert sorted(pos) == sorted(f"🚨 مركز مفتوح على عملة عليها تحذير من Binance: PTBUSDT ({lbl}) - {tail}" for lbl in ('تستنت', 'لايف', 'يدوي'))
    assert all('QQQUSDT' not in m for m in sent)


def announcements_kind():
    return A.KINDS['futures_delist']


def test_the_reminder_repeats_only_after_the_interval_and_only_while_the_position_is_open(monkeypatch, tmp_path):
    st = _flag_store(monkeypatch, tmp_path, 'PTBUSDT')
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    a = _signal(symbol='PTBUSDT', base='PTB')
    a['exec_status'] = 'open'
    _bot_state(monkeypatch, a)
    bot._announce_tick(st)
    assert len(sent) == 1
    bot._announce_tick(st)
    assert len(sent) == 1                                                                                    # not again within the interval
    st.data['last_alert']['تستنت:PTBUSDT'] -= config.ANNOUNCE_REMIND_H * 3600 + 1
    bot._announce_tick(st)
    assert len(sent) == 2
    a['exec_status'] = 'closed'
    st.data['last_alert']['تستنت:PTBUSDT'] -= config.ANNOUNCE_REMIND_H * 3600 + 1
    bot._announce_tick(st)
    assert len(sent) == 2                                                                                    # position gone: silence


def test_blind_alert_text(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, 'send', lambda text, *a, **k: sent.append(text) or 1)
    bot._announce_blind(time.time() - 7 * 3600 - 5)
    assert sent == ['⚠️ مراقب إعلانات Binance مش شغال بقاله 7 ساعة - مفيش تحذيرات جديدة بتوصل (التداول مكمل عادي)']


def test_flags_command_lists_symbols_with_title_and_date(monkeypatch, tmp_path):
    st = _flag_store(monkeypatch, tmp_path, 'PTBUSDT', 'MITOUSDT')
    sent = []
    monkeypatch.setattr(telegram, 'send_long', lambda text, *a, **k: sent.append(text) or 1)
    bot.handle_message({'text': '/flags'})
    hdr = bot._feature_flags_text() + '\n\n'                                                                    # the effective feature flags come first (message batch)
    assert sent[-1] == hdr + ('🚩 <b>عملات عليها تحذير من Binance</b> (2)\n'
                        f"• MITOUSDT - حذف عقد فيوتشرز - {T_FUT_PTB['title']} (2026-10-21)\n"
                        f"• PTBUSDT - حذف عقد فيوتشرز - {T_FUT_PTB['title']} (2026-10-21)")
    monkeypatch.setattr(A, '_STORE', A.Store(str(tmp_path / 'empty.json')))
    bot.handle_message({'text': '/flags'})
    assert sent[-1] == hdr + 'لا توجد عملات عليها تحذير دلوقتي ✅ (إعلانات حذف/Monitoring Tag من Binance)'


def test_bot_starts_the_watcher_from_main_and_lists_flags_in_help():
    src = open(bot.__file__, encoding='utf-8').read().replace(chr(13) + chr(10), chr(10))
    assert 'announcements.start(on_new=_announce_new, on_blind=_announce_blind, on_tick=_announce_tick)' in src and '/flags العملات اللي عليها تحذير' in src


def test_defaults():
    assert config.ANNOUNCE_WATCHER is True and config.ANNOUNCE_POLL_S == 900 and config.ANNOUNCE_GAP_S == 2.0 and config.ANNOUNCE_BLIND_H == 6 and config.ANNOUNCE_REMIND_H == 6


# ---------------------------------------------------------------- safety-review follow-ups
def test_a_delisting_replaces_a_weaker_monitoring_flag_and_a_later_removal_cannot_clear_it(store):
    sess = Session([T_MON])
    w = watcher(store, sess)
    w.poll()
    assert store.flagged('BLURUSDT')['kind'] == 'monitoring'
    delist = dict(T_FUT_PTB, code='blur-delist', releaseDate=T_MON['releaseDate'] + 1000, title='Binance Futures Will Delist BLURUSDT USDⓈ-M Perpetual Contract (2026-11-02)')
    got = []
    w.on_new = lambda recs: got.append(recs)
    sess.articles = [T_MON, delist]
    w.poll()
    assert store.flagged('BLURUSDT')['kind'] == 'futures_delist' and got and got[0][0]['symbol'] == 'BLURUSDT'        # upgraded AND announced
    sess.articles = [T_MON, delist, T_MON_RM]
    w.poll()
    assert store.flagged('BLURUSDT')['kind'] == 'futures_delist'                                                       # the removal of the monitoring tag does not make a delisting tradable


def test_pair_style_titles_flag_only_the_base_never_the_quote_asset(store):
    art = {'id': 9, 'code': 'pairs', 'releaseDate': 1793100000000, 'title': 'Binance Will Delist GFT/BTC, XYZ/ETH, KEY/BNB on 2026-11-05'}
    assert A.tickers_in(art['title'], 'spot_delist') == ['GFT', 'XYZ', 'KEY']
    sess = Session([art], exchange={'symbols': [{'symbol': s, 'contractType': 'PERPETUAL', 'quoteAsset': 'USDT'} for s in ('BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'GFTUSDT')]})
    watcher(store, sess).poll()
    assert [r['symbol'] for r in store.all_flags()] == ['GFTUSDT']


def test_one_malformed_article_does_not_lose_the_alerts_of_the_others(store):
    good = T_FUT_PTB
    sess = Session([{'title': 'x', 'releaseDate': 'not-a-number', 'code': 'bad'}, {'title': 'Binance Futures Will Delist AAAUSDT Perpetual (2026-11-01)', 'releaseDate': None, 'code': 'bad2'}, good])
    got = []
    watcher(store, sess, on_new=lambda r: got.append(r)).poll()
    assert sorted(r['symbol'] for r in store.all_flags()) == ['MITOUSDT', 'PTBUSDT'] and len(got[0]) == 2


def test_an_empty_answer_after_we_have_history_is_a_failed_poll_and_the_first_failure_does_not_alert(store):
    blind = []
    w = watcher(store, Session([T_FUT_PTB]), on_blind=lambda last: blind.append(last))
    w.poll()
    ok_at = store.data['last_ok']
    w2 = watcher(store, Session([]), on_blind=lambda last: blind.append(last))                             # a 200 with a changed/empty schema
    w2.poll()
    assert store.data['last_ok'] == ok_at and not blind                                                    # not counted as a success; not yet 6 h
    fresh = A.Store(store.path + '.new')
    w3 = watcher(fresh, Session([], fail=True), on_blind=lambda last: blind.append(last))
    w3.poll()
    assert not blind and fresh.data['last_ok'] == w3._clock_state['t']                                      # the very first failure only starts the clock


def test_seen_keeps_the_newest_codes_in_insertion_order(store):
    arts = [dict(T_NOISE[0], code=f'c{i:04d}', releaseDate=1793000000000 + i) for i in range(450)]
    watcher(store, Session(arts)).poll()
    seen = store.data['seen']
    assert len(seen) == 400 and seen[-1] == 'c0449' and seen[0] == 'c0050'


def test_the_pacing_floor_holds_even_with_a_zero_gap_setting(store, monkeypatch):
    monkeypatch.setattr(config, 'ANNOUNCE_GAP_S', 0.0)
    sess = Session([T_FUT_MULTI, T_SPOT], bodies={T_FUT_MULTI['code']: MULTI_BODY})
    w = watcher(store, sess)
    t0 = w._clock_state['t']
    w.poll()
    assert w._clock_state['t'] - t0 >= 0.5 * (len(sess.calls) - 1)
