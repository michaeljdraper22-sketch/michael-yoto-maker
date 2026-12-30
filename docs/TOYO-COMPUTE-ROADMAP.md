# TOYO collaboration: what the compute idea means and a practical plan

**Prepared:** 2026-12-30. This is a research and planning document. It does
not assume access to TOYO's private source code, and it does not claim that the
whole MYM app has already been folded into TOYO.

## The short version

TOYO's developer is describing three different things:

1. **Move long-running compute off Cloudflare Workers and onto GitHub Actions.**
   That is a good fit for CPU batch work such as turning an uploaded image into
   pixel icons, gathering cover candidates, building a ZIP, or copying an
   archive from cold storage to a temporary download host. MYM's CPU icon
   ladder now does this; the other job types still need porting.
2. **Use disposable free accounts to obtain compute/token credit.** That part
   should not be built. Creating accounts automatically, using their trial
   tokens and deleting them is free-tier abuse. It also conflicts with GitHub's
   own account rules and with the terms almost any AI/compute provider will
   apply. The useful, legitimate equivalent is **TOYO-owned service accounts,
   budgets, and ephemeral jobs or sandboxes that are created and destroyed
   under that one account**.
3. **Fold MYM's features into the TOYO website.** This is bigger than the icon
   ladder. The realistic approach is to port the design tools and their CPU
   jobs into TOYO's existing account/UI/R2/D1 platform, keep the
   credential-heavy library download tools local, and add a separately funded
   GPU path only for the generative stages.

The rest of this document explains those statements and lays out the work.

## What "compute jobs like the stuff you pass to agents" means

MYM is currently a local-first app. The browser UI talks to `server.py`, and
Python workers do things the browser cannot:

- turn a source illustration into eight 16×16 pixel-art options;
- search public cover catalogues, download candidates and render 720×1141
  print masters;
- call local image-edit models for new raw illustrations or upgraded covers;
- assemble a card or archive, run audio tools, and package downloads;
- move or rebuild files needed for a later download.

Those are compute jobs. In MYM they run on the user's PC and use local
folders, a local GPU and local credentials. TOYO hosts its interface on
Cloudflare Workers. A Worker is excellent at authenticating a request,
reading a database, producing a small response or returning a stream, but it
is not intended to sit for minutes doing CPU-heavy image/audio/archive work.
Cloudflare's documented CPU allowance is 10 ms per invocation on Workers Free;
Workers Paid raises this (default 30 seconds, configurable to five minutes)
but is still not a general-purpose long batch machine.

The developer's proposal is therefore to split the system:

- **Cloudflare:** website, member accounts, permissions, job records,
  temporary/durable object storage, and lightweight orchestration.
- **Public GitHub repository + Actions:** CPU-only batch jobs in a disposable
  hosted virtual machine. Standard GitHub-hosted runners are free for public
  repositories, and a hosted job can run for up to six hours. Our icon job
  completed on this path in about 13 seconds.

That is a sound hosting pattern for the deterministic CPU work. It is not a
way to get a GPU for free (more below).

## What about the free-account/token idea?

The sentence about finding "some agent system" that lets GitHub Actions create
a free account, use its tokens for compute, fetch the results and delete the
account is not describing a standard GitHub or Cloudflare feature. It sounds
like **automated trial/free-tier farming**:

- a browser/computer-use agent signs up somewhere that offers free AI or GPU
  credit;
- the runner extracts an API token from the new account;
- it spends the credit on the job, downloads the result, then deletes the
  account and repeats.

Technically such agents and signup automation exist, but no legitimate provider
offers an API for "make anonymous free accounts and spend their tokens".
CAPTCHAs, email/phone checks, card checks and fraud detection are there on
purpose. GitHub's Terms of Service explicitly say a human must create an
account, accounts registered by bots or automated methods are not permitted,
and a person may not maintain more than one free account (one machine account
is allowed for genuine automation). Other compute and model providers have
their own anti-abuse and eligibility terms.

For TOYO this is not a good engineering path:

- it risks suspension of the accounts and projects doing the work;
- tokens/keys would move through public-repository automation, which is the
  wrong place for credentials;
