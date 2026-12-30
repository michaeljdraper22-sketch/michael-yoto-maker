# TOYO Maker — browser proof status and handoff

**Prepared:** 2026-12-30 (America/New_York)  
**Plan:** [TOYO Maker complete delivery plan](../TOYO-MAKER-COMPLETE-PLAN.md)  
**Working build:** [`web/maker/`](../web/maker/) plus the unchanged M1
[`web/sheet-studio/`](../web/sheet-studio/)

This is the shortest honest status of the request to fold MYM into TOYO. The
local/browser-owned pieces have a working, tested implementation. Anything
that needs TOYO’s accounts, approved provider access, hosting ownership or a
human acceptance decision is still open and labelled below.

**Real-content follow-up (2026-12-30):** see the
[local real-card test report](TOYO-MAKER-REAL-CARD-TEST.md). The BFG (24 real
chapters) and Blue’s Big Musical Movie Soundtrack (18 real tracks) ran through
the browser audio workspace, Icon Studio generated **336 candidates / 42
chosen 16×16 icons**, and real cover proofs were attempted. Live job
metadata/icons snapshots stayed unchanged. Overall status is **needs review**
because real BFG speech revealed two true-peak-margin findings and heavy
limiter activity; synthetic success was not treated as proof of production
audio quality. The synthetic eight-hour media was deleted as requested.

## What a reviewer can open now

From the repository root:

```powershell
python -m http.server 8787 --bind 127.0.0.1 --directory .
# then open http://127.0.0.1:8787/web/maker/
```

This is a plain static server only for local review. The app itself calls no
server; the M1 build works from any static host. The packaged build lives in
`deliverables/toyo-maker/` after running `tests/package_toyo_maker.py`.

The workspace has six visible areas:

1. **Overview** — explains the local/CI/TOYO boundary and links each flow.
2. **Prepare audio** — choose original sample MP3s or real local MP3s; see
   predicted split parts/cards/bytes/headroom; start/cancel; watch phase,
   processed audio, throughput, ETA and verified output; inspect actual decoded
   duration, loudness, peak, gain/limiter use and hashes; download individual
   tracks or a portable draft ZIP; resume after a tab close by reselecting the
   same source and proving its full SHA-256 identity; clear stored audio
   without clearing other origin data.
3. **Artwork** — embedded Cover Studio: original sample, approved sample
   artwork/icons, local PNG/JPEG/WebP upload, text, circles/rounded shapes,
   drag positioning/pan/zoom crop, layer visibility/order/duplicate/delete,
   autosaved draft, clean 720×1141 JPEG or PNG proof and preview.
4. **Pixel icons** — embedded Icon Studio finishes chapter illustrations you
   supply into Soft / Balanced / Crisp / Crisp+ × Classic / Vivid 16×16 RGBA
   candidates using local Canvas/palette math. It exports chosen PNGs + all
   candidates + manifest/hashes + contact sheet, and registers a local digest
   bound into the mock Publish review. It is a JavaScript approximation of the
   desktop finisher, not generative illustration or a live Yoto write.
5. **Print sheets** — opens the reviewed M1 build; it was not changed by this
   work.
6. **Publish** — visible purple local-mock warning; account choice, exact
   cover/order/card review, confirmation bound to a digest, scenario switches,
   progress/status, recoverable retries, idempotent retries and reconciliation.
7. **Connected libraries** — invented records for all six requested states,
   filter tabs/counts, explicit sample player/title-page hand-off in a new tab,
   an explanation refusing borrowed-audio import, and no credentials/streams.

The UI is responsive down to a 390 px mobile viewport for overview, library
and the other screens. The long-audio proof itself is desktop Chrome only;
mobile support is not claimed for 8-hour conversion.

## Plan phase-by-phase

| Phase | Status in this handoff | Evidence / remaining owner action |
|---|---|---|
| 0 — decisions, owners, limits | **Open. Not approved.** A local provisional baseline is recorded. | [Working decision record](TOYO-MAKER-DECISIONS.md). TOYO must approve scope, mount, matrix, limits, owners, privacy/retention. No signature is invented. |
| 1 — close M1 review | **Unchanged; awaiting TOYO.** Static M1 files/sample/report still present and linked. | Send M1 package; reviewer with hardware printer records Letter/A4 at 100% + physical CR80 measurement. Automation does not claim paper correctness. |
| 2 — prove long audio in browser | **Engineering proof implemented and measured on one named desktop Chrome profile.** Formal GO/no-go acceptance remains TOYO’s. | [M2 measured audio report](TOYO-MAKER-M2-AUDIO-PROOF.md), evidence JSON/screenshots in `web/maker-evidence/`, reproducible tests/fixture generator. |
| 3 — ship browser audio product | **Working proof UI, not a production launch.** MP3 input only; single-stream format; no M4A/M4B/WAV/FLAC; draft ZIP export exists but automatic re-import is not implemented. | Audio workspace + measured matrix. Required extra formats/target browsers await TOYO scope and more implementation. |
| 4 — artwork/account/publish | **Artwork flow + replaceable mock client complete locally. Live integration absent by design.** | Cover Studio/exports; [provider contract](TOYO-MAKER-PROVIDER-CONTRACT.md); mock tests. TOYO must supply OAuth/server/live test account and run upload/publish tests. |
| 5 — connected libraries | **All requested mock states/links implemented. No real availability.** | Library model/UI/tests and local placeholder pages. Official Hoopla/OverDrive access/API approval and live adapter are TOYO-dependent. |
| 6 — pilot/CI/final handoff | **CI definition, package builder and handoff docs supplied. GitHub-hosted CI run, Cloudflare deployment and pilot not performed.** | `.github/workflows/toyo-maker-ci.yml` is software-only with full-SHA pins/read-only token. Static ZIP/review bundle built locally. TOYO owns deployment, budgets, real-member pilot, final acceptance. |

