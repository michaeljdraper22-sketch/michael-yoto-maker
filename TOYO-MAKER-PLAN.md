# TOYO Maker — plan and to-do

**Status (2026-12-30):** Milestone 1 has been implemented and packaged as a
reviewable handoff on branch `toyo/m1-sheet-studio`. TOYO's scope, mount-path
and browser approvals are not recorded, and the milestone review and physical
print check remain open. Milestones 2–4 have **not** started.
**Requirement source:** TOYO's brief `TOYO-Maker-Brief.md`.
**Relayed direction and compute boundary:** [TOYO Maker inbound direction](docs/TOYO-MAKER-DIRECTION.md) (TOYO's first Sheet Studio ask, the eight-hour browser goal, and the later correction that Actions only build/test/package while members' browsers convert audio).
**Source revision reviewed:** `michaeljdraper22-sketch/michael-yoto-maker` at `dff7d0d`.
**Working relationship:** Michael + coding agent build in Michael's repository; TOYO owns deployment, accounts and live integrations.

## Outcome

Give TOYO members a **browser-only Maker**: they can turn their own chaptered recording into a Yoto playlist, create matching artwork, and print a sheet of labels without installing Python, FFmpeg, a browser extension or developer tools.

The first reviewable handoff is **only the standalone Sheet Studio**. Audio preparation, uploads and library integration follow in order and are reviewed before the next milestone starts. Keep the existing desktop MYM app working for its current users.

## Working rules

- [x] Keep desktop MYM working; add the web entry separately rather than replacing desktop files.
- [x] Use a normal static HTTP server for development. The deployed site must open without localhost, Python, FFmpeg, extensions or developer credentials.
- [x] TOYO owns live deployment, sign-in/accounts and production integrations. Use mock data until an interface is agreed.
- [x] Do not put long-lived Yoto tokens, library credentials or private browser sessions in the web build.
- [x] Do not put member conversions on GitHub Actions. Use Actions only for CI, tests and packaging software in this repository that maintains it.
- [x] No automated free-account creation, token pooling or account rotation. Any paid or hosted service must be a TOYO-owned account with a budget.
- [x] Do not commit personal data: use invented accounts, original/synthetic recordings, no local machine paths, private titles, temporary upload links or credentials.
- [x] Do not start milestone 2 until milestone 1's handoff is reviewed.

## Progress overview

| Milestone | Status | Primary deliverable | Review gate |
|---|---|---|---|
| 0. Confirm plan and inputs | Open — no TOYO approval recorded | Agreed scope, decisions and working branch | Michael and TOYO approve scope and M1 |
| 1. Standalone Sheet Studio | Implemented — awaiting TOYO review | Static web build, original two-sheet sample, print proof and test report | TOYO reviews M1 before audio work |
| 2. Browser audio proof | Not started | Measured long-audio conversion experiment and tested-limits report | Review measurements and decision before porting audio UI |
| 3. Account, upload and library interface | Not started | Mock-driven screens and a documented replaceable provider interface | Live Yoto upload and auth integration tested by TOYO |
| 4. Final packaging and handoff | Not started | Pinned branch/PR, downloadable static build, docs and proofs | TOYO can serve/deploy and review without local tools |

## Milestone 0 — Confirm the plan and inputs

- [ ] Ask TOYO to approve this plan, with milestone 1 as the first build task.
- [ ] Agree where the build will live: separate site/iframe or integrated page, and confirm the nested path (example `/tools/maker/`).
- [ ] Get TOYO's browser/device matrix: supported Chrome/Edge/Safari/Firefox versions, phones/tablets and minimum memory.
- [ ] Confirm current Yoto limits with TOYO; do not assume older upstream defaults are final.
- [ ] Ask TOYO for its intended replaceable interfaces (even as mock names): permitted icons, Yoto connection, upload preparation/progress, publish, and library reads.
- [ ] Confirm ownership: branch/PR workflow in Michael's repo, who runs live Yoto tests, who supplies mock fixtures, and who approves each handoff.
- [ ] Confirm there are no existing instructions, licences or constraints in the reviewed tree that conflict with this plan.
- [ ] Agree on check-in points: one short review after each milestone, no silent expansion of scope.

**Milestone 0 is done when:** scope and ownership are recorded, the browser/deployment constraints are agreed, and milestone 1 is explicitly approved for build.

## Milestone 1 — Standalone Sheet Studio (first reviewable change)

### 1.1 Extract the editor

