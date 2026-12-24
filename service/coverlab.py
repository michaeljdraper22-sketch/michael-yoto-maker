"""Cover Art Lab — retrieval-first portrait artwork for physical Yoto cards.

The lab is deliberately separate from Icon Lab. Icon Lab edits tiny player
icons; this module looks for real, higher-quality cover art, records where it
came from, and renders exact 720 x 1141 portrait print masters for CR80 cards.

The normal path is deterministic and offline after images have been gathered:
search published-cover catalogues, download candidates, score their metadata,
and either fit a genuine portrait cover or keep a square illustration intact in
an ambient wrap. Optional local-model originals are recorded as a separate
treatment kind, never disguised as a published cover.

Nothing here uploads to Yoto, changes a live card, or replaces the Cover Atlas.
All files and decisions live under ~/.yoto-maker/coverlab (or COVERLAB_DATA).
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

from . import appinfo


MASTER_W = 720
MASTER_H = 1141
MASTER_LABEL = "720 × 1141 px portrait · CR80 / 53.98 × 85.60 mm"
RECIPE_VERSION = "portrait-lab-1"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
ASSET_REL = re.compile(r"^(?:(?:sources|treatments)/[A-Za-z0-9._-]+|baseline\.(?:jpg|png))$")
USER_AGENT = "MichaelYotoMaker-CoverLab/1.0 (local personal cover research)"
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024

PROVIDERS = ("apple-books", "google-books", "open-library")
PROVIDER_LABELS = {
    "apple-books": "Apple Books",
    "google-books": "Google Books",
    "open-library": "Open Library",
}
PROVIDER_PRIOR = {"apple-books": 0.98, "google-books": 0.96, "open-library": 0.94}
ALLOWED_HOST_SUFFIXES = (
    "mzstatic.com", "books.google.com", "books.googleusercontent.com",
    "covers.openlibrary.org", "openlibrary.org",
)

STATE_LABELS = {
    "new": "Not searched yet",
    "needs-original": "Needs original artwork",
    "ready": "Ready for review",
    "chosen": "Chosen for print",
}

# Tells us the artwork is really the same book. These suffixes on Yoto titles
# describe the audio edition, not a different book.
_EDITION_SUFFIXES = (
    "card ", "part ", "bbc ", "read by", "books ", "book ", "volumes ",
    "unabridged", "dramatised", "dramatized", "librivox", "full cast",
    "a story", "audiobook",
)
_BAD_TITLE_WORDS = re.compile(
    r"\b(?:study guide|book summary|summary|analysis|cliffsnotes|sparknotes|"
    r"teacher'?s guide|lesson plans?|coloring book|colouring book|sticker book|"
    r"journal|notebook|planner|calendar|word search|quiz)\b", re.I,
)

_LOCK = threading.RLock()


class CoverLabError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# storage — small JSON project documents + immutable source / master files
# ---------------------------------------------------------------------------


def data_root() -> Path:
    override = (os.environ.get("COVERLAB_DATA") or "").strip()
    return Path(override).expanduser() if override else appinfo.data_dir() / "coverlab"


def _projects_dir() -> Path:
    return data_root() / "projects"


def _pdir(pid: str) -> Path:
    if not pid or not SAFE_ID.match(pid) or pid in (".", ".."):
        raise CoverLabError("Invalid cover project id.", 400)
    return _projects_dir() / pid


def _project_path(pid: str) -> Path:
    return _pdir(pid) / "project.json"


def _read_json(path: Path, default=None):
    for attempt in range(4):
        try:
            with Path(path).open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except PermissionError:
            if attempt == 3:
                return default
            time.sleep(0.015)
        except (OSError, ValueError, TypeError):
            return default
    return default


def _write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(50):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 49:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.015)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _event(project: dict, kind: str, **payload) -> None:
    row = {"at": utcnow(), "kind": kind}
    row.update(payload)
    project.setdefault("events", []).append(row)
    project["events"] = project["events"][-500:]


def _load(pid: str) -> dict:
    p = _read_json(_project_path(pid))
    if not isinstance(p, dict):
        raise CoverLabError("That Cover Art Lab project does not exist.", 404)
    return p


def _save(p: dict) -> None:
    p["updatedAt"] = utcnow()
    _write_json(_project_path(p["id"]), p)


def _clean_text(value, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _new_id() -> str:
    return "cl-" + secrets.token_hex(5)


def create_project(payload: dict) -> dict:
    body = payload if isinstance(payload, dict) else {}
    title = _clean_text(body.get("title"), 280)
    author = _clean_text(body.get("author"), 200)
    if not title:
        raise CoverLabError("Give the card a title to search for.", 400)
    pid = _clean_text(body.get("id"), 100) or _new_id()
    if not SAFE_ID.match(pid):
        raise CoverLabError("Invalid cover project id.", 400)
    now = utcnow()
    with _LOCK:
        if _project_path(pid).exists():
            raise CoverLabError("A Cover Art Lab project with that id already exists.", 409)
        p = {
            "version": 1,
            "id": pid,
            "title": title,
            "author": author,
            "cardId": _clean_text(body.get("cardId"), 100),
            "note": _clean_text(body.get("note"), 1000),
            "pilot": bool(body.get("pilot")),
            "pilotGroup": _clean_text(body.get("pilotGroup"), 80),
            "order": body.get("order"),
            "createdAt": now,
            "updatedAt": now,
            "sources": [],
            "treatments": [],
            "discovered": [],
            "searchLog": [],
            "lastRun": None,
            "chosenTreatmentId": "",
            "events": [],
        }
        _event(p, "created", title=title)
        _save(p)
    return project_view(_load(pid))


def update_project(pid: str, payload: dict) -> dict:
    body = payload if isinstance(payload, dict) else {}
    with _LOCK:
        p = _load(pid)
        if "title" in body:
            title = _clean_text(body["title"], 280)
            if not title:
                raise CoverLabError("A card needs a title.", 400)
            p["title"] = title
        if "author" in body:
            p["author"] = _clean_text(body["author"], 200)
        if "note" in body:
            p["note"] = _clean_text(body["note"], 1000)
        _event(p, "updated")
        _save(p)
    return project_view(p)


# ---------------------------------------------------------------------------
# matching and provider metadata
# ---------------------------------------------------------------------------


def _plain(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ").replace("’", "'").replace("‘", "'")
    text = re.sub(r"['’]", "", text)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _base_title(title: str) -> str:
    raw = re.sub(r"\s+", " ", str(title or "")).strip()
    raw = raw.replace("—", " — ").replace("–", " — ")
    raw = re.sub(r"\s+", " ", raw).strip()
    if " — " in raw:
        left, right = [x.strip() for x in raw.split(" — ", 1)]
        if right.casefold().startswith(_EDITION_SUFFIXES):
            return left
        # “Series 04 — Book title” / “Series #4 — Book title”
        if re.search(r"(?:\d+|#\d+)\s*$", left):
            return right
    return raw


def _title_variants(title: str) -> list[str]:
    base = _base_title(title)
    out = [base]
    if ": " in base:
        before, after = [x.strip() for x in base.split(": ", 1)]
        if after and after != base:
            out.append(after)
        if before and len(before) > 3:
            out.append(before)
    # A few Yoto titles carry a trailing series/volume annotation in brackets.
    out.append(re.sub(r"\s*[\[(][^\])]*[\])]\s*$", "", base).strip())
    return list(dict.fromkeys(x for x in out if len(x) > 1))


def _author_queries(author: str) -> list[str]:
    raw = str(author or "").strip()
    if not raw or raw.casefold() in {"various", "unknown", "various authors", "n/a"}:
        return []
    first = re.split(r"\s*[,;/]\s*", raw)[0].strip()
    if first.casefold() in {"various", "unknown"}:
        return []
    return [first] if first else []


def _title_similarity(card_title: str, candidate_title: str) -> float:
    a = _plain(_base_title(card_title))
    b = _plain(candidate_title)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
        # A very short substring is weak evidence (“Bluey” inside every spin-off).
        if len(shorter.split()) >= 2 or len(shorter) >= 18:
            return 0.965
    direct = SequenceMatcher(None, a, b).ratio()
    stop = {"the", "a", "an", "of", "and", "to", "in", "on", "for", "with"}
    ac = " ".join(x for x in a.split() if x not in stop)
    bc = " ".join(x for x in b.split() if x not in stop)
    compact = SequenceMatcher(None, ac, bc).ratio() if ac and bc else direct
    aa, bb = set(a.split()), set(b.split())
    union = aa | bb
    jacc = len(aa & bb) / len(union) if union else 0.0
    return round(max(direct, compact, jacc * 0.97), 4)


def _author_similarity(card_author: str, authors: list[str] | str) -> float | None:
    card_names = _author_queries(card_author)
    if not card_names:
        return None
    if isinstance(authors, str):
        authors = [authors]
    a = _plain(card_names[0])
    best = 0.0
    for other in authors or []:
        b = _plain(other)
        if not b:
            continue
        if a == b:
            best = max(best, 1.0)
        elif a in b or b in a:
            best = max(best, 0.95)
        else:
            best = max(best, SequenceMatcher(None, a, b).ratio())
    return round(best, 4)


def score_metadata(card_title: str, card_author: str, candidate: dict) -> dict:
    ts = _title_similarity(card_title, candidate.get("title") or "")
    aus = _author_similarity(card_author, candidate.get("authors") or [])
    prior = PROVIDER_PRIOR.get(candidate.get("provider") or "", 0.9)
    penalty = 0.0
    candidate_title = str(candidate.get("title") or "")
    if _BAD_TITLE_WORDS.search(candidate_title) and not _BAD_TITLE_WORDS.search(card_title):
        penalty += 0.24
    base_title = _plain(_base_title(card_title))
    cand_norm = _plain(candidate_title)
    # A different explicit volume/number is an edition mismatch, not a match.
    numbers_a = set(re.findall(r"\b\d+\b", base_title))
    numbers_b = set(re.findall(r"\b\d+\b", cand_norm))
    if numbers_a and numbers_b and not (numbers_a & numbers_b):
        penalty += 0.08
    if aus is None:
        raw = 0.915 * ts + 0.085 * prior
    else:
        raw = 0.845 * ts + 0.085 * aus + 0.07 * prior
    raw = max(0.0, raw - penalty)
    return {"titleSim": round(ts, 4), "authorSim": aus, "relevance": round(100 * raw, 1),
            "penalty": round(penalty, 3)}


def _http_get(url: str, *, params=None, timeout=28):
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, timeout=timeout,
                             headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}"
                time.sleep(1.1 * (attempt + 1))
                continue
            return r
        except requests.RequestException as exc:
            last = f"{type(exc).__name__}: {exc}"
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(last or "request failed")


def _search_apple(title: str, author: str, limit: int = 20) -> list[dict]:
    term = (title + (" " + author if author else "")).strip()
    r = _http_get("https://itunes.apple.com/search", params={
        "term": term, "entity": "ebook", "limit": limit, "country": "US", "lang": "en_us",
    })
    if r.status_code != 200:
        raise RuntimeError(f"Apple Books HTTP {r.status_code}")
    rows = []
    for item in (r.json() or {}).get("results") or []:
        art = str(item.get("artworkUrl100") or item.get("artworkUrl60") or "")
        if not art:
            continue
        # The API's 100x100 URL is only a scaled variant. Request a print-sized
        # rendition of the SAME source artwork; never upscale the thumbnail.
        art = re.sub(r"/\d+x\d+bb\.(jpg|jpeg|png|webp)$", r"/1200x1800bb.\1", art, flags=re.I)
        rows.append({
            "provider": "apple-books", "externalId": str(item.get("trackId") or ""),
            "title": item.get("trackName") or "", "authors": [item.get("artistName") or ""],
            "published": str(item.get("releaseDate") or "")[:10],
            "publisher": "", "imageUrl": art,
            "infoUrl": str(item.get("trackViewUrl") or ""),
            "description": _clean_text(item.get("description") or "", 380),
        })
    return rows


_GOOGLE_NS = {"a": "http://www.w3.org/2005/Atom", "dc": "http://purl.org/dc/terms"}


def parse_google_feed(content: bytes) -> list[dict]:
    root = ET.fromstring(content)
    rows = []
    for entry in root.findall("a:entry", _GOOGLE_NS):
        vol = entry.findtext("dc:identifier", default="", namespaces=_GOOGLE_NS)
        if not vol:
            continue
        rows.append({
            "provider": "google-books", "externalId": vol,
            "title": entry.findtext("a:title", default="", namespaces=_GOOGLE_NS),
            "authors": [x.text or "" for x in entry.findall("dc:creator", _GOOGLE_NS)],
            "published": entry.findtext("dc:date", default="", namespaces=_GOOGLE_NS),
            "publisher": entry.findtext("dc:publisher", default="", namespaces=_GOOGLE_NS),
            "imageUrl": "https://books.google.com/books/content?" + urllib.parse.urlencode({
                "id": vol, "printsec": "frontcover", "img": "1", "zoom": "6", "source": "gbs_api",
            }),
            "infoUrl": "https://books.google.com/books?" + urllib.parse.urlencode({"id": vol}),
            "description": "",
        })
    return rows


def _search_google(title: str, author: str, limit: int = 20) -> list[dict]:
    clean = title.replace('"', "").replace("'", "")
    q = f'intitle:"{clean}"'
    if author:
        q += f' inauthor:"{author.replace(chr(34), "")}"'
    r = _http_get("https://books.google.com/books/feeds/volumes", params={"q": q, "max-results": limit})
    if r.status_code != 200:
        raise RuntimeError(f"Google Books feed HTTP {r.status_code}")
    return parse_google_feed(r.content)


def _search_openlibrary(title: str, author: str, limit: int = 20) -> list[dict]:
    params = {
        "title": title, "limit": limit,
        "fields": "key,title,author_name,first_publish_year,cover_i,edition_key,language",
    }
    if author:
        params["author"] = author
    r = _http_get("https://openlibrary.org/search.json", params=params, timeout=28)
    if r.status_code != 200:
        raise RuntimeError(f"Open Library HTTP {r.status_code}")
    rows = []
    for doc in (r.json() or {}).get("docs") or []:
        if not doc.get("cover_i"):
            continue
        rows.append({
            "provider": "open-library", "externalId": str(doc.get("key") or ""),
            "title": doc.get("title") or "",
            "authors": [a for a in doc.get("author_name") or [] if a],
            "published": str(doc.get("first_publish_year") or ""),
            "publisher": "",
            "imageUrl": f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg?default=false",
            "infoUrl": "https://openlibrary.org" + str(doc.get("key") or ""),
            "description": "",
        })
    return rows


_PROVIDER_FUNCTIONS = {
    "apple-books": _search_apple,
    "google-books": _search_google,
    "open-library": _search_openlibrary,
}


def _queries_for(title: str, author: str) -> list[tuple[str, str]]:
    authors = _author_queries(author)
    out = []
    for variant in _title_variants(title)[:4]:
        if authors:
            out.append((variant, authors[0]))
        out.append((variant, ""))
    return list(dict.fromkeys(out))


def search_candidates(title: str, author: str, providers=None, per_provider_queries: int = 3) -> tuple[list[dict], list[dict]]:
    """Search public metadata catalogues; return ranked candidates + a query log."""
    chosen = [x for x in (providers or PROVIDERS) if x in _PROVIDER_FUNCTIONS]
    queries = _queries_for(title, author)
    found: list[dict] = []
    log: list[dict] = []
    for provider in chosen:
        fn = _PROVIDER_FUNCTIONS[provider]
        tried = 0
        for query_title, query_author in queries:
            if tried >= per_provider_queries:
                break
            tried += 1
            entry = {"provider": provider, "title": query_title, "author": query_author,
                     "returned": 0, "accepted": 0, "at": utcnow()}
            try:
                rows = fn(query_title, query_author)
                entry["returned"] = len(rows)
                for row in rows:
                    scored = score_metadata(title, author, row)
                    # Reject different books. A wrong cover is worse than no cover.
                    # Series siblings share long prefixes ("Amelia Bedelia ...").
                    # A raw fuzzy ratio of .80 is usually a different book, so
                    # require a near-exact title (or an accepted subtitle/containment).
                    if scored["titleSim"] < 0.90 or scored["relevance"] < 84:
                        continue
                    item = dict(row)
                    item.update(scored)
                    item["foundWith"] = {"title": query_title, "author": query_author}
                    found.append(item)
                entry["accepted"] = sum(1 for x in found if x.get("foundWith") == {"title": query_title, "author": query_author} and x["provider"] == provider)
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"[:260]
            log.append(entry)
            # A precise query returned usable hits: no need to hammer the source.
            if entry["accepted"] > 0 and tried == 1:
                break
            time.sleep(0.16)
    unique: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in sorted(found, key=lambda x: -x["relevance"]):
        key = (item["provider"], item["externalId"])
        if key in seen:
            continue
        seen.add(key)
        item["relevance"] = round(item["relevance"], 1)
        unique.append(item)
    return unique, log


# ---------------------------------------------------------------------------
# source download & quality measurements
# ---------------------------------------------------------------------------


def _url_allowed(url: str) -> bool:
    try:
        u = urllib.parse.urlparse(str(url))
    except ValueError:
        return False
    if u.scheme != "https" or not u.hostname:
        return False
    host = u.hostname.lower().rstrip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def _download_image(url: str) -> tuple[bytes, str]:
    if not _url_allowed(url):
        raise ValueError("image URL is not from an allowed cover source")
    r = requests.get(url, timeout=35, stream=True, headers={"User-Agent": USER_AGENT})
    try:
        if r.status_code != 200:
            raise ValueError(f"image request returned HTTP {r.status_code}")
        final_url = str(getattr(r, "url", "") or url)
        if not _url_allowed(final_url):
            raise ValueError("image redirect left the allowed cover sources")
        ctype = str(r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and not ctype.startswith("image/"):
            raise ValueError(f"source did not return an image ({ctype})")
        chunks = []
        size = 0
        for chunk in r.iter_content(64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_DOWNLOAD_BYTES:
                raise ValueError("image is larger than 16 MB")
            chunks.append(chunk)
        data = b"".join(chunks)
        if len(data) < 1500:
            raise ValueError("image response was too small")
        return data, ctype
    finally:
        r.close()


def _inspect_image(data: bytes) -> dict:
    with Image.open(io.BytesIO(data)) as check:
        check.verify()
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        fmt = (im.format or "").upper()
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        # Blank / near-uniform placeholder images are frequent in book feeds.
        std = ImageStat.Stat(im.convert("L")).stddev[0]
    if fmt not in {"JPEG", "PNG", "WEBP"}:
        raise ValueError(f"image format {fmt or 'unknown'} cannot be stored")
    if w < 220 or h < 260:
        raise ValueError(f"artwork is too small ({w} × {h})")
    if std < 4.5:
        raise ValueError("artwork is blank or nearly uniform")
    return {"width": w, "height": h, "format": fmt, "stddev": round(std, 2)}


def _print_quality(width: int, height: int) -> float:
    if not width or not height:
        return 0.0
    aspect = width / height
    target = MASTER_W / MASTER_H
    pixels = min(1.0, width / MASTER_W, height / MASTER_H)
    if 0.58 <= aspect <= 0.71:
        layout = 1.0
    elif 0.50 <= aspect <= 0.88:
        layout = 0.86
    else:
        layout = 0.58
    return round(100 * (0.72 * pixels + 0.28 * layout), 1)


def _rank_score(source: dict) -> float:
    relevance = float(source.get("relevance") or 0.0)
    pq = float(source.get("printQuality"))
    return round(0.78 * relevance + 0.22 * pq, 2)


def _download_candidate(candidate: dict) -> tuple[dict | None, str]:
    try:
        data, ctype = _download_image(candidate["imageUrl"])
        meta = _inspect_image(data)
        ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[meta["format"]]
        sid = "s-" + hashlib.sha1((candidate["provider"] + "|" + candidate["externalId"]).encode("utf-8")).hexdigest()[:10]
        result = {
            "id": sid,
            "provider": candidate["provider"],
            "providerLabel": PROVIDER_LABELS.get(candidate["provider"], candidate["provider"]),
            "externalId": candidate["externalId"],
            "title": candidate.get("title") or "",
            "authors": candidate.get("authors") or [],
            "published": candidate.get("published") or "",
            "publisher": candidate.get("publisher") or "",
            "infoUrl": candidate.get("infoUrl") or "",
            "sourceImageUrl": candidate["imageUrl"],
            "retrievedAt": utcnow(),
            "relPath": "sources/" + sid + ext,
            "mime": {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[meta["format"]],
            "width": meta["width"], "height": meta["height"],
            "aspect": round(meta["width"] / meta["height"], 4),
            "sha256": _sha(data),
            "titleSim": candidate.get("titleSim"),
            "authorSim": candidate.get("authorSim"),
            "relevance": candidate.get("relevance"),
            "printQuality": _print_quality(meta["width"], meta["height"]),
            "note": "Downloaded artwork; publisher/author retains all rights. Local personal print reference.",
        }
        result["rankScore"] = _rank_score(result)
        return (result, data, ext), ""
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"[:240]


def collect_project(pid: str, *, refresh: bool = True, per_provider: int = 2, total: int = 8) -> dict:
    """Search (unless cached), download a diverse top set, and score the images."""
    p = _load(pid)
    title, author = p.get("title") or "", p.get("author") or ""
    if refresh or not p.get("searchLog"):
        candidates, log = search_candidates(title, author)
        with _LOCK:
            p = _load(pid)
            p["discovered"] = candidates
            p["searchLog"] = log
            p["searchedAt"] = utcnow()
            _event(p, "searched", found=len(candidates),
                   providers=sorted({c["provider"] for c in candidates}))
            _save(p)
    candidates = list(p.get("discovered") or [])
    existing = p.get("sources") or []
    seen_keys = {(s.get("provider"), s.get("externalId")) for s in existing}
    seen_sha = {s.get("sha256") for s in existing}
    seen_urls = {s.get("sourceImageUrl") for s in existing}
    per_counts: dict[str, int] = {}
    for s in existing:
        per_counts[s.get("provider") or ""] = per_counts.get(s.get("provider") or "", 0) + 1

    selected: list[dict] = []
    new_count = 0
    for cand in sorted(candidates, key=lambda x: -float(x.get("relevance") or 0)):
        prov = cand.get("provider") or ""
        if (prov, cand.get("externalId")) in seen_keys or cand.get("imageUrl") in seen_urls:
            continue
        if per_counts.get(prov, 0) >= max(0, int(per_provider)):
            continue
        if len(existing) + new_count >= max(0, int(total)):
            break
        selected.append(cand)
        per_counts[prov] = per_counts.get(prov, 0) + 1
        new_count += 1
        seen_urls.add(cand.get("imageUrl"))

    errors: list[str] = []
    added: list[dict] = []
    for candidate in selected:
        outcome, error = _download_candidate(candidate)
        if error:
            errors.append(f"{PROVIDER_LABELS.get(candidate.get('provider'), candidate.get('provider'))}: {candidate.get('title', '')[:52]} — {error}")
            continue
        result, data, ext = outcome
        if result["sha256"] in seen_sha:
            continue
        dest = _pdir(pid) / result["relPath"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and _file_sha(dest) != result["sha256"]:
            errors.append("Refusing to overwrite a different immutable source file: " + dest.name)
            continue
        if not dest.exists():
            dest.write_bytes(data)
        added.append(result)
        seen_sha.add(result["sha256"])
        seen_keys.add((result["provider"], result["externalId"]))

    with _LOCK:
        p = _load(pid)
        p.setdefault("sources", []).extend(added)
        p["sources"].sort(key=lambda s: -float(s.get("rankScore") or 0))
        p["lastRun"] = {
            "at": utcnow(), "refresh": bool(refresh), "found": len(candidates),
            "newSources": len(added), "errors": errors[:12],
            "searchErrors": [x.get("error") for x in p.get("searchLog") or [] if x.get("error")][:8],
        }
        if added:
            _event(p, "sources-downloaded", count=len(added),
                   providers=sorted({a["provider"] for a in added}))
        elif errors:
            _event(p, "source-download-failed", errors=errors[:4])
        _save(p)
    return project_view(_load(pid))


# ---------------------------------------------------------------------------
# rendering — exact portrait print masters + designed ambient wrap
# ---------------------------------------------------------------------------


def _font_paths() -> dict[str, list[str]]:
    windir = Path(os.environ.get("WINDIR") or r"C:\Windows")
    return {
        "title": [str(windir / "Fonts" / n) for n in ("georgiab.ttf", "georgia.ttf", "seguibl.ttf")] +
                 ["/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                  "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"],
        "body": [str(windir / "Fonts" / n) for n in ("georgia.ttf", "segoeui.ttf")] +
                ["/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"],
    }


def _font(kind: str, size: int):
    for candidate in _font_paths()[kind]:
        try:
            return ImageFont.truetype(candidate, max(8, int(size)))
        except Exception:
            continue
    return ImageFont.load_default()


def _asset_path(project_dir: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not ASSET_REL.match(relative):
        raise CoverLabError("Invalid Cover Art Lab asset.", 404)
    return project_dir / relative


def _open_asset(project_dir: Path, relative: str) -> Image.Image:
    path = _asset_path(project_dir, relative)
    if not path.is_file():
        raise CoverLabError("The source artwork is missing from disk: " + relative, 404)
    with Image.open(path) as im:
        im.load()
        return ImageOps.exif_transpose(im).convert("RGB")


def _fit_cover(im: Image.Image, width: int = MASTER_W, height: int = MASTER_H, focus=(0.5, 0.5)) -> Image.Image:
    sw, sh = im.size
    scale = max(width / sw, height / sh)
    nw, nh = max(width, int(math.ceil(sw * scale))), max(height, int(math.ceil(sh * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x = int(round((nw - width) * min(1.0, max(0.0, focus[0]))))
    y = int(round((nh - height) * min(1.0, max(0.0, focus[1]))))
    return resized.crop((x, y, x + width, y + height))


def _fit_contain(im: Image.Image, width: int, height: int) -> Image.Image:
    sw, sh = im.size
    scale = min(width / sw, height / sh)
    nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    return im.resize((nw, nh), Image.Resampling.LANCZOS)


def _sharpen_resize(im: Image.Image) -> Image.Image:
    return im.filter(ImageFilter.UnsharpMask(radius=1.15, percent=65, threshold=3))


def _sharpness(im: Image.Image) -> float:
    edges = im.convert("L").filter(ImageFilter.FIND_EDGES)
    return round(float(ImageStat.Stat(edges).var[0]), 1)


def _save_master(im: Image.Image, path: Path) -> None:
    if im.mode != "RGB":
        im = im.convert("RGB")
    if im.size != (MASTER_W, MASTER_H):
        raise CoverLabError("Refusing to save a cover master with the wrong dimensions.", 500)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{secrets.token_hex(3)}.tmp")
    im.save(tmp, "JPEG", quality=93, subsampling=0, optimize=True)
    os.replace(tmp, path)


def _cover_fit_fraction(aspect: float) -> float:
    """Fraction of the source dimension that a centre-fill crop discards."""
    target = MASTER_W / MASTER_H
    return max(0.0, 1.0 - min(aspect, target) / max(aspect, target))


def _portrait_art(im: Image.Image) -> Image.Image:
    # Keep the middle of the illustration. Title/author are already typeset
    # on genuine published covers, so nothing is redrawn or regenerated here.
    out = _fit_cover(im, MASTER_W, MASTER_H, (0.5, 0.5))
    return _sharpen_resize(out) if min(im.size) < MASTER_H else out


def _draw_tracked(draw: ImageDraw.ImageDraw, xy, text: str, font, fill, tracking: float = 0.0, anchor=None) -> float:
    """Draw text with optional tracking; return its rendered width."""
    if not tracking:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor or "la")
        try:
            return float(draw.textlength(text, font=font))
        except Exception:
            return float(font.getlength(text))
    x, y = xy
    total = 0.0
    widths = []
    for ch in text:
        w = float(draw.textlength(ch, font=font))
        widths.append(w)
        total += w
    total += tracking * max(0, len(text) - 1)
    start_x = x - total / 2 if str(anchor).startswith("m") else x
    for ch, w in zip(text, widths):
        draw.text((start_x, y), ch, font=font, fill=fill, anchor="la")
        start_x += w + tracking
    return total


def _wrap_for_font(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = str(text or "").split()
    if not words:
        return []
    lines: list[str] = []
    line = ""
    for word in words:
        trial = (line + " " + word).strip()
        if draw.textlength(trial, font=font) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _draw_cover_type(im: Image.Image, title: str, author: str, *, from_top=True, color=(255, 248, 235)) -> Image.Image:
    """Set title/author with Pillow on the non-critical top/bottom bands."""
    title = _clean_text(title, 180)
    author = _clean_text(author, 140)
    if author.casefold() in {"various", "unknown"}:
        author = ""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    maxw = MASTER_W - 104
    # A gentle light-field fade at the top makes cream lettering legible over
    # both pale sky and dark blurred backdrops. It never covers the artwork.
    for y in range(0, 285):
        a = int(158 * (1 - y / 285) ** 1.55)
        draw.line([(0, y), (MASTER_W, y)], fill=(17, 21, 31, a))
    # Title: choose a serif size that fits in at most three lines.
    chosen = None
    for size in (88, 80, 72, 64, 56, 48, 42, 36):
        font = _font("title", size)
        lines = _wrap_for_font(draw, title, font, maxw)
        if len(lines) <= 3 or size == 36:
            chosen = (font, lines, size)
            break
    font, lines, size = chosen
    leading = int(size * 1.05)
    y = 66
    for line in lines[:3]:
        # Soft shadow, then the actual cream lettering.
        w = float(draw.textlength(line, font=font))
        x = (MASTER_W - w) / 2
        draw.text((x + 2, y + 4), line, font=font, fill=(0, 0, 0, 145))
        draw.text((x, y), line, font=font, fill=color + (255,))
        y += leading
    y += 13
    # Small ornamental rule under the title.
    draw.rounded_rectangle((MASTER_W / 2 - 30, y, MASTER_W / 2 + 30, y + 3), radius=2, fill=(255, 197, 103, 235))
    y += 18
    if author:
        af = _font("body", 27)
        a_text = " ".join(author.split())
        # Move to a smaller size if the name will not fit.
        while draw.textlength(a_text, font=af) > maxw and af.size > 17:
            af = _font("body", af.size - 1)
        w = float(draw.textlength(a_text, font=af))
        draw.text(((MASTER_W - w) / 2 + 1, y + 2), a_text, font=af, fill=(0, 0, 0, 125))
        draw.text(((MASTER_W - w) / 2, y), a_text, font=af, fill=color + (235,))
    return Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")


def _ambient_art(im: Image.Image, *, title: str = "", author: str = "", set_type: bool = False) -> Image.Image:
    """Keep a whole square-ish illustration intact over a soft, colour-matched wrap.

    This is a designed treatment for art with no genuine portrait edition. The
    original illustration is not cropped, stretched, or sent through a model.
    """
    src = im.convert("RGB")
    # Blurred field built from the art's own colours, softened and darkened so
    # the real illustration remains the focal point.
    bg = _fit_cover(src, MASTER_W, MASTER_H, (0.5, 0.46)).filter(ImageFilter.GaussianBlur(33))
    bg = ImageEnhance.Brightness(bg).enhance(0.69)
    bg = ImageEnhance.Color(bg).enhance(0.88)
    grad = Image.new("RGBA", (MASTER_W, MASTER_H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(0, 320):
        gd.line([(0, y), (MASTER_W, y)], fill=(12, 16, 25, int(125 * (1 - y / 320) ** 1.6)))
    for y in range(MASTER_H - 280, MASTER_H):
        a = int(125 * ((y - (MASTER_H - 280)) / 280) ** 1.55)
        gd.line([(0, y), (MASTER_W, y)], fill=(12, 16, 25, a))
    result = Image.alpha_composite(bg.convert("RGBA"), grad).convert("RGB")

    aspect = src.width / src.height
    # Use nearly the full width; portrait artworks only go in the ambient
    # treatment when they are square-ish, so no tall art is over-shrunk here.
    panel_w = MASTER_W - 24 if aspect < 0.83 else MASTER_W
    panel_h = int(round(panel_w / aspect))
    max_h = int(MASTER_H * 0.70)
    if panel_h > max_h:
        panel_h = max_h
        panel_w = int(round(panel_h * aspect))
    panel = _fit_contain(src, panel_w, panel_h)
    panel = _sharpen_resize(panel)
    x0 = (MASTER_W - panel_w) // 2
    y0 = int((MASTER_H - panel_h) * 0.47)

    # Feather only the top and bottom of the panel into the soft field. This
    # looks like one continuous cover rather than a sticker on a blurred fill.
    mask = Image.new("L", (panel_w, panel_h), 255)
    md = ImageDraw.Draw(mask)
    feather = min(42, max(12, panel_h // 12))
    for i in range(feather):
        opacity = int(255 * (i / feather) ** 1.35)
        md.line([(0, i), (panel_w, i)], fill=opacity)
        md.line([(0, panel_h - 1 - i), (panel_w, panel_h - 1 - i)], fill=opacity)
    result.paste(panel, (x0, y0), mask)
    # A whisper of shade under the panel gives it separation from the field.
    return result


def _master_warnings(kind: str, src: dict, *, crop_loss: float = 0.0) -> list[str]:
    out: list[str] = []
    w, h = int(src.get("width") or 0), int(src.get("height") or 0)
    if w and h and min(w / MASTER_W, h / MASTER_H) < 0.82:
        out.append(f"Limited source: {w} × {h} px was enlarged for the 720 × 1141 print master; it may look softer at card size.")
    if kind == "portrait" and crop_loss > 0.115:
        out.append(f"Heavy centre crop: fitting the {w} × {h} source discards about {round(crop_loss * 100)}% of one dimension. Inspect title, characters and edges.")
    if kind == "ambient":
        out.append("Designed ambient wrap: keeps the whole square-ish artwork; this is not a published portrait cover.")
    if src.get("provider") in PROVIDERS:
        out.append("Metadata matched automatically; printed title/author/edition have not been OCR-verified.")
    return out


def _source_by_id(p: dict, sid: str) -> dict:
    for s in p.get("sources") or []:
        if s.get("id") == sid:
            return s
    raise CoverLabError("That source artwork is no longer attached to this project.", 404)


def _render_one(pid: str, p: dict, source: dict, kind: str) -> dict:
    pdir = _pdir(pid)
    key = f"{RECIPE_VERSION}|{source['id']}|{kind}"
    tid = "t-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    rel = f"treatments/{tid}.jpg"
    src_im = _open_asset(pdir, source["relPath"])
    w, h = src_im.size
    aspect = w / h
    if kind == "portrait":
        out = _portrait_art(src_im)
        crop_loss = _cover_fit_fraction(aspect)
        label = "Published portrait" if crop_loss <= 0.115 else "Centre-cropped portrait"
        if crop_loss <= 0.115:
            summary = "Real cover artwork fills the card, with only a small trim to the CR80 ratio."
        else:
            summary = "Portrait print master made by a centre crop; compare the title, characters and edges carefully."
        warnings = _master_warnings(kind, source, crop_loss=crop_loss)
    elif kind == "ambient":
        out = _ambient_art(src_im)
        crop_loss = 0.0
        label = "Ambient artwork wrap"
        summary = "The complete square-ish artwork stays sharp and intact over a soft field made from its own colours."
        warnings = _master_warnings(kind, source)
    else:
        raise CoverLabError("Unknown treatment kind: " + str(kind), 400)
    dest = pdir / rel
    _save_master(out, dest)
    now = utcnow()
    return {
        "id": tid, "kind": kind, "kindLabel": label, "recipe": RECIPE_VERSION,
        "sourceId": source["id"], "sourceProvider": source.get("provider") or "",
        "sourceProviderLabel": source.get("providerLabel") or "",
        "sourceTitle": source.get("title") or "",
        "sourceWidth": w, "sourceHeight": h,
        "width": MASTER_W, "height": MASTER_H,
        "relPath": rel, "mime": "image/jpeg", "bytes": dest.stat().st_size,
        "sha256": _file_sha(dest), "createdAt": now,
        "relevance": source.get("relevance"), "printQuality": source.get("printQuality"),
        "rankScore": source.get("rankScore"),
        "cropLoss": round(crop_loss, 4), "upscaled": bool(min(w / MASTER_W, h / MASTER_H) < 0.995),
        "sharpness": _sharpness(out), "summary": summary, "warnings": warnings,
        "provenanceUrl": source.get("infoUrl") or "", "sourceUrl": source.get("sourceImageUrl") or "",
        "generator": "coverlab-deterministic",
        "titleOverlay": False,
        "note": "Print master for personal use. Underlying artwork remains the right of its creator/publisher.",
    }


def build_treatments(pid: str, *, force: bool = False, max_ambient: int = 3) -> dict:
    """Render portrait candidates from gathered and already-downloaded artwork."""
    with _LOCK:
        p = _load(pid)
        sources = list(p.get("sources") or [])
    if not sources:
        raise CoverLabError("No usable artwork has been gathered yet. Gather candidates first.", 409)
    sources.sort(key=lambda s: -float(s.get("rankScore") or 0))
    pdir = _pdir(pid)
    existing = {t["id"]: t for t in p.get("treatments") or []}
    made: list[dict] = []
    errors: list[str] = []
    ambient_count = 0
    for index, source in enumerate(sources[:6]):
        aspect = float(source.get("aspect") or (source.get("width", 1) / max(1, source.get("height", 1))))
        jobs = []
        # Published portrait fills first. Square art technically can be centre
        # cropped too, but its heavy loss warning keeps that an informed choice.
        if aspect >= 0.55:
            jobs.append("portrait")
        # Square and landscape illustrations are the ambient-wrap cases.
        # A genuine portrait cover does not need an inset field behind it.
        if 0.82 <= aspect <= 1.40 and ambient_count < max_ambient:
            jobs.append("ambient")
            ambient_count += 1
        for kind in jobs:
            key = f"{RECIPE_VERSION}|{source['id']}|{kind}"
            tid = "t-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
            if tid in existing and not force and (pdir / existing[tid].get("relPath", "")).is_file():
                continue
            try:
                treatment = _render_one(pid, p, source, kind)
                made.append(treatment)
                existing[tid] = treatment
            except Exception as exc:
                errors.append(f"{source.get('id')} / {kind}: {type(exc).__name__}: {exc}")
    with _LOCK:
        p = _load(pid)
        # Keep rejection/choice flags from review while replacing rendered facts.
        old = {t["id"]: t for t in p.get("treatments") or []}
        merged = []
        for item in made:
            prev = old.get(item["id"]) or {}
            if prev.get("rejected"):
                item["rejected"] = True
            merged.append(item)
        made_ids = {t["id"] for t in merged}
        for tid, old_t in old.items():
            if tid not in made_ids and (pdir / old_t.get("relPath", "")).is_file():
                merged.append(old_t)
        merged.sort(key=lambda t: (-float(t.get("rankScore") or 0), 0 if t.get("kind") == "portrait" else 1, t.get("kindLabel") or ""))
        if p.get("chosenTreatmentId") not in {t["id"] for t in merged}:
            p["chosenTreatmentId"] = ""
        p["treatments"] = merged
        p["lastBuild"] = {"at": utcnow(), "rendered": len(made), "errors": errors[:10]}
        _event(p, "treatments-built", rendered=len(made), errors=len(errors))
        _save(p)
    return project_view(_load(pid))


def choose_treatment(pid: str, tid: str) -> dict:
    with _LOCK:
        p = _load(pid)
        target = next((t for t in p.get("treatments") or [] if t.get("id") == tid), None)
        if not target:
            raise CoverLabError("That portrait candidate no longer exists.", 404)
        if target.get("rejected"):
            raise CoverLabError("Restore a rejected candidate before choosing it.", 409)
        p["chosenTreatmentId"] = tid
        p["chosenAt"] = utcnow()
        _event(p, "chosen", treatmentId=tid, treatmentKind=target.get("kind"), sourceId=target.get("sourceId"))
        _save(p)
    return project_view(_load(pid))


def reject_treatment(pid: str, tid: str, rejected: bool = True) -> dict:
    with _LOCK:
        p = _load(pid)
        target = next((t for t in p.get("treatments") or [] if t.get("id") == tid), None)
        if not target:
            raise CoverLabError("That portrait candidate no longer exists.", 404)
        target["rejected"] = bool(rejected)
        if rejected and p.get("chosenTreatmentId") == tid:
            p["chosenTreatmentId"] = ""
        _event(p, "rejected" if rejected else "restored", treatmentId=tid)
        _save(p)
    return project_view(_load(pid))


def add_generated_original(pid: str, generated_path: Path, *, prompt: str, engine: str,
                           label: str = "Local original illustration", seed: int | None = None,
                           notes: str = "") -> dict:
    """Store a Qwen/H3 original illustration as an honest, labelled treatment.

    The model supplies illustration only. The title and author are typeset by
    Pillow on the non-critical top band; no model-rendered lettering is relied on.
    """
    p = _load(pid)
    with Image.open(generated_path) as raw:
        raw.load()
        art = ImageOps.exif_transpose(raw).convert("RGB")
    # Local icon models return square work. Enlarge with Lanczos only as a
    # background source; the sharp type is drawn natively at print resolution.
    if max(art.size) < 720:
        art = art.resize((round(art.width * 720 / max(art.size)), round(art.height * 720 / max(art.size))), Image.Resampling.LANCZOS)
    composed = _ambient_art(art, set_type=False)
    composed = _draw_cover_type(composed, p.get("title") or "", p.get("author") or "")
    key = f"original|{engine}|{seed}|{_sha(prompt.encode('utf-8'))[:10]}|{RECIPE_VERSION}"
    tid = "t-orig-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    rel = f"treatments/{tid}.jpg"
    dest = _pdir(pid) / rel
    # Keep raw generated art beside the lab project for honest re-review.
    raw_rel = f"treatments/{tid}-raw.png"
    raw_dest = _pdir(pid) / raw_rel
    if not raw_dest.exists():
        art.save(raw_dest, "PNG")
    _save_master(composed, dest)
    now = utcnow()
    treatment = {
        "id": tid, "kind": "original", "kindLabel": label, "recipe": RECIPE_VERSION,
        "sourceId": "", "sourceProvider": "local-model", "sourceProviderLabel": engine,
        "sourceTitle": "Generated illustration", "sourceWidth": art.width, "sourceHeight": art.height,
        "width": MASTER_W, "height": MASTER_H, "relPath": rel, "rawRelPath": raw_rel,
        "mime": "image/jpeg", "bytes": dest.stat().st_size, "sha256": _file_sha(dest),
        "createdAt": now, "cropLoss": 0.0, "upscaled": art.width < MASTER_W,
        "sharpness": _sharpness(composed),
        "summary": "A new illustration generated by the local model, with crisp Pillow-typeset title and author.",
        "warnings": [
            "Original generated illustration — not a published cover or a faithful scan.",
            "Check character anatomy, spelling and whether this art suits the story before printing.",
            "Typography is deterministic Pillow layout; title and author should be proofread at card size.",
        ],
        "prompt": prompt, "seed": seed, "generator": engine, "titleOverlay": True,
        "note": "Generated locally for this personal card project. No publisher endorsement implied.",
    }
    with _LOCK:
        p = _load(pid)
        p.setdefault("treatments", [])
        idx = next((i for i, t in enumerate(p["treatments"]) if t.get("id") == tid), None)
        if idx is None:
            # Originals go after retrieved-cover treatments unless chosen.
            p["treatments"].append(treatment)
        else:
            treatment["rejected"] = bool(p["treatments"][idx].get("rejected"))
            p["treatments"][idx] = treatment
        p.setdefault("generationRuns", []).append({
            "at": now, "engine": engine, "treatmentId": tid, "prompt": prompt,
            "seed": seed, "notes": notes, "rawRelPath": raw_rel,
        })
        _event(p, "original-generated", treatmentId=tid, engine=engine)
        _save(p)
    return project_view(_load(pid))


# ---------------------------------------------------------------------------
# views / assets / export
# ---------------------------------------------------------------------------


def _state(p: dict) -> str:
    chosen = p.get("chosenTreatmentId")
    tids = {t.get("id") for t in p.get("treatments") or [] if not t.get("rejected")}
    if chosen and chosen in tids:
        return "chosen"
    if tids:
        return "ready"
    if p.get("lastRun") or p.get("searchLog"):
        return "needs-original"
    return "new"


def _asset_url(pid: str, rel: str, stamp: str = "") -> str:
    url = f"/api/coverlab/projects/{urllib.parse.quote(pid)}/assets/{rel}"
    return url + (("?v=" + urllib.parse.quote(str(stamp))) if stamp else "")


def project_view(p: dict) -> dict:
    pid = p["id"]
    pdir = _pdir(pid)
    out = dict(p)
    out.pop("discovered", None)
    out["discoveredCount"] = len(p.get("discovered") or [])
    state = _state(p)
    out["state"] = state
    out["stateLabel"] = STATE_LABELS[state]
    sources = []
    for s in p.get("sources") or []:
        row = dict(s)
        row["url"] = _asset_url(pid, s["relPath"], s.get("sha256", "")[:12])
        sources.append(row)
    out["sources"] = sources
    treatments = []
    for t in p.get("treatments") or []:
        row = dict(t)
        row["url"] = _asset_url(pid, t["relPath"], t.get("createdAt", "") or str(t.get("seed", "")))
        row["chosen"] = t.get("id") == p.get("chosenTreatmentId")
        treatments.append(row)
    out["treatments"] = treatments
    chosen = next((t for t in treatments if t.get("chosen")), None)
    out["chosen"] = chosen
    baseline = _read_json(pdir / "baseline.json", None)
    if isinstance(baseline, dict) and (pdir / "baseline.jpg").is_file():
        b = dict(baseline)
        b["url"] = _asset_url(pid, "baseline.jpg", str(b.get("sha256") or "")[:12])
        out["baseline"] = b
    out["counts"] = {
        "sources": len(sources), "treatments": len(treatments),
        "available": sum(1 for t in treatments if not t.get("rejected")),
        "rejected": sum(1 for t in treatments if t.get("rejected")),
        "providers": len({s.get("provider") for s in sources}),
    }
    return out


def _summary(p: dict) -> dict:
    view = project_view(p)
    hero = view.get("chosen") or next((t for t in view["treatments"] if not t.get("rejected")), None)
    if hero:
        hero_url = hero["url"]
        hero_kind = "treatment"
        hero_label = hero.get("kindLabel") or ""
    elif view["sources"]:
        hero_url = view["sources"][0]["url"]
        hero_kind = "source"
        hero_label = "Raw source artwork"
    elif view.get("baseline"):
        hero_url = view["baseline"]["url"]
        hero_kind = "baseline"
        hero_label = "Previous master"
    else:
        hero_url, hero_kind, hero_label = "", "", ""
    return {
        "id": view["id"], "title": view["title"], "author": view.get("author") or "",
        "cardId": view.get("cardId") or "", "note": view.get("note") or "",
        "pilot": bool(view.get("pilot")), "pilotGroup": view.get("pilotGroup") or "",
        "order": view.get("order"), "state": view["state"], "stateLabel": view["stateLabel"],
        "heroUrl": hero_url, "heroKind": hero_kind, "heroLabel": hero_label,
        "counts": view["counts"], "chosen": view.get("chosen"),
        "baseline": view.get("baseline"), "updatedAt": view.get("updatedAt"),
        "searchedAt": view.get("searchedAt"), "lastRun": view.get("lastRun"),
        "topTreatment": next((t for t in view["treatments"] if not t.get("rejected")), None),
    }


def list_projects() -> list[dict]:
    rows = []
    root = _projects_dir()
    if root.is_dir():
        for dirname in root.iterdir():
            if not dirname.is_dir() or not SAFE_ID.match(dirname.name):
                continue
            p = _read_json(dirname / "project.json")
            if isinstance(p, dict) and p.get("id") == dirname.name:
                rows.append(_summary(p))
    rows.sort(key=lambda r: (0 if r.get("pilot") else 1, r.get("order") if r.get("order") is not None else 10**9, r.get("title") or ""))
    return rows


def overview() -> dict:
    projects = list_projects()
    counts = {k: 0 for k in STATE_LABELS}
    for p in projects:
        counts[p["state"]] = counts.get(p["state"], 0) + 1
    return {
        "ok": True, "projects": projects, "states": STATE_LABELS,
        "stats": {
            "projects": len(projects), "ready": counts.get("ready", 0),
            "chosen": counts.get("chosen", 0), "needsOriginal": counts.get("needs-original", 0),
            "sources": sum(p["counts"]["sources"] for p in projects),
            "treatments": sum(p["counts"]["treatments"] for p in projects),
        },
        "master": {"width": MASTER_W, "height": MASTER_H, "label": MASTER_LABEL,
                   "cardMm": [53.98, 85.60]},
        "providers": [{"id": k, "label": PROVIDER_LABELS[k]} for k in PROVIDERS],
        "recipe": RECIPE_VERSION,
        "privacy": "Candidates are fetched from public book catalogues. Accounts, library loans and Yoto credentials are never used. No card is changed or uploaded by this lab.",
    }


def asset_path(pid: str, relative: str) -> tuple[Path, str]:
    path = _asset_path(_pdir(pid), relative)
    if not path.is_file():
        raise CoverLabError("That Cover Art Lab image does not exist.", 404)
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".webp": "image/webp"}.get(path.suffix.lower(), "application/octet-stream")
    return path.resolve(), mime


def export_chosen(project_ids=None) -> dict:
    """Zip the chosen portrait masters (or top available candidate) for review."""
    wanted = set(project_ids or [])
    selected = []
    for row in list_projects():
        if wanted and row["id"] not in wanted:
            continue
        p = _load(row["id"])
        chosen = next((t for t in p.get("treatments") or [] if t.get("id") == p.get("chosenTreatmentId")), None)
        if not chosen:
            continue
        path = _pdir(row["id"]) / chosen["relPath"]
        if path.is_file():
            selected.append((row, chosen, path))
    if not selected:
        raise CoverLabError("Choose at least one treatment before exporting.", 409)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = data_root() / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"coverlab-chosen-{stamp}.zip"
    manifest = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zb:
        for row, chosen, path in selected:
            safe = re.sub(r"[^A-Za-z0-9]+", "-", row.get("title") or "cover").strip("-")[:48] or "cover"
            arc = f"masters/{safe}__{row['id']}.jpg"
            zb.write(path, arc)
            manifest.append({"projectId": row["id"], "title": row.get("title"), "author": row.get("author"),
                             "file": arc, "treatmentId": chosen["id"], "kind": chosen.get("kind"),
                             "provider": chosen.get("sourceProvider"), "provenanceUrl": chosen.get("provenanceUrl") or "",
                             "warnings": chosen.get("warnings") or [], "width": MASTER_W, "height": MASTER_H})
        zb.writestr("manifest.json", json.dumps({"generatedAt": utcnow(), "master": "720 x 1141 RGB JPEG",
                                                   "chosenByUser": True, "items": manifest}, ensure_ascii=False, indent=2))
        zb.writestr("READ-ME.txt", "\n".join([
            "Michael Yoto Maker — Cover Art Lab chosen portrait masters", "",
            "Each JPEG is 720 x 1141 px, RGB, made for a CR80 / Yoto-sized portrait sticker.",
            "These files have not been uploaded to Yoto and have not changed the Cover Atlas.", "",
            "The choice of each treatment was made in the lab. Titles were not automatically verified by OCR.",
            "Check the warnings in manifest.json before printing. Publisher/illustrator rights remain with them.",
        ]))
    return {"__file__": zip_path, "mime": "application/zip"}


# ---------------------------------------------------------------------------
# HTTP-agnostic dispatch
# ---------------------------------------------------------------------------


def dispatch(method: str, path: str, query: dict | None = None, body: Any = None) -> dict:
    method = str(method or "GET").upper()
    body = body if isinstance(body, dict) else {}
    path = str(path or "")
    if path in ("/api/coverlab", "/api/coverlab/") and method == "GET":
        return overview()
    if path == "/api/coverlab/projects" and method == "GET":
        return {"ok": True, "projects": list_projects()}
    if path == "/api/coverlab/projects" and method == "POST":
        return {"ok": True, "project": create_project(body)}
    if path == "/api/coverlab/export" and method == "GET":
        return export_chosen()
    m = re.match(r"^/api/coverlab/projects/([^/]+)/assets/(.+)$", path)
    if m and method == "GET":
        target, mime = asset_path(urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)))
        return {"__file__": target, "mime": mime}
    m = re.match(r"^/api/coverlab/projects/([^/]+)$", path)
    if m:
        pid = urllib.parse.unquote(m.group(1))
        if method == "GET":
            return {"ok": True, "project": project_view(_load(pid))}
        if method in ("PATCH", "POST"):
            return {"ok": True, "project": update_project(pid, body)}
    m = re.match(r"^/api/coverlab/projects/([^/]+)/collect$", path)
    if m and method == "POST":
        pid = urllib.parse.unquote(m.group(1))
        try:
            per_provider = max(1, min(3, int(body.get("perProvider") or 2)))
            total = max(1, min(12, int(body.get("total") or 8)))
        except (TypeError, ValueError):
            raise CoverLabError("Download limits must be whole numbers.", 400)
        return {"ok": True, "project": collect_project(pid, refresh=body.get("refresh", True) is not False,
                                                        per_provider=per_provider, total=total)}
    m = re.match(r"^/api/coverlab/projects/([^/]+)/build$", path)
    if m and method == "POST":
        pid = urllib.parse.unquote(m.group(1))
        return {"ok": True, "project": build_treatments(pid, force=body.get("force") is True)}
    m = re.match(r"^/api/coverlab/projects/([^/]+)/choose$", path)
    if m and method == "POST":
        pid = urllib.parse.unquote(m.group(1))
        return {"ok": True, "project": choose_treatment(pid, str(body.get("treatmentId") or ""))}
    m = re.match(r"^/api/coverlab/projects/([^/]+)/treatments/([^/]+)/reject$", path)
    if m and method == "POST":
        return {"ok": True, "project": reject_treatment(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)),
            bool(body.get("rejected", True)))}
    raise CoverLabError("Not found", 404)
