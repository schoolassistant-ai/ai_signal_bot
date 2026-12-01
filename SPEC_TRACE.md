# SPEC_TRACE.md - SPEC item -> proving test(s)

Generated 2026-12-01 for Phase 0. **Method (honest limits):** each SPEC item was matched to tests by test-function NAME and, for the suspicious ones, by KEYWORD in the test files (e.g. the status string). A name match means "a test in that file looks related", NOT "this test proves the rule": the final pass (reading each test) is the next step and is not done. Counts are test functions that matched. Status: COVERED = a test clearly aimed at the rule exists; PARTIAL/THIN = something exists but a stated part is unproven; **GAP = no test found**; NEW = added by review part 1.

| ID | Rule | Status | Tests (file: count of name matches) / note |
|---|---|---|---|
| S1 | Sizing: qty = balance*RISK_PCT/100 / |anchored entry - SL|, rounded DOWN to step | COVERED? | test_a9_spot_import.py: 1, test_account_sync.py: 3, test_backup.py: 3, test_challenger_pack.py: 1, test_cheap_gate.py: 1, test_entry_race.py: 1  (name match only - needs a read-through) |
| S2 | Sizing balance = live wallet balance (fallback env) | COVERED? | test_a8_equity_isolated.py: 1, test_account_sync.py: 5, test_binance_account.py: 2, test_dead_id.py: 1, test_entry_race.py: 1, test_execution.py: 7  (name match only - needs a read-through) |
| S3 | Notional cap MAX_NOTIONAL_PER_TRADE | GAP | no test asserts status skipped_notional_cap (MAX_NOTIONAL_PER_TRADE only appears as a setup value in test_execution/test_entry_race/...) |
| S4 | Total margin cap MAX_TOTAL_MARGIN | GAP | no test asserts status skipped_margin_cap |
| S5 | Min-notional skip (exchange MIN_NOTIONAL) | COVERED? | test_execution.py: 3, test_futures_scaling.py: 1, test_live_entry_fail_closed.py: 2, test_production_bugs.py: 1, test_same_dir_half_size.py: 1  (name match only - needs a read-through) |
| S6 | Leverage = min(LEVERAGE, SL-safe cap, bracket cap); ISOLATED margin | COVERED? | test_a15_broadcast.py: 1, test_a7_branch2b.py: 1, test_a8_equity_isolated.py: 3, test_binance_execution.py: 1, test_journal.py: 1, test_sizing.py: 2  (name match only - needs a read-through) |
| S7 | Same-direction half size (c2), live off / testnet on | COVERED? | test_account_sync.py: 1, test_conc_research.py: 3, test_exit_plans.py: 1, test_exit_plans_execution.py: 1, test_exit_research.py: 3, test_futfeed.py: 1  (name match only - needs a read-through) |
| S8 | MAX_OPEN_LIVE hard cap (bot+manual) | COVERED? | test_live_risk_limits.py: 4, test_max_open.py: 6, test_same_dir_half_size.py: 1, test_shadow_bot_hook.py: 1, test_shadow_futures.py: 1, test_user_layer.py: 2  (name match only - needs a read-through) |
| E1 | Entry: price moved > ENTRY_PRICE_MOVE_SKIP_R against -> skip | THIN | only tests/test_live_confirm_auto.py mentions skipped_price_move; no test of the 0.3R boundary or the favourable-move side (see B4) |
| E2 | Entry: manual position on the symbol -> skip | COVERED? | test_a1_safety.py: 1, test_account_sync.py: 2, test_flat_check.py: 1, test_live_risk_limits.py: 5, test_max_open.py: 2, test_telegram_output.py: 1  (name match only - needs a read-through) |
| E3 | Entry: existing position not owned by this signal -> refuse to adopt | COVERED? | test_a1_safety.py: 1, test_atomic_save.py: 1, test_dead_id.py: 2, test_entry_race.py: 1, test_execution.py: 5, test_purge_calib.py: 2  (name match only - needs a read-through) |
| E4 | Entry: in-flight bot entry order -> skip duplicate | COVERED? | test_a1_safety.py: 1, test_binance_live_execution.py: 1, test_challenger_pack.py: 1, test_duplicate_order_safety.py: 2, test_entry_race.py: 6, test_execution.py: 4  (name match only - needs a read-through) |
| E5 | Entry: flagged symbol (delisting/monitoring) -> skip | COVERED? | test_a15_broadcast.py: 1, test_a5_entry_journal.py: 1, test_announce_once.py: 1, test_announcements.py: 4, test_execution.py: 1, test_flat_check.py: 1  (name match only - needs a read-through) |
| E6 | Entry: not TRADING -> skip | COVERED? | test_binance_execution.py: 3, test_binance_live_execution.py: 3, test_execution.py: 2, test_live_entry_fail_closed.py: 2  (name match only - needs a read-through) |
| E7 | Entry fail-closed (LIVE_ENTRY_FAIL_CLOSED): exchange info (TRADING, MIN_NOTIONAL) | COVERED? | test_live_entry_fail_closed.py: 4  (name match only - needs a read-through) |
| E8 | Entry fail-closed: position_risk / open_orders / margin reads (B2,B5) | NEW | tests/test_b_review1.py (part 1) |
| E9 | Idempotent entry (client id -E), unconfirmed entry stays entering | COVERED? | test_commissions.py: 1, test_execution.py: 1, test_exit_plans.py: 1, test_live_risk_limits.py: 2, test_migrate_predictions_csv.py: 1, test_shadow_futures.py: 1  (name match only - needs a read-through) |
| L1 | SL placed after fill; SL = STOP_MARKET closePosition; never removed/widened | COVERED? | test_a15_broadcast.py: 1, test_a1_safety.py: 3, test_b_review1.py: 5, test_binance_execution.py: 1, test_dead_id.py: 4, test_duplicate_order_safety.py: 1  (name match only - needs a read-through) |
| L2 | SL restore: bounded attempts + deadline -> forced market close | COVERED? | test_attr_dump.py: 1, test_backup.py: 1, test_commissions.py: 2, test_entry_race.py: 2, test_execution.py: 15, test_fetch_window.py: 2  (name match only - needs a read-through) |
| L3 | Dead SL/TP id -> fresh id once (CANCELED/EXPIRED/REJECTED) | COVERED? | test_a1_panic_reconcile_deadlock.py: 1, test_b_review1.py: 1, test_commissions.py: 2, test_dead_id.py: 7, test_entry_race.py: 3, test_execution.py: 7  (name match only - needs a read-through) |
| L4 | Fired SL algo status (TRIGGERING/TRIGGERED/FINISHED) with open position -> re-place (B1) | NEW | tests/test_b_review1.py (part 1) |
| L5 | SL -2021 (already passed) -> close at market | COVERED? | test_execution.py: 1, test_sl_never_cancelled.py: 1  (name match only - needs a read-through) |
| X1 | Exit plan CURRENT legs (TP2 50% / TP3 50%) and TP leg placement | COVERED? | test_a14_target_names.py: 1, test_a15_broadcast.py: 1, test_entry_race.py: 1, test_execution.py: 2, test_exit_plans.py: 4, test_exit_plans_execution.py: 8  (name match only - needs a read-through) |
| X2 | Close = close -> verify flat -> cancel leftovers (never cancel SL under open position) | COVERED | tests/test_sl_never_cancelled.py (26 tests), test_a1_safety.py, test_live_stream_dust.py use _close_flat_then_cancel |
| X3 | Bot-layer SL/TP3 event closes the real position (fallback) | COVERED? | test_bot_event_dispatch.py: 2  (name match only - needs a read-through) |
| X4 | 48 h forced exit + overdue retry | COVERED? | test_a11_msg_fixes.py: 2, test_a7_branch2b.py: 2, test_auto_messages.py: 2, test_bot_event_dispatch.py: 1, test_duplicate_order_safety.py: 1, test_execution.py: 6  (name match only - needs a read-through) |
| X5 | Dust sweep / finalize double-flat | COVERED? | test_a2_small.py: 1, test_auto_messages.py: 1  (name match only - needs a read-through) |
| X6 | /close on a live signal: refuse (default) / confirm button; manual-close pricing | COVERED? | test_a12_manual_close_scale.py: 3, test_a1_safety.py: 1, test_account_sync.py: 1, test_commissions.py: 1, test_user_layer.py: 4  (name match only - needs a read-through) |
| X7 | Orphan / untracked position recovery at startup | COVERED? | test_bot_event_dispatch.py: 3, test_entry_race.py: 2, test_execution.py: 8, test_persistence.py: 1, test_registry.py: 1, test_robustness.py: 1  (name match only - needs a read-through) |
| D1 | Daily loss limit: closed live trades R sum >= DAILY_LOSS_LIMIT_R blocks new entries until 00:00 UTC | COVERED? | test_a7_branch2b.py: 2, test_live_risk_limits.py: 4, test_mode_resume.py: 1  (name match only - needs a read-through) |
| D2 | Daily limit auto-resume at 00:00 UTC (all gates re-run) | COVERED | tests/test_a7_branch2b.py, tests/test_mode_resume.py (pending_daily_resume) |
| Q1 | Equity stop: equity < baseline*(1-EQUITY_STOP_PCT) -> force MANUAL | COVERED? | test_a8_equity_isolated.py: 1, test_backup.py: 1, test_live_risk_limits.py: 6, test_mode_resume.py: 1  (name match only - needs a read-through) |
| Q2 | Equity stop isolated=on uses lower of the two equity figures | COVERED? | test_a15_broadcast.py: 1, test_a7_branch2b.py: 1, test_a8_equity_isolated.py: 3, test_spot_report.py: 1  (name match only - needs a read-through) |
| Q3 | Baseline: auto snapshot on first CONFIRM/AUTO, /reset_baseline, transfer adjustment, LIVE_START_EQUITY override | COVERED? | test_a8_equity_isolated.py: 1, test_cheap_gate.py: 1, test_conc_research.py: 1, test_exit_research.py: 2, test_live_risk_limits.py: 19, test_macro_research.py: 1  (name match only - needs a read-through) |
| Q4 | Rolling avg R over last N closed live trades < threshold -> force MANUAL | COVERED? | test_live_risk_limits.py: 2, test_mode_resume.py: 1, test_spot_report.py: 1  (name match only - needs a read-through) |
| Q5 | Balance fetch failure: skipped stop, counted, alert at N (B3) | NEW | tests/test_b_review1.py (part 1) |
| M1 | Modes MANUAL/CONFIRM/AUTO; force-MANUAL applies once per transition | COVERED? | test_a13_spotfeed_diag.py: 2, test_a2_ux.py: 1, test_a7_branch2b.py: 8, test_a8_equity_isolated.py: 1, test_a9_spot_import.py: 1, test_account_sync.py: 2  (name match only - needs a read-through) |
| M2 | Planned restart resumes mode (marker window, kill switch) | COVERED? | test_a7_branch2b.py: 3, test_account_sync.py: 1, test_announce_once.py: 1, test_auto_messages.py: 1, test_failure_injection.py: 1, test_futfeed_coverage.py: 1  (name match only - needs a read-through) |
| M3 | Single-instance lock; state loaded after lock | COVERED | tests/test_instance_lock.py, tests/test_state_load_after_lock.py |
| M4 | /stop_all: MANUAL first, close bot positions, cancel bot orders, never manual positions | COVERED? | test_a1_panic_reconcile_deadlock.py: 1, test_a1_safety.py: 2, test_execution.py: 3, test_mode.py: 3, test_panic_not_behind_lock.py: 6, test_sl_never_cancelled.py: 1  (name match only - needs a read-through) |
| M5 | SL watchdog tick (10 s) independent of hourly cycle | COVERED? | test_execution.py: 3, test_flat_check.py: 1, test_graceful_shutdown.py: 1, test_health.py: 1, test_sl_never_cancelled.py: 1, test_unconfirmed_entry.py: 2  (name match only - needs a read-through) |
| W1 | External watchdog (A3): read-only, every position has a stop, loops alive | COVERED | tests/test_watchdog.py (25 tests) |
| T1 | Telegram: quiet (no sound) vs loud routing | THIN | tests/test_a2_ux.py only: no test per message CATEGORY (which alert is loud, which routine one is quiet) |
| T2 | Telegram: one close message per close (announce-once marker) | COVERED? | test_a10_close_message.py: 3, test_a14_target_names.py: 1, test_a2_ux.py: 1, test_announce_once.py: 2, test_auto_messages.py: 1, test_binance_live_execution.py: 1  (name match only - needs a read-through) |
| T3 | Telegram: owner chat only for commands; secrets never in output | COVERED? | test_a10_close_message.py: 1, test_a15_broadcast.py: 1, test_a1_safety.py: 1, test_a9_spot_import.py: 1, test_backup.py: 17, test_backup_registry.py: 1  (name match only - needs a read-through) |
| T4 | Telegram: Arabic strings / message formats | COVERED? | test_a10_close_message.py: 6, test_a11_msg_fixes.py: 2, test_a13_spotfeed_diag.py: 1, test_a14_target_names.py: 1, test_a15_broadcast.py: 3, test_a1_safety.py: 3  (name match only - needs a read-through) |
| B1 | Broadcast: only signal market fields (allow-list), 3 message kinds, disclaimer first on SL | COVERED | tests/test_a15_broadcast.py: card fields, no account data, view-only, three message types, disclaimer first and once |
| B2 | Broadcast: isolated (own queue/thread, failures never reach trading, token never logged) | COVERED | tests/test_a15_broadcast.py: failures isolated + class-only + no credential, full queue drops oldest, hooks swallow errors, no command handler/updates, A16 reason log |
| H1 | Shadow books: no telegram/execution import, no live state write | COVERED | tests/test_shadow.py, test_shadow_bot_hook.py, test_shadow_futures.py |
| H2 | Promotion /promote minimums, two taps, rollback, restart-safe pointer | COVERED? | test_challenger_pack.py: 1, test_promotion.py: 12, test_spotfeed.py: 1, test_spotfeed_unicode_warmup.py: 2  (name match only - needs a read-through) |
| H3 | import_model (bundle/bucket model import) | PARTIAL | tests/test_a9_spot_import.py, test_challenger_pack.py; failure -> champion unchanged to be confirmed |
| J1 | Monthly job interface: schedule window, all-or-nothing, latest.json last, no bot imports | PARTIAL | tests/test_monthly_schedule.py, test_monthly_job*.py; latest.json-last ordering is checked in test_monthly_job.py - no test that the bot never imports it / trainer credentials are write-only |
| R1 | Persistence: atomic save, save race, journal repair | COVERED? | test_a7_branch2b.py: 2, test_futfeed.py: 1, test_health.py: 1, test_journal.py: 2, test_promotion.py: 3, test_registry.py: 1  (name match only - needs a read-through) |

