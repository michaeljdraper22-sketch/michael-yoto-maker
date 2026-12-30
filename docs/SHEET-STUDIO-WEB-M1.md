# TOYO Maker — milestone 1 handoff

## Browser-only Sheet Studio

**Status:** delivered as the first reviewable change on branch
`toyo/m1-sheet-studio`, 2026-12-30 (UTC); **awaiting TOYO review**, not yet
accepted. The review ZIP and bundle are generated from the branch tip commit;
their manifest records the exact revision and SHA-256 hashes.
**Brief revision reviewed:** `michaeljdraper22-sketch/michael-yoto-maker` at
`dff7d0d`. **Branch base:** `bab9d85` (the checked-out repository already had
later TOYO compute work; this handoff changes no desktop runtime file).
**Inbound direction record:** [TOYO Maker — inbound product direction](TOYO-MAKER-DIRECTION.md).
**Static build / deploy root:** [`web/sheet-studio/`](../web/sheet-studio/)
**Evidence:** [`web/sheet-studio-evidence/`](../web/sheet-studio-evidence/)

This implements **milestone 1 only** from `TOYO-Maker-Brief.md`: extract Sheet
Studio as a standalone, browser-only static app. The desktop entry point,
`server.py`, desktop project store and the other MYM views are not modified or
required by the new entry. Milestones 2 (long browser audio), 3 (live TOYO
account/Yoto upload/library seam) and 4 (final packaging) were intentionally
left for follow-up after this first handoff is reviewed.

## What a reviewer can do now

1. Serve the contents of [`web/sheet-studio/`](../web/sheet-studio/) from any
   static server under a nested path such as `/tools/maker/`. No build step,
   Python app, FFmpeg, localhost service, extension or credentials are needed.
2. Open the URL. With no prior local draft, the **original two-sheet sample**
   opens automatically: a US Letter sheet of six illustrated story cards and
   an A4 sheet of six chapter-badge cards (nine card spaces per sheet).
3. Edit: select another sheet in the filmstrip, add text/shapes/images, drag
   or resize layers, make a second sheet, or use **Artwork & icons** to place a
   supplied illustration or icon. **Save PDF / PNG** exports a print-ready PDF
   or a PNG/JPG; **Backup** saves all sheets as `.mym`; **Open** reopens it.
4. Use **Clear draft** to clear this browser's autosaved copy. Reloading then
   returns to the original sample.

The short operator guide and complete host API are in
[`web/sheet-studio/README.md`](../web/sheet-studio/README.md).

## Desktop dependencies removed

| Desktop dependency in the reviewed tree | Standalone web handling |
|---|---|
| `app.js` startup through the shell, nav rail, Yoto status, account/config fetch and desktop deep links | New standalone entry. Navigation, Yoto status, `?icons=` and all shell calls are gone. |
| Desktop downloads/jobs, local folders, settings, diagnostics, Home/Cards/Library/Cover Atlas views | Not loaded. Only the extracted editor scripts are included. No desktop API route is referenced. |
| Bundled Cover Atlas (`/cover-atlas/...`) and its initial replacement of blank projects | Removed from startup, events, UI, functions and constants. First open loads only the relative local two-sheet sample. |
| "Upgrade covers" and Cover Atlas buttons / back-to-home control | Removed from the standalone top bar; no handlers or external requests remain. |
| Absolute/root asset URLs | All app, script, CSS, sample and artwork URLs are relative to the deployed folder, so `/tools/maker/` works. |
| Global desktop CSS and persisted preferences | Editor CSS is scoped under `.mym-studio`; only `standalone.css` styles the standalone page. Storage uses browser DB `mym-sheet-studio` and `mymSheetStudio.*` keys, separate from desktop. |
| Unvalidated JSON loading that kept arbitrary layer shapes/values | New allow-list validator (`js/validation.js`) rebuilds documents from bounded known fields. Raster data URLs only; unknown layer types/fields dropped; remote URLs held pending explicit consent. |
| System/font assumptions from the desktop | The editor still uses local system fonts and the existing optional local font-file control. No font file is bundled or uploaded. |

