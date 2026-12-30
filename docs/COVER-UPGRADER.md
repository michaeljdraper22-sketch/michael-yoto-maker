# AI Cover Upgrader

**What it is.** A manual-source cover workflow for the pictures *you* choose. Drop images onto cards in **Sheet Studio**, save the **`.mym`**, then drop that save (or raw images) into **Cover Upgrader**. Each card is rendered from your own composition, sent to an image model with the same portrait prompt the other person used, and returned as a full-bleed **720 × 1141** JPEG with a title and author.

It is the opposite of Cover Art Lab's catalogue search: no automatic cover retrieval, no triage queue, no Yoto publish. The source is yours; the model finishes it.

---

## The workflow

### 1. Pick your images in Sheet Studio

1. Open **Sheet Studio**.
2. Drag all the images you want onto cards (or paste / use **Choose image**). One image fills a card edge-to-edge; drop several at once and they fill consecutive cards.
3. Crop, arrange, add text if you like. The saved `.mym` captures the whole sheet as you see it.
4. Press **Backup** to download the editable `.mym` save.

**Shortcut:** the **Upgrade covers** button in Sheet Studio's top bar sends the current project straight to Cover Upgrader without saving/re-uploading.

### 2. Drop the save into Cover Upgrader

Open **Cover Upgrader** in the left rail, or go to `#/coverupgrade`.

- Drag the **`.mym`** file anywhere onto the page, or click the drop zone to choose it.
- **A card-sheet PDF works as a fallback.** Drop the PDF exported from Sheet Studio (**Save PDF / JPG → PDF**). The server rasterises it at 300 dpi, finds each portrait card on the white sheet, trims the rounded corners, and returns all cards as 720 × 1141 sources. There is no OCR, so a PDF's titles/authors arrive blank — type them in before upgrading. **Prefer the `.mym`:** a PDF only contains the cropped/exported cards, while the `.mym` lets Cover Upgrader use the full original artwork behind an untouched card.
- You can also drop ordinary images (JPG / PNG / WebP), or add another `.mym` to the same batch.
- Every non-empty card becomes one source. If the card just holds **one untouched, full-frame image** (the usual drop-and-save staging case), Cover Upgrader sends the **original full image** from the `.mym`, not Sheet Studio's cropped card — so the model sees the whole artwork, including parts outside the card crop. The source label says `full image`. If you have arranged several layers, added text/shapes, or zoomed/cropped/filtered the image, the card is rendered from its layers at 720 × 1141 so your designed composition is what the model receives (`card render`). Drop an image straight into Cover Upgrader and it is cover-fitted into the portrait card as a quick path.
- The **Title** and **Author** fields are prefilled when the card has that metadata (e.g. atlas cards, or image layer titles from a filename). They are editable. Names at the bottom show where each image came from (`sheet-01 · card 2`, etc.).
- The optional **Art direction** field is your chance to name the scene/mood you want ("warm sunset train station, keep the red umbrella"). It is passed to the model.

  **Art direction is the difference between a clean-up and a reimagining.** With the field blank, the local model stays close to the picture you supplied: it cleans the lettering, drops publisher badges and extends to full bleed. Add a scene or mood and it repaints the world around your character — in a local probe, the same source became a glass-roofed station with a bench, train and prop detail when the note asked for it. For a bolder transformation without a specific scene, try *"Reimagine as a richly painted storybook scene, keeping the character and props."*

  The **Add reimagining note** button fills any blank Art direction fields with a storybook-reimagining prompt in one click; edit or clear it per image afterwards.

A batch can hold up to **60 sources**. The default is **1 candidate per image**; you can ask for 2 or 3.

### 3. Choose the engine & typography

Open **Engine & typography** above the drop zone. Settings are saved on this PC.

| Engine | Cost | Speed | Quality | Notes |
|---|---|---|---|---|
| **Local Qwen-Image-Edit 2511** | Free | The first run includes model start-up (about 1–5 minutes on the development machine); warm covers took about 50 s each — a small batch finished in under two minutes | Very good in a probe: it turned a square audiobook cover into a full station scene with clean hand-drawn style, correct title and author | Uses the existing local ComfyUI runtime; one job at a time; needs enough free GPU memory. If Icon Lab is using the GPU, wait for it to finish. |
| **Gemini image editing** (`gemini-3.1-flash-image`, Nano Banana 3; or `gemini-3-pro-image`, Nano Banana Pro) | Pay-as-you-go API: roughly $0.05 per 2K Flash Image, ~$0.134 per 2K Pro | Seconds per cover | Frontier quality and strong lettering | Needs your own Gemini API key (Google AI Studio → API keys). Paste it under Engine settings; it is stored in your local MYM config, never shown back, and only sent to Google's API. |
| **Auto** | — | — | Picks Gemini if a key is saved, otherwise Local Qwen | Default. |

