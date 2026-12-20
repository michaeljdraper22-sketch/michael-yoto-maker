"""The real Yoto library — browse and edit the cards in the account.

`GET /content/mine` returns the whole library in one call, but deliberately
without chapters. A single card is read with `GET /content/{cardId}`, which
needs the `user:content:view` scope; a connection approved before the library
screen existed only has `user:content:manage` and gets a 403 there. That is a
normal state, not a failure: listing and local-card editing keep working, and
the UI offers one "Reconnect" that asks for the wider grant.

Only human-facing fields leave this module. Raw cards contain signed media
URLs, user ids and playback config the browser has no use for.

Edits follow the API's documented shape: read the full card, change the one
field, then POST it back with `cardId` so the physical card keeps its identity.
"""
from __future__ import annotations

import io
import threading
import time
import urllib.parse

import requests

from . import art, yoto

CACHE_SECONDS = 40
ICON_CACHE_SECONDS = 300
MAX_ICON_BYTES = 64 * 1024
# Yoto's media host. The icon list normally supplies the exact URL; this is
# only the fallback for a just-uploaded id that the list has not caught up to.
ICON_HOST = "https://media-secure-v2.api.yotoplay.com/icons"

_lock = threading.RLock()
_cache: dict = {"at": 0.0, "cards": []}
_icon_lock = threading.RLock()
_icon_cache: dict = {"at": 0.0, "map": {}}
_icon_bytes: dict[str, bytes] = {}


class NeedsScope(yoto.YotoError):
    """The stored token predates the library screen's view scope."""


def _scope_hint() -> str:
    return (
        "This Yoto connection was approved before card editing existed. "
        "Press Reconnect Yoto once to grant the view permission."
    )


def _client() -> yoto.YotoClient:
    return yoto.YotoClient()


def _call(method: str, path: str, client: yoto.YotoClient | None = None,
          **kwargs) -> dict:
    client = client or _client()
    try:
        return client.call(method, path, **kwargs)
    except yoto.YotoError as exc:
        text = str(exc)
        if "required scope" in text.lower() or "scope(s)" in text.lower():
            raise NeedsScope(_scope_hint()) from exc
        raise


def _invalid() -> None:
    with _lock:
        _cache["at"] = 0.0
        _cache["cards"] = []


# --------------------------------------------------------------------------
# display icons
# --------------------------------------------------------------------------

def _icon_id(value: str) -> str:
    """`yoto:#abc`, a media URL and a bare id all name the same icon."""
    text = str(value or "").strip()
    if text.startswith("yoto:#"):
        return text[6:]
    if text.startswith("http"):
        return text.rstrip("/").rsplit("/", 1)[-1]
    return text


def _icon_url_for(media_id: str) -> str:
    media_id = _icon_id(media_id)
    if not media_id:
        return ""
    now = time.time()
    with _icon_lock:
        fresh = _icon_cache["map"] and now - _icon_cache["at"] < ICON_CACHE_SECONDS
        cached = _icon_cache["map"].get(media_id)
    if cached:
        return cached
    if not fresh:
        _load_icons(force=True)
        with _icon_lock:
            cached = _icon_cache["map"].get(media_id)
        if cached:
            return cached
    # A new upload can be missing from the list for a moment. The URL is
    # content-addressed, so the constructed one is stable.
    return f"{ICON_HOST}/{media_id}"


def _load_icons(force: bool = False) -> None:
    now = time.time()
    with _icon_lock:
        if not force and _icon_cache["map"] and now - _icon_cache["at"] < ICON_CACHE_SECONDS:
            return
    mapping: dict[str, str] = {}
    client = _client()
    for path in ("/media/displayIcons/user/me", "/media/displayIcons/user/yoto"):
        try:
            body = _call("GET", path, client=client)
        except yoto.YotoError:
            continue
        for icon in body.get("displayIcons") or []:
            media_id = str(icon.get("mediaId") or "")
            url = str(icon.get("url") or "")
            if media_id and url:
                mapping[media_id] = url
    with _icon_lock:
        _icon_cache["map"] = mapping
        _icon_cache["at"] = time.time()


