"""Run Icon Lab's CPU pixel ladder as a portable batch job.

This is the compute adapter used by ``.github/workflows/icon-compute.yml``. It
accepts one untrusted source image and writes the same eight 16x16 RGBA options
as the local app (Soft, Balanced, Crisp and Crisp+ in Classic and Vivid), plus
a preview board and a manifest. It never chooses a winner, calls a model, reads
app settings or talks to Yoto.

Run locally:

    python -m compute.icon_job --request-id smoke-001 \
      --source-file assets/icon-256.png --output .tmp/icon-smoke

The image downloader only follows HTTPS redirects and refuses loopback,
private, link-local and other non-public destinations.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import math
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from service import iconlab_pixels

SCHEMA = "mym.icon-compute.v1"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_REDIRECTS = 4
MAX_LABEL_CHARS = 80
ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
ALLOWED_CONTENT_TYPES = {
    "image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp",
    "application/octet-stream",
}
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ComputeError(ValueError):
    """A request or input image is not safe or valid for this compute job."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_request_id(value: str) -> str:
    request_id = str(value or "").strip()
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise ComputeError(
            "request_id must be 1-64 characters: letters, digits, '_' or '-', "
            "starting with a letter or digit."
        )
    return request_id


def parse_crop(value: Any) -> list[float] | None:
    """Return [left, top, right, bottom] fractions, or None for full frame."""
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, str):
        raw = [part.strip() for part in value.split(",")]
        if len(raw) == 1 and not raw[0]:
            return None
    elif isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        raise ComputeError("crop must be four fractions from 0 to 1.")
    if len(raw) != 4:
        raise ComputeError("crop must contain exactly four numbers.")
    try:
        nums = [float(part) for part in raw]
    except (TypeError, ValueError):
        raise ComputeError("crop must contain exactly four numbers.")
    if not all(math.isfinite(n) for n in nums):
        raise ComputeError("crop values must be finite numbers.")
    left, top, right, bottom = nums
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ComputeError(
            "crop needs 0 <= left < right <= 1 and 0 <= top < bottom <= 1."
        )
    return nums


def clean_label(value: Any) -> str:
    label = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()
    return label[:MAX_LABEL_CHARS]


def _public_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw or len(raw) > 4096:
        raise ComputeError("source URL is missing or too long.")
    parts = urlsplit(raw)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ComputeError("source URL must be an absolute https:// URL.")
    if parts.username is not None or parts.password is not None:
        raise ComputeError("source URL must not embed a username or password.")
    try:
        _ = parts.port
    except ValueError:
        raise ComputeError("source URL has an invalid port.")
    return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))


def _assert_public_host(hostname: str) -> None:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ComputeError("source URL host did not resolve.") from exc
    if not infos:
        raise ComputeError("source URL host did not resolve.")
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ComputeError("source URL resolved to an invalid address.") from exc
        if not ip.is_global:
            raise ComputeError(
                "source URL must resolve only to public internet addresses; "
                "private, loopback and link-local addresses are refused."
            )


def fetch_source(url: str, *, timeout: float = 25.0) -> bytes:
    """Fetch one public HTTPS image without following unsafe redirects."""
    opener = build_opener(_NoRedirectHandler())
    current = _public_url(url)
    for _hop in range(MAX_REDIRECTS + 1):
        parts = urlsplit(current)
        _assert_public_host(str(parts.hostname))
        request = Request(
            current,
            headers={
                "User-Agent": "mym-icon-compute/1.0",
                "Accept": "image/png,image/jpeg,image/webp,image/gif,image/bmp,image/*;q=0.8",
            },
        )
        try:
            response = opener.open(request, timeout=timeout)
        except HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location")
                exc.close()
                if not location:
                    raise ComputeError("source download redirected without a Location header.")
                current = _public_url(urljoin(current, location))
                continue
            raise ComputeError("source download failed with HTTP %d." % exc.code) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ComputeError("source download failed: %s" % exc) from exc
        with response:
            if getattr(response, "status", 200) != 200:
                raise ComputeError("source download returned an unexpected status.")
            content_type = str(response.headers.get_content_type() or "").lower()
            if content_type and content_type not in ALLOWED_CONTENT_TYPES:
                raise ComputeError(
                    "source URL did not return an accepted image type (%s)." % content_type
                )
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > MAX_INPUT_BYTES:
                        raise ComputeError("source image is larger than 10 MiB.")
                except ValueError:
                    pass
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_INPUT_BYTES:
                    raise ComputeError("source image is larger than 10 MiB.")
                chunks.append(chunk)
            return b"".join(chunks)
    raise ComputeError("source download exceeded %d redirects." % MAX_REDIRECTS)


