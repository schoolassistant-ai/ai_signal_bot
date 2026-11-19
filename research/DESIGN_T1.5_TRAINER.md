# T1.5 (trainer side) - monthly retraining job: DESIGN NOTE   (2026-11-18, Lane B, NO CODE)

Scope: the futures-trainer side only (a new `JOB_MODE=monthly`, new modules, tests). The bot side (poll the bucket, verify, register a challenger, `/models`) is Lane A's T1.5b. Nothing here touches bot.py / execution.py / trades.py / journal.py / config.py / binance*.py / telegram.py or the existing train.py.

## 1. What it retrains
The SPOT line `xs1-ref`: same recipe as train.py (65 features from features.py, `PARAMS`, 150 rounds, targets RL/RS clipped to [-2, 2.2], stride 3, thr = 95th percentile of the TRAIN predictions) on the SAME FEED as live: Binance SPOT 1h klines of the same 64-coin list (config.TRAIN_SYMBOLS, read-only import of the list; BTC from BTCUSDT spot), the same `features.coin_features` + `features.cross_sectional` code (ranks over the coins present, breadth over vol24 >= 1M$). No futures data, no new features. Output = a challenger with feature_set `xs1-ref` (spot feed), kind `spot`, version id `spot-YYYYMM-<sha8>`.
The futures line (fut1) stays on the existing `--mode full/pack` flow; T1.7 later adds <= 3 pre-registered variants through the same job.

## 2. Data window
Fit window = the last 3 years of closed bars + 90 d warm-up (as train.py), cut at "now - 48 h" (purge) and at the last fully closed UTC day so reruns are reproducible. Incremental cache on the job volume (`/data/spot/raw/<SYM>.npy`): first run seeds 3.25 y per coin from the public data.binance.vision archive (+ REST tail), later runs append only the new month. Public endpoints only, no keys (the existing FORBIDDEN_ENV guard applies). The window end and per-coin bar counts are written into the manifest.