def icon_proxy_url(value: str) -> str:
    media_id = _icon_id(value)
    if not media_id:
        return ""
    return "/api/yoto/icon/" + urllib.parse.quote(media_id) + ".png"


def icon_bytes(media_id: str) -> bytes:
    """Fetch one 16x16 icon through the local service (same-origin for canvas)."""
    media_id = _icon_id(media_id)
    if not media_id:
        raise ValueError("No icon id.")
    with _icon_lock:
        cached = _icon_bytes.get(media_id)
    if cached:
        return cached
    url = _icon_url_for(media_id)
    if not url:
        raise ValueError("That icon has no URL.")
    response = requests.get(url, timeout=20)
    if response.status_code >= 400 or not response.content:
        raise ValueError(f"Yoto did not return that icon ({response.status_code}).")
    data = response.content[:MAX_ICON_BYTES]
    with _icon_lock:
        _icon_bytes[media_id] = data
    return data


def _author(meta: dict) -> str:
    authors = meta.get("authors") or []
    if isinstance(authors, str):
        return authors.strip()
    names = [str(a).strip() for a in authors if str(a).strip()]
    if names:
        return ", ".join(names)
    return str(meta.get("author") or "").strip()


def describe(raw: dict) -> dict:
    """A card as the browser needs it: no chapters, no signed URLs."""
    meta = raw.get("metadata") or {}
    content = raw.get("content") or {}
    media = meta.get("media") or {}
    cover = ((meta.get("cover") or {}).get("imageL")
             or (content.get("cover") or {}).get("imageL") or "")
    return {
        "cardId": str(raw.get("cardId") or ""),
        "title": str(raw.get("title") or "Untitled card"),
        "author": _author(meta),
        "cover": cover,
        "duration": int(media.get("duration") or 0),
        "fileSize": int(media.get("fileSize") or 0),
        "createdAt": str(raw.get("createdAt") or ""),
        "updatedAt": str(raw.get("updatedAt") or ""),
        "status": str((meta.get("status") or {}).get("name") or ""),
        "hidden": bool(content.get("hidden")),
    }


def _chapters(raw: dict) -> list[dict]:
    rows = []
    content = raw.get("content") or {}
    for index, chapter in enumerate(content.get("chapters") or []):
        tracks = chapter.get("tracks") or []
        duration = sum(int(t.get("duration") or 0) for t in tracks)
        icon = ""
        display = chapter.get("display") or {}
        if display.get("icon16x16"):
            icon = display["icon16x16"]
        if not icon:
            for track in tracks:
                track_display = track.get("display") or {}
                if track_display.get("icon16x16"):
                    icon = track_display["icon16x16"]
                    break
        rows.append({
            "key": str(chapter.get("key") or f"ch-{index + 1}"),
            "title": str(chapter.get("title") or f"Chapter {index + 1}"),
            "duration": duration,
            "tracks": len(tracks),
            "icon": icon,
            # Same-origin proxy so the pixel studio can read the pixels back
            # without tainting its canvas.
            "iconUrl": icon_proxy_url(icon),
        })
    return rows


def list_cards(force: bool = False) -> list[dict]:
    now = time.time()
    with _lock:
        if not force and _cache["cards"] and now - _cache["at"] < CACHE_SECONDS:
            return list(_cache["cards"])
    raw = _call("GET", "/content/mine")
    cards = []
    for item in raw.get("cards") or []:
        if item.get("deleted"):
            continue
        described = describe(item)
        if described["cardId"]:
            cards.append(described)
    cards.sort(key=lambda c: c.get("updatedAt") or "", reverse=True)
    with _lock:
        _cache["at"] = time.time()
        _cache["cards"] = cards
    return list(cards)


