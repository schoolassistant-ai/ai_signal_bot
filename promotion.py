"""T1.4a: promotion flow, bot side. Pure logic + one small pointer file; no network, no Telegram, no execution/order code, never touches STATE signals.

What it does (ROADMAP T1.4, design note in PROGRESS 2026-11-18, decisions D1-D4 approved):
  * compare(): the live champion's shadow book against ONE challenger's shadow book over the SAME dates (minimum 10)
  * evaluate(): the MINIMUMS below (all must hold, one block, changing a value is a reviewed code change, never a Telegram command)
  * DATA_DIR/active_model.json: the one commit point of a switch. request() (owner command thread) only writes a `pending` request;
    apply_pending() (the CYCLE thread, at the start of a cycle) validates the new model (loads + smoke-predicts it), keeps the old champion's
    artifacts (rollback + it stays in shadow, D4), flips the registry roles and commits the pointer. Open trades are never read or written here:
    they keep their own plan/SL/TP, the order path is untouched.
  * a restart at any point leaves either the old or the new model active, never a mixture (see apply_pending's ordering).
"""
import json
import logging
import math
import os
import threading
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import config
import shadow_report as SR

log = logging.getLogger('promotion')

HOUR = pd.Timedelta(hours=1)
CHAMPION = SR.CHAMPION
PTR_VERSION = 1

# ---------------------------------------------------------------------------------------------------------------- the minimums (ONE block)
MINIMUMS = dict(
    min_days=14.0,             # 1. days of shadow data in the common window
    min_trades=60,             # 1. closed shadow trades of the challenger in that window
    min_scored_frac=0.90,      # 2. challenger scored hours >= this fraction of the champion's scored hours (gaps <= 10 %)
    max_mean_r_below=0.05,     # 3. challenger mean R >= champion mean R - this ...
    min_mean_r=0.0,            # 3. ... and the challenger's own mean R must be above this
    max_dd_worse_r=5.0,        # 4. challenger max drawdown (cumulative net R, peak to trough) <= champion's + this (R)
    rate_lo=0.025,             # 5. signal-rate band (the training rate is ~5 %) ...
    rate_hi=0.17,              # 5. ... = the walk-forward fold maximum (16.8 %) rounded; the 7-day MEAN is judged (a regime-timing model is bursty by design)
    not_ready_days=7,          # 6. no 'not_ready' gap in the last N days of the window
    wf_min_diff_r=0.02,        # 7. pre-registered walk-forward evidence: >= +0.02 R/trade vs the champion ...
    wf_min_t=2.0,              # 7. ... with >= 2 SE ...
    wf_min_half_years=4,       # 7. ... in >= 4 of ...
    wf_total_half_years=5,     # 7. ... >= 5 half-years, drawdown not worse, verdict 'pass'
    hour_guard_min=10,         # 8. no request within this many minutes of the hour (cycle time)
    pending_ttl_s=7200,        # a request not applied within 2 h is discarded (never applied stale)
    token_ttl_s=300,           # the two confirm taps expire after 5 minutes
)


class PromotionError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt):
    return dt.isoformat(timespec='seconds')


# ---------------------------------------------------------------------------------------------------------------- the pointer file
_PTR_LOCK = threading.Lock()          # leaf lock: nothing else is taken while it is held except the registry's own lock


def pointer_path():
    return os.path.join(config.DATA_DIR, 'active_model.json')


def _empty():
    return dict(version=PTR_VERSION, active=None, previous=None, pending=None, switches=[])


def load_pointer(path=None):
    """(pointer, warning). A missing file = nothing was ever switched (no warning). A corrupt main file falls back to .bak (warning 'bak'); both unreadable
    -> the empty pointer (the default model trades) with warning 'corrupt' so the caller can alert loudly. Never raises."""
    path = path or pointer_path()
    existed = False
    for p, tag in ((path, None), (path + '.bak', 'bak')):
        if not os.path.exists(p):
            continue
        existed = True
        try:
            with open(p, encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, dict) and d.get('version') == PTR_VERSION:
                out = _empty()
                for k in ('active', 'previous', 'pending'):
                    out[k] = d.get(k)
                out['switches'] = [x for x in (d.get('switches') or []) if isinstance(x, dict)]
                return out, tag
        except Exception:  # noqa: BLE001
            continue
    return _empty(), ('corrupt' if existed else None)


