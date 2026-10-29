"""AI 1H crypto signal bot -> Telegram.
Every hour after the candle closes: scan all liquid USDT coins, run the LightGBM long/short models,
send the strongest signals (entry / SL / TP1-3 / leverage sizing) and follow up on open signals."""
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import binance
import config
import features as F
import telegram
import trades
from model import Model

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s', stream=sys.stdout)
log = logging.getLogger('bot')

MODEL = Model()
STATE = trades.load()
UNIVERSE = {'rows': [], 'ts': 0}
RETRAIN = {'running': False}


def refresh_universe(force=False):
    if force or time.time() - UNIVERSE['ts'] > 6 * 3600 or not UNIVERSE['rows']:
        UNIVERSE['rows'] = binance.universe()
        UNIVERSE['ts'] = time.time()
        log.info('universe: %d coins', len(UNIVERSE['rows']))
    return UNIVERSE['rows']


def fetch_all(symbols):
    out = {}

    def job(s):
        try:
            return s, binance.klines(s, config.WINDOW_BARS)
        except Exception as e:
            log.warning('klines %s failed: %s', s, e)
            return s, None
    with ThreadPoolExecutor(8) as ex:
        for s, df in ex.map(job, symbols):
            if df is not None and len(df):
                out[s] = df
    return out


def run_cycle():
    rows = refresh_universe()
    info = {r['symbol']: r for r in rows}
    open_syms = {o['symbol'] for o in STATE['open']}
    symbols = list(dict.fromkeys(['BTCUSDT'] + [r['symbol'] for r in rows] + list(open_syms)))
    t0 = time.time()
    data = fetch_all(symbols)
    if 'BTCUSDT' not in data:
        log.error('no BTC data - skipping cycle'); return
    btc = F.btc_frame(data['BTCUSDT'])
    last_closed = data['BTCUSDT'].time.iloc[-1]

    # 1) follow up open signals
    with trades.LOCK:
        still = []
        for sig in STATE['open']:
            df = data.get(sig['symbol'])
            if df is not None:
                for msg in trades.update(sig, df):
                    telegram.send(msg)
            if sig['remaining'] > 0:
                still.append(sig)
            else:
                STATE['closed'].append(sig)
        STATE['open'] = still
        STATE['closed'] = STATE['closed'][-1000:]
        trades.save(STATE)

    # 2) features + predictions for the last closed candle
    feats = []
    for s, df in data.items():
        if s not in info or len(df) < config.MIN_BARS or df.time.iloc[-1] != last_closed:
            continue
        try:
            X = F.coin_features(df, btc, with_labels=False).iloc[[-1]]
        except Exception as e:
            log.warning('features %s: %s', s, e); continue
        if X[MODEL.features].isna().any(axis=1).iloc[0]:
            continue
        X = X.assign(symbol=s, close=df.close.iloc[-1])
        feats.append(X)
    if not feats:
        log.warning('no features this cycle'); return
    X = pd.concat(feats, ignore_index=True)
    pL, pS = MODEL.predict(X)
    X['eL'] = pL - MODEL.thrL
    X['eS'] = pS - MODEL.thrS
    X['edge'] = X[['eL', 'eS']].max(axis=1)
    X['side'] = np.where(X.eL >= X.eS, 'LONG', 'SHORT')
    cand = X[(X.edge > 0) & (~X.symbol.isin({o['symbol'] for o in STATE['open']}))].sort_values('edge', ascending=False)

    # 3) new signals (respect MAX_OPEN)
    slots = max(0, config.MAX_OPEN - len(STATE['open']))
    sent = 0
    with trades.LOCK:
        for r in cand.head(slots).itertuples():
            i = info[r.symbol]
            sig = trades.new_signal(r.symbol, i['base'], i['tick'], r.side, last_closed.to_pydatetime(),
                                    float(r.close), float(r.atr), float(r.edge), i.get('futures'))
            if telegram.send(trades.signal_message(sig)):
                STATE['open'].append(sig); sent += 1
        trades.save(STATE)
    skipped = len(cand) - sent
    log.info('cycle %s: scanned %d, candidates %d, sent %d, skipped(limit) %d, open %d, %.0fs',
             last_closed, len(X), len(cand), sent, max(0, skipped), len(STATE['open']), time.time() - t0)


