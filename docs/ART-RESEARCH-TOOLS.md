# Art research tools — references for DeepSeek and other tool-using agents

**Research is done directly by DeepSeek using these tools.** The local Qwen3-VL-4B
research agent/runtime that was tested in an offline research pilot (2026-12-24) has been **removed**:
`service.qwen_research_agent` and `service.qwen_research_runtime` no longer exist, and
the `llama.cpp-cuda` / `llama.cpp-cpu` binaries, the Qwen research state folder, and the
Qwen3VL-4B GGUF + vision projector were deleted. Do not try to start or install them
again for this workflow.

Why it was removed: across 11 bounded sessions the 4B model made 44 calls / 36 tool
calls but produced only 5 attach calls on 4 projects, of which only 3 references were
usable in H3. It hit its 16k context twice, once claimed an attachment in prose without
calling the tool, accepted an Alamy-watermarked stock photo as a dream jar, over-rejected
genuine frobscottle/dream-trumpet/other-giant illustrations, and gave inconsistent
reasons. Its research was real but not trustworthy or efficient enough. Full evidence
is preserved in the maintainer's local research archive and is not shipped in this repository.

The old local **Qwen critic/auditor is also retired**. Icon Lab no longer loads it,
reports it as an engine dependency, or imports its archived audit verdicts. Reviews are
done by the user or DeepSeek looking at the real images, full-size and at 16px.

What remains is a practical research toolkit. **Qwen-Image-Edit is a generator/editor,
not a browser agent**, so it cannot use tools by itself. These tools let **DeepSeek**
(or any MCP-capable client, or a shell user) find real art, read its provenance, download
the full picture, inspect it, and — only when it is actually good — attach it to an
Icon Lab chapter as a reference. They never generate an icon, choose a winner, approve
a replacement, or publish to Yoto.

## What the agent can call

| Tool | What it does |
|---|---|
| `web_search` | General web-search leads (title, URL, snippet). Use it to find museum/Wikimedia/publisher/archive pages. Search engines rate-limit; retry later or go straight to `art_search`. |
| `art_search` | Search several image sources. Returns persistent `art-…` candidate IDs, direct image URLs, source page, author, licence metadata, dimensions and any provider error. |
| `art_inspect_page` | Read a public HTML page and extract its title/description + `<img>` / OpenGraph image candidates. Useful when a good picture sits inside an article or museum page. |
| `art_fetch` | Download one candidate to local disk. Validates pixels/dimensions, caps size, saves the original bytes **and** a canonical PNG, and returns `localPath`, hashes and provenance. |
| `art_contact_sheet` | Download candidates as needed and compose a numbered JPEG sheet so a vision-capable agent can reject wrong editions, watermarks, text or low-quality pictures. |
| `iconlab_list_projects` | List the local Icon Lab chapters and their project IDs. |
| `iconlab_attach_art` | Attach a fetched candidate through the real Icon Lab reference endpoint. Defaults to `inspiration_only`. It never changes a winner or Yoto card. |

## Sources

- **Wikimedia Commons** (`wikimedia`, keyless): best first stop for public-domain
  book illustrations, engravings, portraits and historical artwork. Returns
  object page, original image, dimensions, artist, description and licence
  metadata.
- **Open Library** (`open-library`, keyless): book editions and cover art.
  Publisher/cover rights still apply; do not assume open reuse.
- **Google Books** (`google-books`, keyless but shared-IP quota is limited):
  edition covers, titles, authors, publishers, descriptions. Set
  `GOOGLE_BOOKS_API_KEY` to raise quota. On the developer machine the keyless
  endpoint returned HTTP 429 during testing; that is reported per provider and
  does not stop Wikimedia/Open Library.
- **General web images** (`web-images`): keyless image search through the
  `ddgs` package, which uses public search-engine indexes. Results are broad
  and can be irrelevant; **always inspect the pixels and check the source
  page's rights**. Requires `pip install -r requirements.txt` (`ddgs>=9.0`).
- **Google Images** (`google-images`, optional keys): uses the official Google
  Programmable Search JSON API. Create a Custom Search Engine set to
  *Image search* and an API key, then set:

  ```powershell
  $env:GOOGLE_CSE_API_KEY = "your-google-cloud-api-key"
  $env:GOOGLE_CSE_CX      = "your-programmable-search-engine-id"
  ```

  `GOOGLE_API_KEY` / `GOOGLE_CSE_ID` are accepted as aliases. Without the keys,
  the tool gives a clear message instead of pretending Google worked.

`provider="all"` defaults to Wikimedia, Open Library, Google Books and general
web images, plus Google Images when configured. Results are interleaved from
the providers, duplicates are removed, and one failing provider is recorded in
`errors` without aborting the rest.

## How DeepSeek uses it

DeepSeek runs the CLI directly through its shell tool. Every command prints JSON;
`attach` calls the running Icon Lab API and adds a normal project-owned reference
with a provenance note. It never edits project files by hand.

