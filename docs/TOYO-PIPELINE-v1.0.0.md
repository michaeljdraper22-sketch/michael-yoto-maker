# TOYO Maker v1.0.0 — audiobook/track → grounded idea → Perchance → Yoto pixels

## What this is

`toyo-audio-pipeline.yml` turns an authorized/public-domain recording into a portable pack of
finished **16×16 RGBA chapter icons**. It was built for the v1.0.0 release at
<https://github.com/michaeljdraper22-sketch/michael-yoto-maker/releases/tag/toyo-maker-v1.0.0>.

It is deliberately separate from the disposable-email/Dreamina signup assistant: that tool
remains in its own project for later account-provisioning jobs and none of its credentials,
email providers or cookies are part of TOYO Maker.

## Four GitHub Actions jobs (with artifact boundaries)

All four run on GitHub-hosted Ubuntu runners for one manual `workflow_dispatch`.

1. **`transcribe`** — installs FFmpeg and local `faster-whisper`; reads either one public HTTPS
   `audio_url` or a `tracks_json` list; downloads each authorized/public-domain input inside
   the job; transcribes on CPU (`base.en`, int8 by default); records timestamped segments and
   source hash; deletes raw audio before uploading `toyo-transcripts-<run_id>`.
2. **`research`** — downloads only that transcript artifact. A keyless public text-model
   request (`https://text.pollinations.ai/openai`, model alias `openai`; retry/back-off respects
   its anonymous 45-second rate limit; `TOYO_LLM_URL`, `TOYO_LLM_MODEL`, `TOYO_LLM_API_KEY`
   can override with another OpenAI-compatible provider) analyses each track's words, themes
   and concrete visual moments and proposes search queries. Wikipedia and DuckDuckGo are queried for public reference snippets; every
   source URL/title/snippet is saved. A second grounded request writes one per-track
   `imageIdea` and a concise flat-vector icon `prompt`. Search/transcript content is marked
   untrusted and never executed. Output: `toyo-research-plan-<run_id>`.
3. **`generate`** — downloads only the plan. Opens the public
   `https://perchance.org/ai-text-to-image-generator` site through an ordinary Playwright
   Chromium browser under `xvfb-run`, with **no fingerprint spoofing, stealth plugin or
   verification bypass**. It fills the researched prompt, selects the same **Flat Style Icon**
   and **Square** controls used for the successful Curious George trial, clicks generate, and
   recovers the actual `data:image/jpeg;base64,...` pixels from Perchance's image frame.
   Output artifact:
   `toyo-perchance-sources-<run_id>` including source hashes and generation metadata.
4. **`pixelate`** — downloads plan + actual recovered pixels. Reuses the deterministic local
   `compute.pixel_batch` Icon Lab ladder (Soft/Balanced/Crisp/Crisp+ × Classic/Vivid, 16
   colours), writes all eight candidates per track, then selects the configured
   `pixel_treatment` (default **Balanced / Vivid**). Verifies every chosen file is literally
   16×16 RGBA and its SHA-256 matches the recorded candidate. Output artifact:
   `toyo-icons-<run_id>` with final icons, selected sources, full pixel ladder, contact sheet,
   manifest and ZIP.

No job publishes to Yoto or changes a card. Approval/publishing remains an explicit later step.

## Dispatch contract

GitHub UI → Actions → **TOYO audio -> Perchance -> Yoto icons** → Run workflow, or:

```powershell
$tracks='[{"title":"The Fox and the Leopard","url":"https://archive.org/download/aesop_fables_volume_eleven_librivox/fables_11_07_aesop_64kb.mp3"}]'
$tracksB64=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($tracks))
gh workflow run 475202977 -R michaeljdraper22-sketch/michael-yoto-maker --ref main `
  -f "title=Aesop's Fables, Volume 11" -f "author=Aesop" -f "tracks_b64=$tracksB64" `
  -f language=en -f whisper_model=base.en -f pixel_treatment=balanced-vivid
```

Inputs: `title`, `author`, `audio_url` or `tracks_b64`, `language`, `whisper_model`,
`pixel_treatment`. A run can accept up to 8 tracks (increase `--max-tracks` deliberately).
`tracks_b64` is base64 of a UTF-8 JSON array with `title` and `url`; it avoids CLI quote
mangling seen with raw `tracks_json` dispatch. `tracks_json` is also accepted by the CLI. HTTPS only. The script removes downloaded
audio before artifact upload.

## Privacy and authorization

This repository is public. Actions logs, inputs and uploaded artifacts from a public run must
be treated as public. Only original, public-domain, or explicitly licensed/authorized audio may
be submitted. Do not put private audiobook files or signed/private media URLs in workflow
inputs—use a trustworthy private fork/runner or an authorized public URL. Transcripts and
generated artwork are saved to run artifacts for 14 days; remove them through repository
artifact administration if needed. The pipeline does not commit or publish per-run media to a
release; release publishing of this software was a separate maintainer action.

### External-service boundary

Perchance is a third-party free service protected in front by Cloudflare. The official Image
website and keyless official API are both protected by Cloudflare; an unattended GitHub runner
may receive a Turnstile challenge or an empty/delayed response. The pipeline **fails closed**
with a screenshot/diagnostic and never bypasses the checkpoint. If admitted, it proceeds
normally; if not, Perchance generation requires a
normal manually verified browser session or an authorized gateway outside this public
workflow. The other stages are independent and produce inspectable artifacts. No claim of
successful live GHA Perchance generation is made unless the run is green end to end; see the
release validation record for the actual dispatched result.

## Local/offline checks

```powershell
python -m py_compile compute/toyo_pipeline.py
python -m unittest tests.test_toyo_pipeline -v
python tests/test_pixel_batch.py
```

## Evolution after the Curious George trial

The earlier trial generated chapter illustrations by hand-driving Perchance in a normal
browser, recovering base64 images from the frame, and reviewing the 56-candidate pixel ladder
manually. v1.0 keeps those proven settings and the same local Icon Lab math, but makes the
inputs general (audio/tracks), replaces hand research with transcript→reference→prompt jobs,
and makes final pixel selection a named workflow parameter. The hand-run Curious George
deliverables remain unchanged as provenance of the design choices.
