# Pixel Art Lab — user guide

The Pixel Art Lab (**Pixel icons → Icon Lab** inside Michael Yoto Maker) is a
local studio for turning a book chapter into a deliberate 16×16 Yoto icon. It
handles four source illustrations, reference images, feedback-led rework, the
official pixel ladder, saved winners, and the separate card-replacement step.

This guide is about getting a **good tiny icon**, not just generating a pretty
512px picture.

## What you need

1. A running Michael Yoto Maker (`python server.py`, then open
   <http://127.0.0.1:8766/>).
2. Python packages from `requirements.txt` (`Pillow` and `numpy` drive the
   local pixel finisher).
3. **For new AI source illustrations:** a supported local image backend. The
   application does not bundle the multi-gigabyte model weights. Icon Lab uses
   MiniMax-H3-Image through `sd.cpp` when installed, otherwise
   Qwen-Image-Edit 2511 through ComfyUI. Missing models show a requirements
   message; pixel finishing and imported sources still work on CPU.

MiniMax-H3-Image is the preferred path. Put its three files in
`%USERPROFILE%\.yoto-maker\models\minimax-h3-image\` and the `sd-server.exe`
CUDA runtime in `%USERPROFILE%\.yoto-maker\tools\sd.cpp-cuda\`, or point
`ICONLAB_H3_MODEL_DIR` and `ICONLAB_SDCPP_DIR` at your own installation. The
files are:

- `minimax_h3_image_pruned-UD-Q2_K_XL.gguf`
- `qwen3vl_32b_minimax_h3-Q2_K_M.gguf`
- `minimax_h3_image_vae_fp16.safetensors` — the dedicated 24-channel image VAE
- `sd-server.exe` plus its CUDA DLLs

For the Qwen fallback, set `ICONLAB_COMFY_ROOT` to your ComfyUI folder (and
`ICONLAB_COMFY_PYTHON` if its Python is elsewhere). `ICONLAB_IMAGE_ENGINE` can
force `minimax_h3_image` or `qwen_image_edit`. H3-Image is a separate model
from the H3 video model; its weights have their own licence, separate from
MYM's MIT licence.

On the tested 8 GB RTX 3070, reference-guided H3 generation at 512px/six
steps took roughly 70 seconds per source. A four-source set therefore takes
several minutes. The worker runs one job at a time. **Keep model warm** is off
by default; turn it on only when you plan several jobs back to back.

## The workflow: Sources → Icons → Final

### 1. Open a book and choose a chapter

From Home, My Cards, or Yoto Library, open **Pixel icons**. The studio opens on
**Choose a book**. Pick an existing book or use **Pick books from Yoto library**
to add one. Import only reads the card; it creates local chapter projects and
snapshots each original icon without changing Yoto.

Select the chapter you want. The heading shows its identity and the three
stages:

- **Sources** — choose the illustration to pixelise.
- **Icons** — compare the pixel treatments.
- **Final** — inspect the chosen icon on the real card and decide what to save
  or publish.

If you are working through a whole book, select its chapters with the
checkboxes and press **Load selected**. This queues four sources for chapters
that do not already have a complete set and skips cached work. Generation is
manual-friendly: returning to the book later remembers each chapter's stage.

### 2. Ground the picture in the actual story

Before generating, look at what the chapter actually contains. The best
evidence is, in order:

1. Official interior art or saved page scans for that exact story beat.
2. Page-specific reading notes tied to the real narration or page.
3. The actual per-chapter transcript or digest.
4. A cover, blurb, or title — theme only, not proof of what a character looks
   like.

Saved research/transcripts in the configured Icon Foundry archive can supply a
grounded brief automatically. You can also add your own images to **References**
by dropping them, pasting, browsing, or adding an image URL. Use **Crop / zoom**
to keep the part that matters.

For a tool-using agent such as Qwen, the new
[Art Research Tools](ART-RESEARCH-TOOLS.md) provide `web_search`, `art_search`,
`art_inspect_page`, `art_fetch`, `art_contact_sheet` and `iconlab_attach_art`.
They search Wikimedia Commons, Open Library, Google Books, general web images,
and optionally Google Images (with Programmable Search keys), download real
full-resolution candidates with provenance, and attach only what the agent
explicitly chooses. The old local Qwen3-VL-8B critic/auditor is retired; no
audit model is loaded or consulted.

Useful reference habits:

- Give a character reference the **character likeness** role and **must use**
  importance, with a short note saying what to copy *and what to ignore*.
- Crop out speech boxes, titles, borders, and unrelated figures first.
- For a pure object emblem, a text-only generation is valid when the backend
  supports it (H3 does). You do not need a random cover.
- Pause irrelevant references. Do not feed a typographic audiobook cover as
  character art: the model may copy its lettering and invent a generic person.

### 3. Decide one idea before generating

Write the icon as one plain noun or one very legible action. Aim for the beat a
child would remember, not the whole plot.

Strong starting points:

- one distinctive prop with a simple silhouette;
- one animal or face with big readable shapes;
- a single strong action with a clear diagonal;
- two subjects only when their relationship is the point and they have clearly
  different colours and silhouettes.

Risky choices:

- a generic smiling protagonist for every chapter;
- a crowd, full feast, landscape, or tiny scenery inside a 16px square;
- lettering, signs, labels, speech bubbles, numbers, or words that need reading;
- tiny chains, keys, fingers, ornaments, or facial detail that collapses into
  noise.

Prefer a clear saturated subject against a contrasting simple background. At
16px, silhouette and local contrast matter more than painterly detail.

### 4. Generate four sources and choose by eye

Press **New set of 4** (or **Make sources**). H3 returns four different
compositions, usually A–D. Treat them as candidates, not as a ranking. Look at
each one large first, then at tiny size:

**Semantic check — does it show the right thing?**

- correct character, species, outfit, colour, count, and key prop;
- no duplicate hero or extra animal from a reference;
- no gibberish text, logo, caption, watermark, or panel grid;
- important subject not cropped off;
- two similar characters remain distinguishable.

If a raw has the wrong subject or idea, reject it. A wrong picture should not
be palette-mapped into a winner just because it looks attractive. Keep the old
set as history and generate a different direction.

**When almost right, rework once with a specific note.** Click **Rework with
notes** and say what to keep and what to change — for example: “Keep the blue
ghost and white head-cloth. Make the chain ordinary large gold oval links only;
remove the box and key. Make both the face and the links much larger. No
second character.” Old versions remain.

If the whole idea is too busy at 16px, simplify the idea or switch to a
grounded alternate. Do not spend many rounds polishing an unreadable concept.

Click the source you want to carry forward. Then press **Make icon options →**.
Only the selected source is pixelised, and only on that explicit action.

### 5. Choose a pixel treatment at real icon size

For the chosen source, Icon Lab builds the official ladder. Each tile shows a
large nearest-neighbour enlargement and true 16px previews on warm, light, and
dark backgrounds.

| Sharpness | Character | When it helps |
|---|---|---|
| **Soft** | softer, blended palette mapping | can hold a complex face or a chunky multi-colour silhouette together when sharper modes shred it |
| **Balanced** | midpoint between soft and crisp | often saves small faces, warm patches, or thin outlines without going blurry |
| **Crisp** | direct block-majority downsample | usual starting point for flat, bold, saturated art; not an automatic winner |
| **Crisp+** | adds ink/dark-edge emphasis | inspect carefully; it often darkens suits, faces, outlines, or whole backgrounds |

Each is available in:

- **Classic** — natural median-cut colours; usually better for whites, creams,
  snow, pastel or intricate multi-colour pictures.
- **Vivid** — warmer, more saturated palette and gentle lift; makes gold, red,
  green, and other lively colours pop, but can shift white/cream toward peach
  or darken pale areas.

The labels are options, not a ranking. Ask:

- Can I name the subject at a glance without the title?
- Does the main silhouette separate from its background?
- Do the key prop, expression, or face survive?
- Do two similar figures remain distinct?
- Do the colours still say something, or is it checkerboard noise?
- At actual 16px, does it read on warm, white, **and** dark fields?

Choose the best read, not the highest sharpness number. Crisp is a good first
look. Balanced or Soft can legitimately win when Crisp destroys a face or a
chain. Classic can beat Vivid when a white object turns peach. Crisp+ warnings
are clues, not vetoes: look at where the darkness lands.

### 6. Finish, save locally, publish separately

Clicking an icon tile sends it to **Final**. Final shows:

- the enlarged winner;
- the old and new icon at actual 16px on a card preview;
- the exact chapter/card identity;
- a short status for the stage and palette used.

At this point you have chosen a local winner. Open **Saved choices** and press
**Save choices** to keep the chosen icons in the local tray. A saved choice
survives reloads and is grouped by book. This is **not** a Yoto write.

Changing a winner preserves the old one in history and clears only that
project's current acceptance; accept again after you are satisfied.

If you do not want to use the result, choose **Keep original** or simply leave
the project without approving a replacement.

> **Publishing is separate and explicit.** The Icon Lab overview shows three
> plain counts: **On Yoto cards**, **Ready to publish**, and **Card not live yet**.
> **Publish ready icons…** lists the exact live cards and chapters that will
> change, requires a confirmation tick, and is the only batch path that writes
> real card icons. It backs up the old card state and icon before each write;
> icons with a local backup offer **Restore previous icon**. Icons already on
> a card are verified by PNG SHA-256 and shown as on-card, not re-uploaded.
> A saved icon with no live card is shown as waiting and is never sent to a
> guessed destination. Normal curation, saving choices, browsing or exporting
> a handoff never publishes anything by itself.

### 7. Safe generation: nothing starts just because you looked

- Adding books from the Yoto library is an **import only**. The dialog says so,
  and the batch importer returns without calling the book queue.
- The old sidebar tick-boxes, **Load selected** button, book queue strip and
  keep-warm switch are gone from the studio. The backend queue remains for
  explicit compatibility/operator calls, but the normal UI never invokes it.
- Opening a book or chapter is read-only. It never calls autofill, generate,
  refine or queue endpoints.
- **Generate new sources…** opens a confirmation naming the one chapter. Only
  **Start generation for this chapter** submits the job.
- **Reject icon** and rejecting a source only mark that item. They no longer
  launch a replacement job behind the same click. A rework starts only after
  entering notes and pressing **Start rework job**.
- Stopped bulk jobs are kept as audit history but dismissed from the active
  studio, so they do not reappear as paused work or resume accidentally.

## A practical quality checklist

Before calling a set done:

- [ ] Every icon belongs to the exact requested card and chapter identity.
- [ ] Each icon has a one-sentence story beat; icons for adjacent chapters say
      something different rather than repeating the same face or ghost.
- [ ] The chosen raw passes the semantic check: correct subject, count,
      colours, key prop, no stray text or extra characters.
- [ ] The raw is recent and its parent/feedback/reference provenance is saved.
- [ ] The chosen 16px option was inspected enlarged **and** at 1× on warm,
      light, and dark fields.
- [ ] Repeated characters use the same visual character card: consistent coat,
      colours, proportions, and accessories.
- [ ] A second similar character is distinguishable by colour, size, or
      silhouette.
- [ ] The set has a deliberate look: for example, distinct palettes for a
      sequence of spirits, with one or two strong non-character emblems to keep
      it from becoming six stock portraits.
- [ ] The chosen winner equals the accepted winner in the local tray.
- [ ] `approval` is empty and `applies` is empty unless you deliberately
      approved and published that exact icon.
- [ ] History was kept: old raws, old candidates, old winners, and originals
      remain available; nothing was overwritten to tidy up.
- [ ] The final report is candid: some icons read strongly at 16px, others are
      softer or more abstract. Do not call every result perfect.

## Common problems and what to try

| Symptom | Likely cause | Better move |
|---|---|---|
| Gibberish letters, logos, or actor faces | typographic cover or text-heavy page used as a character reference | pause/crop that reference; use clean character art or text-only generation |
| All four sources are generic smiling portraits | brief or template is too portrait-driven | make the brief about one specific action/object from the chapter, not a generic mascot |
| Wrong colours or completely different character | text-only brief guessed the look, or wrong reference | find real art from the right edition/character and crop it cleanly; state exact colours and outfit |
| Attractive raws all become colour soup at 16px | idea has too many characters or tiny props | simplify the motif, enlarge the hero, raise contrast, or choose a different grounded beat |
| A chain/prop vanishes even in Crisp | prop is thin or made of tiny separate pieces | redesign it as a few large shapes; use a single ordinary chain or silhouette rather than many attachments |
| Eyes or face disappear | Crisp/Crisp+ over-simplified | compare Balanced and Soft; check Classic vs Vivid; rework the raw larger/simpler |
| White snow/cream turns peach | Vivid warm palette lift | try Classic at the same sharpness |
| Dark costume/background turns into a black blob | Crisp+ ink emphasis or very low contrast | reject Crisp+ if it loses separation; try Balanced/Crisp Vivid or lighten the backdrop in a new source |
| Extra companion/animal appears | reference contains that companion or prompt is vague | crop it out; say “one subject only”; put unwanted things in the avoid guidance; rework once |
| Job seems slow | local model loading or normal generation time | leave it running; check the job status/queue. Do not queue a duplicate for the same chapter |
| Worker appears stuck after crash | interrupted resumable job | restart the app if necessary, inspect the job, and resume the interrupted job rather than creating a replacement |

## Privacy, history, and limits

- Projects, raw sources, candidates, uploads, and history live under
  `%USERPROFILE%\.yoto-maker\iconlab\` (override with `ICONLAB_DATA`). Research
  archive locations can be changed with `ICONLAB_ICONLIB` / other `ICONLAB_*`
  environment variables.
- Icon Lab makes no hosted AI call. Reference uploads and prompts stay on the
  local machine. Model downloads and their licences are the user's
  responsibility.
- Choices and candidate ladders are deterministic and local. An image raw is
  never an icon until it has passed the pixel finisher.
- Automatic grounding is an aid, not authority. Archive transcripts may be
  partial, captions can be incomplete, and an automatic story summary can pick
  the wrong beat. Check the scene yourself and override weak briefs.
- The Qwen critic is gone. Review is direct visual inspection by the user or a
  tool-using agent. Web research is explicitly a lead, not proof: verify the
  exact subject, edition and reuse rights on the source page.
- The measured example in the project history: a literal “cash-boxes, keys and
  weights” chain looked rich at 512px but became blobs at 16px. Replacing it
  with a plain heavy chain of large oval links made the idea readable. Another
  chapter's automatic brief chose a closing hooded-phantom sentence and
  duplicated the next chapter's image; restoring that chapter's own joyful
  green giant fixed both the story accuracy and the set's variety.

Good results come from **grounding, one clear idea, honest reference crops,
real comparison at 16px, and knowing when to redesign rather than polish**.
