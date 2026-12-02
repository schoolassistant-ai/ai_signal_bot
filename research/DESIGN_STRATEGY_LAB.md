# Strategy Lab - DESIGN NOTE   (2026-12-01, Lane B, NO CODE, for Ahmed's review)

**Status: paper only.** Nothing here has been run, built or pushed. Nothing touches the trainer or the bot before 2026-12-02 06:00 UTC (the monthly run). Every data-availability statement in section 7 is from memory of the archive layout and is marked "verify": the first job after 12-02 is a read-only listing probe (section 9, step L0) that turns each "verify" into a fact.

Scope: research/trainer only (LOW tier). Any live use of anything the Lab finds is HIGH tier (entry, sizing, exits): behind a flag that defaults off, G2 fingerprints unchanged at defaults, safety review, Ahmed decides. The Lab never changes the SL rule, RISK_PCT, MAX_OPEN_LIVE, leverage, loss limits or the equity stop.

## 0. Why a Lab and not one study at a time
Today every idea (B1-B3, T1.7r, the P-series) is a separate pre-registration with its own run and its own Holm family. That is correct but slow, and it has two weaknesses: (a) the number of ideas we have looked at is not counted anywhere, so the effective multiple-testing burden is unknown; (b) the data has been used for exploration (RESULTS_SPOT_DECISIONS.md), so a pass on the walk-forward is a screen, not proof (PREREG_DRAFT_P_SERIES 0.3). The Lab fixes both: one library of parameterised families, ONE trial ledger that counts every configuration ever evaluated, a holdout that is sealed, and a forward (shadow) stage that is the real test. It reuses the existing machinery (walk-forward recipe of train.py, `exit_research.portfolio`, the cost model, day-block SEs, Holm, the STRESS column) instead of replacing it.

Non-goals: no automatic going live; no generated code running in the bot; no change of the P-series or batch-1 plan (they run first, section 9).

## 1. The strategy library (parameterised families)
A strategy = (family, parameter point). The library is a registry file (`research/lab/families.py` later, a table here): each family has a fixed parameter box and a fixed grid (at most 6-12 points), written down BEFORE any evaluation. A point outside the box needs Ahmed (new family or box change = new pre-registration).

| ID | Family | What it is | Parameters (box) | New data / infra needed | Live cost if it wins |
|---|---|---|---|---|---|
| S0 | CURRENT (control) | the live setup: xs1/fut1 signals, train_q95 threshold, exit CURRENT, cap 5, c2 off, risk 0.35 % | none (frozen) | none | none |
| S1 | Market-neutral long/short | rank coins per hour by the model's cross-sectional score, long top K / short bottom K, balanced exposure (this is T1.7r; the Lab takes its R0/R1 result as S1's first evaluation, not a second implementation) | K in {1,2}; absolute gate q in {q90,q95}; mode A independent legs / B paired book | pair accounting only for B (Lane A, after a pass) | HIGH (entry selection, accounting) |
| S2 | Regime filter / regime-scaled size | trade only in (or scale size by) a regime variable known at the close of hour t: BTC trend (btc_d_ema200), breadth (xs_breadth_ema200), BTC realised vol tercile, funding-dispersion (needs S7 data) | regime variable (4) x mode {filter, scale in {0.5,1}} ; thresholds fixed from TRAIN data per fold, never tuned on test | none for price regimes | HIGH (sizing); scale <= 1 only, so risk never exceeds today's |
| S3 | Model-flip / BTC-shock exit | close early when the model's opposite-side score for the coin exceeds a threshold, or when BTC moves > m ATR against the position within an hour | flip threshold {q90, q95 of train opposite scores}; shock m {2,3} BTC-ATR; mode {close all, close half} | needs the model re-scored on open positions per hour (sim has it); 1 m bars for the shock timing | HIGH (closes); the SL is untouched, exits are additive |
| S4 | Limit entry | enter on a resting limit at close(t) - d x ATR (long) instead of market at open(t+1); skipped if not filled within W bars | d {0.1,0.25} ATR; W {1,2} bars | **1 m klines (or aggTrades) for the fill model**; 1 h bars cannot say whether a limit filled and are optimistic. Fill rule = traded THROUGH the price by one tick, not touched; unfilled trades are counted as missed, never dropped (adverse selection is the whole risk of this family) | HIGH (entry); needs the live order path for limits (Lane A, large) |
| S5 | Horizons 24 h / 72 h | same signals with labels, max hold and TP/SL geometry for H = 24 and 72 h instead of 48 | H {24, 72}; TP plan {TP1, CURRENT-scaled} | relabel + refit (trainer cost ~ a B1 run each) | HIGH (exits, time stop) |
| S6 | Mean reversion | fade extremes: long after an oversold flush, short after a blow-off, own model with its own label; the live momentum model is NOT reused | lookback {6, 24 h}; z threshold {2, 3}; exit at mean or time stop 24 h | none (price features); S7 columns optional | HIGH |
| S7 | Futures-data strategies | features from funding, open interest, long/short ratios, taker buy/sell ratio, basis (mark vs index, perp vs spot), liquidations: as extra features of S0's model (S7a) and as stand-alone rule strategies (S7b: e.g. fade crowded funding + OI spike) | S7a: feature groups added one group at a time (max 3 groups); S7b: 4 pre-written rules | **section 7**; the history length bounds what the walk-forward can say | HIGH if features enter the live model (train/serve parity: the live bot must have the same value at the same time; see section 7 "must be recorded") |
| S8 | Confidence / drawdown sizing | size = f(model confidence rank within the hour) and/or a drawdown throttle (size x 0.5 after the book is down x R from its peak) | confidence tiers {2,3}; sizes in {0.5, 1.0} x base (never above base); throttle depth {5R, 8R}, recovery rule fixed | none | HIGH (sizing); capped at today's risk by construction |
| S9 | Separate long / short targets | the L and S models already exist; S9 gives each side its own label (own TP/SL geometry or own horizon), threshold and gate instead of one shared recipe | per side: SL ATR mult {1.5, 2}, TP plan {TP1, TP2}, q {q90,q95} | none | HIGH (entry + exits) |

