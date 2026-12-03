# PREREG DRAFT - S7 futures-data features (S7a) and rules (S7b)

**STATUS: DRAFT v1 (2026-12-02, Lane B) for Ahmed's review. NOT FROZEN. Nothing here has been run. No number below is a result.**
Decided by Ahmed (2026-12-02): S7 is a walk-forward SCREEN + shadow (not shadow-only) IF L0 part two shows >= 24 months of per-coin `metrics` coverage before each fold for most tier-eligible coin-hours. Order: Gate 0 (PIT) -> Step 1 (S0L label) -> the paced downloader -> this study. Frozen only after Gate 0 and Step 1 are read, by dated commit; the diff goes to Ahmed first. Frame = DESIGN_STRATEGY_LAB sections 2, 7, 11, 13.0; shared rules = PREREG_DRAFT_P_SERIES section 0 (day-block SEs, Holm, stress column, refit-spread next to the SE).

## 1. Data (all from the public archive, checksummed; nothing from the live bot)
| Source | Fields used | Cadence | As-of rule |
|---|---|---|---|
| `futures/um/daily/metrics` | sum_open_interest, sum_open_interest_value, count_long_short_ratio (accounts), sum_toptrader_long_short_ratio (positions), count_toptrader_long_short_ratio, sum_taker_long_short_vol_ratio | 5 min | the latest row with create_time <= the CLOSE of the signal bar (hour t closes at t+1h); verify on a sample that create_time is the snapshot time and not the interval start |
| `futures/um/monthly/fundingRate` | last settled funding rate, settlements in the last 24 h | 8 h | settlements with time <= bar close |
| `premiumIndexKlines`, `markPriceKlines`, `indexPriceKlines` (1 h) | premium index, mark-index basis | 1 h | CLOSED bars only (the bar ending at or before the signal bar's close) |
| spot klines (have) | perp-vs-spot basis | 1 h | closed bars |
Coverage rule (decides screen vs shadow-only; Ahmed 2026-12-02): for each fold, the share of tier-eligible coin-hours (TRAIN window AND test block) with >= 12 months of `metrics` history before the fold start; **a fold is screened if that share is >= 50 %, else its S7 arms are shadow-only.** Printed per fold. First numbers (64-list, per half-year, from the L0 scan; to be recomputed per fold on the PIT universe): 2023H2 65 %, 2024H1 60 %, 2024H2 68 %, 2025H1 70 %, 2025H2 73 %, 2026H1 81 %, 2026H2 89 % - every half-year qualifies on the 64-list (the 24-month rule gave 4-51 % in the early halves).
Missing values: a coin-hour without data gets NaN (the model handles it); NO coin or hour is dropped (the PIT universe is unchanged, so S7 cannot win by shrinking it); a covered-only sub-analysis is report-only. Missingness is itself correlated with listing date: reported, and the "all-NaN group" ablation (A0 with the columns present but empty) is the control that shows whether the model uses missingness.

## 2. S7a - features added to the S0 model (max 3 groups, Ahmed's rule)
Base = S0L if Step 1 passes, else S0 (current label), on the PIT universe; same recipe, seed 7, thresholds from TRAIN predictions only, train_q95, purge >= 48 h.
 * **G-OI (positioning):** OI value change over 1 h / 6 h / 24 h (log), OI value / 24 h quote volume, cross-sectional rank of both within the hour.
 * **G-CROWD (crowding):** long/short account ratio, top-trader position ratio, taker buy/sell ratio (1 h and 24 h mean), each as level, change over 24 h and cross-sectional rank.
 * **G-FUND (funding and basis):** last settled funding, mean of the last 3 settlements, premium index (1 h and 24 h mean), mark-index basis, perp-vs-spot basis, funding dispersion across coins (market-level).
Arms: A0 control; A1 +G-OI; A2 +G-CROWD; A3 +G-FUND. (All three together = A4, REPORT-ONLY, not in the Holm family.) Raw levels are included only as ranks / changes / ratios; no absolute OI.

## 3. S7b - four pre-written rules (stand-alone, no model; each is its own arm, exits = CURRENT plan)
 * R1 crowded long fade: funding in its own top decile (rolling 90 d of the coin, known at the time) AND OI value up > x over 24 h AND last 24 h return > 0 -> short.
 * R2 crowded short squeeze: mirror (funding bottom decile, OI up, return < 0) -> long.
 * R3 OI flush reversal: OI value down > y % in 6 h together with a >= 2 ATR move, trade against the move.
 * R4 taker-imbalance continuation: taker ratio top decile for 3 consecutive hours AND rank score of the S0 model on the same side -> take with S0 (a filter on S0, not stand-alone).
x, y and the deciles are fixed in the frozen file from a small grid written there (no tuning on test folds). S7b is compared with S0 and with a matched-frequency random-entry baseline on the same hours.

## 4. Comparison, family, criteria
Primary tests: A1, A2, A3 vs A0 and R1-R4 vs the matched baseline, own-portfolio, paired same-hour, IMPROVEMENT rule (P-series 0.5): >= +0.02 R/trade, day-block t >= 2 and Holm p < 0.05 over THIS study's family (7 tests; its own family, separate from the P-series family and from Step 1), MTM maxDD at 0.35 % not worse by > 1 point, >= 4 of 5 half-years positive, long and short not negative. The refit-spread (8 shifted windows) is printed next to every SE: a difference smaller than the spread is "not distinguishable from refit noise". STRESS column as everywhere; deflated Sharpe with N from the ledger.
Holdout: the sealed final 120 days is touched ONCE per passing candidate, as in the Lab design. Passing candidates go to SHADOW (they never go live from this study); live use of any feature needs train/serve parity, below.

## 5. Train / serve parity (needed before any live use, not part of the verdict)
The live bot would read the same quantities from REST / its recorder: `openInterestHist` (about 30 days of history), the long/short ratio endpoints, `premiumIndex`. Before a pass can be shadowed: (i) a sample of >= 30 days x >= 10 coins comparing the archive value with the live-API value at the same timestamp (difference distribution, not just the mean); (ii) the live recorder (Lane A) writes the same fields at the bar close; (iii) a no-lookahead review of the as-of join (the reviewer reads the code, not the design). Features that fail parity are dropped from the shadow package.

## 6. Cost and tier
Trainer: the downloader (about 64+ coins x ~1100 daily files, paced, cached forever) + 4 walk-forwards + 8 stability windows each; est. ~1-2 h on the first run. LOW tier (research / trainer). A live feature = HIGH (entry selection input): flag default off, G2 fingerprints unchanged at defaults, safety review, Ahmed decides.

## 7. Open items before freezing
(decided: 12 months, 50 %) whether `create_time` in `metrics` is the snapshot time (sample check); funding history for coins listed after 2023-09; the exact x, y grid; L0 part two per-coin coverage numbers.
