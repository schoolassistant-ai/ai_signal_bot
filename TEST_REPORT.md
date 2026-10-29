# Audit & Test Report — AI 1H Crypto Signal Bot

Date: 2026-10-29
Scope: full code review, pytest suite (`tests/`), one live read-only cycle against real Binance
data, and a 60-day historical replay. No trading logic, features, models, thresholds, or SL/TP
rules were changed. All findings below are reported for approval before any fix is applied.

## 1. Summary

**Overall: PASS**, with 9 findings (0 critical, 5 medium, 4 minor) — none of them produce wrong
trading signals or lose money under normal operation. The core trading logic (no look-ahead in
features, SL/TP/48h math, position sizing, the take/skip/exit user-decision layer) checked out
correct in every automated test. The findings are about operational robustness: crash recovery at
startup, retrain-failure visibility, one Binance-fallback edge case, and a couple of minor
thread-safety/edge-case items.

**Update (same day): M1, M2, M3, M4, M5 and m1 were approved and fixed** — see §7 for exactly what
changed and the new tests that cover each fix. m2, m3, m4 were left as-is per your decision. No
trading logic, features, models, thresholds, or SL/TP/48h rules were touched by these fixes either.

## 2. Test results table

| # | Test | File | Result |
|---|------|------|--------|
| 1 | No look-ahead, 4 coins × 4 time points, full feature set | `tests/test_no_lookahead.py` | **PASS** |
| 2 | No look-ahead, BTC context features (btc_ret24/168, btc_d_ema200) | `tests/test_no_lookahead.py` | **PASS** |
| 3 | No look-ahead, 4H/12H resampled context columns specifically | `tests/test_no_lookahead.py` | **PASS** |
| 4 | `meta.json` features are a subset of `coin_features()`'s columns | `tests/test_features_meta.py` | **PASS** |
| 5 | `meta.json` features: no duplicates, count = 57 | `tests/test_features_meta.py` | **PASS** |
| 6 | `meta.json` features exclude label/bookkeeping columns (RL/RS/.../time/atr) | `tests/test_features_meta.py` | **PASS** |
| 7 | No NaN in the last feature row for a coin with ≥1000 bars | `tests/test_features_meta.py` | **PASS** |
| 8 | Both boosters load; thresholds read from `meta.json` | `tests/test_model.py` | **PASS** |
| 9 | Predictions are deterministic (same input → same output) | `tests/test_model.py` | **PASS** |
| 10 | `predict()` tolerates extra non-feature columns | `tests/test_model.py` | **PASS** |
| 11 | SL = entry ∓ 2·ATR (LONG and SHORT) | `tests/test_signal_levels.py` | **PASS** |
| 12 | TP1/TP2/TP3 = 1R/2R/3R on the correct side (LONG and SHORT) | `tests/test_signal_levels.py` | **PASS** |
| 13 | qty = (balance·risk%)/\|entry−SL\| | `tests/test_sizing.py` | **PASS** |
| 14 | margin = notional/leverage | `tests/test_sizing.py` | **PASS** |
| 15 | Liquidation estimate on the correct side for LONG/SHORT | `tests/test_sizing.py` | **PASS** |
| 16 | "Unsafe leverage" warning triggers/doesn't correctly | `tests/test_sizing.py` | **PASS** |
| 17 | SL checked before TP inside the same candle (LONG and SHORT) | `tests/test_trades_update.py` | **PASS** |
| 18 | TP1 informational only; TP2 closes 50%; TP3 closes the rest | `tests/test_trades_update.py` | **PASS** |
| 19 | 48h time exit fires exactly at the 48th candle, not before | `tests/test_trades_update.py` | **PASS** |
| 20 | R correct for LONG/SHORT, including gaps through the SL | `tests/test_trades_update.py` | **PASS** |
| 21 | take/skip/pending→expired | `tests/test_user_layer.py` | **PASS** |
| 22 | Manual close via button and `/close`, including the 50%-at-TP2 credit | `tests/test_user_layer.py` | **PASS** |
| 23 | Exit at TP1 (+1R fixed) and TP2 (+2R fixed) | `tests/test_user_layer.py` | **PASS** |
| 24 | Bot SL/TP3/48h auto-closes a taken trade and mirrors realized_R | `tests/test_user_layer.py` | **PASS** |
| 25 | A prior manual close is never overwritten by a later bot exit | `tests/test_user_layer.py` | **PASS** |
| 26 | Slot math: MAX_OPEN counts only taken; MAX_PENDING caps pending | `tests/test_user_layer.py` | **PASS** |
| 27 | Double press, unknown id, wrong chat id all handled safely | `tests/test_user_layer.py` | **PASS** |
| 28 | Legacy signal (no new fields) defaults to "taken" and round-trips | `tests/test_user_layer.py` | **PASS** |
| 29 | `/stats` and `/status` text, empty and non-empty states | `tests/test_stats_status_text.py` | **PASS** |
| 30 | Live universe fetch + one full cycle, edge distribution | `tests/test_live_check.py` | **PASS** (see §4) |
| 31 | 60-day historical replay, mechanics only | `tests/test_replay.py` | **PASS** (see §5) |

