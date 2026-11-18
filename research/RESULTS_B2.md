# B2 - Macro events (FOMC / CPI / NFP): e1a, e1b, e2, e3   (2026-11-18, futures-trainer run, JOB_MODE=macro, stage I)

## Pre-registered criteria
research/PREREG_B2_MACRO_EVENTS.md, FROZEN 2026-11-18, event file research/data/macro_events.csv sha256 3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b. Rules: e1a no entry in [T-2h, T+3h]; e1b no entry in [T-12h, T+3h]; e2 flatten trades open at an event whose coin/type rho >= 1.0 (>= 6 prior same-type events) at the open of the event bar; e3 half size for entries in [T-12h, T+3h]. A verdict of IMPROVEMENT or RISK REDUCTION needs BOTH (a) the affected-trade test (>= 40 affected trades, mean d >= +0.10 R (e3 +0.05), t >= 2, Holm p < 0.05 over the 4 rules per baseline; else "underpowered: no verdict") AND (b) the own-portfolio re-run not worse (mean R diff >= -0.005, MTM maxDD not worse by more than 1 pt), then Calmar / half-year / long-short conditions (IMPROVEMENT) or MTM maxDD better by >= 2 pt with the bootstrap median agreeing (RISK REDUCTION).

## How this file was made
Every line below is copied verbatim from the Railway JSON export (research/logs/b2_macro_railway.json). Lines with the same timestamp were out of order in the export; they are placed by CONTENT: the per-rule line groups (extra line, rule row, half-year line) and the D1 lines (several of which the export placed between the CURRENT e2 rows) are put in the order the program prints them. The INTEGRITY 4 / 2 / 2b / 1 lines appear twice in the export and are shown once. Nothing is edited. Not in the log: slmgmt-style results JSON contents beyond what was printed; the run's peak memory and total seconds (the log shows only the start 09:52:56 and the end 09:57:23, about 4.5 minutes, and the walk-forward estimate of ~2325 MB).

## Walk-forward and integrity (verbatim)
```
INTEGRITY 4 (event file): sha256 3fe48645a06aa99fa00e26241284c6029932181bed5a85e9daea6feb4c33f71b OK, 121 study events (2023 CPI 11, 2023 FOMC 8, 2023 NFP 11, 2024 CPI 12, 2024 FOMC 8, 2024 NFP 12, 2025 CPI 11, 2025 FOMC 8, 2025 NFP 11, 2026 CPI 11, 2026 FOMC 7, 2026 NFP 11), strictly increasing, allowed times only -> OK
  fold 1/8 train 640143 test 617869 signals 40214 thr L 0.298 S 0.426
  fold 2/8 train 846602 test 566644 signals 54890 thr L 0.317 S 0.455
  fold 3/8 train 1034363 test 608142 signals 44044 thr L 0.316 S 0.437
  fold 4/8 train 1237038 test 631330 signals 40601 thr L 0.260 S 0.331
  fold 5/8 train 1448344 test 520811 signals 87729 thr L 0.238 S 0.312
  fold 6/8 train 1623401 test 448471 signals 27534 thr L 0.187 S 0.273
  fold 7/8 train 1771912 test 393506 signals 21710 thr L 0.169 S 0.248
  fold 8/8 train 1904554 test 408489 signals 25990 thr L 0.147 S 0.235
INTEGRITY 2 (control): taken n 2320 (T1.1d 2320), mean +0.137 (+0.137), maxDD -9.3 % (-9.3 %) -> OK
INTEGRITY 2b (portfolio code): exit_research.portfolio == wf_futures.simulate_portfolio on the 237495 tier signals with the label holds -> OK
INTEGRITY 1 (label plan): 237495 signals re-simulated (0 skipped: data end / no ATR / no file), 100.00 % identical (<= 1e-4 R), worst |diff| 0.0000 R -> OK
EVENT COVERAGE: BTC data 2023-08-16 18:00 .. 2026-11-13 17:00, grid start 2023-08-16 18:00, event file 2023-02-01 19:00 .. 2026-11-10 13:30; the first release NOT in the file is 2026-12-04 13:30
INTEGRITY 3 (baselines reproduce RESULTS_T2_1): CURRENT: n 2081 (T2.1 2081), mean +0.118 (+0.118), MTM maxDD -14.2 % (-14.2 %) -> OK | TP1: n 3316 (T2.1 3316), mean +0.053 (+0.053), MTM maxDD -11.6 % (-11.6 %) -> OK
INTEGRITY 3b (a rule with an EMPTY event list == its baseline: taken set, R, hold, weights, both plans, 4 rules): 0 differences -> OK
INTEGRITY 3c (a never-firing rule == the baseline on every path-simulated trade, R/hold/ehold/fired/path, and == the phase-0 numbers): 5632 checks, 0 differences -> OK
B2 MACRO-EVENTS STUDY (pre-registered, research/PREREG_B2_MACRO_EVENTS.md, frozen 2026-11-18): 237495 signals (tier >= 10M$; 0 dropped before it), 121 study events, 2081 taken under CURRENT / 3316 under TP1 (portfolio cap 5, one position per coin, risk 0.25 %)
```

