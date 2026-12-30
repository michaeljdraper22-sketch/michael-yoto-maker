"""Reference-art research and safe image capture for tool-using agents (DeepSeek etc.).

This replaces the retired local icon critic. It is deliberately a set of
tools, not another model: search public image sources, inspect a web page, fetch
the full-size candidate locally, make a contact sheet for visual review, and
optionally attach one picture to an Icon Lab project as a reference.

All searches return candidate IDs and provenance. Nothing is attached,
generated, approved, or published without an explicit tool call from the agent.
The network layer only talks to public HTTP(S) destinations and caps downloads.
"""

from __future__ import annotations

import hashlib
import html
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import appinfo

USER_AGENT = "MichaelYotoMaker-ArtResearch/1.0 (+https://github.com/michaeljdraper22-sketch/michael-yoto-maker)"
MAX_RESULTS = 30
MAX_DOWNLOAD_BYTES = 24 * 1024 * 1024
MAX_PAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_PIXELS = 60_000_000
TIMEOUT = 22
PROVIDERS = ("all", "wikimedia", "open-library", "google-books", "google-images", "web-images")
_INDEX_LOCK = threading.RLock()


class ResearchError(RuntimeError):
    """A user-readable research-tool failure."""


def data_root() -> Path:
    override = str(os.environ.get("ART_RESEARCH_DATA") or "").strip()
    return Path(override).expanduser() if override else appinfo.data_dir() / "art-research"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _clean(text: Any, limit: int = 800) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))
    return " ".join(value.split())[:limit]


def _clean_url(url: str) -> str:
    """Drop campaign-only query parameters without damaging signed image URLs."""
    url = html.unescape(str(url or "").strip())
    if not url:
        return ""
    try:
        p = urllib.parse.urlsplit(url)
        pairs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_")]
        return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(pairs), ""))
    except Exception:
        return url


def _candidate_id(provider: str, url: str) -> str:
    return "art-" + hashlib.sha1((provider + "|" + _clean_url(url)).encode("utf-8")).hexdigest()[:12]


def _assert_public_url(url: str) -> None:
    """Reject non-HTTP schemes and local/private network targets before fetching."""
    u = urllib.parse.urlsplit(str(url or ""))
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ResearchError("Only public http(s) image/page URLs are allowed.")
    if os.environ.get("ART_RESEARCH_ALLOW_PRIVATE") == "1":
        return
    host = u.hostname.strip("[]")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ResearchError("Could not resolve %s for a safe fetch: %s" % (host, exc)) from exc
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if not ip.is_global:
            raise ResearchError("Refusing private, loopback, or reserved network destination: %s" % host)


