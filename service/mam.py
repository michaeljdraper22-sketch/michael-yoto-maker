"""MyAnonamouse (MAM) client.

Ported from an earlier audiobook project (`src/mam.py`). Everything here is built
and offline-tested, but NOT yet live-verified: the account application
was still in process at port time. When the credentials land in
Settings, the flow is:

    login (username/password [+ PIN if 2FA]) -> session cookie mam_id ->
    search via the JSON API /api/tor/js_search -> pick a torrent id ->
    download the .torrent bytes (login-gated) -> parse locally:
    info-hash = sha1 of the RAW bencoded info dict -> magnet with the
    torrent's own trackers -> the debrid layer takes over, identical to
    the AudioBookBay path.

Why hash the raw slice instead of re-encoding: bencode dicts have no
canonical key order guarantee across encoders — re-encoding the info
dict can change a single byte and produce a WRONG hash that no debrid
service will ever find. The decoder below tracks byte spans and the
hash runs over the exact original bytes.

API shapes follow MAM's documented JSON search endpoint and the login
form used by mainstream indexers (Jackett's MAM definition); field
spellings are parsed defensively so small upstream renames degrade to
empty strings instead of crashes. Run probe_mam_live.py against the
real account to pin the shapes before trusting them.
"""

from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import parse_qs, quote, urlsplit

log = logging.getLogger(__name__)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0 Safari/537.36 MichaelYotoMaker/0.1")
_TIMEOUT = 25
BASE = "https://www.myanonamouse.net"


def torrent_id_from_url(text: str) -> str:
    """The numeric torrent id when the user pasted a MAM link ('' for an
    ordinary search query). Accepts the human page (/t/123456, with or
    without a trailing title), torrents.php?torrentid=… and
    download.php?tid=…. Requires the myanonamouse.net host so a random
    URL with a similar query string is never mistaken for one."""
    raw = str(text or "").strip()
    if not re.match(r"^https?://", raw, re.IGNORECASE):
        return ""
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if host != "myanonamouse.net" and not host.endswith(".myanonamouse.net"):
        return ""
    match = re.search(r"/t/(\d+)", parts.path)
    if match:
        return match.group(1)
    for key in ("tid", "torrentid", "torrent_id", "id"):
        values = parse_qs(parts.query).get(key) or []
        if values and str(values[0]).isdigit():
            return str(values[0])
    return ""



class MamError(Exception):
    """Site unreachable, not logged in, or the response didn't match the
    expected shape (message never contains credentials)."""


# ------------------------------------------------------------- bencode

def _bdecode(data: bytes, pos: int = 0):
    """Decode one bencode value at ``pos``; returns (value, end_pos).
    Values are bytes/ints/lists/dicts (bytes keys). Raises ValueError
    on malformed input."""
    c = data[pos:pos + 1]
    if c == b"i":
        end = data.index(b"e", pos)
        return int(data[pos + 1:end]), end + 1
    if c.isdigit():
        colon = data.index(b":", pos)
        length = int(data[pos:colon])
        start = colon + 1
        return data[start:start + length], start + length
    if c == b"l":
        pos += 1
        out = []
        while data[pos:pos + 1] != b"e":
            value, pos = _bdecode(data, pos)
            out.append(value)
        return out, pos + 1
    if c == b"d":
        pos += 1
        out = {}
        while data[pos:pos + 1] != b"e":
            key, pos = _bdecode(data, pos)
            value, pos = _bdecode(data, pos)
            out[key] = value
        return out, pos + 1
    raise ValueError("bad bencode at %d" % pos)


def _bdecode_span(data: bytes, pos: int = 0):
    """Like _bdecode but also returns the value's byte span: (value,
    end_pos, value_start_pos) — the span is what makes exact-slice
    hashing possible."""
    c = data[pos:pos + 1]
    if c == b"i":
        end = data.index(b"e", pos)
        return int(data[pos + 1:end]), end + 1, pos
    if c.isdigit():
        colon = data.index(b":", pos)
        length = int(data[pos:colon])
        start = colon + 1
        return data[start:start + length], start + length, pos
    if c == b"l":
        value_start = pos
        pos += 1
        out = []
        while data[pos:pos + 1] != b"e":
            elem, pos, _es = _bdecode_span(data, pos)
            out.append(elem)
        return out, pos + 1, value_start
    if c == b"d":
        value_start = pos
        pos += 1
        out = {}
        while data[pos:pos + 1] != b"e":
            key, k_end, _ks = _bdecode_span(data, pos)
            value, pos, _vs = _bdecode_span(data, k_end)
            out[key] = value
        return out, pos + 1, value_start
    raise ValueError("bad bencode at %d" % pos)


