# TOYO Maker browser proof — evidence index

These files are original synthetic software evidence produced locally on
2026-12-29–30, not TOYO acceptance, real member data or live Yoto/library data.
Large generated fixtures and full output MP3 collections stay in ignored
`runtime/toyo-proof/`; only small reports/screenshots and the original sample
are committed.

| File | What it shows |
|---|---|
| `browser-proof-results.json` | Merged final measured Chrome runs: environment, nine passing scenarios, per-track hashes/sizes/probe/EBU/tone metrics, join analysis, timing/memory/responsiveness, resume/cancel/storage evidence and provenance. |
| `browser-smoke-result.json` | 27 real-Chrome UI checks: two original synthetic sample chapters convert/export/ZIP, cover edit/proof, Icon Studio eight-recipe/PNG/ZIP proof, lost-response and failed-track recovery, all six library states, links, refusal to import loan audio, mobile layout, no external requests/errors. |
| `overview.png` | The browser-only workspace entry. |
| `audio-prepared.png` | Two original synthetic sample chapters locally prepared and verified, with actual loudness/size, clear-audio action and predicted vs actual card. |
| `cover-studio.png` | Layered cover editing with a locally placed approved sample icon, layer inspector, provenance and catalogue. |
| `proof-cover-720x1141.jpg` | The 720×1141 JPEG exported by Cover Studio in the smoke run; its SHA-256 is recorded in the browser proof metadata. |
| `mock-publish-reconciled.png` | Local simulated provider after lost-response reconciliation; purple warning/banners make clear it is not Yoto. |
| `simulated-library.png` | Invented records across all requested states with filters and explicit sample-provider hand-offs. |
| `mobile-library-390px.png` | Responsive mobile library view at 390×844 CSS pixels / DPR 2. |

Browser worked-set numbers in the measured report are sampled OS-level sums
across Chrome processes, not exact WASM linear-memory claims. Only Chrome 159
on the documented Windows desktop was measured. Every live account, upload,
library API, Cloudflare deployment and paper print check remains external as
documented in `docs/TOYO-MAKER-STATUS.md`.

Real user-card tests are deliberately **not** stored in this public evidence
folder. They and their generated candidate icons/covers remain local under
ignored `runtime/toyo-real-cards/` and `deliverables/toyo-maker-real-cards/`;
see `docs/TOYO-MAKER-REAL-CARD-TEST.md`.
