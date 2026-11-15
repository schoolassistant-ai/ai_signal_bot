# T1.3 design: futures challenger in shadow + /shadow

Status: DESIGN ONLY (2026-11-15, branch rm/T1.3-design from origin/master b3b6f91). No code until Ahmed answers section 9.
Live impact of the whole task: NONE while `SHADOW_ENABLED` and the new `FUTFEED_ENABLED` are false (both default false).

## 0. DECISIONS (Ahmed, 2026-11-15) - these OVERRIDE any conflicting text below
1. FEED ISOLATION FROM LIVE ORDERS. Primary source = futures WebSocket `<symbol>@kline_1h` closed-candle events (combined streams, reconnect with backoff, no REST weight).
   REST only to BACKFILL gaps: spread out (no burst), capped at 20% of the fapi limit, self-pause at 50% used-weight (`X-MBX-USED-WEIGHT-1M`), abort for the hour on any 429/418.
   Seed history from data.binance.vision. Tests: the feed runs NO REST call while a fapi backoff is active; live order calls are never gated by the feed
   (the feed imports nothing from the live execution path and the live path imports nothing from the feed). The :00:30 hourly REST sweep of section 3/4 is replaced by:
   WS closed candle -> cache append; a missing bar (reconnect, restart) -> paced REST backfill of exactly the gap.
2. Child process for the feature build: yes.
3. Delivery: Telegram package + OWNER-ONLY `/import_model` (sha256 manifest validated, registered as a CHALLENGER, never champion). Bucket = T1.5.
4. The 2026-11-14 full-run model still exists on the trainer volume. Add a PACK-ONLY job mode (no retrain) that packages the existing model, meta.json and the WF summary.
5. Coverage guard 90%, gaps without suspension: yes.  6. Rate-monitor denominator vol24 >= 5M$, trading >= 10M$: yes.
7. Railway Pro; bot peak RSS 343-430 MB (daily health block). Bot volume 5 GB, ~220 MB used: kline cache + ALL temp files stay under 500 MB total and old files are pruned.
9. (Ahmed, after step 5) FUTFEED_MIN_COVERAGE default = 0.98 (not 0.90). Daily automatic WS-vs-archive candle check: yesterday's data.binance.vision daily file vs the cached bars (OHLCV per coin), max difference logged, ONE line in the daily report, ONE labelled alert on any difference beyond rounding (relative > 1e-6) or > 2% missing bars.
8. Order = section 11 item 8, with an extra STOP after step 1 (builder refactor + train==live parity tests). One commit per step, RESUME line kept current, CI gates as usual.

## 1. Goals / non-goals
- A futures-trained model (kind=futures, feature_set `fut1`) runs as a shadow challenger on FUTURES data: own 1H kline cache, own universe
  (futures volume, crypto only), the same cross-sectional definition as training, train_q95 thresholds, same caps and costs as the live bot layer.
- `/shadow` + one daily-report line: champion baseline and up to 3 challengers side by side, same period, "coins both scan" vs "extra coins".
- Non-goals: promotion (T1.4), retraining job and automatic delivery (T1.5), exit models (Stage 2). The champion stays the spot model.
- Hard rules carried over from T1.2: shadow never sends a signal, never executes, never counts toward a limit, never delays a live action,
  and live SIGNALS/OUTCOMES fingerprints with shadow ON must equal shadow OFF (G2).

## 2. Findings that shape the design (measured/read today, not assumed)
1. fapi.binance.com is ONE IP-weight pool for the public klines AND the live signed calls (SL/TP placement, reconcile, panic). A 429/418 caused by
   kline traffic bans the live engine too, and `binance._BACKOFF` is not consulted by `binance_live_execution`. So the futures feed must be a
   polite, budgeted, self-throttling client, and its bulk work must not use fapi weight at all.
2. `features.coin_features` on 2500 bars: 0.045 s/coin on this PC (single thread, 12 cores) -> ~23 s for 500 coins; Railway will be slower
   (assume 2x, measured in G5). Inside the 60 s shadow budget that is too tight, and it must not run on the cycle thread.
3. The training side already has everything except the live driver: `futures_data` (archive seed + REST tail, sha-verified), `universe`
   (vol24, `classify_symbol`, `xs_chunk`, `cross_sectional_futures`, purge), `train_futures.fill_gaps/to_frame`. Warm-up parity is proven at
   2500 bars (tests/test_warmup_parity.py), so the live window must stay `WINDOW_BARS >= 2500`.
4. There is NO trainer -> bot hand-off yet (the T1.1 note "decide in T1.2" was never built): the job volume and the bot volume are separate.
5. `shadow.Runner` takes ONE feed (X, data, info, spot) for all books. A futures challenger needs its own feed (futures frames, futures tick sizes).

