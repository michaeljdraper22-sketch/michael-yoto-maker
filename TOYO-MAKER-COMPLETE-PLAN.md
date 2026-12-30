# TOYO Maker — complete delivery plan

**Prepared:** 2026-12-30  
**Goal:** deliver everything TOYO asked for: a browser-only Maker that prepares a
chaptered audiobook, designs matching artwork, publishes to Yoto, and links to
connected-library borrowing information, with TOYO hosting the experience on
Cloudflare and using GitHub Actions only for software build, test and packaging.  
**Current position:** milestone 1, standalone Sheet Studio, is built and awaiting
TOYO review. The audio, publishing and library outcomes are not built yet.

## Sources reviewed

- The TOYO developer's message relayed by Michael, including both the original
  compute suggestion and the later correction that Actions should only build,
  test and package while members' browsers convert audio.
- [TOYO Maker — inbound product direction](docs/TOYO-MAKER-DIRECTION.md), the
  recorded extracts of that message.
- [TOYO Maker plan and to-do](TOYO-MAKER-PLAN.md), whose requirements were
  extracted from TOYO's `TOYO-Maker-Brief.md` at reviewed revision `dff7d0d`.
- The existing [integration handoff](docs/TOYO-INTEGRATION.md),
  [compute roadmap](docs/TOYO-COMPUTE-ROADMAP.md), [GitHub Actions compute
  guide](docs/GITHUB-ACTIONS-COMPUTE.md), the Python audio reference in
  `service/audio.py`, and the [M1 review report](docs/SHEET-STUDIO-WEB-M1.md).

The separately named original `TOYO-Maker-Brief.md` was not present in the
working tree during this review. Its requirements are taken from the existing
recorded plan; if the original file contains an extra requirement, add it to
the decision record before phase 0 closes.

## The outcome, in plain language

A TOYO member signs in on the website, chooses a long recording they own, and
watches their own browser turn it into Yoto-ready tracks without uploading the
book to GitHub or installing Python or FFmpeg. They can check the planned
playlist and duration before anything is uploaded, resume interrupted work,
design the card artwork, explicitly connect their Yoto account through TOYO,
review the destination and publish. In the library area they can see what is
available, borrowed or on hold and open the provider's own player or title
page. TOYO owns the hosting, accounts, secrets, budgets and live services.

## What “everything” means

| TOYO's request | Final result that proves it | Status today |
|---|---|---|
| Standalone browser Sheet Studio, original two-sheet sample, print test | Static build works with no local service; edit/save/reopen/export pass; physical print recorded | Built, packaged and pushed on `toyo/m1-sheet-studio`; review and physical measurement open |
| Prepare an eight-hour chaptered audiobook in a desktop browser | Original 8-hour fixture converts on a reference desktop browser within measured, accepted limits; tab-close resume works; outputs pass duration/order/join checks | Not started |
| Design matching artwork | Browser artwork editor produces approved artwork sizes and a print proof; TOYO's permitted artwork/icon catalogue is selectable | M1 editor and local seam exist; production artwork flow not built |
| Publish to Yoto | A member connects through TOYO, reviews account/artwork/tracks, and publishes idempotently with recoverable errors | Not started; needs mock client and TOYO live account/credentials |
| Connected libraries: availability, loans, holds, provider links | Mock and then approved-provider views cover every state and open the provider's player/title page without capturing borrowed audio | Not started |
| Use Cloudflare and GitHub Actions appropriately | Static/asset hosting and TOYO APIs stay on Cloudflare; public-repo Actions run tests/build/package for software only | M1 static build exists; production CI/deployment and later integration work remain |
| Say which parts extract cleanly and where browsers are limited | Extraction report plus measured audio/browser tests, failures and supported limits | Extraction report delivered for M1; browser-audio limits still unmeasured |

## Rules that are not negotiable

1. **Browser-only member experience.** No Python, FFmpeg install, browser
   extension, or developer tool for members. Audio processing is local to the
   member's browser.
2. **GitHub Actions build software, not member media.** Actions may lint, test,
   build and package this repository. Member recordings, private artwork and
   account tokens never go to public Actions. If a public-repository workflow
   is used, assume its logs and metadata are public.
3. **TOYO owns live access.** TOYO owns Cloudflare deployment, sign-in,
   OAuth/Yoto app credentials, production data stores, test accounts and any
   paid service budget. The browser receives only short-lived, least-privilege
   capabilities, never long-lived tokens.
