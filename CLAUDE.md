# Smart Bot repo - standing rules for every Claude session (both lanes)

Full policies: ROADMAP.md section 0.8a. The CI policy in short (2026-11-24):

- Only Ahmed pushes master. Claude may push `rm/*` branches (never with -f/--force).
- A push to `rm/**` runs NO GitHub CI. Verify locally.
- LOW risk (research/trainer/report-only, docs, tests, tooling): local only - `python tools/cheap_gate.py` (G1 chunks one at a time + G2 3 % fingerprint d036afa4f5e601be/456f98fd3620e2e0 n=360). It prints `LOCAL CHEAP GATE: PASS|FAIL`. Check free memory first; never run chunks or G2 in parallel.
- HIGH risk (order path, flags, state formats): local cheap gate + ONE full matrix on GitHub on the final commit: `gh workflow run verify --ref <branch>`.
- Once a day Lane A merges all ready branches into `rm/train-YYYYMMDD` and sends ONE master push command. Lane B reports ready branches to Lane A instead of sending its own master push command.
- Lane B edits research/trainer files only; never bot.py, execution.py, trades.py, journal.py, config.py, binance*.py, telegram.py.
- Master pushes redeploy bot + trainer: push between :10 and :50, never on the 2nd of the month 03:00-06:00 UTC (trainer cron window).
