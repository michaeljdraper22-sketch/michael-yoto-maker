# TOYO Maker — local real-card test with The BFG and Blue’s Big Musical Movie Soundtrack

**Run:** 2026-12-30, America/New_York  
**Overall test status:** **NEEDS REVIEW** — both real cards completed the browser
audio and icon workflows, but real BFG narration exposed two true-peak-margin
findings and heavy limiter activity. This is useful real-content evidence, not
a production acceptance pass. **No live Yoto card, icon, playlist or account
was changed.** All output files are new local candidates under ignored
runtime/deliverables folders.

## Safety boundary actually followed

- Browser automation used only the static `web/maker/` app on an ephemeral
  loopback server. `server.py`, the Yoto API/CLI, OAuth tokens and real publish
  buttons were not used. The Publish screen was mock-only (`published: 0`,
  confirmation disabled until the member would choose an invented account).
- Existing local MYM published jobs under `%USERPROFILE%`'s configured
  `jobs_root` were read only as source material. Before/after snapshots of each
  job's `job.json`, `manifest.json` and every current icon PNG (hash, size,
  mtime) were equal. That snapshot covers **46 files**: 26 for BFG (2 metadata
  files + 24 icons) and 20 for Blues (2 metadata files + 18 icons). Both
  per-card booleans are `true`.
- The browser run made **0 external requests** and recorded **0 console/page
  errors**. All requests were loopback static assets for the local app.
- New audio outputs were downloaded only to
  `runtime/toyo-real-cards/outputs/`. New icon sets/sheets/screenshots were
  saved under `deliverables/toyo-maker-real-cards/`. Nothing was uploaded to a
  provider or included in the public/review package.
- The real audio/visual works remain the user's existing copyrighted material.
  This report does not publish or redistribute the raw recordings. Outputs are
  local test artifacts only.

## Synthetic eight-hour card deletion

The requested synthetic eight-hour media was deleted from this computer:

- `runtime/toyo-proof/eight-hour-book/` — 8 generated input MP3 chapters, removed.
- `runtime/toyo-proof/outputs/eight-hour-book/` — 16 generated output MP3s, removed.
- **921,629,682 bytes (~879 MiB)** removed.
- Both paths verified absent; stale `eight-hour-book` entry removed from the
  runtime fixture manifest. Small JSON measurement reports from the earlier
  proof remain as evidence, not playable card media.

## The real cards used

### The BFG

- Local chapterized raw narration: 24 real MP3 chapters from the existing
  `the-bfg` job's `raw/` folder; source total is the job's real 4 h 22 min
  programme. Inputs are stereo 44.1 kHz 64 kbps MP3 derived from the user's
  local audiobook. Metadata title `The BFG`, author `Roald Dahl`.
- Browser planned **24 tracks**, **15,737.652 s (4 h 22 m 17.65 s)**, predicted
  **256,838,461 bytes**, one card. Chapter titles/order were applied from the
  existing job records (e.g. *The Witching Hour*, *Who?*, *The Snatch* … *The Author*).
- Import/probing took **46.765 s** for all 24 local files including full SHA-256.
  Start→Ready wall **303.672 s (5.061 min)** = about **51.8× realtime**.
  Peak sampled Chrome working set **1,809.4 MiB (1.77 GiB)**; main-thread timer
  maximum gap **107.2 ms**; maximum status-poll round trip **72.7 ms**.
- **All 24 chapters re-encoded and verified.** Total actual output
  **251,832,069 bytes**, exact decoded frame counts/durations/tags and
  hashes matched browser records after real download.
- Decoded app loudness **−16.677 to −16.533 LUFS**; independent ffmpeg EBU
  readings **−16.7 to −16.5 LUFS**, inside the provisional ±1 LU tolerance.
  App decoded sample peaks **−2.29 to −2.011 dBFS**.
- **Finding 1 — true-peak margin:** ffmpeg true peak ranged **−2.1 to
  −1.2 dBFS**. Two tracks exceeded the provisional −1.5 dBFS safety margin:
  **#18 The Palace −1.2 dBFS** and **#22 Capture! −1.4 dBFS**. They remain below
  0 dBFS (no clipped-code decode was observed), but the targets did not fully
  pass. If −1.5 true-peak margin is required, lower the encoder/limiter ceiling
  and/or implement oversampled true-peak control and rerun. Do not mark these
  files production-accepted yet.
