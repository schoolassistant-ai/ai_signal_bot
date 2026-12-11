# Seed committee and held-out threshold: PRE-REGISTRATION (FROZEN 2026-12-11)

Written and frozen 2026-12-11 before any number of these arms exists on this data (Ahmed approved the draft with one change: only C1 is in the verdicts; C2 and T are
report-only in the same job). Any change from here is a new version. (The file name keeps "DRAFT".) Report only; nothing here can reach the bot. One job, one shared control.

## Question
Is S0 better if it enters only when three refits of itself agree, or if its entry threshold is set on data the model did not train on?

## Control
F0x as in S0FEAT / the selection study: PIT universe + exclusion, S0 walk-forward (quarterly folds, 365 d minimum train, purge >= 48 h, thr = q95 of the model's TRAIN
predictions), futures contract required, signal margin p - thr as the ranking score, one position per coin, cap 5, plan CURRENT, label cost 0.0008, stress 0.03 R.
Pinned: MONTHLY_END_MS=1796169600000, 8 refit windows (3-day steps). Window 0 / seed 7 is primary.

## Arms (fixed, no tuning): C1 is the ONE arm with verdicts; C2 and T are REPORT-ONLY (printed, never part of a verdict)
Each model i has its own prediction p_i and its own threshold thr_i (q95 of its TRAIN predictions); e_i = p_i - thr_i.
- **C1 committee, all agree:** a coin and side is a signal only when p_i >= thr_i for all 3 models (seeds 7, 11, 13). Ranking score = mean of e_i.
- **C2 committee, mean** (report only; close to P7): signal when mean(p_i) >= mean(thr_i). Ranking score = mean(p_i) - mean(thr_i).
- Both sides of one coin qualifying in the same hour: resolved as the control does (the larger score wins, long on a tie).
- **T held-out threshold** (report only; repeats calib30 of 2026-11-15): per fold, one model trains on rows whose 48 h label window ends before a calibration slice (the 30 days before the test fold), and
  thr = q95 of its predictions on that slice (no labels of the slice are used). This is the existing `calib30` policy, unchanged.

## Seed replicates
- C1 (the seed check of its verdicts) and C2 (printed): two more committees, seeds (17, 19, 23) and (29, 31, 37), each paired with the single-seed control of its first seed (17, 29).
- T (printed only): seeds 11 and 13, each paired with the control of the same seed.

## Gate 1: IMPROVEMENT (S0FEAT's), C1 only
Paired 7-day-block bootstrap (2000 draws, seed 20261205) of the mean-R difference C1 - control on window 0 / seed 7. One test, so no Holm: p = the share of the resampled
differences <= 0 (the larger of base and stress) must be < 0.025.
IMPROVEMENT needs, in BOTH base and stress: (i) diff >= +0.02 R; (ii) lb95 > 0 and p < 0.025; (iii) MTM maxDD at 0.35 % not worse by more than 1 point;
(iv) diff > 0 in >= 4 of 5 half-years; (v) not negative on long and on short; (vii) trades/month not reduced by more than 30 %; (viii) beats the control in >= 6 of 8 windows
(seed 7); both seed replicates: the 8-window mean difference has seed 7's sign.
If C1 changes fewer than 40 of the control's trades (window 0 / seed 7): "underpowered, no verdict".

## Gate 2: RISK REDUCTION (a separate verdict), C1 only
As in the selection study. In BOTH base and stress: MTM maxDD at 0.35 % better by >= 2 points; paired mean-R difference >= -0.01 R with lb95 > -0.03 R; return / maxDD better;
trades/month not reduced by more than 30 %; maxDD better in >= 6 of 8 windows; both seed replicates keep the sign of the maxDD change; p < 0.025, where p = share of 2000
paired 7-day-block resamples (window 0 / seed 7, closed-trade equity) in which C1's drawdown is NOT smaller than the control's (the larger of base and stress). No Holm.
Verdicts: PASS, FRAGILE (base only), NO EVIDENCE, underpowered; WORSE when diff <= -0.02 R with t <= -2 (base).

## Checks before any number is read
- Identity: a committee made of the same seed three times takes exactly the control's trades (else STOP).
- T purge: every training label window ends before the calibration slice, the slice ends before the test fold (checked per fold, else STOP).
- Truncation tests: a fold's thresholds do not change when its test rows and all later rows are removed.

## Reported, never part of a verdict
- For C2 and T: the same differences, half-years, long / short, trades/month, MTM maxDD and return / maxDD as for C1, with no verdict word.
- **Signal rate per month** (signals / eligible test rows), long and short, control and each arm, through Nov 2026 and the December days inside the pinned window (END_MS is
  2026-12-02 00:00 UTC, so December is one day); thr per fold.
- Trades/month; long / short; half-years; share of control signals kept by C1 and C2; MTM maxDD, return, return / maxDD at 0.35 %; C1 against the mean of the three
  single-seed controls.

## What was already looked at (earlier trials)
- **calib30 (T1.2, 2026-11-15, the same rule as T, older universe): DO NOT ADOPT.** Signal rate 10.7 to 17.5 % per fold (0 of 8 folds inside 2.5-10 %), mean R +0.117 against
  +0.137, MTM maxDD -15.4 % against -8.8 %. That prereg said no other slice length would be tried; T keeps 30 days. New here: the PIT universe and this gate.
- **P7 seed-bagging (P-series, 2026-12-05): NO EVIDENCE.** Mean of 5 models, one q95 of the averaged predictions: diff -0.0005 R, maxDD 5 points worse. C2 is its near relative.
  The same run showed the seed alone swings mean R by 0.036 and the two seeds' taken trades overlap little (Jaccard 0.19).
- S0FEAT (funding, ablation), the factor-aware selection study and the coin-selection study: no pass; same walk-forward period.
- A pass is only a SCREEN: forward confirmation before any change of the bot.

## Cost
About 96 walk-forwards (S0FEAT had about 75): 9 single-seed refits x 8 windows, plus 24 for T.
