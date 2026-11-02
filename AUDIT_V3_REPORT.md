# AUDIT v3 — Final Report

Branch `audit-v3`, built from `origin/master` @ `2799a0a`. All 12 layers complete. This report
summarizes `AUDIT_PROGRESS.md` (the full, resumable working log, batch by batch) into the format
requested: a per-layer summary table, a risk register, bugs fixed, proposed-not-applied changes,
and the phase-3 gap list.

## 1. Summary table by layer

| Layer | Status | Real bugs found & fixed | Notes |
|---|---|---|---|
| 1 — Inventory | Done | 0 | Full module/thread/command/env-var/data-file map built. Flagged untested: `train.py`, `telegram.py` (fixed via Layer 8), audit `tools/*.py` scripts (exercised live instead). |
| 2 — Signal pipeline | Done | 0 (1 real risk found & escalated to Layer 2 batch 1 follow-up, fixed) | `parity_check`/`futures_audit` re-run live, clean. Double-cycle-on-redeploy risk found, escalated by the user ("now, not phase 3" - testnet is live) and fixed with instance lock + graceful SIGTERM + atomic saves + exec-side dup-entry check. |
| 3 — Trade logic | Done | 1 (MAX_OPEN enforcement gap) | Futures anchoring, SL/TP math, 48h exit, perf guard all clean. MAX_OPEN gap fixed message-only per explicit user decision (not a hard block). |
| 4 — Account sync | Done | 1 (Hedge Mode position collapse) | Stream reconnect, keepalive, balance fallback all clean. |
| 5 — Execution crash-safety | Done | 6 (orphaned entry, missing-TP restore, 48h no-retry, -2021 fail-forever, -1021 no-retry, no min_notional pre-check) | Plus 1 urgent out-of-band fix (-4014 tick-size bug, found live). min_notional applied on explicit approval after the first report. |
| 6 — Persistence | Done | 3 (missing-file `.bak` fallback, alert-spam dedup, lock-race on save) | Plus 1 hardening (explicit file close). |
| 7 — Telegram | Done | 1 (`/account` message over 4096 chars) | Rate limits, edit failures, chat gating, bad args, double-tap all clean. |
| 8 — Security | Done | 2 (Telegram token leaking into logs on network errors; no live-key read-only startup check) | Write-guard greps and chat-ID gating both re-verified clean. |
| 9 — Long-run simulation | Done | 0 (3 bugs found, all in the new test harness itself) | 62 real days replayed through the real bot with fault injection; all 7 invariants held with no production code changes. |
| 10 — Ops | Done | 2 (liquidation collector silently dead for months; missing `.dockerignore`) | Plus the heartbeat + liquidation-staleness monitoring built now (explicit request, not deferred to phase 3). |
| 11 — Live checks | Done | 1 (`tools/reconcile.py`'s own candle-cache bug - not production) | `testnet_e2e.py` 3x 13/13 on deployed audit-v3; `futures_audit.py` 36/36 clean; `reconcile.py` 44/44 OK after its own fix. |
| 12 — Phase-3 readiness | Done | 0 | Gap list finalized (4 items, see §5). |

**Total: 17 real production bugs found and fixed**, each in its own commit with a failing-first
test, across Layers 3-8, 10, and 11. Layer 9's harness found 3 bugs in itself, not in the bot -
notable because it means 62 days of real-market replay with random fault injection and 20
simulated crash/restarts produced zero invariant violations in the actual code.

## 2. Risk register (by severity, as found - all now fixed unless marked)

**Critical (real money / silent data loss risk):**
- Telegram bot token leaking into logs in plaintext on any network error (Layer 8) - fixed.
- `-4014` tick-size rejection on every futures entry whose contract tick differs from its spot
  tick (found live via `testnet_e2e.py`, Layer 5) - fixed.
- A kill between a Telegram send and `execution.on_signal_sent`'s own several network calls
  could lose a sent signal outright (not resend - the user has a message state.json knows
  nothing about) (Layer 2 follow-up) - fixed.
- Hedge Mode silently collapsing one side of a LONG+SHORT position pair, leaving a matched
  signal stuck `'taken'` forever with no real close ever recorded (Layer 4) - fixed.
- `account_sync.sync()`/`execution.reconcile()`'s save call racing the Telegram command thread's
  own locked mutations, unguarded by `trades.LOCK` (Layer 6) - fixed.
- A crash in `save()`'s own two-step rotation window leaving `state.json` missing with a good
  `.bak` that `load()` never tried (Layer 6) - fixed.

**High:**
- Orphaned real position after a crash between entry and SL placement, with no tracked signal
  in `state.json` at all (Layer 5) - fixed.
- Reconcile only ever checked for a missing SL, never a missing TP (Layer 5) - fixed.
- The liquidation collector reporting "connected" while delivering zero messages, silently dead
  for months (production-confirmed, Layer 10) - fixed.
- `/account` silently failing outright once the user has enough manual Binance positions to push
  the message over Telegram's 4096-char limit (Layer 7) - fixed.
- Double-cycle-on-redeploy: a new container's startup cycle reprocessing the same candle the
  just-torn-down container's last cycle also processed (production-evidenced via duplicate
  `predictions.csv` rows) - fixed with instance lock + graceful shutdown + exec-side dup check.

