import os


def _f(name, default):
    v = os.getenv(name)
    return float(v) if v not in (None, '') else default


def _f_tolerant(name, default):
    """QA #20: a junk Railway value must not stop the bot from starting: the default is used (a finite float otherwise)."""
    import math
    try:
        v = _f(name, default)
        return v if v is None or math.isfinite(v) else default
    except ValueError:
        return default


def _i_tolerant(name, default):
    try:
        return _i(name, default)
    except ValueError:
        return default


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

# T0.3: in-bot /restore (Telegram) is OFF unless explicitly enabled; tools/restore_backup.py is always available.
RESTORE_VIA_TELEGRAM = _b('RESTORE_VIA_TELEGRAM', False)

# Performance guard: auto-pause new signals if the current model's recent bot-layer trades are
# losing on average. /resume always overrides (clears the pause regardless of why it triggered).
PERF_GUARD_THRESHOLD = _f('PERF_GUARD_THRESHOLD', -0.15)   # avg realized_R over the window
PERF_GUARD_WINDOW = _i('PERF_GUARD_WINDOW', 50)             # number of most-recent closed signals

# Binance endpoints (Binance blocks US IPs: deploy Railway in a Europe or Asia region)
SPOT_BASES = [b for b in os.getenv('BINANCE_SPOT_BASES', 'https://data-api.binance.vision,https://api.binance.com').split(',') if b]
FUTURES_BASE = os.getenv('BINANCE_FUTURES_BASE', 'https://fapi.binance.com')
BINANCE_SPOT_API_BASE = os.getenv('BINANCE_SPOT_API_BASE', 'https://api.binance.com')  # SAPI account endpoints only

# Binance account sync (read-only), phase 1 of 3 - the feature is simply off if either is blank.
BINANCE_API_KEY = os.getenv('BINANCE_API_KEY', '')
BINANCE_API_SECRET = os.getenv('BINANCE_API_SECRET', '')
_account_balance_source = os.getenv('ACCOUNT_BALANCE_SOURCE', '').strip().lower()
ACCOUNT_BALANCE_SOURCE = _account_balance_source or ('binance' if (BINANCE_API_KEY and BINANCE_API_SECRET) else 'env')
MATCH_WINDOW_EXTRA_HOURS = _f('MATCH_WINDOW_EXTRA_HOURS', 1.0)   # grace period past ENTRY_WINDOW_HOURS for auto-take matching
USER_STREAM_KEEPALIVE_MINUTES = _i('USER_STREAM_KEEPALIVE_MINUTES', 30)
BINANCE_FUTURES_WS_BASE = os.getenv('BINANCE_FUTURES_WS_BASE', 'wss://fstream.binance.com')

# Order-execution engine, phase 2 of 3 - TESTNET ONLY. EXECUTION_MODE='off' is the default and
# the only other value is 'testnet' - there is no live-trading mode in this phase. Separate keys
# from the phase-1 read-only sync (which keeps using BINANCE_API_KEY/SECRET against FUTURES_BASE,
# unchanged) - demo trading keys are issued by a separate portal and are not interchangeable with
# live keys. Base URLs verified against the current Binance docs (2026-10-31): the migration to
# the Algo Order API for conditional order types (STOP_MARKET/TAKE_PROFIT_MARKET/STOP/
# TAKE_PROFIT/TRAILING_STOP_MARKET) took effect 2025-12-09 - see binance_execution.py.
EXECUTION_MODE = os.getenv('EXECUTION_MODE', 'off').strip().lower()   # 'off' | 'testnet'
BINANCE_TESTNET_API_KEY = os.getenv('BINANCE_TESTNET_API_KEY', '')
BINANCE_TESTNET_API_SECRET = os.getenv('BINANCE_TESTNET_API_SECRET', '')
BINANCE_TESTNET_BASE = os.getenv('BINANCE_TESTNET_BASE', 'https://demo-fapi.binance.com')
BINANCE_TESTNET_WS_BASE = os.getenv('BINANCE_TESTNET_WS_BASE', 'wss://demo-fstream.binance.com')
MAX_OPEN_TESTNET = _i('MAX_OPEN_TESTNET', 5)                  # testnet positions, counted separately from MAX_OPEN
MAX_NOTIONAL_PER_TRADE = _f('MAX_NOTIONAL_PER_TRADE', 2000.0) # USDT, entry notional cap - applied to BOTH engines (testnet and live; execution._execute_entry)
MAX_TOTAL_MARGIN = _f('MAX_TOTAL_MARGIN', 5000.0)             # USDT, total margin-in-use cap per engine - applied to BOTH engines
ENTRY_PRICE_MOVE_SKIP_R = _f('ENTRY_PRICE_MOVE_SKIP_R', 0.3)  # skip testnet entry if price moved this many R against the signal
EXECUTION_RECONCILE_INTERVAL_SECONDS = _i('EXECUTION_RECONCILE_INTERVAL_SECONDS', 10)  # debounce for stream-triggered reconcile
SL_WATCHDOG_INTERVAL_SECONDS = _i('SL_WATCHDOG_INTERVAL_SECONDS', 10)   # dedicated SL-only reconcile tick, independent of the stream/hourly cycle
SL_PROTECTION_DEADLINE_SECONDS = _i('SL_PROTECTION_DEADLINE_SECONDS', 60)  # force a market close if this long passes with no CONFIRMED SL (since fill, or since it was last seen present)
RECONCILE_CLAIM_MAX_SECONDS = _i('RECONCILE_CLAIM_MAX_SECONDS', 30)  # T0.5: a reconcile pass older than this no longer excludes other passes for the same signal
def _mode(name, allowed, default):
    v = os.getenv(name, default).strip().lower()
    return v if v in allowed else default                          # an unknown value is NEVER guessed: it is the safe default (off)


