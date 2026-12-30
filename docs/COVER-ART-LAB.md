# Cover Art Lab

Cover Art Lab is a local, review-first workspace for giving Yoto cards better
portrait artwork. It is separate from Icon Lab's 16×16 pixel icons and never
writes a cover, card or image to Yoto.

## What it does

- **Gathers candidate editions** by title and author from Apple Books, Google
  Books and Open Library. Candidates keep their provider, listing metadata and
  source dimensions.
- **Builds print masters at 720 × 1141 px**, the portrait ratio used for CR80
  cards. The clean published-portrait treatment uses the real cover artwork
  edge to edge with only the trim needed to reach that ratio.
- **Offers alternative treatments when appropriate**: a conservative
  packaging trim when a clearly identifiable audio banner/footer can be
  removed, or an ambient artwork wrap for a square/landscape source. These are
  labelled separately from clean published portraits.
- **Flags risky choices** such as heavy centre crops, low-resolution scans,
  low print-quality scores, uncertain edition matches or collection-parent
  covers. The warnings stay visible in the review.
- **Keeps review explicit**: choose a treatment, reject or restore alternatives,
  preview candidates, download one chosen master, or export a ZIP containing
  only chosen masters plus a manifest and README. Nothing is chosen silently.
- **Keeps provenance**: each project stores its sources, scores, treatment
  measurements and notes. Existing source bytes are never overwritten.

An optional local Qwen portrait experiment can produce a newly painted,
text-free illustration for an audio-only card. Those are labelled as generated
originals, must be native portrait artwork that fills the card, and are never
presented as a published edition. Normal catalogue retrieval and image
finishing work without a model or GPU.

## Use it

1. Start MYM and open **Cover Art Lab** in the navigation rail.
2. Create a project for a title and author, then press **Gather covers**.
3. Inspect the labelled candidates and their evidence/warnings. Preview the
   portrait treatments for the candidates you are considering.
4. Choose the treatment you want. Reject the others with a reason if useful.
5. Download the chosen master, or export the chosen-master ZIP.
6. Print or add the chosen master to a sheet through the normal local
   workflow. Publishing to a Yoto card remains a separate explicit action
   outside Cover Art Lab.

Projects and downloaded source images live under
`%USERPROFILE%\.yoto-maker\coverlab` (override with `COVERLAB_DATA`). Cover Art
Lab does not read Yoto credentials, library loans or Icon Lab projects.

## Limits

- Catalogue metadata is not OCR or a guarantee of the exact edition. Review
  the lettering and artwork, especially for collected volumes, translations,
  branded characters and audiobook packaging.
- Print quality is bounded by the source. Low-resolution scans stay marked as
  such and are normally poor print choices.
- Public catalogue availability changes. No cover is sometimes the correct
  answer; an unresolved queue item is better than confidently wrong artwork.
- Artwork rights remain with its creators and publishers. The lab is a local
  personal card-making tool and does not grant redistribution rights.

The implementation and optional generated-original details for maintainers
are in `service/coverlab.py` and `service/coverlab_review.py`.
