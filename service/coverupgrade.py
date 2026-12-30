"""AI Cover Upgrader — turn hand-picked card images or a .mym save into portrait covers.

The workflow is deliberately different from Cover Art Lab's catalogue search:
the user chooses the source artwork, drops it into Sheet Studio, saves the
`.mym`, then drops that save (or raw images) here.  Each card is rendered from
the user's own composition, sent to an image model with the friend's portrait
prompt, and returned as a 720 x 1141 full-bleed cover.  No catalogue lookup,
no automatic approval and no Yoto write happens here.

Providers:
  * ``gemini`` — Gemini image editing (Nano Banana 3 / Pro) through the
    public Generative Language API. Requires a user-supplied API key.
  * ``local``  — the local Qwen-Image-Edit 2511 runtime already used by Icon
    Lab. Free, offline, slower and lower-fidelity than a frontier hosted model.

Nothing in this module writes to Cover Art Lab, the Yoto library or the Sheet
Studio autosave.  Everything lives under ``~/.yoto-maker/coverupgrade``.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import re
import subprocess
import threading
import time
import traceback
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import config

APP = "Michael Yoto Maker"
MASTER_W, MASTER_H = 720, 1141
LOCAL_W, LOCAL_H = 640, 1024
MAX_SOURCES = 60
MAX_SOURCE_BYTES = 24 * 1024 * 1024
MAX_SIDE = 2400
RESULT_QUALITY = 93
DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-image"
GEMINI_MODELS = {
    "gemini-3.1-flash-image": "Gemini 3.1 Flash Image — Nano Banana 3 (recommended, ~$0.05 / 2K)",
    "gemini-3-pro-image": "Gemini 3 Pro Image — Nano Banana Pro (higher fidelity, ~$0.134 / 2K)",
}

# The friend's prompt, verbatim.  Kept as a named constant so the app's claim
# that it starts from his exact instruction is auditable.
FRIEND_PROMPT = (
    "Portrait card. Render the book title in large, legible lettering, centred near the top, "
    "with the author's name beneath it in smaller lettering. Artwork fills the rest of the card. "
    "No logos, badges or other text."
)

HYBRID_PROMPT_HEAD = (
    "Recompose Picture 1 into ONE seamless, full-bleed, tall portrait children's picture-book cover. "
    "Use the attached image as the reference artwork: keep its main character or leading subject, "
    "costume, key props, colour palette and illustration style clearly recognisable. "
    "Extend and repaint the scene so it fills the whole tall rectangle from edge to edge with rich, "
    "finished illustration detail. Remove every logo, badge, publisher banner, series mark, narrator "
    "credit, caption and all existing lettering. Leave the top quarter calm and uncluttered for a title. "
    "Do not draw any text, letters, words or numbers. No frame, border, inset panel, white edge, "
    "rounded corner, letterbox, blurred band or watermark."
)

NEGATIVE_FRIEND = (
    "blurred bands, border, frame, inset panel, white edges, watermark, publisher logo, badges, "
    "distracting stray text, misspelled letters, duplicate title"
)
NEGATIVE_HYBRID = (
    "blurred bands, border, frame, inset panel, white edges, watermark, logo, badge, caption, "
    "letters, words, numbers, signature, speech bubble"
)


class CoverUpgradeError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------

def data_root() -> Path:
    raw = os.environ.get("COVERUPGRADE_DATA") or ""
    root = Path(raw) if raw else (Path.home() / ".yoto-maker" / "coverupgrade")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _batches_dir() -> Path:
    d = data_root() / "batches"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _batch_dir(bid: str) -> Path:
    if not re.fullmatch(r"up-[0-9]{8}-[0-9]{6}-[a-z0-9]{4}", str(bid or "")):
        raise CoverUpgradeError("Unknown cover upgrade batch.", 404)
    d = _batches_dir() / bid
    if not d.is_dir():
        raise CoverUpgradeError("That cover upgrade batch no longer exists.", 404)
    return d


def _batch_path(bid: str) -> Path:
    return _batch_dir(bid) / "batch.json"


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    # Pollers may be reading the same tiny JSON file on Windows; a replace can
    # transiently return Access denied. Serialise with readers and retry briefly.
    for attempt in range(40):
        try:
            with _LOCK:
                os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.025)
    os.replace(tmp, path)


_LOCK = threading.RLock()
_ACTIVE: dict[str, threading.Thread] = {}


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch() -> float:
    return time.time()


def _new_batch_id() -> str:
    return "up-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def _clean(value: Any, limit: int = 500) -> str:
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", str(value or ""))
    return re.sub(r"[ \t]+", " ", s).strip()[:limit]


def _slug(value: str, fallback: str = "cover") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "").strip("-_.")
    return (s[:72] or fallback)


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def _raw_settings() -> dict:
    raw = config.load().get("coverupgrade") or {}
    if not isinstance(raw, dict):
        raw = {}
    provider = str(raw.get("provider") or "auto")
    if provider not in ("auto", "local", "gemini"):
        provider = "auto"
    model = str(raw.get("geminiModel") or DEFAULT_GEMINI_MODEL)
    if model not in GEMINI_MODELS:
        model = DEFAULT_GEMINI_MODEL
    typography = str(raw.get("typography") or "auto")
    if typography not in ("auto", "friend", "hybrid"):
        typography = "auto"
    try:
        candidates = max(1, min(3, int(raw.get("candidates") or 1)))
    except (TypeError, ValueError):
        candidates = 1
    image_size = str(raw.get("imageSize") or "2K").upper()
    if image_size not in ("1K", "2K", "4K"):
        image_size = "2K"
    return {
        "provider": provider,
        "geminiApiKey": str(raw.get("geminiApiKey") or "").strip(),
        "geminiModel": model,
        "typography": typography,
        "candidates": candidates,
        "imageSize": image_size,
    }


def _gemini_key(settings: dict | None = None) -> str:
    s = settings or _raw_settings()
    return (s.get("geminiApiKey") or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()


def _local_available() -> tuple[bool, str]:
    try:
        import sys
        from . import iconlab  # local import: avoid a cycle at server boot
        rt = iconlab._managed_runtime()
        if not (rt.get("comfyRoot") / "main.py").is_file():
            return False, "Local ComfyUI runtime was not found."
        if not rt.get("python").exists():
            return False, "Local ComfyUI Python runtime was not found."
        return True, ""
    except Exception as exc:
        return False, str(exc)[:180]


def _gpu_free_mb() -> int | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL, timeout=8, text=True,
        )
        return max(int(float(x.strip())) for x in out.splitlines() if x.strip())
    except Exception:
        return None


def settings_public() -> dict:
    s = _raw_settings()
    key = _gemini_key(s)
    local_ok, local_msg = _local_available()
    gpu = _gpu_free_mb()
    return {
        "provider": s["provider"],
        "geminiConfigured": bool(key),
        "geminiModel": s["geminiModel"],
        "geminiModels": GEMINI_MODELS,
        "typography": s["typography"],
        "candidates": s["candidates"],
        "imageSize": s["imageSize"],
        "localAvailable": local_ok,
        "localNote": local_msg,
        "gpuFreeMb": gpu,
        "friendPrompt": FRIEND_PROMPT,
        "hybridPrompt": HYBRID_PROMPT_HEAD,
    }


def update_settings(body: dict) -> dict:
    body = body if isinstance(body, dict) else {}
    s = _raw_settings()
    patch: dict[str, Any] = {}
    if "provider" in body and body.get("provider") in ("auto", "local", "gemini"):
        patch["provider"] = body["provider"]
    if "geminiModel" in body and body.get("geminiModel") in GEMINI_MODELS:
        patch["geminiModel"] = body["geminiModel"]
    if "typography" in body and body.get("typography") in ("auto", "friend", "hybrid"):
        patch["typography"] = body["typography"]
    if "imageSize" in body and str(body.get("imageSize")).upper() in ("1K", "2K", "4K"):
        patch["imageSize"] = str(body.get("imageSize")).upper()
    if "candidates" in body:
        try:
            patch["candidates"] = max(1, min(3, int(body["candidates"])))
        except (TypeError, ValueError):
            pass
    if body.get("clearGeminiKey"):
        patch["geminiApiKey"] = ""
    elif isinstance(body.get("geminiApiKey"), str) and body["geminiApiKey"].strip():
        patch["geminiApiKey"] = body["geminiApiKey"].strip()
    if patch:
        config.save({"coverupgrade": patch})
    return {"ok": True, "settings": settings_public()}


# ---------------------------------------------------------------------------
# prompts
# ---------------------------------------------------------------------------

def build_prompt(item: dict, typography: str, source_meta: dict | None = None) -> str:
    """Build the image instruction.  ``friend`` keeps the user's supplied prompt
    verbatim as its opening; ``hybrid`` asks for textless art for Pillow type."""
    meta = source_meta or {}
    title = _clean(item.get("title"), 220)
    author = _clean(item.get("author"), 160)
    note = _clean(item.get("note"), 600)
    guide = bool(meta.get("guide"))

    if typography == "hybrid":
        p = HYBRID_PROMPT_HEAD
        if guide:
            p += (" The soft, blurred strips above and below the attached artwork panel are only placeholders: "
                  "paint them out with more of the scene so the whole tall card is one continuous illustration.")
        if note:
            p += " Art direction from the owner: " + note.rstrip(" .") + "."
        return p

    # The friend's exact prompt is the opening.  Everything after it supplies
    # only facts it leaves out: exact strings, a reference instruction, etc.
    p = FRIEND_PROMPT
    if title and author:
        p += f' The title is exactly "{title}". The author is exactly "{author}".'
    elif title:
        p += f' The title is exactly "{title}". Keep the author name exactly as printed in the reference.'
    else:
        p += " Read the book title and author from the attached reference and keep their spelling exact."
    p += (" Use the attached image as the artwork reference. Keep the main character(s), costume, props and "
          "illustration style clearly recognisable; repaint and extend the artwork into one seamless full-bleed "
          "portrait illustration. Remove any publisher banners, badges, series marks, narrator credits and other "
          "clutter from the reference.")
    p += (" Replace all lettering already in the reference: render the title and the author cleanly once each, "
          "spelled exactly as given. Do not repeat or duplicate any words; remove any bottom blurb band, strapline, "
          "series logo or corner badge completely and paint more background in its place.")
    if guide:
        p += (" The soft, blurred strips at the top and bottom of the attached guide are only placeholders: "
              "replace them completely with more of the painted scene.")
    if note:
        p += " Art direction from the owner: " + note.rstrip(" .") + "."
    return p


# ---------------------------------------------------------------------------
# typography (hybrid mode)
# ---------------------------------------------------------------------------

_FONT_CANDIDATES = [
    ("C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/georgia.ttf"),
    ("C:/Windows/Fonts/palab.ttf", "C:/Windows/Fonts/pala.ttf"),
    ("C:/Windows/Fonts/constanb.ttf", "C:/Windows/Fonts/constan.ttf"),
    ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for bold, regular in _FONT_CANDIDATES:
        for p in (bold, regular):
            try:
                return ImageFont.truetype(p, max(8, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    words = str(text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=font) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def add_typography(art: Image.Image, title: str, author: str) -> Image.Image:
    """Typeset a title and author in a calm top band.  Deterministic and crisp."""
    title = _clean(title, 220)
    author = _clean(author, 160)
    if not title:
        return art
    img = art.convert("RGBA")
    W, H = img.size
    # Gentle top scrim so cream lettering reads over sky, paper, or busy art.
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    fade = int(H * 0.44)
    for y in range(fade):
        a = int(118 * (1 - y / fade) ** 1.35)
        sd.line([(0, y), (W, y)], fill=(12, 11, 15, a))
    img = Image.alpha_composite(img, scrim)
    draw = ImageDraw.Draw(img)
    margin = 48
    max_w = W - margin * 2

    # Pick the largest title size that fits in at most 4 lines.
    chosen = None
    for size in range(94, 43, -3):
        f = _font(size)
        lines = _wrap(draw, title, f, max_w)
        if lines and len(lines) <= 4:
            line_h = int(size * 1.06)
            # Estimate block height including author below.
            ah = 38 if author else 0
            total = line_h * len(lines) + (16 if author else 0) + ah
            if total <= H * 0.42:
                chosen = (size, f, lines, line_h)
                break
    if not chosen:
        size = 42
        f = _font(size)
        lines = _wrap(draw, title, f, max_w)[:5]
        chosen = (size, f, lines, int(size * 1.08))
    size, tf, lines, line_h = chosen
    block_h = line_h * len(lines) + (14 if author else 0)
    # Long joint credits ("A & B") should shrink enough to stay on one line when
    # possible; only fall back to wrapping when even a small size would be tiny.
    af = _font(34 if len(author) < 32 else 30)
    if author and draw.textlength(author, font=af) > max_w:
        for asize in range(29, 23, -1):
            cand = _font(asize)
            if draw.textlength(author, font=cand) <= max_w:
                af = cand
                break
    alines = _wrap(draw, author, af, max_w) if author else []
    if alines:
        block_h += 34 * 1.12 * len(alines)
    top = max(42, int((H * 0.16) - block_h * 0.25))
    if top + block_h > H * 0.50:
        top = max(24, int(H * 0.50 - block_h))

    def draw_line(txt: str, font: ImageFont.FreeTypeFont, y: int, fill=(255, 248, 230, 255), stroke=4):
        tw = draw.textlength(txt, font=font)
        x = (W - tw) / 2
        # Soft drop shadow, then dark outline, then cream fill.
        draw.text((x, y + 4), txt, font=font, fill=(0, 0, 0, 125), anchor="la")
        draw.text((x, y), txt, font=font, fill=fill, anchor="la", stroke_width=stroke, stroke_fill=(26, 21, 16, 255))

    y = top
    for line in lines:
        draw_line(line, tf, y)
        y += line_h
    if alines:
        y += 8
        for line in alines:
            draw_line(line, af, y, fill=(255, 248, 230, 245), stroke=3)
            y += int(34 * 1.12)
    return img.convert("RGB")


# ---------------------------------------------------------------------------
# providers
# ---------------------------------------------------------------------------

def _postprocess(raw: bytes, *, typography: str, title: str, author: str) -> tuple[bytes, int, int]:
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        im = im.convert("RGB")
    except Exception as exc:
        raise RuntimeError("The image model returned data that is not a readable image.") from exc
    im = ImageOps.fit(im, (MASTER_W, MASTER_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    if typography == "hybrid":
        im = add_typography(im, title, author)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=RESULT_QUALITY, optimize=True, progressive=False)
    return buf.getvalue(), im.width, im.height


def _gemini_generate(source_path: Path, prompt: str, settings: dict, count: int) -> list[bytes]:
    key = _gemini_key(settings)
    if not key:
        raise RuntimeError("Gemini API key is not configured. Add one under Engine settings, or use the local Qwen engine.")
    model = settings.get("geminiModel") or DEFAULT_GEMINI_MODEL
    size = settings.get("imageSize") or "2K"
    b64 = base64.b64encode(source_path.read_bytes()).decode("ascii")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    variants = [
        {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "2:3", "imageSize": size}},
        {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": "2:3", "imageSize": size}},
        {"responseModalities": ["TEXT", "IMAGE"]},
        {"responseModalities": ["IMAGE"]},
    ]
    out: list[bytes] = []
    last_err = ""
    for n in range(count):
        got = None
        for vi, gc in enumerate(variants):
            try:
                r = requests.post(url, headers=headers, json={
                    "contents": [{"role": "user", "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                    ]}],
                    "generationConfig": gc,
                }, timeout=240)
            except requests.RequestException as exc:
                last_err = f"Gemini request failed: {exc}"
                raise RuntimeError(last_err[:300])
            if r.status_code == 200:
                try:
                    data = r.json()
                except Exception:
                    last_err = "Gemini returned a non-JSON response."
                    continue
                for cand in data.get("candidates") or []:
                    for part in ((cand.get("content") or {}).get("parts") or []):
                        inline = part.get("inlineData") or part.get("inline_data") or {}
                        d = inline.get("data")
                        if d:
                            try:
                                got = base64.b64decode(d)
                            except Exception:
                                got = None
                            if got:
                                break
                    if got:
                        break
                if got:
                    break
                # No image in 200 response: try a more permissive config, unless it's a policy block.
                texts = " ".join(str(p.get("text") or "") for c in (data.get("candidates") or []) for p in ((c.get("content") or {}).get("parts") or []) if p.get("text"))
                fb = data.get("promptFeedback") or {}
                last_err = (texts or str(fb.get("blockReason") or fb.get("blockReasonMessage") or "Gemini returned no image."))[:280]
                if any(k in last_err.lower() for k in ("blocked", "safety", "policy", "prohibited")):
                    break
                continue
            # Non-200: classify. Bad key / quota should fail fast; config mismatch can retry.
            msg = ""
            try:
                j = r.json()
                msg = str((j.get("error") or {}).get("message") or "")[:280]
            except Exception:
                msg = r.text[:280]
            last_err = f"Gemini HTTP {r.status_code}: {msg or 'request failed'}"
            if r.status_code in (400, 404):
                # Try the next generationConfig shape.
                continue
            break
        if not got:
            raise RuntimeError(last_err or "Gemini did not return an image.")
        out.append(got)
    return out


def _make_local_guide(src: Image.Image) -> tuple[Image.Image, bool]:
    """Prepare a 640x1024 guide. Portrait-ish sources are fitted directly; square
    or landscape sources use the ambient portrait guide with soft placeholder
    strips that Qwen is told to repaint."""
    aspect = src.width / max(1, src.height)
    if 0.58 <= aspect <= 0.72:
        return ImageOps.fit(src.convert("RGB"), (LOCAL_W, LOCAL_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5)), False
    try:
        from . import coverlab
        guide = coverlab._ambient_art(src.convert("RGB")).resize((LOCAL_W, LOCAL_H), Image.Resampling.LANCZOS)
        return guide, True
    except Exception:
        # Fallback: cover-fit; still better than refusing the local path.
        return ImageOps.fit(src.convert("RGB"), (LOCAL_W, LOCAL_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5)), False


def _local_generate_batch(batch: dict, items: list[dict], provider_state: dict, typography: str, count: int,
                          on_start=None, on_item=None) -> dict[int, list[bytes]]:
    """Run local Qwen sequentially through the existing managed ComfyUI worker.

    Returns raw generated bytes per item index.  Keeps ComfyUI alive for the
    whole batch and always stops it in ``finally``.
    """
    from . import iconlab_worker  # local import

    manager = iconlab_worker.ComfyManager()
    results: dict[int, list[bytes]] = {}
    root = _batch_dir(batch["id"])
    guide_dir = root / "guides"
    guide_dir.mkdir(parents=True, exist_ok=True)
    inp_dir = manager.input_dir / "coverupgrade" / batch["id"]
    inp_dir.mkdir(parents=True, exist_ok=True)
    free = _gpu_free_mb()
    if free is not None and free < 2600:
        raise RuntimeError(f"The GPU is busy with another image job ({free} MB free). Wait for it to finish, or switch to Gemini.")
    try:
        manager.start()
        provider_state["manager"] = True
        for item in items:
            idx = int(item["index"])
            if on_start:
                on_start(idx)
            src_path = root / "sources" / item["sourceFile"]
            with Image.open(src_path) as im:
                guide, is_guide = _make_local_guide(im.convert("RGB"))
            rel = f"coverupgrade/{batch['id']}/{idx:03d}-guide.png"
            guide.save(inp_dir / f"{idx:03d}-guide.png", "PNG")
            prompt = build_prompt(item, typography, {"guide": is_guide})
            raws: list[bytes] = []
            for ci in range(count):
                tag = chr(ord("a") + ci)
                seed = int(hashlib.sha1(f"{batch['id']}|{idx}|{ci}".encode()).hexdigest()[:6], 16) % 2_000_000_000
                job = {"id": f"{batch['id']}-{idx:03d}-{tag}", "kind": "starter", "options": {
                    "engine": "qwen_image_edit", "size": 512, "width": LOCAL_W, "height": LOCAL_H,
                    "steps": 4, "cfg": 1.0, "loraStrength": 1.0, "sampler": "euler", "scheduler": "simple", "denoise": 1.0,
                }}
                qspec = {"slot": "portrait", "prompt": prompt, "negativePrompt": NEGATIVE_HYBRID if typography == "hybrid" else NEGATIVE_FRIEND, "seed": seed}
                gen = manager.generate(job, qspec, [rel])
                raw = Path(gen["path"]).read_bytes()
                (root / "raw").mkdir(exist_ok=True)
                (root / "raw" / f"{idx:03d}-{tag}-raw.png").write_bytes(raw)
                raws.append(raw)
            results[idx] = raws
            if on_item:
                on_item(idx, raws, prompt)
    finally:
        try:
            manager.stop()
        except Exception:
            traceback.print_exc()
    return results


# ---------------------------------------------------------------------------
# batch creation / views
# ---------------------------------------------------------------------------

def _decode_data_url(data_url: str) -> bytes:
    s = str(data_url or "").strip()
    m = re.match(r"^data:image/[A-Za-z0-9.+-]+;base64,(.+)$", s, re.S)
    if not m:
        raise CoverUpgradeError("Each source must be an image data URL.")
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except Exception:
        raise CoverUpgradeError("Could not decode a source image.")
    if not raw or len(raw) > MAX_SOURCE_BYTES:
        raise CoverUpgradeError("A source image is empty or too large (max 24 MB).")
    return raw


def _sanitize_template(tpl: Any) -> dict:
    t = tpl if isinstance(tpl, dict) else {}
    page = t.get("page") if isinstance(t.get("page"), dict) else {}
    card = t.get("card") if isinstance(t.get("card"), dict) else {}
    def num(d, k, default, lo, hi):
        try:
            return max(lo, min(hi, float(d.get(k) if d.get(k) is not None else default)))
        except (TypeError, ValueError):
            return default
    return {
        "page": {"preset": _clean(page.get("preset"), 24) or "letter", "width": num(page, "width", 215.9, 50, 1000), "height": num(page, "height", 279.4, 50, 1000), "margin": num(page, "margin", 8, 0, 40), "gap": num(page, "gap", 3, 0, 20)},
        "card": {"preset": _clean(card.get("preset"), 24) or "yoto", "width": num(card, "width", 53.98, 20, 200), "height": num(card, "height", 85.6, 20, 300), "radius": num(card, "radius", 3.18, 0, 30)},
    }


def create_batch(payload: dict) -> dict:
    payload = payload if isinstance(payload, dict) else {}
    raw_items = payload.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        raise CoverUpgradeError("Drop at least one image or a saved .mym file first.")
    if len(raw_items) > MAX_SOURCES:
        raise CoverUpgradeError(f"Please split this into at most {MAX_SOURCES} cards per batch.")
    bid = _new_batch_id()
    bdir = _batches_dir() / bid
    (bdir / "sources").mkdir(parents=True, exist_ok=True)
    (bdir / "results").mkdir(parents=True, exist_ok=True)
    items = []
    for i, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise CoverUpgradeError("A source entry is malformed.")
        title = _clean(raw.get("title"), 220)
        author = _clean(raw.get("author"), 160)
        note = _clean(raw.get("note"), 600)
        raw_bytes = _decode_data_url(raw.get("data") or raw.get("source"))
        try:
            im = Image.open(io.BytesIO(raw_bytes)); im.load(); im = im.convert("RGB")
        except Exception:
            raise CoverUpgradeError("One of the dropped sources is not a readable image.")
        if max(im.size) > MAX_SIDE:
            scale = MAX_SIDE / max(im.size)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
        # Re-encode to a clean JPEG so the source is bounded and has no metadata surprises.
        out = io.BytesIO(); im.save(out, "JPEG", quality=92, optimize=True)
        src_name = f"{i + 1:03d}.jpg"
        (bdir / "sources" / src_name).write_bytes(out.getvalue())
        items.append({
            "index": i + 1, "title": title, "author": author, "note": note,
            "sourceFile": src_name, "sourceLabel": _clean(raw.get("sourceLabel"), 220),
            "sourceW": im.width, "sourceH": im.height, "status": "queued", "error": "", "results": [], "seconds": 0,
        })
    settings = _raw_settings()
    batch = {
        "app": APP, "id": bid, "name": _clean(payload.get("name"), 120) or ("Cover Upgrader " + datetime.now().strftime("%b %d, %H:%M")),
        "createdAt": _utcnow(), "updatedAt": _utcnow(), "status": "ready", "error": "",
        "provider": "", "typography": "", "candidates": settings["candidates"], "template": _sanitize_template(payload.get("template")),
        "items": items,
    }
    _write_json(_batch_path(bid), batch)
    return {"ok": True, "batch": _view_batch(batch)}


def _load_batch(bid: str) -> dict:
    p = _batch_path(bid)
    if not p.is_file():
        raise CoverUpgradeError("That cover upgrade batch no longer exists.", 404)
    last_err = None
    for attempt in range(20):
        try:
            with _LOCK:
                return json.loads(p.read_text(encoding="utf-8"))
        except (PermissionError, json.JSONDecodeError) as exc:
            last_err = exc
            time.sleep(0.025)
        except Exception as exc:
            last_err = exc
            break
    raise CoverUpgradeError("That cover upgrade batch is unreadable.", 500)


def _view_batch(batch: dict) -> dict:
    b = copy.deepcopy(batch)
    bdir = _batch_dir(b["id"]) if re.fullmatch(r"up-[0-9]{8}-[0-9]{6}-[a-z0-9]{4}", str(b.get("id") or "")) else None
    counts = {"done": 0, "error": 0, "queued": 0, "running": 0, "candidates": 0}
    for it in b.get("items") or []:
        st = it.get("status") or "queued"
        counts[st] = counts.get(st, 0) + 1
        it["sourceUrl"] = f"/api/coverupgrade/batches/{b['id']}/source/{it['index']}" if bdir else ""
        it["results"] = [{
            "id": r.get("id"), "url": f"/api/coverupgrade/batches/{b['id']}/result/{it['index']}/{r.get('id')}",
            "width": r.get("width"), "height": r.get("height"), "seconds": r.get("seconds", 0),
            "provider": r.get("provider", ""), "label": r.get("label", ""),
        } for r in (it.get("results") or []) if r.get("file")]
        counts["candidates"] += len(it["results"])
    b["counts"] = counts
    b["progress"] = {"done": counts["done"] + counts["error"], "total": len(b.get("items") or [])}
    return b


def get_batch(bid: str) -> dict:
    batch = _load_batch(bid)
    # A running batch whose thread vanished (server restart) should not look alive forever.
    if batch.get("status") == "running" and bid not in _ACTIVE:
        for it in batch.get("items") or []:
            if it.get("status") in ("running", "queued"):
                it["status"] = "error"
                it["error"] = "Interrupted by a server restart. Press Retry failed to run it again."
        if any(i.get("status") == "done" for i in batch.get("items") or []):
            batch["status"] = "done"; batch["error"] = ""
        else:
            batch["status"] = "error"; batch["error"] = "Interrupted by a server restart."
        _write_json(_batch_path(bid), batch)
    return {"ok": True, "batch": _view_batch(batch)}


def list_batches() -> list[dict]:
    out = []
    for p in sorted(_batches_dir().glob("up-*/batch.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:30]:
        try:
            b = json.loads(p.read_text(encoding="utf-8"))
            b = _view_batch(b)
            out.append({"id": b["id"], "name": b["name"], "status": b["status"], "counts": b["counts"], "createdAt": b.get("createdAt", ""), "provider": b.get("provider", ""), "thumb": (b["items"][0]["results"][0]["url"] if b["items"] and b["items"][0].get("results") else "")})
        except Exception:
            continue
    return out


def overview() -> dict:
    bdir = _batches_dir()
    return {"ok": True, "settings": settings_public(), "batches": list_batches(), "dataRoot": str(bdir.parent), "providers": [
        {"id": "auto", "label": "Auto — Gemini when a key is saved, otherwise local Qwen"},
        {"id": "gemini", "label": "Gemini image editing — best likeness & lettering (needs API key)"},
        {"id": "local", "label": "Local Qwen-Image-Edit — free & offline, slower, lower fidelity"},
    ]}


# ---------------------------------------------------------------------------
# running a batch
# ---------------------------------------------------------------------------

def _log(msg: str) -> None:
    try:
        with (data_root() / "worker.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _run_batch_thread(bid: str, provider: str, typography: str, count: int, only_failed: bool) -> None:
    try:
        batch = _load_batch(bid)
        root = _batch_dir(bid)
        todo = []
        for it in batch["items"]:
            if only_failed and it.get("status") == "done" and it.get("results"):
                continue
            it["status"] = "queued"; it["error"] = ""; it["seconds"] = 0
            # If regenerating, old files are left on disk but removed from the record.
            it["results"] = []
            todo.append(it)
        if not todo:
            return
        _write_json(_batch_path(bid), batch)
        started = time.time()
        provider_state: dict[str, Any] = {}
        if provider == "gemini":
            settings = _raw_settings()
            if not _gemini_key(settings):
                raise RuntimeError("Gemini API key is not configured. Add one under Engine settings, or use the local Qwen engine.")
            for it in todo:
                idx = int(it["index"])
                it["status"] = "running"; it["startedAt"] = _utcnow()
                batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)
                t0 = time.time()
                settings = _raw_settings()
                prompt = build_prompt(it, typography, {"guide": False})
                try:
                    raws = _gemini_generate(root / "sources" / it["sourceFile"], prompt, settings, count)
                    result_rows = []
                    for ci, raw in enumerate(raws):
                        tag = chr(ord("a") + ci)
                        final, w, h = _postprocess(raw, typography=typography, title=it.get("title", ""), author=it.get("author", ""))
                        fname = f"{idx:03d}-{tag}.jpg"
                        (root / "results" / fname).write_bytes(final)
                        result_rows.append({"id": tag, "file": fname, "width": w, "height": h, "provider": "gemini", "model": settings.get("geminiModel", ""), "seconds": round(time.time() - t0, 1), "createdAt": _utcnow(), "prompt": prompt})
                    it["results"] = result_rows; it["status"] = "done"; it["seconds"] = round(time.time() - t0, 1); it["error"] = ""
                except Exception as exc:
                    it["status"] = "error"; it["error"] = str(exc)[:500]; it["seconds"] = round(time.time() - t0, 1)
                    _log(f"gemini item {idx} failed: {type(exc).__name__}: {exc}")
                batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)
        else:
            # Local: one shared ComfyUI process for all todo items.
            def local_start(idx: int) -> None:
                for x in todo:
                    if int(x["index"]) == int(idx):
                        x["status"] = "running"; x["startedAt"] = _utcnow()
                batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)

            def local_done(idx: int, raws: list[bytes], prompt: str) -> None:
                it = next((x for x in todo if int(x["index"]) == int(idx)), None)
                if it is None:
                    return
                t0 = time.time()
                try:
                    result_rows = []
                    for ci, rb in enumerate(raws):
                        tag = chr(ord("a") + ci)
                        final, w, h = _postprocess(rb, typography=typography, title=it.get("title", ""), author=it.get("author", ""))
                        fname = f"{idx:03d}-{tag}.jpg"
                        (root / "results" / fname).write_bytes(final)
                        result_rows.append({"id": tag, "file": fname, "width": w, "height": h, "provider": "local", "model": "qwen-image-edit-2511", "seconds": round(time.time() - t0, 1), "createdAt": _utcnow(), "prompt": prompt})
                    it["results"] = result_rows; it["status"] = "done"; it["error"] = ""; it["seconds"] = round(time.time() - t0, 1)
                except Exception as exc:
                    it["status"] = "error"; it["error"] = str(exc)[:500]
                    _log(f"local postprocess {idx} failed: {type(exc).__name__}: {exc}")
                batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)

            try:
                from . import iconlab_worker  # noqa: F401
                iconlab_worker.ComfyManager  # existence check
                _local_generate_batch(batch, todo, provider_state, typography, count, on_start=local_start, on_item=local_done)
            except Exception as exc:
                batch["error"] = str(exc)[:500]
                _log(f"local batch failed: {type(exc).__name__}: {exc}")
                for it in todo:
                    if it.get("status") in ("queued", "running"):
                        it["status"] = "error"; it["error"] = str(exc)[:400]
                batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)
                raise
        batch["status"] = "done"
        batch["finishedAt"] = _utcnow()
        batch["error"] = batch.get("error") or ""
        batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)
        _log(f"batch {bid} done in {time.time()-started:.0f}s provider={provider} candidates={count}")
    except Exception as exc:
        traceback.print_exc()
        try:
            batch = _load_batch(bid)
            # Mark anything unfinished as an error while preserving completed covers.
            for it in batch.get("items") or []:
                if it.get("status") in ("running", "queued"):
                    it["status"] = "error"; it["error"] = str(exc)[:400]
            batch["status"] = "error"; batch["error"] = str(exc)[:500]; batch["updatedAt"] = _utcnow(); batch["finishedAt"] = _utcnow()
            _write_json(_batch_path(bid), batch)
        except Exception:
            pass
        _log(f"batch {bid} FAILED: {type(exc).__name__}: {exc}")
    finally:
        with _LOCK:
            _ACTIVE.pop(bid, None)


def run_batch(bid: str, body: dict | None = None) -> dict:
    body = body if isinstance(body, dict) else {}
    with _LOCK:
        if _ACTIVE:
            raise CoverUpgradeError("Another cover upgrade batch is still running. Wait for it to finish first.", 409)
        batch = _load_batch(bid)
        if batch.get("status") == "running":
            raise CoverUpgradeError("This batch is already running.", 409)
        settings = _raw_settings()
        provider = str(body.get("provider") or batch.get("provider") or settings["provider"] or "auto")
        if provider == "auto":
            provider = "gemini" if _gemini_key(settings) else "local"
        if provider not in ("gemini", "local"):
            raise CoverUpgradeError("Choose a valid image engine.")
        if provider == "gemini" and not _gemini_key(settings):
            raise CoverUpgradeError("Gemini is selected but no API key is saved. Paste a Gemini API key under Engine settings, or switch to Local Qwen.", 400)
        typography = str(body.get("typography") or batch.get("typography") or settings["typography"] or "auto")
        if typography == "auto":
            typography = "friend"
        if typography not in ("friend", "hybrid"):
            raise CoverUpgradeError("Choose a valid typography mode.")
        count = body.get("candidates") or batch.get("candidates") or settings["candidates"] or 1
        try:
            count = max(1, min(3, int(count)))
        except (TypeError, ValueError):
            count = 1
        only_failed = bool(body.get("onlyFailed"))
        if only_failed:
            pending = [it for it in batch["items"] if it.get("status") == "error" or not it.get("results")]
            if not pending:
                return {"ok": True, "batch": _view_batch(batch)}
        else:
            for it in batch["items"]:
                it["status"] = "queued"; it["error"] = ""; it["results"] = []
        batch["provider"] = provider; batch["typography"] = typography; batch["candidates"] = count
        batch["status"] = "running"; batch["error"] = ""; batch["startedAt"] = _utcnow(); batch["finishedAt"] = ""
        batch["updatedAt"] = _utcnow()
        _write_json(_batch_path(bid), batch)
        th = threading.Thread(target=_run_batch_thread, args=(bid, provider, typography, count, only_failed), name=f"coverupgrade-{bid}", daemon=True)
        _ACTIVE[bid] = th
        th.start()
        return {"ok": True, "batch": _view_batch(batch)}


def cancel_batch(bid: str) -> dict:
    batch = _load_batch(bid)
    if batch.get("status") == "running":
        # No mid-inference kill; the worker checks this flag between items.
        batch["cancelRequested"] = True
        batch["updatedAt"] = _utcnow(); _write_json(_batch_path(bid), batch)
    return {"ok": True, "batch": _view_batch(batch)}


def delete_batch(bid: str) -> dict:
    with _LOCK:
        if bid in _ACTIVE:
            raise CoverUpgradeError("Wait for this batch to finish before deleting it.", 409)
        d = _batch_dir(bid)
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


# ---------------------------------------------------------------------------
# asset serving / export
# ---------------------------------------------------------------------------

def _card_boxes_from_page(img: Image.Image) -> list[tuple[int, int, int, int]]:
    """Find portrait card rectangles on a printed sticker sheet.

    Sheet Studio PDFs are white pages with a grid of rounded portrait cards.
    Project onto both axes to find bands separated by white gutters, then keep
    only card-shaped blocks. No OCR is attempted: titles are left for the user.
    """
    import numpy as np
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    nonwhite = a.min(axis=2) < 244

    def runs(mask, minlen: int) -> list[tuple[int, int]]:
        out = []
        start = None
        for i, v in enumerate(mask):
            if v and start is None:
                start = i
            elif not v and start is not None:
                if i - start >= minlen:
                    out.append((start, i - 1))
                start = None
        if start is not None and len(mask) - start >= minlen:
            out.append((start, len(mask) - 1))
        return out

    row_thresh = max(24, img.width // 55)
    row_runs = runs(nonwhite.sum(axis=1) > row_thresh, 40)
    boxes: list[tuple[int, int, int, int]] = []
    for y0, y1 in row_runs:
        band_h = y1 - y0 + 1
        col_thresh = max(20, int(band_h * 0.045))
        col_runs = runs(nonwhite[y0:y1 + 1].sum(axis=0) > col_thresh, 40)
        for x0, x1 in col_runs:
            w = x1 - x0 + 1; h = band_h
            aspect = w / max(1, h)
            if w >= 180 and h >= 240 and 0.46 <= aspect <= 0.86:
                boxes.append((x0, y0, x1 + 1, y1 + 1))
    boxes.sort(key=lambda b: (b[1], b[0]))
    return boxes


def import_pdf_cards(data_url: str, name: str = "") -> dict:
    """Rasterise a Sheet Studio card-sheet PDF and return cropped portrait cards.

    Returns data URLs ready to be staged in the browser. Card titles cannot be
    read from a raster sheet, so they are blank for the user to fill in.
    """
    import fitz  # PyMuPDF
    s = str(data_url or "").strip()
    m = re.match(r"^data:(?:application/pdf|application/octet-stream);base64,(.+)$", s, re.S)
    if not m:
        raise CoverUpgradeError("Drop a PDF exported from Sheet Studio (Save PDF / JPG → PDF).")
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except Exception:
        raise CoverUpgradeError("Could not decode that PDF.")
    if not raw or len(raw) > 48 * 1024 * 1024:
        raise CoverUpgradeError("That PDF is empty or too large (max 48 MB).")
    items: list[dict] = []
    try:
        doc = fitz.open(stream=raw, filetype="pdf")
    except Exception:
        raise CoverUpgradeError("That file is not a readable PDF.")
    try:
        if doc.page_count > 30:
            raise CoverUpgradeError("That PDF has more than 30 pages. Split it into smaller sheets.")
        for pno in range(doc.page_count):
            page = doc[pno]
            # 300 dpi matches the print master resolution of Sheet Studio.
            pix = page.get_pixmap(dpi=300, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            boxes = _card_boxes_from_page(img)
            for bno, (x0, y0, x1, y1) in enumerate(boxes, 1):
                if len(items) >= MAX_SOURCES:
                    break
                # Trim the rounded corner clipping (~1.9% of the short edge).
                inset = max(8, round(min(x1 - x0, y1 - y0) * 0.02))
                crop = img.crop((x0 + inset, y0 + inset, x1 - inset, y1 - inset))
                crop = ImageOps.fit(crop.convert("RGB"), (MASTER_W, MASTER_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                buf = io.BytesIO(); crop.save(buf, "JPEG", quality=92, optimize=True)
                items.append({
                    "title": "", "author": "", "note": "",
                    "data": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"),
                    "sourceLabel": f"{_clean(name, 120) or 'Sheet PDF'} · page {pno + 1} · card {bno}",
                })
            if len(items) >= MAX_SOURCES:
                break
    finally:
        doc.close()
    if not items:
        raise CoverUpgradeError("No card-sized images were found in that PDF. Export the sheet from Sheet Studio at full size and try again.")
    return {"ok": True, "items": items, "template": _sanitize_template(None)}

def source_path(bid: str, idx: int) -> Path:
    batch = _load_batch(bid)
    it = next((x for x in batch["items"] if int(x["index"]) == int(idx)), None)
    if not it:
        raise CoverUpgradeError("Source not found.", 404)
    p = (_batch_dir(bid) / "sources" / it["sourceFile"]).resolve()
    root = _batch_dir(bid).resolve()
    if root not in p.parents or not p.is_file():
        raise CoverUpgradeError("Source not found.", 404)
    return p


def result_path(bid: str, idx: int, rid: str) -> Path:
    if not re.fullmatch(r"[a-c]", str(rid or "")):
        raise CoverUpgradeError("Result not found.", 404)
    batch = _load_batch(bid)
    it = next((x for x in batch["items"] if int(x["index"]) == int(idx)), None)
    if not it:
        raise CoverUpgradeError("Result not found.", 404)
    r = next((x for x in it.get("results") or [] if x.get("id") == rid), None)
    if not r:
        raise CoverUpgradeError("Result not found.", 404)
    p = (_batch_dir(bid) / "results" / r["file"]).resolve()
    if _batch_dir(bid).resolve() not in p.parents or not p.is_file():
        raise CoverUpgradeError("Result not found.", 404)
    return p


def export_batch(bid: str) -> Path:
    batch = _load_batch(bid)
    root = _batch_dir(bid)
    results = [(it, r) for it in batch["items"] for r in (it.get("results") or []) if r.get("file") and (root / "results" / r["file"]).is_file()]
    if not results:
        raise CoverUpgradeError("There are no finished covers to export yet.", 400)
    name = _slug(batch.get("name") or bid, "AI-Covers")
    zpath = root / f"{name}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        manifest = {"batch": batch["id"], "name": batch.get("name"), "exportedAt": _utcnow(), "masters": []}
        for it, r in results:
            title = _clean(it.get("title")) or f"cover-{int(it['index']):03d}"
            fn = f"masters/{int(it['index']):03d}_{_slug(title, 'cover')}_{r['id']}.jpg"
            z.write(root / "results" / r["file"], fn)
            manifest["masters"].append({"file": fn, "title": it.get("title", ""), "author": it.get("author", ""), "source": it.get("sourceLabel", ""), "provider": r.get("provider", ""), "model": r.get("model", ""), "width": r.get("width"), "height": r.get("height"), "prompt": r.get("prompt", "")})
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("README.txt", "AI Cover Upgrader — personal print masters\n\nMasters are 720 x 1141 RGB JPEG, full-bleed. Print at 100% / actual size.\nThese are new interpretations for personal use, not publisher editions. Rights remain with the creators of any reference artwork. No Yoto card was changed.\n")
    return zpath


# ---------------------------------------------------------------------------
# dispatcher
# ---------------------------------------------------------------------------

def dispatch(method: str, path: str, query: dict | None = None, body: Any = None) -> dict:
    method = str(method or "GET").upper()
    body = body if isinstance(body, dict) else {}
    path = str(path or "")
    if path in ("/api/coverupgrade", "/api/coverupgrade/") and method == "GET":
        return overview()
    if path in ("/api/coverupgrade/settings", "/api/coverupgrade/settings/") and method == "POST":
        return update_settings(body)
    if path in ("/api/coverupgrade/import-pdf", "/api/coverupgrade/import-pdf/") and method == "POST":
        return import_pdf_cards(body.get("data"), body.get("name") or "")
    if path in ("/api/coverupgrade/batches", "/api/coverupgrade/batches/") and method == "POST":
        return create_batch(body)
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)$", path)
    if m and method == "GET":
        return get_batch(m.group(1))
    if m and method == "DELETE":
        return delete_batch(m.group(1))
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)/run$", path)
    if m and method == "POST":
        return run_batch(m.group(1), body)
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)/cancel$", path)
    if m and method == "POST":
        return cancel_batch(m.group(1))
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)/export$", path)
    if m and method == "GET":
        return {"__file__": export_batch(m.group(1)), "mime": "application/zip", "download": True}
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)/source/(\d+)$", path)
    if m and method == "GET":
        p = source_path(m.group(1), int(m.group(2)))
        return {"__file__": p, "mime": "image/jpeg"}
    m = re.match(r"^/api/coverupgrade/batches/([^/]+)/result/(\d+)/([a-c])$", path)
    if m and method == "GET":
        p = result_path(m.group(1), int(m.group(2)), m.group(3))
        return {"__file__": p, "mime": "image/jpeg"}
    raise CoverUpgradeError("Not found", 404)
