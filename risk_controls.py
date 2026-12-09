"""A55 (HIGH tier, flag TELEGRAM_RISK_CONTROLS, default OFF; Ahmed's decision 2026-12-09): three owner-only Telegram risk controls with fixed ceilings.

  /set_risk <pct>        RISK_PCT        0.10 .. 1.00   (% of balance lost when an SL is hit)
  /set_leverage <x>      LEVERAGE        2 .. 10
  /set_max_trades <n>    MAX_OPEN_LIVE   1 .. 10        (integer)
  /reset_risk            back to the env values (the Railway variables), override removed

NOT changeable here (env only): MAX_NOTIONAL_PER_TRADE, MAX_TOTAL_MARGIN, DAILY_LOSS_LIMIT_R (3R), EQUITY_STOP_PCT, and everything else.
Two steps: the command states old -> new and asks for 'confirm'; a LOWER or equal value is applied by `<command> <value> confirm`; a RAISE above the current value
needs a second confirm that states the new max total open risk (risk x max trades): `<command> <value> confirm2`. A pending step expires after 5 minutes and is
only in memory (a restart cancels it). Applies to NEW entries only: every reader of these three values reads config.<NAME> at the moment of the entry, and an
open trade keeps its own stored risk / leverage. The override is persisted (DATA_DIR/risk_override.json), re-applied at startup within the ceilings, every change
is logged and announced (old -> new), and /flags shows the effective value with its source. The SL, closes, the daily limit and the equity stop are not touched.
"""
import json
import logging
import math
import os
import threading
import time

import config

log = logging.getLogger(__name__)

# name -> (config attribute, low, high, is_int, command)
CONTROLS = {
    'risk': ('RISK_PCT', 0.10, 1.00, False, '/set_risk'),
    'leverage': ('LEVERAGE', 2, 10, True, '/set_leverage'),             # whole numbers only: the exchange gets int(leverage)
    'max_trades': ('MAX_OPEN_LIVE', 1, 10, True, '/set_max_trades'),
}
BY_COMMAND = {v[4]: k for k, v in CONTROLS.items()}
CONFIRM_TTL_S = 300.0
_LOCK = threading.Lock()
_PENDING = {}                  # key -> {'value', 'stage', 'ts'}
_ENV = {}                      # attribute -> the env/default value the process started with (captured once)


def _path():
    return os.path.join(config.DATA_DIR, 'risk_override.json')


def _capture_env():
    for attr, *_ in CONTROLS.values():
        _ENV.setdefault(attr, getattr(config, attr))


def env_value(attr):
    _capture_env()
    return _ENV[attr]


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d.get('set') if isinstance(d, dict) and isinstance(d.get('set'), dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning('risk override file unreadable (%s) - the env values stay', e.__class__.__name__)
        return {}


def _load_env_at():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d.get('env_at') if isinstance(d.get('env_at'), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _save(overrides):
    env_at = {a: _ENV.get(a) for a in overrides}                   # the env/default value at the time of the override: a later Railway change cancels it at startup
    tmp = _path() + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'version': 1, 'set': overrides, 'env_at': env_at, 'saved_at': time.time()}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _path())


def parse(key, text):
    """The validated value or raises ValueError with a short Arabic reason. Never accepts NaN/inf or a value outside the ceilings."""
    attr, lo, hi, is_int, _ = CONTROLS[key]
    try:
        v = float(str(text).replace('%', '').replace('x', '').replace('X', '').strip())
    except ValueError:
        raise ValueError('القيمة لازم تكون رقم') from None
    if not math.isfinite(v):
        raise ValueError('القيمة لازم تكون رقم')
    if is_int:
        if v != int(v):
            raise ValueError('لازم رقم صحيح')
        v = int(v)
    else:
        v = round(v, 2)
    if not (lo <= v <= hi):
        raise ValueError(f'المسموح من {lo:g} لـ {hi:g} بس')
    return v


