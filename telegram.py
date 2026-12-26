import html
import itertools
import json
import logging
import os
import re
import sys
import threading
import time
import requests
import config

log = logging.getLogger('telegram')
API = 'https://api.telegram.org/bot{}/{}'
_dry_ids = itertools.count(1)

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def _redact(exc):
    """Telegram's API embeds the bot token directly in the request URL
    (api.telegram.org/bot<TOKEN>/<method>), and a network-level exception from `requests`
    (ConnectionError, Timeout, ...) includes the full URL it was trying to reach in its own
    string representation - so logging a raw exception object would leak the token in plaintext
    on any connection error. Every log line below goes through this first."""
    text = str(exc)
    if config.TELEGRAM_BOT_TOKEN:
        text = text.replace(config.TELEGRAM_BOT_TOKEN, '***')
    return text


def _buttons_text(reply_markup):
    if not reply_markup:
        return ''
    labels = [b['text'] for row in reply_markup.get('inline_keyboard', []) for b in row]
    return '\n[buttons] ' + ' | '.join(labels) if labels else ''


_ref = threading.local()
SEND_LOG_FILE = 'telegram_sent.jsonl'
SEND_LOG_MAX_BYTES = 2_000_000
_log_lock = threading.Lock()


class ref:
    """`with telegram.ref(trade_id): telegram.send(...)` - names the trade a message is about in the send log (nothing else changes)."""

    def __init__(self, trade_id):
        self.trade_id = trade_id

    def __enter__(self):
        self.prev = getattr(_ref, 'v', None)
        _ref.v = self.trade_id

    def __exit__(self, *a):
        _ref.v = self.prev
        return False


_quiet = threading.local()


class quiet:
    """`with telegram.quiet(): telegram.send(...)` - the message arrives WITHOUT a sound/vibration (Telegram's disable_notification): routine information (a TP leg that filled, a winning close,
    the daily report, a clean restart). Everything not sent inside this block stays loud, so an alert (missing SL, failed close, stop, error) is never muted by accident."""

    def __enter__(self):
        self.prev = getattr(_quiet, 'v', False)
        _quiet.v = True

    def __exit__(self, *a):
        _quiet.v = self.prev
        return False


def _first_line(text):
    for ln in str(text).splitlines():
        ln = re.sub(r'<[^>]+>', '', ln).strip()
        if ln:
            return ln[:200]
    return ''