## 3. Walk-forward evidence block (what the job must write; T1.4 minimum 7)
`wf.json` + `wf_report.txt` in the package, written by the job (a script, never the bot):
- Protocol (frozen in PROGRESS before the first run): quarterly folds, 365 d minimum train, purge >= 48 h (`embargo_hours: 48`, `purged: true`: what `Registry.validate_wf` already demands), thr policy train_q95, cap 5 / one per coin / 0.25 % risk, label cost 0.0008, vol24 >= 10M$ tier: the same numbers T1.1d / B1 / B2 use.
- Numbers: n, mean R +/- SE, win %, PF, realised AND MTM maxDD, Calmar, trades/month, by half-year, long/short, per-fold threshold and signal rate (the 2.5-10 % band), plus provenance: git commit of the code, params, window, seeds, input hashes.
- Integrity gates (any failure = no package): (G-a) RECIPE CONTROL: re-fit the CURRENT champion's window and compare with the champion artifact (same thresholds within tolerance / same predictions on a sample) - proves the job reproduces what is live; (G-b) feature parity vs the live feature code on the last 500 bars (tools/parity_check logic); (G-c) no-lookahead tests as for T1.1; (G-d) thresholds finite, signal rate on the last 30 days inside the band, rank correlation of the new model's predictions with the champion's on the last 30 days >= a floor (a broken fit is caught before shadow).
- **The central problem (needs your decision, D1):** a same-recipe monthly refit compared with the champion in walk-forward is identical BY CONSTRUCTION (same recipe, same folds): the paired difference is 0, so the T1.4 minimum 7 ("verdict pass = >= +0.02 R with >= 2 SE vs the champion") can never be met by a plain refit. A refit can only be judged out of sample, i.e. in shadow. Proposal: the block carries two fields: `superiority` (the pre-registered +0.02 / 2 SE / DD / 4-of-5 test; 'n/a' for a same-recipe refit, real for T1.7 variants) and `recipe_ok` ('pass' when the absolute floor holds: mean R > 0, MTM maxDD not worse than the champion's recipe numbers, >= 4/5 half-years positive, gates a-d OK). T1.4's minimum 7 is then read as: variants need `superiority = pass`; a monthly refit needs `recipe_ok = pass` AND the shadow tests (non-inferiority over >= 14 days). Alternative: refits never auto-qualify and need your explicit override. Your call.

## 4. Hand-off to the bot: Railway Bucket (S3 API)
Job = write-only credentials (env, only on the trainer service), bot = read-only; no Binance keys anywhere. No new dependency: a small stdlib SigV4 PUT/GET/HEAD (tested against the published AWS signing test vectors) instead of boto3, so the bot image does not grow.
Layout: `spot/<version>/package.tar.gz` (the existing challenger_pack format: model_L.txt, model_S.txt, meta.json, wf.json, wf_report.txt + manifest.json, exact name allow-list, size caps, sha256 per file; new KIND `spot-challenger`) and `spot/<version>/manifest.json`; then, LAST, `spot/latest.json` = {version, package_sha256, manifest_sha256, created_at, previous}. Objects are immutable (version id includes the package hash); `latest.json` is the single commit point: the job uploads, re-downloads and verifies the sha256 of everything, and only then writes it. The bot (T1.5b) polls `latest.json`, downloads, re-verifies sha256 + `validate_models_in_child`, registers a CHALLENGER only (never touches the champion pointer). The Telegram document path of `--mode pack` stays as a manual fallback. Retention: the job cannot delete (write-only); a bucket lifecycle rule or a manual cleanup keeps the last ~6 versions.

## 5. Memory / runtime (futures-trainer, own process, MAX_RSS_MB guard)
Spot is much smaller than the futures job (64 coins x ~28.5k bars = ~1.8M rows vs 6.3M; the futures walk-forward was ~2.3 GB estimated, ~4 minutes). Estimate: peak ~1.0-1.5 GB, final fit + 8-fold walk-forward ~6-10 minutes warm, first run ~30-40 minutes (seeding). To be measured (G5) on the Railway-size input before the first real run. NOTHING heavy runs on the laptop: local tests use tiny synthetic frames only.
Schedule: Railway cron on the trainer service, monthly (day 2, 03:00 UTC), restart policy NEVER, `JOB_ENABLED=true` gate and the one-way `JOB_MODE=monthly`; a manual redeploy runs it on demand.

## 6. Failure handling
All-or-nothing, resumable per stage (same stage files as the full job). Any failed gate, error, memory-guard stop or upload mismatch => NO `latest.json` write, a research-bot alert "monthly retrain FAILED at <stage>: champion unchanged", the workdir kept for diagnosis. A run that completes but is WORSE (recipe_ok fail, gate d fail) is not published (it would only use one of the 3 shadow slots); the report with the numbers is still sent to the research chat, and you can ask for a manual publish. Even a good retrain only ever becomes a challenger in shadow: promotion stays T1.4's human two-step. Re-running a month with identical inputs yields the same version id (idempotent).

## Decisions for Ahmed
D1 the evidence verdict for same-recipe refits (section 3: `superiority` n/a + `recipe_ok`, or refits need your override). D2 publish a "worse" retrain anyway (flagged) or keep it unpublished (proposal: unpublished). D3 the champion for gate G-a: the job needs the champion's artifact - proposal: you upload the champion package to `spot/champion/` once after each promotion (read by the job, never written by the bot). D4 the stdlib SigV4 client instead of boto3 (proposal) - OK? D5 cron day/time.

---
# DECISIONS APPLIED + IMPLEMENTATION (2026-11-18, after Ahmed's review; branch rm/B-t1.5-monthly-job)

D1 approved (two fields) - D2 a worse retrain is NOT published (summary to the research chat, files kept in `<DATA_DIR>/spot/out/<version>/`) - D3 see "Champion artifact" - D4 stdlib SigV4 (`s3sigv4.py`, tested against 5 published AWS examples) - D5 cron `20 3 2 * *` (day 2, 03:20 UTC).

## Files
`monthly_job.py` (the job), `spot_data.py` (archive loader + REST budget), `spot_pack.py` (package / manifest / latest.json formats, `verify_package`, `read_latest`, `entry_fields`: what Lane A's T1.5b imports), `s3sigv4.py` (S3 client), `tools/champion_from_backup.py`, `tools/measure_monthly.py`, tests `test_monthly_job / test_spot_data / test_spot_pack / test_s3sigv4 / test_champion_export` (chunk 7). `train_futures.py` only gained the `monthly` mode switch.

## Exact schemas for the bot side (Lane A, T1.5b)
Bucket keys: `spot/<version>/package.tar.gz`, `spot/<version>/manifest.json`, then `spot/latest.json` LAST (the single commit point). Version id: `spot-<YYYYMMDD of trained_at>-xs1-ref-<sha8 of the package files>`.
`spot/latest.json`: `{"schema":1, "kind":"spot-challenger", "version", "package_key", "package_sha256", "package_size", "manifest_key", "manifest_sha256", "created_at", "previous": {"version","package_sha256"}|null, "evidence": {"kind":"refit","recipe_ok":"pass","superiority":"n/a"}}`.
The bot: GET latest.json -> `spot_pack.read_latest` -> GET package -> `spot_pack.verify_package(data, expect_sha256=latest['package_sha256'])` (exact member allow-list, sha256 + size of every file, LightGBM text check, `purged`/`embargo_hours >= 48`) -> `challenger_pack.validate_models_in_child` -> `spot_pack.entry_fields(pkg)` -> `Registry.register` as a CHALLENGER (kind `spot`, feed `spot`, feature_set `xs1-ref`). It never touches the champion pointer.
Evidence block = `wf.json` inside the package = `entry['wf']`. Fields promotion.py reads (minimum 7):
 - `wf.evidence_kind`: `"refit"` | `"variant"`
 - `wf.recipe_ok.verdict`: `"pass"` | `"fail"` (+ `wf.recipe_ok.criteria`, `wf.recipe_ok.reference`, `wf.recipe_ok.first_run`: true on the very first run, when there is no reference and the MTM-drawdown criterion is null)
 - `wf.superiority.verdict`: `"n/a"` (refit) | `"pass"` | `"fail"` (variant, T1.7)
 - `wf.purged` (must be true) and `wf.embargo_hours` (must be >= 48)
 - numbers for the `/models` table: `wf.summary.{n, mean_R, se_R, win_pct, pf, max_dd_realised_pct, max_dd_mtm_pct, calmar, trades_per_month, by_half, long_short, folds}`; gates: `wf.gates.{a_recipe_control, b_feature_parity, c_no_lookahead, d_sanity}.ok`; provenance: `wf.provenance.{code_commit, threads, gate_a_threads, window, coins, rows, train_rows, input_hash}`.
Minimum 7 = `evidence_kind == "variant"` -> `superiority.verdict == "pass"`; `evidence_kind == "refit"` -> `recipe_ok.verdict == "pass"` AND the shadow minimums 1-6 and 10-12. ROADMAP T1.4 now says so.

## Data (spot, archive first)
Monthly archive files cached forever; daily files for the current/previous month; REST only for <= 3 missing days per coin, never for history; the REST client reads `X-MBX-USED-WEIGHT-1M`, throttles at 60 % of 1200, caps the run at 400 calls, and on ANY 429/418 stops the whole run (no retry, no sleep through a ban; `state.json` blocks a new run for an hour). The trainer refuses to start where the bot's secrets exist (`FORBIDDEN_ENV`), so it cannot run on the bot service; the bucket variables are NOT in that list (the job needs them).

## Champion artifact (D3)
The live champion (xs1-ref, 65 features, thr_L 0.1768 / thr_S 0.2402) is on the BOT's volume, NOT in the repo (the repo's `models/` is the older 57-feature bundled model). One command on your PC, with a daily Telegram backup downloaded from the backup group:
`python tools/champion_from_backup.py smartbot_backup_<stamp>.tar.gz` then `git add research/champion/xs1-ref && git commit` (it extracts only model_L.txt, model_S.txt, meta.json; validates the archive and loads the models in a child process; writes `CHAMPION.json` with the sha256s). Without that folder the job runs everything, reports, and stops with `no_champion` (gate a cannot run): it never publishes. Repeat after every promotion. Gate a re-fits the champion's own window (threads pinned to 2 and recorded) and requires: train rows within 0.5 %, thresholds within 2 %, prediction rank correlation >= 0.99 on its last 30 days.

## recipe_ok (D1, exactly as agreed)
gates a-d all pass AND mean R (vol24 >= 5M$ tier, taken trades) > 0 AND MTM maxDD >= reference - 1 pt (reference = the previously PUBLISHED run's MTM maxDD from `state.json`; null on the first run) AND >= 4 of 5 half-years positive (all but one when fewer exist). Gate d also needs the last-30-day signal rate inside [2.5 %, 10 %] and a rank correlation with the champion >= 0.80 (constants fixed before the first run; first-run numbers are reported, not tuned).

## G5: memory / runtime (tools/measure_monthly.py: the real pipeline on synthetic random-walk coins of the REAL size, 28 440 bars each = 3 y + 90 d)
| coins | total s | peak RSS MB |
|---|---|---|
| 4 | 13.0 | 323 |
| 8 | 25.3 | 431 (earlier build) |
| 12 | 38.9 | 531 |
Slope ~26 MB and ~3.2 s per coin; extrapolated to 64 coins: **~1.9 GB peak RSS and ~3.5-5 minutes of compute** (+ gate a, one more fit pair, + the fetch). The first run's fetch (64 coins x ~40 archive files) is the unknown: estimate 10-30 minutes, later runs only the new month. The numbers are for the CODE path on synthetic data; the first real run is a DRY RUN (no `MONTHLY_PUBLISH`), prints the same `[G5]` lines per stage on the real feed, and is the measurement that counts. Suggested `MAX_RSS_MB=3000`.

## Railway (futures-trainer service; Ahmed sets everything himself, never in chat/code)
Existing: `JOB_ENABLED=true`, `DATA_DIR` (the volume), `NUM_THREADS=2` (leave it: gate a is pinned to 2 threads), the research-bot token and `RESEARCH_CHAT_ID` (alerts and summaries). New: `JOB_MODE=monthly`, `MAX_RSS_MB=3000`, and later the bucket variables with WRITE-ONLY credentials: `AWS_ENDPOINT_URL`, `AWS_S3_BUCKET_NAME`, `AWS_DEFAULT_REGION` and the access-key pair `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_` + `KEY` (+ `S3_ADDRESSING=path|virtual` if the default `path` style is refused by the bucket) and `MONTHLY_PUBLISH=true` (only the literal `true` publishes). Cron schedule `20 3 2 * *` (UTC), restart policy Never (railway.job.json untouched; the T0.8 dashboard migration applies). The bot service gets the SAME names with READ-ONLY credentials (Lane A).
Note: `JOB_MODE` is one switch for the whole service; to run the exits/slmgmt/macro research again, change it, run, set it back to `monthly`.

## Failure handling (as implemented)
Any exception, memory-guard stop, data gap, rate limit, failed gate, no champion, or a worse retrain: NO `latest.json`; alert "monthly retrain FAILED at <stage> ... Champion unchanged" or "NOT published" to the research chat; `state.json` is only written after a fully successful upload; a failed PUT of the package or manifest never reaches `latest.json`. The job has write-only credentials and cannot read back: each PUT must return success; the bot re-verifies the sha256 of what it downloads. Retention: the job cannot delete; set a bucket lifecycle rule (keep ~6 versions) or clean up by hand.

## Open items
1. The bucket's addressing style / region string (Railway Buckets) is untested against the real service: the first dry run does not touch the bucket; the first publish does. Start with `S3_ADDRESSING=path`; if the PUT is refused, try `virtual`.
2. The first run has no reference recipe numbers: `recipe_ok.first_run = true` and its MTM-drawdown criterion is null (not failed). Read that first run's numbers yourself before the first promotion.
3. Vol24 for the evidence tier is the rolling 24 h sum of CLOSED quote volumes (the live bot filters on the 24 h ticker): a small definitional difference, declared.

## Review fixes (no-lookahead review of 7099146, 2026-11-18; all in the same branch)
Fixed: (1) the cool-down honours Retry-After (a 418 without one = 1 day, minimum 1 h, maximum 7 days); (2) a coin with an archive gap / delisting / too few bars / more than 0.5 % missing hourly bars is SKIPPED and listed in the provenance (`skipped_coins`), BTC is not optional, and more than 5 % of the list skipped stops the job; (3) `monthly_job.main()` runs the same `FORBIDDEN_ENV` refusal as `train_futures.main`; (4) gate b also checks the LIVE function (`cross_sectional_vs_reference`) against the full-history ranks, and REPORTS (does not gate) the max feature difference between a 2500-bar window and the full history; (5) an empty half-year counts as not positive, and the recipe reference is an ANCHOR (the first published run, or `RECIPE_REF_MTM_DD_PCT`), never ratcheted; (6) gate a also compares the coin count with the champion's meta; (7) gate d takes the signal rate from the newest ~4 days (unlabelled = out of sample), falling back to the last 30 labelled days; (8) gate c checks the purge of every walk-forward fold; (11) a PUT's ETag is checked against the md5 of the body when the store returns one, and a state-file write failure after the commit is reported (the run still counts as published); (12) the models are trained with named columns.
Not changed / noted: the REST call cap is global (the 3-day limit is per coin); a hole older than the archive's month files is detected by the missing-bar share, not repaired; the windowed (2500-bar) parity is informational because its tolerance is not validated on real data yet.

## Redeploy guard (Ahmed's review, 2026-11-18)
Every push to master redeploys the trainer, and `JOB_ENABLED=true` + `JOB_MODE=monthly` would start a run each time. `monthly_job.main` therefore runs only on day 2 UTC between 03:00 and 06:00 and at most once per calendar month: a marker `<DATA_DIR>/spot/last_run.json` ({month, status, version, at}) is written only after a FINISHED run (published / dry_run_ok / unpublished_worse / no_champion; a failed run leaves none, so a retry inside the window is possible), unless `MONTHLY_FORCE_RUN=true` (only the literal `true`) forces a run anywhere. Any other start prints `monthly: not scheduled, exit (<reason>)` and exits 0. The `JOB_ENABLED` check and the bot-secrets refusal come first. To run it by hand outside the window: set `MONTHLY_FORCE_RUN=true`, redeploy once, then remove the variable.
vol24 of the evidence tier (rolling 24 h sum of CLOSED quote volumes, not the live ticker) is an accepted, documented difference.
