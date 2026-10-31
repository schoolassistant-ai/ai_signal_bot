# AUDIT v3 — progress checklist

Branch: `audit-v3` (continues from the predictions.csv fix, `2799a0a`, already fast-forwarded to
master). Rules in force: never push to master, never call live Binance write endpoints (live =
read-only; writes only via testnet), no silent behaviour changes (bugs get their own commit +
failing-first test; anything that changes trading behaviour gets proposed, not applied), no
secrets printed/logged/committed.

Update this file after every batch so the audit can resume after an interruption. Mark items:
`[ ]` not started, `[~]` in progress, `[x]` done, `[-]` not testable / deferred (say why).

## Layer 1 — Inventory
- [x] Every module: account_sync, binance, binance_account, binance_execution, bot, config,
      execution, features, model, research, telegram, trades, train (13) + tools/{futures_audit,
      migrate_predictions_csv,parity_check,recompute_predictions,reconcile,testnet_e2e}.py (6)
- [x] External calls: Binance LIVE read-only REST (binance.py public market data; binance_account.py
      signed account/positions); Binance TESTNET REST+listenKey (binance_execution.py, writes
      base-gated); Binance LIVE public WS (research.py liquidation stream - flagged, see Layer 10);
      Binance LIVE private WS (account_sync.py) + TESTNET private WS (execution.py); Telegram
      Bot API (telegram.py, polling via getUpdates, no webhook).
- [x] Scheduled jobs/threads: bot.commands() (Telegram poll loop), bot.main()'s hourly run_cycle
      loop (:00:45), bot.maybe_retrain()'s subprocess thread, research._ws_loop (liquidation),
      account_sync._user_stream_loop + its keepalive thread, execution._user_stream_loop + its
      keepalive thread. 7 background threads total, all daemon=True.
- [x] Telegram commands: /status /stats /close /testtp1 /testsignal /pause /resume /model /account
      /orders /panic /help /start /export_research /research /dump. Callbacks: take/skip/close/
      exit_tp1/hold/exit_tp2 (signal), t_take/t_skip/t_close/t_exit_tp1/t_hold (test, no-op),
      panic_confirm:yes/no.
- [x] Env vars: 39 total (full list extracted from config.py incl. the `_f/_i/_b` helpers) - see
      AUDIT_V3_REPORT.md Layer 1 table. Plus `RUN_NOW` read directly in bot.py (not in config.py).
- [x] /data files: state.json (+.bak), research/{predictions,futures_hourly,liquidations_hourly,
      cycles}.csv, research/liq_partial.json, models/ (bundled + retrained).