SAME_DIR_HALF_SIZE = _mode('SAME_DIR_HALF_SIZE', ('off', 'testnet', 'live', 'both'), 'off')   # T2.2 (research rule c2), per engine: off | testnet | live | both - a new engine entry gets HALF the normal risk when >= SAME_DIR_HALF_SIZE_MIN_OPEN positions of the same direction are already open on that engine
ANNOUNCE_WATCHER = _b('ANNOUNCE_WATCHER', True)                  # E1: Binance announcements watcher (public endpoints only); False = no thread, no gate, no /flags data
ANNOUNCE_POLL_S = _i('ANNOUNCE_POLL_S', 900)                     # one catalog poll per 15 minutes
ANNOUNCE_GAP_S = _f('ANNOUNCE_GAP_S', 2.0)                       # minimum spacing between two requests of the watcher
ANNOUNCE_BLIND_H = _i('ANNOUNCE_BLIND_H', 6)                     # no successful poll for this long -> one alert per day
ANNOUNCE_REMIND_H = _i('ANNOUNCE_REMIND_H', 6)                   # a position still open on a flagged symbol is re-announced this often
FLAT_CHECK = _mode('FLAT_CHECK', ('off', 'testnet', 'live', 'both'), 'off')         # T0.7: a light 'is the position flat?' check per engine (default off): a close on the exchange is finalized + announced within ~60 s
FLAT_CHECK_INTERVAL_SECONDS = _i('FLAT_CHECK_INTERVAL_SECONDS', 60)
JOURNAL_P1 = _b('JOURNAL_P1', False)                                     # A5 (record-only): store sig['p1'] at signal time (ATR %, score margin, same-direction count, BTC trend/breadth, futures + spot 24h volume, basis); one bulk futures 24h ticker read per cycle with candidates. Default off
ENTRY_FILL_RECORD = _b('ENTRY_FILL_RECORD', False)                       # A5/F6 (record-only): after the entry's SL/TPs are placed, store the REAL average fill (userTrades of the entry order) and where entry_price came from. Never changes entry_price, sizing, SL or TPs. Default off
LIVE_ENTRY_FAIL_CLOSED = _b('LIVE_ENTRY_FAIL_CLOSED', False)           # A4 (HIGH, live only): when the exchange info for a symbol (TRADING status, MIN_NOTIONAL) cannot be read, SKIP the entry instead of proceeding. Default off = the old fail-open behaviour
SL_ALGO_STATUS_STRICT = _b('SL_ALGO_STATUS_STRICT', False)           # B1 (HIGH, live+testnet): an SL algo order in TRIGGERING/TRIGGERED/FINISHED while the position is still open is NOT a protecting SL - re-place it under a fresh id. Default off = the old behaviour (only CANCELED/EXPIRED/REJECTED count as missing).
LIVE_BALANCE_FAIL_BLOCK = _b('LIVE_BALANCE_FAIL_BLOCK', False)         # B3 (HIGH, live): after BALANCE_FAIL_ALERT_N consecutive failed hourly balance reads, NEW live entries are skipped (fail closed) until the first successful read lifts the block (with a message). Default off
SIZE_AT_PRICE_NOW = _b('SIZE_AT_PRICE_NOW', False)                       # B4 (HIGH, both engines): after a FAVOURABLE move before entry, size the qty on |price_now - SL| (never a larger qty than the normal sizing, the SL price unchanged) so the real risk stays RISK_PCT. Default off
LIVE_DAILY_PROVISIONAL_R = _b('LIVE_DAILY_PROVISIONAL_R', False)       # B9 (HIGH): a closed live trade whose income is still pending counts a PROVISIONAL R (from its real exit fills; -1R at least on an SL close) in the DAILY loss limit only, until the final figure replaces it. Default off
LIVE_RISK_RECONSTRUCT = _b('LIVE_RISK_RECONSTRUCT', False)             # B10 (HIGH-adjacent): the adopt / recovery paths set a MISSING live_risk_usd from the wallet balance (never overwrite an existing value). Default off
TELEGRAM_ASYNC_LIVE = _b('TELEGRAM_ASYNC_LIVE', False)                   # item 8 (HIGH-adjacent): live-engine alerts go through a bounded queue + one sender thread instead of blocking the SL watchdog / reconcile threads; a refused close message still gets the A10 pending re-send. Default off
BALANCE_FAIL_ALERT_N = max(1, _i('BALANCE_FAIL_ALERT_N', 3))            # B3: this many consecutive hourly cycles with a failed live balance fetch (equity stop skipped) -> one loud Telegram alert
WATCHDOG_ENABLED = _b('WATCHDOG_ENABLED', False)                         # A3: 5-minute READ-ONLY verifier (every position has a closing stop; the bot's loops are alive) that pings a second healthchecks.io check. Default off
WATCHDOG_URL = os.getenv('WATCHDOG_URL', '')                             # the second check's ping URL: a SECRET (anyone with it can spoof the heartbeat); Railway variable only, never logged
STALE_CYCLE_ALERT_H = max(0, _f('STALE_CYCLE_ALERT_H', 3.0))            # A79: Telegram alert when no hourly signal cycle has completed for this many hours (0 = off); alert-only
STALE_BACKUP_ALERT_H = max(0, _f('STALE_BACKUP_ALERT_H', 26.0))        # A79: Telegram alert when the latest successful backup is older than this many hours (0 = off; only when BACKUP_CHAT_ID is set); alert-only
WATCHDOG_INTERVAL_S = max(60, _i('WATCHDOG_INTERVAL_S', 300))
WATCHDOG_IGNORE_SYMBOLS = tuple(x.strip().upper() for x in os.getenv('WATCHDOG_IGNORE_SYMBOLS', '').split(',') if x.strip())   # symbols whose positions may legitimately have no stop (default: none)
FINALIZE_DOUBLE_FLAT = _mode('FINALIZE_DOUBLE_FLAT', ('off', 'testnet', 'live', 'both'), 'off')   # A1/F1: before SL/TPs are cancelled for a position read as flat, wait FLAT_CONFIRM_DELAY_S and read it again (symbol + account-wide); any position or failed read = nothing cancelled, retry next pass. Cancels only that signal's own client ids. Default off
FLAT_CONFIRM_DELAY_S = max(2.0, _f('FLAT_CONFIRM_DELAY_S', 2.5))      # >= 2 s between the two flat reads (floor enforced here)
PANIC_EXTENDED = _b('PANIC_EXTENDED', False)                          # A1/F3: /stop_all also handles 'entering' signals and untracked positions that carry a bot client-id prefix (manual positions are never touched). Default off
CLOSE_LIVE_COMMAND = _mode('CLOSE_LIVE_COMMAND', ('off', 'refuse', 'confirm'), 'refuse')   # A1/F2: /close on a signal with a real live position: refuse (default: never claim a close that did not happen) | confirm (button, then the standard close path) | off (old behaviour, NOT recommended)
EQUITY_STOP_ISOLATED = _mode('EQUITY_STOP_ISOLATED', ('off', 'log', 'on'), 'off')   # A8: the equity stop reads wallet + /fapi/v3/balance crossUnPnl, which MISSES isolated positions (the bot trades isolated). off = unchanged | log = one extra position read per hourly cycle, both equity figures logged, the stop still uses the old one | on = the stop uses wallet + the unrealised PnL summed over the real position rows (isolated + cross)
CLOSE_CONFIRM_TTL_S = _i('CLOSE_CONFIRM_TTL_S', 60)                   # the /close confirm button is valid this long
LIVE_USER_STREAM = _b('LIVE_USER_STREAM', False)                    # start the LIVE user-data stream (reconcile on every order/account event instead of hourly only) and send one real message per TP leg that fills; default OFF
LIVE_DUST_SWEEP = _b('LIVE_DUST_SWEEP', False)                      # LIVE: when every planned TP leg has filled and only a sub-step remainder is left, close it reduceOnly MARKET; default OFF
AUTO_TRACKER_MESSAGES = _b('AUTO_TRACKER_MESSAGES', False)           # AUTO mode only: send the signal-tracker messages ('تتبع الإشارة': TP/SL/48h of the SIGNAL, not of the real trade) and the card outcome edits; default OFF
TESTNET_NOTIFY = _mode('TESTNET_NOTIFY', ('off', 'on'), 'off')      # off = no Telegram message from the testnet engine (still in /status, /stats and the daily health block); on = as before
TELEGRAM_DEAD_ALARM_N = max(0, _i('TELEGRAM_DEAD_ALARM_N', 3))        # A72: this many consecutive failed Telegram sends (or getUpdates polls) -> healthcheck ping_fail (email), at most once an hour per kind; 0 = off. Alert only, no trading effect
TELEGRAM_SEND_LOG = _b('TELEGRAM_SEND_LOG', True)                   # append-only DATA_DIR/telegram_sent.jsonl: time, ok, ref (trade id), first line of every message the bot sends (read-only side effect)
UNIVERSE_DISK_CACHE = _b('UNIVERSE_DISK_CACHE', False)               # use the last good universe saved on disk (<= UNIVERSE_CACHE_MAX_AGE_H old) when the FIRST fetch after a restart fails (ban); default OFF. The file itself is always written (read-only side effect)
SPOTFEED_STARTUP_WAIT_S = min(max(_i('SPOTFEED_STARTUP_WAIT_S', 0), 0), 120)          # A49 (SPOT_FEED=on): at startup wait up to N s for the LIVE mini-ticker to cover the universe (the copy restored from disk is stale after a deploy gap > 2 min, so the startup universe went to REST and a refused call left 0 coins on 12-08). 0 = the old 10 s first-snapshot wait; capped at 120 s (a planned restart's shutdown marker must stay younger than SHUTDOWN_MARKER_MAX_AGE_SECONDS)
UNIVERSE_CACHE_MAX_AGE_H = _i('UNIVERSE_CACHE_MAX_AGE_H', 24)
SPOT_FEED = _mode('SPOT_FEED', ('off', 'audit', 'on'), 'off')      # spot kline WebSocket feed (spotfeed.py): off = byte-identical to REST-only; audit = the feed runs and is compared with the REST frames (REST still drives); on = the feed drives the cycle, REST only for what it lacks
SPOT_WS_BASE = os.getenv('BINANCE_SPOT_WS_BASE', 'wss://data-stream.binance.vision')   # market-data-only stream host (no trading); stream.binance.com:9443 also works
SPOTFEED_CACHE_BARS = _i('SPOTFEED_CACHE_BARS', 2600)             # bars kept per coin (>= WINDOW_BARS)
SPOTFEED_WEIGHT_LIMIT = _i('SPOTFEED_WEIGHT_LIMIT', 6000)         # spot request weight per minute per IP
SPOTFEED_WEIGHT_PER_MIN = _i('SPOTFEED_WEIGHT_PER_MIN', 600)      # the feed's own REST budget = 10 % of the limit
SPOTFEED_PAUSE_FRAC = _f('SPOTFEED_PAUSE_FRAC', 0.5)              # self-pause for the rest of the minute when X-MBX-USED-WEIGHT-1M reaches this fraction (shared-IP neighbours count)
SPOTFEED_REST_GAP_S = _f('SPOTFEED_REST_GAP_S', 0.4)              # minimum spacing between two feed REST calls
SPOTFEED_STREAMS_PER_CONN = _i('SPOTFEED_STREAMS_PER_CONN', 200)
SPOTFEED_MIN_COVERAGE = _f('SPOTFEED_MIN_COVERAGE', 0.98)
SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM = _b('SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM', False)   # A25 (audit only): do not run the universe audit (check 3) until the feed is warm after a start (same rule as check 2: first cycle at the coverage line, or WARMUP_MAX_S); default OFF
SPOTFEED_PREWARM = _b('SPOTFEED_PREWARM', False)                 # A27 (candle input, feed only): F1 the feed also follows every coin above SPOTFEED_PREWARM_FRAC x MIN_VOLUME_USD (its own mini-ticker), so a coin is streamed + seeded BEFORE it enters the universe; F2 added coins get an extra connection (no full reconnect), a full rebuild only between :15 and :50. Default OFF
SPOTFEED_PREWARM_FRAC = _f('SPOTFEED_PREWARM_FRAC', 0.7)
SPOTFEED_PREWARM_MAX = _i('SPOTFEED_PREWARM_MAX', 150)            # at most this many extra (pre-warm) coins, highest 24h quote volume first
SPOTFEED_PREWARM_KEEP_S = _i('SPOTFEED_PREWARM_KEEP_S', 6 * 3600)  # a pre-warm coin stays followed this long after it was last above the line (no churn at the line)
SPOTFEED_MAX_DISK_MB = _i('SPOTFEED_MAX_DISK_MB', 300)
SPOTFEED_SEED_WORKERS = _i('SPOTFEED_SEED_WORKERS', 4)            # archive downloads (data.binance.vision CDN, zero API weight)
SPOTFEED_BUILD_GRACE_S = _i('SPOTFEED_BUILD_GRACE_S', 45)         # after the hour closes: wait this long for the WS closed candles before the REST backfill of what is missing
SPOT_WEIGHT_LOG = _b('SPOT_WEIGHT_LOG', True)                   # read-only: per-minute summary of X-MBX-USED-WEIGHT-1M on spot REST responses (DATA_DIR/spot_weight.jsonl, 48 h) - /weight; no behaviour change
WEIGHT_PROBE = _b('WEIGHT_PROBE', False)                         # A26 (measurement only): one weight-1 spot /api/v3/ping at WEIGHT_PROBE_OFFSETS_S past every hour so /weight has a sample per minute (never inside a ban); default OFF
WEIGHT_PROBE_OFFSETS_S = os.getenv('WEIGHT_PROBE_OFFSETS_S', '10,30,60,120,420,480')   # seconds past the hour (:00:10, :00:30, :01, :02, :07, :08)
RECONCILER_ENABLED = _b('RECONCILER_ENABLED', False)            # A32 (read-only report): /reconcile + a daily summary comparing the LIVE account (positions, open algo/SL orders, 24 h income) with the bot's state; GET only with the read-only key, never touches an order; default OFF
RECONCILER_DAILY_HOUR_UTC = _i('RECONCILER_DAILY_HOUR_UTC', 0)    # the daily summary runs once per UTC day, from the first hourly cycle at/after this UTC hour ...
RECONCILER_DAILY_MINUTE = _i('RECONCILER_DAILY_MINUTE', 30)       # ... at this minute of that hour (00:30 UTC by default: out of the :00-:10 request rush)
RECONCILER_RECHECK_S = _f('RECONCILER_RECHECK_S', 10.0)          # a crit finding is re-checked (second snapshot + one more SL read) this long after the first reads
RECONCILER_MAX_SYMBOLS = _i('RECONCILER_MAX_SYMBOLS', 40)         # cap on the per-symbol openAlgoOrders reads of one run (weight 1 each)
RECONCILER_INCOME_MAX_PAGES = _i('RECONCILER_INCOME_MAX_PAGES', 3)  # cap on the /fapi/v1/income pages of one run (weight 30 each)
RECONCILER_QTY_TOL = _f('RECONCILER_QTY_TOL', 0.02)              # relative size difference reported as POS_QTY
RECONCILER_PNL_TOL_USDT = _f('RECONCILER_PNL_TOL_USDT', 0.5)     # PnL difference (USDT, or 5 % of the income if larger) reported as PNL_DIFF
STATUS_EXPORT_ENABLED = _b('STATUS_EXPORT_ENABLED', False)      # A35 (read-only dashboard): every STATUS_EXPORT_INTERVAL_S an allow-listed, HMAC-signed status.json is PUT to a private R2 bucket (DASH_R2_* variables + STATUS_EXPORT_HMAC_SECRET). Default off
STATUS_EXPORT_INTERVAL_S = _i('STATUS_EXPORT_INTERVAL_S', 300)
STATUS_EXPORT_DOLLARS = _b('STATUS_EXPORT_DOLLARS', False)      # A35: also export equity/baseline/floor in $ (default: % only)
STATUS_EXPORT_WIDGET = _b('STATUS_EXPORT_WIDGET', False)    # A70: adds a 'widget' block to status.json for the iPhone widget: balance / equity / baseline in $, today R and per open live position side, unrealised $ and R, hours open, SL on exchange, targets hit; read-only, no new exchange request; default OFF
STATUS_EXPORT_BRAIN = _b('STATUS_EXPORT_BRAIN', False)          # A41: the studies / brain panels read the brain's monthly files from the trainer bucket (BRAIN_BUCKET_* variables; GET only under research/brain/, sha256-checked, hourly) instead of the repo copies; default off
STATUS_EXPORT_BTC = _b('STATUS_EXPORT_BTC', False)                  # A50: the dashboard's BTC panel (returns 1h/2h/6h/24h/7d, position vs the daily EMA50/EMA200) from the BTC candles the cycle already has, plus ONE BTCUSDT 1d request per UTC day from the export thread between :15 and :50 (max 3 tries a day, first base only) for the daily EMAs; default off until the dashboard go-live (Ahmed 2026-12-08)
DRIFT_ENABLED = _b('DRIFT_ENABLED', False)                      # A37 (read-only report): /drift + a daily summary of live/shadow performance decay vs the walk-forward reference (D1 mean-R z, D2 CUSUM, D4 trade rate). Never acts; default off
DRIFT_REF_MEAN_R = _f_tolerant('DRIFT_REF_MEAN_R', None)                  # A53 (report only): the reference mean net R per trade for a book whose registry entry has no walk-forward summary (the champion / live account); unset = 0 as before. Research number: F0x base +0.0995 (RESULTS_LAB4_PIT), a research-book figure, not the champion's own walk-forward
DRIFT_REF_STRESSED_R = _f_tolerant('DRIFT_REF_STRESSED_R', None)          # A53: optional second line in the report only (F0x stressed +0.0827); never used in a verdict
DRIFT_REF_TPM = _f_tolerant('DRIFT_REF_TPM', None)                        # A53: optional trades per month for the trade-rate check with that reference; unset = no rate check (set only from a derived figure)
DRIFT_DAILY_HOUR_UTC = _i('DRIFT_DAILY_HOUR_UTC', 0)
DRIFT_DAILY_MINUTE = _i('DRIFT_DAILY_MINUTE', 40)                # 00:40 UTC: after the reconciler (00:30), out of the :00-:10 rush
PROMOTE_READY_NOTICE = _b('PROMOTE_READY_NOTICE', False)       # A40 (Ahmed 2026-12-08, refit policy a): one QUIET message the first day a shadow challenger meets every model gate of /promote; read-only, never switches anything; default off
TELEGRAM_RISK_CONTROLS = _b('TELEGRAM_RISK_CONTROLS', False)       # A55 (HIGH, Ahmed 2026-12-09): owner-only /set_risk (0.10-1.00 %), /set_leverage (2-10x), /set_max_trades (1-10), two-step confirm (a raise needs a second confirm stating the new max total open risk), /reset_risk; new entries only; persisted in DATA_DIR/risk_override.json; the margin / notional caps, the daily loss limit and the equity stop stay env-only. Default off
NEEDS_AHMED_NOTICE = _b('NEEDS_AHMED_NOTICE', False)               # A52 (Ahmed 2026-12-09): one Telegram message per 'needs Ahmed' item of the research queue (what decision + the recommendation in its note), once per item/note; read-only; default off
WEEKLY_SUMMARY = _b('WEEKLY_SUMMARY', False)                        # A43: one quiet Telegram summary each Sunday 18:xx UTC (week R / P&L, trades, reconciler, drift, healthchecks, brain, what needs Ahmed); read-only; default off
BRAIN_SHADOW = _b('BRAIN_SHADOW', False)                            # A48: frozen brain winners (research/brain/winners/*.json, via a gated train) scored in SHADOW on the champion's own shadow signals; shown in /shadow; never trades; default off
WEEKLY_NORMAL_LINE = _b('WEEKLY_NORMAL_LINE', False)     # A86 (Ahmed 2026-12-31): the weekly summary gets an 'is this normal' line: this month's live R and the wallet % against the equity baseline (days since the baseline next to it), beside the walk-forward 6-month reference (RESULTS_SPOT_DECISIONS). Read-only; needs WEEKLY_SUMMARY; default OFF
GUARDS_ALERT_ONLY = _b('GUARDS_ALERT_ONLY', False)       # A82 (Ahmed 2026-12-30): the two performance guards (a1 PERF_GUARD: last 50 bot-layer signals; a2 live rolling avg R over LIVE_ROLLING_WINDOW_TRADES) only ALERT instead of pausing new signals / forcing MANUAL. The equity stop and the daily loss limit are NOT affected. Default OFF = both guards act exactly as before
PROMOTE_REFIT_EVIDENCE = _b('PROMOTE_REFIT_EVIDENCE', False)       # A76 (Ahmed 2026-12-26): /promote check 7 accepts a refit package's OWN walk-forward evidence (verdict, half-years, drawdown) instead of a champion difference that is 0 by construction; fail-closed on any missing field; default OFF = check 7 exactly as before
MODEL_PROMOTION = _b('MODEL_PROMOTION', False)                  # T1.4a: allow /promote to switch the live ENTRY model to a shadow challenger (two taps, minimums enforced); default OFF. /rollback_model works whenever a switch happened
LIVE_STARTUP_RECOVERY_BUDGET_S = _f('LIVE_STARTUP_RECOVERY_BUDGET_S', 60.0)       # total time the startup recovery may spend before the rest is handed to the 10 s SL watchdog
LIVE_STARTUP_ORPHAN_RECOVERY = _b('LIVE_STARTUP_ORPHAN_RECOVERY', False)   # follow-up (a) of 2026-11-11: at startup recover a live signal a crash left 'entering' (adopt + protect, or settle) before the live SL watchdog starts; default OFF
SAME_DIR_HALF_SIZE_MIN_OPEN = 3                                  # fixed by the research (T2.1), not an env variable
ENTRY_UNCONFIRMED_GRACE_SECONDS = _i('ENTRY_UNCONFIRMED_GRACE_SECONDS', 120)  # T0.13: an entry whose order could not be confirmed stays 'entering'; only this long after, with the order still NOT FOUND, is it closed as an error
ENTRY_INFLIGHT_MAX_SECONDS = _i('ENTRY_INFLIGHT_MAX_SECONDS', 30)  # T0.4c: recovery/reconcile/watchdog skip a signal whose entry is in flight, for at most this long (must stay well under SL_PROTECTION_DEADLINE_SECONDS)
# T0.4e: market-data rate-limit handling + bounded kline fetch
BAN_DEFAULT_429_SECONDS = _i('BAN_DEFAULT_429_SECONDS', 60)      # used only when Binance sends no Retry-After; doubles per consecutive hit
BAN_DEFAULT_418_SECONDS = _i('BAN_DEFAULT_418_SECONDS', 120)
BAN_ALERT_MIN_GAP_SECONDS = _i('BAN_ALERT_MIN_GAP_SECONDS', 1800)  # at most one Telegram ban alert per group per this long
FETCH_START_MIN_SECOND = _i('FETCH_START_MIN_SECOND', 180)       # B: the hourly cycle's first spot market-data request waits until this many seconds past the hour (Binance's shared-IP weight is exhausted at :00)
FETCH_START_JITTER_SECONDS = _i('FETCH_START_JITTER_SECONDS', 120)  # ...plus a random 0..this (so :03:00-:05:00)
FETCH_TIMING = _mode('FETCH_TIMING', ('default', 'early', 'feed'), 'default')   # A38 (Ahmed 2026-12-07, /weight data): default = the :03-:05 window above, unchanged | early = the first spot request at :01:15 (FETCH_EARLY_SECOND); if that fetch is cut short by a 418/429 it is NOT waited out but redone once at :07 (FETCH_FALLBACK_SECOND)
FETCH_EARLY_SECOND = _i('FETCH_EARLY_SECOND', 75)              # A38: :01:15
FETCH_FALLBACK_SECOND = _i('FETCH_FALLBACK_SECOND', 420)       # A38: :07:00
FETCH_FEED_SECOND = min(max(_i_tolerant('FETCH_FEED_SECOND', 60), 45), 170)                # A45 (FETCH_TIMING=feed, SPOT_FEED=on only): at :01:00 the cycle checks, with no request, whether the feed alone covers it; if so it runs at once with NO spot REST call (coins the feed lacks get no frame this hour), else it waits for the normal :03-:05 window (Ahmed 2026-12-08)
RETRY_AFTER_WAIT_MAX_SECONDS = _i('RETRY_AFTER_WAIT_MAX_SECONDS', 300)  # B: a ban whose Retry-After is at most this is waited out ONCE per cycle instead of aborting
FETCH_MAX_SECONDS = _i('FETCH_MAX_SECONDS', 240)                 # total wall-clock budget for one cycle's kline fetch
SL_LISTING_FAILURE_ALERT_SECONDS = _i('SL_LISTING_FAILURE_ALERT_SECONDS', 300)  # alert once (never force-closes) if a gating call (open_algo_orders/position_risk) itself keeps failing this long

