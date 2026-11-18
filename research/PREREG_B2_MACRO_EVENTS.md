# B2 - E2 macro events (FOMC / CPI / NFP): PRE-REGISTRATION

Written 2026-11-18 BEFORE any code or number. Branch rm/B-prereg-b2. Lane B: research only (new module + stage + tests + research/ files). Nothing here can reach the bot.
STATUS: **FROZEN 2026-11-18** (Ahmed approved the CSV check output and the three open items the same day). Event file: `research/data/macro_events.csv`, sha256 `3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b` (line endings normalised to LF before hashing). **Any later change to the CSV or to this document = a NEW VERSION (new file name, new sha256, reported as a new experiment), never an edit.** Implementation: macro_research.py, train_futures.py stage I / JOB_MODE=macro, tests/test_macro_research.py.

## Hypothesis (one sentence)
Entering new trades, holding open trades, or sizing trades normally around scheduled US macro releases (FOMC decision, CPI, NFP) is worse than avoiding or reducing exposure there, measured on the same T1.1d signal set under the CURRENT and TP1 plans.

## Events (a committed static file, no network in the study)
`research/data/macro_events.csv`, columns `date,time_utc,type,source_url,note,study`; built by `research/data/build_macro_events.py` (the dates in the script were read from the public pages on 2026-11-18; the script is the provenance, the study never runs it). One row per ACTUAL release (never the original schedule), UTC with the daylight-saving shift applied (CPI/NFP 08:30 US Eastern = 12:30 UTC in summer / 13:30 UTC in winter; FOMC statement 14:00 Eastern = 18:00 / 19:00 UTC). One source URL per row. `study` = 1 for rows the study uses, 0 for rows kept for the record but excluded.
- FOMC: rate decisions, decision day = last meeting day (federalreserve.gov FOMC calendar; each row's URL is the statement press release, whose header states the release time: all 31 decision pages say "2:00 p.m. EDT" (23) / "EST" (8), matching the 18:00 / 19:00 UTC rows). One unscheduled item exists on the calendar: **2025-08-22, a notation vote on the "Statement on Longer-Run Goals and Monetary Policy Strategy" (10:00 a.m. EDT = 14:00 UTC)**. It is NOT a rate decision; it is in the file flagged and `study=0` (excluded). Say if you want it in.
- CPI and NFP: BLS release pages (cpi / empsit news-release archive; the archive file name carries the actual release date; times are 8:30 a.m. ET on every page checked). The autumn-2025 lapse in appropriations (bls.gov/bls/2025-lapse-revised-release-dates.htm): Sep-2025 CPI released 2025-10-24 (delayed), **Oct-2025 CPI never published (no row)**, Nov-2025 CPI released 2025-12-18 (was 12-10); Sep-2025 NFP released 2025-11-20 (was 10-03), **Oct-2025 NFP never published (no row)**, Nov-2025 NFP released 2025-12-16 (was 12-05). Dec-2025 releases kept their dates (2026-01-13 CPI, 2026-01-09 NFP). Each delayed row's `note` says so.
- Span of the file: 2023-02-01 .. 2026-11-10 (the last event in the past on the day of writing); the Jan-2023 CPI/NFP releases (2023-01-06 / 2023-01-12) are NOT in the file (the BLS pages list reference months from Jan-2023). The first test fold starts in 2024-07, so the history needed by e2 (6 prior events of the same type) exists for every type well before the first signal; the study reads only events inside the build's data span and refuses a CSV whose sha256 differs from the one recorded in this file at freeze. Future scheduled releases (CPI 2026-12-10, NFP 2026-12-04, FOMC 2026-12-09) are not in the file.
- Contents (122 rows, 121 with study=1): 2023 FOMC 8, NFP 11, CPI 11; 2024 FOMC 8, NFP 12, CPI 12; 2025 FOMC 8 (+1 study=0), NFP 11, CPI 11; 2026 FOMC 7, NFP 11, CPI 11. Current sha256 `3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b` (to be re-recorded at freeze if the file changes).
- Verification done: all 31 FOMC decision pages fetched (release time text matches the UTC times); 7 BLS archive pages opened and matched on date, 8:30 a.m. ET and reference month (Sep-2026 CPI, May-2026 NFP, Oct-2023 CPI, May-2024 NFP, Jan-2026 NFP, Nov-2025 CPI with the lapse note, Sep-2025 NFP with the delay note); the other BLS rows rely on the archive file names listed on the BLS index pages (bls.gov blocks scripted downloads, 403, so they could not be machine-checked); all rows fall on weekdays and there are no duplicates (asserted in the build script).

## Baselines and data (same as T2.1 / B1)
CURRENT (0.5 at 2R + 0.5 at 3R) and TP1 (all at 1R), SL = 1R = 2 ATR14, 48 h time exit, label cost 0.0008 in every R. T1.1d walk-forward UNCHANGED (train_q95, 365 d min train, quarterly folds, purge >= 48 h), tier vol24 >= 10M$, portfolio cap 5 / one position per coin / risk 0.25 % compounding, expected 237 495 signals, 2081 taken (CURRENT) / 3316 (TP1). New job mode JOB_MODE=macro (stage I, trainer only, one-way like exits/slmgmt), no model predictions needed.

## Time conventions (fixed)
Signal read at the close of bar i; entry = open of bar i+1 = entry time t_e. Event time T from the CSV (study=1 rows only). Windows are on t_e and T in UTC; bars are hourly, an event inside a bar belongs to that bar (the CPI/NFP bar starts at floor(T), the FOMC bar starts at T).

## Rules (4, fixed, no tuning; each tested SEPARATELY vs BOTH baselines)
- **e1a  narrow entry blackout:** a signal whose entry time t_e lies in [T - 2 h, T + 3 h] of any event is NOT opened. (Pre-release thin liquidity, the release bar and two bars of digestion.)
- **e1b  wide entry blackout:** t_e in [T - 12 h, T + 3 h]. (Do not carry fresh risk into a release; nested with e1a so the pair separates "the release bar itself" from "the carry into it".)
- **e2  flatten qualifying trades before the release:** for each coin and each event TYPE, rho(coin, type, T) = median over that coin's previous events OF THE SAME TYPE (strictly before the decision time) of (high - low of the event bar) / (2 x ATR14 at the bar before it), i.e. the typical event-bar range in units of 1R. **Minimum 6 prior events of that type; with fewer the rule is not applied to that trade and the trade is counted as "no history" (reported).** A trade that is OPEN at T with rho >= 1.0 (a typical event bar by itself spans a full SL distance; fixed, not tuned) is closed at the OPEN of the event bar (decision at the close of the previous bar, market exit, one extra taker side 0.0004 as the T2.1 rule exits). Entries inside [T - 2 h, T + 3 h] of a qualifying coin and type are skipped as in e1a.
- **e3  half size around releases (exposure rule, like c2):** a trade whose entry lies in [T - 12 h, T + 3 h] is opened at HALF size (half risk). Reduces risk only; mean R per trade is unchanged by construction.
Not tested: a wider SL with smaller size (changes the label; outside the <= 4 rules budget), post-event drift trading (descriptive only). Total: 4 rules x 2 baselines = 8 comparisons.

## Two views of every rule
(A) AFFECTED TRADES (the test): the baseline-taken trades the rule changes (e1a/e1b: t_e in the window; e2: flattened trades; e3: half-sized trades).
(B) WHOLE PORTFOLIO (the gate): the rule applied to EVERY signal and the portfolio re-run (cap 5, one position per coin, same priority): e1 skips FREE their slots for later signals, e2's earlier exit frees the slot earlier, e3 keeps the set and changes weights. Compared with the baseline's own portfolio, full period.

## Power (stated before the run)
~121 events x average open positions (~2.4) ~ 290 trades open at an event; entries inside the e1a window ~ 45-70, inside e1b ~ 140-200 (CURRENT, from 87 trades/month; the real counts replace these in the report). A rule that touches 2-10 % of trades cannot move the mean over ALL trades by +0.02 R unless the affected trades average about -1 R, so T2.1's "+0.02 over all trades" is NOT used. A rule with fewer than 40 affected baseline-taken trades (per baseline) gets "underpowered: no verdict" (reported; not a failure, not a pass).

## Metrics (per rule and baseline)
trades (all / affected / no history), mean R with SE (all, affected, unaffected), win %, PF, compounded return, realised + MTM maxDD (real bar-close paths, 0.25 % risk), Calmar, trades/month, by half-year and long/short, affected counts by event type and half-year, the own-portfolio re-run, bootstrap of the maxDD difference (7-day blocks, 2000 resamples, seed 20261117).

## Criteria (Holm family: the 4 rules per baseline on test (a), alpha 0.05)
A verdict of IMPROVEMENT or RISK REDUCTION needs BOTH of:
 **(a) the affected-trade test passes** (and >= 40 affected trades, else "underpowered: no verdict"). Paired difference d per affected trade, in R at full-risk units: e1a/e1b d = 0 - R_baseline (the trade's R vs 0 = not trading); e2 d = R_rule - R_baseline; e3 d = (w - 1) x R_baseline = -0.5 R_baseline. Pass: mean d >= +0.10 R (e3: >= +0.05 R, the same scaled to half the weight), t >= 2, Holm p < 0.05 over the 4 rules of that baseline.
 **(b) the whole portfolio is not worse** (own-portfolio re-run, view B): full-period mean R per trade diff >= -0.005 AND MTM maxDD not worse than the baseline's by more than 1 percentage point.
Then:
 IMPROVEMENT = (a) and (b) and Calmar (return / |MTM maxDD|) better than the baseline's and the d of (a) has the favourable sign in >= 4 of 5 half-years (half-years with < 5 affected trades are neutral and listed) and on both long and short.
 RISK REDUCTION (the c1/c2 logic; only if not an IMPROVEMENT) = (a) and (b) and MTM maxDD better by >= 2 points AND the 7-day block bootstrap median of the maxDD difference also >= 2 points, Calmar better, compounded return positive in >= 4 of 5 half-years.
Anything else = "no evidence". A difference below 2 SE is stated as "no evidence". A pass against one baseline only is reported against that baseline only.

## Descriptive only (NO verdict, no test family)
 D1. Mean R (with SE and Welch t) of baseline-taken trades ENTERED inside [T-2h,T+3h] / [T-12h,T+3h] vs outside; trades OPEN at an event vs not; by event type and plan.
 D2. BTC 1H move size around events: per type and relative bar -2..+4, mean and median |close-open|/open and range/ATR14(BTC), next to the same UTC hour on non-event days (control). Drift/reversal: sign and size of bars +1..+3 relative to the release bar's move (share continuing vs reversing, mean signed continuation in ATR units), with counts and SE. Reported, no decision rule.

## Integrity checks (all must pass first, else STOP)
1. Label plan reproduces the shard labels (>= 99.5 % identical, rest within 0.02 R); 2./2b. the T1.1d control (n 2320, +0.137, maxDD -9.3 %) and the portfolio-code equality - as T2.1/B1.
3. Regression: the baselines reproduce RESULTS_T2_1 (CURRENT n 2081, +0.118, MTM -14.2 %; TP1 n 3316, +0.053, MTM -11.6 %); a rule with an EMPTY event list is bit-identical to its baseline (R, hold, path, taken set, own-portfolio).
4. Event file: sha256 equals the recorded value; strictly increasing UTC times among study=1 rows; per-type per-year counts equal the recorded counts above; every row has a source URL; time check (CPI/NFP at 12:30 or 13:30, FOMC at 18:00 or 19:00 UTC; the only other time allowed is the flagged study=0 row); only study=1 rows are read.
5. Window arithmetic unit tests on synthetic events incl. both sides of a DST change and an event on the first/last hour of the data.
6. Causality tests: rho uses only events strictly before the decision time and bars up to the decision (garbage after it changes nothing); e2 exits at the open of the event bar decided on the close of the previous one; e1/e3 use only t_e and T (a pre-published calendar).
7. No-lookahead reviewer on the new module before the first full run.

## Caveats (stated up front)
Small event sample (~120), few affected trades per half-year: wide intervals, a half-year pattern is weak evidence; events are not independent of each other or of regime (FOMC and CPI clusters); the CSV is a calendar, surprises (actual vs consensus) are NOT used; scheduled releases only (plus the flagged excluded item), unscheduled shocks are out of scope; early exits pay the extra 0.0004 taker side, plan legs no maker rebate; slippage at the release open is NOT modelled (e2's fill at an event-bar open can be worse than modelled); BLS rows not machine-verified (see above); a backtest.

## Run and review
Ahmed starts JOB_MODE=macro on the futures-trainer after the push (one run = the whole grid), output macro_report.txt / macro_results.json -> research/RESULTS_B2.md verbatim. Cheap CI, no safety-reviewer (research files only); no-lookahead-reviewer yes.

## Decisions (Ahmed, 2026-11-18): 1 windows e1a -2h/+3h, e1b -12h/+3h APPROVED; 2 e2 threshold 1.0R, min 6 prior events of the same type, "no history" counted APPROVED; 3 e3 as 4th rule APPROVED; 4 adapted criteria APPROVED with the extra condition (a) AND (b), e1 paired comparison = trade's R vs 0 - applied above; 5 CSV with one-off network use APPROVED with the rules in the request - applied; 6 JOB_MODE=macro, trainer only APPROVED.
## Open items - ANSWERED by Ahmed 2026-11-18
 i. The 2025-08-22 notation vote stays EXCLUDED (study=0).
 ii. The January-2023 CPI/NFP rows are NOT needed; the file stays as is (starts 2023-02-01).
 iii. e3's affected-trade threshold +0.05 R is approved, and the own-portfolio gate (b) applies to ALL FOUR rules (e1a, e1b, e2, e3).

## Implementation notes (2026-11-18, inside the frozen text; flagged for the record)
 - Entry time t_e = grid0 + (hh + 1) h (the open of bar i+1, as exit_research); an event bar is floor(T) to the hour. e2 decides at the close of the bar BEFORE the event bar and exits at the event bar's OPEN; a trade is "open at the event" if it has not ended by the close of that earlier bar (m = (B - t_e)/h with 1 <= m <= hold - 1).
 - rho uses the coin's genuine (not gap-filled) bars; an event whose bar is missing/filled or has no ATR gives no ratio and does not count towards the 6 prior events. "no history" = a baseline-taken trade that lives through an event (or enters an e2 window) for which the coin has fewer than 6 prior same-type ratios.
 - e1a/e1b skips and e3 weights use ALL study events (no history needed). e2's entry skips use only the events that qualify (rho >= 1.0 with history).
 - Half-year criterion: half-years with fewer than 5 affected trades are neutral (not counted); the need is the T2.1 rule (>= 4 of 5, all but one if fewer) applied to the half-years that have >= 5 affected; with none, IMPROVEMENT is not awarded.
 - The job mode is JOB_MODE=macro (trainer only); output macro_report.txt / macro_results.json in the build's workdir.
 - ADDED after the no-lookahead review (2026-11-18; no rule, threshold or criterion changed): (1) e2's affected set in view A is "baseline-taken trades the rule flattened", while view B also removes signals entered inside [T-2h, T+3h] of a qualifying event; trades flattened with < 3 h of exposure sit in both and are counted separately in the report (descriptive). (2) For e3 the mean-R half of gate (b) is 0 by construction (same set, unweighted R); only the MTM half bites. The long/short condition passes vacuously when one side has no affected trades. Rules with fewer than 40 affected trades stay in the Holm family (their p is computed as usual). (3) Extra gates: INTEGRITY 3c (a never-firing rule == baseline on every path-simulated trade) and an EVENT COVERAGE check: the stage stops if the build's BTC data reaches 2026-12-04 13:30 UTC (the first release not in the file), and prints the grid start, the data span and the event span. (4) The report adds own win %, PF, the unaffected-trade mean/SE and the affected counts by event type (of the entry-window event).
