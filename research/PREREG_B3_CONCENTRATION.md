# B3 - Concentration control for regime-timing models: PRE-REGISTRATION

Written 2026-11-19 BEFORE any code or number of the rules below. Drafted on rm/B-signal-dump, frozen on rm/B-conc. Lane B: research only (new module + stage + tests + research/ files). Nothing here can reach the bot.
STATUS: **FROZEN 2026-11-19** (Ahmed's decisions of 2026-11-19; the burst threshold X = 25 % was fixed from the sigdump run, which contains no outcome R, and is recorded below; the SECONDARY section was added at Ahmed's request BEFORE freezing). No further edit; a later change = a new experiment, reported as such. Implementation (JOB_MODE=conc) follows on a new branch.

## Why (what is already known, what is new)
The futures model behaves like a regime-timing model: many coins signal the same side in the same hour. T2.1 already tested rules on the number of same-direction POSITIONS that are open at once: **c1** (cap 3) FAILED (CURRENT mean R -0.026, Calmar 4.13 vs 5.78), **c2** (4th and 5th concurrent same-direction position at HALF size) PASSED against both baselines (MTM maxDD CURRENT -14.2 % -> -8.7 %, TP1 -11.6 % -> -6.9 %, bootstrap interval excludes 0, Calmar better), and T2.2 ships it behind `SAME_DIR_HALF_SIZE` (off | testnet | live | both). What is NOT known: whether controlling the concentration at the SIGNAL-HOUR level (how many same-side entries are opened in ONE hour, and what a "burst hour" is) adds anything beyond c2. The descriptive dump (d, `JOB_MODE=sigdump`, no outcomes) gives the frequencies the thresholds below are based on.

## Hypothesis (one sentence)
Limiting or halving the same-direction entries opened in one signal hour, or in a burst hour, lowers the portfolio's drawdown at no cost in mean R per trade, and does so better than c2 alone.

## Baselines and data (same as T2.1 / B1 / B2)
Plans CURRENT (0.5 at 2R + 0.5 at 3R) and TP1 (all at 1R), SL = 1R = 2 ATR14, 48 h time exit, label cost 0.0008 in every R. T1.1d walk-forward UNCHANGED (train_q95, 365 d min train, quarterly folds, purge >= 48 h), tier vol24 >= 10M$, portfolio cap 5 / one position per coin / risk 0.25 % compounding, priority = larger (pred-thr)/|thr| (ties: coin id), expected 237 495 signals, 2081 taken (CURRENT) / 3316 (TP1). New job mode JOB_MODE=conc (stage K, trainer only, one-way like the others); no model predictions are needed beyond the signals' per-hour batch (signal hour, side, score, eligible-coin count, which the walk-forward already has).

