"""Trade journal core (A1-A3): real-Binance-income-backed PnL for every kind of closed trade this
bot tracks, feeding /trades and /export_trades (journal_export.py... see bot.py's dispatch).

A trade that was actually placed on Binance - the live engine, a testnet position, or a position
account_sync matched/the user closed manually on the real exchange - always has a REAL dollar
figure available from Binance's own income history, matched strictly by symbol AND this trade's
own time window (open -> close + a small buffer, via the pagination-aware _real_pnl_window below)
so a later, unrelated trade on the same symbol can never be absorbed into this one's window.
Binance's income can lag a few seconds/minutes after a close, so a fetch attempted right at close
time that finds nothing is not wrong - it's PENDING: the caller's own R-based estimate stands in
(marked clearly as an estimate, never silently blended with a real figure) until resolve_pending
(called once per hourly cycle from bot.run_cycle) finds the real one or
PENDING_MATCH_DEADLINE_HOURS passes, at which point it stays an estimate permanently.

Four kinds of closed trade, unified by `prefix` below:
  'journal' - a button/command-driven manual close (trades.py's layer B) with NO matched real
              Binance position at all (account_sync never adopted it) - a NEW concept, since this
              case never computed a real $ figure before this feature.
  'real'    - a button/command-driven manual close (same layer B) that WAS matched to a real
              Binance position by account_sync - reuses the existing 'real_pnl_usdt' field name
              (trades.user_stats_text already reads it) and generalizes account_sync's own
              previous one-shot pnl_since call into the same pending/retry wrapper.
  'exec'/'live' - the testnet/live order-execution engines' own closes (execution.py) - reuses
              the existing '{p}_realized_pnl_usdt'/'{p}_realized_R' field names, same reasoning.
"""
import logging
from datetime import datetime, timedelta, timezone

import binance_account
import binance_execution as be
import binance_live_execution as live_be
import config
import trades

log = logging.getLogger('journal')

PENDING_MATCH_DEADLINE_HOURS = 24
MATCH_BUFFER_MINUTES = 10


def _account_risk_fn(sig):
    """Risk-per-trade in $ for a manual (journal/real) close, from this trade's OWN captured
    balance_at_entry (account_sync.capture_entry_context) - falling back to the env
    ACCOUNT_BALANCE if that was never captured (e.g. a signal that predates this feature)."""
    return sig.get('balance_at_entry', config.ACCOUNT_BALANCE) * config.RISK_PCT / 100


_RESOLVERS = {
    'journal': dict(client=binance_account, pnl_field='journal_pnl_usdt', source_field='journal_pnl_source',
                    pending_field='journal_pnl_pending_since', start_field='user_taken_at',
                    end_field='user_closed_at', r_field='user_R', risk_fn=_account_risk_fn),
    'real': dict(client=binance_account, pnl_field='real_pnl_usdt', source_field='real_pnl_source',
                 pending_field='real_pnl_pending_since', start_field='user_taken_at',
                 end_field='user_closed_at', r_field='user_R', risk_fn=_account_risk_fn),
    'exec': dict(client=be, pnl_field='exec_realized_pnl_usdt', source_field='exec_pnl_source',
                 pending_field='exec_pnl_pending_since', start_field='exec_opened_at',
                 end_field='exec_closed_at', r_field='exec_realized_R',
                 risk_fn=lambda sig: sig.get('exec_risk_usd') or (config.ACCOUNT_BALANCE * config.RISK_PCT / 100)),
    'live': dict(client=live_be, pnl_field='live_realized_pnl_usdt', source_field='live_pnl_source',
                 pending_field='live_pnl_pending_since', start_field='live_opened_at',
                 end_field='live_closed_at', r_field='live_realized_R',
                 risk_fn=lambda sig: sig.get('live_risk_usd') or (config.ACCOUNT_BALANCE * config.RISK_PCT / 100)),
}