## Results (verbatim)
### Baseline CURRENT
```
== baseline CURRENT: n 2081, mean R +0.118 (SE 0.031), win 44 %, PF 1.21, return +82.3 %, maxDD -13.6 %, MTM maxDD -14.2 %, Calmar 5.78, 87.0 trades/month
rule  n-aff  no-hist  aff-meanR  d(mean)  SE     t     Holm-p | own-n  own-meanR  diff    MTM-dd   Calmar  | verdict
      e1a extra: own win 44 % PF 1.21 | unaffected baseline trades n 2037 mean +0.118 SE 0.031 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 23, 'CPI': 7, 'NFP': 14}
e1a     44       0   +0.125   -0.125  0.216 -0.6  1.000  |  2069  +0.119  +0.001    -14.6 %   5.65  | no evidence
      e1a d by half-year (n/d) 2024H2:n0/+nan 2025H1:n10/-0.849 2025H2:n8/+0.057 2026H1:n16/-0.112 2026H2:n10/+0.433 | long:-1.134(n12) short:+0.254(n32) | Calmar 5.65 vs 5.78, MTM maxDD diff -0.4 pt, bootstrap maxDD diff median +0.2 [-2.4, +1.4] pt | own return +82.5 % vs +82.3 %, own trades/month 86.5 | (a) n (b) Y half-years with >= 5 affected 4 favourable 2 | compounded return > 0 in 5 of 5 half-years
      e1b extra: own win 44 % PF 1.23 | unaffected baseline trades n 1981 mean +0.118 SE 0.031 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 32, 'CPI': 29, 'NFP': 39}
e1b    100       0   +0.121   -0.121  0.136 -0.9  1.000  |  2043  +0.127  +0.009    -14.5 %   6.14  | no evidence
      e1b d by half-year (n/d) 2024H2:n4/+1.024 2025H1:n17/-0.209 2025H2:n23/-0.061 2026H1:n40/-0.372 2026H2:n16/+0.225 | long:-0.485(n32) short:+0.050(n68) | Calmar 6.14 vs 5.78, MTM maxDD diff -0.2 pt, bootstrap maxDD diff median +0.3 [-1.9, +2.7] pt | own return +88.8 % vs +82.3 %, own trades/month 85.4 | (a) n (b) Y half-years with >= 5 affected 4 favourable 1 | compounded return > 0 in 5 of 5 half-years
      e2 extra: own win 44 % PF 1.21 | unaffected baseline trades n 2070 mean +0.115 SE 0.031 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 11, 'CPI': 0, 'NFP': 0} | e2 flattened with < 3 h of exposure (also removed from the own-portfolio by the entry skip): 0 of 11
e2      11      49   +0.684   -0.150  0.350 -0.4  1.000  |  2089  +0.117  -0.001    -14.2 %   5.76  | underpowered: no verdict
      e2 d by half-year (n/d) 2024H2:n0/+nan 2025H1:n3/+0.278 2025H2:n1/+0.212 2026H1:n4/-0.838 2026H2:n3/+0.219 | long:+0.566(n1) short:-0.222(n10) | Calmar 5.76 vs 5.78, MTM maxDD diff +0.1 pt, bootstrap maxDD diff median -0.2 [-1.0, +0.5] pt | own return +81.5 % vs +82.3 %, own trades/month 87.3 | (a) n (b) Y half-years with >= 5 affected 0 favourable 0 | compounded return > 0 in 5 of 5 half-years
      e3 extra: own win 44 % PF 1.21 | unaffected baseline trades n 1981 mean +0.118 SE 0.031 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 32, 'CPI': 29, 'NFP': 39}
e3     100       0   +0.121   -0.061  0.068 -0.9  1.000  |  2081  +0.118  +0.000    -14.4 %   5.51  | no evidence
      e3 d by half-year (n/d) 2024H2:n4/+0.512 2025H1:n17/-0.104 2025H2:n23/-0.030 2026H1:n40/-0.186 2026H2:n16/+0.113 | long:-0.243(n32) short:+0.025(n68) | Calmar 5.51 vs 5.78, MTM maxDD diff -0.2 pt, bootstrap maxDD diff median +0.0 [-1.3, +0.8] pt | own return +79.7 % vs +82.3 %, own trades/month 87.0 | (a) n (b) Y half-years with >= 5 affected 4 favourable 1 | compounded return > 0 in 5 of 5 half-years
D1 (descriptive, no verdict) CURRENT: mean R of baseline-taken trades  inside vs outside (n, mean R, SE; Welch diff inside - outside):
  entered [-2h,+3h]                  inside n   44 mean +0.125 SE 0.216 | outside n 2037 mean +0.118 | diff +0.007 (t +0.0)
  entered [-12h,+3h]                 inside n  100 mean +0.121 SE 0.136 | outside n 1981 mean +0.118 | diff +0.004 (t +0.0)
  open at an event bar               inside n  184 mean +0.615 SE 0.096 | outside n 1897 mean +0.070 | diff +0.545 (t +5.4)
  entered [-12h,+3h] FOMC            inside n   32 mean +0.108 SE 0.264 | outside n 2049 mean +0.118 | diff -0.010 (t -0.0)
  entered [-12h,+3h] CPI             inside n   29 mean -0.333 SE 0.190 | outside n 2052 mean +0.124 | diff -0.457 (t -2.4)
  entered [-12h,+3h] NFP             inside n   39 mean +0.470 SE 0.223 | outside n 2042 mean +0.111 | diff +0.359 (t +1.6)
```
### Baseline TP1
```
== baseline TP1: n 3316, mean R +0.053 (SE 0.017), win 55 %, PF 1.12, return +53.5 %, maxDD -11.5 %, MTM maxDD -11.6 %, Calmar 4.60, 138.6 trades/month
rule  n-aff  no-hist  aff-meanR  d(mean)  SE     t     Holm-p | own-n  own-meanR  diff    MTM-dd   Calmar  | verdict
      e1a extra: own win 55 % PF 1.12 | unaffected baseline trades n 3245 mean +0.054 SE 0.017 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 35, 'CPI': 16, 'NFP': 20}
e1a     71       0   +0.009   -0.009  0.118 -0.1  1.000  |  3283  +0.056  +0.003    -11.8 %   4.77  | no evidence
      e1a d by half-year (n/d) 2024H2:n1/+1.033 2025H1:n13/-0.034 2025H2:n10/-0.350 2026H1:n32/-0.055 2026H2:n15/+0.268 | long:-0.276(n17) short:+0.075(n54) | Calmar 4.77 vs 4.60, MTM maxDD diff -0.2 pt, bootstrap maxDD diff median +0.1 [-1.4, +1.9] pt | own return +56.4 % vs +53.5 %, own trades/month 137.3 | (a) n (b) Y half-years with >= 5 affected 4 favourable 1 | compounded return > 0 in 5 of 5 half-years
      e1b extra: own win 56 % PF 1.14 | unaffected baseline trades n 3157 mean +0.058 SE 0.017 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 56, 'CPI': 43, 'NFP': 60}
e1b    159       0   -0.055   +0.055  0.078 +0.7  1.000  |  3211  +0.062  +0.009    -11.5 %   5.48  | no evidence
      e1b d by half-year (n/d) 2024H2:n5/+1.025 2025H1:n24/+0.373 2025H2:n31/-0.223 2026H1:n72/-0.068 2026H2:n27/+0.242 | long:-0.032(n56) short:+0.103(n103) | Calmar 5.48 vs 4.60, MTM maxDD diff +0.1 pt, bootstrap maxDD diff median +0.6 [-0.9, +3.7] pt | own return +63.2 % vs +53.5 %, own trades/month 134.3 | (a) n (b) Y half-years with >= 5 affected 5 favourable 3 | compounded return > 0 in 5 of 5 half-years
      e2 extra: own win 55 % PF 1.12 | unaffected baseline trades n 3310 mean +0.054 SE 0.017 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 5, 'CPI': 1, 'NFP': 0} | e2 flattened with < 3 h of exposure (also removed from the own-portfolio by the entry skip): 1 of 6
e2       6      45   -0.389   +0.425  0.528 +0.8  1.000  |  3317  +0.054  +0.001    -11.6 %   4.70  | underpowered: no verdict
      e2 d by half-year (n/d) 2024H2:n0/+nan 2025H1:n1/+0.566 2025H2:n0/+nan 2026H1:n2/-1.182 2026H2:n3/+1.448 | long:+0.566(n1) short:+0.396(n5) | Calmar 4.70 vs 4.60, MTM maxDD diff +0.0 pt, bootstrap maxDD diff median +0.1 [-0.5, +0.9] pt | own return +54.6 % vs +53.5 %, own trades/month 138.7 | (a) n (b) Y half-years with >= 5 affected 0 favourable 0 | compounded return > 0 in 5 of 5 half-years
      e3 extra: own win 55 % PF 1.12 | unaffected baseline trades n 3157 mean +0.058 SE 0.017 | affected by type of the entry-window event (e2: of the nearest event to the entry, 0 where none) {'FOMC': 56, 'CPI': 43, 'NFP': 60}
e3     159       0   -0.055   +0.028  0.039 +0.7  1.000  |  3316  +0.053  +0.000    -12.1 %   4.57  | no evidence
      e3 d by half-year (n/d) 2024H2:n5/+0.513 2025H1:n24/+0.186 2025H2:n31/-0.112 2026H1:n72/-0.034 2026H2:n27/+0.121 | long:-0.016(n56) short:+0.051(n103) | Calmar 4.57 vs 4.60, MTM maxDD diff -0.5 pt, bootstrap maxDD diff median +0.3 [-0.9, +1.9] pt | own return +55.3 % vs +53.5 %, own trades/month 138.6 | (a) n (b) Y half-years with >= 5 affected 5 favourable 3 | compounded return > 0 in 4 of 5 half-years
D1 (descriptive, no verdict) TP1: mean R of baseline-taken trades  inside vs outside (n, mean R, SE; Welch diff inside - outside):
  entered [-2h,+3h]                  inside n   71 mean +0.009 SE 0.118 | outside n 3245 mean +0.054 | diff -0.045 (t -0.4)
  entered [-12h,+3h]                 inside n  159 mean -0.055 SE 0.078 | outside n 3157 mean +0.058 | diff -0.114 (t -1.4)
  open at an event bar               inside n  135 mean -0.169 SE 0.081 | outside n 3181 mean +0.062 | diff -0.231 (t -2.8)
  entered [-12h,+3h] FOMC            inside n   56 mean -0.067 SE 0.134 | outside n 3260 mean +0.055 | diff -0.122 (t -0.9)
  entered [-12h,+3h] CPI             inside n   43 mean -0.270 SE 0.149 | outside n 3273 mean +0.057 | diff -0.328 (t -2.2)
  entered [-12h,+3h] NFP             inside n   60 mean +0.110 SE 0.125 | outside n 3256 mean +0.052 | diff +0.058 (t +0.5)
```
### Holm over all 8 tests
```
Holm over ALL 8 tests (information only; verdicts use the 4-test family per baseline): CURRENT/e1a 1.000, CURRENT/e1b 1.000, CURRENT/e2 1.000, CURRENT/e3 1.000, TP1/e1a 1.000, TP1/e1b 1.000, TP1/e2 1.000, TP1/e3 1.000
```
### D2 (descriptive, no verdict): BTC 1H around events
```
D2 (descriptive, no verdict) BTC 1H around events: per type and relative bar r (event bar = 0): mean |close-open|/open in bp, mean range/ATR14, vs the same UTC hours on days with no event (control); n events
  FOMC r-2: |move|   31.4 bp (median  24.1) range/ATR 1.14 | control |move|   36.8 bp range/ATR 1.17 | n 26 (control bars 2162)
  FOMC r-1: |move|   38.2 bp (median  37.2) range/ATR 1.30 | control |move|   35.1 bp range/ATR 1.08 | n 26 (control bars 2162)
  FOMC r+0: |move|   80.3 bp (median  69.1) range/ATR 2.46 | control |move|   32.2 bp range/ATR nan | n 26 (control bars 2163)
  FOMC r+1: |move|   82.6 bp (median  55.1) range/ATR 1.98 | control |move|   31.1 bp range/ATR nan | n 26 (control bars 2164)
  FOMC r+2: |move|   53.8 bp (median  29.7) range/ATR 1.30 | control |move|   30.4 bp range/ATR nan | n 26 (control bars 2164)
  FOMC r+3: |move|   29.1 bp (median  25.3) range/ATR 0.91 | control |move|   31.4 bp range/ATR nan | n 26 (control bars 2164)
  FOMC r+4: |move|   25.8 bp (median  15.9) range/ATR 0.70 | control |move|   29.7 bp range/ATR nan | n 26 (control bars 2164)
  FOMC drift: release-bar move vs the next 3 bars (close of bar 0 to close of bar +3): continues in 54 % of 26 events, mean signed continuation +0.274 ATR (SE 0.316)
  CPI  r-2: |move|   20.5 bp (median  19.7) range/ATR 0.77 | control |move|   24.2 bp range/ATR 0.85 | n 38 (control bars 2162)
  CPI  r-1: |move|   23.5 bp (median  16.1) range/ATR 0.82 | control |move|   26.0 bp range/ATR 0.96 | n 38 (control bars 2162)
  CPI  r+0: |move|   67.5 bp (median  39.9) range/ATR 2.34 | control |move|   33.3 bp range/ATR 1.22 | n 38 (control bars 2162)
  CPI  r+1: |move|   76.5 bp (median  52.5) range/ATR 1.97 | control |move|   44.8 bp range/ATR 1.53 | n 38 (control bars 2162)
  CPI  r+2: |move|   73.3 bp (median  56.4) range/ATR 1.89 | control |move|   48.5 bp range/ATR 1.55 | n 38 (control bars 2162)
  CPI  r+3: |move|   49.8 bp (median  33.8) range/ATR 1.40 | control |move|   41.3 bp range/ATR 1.32 | n 38 (control bars 2162)
  CPI  r+4: |move|   52.7 bp (median  41.4) range/ATR 1.26 | control |move|   36.8 bp range/ATR 1.17 | n 38 (control bars 2162)
  CPI  drift: release-bar move vs the next 3 bars (close of bar 0 to close of bar +3): continues in 66 % of 38 events, mean signed continuation +0.548 ATR (SE 0.336)
  NFP  r-2: |move|   34.0 bp (median  16.5) range/ATR 0.87 | control |move|   24.2 bp range/ATR 0.85 | n 38 (control bars 2162)
  NFP  r-1: |move|   24.9 bp (median  18.4) range/ATR 0.82 | control |move|   26.0 bp range/ATR 0.96 | n 38 (control bars 2162)
  NFP  r+0: |move|   64.7 bp (median  44.6) range/ATR 1.96 | control |move|   33.3 bp range/ATR 1.22 | n 38 (control bars 2162)
  NFP  r+1: |move|   78.5 bp (median  62.7) range/ATR 1.78 | control |move|   44.8 bp range/ATR 1.53 | n 38 (control bars 2162)
  NFP  r+2: |move|   78.4 bp (median  57.2) range/ATR 2.01 | control |move|   48.5 bp range/ATR 1.55 | n 38 (control bars 2162)
  NFP  r+3: |move|   54.4 bp (median  37.7) range/ATR 1.37 | control |move|   41.3 bp range/ATR 1.32 | n 38 (control bars 2162)
  NFP  r+4: |move|   49.2 bp (median  34.3) range/ATR 1.19 | control |move|   36.8 bp range/ATR 1.17 | n 38 (control bars 2162)
  NFP  drift: release-bar move vs the next 3 bars (close of bar 0 to close of bar +3): continues in 34 % of 38 events, mean signed continuation -0.865 ATR (SE 0.350)
```
### Caveats (verbatim)
```
CAVEATS: ~120 events and few affected trades per half-year (wide intervals; a half-year pattern is weak evidence); normal approximation for p-values; events are clustered and regime dependent; the calendar carries no surprise information; scheduled releases only; early exits pay the extra 0.0004 taker side, plan legs no maker rebate; slippage at the release open is NOT modelled; MTM = real bar-close paths; the maxDD bootstrap is on the realised curve (7-day blocks, 2000 resamples, seed 20261117); BLS rows not machine-verified; a backtest.
```

