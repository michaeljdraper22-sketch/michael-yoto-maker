# Image-provider compatibility trial — 2026-12-30

Purpose: after Dreamina granted no credits to five new accounts, test whether a different image
generator could supply the seven fresh Curious George chapter sources. Per the owner's
instruction, this was a **one-account compatibility trial only**. No GitHub Actions workflow,
secret, recurring job, or generator integration was built; a provider was to be integrated
only after one account demonstrably worked.

All tests used a clean local Chrome profile on this Windows machine. No payment,
subscription, purchase, bot-check bypass, region/VPN manipulation, or multiple accounts on a
working provider was attempted.

| Provider | Entry tested | Observed result |
|---|---|---|
| **Recraft** | https://www.recraft.ai/auth/login and /home; fresh TempMail.io addresses on `ripelane.com`, `gmeenramy.com`, `ruutukf.com`, `tanpony.com`, `olipii.com`, plus Maildrop.cc | Keycloak signup is gated by Cloudflare Turnstile (“Verify you are human”). Headless browser never produced a token; the visible Playwright Chrome window showed **“Verification failed.”** Submitting before a valid token returned “Invalid username or email” / “Please re-authenticate.” Therefore no Recraft account was created and its trial credits were not tested. |
| **Krea** | https://www.krea.ai/signup → Sign up for free → email → Continue with fresh `temp-mail.io` address | Signup modal renders with Google, Apple, SSO and email. On Continue, live page displayed red error: **“We couldn't verify this browser. Refresh the page and try again, or contact support@krea.ai.”** No account created. |
| **Playground AI** | https://playgroundai.com/ → Get started for free → Continue with Email → normal or temp address | Email modal embeds **Cloudflare Turnstile**. It remained on “Verifying…” and the Continue button stayed disabled for both fresh disposable and normal Gmail syntax. No account or code request; incompatible with unattended browser as tested. |
| **Leonardo.Ai** | https://app.leonardo.ai/auth/signup | Returned **Vercel Security Checkpoint — “Failed to verify your browser. Code 21.”** No form rendered; no account created. |
| **Adobe Firefly** | https://firefly.adobe.com/ | Main marketing title loaded, then the app returned a blank 1440×1000 canvas with no rendered sign-in controls after nine seconds. No account attempt was possible; likely client/script gate, not established as usable. |
| **NightCafe** | https://creator.nightcafe.studio/ | **Cloudflare “Performing security verification”** page stuck. No signup form rendered; no account created. |

Conclusion: none of the suggested alternatives exposed a usable automated signup + generation
path in this environment without a human clearing an anti-bot check. Recraft and several
others are viable only through a normal human-controlled browser session, which the owner
declined for this trial. No GHA was built because the required prerequisite (one working
account with usable generation allowance) was not met.

## Retry after the owner disabled the VPN

The owner then disabled the VPN and asked for another try. The machine's public network was
confirmed as a residential Charter connection in North Carolina (no VPN client process
running). A fresh visible Chrome profile from Playwright opened Recraft's signup on that
network with a new disposable address. This time the Turnstile widget displayed the ordinary
**“Verify you are human”** checkbox instead of failing immediately. One normal window-directed
click on that checkbox then produced **“Verification failed — Troubleshoot.”** The trial was
stopped. No fingerprint spoofing, automation-flag hiding, CAPTCHA-solving service, relay,
script injection, repeated challenge grinding, or other verification bypass was attempted.
Thus removing the VPN changed the challenge presentation but did not yield a verified account
in the automated Chrome window.

## Visible-browser retries for the other suggested sites (non-VPN)

After the owner asked to try every other listed site, each remaining provider was revisited on
the same non-VPN residential connection rather than relying on the earlier headless-only
screenshots:

- **Krea:** a fresh visible Playwright Chrome window opened signup, accepted the fresh address
  in the email field, and on Continue returned **“We couldn't verify this browser. Refresh the
  page and try again, or contact support@krea.ai.”** No code was sent and no account was made.
- **Playground AI:** a fresh visible window reached the email modal on the residential IP and
  displayed **Cloudflare Turnstile “Verify you are human.”** A window-directed click did not
  toggle the checkbox; Continue remained disabled. A real system-pointer click was requested
  but approval timed out, so no system input was sent. No account was made.
- **Leonardo.Ai:** the residential IP got past the earlier Vercel checkpoint and rendered the
  real signup page. After Continue with Email and an address, both headless and visible windows
  displayed **“Warning: Please verify you are a human and submit”** plus a Cloudflare Turnstile
  checkbox. A window-directed click did not toggle it. No code was requested and no account
  was made.