def save_pointer(ptr, path=None):
    path = path or pointer_path()
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(dict(ptr, version=PTR_VERSION), f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(path):
        try:
            import shutil
            shutil.copyfile(path, path + '.bak')
        except OSError:
            pass
    os.replace(tmp, path)                       # atomic: either the old or the new pointer exists after a crash


def _age_s(iso, now):
    try:
        return (now - datetime.fromisoformat(iso)).total_seconds()
    except Exception:  # noqa: BLE001
        return float('inf')


def request(op, to, by='owner', now=None, path=None, from_id=None):
    """Owner command thread: records a switch REQUEST only (the cycle thread applies it). op = 'promote' | 'rollback'."""
    if op not in ('promote', 'rollback'):
        raise PromotionError('bad op')
    now = now or _now()
    with _PTR_LOCK:
        ptr, _ = load_pointer(path)
        pend = ptr.get('pending')
        if pend and _age_s(pend.get('requested_at'), now) <= MINIMUMS['pending_ttl_s']:
            raise PromotionError('pending')
        if op == 'rollback':
            if not ptr.get('previous'):
                raise PromotionError('no_previous')
            to = ptr['previous']
        ptr['pending'] = dict(op=op, to=str(to), from_id=from_id, requested_at=_iso(now), by=by)
        save_pointer(ptr, path)
        return dict(ptr['pending'])


def _record(op, frm, to, now, by, result, reason=None, **extra):
    return dict(op=op, frm=frm, to=to, at=_iso(now), by=by, result=result, reason=reason, announced=False, **extra)


def _smoke(model, known_features):
    """None when the model is usable, else a short reason. Loads nothing from the network; predicts on a zero frame of its own feature list."""
    try:
        feats = list(model.features)
        if not feats or not all(isinstance(f, str) and f for f in feats) or len(set(feats)) != len(feats):
            return 'bad_features'
        if known_features is not None and not set(feats) <= set(known_features):
            return 'unknown_features'
        for v in (model.thrL, model.thrS):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)):
                return 'bad_threshold'
        X = pd.DataFrame(np.zeros((2, len(feats))), columns=feats)
        pL, pS = model.predict(X)
        pL, pS = np.asarray(pL, float), np.asarray(pS, float)
        if pL.shape != (2,) or pS.shape != (2,) or not (np.isfinite(pL).all() and np.isfinite(pS).all()):
            return 'bad_prediction'
        return None
    except Exception as e:  # noqa: BLE001
        return f'smoke_failed:{e.__class__.__name__}'


