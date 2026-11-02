# Phase 3 progress log (execution-live branch)

Resumable batch log for real-money execution with Telegram-selectable modes. Branch
`execution-live` from `origin/master` (already includes all of audit-v3). Never push to
master - user pushes.

## Architecture decision (revised after Batch 1 - see its log entry for why)

**Reuse via dependency injection at the engine layer, NOT a shared low-level HTTP client class -
the existing test suite monkeypatches module globals directly (`be.S`, `be._request`,
`be._exchange_info_cache`, and in execution.py: `execution._blocked`,
`execution._place_protective_orders`, etc., called by bare name from OTHER module-level
functions). A class (`self.x`) would silently stop picking up those monkeypatches, since `self.x`
resolves via the class/instance, never via the module's global namespace the way a bare-name call
from one module-level function to another does. So:**

1. `binance_execution.py` (testnet): **completely untouched.**
2. `binance_live_execution.py`: a new, independent module with the IDENTICAL free-function
   surface, bound to `config.FUTURES_BASE` / `BINANCE_LIVE_TRADE_API_KEY/SECRET`, its own
   write-guard (base == FUTURES_BASE **and** `LIVE_TRADING_ENABLED` true, re-checked at call
   time), plus `api_restrictions()`/`check_live_key_restrictions()` and `income_paginated()`.
3. `execution.py`'s actual business logic (sizing, entry, protective orders, reconcile, 48h
   exit, recovery, panic, stats) is where "reuse the same engine" really applies. Every function
   there gets a trailing `ctx=_TESTNET_CTX` default parameter (a small `_Ctx` object holding
   `be`, `field_prefix`, `telegram_prefix`, `max_open`, `blocked`, `last_stream_reconcile`,
   `ws_base`, `scope_cancels_to_signal`) - existing callers (bot.py, tests, testnet_e2e.py) never
   pass it, so they get testnet behavior byte-for-byte unchanged; EVERY internal call explicitly
   forwards `ctx` (the one place a mistake would be a real safety bug: a dropped `ctx` silently
   falls back to the testnet client/fields for what should be a live call). Functions stay
   plain module-level defs (not methods), so `monkeypatch.setattr(execution, 'X', fake)` keeps
   working exactly as before - bare-name calls from one function to another still resolve
   through the module's global namespace. `_blocked`/`_last_stream_reconcile` module attributes
   become aliases to `_TESTNET_CTX`'s own dicts (same object, so direct test mutation still
   works). A second `_LIVE_CTX` (be=binance_live_execution, field_prefix='live',
   telegram_prefix='🤖 حقيقي', max_open=config.MAX_OPEN_LIVE, scope_cancels_to_signal=True) is
   exposed via new `live_*`-prefixed module functions, running the EXACT SAME function bodies.
4. **Real bug found along the way**: `_cancel_all_bot_orders` blanket-cancels every open
   order/algo-order for the symbol - safe on testnet (nothing else is ever there) but on LIVE,
   where the user may have their own manual orders on the same symbol, that would violate
   "never touch anything without the bot's client-ID prefix." Fixed via
   `ctx.scope_cancels_to_signal`: testnet keeps the existing blanket cancel (tests assert on it
   directly); live instead lists open orders/algo-orders and cancels only the ones whose
   clientOrderId/clientAlgoId starts with this signal's own id.
5. `tools/testnet_e2e.py` is updated to run through the same module-level functions with
   `ctx=_LIVE_CTX` passed explicitly where it wants to exercise the live path - proving it's
   the exact same code.
6. A signal can be tracked on testnet AND live independently (separate `exec_*`/`live_*` field
   namespaces on the same `sig` dict) - testnet keeps running unconditionally
   (`EXECUTION_MODE=testnet`, unrelated to the new mode concept), live only runs when mode is
   CONFIRM (button-gated) or AUTO, each gated by `LIVE_TRADING_ENABLED` + the live key's startup
   permission check.

## Batch plan