4. **No borrowed-audio capture.** Library features show availability and
   hand off to approved provider players/title pages. Only authorized local
   files or eligible public-domain recordings enter the editor.
5. **No unmeasured promises.** An eight-hour pass is only claimed after the
   eight-hour test passes on named hardware/browsers. If it fails after bounded
   optimization, show the measurements and obtain a TOYO scope decision.
6. **No silent scope substitution.** A desktop helper, a remote conversion
   relay, a paid GPU path or a lower maximum duration is a new decision for
   TOYO, not a hidden fallback.
7. **No committed private data.** Use invented accounts, original synthetic
   recordings, relative URLs and invented labels in tests, docs and artifacts.

## Delivery sequence

| Phase | Purpose | Main deliverable | Exit gate |
|---|---|---|---|
| 0 | Confirm decisions, owners and limits | Signed-off decision record and test matrix | TOYO approves scope, paths, browsers and interfaces |
| 1 | Close the M1 review | Accepted Sheet Studio plus recorded physical print check | TOYO accepts M1 |
| 2 | Prove long audio in the browser | Reproducible experiment and measured-limits report | GO for audio UI, or explicit scope decision |
| 3 | Ship the browser audio product | Import, convert, resume, review and export workflow | Required fixtures and target browsers pass |
| 4 | Artwork, account and Yoto publish | Production artwork flow, mocks and TOYO-owned live integration | Member can publish safely and recover from failures |
| 5 | Connected libraries | Approved provider interface and member library view | TOYO and provider access approved; live links tested |
| 6 | Pilot, CI and final handoff | Hardened release, runbooks, notices and acceptance report | TOYO can operate and review without Michael's machine |

Phases 2 and 4 can be planned in parallel after M1 acceptance, but no audio UI
is promised before phase 2 passes and no live Yoto call is claimed without
phase 4's TOYO-owned credentials. Start each implementation phase only when its
entry gate is recorded.

---

## Phase 0 — Confirm inputs and ownership

**Owner:** Michael + TOYO developer. **Status:** open.

- [ ] Record written approval of the overall scope and of M1 as the first
  increment.
- [ ] Agree the web placement: separate static site, iframe or integrated TOYO
  page. Record the production and preview paths, e.g. `/tools/maker/`.
- [ ] Get TOYO's browser/device matrix: Chrome, Edge, Firefox and Safari
  versions; Windows/macOS desktops; phones/tablets; minimum practical RAM.
- [ ] Get current Yoto limits confirmed by TOYO rather than relying on MYM's
  Python defaults. Baseline to verify: MP3 or AAC/M4A input/output accepted by
  Yoto; per-track maximum about 100 MiB and 60 minutes; per-card maximum about
  500 MiB and 100 tracks; artwork/icon dimensions and formats.
- [ ] Agree replaceable interface shapes: permitted icons/artwork, connection
  status, upload preparation/progress, publish result and recovery, library
  records. Names in this plan are proposals until recorded.
- [ ] Confirm ownership: TOYO Cloudflare/repository/OAuth/Yoto test account;
  who runs live tests; who supplies mock fixtures; who reviews each phase.
- [ ] Record privacy/retention/terms decisions for artwork, audio drafts,
  converted tracks, logs and library data.
- [ ] Confirm no existing repository licence or instruction conflicts; retain
  MIT notices and record any new codec/font obligations.
- [ ] Put the answers in one versioned `docs/TOYO-DECISIONS.md` with date,
  owner and links to evidence.

**Exit:** decisions recorded; phase 1 accepted; at least one named desktop
browser and hardware profile approved for the audio experiment.

## Phase 1 — Finish the Sheet Studio review

**Owner:** coding agent for fixes; Michael/TOYO reviewer for acceptance.
**Status:** implementation and review package complete; acceptance open.

- [x] Separate static entry at `web/sheet-studio/`; desktop app untouched.
- [x] Original two-sheet sample; edit, add sheets, autosave, clear draft,
  backup/reopen, PDF/PNG/JPG export.
- [x] Untrusted import validation, bounded dimensions/bytes/counts, missing and
  unreadable-artwork placeholders and export warnings, explicit remote-image
  consent, host artwork/icon seam.
- [x] Real-browser desktop and mobile-touch evidence; 27 checks pass in the
  latest run; offline validator tests 11/11 pass.
