# S0 feature studies, 2026-12-10 (report only): per-coin funding (I-013) and S0 without the market-wide columns (I-014)

Preregs: PREREG_DRAFT_S0_FUNDING.md (frozen v2), PREREG_DRAFT_S0_NO_MARKET.md (frozen v1). One job, shared control, Holm over the two studies. Run 06:08-08:06 UTC, code 62690f8e,
stage 6695 s, peak RSS 4608 MB (container peak 5853 of 7629 MB), oom kills 0. Nothing fitted or published.

## Verdicts
- **S0 + funding: IMPROVEMENT NO EVIDENCE.** Paired diff +0.025 R (t 1.0). Positive in 4 of 5 half-years; fails MTM maxDD, the 6-of-8 windows rule, lb95 / Holm and seed agreement.
  Arm stressed lb95 +0.011 against control -0.012. R-0 passed 3 of 3.
- **S0 without the 7 market-wide columns: IMPROVEMENT NO EVIDENCE, and clearly worse.** Paired diff -0.082 R (t -1.64); negative in all 24 window x seed runs and in all 5 half-years.

## Reading (limits)
- The 7 removed columns TOGETHER carry edge. This run cannot split it between the 5 BTC / market columns and dow + hour; that is what the two arms of the robustness draft are for
  (the dow + hour arm stays separate). This run counts as an earlier trial on these columns.
- The verdict is the prereg's one-direction IMPROVEMENT test; "worse" was not a registered hypothesis, so -0.082 R is a description, not a tested claim.

