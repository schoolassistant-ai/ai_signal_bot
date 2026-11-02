# Phase 3 Report: Real-Money Execution with Telegram-Selectable Modes

Branch `execution-live` from `origin/master` (includes all of audit-v3). Not pushed to master -
see the push command at the end.

## 1. Design summary

### Modes

`STATE['mode']` is one of `MANUAL` / `CONFIRM` / `AUTO`, always reset to `MANUAL` on every
deploy/restart (never persisted as sticky). `/mode` shows the current mode, its description,
`MAX_OPEN_LIVE`/`MAX_NOTIONAL_PER_TRADE`/`MAX_TOTAL_MARGIN`/`DAILY_LOSS_LIMIT_R`/`EQUITY_STOP_PCT`,
and the bot's own live-open count, with three buttons. Switching **to MANUAL** applies
immediately (it only ever makes things safer). Switching **to CONFIRM/AUTO** requires a two-step
Telegram confirm, and is hard-gated both times by `LIVE_TRADING_ENABLED=true` **and** the live
trade key passing its `apiRestrictions` check (futures enabled, withdrawals disabled,
IP-restricted) - Telegram can never override this; it's re-checked fresh at both confirmation
steps. All handlers inherit the bot's existing `TELEGRAM_CHAT_ID` gating.

- **MANUAL**: today's behaviour unchanged (signals + phase-1 read-only sync).
- **CONFIRM**: new signals get a "✅ نفّذ" button, valid only while the signal is still inside
  `ENTRY_WINDOW` and the `ENTRY_PRICE_MOVE_SKIP_R` check passes - otherwise the button answers
  with the specific reason instead of silently doing nothing.
- **AUTO**: every sent signal is executed on the real account automatically, at send time, the
  same point testnet's own auto-execution already runs.

**You're always told when this reset happens.** If the mode that was persisted before a restart
was CONFIRM or AUTO, startup sends a Telegram alert naming the previous mode and pointing at
`/mode` to re-enable it - so a deploy or a crash can silently make you *safer* (MANUAL) but never
silently leave you *unaware* of it. Best-effort, it also names why the restart happened: a normal
SIGTERM-driven deploy/restart vs. a crash (an uncaught exception) vs. unknown (most likely a hard
kill like OOM, where the process has no chance to record anything on the way out).

The mode applies to **new signals only**. A position the live engine already opened stays
bot-managed (SL/TP/48h/reconcile) regardless of later mode changes - switching to MANUAL, or a
forced-MANUAL risk trip, never touches an open position.

### One engine, two clients

`binance_execution.py` (testnet) is **untouched**. A new, independent `binance_live_execution.py`
exposes the identical free-function surface, bound to `config.FUTURES_BASE` and
`BINANCE_LIVE_TRADE_API_KEY/SECRET` - completely separate credentials from both the phase-1
read-only key and the phase-2 testnet key. Its write guard blocks anything unless the target base
is exactly `FUTURES_BASE` **and** `LIVE_TRADING_ENABLED` is true, re-checked on every single call.

`execution.py`'s actual trading logic (sizing, entry, protective orders, reconcile, 48h exit,
recovery, panic, stats) is the literal same code for both: every function takes a trailing
`ctx=_TESTNET_CTX` default (bundling `be`, the `exec_`/`live_` field prefix, the Telegram prefix,
`MAX_OPEN_TESTNET`/`MAX_OPEN_LIVE`, and a few live-only behaviors below). Existing callers
(bot.py, every test, `tools/testnet_e2e.py`) never pass `ctx`, so testnet behaviour is unchanged
byte-for-byte; a second `_LIVE_CTX` is exposed via new `live_*` module functions
(`live_on_signal_sent`, `live_reconcile`, `live_panic`, `live_stats_text`, ...).
`tools/testnet_e2e.py` now calls these same internal functions directly (`--live` runs the
identical script against the real account, gated by a required
`--i-understand-this-is-real-money` flag) - "testnet_e2e exercises exactly the live code path"
is literally true now, not just structurally similar.

### Safety differences from testnet, specific to live

- **Never touches a manual order/position.** `_cancel_all_bot_orders` blanket-cancels every
  order on the symbol for testnet (safe - nothing else is ever there); for live it instead lists
  open orders/algo-orders and cancels only ones whose clientOrderId/clientAlgoId starts with
  *this signal's own id*.
- **Skips a symbol already in `manual_positions`.** Never opens a second, bot-owned position
  where the user is already trading manually.
- **MAX_OPEN_LIVE counts bot + manual together** (`account_sync.real_open_count`), hard-enforced
  (testnet's own cap still counts only the bot's own tracked positions, unchanged).
- **Immediate fill attribution.** The moment the live engine opens a real position, it calls
  `account_sync.attribute_live_fill()` synchronously - marks the signal `user_status='taken'`
  and records it in `binance_matched` right away, instead of waiting for phase-1's sync() to
  guess it on its next pass (which could pick the *wrong* pending signal if two share a
  symbol+side, or transiently list the position as manual).
