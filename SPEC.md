# SPEC.md - what the LIVE bot is required to do (Phase 0: prove what exists is right)

Single written source of truth for every live behaviour. Each rule has an ID (used by SPEC_TRACE.md), the code home, and the decision: date + who, taken from PROGRESS.md "Decisions log" where one exists. **"No log entry"** means PROGRESS.md has no dated decision for it; the rule is taken from the code/docstring and Ahmed must confirm or correct it (that is a review item, not a guess at a date).
Status of this file: first draft 2026-12-01, written from the code at branch rm/A16-broadcast-log + the part-1 fixes. Rules marked [FLAG] only apply with their flag ON (default OFF); B-items below are flags added by the independent review.

**Effective values.** Defaults in config.py differ from the values Ahmed set on Railway. Railway wins and is NOT visible to the repo. To be confirmed by Ahmed and written here: RISK_PCT (log: 0.35 % since 2026-11-19; config default 0.25), LEVERAGE (log: 10x since 2026-11-09; default 5), MAX_OPEN_LIVE (log: 5 since 2026-11-09; default 3), MAX_OPEN 5 (2026-11-20), DEFAULT_EXIT_PLAN CURRENT (2026-11-23), EQUITY_STOP_PCT 15, DAILY_LOSS_LIMIT_R 3.

## 1. Sizing and risk caps (execution._execute_entry, trades.sizing)
- S1 qty = balance x RISK_PCT/100 x risk_scale / |anchored entry - anchored SL|, rounded DOWN to the symbol step (never up, so real risk <= target). Anchor = the futures price when known, else spot x price_scale. Decision: RISK_PCT 0.25->1.0 % 2026-11-11, ->0.35 % 2026-11-19 (Ahmed).
- S2 balance = account_sync.get_balance_for_sizing (live wallet; env ACCOUNT_BALANCE only as fallback). Both engines. No log entry (phase-1/2 design).
- S3 notional = qty x anchored entry must be <= MAX_NOTIONAL_PER_TRADE, else skip `skipped_notional_cap`. No log entry.
- S4 in-use margin + notional/LEVERAGE must be <= MAX_TOTAL_MARGIN, else skip `skipped_margin_cap`. Unreadable in-use margin: fail-open today; fail-closed under LIVE_ENTRY_FAIL_CLOSED [FLAG, B5].
- S5 notional below the exchange MIN_NOTIONAL (or qty<=0) -> skip `skipped_min_notional`. Unreadable filters: fail-open; fail-closed under the flag (A4).
- S6 margin ISOLATED always; leverage = min(LEVERAGE, SL-safe cap from sizing, exchange bracket cap), >=1. Failure to set either = error, no entry. Decision: leverage 10x 2026-11-09 (Ahmed).
- S7 same-direction half size (T2.2c): live OFF, testnet ON. Decision 2026-11-19 (Ahmed): live c2 stays off.
- S8 MAX_OPEN_LIVE counts bot + manual positions, hard. MAX_OPEN (signal-tracker cap) 5, 2026-11-20 (Ahmed).
- S9 Known property (review B4, LOW, open): sizing uses the signal's anchored entry, not price_now. Adverse move > ENTRY_PRICE_MOVE_SKIP_R (0.3R) is skipped (E1); a FAVOURABLE move before entry is unbounded, so the real risk can exceed RISK_PCT (stop is farther from the actual fill). Proposal in SPEC_TRACE (symmetric bound or re-size at price_now, HIGH, flag).

## 2. Entry checks, in order (live and testnet unless stated)
- E2 symbol has a manual position -> skip `skipped_manual_position` (live).
- E3 a real position exists: adopt ONLY if this signal's own entry order `<id>-E` has filled quantity; otherwise `skipped_symbol_occupied`, never claimed.
- E4 an open order whose clientOrderId ends `-E` on the symbol -> `skipped_duplicate_entry_order`.
- E8 [FLAG LIVE_ENTRY_FAIL_CLOSED, B2] an unreadable position_risk or open_orders read skips the live entry (`skipped_exchange_info`). Without the flag: "proceeding cautiously" (a failed read can add to an existing position or double-enter).
- E5 symbol flagged by Binance announcement (delisting / monitoring tag) -> `skipped_flagged` (E1 task, default watcher ON, approved 2026-11-18).
- E6 symbol_tradable false -> `skipped_not_tradable`; unreadable -> fail-open, or fail-closed under the flag (A4: no log entry for the date).
- E1 price moved > ENTRY_PRICE_MOVE_SKIP_R (0.3R) against the signal -> `skipped_price_move`.
- E9 entry is a MARKET order with client id `<signal>-E`, idempotent (lookup before retry). An unconfirmed entry stays `entering`; recovery adopts+protects or settles (T0.13, 2026-11-16). Zero-fill response: positionRisk is the truth.
- Fail-closed rule [FLAG]: LIVE_ENTRY_FAIL_CLOSED applies to LIVE only; testnet stays fail-open.

