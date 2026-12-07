# Dashboard (A35): Cloudflare setup steps for Ahmed
About 30–40 minutes, once. Nothing here touches trading. **Never paste a key or secret into chat;** each one goes straight from the page where it is shown into Railway or Cloudflare.
- Names used below: bucket `smartbot-dash`, Pages project `smartbot-dash`. Different names are fine if they are used everywhere.
- **Before going live, re-check in the Cloudflare UI:** (1) the Zero Trust Free plan accepts at least 1 user (we need exactly 1); (2) the R2 free tier is still 10 GB and 1M writes a month.

## A. Cloudflare account and R2 bucket
1. Sign up (or log in) at dash.cloudflare.com with your e-mail.
2. **R2 Object Storage**:
   - Enable R2. Cloudflare may ask for a payment method; the free tier stays $0 at our use, about 9k writes a month.
   - **Create bucket** `smartbot-dash`, location Automatic.
   - Leave **Public access OFF**: no r2.dev URL and no custom domain.
3. **R2 → Manage API tokens → Create API token**:
   - Permission: **Object Read & Write**. R2 has no write-only permission, so this is the narrowest one that can PUT.
   - **Specify bucket(s): only `smartbot-dash`**.
   - TTL: forever (or 1 year, with a calendar reminder).
   - Create. The page shows the **Access Key ID**, the **Secret Access Key** and the **S3 endpoint** (`https://<account-id>.r2.cloudflarestorage.com`). Keep this tab open for step D.

## B. Pages project with the Function (from the laptop)
4. In the repo folder, on `rm/A35-dashboard` (or master once it is merged):
   ```
   cd dashboard
   npx wrangler login
   npx wrangler pages project create smartbot-dash --production-branch main
   npx wrangler pages deploy public --project-name smartbot-dash --branch main
   ```
   - `wrangler login` opens the browser once.
   - The deploy uploads `public/` and the `functions/` folder next to it, which holds the `/api/status` code.
   - The result is the URL `https://smartbot-dash.pages.dev`. Do NOT open it yet: Access is not on.
5. **Workers & Pages → smartbot-dash → Settings → Bindings → Add → R2 bucket**: variable name `DASH`, bucket `smartbot-dash`. Save.

## C. Cloudflare Access (login with a one-time PIN to your e-mail only)
6. **Zero Trust** (left menu):
   - Choose a team name, for example `smartbot`. This gives `https://smartbot.cloudflareaccess.com`.
   - Choose the **Free** plan.
7. **Zero Trust → Settings → Authentication → Login methods → Add new → One-time PIN.** Save.
8. **Zero Trust → Access → Applications → Add an application → Self-hosted**:
   - Application name: `smartbot-dash`.
   - Session duration: 24 hours (or 1 week if you prefer fewer logins on the phone).
   - Public hostname: domain `smartbot-dash.pages.dev` with an **empty subdomain**. This protects production; the Pages "Enable access policy" checkbox protects previews only.
   - Add a second hostname: subdomain `*`, domain `smartbot-dash.pages.dev`. This covers the preview URLs too.
   - Policy: name `owner`, action **Allow**, include **Emails** = your one e-mail address. Nothing else.
   - Login methods: One-time PIN only.
   - Save.
9. Open the application again → **Overview / Basic information** → copy the **Application Audience (AUD) Tag**.

## D. Secrets and variables
10. **Make the HMAC secret** on the laptop. Do not paste it anywhere except the two places below:
    ```
    .venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
    ```
11. Cloudflare: **Workers & Pages → smartbot-dash → Settings → Variables and Secrets**, for Production:
    - `TEAM_DOMAIN` (Text) = `https://<team>.cloudflareaccess.com`, with no trailing slash.
    - `ACCESS_AUD` (Text) = the AUD tag from step 9.
    - `STATUS_EXPORT_HMAC_SECRET` (**Secret**) = the value from step 10.

    Save, then redeploy (repeat the deploy command from step 4) so the Function sees the bindings.
12. **healthchecks.io → your project → Settings → API Access → Create read-only API key.** Copy it.
13. **Railway → service `ai_signal_bot` → Variables.** Add these but DO NOT deploy yet; the flag stays off until the A35 code is on master:
    - `DASH_R2_ENDPOINT` = the S3 endpoint from step 3.
    - `DASH_R2_BUCKET` = `smartbot-dash`.
    - `DASH_R2_ACCESS_KEY_ID` and `DASH_R2_SECRET_ACCESS_KEY` = from step 3.
    - `STATUS_EXPORT_HMAC_SECRET` = the SAME value as in step 11.
    - `HC_READONLY_API_KEY` = from step 12.
    - Later, on the calendar day (12-10 proposed), after the A35 train is deployed: `STATUS_EXPORT_ENABLED=true`, then Deploy, between :10 and :50.

## E. Check (5 minutes after STATUS_EXPORT_ENABLED)
14. **Private / incognito window → `https://smartbot-dash.pages.dev`.** You must see the Cloudflare Access login, not the page.
    - Also try `https://smartbot-dash.pages.dev/api/status` logged out. It must be blocked too.
    - If either one shows data, stop and tell Lane A. Unset `STATUS_EXPORT_ENABLED` first.
15. Log in with the PIN. The banner should be green, "OK, snapshot … old", with the panels filled.
    - A panel that says "unavailable (missing)" for research, brain or costs is expected until Lane B's CSV files exist.
16. Bot logs: no `status export failed` lines. `/flags` shows `STATUS_EXPORT_ENABLED = true (env)`.

**Rollback:** delete `STATUS_EXPORT_ENABLED` in Railway and Deploy. The page then turns STALE after 15 minutes. Nothing else changes.
**Leaked R2 key:** R2 → Manage API tokens → Roll or delete the token, then put the new one into Railway.
**Leaked HMAC secret:** make a new one, then change it in both places (Cloudflare first, then Railway).