def effective(key):
    return getattr(config, CONTROLS[key][0])


def source(key):
    """'telegram override' when the effective value differs from the env value because of an override, else the caller's env/default label."""
    attr = CONTROLS[key][0]
    return 'telegram override' if attr in _load() and getattr(config, attr) != env_value(attr) else None


def max_total_open_risk(risk=None, trades=None):
    return (risk if risk is not None else config.RISK_PCT) * (trades if trades is not None else config.MAX_OPEN_LIVE)


def _disable_stale_file():
    """QA #15: with the flag off a saved override must not wait to come back later (e.g. 1.00 % x 10 re-applied weeks after the flag was switched off): rename it to .disabled."""
    try:
        if os.path.exists(_path()):
            os.replace(_path(), _path() + '.disabled')
            log.warning('risk override file renamed to .disabled (TELEGRAM_RISK_CONTROLS is off)')
    except OSError as e:
        log.warning('risk override file not renamed (%s)', e.__class__.__name__)


def apply_startup():
    """Called once at startup, before the first cycle. With the flag off nothing is read or changed. Values outside the ceilings are ignored (logged)."""
    _capture_env()
    if not config.TELEGRAM_RISK_CONTROLS:
        _disable_stale_file()
        return {}
    done, dropped = {}, []
    saved, env_at = _load(), _load_env_at()
    for key, (attr, *_rest) in CONTROLS.items():
        raw = saved.get(attr)
        if raw is None:
            continue
        if env_at.get(attr) != _ENV[attr]:                          # a missing / unknown env_at is treated as changed: the override is dropped (fail closed)
            dropped.append(attr)                                    # the Railway value changed since the override: the newer env decision wins
            continue
        try:
            v = parse(key, raw)
        except ValueError:
            log.warning('risk override %s=%r ignored (outside the ceilings)', attr, raw)
            continue
        setattr(config, attr, type(getattr(config, attr))(v))
        done[attr] = v
    if dropped:
        keep = {a: v for a, v in saved.items() if a not in dropped}
        try:
            if keep:
                _save(keep)
            else:
                os.remove(_path())
        except OSError:
            pass
    if done or dropped:
        log.warning('risk override at startup: applied %s, dropped (env changed) %s, env %s', done, dropped, {a: _ENV[a] for a in list(done) + dropped})
        _notify_startup(done, dropped)
    return done


def _notify_startup(done, dropped):
    try:
        import telegram
        parts = []
        if done:
            parts.append('تعديلات تيليجرام شغّالة: ' + '، '.join(f'{a} = {v:g} (Railway: {_ENV[a]:g})' for a, v in done.items()))
        if dropped:
            parts.append('اتلغت لأن قيمة Railway اتغيّرت: ' + '، '.join(f'{a} = {_ENV[a]:g}' for a in dropped))
        telegram.send('⚙️ ' + chr(10).join(parts))
    except Exception as e:  # noqa: BLE001
        log.warning('risk override notice failed (%s)', e.__class__.__name__)


def _fmt(key, v):
    return f'{int(v)}' if CONTROLS[key][3] else f'{v:g}'


def _new_total_text(key, v):
    risk = v if key == 'risk' else config.RISK_PCT
    trades = v if key == 'max_trades' else config.MAX_OPEN_LIVE
    cap = int(getattr(config, 'MAX_OPEN', trades))                 # signal slots (env only): more live trades than MAX_OPEN can never be open at once
    eff = min(int(trades), cap)
    note = f' - ملحوظة: سقف الإشارات MAX_OPEN = {cap} (من Railway) فالفعلي {eff} صفقات' if cap < int(trades) else ''
    return f'{max_total_open_risk(risk, trades):.2f}% ({risk:g}% × {int(trades)} صفقات){note}'


def _balance():
    """The balance the sizing uses (live wallet when available); None when it can't be read - the % figures are still shown."""
    try:
        import account_sync
        b, _src = account_sync.get_balance_for_sizing()
        return float(b) if b and float(b) > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _usd(pct, bal):
    return f' (~${bal * pct / 100:,.0f})' if bal else ''


