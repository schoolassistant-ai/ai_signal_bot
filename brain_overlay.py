"""A48: a frozen brain winner run in SHADOW on the champion's own shadow signals (BRAIN_SHADOW, default OFF). Interface v1 agreed with Lane B 2026-12-08.

Where a winner comes from: a repo file research/brain/winners/<id>.json, committed by Lane B on an rm/B branch and pushed by Ahmed in a gated train. The bot never
reads a winner from a bucket.

What it does: when the champion's shadow book opens a hypothetical trade, shadow.py stores the values of the features the loaded winners name (capture()).
A winner's book is then COMPUTED from the champion book's trades (evaluate()); it is never a separate position book:
  * kind 'filter': the trades whose `when` (AND of clauses) is true are skipped; the book = the rest.
  * kind 'size'  : the first rule whose `when` is true gives the multiplier (0.714 <= mult <= 1.429), else 1. Ahmed's limits are applied on the overlay's
                   own shadow equity: no multiplier above 1 while the book is below its peak, per-trade risk <= 0.5 %, open risk <= 1.75 %. Both the asked and
                   the applied multiplier are reported.
Forward only: a trade is scored for a winner only if its capture holds every feature the winner names (older trades have no capture).
What it can NOT do: place, move or cancel an order, write the live state, change the champion book, or send a message. It imports no trading module.

Winner file (schema 1):
  {"schema": 1, "kind": "brain-winner", "id": "W-2026-12-01", "month": "2026-12", "family": "F-FILTER" | "F-SIZE", "prereg_sha256": "...",
   "rule": {"kind": "filter", "when": [{"f": "atrp", "op": ">=", "v": 0.031}]}
        or {"kind": "size", "rules": [{"when": [...], "mult": 0.8}, ...]}}
  f = a live feature name of the champion's model, or the signal fields `side` (+1 long / -1 short) and `prob` (the model probability of the signal's side).
  op = < <= > >= ==; '==' only for side, hour and dow with an integer v. At most 4 clauses per `when`, at most 8 size rules.
Anything else makes the winner INVALID (listed with the reason, never applied).
"""
import glob
import json
import logging
import math
import os

import config

log = logging.getLogger('brain_overlay')

WINNERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'research', 'brain', 'winners')
OPS = {'<': lambda a, b: a < b, '<=': lambda a, b: a <= b, '>': lambda a, b: a > b, '>=': lambda a, b: a >= b, '==': lambda a, b: a == b}
EQ_FIELDS = ('side', 'hour', 'dow')
SIGNAL_FIELDS = ('side', 'prob')
MULT_LO, MULT_HI = 0.714, 1.429
MAX_TRADE_RISK_PCT = 0.5            # Ahmed's F-SIZE limits (template section 4), applied to the SHADOW overlay only
MAX_OPEN_RISK_PCT = 1.75
MAX_CLAUSES, MAX_RULES, MAX_WINNERS = 4, 8, 10
_CACHE = {'key': None, 'winners': []}


def _clauses_ok(when, features):
    if not isinstance(when, list) or not 1 <= len(when) <= MAX_CLAUSES:
        return 'when must be a list of 1-4 clauses'
    for c in when:
        if not isinstance(c, dict) or set(c) != {'f', 'op', 'v'}:
            return 'a clause must be {f, op, v}'
        f, op, v = c['f'], c['op'], c['v']
        if f not in SIGNAL_FIELDS and f not in features:
            return f'unknown feature {f}'
        if op not in OPS:
            return f'unknown op {op}'
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            return f'bad value for {f}'
        if op == '==' and (f not in EQ_FIELDS or not isinstance(v, int)):
            return f"'==' only for side / hour / dow with an integer ({f})"
    return None


def validate(w, features):
    """None when the winner file is usable, else the reason. `features` = the champion's live feature names."""
    if not isinstance(w, dict) or w.get('schema') != 1 or w.get('kind') != 'brain-winner':
        return 'not a schema-1 brain-winner'
    if not isinstance(w.get('id'), str) or not w['id'] or len(w['id']) > 60:
        return 'bad id'
    r = w.get('rule')
    if not isinstance(r, dict):
        return 'no rule'
    if r.get('kind') == 'filter':
        return _clauses_ok(r.get('when'), features)
    if r.get('kind') == 'size':
        rules = r.get('rules')
        if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_RULES:
            return 'size needs 1-8 rules'
        for x in rules:
            if not isinstance(x, dict) or set(x) != {'when', 'mult'}:
                return 'a size rule must be {when, mult}'
            why = _clauses_ok(x['when'], features)
            if why:
                return why
            m = x['mult']
            if isinstance(m, bool) or not isinstance(m, (int, float)) or not MULT_LO <= float(m) <= MULT_HI:
                return f'mult outside {MULT_LO}..{MULT_HI}'
        return None
    return f"unknown rule kind {r.get('kind')}"


def needed(w):
    r = w['rule']
    whens = [r['when']] if r['kind'] == 'filter' else [x['when'] for x in r['rules']]
    return sorted({c['f'] for wh in whens for c in wh})


def load(features, root=None):
    """[{'id', 'w' (or None), 'invalid' (reason or None), 'needs'}] for every winner file, sorted by id; cached per (dir mtime, file list). Never raises."""
    d = root or WINNERS_DIR
    try:
        files = sorted(glob.glob(os.path.join(d, '*.json')))[:MAX_WINNERS]
        key = (d, tuple((f, os.path.getmtime(f)) for f in files), tuple(sorted(features)))
        if _CACHE['key'] == key:
            return _CACHE['winners']
        out = []
        for f in files:
            name = os.path.splitext(os.path.basename(f))[0]
            try:
                with open(f, encoding='utf-8') as fh:
                    w = json.load(fh)
                why = validate(w, set(features))
            except (OSError, ValueError) as e:
                w, why = None, e.__class__.__name__
            out.append(dict(id=(w or {}).get('id', name) if not why else name, w=None if why else w, invalid=why, needs=needed(w) if not why else []))
        _CACHE.update(key=key, winners=out)
        return out
    except Exception as e:  # noqa: BLE001
        log.warning('brain overlay: winners not loaded (%s)', e.__class__.__name__)
        return []