## 3. Data flow (one hour, hour t = open time of the last closed 1H bar)
```
:00:30+jitter  futfeed updater thread (bot process, daemon, own try/except)         [only if FUTFEED_ENABLED]
   1 exchangeInfo (weight 1/h): TRADING USDT PERPETUAL, classify_symbol(sym, types) -> no TRADIFI/stable/non-COIN
   2 per coin: incremental klines (startTime = last cached bar + 1h, limit = bars missing + 2): steady state = 1 request, weight 1, ~1-2 bars
   3 write cache atomically; contiguity/closed-bar checks (section 4)
   4 spawn CHILD process `futfeed_build` (own GIL, own RLIMIT_AS, env scrubbed, killed at FUTFEED_CHILD_TIMEOUT_S)
        child: load cache -> U.fill_gaps -> features.coin_features per coin (BTC = BTCUSDT futures) -> last row ->
               U.cross_sectional_futures (ranks over the WHOLE population, breadth/mkt over vol24>=1M) -> X_fut(t) ->
               DATA_DIR/futcache/x_<t>.npz + meta_<t>.json (coverage, counts, population hash)
:05 (cycle)    bot.run_cycle -> shadow.run_hour(ctx)  [unchanged call point, last statement, outside trades.LOCK]
        ctx gains `fut`: {t, X (read from x_<t>.npz, <= ~300 rows), info (tick/step/min_notional/base per futures symbol), data_fn(symbols)}
        Runner worker: champion baseline + spot challengers use the spot feed as before; kind=futures challengers use ctx['fut'].
        futures book: predict (LightGBM, ms) -> thr = meta thr_L/thr_S (train_q95) -> same trades.new_signal / trades.update, same MAX_OPEN,
        one position per coin, SHADOW_COST_FRAC net-R, advanced with FUTURES candles (data_fn reads the last ~120 bars of the few open symbols
        from the cache, so the parent never holds the 500-coin panel).
```
- The futures hour is a pure function of CLOSED bars, so wall-clock timing never changes a result. If x_<t> is not ready when the worker needs it, the
  worker waits at most FUTFEED_WAIT_S (default 30, inside the shadow worker, never on the cycle thread); then the futures books record
  `gap: fut_not_ready` (no failure count, no suspension). Hours are NOT back-filled later (entry at close(t) evaluated late would be optimistic).
- Coverage guard: coins with a real bar at t / expected population (exchangeInfo coins with >= MIN_AGE_BARS in the cache) < FUTFEED_MIN_COVERAGE (0.90)
  -> the hour is a gap `low_coverage`, never scored (a thin rank population = train/serve skew). Coverage is shown in `/shadow`.
- Why a child process (recommended, Ahmed to confirm): a thread cannot be killed and shares the GIL with the 10 s SL watchdog; a child has a hard
  memory cap (an out-of-memory in the child is a failed hour, not a dead bot) and a hard timeout. It reads files and writes one file; no IPC.

## 4. Incremental kline cache (`futcache/`, new module `futfeed.py`)
- One file per coin `futcache/<SYMBOL>.npy`, float64 [n,7] (t, o, h, l, c, base_vol, quote_vol) = the `futures_data.COLS` layout, last 2600 bars
  (~146 KB/coin, ~73 MB for 500 coins). Quote volume is stored as `volume` exactly like training. Atomic tmp+replace; NOT in the daily backup
  (rebuildable, 73 MB is over the Telegram limit); the registry/model dirs ARE already in the backup allowlist.
- SEED (once per coin, resumable, persisted on /data so a redeploy never re-seeds): from the data.binance.vision archive via
  `futures_data.load_symbol` (public CDN, sha256-verified, ZERO fapi weight) into a temp dir, then only the last 2600 bars are kept; the not-yet-archived
  tail (< 2 days) comes from REST with `limit` = bars needed (weight 1-2, not 10). Seeding runs in the same updater thread: one-off, ~500 coins x ~6 small
  files, estimated 10-20 min; until the population is complete the futures books record `fut_not_ready` / `low_coverage` (coverage guard).
- STEADY STATE: requests/hour = coins (~500) x 1, weight ~500 total; paced by a token bucket of FUTFEED_WEIGHT_PER_MIN (default 480 = 20% of 2400),
  also reading `X-MBX-USED-WEIGHT-1M` and pausing the feed above 50% of the limit. Any 418/429: the feed stops until Retry-After (shared
  `binance._register_ban` group) and the hour is a gap. REGRESSION TEST: a steady-state hour issues exactly one request per coin, each with
  limit <= (missing bars + 2); a cold restart with a complete cache issues the same (never 2500 bars per coin per hour).