- **Finding 2 — limiter intensity:** all 24 real narration chapters engaged the
  look-ahead limiter; pre-gain ranged **+6.965 to +14.385 dB** and maximum
  attenuation reached **16.061 dB** on #18. This is much heavier than the
  synthetic tone cases. It needs listening/quality review on real narration
  for pumping, softened consonants or other artefacts. A static/limited gain
  path is not equivalent to the desktop dynamic `loudnorm`; do not ship it as
  such without that review.

### Blue’s Big Musical Movie Soundtrack

- The existing `blues-big-musical-complete-soundtrack` job's real 18 prepared
  MP3 tracks (also identical to the staged audio used for that card). Metadata
  title `Blue's Big Musical Movie Soundtrack`, artist `Blue's Clues`.
- Browser planned **18 tracks**, **2,378.590 s (39 m 38.59 s)**, predicted
  **38,818,579 bytes**, one card. Titles/order preserved from the real job:
  *Today's The Big Day*, *At The Show*, *The Breakfast Song* … *So Long Song*.
- Import/probing ~8.0 s. Start→Ready wall **20.796 s** = about **114.4× realtime**.
  Peak sampled Chrome working set **1,098.7 MiB**; main-thread timer max gap
  **88.8 ms**; maximum status-poll round trip **51.4 ms**.
- **18 verified**: **2 preserved byte-for-byte** (*Today's The Big Day* and
  *There It Is!* already met the provisional criteria) and **16 locally
  re-encoded**. Total actual output **38,418,042 bytes**. All source/output
  hashes, duration/order/tags checks passed.
- App loudness **−16.498 to −15.564 LUFS**; ffmpeg EBU **−16.5 to −15.6 LUFS**
  (within ±1 LU of −16); app sample peaks **−2.895 to −1.59 dBFS**; ffmpeg
  true peak **−2.9 to −1.5 dBFS**. 13 tracks engaged the limiter only lightly;
  maximum attenuation **1.235 dB**. **No audio issue was flagged for Blues.**
- This is real music with quiet/active passages, so it exercised pass-through,
  small positive/negative gain and light limiting differently from BFG speech.

### Combined real audio coverage

**42 real tracks / 18,116.24 s (5 h 01 m 56 s)** were prepared locally in the
browser: 40 newly encoded and 2 byte-identical preserved. 290.25 million bytes
of new local audio outputs were downloaded for verification. No files were
installed on any card.

## Browser-only icon generation on the real chapter art

The new Icon Studio is a local Canvas/typed-array pixel finisher. For each
real chapter it read the saved MYM Icon Lab winner’s **raw illustration** as the
source (512×512 PNG) and the saved winner’s sharpness/palette as a migration
suggestion. It generated **all eight looks** for every chapter: Soft,
Balanced, Crisp, Crisp+ × Classic, Vivid. The final chosen candidate for this
test is the browser-rendered version of the saved desktop suggestion; the app
still exposes all eight options for reconsideration.

| Card | Chapters | Browser-generated candidates | Generation time | Chosen RGBA PNGs | Export ZIP |
|---|---:|---:|---:|---:|---:|
| The BFG | 24 | **192** | **6.687 s** | 24 × 16×16 RGBA | 1,626,462 B |
| Blue’s Big Musical Movie Soundtrack | 18 | **144** | **5.188 s** | 18 × 16×16 RGBA | 1,323,331 B |
| **Total** | **42** | **336** | **11.875 s** | **42** | two local ZIPs |

Verified for every chapter:

- exactly one chosen RGBA PNG at **16×16**, with transparent rounded corners;
- eight distinct candidate PNGs present in the ZIP, every file hashed in the
  manifest and matching the actual bytes;
- ZIP CRC valid; README, manifest, contact sheet and expected entry counts;
- chosen-set digest registered in browser storage
  (`toyo-maker-icon-proof-v1`): BFG
  `1d7d78c5b783ad86331290c3bcaf6557f2e93c2293949c703cc00619917d30bf`;
  Blues `0fd41d0905487e1dd2d832a2316efdf54870673c7600310021b9c8a2338baab5`;
- Publish review bound the real prepared audio and icon proof: BFG showed
  24 browser-made icon proofs and all 24 tracks; Blues showed 18 proofs and all
  18 tracks. Mock provider count stayed zero.