# Real-money execution, phase 3 of 3 - Telegram-selectable modes (MANUAL/CONFIRM/AUTO), always
# MANUAL after a deploy/restart. CONFIRM/AUTO are refused unless LIVE_TRADING_ENABLED=true AND the
# live trade key passes the startup apiRestrictions check (futures enabled, withdrawals disabled,
# IP-restricted) - Telegram can never override this env flag. Separate credentials from both the
# phase-1 read-only key (BINANCE_API_KEY/SECRET) and the phase-2 testnet key - a live trading key
# issued for mainnet, never interchangeable with either.
LIVE_TRADING_ENABLED = _b('LIVE_TRADING_ENABLED', False)
BINANCE_LIVE_TRADE_API_KEY = os.getenv('BINANCE_LIVE_TRADE_API_KEY', '')
BINANCE_LIVE_TRADE_API_SECRET = os.getenv('BINANCE_LIVE_TRADE_API_SECRET', '')
MAX_OPEN_LIVE = _i('MAX_OPEN_LIVE', 3)                         # live positions (bot + manual), hard-enforced
DAILY_LOSS_LIMIT_R = _f('DAILY_LOSS_LIMIT_R', 3.0)             # no new live entries past this much realized R lost, until 00:00 UTC
# T0.2: a PLANNED restart (graceful SIGTERM, marker written by bot._shutdown_cleanup) keeps CONFIRM/AUTO when
# every safety gate re-passes at startup; crash/unknown/stale marker => MANUAL as before. Set to false to
# restore the old "always MANUAL after any restart" behaviour without a code change.
RESUME_MODE_AFTER_PLANNED_RESTART = _b('RESUME_MODE_AFTER_PLANNED_RESTART', True)
DAILY_LIMIT_AUTO_RESUME = _b('DAILY_LIMIT_AUTO_RESUME', True)           # A7: when a planned restart left MANUAL ONLY because the daily loss limit was hit, go back to CONFIRM/AUTO at the 00:00 UTC reset (all other safety gates re-run first). Default ON: without a restart AUTO would have resumed by itself
SHUTDOWN_MARKER_MAX_AGE_SECONDS = _i('SHUTDOWN_MARKER_MAX_AGE_SECONDS', 600)  # a planned-restart marker older than this is ignored
MANUAL_CLOSE_SPOT_SCALE = _b('MANUAL_CLOSE_SPOT_SCALE', True)          # A12: a manual close of a 1000x/1,000,000x contract is priced on the FUTURES ticker; R is computed against the SPOT-scale entry/SL, so the price is converted first. Default ON (it corrects a wrong R); false = the old behaviour (rollback)
BROADCAST_ENABLED = _b('BROADCAST_ENABLED', False)                    # A15: the friends' channel (a SEPARATE bot, see broadcast.py): new-signal cards, target hits and SL hits of the SIGNAL tracker only. Default OFF
BROADCAST_BOT_TOKEN = os.getenv('BROADCAST_BOT_TOKEN', '')            # the broadcast bot's own credential (Railway Variable only; never printed, never logged)
BROADCAST_CHAT_ID = os.getenv('BROADCAST_CHAT_ID', '').strip()        # the private channel's id (-100...)
MARGIN_CAP_REAL_LEVERAGE = _b('MARGIN_CAP_REAL_LEVERAGE', False)     # QA Q3 (HIGH tier): the MAX_TOTAL_MARGIN check uses margin = notional / the leverage the order will really use (_safe_leverage: SL-safe and bracket-capped), not notional / LEVERAGE. Default off = the previous (looser when leverage is lowered) check
MODE_SWITCH_SAFETY_GATES = _b('MODE_SWITCH_SAFETY_GATES', False)     # QA Q5 (HIGH tier): a manual switch to CONFIRM/AUTO runs the restart-resume safety gates (equity stop, rolling average, daily loss limit, one-way mode, balance, baseline) and refuses with the reason. Default off = the old behaviour (live-key gate only)
STARTUP_LIVE_RECONCILE = _b('STARTUP_LIVE_RECONCILE', False)         # QA Q8 (HIGH tier): one live reconcile at startup before the SL watchdog starts. Default off = the first reconcile is the watchdog's / the hourly cycle's
SL_ALGO_SWEEP = _b('SL_ALGO_SWEEP', False)                          # QA Q1a (HIGH tier, REST only): every SL_ALGO_SWEEP_SECONDS one open_algo_orders read per open position; no -SL order there -> sl_missing -> the 10 s watchdog restores it. Default off = the previous behaviour
SL_ALGO_STREAM = _b('SL_ALGO_STREAM', False)                        # QA Q1b (HIGH tier): the user stream also subscribes to ALGO_UPDATE (CANCELED/EXPIRED on our -SL id -> sl_missing) and a stream burst inside the debounce window is DELAYED, not dropped. If the subscription fails to connect twice the stream falls back to the old subscription by itself (one alert). Default off
SL_ALGO_SWEEP_SECONDS = max(30, _i_tolerant('SL_ALGO_SWEEP_SECONDS', 60))
BROADCAST_REALTIME = _b('BROADCAST_REALTIME', False)                # A47: the friends' channel announces a signal's own target / SL as soon as the futures kline stream (futfeed, FUTFEED_ENABLED) touches it, instead of at the hourly candle close; the candle-close check stays as the fallback; each event once; no effect on trading or the tracker's stats. The channel follows the FUTURES price in real-time order, so it can differ from the tracker (spot candles, stop-first), as Ahmed decided. Default off (Ahmed 2026-12-08)
EQUITY_STOP_PCT = _f('EQUITY_STOP_PCT', 15.0)                  # force MANUAL if equity drops this % from the baseline
# LIVE_START_EQUITY: a manual override/fallback for the equity-stop baseline. None (unset) is the
# normal case - the baseline is then snapshotted automatically from the real account balance on
# the first switch to CONFIRM/AUTO (see execution.live_equity_baseline) and kept up to date across
# wallet transfers. Set this only to force a fixed baseline regardless of the real account history.
_live_start_equity_env = os.getenv('LIVE_START_EQUITY')
LIVE_START_EQUITY = float(_live_start_equity_env) if _live_start_equity_env not in (None, '') else None
LIVE_ROLLING_WINDOW_TRADES = _i('LIVE_ROLLING_WINDOW_TRADES', 100)   # force MANUAL if avg R over this many closed live trades is too low
LIVE_ROLLING_AVG_R_THRESHOLD = _f('LIVE_ROLLING_AVG_R_THRESHOLD', -0.10)