- it can create payment fraud and legal exposure for the community;
- it is unnecessary for GitHub's own CPU runners, which are already free on
  public repositories within GitHub's rules.

**The legitimate version:** TOYO owns one or a few real service accounts, with
billing caps and two-factor authentication. A job gets a short-lived,
least-privileged API token or sandbox under that account, does the work, and
the runner/sandbox is destroyed. That is ordinary cloud job isolation. It is
not a new account per job.

## What has already been built

The current public MYM repository contains a verified first slice:

- a CPU-only GitHub Actions workflow that accepts an existing image URL and
  produces the same eight 16×16 RGBA options as the local finisher, plus a
  preview and hashed manifest;
- a reference Cloudflare Worker that authenticates job creation server-side,
  stages optional uploads in R2, dispatches the workflow, polls it and streams
  the result ZIP;
- a real Actions smoke run, and a local run of the Worker against GitHub's
  real API, both successful;
- setup, API and security notes.

See [TOYO-INTEGRATION.md](TOYO-INTEGRATION.md) and
[GITHUB-ACTIONS-COMPUTE.md](GITHUB-ACTIONS-COMPUTE.md).

What this does **not** yet include: TOYO authentication, a persistent job
table, the cover/audio/archive jobs, the full MYM user interface inside TOYO,
GPU generation, or deployment in TOYO's accounts.

## Target architecture

```text
Member on ui.yackorder.org
        │
        ▼
TOYO website/API on Cloudflare
  • existing sign-in, roles and quotas
  • create a job row in D1 / durable Workflow
  • store upload in private R2 under a per-member prefix
        │
        ▼
Orchestrator (Cloudflare Workflow and/or Worker)
  • validate entitlement and limits
  • mint a short-lived job token / dispatch reference
  • start the GitHub Actions workflow for the job type
  • wait, retry, record result, notify member
        │
        ▼
GitHub Actions (public repo, trusted default-branch workflow)
  • CPU job in a disposable ubuntu runner
  • calls TOYO API for manifest/credentials using a short-lived identity
  • fetches input → computes → uploads output to R2 → returns receipt
        │
        ▼
TOYO member UI
  • preview, choose, download or save result
  • no automatic Yoto card/icon change without a separate confirmation
```

Cloudflare Workflows is a better production orchestrator for this than our
reference Worker's hand-rolled polling: it provides durable steps, sleeps,
retries and waiting for events, and is available on both Workers Free and
Paid. Its Free limits include 3,000 steps/day and 100,000 requests/day shared
with Workers; Paid raises steps/limits. The existing Worker is a good minimal
reference and test harness; a production version should put job records and
retries in Workflows/D1 rather than discovering runs by listing the latest
GitHub runs.

Cloudflare Containers (Workers Paid) are another option if we need to run an
unmodified Python process such as MYM's server. They are not a magic solution
to multi-tenancy: accounts, per-user storage, secrets and the download tools
would still need to be redesigned. A container could host a private/internal
or single-tenant instance first, or host a new API wrapper around MYM's pure
Python modules.

### GitHub Actions boundary

- The workflow must come from the **trusted default branch**. Public visitors
  must not be able to supply arbitrary workflow YAML or code.
- `workflow_dispatch` needs repository write permission. The website backend
  should hold a fine-grained GitHub token or, preferably, a GitHub App
  installation token limited to **Actions: Read and write** on the one
  compute repository. Visitors never receive it.
- Do not pass API keys, private signed download URLs or other secrets as
  workflow-dispatch inputs: inputs are part of the workflow run record. Pass an
  opaque job ID and have the runner exchange it (for example with a GitHub
  OIDC token or short-lived Worker-signed ticket) for the actual input.
- Public-repository Actions are not confidential compute. Don't put private
  member files or protected archive contents in public artifacts/logs.
  Compute transfers directly between TOYO-controlled storage and use private
  R2 or another private store for the result. GitHub artifacts expire; ours
  are explicitly seven days. They are hand-off transport, not the library.
- Standard public runners are CPU-only. A hosted job is capped at six hours;
  check current GitHub usage and abuse limits rather than assuming infinite
  parallelism.

## GPU and "agent" compute: the honest choices