def _raw_card(card_id: str, client: yoto.YotoClient | None = None) -> dict:
    body = _call("GET", "/content/" + urllib.parse.quote(card_id), client=client)
    card = body.get("card") if isinstance(body.get("card"), dict) else body
    if not isinstance(card, dict) or not card.get("cardId"):
        raise yoto.YotoError("Yoto returned an unexpected card.")
    return card


def get_card(card_id: str) -> dict:
    raw = _raw_card(card_id)
    return {
        "card": describe(raw),
        "chapters": _chapters(raw),
        "editable": True,
    }


def _payload(raw: dict) -> dict:
    """Only the writable top-level fields. Ids/timestamps are server-owned."""
    return {
        "cardId": raw.get("cardId"),
        "title": raw.get("title") or "",
        "content": raw.get("content") or {},
        "metadata": raw.get("metadata") or {},
    }


def _write(raw: dict, client: yoto.YotoClient) -> None:
    _call("POST", "/content", client=client, json=_payload(raw))
    _invalid()


def update_meta(card_id: str, *, title: str | None = None,
                author: str | None = None) -> dict:
    if title is None and author is None:
        raise ValueError("Nothing to change.")
    client = _client()
    raw = _raw_card(card_id, client=client)
    if title is not None:
        clean = " ".join(str(title).split())
        if not clean:
            raise ValueError("A card needs a title.")
        raw["title"] = clean[:200]
    if author is not None:
        clean = " ".join(str(author).split())
        meta = raw.setdefault("metadata", {})
        meta["authors"] = [clean[:160]] if clean else []
    _write(raw, client)
    return get_card(card_id)


def _icon_png(data: bytes) -> bytes:
    if not data:
        raise ValueError("No icon was received.")
    if len(data) > MAX_ICON_BYTES:
        raise ValueError("That image is too large for a 16×16 icon.")
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - any decode failure is the same
        raise ValueError("That file is not a readable image.") from exc
    if (image.format or "").upper() != "PNG":
        raise ValueError("Pixel icons must be PNG files.")
    if image.size != (16, 16):
        raise ValueError("Pixel icons must be exactly 16×16 pixels.")
    out = io.BytesIO()
    image.convert("RGBA").save(out, "PNG", optimize=True)
    payload = out.getvalue()
    if len(payload) > MAX_ICON_BYTES:
        raise ValueError("That image is too large for a 16×16 icon.")
    return payload


def set_icon(card_id: str, chapter_key: str, data: bytes) -> dict:
    """Upload one 16×16 icon and attach it to a chapter of a live Yoto card."""
    if not chapter_key:
        raise ValueError("Which chapter?")
    png = _icon_png(data)
    client = _client()
    raw = _raw_card(card_id, client=client)
    chapters = (raw.get("content") or {}).get("chapters") or []
    chapter = next(
        (c for c in chapters if str(c.get("key") or "") == str(chapter_key)), None)
    if chapter is None:
        raise ValueError("That chapter is no longer on the card.")
    media_id = client.upload_icon_bytes(
        png, name=f"{card_id}-{chapter_key}"[:80])
    display = chapter.get("display")
    if not isinstance(display, dict):
        display = {}
    display["icon16x16"] = f"yoto:#{media_id}"
    chapter["display"] = display
    for track in chapter.get("tracks") or []:
        track_display = track.get("display")
        if not isinstance(track_display, dict):
            track_display = {}
        track_display["icon16x16"] = f"yoto:#{media_id}"
        track["display"] = track_display
    _write(raw, client)
    # Make the freshly uploaded icon resolvable before the list endpoint has
    # caught up with it.
    with _icon_lock:
        _icon_cache["map"][media_id] = f"{ICON_HOST}/{media_id}"
        _icon_bytes.pop(media_id, None)
    return get_card(card_id)