# Coins the model is retrained on (validated set). Live signals cover every liquid coin.
TRAIN_SYMBOLS = os.getenv('TRAIN_SYMBOLS', ','.join([
    'XRP', 'SUI', 'DOGE', 'WLD', 'ENA', 'PEPE', 'ADA', 'PUMP', 'TRX', 'STRK', 'ONDO', 'FET', 'ZRO', 'HBAR', 'FIL', 'ARB', 'XLM',
    'TIA', 'TRUMP', 'DOT', 'APT', 'GTC', 'ASTER', 'PENGU', 'OP', 'AI', 'XPL', 'ERA', 'BMT', 'RAY', 'POL', 'PYTH', 'SEI', 'NIL',
    'RENDER', 'ETHFI', 'ATOM', 'CRV', 'VIRTUAL', 'ALGO', 'WLFI', 'PLUME', 'SHIB', 'STX', 'PENDLE', 'BONK', 'INIT', 'HUMA',
    'BLUR', 'REZ', 'RVN', 'HAEDAL', 'FF', 'CELO', 'TUT', 'BABY', 'JASMY', 'SHELL', 'BTC', 'ETH', 'SOL', 'BNB', 'LINK', 'AVAX'])).split(',')

# Historical hit-rates of the model's out-of-sample trades (walk-forward 2023-2026, 64 coins)
HIT_TP1, HIT_TP2, HIT_TP3 = 53, 31, 18                 # IN-SAMPLE historical hit rates (QA L5, 2026-12-09): shown on the card labelled 'داخل العينة'; not point-in-time figures