- [x] Flagged untested/unused: **train.py has no dedicated test file at all** (only exercised
      indirectly via bot.maybe_retrain()'s subprocess-mocking tests); **telegram.py's own
      send/edit_message/send_document/answer_callback/get_updates had no direct tests before this
      batch** (fixed partially - see Layer 8, a real secret-leak bug was found this way);
      tools/futures_audit.py, parity_check.py, recompute_predictions.py, testnet_e2e.py have no
      unit tests (operational/audit scripts, exercised by running them - see Layer 11).

## Layer 2 — Signal pipeline
- [ ] tools/parity_check.py run on fresh data (live-vs-training feature parity)
- [ ] xs reference population behaviour review
- [ ] thresholds / model load + fallback review
- [ ] retrain path: failure keeps old model, memory use, model_version
- [ ] candle-closed check / stale-candle guard
- [ ] missed cycles after downtime - must never send stale signals
- [ ] double cycle on redeploy at minute 0 (re-verify dedup is airtight)

## Layer 3 — Trade logic
- [ ] levels / futures anchoring / 1000x/1M scaling review
- [ ] SL-first ordering in trades.update()
- [ ] TP2/TP3 split math
- [ ] 48h exit
- [ ] R and USD stats recomputed independently from raw records (cross-check)
- [ ] perf guard
- [ ] MAX_OPEN / MAX_PENDING
- [ ] ENTRY_WINDOW expiry
- [ ] buttons (take/skip/close/exit_tp1/hold/exit_tp2)

## Layer 4 — Account sync (phase 1)
- [ ] user-data stream disconnect/reconnect
- [ ] listenKey/session expiry handling
- [ ] stale balance / REST fallback
- [ ] matching auto-taken/auto-close to signals
- [ ] manual positions
- [ ] positions opened outside the bot
- [ ] partial manual closes

## Layer 5 — Execution (testnet), crash/restart at every step
- [ ] after entry, before SL
- [ ] after SL, before TPs
- [ ] during the 48h exit
- [ ] during /panic
- [ ] idempotent client IDs
- [ ] partial fills
- [ ] price already beyond SL at entry (-2021)
- [ ] step size / tick size / min notional
- [ ] leverage bracket + liquidation-before-SL check
- [ ] symbol delisted/halted/settling
- [ ] errors 429/418/-1021/-5000/5xx backoff
- [ ] testnet down for hours
- [ ] stream events out of order / duplicated
- [ ] SL hit and TP fill in the same second

## Layer 6 — Persistence
- [ ] atomic writes
- [ ] corrupted / half-written JSON on /data
- [ ] disk full
- [ ] scheduler thread vs Telegram handler concurrent state writes
- [ ] loading old state formats

## Layer 7 — Telegram
- [ ] rate limits
- [ ] messages over 4096 chars
- [ ] edit/delete failures
- [ ] unknown chat ignored
- [ ] commands with bad/missing args
- [ ] double-tapped button

## Layer 8 — Security
- [x] grep proof: no write can reach the live URLs. Swept the whole project for `.post(/.put(/
      .delete(` - the only hits outside the two guarded Binance clients are in telegram.py
      (Telegram API, expected). binance.py (public market data) only ever calls `S.get` -
      structurally incapable of a write, no guard even needed. binance_account.py's guard
      (unconditional block) and binance_execution.py's guard (testnet-base-only) both re-verified
      still in place and tested (test_account_sync_guard.py, test_execution_guard.py).
- [x] GET /sapi/v1/account/apiRestrictions on the LIVE key - **ran it live on Railway**: key is
      correctly read-only (enableReading=true; enableSpotAndMarginTrading/enableWithdrawals/
      enableInternalTransfer/enableMargin/enableFutures/enableVanillaOptions/
      enablePortfolioMarginTrading/enableFixApiTrade/permitsUniversalTransfer all false). **Fixed**:
      added `binance_account.api_restrictions()` + `account_sync.warn_if_live_key_is_not_read_only()`,
      called once at bot startup, sends a Telegram alert if any of those flags ever turn true.
      Commit 4d222dc, tests in test_binance_account.py/test_account_sync.py.
- [x] secrets absent from logs, /dump, /export_research, exceptions: **found and fixed a real
      leak** - telegram.py embeds the bot token in the request URL
      (api.telegram.org/bot<TOKEN>/<method>), and requests' own ConnectionError/Timeout string
      includes that full URL; every telegram.py function that logged the raw exception on a
      network failure was writing the token to the logs in plaintext (confirmed empirically).
      Fixed via a `_redact()` helper in send/edit_message/send_document/answer_callback.
      Commit 8d543bc, tests in test_telegram_secrets.py (4, all reproduced the leak before the fix).
      Binance clients checked too: NOT vulnerable to this pattern by construction (the API key
      goes in a header, never the URL; the secret is never transmitted at all, only its one-way
      HMAC digest appears in the URL as `signature=...`). /dump and /export_research checked:
      only print signal fields / send research CSVs, no credentials ever touch either path.
- [x] chat-ID gates on every command and callback: single top-level gate per entry point
      (bot.commands() gates every call into handle_message by chat id before dispatch;
      handle_callback re-checks chat id at its own top before any action, including
      panic_confirm and the TEST_ACTIONS block) - a new command/callback can't be added without
      the gate, by construction. No per-branch gate is missing because none exists; this is a
      single-choke-point design, verified by reading every branch of both functions.

## Layer 9 — Long-run simulation
- [ ] 8+ weeks of historical 1H data replayed through the WHOLE bot (fake clock/Binance incl.
      execution/fake Telegram) with random fault injection
- [ ] invariant: open positions <= limits
- [ ] invariant: no exchange position without an SL for >1 cycle
- [ ] invariant: no duplicate entries
- [ ] invariant: every bot-opened position accounted for
- [ ] invariant: stats == recomputed stats
- [ ] invariant: no unhandled exceptions
- [ ] invariant: memory/file sizes don't grow unbounded

## Layer 10 — Ops
- [ ] process death / hang: heartbeat or dead-man alert?
- [ ] liquidation collector (!forceOrder@arr) - confirm dead/alive since the stream split
- [ ] Dockerfile + volume review
- [ ] scheduler timezone review

## Layer 11 — Live checks (read-only on Railway)
- [ ] python tools/testnet_e2e.py
- [ ] tools/reconcile.py
- [ ] tools/futures_audit.py
- [ ] parity_check

## Layer 12 — Phase-3 readiness
- [ ] gap list

## Output
- [ ] AUDIT_V3_REPORT.md: summary table, risk register, bugs fixed, proposed changes, gap list
- [ ] Full test-suite result (chunked)
- [ ] Push command for audit-v3 (branch only, no push to master)

---
## Batch log
(newest first)

- **Batch 1**: Layer 1 (inventory) done. Layer 8 (security) done except nothing else found beyond
  what's listed. 2 real bugs fixed, each its own commit with failing-first tests, full chunked
  suite re-run green after each: `4d222dc` (live-key read-only startup check, new capability
  requested by the audit itself, not a behaviour change), `8d543bc` (Telegram token leaking into
  logs via exception string - genuine pre-existing secret-leak bug, now fixed). Next batch: Layer 2
  (signal pipeline) and Layer 10 (ops - liquidation collector dead-stream check is already
  strongly suspected dead from the earlier production diagnosis; Dockerfile/volume/scheduler-tz
  review).
- **Batch 0** (setup): created this file, confirmed branch state (audit-v3 @ 2799a0a, == origin/master).