Rules that apply to every family
* One change per candidate versus its parent. Combinations (S2 + S8 ...) are separate later candidates that count as new trials and must beat both parents.
* Every candidate states its own R definition (1R = the entry-to-SL distance as live) so R is comparable across families.
* Limits on strength: sizes never above the live base; exits are additive to the SL; entry changes never remove the SL; nothing in the sim may assume an SL that the live path cannot place.
* The families are ordered by cost: S2, S8, S9, S5, S6 need no new data; S1 is already designed; S3, S4 need 1 m bars; S7 needs the futures-data work. Build order in section 9.

## 2. Evaluation protocol (the monthly automated run)
Runs as a new `JOB_MODE=lab` on the trainer, report-only, after the monthly publish has finished (never inside the publish path; wrapped like EXIT_PLAN_STATS so a failure cannot touch publish / marker / exit).

### 2.1 Data split and the LOCKED holdout
* **Search window** = everything before the holdout start. **Locked holdout** = the most recent fixed block, sealed by date: proposal = the final 120 days that exist when the Lab is frozen (about 2026-12 for the first version; to be fixed in the Lab pre-registration with the date and the data hash). Its start date and a sha256 of the input rows are written in the trial ledger and never move.
* The search code path physically cannot read the holdout: the loader takes `end_ms = holdout_start`; the holdout evaluator is a separate function that only the gate step calls, with a logged call counter (a look budget: ONE look per candidate, ever; a second look on the same candidate is refused and logged).
* A holdout look that decides something (a pass or a fail) burns the block for that family of decisions: after a promotion decision the burned block joins the search window and a NEW holdout is carved from the time since (the forward shadow data is the real holdout; the sealed block is only a cheap pre-filter in front of it). Re-using a burned block is not allowed to justify a promotion.
* Honest limit stated up front: the spot history was already explored by us, so the pre-freeze holdout is not virgin for S0-type ideas. That is why a pass here is a SCREEN and the shadow tournament (section 3) on data after the freeze is the verdict, exactly as in P-series 0.3.

### 2.2 Walk-forward
Same protocol as T1.1d / P-series 0.1: quarterly folds, 365 d minimum train, purge >= max(48 h, H), thresholds from TRAIN predictions only, tier vol24 >= 5M$ (spot line) / >= 10M$ (futures line), cap 5, one position per coin, per-coin costs, label cost 0.0008 per side, risk 0.25 / 0.35 / 0.5 %. Every candidate is evaluated own-portfolio (an arm that changes entries changes who is taken) and paired with S0 on the same hours. The no-lookahead reviewer checks every new label and feature before the first run.

