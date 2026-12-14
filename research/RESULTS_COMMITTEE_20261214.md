# Seed committee and held-out threshold (I-018): results of the 2026-12-14 run

Prereg PREREG_DRAFT_COMMITTEE_CALIB.md (frozen 2026-12-11, freeze commit 542a301). Trainer run on train 20261211c (master 7392344, contains the branch head dfa3478), report only, stage time 8034.6 s (about 2.2 h), peak RSS 3495 MB, no OOM kill. The identity check (a committee of the same seed 3 times equals the control) passed in every window; the T purge check passed on every fold.

## Reading
- C1 (all 3 agree; the ONLY verdict arm): **IMPROVEMENT NO EVIDENCE** and **RISK REDUCTION NO EVIDENCE**.
  - Mean R +0.1347 (n 1978) vs control +0.0995 (n 2288): paired diff +0.0352 R (SE 0.0237, t 1.49, lb95 -0.0119, p 0.07). Stress +0.0355, p 0.0715. One test, no Holm, so the bar is p < 0.025 and lb95 > 0: not met.
  - Every other IMPROVEMENT criterion is met (diff >= +0.02, maxDD not worse, 5 of 5 half-years positive, long and short both positive, trades/month 82.7 vs 95.7, 7 of 8 windows beat the control, the seed replicates keep seed 7's sign). Only criterion ii (the one the frozen rule treats as the test) fails.
  - RISK REDUCTION: MTM maxDD at 0.35 % -16.6 % vs -17.7 % = 1.1 points better, the bar is 2 points; p(maxDD) 0.197. Return / maxDD 8.90 vs 6.52.
  - The extra committees (17/19/23, 29/31/37) are positive in 7 of 8 and 6 of 8 windows when paired with their own single-seed controls; reported only, not part of the verdict.
  - Window 0, 2024H2 contribution (+0.313 vs +0.014) rests on very few trades; do not read it as a trend.
- C2 (mean score above mean threshold; REPORT ONLY, no verdict, close to P7 seed-bagging NO EVIDENCE): paired diff +0.0450 R (t 2.27, lb95 +0.0065, p 0.0095), MTM maxDD -14.7 % vs -17.7 %, return / maxDD 13.57 vs 6.52, trades/month 92.9 vs 95.7. Seed 7 per window is positive in only 4 of 8 windows (the seeds 17 and 29 in 7 of 8 and 6 of 8). By the frozen rule this is NOT a verdict and not a reason to adopt anything; it is one of several things looked at in one run.
- T (calib30 held-out threshold; REPORT ONLY; repeats calib30 DO NOT ADOPT of 2026-11-15): clearly worse than the control. Paired diff -0.0467 R (p(diff<=0) 0.899), MTM maxDD -24.4 % vs -17.7 %, return +52 % vs +115.5 %. Seeds 11 and 13 per window: mixed signs, large drawdown worse in most windows. Thresholds from the 30-day slice jump between folds (long 0.103 to 0.493) while the train_q95 thresholds are stable (0.15-0.27 long).
- Signal rate: C1 trades 75.5 % of the control's signals (tier rows), C2 88.7 %; C1 removes about a quarter of the signals.
- No December days in the signal-rate table (last test hour 2026-11-29T23 UTC).

## Decisions needed / not decided
- None taken. MONTHLY_COMMITTEE stays default off. C1 did not pass; an adoption of C2 would need its own prereg with the one-arm verdict (it was report only here).
- Records: ledger I-018 (RUN DONE, results), queue Q-025 and Q-027 DONE, studies.csv (COMMITTEE; COINSEL row added, it was missing).

## Report (trainer log, copied; Railway interleaves lines from the two copies of the report, the lines are regrouped in the printed order and the month rows sorted, no number was changed)

```
SEED COMMITTEE AND HELD-OUT THRESHOLD (report only; PREREG_DRAFT_COMMITTEE_CALIB, frozen 2026-12-11): control F0x (PIT + exclusion), 8 windows, committees (7, 11, 13), (17, 19, 23), (29, 31, 37), T seeds 7, 11, 13, stress 0.03 R; verdicts for C1 only; identity check passed in every window, T purge check passed on every fold
  == C1 COMMITTEE, ALL 3 AGREE ==
  base: arm mean R +0.1347 (n 1978, lb95 +0.0314) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff 0.0352 (SE 0.0237, t 1.485, lb95 -0.0119, hi95 0.0829, p(diff<=0) 0.07)
    at the gate's risk: MTM maxDD -16.6 % vs -17.7 %, return +147.7 % vs +115.5 %, return / maxDD 8.90 vs 6.52; trades/month 82.7 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.313/+0.014 2025H1 +0.120/+0.063 2025H2 +0.149/+0.118 2026H1 +0.114/+0.101 2026H2 +0.137/+0.135
    long n / mean R: arm 891 / 0.0738, control 1041 / 0.0292; short: arm 1087 / 0.1846, control 1247 / 0.1581
    IMPROVEMENT criteria: i diff >= +0.02 R: yes | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: yes | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: yes | ii lb95 of the paired difference > 0 and p < 0.025 (one test): NO | both seed replicates: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: NO | mean-R paired diff >= -0.01 R: yes | lb95 of the paired diff > -0.03 R: yes | return / maxDD better: yes | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): yes | both seed replicates keep the sign of the maxDD change: yes | p < 0.025 on the maxDD bootstrap (one test): NO
  stress: arm mean R +0.1182 (n 1978, lb95 +0.0140) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff 0.0355 (SE 0.024, t 1.481, lb95 -0.0123, hi95 0.0836, p(diff<=0) 0.0715)
    at the gate's risk: MTM maxDD -17.1 % vs -18.7 %, return +121.0 % vs +88.5 %, return / maxDD 7.06 vs 4.72; trades/month 82.7 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.298/-0.003 2025H1 +0.103/+0.046 2025H2 +0.133/+0.102 2026H1 +0.097/+0.084 2026H2 +0.121/+0.118
    long n / mean R: arm 891 / 0.0569, control 1041 / 0.0121; short: arm 1087 / 0.1685, control 1247 / 0.1418
    IMPROVEMENT criteria: i diff >= +0.02 R: yes | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: yes | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: yes | ii lb95 of the paired difference > 0 and p < 0.025 (one test): NO | both seed replicates: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: NO | mean-R paired diff >= -0.01 R: yes | lb95 of the paired diff > -0.03 R: yes | return / maxDD better: yes | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): yes | both seed replicates keep the sign of the maxDD change: yes | p < 0.025 on the maxDD bootstrap (one test): NO
  trades changed (window 0): control trades not taken 1269, new trades 959; p(diff) 0.0715, p(maxDD) 0.1970; control signals kept 75.5 % (tier rows)
  seed 7 per window (arm - control mean R, base): +0.0352 +0.0209 +0.0039 +0.0205 +0.0187 -0.0148 +0.0066 +0.0215
  seed 7 per window (MTM maxDD change, points, positive = better; base): +1.1 +1.6 +1.6 +2.1 +7.2 +1.2 -3.4 +4.5
  seed 17 per window (arm - control mean R, base): -0.0054 +0.0337 +0.0568 +0.0250 +0.0193 +0.0373 +0.0187 +0.0149
  seed 17 per window (MTM maxDD change, points, positive = better; base): +1.1 +4.0 +3.5 +2.3 +4.4 +5.9 +1.8 -2.3
  seed 29 per window (arm - control mean R, base): +0.0127 -0.0118 +0.0182 +0.0164 +0.0071 +0.0453 +0.0619 +0.0033
  seed 29 per window (MTM maxDD change, points, positive = better; base): -1.8 -2.4 +2.2 +6.7 +3.7 +7.0 +9.2 +4.2
  per window seed 7 (stress): +0.0355 +0.0212 +0.0040 +0.0208 +0.0187 -0.0150 +0.0066 +0.0217
C1 VERDICT: IMPROVEMENT NO EVIDENCE
C1 VERDICT: RISK REDUCTION NO EVIDENCE
  == C2 COMMITTEE, MEAN (report only) ==
  base: arm mean R +0.1445 (n 2222, lb95 +0.0504) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff 0.045 (SE 0.0199, t 2.267, lb95 0.0065, hi95 0.0835, p(diff<=0) 0.0095)
    at the gate's risk: MTM maxDD -14.7 % vs -17.7 %, return +199.0 % vs +115.5 %, return / maxDD 13.57 vs 6.52; trades/month 92.9 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.035/+0.014 2025H1 +0.144/+0.063 2025H2 +0.179/+0.118 2026H1 +0.143/+0.101 2026H2 +0.131/+0.135
    long n / mean R: arm 992 / 0.1009, control 1041 / 0.0292; short: arm 1230 / 0.1796, control 1247 / 0.1581
  stress: arm mean R +0.1282 (n 2222, lb95 +0.0332) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff 0.0455 (SE 0.0201, t 2.266, lb95 0.0065, hi95 0.0844, p(diff<=0) 0.0095)
    at the gate's risk: MTM maxDD -15.2 % vs -18.7 %, return +163.3 % vs +88.5 %, return / maxDD 10.76 vs 4.72; trades/month 92.9 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.018/-0.003 2025H1 +0.128/+0.046 2025H2 +0.164/+0.102 2026H1 +0.126/+0.084 2026H2 +0.115/+0.118
    long n / mean R: arm 992 / 0.0844, control 1041 / 0.0121; short: arm 1230 / 0.1636, control 1247 / 0.1418
  trades changed (window 0): control trades not taken 1136, new trades 1070; p(diff) 0.0095, p(maxDD) 0.0935; control signals kept 88.7 % (tier rows)
  seed 7 per window (arm - control mean R, base): +0.0450 -0.0156 -0.0146 -0.0014 -0.0091 +0.0045 +0.0112 +0.0139
  seed 7 per window (MTM maxDD change, points, positive = better; base): +3.0 +0.6 +1.0 +0.6 +2.6 +4.0 -3.6 +1.0
  seed 17 per window (arm - control mean R, base): +0.0008 +0.0189 +0.0285 +0.0277 -0.0050 +0.0633 +0.0310 +0.0245
  seed 17 per window (MTM maxDD change, points, positive = better; base): +2.7 +3.9 +1.0 +3.1 +2.0 +6.7 +3.1 -2.4
  seed 29 per window (arm - control mean R, base): +0.0091 -0.0258 +0.0035 +0.0430 +0.0009 +0.0194 +0.0637 -0.0002
  seed 29 per window (MTM maxDD change, points, positive = better; base): +1.8 -2.3 +3.9 +4.0 +2.3 +5.9 +11.0 +7.1
  per window seed 7 (stress): +0.0455 -0.0158 -0.0148 -0.0015 -0.0093 +0.0046 +0.0112 +0.0140
  == T HELD-OUT THRESHOLD, calib30 (report only) ==
  base: arm mean R +0.0528 (n 2425, lb95 -0.0372) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff -0.0467 (SE 0.0358, t -1.303, lb95 -0.1156, hi95 0.0226, p(diff<=0) 0.899)
    at the gate's risk: MTM maxDD -24.4 % vs -17.7 %, return +52.0 % vs +115.5 %, return / maxDD 2.13 vs 6.52; trades/month 101.4 vs 95.7
  seed 7 per window (arm - control mean R, base): -0.0467 -0.0704 -0.0101 +0.0237 +0.0402 -0.0167 -0.0063 +0.0074
  seed 7 per window (MTM maxDD change, points, positive = better; base): -6.7 -11.7 -2.0 +0.7 +5.3 -4.9 -0.7 +6.6
  seed 11 per window (arm - control mean R, base): -0.1080 -0.0027 +0.0091 +0.0408 +0.0274 +0.0029 +0.0307 -0.0545
  seed 11 per window (MTM maxDD change, points, positive = better; base): -16.1 -3.9 +2.4 -7.6 -6.2 +0.7 +1.9 +2.9
  seed 13 per window (arm - control mean R, base): -0.0570 -0.0164 +0.0318 +0.0520 +0.0321 -0.0596 +0.0006 -0.0537
  seed 13 per window (MTM maxDD change, points, positive = better; base): -10.7 -6.9 -2.8 +6.3 -3.2 -10.7 -1.2 -6.5
    mean R by half-year, arm / control: 2024H2 +0.074/+0.014 2025H1 -0.026/+0.063 2025H2 +0.077/+0.118 2026H1 +0.059/+0.101 2026H2 +0.106/+0.135
    long n / mean R: arm 1118 / 0.054, control 1041 / 0.0292; short: arm 1307 / 0.0518, control 1247 / 0.1581
  stress: arm mean R +0.0357 (n 2425, lb95 -0.0551) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff -0.047 (SE 0.0362, t -1.301, lb95 -0.1165, hi95 0.0229, p(diff<=0) 0.899)
    at the gate's risk: MTM maxDD -28.0 % vs -18.7 %, return +31.4 % vs +88.5 %, return / maxDD 1.12 vs 4.72; trades/month 101.4 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.056/-0.003 2025H1 -0.044/+0.046 2025H2 +0.061/+0.102 2026H1 +0.042/+0.084 2026H2 +0.089/+0.118
    long n / mean R: arm 1118 / 0.0367, control 1041 / 0.0121; short: arm 1307 / 0.0349, control 1247 / 0.1418
  trades changed (window 0): control trades not taken 1825, new trades 1962; p(diff) 0.8990, p(maxDD) 0.7160
  per window seed 7 (stress): -0.0470 -0.0712 -0.0103 +0.0238 +0.0406 -0.0171 -0.0065 +0.0073
  C1 minus the mean of the controls 7, 11, 13, per window (base): +0.0049 +0.0422 +0.0157 +0.0304 +0.0246 -0.0067 +0.0050 +0.0057
  C1 minus the mean of the controls, per window (stress): +0.0049 +0.0427 +0.0160 +0.0308 +0.0247 -0.0067 +0.0050 +0.0057
  == threshold per fold (window 0, long / short) ==
  control seed 7: 0.274/0.410 0.262/0.407 0.269/0.415 0.262/0.360 0.237/0.339 0.181/0.333 0.165/0.320 0.154/0.299
  T seed 7: 0.213/0.456 0.356/0.305 0.103/0.488 0.136/0.399 0.416/0.279 0.493/0.259 0.122/0.399 0.197/0.348
  == signal rate per month, long % / short % of the tier test rows (vol24 >= 5 M$; window 0; last test hour 2026-11-29T23 UTC: later days of the pinned window are in no test fold) ==
  2024-12 (rows 45536): control 1.31/5.70 | C1 0.48/3.45 | C2 0.81/5.01 | T 1.34/5.00
  2025-01 (rows 46770): control 4.14/6.58 | C1 2.65/5.10 | C2 4.01/7.25 | T 4.09/6.18
  2025-02 (rows 41227): control 7.30/5.82 | C1 6.39/3.70 | C2 8.10/5.18 | T 11.41/3.74
  2025-03 (rows 43107): control 8.11/3.10 | C1 6.46/2.39 | C2 7.78/3.32 | T 4.76/7.03
  2025-04 (rows 43620): control 4.98/1.83 | C1 4.06/1.28 | C2 4.97/1.96 | T 1.98/9.29
  2025-05 (rows 45469): control 0.81/2.67 | C1 0.38/2.05 | C2 0.76/2.90 | T 0.07/9.47
  2025-06 (rows 40136): control 0.09/18.68 | C1 0.02/15.80 | C2 0.04/17.96 | T 1.31/12.74
  2025-07 (rows 44682): control 1.98/0.36 | C1 0.71/0.17 | C2 1.16/0.43 | T 5.81/0.04
  2025-08 (rows 44222): control 0.14/8.78 | C1 0.04/6.68 | C2 0.08/8.40 | T 2.89/5.80
  2025-09 (rows 41575): control 3.35/1.02 | C1 2.50/0.68 | C2 3.54/1.49 | T 10.03/2.03
  2025-10 (rows 44202): control 5.93/1.76 | C1 4.41/1.04 | C2 5.91/1.57 | T 17.74/1.23
  2025-11 (rows 39439): control 18.44/2.77 | C1 15.59/1.73 | C2 17.70/2.44 | T 30.82/1.80
  2025-12 (rows 32467): control 1.51/5.18 | C1 0.79/3.73 | C2 1.35/4.90 | T 0.07/9.08
  2026-01 (rows 37329): control 4.49/2.77 | C1 3.84/1.07 | C2 4.56/1.91 | T 0.72/3.74
  2026-02 (rows 30563): control 34.08/1.68 | C1 31.03/0.75 | C2 34.21/1.33 | T 18.63/3.85
  2026-03 (rows 28783): control 0.83/8.58 | C1 0.63/6.04 | C2 0.86/7.70 | T 0.00/16.45
  2026-04 (rows 29304): control 3.53/2.97 | C1 2.72/2.03 | C2 3.59/2.66 | T 0.00/7.21
  2026-05 (rows 33061): control 2.90/8.44 | C1 1.99/5.97 | C2 2.74/7.68 | T 0.02/14.35
  2026-06 (rows 28491): control 8.08/1.73 | C1 5.71/1.24 | C2 8.60/1.68 | T 12.80/0.71
  2026-07 (rows 22664): control 2.72/4.38 | C1 1.86/3.13 | C2 2.60/3.96 | T 5.22/2.20
  2026-08 (rows 24149): control 9.27/4.56 | C1 7.53/3.73 | C2 9.89/4.34 | T 12.76/2.53
  2026-09 (rows 32842): control 3.61/4.94 | C1 2.48/3.82 | C2 3.37/4.87 | T 1.25/3.47
  2026-10 (rows 31832): control 0.17/8.54 | C1 0.05/6.31 | C2 0.12/8.20 | T 0.11/7.47
  2026-11 (rows 22563): control 5.62/3.43 | C1 1.95/2.45 | C2 3.87/3.41 | T 2.33/3.01
```