The extracted JS modules were copied into `web/sheet-studio/js/` and adapted
only where the standalone entry, validation/consent and mobile shell required
it. The original `js/app.js`, `js/ui.js`, `js/render.js`, `js/pdf.js`, `js/storage.js`
and the original desktop HTML/CSS remain in place for existing users.

## Files added or changed

| Path | Purpose |
|---|---|
| [`web/sheet-studio/index.html`](../web/sheet-studio/index.html) | Static entry point and scoped editor markup; CSP meta; relative script/CSS URLs |
| [`web/sheet-studio/js/`](../web/sheet-studio/js/) | Standalone editor: storage, PDF/PNG export, model/render, UI, validation, shell and TOYO seam |
| [`web/sheet-studio/css/studio.css`](../web/sheet-studio/css/studio.css) | Scoped editor theme; responsive/touch layout |
| [`web/sheet-studio/css/standalone.css`](../web/sheet-studio/css/standalone.css) | Standalone page-only reset (host embedding does not need it) |
| [`web/sheet-studio/sample/`](../web/sheet-studio/sample/) | Original two-sheet `.mym`, local sample asset catalogue, art/icons, report |
| [`web/sheet-studio/README.md`](../web/sheet-studio/README.md) | Serve/build/network/test instructions, host API and known limits |
| [`web/sheet-studio/LICENSE`](../web/sheet-studio/LICENSE), [`THIRD_PARTY_NOTICES.md`](../web/sheet-studio/THIRD_PARTY_NOTICES.md) | MIT copy and third-party/runtime/font notes |
| [`tests/sheet_studio_sample_generator.py`](../tests/sheet_studio_sample_generator.py) | Reproducible original artwork and `.mym` fixture generator |
| [`tests/test_sheet_studio_validation.mjs`](../tests/test_sheet_studio_validation.mjs) | Offline validator tests |
| [`tests/test_sheet_studio_browser.py`](../tests/test_sheet_studio_browser.py) | Real-browser nested-path, edit/save/export, safety, asset seam and touch test |
| [`web/sheet-studio-evidence/`](../web/sheet-studio-evidence/) | Generated evidence: report, screenshots, edited backup, clean PDF/PNG exports, print comparison/measurement |

No external runtime dependencies or npm packages are added to the static app.
The sample generator and browser test are dev/review tools only.

## Build, serve and test

There is **no runtime build step**: the files in `web/sheet-studio/` are the
static build. Total runtime size is **1,234,659 bytes across 30 files**, largest
file `sample/two-sheet-sample.mym` = **518,744 bytes** (below Cloudflare's
25 MiB per-file limit).

The test command (Python Playwright 1.62, a local Chrome/Edge and pypdf/PyMuPDF/
Pillow for assertions) creates a temporary nested-path web root and starts its
own static `ThreadingHTTPServer`; it does not start `server.py` or any desktop
service:

```sh
python tests/sheet_studio_sample_generator.py          # optional: regenerate original fixtures
node tests/test_sheet_studio_validation.mjs            # 11/11 passed
python tests/test_sheet_studio_browser.py              # passed; writes web/sheet-studio-evidence/
```

On this machine `node` was not on `PATH`; the same Node 24.22.3 executable
bundled with the harness ran that command. The browser command used the
installed Python 3.12.10. It is a development/review test only and requires
Playwright, a local Chrome/Edge, Pillow, pypdf and PyMuPDF; none of those is a
runtime dependency of the static build.

For a manual static preview on Windows:

```powershell
$root = Join-Path $env:TEMP 'mym-preview'
Copy-Item 'web\sheet-studio' (Join-Path $root 'tools\maker') -Recurse -Force
python -m http.server 8767 --directory $root
# open http://127.0.0.1:8767/tools/maker/
```

