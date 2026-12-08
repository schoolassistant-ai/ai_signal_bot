# PREREG DRAFT - R-model v3: the v2 market-direction model + market-level futures data (funding, premium, open interest) from the public archive

**STATUS: v1 FROZEN 2026-12-08 (Ahmed's answers of 2026-12-08 to section 7, recorded below; first item of the research brain queue, family F-MKT). Nothing has been downloaded beyond a 26-file probe and nothing has been run. No number below is a result except those quoted from RESULTS files. Changes after this commit only by a dated addendum.**
Frame: R-model v2 (research/PREREG_DRAFT_R_MODEL_REGIME.md v2 FROZEN 2026-12-06) failed its skill gate: Stage F-R NOT PASSED (AUC 0.5247, t +1.34; best baseline S0 stance 0.5267; RESULTS_RMODEL_PIT.md). v3 is a NEW TRIAL (ledger, counted): it is allowed under the no-near-duplicate rule only because it adds a new data source (RESEARCH_AUTOPILOT section 4). Why these series: NOTE_FUTREC_SERIES section 2 (market-level crowding / leverage is where funding, premium and OI fit the "edge is market timing" decomposition).
Everything that is not listed as changed below is v2 section 9 unchanged: target M48, PIT tier universe, the S0 folds and 48 h purge, the hourly table of market-level S0 columns, LightGBM small binary (num_leaves 7, min_data_in_leaf 200, 150 rounds, lr 0.03, feature_fraction 0.7), q out of sample only, R1 / R2 arms, verdict families, stress 0.03 R, 7-day block bootstrap (2000, seed 20261205), report-only blocks.

## 1. What changes vs v2 (the only differences)
1. **Control F0x** (PIT + E1-E3 exclusion, the standing research control since 2026-12-07) instead of F0.
2. **One added feature group G-FUT** (8 market-level columns, below), appended to v2's market-level columns. Nothing else is added or removed.
3. **One added baseline in F-R2: (iv) v2's own q** (the same v2 model refit in the same window and seed on the same hours). v3 must beat the best of (i)-(iv), so the gate tests exactly "the futures group adds something".
4. Seeds: the standing rule (>= 3 seeds x 8 windows): seeds 7 / 11 / 13 in ALL 8 windows for Stage F-R; verdict on seed 7, seeds 11 / 13 must have the same sign of (AUC - best baseline) (as the exit prereg 9.4).

## 2. G-FUT: the added columns (all as of the CLOSE of hour h; no level that is not comparable across time)
Coins: the PIT tier coins at hour h (vol24 >= the S0 tier) that have a USD-M perpetual (the 1000x mapping of L0b applied); a coin enters a cross-sectional statistic only if its series has a value at or before h's close within the staleness limit (funding 9 h, premium 2 h, metrics 1 h). An hour with fewer than 10 contributing coins gets NaN for that column (LightGBM handles NaN).
| Column | Definition | Archive source |
|---|---|---|
| f_fund_mean | median over the coins of the last SETTLED funding rate (calc_time <= close of h), annualised by its interval | monthly `fundingRate` |
| f_fund_disp | inter-quartile range of the same | monthly `fundingRate` |
| f_fund_chg72 | f_fund_mean(h) - f_fund_mean(h - 72) | derived |
| f_prem_mean24 | median over the coins of the 24 h mean of the hourly premium-index close (bars with close_time <= close of h) | monthly + daily `premiumIndexKlines` 1h |
| f_prem_btc24 | the same for BTCUSDT alone | same |
| f_oi_chg24 | log change over 24 h of (BTC + ETH) summed open-interest VALUE (5-min rows with create_time <= close of h; the last row per hour) | daily `metrics` |
| f_oi_chg168 | the same over 168 h | daily `metrics` |
| f_taker_btc24 | 24 h mean of BTC's taker long/short volume ratio (log) | daily `metrics` |
Scope choice (cost, section 5): funding and premium for every futures-listed PIT member; `metrics` (OI, taker) for BTC and ETH only. An aggregate OI over the tier would need ~1 347 daily files per coin; that is a later idea (counted separately) if v3 shows skill.

## 3. Integrity (R-0 of v2 plus)
* **R-0e as-of join:** a unit test on synthetic series proves every G-FUT value at h uses only rows with time <= close of h (funding calc_time, premium close_time, metrics create_time); and a runtime check: for 200 random hours the column recomputed from the raw rows equals the stored value.
* **R-0f coverage:** per half-year, the share of out-of-sample hours where each G-FUT column is not NaN and the median number of contributing coins; a column with < 80 % coverage in the OUT-OF-SAMPLE hours of any half-year is printed as a warning (not a STOP); the gate is read regardless.
* **R-0g archive integrity:** every downloaded zip matches its published `.CHECKSUM` (sha256); a mismatch = the file is refetched once, then the job STOPS (NEEDS DECISION).
* R-0a..d unchanged (folds, target, three shuffled-target refits with tolerance max(0.08, 3 x block SE), market-level columns constant within the hour).

## 4. Gate and verdicts
* **Stage F-R** exactly as v2: F-R1 AUC >= 0.53 with block t >= 2 and AUC > 0.5 in >= 4 of 5 half-years; F-R2 AUC above the BEST of the baselines (i) prior, (ii) btc_d_ema200, (iii) S0 stance, **(iv) v2's q** by >= 0.01 with paired block t >= 1.65; seeds 11 / 13 same sign. Fail = STOP (NEEDS DECISION), the arms print NOT READ.
* **Stage T** (only if F-R passes): R1 filter and R2 size input exactly as v2 section 9, vs F0x; Holm over {R1 IMPROVEMENT, R2 RISK REDUCTION, R2 IMPROVEMENT} per stress arm; criterion 8 (>= 6 of 8 windows), stressed lb95, refit-noise rule 13.0a.
* Report only: the gain share of the G-FUT columns, AUC with G-FUT alone (no v2 columns), the v3 - v2 AUC per half-year.
* Ledger: v3 counts 2 trials (F-R1, F-R2) plus the 3 Stage-T tests if read.

## 5. Data, download and run cost (measured 2026-12-08 from the public listing; laptop timing)
* Sizes from the S3 listing, 2023-04 .. now, per coin: fundingRate 44 monthly files 0.04 MB; premiumIndexKlines 1h 44 monthly files 0.72 MB (+ ~30 daily files for the last month); metrics 1 347 daily files ~16 MB (BTC, ETH, SOL, DOGE measured: 15.7-16.3 MB).
* v3 scope: funding + premium for ~180 futures-listed PIT members = ~180 x (44 + 44 + ~31) ~ **21 000 files, ~140 MB**; metrics for BTC + ETH = **2 700 files, ~32 MB**. Total **~24 000 files, ~175 MB** (the volume has 41.5 GB free; the spot cache already holds 23 486 archive files).
* Can the trainer download it: YES in principle - the trainer already fetches data.binance.vision zips every run (spot klines, `futures_data.py`), same host and checksum scheme; the futures paths `data/futures/um/{monthly,daily}/...` were downloaded and checksum-verified in the probe (26 / 26 OK; columns: metrics `create_time, sum_open_interest, sum_open_interest_value, ..., sum_taker_long_short_vol_ratio` 288 rows per day; fundingRate `calc_time, funding_interval_hours, last_funding_rate`; premium 1h klines). Not yet measured ON the trainer: its download rate.
* Download time: the laptop got 1.0 file/s (1 worker) and 1.8 files/s (4 workers) -> ~3.7 h for 24 000 files at laptop speed. The trainer is in a data centre (expected several times faster, NOT measured). A separate **download-only job** first (`MONTHLY_FUTARCHIVE_FETCH=true`, report only, 4 workers, resumable, cached in DATA_DIR/futarchive, time limit `MONTHLY_FUTARCHIVE_HOURS`, default 4 h; code futarchive.py on rm/B-brain-v1), which prints its measured files/s; the study run only reads the cache. The daily premium fallback is used only for the last ~45 days before the end (older missing monthly files = the contract was not listed yet). Monthly top-up afterwards: ~200 coins x ~32 files ~ 6 400 files.
* Study run time: v2's stage took 8 873 s with the thread over-subscription; with pinned threads (5cc7089, proven by lab4: refit 70 s / window) the R-model is 8 windows x 3 seeds x 2 models (v3 + the v2 baseline) of ~17 500 small rows; estimate **~45-75 min** for the stage incl. the S0 walk-forward per window (lab4: ~80-110 s per window), plus ~6 min fetch from the cache and the G-FUT build (< 5 min). MAX_RSS_MB 5300 (v2 peaked at 3 411 MB).

## 6. Order and tier
LOW (trainer / research only; nothing reaches the bot). Build on an rm/B branch, flags default off: (1) `futarchive.py` downloader + cache + checksum + as-of readers + tests; (2) G-FUT builder and R-0e/f/g; (3) the v3 stage reusing rmodel_research. Fetch job, then the report-only study job. A pass = a SCREEN; shadow first (and live parity needs >= 30 days of futrec: earliest ~2027-01-06); any live use is HIGH and Ahmed's decision.

## 7. Open points for Ahmed
1. Baseline (iv) = v2's q in F-R2 (v3 must beat v2 itself, not only the cheap baselines) - OK?
2. OI scope: BTC + ETH only (cheap: 2 700 files) in v3; a tier-wide OI aggregate (~40-190 coins x 1 347 files) only as a later, separate idea - OK?
3. The fetch-only job first (one Railway run, measures the trainer's download rate, ~1-4 h, report only) - OK, and may it run outside the 4-20 day autopilot window since it is a one-time data job?
4. Seeds 7 / 11 / 13 in all 8 windows for Stage F-R (the standing rule; the gate verdict on seed 7, 11 / 13 same sign) - OK?

## Ahmed's answers 2026-12-08 (section 7) - FROZEN v1
1. Baseline (iv): YES - v3 must beat v2's own prediction AND S0's own stance (and the other baselines): F-R2 = AUC above the BEST of (i)-(iv) by >= 0.01 with paired block t >= 1.65.
2. OI scope: BTC + ETH only for now (f_oi_chg24, f_oi_chg168, f_taker_btc24); a tier-wide OI aggregate only as a later, separate, counted idea.
3. Download-only job first: YES (`MONTHLY_FUTARCHIVE_FETCH=true`, report only); the study run comes after it and reads the cache.
4. Seeds 7 / 11 / 13 across all 8 windows for Stage F-R; verdict on seed 7, seeds 11 / 13 must have the same sign of (AUC - best baseline).
Frozen by this dated commit; the build (G-FUT builder, R-0e/f/g, the v3 stage) follows on an rm/B branch with the flag default off.

