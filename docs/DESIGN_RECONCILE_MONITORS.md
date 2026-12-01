# DESIGN NOTE (no code): daily reconciliation + production invariant monitors
Phase 0, 2026-12-01 (renamed from DESIGN_RECONCILIATION_MONITORS.md; extended with the existing building blocks, the alert format and the rollout). Read-only by construction: nothing here places, cancels or edits an order, and nothing writes bot state.

## 1. Where it runs
A separate small process (own Railway service, or the trainer service on a daily schedule outside the 2nd 03:00-06:00 UTC window). It uses the READ-ONLY guarded client (`binance_account`: GET only, a write verb raises - the same one the A3 watchdog uses) and reads the bot's journal/state from a copy: the daily backup archive (already sent to BACKUP_CHAT_ID / the bucket) or a read-only volume mount. It never imports bot, execution, trades or telegram code paths that can trade. Alerts go to the owner chat through a plain sender (its own token is NOT needed: reuse the bot token only via a send-only wrapper; failure to alert is logged and retried next run).

## 2. Daily reconciliation (once per UTC day, ~00:30 UTC, covers the previous UTC day)
**R-A Journal vs Binance.** For every live trade closed in the window:
- fills: the journal's entry/exit prices and quantities vs `userTrades` of the entry/exit client ids (`<id>-E`, `-SL`, `-TP2`, `-TP3`, `-SLNOW`, 48h/panic ids). Tolerance: price within 1 tick (or 0.02 %), qty within one step.
- money: journal realised PnL + commission + funding vs the sum of `income` rows (REALIZED_PNL, COMMISSION, FUNDING_FEE) in the trade window. Tolerance: max(0.05 $, 2 % of |PnL|). The known T0.12 failure (missing commissions) is exactly what this catches.
- completeness: every exchange position that closed has a journal row; every journal row has exchange fills; wallet change over the day = sum of income + transfers (+/- 0.10 $).
**R-B Live vs simulator replay.** Take the signals the live bot actually acted on (id, side, entry, SL, TPs, time) and replay them in the project's own simulator (the one the long-run harness uses, same exit rules: CURRENT legs, 48 h, SL first on the same bar as TP) on the same candles. Compare per trade: exit reason, exit time (+/- 1 bar), realised R. Tolerance: R within 0.15 (slippage, fees) per trade; flag a trade when it differs in exit reason, and flag the day when the mean R difference exceeds 0.05 R or 2 trades differ in reason. Output: a table "live R vs replay R", with the cause bucket (slippage, fee, missed SL, manual close, restart, B4 favourable-move sizing).
**R-C Report.** One Telegram message per day (quiet when all green; LOUD when any tolerance is broken) with counts, the worst 3 differences and the file name of the full CSV. A run that could not read Binance or the journal is itself reported (loud) after two consecutive failures.

## 3. Production invariant monitors (continuous, light)
Run every 5 minutes next to the A3 watchdog logic (same read-only client, same "two passes in a row" anti-false-alarm rule, young positions (< 60 s) not judged). Each has an ID, a check, a threshold and a severity.
| ID | Invariant | Check | Alert |
|---|---|---|---|
| M-SL | every live position has a closing stop | positionRisk != 0 -> an open STOP_MARKET closePosition on the closing side with status NEW (the B1 point: FIRED statuses with an open position count as MISSING) | LOUD, 2 passes |
| M-SIZE | size within caps | notional <= MAX_NOTIONAL_PER_TRADE; margin in use <= MAX_TOTAL_MARGIN; open count <= MAX_OPEN_LIVE; leverage <= configured | LOUD |
| M-RISK | realised risk ~ RISK_PCT | per NEW position: qty x |fill - SL| / wallet within [0.5x, 1.15x] of RISK_PCT (down side is normal: step rounding and half-size); above = LOUD (this is also the B4 measurement) | LOUD above, daily digest below |
| M-DUP | no duplicate/orphan orders | per symbol: at most one SL, one order per TP leg id; every bot-prefixed order maps to a tracked open signal; no reduceOnly TP without a position | LOUD |
| M-CLOSE | one close message per close | telegram_sent.jsonl (already append-only): count of "closed" messages per trade ref == 1 | quiet digest, LOUD if 0 or >=2 |
| M-BASE | baseline changes only by allowed paths | the state's `live_equity_baseline` + `_source` + `_set_at_ms` between two backups: a change must be explained by auto/manual_reset/transfer adjustment (a transfer income row exists with the same delta) | LOUD |
| M-BCAST | broadcast field allow-list | the sent broadcast messages (log of the friends' bot) contain only allow-listed tokens: symbol, side, prices from the signal, plan names, the fixed disclaimer; no "$", qty, balance, mode, "live"/"testnet" words | LOUD (also a unit test pinning `_view`'s keys) |
| M-LOOP | bot loops alive | already A3 (hourly cycle, SL tick) - reused, not rewritten | LOUD |
| M-BAL | balance readable | the B3 streak is exported; the monitor reads the wallet itself and cross-checks | LOUD |
Alert hygiene: de-duplicate per (monitor, symbol) for 6 h; every alert states what was seen and the exact command Ahmed can use (`/orders`, `/status`). Severity levels and the quiet/loud rule follow SPEC T2.

