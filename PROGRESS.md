# PROGRESS — Smart Bot roadmap

Rules: update after every task and every batch. One section per task. Newest notes at the bottom of each
section. Never delete history. If interrupted, write "RESUME FROM:" with the exact next step.

## Status board
| Task | Title | Status | Branch | Last update |
|---|---|---|---|---|
| T0.1 | Verification tooling | DONE (Ahmed approved 2026-11-10) | rm/T0.1-verify-tooling | 2026-11-11 |
| T0.1b | Stress-sim SL gap (ADAUSDT-2026100100): watchdog in sim, root cause, fix | DONE (Ahmed accepted 2026-11-11) | rm/T0.1b-stress-sl-gap | 2026-11-11 |
| T0.1c | Journal findings 1-4 (safe phantom-zero repair etc.) | DONE (final head 9c4066d; guard tests 23 pass; safety review clean) | rm/T0.1c-journal-safe-repair (from T0.1b) | 2026-11-11 |
| T0.2 | Mode survives planned restarts | DONE (pushed to master, verified on Railway 2026-11-11: bot came back in AUTO after a planned restart; kill switch default ON accepted) | rm/T0.2-mode-survives-restart (from origin/master 9c4066d) | 2026-11-11 |
| T0.2c | Load state AFTER the instance lock (follow-up (c)) | DONE (awaiting Ahmed push) | rm/T0.2c-load-state-after-lock (from origin/master 5d3448c) | 2026-11-11 |
| T0.3 | Daily backups via Telegram (BACKUP_CHAT_ID) + /restore | DONE (pushed to master; verified on Railway 2026-11-12: daily backups arrive in the backup group; /restore stays OFF behind RESTORE_VIA_TELEGRAM) | rm/T0.3-backups (from origin/master 71c7271) | 2026-11-12 |
| T0.3c | /status PnL fallback for a live position missing from account-wide positionRisk | DONE (pushed to master; deployed on Railway 2026-11-12) | rm/T0.3c-status-pnl-fix (from origin/master b7142c9) | 2026-11-12 |
| T0.4 | Health line + real cost logging + resource baseline | DONE (awaiting Ahmed push) | rm/T0.4-health-costs (from origin/master 7d68303) | 2026-11-12 |
| T0.4c | Entry/recovery race + -4116 handling | DONE (awaiting Ahmed push) | rm/T0.4c-entry-race (from origin/master 2335769) | 2026-11-12 |
| T0.4d | Dead-id restore (CANCELED/EXPIRED/REJECTED TP/SL id -> fresh id) + e2e symbol isolation | DONE (awaiting Ahmed push; includes the T0.4e merge) | rm/T0.4d-tp-id-e2e-isolation (e99facc + merge of origin/master dd003e2) | 2026-11-12 |
| T0.4e | Spot 418/429 backoff + bounded fetch + maintenance before fetch + exec_debug fill time | DONE (awaiting Ahmed push) | rm/T0.4e-spot-backoff-decouple (from origin/master e99facc) | 2026-11-12 |
| T0.4f | Degraded cycle (data outage/ban) reports a heartbeat FAIL, not a green ping | DONE (awaiting Ahmed push) | rm/T0.4f-degraded-heartbeat (from origin/master dd003e2) | 2026-11-12 |
| T0.5 | Exchange SL never cancelled while the position is open (close -> verify flat -> cancel); reconcile exclusion; /status anchored SL | DONE (awaiting Ahmed push) | rm/T0.5-sl-never-cancelled-before-flat (from origin/master 0e13cfa) | 2026-11-13 |
| T1.1 | Futures dataset + training pipeline | SMALL MODE DONE + pushed; full mode waits for T1.1b | rm/T1.1-futures-dataset | 2026-11-13 |
| T1.1b | Causal universe + warm-up parity + gap/censor/embargo fixes (small mode only) | DONE (awaiting Ahmed push) | rm/T1.1b-causal-parity (from origin/master 9f4d52d) | 2026-11-13 |
| T1.2 | Model registry + champion/challenger (up to 3 challengers at once) | DONE (pushed to master; SHADOW_ENABLED stays off; calib30 verdict DO NOT ADOPT, keep train_q95) | rm/T1.2-design | 2026-11-15 |
| T1.3 | Futures challenger + /shadow (shows up to 3 challengers) | DONE + running: SHADOW_ENABLED + FUTFEED_ENABLED on Railway; fut1 challenger scored from its own frame (T1.3c-f below) | rm/T1.3-design and the T1.3a-f branches | 2026-11-18 |
| T0.13 | Unconfirmed entry must stay 'entering' (recover/adopt/protect) + orphan alert on ANY untracked non-manual position | DONE (pushed to master 2026-11-16; CI 22/22) | rm/T0.13-unconfirmed-entry | 2026-11-16 |
| T1.3c | futfeed visibility + restart-proof, parallel seeding | DONE (pushed to master) | rm/T1.3c-futfeed-visibility | 2026-11-16 |
| T1.3d | futfeed coverage: resumable REST backfill, status line with subscribed symbols + missing reasons | DONE (pushed to master) | rm/T1.3d-futfeed-coverage | 2026-11-16 |
| T1.3e | Futures shadow frame: frame stats (train_elig/trade_ok), hourly hole healing, liquid-coin coverage gate | DONE (pushed to master; eligibility fixed 162/513) | rm/T1.3e-shadow-frame | 2026-11-17 |
| T1.3f | fut1 book scored when its frame lands (deferred-hour thread, deadline :50), frame-ready margin in the status line | DONE (pushed to master) | rm/T1.3f-fut-deferred | 2026-11-17 |
| T0.12 / T0.12b | Journal PnL missing commissions: window start at the entry order, settling re-fetch, income de-dup fix (exit COMMISSION), `/repair_costs [apply|rows SYM]` | DONE (pushed to master). Ahmed decides when to run `/repair_costs apply` after reading the dry run | rm/T0.12-commissions, rm/T0.12b-exit-commission | 2026-11-17 |
| T2.dup / T2.slip / T2.daily | Announce-once marker (persist before send), exit slippage in R (+ `/health testnet`), daily report: live result first | DONE (pushed as ONE branch) | rm/T2.combined | 2026-11-17 |
| CI | Cheap push gate + full matrix by workflow_dispatch + cancel superseded runs | DONE (pushed to master) | rm/CI-cheaper-push | 2026-11-17 |
| T2.0 / T2.1 (Ahmed's exit research) | Exit-rules research, pre-registered and FROZEN 2026-11-17 (research/RESULTS_T2_0.md, RESULTS_T2_1.md): oracle uplift +0.846/+0.467 R; a1/a2/b1-b6 no evidence, c1 fails, c2 IMPROVEMENT | DONE (pushed to master) | rm/T2.0-exit-research-prereg | 2026-11-17 |
| T2.2c | c2 in live/testnet sizing: SAME_DIR_HALF_SIZE=off|testnet|live|both (NAMING: this is NOT the ROADMAP's T2.2 exit model) | DONE (pushed to master; testnet ON since 2026-11-17, live/both next in stages) | rm/T2.2-same-dir-half-size | 2026-11-17 |
| E1 | Binance announcements watcher: never open a flagged symbol, alerts for open positions, /flags | DONE (pushed to master; ANNOUNCE_WATCHER default ON approved) | rm/E1-announcements | 2026-11-18 |
| T1.4 | Promotion flow | TODO | | |
| T1.5 | Monthly retraining job | TODO | | |
| T1.6 | Research: monthly refit, 4H model | TODO | | |
| T1.7 | Challenger factory (<=3 pre-registered variants/month, multiple-testing-corrected promotion) | TODO (after T1.4) | | |
| T2.0 | Exit potential (research) | DONE (see 'T2.0 / T2.1 (Ahmed's exit research)' above) | rm/T2.0-exit-research-prereg | 2026-11-17 |
| T2.1 | Simple exit rules (research) | DONE: no exit rule beat its baseline; c2 (exposure) passed and shipped as T2.2c | rm/T2.0-exit-research-prereg | 2026-11-17 |
| T2.2 | Exit model (research) | NEEDS DECISION: T2.1 found no simple exit rule with evidence although the oracle uplift is large (+0.846 R CURRENT); building a model on that is Ahmed's call (ROADMAP: it must beat the best simple rule clearly) | | 2026-11-18 |
| T2.3 | Exit shadow in bot | TODO | | |
| T2.4 | SMART exit plan | TODO | | |
| T3.1–T3.5 | Self-awareness | TODO | | |
| T4.1–T4.4 | Strategy by regime | TODO (≈ March 2027) | | |

Queue after E1 (Ahmed 2026-11-18): policies + this board (this change) -> T0.7 -> low-risk message batch -> orphan recovery at startup (follow-up (a) of 2026-11-11).

Status values: TODO · IN PROGRESS · DONE · BLOCKED · NEEDS DECISION

## Baselines (fill in T0.4)
- Hourly cycle on Railway (T0.4, from logs of 6 deployments, 37 cycles, 2026-11-10 11:00 -> 2026-11-11 15:00 UTC): duration p50 24 s, mean 25.1 s, min 20 s, max 35 s (max = cycles that sent a signal); RAM peak: NOT AVAILABLE (never logged) - T0.4 now logs 'peak RSS' per cycle and in the daily health block; fill in after the first deploy day
- Live model: xs1-ref (spot, 64 coins), thr_L 0.1768 / thr_S 0.2402
- Simulation (origin/master df89f46 code, 3%, 2026-11-10, 12m41s): bot-closed 346, testnet opened 282/closed 278/never-finalized 0
  (exec_status: closed 278, error 38, skipped_symbol_occupied 25, skipped_limit 7, open 4), live opened 112/closed 112,
  20 save/reload, 52 faults fired, max s without SL 10, flips 0, max open live 5, phantom 0, realized_R -15.34,
  per-plan bot-closed CURRENT 106 / TP1 89 / TP2 76 / TP3 75. Fingerprint SIGNALS=edaa45aebd8ac58d OUTCOMES=d29b26230b3a1602 (n=352).
  (HANDOFF.md quoted 348-350 on the older trades-plans tip; 346 is the current-master number.)
- Simulation stress 10%: FAILS on origin/master code (see T0.1 evidence) - NOTE: that was the T0.1b invariant false positive; fixed there.
- NEW BASELINE (2026-11-11, harness with independent per-(method, call index) fault streams, origin/master ff7c25c production code, fixtures
  md5 9919d175..., verified identical): 3%: SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353, bot-closed 346, testnet 268/264,
  live 113/113, max s without SL 20, flips 0, phantom 0, 779s. 10%: SIGNALS=39769db1e8ab6cdc OUTCOMES=5aa9f4d819b5f210 n=344, bot-closed 338,
  testnet 147/145, live 109/109, max s without SL 20, flips 0, phantom 0, 684s. The older edaa45aebd8ac58d/d29b26230b3a1602 baseline above is
  from the old shared-RNG harness and is SUPERSEDED (not comparable).

## Decisions log (Ahmed)
| Date | Decision |
|---|---|
| 2026-11-09 | Live AUTO trading started; exit plan TP1; leverage 10x; MAX_OPEN_LIVE 5 |
| 2026-11-10 | Roadmap approved; current bot keeps trading during all work |
| 2026-11-10 | T0.1 approved as is (SIM_FAULT_RATE env + fingerprints OK); ROADMAP.md/PROGRESS.md committed to the branch. Order: T0.1 push -> T0.1b -> T0.1c -> T0.2 -> T0.3 |
| 2026-11-10 | T0.1b: check git history for the Nov 4 SL-watchdog-in-sim work (lost?); targeted per-cycle/per-tick replay of ADAUSDT-2026100100; root cause; deterministic regression test; no grace-window change; 10% stress must pass with watchdog running; report max seconds without SL |
| 2026-11-10 | T0.1c: (1) revert to paper only on a SUCCESSFUL fetch with definitively zero relevant rows, errors/timeouts/429 = retry later; (2) 'paper' upgrades to real if income appears after deadline; (3) 'already checked' marker; (4) batch alerts into one message; tests incl. break-even real trade during a 429 |
| 2026-11-10 | T0.3 backup target = Telegram: daily archive (state, models, journal; no secrets) as a document to a separate private group (BACKUP_CHAT_ID); research data weekly in parts if >45MB; /restore = reply to a backup file, two-step confirm, only TELEGRAM_CHAT_ID, refuse while live positions open, keep pre-restore copy; Ahmed needs instructions to get the group chat ID |
| 2026-11-11 | T0.2 decisions: kill switch RESUME_MODE_AFTER_PLANNED_RESTART default ON (accepted); 600 s marker window OK. T0.1, T0.1b, T0.1c, T0.2 pushed to master and verified on Railway |
| 2026-11-11 | Ahmed changed RISK_PCT from 0.25% to 1.0% (Railway env). Trades before this date were sized at 0.25%; compare results in R, not $ |

## Open follow-ups (need Ahmed's choice)
- AUTO-mode signal-tracking messages (e.g. "reached TP1, hold the full position") are confusing because the live trade uses a different exit plan. Either label them
  clearly as signal tracking (not your live trade), or mute them in AUTO. Needs Ahmed's choice. (logged 2026-11-12)
- Local branch rm/T0.3b-status-pnl-diagnosis was NOT deleted: it is NOT fully contained in master (commit 31ce349, characterization tests of the OLD '?' behaviour, is
  not an ancestor of master and `git cherry` shows it unmerged; the fix commits replaced that test file). Superseded in practice; delete with `git branch -D` if you agree.

- FOLLOW-UP (Ahmed, 2026-11-12): log EXIT slippage on SL/TP fills (fill price vs trigger/limit price, bps) - needed before the Stage 2 exit research (T2.0+). T0.4 logs entry slippage, commission, funding only.
- Branch rm/T0.3b-status-pnl-diagnosis deleted by Ahmed's decision (2026-11-12); the earlier note about it above is resolved.

## Task notes

### T0.1 — Verification tooling
Design (written 2026-11-10 BEFORE coding; branch rm/T0.1-verify-tooling from origin/master df89f46):
- What: 4 project-level files under .claude/ — skills/verify-change/SKILL.md, skills/research-walkforward/SKILL.md,
  agents/safety-reviewer.md, agents/no-lookahead-reviewer.md. No production code (bot/execution/trades/...) is touched.
- Finding 1: .gitignore has `.claude/*` with only settings.json and hooks/ un-ignored, so the new files would be
  silently NOT committed. Fix: add `!.claude/skills` and `!.claude/agents` to .gitignore (tooling only).
- Finding 2 (needs a tiny test-harness change, flagged for Ahmed): the G2 stress rate (10%) currently requires a manual
  2-line edit of tests/test_long_run_simulation.py (HANDOFF.md), and the harness prints no fingerprint although
  ROADMAP G2 requires a "bot-layer signals identical to origin/master (fingerprint compare)". Plan: in that test file
  ONLY, (a) read the fault rate from env SIM_FAULT_RATE (default 0.03 = unchanged behaviour), (b) print two sha256
  fingerprints at the end: SIGNALS (id, side, entry, sl of every bot-layer signal) and OUTCOMES (+ realized_R, exit
  plan). No invariant, grace window or assertion is changed or loosened. The skill then uses env var instead of editing.
- Chunks for G1: derived from the 4-chunk list in AUDIT_V3_REPORT section 6, extended with every test file added since
  (listed by the skill with a completeness check: any tests/test_*.py not in a chunk fails the check), fuzz file split
  into its own two tests run separately.
- Baseline: with the harness change, run the sim on this branch (production code identical to origin/master) and record
  the numbers + fingerprints in Baselines below = the origin/master baseline for G2 comparisons.
- Dry-run (acceptance): run safety-reviewer and no-lookahead-reviewer on the last merged change (git diff 6718a11..df89f46
  approx., commit df89f46) and paste their output here.
- Risks: none to live (no production file touched). Agents are read-only reviewers (tools: Read, Grep, Glob, Bash for
  git diff only). The hook block_model_files only blocks paths containing a `models` dir — not affected.
Pre-registered criteria: (1) all 4 files exist, are tracked by git (git ls-files), frontmatter valid; (2) harness change keeps default behaviour: default-rate sim passes with identical invariants; (3) both reviewers produce ranked file:line findings on the dry-run diff; (4) full suite 0 failures.
Evidence (2026-11-10):
- Files: .claude/skills/verify-change/{SKILL.md,chunks.py}, .claude/skills/research-walkforward/SKILL.md,
  .claude/agents/{safety-reviewer,no-lookahead-reviewer}.md, .gitignore (+!.claude/skills, !.claude/agents),
  tests/test_long_run_simulation.py (SIM_FAULT_RATE env, default 0.03; fingerprint print; no invariant touched).
  No production file changed: `git diff origin/master -- <non-test, non-.claude files>` is empty.
- G1: c1 195 | c2 175 | c3 102 | c4 117 | c5 154 | c6 112 | c7 0 (empty) | fuzz-fast 1 (255s) + fuzz-slow 1 (43s) = 857 passed, 0 failed.
  chunks.py --check: 55 test files, all chunked or explicitly excluded (replay, long_run_simulation, state_machine_fuzz).
- G2 normal 3%: PASS (numbers in Baselines). G2 stress 10%: FAIL. Violation (only one):
  "2026-10-01 03:00:00: ADAUSDT (ADAUSDT-2026100100) exec_status=open with NO live SL algo order for 3 consecutive cycles (grace: 2)".
  Repro: `SIM_FAULT_RATE=0.10 python -m pytest -m replay -s tests/test_long_run_simulation.py -q`. Production code is identical to
  origin/master, so this is not caused by this task; I did NOT loosen the grace window. Root cause NOT yet established
  (the log has no per-cycle timestamps; needs a targeted replay of that signal's life). Per ROADMAP 0.8 -> NEEDS DECISION.
- Dry-run reviewers on df89f46 (last merged change, journal/reporting only):
  no-lookahead-reviewer: NO LEAKS (diff has no feature/label/model code).
  safety-reviewer: NO BLOCKERS, 4 findings in deployed journal.py (NOT fixed here, per 0.8):
   1 HIGH journal.py:~183 _repair_phantom_zero_binance_pnl: a FAILED income fetch returns (None, False) and is treated like
     "confirmed empty" (only `found` is checked) -> a genuine break-even real close can be reverted to 'paper' with its R
     overwritten during a Binance 429/timeout. I verified this in the source. Fix: revert only if pnl is not None and not found.
   2 MEDIUM journal.py:~226 deadline branch marks a real trade 'paper' forever if income posts late (old behaviour kept an estimate).
   3 MEDIUM repair does network + telegram calls under trades.LOCK every hourly cycle for every source='binance' pnl==0.0 record, no cache marker.
   4 LOW one Telegram message per reverted record (spam on bulk revert).
- Process note: I once started the 3% sim with `&` by mistake, killed it within seconds, reran in the foreground. The harness
  auto-moves >600s foreground commands to the background; I waited for the completion notification (no polling).
Open question for T0.3 (ROADMAP asks it here): which off-Railway BACKUP_TARGET do you want (S3/B2/Google Drive/SFTP...)?
DONE 2026-11-10 after Ahmed's decisions A-D. Stress failure -> T0.1b, journal findings -> T0.1c (not part of T0.1).
RESUME FROM: start T0.1b (next session, after Ahmed pushes T0.1).

### T0.1b — Stress-sim SL gap
- Watchdog history: NOT lost. Commit 61cc72d (Nov 4) added the 10s SL-watchdog bursts + 'max seconds without SL' metric; both run in the sim today.
- Per-cycle replay (new env SIM_TRACE_SIGNAL=<id>, diagnostics only): ADAUSDT-2026100100 was open with its SL resting at 00:00; at 01:00 the
  position was already flat (SL fired, algo consumed). position_risk faulted in the 01:00, 02:00 and 03:00 reconciles (fail-safe by design), so
  exec_status stayed 'open' until 04:00 finalized it. exec_sl_missing was False throughout. No exposure ever existed.
- Root cause: test-invariant false positive. The cycle-level 'no SL' check iterated tracked-open signals, not real positions. Stale-but-flat
  is the tracked-vs-real invariant's job (grace 3, not exceeded: streak 3). Production code NOT changed.
- Fix (tests only): sl_gap_candidates() restricts the SL-gap invariant to signals with a really non-zero fake position (testnet + live).
  Grace windows and all other invariants unchanged. Regression: tests/test_sim_sl_invariant.py (4 deterministic tests); added to chunk 5.
- Evidence: 10% stress PASSES (max s without SL 20, flips 0, 111/111 live closed, 0 never finalized). 3% fingerprints identical to baseline
  (SIGNALS edaa45aebd8ac58d, OUTCOMES d29b26230b3a1602), max s without SL 10. chunks.py --check OK.
- Caveat: full G1 chunk run not repeated (only test files changed; new test passes).
RESUME FROM: Ahmed reviews/pushes T0.1b, then T0.1c.

### T0.1c — Journal findings (branch rm/T0.1c-journal-safe-repair, from rm/T0.1b-stress-sl-gap; ship both together)
- Code (journal.py only): repair reverts to paper ONLY when the fetch succeeded with zero rows (pnl is None = failed fetch = leave, retry);
  `<prefix>_zero_checked_at` marker after a successful found-rows fetch (no network every cycle); `_recheck_late_income` upgrades
  'paper'/'estimate_final' to real for LATE_INCOME_RECHECK_HOURS=24 after the deadline (marker `<prefix>_late_check_until`; structural
  mark_paper never rechecked); repair alerts and upgrade alerts are each ONE batched message (telegram.send_long).
- Tests: 8 new in tests/test_journal.py (break-even real trade during 429 via real _real_pnl_window + fake client, failed-fetch no revert,
  batching, deadline->late upgrade, estimate_final upgrade, window expiry/structural paper, exact Arabic strings). Failing-first verified:
  6 of them fail on the T0.1b journal.py.
- Safety-reviewer: no blockers. Open: (1) late upgrade accepts any income row incl. lone FUNDING_FEE (same rule as _resolve); (4) repair
  marks a 0.0 record checked when rows found with NONZERO sum without correcting it (proposed follow-up, outside the 4 asked items);
  (2)(3) low: network+alert under trades.LOCK, duplicate alert after a crash before save.
- Gate so far: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 165 | c6 112 | c7 0 | fuzz 1+1 (all failed=0); guard tests pass.
  G2 3%: all invariants pass but fingerprint SIGNALS=353a678bab65cc93 OUTCOMES=e5d8773d50306900 n=353 (baseline edaa45aebd8ac58d /
  d29b26230b3a1602 n=352), faults 57 vs 52, 771s. G2 10%: invariants pass, SIGNALS=4596ee1e2532367d n=347, max s w/o SL 10, 710s.
  NOT YET EXPLAINED. Hypothesis: FakeExchange._fault draws rng on every income_paginated call; the journal now makes a different number of
  income calls, shifting the fault stream. Needs proof, not assumption.
- Killed: the controlled check (SIM_FAULT_RATE=0, new vs old journal.py in worktree ../t01c_old_wt at a06afac) was stopped by the harness for
  low system memory. Not restarted.
RESUME FROM: when memory is free, run ONE sim at a time: `SIM_FAULT_RATE=0 python -m pytest -m replay -s tests/test_long_run_simulation.py -q`
  on this branch and in ../t01c_old_wt; fingerprints must be equal if the hypothesis holds. Then G4 greps, G7 grep, STOP report. Remove the worktree after.
- T0.1c final (2026-11-11): Ahmed's decisions A1 (lone FUNDING_FEE is not a trade: both _resolve and late upgrade; commission-only counts),
  A4 (nonzero re-check CORRECTS the stored value), A2 (collect under lock on a deep copy -> fetch with no lock -> apply under lock from the
  prefetched results; unfetched window = unknown, never a network call under the lock; alerts sent after the lock), 24h window kept.
  Lock references: execution.py takes trades.LOCK only at _finalize_close (execution.py:1651, short status flip, reached from
  _reconcile_one:1341 only for an already-FLAT position); the SL restore path (_ensure_protective_orders_present/_ensure_sl, sl_watchdog_tick)
  never takes it, so a slow income fetch could never delay restoring an SL.
- Fingerprint investigation: 0% faults, SAME directory, old journal.py+bot.py vs new -> IDENTICAL (SIGNALS=55fee732fe27cf28 OUTCOMES=406db6216355db74
  n=356): the journal change does not alter bot behaviour. The 3% shift was the shared fault RNG (journal makes a different number of
  income_paginated calls). An earlier worktree comparison was INVALID: its tests/fixtures dir did not exist, the cp failed, and the sim
  downloaded fresh Binance data. Fixed by B2 (IndependentFaults) and re-baselined on master; branch == master at 3% and 10% exactly.
- Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 175 | c6 112 | c7 0 | fuzz 1+1, failed=0. G2 3%/10% == master baseline exactly.
  G4 greps: 0 live-write hits, 0 secrets hits. NOT RE-RUN after the last edits: tests/test_execution_guard.py test_telegram_secrets.py
  test_symbol_ownership.py (the command was killed for low memory; they passed before A/B edits). RUN THEM FIRST on resume.
RESUME FROM: python -m pytest tests/test_execution_guard.py tests/test_telegram_secrets.py tests/test_symbol_ownership.py -q (when memory allows).

### Follow-ups logged 2026-11-11 (from the T0.1c safety reviews)
- (a) TESTS: three serve-mode `_NotPrefetched` tests with empty `results` for the repair, late-recheck and plain-pending paths (assert record
  unchanged and client.calls == 0). First commit of the T0.2 branch (tests only).
- (b) SEPARATE TASK, needs its own review: `execution._finalize_close` (execution.py:1651-1662, also account_sync.py:217, bot.py:748) mutates
  the signal and calls journal.resolve_close OUTSIDE trades.LOCK; the hourly journal deep copy under the lock can race it ("dictionary changed
  size", caught by bot.py's except, retried next hour). Pre-existing, not worsened by T0.1c. Do not fix inside another task.

### T0.2 — Mode survives planned restarts (design written 2026-11-11 BEFORE coding)
Existing: import-time `STATE['mode']='MANUAL'` always; `_shutdown_cleanup` writes `_last_shutdown_reason` ('deploy' if SIGTERM else 'crash');
`_pop_startup_mode_reset` returns (prev_mode, reason) for CONFIRM/AUTO and main() sends the "رجع يدوي" alert. A hard kill leaves no marker = unknown.
Design:
- Marker: `_shutdown_cleanup` also writes `_last_shutdown_at` (UTC iso), and tags 'deploy' only if SIGTERM was received AND main() returned
  normally (new `clean_exit` arg, default True so existing callers/tests are unchanged; __main__ passes the real value).
- Import time is UNCHANGED: mode is still forced MANUAL (safe default); the stamp is popped into `_STARTUP_SHUTDOWN_AT`.
- In main(), after the startup checks and BEFORE the first cycle, `_try_resume_mode(prev, reason, stamp)` restores CONFIRM/AUTO only if ALL hold:
  reason=='deploy'; stamp present, parseable, not in the future (>60s) and <= SHUTDOWN_MARKER_MAX_AGE_SECONDS (600) old (a stale marker left by a
  crash right after a previous restart must not count); env kill-switch RESUME_MODE_AFTER_PLANNED_RESTART not off; `_live_gate_check()` (env +
  FRESH live key restriction check) passes; live hedge/one-way check passes; `live_be.balance()` succeeds (live_risk_check swallows a failed
  balance fetch and would skip the equity stop - so resume fails CLOSED on it); live_risk_check: not force_manual and not daily_loss_blocked;
  an equity baseline exists. Any exception => stay MANUAL. Result: resumed -> one message saying so; otherwise MANUAL + the existing alert
  plus the exact reason the resume was refused.
- Crash / unknown / stale / missing stamp: unchanged behaviour (MANUAL + existing alert).
- Tests: every path above (resume AUTO, resume CONFIRM, each refusal reason, stale/future/missing stamp, crash, unknown, kill switch, exception,
  clean_exit=False tags crash). Sim: planned restarts (marker+stamp, resume through the real gate with the fake exchange) alternate with crash
  restarts; invariant: planned restart => mode resumes to what it was; crash => MANUAL. This changes sim numbers on purpose (mode persists
  across planned restarts) - each differing number must be explained.
- Risk: this makes AUTO survive deploys (the point of the task). Kill switch + fail-closed gates + 10-min marker window bound it.
- T0.2 evidence (2026-11-11): bot.py `_try_resume_mode` (+ marker `_last_shutdown_at`, `clean_exit`), config RESUME_MODE_AFTER_PLANNED_RESTART
  (default True) and SHUTDOWN_MARKER_MAX_AGE_SECONDS=600. Safety review findings fixed: resume runs BEFORE the command thread starts (no operator
  /panic_live or /mode can interleave), consumed marker persisted by an early save in main(), tz-aware stamp can't raise; accepted: rollback
  within 10 min of a graceful shutdown could pass the age check (gates still run); live_recover_orphaned_entries is not called at startup
  (pre-existing; a resumed AUTO relies on the live SL watchdog).
  Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 215 | c6 112 | c7 0 | fuzz 1+1, failed=0. Guard files 3+4+16=23 pass.
  G2 3% and 10%: fingerprints UNCHANGED vs the 2026-11-11 master baseline (3881c6d15d574b7d/141619813409cde7 and 39769db1e8ab6cdc/5aa9f4d819b5f210):
  expected, because the sim re-asserts the mode schedule every cycle. Restarts exercised (both rates): {'was_manual': 8, 'crash': 6, 'planned_resumed': 6},
  20 save/reload cycles, 0 flips, 0 phantom, max s without SL 20. Refusal paths are unit-tested (not hit in the sim: gates always pass there).
  G4: 0 live-write hits, 0 secrets hits, no handler/command/callback touched. G7: every new Arabic string asserted with ==.
- T0.2 FINAL (head f86b29a): after the 2nd and 3rd safety reviews the resume was moved back to its late startup position and applies by
  COMPARE-AND-SET: every runtime mode change goes through bot._set_mode (bumps _MODE_GEN under a leaf lock); main() captures the generation before the
  command thread starts; the resume refuses if it changed (operator /panic_live, /mode MANUAL - including a "stay MANUAL" tap - or a risk
  force-MANUAL during the gate checks). Early save in main() persists the consumed marker and FAILS CLOSED (skips the resume) if it fails.
  Accepted: if the process dies between the early save and the startup alert, the "mode came back MANUAL" alert is lost (info only).
  Final gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 0 | fuzz 1+1, failed=0; guard files 23 pass; G2 3% and 10% fingerprints
  equal the master baseline; restart kinds {'was_manual': 8, 'crash': 6, 'planned_resumed': 6}.
  DECIDED (Ahmed, 2026-11-11): RESUME_MODE_AFTER_PLANNED_RESTART stays default TRUE; 600 s window OK. Status DONE, deployed and verified on Railway.

### Follow-ups logged 2026-11-11 (after T0.2) - each a SEPARATE task with its own review, not bundled
- (a) Call `live_recover_orphaned_entries` at startup (today a resumed AUTO relies on the live SL watchdog only).
- (b) Pre-existing race: `_finalize_close` (execution.py:~1651, account_sync.py:~217, bot.py:~748) mutates a record outside trades.LOCK
  (same item as follow-up (b) above; the hourly journal deep copy can race it).
- (c) STARTUP ORDER (found while answering the restart-marker question): `STATE = trades.load()` runs at import (bot.py:70), BEFORE
  `instance_lock.acquire` in __main__ (bot.py:1822). If an old instance ever overlapped and the new one waited on the lock, it would keep
  the state it read BEFORE the old one's final save. For T0.2 this only fails safe (no marker -> MANUAL), but the stale STATE would then
  be saved over the old instance's final state. Railway guarantees no volume overlap, so low probability; fix = load state after the lock.

### T0.2c - Load state after taking the instance lock (design written 2026-11-11 BEFORE coding)
- Problem: `STATE = trades.load()` runs at import (bot.py:70); `instance_lock.acquire` runs later in __main__ (bot.py:1822). If an old instance overlaps and
  the new one waits on the lock (up to 60 s), the new one keeps the state it read BEFORE the old one's final save (+ shutdown marker) and later saves over it.
- Change (bot.py only): new `_reload_state_after_lock()` re-reads state.json IN PLACE (same dict object, so nothing holding a reference goes stale),
  re-pops `_last_shutdown_at`/`_last_shutdown_reason`, recomputes `_STARTUP_SHUTDOWN_AT`/`_STARTUP_MODE_RESET`, resets `trades.LOAD_WARNING`, forces mode MANUAL.
  New `_startup_under_lock()` = acquire lock, then reload; __main__ calls it. Import-time load stays (tests and module-level code rely on STATE existing);
  it is only a placeholder until the lock is held. Nothing runs between import and the reload (no threads/streams/Telegram before main()).
- Not changed: lock timeout/exit-on-failure, T0.2 resume gates, any risk setting. No exchange/Telegram call added.
- Tests (failing-first): the state file changes while acquire() is "waiting" -> after startup the in-memory STATE has the new file's open signals and the
  marker; mode still MANUAL; same dict object; stale LOAD_WARNING cleared; lock failure -> no reload and no state touched; crash/absent marker unchanged.
- Risk: none to live trading logic; startup-only. Pre-registered criteria: new tests fail on origin/master and pass here; full G1-G7 unchanged; G2 fingerprints
  equal the 2026-11-11 baseline.
- T0.2c EVIDENCE (head 259fffd; branch rm/T0.2c-load-state-after-lock from origin/master 5d3448c): bot.py +`_reload_state_after_lock`, `_startup_under_lock` (releases the lock if the reload raises),
  __main__ calls the helper; tests/test_state_load_after_lock.py (6 tests, failing-first verified on old bot.py); chunk 7 registered.
  Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 6 | fuzz 1+1, failed=0. G2 3%: SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353 (== baseline),
  testnet 268/264, live 113/113, max s w/o SL 20, flips 0, phantom 0. G2 10%: SIGNALS=39769db1e8ab6cdc OUTCOMES=5aa9f4d819b5f210 n=344 (== baseline), testnet 147/145, live 109/109,
  max s w/o SL 20, flips 0, phantom 0. Restart kinds {'was_manual': 8, 'crash': 6, 'planned_resumed': 6}. Guard files + chunk 7 pass. G4: 0 live-write/secret-env hits in added lines.
  G3/G7: no feature/label/Arabic change. G5: one extra state.json read at startup. G6: no execution code changed.
  Safety-reviewer: NO BLOCKERS; LOW 1 (lock not released if reload raises) FIXED with a test; LOW 2 (source-order test is brittle) kept as a guard.
  Note: the 3% sim ran on d1a386e; 259fffd only adds the except/release path in startup code that the sim never executes (10% ran on 259fffd, same fingerprints).
RESUME FROM: Ahmed pushes T0.2c. Then T0.3 in a NEW session (answers recorded: /chatid checks the SENDER's user id vs owner, replies chat id only, never logs it; backup right after the
  00:00 UTC cycle, missed -> next cycle, one per UTC day; test that backup files contain no secrets).


### T0.3 - Daily backups via Telegram (design written 2026-11-11 BEFORE coding; branch rm/T0.3-backups from origin/master 71c7271)
What (new `backup.py`, `tools/restore_backup.py`; small hooks in bot.py / telegram.py / config.py):
- ALLOWLIST (not denylist) of what goes in an archive: state.json, trades_export.csv (journal), models/ (DATA_DIR/models if a retrain exists). NEVER bot.lock,
  *.tmp, models_new/. A `manifest.json` (format version, UTC time, per-file sha256 + size). Research files (research/*.csv, liq_partial.json) go in a separate WEEKLY
  archive, split into parts <= 45 MB compressed (Telegram bot upload limit is 50 MB).
- No-secrets: (1) the allowlist means no env/config file can enter; (2) before sending, every member's bytes are scanned for every secret VALUE in the process env
  (any variable whose name contains a credential word, plus HEALTHCHECK_URL and the config token/keys, length >= 8). A hit aborts that backup with an alert naming only the
  FILE; (3) a test builds an archive from a DATA_DIR seeded with sentinel secret values and asserts none appear in any member, that member names are exactly the allowlist,
  and that a secret planted inside state.json makes the backup REFUSE.
- Schedule: `maybe_run_backup()` runs in main()'s hourly loop right AFTER run_cycle (+retrain/daily report). Condition: current UTC date != STATE['last_backup_date']:
  the first cycle of each UTC day = the 00:00 cycle; if missed (restart/failure) it runs on the next cycle. The date is stored ONLY after a successful upload, so a failed
  upload retries next cycle; the FAILURE alert is sent once per UTC day (STATE['backup_fail_alert_date']). Research weekly: first successful daily backup of a new ISO week
  (STATE['last_research_backup_week']). Never raises into the loop. state.json is copied under trades.LOCK; the upload happens outside it.
- BACKUP_CHAT_ID unset: ONE alert (persisted flag STATE['backup_unconfigured_alerted']), no failure, no retries, nothing built. Flag cleared once it is set.
- `/chatid` (works in ANY chat, since the backup group is not the owner chat): handled in commands() BEFORE the owner-chat filter; replies ONLY if the SENDER's user id
  (message.from.id) == TELEGRAM_CHAT_ID (the owner's private chat id equals their user id). Reply = the chat id only. Not owner -> silent. The id is never logged.
- `/backup` (owner chat): run now (does not move the daily schedule), report success/failure.
- `/restore` (owner chat, reply to a backup .tar.gz document): step 1 downloads (getFile, 20 MB bot download limit), verifies manifest + sha256 + safe member paths, shows a
  summary + confirm buttons; step 2 (callback, owner only) re-checks, REFUSES while any live/testnet position is open (live_status / exec_status == 'open'), saves a
  pre-restore copy under DATA_DIR/pre_restore_<ts>/, writes files atomically, reloads STATE IN PLACE under trades.LOCK (mode forced MANUAL, shutdown marker dropped).
  Restored models take effect after the next restart (said in the message). `tools/restore_backup.py ARCHIVE [--dest DIR]` = the same logic offline.
- Safe extraction: reject absolute paths, `..`, links, anything outside the allowlist; sha256 must match the manifest.
- Retention: "keep 30" cannot apply to Telegram messages without deleting history; NOT implemented (open question for Ahmed). Local temp archives are deleted after upload.
Risks: backup work runs on the main loop thread AFTER the cycle (measured in G5); restore touches state -> hence the position refusal + pre-restore copy + two-step.
No exchange call, no order path, no risk setting touched. Live impact: none unless BACKUP_CHAT_ID is set (then one daily Telegram upload).
Pre-registered criteria: every new behaviour covered by failing-first tests (schedule incl. missed/restart/once-per-day, unset-chat alert once, failure alert once/day + loop
unaffected, /chatid owner vs non-owner vs group, no id in logs, secrets test, restore round-trip incl. traversal / sha mismatch / open-position refusal / pre-restore copy);
full G1; G2 fingerprints equal the 2026-11-11 baseline (backup not scheduled in the sim); G4 greps clean; G5 backup time/RAM on a representative DATA_DIR.

- T0.3 EVIDENCE (2026-11-11): new backup.py, tools/restore_backup.py, tests/test_backup.py (71 tests, chunk 7); bot.py (maybe_run_backup in a worker thread, /backup, /chatid,
  /restore two-step, help lines), telegram.py (send_document chat_id/timeout, send_to, download_file), chunks.py. Mutation-checked: sender->chat id, disabled secret scan, disabled position guard each fail tests.
  Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 77 | fuzz 1+1, failed=0; guard files 23 pass. G2 3% SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353 (== baseline; run on
  the first T0.3 commit - later edits touch only backup/restore code the sim never runs); G2 10% (final code) 39769db1e8ab6cdc/5aa9f4d819b5f210 n=344 (== baseline), max s w/o SL 20, flips 0, phantom 0.
  G4: 0 order/live-write hits and 0 secret/chat-id log hits in added lines. G5: main backup 194 KB in 0.16 s; weekly research (40 MB raw -> 11.8 MB) 37 s, RSS delta ~0.1 MB (streaming), all in a worker thread.
  G6: no execution code. G3: no feature code.
  Safety review: no blockers; fixed: restore guard inverted to known-terminal statuses, MANUAL written to disk before load, rollback on failure, refuse mid-cycle, no pickle ext, error text = class name, backup in worker thread.
  Open: (1) retention "keep 30" not implemented for Telegram (needs deleteMessage; ask Ahmed); (2) /restore swaps STATE in place from the command thread - refused mid-cycle but not fully race-free; use between cycles;
  (3) the restore reply only handles the main archive (<=20 MB bot download limit); research restore via tools/restore_backup.py. Manual restore on a copy: covered by test_cli_check_and_restore / round-trip test; Ahmed can also run it on a downloaded file.
- T0.3 follow-up (Ahmed, 2026-11-11): in-bot /restore now behind RESTORE_VIA_TELEGRAM (default OFF; one-line disabled reply; confirm tap also refused when off). /backup, /restore and the restore confirm
  tap check the SENDER's user id (message.from / callback.from) == TELEGRAM_CHAT_ID; non-owner = silence (before this change they checked only the chat). No Telegram retention/deletion (keep all history; open item 1 closed).

### T0.3c - /status 'PnL ؟' for a live position (ENAUSDT, 2026-11-12) - branch rm/T0.3c-status-pnl-fix (from origin/master b7142c9)
- Incident: the account-wide positionRisk call SUCCEEDED (no 'fetch failed' line in the logs) yet ENAUSDT was absent from the map -> '؟'. Root cause of the missing row on Binance's side NOT proven from code
  (both clients use identical v2 parsing; amt==0 filter, symbol key, hedge dedupe all checked). Code facts: reconcile/SL watchdog use the PER-SYMBOL call (execution.py _reconcile_one), equity stop uses balance(),
  so only /status depended on the account-wide response; an absent row is silent (no log) in the old code.
- Fix (bot.py _open_positions_section only, read-only GETs): a signal missing from the account-wide map is looked up with the per-symbol call reconcile uses; hedge mode counts only the signal's own side;
  '؟' only when lookups failed; PNL_NO_POSITION_TEXT when both calls succeed and agree there is no position; a warning logs symbol, section and account-wide row count whenever the fallback is needed.
- Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 95 | fuzz 1+1, failed=0; guard files 23. G2 3% and 10% == baseline fingerprints (3881c6d1.../14161981..., 39769db1.../5aa9f4d8...), max s w/o SL 20, flips 0, phantom 0.
  G4: 0 order/cancel hits in added lines. Safety review: no blockers; LOW 1 fixed (lone empty per-symbol answer stays '؟').


### T0.4 - Health line + real cost logging + resource baseline (design written 2026-11-12 BEFORE coding; branch rm/T0.4-health-costs from origin/master 7d68303)
Baseline FOUND in Railway logs (read-only `railway logs -d <deployment>`): the bot already logs "cycle ...: Ns". 37 hourly cycles 2026-11-10 11:00 -> 2026-11-11 15:00 UTC:
duration p50 24 s, mean 25.1 s, min 20 s, max 35 s (the max cycles are the ones that SENT a signal; open positions 0-3). RAM is NOT logged anywhere -> cannot be read from logs;
T0.4 adds it (peak RSS in the cycle log line), Ahmed reads it after deploy; Baselines is filled with what exists and the RAM line says so.
What (new health.py; small hooks elsewhere; ALL read/record-only, no order path touched):
1. health.py: append-only event file DATA_DIR/health_events.jsonl (own lock, never raises, pruned to 8 days, capped lines). Kinds: reject (an order POST that Binance
   REJECTED with an API error, tagged exec/live, code; hooked once in each of binance_execution/binance_live_execution `_request` - benign duplicate-order code excluded),
   watchdog (sl_watchdog_tick re-reconcile of a missing SL; SL give-up forced market close), fetch_fail (klines per symbol in bot.fetch_all), cycle (seconds + peak RSS).
2. SL placement latency: execution._mark_sl_confirmed stores `{p}_sl_latency_s` ONCE (fill -> first confirmed SL) on the signal record. Report: p50/max over fills in the window.
3. Skipped entries by reason: derived from the signal records themselves (`{p}_status` skipped_* ) - no new hook.
4. Daily report: trades.daily_report_text gets an optional `health_text`; bot appends "🩺 صحة البوت" block (rejected orders, skipped by reason, SL latency p50/max, watchdog
   actions, data-fetch failures, cycle p50/max + RSS). A failure building it never blocks the report.
5. Cost logging per engine fill (testnet 'exec' and 'live'): at entry `{p}_signal_entry` + `{p}_entry_slippage_bps` (adverse = positive); at journal resolution
   `{p}_commission_usdt` and `{p}_funding_usdt` from the SAME income rows already fetched for the PnL (journal `_fetch_pnl_window` returns a 2-tuple subclass carrying
   `.costs`, so every existing (pnl, found) unpack and mock keeps working). Exported as extra CSV columns appended at the END of the journal CSV.
6. `/health [N]` (owner chat): last N (default 20) closed LIVE trades: expected R (the bot-layer signal's realized_R under the same exit plan) vs actual live_realized_R,
   gap, mean entry slippage bps, total commission/funding. Read-only; no trades -> one-line text.
Not changed: risk settings, SL/TP logic, order flow, model stats. Live impact: extra jsonl appends + one Arabic block in the daily report + one new command.
Risks: _request hook sits in the order client (guarded by try/except, record only); journal return-type subclass (mitigated: tuple subclass, unpack-compatible, tests).
Pre-registered criteria: failing-first tests for each event kind, SL latency stored once, slippage sign for LONG/SHORT, costs extraction (incl. no COMMISSION rows),
daily-report block exact Arabic strings, /health exact strings + empty case, health.record never raises (read-only dir), prune; full G1; G2 3% and 10% fingerprints ==
2026-11-11 baseline (health must not change bot behaviour); G4 greps; G5 cycle overhead measured.

- T0.4 EVIDENCE (2026-11-12): new health.py, tests/test_health.py (29 tests, chunk 7); hooks in binance_execution/binance_live_execution `_request` (record-only), execution.py (SL latency, entry slippage, watchdog events), journal.py (commission/funding from the same income rows via a tuple subclass; 3 new CSV columns at the end), bot.py (fetch_fail, cycle time+peak RSS, daily health block, /health [N], help line).
  Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 124 | fuzz 1+1, failed=0; guard files 23 pass. G2 3% SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353 (== baseline), testnet 268/264, live 113/113, max s w/o SL 20, flips 0, phantom 0.
  G2 10% SIGNALS=39769db1e8ab6cdc OUTCOMES=5aa9f4d819b5f210 n=344 (== baseline), live 109/109, max s w/o SL 20, flips 0, phantom 0. (Both sims ran before the last 1-line commit that moves the SL-giveup health.record after the close; tests/execution pass.)
  G4: 0 order/cancel hits in added lines; the existing guard test caught order-endpoint literals in health.py -> rewritten as suffix match (guard NOT weakened). G5: append ~12 ms on this Windows box (1000 appends 11.9 s, antivirus/OneDrive), volume is a handful per hour; Linux far cheaper. G6: execution code only gained record-only calls. G7: Arabic blocks asserted with ==.
  Safety review: no blockers; LOW 1 (blocking I/O before the SL-giveup close) FIXED; LOW 2/3 no action. Test-found bug fixed: a torn last line glued to the next record.

### T0.4b - SL latency metric fix (2026-11-12; branch rm/T0.4b-sl-latency-metric from origin/master 1766b43)
- Incident: daily health block showed SL latency p50 226 s / max 452 s (live), 229 / 457 s (testnet). Two trades -> p50 = mean, so one trade ~1 s and one ~452 s on both engines.
- Root cause: METRIC, not a real gap. ONDOUSDT was filled 18:01:04 UTC by the pre-T0.4 deployment (SL confirmed at once); SIGTERM 18:08:19, the T0.4 deployment started 18:08:22; its first reconcile
  re-confirmed the SL and the old code stored now - opened_at (~452 s) because no latency existed yet. testnet - live = 4.7 s = the gap between the two fills. No 'NO stop-loss' log line in 36 h; a real 450 s
  gap would have hit the 60 s SL deadline and forced a close.
- Fix (execution.py `_mark_sl_confirmed`): store the latency only on the FIRST confirmation the position ever gets (`{p}_sl_last_confirmed_at` absent). Tests (4, both engines): restart case (failing-first, 452 s reproduced),
  real late first confirmation still recorded (90 s).
- Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 128 | fuzz 1+1, failed=0. G2 3%: SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353 == baseline, testnet 268/264, live 113/113, max s w/o SL 20, flips 0, phantom 0.
  (10% not run: record-only change, no order path; per Ahmed's order only 3% was required.) G4: 0 order/cancel and 0 secret hits in added lines. Safety review: no blockers; LOW 1 (positions predating the field: none expected, the field existed long before),
  LOW 2 (market-close-in-lieu-of-SL counts as first confirmation; pre-existing, record-only).
- The two wrong values stay in those signal records until they leave the 24 h window (production state not edited).

### T0.4c - Entry/recovery race + -4116 handling (2026-11-12; branch rm/T0.4c-entry-race from origin/master 2335769)
- Diagnosis: the testnet user-data-stream thread ran reconcile() -> recover_orphaned_entries() right after the entry's own fill event, saw status 'entering' + a real position (what a crash leaves) and "recovered" a position the
  entry thread was still protecting; both placed SL/TPs, the loser got -4116 (real Binance code for a reused clientOrderId/clientAlgoId; the code only knew -2010) -> false URGENT + sl_missing + "recovered ... after a restart".
  Cases: ONDOUSDT 2026-11-11 18:01, BTCUSDT 2026-11-12 01:01 (testnet); ZROUSDT showed the TP side. Live engine: structurally NOT exposed today (live_start_user_stream is never called; live recovery only runs in the cycle thread
  after the entries) - not timing luck, wiring. No second entry is possible (recovery has no entry call; entry id '-E' is looked up first); duplicates were rejected by Binance.
- Fix (execution.py, config.py ENTRY_INFLIGHT_MAX_SECONDS=30): memory-only per-engine in-flight registry (a restart empties it, so real orphans are still recovered) guarded by a dedicated LEAF lock _ENTRY_STATE_LOCK - NOT
  trades.LOCK: bot.py runs the whole signal loop incl. the entry's network calls inside that non-reentrant lock, so taking it in the entry flow deadlocks and making the watchdog wait on it would stall SL repair (deviation from the
  request, explained; a test runs the entry inside trades.LOCK). Recovery/reconcile/watchdog skip in-flight signals for <= 30 s; released as soon as the entry's own SL step fails. entering->open/error are compare-and-set
  (_cas_status/_commit_open/_mark_error(expect=)); recovery never writes 'entry never confirmed' for an in-flight signal. -4116 on SL: query_algo_order by clientAlgoId, accept only if symbol/side/STOP_MARKET/closePosition/
  triggerPrice/status NEW match; TP: query_order, symbol/side/LIMIT/reduceOnly/price/status NEW|PARTIALLY_FILLED. Lookup CALL failed -> 'unknown' (not counted in sl_restore_failures, SL deadline still applies); nothing found or
  mismatch -> failure as before. Engine tag added to the recovery / SL-failed log lines.
- Tests: tests/test_entry_race.py (37; chunk 7), failing-first verified on the old code (3 race variants + matching -4116). Sim: FakeExchange now rejects reused ids with -4116 and returns realistic order fields; SIM_ENTRY_STREAM_RATE
  (default 0.5) fires a stream-triggered pass inside the entry call (testnet: real handle_user_stream_event; live: a plain live reconcile = hypothetical); harness uses a re-entrant trades.LOCK (test-only; the hook runs on the cycle thread
  that already holds the lock - my first version hung 32 min on exactly that). Old code under the same harness: 193 false orphan recoveries + 3 -4116 failures (invariant violation). New code: 0 / 0.
- Gates (final code): G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 165 | fuzz 1+1, failed=0. G2 3% (events on): SIGNALS=b07e3ecc8f29927f OUTCOMES=c987697101cf296d n=353, testnet 268/264, live 115/115, max s w/o SL 10,
  flips 0, phantom 0, events fired 139+49, in-flight skips 188, orphan recoveries 0. G2 10% (events on): SIGNALS=db572c0ea48b498d OUTCOMES=56997c488691f348 n=348, testnet 155/154, live 107/107, max s w/o SL 20, flips 0, phantom 0,
  events 79+44, skips 123. G2 3% with SIM_ENTRY_STREAM_RATE=0: SIGNALS=3881c6d15d574b7d OUTCOMES=141619813409cde7 n=353 == the 2026-11-11 baseline exactly (the fix and the -4116 fake change alone change nothing).
  WHY the events-on fingerprints differ: each injected event adds position/order calls; faults are per-method streams, so later faults of those methods shift -> different skipped/failed entries -> different live fills -> different
  'taken' slots -> different later signals. Not a behaviour change of the fix. G4: 0 order/cancel and 0 secret hits in added lines. Safety review: no blockers; fixed 3 (not-found after -4116 = counted failure; in-flight released when the SL step
  fails; no-network guard + exact Arabic string test); not changed: _commit_open return value (cosmetic).
- Not exercised by the sim: the "-4116 accepted after lookup" path (accepted=0) because the in-flight skip prevents the overlap; it is covered by unit tests only. Verify the real response shape in G6 (see STOP report).
- FOLLOW-UP found (not fixed here): a TP whose id is held by a CANCELED order cannot be re-placed (-4116 -> 'mismatch' -> failure, 3 attempts, alert). The old sim's -2010 fake hid it; real Binance gives -4116 (the ZRO log line may have been this
  case). Needs a fresh id (order_gen bump) - separate task. Also: live has no stream-triggered reconcile (live_start_user_stream unused) - confirm that is intended.

### T0.4d - TP restore blocked by a CANCELED order holding the client id (logged 2026-11-12, TODO, runs before T1.1)
- Problem: a TP whose clientOrderId is held by a CANCELED order cannot be re-placed (-4116 -> verified 'mismatch' -> counted failure). After MAX_TP_RESTORE_ATTEMPTS=3 the result is ONLY a Telegram alert; the code gives up on that TP and
  the SL stays untouched. It never closes the position (checked: the TP restore-failure counter is used nowhere else). Impact: that TP leg is unprotected-by-target until manual follow-up; the SL still protects.
- Fix idea: bump order_gen so the retry uses a fresh deterministic id, then verify by lookup. Needs sim coverage (a CANCELED order holding the id) and G6.
- Decision (Ahmed 2026-11-12): live keeps NO stream-triggered reconcile (watchdog + hourly reconcile cover it). Do not add one.

### T0.4e - Spot rate-limit backoff, bounded fetch, maintenance before the fetch (2026-11-12; branch rm/T0.4e-spot-backoff-decouple from origin/master e99facc)
- Incident: live BTCUSDT-2026111200 (TP1 11:36 UTC) stayed 'open' on a flat exchange: the 12:00 cycle's kline fetch got 418/429 on spot (first logged ~12:00:45; later symbols all failed after ~110 s each = 4 tries x 2 bases with sleeps), our
  retry loop (8 threads x 2 bases x 4 tries, Retry-After ignored, ~800 requests/cycle) kept hitting it, and the live reconcile (step 1.7, after the fetch; live has no stream) never ran. Not a T0.4c regression.
- Fix: binance._get - shared per-host-group backoff (RateLimited, Retry-After honoured, default 60 s/429 and 120 s/418 doubling per episode, no retry/sleep/second host inside a ban, one Telegram alert per ban window, every ban logs HTTP status +
  Retry-After + X-MBX-USED-WEIGHT*); bot.fetch_all - 240 s wall clock (FETCH_MAX_SECONDS), aborts on the first ban, FETCH_STATE; run_cycle - run_exchange_maintenance() (sync + testnet reconcile + live reconcile + risk check) FIRST and again at its
  old position (bot-event closes still finalize in the same cycle); aborted/BTC-less fetch = no follow-up, no no_data_count, no new signals; universe refresh failure uses the cache; exec_debug prints the exchange updateTime fill time.
  No separate timer thread (would race live bot-event cancel->close->sweep) - approved.
- Test replaced on purpose: test_failure_injection::test_binance_get_retries_through_418_and_429_then_succeeds asserted the retry-inside-a-ban behaviour that caused this; now ..._stops_on_418_and_429_and_resumes_only_after_the_backoff.
- Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 112 | c7 186 | fuzz 1+1, failed 0 (19+ new tests in tests/test_rate_limit_backoff.py). G2 3% burst ON (SIM_BAN_RATE 0.05, 74 banned cycles, stream events on): SIGNALS=244b968d489d4e96
  OUTCOMES=d97058bc03644e9f n=366, testnet 281/276, live 119/119, max s w/o SL 10, flips 0, phantom 0, no signal opened / no no_data_count in any banned cycle. G2 3% burst OFF + stream events off: SIGNALS=eedfa41077aa3cd6 OUTCOMES=a24267d714c7cbee n=351
  (!= baseline 3881c6d15d574b7d/141619813409cde7). EXPLAINED AND PROVEN: with the new pre-fetch maintenance pass dropped (SIM_SKIP_PREFETCH_MAINT=1) the run equals the baseline EXACTLY (3881c6d15d574b7d / 141619813409cde7, n=353): the extra pass adds
  position/order calls, shifting the per-method fault streams. G2 10% pending Ahmed's push (his order). Safety review: no blockers; fixed concurrent-429 escalation inflation. Not fixed (noted): bot-layer 48h exit is delayed for the length of a ban
  (as before, whole cycle was skipped); heartbeat stays green during a data outage; /close holds trades.LOCK during the price fetch (+ possible ban alert) - pre-existing.

### T0.4f - Degraded cycle = heartbeat FAIL (2026-11-12; branch rm/T0.4f-degraded-heartbeat from origin/master dd003e2)
- run_cycle() now returns None (healthy) or a short reason ('market data unavailable: <reason>' / 'no universe ...'); _run_hourly_cycle pings healthcheck.ping_fail('degraded: <reason>') for a reason, ping_ok otherwise (exceptions unchanged).
  Reasons carry only the ban group/code, never a URL or key. 6 tests in tests/test_degraded_heartbeat.py (chunk 7).

#### T0.4d implementation (2026-11-12)
- G6 finding: the T0.4c G6 /e2e run failed at step 4 (set margin type / leverage -> -4067) because the bot held a BTCUSDT testnet position. Nothing was touched: run_e2e returns right after that step, BEFORE entry/close/cleanup.
  But it was luck: had the margin/leverage call passed, e2e would have BOUGHT on the bot's symbol, closed the WHOLE position (position_risk qty) and run testnet's BLANKET per-symbol cancel (scope_cancels_to_signal=False) = the bot's SL/TP.
- e2e fix (tools/testnet_e2e.py, bot.py): symbol must be FREE (no position, no open order, no open algo order; a failing check = not free) - checked BEFORE any write. No symbol (CLI default / `/e2e`) = first free of E2E_CANDIDATES
  (BTC, ETH, BNB, SOL, XRP, DOGE, ADA, LTC); explicit busy symbol = refuse with the reason; none free = refuse listing why. Cleanup always uses the scoped path (copy of ctx with scope_cancels_to_signal=True -> only ids starting with the run's
  own `e2e<ts>` tag), close qty = min(position, filled_qty), final verifications prefix-scoped. Now 14 checks (new first check). Telegram `/e2e` text says a free symbol is auto-picked; callback `e2e_confirm_yes:AUTO`.
- Dead-id restore (execution.py): a leg whose stored id is held by a CANCELED/EXPIRED/REJECTED order (lookup status, or -4116 whose verified lookup says so = verdict 'dead') is re-placed ONCE under a fresh id (stored id dropped,
  order_gen bumped -> `-g<N>` suffix, signal-id prefix kept). Applied to TPs AND to the SL (same bug class: a dead SL id would have burned the 3 attempts and then force-closed the position). FILLED is NOT dead: never re-placed.
  A second dead id in the same call = failure as before (no loop). Tests: tests/test_dead_id.py (13, 7 fail on the old code), tests/test_e2e_isolation.py (7, all fail on the old tool); chunk 7.
- T0.4d completion (2026-11-12, after the BTC/T0.4e detour): (1) FLAT/WRONG-SIDE GUARD - _regen_allowed() re-reads position_risk right before any dead-id re-placement (TP or SL): only while the real position is open AND on the side the
  exit closes (SELL exit -> long, BUY exit -> short); flat, wrong side or an unreadable position = no regeneration (fail closed; the caller keeps the pre-T0.4d behaviour, the old id is just rejected -4116). The SL stays closePosition-only.
  (2) PARTIAL-FILL GUARD - a dead TP with executedQty>0 is NOT re-placed in full (old behaviour: failure -> alert). (3) ACCEPTED BEHAVIOUR CHANGE (Ahmed): a TP the user cancels MANUALLY on the exchange is now re-placed under a fresh id
  (before: -4116 -> 3 attempts -> give-up alert). (4) e2e now has 17 checks: it also cancels its own TP, reads back the cancelled order and logs the REAL query_order fields (status, executedQty, origQty, type, side, reduceOnly, price,
  updateTime + all key names) in the check's detail (shown in the /e2e Telegram report), runs execution._ensure_tp and verifies the TP rests under a '-g1' id. tests: tests/test_dead_id.py (18), tests/test_testnet_e2e.py (6), tests/test_e2e_isolation.py (7).
- T0.4d gates (final code e3249ab + sim instrument): G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 115 | c7 214 | fuzz 1+1, failed 0. Also: a live twin (same leg prefix, other id) is ADOPTED before any regeneration (a failed listing = no
  regeneration); a stale /e2e confirm button re-checks EXECUTION_MODE. G2 3% (bursts on, stream events on): SIGNALS=244b968d489d4e96 OUTCOMES=d97058bc03644e9f n=366 == the T0.4e master result exactly. G2 10%: SIGNALS=2ae535772b877383
  OUTCOMES=e3a800e0a02f3f20 n=353 (T0.4e master: 1270cec1146d3a04 / 0d488b5bbf2ccc17 n=359), testnet 149/146, live 115/115, max s w/o SL 20, flips 0, phantom 0, -4116 failures 0. The 10% difference is NOT yet proven to come from the
  dead-id regeneration: the proof run (SIM_NO_DEAD_ID_REGEN=1, regeneration off -> must equal 1270cec.../0d488b5...) was killed by the low-memory reaper and not restarted; run it when memory allows.
- T0.4d 10% PROOF (2026-11-12): SIM_NO_DEAD_ID_REGEN=1 SIM_FAULT_RATE=0.10 -> SIGNALS=1270cec1146d3a04 OUTCOMES=0d488b5bbf2ccc17 n=359 (testnet 156/154, live 118/118, max s w/o SL 20) == the T0.4e master 10% result EXACTLY, so the 10% fingerprint
  change (2ae535772b877383 / e3a800e0a02f3f20, n=353) comes from the dead-id restore alone. That run's only assertion failure was a harness artefact: with the restore off, the new 'dead' verdict logs 'can never be reused' instead of master's
  'does NOT match', so the sim's pairing counter (mismatch line -> the failure line that follows) saw 4 SOLUSDT TP -4116 failures as unexplained; the counter now treats both lines as a verified mismatch (no fingerprint effect).
- FOLLOW-UPS (Ahmed, not now): (a) tools/testnet_e2e.py early-return paths after the entry fill (e.g. entry unconfirmed, set-leverage/ticker failures after a partial step) can leave a testnet position and its SL/TP open - add a
  finally-style cleanup that closes at most what the run opened and cancels only its own e2e ids; (b) the small gap between the e2e free-symbol check and its entry (the bot could open a signal on that symbol in between) - e.g. re-check
  right before the entry, and abort if the symbol is no longer free.

### T0.5 - Exchange SL must never be cancelled under an open position (2026-11-13; branch rm/T0.5-sl-never-cancelled-before-flat from origin/master 0e13cfa)
- INCIDENT (HBARUSDT, 2026-11-13): on_bot_event('sl') (bot layer = spot candle hit the SPOT SL 0.0621902) called _cancel_all_bot_orders only - it cancelled the exchange SL+TPs (order_gen bumped -> '-g1' ids) and did NOT close the
  position (the exchange SL is futures-anchored: sl x entry_fut/entry = 0.061946, i.e. not hit). The next reconcile found "NO stop-loss", re-placed the SAME futures-anchored SL (not widened; `_futures_anchor` inputs are immutable) and the position stayed open.
  LIVE evidence from Ahmed (Binance live order history, Dubai time): entry 2026-11-12 20:01:15 Market Buy 0.06348; TP Limit Sell 0.06487 later Expired; 2026-11-13 07:20:55 Market (conditional) Sell filled at 0.06194 = the RESTORED SL; the bot recorded -1R at
  ~07:01 -> ~20 min of an open position whose SL had been cancelled then restored. Two "NO stop-loss" lines 0.6 s apart = one per engine (testnet + live) per Ahmed (my earlier guess of two threads on one engine is superseded; the 2 alerts are explained by that).
- INVARIANT (Ahmed): the exchange SL (and TPs) are NEVER cancelled while the position is non-zero.
- Design / changes (execution.py, bot.py, config.py):
  1. `_close_flat_then_cancel` = the ONE order for every bot-initiated exit: fresh position read -> reduceOnly MARKET close (RESULT) -> verification read -> (residual: ONE retry with id+'-r1') -> only if confirmed flat, cancel what is left. Close failed / partial /
     unreadable = NOTHING cancelled, SL+TPs stay, one Telegram alert (alert=False for callers that alert themselves or retry every pass).
  2. `_cancel_all_bot_orders` is now structurally guarded: unless the caller proves flat (known_flat=True: _finalize_close after an amt==0 read, and the helper after its verification) it reads the position itself; non-zero or unreadable = REFUSE (returns False,
     touches nothing, no id/order_gen change).
  3. Paths switched: on_bot_event 'sl' AND 'tp3' (bot layer considers the trade over), _exit_at_48h, _maybe_retry_overdue_48h_exit, panic, _market_close_now (SL -2021 path and SL give-up), _enforce_position_matches_signal (wrong side: close whole -> verify -> cancel;
     oversized same side: trim only, NOTHING cancelled - the closePosition SL and intended-size TPs stay valid). _finalize_close unchanged (flat by construction). tools/testnet_e2e cleanup calls the guarded function after its own close.
  4. BEHAVIOUR CHANGE (Ahmed's decision): on a bot-layer SL/TP3 the real position is now closed at market right away (before: it rode on to the exchange's futures-anchored SL). This can only close EARLIER (reduceOnly).
  5. Duplicate alerts: per-signal reconcile claim (leaf lock, memory only, no network inside, `_reconcile_claims`; a claim older than RECONCILE_CLAIM_MAX_SECONDS=90 is taken over so a hung pass cannot starve the SL watchdog); a pass that finds the signal claimed skips.
     "SL restored automatically" alert only when THIS call placed the SL (`_ensure_sl(placed_out=)`); found-by-lookup / -4116-match paths are silent.
  6. /status: the SL on the live and testnet rows is the futures-anchored SL (trades._futures_anchor), not the spot SL.
- Tests: tests/test_sl_never_cancelled.py (38, run on testnet AND live ctx; 34 failed on the old code), chunk 7. tests/test_execution.py: 19 old tests changed on purpose - 6 asserted the OLD order (cancel strictly before the close, 'sweep after') = the bug, now assert close -> cancel;
  others used a static fake position that never goes flat after a close (new helper `_closing_position`) or counted order attempts (a failed close is now retried once: 2 attempts). No assertion about safety was weakened.
- T0.5 safety review (agent): NO BLOCKERS; fixed: (1 MEDIUM) a held claim could delay the SL watchdog -> watchdog calls _reconcile_one(force=True) and the takeover default is 30 s (< SL_PROTECTION_DEADLINE 60 s, asserted); (2) claim token, a stale pass cannot release a newer claim;
  (3) retry close uses a fresh time-suffixed id (a spent deterministic id made the retry a silent no-op); (4) a wrong-side correction ends the reconcile pass (no SL/TPs placed on a flat account); (5) give-up-close-failed URGENT alert once per episode; e2e tool checks the cancel result.
  Accepted/noted: on_bot_event runs under trades.LOCK (bot.py:~771, as before) so the close+verify (~4 REST calls) now happens under that lock - the SL watchdog does not take trades.LOCK.
- T0.5 gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 115 | c7 263 | fuzz 1+1, failed 0; guard files 23 pass. NEW SIM INVARIANT (FakeExchange.sl_cancel_under_position): on origin/master's execution.py it FAILS at 3% (testnet AND live, e.g. BTCUSDT-2026091520-SL cancelled with an open position),
  with this branch it is 0/0. G2 3%: SIGNALS=1206d05e39b106e0 OUTCOMES=68e59f511b834cd9 n=368, bot-closed 361, testnet 293/288 (never finalized 0), live 118/118, max s w/o SL 10, flips 0, phantom 0, SL-cancelled-under-position 0/0.
  G2 10%: SIGNALS=2f6cadffd3548555 OUTCOMES=81096ca770d98040 n=357, bot-closed 352, testnet 144/142, live 110/110, max s w/o SL 10, flips 0, phantom 0, 0/0.
  Fingerprints DIFFER from the T0.4d master results (3%: 244b968d489d4e96/d97058bc03644e9f n=366; 10%: 2ae535772b877383/e3a800e0a02f3f20 n=353) - EXPECTED, not proven by a controlled run: the intended behaviour change (bot-layer SL/TP3 now market-closes the real position) alters live/testnet fills, which shifts
  occupancy and later signals. No toggle exists to turn the new close off for an A/B (by design); the evidence is the invariant above plus all counts/invariants holding.

### Task B - Spot 418 bans: delayed first fetch + one Retry-After wait (2026-11-13; branch rm/B-fetch-delay-retry-after from origin/master)
- Evidence (diagnosis above): first spot request at :00 already shows used-weight ~2200 (another tenant on the shared Railway IP); Retry-After 183-1143 s.
- Change: hourly loop only (`_HOURLY` flag): `_wait_for_fetch_window()` after run_exchange_maintenance/expire_pending/_retry_pending_edits and BEFORE refresh_universe (first spot request) waits until :03:00-:05:00 (FETCH_START_MIN_SECOND=180 + jitter 0..120). SIGTERM during the wait ends the cycle. RUN_NOW/tests never wait.
  `fetch_all`: a RateLimited whose Retry-After <= RETRY_AFTER_WAIT_MAX_SECONDS (300) is waited out ONCE per cycle (same ban only; all workers wait for the same end), then that symbol is retried once; a second/different ban or a ban > 300 s aborts as before. The deadline is extended by the wait only (FETCH_MAX_SECONDS stays 240); the main loop re-reads the extended deadline.
  Retries go through binance._get -> _raise_if_backing_off, so no request is ever sent during a ban.
- Trade-offs (accepted): bot-layer follow-up/new signals run ~2-4 min later each hour (+ up to 5 min during a ban); _CYCLE_RUNNING (only /restore reads it) stays true that long. Exchange SL/TP/reconcile/watchdog are unaffected.
- Review (safety-reviewer): no blockers; fixed the deadline-extension-vs-main-loop timeout and SIGTERM-during-wait; added tests (real-sleep deadline test, maintenance-before-wait order, SIGTERM).
- LOGGED, NOT FIXED: the 0.3R "price moved against the signal" entry guard (execution.py `_execute_entry_inner`) is ctx-generic and applies to LIVE and testnet alike (tests/test_live_confirm_auto.py asserts live skipped_price_move). It compares to the :00-candle-anchored entry, so with entries now ~3-5 min later it will skip somewhat more often; watch `skipped_price_move` counts after deploy.
- Gates: G1 c1 195 | c2 175 | c3 102 | c4 117 | c5 223 | c6 115 | c7 275 | fuzz 1+1, failed 0 (new tests fail on old code). G2 3%: SIGNALS=1206d05e39b106e0 OUTCOMES=68e59f511b834cd9 n=368 (== T0.5; the sim calls run_cycle directly so it does not exercise the delay/wait), testnet 293/288, live 118/118, flips 0, phantom 0. G2 10% SKIPPED by Ahmed's decision (same reason; the first attempt was also reaped for low memory). G3/G5/G6/G7 n/a. G4: guard tests 23 pass; live-write grep 0 new (one docstring hunk header only); secrets grep 0 (only the existing `import secrets` context line); Arabic diff lines 0.
- After deploy: log shows "waiting Ns before the first market-data request" at the top of each hour; first spot request lands :03-:05; count 418s per day (was ~every hour).

### T1.1 - Futures dataset + training pipeline (design approved by Ahmed 2026-11-12, written BEFORE coding; branch rm/T1.1-futures-dataset from origin/master 1766b43)
Constraint: Ahmed's PC has 8 GB RAM. Heavy builds run as a separate Railway job service; the PC runs only "small mode" (< 2 GB).
Files (all new; the live bot is not touched): `universe.py` (shared definitions), `futures_data.py` (data.binance.vision fetcher), `train_futures.py` (staged pipeline + CLI), `railway.job.json`, tests.
No new dependency: caches/shards are `.npy`/`.npz` (allow_pickle=False), NOT parquet (no pyarrow in requirements; adding it would fatten the live bot image).
1. DATA SOURCE (Ahmed's change): monthly + daily zips from data.binance.vision (USD-M futures klines 1h), sha256 verified against the .CHECKSUM file; symbol list from the bucket listing, so
   DELISTED perpetuals are included (no survivorship bias). REST (public fapi klines, throttled to ~25% of the weight limit, abort on 429/418) only for the last bars the archive does not
   have yet. Monthly files are immutable -> cached forever; reruns fetch only new months. Exclusions: stablecoin bases, non-COIN underlyingType (current symbols, public exchangeInfo;
   delisted symbols cannot be classified -> kept), median ATR% < 0.3%, < 2000 bars. Quote volume is used as `volume` (roadmap).
2. STAGES (each = one coin or one time-chunk; resumable; peak-RSS guard MAX_RSS_MB default 3500, aborts cleanly):
   A fetch (per coin, ~0.3 GB) -> B base features per coin: coin_features (UNCHANGED live code); write 6 xs base planes + vol24 into a float64 memmap panel [7, hours, coins] and a float32
   shard of the vol24 >= 5M$ rows (~0.7 GB) -> C cross-section over 1000-hour chunks of the panel (~0.2 GB) -> D add xs columns to each shard (~0.5 GB) -> E train: preallocated float32 matrix,
   hour%3 sampling, same LightGBM recipe, thr = 95th pct of in-sample prediction (~1.5-2.5 GB est.). These are estimates, to be replaced by measurements.
3. SHARED DEFINITIONS (`universe.py`, ONE place, used by training AND live): vol24 = trailing sum of the last 24 CLOSED 1h futures quote-volume bars (incl. the current closed bar);
   train eligibility vol24 >= 5M$; breadth/mkt_ret24 population vol24 >= 1M$; rank population = every coin with a valid value at that hour (any volume); one function `xs_chunk` does the
   math for a 1000-hour chunk (training) and for a single hour (live). EXPLICIT DIFFERENCE vs today: the live SPOT bot's universe is the spot 24h TICKER quoteVolume >= MIN_VOLUME_USD (5M$);
   the futures model uses FUTURES closed-bar trailing-24h quote volume. G3 parity tests: single-hour call == full-history call row for row; with the 1M$ mask disabled it equals
   features.cross_sectional (the spot function) exactly; vol24 comes from the same function in training and live. CONSEQUENCE FOR T1.3 (live side): to rank like training, the live futures
   model needs 1h klines for ALL trading USD-M perps each hour (not only vol >= 5M), ~550 symbols x ~250 bars - to be designed and measured in T1.3, not now.
4. SMALL MODE: `python train_futures.py --small`: fixed 20 liquid coins (list in the repo), 1 year + 90 d warm-up, own dir DATA_DIR/small, prints peak RSS per stage. Correctness only,
   never a performance claim.
5. RAILWAY JOB (Ahmed creates the service when told it is ready): own volume /data; start command `python train_futures.py --mode full`; config file `railway.job.json` (restart policy NEVER,
   no restart loop); AUTO-DEPLOY MUST BE OFF for that service (or watch paths set) because a master push would otherwise start a full run; second line of defence: JOB_ENABLED must be `true`,
   else the script exits immediately. Env: DATA_DIR, JOB_ENABLED, JOB_MODE, YEARS, MAX_RSS_MB, NUM_THREADS, optional RESEARCH_TG_TOKEN/RESEARCH_CHAT_ID. NEVER set any Binance key/secret
   (live, read-only, testnet), the live Telegram token, HEALTHCHECK_URL, BACKUP_CHAT_ID, RESTORE_VIA_TELEGRAM. The code refuses to start if any is present; guard test: public endpoints only,
   no signed client, no order literals, never imports bot.py. Memory cap 4 GB (refine from small-mode measurements).
6. HAND-OFF: first manual runs = tar.gz of model+meta+report to a private Telegram chat. Bots cannot read other bots' messages, so the automatic monthly flow needs a Railway Bucket (S3):
   job = write-only creds, bot = read-only, no Binance keys. Decide in T1.2 (not built here).
Scope of this first session: pipeline + small mode + shared definitions + tests + measurements. The walk-forward reproduction (+0.125R reference) and its pre-registered criteria come next,
after the small-mode numbers.

### Logged 2026-11-13
- T0.4d CONFIRMED on real Binance testnet: /e2e passed 17/17; the dead-TP restore worked (re-placed under a `-g1` id). The cancelled order's REAL query_order fields include
  executedQty=0.0000 and status=CANCELED - this confirms the response shape the dead-id logic relies on (status + executedQty partial-fill guard).
- ROADMAP addition (Ahmed): T1.2 and T1.3 must support up to 3 challengers at once (registry, shadow tracking, /shadow display), each isolated from the others and from the live cycle.
- ROADMAP addition (Ahmed): new T1.7 "Challenger factory" after T1.4 - monthly job trains a small FIXED pre-registered set of variants (max 3: e.g. 4H timeframe, funding/liquidation features,
  wider universe), all in shadow; promotion = the T1.4 strict test corrected for multiple variants; Ahmed approves. Built later.

### T1.1 small-mode result (2026-11-13; branch rm/T1.1-futures-dataset, origin/master merged)
- Real run on the PC against data.binance.vision (public, no keys): `python train_futures.py --mode small` = 20 coins, ~1 year + 90 d warm-up, 10,920 grid hours, 58,080 training rows, matrix ~43 MB, version fut-20261110-small, exit 0.
  Peak RSS per stage (own process each, guard MAX_RSS_MB 1800): A fetch 151 MB (142 s, mostly download) | B features 184 MB (3.4 s) | C cross 126 MB (0.2 s) | D assemble 118 MB (1.0 s) | E train 242 MB (4.7 s). Max 242 MB << 8 GB PC; full-mode extrapolation is NOT done (do it before the Railway job).
- Fixed the 2 failing tests: (1) no-lookahead test compared runs whose universe differed (cut left CCC < MIN_BARS so the rank population changed) - cut moved to 2500 h and the test now asserts identical universes; with the same population features+xs are identical. (2) source-guard test tripped on the FORBIDDEN_ENV tuple naming the keys - the tuple is stripped before scanning. 35 tests pass. Added `reset_if_grid_changed` (+test): resume never reuses raw/shards/.done under a different window/coin list (archive cache kept).
- Gates: G1 chunk 7 310 pass (incl. train_futures; chunks.py updated), G3 no-lookahead/meta/xs tests 8 pass, G4 guard tests 23 pass; the diff touches NO bot/execution file (only new files universe.py, futures_data.py, train_futures.py, railway.job.json, tests, docs) so G2/G6/G7 n/a, G5 = the table above.
- no-lookahead-reviewer: NO bar-t+k leak in features/labels/htf joins/BTC alignment/xs_chunk/vol24/futures_data. OPEN ITEMS before the full mode / walk-forward reproduction (decide with Ahmed; NOT fixed here):
  1. HIGH universe filters use whole-window info (MIN_BARS 2000, median ATR%, gaps>1%): survivorship + rank population conditioned on future survival (live uses MIN_BARS 1000 on what it sees). Same style as train.py's filter, so parity with the spot model, but biased for new listings. Fix = causal rule (bars so far / trailing median ATR%).
  2. HIGH warm-up skew: training computes features on the full history (27k bars), live on >=1000 bars; supertrend/bars_since_flip/EMA200 are path-dependent. Needs a live-window parity test (features on a[:t+1] vs a[t-999:t+1]) and either truncating training to the live window or a longer live window.
  3. MED gap_fill fabricates flat zero-volume bars live never sees; tail gaps uncounted; REST-tail failures silent.
  4. MED labels for delisted coins near their last bar are censored (biased to quick barrier hits); drop rows within 48 h of a coin's own end.
  5. MED no validation split/embargo (threshold = in-sample 95th pct, like train.py); T1.2+ must purge >= 48 h.
  6. (fixed above) stale resume. 7. LOW float32 vs float64 threshold skew test. 8. LOW T1.3 must use U.vol24 on futures bars, not the spot ticker, and cross_sectional_futures for the live rank population.

### T1.1b - Causal universe + train==live parity (2026-11-13; branch rm/T1.1b-causal-parity from origin/master 9f4d52d)
Fixes the T1.1 no-lookahead review items 1-8. Small mode only (full mode NOT run).
- 1 Causal universe (universe.py shared defs, train_futures.py stage A/B): no whole-window coin filter any more (MIN_BARS 2000 / median ATR / gap% removed). A coin-hour is in the rank+breadth population iff it has >= MIN_AGE_BARS=1000 bars so far (== live config.MIN_BARS) and its bar is real (not synthetic); a TRAIN row additionally needs vol24 >= 5M$, a trailing 720-bar median ATR% >= 0.3% (NaN until 168 values), no gap taint, full label horizon. Only stablecoins / non-COIN underlyings are excluded by name. Delisted coins stay until their own last bar. Test: the cut-run no-lookahead test now cuts at 2300 (CCC 1900 bars, which the old filter dropped) and asserts identical universes + identical features/xs.
- 2 Censored labels: rows with hidx > coin_last_bar - 48 dropped (`horizon_ok`); test on the delisted coin. end_ms now from valid & horizon_ok.
- 3 Gaps: fill_gaps returns an 8th flag column; synthetic bars are NOT in the rank/breadth population (panel NaN there) and every row with a filled bar in [i-300, i+48] is dropped (`gap_taint`; 300 = the NaN warm-up span, 48 = label horizon). Test: 5-hour hole in one coin.
- 4 Warm-up parity - MEASURED (tools/warmup_parity.py, real small-mode data, random coin-hours, features from the full history vs the last WINDOW bars up to t):
  window 2500 (live WINDOW_BARS), 300 samples, seed 21: EVERY feature differs by <= 1e-6 except the 12h-timeframe ones: h12_st_age max 0.18 bars (mean 0.004; 14/300 samples differ), h12_rsi14 max 3e-5, h12_adx max 9.4e-4, h12_dist_ema50 max 6.8e-3 (mean 1.1e-3, 0.3% of its std), h12_ret6 1e-6. (200 samples seed 11: h12_st_age max 0.53.) d_ema200/ema200_slope/btc_d_ema200/h4_dist_ema50 <= 6e-10. st1_*, h4_st_*, bars_since_flip, adx, ... identical.
  window 1000 (= live MIN_BARS, for comparison only): d_ema200 2e-3, h4_dist_ema50 1e-3, h12_adx up to 5.7, h12_st_age up to 3.8, h12_dist_ema50 0.51 - material, but a coin with < WINDOW bars has full history == window (bit-identical, tested), so this only bites if the live window were shortened.
  DECISION: not material at 2500, so training keeps the full-history features (no recompute cost); pinned by tests/test_warmup_parity.py (tolerances above, config.WINDOW_BARS >= 2500, MIN_AGE_BARS == config.MIN_BARS). If WINDOW_BARS is ever lowered, re-run the tool and fix then.
- 5 Purge/embargo: `purged_train_mask(hidx, test_lo, test_hi)` (strict: label window cannot touch the test fold; EMBARGO_HOURS=48 on both sides), recorded in meta (embargo_hours, min_age_bars). stage E has no split so it is NOT applied there: **T1.2/T1.4 walk-forward MUST call purged_train_mask (>= 48 h)**.
- 6 float32/float64: LightGBM casts to float32 internally - on the real small-mode model, 192,560 rows: max |dp| 0.0, 0 threshold-decision flips for L and S; test added. **T1.3 input requirement (logged)**: feed the futures model U.vol24 on closed FUTURES bars (not the spot 24h ticker) and the population/ranks via U.cross_sectional_futures with the same age/real-bar rule (bot.py still uses the fixed TRAIN_SYMBOLS reference + cross_sectional_vs_reference, no vol24 mask for breadth/mkt_ret24: needs a bot-side parity test when T1.3 wires it).
- Small-mode real run (fresh workdir, archive cache reused): 56,450 training rows (was 58,080: -2.8% from the causal filters); peak RSS A 117 | B 184 | C 126 | D 116 | E 242 MB (A is lower only because downloads were cached).
- no-lookahead-reviewer: NO leaks. Known/accepted: (a) dropping the last 48 bars of a delisted coin is still survivorship-like (conservative: removes delisting-crash rows); the alternative (label to the last bar as a settlement) is a T1.x decision; (b) gap/horizon filters use the future only to DROP training rows, never to define the population; the 300 bars after a gap stay in the rank population with gap-distorted features while dropped from training (minor); (c) the trailing-ATR filter is training-only by design.
- Gates: G1 chunk 7 319 pass (new tests: 6 in test_train_futures, 4 in test_warmup_parity; chunks.py updated), other chunks untouched (no bot/execution file changed); G3 no-lookahead/meta/xs tests pass + reviewer above; G4 guard tests 23 pass, no live-write/secret change; G2/G6/G7 n/a; G5 = RAM table.
- Logged: new ROADMAP T0.7 (live "position flat?" check ~60 s using the T0.5 reconcile claim; low priority).

### T1.1c - Spot live window vs full history (2026-11-13; analysis only, no bot change; branch rm/T1.1c-spot-window-parity)
- Live bot fetches config.WINDOW_BARS = 2500 closed 1H bars per coin per cycle (config.py:36; bot.py:257 fetch_all -> binance.klines(s, config.WINDOW_BARS), binance.py:256 pages 1000 per request = 3 requests/coin/hour); minimum to score a coin is config.MIN_BARS = 1000 (config.py:35; bot.py:903, 926). train.py trains on the full ~3 y + 90 d history (train.py:16-24).
- Measured on SPOT data (data.binance.vision spot archive, 20 coins, 2024-05..2026-10 = 21,936 bars each, tools/warmup_parity.py, 2 x 300 random coin-hours, window 2500 vs full history, the 57 base features of models/meta.json; the 8 xs_* inputs are 6 of those base columns, which agree to <= 1e-9): everything <= 1e-6 except h12_*: h12_st_age max 0.44-0.48 bars (mean 0.005-0.010), h12_dist_ema50 max 0.005-0.0075 (mean 0.001), h12_adx max 8e-4, h12_rsi14 max 5e-5, h12_ret6 1e-6.
- Effect on the model (bundled 57-feature spot model in models/; the deployed xs1-ref 65-feature model is not on this PC): 600 random coin-hours, score full vs window: L max |d| 0.039 (mean 0.0004, score std 0.16), S max |d| 0.024 (mean 0.0002); 0 threshold-decision flips (66 rows above threshold).
- Conclusion: NOT material at 2500 bars; no bot change and no kline cache needed for the spot bot. (At 1000 bars the h12 features are materially off - see T1.1b - so WINDOW_BARS must not be lowered below 2500.)

### T1.1d - First full run = build + walk-forward reproduction (branch rm/T1.1d-walkforward-report from origin/master 4aef496)
PRE-REGISTERED 2026-11-13 BEFORE any walk-forward number exists (never edited afterwards; a change = a new experiment):
- Hypothesis: a futures-trained model (train rows vol24 >= 5M$) traded on vol24 >= 10M$ reproduces the research reference +0.125 R/trade, maxDD -17.6% (ROADMAP T1.1).
- Protocol (stage F of train_futures.py, one command, runs after the build): expanding train window from the end of the 90-day warm-up; first test fold starts after 365 days of training data; then quarterly folds (91 days; a last fold >= 30 days is kept); each fold re-fits L and S with the train.py recipe (PARAMS, 150 rounds, per-coin stride 3, labels SL 2 ATR / TP 4 ATR / 48 h, label cost 0.0008), thr = 95th percentile of the TRAIN predictions only; train rows hidx + 48 < test_lo (purge >= 48 h, `purged_train_mask`); xs ranks/breadth/mkt are the T1.1b causal ones. Test rows: all rows of the fold. Signal: long if pL >= thrL, short if pS >= thrS (both: the larger pred/thr). Trade tier: vol24 >= 10M$ primary, >= 5M$ secondary.
- Portfolio sim: cap 5 concurrent, one position per coin, entry at the open of the bar after the signal bar, exit after HL/HS bars (labels), risk 0.25% of equity per trade (compounding), priority = larger pred/thr, maxDD on the exit-ordered equity curve.
- Report: per tier: signals (uncapped) and portfolio (capped): n, mean R, SE, win %, PF, trades/month, maxDD, by calendar year, by half-year, long/short, avg hold.
- Reproduction criteria (my choice, flagged for Ahmed to veto BEFORE the run): "reproduced" iff portfolio mean R on tier >= 10M is in [+0.075, +0.175] AND portfolio maxDD in [-25%, -10%]. Outside that: NEEDS DECISION, no tuning to match. Secondary (report only): mean R > 0 in >= 75% of half-years; |diff| < 2 SE = "no evidence" wording.
- Known limits stated up front: costs are the label's flat 0.0008 (no per-coin spread model for futures exists in the repo); priority ordering is my assumption (bot's ordering for futures is not defined); SE of uncapped signals ignores overlap between consecutive hours (portfolio numbers are the headline); the "trained on all coins -> +0.036R" comparison is NOT run here; data window = YEARS=3 (+90 d warm-up) so ~2 test years, 4 half-years (< the 5 the skill asks for).
- Small mode runs the same code with 120-day min train and 30-day folds: CORRECTNESS ONLY, never a performance claim.
- [2026-11-13 post-restart recovery] Stage F code (wf_futures.py, tests/test_wf_futures.py, train_futures.py hook, chunks.py registration) found intact after a PC restart; 12 tests pass; committed as WIP. Gates NOT yet run.
- Step 2 DONE: chunks --check OK (72 files); chunk 7 331 passed 0 failed; guard files (execution_guard, telegram_secrets, symbol_ownership) 23 passed.
- Step 3 launched (no-lookahead-reviewer on stage F, running); step 5 evidence gathered read-only: railway.job.json has no networking/static-IP setting (static outbound IPs are a dashboard-only service setting); guard = exact-name FORBIDDEN_ENV, test_credential_guard_ignores_railway_injected_variables_but_still_trips_on_ours covers RAILWAY_* (passes); .dockerignore excludes .env/state/tests.
- Step 3 DONE: no-lookahead-reviewer on a420cd4: NO LEAKS. Warnings: (1) test rows are filtered by forward gap/delist filters (optimistic bias, disclosed; read rows_dropped_future %); (2) equity compounds at previous-exit equity (approximation); (3) `hidx < t_lo` term is the only thing removing post-test rows from the train mask (correct today); (4) in-sample 95th pct thr -> OOS signal rate probably < 5%, drift flag only fires > 15%; (5) missing causality tests. Protocol deviations: priority is (pred-thr)/|thr| not pred/thr (same ranking when thr>0; check thr>0 per fold in wf_folds.json); report breakdowns lacked SE/win and the secondary criterion. FIXED in report/tests only (results and criteria untouched): SE/win in by-year/half, SECONDARY line, NOTE line, 2 new tests.
- Step 4 in progress: stage F on old state/small failed: KeyError 'V' - shards in state/small predate the V/HL/HS arrays (stale build, not a code bug yet). Rebuilding B..F in small mode.
- Step 4 DONE: root cause of the stage F failure = state/small shards were built before V/HL/HS existed AND run_sig schema (=2) did not change, so a resume silently reused the stale shards. FIX: run_sig schema bumped to 3 (stale builds are now discarded on resume; archive kept). Rebuilt A(cached)..F in small mode: all stages ok, stage F 15 s, peak RSS 299 MB, 8 folds, report prints (small mode: correctness only, verdict ignored). Re-gate after the fix: chunk 7 333 passed, guard files 23 passed. wf_folds.json (SMALL data, 120 d min train): thr_L is NEGATIVE in folds 0-1 (-0.305, -0.110) -> fold 0 signal rate 100% (drift warning fired for fold 1-based 1); thr_S > 0 always; signal rates 4.7%-14% in folds 2-7. With the full 365 d min train this should not happen, but a thr <= 0 would make 'pred/thr' priority meaningless (we use (pred-thr)/|thr|, same ranking when thr > 0). CHECK wf_folds.json thr_L/thr_S > 0 and signal_rate in the full run BEFORE reading the verdict.
- T1.1d RAILWAY CHECKLIST (Ahmed does these in the dashboard; I change nothing on Railway):
  1. New SEPARATE service (never the bot service) from this repo; config-as-code path = railway.job.json (builder Dockerfile, startCommand `python train_futures.py --mode full`, restartPolicyType NEVER, 1 replica). The Dockerfile CMD is `python bot.py`, so if the job service is NOT pointed at railway.job.json it would start the BOT: verify the start command shown in Settings before deploying.
  2. Static outbound IPs / any networking add-on: leave OFF on the job service (nothing in the repo enables them; it is a dashboard-only setting). The job only calls public endpoints (data.binance.vision, its S3 listing, fapi.binance.com public klines): no key, no IP allow-list needed.
  3. Variables on the job service: DATA_DIR=<volume mount path>, JOB_ENABLED=true, optional YEARS (default 3), MAX_RSS_MB (default 3500), NUM_THREADS (default 2). Must NOT be set: BINANCE_*_API_KEY/SECRET (live, testnet, live-trade), TELEGRAM_BOT_TOKEN, HEALTHCHECK_URL, BACKUP_CHAT_ID, RESTORE_VIA_TELEGRAM (the job exits at start if any is present; exact-name check). Railway's own RAILWAY_* variables do not trip it (tested).
  4. Attach a volume to the job service (state/full holds the resumable build; without it a restart loses everything). Size: estimate before the run from small mode x coins (~500+ coins x 3 y) - not measured yet; confirm free disk.
  5. Memory: plan limit must exceed MAX_RSS_MB 3500 + headroom; the guard aborts cleanly with exit 3 and the state stays resumable (rerun the same command).
  6. After JOB_ENABLED=true and one deploy the job runs once (policy NEVER). Read the log: the report at the end of stage F; copy it to PROGRESS. Then set JOB_ENABLED=false / remove the service to stop cost.
  7. Do not run before Ahmed has checked the pre-registered protocol/criteria against the research reference.
- Ahmed approved protocol + criteria (priority (pred-thr)/|thr| accepted; the reference used pred-thr). Added report-only line RISK 1.0% (maxDD + final equity, same trade list, not a criterion) and test_old_schema_build_is_discarded_on_resume_even_with_the_same_window (fails on schema=2, passes on 3). Chunk 7 re-run.
- [2026-11-14] RAILWAY RUN 1 FINDINGS (stage A ok 913 symbols; stage B failed at ~551/902). FIXED:
  1. Non-crypto perps in the universe. ROOT CAUSE: fd.fetch_underlying_types kept only contractType == PERPETUAL, but Binance lists stocks/ETFs/commodities/FX as TRADIFI_PERPETUAL (237 symbols, underlyingType EQUITY/HK_EQUITY/KR_EQUITY/CN_EQUITY/COMMODITY/FX/PREMARKET), so they were absent from the dict and the default 'COIN' let them in. Now all contract types are returned, a TRADIFI contract claiming COIN counts as non-crypto, and a failed lookup in full mode raises (it used to print 'classifying nothing'). Delisted symbols are not in exchangeInfo: U.NON_CRYPTO_DELISTED = FOOTBALLUSDT, BLUEBIRDUSDT (found by diffing the archive listing against exchangeInfo: 30 delisted, 28 are crypto tokens that stay). Today's counts: archive 918 symbols, 239 current non-COIN (incl. INDEX BTCDOMUSDT/ALLUSDT/DEFIUSDT and PREMARKET), +2 delisted baskets, +stablecoin bases. Stage A now prints excluded symbols per reason and the kept-but-unclassifiable delisted list; universe.json has them. Future delisted TradFi perps must be added to NON_CRYPTO_DELISTED (the stage A 'kept but not in exchangeInfo' list is where they would show up).
  2. Stage B crash. ROOT CAUSE (reproduced): features.coin_features raises ValueError (operands could not be broadcast) for < 168 bars; NUUSDT (onboarded 2026-11-12, 45 bars) sorts right after NOWUSDT/NTRNUSDT/NULSUSDT, i.e. j=551..555. Fix: coins < 168 bars (U.MIN_FEATURE_BARS, pinned by a test) get an empty shard (they can never have a valid row nor be in the rank population: value-preserving); ANY other per-coin exception is printed with its full traceback to stdout, the coin gets an empty shard + NaN panel plane + marker failed=..., is counted (stage_B.json, summary table, UNIVERSE line of the stage F report) and is retried on every rerun. BTCUSDT failing, or > max(10, 2%) coins failing, still fails the stage (systematic bug).
  3. RuntimeWarnings: run_stage filters RuntimeWarning only (printing, not values; test compares features with/without).
  4. Diagnostics: the child printed nothing on exceptions (run_stage only stored the message in stage_X.json - hence no 'Traceback' in the log). Now run_stage prints the traceback to stdout (also stored in stage_X.json), the parent redirects child stderr to stage_X.stderr and on failure prints exit code (hints OOM for -9/137), the last unit being processed (stage_X.last, written before each coin/chunk), the recorded error+traceback and the stderr tail.
  5. Resume: (a) universe change => build_hash.json mismatch (or shards without a hash, which is what the Railway state is) discards shards/panel/ranks/models, keeps raw/ + archive cache; (b) stage B drops every .full.npz, ranks/breadth/mkt, models_fut and stage_C..F.json before rebuilding any coin; stages C/D refuse to run on a partial B; (c) FOUND while checking resume: full mode used end_ms = now (hourly), so a rerun changed run_sig and silently discarded ALL raw/shards ('finished units are kept' was false). pin_resume_window now reuses the window of an unfinished run (stage F not ok, same mode/years/coins).
  Gates: chunk 7 349 passed (18 new tests), guard files + G3 (no_lookahead, features_meta, xs_reference_population, cross_sectional) pass, chunks --check OK (no new test file); diff touches no bot/execution file (G2/G6/G7 n/a). no-lookahead-reviewer: NO LEAKS; accepted warning: a failed coin is dropped from the rank/breadth population for all hours (mild skew, bounded by the 2% limit, visible in the UNIVERSE line; zero failures expected). Its LOW items (NaN plane for short coins, drop models_fut on rebuild, C/D require complete B) fixed + tested. Open for T1.3: the live side must apply the same U.classify_symbol to its rank population.
RESUME FROM: Ahmed pushes `git push origin rm/T1.1d-walkforward-report:master`, then sets up the Railway job per the checklist and runs the full job.

### T0.5b - live never closed on a bot-layer SL/TP3/48h (branch rm/T0.5b-live-bot-events from origin/master 8bf1b3f)
INCIDENT LTCUSDT-2026111315 (live, 2026-11-13): bot.py fed bot-layer events only to the testnet engine (execution.on_bot_event, default ctx; live_on_bot_event existed but had NO caller) -> live rode to its exchange SL (-1.00R vs testnet -0.64R); the bot-layer-closed signal moved to STATE['closed'], /status listed only STATE['open'] (invisible) while _tracked_open/_live_exposure_count (open+closed) still counted it toward MAX_OPEN_LIVE; nothing alerted.
- Implemented (uncommitted until the WIP commit): (1) bot._dispatch_bot_event: live first, then testnet, each own try/except, the ONLY on_bot_event call site; (2) /status uses execution._tracked_open; (3) bot._exchange_active keeps a signal with live/exec status open|entering in STATE['open'], trades.update not run on remaining<=0; (4) execution.check_hidden_positions at the end of reconcile (hidden / stuck / orphan, deduplicated, re-armed), sig[{p}_seen_amt]; (5) tests/test_long_run_simulation.py: invariant "after every bot-layer exit BOTH fake exchanges are flat by the end of that cycle (+1 cycle for an injected fault) or an alert naming the symbol was sent" + SIM_LIVE_BASIS (live fake trades spot*(1+A*sin(2*pi*i/150)), default A=0.4%, 0 = old behaviour); (6) tests/test_bot_event_dispatch.py (18 tests, chunk 7).
- Evidence so far: master + invariant, basis 0: PASSES (361 exits, live_checked 6) - the old sim could not reproduce the incident (no basis => exchange SL fires in the same candle). Hence SIM_LIVE_BASIS. G1 on the branch: c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 366(+1) fuzz 1+1 failed=0. safety-reviewer: no blockers (LOW: live close runs under trades.LOCK; 'entering' + bot exit leaves the position to its exchange SL but the stuck alert fires).
- A memory-pressure kill stopped the master+basis run once (machine low on RAM): run G2 ONE at a time, close other apps.
- G2 RESULTS (2026-11-14). Sim change: live fake trades a STEPPED futures basis (+SIM_LIVE_BASIS, default 1.5%, for 50 cycles, then 0; a 0.4% sinusoid still passed on master) + invariant counters; the "alert excused" rule counts only texts with the alert marker 🚨 naming the symbol (my first version also accepted the bot's own "hit SL" notice and wrongly excused 9 of 10 violations).
  * MASTER (origin/master 8bf1b3f + new sim, 3%): FAILS the new invariant - 10 violations, e.g. "ETHUSDT-2026101219 bot-layer sl at cycle 973 but the live position is still OPEN and no alert was sent" (also LINKUSDT, SOLUSDT, ...). live_open_at_exit 11, nonflat at check 10. (Basis 0 / 0.4% sinusoid: master PASSED, i.e. the old sim could not see the incident.)
  * BRANCH 3%: PASS. SIGNALS=7ea6a5a040b6bbbf OUTCOMES=b5f790c1d2d92534 n=363; exits checked 357 (live open at exit 12, nonflat at check 0; testnet 40/0, alert_excused 0); testnet closed 278 open 4; live closed 116; flips 0; phantom 0; SL cancelled under position 0/0; max open live 5; max s w/o SL 10.
  * BRANCH 10%: PASS. SIGNALS=54e43daca8a6e570 OUTCOMES=3b4fb5826aee3b89 n=353; exits 347 (live 12/0, testnet 19/0); testnet closed 148 open 2; live closed 114; flips 0; phantom 0; SL cancelled 0/0; max open live 5; max s w/o SL 20.
  * Fingerprints are NOT comparable to the earlier baselines (new basis => different live fills). Same-sim master vs branch at 3%: master SIGNALS=56ff6d5c0c7c9836 OUTCOMES=a6ea3c133831d4f2 n=363 vs branch 7ea6a5a0.../b5f790c1... n=363; they differ because on the branch live now closes on bot-layer exits (frees symbol/slot earlier) and bot-closed signals with a real position stay in STATE['open'].
  * Final G1: c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 367 fuzz 1+1, failed=0; guard files 23 pass; chunks --check OK. G3 n/a (no feature/label change); no secrets/network change; ../master_wt removed.
- KNOWN LIMITS (documented, not fixed): the live close runs under trades.LOCK (a rate-limited exchange delays /status and /panic meanwhile); a signal that exits at the bot layer while live_status is still 'entering' is not closed by the event - the exchange SL/TPs still protect it and the 'stuck' alert fires; hidden_alerts/seen_amt are written outside the lock (like the existing reconcile fields; worst case a skipped check).
- T0.5b pushed; /e2e passed (Ahmed, 2026-11-14).

### T1.1d - FULL RUN RESULT + DECISION (2026-11-14, Railway full job, stage F report)
Report numbers as relayed by Ahmed (the full wf_report.txt text lives on the Railway volume / log; paste it here when available - NOT reproduced from memory):
- Verdict line printed: NOT REPRODUCED, solely because portfolio maxDD (tier >= 10M$) = -9.3% is slightly SHALLOWER than the pre-registered band [-25%, -10%]; the mean-R criterion held.
- Portfolio mean R (tier >= 10M$) = +0.137, SE 0.028, vs the research reference +0.125 (inside the pre-registered [+0.075, +0.175]); positive in 5/5 half-years (secondary criterion: >= 75% of half-years).
- Fold-5 threshold drift warning (signal rate drift flag fired for fold 5; the in-sample 95th-percentile threshold produces an out-of-sample signal rate far from 5%).
- Report-only 1.0% risk line: maxDD -33.1% (final equity in the report).
DECISION (Ahmed, verbatim): "ACCEPT as reproduced. Reason: the report's maxDD uses realised closes only (no mark-to-market), a different method from the reference; no model or parameter change." The pre-registered criteria text above is NOT edited; this is a recorded human override of the printed verdict, not a re-calibration.
FOLLOW-UPS (not now): (a) report a mark-to-market maxDD next to the realised-close one (equity curve on bar closes of open positions); (b) T1.2/T1.3 must handle threshold drift (e.g. threshold from RECENT predictions instead of the in-sample training percentile, and a monitored signal rate with an alert/hold when it leaves a band).
REPORT (pasted by Ahmed from the Railway log, 2026-11-14 10:32 UTC):
  tier >=10M PORTFOLIO n=2320 meanR=+0.137 SE=0.028 win=44% PF=1.25 /mo=97.0 maxDD=-9.3% total=+118% hold=21.7h
  by half: 2024H2 +0.235 (n=147) | 2025H1 +0.159 (526) | 2025H2 +0.112 (600) | 2026H1 +0.112 (676) | 2026H2 +0.151 (371)
  long n=667 +0.087 | short n=1653 +0.157
  tier >=5M PORTFOLIO n=2532 meanR=+0.095 SE=0.027 PF=1.16 maxDD=-10.6%
  folds thr_L 0.298/0.317/0.316/0.260/0.238/0.187/0.169/0.147, thr_S 0.426/0.455/0.437/0.331/0.312/0.273/0.248/0.235 (all > 0); fold 5 signal rate > 15%
  RISK 1.0%: maxDD -33.1%, final equity 1938% (0.25%: -9.3%, 218%)
  universe 665 kept, 253 excluded (197 EQUITY, 15 HK, 8 KR, 8 COMMODITY, ...); stage peaks: B 1341 MB, C 1699 MB, F 2816 MB; total ~39 min with cached fetch.

### T0.9 - /panic and /panic_live must never wait behind trades.LOCK (branch rm/T0.9-panic-not-behind-lock from origin/master ed03fe5)
- DONE: (1) bot._dispatch_collected_bot_events: run_cycle only COLLECTS bot-layer events under trades.LOCK (+ persisted sig['bot_event_pending'] for sl/tp3/time), dispatches them AFTER the release (live first, then testnet), clears the marks + saves under the lock; _redispatch_pending_bot_events() at the start of every cycle re-sends marks left by a crash (idempotent: the close re-reads the position). (2) bot._run_panic for /panic and /panic_live: live sets MANUAL first (no trades.LOCK needed), trades.LOCK.acquire(timeout=PANIC_LOCK_WAIT_S=3 s); acquired = old behaviour; not acquired = panic_fn WITHOUT the lock (reduceOnly + fresh read + verify-flat makes concurrent closes converge) + a daemon 'panic-followup' sweep that waits for the lock (started in a finally, so it also runs when the lock-free pass raises) and tells the operator to check /orders if it finds anything; the reply carries a note when it ran lock-free.
- Tests: tests/test_panic_not_behind_lock.py (chunk 7): run_cycle never dispatches inside a lock block (AST), dispatch runs with the lock FREE and marks cleared/saved under it, crash re-dispatch once, ACCEPTANCE "exchange blocks": the cycle thread sits in a blocked live close and /panic_live still completes (<5 s), lock held by another thread -> lock-free + follow-up, free lock = old behaviour, testnet /panic same path, MANUAL set first, follow-up runs when the lock-free pass raises. Mutation check: an unbounded lock wait makes the lock-held test fail.
- GATES: G1 c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 377 fuzz 1+1 failed=0 (c7 after the last small fix: see run); guard files 23 pass; chunks --check OK (74 files). G2 3%: SIGNALS=9cff4fd43ac92f5a OUTCOMES=a31458a646fc8c23 n=361, T0.5b invariant 355 exits (live 12 open at exit, 0 non-flat at check; testnet 38/0), testnet closed 271 open 3, live closed 116, flips 0, phantom 0, SL cancelled 0/0, max open live 5, max s w/o SL 10. G2 10%: SIGNALS=b38bbf257b758c14 OUTCOMES=72809f8e12c23365 n=355, 348 exits (live 13/0, testnet 18/0), testnet closed 152 open 4, live closed 114, flips 0, phantom 0, SL cancelled 0/0, max open live 5, max s w/o SL 20.
- FINGERPRINT vs T0.5b (3%: 7ea6a5a0.../b5f790c1... n=363; 10%: 54e43dac.../3b4fb582... n=353) CHANGED - EXPLAINED AND PROVEN: at SIM_FAULT_RATE=0 T0.5b (ed03fe5) and T0.9 give the IDENTICAL SIGNALS=7a24d209c5ad1cab OUTCOMES=0eff25fc48ad92b4 n=364 (358 exits, live 12/0, testnet 38/0 both). The only change at 3%/10% is the ORDER of calls that draw injected Telegram/exchange faults (engine dispatch now follows all per-signal messages), so faults hit different calls.
- safety-reviewer: NO BLOCKERS. Fixed: follow-up sweep started in a finally; follow-up message no longer claims it closed something. DOCUMENTED, not fixed: (a) the engines now mutate sigs outside trades.LOCK during dispatch, so a concurrent trades.save can hit "dictionary changed size" (swallowed by _safe_save, one 'save failed' alert, retried next save; no money impact) - follow-up: leaf lock or snapshot save; (b) an entry in flight ('entering', inside the cycle's lock) when a lock-free panic runs is only caught by the follow-up sweep after the cycle releases the lock (it IS protected by its own SL/TPs; MANUAL is already set so no new entry starts); (c) a failed sl/tp3 close is not retried (the T0.5b 'stuck' alert covers it); a re-dispatched 'time' event on a flat position can re-send the 48h message.
- Cleanup: temporary worktrees removed.
RESUME FROM: Ahmed publishes branch rm/T0.9-panic-not-behind-lock to origin master (command in the STOP report); verify on Railway with /e2e; then T1.2 (registry + champion/challenger; see the 2026-11-14 threshold-drift and mark-to-market notes under T1.2 in ROADMAP).

### T1.2 - design (2026-11-14, branch rm/T1.2-design from origin/master 25619f8)
DESIGN ONLY: DESIGN_T1.2.md (registry, shadow runner with up to 3 challengers, purge/embargo, threshold-drift handling, MTM maxDD). No code yet; 6 open decisions for Ahmed in section 8 of that file. T0.10 (save race) is scheduled right after T1.2, before T1.3.
RESUME FROM: Ahmed answers DESIGN_T1.2.md section 8; then implement T1.2 on this branch (tests first), gates G1, G2 (1 and 3 challengers; live fingerprints identical to shadow-off), G5, safety-reviewer + no-lookahead-reviewer, STOP with the push command.

### T1.2 - implementation (2026-11-15, branch rm/T1.2-design; session 2)
STATE AT START: clean tree, branch = origin/master (contains T0.9, 25619f8) + 2 doc commits (990a5ba, aa16901); no T1.2 code existed.
DECISIONS (Ahmed, DESIGN_T1.2.md section 8, all six as recommended, with conditions):
1. thr policy = calibration slice (C = 30 d), monitor-only for the live champion; no rolling variant (T1.7 candidate).
2. Shadow runs AFTER all live work of the cycle (entries, exits, reconcile), OUTSIDE trades.LOCK, with a HARD wall-clock budget per cycle; exceeded -> shadow skipped for that hour and logged. It must never delay a live action.
3. Registry (registry.json + model files) goes into the daily backup ALLOWLIST.
4. Max ONE health message per challenger per day, labelled "🧪 ظل" (shadow), never mixed with live messages.
5. Same caps (MAX_OPEN, one position per coin) AND the same cost model as live (fees + slippage) inside each shadow book, so the comparison is fair.
6. calib30 walk-forward runs on Railway inside T1.2; protocol + success criteria PRE-REGISTERED below BEFORE the run; the verdict line is printed.
IMPLEMENTATION NOTES (choices made within those decisions):
- Hard budget = the shadow hour runs in ONE worker thread; run_cycle joins it with the budget and returns when it expires (the worker sees an abort flag at its next phase boundary and persists nothing). A still-running worker makes the next hour skip shadow. Threads cannot be killed, so the guarantee is "the live cycle never waits more than SHADOW_BUDGET_S", not "the worker stops instantly".
- Cost model: the live bot layer (trades.update) reports R with NO fees/slippage; the training label bakes in COST=0.0008 (features.coin_features). Shadow books therefore report net_R = realized_R - SHADOW_COST_FRAC/risk_frac (risk_frac = |entry-sl|/entry) with ONE function used for every book incl. the champion baseline, so the comparison is like for like. SHADOW_COST_FRAC default 0.0008 (round trip: fees+slippage, = the label cost).
- The current champion also runs as a BASELINE book through the same shadow pipeline (its predictions are already in X, zero extra predict cost, does NOT use one of the 3 challenger slots), so challengers are compared with the champion under identical caps/costs/signal rule, not with the live bot layer (which has no costs and user-layer limits).
PRE-REGISTRATION: calib30 walk-forward (T1.1d protocol with one change; written 2026-11-15 BEFORE any calib30 number exists)
- Same data, folds (8 quarterly, min train 365 d, test 91 d), params, seed, stride 3, 150 rounds, tier >= 10M$ portfolio (cap 5, risk 0.25%) as T1.1d.
- Policy calib30: per fold train rows h with h + 48 < t_lo - 720 (48 h purge before the calibration slice); thr_side = 95th percentile of the FITTED model's predictions on ALL eligible rows with hidx in [t_lo - 720, t_lo) (out of sample for the model, no labels used); test fold unchanged. C = 30 d is fixed, never tuned.
- Control: policy train_q95 re-run in the same job on the same folds; integrity check that it reproduces T1.1d (n=2320, meanR +0.137, maxDD -9.3%); a mismatch is reported as non-determinism and does not change the calib30 verdict.
- Criteria (tier >= 10M$, calib30), ALL must hold: C1 signal rate: no fold above 15% (the T1.1d drift flag) AND >= 7 of 8 folds inside [2.5%, 10%]. C2 no harm: portfolio mean R >= +0.081 (= T1.1d +0.137 minus 2 SE of 0.028) AND mean R > 0 in >= 4 of the half-years that have trades, AND the mark-to-market maxDD at 0.25% risk >= -25%.
- Verdict line printed: "CALIB30 VERDICT: ADOPT" if C1 and C2 hold, else "CALIB30 VERDICT: DO NOT ADOPT" (train_q95 stays; nothing is re-tuned, no other C is tried). Side by side per fold: signal rate, thr_L/thr_S, signals, for both policies; mean-R differences below 2 SE are "no evidence of a difference". ADOPT is a recommendation; Ahmed decides.
- MTM maxDD: per-bar paths are not stored in the shards, so the MTM equity uses a LINEAR path from 0R at entry to the realised R at exit (labelled "linear-path approximation" in the report); it can understate intra-trade excursions.
RESUME FROM: tests first (registry, shadow, purge/calib, MTM, backup, bot hook), then registry.py, shadow.py, universe/train_futures/wf_futures changes, backup allowlist, bot hook; then gates.
STEP LOG (2026-11-15): tests written first (fail = ModuleNotFoundError for registry/shadow, missing universe/wf functions), then implemented: registry.py, shadow.py, universe.purged_train_mask + calib_* (re-exported by train_futures), run_walk_forward(thr_policy='calib30') + stage_F policies (train_q95 control + calib30, verdict line), wf_futures.mtm_maxdd/calib30_verdict/control_line/policy_comparison, backup allowlist, bot._run_shadow_hour (last statement of run_cycle, flag SHADOW_ENABLED default false). New tests in chunk 7. Committed 9e69837.
RESUME FROM: run G1 (chunks --check, 1..7, fuzz-fast, fuzz-slow), then G2 3%/10% with SIM_SHADOW=0/1/3, G5 measurement, guard greps, safety-reviewer + no-lookahead-reviewer, then STOP with the Railway calib30 steps.
G1 DONE (2026-11-15): c1=195 c2=175 c3=102 c4=117 c5=223 c6=115 c7=520 fuzz=1+1 failed=0 (chunks --check OK, 80 files). G4: guard tests 23 passed; live-write grep 0 hits; secrets grep 0 values; no new Telegram command/callback; shadow.py imports only json/logging/os/threading/time/numpy/pandas/config/registry/trades.
RESUME FROM: G2 (SIM_SHADOW=0 baseline running at 3%, then 10%, then SIM_SHADOW=1 and 3 at both rates; fingerprints must equal SIM_SHADOW=0), G5 measurement, reviewer findings, STOP with the Railway calib30 steps.
REVIEWS (2026-11-15): safety-reviewer NO BLOCKERS. Fixed: orphan registry artifact dir after a crash (now cleared on retry, error is a RegistryError); champion id now uses the full trained_at (same-day models no longer collide). Open: (1) SHADOW_MAX_RSS_MB default 0 -> set a positive cap from the G5 numbers before SHADOW_ENABLED=true; (2) hook adds up to SHADOW_BUDGET_S to a cycle on timeout (nothing live is delayed); (5) a restored registry.json may reference missing artifact dirs -> that challenger fails and is suspended (fail-safe).
no-lookahead-reviewer NO LEAKS. Warnings: (a) MTM maxDD is a LINEAR-path approximation and is OPTIMISTIC (a trade that dips -1R then ends +3R is drawn as a ramp); it is one of the pre-registered C2 criteria (>= -25%), which is NOT edited - the verdict line will state this caveat and the realised maxDD is reported next to it; (b) a futures-trained challenger fed the live spot X frame is train/serve skew: T1.2 only accepts challengers whose features exist in X; T1.3 must add the parity test + registry check on feature_set/kind; (c) calib30 is evaluated on the same folds that exposed the drift: an ADOPT is weaker evidence than a fresh holdout, the shadow run on live data is the real check; (d) shadow entry = close of bar t (same as the live bot layer), the walk-forward label enters at the open of t+1.
G2 (2026-11-15, user-ordered reduced plan: 1) SHADOW=0 3%, 2) SHADOW=1 3%, 3) SHADOW=3 3%, 4) SHADOW=0 10%, 5) SHADOW=3 10%):
- RUN 1 DONE (branch, SIM_SHADOW=0, 3%): SIGNALS=7ea6a5a040b6bbbf OUTCOMES=b5f790c1d2d92534 n=363; bot-layer closed 357, T0.5b exits 357 (live 12/0, testnet 40/0), testnet 282 opened/278 closed/0 never finalized, live 116/116, faults 44, flips 0, phantom 0, SL cancelled n/a-0, max open live 5, max s w/o SL 10.
- FINDING (open): this fingerprint is NOT the T0.9 value recorded above (9cff4fd43ac92f5a, n=361) but equals the older T0.5b value. The history cache tests/fixtures/longrun_cache.pkl is untracked and differs between worktrees (sha1 044100bc... here vs c99ccb1c... in ../master_wt), so a master comparison needs the SAME cache file: first master run used a different cache (fe44c3a5..., n=370, not comparable). The re-run of master with the identical cache was killed by the harness for low memory. UNEXPLAINED until that comparison is done; no further G2 runs until then.
- Worktree ../master_wt (origin/master) still exists; remove with `git worktree remove --force ../master_wt` when done.
RESUME FROM: when memory allows, ONE run at a time: (a) master in ../master_wt with the identical cache, 3%, compare with run 1; then runs 2-5 of the plan.

### T0.11a/b - canonical G2 cache + CI (2026-11-15)
- tests/fixtures/longrun_cache.pkl (685 KB) is now TRACKED, pinned by tests/fixtures/longrun_cache.sha256 = f0d751af97cd72000484f3c40923ef85ea65ae3a76b37d2c5971c8c15e453a0f; _load_history() asserts the hash and never refetches; every G2 run prints cache_sha256 and a G2LINE. tests/test_longrun_cache.py (chunk 7). ROOT CAUSE of the earlier "different fingerprint": the master worktree had silently REFETCHED its own cache (different sha1) and my local env (Python 3.12, pandas 3.0.3, numpy 2.4.6) differs from the pinned production env (requirements.txt, Python 3.13): CI uses the pinned env.
- .github/workflows/verify.yml (push to rm/** + workflow_dispatch; read-only permissions; no secrets; never deploys): jobs g1 (9 chunks), g2 (matrix shadow x rate x rep), g2-master (origin/master + the canonical cache, same env), g5. Runner: ubuntu 2 cores, 7931 MB RAM. G1 job durations 4-190 s; G2 job 5-7 min each, peak RSS 1.5 GB. Nothing to click was needed (Actions was enabled, private repo).
- G1 in CI (run 43694478704): c1=195 c2=175 c3=102 c4=117 c5=223 c6=115 c7=525 fuzz=1+1 failed=0 (hypothesis added to the CI install).
- G2 in CI, cache f0d751af97cd, master 25619f8 vs branch:
  3%: master bb24cea6b26a2e1d/50907f62f4f255d6 n=362 (4/4 runs). branch SHADOW=0: same (6/6). SHADOW=1: same in 1 of 2 runs (other 1f2e2b3c39b27027 n=362). SHADOW=3: same in 4 of 6 runs (outliers dc3a243197473dc5 n=361, 3f5be1de742de8af n=364).
  10%: master 11473f3a1946c4e3/3fa2caaedbad1303 n=357 (3/4 runs; outlier 8310c4dddfad3887 n=356). branch SHADOW=0: same in 3 of 5 (outliers 4f0c17ef54cb4381, 9156eebe2af54782). SHADOW=3: same in 3 of 5 (outliers 966044cd175608a6 n=355, 80630d660400fa06).
  All invariants held in every run (flips 0, phantom 0, live opened==closed, max 10 s without SL, max open live 5, 0 never finalized).
- FINDING: the simulation is NOT fully deterministic in CI: even master (1/4) and SHADOW=0 (2/5) at 10% sometimes produce another fingerprint. The most frequent fingerprint is IDENTICAL across master, SHADOW=0 and SHADOW=3 at both rates. At 3% the outliers appear only with shadow ON (3 of 9 runs vs 0 of 10 runs shadow off) - not proof (small n), but not excluded either: plausible mechanism = the shadow worker adds wall-clock time/CPU contention and something in the sim depends on real time (the fault streams are keyed by call site, so extra/fewer calls from real-time threads shift later faults). NOT explained yet -> NEEDS DECISION; do not call G2 "identical to shadow-off" without a deterministic sim.
- G5 (CI, Linux, real bundled spot model, 700 coins x 2500 bars, 24 h): per hour median 0.008 s (0 challengers: baseline only) / 0.020 s (1) / 0.045 s (3); first hour incl. model load max 0.48 s; shadow RSS delta ~215 MB incl. ~177 MB of benchmark candle frames (so ~40 MB for 3 challengers); budget 60 s is ~1000x the need.
- Stage F rerun on Railway: added REUSE_WINDOW=true (pin_resume_window reuses the window of a FINISHED run; test added) so calib30 + the train_q95 control run on the SAME data as T1.1d.
RESUME FROM: Ahmed decides the G2 nondeterminism question (see STOP report), pushes, then runs the Railway calib30 job (steps in the STOP report).

### T0.11c - deterministic G2 simulation (2026-11-15, branch rm/T0.11c-deterministic-sim, based on rm/T1.2-design f830945)
- ROOT CAUSE of the run-to-run fingerprint differences: real-time rules in the live code under simulation. execution.py's hidden-position orphan scan runs only if 300 REAL seconds passed since the last one (HIDDEN_ORPHAN_MIN_INTERVAL_S); a sim lasts 200-500 real seconds, so the NUMBER of scans (and so the position_risk fault call index) depended on machine speed and on the shadow worker's extra time. Other real-time reads: the 30 s reconcile claim, the in-flight window, int(time.time()) in the retry client id, unseeded random. PYTHONHASHSEED=0 alone did NOT fix it (experiment 1, run 43704096155: master 1/5 differing at both rates, SHADOW=3 4/5).
- FIX (test harness only, no production code changed): tests/test_long_run_simulation.py installs _SimTime (time()/monotonic()/perf_counter() follow the simulated clock, sleep() is instant) into execution, binance_execution, binance_live_execution, account_sync, bot, research, binance, binance_account, telegram, journal, health; clears execution._last_orphan_scan/_reconcile_claims; seeds random and numpy. CI sets PYTHONHASHSEED=0. The baseline job overlays the branch's harness + cache sha on the origin master code, so master is measured with the same harness.
- ACCEPTANCE MET (CI run 43705702287, cache f0d751af97cd, 5 repetitions of every cell): every cell 5/5 identical, and master == SHADOW=0 == SHADOW=1 == SHADOW=3 exactly.
  NEW BASELINE 3%:  SIGNALS=0acda8f54ab10323 OUTCOMES=601e19874a30e845 n=363
  NEW BASELINE 10%: SIGNALS=86a438c1d2f3dde6 OUTCOMES=3bdb4ba420eb62e8 n=355
  All invariants held in all 40 jobs; each job 210-513 s. The OLD fingerprints (bb24cea6..., 11473f3a..., 7ea6a5a0..., 9cff4fd4...) are obsolete: they came from a wall-clock-dependent harness.
- This resolves the T1.2 G2 open item: shadow ON (1 and 3 challengers incl. one raising and one over-budget) leaves the live SIGNALS/OUTCOMES fingerprints byte-identical to shadow off and to master, at 3% and 10%.
RESUME FROM: Ahmed pushes rm/T0.11c-deterministic-sim; then T0.10 (save race), then T1.3.

### T1.2 - calib30 result (Railway run 2026-11-15 10:34 UTC, pasted by Ahmed)
- CONTROL train_q95 reproduced T1.1d exactly: n=2320, meanR +0.137, maxDD -9.3%, MTM maxDD -8.8%.
- calib30: n=3379, meanR +0.117 (SE 0.023), maxDD -15.3% (MTM -15.4%), fold signal rates 10.7-17.5% (0 of 8 folds inside the [2.5%, 10%] band).
- CALIB30 VERDICT: DO NOT ADOPT (C1 fails). DECISION: keep train_q95; the live signal-rate monitor stays alert-only. Pre-registered criteria not edited, no other C tried.
- INSIGHT: a 95th percentile taken from a RECENT slice gave LOWER thresholds and MORE signals out of sample, so the prediction drift is not fixed by recency. calib30 is DROPPED as a T1.7 candidate.
- T1.1d acceptance is CONFIRMED by the mark-to-market maxDD -8.8% (follow-up (a) of the 2026-11-14 acceptance; linear-path approximation).
- T1.2 and T0.11c are pushed to master (origin/master 0a75f24). SHADOW_ENABLED stays off.

### T0.10 - save race (branch rm/T0.10-save-race from origin/master 0a75f24)
STATUS: IN PROGRESS. Design note below is written before coding.
DESIGN: trades.save() (1) serialises with json.dumps to a STRING first, retrying up to SAVE_SERIALIZE_ATTEMPTS=6 on RuntimeError ('dictionary changed size') - nothing is written until a pass succeeds, so no torn file; a persistent failure still raises (bot._safe_save alerts as before); (2) a leaf lock _SAVE_LOCK serialises the tmp-write + rotate + replace, fixing a second race found on the way: two concurrent saves shared one '.tmp' path and could rename each other's file away. No change to who holds trades.LOCK; no per-signal lock (the retry is enough, and writers stay untouched = no live-path change). Files: trades.py, tests/test_save_race.py (chunk 7).
TESTS (tests/test_save_race.py, 5): writer thread + 3000 serialize passes (real save every 500th) no failure; 4 threads x 60 saves no clobber/no leftover .tmp; forced mid-iteration growth retried; transient error retried once; persistent error raised after bounded attempts. Mutation check: SAVE_SERIALIZE_ATTEMPTS=1 fails 3 of them. Note: the raw race is rare (0 of 600 passes with a hot writer), so the deterministic test carries the proof; 10k iterations was cut to 3000 because a hot writer makes each pass ~10 ms on Windows.
G1 local: c1=195 c2=175 c3=102 c4=117 c5=223 c6=115 c7=531 (chunks --check OK, 82 files). G2/G5 in CI next.
SAFETY-REVIEWER (T0.10): NO BLOCKERS. Fixed: tests now redirect trades.PATH to tmp_path (never a real DATA_DIR); Grower.fired reset per run. Checked: the only caller of trades.save is bot._safe_save, which catches Exception (alert once). Documented, not changed: the retry gives per-signal consistency, not a cross-signal snapshot (no worse than before); 6 attempts bounded.
CI (run 43711736288, branch head 8363ccd): G1 all 9 jobs green (c1-7, fuzz-fast, fuzz-slow), G5 green, G2 master/SHADOW=0/1/3 at 3% and 10% green - fingerprints to be read from the job logs (compare with new baselines 3% 0acda8f5.../601e1987..., 10% 86a438c1.../3bdb4ba4...).

### T1.3 - design (2026-11-15, branch rm/T1.3-design from origin/master b3b6f91)
DESIGN ONLY: DESIGN_T1.3.md (data flow, cache + weight budget, child-process feature build, shared row builder/parity, thresholds + monitor, RAM/time table, trainer->bot hand-off, tests/gates). 8 open decisions in section 11.
Measured while designing: coin_features on 2500 bars = 0.045 s/coin on the PC (500 coins ~23 s single thread); fapi klines share ONE IP-weight pool with the live signed calls (binance._BACKOFF is not consulted by binance_live_execution); no trainer->bot hand-off exists yet (job and bot volumes are separate).
DECISIONS (Ahmed 2026-11-15): recorded in DESIGN_T1.3.md section 0 (WS kline feed primary, REST backfill only <=20% / pause at 50% / abort on 418-429, no REST during a fapi backoff, live order calls never gated by the feed; child process; Telegram package + owner-only /import_model; pack-only job mode; 90% coverage; cache+temp < 500 MB).
STEP 1 DONE (commit b7c54a9): fill_gaps/to_frame/btc_features/coin_frame/crypto_population/live_hour moved/added in universe.py; train_futures._build_coin now calls U.coin_frame. Proof the trainer is unchanged: sha256 of every shard (.npz and .full.npz) + thr_L/thr_S of the fixture pipeline identical before/after. tests/test_futures_live_parity.py (10 tests, chunk 7): live_hour == training rows (features at the pinned tolerances, membership exact) at 3 hours, 65 features finite, TradFi/stable never in the rank population (with a sensitivity check), no-lookahead, age/last-bar/synthetic-bar rules incl. 'population identical to one that never had the coin' (mutation: removing the pop mask fails it), 5M$/10M$ tiers, trainer feature_set == U.FUT_FEATURE_SET.
G1: c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 541 fuzz 1+1 failed=0; chunks --check OK (80 files); guard files 23 pass. G2/G6 n/a (no bot/execution file touched). CI run pending push.
no-lookahead-reviewer on b7c54a9: NO LEAKS; 6 warnings, all addressed: (1) the no-lookahead test was tautological -> replaced by a real one (mutate every bar after t in every coin and BTC; row-level coin_frame cut vs longer; hour-level identical); (2) warm-up skew barely exercised -> new 9000-bar fixture, window 2500 vs full history, features at the pinned tolerances, xs ranks within 0.15; (3) live dropped rows with ANY NaN while training keeps them -> live now drops only on ret168 NaN (trainer rule), flat-range test; (4) stale/missing BTC -> empty hour; (5) real missing hour via fill_gaps -> not a candidate; forward filters (gap_taint fwd 48, horizon) stay training-only, train_elig is a deliberate causal superset; (6) live features now float32 like the shards.
Final step-1 G1: chunk 7 = 545 passed (other chunks unchanged: c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 fuzz 1+1).
Step 1 approved by Ahmed; CI on the pushed branch (rm/T1.3-design, run 43717741918) green.
STEP 2 DONE (commits 3092d91 + review fixes): futfeed.py (KlineCache with in-memory index, Governor + RestClient, WS closed-candle input queued + batched/paced writer, archive seed with use_rest_tail=False, gap-only REST backfill, exchangeInfo universe through U.crypto_population, scheduler, take()/data_fn), futfeed_build.py (child: RLIMIT_AS, scrubbed env, meta written LAST), config FUTFEED_*, bot.main() starts it behind FUTFEED_ENABLED (default false). tests/test_futfeed.py (40 tests, chunk 7) incl. the two REQUIRED ones (no REST while a fapi back-off is active - mutation: removing the check fails it; live order calls never gated - behavioural with every blocking state on + import-graph both ways; mutation: importing execution fails it).
G5 local (Windows, PC): 500 synthetic coins x 2600 bars: cache 72.9 MB, child 37.6 s wall (31 s in the child), peak RSS ~276 MB (sampled), x_<t>.npz 165 KB. Railway/Linux numbers come from CI + the first Railway day.
safety-reviewer: NO BLOCKERS, 9 findings, all addressed: WS sockets now CLOSED on restart/shutdown; seed loop and coverage use an in-memory index (no file loads per 5 s); WS handler only queues (writer batched + paced); pop_*/tmp_seed_* pruned by age independent of x files; symbol regex ^[A-Z0-9]{1,20}USDT$ at ws/exchangeInfo/path; features_hash in meta + take(features=) refuses stale output, build deletes old meta/x first; scan_holes() after restart; 5 consecutive REST errors end the pass; os.replace retried on Windows; WS start moved into run_forever.
STEP 3 DONE (shadow.Runner second feed): entries carry `feed` ('spot' | 'futures'), set by registry.register from the model's meta.json (feature_set fut1 -> futures; meta/entry feature_set mismatch, missing xs_* features, non-numeric thr, other min_age_bars, fut1 without meta.json are REFUSED). A futures book gets its frame from ctx['fut_take'] inside the worker (waits <= FUTFEED_WAIT_S), candles for open trades from fut_data(symbols, upto_ms=decision hour). Unusable hour (not_ready, low_coverage, bad_file, stale_features, time_mismatch, no feed) = a GAP, never a failure, never a suspension; open trades still advance. Rate monitor denominator = train_elig (vol24>=5M$), trading = trade_ok (>=10M$). tests/test_shadow_futures.py (27).
STEP 4 DONE: challenger_pack.py (pack-only job mode `train_futures.py --mode pack`: JOB_ENABLED gate, no retrain, embargo/purge read from the report itself, sends only with the job's own research bot vars) + owner-only two-step /import_model (sha256 manifest, lazy tar read, size/member caps, no links, JSON-bomb safe, HTML-escaped text, models loaded once in a CHILD process before registering, registered as challenger only, on the runner's own registry). tests/test_challenger_pack.py (33).
STEP 5 DONE: shadow_report.py + /shadow (owner only) + one labelled daily-report line: same period for every book (latest first_t), 'both scan' vs 'extra' for futures books, 2-SE wording, up to 3 challengers; read-only. tests/test_shadow_report.py (8, exact Arabic text).
G2 HARNESS: SIM_SHADOW='2f' = two spot-style challengers + one futures-feed challenger with a fake deterministic futures feed (CI matrix gets shadow=2f at 3% and 10%); fingerprints must equal the SIM_SHADOW=0 baselines (3% 0acda8f5.../601e1987..., 10% 86a438c1.../3bdb4ba4...).
REVIEWS: safety-reviewer (steps 2, then 3-5): NO BLOCKERS; every medium finding fixed (see commits). no-lookahead-reviewer (steps 1, then 2-3): NO LEAKS; fixed: young coins (< 2500 bars) blocked seeding forever (HIGH, availability) -> seeded once; data_fn bounded at the decision hour and a coin with a recent hole is left out; kept as OPEN for Ahmed: (a) FUTFEED_MIN_COVERAGE 0.90 allows up to 10% missing population -> xs ranks/breadth drift vs training (reviewer suggests 0.98), (b) several active futures challengers with DIFFERENT feature lists: only the first list is built (others get stale_features gaps) - all fut1 models share one list today, (c) thr = train_q95 is in-sample (signal rate likely < 5%; known, calib30 rejected), (d) WS vs archive volume parity on a real day is not measured yet.
G1 final (local): c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 638 fuzz 1+1 failed=0; guard files 23 pass; chunks --check OK (87 files).
G2 local (SIM_SHADOW=2f, 3%, cache f0d751af97cd): SIGNALS=0acda8f54ab10323 OUTCOMES=601e19874a30e845 n=363 == the T0.11c baseline exactly; shadow books: champion/sim-clone/sim-futures (fake futures feed)/sim-raising all ran (futures book closed 284, fails 0). 10% and the CI matrix (0/1/3/2f) run on the pushed branch.
CI of the pushed head c7daf29 (run 43741577295): ALL green - g1 chunks 1-7 + fuzz-fast + fuzz-slow, g5, g2 at 3% for SHADOW 0/1/2f/3 and at 10% for 0/2f/3, g2-master 3%/10%. EVERY fingerprint equals the baselines: 3% SIGNALS=0acda8f54ab10323 OUTCOMES=601e19874a30e845 n=363, 10% SIGNALS=86a438c1d2f3dde6 OUTCOMES=3bdb4ba420eb62e8 n=355 (shadow ON with 1, 3 and 2 spot + 1 futures challenger == shadow off == origin/master).
AFTER APPROVAL (Ahmed 2026-11-15): (1) FUTFEED_MIN_COVERAGE default 0.98. (2) futfeed_audit.py + FutFeed.run_audit/audit_tick: once yesterday's data.binance.vision daily file exists (probe BTCUSDT, retried hourly, only after the cache is seeded), every cached bar of that UTC day is compared per coin (open/high/low/close/base vol/quote vol; WS-delivered bars only when known), max relative difference logged + stored (futcache/audit_<day>.json, 7 kept), ONE line in the daily report (also when the shadow comparison is off), ONE labelled alert per day on any difference > 1e-6 relative or > 2% missing bars. Background thread, public CDN only, zero fapi weight. tests/test_futfeed_audit.py (14). G1 after this: c1 195 c2 175 c3 102 c5 223 c6 115 c7 652 (c4 117, fuzz unchanged files), guard 23. These two changes are NOT yet in a CI run (needs one more branch push).
RESUME FROM: Ahmed pushes rm/T1.3-design once more (CI), then `git push origin rm/T1.3-design:master`.

### T0.13 - unconfirmed entry gap (2026-11-16, branch rm/T0.13-unconfirmed-entry from origin/master c538fce)
Origin: weekly audit item 3 (notes on branch rm/audit-2026-11-16, pushed for the record). The previous session died on a tool-permission error with a half-written, uncommitted execution.py; those edits were discarded (git checkout -- execution.py), nothing of them is reused.
PROBLEM (code-proven, live engine too): _place_entry_idempotent returns None when the entry call times out AND the by-id lookup also fails; _execute_entry_inner then marks 'error' although the MARKET order may have FILLED. recover_orphaned_entries only revisits 'entering', so a filled position with no SL stays untracked, unprotected, and blocks the coin (the 'open position on the same coin' skips ICPUSDT/GRAMUSDT, HYPEUSDT 'could not be confirmed'). The orphan alert is silent for it (only fires when bot-prefixed orders rest on the position).
DESIGN (execution.py only + config + tests + G2 harness + CI job):
 1. order None -> status STAYS 'entering'; stamp {p}_entry_unconfirmed_at, one Telegram line, save_fn(). Never 'error' at this point.
 2. recover_orphaned_entries body split into _recover_entering_one(); sl_watchdog_tick (10 s) also calls it for 'entering' + unconfirmed_at signals (not in flight) so adoption + SL happen inside the 60 s invariant, not at the next hourly cycle.
 3. Per unconfirmed signal: position read fails -> wait; position found -> adopt (existing CAS path: open + SL/TP). Flat -> query the order by client id: lookup raises -> keep waiting; CANCELED/EXPIRED/REJECTED -> error; not found -> error only once ENTRY_UNCONFIRMED_GRACE_SECONDS (120) have passed since unconfirmed_at; FILLED with a flat position -> one alert, error after the grace (position read may lag the fill); still NEW -> wait + one alert after the grace. Crash-recovered 'entering' WITHOUT the marker keeps the old behaviour (flat -> error immediately), so the existing tests are untouched.
 4. check_hidden_positions: orphan = ANY exchange position that no signal (entering/open) and no manual_positions record (account_sync) explains, with or without own-prefix orders. Alert-only, never touches the position. Drops the 2 order reads per symbol (cheaper). Dedupe/re-arm unchanged; a failed position_risk read never re-arms.
 5. G2: new fault SIM_ENTRY_TIMEOUT_FILLED (harness-only; the entry order FILLS on the fake exchange, the call raises, the follow-up lookup raises too) + invariants; CI job g2-entry-timeout runs it on the branch (must pass) and on origin/master code with the same harness (must FAIL).
RISKS: stuck 'entering' counts in exposure for up to 120 s (intended, conservative); a manual position not yet synced by account_sync can raise one orphan alert (alert only).
STEP 1 DONE (execution.py, config.py ENTRY_UNCONFIRMED_GRACE_SECONDS=120, tests/test_unconfirmed_entry.py 29 tests in chunk 7): _mark_entry_unconfirmed, _recover_entering_one/_settle_unconfirmed_flat, watchdog hook, orphan alert without order reads. EXTRA found while testing: _place_entry_idempotent now returns a '_rejected' marker for a well-formed Binance rejection (e.g. -2019 insufficient margin) so a DEFINITIVE rejection still errors at once; only timeouts / -1000,-1001,-1006,-1007 (execution status unknown) stay unconfirmed. Mutation: the new tests on origin/master's execution.py = 21 failed / 8 passed.
OLD TESTS CHANGED (3, all encode the old behaviour): test_execution.py 'entry_timeout_with_order_truly_not_found_marks_error_not_a_blind_retry' -> '..._stays_entering_not_error_and_never_blind_retries' (timeout + not found now stays 'entering' + marker, still exactly one entry call); test_bot_event_dispatch.py 'orphan_position_with_our_order_ids_alerts_but_manual_and_foreign_do_not' -> '..._alerts_with_or_without_our_order_ids_but_manual_does_not' (the foreign-id ETHUSDT case and a no-orders AVAXUSDT case now ALERT; manual SOLUSDT still does not); 'orphan_alert_is_not_rearmed_by_a_failed_order_read' -> '..._failed_position_read' (the scan no longer reads orders). The margin test (-2019 -> error) is unchanged and still passes.
STEP 2 (harness) DONE: SIM_ENTRY_TIMEOUT_FILLED=<rate> (default 0 = off): FakeExchange fills the entry, raises a timeout, and fails the first lookup; invariant: a filled entry is never 'error' while the position exists and is adopted within 60 s + 1 tick (watchdog burst now also runs for unconfirmed entries); CI job g2-entry-timeout (branch must pass, master code with the same harness must fail with a 'T0.13' violation). Local branch run (3% faults, rate 0.3, cache f0d751af97cd): PASS, 84 testnet + 37 live filled-but-timed-out entries, all adopted (exec closed 83/open 1, live closed 37), 0 violations, 13m45s. Fingerprints with the fault on differ from the baselines by design (SIGNALS=3065c2b0e1432b7d OUTCOMES=e477ec9c52ed8177 n=362).
MASTER-CODE FAULT RUN (same harness, worktree of origin/master, 3%, rate 0.3): FAILED as required, rc=1, 13 filled-but-timed-out entries (6 testnet + 7 live) ALL ended 'error' with the real position open = 13 'T0.13' violations. Branch: PASS, 84+37 faults, 0 violations.
G1 (local, final code): c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 687 fuzz 1+1 failed=0; chunks --check OK (89 files, 86 chunked).
G2 fault OFF, final code: 3% SIGNALS=d036afa4f5e601be OUTCOMES=456f98fd3620e2e0 n=360 (testnet opened 280/closed 276, live 117/117, 0 never finalized, max s w/o SL 0, flips 0, phantom 0, max open live 5); 10% SIGNALS=3cc746d95a48036b OUTCOMES=adcc9fc8c0408498 n=361 (testnet 136/133, live 114/114, max s w/o SL 10, flips 0, phantom 0). All invariants held.
FINGERPRINT CHANGE vs the T0.11c baselines (3% 0acda8f5.../601e1987... n=363; 10% 86a438c1.../3bdb4ba4... n=355) EXPLAINED WITH EVIDENCE: with SIM_OLD_UNCONFIRMED=1 (harness instrument restoring the old 'unconfirmed -> error at once' only) the 3% run returns EXACTLY 0acda8f54ab10323 / 601e19874a30e845 n=363. Cause: the harness's ordinary injected faults (new_order raises + lookup None/fails) used to end 'error' immediately; they now stay 'entering' for up to 120 s, which keeps the signal bot-layer-active (bot.py _EXCHANGE_ACTIVE) and the symbol occupied, so later signals differ. NEW BASELINES (code after T0.13): 3% d036afa4f5e601be/456f98fd3620e2e0 n=360, 10% 3cc746d95a48036b/adcc9fc8c0408498 n=361. The 10% instrument run was not repeated (3% proof is the mechanism proof).
G5: no new hourly work (the watchdog tick reads nothing unless an entry is unconfirmed; the orphan scan now makes 1 call instead of 1 + 2/symbol). G3: n/a (no feature/label code).
SAFETY-REVIEWER: NO BLOCKERS, 4 findings. (2) FIXED: 'definitive rejection' is now an allow-list (_ENTRY_REJECT_CODES: -1013,-1111,-2010,-2019,-2027,-2028,-4003,-4028,-4061,-4164); any other code, -4116 and -1000/-1001/-1006/-1007 stay unconfirmed (tests added for -9999 and -4116). (1) NOT CHANGED, by design: the watchdog writes sig fields without trades.LOCK and does not save - taking the LOCK there would let a long entry stall SL repair (the T0.4c reason it is a leaf lock); same pattern as _reconcile_one; adoption is a CAS, a crash before the next save re-adopts idempotently (SL/TP ids), worst case one repeated alert. (3) accepted: a manual position not yet synced by account_sync can raise one alert (alert only). (4) entry already skips a symbol in manual_positions (execution.py:661-665); unsynced manual position remains the pre-existing gap.
G6 steps for Ahmed after deploy (testnet): /exec_debug, then /e2e three times (each must end with all steps OK: entry fills, SL+TP placed, close, flat), then /exec_debug again (no 'entering' left, no error). The unconfirmed path cannot be forced on testnet; it is proven by the G2 fault + unit tests.
FOLLOW-UP GATES (2026-11-16, after Ahmed pushed the branch): (1) G4 full: live-write grep on the non-test diff = 0 hits; secrets grep = only the fake test keys 'k'/'s'; bot.py/telegram.py/hooks untouched so no new handler (all sends use telegram.send); guard files test_execution_guard + test_telegram_secrets + test_symbol_ownership = 23 passed. (2) G7: exact-text tests added for the 'order still working' alert and the 'recovered position' message (31 -> 31 tests, all pass). (3) SIM_OLD_UNCONFIRMED=1 at 10% = SIGNALS=86a438c1d2f3dde6 OUTCOMES=3bdb4ba420eb62e8 n=355 == the OLD 10% baseline exactly (3% was already proven equal): the fingerprint change is caused only by the new unconfirmed behaviour at BOTH rates. (4) CI run 43841452249 on head 7cae81d: ALL green - g1 chunks 1-7 + fuzz-fast + fuzz-slow, g2 (0/1/3 at 3%, 0/3 at 10%, 2f at both), g2-master 3%/10%, g5, g2-entry-timeout branch leg PASS and master leg FAIL as required; CI fingerprints equal the local ones.
BASELINES (updated, code with T0.13): 3% SIGNALS=d036afa4f5e601be OUTCOMES=456f98fd3620e2e0 n=360; 10% SIGNALS=3cc746d95a48036b OUTCOMES=adcc9fc8c0408498 n=361 (shadow 0/1/3/2f all equal these in CI). The T0.11c baselines 0acda8f5.../601e1987... n=363 and 86a438c1.../3bdb4ba4... n=355 are the pre-T0.13 reference (reproducible with SIM_OLD_UNCONFIRMED=1).
NOTE: G6 per the verify-change skill = /exec_debug, /e2e x3 (each 13/13), /exec_debug.
STATUS: DONE, CI green.
RESUME FROM: Ahmed runs git push origin rm/T0.13-unconfirmed-entry:master (between :10 and :50, no live positions open; the local head also holds the G7-test + PROGRESS commits, push the branch first so CI re-runs on them).

### T0.12 - commissions missing from the journal PnL (2026-11-16, branch rm/T0.12-commissions from origin/master f52c84c)
DESIGN (before code). Cause (confirmed by Ahmed from the numbers: journal PnL = gross price PnL, no COMMISSION rows):
1. WINDOW START: `journal._RESOLVERS['exec'/'live']['start_field']` = `{p}_opened_at`, which `_execute_entry_inner` sets AFTER the entry
   response. The entry fill's COMMISSION row is stamped at the fill time, i.e. BEFORE opened_at, so it is outside [opened_at, closed_at+10min].
2. FIRST MATCH IS FINAL: `_resolve` stores the sum the moment ANY REALIZED_PNL/COMMISSION row exists. Binance income rows post with a lag;
   the REALIZED_PNL row can be there while the exit COMMISSION/FUNDING_FEE rows are not yet - the figure is then frozen at the gross value
   (`_recheck_late_income` only revisits 'paper'/'estimate_final').
Fix:
- new `{p}_entry_sent_at` (set with status 'entering', just before the entry order) = window start for exec/live; legacy records fall back to
  `opened_at - LEGACY_ENTRY_PAD_S` (90 s). No other order-path change.
- SETTLING: a resolved exec/live figure gets `{p}_income_settle_until = closed_at + 45 min`; each hourly cycle re-fetches until then and
  updates pnl/R/commission/funding if the sum changed (via the existing prefetch path, never under trades.LOCK). A settled trade with no COMMISSION row at all logs a WARNING.
- ONE-OFF REPAIR `journal.repair_costs(st, apply)` + `/repair_costs` (DRY-RUN by default; `/repair_costs apply` writes): re-computes closed exec/live
  trades with the new window + a 60 min tail, reports old/new $ and R, skips ambiguous windows (overlap with another trade on the same symbol)
  and failed fetches, keeps `{p}_pnl_before_repair`, idempotent.
- The daily-loss limit and the rolling guard read `{p}_realized_R/usd` directly, so they see the corrected numbers; risk settings untouched.
GATES: tests/test_commissions.py 21 tests (failing first: 9.4 vs 9.0 = the missing entry commission); G1 c1 195, c2 175, c3 102, c4 117, c5 223, c6 115, c7 709, fuzz 1+1, failed=0; G2 3% d036afa4f5e601be/456f98fd3620e2e0 n=360 and 10% 3cc746d95a48036b/adcc9fc8c0408498 n=361 = unchanged baselines. Safety review: no blockers; 4 findings fixed (late REALIZED_PNL rows ignored in the repair tail, settle skipped on overlapping windows, save on every apply + generic error text, /repair_costs command tests).
STATUS: PAUSED for the priority task T1.3d (code done, not pushed).
RESUME FROM: push rm/T0.12-commissions (CI), then git push origin rm/T0.12-commissions:master; after deploy run /repair_costs (dry-run) and review before /repair_costs apply.
### T1.3c - futfeed visibility, restart-proof and parallel seeding (2026-11-16, branch rm/T1.3c-futfeed-visibility from origin/master f52c84c)
DIAGNOSIS (from code, confirmed by Ahmed's numbers: 474 coins cached, 67 MB, ~4 coins/min): run_forever only calls tick() (the ONLY place that logs, checks coverage and builds) after seed_some() returned 0, so a multi-hour seeding is completely silent; seeding is one coin at a time, ~38 sequential archive GETs per coin (4 monthly + ~15 daily, each + checksum); the gap reason lives only in each book's state.json and /shadow shows just the count.
DESIGN (futfeed.py, shadow_report.py, bot._shadow_book_data one line, config.py; nothing in the order path):
 1. Status: FutFeed.status_text() -> ONE INFO line from the loop, every FUTFEED_STATUS_SEED_S=300 s while seeding and every 3600 s after: seeded N/M (%), cache MB, WS bars of the last closed hour / this hour, coverage (have/exp), last build status+seconds+child peak RSS (read from meta), last gap reason (new FutFeed.last_take recorded by take()).
 2. Child failures: build() wrapper logs a WARNING for EVERY non-ok status (child_exit_N with the stderr tail, timeout, spawn_failed, no_features, disk_full) and always stores last_build.
 3. /shadow: FutFeed.status_line() (Arabic, exact-text tested) printed under the header (also when there is no comparison period yet); the gaps line gets '(آخر سبب: <reason>)' when gaps > 0 (existing exact-text test updated).
 4. Restart-proof seeding: a coin with >= WINDOW_BARS bars is never re-requested (already true: needs_seed reads the persisted file - now pinned by a test); young coins: seed_tried persisted in futcache/seed_tried.json; archive month files cached in futcache/archive/<SYM>/ (counted in the 500 MB cap), dropped when the coin is seeded, kept after a failed attempt, pruned after 3 days.
 5. Parallel seeding: seed_some runs a pool of FUTFEED_SEED_WORKERS=4 threads (data.binance.vision only, zero fapi weight); disk_full or an archive 418/429 stops the slice (429 pauses seeding 5 min).
GATES: G1 chunks + new tests/test_futfeed_visibility.py (chunk 7); G2/G6 n/a unless bot.py hot path changes (only /shadow data helper) - CI g2 must still equal the T0.13 baselines; G4 greps; safety-reviewer.
IMPLEMENTED: futfeed.py (status_text/status_tick/status_line, build() wrapper = WARNING on every non-ok child outcome + last_build + child peak RSS from meta, take() wrapper = last_take, seed_tried.json, archive/<SYM> month cache, ThreadPoolExecutor seeding pool), config (FUTFEED_SEED_WORKERS=4, FUTFEED_STATUS_SEED_S=300, FUTFEED_STATUS_S=3600), shadow_report (feed line + '(آخر سبب: <reason>)'), bot._shadow_book_data (feed_line, 10 lines). tests/test_futfeed_visibility.py (29 tests, chunk 7). OLD TEST CHANGED: test_shadow_report 'same_period...' gaps line now '  فجوات: 2 من 23 ساعة (آخر سبب: not_ready)' (0 gaps: unchanged). Mutation: the new tests on master's futfeed.py/shadow_report.py fail.
G1 (local): c1 195 c2 175 c3 102 c4 117 c5 223 c6 115 c7 716 (after the review fixes) fuzz 1+1 failed=0; chunks --check OK (90 files). G4: live-write grep 0, secrets grep 0, futfeed imports nothing from the order path, guard files 23 passed. G2/G6 n/a (no order path / execution file touched; CI g2 must equal the T0.13 baselines). G5: no hourly work; seeding memory = 4 coins in flight (~1 MB); REAL throughput can only be measured on Railway (the status line shows seeded N/M every 5 min).
SAFETY-REVIEWER: NO BLOCKERS, 6 findings, fixed: (1) coin persisted as tried BEFORE the cache merge (a crash would lose it forever) -> merge first, persist only a real seed, an empty answer is never persisted; (2) 4 workers shared one tmp file -> save lock; (3) /shadow command thread did file I/O via index() and could overwrite a newer merge -> status_line reads only the in-memory index (peek), index() uses setdefault; (4) seeding blocked the loop without flushing the WS queue -> the wait loop flushes + checks stop every 2 s; (6) stderr tail redacted (key/secret/token/auth values and 40+ char words). (5) accepted: archive prune runs inside build() (after seeding); a repeatedly failing coin keeps its month files (reused on retry, bounded by the 500 MB cap).
After deploy Ahmed checks: Railway log lines 'futfeed status: seeded N/M ...' every 5 min (hourly after seeding); /shadow shows 'فيد الفيوتشرز: ...' under the header; a deploy during seeding no longer restarts it from 0 (coins already seeded are skipped).
STATUS: DONE locally, waiting for CI.
RESUME FROM: Ahmed pushes rm/T1.3c-futfeed-visibility, CI green, then git push origin rm/T1.3c-futfeed-visibility:master.


### T1.3d - futfeed coverage 8% (2026-11-16, PRIORITY, branch rm/T1.3d-futfeed-coverage from rm/T1.3c-futfeed-visibility e6d0756; T0.12 paused on rm/T0.12-commissions)
SYMPTOM: /shadow 'جاهز | تغطية 8.0% (41/513) | آخر بناء 0.4ث', every hour a low_coverage gap.
DIAGNOSIS (code): (b) WS subscriptions are NOT the problem - start_ws(self.expected) hands every population coin to WsStreams, 200 per connection
(513 -> 3 connections, matches the 3 'Websocket connected' lines); a new test proves the union of the connection URLs is exactly the population.
(c) written-but-not-stored: flush_pending runs every loop pass and only logs a WARNING on a failed write. (a) is the cause: seeded coins end at the
archive's last day (T-1 day), so almost every coin is 10-40 bars behind and only REST can fix that; tick() ran backfill() ONCE per hour right after the 90 s
grace; backfill ends at the FIRST Denied (budget / fapi_backoff / paused_high_usage = IP weight >= 50 % of the limit, which the bot's own hourly scan
reaches at exactly that minute) and then build() ran and built_t=t - the hour was a gap, no retry. ~41 coins = what one pass sent before the first denial.
FIX: backfill(target, max_seconds) resumes where it stopped (done coins are skipped); tick() returns 'catching_up' and the loop (every 5 s) calls it again
until coverage >= FUTFEED_MIN_COVERAGE or FUTFEED_CATCHUP_S (1500 s) after the grace period (then the low-coverage hour is built and logged as before).
Pacing unchanged: REST_GAP 0.5 s (<= 120 req/min), weight 1 per call, budget 480/min, pause at 50 % usage -> ~470 coins in ~4-5 minutes.
VISIBILITY: the 'futfeed status' line now adds 'ws: N symbols subscribed in C connections (connects, last message age)' and 'with bar t H/E, missing:
no_ws_bar a, gap_not_backfilled b, not_seeded c, too_young d, last backfill: R req, denied <reason>, L left'. The hourly 'futfeed hour ...' line already
logs the backfill result. Old tests changed: test_futfeed_visibility exact status text gains 'ws: not started'.
STATUS: tests + G1 running, then safety-reviewer.
RESUME FROM: finish T1.3d gates, STOP with the push command; then return to rm/T0.12-commissions (code done, 10% G2 + push pending).

### T1.3e - futures shadow books: gaps 18/24 (not_ready), signal rate '?', 0 trades (2026-11-17, PRIORITY, branch rm/T1.3e-shadow-frame from origin/master 248b8d7)
SYMPTOM: coverage 100 % (513/513), last build 10.4 s, but fut1: gaps 18/24 (last reason not_ready), 0 trades, rate '?' even in the 6 non-gap hours.
CODE FINDINGS (no live data available to me - the read-only checks below decide which one is the real one):
 (a) `rate '?'` = the day tally has elig == 0: in ok hours the frame had NO train_elig row. train_elig = vol24 >= 5M$ AND trailing median ATR% AND
     NO synthetic (filled) bar within the last GAP_BACK_BARS = 300 bars. One missing hour anywhere in a coin's last 300 cached bars (12.5 days)
     taints the coin; a cache whose archive->WS seam / WS misses left holes taints (nearly) every coin. Before this task nothing healed holes except
     a one-off scan_holes() after seeding, and nothing reported the frame's own numbers.
 (b) vol24 'wrong units' is NOT supported by the code: WS 'q' (quote) -> column 6, REST k[7] (quote) -> column 6, archive column 6; a new test proves
     U.vol24 on the cache is identical (to the float) whether the last 30 bars came from the archive, the WebSocket or REST (train == live).
 (c) not_ready: tick() waited for 99 % of ALL coins (90 s grace), and a coin without trades only gets its closed-candle event with its NEXT trade, so
     in most hours the build started at ~+90 s and was ready ~+100 s, but the shadow worker waits FUTFEED_WAIT_S = 30 s (SHADOW_BUDGET_S 60 s caps it).
     The same t is used on both sides (bot last_closed = futfeed t = OPEN time of the last closed bar).
FIX: frame stats (loaded/rows/train_elig/trade_ok/liquid/tainted/vol24 min-med-max/hole age) in the child's meta, the 'futfeed status' log line, the Arabic /shadow
line ('مؤهل N/rows') and ONE WARNING per hour when train_elig == 0 (with the breakdown); hourly scan of holes in the last 300 bars -> paced REST backfill (a hole REST
cannot fill = no trades that hour: remembered, not asked again) + healing between builds; coverage and the build gate are over the LIQUID coins (24 bars before t
>= 1M$ = the breadth population) at FUTFEED_MIN_COVERAGE (0.98, the same threshold take() applies) instead of 99 % of everything.
Old tests changed: none. New: tests/test_futfeed_frame.py (12 tests, chunk 7).
STATUS: tests green locally; gates + review running.
RESUME FROM: push rm/T1.3e-shadow-frame, CI, STOP with `git push origin rm/T1.3e-shadow-frame:master`; after deploy read the 'futfeed status' frame: part and the 'train_elig=0' WARNING.
### T0.12b - exit commission still missing after T0.12 (2026-11-17, branch rm/T0.12b-exit-commission from origin/master 248b8d7)
SYMPTOM (Ahmed, dry-run vs hand calculation): HBAR/BTC/LTC live show only ONE commission (the entry) - e.g. HBAR -0.06$ vs expected -0.117$.
CAUSE (code): `income_paginated` (all three clients: binance_account / binance_execution / binance_live_execution) de-duplicated rows on
(tranId, time). A CLOSING fill's REALIZED_PNL row and its COMMISSION row carry the SAME tranId (the trade id) and the same time, so the second one
of the pair (the exit COMMISSION) was thrown away as a 'duplicate'; the entry fill has no REALIZED_PNL row, so the entry commission survived. This is
also why the journal was exactly the gross price PnL before T0.12 (window start excluded the entry; de-dup removed the exit). The window end,
the closed_at time, the 10-min rule and the REALIZED_PNL cutoff were all fine (closed_at is only ever set at detection, after the exit fill).
FIX: de-dup key = (tranId, time, incomeType, asset, income, symbol) in all three clients; a row repeated verbatim across pages is still dropped.
Dry-run lines now end with '| عمولات: N' (COMMISSION rows counted). New read-only `/repair_costs rows SYMBOL`: window bounds + every raw income
row (time, type, asset, amount) of the last 3 closed exec/live trades of the symbol. Old test changed: test_repair_text_exact (the new suffix).
NOTE: step 1 of Ahmed's request (print HBAR's real rows) needs the live API; I cannot call it - run `/repair_costs rows HBARUSDT` after deploy.
STATUS: tests green locally; gates running.
RESUME FROM: push rm/T0.12b-exit-commission, CI, then Ahmed pushes :master; after deploy: `/repair_costs rows HBARUSDT`, `/repair_costs` (expect 2 commissions per trade; 3+ on partial fills), then apply.

### T2.0 / T2.1 - EXIT RULES RESEARCH: PRE-REGISTRATION (written 2026-11-17 BEFORE any code or number; branch rm/T2.0-exit-research-prereg from origin/master; research only)
STATUS: FROZEN 2026-11-17 - approved by Ahmed with ONE change (the criteria of the exposure rules c1/c2, see below). No further edit; any later change = a new experiment, reported as such.
HYPOTHESIS (one sentence): closing an open futures trade EARLY by one of the pre-registered rules (below) raises mean R/trade over the plan that holds it to SL / TP / 48 h.
BASELINES (each rule is compared with BOTH, on the SAME entries, paired): plan CURRENT (0.5 at 2R, 0.5 at 3R, SL 2 ATR = 1R, 48 h time exit; trades.EXIT_PLAN_LEGS) and plan TP1 (all at 1R).
DATA / PROTOCOL: the T1.1 full build on the futures-trainer job (same workdir/shards, same universe), the T1.1d walk-forward UNCHANGED: threshold policy train_q95 (accepted; calib30 was rejected in T1.2), 365 d minimum train, quarterly folds, per-fold refit with the train.py
recipe, thr = 95th percentile of TRAIN predictions only, train rows purged >= 48 h, signals = pick_signals, trade tier vol24 >= 10M$, portfolio cap 5 / one position per coin / risk 0.25 % compounding, priority = larger (pred-thr)/|thr|. New: a research stage G
(`python train_futures.py --mode exits`, own process, resumable, MAX_RSS_MB guard) that, per fold, keeps pL/pS of every test row of the coins that carry a signal, reads the hourly bars from raw/<SYM>.npy (high/low/close/ATR14) and BTCUSDT, and simulates each
plan/rule bar by bar. Decision timing: a rule evaluated on the CLOSE of bar t exits at the open of bar t+1; SL/TP touch rules use the bar's high/low with the SL first when both are inside one bar (conservative, same as the label code).
INTEGRITY CHECKS (must pass first, else STOP): (1) the simulator with the label plan (SL 2 ATR / single TP 4 ATR / 48 h) reproduces the shard labels RL/RS on every signal (>= 99.5 % identical R, rest within 0.02 R) ; (2) the baseline portfolio under the label plan
reproduces the T1.1d control (n=2320, mean +0.137, maxDD -9.3 %, MTM -8.8 %) within the T1.1d tolerances; (3) paired code path: a rule that never fires gives bit-identical R to its baseline.
COSTS: the label cost (0.0008 of price round trip) is in every R, baseline and rule alike; an early (market) exit additionally pays one taker side 0.0004 of price, converted to R by the trade's own 2 ATR/price. Plans CURRENT/TP1 pay the label cost only (limit TP legs are not
credited a maker rebate: conservative for the baselines' side is NOT claimed; this asymmetry is reported as a caveat).
T2.0 POTENTIAL (first, alone): per baseline, the ORACLE best-exit-hour uplift (for each trade, the best R over exit hours 1..48 incl. the exit cost, vs the baseline R) = an upper bound; where R is lost (winners that revert to SL vs losers held to SL, by plan). STOP CONDITION:
if the oracle uplift < +0.03 R/trade for BOTH baselines, STOP with NEEDS DECISION and run nothing else. (The ROADMAP's 'realistic ceiling' is read as: the oracle ceiling minus the exit cost; the oracle already includes it.)
CANDIDATE RULES (each tested SEPARATELY, exactly these 10, no others, no tuning):
  a1  re-score exit: hourly, exit if the OPPOSITE side's score is over its fold threshold (long held: pS_t >= thrS; short held: pL_t >= thrL).
  a2  own-side exit: exit if the own-side prediction at hour t < 0.0 (the model no longer expects a positive R; X fixed at 0.0, not tuned).
  b1..b6  BTC shock: exit if BTC moved against our direction by more than k x ATR14(BTC, 1h) over the last w hours (w in {1, 3}; k in {2, 3, 4}), measured on closed bars up to t.
  c1  same-direction cap 3: a 4th/5th concurrent position in the SAME direction is not opened (portfolio level; all other signals unchanged).
  c2  variant: the 4th and 5th same-direction position are opened at HALF size (half risk).
  d   reverse (flip on the opposite signal): REPORT ONLY, no test, no verdict.
Total tested: 10 rules x 2 baselines = 20 paired comparisons.
CRITERIA PER RULE FAMILY (Ahmed's change, 2026-11-17): the exit rules a1, a2, b1..b6 are judged by (i)-(vi) below, unchanged. The EXPOSURE rules c1/c2 aim at a lower drawdown, not a higher R per trade, and reduce trades by design, so their criteria are INSTEAD:
  (c-i) mean R/trade not worse than the baseline's by more than 0.01 R; (c-ii) mark-to-market maxDD (0.25 % risk) better than the baseline's by at least 2 percentage points; (c-iii) return/maxDD (Calmar = total compounded return / |maxDD|) better than the baseline's;
  (c-iv) the rule's compounded return is positive in at least 4 of 5 half-years (all but one if fewer exist); (c-v) NO trade-count limit.
  [wording clean-up of the line above, same day, before any code or number existed; no criterion changed]
  c1/c2 are tested with the same Holm family (10 rules per baseline) for the mean-R non-inferiority test only in the sense that (c-i) is reported with its t and Holm-adjusted p; (c-ii) and (c-iii) are descriptive differences of the single realised path plus a block bootstrap
  (7-day blocks, 2000 resamples, fixed seed 20261117) 95 % interval of the maxDD difference - the rule passes (c-ii) only if the 2-point improvement also holds at the bootstrap median.
MULTIPLE TESTING: per baseline, Holm step-down over its 10 paired t-tests (family-wise alpha = 0.05, two-sided on the paired mean difference, SE from the paired differences). Reported as raw t AND Holm-adjusted p; a rule is called an improvement only if it passes ALL of:
  (i)  mean diff >= +0.02 R/trade (paired, vs that baseline), (ii) |diff| >= 2 SE and Holm-adjusted p < 0.05, (iii) mark-to-market maxDD (0.25 % risk) not worse than the baseline's by more than 1 percentage point, (iv) the diff is > 0 in at least 4 of 5 half-years
  (all half-years the data has, if fewer: all but one), (v) the diff is not negative in either the long or the short subset, (vi) trades/month not reduced by more than 20 % (a rule that mostly just stops trading is not an exit improvement).
  Anything else = 'no evidence' (stated exactly so). A rule passing (i)-(vi) against ONE baseline only is reported against that baseline only.
REPORT per rule and baseline: trades, mean R, SE, win %, profit factor, maxDD (realised + MTM), trades/month, avg cost in R, by half-year, long/short, share of trades the rule fired on, mean R of fired vs not fired trades; plus the Holm table. File: research/RESULTS_T2_0.md (T2.0) and RESULTS_T2_1.md (T2.1).
REVIEW: the no-lookahead-reviewer MUST pass on stage G before its first full run (decision at the close of t uses nothing after t; thr/fold state from train only); safety-reviewer for the job code (no keys, no network beyond the existing public build).
RUN: Ahmed starts the futures-trainer job with JOB_MODE=exits (single run; the pre-registered grid above is the whole run). A second run with different parameters is a different experiment and needs a new pre-registration.
NOT IN SCOPE: T2.2 (exit model) and anything touching the live bot; a rule that passes would only become a challenger/SMART plan through T2.3/T2.4 with Ahmed's approval.
RESUME FROM: (done below) code written; no-lookahead + safety review, push, Ahmed runs JOB_MODE=exits.
### CI budget - cheap push gate, full matrix by dispatch (2026-11-17, branch rm/CI-cheaper-push from origin/master)
RULE (Ahmed): every push to rm/** = G1 (all 9 chunks incl. fuzz) + G2 at 3 % with shadow OFF (the fingerprint d036afa4f5e601be/456f98fd3620e2e0 n=360). The FULL matrix (G2 3 %/10 % x shadow 0/1/3/2f, g2-master legs, g2-entry-timeout, G5) runs only on
`workflow_dispatch`, once on the final commit before each master push; the master push command is given only after that run is 22/22 green with the baseline fingerprints (3 % d036afa4.../456f98fd... n=360, 10 % 3cc746d9.../adcc9fc8... n=361).
A superseded PUSH run on a branch is cancelled; dispatch runs have their own concurrency group. Measured on run 43880547809: full run ~76 billable min (ceil per job), push gate ~22 billable min; wall clock 7.5 -> 5.5 min.
HOW: `gh workflow run verify --ref <branch>` (or the Actions tab). Never weakens the master gate: the dispatch run is the full matrix of before.
### T2.dup - duplicate Telegram messages (2026-11-17, branch rm/T2.dup-message-marker from origin/master)
CAUSE (code): both senders SEND first and persist later. `bot.run_cycle` sends `ev['text']` for every TP/SL/48h event inside the signal loop and saves once at the
end of the pass; `execution._finalize_close` flips the status in memory and sends the close message, the next save comes later. A restart between the send and the
save finds the OLD state and sends the same message again (the in-process race was fixed earlier by the status flip under trades.LOCK).
DESIGN: `sig['announced'] = {key: iso time}` - persisted per signal id. `trades.mark_announced(sig, key)` is True exactly once. Keys: 'ev:<kind>' (sl/tp1/tp2/tp3/time)
at the TP/SL sender and 'fin:<prefix>' (exec/live) at `_finalize_close`. ORDER: mark -> persist the WHOLE state -> send (at-most-once: a crash between persist and
send loses one message, never duplicates it). `_finalize_close` persists AFTER closed_at/pnl are set (a crash earlier replays the whole finalize, nothing is lost) through
`execution.set_persist(fn)` (bot wires `_safe_save`; a failing/absent hook never blocks the send). A marker present while the status is still open (restore, replay) completes
the finalize but sends nothing. No order/SL logic touched; G2 fingerprints must not move.
REVIEW BLOCKER (fixed): the first version saved INSIDE the signal loop right after trades.update, i.e. it could persist remaining=0 without `bot_event_pending` (set a few lines later) and a crash
then lost the exchange close of a 48h/TP3 exit. Now the TP/SL sender only sets the in-memory marker and QUEUES the text (`_queue_event_once`); the cycle's own end-of-loop save persists marker +
bookkeeping together and the queued messages are sent after it, outside trades.LOCK (message order inside a cycle: events now come after the plan-leg reports). `_finalize_close` is unchanged
(persist after closed_at/pnl, then send).
STATUS: tests green (12), gates re-running.
RESUME FROM: G1 + G2 + CI on rm/T2.dup-message-marker, then STOP with the push command.
### T2.slip - exit slippage in R, both engines + testnet outliers (2026-11-17, branch rm/T2.exit-slippage from origin/master f2ca5cd)
DEFINITION (read-only, from fields the journal already holds - no new exchange call, no order path): for a closed trade whose pnl is REAL Binance income:
gross_R = (pnl - commission - funding)/risk_usd; entry_R = adverse(fill - signal entry) x qty / risk_usd; exit_slip_R = tracker realized_R - gross_R - entry_R (+ = the exit was worse
than the tracker assumed: SL/TP fill vs level, market-close timing, plan differences). Any unknown input (source not binance, commission/funding/risk/qty/fill/signal entry missing) -> the trade
is skipped, never guessed. Outliers |R| > 3 (EXIT_SLIP_OUTLIER_R) are listed separately and never enter the mean/median. `/health [N]` (live, unchanged lines + the exit block) and
`/health [N] testnet` (same report for the exec engine). The tracker's own realized_R is gross of fees, so costs are subtracted before comparing.
STATUS: tests green (health + exit_slippage).
RESUME FROM: gates (G1, G2 unchanged expected: no order path touched), push branch, CI, STOP with `git push origin rm/T2.exit-slippage:master`.
### T2.daily - daily report: the real live result first (2026-11-17, branch rm/T2.daily-report from origin/master f2ca5cd)
CHANGE (display only, trades.daily_report_text): right under the model line - (1) '🤖 لايف - النتيجة الحقيقية (N صفقة): ΣR | Σ$' with one line per live trade closed that LOCAL day; $ is summed only
from trades whose pnl source is Binance income, an estimate shows its R and '$ قيد التأكيد' and is counted in '(منها N قيد التأكيد - مش داخلة في الـ$)'; if live was ever used but nothing closed today:
'🤖 لايف: مفيش صفقات اتقفلت النهاردة.'; no live block at all when live never traded; (2) '📊 تتبع الإشارات (افتراضي - مش حقيقي): N إشارة خلصت | ΣR' = signals the tracker closed that local day (remaining<=0, bucketed by
last_checked). The old sections follow unchanged (old tests untouched). No order/risk code.
STATUS: tests green (7 new + the old report tests).
RESUME FROM: gates, push, CI, STOP with `git push origin rm/T2.daily-report:master`.

### T2.0 / T2.1 - IMPLEMENTATION (2026-11-17, branch rm/T2.0-exit-research-prereg; the pre-registration above is FROZEN and unchanged)
Files: `exit_research.py` (pure numpy: bar-by-bar simulator with the label's exact SL/TP/time/cost semantics, the 10 rules, portfolio with c1 cap, c2 half size, real-path MTM maxDD, paired/Welch/Holm, block bootstrap, `run_study`, `label_integrity`),
`train_futures.py` (new stage G + `run_exits` + `JOB_MODE=exits`, one-way like pack; `run_walk_forward(..., keep=None)` stores per-row predictions/thresholds WITHOUT changing the signals - tested bit-identical), tests `test_exit_research.py` (19), `test_exit_stage.py` (6).
Decisions inside the frozen text (flagged for the record): (1) 'same entries' = the trades the BASELINE portfolio takes; a rule that exits earlier does not let another signal in (c1 is the only rule that changes the set; compared unpaired, Welch);
(2) the per-hour re-score uses the model of the fold that CONTAINS that hour (a position open across a refit boundary is scored by the new model, as live would) and a coin-hour without a shard row (vol24 < 5M$ etc.) gives no decision; (3) a rule decided at the close of bar t exits at the open of
bar t+1; (4) the oracle = best of {baseline R, closing at the open of any later bar incl. the extra taker cost}; (5) the bootstrap for c1/c2 is on the REALISED equity curve, MTM comparisons on the real bar-close paths; (6) (d) reverse = the a1 exit followed by the opposite trade under the same plan, report only.
INTEGRITY GATES in stage G (it stops with a RuntimeError, nothing else is run): control (taken n == 2320, mean within 0.0015 of +0.137, maxDD within 0.4 pt of -9.3 %) and the label plan reproduced by the simulator (>= 99.5 % identical within 1e-4 R, rest within 0.02 R).
Run: Railway futures-trainer service, variable JOB_MODE=exits (+ JOB_ENABLED=true, MAX_RSS_MB as for the full build), redeploy once; output exits_report.txt / exits_results.json in the build's workdir and the Railway log.
STATUS: code + tests done; reviews + CI next.
NO-LOOKAHEAD REVIEW (2026-11-17, no-lookahead-reviewer): decision logic clean (rules read only bars/rows <= t, fold thresholds from train only, exit at the next open, keep= cannot change signals). Findings fixed in code without touching any frozen rule/criterion:
(1) a rule exit is REALISED one bar after the decision in the equity/MTM curves (`ehold`; the close mark of the decision bar stays unrealised; portfolio occupancy unchanged); (3) stage G now also checks `exit_research.portfolio == wf_futures.simulate_portfolio` on the real tier signals (INTEGRITY 2b)
and the pre-registered 'never-firing rule == baseline' check runs on up to 300 real taken trades (INTEGRITY 3), dropped signals are reported; label integrity covers EVERY signal; c2 uses the portfolio's own order; rows must be one contiguous time-ordered block per coin; kept predictions are float64.
DECLARED (not fixable without changing the data definition): (2) a shard row exists only if no filled bar lies in [t-300, t+48] and the horizon fits - a1/a2 cannot decide on hours without a row (suppresses exits, conservative, not strictly causal); the report prints the share of open hours that had a row.
STATUS: tests green; G1 + CI + final check next.
SECOND REVIEW PASS + SAFETY REVIEW (2026-11-17), all fixed without touching a frozen rule/criterion: INTEGRITY 3 now covers EVERY taken trade of both plans and compares R/hold/ehold/fired/path; label integrity reports skipped signals and fails above 0.5 % skipped;
the declared row-filter caveat is reworded ('direction NOT established') and the report adds a1/a2 re-run restricted to trades with a row on every open hour; memory guard covers the kept predictions and the study (per coin); run_exits uses the BUILD's thread count (the control
check compares n exactly), writes the report atomically and tolerates a malformed stage_F.json; tests: failing stage G leaves the finished build untouched.
RUN STEPS (Ahmed, Railway futures-trainer service): see the STOP report; output = log + <workdir>/exits_report.txt + exits_results.json.
STATUS: DONE locally, waiting for CI + Ahmed's master push (the trainer builds from master).
RESUME FROM: Ahmed pushes rm/T2.0-exit-research-prereg to master, then sets JOB_MODE=exits and redeploys the futures-trainer once; paste exits_report.txt back for research/RESULTS_T2_0.md / RESULTS_T2_1.md.

### T1.3f - futures shadow book scored when its frame lands, not inside the hook's 30 s wait (2026-11-17, branch rm/T1.3f-fut-deferred from origin/master 8e65f4d)
SYMPTOM (after T1.3e, eligibility fixed 162/513): fut1 gaps 22/28, last reason not_ready, rate '?', 0 trades. The frame lands after the 90 s grace + healing + an 18.6 s build, the hook's take() waits 30 s from ~:03-:05.
CHANGE: the bot hook passes a NON-BLOCKING probe (`fut_poll` = FutFeed.take(wait_s=0)). A futures book whose frame is not written yet is DEFERRED: nothing persisted, the hook returns immediately ('deferred'), the cycle thread is never held. A daemon thread `shadow-deferred`
(own thread; no trades state lock; per-book lock shared with the hourly worker) polls every SHADOW_FUT_POLL_S (2 s) and runs the SAME `_one` scoring (same costs, caps, 5M/10M tiers, max_open, signal log, rate monitor) the moment the frame exists; at SHADOW_FUT_DEADLINE_S (3000 s = :50 after the hour closed)
the hour is recorded as a gap 'not_ready' (a gap, not a failure: no suspension). A late frame for an hour older than the book's last scored hour is 'superseded' (never opens trades at stale prices). Without a probe (tests, legacy ctx) the old blocking take is unchanged.
VISIBILITY: the 'futfeed status' line shows 'frame ready +Ns after the hour (last k builds: median, max; shadow deadline +3000s)'.
Old test changed: test_futfeed_visibility exact status text gains the 'frame ready: none yet (shadow deadline +3000s)' fragment.
STATUS: tests green; reviews/CI next.
RESUME FROM: push rm/T1.3f-fut-deferred, cheap CI, STOP with the push command.
REVIEW (safety-reviewer, no blockers; 6 findings fixed): a frame landing after the :50 deadline is still a gap; a deferred job whose model fails is counted like an inline failure; the hourly worker never waits past its own budget on a book the poller holds ('fail:book_busy', not counted);
model loading is serialized; a tz-aware hour no longer breaks registration; the status line survives a concurrently appended history. Restart note: deferred jobs live in memory only - a restart between defer and scoring loses that hour (the next hour records 'missed_hours').
STATUS: DONE locally, CI next.

### T2.2 - c2 in live/testnet sizing behind SAME_DIR_HALF_SIZE (default OFF) (2026-11-17, branch rm/T2.2-same-dir-half-size from origin/master 9845ef7) - IN PROGRESS, NOT FINISHED
DONE: config.SAME_DIR_HALF_SIZE (False) + SAME_DIR_HALF_SIZE_MIN_OPEN=3 (constant); trades.sizing(risk_scale=1.0); execution._same_dir_risk_scale (counts OTHER same-side positions 'entering'/'open' on THIS engine; testnet and live separate) used in the entry sizing, records {p}_risk_scale / {p}_same_dir_open, one extra Arabic notice after the fill;
tests/test_same_dir_half_size.py (11, pass); G2 harness knob SIM_SAME_DIR_HALF=1 + invariants (T2.2 lines) in tests/test_long_run_simulation.py.
NOT DONE (resume here): G2 runs with the flag off (fingerprints must equal d036afa4.../456f98fd... n=360 and 3cc746d9.../adcc9fc8... n=361) and with SIM_SAME_DIR_HALF=1 (a background local run was started, result not read); register test_same_dir_half_size in chunks.py chunk 7; full G1; safety-reviewer; a CI leg for SIM_SAME_DIR_HALF=1;
full-matrix dispatch; G6 /e2e steps for Ahmed; STOP report with the push command. Known design note for the reviewer: the daily-loss/rolling guards sum R, a half-size trade contributes its full R but half the $ (conservative).
T2.2 REVIEW (safety-reviewer, no blockers, 4 findings): (1) guards sum R, a half-size trade counts its full R but half the $ -> the loss guards trip EARLIER (fails safe), winners are undervalued in $ for the guard; accepted, documented; (2) the same-direction count is best-effort under concurrent entries (two simultaneous sizings can both see 2 and both open full size = today's behaviour; caps unchanged);
(3) CORRECTED 2026-11-17 (Ahmed): MAX_OPEN_LIVE is 5 on Railway (code default 3, read from the env via _i('MAX_OPEN_LIVE', 3) - tested), so the rule CAN fire on live for the 4th and 5th same-direction position, as the research assumed; with the code default 3 it could not; (4) fixed: a re-sized signal drops a stale half-size mark. CI: new dispatch-only job g2-same-dir (SIM_SAME_DIR_HALF=1).
### T2.0 / T2.1 - RESULT (2026-11-17 10:44 UTC, run by Ahmed on the futures-trainer, integrity checks all OK; files research/RESULTS_T2_0.md, RESULTS_T2_1.md - figures as reported by Ahmed, per-rule tables to be added from exits_report.txt)
T2.0: oracle uplift +0.846 R (CURRENT) / +0.467 R (TP1) -> no STOP. T2.1: a1, a2, b1-b6 'no evidence' (a2, b4, b6 significantly worse); c1 fails; c2 IMPROVEMENT on both baselines (MTM maxDD CURRENT -14.2 % -> -8.7 %, TP1 -11.6 % -> -6.9 %, bootstrap CI excludes 0, Calmar better). d report only.
Backtest comparison: CURRENT +0.118 R (+82 %, Calmar 5.78, maxDD -14.2 %) vs TP1 +0.053 R (+54 %, Calmar 4.60, maxDD -11.6 %). NEXT: T2.2 c2 behind SAME_DIR_HALF_SIZE (default OFF).

T2.2 CHANGE 2026-11-17 (Ahmed): SAME_DIR_HALF_SIZE is now per engine: off | testnet | live | both (default off; an unknown value is the safe default off, never guessed; the old true/false values are not used). Tests for every value on both engines + the exact notice text. G6 = /e2e x3 + /exec_debug (the forced 4-same-direction step is dropped: it will happen naturally once testnet is on).
research/RESULTS_T2_0.md and RESULTS_T2_1.md are now written verbatim from the Railway log (rm/T2.results merged into this branch: ONE master push). Corrections to the first summary: a2 is significantly worse only under CURRENT after Holm (p 0.044; TP1 p 0.058), b4 and b6 are worse under both (Holm p 0.000/0.018 CURRENT, 0.003/0.010 TP1); c1 fails c-i+c-iii (CURRENT) / c-iii (TP1).

### E1 - Binance announcements watcher (delisting + monitoring tag) (2026-11-18, branch rm/E1-announcements from origin/master 7a33b5e; spec = Ahmed's message, ROADMAP has no E1 text)
SOURCES (public, no key/signature/account call; checked by hand 2026-11-18): CMS list `bapi/composite/v1/public/cms/article/list/query` catalog 161 (Delisting; also carries 'Binance Will Extend the Monitoring Tag to Include ...' and 'Binance Futures Will Delist ...' notices), CMS detail (only for 'Multiple contracts' notices whose symbols are in the body), public fapi exchangeInfo (<= 1/h) to map tickers to real USDT perpetuals incl. 1000x/10000x/1M multiplier variants.
PACING: one poll / 15 min (ANNOUNCE_POLL_S), >= 2 s between requests (ANNOUNCE_GAP_S), <= 3 detail fetches per poll, 10 s timeout, generic User-Agent, no retry loop; a failed poll changes nothing; no successful poll for ANNOUNCE_BLIND_H (6) h -> one alert per day (fail-open: the watcher never stops trading by itself).
FLAGS: futures delist (symbols in the title or body), spot delist (tickers -> futures symbols that exist), monitoring tag add/extend; a 'remove ... Monitoring Tag' notice clears that symbol's monitoring flag; flags expire after 60 days; persisted in DATA_DIR/announcements.json.
EFFECTS: (1) execution refuses to open a flagged symbol on testnet AND live (status skipped_flagged + one Arabic message); (2) /flags lists every flagged symbol with kind, announcement title and date; (3) a NEW flag sends one summary + an IMMEDIATE alert per open engine position (testnet/live, 'entering'/'open') or manual position on it, repeated every ANNOUNCE_REMIND_H (6) h while it stays open - the bot never closes anything (the decision stays with Ahmed).
DEFAULT: ANNOUNCE_WATCHER = True (read-only watcher + an extra entry refusal; set false to disable thread, gate and data).
STATUS: tests green (21), reviews/CI next.
E1 REVIEW (safety-reviewer, no blockers, 5 findings, all fixed): a delisting now REPLACES a weaker monitoring flag (and is announced), and a 'remove monitoring tag' notice can only ever clear a monitoring flag; pair-style titles ('XYZ/BTC') flag only the base and BTC/ETH/BNB/FDUSD/TRY/EUR are never tickers;
each article is processed in its own try (one malformed article cannot lose the others' alerts; releaseDate must be a number); an empty 200 after we have history counts as a failed poll and the first-ever failure only starts the blindness clock; `seen` keeps insertion order (the oldest 400+ are dropped, not random ones); request gap floor 0.5 s whatever ANNOUNCE_GAP_S says.
Notes: /flags is read-only (like /health, not owner-gated); FUTURES_BASE=testnet would resolve against the testnet symbol list (flagging only, no orders); a stray DATA_DIR/announcements.json is read by any test/sim that does not patch the store (CI: none exists).
STATUS: tests green (27); G1 + cheap CI + full matrix next.

### T0.7 - 'position flat?' check (~60 s) (2026-11-18, branch rm/T0.7-live-flat-check from origin/master a9d3d7d)
DESIGN: `execution.flat_check_tick(st, ctx, force=False)`, run by its OWN daemon thread (`_flat_check_loop`, started with the SL watchdog, 10 s ticks; never on the SL watchdog's thread) and acting at most every FLAT_CHECK_INTERVAL_SECONDS (60 s) when `config.FLAT_CHECK` (off | testnet | live | both, DEFAULT OFF, strict parser) names the engine. ONE all-positions read per interval (zero calls when nothing is tracked);
a tracked-open signal whose symbol is absent gets an exact per-symbol re-read UNDER the T0.5 reconcile claim (`_claim_reconcile`, a leaf dict lock held by RECONCILE passes - a pass that holds it makes the check skip that signal; NOTE: a bot-event exit's close -> verify flat -> cancel does NOT take the claim, it stays safe because the check cancels only after TWO independent flat reads and every cancel/announcement is idempotent; no network inside any lock) and only if that is flat too `_finalize_close` runs
(the same function a reconcile pass uses: status flip under the lock, announce-once marker from T2.dup, cancel stragglers with known_flat). Entries still in flight are skipped; a failed read finalizes nothing. No new Arabic text, no new order type, SL untouched.
SIM: SIM_FLAT_CHECK=1 turns it on in G2 for both engines (called every cycle, forced) with the invariant 'every _finalize_close happens while the fake exchange position is really flat' and 'the check finalized at least one close'; dispatch-only CI leg `g2-flat-check`. Default-off fingerprints must stay equal to the baselines.
Tests: tests/test_flat_check.py (16).
STATUS: tests green; reviews + CI next. Rollout: FLAT_CHECK=testnet, then live, then both (Ahmed).
T0.7 REVIEW (safety-reviewer, no blockers, 5 findings): (1) fixed - own thread + skipped while any tracked signal of the engine is missing its SL; (2) fixed - docstring/PROGRESS no longer claim bot-event exits hold the claim; (3) tolerated - a close_reason written by the flat check first can read 'closed' instead of the exit reason (reporting only); (4) fixed - tests now record cancels (none on a stale read / held claim / failing re-read), failing exact read, hedge leg; (5) pre-existing testnet blanket-cancel window, unchanged.
### B1 (Lane B) - SL-management research (branch rm/B-sl-management from origin/master 7a33b5e; research only) - pre-registration FROZEN 2026-11-18 (research/PREREG_B1_SL_MANAGEMENT.md, Ahmed approved all 6 decisions + the optimistic tie bracket, report only)
IMPLEMENTED: sl_research.py (simulate_sl + run_sl_study; exit_research.py untouched), train_futures.py stage H + run_slmgmt + JOB_MODE=slmgmt (one-way, like exits), tests/test_sl_research.py, chunk 7 registration. Gates inside the run: 1, 2, 2b (as T2.1), 3 (no SL management == T2.1 simulator), 3b (baselines == RESULTS_T2_1 numbers), 4 (never-reached trigger == plain plan), 5 (invariants).
NO-LOOKAHEAD REVIEW (2026-11-18): no leaks. Fixed: gate 5 now also checks a moved-SL exit is never worse than the original SL; report prints the share of triggers on the ENTRY BAR (pessimistic rule always stops those at entry: penalises s1/s3/s5) and the moved-SL exits filled at the open; causality test (garbage after the exit bar changes nothing). Documented, unchanged: r-ii requires the bootstrap median >= +2 pt (the T2.1 wording 'holds at the bootstrap median'); verdict text may read 'fails <criteria>' (cosmetic, = no evidence); RISK REDUCTION is only awarded when IMPROVEMENT is not.
RESUME FROM: cheap CI, then Ahmed pushes and runs JOB_MODE=slmgmt; paste slmgmt_report.txt back for research/RESULTS_B1.md. Then B2 (E2 macro events) - not started.

### Low-risk message batch (2026-11-18, branch rm/msg-batch from rm/T0.7-live-flat-check cd60d7a - needs T0.7's FLAT_CHECK in config; push AFTER T0.7)
TEXT ONLY, no behaviour change: (1) AUTO-mode TP/SL tracking messages (and any signal that has a live engine trade) get the label '📊 تتبع الإشارة (مش صفقتك الحقيقية - صفقة البوت الحقيقية ليها خطة خروج تانية)' - the message itself is unchanged below it; announce-once untouched.
(2) AUTO: no 'إشارات لسه منتظرة قرارك' section in /status and no 'خلصت بدون رد / لسه منتظر' counters in the daily report (nothing waits for a decision in AUTO); MANUAL/CONFIRM unchanged.
(3) /flags starts with the effective value of FLAT_CHECK, SAME_DIR_HALF_SIZE, ANNOUNCE_WATCHER, SHADOW_ENABLED, FUTFEED_ENABLED as the bot parsed them, each '(default)' when its env variable is unset, '(env)' when set, '(default (env value ignored))' when the strict mode parser refused the value; main() logs ONE line with the same values at startup.
Old tests changed: the two exact-text /flags assertions in test_announcements (the header now comes first). New: tests/test_msg_batch.py (9).
STATUS: tests green; review + CI next.
MSG BATCH REVIEW (safety-reviewer, no blockers, 2 low): (1) accepted - switching CONFIRM -> AUTO while signals are still pending hides them from /status (text only; nothing executes or cancels; they expire by themselves); (2) /status in the new test uses the same handler and stubs as the existing /status tests (no network reached).
### B1 (Lane B) - DONE 2026-11-18: research/RESULTS_B1.md (verbatim from the trainer log, research/logs/b1_slmgmt_railway.json). All integrity gates OK; s1-s5 = no evidence under both baselines, no RISK REDUCTION; SL-move effect -0.043..-0.130 R/trade. Decision: keep the fixed SL, no bot change. B1 closed. Next: B2 pre-registration DRAFT (research/PREREG_B2_MACRO_EVENTS.md, branch rm/B-prereg-b2).

### Orphan recovery at startup - live (2026-11-18, branch rm/orphan-recovery-startup from rm/msg-batch c3822a4: needs config.effective_flags from the message batch; push AFTER rm/msg-batch)
FOLLOW-UP (a) of 2026-11-11. TESTNET already calls `recover_orphaned_entries` at startup (bot.main); LIVE did not - a live entry left 'entering' by a crash (position may exist, SL not yet placed) waited for the hourly reconcile.
CHANGE: `execution.live_startup_recovery(st)` behind `config.LIVE_STARTUP_ORPHAN_RECOVERY` (bool, DEFAULT OFF, listed in /flags): for every live signal 'entering' it runs the SAME `_recover_entering_one` the testnet engine and the T0.13 watchdog use (adopt + protect a filled entry, settle an unfilled one by the T0.13 rules; no new recovery logic), one signal's failure never stops the others,
never raises, returns {'entering': n} (None when off / live engine off). bot.main calls it BEFORE `live_start_sl_watchdog`, then saves under trades.LOCK. Nothing new is placed that the existing recovery would not place; the SL is never touched except to be placed.
SIM: SIM_STARTUP_RECOVERY=1 (+ SIM_ENTRY_TIMEOUT_FILLED=0.3) calls it at every simulated restart; dispatch-only CI leg `g2-startup-recovery`. Tests: tests/test_startup_recovery.py (7); test_msg_batch exact header gained the sixth flag line.
STATUS: tests green; reviews + matrix next. Rollout: LIVE_STARTUP_ORPHAN_RECOVERY=true (Ahmed), verify on the next deploy log line 'live startup recovery: N entering signal(s) handled'.
STARTUP-RECOVERY REVIEW (safety-reviewer, no blockers, 4 findings, fixed): (1) the live one-way (Hedge) check `startup_check(_LIVE_CTX)` now runs first, like the testnet path; (2) GIVE UP ONLY ON POSITIVE EVIDENCE: every live 'entering' signal without a marker is marked unconfirmed at startup (T0.13), so a flat read right after a crash can never error-close an order the exchange is still processing - the existing rules adopt a position that exists, keep waiting inside the 120 s grace and close only when the order is known to be gone; the 10 s SL watchdog keeps handling marked signals;
(3) a total time budget LIVE_STARTUP_RECOVERY_BUDGET_S (60 s): signals beyond it are marked and left to the watchdog, startup is never held by a slow exchange; (4) tests: flat/no-marker waits, not-found past the grace is closed by the T0.13 rule, filled order + position adopted, one-way check first, budget hand-over; the vacuous assertion removed.

### T1.4 - Promotion flow, bot side: DESIGN NOTE (2026-11-18, branch rm/T1.4-promotion-design from origin/master 08f19df; NO CODE YET - waiting for Ahmed's decisions D1-D4)
GOAL: later (decision ~mid-December) switch the live ENTRY model from xs1-ref to a shadow challenger safely, with a one-command rollback. Entry/SL/sizing code is NOT changed.
FINDING THAT SHAPES THE WORK: the live cycle builds features from SPOT candles of the spot universe (bot.run_cycle ~1161) and the champion predicts on that. The shadow challenger fut1 is a FUTURES-feed model (futures candles, 513-coin xs ranks, frame written by futfeed ~+20-150 s after the hour). A pointer switch alone therefore works only between SPOT-feed models; promoting fut1 also needs a live
'futures candidate path' (candidates from the futfeed frame instead of the spot cycle). => split: T1.4a (this note: comparison, minimums, switch, rollback; same-feed models) and T1.4b (live futures candidate path behind its own flag, own full matrix/G2 variant, decided later). `/promote` of a futures-feed challenger says 'needs T1.4b' and refuses until then.
WHAT / WHERE:
- `promotion.py` (new, pure + one small file): side-by-side from the shadow data (shadow_report.collect: shadow trades, mean R +/- SE, win %, maxDD, days of data, signal rate, coverage gaps), the MINIMUMS check, the active-model pointer `DATA_DIR/active_model.json` (written tmp + os.replace = the ONE commit point of a switch), the switch log.
- bot.py: `/promote` (owner only; with MODEL_PROMOTION=off it shows the comparison and says the switch is disabled), `/promote <challenger id>` -> step 1 message with the table + the minimums verdict + buttons; step 2 = a second confirm tap carrying the challenger's short hash (tokens expire in 5 min, owner-sender check like /restore); `/rollback_model` (one command, owner only, no confirm: it restores the previous pointer). Callback handlers owner-gated.
- the cycle reads the active-model pointer ONCE at its start (a local), so a switch applies from the NEXT cycle; never mid-cycle. Open trades are never touched: they keep their own plan/SL/TP (the engine reads the signal's own fields), nothing in execution.py changes.
- model loading: the new model is loaded AND smoke-predicted on the last frame BEFORE the pointer is written (a corrupt artifact refuses the switch); the previous model stays loaded in memory + its directory is never deleted -> rollback in seconds.
- registry: the champion/challenger roles flip through a new `Registry.promote(rid, by)` (human approved; the existing set_status refusal stays for the runner); the old champion becomes 'challenger' (kept in shadow) not 'retired', so it keeps being scored.
FLAGS (defaults off): `MODEL_PROMOTION=off|on` (the switch AND the rollback are refused when off; the comparison view always works). No other flag.
MINIMUMS (my proposal; Ahmed decides; any one unmet = refusal with the list of what is missing): (1) >= 14 days of shadow data for the challenger and >= 60 closed shadow trades; (2) scored hours >= 90 % of the champion's scored hours in the last 14 days (gaps <= 10 %); (3) challenger mean R >= champion mean R - 0.05 R AND mean R > 0 (non-inferiority beyond noise; SE shown); (4) challenger maxDD not worse than the champion's by more than 5 points; (5) signal rate inside the [2.5 %, 10 %] band and no drift flag; (6) not suspended, 0 consecutive failures, 'frame ready' margin ok (no 'not_ready' gaps in the last 7 days);
(7) the registry entry carries its WF evidence block with the pre-registered verdict 'pass' (>= +0.02 R vs champion with >= 2 SE, drawdown not worse, >= 4/5 half-years) - written by a person/script, never by the bot; (8) no live entry in flight, not within 10 min of the hour; (9) feed kind of the challenger == the live feed kind (until T1.4b).
CONTINUITY: the live rolling-R guard, daily loss limit and equity stop keep running unchanged across the switch (they read live R, not the model). The signal-level PERF guard (`recent_closed_by_version`, window 100) starts counting from zero for the new model_version (stated in the switch message); the previous model's 300-signal evaluation is frozen as it stands (its signals keep their model_version).
RESTART IN THE MIDDLE OF A SWITCH: the pointer file write is atomic (tmp + os.replace): either the old or the new model is active after a restart, never a mixture; a log record {phase, from, to, at, announced} is written FIRST as 'pending' and flipped to 'done' after the commit; at startup a 'pending' record whose pointer already names the new model is completed (announcement sent once, announce-once marker), one whose pointer still names the old model is discarded with a log line. The rollback uses the same file.
TESTS PLANNED: every minimum refused below its threshold (and the exact Arabic refusal text); switch + rollback restore the same model object/outputs; open trades byte-identical across a switch (plan, SL, TP ids, status); restart at each point (before pointer, after pointer before announce, after announce); feed-kind refusal; corrupt artifact refusal; non-owner silence; two-step expiry; flag off refusal; G2 knob SIM_PROMOTION (switch + rollback at random hours + restarts; invariants: no duplicate signal ids, open trades untouched, exactly one champion).
DECISIONS NEEDED FROM AHMED: D1 split into T1.4a/T1.4b as above (or build the futures candidate path now)? D2 the minimums above (change any number)? D3 confirm = two taps (button, then a button carrying the challenger's short id) - OK? D4 should the old champion stay in shadow after a switch (my proposal) or be retired?
STATUS: design only.

### T1.4a - Promotion flow, bot side: DECISIONS + BUILD (2026-11-18, branch rm/T1.4a-promotion from rm/T1.4-promotion-design)
DECISIONS (Ahmed): D1 split approved (T1.4b blocked by the fut1 signal-rate investigation, added to ROADMAP); D2 minimums 1-9 as proposed + 10 same window (overlap of the books' records, the champion book only after the last applied switch), 11 same accounting, 12 refuse while any safety stop is active (daily loss, equity stop / rolling-R force-manual, paused); minimums live in ONE block `promotion.MINIMUMS` (values printed in the /promote table; a change is a reviewed code change); D3 two taps, /rollback_model without confirm, applied from the next cycle, logged + announced; D4 the old champion stays in shadow.
BUILT: `promotion.py` (pure; no execution/binance/telegram imports): compare() / evaluate() (13 checks) / texts; the pointer `DATA_DIR/active_model.json` (atomic tmp+fsync+os.replace, .bak, corrupt -> .bak -> empty + alert); request() (command thread, only writes `pending`), apply_pending() (CYCLE thread at the start of run_cycle via `bot._sync_model`, never mid-cycle).
APPLY ORDER (a restart between any two steps is safe): 1 load + smoke-predict the target in memory (corrupt/NaN/unknown-feature/bad-threshold artifact REFUSES, nothing changed) -> 2 archive the old champion's artifacts into registry/<old>/ (rollback target + it stays scoreable in shadow) -> 3 registry.swap_champion (atomic, idempotent; challenger count unchanged) -> 4 COMMIT the pointer (active/previous/log, pending cleared). A crash after 3 leaves `pending` + from_id: the next start completes it. A pending older than 2 h is discarded, never applied stale.
bot.py: /promote [id] (owner only: no id = list; id = table + minimums; buttons only when MODEL_PROMOTION is on AND every minimum holds), tap 1 -> final confirm carrying the challenger's short id (sha1 of id|trained_at), tap 2 writes the request; both taps re-evaluate everything fresh; tokens 5 min, in memory; /rollback_model (owner; works whenever a switch happened EVEN with the flag off - a rollback you cannot do is a trap; DEVIATION from the design note's "refused when off", risk-reducing only); `_sync_model` also loads the pointer's active model after a restart (failure -> default model keeps trading + ONE alert) and announces every record exactly once (marker persisted BEFORE the send). The shadow hook passes `champion_meta=None` once a switch happened (the registry is authoritative; otherwise ensure_champion would flip the roles back); auto-retrain is skipped while a promoted model is active (/rollback_model first).
Model(dir_=...) pins a model to a directory; Registry.archive_artifacts / swap_champion are new (the existing set_status 'champion' refusal for the runner stays).
FLAG: MODEL_PROMOTION (bool, default OFF, listed in /flags + the startup line). With it off /promote shows the comparison read-only.
HONESTY NOTES: (1) minimum 11 as written ("same fee model as the live JOURNAL, after commissions") cannot be met by shadow books: shadow net R = realized R - a flat SHADOW_COST_FRAC (0.08% of price round trip), NOT the journal's real commissions. What is enforced instead: both books use the SAME cost function, verified per trade (net_R == realized_R - cost_r), and the table header says so. (2) minimum 4 "5 points": implemented as 5.0 R of cumulative-net-R drawdown (peak to trough); change `max_dd_worse_r` if you meant equity percent. (3) a promoted spot model may only use features the live code already computes (the default model's list + xs_*): a retrain with NEW features needs a features change first (T1.5). (4) the shadow 'champion' book mixes the two models after a switch; the comparison therefore starts after the last applied switch.
SIM: SIM_PROMOTION=1 (needs SIM_SHADOW=1): a promote/rollback request every 37th cycle applied at the cycle boundary, every restart re-syncs from the pointer; invariants: an open trade is byte-identical across every switch, exactly one champion, every switch announced once, >= 2 applied. Dispatch-only CI leg `g2-promotion`.
TESTS: tests/test_promotion.py (61): every minimum 1-13 refused (+ exact Arabic text of every check line), the table/verdict/flag-off texts, promote/rollback, corrupt/NaN/unknown-feature/bad-threshold artifact refused, stale request discarded, restart after the registry swap before the pointer commit, restart with the pointer set (fresh process) loads the promoted model, active model failing to load alerts once and trades the default, open trades byte-identical + no order call across a switch and a rollback, announce-once across cycles and a restart, two taps (short-id / token expiry / changed conditions / non-owner / cancel / second pending), the shadow hook stops passing champion_meta, auto-retrain skipped, module has no order/network imports, `_sync_model` runs before any fetch. Mutation-checked: min_trades=0, no smoke test, no archive, in-flight ignored, announce without marker, unknown stop allowed -> each makes a test fail.
No-lookahead reviewer: not needed (no features, labels, training or evaluation code changed; the comparison only reads the shadow books' closed trades).
STATUS: built; reviews + full matrix next.
T1.4a REVIEW (safety-reviewer, NO blockers, 8 findings, fixed): (1) apply_pending refuses a PROMOTE when MODEL_PROMOTION was turned off after the request ('flag_off'; rollback stays allowed); (2) archive_artifacts copies into a temp dir and renames, and needs model_L/model_S/meta.json (no half copy looks complete); apply refuses 'champion_mismatch' when the model in memory is not the registered champion (e.g. a retrain was loaded); (3) a rollback accepts a suspended/retired previous model (swap_champion allow_inactive only for rollback); (4) an interrupted switch (registry already swapped) is completed whatever the request's age; (5) the announcement says auto-retrain stays off while a switched model is active; (6) the rollback text no longer claims a zero start for the perf guard (the old version's trades count). Tests added for 1-4 and 6; finding 7 (long table) fails safe, left.
### B2 (Lane B) - macro events (FOMC/CPI/NFP): pre-registration FROZEN 2026-11-18 (research/PREREG_B2_MACRO_EVENTS.md, branch rm/B-prereg-b2); CSV research/data/macro_events.csv sha256 3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b (122 rows, 121 study=1). Any later change = new version.
IMPLEMENTED: macro_research.py, train_futures.py stage I + run_macro + JOB_MODE=macro (one-way, trainer only), tests/test_macro_research.py (14), chunk 7 registration. Gates inside the run: CSV sha256/counts/times at the very start, 1, 2, 2b (T2.1), 3 (baselines == RESULTS_T2_1), 3b (empty event list == baseline).
RESUME FROM: no-lookahead review findings, cheap CI + full matrix (workflow_dispatch), then Ahmed pushes (batched with rm/B-results-b1) and runs JOB_MODE=macro; paste macro_report.txt back for research/RESULTS_B2.md.

### B2 (Lane B) - DONE 2026-11-18: research/RESULTS_B2.md (verbatim from the trainer log research/logs/b2_macro_railway.json). All gates OK; e1a/e1b/e3 = no evidence, e2 = underpowered, Holm p 1.000 everywhere; no macro-event filter in the bot, E2/B2 closed. Descriptive hints (CPI entry window, NFP fade) parked, each needs its own pre-registration. Branch rm/B-results-b2.

### Spot 418 bans: DIAGNOSIS + observability (2026-11-18, branch rm/spot-418-obs from rm/T1.4a-promotion 0e3109c)
DIAGNOSIS (read-only; Railway logs + /data/health_events.jsonl since 2026-11-12): 21 aborted kline fetches, ALL a 418 on the FIRST spot request of the cycle (never a 429 first, so no 429->418 escalation by us); they land at :03-:05 UTC (after our start delay), e.g. 11-16 19:04 and hourly 21:03..03:04 (7 in a row). Today 09:52:02 and 11:03:07: `exchangeInfo` -> 418 with X-MBX-USED-WEIGHT-1M = 837 / 846 (~14% of 6000) although our process had sent NO spot request for 55+ minutes => the IP was already banned by OTHER traffic on the shared Railway egress IP. Our client already never retries inside a ban (T0.4e). Our own peak is ESTIMATED ~1300-1900 weight in the busiest minute (150-250 coins + 64 train symbols x 3 klines x weight 2 in ~25 s), 21-31% of the limit.
OBSERVABILITY (LOW): weightlog.py + one hook in binance._get: per SPOT response the exchange's X-MBX-USED-WEIGHT-1M and our own estimated weight, aggregated PER MINUTE into DATA_DIR/spot_weight.jsonl (newest ~48 h), `/weight` (owner) shows the busiest minutes with used / ours (estimate) / the rest (= other tenants). Flag SPOT_WEIGHT_LOG, default ON (Ahmed asked for it), read-only, never raises, spot group only. tests/test_weightlog.py (11).
T1.4a FOLLOW-UPS (Ahmed 2026-11-18): the /promote table shows the live journal's real-fee mean R (INFO ONLY, never a check) and minimum 4 reads '5.0 R (= 5% equity at RISK_PCT 1%)' (computed from config.RISK_PCT).
PLAN (Ahmed): (2) catch-up cycle when a spot ban ends before :30 (HIGH, design note first); (3) spot kline WebSocket like futfeed + no spot REST in normal operation (HIGH, flag default off); (b) incremental candles skipped unless (3) proves impossible.
