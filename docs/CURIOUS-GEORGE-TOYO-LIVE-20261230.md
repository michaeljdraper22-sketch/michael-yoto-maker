# Curious George — fresh live chapter-icon run

**Date:** 2026-12-30 · **Run:** `curious-live-20261230` · **Status:** 7 of 7 chapter icons
finished and locally verified. No Yoto card, approved icon, or live state was changed.

This is a new run built from fresh inputs. It did not consult or reuse an earlier Curious George
plan, prompt, transcription, raw model output, icon, manifest, or report.

![All seven finished chapter icons](curious-george-toyo-live-20261230/review-sheet.png)

## Pipeline actually run

1. **Live source audio.** Read the owner's current Yoto card `eCkRG`, *Curious George: The Complete
   Adventures*, via `GET /content/eCkRG?playable=true`. The seven current chapter headers and
   durations (total **6,932 seconds**) came from that response. Downloaded only those seven
   owned chapter tracks, keeping signed URLs out of files and logs.
2. **Automatic speech transcription.** Transcribed every chapter afresh with local
   `faster-whisper base.en` on CUDA/float16: **1,155 timestamped segments**. Full transcript
   text stays private under `.state/curious-live-20261230/transcripts/` (ignored by Git and not
   uploaded). Public web summaries were checked only as background cross-checks.
3. **Read the recordings and authored directions.** Read all seven fresh transcripts, noting
   each story's opening setup, key repeated props, turning point and ending. The direction
   picks the strongest 16px-readable story moment for each chapter. See
   [fresh research and sources](../research/curious-george-live-20261230/README.md) and the
   complete [generation plan](../research/curious-george-live-20261230/plan.json).
4. **New Dreamina account via the developed GHA tool.** The new disposable-email
   `dreamina-signup-assistant` successfully provisioned and verified a new Dreamina account
   with a new Guerrilla Mail address, completed its birthday gate, and reached the real
   signed-in workspace. The account showed **zero credits**. Submitting the real chapter-01
   prompt on the default generator and on the new-account first-image task both returned an
   insufficient-credits message; the free-video shortcut led to a paid-plan offer. No
   purchase/subscription or credit workaround was attempted.
   After the owner asked to retry with another email, the same live flow successfully created
   and twice signed in a **second** new disposable-email account (`f***@guerrillamailblock.com`).
   Its workspace also showed **0 credits**. The blocker is therefore account/region eligibility,
   not a single unlucky address.
   I then re-examined alternative disposable providers. **Maildrop.cc** (public GraphQL inbox;
   account `c***@maildrop.cc`) and **TempMail.io** (fresh app-API inbox on `bwmyga.com`) both
   accepted real Dreamina signup, delivered the code, passed verification/birthday onboarding,
   and reached the signed-in workspace. Both also showed **0 credits**. Thus four working
   accounts across three working providers and both local and hosted-runner networks all
   produced zero-credit accounts.
   Mail.tm still returned no domains, Mail.gw was unreachable, 1secmail failed TLS, and
   DropMail's current free-token endpoint requires a captcha. The zero-credit result is not an
   email-domain problem among the API-friendly inboxes; no tested alternative recovered the
   Dreamina free grant.
   Finally, the owner independently tried a manual 10minutemail signup and also received no
   credits. Read-only inspection of all four saved Dreamina sessions showed the same assigned
   region on every account: `store-country-code=us`, `store-idc=useast5`,
   `store-country-code-src=uid`. Thus the server-side account region is US and is not the
   difference in this run. The live behavior now matches Dreamina's current “eligible unpaid
   accounts” wording: signup works, but the welcome/daily grant is not automatic for these
   newly created accounts. No VPN/region change, credit promotion abuse, or payment attempt was
   made.
   On the owner's final explicit request, one more complete fresh-account run was performed
   (`y***@guerrillamailblock.com`): account creation, verification, birthday onboarding and
   both fresh-profile sign-ins all succeeded, the assigned region was again US, and the home
   header still showed **0 credits**. No generation prompt was submitted on this final account;
   the prior real-prompt insufficient-credit evidence already established that zero balance
   blocks generation.
