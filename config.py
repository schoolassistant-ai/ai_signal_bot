import os


def _f(name, default):
    v = os.getenv(name)
    return float(v) if v not in (None, '') else default


def _i(name, default):
    v = os.getenv(name)
    return int(v) if v not in (None, '') else default


def _b(name, default):
    v = os.getenv(name)
    return default if v in (None, '') else v.strip().lower() in ('1', 'true', 'yes', 'on')


# Telegram
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '')
TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')

# Account / risk (used only to calculate position size in the messages)
ACCOUNT_BALANCE = _f('ACCOUNT_BALANCE', 1000.0)      # USDT
RISK_PCT = _f('RISK_PCT', 0.25)                       # % of balance lost if SL is hit
LEVERAGE = _f('LEVERAGE', 5.0)
MAINT_MARGIN = _f('MAINT_MARGIN', 0.5)                # % maintenance margin used for the liquidation estimate

# Signals
MAX_OPEN = _i('MAX_OPEN', 5)                          # max TAKEN signals open at the same time
MAX_PENDING = _i('MAX_PENDING', 5)                    # max signals waiting on a take/skip decision
ENTRY_WINDOW_HOURS = _f('ENTRY_WINDOW_HOURS', 2)      # a pending signal expires after this many hours
MIN_VOLUME_USD = _f('MIN_VOLUME_USD', 5_000_000)      # 24h quote volume filter
FUTURES_ONLY = _b('FUTURES_ONLY', True)               # only coins that have a USDT perpetual on Binance Futures
MIN_BARS = _i('MIN_BARS', 1000)                       # minimum 1H history needed to compute the features
WINDOW_BARS = _i('WINDOW_BARS', 2500)                 # 1H candles fetched per coin each hour
EXCLUDE = set(s.strip().upper() for s in os.getenv('EXCLUDE', '').split(',') if s.strip())
TIMEZONE = os.getenv('TIMEZONE', 'Asia/Dubai')
DRY_RUN = _b('DRY_RUN', False)                        # print messages instead of sending them

# Storage (mount a Railway volume at /data so state and retrained models survive redeploys)
DATA_DIR = os.getenv('DATA_DIR', '/data' if os.path.isdir('/data') else os.path.join(os.path.dirname(__file__), 'state'))
BUNDLED_MODEL_DIR = os.path.join(os.path.dirname(__file__), 'models')

# Retraining
RETRAIN_DAYS = _i('RETRAIN_DAYS', 90)
AUTO_RETRAIN = _b('AUTO_RETRAIN', True)

# Performance guard: auto-pause new signals if the current model's recent bot-layer trades are
# losing on average. /resume always overrides (clears the pause regardless of why it triggered).
PERF_GUARD_THRESHOLD = _f('PERF_GUARD_THRESHOLD', -0.15)   # avg realized_R over the window
PERF_GUARD_WINDOW = _i('PERF_GUARD_WINDOW', 50)             # number of most-recent closed signals

# Binance endpoints (Binance blocks US IPs: deploy Railway in a Europe or Asia region)
SPOT_BASES = [b for b in os.getenv('BINANCE_SPOT_BASES', 'https://data-api.binance.vision,https://api.binance.com').split(',') if b]
FUTURES_BASE = os.getenv('BINANCE_FUTURES_BASE', 'https://fapi.binance.com')

# Binance account sync (read-only), phase 1 of 3 - the feature is simply off if either is blank.
BINANCE_API_KEY = os.getenv('BINANCE_API_KEY', '')
BINANCE_API_SECRET = os.getenv('BINANCE_API_SECRET', '')
_account_balance_source = os.getenv('ACCOUNT_BALANCE_SOURCE', '').strip().lower()
ACCOUNT_BALANCE_SOURCE = _account_balance_source or ('binance' if (BINANCE_API_KEY and BINANCE_API_SECRET) else 'env')
MATCH_WINDOW_EXTRA_HOURS = _f('MATCH_WINDOW_EXTRA_HOURS', 1.0)   # grace period past ENTRY_WINDOW_HOURS for auto-take matching
USER_STREAM_KEEPALIVE_MINUTES = _i('USER_STREAM_KEEPALIVE_MINUTES', 30)
BINANCE_FUTURES_WS_BASE = os.getenv('BINANCE_FUTURES_WS_BASE', 'wss://fstream.binance.com')

# Coins the model is retrained on (validated set). Live signals cover every liquid coin.
TRAIN_SYMBOLS = os.getenv('TRAIN_SYMBOLS', ','.join([
    'XRP', 'SUI', 'DOGE', 'WLD', 'ENA', 'PEPE', 'ADA', 'PUMP', 'TRX', 'STRK', 'ONDO', 'FET', 'ZRO', 'HBAR', 'FIL', 'ARB', 'XLM',
    'TIA', 'TRUMP', 'DOT', 'APT', 'GTC', 'ASTER', 'PENGU', 'OP', 'AI', 'XPL', 'ERA', 'BMT', 'RAY', 'POL', 'PYTH', 'SEI', 'NIL',
    'RENDER', 'ETHFI', 'ATOM', 'CRV', 'VIRTUAL', 'ALGO', 'WLFI', 'PLUME', 'SHIB', 'STX', 'PENDLE', 'BONK', 'INIT', 'HUMA',
    'BLUR', 'REZ', 'RVN', 'HAEDAL', 'FF', 'CELO', 'TUT', 'BABY', 'JASMY', 'SHELL', 'BTC', 'ETH', 'SOL', 'BNB', 'LINK', 'AVAX'])).split(',')

# Historical hit-rates of the model's out-of-sample trades (walk-forward 2023-2026, 64 coins)
HIT_TP1, HIT_TP2, HIT_TP3 = 53, 31, 18