**What “make icons” means here:** the browser created fresh icon pixels from
the supplied real illustrations using the Classic/Vivid pixel recipes. It did
**not** call a generative model to paint new raw illustrations, and it did not
copy the existing desktop candidate into the output. The existing raw source
art was produced previously by the user's local MYM work and was used as input
only. This is honest browser-only finishing, not text-to-image generation.

### Relationship to existing desktop icons

The browser implementation is an independent JavaScript approximation of the
Python finisher, not a bit-exact port. Pixel comparison against the saved
desktop winner for the same raw illustration:

- BFG: **0/24 exact pixel arrays**, mean absolute per-channel difference
  **14.41/255** (chapter range 6.15–21.56).
- Blues: **0/18 exact pixel arrays**, mean absolute per-channel difference
  **10.04/255** (range 4.33–25.84).

The contact sheets are visually close in motifs, colours and clarity to the
earlier desktop finals shown in `deliverables/bfg-lean-rerun-20261224/` and
`deliverables/blues-big-musical-icons/`, but they are new candidates. The live
card icons were not replaced and the user should inspect the new sheets before
choosing any browser-made version. The existing desktop winners remain intact.

## Real cover-art proof finding

Separately, Cover Studio loaded each card's real local artwork and exported a
new local **720×1141 JPEG** proof.

- **Blues — good proof:** used the existing local upgraded master
  `deliverables/cards-covers-upgraded-20261229/masters/02 - Blues Big Musical Movie.jpg`,
  which already fills a clean portrait card. Output: 277,874 bytes, registered
  proof hash matched the downloaded file.
- **BFG — diagnostic finding:** the published job's `cover.jpg` is a square
  1000×1000 image whose lettering is **already cut at the edges in the source**
  (for example the right-side author/title lettering). Full-bleed portrait crop
  cuts it further. Fitting the square whole at zoom 0.631 preserves what exists
  but leaves dark bars top and bottom and cannot restore missing artwork. This
  is an existing source-art limitation, not a clean matching-production proof.
  Use a proper known-good BFG cover source if a portrait print proof is needed.
- Real cover evidence is kept under ignored
  `deliverables/toyo-maker-real-cards/` and `runtime/toyo-real-cards/`; it is
  not included in the TOYO review bundle or claimed as approved print art.

## Other TOYO product pieces exercised vs not

- **Exercised with these real cards:** local browser audio prep/verification,
  in-browser icon candidate generation/export/contact sheets, local cover
  proof export, local Publish review showing real track metadata/order and
  browser-made icons with no live call.
- **Still mock/not exercised live:** Yoto account/OAuth/upload/publish and
  real connected-library availability. The publish screen remained a local
  simulation and no invented account was selected. No live Yoto icon/library
  data was written; no borrowed library audio was imported.

## Artifacts to inspect locally

Only in ignored `deliverables/toyo-maker-real-cards/` (not committed/review
package):

- `bfg-browser-icons-sheet.png` / `.zip` — chosen 24 + 192 candidates/manifest.
- `blues-browser-icons-sheet.png` / `.zip` — chosen 18 + 144 candidates/manifest.
- `bfg-icon-studio.png`, `blues-icon-studio.png` — real UI showing the ladder.
- `bfg-mock-review.png`, `blues-mock-review.png` — real audio/icon review state.
- `blues-browser-cover-proof.jpg` — clean proof from the existing portrait master.
- `diagnostics/bfg-existing-square-cover-fit.jpg` and
  `diagnostics/bfg-cover-studio-diagnostic.png` — diagnostic only; the source
  was already cropped. They are kept outside the clean artwork filenames.
- `real-card-results.json`, `real-cover-results.json`, `staging-report.json` —
  full measured metrics, per-icon hashes/stats and input provenance.

This report is also included in the review bundle; the real artwork, audio and
ZIPs remain outside the package on purpose.

Actual real browser-converted audio files are under ignored
`runtime/toyo-real-cards/outputs/bfg/` (24) and `.../blues/` (18). They are
separate outputs for testing, not replacements for the user's audio or any
Yoto card. Recommended next engineering step before considering either icon
set production-ready: tune true-peak control for real narration and perform a
human listening review, especially BFG; then visually review/choose the desired
icon candidates and retest with TOYO's agreed target limits.
