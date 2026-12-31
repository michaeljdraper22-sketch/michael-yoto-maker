"""Package chosen TOYO Icon Lab pixel-batch winners as a checked chapter-icon release.

This only copies already-rendered local drafts, checks their bytes, and writes review/report
files. It never publishes, approves, or changes a Yoto card.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from .icon_job import _font

ROOT = Path(__file__).resolve().parent.parent


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def slug(title: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")


def review_sheet(items: list[dict], dst: Path) -> None:
    cols, cell_w, cell_h, gap, margin, header = 4, 248, 300, 18, 26, 132
    rows = (len(items) + cols - 1) // cols
    w = margin * 2 + cols * cell_w + (cols - 1) * gap
    h = header + rows * cell_h + (rows - 1) * gap + margin
    paper, ink, muted, gold = (248, 243, 230), (42, 32, 24), (116, 96, 74), (237, 174, 57)
    canvas = Image.new("RGB", (w, h), paper)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((margin, 24, margin + 74, 98), radius=18, fill=gold)
    draw.text((margin + 37, 61), "CG", font=_font(34, bold=True), fill=ink, anchor="mm")
    draw.text((margin + 94, 27), "Curious George - Perchance to pixel icon test", font=_font(35, bold=True), fill=ink)
    draw.text((margin + 95, 76), "Perchance Flat Style Icon sources -> TOYO Icon Lab 16x16 RGBA finals",
              font=_font(17), fill=muted)
    for index, item in enumerate(items):
        col, row = index % cols, index // cols
        x, y = margin + col * (cell_w + gap), header + row * (cell_h + gap)
        draw.rounded_rectangle((x, y, x + cell_w, y + cell_h), radius=20,
                               fill=(255, 252, 243), outline=(224, 211, 187), width=2)
        icon = Image.open(item["_png"]).convert("RGBA")
        big = icon.resize((160, 160), Image.Resampling.NEAREST)
        tx, ty = x + 44, y + 16
        draw.rounded_rectangle((tx - 7, ty - 7, tx + 167, ty + 167), radius=16, fill=(42, 32, 24))
        canvas.paste(big, (tx, ty), big)
        draw.text((x + 16, y + 190), f"{item['number']:02d}", font=_font(26, bold=True), fill=(190, 111, 25))
        title = item["title"]
        # Two lines at most, measured with the actual font.
        f = _font(15, bold=True)
        words, lines, line = title.split(), [], ""
        for word in words:
            trial = (line + " " + word).strip()
            if draw.textlength(trial, font=f) <= cell_w - 76 or not line:
                line = trial
            else:
                lines.append(line); line = word
        if line:
            lines.append(line)
        if len(lines) > 2:
            lines = lines[:2]
            while draw.textlength(lines[1] + "…", font=f) > cell_w - 76:
                lines[1] = lines[1][:-1]
            lines[1] += "…"
        for j, t in enumerate(lines):
            draw.text((x + 54, y + 192 + 20 * j), t, font=f, fill=ink)
        draw.text((x + 16, y + 241), item["treatment"], font=_font(14), fill=muted)
        for i, bg in enumerate(((250, 222, 166), (255, 255, 250), (24, 31, 45))):
            cx, cy = x + 16 + i * 32, y + 266
            draw.rounded_rectangle((cx - 3, cy - 3, cx + 19, cy + 19), radius=4, fill=bg)
            canvas.paste(icon, (cx, cy), icon)
    canvas.save(dst, "PNG", optimize=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--zip", required=True)
    args = ap.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    batch_dir = Path(args.manifest).parent
    selection = json.loads(Path(args.selection).read_text(encoding="utf-8"))
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise SystemExit("output must be new or empty")
    for d in ("png-16x16", "sources-selected", "pixel-ladder"):
        (out / d).mkdir(parents=True, exist_ok=True)
    records = []
    for item in manifest["items"]:
        choice = selection[str(item["number"])]
        stage_key, palette = choice["stageKey"], choice["palette"]
        cand = next(c for c in item["candidates"] if c["stageKey"] == stage_key and c["palette"] == palette)
        chosen = batch_dir / cand["file"]
        raw = chosen.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == cand["sha256"]
        icon = Image.open(chosen)
        assert icon.size == (16, 16) and icon.mode == "RGBA"
        n, base = item["number"], slug(item["title"])
        final = out / "png-16x16" / f"{n:02d}-{base}.png"
        shutil.copyfile(chosen, final)
        src_rel = item["source"]["file"]
        src = batch_dir.parent / "sources" / src_rel
        assert src.is_file(), src
        src_dst = out / "sources-selected" / f"{n:02d}-{base}-perchance{src.suffix}"
        shutil.copyfile(src, src_dst)
        ladder_dst = out / "pixel-ladder" / f"{n:02d}-{base}"
        ladder_dst.mkdir(parents=True, exist_ok=True)
        for c in item["candidates"]:
            shutil.copyfile(batch_dir / c["file"], ladder_dst / (Path(c["file"]).name))
        records.append({
            "number": n, "title": item["title"], "file": str(final.relative_to(out)).replace("\\", "/"),
            "sha256": sha(final), "bytes": final.stat().st_size, "width": 16, "height": 16, "mode": "RGBA",
            "treatment": choice["treatment"], "stageKey": stage_key, "palette": palette,
            "why": choice["why"], "sourceFile": str(src_dst.relative_to(out)).replace("\\", "/"),
            "sourceSha256": sha(src_dst), "sourceBytes": src_dst.stat().st_size,
            "sourceWidth": item["source"]["width"], "sourceHeight": item["source"]["height"],
            "candidateFile": cand["file"], "_png": str(final),
        })
    sheet = out / "review-sheet.png"
    review_sheet(records, sheet)
    for r in records:
        r.pop("_png")
    exported = {
        "schema": "toyo.chapter-icon-perchance-export.v1",
        "title": manifest["title"], "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "count": len(records), "allChosenAndVerified": True,
        "generator": "Perchance AI Text-to-Image Generator in a normal browser (Chrome chapters 1-4; Edge chapters 5-7). Actual JPEG/PNG result data recovered from the generator frame or Edge image clipboard. Art direction Flat Style Icon, Square. Source art 768x768.",
        "pipeline": "Fresh Curious George research plan -> Perchance source prompts -> 7 chapter sources -> TOYO Icon Lab compute.pixel_batch, 4 strengths × 2 palettes = 56 deterministic 16x16 RGBA candidates -> one reviewed winner per chapter.",
        "reviewSheet": "review-sheet.png", "reviewSheetSha256": sha(sheet),
        "candidateLadderCount": 56, "approved": False, "yotoChanged": False, "items": records,
    }
    (out / "manifest.json").write_text(json.dumps(exported, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(args.zip, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.rglob("*")):
            if p.is_file():
                z.write(p, str(p.relative_to(out)))
    print(json.dumps({"ok": True, "count": len(records), "candidateCount": 56, "zip": args.zip, "zipBytes": Path(args.zip).stat().st_size, "reviewSheetSha256": sha(sheet)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