**72/72 automated tests pass** as of the initial audit. After the §7 fixes, 6 new tests were added
in `tests/test_robustness.py` covering M1/M2/M3/M5, bringing the total to **78/78 automated tests
pass** (68 run by default with plain `pytest`; 9 marked `live` need `pytest -m live` — real
Binance, read-only, no Telegram; 1 marked `replay` is the slow 60-day historical replay, run
separately with `pytest -m replay -s`, ~9 minutes, unaffected by the fixes so not re-run).

## 3. Findings, ranked by severity

### Critical
None found.

### Medium

**M1. ✅ FIXED — `maybe_retrain()`'s background thread has no `except` clause around `subprocess.run()`.**
If retraining times out (4h limit) or `Model.load()` itself raises after a successful subprocess
run, the exception propagates out of the daemon thread uncaught. The thread dies silently —
`RETRAIN['running']` is still reset via `finally` (so future retries aren't blocked), but **no
Telegram message is sent**, so you'd have no visibility that a retrain attempt failed, only a bare
traceback in the logs.
*File:* `bot.py`, `maybe_retrain()`.
*Proposed fix:* wrap `subprocess.run(...)` (and the `MODEL.load()` call) in `try/except Exception`,
treating any exception the same as a non-zero return code (log + send the existing
"⚠️ إعادة التدريب فشلت" message).

**M2. ✅ FIXED — `Model.load()` is not atomic — a failure partway through can leave `MODEL` in a mixed
old/new state.**
`load()` reassigns `self.meta`, `self.features`, `self.mL`, `self.mS`, `self.thrL`, `self.thrS` as
separate statements. If (for example) `model_L.txt` loads but `model_S.txt` is corrupt, `self.meta`
and `self.features` are already the NEW values while `self.mL`/`self.thrL` stay old and
`self.mS`/`self.thrS` never get reassigned — a rare but real risk of using a model with
mismatched thresholds. Compounds with M1 (the failure would also go unreported).
*File:* `model.py`, `Model.load()`.
*Proposed fix:* load into local variables first, and only assign to `self.*` after every file has
loaded successfully (classic load-then-swap pattern).

**M3. ✅ FIXED — The very first `refresh_universe(force=True)` call and the optional `RUN_NOW` cycle in
`main()` are not wrapped in `try/except`, unlike every later iteration of the hourly loop.**
A transient network hiccup at container startup (plausible right when Railway brings the container
up) crashes the whole process before the startup Telegram message is even sent. Railway's
`restartPolicyType: ALWAYS` will restart it, so it's self-healing, but noisily (crash-loop) and
with zero Telegram visibility while it's happening.
*File:* `bot.py`, `main()`.
*Proposed fix:* wrap the startup sequence (universe refresh + startup message + optional first
cycle) in the same try/except/log/retry pattern already used for the hourly loop.

**M4. ✅ FIXED — `binance._get()` aborts immediately on HTTP 451 from the *first* configured base, without
trying the other base(s).**
`SPOT_BASES` defaults to two URLs (`data-api.binance.vision`, `api.binance.com`). The loop tries
each base in order per attempt, but a 451 response raises immediately via a bare
`except RuntimeError: raise`, skipping the remaining bases entirely for that call. In practice a
451 is usually an IP/region block that would likely affect both Binance domains equally, so the
practical impact is low — but it's a logic inconsistency: every *other* error type does fall
through to try the next base.
*File:* `binance.py`, `_get()`.
*Proposed fix:* don't raise immediately on 451; record it and continue to the next base/attempt
like other errors, and only surface the clear "blocked region" message once all bases/attempts are
exhausted and the last error actually was a 451.

**M5. ✅ FIXED — A coin that becomes permanently unfetchable mid-trade (delisted, or any other persistent
klines failure) never auto-resolves on the bot layer.**
`fetch_all()` correctly drops a failing symbol from that cycle's data, and the follow-up loop
correctly does nothing for a `None` dataframe — but that also means `trades.update()` is never
called again for that signal, so it can never hit SL/TP3/48h and never leaves `STATE['open']`. It
occupies one dedup/MAX_OPEN-adjacent slot indefinitely. On the user layer, `/close SYMBOL <price>`
already has a manual-price fallback for exactly this case (price auto-fetch would also fail), so
you are not stuck — but the bot-layer bookkeeping and `/stats` "all bot signals" numbers would be
slightly skewed by a phantom open position.
*File:* `bot.py`, follow-up loop in `run_cycle()`.
*Proposed fix (your call, several options):* add a staleness counter (e.g., N consecutive cycles
with no data) that force-closes the signal at the last known price with a clear "⚠️ مش قادر أجيب
بيانات العملة دي، قفلتها تلقائي" message, or simply leave as-is given the manual `/close` escape
hatch already exists.

### Minor

**m1. ✅ FIXED — `/status` and `/stats` read `STATE` without acquiring `trades.LOCK`.**
Every *mutation* of `STATE` is correctly lock-protected, in both the hourly thread and the
Telegram command/callback thread. But reading it for `/status`/`/stats` is not. Python's GIL
prevents any crash or corruption, but in a narrow window you could theoretically see a signal
snapshot with one field already updated by the other thread and another not yet (e.g., `hits`
incremented but `remaining` not yet, mid-update). Cosmetic at worst (a `/status` reply момента that
doesn't quite add up), never a safety issue.
*Proposed fix:* wrap those two read-only blocks in `with trades.LOCK:` too — free, no behavior
change.

**m2. Two overlapping bot processes against the same `/data` volume would duplicate-send.**
Nothing in the design prevents two OS processes from both writing `state.json` if they ever ran
concurrently (e.g., a botched deploy leaves the old container alive briefly alongside the new
one). `trades.LOCK` only protects against races *within* one process. Railway's
`numReplicas: 1` and its normal stop-then-start deploy sequencing make this unlikely in practice.
*Proposed fix:* none needed unless you've actually observed double-sends after a deploy; flagging
for awareness only.

**m3. Pervasive `datetime.utcnow()` usage is deprecated (Python 3.12+) but not incorrect.**
It still returns naive UTC, consistent with every other naive-UTC timestamp in the codebase, so
there's no behavior bug — just the `DeprecationWarning` you've already seen in the logs.
*Proposed fix:* cosmetic only; migrate to `datetime.now(timezone.utc).replace(tzinfo=None)`
whenever convenient, purely to silence the warnings (it is a lot of call sites across `bot.py` and
`trades.py`, so only worth doing in a dedicated pass, not mixed into other changes).

**m4. `main()`'s hourly scheduler has a one-second theoretical edge case.**
`nxt = (now + timedelta(hours=1)).replace(minute=0, second=45, microsecond=0)` always targets the
*next* hour's `:00:45`, even if `now` happens to land in the single second right before the
*current* hour's own `:00:45` mark — in that exact case it would skip straight to next hour,
nearly doubling the wait once. `RUN_NOW=true` (which you use) sidesteps this for the very first
cycle; after that, cycles always run a comfortable distance past `:00:45` before the next sleep is
computed, so this window essentially never recurs in steady state.
*Proposed fix:* not worth changing; documenting only.

## 4. Live read-only check (real Binance data, `DRY_RUN=true`, no Telegram)

Run: `pytest -m live -s tests/test_live_check.py`, at 2026-10-29 10:19 UTC.

- Universe: **53 coins**
- Klines fetched successfully for **53/53** symbols (0 failures)
- Skipped from scoring: **1** coin with fewer than `MIN_BARS=1000` bars, **0** stale last-candle,
  **0** NaN-feature skips
- Scorable coins this cycle: **52**
- Last closed BTC candle (open time): `2026-10-29 09:00:00` — **1.32 hours** before "now"
  (`10:19:11`), confirming the candle used is genuinely closed/in the past
- Edge distribution (`eL = pL − thr_L`, `eS = pS − thr_S`) across the 52 scorable coins:
  - `eL`: mean −0.354, min −0.514, max −0.037
  - `eS`: mean −0.181, min −0.460, max −0.006
- Top 10 candidates by edge (all currently below threshold → 0 sent this cycle):
  `WLD (−0.006), BCH (−0.017), TRUMP (−0.023), PUMP (−0.036), GTC (−0.037), XPL (−0.038), XRP
  (−0.042), TIA (−0.053), PENGU (−0.054), XLM (−0.055)`
- **Candidates above threshold: 0** — consistent with the production logs at the same time
  (`cycle ... candidates 0, sent 0`), confirming this audit's live check matches the real bot's
  actual behavior.

## 5. Historical replay (plumbing check only — NOT a performance test)

Run: `pytest -m replay -s tests/test_replay.py`, 60 days ending 2026-10-29 09:00 UTC, over the
current 53-coin universe applied retroactively (52 coins had enough fetched history). Reused the
real `trades.new_signal`/`trades.update`/`features.coin_features`/`Model.predict`, mocked clock,
1,440 hourly steps, nothing written to the real `state.json`.

> **⚠️ The bundled model was trained on data up to 2026-10-29 — this entire 60-day window is
> INSIDE its training period.** The numbers below are expected to look considerably better than
> real, out-of-sample performance (the README's own walk-forward backtest reports ~+0.07R to
> +0.09R average per trade; the in-sample number here being ~7x that is exactly the inflation this
> warning is about). **This section only confirms the mechanics run correctly end-to-end — it is
> not evidence of future performance.**

| Metric | Value |
|---|---|
| Signals sent | 239, over 57 of the 60 days |
| Signals/day (days with activity) | 4.19/day |
| Longs vs shorts | 120 / 119 (balanced) |
| Hours MAX_OPEN (5) blocked a candidate | 587 / 1440 (~41% of hours) |
| Closed trades | 234 (5 still open at the end of the window, excluded from stats) |
| Win % | 51.7% |
| Average R | +0.505 |
| Total R | +118.18 |
| Average hold time | 25.4 hours |

**Mechanics checks, all passed:**
- No crash across the full 1,440-hour replay.
- No symbol ever had two simultaneous open signals (`len(open_signals) == len(set(...))` asserted
  every hour).
- Signal accounting balanced exactly: 239 sent = 234 closed + 5 still open at the end.
- `MAX_OPEN` was frequently the binding constraint (blocked a candidate in ~41% of hours) —
  confirms the slot-limit logic is actively doing something in realistic conditions, not a dead
  code path.

## 7. Fixes applied (post-audit, approved)

All of the below were applied after you approved M1–M5 and m1 (leaving m2/m3/m4 as documented
findings only). None touch `features.py`, `model.py`'s math, `train.py`, thresholds, signal
selection, or SL/TP/48h logic — only error handling, load atomicity, startup guarding, a new
terminal exit condition for unfetchable coins, and a lock around two read-only commands.

- **M1** (`bot.py`, `maybe_retrain()`): the retrain job now wraps `subprocess.run()` and
  `MODEL.load()` in `try/except`, sending a Telegram warning on any unexpected exception (subprocess
  crash, timeout, or reload failure) instead of dying silently in the daemon thread.
  Tests: `test_maybe_retrain_job_survives_subprocess_crash`,
  `test_maybe_retrain_job_survives_model_reload_failure`.
- **M2** (`model.py`, `Model.load()`): now loads `meta.json`/both boosters/thresholds into local
  variables first and only assigns to `self.*` after everything succeeds, so a corrupt retrained
  file leaves the previously-working model fully intact instead of a mixed old/new state.
  Test: `test_model_load_is_atomic_on_partial_failure`.
- **M3** (`bot.py`, `main()`): the command thread now starts first; the universe refresh, the
  startup Telegram message, and the optional `RUN_NOW` cycle are each individually wrapped in
  `try/except` and logged, so a transient failure at container boot no longer crashes the process
  before `/help` even works. The hourly loop's own `telegram.send` (for the "cycle failed" alert)
  and the `maybe_retrain()` call are now also guarded, so a Telegram outage can't crash the
  scheduler either. Test: `test_main_startup_survives_universe_and_telegram_failures`.
- **M4** (`binance.py`, `_get()`): an HTTP 451 from one configured base no longer aborts the whole
  request immediately — it's recorded and the other configured base(s) are tried first, same as
  any other error. The clear "move to EU/Asia region" message is still raised, but only once every
  base/attempt has been exhausted and a 451 was actually involved.
- **M5** (`bot.py`/`trades.py`): added `trades.close_no_data()` and a per-signal `no_data_count`
  (reset to 0 whenever that cycle's klines fetch succeeds, incremented when it doesn't). After
  `bot.NO_DATA_CYCLES` (6) consecutive misses, the signal is force-closed in the bot layer at the
  last known close price with `exit='NODATA'`; if you had marked it "taken", the user layer is
  mirror-closed the same way (`reason='nodata'`) and the original Telegram message is edited with a
  "⚠️ مفيش بيانات... قفلنا الصفقة تلقائي" warning, exactly as you specified.
  Tests: `test_stale_symbol_force_closes_after_consecutive_no_data_cycles`,
  `test_symbol_recovering_data_resets_no_data_counter` (confirms a symbol that comes back before
  the threshold has its counter reset and stays open, not closed).
- **m1** (`bot.py`, `handle_message()`): `/status` and `/stats` now read `STATE` inside
  `with trades.LOCK:` before formatting the reply text, matching every mutation path.

New test file: `tests/test_robustness.py` (6 tests, all passing). Full default suite: 68/68 pass.
Live suite (`pytest -m live`): 9/9 pass, confirming M2/M4's changed code paths still work against
real Binance data and the real bundled model.

## 8. What could not be tested, and why

- **The real Telegram round-trip** (pressing actual buttons in the Telegram app, confirming
  message edits render correctly) could not be run from this machine: this network blocks TLS to
  `api.telegram.org` entirely (confirmed earlier in this project — Binance and Google both connect
  fine, Telegram's handshake fails outright). This was already verified once on Railway after the
  button feature shipped (`/testsignal`/`/testtp1` flows), so the mechanism is confirmed working in
  production, just not re-verified for this specific audit pass from this machine.
- **True historical universe membership** for the replay (§5): Binance's live 24h-volume/futures
  endpoints only reflect *today's* liquidity, not 60 days ago. The replay applies today's universe
  snapshot retroactively across the whole window rather than reconstructing which coins would
  actually have passed the liquidity/futures filter on each historical day. This is a reasonable
  approximation for a mechanics check but means the replay's coin set isn't a perfectly faithful
  historical universe.
- **Multi-process duplicate-send scenario (m2)**: not reproduced under test — would require
  actually running two bot instances against the same volume simultaneously, which isn't safe to
  simulate against the real Railway deployment.