- [x] Package and push revision `7113641` on `toyo/m1-sheet-studio`.
- [ ] Michael sends TOYO the [static ZIP](deliverables/TOYO-Maker-M1-Sheet-Studio-static.zip),
  [review bundle](deliverables/TOYO-Maker-M1-review-bundle.zip) and [M1 report](docs/SHEET-STUDIO-WEB-M1.md).
- [ ] TOYO serves the static ZIP under its chosen nested path without the MYM
  desktop service and confirms it fits the intended embedding.
- [ ] A reviewer with a hardware printer prints the Letter and A4 PDFs at
  **100% / Actual size**, Fit to page off, measures the first card, overlays a
  physical CR80 card, and records printer/browser, measurements and outcome in
  the report. Automation cannot check paper dimensions.
- [ ] Fix only defects or agreed review feedback; rerun the same evidence and
  repin the packages.
- [ ] TOYO records M1 acceptance or a dated list of requested changes.

**Exit:** M1 accepted and physical print record completed. Until then no
milestone-2 implementation starts. This is the only phase currently ready for
external review.

## Phase 2 — Prove eight-hour audio works in a browser

**Objective:** discover the real limits before building a polished audio UI.
This is the highest-risk part of the whole request and gets a dedicated spike.

### 2.1 Turn the Python reference rules into testable shared rules

- [ ] Read `service/audio.py` and its job manifest format; list every rule that
  chooses chapter order, splits tracks, estimates bytes/duration, normalizes
  loudness and groups tracks into cards/playlists.
- [ ] Move those decisions into pure functions over plain JSON data, with no
  filesystem, FFmpeg or desktop dependency. Keep desktop callers working.
- [ ] Define golden cases for: short chapters; a chapter over 60 minutes; a
  chapter under 60 minutes but over byte limit after encoding; exact limits;
  unmarked long audio; missing chapters; stable ordering.
- [ ] Implement the browser-side rules and compare outputs with Python on the
  same fixtures. No browser experiment may invent its own conflicting limits.
- [ ] Label every baseline limit “provisional until TOYO confirms”.

### 2.2 Choose one input and one output for the proof

- [ ] Prefer the common prepared-audiobook path: chaptered MP3 in, Yoto-ready
  MP3 out at the confirmed bitrate/sample rate. Confirm whether M4A/M4B is a
  required first input; add it only after the baseline if not.
- [ ] Confirm loudness target and encoding parameters against the Python
  reference and TOYO's current requirements.
- [ ] When an input track already meets every requirement and needs no change,
  keep it without re-encoding. Record why the decision was safe.
- [ ] Estimate bytes before conversion and show how many Yoto cards/playlists
  a book needs. As a sanity check only, 128 kbps for eight hours is about
  461 MB; real encoded size, metadata and confirmed limits decide grouping.

### 2.3 Build the smallest truthful conversion spike

- [ ] Compare a slim local FFmpeg WebAssembly build with a WebCodecs/WebAssembly
  encoder path. Pick the one that stays under Cloudflare Static Assets' 25 MiB
  per-file limit and can produce accepted output. Record build size, licence
  obligations and whether shared-memory headers are required.
- [ ] Process the selected file in worker threads and bounded input segments.
  Do not load or decode the whole eight-hour book into one WASM heap.
- [ ] Keep the UI responsive; expose current stage, processed time, bytes,
  throughput estimate, cancel, cleanup and expected free space. If thread
  isolation requires COOP/COEP, test whether that conflicts with TOYO's iframe
  embedding and provide a single-thread measurement if needed.
- [ ] Write finished segments to Origin Private File System or equally suitable
  browser storage. Persist source identity, settings, chapter boundaries,
  segment status and hashes separately from the media bytes.
- [ ] After a tab closes, let the member reselect the source, verify it is the
  same recording, and resume at the first unfinished segment. Never treat a
  filename alone as proof of identity.
- [ ] Export a resumable draft/records bundle and provide a clear action to
  remove temporary segments and free storage.

### 2.4 Quality, joins and grouping

- [ ] Keep one loudness target across chapters within measurement tolerance;
  check peaks and avoid clipping.
- [ ] Cut only at safe boundaries. Verify no dropped or repeated spoken audio
  at joins and no unintended gap. Use frame/sample-aware trimming or bounded
  preroll, not a blind MP3 byte split.
- [ ] Record actual duration, track order, sample rate, bitrate, channel count,
  normalized loudness and output hashes.
