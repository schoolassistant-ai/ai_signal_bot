"""A78: keep request signatures out of error text. A failed signed Binance request raises requests' own error, whose text contains the FULL url including
'...&signature=<hex>'; that text reaches the logs and Telegram. scrub() blanks the hex after 'signature=' (the key header is never in the url). Pure, never raises."""
import re

_SIG = re.compile(r'(signature=)[0-9A-Za-z%]+', re.I)


def scrub(text):
    try:
        return _SIG.sub(r'\1***', str(text))
    except Exception:
        return '<unprintable error>'