## Reading (against the frozen criteria)
- Integrity: event file (sha256 OK, 121 study events), 1, 2, 2b, 3 (baselines reproduce RESULTS_T2_1), 3b, 3c (5632 checks, 0 differences) and EVENT COVERAGE (data to 2026-11-13, first release not in the file 2026-12-04): all OK.
- Test (a) - the affected trades - fails or is not testable for every rule; Holm p = 1.000 for all 8 tests:
  | rule | CURRENT n-aff, d, t | TP1 n-aff, d, t |
  |---|---|---|
  | e1a (-2h/+3h) | 44, -0.125, -0.6 | 71, -0.009, -0.1 |
  | e1b (-12h/+3h) | 100, -0.121, -0.9 | 159, +0.055, +0.7 |
  | e2 (flatten) | 11, -0.150, -0.4 (underpowered) | 6, +0.425, +0.8 (underpowered) |
  | e3 (half size) | 100, -0.061, -0.9 | 159, +0.028, +0.7 |
- Gate (b) (the own-portfolio re-run not worse) holds for every rule, but it only matters if (a) passes. No rule reaches IMPROVEMENT or RISK REDUCTION.
- e2: only 11 (CURRENT) and 6 (TP1) trades were flattened (by the type of the event nearest to their entry: CURRENT FOMC 11; TP1 FOMC 5, CPI 1); 49 / 45 taken trades lived through an event for which the coin had fewer than 6 prior same-type events ("no history").
- e1a/e1b/e3 on CURRENT have the unfavourable sign on the mean (skipped trades were not worse than the rest: affected mean R +0.125 / +0.121 vs +0.118 outside).

