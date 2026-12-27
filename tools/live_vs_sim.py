"""Live vs backtest (descriptive, report-only): for every CLOSED live trade in a bot backup, run the research simulator on the same signal and compare.

    python tools/live_vs_sim.py research/champion_backup/smartbot_backup_<stamp>.tar.gz [--out-dir <dir>] [--top 8]

Input: a Telegram backup (the T0.3 main archive: state.json holds the closed signals with their live_* fields) or a state.json. Nothing is written back and nothing is committed: run it on your PC
(the trainer service has no access to the bot's volume; the daily backup in the Telegram group is the export). Public data only: the spot 1h klines the bot's signals come from, from the
data.binance.vision archive (monthly + daily files, no key; REST only for the last 3 days under the 60 % weight budget, as the T1.5 loader).

For each live trade: SIM = exit_research.simulate with the plan of the trade (TP1 / TP2 / TP3 / CURRENT), SL 2 ATR, 48 h, label cost 0.0008 (entry at the OPEN of the bar after the signal bar, exactly the
research convention); LIVE = live_realized_R (the exchange result in R, after commissions and funding when the pnl source is Binance income). TRACKER = the bot's SIGNAL-layer realized_R: it follows the
signal's own 3-target ladder (TP1 +1R, TP2 +1R more, TP3 +1.5R more), NOT the live exit plan, so it is shown for reference only and is not compared with the live plan.
"""
import argparse
import calendar
import json
import os
import sys
import tarfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
HOUR_MS = 3_600_000
TARGET_EXITS = ('TP1', 'TP2', 'TP3')


def load_state(path):
    if path.endswith('.json'):
        return json.load(open(path, encoding='utf-8'))
    with tarfile.open(path, 'r:gz') as t:
        return json.loads(t.extractfile('state.json').read())


def ts_ms(s):
    return calendar.timegm(time.strptime(str(s)[:19], '%Y-%m-%dT%H:%M:%S')) * 1000


def live_trades(state, since='2026-11-09'):
    """Closed live trades with an exchange-income result (real pnl), newest data last."""
    out = []
    for s in state.get('closed', []):
        if s.get('live_status') != 'closed' or s.get('live_realized_R') is None or s.get('live_entry_price') is None:
            continue
        if str(s.get('live_opened_at', ''))[:10] < since:
            continue
        out.append(s)
    return sorted(out, key=lambda s: s['live_opened_at'])


def simulate_trade(s, bars):
    """bars: float64 [n, 7] (t,o,h,l,c,base,quote) hourly, contiguous around the signal. Returns dict or None when the bars do not cover the trade."""
    import exit_research as XR
    import features as F
    import sl_research as SR
    t = bars[:, 0]
    sig_ms = ts_ms(s['signal_time'])
    i = int(np.searchsorted(t, sig_ms))
    if i >= len(t) or int(t[i]) != sig_ms or i < 300 or i + XR.MAXB + 1 >= len(t):
        return None
    o, hi, lo, cl = (bars[:, k].astype(np.float64) for k in (1, 2, 3, 4))
    atr = F.rma(F.tr(hi, lo, cl), 14)
    side = 1 if str(s['side']).upper() == 'LONG' else -1
    plan = s.get('exit_plan') or 'TP1'
    r = XR.simulate(o, hi, lo, cl, i, atr[i], side, SR.PLANS[plan])
    e = float(o[i + 1])
    risk = 2.0 * float(atr[i])
    exit_cls = 'SL' if r['R'] < 0 and r['hold'] < XR.MAXB else ('TIME' if r['hold'] >= XR.MAXB else 'TARGET')
    return dict(sim_R=float(r['R']), sim_hold=int(r['hold']), sim_entry=e, sim_atr=float(atr[i]), sim_exit=exit_cls, entry_slip_bp=side * (float(s['live_entry_price']) / float(s.get('price_scale') or 1) / e - 1.0) * 1e4 if e else None,       # adverse = positive (a long filled above the open, a short below it); the live price is the FUTURES price, so 1000PEPE-style coins are divided by price_scale to match the spot candle (A75)
                    
                atr_ratio=float(s.get('atr', np.nan)) / float(atr[i]) if atr[i] else None, risk=risk)


def live_exit_class(live_R):
    """By the live RESULT (the exit plan TP1 pays about +1 R at the target, -1 R at the stop, anything else is the 48 h time exit)."""
    return 'TARGET' if live_R > 0.4 else ('SL' if live_R < -0.4 else 'TIME')


def tracker_exit_class(s):
    x = str(s.get('exit', ''))
    return 'SL' if x == 'SL' else ('TIME' if x in ('TIME', '48h', 'TIME_EXIT') else ('TARGET' if x in TARGET_EXITS else x))


def compare(rows):
    """rows: dicts with sim_R, tracker_R, live_R (+ labels). Returns the aggregates."""
    sim, trk, live = (np.array([r[k] for r in rows], dtype=float) for k in ('sim_R', 'tracker_R', 'live_R'))
    out = {'n': len(rows), 'mean_sim_R': float(sim.mean()), 'mean_tracker_R': float(trk.mean()), 'mean_live_R': float(live.mean())}
    for name, a, b in (('live_minus_sim', live, sim),):
        d = a - b
        out[name] = dict(mean=float(d.mean()), se=float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else float('nan'), within_0p1R=float((np.abs(d) <= 0.1).mean()))
    agree = [r['sim_exit'] == r['live_exit'] for r in rows]
    out['exit_class_agree_sim_vs_live'] = float(np.mean(agree)) if agree else None
    out['both_hit_target_or_stop_but_different'] = int(sum(1 for r in rows if {r['sim_exit'], r['live_exit']} == {'TARGET', 'SL'}))
    return out