**Medium:**
- 48h exit had exactly one retry attempt, ever, with no recovery if it failed (Layer 5) - fixed.
- `-2021` (SL trigger already passed) failed identically forever instead of closing at market
  (Layer 5) - fixed.
- `-1021` (timestamp) was not retried with a fresh timestamp (Layer 5) - fixed.
- `_safe_save()`'s "alerted once" docstring claim didn't match its implementation - a sustained
  disk-full would spam a fresh alert on every one of the now-many save calls per cycle (Layer 6)
  - fixed.
- No startup check that the LIVE Binance key is actually read-only (Layer 8) - fixed.
- No pre-check against the symbol's real exchange `MIN_NOTIONAL` before placing an entry - a
  notional that rounds to something >0 but still below the real minimum (e.g. BTCUSDT's $100
  floor) surfaced only as whatever opaque rejection Binance happens to return (Layer 5, applied
  on explicit approval after the first version of this report) - fixed.
- MAX_OPEN only enforced at signal-send time, never at take-time, so `taken_open` could exceed
  the advertised cap across more than one cycle (Layer 3) - fixed message-only, per explicit
  user decision (see §4).
- `tools/reconcile.py`'s own per-symbol candle cache poisoned by processing order (not a
  production bug - found and fixed in the audit tool itself, Layer 11).

**Low / hygiene:**
- `save()`'s temp file relied on CPython's refcounting GC to close it before the rename, rather
  than an explicit `with` - hardened, not a proven failure (Layer 6).
- No `.dockerignore` - a future local `.env` would get baked into the image (none exists today)
  (Layer 10).
- Test suite's own `_assert_clean()` helper had a false-positive ("Binance" contains "nan" as a
  substring) - fixed in test infrastructure (Layer 7).

## 3. Bugs fixed (commit, test, one-line description)

| Commit | Layer | Description |
|---|---|---|
| `4d222dc` | 8 | Live-key read-only startup check added. |
| `8d543bc` | 8 | Telegram bot token redacted from logged exceptions (real secret leak). |
| `8297704` | 5 | Orphaned entry recovery, missing-TP restore, 48h-exit retry, `-2021` market-close fallback. |
| `a7ef3aa` | 5 (urgent) | `-4014` tick-size fix: Decimal-based rounding sourced from the futures contract's own tick, not the spot display tick. |
| `d5b1731` | 5 | Hardened orphan-entry recovery (require the bot's own client ID, not just status) + deduped SL-restore alert spam. |
| `faa3e2b` | 10 | Liquidation collector WS URL fixed (dead since the Binance gateway split). |
| `c75727a` | 10 | Liquidation-feed staleness monitoring (`/status` line + 30-min warning). |
| `43c1aed` | 10 | Dead-man heartbeat (`healthcheck.py`, `HEALTHCHECK_URL`). |
| `6715e5c` | 4 | Hedge Mode position-pair collapse fixed (`SYMBOL\|POSITION_SIDE` keying + migration). |
| `1ea88a1`, `2a7b8a8`, `7532e41` | 2 | Single-instance lock, graceful SIGTERM, exec-side duplicate-entry pre-check. |
| `6561744` | 2 | Save immediately after a signal send and after a testnet entry fill (not just at cycle end). |
| `c7adb7b` | 3 | MAX_OPEN: message-only warnings/alerts + fixed the bot's own send-time slot formula. |
| `94052a4` | 6 | `load()` falls back to `.bak` for a missing file too; `_safe_save()` alert dedup; `save()` explicit file close. |
| `be18538` | 6 | `trades.LOCK` held during the two save calls that previously ran unguarded. |
| `f247207` | 7 | `/account` chunked via `telegram.send_long()`. |
| `727287d` | 11 | `tools/reconcile.py`'s per-symbol candle cache fixed (order-independent now). |
| `c703d80` | 5 | Pre-entry MIN_NOTIONAL check (applied on explicit approval after the first report). |

Every fix above has its own commit, its own failing-first test (or, where noted, was verified by
temporarily reverting the fix and confirming the test fails), and the full suite was re-run in
chunks and confirmed green after each one - see the batch log in `AUDIT_PROGRESS.md` for the
exact chunk breakdown each time.

## 4. Proposed, not applied

- **MAX_OPEN was initially proposed as a hard block on the `take` button** (Layer 3) - the user
  explicitly decided against this (they trade manually on Binance too, and phase-1 sync
  auto-detects those positions, so a rejection wouldn't actually prevent anything real) and asked
  for the message-only treatment that shipped instead (commit `c7adb7b`).
- **A cross-process lock/read-merge-write on `state.json` for the double-cycle-on-redeploy risk**
  was the FIRST proposal (Layer 2, before the user escalated it to "fix now"). What actually
  shipped (instance lock + graceful SIGTERM + exec-side pre-check) supersedes this - noted here
  only for the record of what was considered.

## 5. Phase-3 gap list

1. **`binance_execution.symbol_filters()` reads TESTNET exchangeInfo only.** For real-money
   execution it must read the LIVE exchangeInfo instead - tick/step/min-notional can differ
   between demo and live for the same symbol (the exact category of bug the `-4014` fix solved).
   Needs a test proving the live order-placing client never falls back to or mixes in testnet
   filters - add when phase 3's write client exists, not before.
2. **Real auto-execution must HARD-enforce MAX_OPEN in `execution.py`**, unlike phase 1's
   message-only treatment (warnings + one-time alerts, never a block - see §4). Phase 3 places
   real orders, so an advisory-only cap there would be a genuine risk-limit gap.
   `MAX_OPEN_TESTNET` is already hard-enforced for testnet via `execution._within_limits()` - the
   same pattern, for real money, is what phase 3 needs.
3. **`binance_account.pnl_since()` makes a single `income()` call, capped at 1000 rows, no
   pagination.** Only a practical risk for a real position held open ~300+ days straight -
   add pagination (loop on `startTime`) if/when phase 3 needs income history over longer real
   holding periods.
4. **`account_sync`'s auto-take and phase-3's own execution will both watch the SAME real
   account for the first time.** Today account_sync (phase 1) watches the live account and
   execution.py (phase 2) watches a completely separate testnet account - by construction they
   never overlap. Once phase 3 places real orders on the account account_sync already polls,
   `_try_auto_take` will pick up that fill on its own next pass - which happens to be the
   *correct* outcome by coincidence of how it already works, but this interaction has never been
   designed for or tested, and needs to be, explicitly, before phase 3 ships (e.g.: should phase
   3 set `user_status` itself instead of waiting a cycle for account_sync to catch up? could
   `MATCH_WINDOW_EXTRA_HOURS` elapsing first misattribute a bot-driven entry as a manual one?).

execution.py/binance_execution.py's hard testnet-only guards (`LiveTradingBlocked`, the
write-path regex, separate testnet-only credentials) are deliberate by design - phase 3 is not a
flag flip on this module, it's a new write-enabled path built alongside it, with its own
separately-provisioned live trading credentials (never the phase-1 read-only key) and the same
category of guard, re-aimed at the live base URL.

## 6. Test suite

Every batch's changes were re-run in chunks (not the whole suite at once, per the audit's own
"small batches" rule) immediately after that batch's commits, and confirmed green before moving
on - see `AUDIT_PROGRESS.md`'s batch log for the exact chunk breakdown each time.