5. **Illustration fallback.** Because Dreamina would not render on the zero-credit account,
   the already-installed local **MiniMax-H3-Image** worker generated new source art for the
   seven freshly written briefs. Each chapter got two raw candidates. Chapter 05's first pair
   was too intricate for 16px, so a simplified second round was generated and reviewed.
   This is local-model art, **not** claimed as Dreamina output.
6. **Official pixel ladder + review.** Used `tools/iconlab_lean.py` against TOYO Icon Lab's
   local API to shortlist wins, render official eight-option pixel ladders, compare the enlarged
   finalists and true-16 chips on warm/light/dark, then choose one local winner per chapter.
7. **Verified export.** `compute/export_chapter_icons.py` re-read the seven chosen candidates
   and sources from the local API, checked each SHA-256 and 16x16 RGBA dimensions, wrote
   friendly chapter filenames, a polished review sheet, manifest and ZIP.

## Finished icons

| # | Fresh Yoto chapter header | Chosen treatment | Tiny read |
|---:|---|---|---|
| 01 | Curious George | Crisp / Classic | Huge golden straw hat + single bright red balloon on turquoise; tawny George peeks beneath the brim. |
| 02 | Curious George Takes a Job | Crisp / Classic | Orange paintbrush + emerald palm frond on deep teal, with George's big cream face. The apartment-to-jungle painting. |
| 03 | Curious George Rides a Bike | Balanced / Classic | Green show cap/coat, golden bugle, bright red two-wheeler with two navy wheels on yellow. Reads as a toy-like scooter at 1x more than a detailed bicycle, but the green bugler on wheels is clear. |
| 04 | Curious George Gets a Medal | Balanced / Classic | White round-bubble astronaut helmet, big round gold medal, tiny rocket and gold stars on navy. |
| 05 | Curious George Flies a Kite | Balanced / Vivid | Giant solid red diamond kite with plain yellow center and bow-tied red ribbon tail on turquoise; small tawny George hangs at lower left. Simplified round 2 fixed the first pair's noisy 16px mosaic. |
| 06 | Curious George Learns the Alphabet | Balanced / Classic | Golden toy block, one huge bold red capital **A**, monkey peeking from the top, green alligator at right. Only icon with a letter, and it is correctly drawn. |
| 07 | Curious George Goes to the Hospital | Balanced / Vivid | Smiling monkey patient against a white pillow under a mint blanket, holding one bright red jigsaw puzzle piece; small red medical cross. |

Files:

- [All-chapter review sheet](curious-george-toyo-live-20261230/review-sheet.png)
- [Manifest with hashes, winning candidate ids and directions](curious-george-toyo-live-20261230/manifest.json)
- Seven final 16x16 RGBA PNGs under [`curious-george-toyo-live-20261230/png-16x16/`](curious-george-toyo-live-20261230/png-16x16/)
- Full local release (also selected 512px fresh source art and report):
  `deliverables/curious-george-toyo-live-20261230/`
- Release ZIP: `D:\Coding\curious-george-toyo-live-20261230.zip` (17 files, 3,065,339 bytes,
  SHA-256 `f5eeba2805dbff83641e358143b835cdf66e1f30c5a02f31a8de469d245a4551`)

## Verification

- `tools/iconlab_lean.py --run curious-live-20261230 verify-all`: **OK 7/7**. Every chapter
  has a done job, two saved raw illustrations in its latest round, a shortlisted favourite
  raw with others reject-marked, a chosen 16x16 RGBA candidate whose SHA-256 matches, a local
  decision ledger row, and no approval/apply/rollback record.
- Export independently re-fetched each winner and raw from the local API and verified size,
  mode and SHA-256. ZIP CRC check passed; all seven final files rechecked after export.
- Existing `tests/test_pixel_batch.py` passed. New export module passed `ruff check` and
  `py_compile`; it was exercised end-to-end on this run.
- No source audio, raw transcript, credential, signed URL, model prompt, or winner was
  uploaded to a workflow artifact. Only this compact research plan, manifest, 16px finals
  and human review report are tracked.

## Honest boundary

The account-creation half of the new Dreamina GHA system worked live with a new disposable
email. The generation half is blocked by Dreamina's live **0-credit** new-account balance and
paid-plan gate. Finished icons therefore exist and are ready to review locally, but they were
illustrated by local MiniMax-H3-Image, not Dreamina. Completing the same plan on Dreamina would
require an account with actual available credits or other legitimate generation entitlement.
