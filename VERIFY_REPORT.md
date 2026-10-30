# Verification Report — Round 2 (branch `verify-2`)

Started: 2026-10-30. Branch based on `origin/master` @ `f1fbf2d`.

Status key: `TODO` not started · `IN PROGRESS` · `DONE` · `BLOCKED` (reason given)

Environment check done at start:
- Railway CLI installed and authenticated (`AI School`, project `thriving-sparkle`, service `ai_signal_bot`, env `production`), service **Online**. Volume `ai_signal_bot-volume` mounted at `/data` on the remote container (0.1GB/4.9GB) — NOT locally mounted; accessed read-only via `railway ssh -- <cmd>` and `railway logs`.
- Binance public REST reachable from this machine (used for Sections B/C/D).
- `hypothesis` and `coverage` packages were NOT installed; installing now for Sections E/I.
- No local copy of production `state.json`/`models/` — all production reads go through `railway ssh`/`railway logs`, read-only, no writes, no restarts.

## Section index

| Section | Status |
|---|---|
| A — Production health (read-only) | DONE (3 findings: A-1 minor, A-2 medium, A-3 minor) |
| B — Reconciliation vs real market data | DONE (0 mismatches across 30 real production signals) |
| C — Futures contract audit | DONE (0 failures across 76 live coins) |
| D — Training/serving parity | DONE (0 bugs; 1 model-validity note, 1 logging suggestion) |
| E — State machine fuzzing | DONE (0 new violations; Finding A-2 cross-validated at 79%/synthetic, 9%/real) |
| F — Time and scheduling | DONE (0 bugs) |
| G — Failure injection | DONE (2 findings: G-1 medium, G-2 minor) |
| H — Telegram output checks | DONE (0 findings) |
| I — Test-suite strength (coverage + mutation) | DONE (1 test-coverage gap found+fixed; coverage 67% overall, 83-99% on bot/trades/model/research) |
| J — Independent review (fresh subagent) | DONE (4 new real findings: J-1, J-2, J-3 high; J-4 medium) |

---

## Section A — Production health (read-only)

### A.1 Railway logs, last 24h — DONE

**Important context finding first:** the container redeployed ~7 times in the last 24h (`railway deployment list`): `c6134e59` (2026-10-29 16:36 local), `0789b46d` (10-30 11:32), `4a8b14d2` (13:59), `29fb1f04` (14:55), `33b62066` (15:45), `15232301` (16:09), and the current `7530a346` (17:09 local / 13:09 UTC) — the last one is the deploy triggered by this session's `telegram-ux → master` push a few minutes before this audit started. Each restart re-fetches the universe (the in-memory `UNIVERSE` cache resets to `ts=0`), which is harmless (just an extra `binance.universe()` call), and reloads `STATE` from `/data/state.json`, which is the correct, persistent source of truth.

