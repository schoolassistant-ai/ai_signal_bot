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
| B — Reconciliation vs real market data | IN PROGRESS |
| C — Futures contract audit | TODO |
| D — Training/serving parity | TODO |
| E — State machine fuzzing | TODO |
| F — Time and scheduling | TODO |
| G — Failure injection | TODO |
| H — Telegram output checks | TODO |
| I — Test-suite strength (coverage + mutation) | TODO |
| J — Independent review (fresh subagent) | TODO |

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

## Section C — Futures contract audit

*(todo)*

## Section D — Training/serving parity

*(todo)*

## Section E — State machine fuzzing

*(todo)*

## Section F — Time and scheduling

*(todo)*

## Section G — Failure injection

*(todo)*

## Section H — Telegram output checks

*(todo)*

## Section I — Test-suite strength

*(todo)*

## Section J — Independent review

*(todo)*

---

## Final verdict

*(pending — filled in once all sections above are DONE)*
