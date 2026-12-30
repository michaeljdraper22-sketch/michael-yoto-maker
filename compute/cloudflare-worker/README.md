# TOYO icon compute Worker

Reference Cloudflare Worker for `.github/workflows/icon-compute.yml`.
See [GitHub Actions icon compute](../../docs/GITHUB-ACTIONS-COMPUTE.md) for the
architecture, full API, token permissions, R2 setup, privacy limits and
production notes. For the larger integration handoff, see
[TOYO integration](../../docs/TOYO-INTEGRATION.md).

Quick start from this folder:

```sh
npx wrangler r2 bucket create toyo-icon-inputs
# Uncomment the R2 binding and set GITHUB_REPO to your fork in wrangler.toml.
npx wrangler secret put GITHUB_TOKEN
npx wrangler secret put API_KEY
npx wrangler deploy
```

`GITHUB_TOKEN` is a fine-grained token limited to the compute repository with
Actions read/write. `API_KEY` authenticates server-side job creation; never
ship it in browser code. `wrangler.toml` contains no secrets.
