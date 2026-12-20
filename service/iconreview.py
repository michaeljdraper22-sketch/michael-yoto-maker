"""Read-only icon review library.

The icon foundry stages every finished 16x16 chapter icon in an ``iconlib``
folder beside the configured jobs folder (or ``ICON_REVIEW_DATA``):

* ``icons/<job>/picks.json`` + ``track-N.png`` — the icons and what they show
* ``analysis/<job>/briefs-*.json`` + ``chapter-digests.json`` — why each icon
  was chosen and what happens in that chapter/page
* ``pages/<job>/manifest.json`` + ``pages/<book>/spine-NN.jpg`` — picture-book
  page art matched to its track
* ``jobs/<job>/job.json`` (and ``cloud-jobs/``) — real titles and authors

This module turns that into two JSON views for the app — a compact book index
and one book's full icon/source detail — plus safe path lookups for the PNG
icons and page JPEGs. Nothing here writes icon art.

Codes are stable and short: each book gets a letter prefix (a, b, ... z, aa,
ab, ...) and its icons are numbered in track order, so the first book's icons
are a1, a2, ... and the second's are b1, b2, ... The assignment is persisted in
``iconlib/icon-codes.json`` so adding a new book never renames an old code.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

_INDEX_TTL = 120.0
_JOB_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CODE_RE = re.compile(r"^[a-z]+$")
_IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

_lock = threading.RLock()
_index_cache: dict[str, tuple[float, dict]] = {}


class ReviewError(Exception):
    """Base error for the icon review library."""


class NotFound(ReviewError):
    """The requested icon, page, or book does not exist."""


# ---------------------------------------------------------------------------
# paths / small JSON helpers
# ---------------------------------------------------------------------------


def data_root() -> Path:
    """Where the staged icon library lives.

    ``ICON_REVIEW_DATA`` or the foundry's ``ICON_FOUNDRY_DATA`` wins; otherwise
    iconlib sits beside the configured jobs folder.
    """
    env = os.environ.get("ICON_REVIEW_DATA") or os.environ.get("ICON_FOUNDRY_DATA")
    if env:
        return Path(env)
    try:
        from . import jobs as _jobs
        return Path(_jobs.JOB_ROOT).parent / "iconlib"
    except Exception:  # pragma: no cover - service import unavailable
        return Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".yoto-maker" / "iconlib"


def _resolve_root(root) -> Path:
    return Path(root) if root else data_root()


def _jobs_roots(root: Path) -> list[Path]:
    """Places a job.json might live, most specific first."""
    candidates: list[Path] = [root.parent / "jobs", root.parent / "cloud-jobs"]
    env_root = os.environ.get("YOTO_JOBS_ROOT")
    if env_root:
        candidates.insert(0, Path(env_root))
    try:
        from . import jobs as _jobs
        current = Path(_jobs.JOB_ROOT)
        candidates.extend([current, current.parent / "cloud-jobs"])
    except Exception:  # pragma: no cover
        pass
    seen: set[str] = set()
    out: list[Path] = []
    for path in candidates:
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def _read_json(path: Path):
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _valid_job(job: str) -> bool:
    return bool(job) and _JOB_RE.match(job) is not None and job not in (".", "..")


def _job_record(root: Path, job: str) -> dict:
    for base in _jobs_roots(root):
        data = _read_json(base / job / "job.json")
        if isinstance(data, dict):
            return data
    return {}


def _chapter_titles(job_rec: dict) -> dict[int, str]:
    titles: dict[int, str] = {}
    for card in job_rec.get("cards") or []:
        if not isinstance(card, dict):
            continue
        for track in card.get("tracks") or []:
            if not isinstance(track, dict):
                continue
            try:
                number = int(track.get("number"))
            except (TypeError, ValueError):
                continue
            title = str(track.get("title") or "").strip()
            if title:
                titles[number] = title
    if not titles:
        for track in job_rec.get("tracks") or []:
            if not isinstance(track, dict):
                continue
            try:
                number = int(track.get("number"))
            except (TypeError, ValueError):
                continue
            title = str(track.get("title") or "").strip()
            if title:
                titles[number] = title
        for index, chapter in enumerate(job_rec.get("chapters") or []):
            if not isinstance(chapter, dict):
                continue
            try:
                number = int(chapter.get("index", index + 1))
            except (TypeError, ValueError):
                number = index + 1
            title = str(chapter.get("title") or "").strip()
            if title and number not in titles:
                titles[number] = title
    return titles


def _batch_titles(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    batch_dir = root / "batches"
    if not batch_dir.is_dir():
        return out
    for path in sorted(batch_dir.glob("*.json")):
        if "smoke" in path.name.lower():
            continue
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        for book in data.get("books") or []:
            if not isinstance(book, dict):
                continue
            job = str(book.get("job") or "")
            title = str(book.get("title") or "").strip()
            if job and title and job not in out:
                out[job] = title
    return out


# ---------------------------------------------------------------------------
# stable short codes
# ---------------------------------------------------------------------------


def _letters(n: int) -> str:
    """0 -> a, 25 -> z, 26 -> aa, 27 -> ab, ... (bijective base 26)."""
    n = max(0, int(n))
    out = ""
    while True:
        out = chr(97 + (n % 26)) + out
        n = n // 26 - 1
        if n < 0:
            break
    return out


def _codes_path(root: Path) -> Path:
    return root / "icon-codes.json"


def _read_codes(root: Path) -> dict[str, str]:
    raw = _read_json(_codes_path(root))
    if not isinstance(raw, dict):
        return {}
    books = raw.get("books") if isinstance(raw.get("books"), dict) else raw
    out: dict[str, str] = {}
    for job, code in books.items():
        if isinstance(job, str) and isinstance(code, str):
            code = code.strip().lower()
            if _CODE_RE.match(code):
                out[job] = code
    return out


def _write_codes(root: Path, mapping: dict[str, str]) -> None:
    path = _codes_path(root)
    payload = {"version": 1, "books": mapping}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        # A read-only library still works; codes just fall back to sorted order.
        pass


def _assign_codes(root: Path, jobs_sorted: list[str]) -> dict[str, str]:
    """Keep saved codes, give new books the next free letter prefix."""
    with _lock:
        saved = _read_codes(root)
        clean: dict[str, str] = {}
        used: set[str] = set()
        for job in jobs_sorted:
            code = saved.get(job)
            if code and code not in used:
                clean[job] = code
                used.add(code)
        changed = set(saved) != set(clean) or any(saved.get(j, c) != c for j, c in clean.items())
        n = 0
        for job in jobs_sorted:
            if job in clean:
                continue
            while _letters(n) in used:
                n += 1
            code = _letters(n)
            clean[job] = code
            used.add(code)
            changed = True
        if changed:
            _write_codes(root, clean)
        return clean


# ---------------------------------------------------------------------------
# icons / picks
# ---------------------------------------------------------------------------


def _active_picks(root: Path, job: str) -> list[dict]:
    """Picks that have a real PNG, sorted by track number."""
    picks = _read_json(root / "icons" / job / "picks.json")
    if not isinstance(picks, dict):
        return []
    rows: list[dict] = []
    for key, pick in picks.items():
        if not isinstance(pick, dict):
            continue
        if str(pick.get("source") or "") == "skip":
            continue
        try:
            track = int(pick.get("track", key))
        except (TypeError, ValueError):
            continue
        if not (root / "icons" / job / f"track-{track}.png").is_file():
            continue
        rows.append({"track": track, "pick": pick})
    rows.sort(key=lambda row: row["track"])
    return rows


def _icon_path(root: Path, job: str, track: int) -> Path:
    if not _valid_job(job):
        raise NotFound("No such icon")
    if track < 1:
        raise NotFound("No such icon")
    icons_root = (root / "icons").resolve()
    target = (icons_root / job / f"track-{track}.png").resolve()
    try:
        target.relative_to(icons_root)
    except ValueError:
        raise NotFound("No such icon") from None
    if not target.is_file():
        raise NotFound("No such icon")
    return target


# ---------------------------------------------------------------------------
# source material: briefs, digests, picture-book pages
# ---------------------------------------------------------------------------


def _briefs(root: Path, job: str) -> dict:
    analysis = root / "analysis" / job
    for name in ("briefs-rtm.json", "briefs-chapters.json"):
        data = _read_json(analysis / name)
        if isinstance(data, dict) and data:
            return data
    return {}


def _digests(root: Path, job: str) -> dict:
    data = _read_json(root / "analysis" / job / "chapter-digests.json")
    return data if isinstance(data, dict) else {}


def _safe_page(root: Path, job: str, raw) -> Path | None:
    """Resolve a manifest/brief page path, refusing anything outside pages/."""
    if not raw:
        return None
    pages_root = (root / "pages").resolve()
    candidate = Path(str(raw))
    tries: list[Path] = []
    if candidate.is_absolute():
        tries.append(candidate)
    else:
        tries.extend([root / "pages" / job / candidate, root / "pages" / candidate, root / candidate])
    for path in tries:
        try:
            resolved = path.resolve()
            resolved.relative_to(pages_root)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _manifest(root: Path, job: str):
    data = _read_json(root / "pages" / job / "manifest.json")
    return data if isinstance(data, dict) else None


def _page_map(root: Path, job: str, manifest, briefs: dict) -> dict[int, dict]:
    out: dict[int, dict] = {}
    books = (manifest or {}).get("books") or {}
    for row in (manifest or {}).get("tracks") or []:
        if not isinstance(row, dict):
            continue
        try:
            track = int(row.get("track"))
        except (TypeError, ValueError):
            continue
        path = _safe_page(root, job, row.get("page_image"))
        if not path:
            continue
        book_id = str(row.get("book_id") or "")
        book = books.get(book_id) if isinstance(books, dict) else None
        book_title = str((book or {}).get("title") or "") if isinstance(book, dict) else ""
        out[track] = {
            "path": path,
            "file": path.name,
            "spine": row.get("spine"),
            "book_id": book_id,
            "book_title": book_title,
            "page_title": str(row.get("title") or ""),
        }
    for key, brief in briefs.items():
        if not isinstance(brief, dict):
            continue
        try:
            track = int(key)
        except (TypeError, ValueError):
            continue
        if track in out:
            continue
        path = _safe_page(root, job, brief.get("page_image"))
        if not path:
            continue
        out[track] = {
            "path": path,
            "file": path.name,
            "spine": brief.get("spine"),
            "book_id": str(brief.get("book_id") or ""),
            "book_title": str(brief.get("book_title") or ""),
            "page_title": str(brief.get("title") or ""),
        }
    return out


def _as_list(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _clean(value) -> str:
    return str(value or "").strip()


# ---------------------------------------------------------------------------
# index + book detail
# ---------------------------------------------------------------------------


def _build_index(root: Path) -> dict:
    batch_titles = _batch_titles(root)
    icons_dir = root / "icons"
    jobs: list[str] = []
    if icons_dir.is_dir():
        for entry in sorted(icons_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and (entry / "picks.json").is_file():
                jobs.append(entry.name)

    records: dict[str, dict] = {}
    for job in jobs:
        job_rec = _job_record(root, job)
        active = _active_picks(root, job)
        manifest = _manifest(root, job) or {}
        manifest_tracks = {
            int(row.get("track"))
            for row in manifest.get("tracks") or []
            if isinstance(row, dict) and str(row.get("page_image") or "").strip()
        }
        page_tracks = [row["track"] for row in active if row["track"] in manifest_tracks]
        records[job] = {
            "job": job,
            "title": _clean(job_rec.get("title")) or batch_titles.get(job) or job,
            "author": _clean(job_rec.get("author")),
            "iconCount": len(active),
            "pageCount": len(page_tracks),
            "hasPages": bool(page_tracks),
        }

    # Persisted codes must be assigned in title order once, so the first
    # index build decides a,b,c...; later builds only append new books.
    order = sorted(jobs, key=lambda job: (records[job]["title"].casefold(), job))
    codes = _assign_codes(root, order)

    books = []
    for job in order:
        row = records[job]
        books.append({
            "job": job,
            "code": codes[job],
            "title": row["title"],
            "author": row["author"],
            "iconCount": row["iconCount"],
            "pageCount": row["pageCount"],
            "hasPages": row["hasPages"],
            "source": "pages" if row["hasPages"] else "chapters",
        })

    page_books = sum(1 for book in books if book["hasPages"])
    page_icons = sum(book["pageCount"] for book in books)
    return {
        "available": bool(books),
        "root": str(root),
        "totals": {
            "books": len(books),
            "icons": sum(book["iconCount"] for book in books),
            "pageBooks": page_books,
            "pageIcons": page_icons,
        },
        "books": books,
    }


def index(root=None, fresh: bool = False) -> dict:
    """Compact list of every book with its code and icon count."""
    base = _resolve_root(root)
    key = str(base.resolve()) if base.exists() else str(base)
    now = time.time()
    if not fresh:
        with _lock:
            hit = _index_cache.get(key)
            if hit and now - hit[0] < _INDEX_TTL:
                return hit[1]
    data = _build_index(base)
    with _lock:
        _index_cache[key] = (now, data)
    return data


def _index_book(job: str, root=None) -> tuple[dict, dict] | None:
    """Fresh-enough index lookup so code assignments stay current."""
    data = index(root)
    for book in data.get("books") or []:
        if book.get("job") == job:
            return data, book
    return None


def book(job: str, root=None) -> dict:
    """One book with every icon next to its page or chapter summary."""
    if not _valid_job(job):
        raise NotFound("No such icon book")
    base = _resolve_root(root)
    found = _index_book(job, base)
    if not found:
        raise NotFound("No such icon book")
    _, meta = found

    picks = _read_json(base / "icons" / job / "picks.json")
    if not isinstance(picks, dict):
        raise NotFound("No such icon book")
    briefs = _briefs(base, job)
    digests = _digests(base, job)
    manifest = _manifest(base, job)
    pages = _page_map(base, job, manifest, briefs)
    job_rec = _job_record(base, job)
    titles = _chapter_titles(job_rec)

    rows = _active_picks(base, job)
    icons: list[dict] = []
    for number, row in enumerate(rows, start=1):
        track = row["track"]
        pick = row["pick"]
        brief = briefs.get(str(track)) or {}
        if not isinstance(brief, dict):
            brief = {}
        digest = digests.get(str(track)) or {}
        if not isinstance(digest, dict):
            digest = {}
        icon_brief = brief.get("icon_brief") if isinstance(brief.get("icon_brief"), dict) else {}
        key_element = brief.get("key_element") if isinstance(brief.get("key_element"), dict) else {}
        page = pages.get(track)

        title = titles.get(track) or ""
        if not title:
            pick_title = _clean(pick.get("title"))
            if pick_title and pick_title.lower() != f"track {track}":
                title = pick_title
        if not title and page:
            title = page.get("page_title") or ""
            if page.get("book_title") and title and not title.startswith(page["book_title"]):
                title = f'{page["book_title"]} — {title}'
        if not title:
            title = f"Chapter {track}"

        item = {
            "code": f'{meta["code"]}{number}',
            "number": number,
            "track": track,
            "title": title,
            "iconUrl": f"/api/icons/library/icon/{job}/{track}.png",
            "sourceKind": "page" if page else "chapter",
            "mainIdea": _clean(brief.get("main_idea")) or _clean(pick.get("main_idea")),
            "keyLabel": _clean(key_element.get("label")),
            "evidence": _clean(key_element.get("evidence")),
            "why": _clean(brief.get("why")),
            "subject": _clean(pick.get("subject")) or _clean(icon_brief.get("subject")),
            "action": _clean(icon_brief.get("action")),
            "props": _as_list(icon_brief.get("props")),
            "expression": _clean(icon_brief.get("expression")),
            "composition": _clean(icon_brief.get("composition")),
            "avoid": _as_list(icon_brief.get("avoid")),
            "alternates": _as_list(brief.get("alternates")),
            "text": _clean(pick.get("text")) or _clean(brief.get("text")),
            "summary": _clean(digest.get("summary")),
            "bestMoment": _clean(digest.get("best_moment")),
            "setting": _clean(digest.get("setting")),
            "keyEvents": _as_list(digest.get("key_events")),
            "design": _clean(pick.get("design")) or _clean(pick.get("name")),
            "artSource": _clean(pick.get("source")),
            "qcPass": bool(pick["qc"].get("pass")) if isinstance(pick.get("qc"), dict) and "pass" in pick["qc"] else None,
        }
        if page:
            item["pageUrl"] = f"/api/icons/library/page/{job}/{track}"
            item["pageFile"] = page["file"]
            item["pageSpine"] = page["spine"]
            item["pageTitle"] = page["page_title"] or title
            item["pageBookTitle"] = page["book_title"]
            item["pageBookId"] = page["book_id"]
        icons.append(item)

    page_count = sum(1 for icon in icons if icon["sourceKind"] == "page")
    out = {
        "job": job,
        "code": meta["code"],
        "title": meta["title"],
        "author": meta["author"],
        "iconCount": len(icons),
        "pageCount": page_count,
        "sourceKind": "pages" if page_count else "chapters",
        "icons": icons,
    }
    # Keep the index in step if new icons appeared since it was built.
    if len(icons) != meta.get("iconCount"):
        out["indexStale"] = True
    return out


def gallery(root=None) -> dict:
    """Every icon across every book in one compact payload.

    Used by the all-icons gallery so the review UI can show thousands of
    icons at once. Only the fields needed for tiles/codes are included; full
    source notes are fetched lazily with ``book()`` when an icon is opened.
    """
    base = _resolve_root(root)
    idx = index(base)
    books = []
    total = 0
    for meta in idx.get("books") or []:
        job = meta["job"]
        picks = _read_json(base / "icons" / job / "picks.json")
        if not isinstance(picks, dict):
            continue
        briefs = _briefs(base, job)
        manifest = _manifest(base, job) or {}
        page_tracks = {
            int(row.get("track"))
            for row in manifest.get("tracks") or []
            if isinstance(row, dict) and str(row.get("page_image") or "").strip()
            and str(row.get("track") or "").isdigit()
        }
        rows = []
        for key, pick in picks.items():
            if not isinstance(pick, dict):
                continue
            if str(pick.get("source") or "") == "skip":
                continue
            try:
                track = int(pick.get("track", key))
            except (TypeError, ValueError):
                continue
            if not (base / "icons" / job / f"track-{track}.png").is_file():
                continue
            rows.append((track, pick))
        rows.sort(key=lambda row: row[0])
        icons = []
        for number, (track, pick) in enumerate(rows, start=1):
            brief = briefs.get(str(track)) or {}
            if not isinstance(brief, dict):
                brief = {}
            title = _clean(brief.get("title")) or _clean(pick.get("title"))
            if not title or title.lower() == f"track {track}":
                title = f"Chapter {track}"
            is_page = track in page_tracks
            icons.append({
                "code": f'{meta["code"]}{number}',
                "number": number,
                "track": track,
                "job": job,
                "bookCode": meta["code"],
                "bookTitle": meta["title"],
                "title": title,
                "mainIdea": _clean(brief.get("main_idea")) or _clean(pick.get("main_idea")),
                "iconUrl": f"/api/icons/library/icon/{job}/{track}.png",
                "sourceKind": "page" if is_page else "chapter",
                "qcPass": bool(pick["qc"].get("pass")) if isinstance(pick.get("qc"), dict) and "pass" in pick["qc"] else None,
            })
        row = dict(meta)
        row["iconCount"] = len(icons)
        row["sourceKind"] = "pages" if page_tracks else "chapters"
        row["icons"] = icons
        books.append(row)
        total += len(icons)
    return {
        "available": bool(books),
        "root": str(base),
        "totals": {"books": len(books), "icons": total},
        "books": books,
    }


# ---------------------------------------------------------------------------
# staged change reviews (review-*/review.json beside icons/)
# ---------------------------------------------------------------------------

_REVIEW_ID_RE = re.compile(r"^[a-z0-9_-]+$")
_REVIEW_CODE_RE = re.compile(r"^[a-z]+\d+$")
_REVIEW_SLOTS = ("original", "a", "b", "c", "d")
_REVIEW_STATUSES = ("pending", "accepted", "rework")
_REVIEW_NOTE_MAX = 4000


def _review_id(data: dict, fallback: str) -> str:
    raw = str(data.get("id") or fallback).strip().lower()
    return raw if _REVIEW_ID_RE.match(raw) else ""


def _review_dirs(base: Path) -> list[tuple[Path, dict, str]]:
    out: list[tuple[Path, dict, str]] = []
    try:
        entries = sorted(base.glob("review-*"), key=lambda p: p.name)
    except OSError:
        return out
    for folder in entries:
        if not folder.is_dir():
            continue
        data = _read_json(folder / "review.json")
        if not isinstance(data, dict):
            continue
        rid = _review_id(data, folder.name[len("review-"):])
        if not rid:
            continue
        out.append((folder, data, rid))
    return out


def _review_icon_url(batch: str, code: str, slot: str) -> str:
    return f"/api/icons/library/review/{batch}/{code}/{slot}.png"


def _review_folder(base: Path, batch: str) -> tuple[Path, dict, str] | None:
    for folder, data, rid in _review_dirs(base):
        if rid == batch:
            return folder, data, rid
    return None


def _review_known_codes(data: dict) -> set[str]:
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        return set()
    return {
        str(raw.get("code") or "").strip().lower()
        for raw in raw_items if isinstance(raw, dict)
    }


def _review_decision_record(raw) -> dict | None:
    """Clean one persisted decision; invalid records are ignored on read."""
    if not isinstance(raw, dict):
        return None
    winner = raw.get("winner")
    if winner in (None, "", "none"):
        winner = None
    else:
        winner = str(winner).strip().lower()
        if winner not in _REVIEW_SLOTS:
            winner = None
    status = str(raw.get("status") or "pending").strip().lower()
    if status not in _REVIEW_STATUSES:
        status = "pending"
    note = raw.get("note")
    note = str(note)[:_REVIEW_NOTE_MAX] if isinstance(note, str) else ""
    if status == "accepted" and not winner:
        winner = "original"
    if status == "pending" and not winner and not note.strip():
        return None
    return {
        "winner": winner,
        "status": status,
        "note": note,
        "updated": int(raw.get("updated") or 0),
    }


def _load_review_decisions(folder: Path, known_codes: set[str]) -> dict[str, dict]:
    raw = _read_json(folder / "decisions.json")
    source = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(source, dict):
        return {}
    out: dict[str, dict] = {}
    for code, rec in source.items():
        code = str(code or "").strip().lower()
        if code not in known_codes:
            continue
        clean = _review_decision_record(rec)
        if clean:
            out[code] = clean
    return out


def review_batches(root=None) -> dict:
    """Every staged change-review batch, ready for the Icon Review UI.

    A batch lives in ``iconlib/review-*/review.json`` with its 16x16 PNGs under
    ``assets/<code>/`` beside it. Filesystem paths are never returned; icons
    become same-origin API URLs.
    """
    base = _resolve_root(root)
    batches: list[dict] = []
    for folder, data, rid in _review_dirs(base):
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            continue
        items: list[dict] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            code = str(raw.get("code") or "").strip().lower()
            if not _REVIEW_CODE_RE.match(code):
                continue
            row = dict(raw)
            row["code"] = code
            original = raw.get("original") if isinstance(raw.get("original"), dict) else {}
            original = dict(original)
            original["iconUrl"] = _review_icon_url(rid, code, "original")
            row["original"] = original
            candidates: list[dict] = []
            raw_cands = raw.get("candidates")
            for cand in raw_cands if isinstance(raw_cands, list) else []:
                if not isinstance(cand, dict):
                    continue
                cid = str(cand.get("id") or "").strip().lower()
                if cid not in _REVIEW_SLOTS[1:]:
                    continue
                cpath = folder / "assets" / code / f"{cid}.png"
                if not cpath.is_file():
                    continue
                crow = dict(cand)
                crow["id"] = cid
                crow["letter"] = str(cand.get("letter") or cid.upper()).upper()
                crow["iconUrl"] = _review_icon_url(rid, code, cid)
                candidates.append(crow)
            if not candidates:
                continue
            row["candidates"] = candidates
            items.append(row)
        if not items:
            continue
        batches.append({
            "id": rid,
            "title": _clean(data.get("title")) or rid,
            "subtitle": _clean(data.get("subtitle")),
            "created": _clean(data.get("created")),
            "note": _clean(data.get("note")),
            "itemCount": len(items),
            "items": items,
            "decisions": _load_review_decisions(
                folder, {str(it.get("code") or "") for it in items}),
        })
    return {"available": bool(batches), "batches": batches}


def save_review_decision(batch: str, payload: dict, root=None) -> dict:
    """Save one reviewer decision (winner, accepted/rework, note) for a batch.

    Decisions are staged beside ``review.json`` in ``decisions.json``. Nothing
    is copied into the icon library or published to Yoto here.
    """
    batch = str(batch or "").strip().lower()
    if not _REVIEW_ID_RE.match(batch):
        raise NotFound("No such review batch")
    payload = payload if isinstance(payload, dict) else {}
    code = str(payload.get("code") or "").strip().lower()
    if not _REVIEW_CODE_RE.match(code):
        raise ReviewError("A valid icon code is required")

    winner = payload.get("winner")
    if winner in (None, "", "none"):
        winner = None
    else:
        winner = str(winner).strip().lower()
        if winner not in _REVIEW_SLOTS:
            raise ReviewError("Winner must be original, a, b, c, d, or empty")

    status = str(payload.get("status") or "pending").strip().lower()
    if status not in _REVIEW_STATUSES:
        raise ReviewError("Status must be pending, accepted, or rework")

    raw_note = payload.get("note", "")
    if raw_note is None:
        raw_note = ""
    if not isinstance(raw_note, str):
        raise ReviewError("Note must be text")
    note = raw_note.strip()[:_REVIEW_NOTE_MAX]
    if status == "accepted" and not winner:
        winner = "original"

    base = _resolve_root(root)
    with _lock:
        found = _review_folder(base, batch)
        if not found:
            raise NotFound("No such review batch")
        folder, data, _rid = found
        known = _review_known_codes(data)
        if code not in known:
            raise NotFound("No such review icon")

        existing = _load_review_decisions(folder, known)
        record = _review_decision_record({
            "winner": winner,
            "status": status,
            "note": note,
            "updated": int(time.time() * 1000),
        })
        if record:
            existing[code] = record
        else:
            existing.pop(code, None)

        path = folder / "decisions.json"
        stored = {
            "version": 1,
            "batch": batch,
            "updated": int(time.time() * 1000),
            "items": existing,
        }
        try:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(stored, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise ReviewError("Could not save the review decision") from exc
        return {
            "ok": True,
            "batch": batch,
            "code": code,
            "decision": existing.get(code),
            "decisions": existing,
        }


def review_asset(batch: str, code: str, slot: str, root=None) -> Path:
    """Resolve one staged review icon PNG with strict id/code/slot checks."""
    batch = str(batch or "").strip().lower()
    code = str(code or "").strip().lower()
    slot = str(slot or "").strip().lower()
    if not _REVIEW_ID_RE.match(batch) or not _REVIEW_CODE_RE.match(code) or slot not in _REVIEW_SLOTS:
        raise NotFound("No such review icon")
    base = _resolve_root(root)
    for folder, data, rid in _review_dirs(base):
        if rid != batch:
            continue
        items = data.get("items")
        known = {
            str(it.get("code") or "").strip().lower()
            for it in items if isinstance(it, dict)
        } if isinstance(items, list) else set()
        if code not in known:
            raise NotFound("No such review icon")
        target = (folder / "assets" / code / f"{slot}.png").resolve()
        try:
            target.relative_to(folder.resolve())
        except ValueError:
            raise NotFound("No such review icon") from None
        if not target.is_file():
            raise NotFound("No such review icon")
        return target
    raise NotFound("No such review batch")


# ---------------------------------------------------------------------------
# binary endpoints
# ---------------------------------------------------------------------------


def icon_file(job: str, track: int, root=None) -> Path:
    return _icon_path(_resolve_root(root), job, int(track))


def page_file(job: str, track: int, root=None) -> tuple[Path, str]:
    if not _valid_job(job):
        raise NotFound("No source page")
    base = _resolve_root(root)
    picks = _read_json(base / "icons" / job / "picks.json")
    if not isinstance(picks, dict):
        raise NotFound("No source page")
    pages = _page_map(base, job, _manifest(base, job), _briefs(base, job))
    page = pages.get(int(track))
    if not page:
        raise NotFound("No source page")
    content_type = _IMAGE_TYPES.get(page["path"].suffix.lower(), "application/octet-stream")
    return page["path"], content_type
