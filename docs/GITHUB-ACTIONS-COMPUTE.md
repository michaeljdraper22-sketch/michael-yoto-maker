# GitHub Actions icon compute

This repository includes a small, portable compute path for the CPU half of
Icon Lab. A website can ask a public GitHub repository to turn one source
illustration into the same eight 16×16 RGBA options as MYM's local pixel
finisher, then collect a ZIP and show the preview. It is a reference
integration for TOYO and other sites that already use Cloudflare Workers and
GitHub Actions.

## What runs where

```text
site backend ──(Bearer API key)──► Cloudflare Worker ──► GitHub Actions workflow
       ▲                                  │                       │
       │                       R2 (temporary input)       CPU pixel finisher
       │                                  │                       │
       └──── poll job / download ZIP ◄────┴──── artifact ◄────────┘
```

| Piece | Location | Job |
|---|---|---|
| Pixel finisher | `service/iconlab_pixels.py` | Deterministic 16×16 palette/downsample ladder |
| Compute adapter | `compute/icon_job.py` | Safe image input, eight renders, manifest, preview |
| GitHub workflow | `.github/workflows/icon-compute.yml` | Runs the adapter on `ubuntu-latest` |
| Worker gateway | `compute/cloudflare-worker/` | Authenticates job creation, dispatches Actions, polls runs, streams artifacts |

This uses GitHub's own hosted runner token and a repository-scoped token held
in the Worker. It does **not** create accounts, obtain other services' account
tokens, pool free trials or delete accounts. Use GitHub under its current
terms and quotas, and use any inference provider only through an account and
contract you are entitled to.

## The job contract

The workflow is `workflow_dispatch` with these inputs:

| Input | Meaning |
|---|---|
| `request_id` | 1–64 characters: letters, digits, `_` or `-`, starting with a letter/digit |
| `source_url` | Public HTTPS image URL, max 10 MiB, PNG/JPEG/WebP/GIF/BMP, 16×16 to 20 megapixels |
| `crop` | Optional fractions `left,top,right,bottom` in 0–1 |
| `label` | Optional preview label, max 80 characters |

The source URL must resolve only to public internet addresses. Redirects are
limited and revalidated, so loopback/private/link-local destinations are
refused. The job does not get app settings, Yoto credentials or user files.

The seven-day Actions artifact (`icon-result-<request_id>`) contains:

- `candidates/soft-classic.png`, `balanced-classic.png`, `crisp-classic.png`,
  `crisp_plus-classic.png`, and the same four for `vivid`: eight 16×16 RGBA PNGs.
- `preview.png`: a labelled eight-option contact board shown at 8×. Crisp ·
  Classic has an amber outline as an advisory suggestion only.
- `manifest.json`: schema `mym.icon-compute.v1`, input SHA-256 and dimensions,
  crop pixels/fractions, candidate paths and hashes, finisher metrics,
  over-dark warnings, and the advisory recommendation. It never contains the
  source URL or any credential.

The compute adapter is idempotent per empty output directory and never reads
or writes the local MYM project store. It does not choose a winner, call an
image model, approve a replacement or publish to Yoto.

Run it locally without GitHub:

```sh
python -m compute.icon_job --request-id smoke-001 \
  --source-file assets/icon-256.png --label "MYM icon" --output .tmp/icon-smoke
```

## Deploy the gateway

For production, fork the public repository and use your own repository: this
runs your community's jobs under your GitHub account and limits, not someone
else's. Actions must be enabled for the fork.

1. Create an R2 bucket (for browser uploads) and a Wrangler project from
   `compute/cloudflare-worker`. In that directory:

   ```sh
   npx wrangler r2 bucket create toyo-icon-inputs
   # Uncomment the [[r2_buckets]] binding in wrangler.toml.
   npx wrangler secret put GITHUB_TOKEN
   npx wrangler secret put API_KEY
   npx wrangler deploy
   ```

   Generate `API_KEY` as a long random value and keep it server-side.
   `GITHUB_TOKEN` is a fine-grained PAT (or GitHub App installation token)
   scoped to the compute repository with **Actions: Read and write** and
   Metadata: Read. It needs no access to your personal repositories. Rotate it
   if exposed. Put the deployed hostname in `PUBLIC_BASE_URL` if it differs
   from the request origin, and list the real website origin(s) in
   `ALLOWED_ORIGINS`.

2. Add an R2 lifecycle rule that expires objects under `requests/` and `jobs/`
   after one day. The Worker best-effort deletes staged inputs after a job
   reaches a terminal state and when the result is downloaded; lifecycle is the
   backstop for jobs nobody polls.

3. Set `GITHUB_REPO` in `wrangler.toml` to your fork (`owner/repository`) and
   redeploy. The defaults point at the upstream public repository.