- [x] Create a separate web entry point rather than reusing the desktop shell.
- [x] Bring over the sheet editor's own UI, rendering, export, project model, sheet helpers and local autosave.
- [x] Trace startup in the reviewed `app.js` and remove dependencies on desktop jobs, account settings, diagnostics, local folders, Cover Atlas, Home/Library screens and the Yoto shell.
- [x] Remove the Cover Atlas startup replacement so first run uses the provided local sample or a blank sheet.
- [x] Make every asset path relative to the deployed folder so it works under `/tools/maker/`.
- [x] Scope styles under a dedicated wrapper; provide a separate page-only reset for the standalone demo.
- [x] Isolate the standalone autosave database/prefix from the desktop MYM origin so it never overwrites desktop work.
- [x] Keep desktop `index.html`, `server.py`, desktop JS/CSS and existing tests working.

### 1.2 Basic member workflow

- [x] Place the member's own images (raster types only) and text; shapes/crop/layer controls included where they belong to Sheet Studio.
- [x] Create a second sheet and switch between pages.
- [x] Save a portable `.mym` backup containing every sheet.
- [x] Reopen a `.mym` and preserve the intended designs.
- [x] Export a PDF, PNG (and JPG where the existing export offers it).
- [x] Keep autosave local and provide a clear action to remove the autosaved draft.
- [x] Include a bundled original two-sheet sample so a contributor can run the full demo without any external service.

### 1.3 Untrusted imports and privacy

- [x] Treat every imported project as untrusted: validate schema/version and rebuild only known fields.
- [x] Bound sheet count, cards per sheet, layer count, image dimensions, embedded image bytes, file size and text lengths.
- [x] Permit only supported raster image types/signatures; reject or mark SVG, script URLs, `blob:`, insecure sources and oversized images.
- [x] Show missing/unreadable artwork with a clear placeholder and mention it before export.
- [x] Never fetch a remote image from an imported project until the member explicitly chooses to load it; list the source first and allow decline.
- [x] Keep declines/failures as missing artwork, never as silent loads.
- [x] Add a restrictive content policy for the standalone page; include no analytics/telemetry.
- [x] Verify the normal flow makes only same-origin static requests; remote requests occur only after explicit consent.

### 1.4 Artwork and icon seam for TOYO

- [x] Provide a small in-memory interface for TOYO to supply permitted artwork and icons with stable IDs, labels, previews and source URLs.
- [x] Document the interface and include a local sample asset catalogue so standalone works with no host.
- [x] Let a member open an Artwork & icons picker, explicitly choose an item, and insert it into the selected card.
- [x] Treat artwork as a full-card image; treat icons as a small badge whose placement can still be edited.
- [x] Require host assets to be same-origin or CORS-enabled; cap size/type and explain failures.
- [x] Keep Yoto account, upload, publish and library actions out of this seam until milestone 3.

### 1.5 Acceptance test and evidence

- [x] Serve the static build under a nested path such as `/tools/maker/` with the desktop service stopped.
- [x] Open the original two-sheet project, edit it, save `.mym`, reload and verify autosave, reopen the saved file, and export PDF/PNG.
- [ ] Print Letter and A4 at 100% / Actual size with Fit to page off.
- [ ] Measure a printed card against a physical CR80 card and record the result. If no printer is attached to the build environment, record that explicitly and hand the measurement step to the reviewer — do not claim it was done.
- [x] Check the browser Network panel for unexpected requests, `/api/` calls, analytics or localhost destinations.
- [x] Run a mobile touch test: open, switch sheets, select/drag a layer, use the inspector/picker and export.
- [x] Report browser version, OS/hardware where relevant, limitations and any failed step honestly.

### 1.6 Milestone 1 handoff package

- [x] Link to the standalone revision/branch or pull request and pin the revision.
- [x] Attach a downloadable static build (serve from a folder; no build step unless one is actually introduced).
- [x] Include the two-sheet original sample and expected clean exports.
- [x] Include the print comparison and measurement record.
- [x] List any remaining desktop dependencies — target is none for M1; call out anything that remains.
- [x] Include exact test commands, output directory, largest asset size, nested-path instructions, required headers and all network destinations.
- [x] Include licence and third-party notices; list fonts/codec builds only if bundled.

**Milestone 1 is done when:** TOYO can serve the folder, open the sample without local services, edit/save/reload/export, see the missing-artwork and remote-consent behaviour, use the artwork/icon seam, and review the print proof and test report.