## Verdict
Exit/entry/size rules around macro events: **no evidence** (e1a, e1b, e3) and **underpowered: no verdict** (e2), under both baselines; Holm p = 1.000 everywhere. **Decision: no macro-event filter in the bot. E2 / B2 closed.**

## Descriptive findings - NOT TESTED, not a basis for any decision (no multiplicity correction, no pre-registered threshold)
- CPI entries in [-12h, +3h]: CURRENT mean R -0.333 vs +0.124 outside (diff -0.457, t -2.4, n 29); TP1 -0.270 vs +0.057 (diff -0.328, t -2.2, n 43). NFP entries in the same window have the OPPOSITE sign (CURRENT +0.470, diff +0.359, t +1.6, n 39; TP1 +0.110, diff +0.058, t +0.5, n 60); FOMC about zero (diff -0.010 t -0.0 / -0.122 t -0.9). One of nine type-by-plan looks; it would not survive a correction for them.
- BTC 1H move size at the release bar (r+0) is about 2.5x (FOMC 80.3 bp vs 32.2), 2.0x (CPI 67.5 vs 33.3) and 1.9x (NFP 64.7 vs 33.3) the control (same UTC hours on days without an event), stays high at r+1 / r+2 and has mostly faded by r+3 (FOMC 29.1 vs 31.4 bp; CPI 49.8 vs 41.3; NFP 54.4 vs 41.3). Pre-release bars (r-2, r-1) are not larger than the control.
- Drift after the release bar (close of bar 0 to close of bar +3): FOMC continues in 54 % of 26 events (+0.274 ATR, SE 0.316); CPI continues in 66 % of 38 (+0.548 ATR, SE 0.336, not significant); NFP REVERSES: continues in only 34 % of 38 events, mean signed continuation -0.865 ATR (SE 0.350, t about -2.5 uncorrected).
- Known display defect in the log, not edited: the D2 control "range/ATR" for FOMC r+0 .. r+4 prints nan (the control sample includes the first bars of the data, where ATR14 is not defined); the control |move| values are unaffected.