MYM's Icon Lab uses local Qwen-Image-Edit or MiniMax-H3-Image weights; Cover
Upgrader can use local Qwen or a Gemini image API. Those generative stages do
not run on a standard free CPU runner. Options, in order of practicality:

1. **Skip or defer heavy raw generation.** Ship the deterministic tools
   first: icon ladder, cover catalogue + print masters, print sheets. They
   add real capability without a GPU bill.
2. **Use a metered image API under TOYO's own account** for new cover/icon
   illustrations. Keep the key in Worker/GitHub secrets, cap spend per member
   and globally, and show the price. A user may bring their own provider key
   for their own job. This turns "free accounts" into one legitimate account
   with a budget.
3. **Use Cloudflare Workers AI** for small, hosted AI steps where its models
   meet the quality bar. Current published allowance is 10,000 Neurons/day
   free across Workers plans, then $0.011 per 1,000 Neurons on Paid. It is
   not the same as running the local MYM Qwen/MiniMax stacks.
4. **Paid GitHub GPU larger runners.** GitHub currently lists a Linux 4-core
   GPU runner at $0.052 per minute, billed for public repositories and only
   available to organizations on GitHub Team or Enterprise Cloud. That is a
   costed option, not part of the free public standard tier.
5. **A self-hosted GPU runner or external GPU/container provider owned by
   TOYO.** The same GitHub Actions job API can target it, with a queue and an
   idle shutdown policy. A GPU sandbox is created per job under one account
   and destroyed afterwards — the legitimate version of the developer's
   create/use/delete idea.

The "agent" part should be narrow. Deterministic image/audio/archive steps
belong in normal Python code in Actions. An LLM/browser agent is useful only
when a person would otherwise make an ambiguous research or visual choice;
it should call a small fixed set of tools, work within token/time budgets, and
leave final acceptance to a member. It should never be handed a credit card,
account passwords or a goal of manufacturing accounts.

## Feature-by-feature view of folding MYM into TOYO

| MYM capability | Runtime today | Hosted/TOYO fit | Recommended move |
|---|---|---|---|
| Pixel icon ladder | Pillow + NumPy | Excellent; already working on Actions | Put behind TOYO member auth and jobs table; UI in Icon Library |
| Cover Art Lab: catalogue search, candidate download, print masters, warnings | Python CPU + public catalogue APIs | Good next CPU job; public artwork rights still need review | Add a `cover_lookup` workflow; show candidates and warnings in TOYO; no auto-"chosen" without member |
| Cover Art Lab review/export | Python CPU | Good, can run beside the lookup job | Promote only explicit choices; store durable results in R2, email/notify when ready |
| Sheet Studio | Mostly browser-side JS/PDF | Good; no GHA needed for most export | Extract as shared UI/components; use TOYO account storage for saved sheets |
| Cover Upgrader | Local GPU or metered Gemini API | Needs model budget/key and consent | Start as optional "AI" mode with TOYO-owned metered key or user-supplied key; not free GHA |
| Icon Lab raw source generation/rework | Local Qwen/MiniMax GPU, multi-minute jobs | Desired but not CPU-hosted | Separate GPU queue/self-hosted runner/provider; deterministic review flow can be reused |
| Yoto library import/publish/rollback | User OAuth + Yoto API | TOYO already has its own linked Yoto accounts and review policies | Integrate through TOYO's existing Yoto connections, never copy MYM tokens or credentials into Actions |
| Libby/Hoopla/Spotify capture, download and archive sources | Local browser automation, library/paid accounts, DRM/ToS-sensitive | Poor fit for shared multi-user compute | Keep on the member's machine. Do not move these credentials or sessions into TOYO/Actions; TOYO's existing archival rules govern its archive work |
| Card compilation, audio conversion/tagging | ffmpeg + user files | Possible CPU job only for material the user may process, with large quotas | Prefer TOYO's existing archive/download pipeline; add narrowly only after rights and storage are defined |
| Diagnostics/report relay | Small Worker/Python | Minor | Not part of the first fold; keep reports redacted |