def apply_pending(registry, load_model, current, known_features=None, now=None, path=None):
    """CYCLE thread, start of a cycle. Returns {'status': 'none'|'expired'|'refused'|'applied', ...} and never raises past a logged error.
    Order (a restart between any two steps is safe):
      1. load + smoke-predict the target model in memory (a corrupt artifact REFUSES the switch, nothing changed)
      2. copy the live champion's artifacts into the registry (idempotent) - it stays in shadow and is the rollback target
      3. registry.swap_champion (atomic, idempotent)
      4. COMMIT: write the pointer (active/previous/log, pending cleared) with os.replace
    A crash after 3 and before 4 leaves `pending` in place: the next start re-runs 1-4 and completes it (swap_champion is idempotent; the previous
    champion is remembered in pending['from_id']). `current` = {'dir', 'version'} of the model the bot trades now."""
    now = now or _now()
    with _PTR_LOCK:
        ptr, _ = load_pointer(path)
        p = ptr.get('pending')
        if not p:
            return dict(status='none')
        op, to = p.get('op'), p.get('to')
        try:
            _c = registry.champion()
            half_done = bool(_c and _c['id'] == to)               # the registry swap already happened (crash before the commit): always complete it, whatever the age
        except Exception:  # noqa: BLE001
            half_done = False
        if op == 'promote' and not config.MODEL_PROMOTION and not half_done:
            return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', 'flag_off'), path, 'refused')
        if not half_done and _age_s(p.get('requested_at'), now) > MINIMUMS['pending_ttl_s']:
            rec = _record(op, ptr.get('active'), to, now, p.get('by'), 'expired', 'stale_request')
            return _finish(ptr, rec, path, 'expired')
        try:
            entry = registry.get(to)
            if entry is None:
                return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', 'unknown_id'), path, 'refused')
            if entry['status'] not in ('challenger', 'champion') and not (op == 'rollback' and entry['status'] in ('suspended', 'retired')):
                return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', f"status_{entry['status']}"), path, 'refused')
            try:
                model = load_model(registry.model_dir(to))
            except Exception as e:  # noqa: BLE001
                return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', f'load_failed:{e.__class__.__name__}'), path, 'refused')
            why = _smoke(model, known_features)
            if why:
                return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', why), path, 'refused')
            champ = registry.champion()
            if champ is None:
                return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', 'no_champion'), path, 'refused')
            old_id = champ['id']
            if old_id != to:
                if os.path.abspath(current['dir']) != os.path.abspath(registry.model_dir(old_id)) and current.get('version') != _entry_version(champ):
                    return _finish(ptr, _record(op, ptr.get('active'), to, now, p.get('by'), 'refused', 'champion_mismatch'), path, 'refused')   # the live model is not the registered champion
                registry.archive_artifacts(old_id, current['dir'])         # 2: the old model stays loadable (rollback) and scoreable (shadow)
                registry.swap_champion(to, allow_inactive=(op == 'rollback'))   # 3
                previous = old_id
            else:
                previous = p.get('from_id') or ptr.get('previous')          # completing an interrupted switch (restart after step 3)
            ptr['previous'] = previous
            ptr['active'] = to
            ptr['pending'] = None
            rec = _record(op, previous, to, now, p.get('by'), 'applied', None, version_from=current.get('version'), version_to=getattr(model, 'model_version', None))
            ptr['switches'] = (ptr['switches'] + [rec])[-50:]
            save_pointer(ptr, path)                                         # 4: COMMIT
            return dict(status='applied', model=model, record=rec)
        except Exception as e:  # noqa: BLE001
            log.warning('promotion: apply failed (%s) - request left pending, nothing committed', e.__class__.__name__)
            return dict(status='error', error=e.__class__.__name__)


def _finish(ptr, rec, path, status):
    ptr['pending'] = None
    ptr['switches'] = (ptr['switches'] + [rec])[-50:]
    save_pointer(ptr, path)
    return dict(status=status, record=rec)


def unannounced(path=None):
    ptr, _ = load_pointer(path)
    return [dict(r) for r in ptr['switches'] if not r.get('announced')]


def mark_announced(rec, path=None):
    """Announce-once marker, persisted BEFORE the message is sent. True only for the call that flipped it."""
    with _PTR_LOCK:
        ptr, _ = load_pointer(path)
        for r in ptr['switches']:
            if r.get('at') == rec.get('at') and r.get('op') == rec.get('op') and r.get('to') == rec.get('to') and not r.get('announced'):
                r['announced'] = True
                save_pointer(ptr, path)
                return True
        return False


def last_applied_at(path=None):
    """Timestamp of the last APPLIED switch (the champion book mixes two models before it: the comparison starts after it) or None."""
    ptr, _ = load_pointer(path)
    for r in reversed(ptr['switches']):
        if r.get('result') == 'applied':
            try:
                return pd.Timestamp(r['at'])
            except Exception:  # noqa: BLE001
                return None
    return None


# ---------------------------------------------------------------------------------------------------------------- comparison
def _tkey(t):
    return str(t.get('last_checked') or t.get('entry_time'))


