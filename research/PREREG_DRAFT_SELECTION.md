# Factor-aware selection: PRE-REGISTRATION (FROZEN 2026-12-10)

Written and frozen 2026-12-10 before any number of these arms exists (Ahmed reviewed the draft: risk-reduction verdict added, total correlation accepted). Any change from here is a
new version. Lane B: research only; nothing here can reach the bot. Report only. (The file name keeps "DRAFT".)

## Question
The five positions are often one market bet repeated. Does choosing entries differently (pacing, or avoiding coins that move with what is already open) raise mean R per trade?

## Control
F0x as in S0FEAT: PIT universe + exclusion, the S0 walk-forward, futures contract required, signal margin as the ranking score, portfolio order (signal hour ascending, score descending,
coin id), one position per coin, cap 5, plan CURRENT. No arm refits anything: each arm walks the SAME candidate signals of the control.

## Arms (3, fixed, no tuning)
- **P1 pacing 1 / 3 h:** a signal is not opened when the arm already opened 1 trade of the same side with signal hour in (h-3, h].
- **P2 pacing 2 / 6 h:** not opened when the arm already opened 2 trades of the same side with signal hour in (h-6, h].
  Rolling windows (no clock blocks). A skipped signal is dropped, not queued. The state is the arm's own opened trades. Cap 5 unchanged.
- **P3 correlation-adjusted ranking:** inside one signal hour the next trade is the candidate with the largest `score / (1 + max(0, rho))`, where rho = the mean correlation of the
  candidate's hourly returns with those of the arm's open positions of the SAME side (including the ones just opened in this hour). No same-side position: rho = 0.
  Correlation: Pearson on hourly log returns of spot closes over the 720 hours ending with the signal hour's candle; fewer than 168 shared hours: that pair is left out; no pair
  left: rho = 0 (counted and printed). It is the total correlation, so it holds both the BTC-beta part and the residual part, with no weights to choose.
  P3 only reorders; it never skips. It can matter only in hours with more candidates than free slots.

## Gate 1: IMPROVEMENT (S0FEAT's)
8 windows x seeds 7, 11, 13, stress 0.03 R; paired 7-day-block bootstrap of the mean-R difference on the full walk-forward span of window 0 / seed 7; Holm over the 3 arms, 0.025
one-sided. IMPROVEMENT needs, in BOTH base and stress: (i) diff >= +0.02 R; (ii) lb95 of the paired difference > 0 and Holm rejects; (iii) MTM maxDD at 0.35 % not worse by more
than 1 point; (iv) diff > 0 in >= 4 of 5 half-years; (v) not negative on long and on short; (vii) trades/month not reduced by more than 30 %; (viii) beats the control in >= 6 of 8
windows (seed 7); seeds 11 / 13: the 8-window mean difference has seed 7's sign.
An arm that changes fewer than 40 of the control's trades (window 0 / seed 7): "underpowered, no verdict" (it stays one of the three in Holm).

## Gate 2: RISK REDUCTION (a separate verdict; Ahmed's rule)
The same books, windows and seeds. Needs, in BOTH base and stress:
* MTM maxDD at 0.35 % better than the control's by >= 2 points;
* mean-R paired difference >= -0.01 R, with lb95 > -0.03 R;
* return / maxDD better;
* trades/month not reduced by more than 30 %;
* maxDD better in >= 6 of 8 windows (seed 7);
* seeds 11 / 13 keep seed 7's sign on the maxDD change (8-window mean);
* Holm over the 3 arms inside this verdict, 0.025 one-sided. Its p (fixed here, because the rule needs one): the share of 2000 paired 7-day-block resamples, on window 0 / seed 7,
  in which the arm's drawdown is NOT smaller than the control's (the larger of base and stress). The resample uses the equity of closed trades, not mark-to-market.
Verdicts: PASS, FRAGILE (base only), NO EVIDENCE, underpowered. The 40-changed-trades rule applies here too.

## Checks in place of S0FEAT's shuffled-target R-0 (nothing is refitted here)
- R-0a identity: with no pacing limit, and with rho = 0, the arm code takes exactly the control's trades (every window; else STOP).
- R-0b truncation: decisions up to hour H do not change when the signals and candles after H are removed (tests).

## Reported, never part of the verdict
MTM maxDD, return and return / maxDD at 0.35 %; trades/month; long / short; half-years; trades skipped (P1, P2) or swapped (P3); mean R of the control trades an arm did not take.

## What was already looked at (these count as earlier trials)
- B3 h1, at most 2 new same-direction entries per signal HOUR: NO EVIDENCE (survivor universe and PIT). P1 / P2 are the nearest relatives.
- T2.1 c1 (cap of 3 same side) failed, c2 (half size from the 4th) is in the live bot's rules. I-009 same-side limit: looked, no effect, closed.
- I-001 / RM1 correlation-based SIZING: NO EVIDENCE.
- The idea comes from the blind reviews of 2026-12-10, which read live data. The walk-forward period is the same one used by all studies above: a pass here is a SCREEN and needs a
  forward confirmation before any change of the bot.
