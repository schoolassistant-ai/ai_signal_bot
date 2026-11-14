# T1.2 design: model registry + shadow runner (up to 3 challengers) + purge/embargo + threshold drift

Status: DESIGN ONLY (2026-11-14). No code until Ahmed answers the open decisions (section 8).
Order after this: T1.2 -> T0.10 (save race) -> T1.3.

## 1. Goals / non-goals
- Registry of model versions (type, train date, data window, WF report, status) with at most 3 challengers.
- Shadow runner: every challenger runs each hour AFTER the live cycle, can never raise into it, never sends signals,
  never executes, never counts toward any limit. One challenger failing or being slow never affects another.
- Every evaluation that splits time uses purge/embargo >= 48 h (T1.1b rule). Threshold drift (T1.1d fold 5) is handled and monitored.
- Non-goals (later tasks): futures model as a challenger and `/shadow` (T1.3), promotion/rollback (T1.4), retraining job (T1.5).
  T1.2 changes NO live decision: the champion keeps being the spot model loaded by `model.Model`.

## 2. New modules (nothing existing is rewritten)
| file | job |
|---|---|
| `registry.py` | read/write `DATA_DIR/registry/registry.json` + per-version dirs; pure data, no network, no bot import |
| `shadow.py` | the runner + per-challenger tracking; imports neither `telegram` nor `execution` nor `bot` (a test greps the imports) |
| `config.py` | `SHADOW_ENABLED` (default False), `SHADOW_MAX_CHALLENGERS=3`, `SHADOW_BUDGET_S=60`, `SHADOW_MAX_RSS_MB`, `SHADOW_FAIL_LIMIT=3` |
| `bot.py` | ONE call at the very end of `run_cycle`: `shadow.run_hour(ctx)` inside try/except (nothing else changes) |
| `wf_futures.py` / `train_futures.py` | threshold policy option + mark-to-market maxDD in the report (section 6, 7) |

## 3. Registry
- File: `DATA_DIR/registry/registry.json` (atomic tmp+replace, `.bak`, same pattern as `trades.save`), NOT inside `STATE`: a shadow/registry
  problem can never corrupt `state.json`, and a restore of state does not rewind the registry. Artifacts live in
  `DATA_DIR/registry/<id>/` (model_L.txt, model_S.txt, meta.json, wf_report.txt, wf_folds.json).
- Entry: `id` (`<kind>-<trained_at date>-<feature_set>[-n]`), `type` (entry | exit | policy), `kind` (spot | futures), `feature_set`, `trained_at`,
  `data_window`, `universe_hash`, `params`, `thr_policy` (+ its numbers), `wf` (summary: n, meanR, SE, maxDD realised + MTM, by half-year,
  folds with thr and signal rate, `embargo_hours`), `status` (challenger | champion | retired | suspended), `created_at`, `source` (job id / manual), `notes`.
- Rules enforced in `register()`: at most 3 challengers (a 4th is refused, never silently evicts); a challenger needs a WF report whose meta has
  `embargo_hours >= 48` and `purged = true`; ids unique; status changes only through `set_status()` (T1.4 will be its only promote caller);
  exactly one champion; the current spot model is registered once at first start as a read-only `champion` (so `/models` in T1.4 has a baseline).
- `suspended` = the runner disabled it after repeated failures (needs a human to re-enable); it still counts toward the 3 slots.

## 4. Shadow runner
- Call point: end of `run_cycle`, after signals were sent, state saved and the second exchange maintenance ran. Sequential, in the cycle thread,
  challenger by challenger, each in its own try/except. Chosen over worker threads because a thread cannot be killed (an abandoned slow
  challenger would keep eating CPU/RAM); the budget is COOPERATIVE: the runner checks `time.monotonic()` and RSS between phases
  (features -> predict -> track -> persist) and abandons that challenger's hour when exceeded.
- Inputs it receives (read-only copies): the closed hour `t`, this cycle's spot candle frames and the base feature frame the live model already
  computed (so a spot challenger costs one `predict`), plus, from T1.3 on, a futures-bar provider (the incremental kline cache). The runner
  never fetches anything itself in T1.2.
- Output per challenger per hour: hypothetical signals (symbol, side, edge, thr used, rank) appended to
  `DATA_DIR/shadow/<id>/signals.jsonl`; open hypothetical trades in `DATA_DIR/shadow/<id>/state.json`, advanced with the SAME
  `trades.new_signal` / `trades.update` functions and the same candle frames as the live bot layer (identical SL/TP1-3/48 h semantics, so
  "tracked to close with the bot-layer rules" is literally the same code).
- Hypothetical limits: the shadow book applies the same one-position-per-coin and `MAX_OPEN` as the live bot layer, inside its own book only;
  it never reads or writes `STATE`, `config`-limits counters, `execution`, `telegram`.
- Failure handling: exception / budget overrun / RSS over cap -> that hour is recorded as `gap` (reason), failure counter +1; after
  `SHADOW_FAIL_LIMIT` consecutive failures the challenger becomes `suspended`. At most one health alert per challenger per 6 h goes out through
  an `alert_fn` the bot injects (the only outbound channel; it is a health message, never a signal).