def _cover_bytes(data: bytes) -> bytes:
    """Crop to Yoto's MYO cover size (520x400) and re-encode as JPEG."""
    if not data:
        raise ValueError("No image was received.")
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - any decode failure is the same
        raise ValueError("That file is not an image Yoto can use.") from exc
    image = image.convert("RGB")
    width, height = image.size
    target = 520 / 400
    if width / height > target:
        new_width = int(round(height * target))
        left = (width - new_width) // 2
        image = image.crop((left, 0, left + new_width, height))
    elif width / height < target:
        new_height = int(round(width / target))
        top = (height - new_height) // 2
        image = image.crop((0, top, width, top + new_height))
    image = image.resize((520, 400), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92, optimize=True)
    return out.getvalue()


def set_cover(card_id: str, data: bytes) -> dict:
    client = _client()
    jpeg = _cover_bytes(data)
    media_url = client.upload_cover_bytes(
        jpeg, name=f"{card_id}-cover", cover_type="myo", mime="image/jpeg")
    raw = _raw_card(card_id, client=client)
    meta = raw.setdefault("metadata", {})
    cover = meta.get("cover")
    if not isinstance(cover, dict):
        cover = {}
    cover["imageL"] = media_url
    meta["cover"] = cover
    _write(raw, client)
    return get_card(card_id)


def cover_bytes(card_id: str) -> tuple[bytes, str]:
    """The card's current cover art, for the printable sheet designer."""
    raw = _raw_card(card_id)
    meta = raw.get("metadata") or {}
    content = raw.get("content") or {}
    url = ((meta.get("cover") or {}).get("imageL")
           or (content.get("cover") or {}).get("imageL") or "")
    if not url:
        raise ValueError("This card has no cover art.")
    response = requests.get(url, timeout=30)
    if response.status_code >= 400 or not response.content:
        raise ValueError(f"Yoto did not return the cover ({response.status_code}).")
    content_type = response.headers.get("Content-Type") or "image/jpeg"
    return response.content[:12 * 1024 * 1024], content_type


def design(card_id: str) -> dict:
    """A printable front/back card design built from the live Yoto card.

    This is the same layer format `jobs.design` returns, so the editor places
    it with the normal Add to sheet path. It needs chapters, which is why the
    library screen only offers it once the card is readable.
    """
    detail = get_card(card_id)
    card = detail.get("card") or {}
    chapters = detail.get("chapters") or []
    if not chapters:
        raise ValueError("This card has no chapters to print.")
    manifest = {
        "title": card.get("title") or "Yoto card",
        "author": card.get("author") or "",
        "license": "Yoto library",
        "detailUrl": "",
    }
    tracks = [
        {
            "number": index + 1,
            "title": chapter.get("title") or f"Chapter {index + 1}",
            "duration": chapter.get("duration") or 0,
            "size": 0,
        }
        for index, chapter in enumerate(chapters)
    ]
    row = {
        "index": 1,
        "tracks": tracks,
        "duration": sum(float(t["duration"]) for t in tracks),
        "size": 0,
    }
    cover_url = (f"/api/yoto/card/{urllib.parse.quote(card_id)}/cover.jpg"
                 if card.get("cover") else "")
    layers = art.card_design(manifest, row, 1, cover_url=cover_url)
    if cover_url:
        # The generated design assumes a square print cover; a Yoto library
        # cover is usually 520x400. Real dimensions keep the crop honest.
        try:
            from PIL import Image

            data, _ = cover_bytes(card_id)
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
            for layer in layers["front"]:
                if layer.get("type") == "image":
                    layer["imgW"] = width
                    layer["imgH"] = height
                    break
        except Exception:  # noqa: BLE001 - a missing cover must not kill print
            pass
    return {
        "jobId": f"yoto-{card_id}",
        "title": manifest["title"],
        "author": manifest["author"],
        "designs": [layers],
    }


def delete_card(card_id: str) -> None:
    client = _client()
    _call("DELETE", "/content/" + urllib.parse.quote(card_id), client=client)
    _invalid()


def connected() -> bool:
    from . import config

    return bool(config.get("yoto", "refreshToken", default=""))