def torrent_info_hash(torrent_bytes: bytes) -> str:
    """The v1 info-hash: sha1 over the RAW bencoded ``info`` value of
    the top-level metainfo dict — byte-exact, never re-encoded."""
    top, _end, _start = _bdecode_span(torrent_bytes, 0)
    if not isinstance(top, dict) or b"info" not in top:
        raise ValueError("not a torrent file (no info dict)")
    c = torrent_bytes[:1]
    if c != b"d":
        raise ValueError("torrent does not start with a dict")
    # walk top-level keys to the 'info' value's exact slice
    pos = 1
    while pos < len(torrent_bytes):
        if torrent_bytes[pos:pos + 1] == b"e":
            break
        key, k_end, _ks = _bdecode_span(torrent_bytes, pos)
        value, v_end, v_start = _bdecode_span(torrent_bytes, k_end)
        if key == b"info":
            return hashlib.sha1(
                torrent_bytes[v_start:v_end]).hexdigest()
        pos = v_end
    raise ValueError("info key not found")


def torrent_trackers(torrent: dict):
    """announce + announce-list URLs (deduped, ordered)."""
    out = []
    if torrent.get(b"announce"):
        url = torrent[b"announce"]
        if isinstance(url, bytes):
            url = url.decode("utf-8", "replace")
        if url and url not in out:
            out.append(url)
    for tier in torrent.get(b"announce-list") or []:
        for url in tier or []:
            if isinstance(url, bytes):
                url = url.decode("utf-8", "replace")
            if url and url not in out:
                out.append(url)
    return out


def magnet_from_torrent(torrent_bytes: bytes, display_name: str = ""):
    """(info_hash, magnet) for a .torrent file's bytes."""
    info_hash = torrent_info_hash(torrent_bytes)
    torrent, _e, _s = _bdecode_span(torrent_bytes, 0)
    magnet = "magnet:?xt=urn:btih:" + info_hash
    name = display_name
    try:
        raw_name = torrent.get(b"info", {}).get(b"name", b"")
        name = name or raw_name.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        pass
    if name:
        magnet += "&dn=" + quote(str(name)[:120])
    for tr in torrent_trackers(torrent):
        magnet += "&tr=" + quote(tr, safe="")
    return info_hash, magnet


# ------------------------------------------------------------- client