# Exit plan used for new signals (AUTO-mode execution + the default shown/selected at send time).
# Overridable at runtime via /mode (STATE['default_exit_plan']) - this env var is only the
# fallback when that hasn't been set. Must be one of trades.EXIT_PLAN_LEGS' keys.
_DEFAULT_EXIT_PLAN = os.getenv('DEFAULT_EXIT_PLAN', 'CURRENT').strip().upper()
DEFAULT_EXIT_PLAN = _DEFAULT_EXIT_PLAN if _DEFAULT_EXIT_PLAN in ('TP1', 'TP2', 'TP3', 'CURRENT') else 'CURRENT'

# Optional dead-man heartbeat (healthchecks.io-style). Off entirely if unset. The URL is a
# capability URL (bearer-token-like) - treated as a secret, never logged (see healthcheck.py).
HEALTHCHECK_URL = os.getenv('HEALTHCHECK_URL', '')
HEALTHCHECK_TIMEOUT_SECONDS = _i('HEALTHCHECK_TIMEOUT_SECONDS', 10)
HEALTHCHECK_BAN_AS_ALIVE = _b('HEALTHCHECK_BAN_AS_ALIVE', False)     # A28: a cycle skipped ONLY because of a Binance rate-limit ban sends a SUCCESS ping with the ban as its body ('alive but banned': status up, period timer reset, the reason is in the event log) instead of /fail, until HEALTHCHECK_BAN_FAIL_AFTER such cycles in a row; default OFF
HEALTHCHECK_BAN_FAIL_AFTER = min(6, max(1, _i('HEALTHCHECK_BAN_FAIL_AFTER', 3)))   # capped: a long ban always pages within 6 cycles