### 2.3 Multiple-testing correction
* **Trial ledger** (`research/lab/ledger.csv`, append-only, committed): one row per evaluated configuration: id, family, parameters, date, who proposed it (Ahmed, Lane B, idea-generator), search-window result, holdout look yes/no. A candidate is written to the ledger BEFORE it is evaluated; an idea that is dropped after a peek still counts. N_trials = rows in the ledger (all families, all time) - this is the number the correction uses, and it is printed in every report.
* **Primary gate: Holm**, alpha 0.05, over the candidates evaluated in the same monthly batch AND the carry-over of the P-series family (the P-series Holm family of 6 stays as frozen; Lab batches are their own families, fixed in the batch's pre-registration before the run). Test = paired day-block t of the mean-R difference versus S0 (clustered by signal day; the SE rule of P-series 0.4; raw tool SEs are not used).
* **Reported complement: deflated Sharpe ratio** (Bailey / Lopez de Prado) of the daily-R series per candidate with N = N_trials from the ledger and the sample's skew / kurtosis; reported next to Holm, not a replacement. A candidate needs Holm p < 0.05 AND DSR > 0.95-ish probability of a positive true Sharpe (cut-off fixed in the pre-registration) to go on; if they disagree the candidate is labelled "split verdict" and does NOT proceed without Ahmed.
* A candidate that cannot be tested on its own because of a low trade count (< 150 trades and < 20 signal days, the Stage-2 rule of the P-series) is "underpowered", not "failed".

### 2.4 Verdict families (reuse the B-series ones)
IMPROVEMENT (>= +0.02 R/trade versus S0, Holm p < 0.05, MTM maxDD at 0.35 % not worse by more than 1 point, >= 4 of 5 half-years positive, long and short not negative), RISK REDUCTION (maxDD better by >= 2 pt, mean R not worse by > 0.01), NON-INFERIORITY (P-series 0.6, for simplifications), DIVERSIFIER (combined S0 + candidate book has a better Calmar than S0 alone at the same total risk; judged on the daily-R correlation and the blend, section 3).

### 2.5 Stress cost column (every row, every verdict)
Each result row is printed twice: base costs and STRESS = the existing `MONTHLY_STOP_SLIP_R=0.03` extra on every stop leg PLUS (new, Lab only) doubled taker fee and slippage, funding charged by holding time and side (T1.5 piece, archive funding), and for S4 the strict fill rule. A verdict that changes under stress is "fragile" and does not proceed. S4, S3 and any high-turnover candidate additionally print the break-even cost in bps (the cost at which mean R hits 0): a candidate whose break-even is under 1.5x the base cost fails by definition.

### 2.6 What a monthly report contains
Per candidate: ledger id, n, trades/month, mean R (day-block SE), win %, PF, return and MTM maxDD at three risks, half-year and long/short split, STRESS column, Holm p and adjusted p, DSR, N_trials, correlation with S0, verdict, and the holdout line only for candidates that reached the gate (otherwise "sealed"). Sent through the package send that now exists; the full table in the package.

## 3. Shadow tournament (forward evidence)
* **What a shadow strategy is.** A candidate that passed section 2 (screen) runs on live data without orders: each hour the trainer-side shadow job (or later a Lane A hook; first version trainer only) reads the closed candles the bot already caches, produces that strategy's signals with its frozen parameters and model package, and simulates the trades with the SAME simulator as the walk-forward (the replay check in section 6 certifies how close that simulator is to live). S0 is always in the tournament as the reference, computed the same way, so S0-in-shadow vs S0-live is a permanent calibration.
* **Cap:** at most 3 shadow strategies at a time (T1.7 rule: max 3 variants); a 4th waits or displaces the worst after Ahmed's OK.
* **Freeze:** parameters, model hash and code commit are frozen at entry; anything that changes restarts the strategy's clock.
* **Leaderboard (automatic, weekly + in the monthly report), per strategy:** n trades and signal days, mean R with day-block SE, cumulative R, MTM maxDD and Calmar (at 0.35 %), win %, trades/month, **daily-R correlation with S0**, and the blend line: Calmar and maxDD of the 50/50 risk-split book S0 + strategy versus S0 alone (the diversification value), the STRESS column, days since entry, status (collecting / eligible / underpowered / stopped). Ranking key: a lower-confidence bound (mean R - 1.64 x SE) among eligible strategies, so a lucky short run does not top the board; the blend Calmar is the tie-breaker. The board never shows a strategy as a "winner" before the Stage-2 numbers (>= 150 trades AND >= 20 signal days, both).
* **Stop rules (automatic, report-only):** a shadow strategy is marked stopped if its MTM drawdown exceeds a pre-set limit (twice its walk-forward maxDD) or its lower bound falls below -0.05 R after the eligibility numbers; marking stopped changes nothing live.
* Storage: `research/lab/shadow/<id>/trades.csv` on the trainer volume, backed up like the other trainer state; the leaderboard is derived, never edited by hand.

## 4. Monthly idea-generator step
* **What it is.** A scheduled Claude session (the existing scheduled-session machinery, one run per month AFTER the evaluation report is published) that reads the aggregated Lab reports and writes `research/lab/PROPOSALS_YYYYMM.md`. It writes text only: parameter points inside the existing families' boxes, plus (rarely) a new-family sketch for Ahmed.
* **What it may read:** the previous monthly report, the leaderboard, the ledger, the family table. **It may NOT read** any holdout result, raw holdout rows, or per-trade outcomes of the sealed block. Proposals are therefore made blind to the holdout.
* **Budget:** at most 6 new configurations per month, each with: family, exact parameters, one-paragraph rationale (what mechanism, why it should survive costs), the expected failure mode, the data it needs, and the cost estimate. Proposals are appended to the ledger as trials the moment they are written, whether they are ever run.
* **Pipeline:** proposal (Claude) -> Ahmed skims and strikes any he does not want (30 s) -> pre-registration frozen as a dated commit (the batch's PREREG file; Lane B writes it) -> section 2 evaluation in the next monthly run -> gate -> shadow -> Ahmed.
* **Hard rules:** no generated code is executed by the bot or the trainer without a human-reviewed commit; the generator cannot edit `families.py`, config, or any bot file; a proposal that needs new code goes through the normal branch -> G1 (+ G2 on GitHub if HIGH) -> Lane A merge path like any other change; a new family or a box change is a decision for Ahmed, not a proposal that runs.
* Risk named: an LLM generator is a very efficient trial generator. The ledger and the 6/month cap exist for that reason: its cost is paid in Holm / DSR, not hidden.

## 5. Monthly allocator recommendation
* **Output (report only):** a one-page table "recommended split of the existing risk budget", computed after each monthly run from the shadow leaderboard and the walk-forward correlations. Ahmed approves or ignores; nothing applies automatically.
* **Eligible strategies:** passed the gate, reached the Stage-2 numbers in shadow, not stopped, not fragile under stress. S0 is always eligible.
* **Method (deliberately simple):** weights proportional to a shrunk mean-R / vol estimate of each eligible strategy's daily-R, risk-parity style, with: S0 floor (e.g. >= 50 % until Ahmed says otherwise), per-strategy cap (<= 30 %), a minimum weight step of 10 pts, shrinkage towards equal weights because the samples are short, and a correlation penalty (a strategy that is 0.8 correlated with S0 adds nothing). The method is fixed in the Lab pre-registration; the allocator does not tune itself.
* **The total is the live RISK_PCT, never above it.** The allocator splits the existing budget; raising total risk is a separate decision of Ahmed's and is not in the allocator's output space. MAX_OPEN_LIVE and the equity stop stay as set (they would bind across all strategies together).
* **Applying a recommendation** is a HIGH-tier change (per-strategy sizing / multi-strategy accounting in the bot): its own design, flag default off, safety review, and a decision from Ahmed per month's recommendation. Until that machinery exists the allocator output is information only, and the shadow tournament is the entire Lab output.

## 6. Simulator-replay check (report only, AFTER 12-02)
**Question:** how close is the simulator that every study and the shadow tournament use to what the live bot actually did? If the gap is large, every R in every report is shifted; if it is small and explained, the shadow results are trustworthy.
* **Window:** the last 3 weeks of live signals (about 2026-11-10 to 2026-12-01; exact dates fixed when the journal is read). Run only after the 12-02 monthly run has finished and been read; trainer untouched before that. It is a local script on the laptop (G1-sized memory), not a trainer job.
* **Inputs:** the live journal: signals as logged (predictions.csv with the model's scores and thresholds at the time), the trades table with real fills and closes, the bot's own candle cache for those hours (or the archive 1 h klines for the same hours, with the difference reported). **Data need:** the newest local backup tarball in memory is from 11-19, so a current journal export (Telegram backup or Railway volume) is required from Ahmed; I will not guess the dates or touch live.
* **Step 1 - signal match:** replay the signal generator on the same candles with the champion at the time; compare the signal list with the logged one (set difference by hour, coin, side; score deltas). Mismatches here mean feature / data skew, not exit logic.
* **Step 2 - trade match:** from the logged signals (not the replayed ones, to isolate the exit logic) run `exit_research.portfolio` with the live rules (CURRENT plan, cap 5, c2 setting at the time, risk at the time, min-notional / quantity rules the P8 snapshot describes) and match each simulated trade to its live trade by (coin, side, entry hour).
* **Report, per matched trade and in aggregate:** entry price diff (bps), SL distance diff, exit reason agreement, exit time diff, realised R diff = live R - sim R, with mean and day-block SE; the decomposition of the gap into entry slippage, fees, funding, partial fills / min-notional skips, bot-event exits (panic, CLOSE_LIVE_COMMAND, finalize), and unexplained residual; counts of live trades the sim never takes and sim trades the live never took (and why: cap, risk block, exchange rule).
* **Verdict language:** descriptive only. With about 3 weeks the trade count will be small (tens), so the check can reveal systematic offsets (e.g. every live stop costs 0.03 R more than the sim) but cannot certify equivalence; the SE is printed next to every number. The measured offsets feed the Lab's STRESS column calibration (section 2.5) and are the first entry of the sim-vs-live calibration table that S0-in-shadow keeps updating afterwards.
* **Safety:** read-only on every live artifact; the script has no network write path and no secrets; output is a markdown report in `research/` (RESULTS_SIM_REPLAY.md), not a push to anything Lane A merges before Ahmed says.

## 7. Futures data: what can be downloaded, what must be recorded live
**Verify first (step L0):** the layout below is from memory of data.binance.vision; the listing probe (read-only, the S3 listing already used by `futures_data.py`, paced, no fapi weight) must confirm for each dataset: first available month per symbol, whether delisted symbols are kept, whether the newest days exist, and the file schema. I mark each line "verify" until then.

**Downloadable history (USD-M perpetuals, `data/futures/um/{monthly,daily}/`, checksummed like the klines we already use):**
| Dataset | Use in the Lab | Granularity / history (verify) | Note |
|---|---|---|---|
| klines 1h (have it) | everything | from listing, delisted kept | already the base of all studies |
| klines 1m, 5m | S3 (shock timing), S4 (fill model), replay check | same range, much larger (60x 1h) | store only for the 64-coin list + only the windows needed; size budget decided in L0 |
| markPriceKlines, indexPriceKlines | basis (mark vs index), correct liquidation / SL trigger price (Binance triggers on mark or last depending on setting) | 1h+ | verify which price the live SL uses before relying |
| premiumIndexKlines | funding premium path, S7 | 1h+ | |
| fundingRate (monthly) | funding cost in every stress column (T1.5 already designed on it), S7 | 8 h settlements, from each contract's listing | monthly only; the newest weeks are missing (no REST by design in the trainer) |
| metrics (daily) | S7: sum open interest and OI value, long/short account ratio, top-trader long/short ratios (accounts and positions), taker buy/sell volume ratio | 5-minute rows; I believe from about 2021 onward for the majors, shorter for new coins, daily files only (verify the start date and whether files exist for every symbol) | this is the main candidate to replace live recording of OI / LS ratios for the PAST; the REST history endpoints (`openInterestHist`, ratio endpoints) only reach back about 30 days, which is why they are not a history source |
| bookDepth (daily) | S4 (queue / depth at touch), slippage model | percent-depth snapshots, I believe from about 2023-01 (verify) | partial history only |
| aggTrades / trades (daily, monthly) | exact fill simulation for S4; slippage studies | tick level, very large | only for narrow windows (the replay check, S4 validation), not as a standing store |
| liquidationSnapshot | S7 liquidation features | I believe the archive is sparse / stops early (verify; I would not rely on it) | the live stream is the source |
| bookTicker | spread | I believe limited or discontinued for UM (verify) | |
| spot klines (`data/spot/`) | perp-vs-spot basis, the spot line | 1h+ | already used by the spot line |

**Must be recorded live from now on (no reliable history, or history too short to train on; the clock starts the day recording starts):**
1. **Open interest and long/short / taker ratios per coin per hour** if the L0 probe shows the `metrics` archive is incomplete for our 64 coins, or has a lag of days (the bot already reads latest OI and LS ratio via `binance.py` for some purpose; the Lab needs a hourly time series saved, not a point read). Rule: one fixed-cost hourly row per coin, written by the same cycle that already has the weight budget, plus a daily compare against the archive file once it appears (the same pattern as the futfeed daily audit), so the live recorder is validated and the archive fills the old part.
2. **Funding rate at each settlement and the live predicted funding (premiumIndex lastFundingRate), per coin per hour**: the archive has realised settlements, not what the bot saw at signal time (train/serve parity for S7: the model must be trained on what the bot can read live).
3. **Liquidations**: already recorded (`liquidations_hourly.csv`, websocket). Keep it; check its coverage gaps (the stream gaps are the issue, there is a health line) before any S7 model uses it. History before the recording start does not exist.
4. **Order-book top-of-book spread and depth at signal time** (and at each live entry / exit): none of the archives gives what OUR order saw. Needed for the S4 fill model, the slippage calibration of the STRESS column and the replay check. Cheapest version: log spread and depth of the 64 coins hourly at :00 (one batched call), and per-trade the book at the order time.
5. **Our own fills vs the signal price**: the journal has it; the Lab only needs it kept in a clean table (signal price, order price, fill price, fees, time) - the calibration source for the simulator.
6. **Exchange rule snapshot** (minNotional, stepSize, tick size, max leverage per coin): the P8 snapshot idea; keep dated snapshots monthly because rules change and history of them is not published.
7. **Predicted-score history of every shadow strategy and of S0**: the Lab's own outputs, the forward holdout. Stored as in section 3.

Consequences for the walk-forward: S7 strategies that depend on (1)-(4) can only be trained on the length of history that exists (archive part, if L0 confirms, then the recorded part) and are reported with that length; with less than ~12 months of aligned data S7 stays in SHADOW-ONLY (forward evidence), not screened by a walk-forward.

## 8. Risks and honest limits
* **The trial count is the real enemy.** Ten families x grids of 6-12 x half-year looks is thousands of configurations; the Holm denominator and DSR handle that only if the ledger is complete. The grid sizes and the 6/month generator cap exist to keep N honest.
* **A sealed holdout is only sealed against code, not against us.** We have seen this data in earlier studies; therefore holdout = pre-filter, shadow = verdict, and the document says so everywhere.
* **Overlapping dependence.** 64 coins in one regime are not 64 independent trades; the day-block SE and the cluster rule are mandatory, not optional.
* **Simulator ≠ live** (section 6). Until the replay check is read, shadow numbers carry the label "sim-based".
* **S4 / S3 optimism:** 1 h bars hide the intra-hour path; both need 1 m data, and the fill / exit assumptions are the conservative ones.
* **Regime dependence:** the T1.1 edge was largely a regime call (T1.7r section 1). S2, S1 and S8 are the families that test that directly; a candidate that only helps in one half-year fails criterion (iv).
* **Effort:** the Lab is a multi-week build; step L1-L2 below deliver value on their own (ledger + holdout seal + stress), later steps are optional.

## 9. Sequence and plan
Nothing before 2026-12-02 06:00 UTC: the trainer is not touched, nothing is pushed that Lane A would merge. Today = this note only (uncommitted in the working tree of branch rm/B-spot-package-send; it is a docs-only file and is not part of that branch's change).
1. **12-02 run** (as planned): the monthly job publishes; I read the report and the package send. No one-off variable near the publish.
2. **After the 12-02 run is read (as planned):** batch-1 tests, then the P-series freeze (dated commit of PREREG_DRAFT_P_SERIES, one Holm family of 6) - unchanged by this note.
3. **Replay check (section 6)** as a local report-only script once the fresh journal export is available; result -> RESULTS_SIM_REPLAY.md.
4. **L0 - data probe:** read-only listing probe of data.binance.vision for every dataset in section 7 (first month, symbols kept, newest day, schema, size per 64 coins); decision list for what to start recording. Costs minutes.
5. **L1 - Lab frame (pre-registration):** families table frozen, ledger, holdout date + hash, Holm / DSR rule, stress definition, batch size limits. A PREREG_LAB file as a dated commit. (docs only)
6. **L2 - harness (trainer, LOW, G1 only):** `JOB_MODE=lab` evaluating S0 + S2 + S8 + S9 + S5 (no new data) as the first batch, report-only, wrapped; the ledger and the holdout guard with a test that the search path cannot read the holdout.
7. **L3 - recording (HIGH only if it adds calls to the live loop; Lane A):** the live recorders of section 7 behind flags that default off, within the existing weight budget.
8. **L4 - shadow job and leaderboard**, then the idea-generator scheduled session, then the allocator report.
9. S1 follows its own T1.7r plan (R0 first) and enters the Lab as a family when R0 passes. S3 / S4 wait for 1 m data; S6 / S7 after L0 / L3.

## 10. Decisions by Ahmed (2026-12-01) - design ACCEPTED
1. Holdout = the final 120 days.
2. The >= 150 trades AND >= 20 signal days bar applies to EVERY strategy; slow strategies take longer, the bar never drops.
3. Allocator: S0 floor >= 50 %, per-strategy cap 30 %, for the first 6 months; total risk never above the live base.
4. Idea generator: up to 6 candidates a month.
5. Replay check: days with manual or panic closes are EXCLUDED from the main comparison and reported separately.
6. S7: shadow-only until enough aligned data exists; if L0 shows the archive covers our coins well, propose a shorter bar WITH evidence (Ahmed decides).
7. Housekeeping: after 12-02 this file is committed on its own branch `rm/B-strategy-lab-design` (not on rm/B-spot-package-send). Ahmed sends a fresh /export_trades CSV (and /backup if needed) after 12-02 for the replay check.
8. (superseded by section 11: the approved order is L0 listing probe -> PIT universe + re-print -> batch-1 tests on PIT -> P-series freeze on PIT (diff to Ahmed first) -> rest of L0 -> Lab build; replay check independent.)

## 11. HARD REQUIREMENT - point-in-time universe (survivorship bias; Ahmed's review finding 11, 2026-12-01)
**Problem.** `coin_list` = today's TRAIN_SYMBOLS, so every walk-forward in this repo (including the P-series screens and every Lab evaluation as designed above) contains only coins that survived and are still liquid today. Coins that were delisted, collapsed or fell out of the tier are absent, which makes walk-forward results optimistic in a way no Holm / DSR correction touches.
**Requirement (gate for the Lab, not an option).** No Lab holdout is sealed, no Lab batch result is read and the P-series is not frozen as a Stage-1 screen until the three steps below are done:
 (a) **Quantify (L0):** list the USD-M perpetuals and spot pairs that were listed in the walk-forward window and later delisted / settled (from the archive listing: symbols with files that stop before today; delisting dates verified from exchange announcements where the archive is silent). Report: count by half-year, their share of 1 h bars and of tier-eligible coin-hours, and how many would have been in the live 64-coin list at their date.
 (b) **Point-in-time universe:** a rule-based universe computed per date from data known at that date only: listed (first kline) at least N days earlier, trailing vol24 >= tier on closed bars (T1.1b rule), spot and futures where the line needs both; later-delisted coins stay in until their last bar. Dead-coin handling is fixed in advance: a position open when a contract is delisted / settled is closed at the last available price (reported with the share of such trades), never silently dropped. The rule and N are written into the Lab pre-registration (L1) and the P-series freeze, not tuned.
 (c) **One-off re-print:** the CURRENT recipe's walk-forward (xs1-ref, CURRENT plan, cap 5, c2 off, 0.25 / 0.35 / 0.5 %) re-run on the point-in-time universe, printed next to the existing survivor-only numbers: delta mean R (day-block SE), maxDD, trades, by half-year. Report-only, after 12-02. It also tells us how much of S0's edge is survivorship.
**Consequences.** The `families` evaluation uses the point-in-time universe as its universe (S0 re-baselined on it, S0 is the control of every comparison). The survivor-only numbers stay as a labelled column until the re-print is read. Data needs for dead coins: the archive keeps delisted perpetuals (futures_data.py header says so); spot delisted pairs and funding for them to be verified in L0. Live-feature parity is unaffected (live only ever sees live coins).
**Plan order (APPROVED by Ahmed 2026-12-01; nothing before the 12-02 run has finished):**
 1. L0 listing probe incl. delisted symbols (a).
 2. Point-in-time universe + the one-off re-print, survivor-only vs PIT side by side (b, c).
 3. Batch-1 tests on the PIT baseline (nothing is screened on the survivor-only baseline).
 4. P-series freeze on the PIT baseline - the diff is sent to Ahmed first.
 5. The rest of L0.
 6. Lab build.
 The replay check is independent of this order: it runs whenever Ahmed relays the /export_trades CSV.

## 12. Housekeeping outside the Lab (finding 12, LOW, not touched before the 12-02 run)
`LIVE_RISKS = (0.01, 0.0025)` in `monthly_job.py` is labelled "the live risk per trade (1.0 %)"; live is 0.35 % since 2026-11-19. After 12-02, in my next branch: the descriptive live-setup block prints 0.35 % (0.25 % stays as the research convention), report-only, no publish-path change, G1 only.

## 13. ROADMAP (model roster, order, gates) - added 2026-12-01 after Ahmed's approval of the roster
Design only. Nothing runs, nothing is pushed, the trainer is untouched until the 12-02 run has finished and been read. Section 13 APPROVED by Ahmed 2026-12-01, including the Gate-0 cut-offs (frozen in the Gate-0 prereg). 13.2 now follows Ahmed's roster table (the table wins over any earlier mapping).

### 13.0 Quality rules for every step below (no exceptions)
Pre-registration (dated commit, criteria frozen) BEFORE any run; point-in-time universe (section 11); locked 120-day holdout, one look per candidate; Holm over the batch's family plus DSR with N from the ledger; no-lookahead reviewer on every new label / feature; stress cost column on every verdict; day-block SEs; paired same-hour comparison against S0 re-based on PIT; every candidate and every idea written to the ledger before evaluation; trainer-only work is LOW (G1), anything entering the bot is HIGH (flag default off, G2 unchanged at defaults, safety review, Ahmed decides). Risk settings and the SL rule are never changed by any step.

### 13.0a Error bar rule (Ahmed, 2026-12-02): refit instability next to the SE
Every report that prints a mean R with its day-block SE also prints, next to it, the SPREAD of the same statistic across the 8 shifted-window stability runs (`MONTHLY_STABILITY_WINDOWS`, min / median / max and the range). Evidence: the 11-23 and 12-02 runs share ~99 % of their data yet PORTFOLIO moved from +0.087 to +0.141 (SE 0.027 in both); the +142.6 R change sits ~85 % in the halves 2025H1-2026H1 (entirely before the new days) and ~95 % in shorts (+154 R -> +290 R, n 1340 -> 1399) while long barely moved (+73 -> +79 R) - refit / threshold / slot-competition instability, not new data. A verdict whose difference is smaller than that spread is "not distinguishable from refit noise", whatever its Holm p.

### 13.1 Gate 0 - the point-in-time re-print decides everything (section 11 (c))
The CURRENT recipe's walk-forward on the PIT universe next to the survivor-only numbers, same signals rule, same costs, report-only. Report plainly either way, with the numbers first and no softening.
 * **Edge holds:** PIT mean R/trade >= survivor-only mean R minus 0.03 R AND its day-block 95 % lower bound > 0 AND >= 4 of 5 half-years positive -> continue with the roster in the order below.
 * **Edge shrinks a lot:** PIT mean R lower than survivor-only by more than 0.05 R, OR the lower bound <= 0, OR < 3 of 5 half-years positive -> STOP stacking new models. The next work is improving the SELECTION model (13.3 step 1 first, then features / label / universe rules), and every other step waits.
 * Between the two: reported as "partly survivorship", continue with 13.3 step 1 first, and the rest waits for its result.
 These cut-offs are my proposal; they are frozen in the Gate-0 pre-registration (written in the L0 step, before the re-print is run) and need Ahmed's confirmation there. The report also prints the delisted-coin share of trades and of losses.

### 13.2 The roster (Ahmed's table) and how it maps onto the Lab
| Layer | Item | Status / when | Lab piece |
|---|---|---|---|
| DATA | P1 journal | exists | input to IA0, replay check |
| DATA | point-in-time universe incl. delisted | new, Dec, FIRST | section 11, Step 0 |
| DATA | futures data recorder | new, Dec, Lane A | section 7 "must be recorded live" (L3); feeds S7 |
| SELECTION | xs1 champion, to modify: label = live CURRENT plan, P4 dow, P5 ranking, PIT | exists, modify | Step 1 "S0L" (label) on PIT; P4 / P5 come from the P-series, frozen on PIT |
| SELECTION | fut1 | exists, shadow | replication / shadow reference |
| SELECTION | monthly refit | exists from 12-02 | drift detector D1 watches it |
| SELECTION | 24h / 72h horizon models | new, Mar+ | S5 (13.6) |
| STRATEGIES | S0 current | exists | control |
| STRATEGIES | S1 market-neutral | new, Jan, TOP | Step 2 |
| STRATEGIES | S6 mean-reversion | new, Feb | 13.6 |
| STRATEGIES | S7 futures-data | new, Mar+ once data exists | 13.6; shadow-only rule of section 10 |
| FILTER | meta / review model on WF signals, validated live | new, Jan | Step 6 "M1" |
| FILTER | risk / event detector | new, Feb | 13.6 |
| RISK | ONE unified risk manager (sizing + portfolio correlation + regime + drawdown) | new, Jan, TOP | Step 4 "RM1" (replaces S2 + S8) |
| RISK | fixed floors: SL 2 ATR, daily 3R, equity 15 %, rolling guard | exist | models can NEVER override them; every overlay evaluation asserts it |
| EXIT | CURRENT plan | exists, reference | S0's exit |
| EXIT | exit model, hourly | new, Jan, TOP | Step 3 "X1" |
| EXECUTION | limit entry / execution model | new, later, low value at current size | S4 (13.6) |
| MONITOR | shadow | exists | section 3 |
| MONITOR | tournament + leaderboard + allocator | new, Jan | sections 3, 5 |
| MONITOR | drift detector | new, Jan | Step 7 "D1" |
| RESEARCH | idea discoverer: loss autopsy -> mining -> LLM reading | new, Feb-Mar | Step 5 "IA0" first, then mining and LLM stages |
| RESEARCH | daily analyst, LLM read-only report | new, Feb | 13.6 |
| MONITOR | dashboard | Lane A, Jan | reads the leaderboard / reports; Lane A's |

Timing note: Dec = PIT universe + Gate 0 + recorder; Jan = S1, X1, RM1, M1, D1, tournament / allocator, dashboard (so Steps 1-4 must be done or pre-registered in Dec / early Jan); Feb = S6, event detector, IA0 follow-ups, daily analyst; Mar+ = horizon models, S7. This is the roster's schedule, not a promise: a Gate-0 "shrinks" result reorders it (13.1).

### 13.3 Steps in order, each with what it needs so it can start the moment the previous one ends
**Step 0 (after 12-02 is read): L0 listing probe incl. delisted -> PIT universe -> Gate-0 re-print** (section 9 / 11). Prereg: PREREG_GATE0_PIT.md (universe rule, N days listed, dead-coin handling, the 13.1 thresholds). Output: RESULTS_GATE0_PIT.md. Trainer cost: one walk-forward on each universe (about the cost of B1 x2) plus the archive download of the delisted coins' 1 h klines.

**Step 1: selection model with the label = the live exit plan ("S0L").**
 * Today the model's label is built from the label plan (T1.1 recipe); live trades with CURRENT (2R / 3R legs, SL 2 ATR, 48 h cap). S0L relabels with R = the realised R of the CURRENT plan simulated on the hourly path (leg 1 at 2R, leg 2 at 3R, SL first when SL and a target fall in the same bar, 48 h time exit, label cost 0.0008), enters at the next bar's open, same purge >= 48 h.
 * Arms: A0 = current label (control, PIT), A1 = label = CURRENT-plan R (regression, same recipe, same seed 7, same features, thresholds from TRAIN predictions only, train_q95 policy). A secondary report-only arm A2 = classification of "reaches 2R before SL". One primary test: A1 vs A0, own-portfolio, paired, IMPROVEMENT rule (0.5) + stress column; Holm family = {A1-vs-A0} alone (decided in the prereg; it is the only primary test of its batch).
 * Risk named in the prereg: label noise grows (a path-dependent, heavy-tailed label); the leakage check is the no-lookahead reviewer's first target (the label uses bars up to t+48 h, so the purge and the exit-bar rule must be checked on code, not on the design).
 * Prereg: PREREG_S0L_LABEL.md. Trainer cost: 2 walk-forwards + 8 stability windows (as P4). Replication: fut1, report-only.

**Step 2 (can run in parallel on the trainer queue only if the trainer allows; otherwise sequentially): S1 market-neutral R0** exactly as DESIGN_T1.7r section 7 (hourly IC, decile spread gross and net per leg, by half-year), on PIT, then R1 (modes A and B, K 1 and 2) only if R0 passes. Top priority for the shadow tournament: if R1 passes screening it takes the first shadow slot.

**Step 3: exit model X1 (hourly review of open positions) - top priority.**
 * Question: does closing (all or half) EARLY beat holding to the live exit plan? The SL stays on the exchange untouched; X1 only adds an optional market close.
 * Triggers, three pre-registered families, each tested alone then together (max 3 combinations): (i) model flip: the model's score for the OPPOSITE side of the held coin >= its train q90 / q95 threshold; (ii) BTC shock: BTC moves >= m BTC-ATR (m 2 / 3) against the position within 1 h; (iii) stalled trade: after h hours (12 / 24) the best excursion is < x R (0.5 / 1.0) and the current R is below y (0 / -0.3). All parameters from a fixed small grid, thresholds learned from TRAIN folds only.
 * Data: hourly paths from the 1 h klines for the first pass; (ii) shock timing needs 1 m bars (L0 decides if downloaded). Evaluation: the CURRENT-plan portfolio with X1 added versus without, paired by trade, own-portfolio (an early close frees a slot and changes who is taken), IMPROVEMENT / RISK REDUCTION, stress column with a doubled exit slippage (a market close pays taker fee and slippage that a resting TP does not). Break-even cost printed.
 * Live safety, named now for the later HIGH change: an early close must follow close -> verify flat -> cancel the SL / TP orders (the order the existing close path uses), must not race the bot-event exits, and the SL is never removed while the position is open. Design of that path is Lane A's, after a pass; not part of the research step.
 * Prereg: PREREG_X1_EXIT.md. Needs the model re-scored on open positions each hour in the simulator (the walk-forward already has the scores).

**Step 4: unified risk manager "RM1" as a sizing overlay on the WF signals.**
 * One function, not three models: risk_pct(trade) = base x m, m in [0.714, 1.429] so that the per-trade risk is in [0.25 %, 0.5 %] around the 0.35 % base. Inputs known at the signal time only: (a) model-confidence tier of the signal within its hour, (b) portfolio correlation / concentration: same-side open positions and the rolling correlation of the candidate with the open book, (c) market regime variable(s) from S2 (BTC trend, breadth, realised-vol tercile), (d) drawdown state of the book.
 * Hard constraints, tested as invariants in the evaluation code (a test that fails the run if violated): total open risk (sum of the risk of open positions) never above today's total for the same cap (cap 5 x 0.35 % = 1.75 %); the mean of the per-trade risk over each TRAIN fold calibrated to 0.35 % so the comparison with flat 0.35 % is at the SAME average risk (otherwise a "gain" is just more risk); after a losing trade the next trade's risk multiplier is never larger than before it (no martingale: the multiplier is a non-increasing function of the drawdown state, and it recovers only when equity makes a new high or after a fixed number of winners - the rule is fixed in the prereg).
 * Fit: the few parameters (weights of the components, tier cut-offs) fit on TRAIN folds only; the function is monotone and low-dimensional by design (<= 6 parameters), to keep it from becoming a fourth overfit model. Component ablations: each of (a)-(d) alone, then all (this is where S2 and S8 are tested).
 * Comparison: RM1 vs flat 0.35 % on the same WF signals, own-portfolio is NOT needed (sizing does not change who is taken) so the paired per-trade comparison is exact: return, MTM maxDD, Calmar, worst vs start in the rolling-start block, day-block SE of the paired difference; RISK REDUCTION is the primary expected verdict (lower drawdown at equal return), IMPROVEMENT secondary. Stress column + the rolling-start block of T1.5.
 * Live note: a sizing change is HIGH (sizing); it ships behind a flag defaulting off and is capped by the existing risk limits; the equity stop and MAX_OPEN_LIVE are unchanged.
 * Prereg: PREREG_RM1_RISK.md.

**Step 5: idea discoverer, stage 1 = loss autopsy "IA0".**
 * Input: the P1 journal (live trades and signals as exported) plus the WF signals with the attribute dump (P2, `JOB_MODE=attr`). Output: RESULTS_IA0_AUTOPSY.md with: the worst-R trades and the losing clusters (by hour, coin group, side, regime, concentration, entry vs the hour's move, time to the stop), what the losers have in common versus the winners (paired contrasts with SEs, not stories), and a list of at most 6 CANDIDATE hypotheses per month in the section 4 format.
 * Rules: descriptive first; every hypothesis written to the ledger as a trial BEFORE anything is tested on it; the sealed holdout is not used; a pattern found in the live journal is tested on the WF signals (a different sample) before anything else; the live journal is small (tens of trades), so it generates hypotheses and never confirms them. Later stages (data mining of the attribute dump with a fixed search budget counted in the ledger, then LLM reading of announcements / news as features) come only after IA0 and each gets its own prereg.
 * Prereg: PREREG_IA0_AUTOPSY.md (what is tabulated, contrast tests, the cap of candidates).

**Step 6 (January): meta / review model "M1"** trained on the WF signals (P2 attribute dump: features of the signal and of the situation, label = the signal's realised R sign / R), validated on the LIVE trades; it may only suppress or down-size a signal (never create one), is evaluated as a filter on the PIT WF, and only after Steps 1-4 have fixed the signal set it reviews. Prereg PREREG_M1_META.md. **Step 7 (January): drift detector "D1"**: per-feature PSI against the training window and a rolling performance decay measure, computed per model (champion, shadow, each monthly refit), report-only in the monthly package with fixed alert thresholds written in the prereg and calibrated on the walk-forward history (how often would the alert have fired in a good year); no automatic action. Prereg PREREG_D1_DRIFT.md.

### 13.4 Dependency chart and what can start immediately
 * Step 0 blocks everything. After Gate 0: "holds" -> Steps 1, 2, 3, 4 in that order of start (1 and 2 are independent and may share the queue); "shrinks" -> Step 1 only, then a review with Ahmed.
 * Step 3 (X1) and Step 4 (RM1) need Step 1's result only to know WHICH signal set they run on; they can be pre-registered and coded before Step 1 finishes and run on the winner (or on A0 if A1 fails).
 * Step 5 needs the P2 attribute dump (a trainer job after the Gate-0 universe exists) and the journal export Ahmed relays; the replay check (section 6) uses the same export.
 * Tournament: S0 + S1 first, then X1 / RM1 variants as "S0 + overlay" entries (overlays compete as a delta over S0, not as independent strategies); max 3 at a time stays.
 * Preparation done in advance (docs only, no run): the PREREG skeletons above are written as DRAFTS in research/ as soon as Ahmed agrees to this section, so each starts the moment its predecessor's result is read; each draft is frozen only after its predecessor, by dated commit, and anything frozen is sent to Ahmed as a diff first.

### 13.5 What this roadmap does NOT decide
Allocator weights beyond the first 6 months; any change of the live base risk; whether any overlay or strategy ever goes live. Each of those is Ahmed's decision on the evidence.

### 13.6 Later steps (one line each; each gets its own prereg when its turn comes)
 * **S6 mean-reversion (Feb):** own model and label, fade extremes (lookback 6 / 24 h, z 2 / 3, exit at mean or 24 h); tournament candidate against S0 on PIT, cost-stressed; correlation with S0 is its main selling point.
 * **24 h / 72 h horizon models = S5 (Mar+):** relabel and refit per horizon with matching exit geometry and purge >= max(48 h, H); judged paired against S0L on PIT; slow strategies still need the 150 trades AND 20 signal days.
 * **Risk / event detector (Feb):** a FILTER that flags hours with known event risk (macro dates from B2, listing / delisting and announcement feeds, abnormal funding / liquidation bursts) and may only suppress or down-size, never create trades; tested as an overlay on PIT WF, report-only first; it can never override the fixed floors.
 * **Execution model / limit entry = S4 (later, low value at current size):** needs 1 m or tick data for a conservative fill model; priority stays low until size makes slippage matter; any live path is Lane A's HIGH change.
 * **Daily analyst (Feb):** a scheduled Claude session that writes a daily READ-ONLY report (journal, open risk, leaderboard, drift flags, anomalies) in plain language; no write access to the bot, trainer or config, no tool that can place or change orders; output is text to Ahmed only.
 * **Mining and LLM-reading stages of the idea discoverer (Feb-Mar):** after IA0; mining has a fixed, ledger-counted search budget; LLM reading of news / announcements produces hypotheses or candidate features only, never signals.

