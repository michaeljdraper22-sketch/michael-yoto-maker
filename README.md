# Michael Yoto Maker (MYM)

A local card workshop for Yoto. Find an audiobook or other audio, turn it into
a Yoto card, add cover art and 16×16 player icons, publish it to your Yoto
account, and design the printed CR80 sticker sheet.

MYM runs on your own PC: a small Python service serves the web app on
`127.0.0.1:8766` and keeps your accounts, library cards and downloads out of
the project folder. There is no build step and no npm.

## Features

- **Discover:** search by title or author, or switch to **Author only** for
  author-indexed results. Narrow to one real service with the source chips
  (LibriVox, Internet Archive, YouTube, Spotify, Libby, Hoopla, AudioBookBay,
  MyAnonamouse, Stremio or Epic!), or add your own files. Paste or drag
  YouTube, Spotify, AudioBookBay, MAM, Libby or OverDrive links straight into
  the search bar and press **Search**/Enter (or use the link button for several
  at once) to resolve them into picks or result cards. Spotify can be
  searched with a saved Spotify sign-in (optional free developer credentials
  also work) and captured into cards with one click.
- **Public libraries:** add one or more Libby libraries by name, city or ZIP,
  each with its own card number and PIN. Hoopla signs in through its own
  browser window so you can pick the library your card belongs to.
- **Cards:** build multi-track cards, split chapters, normalise loudness, tag
  MP3s, choose bitrate, and keep the original downloads.
- **Yoto:** connect your Yoto account with OAuth, browse and edit the Yoto
  Library, publish cards, and manage icons.
- **Lantern hand-off:** export any prepared card as a Yackorder-layout 7z
  (canonical filename, `playlist.json`, manifest, restoration map, MP3s, cover
  and icons) from the card's **Files** tab, or consume cards through the
  read-only `/api/lantern` API. For a friend on another PC, the token-protected
  `lantern_bridge.py` plus a Cloudflare quick tunnel exposes only that API over
  a temporary public HTTPS URL. See [Lantern export](docs/LANTERN-EXPORT.md).
- **Pixel Art Lab (Icon Lab):** design 16×16 icons chapter by chapter, starting
  from real story evidence and clean references. Generate four local source
  illustrations, rework with notes, compare the official Soft / Balanced /
  Crisp / Crisp+ × Classic / Vivid ladder at true icon size, save winners, and
  separately approve or roll back any real card change.
- **Hosted-ready icon compute:** the deterministic eight-option pixel ladder
  can run on a free GitHub-hosted CPU runner. A public workflow, safe compute
  adapter and Cloudflare Worker gateway let another site dispatch a job, show
  its preview and download a ZIP without using the local GPU runtime. See
  [GitHub Actions icon compute](docs/GITHUB-ACTIONS-COMPUTE.md).
- **Reference research for Qwen/agents:** an MCP stdio toolkit for image-aware
  research — web search, Wikimedia/Open Library/Google Books/general image
  search, optional Google Images keys, full-resolution download with
  provenance, contact sheets, and attaching a verified reference to an Icon
  Lab project. The retired Qwen critic is no longer loaded or queried. See
  [docs/ART-RESEARCH-TOOLS.md](docs/ART-RESEARCH-TOOLS.md).
- **Cover Art Lab:** retrieve and compare higher-quality portrait cover art,
  keep provenance for candidates, and export 720 × 1141 print masters for CR80
  covers. It records heavy-crop/low-resolution warnings, offers a conservative
  packaging trim or ambient wrap for retrieved square art, and exports only
  chosen masters. Generated originals must be native portrait artwork that
  fills the card edge-to-edge—no ambient border. It is
  separate from the 16px icon workflow and never uploads to Yoto. See
  [docs/COVER-ART-LAB.md](docs/COVER-ART-LAB.md) for the retrieval, review and
  export flow. Finished covers from Cover Upgrader can be imported as chosen
  Cover Upgrader originals via **Open in Cover Art Lab** on a finished batch,
  or **Send to Cover Art Lab** after dropping a finished `.mym`; imports are
  idempotent and sort to the top of the lab.