- Integrity: bars must be strictly increasing, closed (close time < now), no duplicate; a hole in the middle -> refetch from the hole (archive/REST);
  an unreadable file is quarantined and ONLY that coin is reseeded; a coin missing from exchangeInfo for 7 days is deleted. A hole that cannot be
  filled is gap-filled exactly like training (`fill_gaps`, flat zero-volume synthetic bar): synthetic bars are not in the rank/breadth population and
  a trade candidate with a synthetic bar in its last 300 bars is dropped (`gap_taint` back-window), same rules as training.

## 5. Universe, cross-section, parity (the shared definition)
- Population at hour t (rank + breadth): every coin with a REAL bar at t, >= MIN_AGE_BARS (1000) bars in the cache, classified crypto by
  `U.classify_symbol` (the same call as training stage A, fed by the same exchangeInfo `underlyingType` map; TRADIFI perps excluded at the source).
  vol24 = `U.vol24` on closed futures quote-volume bars. Breadth/mkt over vol24 >= 1M$. Trade universe = vol24 >= SHADOW_MIN_VOL (config env, default 10M$,
  = `U.SHADOW_MIN_VOL_USD`); train rows were >= 5M$.
- ONE function for rows: the per-coin "bars -> base feature frame (fill_gaps -> to_frame -> coin_features -> NaN rules)" currently lives inside
  `train_futures._build_coin`. It moves into `universe.py` (pure) and BOTH training stage B and `futfeed_build` call it; likewise `xs_chunk`.
  This is a refactor of the training side: needs G1 + a small-mode rebuild whose shards are byte-identical before/after.
