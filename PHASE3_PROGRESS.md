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
- [ ] **Batch 2**: `ExecutionEngine` class extraction in `execution.py` (testnet behavior
      unchanged via `_testnet_engine` shims, full existing suite green) + `_live_engine` +
      new `live_*` module functions.
- [ ] **Batch 3**: Mode state machine - `state['mode']` (MANUAL default, reset on
      deploy/restart), `/mode` command + buttons, two-step confirm for switching to
      CONFIRM/AUTO, gated to TELEGRAM_CHAT_ID, `/status` shows mode, hard gate on
      LIVE_TRADING_ENABLED + key-permission check.
- [ ] **Batch 4**: CONFIRM mode - "✅ نفّذ" button on signal messages (valid only inside
      ENTRY_WINDOW and while ENTRY_PRICE_MOVE_SKIP_R passes), AUTO mode - execute every sent
      signal via `_live_engine`.
- [ ] **Batch 5**: MAX_OPEN hard-enforced for live (bot + manual real positions), skip a
      symbol that already has a manual position, risk limits (DAILY_LOSS_LIMIT_R,
      EQUITY_STOP_PCT, rolling-100-trade avg R) each forcing MANUAL with an alert (never
      closes open positions).
- [ ] **Batch 6**: `income()` pagination; account_sync <-> live-execution attribution (a bot
      fill is attributed to the bot immediately, never misread as manual).
- [ ] **Batch 7**: `/panic_live` (two-step confirm, closes only bot-opened live positions +
      cancels only bot orders, then MANUAL).
- [ ] **Batch 8**: Stats "🤖 حقيقي (بوت)" section.
- [ ] **Batch 9**: `tools/testnet_e2e.py` update; extend Layer-9 long-run simulation with a
      live client against a fake exchange, AUTO mode + mode flips.
- [ ] **Batch 10**: Full suite in chunks; final report (design summary, test results, Railway/
      Binance setup instructions); push command.

## Batch log
(newest first; nothing yet)
