"""Where audio and library availability come from.

Nine providers:

* LibriVox  — public-domain audiobook catalogue, files hosted on archive.org.
* Internet Archive — everything else that is downloadable (radio, donations,
  mirrored LibriVox, podcast archives).
* YouTube — searched and downloaded through yt-dlp. The one source that is
  not a book: short stories, read-alongs and single chapters live here, and
  they are usually wanted *together* on one card (see jobs.create_compile).
* AudioBookBay — BitTorrent releases. The post page carries an info-hash;
  the magnet is assembled locally and a debrid account (TorBox/Premiumize)
  turns it into downloadable audio files.
* MyAnonamouse — another torrent catalogue, login-gated, resolved through the
  same debrid layer. Degrades to "not configured" until credentials exist.
* Stremio — film/TV catalogs (Cinemeta) through the installed stream addons;
  the chosen release's video file is downloaded via debrid and its audio
  track is extracted for the card.
* Epic! — kids' subscription library, login-gated: audiobooks (HLS chapters)
  and Read to Me picture books (page clips joined into one track).
* OverDrive / Libby — account-backed catalog search + borrow/return, and
  MP3 downloads through the library website's own OverDrive Listen player
  (see service/libby.py). The private Libby fulfillment route is never used.
* Hoopla — *availability only*. Their search page is rendered in a throwaway
  headless Chrome and read as HTML, because they publish no search API; still
  results and a deep link, never a file.

Everything here is read-only and rate-limit polite.
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from . import abb as abb_client
from . import config, debrid, mam as mam_client, youtube as youtube_client
from . import epic as epic_client
from . import libby as libby_client
from . import spotify as spotify_client
from . import stremio_source
from .search_utils import (
    author_matches,
    author_relevance,
    contains_all_words,
    normalize_search_field,
)
from .util import (
    HTTPError,
    build_query,
    fetch_json,
    parse_duration,
    user_agent,
)

_URL_IN_ERROR = re.compile(r"\s*(?:for\s+)?https?://\S+")


def _error_line(label: str, exc: BaseException) -> str:
    """One panel line for a source that failed: its label and the reason.

    The URL is dropped — it is long, never actionable, and it was most of
    what made a one-source hiccup read as a scary red wall of text."""
    text = " ".join(str(exc).split())
    text = _URL_IN_ERROR.sub("", text).strip(" .:-\u2014")
    return "%s: %s" % (label, text or "did not respond")


LIBRIVOX_FEED = "https://librivox.org/api/feed/audiobooks/"
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_META = "https://archive.org/metadata/"
ARCHIVE_DL = "https://archive.org/download/"
ARCHIVE_DETAILS = "https://archive.org/details/"
OPENLIBRARY_SEARCH = "https://openlibrary.org/search.json"

# Collection hints that keep archive.org search on actual audiobooks.
AUDIO_COLLECTIONS = (
    "librivoxaudio",
    "audio_bookspoetry",
    "audio_books",
    "oldtimeradio",
    "audio_religion",
    "audio",
)

_QUALITY_SUFFIX = re.compile(r"(?:[_\-\s]+(?:\d{2,3}\s*k(?:bps)?|\d{2,3}\s*kb|vbr|mp3))$", re.I)
_AUDIO_EXT = re.compile(r"\.(mp3|m4a|m4b|ogg|flac|wav|aac)$", re.I)
_TAG_STRIP = re.compile(r"<[^>]+>")


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value if v)
    text = html.unescape(_TAG_STRIP.sub(" ", str(value)))
    return re.sub(r"\s+", " ", text).strip()


def _first(value, default=""):
    if isinstance(value, list):
        return value[0] if value else default
    return value if value is not None else default


def _natural_key(text: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text or "")]


def _clean_year(value) -> str:
    text = str(value or "").strip()
    if not text or text in ("0", "None", "null"):
        return ""
    match = re.search(r"(1[5-9]\d{2}|20\d{2})", text)
    return match.group(1) if match else ""


def chapter_base(name: str) -> str:
    """Strip extension and quality markers so duplicate encodes collapse.

    archive.org lists every chapter several times: `foo_01.mp3`,
    `foo_01_128kb.mp3`, `foo_01_64kb.mp3`, sometimes `_64kbps`. They are the
    same recording at different bitrates.
    """
    stem = _AUDIO_EXT.sub("", str(name or ""))
    previous = None
    while previous != stem:
        previous = stem
        stem = _QUALITY_SUFFIX.sub("", stem)
    return stem.strip().lower()


def _quality_score(file_info: dict) -> int:
    fmt = str(file_info.get("format") or "").lower()
    name = str(file_info.get("name") or "").lower()
    if "128kbps" in fmt or "128k" in name or "_128kb" in name:
        return 4
    if "vbr" in fmt:
        return 3
    if "64kbps" in fmt or "64k" in name or "_64kb" in name:
        return 1
    return 2


def _is_audio(file_info: dict) -> bool:
    name = str(file_info.get("name") or "")
    fmt = str(file_info.get("format") or "").lower()
    if not name.lower().endswith((".mp3", ".m4a", ".m4b")):
        return False
    # Skip the derived "Spectrogram"/"PNG" style derivatives and 0-byte stubs.
    if fmt in ("metadata", "item tile", "spectrogram", "png"):
        return False
    try:
        return int(file_info.get("size") or 0) > 20_000
    except (TypeError, ValueError):
        return True


def _chapter_title(file_info: dict, fallback: str) -> str:
    raw = _clean_text(file_info.get("title") or "")
    if raw:
        # "01 - The River Bank" / "00-Intro" / "1. Chapter One"
        raw = re.sub(r"^\s*\d{1,3}\s*[-–—.:)]+\s*", "", raw).strip()
        if raw:
            return raw
    return fallback


# --------------------------------------------------------------------------
# LibriVox
# --------------------------------------------------------------------------

def _author_name(entry: dict) -> str:
    first = _clean_text(entry.get("first_name"))
    last = _clean_text(entry.get("last_name"))
    if first or last:
        return f"{first} {last}".strip()
    return _clean_text(entry.get("name"))


def _librivox_book_from_record(book: dict) -> dict:
    book_id = str(book.get("id") or "")
    sections = book.get("sections") or []
    author = ", ".join(filter(None, (_author_name(a) for a in (book.get("authors") or []))))
    return {
        "id": f"librivox:{book_id}",
        "source": "librivox",
        "sourceId": book_id,
        "title": _clean_text(book.get("title")),
        "author": author or "Unknown",
        "narrator": ", ".join(
            r.get("display_name", "")
            for s in sections
            for r in (s.get("readers") or [])
        )[:200].strip(", ") or "",
        "duration": float(book.get("totaltimesecs") or 0) or parse_duration(book.get("totaltime")),
        "chapters": len(sections),
        "language": _clean_text(_first(book.get("language"))),
        "year": _clean_year(book.get("copyright_year")),
        "license": "Public domain (LibriVox)",
        "licenseUrl": "https://librivox.org/pages/public-domain/",
        "detailUrl": book.get("url_librivox") or f"https://librivox.org/audiobook/{book_id}",
        "archiveId": (book.get("url_iarchive") or "").rstrip("/").split("/")[-1],
        "description": _clean_text(book.get("description"))[:1200],
        "downloads": 0,
        "feed": book,
    }


def _librivox_author_term(query: str) -> str:
    """The surname LibriVox's author parameter expects.

    Its API searches last names (author=Twain works, author=Mark Twain does
    not), so send the final surname and filter the full author afterwards.
    A "Last, First" query also contributes only its surname.
    """
    text = " ".join(str(query or "").split())
    if "," in text:
        left, _sep, right = text.partition(",")
        if left.strip() and right.strip():
            text = left
    words = text.split()
    if not words:
        return ""
    return re.sub(r"[^\w'-]", "", words[-1], flags=re.UNICODE).strip("-'")


def search_librivox(query: str, limit: int = 20,
                    author: bool = False) -> list[dict]:
    """Search LibriVox by title, or by author's surname then full name."""
    params = [
        ("author" if author else "title",
         _librivox_author_term(query) if author else query),
        ("format", "json"),
        ("extended", "1"),
        ("limit", str(max(1, min(limit, 50)))),
    ]
    url = LIBRIVOX_FEED + "?" + build_query(params)
    try:
        payload = fetch_json(url, timeout=25)
    except HTTPError as exc:
        if exc.status == 404:  # documented: "no matches" is a 404
            return []
        raise
    except Exception:
        return []
    books = payload.get("books") or []
    out = []
    for book in books:
        try:
            row = _librivox_book_from_record(book)
            if author and not author_matches(row.get("author"), query):
                continue
            out.append(row)
        except Exception:
            continue
    return out