- Parity tests (G3): (a) live path on the last 2500 bars of a synthetic multi-coin fixture == the training shard row for the same (coin, hour) for every
  feature, tolerance table = the pinned one in test_warmup_parity (h12_* looser, all else 1e-6); (b) population parity: single-hour `cross_sectional_futures`
  with TRADIFI/stable symbols injected equals the one without them; (c) the futures model's `meta.features` must all be produced by the live builder, and the
  entry's `feature_set` must equal `U.FUT_FEATURE_SET` ('fut1', new constant; the trainer writes it already) else `register` refuses;
  (d) a kind=futures entry is refused on the spot feed and vice versa (closes the no-lookahead reviewer's T1.2 warning (b)); (e) no-lookahead: X_fut(t)
  computed from a cache cut at t equals the one computed from a cache that also holds later bars.

## 6. Thresholds and the signal-rate monitor
- thr_L/thr_S = `train_q95` from the model's meta (calib30 was rejected; no other policy is tried). Same rule `edge = p - thr > 0`, side/priority as the T1.2 books.
- The monitor already exists in shadow.py (24 h/7 d, band [2.5%, 10%], 3 UTC days -> one labelled alert + `drift` flag in the registry; alert-only, no
  gating). For futures its DENOMINATOR must be the train-row population (vol24 >= 5M$) because the 5% training rate is defined on it: X_fut carries
  `vol24` and the runner counts candidates/eligible over rows with vol24 >= 5M$ while trading only vol24 >= SHADOW_MIN_VOL. (Small Runner extension, tested.)
  Expect it to fire (T1.1d fold 5 drifted); that is information for T1.4, not a failure.

## 7. Same caps and costs as live
Inside each futures book: MAX_OPEN (config, 5) and one position per coin, `trades.new_signal/update` (SL 2 ATR, TP1-3, 48 h), net R = realised R - SHADOW_COST_FRAC/risk
(the one function used for every book, champion baseline included). Symbols are FUTURES symbols (1000PEPEUSDT); `base` and tick/step/min_notional from fapi exchangeInfo.
"Coins both scan" = futures coins whose base also has a spot row in the bot's current universe (mapping via the existing `futures_bases()` base normalisation);
"extra" = the rest. Both groups use the same closed trades; the split is a filter at report time (stored fields: symbol, base, t).

## 8. How the challenger model gets from the trainer to the bot
Recommended for T1.3 (manual, human-gated, no new infrastructure):
1. Job side (new, small, `tools/pack_challenger.py`, also called at the end of `train_futures.py --mode full` when RESEARCH_TG_TOKEN/RESEARCH_CHAT_ID are set): a tar.gz
   with `manifest.json` (sha256 of every file), `model_L.txt`, `model_S.txt`, `meta.json`, `wf.json` (n, mean R, SE, maxDD realised + MTM, by half-year, per-fold
   thr + signal rate, `embargo_hours`=48, `purged`=true, taken from the SAME stage-F run that matches the model's data window) and `wf_report.txt`, sent to a private
   chat with the JOB's own token (the job never holds a bot-token of the live bot).
2. Bot side: Ahmed forwards that file to the bot chat; new command `/import_model` as a REPLY to it (same pattern as /restore: only TELEGRAM_CHAT_ID, getFile <= 20 MB,
   manifest + sha256 + safe member names + only .txt/.json, two-step confirm). It calls `registry.register()` (<= 3 challengers, WF/embargo check, feature_set/kind check
   from section 5) and replies with the id. It never starts trading anything; shadow reads it at the next hour.
3. First challenger = the model of the 2026-11-14 full run (T1.1d). Its files only exist on the job volume: either Ahmed exports them from the job volume, or the job is
   re-run with REUSE_WINDOW (cached archive, ~39 min) and the new pack step. Either way the WF report in the package must be the one the model belongs to.
Automatic delivery (Railway Bucket, write-only creds for the job, read-only for the bot) is T1.5's decision: it adds a dependency and credentials, and T1.4 needs a human
approving every model anyway.

## 9. Budget (RAM / time / disk) - estimates, replaced by measurements in G5
| item | estimate | where measured |
|---|---|---|
| cache on disk | 73 MB (500 coins x 2600 bars x 7 x 8 B) | G5 + first Railway day (`du`) |
| child peak RSS | ~250-350 MB (cache 70 MB + python/pandas/numpy ~120 MB + per-coin transient); cap FUTFEED_CHILD_MEM_MB=1500 (RLIMIT_AS) | CI G5 with 500 synthetic coins x 2500 bars; Railway log line per hour |
| child time | PC 23 s features + ~3 s load/xs; Railway assume ~50 s; must be < 100 s | CI + Railway log |
| updater REST | ~500 requests/h, weight ~500/h, paced at 480/min -> ~60 s | counted by the test double + `X-MBX-USED-WEIGHT-1M` logged |
| parent RAM added | < 30 MB (X_fut ~300 rows, 3 books' small states, no panel) | G5 |
| cycle thread | unchanged: shadow still waits <= SHADOW_BUDGET_S (60 s) for ONE worker; futures predict+track ~0.05 s/book | G5 (0/1/3 challengers incl. futures) |
Timeline: updater :00:30 -> child ready ~:02-:03 -> cycle shadow hook ~:05: ~2 min of slack. If Railway proves slower, fallbacks in order: (1) full `coin_features` only for
vol24 >= 5M$ coins plus a parity-tested light function for the 6 xs base columns of the rest, (2) start the updater earlier.
Needed from Ahmed: Railway plan RAM + volume free space + the bot's peak RSS from the daily health block (G5 baseline was never recorded).

## 10. Tests and gates
- Unit: cache seed/incremental/hole/corrupt/restart (fake fetcher counting requests and `limit`), weight bucket + header guard + 418 stop, population/classify,
  coverage guard, `fut_not_ready` (no suspension), kind/feed mismatch refusal, rate monitor on 5M$ denominator, `/shadow` and daily line (Arabic exact-equality, logical
  order, labelled `🧪 ظل`), `/import_model` (bad sha, path traversal, wrong feature_set, 4th challenger, non-owner chat, no file), import-graph test (futfeed/shadow import no
  telegram/execution/bot; the child gets no secrets: env scrubbed, asserted).
- G2: SHADOW=0/1/3 with a fake `fut` feed (a futures clone challenger, one raising, one slow): live fingerprints identical to shadow off (current baselines 3% 0acda8f5.../601e1987..., 10% 86a438c1.../3bdb4ba4...).
  The updater thread is started from `main()` only, so the simulation never contains a real-time thread (the T0.11c lesson).
- G3 as section 5; no-lookahead-reviewer on cache/feature builder/feed; safety-reviewer on the new network client, the child spawn, `/import_model`.
- G4: public endpoints only in futfeed (guard test), no order literal, no signed client, no new write path; secrets grep; handler gated to TELEGRAM_CHAT_ID.
- G5: as the table. G6 n/a (no execution code). G7: new Arabic strings.

## 11. OPEN DECISIONS for Ahmed (answers needed before code)
1. fapi weight: futures feed budget = 20% of the limit (480/min), self-pause at 50% used, start at :00:30, bulk seed from the archive (no fapi weight). OK? (recommended)
2. Heavy feature build in a CHILD PROCESS with a memory cap and timeout (recommended) vs a thread in the bot.
3. Model delivery for T1.3: Telegram package + `/import_model` (recommended) vs build the Railway Bucket now.
4. First challenger = the 2026-11-14 full-run model: is the job volume still there (export) or re-run the job with the pack step (~39 min)?
5. Coverage guard 90% and `fut_not_ready` = gap without suspension (recommended) vs score with whatever coins arrived.
6. Rate-monitor denominator = vol24 >= 5M$ (the training-rate population) while trading >= 10M$ (recommended).
7. Railway plan RAM / volume free space / bot peak RSS (numbers).
8. Order inside T1.3: (a) refactor row-builder into universe.py + parity tests, (b) cache + updater + child, (c) runner second feed + registry checks, (d) pack + `/import_model`,
   (e) `/shadow` + daily line, each with its own tests, one STOP at the end with G1-G5 (recommended), or STOP after (a)+(b)?
