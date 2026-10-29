import logging
import sys
import time
import requests
import config

log = logging.getLogger('telegram')
API = 'https://api.telegram.org/bot{}/{}'

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def send(text):
    if config.DRY_RUN or not config.TELEGRAM_BOT_TOKEN:
        print('\n' + '=' * 60 + '\n' + text + '\n' + '=' * 60, flush=True)
        return True
    for attempt in range(3):
        try:
            r = requests.post(API.format(config.TELEGRAM_BOT_TOKEN, 'sendMessage'),
                              json={'chat_id': config.TELEGRAM_CHAT_ID, 'text': text, 'parse_mode': 'HTML',
                                    'disable_web_page_preview': True}, timeout=15)
            if r.status_code == 200:
                return True
            log.warning('telegram %s %s', r.status_code, r.text[:200])
            if r.status_code == 429:
                time.sleep(int(r.json().get('parameters', {}).get('retry_after', 5)))
        except Exception as e:
            log.warning('telegram error %s', e)
            time.sleep(2)
    return False


def get_updates(offset):
    if not config.TELEGRAM_BOT_TOKEN:
        return []
    try:
        r = requests.get(API.format(config.TELEGRAM_BOT_TOKEN, 'getUpdates'),
                         params={'offset': offset, 'timeout': 50}, timeout=60)
        return r.json().get('result', [])
    except Exception:
        time.sleep(5)
        return []