def capture(row, side, prob, needs):
    """The values a winner needs, from the champion's feature row at the signal hour (float32, as the trainer's matrix) + side / prob. Never raises."""
    out = {}
    import numpy as np
    for f in needs:
        try:
            if f == 'side':
                out[f] = 1 if side == 'LONG' else -1
            elif f == 'prob':
                out[f] = float(np.float32(prob))
            else:
                v = float(np.float32(row[f]))
                if math.isfinite(v):
                    out[f] = int(v) if f in EQ_FIELDS else v
        except Exception:  # noqa: BLE001
            pass
    return out


def _match(when, cap):
    return all(OPS[c['op']](cap[c['f']], c['v']) for c in when)


def _t(s):
    return str(s or '')


def _realized(closes, t):
    """(equity, peak) of the overlay's realized R curve using only the trades closed at or before t (in close order)."""
    eq = peak = 0.0
    for c_t, _, rm in sorted((c for c in closes if c[0] <= t), key=lambda c: c[0]):
        eq += rm
        peak = max(peak, eq)
    return eq, peak


def evaluate(w, trades_closed):
    """Pure: the winner's overlay over the champion book's CLOSED shadow trades (each with 'net_R', 'entry_time', 'brain_closed_t' and 'brain_cap').
    Returns {'n', 'base_R', 'over_R', 'diff', 'dd', 'skipped', 'capped', 'asked_mean', 'applied_mean'}."""
    need = needed(w)
    rows = [s for s in trades_closed if isinstance(s.get('brain_cap'), dict) and all(f in s['brain_cap'] for f in need) and s.get('net_R') is not None]
    rows.sort(key=lambda s: _t(s.get('entry_time')))
    r = w['rule']
    base, over, asked, applied = [], [], [], []
    skipped = capped = 0
    risk = float(config.RISK_PCT)
    closes = []                                                     # (close time, applied risk pct, R x applied) of the trades taken so far
    for s in rows:
        R = float(s['net_R'])
        base.append(R)
        cap = s['brain_cap']
        if r['kind'] == 'filter':
            if _match(r['when'], cap):
                skipped += 1
                continue
            m = 1.0
        else:
            m = next((float(x['mult']) for x in r['rules'] if _match(x['when'], cap)), 1.0)
            asked.append(m)
            t_open = _t(s.get('entry_time'))
            open_risk = sum(p for c_t, p, _ in closes if c_t > t_open)
            eq, peak = _realized(closes, t_open)                     # no look-ahead: only trades already CLOSED at this open time
            a = m
            if eq < peak:
                a = min(a, 1.0)                                     # no increase while the overlay book is below its peak
            a = min(a, MAX_TRADE_RISK_PCT / risk) if risk > 0 else a
            if risk > 0 and open_risk + a * risk > MAX_OPEN_RISK_PCT:
                a = max(0.0, (MAX_OPEN_RISK_PCT - open_risk) / risk)
            if a < m:
                capped += 1
            applied.append(a)
            closes.append((_t(s.get('brain_closed_t') or s.get('entry_time')), a * risk, R * a))
            m = a
        over.append(R * m)
    dd = 0.0
    e = p = 0.0
    for x in over:
        e += x
        p = max(p, e)
        dd = max(dd, p - e)
    n = len(base)
    return dict(n=n, base_R=(sum(base) / n if n else None), over_R=(sum(over) / len(over) if over else None),
                diff=((sum(over) / len(over)) - (sum(base) / n) if over and n else None), dd=dd, skipped=skipped, capped=capped,
                asked_mean=(sum(asked) / len(asked) if asked else None), applied_mean=(sum(applied) / len(applied) if applied else None))


def report_lines(winners, champion_closed):
    """The /shadow block (Arabic). Never raises; '' when no winner file exists."""
    if not winners:
        return ''
    lines = ['🧠 <b>أفكار العقل في الظل</b> (على إشارات الموديل الحالي بس، مفيش أي صفقة حقيقية)']
    for x in winners:
        if x['invalid']:
            lines.append(f"• {_esc(x['id'])}: ملف مش صالح ({_esc(x['invalid'])}) - مش متطبق")
            continue
        try:
            ev = evaluate(x['w'], champion_closed)
        except Exception as e:  # noqa: BLE001
            lines.append(f"• {_esc(x['id'])}: خطأ في الحساب ({e.__class__.__name__})")
            continue
        kind = 'فلتر' if x['w']['rule']['kind'] == 'filter' else 'حجم'
        if not ev['n']:
            lines.append(f"• {_esc(x['id'])} ({kind}): لسه مفيش صفقات مقفولة")
            continue
        extra = (f" | اتشال {ev['skipped']}" if x['w']['rule']['kind'] == 'filter'
                 else f" | المضاعف المطلوب {ev['asked_mean']:.2f} المتطبق {ev['applied_mean']:.2f} (اتقص {ev['capped']})")
        lines.append(f"• {_esc(x['id'])} ({kind}): {ev['n']} صفقة | الموديل {ev['base_R']:+.3f}R | بالفكرة {ev['over_R']:+.3f}R | الفرق {ev['diff']:+.3f}R | DD {ev['dd']:.2f}R{extra}")
    return '\n'.join(lines)


def _esc(s):
    import html
    return html.escape(str(s))