The browser test environment was Windows, Chrome **159.0.8154.113**, Playwright
1.62.0, Python 3.12.10 and Node 24.22.3. The final run started
`2026-12-30T04:33:32Z`, finished `2026-12-30T04:34:34Z`, recorded 27 artifacts
(28 files in the evidence directory including the report), with no browser
console errors or uncaught page errors in the desktop or mobile flows.

## Acceptance evidence

Full machine-readable results, timings, hashes and artifact list:
[`web/sheet-studio-evidence/browser-report.json`](../web/sheet-studio-evidence/browser-report.json).
Key checks from the latest run (all passed):

| Brief acceptance item | Evidence from the real-browser run |
|---|---|
| Serve under nested path `/tools/maker/` with desktop service stopped | Static server only at a temporary `/tools/maker/` mount; app loaded, 2 sheets, 6 designed cards each, `local-sample` asset source. |
| Open existing two-sheet project, edit, save, reload, export | Opened `two-sheet-sample.mym` through the file input; renamed document and added text `Edited in review` on Sheet 1 via the Text tool + canvas + inline editor; autosave contained the edit. Added a third sheet and its own text through the UI. **Backup** produced `edited-two-sheet-sample.mym` (525,557 bytes, v2, **3 sheets**, both added texts present); reload restored all three; reopening the downloaded `.mym` restored them again; the edited Sheet 1 PNG was **2550 × 3300**. |
| Create/use second sheet and switch pages | Original A4 Sheet 2 was selected, edited and exported in the desktop and mobile flows. **+ Add sheet** created a third blank 9-card page with the current page/card geometry, became active, accepted a text design, autosaved, and survived backup/reload/reopen. |
| Export PDF, PNG and JPG | Clean Sheet 1 PNG: **2550 × 3300 px**, RGBA, 2,280,179 bytes. JPG at 150 DPI: **1275 × 1650 px**, 259,912 bytes. Clean PDFs: Letter **612 × 792 pt = 215.9 × 279.4 mm**; A4 **595.276 × 841.89 pt ≈ 210.0001 × 297.0001 mm**. Combined export: 2 pages in project order. |
| Untrusted imported data | Validator tests (11/11): invalid docs/wrong app/unsupported version/too many sheets/cards/cards too large fail closed; extra/prototype/unknown fields dropped; text/geometry/colours bounded. Real raster headers for PNG, baseline/progressive JPEG, GIF, BMP and lossy/lossless/extended WebP are parsed; actual dimensions replace claimed metadata. Oversized sides/pixel count, unreadable headers and mismatched MIME are rejected before decode. Browser: unsupported project version and a project over 25 MiB showed an error and kept the current document. |
| Missing/unreadable artwork shown clearly | A missing remote reference and a truncated embedded PNG both showed a clearly labelled editor placeholder. Exporting either showed **“This export has 1 missing image. Those areas will print blank. Continue?”**; dismissing cancelled the export (no download) and left the dialog open. |
| Explicit choice before fetching remote images | Imported remote source: `requestsBeforeConsent = 0`. Prompt listed the URL and offered **Keep them missing** / **Load remote images**. After choosing Load: exactly 1 request; the response's size, type label, actual JPEG signature and real pixel header passed, it decoded and became an embedded `data:image/jpeg;base64,…` source, then exported as PNG at 150 DPI (1275 × 1650). A response labelled PNG but containing SVG was refused, made no embed, and stayed missing. Opening another document dismissed a stale pending prompt with zero extra requests. |
| No unexpected requests / no analytics | Normal desktop flow: **60 same-origin requests**, all under `/tools/maker/` on the temporary test server; no `/api/`, no desktop port, no `ui.yackorder.org`, no external destinations. Only local page/CSS/JS/sample assets and same-origin sample artwork previews from opening the picker. No analytics or telemetry code exists. |
| Local autosave + clear | Autosave stored under standalone DB, restored on reload. **Clear draft** removed `autosave` from storage, set save state to `Local draft cleared`; reload opened the original sample again (2 sheets, 6+6 designs, no edit). |
| TOYO artwork/icon integration point | Picker showed 10 bundled tiles (6 artworks + 4 icons); choosing artwork inserted it as a full-card image with `assetRef.kind=artwork`; choosing an icon inserted a small top badge with `assetRef.kind=icon` (and touch insertion succeeded on mobile). Host seam test replaced the list with host-supplied artwork/icon (`source=host`), inserted the host icon, and succeeded. A PNG-labelled SVG host asset was refused before insertion, leaving the card intact. API and limits are documented in the static README. |
| Mobile touch test | 390 × 844 mobile context, DPR 2, real touch events: no page overflow; primary Save button fully in the top bar viewport; selected Sheet 2 and touch-dragged its icon from `(16.99, 18)` to `(31.23, 27.79)` mm. Opened the Inspector drawer (fits viewport), tapped **Flip H**, and verified the selected layer changed. Opened the Artwork & icons picker by tap, inserted the Moon icon, and saw it added. Exported A4 as PNG at 150 DPI = **1240 × 1754**. No mobile page errors. |
| Original sample and reproducible fixture | Original 6 illustrations + 4 icons generated solely from geometry by the fixture generator (no third-party artwork/font files/network); sample `.mym` has two sheets with original art and text/shape/icon layers; generator, `toyo-assets.json` and `sample-report.json` are included. |

