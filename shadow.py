"""T1.2 shadow runner: champion BASELINE + up to 3 challengers, hypothetical books only.

What it does, once per hourly cycle, AFTER all live work (entries, exits, reconcile) and OUTSIDE the trades lock:
  * every book (the champion baseline + each active challenger) turns the cycle's feature frame into hypothetical signals,
    opens them with the SAME rules as the live bot layer (trades.new_signal / trades.update: identical SL/TP1-3/48 h semantics),
    one position per coin and the live MAX_OPEN cap inside the book only, and tracks them to close;
  * costs: every closed hypothetical trade also gets net_R = realized_R - cost_r(sig), ONE cost function for every book
    (the live bot layer carries no fees/slippage, the training label bakes in SHADOW_COST_FRAC), so books are compared like for like;
  * a signal-rate monitor (24 h / 7 d, band, 3 consecutive UTC days) per book; the champion only ever gets a message.

What it can NOT do (tests/test_shadow.py): it imports no telegram / execution / bot / network module, never reads or writes the
live state file or the trades lock, never sends a signal, never counts toward any limit. Its only outbound channel is the injected
`alert_fn`, used for at most ONE health message per book per UTC day, always labelled with LABEL.

Hard budget: the hour runs in ONE worker thread; the caller waits at most `budget_s` for it, then returns (status 'timeout') and
sets an abort flag. A thread cannot be killed, so the worker stops at its next phase boundary and persists nothing from the aborted
hour; while it is still alive the next hour is skipped (status 'busy'). The live cycle therefore never waits longer than the budget.
"""
import json
import logging
import os
import threading
import time

import numpy as np
import pandas as pd

import config
import registry as R
import shadow_committee as SCM
import trades

log = logging.getLogger('shadow')

LABEL = '🧪 ظل | '
CHAMPION = 'champion'
CHAMPION_NAME_AR = 'الموديل الحالي'
NO_DATA_CYCLES = 6                  # same rule as the live bot layer: this many cycles without candles force-close the hypothetical trade
MAX_CLOSED_KEPT = 2000
MAX_GAPS = 200
_TAIL_BYTES = 256 * 1024


class _Defer(Exception):
    """T1.3f: the futures frame of this hour is not written yet - the book is scored later by the deferred-hour thread (never waited for by the hook)."""

    def __init__(self, key):
        super().__init__('deferred')
        self.key = key