## What is proven and what is not

Proven locally:

- shared split/card/byte-estimate rules match the Python desktop reference on
  the golden matrix;
- original synthetic MP3 chapters convert in real desktop Chrome, including
  an eight-hour book, with bounded streaming input/output and verified outputs
  (exact measured details in the M2 report);
- loudness target and peak protection on both ordinary and high-crest input;
- byte-identical pass-through for already-compliant output;
- cancellation removes partial OPFS output, reselecting a source after a tab
  close verifies SHA-256 and resumes without redoing verified tracks;
- Artwork Studio produces a clean 720×1141 JPEG with an approved sample icon
  and records the proof hash used by Publish review;
- mock publishing survives capability expiry, second-track failure,
  connection drop, lost response, unavailability, fast repeated clicks,
  account switch and changed review content;
- simulated library records/actions never expose a link in terminal/error
  states and never import borrowed audio;
- real-browser smoke, offline tests and package scripts run using synthetic
  fixtures with no external network requests from the page.

Not proven / deliberately absent:

- **No live Yoto call, OAuth, real account, playlist or upload capability.**
  Mock ids literally start `mock-`; no Yoto API endpoint exists in the code.
- **No approved live library API/data.** Provider names with invented titles
  are visibly marked sample. Local placeholder pages are not real provider
  players and contain no borrowed audio.
- **No Cloudflare deployment, production DNS/path, hosted OAuth backend,
  database, R2/D1/R2 retention or budget setup.** Packaging/deployment notes
  are supplied; TOYO owns these decisions/resources.
- **No GitHub Actions run from this session.** Workflow exists and its commands
  were selected from passing local tests, but no remote run URL is claimed.
  The build was not committed/pushed/deployed by this agent.
- **No physical print acceptance**, no headed-browser/laptop/Safari/Firefox/
  Edge performance proof, no M4A/M4B or mixed-stream-rate browser proof, no
  certified true-peak/mastering conformance, no multilingual/real-speech
  listening study and no production pilot.
- **No true disk-full hardware test.** A real Chrome test injects a low
  reported storage quota and verifies the UI warning/disabled Start action;
  worker write exceptions are caught and classified, but physically exhausting
  a real disk was not performed.

## How to verify locally

Requirements for tests only: Python 3.12, Node 22+ (or bundled Node), FFmpeg/
ffprobe, `pip install -r requirements.txt playwright psutil`; Chrome or
Playwright Chromium. The static app itself needs none of these installed for a
member.

```powershell
$node = "C:\Users\micha\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe"
$env:TOYO_PYTHON = (Get-Command python).Source
& $node tests\test_toyo_rules.mjs
& $node tests\test_toyo_dsp.mjs
& $node tests\test_toyo_zip.mjs
& $node tests\test_toyo_publish.mjs
& $node tests\test_toyo_library.mjs
python tests\test_toyo_maker.py
python tests\test_audio.py
python tests\test_toyo_browser_smoke.py

# Measured proof uses ignored runtime storage; no large fixture is committed.
python tests\toyo_audio_fixture.py full --workdir runtime\toyo-proof
python tests\toyo_audio_browser_proof.py --scenarios all --output runtime\toyo-proof\browser-proof-results.json

python tests\package_toyo_maker.py --output deliverables\toyo-maker
```

In a Linux CI runner `node`/`python` are on PATH; the PowerShell variable is
only for this Windows workspace, where the bundled Node path is not on PATH.
The browser helper honors `TOYO_CHROME` and otherwise checks standard Chrome/
Edge/Chromium locations, then Playwright’s installed browser.

## Deployment handoff (TOYO-owned)

1. Run/accept the workflow on TOYO’s fork/repository; download the static ZIP
   artifact or use the local `deliverables/toyo-maker/` static ZIP.
2. Serve the extracted `toyo-maker/` folder as static assets on Cloudflare.
   The packaged root launcher points to `maker/index.html`; keep `maker/` and
   `sheet-studio/` siblings. Host under the agreed path/iframe and verify
   relative links under that nesting.
3. Static responses need no special COOP/COEP headers: codecs are
   single-thread WASM, no SharedArrayBuffer. Preserve the HTML CSPs. Cover
   catalogue images require same-origin or CORS-enabled HTTPS, and the host
   catalogue index is same-origin in `config/toyo-host.js`. MIME types for
   `.js` modules, `.wasm` if added later, `.json`, `.mp3`, `.jpg/.png/.svg`
   should be standard; current largest runtime file is well below Cloudflare’s
   25 MiB per-file limit.
4. Replace local sample config/catalogue only with TOYO-permitted assets. No
   secret belongs in static files. Do not add analytics/telemetry silently.
5. For live accounts/publishing/libraries, TOYO implements and hosts its own
   server boundary per [provider contract](TOYO-MAKER-PROVIDER-CONTRACT.md);
   then runs real test-account/live-link tests and a controlled pilot. Do not
   represent mock screens as live before that server exists and passes.
6. Set retention, deletion, quotas, privacy notice, incident/backup/budget
   ownership and collect TOYO’s acceptance or requested changes.

## Suggested next move

Send TOYO one review message with the M1 package, this working static proof,
the short M2 report and a compact list of the decisions in
`TOYO-MAKER-DECISIONS.md` (limits, formats, browser matrix, owner/reviewer,
privacy). Ask them to test the static build and confirm the baseline. Only
then replace sample settings/catalogue or build their live server adapter;
do not quietly widen the scope or shift conversion to public Actions.