- [x] **Batch 1**: DONE. Revised the plan on contact with the test suite: `binance_execution.py`
      is deeply coupled by ~30 direct monkeypatches of its OWN module globals (`be.S`,
      `be._request`, `be._exchange_info_cache` mutated in place) - a shared `_FuturesCore` class
      would have silently broken every one of those tests (patching `be.S.request` would no
      longer affect calls made via a class instance's own session). Left `binance_execution.py`
      **100% untouched** instead. New `binance_live_execution.py` is an independent module with
      the identical free-function surface, bound to `config.FUTURES_BASE` +
      `BINANCE_LIVE_TRADE_API_KEY/SECRET`, with its own guard (write blocked unless base ==
      FUTURES_BASE **and** `LIVE_TRADING_ENABLED` is true, re-checked at call time) plus
      `api_restrictions()`/`check_live_key_restrictions()` (futures enabled, withdrawals
      disabled, IP-restricted - fails closed on any exception) and `income_paginated()` (walks
      past Binance's 1000-row cap, de-dupes boundary rows, hard-capped iteration count).
      New config: `LIVE_TRADING_ENABLED`, `BINANCE_LIVE_TRADE_API_KEY/SECRET`, `MAX_OPEN_LIVE`,
      `DAILY_LOSS_LIMIT_R`, `EQUITY_STOP_PCT`, `LIVE_START_EQUITY`, `LIVE_ROLLING_WINDOW_TRADES`,
      `LIVE_ROLLING_AVG_R_THRESHOLD`. 37 new tests (`tests/test_binance_live_execution.py`), all
      passing; zero regression in the existing testnet/account-sync suites.
- [x] **Batch 2**: DONE. Per the revised architecture: every function in `execution.py` now
      takes a trailing `ctx=_TESTNET_CTX` default (a small `_Ctx` holding `be`, `field_prefix`,
      `telegram_prefix`, `max_open`, `blocked`, `last_stream_reconcile`, `ws_base`,
      `scope_cancels_to_signal`); every internal call forwards `ctx` explicitly. `_LIVE_CTX`
      (be=binance_live_execution, field_prefix='live', telegram_prefix='🤖 حقيقي',
      max_open=config.MAX_OPEN_LIVE, scope_cancels_to_signal=True) is exposed via `live_*`
      module functions (live_on_signal_sent, live_reconcile, live_panic, live_stats_text, ...).
      Fixed `_cancel_all_bot_orders`'s blanket-cancel bug for the live context (see architecture
      note above). One test fixed (`recover_orphaned_entries` fake needed a `ctx` param to match
      the real function's new signature - a legitimate test-double update, not a behavior
      change). All of test_execution.py/test_execution_guard.py/test_price_rounding.py/
      test_atomic_save.py/test_binance_execution.py/test_binance_live_execution.py green; bot.py
      and tools/testnet_e2e.py's existing call sites needed zero changes (all new params are
      trailing with defaults).
