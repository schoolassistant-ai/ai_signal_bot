---
name: verify-change
description: Run the ROADMAP Quality Gate G1-G7 for the current branch step by step (chunked tests, 3% and 10% long-run simulation with fingerprints, parity/no-lookahead, write-guard and secrets greps, resource budget, testnet steps, Arabic strings) and print the paste-ready G-line for the STOP report. Use before every STOP in the Smart Bot roadmap.
---

# verify-change — Quality Gate G1–G7

Run from the repo root (`C:\Users\ahmed\OneDrive\Desktop\ai_signal_bot\ai_signal_bot`). Everything runs in the
FOREGROUND, one command at a time. Never `/loop`, never background polling. If the harness moves a long command
to the background automatically, do not start a second copy: do other useful work and wait for its completion
notification.

Never weaken, skip, exempt or re-calibrate a test or invariant to get green. A failure is a finding: show the
root cause with evidence (timeline, seed, stack trace) and a comparison run on `origin/master`. "Flaky" and
"pre-existing" are not conclusions without that evidence.

Record every number as you go (you need them for the STOP report and PROGRESS.md).

## Where the gate runs (policy 2026-11-24, amended: 8 GB laptop - G2 is not run locally; see ROADMAP 0.8a)

- A push to `rm/**` triggers NO GitHub run. `.github/workflows/verify.yml` is `workflow_dispatch` only.
- LOCAL = G1 chunks only: `python tools/cheap_gate.py` (chunk check, chunks 1-7, fuzz-fast, fuzz-slow, one at a time; prints `LOCAL CHEAP GATE: PASS|FAIL`). Run it only with >= 2.5 GB free (the script's floor, lowered from 3 on 2026-11-26); otherwise skip it, say so and tell Ahmed.
  Tell Ahmed "gate start" / "gate done" so the lanes never gate at the same time. `--with-g2` exists for a machine with the memory; do not use it on the laptop.
- G2 (the 3 % fingerprint 079f03dc8e10f91b / 0130429e5f77efc3 n=362) runs on GitHub when needed: `gh workflow run verify --ref <branch> -f tier=cheap` (G1 + one G2 leg as separate jobs).
- LOW risk (research/trainer/report-only code, docs, tests, tooling): local G1 is enough; say so in the report.
- HIGH risk (order path, flags, state formats, anything the bot simulation exercises): local G1 and exactly ONE full matrix on GitHub on the final head: `gh workflow run verify --ref <branch>` (default tier=full).
- Once a day Lane A merges every ready branch into `rm/train-YYYYMMDD`, runs the gates for it (+ ONE full matrix if a HIGH branch is in it) and sends ONE master push command. Lane B reports ready branches to Lane A and does not push-command master itself.

## G1 — Unit + regression (chunked; never `pytest tests/` in one go)

```
python .claude/skills/verify-change/chunks.py --check     # every tests/test_*.py belongs to exactly one chunk
python .claude/skills/verify-change/chunks.py 1           # ... then 2, 3, 4, 5, 6, 7 (7 may be empty)
python .claude/skills/verify-change/chunks.py fuzz-fast   # state-machine fuzz, each test on its own
python .claude/skills/verify-change/chunks.py fuzz-slow
```

- Each call prints `RESULT passed=N failed=N errors=N seconds=S`. Required: failed=0, errors=0 everywhere.
- If `--check` reports an unchunked file (you added `tests/test_x.py`), add it to chunk 7 in `chunks.py`
  (or a new chunk) — adding a file to a chunk is allowed; removing/skipping one is not.
- Chunks 1–4 are the AUDIT v3 lists; the chunk files list is the source of truth (`chunks.py list`).
- New code needs tests for: happy path, every error branch, restart/crash at every step, idempotency. Every bug
  fix/behaviour starts with a failing-first test (show it failing before the fix, e.g. via `git stash` of the fix).
- G1 line: `G1 c1=<n> c2=<n> c3=<n> c4=<n> c5=<n> c6=<n> c7=<n> fuzz=<fast>+<slow> total=<sum> failed=0`.

## G2 — Long-run simulation (Layer 9), 62 days, foreground

Normal fault rate (3%, the committed default) and stress (10%). The stress rate is an env var, no file edit:

```
python -m pytest -m replay -s tests/test_long_run_simulation.py -q                     # 3%
SIM_FAULT_RATE=0.10 python -m pytest -m replay -s tests/test_long_run_simulation.py -q # 10% (PowerShell: $env:SIM_FAULT_RATE='0.10'; ...)
```

Takes ~10-15 min each; the harness will usually move it to the background itself — do not start a second copy,
do not poll; read the output file when the completion notification arrives. If the process is killed for
memory, write the exact resume point in PROGRESS.md; split windows only if killed by memory, with one window
covering any failing signal's whole life.

The run asserts all invariants itself (no position without SL > grace, no flips, no duplicate entries, one
exchange position <-> one signal, opened == finalized except the last 48h, max open <= limits, per-plan stats
count each close once, 0 phantom manual records, bounded memory/file growth). Read the printed summary and
record: bot-layer closed, testnet opened/closed/never-finalized, live opened/closed/never-finalized, save/reload
cycles, faults fired, max seconds without SL, flips (must be 0), max open live, phantom closes (must be 0),
per-plan counts, realized_R, and the `fingerprint SIGNALS=... OUTCOMES=...` line.

Comparison rules:
- Compare EVERY number with the previous run recorded in PROGRESS.md "Baselines". An unexplained change (fewer
  signals, fewer live executions, different fingerprint) is a finding, not noise.
- With all new flags OFF and execution unchanged, `fingerprint SIGNALS` must equal the `origin/master` baseline
  exactly (the fake model is deterministic and fault seeds are fixed). To get a fresh master baseline:
  `git worktree add ../master_wt origin/master`, copy `tests/test_long_run_simulation.py` and
  `tests/fixtures/longrun_cache.pkl` from the branch if master lacks the fingerprint print, run the same command
  there, then `git worktree remove ../master_wt`.
- Tasks that change execution behaviour on purpose (e.g. T0.2) must explain each differing number.
- G2 line: `G2 normal <pass|FAIL> closed=<n> testnet=<o>/<c> live=<o>/<c> faults=<n> flips=0 phantom=0 fp=<SIGNALS>
  stress <pass|FAIL> <same fields>`.

## G3 — Parity + no-lookahead

- `python tools/parity_check.py` (public market data only, no keys) — live feature computation vs training
  computation on the same bars; or the futures equivalent (`tools/futures_audit.py`) for futures features.
- Tests: `python -m pytest tests/test_no_lookahead.py tests/test_features_meta.py tests/test_xs_reference_population.py`.
- Any NEW feature or label needs its own no-lookahead test (append future bars, past values must not change)
  and a parity test. Launch the `no-lookahead-reviewer` agent for any feature/label/model change.
- Not applicable (no feature/label/model change): say `G3 n/a (no feature/label change)` — and show the diff
  stat proving it.

## G4 — Guards (grep-proof)

```
python -m pytest tests/test_execution_guard.py tests/test_telegram_secrets.py tests/test_symbol_ownership.py
```
Plus greps on the diff (`git diff origin/master...HEAD`), each with its result shown in the report:
- live writes: no new `requests.post/delete/put` / `_request('POST'|'DELETE'|'PUT')` / order-endpoint strings
  (`/fapi/v1/order`, `/fapi/v1/algoOrder`, `/fapi/v1/batchOrders`, `allOpenOrders`, `leverage`, `marginType`)
  outside `binance_execution.py` / `binance_live_execution.py` (the guarded clients).
- Telegram handlers: every new command/callback path goes through the `chat_id != str(config.TELEGRAM_CHAT_ID)`
  gate in `bot.py`; new sends use `telegram.send/send_long` (4096 limit, token redaction).
- secrets: `git diff origin/master...HEAD | grep -niE "api[_-]?key|secret|token|healthcheck_url"` — only config
  names/redaction code, never values; no new log/print of those variables; backups exclude them.
- Hooks: `.claude/hooks/*` untouched unless the task is about them.
- G4 line: `G4 guard tests <n> passed; live-write grep: 0 new hits; telegram gate: <how>; secrets grep: 0 values`.

## G5 — Resource budget

- Any new hourly work: measure peak RAM and wall time on a representative input. On Windows use
  `(Get-Process -Id <pid>).PeakWorkingSet64` after the run (or `psutil.Process().memory_info().peak_wset` if
  psutil is installed) and `time.perf_counter()`; `tracemalloc` for Python-heap detail. Record MB and seconds.
- The hourly cycle must stay < 120 s total with headroom; training runs in a separate process with its own
  memory cap. Compare with the T0.4 baseline in PROGRESS.md once it exists.
- No new hourly work and no training job: `G5 n/a (no new hourly work)`; but still report the G2 wall time vs
  the previous run as a regression signal.

## G6 — Testnet readiness

If any file in `execution.py`, `binance_execution.py`, `binance_live_execution.py`, `account_sync.py` changed,
write into the STOP report the exact steps for Ahmed after deploy: `/exec_debug` (expect no positions open,
guards ok), then `/e2e` three times (each must finish 13/13 on testnet), then `/exec_debug` again. Otherwise
`G6 n/a (no execution code changed)`.

## G7 — Arabic text

Every new/changed Arabic user-facing string needs an exact-equality test (logical order, no bidi control
characters, no f-string drift). Check: `git diff origin/master...HEAD | grep -nP "[\x{0600}-\x{06FF}]"` and for
each hit a test asserting the whole string with `==`. No Arabic changed: `G7 n/a (no user-facing strings)`.

## Output

Print the final lines in the STOP-report format:

`Gates: G1 <counts per chunk> | G2 normal <pass, numbers> stress <pass, numbers> | G3 .. | G4 .. | G5 <RAM, s> | G6 .. | G7 ..`

Then update PROGRESS.md (status, evidence, the new numbers in "Baselines" when this run becomes the reference).
