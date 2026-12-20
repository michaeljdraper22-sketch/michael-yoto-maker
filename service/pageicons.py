"""Page-signature icons for Read to Me books.

A Yoto icon is 16x16 pixels; a page illustration cannot survive that
reduction (measured: every downscale is mush). What *can* survive is a
number and a colour, so a page track gets its page number plus a two-colour
strip sampled from the page art. It is unambiguous navigation, not art.
"""
from __future__ import annotations

import io

from PIL import Image, ImageDraw

SIZE = 16

# 3x5 pixel digits, one string per row
_DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def _palette(image: Image.Image) -> list[tuple[int, int, int]]:
    """Two representative colours from the page, ignoring paper and text."""
    small = image.convert("RGB").resize((12, 12), Image.LANCZOS)
    buckets: dict[tuple[int, int, int], float] = {}
    for r, g, b in small.getdata():
        hi, lo = max(r, g, b), min(r, g, b)
        if hi > 235 and lo > 215:       # paper / white gutter
            continue
        if hi - lo < 18:                # grey text
            continue
        key = (r // 32 * 32, g // 32 * 32, b // 32 * 32)
        buckets[key] = buckets.get(key, 0) + (hi - lo)
    ranked = sorted(buckets.items(), key=lambda kv: -kv[1])
    colours = [k for k, _ in ranked[:2]]
    if not colours:
        colours = [(90, 90, 96)]
    if len(colours) == 1:
        colours.append(colours[0])
    return colours


def _draw_number(draw: ImageDraw.ImageDraw, text: str, scale: int, y0: int):
    width = len(text) * 3 * scale + (len(text) - 1) * scale
    x0 = (SIZE - width) // 2
    for index, char in enumerate(text):
        rows = _DIGITS.get(char)
        if not rows:
            continue
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit != "1":
                    continue
                x = x0 + index * 4 * scale + rx * scale
                y = y0 + ry * scale
                for oy in range(scale):
                    for ox in range(scale):
                        draw.point((x + ox, y + oy), fill=(255, 255, 255, 255))


def make_icon(image_bytes: bytes, page_number: int) -> bytes:
    """16x16 RGBA PNG: page number on a dark plate over a colour strip."""
    page = Image.open(io.BytesIO(image_bytes))
    colours = _palette(page)

    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # colour strip: five rows, split into two blocks
    for y in range(11, SIZE):
        for x in range(SIZE):
            colour = colours[0] if x < 9 else colours[1]
            draw.point((x, y), fill=colour + (255,))

    # dark plate keeps the digits legible whatever the page looks like
    draw.rectangle((1, 0, 14, 10), fill=(16, 18, 22, 235))
    text = str(page_number)
    scale = 2 if len(text) <= 2 else 1
    _draw_number(draw, text, scale, 3 if scale > 1 else 3)

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()
