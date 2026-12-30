"""Run the deterministic Icon Lab pixel ladder over a chapter batch.

This is the multi-source companion to ``compute.icon_job``: each manifest item
is one owned illustration (a chapter source, not a generated image), and gets
the same eight 16x16 RGBA outputs: Soft / Balanced / Crisp / Crisp+ in Classic
and Vivid. It also writes a contact sheet, a hashed manifest and an optional
ZIP. It never calls a model, creates accounts, reads app settings or writes to
Yoto.

Manifest shape (paths are relative to the manifest file unless absolute)::

    {
      "batchId": "curious-george",
      "title": "Curious George",
      "items": [
        {"id": "ch-1", "title": "Curious George",
         "sourceFile": "sources/01.png"}
      ]
    }

Run locally::

    python -m compute.pixel_batch --manifest manifest.json \
      --output deliverables/pixel-batch --zip deliverables/pixel-batch.zip
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from service import iconlab_pixels

from .icon_job import MAX_INPUT_BYTES, ComputeError, _font, parse_crop

SCHEMA = "mym.icon-pixel-batch.v1"
STAGES = (1, 2, 3, 4)
PALETTES = ("classic", "vivid")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _safe_id(value: Any, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip())
    text = text.strip(".-")
    if not text or not SAFE_ID_RE.fullmatch(text):
        return fallback
    return text


def _load_manifest(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ComputeError("manifest could not be read: %s" % exc) from None
    if not isinstance(data, dict):
        raise ComputeError("manifest must be a JSON object.")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ComputeError("manifest needs a non-empty items list.")
    return data


def _source_path(manifest_dir: Path, raw: str) -> Path:
    value = Path(str(raw or "").strip()).expanduser()
    if not str(raw or "").strip():
        raise ComputeError("sourceFile is required.")
    return value if value.is_absolute() else (manifest_dir / value)


def _load_image(path: Path) -> tuple[Image.Image, bytes, dict]:
    if not path.is_file():
        raise ComputeError("source file does not exist: %s" % path)
    data = path.read_bytes()
    if len(data) > MAX_INPUT_BYTES:
        raise ComputeError("source image is larger than 10 MiB: %s" % path)
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = str(probe.format or "").upper()
            width, height = probe.size
            if width < 16 or height < 16:
                raise ComputeError("source image must be at least 16x16: %s" % path)
            probe.load()
            image = probe.convert("RGB")
    except ComputeError:
        raise
    except Exception as exc:
        raise ComputeError("source did not decode as an image: %s" % path) from None
    return image, data, {"format": fmt.lower(), "width": width, "height": height}


def _render_item(item: dict, manifest_dir: Path, out_dir: Path, index: int) -> dict:
    item_id = _safe_id(item.get("id"), "item-%02d" % index)
    title = str(item.get("title") or item_id).strip()[:160]
    source = _source_path(manifest_dir, item.get("sourceFile") or item.get("source_file"))
    crop = parse_crop(item.get("crop"))
    image, data, source_meta = _load_image(source)
    target = out_dir / "chapters" / ("%02d-%s" % (index, item_id))
    target.mkdir(parents=True, exist_ok=True)
    candidates = []
    for stage in STAGES:
        stage_row = iconlab_pixels.stage_info(stage)
        for palette in PALETTES:
            icon, info = iconlab_pixels.render_candidate(
                image, stage, palette, colours=16,
                crop_box=None if crop is None else [
                    int(round(crop[0] * source_meta["width"])),
                    int(round(crop[1] * source_meta["height"])),
                    int(round(crop[2] * source_meta["width"])),
                    int(round(crop[3] * source_meta["height"])),
                ],
                rounding_radius=2,
            )
            name = "%s-%s.png" % (stage_row["key"], palette)
            dest = target / name
            icon.save(dest, "PNG", optimize=True)
            digest = hashlib.sha256(dest.read_bytes()).hexdigest()
            candidates.append({
                "stage": stage,
                "stageKey": stage_row["key"],
                "stageLabel": stage_row["label"],
                "palette": palette,
                "paletteLabel": "Vivid" if palette == "vivid" else "Classic",
                "file": str(dest.relative_to(out_dir)).replace("\\", "/"),
                "sha256": digest,
                "width": 16,
                "height": 16,
                "recommended": stage == 3 and palette == "classic",
                "warnings": [],
                "metrics": info,
            })
    by_key = {(c["stage"], c["palette"]): c for c in candidates}
    for palette in PALETTES:
        plus = by_key[(4, palette)]
        base = by_key[(3, palette)]
        plus["warnings"] = iconlab_pixels.over_dark_warning(
            plus["metrics"], base["metrics"])
    return {
        "id": item_id,
        "title": title,
        "kind": str(item.get("kind") or "chapter"),
        "number": item.get("number"),
        "source": {
            "file": str(source.name),
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            **source_meta,
        },
        "crop": crop,
        "candidates": candidates,
    }


def _contact_sheet(items: list[dict], out_path: Path, title: str) -> None:
    cell = 112
    pad = 14
    label_w = 360
    header_h = 112
    row_h = cell + 38
    cols = len(STAGES) * len(PALETTES)
    width = label_w + cols * (cell + pad) + pad
    height = header_h + len(items) * row_h + pad
    canvas = Image.new("RGB", (width, height), (245, 241, 231))
    draw = ImageDraw.Draw(canvas)
    title_font = _font(28, bold=True)
    label_font = _font(15, bold=True)
    small_font = _font(13)
    draw.text((pad, 12), title[:78], fill=(32, 27, 23), font=title_font)
    draw.text((pad, 48), "Deterministic Icon Lab ladder - 16x16 RGBA, advisory only.",
              fill=(92, 82, 72), font=small_font)
    col_labels = []
    for stage in STAGES:
        name = iconlab_pixels.stage_info(stage)["label"]
        short = {
            "Soft": "Soft",
            "Balanced": "Balanced",
            "Crisp": "Crisp",
            "Crisp+ / ink emphasis": "Crisp+",
        }.get(name, name.split(" / ")[0])
        for palette in PALETTES:
            col_labels.append((short, "Vivid" if palette == "vivid" else "Classic"))
    for col, (name, palette) in enumerate(col_labels):
        x = label_w + col * (cell + pad) + pad
        draw.text((x, 72), name, fill=(70, 60, 52), font=small_font)
        draw.text((x, 88), palette, fill=(112, 101, 90), font=small_font)
    for row, item in enumerate(items):
        y = header_h + row * row_h
        line = "%s - %s" % (item.get("number") or row + 1, item.get("title") or item.get("id"))
        draw.text((pad, y + 10), line[:39], fill=(28, 24, 20), font=label_font)
        draw.text((pad, y + 36), item.get("kind") or "", fill=(110, 100, 90), font=small_font)
        draw.text((pad, y + 58), "source: %s" % item.get("source", {}).get("file", "")[:38],
                  fill=(110, 100, 90), font=small_font)
        for col, cand in enumerate(item.get("candidates") or []):
            x = label_w + col * (cell + pad) + pad
            icon_path = out_path.parent / cand["file"]
            try:
                icon = Image.open(icon_path).convert("RGBA").resize((cell, cell), Image.Resampling.NEAREST)
            except Exception:
                continue
            bg = Image.new("RGB", (cell, cell), (255, 251, 242))
            bg.paste(icon, (0, 0), icon)
            canvas.paste(bg, (x, y))
            draw.rectangle((x - 1, y - 1, x + cell, y + cell), outline=(205, 194, 176))
            if cand.get("recommended"):
                draw.rectangle((x - 3, y - 3, x + cell + 2, y + cell + 2), outline=(214, 149, 36), width=3)
    canvas.save(out_path, "PNG", optimize=True)


def run_batch(manifest_path: str | Path, output: str | Path,
              zip_path: str | Path | None = None) -> dict:
    manifest_path = Path(manifest_path).resolve()
    out_dir = Path(output)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ComputeError("output directory must be new or empty.")
    out_dir.mkdir(parents=True, exist_ok=True)
    data = _load_manifest(manifest_path)
    items = []
    seen = set()
    for index, raw_item in enumerate(data["items"], 1):
        if not isinstance(raw_item, dict):
            raise ComputeError("each manifest item must be an object.")
        item = _render_item(raw_item, manifest_path.parent, out_dir, index)
        if item["id"] in seen:
            raise ComputeError("duplicate manifest item id: %s" % item["id"])
        seen.add(item["id"])
        items.append(item)
    title = str(data.get("title") or data.get("batchId") or "Icon pixel batch").strip()
    sheet_path = out_dir / "contact-sheet.png"
    _contact_sheet(items, sheet_path, title)
    result = {
        "schema": SCHEMA,
        "batchId": _safe_id(data.get("batchId"), "batch"),
        "title": title[:160],
        "cardId": str(data.get("cardId") or ""),
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "itemCount": len(items),
        "candidateCount": sum(len(i["candidates"]) for i in items),
        "contactSheet": sheet_path.name,
        "contactSheetSha256": hashlib.sha256(sheet_path.read_bytes()).hexdigest(),
        "notice": "All candidates are drafts for human review. No card or Yoto state was changed.",
        "items": items,
    }
    manifest_out = out_dir / "manifest.json"
    manifest_out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if zip_path:
        target = Path(zip_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(out_dir.rglob("*")):
                if path.is_file():
                    archive.write(path, str(path.relative_to(out_dir)))
        result["zip"] = str(target)
        result["zipBytes"] = target.stat().st_size
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the CPU pixel ladder over a chapter batch")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--zip", default="")
    args = parser.parse_args(argv)
    try:
        summary = run_batch(args.manifest, args.output, args.zip or None)
    except ComputeError as exc:
        print("pixel batch failed: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps({
        "ok": True, "batchId": summary["batchId"], "items": summary["itemCount"],
        "candidates": summary["candidateCount"], "contactSheet": summary["contactSheet"],
        "manifest": str(Path(args.output) / "manifest.json"),
        **({"zip": summary["zip"], "zipBytes": summary["zipBytes"]} if summary.get("zip") else {}),
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