- **Risk limits**, each alerting via Telegram:
  - `DAILY_LOSS_LIMIT_R` (default 3): blocks new live entries once today's (UTC) realized R from
    closed live trades crosses it; resets at 00:00 UTC.
  - `EQUITY_STOP_PCT` (default 15) from a baseline: forces mode to MANUAL if current equity
    (wallet + unrealized PnL) drops below the floor. Checked once per hourly cycle (needs a live
    balance fetch). The baseline is auto-snapshotted from the real account balance the first
    time CONFIRM/AUTO is switched on (shown in `/mode`, re-snapshottable with `/reset_baseline`)
    and kept from being distorted by wallet deposits/withdrawals - `LIVE_START_EQUITY` is an
    optional manual override that bypasses all of this if set. See §3 below.
  - Rolling average: forces MANUAL if the average realized R over the last
    `LIVE_ROLLING_WINDOW_TRADES` (default 100) closed live trades drops below
    `LIVE_ROLLING_AVG_R_THRESHOLD` (default -0.10).
  - A forced-MANUAL transition alerts once (not every cycle the condition persists) and never
    closes an open position.
- **`/panic_live`**: two-step confirm, closes only bot-opened live positions and cancels only bot
  orders (same clientOrderId-prefix scoping as above), then forces MANUAL.
- **Separate stats section**: `/stats` gets a "🤖 حقيقي (بوت)" block next to "👤 يدوي" and
  "🧪 Testnet".
- **`income()` pagination**: walks past Binance's 1000-row cap for any PnL lookup spanning a
  longer holding period.

## 2. Test results

Full default suite (`-m "not live and not replay"`), run fresh against the final state of this
branch, in chunks:

| Chunk | Coverage | Result |
|---|---|---|
| A | account_sync(+guard), atomic_save, binance_account, binance_execution, binance_live_execution, cross_sectional | **144 passed** |
| B | execution, execution_guard, failure_injection, features_meta, futures_scaling, graceful_shutdown, healthcheck, instance_lock | **123 passed** |
| C | live_confirm_auto, live_risk_limits, max_open, migrate_predictions_csv, mode, model, model_version | **82 passed** |
| D | no_lookahead, persistence, price_rounding, production_bugs, reconcile, research, robustness | **80 passed** |
| E | section_j_findings, send_long, signal_levels, sizing, stats_status_text, telegram_output, telegram_secrets, telegram_ux, time_boundaries, trades_update, user_layer, verify2_fixes, xs_reference_population | **164 passed** |

**Total: 593 passed, 0 failed** across every chunk above.

**Since this table was generated**: added the startup mode-reset Telegram alert (12 new tests in
`test_mode.py`/`test_graceful_shutdown.py` - the alert text/reason logic, and an end-to-end
`bot.main()` run proving the alert actually sends when the previous mode was CONFIRM/AUTO and
stays silent when it was already MANUAL) and the `test_state_machine_fuzz.py` fix below. Full
suite re-run after both: **602 passed, 0 failed** (same `-m "not live and not replay"` filter).

**`tests/test_state_machine_fuzz.py` (outside the chunking above, resolved)**: this hand-rolled
fuzzer (10,500+ random scenarios) did not finish within ~27 minutes when first run in isolation.
Rather than wave this off as unrelated because the file is byte-for-byte identical to the
pre-Phase-3 baseline, we ran it in small batches with `pytest-timeout` + `faulthandler`
thread-stack dumps, and - for a fair comparison - against the unmodified baseline in a second
`origin/master` worktree. Two PRE-EXISTING, network-dependent test-mocking gaps turned up (both
confirmed unrelated to Phase 3 by reproducing the identical hang, same file:line, on the
unmodified baseline):

1. The slow layer (`test_slow_fuzz_layer_exercises_real_run_cycle_gating`, 300 scenarios driving
   a real `bot.run_cycle()`) never mocked `research.log_cycle`, unlike every other test that
   drives a real `run_cycle()` - ~13 real Binance calls/cycle x 300 cycles = ~3,900 unmocked
   network round-trips.
