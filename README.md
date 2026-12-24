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
  (LibriVox, Internet Archive, YouTube, Libby, Hoopla, AudioBookBay,
  MyAnonamouse, Stremio or Epic!), or add your own files.
- **Public libraries:** add one or more Libby libraries by name, city or ZIP,
  each with its own card number and PIN. Hoopla signs in through its own
  browser window so you can pick the library your card belongs to.
- **Cards:** build multi-track cards, split chapters, normalise loudness, tag
  MP3s, choose bitrate, and keep the original downloads.
- **Yoto:** connect your Yoto account with OAuth, browse and edit the Yoto
  Library, publish cards, and manage icons.
- **Pixel Art Lab (Icon Lab):** design 16×16 icons chapter by chapter, starting
  from real story evidence and clean references. Generate four local source
  illustrations, rework with notes, compare the official Soft / Balanced /
  Crisp / Crisp+ × Classic / Vivid ladder at true icon size, save winners, and
  separately approve or roll back any real card change.
- **Cover Art Lab:** retrieve and compare higher-quality portrait cover art,
  keep provenance for candidates, and export 720 × 1141 print masters for CR80
  covers. It is separate from the 16px icon workflow and never uploads to Yoto.
- **Sheet Studio:** exact-size PDF export for ISO CR80 cards, 9-up sheets on
  US Letter or A4, layers, and `.mym` project save/open.
- **Downloads and borrowing:** queue jobs, download Libby audiobooks as MP3,
  watch holds, and auto-make a card when a hold becomes ready.

## Requirements

- Python 3.10 or newer
- `ffmpeg` and `ffprobe` on your PATH (audio conversion and stitching)
- Optional: Google Chrome or Microsoft Edge (Hoopla search/capture and the
  Hoopla sign-in window)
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
4. **Other sources (optional):** add a TorBox/Premiumize key, YouTube cookies,
   an Epic! account, or an archive.org contact email as needed.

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
   local and read-only; it snapshots the original icon and never starts a model
   on its own. Use the chapter list or select chapters and press **Load
   selected** to queue missing four-source sets.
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
6. **Click the winning icon to reach Final.** Open **Winners** and press
   **Accept chosen** to save your choices locally. This is not publishing.
   **Replace on Yoto… → Approve → Apply** is a separate, explicit action with
   backup and rollback; normal curation never touches the live card.

Source generation needs a local MiniMax-H3-Image (`sd.cpp`) or Qwen-Image-Edit
(ComfyUI) installation; model weights are not bundled in this repository.
See the guide for the exact files and `ICONLAB_*` environment variables. The
pixel finisher itself is local CPU code and needs only Pillow + NumPy.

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
python tests/test_iconlab.py
python tests/test_coverlab.py
python tests/test_job_recovery.py
```

(There are 23 `tests/test_*.py` modules in this repository; run them all with
a shell loop if you want the full suite.)

## Project layout

```
index.html          app shell: nav rail, views, Sheet Studio
css/                editor + app styling
js/                 frontend modules (Discover, cards, icons, Sheet Studio, …)
server.py           local HTTP service and API routes
service/            Python pipeline: sources, Libby, Hoopla, jobs, Yoto, audio, art
docs/               user guide and release notes
assets/             app icons
tests/              offline unit tests and fixtures
relay/              optional Cloudflare Worker for one-click report sending
.github/            issue templates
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