The key boundary is **creative/print tools are portable; account-bound capture
tools are not**. TOYO's own public terms and archive-access guide already
emphasize entitlement, permissions and protected archive handling. Hosting a
"download from my library" feature for arbitrary members would multiply those
risks; it should not be part of this integration.

## The archive jobs he mentioned

TOYO's public downloading guide describes its existing pattern: a temporary
download copy on Gofile can expire, while a preserved archive is kept in cold
storage and can be restored to a new Gofile copy when delivery is requested.
That is exactly the kind of orchestration a batch runner can do, but the
runner should not become the storage.

For an archive build or cold→hot restore, the job record should carry:

`jobId`, member/request ID, archive version, input manifest hash, operation
(`build_zip` / `restore_copy`), idempotency key, state, attempts, storage
references, expiry/cooldown and receipt.

The Actions runner should fetch the content directly from cold storage,
verify the expected hash, build/stream the ZIP or upload the restored copy to
the hot host, and return only a small signed receipt. Retries reuse the same
idempotency key so they do not create duplicate uploads or consume the same
request twice. Temporary runner files disappear with the job. The durable copy
remains in R2/other cold storage; the hot copy is explicitly temporary.

If Toyo already has these archive workflows, the plan is to **absorb them into
the same job API** rather than rewrite his archive pipeline. We need to see
the current scripts and storage adapters before changing that part.

Cloudflare R2 is useful for the hot/durable side, but it is not a deep-archive
service: Standard is the frequent-access class; Infrequent Access is cheaper
with a 30-day minimum and retrieval charges. It has no Glacier-style deep
archive tier. If "cold" is Google Drive or another provider today, keep that
and use Actions for the transfer. Use R2 lifecycle rules for cleanup and
Infrequent Access only where its access pattern fits.

## Phased plan

### Phase 0 — Discovery and access (before writing integration code)

Get from TOYO:

- application source or at least its API/routes, authentication/session shape
  and Worker source;
- the prioritized list behind "a bunch of other stuff";
- how its current GitHub Actions archive ZIP/restore jobs are triggered and
  where inputs, outputs and secrets live;
- which providers hold cold and hot archive copies and which credentials
  model handles them;
- who pays for AI/GPU use, monthly caps, and whether Toyo's GitHub org has a
  paid plan for larger runners;
- privacy/consent wording for member uploads and public-Actions processing;
- packaging choice: a separate MYM-design Worker/service linked from Toyo, or
  routes and UI directly in TOYO's existing app.

Acceptance: a one-page job inventory with owner, runtime, input/output data,
secret needs, rough time/RAM/GPU needs and legal sensitivity.

### Phase 1 — Fold in the deterministic "studio" tools

1. Replace the reference ad-hoc job polling with a TOYO-owned job model
   (D1 table plus Workflows or equivalent), tied to the existing member ID.
2. Move the already-built icon ladder behind TOYO auth and a per-member quota.
   Add a small creation UI beside the Icon Library: upload/crop → preview →
   choose/download. Keep the result as a draft; don't modify a Yoto card.
3. Add Cover Art Lab's CPU pipeline as a second job type: title/author →
   public catalogue search → candidate images → print-master treatments +
   warnings + provenance. Let a member explicitly choose a result. This is
   likely the next most visible MYM feature for TOYO.
4. Extract Sheet Studio's browser PDF/ZIP work as a shared UI tool. Store
   editable projects against the member's account; only chosen files go to
   R2/export.
5. Use per-member storage prefixes in R2 and enforce input bytes, job count,
   concurrency and retention. Results expire or remain saved according to the
   member's explicit choice.

Acceptance: a member can make and download pixel icons and cover print
masters from TOYO, with no MYM tokens in the browser and no cross-member file
access.

### Phase 2 — Unify the compute queue and archive jobs

1. Define a common job contract: `jobId`, `type`, `ownerId`, `state`,
   `attempts`, `idempotencyKey`, input R2 keys/manifest, output R2 keys,
   error category, created/finished/expiry timestamps.
2. Use a trusted public repository workflow per job type, or one dispatch
   workflow that selects only an allow-listed job handler. Never execute
   member-supplied code.
3. Use a GitHub App token or fine-grained PAT held server-side; inject input
   addresses through short-lived exchange, not public inputs. Pin actions and
   keep secrets out of logs.
