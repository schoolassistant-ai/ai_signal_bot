# Railway settings (dashboard is the source of truth)

Railway config-as-code is deprecated on 2026-12-01. From T0.8 on, every build/deploy setting lives in the
Railway dashboard (Service -> Settings), not in a file in this repo. This file records the values so a service can be
rebuilt or audited. If the dashboard and this file disagree, fix whichever is wrong on purpose; do not guess.

Checked by Ahmed on screenshots, 2026-11-23 (phase 1 of T0.8).

## ai_signal_bot (the live bot)

| Setting | Value |
|---|---|
| Builder | Dockerfile |
| Dockerfile path | `Dockerfile` |
| Custom start command | none (the Dockerfile `CMD ["python","bot.py"]` runs) |
| Restart policy | Always (no max retries) |
| Replicas | 1 (never more: one process owns the volume and the exchange account) |
| Region | EU West |
| Static outbound IPs | ON (the Binance API key is IP-restricted to them) |
| Draining seconds | 120 (variable `RAILWAY_DEPLOYMENT_DRAINING_SECONDS=120`) |
| Volume | `ai_signal_bot-volume` mounted at `/data` |
| Healthcheck path / timeout, cron, pre-deploy, watch paths | none |

## futures-trainer (research job)

| Setting | Value |
|---|---|
| Builder | Dockerfile |
| Dockerfile path | `Dockerfile` |
| Custom start command | `python train_futures.py --mode full` (without it the Dockerfile CMD would start the BOT) |
| Cron schedule | `20 3 2 * *` (UTC: day 2 of every month, 03:20) |
| Restart policy | Never |
| Replicas | 1 |
| Region | EU West |
| Static outbound IPs | OFF (public data only, no keys) |
| Volume | its own volume at `DATA_DIR` (never the bot's volume) |
| Healthcheck, pre-deploy, watch paths | none |
| Config-as-code file | none: the service's "Railway Config File" field was always empty, so `railway.job.json` was never used; the file was deleted in T0.8 step 20 |

Variables are not repeated here (they hold secrets); the trainer must never carry the bot's exchange keys or bot token.

Rules that must not change by accident:
- Trainer cron stays `20 3 2 * *`, restart policy stays Never. With restart Always a finished job would be restarted in a loop.
- Do not deploy the trainer on day 2 between 03:00 and 06:00 UTC (the guard window): a deploy there can start the monthly run.
- The bot keeps its static IPs and its volume; a new service or a changed region loses both.

## What a trainer deploy does now that it is a cron service

With a cron schedule set, a deploy does NOT run the job: it builds and then waits for the next scheduled time, so the
deploy log stays empty. To see the start-up guard lines (`monthly: start ...`, `monthly: schedule decision = ...`,
`monthly: not scheduled, exit (...)`) the job has to actually run.

## Running the trainer by hand

Preferred: the CLI "run now". Railway docs (`railway cron run`, alias `trigger`) trigger an off-schedule run of a
service that has a cron schedule; the run shows up in `railway cron list` (it can take a few minutes).

1. In the trainer service Variables set `MONTHLY_FORCE_RUN=true` (skips the day/time/once-per-month guard) and, for a
   report that publishes nothing, `MONTHLY_REPORT_ONLY=true`. Add any other flag the task needs
   (for example `MONTHLY_STABILITY_WINDOWS=4`). Saving variables stages a redeploy: apply it; it will not run, it waits for the cron.
2. From the repo folder, linked to the trainer service:
   `railway link` (pick the project, environment and the futures-trainer service), then
   `railway cron run --yes` (without `--yes` it asks to confirm).
3. Watch it: `railway cron list` (status RUNNING / EXITED / CRASHED / SKIPPED), and the deploy logs of the new run.
   A run is SKIPPED if the previous one is still running; wait for it to exit.
4. When it has finished REMOVE `MONTHLY_FORCE_RUN` and `MONTHLY_REPORT_ONLY` (and any other one-off flag) and apply.
   If `MONTHLY_FORCE_RUN` stays set, the next cron fire on day 2 would run even when it had already run that month.

Fallbacks, if "run now" does not work (the dashboard button has a mixed record in community reports, and docs do not describe it):
- Temporarily set the cron schedule to a time a few minutes ahead (UTC, at least 5 minutes between runs), with `MONTHLY_FORCE_RUN=true`,
  wait for it to fire, then restore the cron to exactly `20 3 2 * *` and remove the flags.
- Or clear the cron schedule, deploy (a service without a schedule runs on deploy, restart policy Never), then restore the cron.
  Check the restored value character by character afterwards.

Always finish by re-checking in Settings: cron `20 3 2 * *`, restart Never, start command as above, no leftover `MONTHLY_*` one-off variables.

Sources: Railway docs, [cron jobs](https://docs.railway.com/cron-jobs) and [`railway cron`](https://docs.railway.com/cli/cron).
