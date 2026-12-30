# Fresh-scope art research template

Use a fresh DeepSeek context per narrow scope (heroes / giants / props / cover architecture). It reads only the chapter source text and fresh public results, never an earlier run's research folder. Shell wrapper: `python tools/lean_research.py` (compact filter over `service.art_research`, full data remains under `%USERPROFILE%\.yoto-maker\art-research`).

## Task prompt (copy, fill brackets)

> Research **[scope, e.g. a recurring hero's likeness or a story prop]** for a fresh 16 px storybook-icon run. Source beat: **[short archive evidence]**. Use at most **[1–2]** targeted image queries and at most one 4–6 candidate contact sheet, then inspect it once. Prefer Wikimedia/public-domain or clearly licensed primary/editorial sources; metadata is a lead, not proof. Reject watermark, title/logo-dominated, tiny, wrong edition/character, or unrelated stock images with one concrete reason. Do not attach approve/apply anything. Return only the compact JSON below; cite real source pages and local paths. Default `inspiration_only`; `must_use` only when reusable likeness is verified, with a concrete copy/ignore note.

Suggested commands: `python tools/lean_research.py search "<precise query>" --limit 8 --top 6`, `sheet <ids...> --columns 3`, read that one sheet, then `fetch <id>` only for finalists. `web-search` supplies page leads; `inspect` extracts page images. Do not pass screenshots or full search JSON back to the main orchestrator.

## Return schema

```json
{
  "scope": "heroes",
  "queries": ["precise query used"],
  "candidates": [
    {
      "candidateId": "art-...",
      "query": "precise query used",
      "provider": "wikimedia",
      "title": "source title",
      "sourcePage": "https://...",
      "licence": "metadata label; unknown rights if unverified",
      "author": "creator or unknown",
      "localPath": "art-research/assets/...",
      "sha256": "hex digest from fetch",
      "dimensions": [800, 600],
      "decision": "shortlist | reject",
      "reason": "concrete visual/provenance reason",
      "targetProjectIds": ["fresh-project-id"],
      "role": "character_likeness | prop_reference | composition | colour_mood",
      "importance": "inspiration_only | must_use",
      "note": "copy: exact visual cues; ignore: watermarks/text/neighbouring figures/background"
    }
  ],
  "contactSheet": "path or null",
  "limits": {"queries": 1, "contactSheets": 1, "imagesRead": 1}
}
```

Main thread: review only the returned shortlist/provenance, make any attach calls itself via the normal API, and never let a caption override the actual pixels. Simple props/actions that need no visual lookup stay **text-only from archive evidence** with no art attachment.
