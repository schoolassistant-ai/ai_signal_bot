"""AUDIT v3 / Layer 10: optional dead-man heartbeat (healthchecks.io-style - GET the ping URL on
success, GET/POST <ping URL>/fail with a short reason on failure). Entirely off if
config.HEALTHCHECK_URL isn't set. This is what catches the bot process HANGING (alive but stuck)
rather than dying outright - a dead process is already handled by Railway's own restart policy,
but a hang never exits, so nothing else here would ever notice.

HEALTHCHECK_URL is a capability URL (whoever has it can both see AND spoof this bot's heartbeat -
functionally a bearer token embedded in the URL path, same as the Telegram bot token). It is
NEVER logged, including inside an exception's own string representation - a `requests`
ConnectionError/Timeout includes the full URL it was trying to reach, which is exactly how the
Telegram bot token leaked into logs in an earlier audit finding; the same redaction is applied
here from the start."""
import logging

import requests
import config

log = logging.getLogger('healthcheck')


def _redact(exc):
    """Only the exception CLASS is logged. A requests error text usually carries just the URL PATH (host + '/<uuid>'), which is the secret and which a replace of the full URL would
    miss (found by the A3 safety review, 2026-11-26)."""
    return exc.__class__.__name__


def ping_ok():
    """Call at the end of every successful hourly cycle. Never raises."""
    if not config.HEALTHCHECK_URL:
        return
    try:
        requests.get(config.HEALTHCHECK_URL, timeout=config.HEALTHCHECK_TIMEOUT_SECONDS)
    except Exception as e:
        log.warning('healthcheck ping (ok) failed: %s', _redact(e))


def ping_alive(reason):
    """A28: a SUCCESS ping (POST to the check URL) whose body carries `reason` - the process is alive but the cycle was banned. healthchecks.io stores the body in the
    event log and resets the period timer (a /log ping would not count as a success, so the check would still go down by timeout). Never raises."""
    if not config.HEALTHCHECK_URL:
        return
    try:
        requests.post(config.HEALTHCHECK_URL, data=str(reason)[:500], timeout=config.HEALTHCHECK_TIMEOUT_SECONDS)
    except Exception as e:
        log.warning('healthcheck ping (alive) failed: %s', _redact(e))


def ping_fail(reason):
    """Call if a cycle raises, with a short reason. Never raises."""
    if not config.HEALTHCHECK_URL:
        return
    try:
        url = config.HEALTHCHECK_URL.rstrip('/') + '/fail'
        requests.post(url, data=str(reason)[:500], timeout=config.HEALTHCHECK_TIMEOUT_SECONDS)
    except Exception as e:
        log.warning('healthcheck ping (fail) failed: %s', _redact(e))
