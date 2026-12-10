# Factor-aware selection, 2026-12-10 (report only; I-016)

Prereg PREREG_DRAFT_SELECTION.md, frozen 2026-12-10 (commit 2d5c045). Run from 10:14 UTC, code 1f8d3dc6, one control, no refit per arm. [G5] stage select: 2289.1 s, peak RSS 3586 MB, container memory now 3599 (anon 2978 + file cache 555) / peak 4756 / limit 7629 MB, oom kills 0
R-0a identity passed in every window. Nothing fitted or published.

## Verdicts: all six NO EVIDENCE
Window 0 / seed 7, full walk-forward span; base arm (stress is in the block below).

| arm | mean R (control +0.0995) | paired diff | MTM maxDD at 0.35 % (control -17.7 %) | return (control +115.5 %) | trades/month (control 95.7) |
|---|---|---|---|---|---|
| P1 pacing 1 / 3 h | +0.0806 | -0.019 | -16.0 % | +63.8 % | 76.5 |
| P2 pacing 2 / 6 h | +0.0830 | -0.016 | -15.3 % | +75.1 % | 84.2 |
| P3 correlation ranking | +0.1021 | +0.003 | -17.8 % | +121.0 % | 96.2 |

## Reading (limits)
- Pacing lowered the drawdown by about 2 points and cost mean R and return: return / maxDD got WORSE (P1 3.99, P2 4.90 against 6.52). The control trades it dropped were
  positive on average (+0.07 R and +0.11 R).
- P3 changed little (162 of 2288 control trades) and moved neither mean R nor drawdown.
- This tests these three fixed rules on the walk-forward book. It does not show that the positions are not one market bet, only that these rules did not improve on it.