class MyAnonamouse:
    def __init__(self, session=None):
        if session is None:
            import requests
            session = requests.Session()
        self.session = session
        self.logged_in_user = ""

    # -- auth -------------------------------------------------------

    def is_logged_in(self) -> bool:
        try:
            return any(str(c.name).lower() == "mam_id"
                       for c in self.session.cookies)
        except Exception:  # noqa: BLE001
            return False

    def login(self, username: str, password: str, pin: str = "") -> bool:
        """Web login (username + password + optional 2FA PIN), staying
        logged in via the mam_id cookie. Credentials never enter any
        log line."""
        data = {"username": username or "", "password": password or "",
                "keeplogged": "1"}
        if pin:
            data["pin"] = pin          # MAM's optional 2FA field
        try:
            resp = self.session.post(
                BASE + "/login.php", data=data,
                headers={"User-Agent": USER_AGENT,
                         "Referer": BASE + "/login.php"},
                timeout=_TIMEOUT, allow_redirects=True)
        except Exception as exc:  # noqa: BLE001
            raise MamError("mam: login unreachable: %s"
                           % exc.__class__.__name__) from None
        if self.is_logged_in():
            self.logged_in_user = username or ""
            log.info("mam: logged in")
            return True
        low = (resp.text or "")[:4000].lower()
        if "pin" in low and "two" in low:
            raise MamError("mam: 2FA PIN required — set it in Settings")
        log.info("mam: login rejected")
        return False

    # -- search -----------------------------------------------------

    @staticmethod
    def _author_of(entry: dict) -> str:
        """author_info rides in as HTML anchor(s); plain text fallback."""
        raw = str(entry.get("author_info") or entry.get("author") or "")
        names = re.findall(r">([^<>]{2,60})<", raw)
        return ", ".join(n.strip() for n in names if n.strip()) or \
            re.sub(r"<[^>]+>", " ", raw).strip()

    def parse_search(self, body) -> list:
        """Books from a /api/tor/js_search response body (dict or bare
        list under 'data'). Defensive field spellings — see module
        docstring about live-verification being pending."""
        rows = body.get("data") if isinstance(body, dict) else body
        if not isinstance(rows, list):
            return []
        books = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            tid = entry.get("id") or entry.get("torrent_id")
            if tid is None:
                continue
            fmt = str(entry.get("extension")
                      or entry.get("filetype") or "").lower().lstrip(".")
            size = entry.get("size") or 0
            try:
                mb = int(size) / (1 << 20)
                size = ("%d MB" % mb) if mb >= 1024 else \
                    ("%d KB" % (int(size) / (1 << 10)))
            except (TypeError, ValueError):
                size = str(size or "")
            books.append({
                "key": "",                  # hash arrives with the .torrent
                "title": str(entry.get("title") or entry.get("name") or ""),
                "author": self._author_of(entry),
                "url": BASE + "/t/%s" % tid,   # the human page
                "format": fmt.upper(),
                "size": str(size),
                "posted": str(entry.get("added") or ""),
                "source": "mam",
                "site_id": str(tid),
            })
        return books

    def search(self, query: str):
        """Search torrents (logged in). Raises MamError when the session
        is missing — MAM's API is member-only."""
        if not self.is_logged_in():
            raise MamError("mam: not logged in")
        params = {
            "tor[text]": query or "",
            "tor[srchIn][title]": "true",
            "tor[srchIn][author]": "true",
            "description": "", "tor[cat][]": "",
        }
        try:
            resp = self.session.get(
                BASE + "/api/tor/js_search", params=params,
                headers={"User-Agent": USER_AGENT,
                         "Referer": BASE + "/tor/browse.php"},
                timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            raise MamError("mam: search unreachable: %s"
                           % exc.__class__.__name__) from None
        try:
            return self.parse_search(resp.json())
        except ValueError:
            raise MamError("mam: search returned non-JSON "
                           "(session expired?)") from None

    # -- detail -> magnet --------------------------------------------

    @staticmethod
    def _clean_title(raw: str) -> str:
        text = re.sub(r"<[^>]+>", " ", raw or "")
        for ent, ch in (("&amp;", "&"), ("&#39;", "'"), ("&#8217;", "'"),
                        ("&quot;", '"'), ("&nbsp;", " ")):
            text = text.replace(ent, ch)
        text = re.sub(r"\s+", " ", text).strip()
        # "<book> :: My Anonamouse" / "<book> - My Anonamouse"
        text = re.sub(r"\s*(?:::|\|)\s*my\s*anonamouse.*$", "", text,
                      flags=re.IGNORECASE)
        text = re.sub(r"\s*[-–]\s*my\s*anonamouse.*$", "", text,
                      flags=re.IGNORECASE)
        text = re.sub(r"^my\s*anonamouse\s*[-–:|]\s*", "", text,
                      flags=re.IGNORECASE)
        return text.strip(" -–|:")

    def _torrent_title(self, site_id: str) -> str:
        """Best-effort display title from the torrent's human page —
        a pasted link carries an id but no title, and the .torrent's
        internal name is often just the folder name."""
        try:
            resp = self.session.get(
                BASE + "/t/" + site_id,
                headers={"User-Agent": USER_AGENT,
                         "Referer": BASE + "/tor/browse.php"},
                timeout=_TIMEOUT)
        except Exception:  # noqa: BLE001 - title is cosmetic
            return ""
        page = resp.text or ""
        patterns = (
            r'<h1[^>]*>(.*?)</h1>',
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title',
            r'<title[^>]*>(.*?)</title>',
        )
        for pattern in patterns:
            match = re.search(pattern, page, re.IGNORECASE | re.DOTALL)
            if match:
                title = self._clean_title(match.group(1))
                if title:
                    return title
        return ""

    def detail(self, book: dict):
        """Fetch the login-gated .torrent for the book's MAM id and
        finish the book dict: key (info-hash) + magnet + display
        fields."""
        if not self.is_logged_in():
            raise MamError("mam: not logged in")
        site_id = str(book.get("site_id") or "")
        if not site_id:
            raise MamError("mam: book carries no MAM torrent id")
        try:
            resp = self.session.get(
                BASE + "/tor/download.php",
                params={"tid": site_id},
                headers={"User-Agent": USER_AGENT,
                         "Referer": BASE + "/t/" + site_id},
                timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            raise MamError("mam: torrent fetch unreachable: %s"
                           % exc.__class__.__name__) from None
        body = resp.content or b""
        if not body.startswith(b"d") or b"info" not in body[:4000]:
            raise MamError("mam: download.php did not return a torrent "
                           "(session expired or id invalid)")
        info_hash, magnet = magnet_from_torrent(body, book.get("title") or "")
        book = dict(book)
        book["key"] = info_hash
        book["magnet"] = magnet
        if not str(book.get("title") or "").strip():
            book["title"] = self._torrent_title(site_id)
        book["url"] = book.get("url") or (BASE + "/t/" + site_id)
        return book
