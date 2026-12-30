# TOYO Maker — inbound product direction

**Recorded:** 2026-12-29 (America/New_York), from the TOYO developer's message
relayed by Michael. This is a local working summary, not a signed contract or
approval record. Where the message and the agreed delivery plan differ, the
latest written scope decision from TOYO controls.

## Why TOYO is interested

The developer wants to see how Michael Yoto Maker can fit into the TOYO
website. TOYO uses Cloudflare Workers to host sites/apps and a public GitHub
repository's Actions for longer-running compute. The wider aim is for members
to prepare an eight-hour audiobook in a desktop browser, design matching
artwork, publish to Yoto, and see connected-library availability, loans and
holds before opening the provider's own player.

The first request is deliberately small and account-free:

> “The first thing I’d love to try is Sheet Studio running in a browser. Could
> you send us a standalone web build, a sample two-sheet .mym project and a
> print test? That would let us check how it fits into TOYO without needing
> access to anyone’s accounts.”

The developer also asked for feedback on which parts are easiest to extract
from the desktop app and where browser limits are likely.

## The revised compute boundary

An earlier suggestion in the same message speculated about turning agent
compute jobs into GitHub Actions jobs, including an idea about creating free
accounts, using their tokens and deleting the accounts. The developer then
sent an explicit correction:

> “One change to my earlier GitHub Actions suggestion — let’s use Actions to
> build, test and package the software. Members’ browsers would handle audio
> conversion on their own devices.”

That correction is also the boundary in [the TOYO Maker plan](../TOYO-MAKER-PLAN.md):

- Public-repository GitHub Actions may build, test, lint and package the
  software that maintains this repository. They do not process members'
  recordings or hold member credentials.
- Sheet editing, artwork rendering, printing and the proposed audio conversion
  run locally in the member's browser. The long-audio proof in milestone 2
  must establish honest time, memory and storage limits before any audio UI is
  promised.
- Cloudflare may host static assets and TOYO-owned interfaces. TOYO owns any
  paid or hosted account, budget, OAuth secrets and live Yoto integration.
- The speculative automated free-account creation, token pooling or rotation,
  and account deletion scheme is **not a goal of this project and is not
  approved for implementation**. It conflicts with the later correction, the
  plan's working rules and service terms. No agent should test or build it.
  Legitimate hosted compute uses a TOYO-owned account within its terms and
  budget, or free tiers used by that single legitimate account as allowed.

The existing [TOYO compute roadmap](TOYO-COMPUTE-ROADMAP.md) analyses the
original compute idea in more depth and reaches the same conclusion. The
already-shipped icon compute adapter is separate work: it runs deterministic
software-maintaining CPU jobs with a TOYO-owned repository token and is not a
precedent for account farming or for moving member audiobook conversion to
public Actions.

## Mapping the ask to deliverables

| Inbound request | Where it is addressed | Current state |
|---|---|---|
| Standalone Sheet Studio in a browser, no accounts or local services | Milestone 1; [review report](SHEET-STUDIO-WEB-M1.md); static build in [`web/sheet-studio/`](../web/sheet-studio/) | Built and automatically tested; awaiting TOYO review |
| Original two-sheet `.mym` sample | [`sample/two-sheet-sample.mym`](../web/sheet-studio/sample/two-sheet-sample.mym), generated without third-party art or network by [`tests/sheet_studio_sample_generator.py`](../tests/sheet_studio_sample_generator.py) | Included |
| Print test | [M1 report — print measurement](SHEET-STUDIO-WEB-M1.md#print-measurement), exported PDFs, PNGs and comparison proof in [`web/sheet-studio-evidence/`](../web/sheet-studio-evidence/) | PDF geometry and raster dimensions measured automatically; physical 100% paper/CR80 check is explicitly outstanding for a reviewer with a printer |
| Eight-hour chaptered audiobook in a desktop browser | Milestone 2: measured browser audio experiment and tested-limits report | Not started; gated on M1 review. No claim yet that the eight-hour case passes |
| Matching artwork and Yoto publishing | Artwork/icons seam exists for M1; accounts, upload, publish and recovery states are milestone 3 | M1 seam only; milestone 3 not started. TOYO supplies/owns live OAuth and credentials |
| Library availability, loans/holds and provider links | Milestone 3 mock records and provider boundaries | Not started; no borrowed audio capture |
| Feedback on extraction difficulty and browser limits | M1 report's desktop-dependency table; M2 report when measured | M1 feedback delivered; browser audio limits not yet measured |

## Decisions still owned by TOYO

The inbound interest is not the recorded approval the plan asks for. Before
milestone 2 or production integration, TOYO still needs to confirm the M1
review, preferred mount/integration (static folder or iframe), browser/device
matrix, current Yoto limits, replaceable interface names, reviewer and data
handling. Those open questions are listed in the plan; no live credentials
belong in this repository or the static build.
