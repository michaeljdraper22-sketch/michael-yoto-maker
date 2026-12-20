# MYM report relay

A tiny Cloudflare Worker that receives a redacted report from Michael Yoto Maker
and creates a GitHub issue. The GitHub token never ships in the app; it is a
Worker secret.

## What it does

- `POST /report` with `{title, body, category, appVersion, installId}`
- creates an issue in `michaeljdraper22-sketch/michael-yoto-maker`
- labels it `bug` or `feedback`, plus `diagnostics`
- rate-limits by install id and IP (KV when bound, in-memory fallback otherwise)
- returns `{ok, number, issueUrl}`

## One-time deploy

1. Create a **fine-grained GitHub token**: GitHub → Settings → Developer
   settings → Personal access tokens → Fine-grained tokens.
   - Repository access: only `michaeljdraper22-sketch/michael-yoto-maker`
   - Permissions: **Issues: Read and write**
2. Create a Cloudflare account (free plan is enough) and install Wrangler if
   needed (`npm install -g wrangler`; requires Node.js).
3. From this `relay/` folder:

   ```sh
   npx wrangler login
   npx wrangler secret put GITHUB_TOKEN
   # paste the fine-grained token when prompted
   npx wrangler deploy
   ```

   Wrangler prints a URL like `https://mym-report-relay.<you>.workers.dev`.
4. Optional but recommended — durable rate limiting:

   ```sh
   npx wrangler kv namespace create REPORTS
   ```

   Uncomment the `[[kv_namespaces]]` block in `wrangler.toml`, paste the id,
   then `npx wrangler deploy` again.
5. Point the app at the Worker URL in one of these ways:
   - set `DEFAULT_REPORT_RELAY_URL` in `service/appinfo.py` to the Worker URL
     (this is the one to use for the public repo so users need no setup), or
   - set `YOTO_REPORT_URL` in the environment, or
   - paste the URL in **Settings → Help & feedback → Advanced: report relay URL**.

Test it from the app with **Settings → Help & feedback → Send report**. Without
a relay URL configured, the app falls back to Copy report / Open GitHub issues.

## Cloudflare dashboard alternative

If you prefer not to use Wrangler: create a Worker in the Cloudflare
dashboard, paste `worker.js`, add a secret named `GITHUB_TOKEN`, set the
`GITHUB_REPO` variable, and deploy. Cloudflare's editor accepts ES-module
Workers (`export default { fetch(...) }`) directly.