def cluster_stats(st, start, end):
    """INFO ONLY (never a minimum): how correlated a book's positions are in [start, end]. maxdir = the largest number of positions of ONE direction open at the same
    moment (closed trades span entry_time .. last_checked, open ones run to `end`); worst_cluster = the connected group of same-direction trades whose holding periods
    overlap (a chain counts) with the lowest summed net R of its CLOSED members: (n trades, side, net R). {'maxdir': 0, 'worst_cluster': None} for an empty book."""
    items = []
    closed = st.get('closed') or []
    for t in closed + (st.get('open') or []):
        if not t.get('entry_time') or not t.get('side'):
            continue
        a = pd.Timestamp(t['entry_time'])
        done = t.get('net_R') is not None and any(t is c for c in closed)
        b = pd.Timestamp(t.get('last_checked') or end) if done else end
        if b < a:
            b = a
        if b < start or a > end:
            continue
        items.append((a, b, str(t['side']), float(t['net_R']) if done else 0.0))
    maxdir = 0
    worst = None
    for side in ('LONG', 'SHORT'):
        sel = sorted([x for x in items if x[2] == side])
        ev = sorted([(x[0], 1) for x in sel] + [(x[1], -1) for x in sel], key=lambda e: (e[0], e[1]))   # an exit at the same instant as an entry frees the slot first
        cur = 0
        for _, d in ev:
            cur += d
            maxdir = max(maxdir, cur)
        group, reach = [], None
        for x in sel + [None]:
            if x is not None and (reach is None or x[0] <= reach):
                group.append(x)
                reach = x[1] if reach is None else max(reach, x[1])
                continue
            if group:
                r = sum(g[3] for g in group)
                if worst is None or r < worst[2]:
                    worst = (len(group), side, r)
            group, reach = ([x], x[1]) if x is not None else ([], None)
    return dict(maxdir=maxdir, worst_cluster=worst)


def _safe_clusters(st, start, end):
    """cluster_stats is INFORMATION: any problem in it (a bad timestamp, a missing field) must never break the promotion evaluation."""
    try:
        return cluster_stats(st, start, end)
    except Exception:  # noqa: BLE001
        return dict(maxdir=0, worst_cluster=None)


def _view(st, start, end, hours):
    from shadow import cost_r
    closed = [t for t in st.get('closed') or [] if t.get('entry_time') and start <= pd.Timestamp(t['entry_time']) <= end]
    closed.sort(key=_tkey)
    r = np.array([float(t['net_R']) for t in closed], float)
    n = len(r)
    cum = np.cumsum(r) if n else np.array([0.0])
    dd = float(np.max(np.maximum.accumulate(np.r_[0.0, cum]) - np.r_[0.0, cum])) if n else 0.0
    gaps = [g for g in st.get('gaps') or [] if start <= pd.Timestamp(g['t']) <= end]
    ghours = SR.gap_hours(st.get('gaps'), start, end)                    # UNSCORED HOURS (a missed_hours record stands for several)
    recent_from = end - pd.Timedelta(days=MINIMUMS['not_ready_days'])
    acct = all(abs(float(t['net_R']) - (float(t['realized_R']) - cost_r(t))) < 1e-9 for t in closed)
    return dict(n=n, mean=float(r.mean()) if n else float('nan'),
                se=float(r.std(ddof=1) / math.sqrt(n)) if n > 1 else float('nan'), win=float((r > 0).mean()) if n else float('nan'),
                dd=dd, rate=SR._rate(st), burst=(st.get('rate') or {}).get('burst_share'), clusters=_safe_clusters(st, start, end),
                gaps=len(ghours), scored=max(0, hours - len(ghours)), fails=int(st.get('fails', 0) or 0),
                not_ready_recent=len([g for g in gaps if g.get('reason') == 'not_ready' and pd.Timestamp(g['t']) >= recent_from]),
                drift=bool((st.get('rate') or {}).get('drift')), accounting_ok=acct)


