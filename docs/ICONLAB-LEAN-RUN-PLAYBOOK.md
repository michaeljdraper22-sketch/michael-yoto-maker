# Icon Lab lean-run playbook

**Rule:** research is DeepSeek's work through the generic art-research tools. Do not use a retired Qwen researcher/critic or reuse an earlier run's research, references, raws, candidates or winners as inputs to a new run. Book transcripts/digests are source evidence, not previous-run art.

## Before generating

- [ ] Create a new run ID and new project IDs; never relabel or overwrite old projects. Record old-project fingerprints if immutability matters.
- [ ] Read each chapter's transcript/digest first. Write **one beat** (what happens) and **one idea** (one dominant silhouette/action that reads without its caption).
- [ ] Adjacent chapters must differ in shape, colour and action. Use one subject/group; no crowded cast, title, lettering or busy scenery. Aim for 1–3 main colours.
- [ ] Use text-only archive evidence for simple object/action emblems. Research pictures externally only for recurring heroes, likeness-critical faces or a prop whose look is uncertain: normally 1–2 targeted queries per scope, one 4–6 image contact sheet per scope and one look at that sheet. Keep `inspiration_only` unless the likeness is verified; note exactly what to copy and ignore. Reject watermark, title-dominated, tiny or unrelated results with a concrete reason.
- [ ] Store provenance: query, provider, candidate ID, source page, author/licence, local path, SHA-256, dimensions, decision, reason, target project IDs, role/importance/note.

## Pilot gate (before committing the full set)

1. Generate a small opt-in pilot spanning the hardest families: **a face, a group, a prop, and a night/mist scene** (4–6 chapters/icons). Use `queue --lean --pilot`.
2. Review a combined board. Inspect the actual 16 px pixels on **warm, white and dark** fields, plus the enlarged nearest-neighbour view. Hide captions and try to name the subject/action.
3. Give each icon a deliberate **1–5 tiny-read rating** and one honest sentence. A pilot can be reported as working only if the subject is recognisable at tiny size and the set is not misleading.
4. Gate: if you cannot name the subject with the caption hidden, simplify the idea, change the brief or make **at most one concrete feedback refinement**, then re-check. Do not polish endlessly or call a run successful from cost alone.
5. Continue with remaining chapters only after the pilot passes; keep the pilot choices in the same run ledger.

Known 16 px failures: pale low-contrast mist; tiny glasses/crowns/eyes vanish; multi-texture plates; same-shaped neighbouring jars/bottles; generic handsome faces replacing a specific character.

## Lean loop and budgets

- [ ] Normal default stays **4 raws (A–D)**. Opt in with `queue --lean`: **2 raws (A–B)** for ordinary object/abstract chapters and 4 only for declared hero/likeness chapters. The app still builds the official **8** candidates (4 stages × 2 palettes); never change that stored contract.
- [ ] Review 2–4 chapters per combined raw board, then shortlist one raw per chapter and compare its **4 default finalists**: Balanced/Crisp × Classic/Vivid. Open Soft/Crisp+ (`--all`) only on ties or hard faces. `decide` marks the winner favourite, siblings reject, chooses locally and appends one decisions JSON; it never approves/applies/publishes.
- [ ] Hard targets per 24-chapter book: **≤120 orchestrator steps**, **≤40 image reads total**, median prompt context **≤250k tokens**, research output **≤15–25k tokens**, helper stdout normally **≤2 KB**. One combined board per 2–4 chapters; no full project JSON or repeated image paths on stdout. Record actual counts; stop and report a budget overrun rather than hiding it.
- [ ] Keep measurements honest: `tiny read` is a 1–5 visual rating with a reason, not a score from token price or an algorithmic contrast metric. Advisory smoke statistics (opaque colours/dark fraction/largest shape) never override eyes.
- [ ] After an interruption resume only this run's interrupted jobs through the normal API; never duplicate completed jobs. Never delete/overwrite old evidence or touch a Yoto card.

## Commands

Set `RUN` to a fresh slug and keep a run folder under `runtime/lean-icon/RUN` (or pass `--out`). An authored `plan.json` holds each chapter's title, beat/idea, brief, family, tier and pilot flag.

```powershell
$L = "tools/iconlab_lean.py"; $O = @("--run", $RUN)
python $L @O create
python $L @O queue --lean --pilot
python $L @O status
python $L @O batch-board 1 5 6 12 19
python $L @O shortlist 5 B
python $L @O board 5                         # default four; add --all for eight
python $L @O batch-board 1 2 3 4 --finals   # one image for four chapters
python $L @O decide 5 B BV --why-file why-05.txt
python $L @O verify-all
```

Other helpers: `sheets --pending` (512 px 2×2 sheets), `firstpass <n...>` (temporary true-16 previews), optional `--raw`/`--all` on `board`.

## Freeze telemetry just before reporting

The local builder reads real job timestamps plus UTC `logs/lifecycle.jsonl`; it derives queue→done, worker wall, explicit idle gaps and asserts `queue→done = worker wall + downtime` and `GPU wall = sum(attempt.wallSeconds)`. It reports local inference at $0 (hardware/electricity excluded).

```powershell
python tools/lean_usage.py local --run $RUN --out $RUN_DIR/usage/local-generation.json
# Immediately before the final report; later steps/final reply are excluded:
python tools/lean_usage.py transcript --session-file "$env:USERPROFILE\.dsh\sessions\...\session.v4.jsonl.zstd" --out $RUN_DIR/usage/dsh-usage.json
```

The transcript builder sums real DSH `assistant/message` usage rows (uncached input, cache-read, cache-write, output) through its cutoff and applies official `deepseek-flash` list rates by UTC peak/off-peak window. Save the pricing URL/date with the output; label it **list-price value, not an invoice**. Report orchestrator/API tokens separately from local deterministic CPU/GPU work.