def _log_sent(text, ok, suppressed=False):
    """Append-only audit of what the bot sent: time (UTC), ok, trade id, first line. Never raises, never holds the text beyond the first line."""
    if not config.TELEGRAM_SEND_LOG:
        return
    try:
        path = os.path.join(config.DATA_DIR, SEND_LOG_FILE)
        row = {'t': time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime()), 'ok': bool(ok), 'ref': getattr(_ref, 'v', None), 'line': _first_line(text)}
        if suppressed:
            row['suppressed'] = True
        with _log_lock:
            try:
                if os.path.getsize(path) > SEND_LOG_MAX_BYTES:
                    os.replace(path, path + '.1')
            except OSError:
                pass
            with open(path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
    except Exception:  # noqa: BLE001
        pass


def recent_sent(n=15, needle=None):
    """A10: the last `n` rows of the send log (newest last), optionally only rows whose first line / trade id contains `needle` (case-insensitive). Read-only, never raises, [] when there is no log."""
    rows = []
    path = os.path.join(config.DATA_DIR, SEND_LOG_FILE)
    try:
        for p in (path + '.1', path):
            if os.path.exists(p):
                with open(p, encoding='utf-8') as f:
                    for line in f:
                        try:
                            rows.append(json.loads(line))
                        except ValueError:
                            continue
        if needle:
            nd = str(needle).lower()
            rows = [r for r in rows if nd in str(r.get('line', '')).lower() or nd in str(r.get('ref') or '').lower()]
        return rows[-max(1, int(n)):]
    except Exception:  # noqa: BLE001
        return []


def log_suppressed(text):
    """A message the bot decided NOT to send (e.g. testnet notifications off) - still in the log, marked."""
    _log_sent(text, False, suppressed=True)


_DEAD = {'send': 0, 'poll': 0}                   # A72: consecutive failures per kind
_DEAD_ALERTED = {}                               # kind -> epoch seconds of the last dead-channel alarm
_DEAD_LOCK = threading.Lock()


def _channel_result(kind, ok, now=None):
    """A72: counts consecutive Telegram failures per kind ('send' / 'poll'). The Nth in a row (config.TELEGRAM_DEAD_ALARM_N, 0 = off) pings the healthcheck FAIL URL (an email
    from healthchecks.io), then at most once an hour while it stays dead. A success resets the count. Never raises, never blocks, no Telegram call."""
    try:
        n = config.TELEGRAM_DEAD_ALARM_N
        if n <= 0:
            return
        with _DEAD_LOCK:
            if ok:
                _DEAD[kind] = 0
                return
            _DEAD[kind] = _DEAD.get(kind, 0) + 1
            count = _DEAD[kind]
            t = time.time() if now is None else now
            if count < n or t - _DEAD_ALERTED.get(kind, -1e12) < 3600:
                return
            _DEAD_ALERTED[kind] = t
        import healthcheck
        healthcheck.ping_fail(f'telegram dead channel: {count} {kind} failures in a row')
    except Exception:  # noqa: BLE001
        pass


def send(text, reply_markup=None):
    mid = _send(text, reply_markup)
    _log_sent(text, mid is not None)
    if config.TELEGRAM_BOT_TOKEN and not config.DRY_RUN:
        _channel_result('send', mid is not None)
    return mid


def _send(text, reply_markup=None):
    """Returns the Telegram message_id, or None on failure. In DRY_RUN/no-token mode, prints
    to console and returns a fake incrementing id so callers can still exercise the edit/button flow."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print('\n' + '=' * 60 + '\n' + text + _buttons_text(reply_markup) + '\n' + '=' * 60, flush=True)
        return next(_dry_ids)
    payload = {'chat_id': config.TELEGRAM_CHAT_ID, 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
    if reply_markup:
        payload['reply_markup'] = reply_markup
    if getattr(_quiet, 'v', False):
        payload['disable_notification'] = True
    for attempt in range(3):
        try:
            r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'sendMessage'), json=payload, timeout=15)
            if r.status_code == 200:
                return r.json()['result']['message_id']
            log.warning('telegram send %s %s', r.status_code, r.text[:200])
            if r.status_code == 400 and payload.get('parse_mode') and "parse entities" in r.text.lower():
                # item 7: dynamic text (an exception, an HTML error page) broke the HTML entities. Never lose the alert: resend once as plain text (our own tags stripped).
                payload = dict(payload, text=_plain(text))
                payload.pop('parse_mode', None)
                continue
            if r.status_code == 429:
                time.sleep(int(r.json().get('parameters', {}).get('retry_after', 5)))
        except Exception as e:
            log.warning('telegram send error %s', _redact(e))
            time.sleep(2)
    return None


_TAGS = re.compile(r'</?(?:b|strong|i|em|u|s|code|pre|a)(?:\s[^>]*)?>', re.I)


def _plain(text):
    """HTML text -> plain text for the parse-error fallback: only OUR formatting tags are removed; any other '<...>' was dynamic text and stays visible."""
    return html.unescape(_TAGS.sub('', text))


def send_long(text, reply_markup=None, chunk_size=3500):
    """AUDIT v3 / Layer 7: Telegram rejects any single sendMessage outright (HTTP 400) once its
    text passes 4096 characters - a limit this codebase has no general guard against, since every
    other message (signals, /status, /stats, ...) is built from a small, config-bounded number of
    lines. /account is the one exception: it lists account_sync's manual_positions, which is
    bounded only by however many positions the user actually has open on real Binance right now
    (the user trades manually there too - see account_sync.py) - nothing in this codebase caps
    that count, so it can genuinely exceed 4096 chars with enough real positions. Splits into
    chunk_size-char pieces (comfortably under 4096, leaving headroom for HTML tag overhead this
    function doesn't itself account for) and sends each as its own message - only the LAST chunk
    gets reply_markup, if any. Returns the list of message_ids actually sent (possibly shorter
    than the chunk count, if one in the middle fails - the rest are still attempted)."""
    if len(text) <= chunk_size:
        mid = send(text, reply_markup)
        return [mid] if mid else []
    chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
    ids = []
    for i, chunk in enumerate(chunks):
        mid = send(chunk, reply_markup if i == len(chunks) - 1 else None)
        if mid:
            ids.append(mid)
    return ids


def edit_message(message_id, text, reply_markup=None):
    """Edits a previously sent message's text/keyboard. reply_markup=None clears any buttons.
    Returns True on success (including the harmless 'message is not modified' case)."""
    if message_id is None:
        return False
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print('\n' + '-' * 60 + f'\n[EDIT {message_id}]\n' + text + _buttons_text(reply_markup) + '\n' + '-' * 60, flush=True)
        return True
    payload = {'chat_id': config.TELEGRAM_CHAT_ID, 'message_id': message_id, 'text': text, 'parse_mode': 'HTML',
               'disable_web_page_preview': True, 'reply_markup': reply_markup or {'inline_keyboard': []}}
    try:
        r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'editMessageText'), json=payload, timeout=15)
        if r.status_code == 200 or 'not modified' in r.text.lower():
            return True
        log.warning('telegram edit %s %s', r.status_code, r.text[:200])
    except Exception as e:
        log.warning('telegram edit error %s', _redact(e))
    return False


def send_document(path, caption=None, chat_id=None, timeout=30):
    """Sends a local file as a Telegram document (/export_research, T0.3 backups). `chat_id` defaults
    to the owner chat; backups pass BACKUP_CHAT_ID. Returns True on success. Never logs the chat id."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print(f'[doc] {path}', flush=True)
        return True
    try:
        with open(path, 'rb') as f:
            data = {'chat_id': chat_id or config.TELEGRAM_CHAT_ID}
            if caption:
                data['caption'] = caption
            r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'sendDocument'), data=data,
                              files={'document': (os.path.basename(path), f)}, timeout=timeout)
            if r.status_code == 200:
                return True
            log.warning('telegram send_document %s %s', r.status_code, r.text[:200])
    except Exception as e:
        log.warning('telegram send_document error %s', _redact(e))
    return False