## Caveat on "open at an event bar" (D1)
CURRENT: trades open at an event bar average +0.615 R (n 184) vs +0.070 outside (diff +0.545, t +5.4); TP1: -0.169 (n 135) vs +0.062 (diff -0.231, t -2.8). This is NOT an event effect. Being still open at a given bar selects trades that have already survived and been held for hours: under CURRENT (targets at 2R / 3R) the long-held trades are mostly winners, while under TP1 (target at 1R) the trades still open after many hours are the ones that did not reach 1R, mostly losers. It is a hold-length selection, and the opposite signs under the two plans show it. It says nothing about the release itself and is not used anywhere.

## Parked ideas (ROADMAP, low priority, NOT now; each would need its own pre-registration)
1. A CPI-only no-entry window (the CPI [-12h, +3h] hint above), tested out-of-sample or on newly accumulating data (the current file has 38 CPI releases in the span, 29 / 43 affected trades).
2. An NFP post-release fade study (the -0.865 ATR reversal above), as a research question first (does it survive costs and a held-out period), not a bot feature.

## Caveats
As printed in the log (CAVEATS line above): about 120 events and few affected trades per half-year, clustered events, a calendar without surprise information, slippage at the release open not modelled; a backtest. The D1 and D2 sections are descriptive and unadjusted for the number of looks.