def librivox_book(book_id: str) -> dict:
    url = LIBRIVOX_FEED + "?" + build_query([("id", book_id), ("format", "json"), ("extended", "1")])
    payload = fetch_json(url, timeout=30)
    books = payload.get("books") or []
    if not books:
        raise LookupError(f"LibriVox book {book_id} not found")
    return _librivox_book_from_record(books[0])


# --------------------------------------------------------------------------
# Internet Archive
# --------------------------------------------------------------------------

def search_archive(query: str, limit: int = 20, audio_only: bool = True,
                   author: bool = False) -> list[dict]:
    phrase = str(query or "").replace("\\", " ").replace('"', " ").strip()
    clauses = [f'{"creator" if author else "title"}:("{phrase}")']
    if audio_only:
        clauses.append("mediatype:(audio)")
        clauses.append("format:(MP3)")
        clauses.append("-collection:(podcasts)")
    params = [("q", " AND ".join(clauses))]
    for field in ("identifier", "title", "creator", "year", "runtime", "licenseurl", "downloads", "date"):
        params.append(("fl[]", field))
    params += [
        ("sort[]", "downloads desc"),
        ("rows", str(max(1, min(limit, 50)))),
        ("page", "1"),
        ("output", "json"),
    ]
    payload = fetch_json(ARCHIVE_SEARCH + "?" + build_query(params), timeout=40)
    docs = (payload.get("response") or {}).get("docs") or []
    out = []
    for doc in docs:
        ident = doc.get("identifier")
        if not ident:
            continue
        year = str(doc.get("year") or "")
        row = {
            "id": f"archive:{ident}",
            "source": "archive",
            "sourceId": ident,
            "title": _clean_text(doc.get("title")) or ident,
            "author": _clean_text(doc.get("creator")) or "Unknown",
            "narrator": "",
            "duration": parse_duration(doc.get("runtime")),
            "chapters": 0,
            "language": "",
            "year": year,
            "license": _license_label(doc.get("licenseurl")),
            "licenseUrl": doc.get("licenseurl") or "",
            "detailUrl": ARCHIVE_DETAILS + ident,
            "description": "",
            "downloads": int(doc.get("downloads") or 0),
        }
        if author and not author_matches(row.get("author"), query):
            continue
        out.append(row)
    return out


def _license_label(url) -> str:
    text = str(url or "").lower()
    if "publicdomain" in text or "mark" in text:
        return "Public domain"
    if "creativecommons" in text:
        return "Creative Commons"
    return "See source page"


def archive_files(identifier: str) -> dict:
    """Raw metadata for an archive.org item (files list + metadata)."""
    return fetch_json(ARCHIVE_META + urllib.parse.quote(identifier), timeout=45)


def archive_chapters(meta: dict, identifier: str) -> list[dict]:
    """De-duplicated, ordered chapter list from an archive.org files array."""
    files = meta.get("files") or []
    groups: dict[str, list[dict]] = {}
    for info in files:
        if not _is_audio(info):
            continue
        key = chapter_base(info.get("name"))
        groups.setdefault(key, []).append(info)

    # A single .m4b alongside per-chapter MP3s is the same book in one file.
    # Keeping both would add a bogus extra "chapter" that is the whole book.
    mp3_groups = {
        key: items
        for key, items in groups.items()
        if any(str(i.get("name", "")).lower().endswith(".mp3") for i in items)
    }
    if len(mp3_groups) >= 2:
        groups = mp3_groups

    chosen = []
    for key, candidates in groups.items():
        best = max(candidates, key=_quality_score)
        chosen.append((key, best, candidates))

    chosen.sort(key=lambda pair: _natural_key(pair[0]))

    chapters = []
    for index, (_key, info, candidates) in enumerate(chosen):
        name = info.get("name") or f"track{index:02d}.mp3"
        # The highest-bitrate encode does not always carry the ID3 title, so
        # borrow it from whichever sibling file does.
        title_source = info
        if not _clean_text(info.get("title")):
            title_source = next((c for c in candidates if _clean_text(c.get("title"))), info)
        chapters.append(
            {
                "index": index + 1,
                "title": _chapter_title(title_source, f"Track {index + 1}"),
                "fileName": name,
                "url": ARCHIVE_DL + urllib.parse.quote(identifier) + "/" + urllib.parse.quote(name),
                "duration": parse_duration(info.get("length")),
                "size": int(info.get("size") or 0),
                "format": info.get("format") or "MP3",
            }
        )
    return chapters


def archive_cover(meta: dict, identifier: str) -> str | None:
    files = meta.get("files") or []
    jpgs = [f for f in files if str(f.get("name", "")).lower().endswith((".jpg", ".jpeg", ".png"))]
    if not jpgs:
        return None

    def score(f):
        name = str(f.get("name", "")).lower()
        s = 0
        if "itemimage" in name:
            s += 5
        if identifier.lower() in name:
            s += 3
        if name.endswith(".jpg"):
            s += 1
        if "thumb" in name:
            s -= 4
        # QR codes, spectrograms and scans are derivatives, never the art.
        if any(marker in name for marker in ("qr", "spectro", "scan", "waveform")):
            s -= 20
        return s

    best = max(jpgs, key=score)
    if score(best) < 0:
        return None
    return ARCHIVE_DL + urllib.parse.quote(identifier) + "/" + urllib.parse.quote(best["name"])


def archive_item(identifier: str) -> dict:
    meta = archive_files(identifier)
    md = meta.get("metadata") or {}
    chapters = archive_chapters(meta, identifier)
    total = sum(c["duration"] for c in chapters)
    return {
        "id": f"archive:{identifier}",
        "source": "archive",
        "sourceId": identifier,
        "title": _clean_text(md.get("title")) or identifier,
        "author": _clean_text(_first(md.get("creator"), "Unknown")),
        "narrator": "",
        "year": str(_first(md.get("year"), _first(md.get("date"), "")))[:4],
        "duration": total,
        "chapters": chapters,
        "language": _clean_text(_first(md.get("language"), "")),
        "license": _license_label(md.get("licenseurl")),
        "licenseUrl": md.get("licenseurl") or "",
        "detailUrl": ARCHIVE_DETAILS + identifier,
        "description": _clean_text(_first(md.get("description"), ""))[:1200],
        "cover": archive_cover(meta, identifier),
        "collection": _first(md.get("collection"), ""),
    }


def librivox_item(book_id: str) -> dict:
    """Detail for a LibriVox book: chapter titles from LibriVox, files from IA."""
    book = librivox_book(book_id)
    identifier = book.get("archiveId") or ""
    detail = {
        "id": book["id"],
        "source": "librivox",
        "sourceId": book_id,
        "title": book["title"],
        "author": book["author"],
        "narrator": book["narrator"],
        "year": book["year"],
        "duration": book["duration"],
        "chapters": [],
        "language": book["language"] or "English",
        "license": book["license"],
        "licenseUrl": book["licenseUrl"],
        "detailUrl": book["detailUrl"],
        "description": book["description"],
        "cover": None,
        "archiveId": identifier,
    }
    if not identifier:
        return detail

    try:
        meta = archive_files(identifier)
    except Exception:
        meta = {}
    detail["cover"] = archive_cover(meta, identifier) if meta else None
    chapters = archive_chapters(meta, identifier) if meta else []

    # LibriVox section titles are nicer than the ID3 titles; align them by
    # order when the counts agree.
    sections = [s for s in (book.get("feed", {}).get("sections") or [])]
    if sections and len(sections) == len(chapters):
        for chapter, section in zip(chapters, sections):
            title = _clean_text(section.get("title"))
            if title:
                chapter["title"] = title
            readers = section.get("readers") or []
            if readers:
                chapter["narrator"] = ", ".join(r.get("display_name", "") for r in readers)
            playtime = parse_duration(section.get("playtime"))
            if playtime and not chapter.get("duration"):
                chapter["duration"] = playtime

    if chapters:
        detail["chapters"] = chapters
        detail["duration"] = sum(c["duration"] for c in chapters) or book["duration"]
    return detail


def item_detail(source: str, source_id: str, provider: str = "") -> dict:
    if source == "librivox":
        return librivox_item(source_id)
    if source == "archive":
        return archive_item(source_id)
    if source == "youtube":
        return youtube_client.video_detail(source_id)
    if source == "stremio":
        return stremio_source.item_detail(source_id)
    if source == "epic":
        return epic_client.client().item(source_id)
    if source in ("abb", "mam"):
        return account_item(source, source_id, provider=provider)
    raise ValueError(f"unknown source {source!r}")


def stremio_episodes(imdb: str) -> dict:
    """Season/episode map for the Stremio episode picker."""
    return stremio_source.episodes(imdb)


# --------------------------------------------------------------------------
# Torrent accounts — AudioBookBay / MyAnonamouse through a debrid service
# --------------------------------------------------------------------------
# The audiobook player's pipeline, folded into this one: a post page gives
# an info-hash, the hash is checked against the user's TorBox/Premiumize
# account, and a cached torrent lists its audio files as chapters. Nothing
# here downloads anything — jobs.py owns the byte transfer, and it mints a
# fresh debrid link per file because TorBox's links expire.

