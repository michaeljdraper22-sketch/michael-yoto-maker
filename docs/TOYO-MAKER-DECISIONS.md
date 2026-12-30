# TOYO Maker — working decision record

**Version:** 0.2 — working baseline for the browser proof  
**Recorded:** 2026-12-30 (America/New_York)  
**Recorded by:** Michael / coding agent. This is not TOYO sign-off.

The complete plan asks for a versioned decision record with a date, owner and
evidence. This file records the choices actually used in the browser proof and
separates them from decisions only TOYO or Michael can approve. No cell marked
“pending” is evidence of acceptance.

## Approval status

- **Overall scope and M1:** not yet recorded as approved by TOYO.
- **M1 physical print check:** still requires a reviewer with a hardware
  printer, Letter/A4 PDFs at 100% / Actual size and a physical CR80 overlay.
- **Reference browser/hardware for measured tests:** the agent selected the
  available Windows desktop below for this proof. TOYO has not nominated its
  official reference profile.
- **Live Yoto accounts/credentials:** none were supplied to or used by this
  work. Publishing is a local mock only.
- **Approved library provider APIs:** none supplied. Library records and the
  provider hand-off pages are invented local simulations.
- **Cloudflare/production hosting:** not performed. This repository supplies a
  static package and deployment notes only.

## Working choices (provisional, not TOYO approval)

| Area | Choice used in the proof | Why / evidence | What changes if TOYO decides differently |
|---|---|---|---|
| Mount shape | Static folder with relative URLs. `web/maker/` is the new workspace; `web/sheet-studio/` stays the reviewed M1 build. Package places both under `toyo-maker/`. | No server route, root path or desktop port is baked in. `tests/package_toyo_maker.py` builds the folder. | TOYO can mount at an agreed nested path or iframe. A changed path only affects the outer host config; no build system is required. |
| Reference test profile | Windows 11 build 26300; AMD Ryzen 7 2700X, 8 cores / 16 logical processors; 31.9 GiB RAM; Chrome 159.0.8154.113 on the installed desktop; headless real Chrome for automation. | Measured in `web/maker-evidence/browser-proof-results.json`. Not a TOYO-approved matrix or a headed/laptop proof. | Re-measure on TOYO’s chosen browser/hardware and accept limits there. |
| Input for first proof | Prepared MP3, constant stream format; multiple MP3 files are chapters, or one unmarked MP3 can be split by time. | Plan prefers the common chaptered-MP3 path first. No browser experiment was extended to M4A/M4B/WAV/FLAC. | M4A/M4B decoding is a separate implementation/measurement; the current UI refuses non-MP3 files plainly. |
| Output | MP3, mono, 44.1 kHz, CBR 128 kbps, ID3v2.3 tags (`title`, `album`, `artist`, `track`, comment). LAME 3.100 WASM single-thread; mpg123 WASM decoder; no COOP/COEP or shared-memory headers. | Both vendored codec bundles are under 0.5 MiB individually and run in module workers. Settings mirror desktop `service/audio.py` defaults. | If TOYO confirms different bitrate/sample rate/format, update `AUDIO_SETTINGS`, codec config and rerun proof. |
| Track/card limits | Track ≤60 min and ≤100 MiB; card ≤100 tracks and ≤500 MiB. The desktop 98% split threshold and equal-part rule are mirrored. | `rules.js` is checked against `service/audio.py` golden cases. All marked **provisional until TOYO confirms current Yoto limits**. | Change the exported rule constants and golden expectations; rerun. Forecast/card packing recalculates. |
| Splitting | Chapters over 98% of 60 min are split into `floor(duration / 3600) + 1` equal contiguous parts; any chapter over byte limit is not silently cut by a new heuristic. Baseline 128 kbps stays below the per-track byte ceiling at the time limit. | Same as desktop reference. Actual encoded sizes decide final card packing. | TOYO may confirm different byte/time rules; browser and desktop rules must change together. |
| Loudness | Target −16.0 LUFS, provisional tolerance ±1.0 LU on decoded output; static gain when peaks allow, otherwise look-ahead sample-peak limiter at −2.0 dBFS ceiling. Internal encoder attenuation is measured, not hidden: outputs land around −16.45 LUFS on ffmpeg EBU meter. | Measured numbers are in the M2 report. Not a claim of matching ffmpeg `loudnorm`’s dynamic algorithm or a certified true-peak meter. | If tighter/true-peak-certified target is required, adopt a compliant encoder/normalizer and remeasure. UI reports actual measured LUFS, not only the target. |
| Already-compliant input | If one complete chapter is MP3, mono, 44.1 kHz, average bitrate 120–136 kbps, measured −16 ±0.5 LUFS, peak ≤−1.5 dBFS and needs no split, copy bytes without re-encoding. | `mp3-worker.js shouldPreserve` and `tests/toyo_audio_browser_proof.py` pass-through scenario. File SHA-256 is unchanged. | Tighter metadata or bitrate rules could require remux/re-encode; the UI would state that instead. |
| Browser storage | Finished MP3 frames stream directly into Origin Private File System (`toyo-maker/audio-tracks/<job>/<track>.mp3`). IndexedDB stores job/source/track records. Original source files are not stored. | OPFS keeps media off JS heap and survives tab close. A reopened job is paused, completed tracks are checked against recorded size, unfinished sources must be reselected and matched by full SHA-256 + byte size. | If TOYO prefers its own member storage, use the draft manifest records/export as a bridge; do not put audio or credentials in public Actions. |
| History and cleanup | No server history. Local job metadata and OPFS outputs remain until the user clears/reset them in this browser. The original cover draft remains in local storage. Draft ZIP export is records + uncompressed media, not a server upload. | Cleanup tests/UI show temporary files removed and other app data retained. | TOYO must set production retention/privacy and account isolation before hosting for members. |
| Cover master | 720 × 1141 px full-bleed portrait RGB; export clean JPEG or PNG proof. This mirrors MYM’s desktop proposal. | `cover.html` + `cover.js`, measured proof image. Marked proposal until TOYO confirms current Yoto cover/icon dimensions. | Update master dimensions/catalogue if TOYO confirms different sizes; remeasure/reproof. |
| Artwork editor | New companion layered browser canvas editor for cover art, text, shapes, local upload, crop/pan zoom, hide/reorder/duplicate/delete, local draft and proof export. It links beside the unchanged Sheet Studio rather than replacing or deeply refactoring the M1 engine. | This is a deviation from the plan’s suggested code reuse; it is an explicit implementation choice, not a claim that both use one engine. | TOYO can choose to consolidate engines later. Existing Sheet Studio review artifact was not modified. |
| Pixel icon finisher | New browser Canvas/typed-array approximation of the MYM Soft / Balanced / Crisp / Crisp+ × Classic / Vivid recipes, driven by real chapter illustrations the member already owns. It generates candidate 16×16 RGBA PNGs, contact sheet, manifest/hashes and registers a chosen-set digest. It does not paint new illustrations or write live icons. | `icon-pixel.js` / Icon Studio tests and the local real-card validation report. Desktop Python output is not claimed bit-identical; browser candidates are visually compared, not installed. | TOYO can confirm whether/how chapter icons enter its production artwork flow. A GPU text-to-image service is separate scope/budget and not implemented in the browser. |
| Artwork/icon catalogue | `config/toyo-host.js` points to same-origin `config/artwork-catalog.json`. Default catalogue is the six original synthetic M1 sample artworks + four sample icons with IDs, labels, previews, source and licence metadata. | `cover.js` adapter validates URLs; local uploads still work if catalogue unavailable. UI badge says LOCAL SAMPLE and notice says not TOYO/Yoto-approved. | TOYO supplies its permitted catalogue URL/metadata; same-origin or CORS-enabled HTTPS asset previews. The catalogue index itself must be same-origin. |
| Provider boundary | `MockYotoProvider` + `PublishController` implement the client state machine over one replaceable async interface. Accounts `invented-lantern`, `invented-moss` and playlists prefixed `mock-` are local only. | All recovery cases in `test_toyo_publish.mjs`; UI has a purple SIMULATED PROVIDER banner and scenario controls. | TOYO owns OAuth, server-side long-lived tokens, upload relay/direct path, D1/R2 records and live tests. See provider contract. |
| Library view | Invented titles/authors/provider state; local placeholder player/title pages. Current sample loans open player placeholder; holds/available open title placeholder; expired/disconnected/unavailable expose no link. No import from library. | `library-model.js`, `library-ui.js`, `mock-provider.html`; offline tests and browser smoke. | Official Hoopla/OverDrive/API agreements and real approved links come only from TOYO. Never capture borrowed audio or put library tokens in browser bundle. |
| GitHub Actions | `.github/workflows/toyo-maker-ci.yml` runs offline tests, a real-Chrome synthetic smoke, builds static/review packages and uploads short-lived artifacts, with read-only token and full-SHA pinned actions. | Workflow file; package script and smoke log for local execution. It was **not dispatched on GitHub from this session**; no public CI run is claimed. | TOYO hosts/fork owns quota/settings and confirms policy. Workflow must remain software-only. |
| Member compute | Audio conversion happens in the member browser. GHA never receives recordings. | Architecture, CSP (no remote connect), network trace in smoke proof. | Explicit scope change only if browser limits fail and TOYO funds an approved compliant relay; none was added here. |