# T1.2 shadow runner (champion/challenger). OFF by default: nothing below has any effect on the live bot until SHADOW_ENABLED=true.
# The shadow runner never sends a signal, never executes, never counts toward any limit; it runs AFTER all live work of the cycle,
# outside trades.LOCK, in one worker thread the live cycle waits for at most SHADOW_BUDGET_S seconds.
SHADOW_ENABLED = _b('SHADOW_ENABLED', False)
SHADOW_COMMITTEE = _b('SHADOW_COMMITTEE', False)                  # A65: the seed-committee shadow books C1/C2 (one registry entry, 3 members); needs SHADOW_ENABLED; never trades; default OFF
BAN_ALERT_QUIET = _b('BAN_ALERT_QUIET', False)                  # A67: a SPOT 418/429 ban that ends before :57 of its hour is logged and counted in the daily report instead of a Telegram alert (it cannot touch the candle-close cycle); a longer ban alerts as before; the alert text no longer says 'no new signals'; default OFF
LIVE_COMMITTEE_C1 = _b('LIVE_COMMITTEE_C1', False)              # A65: HIGH tier - a champion signal is kept only if the committee's other members agree (a FILTER, never adds a trade; any problem = the champion's normal behaviour + one alert); default OFF, NOT to be switched on before Ahmed's decision
SHADOW_MAX_CHALLENGERS = 3                                      # not an env var: the registry refuses a 4th
SHADOW_FUT_DEADLINE_S = _f('SHADOW_FUT_DEADLINE_S', 3000.0)       # T1.3f: a futures book whose frame is not there this long after the hour closed (:50) records a gap
SHADOW_FUT_POLL_S = _f('SHADOW_FUT_POLL_S', 2.0)                 # T1.3f: how often the deferred-hour thread looks for the frame
SHADOW_BUDGET_S = _f('SHADOW_BUDGET_S', 60.0)                   # hard wall-clock budget per hourly cycle for ALL shadow books together
SHADOW_MAX_RSS_MB = _f('SHADOW_MAX_RSS_MB', 0.0)                # 0 = no RSS cap (G5 measures the real number before one is set)
SHADOW_FAIL_LIMIT = 3                                           # consecutive failed hours before a challenger is suspended
SHADOW_COST_FRAC = _f('SHADOW_COST_FRAC', 0.0008)               # round-trip fees+slippage as a fraction of price; = the training label cost (features.coin_features COST)
SHADOW_RATE_BAND_LO = _f('SHADOW_RATE_BAND_LO', 0.025)          # signal-rate monitor band (training rate is ~5 %)
SHADOW_RATE_BAND_HI = _f('SHADOW_RATE_BAND_HI', 0.17)          # = T1.4 minimum 5's upper bound: the walk-forward fold maximum (16.8 %) rounded; the 7-day MEAN is judged
SHADOW_RATE_DAYS = _i('SHADOW_RATE_DAYS', 3)                    # consecutive UTC days outside the band before one alert + a drift flag