def worst_case_text(key, v):
    try:
        return _worst_case_text(key, v)
    except Exception:  # noqa: BLE001
        return ''                                               # the confirmation must never fail on the extra figures


def _worst_case_text(key, v):
    """QA #3/Q4 (Ahmed 2026-12-09): the new worst case, in % of balance and $: every open SL hit at once, and the daily limit (DAILY_LOSS_LIMIT_R is in R, so it grows with the risk %)."""
    risk = float(v if key == 'risk' else config.RISK_PCT)
    trades = int(v if key == 'max_trades' else config.MAX_OPEN_LIVE)
    trades = min(trades, int(getattr(config, 'MAX_OPEN', trades)))
    bal = _balance()
    worst = risk * trades
    daily = risk * float(config.DAILY_LOSS_LIMIT_R)
    return (f'أسوأ حالة (كل الـSL المفتوحة تضرب مرة واحدة، من غير فجوات): {worst:.2f}%{_usd(worst, bal)} من الرصيد\n'
            f'حد الخسارة اليومي {config.DAILY_LOSS_LIMIT_R:g}R = {daily:.2f}%{_usd(daily, bal)} من الرصيد (بالـR فبيكبر مع نسبة المخاطرة)')


def handle(command, args, send, now=None):
    """The owner command. `send(text)` -> message id. Returns a short status string (for tests). Never raises."""
    try:
        return _handle(command, args, send, now if now is not None else time.time())
    except Exception as e:  # noqa: BLE001
        log.warning('risk control failed (%s)', e.__class__.__name__)
        try:
            send('فشل الأمر: ' + e.__class__.__name__ + ' (مفيش تغيير)')
        except Exception:  # noqa: BLE001
            pass
        return 'error'


def _handle(command, args, send, now):
    if not config.TELEGRAM_RISK_CONTROLS:
        send('تحكم المخاطرة من تيليجرام مقفول (TELEGRAM_RISK_CONTROLS). الإعدادات من Railway بس.')
        return 'off'
    _capture_env()
    if command == '/reset_risk':
        return _reset(args, send, now)
    key = BY_COMMAND.get(command)
    if key is None:
        return 'unknown'
    attr, lo, hi, is_int, cmd = CONTROLS[key]
    if not args:
        send(f'{cmd} <القيمة> (من {lo:g} لـ {hi:g}). الحالي: {_fmt(key, effective(key))} (الأصلي من Railway: {_fmt(key, _ENV[attr])}). بتأكيدين، ومبيأثرش على الصفقات المفتوحة.')
        return 'usage'
    try:
        v = parse(key, args[0])
    except ValueError as e:
        send(f'{cmd}: {e}')
        return 'invalid'
    step = args[1].lower() if len(args) > 1 else ''
    old = effective(key)
    with _LOCK:
        for k in [k for k, p in _PENDING.items() if now - p['ts'] > CONFIRM_TTL_S]:
            _PENDING.pop(k, None)
        p = _PENDING.get(key)
        if v == old:
            _PENDING.pop(key, None)
            send(f'{cmd}: القيمة الحالية بالفعل {_fmt(key, old)} - مفيش تغيير.')
            return 'same'
        raising = v > old
        if step not in ('confirm', 'confirm2'):
            _PENDING[key] = dict(value=v, stage=1, ts=now)
            send(f'⚠️ {cmd}: {_fmt(key, old)} ← {_fmt(key, v)} (للصفقات الجديدة بس).\nللتأكيد: {cmd} {_fmt(key, v)} confirm')
            return 'staged'
        if p is None or p['value'] != v:
            send(f'{cmd}: ابدأ من الأول بـ {cmd} {_fmt(key, v)} (مفيش خطوة سابقة صالحة).')
            return 'no_pending'
        if raising and step == 'confirm':
            p.update(stage=2, ts=now)
            send(f'🔺 زيادة: {_fmt(key, old)} ← {_fmt(key, v)}\nأقصى مخاطرة إجمالية مفتوحة بعد التغيير: {_new_total_text(key, v)}\n{worst_case_text(key, v)}\n'
                 f'تأكيد أخير: {cmd} {_fmt(key, v)} confirm2')
            return 'stage2'
        if raising and (step != 'confirm2' or p['stage'] < 2):
            send(f'{cmd}: الزيادة محتاجة التأكيد التاني ({cmd} {_fmt(key, v)} confirm2) بعد ما تضغط confirm.')
            return 'need_confirm2'
        _PENDING.pop(key, None)
        overrides = _load()
        overrides[attr] = v
        try:
            _save(overrides)
        except OSError as e:
            send(f'{cmd}: ما قدرتش أحفظ التغيير ({e.__class__.__name__}) - مفيش تغيير.')
            return 'save_failed'
        setattr(config, attr, type(getattr(config, attr))(v))          # keeps LEVERAGE a float and MAX_OPEN_LIVE an int
    log.warning('risk control: %s %s -> %s (telegram override; env %s)', attr, old, v, _ENV[attr])
    send(f'✅ {attr}: {_fmt(key, old)} ← {_fmt(key, v)} (للصفقات الجديدة بس)\nأقصى مخاطرة إجمالية مفتوحة: {_new_total_text(key, v)}\n{worst_case_text(key, v)}\nالرجوع لقيم Railway: /reset_risk')
    return 'applied'


