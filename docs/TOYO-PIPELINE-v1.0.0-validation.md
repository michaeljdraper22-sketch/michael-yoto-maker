# TOYO Maker v1.0.0 — live GHA validation record

Test title: **Aesop's Fables — The Fox and the Leopard and The Miser**.
Two public-domain LibriVox recordings (about 53 s and 101 s) from Aesop's Fables, Volume 11,
served by Internet Archive. The workflow was dispatched on `main` with
`pixel_treatment=balanced-vivid` and `whisper_model=base.en`.

## What was proven in GitHub Actions

The successful first two jobs of the latest run produced real artifacts from the two public
recordings:

- **Whisper CPU transcription:** `base.en` on Ubuntu completed both tracks. The saved
  transcript artifact contained timestamped speech and the complete text (491 characters for
  *The Fox and the Leopard*, 1,091 for *The Miser*), with durations **53.19 s** and **101.04 s**.
- **Understanding + research + idea generation:** the keyless text model returned structured
  JSON. It identified the first fable as a fox/leopard beauty-and-cunning boast and proposed an
  orange fox facing a proud spotted leopard. It identified the second as a miser whose buried
  gold is stolen and replaced with a brick, and proposed a sad little miser, gold and red brick
  on brown earth. Four public reference results per track were recorded (DuckDuckGo results
  including LibriVox, Library of Congress Read.gov and an Aesop text page).
- The outputs were handed between jobs as downloaded artifacts, not via local files. Raw audio
  was deleted in the transcribe job before its artifact upload.

## External Perchance boundary — not passed on hosted runners

The complete four-job run was attempted repeatedly. Once transcription and research worked,
the browser generation job was attempted both through Perchance's documented official
Image API and through its ordinary website UI, using installed Chromium under Xvfb:

1. **Official Image API / callbacks:** run `52899896273`. The Playwright page reached
   `https://perchance.org/perchance-ai-api` with title **“Image API ― Perchance”**, so the
   initial gate passed. A `https://perchance.org/perchance-ai-api?...` iframe was appended to
   that origin with prompt/id/resolution/guidance parameters and a `postMessage` listener.
   No image reply arrived within the bounded **180 s** wait. The job failed closed with a
   timeout. This is not evidence the API is broken generally; the exact embed handshake was
   not verified on a successful GHA response.
2. **Ordinary generator website:** run `52901110615`. Playwright opened
   `https://perchance.org/ai-text-to-image-generator` and waited up to 90 s for the textarea
   and generator controls. The runner did not render the UI and the job failed closed with
   `Perchance generator UI did not render in the ordinary GitHub runner browser; external
   verification gate or service failure.` A debug screenshot/page dump is saved to the
   `toyo-perchance-sources-<run_id>` artifact on failure for inspection.

No Turnstile/CAPTCHA bypass, stealth/fingerprint spoofing, proxy, or challenge grinding was
added. The same Perchance settings did work in a locally controlled normal browser for the
Curious George trial (seven illustrations and 56 pixel candidates); that successful work
remains in `deliverables/curious-george-perchance-20261230/`.

## Other real failures found and fixed during validation

| Run | Result | Cause / action |
|---|---|---|
| `52898053792` | Failed at dispatch parse | `gh -f tracks_json=...` stripped inner quotes. Added base64 UTF-8 track manifest input; dispatch uses `tracks_b64`. |
| `52898289185` | Transcribe failed | faster-whisper passed `metadata_errors` to installed PyAV, which rejected it. Decode the ffmpeg-produced PCM16 WAV with stdlib `wave` + numpy float32 and pass that documented array input to `transcribe`. |
| `52899106820` | Transcribe **passed**, research setup failed | Pinned download-artifact SHA was not a real v4.1.8 commit. Corrected pin to `fa0a91b85d4f404e444e00e005971372dc801d16`. |
| `52899431989` | Transcribe **passed**, research call failed | GitHub Models returned a 200 response with an empty body from the Actions token in this environment. Switched default to keyless Pollinations text endpoint with 45-second anonymous rate-limit backoff; optional OpenAI-compatible override remains via env. |
| `52899896273` | Transcribe + research **passed**; generation failed | Official Perchance API iframe produced no image callback within 180 s. |
| `52901110615` | Transcribe + research **passed**; generation failed | Ordinary website UI did not render on GitHub's hosted runner within 90 s. Fail-closed diagnostics added. |

## Release status

v1.0.0 is published as the working, tested **GHA orchestration build** with the documented
external Perchance eligibility boundary—not as a claim that a hosted GHA run completed image
generation. The transcribe and grounded-research jobs are proven live on GitHub Actions.
Pixelation is the repository's previously proven deterministic CPU pipeline and is wired as
job 4 to consume the recovered source artifact; it was not reached by the hosted run because
job 3 failed closed. To complete an icon pack when Perchance admits the runner, simply rerun
the workflow; when it does not, use a human-verified normal session to generate from the
published `plan.json` prompts and feed recovered pixels to the pixel ladder.