**Review status (2026-12-30):** The implementation, evidence, static ZIP and
review bundle are ready on branch `toyo/m1-sheet-studio`; see
`docs/SHEET-STUDIO-WEB-M1.md`. The automated checks pass. A TOYO reviewer still
needs to review this handoff, and a person with a physical printer must do the
two unchecked calibration checks above. Until that review is recorded, M1 is
pending — not accepted by TOYO — and M2 must not start.

## Milestone 2 — Prove long audio works in the browser

Run a focused experiment **before** porting every audio screen.

### 2.1 Extract the rules from the Python reference

- [ ] Read `service/audio.py` and related job manifest format.
- [ ] Extract chapter ordering, split decisions, size estimates and card grouping into functions that take plain data.
- [ ] Compare browser results with Python on the same fixtures.
- [ ] Confirm current Yoto limits with TOYO before using any upstream default as final.

### 2.2 Agree inputs and one supported output

- [ ] Support local recordings and prepared files the member already has.
- [ ] For an existing MYM project, read `manifest.json`, let the member choose matching audio files, and preserve card groups, titles and order.
- [ ] Explain missing tracks before publishing.
- [ ] Start with one input format and one Yoto-compatible output; report exactly which formats were tested.
- [ ] Skip re-encoding when an unchanged file already meets requirements.

### 2.3 Browser conversion worker

- [ ] Evaluate a local codec build such as FFmpeg WebAssembly; check bundle size against Cloudflare's 25 MiB per-file limit early.
- [ ] Read from the selected file and process bounded segments; do not decode a whole book into memory.
- [ ] Keep the interface responsive and show progress, cancellation and free-space needs.
- [ ] Save finished segments plus source/settings/chapter-boundary records in browser storage.
- [ ] After a tab closes, allow file reselection, verify the source, and resume at the first unfinished segment.
- [ ] Let the member export a draft and clear temporary files.

### 2.4 Audio quality and grouping

- [ ] Keep a consistent loudness target across chapters.
- [ ] Check boundaries for gaps, cut words, repeated audio and clipping.
- [ ] Show how many playlists the book needs before any upload.
- [ ] Confirm card limits (tracks, duration, size) with TOYO.

### 2.5 Required audio tests

- [ ] Ten-minute original or synthetic recording.
- [ ] One-hour file.
- [ ] Eight-hour chaptered original or synthetic book on a desktop/laptop.
- [ ] One long track without chapter markers.
- [ ] Close the tab midway and resume; verify it restarts at the first unfinished segment after reselecting the source.
- [ ] Verify duration, track order and clean joins.
- [ ] Record browser version, hardware, processing time, storage, memory where measurable, and failures.
- [ ] Test smaller projects, design and (when available) publishing on phones/tablets; state tested limits before members begin.

### 2.6 Fail-safe rule

- [ ] If the eight-hour test fails, stop and return the measurements and failing stage.
- [ ] Keep the browser-only requirement visible. Do not quietly substitute a desktop app or remote conversion job; a relay/remote conversion would be a scope change and needs explicit agreement.

**Milestone 2 is done when:** Toyo has honest timing/memory/storage results for the required fixtures and accepts the tested limits.

## Milestone 3 — Give TOYO a clean interface for accounts, uploads and library

Build screens against a small replaceable interface with mocked responses. Names below are examples for discussion, not final API commitments.

| Browser action | Interface the TOYO integration must eventually supply |
|---|---|
| Choose an icon | A list of permitted icons with previews and stable references |
| Check Yoto connection | Account display name, publishing permission and a connect action |
| Prepare a track upload | A short-lived upload destination and a track reference |
| Check upload progress | Pending, ready or failed status for that member's track |
| Publish a reviewed playlist | Playlist reference or a recoverable error; repeat requests return the existing result |
| View library | Availability, current loans, holds and a supported provider link |

### 3.1 Mock states and failure cases

- [ ] Build a replaceable mock provider and sample records using only invented account data.
- [ ] Model upload link expiry, failed second track, double-click on Publish, and a lost response after playlist creation.
- [ ] Resume missing uploads and reconcile a previous playlist result before creating another.
- [ ] Require a member who switches accounts to reconfirm the destination.
- [ ] Show the destination account, artwork, track order and playlist groups before final confirmation.
- [ ] Provide clear success, pending and recoverable-error states.

### 3.2 Live connection boundaries

- [ ] TOYO handles OAuth and keeps long-lived Yoto tokens server-side; the web build receives only short-lived capabilities/status.
- [ ] Test direct browser uploads to a Yoto upload destination early, using TOYO's own test account/credentials.
- [ ] If direct upload is rejected, record the browser error with private values redacted and report it so TOYO can assess a streaming relay.
- [ ] TOYO owns live Yoto integration testing; Michael/coding agent supply the contract, mocks and reproducible client behaviour.