def _real_pnl_window(client, fsym, start_dt, end_dt, buffer_minutes=MATCH_BUFFER_MINUTES):
    """Real income (REALIZED_PNL+COMMISSION+FUNDING_FEE) for fsym strictly within
    [start_dt, end_dt + buffer], via `client`'s own income_paginated (binance_account/
    binance_execution/binance_live_execution all expose the same shape) - paginated so a long
    "all" export isn't silently truncated at Binance's 1000-row-per-call cap, and end-bounded so
    a LATER, unrelated trade on the same symbol is never absorbed into this window. Returns None
    on fetch failure (distinct from a legitimate 0.0 PnL)."""
    start_ms = int(start_dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int((end_dt + timedelta(minutes=buffer_minutes)).replace(tzinfo=timezone.utc).timestamp() * 1000)
    try:
        rows = client.income_paginated(symbol=fsym, start_ms=start_ms, end_ms=end_ms)
    except Exception as e:
        log.warning('income fetch failed for %s: %s', fsym, e)
        return None
    return sum(float(r['income']) for r in rows if r.get('incomeType') in client.INCOME_TYPES_FOR_PNL)


def _resolve(sig, prefix, fsym, start_dt, end_dt):
    """One real-income match attempt for `prefix`. On success: stores the real $ figure and
    recomputes this prefix's own R field from it, clears any pending marker. On failure/no match:
    starts (or leaves) the pending-retry marker, marks the source 'estimate' - the caller's own
    estimate (already on the R field from whatever closed this trade) is left untouched."""
    cfg = _RESOLVERS[prefix]
    real = _real_pnl_window(cfg['client'], fsym, start_dt, end_dt)
    if real is None:
        sig.setdefault(cfg['pending_field'], trades.utcnow().isoformat())
        sig[cfg['source_field']] = 'estimate'
        return False
    sig[cfg['pnl_field']] = real
    sig[cfg['source_field']] = 'binance'
    sig.pop(cfg['pending_field'], None)
    risk_usd = cfg['risk_fn'](sig)
    if risk_usd:
        sig[cfg['r_field']] = real / risk_usd
    return True


def resolve_close(sig, prefix, fsym):
    """Called at the moment a trade closes (any of the 4 kinds) - tries the real match now, using
    this signal's own already-stored open/close timestamps. Returns True if a real figure was
    found this call, False if it's now pending (or the timestamps aren't set yet - defensive,
    should not happen for a signal this is ever called on)."""
    cfg = _RESOLVERS[prefix]
    start, end = sig.get(cfg['start_field']), sig.get(cfg['end_field'])
    if not start or not end:
        return False
    return _resolve(sig, prefix, fsym, datetime.fromisoformat(start), datetime.fromisoformat(end))


def resolve_pending(st):
    """Called once per hourly cycle (bot.run_cycle, wrapped in try/except like account_sync.sync()
    - a failure here must never affect the signal loop). Retries every signal with a pending
    real-pnl match (any of the 4 kinds) that hasn't yet given up, for up to
    PENDING_MATCH_DEADLINE_HOURS since the close - past that, flips the source to
    'estimate_final' (stop retrying, stays an estimate permanently)."""
    now = trades.utcnow()
    for sig in st['open'] + st['closed']:
        fsym = sig.get('futures') or sig['symbol']
        for prefix, cfg in _RESOLVERS.items():
            if sig.get(cfg['source_field']) != 'estimate':
                continue
            pending_since = sig.get(cfg['pending_field'])
            if not pending_since:
                continue
            try:
                since_dt = datetime.fromisoformat(pending_since)
            except Exception:
                continue
            if (now - since_dt).total_seconds() > PENDING_MATCH_DEADLINE_HOURS * 3600:
                sig[cfg['source_field']] = 'estimate_final'
                continue
            try:
                resolve_close(sig, prefix, fsym)
            except Exception as e:
                log.warning('resolve_pending failed for %s/%s: %s', fsym, prefix, e)


# ---- ROI% / account% (A1) ----

def _margin_fields(prefix):
    return {'exec': ('exec_entry_price', 'exec_qty', 'exec_leverage'),
            'live': ('live_entry_price', 'live_qty', 'live_leverage'),
            'real': ('real_entry_price', 'real_qty', 'real_leverage')}.get(prefix)


def roi_pct(sig, prefix, pnl_usdt):
    """PnL / initial margin * 100 - exactly like Binance's own position ROI. Uses whichever
    prefix's own entry/qty/leverage fields are populated; for 'journal' (a button-only manual
    close with no matched real position at all) or a 'real'/'exec'/'live' signal missing one of
    those fields, falls back to trades.sizing()'s estimated margin (same fallback style used
    throughout this codebase, e.g. account_sync.get_balance_for_sizing)."""
    fields = _margin_fields(prefix)
    if fields:
        entry, qty, lev = (sig.get(f) for f in fields)
        if entry and qty and lev:
            margin = entry * qty / lev
            if margin:
                return pnl_usdt / margin * 100
    z = trades.sizing(sig, sig.get('balance_at_entry'))
    margin = z.get('margin')
    return (pnl_usdt / margin * 100) if margin else None


def account_pct(sig, pnl_usdt):
    """PnL / the balance this trade's account actually had at entry * 100."""
    balance = sig.get('balance_at_entry', config.ACCOUNT_BALANCE)
    return (pnl_usdt / balance * 100) if balance else None