def format_report(rows, agg, skipped, top=8):
    L = [f"LIVE vs BACKTEST (descriptive): {agg['n']} closed live trades since the first live entry matched with the simulator on the same signal ({skipped} not matched: no bars / too close to the data end). "
         f"Mean R: SIM {agg['mean_sim_R']:+.3f} (the live exit plan, label cost 0.0008, entry at the next open) | LIVE {agg['mean_live_R']:+.3f} (exchange result after commissions and funding) | for reference only: the bot's SIGNAL-layer tracker {agg['mean_tracker_R']:+.3f} (its own 3-target ladder, gross: a different plan)."]
    for k, title in (('live_minus_sim', 'LIVE - SIM'),):
        d = agg[k]
        L.append(f"  {title}: mean {d['mean']:+.3f} R (SE {d['se']:.3f}), {d['within_0p1R'] * 100:.0f} % of the trades within 0.1 R")
    L.append(f"  exit class (stop / target / time, the live one read from its result) agrees with the SIMULATOR in {agg['exit_class_agree_sim_vs_live'] * 100:.0f} % of the trades; {agg['both_hit_target_or_stop_but_different']} trades are a TARGET in one and a STOP in the other")
    sl_slip = [r['entry_slip_bp'] for r in rows if r['entry_slip_bp'] is not None]
    if sl_slip:
        L.append(f"  entry fill vs the simulator's open (adverse = positive): mean {np.mean(sl_slip):+.1f} bp, median {np.median(sl_slip):+.1f} bp, worst {np.max(sl_slip):+.1f} bp")
    cost = [r['commission_R'] + r['funding_R'] for r in rows if r.get('commission_R') is not None]
    if cost:
        L.append(f"  exchange costs in R (commission + funding, as paid): mean {np.mean(cost):+.3f} R per trade (the simulator charges the label cost 0.0008 of price = about {np.mean([r['label_cost_R'] for r in rows]):.3f} R)")
    L.append(f'  the {top} biggest gaps LIVE - SIM:')
    for r in sorted(rows, key=lambda r: -abs(r['live_R'] - r['sim_R']))[:top]:
        L.append(f"    {r['id']}: LIVE {r['live_R']:+.2f} R ({r['live_exit']}), SIM {r['sim_R']:+.2f} R ({r['sim_exit']}), hold {r['live_hold']} h live / {r['sim_hold']} h sim, "
                 f"entry slip {r['entry_slip_bp'] if r['entry_slip_bp'] is None else round(r['entry_slip_bp'], 1)} bp")
    L.append('  CAVEATS: n is small (SE shown); the simulator uses the spot candles of the bot signal feed, the live fills are on futures; funding / commissions in the LIVE number are the exchange\'s, in the SIM the flat label cost; '
             'a trade still open or without bars is not in the table.')
    return '\n'.join(L)


def build_rows(trades, bars_for, log=print):
    rows, skipped = [], 0
    for s in trades:
        bars = bars_for(s)
        sim = simulate_trade(s, bars) if bars is not None and len(bars) else None
        if sim is None:
            skipped += 1
            continue
        risk_usd = float(s.get('live_risk_usd') or 0.0)
        comm = float(s.get('live_commission_usdt') or 0.0)
        fund = float(s.get('live_funding_usdt') or 0.0)
        opened, closed = s.get('live_opened_at'), s.get('live_closed_at')
        hold_h = round((ts_ms(closed) - ts_ms(opened)) / HOUR_MS) if opened and closed else None
        rows.append(dict(id=s['id'], sim_R=sim['sim_R'], tracker_R=float(s.get('realized_R', 0.0)), live_R=float(s['live_realized_R']), sim_exit=sim['sim_exit'], tracker_exit=tracker_exit_class(s), live_exit=live_exit_class(float(s['live_realized_R'])),
                         sim_hold=sim['sim_hold'], live_hold=hold_h, entry_slip_bp=sim['entry_slip_bp'],
                         commission_R=(-comm / risk_usd) if risk_usd else None, funding_R=(-fund / risk_usd) if risk_usd else 0.0,                 # income-API signs: paid commission < 0, received funding > 0 -> costs positive here
                         
                         label_cost_R=0.0008 * 2 * sim['sim_entry'] / sim['risk']))
    return rows, skipped


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('state')
    ap.add_argument('--since', default='2026-11-09')
    ap.add_argument('--top', type=int, default=8)
    ap.add_argument('--cache', default=os.path.join(ROOT, 'state', 'live_vs_sim_cache'))
    a = ap.parse_args(argv)
    import spot_data as SD
    state = load_state(a.state)
    trades = live_trades(state, a.since)
    budget = SD.RestBudget()
    cache = {}

    def bars_for(s):
        sym = s['symbol']
        if sym not in cache:
            end = (int(time.time() * 1000) // (24 * HOUR_MS)) * 24 * HOUR_MS
            start = ts_ms(min(x['signal_time'] for x in trades if x['symbol'] == sym)) - 40 * 24 * HOUR_MS
            cache[sym] = SD.load_symbol(sym, a.cache, start, end, budget)
        return cache[sym]
    rows, skipped = build_rows(trades, bars_for)
    if not rows:
        print('no live trade could be matched')
        return 1
    print(format_report(rows, compare(rows), skipped, a.top))
    return 0


if __name__ == '__main__':
    sys.exit(main())