## 3. Stop loss (execution._ensure_sl, _place_protective_orders)
- L1 Every live position has an exchange SL (STOP_MARKET, closePosition, CONTRACT_PRICE) placed right after the fill. The SL is never removed or widened (CLAUDE.md standing rule). `_ensure_sl` is idempotent (client id `<id>-SL[-gN]`).
- L2 Missing SL: retried every reconcile pass and by the 10 s SL watchdog until MAX_SL_RESTORE_ATTEMPTS definite failures or SL_PROTECTION_DEADLINE_SECONDS (60) without confirmation -> forced market close. Unknown (lookup failed) does not count as an attempt but the deadline applies.
- L3 SL id held by a dead order (CANCELED/EXPIRED/REJECTED) -> adopt a live twin, else ONE fresh id (order_gen +1), only while the real position is open on the exit side (T0.4d, 2026-11-12).
- L4 [FLAG SL_ALGO_STATUS_STRICT, B1] An SL algo order in TRIGGERING/TRIGGERED/FINISHED with the position STILL open is not a protecting SL: re-place under a fresh id; position unreadable -> not confirmed ('unknown', sl_missing). Flat position -> left alone. Binance (ALGO_UPDATE docs): TRIGGERING = condition met, forwarded to the matching engine; TRIGGERED = placed in the engine; FINISHED = the triggered order was filled OR cancelled. Without the flag the old behaviour stays: only CANCELED/CANCELLED/EXPIRED/REJECTED count as missing, so a fired-but-failed SL is reported as present.
- L5 SL trigger already passed (-2021) -> close at market, counts as protected.
- X2 (T0.5, 2026-11-13) The exchange SL is never cancelled while the position is open: every close = close reduceOnly -> verify flat -> cancel leftovers; a failed close keeps the orders.

## 4. Exits
- X1 Default plan CURRENT = 50 % at TP2, 50 % at TP3 (displayed "هدف 1/2", A14). Decision: TP1->TP2 2026-11-19, ->CURRENT 2026-11-23 (Ahmed). TP legs are reduceOnly LIMITs, idempotent ids.
- X3 Fallback: the bot layer's own SL/TP3 events close the real position (market, reduceOnly) before cleanup; real PnL of record always comes from the exchange income, not the synthetic event (T0.5b).
- X4 48 h (trades.MAX_HOLD) forced exit, retried on every pass while overdue and open.
- X5 Flat detection: FLAT_CHECK ~60 s [FLAG]; FINALIZE_DOUBLE_FLAT [FLAG]: second flat read >= FLAT_CONFIRM_DELAY_S before cancelling leftovers. LIVE_DUST_SWEEP [FLAG]: sub-step remainder closed reduceOnly.
- X6 Manual `/close` on a live signal: CLOSE_LIVE_COMMAND = refuse (default) | confirm button (TTL 60 s) - the bot never claims a close that did not happen (A1/F2). A12: manual-close pricing converted to spot scale for 1000x contracts.
- X7 Untracked positions: orphan alert on any untracked non-manual position (T0.13); startup recovery of `entering` signals [FLAG LIVE_STARTUP_ORPHAN_RECOVERY].

## 5. Daily limit, equity stop, baseline, rolling guard (execution.live_risk_check)
- D1 Daily loss limit: sum of live_realized_R of live trades CLOSED on the current UTC date; at <= -DAILY_LOSS_LIMIT_R (3) no new live entries until 00:00 UTC. **It counts closed trades only**: the worst day is about 3R closed + the risk of positions still open (not "closed + open <= 3R"). Ahmed may want that stricter variant as an option (review B6, open question). No log entry for the 3R value.
- D2 Auto-resume (A7, DAILY_LIMIT_AUTO_RESUME, 2026-11-26 branch 2b approved): a planned restart that left MANUAL only because of the daily limit resumes CONFIRM/AUTO at the 00:00 UTC reset after re-running every gate (key, one-way mode, balance, baseline, equity stop, rolling avg, daily limit).
- Q1 Equity stop: equity < baseline x (1 - EQUITY_STOP_PCT/100) (15 %) -> force MANUAL (new entries stop; open positions are never closed by it). Applied by bot.py on the transition only.
- Q2 EQUITY_STOP_ISOLATED (A8): off | log | on; `on` uses the LOWER of wallet+crossUnPnl and wallet+sum(position unrealised), so it can only trip earlier. Stated "isolated on" by the task brief; the log has no dated entry for switching it on.
- Q3 Baseline: auto-snapshot on the first switch to CONFIRM/AUTO; `/reset_baseline` (two-tap) sets it to the current equity (done 2026-11-23, about 308 $, Ahmed); deposits/withdrawals adjust it by the same amount (never counted as profit/loss); env LIVE_START_EQUITY, if set, always wins and is never adjusted. No baseline -> equity stop skipped.
- Q4 Rolling-average guard: average live_realized_R of the last LIVE_ROLLING_WINDOW_TRADES (100) closed live trades < LIVE_ROLLING_AVG_R_THRESHOLD (-0.10) -> force MANUAL; not applied until 100 trades exist.
- Q5 A failed balance fetch in the hourly cycle skips the equity stop (warning only, pre-B3). B3: consecutive failed cycles are counted and ONE loud Telegram alert goes out at BALANCE_FAIL_ALERT_N (3); not a flag (alert only). Blocking new entries meanwhile is NOT implemented - proposal: block on streak >= N under a flag, because the equity stop is blind during that time.