## Privacy and data-flow decisions used locally

- **Audio:** source chosen from local disk → browser memory/WASM → OPFS output.
  No HTTP upload request exists in the app for source or output audio.
- **Artwork:** local file decoded in the browser, compressed/resized locally
  for the draft; approved catalogue images fetched only when placed. Export is
  a local Blob download.
- **Publish mock:** invented account/track records live in local storage.
  No real token, account, endpoint or upload is present.
- **Libraries:** static invented records and same-origin placeholder links; no
  login, cookies, tokens, streaming URLs or borrowed audio.
- **CI:** tests use generated sine/burst audio and generated/committed sample
  art only; artifacts contain software, test reports and small screenshots,
  never user drafts or outputs.
- **Logs:** no analytics/telemetry are added. Browser console/network events
  were inspected in tests.

## Licence/notice position

MYM code remains MIT. Vendored audio libraries are unmodified and their licence
files are included under `web/maker/vendor/audio/`; see
`web/maker/THIRD_PARTY_NOTICES.md`. Fonts are system fonts only; no font binary
is bundled. The sample artwork/audio are project-generated synthetic material.

## Decisions TOYO still needs to give in writing

1. Accept or request changes to M1 and complete the physical print measurement.
2. Approve overall delivery scope, mount path(s)/iframe, and named browser/device
   matrix with hardware/RAM/storage expectations.
3. Confirm current Yoto limits: accepted inputs/outputs, per-track/card
   duration/bytes/counts, artwork/icon dimensions/formats, loudness/bitrate.
4. Confirm or replace interface names/records and agree catalogue assets,
   hosting/CORS and rights.
5. Name owners/reviewers for Cloudflare, OAuth/Yoto test account, live tests,
   privacy/retention/terms, budgets and final acceptance.
6. Confirm whether M4A/M4B input or additional browsers become required scope
   before a production launch.