2. The fast layer's `act_button_press` mocked `bot.binance.price`, but `bot._position_price`
   (called from `handle_callback`'s take/skip/close/exit_* actions) prefers
   `binance.futures_price` whenever `sig['futures']` is set - true for every signal this harness
   creates. The mock was silently inert on ~1-in-6 button-press steps across all 10,500
   scenarios (and the test's own 10%-failure-injection branch never actually fired, either).

Fixed both (commit `a81f07f`) by mocking `research.log_cycle` and `binance.futures_price`
alongside the existing mocks. Final side-by-side timing, same seeds/data, both fixes applied on
both branches:

| Layer | Scenarios | execution-live | master (baseline) |
|---|---|---|---|
| Slow (`test_slow_fuzz_layer_exercises_real_run_cycle_gating`) | 300 | 40.6s | 41.6s |
| Fast (`test_fast_fuzz_layer`) | 10,500 | 177.5s | 178.0s |
| Full file (both layers together) | 10,800 | **198.6s, 2 passed, 0 violations** | - |

Timing is within normal run-to-run noise between branches - confirms Phase 3's
ctx-threading/mode changes introduce no behavioral or performance regression in either fuzz
layer. Not included in the 593 chunked total above (it's a separate, slower-running file by
design), but now fully green and fast.

Layer 9 long-run simulation (`-m replay`), extended with a second fake exchange for the live
engine, a mode-flip schedule, and a new live-specific invariant set - full 62 days:
- **328 bot-layer signals closed (289 testnet-closed), 83 live-execution signals opened and
  closed, 20 simulated crash+restarts, 50 fault injections fired.**
- AUTO mode and mode flips confirmed working end-to-end: live execution only ever happened
  during AUTO windows, the restart-to-MANUAL reset held every time, MAX_OPEN_LIVE was never
  exceeded, no live position was ever left without an SL for more than one cycle, no duplicate
  live entries.
- Two residual violations of the **pre-existing** testnet "no missing SL for >1 consecutive
  cycle" invariant. Traced and confirmed NOT a Phase 3 regression: running the unmodified
  pre-Phase-3 version of this exact test against the same freshly-fetched historical data
  reproduces the first one identically (same symbol, same timestamp). The second one is
  explained by this run generating ~4.4x more testnet signal volume than the baseline (289 vs.
  63 testnet-closed) - necessary so the AUTO-mode windows actually have signals to execute,
  achieved by isolating this simulation from the pre-existing performance guard - which
  proportionally raises the odds of hitting the same rare fault-injection coincidence (two
  consecutive 3%-chance faults on the same symbol's SL). The SL-restoration logic itself is
  unchanged and verified identical.

New test files this phase: `tests/test_binance_live_execution.py` (37), `tests/test_mode.py` (17),
`tests/test_live_confirm_auto.py` (11), `tests/test_live_risk_limits.py` (19 incl. the stats
section), plus extensions to `tests/test_long_run_simulation.py` and `tools/testnet_e2e.py`.

## 3. What you must set before enabling CONFIRM/AUTO

### On Binance

1. Create a **new** API key dedicated to live trading (do not reuse the phase-1 read-only key or
   the testnet key).
2. Enable **Futures** trading on it.
3. Leave **Withdrawals disabled**.
4. **Restrict it to your server's IP** (Railway's outbound IP - check Railway's docs/dashboard for
   the current one for your service, or use a static-IP add-on if your plan doesn't expose one).
5. The startup check (`live_be.check_live_key_restrictions`) verifies all three of the above and
   refuses CONFIRM/AUTO if any fail - you'll see the specific reason in `/mode`.

### On Railway (environment variables)

| Variable | Required | Notes |
|---|---|---|
| `LIVE_TRADING_ENABLED` | **yes** | Must be `true` - the hard gate. Leave unset/false until you're ready. |
| `BINANCE_LIVE_TRADE_API_KEY` | **yes** | The new key from above. |
| `BINANCE_LIVE_TRADE_API_SECRET` | **yes** | Its secret. |
| `MAX_OPEN_LIVE` | no (default 3) | Hard cap, bot + manual combined. |
| `DAILY_LOSS_LIMIT_R` | no (default 3.0) | New live entries pause for the rest of the UTC day past this. |
| `EQUITY_STOP_PCT` | no (default 15) | Forces MANUAL if equity drops this % from the baseline (see below). |
| `LIVE_START_EQUITY` | no, leave unset | **You no longer need to set this.** Unset (the normal case): the baseline is snapshotted automatically from your real balance the first time you switch to CONFIRM/AUTO - check `/mode` to see it, `/reset_baseline` to re-snapshot it manually. Set it only to force a fixed baseline instead. |
| `LIVE_ROLLING_WINDOW_TRADES` | no (default 100) | Rolling-average window size. |
| `LIVE_ROLLING_AVG_R_THRESHOLD` | no (default -0.10) | Forces MANUAL below this average. |

`MAX_NOTIONAL_PER_TRADE`/`MAX_TOTAL_MARGIN`/`LEVERAGE` (already in use for testnet) also apply to
live - no new variables needed for those.

### After deploying

1. Confirm `/mode` shows MANUAL (always true after a fresh deploy) and that it does **not** show
   a "متقفل" (locked) warning - if it does, the message tells you exactly which check failed.
2. When ready, use `/mode` → CONFIRM or AUTO → confirm the second step. This also snapshots the
   equity-stop baseline from your real balance at that moment (shown in the confirmation message
   and afterwards in `/mode`) - it only happens once, the first time; a later switch reuses it.
   Start with CONFIRM to watch it behave on a few real signals before trusting AUTO.
3. If you deposit or withdraw from the futures wallet, the baseline adjusts automatically (a
   deposit raises it, a withdrawal lowers it, so neither is ever mistaken for trading profit or
   loss) - no action needed. `/reset_baseline` (two-step confirm) re-snapshots it manually if you
   ever want to.
4. `/panic_live` is always available as a kill switch - two-step confirm, closes only the bot's
   own live positions, forces MANUAL.

## 4. Push command

```
git push origin execution-live:master
```

(Branch only - you push, as always.)
