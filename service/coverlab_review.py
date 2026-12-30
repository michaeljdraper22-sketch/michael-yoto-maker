"""Pillow-only review sheets for flagged Cover Art Lab cards.

No model or network call happens here.  A numbered thumbnail sheet is a small
working image for choosing between active finalists; a proof is an exact copy
of one 720 x 1141 master when lettering or edges need a closer look.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

REVIEW_VERSION = "coverlab-review-v1"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
ASSET_REL = re.compile(r"^treatments/[A-Za-z0-9._-]+\.(?:jpe?g|png|webp)$", re.I)

THUMB_W = 300
THUMB_H = 475
GAP = 20
MARGIN = 28
HEADER_H = 82
CAPTION_H = 58
FOOTER_H = 42
ROUTINE_WARNING = "Metadata matched automatically; printed title/author/edition have not been OCR-verified."


class ReviewSheetError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)


def _text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _rank(t: dict) -> float:
    try:
        return float(t.get("rankScore") or 0)
    except (TypeError, ValueError):
        return 0.0


def _sorted_active(treatments: list[dict]) -> list[dict]:
    return sorted(
        [t for t in treatments if isinstance(t, dict) and not t.get("rejected")],
        key=lambda t: (-_rank(t), str(t.get("id") or "")),
    )


def _font(size: int, *, bold: bool = False):
    windir = Path(os.environ.get("WINDIR") or r"C:\Windows")
    names = ("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")
    candidates = [str(windir / "Fonts" / name) for name in names] + [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, max(9, int(size)))
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=max(9, int(size)))
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def _ellipsize(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    text = _text(text)
    if not text or draw.textlength(text, font=font) <= max_width:
        return text
    suffix = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid].rstrip() + suffix, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + suffix


def _kind_label(t: dict) -> str:
    return _text(t.get("kindLabel") or {
        "portrait": "Published portrait",
        "trimmed": "Trimmed packaging portrait",
        "ambient": "Ambient artwork wrap",
        "original": "Generated original illustration",
    }.get(t.get("kind"), t.get("kind") or "Artwork"))


def _provider_label(t: dict) -> str:
    return _text(t.get("sourceProviderLabel") or t.get("sourceProvider") or "unknown source")


def _image_caption_label(t: dict) -> str:
    """A shorter on-image caption; the tool legend carries the full label."""
    short = {
        "portrait": "Portrait",
        "trimmed": "Trimmed packaging",
        "ambient": "Ambient wrap",
        "original": "Generated original",
    }.get(t.get("kind"), _kind_label(t))
    return f"{short} · {_provider_label(t)}"


def _review_warnings(t: dict) -> list[str]:
    # The routine generic "not OCR-verified" advisory is on every catalogue
    # treatment.  A legend warning count should point the reviewer at the
    # specific risk, not inflate it with that always-present note.
    return [str(w) for w in (t.get("warnings") or []) if str(w).strip() and _text(w) != ROUTINE_WARNING]


def _legend_item(t: dict, number: int | None = None) -> dict:
    warnings = _review_warnings(t)
    short_warning = _text(warnings[0]) if warnings else ""
    if len(short_warning) > 140:
        short_warning = short_warning[:137].rstrip() + "…"
    row = {}
    if number is not None:
        row["number"] = number
    row.update({
        "treatmentId": str(t.get("id") or ""),
        "label": f"{_kind_label(t)} · {_provider_label(t)}",
        "warningCount": len(warnings),
        "shortWarning": short_warning,
        "reviewNote": _text(t.get("reviewNote") or ""),
    })
    return row


def _master_path(project_dir: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not ASSET_REL.match(rel):
        raise ReviewSheetError("Invalid review artwork asset.", 404)
    root = Path(project_dir).resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        raise ReviewSheetError("The finalist artwork is missing from disk.", 404)
    return path


def _open_master(project_dir: Path, rel: str) -> Image.Image:
    path = _master_path(project_dir, rel)
    try:
        with Image.open(path) as im:
            im.load()
            return ImageOps.exif_transpose(im).convert("RGB")
    except Exception as exc:
        raise ReviewSheetError("Could not read the finalist artwork: " + type(exc).__name__, 422)


def _atomic_write_jpeg(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{secrets.token_hex(3)}.tmp")
    try:
        im.convert("RGB").save(tmp, "JPEG", quality=89, subsampling=1, optimize=True)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _cache_key(mode: str, active: list[dict], treatment_id: str = "") -> str:
    parts = [REVIEW_VERSION, mode, treatment_id]
    for t in active:
        parts.extend([
            str(t.get("id") or ""),
            str(t.get("relPath") or ""),
            str(t.get("sha256") or ""),
            str(t.get("createdAt") or ""),
        ])
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _render_sheet(project: dict, project_dir: Path, active: list[dict]) -> tuple[Image.Image, list[dict]]:
    n = len(active)
    cols = min(3, n)
    rows = (n + cols - 1) // cols
    width = MARGIN * 2 + cols * THUMB_W + (cols - 1) * GAP
    height = HEADER_H + rows * (THUMB_H + CAPTION_H) + (rows - 1) * GAP + FOOTER_H + MARGIN
    canvas = Image.new("RGB", (width, height), (15, 20, 29))
    draw = ImageDraw.Draw(canvas)
    gold = (255, 193, 94)
    cream = (245, 239, 225)
    muted = (154, 169, 185)
    notice = (255, 146, 116)

    draw.text((MARGIN, 15), "EXCEPTION REVIEW  ·  ACTIVE FINALISTS", font=_font(16, bold=True), fill=gold)
    title = _text(project.get("title") or "Untitled card")
    author = _text(project.get("author"))
    heading = title + (f"  —  {author}" if author else "")
    draw.text((MARGIN, 41), _ellipsize(draw, heading, _font(25, bold=True), width - 2 * MARGIN),
              font=_font(25, bold=True), fill=cream)

    legend: list[dict] = []
    label_font = _font(16, bold=True)
    count_font = _font(14)
    number_font = _font(27, bold=True)
    for i, t in enumerate(active):
        number = i + 1
        legend.append(_legend_item(t, number))
        x = MARGIN + (i % cols) * (THUMB_W + GAP)
        y = HEADER_H + (i // cols) * (THUMB_H + CAPTION_H + GAP)
        master = _open_master(project_dir, str(t.get("relPath") or ""))
        # Fit without stretching, preserving any unexpected aspect as a clear
        # letterboxed warning rather than silently distorting the artwork.
        fitted = ImageOps.contain(master, (THUMB_W, THUMB_H), Image.Resampling.LANCZOS)
        cell = Image.new("RGB", (THUMB_W, THUMB_H), (9, 13, 19))
        cell.paste(fitted, ((THUMB_W - fitted.width) // 2, (THUMB_H - fitted.height) // 2))
        canvas.paste(cell, (x, y))
        draw.rectangle((x, y, x + THUMB_W - 1, y + THUMB_H - 1), outline=(59, 70, 86), width=1)

        # Keep the number and caption BELOW the artwork: an overlaid badge
        # would hide the first printed letters of covers like "Winnie-the-Pooh".
        caption_y = y + THUMB_H + 8
        badge_w, badge_h = (48, 44) if number < 10 else (56, 44)
        bx, by = x, caption_y
        draw.rounded_rectangle((bx, by, bx + badge_w, by + badge_h), radius=9,
                               fill=gold, outline=(20, 24, 32), width=2)
        draw.text((bx + badge_w / 2, by + badge_h / 2 - 1), str(number),
                  font=number_font, fill=(20, 24, 32), anchor="mm")

        text_x = bx + badge_w + 10
        text_w = max(40, x + THUMB_W - text_x)
        label = _image_caption_label(t)
        draw.text((text_x, caption_y - 1), _ellipsize(draw, label, label_font, text_w),
                  font=label_font, fill=cream)
        warnings = _review_warnings(t)
        if warnings:
            count_text = f"! {len(warnings)} warning{'s' if len(warnings) != 1 else ''}"
            count_color = notice
        else:
            count_text = "No listed warning"
            count_color = muted
        draw.text((text_x, caption_y + 24), _ellipsize(draw, count_text, count_font, text_w),
                  font=count_font, fill=count_color)

    footer_y = HEADER_H + rows * (THUMB_H + CAPTION_H) + (rows - 1) * GAP
    draw.line((MARGIN, footer_y + 3, width - MARGIN, footer_y + 3), fill=(47, 58, 74), width=1)
    draw.text((MARGIN, footer_y + 13),
              "Numbers map to treatment IDs in the tool legend. A recommendation is not approval.",
              font=_font(15), fill=muted)
    return canvas, legend


def build_review(project: dict, project_dir: Path, cache_dir: Path, *,
                 mode: str = "contact", treatment_id: str = "") -> dict:
    """Build or reuse a contact sheet or exact-master proof from local files."""
    project = project if isinstance(project, dict) else {}
    pid = str(project.get("id") or "")
    if not SAFE_ID.match(pid):
        raise ReviewSheetError("Invalid cover project id.", 400)
    mode = str(mode or "contact").strip().lower()
    if mode not in ("contact", "proof"):
        raise ReviewSheetError("Review mode must be 'contact' or 'proof'.", 400)
    active = _sorted_active(project.get("treatments") or [])
    if not active:
        raise ReviewSheetError(
            "This flagged card has no active finalist artwork to review visually. Use the disposition reasons or ask the user for direction.",
            409,
        )
    if mode == "proof" and not treatment_id:
        raise ReviewSheetError("A proof needs the treatmentId of one active finalist.", 400)
    if mode == "contact" and treatment_id:
        raise ReviewSheetError("treatmentId is only used with mode='proof'.", 400)

    project_dir = Path(project_dir).resolve()
    cache_root = Path(cache_dir).resolve() / pid
    key = _cache_key(mode, active, treatment_id if mode == "proof" else "")
    out_path = cache_root / f"{mode}-{key}.jpg"

    if mode == "proof":
        target = next((t for t in active if str(t.get("id") or "") == treatment_id), None)
        if target is None:
            raise ReviewSheetError(
                "That treatmentId is not an active finalist in this project. Use an active ID from coverlab_get or the contact-sheet legend.",
                404,
            )
        source = _master_path(project_dir, str(target.get("relPath") or ""))
        cached = out_path.is_file() and out_path.stat().st_size > 0
        if not cached:
            if source.suffix.lower() in (".jpg", ".jpeg"):
                data = source.read_bytes()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = out_path.with_name(out_path.name + f".{os.getpid()}.{secrets.token_hex(3)}.tmp")
                try:
                    tmp.write_bytes(data)
                    os.replace(tmp, out_path)
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                # Masters are normally JPEG.  If an older treatment is PNG or
                # WebP, transcode only the proof copy; the archived original
                # master stays untouched.
                _atomic_write_jpeg(_open_master(project_dir, str(target.get("relPath") or "")), out_path)
        try:
            with Image.open(out_path) as im:
                im.verify()
            with Image.open(out_path) as im:
                width, height = im.size
        except Exception as exc:
            raise ReviewSheetError("The cached finalist proof is unreadable: " + type(exc).__name__, 500)
        return {
            "ok": True, "projectId": pid, "mode": "proof", "path": str(out_path),
            "mime": "image/jpeg", "width": width, "height": height,
            "bytes": out_path.stat().st_size, "cached": cached,
            "treatmentId": treatment_id, "legend": [_legend_item(target)],
            "version": REVIEW_VERSION,
        }

    cached = out_path.is_file() and out_path.stat().st_size > 0
    if cached:
        try:
            with Image.open(out_path) as im:
                im.verify()
        except Exception:
            cached = False
            out_path.unlink(missing_ok=True)
    if not cached:
        sheet, legend = _render_sheet(project, project_dir, active)
        _atomic_write_jpeg(sheet, out_path)
        width, height = sheet.size
    else:
        # The legend is pure data and deterministic for the same active set.
        legend = [_legend_item(t, i + 1) for i, t in enumerate(active)]
        with Image.open(out_path) as im:
            width, height = im.size
    return {
        "ok": True, "projectId": pid, "mode": "contact", "path": str(out_path),
        "mime": "image/jpeg", "width": width, "height": height,
        "bytes": out_path.stat().st_size, "cached": cached,
        "legend": legend, "version": REVIEW_VERSION,
    }
