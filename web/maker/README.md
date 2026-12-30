# TOYO Maker — browser proof workspace

This folder is a static, browser-only working build. No install, bundler,
Python service, FFmpeg executable, extension or account is needed to use it.
It is a proof for TOYO review, not a deployed production service.

## Serve / package

From the repository root:

```powershell
python -m http.server 8787 --bind 127.0.0.1 --directory .
# http://127.0.0.1:8787/web/maker/
```

Serve over HTTP(S); do not double-click the HTML as `file://` because ES
modules and workers need a web origin. The build uses only relative URLs and
links to the sibling `../sheet-studio/` M1 build. Keep those two folders
together when mounting under a nested path.

`python tests/package_toyo_maker.py --output deliverables/toyo-maker` creates
the standalone static ZIP, review bundle, manifest and hashes. The packaged
root launcher opens `maker/index.html`; the local-sample artwork URLs resolve
to `static-root/sheet-studio/sample/assets/`.

## Controls and local data

- **Audio** uses dedicated module workers. The installed `vendor/audio/`
  bundles decode MP3 with mpg123 WASM and encode LAME 3.100 WASM single-thread;
  no SharedArrayBuffer/COOP/COEP is needed. Decoding reads 512 KiB compressed
  slices; finished frames go directly to Origin Private File System, not a
  whole-file memory buffer. Encoding runs up to six source workers depending
  on logical CPU count.
- The job plan, source SHA-256/size, per-output hashes, verified metrics and
  retry state live in IndexedDB (`toyo-maker-audio`) and browser-private OPFS
  (`toyo-maker/audio-tracks/`). Autosaved Cover Studio draft is local storage
  `toyo-maker-cover-draft-v1`; exported proof metadata is
  `toyo-maker-cover-v1`. Mock provider and publish attempt state have their own
  local-storage keys and are only invented test data.
- Original MP3 files are **not copied** into persistent storage. After a tab
  closes, a reopened job shows its verified completed tracks but asks the
  member to select the original file(s) again for unfinished chapters. Full
  SHA-256 + byte size must match before resuming. A different file is refused;
  the filename alone is never proof.
- **Clear stored audio only** removes converted MP3s and resets their track
  states while leaving titles/plan, Cover Studio draft, catalogue choices and
  other origin data alone. **New audiobook** replaces the active job and its
  local media after confirmation. No server copy exists.
- Track **Download** saves the verified local MP3. **Export portable draft**
  builds a ZIP with manifest, README and finished MP3 media. This is a records/
  media export; automatic re-import of that ZIP is not implemented.
- Cover export downloads a clean full-bleed 720×1141 JPEG or PNG at the
  proposed master size and registers its hash/reference for the simulated
  Publish review on this device. Draft autosave includes local uploaded art
  compressed to at most 1800 px on its longest side; very large/many uploads
  can exceed local-storage quota, in which case the UI warns and an export is
  still the durable copy.

## Current input / output support and limits

- **Input:** prepared MP3 only, one continuous stream format per file. Multiple
  files may be used as chapters; one file may be unmarked and is split by time.
  M4A/M4B/WAV/FLAC, DRM-protected or corrupted/incomplete files are refused or
  reported, not silently converted.
- **Output:** MP3, mono, 44.1 kHz, 128 kbps CBR, LAME 3.100 WASM, ID3v2.3 title/
  album/artist/track/comment. Cover-art embedding in audio is not implemented
  in this proof.
- **Provisional limits:** 60 min / 100 MiB per track, 100 tracks / 500 MiB per
  card. Chapters over 98% of the time limit split into equal parts exactly as
  the desktop reference does. Values need TOYO confirmation; see
  [working decisions](../../docs/TOYO-MAKER-DECISIONS.md).
- **Loudness:** target −16 LUFS, static gain when peaks permit, otherwise a
  look-ahead sample limiter at −2 dBFS ceiling. Verified outputs in the
  measured fixtures land about −16.45 LUFS on ffmpeg’s EBU meter (within the
  documented ±1 LU provisional tolerance). This is not a mastering-certified
  normalizer or true-peak meter. Re-encoding loss/encoder trim is measured
  after decode, not hidden.
- **Already compliant:** single complete MP3 at 44.1 kHz mono, average
  120–136 kbps, measured −16 ±0.5 LUFS peak ≤−1.5 dBFS and no split required
  is copied byte-for-byte without re-encoding. Its SHA-256 is unchanged.

## Artwork, publishing and library truthfulness

- **Cover Studio** (`cover.html`) is a new companion canvas editor, not a
  refactor of the reviewed Sheet Studio engine. It supports local raster
  upload, catalogue art/icons, text, circles/rectangles, layer order, drag,
  zoom/pan crop and clean export. The initial art and approved fallback
  catalogue are original synthetic samples, not Yoto/TOYO-approved assets.
- **Replace the catalogue seam:** edit `config/toyo-host.js` to point at a
  same-origin JSON catalogue (schema in `config/artwork-catalog.json`:
  `artwork[]`, `icons[]`, each with stable `id`, `label`, `url`, `preview`,
  `source`, `licence`; kind is set by section). Asset URLs must be same-origin
  or CORS-enabled HTTPS. The UI records source/licence metadata with placed
  layers. No account/upload action is part of the catalogue seam.
- **Icon Studio** (`icons.html`) is a separate browser-only pixel finisher. It
  accepts owned PNG/JPEG/WebP chapter illustrations (for example a saved MYM
  Icon Lab project's `raws/` files and optional suggestion metadata), then
  renders Soft / Balanced / Crisp / Crisp+ in Classic and Vivid palettes using
  Canvas and typed arrays. It produces 16×16 RGBA PNG candidates, a ZIP with
  chosen finals + all candidates + manifest/hashes and a contact sheet. It is
  an independent JavaScript approximation of the Python recipes, not a
  bit-exact port and not a generative model: no new source illustration is
  painted and no live Yoto/MYM icon is changed. Exporting registers the chosen
  set digest locally so the mock Publish review binds it alongside audio and
  artwork. The UI always describes results as local candidates.
- **Publish is a local simulation.** Purple notices, invented accounts and
  `mock-` ids are intentional. No Yoto call exists. The review/confirmation,
  idempotency, upload-skip and reconciliation code is real and tested. See the
  [provider contract](../../docs/TOYO-MAKER-PROVIDER-CONTRACT.md).
- **Libraries are invented read-only records.** “Hoopla · sample” and “Libby ·
  sample” titles/due dates/holds are not real availability. Loan/title links
  open a local placeholder page in a new tab; no borrowed audio is embedded,
  captured, imported or proxied. There is no library login/token.

## Verification

Start with [implementation status](../../docs/TOYO-MAKER-STATUS.md) and
[measured M2 audio proof](../../docs/TOYO-MAKER-M2-AUDIO-PROOF.md). New offline
tests are `tests/test_toyo_rules.mjs`, `test_toyo_dsp.mjs`, `test_toyo_zip.mjs`,
`test_toyo_publish.mjs`, `test_toyo_library.mjs`, `test_toyo_maker.py`; real
Chrome tests are `test_toyo_browser_smoke.py` and the longer
`toyo_audio_browser_proof.py`. Fixtures are generated on demand by
`toyo_audio_fixture.py`; only the small original two-chapter sample is
committed. See [third-party notices](THIRD_PARTY_NOTICES.md).

Known non-goals in this build: live Yoto/OAuth/upload, live library APIs,
Cloudflare deployment, production multi-user storage, account rights, physical
print measurement, other browsers/devices for long audio, M4A/M4B and other
inputs, and automatic import of a portable draft ZIP.
