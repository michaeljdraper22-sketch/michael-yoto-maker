"""Assemble one clean, self-contained folder of everything appropriate to send TOYO.

Copies only reviewed/approved-for-sharing artifacts; verifies source hashes;
never includes raw audiobook audio, user profile paths, live IDs or tokens.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEL = ROOT / "deliverables"
NAME = "TOYO-Maker-Share-2026-12-30"
OUT = DEL / NAME
ARCHIVE = DEL / f"{NAME}.zip"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def ascii_plain(text: str) -> str:
    """Keep plain-text handoff files readable in any Windows/email encoding."""
    pairs = {"—": "-", "–": "-", "·": "-", "•": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "×": "x", "−": "-", "≈": "~", "…": "..."}
    for a, b in pairs.items():
        text = text.replace(a, b)
    return text.encode("ascii", "replace").decode("ascii")


def main():
    if OUT.exists():
        resolved = OUT.resolve()
        if resolved.parent != DEL.resolve() or resolved.name != NAME:
            raise RuntimeError(f"Refusing to replace unexpected path: {resolved}")
        shutil.rmtree(OUT)
    for sub in ["01-Master-Report", "02-Browser-Proof", "03-Review-Bundle", "04-Real-Card-Icon-Candidates", "05-Original-M1-Print-Review"]:
        (OUT / sub).mkdir(parents=True, exist_ok=True)

    master = DEL / "toyo-maker"
    real = DEL / "toyo-maker-real-cards"
    plan = [
        ("01-Master-Report", master / "TOYO-Maker-Master-Handoff-2026-12-30.pdf", "01-Master-Report/TOYO-Maker-Master-Handoff-2026-12-30.pdf", "Primary shareable report — start here", "Master PDF"),
        ("01-Master-Report", master / "TOYO-Maker-Master-Handoff-2026-12-30.docx", "01-Master-Report/TOYO-Maker-Master-Handoff-2026-12-30.docx", "Editable source of the master report", "Master DOCX"),
        ("02-Browser-Proof", master / "TOYO-Maker-browser-proof-static.zip", "02-Browser-Proof/TOYO-Maker-browser-proof-static.zip", "Self-contained static browser build — unzip and serve; entry toyo-maker/index.html", "Static runtime ZIP"),
        ("02-Browser-Proof", master / "TOYO-Maker-browser-proof-manifest.json", "02-Browser-Proof/TOYO-Maker-browser-proof-manifest.json", "Size/hash manifest for the final static build", "Runtime package manifest"),
        ("03-Review-Bundle", master / "TOYO-Maker-review-bundle.zip", "03-Review-Bundle/TOYO-Maker-review-bundle.zip", "Reviewer bundle: docs, synthetic evidence gallery, source snapshot, tests, packaging script; no real-card media", "Review/source ZIP"),
        ("04-Real-Card-Icon-Candidates", real / "bfg-browser-icons-sheet.png", "04-Real-Card-Icon-Candidates/The-BFG-browser-icons-sheet.png", "The BFG: contact sheet of 24 newly browser-rendered icon candidates", "Real-card icon proof"),
        ("04-Real-Card-Icon-Candidates", real / "bfg-browser-icons.zip", "04-Real-Card-Icon-Candidates/The-BFG-browser-icons.zip", "The BFG: 24 chosen +192 candidate RGBA PNGs, manifest/hashes, readme and sheet", "Real-card icon ZIP"),
        ("04-Real-Card-Icon-Candidates", real / "blues-browser-icons-sheet.png", "04-Real-Card-Icon-Candidates/Blues-Big-Musical-browser-icons-sheet.png", "Blues soundtrack: contact sheet of 18 newly browser-rendered icon candidates", "Real-card icon proof"),
        ("04-Real-Card-Icon-Candidates", real / "blues-browser-icons.zip", "04-Real-Card-Icon-Candidates/Blues-Big-Musical-browser-icons.zip", "Blues soundtrack: 18 chosen +144 candidate RGBA PNGs, manifest/hashes, readme and sheet", "Real-card icon ZIP"),
        ("04-Real-Card-Icon-Candidates", real / "blues-browser-cover-proof.jpg", "04-Real-Card-Icon-Candidates/Blues-big-musical-cover-proof-720x1141.jpg", "Clean local cover proof made in Cover Studio from existing Blues portrait master", "Real-card cover proof"),
        ("05-Original-M1-Print-Review", DEL / "TOYO-Maker-M1-Sheet-Studio-static.zip", "05-Original-M1-Print-Review/TOYO-Maker-M1-Sheet-Studio-static.zip", "Original reviewed M1 standalone Sheet Studio static build (also included unchanged inside new static build)", "Original M1 static ZIP"),
        ("05-Original-M1-Print-Review", DEL / "TOYO-Maker-M1-review-bundle.zip", "05-Original-M1-Print-Review/TOYO-Maker-M1-review-bundle.zip", "Original M1 report, source, sample, automated print-test evidence and review notes", "Original M1 review ZIP"),
        ("05-Original-M1-Print-Review", DEL / "TOYO-Maker-M1-manifest.json", "05-Original-M1-Print-Review/TOYO-Maker-M1-manifest.json", "Original M1 manifest/hashes", "Original M1 manifest"),
    ]
    manifest_files = []

    def copy(src, rel, purpose, category):
        if not src.is_file():
            raise FileNotFoundError(src)
        dst = OUT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        source_hash = sha(src)
        if sha(dst) != source_hash:
            raise RuntimeError(f"Copy differs: {rel}")
        manifest_files.append({"path": rel, "category": category, "purpose": purpose, "bytes": dst.stat().st_size, "sha256": source_hash, "copiedUnmodified": True})

    for sub, src, rel, purpose, category in plan:
        copy(src, rel, purpose, category)

    readme = """TOYO MAKER — SHARE FOLDER — START HERE
