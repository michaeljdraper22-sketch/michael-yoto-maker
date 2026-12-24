"""Local, CPU-only pixel finishing for Icon Lab.

This module is imported lazily when a reviewer explicitly asks for sharpness
stages or a crop variant.  It never touches the network or a GPU and it is not
imported by the GPU worker.  Pillow + NumPy keep the finishing pass light and
separate from image *generation*.

The Classic Crisp and Soft recipes deliberately mirror the archived Round 2
``pixelize.mode_downsample`` implementation.  Balanced is a 48px palette map
(the midpoint between Soft's 32px map and source-resolution Crisp).  Vivid
uses a saturation/warmth-weighted median-cut palette and a gentle colour and
contrast lift.  The raw file is always read-only.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

COLOUR_COUNT = 16
COLOUR_BOOST = 1.24
CONTRAST_BOOST = 1.08
INK_LUMA = 90
INK_FRACTION = 0.20

STAGES = [
    {
        "stage": 0,
        "key": "raw",
        "label": "Raw source",
        "summary": "Untouched illustration — not an icon yet",
        "detail": "The full-detail raw starter at its original crop. It is a design reference, not a 16×16 apply candidate.",
    },
    {
        "stage": 1,
        "key": "soft",
        "label": "Soft",
        "summary": "mid32 palette-map blend",
        "detail": "LANCZOS to 32px → 16-colour median-cut palette → 2×2 majority vote → rounded alpha. The older muted look.",
    },
    {
        "stage": 2,
        "key": "balanced",
        "label": "Balanced",
        "summary": "mid48 palette-map",
        "detail": "LANCZOS to 48px → 16-colour median-cut palette → 3×3 majority vote → rounded alpha. An intermediate sharpness.",
    },
    {
        "stage": 3,
        "key": "crisp",
        "label": "Crisp",
        "summary": "direct 16-colour block-majority · default anchor",
        "detail": "16-colour median-cut palette at source resolution → per-block majority vote directly to 16×16 → rounded alpha.",
    },
    {
        "stage": 4,
        "key": "crisp_plus",
        "label": "Crisp+ / ink emphasis",
        "summary": "Crisp with dark-edge reinforcement",
        "detail": "Crisp direct-16, plus any 16×16 block with at least 20% pixels below luma 90 is filled with the darkest used ink. Can over-darken.",
    },
]

PALETTES = [
    {"key": "classic", "label": "Classic", "summary": "Area-weighted median-cut palette from the source"},
    {"key": "vivid", "label": "Vivid", "summary": "Saturation/contrast-retaining palette weighted toward warm, gold and peach pixels"},
]


def _rounded_mask(radius: int = 2) -> Image.Image:
    mask = Image.new("L", (16, 16), 0)
    if radius > 0:
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 15, 15), radius=int(radius), fill=255)
    else:
        ImageDraw.Draw(mask).rectangle((0, 0, 15, 15), fill=255)
    return mask


def _square_source(raw: Image.Image, crop_box=None) -> Image.Image:
    rgb = raw.convert("RGB")
    if crop_box is not None:
        box = tuple(int(round(v)) for v in crop_box)
        if len(box) != 4:
            raise ValueError("A crop must have four pixel coordinates: left, top, right, bottom.")
        left, top, right, bottom = box
        if left < 0 or top < 0 or right > rgb.width or bottom > rgb.height or right - left < 16 or bottom - top < 16:
            raise ValueError("The crop must stay inside the raw image and be at least 16×16 pixels.")
        rgb = rgb.crop(box)
    w, h = rgb.size
    side = max(w, h)
    if w != h:
        # Matches the archived finisher: non-square crops are fitted to a square.
        rgb = rgb.resize((side, side), Image.Resampling.LANCZOS)
    return rgb


def _weighted_colour_palette(rgb: Image.Image, colours: int = COLOUR_COUNT) -> np.ndarray:
    """Weighted median-cut palette that spends colours on vivid/warm pixels.

    Ordinary median cut gives every pixel equal influence, so large low-chroma
    regions can crowd out small gold, peach, scarlet or bright green cues.  Here
    saturated pixels carry more weight and warm pixels (red/green above blue)
    carry an extra share.  Boxes are split at a weighted median and each leaf is
    the weighted mean of its source colours.
    """
    sample = rgb.convert("RGB").resize((80, 80), Image.Resampling.LANCZOS)
    arr = np.asarray(sample, dtype=np.float32).reshape(-1, 3)
    mx = arr.max(axis=1)
    mn = arr.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    warm = np.maximum(arr[:, 0], arr[:, 1]) - arr[:, 2]
    warm = np.clip(warm / 255.0, 0.0, 1.0)
    weights = 0.30 + 1.65 * sat + 0.80 * warm
    boxes: list[np.ndarray] = [np.arange(arr.shape[0])]
    while len(boxes) < colours:
        best_idx = -1
        best_val = -1.0
        best_channel = -1
        for i, box in enumerate(boxes):
            if box.size < 2:
                continue
            vals = arr[box]
            ranges = vals.max(axis=0) - vals.min(axis=0)
            channel = int(ranges.argmax())
            val = float(ranges[channel]) * math.sqrt(float(weights[box].sum()))
            if val > best_val:
                best_val, best_idx, best_channel = val, i, channel
        if best_idx < 0 or best_val <= 0.01:
            break
        box = boxes.pop(best_idx)
        order = box[np.argsort(arr[box, best_channel], kind="stable")]
        cum = np.cumsum(weights[order])
        half = cum[-1] / 2.0
        cut = int(np.searchsorted(cum, half, side="left")) + 1
        cut = max(1, min(order.size - 1, cut))
        boxes.append(order[:cut])
        boxes.append(order[cut:])
    out = []
    for box in boxes:
        w = weights[box]
        mean = (arr[box] * w[:, None]).sum(axis=0) / max(float(w.sum()), 1e-6)
        out.append(np.clip(np.rint(mean), 0, 255).astype(np.uint8))
    return np.asarray(out, dtype=np.uint8)


def _block_majority(idx: np.ndarray, colours: int) -> np.ndarray:
    h, w = idx.shape
    ph, pw = h // 16, w // 16
    out = np.zeros((16, 16), dtype=np.uint8)
    for cy in range(16):
        for cx in range(16):
            block = idx[cy * ph:(cy + 1) * ph, cx * pw:(cx + 1) * pw].ravel()
            out[cy, cx] = int(np.bincount(block, minlength=colours).argmax())
    return out


def _classic_render(source: Image.Image, stage: int, colours: int, radius: int) -> tuple[Image.Image, dict]:
    rgb = source
    if stage in (1, 2):
        mid = 32 if stage == 1 else 48
        rgb = rgb.resize((mid, mid), Image.Resampling.LANCZOS)
    w, h = rgb.size
    if w % 16 or h % 16:
        # Median-cut needs clean blocks; pad-free resize to the next multiple
        # per axis would distort aspect, so use the archived square fit.
        side = max(w, h)
        rgb = rgb.resize((side, side), Image.Resampling.LANCZOS)
    w, h = rgb.size
    ph, pw = h // 16, w // 16
    quant = rgb.quantize(colors=colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    idx = np.asarray(quant)
    raw_pal = quant.getpalette() or []
    pal = np.asarray(raw_pal[:colours * 3], dtype=np.uint8).reshape(-1, 3)
    used_src = np.unique(idx)
    # Only colours actually present in the quantised image are valid ink or
    # palette entries.  Unused trailing Pillow palette slots are often black.
    darkest = int(used_src[np.argmin(pal[used_src].astype(np.int32).sum(axis=1))])
    lum = np.asarray(rgb.convert("L"))
    out = _block_majority(idx, colours)
    if stage == 4:
        ink_mask = np.zeros((16, 16), dtype=bool)
        for cy in range(16):
            for cx in range(16):
                block = lum[cy * ph:(cy + 1) * ph, cx * pw:(cx + 1) * pw]
                if float((block < INK_LUMA).mean()) >= INK_FRACTION:
                    ink_mask[cy, cx] = True
                    out[cy, cx] = darkest
    else:
        ink_mask = np.zeros((16, 16), dtype=bool)
    rgb_arr = pal[out].copy()
    info = {
        "paletteUsed": int(len(np.unique(out))),
        "paletteHex": ["#%02x%02x%02x" % tuple(int(v) for v in c) for c in pal],
        "inkBoost": stage == 4,
        "inkMaskCells": int(ink_mask.sum()),
    }
    return _finish_rgba(rgb_arr, stage, "classic", info, radius)


def _vivid_render(source: Image.Image, stage: int, colours: int, radius: int) -> tuple[Image.Image, dict]:
    vivid = ImageEnhance.Contrast(ImageEnhance.Color(source).enhance(COLOUR_BOOST)).enhance(CONTRAST_BOOST)
    working = vivid
    if stage in (1, 2):
        mid = 32 if stage == 1 else 48
        working = working.resize((mid, mid), Image.Resampling.LANCZOS)
    w, h = working.size
    if w % 16 or h % 16:
        side = max(w, h)
        working = working.resize((side, side), Image.Resampling.LANCZOS)
    arr = np.asarray(working.convert("RGB"), dtype=np.uint8)
    pal = _weighted_colour_palette(working, colours)
    flat = arr.reshape(-1, 3).astype(np.float32)
    distances = ((flat[:, None, :] - pal.astype(np.float32)[None, :, :]) ** 2).sum(axis=2)
    idx = distances.argmin(axis=1).astype(np.uint8).reshape(arr.shape[0], arr.shape[1])
    out = _block_majority(idx, colours)
    ink_mask = np.zeros((16, 16), dtype=bool)
    if stage == 4:
        h, w = idx.shape
        ph, pw = h // 16, w // 16
        # Ink coverage is measured on the unboosted source so the warning is
        # comparable with Classic Crisp+.
        orig = np.asarray(source.resize((w, h), Image.Resampling.LANCZOS).convert("L"))
        darkest = int(np.argmin(pal.astype(np.int32).sum(axis=1)))
        for cy in range(16):
            for cx in range(16):
                block = orig[cy * ph:(cy + 1) * ph, cx * pw:(cx + 1) * pw]
                if float((block < INK_LUMA).mean()) >= INK_FRACTION:
                    ink_mask[cy, cx] = True
                    out[cy, cx] = darkest
    rgb_arr = pal[out].astype(np.uint8).copy()
    info = {
        "paletteUsed": int(len(np.unique(out))),
        "paletteHex": ["#%02x%02x%02x" % tuple(int(v) for v in c) for c in pal],
        "inkBoost": stage == 4,
        "inkMaskCells": int(ink_mask.sum()),
        "colourBoost": COLOUR_BOOST,
        "contrastBoost": CONTRAST_BOOST,
        "paletteMethod": "saturation-warmth weighted median cut",
    }
    return _finish_rgba(rgb_arr, stage, "vivid", info, radius)


def _finish_rgba(rgb_arr: np.ndarray, stage: int, palette: str, info: dict, radius: int) -> tuple[Image.Image, dict]:
    rgba = np.dstack([rgb_arr, np.full((16, 16), 255, dtype=np.uint8)])
    icon = Image.fromarray(rgba, "RGBA")
    icon.putalpha(_rounded_mask(radius))
    final = np.asarray(icon)
    opaque = final[final[..., 3] >= 128][:, :3].astype(np.float32)
    mx = opaque.max(axis=1)
    mn = opaque.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    luma = 0.2126 * opaque[:, 0] + 0.7152 * opaque[:, 1] + 0.0722 * opaque[:, 2]
    info.update({
        "opaqueColours": int(len(np.unique(opaque.astype(np.uint8), axis=0))),
        "meanSaturation": round(float(sat.mean()), 4) if len(sat) else 0.0,
        "meanLuma": round(float(luma.mean()), 2) if len(luma) else 0.0,
        "darkFraction": round(float((luma < INK_LUMA).mean()), 4) if len(luma) else 0.0,
    })
    return icon, info


def render_candidate(raw: Image.Image, stage: int, palette: str = "classic", *,
                     colours: int = COLOUR_COUNT, crop_box=None,
                     rounding_radius: int = 2) -> tuple[Image.Image, dict]:
    """Finish one 16×16 RGBA candidate and return it with recipe statistics.

    ``stage`` is 1 Soft, 2 Balanced, 3 Crisp, 4 Crisp+ / ink emphasis.
    Stage 0 is the raw reference and is intentionally not renderable here.
    """
    if stage not in (1, 2, 3, 4):
        raise ValueError("Sharpness stage must be 1 Soft, 2 Balanced, 3 Crisp or 4 Crisp+.")
    if palette not in ("classic", "vivid"):
        raise ValueError("Palette must be classic or vivid.")
    if not 2 <= int(colours) <= 64:
        raise ValueError("Requested colour count must be between 2 and 64.")
    source = _square_source(raw, crop_box)
    if palette == "vivid":
        icon, info = _vivid_render(source, stage, int(colours), rounding_radius)
    else:
        icon, info = _classic_render(source, stage, int(colours), rounding_radius)
    info.update({
        "requestedColours": int(colours),
        "palette": palette,
        "stage": int(stage),
        "cropBox": list(map(int, crop_box)) if crop_box is not None else None,
        "roundingRadius": int(rounding_radius),
        "rawSourceSize": list(raw.size),
    })
    return icon, info


def over_dark_warning(crisp_plus_info: dict, crisp_info: dict) -> list[str]:
    """Human-facing warning: did Crisp+ materially darken Classic Crisp?"""
    warnings: list[str] = []
    plus_dark = float(crisp_plus_info.get("darkFraction") or 0)
    base_dark = float(crisp_info.get("darkFraction") or 0)
    plus_luma = float(crisp_plus_info.get("meanLuma") or 0)
    base_luma = float(crisp_info.get("meanLuma") or 0)
    if plus_dark > base_dark * 1.25 + 0.02:
        warnings.append(
            "Ink emphasis over-darkens this candidate: dark cells rose from %.0f%% to %.0f%%."
            % (base_dark * 100, plus_dark * 100)
        )
    if base_luma > 0 and plus_luma < base_luma * 0.85:
        warnings.append(
            "Crisp+ lowers mean brightness from %.0f to %.0f — inspect eyes and key details."
            % (base_luma, plus_luma)
        )
    return warnings


def stage_info(stage: int) -> dict:
    for row in STAGES:
        if row["stage"] == stage:
            return dict(row)
    raise KeyError(stage)