## 6. Modes, restarts, stop-all, watchdogs
- M1 Modes: MANUAL (signals only), CONFIRM (button per signal), AUTO (every signal executes). Force-MANUAL by Q1/Q4 is applied and announced once per transition.
- M2 A planned restart (SIGTERM marker, valid SHUTDOWN_MARKER_MAX_AGE_SECONDS 600) resumes the previous mode (T0.2, kill switch RESUME_MODE_AFTER_PLANNED_RESTART default ON, accepted 2026-11-11). Unplanned restarts come back MANUAL.
- M3 One instance (instance lock); state loaded AFTER the lock (T0.2c).
- M4 `/stop_all` (A1): mode -> MANUAL first, then closes every bot-opened position (reduceOnly market), cancels bot orders, with PANIC_EXTENDED [FLAG] also `entering` signals and untracked positions carrying a bot client-id prefix. Manual positions are never touched. Never waits behind trades.LOCK (T0.9, 2026-11-14).
- M5 SL watchdog: live SL reconcile tick every SL_WATCHDOG_INTERVAL_SECONDS (10), independent of the stream and the hourly cycle.
- W1 External watchdog A3 [FLAG WATCHDOG_ENABLED]: read-only; every non-zero position has a closing stop; hourly cycle and SL tick alive; two consecutive passes before judging; pings a second healthchecks.io check.

## 7. Telegram message rules
- T1 Ownership: commands only from TELEGRAM_CHAT_ID; backups go to BACKUP_CHAT_ID; the friends' channel is a separate bot (section 8).
- T2 Loud vs quiet: routine information (TP leg filled, winning close, daily report, clean restart) is sent inside `telegram.quiet()` (no sound); everything else is loud: missing SL, failed close, stop/force-MANUAL, errors, skips caused by safety, balance-fail alert. A new loud/quiet choice must be explicit (A2).
- T3 One close message per real close (announce-once marker persisted before sending, T2.dup 2026-11-17; A10 close message).
- T4 Messages are Arabic (Egyptian); no secret (token, key, URL of the watchdog) is ever in a message or log. TESTNET_NOTIFY off by default (testnet engine silent).
- T5 AUTO tracker messages (signal-tracker TP/SL of the SIGNAL, not the trade) off by default [FLAG AUTO_TRACKER_MESSAGES] (open follow-up from 2026-11-12, resolved by the flag).

## 8. Broadcast (A15/A16, BROADCAST_ENABLED default OFF)
- B-1 A separate bot posts to a private channel: only (1) new signal card, (2) target hit, (3) SL hit preceded once by a fixed disclaimer. Built from `_view(sig)` = the signal's market fields only (symbol, side, entry, SL, TPs, tick, price scale, futures anchor, entry time, plan). Never qty, $, balance, mode, live/testnet status, take/skip.
- B-2 Own bounded queue + single sender thread, outside trades.LOCK; hooks never raise; failures logged by exception class only (A16 also logs Telegram's short reason, credential redacted); never reads updates; no command handler.

## 9. Models, shadow, monthly job
- H1 Shadow books (SHADOW_ENABLED [FLAG]) are hypothetical: no telegram/execution/network import, never read or write live state or the trades lock; at most one health message per book per UTC day. Max 3 challengers.
- H2 Promotion (MODEL_PROMOTION [FLAG], T1.4a decisions D1-D4, 2026-11-18): /promote needs the 13 minimums in promotion.py, two taps; /rollback_model always; the pointer file is the single commit point, applied by the cycle thread; open trades keep their own plan.
- H3 import_model: a bundle/bucket model is only loaded after a smoke-predict; the champion stays if anything fails (A9 spot import).
- J1 Monthly job (trainer service, T1.5): runs only day 2 UTC 03:00-06:00, once a month (marker written after a FINISHED run); all-or-nothing; latest.json is written LAST (single commit point); never imports bot/execution/telegram; bucket credentials write-only on the trainer. Pushes to master redeploy the trainer: avoid the window.

## 10. Process rules that protect the above
SL never removed/widened; risk settings never changed without Ahmed; no secrets in chat/code/logs; HIGH tier = flag default off + G2 fingerprints unchanged at defaults + safety review (CLAUDE.md, ROADMAP 0.8a, CI policy 2026-11-24).