def _safe_get(url: str, *, timeout: int = TIMEOUT, stream: bool = False):
    """GET with manual redirect handling so every hop passes the public-URL check."""
    current = str(url or "")
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    for _ in range(6):
        _assert_public_url(current)
        try:
            r = requests.get(current, headers=headers, timeout=timeout, stream=stream,
                             allow_redirects=False)
        except requests.RequestException as exc:
            raise ResearchError("Network fetch failed for %s: %s" % (urllib.parse.urlsplit(current).hostname, exc)) from exc
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            nxt = urllib.parse.urljoin(current, r.headers["Location"])
            try:
                r.close()
            except Exception:
                pass
            current = nxt
            continue
        return r, current
    raise ResearchError("Too many redirects while fetching the image.")


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.in_title = False
        self.meta: dict[str, str] = {}
        self.images: list[dict[str, str]] = []

    def handle_starttag(self, tag, attrs):
        d = {str(k).lower(): str(v or "") for k, v in attrs}
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (d.get("property") or d.get("name") or "").lower()
            if key and d.get("content"):
                self.meta[key] = d["content"]
        elif tag == "img":
            src = (d.get("src") or d.get("data-src") or d.get("data-original") or
                   d.get("data-lazy-src") or "").strip()
            if src:
                self.images.append({"url": src, "alt": d.get("alt") or d.get("title") or "",
                                    "width": d.get("width") or "", "height": d.get("height") or ""})
        elif tag == "link" and "image_src" in (d.get("rel") or "").lower() and d.get("href"):
            self.meta.setdefault("image_src", d["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def _register(idx: dict, candidate: dict, query: str = "") -> dict:
    cid = candidate["candidateId"]
    old = idx.get(cid) or {}
    merged = dict(old)
    merged.update(candidate)
    if not merged.get("firstSeen"):
        merged["firstSeen"] = _now()
    if query:
        merged["lastQuery"] = query
        merged.setdefault("queries", [])
        if query not in merged["queries"]:
            merged["queries"] = (merged["queries"] + [query])[-8:]
    idx[cid] = merged
    return merged


def _read_index() -> dict:
    p = data_root() / "candidates.json"
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_index(idx: dict) -> None:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / ("candidates.%s.tmp" % secrets.token_hex(3))
    tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, root / "candidates.json")


def get_candidate(candidate_id: str) -> dict:
    cid = str(candidate_id or "").strip()
    with _INDEX_LOCK:
        idx = _read_index()
    if cid not in idx:
        raise ResearchError("Unknown art candidate %r. Search first and use its candidateId." % cid)
    return idx[cid]


def _candidate(provider: str, *, title: str, image_url: str, thumbnail_url: str = "",
               page_url: str = "", description: str = "", author: str = "",
               license: str = "", width: Any = None, height: Any = None,
               date: str = "", mime: str = "") -> dict:
    image_url = _clean_url(image_url)
    if not image_url:
        raise ResearchError("Provider returned no image URL.")
    def _int(v):
        try:
            return int(float(v))
        except Exception:
            return None
    out = {
        "candidateId": _candidate_id(provider, image_url),
        "provider": provider,
        "title": _clean(title, 300) or "Untitled image",
        "imageUrl": image_url,
        "thumbnailUrl": _clean_url(thumbnail_url) or image_url,
        "pageUrl": _clean_url(page_url),
        "description": _clean(description, 800),
        "author": _clean(author, 300),
        "license": _clean(license, 300),
        "width": _int(width),
        "height": _int(height),
        "date": _clean(date, 100),
        "mime": str(mime or ""),
        "foundAt": _now(),
    }
    return out


def _search_wikimedia(query: str, limit: int) -> list[dict]:
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "search", "gsrsearch": ("filetype:bitmap " + query)[:500],
        "gsrnamespace": "6", "gsrlimit": str(min(50, max(limit * 2, limit))),
        "prop": "imageinfo", "iiprop": "url|size|extmetadata|mime", "iiurlwidth": "1400",
    }
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", params=params,
                         headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ResearchError("Wikimedia Commons request failed: %s" % exc) from exc
    if r.status_code != 200:
        raise ResearchError("Wikimedia Commons returned HTTP %s." % r.status_code)
    try:
        data = r.json()
    except Exception as exc:
        raise ResearchError("Wikimedia Commons returned invalid JSON.") from exc
    out = []
    for page in (data.get("query") or {}).get("pages") or []:
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        ii = infos[0]
        meta = ii.get("extmetadata") or {}
        def mv(key):
            return _clean((meta.get(key) or {}).get("value") or "")
        title = str(page.get("title") or "")
        if title.lower().startswith("file:"):
            title = title[5:]
        try:
            out.append(_candidate(
                "wikimedia", title=title, image_url=ii.get("url") or "",
                thumbnail_url=ii.get("thumburl") or ii.get("url") or "",
                page_url=ii.get("descriptionurl") or ("https://commons.wikimedia.org/wiki/" + urllib.parse.quote(str(page.get("title") or "").replace(" ", "_"))),
                description=mv("ImageDescription"),
                author=mv("Artist") or mv("Credit"),
                license=mv("LicenseShortName") or mv("UsageTerms") or mv("LicenseUrl"),
                width=ii.get("width"), height=ii.get("height"), date=mv("DateTimeOriginal"),
                mime=ii.get("mime") or "",
            ))
        except ResearchError:
            continue
        if len(out) >= limit:
            break
    return out


