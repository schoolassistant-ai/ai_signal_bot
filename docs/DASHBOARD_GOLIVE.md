# Dashboard go-live, 2026-12-09 (moved from 12-10): Ahmed's checklist
About 20 minutes. Do it between :10 and :50 UTC. Train 20261207d (the export code, A35) has been on master since 12-07, and the Cloudflare side (page, Access, TEAM_DOMAIN, ACCESS_AUD) was set up on 12-07.
**Never paste a key or a secret into chat.** Copy each one straight from the page that shows it into Cloudflare or Railway.

## Before you start
1. Telegram `/flags`: `STATUS_EXPORT_ENABLED = false`. `/s` is normal and no position is missing its SL.
2. Have three tabs open: dash.cloudflare.com, railway.app (service `ai_signal_bot` → Variables), healthchecks.io.

## A. Make the three credentials
3. **R2 token.** Cloudflare → R2 → **Manage API tokens** → **Create API token**:
   - Permission **Object Read & Write**.
   - **Specify bucket: `smartbot-dash` only.**
   - TTL forever, or 1 year with a calendar reminder.
   - Create. Keep the tab open: it shows the **Access Key ID**, the **Secret Access Key** and the **S3 endpoint** ONCE.
4. **HMAC secret.** On the laptop, in the repo folder, in YOUR OWN terminal (not through Claude, so it never lands in a chat transcript), run:
   ```
   .venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
   ```
   It prints 64 characters. It goes into two places only: Cloudflare (step 6) and Railway (step 8).
5. **Healthchecks read-only key.** healthchecks.io → your project → **Settings** → **API Access** → **Create read-only API key**. Copy it.

## B. Cloudflare first
6. Workers & Pages → **smartbot-dash** → Settings → **Variables and Secrets** → Production → **Add** → type **Secret**:
   - name `STATUS_EXPORT_HMAC_SECRET`, value = the 64 characters from step 4. Save.
7. Tell Lane A "secret added". Lane A redeploys the page from its worktree (one command, about 1 minute) and confirms.

## C. Railway (ai_signal_bot → Variables). Add them all, then deploy ONCE in step 9
8. Add these 7 variables:
   | Variable | Value |
   |---|---|
   | `DASH_R2_ENDPOINT` | the S3 endpoint from step 3 (`https://<account-id>.r2.cloudflarestorage.com`) |
   | `DASH_R2_BUCKET` | `smartbot-dash` |
   | `DASH_R2_ACCESS_KEY_ID` | from step 3 |
   | `DASH_R2_SECRET_ACCESS_KEY` | from step 3 |
   | `STATUS_EXPORT_HMAC_SECRET` | the SAME 64 characters as in step 6 |
   | `HC_READONLY_API_KEY` | from step 5 |
   | `STATUS_EXPORT_ENABLED` | `true` |
9. **Deploy**, between :10 and :50. Wait for the startup message in Telegram.

## D. The check (5–10 minutes after the deploy)
10. Telegram `/flags`: `STATUS_EXPORT_ENABLED = true (env)`.
11. **Private / incognito window → `https://smartbot-dash.pages.dev`.** You must see the Cloudflare Access login, not the page.
    - Also open `https://smartbot-dash.pages.dev/api/status` logged out. It must show the login too.
    - **If either one shows data:** set `STATUS_EXPORT_ENABLED=false` in Railway, Deploy, and tell Lane A.
12. Log in with the PIN from your e-mail. The banner is **green**: "OK, snapshot … old", less than 15 minutes.
13. Positions match `/s`, and every open position shows **SL on exchange = yes**.
14. Research, brain or costs may say "unavailable (missing)". That is expected until the brain's first run.
15. Railway logs for `ai_signal_bot`: no line `status export failed`.

## If something is wrong
- **Rollback:** delete `STATUS_EXPORT_ENABLED` (or set it to `false`) and Deploy. The page turns STALE after 15 minutes; trading is not affected.
- **Banner red "signature"**: the two HMAC values differ. Make a new secret (step 4), put it in Cloudflare first (step 6, then Lane A redeploys), then in Railway, then Deploy.
- **Leaked R2 key:** R2 → Manage API tokens → roll or delete the token, then put the new one into Railway.

## Later (not with the go-live): the brain panels from the trainer bucket (A41, flag `STATUS_EXPORT_BRAIN`, off)
**Decide first (Ahmed).** The trainer bucket is `smartbot-models`. It holds `spot/latest.json` and the model packages that `/promote` can make live. Railway gives ONE full-access key pair per bucket, so this key in the bot service could overwrite the model supply chain if the bot service were ever compromised. Today the bot has no credentials for that bucket at all. The bot's code only does capped GETs under `research/brain/` (tests check it); the risk is the key, not the code.
Safer options, to choose before turning it on:
- (a) the trainer also writes the brain files into the dashboard R2 bucket with its own scoped token (Lane B + Lane A change), so the bot never holds a `smartbot-models` key; or
- (b) a separate Railway bucket for the brain files only; or
- (c) accept the shared key.

If (b) or (c), after the brain's first monthly run has written `research/brain/latest.json`:
- **Railway variables on `ai_signal_bot`:** use Railway variable references to the bucket (`${{<bucket>.AWS_ACCESS_KEY_ID}}` style) instead of copying values by hand:
  - `BRAIN_BUCKET_ENDPOINT`, `BRAIN_BUCKET_NAME`, `BRAIN_BUCKET_ACCESS_KEY_ID`, `BRAIN_BUCKET_SECRET_ACCESS_KEY`
  - and, the same as the trainer's `AWS_DEFAULT_REGION` / `S3_ADDRESSING`: `BRAIN_BUCKET_REGION`, `BRAIN_BUCKET_ADDRESSING` (optional; default `auto` / `path`).
- **Then:** set `STATUS_EXPORT_BRAIN=true` and Deploy.