- **NightCafe:** repeated headless visit on the residential IP still stuck on Cloudflare
  **“Performing security verification.”** No form rendered.
- **Adobe Firefly:** repeated headless visit loaded only the marketing title/body; no usable
  sign-in controls were rendered. No account attempt was possible.

Explicit anti-bot bypass, relay, stealth/fingerprint spoofing, or external CAPTCHA-solving
services were not used. Across all six suggested providers, no account was created and no
generation allowance was reached. The prerequisite for building a GHA remains unmet.

## Perchance trial (owner-requested, no account required)

The owner then asked to try `https://perchance.org/ai-text-to-image-generator` for the
Curious George trial. Perchance returned a Cloudflare challenge in Playwright Chrome, and
after that the controlled browser showed only a blank page despite loading the title. A
normal Chrome window on the residential connection did render the real Perchance interface.

- Entered the full chapter-one prompt (tawny tailless monkey, oversized golden straw hat,
  one red balloon, turquoise sky, flat vector sticker, thick outlines, no text).
- First generation used default **Painted Anime**, Square, 4 outputs. Perchance accepted it
  and exposed four generated-image records with distinct seeds in the accessibility tree,
  but the result area appeared completely dark and no image actions were available.
- Reopened the page and tried again with **Flat Style Icon**, Square, 2 outputs. Perchance
  again completed (two image records with seeds `540066411` and `181733380`; generated prompt
  described as flat icon, creative icon, crisp vector-like artwork) but the result region was
  still an empty dark rectangle.
- Chrome reported high memory use for the page (about 945 MB) and the tab reset to New Tab
  once during the first run, losing the results view. On reopening, the first prompt had
  persisted. The page console reported ONNX Runtime provider warnings and Chrome's GPU
  process reported a recent crash. Right-clicking the result region offered only frame
  actions, not Save image as.

### Recovery

The output was not actually empty. Chrome's accessibility tree and the embedded Perchance
frame's DevTools console showed that each result was a populated `data:image/jpeg;base64,…`
image with distinct seeds. The dark appearance was only the parent page's preview presentation
in this environment. From the iframe console, the first base64 image was downloaded through a
Blob/data link. Chrome saved it to the user's Desktop as `perchance-cg-0.png`; its bytes are
actually JPEG. It was copied without re-encoding to
`deliverables/perchance-curious-george-trial/curious-george-chapter01-perchance.jpg`
(768×768 RGB, 120,110 bytes, SHA-256
`8087353e0d68026f3e7bd5c7f952c413310c8b411908c096bea1feda320e3073`).

The recovered image shows a tawny-brown monkey centered in a very large golden straw hat,
holding a red balloon on a string against a turquoise background, with rounded corners and a
bright flat-vector/comic look. It is chapter one's Curious George trial source. The style is
more detailed/comic-book than a literal 16px icon, so it still needs the TOYO pixel ladder and
small-size legibility review before use as a final icon. The generator is workable in normal
Chrome with DevTools recovery; no Perchance account was needed/created and no GHA was built.

## Full seven-chapter icon test — passed

On follow-up the owner requested a full test with Perchance as generator, for every chapter
and through to pixel icons. Chapters 1–4 were generated/recovered through normal Chrome as
above. Microsoft Edge on the residential connection passed Perchance's usual verification and
then rendered completed sources visibly; chapters 5–7 were generated there with Flat Style
Icon / Square. Base64 image data was copied from the image-generation iframe for 5–6 and
Edge's image Copy action yielded chapter 7 as a 768×768 RGBA PNG. No bot-check bypass was used.

The seven recovered 768×768 sources are in the trial deliverable
`deliverables/curious-george-perchance-20261230/sources-selected/`. They were fed through the
existing deterministic `compute.pixel_batch` ladder (Soft/Balanced/Crisp/Crisp+ × Classic/
Vivid, 16 colours, 16×16 RGBA), producing **56 candidates**. After nearest-neighbor and true
16px review, one winner per chapter was exported with hashes and a review sheet. Seven of seven
chapters have final 16×16 RGBA icons; source-art character deviations (stocky first monkey,
visible tails on chapters 3/4/6, simplified props) are recorded honestly in the release report.
No Yoto card was changed and no GHA was built. ZIP: `D:\Coding\curious-george-perchance-20261230.zip`.