_ACCOUNT_LOCK = threading.Lock()
_ABB_CLIENT = None
_ABB_KEY: tuple = ()
_MAM_CLIENT = None
_MAM_KEY: tuple = ()
_ACCOUNT_CACHE: dict[tuple, tuple[float, dict]] = {}
_BOOK_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_ACCOUNT_CACHE_TTL = 120.0     # seconds; detail is two upstream calls


def _abb_client() -> abb_client.AudioBookBay:
    """The shared ABB session, rebuilt when the configured account or
    domain changes. A login failure is not fatal: public posts still
    search fine, and members-only posts raise a readable error."""
    global _ABB_CLIENT, _ABB_KEY
    domain = config.get("abb", "domain", default="") or ""
    username = config.get("abb", "username", default="") or ""
    password = config.get("abb", "password", default="") or ""
    key = (domain, username, password)
    with _ACCOUNT_LOCK:
        if _ABB_CLIENT is None or key != _ABB_KEY:
            client = abb_client.AudioBookBay(domain=domain)
            if username and password:
                try:
                    client.login(username, password)
                except Exception:
                    pass
            _ABB_CLIENT, _ABB_KEY = client, key
        return _ABB_CLIENT


def _mam_client() -> mam_client.MyAnonamouse:
    """The shared MAM session. Without credentials this returns a client
    that raises MamError("not logged in") on search — the caller turns
    that into a friendly note, never a 500."""
    global _MAM_CLIENT, _MAM_KEY
    username = config.get("mam", "username", default="") or ""
    password = config.get("mam", "password", default="") or ""
    pin = config.get("mam", "pin", default="") or ""
    key = (username, password, pin)
    with _ACCOUNT_LOCK:
        if _MAM_CLIENT is None or key != _MAM_KEY:
            client = mam_client.MyAnonamouse()
            if username and password:
                try:
                    client.login(username, password, pin)
                except Exception:
                    pass
            _MAM_CLIENT, _MAM_KEY = client, key
        return _MAM_CLIENT


def _account_row(source: str, source_id: str, title: str, *, author: str = "",
                 fmt: str = "", size: str = "", url: str = "") -> dict:
    return {
        "id": f"{source}:{source_id}",
        "source": source,
        "sourceId": source_id,
        "title": title,
        "author": author,
        "narrator": "",
        "year": "",
        "duration": 0,
        "chapters": 0,
        "language": "",
        "format": fmt,
        "size": size,
        "license": "BitTorrent release (your debrid account)",
        "licenseUrl": "",
        "detailUrl": url or source_id,
        "description": "",
        "downloads": 0,
        "account": True,
    }


def search_abb(query: str, limit: int = 20) -> list[dict]:
    """AudioBookBay result rows. Raises AbbError when every mirror is
    unreachable or Cloudflare is challenging — search() labels it."""
    rows = _abb_client().search(query)[: max(1, limit)]
    return [
        _account_row("abb", row.get("url") or row.get("title") or "",
                     row.get("title") or "Untitled release",
                     fmt=row.get("format") or "", size=row.get("size") or "",
                     url=row.get("url") or "")
        for row in rows
    ]


_ABB_POST_PATH_RE = re.compile(r"/abss/[^/?#\s]+", re.IGNORECASE)


def abb_post_url(text: str) -> str:
    """The canonical URL when the user pasted an AudioBookBay post link
    ('' for an ordinary search query).

    ABB's own search cannot reach a post whose slug carries a typo: the
    live Johnny Tremain release sits at /abss/johnnyz-tremain-…/, so
    "johnny tremain" returns zero hits. A pasted link is exact. A bare
    /abss/slug/ path is accepted too, resolved against the known domain.
    """
    raw = str(text or "").strip()
    match = _ABB_POST_PATH_RE.search(raw)
    if not match:
        return ""
    parts = urllib.parse.urlsplit(raw)
    if parts.netloc:
        if "audiobookbay" not in parts.netloc.lower():
            return ""       # some other site that happens to use /abss/
        scheme = parts.scheme or "https"
        return f"{scheme}://{parts.netloc}{match.group(0).rstrip('/')}/"
    host = config.get("abb", "domain", default="") or abb_client.DOMAINS[0]
    return host.rstrip("/") + match.group(0).rstrip("/") + "/"


def _search_abb_link(url: str) -> dict:
    """A one-row result for a pasted ABB post URL."""
    base = {
        "query": url, "tried": [], "own": [], "accounts": [],
        "library": [], "videos": [], "stremio": [], "youtube": None,
        "hoopla": None, "errors": [],
    }
    try:
        raw = _abb_client().detail(url)
    except Exception as exc:  # noqa: BLE001 - labelled for the panel
        base["errors"].append(_error_line("AudioBookBay", exc))
        return base
    base["accounts"].append(_account_row(
        "abb", raw.get("url") or url,
        raw.get("title") or "Untitled release",
        fmt=raw.get("format") or "", size=raw.get("size") or "",
        url=raw.get("url") or url))
    return base


def _search_mam_link(site_id: str) -> dict:
    """A one-row result for a pasted MyAnonamouse torrent link. The
    client fetches the login-gated .torrent, so this also proves the id
    exists and the session is alive."""
    base = {
        "query": site_id, "tried": [], "own": [], "accounts": [],
        "library": [], "videos": [], "stremio": [], "youtube": None,
        "hoopla": None, "errors": [],
    }
    try:
        raw = _mam_client().detail({"site_id": site_id, "source": "mam"})
    except Exception as exc:  # noqa: BLE001 - labelled for the panel
        base["errors"].append(_error_line("MyAnonamouse", exc))
        return base
    base["accounts"].append(_account_row(
        "mam", site_id,
        raw.get("title") or ("MAM torrent %s" % site_id),
        url=raw.get("url") or
        ("https://www.myanonamouse.net/t/%s" % site_id)))
    return base


def search_mam(query: str, limit: int = 20) -> list[dict]:
    """MyAnonamouse result rows. Raises MamError when the account is not
    configured/logged in."""
    rows = _mam_client().search(query)[: max(1, limit)]
    return [
        _account_row("mam", str(row.get("site_id") or row.get("url") or ""),
                     row.get("title") or "Untitled release",
                     author=row.get("author") or "",
                     fmt=row.get("format") or "", size=row.get("size") or "",
                     url=row.get("url") or "")
        for row in rows
    ]


def _track_title(file_name: str) -> str:
    """'Book 1/03 - The Shadow of the Past.mp3' -> 'The Shadow of the
    Past'; an unnumbered name keeps its stem."""
    base = str(file_name or "").rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    cleaned = re.sub(r"^\s*\d{1,4}\s*[-–—.:)]+\s*", "", stem).strip()
    return cleaned or stem or "Track"


def chapters_from_tracks(tracks: list[dict]) -> list[dict]:
    """Debrid file listings -> the chapter schema jobs.create requires.

    ``url`` is deliberately empty for TorBox (its links expire, so the
    download worker mints one per file); Premiumize's direct url rides in
    the debrid block, which play_url() hands back unchanged.
    """
    chapters = []
    for index, track in enumerate(tracks):
        name = str(track.get("name") or "")
        base = name.rsplit("/", 1)[-1] or f"Track {index + 1}"
        ext = ("." + base.rsplit(".", 1)[-1].lower()) if "." in base else ""
        chapters.append({
            "index": index + 1,
            "title": _track_title(base),
            "fileName": base,
            "url": "",
            "duration": 0,
            "size": int(track.get("size") or 0),
            "format": "MP3" if ext == ".mp3" else ext.lstrip(".").upper() or "AUDIO",
            "debrid": {
                "provider": track.get("provider") or "",
                "tid": track.get("tid") or "",
                "fid": track.get("fid") or "",
                "url": track.get("url") or "",
            },
        })
    return chapters


def _resolve_book(source: str, source_id: str) -> dict:
    """Post page / .torrent -> {title, infoHash, magnet, cover, …}.

    Shared by the detail, the Links dialog and the queue action so one
    release is scraped once. The magnet stays server-side.
    """
    key = (source, source_id)
    now = time.time()
    with _ACCOUNT_LOCK:
        hit = _BOOK_CACHE.get(key)
    if hit and now - hit[0] < _ACCOUNT_CACHE_TTL:
        return dict(hit[1])

    if source == "abb":
        raw = _abb_client().detail(source_id)
        book = {
            "title": raw.get("title") or "Untitled release",
            "author": "",
            "cover": raw.get("cover_url") or "",
            "detailUrl": raw.get("url") or source_id,
            "format": raw.get("format") or "",
            "sizeText": raw.get("size") or "",
            "infoHash": str(raw.get("key") or ""),
            "magnet": str(raw.get("magnet") or ""),
        }
    else:
        raw = _mam_client().detail({"site_id": source_id, "source": "mam"})
        book = {
            "title": raw.get("title") or "Untitled release",
            "author": raw.get("author") or "",
            "cover": "",
            "detailUrl": raw.get("url") or "",
            "format": raw.get("format") or "",
            "sizeText": raw.get("size") or "",
            "infoHash": str(raw.get("key") or ""),
            "magnet": str(raw.get("magnet") or ""),
        }
    if not book["infoHash"] or not book["magnet"]:
        raise ValueError(
            "That post published no info hash — try another release.")
    with _ACCOUNT_LOCK:
        _BOOK_CACHE[key] = (time.time(), book)
    return dict(book)