**Typography:**

- **Model lettering — friend prompt** *(default)*: the instruction begins with the friend's exact text: *"Portrait card. Render the book title in large, legible lettering, centred near the top, with the author's name beneath it in smaller lettering. Artwork fills the rest of the card. No logos, badges or other text."* The app then supplies the exact title/author, a reference instruction and your optional art direction. Best match to the examples; the model draws the lettering.
- **Textless art + precise typesetting**: asks the model for full-bleed art with no lettering and a calm top band, then Pillow sets the title and author in a serif with a soft scrim and dark outline. Use this when a long series title, apostrophe, volume number or brand name comes out wrong, or when you want guaranteed exact text. Requires each card to have a title.

### 4. Upgrade and review

Press **Upgrade N covers**. Progress is saved; you can leave the page and reopen the batch from **Recent batches** (or the URL `#/coverupgrade/<batch-id>`).

- Each finished card shows the source thumbnail and the candidate(s).
- Click a result to choose it and preview it full size. The chosen candidate gets the amber ring and is the one sent to Sheet Studio.
- **↓** on a candidate downloads that single JPEG.
- **Download all (ZIP)** contains every finished candidate as `masters/NNN_Title_a.jpg`, plus `manifest.json` and a README.
- **Retry failed** reruns only the failed cards, keeping finished ones.
- **Open results in Sheet Studio** replaces the current Sheet Studio project with one full-bleed card per finished cover (using the page/card template from your source project, up to 9 per sheet), so you can Save PDF / JPG or Backup `.mym` normally. It asks before replacing a project with designs.
- **Open in Cover Art Lab** (batch view) imports the chosen candidate for each finished card as its own Cover Art Lab project, already marked **Chosen for print**, with one "Cover Upgrader original · full-bleed AI cover" treatment. It opens the lab on the **Chosen** filter; newly imported projects sort to the top of the lab board. Importing the same master again returns the existing project (no duplicates).
- **Send to Cover Art Lab** (staging view) does the same for already-finished 720 × 1141 covers without running AI — for example, drop a saved upgraded `.mym` back into Cover Upgrader and press this. Source images that are not yet 720 × 1141 are refused with a message to press **Upgrade covers** first. This is the path for re-opening a finished `.mym` in Cover Art Lab.
- **New batch** starts over; the old batch stays in Recent batches. **Delete batch** removes that batch and its files from this PC after a confirmation (not available while it is running).

Nothing is auto-accepted, auto-published, uploaded to Yoto or written into Cover Art Lab. A generated cover is a **new interpretation for personal printing**, not a publisher edition.

---

## Where files live