def _search_openlibrary(query: str, limit: int) -> list[dict]:
    params = {"q": query, "limit": str(min(50, limit)), "fields": "key,title,author_name,cover_i,first_publish_year,publisher"}
    try:
        r = requests.get("https://openlibrary.org/search.json", params=params,
                         headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ResearchError("Open Library request failed: %s" % exc) from exc
    if r.status_code != 200:
        raise ResearchError("Open Library returned HTTP %s." % r.status_code)
    try:
        docs = r.json().get("docs") or []
    except Exception as exc:
        raise ResearchError("Open Library returned invalid JSON.") from exc
    out = []
    for doc in docs:
        cover = doc.get("cover_i")
        if not cover:
            continue
        out.append(_candidate(
            "open-library", title=doc.get("title") or "", image_url="https://covers.openlibrary.org/b/id/%s-L.jpg?default=false" % cover,
            thumbnail_url="https://covers.openlibrary.org/b/id/%s-M.jpg?default=false" % cover,
            page_url="https://openlibrary.org" + str(doc.get("key") or ""),
            author=", ".join(doc.get("author_name") or []),
            width=0, height=0, date=str(doc.get("first_publish_year") or ""),
            description="Open Library cover. Publisher/cover rights may apply; use as a research lead and verify before reuse.",
            license="Check publisher/edition rights; not assumed open",
        ))
        if len(out) >= limit:
            break
    return out


def _search_google_books(query: str, limit: int) -> list[dict]:
    params = {"q": query, "maxResults": str(min(40, limit)), "printType": "books"}
    key = os.environ.get("GOOGLE_BOOKS_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if key:
        params["key"] = key
    try:
        r = requests.get("https://www.googleapis.com/books/v1/volumes", params=params,
                         headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ResearchError("Google Books request failed: %s" % exc) from exc
    if r.status_code == 429:
        raise ResearchError("Google Books is rate-limiting this machine (HTTP 429). Add GOOGLE_BOOKS_API_KEY, or use Wikimedia/Open Library.")
    if r.status_code != 200:
        raise ResearchError("Google Books returned HTTP %s." % r.status_code)
    try:
        items = r.json().get("items") or []
    except Exception as exc:
        raise ResearchError("Google Books returned invalid JSON.") from exc
    out = []
    for item in items:
        v = item.get("volumeInfo") or {}
        links = v.get("imageLinks") or {}
        url = links.get("extraLarge") or links.get("large") or links.get("medium") or links.get("thumbnail") or links.get("smallThumbnail") or ""
        if not url:
            continue
        url = url.replace("http://", "https://")
        out.append(_candidate(
            "google-books", title=v.get("title") or "", image_url=url,
            thumbnail_url=links.get("thumbnail") or links.get("smallThumbnail") or url,
            page_url=v.get("infoLink") or ("https://books.google.com/books?id=" + str(item.get("id") or "")),
            description=v.get("description") or "", author=", ".join(v.get("authors") or []),
            width=0, height=0, date=v.get("publishedDate") or "",
            license="Check publisher/edition rights; not assumed open",
        ))
        if len(out) >= limit:
            break
    return out


def _search_google_images(query: str, limit: int) -> list[dict]:
    key = os.environ.get("GOOGLE_CSE_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    cx = os.environ.get("GOOGLE_CSE_CX") or os.environ.get("GOOGLE_CSE_ID")
    if not key or not cx:
        raise ResearchError("Google Images needs a Google Programmable Search key + engine ID: set GOOGLE_CSE_API_KEY and GOOGLE_CSE_CX.")
    out = []
    start = 1
    while len(out) < limit and start <= 91:
        params = {"key": key, "cx": cx, "q": query, "searchType": "image", "num": str(min(10, limit - len(out))), "start": start}
        try:
            r = requests.get("https://www.googleapis.com/customsearch/v1", params=params, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise ResearchError("Google Images request failed: %s" % exc) from exc
        if r.status_code != 200:
            raise ResearchError("Google Images returned HTTP %s: %s" % (r.status_code, _clean(getattr(r, "text", ""), 240)))
        items = r.json().get("items") or []
        if not items:
            break
        for item in items:
            im = item.get("image") or {}
            try:
                out.append(_candidate(
                    "google-images", title=item.get("title") or "", image_url=item.get("link") or im.get("thumbnailLink") or "",
                    thumbnail_url=im.get("thumbnailLink") or item.get("link") or "", page_url=im.get("contextLink") or item.get("link") or "",
                    width=im.get("width"), height=im.get("height"), mime=im.get("type") or "",
                    license="Verify rights with the source page; Google Images is an index, not a licence.",
                    description=item.get("snippet") or "",
                ))
            except ResearchError:
                continue
        start += 10
        if len(items) < 10:
            break
    return out[:limit]


def _search_web_images(query: str, limit: int) -> list[dict]:
    try:
        from ddgs import DDGS
    except Exception as exc:
        raise ResearchError("General web-image search needs the optional ddgs package (pip install ddgs): %s" % exc) from exc
    try:
        rows = DDGS(timeout=15).images(query, max_results=limit)
    except Exception as exc:
        raise ResearchError("General web-image search returned no results or was rate-limited: %s" % exc) from exc
    out = []
    for row in rows or []:
        try:
            out.append(_candidate(
                "web-images", title=row.get("title") or "", image_url=row.get("image") or "",
                thumbnail_url=row.get("thumbnail") or row.get("image") or "", page_url=row.get("url") or "",
                width=row.get("width"), height=row.get("height"),
                mime="", description="General web image; verify it depicts the right subject/edition and check reuse rights.",
                license="Unknown web rights; verify with the source page. Use for research/inspiration or licensed reuse only.",
            ))
        except ResearchError:
            continue
        if len(out) >= limit:
            break
    return out


_PROVIDER_FUNCTIONS = {
    "wikimedia": _search_wikimedia,
    "open-library": _search_openlibrary,
    "google-books": _search_google_books,
    "google-images": _search_google_images,
    "web-images": _search_web_images,
}


def search_art(query: str, *, provider: str = "all", limit: int = 12) -> dict:
    """Search for reference art. Returns persistent candidate IDs, not attachments."""
    q = " ".join(str(query or "").split())[:500]
    if not q:
        raise ResearchError("Give an artwork/image search query.")
    try:
        limit = max(1, min(MAX_RESULTS, int(limit)))
    except Exception as exc:
        raise ResearchError("limit must be a whole number from 1 to 30.") from exc
    provider = str(provider or "all").strip().lower()
    if provider not in PROVIDERS:
        raise ResearchError("Unknown provider %r. Choose: %s." % (provider, ", ".join(PROVIDERS)))
    names = list(_PROVIDER_FUNCTIONS) if provider == "all" else [provider]
    if provider == "all" and not ((os.environ.get("GOOGLE_CSE_API_KEY") or os.environ.get("GOOGLE_API_KEY")) and (os.environ.get("GOOGLE_CSE_CX") or os.environ.get("GOOGLE_CSE_ID"))):
        names = [n for n in names if n != "google-images"]
    errors: dict[str, str] = {}
    grouped: dict[str, list[dict]] = {}
    for name in names:
        try:
            grouped[name] = _PROVIDER_FUNCTIONS[name](q, limit)
        except ResearchError as exc:
            errors[name] = str(exc)
            grouped[name] = []
        except Exception as exc:  # provider failure must not break the other tools
            errors[name] = "%s: %s" % (type(exc).__name__, exc)
            grouped[name] = []
    # Round-robin keeps a mixed result (open art + covers + general web), not
    # one provider filling the whole list.
    results = []
    seen = set()
    pos = 0
    while len(results) < limit:
        any_left = False
        for name in names:
            rows = grouped.get(name) or []
            if pos < len(rows):
                any_left = True
                cand = rows[pos]
                if cand["imageUrl"] and cand["candidateId"] not in seen:
                    seen.add(cand["candidateId"])
                    results.append(cand)
                    if len(results) >= limit:
                        break
        if not any_left:
            break
        pos += 1
    search_id = "search-" + time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    with _INDEX_LOCK:
        idx = _read_index()
        for cand in results:
            _register(idx, cand, q)
        _write_index(idx)
        runs = data_root() / "searches"
        runs.mkdir(parents=True, exist_ok=True)
        (runs / (search_id + ".json")).write_text(json.dumps({"searchId": search_id, "query": q, "provider": provider, "createdAt": _now(), "results": results, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True, "searchId": search_id, "query": q, "provider": provider,
        "results": results, "errors": errors,
        "next": "Visually inspect candidates (art_fetch / art_contact_sheet), then attach only the relevant, verified one with iconlab_attach_art.",
    }


def web_search(query: str, *, limit: int = 8) -> dict:
    """General web/search-engine text research for page URLs and descriptions."""
    q = " ".join(str(query or "").split())[:500]
    if not q:
        raise ResearchError("Give a web search query.")
    limit = max(1, min(20, int(limit)))
    try:
        from ddgs import DDGS
        rows = DDGS(timeout=15).text(q, max_results=limit)
    except Exception as exc:
        raise ResearchError("Web search is temporarily unavailable or rate-limited: %s" % exc) from exc
    out = []
    for row in rows or []:
        out.append({"title": _clean(row.get("title") or "", 300), "url": _clean_url(row.get("href") or row.get("url") or ""), "snippet": _clean(row.get("body") or row.get("snippet") or "", 700), "source": _clean(row.get("source") or urllib.parse.urlsplit(row.get("href") or "").hostname or "", 120)})
    return {"ok": True, "query": q, "results": [x for x in out if x["url"]], "note": "Search results are leads only. Open/inspect the actual page and verify the image's source and reuse rights."}


def inspect_page(url: str, *, limit: int = 16) -> dict:
    """Read a public web page and return its title/description + image candidates."""
    _clean_u = _clean_url(url)
    limit = max(1, min(MAX_RESULTS, int(limit)))
    r, final_url = _safe_get(_clean_u, timeout=TIMEOUT, stream=True)
    try:
        if r.status_code != 200:
            raise ResearchError("Page returned HTTP %s." % r.status_code)
        ctype = str(r.headers.get("Content-Type") or "").lower()
        if ctype and "html" not in ctype and "xml" not in ctype:
            raise ResearchError("That URL is not an HTML page (Content-Type %s)." % ctype)
        chunks, total = [], 0
        for chunk in r.iter_content(65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_PAGE_BYTES:
                raise ResearchError("Page is larger than the 3 MB inspection limit.")
            chunks.append(chunk)
        text = b"".join(chunks).decode("utf-8", "replace")
    finally:
        try:
            r.close()
        except Exception:
            pass
    p = _PageParser()
    p.feed(text)
    title = _clean(p.title, 300)
    desc = _clean(p.meta.get("og:description") or p.meta.get("description") or p.meta.get("twitter:description") or "", 800)
    urls = []
    for key in ("og:image", "og:image:url", "twitter:image", "twitter:image:src", "image_src"):
        if p.meta.get(key):
            urls.append(urllib.parse.urljoin(final_url, p.meta[key]))
    for im in p.images:
        urls.append(urllib.parse.urljoin(final_url, im["url"]))
    uniq = []
    for u in urls:
        if u.startswith(("http://", "https://")) and u not in uniq:
            uniq.append(u)
    cands = []
    for i, u in enumerate(uniq[:limit]):
        try:
            cands.append(_candidate("web-page", title=(p.images[i]["alt"] if i < len(p.images) and p.images[i].get("alt") else title or "Image on " + urllib.parse.urlsplit(final_url).hostname), image_url=u, page_url=final_url, description=desc, license="Unknown web rights; verify with the page and original creator before reuse.", author=urllib.parse.urlsplit(final_url).hostname or ""))
        except ResearchError:
            continue
    with _INDEX_LOCK:
        idx = _read_index()
        for c in cands:
            _register(idx, c, "page:" + urllib.parse.urlsplit(final_url).hostname)
        _write_index(idx)
    return {"ok": True, "url": _clean_u, "finalUrl": final_url, "title": title, "description": desc, "images": cands, "note": "Image URLs are leads from the page. Fetch them, then inspect actual pixels for relevance and check rights."}


def _fetch_candidate_bytes(cand: dict) -> tuple[bytes, str, str, str]:
    """Fetch original image bytes, falling back to its thumbnail URL if needed."""
    last_error = None
    for field in ("imageUrl", "thumbnailUrl"):
        url = cand.get(field) or ""
        if not url or (field == "thumbnailUrl" and url == cand.get("imageUrl")):
            continue
        r = None
        try:
            r, final_url = _safe_get(url, timeout=30, stream=True)
            if r.status_code != 200:
                raise ResearchError("Image URL returned HTTP %s." % r.status_code)
            chunks, total = [], 0
            for chunk in r.iter_content(65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise ResearchError("Image is larger than the 24 MB research download limit.")
                chunks.append(chunk)
            data = b"".join(chunks)
            if not data:
                raise ResearchError("Image response was empty.")
            return data, final_url, str(r.headers.get("Content-Type") or ""), str(r.headers.get("Content-Length") or "")
        except ResearchError as exc:
            last_error = exc
        finally:
            if r is not None:
                try:
                    r.close()
                except Exception:
                    pass
    raise last_error or ResearchError("Candidate has no fetchable image URL.")


def download_candidate(candidate_id: str) -> dict:
    """Fetch one candidate, validate the pixels, and save original + canonical PNG locally."""
    cid = str(candidate_id or "").strip()
    with _INDEX_LOCK:
        idx = _read_index()
    if cid not in idx:
        raise ResearchError("Unknown art candidate %r. Search first." % cid)
    cand = idx[cid]
    root = data_root()
    png_path = root / "assets" / (cid + ".png")
    raw_dir = root / "assets" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    dl = cand.get("download") or {}
    if png_path.is_file() and dl:
        return {"ok": True, "candidateId": cid, "cached": True, **{k: dl.get(k) for k in ("localPath", "sha256", "originalPath", "originalSha256", "width", "height", "bytes", "finalUrl", "mime")}, "candidate": {k: cand.get(k) for k in ("provider", "title", "pageUrl", "author", "license", "imageUrl")}}
    raw_bytes, final_url, header_ct, _ = _fetch_candidate_bytes(cand)
    try:
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
        with Image.open(io.BytesIO(raw_bytes)) as im:
            fmt = (im.format or "").upper()
            im.load()
            width, height = im.size
            if width < 32 or height < 32:
                raise ResearchError("Image is too small to research/use usefully (%d×%d)." % (width, height))
            if width * height > MAX_IMAGE_PIXELS:
                raise ResearchError("Image has too many pixels (%d×%d); refusing a decompression-bomb-sized image." % (width, height))
            # Preserve original bytes + provenance; also write a canonical PNG
            # that Icon Lab can attach regardless of original WebP/AVIF/etc.
            ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp", "TIFF": ".tif"}.get(fmt, ".img")
            raw_path = raw_dir / (cid + ext)
            raw_path.write_bytes(raw_bytes)
            out = io.BytesIO()
            if im.mode in ("RGBA", "LA"):
                canon = im.convert("RGBA")
            else:
                canon = im.convert("RGB")
            canon.save(out, "PNG", optimize=True)
            png_bytes = out.getvalue()
            png_path.write_bytes(png_bytes)
            png2 = io.BytesIO(png_bytes)
            with Image.open(png2) as check:
                check.load()
                assert check.size == (width, height)
    except ResearchError:
        raise
    except Exception as exc:
        raise ResearchError("Downloaded bytes are not a usable image: %s" % exc) from exc
    dl = {
        "fetchedAt": _now(), "localPath": str(png_path), "sha256": hashlib.sha256(png_bytes).hexdigest(),
        "originalPath": str(raw_path), "originalSha256": hashlib.sha256(raw_bytes).hexdigest(),
        "width": width, "height": height, "bytes": len(png_bytes), "originalBytes": len(raw_bytes),
        "mime": "image/png", "originalMime": header_ct or mimetypes.guess_type(raw_path.name)[0] or "",
        "originalFormat": fmt, "finalUrl": final_url,
    }
    with _INDEX_LOCK:
        idx = _read_index()
        if cid in idx:
            idx[cid]["download"] = dl
            _write_index(idx)
    return {"ok": True, "candidateId": cid, "cached": False, **dl, "candidate": {k: cand.get(k) for k in ("provider", "title", "pageUrl", "author", "license", "imageUrl")}}


def contact_sheet(candidate_ids: list[str], *, columns: int = 4, thumb: int = 240) -> dict:
    """Download (if needed) candidates and build a numbered sheet for visual review."""
    ids = [str(x).strip() for x in candidate_ids if str(x).strip()]
    if not ids:
        raise ResearchError("Give one or more candidate IDs for the contact sheet.")
    ids = ids[:24]
    columns = max(1, min(6, int(columns)))
    thumb = max(96, min(420, int(thumb)))
    records = []
    for cid in ids:
        dl = download_candidate(cid)
        c = get_candidate(cid)
        records.append((cid, dl, c))
    rows = (len(records) + columns - 1) // columns
    pad, caption_h, cell_w = 16, 76, thumb + 12
    W = pad + columns * (cell_w + pad)
    H = pad + rows * (thumb + caption_h + pad)
    sheet = Image.new("RGB", (W, H), "#e8dfd0")
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 15)
        bold = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 16)
    except Exception:
        font = bold = ImageFont.load_default()
    labels = []
    for i, (cid, dl, c) in enumerate(records):
        col, row = i % columns, i // columns
        x, y = pad + col * (cell_w + pad), pad + row * (thumb + caption_h + pad)
        with Image.open(dl["localPath"]) as im:
            src = im.convert("RGB")
            fitted = ImageOps.contain(src, (thumb, thumb), Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (thumb, thumb), "#d8cbb8")
        tile.paste(fitted, ((thumb - fitted.width) // 2, (thumb - fitted.height) // 2))
        sheet.paste(tile, (x, y))
        draw.text((x + 2, y + thumb + 5), "%d · %s" % (i + 1, cid), fill="#241c21", font=bold)
        title = c.get("title") or "Untitled"
        while draw.textlength(title, font=font) > thumb - 2 and len(title) > 4:
            title = title[:-2]
        if title != (c.get("title") or "Untitled"):
            title += "…"
        draw.text((x + 2, y + thumb + 26), title, fill="#50463d", font=font)
        draw.text((x + 2, y + thumb + 46), "%s · %s×%s" % (c.get("provider") or "", dl.get("width"), dl.get("height")), fill="#766b5e", font=font)
        labels.append({"index": i + 1, "candidateId": cid, "title": c.get("title"), "provider": c.get("provider")})
    out_dir = data_root() / "sheets"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / ("sheet-" + secrets.token_hex(5) + ".jpg")
    sheet.save(dest, "JPEG", quality=92, optimize=True)
    return {"ok": True, "path": str(dest), "labels": labels, "count": len(labels), "note": "Inspect the sheet for relevance, wrong edition, watermark, text, or low quality before attaching anything."}


def _iconlab_api(method: str, path: str, **kwargs):
    base = str(os.environ.get("YOTO_MAKER_URL") or "http://127.0.0.1:8766").rstrip("/")
    try:
        return requests.request(method, base + path, timeout=45, **kwargs)
    except requests.RequestException as exc:
        raise ResearchError("Could not reach local Icon Lab at %s: %s" % (base, exc)) from exc


def list_projects() -> dict:
    r = _iconlab_api("GET", "/api/iconlab?quick=1")
    if r.status_code != 200:
        raise ResearchError("Icon Lab returned HTTP %s." % r.status_code)
    data = r.json()
    projects = []
    for p in data.get("projects") or []:
        projects.append({k: p.get(k) for k in ("id", "title", "collection", "state", "briefOrigin", "winnerCandidateId", "acceptedWinnerCandidateId", "quick", "references") if k in p})
    return {"ok": True, "projects": projects, "books": data.get("books") or []}


def attach_candidate(candidate_id: str, project_id: str, *, role: str = "character_likeness", importance: str = "inspiration_only", note: str = "") -> dict:
    """Attach a fetched image to an Icon Lab project through its real HTTP API."""
    cid = str(candidate_id or "").strip()
    pid = str(project_id or "").strip()
    if not pid:
        raise ResearchError("Give the Icon Lab project/chapter ID to attach the reference to.")
    dl = download_candidate(cid)
    c = get_candidate(cid)
    provenance = "Researched reference: %s · provider=%s · author=%s · licence=%s · source=%s" % (c.get("title"), c.get("provider"), c.get("author") or "unknown", c.get("license") or "verify rights", c.get("pageUrl") or c.get("imageUrl"))
    full_note = (str(note or "").strip() + "\n" + provenance).strip()[:2000]
    headers = {
        "Content-Type": "image/png",
        "X-Iconlab-Filename": urllib.parse.quote(cid + ".png"),
        "X-Iconlab-Role": role, "X-Iconlab-Importance": importance,
        "X-Iconlab-Note": urllib.parse.quote(full_note),
    }
    r = _iconlab_api("POST", "/api/iconlab/projects/%s/references" % urllib.parse.quote(pid), headers=headers, data=Path(dl["localPath"]).read_bytes())
    if r.status_code != 200:
        raise ResearchError("Icon Lab refused the reference (HTTP %s): %s" % (r.status_code, _clean(r.text, 500)))
    body = r.json()
    ref = body.get("reference") or {}
    return {"ok": True, "candidateId": cid, "projectId": pid, "referenceId": ref.get("id"), "role": ref.get("role"), "importance": ref.get("importance"), "sha256": ref.get("sha256"), "note": full_note, "warning": "This only adds a local reference. The caller must still edit the brief/reuse it explicitly; no winner or Yoto card was changed."}