## Definitions (fixed)
- **signal hour batch**: all signals of one signal hour h (the model scores every eligible coin at the close of hour h, so the whole batch exists at that moment: the live futures frame is built once per hour).
- **eligible coins** of hour h: the rows the model scored in the walk-forward test fold with vol24 >= 10M$ (the trade tier). **same-side share** s_L(h), s_S(h) = signals of that side / eligible.
- **burst hour (side)**: an hour with s_side(h) >= X (see Decisions: X is fixed before the run; the share is computed from that hour's batch only).
- Within an hour, the portfolio processes the batch in its own order (score margin descending, coin id); "the k-th same-direction entry of the hour" = the k-th TAKEN entry of that side in that hour in that order (a signal that the cap of 5 or the one-per-coin rule already rejects does not count).

## Rules (3, fixed, no tuning; each tested SEPARATELY vs BOTH baselines)
- **h1  hourly cap 2:** at most 2 NEW same-direction entries per signal hour; the 3rd and later are skipped (not queued for a later hour).
- **h2  hourly half size beyond 2:** the 3rd and later same-direction entries of a signal hour are opened at HALF size (half risk).
- **h3  burst-hour top-1:** in a burst hour only the single best signal of the bursting side is taken; the rest of that side's batch is skipped.
- ~~h4 concurrent half size beyond 2~~ **DROPPED by Ahmed (2026-11-19):** a post-hoc variant of c2 chosen after c2's result on the same period. c2 itself stays the reference.
Not tested: anything that changes the plan, SL or signal definition; a regime/market-state filter (a different study); the live implementation (needs the hourly batch at entry time in the bot: Lane A, only after a pass).
Total: 3 rules x 2 baselines = 6 comparisons.

## Same-entries logic
h2 keeps the baseline's taken set and changes weights only (mean R per trade is size-agnostic: its (c-i) difference is 0 by construction). h1 and h3 REMOVE signals, which frees slots for later signals under the cap of 5: the portfolio is re-run on the filtered signal set (own-portfolio re-run, as c1 and B2), compared with the baseline UNPAIRED (Welch). The removed baseline-taken trades are reported separately.

## Metrics (per rule and baseline)
trades, mean R with SE, win %, PF, compounded return, realised + MTM maxDD (real bar-close paths, 0.25 % risk), Calmar, trades/month, by half-year and long/short, affected counts (hours / trades), the 7-day block bootstrap of the maxDD difference (2000 resamples, seed 20261117), and the SAME numbers for c2 (recomputed in the run) for the comparison below.

## Criteria (Holm family: the 3 rules per baseline, alpha 0.05, on the mean-R test)
RISK REDUCTION (the c1/c2 logic of T2.1, primary): (c-i) mean R per trade not worse than the baseline's by more than 0.01 R; (c-ii) MTM maxDD better by >= 2 points AND the bootstrap median of the maxDD difference also >= 2 points; (c-iii) Calmar (return / |MTM maxDD|) better; (c-iv) compounded return positive in >= 4 of 5 half-years (all but one if fewer exist); (c-v) no trade-count limit.
INCREMENTAL VALUE OVER c2 (needed to recommend a rule): the rule must pass (c-i)..(c-v) AND have an MTM maxDD at least 1 point better than c2's own (same baseline, same run) with the bootstrap median of (rule - c2) agreeing, and Calmar not lower than c2's. Otherwise the verdict is "no added value over c2: c2 stays".
IMPROVEMENT (report): the T2.1 exit-rule test (>= +0.02 R/trade, >= 2 SE, Holm p < 0.05, MTM maxDD not worse by more than 1 point, >= 4 of 5 half-years, long and short not negative, trades/month not reduced by more than 20 %).
POWER: a rule that changes fewer than 40 baseline-taken trades (or, for h3, fewer than 40 burst hours) gets "underpowered: no verdict".
Anything else = "no evidence". A pass against one baseline only is reported against that baseline only.

## Integrity checks (all must pass first, else STOP)
1. Label plan reproduces the shard labels (>= 99.5 % identical, rest within 0.02 R); T1.1d control (n 2320, +0.137, maxDD -9.3 %) and the portfolio-code equality - as T2.1/B1/B2.
2. The baselines reproduce RESULTS_T2_1 (CURRENT n 2081, +0.118, MTM -14.2 %; TP1 n 3316, +0.053, MTM -11.6 %) AND c2 reproduces its T2.1 numbers (CURRENT MTM -8.7 %, TP1 -6.9 %).
3. A rule with an empty trigger set (X = infinity, cap = 5) is bit-identical to its baseline (taken set, R, hold, weights).
4. The dump (d) portfolio and this study's baseline label-plan portfolio agree (same entries per hour), and the burst-hour count at X = 25 % reproduces the dump (9.9 % of 17472 hours, same table code).
5. Unit tests of the in-hour ordering: the k-th taken same-direction entry, ties, a signal rejected by the cap does not count, hours with both sides signalling, the first/last hour of a fold.
6. Causality: the burst share and the entry ranks use only the signal-hour batch (all computed at the same close); no outcome (R, hold) of any trade enters a rule's decision.
7. No-lookahead reviewer on the new module before the first full run.

## Caveats (stated up front)
The same period and the same baselines as T2.1 are reused, and the rules were designed after c2's result was known: the "incremental value over c2" criterion and the Holm family of 3 are the protection, but this is not independent confirmation (h4, the nearest variant of c2, was dropped for exactly this reason). Burst hours are few by definition (see the dump): h3 may be underpowered. Within-hour ordering relies on the score margin (a model output) as the portfolio does. Half-size trades change R-weighted exposure, not R per trade; the daily-loss guards in the bot sum R (T2.2 review finding). A backtest: live fills and slippage differ.

## Run and review
Ahmed starts JOB_MODE=conc on the futures-trainer after the push (one run = the whole grid); output conc_report.txt / conc_results.json -> research/RESULTS_B3.md verbatim. Cheap CI, no safety-reviewer (research files only); no-lookahead reviewer yes.

## Decisions (Ahmed, 2026-11-19)
1. **Burst threshold X:** the round share among 10 / 15 / 20 / 25 % nearest to the 99th percentile of the same-side share per hour printed by the sigdump run (descriptive, no outcome R); fixed from that dump BEFORE any outcome is seen and recorded below. h3 is DROPPED (not tuned) if the dump shows fewer than 40 burst hours at that X.
2. **N = 2** in h1 and h2: approved.
3. **h4 dropped** (post-hoc c2 variant on the same period). Family = h1, h2, h3.
4. **Incremental-value bar kept:** a rule must be at least 1 point of MTM maxDD better than c2's own (same baseline, same run), bootstrap median agreeing, Calmar not lower than c2's.
5. **New mode JOB_MODE=conc** (stage K, trainer only): approved. Implementation starts on a NEW branch after this file is frozen.

## Burst threshold, fixed from the sigdump run (2026-11-19, trainer log of `JOB_MODE=sigdump`; INTEGRITY 2 and 3 OK; no outcome R in it)
- Hours in the test folds: 17472. Same-side signal share per hour (hours with >= 10 eligible coins): p50 0.0 %, p90 24.6 %, p95 61.6 %, p99 100.0 %.
- Hours with MORE than 25 % of the eligible coins signalling the same side: 9.9 % of the hours (~1730 hours), and those hours hold **86.3 % of all signals**.
- Portfolio slots (T1.1d label plan): all 5 slots full in 6491 hours, of which 5776 in ONE direction; >= 3 positions open in 9907 hours, of which 8720 in one direction.
- **X = 25 %**: the allowed share (10 / 15 / 20 / 25 %) nearest to p99 = 100 %. Burst hours at X: 9.9 % of 17472 (~1730, >= 40), so h3 STAYS in the family.
- Consequence stated before any rule is run: because 86.3 % of the signals sit in burst hours, h3 (only the best signal of the bursting side) removes most signals and will cut the number of trades a lot; the trades/month change is reported for every rule, and no trade-count limit applies to the RISK REDUCTION criteria (c-v), as in T2.1 (c1). Burst hours are the NORM for this model, not a rare event.

## SECONDARY, report-only (added before freezing, at Ahmed's request 2026-11-19): the same rules on the LIVE SPOT setup
No verdict, not in the Holm family, not used in any criterion above. The rules h1, h2 and h3 (same definitions, X = 25 %, N = 2) are applied to the walk-forward signals of the spot xs1 recipe as the T1.5 monthly job builds them (spot 1h bars of the live 64-coin list from the data.binance.vision archives already cached on the trainer volume, the T1.5 walk-forward, tier vol24 >= 5M$ = the live spot universe filter), traded like the live bot: plan TP1 (all at 1R), cap 5, one position per coin, **c2 ON in every row** (the 4th / 5th same-direction position at half size; a trade that is half-sized by c2 AND by h2 has weight 0.5, not 0.25), label cost, limit legs without maker rebate. Rows: live setup alone (c2 on), + h1, + h2, + h3. For each row and for risk 0.25 % and 1.0 % per trade (compounding): trades, mean R, return, realised-close maxDD and MTM maxDD in EQUITY %, next to the bot's 15 % equity stop (flagged where the MTM maxDD is deeper). The burst share on the spot side is the spot signals' share of the spot eligible coins (vol24 >= 5M$, hours with >= 10 eligible). A failure of this section never stops the primary study.