## Full report block (from the trainer log)
```
S0 FEATURE STUDIES (report only; PREREG_DRAFT_S0_FUNDING + PREREG_DRAFT_S0_NO_MARKET, frozen 2026-12-10): one control, F0x (PIT + exclusion), 8 windows x seeds 7, 11, 13, stress 0.03 R; full walk-forward span of window 0 / seed 7 for the paired gate; Holm over 2 studies at 0.025 one-sided
  NaN share of fund_last by half-year: 2023H2 1.8%, 2024H1 0.8%, 2024H2 0.0%, 2025H1 0.1%, 2025H2 1.6%, 2026H1 0.1%, 2026H2 0.6%
  NaN share of fund_sum24 by half-year: 2023H2 1.8%, 2024H1 0.8%, 2024H2 0.0%, 2025H1 0.1%, 2025H2 1.6%, 2026H1 0.1%, 2026H2 0.6%
  NaN share of fund_z30 by half-year: 2023H2 1.8%, 2024H1 3.2%, 2024H2 0.0%, 2025H1 1.6%, 2025H2 1.6%, 2026H1 0.1%, 2026H2 0.9%
  NaN share of xs_rank_fund by half-year: 2023H2 1.8%, 2024H1 0.8%, 2024H2 0.0%, 2025H1 0.1%, 2025H2 1.6%, 2026H1 0.1%, 2026H2 0.6%
  == S0 + FUNDING ==
  base: arm mean R +0.1249 (n 2341, lb95 +0.0286) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff 0.0254 (SE 0.0254, t 0.999, lb95 -0.0239, hi95 0.0746, p(diff<=0) 0.1535)
    IMPROVEMENT criteria: i diff >= +0.02 R: yes | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: yes | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the two studies: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: NO
    mean R by half-year, arm / control: 2024H2 +0.120/+0.014 2025H1 +0.124/+0.063 2025H2 +0.128/+0.118 2026H1 +0.096/+0.101 2026H2 +0.159/+0.135
    long / short n: arm 1107 / 1234, control 1041 / 1247; mean R by half-year arm - control: 2024H2 +0.107 2025H1 +0.060 2025H2 +0.010 2026H1 -0.004 2026H2 +0.024
  stress: arm mean R +0.1081 (n 2341, lb95 +0.0110) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff 0.0254 (SE 0.0257, t 0.988, lb95 -0.0244, hi95 0.0749, p(diff<=0) 0.155)
    IMPROVEMENT criteria: i diff >= +0.02 R: yes | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: yes | v not negative on long and on short: yes | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the two studies: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: NO
    mean R by half-year, arm / control: 2024H2 +0.104/-0.003 2025H1 +0.106/+0.046 2025H2 +0.112/+0.102 2026H1 +0.079/+0.084 2026H2 +0.143/+0.118
    long / short n: arm 1107 / 1234, control 1041 / 1247; mean R by half-year arm - control: 2024H2 +0.107 2025H1 +0.060 2025H2 +0.010 2026H1 -0.005 2026H2 +0.025
  Holm: p 0.1550, adjusted 0.3100 -> does not reject
  seed 7 per window (arm - control mean R, base): +0.0254 -0.0319 -0.0081 -0.0286 +0.0279 -0.0418 +0.0100 -0.0203
  seed 11 per window (arm - control mean R, base): -0.0448 +0.0005 -0.0001 -0.0167 +0.0301 -0.0156 +0.0553 -0.0266
  seed 13 per window (arm - control mean R, base): +0.0195 -0.0104 +0.0465 +0.0152 +0.0173 -0.0055 -0.0128 +0.0034
  per window seed 7 (stress): +0.0254 -0.0324 -0.0082 -0.0291 +0.0279 -0.0423 +0.0099 -0.0205
  R-0 shuffled-target refit 1/3: arm(shuffled) - control -0.1328 (SE 0.0578), tolerance 0.1734 -> OK
  R-0 shuffled-target refit 2/3: arm(shuffled) - control -0.166 (SE 0.0609), tolerance 0.1827 -> OK
  R-0 shuffled-target refit 3/3: arm(shuffled) - control -0.1527 (SE 0.0565), tolerance 0.1695 -> OK
S0 + FUNDING VERDICT: IMPROVEMENT NO EVIDENCE
  == S0 WITHOUT MARKET-WIDE COLUMNS ==
  base: arm mean R +0.0179 (n 3391, lb95 -0.0471) vs control +0.0995 (n 2288, lb95 +0.0059); paired diff -0.0816 (SE 0.0497, t -1.64, lb95 -0.1825, hi95 0.0147, p(diff<=0) 0.949)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the two studies: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    mean R by half-year, arm / control: 2024H2 +0.004/+0.014 2025H1 +0.022/+0.063 2025H2 -0.047/+0.118 2026H1 +0.012/+0.101 2026H2 +0.106/+0.135
    long / short n: arm 2004 / 1387, control 1041 / 1247; mean R by half-year arm - control: 2024H2 -0.010 2025H1 -0.042 2025H2 -0.165 2026H1 -0.089 2026H2 -0.029
  stress: arm mean R +0.0001 (n 3391, lb95 -0.0655) vs control +0.0827 (n 2288, lb95 -0.0117); paired diff -0.0827 (SE 0.0502, t -1.647, lb95 -0.1844, hi95 0.0147, p(diff<=0) 0.9495)
    IMPROVEMENT criteria: i diff >= +0.02 R: NO | iii MTM maxDD at 0.35 % not worse by > 1 point: NO | iv diff > 0 in >= 4 of 5 half-years: NO | v not negative on long and on short: NO | vii trades/month not reduced by > 30 %: yes | viii beats the control in >= 6 of 8 windows: NO | ii lb95 of the paired difference > 0 and Holm over the two studies: NO | seeds 11 / 13: the 8-window mean difference has seed 7's sign: yes
    mean R by half-year, arm / control: 2024H2 -0.014/-0.003 2025H1 +0.004/+0.046 2025H2 -0.065/+0.102 2026H1 -0.006/+0.084 2026H2 +0.089/+0.118
    long / short n: arm 2004 / 1387, control 1041 / 1247; mean R by half-year arm - control: 2024H2 -0.010 2025H1 -0.042 2025H2 -0.167 2026H1 -0.089 2026H2 -0.030
  Holm: p 0.9495, adjusted 0.9495 -> does not reject
  seed 7 per window (arm - control mean R, base): -0.0816 -0.1227 -0.1136 -0.0728 -0.0946 -0.1103 -0.0565 -0.0812
  seed 11 per window (arm - control mean R, base): -0.1492 -0.0590 -0.1033 -0.0665 -0.0654 -0.0624 -0.0730 -0.1143
  seed 13 per window (arm - control mean R, base): -0.0955 -0.0980 -0.1000 -0.0527 -0.0896 -0.1102 -0.0815 -0.0966
  per window seed 7 (stress): -0.0827 -0.1241 -0.1149 -0.0736 -0.0959 -0.1117 -0.0574 -0.0823
S0 WITHOUT MARKET-WIDE COLUMNS VERDICT: IMPROVEMENT NO EVIDENCE
  report only: mean funding per trade, control: -0.0038 R (negative = paid; not charged in any R above)
  report only: mean funding per trade, funding: -0.0023 R (negative = paid; not charged in any R above)
  report only: mean funding per trade, ablation: -0.0024 R (negative = paid; not charged in any R above)
```