## Rules the SPEC states that have no row above yet (all GAP: nothing in the repo checks them)
- RISK-REAL: realised risk of a closed live trade ~ RISK_PCT x balance (the real_risk_usd field exists; no test or monitor compares it with the cap). Related to B4.
- NO-ORPHAN/NO-DUP: no duplicate or orphan exchange orders in production (the /orders report lists them, but nothing alerts automatically).
- BASELINE-PATHS: the baseline changes only through auto-snapshot, /reset_baseline, transfer adjustment (tests exist for each path; none asserts that NO OTHER code path writes live_equity_baseline).
- DAILY-WORST-CASE: D1 counts closed trades only (documented in SPEC D1; no test pins "open risk is not counted").
- BROADCAST-ALLOWLIST: covered by test_a15_broadcast.py for the current fields; no test fails if a NEW field is added to `_view`.

## Gap list (send to Ahmed BEFORE writing any test, as asked)

1. **S3** Notional cap MAX_NOTIONAL_PER_TRADE - no test asserts status skipped_notional_cap (MAX_NOTIONAL_PER_TRADE only appears as a setup value in test_execution/test_entry_race/...)
1. **S4** Total margin cap MAX_TOTAL_MARGIN - no test asserts status skipped_margin_cap

Thin / partial (tests exist, part of the rule unproven):
- **E1** Entry: price moved > ENTRY_PRICE_MOVE_SKIP_R against -> skip - only tests/test_live_confirm_auto.py mentions skipped_price_move; no test of the 0.3R boundary or the favourable-move side (see B4)
- **T1** Telegram: quiet (no sound) vs loud routing - tests/test_a2_ux.py only: no test per message CATEGORY (which alert is loud, which routine one is quiet)
- **H3** import_model (bundle/bucket model import) - tests/test_a9_spot_import.py, test_challenger_pack.py; failure -> champion unchanged to be confirmed
- **J1** Monthly job interface: schedule window, all-or-nothing, latest.json last, no bot imports - tests/test_monthly_schedule.py, test_monthly_job*.py; latest.json-last ordering is checked in test_monthly_job.py - no test that the bot never imports it / trainer credentials are write-only