def account_item(source: str, source_id: str, provider: str = "") -> dict:
    """Detail for an AudioBookBay post or MyAnonamouse torrent, resolved
    through the configured debrid account.

    ``provider`` pins the lookup to the provider row the user chose in
    the Links dialog (torbox/premiumize); empty keeps the configured
    preference order.

    Cached  -> chapters list, ready to download.
    Missing -> no chapters, but a ``debrid`` block, so jobs.create can
               queue the magnet and wait (the player's Cloud tab, folded
               into the job).
    """
    cache_key = (source, source_id, provider)
    now = time.time()
    with _ACCOUNT_LOCK:
        cached = _ACCOUNT_CACHE.get(cache_key)
    if cached and now - cached[0] < _ACCOUNT_CACHE_TTL:
        return dict(cached[1])

    book = _resolve_book(source, source_id)
    title = book["title"]
    author = book["author"]
    cover = book["cover"]
    detail_url = book["detailUrl"]
    fmt = book["format"]
    size_text = book["sizeText"]
    info_hash = book["infoHash"]
    magnet = book["magnet"]

    detail = {
        "id": f"{source}:{source_id}",
        "source": source,
        "sourceId": source_id,
        "title": title,
        "author": author,
        "narrator": "",
        "year": "",
        "duration": 0,
        "chapters": [],
        "language": "",
        "format": fmt,
        "sizeText": size_text,
        "license": "BitTorrent release (your debrid account)",
        "licenseUrl": "",
        "detailUrl": detail_url,
        "description": "",
        "cover": cover,
        "debrid": {"infoHash": info_hash, "magnet": magnet, "state": "unknown"},
    }
    if provider:
        detail["debrid"]["prefer"] = provider

    api = debrid.Debrid.from_config()
    if not api.configured():
        detail["debrid"]["state"] = "unconfigured"
        detail["debrid"]["note"] = (
            "Add a TorBox or Premiumize key in Settings to use this source.")
        return detail
    if provider and provider not in api.providers():
        label = debrid.PROVIDER_LABELS.get(provider, provider)
        detail["debrid"]["state"] = "unconfigured"
        detail["debrid"]["note"] = (
            "%s has no key in Settings — add one, or pick the other "
            "provider in Links." % label)
        return detail

    prefer = provider or ""
    try:
        resolved, tracks = api.resolve_tracks(
            info_hash, magnet, provider=prefer)
    except Exception as exc:  # noqa: BLE001 - a dead key must not crash detail
        detail["debrid"]["state"] = "error"
        detail["debrid"]["note"] = f"Debrid lookup failed: {exc}"
        resolved, tracks = "", []

    if tracks:
        detail["chapters"] = chapters_from_tracks(tracks)
        detail["debrid"].update({"provider": resolved, "state": "cached"})
        detail["license"] = (
            "BitTorrent release — cached on %s"
            % debrid.PROVIDER_LABELS.get(resolved, resolved))
        with _ACCOUNT_LOCK:
            _ACCOUNT_CACHE[cache_key] = (time.time(), detail)
        return detail

    # Not cached: report the transfer's state without the magnet, so a
    # mere detail lookup never queues anything. jobs.py adds the magnet
    # when the user actually asks for the card.
    state, progress = "missing", 0
    try:
        state, progress, prov = api.status(info_hash, provider=prefer)
        if prov and not detail["debrid"].get("provider"):
            detail["debrid"]["provider"] = prov
    except Exception:  # noqa: BLE001
        pass
    detail["debrid"].update({"state": state, "progress": progress})
    detail["debrid"]["note"] = {
        "stalled": "The provider is stalled with no seeds — try another release.",
        "paused": "The provider has this torrent paused.",
        "error": "Your debrid account reported an error for this torrent.",
    }.get(state, "Not cached yet — making the card adds it to your "
                 "account first.")
    with _ACCOUNT_LOCK:
        _ACCOUNT_CACHE[cache_key] = (time.time(), detail)
    return detail


_MAX_STREAM_FILES = 300     # a 1000-file pack must not bloat the dialog


def account_streams(source: str, source_id: str) -> dict:
    """What the Links dialog shows: release metadata plus one row per
    configured provider.

    Stremio is release-per-row instead: its addons list many torrents
    for one film/episode, and each row carries the release id the UI
    hands back to start the job.

    For ABB/MAM, two different notions are reported, because TorBox
    distinguishes them:
      * ``cached``    — the provider can serve it INSTANTLY (checkcached);
                        it may not be in the account yet, so no file list.
      * ``onAccount`` — the torrent is already queued/ready, which is the
                        only state that carries seeds/peers/ETA/file ids.
    Nothing here adds a torrent; `queue_release` is the explicit action.
    """
    if source == "stremio":
        return stremio_source.releases(source_id)
    book = _resolve_book(source, source_id)
    info_hash = book["infoHash"]
    api = debrid.Debrid.from_config()

    streams = []
    for prov in debrid.PROVIDERS:
        label = debrid.PROVIDER_LABELS.get(prov, prov)
        row = {
            "provider": prov, "label": label, "configured": True,
            "cached": False, "onAccount": False, "state": "unknown",
            "progress": 0, "seeds": None, "peers": None, "eta": None,
            "downloadState": "", "transferId": None,
            "fileCount": 0, "bytesTotal": 0, "files": [], "error": "",
        }
        client = api.client(prov)
        if client is None:
            row.update(configured=False, state="unconfigured",
                       error="No API key set.")
            streams.append(row)
            continue
        try:
            row["cached"] = bool(client.check_cached(info_hash))
        except Exception as exc:  # noqa: BLE001 - one provider must not hide the other
            row["error"] = str(exc)
        info = api.provider_info(prov, info_hash)   # no magnet: no writes
        if info.get("error"):
            row["error"] = info["error"]
        row["onAccount"] = info["state"] != "missing"
        # A cached-but-unadded torrent reads as "missing" from status();
        # check_cached is what makes it playable.
        row["state"] = "cached" if row["cached"] and info["state"] == "missing" \
            else info["state"]
        row.update({
            "progress": info["progress"],
            "seeds": info["seeds"], "peers": info["peers"], "eta": info["eta"],
            "downloadState": info["downloadState"],
            "transferId": info["transferId"],
        })
        if row["state"] == "cached" and row["onAccount"]:
            try:
                tracks = client.files(info_hash)    # no magnet: side-effect free
                row["fileCount"] = len(tracks)
                row["bytesTotal"] = sum(int(t.get("size") or 0) for t in tracks)
                row["files"] = [
                    {
                        "name": str(t.get("name") or ""),
                        "size": int(t.get("size") or 0),
                        "type": (str(t.get("name") or "").rsplit(".", 1)[-1].upper()
                                 if "." in str(t.get("name") or "") else ""),
                    }
                    for t in tracks[:_MAX_STREAM_FILES]
                ]
            except Exception as exc:  # noqa: BLE001
                row["error"] = str(exc)
        streams.append(row)

    return {
        "id": f"{source}:{source_id}",
        "source": source,
        "sourceId": source_id,
        "title": book["title"],
        "author": book["author"],
        "cover": book["cover"],
        "detailUrl": book["detailUrl"],
        "format": book["format"],
        "sizeText": book["sizeText"],
        "infoHash": info_hash,
        "streams": streams,
    }


def queue_release(source: str, source_id: str, provider: str = "") -> str:
    """Add the release's magnet to an account — the explicit way to learn
    seed counts and file lists for an uncached torrent.

    Returns the provider that accepted it.
    """
    book = _resolve_book(source, source_id)
    api = debrid.Debrid.from_config()
    if not api.configured():
        raise ValueError("Add a TorBox or Premiumize key in Settings first.")
    if provider:
        client = api.client(provider)
        if client is None:
            raise ValueError(f"No {provider} client is configured.")
        client.add(book["magnet"])
        queued = provider
    else:
        queued = api.add_first(book["magnet"])
        if not queued:
            raise ValueError("Neither debrid provider accepted this torrent.")
    # The cached detail no longer describes this release. Details are
    # keyed per chosen provider, so clear every variant for the release.
    with _ACCOUNT_LOCK:
        for key in [k for k in _ACCOUNT_CACHE if k[:2] == (source, source_id)]:
            _ACCOUNT_CACHE.pop(key, None)
    return queued