| What | Where |
|---|---|
| Batches, sources, raw local output, results, exports | `%USERPROFILE%\.yoto-maker\coverupgrade\` (`batches/up-…/batch.json`, `sources/`, `results/`, `raw/`) |
| Worker log | `%USERPROFILE%\.yoto-maker\coverupgrade\worker.log` |
| Engine settings & Gemini key | `%USERPROFILE%\.yoto-maker\config.json` → `coverupgrade` |
| Local Qwen runtime | Your ComfyUI checkout (set `ICONLAB_COMFY_ROOT` if it is not in the default location) + `%USERPROFILE%\.yoto-maker\iconlab\runtime\comfy` (same one Icon Lab uses) |
| Code | `service/coverupgrade.py`, `js/coverupgrade.js`, `css/coverupgrade.css`, tests `tests/test_coverupgrade.py` |

Override the data folder for tests with `COVERUPGRADE_DATA`. Set `GEMINI_API_KEY` or `GOOGLE_API_KEY` in the environment if you prefer not to store a key in config.

---

## API surface (all local)

| Method & path | Purpose |
|---|---|
| `GET /api/coverupgrade` | Settings (key only as a boolean), recent batches, engine list |
| `POST /api/coverupgrade/settings` | Save provider/model/typography/candidates/key (`clearGeminiKey` to remove) |
| `POST /api/coverupgrade/import-pdf` | Rasterise a Sheet Studio card-sheet PDF at 300 dpi and return its cropped cards as data URLs for staging |
| `POST /api/coverlab/import-originals` | Bulk Cover Art Lab admission: create one chosen-original project per finished 720 × 1141 data-URL master; idempotent by image hash |
| `POST /api/coverlab/import-original` | Single-master version of the same Cover Art Lab import |
| `POST /api/coverupgrade/batches` | Create a batch from `items:[{title,author,note,data,sourceLabel}]` + optional `template` |
| `GET /api/coverupgrade/batches/<id>` | Batch status, counts, results with local URLs |
| `POST /api/coverupgrade/batches/<id>/run` | Start/retry (`onlyFailed:true`) with provider/typography/candidates |
| `GET /api/coverupgrade/batches/<id>/source/<n>` | Staged source JPEG — the full original image for a simple `.mym` card, or the 720×1141 rendered card for a composed/cropped one |
| `GET /api/coverupgrade/batches/<id>/result/<n>/<a\|b\|c>` | Final 720×1141 JPEG |
| `GET /api/coverupgrade/batches/<id>/export` | ZIP of finished candidates + manifest |
| `DELETE /api/coverupgrade/batches/<id>` | Delete a batch folder when not running |

No endpoint accepts an arbitrary filesystem path; batch ids and result ids are validated before any file is served.

---

## What the model receives

**Model lettering (default).** The prompt opens with the friend's exact sentence, then adds only the facts that sentence omits:

```
Portrait card. Render the book title in large, legible lettering, centred near the top,
with the author's name beneath it in smaller lettering. Artwork fills the rest of the card.
No logos, badges or other text. The title is exactly "…". The author is exactly "…".
Use the attached image as the artwork reference. Keep the main character(s), costume,
props and illustration style clearly recognisable; repaint and extend the artwork into
one seamless full-bleed portrait illustration. Remove any publisher banners, badges,
series marks, narrator credits and other clutter from the reference. [Art direction…]
```

For a simple `.mym` card, the **full original image** is sent whatever its shape. The local engine fits portrait-ish sources (aspect 0.58–0.72) directly to its 640 × 1024 working canvas; square or landscape sources — and strongly tall artwork — are placed on a soft colour-matched ambient portrait guide, and the prompt tells the model the soft top/bottom strips are placeholders to repaint. A composed/cropped card is rendered at 720 × 1141 and fitted directly. Gemini receives the same source directly. When using the hybrid textless mode on a square/landscape crop, give it a text-free crop (the app's ambient guide note is then included automatically).

**Textless + typesetting.** The prompt asks for a textless full-bleed portrait recomposition, preserving the subject and style, with a calm top band. Pillow then draws the title/author over a gentle top scrim, with a cream serif, dark outline and drop shadow.

---

## Limitations & expectations

- **Local model speed:** the first cover in a run includes starting ComfyUI/loading the Qwen model and can take several minutes; later covers in the same batch are faster. In this session a cold single probe took about 5½ minutes including model initialisation, while the app batches after warm-up ran a 2-cover batch in 112 s and a 1-cover art-directed `.mym` run in 68 s. Timings depend on the GPU and other jobs. Do not queue a 30-cover local batch if you need it in five minutes — use Gemini for speed or run small batches.
- **GPU contention:** local Qwen needs the same GPU as Icon Lab. The app refuses local runs when less than ~2.6 GB VRAM is free (message explains); wait for Icon Lab or choose Gemini.
- **Model lettering is not guaranteed.** It is excellent on short titles in the probe, but small text, long collection titles and volume numbers can be misspelled or rearranged. Use the preview and switch to typesetting for those. No cover is auto-accepted.
- **Local lettering is unpredictable on dense or low-resolution covers.** Probes with square picture-book covers and detailed illustrated chapter-book covers produced garbled author names, leftover logos or a bottom blur band. **Textless art + precise typesetting** avoids model-lettering errors: give it a text-free artwork crop and an art-direction note so the model repaints the scene; Pillow then sets the exact title/author. Gemini is stronger at native lettering. No cover is auto-accepted.
- **Output is 720×1141**, fitted from the model result. Local output is generated 640×1024 then resized; Gemini can return larger 2K/4K art.
- **Not official editions.** Character likeness is prepared by the model from your reference; results are new illustrations for personal printing. Rights in any source art remain with its creators. Do not redistribute or imply publisher endorsement.
- **Metadata is not magic.** For a `.mym`, titles/authors come from layer metadata (`title`/`author`, then image layer name, then a text layer). For raw files, the filename becomes the title. Check or edit those fields, especially for a long series title.
- **60 cards per batch**, 3 candidates max; 30 recent batches in the list. Old batches stay on disk until deleted.

Model output still needs visual review: lettering, character likeness and edge quality vary by source. The local engine can produce strong results without a subscription, but no result is a guarantee for every input.