4. Keep `API_KEY` out of browser bundles. The normal production shape is:
   your existing website backend authenticates the member, applies your upload
   and per-member job limits, then calls `POST /api/icon-jobs` server-side.
   The browser can poll the unguessable job ID and download its result. If you
   want a browser to create jobs directly, put Cloudflare Turnstile/rate
   limiting and your own member authorization in front of job creation—and
   never embed the Worker's API key there.

The Worker source is deliberately dependency-free and uses `wrangler.toml`.
Its optional `ICON_INPUTS` R2 binding is required only for base64 browser
uploads; a job can also reference an existing public `sourceUrl`.

## HTTP API

All JSON responses are `application/json`. Create jobs server-side with
`Authorization: Bearer <API_KEY>`; status and result GETs use the unguessable
job ID as a capability.

### Create

`POST /api/icon-jobs` with exactly one of `image` or `sourceUrl`:

```json
{
  "image": "data:image/png;base64,...",
  "crop": [0.1, 0.1, 0.9, 0.9],
  "label": "The Owl"
}
```

or:

```json
{
  "sourceUrl": "https://example.org/art/owl.png",
  "label": "The Owl"
}
```

The Worker validates the body and returns `202`:

```json
{"ok":true,"job":{"id":"ic-<32 hex>","status":"queued","workflow":"icon-compute.yml"}}
```

For `image`, `ICON_INPUTS` must be bound. The Worker accepts PNG, JPEG, WebP,
GIF or BMP up to 8 MiB and stages it in R2 under an unguessable input token
for the runner to fetch. For `sourceUrl`, the adapter applies the stricter
public-HTTPS checks described above.

### Poll

`GET /api/icon-jobs/<id>`; after the first response includes `runId`, later
polls may add `?run_id=<runId>` to avoid another workflow-run listing.

```json
{
  "ok": true,
  "job": {
    "id": "ic-…", "status": "completed", "runId": 123456,
    "runUrl": "https://github.com/…/actions/runs/123456",
    "conclusion": "success",
    "artifact": {
      "name": "icon-result-ic-…", "sizeInBytes": 25000,
      "expiresAt": "2027-01-05T00:00:00Z",
      "downloadUrl": "/api/icon-jobs/ic-…/result?run_id=123456"
    }
  }
}
```

Statuses: `queued`, `running`, `finalizing` (run succeeded; artifact listing
not visible yet), `completed`, `failed`, `cancelled`. On success, open the
Worker's `downloadUrl` (for example `curl -L "$COMPUTE_URL$DOWNLOAD_URL" -o icons.zip`)
to stream the ZIP from GitHub through the Worker. Errors use
`{"ok":false,"error":"…"}` with a useful 4xx/5xx status.

### Health

`GET /` reports service configuration (`configured`, `repository`, `workflow`,
limits, artifact retention). It never returns secret values. `OPTIONS`
handles CORS preflight for configured `ALLOWED_ORIGINS`.

## Limits and production notes

- **CPU only:** the free standard `ubuntu-latest` runner has no GPU and does not
  download MYM's multi-gigabyte MiniMax/Qwen weights. This workflow covers the
  deterministic pixel finisher, the part that turns an existing source image
  into the eight icon options. Raw source *generation* and agent-driven
  creative iterations are not part of this job.
- **Public Actions are not confidential compute.** Workflow metadata and logs
  are visible on a public repository; artifacts require GitHub access but are
  still hosted on GitHub infrastructure. Get user consent and avoid sending
  private, personal or embargoed artwork. Use a private/self-hosted deployment
  for confidential images.
- **Expiry is real:** artifacts are retained for seven days in the workflow.
  Download and store results you want to keep. Job metadata is discovered
  from recent workflow runs, not from a database; after high dispatch volume,
  persist the job-to-run mapping (or pass `run_id` promptly).
- **Quotas are not unlimited.** GitHub's terms, concurrency limits, abuse
  controls and artifact storage still apply. Check current GitHub pricing and
  usage limits for your account/repository. Do not create accounts or rotate
  tokens to evade them.
- The Worker does not add user accounts, billing, a queue, or durable job
  history. Put those in the hosting app whose users you already authenticate.

## Tests

```sh
python tests/test_icon_compute.py
node tests/test_compute_worker.mjs
```

The Python tests exercise the real Pillow/NumPy ladder, crop safety, preview,
manifest hashes and unsafe input rejection offline. The Node tests exercise
the Worker's HTTP contract, R2 staging cleanup, authentication, run/artifact
mapping, streamed ZIP result, CORS and failure paths with a mocked GitHub API
and R2. A real [workflow_dispatch smoke run](https://github.com/michaeljdraper22-sketch/michael-yoto-maker/actions/runs/52667619665)
verified the checkout, Python setup, finisher and artifact upload on a hosted
runner. The Worker source was then exercised locally against the real GitHub
API for create → dispatch → poll → streamed ZIP. Cloudflare deployment and the
live R2 binding are site-specific handoff steps, not pre-deployed by MYM.