def decode_source(data: bytes) -> tuple[Image.Image, dict[str, Any]]:
    """Fully decode a supported image and return an independent RGBA copy."""
    if not data:
        raise ComputeError("source image is empty.")
    if len(data) > MAX_INPUT_BYTES:
        raise ComputeError("source image is larger than 10 MiB.")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = str(probe.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise ComputeError(
                    "source image format must be PNG, JPEG, WebP, GIF or BMP (got %s)."
                    % (fmt or "unknown")
                )
            width, height = probe.size
            if width < 16 or height < 16:
                raise ComputeError("source image must be at least 16x16 pixels.")
            if width * height > MAX_PIXELS:
                raise ComputeError("source image has too many pixels (20 megapixels max).")
            probe.load()
            image = probe.convert("RGBA")
    except ComputeError:
        raise
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise ComputeError("source did not decode as a supported raster image: %s" % exc) from exc
    return image, {"format": fmt.lower(), "width": int(width), "height": int(height)}


def _crop_pixels(image: Image.Image, fractions: list[float] | None) -> list[int] | None:
    if fractions is None:
        return None
    width, height = image.size
    left = max(0, int(round(fractions[0] * width)))
    top = max(0, int(round(fractions[1] * height)))
    right = min(width, int(round(fractions[2] * width)))
    bottom = min(height, int(round(fractions[3] * height)))
    if right - left < 16 or bottom - top < 16:
        raise ComputeError("crop must leave an area of at least 16x16 pixels.")
    return [left, top, right, bottom]


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    names = ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf") if bold else ("DejaVuSans.ttf",)
    folders = (
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/dejavu"),
        Path("C:/Windows/Fonts"),
    )
    for folder in folders:
        for name in names:
            try:
                return ImageFont.truetype(str(folder / name), size=size)
            except OSError:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _preview(
    destination: Path,
    rendered: list[tuple[dict[str, Any], Image.Image]],
    label: str,
    request_id: str,
) -> None:
    """Write a labelled 8x board: rows Vivid/Classic, columns stages 1-4."""
    margin, gap, cell = 24, 20, 128
    label_h, row_gap, header = 26, 26, 58
    width = margin * 2 + 4 * cell + 3 * gap
    row_h = cell + label_h + row_gap
    height = header + 2 * row_h + margin
    board = Image.new("RGB", (width, height), "#f4efe4")
    draw = ImageDraw.Draw(board)
    title_font = _font(19, bold=True)
    label_font = _font(13)
    footer_font = _font(10)
    title = "MYM icon options · " + (label or request_id)
    if draw.textlength(title, font=title_font) > width - 2 * margin:
        title = "MYM icon options · " + request_id
    draw.text((margin, 18), title, fill="#322b24", font=title_font)

    by_id = {c["id"]: (c, icon) for c, icon in rendered}
    for row, palette in enumerate(("vivid", "classic")):
        row_top = header + row * row_h
        for col, stage in enumerate((1, 2, 3, 4)):
            stage_key = iconlab_pixels.stage_info(stage)["key"]
            candidate, icon = by_id["%s-%s" % (stage_key, palette)]
            x = margin + col * (cell + gap)
            y = row_top
            border = "#b4581a" if candidate["id"] == "crisp-classic" else "#d8cdbd"
            draw.rounded_rectangle(
                (x - 3, y - 3, x + cell + 2, y + cell + 2),
                radius=8, fill="#fffaf0", outline=border, width=3 if border == "#b4581a" else 1,
            )
            enlarged = icon.resize((cell, cell), Image.Resampling.NEAREST)
            board.paste(enlarged, (x, y), enlarged)
            text = "%s · %s" % (
                candidate["stageLabel"].split(" /")[0],
                "Vivid" if palette == "vivid" else "Classic",
            )
            draw.text((x + cell // 2, y + cell + 7), text, fill="#40372d", font=label_font, anchor="ma")
    footer = "Shown at 8x. Crisp · Classic has the amber outline as an advisory suggestion only; choose by eye at 16 px."
    draw.text((margin, height - margin + 3), footer, fill="#6b6055", font=footer_font)
    board.save(destination, "PNG", optimize=True)


def compute_icon_options(
    data: bytes,
    *,
    request_id: str,
    output: str | Path,
    crop: list[float] | None = None,
    label: str = "",
) -> dict[str, Any]:
    """Decode one source and write eight candidates, preview and manifest."""
    rid = validate_request_id(request_id)
    label = clean_label(label)
    crop = parse_crop(crop)
    image, source_meta = decode_source(data)
    pixel_crop = _crop_pixels(image, crop)
    out = Path(output)
    if out.exists() and any(out.iterdir()):
        raise ComputeError("output directory must be new or empty.")
    (out / "candidates").mkdir(parents=True, exist_ok=True)

    rendered: list[tuple[dict[str, Any], Image.Image]] = []
    candidates: list[dict[str, Any]] = []
    for stage in (1, 2, 3, 4):
        stage_row = iconlab_pixels.stage_info(stage)
        for palette in ("classic", "vivid"):
            icon, info = iconlab_pixels.render_candidate(
                image, stage, palette, colours=16, crop_box=pixel_crop, rounding_radius=2
            )
            cid = "%s-%s" % (stage_row["key"], palette)
            rel = "candidates/%s.png" % cid
            dest = out / rel
            icon.save(dest, "PNG", optimize=True)
            digest = hashlib.sha256(dest.read_bytes()).hexdigest()
            candidate = {
                "id": cid,
                "stage": stage,
                "stageKey": stage_row["key"],
                "stageLabel": stage_row["label"],
                "stageSummary": stage_row["summary"],
                "palette": palette,
                "paletteLabel": "Vivid" if palette == "vivid" else "Classic",
                "file": rel,
                "sha256": digest,
                "width": 16,
                "height": 16,
                "recommended": cid == "crisp-classic",
                "warnings": [],
                "metrics": info,
            }
            candidates.append(candidate)
            rendered.append((candidate, icon))

    by_id = {c["id"]: c for c in candidates}
    for palette in ("classic", "vivid"):
        plus = by_id["crisp_plus-%s" % palette]
        base = by_id["crisp-%s" % palette]
        plus["warnings"] = iconlab_pixels.over_dark_warning(
            plus["metrics"], base["metrics"]
        )

    preview_path = out / "preview.png"
    _preview(preview_path, rendered, label, rid)
    manifest = {
        "schema": SCHEMA,
        "requestId": rid,
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "label": label,
        "source": {
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            **source_meta,
        },
        "crop": {
            "fractions": crop,
            "pixels": pixel_crop,
        },
        "icon": {"width": 16, "height": 16, "colours": 16, "format": "RGBA PNG"},
        "recommendedCandidateId": "crisp-classic",
        "notice": (
            "All eight options are drafts for human review. The recommendation is advisory; "
            "no final icon was chosen, approved or published."
        ),
        "candidates": candidates,
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "ok": True,
        "requestId": rid,
        "candidateCount": len(candidates),
        "recommendedCandidateId": "crisp-classic",
        "manifest": str(manifest_path),
        "preview": str(preview_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a CPU-only Icon Lab ladder job")
    parser.add_argument("--request-id", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-url", default="")
    source.add_argument("--source-file", default="")
    parser.add_argument("--crop", default="", help="optional left,top,right,bottom fractions")
    parser.add_argument("--label", default="")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        rid = validate_request_id(args.request_id)
        crop = parse_crop(args.crop)
        if args.source_file:
            path = Path(args.source_file)
            if not path.is_file():
                raise ComputeError("source file does not exist.")
            if path.stat().st_size > MAX_INPUT_BYTES:
                raise ComputeError("source image is larger than 10 MiB.")
            data = path.read_bytes()
        else:
            data = fetch_source(args.source_url)
        summary = compute_icon_options(
            data, request_id=rid, output=args.output, crop=crop, label=args.label
        )
    except ComputeError as exc:
        print("icon compute failed: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
