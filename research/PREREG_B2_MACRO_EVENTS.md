# B2 - E2 macro events (FOMC / CPI / NFP): PRE-REGISTRATION

Written 2026-11-18 BEFORE any code or number. Branch rm/B-prereg-b2. Lane B: research only (new module + stage + tests + research/ files). Nothing here can reach the bot.
STATUS: **DRAFT - for Ahmed's review. NOT frozen. Nothing is implemented or run.** After approval it is FROZEN; a later change = a new experiment, reported as such.

## Hypothesis (one sentence)
Entering new trades, holding open trades, or sizing trades normally around scheduled US macro releases (FOMC decision, CPI, NFP) is worse than avoiding or reducing exposure there, measured on the same T1.1d signal set under the CURRENT and TP1 plans.

## Events (a committed static file, no network in the study)
`research/data/macro_events.csv`, columns `date,time_utc,type,source_url,note`; `type` in {FOMC, CPI, NFP}; one row per ACTUAL release (not the scheduled one if it was moved), UTC with the daylight-saving shift already applied (08:30 US Eastern = 12:30 UTC in summer / 13:30 UTC in winter; FOMC statement 14:00 Eastern = 18:00 / 19:00 UTC). Scope: FOMC rate decisions only (no minutes, no speeches, no unscheduled meetings unless a row says so in `note`); US CPI (BLS headline release); US Employment Situation (NFP). Span: from the build's first data hour (universe.json grid_start_ms) to its last; events outside it are never read. Sources: federalreserve.gov FOMC calendars and BLS release schedule / historical release pages (URL per row). Releases that were delayed or cancelled (e.g. the autumn-2025 shutdown) are listed with their real date or omitted with a `note` row; the integrity check below prints such rows.
Before freezing: I build the CSV from the public pages, commit it, and record its sha256 and per-type/per-year counts in this file. The study refuses to run if the sha256 differs. Expected size ~ 75-90 rows over the span (FOMC 8/yr, CPI 12/yr, NFP 12/yr), i.e. a SMALL sample - see Power.

## Baselines and data (same as T2.1 / B1)
CURRENT (0.5 at 2R + 0.5 at 3R) and TP1 (all at 1R), SL = 1R = 2 ATR14, 48 h time exit, label cost 0.0008 in every R. T1.1d walk-forward UNCHANGED (train_q95, 365 d min train, quarterly folds, purge >= 48 h), tier vol24 >= 10M$, portfolio cap 5 / one position per coin / risk 0.25 % compounding, expected 237 495 signals, 2081 taken (CURRENT) / 3316 (TP1). Run as a new job mode JOB_MODE=macro (stage I), no model predictions needed.

## Time conventions (fixed)
Signal read at the close of bar i; entry = open of bar i+1 = entry time t_e. Event time T from the CSV. All windows are on t_e and T in UTC hours (bars are hourly, an event inside a bar belongs to that bar; the CPI/NFP bar is the one starting at floor(T), the FOMC bar starts at T).

## Rules (4, fixed, no tuning; each tested SEPARATELY vs BOTH baselines)
- **e1a  narrow entry blackout:** a signal whose entry time t_e lies in [T - 2 h, T + 3 h] of any event is NOT opened. Why: pre-release liquidity thins and the pre-event positioning bar plus the release bar and the two following bars carry the abnormal volatility (BTC 1H range around releases, descriptive table below checks this); 2 h before = the signal bar that closes at the release hour, 3 h after = the release bar plus two bars of digestion.
- **e1b  wide entry blackout:** t_e in [T - 12 h, T + 3 h]. Why: a trade entered up to half a day before a release is still young (mostly not yet at TP1) when it hits the event; this tests "do not carry fresh risk into a release" and is nested with e1a, so the pair shows whether the effect is the release bar itself or the carry into it.
- **e2  flatten qualifying trades before the release:** the typical event-bar range of a coin is measured on its PAST events only: rho(coin, T) = median over that coin's previous events (all three types, min 6, else the rule is not applied) of (high - low of the event bar) / (2 x ATR14 at the bar before it) = the event-bar range in units of 1R. A trade that is OPEN at T with rho >= 1.0 (a typical event bar by itself spans a full SL distance) is closed at the OPEN of the event bar (decision at the close of the previous bar, market exit, one extra taker side 0.0004, as the T2.1 rule exits). Entries inside [T - 2 h, T + 3 h] of a qualifying coin are skipped as in e1a. 1.0 is the natural threshold (event bar >= 1R) and is fixed, not tuned.
- **e3  half size around releases (exposure rule, like c2):** a trade whose entry lies in [T - 12 h, T + 3 h] is opened at HALF size (half risk). Reduces risk only. Mean R per trade is unchanged by construction; judged on the risk-reduction criteria.
Not tested: a wider SL with smaller size (changes the label; out of the <= 4 rules budget; a possible later study), post-event drift trading (descriptive only below).
Total: 4 rules x 2 baselines = 8 paired/unpaired comparisons.

## Same-entries logic
e2 and e3 keep the baseline's taken set (e2 closes earlier but frees no slot for another signal; e3 only changes weights), exactly as T2.1. e1a/e1b REMOVE signals, so they change who is taken: the portfolio is re-run on the filtered signal set (same priority and rules), compared with the baseline UNPAIRED (Welch, as c1); the R of the removed baseline-taken trades is reported separately.