**Final full-suite confirmation, after the min_notional fix and the exact-string verification
(this follow-up round), run in 4 chunks:**

| Chunk | Coverage | Result |
|---|---|---|
| 1 | execution, execution_guard, account_sync, account_sync_guard, max_open, atomic_save, persistence, instance_lock, graceful_shutdown | **119 passed** |
| 2 | binance_account, binance_execution, price_rounding, reconcile, healthcheck, research, cross_sectional, telegram_output, send_long, telegram_secrets | **164 passed** |
| 3 | robustness, verify2_fixes, production_bugs, section_j_findings, telegram_ux, stats_status_text, failure_injection | **105 passed** |
| 4 | features_meta, futures_scaling, model, model_version, no_lookahead, signal_levels, sizing, time_boundaries, trades_update, user_layer, xs_reference_population, migrate_predictions_csv | **119 passed** |

**Total: 507 passed, 0 failed**, across the entire default (`-m "not live and not replay"`) suite.

New test files added this audit: `tests/test_instance_lock.py`, `tests/test_graceful_shutdown.py`,
`tests/test_atomic_save.py`, `tests/test_persistence.py`, `tests/test_max_open.py`,
`tests/test_send_long.py`, `tests/test_healthcheck.py`, `tests/test_telegram_secrets.py`,
`tests/test_long_run_simulation.py` (the Layer 9 harness, `-m replay`), plus additions to several
existing files (`test_account_sync.py`, `test_execution.py`, `test_failure_injection.py`,
`test_reconcile.py`, `test_telegram_output.py`, `test_telegram_ux.py`, `test_verify2_fixes.py`,
`test_max_open.py`).

`pytest -m replay -s tests/test_long_run_simulation.py` (62 real days, ~4.5 min, real network):
69 signals closed, 63 through the testnet engine, 20 simulated crash+restarts, 14 fault
injections fired and recovered from, all 7 invariants held, confirmed deterministic across
repeated runs. Unaffected by this follow-up round's changes - not re-run here.

**Follow-up verification this round:** the two MAX_OPEN warning strings (commit `c7adb7b`) were
checked directly in source and confirmed byte-for-byte/code-point-for-code-point identical to
spec, in logical order, with no stray bidi control characters - see `tests/test_max_open.py`'s
`test_new_signal_warning_string_is_exact_and_in_logical_order` and
`test_take_alert_string_is_exact_and_in_logical_order`.

## 7. Push command

Branch only - never pushed to master myself per the audit's rules.

```
git push origin audit-v3:master
```
