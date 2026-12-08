# Smart Bot repo - standing rules for every Claude session (both lanes)

Full policies: ROADMAP.md section 0.8a (CI policy of 2026-11-24 below in short).

## Safety rules (never break)
- The SL is never removed or widened; every live position always has an SL on the exchange.
- Risk settings (RISK_PCT, MAX_OPEN_LIVE, leverage, loss limits, equity stop) are never changed in code or config without Ahmed's explicit decision.
- No API keys or secrets in chat, code, logs or commits; Railway Variables only.
- HIGH tier = entry, SL, closes, sizing, risk, state, candle/universe input: new behaviour behind a flag that defaults off; G2 fingerprints unchanged at defaults; safety review.

## Everyone
- Only Ahmed pushes master. Claude may push `rm/*` branches (never with -f/--force). Master pushes redeploy bot + trainer: push between :10 and :50, never on days 2-5 of every month between 03:00 and 06:00 UTC (trainer cron `20 3 2,3,4,5 * *`: day 2 refit, day 3 dead-man, day 4 brain month, day 5 brain dead-man; Ahmed 2026-12-08).
- A push to `rm/**` runs NO GitHub CI. The laptop has 8 GB RAM, so G2 is NOT run locally.
- Local gate = G1 chunks only: `python tools/cheap_gate.py` (chunk check + chunks 1-7 + fuzz, one at a time; prints `LOCAL CHEAP GATE: PASS|FAIL`).
- G2 runs on GitHub when needed: `gh workflow run verify --ref <branch> -f tier=cheap` (G1 + one G2 leg; fingerprint 079f03dc8e10f91b/0130429e5f77efc3 n=362).
- HIGH tier: local G1 + ONE full matrix on GitHub on the final head: `gh workflow run verify --ref <branch>`.
- Trainer-only, docs and tooling changes (LOW): G1 only is enough; say so in the report.
- Local gate only with >= 2.5 GB free (the script's floor; Ahmed lowered it from 3 GB on 2026-11-26 because the gate is lighter now - if the machine still struggles, report it and go back to 3). If less, skip it and say so; tell Ahmed. Lanes never run gates at the same time: before a gate tell Ahmed "gate start", after it "gate done". Never run chunks in parallel.
- Once a day Lane A merges all ready branches into `rm/train-YYYYMMDD` and sends ONE master push command.

## If you are Lane A (the original folder)
Bot and execution code. You build the daily train.

## If you are Lane B (the ai_signal_bot_research clone)
Research/trainer files only; never edit bot.py, execution.py, trades.py, journal.py, config.py, binance*.py, telegram.py. You report ready branches to Lane A instead of sending your own master push command.
