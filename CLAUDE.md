# Smart Bot repo - standing rules for every Claude session (both lanes)

Full policies: ROADMAP.md section 0.8a (CI policy of 2026-11-24 below in short).

## Safety rules (never break)
- The SL is never removed or widened; every live position always has an SL on the exchange.
- Risk settings (RISK_PCT, MAX_OPEN_LIVE, leverage, loss limits, equity stop) are never changed in code or config without Ahmed's explicit decision.
- No API keys or secrets in chat, code, logs or commits; Railway Variables only.
- HIGH tier = entry, SL, closes, sizing, risk, state, candle/universe input: new behaviour behind a flag that defaults off; G2 fingerprints unchanged at defaults; safety review.

## Everyone
- Only Ahmed pushes master. Claude may push `rm/*` branches (never with -f/--force). Master pushes redeploy bot + trainer: push between :10 and :50, never on the 2nd of the month 03:00-06:00 UTC (trainer cron window).
- A push to `rm/**` runs NO GitHub CI. Verify locally with `python tools/cheap_gate.py` (G1 chunks one at a time + G2 3 % fingerprint d036afa4f5e601be/456f98fd3620e2e0 n=360; prints `LOCAL CHEAP GATE: PASS|FAIL`).
- LOW (research/trainer/report-only, docs, tests, tooling): local gate only. Trainer-only changes may skip G2 when the reviewer accepts it; say so explicitly in the report.
- HIGH: local gate + ONE full matrix on GitHub on the final commit: `gh workflow run verify --ref <branch>`.
- Gates: run one only with >= 3 GB free (the script's floor). If less, stop and tell Ahmed. Lanes never run gates at the same time: before a gate tell Ahmed "gate start", after it "gate done". Never run chunks or G2 in parallel.
- Once a day Lane A merges all ready branches into `rm/train-YYYYMMDD` and sends ONE master push command.

## If you are Lane A (the original folder)
Bot and execution code. You build the daily train.

## If you are Lane B (the ai_signal_bot_research clone)
Research/trainer files only; never edit bot.py, execution.py, trades.py, journal.py, config.py, binance*.py, telegram.py. You report ready branches to Lane A instead of sending your own master push command.
