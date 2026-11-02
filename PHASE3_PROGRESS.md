# Phase 3 progress log (execution-live branch)

Resumable batch log for real-money execution with Telegram-selectable modes. Branch
`execution-live` from `origin/master` (already includes all of audit-v3). Never push to
master - user pushes.

## Architecture decision

**Reuse via dependency injection, not duplication, without touching the existing 507-test
testnet surface:**

1. `binance_execution.py` (testnet) stays BYTE-FOR-BYTE backward compatible: same free
   functions, same names, same signatures - every existing test that does
   `monkeypatch.setattr(be, 'position_risk', ...)` keeps working unchanged. Internally, its
   functions become thin wrappers around a shared `_FuturesCore` class (request/signing/
   write-guard logic, parameterized by base URL + keys + the one base URL writes are allowed
   to target).
2. New `binance_live_execution.py` exposes the IDENTICAL free-function surface
   (`balance()`, `position_risk()`, `new_order()`, `symbol_filters()`, ...), also thinly
   wrapping `_FuturesCore`, but bound to `config.FUTURES_BASE` /
   `config.BINANCE_LIVE_TRADE_API_KEY` / `config.BINANCE_LIVE_TRADE_API_SECRET`, with its own
   write-guard: a write to a guarded path is blocked unless base == config.FUTURES_BASE AND
   config.LIVE_TRADING_ENABLED AND the key in use is the live trade key - re-checked against
   current config at call time, never just assumed from construction.
3. `execution.py`'s ~30 functions become methods of a new `ExecutionEngine` class
   (bodies copied verbatim, `be.` -> `self.be.`, hardcoded `"🧪 Testnet"` ->
   `self.telegram_prefix`, hardcoded `exec_` sig-field prefix -> `self.field_prefix`,
   `config.MAX_OPEN_TESTNET` -> `self.max_open`). Existing module-level functions
   (`on_signal_sent`, `reconcile`, `panic`, `stats_text`, ...) become thin shims over a
   `_testnet_engine = ExecutionEngine(be=binance_execution, telegram_prefix='🧪 Testnet',
   field_prefix='exec', max_open=config.MAX_OPEN_TESTNET)` singleton - NO existing call site
   or test changes. A second `_live_engine = ExecutionEngine(be=binance_live_execution,
   telegram_prefix='🤖 حقيقي', field_prefix='live', max_open=config.MAX_OPEN_LIVE)` is exposed
   via new `live_*`-prefixed module functions.
4. `tools/testnet_e2e.py` is updated to run through `_testnet_engine`/the new class, proving
   the exact same code the live engine uses.
5. A signal can be tracked on testnet AND live independently (separate `exec_*`/`live_*`
   field namespaces on the same `sig` dict) - testnet keeps running unconditionally
   (`EXECUTION_MODE=testnet`, unrelated to the new mode concept), live only runs when mode is
   CONFIRM (button-gated) or AUTO, each gated by `LIVE_TRADING_ENABLED` + the live key's
   startup permission check.

## Batch plan

- [ ] **Batch 1**: `_FuturesCore` extraction in `binance_execution.py` (testnet behavior
      unchanged, full existing suite green) + new `binance_live_execution.py` wrapping the
      same core with live base/keys + its own guard + startup permission check
      (`apiRestrictions`: futures enabled, withdrawals disabled, IP-restricted).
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