Prepared for the TOYO developer / Optimistic Yack Order
Version 1.0 · 30 December 2026

OPEN FIRST
  01-Master-Report/TOYO-Maker-Master-Handoff-2026-12-30.pdf
  A 21-page report with the brief, delivered features, how to run the
  build, synthetic and real-card test results, screenshots, icon sheets,
  artwork findings, mock/live boundary, requirements, decisions and
  per-track measurements. The editable DOCX is beside it.

TRY THE APP
  Unzip 02-Browser-Proof/TOYO-Maker-browser-proof-static.zip, serve the
  extracted folder from any static HTTP server, then open its root index.html.
  No Python, FFmpeg install, browser extension or account is required by the
  member using the app. No live Yoto/library account is touched.

REVIEW THE SOURCE AND EVIDENCE
  03-Review-Bundle/TOYO-Maker-review-bundle.zip contains the implementation
  snapshot, docs, synthetic evidence gallery and tests. It excludes real-card
  media and private runtime data.

REAL-CARD RESULT MATERIALS
  04-Real-Card-Icon-Candidates/ contains only the new local icon candidates
  generated in the browser from the user's existing illustrations:
    · The BFG: 24 chosen + 192 candidates
    · Blues Big Musical: 18 chosen + 144 candidates
    · clean Blues portrait cover proof
  These are new candidates, NOT installed icons or published assets. The live
  cards were not modified. Raw audiobook audio and private job files are not
  included. The full test verdict is in the master report: Blues passed; BFG
  audio completed but needs review for two true-peak-margin findings and heavy
  limiter activity. These real-media results are provided for the user's
  requested TOYO review; they are separate from the public/synthetic packages.

ORIGINAL M1 FIRST-REQUEST MATERIALS
  05-Original-M1-Print-Review/ contains the original standalone Sheet Studio
  static ZIP, M1 review bundle with automated print-test evidence/sample/source,
  and original manifest. The new browser-proof static ZIP already contains the
  Sheet Studio build unchanged. The physical 100% print/CR80 check is still
  awaiting a reviewer with a printer.

IMPORTANT STATUS
  Built and tested locally. No live Yoto OAuth/upload/publish, real library
  availability, Cloudflare deployment, remote GitHub Actions dispatch or member
  pilot was performed. Publishing and library screens are labelled simulations.
  The BFG audio findings and all known limits are detailed in the master report.

VERIFY TRANSFERS
  SHA256SUMS.txt lists SHA-256 for every file in this folder except itself.
  SHARE-MANIFEST.json carries sizes, hashes, purpose and source category.
"""
    (OUT / "READ-ME-FIRST.txt").write_text(ascii_plain(readme), encoding="ascii", newline="\n")
    message = """TO: TOYO developer / Optimistic Yack Order
SUBJECT: TOYO Maker — browser proof, measured tests and real-card results

Hi,

I put everything for review in one folder. Start with
TOYO-Maker-Master-Handoff-2026-12-30.pdf — it has the full brief response,
results, screenshots, code/package map, limits and the decisions I need from
you.

The short version:
· The static browser-only Maker is built. It includes the unchanged Sheet
  Studio, local MP3 preparation, Cover Studio, the new browser-only Icon Studio,
  a publishing review mock with retry/reconciliation logic, and simulated
  connected-library states.
· Synthetic validation passed, including an eight-hour chaptered stress book:
  16 verified 1800-second tracks in 183.83 s (156.7× realtime) on Windows 11 /
  Chrome 159 / Ryzen 7 2700X / 32 GB, peak sampled Chrome working set 1.66 GiB.
  Those synthetic tones are not speech and the large synthetic media was later
  deleted; reports remain.
· Real-content testing was much more revealing. The real 24-chapter BFG
  narration finished in 303.67 s and all outputs verified, but two tracks
  exceeded my provisional −1.5 dBFS true-peak margin (−1.2 / −1.4 dBFS, still
  below clipping) and the limiter was heavy (up to 16.06 dB attenuation). Treat
  BFG browser audio as needs-review/tuning, not production-ready.