# T1.3 futures feed for the futures challenger (shadow only). OFF by default. Public market data only; it shares NOTHING with live order calls.
FUTFEED_ENABLED = _b('FUTFEED_ENABLED', False)
FUTFEED_WEIGHT_LIMIT = _i('FUTFEED_WEIGHT_LIMIT', 2400)         # fapi request weight per minute per IP (Binance default)
FUTFEED_WEIGHT_PER_MIN = _i('FUTFEED_WEIGHT_PER_MIN', 480)      # REST backfill budget = 20 % of the limit
FUTFEED_PAUSE_FRAC = _f('FUTFEED_PAUSE_FRAC', 0.5)              # self-pause for the rest of the minute when X-MBX-USED-WEIGHT-1M reaches this fraction
FUTFEED_REST_GAP_S = _f('FUTFEED_REST_GAP_S', 0.5)              # minimum spacing between two REST calls (no bursts)
FUTFEED_CACHE_BARS = _i('FUTFEED_CACHE_BARS', 2600)             # bars kept per coin (>= WINDOW_BARS)
FUTFEED_MIN_COVERAGE = _f('FUTFEED_MIN_COVERAGE', 0.98)         # fraction of the expected population with a real bar at t; below it the hour is a gap
FUTFEED_WAIT_S = _f('FUTFEED_WAIT_S', 30.0)                     # how long the shadow worker waits for x_<t> (never the cycle thread)
FUTFEED_CHILD_TIMEOUT_S = _i('FUTFEED_CHILD_TIMEOUT_S', 150)
FUTFEED_CHILD_MEM_MB = _i('FUTFEED_CHILD_MEM_MB', 2500)         # RLIMIT_AS of the feature-build child (Linux); measured in G5
FUTFEED_MAX_DISK_MB = _i('FUTFEED_MAX_DISK_MB', 500)            # cache + every temp file together
FUTFEED_SEED_WORKERS = _i('FUTFEED_SEED_WORKERS', 4)             # T1.3c: parallel archive seeding (data.binance.vision only, zero fapi weight)
FUTFEED_STATUS_SEED_S = _i('FUTFEED_STATUS_SEED_S', 300)        # T1.3c: one INFO status line this often while seeding ...
FUTFEED_STATUS_S = _i('FUTFEED_STATUS_S', 3600)                 # ... and this often afterwards
FUTFEED_WS_STREAMS_PER_CONN = _i('FUTFEED_WS_STREAMS_PER_CONN', 200)
FUTFEED_BACKFILL_SLICE_S = _i('FUTFEED_BACKFILL_SLICE_S', 25)     # T1.3d: one catch-up slice of the REST backfill (the loop then goes back to the WS queue/status)
FUTFEED_CATCHUP_S = _i('FUTFEED_CATCHUP_S', 1500)               # T1.3d: keep catching up this long after the grace period before building a low-coverage hour
FUTFEED_BUILD_GRACE_S = _i('FUTFEED_BUILD_GRACE_S', 90)         # after the hour closes: wait this long for the WS closed candles, then backfill + build
SHADOW_MIN_VOL = _f('SHADOW_MIN_VOL', 10_000_000.0)             # trading universe of the futures challenger (vol24 on closed futures bars)