def send_to(chat_id, text):
    """One plain-text message to an ARBITRARY chat (used only by /chatid). No parse_mode, no retries,
    and the chat id is never logged. Returns True on success."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print(f'[send_to] {text}', flush=True)
        return True
    try:
        r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'sendMessage'),
                          json={'chat_id': chat_id, 'text': text}, timeout=15)
        if r.status_code == 200:
            return True
        log.warning('telegram send_to %s', r.status_code)
    except Exception as e:
        log.warning('telegram send_to error %s', _redact(e))
    return False


def download_file(file_id, max_bytes):
    """Downloads a file the bot can see (getFile; Telegram caps bot downloads at 20 MB). Returns the
    bytes, or None on any failure / if it is larger than max_bytes. Never logs the token or URL."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        return None
    try:
        r = requests.get(API.format(config.TELEGRAM_BOT_TOKEN, 'getFile'), params={'file_id': file_id}, timeout=15)
        if r.status_code != 200:
            return None
        info = r.json().get('result') or {}
        if info.get('file_size', 0) > max_bytes or not info.get('file_path'):
            return None
        url = f'https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}/{info["file_path"]}'
        d = requests.get(url, timeout=60)
        if d.status_code == 200 and len(d.content) <= max_bytes:
            return d.content
    except Exception as e:
        log.warning('telegram download_file error %s', _redact(e))
    return None


def answer_callback(callback_id, text=None, show_alert=False):
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print(f'[toast] {text or ""}', flush=True)
        return True
    try:
        r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'answerCallbackQuery'),
                          json={'callback_query_id': callback_id, 'text': text or '', 'show_alert': show_alert}, timeout=15)
        return r.status_code == 200
    except Exception as e:
        log.warning('telegram answer_callback error %s', _redact(e))
        return False


def get_updates(offset):
    if not config.TELEGRAM_BOT_TOKEN:
        return []
    try:
        r = requests.get(API.format(config.TELEGRAM_BOT_TOKEN, 'getUpdates'),
                         params={'offset': offset, 'timeout': 50, 'allowed_updates': '["message","callback_query"]'},
                         timeout=60)
        body = r.json()
        if r.status_code != 200 or not body.get('ok', True):          # A72: a rejected poll (401, 409, 5xx) is a failure too
            _channel_result('poll', False)
            time.sleep(5)
            return []
        _channel_result('poll', True)
        return body.get('result', [])
    except Exception:
        _channel_result('poll', False)
        time.sleep(5)
        return []
