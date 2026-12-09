"""Trade journal: real-Binance-income-backed PnL for every kind of closed trade this bot tracks
(A1-A3), plus the /trades and /export_trades renderers (A4) - see bot.py's dispatch.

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
import csv
import logging
import math
import os
import threading
from datetime import datetime, timedelta, timezone

import binance_account
import binance_execution as be
import binance_live_execution as live_be
import config
import telegram
import trades

log = logging.getLogger('journal')

PENDING_MATCH_DEADLINE_HOURS = 24
MATCH_BUFFER_MINUTES = 10
TRADE_INCOME_TYPES = {'REALIZED_PNL', 'COMMISSION'}
# T0.1c: after the deadline gives up ('paper' / 'estimate_final'), real income can still post late
# (Binance 429s, delayed settlement). Keep re-checking for this long, once per hourly cycle, and
# upgrade to a real figure if it appears. Bounded so old records don't cost an API call forever.
LATE_INCOME_RECHECK_HOURS = 24
# T0.12: the entry fill's COMMISSION row is stamped BEFORE {p}_opened_at (set after the entry response), and the exit
# COMMISSION/FUNDING rows can post after the first match. So (1) exec/live windows start at {p}_entry_sent_at (older records:
# opened_at minus a short pad) and (2) a resolved exec/live figure is re-fetched each hourly cycle until it settles.
LEGACY_ENTRY_PAD_S = 90
INCOME_SETTLE_MINUTES = 45
REPAIR_TAIL_MINUTES = 60
_ENGINE_PREFIXES = ('exec', 'live')


def _account_risk_fn(sig):
    """Risk-per-trade in $ for a manual (journal/real) close, from this trade's OWN captured
    balance_at_entry (account_sync.capture_entry_context) - falling back to the env
    ACCOUNT_BALANCE if that was never captured (e.g. a signal that predates this feature)."""
    return sig.get('balance_at_entry', config.ACCOUNT_BALANCE) * trades.risk_pct(sig) / 100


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
                 risk_fn=lambda sig: sig.get('exec_risk_usd') or (config.ACCOUNT_BALANCE * trades.risk_pct(sig) / 100)),
    'live': dict(client=live_be, pnl_field='live_realized_pnl_usdt', source_field='live_pnl_source',
                 pending_field='live_pnl_pending_since', start_field='live_opened_at',
                 end_field='live_closed_at', r_field='live_realized_R',
                 risk_fn=lambda sig: sig.get('live_risk_usd') or (config.ACCOUNT_BALANCE * trades.risk_pct(sig) / 100)),
}


def _start_of(sig, prefix):
    """T0.12: the income-window start of one trade (a datetime, or None if it has no usable timestamp). exec/live: the moment
    the entry order was SENT (the entry commission is older than opened_at); records without it: opened_at minus a short pad."""
    cfg = _RESOLVERS[prefix]
    if prefix in _ENGINE_PREFIXES:
        sent = sig.get(f'{prefix}_entry_sent_at')
        if sent:
            try:
                return datetime.fromisoformat(sent)
            except Exception:
                pass
        opened = sig.get(cfg['start_field'])
        return datetime.fromisoformat(opened) - timedelta(seconds=LEGACY_ENTRY_PAD_S) if opened else None
    start = sig.get(cfg['start_field'])
    return datetime.fromisoformat(start) if start else None


def _real_pnl_window(client, fsym, start_dt, end_dt, buffer_minutes=MATCH_BUFFER_MINUTES):
    """Real income (REALIZED_PNL+COMMISSION+FUNDING_FEE) for fsym strictly within
    [start_dt, end_dt + buffer], via `client`'s own income_paginated (binance_account/
    binance_execution/binance_live_execution all expose the same shape) - paginated so a long
    "all" export isn't silently truncated at Binance's 1000-row-per-call cap, and end-bounded so
    a LATER, unrelated trade on the same symbol is never absorbed into this window.

    Returns (pnl, found): found=False with pnl=None on fetch failure (transient - the caller
    should keep retrying). found=False with pnl=0.0 when the fetch SUCCEEDED but matched zero
    relevant rows in the window - this means no real trade/position ever existed here, NOT that
    the real PnL is legitimately zero (a real production incident: ZECUSDT's account_sync-
    matched close was recorded as a confirmed real "+0.00$" from exactly this conflation -
    Binance's income history for that window had nothing in it at all). found=True means at
    least one REALIZED_PNL/COMMISSION row was found (T0.1c: a lone FUNDING_FEE row does not count) and `pnl` is a genuine, confirmed sum - occasionally itself
    exactly 0.0 too (e.g. a real trade that broke even), correctly distinguished here from "no
    trade was ever found" by the found flag, not by the pnl value."""
    if _CTX['mode'] is not None and _CTX['owner'] == threading.get_ident():
        key = _query_key(client, fsym, start_dt, end_dt, buffer_minutes)
        if _CTX['mode'] == 'record':
            _CTX['queries'][key] = (client, fsym, start_dt, end_dt, buffer_minutes)
            return None, False  # recording pass: outcome unknown, nothing is ever mutated on it
        # 'serve': answer from what was fetched OUTSIDE trades.LOCK. A window that wasn't
        # prefetched is "unknown" (retry next cycle) - never a network call under the lock.
        if key not in _CTX['results']:
            raise _NotPrefetched(key)  # callers leave the record untouched; retried next cycle
        return _CTX['results'][key]
    return _fetch_pnl_window(client, fsym, start_dt, end_dt, buffer_minutes)


def _fetch_pnl_window(client, fsym, start_dt, end_dt, buffer_minutes, realized_cutoff=None):
    start_ms = int(start_dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int((end_dt + timedelta(minutes=buffer_minutes)).replace(tzinfo=timezone.utc).timestamp() * 1000)
    try:
        rows = client.income_paginated(symbol=fsym, start_ms=start_ms, end_ms=end_ms)
    except Exception as e:
        log.warning('income fetch failed for %s: %s', fsym, e)
        return None, False
    relevant = [r for r in rows if r.get('incomeType') in client.INCOME_TYPES_FOR_PNL]
    if realized_cutoff is not None:
        # T0.12 repair tail: after the cutoff only COMMISSION/FUNDING_FEE rows count - a REALIZED_PNL row that late belongs to
        # something else on the symbol (a manual close, the next trade), never to this trade.
        cut_ms = int(realized_cutoff.replace(tzinfo=timezone.utc).timestamp() * 1000)
        relevant = [r for r in relevant if not (r.get('incomeType') == 'REALIZED_PNL' and int(r.get('time', 0)) > cut_ms)]
    # T0.1c: a lone FUNDING_FEE row is NOT proof of a real trade (funding accrues on any position
    # the symbol has, e.g. a manual one overlapping this window). A trade of ours always leaves
    # its own REALIZED_PNL or COMMISSION row.
    if not any(r.get('incomeType') in TRADE_INCOME_TYPES for r in relevant):
        return 0.0, False
    res = _PnlResult((sum(float(r['income']) for r in relevant), True))
    res.costs = _cost_breakdown(relevant)
    res.ncomm = sum(1 for r in relevant if r.get('incomeType') == 'COMMISSION')
    return res


class _PnlResult(tuple):
    """T0.4: a plain (pnl, found) 2-tuple - every existing unpack, comparison and mock keeps working -
    that also carries `.costs` = (commission_usdt, funding_usdt) from the SAME income rows."""
    costs = None
    ncomm = None


def _cost_breakdown(rows):
    comm = sum(float(r['income']) for r in rows if r.get('incomeType') == 'COMMISSION')
    fund = sum(float(r['income']) for r in rows if r.get('incomeType') == 'FUNDING_FEE')
    return round(comm, 8), round(fund, 8)


def _store_costs(prefix, sig, res):
    """T0.4: keep the real commission and funding of an engine fill (exec/live) next to its PnL.
    Record-only; silently skipped for results without a breakdown (mocks, other prefixes)."""
    costs = getattr(res, 'costs', None)
    if prefix in ('exec', 'live') and costs:
        sig[f'{prefix}_commission_usdt'], sig[f'{prefix}_funding_usdt'] = costs


# ---- T0.1c: keep the network OUT of trades.LOCK ----
# bot.run_cycle used to call resolve_pending (one income fetch per pending/late/zero record)
# while holding trades.LOCK. Now: (1) under the lock, a RECORDING pass over a deep copy collects
# exactly the windows the logic would query; (2) the fetches run with no lock held; (3) under the
# lock the real logic runs again, answered from those results, and every record's current state
# is re-checked by the same predicates (a record that changed in between simply doesn't match).
_CTX = {'mode': None, 'queries': {}, 'results': {}, 'owner': None}
# The mode applies ONLY to the thread that set it (hourly cycle). Other threads - e.g. the stream/
# watchdog/reconcile threads calling resolve_close from _finalize_close after releasing the lock -
# always take the real network path and are never answered from the recording/prefetch.


class _NotPrefetched(Exception):
    pass


def _query_key(client, fsym, start_dt, end_dt, buffer_minutes):
    return (getattr(client, '__name__', repr(client)), fsym, start_dt.isoformat(), end_dt.isoformat(), buffer_minutes)


def _is_candidate(sig):
    """Deliberately BROAD: any record with a pending/late-check marker, or a stored 0.0 from a
    'binance' source. Over-including only costs a copy; under-including would never fetch."""
    for prefix, cfg in _RESOLVERS.items():
        if sig.get(cfg['pending_field']) or sig.get(f'{prefix}_late_check_until') or sig.get(f'{prefix}_income_settle_until'):
            return True
        if sig.get(cfg['source_field']) == 'binance' and sig.get(cfg['pnl_field']) == 0.0:
            return True
    return False


def collect_pending_queries(st):
    """Call under trades.LOCK. Returns the income windows resolve_pending would fetch right now.
    Works on a deep copy and sends nothing; the real state is untouched."""
    import copy
    _CTX.update(mode='record', queries={}, results={}, owner=threading.get_ident())
    try:
        # copy ONLY records the logic could query (not the whole history) - keeps the lock hold short
        sub = {k: [copy.deepcopy(sig) for sig in st[k] if _is_candidate(sig)] for k in ('open', 'closed')}
        resolve_pending(sub, send=False)
        return dict(_CTX['queries'])
    finally:
        _CTX.update(mode=None, queries={}, results={}, owner=None)


def fetch_queries(queries):
    """Run the collected fetches. Call with NO lock held."""
    return {key: _fetch_pnl_window(*args) for key, args in queries.items()}


def resolve_pending_prefetched(st, results, send=True):
    """Call under trades.LOCK: resolve_pending, answered from `results` (never the network)."""
    _CTX.update(mode='serve', queries={}, results=results, owner=threading.get_ident())
    try:
        return resolve_pending(st, send=send)
    finally:
        _CTX.update(mode=None, queries={}, results={}, owner=None)


def _resolve(sig, prefix, fsym, start_dt, end_dt):
    """One real-income match attempt for `prefix`. On success: stores the real $ figure and
    recomputes this prefix's own R field from it, clears any pending marker. On failure/no match:
    starts (or leaves) the pending-retry marker, marks the source 'estimate' - the caller's own
    estimate (already on the R field from whatever closed this trade) is left untouched.

    Returns (resolved, confirmed_empty): resolved=True means a genuine figure was found and
    stored (confirmed_empty is then meaningless, always False). confirmed_empty is only
    meaningful when resolved is False - True means THIS attempt's fetch succeeded but matched
    zero relevant rows (resolve_pending's deadline branch uses this to conclude "no real trade
    ever existed" -> 'paper', instead of the safer-but-wrong-here 'estimate_final' it would fall
    back to on a genuine fetch failure, where we truly don't know)."""
    cfg = _RESOLVERS[prefix]
    res = _real_pnl_window(cfg['client'], fsym, start_dt, end_dt)
    real, found = res
    if found:
        _store_costs(prefix, sig, res)
        sig[cfg['pnl_field']] = real
        sig[cfg['source_field']] = 'binance'
        sig.pop(cfg['pending_field'], None)
        risk_usd = cfg['risk_fn'](sig)
        if risk_usd:
            sig[cfg['r_field']] = real / risk_usd
        if prefix in _ENGINE_PREFIXES and not sig.get(f'{prefix}_costs_repaired_at'):
            # T0.12: the exit commission/funding rows may not have posted yet - keep re-fetching until this deadline
            sig.setdefault(f'{prefix}_income_settle_until', (end_dt + timedelta(minutes=INCOME_SETTLE_MINUTES)).isoformat())
        return True, False
    sig.setdefault(cfg['pending_field'], trades.utcnow().isoformat())
    sig[cfg['source_field']] = 'estimate'
    return False, real is not None  # real is 0.0 (never None) exactly on the confirmed-empty path


def mark_paper(sig, prefix):
    """For a close that structurally never had a real Binance position at all (the caller
    already knows this - e.g. bot.py's 'journal' prefix, a pure button/command close with no
    account_sync match) - there's no point calling Binance's income API or waiting through the
    pending/retry window for a trade that was never going to have real income behind it. Marks
    it 'paper' (📝 ورقية) immediately; the R field (already set by whatever closed the trade -
    trades.manual_close/auto_close_from_bot always set it) is left exactly as it is - "their R
    stays as estimated tracking"."""
    cfg = _RESOLVERS[prefix]
    sig[cfg['source_field']] = 'paper'
    sig.pop(cfg['pending_field'], None)
    sig.pop(cfg['pnl_field'], None)


def resolve_close(sig, prefix, fsym):
    """Called at the moment a trade closes (any of the 4 kinds) - tries the real match now, using
    this signal's own already-stored open/close timestamps. Returns True if a real figure was
    found this call, False if it's now pending (or the timestamps aren't set yet - defensive,
    should not happen for a signal this is ever called on)."""
    cfg = _RESOLVERS[prefix]
    start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
    if not start or not end:
        return False
    resolved, _ = _resolve(sig, prefix, fsym, start, datetime.fromisoformat(end))
    return resolved


def _repair_phantom_zero_binance_pnl(st):
    """Self-healing migration (same pattern as account_sync's phantom-close repair): an OLDER
    deployment's _resolve conflated "Binance income lookup found zero rows" with "the real PnL
    is confirmed zero", marking a 'real'/'journal' close's pnl_field=0.0 with source='binance' -
    and, in the SAME call, clobbering the r_field with 0.0/risk_usd too (0.0 either way). The
    real production incident: ZECUSDT SHORT (~+2.5R on price) was shown as a confirmed real
    "+0.00$" / "ROI +0.0%".

    Re-runs the SAME income lookup for any already-'binance'-sourced 'real'/'journal' record
    whose stored pnl is exactly 0.0. If it STILL finds zero relevant rows (confirmed, not a
    fetch error), reverts it to 'paper' and recomputes the R field from the signal's own stored
    exit price (trades.user_close_r) instead of leaving it at the clobbered 0.0 - this is what
    restores ZECUSDT's own ~+2.5R. A genuinely real $0.00 trade (the lookup now finds actual
    rows) is left exactly as it is; this never touches a record that has real income behind it.

    Scoped to 'real'/'journal' only (button/account_sync-driven closes, where
    trades.user_close_r's exit-price-based recompute applies) - 'exec'/'live' (the execution
    engine's own real testnet/live fills) are not realistic candidates for this specific
    conflation: a genuinely-executed order on a real exchange always has at least a COMMISSION
    row, so "confirmed zero rows" essentially never happens for them, and they have no
    equivalent price-based R fallback to recompute from here anyway."""
    reverted = []
    corrected = []
    msgs = []
    for sig in st['open'] + st['closed']:
        for prefix in ('real', 'journal'):
            cfg = _RESOLVERS[prefix]
            if sig.get(cfg['source_field']) != 'binance' or sig.get(cfg['pnl_field']) != 0.0:
                continue
            checked_field = f'{prefix}_zero_checked_at'
            if sig.get(checked_field):
                continue  # T0.1c: already settled by a SUCCESSFUL fetch - no network call every cycle
            start, end = sig.get(cfg['start_field']), sig.get(cfg['end_field'])
            if not start or not end:
                continue
            fsym = sig.get('futures') or sig['symbol']
            try:
                pnl, found = _real_pnl_window(cfg['client'], fsym, datetime.fromisoformat(start), datetime.fromisoformat(end))
            except Exception as e:
                log.warning('phantom-zero re-check failed for %s/%s: %s', fsym, prefix, e)
                continue
            if pnl is None:
                # T0.1c: the fetch FAILED (429/timeout/API down) - we do not know. Never revert a
                # possibly-real close on an unknown; leave it untouched and retry next cycle.
                continue
            if found:
                sig[checked_field] = trades.utcnow().isoformat()  # genuinely real, re-confirmed
                if pnl != 0.0:
                    # T0.1c: the stored 0.0 is WRONG - real rows sum to something else. Correct it.
                    sig[cfg['pnl_field']] = pnl
                    risk_usd = cfg['risk_fn'](sig)
                    if risk_usd:
                        sig[cfg['r_field']] = pnl / risk_usd
                    log.warning('%s: corrected a stored real-$0.00 to %+.4f for signal %s (prefix=%s)',
                                fsym, pnl, sig['id'], prefix)
                    corrected.append(fsym)
                continue
            sig.pop(cfg['pnl_field'], None)
            sig[cfg['source_field']] = 'paper'
            exit_price = sig.get('user_exit_price')
            if exit_price is not None:
                sig[cfg['r_field']] = trades.user_close_r(sig, exit_price)
            log.warning('%s: reverted a phantom real-$0.00 close on signal %s (prefix=%s) to '
                        'paper - Binance income history has no matching rows for this window',
                        fsym, sig['id'], prefix)
            reverted.append(fsym)
    if reverted:
        # T0.1c: ONE message for the whole batch (was one per record).
        syms = '، '.join(dict.fromkeys(reverted))
        msgs.append(f"⚠️ اتصحح خطأ قديم في {len(reverted)} صفقة ({syms}) - كانت باينة 'ربح/خسارة حقيقي +0.00$' غلط، "
                    f"ومفيش صفقة حقيقية على Binance في التوقيت ده أصلاً. اتحولت لـ 📝 ورقية.")
    if corrected:
        syms = '، '.join(dict.fromkeys(corrected))
        msgs.append(f"⚠️ اتصحح الربح/الخسارة الحقيقي في {len(corrected)} صفقة ({syms}) - كان متسجل +0.00$ غلط.")
    return msgs


def _recheck_late_income(st):
    """T0.1c: a record the deadline gave up on ('paper' on confirmed-empty, 'estimate_final' on a
    failed final fetch) gets re-checked once per cycle until its `<prefix>_late_check_until` passes.
    If real income has appeared, upgrade to the real figure (same fields _resolve writes). A failed
    fetch or still-empty result changes nothing. Returns the list of upgraded symbols."""
    upgraded = []
    now = trades.utcnow()
    for sig in st['open'] + st['closed']:
        fsym = sig.get('futures') or sig['symbol']
        for prefix, cfg in _RESOLVERS.items():
            until = sig.get(f'{prefix}_late_check_until')
            if not until or sig.get(cfg['source_field']) not in ('paper', 'estimate_final'):
                continue
            try:
                if now > datetime.fromisoformat(until):
                    sig.pop(f'{prefix}_late_check_until', None)  # window over - done
                    continue
                start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
                if not start or not end:
                    continue
                res = _real_pnl_window(cfg['client'], fsym, start, datetime.fromisoformat(end))
                real, found = res
            except Exception as e:
                log.warning('late-income re-check failed for %s/%s: %s', fsym, prefix, e)
                continue
            if not found:
                continue  # fetch failed (None) or still empty - leave as is
            _store_costs(prefix, sig, res)
            sig[cfg['pnl_field']] = real
            sig[cfg['source_field']] = 'binance'
            sig.pop(cfg['pending_field'], None)
            sig.pop(f'{prefix}_late_check_until', None)
            risk_usd = cfg['risk_fn'](sig)
            if risk_usd:
                sig[cfg['r_field']] = real / risk_usd
            log.warning('%s: late real income found for signal %s (prefix=%s) - upgraded to real',
                        fsym, sig.get('id'), prefix)
            upgraded.append(fsym)
    return upgraded


def _window_overlaps_another(recs, sig, prefix, fsym, start, end):
    """True if another exec/live record of the same symbol+engine has an income window that intersects this one
    (each window = entry sent .. closed + MATCH_BUFFER_MINUTES)."""
    my_end = end + timedelta(minutes=MATCH_BUFFER_MINUTES)
    cfg = _RESOLVERS[prefix]
    for o in recs:
        if o is sig or (o.get('futures') or o['symbol']) != fsym or not o.get(cfg['end_field']):
            continue
        try:
            o_start, o_end = _start_of(o, prefix), datetime.fromisoformat(o[cfg['end_field']])
        except Exception:
            continue
        if o_start and o_start < my_end and start < o_end + timedelta(minutes=MATCH_BUFFER_MINUTES):
            return True
    return False


def _recheck_settling_income(st):
    """T0.12: a resolved exec/live figure is re-fetched once per hourly cycle until `{p}_income_settle_until` (closed_at + 45 min),
    because the exit COMMISSION/FUNDING_FEE rows can post after the REALIZED_PNL row that made the first match final. Updates pnl,
    R, commission and funding when the sum changed; a failed fetch changes nothing and is retried (bounded by a 6 h grace). At the
    final fetch the marker is removed; a settled trade with no COMMISSION row at all logs a WARNING (a real fill always has one)."""
    now = trades.utcnow()
    allrecs = st['open'] + st['closed']
    for sig in allrecs:
        fsym = sig.get('futures') or sig['symbol']
        for prefix in _ENGINE_PREFIXES:
            until = sig.get(f'{prefix}_income_settle_until')
            cfg = _RESOLVERS[prefix]
            if not until or sig.get(cfg['source_field']) != 'binance':
                continue
            try:
                until_dt = datetime.fromisoformat(until)
                start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
                if not start or not end:
                    continue
                if _window_overlaps_another(allrecs, sig, prefix, fsym, start, datetime.fromisoformat(end)):
                    # the same rows could belong to the neighbouring trade: keep the first-match figure, stop re-fetching
                    log.warning('%s: signal %s (prefix=%s) overlaps another trade on the symbol - income not re-settled',
                                fsym, sig.get('id'), prefix)
                    sig.pop(f'{prefix}_income_settle_until', None)
                    continue
                res = _real_pnl_window(cfg['client'], fsym, start, datetime.fromisoformat(end))
                real, found = res
            except _NotPrefetched:
                continue
            except Exception as e:
                log.warning('income settle re-check failed for %s/%s: %s', fsym, prefix, e)
                continue
            if found:
                costs = getattr(res, 'costs', None)
                if abs(real - (sig.get(cfg['pnl_field']) or 0.0)) > 1e-9:
                    log.info('%s: income settled for signal %s (prefix=%s): %+.4f -> %+.4f', fsym, sig.get('id'), prefix,
                             sig.get(cfg['pnl_field']) or 0.0, real)
                    sig[cfg['pnl_field']] = real
                    risk_usd = cfg['risk_fn'](sig)
                    if risk_usd:
                        sig[cfg['r_field']] = real / risk_usd
                _store_costs(prefix, sig, res)
                if now > until_dt and costs is not None and costs[0] == 0.0:
                    log.warning('%s: signal %s (prefix=%s) settled with no COMMISSION row at all - the figure is gross', fsym,
                                sig.get('id'), prefix)
            if now > until_dt and (real is not None or now > until_dt + timedelta(hours=6)):
                sig.pop(f'{prefix}_income_settle_until', None)


def resolve_pending(st, send=True):
    """Called once per hourly cycle (bot.run_cycle, wrapped in try/except like account_sync.sync()
    - a failure here must never affect the signal loop). Retries every signal with a pending
    real-pnl match (any of the 4 kinds) that hasn't yet given up, for up to
    PENDING_MATCH_DEADLINE_HOURS since the close - past that, makes one final attempt and
    resolves permanently: 'paper' (📝 ورقية - no real trade ever existed, confirmed via that
    final attempt finding zero relevant rows on a SUCCESSFUL fetch) or, if that final attempt
    itself failed/errored (genuinely unknown either way), the old 'estimate_final' (stop
    retrying, stays an estimate permanently)."""
    msgs = _repair_phantom_zero_binance_pnl(st)
    upgraded = _recheck_late_income(st)
    if upgraded:
        syms = '، '.join(dict.fromkeys(upgraded))
        msgs.append(f"✅ ظهر الربح/الخسارة الحقيقي متأخر لـ {len(upgraded)} صفقة ({syms}) - اتحولت من ورقية/تقديرية لحقيقية.")
    _recheck_settling_income(st)
    _resolve_pending_core(st)
    if send:
        for m in msgs:
            telegram.send_long(m)
    return msgs


def _resolve_pending_core(st):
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
                start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
                confirmed_empty = False
                if start and end:
                    try:
                        resolved, confirmed_empty = _resolve(sig, prefix, fsym, start, datetime.fromisoformat(end))
                    except _NotPrefetched:
                        continue  # no fetch was made for this window: do NOT give up, retry next cycle
                    except Exception as e:
                        log.warning('final resolve attempt failed for %s/%s: %s', fsym, prefix, e)
                        resolved = False
                    if resolved:
                        continue  # the final attempt itself found a real figure - already stored
                sig[cfg['source_field']] = 'paper' if confirmed_empty else 'estimate_final'
                sig.pop(cfg['pending_field'], None)
                # T0.1c: income may still post late - keep re-checking for a bounded window.
                sig[f'{prefix}_late_check_until'] = (now + timedelta(hours=LATE_INCOME_RECHECK_HOURS)).isoformat()
                continue
            try:
                resolve_close(sig, prefix, fsym)
            except Exception as e:
                log.warning('resolve_pending failed for %s/%s: %s', fsym, prefix, e)


# ---- T0.12: one-off repair of closed exec/live figures that were frozen at the gross value ----

def _repair_candidates_any(st):
    """Closed exec/live trades with a usable window, whatever their source (the read-only row listing)."""
    out = []
    for sig in list(st['open']) + list(st['closed']):
        fsym = sig.get('futures') or sig['symbol']
        for prefix in _ENGINE_PREFIXES:
            cfg = _RESOLVERS[prefix]
            if sig.get(f'{prefix}_status') != 'closed':
                continue
            start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
            if not start or not end:
                continue
            end_dt = datetime.fromisoformat(end)
            out.append(dict(prefix=prefix, fsym=fsym, id=sig.get('id'), start=start, end=end_dt,
                            span_end=end_dt + timedelta(minutes=REPAIR_TAIL_MINUTES)))
    return out


def _repair_candidates(st):
    """Under trades.LOCK: closed exec/live trades with a 'binance' figure that has not been repaired yet."""
    out = []
    for sig in list(st['open']) + list(st['closed']):
        fsym = sig.get('futures') or sig['symbol']
        for prefix in _ENGINE_PREFIXES:
            cfg = _RESOLVERS[prefix]
            if (sig.get(f'{prefix}_status') != 'closed' or sig.get(cfg['source_field']) != 'binance'
                    or sig.get(f'{prefix}_costs_repaired_at') or sig.get(cfg['pnl_field']) is None):
                continue
            start, end = _start_of(sig, prefix), sig.get(cfg['end_field'])
            if not start or not end:
                continue
            end_dt = datetime.fromisoformat(end) + timedelta(minutes=REPAIR_TAIL_MINUTES)
            out.append(dict(sig=sig, prefix=prefix, fsym=fsym, id=sig.get('id'), start=start, end=datetime.fromisoformat(end),
                            span_end=end_dt, old=float(sig[cfg['pnl_field']])))
    return out


def repair_costs(st, apply=False):
    """T0.12 one-off: re-computes the real income (REALIZED_PNL + COMMISSION + FUNDING_FEE) of every closed exec/live trade with
    the corrected window (entry order sent -> closed + REPAIR_TAIL_MINUTES). DRY-RUN by default: nothing is written. With
    apply=True each changed trade gets the new pnl/R/commission/funding, `{p}_pnl_before_repair` and `{p}_costs_repaired_at`
    (so a second run is a no-op). A trade whose window overlaps another trade of the same symbol and engine is AMBIGUOUS (the
    rows could belong to either) and is left alone; a failed fetch changes nothing. The network runs with NO lock held; the
    writes re-check each record under trades.LOCK. Call WITHOUT holding trades.LOCK."""
    with trades.LOCK:
        cands = _repair_candidates(st)
    rows, counts = [], dict(checked=0, changed=0, unchanged=0, ambiguous=0, failed=0)
    plans = []
    for c in cands:
        counts['checked'] += 1
        clash = any(o is not c and o['prefix'] == c['prefix'] and o['fsym'] == c['fsym']
                    and o['start'] < c['span_end'] and c['start'] < o['span_end'] for o in cands)
        if clash:
            counts['ambiguous'] += 1
            continue
        cfg = _RESOLVERS[c['prefix']]
        res = _fetch_pnl_window(cfg['client'], c['fsym'], c['start'], c['end'], REPAIR_TAIL_MINUTES,
                                realized_cutoff=c['end'] + timedelta(minutes=MATCH_BUFFER_MINUTES))
        real, found = res
        if real is None:
            counts['failed'] += 1
            continue
        if not found or abs(real - c['old']) <= 0.005:
            counts['unchanged'] += 1
            if apply and found:
                plans.append((c, res, False))
            continue
        counts['changed'] += 1
        rows.append(dict(id=c['id'], symbol=c['fsym'], prefix=c['prefix'], old=c['old'], new=real, delta=real - c['old'],
                         ncomm=getattr(res, 'ncomm', None)))
        plans.append((c, res, True))
    if apply and plans:
        now_iso = trades.utcnow().isoformat()
        with trades.LOCK:
            for c, res, changed in plans:
                sig, prefix, cfg = c['sig'], c['prefix'], _RESOLVERS[c['prefix']]
                if (sig.get(f'{prefix}_status') != 'closed' or sig.get(cfg['source_field']) != 'binance'
                        or float(sig.get(cfg['pnl_field']) or 0.0) != c['old'] or sig.get(f'{prefix}_costs_repaired_at')):
                    continue                                    # the record moved on since the snapshot
                if changed:
                    sig[f'{prefix}_pnl_before_repair'] = c['old']
                    sig[cfg['pnl_field']] = res[0]
                    risk_usd = cfg['risk_fn'](sig)
                    if risk_usd:
                        sig[cfg['r_field']] = res[0] / risk_usd
                    _store_costs(prefix, sig, res)
                sig[f'{prefix}_costs_repaired_at'] = now_iso
                sig.pop(f'{prefix}_income_settle_until', None)
    return dict(applied=bool(apply), rows=rows, delta_usd=sum(r['delta'] for r in rows), **counts)


def repair_rows_text(st, symbol, n=3, limit_rows=40):
    """T0.12b diagnostic (READ-ONLY): every raw income row (all types) inside the repair window of the last `n` closed exec/live trades
    of `symbol`, with the window bounds. Call WITHOUT holding trades.LOCK."""
    symbol = symbol.upper()
    with trades.LOCK:
        cands = [c for c in _repair_candidates_any(st) if c['fsym'] == symbol]
    cands = sorted(cands, key=lambda c: c['end'])[-n:]
    if not cands:
        return f'🔎 صفوف الدخل - {symbol}: مفيش صفقات لايف/تستنت مقفولة على العملة دي'
    out = [f'🔎 صفوف الدخل - {symbol} (آخر {n} صفقات)']
    for c in cands:
        client = _RESOLVERS[c['prefix']]['client']
        start_ms = int(c['start'].replace(tzinfo=timezone.utc).timestamp() * 1000)
        end_ms = int(c['span_end'].replace(tzinfo=timezone.utc).timestamp() * 1000)
        try:
            rows = sorted(client.income_paginated(symbol=symbol, start_ms=start_ms, end_ms=end_ms), key=lambda r: int(r['time']))
        except Exception as e:  # noqa: BLE001
            out.append(f"{c['prefix']} {c['id']}: فشل جلب الدخل ({e.__class__.__name__})")
            continue
        out.append(f"{c['prefix']} {c['id']}: من {c['start'].isoformat()} إلى {c['span_end'].isoformat()} (UTC) | {len(rows)} صف")
        for r in rows[:limit_rows]:
            ts = datetime.fromtimestamp(int(r['time']) / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            out.append(f"  {ts} {r.get('incomeType')} {r.get('asset')} {r.get('income')}")
        if len(rows) > limit_rows:
            out.append(f'  ... و {len(rows) - limit_rows} كمان')
    return '\n'.join(out)


def repair_text(rep, limit=30):
    head = '🧾 إصلاح العمولات (اتنفذ)' if rep['applied'] else '🧾 إصلاح العمولات (تجربة بدون تنفيذ - ولا حاجة اتغيرت)'
    lines = [head,
             f"صفقات اتفحصت: {rep['checked']} | هتتغير: {rep['changed']} | من غير تغيير: {rep['unchanged']} | "
             f"غامضة (تداخل): {rep['ambiguous']} | فشل الجلب: {rep['failed']}",
             f"فرق إجمالي: {rep['delta_usd']:+.2f}$"]
    for r in rep['rows'][:limit]:
        lines.append(f"{r['symbol']} {r['prefix']}: {r['old']:+.2f}$ → {r['new']:+.2f}$ ({r['delta']:+.2f}$) | عمولات: {r.get('ncomm')}")
    if len(rep['rows']) > limit:
        lines.append(f"... و {len(rep['rows']) - limit} كمان")
    if not rep['applied'] and rep['changed']:
        lines.append('للتنفيذ الفعلي ابعت: /repair_costs apply')
    return '\n'.join(lines)


# ---- A12: user_R of a manual close on a 1000x symbol (price-scale bug) ----

USER_R_SUSPECT = 20.0           # |user_R| above this on a 1000x / 1,000,000x symbol is a scale error, never a real result (the stop is 1R)


def repair_user_r(st, apply=False):
    """A12 one-off, DRY-RUN by default: lists the closed user-layer records of 1000x / 1,000,000x symbols (price_scale != 1) whose |user_R| > USER_R_SUSPECT, i.e. a manual close
    whose FUTURES-scale exit price was compared with the SPOT-scale entry/SL. For each one the correct R is re-computed from the stored exit price converted to the spot scale
    (trades.spot_price + trades.user_close_r). Only a record whose re-computed |R| is plausible (<= USER_R_SUSPECT) and whose R is price-based (not taken from Binance income)
    is changed, and only with apply=True: user_R, user_exit_price are replaced, the old values are kept in user_R_before_repair / user_exit_price_before_repair and
    user_R_repaired_at is set (a second run is a no-op). Pure arithmetic, no network. Call WITHOUT holding trades.LOCK."""
    rows, skipped = [], []
    with trades.LOCK:
        for sig in st['open'] + st['closed']:
            r = sig.get('user_R')
            if (sig.get('price_scale') or 1) == 1 or trades.status(sig) != 'closed' or r is None or abs(r) <= USER_R_SUSPECT or sig.get('user_R_repaired_at'):
                continue
            px = sig.get('user_exit_price')
            sym = sig.get('futures') or sig['symbol']
            if px is None or sig.get('real_pnl_source') == 'binance' or sig.get('journal_pnl_source') == 'binance':
                skipped.append(dict(id=sig['id'], symbol=sym, old=r, why='R from Binance income or no exit price'))
                continue
            ref = sig.get('entry_fut') or (sig.get('entry') or 0) * (sig.get('price_scale') or 1)
            if not ref or not (0.5 * ref <= abs(px) <= 2 * ref * 20):
                skipped.append(dict(id=sig['id'], symbol=sym, old=r, why='stored exit price is not futures scale'))
                continue
            try:
                new_px = trades.spot_price(sig, px)
                new_r = trades.user_close_r(sig, new_px)
            except Exception:  # noqa: BLE001
                skipped.append(dict(id=sig['id'], symbol=sym, old=r, why='cannot recompute'))
                continue
            if not math.isfinite(new_r) or abs(new_r) > USER_R_SUSPECT:
                skipped.append(dict(id=sig['id'], symbol=sym, old=r, why=f'recomputed R still implausible ({new_r})'))
                continue
            rows.append(dict(id=sig['id'], symbol=sym, old=r, new=new_r, old_px=px, new_px=new_px, closed_at=sig.get('user_closed_at')))
            if apply:
                sig['user_R_before_repair'] = r
                sig['user_exit_price_before_repair'] = px
                sig['user_R'] = new_r
                sig['user_exit_price'] = new_px
                sig['user_R_repaired_at'] = trades.utcnow().isoformat()
    return dict(applied=bool(apply), rows=rows, skipped=skipped)


def repair_user_r_text(rep, limit=30):
    head = '🧾 إصلاح R للإغلاق اليدوي (اتنفذ)' if rep['applied'] else '🧾 إصلاح R للإغلاق اليدوي (تجربة بدون تنفيذ - ولا حاجة اتغيرت)'
    lines = [head, f"هتتصلح: {len(rep['rows'])} | مش هتتصلح: {len(rep['skipped'])}"]
    for r in rep['rows'][:limit]:
        lines.append(f"{r['symbol']} {r['id']}: {r['old']:+.2f}R → {r['new']:+.2f}R | {r.get('closed_at')}")
    for r in rep['skipped'][:limit]:
        lines.append(f"{r['symbol']} {r['id']}: {r['old']:+.2f}R | اتخطت: {r['why']}")
    if not rep['rows'] and not rep['skipped']:
        lines.append('مفيش أي صفقة 1000x بنتيجة غير منطقية (|R| > 20).')
    if not rep['applied'] and rep['rows']:
        lines.append('للتنفيذ الفعلي ابعت: /repair_user_r apply')
    return '\n'.join(lines)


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


# ---- /trades and /export_trades (A4) ----

CSV_PATH = os.path.join(config.DATA_DIR, 'trades_export.csv')
_CSV_COLUMNS = ('section', 'date_local', 'symbol', 'side', 'entry', 'avg_exit', 'exit_plan',
                'pnl_usd', 'pnl_source', 'roi_pct', 'account_pct', 'r', 'duration_hours',
                'signal_id', 'order_ids', 'entry_slippage_bps', 'commission_usd', 'funding_usd', 'exit_reason')


def _duration_hours(sig, start_field, end_field):
    try:
        start = datetime.fromisoformat(sig[start_field])
        end = datetime.fromisoformat(sig[end_field])
    except Exception:
        return None
    return (end - start).total_seconds() / 3600


def _manual_pnl_and_source(sig):
    """'real' (account_sync-matched) wins over 'journal' (pure button/paper) if somehow both are
    set - a signal is only ever one or the other in practice (see trades.apply_plan_leg's own
    real-position guard). Falls back to the R-based estimate (always available - every layer-B
    close path sets user_R) if neither real figure has resolved yet."""
    if sig.get('real_pnl_usdt') is not None:
        return sig['real_pnl_usdt'], sig.get('real_pnl_source', 'binance')
    if sig.get('journal_pnl_usdt') is not None:
        return sig['journal_pnl_usdt'], sig.get('journal_pnl_source', 'binance')
    estimate = sig['user_R'] * sig.get('balance_at_entry', config.ACCOUNT_BALANCE) * trades.risk_pct(sig) / 100
    return estimate, sig.get('real_pnl_source') or sig.get('journal_pnl_source') or 'estimate'


def _engine_pnl_and_source(sig, p):
    pnl = sig.get(f'{p}_realized_pnl_usdt')
    return pnl, sig.get(f'{p}_pnl_source', 'binance' if pnl is not None else 'estimate')


def _order_ids_for(sig, p):
    ids = [sig.get(f'{p}_sl_client_algo_id')] + [sig.get(f'{p}_{leg}_client_id') for leg in ('tp1', 'tp2', 'tp3')]
    return ';'.join(i for i in ids if i)


def _engine_row(sig, p, section):
    """One /trades row for an execution-engine close ('exec'=testnet, 'live'=live). avg_exit is
    reconstructed from the real PnL (entry +/- pnl/qty, signed by side) since the engine tracks
    per-leg fill prices but not a single aggregate exit price - an approximation that folds in
    commission/funding along with price movement, close enough for display; the PnL figure
    itself (not this derived price) is the authoritative one."""
    entry = sig.get(f'{p}_entry_price')
    qty = sig.get(f'{p}_qty')
    pnl, source = _engine_pnl_and_source(sig, p)
    s = 1 if sig['side'] == 'LONG' else -1
    avg_exit = (entry + s * (pnl / qty)) if (entry and qty and pnl is not None) else None
    return dict(section=section, date=sig.get(f'{p}_closed_at'), symbol=sig.get('futures') or sig['symbol'],
               side=sig['side'], entry=entry, avg_exit=avg_exit, plan=trades.exit_plan(sig),
               pnl=pnl, source=source, roi=roi_pct(sig, p, pnl) if pnl is not None else None,
               acct=account_pct(sig, pnl) if pnl is not None else None, r=sig.get(f'{p}_realized_R'),
               duration=_duration_hours(sig, f'{p}_opened_at', f'{p}_closed_at'),
               signal_id=sig['id'], order_ids=_order_ids_for(sig, p),
               slippage_bps=sig.get(f'{p}_entry_slippage_bps'), commission=sig.get(f'{p}_commission_usdt'),
               funding=sig.get(f'{p}_funding_usdt'), exit_reason=sig.get(f'{p}_exit_reason') or '')       # SL | TP1 | TP2 | TP3 | TP+TIME | TIME | PANIC | OTHER (blank = trade closed before the exit legs were recorded)


def _manual_row(sig):
    """One /trades row for a layer-B close never executed by the live engine (button/command,
    the plan-driven auto-close, or the bot-layer mirror) - whether or not account_sync matched it
    to a real position (that only changes WHERE the $ figure comes from, see
    _manual_pnl_and_source)."""
    pnl, source = _manual_pnl_and_source(sig)
    prefix = 'real' if sig.get('real_entry_price') is not None else 'journal'
    return dict(section='manual', date=sig.get('user_closed_at'), symbol=sig.get('futures') or sig['symbol'],
               side=sig['side'], entry=sig.get('real_entry_price', sig['entry']),
               avg_exit=(trades.display_price(sig, sig.get('user_exit_price')) if sig.get('real_entry_price') is not None else sig.get('user_exit_price')), plan=trades.exit_plan(sig),      # A12: a real-matched row's entry is the futures fill, so its exit is shown futures-scale too
               pnl=pnl, source=source, roi=roi_pct(sig, prefix, pnl), acct=account_pct(sig, pnl),
               r=sig.get('user_R'), duration=_duration_hours(sig, 'user_taken_at', 'user_closed_at'),
               signal_id=sig['id'], order_ids='', exit_reason='manual')


def _rows_for_scope(st, scope):
    """scope 'real': (bot_rows, manual_rows) - 'testnet': just the single testnet list.
    Section membership avoids double-counting a CONFIRM/AUTO trade that has both a live-engine
    result AND independent layer-B bookkeeping: the bot section claims any signal the live engine
    itself closed; the manual section explicitly excludes those."""
    all_sigs = st['open'] + st['closed']
    if scope == 'testnet':
        return [_engine_row(s, 'exec', 'testnet') for s in all_sigs if s.get('exec_status') == 'closed']
    bot_sigs = [s for s in all_sigs if s.get('live_status') == 'closed']
    manual_sigs = [s for s in all_sigs if trades.status(s) == 'closed' and s.get('user_R') is not None
                   and s.get('live_status') != 'closed']
    return [_engine_row(s, 'live', 'bot') for s in bot_sigs], [_manual_row(s) for s in manual_sigs]


def _apply_period(rows, count_or_period):
    """count_or_period: an int (last N, by recency) or 'week'/'month'/'all'. Returns oldest-first
    (display/export order) - rows without a parseable date sort last and are always kept (a
    pending close, e.g., shouldn't vanish from the list just because its date field is None)."""
    dated = [r for r in rows if r['date']]
    undated = [r for r in rows if not r['date']]
    dated.sort(key=lambda r: r['date'], reverse=True)
    if count_or_period == 'all':
        picked = dated
    elif count_or_period == 'week':
        cut = trades.utcnow() - timedelta(days=7)
        picked = [r for r in dated if datetime.fromisoformat(r['date']) >= cut]
    elif count_or_period == 'month':
        cut = trades.utcnow() - timedelta(days=30)
        picked = [r for r in dated if datetime.fromisoformat(r['date']) >= cut]
    else:
        picked = dated[:int(count_or_period)]
    return list(reversed(picked)) + undated


def _fmt_row(row):
    try:
        date_txt = trades.local(datetime.fromisoformat(row['date'])) if row['date'] else '؟'
    except Exception:
        date_txt = '؟'
    if row['source'] == 'paper':
        pnl_txt = '📝 ورقية (مفيش صفقة على Binance)'
    elif row['pnl'] is None:
        pnl_txt = 'قيد التأكيد (هيتحدث لاحقاً)'
    else:
        pnl_txt = f"{row['pnl']:+.2f}$"
        if row['source'] in ('estimate', 'estimate_final'):
            pnl_txt += ' ≈ تقديري'
    roi_txt = f"{row['roi']:+.1f}%" if row['roi'] is not None else '؟'
    acct_txt = f"{row['acct']:+.2f}%" if row['acct'] is not None else '؟'
    r_txt = f"{row['r']:+.2f}R" if row['r'] is not None else '؟'
    dur_txt = f"{row['duration']:.1f}h" if row['duration'] is not None else '؟'
    plan_label = trades.EXIT_PLAN_LABELS.get(row['plan'], row['plan'])
    entry_txt = f"{row['entry']:.6g}" if row['entry'] is not None else '؟'
    exit_txt = f"{row['avg_exit']:.6g}" if row['avg_exit'] is not None else '؟'
    return (f"• {row['symbol']} {row['side']} | {date_txt} | {entry_txt} → {exit_txt} | {plan_label}\n"
            f"  {pnl_txt} | ROI {roi_txt} | الحساب {acct_txt} | {r_txt} | {dur_txt}")


def _section_text(rows, title):
    if not rows:
        return f'{title} (0)\nلسه مفيش صفقات.'
    n = len(rows)
    r_vals = [r['r'] for r in rows if r['r'] is not None]
    wins = sum(1 for r in r_vals if r > 0)
    avg_r = (sum(r_vals) / len(r_vals)) if r_vals else 0.0
    real_total = sum(r['pnl'] for r in rows if r['pnl'] is not None and r['source'] == 'binance')
    est_total = sum(r['pnl'] for r in rows if r['pnl'] is not None and r['source'] in ('estimate', 'estimate_final'))
    # 'paper' rows (no real Binance position ever existed) are deliberately excluded from BOTH
    # totals above - counted separately instead, so a paper trade can never masquerade as money
    # actually made/lost on the real account.
    paper_n = sum(1 for r in rows if r['source'] == 'paper')
    totals = f'الحقيقي: {real_total:+.2f}$'
    if est_total:
        totals += f' | التقديري: {est_total:+.2f}$'
    lines = [f'{title} ({n})',
             f'كسبانة: {wins}/{len(r_vals)} ({(wins / len(r_vals) * 100) if r_vals else 0:.0f}%) | متوسط: {avg_r:+.3f}R',
             totals]
    if paper_n:
        lines.append(f'حقيقي/تقديري: {n - paper_n} | 📝 ورقي (مفيش صفقة): {paper_n}')
    lines.append('')
    lines += [_fmt_row(r) for r in rows]
    return '\n'.join(lines)


def trades_text(st, scope='real', count_or_period=20):
    """scope: 'real' (🤖 البوت + 👤 يدوي sections) or 'testnet' (single 🧪 section). count_or_period:
    an int (default 20, last N by recency) or 'week'/'month'/'all'."""
    if scope == 'testnet':
        rows = _apply_period(_rows_for_scope(st, 'testnet'), count_or_period)
        return _section_text(rows, '🧪 صفقات Testnet')
    bot_rows, manual_rows = _rows_for_scope(st, 'real')
    bot_rows = _apply_period(bot_rows, count_or_period)
    manual_rows = _apply_period(manual_rows, count_or_period)
    return (_section_text(bot_rows, '🤖 البوت (حقيقي)') + '\n\n' + _section_text(manual_rows, '👤 يدوي'))


def export_csv(st):
    """Writes every closed REAL trade (bot + manual, unbounded by /trades' display count) to
    CSV_PATH, fresh each call. Returns the path."""
    bot_rows, manual_rows = _rows_for_scope(st, 'real')
    rows = sorted(bot_rows + manual_rows, key=lambda r: r['date'] or '')
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    with open(CSV_PATH, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(_CSV_COLUMNS)
        for r in rows:
            date_local = trades.local_dt(r['date']).isoformat() if r['date'] else ''
            writer.writerow([r['section'], date_local, r['symbol'], r['side'], r['entry'], r['avg_exit'],
                            r['plan'], r['pnl'], r['source'], r['roi'], r['acct'], r['r'], r['duration'],
                            r['signal_id'], r['order_ids'], r.get('slippage_bps'), r.get('commission'),
                            r.get('funding'), r.get('exit_reason', '')])
    return CSV_PATH