## Full report block (from the trainer log)
```
FACTOR-AWARE SELECTION (report only; PREREG_DRAFT_SELECTION, frozen 2026-12-10): one control, F0x (PIT + exclusion), 8 windows x seeds 7, 11, 13, stress 0.03 R; full walk-forward span of window 0 / seed 7 for the paired gate; Holm over 3 arms at 0.025 one-sided; R-0a identity passed in every window
  correlation lookups with an open same-side position: 1030536 calls (all windows, seeds, stress arms), of them with no usable pair: 0
  == P1 PACING: max 1 new same-side entry per 3 h ==
  base: arm mean R +0.0806 (n 1830, lb95 -0.0115) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff -0.0189 (SE 0.0276, t -0.685, lb95 -0.0718, hi95 0.0367, p(diff<=0) 0.749)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: NO | mean-R paired diff >= -0.01 R: NO | lb95 of the paired diff > -0.03 R: NO | return / maxDD better: NO | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): yes | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    mean R by half-year, arm / control: 2024H2 -0.021/+0.014 2025H1 +0.054/+0.063 2025H2 +0.081/+0.118 2026H1 +0.057/+0.101 2026H2 +0.153/+0.135
    long n / mean R: arm 847 / 0.0082, control 1041 / 0.0292; short: arm 983 / 0.143, control 1247 / 0.1581
  stress: arm mean R +0.0637 (n 1830, lb95 -0.0292) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff -0.0191 (SE 0.0278, t -0.685, lb95 -0.0726, hi95 0.0371, p(diff<=0) 0.748)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: yes | mean-R paired diff >= -0.01 R: NO | lb95 of the paired diff > -0.03 R: NO | return / maxDD better: NO | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): yes | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    at the gate's risk: MTM maxDD -16.5 % vs -18.7 %, return +46.9 % vs +88.5 %, return / maxDD 2.84 vs 4.72; trades/month 76.5 vs 95.7
    mean R by half-year, arm / control: 2024H2 -0.038/-0.003 2025H1 +0.037/+0.046 2025H2 +0.064/+0.102 2026H1 +0.040/+0.084 2026H2 +0.137/+0.118
    long n / mean R: arm 847 / -0.0092, control 1041 / 0.0121; short: arm 983 / 0.1265, control 1247 / 0.1418
  trades changed (window 0 / seed 7): control trades not taken 1495 (their mean R +0.0729), new trades 1037, candidates skipped by pacing 35147
  Holm: p 0.7490, adjusted 1.0000 -> does not reject
  seed 7 per window (arm - control mean R, base): -0.0189 -0.0522 -0.0160 -0.0211 -0.0490 -0.0455 -0.0151 -0.0263
  == P2 PACING: max 2 new same-side entries per 6 h ==
  seed 11 per window (arm - control mean R, base): -0.0538 +0.0019 -0.0046 -0.0126 -0.0394 -0.0593 +0.0075 -0.0730
  seed 13 per window (arm - control mean R, base): -0.0391 -0.0119 -0.0185 -0.0036 -0.0066 -0.0505 -0.0230 +0.0034
  base: arm mean R +0.0830 (n 2014, lb95 -0.0052) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff -0.0164 (SE 0.0214, t -0.767, lb95 -0.0602, hi95 0.025, p(diff<=0) 0.7725)
  per window seed 7 (stress): -0.0191 -0.0527 -0.0161 -0.0211 -0.0495 -0.0457 -0.0151 -0.0265
  seed 7 per window (MTM maxDD change, points, positive = better; base): +1.7 +2.4 -0.8 +2.9 +1.5 +5.8 +3.1 +4.2
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
  seed 11 per window (MTM maxDD change, points, positive = better; base): -4.0 +5.6 +8.6 +1.5 +0.9 +1.9 +9.1 +1.9
  seed 13 per window (MTM maxDD change, points, positive = better; base): +1.7 +2.2 -0.2 +8.7 +2.4 +0.1 +2.9 +3.9
  Holm (risk reduction): p 0.2655, adjusted 0.7965 -> does not reject
P1 PACING: max 1 new same-side entry per 3 h VERDICT: IMPROVEMENT NO EVIDENCE
P1 PACING: max 1 new same-side entry per 3 h VERDICT: RISK REDUCTION NO EVIDENCE
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: yes | mean-R paired diff >= -0.01 R: NO | lb95 of the paired diff > -0.03 R: NO | return / maxDD better: NO | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): NO | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    at the gate's risk: MTM maxDD -15.3 % vs -17.7 %, return +75.1 % vs +115.5 %, return / maxDD 4.90 vs 6.52; trades/month 84.2 vs 95.7
    mean R by half-year, arm / control: 2024H2 -0.028/+0.014 2025H1 +0.051/+0.063 2025H2 +0.092/+0.118 2026H1 +0.099/+0.101 2026H2 +0.103/+0.135
    long n / mean R: arm 918 / 0.0245, control 1041 / 0.0292; short: arm 1096 / 0.132, control 1247 / 0.1581
  stress: arm mean R +0.0660 (n 2014, lb95 -0.0230) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff -0.0167 (SE 0.0216, t -0.773, lb95 -0.0609, hi95 0.025, p(diff<=0) 0.7735)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: yes | mean-R paired diff >= -0.01 R: NO | lb95 of the paired diff > -0.03 R: NO | return / maxDD better: NO | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): NO | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    at the gate's risk: MTM maxDD -16.2 % vs -18.7 %, return +55.2 % vs +88.5 %, return / maxDD 3.41 vs 4.72; trades/month 84.2 vs 95.7
    mean R by half-year, arm / control: 2024H2 -0.044/-0.003 2025H1 +0.033/+0.046 2025H2 +0.076/+0.102 2026H1 +0.082/+0.084 2026H2 +0.086/+0.118
    long n / mean R: arm 918 / 0.0071, control 1041 / 0.0121; short: arm 1096 / 0.1154, control 1247 / 0.1418
  trades changed (window 0 / seed 7): control trades not taken 1119 (their mean R +0.1057), new trades 845, candidates skipped by pacing 28632
  Holm: p 0.7735, adjusted 1.0000 -> does not reject
  seed 7 per window (arm - control mean R, base): -0.0164 -0.0543 -0.0198 -0.0164 -0.0252 -0.0314 -0.0265 -0.0132
  seed 11 per window (arm - control mean R, base): -0.0468 +0.0148 +0.0042 -0.0290 -0.0364 -0.0307 +0.0025 -0.0504
  seed 13 per window (arm - control mean R, base): -0.0119 +0.0055 +0.0009 -0.0092 -0.0186 -0.0211 -0.0228 -0.0312
  per window seed 7 (stress): -0.0167 -0.0547 -0.0201 -0.0165 -0.0255 -0.0317 -0.0267 -0.0133
  seed 7 per window (MTM maxDD change, points, positive = better; base): +2.4 -1.0 -1.0 +2.0 +3.1 +4.3 -1.9 +3.1
  seed 11 per window (MTM maxDD change, points, positive = better; base): -2.5 +4.6 +6.9 -0.2 -0.8 +0.7 +5.6 +3.3
  seed 13 per window (MTM maxDD change, points, positive = better; base): +0.4 +0.5 -0.7 +7.8 +1.5 +0.3 -3.0 -0.3
  Holm (risk reduction): p 0.3480, adjusted 0.7965 -> does not reject
P2 PACING: max 2 new same-side entries per 6 h VERDICT: IMPROVEMENT NO EVIDENCE
P2 PACING: max 2 new same-side entries per 6 h VERDICT: RISK REDUCTION NO EVIDENCE
  == P3 CORRELATION-ADJUSTED RANKING ==
  base: arm mean R +0.1021 (n 2301, lb95 +0.0088) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff 0.0026 (SE 0.006, t 0.432, lb95 -0.009, hi95 0.0141, p(diff<=0) 0.3165)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: NO | mean-R paired diff >= -0.01 R: yes | lb95 of the paired diff > -0.03 R: yes | return / maxDD better: yes | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): NO | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    at the gate's risk: MTM maxDD -17.8 % vs -17.7 %, return +121.0 % vs +115.5 %, return / maxDD 6.81 vs 6.52; trades/month 96.2 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.065/+0.014 2025H1 +0.053/+0.063 2025H2 +0.113/+0.118 2026H1 +0.108/+0.101 2026H2 +0.143/+0.135
    long n / mean R: arm 1050 / 0.0316, control 1041 / 0.0292; short: arm 1251 / 0.1612, control 1247 / 0.1581
  stress: arm mean R +0.0854 (n 2301, lb95 -0.0088) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff 0.0026 (SE 0.0061, t 0.43, lb95 -0.0092, hi95 0.0142, p(diff<=0) 0.3175)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: yes | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the three arms: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    RISK-REDUCTION criteria: MTM maxDD at 0.35 % better by >= 2 points: NO | mean-R paired diff >= -0.01 R: yes | lb95 of the paired diff > -0.03 R: yes | return / maxDD better: yes | trades/month not reduced by > 30 %: yes | maxDD better in >= 6 of 8 windows (seed 7): NO | seeds 11 / 13 keep seed 7's sign on the maxDD change: yes | Holm over the three arms (maxDD bootstrap): NO
    at the gate's risk: MTM maxDD -18.8 % vs -18.7 %, return +93.1 % vs +88.5 %, return / maxDD 4.95 vs 4.72; trades/month 96.2 vs 95.7
    mean R by half-year, arm / control: 2024H2 +0.048/-0.003 2025H1 +0.036/+0.046 2025H2 +0.097/+0.102 2026H1 +0.092/+0.084 2026H2 +0.127/+0.118
    long n / mean R: arm 1050 / 0.0144, control 1041 / 0.0121; short: arm 1251 / 0.1449, control 1247 / 0.1418
  trades changed (window 0 / seed 7): control trades not taken 162 (their mean R -0.1409), new trades 175, candidates skipped by pacing 0
  Holm: p 0.3175, adjusted 0.9525 -> does not reject
  seed 7 per window (arm - control mean R, base): +0.0026 -0.0045 -0.0091 -0.0023 +0.0094 -0.0001 -0.0196 -0.0027
  seed 11 per window (arm - control mean R, base): -0.0057 -0.0096 -0.0013 -0.0081 +0.0042 -0.0169 -0.0104 -0.0032
  seed 13 per window (arm - control mean R, base): -0.0060 -0.0190 -0.0029 -0.0059 -0.0091 +0.0013 +0.0003 -0.0124
  per window seed 7 (stress): +0.0026 -0.0045 -0.0091 -0.0023 +0.0096 -0.0001 -0.0199 -0.0027
  seed 7 per window (MTM maxDD change, points, positive = better; base): -0.1 -2.7 -3.8 +2.4 +2.3 +0.4 -0.1 -1.9
  seed 11 per window (MTM maxDD change, points, positive = better; base): -0.2 -1.8 +2.4 -1.2 +2.0 -2.4 -1.8 +0.4
  seed 13 per window (MTM maxDD change, points, positive = better; base): -3.4 -6.2 -1.5 +1.9 -0.4 +0.9 +0.5 -0.9
  Holm (risk reduction): p 0.4565, adjusted 0.7965 -> does not reject
P3 CORRELATION-ADJUSTED RANKING VERDICT: IMPROVEMENT NO EVIDENCE
P3 CORRELATION-ADJUSTED RANKING VERDICT: RISK REDUCTION NO EVIDENCE
```