- [ ] Group finished tracks only after applying confirmed per-track and
  per-card limits. Show predicted playlist count and why it changed before
  any upload.

### 2.5 Required experiment matrix and evidence

Run repeatable original synthetic fixtures. Keep generators and small proofs
in the repository; do not commit multi-gigabyte raw fixtures.

| Fixture | What it must expose |
|---|---|
| 10-minute original recording | Basic correctness and overhead |
| 1-hour recording | Long-segment behavior and memory growth |
| 8-hour chaptered book on a desktop/laptop browser | The headline feasibility requirement |
| One long unmarked recording crossing at least one required split boundary | Automatic splitting without chapter metadata |
| Close tab midway, reopen and reselect source | Resume starts at the first unfinished segment, not from zero |
| Cancellation and storage-pressure cases | Safe stop, cleanup and meaningful UI error |

For each run record: browser and version, OS, CPU, RAM, available storage,
input format/size/duration/chapters, output settings, processing time and
realtime factor, peak browser/WASM memory or the closest reliable measurement,
temporary and final storage, UI responsiveness, cancel latency, resume result,
output sizes/durations/order/loudness/join checks, console/network errors and
anything not tested.

Test the named primary desktop browser first, then as many approved targets as
hardware permits: Edge, Firefox, Safari/macOS, then representative
phones/tablets for smaller projects and artwork. State untested combinations
plainly.

### 2.6 Go/no-go decision

The proof is a **GO** when all required fixtures, including eight hours on the
agreed reference desktop, finish with correct output, acceptable
responsiveness, no crash/out-of-memory, working cancellation/resume and a
tested-limits report TOYO accepts.

If eight hours fails, try a bounded set of engineering improvements: smaller
segments, lower-memory encoding, single- versus multi-thread, storage
streaming, or another encoder build that meets the output contract. Record
each result. If it still fails, stop and send TOYO the failing stage and
measurements. Do not quietly move conversion to GitHub Actions, a desktop
helper or a remote server. TOYO may then reduce the supported limit, fund a
compliant hosted relay as an explicit scope change, or defer until browser
capabilities change. **Deliverable:** browser-audio proof report, reproducible
fixtures/prototype and this recorded decision.

## Phase 3 — Ship the browser audio product

**Entry gate:** phase 2 recorded GO and TOYO accepted the tested limits.

- [ ] Build the member workflow against the proven conversion engine:
  choose local recordings or already-prepared files; show analyzed duration,
  chapters, format and any unsupported item before starting.
- [ ] For an existing MYM project, read its `manifest.json`, let the member
  match/select the corresponding audio files, preserve card groups, titles and
  order, and list missing tracks before anything is published.
- [ ] Present a clear preflight: input details, planned track names/order,
  splits, predicted output size, playlists/cards needed, loudness/encoding
  changes, free-space need and items that will not be uploaded.
- [ ] Provide progress, estimated remaining work, responsive UI, cancel and
  cleanup. Persist completed segments and records so reload/reselection resumes
  at the first unfinished segment.
- [ ] Preserve unchanged compliant tracks; apply consistent loudness to tracks
  that are encoded; run automated boundary checks on every produced split.
- [ ] Let the member export a portable draft (segments plus manifest/records)
  and clear temporary browser files independently of keeping their design.
- [ ] Add regression tests for the required fixtures and boundary cases; rerun
  on target browsers after every codec/storage change.
- [ ] Publish exact supported browsers, memory/storage advice, tested maximum
  duration and known limitations in member-facing help and the handoff report.

**Exit:** a TOYO reviewer using invented/synthetic material completes the full
workflow on approved targets and accepts the tested limits. The application
does not claim eight-hour support on untested devices.

## Phase 4 — Artwork, Yoto account and publishing

### 4.1 Production artwork and icon flow

- [ ] Reuse the proven Sheet Studio editing/rendering engine for the matching
  card artwork. Confirm with TOYO which Yoto/Yoto-compatible cover and icon
  sizes, bleed and formats are required; treat existing MYM sizes as proposals
  until confirmed.
- [ ] Let members use their own raster artwork, text, shapes, crop and layers;
  create/preview the matching card design and save it locally. Do not claim
  generative artwork is included unless separately scoped, funded and
  reviewed.
- [ ] Replace the M1 sample catalogue with a production host adapter for
  TOYO-approved artwork/icons: stable IDs, labels, previews, source/licence
  metadata and same-origin or CORS-enabled HTTPS. Keep the local sample as a
  demo fallback.