class _Abort(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _Bad(Exception):
    """A challenger produced something unusable (not an exception of the model itself)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------- cost model (one function for every book)
def cost_r(sig):
    """Round-trip fees+slippage (SHADOW_COST_FRAC of price) expressed in R for this trade: frac / (|entry - sl| / entry)."""
    entry = float(sig['entry'])
    risk_frac = abs(entry - float(sig['sl'])) / entry if entry else 0.0
    return config.SHADOW_COST_FRAC / risk_frac if risk_frac > 0 else 0.0


def net_r(sig):
    return float(sig['realized_R']) - cost_r(sig)


def book_stats(st):
    closed = st.get('closed') or []
    n = len(closed)
    if not n:
        return dict(n=0, open=len(st.get('open') or []), mean_R=float('nan'), mean_net_R=float('nan'))
    return dict(n=n, open=len(st.get('open') or []), mean_R=float(np.mean([c['realized_R'] for c in closed])),
                mean_net_R=float(np.mean([c['net_R'] for c in closed])))


# ---------------------------------------------------------------------------- messages (Arabic, logical order, always labelled)
def suspend_text(book_id, n):
    return f'{LABEL}{book_id}: اتوقف تلقائي بعد {n} مرات فشل ورا بعض. مفيش أي تأثير على التداول الحقيقي.'


def drift_text(book_id, rate, lo, hi, days, burst=None):
    name = CHAMPION_NAME_AR if book_id == CHAMPION else book_id
    tail = '' if burst is None else f' ساعات الاندفاع (أكتر من 50% من العملات): {burst * 100:.0f}%.'
    return (f'{LABEL}{name}: معدل الإشارات (متوسط 7 أيام) {rate * 100:.1f}% برّه النطاق ({lo * 100:.1f}%–{hi * 100:.1f}%) '
            f'من {days} أيام ورا بعض.{tail} للمراقبة بس.')


# ---------------------------------------------------------------------------- signal-rate monitor (pure)
RATE_WINDOW_DAYS = 7           # the signal-rate monitor judges a ROLLING 7-day mean, not a day (a regime-timing model fires 0 % for days and ~100 % in bursts)
RATE_WINDOW_MIN_CYCLES = 48    # fewer scored hours than this in the window = unknown (restarts / outages)
BURST_FRAC = 0.5               # a 'burst hour' = more than this share of the eligible coins signal at once


def rate_observe(rs, ts, cand, eligible, lo, hi, days, min_cycles):
    """Feeds one cycle (cand = coins with edge > 0, eligible = coins scored) into the per-UTC-day tally `rs` (a plain dict that the
    caller persists). When a NEW day starts the previous day joins a rolling window of the last RATE_WINDOW_DAYS days and the WINDOW is judged:
    rate = window candidates / window eligible coin-hours (also stored: `burst_share` = share of scored hours with > BURST_FRAC of the eligible
    coins signalling - information, never a trigger); outside [lo, hi] for `days` consecutive judged days -> 'drift' (once); back inside for one
    judged day -> 'recovered' (re-arms). A day with fewer than `min_cycles` cycles is not added to the window, and a window with fewer than
    RATE_WINDOW_MIN_CYCLES hours is unknown: it neither extends nor resets the count. Returns 'drift' | 'recovered' | None."""
    day = pd.Timestamp(ts).strftime('%Y-%m-%d')
    cur = rs.get('cur')
    ev = None
    if cur and cur['day'] != day:
        ev = _judge_day(rs, cur, lo, hi, days, min_cycles)
        cur = None
    if cur is None:
        cur = {'day': day, 'cand': 0, 'elig': 0, 'cycles': 0}
    cur['cand'] += int(cand)
    cur['elig'] += int(eligible)
    cur['cycles'] += 1
    if int(eligible) > 0 and int(cand) / int(eligible) > BURST_FRAC:
        cur['burst'] = cur.get('burst', 0) + 1
    rs['cur'] = cur
    return ev


def _judge_day(rs, cur, lo, hi, days, min_cycles):
    if cur['cycles'] < min_cycles or cur['elig'] <= 0:
        return None
    win = rs.setdefault('win', [])                    # [day, cand, elig, cycles, burst_hours] of the last RATE_WINDOW_DAYS judged-quality days
    win.append([cur['day'], cur['cand'], cur['elig'], cur['cycles'], cur.get('burst', 0)])
    day0 = pd.Timestamp(cur['day'])
    rs['win'] = win = [w for w in win if 0 <= (day0 - pd.Timestamp(w[0])).days < RATE_WINDOW_DAYS][-RATE_WINDOW_DAYS:]       # 7 CALENDAR days: outage days age out, a gap never stretches the window
    cyc, elig = sum(w[3] for w in win), sum(w[2] for w in win)
    if cyc < RATE_WINDOW_MIN_CYCLES or elig <= 0:
        return None
    rate = sum(w[1] for w in win) / elig
    rs['last_rate'] = rate
    rs['burst_share'] = sum(w[4] for w in win) / cyc
    rs.setdefault('days', []).append([cur['day'], round(rate, 5), cyc])
    rs['days'] = rs['days'][-7:]
    if rate < lo or rate > hi:
        rs['out_days'] = rs.get('out_days', 0) + 1
        if rs['out_days'] >= days and not rs.get('drift'):
            rs['drift'] = True
            return 'drift'
        return None
    rs['out_days'] = 0
    if rs.get('drift'):
        rs['drift'] = False
        return 'recovered'
    return None


# ---------------------------------------------------------------------------- files
def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return o.isoformat()
    raise TypeError(f'not serializable: {type(o).__name__}')


def _atomic_write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _append_lines(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        for ln in lines:
            f.write(ln + '\n')
        f.flush()
        os.fsync(f.fileno())


def _tail_ids(path):
    """ids already present in the tail of a signals.jsonl (used to flush log_pending without duplicating after a crash)."""
    ids = set()
    try:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            f.seek(max(0, size - _TAIL_BYTES))
            for ln in f.read().decode('utf-8', 'replace').splitlines():
                try:
                    ids.add(json.loads(ln).get('id'))
                except ValueError:
                    continue
    except OSError:
        pass
    return ids


def _new_state():
    return {'open': [], 'closed': [], 'last_cycle': None, 'last_t': None, 'fails': 0, 'gaps': [], 'rate': {},
            'log_pending': [], 'last_alert_day': None, 'suppressed': 0}


class _LgbModel:
    """Default loader product: LightGBM text models + meta.json (thresholds, feature list) of a registered version."""

    def __init__(self, d):
        import lightgbm as lgb
        with open(os.path.join(d, 'meta.json'), encoding='utf-8') as f:
            meta = json.load(f)
        self.features = list(meta['features'])
        self.thrL, self.thrS = float(meta['thr_L']), float(meta['thr_S'])
        self._mL = lgb.Booster(model_file=os.path.join(d, 'model_L.txt'))
        self._mS = lgb.Booster(model_file=os.path.join(d, 'model_S.txt'))

    def predict(self, X):
        X = X[self.features]
        return self._mL.predict(X), self._mS.predict(X)


def _default_loader(entry, d):
    return _LgbModel(d)


def _rss_mb():
    """Current resident set in MB (Linux); None where unavailable (then no RSS cap can be enforced)."""
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    return int(line.split()[1]) / 1024.0
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------------------------------------------------------------------------- the runner
def _brain_capture(sig, X, idx, side, features):
    """A48 (BRAIN_SHADOW): store on the champion's hypothetical trade the feature values the loaded brain winners name, validated against the champion
    MODEL's feature list, and which winners (id -> rule hash) were loaded - a winner is scored only on trades opened while it was loaded. Never raises;
    the champion book itself is unchanged (extra fields only)."""
    try:
        import brain_overlay
        if not features:
            return
        ws = [w for w in brain_overlay.load(list(features)) if not w['invalid']]
        needs = sorted({f for w in ws for f in w['needs']})
        if needs:
            sig['brain_cap'] = brain_overlay.capture(X.loc[idx], side, needs)
            sig['brain_w'] = {w['id']: w['sha'] for w in ws}
    except Exception as e:  # noqa: BLE001
        log.warning('shadow: brain capture skipped (%s)', e.__class__.__name__)


class Runner:
    def __init__(self, registry=None, root=None, model_loader=None, budget_s=None, fail_limit=None, max_rss_mb=None, rss_fn=None):
        self.registry = registry if registry is not None else R.Registry()
        self.root = root or os.path.join(config.DATA_DIR, 'shadow')
        self._loader = model_loader or _default_loader
        self._budget_s, self._fail_limit, self._max_rss = budget_s, fail_limit, max_rss_mb
        self._rss_fn = rss_fn or _rss_mb
        self._models = {}
        self._worker = None
        self._deferred = {}                      # T1.3f: book id -> {'c': context, 'deadline': epoch s}
        self._def_lock = threading.Lock()
        self._poller = None
        self._book_locks = {}
        self._book_locks_guard = threading.Lock()
        self._models_lock = threading.Lock()
        self._clock = time.time
        self._sleep = time.sleep

    # config read at call time so tests / a redeploy flag change take effect without re-creating the runner
    @property
    def budget_s(self):
        return float(self._budget_s if self._budget_s is not None else config.SHADOW_BUDGET_S)

    @property
    def fail_limit(self):
        return int(self._fail_limit if self._fail_limit is not None else config.SHADOW_FAIL_LIMIT)

    @property
    def max_rss(self):
        return float(self._max_rss if self._max_rss is not None else config.SHADOW_MAX_RSS_MB)

    # ------------------------------------------------------------------ state files
    def _dir(self, book):
        return os.path.join(self.root, book)

    def _state_path(self, book):
        return os.path.join(self._dir(book), 'state.json')

    def _load(self, book):
        """(state, corrupt). A corrupt file is quarantined and ONLY this book restarts empty."""
        p = self._state_path(book)
        if not os.path.exists(p):
            return _new_state(), False
        try:
            with open(p, encoding='utf-8') as f:
                st = json.load(f)
            if not isinstance(st, dict) or not isinstance(st.get('open'), list) or not isinstance(st.get('closed'), list):
                raise ValueError('shape')
            base = _new_state()
            base.update(st)
            return base, False
        except Exception:  # noqa: BLE001
            try:
                os.replace(p, f'{p}.corrupt-{int(time.time())}')
            except OSError:
                pass
            log.warning('shadow book %s: state file corrupt - quarantined, the book restarts empty', book)
            return _new_state(), True

    def _save(self, book, st):
        st['closed'] = st['closed'][-MAX_CLOSED_KEPT:]
        st['gaps'] = st['gaps'][-MAX_GAPS:]
        _atomic_write(self._state_path(book), json.dumps(st, default=_json_default))

    # ------------------------------------------------------------------ public API
    def join(self, timeout=None):
        w = self._worker
        if w is not None:
            w.join(timeout)
        p = self._poller
        if p is not None:
            p.join(timeout)

    def _book_lock(self, bid):
        with self._book_locks_guard:
            return self._book_locks.setdefault(bid, threading.Lock())

    def run_hour(self, ctx):
        """Never raises. Returns {'status': 'ok'|'busy'|'timeout'|'error', 'books': {book_id: 'ok'|'idempotent'|'fail:<reason>'}}."""
        try:
            w = self._worker
            if w is not None and w.is_alive():
                log.warning('shadow: the previous hour is still running - skipping this hour')
                return {'status': 'busy', 'books': {}}
            c = self._prepare(ctx)
        except Exception as e:  # noqa: BLE001
            log.warning('shadow: bad input (%s)', e.__class__.__name__)
            return {'status': 'error', 'books': {}}
        out = {'status': 'ok', 'books': {}}
        abort = threading.Event()
        deadline = time.monotonic() + self.budget_s
        t = threading.Thread(target=self._work, args=(c, out, abort, deadline), daemon=True, name='shadow-hour')
        self._worker = t
        try:
            t.start()
            t.join(self.budget_s)
        except Exception as e:  # noqa: BLE001
            log.warning('shadow: could not run the worker (%s)', e.__class__.__name__)
            return {'status': 'error', 'books': {}}
        if t.is_alive():
            abort.set()
            log.warning('shadow: budget of %.0fs exceeded for cycle %s - shadow skipped for this hour', self.budget_s, c['cycle_id'])
            return {'status': 'timeout', 'books': dict(out['books'])}
        return {'status': out['status'], 'books': dict(out['books'])}

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _prepare(ctx):
        for k in ('cycle_id', 'last_closed', 'X', 'data', 'info'):
            if ctx is None or k not in ctx:
                raise ValueError(f'missing {k}')
        if not isinstance(ctx['X'], pd.DataFrame) or not isinstance(ctx['data'], dict):
            raise ValueError('bad types')
        return dict(cycle_id=str(ctx['cycle_id']), last_closed=pd.Timestamp(ctx['last_closed']), X=ctx['X'].copy(),
                    data=dict(ctx['data']), info=dict(ctx['info']), stale=bool(ctx.get('stale')), blocked=bool(ctx.get('blocked')),
                    max_open=int(ctx.get('max_open', config.MAX_OPEN)), alert_fn=ctx.get('alert_fn'),
                    model_version=ctx.get('model_version'), champion_meta=ctx.get('champion_meta'), champion_features=ctx.get('champion_features'),
                    fut_take=ctx.get('fut_take'), fut_poll=ctx.get('fut_poll'), fut_data=ctx.get('fut_data'), _fut_cache={},
                    champion_trained_at=ctx.get('champion_trained_at'), _cm_cache={})

    def _check(self, abort, deadline):
        if abort.is_set() or time.monotonic() > deadline:
            raise _Abort('budget')
        cap = self.max_rss
        if cap > 0:
            rss = self._rss_fn()
            if rss is not None and rss > cap:
                raise _Abort('rss')

    def _work(self, c, out, abort, deadline):
        try:
            if c['champion_meta']:
                try:
                    self.registry.ensure_champion(c['champion_meta'], kind='spot')
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: champion registration failed (%s)', e.__class__.__name__)
            books = [CHAMPION]
            for e in self.registry.active_challengers():
                if SCM.is_committee(e):                    # A65: one entry = the two books C1 / C2; never scored (nor suspended) while SHADOW_COMMITTEE is off
                    if config.SHADOW_COMMITTEE:
                        books += [SCM.book_id(e['id'], k) for k in SCM.KINDS]
                    continue
                books.append(e['id'])
            stop = False
            for bid in books:
                if stop:
                    self._record_failure(bid, 'budget_skipped', c, count=False)
                    out['books'][bid] = 'fail:budget_skipped'
                    continue
                out['books'][bid], stop = self._guarded(bid, c, abort, deadline)
        except Exception as e:  # noqa: BLE001
            log.exception('shadow worker crashed')
            out['status'] = 'error'
            out['error'] = e.__class__.__name__

    def _guarded(self, bid, c, abort, deadline):
        """One book of one hour with the usual failure handling. Returns (status, stop). A futures book whose frame is not written yet is DEFERRED
        (status 'deferred'): nothing is persisted now, the deferred-hour thread scores it as soon as the frame exists (or records the gap at the deadline)."""
        lock = self._book_lock(bid)
        while not lock.acquire(timeout=0.5):                      # the deferred-hour thread may be scoring this book: never wait past the hour's own budget
            if abort.is_set() or time.monotonic() > deadline:
                log.warning('shadow: book %s is busy with a deferred hour - this hour skipped (not counted as a failure)', bid)
                return 'fail:book_busy', False
        try:
            try:
                return self._one(bid, c, abort, deadline), False
            except _Defer:
                try:
                    self._register_deferred(bid, c)
                except Exception as e:  # noqa: BLE001
                    self._record_failure(bid, f'defer_failed:{e.__class__.__name__}', c, count=False)
                    return 'fail:defer_failed', False
                return 'deferred', False
            except _Abort as a:
                self._record_failure(bid, a.reason, c)
                return f'fail:{a.reason}', a.reason == 'budget'
            except _Bad as b:
                self._record_failure(bid, b.reason, c)
                return f'fail:{b.reason}', False
            except Exception as e:  # noqa: BLE001
                self._record_failure(bid, f'error:{e.__class__.__name__}', c)
                return f'fail:error:{e.__class__.__name__}', False
        finally:
            lock.release()

    # ------------------------------------------------------------------ T1.3f: deferred futures hours
    def _hour_close_epoch(self, lc):
        t = pd.Timestamp(lc) + pd.Timedelta(hours=1)
        return float((t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')).timestamp())

    def _register_deferred(self, bid, c):
        slim = dict(c, X=None, data={}, _fut_cache={})                  # the spot frame is not needed for a futures book
        job = dict(c=slim, deadline=self._hour_close_epoch(c['last_closed']) + float(config.SHADOW_FUT_DEADLINE_S))
        with self._def_lock:
            self._deferred[(bid, int(c['last_closed'].value // 10**6))] = job
            if self._poller is None or not self._poller.is_alive():
                self._poller = threading.Thread(target=self._poll_loop, daemon=True, name='shadow-deferred')
                self._poller.start()

    def _poll_loop(self):
        """Looks for the frames of deferred futures hours every SHADOW_FUT_POLL_S seconds until each is scored or past its deadline. Its own thread: never the
        cycle thread, never the trades state lock. Ends when nothing is deferred."""
        while True:
            with self._def_lock:
                jobs = dict(self._deferred)
                if not jobs:
                    self._poller = None
                    return
            for jk in sorted(jobs, key=lambda k: k[1]):                # oldest hour first
                try:
                    self._poll_one(jk, jobs[jk])
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: deferred hour of %s failed (%s)', jk[0], e.__class__.__name__)
                    with self._def_lock:
                        self._deferred.pop(jk, None)
                    with self._book_lock(jk[0]):                       # the same failure bookkeeping as the inline path (a persistently broken model is suspended)
                        self._record_failure(jk[0], f'error:{e.__class__.__name__}', jobs[jk]['c'])
            self._sleep(float(config.SHADOW_FUT_POLL_S))

    def _poll_one(self, jk, job):
        bid = jk[0]
        c = job['c']
        entry = self.registry.get(bid)
        if entry is None or bid not in {e['id'] for e in self.registry.active_challengers()}:
            with self._def_lock:
                self._deferred.pop(jk, None)
            return
        model = self._model(entry)
        key = tuple(model.features)
        lc = c['last_closed']
        poll = c.get('fut_poll')
        res = poll(int(lc.value // 10**6), list(model.features)) if poll is not None else {'status': 'no_futures_feed'}
        late = self._clock() >= job['deadline']
        if res.get('status') == 'not_ready' and not late:
            return
        with self._def_lock:
            self._deferred.pop(jk, None)
        if late:                                                      # past the deadline the hour is a gap, even if the frame has just landed
            res = {'status': 'not_ready'}
        c2 = dict(c, _fut_cache={key: res}, _deferred_run=True)
        if res.get('status') == 'not_ready':
            log.warning('shadow: futures book %s hour %s: no frame by the deadline (+%.0fs) - recorded as a gap', bid, lc, float(config.SHADOW_FUT_DEADLINE_S))
        else:
            log.info('shadow: futures book %s hour %s scored %.0fs after the hour closed (deferred)', bid, lc, self._clock() - self._hour_close_epoch(lc))
        abort = threading.Event()
        status, _ = self._guarded(bid, c2, abort, time.monotonic() + self.budget_s)
        log.info('shadow: deferred hour of %s: %s', bid, status)

    def _entry_of(self, bid):
        sp = SCM.split_book_id(bid)
        return self.registry.get(sp[0] if sp else bid)

    def _committee_frames(self, eid, X, c):
        """A65: the C1 / C2 frames of one hour, scored ONCE for both books (cached in the cycle context). Raises _Bad."""
        cache = c['_cm_cache'] if c is not None else {}
        if eid not in cache:
            try:
                entry = self.registry.get(eid)
                if entry is None:
                    raise SCM.CommitteeError('unknown_challenger')
                SCM.check_champion(entry, (c or {}).get('champion_trained_at'))
                cm = SCM.get_committee(self.registry.root, entry)
                scores = cm.score(X)
                frames = SCM.committee_frames(X, scores)
                atr = X['atr'].astype(float)
                valid = np.isfinite(atr) & (atr > 0) & (X['edge'].astype(float) > 0)
                cache[eid] = dict(frames=frames, agree=SCM.agreement(X, valid, scores), sha=cm.sha_info())
                try:                                                             # A69: record-keeping only, never the reason a book fails
                    champ = next((m.get('seed') for m in entry.get('members') or [] if m.get('role') == 'champion'), 7)
                    cache[eid]['rows'] = SCM.candidate_rows(X, valid, scores, list(cache[eid]['sha']), champ)
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow committee: member probabilities not recorded (%s)', e.__class__.__name__)
            except SCM.CommitteeError as ce:
                cache[eid] = dict(err=ce.reason)
        got = cache[eid]
        if 'err' in got:
            raise _Bad(got['err'])
        return got

    def _cm_note(self, bid, st, c, lc):
        """A65: the members' file hashes (once, with first_t = the prereg's START) and the hour's agreement of the champion's candidates (bounded list)."""
        eid, kind = SCM.split_book_id(bid)
        got = c['_cm_cache'].get(eid) or {}
        if 'sha' in got:
            st.setdefault('members', got['sha'])
        n, kept = got.get('agree', (0, 0))
        ag = st.setdefault('agree', [])
        key = lc.isoformat()
        if not ag or ag[-1][0] != key:
            ag.append([key, int(n), int(kept)])
            del ag[:-24 * 400]
        if kind == 'C1':
            self._cm_log_members(eid, got.get('rows'), c, key)
            log.info('shadow committee: hour %s - %d of the champion\'s %d candidate(s) confirmed by the other members (%s)', key, kept, n,
                     'no candidates' if not n else f'{100.0 * kept / n:.0f}%')

    def _cm_log_members(self, eid, rows, c, hour):
        """A69: appends one line per champion candidate to <shadow>/<entry>/members.jsonl (deduped by hour + symbol). Never raises."""
        if not rows:
            return
        try:
            path = os.path.join(self.root, eid, 'members.jsonl')
            have = _tail_ids(path)
            lines = [json.dumps(dict(id=f"{hour}:{r['symbol']}", t=hour, cycle_id=c.get('cycle_id'), **r), default=_json_default) for r in rows if f"{hour}:{r['symbol']}" not in have]
            if lines:
                _append_lines(path, lines)
        except Exception as e:  # noqa: BLE001
            log.warning('shadow committee: member probabilities not written (%s)', e.__class__.__name__)

    def _model(self, entry):
        with self._models_lock:                                       # the hourly worker and the deferred-hour thread must not both load the same model
            m = self._models.get(entry['id'])
            if m is None:
                m = self._loader(entry, self.registry.model_dir(entry['id']))
                self._models[entry['id']] = m
            return m

    def _predict(self, bid, X, c=None):
        """Returns frame columns pL, pS, eL, eS, edge, side, thr for this book (baseline: the live model's own columns)."""
        if bid == CHAMPION:
            for col in ('pL', 'pS', 'eL', 'eS', 'edge', 'side'):
                if col not in X.columns:
                    raise _Bad('champion_columns_missing')
            return X[['pL', 'pS', 'eL', 'eS', 'edge', 'side']].copy()
        sp = SCM.split_book_id(bid)
        if sp:
            return self._committee_frames(sp[0], X, c)['frames'][sp[1]]
        entry = self.registry.get(bid)
        if entry is None:
            raise _Bad('unknown_challenger')
        model = self._model(entry)
        missing = [f for f in model.features if f not in X.columns]
        if missing:
            raise _Bad('features_missing')
        pL, pS = model.predict(X)
        pL, pS = np.asarray(pL, dtype=float), np.asarray(pS, dtype=float)
        if pL.shape != (len(X),) or pS.shape != (len(X),):
            raise _Bad('bad_output_shape')
        if not (np.isfinite(pL).all() and np.isfinite(pS).all()):
            raise _Bad('nan_output')
        eL, eS = pL - float(model.thrL), pS - float(model.thrS)
        edge = np.maximum(eL, eS)
        side = np.where(eL >= eS, 'LONG', 'SHORT')
        return pd.DataFrame({'pL': pL, 'pS': pS, 'eL': eL, 'eS': eS, 'edge': edge, 'side': side}, index=X.index)

    def _one(self, bid, c, abort, deadline):
        st, corrupt = self._load(bid)
        lc = c['last_closed']
        if corrupt:
            self._gap(st, 'state_corrupt', c)
        if st.get('last_cycle') == c['cycle_id']:
            return 'idempotent'
        if c.get('_deferred_run') and st.get('last_t') and lc <= pd.Timestamp(st['last_t']):
            return 'superseded'                                   # T1.3f: a later hour of this book was already scored - a late frame must never open trades at stale prices
        self._check(abort, deadline)
        sigfile = os.path.join(self._dir(bid), 'signals.jsonl')
        self._flush_log(st, sigfile)
        # hours that passed while the bot was down are NOT back-filled (their live data is unknowable): recorded as a gap
        if st.get('last_t'):
            diff = (lc - pd.Timestamp(st['last_t'])) / pd.Timedelta(hours=1)
            if diff > 1.5:
                self._gap(st, 'missed_hours', c, hours=int(round(diff)) - 1)
        entry = None if bid == CHAMPION else self._entry_of(bid)
        futures = bool(entry and entry.get('feed') == 'futures')
        elig = trade = None
        if futures:
            c, X, why = self._futures_view(entry, st, c, lc)
            if why:                                           # a gap: the feed had nothing usable for this hour (never a failure, never a suspension)
                self._advance_open(st, c)
                self._gap(st, why, c)
                st.setdefault('first_t', lc.isoformat())
                st['last_cycle'], st['last_t'] = c['cycle_id'], lc.isoformat()
                self._check(abort, deadline)
                self._save(bid, st)
                return f'gap:{why}'
            elig, trade = X['train_elig'].to_numpy(bool), X['trade_ok'].to_numpy(bool)
            self._advance_open(st, c)
        else:
            self._advance_open(st, c)
            X = c['X']
        self._check(abort, deadline)
        pred = self._predict(bid, X, c)
        if SCM.split_book_id(bid):
            self._cm_note(bid, st, c, lc)
        self._check(abort, deadline)
        valid = np.isfinite(X['atr'].astype(float)) & (X['atr'].astype(float) > 0) & (pred['edge'].astype(float) > 0)
        n_cand = int((valid & elig).sum()) if futures else int(valid.sum())         # futures: the train-row population (5M$), as the 5 % rate is defined on it
        n_elig = int(elig.sum()) if futures else len(X)
        opened = []
        if not c['stale'] and not c['blocked']:
            opened = self._open_new(bid, st, c, X, pred, (valid & trade) if futures else valid)
        events = []
        ev = rate_observe(st['rate'], lc, n_cand, n_elig, config.SHADOW_RATE_BAND_LO, config.SHADOW_RATE_BAND_HI,
                          config.SHADOW_RATE_DAYS, 12)
        if ev:
            events.append(ev)
        st.setdefault('first_t', lc.isoformat())
        st['last_cycle'], st['last_t'], st['fails'] = c['cycle_id'], lc.isoformat(), 0
        self._check(abort, deadline)                                   # an aborted hour persists nothing
        self._save(bid, st)
        if st['log_pending']:
            self._flush_log(st, sigfile)
            self._save(bid, st)
        self._after(bid, st, c, events)
        return 'ok'

    def _futures_view(self, entry, st, c, lc):
        """The futures feed of this hour for a futures-feed challenger: (ctx copy with the futures frame/info/candles, X, None) or
        (ctx, None, reason). The take() may wait (inside this worker thread only). Open hypothetical trades are advanced from the
        futures kline cache, so a missed hour is caught up by trades.update at the next good hour."""
        model = self._model(entry)
        key = tuple(model.features)
        if key not in c['_fut_cache']:
            take = c.get('fut_take')
            poll = c.get('fut_poll')
            if poll is not None:                                  # T1.3f: never wait for the frame here - a missing one defers the hour
                try:
                    res = poll(int(lc.value // 10**6), list(model.features))
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: futures feed probe failed (%s)', e.__class__.__name__)
                    res = {'status': 'feed_error'}
                if res.get('status') == 'not_ready':
                    raise _Defer(key)
            elif take is None:
                res = {'status': 'no_futures_feed'}
            else:
                try:
                    res = take(int(lc.value // 10**6), list(model.features))
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: futures feed take failed (%s)', e.__class__.__name__)
                    res = {'status': 'feed_error'}
            c['_fut_cache'][key] = res
        res = c['_fut_cache'][key]
        data = {}
        fn = c.get('fut_data')
        if fn is not None and st['open']:
            try:
                data = dict(fn(sorted({sg['symbol'] for sg in st['open']}), int(lc.value // 10**6)))        # never bars after the decision hour
            except Exception as e:  # noqa: BLE001
                log.warning('shadow: futures candles unavailable (%s)', e.__class__.__name__)
        c2 = dict(c, data=data, info=(res.get('info') or {}), stale=False, blocked=False)
        if res.get('status') != 'ok':
            return c2, None, str(res.get('status', 'feed_error'))
        X = res['X']
        if not isinstance(X, pd.DataFrame) or X.empty or 'train_elig' not in X.columns or 'trade_ok' not in X.columns:
            return c2, None, 'bad_frame'
        if (pd.to_datetime(X['time']) != lc).any():
            return c2, None, 'time_mismatch'
        return c2, X.reset_index(drop=True), None

    def _flush_log(self, st, sigfile):
        if not st['log_pending']:
            return
        have = _tail_ids(sigfile)
        lines = [json.dumps(r, default=_json_default) for r in st['log_pending'] if r.get('id') not in have]
        if lines:
            _append_lines(sigfile, lines)
        st['log_pending'] = []

    def _gap(self, st, reason, c, **extra):
        st['gaps'].append(dict(t=c['last_closed'].isoformat(), cycle_id=c['cycle_id'], reason=reason, **extra))

    def _advance_open(self, st, c):
        still = []
        for sig in st['open']:
            df = c['data'].get(sig['symbol'])
            if df is not None and len(df):
                sig['no_data_count'] = 0
                sig['last_known_close'] = float(df.close.iloc[-1])
                if sig['remaining'] > 0:
                    trades.update(sig, df)
            else:
                sig['no_data_count'] = sig.get('no_data_count', 0) + 1
                if sig['no_data_count'] >= NO_DATA_CYCLES and sig['remaining'] > 0:
                    trades.close_no_data(sig, sig.get('last_known_close', sig['entry']))
            if sig['remaining'] <= 0:
                sig['cost_R'] = cost_r(sig)
                sig['net_R'] = net_r(sig)
                if 'brain_cap' in sig:
                    sig['brain_closed_t'] = c['last_closed'].isoformat()    # A48: the close hour, for the overlay's open-risk limit
                st['closed'].append(sig)
            else:
                still.append(sig)
        st['open'] = still

    def _open_new(self, bid, st, c, X, pred, valid):
        open_syms = {s['symbol'] for s in st['open']}
        order = pred.loc[valid, 'edge'].astype(float).sort_values(ascending=False, kind='stable').index
        slots = max(0, c['max_open'] - len(st['open']))
        out = []
        rank = 0
        for idx in order:
            if len(out) >= slots:
                break
            sym = X.at[idx, 'symbol']
            if sym in open_syms:
                continue
            i = c['info'].get(sym)
            if not i:
                continue
            rank += 1
            side = str(pred.at[idx, 'side'])
            edge = float(pred.at[idx, 'edge'])
            sig = trades.new_signal(sym, i['base'], i['tick'], side, c['last_closed'].to_pydatetime(), float(X.at[idx, 'close']),
                                    float(X.at[idx, 'atr']), edge, i.get('futures'), i.get('min_notional'), i.get('step_size'),
                                    1, c.get('model_version'), entry_fut=None, exit_plan='CURRENT')
            sig['book'], sig['rank'] = bid, rank
            if bid == CHAMPION and config.BRAIN_SHADOW:
                _brain_capture(sig, X, idx, side, c.get('champion_features'))                       # A48: the values the frozen brain winners need (never raises)
            thr = float(pred.at[idx, 'pL'] - pred.at[idx, 'eL']) if side == 'LONG' else float(pred.at[idx, 'pS'] - pred.at[idx, 'eS'])
            st['open'].append(sig)
            open_syms.add(sym)
            st['log_pending'].append(dict(id=sig['id'], book=bid, cycle_id=c['cycle_id'], t=c['last_closed'].isoformat(), symbol=sym,
                                          side=side, edge=edge, thr=thr, rank=rank, pL=float(pred.at[idx, 'pL']), pS=float(pred.at[idx, 'pS'])))
            out.append(sig)
        return out

    # ------------------------------------------------------------------ failures / health messages
    def _record_failure(self, bid, reason, c, count=True):
        """Reload the book's last persisted state (the aborted hour persisted nothing), add the gap, count the failure, suspend a challenger
        that failed `fail_limit` hours in a row. Never raises."""
        try:
            st, corrupt = self._load(bid)
            if corrupt:
                self._gap(st, 'state_corrupt', c)
            self._gap(st, reason, c)
            suspended = False
            if count:
                st['fails'] = st.get('fails', 0) + 1
                if bid != CHAMPION and st['fails'] >= self.fail_limit:
                    try:
                        self.registry.set_status((SCM.split_book_id(bid) or (bid,))[0], 'suspended', by='runner')
                        suspended = True
                    except Exception as e:  # noqa: BLE001
                        log.warning('shadow: could not suspend %s (%s)', bid, e.__class__.__name__)
            if suspended:
                self._alert(bid, 'suspended', suspend_text(bid, st['fails']), c.get('alert_fn'), c['last_closed'], st=st)
            self._save(bid, st)
        except Exception as e:  # noqa: BLE001
            log.warning('shadow: recording the failure of %s failed (%s)', bid, e.__class__.__name__)

    def _after(self, bid, st, c, events):
        changed = False
        if SCM.split_book_id(bid):          # A69: a committee book is a FILTER on the champion, its signal rate is below the champion's band by construction - no drift flag, no alert (the rate is still tallied and shown)
            return
        for ev in events:
            if bid != CHAMPION:
                try:
                    self.registry.set_flag((SCM.split_book_id(bid) or (bid,))[0], 'drift', ev == 'drift')
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: drift flag for %s not stored (%s)', bid, e.__class__.__name__)
            if ev == 'drift':
                rate = st['rate'].get('last_rate', float('nan'))
                self._alert(bid, 'drift', drift_text(bid, rate, config.SHADOW_RATE_BAND_LO, config.SHADOW_RATE_BAND_HI,
                                                     config.SHADOW_RATE_DAYS, st['rate'].get('burst_share')), c.get('alert_fn'), c['last_closed'], st=st)
                changed = True
        if changed:
            self._save(bid, st)

    def _alert(self, book, kind, text, alert_fn, ts, st=None):
        """At most ONE health message per book per UTC day, always labelled. Never raises."""
        own = st is None
        try:
            if own:
                st, _ = self._load(book)
            day = pd.Timestamp(ts).strftime('%Y-%m-%d')
            if st.get('last_alert_day') == day:
                st['suppressed'] = st.get('suppressed', 0) + 1
            elif alert_fn is not None:
                if not text.startswith(LABEL):
                    text = LABEL + text
                try:
                    alert_fn(text)
                    st['last_alert_day'] = day
                except Exception as e:  # noqa: BLE001
                    log.warning('shadow: health message for %s not sent (%s)', book, e.__class__.__name__)
            if own:
                self._save(book, st)
        except Exception as e:  # noqa: BLE001
            log.warning('shadow: alert bookkeeping failed (%s)', e.__class__.__name__)


# ---------------------------------------------------------------------------- module-level entry used by bot.py
_RUNNER = None
_RUNNER_LOCK = threading.Lock()


def get_runner():
    global _RUNNER
    with _RUNNER_LOCK:
        if _RUNNER is None:
            _RUNNER = Runner()
        return _RUNNER


def run_hour(ctx):
    """The ONE entry point. A no-op unless SHADOW_ENABLED. Never raises."""
    if not config.SHADOW_ENABLED:
        return {'status': 'disabled'}
    try:
        return (_RUNNER or get_runner()).run_hour(ctx)
    except Exception as e:  # noqa: BLE001
        log.warning('shadow: run_hour failed (%s)', e.__class__.__name__)
        return {'status': 'error', 'books': {}}