- **Sheet Studio:** multi-sheet projects with a filmstrip and page slider,
  blank-page `+ Add sheet`, print-ready multi-page PDF / JPG / PNG (or ZIP)
  export with per-sheet selection for ISO CR80 cards, 9-up sheets on US Letter
  or A4, layers, and optional `.mym` project backups containing every sheet.
- **Browser-only Sheet Studio (TOYO Maker milestone 1):** a standalone static
  build in [`web/sheet-studio/`](web/sheet-studio/) runs with no Python,
  FFmpeg, localhost service or extension. It opens the original two-sheet
  sample, edits/adds sheets, imports untrusted `.mym` safely, autosaves
  locally, offers a TOYO artwork/icon seam and exports PDF/PNG/JPG. See the
  [milestone report](docs/SHEET-STUDIO-WEB-M1.md),
  [static-build guide](web/sheet-studio/README.md) and the
  [TOYO direction and compute boundary](docs/TOYO-MAKER-DIRECTION.md).
- **TOYO Maker browser proof (M2+ working build):** [`web/maker/`](web/maker/)
  adds local in-browser MP3 preparation, a layered 720×1141 cover studio,
  a browser-only Canvas/typed-array 16×16 icon finisher,
  explicitly simulated Yoto publishing with idempotent recovery, and simulated
  read-only library states. It links beside the unchanged M1 build. Start with
  the [implementation status](docs/TOYO-MAKER-STATUS.md), [measured browser
  audio proof](docs/TOYO-MAKER-M2-AUDIO-PROOF.md), [real-card test report](docs/TOYO-MAKER-REAL-CARD-TEST.md), [working decisions](docs/TOYO-MAKER-DECISIONS.md)
  and [provider contract](docs/TOYO-MAKER-PROVIDER-CONTRACT.md). Live accounts,
  Yoto calls, approved library access and TOYO deployment are not included.
- **Cover Upgrader:** turn the images *you* choose into finished portrait
  covers. Drop images onto cards in Sheet Studio, save the `.mym` (or press
  **Upgrade covers**), drop that save or raw images into Cover Upgrader, and
  each card is repainted as a full-bleed 720 × 1141 cover with a clear title
  and author. Uses the friend-style portrait prompt; the local Qwen model runs
  free offline (slower), or add a Gemini API key for Nano Banana speed and
  fidelity. Results can be previewed, downloaded as a ZIP, or reopened directly
  in Sheet Studio. Nothing is auto-accepted or sent to Yoto. See
  [docs/COVER-UPGRADER.md](docs/COVER-UPGRADER.md).
- **Downloads and borrowing:** queue jobs, download Libby audiobooks as MP3,
  watch holds, and auto-make a card when a hold becomes ready.

## Requirements

- Python 3.10 or newer
- `ffmpeg` and `ffprobe` on your PATH (audio conversion and stitching)
- Optional: Google Chrome or Microsoft Edge (Hoopla/Spotify search, capture
  and sign-in windows)
- Optional: `yt-dlp` for YouTube (included in `requirements.txt`)

Install the Python packages:

```sh
python -m pip install -r requirements.txt
```

## Run it

From this folder:

```sh
python server.py
```

or use `start.bat` on Windows / `start.sh` on Linux and macOS.

Open <http://127.0.0.1:8766/>.

The first time, open **Settings**:

1. **Yoto:** enter your Yoto OAuth client ID and connect your account. The
   default callback URL is `http://localhost:8766/callback`.
2. **Libby libraries:** search for your library by name, city, or ZIP, choose
   it, and enter that library's card number and PIN. Press **Connect & save**.
   Add another library if you have more than one card. Every added library is
   searched together; borrowing uses the card for the matching library.
3. **Hoopla:** press **Open Hoopla sign-in**. Choose your library in Hoopla's
   window and sign in with your card. Hoopla remembers it on this PC.
4. **Spotify:** press **Settings → Spotify → Open Spotify sign-in** and sign in
   to your Spotify account in the window that opens. Spotify remembers it on
   this PC and uses it for both search and **Capture**.
5. **Other sources (optional):** add a TorBox/Premiumize key, YouTube cookies,
   an Epic! account, Spotify Client ID/Secret, or an archive.org contact email
   as needed.