- [ ] Show missing/unreadable art before export, require explicit consent for
  remote art, preserve current size/dimension checks and retain licence
  notices. No Yoto account/upload actions leak into the artwork seam.
- [ ] Produce the clean cover/card proof at confirmed dimensions and have TOYO
  inspect it.

### 4.2 Replaceable mock provider and failure-state client

- [ ] Define one small interface and a mock provider using invented accounts
  and fixtures only. Cover permitted icons/artwork, account connection/status,
  destination confirmation, upload preparation, per-track progress, publish
  and library reads.
- [ ] Model at least: upload capability expires, second track fails, member
  double-clicks Publish, response is lost after playlist creation, connection
  drops, member switches accounts, and temporary provider unavailability.
- [ ] Before final Publish, display destination account, artwork, exact track
  order and playlist groups; require confirmation for that account/draft.
- [ ] Send an idempotency key per reviewed publish. On an unknown result,
  reconcile the existing playlist instead of blindly creating another. Resume
  missing uploads without redoing completed tracks.
- [ ] Require a member who changes destination account to reconfirm and keep
  old prepared uploads from crossing accounts.
- [ ] Show success, pending and recoverable-error states in plain language;
  never leave a spinner as the only outcome.
- [ ] Make the provider replaceable at the network boundary so tests can run
  without a Yoto account or credentials.

### 4.3 TOYO-owned live Yoto connection

- [ ] TOYO implements/provides OAuth and holds long-lived Yoto tokens
  server-side. The web app receives only short-lived status/capabilities.
- [ ] Early in this phase, TOYO runs a direct-browser-upload spike against a
  real upload destination using its own test account. If the browser is
  refused, record the redacted error and let TOYO decide whether it supplies a
  streaming relay under its own budget.
- [ ] Implement publish through TOYO's server boundary with confirmation,
  idempotency and reconciliation from 4.2. No secrets enter the static bundle,
  source maps, browser storage or logs.
- [ ] TOYO runs live tests: connect, publish a small synthetic playlist,
  confirm it in TOYO/Yoto, retry a duplicate request, recover from a dropped
  response, and disconnect/change account. The coding side supplies mock
  coverage, reproducible client behavior and redacted diagnostics.
- [ ] Record known limits, provider errors and operator recovery steps.

**Exit:** mock scenarios pass; TOYO's test account confirms a reviewed
synthetic book publishes safely and idempotently through the live adapter;
artwork proofs are accepted. Without TOYO's credentials/live tests this phase
can report mock completion but not full publishing completion.

## Phase 5 — Connected-library view

- [ ] Agree the library provider contract with TOYO. Start with invented
  records and supported public links; TOYO pursues official Hoopla/OverDrive
  access. Do not scrape private sessions or ship library credentials.
- [ ] Implement sample states for available, borrowed, on hold, expired,
  disconnected and temporarily unavailable. Each record names the provider,
  title and status accurately; mock data is visibly not real availability.
- [ ] A current loan opens the provider's own player; a hold opens the
  provider's title page. Do not embed credentials, download/capture borrowed
  audio, or pass streaming URLs through MYM servers.
- [ ] Allow only an authorized local file or eligible public-domain recording
  to enter the Maker editor; show why an unavailable title cannot be imported.
- [ ] Add TOYO's approved live adapter only where an API/agreement permits it.
  Run provider-approved tests with TOYO; mark features awaiting access as
  unavailable rather than inventing live data.
- [ ] Retest privacy: library state is read-only, provider links are explicit
  navigation and no library credentials/tokens enter the static build.

**Exit:** mock state coverage is complete and approved-provider live links are
tested by TOYO. Providers that have not granted access remain honestly listed
as blocked scope, not silently replaced by unauthorized access.

## Phase 6 — CI, deployment, pilot and final handoff

### 6.1 GitHub Actions for maintaining the software only

- [ ] Add a least-privilege workflow on the public repository that runs
  JavaScript unit/validator tests, Python reference tests, browser acceptance
  tests and fixture-generation checks.
- [ ] Build and attach the static runtime ZIP, review bundle, hashes and test
  report. Pin Actions by full commit SHA and avoid secrets in pull-request
  workflows.
- [ ] Confirm through logs/artifacts that CI handles only synthetic fixtures
  and repository software. It must not run member conversions, receive member
  recordings or hold Yoto/library tokens.
