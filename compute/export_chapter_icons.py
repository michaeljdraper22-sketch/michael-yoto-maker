"""Export selected Icon Lab winners as a portable TOYO chapter-icon release.

This is the CPU-only final packaging step. It reads the local Icon Lab API, verifies each chosen
16x16 RGBA candidate against its recorded SHA-256, writes friendly chapter filenames, a fresh
review sheet, selected model sources, a hashed manifest, and an optional ZIP. It never approves,
applies, publishes, changes a Yoto card, or reads a credential.

Example::

    python -m compute.export_chapter_icons --run curious-live-20261230 \
      --output deliverables/curious-george-toyo-live-20261230
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .icon_job import ComputeError, _font

SCHEMA = "toyo.chapter-icon-export.v1"
DEFAULT_URL = "http://127.0.0.1:8766"
OPTION_LABELS = {
    ("2", "classic"): "Balanced / Classic",
    ("2", "vivid"): "Balanced / Vivid",
    ("3", "classic"): "Crisp / Classic",
    ("3", "vivid"): "Crisp / Vivid",
    ("4", "classic"): "Crisp+ / Classic",
    ("4", "vivid"): "Crisp+ / Vivid",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(url: str, timeout: float = 30.0) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ComputeError(f"Local Icon Lab request failed: {url.split('/api/')[-1]}") from exc


def _json(url: str) -> dict[str, Any]:
    try:
        value = json.loads(_read(url).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ComputeError("Local Icon Lab returned invalid JSON.") from exc
    if not isinstance(value, dict):
        raise ComputeError("Local Icon Lab returned an unexpected response.")
    return value


def _slug(title: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    return value[:64] or "chapter"


def _chapter_no(project_id: str, run: str) -> int | None:
    rest = project_id[len(run) + 1 :] if project_id.startswith(run + "-") else project_id
    match = re.match(r"^0*(\d+)(?:-|$)", rest)
    return int(match.group(1)) if match else None


def _asset_url(base: str, project_id: str, asset_id: str) -> str:
    return (
        base
        + "/api/iconlab/projects/"
        + urllib.parse.quote(project_id, safe="")
        + "/asset/"
        + urllib.parse.quote(asset_id, safe="")
    )


def _decision_reasons(run: str) -> dict[int, str]:
    ledger = ROOT / "runtime" / "lean-icon" / run / "decisions.json"
    if not ledger.is_file():
        return {}
    try:
        rows = json.loads(ledger.read_text(encoding="utf-8")).get("decisions") or []
    except (OSError, json.JSONDecodeError):
        return {}
    reasons: dict[int, str] = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("chapter"), int):
            reasons[row["chapter"]] = str(row.get("why") or "")
    return reasons


def _review_sheet(items: list[dict[str, Any]], out_path: Path, title: str) -> None:
    """Make a bright, human-readable all-chapter final board at large and real 1x size."""

    cols = 4
    rows = (len(items) + cols - 1) // cols
    margin, gap, cell_w, cell_h, header = 26, 18, 248, 300, 132
    width = margin * 2 + cols * cell_w + (cols - 1) * gap
    height = header + rows * cell_h + (rows - 1) * gap + margin + 38
    paper = (248, 243, 230)
    ink = (42, 32, 24)
    muted = (116, 96, 74)
    gold = (237, 174, 57)
    canvas = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((margin, 24, margin + 74, 98), radius=18, fill=gold)
    draw.text((margin + 37, 61), "CG", font=_font(34, bold=True), fill=ink, anchor="mm")
    draw.text((margin + 94, 27), title[:68], font=_font(35, bold=True), fill=ink)
    draw.text(
        (margin + 95, 76),
        "Fresh transcript-grounded directions - seven local model sources - 16x16 RGBA finals",
        font=_font(17),
        fill=muted,
    )
    for index, item in enumerate(items):
        col, row = index % cols, index // cols
        x = margin + col * (cell_w + gap)
        y = header + row * (cell_h + gap)
        draw.rounded_rectangle((x, y, x + cell_w, y + cell_h), radius=20, fill=(255, 252, 243),
                               outline=(224, 211, 187), width=2)
        icon = Image.open(item["_png_path"]).convert("RGBA")
        big = icon.resize((160, 160), Image.Resampling.NEAREST)
        tile_x, tile_y = x + 44, y + 16
        draw.rounded_rectangle((tile_x - 7, tile_y - 7, tile_x + 167, tile_y + 167), radius=16,
                               fill=(42, 32, 24))
        canvas.paste(big, (tile_x, tile_y), big)
        draw.text((x + 16, y + 192), f"{item['number']:02d}", font=_font(27, bold=True),
                  fill=(190, 111, 25))
        title_font = _font(15, bold=True)
        words = str(item["title"]).split()
        lines: list[str] = []
        line = ""
        for word in words:
            trial = (line + " " + word).strip()
            if draw.textlength(trial, font=title_font) <= cell_w - 72 or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        if line:
            lines.append(line)
        if len(lines) > 2:
            lines = lines[:2]
            while draw.textlength(lines[1] + "...", font=title_font) > cell_w - 72:
                lines[1] = lines[1][:-1]
            lines[1] += "..."
        for line_no, title_line in enumerate(lines):
            draw.text((x + 54, y + 196 + line_no * 20), title_line, font=title_font, fill=ink)
        draw.text((x + 16, y + 242), str(item["treatment"]), font=_font(14), fill=muted)
        # The three 1x chips are the actual 16px bytes on warm, white, and navy fields.
        for chip_i, bg in enumerate(((250, 222, 166), (255, 255, 250), (24, 31, 45))):
            cx = x + 16 + chip_i * 32
            cy = y + 266
            draw.rounded_rectangle((cx - 3, cy - 3, cx + 19, cy + 19), radius=4, fill=bg)
            canvas.paste(icon, (cx, cy), icon)
        draw.text((x + 130, y + 265), "1x: warm / light / dark", font=_font(10), fill=muted)
    footer = (
        "Prepared from fresh Yoto card audio transcription and public research. "
        "Local winner selection only - no Yoto card or live state was changed."
    )
    draw.text((margin, height - 40), footer, font=_font(14), fill=muted)
    canvas.save(out_path, "PNG", optimize=True)


def export_release(run: str, output: str | Path, *, zip_path: str | Path | None = None,
                   base_url: str = DEFAULT_URL, title: str = "Curious George",
                   generator: str = "") -> dict[str, Any]:
    """Read verified local winners through the API and write a new release directory."""

    run = str(run or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,80}", run):
        raise ComputeError("run must be a lowercase project-prefix string.")
    out = Path(output)
    if out.exists() and any(out.iterdir()):
        raise ComputeError("output directory must be new or empty.")
    out.mkdir(parents=True, exist_ok=True)
    base = base_url.rstrip("/")
    overview = _json(base + "/api/iconlab")
    projects = [p for p in overview.get("projects") or [] if str(p.get("id") or "").startswith(run + "-")]
    if not projects:
        raise ComputeError("No local Icon Lab projects found for this run.")
    projects.sort(key=lambda p: (_chapter_no(str(p.get("id") or ""), run) or 999, str(p.get("id"))))
    reasons = _decision_reasons(run)
    items: list[dict[str, Any]] = []
    icon_dir = out / "png-16x16"
    raw_dir = out / "sources-selected"
    icon_dir.mkdir()
    raw_dir.mkdir()
    seen: set[int] = set()
    for project_row in projects:
        project_id = str(project_row.get("id") or "")
        number = _chapter_no(project_id, run)
        if number is None or number in seen:
            raise ComputeError("Project run contains an invalid or duplicate chapter number.")
        seen.add(number)
        project = _json(base + "/api/iconlab/projects/" + urllib.parse.quote(project_id, safe="") + "?quick=1").get("project")
        if not isinstance(project, dict):
            raise ComputeError("Project detail missing.")
        winner = project.get("winner") or {}
        candidate_id = str(winner.get("candidateId") or "")
        raw_id = str(winner.get("rawId") or "")
        if not candidate_id or not raw_id:
            raise ComputeError(f"Chapter {number:02d} has no local chosen winner.")
        candidate = next((c for c in project.get("candidates") or [] if c.get("id") == candidate_id), None)
        raw = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
        if not isinstance(candidate, dict) or not isinstance(raw, dict):
            raise ComputeError(f"Chapter {number:02d} winner metadata is incomplete.")
        icon_bytes = _read(_asset_url(base, project_id, candidate_id))
        if _sha(icon_bytes) != candidate.get("sha256") or _sha(icon_bytes) != winner.get("sha256"):
            raise ComputeError(f"Chapter {number:02d} winner SHA mismatch.")
        with Image.open(io.BytesIO(icon_bytes)) as image:
            image.load()
            if image.size != (16, 16) or image.mode != "RGBA":
                raise ComputeError(f"Chapter {number:02d} winner is not 16x16 RGBA.")
        raw_bytes = _read(_asset_url(base, project_id, raw_id))
        if _sha(raw_bytes) != raw.get("sha256"):
            raise ComputeError(f"Chapter {number:02d} source SHA mismatch.")
        # The selected project title is the human-safe chapter label after the run prefix.
        title_text = re.split(r"\s+·\s+", str(project.get("title") or ""), maxsplit=2)[-1].strip()
        if not title_text:
            title_text = f"Chapter {number:02d}"
        selected_name = f"{number:02d}-{_slug(title_text)}.png"
        icon_path = icon_dir / selected_name
        icon_path.write_bytes(icon_bytes)
        raw_path = raw_dir / f"{number:02d}-{_slug(title_text)}-source.png"
        raw_path.write_bytes(raw_bytes)
        key = (str(candidate.get("stage")), str(candidate.get("palette")))
        treatment = OPTION_LABELS.get(key, f"Stage {candidate.get('stage')} / {candidate.get('palette')}")
        items.append({
            "number": number,
            "title": title_text,
            "file": icon_path.relative_to(out).as_posix(),
            "sha256": _sha(icon_bytes),
            "bytes": len(icon_bytes),
            "width": 16,
            "height": 16,
            "mode": "RGBA",
            "treatment": treatment,
            "candidateId": candidate_id,
            "rawId": raw_id,
            "rawSlot": raw.get("slot"),
            "rawRound": raw.get("round"),
            "rawFile": raw_path.relative_to(out).as_posix(),
            "rawSha256": _sha(raw_bytes),
            "why": reasons.get(number, ""),
            "_png_path": icon_path,
        })
    sheet_path = out / "review-sheet.png"
    _review_sheet(items, sheet_path, title)
    created = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    manifest = {
        "schema": SCHEMA,
        "title": title,
        "run": run,
        "createdAt": created,
        "count": len(items),
        "allChosenAndVerified": True,
        "generator": generator,
        "reviewSheet": sheet_path.name,
        "reviewSheetSha256": _sha(sheet_path.read_bytes()),
        "approvalApplied": False,
        "yotoChanged": False,
        "items": [{k: v for k, v in item.items() if not k.startswith("_")} for item in items],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    if zip_path:
        zip_target = Path(zip_path)
        zip_target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(out.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(out).as_posix())
        manifest["zip"] = str(zip_target)
        manifest["zipBytes"] = zip_target.stat().st_size
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--zip", default="")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--title", default="Curious George")
    parser.add_argument("--generator", default="")
    args = parser.parse_args(argv)
    try:
        result = export_release(args.run, args.output, zip_path=args.zip or None, base_url=args.url,
                                title=args.title, generator=args.generator)
    except ComputeError as exc:
        print(f"export failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "schema": result["schema"], "count": result["count"],
                      "output": str(Path(args.output)), **({"zip": result["zip"]} if result.get("zip") else {})}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