# ---- read-only: the effective value of the feature flags (shown by /flags and logged once at startup) ----
FEATURE_FLAGS = ('FLAT_CHECK', 'SAME_DIR_HALF_SIZE', 'ANNOUNCE_WATCHER', 'SHADOW_ENABLED', 'FUTFEED_ENABLED', 'LIVE_STARTUP_ORPHAN_RECOVERY', 'MODEL_PROMOTION', 'SPOT_WEIGHT_LOG', 'SPOT_FEED', 'UNIVERSE_DISK_CACHE', 'AUTO_TRACKER_MESSAGES', 'TESTNET_NOTIFY', 'TELEGRAM_SEND_LOG', 'LIVE_USER_STREAM', 'LIVE_DUST_SWEEP', 'FINALIZE_DOUBLE_FLAT', 'PANIC_EXTENDED', 'CLOSE_LIVE_COMMAND',
                 'RESUME_MODE_AFTER_PLANNED_RESTART', 'DAILY_LOSS_LIMIT_R', 'EQUITY_STOP_PCT', 'RESTORE_VIA_TELEGRAM', 'WATCHDOG_ENABLED', 'LIVE_ENTRY_FAIL_CLOSED', 'JOURNAL_P1', 'ENTRY_FILL_RECORD', 'DAILY_LIMIT_AUTO_RESUME', 'EQUITY_STOP_ISOLATED', 'MANUAL_CLOSE_SPOT_SCALE', 'BROADCAST_ENABLED', 'SL_ALGO_STATUS_STRICT', 'LIVE_BALANCE_FAIL_BLOCK', 'SIZE_AT_PRICE_NOW', 'TELEGRAM_ASYNC_LIVE', 'SPOTFEED_UNIVERSE_AUDIT_WAIT_WARM', 'WEIGHT_PROBE', 'HEALTHCHECK_BAN_AS_ALIVE', 'SPOTFEED_PREWARM', 'LIVE_DAILY_PROVISIONAL_R', 'LIVE_RISK_RECONSTRUCT', 'RECONCILER_ENABLED', 'STATUS_EXPORT_ENABLED', 'STATUS_EXPORT_DOLLARS', 'STATUS_EXPORT_BRAIN', 'STATUS_EXPORT_BTC', 'DRIFT_ENABLED', 'FETCH_TIMING', 'PROMOTE_READY_NOTICE', 'NEEDS_AHMED_NOTICE', 'TELEGRAM_RISK_CONTROLS', 'WEEKLY_SUMMARY', 'BRAIN_SHADOW', 'BROADCAST_REALTIME', 'SL_ALGO_SWEEP', 'SL_ALGO_STREAM', 'MARGIN_CAP_REAL_LEVERAGE', 'MODE_SWITCH_SAFETY_GATES', 'STARTUP_LIVE_RECONCILE', 'SHADOW_COMMITTEE', 'LIVE_COMMITTEE_C1', 'BAN_ALERT_QUIET', 'STATUS_EXPORT_WIDGET', 'PROMOTE_REFIT_EVIDENCE', 'GUARDS_ALERT_ONLY', 'WEEKLY_NORMAL_LINE')


def _same_float(raw, v):
    try:
        return float(raw) == v
    except ValueError:
        return False


def effective_flags():
    """[(name, value as the bot parsed it, source)] with source 'default' (env variable unset/empty), 'env', or 'default (env value ignored)' for a mode value the strict parser refused."""
    out = []
    for name in FEATURE_FLAGS:
        v = globals()[name]
        shown = ('true' if v else 'false') if isinstance(v, bool) else str(v)
        raw = os.getenv(name)
        if raw is None or raw.strip() == '':
            src = 'default'
        elif isinstance(v, float) and _same_float(raw, v):
            src = 'env'
        elif not isinstance(v, bool) and raw.strip().lower() != shown:
            src = 'default (env value ignored)'
        else:
            src = 'env'
        out.append((name, shown, src))
    return out


def effective_flags_line():
    return 'feature flags: ' + ', '.join(f'{n}={v} ({s})' for n, v, s in effective_flags())