- Idempotent per `cycle_id`: re-running the same hour (restart mid-cycle) never duplicates a signal; hours missed while the bot was down are
  NOT back-filled (unknowable live data) and are recorded as a gap so later stats can exclude them. Open hypothetical trades keep resolving
  from the candle history after a restart.
- Isolation: per-challenger files, per-challenger try/except, a corrupt challenger file affects only that challenger (quarantined to
  `.corrupt-<ts>`, challenger restarts empty and is flagged).

## 5. Purge / embargo (the rule, enforced where splits happen)
- `purged_train_mask` (>= 48 h on both sides of every test fold) moves from `train_futures.py` to `universe.py` (shared, pure), imported by
  training, walk-forward and the registry validator.
- Any new split in T1.2 uses it: the walk-forward folds (already do), the threshold calibration slice (section 6) and anything T1.5 retrains.
- Tests: a property test over random fold geometries (no train row's 48 h label window reaches the test fold or the calibration slice);
  `register()` refuses a WF report without `embargo_hours >= 48`.

## 6. Threshold drift (T1.1d fold 5: out-of-sample signal rate > 15% with thr = in-sample 95th percentile)
Cause: the threshold is a quantile of IN-SAMPLE predictions; out of sample the prediction distribution shifts. Proposal, two parts:
1. **Calibration slice at training time** (what walk-forward measures and what gets registered): per fold, train on `[start, test_lo - C - 48 h)`,
   take `thr = 95th percentile of the fitted model's predictions on the calibration slice [test_lo - C, test_lo)` (C = 30 d, out of sample for the model;
   no labels needed there, so no purge between slice and test, only between train and slice), test on the fold. Pre-registered as a NEW
   experiment (`stage F` policy `calib30`), compared with the accepted `train_q95` result on the same folds; mean R, maxDD, signal rate per fold
   reported side by side. Cost: ~40 min on Railway (the T1.1d job), no new data.
2. **Signal-rate monitor** (live champion = monitor only; shadow = recorded): rolling 24 h / 7 d signal rate (signals / eligible coin-hours) against
   the training rate (5%) with a band [2.5%, 10%]; outside the band for 3 consecutive days -> one alert and the challenger gets a `drift` flag in
   the registry. For the live champion T1.2 only alerts; "no new entries outside the band" is a behaviour change on live money and is decided with T1.3/T1.4
   (it matters only for the futures model).
- Re-calibration is never silent: a new threshold is a new registry version (`thr_policy` + numbers), so every signal can be traced to the
  threshold in force.

## 7. Report additions (small, T1.2 bullet)
- Mark-to-market maxDD next to the realised-close one in `wf_futures.evaluate/format_report` (equity on each bar close including open positions
  at their unrealised R). Pure addition: existing numbers do not change; tested on a hand-built trade list.

## 8. OPEN DECISIONS for Ahmed (answers needed before code)
1. Threshold policy: go with the calibration slice (C = 30 d, costs 30 d of training data per fold) + monitor-only for the live champion, or ALSO
   run a rolling-out-of-sample-quantile variant as a second shadow challenger? (Recommended: calibration slice only; the rolling variant is a
   T1.7 candidate.)
2. Shadow execution model: sequential in the cycle thread with a cooperative budget (recommended) vs worker threads.
3. Registry location: separate `DATA_DIR/registry` (recommended) vs inside `state.json`.
4. Shadow health alert: allow the single rate-limited Telegram health alert per challenger (recommended) or log-only until T1.3.
5. Hypothetical caps: apply live `MAX_OPEN` and one-position-per-coin inside each shadow book (recommended, comparable to the champion) vs uncapped.
6. Run the `calib30` walk-forward on Railway as part of T1.2 (recommended, ~40 min, same job) or defer it to T1.3.

## 9. Tests / gates plan
- Unit: registry (max 3, refuse bad WF/embargo, one champion, atomic write/crash mid-write, corrupt file), purge property test, calibration
  slice geometry (train->slice gap >= 48 h, slice precedes test, no label of a train row reaches the slice), MTM maxDD on a hand-built list,
  signal-rate monitor (band, 3-day rule, re-arm), shadow book == bot-layer rules (same candles -> same SL/TP/48 h outcomes as `trades.update`).
- Isolation ("shadow raises -> live unaffected"): fake challengers that raise, sleep past the budget, allocate past the RSS cap, write garbage,
  return NaN; the live cycle's signals, state and saves are byte-identical to a run with shadow off. Import-graph test: `shadow.py` imports no
  `telegram` / `execution` / `bot`.
- G2: the long-run simulation with ONE challenger and with THREE (spot clones + one that raises periodically + one slow). Strongest check:
  live SIGNALS/OUTCOMES fingerprints must be IDENTICAL to the same fault-rate run with shadow off (shadow draws no fault RNG, sends nothing).
- G5: measure peak RAM / seconds per challenger per hour on the real spot model (cycle with 0/1/3 challengers); budget stated in PROGRESS.
- G1 chunk 7 (+ new files in chunks.py), guard tests, safety-reviewer (new alert channel + persistence), no-lookahead-reviewer
  (calibration slice, shadow inputs use only closed bars).
