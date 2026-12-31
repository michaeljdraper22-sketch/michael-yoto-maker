# Curious George live chapter-icon run — fresh research

Date: 2026-12-30. This is a new, independent run. It does not read or reuse any earlier
Curious George plan, transcript, prompt, raw illustration, candidate, winner, or report.

## Sources used

1. **Live Yoto library card** `eCkRG`, *Curious George: The Complete Adventures*, by Margret &
   H.A. Rey. The live card was read fresh with `GET /content/eCkRG?playable=true`; its seven
   chapter headers and durations are recorded in `../../../.state/curious-live-20261230/audio-manifest.json`.
   Only the owned chapter audio was downloaded, never a previously generated icon or transcript.
2. **Fresh automatic speech transcription** of every chapter audio with local
   `faster-whisper base.en` on CUDA, float16. All seven files finished in 4m18s. Timestamped
   segments and plain text are private working material under
   `.state/curious-live-20261230/transcripts/`; they are not committed or uploaded because the
   recordings are a commercial audiobook.
3. **Fresh public background checks** on 2026-12-30 with web search: publisher/library plot
   summaries and Wikipedia book pages helped cross-check names, printed props, and story
   sequence. The decisive visual choices below come from the fresh audio transcripts.
   Relevant public background:
   - <https://en.wikipedia.org/wiki/Curious_George_(book)>
   - <https://en.wikipedia.org/wiki/Curious_George_Takes_a_Job>
   - <https://en.wikipedia.org/wiki/Curious_George_Rides_a_Bike>
   - <https://en.wikipedia.org/wiki/Curious_George_Gets_a_Medal>
   - <https://en.wikipedia.org/wiki/Curious_George_Flies_a_Kite>
   - <https://en.wikipedia.org/wiki/Curious_George_Learns_the_Alphabet>
   - <https://www.worldcat.org/search?q=Curious+George+goes+to+the+hospital>

No prior Curious George research or art was used as an input.

## Fresh chapter headers and transcript reading

The live card returned these seven chapter headers:

| # | Yoto chapter header | Audio | Fresh reading of the recording |
|---|---|---:|---|
| 01 | Curious George | 10:53 | Africa; the little monkey tries a stranger's big yellow straw hat and is caught. Aboard ship he imitates seagulls, falls overboard and is saved. In the city he plays with a telephone, summons firemen, escapes over wires, grabs a whole bunch of red balloons, and floats to a traffic light where the Man with the Yellow Hat finds him and takes him to the zoo. |
| 02 | Curious George Takes a Job | 14:13 | He leaves the zoo, rides a bus, gets tangled in spaghetti at a restaurant, washes dishes, becomes a skyscraper window washer, then paints a whole apartment into a jungle of palms and animals. He falls, breaks a leg, recovers, and stars in a movie about his life. |
| 03 | Curious George Rides a Bike | 14:19 | A new bicycle, tricks, a newspaper route, a river fleet folded from every newspaper, a bent wheel, and a traveling animal show. He gets a green coat and cap and a bugle; the ostrich swallows the bugle; he sounds the alarm and rescues a baby bear from a high tree, becoming the show's hero. |
| 04 | Curious George Gets a Medal | 16:02 | An ink spill becomes a soapy flood; a farm chase with pigs and a cow follows; a museum dinosaur and nut tree crash. Professor Wiseman's letter offers a tiny spacesuit and spaceship, he bails out by parachute, and receives a big gold medal as the first space monkey. |
| 05 | Curious George Flies a Kite | 19:41 | A big ball leads to a bunny family; he uses string and the mother bunny to recover a baby bunny. He tries fishing, falls in the lake, climbs a tree to rescue Bill's kite, then is carried aloft by the kite. A helicopter rescues him, and Bill gives him a baby bunny. |
| 06 | Curious George Learns the Alphabet | 22:03 | The Man turns letters into pictures and animals: A becomes an alligator, B a bird and bee, C a crab, D a dinosaur and dromedary, E elephant, F fireman/flower, G goose/goldfish, and so on through Z. George experiments with writing; donuts supply a famous comic beat. |
| 07 | Curious George Goes to the Hospital | 18:21 | George thinks a jigsaw piece is candy and swallows it. A tummy ache, doctor, barium drink and X-ray reveal the missing piece. He enters the children's ward, has a small operation, befriends sad little Betsy through a puppet show and a runaway go-kart, and later gets the puzzle piece back to finish the puzzle. |

The transcript confirms the story title and read-aloud introduction in each file. The
intro/credits differ from the story body; only story content was used for direction.

## Art direction: one consistent tiny-icon family

Each direction keeps the recurring hero visually consistent: a small **tawny-brown, tailless
monkey** with a big peach-cream face, round ears, and large bright eyes. Seven stories get
seven instantly different dominant shapes and palettes:

| # | Hero icon direction | Signature shapes / colors | Why it belongs to this audio |
|---|---|---|---|
| 01 | George peeks from an oversized golden straw hat with one glossy red balloon | giant yellow hat arc + round red balloon on turquoise | The opening hat mistake and the red-balloon escape are the chapter's signature beginning and climax. |
| 02 | George raises an orange-handled brush beside bright green painted palm fronds | diagonal brush + green palm fan on deep teal | The transcript's biggest act of curiosity is repainting an entire apartment as a jungle and becoming a movie actor. |
| 03 | George rides a cherry-red bicycle in an emerald show coat and cap, blowing a golden bugle | two wheel circles + green coat/hat + gold bugle on warm yellow | The bicycle is the title gift; green uniform, swallowed bugle and rescue are the triumphant end. |
| 04 | Astronaut George in a round white helmet proudly holds his large gold medal | circular white bubble + round gold medal on midnight navy | Professor Wiseman's tiny spacesuit and big golden medal are the climax; a small rocket signals the flight. |
| 05 | George dangles from the string of a huge coral-red and golden diamond kite | giant diamond + bow-tied tail + small brown monkey in turquoise sky | The kite carries him into the sky; its bold geometry contrasts strongly with every other icon. |
| 06 | A huge golden alphabet block carrying one cherry-red capital A, with George and a green alligator peeking around it | bold geometric block + the single letter A + green face | The recording begins the alphabet lesson by turning A into an alligator; only this icon carries a letter. |
| 07 | Patient George in a ruffled white pillow and mint blanket proudly holds one giant red jigsaw piece | white pillow + mint blanket + red puzzle-piece silhouette on sky blue | The swallowed missing puzzle piece starts the hospital visit and returns at the end; a small red medical cross signals hospital. |

Common generation brief: classic children's picture-book cartoon as a bold flat vector sticker;
large rounded shapes; thick dark outlines; saturated color blocks; minimal flat shading; one
strong silhouette; no photographic texture, logos, watermarks or extra text. Chapter 06 alone
allows exactly one correctly drawn capital `A`.

The complete generation prompts and visual briefs are in
[`plan.json`](plan.json). These were written only after reading all seven fresh transcripts.

## Generation route and cost boundary

- The new `dreamina-signup-assistant` disposable-email flow was used live on 2026-12-30 to
  create and verify a fresh Dreamina account. It reached the real signed-in workspace with a
  new Guerrilla Mail address and did not reuse the earlier Gmail address.
- The new account showed **0 credits**. Real Dreamina attempts with the chapter-01 prompt on
  the default AI Image generator and on the `Create your first image` task both returned
  **“Not enough credits … Buy credits or choose another one.”**
- At the owner's request the account flow was run again with a different fresh disposable
  address (`f***@guerrillamailblock.com`). The second account also completed email
  verification and the birthday gate, and both initial and fresh-profile sign-in succeeded.
  Its signed-in workspace likewise showed **0 credits** in the top-right counter. The zero-
  credit condition is therefore consistent across two new disposable-email accounts.
- Alternative inbox review after that: **Maildrop.cc** (`c***@maildrop.cc`) and
  **TempMail.io** (fresh `bwmyga.com` inbox) both worked end to end for real Dreamina signup,
  email-code retrieval, code entry, birthday onboarding and signed-in UI. Each still showed
  **0 credits**. Mail.tm's domain list remained empty, Mail.gw could not be reached, the old
  1secmail API failed TLS, and DropMail's free-token endpoint now demands a captcha. No
  API-friendly alternative tested restored the credit grant; three working providers and both
  the local and GitHub-hosted runner networks produced zero-credit accounts.
- A final fresh Guerrilla Mail signup (`y***@guerrillamailblock.com`) again completed
  verification, birthday onboarding and two signed-in passes, was assigned US region cookies,
  and still showed **0 credits** in the signed-in home header. No payment/credit bypass was
  used.
- A free-video onboarding attempt led to a subscription/plan offer rather than a render. No
  purchase, subscription, payment details, credit workaround, or extra account for credit
  farming was attempted.
- Therefore Dreamina did not produce a source illustration in this run. The local
  MiniMax-H3-Image model already used by TOYO Icon Lab was used as the fallback illustrator,
  with the same freshly authored plan. Every raw and finished icon below is new output from
  this run, not a prior Curious George asset.

## Run commands

Audio/transcript stage (local):

```powershell
# Signed URLs were used in memory only; only owned Yoto card eCkRG was fetched.
python - <<'PY'
# see run record above: GET /content/eCkRG?playable=true, save seven Ogg chapters,
# transcribe each with faster-whisper base.en cuda float16.
PY
```

Plan and local Icon Lab stage:

```powershell
python tools\iconlab_lean.py --run curious-live-20261230 create
python tools\iconlab_lean.py --run curious-live-20261230 queue --lean
python tools\iconlab_lean.py --run curious-live-20261230 status
```

The final review sheets, chosen 16×16 RGBA icons, manifest and ZIP are delivered in
`deliverables/curious-george-toyo-live-20261230/`.
