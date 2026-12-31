# Curious George — Perchance end-to-end icon test

**Run:** `perchance-curious-george-20261230` · **Completed:** 2026-12-31 UTC

## Result

All seven chapters were taken through the complete test: fresh research directions →
Perchance source illustration → recovery of the actual generated pixels → TOYO Icon Lab
pixel ladder → reviewed **16×16 RGBA** chapter icon. Seven winners and all **56 deterministic
pixel candidates** (4 strengths × 2 palettes × 7 chapters) are included. Nothing was
approved, published, uploaded, or changed on Yoto. No GitHub Action was built or dispatched.

![Seven Perchance sources](sources-gallery.png)

## Source generation — what changed

- Perchance's generator was opened in a normal, non-automated-profile browser at the
  owner's request. Playwright Chrome had been stopped by Cloudflare and rendered blank.
- Normal Chrome reached the generator and showed completed image records as base64 images.
  The dark preview boxes were only the page's presentation; actual JPEG bytes were recovered
  from the `data:image/jpeg;base64,...` sources. Chapters 1–4 use those recovered outputs.
- Perchance would not render source pictures in the Edge window at first. In Microsoft Edge
  on the residential connection it passed the verification and displayed its images
  normally. Chapters 5–7 were generated there with **Flat Style Icon / Square** and their
  actual pixels were recovered (5–6 as base64 JPEG data, 7 through Edge's Copy image as a
  768×768 RGBA PNG). Recovered files were copied without resampling.
- Perchance reported four images for the later generations. Only one completed candidate per
  chapter was saved to this release; the others were not needed to finish the seven-chapter
  test. No account was created for Perchance and no payment was made.

The chapter-one image was the already recovered 768×768 Flat Style Icon output. Chapters
2–7 used prompts derived directly from the fresh transcript-grounded visual guidance in
[`research/curious-george-live-20261230/plan.json`](../../research/curious-george-live-20261230/plan.json):
monkey with oversized hat and balloon; orange-handled brush and emerald palm; green show
coat/cap, golden bugle and red bicycle; astronaut suit, bubble helmet and gold medal; huge
red-gold kite and tiny dangling monkey; golden A block with monkey and alligator; and
hospital pillow, blanket, red cross and red jigsaw piece.

## Seven source illustrations

All source pixels are included in `sources-selected/`. The front-end renderer is a
text-to-image model; its specific backend/version was not identified. The recovered files
are 768×768. They are stylized storybook/comic vector-like illustrations, not official
illustrations from the book.

| # | Chapter | Perchance source, honestly observed | 16×16 winner |
|---:|---|---|---|
| 01 | Curious George | Strongest identity: huge golden straw hat, red balloon, turquoise ground. However the monkey is stockier/more muscular and adult-looking than “little George”; the prompt's “tailless” did not guarantee the published character design. | Balanced / Classic |
| 02 | Curious George Takes a Job | Excellent match: cream-faced monkey holds oversized orange brush beside bright green palm on deep teal; a tiny yellow paint splatter appears above. | Crisp / Vivid |
| 03 | Curious George Rides a Bike | Bike, green show cap/coat and golden bugle all present in side view. The model added a visible tail, contrary to the tailless prompt. | Balanced / Vivid |
| 04 | Curious George Gets a Medal | Clear navy-space badge: round bubble helmet, white-orange suit, huge gold medal, small rocket and stars. Tail is visible though not requested. | Crisp / Vivid |
| 05 | Curious George Flies a Kite | Strong composition: giant faceted red/golden kite, long string, small tawny monkey dangling left, clouds and green hill on turquoise. Bow-tied tail from the brief is missing/replaced by red ribbon at the kite base. | Balanced / Vivid |
| 06 | Curious George Learns the Alphabet | Big golden block carries a clearly readable single red **A**; smiling green alligator peeks at upper right, George sits on the block. Tail is visible; alligator is mostly head/tail rather than peeking from the side. | Crisp / Vivid |
| 07 | Curious George Goes to the Hospital | Friendly patient in fluffy white pillow on mint blanket, red-cross pennant upper left, red jigsaw held at center. Tummy bandage is mostly hidden behind the puzzle in the render. | Crisp / Vivid |

## Pixel conversion and final selection

`python -m compute.pixel_batch` ran the existing deterministic local Icon Lab ladder:
**Soft, Balanced, Crisp, Crisp+ × Classic/Vivid**, 16 colors, 16×16 RGBA. All 56 outputs are
under `pixel-ladder/`. Every file was inspected as nearest-neighbor enlargements and as true
16px chips on light/dark fields. No model touched the final icons.

- **Soft** was too pastel for some fine details; **Crisp+** triggered the ladder's own
  over-darkening warnings on several chapters and erased faces/details in the dark navy
  examples. Neither was selected for a final.
- Balanced / Classic preserves the golden hat, red balloon and expression in chapter 1.
  Crisp / Vivid best separates bright small faces and outlines in chapters 2, 4, 6 and 7.
  Balanced / Vivid gave the best red-green-yellow and turquoise balance for chapters 3 and 5.

![Reviewed final icons enlarged with true-16 chips](review-sheet.png)

At 16px the simple silhouettes survive: hat + balloon; face + green palm; green rider on red
bike; white helmet/gold medal on navy; red diamond kite on cyan; gold A block; red-cross/red
puzzle hospital scene. The full-size sources carry more detail than these 16×16 finals can:
faces and props such as the bugle, medal, letter and jigsaw are intentionally simplified, and
the exact “tailless” character anatomy is not consistently respected by Perchance. This is a
successful technical/creative trial, not a claim of publication-ready character accuracy.

## Files, hashes and reproducibility

- `png-16x16/` — seven chosen friendly-named 16×16 RGBA final PNGs.
- `sources-selected/` — the seven recovered Perchance sources, original bytes preserved.
- `pixel-ladder/` — all 56 candidates, eight per chapter.
- `review-sheet.png` — enlarged final icons with true-size chips on warm/white/navy.
- `sources-gallery.png` — the seven generated source pictures together.
- `manifest.json` — selected stage/palette, reason, candidate and source hashes, final hashes,
  timestamps, generator notes. `reviewSheetSha256` records the final sheet.
- Export companion: `compute/export_perchance_icons.py`; work manifest and selection are in
  `runtime/perchance-curious-george-20261230/`.
- ZIP: `D:\Coding\curious-george-perchance-20261230.zip`.

The export copied candidates only after matching their recorded SHA-256 and decoded size/mode.
Post-test checks independently verify every final is RGBA 16×16, every source exists, the
ZIP contains the release, and nothing was applied to another system.
