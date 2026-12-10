# QA issue list, 2026-12-09 (audit of master ab83e3a), with the status of every item
Sources: **A** = Lane A reviewers (money path, owner gate, fetch/broadcast), **B** = Lane B (trainer/brain/research), **Q** = Lane Q (live-path audit, no-lookahead review).
Ahmed approved fixing everything in ONE train (HIGH tier: flags where behaviour changes, safety review, one full matrix). Fix branch for Lane A: `rm/A57-qa-fixes`. Lane B items are on its own branch and merged into the same train.
Status words: FIXED (code + test on the branch), FIXED-FLAG (behaviour change behind a flag that defaults OFF; G2 fingerprints unchanged at defaults), DOC (documentation only), LANE-B (Lane B's branch), RECORDED (decided later, written in `docs/AUTOPILOT.md`), OPEN-LIVE (needs Ahmed or live data).
Lane Q: re-audit against the "Check" column.

## Lane A / B list (numbered as sent to Ahmed)
| # | Sev | Src | File | Status | Check (what proves it) |
|---|---|---|---|---|---|
| 1 | HIGH | B | `monthly_job.py` `_brain_auto`, `brain.py` freeze | LANE-B | 2026-12 runs only the by-hand Q-010 month; auto 5b waived until 2027-01-04; ids numbered after the highest existing `A-{month}-NN`; auto path refuses a month that has `month.json` in the repo |
| 2 | MED | A | `bot.py` `dispatch_update`, `commands()` | FIXED | `tests/test_owner_gate.py`: every command and button, non-owner in the owner chat / own chat, owner in a group, no sender = no handler call; owner id must be a positive integer |
| 3 | MED | A | `risk_controls.py` `worst_case_text` | FIXED | ceilings stay 1.00 % and 10 trades (Ahmed); the second confirm and the applied message state the all-SLs-at-once worst case and the daily limit in % of balance and $ (`tests/test_risk_controls.py`) |
| 4 | MED | A | `needs_notice.py`, `bot.py` hook | FIXED | `maybe_send_async` daemon thread, single flight, backoff 1 h / 2 h / 4 h ... max 24 h (`tests/test_needs_notice.py`) |
| 5 | MED | B | `monthly_job.py` `brain_cfg` | LANE-B | Ahmed decides: pinned end date vs cross-month look count; only the sealed forward holdout (about 2027-04) counts as evidence |
| 6 | MED | B | Q-003, Q-012 | LANE-B | waived from the QA window (Ahmed's decision pending / Lane B recommends waive); both stay QUEUED |
| 7 | MED | B | `docs/RAILWAY_SETTINGS.md` | DOC (done by Lane A to avoid a conflict) | cron `20 3 2,3,4,5 * *` in every place; days 4 and 5 explained |
| 8 | MED | B | `monthly_job.py` 5a text | LANE-B | 5a passes on "DRY RUN OK" or "unpublished_worse" with a clean log |
| 9 | LOW-MED | A | `needs_notice.py` | FIXED | in-memory `_SENT`; a corrupt state file = already sent; failed save never re-sends in the process |
| 10 | LOW | A | `bot.py` `handle_callback` | FIXED | fails closed with an empty owner id (`test_handle_callback_itself_fails_closed_without_owner`) |
| 11 | LOW | A | `bot.py` `_is_forwarded` | FIXED | forwarded messages ignored (`test_forwarded_messages_are_ignored`) |
| 12 | LOW | A | `tests/` | FIXED | the table-driven non-owner test (#2) |
| 13 | LOW | A | `trades.py` `sizing`, `account_sync.py`, `execution.py` | FIXED | `sizing` returns `risk_pct`; execution stores `risk_pct_sized`; `capture_entry_context` keeps it (`tests/test_qa_fixes_a.py`) |
| 14 | LOW | A | `tests/test_risk_controls.py` | FIXED | `telegram.send` mocked in the fixture |
| 15 | LOW | A | `risk_controls.py` `_disable_stale_file` | FIXED | flag off at startup renames the override file to `.disabled`; switching on later does not bring it back |
| 16 | LOW | A | `trades.py` card | FIXED | the card shows `min(LEVERAGE, max_lev)` with the margin/liquidation of that leverage; `sizing()` itself unchanged for the engine |
| 17 | LOW | A | `status_export.py`, `dashboard/functions/api/status.js` | FIXED | snapshot carries `interval_s`; stale after max(5 min, 2 x interval); fixed export cadence; comment fixed (`dashboard/tests/function.test.mjs`) |
| 18 | LOW | A | `broadcast.py` | FIXED | a hit/SL flag of a queued message is written to disk only after the send was attempted (`_persisted_view`); at-most-once per attempt, documented in the code |
| 19 | LOW | A | `reconciler.py`, `weekly_summary.py` | FIXED | saved summary older than 26 h is not current; the weekly summary uses `last_summary()` (`tests/test_qa_fixes_b.py`) |
| 20 | LOW | A | `config.py` | FIXED | `FETCH_FEED_SECOND` clamped 45-170, junk falls back; `DRIFT_REF_*` junk or non-finite = None |
| 21 | LOW | A | `status_export.py` | FIXED | `MAX_SL_SYMBOLS` 20 (above the 10-trade ceiling) |
| 22 | LOW | B | `monthly_job.py` | LANE-B | day-5 page worded "still no completed month after the day-4 failure" |
| 23 | LOW | B | `monthly_job.py` `deadman_test` | LANE-B | prints "NOT SENT" when the research chat is not configured |
| 24 | LOW | B | `futarchive.py` | LANE-B | re-hash on read, stop on a bad checksum, per-symbol coverage table |
| 25 | LOW | B | `.gitattributes` | LANE-B | `-text` rules for `research/autopilot/**` |

## Lane Q list
| # | Sev | Item | Status | Check |
|---|---|---|---|---|
| Q1 | HIGH | An SL cancelled/expired outside the bot is caught in seconds | FIXED-FLAG `SL_ALGO_SWEEP, SL_ALGO_STREAM` | `tests/test_sl_algo_watch.py`: ALGO_UPDATE CANCELED/EXPIRED on our `-SL` id sets `sl_missing` and the 10 s watchdog restores it; a 60 s `open_algo_orders` existence sweep per open live position (a failed read changes nothing); a stream event inside the debounce window is delayed (one trailing reconcile), not dropped; flag off = old behaviour. **The ALGO_UPDATE field names (`o.caid`, `o.X`, `o.s`) follow Binance's documented payload and are not yet proven against a live event: verify with the first real event after the flag is on** |
| Q2 | MED | `/stop_all` reported closes that failed | FIXED | `tests/test_stop_all_reports.py`: plain and extended return only real closes, failures listed, `close_reason` only on success; the Telegram text no longer says "no open positions" when a close failed |
| Q3 | MED | Margin cap used `LEVERAGE`, not the real leverage | FIXED-FLAG `MARGIN_CAP_REAL_LEVERAGE` | `tests/test_b_review2.py::test_q3_*` |
| Q4 | MED | Risk ceiling combination | same as #3 | see #3 |
| Q5 | MED | Manual switch to CONFIRM/AUTO bypassed the safety gates | FIXED-FLAG `MODE_SWITCH_SAFETY_GATES` | `tests/test_mode.py::test_q5_*` |
| Q6 | LOW | `docs/RAILWAY_SETTINGS.md` out of date | DOC | cron and the Variables table of 12-09 |
| Q7 | LOW | many commands relied on the chat check, not the sender check (`bot.py` 3812-3818, 2595-2598) | FIXED | same as #2 (`dispatch_update`, `tests/test_owner_gate.py`) |
| Q8 | MED | One live reconcile at startup before the SL watchdog | FIXED-FLAG `STARTUP_LIVE_RECONCILE` | `tests/test_qa_fixes_c.py` |
| Q9 | LOW | Sizing display note | DOC | `docs/RAILWAY_SETTINGS.md` "Sizing display" paragraph + #16 |

## Lane Q no-lookahead review (clean, L1-L6 all LOW)
| # | Item | Status |
|---|---|---|
| L1 | count of coins dropped for NaN features (from the drift counters) | RECORDED: measured at the 2027-01-02 refit and decided then (`docs/AUTOPILOT.md`, `docs/calendar.csv`) |
| L2 | `windowed_2500` parity from the next refit | RECORDED: same |
| L3 | LOW: the trainer uses rows from coins 300-1000 bars after listing (`features.py:410` blanks only the first 300), but live needs `MIN_BARS=1000` (`bot.py:1985`), so those rows are trained on but never scored live | LANE-B: a pre-registered brain-queue idea (a recipe change); report-only until then |
| L4 | fut1 is retired | LANE-B (note) |
| L5 | `HIT_TP1/2/3` shown as if out of sample | FIXED: the card labels them and the plan statistics "داخل العينة" (in-sample) (`tests/test_qa_fixes_a.py`) |
| L6 | LOW, info: `rmodel_research.forward_targets` counts only coins that still have a bar 48 h later; `pit_universe.member_masks` removes each dead coin's last real bar from entry; both negligible | NO ACTION |

## Checks not run in the audit (need Ahmed or live data)
QA_PLAN sections 13 (risk drill on live), 15 (`/export_trades` file for the sizing proof), 16-18 (log lines + `/weight`), 20 (live vs champion exports), and `/flags` vs `docs/AUTOPILOT.md` 5b. Section 14 (second account) is replaced by the non-owner tests of #2.

## New flags in this train (all default OFF)
`SL_ALGO_SWEEP, SL_ALGO_STREAM`, `MARGIN_CAP_REAL_LEVERAGE`, `MODE_SWITCH_SAFETY_GATES`, `STARTUP_LIVE_RECONCILE`. Rollout plan for `SL_ALGO_SWEEP, SL_ALGO_STREAM` (Lane Q): after the push, test it on testnet first (cancel a testnet SL by hand and watch the restore), then on live. Items without a flag only tighten a gate, fix a report, or change text/display (#2, #4, #9-#21, Q2, L5); the safety review checks that claim.

## Safety review of the fix train (Lane A reviewer, rm/A57-qa-fixes): no blockers; findings and what was done
| # | Sev | Finding | Status |
|---|---|---|---|
| R1 | MED | a negative `TELEGRAM_CHAT_ID` (a group) makes `dispatch_update` drop every command, including `/stop_all` | FIXED: one Telegram alert at startup says so; Ahmed confirmed the Railway value is his private chat (positive id) |
| R2 | MED | `_on_algo_update` took `trades.LOCK` on the websocket thread | FIXED: `acquire(timeout=1)`, a bool assignment is safe without the lock |
| R3 | MED | the existence sweep ran before the restore loop with no cap | FIXED: runs after the restore loop, at most 10 reads per sweep |
| R4 | MED | `STARTUP_LIVE_RECONCILE` ran on the main thread, unbounded | FIXED: runs in a thread, startup waits at most 30 s |
| R5 | LOW | `_on_algo_update` docstring promised a check the code does not do | FIXED: docstring says what really happens |
| R6 | LOW | `/ALGO_UPDATE` in the `events=` filter not proven against Binance | OPEN-LIVE: log shows the first real event after `SL_ALGO_SWEEP, SL_ALGO_STREAM` is on; test on testnet first |
| R7 | LOW | the flag-off startup renames an existing override file | ACCEPTED (QA #15, deliberate) |
| R8 | LOW | `worst_case_text` could raise inside the confirmation | FIXED: wrapped, falls back to an empty text |

## Update 2026-12-09 (Lane Q re-audit): SL_ALGO_WATCH split (branch rm/A58-algo-split)
`SL_ALGO_WATCH` is replaced by two flags, both default off: `SL_ALGO_SWEEP` (REST only: the 60 s open-algo existence check; switch on first) and `SL_ALGO_STREAM` (the ALGO_UPDATE subscription + delayed-not-dropped debounce). If the stream with the ALGO_UPDATE filter fails to open (or closes within 10 s) twice in a row, that engine's stream goes back to the old subscription by itself until the next restart and ONE Telegram alert is sent, so a wrong filter name can never take the fills stream down (tests: `tests/test_sl_algo_watch.py`).

## Q1 CLOSED (2026-12-10, Ahmed)
Testnet cancel test: the AAVEUSDT Stop Market was cancelled by hand on testnet at 06:13 UTC. Log: `ALGO_UPDATE CANCELED` marked it missing 06:13:41.7, `restoring immediately` 06:13:46.8, re-placed under a fresh id 06:13:47.5; Ahmed saw the new Stop Market on testnet. So `SL_ALGO_STREAM` (event names, filter) and the watchdog restore are proven on testnet; this also closes R6. The 60 s sweep (`SL_ALGO_SWEEP`) did not take part in this test (the stream was first); it has flagged missing stops live at normal exits. `SL_ALGO_SWEEP` and `SL_ALGO_STREAM` are ON live since 2026-12-09.