For the lean loop use the thin output filter `python tools/lean_research.py`
(`search`, `web-search`, `inspect`, `fetch`, `sheet`, `attach`): it prints only
the top candidate IDs/titles/provider/dimensions/licence/author/source/thumbnail,
while the complete index stays in the art-research data folder. The research
task prompt and compact return schema are in
[ICONLAB-RESEARCH-TEMPLATE.md](ICONLAB-RESEARCH-TEMPLATE.md).

```powershell
python -m service.art_research_mcp tools
python -m service.art_research_mcp web-search "Wizard of Oz W. W. Denslow illustration"
python -m service.art_research_mcp search "The Wonderful Wizard of Oz Scarecrow Denslow" --provider all --limit 8
python -m service.art_research_mcp inspect "https://www.loc.gov/"
python -m service.art_research_mcp fetch art-e0afb4084c4d
python -m service.art_research_mcp sheet art-e0afb4084c4d art-3f631d7a088a --columns 3
python -m service.art_research_mcp projects
python -m service.art_research_mcp attach art-e0afb4084c4d yoto-bn362-ch-1-2 --importance inspiration_only --note "Possible likeness lead; ignore the room and borders."
```

To inspect a returned local image, the agent reads that file as an image itself.
Do not assume the title is accurate: look at actual pixels.

An MCP client can still register the same tools over newline-delimited JSON-RPC
stdio (the server launches no model and does no work until called):

```json
{
  "command": "python",
  "args": ["-X", "utf8", "-m", "service.art_research_mcp"],
  "cwd": "/path/to/michael-yoto-maker",
  "env": {
    "YOTO_MAKER_URL": "http://127.0.0.1:8766",
    "ART_RESEARCH_DATA": "/path/to/your/.yoto-maker/art-research"
  }
}
```

`ART_RESEARCH_DATA` is optional; it defaults to
`%USERPROFILE%\.yoto-maker\art-research` (`~/.yoto-maker/art-research`
elsewhere). `YOTO_MAKER_URL` defaults to `http://127.0.0.1:8766`.

## Good, lean research loop for DeepSeek

1. **Start from the actual text evidence, not memory.** Read the chapter digest /
   transcript first and write the beat and one concrete idea. Many chapters need
   NO external reference (object and action emblems usually do not); reserve image
   research for recurring characters and objects where likeness matters.
2. **Name the subject precisely.** Include work, character/scene, artist or
   illustrator, and year/edition when known. “Marley's Ghost John Leech 1843”
is better than “Oz illustration”.
3. **Use general web search for leads, specialised art sources for pictures.**
   Use `art_search` / `art_inspect_page`; prefer primary sources and reproductions
   with full provenance. Try one or two short queries, not five paraphrases.
4. **Look at a few pictures, not dozens.** Make one small numbered contact sheet
   (4–6 candidates) and look at that single image. Fetch a full-size original only
   when the sheet is ambiguous or the reference will be used as character likeness.
   Keep a ledger: candidateId, title, source page, licence, decision, one concrete reason.
5. **Check rights before reuse.** Public-domain/CC metadata from Wikimedia is
   useful evidence but not legal advice. General web images and most modern
   covers are copyrighted: use them as research/inspiration unless you have a
   licence. Do not attach random copyrighted art as a “must use” generator input.
   Reject watermarks, title-dominated covers, unrelated stock imagery and tiny thumbnails.
6. **Attach deliberately.** `iconlab_attach_art` defaults to
   `inspiration_only`. Use `character_likeness` + `must_use` only when the
   image is the right character/design and you want the generator to preserve
   those cues. Write a concrete note: what to copy and what to ignore. Crop in
   Icon Lab if a scan contains plates, lettering or neighbouring characters.
7. **Close the loop.** Return to Icon Lab, inspect the active reference,
   generate/rework sources, compare the pixel ladder at 16px, and save a local
   winner. The research tools never do those steps automatically.

## Safety and local data

- Only public `http`/`https` destinations are fetched. DNS is checked and
  loopback, private, link-local and reserved addresses are refused (override
  only for deliberately isolated local tests with `ART_RESEARCH_ALLOW_PRIVATE=1`).
- Redirect hops are re-validated. Downloads are streamed and capped at 24 MB;
  inspected HTML pages are capped at 3 MB; images over 60 million pixels are
  rejected. Files must decode as real images before they are indexed.
- Originals are written under `assets/raw/` with their original bytes/hash.
  Canonical RGBA/RGB PNGs are written under `assets/` with a separate hash.
  Search history is kept under `searches/`; contact sheets under `sheets/`.
- Nothing is sent to a hosted AI by these tools. Search queries and requested URLs go
  to the public search/metadata sites listed above, so do not include private text in
  a query.
- `art_search` returns leads, not verified facts. Relevance, edition identity
  and reuse rights still require visual and source-page verification.

## Retired critic model

The `critic` entry is gone from Icon Lab engine status and managed runtime.
New imports no longer read the old archived `audit/*.json` verdicts. Legacy
project files may still contain an `audit` array; it is inert history, not a
gate or current approval. The Qwen-Image-Edit 2511 fallback remains a separate
optional image editor and still requires Qwen3VL-32B only as MiniMax-H3-Image's
text encoder. None of those is an auditor.