Screenshots for quick review:

- [`desktop-sample-sheet1.png`](../web/sheet-studio-evidence/desktop-sample-sheet1.png)
- [`desktop-added-third-sheet.png`](../web/sheet-studio-evidence/desktop-added-third-sheet.png)
- [`artwork-icon-picker-local-sample.png`](../web/sheet-studio-evidence/artwork-icon-picker-local-sample.png)
- [`remote-image-consent.png`](../web/sheet-studio-evidence/remote-image-consent.png) / [`remote-denied-missing-artwork.png`](../web/sheet-studio-evidence/remote-denied-missing-artwork.png)
- [`unreadable-artwork-placeholder.png`](../web/sheet-studio-evidence/unreadable-artwork-placeholder.png) and [`remote-invalid-content-still-missing.png`](../web/sheet-studio-evidence/remote-invalid-content-still-missing.png)
- [`mobile-sample-390.png`](../web/sheet-studio-evidence/mobile-sample-390.png), [`mobile-inspector-open.png`](../web/sheet-studio-evidence/mobile-inspector-open.png), [`mobile-artwork-picker.png`](../web/sheet-studio-evidence/mobile-artwork-picker.png), [`mobile-artwork-picker-inserted.png`](../web/sheet-studio-evidence/mobile-artwork-picker-inserted.png)
- [`print-comparison-letter-vs-a4.png`](../web/sheet-studio-evidence/print-comparison-letter-vs-a4.png)

## Print measurement

Clean exports and the exact measurement record are:

- [`sheet1-letter-300dpi.pdf`](../web/sheet-studio-evidence/sheet1-letter-300dpi.pdf) — 1 page, 612 × 792 pt, 300 DPI raster **2550 × 3300 px**.
- [`sheet2-a4-300dpi.pdf`](../web/sheet-studio-evidence/sheet2-a4-300dpi.pdf) — 1 page, 595.276 × 841.89 pt, 300 DPI raster **2480 × 3508 px**.
- [`sheet1-letter-300dpi.png`](../web/sheet-studio-evidence/sheet1-letter-300dpi.png) — direct PNG export, 2550 × 3300 px.
- [`two-sheet-combined-300dpi.pdf`](../web/sheet-studio-evidence/two-sheet-combined-300dpi.pdf) — 2 pages, Letter then A4.
- [`print-comparison-letter-vs-a4.png`](../web/sheet-studio-evidence/print-comparison-letter-vs-a4.png) — side-by-side proof from the clean exports with the first CR80 card outlined in red on each page.
- [`print-measurement.json`](../web/sheet-studio-evidence/print-measurement.json) — raw measurements and review steps.