def playable_url(detail: dict, index: int = 0) -> str:
    """A URL the preview relay can fetch for one chapter.

    LibriVox/archive chapters carry their URL directly; debrid chapters
    carry ids instead, so the link is minted now (it only needs to live
    as long as this preview).
    """
    chapters = detail.get("chapters") or []
    if not chapters or index >= len(chapters):
        return ""
    chapter = chapters[index]
    if chapter.get("ytId"):
        # The chapter's `url` is the watch page (a human link); the relay
        # needs the signed media URL, minted on demand and never stored.
        return youtube_client.stream_url(chapter["ytId"])
    if chapter.get("url"):
        return chapter["url"]
    meta = chapter.get("debrid") or {}
    if not meta:
        return ""
    return debrid.Debrid.from_config().play_url(meta)


# --------------------------------------------------------------------------
# Open Library — metadata polish (chapter/blurb/cover), never audio
# --------------------------------------------------------------------------

def openlibrary_enrich(title: str, author: str = "") -> dict:
    params = [("title", title), ("limit", "1")]
    if author:
        params.append(("author", author))
    for field in ("key", "title", "author_name", "first_publish_year", "cover_i", "subject"):
        params.append(("fields", field))
    try:
        payload = fetch_json(OPENLIBRARY_SEARCH + "?" + build_query(params), timeout=20)
    except Exception:
        return {}
    docs = payload.get("docs") or []
    if not docs:
        return {}
    doc = docs[0]
    cover_id = doc.get("cover_i")
    return {
        "cover": f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg" if cover_id else None,
        "year": str(doc.get("first_publish_year") or ""),
        "subjects": (doc.get("subject") or [])[:8],
    }


# --------------------------------------------------------------------------
# Library availability — OverDrive / Libby, Hoopla
# --------------------------------------------------------------------------

_MEDIA_ITEMS = "window.OverDrive.mediaItems = "


def _balanced_json(text: str, start: int) -> dict:
    """Read one balanced {...} starting at `start`, tolerating trailing junk."""
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError:
                    return {}
    return {}


def _overdrive_fetch(url: str) -> dict:
    import urllib.request

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 MichaelYotoMaker/0.1"
            ),
            "Accept": "text/html",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8", "replace")
    index = body.find(_MEDIA_ITEMS)
    if index < 0:
        return {}
    return _balanced_json(body, index + len(_MEDIA_ITEMS))


def libby_search_link(slug: str, query: str) -> str:
    """Libby's own search route, so a deep link lands on the results page."""
    if not slug:
        return "https://libbyapp.com/"
    quoted = urllib.parse.quote(str(query or "").strip(), safe="")
    if not quoted:
        return f"https://libbyapp.com/library/{slug}"
    return f"https://libbyapp.com/search/{slug}/search/query-{quoted}/page-1"


def _overdrive_item(media: dict, slug: str, query: str = "") -> dict:
    title_type = (media.get("type") or {}).get("id", "")
    creators = media.get("creators") or []
    authors = [c.get("name", "") for c in creators if (c.get("role") or "").lower() == "author"]
    narrators = [c.get("name", "") for c in creators if (c.get("role") or "").lower() == "narrator"]
    covers = media.get("covers") or {}
    cover = (covers.get("cover300Wide") or covers.get("cover150Wide") or {}).get("href")
    reserve_id = media.get("reserveId")
    availability = {
        "available": bool(media.get("isAvailable")),
        "owned": media.get("ownedCopies", 0),
        "availableCopies": media.get("availableCopies", 0),
        "holds": media.get("holdsCount", 0),
        "waitDays": media.get("estimatedWaitDays", 0),
        "holdable": bool(media.get("isHoldable")),
        "library": slug,
    }
    return {
        "id": f"overdrive:{reserve_id}",
        "source": "overdrive",
        "sourceId": reserve_id,
        "mediaType": title_type,
        "title": _clean_text(media.get("title")),
        "subtitle": _clean_text(media.get("subtitle")),
        "author": ", ".join(authors) or _clean_text(media.get("firstCreatorName")),
        "narrator": ", ".join(narrators),
        "year": str(media.get("publishDate") or "")[:4],
        "cover": cover,
        "availability": availability,
        "deepLink": libby_search_link(slug, query),
        "webLink": f"https://{slug}.overdrive.com/media/{reserve_id}" if slug else "",
        "description": _clean_text(media.get("description"))[:800],
        "license": "Library loan (Libby)",
    }


def overdrive_search(query: str, slug, limit: int = 12,
                     errors: list | None = None,
                     field: str = "auto") -> list[dict]:
    """Search the user's Libby library catalog(s) (with loan status).

    The old OverDrive search page renders its results client-side now, so
    the catalog lives behind the Thunder API. ``slug`` may be one library
    key or a list (primary library plus extra Libby sources).
    ``libby.search`` also marks titles already on the user's Libby shelf and
    supplies the title ids the borrow / return / MP3 actions need.
    """
    if not slug:
        return []
    return libby_client.search(query, limit=limit, errors=errors, slugs=slug,
                               field=field)


def hoopla_links(title: str) -> dict:
    """Hoopla has no anonymous search API; give the user a working link."""
    q = urllib.parse.quote_plus(title)
    return {
        "search": f"https://www.hoopladigital.com/search?q={q}",
        "note": "Search hoopla inside the app's library panel.",
    }


# --------------------------------------------------------------------------
# hoopla catalogue (rendered, read-only)
# --------------------------------------------------------------------------
# hoopla publishes no search API and their results are drawn client-side, so
# the only way to answer "what does hoopla have for this title?" from the app
# is to let Chrome render their public search page and read the cards. That is
# a visitor's view of a public page: no account, no player, no stream.

_HOOPLA_TTL = 600.0
_HOOPLA_CACHE: dict[tuple[str, str], tuple[float, list]] = {}
_HOOPLA_LOCK = threading.Lock()
_HOOPLA_PORT = 9310

_HOOPLA_KIND_LABEL = {
    "audiobook": "Audiobook",
    "ebook": "Ebook",
    "comic": "Comic",
    "music": "Music",
    "video": "Video",
}

_HOOPLA_EXTRACT = r"""
(function () {
  var out = [], seen = {};
  document.querySelectorAll('a[href]').forEach(function (a) {
    var href = a.getAttribute('href') || '';
    if (!/^\/(audiobook|ebook|comic|music|video)\//.test(href) || seen[href]) return;
    seen[href] = 1;
    var lines = (a.innerText || '').split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
    var img = a.querySelector('img');
    out.push({
      url: href,
      lines: lines.slice(0, 5),
      cover: img ? (img.getAttribute('src') || '') : ''
    });
  });
  return JSON.stringify(out.slice(0, 24));
})()
"""


def _chrome_exe() -> str:
    roots = [
        os.environ.get("PROGRAMFILES") or r"C:\Program Files",
        os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)",
        os.environ.get("LOCALAPPDATA") or "",
    ]
    for root in roots:
        if not root:
            continue
        candidate = os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
        if os.path.isfile(candidate):
            return candidate
    return ""


def _hoopla_card_id(card: dict) -> str:
    ident = str(card.get("titleId") or "").strip()
    if ident:
        return ident
    match = re.match(r"^/(?:audiobook|ebook|comic|music|video)/(?:.*?/)?(\d+)/?$",
                     card.get("url") or "")
    return match.group(1) if match else ""