## Independent review part 1 (branch rm/A17-review-part1) - fixes and status

| # | Severity | Finding | Fix | Status |
|---|---|---|---|---|
| B1 | MEDIUM-HIGH | `_ensure_sl` calls an SL "present" unless its status is CANCELED/CANCELLED/EXPIRED/REJECTED. Binance algo statuses (ALGO_UPDATE docs): NEW, CANCELED, TRIGGERING, TRIGGERED, FINISHED, REJECTED, EXPIRED. A fired-but-failed SL (TRIGGERING/TRIGGERED/FINISHED) with the position still open stays "present" and is never re-placed. VERIFIED from the docs; the REST pages list no enum and I could not test a real order, so what the REST query returns for a fired SL with a rejected market leg is NOT verified on the exchange | New flag SL_ALGO_STATUS_STRICT (default OFF): fired status + position open -> treated as dead -> fresh id (existing T0.4d path); position unreadable -> `unknown` (sl_missing, watchdog keeps looking); flat -> unchanged. Tests: 12 (test_b_review1.py) | BUILT, flag off, needs HIGH-tier gate (G2 at defaults unchanged) + safety review. Open question for Ahmed: re-place vs close at market (re-place chosen: it keeps the position protected without taking a loss) |
| B2 | MEDIUM | LIVE_ENTRY_FAIL_CLOSED did not cover position_risk and open_orders pre-entry reads | Under the flag, live only: an unreadable read skips the entry (`skipped_exchange_info`, existing alert). Existing A4 test fixture now serves those two reads. Tests: 5 | BUILT (flag = existing, off) |
| B3 | MEDIUM | live_risk_check swallowed a failed balance fetch (equity stop silently skipped) | `live_risk_check_cycle` (hourly call only) counts consecutive failures; ONE loud Telegram alert at BALANCE_FAIL_ALERT_N=3; success resets. Alert-only, not flagged (no order path). Blocking new entries meanwhile NOT done - proposal in SPEC Q5 | BUILT (alert); blocking = DECISION for Ahmed |
| B4 | LOW | Sizing from the anchored entry, not price_now: a favourable move before entry is unbounded, real risk can exceed RISK_PCT | NOT built (HIGH, sizing). Proposal A: symmetric skip if moved_r > +ENTRY_PRICE_MOVE_SKIP_R (simple, skips good trades). Proposal B: re-size on price_now (stop distance |price_now - SL|) - exact risk, but changes qty on every entry; both behind a flag, default off. I recommend B only after RISK-REAL monitoring shows how large the excess actually is | PROPOSED |
| B5 | LOW | `_current_total_margin` failure -> "proceeding without the cap" | Under LIVE_ENTRY_FAIL_CLOSED live skips. Test: 1 | BUILT |
| B6 | LOW | DAILY_LOSS_LIMIT_R counts closed trades only | Documented in SPEC D1; optional "closed + open risk <= 3R" = Ahmed's later choice | DOCUMENTED |

Verification so far: tests/test_b_review1.py 20 tests pass; test_dead_id, test_entry_race, test_live_entry_fail_closed, test_live_risk_limits, test_execution, test_mode_resume, test_promotion, test_msg_batch pass. NOT run: the local cheap gate (only ~1.2 GB free, floor 2.5 GB) and GitHub G2 / full matrix. The new flag SL_ALGO_STATUS_STRICT is deliberately not in config.FEATURE_FLAGS yet (it would change the /flags text pinned by test_msg_batch).