- [ ] Keep the deterministic icon-compute integration as separate existing
  work; it is not permission to move audiobook conversion into Actions.

### 6.2 TOYO Cloudflare deployment

- [ ] TOYO serves the production static assets under the agreed path; test
  nested routes, caching, Content Security Policy, MIME types and any headers
  required by worker/codec isolation.
- [ ] Use TOYO-owned Workers/R2/D1 or its existing backend only for agreed
  short-lived capabilities, job records, uploads/publish and library reads.
  Keep heavy member conversion out of Cloudflare Workers and out of GHA.
- [ ] Check the largest runtime asset against Cloudflare's 25 MiB per-file
  limit at every phase, including WASM/codec files and source maps.
- [ ] Verify production network destinations: same-origin static files by
  default; TOYO API, approved asset hosts and Yoto destinations only for
  explicit actions. No analytics/telemetry are added silently.
- [ ] Set retention for temporary uploads/results and document backup,
  deletion, rate limits, incident response and budget caps.

### 6.3 Controlled pilot

- [ ] Pilot first with invented accounts and synthetic material in
  TOYO-controlled staging. Exercise long-audio limits, cancellation/resume,
  artwork mistakes, account switch, publish retry and library states.
- [ ] Then run a small consented pilot on named hardware with real members only
  through TOYO's accounts/privacy terms. Measure completion, time, storage,
  failures and support needs; do not publish private titles or recordings.
- [ ] Fix release-blocking defects, rerun regression/security checks and pin a
  release revision. Keep desktop MYM working for its existing users.

### 6.4 Final handoff package

- [ ] Pinned branch/commit, downloadable static build, deployment instructions
  and exact test commands.
- [ ] Original samples/synthetic fixtures, expected outputs, measured browser
  limits and clean print proof.
- [ ] Documented replaceable provider functions with success/failure examples,
  known limits and TOYO's open decisions.
- [ ] MIT licence/third-party notices including every bundled codec/WASM/font
  and its source/build licence.
- [ ] Privacy/data-flow map, retention and no-secrets checklist.
- [ ] A short acceptance report from TOYO naming anything not tested or not
  deployed.

**Exit — whole effort done when:** a member can open Maker from TOYO's site in
a supported browser, prepare a tested eight-hour audiobook locally, design its
artwork, explicitly review and publish it through TOYO's live Yoto integration,
see provider-backed library states when access exists, and do all of it
without desktop tools or exposed credentials. Every claimed result has a named
browser/hardware proof; anything unmeasured is stated as a limitation.

## Ownership

| Area | Michael / coding agent | TOYO / developer |
|---|---|---|
| Scope and review | Send packages, answer technical questions, record changes | Approve scope and each phase; name reviewer and response target |
| Code and automated tests | Build, test, document, fix | Review, test on official target environments |
| Cloudflare hosting | Supply static build and documented headers/routes | Own deployment, domain/path, runtime accounts and production storage |
| GitHub Actions | Author CI for repo tests/build/package | Own/fork repo, quotas and settings; confirm policy |
| Audio limits and quality | Reference rules, browser prototype, measurements, UI | Confirm current Yoto limits and accept tested limits |
| Artwork/icons | Editor, picker adapter, proofs | Final dimensions, permitted catalogue, CORS/hosting and rights |
| Accounts/Yoto | Mock provider, client behavior, recovery logic | OAuth, secrets, live account, direct-upload test and final go-live |
| Library | Mock states, safe links/UI | Approved provider access, live data contract, privacy terms |

## Critical path and immediate actions

1. **Now:** Michael sends the M1 review package and this plan to TOYO, performs
   or assigns the physical print measurement, and asks for the phase-0
   decisions in one message.
2. **On M1 acceptance:** build synthetic fixtures and shared audio rules while
   running the codec/size spike. Do not polish audio screens yet.
3. **On eight-hour GO:** ship the audio workflow against the measured engine.
   In parallel, define the artwork/account/publish mocks so TOYO can implement
   its side.
4. **On mock review:** TOYO runs the live upload/publish spikes with its own
   test account; fix reconciliation against real responses.
5. **On Yoto live pass:** complete approved library links, run the controlled
   pilot and package the final release.

The shortest honest answer to “can we do everything?” is: **yes for the
legitimate product scope above, provided the phase-2 eight-hour proof passes
within limits TOYO accepts and TOYO supplies its owned live access.**