def maybe_retrain():
    if not config.AUTO_RETRAIN or RETRAIN['running'] or MODEL.age_days < config.RETRAIN_DAYS:
        return

    def job():
        RETRAIN['running'] = True
        telegram.send('🔄 بدأت إعادة تدريب الموديل على آخر 3 سنين (كل 3 شهور). الإشارات مكملة بالموديل الحالي لحد ما يخلص.')
        try:
            r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), 'train.py')],
                               capture_output=True, text=True, timeout=4 * 3600)
            if r.returncode == 0:
                MODEL.load()
                telegram.send(f"✅ الموديل الجديد جاهز (اتدرب لحد {MODEL.meta['trained_at'][:10]}).")
            else:
                log.error(r.stderr[-2000:])
                telegram.send('⚠️ إعادة التدريب فشلت، البوت مكمل بالموديل القديم. شوف الـ logs على Railway.')
        finally:
            RETRAIN['running'] = False
    threading.Thread(target=job, daemon=True).start()


def commands():
    offset = 0
    while True:
        for u in telegram.get_updates(offset):
            offset = u['update_id'] + 1
            m = u.get('message') or {}
            if str(m.get('chat', {}).get('id')) != str(config.TELEGRAM_CHAT_ID):
                continue
            txt = (m.get('text') or '').strip().lower()
            if txt.startswith('/status'):
                if not STATE['open']:
                    telegram.send('مفيش صفقات مفتوحة دلوقتي.')
                else:
                    lines = ['📂 <b>الصفقات المفتوحة</b>']
                    for o in STATE['open']:
                        lines.append(f"• {o.get('futures') or o['symbol']} {o['side']} | دخول {o['entry']:.6g} | SL {o['sl']:.6g} | "
                                     f"أهداف اتحققت {o['hits']}/3 | {o['bars']}/48 ساعة")
                    telegram.send('\n'.join(lines))
            elif txt.startswith('/stats'):
                telegram.send(trades.stats_text(STATE) + '\n\n' + trades.stats_text(STATE, 30))
            elif txt.startswith('/help') or txt.startswith('/start'):
                telegram.send('/status الصفقات المفتوحة\n/stats النتايج\nالبوت بيفحص السوق كل ساعة بعد قفل الشمعة.')


def main():
    log.info('model dir %s, trained %s, features %d', MODEL.dir, MODEL.meta['trained_at'], len(MODEL.features))
    rows = refresh_universe(force=True)
    telegram.send(f"🤖 <b>بوت الإشارات اشتغل</b>\n"
                  f"العملات اللي بيفحصها: {len(rows)} (حجم تداول ≥ {config.MIN_VOLUME_USD / 1e6:g}M$"
                  f"{'، ولها فيوتشرز' if config.FUTURES_ONLY else ''})\n"
                  f"رصيد {config.ACCOUNT_BALANCE:,.0f}$ | مخاطرة {config.RISK_PCT}% | رافعة {config.LEVERAGE:g}x | أقصى صفقات مفتوحة {config.MAX_OPEN}\n"
                  f"الموديل متدرب لحد {MODEL.meta['trained_at'][:10]}\n/help للأوامر")
    threading.Thread(target=commands, daemon=True).start()
    if os.getenv('RUN_NOW', '').lower() in ('1', 'true'):
        run_cycle()
    while True:
        now = datetime.utcnow()
        nxt = (now + timedelta(hours=1)).replace(minute=0, second=45, microsecond=0)
        time.sleep(max(5, (nxt - now).total_seconds()))
        try:
            run_cycle()
        except Exception as e:
            log.exception('cycle failed: %s', e)
            telegram.send(f'⚠️ خطأ في الدورة: {str(e)[:300]}')
        maybe_retrain()


if __name__ == '__main__':
    main()