def _active_overrides():
    """Attributes to restore: those in the saved file AND those whose live value differs from the Railway value (a file deleted / unreadable while running must not leave
    an override alive in memory)."""
    known = {c[0] for c in CONTROLS.values()}
    out = {a: v for a, v in _load().items() if a in known}                  # an unknown key in a hand-edited file is ignored, never indexed
    for attr, *_rest in CONTROLS.values():
        if getattr(config, attr) != _ENV[attr]:
            out.setdefault(attr, getattr(config, attr))
    return out


def _reset(args, send, now):
    overrides = _active_overrides()
    if not overrides:
        send('/reset_risk: مفيش تعديل شغال - القيم من Railway.')
        return 'nothing'
    if not args or args[0].lower() != 'confirm':
        send('هيرجّع ' + '، '.join(f'{a} ← {_ENV.get(a)}' for a in overrides) + ' (من Railway).\nللتأكيد: /reset_risk confirm')
        return 'staged'
    with _LOCK:
        try:
            os.remove(_path())
        except OSError as e:
            if os.path.exists(_path()):
                send(f'/reset_risk: ما قدرتش أمسح التعديل ({e.__class__.__name__}) - مفيش تغيير.')
                return 'save_failed'
        changed = {}
        for attr in list(overrides):
            old = getattr(config, attr)
            setattr(config, attr, _ENV[attr])
            changed[attr] = (old, _ENV[attr])
        _PENDING.clear()
    log.warning('risk control: reset to the env values %s', changed)
    send('✅ رجعت لقيم Railway: ' + '، '.join(f'{a}: {o:g} ← {n:g}' for a, (o, n) in changed.items()) + ' (للصفقات الجديدة بس).')
    return 'reset'


def flag_rows():
    """The /flags lines for the three values: the effective value and where it comes from."""
    rows = []
    _capture_env()
    ov = _load() if config.TELEGRAM_RISK_CONTROLS else {}
    for key, (attr, *_rest) in CONTROLS.items():
        v = getattr(config, attr)
        if attr in ov and v != _ENV[attr]:
            src = f'telegram override; env/default {_fmt(key, _ENV[attr])}'
        else:
            raw = os.getenv(attr)
            src = 'env' if raw is not None and raw.strip() else 'default'
        rows.append(f'• {attr} = {_fmt(key, v)} ({src})')
    return rows