## Power (stated before the run)
~80 events x average open positions (~2.4) ~ 190 trades are open at an event; entries inside the e1a window ~ 45, inside e1b ~ 140 (CURRENT, from 87 trades/month; to be replaced by the real counts in the report). A rule that touches ~2-7 % of trades cannot move the mean over ALL trades by +0.02 R unless the affected trades average about -1 R. T2.1's "mean diff >= +0.02 over all trades" is therefore unreachable here and is NOT used. If a rule affects fewer than 40 baseline-taken trades (per baseline), its verdict is "underpowered: no verdict" (reported, not a failure, not a pass).

## Metrics (per rule and baseline)
trades (all / affected), mean R with SE (all trades; affected trades; unaffected trades), win %, PF, compounded return, realised + MTM maxDD (real bar-close paths, 0.25 % risk), Calmar, trades/month, by half-year and long/short, affected counts by event type and half-year, bootstrap of the maxDD difference (7-day blocks, 2000 resamples, seed 20261117).

## Criteria (Holm family: the 4 rules per baseline, alpha 0.05)
IMPROVEMENT needs ALL of:
 (i) mean R over all trades not worse than the baseline's by more than 0.005 R AND total compounded return not lower;
 (ii) the affected trades are measurably worse than the unaffected ones: for e1a/e1b/e3 Welch t (affected vs unaffected baseline-taken trades) <= -2 with Holm p < 0.05; for e2 the paired mean difference (rule - baseline) on the affected trades >= +0.10 R with t >= 2 and Holm p < 0.05;
 (iii) MTM maxDD not worse than the baseline's by more than 1 point; (iv) Calmar better than the baseline's;
 (v) the effect on the affected trades has the favourable sign in at least 4 of 5 half-years (half-years with fewer than 5 affected trades count as neutral and are listed); (vi) favourable (not unfavourable) on both long and short.
RISK REDUCTION (rules that do not improve return, c1/c2 logic): (r-i) mean R over all trades not worse by more than 0.01 R; (r-ii) MTM maxDD better by >= 2 points AND the bootstrap median agrees (also >= 2 points); (r-iii) Calmar better; (r-iv) compounded return positive in >= 4 of 5 half-years; (r-v) no trade-count limit.
Anything else = "no evidence". A difference below 2 SE is stated as "no evidence". A rule is awarded RISK REDUCTION only if it is not an IMPROVEMENT.

## Descriptive only (NO verdict, no test family)
 D1. Mean R (with SE and Welch t) of baseline-taken trades ENTERED inside [T-2h,T+3h] / [T-12h,T+3h] vs outside; trades OPEN at an event vs not; by event type (FOMC / CPI / NFP), by plan.
 D2. BTC 1H move size around events: for each type and relative bar -2..+4, mean and median |close-open|/open and range/ATR14(BTC), next to the same UTC hour on non-event days (control). Plus drift/reversal: the sign and size of bars +1..+3 relative to the release bar's move (share continuing vs reversing, mean signed continuation in ATR units), with a plain count and SE. Reported, no decision rule.

## Integrity checks (all must pass first, else STOP)
1. Label plan reproduces the shard labels (>= 99.5 % identical, rest within 0.02 R) and 2./2b. the T1.1d control (n 2320, +0.137, maxDD -9.3 %) and the portfolio-code equality - as T2.1/B1.
3. Regression: the baselines reproduce RESULTS_T2_1 (CURRENT n 2081, +0.118, MTM -14.2 %; TP1 n 3316, +0.053, MTM -11.6 %) and a rule with an EMPTY event list is bit-identical to its baseline (R, hold, path, taken set).
4. Event file: sha256 equals the recorded value; strictly increasing UTC times; per-type per-year counts equal the recorded counts; every row has a source URL; DST check (CPI/NFP at 12:30 or 13:30, FOMC at 18:00 or 19:00 UTC, nothing else unless `note` explains it); no event after the last data hour used.
5. Window arithmetic unit tests on synthetic events including both sides of a DST change and an event on the first/last hour of the data.
6. Causality tests: rho uses only events strictly before the decision time and bars up to the decision (garbage after it changes nothing); e2's exit is at the open of the event bar, decided on the close of the previous one; e1 uses only t_e and T (known when the signal is formed - the CSV is a pre-published calendar).
7. No-lookahead reviewer on the new module before the first full run.

## Caveats (stated up front)
Small event sample (~80), few affected trades per half-year: wide intervals, a half-year pattern is weak evidence; events are not independent of each other or of regime (FOMC and CPI clusters); the CSV is a calendar, surprises (actual vs consensus) are NOT used; scheduled-release dates only, so unscheduled shocks are out of scope; early exits pay the extra 0.0004 taker side, plan legs no maker rebate, a moved or flattened position's slippage at the release open is NOT modelled (e2's fill at an event-bar open can be worse than modelled); a backtest.

## Run and review
Ahmed starts JOB_MODE=macro on the futures-trainer after the push (one run = the whole grid), output macro_report.txt / macro_results.json -> research/RESULTS_B2.md verbatim. Cheap CI, no safety-reviewer (research files only); no-lookahead-reviewer yes.

## Decisions for Ahmed (defaults if you just say "approved")
1. Windows: e1a [-2 h, +3 h], e1b [-12 h, +3 h] (reasons above). Say if you prefer other numbers; they must be fixed before the run.
2. e2's threshold rho >= 1.0 and the 6-event minimum history.
3. e3 (half size) as the 4th rule instead of a wider-SL variant.
4. The adapted criteria (no "+0.02 over all trades"; affected-vs-unaffected test; the 40-trade underpowered floor) because of the power problem above.
5. CSV: I build it from the public BLS / Federal Reserve pages (network used ONCE, by me, to write the file; the study itself has none), you review the file and its sha256 before freezing.
6. New job mode JOB_MODE=macro (stage I).
