# MYM Sheet Studio — standalone web build

This folder is a browser-only extract of Michael Yoto Maker's **Sheet Studio**.
It lets a member place their own images, text and shapes on CR80/Yoto sticker
sheets, add more sheets, save a portable `.mym`, reopen it, autosave locally,
and export a print-ready PDF or PNG/JPG. It is the milestone 1 deliverable for
TOYO Maker.

It needs no Python service, FFmpeg, localhost connection, browser extension,
account or developer credential. There is no runtime npm/build step: this
folder **is** the static build.

## Serve it

Copy the contents of this folder to any normal static web root. All URLs are
relative, so a nested mount such as `/tools/maker/` works without rewriting:

```sh
# Example: build a local nested-path preview with only a static file server.
mkdir -p /tmp/mym-preview/tools
cp -R web/sheet-studio /tmp/mym-preview/tools/maker
python -m http.server 8767 --directory /tmp/mym-preview
# Open http://127.0.0.1:8767/tools/maker/
```

On Cloudflare Workers Static Assets, upload this folder's files as static
assets under `tools/maker/` (or serve the folder from any static host). The
largest runtime file is `sample/two-sheet-sample.mym` at **518,744 bytes**;
the complete runtime is **1,234,659 bytes across 30 files** (about 1.23 MB), comfortably below
Cloudflare's 25 MiB per-file limit. No special response headers are required:
the page supplies its own Content-Security-Policy meta tag. Do not add
`unsafe-eval`; the app does not use it.

The recommended first embed is an iframe pointing at the static folder. The
stylesheet in `css/studio.css` is entirely scoped under `.mym-studio` so it
cannot restyle a host page; `css/standalone.css` only sets up this standalone
page and is not needed by a host that embeds the editor markup itself.

## What a member can do

- Open the bundled original two-sheet sample, or **Open** any `.mym`/JSON
  project. **Backup** downloads an editable `.mym` containing all sheets.
- Drag/drop or choose PNG, JPEG, WebP, GIF or BMP images (raster only).
  Add text, shapes, crop/fit images and adjust styling from the Inspector.
- Switch pages in the Sheets filmstrip, add a blank sheet with the same paper,
  card size and grid, or delete a sheet (designed sheets ask first).
- **Save PDF / PNG** exports the sheets you tick: PDF is one multi-page file,
  PNG/JPG for several sheets is one ZIP, and the selected card alone can be
  exported as an exact-size card.
- Autosave stays in this browser. **Clear draft** removes the saved autosave
  after confirmation; the canvas stays open until you leave or start over.
  A reload then loads the original bundled sample again.
- **Artwork & icons** opens the host/sample asset picker. On the bundled
  sample it offers six original illustrations and four icons drawn by the
  repository's fixture generator.

The editor uses local system fonts by default (the list is in `js/model.js`).
No font files are bundled. A member can optionally load a `.ttf/.otf/.woff`
from their own device; that font is stored only in their browser. `.mym`
stores the font name, not the font bytes, so a project using a custom font
may fall back to a system font on another device.

## Local data and network behaviour

- Autosave and optional fonts use IndexedDB `mym-sheet-studio` with
  `mymSheetStudio.*` localStorage fallback, separate from the desktop app.
- With no saved draft, the page fetches only `sample/two-sheet-sample.mym` and
  `sample/toyo-assets.json` from the same deployed folder. Thumbnails in the
  Artwork & icons picker are fetched from the same folder only after the member
  opens that picker. There are no analytics, telemetry, service-worker or
  external runtime requests.
- A `.mym` is treated as untrusted data. The validator whitelists fields,
  bounds the number of sheets/cards/layers, bounds geometry/text/colour values,
  allows only PNG/JPEG/WebP/GIF/BMP data images with matching signatures, and
  drops unknown layer types and fields. It reads actual pixel dimensions from
  each raster header before decoding: at most 12,000 px per side, 48 million
  pixels and 8 MiB of embedded image data per image. The app never executes
  project code.
- Remote `https:` images referenced by an imported `.mym` are **not fetched**
  on open. The member sees a modal with the source URLs and must choose
  **Load remote images** before any request is made. After consent, each
  raster is fetched and its size, declared type, real signature and pixel
  header are checked before it is decoded and embedded as a data URL. A
  response whose declared type does not match its bytes is refused. Declining
  or a failed validation leaves a clearly labelled **Artwork missing**
  placeholder. The prompt belongs to the imported document: opening another
  document dismisses it and cancels any stale result.
- A locally chosen or host-supplied image is checked the same way before
  decoding. Very large local images are downscaled for embedding; if a
  re-encoded result would exceed 8 MiB the editor steps down quality/size and
  explains a failure.
- Artwork with a plausible header that cannot actually be decoded also gets
  the editor placeholder and counts as missing in the export warning. The
  export never prints the placeholder as artwork.
- `http:`, `javascript:`, `blob:` and SVG project image sources are blocked.
  An imported project file over 25 MiB is refused.

## TOYO artwork/icon integration seam

The standalone uses its local sample by default. A TOYO page can replace the
list in memory with this event:

```js
document.addEventListener('mymstudio:ready', () => {
  window.MYMStudio.setAssets({
    artwork: [
      { id: 'toyo-art-001', label: 'Moon Garden', src: 'https://ui.yackorder.org/assets/moon-garden.jpg',
        preview: 'https://ui.yackorder.org/assets/moon-garden-thumb.jpg' }
    ],
    icons: [
      { id: 'toyo-icon-star', label: 'Star', src: 'https://ui.yackorder.org/icons/star.png',
        preview: 'https://ui.yackorder.org/icons/star-64.png' }
    ]
  });
});
```

Alternatively set `window.MYM_STUDIO_ASSETS` to the same shape before
`js/integration.js` loads. An iframe host can access
`iframe.contentWindow.MYMStudio` after its `mymstudio:ready` event.

Each item needs a stable `id` matching `[A-Za-z0-9._:-]{1,80}`, a short label,
and an `src` (plus optional `preview`) URL. URLs may be relative/same-origin
HTTP(S) or absolute HTTPS; relative asset URLs resolve against the page/config
URL, and remote plain HTTP entries are ignored. Use **same-origin or CORS-enabled HTTPS** assets: the picker
fetches the chosen `src` as a blob before placing it, so it can embed it in the
saved project and keep canvas export untainted. Supported types are PNG, JPEG,
WebP, GIF and BMP up to 8 MiB and within the 12,000 px / 48 MP image header
bounds. The MIME label must match the actual raster signature and decoded
image. The host is responsible for supplying only
permitted artwork/icons and stable references; opening the picker is an
explicit member action, and nothing is inserted until a tile is chosen.

`window.MYMStudio` API (also usable from an iframe host):

| Call | Purpose |
|---|---|
| `getAssets()` | Current artwork/icon lists and their source (`local-sample` or `host`) |
| `setAssets({artwork,icons})` | Replace the permitted lists; does not upload anything |
| `openAssetPicker()` | Open the picker for the current card |
| `insertAsset(kind,id,cardIndex?)` | Fetch and place an `artwork` or `icon` item |
| `getDocument()` | Current portable v2 `.mym` payload |
| `loadDocument(payload)` | Validate/open untrusted project data; returns boolean |
| `loadSample()` | Reload the bundled two-sheet sample |
| `clearAutosave()` | Remove this browser's saved draft |
| `getState()` | `{ready,sheets,selectedCard,assetSource}` |

All UI/functionality that TOYO must eventually supply beyond this milestone
(live Yoto connection, upload destinations, playlist publish/reconcile,
library loans/holds, approved OverDrive access) is deliberately **not**
implemented here. Those belong to milestones 2–4. The standalone keeps OAuth
tokens and library credentials out of the web build.

## Tests, fixtures and expected outputs

No build command is needed. To check the static build:

```sh
# Optional sample fixture regeneration (Pillow + NumPy); original art, no network.
python tests/sheet_studio_sample_generator.py

# Fast offline validation tests (Node 18+; no npm packages).
node tests/test_sheet_studio_validation.mjs

# Full real-browser acceptance + print outputs (Playwright + Chrome/Edge;
# pypdf + PyMuPDF + Pillow for PDF/image assertions and the comparison sheet).
python tests/test_sheet_studio_browser.py
```

The browser test starts its own static server and mounts the build at
`/tools/maker/`; it never starts or contacts the desktop MYM service. The
latest evidence and exact commands/results are in
[`../sheet-studio-evidence/browser-report.json`](../sheet-studio-evidence/browser-report.json),
[`../sheet-studio-evidence/print-measurement.json`](../sheet-studio-evidence/print-measurement.json),
and [`../../docs/SHEET-STUDIO-WEB-M1.md`](../../docs/SHEET-STUDIO-WEB-M1.md).

Primary fixtures:

- `sample/two-sheet-sample.mym` — original two-sheet sample: US Letter portrait
  art cards plus A4 chapter-badge cards, 6 designed cards per sheet.
- `sample/toyo-assets.json` — 6 original sample artworks + 4 sample icons for
  the host seam.
- `sample/assets/` — the original generated JPEG/PNG assets.
- `sample/sample-report.json` — file sizes/hashes/dimensions.

Expected clean outputs (in `../sheet-studio-evidence/`):

- `sheet1-letter-300dpi.png` — 2550 × 3300 px, exact Letter at 300 DPI.
- `sheet1-letter-150dpi.jpg` — 1275 × 1650 px single-sheet JPG check.
- `sheet1-letter-300dpi.pdf` — one US Letter page, 612 × 792 pt.
- `sheet2-a4-300dpi.pdf` — one A4 page, 595.276 × 841.89 pt.
- `two-sheet-combined-300dpi.pdf` — both pages in project order.
- `print-comparison-letter-vs-a4.png` — side-by-side proof with one CR80 card
  outlined on each paper size.
- `edited-two-sheet-sample.mym` — edited/reopened portable sample now carrying
  the original two sheets plus a third sheet added through **+ Add sheet**.

See the milestone report for the physical 100%-print measurement note: this
build machine has only Microsoft Print to PDF, no hardware printer, so the
paper caliper/CR80 overlay step is listed for a reviewer rather than claimed
as completed here.

## Licence / third-party notices

The extracted editor remains under the repository's MIT licence; a copy is
included as `LICENSE`. See `THIRD_PARTY_NOTICES.md` for the (empty) list of
bundled third-party runtime code and the status of system fonts, dev/test
tools, and the original generated artwork.
