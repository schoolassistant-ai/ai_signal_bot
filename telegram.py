import itertools
import logging
import os
import sys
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


def send(text, reply_markup=None):
    """Returns the Telegram message_id, or None on failure. In DRY_RUN/no-token mode, prints
    to console and returns a fake incrementing id so callers can still exercise the edit/button flow."""
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print('\n' + '=' * 60 + '\n' + text + _buttons_text(reply_markup) + '\n' + '=' * 60, flush=True)
        return next(_dry_ids)
    payload = {'chat_id': config.TELEGRAM_CHAT_ID, 'text': text, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
    if reply_markup:
        payload['reply_markup'] = reply_markup
    for attempt in range(3):
        try:
            r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'sendMessage'), json=payload, timeout=15)
            if r.status_code == 200:
                return r.json()['result']['message_id']
            log.warning('telegram send %s %s', r.status_code, r.text[:200])
            if r.status_code == 429:
                time.sleep(int(r.json().get('parameters', {}).get('retry_after', 5)))
        except Exception as e:
            log.warning('telegram send error %s', _redact(e))
            time.sleep(2)
    return None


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
        return r.json().get('result', [])
    except Exception:
        time.sleep(5)
        return []