### 3.3 Library view boundaries

- [ ] Include sample states: available, borrowed, on hold, expired, disconnected, temporarily unavailable.
- [ ] A current loan opens in the provider's player; a hold leads to the provider's title page.
- [ ] Only an authorized local file or eligible public-domain recording can enter the editor.
- [ ] Do not capture borrowed audio or send library credentials/browser sessions into the web build.
- [ ] Start with mock records and supported Hoopla links; TOYO pursues approved OverDrive access.

**Milestone 3 is done when:** mock flows cover all states and recovery cases, and TOYO has run the live upload/publish checks needed to accept the interface.

## Milestone 4 — Package each handoff

For every reviewable milestone:

- [ ] Send Michael's web branch or pull request and a pinned revision.
- [ ] Provide a downloadable static build.
- [ ] Document minimum build tools, exact build/test commands, output directory, largest asset and nested-path serving.
- [ ] List required browser headers and all network destinations.
- [ ] Check codec bundle size against Cloudflare Static Assets' 25 MiB per-file limit if audio code is added.
- [ ] Include original samples/fixtures, expected outputs and a short test report.
- [ ] Preserve the MIT notice and list third-party licences (including codec builds and fonts if any are added).
- [ ] Document every function TOYO must supply, with success/failure examples, known limits and open decisions.
- [ ] Use only invented account data; remove credentials, local paths, private titles and temporary upload links from examples/logs/screenshots.
- [ ] If GitHub Actions are used, they only build/test/package the maintaining repository — never run member conversions or hold member credentials.

## Dependencies and ownership

| Area | Michael / coding agent | TOYO / developer |
|---|---|---|
| Code and tests | Extract/build in MYM repo, maintain desktop compatibility, write tests | Review, test on TOYO's target environments |
| Artwork/icons | Client interface, local sample, mock states | Permitted lists, stable references, production asset hosting/CORS |
| Accounts and OAuth | Browser contract/mocks, safe state handling | Sign-in/session, Yoto OAuth, server-side token storage |
| Yoto upload and publish | Client UI, retry/reconciliation behaviour against mocks | Live upload destinations, real-account tests, relay decision |
| Library | Mock records and provider links | Approved access, live provider data, policy |
| Hosting | Static-folder build, relative paths, asset-size report | Cloudflare deployment, domain/path, headers if any |
| Privacy/licence | Avoid credentials/private data, notices in build | Privacy wording, retention, permissions/terms |

## Decisions needed from TOYO before or during the relevant milestone

- [ ] Approve the plan and milestone 1 as the first build task.
- [ ] Where will the web entry be mounted/served and should it be an iframe or integrated page?
- [ ] Which browsers and phone/tablet versions must be supported?
- [ ] What are the current Yoto limits for playlists, tracks, duration, artwork and icon sizes?
- [ ] What exactly should the mock interfaces be named/shaped?
- [ ] Can TOYO provide a safe test path for live Yoto uploads, and who owns those credentials?
- [ ] What does Toyo want for icon licensing/rights and stable references?
- [ ] What are the OverDrive/Hoopla access and library-display decisions?
- [ ] What is the acceptable data retention/privacy wording for user images and audio?
- [ ] Who is the reviewer for each milestone, and what is the response window?

## Definition of done for the whole effort

- [ ] A TOYO member can open Maker from a normal website with only a modern browser.
- [ ] They can prepare a long chaptered recording entirely in the browser under tested limits.
- [ ] They can create matching artwork, print a label sheet, and save/reopen their design.
- [ ] TOYO can connect accounts and handle Yoto upload/publish with explicit confirmation and recovery from listed failures.
- [ ] Library features link to provider players/title pages and never handle borrowed playback capture.
- [ ] The desktop MYM app still works.
- [ ] Every milestone has a pinned revision, downloadable build, fixtures/expected outputs, test report, licence notices and known limitations.
- [ ] No credentials or personal data are included in builds, test artifacts or documentation.

## Immediate next step

- [x] Prepare milestone 1 for review on its own branch/static package; do not
  begin milestone 2.
- [ ] Michael sends the review bundle to TOYO's reviewer and records its
  approval or requested changes.
- [ ] Ask specifically: **"Please review milestone 1 (standalone Sheet Studio), confirm the mount path/browsers, and record approval for milestone 2's audio proof."**
- [ ] Only after milestone 1 is accepted: start milestone 2.