**Physical print check is not completed in this environment.** The machine
has only "Microsoft Print to PDF" (no hardware printer), so a paper ruler and
physical CR80 overlay cannot be performed here. This is deliberately not
claimed as done. The PDF MediaBox, embedded pixel dimensions and derived
geometry were measured automatically: each page is its exact paper size and
the layout math places each card at **53.98 × 85.60 mm** with 3.18 mm corner
radius. Reviewer handoff step: print both single-sheet PDFs at **100% / Actual
size**, turn **Fit to page OFF**, measure the first printed card horizontally
and vertically, and lay a physical CR80 card over it. Record printer/browser
and both measurements with the result.

## Outstanding / deliberately deferred

- **Physical print measurement** above; reviewer to record.
- **Milestone 2 audio proof:** not started. Browser-side long-audio conversion
  (including the eight-hour desktop/laptop test) must be validated separately
  before porting audio screens; this build has no audio/codec UI.
- **Milestone 3 live integration:** the host seam is an in-memory asset list
  and mock sample only. Real TOYO sign-in/session, permitted icon references,
  Yoto OAuth/publish, upload destinations, reconciliation, library loans/holds
  and provider links are not implemented. Live Yoto upload must be tested by
  TOYO with its own credentials; no credentials belong in this static build.
- **Browser coverage:** Chrome 159 desktop + mobile emulation tested. Firefox,
  Safari and physical iOS/Android devices were not available in this run.
  `CompressionStream` is optional (PDF falls back to uncompressed image data);
  Canvas, Pointer Events and IndexedDB/localStorage are required.
- **Custom fonts:** not bundled in `.mym`; other devices may substitute a
  system font if the name is unavailable. No third-party font files are
  shipped.
- **Remote/host artwork rules:** remote `.mym` references must be `https://`
  and the remote host must permit CORS for the post-consent fetch; host
  artwork must be same-origin HTTP(S) or CORS-enabled HTTPS. Raster
  PNG/JPEG/WebP/GIF/BMP only, max 8 MiB, 12,000 px per side and 48 million
  pixels from the actual header; the declared MIME label must match the bytes.
  SVG and arbitrary URLs are refused. (The test's remote
  endpoint is an intercepted `https://remote.example.test` fixture; no real
  third-party URL was contacted.)
- **Host copy and terms:** the site's content-security policy allows HTTPS
  images/fetches because a host may supply CORS-enabled HTTPS artwork and
  imported projects may request remote images only after explicit consent; it
  is not a host allow-list. TOYO must supply only permitted asset URLs and
  apply its own moderation, privacy and service-terms controls. No analytics or
  tracking exists in the build.

## Packaging for the first handoff

The public repository is the source of truth. The branch
`toyo/m1-sheet-studio` is based on `bab9d85` and adds this handoff; the exact
tip commit is pinned in the generated manifest. After committing, run:

```sh
python tests/package_toyo_m1.py
```

The script requires the handoff paths to be committed and clean, reads the real
`HEAD` revision, and leaves unrelated local edits untouched. It writes the
review downloads under ignored `deliverables/`:

| Download | Contents |
|---|---|
| `TOYO-Maker-M1-Sheet-Studio-static.zip` | Runtime only under `tools/maker/`: static app, original sample/assets, MIT licence and notices. Unzip into a static web root and open `/tools/maker/`. |
| `TOYO-Maker-M1-review-bundle.zip` | Top-level `TOYO-Maker-M1-review/`: serveable `tools/maker/`, this report, direction record, plan, evidence, fixture generator/tests, licence and manifest. |
| `TOYO-Maker-M1-manifest.json` | Branch/base/revision, generation time, archive sizes/SHA-256 hashes, runtime file hashes/size totals, evidence result/timestamps. |
| `SHA256SUMS.txt` | SHA-256 lines for the two archives and loose manifest. |

The static archive contains no test tools, evidence or private material. The
larger review archive exists for convenience; do not deploy it as the site.