def compare(champ_state, chall_state, champ_since=None):
    """Side by side over the SAME dates: the overlap of the two books' records (and, for the champion book, only after the last applied switch,
    because that book mixes two models before it). {'window': None} when there is no overlap yet."""
    if not champ_state or not chall_state:
        return dict(window=None, hours=0, days=0.0)
    f1, f2 = SR._first_t(champ_state), SR._first_t(chall_state)
    if f1 is None or f2 is None or not champ_state.get('last_t') or not chall_state.get('last_t'):
        return dict(window=None, hours=0, days=0.0)
    start = max([f1, f2] + ([pd.Timestamp(champ_since)] if champ_since is not None else []))
    end = min(pd.Timestamp(champ_state['last_t']), pd.Timestamp(chall_state['last_t']))
    if end < start:
        return dict(window=None, hours=0, days=0.0)
    hours = int((end - start) / HOUR) + 1
    return dict(window=(start, end), hours=hours, days=hours / 24.0, champ=_view(champ_state, start, end, hours), chall=_view(chall_state, start, end, hours))


def _int_field(v):
    """A real whole number (bool, NaN, text and floats with a fraction are all refused) or None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v == v and v not in (float('inf'), float('-inf')) and v == int(v):
        return int(v)
    return None


def _wf_check_refit(wf):
    """A76 (flag PROMOTE_REFIT_EVIDENCE): a same-recipe refit is judged on its OWN walk-forward evidence, because its difference to the champion recipe is 0 by construction.
    Needs, ALL of: the producer's top-level verdict 'pass' AND recipe_ok.verdict 'pass', dd_not_worse exactly True, half-years >= 4 of >= 5 (the same minimums as the strict path),
    and a positive trade count. Anything missing, null, NaN or of the wrong type = not passed (fail-closed)."""
    M = MINIMUMS
    hp, ht = _int_field(wf.get('half_years_pass')), _int_field(wf.get('half_years_total'))
    rok = wf.get('recipe_ok')
    summ = wf.get('summary')
    n = _int_field(summ.get('n')) if isinstance(summ, dict) else None
    crit = rok.get('criteria') if isinstance(rok, dict) else None
    hyc = crit.get('half_years_positive') if isinstance(crit, dict) else None
    agree = isinstance(hyc, dict) and _int_field(hyc.get('n_pos')) == hp and _int_field(hyc.get('n_total')) == ht          # the top-level numbers must match the recipe_ok they were copied from
    ok = (wf.get('verdict') == 'pass' and isinstance(rok, dict) and rok.get('verdict') == 'pass' and agree and wf.get('dd_not_worse') is True
          and hp is not None and ht is not None and ht >= M['wf_total_half_years'] and hp >= M['wf_min_half_years'] and hp <= ht and n is not None and n > 0)
    return ok, (f"تقييم الـ refit نفسه (فرق عن الأساسي = 0 بالتصميم) | نصف سنوي {'؟' if hp is None else hp}/{'؟' if ht is None else ht} | "
                f"سحب مش أسوأ: {'نعم' if wf.get('dd_not_worse') is True else 'لا'} | الحكم: {wf.get('verdict')} | صفقات: {'؟' if n is None else n}")


def _wf_check(wf):
    M = MINIMUMS
    if not isinstance(wf, dict):
        return False, 'مفيش بلوك walk-forward'
    if config.PROMOTE_REFIT_EVIDENCE and wf.get('evidence_kind') == 'refit':
        return _wf_check_refit(wf)
    try:
        d, se, hp, ht = float(wf['diff_R']), float(wf['diff_se']), int(wf['half_years_pass']), int(wf['half_years_total'])
    except (KeyError, TypeError, ValueError):
        return False, 'بلوك walk-forward ناقص (verdict/diff_R/diff_se/half_years_pass/half_years_total/dd_not_worse)'
    t = d / se if se > 0 else float('nan')
    ok = (wf.get('verdict') == 'pass' and wf.get('dd_not_worse') is True and d >= M['wf_min_diff_r'] and se > 0 and t >= M['wf_min_t']
          and ht >= M['wf_total_half_years'] and hp >= M['wf_min_half_years'])
    return ok, f"فرق {d:+.3f}R (t={'؟' if math.isnan(t) else f'{t:.1f}'}) | نصف سنوي {hp}/{ht} | سحب مش أسوأ: {'نعم' if wf.get('dd_not_worse') is True else 'لا'} | الحكم: {wf.get('verdict')}"


def _f(v, fmt):
    return '؟' if v is None or (isinstance(v, float) and math.isnan(v)) else fmt.format(v)


def evaluate(cmp, champ_entry, chall_entry, facts):
    """The checks, in the order of the design note (numbers 1-13). facts = {'now', 'in_flight', 'paused', 'stop_active' (True/False/None=unknown),
    'stop_reason', 'live_version'}. Returns {'ok': bool, 'checks': [{n, key, ok, text}], 'unmet': [n...]}."""
    M = MINIMUMS
    checks = []

    def add(n, key, ok, text):
        checks.append(dict(n=n, key=key, ok=bool(ok), text=text))

    w = cmp.get('window')
    c, h = cmp.get('champ'), cmp.get('chall')
    if w is None or not c or not h:
        add(1, 'data', False, 'مفيش فترة مشتركة بين الدفترين لسه')
        add(2, 'coverage', False, 'مفيش فترة مشتركة')
        add(3, 'mean_r', False, 'مفيش فترة مشتركة')
        add(4, 'drawdown', False, 'مفيش فترة مشتركة')
        add(5, 'rate', False, 'مفيش فترة مشتركة')
        add(6, 'health', False, 'مفيش فترة مشتركة')
    else:
        add(1, 'data', cmp['days'] >= M['min_days'] and h['n'] >= M['min_trades'],
            f"{cmp['days']:.1f} يوم و{h['n']} صفقة (الحد الأدنى {M['min_days']:.0f} يوم و{M['min_trades']} صفقة)")
        add(2, 'coverage', h['scored'] >= M['min_scored_frac'] * c['scored'] and c['scored'] > 0,
            f"ساعات متقيّمة {h['scored']} من {c['scored']} للأساسي (الحد {M['min_scored_frac'] * 100:.0f}%)")
        add(3, 'mean_r', h['n'] > 0 and c['n'] > 0 and h['mean'] >= c['mean'] - M['max_mean_r_below'] and h['mean'] > M['min_mean_r'],
            f"{_f(h['mean'], '{:+.3f}')}R مقابل {_f(c['mean'], '{:+.3f}')}R للأساسي (الحد: مش أقل بأكتر من {M['max_mean_r_below']:.2f}R ولازم فوق صفر)")
        add(4, 'drawdown', h['dd'] <= c['dd'] + M['max_dd_worse_r'],
            f"{h['dd']:.1f}R مقابل {c['dd']:.1f}R للأساسي (الحد: مش أسوأ بأكتر من {M['max_dd_worse_r']:.1f} R (= {M['max_dd_worse_r'] * config.RISK_PCT:g}% equity at RISK_PCT {config.RISK_PCT:g}%))")
        rate = h['rate']
        add(5, 'rate', rate is not None and M['rate_lo'] <= rate <= M['rate_hi'],
            f"متوسط 7 أيام {_f(None if rate is None else rate * 100, '{:.1f}')}% (النطاق {M['rate_lo'] * 100:.1f}-{M['rate_hi'] * 100:.0f}%) | ساعات اندفاع (>50% من العملات) "
            f"{_f(None if h['burst'] is None else h['burst'] * 100, '{:.0f}')}%" + (' | ⚠️ drift' if h['drift'] else ''))
        add(6, 'health', chall_entry.get('status') == 'challenger' and h['fails'] == 0 and h['not_ready_recent'] == 0,
            f"الحالة {chall_entry.get('status')} | إخفاقات {h['fails']} | فجوات not_ready آخر {M['not_ready_days']} أيام: {h['not_ready_recent']}")
    ok7, t7 = _wf_check(chall_entry.get('wf'))
    add(7, 'wf', ok7, t7)
    now = facts.get('now') or _now()
    near_hour = now.minute < M['hour_guard_min'] or now.minute >= 60 - M['hour_guard_min']
    add(8, 'timing', int(facts.get('in_flight', 0)) == 0 and not near_hour,
        f"دخول جاري: {int(facts.get('in_flight', 0))} | الدقيقة {now.minute:02d} (مرفوض في أول وآخر {M['hour_guard_min']} دقايق من الساعة)")
    add(9, 'feed', chall_entry.get('feed', 'spot') == 'spot' and champ_entry.get('feed', 'spot') == 'spot',
        f"فيد المرشّح {chall_entry.get('feed', 'spot')} والأساسي {champ_entry.get('feed', 'spot')} (لازم الاتنين spot لحد T1.4b)")
    add(10, 'same_window', w is not None and bool(c and h and c['n'] > 0), 'نفس التواريخ للدفترين' if w is not None else 'مفيش فترة مشتركة')
    add(11, 'accounting', bool(c and h and c['accounting_ok'] and h['accounting_ok']),
        'نفس دالة التكلفة على كل صفقة في الدفترين' if c and h else 'مفيش فترة مشتركة')
    stop = facts.get('stop_active')
    add(12, 'safety_stop', (not facts.get('paused')) and stop is False,
        ('البوت متوقف مؤقتاً (/pause أو حارس الأداء)' if facts.get('paused') else
         ('تعذّر التحقق من حدود الأمان' if stop is None else (f"حد أمان شغّال: {facts.get('stop_reason') or ''}".strip() if stop else 'مفيش حد أمان شغّال'))))
    lv = facts.get('live_version')
    cv = _entry_version(chall_entry)
    add(13, 'version', bool(cv) and cv != lv, f"إصدار المرشّح {cv or '؟'} والحالي {lv or '؟'} (لازم يختلفوا)")
    unmet = [x['n'] for x in checks if not x['ok']]
    return dict(ok=not unmet, checks=checks, unmet=unmet)


def _entry_version(e):
    """Same shape as model.Model.model_version: '<trained_at date>-<feature_set>'."""
    ta = str(e.get('trained_at') or '')[:10]
    return f"{ta}-{e.get('feature_set') or 'base'}" if ta else ''


# ---------------------------------------------------------------------------------------------------------------- texts
LABELS = {1: 'بيانات كافية', 2: 'تغطية الساعات', 3: 'متوسط R', 4: 'أقصى سحب', 5: 'معدل الإشارات', 6: 'سلامة المرشّح', 7: 'دليل walk-forward',
          8: 'التوقيت', 9: 'نوع الفيد', 10: 'نفس الفترة', 11: 'نفس المحاسبة', 12: 'حدود الأمان', 13: 'إصدار مختلف'}


def checks_text(ev):
    return '\n'.join(f"{'✅' if x['ok'] else '❌'} {x['n']}. {LABELS[x['n']]}: {x['text']}" for x in ev['checks'])


def _cl(w):
    return 'مفيش' if not w else f"{w[0]} صفقة {w[1]} {w[2]:+.2f}R"


def table_text(cmp, ev, champ_entry, chall_entry, flag_on, journal=None):
    head = (f"🔁 <b>مقارنة للترقية</b>\nR صافي = R المحقق − تكلفة الظل الثابتة ({config.SHADOW_COST_FRAC * 100:.2f}% من السعر ذهاب وعودة)، نفس الدالة للدفترين؛ "
            f"مش عمولات دفتر اليوميات الفعلية.")
    w = cmp.get('window')
    if w is None:
        return head + '\nمفيش فترة مشتركة بين الدفترين لسه (الظل بيجمّع).\n' + checks_text(ev)
    c, h = cmp['champ'], cmp['chall']
    rows = [f"الفترة (نفسها للاتنين): {w[0]:%Y-%m-%d %H:%M} → {w[1]:%Y-%m-%d %H:%M} UTC ({cmp['days']:.1f} يوم)",
            f"الأساسي: {champ_entry['id']}  |  المرشّح: {chall_entry['id']}",
            f"صفقات الظل: {c['n']} | {h['n']}",
            f"متوسط R: {_f(c['mean'], '{:+.3f}')} (SE {_f(c['se'], '{:.3f}')}) | {_f(h['mean'], '{:+.3f}')} (SE {_f(h['se'], '{:.3f}')})",
            f"نسبة الفوز: {_f(c['win'] * 100, '{:.0f}')}% | {_f(h['win'] * 100, '{:.0f}')}%",
            f"أقصى سحب (R): {c['dd']:.1f} | {h['dd']:.1f}",
            f"معدل الإشارات: {_f(None if c['rate'] is None else c['rate'] * 100, '{:.1f}')}% | {_f(None if h['rate'] is None else h['rate'] * 100, '{:.1f}')}%",
            f"ساعات اندفاع (>50% من العملات): {_f(None if c['burst'] is None else c['burst'] * 100, '{:.0f}')}% | {_f(None if h['burst'] is None else h['burst'] * 100, '{:.0f}')}%",
            f"فجوات التغطية (ساعات): {c['gaps']} | {h['gaps']} (من {cmp['hours']} ساعة)",
            f"للمعلومة بس: أقصى صفقات مفتوحة بنفس الاتجاه معًا: {c['clusters']['maxdir']} | {h['clusters']['maxdir']}",
            f"للمعلومة بس: أكبر عنقود خسارة مترابط: {_cl(c['clusters']['worst_cluster'])} | {_cl(h['clusters']['worst_cluster'])}"]
    if journal is not None:      # INFO ONLY (never a check): the live journal's real-fee mean R of the trades the bot really took
        rows.append(f"للمعلومة بس (مش شرط): متوسط R الفعلي لصفقات اللايف بعد العمولات الحقيقية: {_f(journal.get('mean'), '{:+.3f}')} (n={journal.get('n', 0)})")
    verdict = ('✅ كل الحدود الدنيا متحققة' if ev['ok'] else f"⛔ مرفوض: {len(ev['unmet'])} شرط مش متحقق ({', '.join(str(n) for n in ev['unmet'])})")
    tail = '' if flag_on else '\n⚙️ الترقية مقفولة (MODEL_PROMOTION=off) - ده عرض بس.'
    return head + '\n' + '\n'.join(rows) + '\n' + checks_text(ev) + '\n' + verdict + tail


def switch_text(rec):
    """The Telegram announcement of one pointer record (exact text, tested)."""
    op = 'الترقية' if rec.get('op') == 'promote' else 'الرجوع للموديل السابق'
    if rec.get('result') == 'applied':
        return (f"🔁 <b>تبديل الموديل (دخول الصفقات)</b>: تمت {op}\nمن: {rec.get('frm')} ({rec.get('version_from')})\nإلى: {rec.get('to')} ({rec.get('version_to')})\n"
                f"بيشتغل من دورة الساعة دي. الصفقات المفتوحة ما اتلمستش (خطتها وSL/TP بتاعتها زي ما هي). حدود الأمان مكملة. "
                + ("حارس الأداء بيعدّ من الصفر للإصدار الجديد. الرجوع: /rollback_model" if rec.get('op') == 'promote'
                   else "حارس الأداء بيعدّ صفقات الإصدار ده من تاريخها (ممكن يوقف فوراً لو أداءه القديم ضعيف).")
                + " إعادة التدريب التلقائي واقفة طول ما موديل متبدّل شغال.")
    if rec.get('result') == 'expired':
        return f"⌛ طلب {op} انتهت مهلته قبل ما يتطبّق وتم تجاهله - مفيش حاجة اتغيرت."
    return f"⛔ طلب {op} اتمنع وقت التطبيق ({rec.get('reason')}) - الموديل الحالي مكمل ومفيش حاجة اتغيرت."