def _hoopla_cards(query: str, timeout: float = 22.0) -> list[dict]:
    """Search both Hoopla sources and merge them.

    1. The signed-in page, scoped to the user's Hoopla library and carrying
       its Available / Wait List badge.
    2. Hoopla's full public catalogue (GraphQL), so titles the user's tiny
       Hoopla library does not carry still show up. Signed-in rows win on
       duplicate ids because they know the local availability.
    """
    cards: list[dict] = []
    catalog: list[dict] = []
    try:
        from . import hoopla as hoopla_client
    except Exception:
        hoopla_client = None
    if hoopla_client is not None:
        try:
            signed = hoopla_client.search_cards(
                query, timeout=max(28.0, timeout + 8.0))
            for card in signed or []:
                item = dict(card)
                item["signedIn"] = True
                cards.append(item)
        except Exception:
            pass
        try:
            catalog = hoopla_client.catalog_search(query)
        except Exception:
            catalog = []
    if catalog:
        seen = {ident for ident in (_hoopla_card_id(c) for c in cards) if ident}
        for card in catalog:
            ident = _hoopla_card_id(card)
            if ident and ident in seen:
                continue
            if ident:
                seen.add(ident)
            cards.append(card)
    if cards:
        return cards

    # Fallback for an older service without catalog_search: render hoopla's
    # public search page in a throwaway Chrome.
    try:
        import websocket  # noqa: F401 - websocket-client
    except ImportError:
        return []
    chrome = _chrome_exe()
    if not chrome:
        return []

    profile = tempfile.mkdtemp(prefix="yoto-hoopla-")
    proc = subprocess.Popen(
        [
            chrome, "--headless=new", "--disable-gpu", "--mute-audio",
            "--no-first-run", "--no-default-browser-check",
            f"--remote-debugging-port={_HOOPLA_PORT}",
            f"--user-data-dir={profile}",
            "--window-size=1100,1400", "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        deadline = time.time() + timeout
        socket_url = ""
        while time.time() < deadline:
            try:
                listing = json.load(urllib.request.urlopen(
                    f"http://127.0.0.1:{_HOOPLA_PORT}/json/list", timeout=2))
                pages = [t for t in listing if t.get("type") == "page"]
                if pages:
                    socket_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not socket_url:
            return []

        import websocket

        ws = websocket.create_connection(socket_url, suppress_origin=True, timeout=10)
        counter = [0]

        def call(method: str, params: dict | None = None) -> dict:
            counter[0] += 1
            ws.send(json.dumps({"id": counter[0], "method": method, "params": params or {}}))
            while True:
                message = json.loads(ws.recv())
                if message.get("id") == counter[0]:
                    return message.get("result") or {}

        try:
            call("Page.enable")
            call("Runtime.enable")
            target = "https://www.hoopladigital.com/search?q=" + urllib.parse.quote(query)
            call("Page.navigate", {"url": target})
            while time.time() < deadline:
                result = call("Runtime.evaluate", {"expression": _HOOPLA_EXTRACT, "returnByValue": True})
                raw = (result.get("result") or {}).get("value") or "[]"
                cards = json.loads(raw)
                if cards:
                    return cards
                time.sleep(0.5)
            return []
        finally:
            ws.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def _hoopla_normalise(card: dict) -> dict | None:
    url = card.get("url") or ""
    kind = str(card.get("kind") or "").strip().lower()
    title_id = str(card.get("titleId") or "").strip()
    if not kind or not title_id:
        match = re.match(r"^/(audiobook|ebook|comic|music|video)/(?:.*?/)?(\d+)/?$", url)
        if not match:
            return None
        kind, title_id = match.groups()
        url = "/%s/%s" % (kind, title_id)
    lines = [line for line in card.get("lines") or [] if line]
    status = ""
    if lines:
        # Signed-in search cards put the availability badge first, e.g.
        # ["Available", "Audiobook", "Crystal", "Walter Dean Myers"] or
        # ["Wait List", "Audiobook", ...].
        first = lines[0].strip().lower()
        if first in ("available", "available now", "wait list", "on hold",
                     "coming soon", "borrowed", "unavailable", "not available",
                     "checked out"):
            status = first
            lines = lines[1:]
    label = _HOOPLA_KIND_LABEL.get(kind, kind.title())
    language, title, author = "", "", ""
    if label in lines:
        index = lines.index(label)
        # hoopla badges a translated edition before the media type, e.g.
        # ["Italiano", "Audiobook", "Project Hail Mary", "Andy Weir"].
        language = lines[index - 1] if index else ""
        rest = lines[index + 1:]
        title = rest[0] if rest else ""
        author = rest[1] if len(rest) > 1 else ""
    # GraphQL catalogue rows arrive already parsed.
    title = str(card.get("title") or title).strip()
    author = str(card.get("author") or author).strip()
    language = str(card.get("language") or language).strip()
    if not title:
        return None
    blocked = any(word in status for word in (
        "wait", "coming", "unavailable", "not available", "checked out"))
    # "On Hold" is the user's own hold, not an unavailable title. Hoopla
    # badges a ready hold (borrow within ~48h) as "On Hold" too, so it stays
    # visible and the title page decides whether Borrow is offered.
    held = "hold" in status
    signed_in = bool(card.get("signedIn"))
    catalog_only = (not signed_in) and not status
    return {
        "id": f"hoopla:{title_id}",
        "source": "hoopla",
        "sourceId": title_id,
        "mediaType": kind,
        "title": title,
        "author": author,
        "language": language,
        "cover": card.get("cover") or "",
        "deepLink": "https://www.hoopladigital.com" + (url or ("/%s/%s" % (kind, title_id))),
        "license": "hoopla borrow",
        "available": (not blocked and not held) if status else True,
        "availability": status,
        "held": held,
        "catalogOnly": catalog_only,
    }


def _fold_repeats(text: str) -> str:
    """Collapse doubled letters so Doolittle and Dolittle compare equal."""
    return re.sub(r"(.)\1+", r"\1", text or "")


def _hoopla_rank(item: dict, query_norm: str, field: str = "auto") -> tuple:
    """Title/author match first, then English, library copies, audiobooks."""
    needles: list[str] = []
    for candidate in (query_norm, re.sub(r"\bdr\b", "doctor", query_norm)):
        for value in (candidate, _fold_repeats(candidate)):
            if value and value not in needles:
                needles.append(value)

    def score(text: str) -> int:
        if not text:
            return 3
        texts = {text, _fold_repeats(text)}
        best = 3
        for needle in needles:
            for value in texts:
                if value == needle:
                    return 0
                if needle in value:
                    best = min(best, 1)
                elif value in needle:
                    best = min(best, 2)
        return best

    title_rel = score(_norm(item.get("title") or ""))
    author_rel = score(_norm(item.get("author") or ""))
    language = (item.get("language") or "").lower()
    translated = 1 if language and language not in ("english", "en") else 0
    catalog_only = 1 if item.get("catalogOnly") else 0
    kind = 0 if item.get("mediaType") == "audiobook" else 1
    if field == "author":
        return (author_rel, translated, catalog_only, kind)
    # A title match beats an author match; an author match still beats an
    # unrelated row Hoopla returned only because of a fuzzy keyword hit.
    author_rel = 2 if author_rel <= 1 else 3
    relevance = min(title_rel, author_rel)
    return (relevance, translated, catalog_only, kind)


def hoopla_available() -> bool:
    """The full catalogue is searched over HTTP; capture needs a browser."""
    return True


def hoopla_search(query: str, limit: int = 24, field: str = "auto") -> list[dict]:
    """What hoopla offers for this query. Cached; empty on any failure."""
    field = normalize_search_field(field)
    text = (query or "").strip()
    if not text:
        return []
    key = (field, text.lower())
    now = time.time()
    with _HOOPLA_LOCK:
        cached = _HOOPLA_CACHE.get(key)
        if cached and now - cached[0] < _HOOPLA_TTL:
            return cached[1][:limit]
    try:
        raw = _hoopla_cards(text)
    except Exception:
        return []
    results: list[dict] = []
    seen: set[str] = set()
    # See every signed-in id first: a title your Hoopla library carries but
    # cannot lend right now should stay hidden, not come back as a catalogue
    # duplicate.
    library_ids = {
        _hoopla_card_id(card) for card in raw
        if card.get("signedIn") and _hoopla_card_id(card)
    }
    for card in raw:
        item = _hoopla_normalise(card)
        if not item or item["id"] in seen:
            continue
        if field == "author" and not author_matches(item.get("author"), text):
            continue
        if card.get("signedIn"):
            if not item.get("available", True) and not item.get("held"):
                # Hide titles the user's Hoopla library cannot lend right now
                # (wait list / coming soon / not in the library's catalog).
                # "On Hold" is the user's own hold — keep it; it may be ready.
                continue
        elif item["sourceId"] in library_ids:
            continue
        seen.add(item["id"])
        results.append(item)
    # sort() is stable, so page order survives inside each bucket.
    query_norm = _norm(text)
    results.sort(key=lambda item: _hoopla_rank(item, query_norm, field))
    with _HOOPLA_LOCK:
        _HOOPLA_CACHE[key] = (now, results)
    return results[:limit]



# --------------------------------------------------------------------------
# combined search
# --------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _title_relevance(result: dict, query: str) -> float:
    """How close a result's title is to what was asked for.

    Substring matching alone lets radio episodes and theme songs that merely
    mention the title outrank the actual book, so a long-title penalty keeps
    the list on target.
    """
    q = _norm(query)
    title = _norm(result.get("title", ""))
    if not q or not title:
        return 0.0
    if title == q:
        base = 100.0
    elif title.startswith(q):
        base = 84.0
    elif q in title:
        base = 68.0
    else:
        q_words = set(q.split())
        t_words = set(title.split())
        if q_words and q_words <= t_words:
            base = 58.0
        else:
            overlap = len(q_words & t_words) / max(1, len(q_words))
            base = overlap * 48.0
    # Every extra character past the query is evidence this is a variant,
    # an episode, or a compilation rather than the thing itself.
    extra = max(0, len(title) - len(q))
    base -= min(24.0, extra * 0.55)
    if result.get("source") == "archive":
        base += min(8.0, (result.get("downloads") or 0) / 25_000.0)
    return max(0.0, base)


def _relevance(result: dict, query: str, field: str = "auto") -> float:
    """Rank a result for title-or-author search, or for an author-only one."""
    if field == "author":
        return author_relevance(result.get("author"), query)
    title_score = _title_relevance(result, query)
    if field == "auto":
        return max(title_score, author_relevance(result.get("author"), query))
    return title_score


def _result_archive_id(result: dict) -> str:
    if result.get("source") == "librivox":
        return result.get("archiveId") or ""
    if result.get("source") == "archive":
        return result.get("sourceId") or ""
    return ""


def enrich_archive_results(results: list[dict], limit: int = 6, budget: float = 12.0) -> None:
    """Fill chapter counts, exact durations and covers from /metadata.

    advancedsearch cannot tell us how many files an item has, so the rows that
    made the cut are hydrated from their archive.org item. Done in a small
    thread pool under a time budget; whatever does not finish keeps its
    search-level data.

    LibriVox rows are included only to pick up a cover — their chapter list
    already came from the LibriVox feed.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def needs_hydration(result: dict) -> bool:
        identifier = _result_archive_id(result)
        if not identifier:
            return False
        if result.get("source") == "librivox":
            return not result.get("cover")
        return not result.get("chapters")

    targets = [r for r in results if needs_hydration(r)][:limit]
    if not targets:
        return

    deadline = time.monotonic() + budget

    def hydrate(result):
        identifier = _result_archive_id(result)
        try:
            meta = archive_files(identifier)
        except Exception:
            return None
        return result, archive_chapters(meta, identifier), meta

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(hydrate, r) for r in targets]
        for future in as_completed(futures):
            if time.monotonic() > deadline:
                break
            try:
                payload = future.result(timeout=max(0.1, deadline - time.monotonic()))
            except Exception:
                continue
            if not payload:
                continue
            result, chapters, meta = payload
            md = meta.get("metadata") or {}
            result["cover"] = result.get("cover") or archive_cover(meta, _result_archive_id(result))
            if result.get("source") == "archive":
                if chapters:
                    result["chapters"] = len(chapters)
                    total = sum(c["duration"] for c in chapters)
                    if total:
                        result["duration"] = total
                if not result.get("description"):
                    result["description"] = _clean_text(_first(md.get("description"), ""))[:1200]
                result["licenseUrl"] = result.get("licenseUrl") or (md.get("licenseurl") or "")


def _query_variants(query: str) -> list[str]:
    """The query itself, plus catalogue-friendly rewrites when DeepSeek is up.

    LibriVox matches titles literally ("winnie the pooh" finds nothing), so one
    rewrite often turns an empty search into the right book.
    """
    variants = [query]
    try:
        from . import llm

        if llm.enabled():
            plan = llm.plan_query(query)
            for candidate in plan.get("variants") or []:
                text = str(candidate).strip()
                if text and text.lower() not in {v.lower() for v in variants}:
                    variants.append(text)
    except Exception:
        pass
    return variants[:4]


def _collapse_mirrors(results: list[dict]) -> list[dict]:
    """Drop the same recording mirrored under several archive.org identifiers.

    Two uploads of one LibriVox book share a title, a chapter count and a
    duration to the minute; two genuinely different narrations do not.
    """
    out: list[dict] = []
    seen: set[tuple] = set()
    for result in results:
        chapters = result.get("chapters") or 0
        minutes = int((result.get("duration") or 0) // 60)
        if chapters and minutes:
            fingerprint = (_norm(result.get("title", "")), chapters, minutes)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
        out.append(result)
    return out


def _search_accounts(query: str, sources, limit: int,
                     errors: list[str], field: str = "auto") -> list[dict]:
    """AudioBookBay + MyAnonamouse in parallel, with a deadline.

    These sites are scraped, so they are slower and more fragile than the
    archive.org APIs. Running them concurrently and capping the wait keeps
    a blocked or unreachable site from holding up the public-domain
    results; whatever arrived by the deadline is what the panel shows.
    """
    out: list[dict] = []
    lock = threading.Lock()
    threads: list[threading.Thread] = []

    def run(label, fn):
        try:
            rows = fn()
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            with lock:
                errors.append(_error_line(label, exc))
            return
        with lock:
            out.extend(rows)

    if "abb" in sources:
        thread = threading.Thread(
            target=run, args=("AudioBookBay", lambda: search_abb(query, limit)),
            daemon=True, name="search-abb")
        thread.start()
        threads.append(thread)
    if "mam" in sources and (config.get("mam", "username", default="") or ""):
        thread = threading.Thread(
            target=run, args=("MyAnonamouse", lambda: search_mam(query, limit)),
            daemon=True, name="search-mam")
        thread.start()
        threads.append(thread)

    deadline = time.time() + 18.0
    for thread in threads:
        thread.join(max(0.1, deadline - time.time()))

    with lock:
        collected = list(out)
    seen, rows = set(), []
    for row in collected:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        if field == "author":
            # MAM supplies author metadata. ABB search cards do not, but ABB
            # titles normally carry the writer's name; use the title as the
            # fallback so fuzzy body-text hits (e.g. an anthology that merely
            # mentions the author) do not leak into an author-only search.
            if row.get("author"):
                if not author_matches(row.get("author"), query):
                    continue
            elif not contains_all_words(row.get("title"), query):
                continue
        row["score"] = round(_relevance(row, query, field), 1)
        rows.append(row)
    rows.sort(key=lambda r: -r["score"])
    return rows[:max(limit, 8)]


def search(query: str, sources=("librivox", "archive", "youtube", "overdrive"),
           limit: int = 24, library_slug: str = "", enrich: bool = True,
           field: str = "auto") -> dict:
    field = normalize_search_field(field)
    query = (query or "").strip()
    if not query:
        return {"query": query, "own": [], "accounts": [], "library": [],
                "videos": [], "stremio": [], "epic": [], "youtube": None,
                "spotify": None, "errors": [], "field": field}

    # A pasted AudioBookBay post link is an exact lookup, not a search:
    # ABB's title search cannot reach a typo'd slug, but the link can.
    if "abb" in sources:
        post_url = abb_post_url(query)
        if post_url:
            result = _search_abb_link(post_url)
            result["field"] = field
            return result

    # Same for a MyAnonamouse torrent link (/t/<id>, ?tid=…): MAM is
    # login-gated, so the lookup proves the session before it shows a row.
    if "mam" in sources:
        mam_id = mam_client.torrent_id_from_url(query)
        if mam_id:
            result = _search_mam_link(mam_id)
            result["field"] = field
            return result

    # A pasted Spotify item link (track, audiobook, album, show, episode) is
    # an exact lookup too: resolve it (including spotify.link shorts) into a
    # Spotify result row so Capture can run from it.
    if "spotify" in sources and spotify_client.looks_like_link(query):
        link_errors: list[str] = []
        try:
            resolved = spotify_client.resolve_links(query, limit=limit)
            rows = resolved.get("items") or []
            for message in resolved.get("errors") or []:
                link_errors.append(_error_line(
                    "Spotify", spotify_client.SpotifyError(message)))
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            rows = []
            link_errors.append(_error_line("Spotify", exc))
        spotify_state = spotify_client.empty_state(query)
        spotify_state["available"] = True
        spotify_state["items"] = rows
        spotify_state["total"] = len(rows)
        spotify_state["link"] = True
        try:
            spotify_state["signedIn"] = bool(
                spotify_client.login_status().get("signedIn"))
        except Exception:
            pass
        return {
            "query": query, "tried": [], "own": [], "accounts": [],
            "library": [], "videos": [], "stremio": [], "epic": [],
            "youtube": None, "hoopla": None, "spotify": spotify_state,
            "errors": link_errors, "directLink": "spotify", "field": field,
        }

    # A Libby / OverDrive URL copied or dragged from the Libby app or the
    # library website is an exact lookup too: resolve its title id (or its
    # embedded search query) instead of feeding the URL to every catalogue.
    if "overdrive" in sources:
        link_errors: list[str] = []
        try:
            link = libby_client.lookup_link(query, limit=limit,
                                            errors=link_errors)
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            link = None
            link_errors.append(_error_line("Libby", exc))
        if link is not None:
            base = {
                "query": query, "tried": [], "own": [], "accounts": [],
                "library": [], "videos": [], "stremio": [], "epic": [],
                "youtube": None, "hoopla": None, "spotify": None,
                "errors": link_errors,
                "directLink": "libby", "field": field,
            }
            if link.get("query"):
                base["query"] = link["query"]
                try:
                    base["library"] = libby_client.search(
                        link["query"], limit=limit, errors=link_errors)
                except Exception as exc:  # noqa: BLE001
                    link_errors.append(_error_line("Libby", exc))
            else:
                base["library"] = link.get("rows") or []
            return base

    # A pasted YouTube link (video, playlist, channel) is expanded by
    # yt-dlp rather than searched as text: ytsearch would only look for the
    # URL string, and playlists returned nothing at all.
    if "youtube" in sources and youtube_client.looks_like_link(query):
        state = youtube_client.status()
        yt_state = {"available": bool(state.get("available"))}
        base = {
            "query": query, "tried": [], "own": [], "accounts": [],
            "library": [], "videos": [], "stremio": [], "epic": [],
            "youtube": yt_state, "hoopla": None, "spotify": None, "errors": [],
            "directLink": "youtube", "field": field,
        }
        if not state.get("available"):
            yt_state["error"] = state.get("error", "")
            return base
        try:
            resolved = youtube_client.resolve_links(query, limit=max(8, limit))
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            yt_state["error"] = str(exc)
            base["errors"].append(_error_line("YouTube", exc))
            return base
        base["videos"] = resolved.get("videos") or []
        for message in resolved.get("errors") or []:
            base["errors"].append(_error_line("YouTube", message))
        return base

    own: list[dict] = []
    accounts: list[dict] = []
    library: list[dict] = []
    videos: list[dict] = []
    stremio_rows: list[dict] = []
    epic_rows: list[dict] = []
    youtube_state = None
    spotify_state = None
    errors: list[str] = []
    tried: list[str] = []

    # Author-only search goes straight to the author indexes. In auto mode,
    # also try the author index once: title-only catalogues otherwise miss
    # obvious queries such as "Harry Allard" and "Roald Dahl".
    variants = [] if field == "author" else _query_variants(query)
    # Stop expanding once there is enough to choose from; each variant costs
    # two more upstream calls.
    for variant in variants:
        tried.append(variant)
        if "librivox" in sources:
            try:
                own.extend(search_librivox(variant, limit=max(8, limit // 2)))
            except Exception as exc:
                errors.append(_error_line("LibriVox", exc))
        if "archive" in sources:
            try:
                own.extend(search_archive(variant, limit=max(8, limit // 2)))
            except Exception as exc:
                errors.append(_error_line("Internet Archive", exc))
        # Always try at least one rewrite: LibriVox needs literal titles, and
        # archive.org alone will happily fill the list with near-duplicates.
        if len({r["id"] for r in own}) >= max(8, limit // 2) and len(tried) >= 2:
            break

    if field in ("author", "auto"):
        if query not in tried:
            tried.append(query)
        if "librivox" in sources:
            try:
                own.extend(search_librivox(query, limit=max(8, limit // 2),
                                           author=True))
            except Exception as exc:
                errors.append(_error_line("LibriVox", exc))
        if "archive" in sources:
            try:
                own.extend(search_archive(query, limit=max(8, limit // 2),
                                          author=True))
            except Exception as exc:
                errors.append(_error_line("Internet Archive", exc))
    if field == "author":
        own = [row for row in own
               if author_matches(row.get("author"), query)]

    # One recording can appear as both a LibriVox book and its archive.org
    # item, and a later query variant can surface the LibriVox row after the
    # archive mirror was already added. Always end up with the LibriVox row:
    # it carries the narrator, section titles and licence.
    seen: dict[str, dict] = {}
    merged: list[dict] = []
    for result in own:
        key = _result_archive_id(result)
        if not key:
            merged.append(result)
            continue
        if key not in seen:
            seen[key] = result
            merged.append(result)
            continue
        kept = seen[key]
        survivor, dropped = kept, result
        if result.get("source") == "librivox" and kept.get("source") != "librivox":
            survivor, dropped = result, kept
            merged[merged.index(kept)] = survivor
            seen[key] = survivor
        survivor["downloads"] = max(survivor.get("downloads") or 0, dropped.get("downloads") or 0)
        # The dropped row often carried the cover and blurb; keep them.
        for extra in ("cover", "description", "licenseUrl"):
            if not survivor.get(extra) and dropped.get(extra):
                survivor[extra] = dropped[extra]

    for result in merged:
        result["score"] = round(_relevance(result, query, field), 1)
    merged.sort(key=lambda r: (-r["score"], -(r.get("downloads") or 0)))
    merged = [r for r in merged if r["score"] >= 45] or merged
    merged = merged[:limit]

    if enrich:
        enrich_archive_results(merged)
        # Chapter counts are only known after hydration, and an item with real
        # chapters is much more likely to be the book than a one-file radio spot.
        for result in merged:
            if (result.get("chapters") or 0) >= 3:
                result["score"] = round(result["score"] + 4, 1)
        merged.sort(key=lambda r: (-r["score"], -(r.get("downloads") or 0)))
        merged = _collapse_mirrors(merged)

    # Torrent accounts live in their own section: they are neither public
    # domain nor library loans, and they carry a different licence line.
    if "abb" in sources or "mam" in sources:
        accounts = _search_accounts(
            query, sources, max(8, limit // 2), errors, field=field)

    # Stremio sits in its own section: it is film/TV catalog content, and
    # its results carry an episode picker instead of a book's chapter list.
    if "stremio" in sources:
        try:
            stremio_rows = stremio_source.search(
                query, limit=max(8, min(16, limit // 2)))
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            errors.append(_error_line("Stremio", exc))

    # Epic! is a subscription library: audiobooks and read-to-me picture
    # books. Results sit in their own section because a login is required
    # and the audio arrives from Epic's own CDN, not from debrid.
    if "epic" in sources:
        try:
            epic_rows = epic_client.client().search(
                query, limit=max(8, min(24, limit // 2)))
            if field == "author":
                epic_rows = [row for row in epic_rows
                             if author_matches(row.get("author"), query)]
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            errors.append(_error_line("Epic!", exc))

    if "overdrive" in sources and library_slug:
        try:
            # libby.search already ranks title/author matches across every
            # configured Libby library; the generic title-only filter would
            # drop author searches (e.g. "Roald Dahl" losing his novels).
            library = overdrive_search(
                query, library_slug, limit=max(12, min(24, limit)),
                errors=errors, field=field)
            for result in library:
                result["score"] = round(_relevance(result, query, field), 1)
        except Exception as exc:
            errors.append(_error_line("Libby", exc))

    # YouTube sits in its own section: these are not catalogue editions of a
    # book, and the book-shaped relevance filter would throw half of them
    # away for having a channel name instead of an author.
    if "youtube" in sources:
        state = youtube_client.status()
        youtube_state = {"available": bool(state.get("available"))}
        if not state.get("available"):
            youtube_state["error"] = state.get("error", "")
        else:
            try:
                # Read-along channels title their videos with the book, not
                # always the author. An author-only search needs a deeper
                # slice (e.g. Harry Allard's less frequent Stupids videos).
                video_limit = (max(12, min(24, limit)) if field == "author"
                               else max(8, min(16, limit // 2)))
                videos = youtube_client.search(
                    query, limit=video_limit)
            except Exception as exc:  # noqa: BLE001 - labelled for the panel
                youtube_state["error"] = str(exc)
                errors.append(_error_line("YouTube", exc))

    # Spotify prefers the official Web API (Client Credentials) when a
    # Client ID/Secret is configured. Without them, it falls back to the
    # signed-in Spotify web player in the app's browser profile so search and
    # capture work with just a Spotify login, the same way Hoopla does.
    if "spotify" in sources:
        try:
            if spotify_client.configured():
                spotify_state = spotify_client.search(
                    query, limit=limit, field=field)
            elif spotify_client.login_status().get("signedIn"):
                spotify_state = spotify_client.web_search(
                    query, limit=limit, field=field)
            else:
                spotify_state = spotify_client.search(
                    query, limit=limit, field=field)
            if not spotify_state.get("signedIn"):
                spotify_state["signedIn"] = bool(
                    spotify_client.login_status().get("signedIn"))
        except Exception as exc:  # noqa: BLE001 - labelled for the panel
            spotify_state = spotify_client.empty_state(query)
            try:
                spotify_state["signedIn"] = bool(
                    spotify_client.login_status().get("signedIn"))
            except Exception:
                pass
            errors.append(_error_line("Spotify", exc))
        if spotify_state.get("items"):
            for result in spotify_state["items"]:
                result["score"] = round(_relevance(result, query, field), 1)
            spotify_state["items"].sort(
                key=lambda row: -row.get("score", 0))
            spotify_state["items"] = spotify_state["items"][:limit]
            spotify_state["total"] = len(spotify_state["items"])

    return {
        "query": query,
        "field": field,
        "tried": tried,
        "own": merged,
        "accounts": accounts,
        "library": library,
        "videos": videos,
        "stremio": stremio_rows,
        "epic": epic_rows,
        "youtube": youtube_state,
        "hoopla": hoopla_links(query) if "hoopla" in sources else None,
        "spotify": spotify_state,
        "errors": errors,
    }
