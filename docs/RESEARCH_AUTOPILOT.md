# DESIGN NOTE (no code) - Research autopilot: an automatic "brain" for the remaining research

**STATUS: v1.1 2026-12-08 (Lane B; Ahmed's answers to section 11 recorded at the end): v0 + the lab4 decisions of 2026-12-07 (exit family closed / F-EXIT paused, F0x = standing control) + section 12 (what brain v1 builds now, flags off). Scope cut approved by Ahmed 2026-12-07.** Frame: research/DESIGN_STRATEGY_LAB.md (families, ledger, holdout, stress), the frozen preregs and results so far (P-series, S1RM1, R-model). The autopilot does not replace those rules; it runs them on a schedule, several ideas per month.

## 0. What it is, and what it may never do
 * **Is:** a monthly loop on the trainer service: propose ideas -> write each one to the ledger and auto-freeze its prereg -> run the batch report-only -> correct for multiple testing -> report -> send any winner to the sealed holdout and then to shadow.
 * **May never:** run generated code (an idea is a CONFIGURATION of an existing, reviewed strategy family); change live trading, bot code, bot variables, risk settings or the SL rule; publish a model; touch the ai_signal_bot or futrec services; read the sealed holdout outside the one-look gate. A winner ends at "shadow + Ahmed's decision"; live use stays HIGH tier (flag default off, G2 unchanged at defaults, safety review, Ahmed decides).
 * **Dropped from the research plan (Ahmed 2026-12-07):** S1 (market-neutral), the limit-entry model (S4), tournament plumbing.

## 1. The monthly loop
| Step | When (UTC) | What |
|---|---|---|
| 1 Harvest | day 4 | read the ledger, last month's results, the live journal backup and walk-forward trades; build the evidence tables (section 3) |
| 2 Propose | day 4 | generate candidate ideas (section 3), filter near-duplicates of failed ideas (section 4), rank by value / cost, keep up to the month's budget (section 6) |
| 3 Freeze | day 4 | for each kept idea: ledger row + auto-frozen prereg (section 5), committed to the bucket and mirrored to the repo by Lane B (a dated record), BEFORE any number exists |
| 4 Run | day 4 (as built, v1.1) | all of the month's ideas in ONE report-only run on day 4 (MONTHLY_BRAIN_AUTO, cron `20 3 2,3,4,5 * *`), under the time / memory guards (section 6); day 5 = the brain dead-man; days 2-3 = the normal monthly job, untouched |
| 5 Decide | day 21 | Holm over every idea tested this month (control = F0x, the standing research control since 2026-12-07; its stressed lb95 is -0.0117, so the 2026-12-20 live review is the key check of the real edge) (+ DSR with N from the ledger), the standing verdict rules (stressed lb95, >= 3 seeds x 8 windows, refit-noise rule); winners -> one holdout look -> shadow queue |
| 6 Report | day 21 | research Telegram channel + the dashboard file (section 8); everything also in the ledger |
Several ideas per month: proposal = 4-8 (budget-bound, section 6); a month with fewer good candidates runs fewer.

## 2. Families = the only code the autopilot can run (each built once, reviewed, gated)
An idea is `{family, parameters}`; the family code is written by Lane B, passes the no-lookahead review and G1 like any trainer change, and exposes a fixed parameter schema with allowed ranges. New code = a new family = a normal human-reviewed branch, never the autopilot.
| Family | Parameters (allowed values fixed in the family schema) | Exists? |
|---|---|---|
| F-FEAT feature group on S0 or on the R-model | which group (from a fixed catalogue), target model | R-model v2 code + S0 walk-forward; the catalogue needs the archive downloader (S7 data) |
| F-FILTER filter on the F0 signals by one column at a train-fixed quantile | column, side, quantile {0.1, 0.2, 0.33} | small build (R1's machinery) |
| F-SIZE sizing overlay | the RM1 components, one or two at a time, grid {0, 0.15, 0.3} | yes (s1rm1_research / lab4) |
| F-EXIT exit rules / learned reviewer variants | - | **PAUSED 2026-12-07 (Ahmed):** exit family closed for the current S0 book after T2.1, B1 and lab4 (RESULTS_LAB4_PIT). May only return as a NEW family with NEW inputs (e.g. futures data), with its own prereg; the proposer may not generate F-EXIT ideas |
| F-HOR horizons (S5) | H {24, 72}, TP plan {TP1, CURRENT-scaled} | build (relabel + refit) |
| F-MR mean reversion (S6) | lookback {6, 24 h}, z {2, 3}, exit mean / 24 h | build (own label and model) |
| F-EVENT risk / event detector | detector (BTC shock, OI flush, funding spike, liquidation burst later), action {skip entries, size 0.5x} for N hours | build |
| F-MKT market-direction model (R-model) | target horizon {24, 48, 72}, feature groups | yes (v2), v3 needs the archive data |

## 3. Where ideas come from (all inputs are search-window data; none reads the holdout)
 * **Ledger mining:** for every family, the results so far (pass / fail / NO EVIDENCE, effect sizes, which component helped in an ablation) -> neighbours of promising configurations (one grid step on one parameter), never re-tests of failed ones (section 4). Example: I-001 came from the RM1 ablation.
 * **Loss autopsy (live + walk-forward trades):** each losing trade is tagged with what was known at entry and during the hold (side, regime columns, BTC move against, funding, hours held, exit reason, live-vs-sim gap). Clusters whose mean R is worse than the book by a day-block t <= -2 (on the search window, counted) become F-FILTER / F-EXIT / F-EVENT candidates. Live trades are few: they rank ideas, they never decide a verdict.
 * **Data mining:** univariate scans of catalogue columns against the trade outcome and the 48 h market direction on the search window (rank IC with day-block SE, Benjamini-Hochberg at 10 % inside the scan). Survivors become F-FEAT / F-FILTER candidates. The scan itself is logged as a trial batch, so ideas from it are counted.
 * **Optional LLM reader (default OFF):** reads public paper abstracts (e.g. arXiv q-fin) and maps an idea onto ONE family + parameters through a fixed JSON schema; output that does not validate is dropped; it never writes code and never sees our data, the holdout or any private detail (only public text goes out; its API key lives in Railway Variables only; monthly spend cap).
 * **Ranking of the proposals:** expected value (prior effect size from evidence, the family's past hit rate) / compute cost; ties broken toward families with fewer recent failures and toward ideas that add new information (a new data source beats a parameter neighbour).

## 4. Learning from failures (no near-duplicates)
 * Every idea has a signature: family, target, the parameter vector, the data columns it uses. A new idea is REJECTED as a near-duplicate when it is in the same family and target as a failed idea and differs by at most one grid step in one parameter, or uses the same column set in the same role.
 * A family with 3 consecutive NO EVIDENCE / NOT PASSED results is frozen for 3 months unless a new data source or a new target enters it (written in the ledger).
 * F-EXIT is paused by Ahmed's decision of 2026-12-07 (see section 2), independent of the 3-strike rule.
 * Example with today's results: R-model v2 (7 market columns, 48 h) failed the skill gate -> the same model at 48 h with the same columns is blocked; v3 is allowed because it adds a new data source (funding / OI / premium). S1 is dropped entirely.
 * Rejections are logged too (what was proposed and why it was rejected), so the proposer can be audited.

## 5. Auto-frozen preregistration (per idea, before its run)
 * Generated from the family's prereg TEMPLATE (written and frozen once by a human, like the R-model / exit preregs) + the idea's parameters: question, control (F0x on PIT + exclusion), arms, the standing verdict rules (stressed lb95 > 0 and not below the control's, >= 3 seeds x 8 windows, criterion 8, the refit-noise rule 13.0a, long / short not negative), integrity checks of the family, expected effect and the stop rules.
 * Its sha256 goes into the ledger row with the date; the runner refuses an idea whose prereg hash is not in the ledger, or whose prereg changed after the freeze. Lane B mirrors the month's preregs into the repo (research/autopilot/YYYY-MM/) as a dated commit.
 * Nothing in a prereg can be edited after its run starts; a fix is a NEW idea (counted).

## 6. Budget, run order, stop rules
 * **Compute (proposal, Ahmed to set):** <= 8 trainer hours per month for the autopilot, <= 90 min per idea (a hard time guard stops the run and marks it NOT COMPLETED, counted), the auto month runs with its own guard MONTHLY_BRAIN_MAX_RSS_MB (default 5300; the trainer container limit is 7629 MB, measured peak so far 2564 MB) while MAX_RSS_MB stays 3000 for the normal job, one run at a time, never during the monthly job window (days 2-3). Each family states its expected runtime from a profiled window; the per-part timing line (added 2026-12-07) is mandatory in every run so a slow run is visible after one window.
 * **Money:** the Railway compute of those hours plus the LLM cap if switched on; the actual cost is measured from the first two months and reported in the monthly message (no estimate is invented here).
 * **Order:** cheapest high-value first; an idea that needs data not yet downloaded waits; an idea whose prerequisite failed (e.g. a R-model-based filter when the R-model gate fails) is skipped and logged.
 * **Stop rules:** integrity failure -> that idea STOPS (NEEDS DECISION) and the family is paused until a human looks; 2 integrity failures in one month -> the whole month stops; time / memory guard hit -> NOT COMPLETED; budget used -> the rest moves to next month's queue (re-ranked).

## 7. Statistics and the path of a winner
 * **Holm across all ideas tested in the month** (each idea's primary test, base and stress separately), yearly alpha 0.05, so each month tests at 0.05 / 12 = 0.0042 (from template v2, 2026-12-26); DSR with N = all ledger rows; the multi-seed and window rules of each family.
 * **Sealed holdout:** all spot history up to the pinned END_MS 2026-12-01 has been looked at, so it cannot be a holdout. Proposal: the holdout is the data AFTER the autopilot freeze (forward), sealed by date and hash; first look possible when 120 days exist (about 2027-04); one look per candidate, logged; a looked-at block joins the search window afterwards (Lab design 2.1).
 * **Winner path:** monthly Holm pass -> one holdout look (must not be worse than the control on mean R and stressed lb95) -> shadow (150 trades AND 20 signal days after the freeze) -> report to Ahmed -> Ahmed decides; any live change is a HIGH-tier branch by Lane A.

## 8. Output: Telegram and the dashboard (format to agree with Lane A)
 * **Telegram (research channel, existing package send):** one monthly summary (ideas proposed / rejected as duplicates / run / completed, the Holm table, winners and their next step, budget used, failures that need a human) + one message per idea with its verdict line; long text split at 4096 characters.
 * **Dashboard file (proposal):** `research/autopilot/YYYY-MM/summary.json` in the bucket, written once at step 6:
   `{"month": "2026-12", "schema": 1, "budget": {"hours_used": ..., "hours_cap": ...}, "ideas": [{"id": "A-2026-12-01", "family": "F-FEAT", "params": {...}, "source": "ledger|autopsy|mining|llm", "prereg_sha256": "...", "status": "completed|stopped|not_completed|skipped", "primary": {"metric": "mean_R_diff", "base": ..., "stress": ..., "t": ..., "p": ..., "holm_p": ...}, "verdict": "PASS|NO EVIDENCE|WORSE|FRAGILE|NOT READ", "next": "holdout|shadow|none", "runtime_s": ..., "peak_rss_mb": ...}], "rejected": [{"proposal": ..., "reason": "near-duplicate of I-xxx"}]}`
   Lane A owns the dashboard; field names and where it reads the file are agreed with Lane A before the build.

## 9. First queue (Ahmed 2026-12-07)
 1. **R-model v3:** + funding / OI / premium market-level groups from the public archive (NOTE_FUTREC_SERIES); a new trial (v2 failed the gate); same Stage F-R gate. Prereg draft: research/PREREG_DRAFT_R_MODEL_V3.md (2026-12-08; data ~24 000 files / ~175 MB, a fetch-only job first).
 2. **S6 mean reversion** (F-MR): own label and model, lookback {6, 24 h}, z {2, 3}.
 3. **Risk / event detector** (F-EVENT): BTC shock / OI flush / funding spike -> skip or halve entries for N hours, vs F0x.
 4. **24 h / 72 h horizons** (F-HOR, S5).
 Done 2026-12-07: lab4 (exit model Stage F-E NOT PASSED -> exit family closed; I-001 NO EVIDENCE; RESULTS_LAB4_PIT). Closed / not promotable: fut1 (shadow: worse than the live model, -0.56 R over 528 h).

## 10. Build order (each a normal Lane B branch, LOW tier, G1)
 1. Archive downloader for funding / premium / metrics (S7 data), cached, checksummed.
 2. Family schema + runner (`JOB_MODE=autopilot`, default off) with the ledger hash check, the time / memory guards and per-part timing.
 3. Prereg generator from frozen templates; the holdout guard (search path cannot read it; tested).
 4. Proposer v1: ledger mining + duplicate filter (no LLM); then loss autopsy and mining scans; LLM reader last and optional.
 5. Reporter: Telegram + summary.json (after the format is agreed with Lane A).

## 11. Open points for Ahmed
 1. Budget: 8 h / month and 90 min / idea, 4-8 ideas a month - OK? 2. Holdout: forward from the autopilot freeze, first look ~2027-04 - OK, or accept looked-at history as a weaker pre-filter until then? 3. Holm per month (proposal) or an alpha budget across months? 4. LLM reader: off at the start (proposal), and its monthly cap if on. 5. The family templates (F-FEAT, F-FILTER, F-EVENT, F-MR, F-HOR) are written and frozen by a human once each - OK that this is the only human prereg work left? 6. Brain v1 (section 12): F-SIZE and F-FILTER as the first two runnable families - OK? Their templates come to you for freezing before any brain run. 7. Where the brain's dashboard rows live: the trainer writes them to its out dir + Telegram, Lane B commits them (proposal), or Lane A's dashboard reads summary.json from the bucket directly?

## 12. Brain v1 - what is built now (2026-12-08, rm/B-brain-v1, trainer only, LOW, every flag default off)
The parts that need no new family and no data download; they make the loop real end to end on the families that already exist.
| Part | Module / flag | What it does |
|---|---|---|
| a Proposer | `brain.py` `propose()` | reads research/lab/ledger.csv + studies.csv + the FAMILY REGISTRY (each family: schema of parameters with a fixed grid, status ACTIVE / PAUSED, a runner name); proposes the neighbours of non-failed configurations and the unexplored grid cells of ACTIVE families; REJECTS near-duplicates of failed ideas (same family + target, <= 1 grid step on one parameter, or the same column set in the same role) and anything in a PAUSED family (F-EXIT); ranks by prior / cost; keeps up to the month's budget; every rejection is logged with its reason |
| b Auto-frozen prereg | `brain.py` `freeze()` | renders the family's frozen TEMPLATE (research/autopilot/templates/<family>.md, human-written once) with the idea's parameters, the standing rules (F0x control, stressed lb95, >= 3 seeds x 8 windows, criterion 8, 13.0a, Holm across the month) and its sha256; writes research/autopilot/YYYY-MM/<idea>.md + a ledger row (existing columns; the sha256 goes in `note`); the runner refuses an idea whose prereg hash is not in the ledger or whose file changed |
| c Monthly runner | `MONTHLY_BRAIN=true` (default off) in monthly_job | runs the month's frozen ideas one after the other on the SAME walk-forward (built once), each under its time guard, then Holm over all ideas' primary tests (base and stress separately); prints one block per idea + `BRAIN VERDICTS` |
| d Output | `brain.py` `report()` | the research Telegram message (summary + one line per idea), `summary.json` (section 8 format) and the rows for research/lab/studies.csv and brain_queue.csv (written to the job's out dir and uploaded automatically to research/brain/<month>/ + latest.json + index.json; Lane A's status export reads them; nobody commits by hand; the trainer never pushes to git) |
v1 families with a runner: **F-SIZE** (RM1 components via s1rm1_research.fit_and_size, the I-001 machinery) and **F-FILTER** (one F0x signal filter on a market-level column at a train-fixed quantile). F-MKT (R-model v3) needs the archive downloader (PREREG_DRAFT_R_MODEL_V3) and is human-preregistered as the first item; F-FEAT, F-HOR, F-MR, F-EVENT need their family code and template first (one reviewed branch each). F-EXIT is PAUSED. The LLM reader is not built.
Not in v1: the holdout guard (no holdout exists before ~2027-04), the loss autopsy and mining scans (proposer v2).

## Ahmed's answers 2026-12-08 (section 11)
1. Budget: 8 h / month, 90 min / idea, 4-8 ideas a month - OK.
2. Holdout: forward from the autopilot freeze, first look ~2027-04 - OK.
3. Holm per month. Every winner must ALSO pass the forward holdout AND shadow before it reaches Ahmed (no month-Holm pass goes to Ahmed directly).
4. LLM reader: OFF at the start.
5. A one-time freeze per family template is the only manual prereg work: Claude reviews the template, then Ahmed says OK and marks it frozen.
6. F-SIZE and F-FILTER are the first runnable families - OK.
7. Output is automatic: the trainer uploads summary.json and the dashboard rows to the bucket (proposed keys `research/brain/<YYYY-MM>/{summary.json, studies_rows.csv, brain_queue_rows.csv, RESULTS.txt}`, then `research/brain/latest.json` last as the commit point); Lane A's status export reads them; nobody commits by hand. The key layout is agreed with Lane A before the first brain run.

## Schedule and push rule (as built, brain v1.1; Ahmed 2026-12-08)
* Trainer cron `20 3 2,3,4,5 * *` (Ahmed sets it, with MONTHLY_BRAIN_AUTO=true, after train 20261208c is on master):
  day 2 = the normal monthly retrain, day 3 = its dead-man, day 4 = the brain month (autopsy -> propose -> freeze to the bucket -> run -> report), day 5 = the brain dead-man.
* Push rule: never push master on days 2-5 between 03:00 and 06:00 UTC (a push redeploys the trainer and would restart a running month). Lane A updates CLAUDE.md with the same rule.
* Memory: the trainer container limit is 7629 MB (the job's own G5 line); MONTHLY_BRAIN_MAX_RSS_MB defaults to 5300, so no extra variable is needed.
* By hand: MONTHLY_BRAIN_AUTO_NOW=true runs the month at once (remove it afterwards; a completed month never reruns, a retry reuses the frozen month).
* Templates frozen 2026-12-08 (Claude review, Ahmed OK): F-SIZE (with the live-use limits) and F-FILTER.

