# PREREG: forward confirmation of the seed committee (C1, C2) on shadow trades

Status: FROZEN 2026-12-14 (Ahmed asked for the freeze before any forward number exists). Ledger I-019. A later change is a NEW version; nothing here may be edited after the freeze commit.
Origin: I-018 (PREREG_DRAFT_COMMITTEE_CALIB, results RESULTS_COMMITTEE_20261214.md): C1 IMPROVEMENT and RISK REDUCTION NO EVIDENCE (paired diff +0.035 R, lb95 -0.012, p 0.07); C2 (report only) +0.045 R, p 0.0095. This prereg tests the SAME two rules on data that did not exist when the models were fit.

## 1. What is tested
- **Control (K)**: the shadow runner's `champion` book = the live model `2026-10-30-xs1-ref` (seed 7; thr_L 0.17684419016979153, thr_S 0.24019796063847157), its own hypothetical trades.
- **C1 book**: enter only when ALL 3 members have p >= their own threshold on the same coin and side.
- **C2 book**: enter when mean(p) >= mean(thr) on that side.
- Members of the committee (generation 1): the live champion artefact (seed 7, files as in research/champion/xs1-ref, sha256 in CHAMPION.json), and two re-fits with `seed` 11 and 13 of the SAME recipe on the SAME fit window (trained_at 2026-10-30 17:00, 65 features, PARAMS otherwise unchanged, 150 rounds, stride 3, thr = q95 of the member's own train predictions). Each member keeps its own thresholds.
- Side rule and ranking score exactly as committee.py (the frozen I-018 code): on each side the committee margin e = mean(p - thr) and mean threshold; the larger relative margin e/|mean thr| wins, long on a tie; ranking score = mean(p - thr) on the chosen side.
- All three books run the shadow runner's rules (cap = MAX_OPEN inside the book, one position per coin, plan CURRENT, exit as live) on the same hourly frames. Cost: shadow `net_R = realized_R - cost_r` (0.0008 of price, the training label cost). Stress arm: minus a further 0.03 R per trade.

## 2. Start date and what counts
- START = the UTC hour of the first cycle in which the committee book scored with all 3 members present (written by the runner as the committee book's first_t, and the members' file sha256 recorded with it). Only trades OPENED at or after START count. START may not be chosen after looking at any shadow result.
- Paired hours: an hour counts only when all three books scored it (no gap). Trades of the control opened in an hour in which any member had a gap are dropped from the comparison.
- Only CLOSED trades count (a still-open trade is ignored for everybody the same way).
- If a member or the champion is suspended, replaced or promoted, or its files change, the period ends at that hour: the verdict uses what was collected, with the trade minima below.

## 3. Statistic
Paired difference of mean net_R per trade, arm minus control (the I-018 definition), 7-day blocks on the trade open time (block 0 starts at START), 2000 bootstrap draws, seed 20261214, one-sided p = share of draws with diff <= 0; the reported p for a look = the larger of the base and stress p. Also: realised-close maxDD of the closed trades at 0.35 % risk per trade compounding in close order (arm vs control), trades per month, mean R long and short, the three equal time thirds of the period.

## 4. Looks and verdicts (ONE evaluation per stage, no peeking)
Before a stage is evaluated the reports print only counts (closed trades per book, signal rate, gaps, days since START): no diff, no p, no mean R of any arm-vs-control difference. Reading shadow results earlier is not a verdict and may not change anything.

**Stage 1, SCREEN** (the first day on which the C1 AND the C2 book each have >= 150 closed paired-hour trades AND >= 56 days have passed since START). Verdict per arm:
- **CONSISTENT**: paired diff (base and stress) >= 0, AND realised maxDD not worse than the control's by more than 1 point, AND trades per month not down by more than 30 %, AND diff > 0 in at least 2 of the 3 time thirds.
- **INCONSISTENT**: anything else with n >= 150.
- A Stage 1 verdict is NOT a confirmation. With 150 trades the paired SE is about 0.085 R (the I-018 SE 0.0237 at about 1978 trades scaled by the square root of the trade counts), so only a difference above about +0.17 R could reach p < 0.025. Stage 1 can show that the committee is not worse in forward data; it cannot show that it is better. p and the 95 % interval are printed with that sentence.

**Stage 2, CONFIRMATION** (the first day on which the C1 AND the C2 book each have >= 1000 closed paired-hour trades, or 2027-12-31 if earlier with >= 600 each; below 600 by 2027-12-31 = UNDERPOWERED, no verdict). Holm over the two arms (family alpha 0.05, one-sided: the smaller p against 0.025, the larger against 0.05). An arm is **CONFIRMED** when ALL hold, base and stress: paired diff >= +0.02 R; p below its Holm limit; realised maxDD not worse by more than 1 point; trades per month not down by more than 30 %; diff > 0 in at least 2 of the 3 time thirds; not negative (paired diff) on the long and on the short side when the arm has >= 30 trades on that side. **WORSE** when diff <= -0.02 R with t <= -2. Otherwise **NOT CONFIRMED**.
- Power, stated before the data: at 1000 trades the paired SE is about 0.034 R, so a true +0.035 R is confirmed with about 20 % probability. CONFIRMED is only reachable if the forward effect is larger than the in-sample one. NOT CONFIRMED at Stage 2 therefore does not refute the rule; it means the evidence did not get strong enough. Whether to run Stage 2 at all is Ahmed's call after Stage 1.

## 5. After a verdict
No verdict changes live trading by itself. A CONFIRMED arm would go to Ahmed as a recommendation; a live committee entry rule is a separate HIGH-tier build behind a flag that defaults off, with its own review.

## 6. Generation 2 (the 2027-01-02 refit)
The refit's three seeds (the refit challenger, seed 7, and the two seed variants of the same fit window) form generation 2 with the refit's own seed-7 book as its control. Generation 2 is a REPLICATION with the same rules and its own START, report only; it cannot change a generation-1 verdict and is not pooled with it unless Ahmed asks for a new prereg that says how.

## 7. Earlier trials (a candidate looked at several times is not one test)
- Committee C1 / C2 in-sample: I-018 (this repository, 2026-12-14), 8 windows of the walk-forward on the PIT universe, 3 seed sets. C1 is the verdict arm there; C2 and T were report only.
- Related: P7 seed bagging (NO EVIDENCE), calib30 (DO NOT ADOPT 2026-11-15), S0FEAT, factor-aware selection I-016, coin selection I-017 (closed).
- No forward shadow number for C1 or C2 existed when this was frozen.

## 8. Not allowed after the freeze
Changing members, seeds, thresholds, the rule (side, ranking), the minima, the cost or the stress, the block length or seed, adding a third arm, choosing START, or using a different control. Any of these is a new prereg.
