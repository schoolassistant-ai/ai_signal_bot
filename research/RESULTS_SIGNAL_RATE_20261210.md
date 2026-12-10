# Signal-rate check 2026-12-10 (report only, approved by Ahmed; no server access)

Question: is the low live signal rate (3.1 % of coin-hours) a train/serve difference?

Method: the current champion scored on research-built frames (public spot candles, features.coin_features + cross-sectional features against the fixed 64 coins) for every coin and
hour of the live prediction log (first copy of each (symbol, hour); data of rm/B-review-pack-1210). Log 2026-10-30 09:00 to 2026-12-06 23:00.

## Row by row
- 37103 of 37103 logged rows scored.
- Signal rate on the same rows: live 3.064 % (long 0.879, short 2.186), research 3.059 % (long 0.873, short 2.186). Signal in one but not the other: 0.032 % of rows.
- Median score difference 0; correlation 0.998 (long), 0.999 (short).
- Differing rows are mostly the first day, when the log carries older thresholds (earlier models). From 10-30 21:00 (36206 rows): 2.80 % differ by more than 0.001, 0.74 % by
  more than 0.02; rate 3.09 % live vs 3.08 % research. The cause of that remainder was not checked.

**Reading: no train/serve difference in the signal rate.**

## Who is in the log
The scan universe admits a coin only in hours with 24 h spot quote volume >= 5 M$ (config.MIN_VOLUME_USD): about 43 coins an hour, 157 over the period. On the 64 reference coins
this filter (computed from candles) agrees with membership of the log on 95.4 % of coin-hours.
In the live window, champion on the 64 coins: >= 5 M$ any 3.18 % (long 1.12, short 2.06); below 5 M$ 7.32 % (long 0.72, short 6.60).
A rate over all 64 coins and all hours is therefore not comparable with the live rate.

## The champion's own earlier months (64 coins, >= 5 M$)
| month | any | long | short | note |
|---|---|---|---|---|
| 2026-07 | 5.78 % | 3.39 | 2.39 | in training data |
| 2026-08 | 18.15 % | 16.41 | 1.74 | in training data |
| 2026-09 | 10.90 % | 8.73 | 2.17 | in training data |
| 2026-10 | 10.99 % | 1.46 | 9.53 | in training data |
| 2026-11 | 3.78 % | 1.37 | 2.41 | out of sample |
| 2026-12 (1-6) | 1.19 % | 0.23 | 0.96 | out of sample |

The champion was trained on 2026-10-30, so July-October are in-sample and cannot serve as the reference for November-December.

## What this does not show
- Why November-December are low: market conditions and a model scoring outside its training period are not separated by this check.
- Whether the 7.8-14.7 % of the walk-forward folds is high or low for these months: the folds are other periods and other models. The thresholds come from in-sample predictions
  (reviewer point), which belongs to the threshold-calibration arm of the robustness draft.