- [x] **Batch 3**: DONE. `STATE['mode']` forced to 'MANUAL' right after `trades.load()` (never
      sticky across a restart) and in the `isolate_bot_state` test fixture. `/mode` shows mode +
      description + MAX_OPEN_LIVE/MAX_NOTIONAL_PER_TRADE/MAX_TOTAL_MARGIN/DAILY_LOSS_LIMIT_R/
      EQUITY_STOP_PCT + the live-tracked open count, with 3 buttons. Switching to MANUAL applies
      immediately (never needs confirmation - it only ever makes things safer and never touches
      an open position). Switching to CONFIRM/AUTO: `mode_select` shows a two-step
      `mode_confirm` prompt, gated by `_live_gate_check()` (LIVE_TRADING_ENABLED +
      `live_be.check_live_key_restrictions()`) at BOTH steps (defense in depth against the gate
      flipping in the window between them). `/status` shows the mode line. `/panic_live`:
      two-step confirm, closes only bot-opened live positions (`execution.live_panic`), then
      forces MANUAL. All handlers inherit the existing TELEGRAM_CHAT_ID gating (handle_message's
      dispatch loop / handle_callback's own check - no new gating code needed). 17 new tests
      (`tests/test_mode.py`).
- [x] **Batch 4**: DONE. New signals get `_entry_keyboard_for_mode(sig)`: the existing take/skip
      row, plus a "✅ نفّذ" row (`live_execute:{id}`) only in CONFIRM mode. AUTO mode calls
      `execution.live_on_signal_sent` right at send time, same point testnet's own
      `on_signal_sent` already runs. The `live_execute` callback: refuses if not in CONFIRM mode,
      if already live-executed (`sig['live_status']` guard - no double-trigger), if
      `entry_deadline` has passed (ENTRY_WINDOW), or if the hard gate fails - then calls
      `execution.live_on_signal_sent` and surfaces whatever `live_skip_reason` it recorded
      (single source of truth for the ENTRY_PRICE_MOVE_SKIP_R threshold stays in execution.py,
      not duplicated in bot.py). 11 new tests (`tests/test_live_confirm_auto.py`).
- [x] **Batch 5**: DONE (pulled the account_sync attribution fix forward from Batch 6, since
      MAX_OPEN_LIVE enforcement needs it to count correctly in the first place - see below).
      New `account_sync.attribute_live_fill(st, sig, fsym)`: called by execution.py the INSTANT
      its live engine opens a real position - sets `user_status='taken'` and
      `st['binance_matched'][key] = sig['id']` immediately and deterministically, instead of
      waiting for sync()'s next pass to heuristically guess which pending signal on this
      symbol+side caused it (which could pick the WRONG one if two pending signals share a
      symbol+side, or transiently leave it in `manual_positions`). Wired via a new `ctx.on_fill`
      hook, fired from all three places `_execute_entry`/`recover_orphaned_entries` reach
      `live_status='open'`. `_within_limits` now uses `ctx.open_count_fn` -
      `account_sync.real_open_count(st)` (taken signals + manual_positions) for live, vs. the
      bot's own tracked-open count for testnet (unchanged) - this is what actually
      hard-enforces MAX_OPEN_LIVE against bot+manual combined. New `ctx.skip_if_manual_position`
      (live only): `_execute_entry` now refuses a symbol already in `manual_positions`.
      Risk limits, each gating `_within_limits` (daily loss) or checked once per hourly cycle in
      bot.py (equity/rolling, since they need a live balance() network call and can force the
      mode itself): `live_daily_loss_blocked()` (no network call, cheap per-entry - sums
      `live_realized_R` closed today UTC), and `live_risk_check()` (equity vs.
      `LIVE_START_EQUITY`/`EQUITY_STOP_PCT`, rolling avg R vs. `LIVE_ROLLING_WINDOW_TRADES`/
      `LIVE_ROLLING_AVG_R_THRESHOLD`) - `force_manual` is applied by bot.py's run_cycle, which
      only alerts on the MANUAL *transition* edge (not every cycle the condition persists).
      Forced-MANUAL never touches an open position - it only changes `STATE['mode']`.
      **Real regression caught and fixed along the way**: `_Ctx.max_open`/`ws_base` were
      captured once as plain values at module-import time, but the pre-refactor code always read
      `config.MAX_OPEN_TESTNET`/`BINANCE_TESTNET_WS_BASE` fresh at the point of use - a test (or,
      in principle, a config reload) changing those wouldn't have been honored. Fixed as
      properties reading `config` fresh on every access. 17 new tests
      (`tests/test_live_risk_limits.py`), plus 3 more in `account_sync.attribute_live_fill`'s own
      tests proving the misattribution scenario above no longer happens.
- [x] **Batch 6** (mostly done already): `income()` pagination was built in Batch 1
      (`binance_live_execution.income_paginated`); the account_sync <-> live-execution
      attribution fix is Batch 5 above. Nothing further identified as missing here.
- [x] **Batch 7**: DONE as part of Batch 3 (`/panic_live` command + `panic_live_confirm`
      callback were naturally bundled with the rest of the mode-handler work).
- [x] **Batch 8**: DONE. New `ctx.stats_label` (separate from `telegram_prefix`, which stays
      concise for per-trade messages) - `'🤖 حقيقي (بوت)'` for live, defaulting to
      `telegram_prefix` for testnet (unchanged: still "🧪 Testnet"). `/stats` now also appends
      `execution.live_stats_text`'s section when `execution.live_enabled()` or any live trade has
      ever closed - same pattern already used for the testnet section. 2 new tests.
- [x] **Batch 9**: DONE. `tools/testnet_e2e.py` now calls execution.py's own internal functions
      (`_place_entry_idempotent`, `_ensure_sl`, `_ensure_tp`, `_cancel_all_bot_orders`) with an
      explicit `ctx`, plus a `--live` flag (gated by a required
      `--i-understand-this-is-real-money` confirmation) that runs the identical script against
      the real account - verified it compiles and every refusal path exits before any network
      call; never ran `--live` myself.

      Layer 9 extended with a second `FakeExchange` (own positions/orders, sharing only the
      `prices` dict with the testnet one) patched onto `binance_live_execution`, a mode-flip
      schedule (MANUAL→AUTO→CONFIRM, reasserted every cycle, ~10 simulated days each), and the
      same four invariants mirrored for the live engine, plus one new one: a freshly-sent signal
      only ever gets a `live_status` if the mode was AUTO at send time.

      **Two real bugs found in the TEST HARNESS itself while validating this** (neither is a
      Phase 3 production bug):
      1. The fixed-edge fake signal generator has no real predictive skill against REAL
         historical price action, so it eventually tripped the PRE-EXISTING performance guard
         (`bot.maybe_check_performance_guard`), which pauses ALL new signals (testnet and live
         both) for the rest of the run since nothing in the harness ever calls `/resume`. Fixed
         by isolating this simulation from the guard (`PERF_GUARD_THRESHOLD=-999.0`), same
         pattern as the test's existing isolation from `ENTRY_PRICE_MOVE_SKIP_R`/`MIN_BARS`.
      2. The simulated "restart" (`STATE.clear(); STATE.update(trades.load())`) didn't reapply
         `STATE['mode'] = 'MANUAL'`, which in real life is a one-time side effect of bot.py's
         module-level startup code, not something `trades.load()` itself does - so a restart
         mid-AUTO/CONFIRM window incorrectly stayed in that mode. Fixed by applying the same
         reset explicitly after each simulated restart, and confirmed via a dedicated invariant
         that the reset actually holds.

      **One PRE-EXISTING, confirmed-unrelated flaky invariant found**: a rare fault-injection
      coincidence (two consecutive faults on the same symbol's SL placement+restoration) trips
      the existing "no missing SL for >1 consecutive cycle" testnet invariant on this specific
      freshly-fetched 62-day window + the test's fixed seed (777). Verified unrelated to Phase 3
      by running the UNMODIFIED (git `4bfa405`) pre-Phase-3 version of this exact test against
      the same fresh data: it fails identically, same symbol, same timestamp. Not touched (not
      my call to silently adjust a pre-existing, already-audited test's tolerance) - flagged in
      PHASE3_REPORT.md for the user's awareness.

      Full run after both harness fixes: 62 days, 328 bot-layer signals closed (289
      testnet-closed), **83 live-execution signals, 83 closed**, 20 save/reload cycles, 50 fault
      injections fired - confirming AUTO mode and mode flips both work correctly end-to-end.
- [x] **Batch 10**: DONE. Full suite run fresh in 5 chunks: **593 passed, 0 failed**
      (see `PHASE3_REPORT.md` §2 for the per-chunk breakdown). Layer 9 long-run simulation
      (62 days) confirms AUTO mode + mode flips work end-to-end.

      `tests/test_state_machine_fuzz.py` initially did not finish within ~27 minutes in
      isolation - correctly NOT dismissed as non-blocking on first ask, since the file (though
      byte-identical to the pre-Phase-3 baseline) drives `bot.run_cycle()`/`handle_callback()`
      code Phase 3 changed heavily. Root-caused properly with `pytest-timeout` +
      `faulthandler` thread-stack dumps, using a second `origin/master` worktree for a
      side-by-side comparison: two PRE-EXISTING network-dependent test-mocking gaps, both
      confirmed unrelated to Phase 3 by reproducing the identical hang (same file:line) on the
      unmodified baseline:
      1. `test_slow_fuzz_layer_exercises_real_run_cycle_gating` never mocked
         `research.log_cycle` (unlike every other test driving a real `run_cycle()`) - ~13
         real Binance calls/cycle x 300 cycles = ~3,900 unmocked network round-trips.
      2. `act_button_press` mocked `bot.binance.price`, but `bot._position_price` (called from
         `handle_callback`'s take/skip/close/exit_* actions) prefers `binance.futures_price`
         whenever `sig['futures']` is set - true for every signal this harness creates. The
         mock was silently inert on ~1-in-6 button-press steps across all 10,500 fast-layer
         scenarios (and the test's own 10%-failure-injection branch never actually fired).

      Fixed both (commit `a81f07f`). Final side-by-side timing (both branches, both fixes
      applied, same seeds/data):

      | Layer | execution-live | master (baseline) |
      |---|---|---|
      | Slow (300 real-run_cycle scenarios) | 40.6s | 41.6s |
      | Fast (10,500 scenarios) | 177.5s | 178.0s |
      | Full file (both layers) | **198.6s, 2 passed, 0 violations** | - |

      Timing within normal run-to-run noise between branches - confirms Phase 3's
      ctx-threading/mode changes introduce no behavioral or performance regression in either
      fuzz layer. `PHASE3_REPORT.md` written with the full design summary, test results, and
      exactly what to set in Railway/Binance before enabling.
      Push command: `git push origin execution-live:master`.

## Batch log
(newest first; nothing yet)
