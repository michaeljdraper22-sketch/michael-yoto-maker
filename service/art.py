"""Cover art and card design.

Covers come from the source item when it has one. When it does not, a clean
typographic cover is generated locally with Pillow — no image model, no network.
"""

from __future__ import annotations

import hashlib
import io
import math
import urllib.request
from pathlib import Path

from .util import user_agent

# Dark, print-friendly palettes: (background, accent, ink)
PALETTES = [
    ("#1b2a41", "#e8b23a", "#f4efe6"),
    ("#2a1f3d", "#d98c4a", "#f7f0e8"),
    ("#12332e", "#e5c07b", "#f2efe4"),
    ("#3a1f24", "#c9a227", "#f6ece2"),
    ("#1f2630", "#7fb2a6", "#f0f2ef"),
    ("#2d2418", "#e0a458", "#f6f0e2"),
    ("#20253a", "#9fb4e8", "#eef1f8"),
    ("#332322", "#d9876b", "#f7ece6"),
]


def _palette(seed: str):
    digest = hashlib.sha1(str(seed).encode("utf-8")).digest()
    return PALETTES[digest[0] % len(PALETTES)]


def download_cover(url: str, dest: Path, timeout: float = 45) -> bool:
    """Fetch a remote cover. Returns False rather than raising."""
    if not url:
        return False
    try:
        request = urllib.request.Request(url, headers={"User-Agent": user_agent()})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(12 * 1024 * 1024)
    except Exception:
        return False
    if len(data) < 1500:
        return False
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()
        dest.parent.mkdir(parents=True, exist_ok=True)
        _save_cover(image, dest)
        return True
    except Exception:
        return False


def _save_cover(image, dest: Path, size: int = 1000) -> None:
    from PIL import Image

    image = image.convert("RGB")
    width, height = image.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    image = image.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest, "JPEG", quality=90, optimize=True)


def extract_embedded_cover(audio_path: Path, dest: Path) -> bool:
    """Cover art already inside an MP3/M4B the user brought in."""
    from .audio import extract_cover_art

    tmp = dest.with_suffix(".cover.tmp")
    if not extract_cover_art(audio_path, tmp):
        return False
    try:
        from PIL import Image

        image = Image.open(tmp)
        image.load()
        _save_cover(image, dest)
        return True
    except Exception:
        return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