4. Add ZIP/package and archive storage transfer jobs by adapting TOYO's
   existing scripts. Validate hashes, make retries idempotent, stream large
   files where possible and set time/size/queue limits.
5. Put outputs in R2 and update D1/Workflow state; GitHub artifacts are only
   short-lived transport. Notify the member or the existing TOYO activity
   system when done.

Acceptance: archive preparation works through the same job states/retries,
with no duplicate hot copies and no secrets or protected content exposed in
public runs.

### Phase 3 — Add AI generation through a controlled, paid or self-hosted path

1. Decide per feature: a metered image API, Cloudflare Workers AI for light
   steps, a self-hosted GPU runner, or "local MYM only for now".
2. Create one TOYO service account and budget. Store keys in Worker/GitHub
   environment secrets. Use short-lived tokens per job where the provider
   supports it. Give each job a hard max duration/cost and kill switch.
3. Port the generation prompt/queue/review portions of Icon Lab and Cover
   Upgrader around this path. Do not claim free GPU compute on standard
   `ubuntu-latest`.
4. Limit autonomous agent behavior to tool calls and recommendations with
   bounded budgets. Final choices remain with the member. Do not build
   account-generation or trial-farming automation.

Acceptance: an opted-in member can run a generation with a visible budget;
failed/over-budget jobs stop safely; no credentials reach the browser.

### Phase 4 — Decide what stays local

Keep these outside the shared hosted compute service:

- library-card logins, Hoopla/Spotify sessions, browser-profile automation and
  DRM/capture flows;
- audiobook or archive downloading from sources whose terms do not allow
  shared multi-user automation;
- any use of another person's Yoto account or tokens;
- local model weights that users install for private local experiments.

Link members to the standalone MYM app for those features, or let TOYO's
existing archival system handle its own authorized content. This keeps the
integrated studio broadly useful without turning the website into a
credential processor for third-party services.

### Phase 5 — Pilot, measure and harden

- Start with a small opt-in TOYO group. Measure job success, p50/p95 wait,
  GitHub/Cloudflare/AI cost per job and expired/abandoned results.
- Add member-visible quota and spend dashboards; alert on failed dispatch,
  artifact leakage, repeated retries and provider billing spikes.
- Update TOYO's privacy notice for artwork uploads, GitHub processing,
  retention and deletion; allow members to delete saved jobs/files.
- Review the open-source licence/attribution (MYM is MIT, TOYO components have
  their own terms) and reuse only code/data TOYO is allowed to use.

## Costs and limits snapshot (checked 2026-12-30)

| Resource | Current documented position | What it means here |
|---|---|---|
| GitHub-hosted standard runners | Free for public repositories; larger runners are billed even on public repos | Good for CPU jobs; don't sell it as unlimited or confidential |
| GitHub GPU larger runner | Linux 4-core GPU listed at $0.052/min; available only to organizations on GitHub Team or Enterprise Cloud | A real option for generation, but needs a plan and budget |
| GitHub hosted job duration | Up to 6 hours per job | Enough for icon/cover/archive jobs; not reason to make workers run forever |
| GitHub artifacts | Temporary; our workflow keeps 7 days | Hand-off only; store durable results in R2/other storage |
| Workers Free / Paid CPU | 10 ms per invocation / default 30 s, configurable to 5 min CPU | Offload heavy work; don't do inference inside a request Worker |
| Cloudflare Workflows | Available on Free and Paid; durable steps/retries/waits | Preferred production orchestrator; Free has 3,000 steps/day and 100,000 requests/day shared with Workers |
| Workers AI | 10,000 Neurons/day free across plans; $0.011/1,000 beyond on Paid | Light hosted AI possible; not equivalent to MYM's local models |
| Cloudflare Containers | Workers Paid only | Could run a Python service/container, but not solve multi-tenancy by itself |
| R2 storage classes | Standard; Infrequent Access with 30-day minimum and retrieval fees | Durable object store; lifecycle cleanup; no deep-archive tier |

These are platform facts at this date, not price quotes for TOYO. Check the
current terms and quotas before committing a budget. The main point is that
the compute stack is affordable when scoped, but "free" applies to GitHub's
standard public CPU runners — not arbitrary GPU workloads and not unlimited
capacity.