## 4. Build order and size
1. R-A money + completeness check (most value: finds missing fills/commissions) - small, one file + tests with recorded fixtures.
2. M-SL (including B1 statuses), M-SIZE, M-DUP - reuse watchdog code.
3. M-RISK, M-CLOSE, M-BASE, M-BCAST.
4. R-B replay (largest: depends on the simulator exposing a single-signal replay).
Each step ships LOW tier (separate read-only process, no bot file touched), behind its own enable variable, default off.

## 5. Open questions for Ahmed
- Run it as a new Railway service (cost ~ a few $/month) or inside the trainer service (free but shares its deploys)?
- OK to read the state from the daily backup (up to 24 h old) for R-A, or must it be live (needs a read-only volume share or a state endpoint)?
- Tolerances above are my proposal; please confirm or change.

## 6. Existing building blocks to reuse (checked in the repo, nothing new has to be invented)
| Need | Already there |
|---|---|
| Read-only Binance access | `binance_account.py` (GET only; a write verb raises) - the A3 watchdog uses it |
| Real PnL of a trade from the exchange | `journal.resolve_close` / `journal._real_pnl_window` (REALIZED_PNL + COMMISSION + FUNDING_FEE in the trade window) |
| Per-trade record | `sig['live_*']` fields in the state (entry/exit prices, qty, `live_real_risk_usd`, `live_exit_reason`, `live_exit_legs`) + the daily backup archive |
| Every message the bot sent | `DATA_DIR/telegram_sent.jsonl` (time, ok, ref = trade id, first line) |
| Deterministic exit logic to replay | `trades.update` (SL/TP1-3/48 h semantics) and the long-run simulation harness; shadow books already open hypothetical trades with the SAME rules |
| A "two passes in a row" alert filter | `watchdog.py` |
| Alert sender | `telegram.send` with `telegram.quiet()` for the green daily digest |
So the work is mostly glue + tolerances, not new trading logic.

## 7. Alert format (what Ahmed sees)
- Green (quiet): `RECON 2026-12-01: 7 trades | fills OK | PnL diff max 0.03 $ | replay diff max 0.08 R | 9/9 monitors green`.
- Red (loud, one message per problem class per day): `RECON ALERT 2026-12-01: ENAUSDT journal PnL -1.20 $ vs Binance income -1.62 $ (diff 0.42 $ > 0.05 $) - commission missing? Check /repair_costs`. The text names the trade, both numbers, the tolerance and the command to use.
- The reconciler itself is monitored: no run by 02:00 UTC, or two failed runs in a row, is a loud alert from the WATCHDOG check (a second pair of eyes), not from the reconciler.

## 8. Rollout (each step LOW tier, default off, separate process)
1. R-A on the last 30 days of closed live trades, dry run, output only to a file: shows the real size of today's discrepancies before any alert exists (this also gives the data to tune the tolerances).
2. Turn on the loud alert for R-A; then M-SL / M-SIZE / M-DUP; then M-RISK (measures B4 and the effect of SIZE_AT_PRICE_NOW), M-CLOSE, M-BASE, M-BCAST; R-B last.
3. A monitor only becomes loud after one clean week in quiet mode, so a wrong threshold never wakes Ahmed up for a false alarm.