### Spotify search and capture

Sign in once with **Settings → Spotify → Open Spotify sign-in**. The saved
Spotify browser profile powers both Discover search (titles, audiobooks,
podcasts/episodes, albums and tracks) and **Capture**, the same way Hoopla
capture works. Client ID/Secret from a free
[Spotify Developer Dashboard](https://developer.spotify.com/dashboard) app are
optional: when entered in **Settings → Spotify**, search uses Spotify's
official Web API (Client Credentials flow); otherwise MYM reads the signed-in
Spotify web search page and keeps the secret-free setup.

Press **Capture** on a Spotify result: it plays the item muted in a headless
background browser copy of the signed-in profile, records the decoded audio in
real time (no sound comes out of the speakers, up to 256 kbps Opus, lowered
automatically for very long captures), then turns it into a normal card job in
**Downloads** (split on the item's track list when available,
encoded/tagged/covered like any other card; the final MP3 uses the **MP3
bitrate** chosen in Settings, up to 192 kbps). **Stop** saves a partial capture.
Spotify's audio is DRM-protected, so Capture is real-time and requires an
account that can play on the Spotify web player (Spotify Premium for
on-demand playback). Capture needs Microsoft Edge (Chrome's Widevine host is
refused on some PCs) and the same browser profile sign-in. Paste an
`open.spotify.com` audiobook/show/episode/album/track link (or a `spotify.link`
short link) into the main search bar and press **Search** to resolve it
directly to a Capture row. Spotify captures run one at a time; pressing
**Capture** on another item while one is running queues it (up to 50 waiting),
and queued captures start automatically in order when the current one
finishes. Click a queued item's button to remove it from the queue.

### Finding a Libby library

Type a library name, city, or ZIP code in **Settings → Libby libraries**. If
the directory does not find your library, open **Advanced** and paste a
`https://libbyapp.com/library/<key>` link, a `<key>.overdrive.com` link, or the
library key itself. A consortium whose login lists several member systems asks
you to choose the right one.

Libby and Hoopla are common US public-library platforms, but availability
varies by library: some offer Libby, some Hoopla, some both, and some neither.
MYM only searches the libraries and accounts you configure.

## Pixel Art Lab quick start

Open **Pixel icons** from Home, My Cards, or Yoto Library. The full guide is
[docs/PIXEL-ART-LAB.md](docs/PIXEL-ART-LAB.md).

1. **Choose one book and chapter.** Adding a book from your Yoto Library is
   local and read-only; it snapshots the original icon and imports chapters.
   It never starts a model or queue. Browsing books, opening chapters and
   adding cards are safe. To generate, open a chapter's **Sources** screen and
   press **Generate new sources…**, then confirm the one-chapter job. Marking
   an image rejected only records that judgement; it does not launch a retry.
2. **Ground the brief before generating.** Prefer actual saved illustrations
   or page-specific notes for the character look and story beat. A per-track
   transcript/digest is better than a cover or title. If the automatic brief
   picked the wrong beat, edit it or supply a better reference.
3. **Decide one readable idea.** A distinctive prop, animal, close-up, or very
   simple action usually beats a crowded cast portrait. For a plain object
   emblem, no reference image is fine. For a character, add/crop a clean
   likeness image: set **character likeness** and **must use**, and note what
   to copy versus ignore. Pause typographic covers or unrelated pictures.
4. **Press New set of 4 and inspect all four sources.** Check the subject,
   count, colours, and key prop first; reject lettering, extra characters, or a
   duplicated hero. If one is almost right, use **Rework with notes** once with
   specific visual feedback. If the idea itself is noise at tiny size, change
   the idea instead of polishing it endlessly.
5. **Click the best source, then Make icon options →.** Compare Soft,
   Balanced, Crisp, and Crisp+ in Classic and Vivid at enlarged scale and at
   real 16px on warm, light, and dark fields. Crisp is a starting point, not a
   rule: Balanced or Soft can save a face; Classic can protect cream/white;
   Crisp+ often over-darkens. Choose what reads best, not a default.
6. **Click the winning icon to reach Final.** Open **Saved choices** and press
   **Save choices** to keep your choices locally. This is not publishing.
   The **Icon Lab overview** shows what is on a Yoto card, what is ready, and
   what has no live card yet. **Publish ready icons…** lists the exact books
   and cards, requires a confirmation tick, backs up every old icon/card state,
   and offers per-icon rollback. Nothing is published by browsing, saving a
   choice or exporting a handoff. A saved icon with no live Yoto card is shown
   as waiting and is never sent to a guessed destination.

Source generation needs a local MiniMax-H3-Image (`sd.cpp`) or Qwen-Image-Edit
(ComfyUI) installation; model weights are not bundled in this repository.
See the guide for the exact files and `ICONLAB_*` environment variables. The
pixel finisher itself is local CPU code and needs only Pillow + NumPy.

The same CPU ladder can run without the local app. GitHub Actions workflow
[`icon-compute.yml`](.github/workflows/icon-compute.yml) runs
`python -m compute.icon_job` on a public-repo hosted runner and uploads eight
16×16 RGBA candidates plus a preview board and manifest. A reference
Cloudflare Worker for a website gateway is in
[`compute/cloudflare-worker/`](compute/cloudflare-worker/), with setup, API,
security and quota notes in
[GitHub Actions icon compute](docs/GITHUB-ACTIONS-COMPUTE.md). For the TOYO
handoff and a suggested staged roadmap for folding MYM functionality into
another site, see [TOYO integration](docs/TOYO-INTEGRATION.md).
The research notes behind that roadmap—including which parts fit free GitHub
runners, which need a GPU budget, and which account/library tools should stay
local—are in [TOYO compute roadmap](docs/TOYO-COMPUTE-ROADMAP.md).

Research new references directly from DeepSeek (or another tool-using agent) with
`python -m service.art_research_mcp` — see
[docs/ART-RESEARCH-TOOLS.md](docs/ART-RESEARCH-TOOLS.md) for the CLI/MCP commands,
optional Google Images keys, and a lean research loop. The local Qwen research
agent/runtime was removed on 2026-12-24 after an offline pilot test; the old local
Qwen3-VL-8B critic was already retired and neither is needed for any of this.
For an opt-in low-token book run (two raw starters for ordinary chapters, lean
four-option review boards, hard budgets and timestamp-derived usage), use the
[Icon Lab lean-run playbook](docs/ICONLAB-LEAN-RUN-PLAYBOOK.md) and
`tools/iconlab_lean.py` plus `tools/lean_usage.py`.

## Where your data lives

Nothing personal is stored in this repository.

| Data | Location |
|---|---|
| Settings, accounts, library cards/PINs, Yoto tokens | `%USERPROFILE%\.yoto-maker\config.json` on Windows, `~/.yoto-maker/config.json` elsewhere |
| Download jobs and audio | `%USERPROFILE%\.yoto-maker\jobs` by default (change in Settings) |
| Pixel Art Lab projects, raw sources, candidates and history | `%USERPROFILE%\.yoto-maker\iconlab` (`ICONLAB_DATA` overrides) |
| Local image-model weights and `sd.cpp` runtime | `%USERPROFILE%\.yoto-maker\models` and `%USERPROFILE%\.yoto-maker\tools` (`ICONLAB_H3_MODEL_DIR`, `ICONLAB_SDCPP_DIR`) |
| Hoopla sign-in browser profile | `%LOCALAPPDATA%\Michael Yoto Maker\library-profile` on Windows, or `YOTO_PROFILE_DIR` if set |
| Browser autosave for Sheet Studio | Your browser's IndexedDB/local storage |

The config file is ACL-restricted to the current Windows user and is excluded
from Git. Card numbers, PINs, tokens and API keys are never sent back to the
browser; only booleans such as `hasCard` are shown.

> **Network note:** the local service listens on `0.0.0.0` by default so the
> optional phone/remote view can reach it with an access key. To keep it
> loopback-only, set `YOTO_HOST=127.0.0.1` before starting.

Useful environment variables:

- `YOTO_PORT` (default `8766`)
- `YOTO_HOST` (default `0.0.0.0`; set `127.0.0.1` for local-only)
- `YOTO_PROFILE_DIR` (override the Hoopla browser-profile folder)
- `YOTO_HOLD_CHECK_SECONDS` (hold-watcher interval, default 6 hours)

## Supported sources

| Source | Setup |
|---|---|
| LibriVox, Internet Archive | None |
| YouTube | `yt-dlp`; optional cookies for private/age-restricted videos |
| Spotify | Sign in once in Settings → Spotify; optional free Developer Dashboard Client ID/Secret for API search |
| Libby / OverDrive | Add each library and card in Settings |
| Hoopla | Sign in once in the Hoopla window |
| Epic! | Optional subscription email/password in Settings |
| AudioBookBay, MyAnonamouse | Optional accounts plus a TorBox or Premiumize key |
| Stremio | Uses your installed Stremio addons, or configure addons |
| Your own files | Add files from disk in Discover |

## Reporting bugs and feedback

Open **Settings → Help & feedback**:

- Describe the bug or feedback, then press **Send report**. It opens a GitHub
  issue with a short summary prefilled and copies the full redacted report to
  your clipboard — paste it into the issue if you want the log tail included,
  then press **Submit new issue**. No token or setup is needed; submitting the
  issue requires a GitHub account.
- **Preview** and **Copy report** build the redacted report for inspection or
  pasting anywhere. **Open GitHub issues** goes straight to the issue chooser.
- Tick **Send diagnostics automatically when an error happens** if you want
  browser/server errors reported automatically. It is off by default.

Reports never include card numbers, PINs, tokens, API keys, emails, library
names, titles, or local paths: the app redacts them locally. Public GitHub
issues are visible to everyone, so check the preview before posting.

An optional [`relay/`](relay/) Cloudflare Worker is included for maintainers
who later want Send report to post directly from the app without opening
GitHub. It is not required for the default flow. If you deploy it, set its URL
in `service/appinfo.py` (or `YOTO_REPORT_URL` / the Settings relay field).

## Tests

The test suite is offline and standalone; each file runs with plain Python:

```sh
python tests/test_libby.py
python tests/test_hoopla.py
python tests/test_accounts.py
python tests/test_diagnostics.py
python tests/test_search.py
python tests/test_spotify.py
python tests/test_iconlab.py
python tests/test_icon_compute.py
python tests/test_art_research.py
python tests/test_coverlab.py
python tests/test_job_recovery.py
```

Run all Python test modules with a shell loop. The JavaScript tests use
Node.js 18 or newer:

```sh
node tests/test_compute_worker.mjs
node tests/test_studio_export.mjs
node tests/test_sheet_studio_validation.mjs

# Optional real-browser acceptance test (Playwright + Chrome/Edge):
python tests/test_sheet_studio_browser.py

# After committing a clean tracked tree, build the review packages under deliverables/:
python tests/package_toyo_m1.py
```

## Project layout

```
index.html          app shell: nav rail, views, Sheet Studio
css/                editor + app styling
js/                 frontend modules (Discover, cards, icons, Sheet Studio, …)
server.py           local HTTP service and API routes
service/            Python pipeline: sources, Libby, Hoopla, jobs, Yoto, audio, art, coverlab
assets/             app icons
tests/              offline unit tests and fixtures
relay/              optional Cloudflare Worker for one-click report sending
compute/            portable GitHub Actions job + Cloudflare Worker gateway
web/sheet-studio/   standalone browser-only Sheet Studio static build (TOYO M1)
web/sheet-studio-evidence/  browser test evidence, sample exports and print proof
docs/               user guides, compute/integration handoff and release notes
.github/            issue templates + icon compute workflow
requirements.txt    Python dependencies
```

## Notes and limitations

- MYM is an unofficial tool and is not affiliated with or endorsed by Yoto.
  Yoto, Libby, OverDrive, Hoopla, Epic! and other names are trademarks of
  their respective owners.
- Libby/OverDrive and Hoopla integrations use public or on-device library
  websites and endpoints that can change without notice. The paste-a-link
  fallback in Settings is there if library lookup has a bad day.
- Hoopla capture records the muted player in real time, so a long audiobook
  takes about as long as listening to it.
- Public-library loans and holds are subject to each library's rules and
  limits. Return titles when you are done.

## Licence

MIT — see [LICENSE](LICENSE).