· The real 18-track Blues Big Musical Movie Soundtrack passed: 20.80 s,
  2 tracks preserved byte-identical and 16 locally re-encoded, all measured
  loudness/peak checks within the provisional criteria.
· Icon Studio generated 336 candidates in the browser from the real chapter
  illustrations and produced 42 chosen 16×16 RGBA icons (BFG 24, Blues 18).
  They are new local candidates, visually close to but not bit-identical with
  the existing desktop icons. The live cards/icons were not changed.

What I need from you: review the master report and static ZIP; confirm or
correct the current Yoto limits, browser/device matrix, mount/iframe, artwork/
icon dimensions and catalogue rights; and let me know who owns the live OAuth/
server/upload path and a test account so we can plan the live spike and
controlled pilot. The client/provider contract is in the review bundle.

All live account/upload/library integration is still TOYO-owned and not yet
connected. No live cards were touched. The browser build uses only local
processing; GitHub Actions is software test/build/package only on synthetic data.

Thanks,
Michael
"""
    (OUT / "MESSAGE-TO-SEND.txt").write_text(ascii_plain(message), encoding="ascii", newline="\n")
    real_note = """REAL-CARD ICON CANDIDATES — READ ME

These files were rendered by TOYO Maker Icon Studio in Chrome from the user's
existing local raw illustrations and saved recipe suggestions. They are new
candidates for review, not replacements installed on any card.

The BFG: 24 chapters · 192 browser-generated candidates · 24 chosen RGBA PNGs.
Blue's Big Musical Movie Soundtrack: 18 tracks · 144 candidates · 18 chosen.
Every chosen/candidate is 16×16 RGBA; ZIP manifests include size, recipe/stats
and SHA-256 for each file.

The clean Blues cover proof was made in Cover Studio from the existing local
720×1141 portrait master. The BFG's stored cover is already badly cropped at the
source, so it is treated as a diagnostic in the master report rather than a
clean proof.

Audio verdicts, methods and limitations are in the master PDF. Raw real audio,
raw illustrations and private job metadata are intentionally not included here.
"""
    (OUT / "04-Real-Card-Icon-Candidates" / "README.txt").write_text(ascii_plain(real_note), encoding="ascii", newline="\n")
    # Add the two explanatory text files into manifest too.
    for rel, category, purpose in [("READ-ME-FIRST.txt", "Guide", "Folder map, quick start, truth/status note and checksum instructions"), ("MESSAGE-TO-SEND.txt", "Cover note", "Suggested message to accompany the folder"), ("04-Real-Card-Icon-Candidates/README.txt", "Real-card note", "Scope/status explanation for the local real-card candidates")]:
        p = OUT / rel
        manifest_files.insert(0 if rel == "READ-ME-FIRST.txt" else len(manifest_files), {"path": rel, "category": category, "purpose": purpose, "bytes": p.stat().st_size, "sha256": sha(p), "copiedUnmodified": False})
    manifest = {"schema": "toyo-maker-share-folder/1", "folder": NAME, "preparedAt": "2026-12-30", "version": "1.0", "note": "Clean curated share folder. Start with master PDF. No raw real audio, live tokens, credentials, private job metadata or unrelated worktree material included.", "files": sorted(manifest_files, key=lambda x: x["path"])}
    (OUT / "SHARE-MANIFEST.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    lines = []
    for p in sorted(OUT.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            lines.append(f"{sha(p)}  {p.relative_to(OUT).as_posix()}")
    (OUT / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    # Convenient single upload archive (the folder itself is the primary deliverable).
    if ARCHIVE.exists():
        ARCHIVE.unlink()
    with zipfile.ZipFile(ARCHIVE, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(OUT.rglob("*")):
            if p.is_file():
                # Already-compressed payloads stay stored; text/json/docs deflate.
                method = zipfile.ZIP_STORED if p.suffix.lower() in (".zip", ".pdf", ".png", ".jpg", ".docx") else zipfile.ZIP_DEFLATED
                z.write(p, f"{NAME}/{p.relative_to(OUT).as_posix()}", compress_type=method)
    # Validate all listed hashes and archive integrity.
    for line in (OUT / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        h, rel = line.split("  ", 1)
        assert sha(OUT / rel) == h, rel
    with zipfile.ZipFile(ARCHIVE) as z:
        assert z.testzip() is None
        assert len(z.namelist()) == sum(1 for p in OUT.rglob("*") if p.is_file())
    print(f"FOLDER {OUT} · {sum(1 for p in OUT.rglob('*') if p.is_file())} files · {sum(p.stat().st_size for p in OUT.rglob('*') if p.is_file())/1048576:.2f} MiB")
    print(f"ARCHIVE {ARCHIVE} · {ARCHIVE.stat().st_size/1048576:.2f} MiB · sha256 {sha(ARCHIVE)}")
    for p in sorted(OUT.rglob("*")):
        if p.is_file(): print(f"  {p.stat().st_size:>10}  {p.relative_to(OUT).as_posix()}")


if __name__ == "__main__":
    main()