# --------------------------------------------------------------------------
# generated cover
# --------------------------------------------------------------------------

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\seguisb.ttf",
    r"C:\Windows\Fonts\trebucbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_FONT_LIGHT = [
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int, bold: bool = True):
    from PIL import ImageFont

    for candidate in (_FONT_CANDIDATES if bold else _FONT_LIGHT):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def generate_cover(title: str, author: str = "", dest: Path | None = None,
                   subtitle: str = "", seed: str | None = None) -> Path:
    """Draw a typographic cover at 1000x1000."""
    from PIL import Image, ImageDraw

    background, accent, ink = _palette(seed or f"{title}|{author}")
    size = 1000
    image = Image.new("RGB", (size, size), background)
    draw = ImageDraw.Draw(image)

    # Soft diagonal wash so flat colour does not look like a placeholder.
    for i in range(size):
        alpha = int(18 * (i / size))
        draw.line([(0, i), (size, i)], fill=_blend(background, accent, alpha / 255))

    margin = 92
    draw.rectangle([margin, margin, size - margin, size - margin], outline=accent, width=3)

    # Fit the title into the upper two thirds.
    title = str(title or "Audiobook").strip()
    chosen = _font(96)
    lines: list[str] = []
    for point in (96, 84, 74, 64, 56, 48, 42, 36, 30):
        font = _font(point)
        candidate = _wrap(draw, title, font, size - margin * 2 - 40)
        if len(candidate) <= 4:
            chosen, lines = font, candidate
            break
    else:
        lines = _wrap(draw, title, chosen, size - margin * 2 - 40)

    line_height = int(chosen.size * 1.18) if hasattr(chosen, "size") else 60
    block_height = line_height * len(lines)
    y = margin + 90
    for line in lines:
        draw.text((size // 2, y), line, font=chosen, fill=ink, anchor="ma")
        y += line_height

    # Accent rule under the title.
    rule_y = min(y + 34, size - margin - 170)
    draw.line([(size // 2 - 70, rule_y), (size // 2 + 70, rule_y)], fill=accent, width=4)

    if author:
        author_font = _font(44, bold=False)
        author_lines = _wrap(draw, author, author_font, size - margin * 2 - 40)[:2]
        ay = rule_y + 40
        for line in author_lines:
            draw.text((size // 2, ay), line, font=author_font, fill=_mix(ink, background, 0.25), anchor="ma")
            ay += 56

    if subtitle:
        label = _font(28, bold=False)
        draw.text((size // 2, size - margin - 52), subtitle[:52], font=label,
                  fill=_mix(accent, ink, 0.4), anchor="ma")

    dest = Path(dest or "cover.jpg")
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest, "JPEG", quality=92, optimize=True)
    return dest


def _hex_rgb(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _blend(base: str, other: str, amount: float):
    a, b = _hex_rgb(base), _hex_rgb(other)
    return tuple(int(round(a[i] + (b[i] - a[i]) * amount)) for i in range(3))


def _mix(a: str, b: str, amount: float):
    return _blend(a, b, amount)


# --------------------------------------------------------------------------
# card design
# --------------------------------------------------------------------------

def card_design(manifest: dict, card: dict, card_count: int, cover_url: str = "",
                back: bool = True) -> dict:
    """Layer list for one card, in the editor's millimetre coordinate system.

    Front: full-bleed cover, scrim, title, author.
    Back:  title header, numbered track list, footer.
    """
    width = 53.98
    height = 85.6
    title = manifest.get("title") or "Audiobook"
    author = manifest.get("author") or ""
    tracks = card.get("tracks") or []

    layers: list[dict] = []
    front: list[dict] = []

    if cover_url:
        front.append(
            {
                "id": "cover",
                "type": "image",
                "name": "Cover",
                "x": 0, "y": 0, "w": width, "h": height, "rot": 0,
                "opacity": 1, "visible": True, "locked": False,
                "flipH": False, "flipV": False,
                "src": cover_url,
                "imgW": 1000, "imgH": 1000,
                "crop": {"z": width / height, "cx": 0.5, "cy": 0.5},
                "filters": {"brightness": 100, "contrast": 100, "saturate": 100,
                            "hue": 0, "blur": 0, "grayscale": 0, "sepia": 0},
            }
        )

    # Scrim so white text survives a busy cover.
    front.append(
        {
            "id": "scrim", "type": "shape", "shape": "rect", "name": "Scrim",
            "x": 0, "y": height * 0.56, "w": width, "h": height * 0.44, "rot": 0,
            "opacity": 0.86, "visible": True, "locked": False,
            "flipH": False, "flipV": False,
            "fill": "#0d1016", "strokeColor": None, "strokeWidth": 0, "radius": 0,
        }
    )
    front.append(_text("title", title, 3.2, height * 0.60, width - 6.4, 12,
                       size=5.4, bold=True, align="left", color="#ffffff"))
    if author:
        front.append(_text("author", author, 3.2, height * 0.735, width - 6.4, 6,
                           size=3.4, bold=False, align="left", color="#e6c98a"))
    footer = "MICHAEL YOTO MAKER" if card_count <= 1 else f"CARD {card['index']} OF {card_count}"
    front.append(_text("footer", footer, 3.2, height - 7.4, width - 6.4, 4,
                       size=2.4, bold=False, align="left", color="#9aa3b2", uppercase=True))

    if not back:
        return {"front": _ids(front), "back": []}

    back_layers: list[dict] = [
        {
            "id": "back-bg", "type": "shape", "shape": "rect", "name": "Background",
            "x": 0, "y": 0, "w": width, "h": height, "rot": 0,
            "opacity": 1, "visible": True, "locked": False,
            "flipH": False, "flipV": False,
            "fill": "#0d1016", "strokeColor": None, "strokeWidth": 0, "radius": 0,
        },
        _text("back-title", title, 3.2, 3.4, width - 6.4, 12, size=3.6, bold=True,
              align="left", color="#ffffff"),
        _text("back-sub", f"{len(tracks)} chapter{'s' if len(tracks) != 1 else ''}"
              + (f" · card {card['index']} of {card_count}" if card_count > 1 else ""),
              3.2, 7.9, width - 6.4, 4, size=2.3, bold=False, align="left", color="#e6c98a"),
    ]

    # Track list. Two constraints fight here: the rows must fit vertically, and
    # each title must fit horizontally on one line (a wrapped title collides
    # with the next row). Long titles win over size — a 5 pt line that says
    # something beats a 9 pt line that says "IN WHICH WE ARE…".
    count = max(1, len(tracks))
    available = height - 16.5 - 7.0
    longest = max((len(str(t.get("title") or "")) for t in tracks), default=0)
    line_by_count = min(4.3, available / max(count, 8))
    font_by_count = max(1.75, min(3.0, line_by_count * 0.74))
    # 0.58 em per character, measured for uppercase Segoe UI at this size.
    target_chars = max(24, min(longest, 44))
    font_by_length = max(1.7, min(3.0, (width - 6.4) / (0.58 * target_chars)))
    font_size = min(font_by_count, font_by_length)
    # Spread the rows to use the card, but never less than a readable gap.
    line = min(4.3, max(font_size * 1.3, available / max(count, 8)))
    chars = max(14, int((width - 6.4) / (font_size * 0.58)))
    y = 12.4
    for index, track in enumerate(tracks):
        if y + line > height - 7.0:
            remaining = len(tracks) - index
            back_layers.append(_text("more", f"+ {remaining} more", 3.2, y, width - 6.4, line,
                                     size=max(1.7, font_size * 0.9), bold=False, align="left",
                                     color="#9aa3b2"))
            break
        heading = _shorten(track.get("title", ""), chars)
        label = f"{track.get('number', index + 1)}. {heading}"
        back_layers.append(_text(f"t{index}", label, 3.2, y, width - 6.4, line,
                                 size=font_size, bold=False, align="left", color="#d7dce6"))
        y += line

    back_layers.append(_text("back-footer", "SOURCE: " + (manifest.get("license") or "public domain").upper(),
                             3.2, height - 5.2, width - 6.4, 3,
                             size=1.8, bold=False, align="left", color="#6c7583"))
    return {"front": _ids(front), "back": _ids(back_layers)}


def _text(layer_id: str, text: str, x, y, w, h, *, size, bold=True, align="left",
          color="#ffffff", uppercase=False) -> dict:
    return {
        "id": layer_id, "type": "text", "name": text[:28], "text": text,
        "x": x, "y": y, "w": w, "h": h, "rot": 0,
        "opacity": 1, "visible": True, "locked": False,
        "flipH": False, "flipV": False,
        "font": "Segoe UI", "size": size, "bold": bold, "italic": False,
        "underline": False, "uppercase": uppercase, "align": align,
        "lineHeight": 1.08, "letterSpacing": 0,
        "color": color, "strokeColor": "#000000", "strokeWidth": 0,
        "bgColor": None, "bgPadding": 1.2, "bgRadius": 1.4,
        "shadow": False, "shadowColor": "#000000", "shadowBlur": 1.2,
        "shadowX": 0, "shadowY": 0.5,
    }


def _ids(layers: list[dict]) -> list[dict]:
    out = []
    for index, layer in enumerate(layers):
        layer = dict(layer)
        layer["id"] = f"{layer['id']}-{index}"
        out.append(layer)
    return out


def _shorten(text: str, limit: int) -> str:
    """Cut to one line at a word boundary — the card is 54 mm wide."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    if len(cut) < limit * 0.5:  # a very long first word: hard cut instead
        cut = text[: limit - 1]
    return cut.rstrip(" ,;:-") + "…"
