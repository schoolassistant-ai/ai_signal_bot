# AUDIT v3 — progress checklist

Branch: `audit-v3` (continues from the predictions.csv fix, `2799a0a`, already fast-forwarded to
master). Rules in force: never push to master, never call live Binance write endpoints (live =
read-only; writes only via testnet), no silent behaviour changes (bugs get their own commit +
failing-first test; anything that changes trading behaviour gets proposed, not applied), no
secrets printed/logged/committed.

Update this file after every batch so the audit can resume after an interruption. Mark items:
`[ ]` not started, `[~]` in progress, `[x]` done, `[-]` not testable / deferred (say why).

## Layer 1 — Inventory
- [ ] Every module (one-line purpose)
- [ ] Every external call (Binance live/testnet REST+WS, Telegram)
- [ ] Every scheduled job / background thread
- [ ] Every Telegram command/callback
- [ ] Every env var (config.py)
- [ ] Every file under /data
- [ ] Flag anything untested or unused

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
- [ ] grep proof: no write can reach the live URLs
- [ ] GET /sapi/v1/account/apiRestrictions on the LIVE key - report permissions, must be read-only
- [ ] secrets absent from logs, /dump, /export_research, exceptions
- [ ] chat-ID gates on every command and callback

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

- **Batch 0** (setup): created this file, confirmed branch state (audit-v3 @ 2799a0a, == origin/master).
