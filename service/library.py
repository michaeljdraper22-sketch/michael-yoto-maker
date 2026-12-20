"""Saved books — stream an audiobook without making a card.

This is the audiobook player's Library, folded into Yoto Maker: a cached
debrid release can be saved here and played chapter by chapter, minting a
fresh provider link per play. Nothing is downloaded and no Yoto card is
created; the card pipeline is a separate action.

The store lives beside config and jobs so the source copy and the installed
copy share one library: %USERPROFILE%\\.yoto-maker\\library.json.

A saved chapter keeps only provider ids ({provider,tid,fid}) — never a
TorBox URL, because those expire.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import config, sources
from .util import safe_filename

LIBRARY_PATH = config.APP_DIR / "library.json"

_lock = threading.RLock()
_cache: dict | None = None
_cache_stamp: float = -1.0


def _stamp() -> float:
    try:
        return LIBRARY_PATH.stat().st_mtime
    except OSError:
        return -1.0


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load() -> dict:
    global _cache, _cache_stamp
    stamp = _stamp()
    with _lock:
        if _cache is not None and stamp == _cache_stamp:
            return copy.deepcopy(_cache)
        raw = {}
        if LIBRARY_PATH.exists():
            try:
                raw = json.loads(LIBRARY_PATH.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
        if not isinstance(raw, dict) or not isinstance(raw.get("books"), list):
            raw = {"books": []}
        _cache = raw
        _cache_stamp = stamp
        return copy.deepcopy(_cache)


def _save(data: dict) -> None:
    global _cache, _cache_stamp
    with _lock:
        LIBRARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(LIBRARY_PATH.parent),
                                   prefix=".library-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
            os.replace(tmp, LIBRARY_PATH)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        _cache = copy.deepcopy(data)
        _cache_stamp = _stamp()


def all() -> list[dict]:
    """Saved books, newest first."""
    books = _load().get("books") or []
    return sorted(books, key=lambda b: b.get("added") or "", reverse=True)


def get(key: str) -> dict:
    for book in _load().get("books") or []:
        if book.get("key") == key:
            return book
    raise KeyError(key)


def add(source: str, source_id: str, provider: str = "") -> dict:
    """Resolve a release and save it for streaming.

    Only cached releases qualify: there is nothing to stream otherwise, and
    telling the user that here beats a player that fails on play.
    ``provider`` pins the lookup to the provider row the user picked.
    """
    detail = sources.item_detail(source, source_id, provider=provider)
    chapters = detail.get("chapters") or []
    meta = detail.get("debrid") or {}
    if not chapters:
        if meta.get("state") == "unconfigured":
            raise ValueError(
                "This source needs a TorBox or Premiumize key. Add one in "
                "Settings, then try again.")
        if meta.get("magnet"):
            raise ValueError(
                "This release is not cached on your account yet. Open "
                "Links to queue it, or make a card and let it download.")
        raise ValueError("That release has no audio files to stream.")

    info_hash = str(meta.get("infoHash") or "")
    key = f"{source}:{info_hash}" if info_hash else \
        f"{source}:{safe_filename(detail.get('title') or 'book', 60)}"

    book = {
        "key": key,
        "title": detail.get("title") or "Audiobook",
        "author": detail.get("author") or "",
        "narrator": detail.get("narrator") or "",
        "year": detail.get("year") or "",
        "cover": detail.get("cover") or "",
        "license": detail.get("license") or "",
        "detailUrl": detail.get("detailUrl") or "",
        "source": source,
        "sourceId": source_id,
        "provider": meta.get("provider")
        or (chapters[0].get("debrid") or {}).get("provider") or "",
        "infoHash": info_hash,
        "format": detail.get("format") or "",
        "sizeText": detail.get("sizeText") or "",
        "chapters": [
            {
                "index": chapter["index"],
                "title": chapter["title"],
                "fileName": chapter["fileName"],
                "size": int(chapter.get("size") or 0),
                "duration": float(chapter.get("duration") or 0),
                "debrid": dict(chapter.get("debrid") or {}),
            }
            for chapter in chapters
        ],
        "added": _now(),
        "lastPlayed": "",
    }

    data = _load()
    books = [b for b in data.get("books") or [] if b.get("key") != key]
    books.append(book)
    data["books"] = books
    _save(data)
    return book


def remove(key: str) -> bool:
    data = _load()
    books = data.get("books") or []
    kept = [b for b in books if b.get("key") != key]
    if len(kept) == len(books):
        return False
    data["books"] = kept
    _save(data)
    return True


def touch(key: str) -> None:
    """Record a play, so the list can sort by recent use later."""
    data = _load()
    for book in data.get("books") or []:
        if book.get("key") == key:
            book["lastPlayed"] = _now()
            _save(data)
            return


def track_url(book: dict, index: int) -> str:
    """A freshly minted provider URL for one chapter (expires — mint per play)."""
    chapters = book.get("chapters") or []
    if index < 0 or index >= len(chapters):
        raise KeyError(index)
    url = sources.playable_url({"chapters": chapters}, index)
    if not url:
        raise ValueError("That chapter has no provider link.")
    return url