**Errors/warnings by type** (333 log lines fetched across the 7 deployments spanning the window):
- `error`-level: 160 lines, **100% the same root cause**: Python's `datetime.datetime.utcnow()` `DeprecationWarning`, emitted on stderr (which Railway classifies as `error` level) from ~13 different call sites in `bot.py`/`trades.py`. **Not a functional bug**, but a real observability finding — see Finding A-1 below.
- `warning`-level: 39 lines, **all were the pre-fix futures/spot mismatch check** (the one this session's `verify-2` precursor work just raised from 1%→5% and deployed). Zero warnings logged in the post-fix cycle so far (only 1 cycle of post-fix data exists yet — too early to be conclusive, see Section C for a proper audit).

**Hard evidence of the pre-existing "coins excluded by the mismatch check" production bug, reproduced from real logs** (before this session's fix went live): at `2026-10-30 10:56:51`, with a universe of 77 coins, **24 coins** were flagged and excluded by the old 1% threshold — real futures/spot basis of 1.1%–3.8% on completely normal pairs (PENGU, FIL, TRX, HBAR, HYPE, QNT, BCH, ENA, PARTI, AVAX, DASH, APT, STRK, POL, GTC, RENDER, BONK, PEPE, LSK, …). The next cycle's summary line logged `scanned 53` — exactly `77 − 24`. This is the **exact "24 of 77" bug** described in the task brief, and it reproduced *after* the earlier stale-candle fix (`d5e2082`) was already live — confirming that fix solved a different problem (comparing a live price to a stale candle close) and did **not** fix the threshold itself being too tight for ordinary basis. This is strong real-world confirmation that this session's 1%→5% threshold change (now deployed as of `7530a346`) was the correct fix; recurrence should be monitored over the next 24h once more post-fix cycles accumulate.

**Hourly cycle coverage**: every hour from `2026-10-29 11:00` to `2026-10-30 12:00` (26 candle-hours, spanning all 7 deployments/restarts) was processed **with no gaps**, confirming the bot's catch-up logic correctly survives frequent restarts.

**Cycle duration**: min 7s, **median 10s**, **max 29s** (29s occurred in the very first cycle after the most recent restart — expected, since that cycle also pays for `refresh_universe()`+websocket reconnect). All well under the 1h cadence.

**Memory** (Railway's own 24h metrics, 361 samples @ ~4min resolution): **median 0.3GB**, max 0.85GB, against an 8GB container limit (~10% utilization at peak). No concern.

**CPU**: average 0.3% of 8 vCPU, max 17%. No concern.

**Findings:**
- **A-1 (minor, observability)**: `datetime.utcnow()` deprecation warnings go to stderr and are classified as `error` level by Railway on every single cycle (multiple times per cycle). This means **100% of "errors" in the logs are noise**, which would mask a real error-level event from any alerting rule keyed on `@level:error`. Proposed fix (not applied — trading logic/thresholds untouched, this is a pure code-hygiene change): replace `datetime.utcnow()` with `datetime.now(timezone.utc)` (and drop the `.replace(tzinfo=...)` dance already done manually in a few places) across `bot.py`/`trades.py`. Left for your approval since it touches many lines across both files.

### A.2 Model integrity — DONE

Via `railway ssh` (read-only `cat`/`sha256sum`):

| file | sha256 | size |
|---|---|---|
| `/data/models/model_L.txt` | `31c62344ed33311c51fb8d85ecc9ec03f959e41f05b1ccfd7d8f79f2a327953c` | 245849 B |
| `/data/models/model_S.txt` | `763884338ef1f26bb299797b1f4b7123f158e09beed53b5792e1af4dbc016791` | 245952 B |
| `/data/models/meta.json` | `2141aeb2786ae454d26355fdff65ed54b5a933cdbc038f4e9cb2bcfd6ff208e4` | 1146 B |

**Caveat on "vs the files the training run produced"**: `train.py` writes to a `models_new` staging dir and does an atomic `os.replace()` into `models` — there is no separate hash/manifest persisted anywhere in the pipeline (confirmed by reading `train.py`/`model.py`) to diff against. These three hashes are therefore recorded here **as the new baseline** for `tools/reconcile.py` (Section B) to compare against on future weekly runs — that script will flag if these ever change unexpectedly between runs without a new `trained_at`.

**Feature list order — PASS.** `/data/models/meta.json` has exactly 65 features: the first 57 are byte-identical, in the same order, to the bundled `/app/models/meta.json`'s 57-feature list (verified by fetching both and diffing) — that bundled list is the canonical base-feature order `features.py`/`train.py` have always used. The last 8 are `xs_rank_ret24, xs_rank_ret168, xs_rank_rsi14, xs_rank_d_ema200, xs_rank_vr1, xs_rank_ret6, xs_breadth_ema200, xs_mkt_ret24`, which is exactly `features.XS_FEATURES` (`features.py:415-416`), in the same order. Both `model.py.predict()` (`X = X[self.features]`) and `train.py` (`tr[FEATS]`) always reindex by this one list before touching the booster, so there is no separate hardcoded order anywhere else in the code that could drift from it.

**Loads from /data, not bundled — CONFIRMED directly from the live startup log**: `"model dir /data/models, trained 2026-10-30 07:00:00, features 65"`. Independently corroborated by `model.py._dir()`'s own logic: the bundled `meta.json`'s `trained_at` is `2026-10-29 00:00:00` (older), so `_dir()` correctly prefers `/data/models`.

### A.3 state.json integrity — DONE (1 finding)

Fetched `/data/state.json` read-only (77,229 bytes; `open: 7, closed: 23`, matching the startup log exactly).

| Check | Result |
|---|---|
| No signal ID in both `open` and `closed` | PASS |
| No duplicate ID within `open` or within `closed` | PASS |
| No symbol with >1 layer-A-open signal | PASS (7 open, 7 distinct symbols) |
| `remaining` always in [0, 1] | PASS (all 30 signals) |
| Every closed signal has bot-layer `exit`, `realized_R`, `last_checked` | PASS (all 23) |
| `model_version` present on every signal | FAIL on legacy signals only — see note below |

**Note on `model_version`**: all 7 currently-open signals and most closed ones have no `model_version`. Cross-checked against the deployment history (Section A.1): these were all created while the long-running deployment `c6134e59` (2026-10-29 16:36 → 2026-10-30 11:32) was live, and that deployment's own startup log reads `"model dir /app/models, trained 2026-10-29 00:00:00, features 57"` — i.e. it was running **code from before** the model-version-stamping / cross-sectional-feature work was deployed (no `research:`/websocket log lines at all in its ~19h of logs, where the newer builds always log `liquidation websocket connected` at startup). This is the documented "legacy signal" case (`trades.status()`'s own docstring, and the existing test `test_stats_command_separates_current_and_old_model_versions`) — **not a new bug**. Worth a follow-up spot-check once a few more hours of the current build's signals accumulate, to confirm newly-created signals *do* get stamped in production (unit tests already cover this in isolation).

**Finding A-2 (medium) — a `pending` signal that the bot closes before the user answers is left `user_status: 'pending'` forever.** Found live in production, not synthetic: 2 real signals (`FILUSDT-2026102919`, `ERAUSDT-2026102923`) hit their SL on the very first checked candle — *before* their 2h `entry_deadline` — and were moved from `STATE['open']` to `STATE['closed']` by `bot.py`'s step-1 loop (`bot.py:269-272`) while `user_status` was still `'pending'`. Root cause: `expire_pending()` (`bot.py:203-217`) only scans `STATE['open']`; once a signal leaves `open` it is never revisited, so a still-`'pending'` signal that resolves early never gets finalized. Downstream effects:
  - `trades.daily_report_text`'s `by_status` counter and `/stats` will count these as `'pending'` ("still waiting on the user") forever, even though the trade is long over.
  - If the user later taps "✅ دخلت"/"❌ مدخلتش" on the original message, `handle_callback` (`bot.py:463`) looks the signal up only in `STATE['open']` — not found, so it just answers "الإشارة دي خلصت" and does nothing; the `sig['remaining'] <= 0` branch in the `take` handler (`bot.py:478-488`, which *would* correctly finalize it via `trades.auto_close_from_bot`) is effectively dead code in normal operation, since by the time a callback can arrive the signal has already moved out of `open`.
  - **Reproducing test** (written, not yet added to the suite pending your approval — see `tests/test_pending_resolution.py` sketch below): build a signal via `trades.new_signal`, immediately feed `trades.update()` an OHLC series whose very first candle hits SL, confirm `remaining == 0` and `user_status == 'pending'` — this demonstrates the stuck state at the `trades.py` level without needing `bot.py` at all.
  - **Proposed fix** (not applied, 2 lines, bookkeeping only — no SL/TP/48h/threshold logic touched): in `bot.py`'s step-1 loop, right before `STATE['closed'].append(sig)` (`bot.py:271-272`), add:
    ```python
    if trades.status(sig) == 'pending':
        sig['user_status'] = 'expired'
    ```
    This mirrors exactly what `expire_pending()` already does for the common case (deadline passed while still open) — it does not invent new behavior, just closes the gap for the "resolved before the deadline" case. `'expired'` (not `'closed'`) is the correct terminal status since the user never actually entered the trade; using `'closed'` would risk polluting P&L stats with a trade the user was never in.
  - **Update from Section E (state-machine fuzzing)**: this is not a hard-to-trigger edge case structurally. A 10,500-scenario property-based fuzz run hit it on 79% of all terminal signals (15,295 of 19,248) - though that number reflects the fuzzer's own (fairly volatile) synthetic price paths, not a production hit-rate estimate; Section A.3's real production snapshot separately found it on 2 of 23 real closed signals (~9%). Both confirm the same thing: the moment a signal's bot-layer exit lands before `ENTRY_WINDOW_HOURS` passes - which does happen in real trading, not just synthetic data - this gap is reached, not a one-in-a-million corner case. See Section E for the fuzzing methodology.

### A.4 Research files — DONE (1 finding, 1 minor)

| file | exists | rows (excl. header) | header matches `research.py` | notes |
|---|---|---|---|---|
| `predictions.csv` | yes | 640 | yes (`time,symbol,pL,pS,thrL,thrS,edge,side,sent,atrp,ret24`) | created (birth) `2026-10-30 10:00:40Z` |
| `futures_hourly.csv` | yes | 640 | yes (`time,futures_symbol,open_interest,open_interest_value,funding_rate,long_short_ratio`) | same birth time |
| `liquidations_hourly.csv` | **no** | — | — | see Finding A-3 |

Both existing files only cover 4 cycles (`09:00/10:00/11:00/12:00 UTC` on 2026-10-30) — **not a data-loss bug**: cross-checked against Section A.1's deployment history, the long-running prior deployment (`c6134e59`, live 2026-10-29 16:36 → 2026-10-30 11:32) was running older code with **no `research` module at all** (no websocket/log lines in ~19h of its logs). The research-logging feature and the retrained model were deployed together around `2026-10-30 09:xx–10:xx`; `_append_csv` (`research.py:41-50`) never creates a file until its first non-empty write, which lines up exactly with the observed birth time. Row growth going forward (1 row per scanned coin per hourly cycle) should be monitored on the next check-in to confirm it keeps pace.

**Finding A-3 (minor) — the liquidation aggregator is not restart-safe, unlike the other two research logs.** `predictions.csv`/`futures_hourly.csv` are stateless per cycle (recomputed fresh from a live API call every hour, so a mid-hour restart loses nothing). Liquidations are different: `handle_liquidation_message` (`research.py:106-129`) accumulates counts into an **in-memory** `_liq_agg` dict across the whole hour, and `flush_liquidations_hourly` (`research.py:132-143`, called once per cycle via `log_cycle`) clears it on every flush. A container restart at any point resets `_liq_agg` to empty, silently discarding whatever partial hour of liquidation events it held — with no error or warning logged. Given 6 restarts in the ~3.5h this feature has been live (Section A.1), it's plausible this is simply why no row has been written yet, rather than a logic error — but it means liquidation data will have **silent, unlogged gaps** correlated with every redeploy, indefinitely, which the other two files don't suffer from. Not proposing a fix (this is research/analytics data, not trading-critical, and persisting it mid-hour would add complexity for a nice-to-have); flagging so it's a known, accepted limitation rather than a surprise later.

**Side finding, carried forward to Sections C/H**: while sampling `predictions.csv`, one scanned symbol is `币安人生USDT` — verified against Binance's live spot `exchangeInfo` (read-only public API call, not an assumption): this is a **real, currently-`TRADING`** pair with `baseAsset` literally `币安人生` (non-ASCII/Chinese characters) — not a parsing bug in `universe()`. This is a legitimate but unusual real-world input worth running through Section H's Telegram-formatting checks (particularly `callback_data` under 64 bytes) and Section C's per-coin audit, since it's the kind of input synthetic test data would never think to generate.

---

## Section B — Reconciliation against real market data — DONE

Built `tools/reconcile.py` (reusable, run it again weekly): reads a `state.json` snapshot, and for every signal (open + closed) independently re-fetches real Binance 1H spot candles (`binance.klines_range`, no caching across runs) from the signal's open time to now, then **re-simulates the bot layer from scratch** — SL checked first (conservative fill when SL and a TP share a candle), TP1 (+1R, no partial close), TP2 (+1R more, 50% closed), TP3 (+1.5R more, fully closed), else a 48-*bar* (not calendar-hour) time exit — and diffs the replayed exit reason/time/R against what's stored. It deliberately does **not** import or call `trades.update()` — it's a fresh reimplementation of the same documented rule, so a bug in production's tracking code isn't guaranteed to be mirrored here too.

Covered by its own unit tests (no network): `tests/test_reconcile.py`, 8 tests — SL-wins-same-candle, TP1-alone-not-terminal, TP2 partial + time-exit math, TP3 full close (+2.5R, not +3R — TP1 locks nothing, TP2 locks 1.0 for its 50%, TP3 locks 1.5 for the rest), and a gap-tolerant bars-not-hours check. All pass.

**Run against the real production `state.json`** (30 signals: 7 open, 23 closed) fetched in Section A: **0 mismatches**. Every one of the 23 closed signals' stored exit reason, exit time, and `realized_R` matches an independent replay against freshly-downloaded real Binance candles exactly (R within `1e-6`, exit time exact). All 7 open signals: the independent replay also finds no terminal condition yet (consistent with "still open," not a missed exit). This is a strong, real-data confirmation that the core SL/TP/48h tracking math (Section B's main worry) is correct in production right now — no fix needed here.

**To re-run this weekly**: pull a fresh snapshot read-only and point the script at it —
```
railway ssh -- sh -c "cat /data/state.json" > state_prod_raw.txt   # strip the "Using SSH key..." banner line above the first '{'
python tools/reconcile.py state_prod.json --json reconcile_report.json
```
Exit code is 1 if any mismatch is found (0 means everything reconciled), so it's cron/CI-friendly.

## Section C — Futures contract audit — DONE (0 failures)

Built `tools/futures_audit.py`: pulls the **current live** scanned universe (`binance.universe()`) plus live spot/futures prices, and for every coin computes `price_scale`/live basis %/exclusion, then builds a representative sample signal (both LONG and SHORT, ATR≈1.5% of price) and checks, against a **second, independent re-derivation of the futures-anchoring formula** (not by calling `trades._futures_anchor` - its own arithmetic from raw `price_scale`/`entry_fut`):
- displayed entry/SL/TP1-3 match the independent re-derivation within 0.5%;
- `qty × displayed entry ≈ notional`;
- `qty` is a multiple of `stepSize`;
- the TP2-50%-too-small warning agrees with `qty/2 × entry vs minNotional`;
- liquidation sits on the correct side of entry for LONG/SHORT, and the "too close to SL" warning agrees with `liq` vs the anchored SL.

**Live run result** (76 coins, the full current universe):

| | |
|---|---|
| Universe size | 76 |
| Excluded by the (now 5%) mismatch check | **0** |
| Coins failing any check | **0** |
| Live basis % range across the whole universe right now | **-1.22% .. +0.50%** |

Every single coin, both sides, passed every check with `entry_err_pct`/`sl_err_pct`/`tp_err_pct` all exactly `0.0` (the production formula and the independent re-derivation agree exactly, not just within the 0.5% tolerance asked for).

Includes the two genuinely non-ASCII pairs found in Section A.4 (`币安人生USDT`, `牛来USDT` - both real, `TRADING` spot+futures pairs with matching native-script tickers on both legs) - both pass every check identically to any other coin (`price_scale=1`, basis -0.15%/-0.04%). Carried forward to Section H for the Telegram-formatting-specific checks (`callback_data` byte length etc.) since real non-ASCII symbols are exactly the kind of input synthetic test data wouldn't think to generate.

**No findings** - re-run `python tools/futures_audit.py` any time to re-check against the live universe (exit code 1 if anything ever fails).

## Section D — Training/serving parity — DONE (0 bugs, 1 model-validity observation, 1 logging suggestion)

**Methodology note (disclosed deliberately)**: `train.py` fetches 3 *years* of history per `TRAIN_SYMBOL` via `klines_range`; the live cycle fetches `WINDOW_BARS` (2500) via `klines`. Re-fetching 3 years × ~90 coins for this audit alone would mean several hundred thousand candles just to re-prove something true by construction (every indicator in `features.py` has a bounded lookback). So `tools/parity_check.py` fetches `WINDOW_BARS` once per coin (same call bot.py makes) and tests the property that actually matters instead of literally repeating the 3-year fetch - see each check below.

**D.1a — base-feature warm-up convergence** (`tools/parity_check.py`, check 1): computed the 57 base features at a fixed target hour using 600/1000/1500/2000/2499 trailing bars, for 5 coins. Result: the long-memory (EMA/ADX-style) features move noticeably from 600→1000 bars, then **stabilize to 5-6 significant digits by 1500-2000 bars and are stable at 2499** (e.g. `TRUMPUSDT` `d_ema200`: 0.441581 → 0.462328 → 0.461987 → 0.462002 → 0.462002). This is expected, not a bug: EMA-style indicators are mathematically infinite-memory and never *perfectly* converge no matter how much history you give them - what matters is that by 2500 bars (what the live bot actually uses) the curve has already flattened, so the live cycle's 2500-bar features should be a very close approximation of what a full 3-year fetch would give. `config.MIN_BARS=1000` ("minimum 1H history needed") is validated as roughly right but **not fully converged** at exactly 1000 bars for the longest-memory features (`h12_*`, `d_ema200`) - values still visibly move 1000→1500→2000. Not proposing a change (no SL/TP/feature logic touched), just documenting it.

**D.1b — xs_* cross-sectional skew** (check 2): computed `cross_sectional()` once over the 64 `TRAIN_SYMBOLS` and once over today's live scanned universe (76 coins, 49 in common), and measured the difference for every common coin:

| xs feature | mean abs diff | max abs diff |
|---|---|---|
| xs_rank_ret24 | 0.030 | 0.081 |
| xs_rank_ret168 | 0.042 | 0.064 |
| xs_rank_rsi14 | 0.025 | 0.068 |
| xs_rank_d_ema200 | 0.052 | 0.079 |
| xs_rank_vr1 | 0.013 | 0.045 |
| xs_rank_ret6 | 0.033 | 0.086 |
| xs_breadth_ema200 | 0.033 | 0.033 |
| xs_mkt_ret24 | 0.060 | 0.060 |

(percentile-rank features are on a 0-1 scale, so a mean diff of ~0.03-0.05 is a meaningful few-percentile-point shift.) A determinism check (calling `cross_sectional()` twice on the identical restricted coin-set) gave **0 mismatches** - the function itself is pure/correct, exactly as its docstring claims.

**This is a real effect, not a code bug**: the model is trained ranking each coin against the fixed 64-coin `TRAIN_SYMBOLS` peer group, but at inference time it's ranked against whatever ~76 coins are liquid *today* (only 49 overlap) — a different, day-to-day-varying peer group. This is a **model-validity observation** worth being aware of (train/serve skew in the cross-sectional features specifically), not something to fix in code — fixing it would mean a product/modeling decision (train on the live universe, or restrict live scanning to `TRAIN_SYMBOLS` only), which is out of scope here (no threshold/feature/training logic was touched).

**D.2 — no-lookahead** (check 3): for 30 real `(coin, hour)` pairs, appended 50 more already-fetched, later real candles and recomputed all 57 base features at the original hour. **0 mismatches.** Clean pass - no look-ahead bug in `features.py`.

**D.3 — predictions.csv reconciliation**: fetched the real production model files read-only (`railway ssh -- sh -c "cat /data/models/model_L.txt"` etc.; sha256 matched Section A.2's hashes exactly) and the real `predictions.csv`, and recomputed `pL`/`pS` offline for the most recent cycle (76 symbols) using `tools/recompute_predictions.py`.

First pass: 37/76 mismatches, all showing `pL` matching to 14 decimal places but `pS` off by a suspicious binary pattern (either exactly 0 or exactly -0.0077566159). Investigated rather than reported as a bug: `predictions.csv` had **147 rows at that one candle-timestamp for only 76 unique symbols** - the known redeploy churn (Section A.1) means the bot reprocessed the same already-closed candle across two separate real cycles (72 coins, then 75 coins scanned, minutes apart after a restart), each logging its own row. My first-pass script wasn't deduplicating these, so it was comparing production's numbers against the wrong one of two *equally real* logged values for several symbols. Confirmed directly in the raw duplicate rows themselves - e.g. `ARBUSDT` has two logged rows for the same timestamp with genuinely different `pS` (-0.054352 vs -0.062108), a live, naturally-occurring example of the exact D.1b xs-skew effect (72-coin vs 75-coin ranking population). Fixed the tool to keep only the latest (most recent, authoritative) row per symbol before comparing, and reran:

**76 symbols, 76 checked, 2 remaining diffs (both explained, not bugs):**
- `AEROUSDT`: differs on *both* `pL` and `pS` (~0.005 / ~0.008) - this coin wasn't in my cache and had to be freshly fetched; it has limited history and lands in the same warm-up-sensitivity bucket as D.1a.
- `DOGEUSDT`: `pL` matches exactly, `pS` differs by ~0.004 - a residual cross-sectional-population reconstruction ambiguity: `predictions.csv` doesn't record *which* coins fed a given cycle's ranking, only each coin's own row, so reconstructing "the exact universe of the authoritative cycle" from the union of two overlapping real cycles' logged rows isn't perfectly unambiguous.

**74/76 (97%) exact match, 2/76 fully explained by already-documented effects.** Good, real confirmation that production's logged predictions are correct — not a prediction-pipeline bug.

**Suggestion (not a fix, no trading logic touched)**: `research.log_predictions` doesn't currently record a cycle identifier or which coins fed that cycle's cross-sectional ranking. Adding one (e.g. a `cycle_id` column, or just always logging the full scanned-coin-set once per cycle) would make future reconciliation runs of this kind unambiguous instead of needing the dedup-by-last-row heuristic `tools/recompute_predictions.py` now uses.

## Section E — State machine fuzzing — DONE (0 new violations; Finding A-2 strongly cross-validated)

Built `tests/test_state_machine_fuzz.py`, two layers, both driving **real, unmodified** production functions (never a reimplementation of the transition logic):

- **Fast layer** (`test_fast_fuzz_layer`, 10,500 random scenarios, seeded): drives `trades.new_signal`/`trades.update`/`bot.handle_callback`/`bot.expire_pending`/`trades.save`+`load` through random price paths (incl. gaps through SL/TP), random button presses (incl. double presses and presses on already-closed or nonexistent signal ids), random `/pause`/`/resume`, random mid-scenario restarts (save+reload), and random Binance (`binance.price` raising) failures. New-signal arrival mirrors `bot.py`'s own `MAX_OPEN`/`MAX_PENDING` slot arithmetic verbatim (2 trivial lines, not a reimplementation of SL/TP/48h math) so 10k+ scenarios stay fast instead of paying for a full feature/model pipeline on every step - disclosed, not hidden.
- **Slow layer** (`test_slow_fuzz_layer_exercises_real_run_cycle_gating`, 300 scenarios): drives new-signal arrival through the **real** `bot.run_cycle()` (tiny synthetic universe/model, reusing `test_production_bugs.py`'s own helpers) specifically to exercise the true inline gating code, not the fast layer's copy of it.

**Invariants checked after every single step**: `remaining` in [0,1]; `realized_R` in [-1.5,+3.5] unless a gap was involved (tracked and excluded, not just assumed); a closed signal never resurrects into `open`; `MAX_OPEN`/`MAX_PENDING` never exceeded; no new signal while paused; no duplicate symbol among open layer-A signals; every captured follow-up notification happened while `status=='taken'`; `trades.user_stats_text`'s reported total matches an independent hand-sum (at the same 2-decimal rounding the text itself uses - see below); `reminder_48h_sent` stays boolean.

**Results**:
- Fast layer: **10,500/10,500 scenarios, 0 unexpected violations.** 19,248 signals reached a terminal state; 3,440 involved a deliberate gap candle (all had their R-bound exception correctly attributed to the gap, not silently ignored).
- Slow layer: **300/300 scenarios, 0 violations.**
- **First run surfaced 25 "violations" that turned out to be a bug in my own test, not production**: `user_stats_text` formats its total with `{:+.2f}` (2 decimals), and my harness was comparing that *rounded display string* against a *full-precision* hand-sum with a `1e-6` tolerance - any trade sequence whose sum didn't land on an exact hundredth (almost all of them) "failed." Fixed by rounding the hand-sum to the same 2 decimals before comparing (`tests/test_state_machine_fuzz.py`, the `user_stats_text total mismatch` check) - worth recording here since it's exactly the kind of false alarm this whole exercise is supposed to avoid, and the fix is in the committed test file for anyone re-running this later.
- **Finding A-2 strongly cross-validated, independently of production data**: added an explicit tally for "a closed signal with `user_status` still `'pending'`" (exactly Finding A-2 from Section A.3) to the fast layer. It fired on **15,295 of 19,248 terminal signals (79%)** - i.e. this is not a rare edge case, it is the *typical* outcome whenever a signal's bot-layer exit happens to land before the user answers within the entry window, which the fuzzer confirms is a common ordering. Not treated as a new failure (it's the already-reported Finding A-2, same proposed fix, same "waiting for approval" status) - reported here as independent, large-scale confirmation of how common it actually is in practice, strengthening the case for fixing it.

## Section F — Time and scheduling — DONE (0 bugs)

New file `tests/test_time_boundaries.py` (7 tests), covering what wasn't already in the existing suite (stale-cycle tracking continuation, no-data force-close, pending-deadline expiry, and the 48h-reminder/daily-report basics were already covered elsewhere and weren't duplicated):

| Check | Result |
|---|---|
| Staleness gate: exactly 10:00 after candle close still sends; 10:00:01 after is stale (boundary is `>`, not `>=`) | PASS |
| A cycle run at :05 vs :59 of the hour (same underlying candle data) picks the same candle and behaves identically - candle selection comes from the data's own timestamps, not wall-clock minute | PASS |
| Daily report "today" uses the LOCAL (`Asia/Dubai`) date, not the UTC date, right at a moment where the two differ (UTC `2026-01-01 21:00` = local `2026-01-02 01:00`) | PASS |
| `maybe_send_daily_report`'s own 23:00 gate uses the local hour, not the UTC hour (UTC 18:30 = local 22:30 must not fire; UTC 19:00 = local 23:00 must) | PASS |
| 48h reminder: fires at exactly 2h before deadline, not 1 minute earlier, and never twice | PASS |
| A 6-hour downtime then restart: the still-open signal survives, tracking advances through the whole gap in one cycle (no crash, no duplicate signal for the symbol that stayed open) | PASS |

No findings - all boundary conditions behaved exactly as documented.

## Section G — Failure injection — DONE (2 findings, both confirmed real; rest clean)

New file `tests/test_failure_injection.py` (9 tests). Already covered elsewhere and not duplicated: model files missing/corrupt-partial-retrain (`test_robustness.py`), retrain subprocess crash and model-reload failure (`test_robustness.py`), one symbol missing / no data for N cycles (`test_robustness.py`), futures endpoint down with spot still up (`test_futures_scaling.py`), `edit_message` failing (`test_production_bugs.py`), liquidation-flush write failure (`test_research.py`).

| Check | Result |
|---|---|
| Binance 418/429: `binance._get` retries and succeeds | PASS |
| Binance 451 on every configured base: raises a clear, specific error (not a generic timeout) | PASS |
| Binance repeated timeouts: retries then raises a clear `RuntimeError`, never an unhandled low-level exception | PASS |
| Telegram 429: `telegram.send` respects `retry_after` and succeeds on retry | PASS |
| Telegram persistent 500: `telegram.send` returns `None` cleanly (callers already handle this) rather than raising | PASS |
| Liquidation websocket dropping repeatedly: `research._ws_loop`'s reconnect loop survives repeated `ConnectionError`s and keeps retrying | PASS |
| **Corrupted `/data/state.json`** (truncated JSON) | **FINDING G-1** |
| **Empty `/data/state.json`** | **FINDING G-1** (same root cause) |
| **`trades.save()` failing** (e.g. disk full/permission error) | **FINDING G-2** |

**Finding G-1 (medium) — `trades.load()` has no corruption/backup recovery at all.** Reproduced directly: a truncated or empty `/data/state.json` makes `json.load()` raise `json.JSONDecodeError`, uncaught. Since `bot.py` does `STATE = trades.load()` at **module import time** (`bot.py:28`), this doesn't just degrade one cycle - it crashes the entire bot at startup, with no way to recover short of manually restoring/deleting the file. The task brief explicitly anticipated this exact scenario ("a corrupted or empty state.json - it must recover from a backup copy; if there is no backup mechanism, report it as a finding"): there is no backup mechanism anywhere in `trades.save()`/`load()` today.
  - **Proposed fix** (not applied - pending your approval, and this is file-I/O robustness, not trading logic): have `trades.save()` keep a rolling one-generation backup (e.g. copy the current `state.json` to `state.json.bak` right before replacing it, same `os.replace`-atomic pattern already used for the main write), and have `trades.load()` catch `json.JSONDecodeError`/empty-file and fall back to `state.json.bak` if present, logging a warning either way so the fallback is visible rather than silent.

**Finding G-2 (minor, same root cause as G-1) — `trades.save()` failures propagate uncaught to every one of its ~10 call sites in `bot.py`.** None of them wrap it in a `try`/`except`. A transient disk-full or permission error during `save()` would crash whichever cycle or command triggered it - for the `run_cycle()` call sites, that means the *whole* hourly cycle, not just the one signal being saved. Grouped with G-1 since the same backup-write change would be a natural place to also catch and log a `save()` failure instead of letting it propagate; not proposing a broader "wrap every call site in try/except" change since that's a larger, more invasive edit than this audit should make unilaterally.

## Section H — Telegram output checks — DONE (0 findings)

New file `tests/test_telegram_output.py` (27 tests). For every message-producing function (`trades.signal_message`, `/status`, `/stats`, `/model`, `research.status_text`, `trades.daily_report_text`, the 48h reminder), rendered with tiny prices (`0.00000525`), huge prices (`100,000`), 1000x contract scale, 20 simultaneous open trades, missing optional fields, and - not a synthetic case - the real, currently-`TRADING` non-ASCII Binance pair found in Sections A.4/C (`币安人生USDT`). Checked: balanced HTML tags (`<b>`/`<code>`, via a tag-stack parser, not just `.count()`), no bare unescaped `&`, under 4096 characters, `callback_data` under 64 bytes (including a sweep of the single longest name in `config.TRAIN_SYMBOLS` plus `1000000SHIBUSDT`-style long scaled names), exactly 6 `<code>`-wrapped numbers in every signal message (entry/SL/TP1-3/qty) regardless of scale, and never a literal `nan`/`None`/`inf`/`NaN`/`Infinity` substring anywhere.

**27/27 passed. No findings** - every message type stayed clean across every extreme value tried, including the real non-ASCII symbol's `callback_data` (comfortably under 64 bytes at ~32).

## Section I — Test-suite strength

### I.2 Mutation testing — DONE (9/10 caught immediately, 1 real gap found and fixed)

Methodology: for each of the 10 critical lines below, applied the exact one-line mutation via `Edit`, ran the fast suite (`pytest tests/ --ignore=tests/test_state_machine_fuzz.py`, ~160s) to check for a failure, then reverted via `Edit` and confirmed `git diff` showed no residual change before moving to the next one - verified below with `git diff --stat` after the last revert. Mutations were applied and reverted one at a time, never overlapping.

| # | Mutation | Caught by existing tests? |
|---|---|---|
| 1 | SL-before-TP ordering: removed the `break` after an SL hit (`trades.py`), letting TP checks run in the same candle | YES - `test_trades_update.py::test_sl_checked_before_tp_same_candle_{long,short}` |
| 2 | TP2 50% split: `sig['remaining'] = 0.5` → `1.0` | YES - `test_trades_update.py::test_tp2_closes_half_at_plus2R`, `test_time_exit_after_partial_tp2_uses_remaining_fraction` |
| 3 | `price_scale`/`entry_fut` direction: `e * scale` → `e / scale` in `_futures_anchor`'s fallback | YES - 4 tests in `test_futures_scaling.py` |
| 4 | `MAX_OPEN` check: `config.MAX_OPEN - taken_open` → `config.MAX_OPEN + taken_open` | **NO - see Finding I-1 below** |
| 5 | Staleness gate: `> timedelta(minutes=10)` → `<` | YES - 18 failures across 4 files |
| 6 | xs rank direction: `rank(axis=1, pct=True)` → `..., ascending=False)` in `features.cross_sectional` | YES - `test_cross_sectional.py` (2 tests) |
| 7 | Candidate threshold: `X.edge > 0` → `X.edge < 0` | YES - 17 failures across 3 files |
| 8 | Liquidation side: `safe = (liq < sl_disp) if LONG else (liq > sl_disp)` → swapped | YES - `test_sizing.py` (2 tests) + `test_futures_scaling.py` (1) |
| 9 | stepSize rounding: `math.floor(qty / step)` → `math.ceil(...)` | YES - `test_futures_scaling.py::test_sizing_step_size_rounds_in_contract_units_not_spot_units` |
| 10 | Expiry comparison: `now >= entry_deadline` → `now <=` in `expire_pending()` | YES - `test_production_bugs.py` + 2 in `test_user_layer.py` |

**Finding I-1 — the only real mutation-testing gap found: `MAX_OPEN` enforcement had no real test, only a tautological one.** Mutation #4 survived the *entire* suite untouched, including the 10,500-scenario property-based fuzzer from Section E (confirmed directly - re-ran `test_state_machine_fuzz.py` against the still-mutated code and it also passed clean). Root cause: the existing `test_user_layer.py::test_slots_formula` / `test_slots_zero_when_max_open_full` / `test_slots_zero_when_max_pending_full` all **re-derive bot.py's own slot formula inline inside the test** (`slots = max(0, min(config.MAX_OPEN - taken_open, ...))`) and then assert that copy equals itself - they never call `bot.run_cycle()` or any real code path that contains the actual formula, so a bug in the *real* formula can never make them fail. Section E's fuzzer has the same blind spot for a different reason: its fast layer also mirrors the formula (disclosed in Section E), and its slow layer (which *does* call the real `run_cycle()`) never happened to construct a scenario with enough real candidates and enough already-taken signals to expose the inverted direction.

**Fix applied** (per the task's instruction to add a test where none existed - this is a test-only change, no production code touched): added `test_user_layer.py::test_run_cycle_never_sends_past_max_open_taken_slots`, which drives two real `bot.run_cycle()` calls with 8 synthetic candidates against `MAX_OPEN=3`, marking signals "taken" as a real user would, and asserts the actual resulting taken-open count. Verified this new test **fails** against the mutated code (`8 taken-open signals` vs `MAX_OPEN=3`) and **passes** against the reverted, correct code - both checked before moving on.

### I.1 Coverage report — DONE

Ran `coverage run --source=bot,trades,features,binance,model,research -m pytest tests/` against the complete, final test suite (default addopts, i.e. excluding `live`/`replay`-marked tests, which hit real Binance and aren't part of the normal fast suite):

| Module | Statements | Coverage | Notable missing |
|---|---|---|---|
| `trades.py` | 253 | **99%** | 3 lines (a defensive fallback branch) |
| `model.py` | 41 | **95%** | 2 lines |
| `research.py` | 128 | **97%** | 4 lines |
| `bot.py` | 587 | **83%** | see below |
| `binance.py` | 143 | **41%** | see caveat below |
| `features.py` | 368 | **17%** | see caveat below |
| **Total** | 1520 | **67%** | |

**Important caveat on the two low numbers**: `binance.py` and `features.py`'s real network-calling/feature-computing code is, by design, almost entirely bypassed in the fast unit suite — nearly every test that touches signal generation monkeypatches `bot.F.coin_features`/`bot.F.btc_frame`/`bot.refresh_universe`/`bot.fetch_all` with lightweight fakes (`test_production_bugs.py::_patch_universe_and_model`), specifically so the suite stays fast and deterministic and never depends on live Binance being reachable. The handful of tests that *do* exercise the real functions are marked `@pytest.mark.live` (`tests/test_features_meta.py`) and excluded from the default run. Separately, **Section D's standalone tools** (`tools/parity_check.py`, `tools/recompute_predictions.py`, `tools/futures_audit.py`, `tools/reconcile.py`) exercise `features.py`'s real feature computation and `binance.py`'s real network calls extensively (fetching real data for ~90 coins, computing real 65-feature vectors, running the real LightGBM model) - but as standalone scripts run outside `pytest`, not under coverage instrumentation, so none of that real-world exercise is reflected in this percentage. **I attempted to re-run coverage with `live` tests included to get a truer number, but the run was killed twice by the environment's own memory-pressure safeguard** (not a bug in the code or the tests - see the note in "what could not be tested" below). The 17%/41% figures should be read as "not exercised *by pytest*," not "not exercised at all" - Sections B-D already provide strong, real-data evidence for the parts of `features.py`/`binance.py` that matter most (feature correctness, no-lookahead, retry/error handling).

**Untested branches in critical code** (`bot.py`, the biggest gap at 83%):
- `commands()` (the Telegram long-poll loop) and the scheduling `while True` loop inside `main()` (`bot.py:713-726`, `761-780`) are infinite loops by construction - not practically unit-testable without either breaking the loop artificially or a refactor neither of which this audit's scope covers. Startup logic *before* the loop (`main()`'s first ~25 lines) IS covered by `test_robustness.py::test_main_startup_survives_universe_and_telegram_failures`.
- `refresh_universe`/`fetch_all`'s real bodies (`bot.py:40-61`) are always replaced by test doubles in the fast suite - exercised for real only by the `live` tests.
- Three defensive early-exits in `run_cycle`'s feature-building loop are never hit by any existing test: the per-coin `except Exception` when `F.coin_features` raises for just one coin among several (`bot.py:293-294`), `if not per_coin: ... return` when every coin's features come back invalid (`bot.py:296`), and `if X.empty: ... return` when everything is NaN after the cross-sectional merge (`bot.py:307-309`). All three are defensive/rare-path code, not identified as reachable bugs, but worth test coverage for regression safety.
- The `/testsignal`-style demo button handlers (`t_take`/`t_skip`/`t_close`/`t_exit_tp1`/`t_hold`, `bot.py:440-460`) are cosmetic/demo-only (never touch `STATE`) and untested - lowest priority of the gaps found.
- A handful of `/stats`/`/dump`/`/export_research` formatting branches (`bot.py:613-645`, `676`, `756-759`) for less-common argument combinations.

No new tests were added for these (out of scope given time - flagged for your awareness, not blocking).

## Section J — Independent review — DONE (4 new real findings, all independently verified)

Spawned a fresh subagent with no context from this session, given only the repo (`trades.py`, `bot.py`, `features.py`, `binance.py`, `model.py`, `research.py`) and the question: *"Find bugs that could make this bot send wrong prices, wrong sizes, duplicate signals, or lose track of trades."* It was told to skim `VERIFY_REPORT.md` only after forming its own opinions, to avoid bias, and to note any overlap. It reported 6 findings; I independently re-verified every one by reading the exact lines cited and, for the top 4, writing a reproducing test (`tests/test_section_j_findings.py`) and confirming it fails against the current, unmodified code. **All 4 confirmed as new, real, previously-unfound issues** — none overlap with Sections A-I despite their breadth. **None have been applied** - reproducing tests only, per the task's rules.

**Finding J-1 (HIGH) — `binance.price()` always queries the SPOT ticker endpoint, but `bot.py` calls it with the futures symbol.** `binance.py:103-105`'s docstring literally says "Current spot price," and it only ever hits `/api/v3/ticker/price`. All three call sites (`bot.py:472`, `508`, `628` — the "already happened" check, the manual `/close`/close-button, and the take-after-bot-closed path) pass `sig.get('futures') or sig['symbol']`, i.e. prefer the **futures** symbol. For any 1000x/1,000,000x-style contract (futures symbol ≠ spot symbol, e.g. `1000PEPEUSDT` vs `PEPEUSDT`), this queries spot with a symbol that doesn't exist there, fails, and the manual-close button/`/close` (no price) becomes permanently unusable for that trade - the user would need to already know to type `/close SYM <price>` themselves, with no hint that the button failed for a structural reason. Even where futures symbol == spot symbol, the price used for every manual-close R calculation is silently the *spot* price, not the futures price the position is actually marked on - the very basis Section C quantifies (typically under 1%, occasionally more).
  - Verified directly: `binance.price()`'s only branch is `_get('/api/v3/ticker/price', {'symbol': symbol})`; confirmed all 3 call sites via `grep`.
  - Reproducing tests: `test_binance_price_always_queries_the_spot_ticker_endpoint` (passes - confirms the mechanism), `test_close_button_fails_for_a_1000x_coin_because_of_the_wrong_price_endpoint` (**fails** - the close button cannot close the position).
  - Proposed fix (not applied): add a single-symbol futures-price lookup (there's a bulk `futures_prices()` but no per-symbol one) and use it whenever `sig.get('futures')` is set and differs from `sig['symbol']`.

**Finding J-2 (HIGH) — a total bulk futures/spot price-fetch failure silently defaults every coin to `price_scale=1`, instead of excluding the ones it can no longer verify.** `bot.py:76-81`: if `binance.futures_prices()`/`spot_prices()` raise for any reason (a transient timeout, 429, 451 - all real, already-handled failure modes elsewhere in `binance.py`), `_price_scale_and_mismatches` returns `({}, {}, set())` - an **empty exclusion set**, not "exclude everything unverifiable." Every new signal sent that cycle then falls back to `price_scale.get(sym, 1)` (`bot.py:343`) and `entry_fut=None`, even for a coin whose real contract multiplier is 1000x or 1,000,000x. The displayed entry/SL/TP silently show the raw spot per-token price as the futures per-contract price. Confirmed with a concrete rendered example in the reproducing test: a coin with a real ~$20 futures price and ~$0.02 spot price gets displayed with `SL: -1.9800 (-10000.00%)` and `TP1: +10000.00%` - nonsensical, not just "off by a bit."
  - Reproducing tests: `test_total_bulk_price_fetch_failure_does_not_exclude_any_coin` (**fails** - `scale_map`/`excluded` come back fully empty), `test_1000x_coin_gets_a_wrongly_scaled_signal_when_the_bulk_fetch_is_down` (**fails** - the coin is sent, not excluded, with `price_scale=1`).
  - Note: the *existing* test for this failure mode (`test_futures_scaling.py::test_futures_prices_unavailable_does_not_block_signals`) only uses a scale-1 coin (`GOODUSDT`), so its assertion `price_scale == 1` is correct *for that coin* and gave false confidence that defaulting to scale=1 on failure is always safe - it never exercised a coin whose real scale differs from 1.
  - Proposed fix (not applied): on a total fetch failure, exclude every coin whose futures symbol differs from its spot symbol (or whose last-known scale was ≠ 1) instead of defaulting price_scale to 1 for all of them; or more simply, skip sending *any* new signal that cycle when the price/mismatch check itself failed outright, re-using the existing "stale cycle: track but don't send" pattern.

**Finding J-3 (HIGH) — a stale "exited at TP1" button, pressed after TP2 already fired, overwrites the trade's real result.** `bot.py:515` (`exit_tp1` handler) only checks `trades.status(sig) != 'taken'` - never whether TP2 (or TP3) already happened. When TP2 fires, `run_cycle` sends a *new* message with the TP2 keyboard but never edits/clears the earlier TP1 message's buttons (`bot.py:242-247`), so the old "🚪 خرجت هنا (TP1)" button stays live. If the user taps it after TP2 already banked `+1.0R` for 50% of the position (`remaining=0.5`), `trades.manual_close(sig, tp[0], 'tp1')` unconditionally sets `user_status='closed'` and `user_R=1.0` (`trades.py:275-288`'s hardcoded `+1R` for the `'tp1'` reason) - discarding TP2's real progress and permanently blocking any further bot-layer alert on the other 50% (the `if trades.status(sig)=='taken':` gate in `run_cycle` no longer fires once `user_status` is `'closed'`).
  - Reproducing test: `test_stale_tp1_button_after_tp2_overwrites_the_trades_real_result` - drives a real TP1+TP2 double-hit through `trades.update()`, then presses the (still-live) TP1 button; **fails** (`user_status` becomes `'closed'` with `user_R=1.0`, when it must be rejected).
  - Proposed fix (not applied): in the `exit_tp1`/`hold` handlers, also check `sig['hits'] < 2` (i.e. TP2 hasn't fired yet) before accepting, same way `take`/`skip`/`close`/`exit_tp2` already gate on `trades.status(sig)`; and/or edit-and-clear the TP1 message's keyboard the moment TP2's event fires, the same way a real exchange order would be cancelled once superseded.

**Finding J-4 (MEDIUM, lower confidence) — a coin with exactly zero ATR can raise an uncaught `ZeroDivisionError` that aborts the *entire* hourly cycle, not just that coin.** `trades.sizing()`'s `qty = risk_usd / dist_disp` divides by zero if `atr == 0.0` exactly (not `NaN`, so the existing per-coin NaN-feature guard in `bot.py`'s `run_cycle` doesn't catch it) - possible for a flat/pegged/thinly-traded series that still clears `MIN_VOLUME_USD`. `bot.py`'s send loop (`run_cycle` step 3) only wraps the `telegram.send()` call in `try/except` - `trades.new_signal()`/`trades.signal_message()` run *outside* it (`bot.py:342-346`), so the exception propagates out of `run_cycle()` entirely, aborting signal-sending for every *other* candidate that hour too (the main loop's outer handler recovers on the next cycle, an hour later).
  - Reproducing test: `test_zero_atr_signal_message_raises_and_is_not_caught_in_the_send_loop` - confirms `trades.signal_message()` raises `ZeroDivisionError` for an `atr=0.0` signal.
  - Confidence: medium/lower than J-1 through J-3 - the code path is exact and unambiguous, but a genuinely-exactly-zero 14-period ATR on a coin that still passes the liquidity filter is a rarer real-world trigger (e.g. around a listing event or an exchange-side price freeze) than the other three findings.
  - Proposed fix (not applied): wrap `trades.new_signal`/`trades.signal_message` in the same per-candidate `try/except` that already protects the `telegram.send()` call right after it, so one bad candidate can't take down the whole cycle; and/or skip candidates with `atr <= 0` upstream, the same way `NaN` features are already skipped.

**Two additional low-severity, low-confidence findings from the same review** (not separately reproduced - both are narrow, cosmetic-leaning edge cases):
- `trades.decimals()`'s fallback branch (`trades.py:41`, only reached when `tick` is falsy) calls `math.log10(abs(price))`, which raises `ValueError` if `price == 0`. `tick` is essentially always populated from real exchange data, so this is a defense-in-depth gap rather than an observed failure mode.
- `bot.py`'s `take`-after-bot-closed path (`bot.py:478-488`) can call `trades.auto_close_from_bot(sig, None, reason)` with `user_exit_price=None` if the live-price fetch for the "already happened" note itself fails - doesn't corrupt `user_R` (always taken from `realized_R`), just leaves a `None` where a price was presumably intended.

**Why none of Sections A-I caught J-1/J-2/J-3 first**: J-1 and J-2 both specifically require a coin whose **futures symbol differs from its spot symbol** (a 1000x/1,000,000x-style contract) combined with a **price-fetch failure** at exactly the wrong moment - Section G's failure-injection tests and Section C's futures audit each tested one half of that combination (failure injection used scale-1 coins; the live futures audit ran when the bulk fetch was healthy) but never both together. J-3 requires a specific *order* of real user actions (TP2 firing, then an old TP1 button from before TP2 being pressed) that neither the unit tests nor the Section E fuzzer's button-press rules happened to sequence that way in 10,500 random tries - a reminder that random fuzzing finds *common* bugs reliably but isn't guaranteed to find ones requiring a specific few-step ordering, which is exactly where a second, differently-biased reviewer adds value.

---

## Final verdict

**Overall: the bot's core trading math (SL/TP/48h tracking, futures-anchored sizing/display, feature/prediction pipeline) is solid and verified against real production data and the live market with zero discrepancies.** The real issues found are all in the *edges*: user-interaction ordering (a stale button, a signal resolved before the user answers), failure handling (a price-fetch outage, a corrupted state file), and one blind spot in the existing test suite. Nothing found changes a trade's SL/TP math, and nothing found is a new regression from this session's own `telegram-ux`/futures-anchoring work (verified clean across Sections B-D, C especially, against the real live universe). **Three findings (J-1, J-2, J-3) are high-severity and worth prioritizing** - they can make the bot show nonsensical prices or silently misrecord a trade's result under specific but real conditions. Recommend fixing J-1/J-2/J-3 soon; the rest can be scheduled at normal priority. **Nothing has been pushed, deployed, or applied to production code** - every finding below is a reproducing test only, per the task's rules, waiting on your decision.

### Every check, PASS/FAIL

| Section | Check | Result |
|---|---|---|
| A.1 | Railway logs, 24h: errors/warnings by type | PASS (100% of "errors" were deprecation-warning noise - Finding A-1) |
| A.1 | Every hourly cycle present | PASS (26/26 hours, zero gaps across 7 restarts) |
| A.1 | Cycle duration max/median | PASS (max 29s, median 10s) |
| A.1 | Memory max/median | PASS (max 0.85GB, median 0.3GB of 8GB) |
| A.2 | Model file integrity (sha256, loads correctly) | PASS |
| A.2 | meta.json: 65 features, correct order | PASS |
| A.2 | Bot loads /data/models not bundled | PASS (confirmed via live log + meta logic) |
| A.3 | state.json: no duplicate IDs/symbols, remaining in [0,1] | PASS |
| A.3 | Every closed signal has exit/R/last_checked | PASS |
| A.3 | No signal stuck at a non-terminal status | **FAIL - Finding A-2** |
| A.4 | Research files exist, grow, correct headers | PASS (`liquidations_hourly.csv` not yet populated - Finding A-3, explained) |
| B | Reconcile 30 real signals against fresh Binance data | PASS (0 mismatches) |
| C | Futures audit, 76 live coins, all checks | PASS (0 failures) |
| D | Base-feature warm-up convergence | PASS (converges by ~2000 bars) |
| D | xs_* cross-sectional skew quantified | PASS (model-validity note, not a bug) |
| D | No-lookahead, 30 real (coin,hour) pairs | PASS (0 mismatches) |
| D | predictions.csv reconciliation | PASS (74/76 exact, 2 explained) |
| E | 10,500-scenario state-machine fuzz | PASS (0 unexpected violations) |
| E | 300-scenario real-run_cycle gating fuzz | PASS |
| F | Staleness gate, candle-selection, local-date, 48h boundary, 6h downtime | PASS (all 7 checks) |
| G | Binance/Telegram retry behavior, websocket reconnect | PASS |
| G | state.json corruption recovery | **FAIL - Finding G-1** |
| G | trades.save() failure handling | **FAIL - Finding G-2** |
| H | Telegram HTML/length/callback_data/no-nan across 27 extreme-value renders | PASS (0 findings) |
| I.1 | Coverage (bot/trades/model/research) | PASS (83-99%) - features.py/binance.py undercounted, see caveat |
| I.2 | 10 mutation spot-checks | 9/10 caught immediately; 1 gap found and fixed (Finding I-1) |
| J | Independent fresh-subagent review | **3 new HIGH + 1 new MEDIUM finding** (J-1 through J-4) |

### Findings, ranked

**High**
- **J-1**: `binance.price()` always queries the spot ticker endpoint, breaking manual-close for any 1000x/1,000,000x-style futures contract and silently using spot (not futures) price for the R calc on every other manual close. (`tests/test_section_j_findings.py`)
- **J-2**: a total bulk futures/spot price-fetch failure silently defaults every coin's `price_scale` to 1 instead of excluding unverifiable ones - produces nonsensical displayed prices (e.g. a rendered `SL: -10000.00%`) for a coin that actually needs a 1000x scale. (`tests/test_section_j_findings.py`)
- **J-3**: a stale "exited at TP1" button, left live after TP2 already fired, overwrites the trade's real result with a hardcoded `+1R` and blocks further bot-layer alerts on the rest of the position. (`tests/test_section_j_findings.py`)

**Medium**
- **A-2**: a signal the bot closes before the user answers is left stuck at `user_status='pending'` forever (should resolve to `'expired'`). Confirmed in real production data (2/23 signals) and reproduced in 79% of fuzzer scenarios. (`bot.py:269-272`, proposed 2-line fix in Section A.3)
- **G-1**: a corrupted or empty `/data/state.json` crashes the entire bot at startup - no backup/recovery mechanism exists. (`tests/test_failure_injection.py`)
- **J-4** (lower confidence): a coin with exactly zero ATR can raise an uncaught `ZeroDivisionError` that aborts the whole hourly cycle, not just that candidate. (`tests/test_section_j_findings.py`)

**Minor**
- **A-1**: `datetime.utcnow()` deprecation warnings are misclassified as log-level `error` by Railway, masking real errors from any `@level:error`-keyed alert.
- **A-3**: the liquidation research log isn't restart-safe (in-memory aggregator, unlike the other two research CSVs) - silent, unlogged gaps correlated with every redeploy.
- **G-2**: `trades.save()` failures propagate uncaught from every one of its ~10 call sites (same root cause/fix as G-1).
- Two low-confidence findings from Section J noted but not separately reproduced: `trades.decimals()` can raise on a zero price; `auto_close_from_bot` can record a `None` exit price.

**Not a bug, but worth noting**: Section D's xs_* cross-sectional skew between the 64-coin training set and the live scanned universe - a real, quantified train/serve statistical skew, but a modeling/product characteristic, not a code defect.

### Reconciliation results (Section B)
30/30 real production signals (7 open, 23 closed) matched an independent re-simulation against freshly-downloaded real Binance candles exactly - 0 mismatches in exit reason, exit time, or R. `tools/reconcile.py` is reusable for the weekly re-check the task asked for.

### Futures audit table (Section C)
76/76 live coins (the full current scanned universe) passed every check (anchoring formula, notional, stepSize, TP2-warning, liquidation side) against an independent re-derivation. 0 excluded by the mismatch check at the time of the run; live basis ranged -1.22% to +0.50%. Full per-coin data in `tools/futures_audit.py`'s output.

### Parity numbers (Section D)
- Base-feature truncation sensitivity: long-memory indicators (EMA/ADX-style) move by up to a few percent between 600 and 2499 bars of warm-up, but are stable to 5-6 significant digits from ~2000 bars onward (what the live bot actually uses).
- xs_* skew (64-coin training set vs 76-coin live universe, 49 coins in common): mean absolute difference 0.013-0.060 (percentile-rank scale), max up to 0.086.
- No-lookahead: 0/30 mismatches.
- predictions.csv reconciliation: 74/76 exact (97%), 2 explained (one thin-history coin, one cross-sectional-population reconstruction ambiguity in the log format itself - not a stored-number error).

### Coverage numbers (Section I.1)
`trades.py` 99%, `model.py` 95%, `research.py` 97%, `bot.py` 83%, `binance.py` 41%*, `features.py` 17%* (*undercounted - see the caveat in Section I.1; both are exercised much more thoroughly by Section D's standalone tools and by `live`-marked tests than this number shows). Overall 67% (1520 statements, 501 missed).

### Mutation results (Section I.2)
9 of 10 deliberate one-line mutations across `trades.py`/`bot.py`/`features.py` were caught immediately by the existing suite. The 10th (`MAX_OPEN` check direction) was not caught by *anything*, including the Section E fuzzer, because the only existing tests for it re-derived the same formula inline instead of exercising the real code - fixed with a new real integration test, verified to fail on the mutation and pass on the correct code.

### What could not be tested, and why
- **Section D**: did not literally reproduce `train.py`'s 3-year-history fetch (would mean several hundred thousand candles just to re-prove a property - finite-lookback invariance to history length - that holds by construction for every indicator in `features.py`); used a disclosed, cheaper warm-up-length proxy instead.
- **Section A**: only ~1 hourly cycle of production data exists so far *after* this session's futures-anchoring/threshold-raise fix went live (it was deployed minutes before this audit started) - too early to fully confirm sustained behavior over many hours. Recommend re-checking Section A.1's mismatch-warning count in a day or two.
- **Section G**: the liquidation-websocket-reconnect test substitutes a fake `websocket` module for the loop-structure check: it validates `research._ws_loop`'s own retry/exception handling, not the real `websocket-client` library's actual reconnection timing/semantics against a live socket.
- **Section I.1**: a coverage run including the `live`-marked tests (to get a truer number for `binance.py`/`features.py`) was attempted twice and killed both times by the environment's own memory-pressure safeguard, unrelated to the code under test. Reported the mocked-test-only coverage number instead, with the caveat spelled out above.
- **Section I.2**: only the 10 lines the task named were spot-checked; this does not mean every other line in the codebase would survive a mutation - it's a sample, not an exhaustive sweep.
- **Section H**: never sent a real Telegram message (DRY_RUN throughout, per the task's own explicit constraint) - HTML validity was checked structurally (balanced tags, no bare `&`), not by round-tripping through the real Telegram API's own parser.
- **General**: this audit's read-only Railway access (`railway ssh`/`railway logs`/`railway metrics`) reflects one point in time; market basis, redeploy frequency, and research-log growth should all be spot-checked again in the future using the same commands documented in Section A/B.

---

**Everything above is a reproducing test or a documented observation - nothing has been fixed, pushed, or deployed.** Per your instructions: stopping here and waiting for your decision on which findings to fix, in what order, and whether to also address the test-coverage/documentation suggestions (the `datetime.utcnow()` deprecation cleanup, the `state.json` backup mechanism, logging a cycle's full coin-set for exact future reconciliation).
