# PREREG - Gate 0: the point-in-time (PIT) universe re-print of the current recipe

**STATUS: DRAFT v1 (2026-12-02, Lane B). The Gate-0 cut-offs in section 5 are APPROVED by Ahmed (2026-12-01, "freeze them in the Gate-0 prereg"); the rest is for Ahmed's review. NOT FROZEN until Ahmed says so (a dated commit; changes after that are labelled wording clean-ups). Nothing here has been run on the trainer.**
Frame: DESIGN_STRATEGY_LAB sections 11 and 13.1 (Ahmed's review finding 11). Report-only, LOW tier, trainer / research only; the published champion, the bot and the marker are untouched (a report-only run writes no marker and no state).

## 1. Question
How much of the current recipe's walk-forward edge (xs1-ref, CURRENT plan, cap 5, one position per coin, c2 off, risk 0.25 / 0.35 / 0.5 %, label cost 0.0008, train_q95, purge >= 48 h, quarterly folds, 365 d minimum train) comes from using today's 64 surviving, still-liquid coins (`coin_list` = TRAIN_SYMBOLS) instead of the coins that were tradable at each date, including the ones that later died?

## 2. Arms (one run, same pinned window)
 * **SV (survivor-only, control):** the existing recipe on today's 64-coin list. Must reproduce the 12-02 published run's cells (n 2610, mean R +0.141, SE 0.027, by half, long/short) to the printed digits: the baseline check of 0.2 in the P-series. If it does not, STOP and report why before anything else.
 * **PIT:** the same recipe, signals and costs, with the universe of section 3 and the cross-sectional (`xs_*`) features computed on the PIT reference population of each fold.
Everything else (features, model params, seed 7, thresholds from TRAIN predictions only, tier vol24 >= 5M$ on closed bars, cap, plan, costs) identical.

## 3. The PIT universe rule (fixed here, not tuned)
Candidate set: every spot USDT pair with a 1 h kline archive file in the window (from L0: 677 pairs alive after 2023-09, including the dead ones), minus stablecoins, fiat / wrapped pegs and leveraged tokens (UP / DOWN / BULL / BEAR) by a fixed name list written into the frozen file.
At each fold start (and at the first fold's TRAIN start) the PIT reference population = the top N = 64 candidates by the trailing-90-day MEDIAN daily quote volume of CLOSED bars known at that date, listed at least L = 90 days earlier, with at most 5 % missing hours over those 90 days. The population is held fixed for the fold's test block (as the live list is fixed between refits); a coin that dies inside the block stays in until its last bar and is not replaced mid-block. Tier at signal time stays vol24 >= 5M$ on closed bars (T1.1b rule).
*Why 64 and rank by trailing volume:* the live list is 64 coins; how TRAIN_SYMBOLS was originally chosen is NOT documented in the repo (open item 1). Volume rank is the rule that needs only information known at the date. N = 128 is REPORT-ONLY (a wider population), not a verdict arm.
**Dead-coin handling (fixed in advance):** a position open when the pair's last bar arrives is closed at that bar's close (reported with the count and share of such trades, their R, and the share of all losses); a signal needs the full 48 h of forward bars to exist, otherwise it is dropped and counted (not hidden). A report-only sensitivity charges the forced close an extra 5 % adverse move (delisting prices are not exitable at the last close); it is never part of the verdict.

## 4. Pinned inputs and reproducibility
`MONTHLY_END_MS=1796169600000` (2026-12-02 00:00 UTC, the published run's window), code commit, input hash (per-coin bar counts and close sums) and the PIT population list per fold are printed. Archive files only (checksummed); no REST. Spot bars for the dead pairs come from the spot monthly archive (verified by L0: the files exist). Memory: the population grows from 64 to roughly 100-150 distinct pairs over the window; the run is report-only on the trainer (container 7.6 GB; the 12-02 run peaked at 2.2 GB for 64 coins); the [G5] RSS line decides whether a 2-stage load is needed, and if it would exceed 70 % of the container the run is split by half-year instead of risking an OOM.
Run configuration (ONE run, per Ahmed 2026-12-02): `MONTHLY_REPORT_ONLY=true`, `MONTHLY_FORCE_RUN=true`, the pinned end date, `MONTHLY_STABILITY_WINDOWS=8` (refit spread next to every SE), the P2 attribute dump (`MONTHLY_ATTR_DUMP=true`) and the STRESS term (`MONTHLY_STOP_SLIP_R=0.03`) in the same run; all one-off variables removed afterwards.
This needs a trainer code change (a PIT universe option behind an env flag that defaults off; `coin_list` unchanged by default) - a separate branch, G1 + the existing monthly tests, sent to Ahmed as a diff BEFORE anything runs. No-lookahead review (agent `no-lookahead-reviewer`) on the universe code is required first: the trailing-volume rank must use only bars closed before the fold start.

## 5. Decision rule (APPROVED cut-offs, frozen here)
Computed on the PORTFOLIO line of the CURRENT-plan cell at 0.35 % risk, c2 off (the live setup), PIT vs SV, same pinned window:
 * **EDGE HOLDS:** PIT mean R >= SV mean R - 0.03 R AND the PIT day-block 95 % lower bound > 0 AND >= 4 of 5 half-years positive -> continue down the roster (Steps 1-4).
 * **EDGE SHRINKS A LOT:** PIT mean R < SV mean R - 0.05 R, OR the PIT lower bound <= 0, OR < 3 of 5 half-years positive -> STOP stacking new models; the next work is the selection model; every other step waits.
 * **Between the two** (anything else): reported as "partly survivorship"; Step 1 (S0L label) first, the rest waits for its result.
The report states the result plainly in the first line, with the numbers, either way. Whether a difference exceeds the refit noise is judged against the 8-window spread printed next to the SE: if |PIT - SV| is smaller than that spread the report says "not distinguishable from refit noise" in addition to the cut-off outcome (this never changes which cut-off row applies; it is information for Ahmed).

## 6. Always printed (descriptive)
n, trades/month, mean R (day-block SE and the stability spread), win %, PF, return and MTM maxDD at 0.25 / 0.35 / 0.5 %, by half-year and long/short, signal rate by fold, the share of tier-eligible coin-hours and of trades from coins NOT in today's 64 list (dead and alive-but-outside), the dead-coin forced-close trades (count, mean R, share of losses), the PIT population per fold (size, turnover versus the previous fold), the STRESS column, the P2 attribute dump for both arms. Replication (report-only): the same on the futures line (fut1) with its own PIT rule from the 918-perp listing (31 delisted).

## 7. Open items before freezing (need Ahmed or Lane A)
1. How the 64-coin TRAIN_SYMBOLS list was chosen (date, rule): if there is a documented rule, PIT uses it instead of the trailing-volume rank.
2. N (64), L (90 d), the 5 % missing-hours cap and the name filter list.
3. Confirm the forced-close rule and the +5 % sensitivity.
4. The L0 part-two tier numbers (eligible coin-hours of dead / outside-list pairs) - the scan is re-running; they go into section 6's expectations, not into any criterion.
5. The futures `metrics` name mapping for the S7 study (1000PEPE / 1000SHIB / 1000BONK confirmed: files exist from 2023-05 / 2021-12 / 2023-11).