## What to ask Toyo now

1. Can you share the app repository (or at least the Worker routes, auth/session
   contract, D1/R2 schema and UI extension points), and which features are in
   your "other stuff" list?
2. What do your current GitHub Actions ZIP/restore jobs look like, and where
   are the cold and hot archive copies stored?
3. Are you comfortable funding a small AI/GPU budget, or should the first
   release be deterministic tools only? Do you have Workers Paid and/or a
   GitHub Team/Enterprise org for larger runners?
4. Can Toyo own the GitHub repository/fork, Cloudflare Worker/R2/D1 resources
   and model-provider account? We should never make the integration depend on
   your personal GitHub token or Michael's machine.
5. Who may use the studio (all members, a role, points-based), and what daily
   job/bytes/retention limits should apply?
6. What uploads/consent/privacy notice is acceptable for public-repository
   Actions processing?

## Plain reply you can send him

> I looked into what you were describing. I think it splits into three parts.
> The GitHub Actions part is a great fit: I've already got the CPU icon
> finisher running there, with a Cloudflare Worker that dispatches it and
> returns the result. The next pieces I'd move are the cover lookup/print
> masters and the archive ZIP/restore jobs, using a proper job queue and R2
> instead of short-lived artifacts.
>
> The "create free accounts with an agent, use their tokens, delete the
> account" part I don't want to build. That's trial/free-tier abuse, it breaks
> the providers' terms and risks the project's accounts. If the goal is
> disposable compute, the safe version is a TOYO-owned service account with a
> budget and ephemeral jobs/sandboxes that are created and deleted inside that
> account. Free GPU isn't included with standard public GitHub runners;
> GitHub's GPU larger runners are paid and plan-restricted, or we can use a
> metered image API/self-hosted GPU for the generative parts.
>
> On folding in the whole app: yes to the studio parts (pixel icons, cover
> print masters, sheet printing, later optional AI generation). I don't think
> the library-card/Spotify capture/download tools should go into a shared
> website — those stay local. For TOYO's own archive jobs, let's use the same
> job system. To plan the actual UI/API integration I'll need your repo or API
> contract, your current archive scripts, and a priority list for the "other
> stuff". My first integration guide is in the repo:
> <https://github.com/michaeljdraper22-sketch/michael-yoto-maker/blob/main/docs/TOYO-INTEGRATION.md>

## Sources

- GitHub Actions billing: <https://docs.github.com/en/billing/concepts/product-billing/github-actions>
- GitHub Actions runner pricing (including GPU): <https://docs.github.com/en/billing/reference/actions-runner-pricing>
- GitHub Actions limits: <https://docs.github.com/en/actions/reference/limits>
- GitHub larger runners and eligibility: <https://docs.github.com/en/actions/concepts/runners/larger-runners>
- GitHub Terms of Service, account requirements: <https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#b-account-terms>
- Manually running a workflow (repository write access): <https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow>
- Cloudflare Workers limits: <https://developers.cloudflare.com/workers/platform/limits/>
- Cloudflare Workflows overview: <https://developers.cloudflare.com/workflows/>
- Cloudflare Workflows pricing: <https://developers.cloudflare.com/workflows/reference/pricing/>
- Cloudflare Workflows limits: <https://developers.cloudflare.com/workflows/reference/limits/>
- Cloudflare Workers AI pricing: <https://developers.cloudflare.com/workers-ai/platform/pricing/>
- Cloudflare Containers: <https://developers.cloudflare.com/containers/>
- Cloudflare R2 storage classes: <https://developers.cloudflare.com/r2/buckets/storage-classes/>
- TOYO Icon Library: <https://ui.yackorder.org/icons>
- TOYO public accounts guide: <https://ui.yackorder.org/guides/toyo/accounts>
- TOYO public Archive Access guide: <https://ui.yackorder.org/guides/toyo/archive-access>
- TOYO public downloading guide (cold archive → Gofile copy): <https://ui.yackorder.org/guides/toyo/downloading>
- TOYO public privacy policy: <https://ui.yackorder.org/privacy>
