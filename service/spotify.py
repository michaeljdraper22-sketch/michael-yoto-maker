"""Spotify catalogue search and capture support.

Search uses Spotify's official Web API Client Credentials flow when a Client
ID/Secret is configured, or the signed-in Spotify web player session in the
app's browser profile when they are not. Capture is browser-based like
Hoopla: `spotify_capture` plays the item muted in a headless copy of that
signed-in profile and records the decoded audio into a normal Yoto card job.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import requests

from . import appinfo, config
from .search_utils import (
    author_matches,
    author_relevance,
    contains_all_words,
    normalize_search_field,
    normalize_words,
)

TOKEN_URL = "https://accounts.spotify.com/api/token"
SEARCH_URL = "https://api.spotify.com/v1/search"
WEB_SEARCH = "https://open.spotify.com/search"
SEARCH_TYPES = ("audiobook", "show", "episode", "album", "track")
KIND_LABEL = {
    "audiobook": "Audiobook",
    "show": "Podcast",
    "episode": "Podcast episode",
    "album": "Album",
    "track": "Track",
}

_TAG = re.compile(r"<[^>]+>")
_URL = re.compile(r"https?://\S+")
_TOKEN_LOCK = threading.Lock()
_TOKEN = ""
_TOKEN_EXPIRES = 0.0
_TOKEN_FINGERPRINT = ""


class SpotifyError(RuntimeError):
    """Spotify credentials, network or catalogue search failed."""


def _settings() -> dict:
    value = config.get("spotify", default={}) or {}
    return value if isinstance(value, dict) else {}


def _credentials() -> tuple[str, str]:
    settings = _settings()
    return (
        str(settings.get("clientId") or "").strip(),
        str(settings.get("clientSecret") or "").strip(),
    )


def configured() -> bool:
    client_id, client_secret = _credentials()
    return bool(client_id and client_secret)


def search_url(query) -> str:
    """The public Spotify search page for a title or author query."""
    text = " ".join(str(query or "").split())
    return WEB_SEARCH + ("/" + urllib.parse.quote(text, safe="") if text else "")


def empty_state(query="") -> dict:
    """Status shape returned even when Spotify is not connected."""
    return {
        "configured": configured(),
        "signedIn": False,
        "captureAvailable": capture_available(),
        "available": False,
        "items": [],
        "total": 0,
        "searchUrl": search_url(query),
        "error": "",
    }


def login_status() -> dict:
    """Is the dedicated app browser profile signed in to open.spotify.com?"""
    path = appinfo.library_profile_dir()
    profile_dir = path / "Default"
    cookies = profile_dir / "Network" / "Cookies"
    saved = profile_dir.is_dir() and cookies.is_file()
    signed_in = False
    if cookies.is_file():
        tmp = None
        try:
            import sqlite3

            tmp = tempfile.mkdtemp(prefix="yoto-spotify-cookie-")
            dest = os.path.join(tmp, "Cookies")
            shutil.copy2(cookies, dest)
            con = sqlite3.connect(dest)
            row = con.execute(
                "select count(*) from cookies where "
                "(host_key = 'open.spotify.com' or host_key like '%.spotify.com') "
                "and name in ('sp_dc', 'sp_key', 'sp_t', 'sp_dc_secure')"
            ).fetchone()
            signed_in = bool(row and row[0])
            con.close()
        except Exception:
            signed_in = False
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
    return {
        "profileDir": str(path),
        "profileSaved": profile_dir.is_dir(),
        "hasCookies": cookies.is_file(),
        "signedIn": signed_in,
        "configured": configured(),
    }


def capture_available() -> bool:
    """Spotify capture needs the same Edge/Chrome browser as Hoopla capture."""
    try:
        from . import hoopla

        return bool(hoopla._browser_candidates())
    except Exception:
        return False


def _clean(value) -> str:
    text = html.unescape(_TAG.sub(" ", str(value or "")))
    return " ".join(text.split())


def _names(values) -> list[str]:
    out: list[str] = []
    for value in values or []:
        if isinstance(value, dict):
            name = _clean(value.get("name"))
        else:
            name = _clean(value)
        if name and name not in out:
            out.append(name)
    return out


def _cover(item: dict, fallback=()) -> str:
    # Spotify lists images widest first. The smallest is enough for a 56px row.
    for images in (item.get("images") or [], fallback or []):
        urls = [
            str(image.get("url") or "")
            for image in images
            if isinstance(image, dict)
            and str(image.get("url") or "").startswith("https://")
        ]
        if urls:
            return urls[-1]
    return ""


def _spotify_link(item: dict, kind: str, ident: str) -> str:
    external = str((item.get("external_urls") or {}).get("spotify") or "")
    if external:
        try:
            parsed = urllib.parse.urlsplit(external)
            if (parsed.scheme == "https" and parsed.hostname == "open.spotify.com"
                    and not parsed.username and not parsed.password):
                return external
        except ValueError:
            pass
    return "https://open.spotify.com/%s/%s" % (
        kind, urllib.parse.quote(ident, safe=""))


def _normalise(kind: str, item: dict):
    """One API item -> the result-card shape used by Discover."""
    if not isinstance(item, dict):
        return None
    ident = str(item.get("id") or "").strip()
    title = _clean(item.get("name") or item.get("title"))
    if not ident or not title:
        return None

    creators: list[str] = []
    publisher = ""
    narrator = ""
    duration = 0.0
    subtitle = ""
    year = ""
    images_fallback = ()
    description = _clean(item.get("description")
                         or item.get("html_description") or "")

    if kind == "audiobook":
        creators = _names(item.get("authors"))
        narrator = ", ".join(_names(item.get("narrators")))
        publisher = _clean(item.get("publisher"))
        author = ", ".join(creators)
    elif kind in ("album", "track"):
        album = item.get("album") if kind == "track" else {}
        album = album if isinstance(album, dict) else {}
        creators = _names(item.get("artists") or album.get("artists"))
        author = ", ".join(creators)
        publisher = _clean(item.get("label") or album.get("label"))
        release = str(item.get("release_date")
                      or album.get("release_date") or "")
        year = release[:4] if re.fullmatch(r"\d{4}.*", release) else ""
        if kind == "track":
            subtitle = _clean(album.get("name"))
            images_fallback = album.get("images") or []
        try:
            duration = float(item.get("duration_ms") or 0) / 1000.0
        except (TypeError, ValueError):
            duration = 0.0
    elif kind == "show":
        publisher = _clean(item.get("publisher"))
        author = publisher
    else:  # episode
        show = item.get("show") if isinstance(item.get("show"), dict) else {}
        author = _clean(show.get("name")) or _clean(item.get("publisher"))
        publisher = _clean(show.get("publisher"))
        images_fallback = show.get("images") or []
        release = str(item.get("release_date") or "")
        year = release[:4] if re.fullmatch(r"\d{4}.*", release) else ""
        try:
            duration = float(item.get("duration_ms") or 0) / 1000.0
        except (TypeError, ValueError):
            duration = 0.0

    link = _spotify_link(item, kind, ident)
    label = KIND_LABEL.get(kind, kind.title())
    return {
        "id": f"spotify:{kind}:{ident}",
        "source": "spotify",
        "sourceId": f"{kind}:{ident}",
        "spotifyType": kind,
        "mediaType": label,
        "title": title,
        "subtitle": subtitle,
        "author": author,
        "creators": creators,
        "narrator": narrator,
        "publisher": publisher,
        "year": year,
        "duration": round(duration) if duration else 0,
        "chapters": 0,
        "cover": _cover(item, images_fallback),
        "license": "Spotify — open in Spotify to listen",
        "licenseUrl": link,
        "detailUrl": link,
        "deepLink": link,
        "description": description[:1200],
        "downloadable": False,
        "streamingOnly": True,
    }


def _title_score(title: str, query: str) -> float:
    wanted = normalize_words(query)
    value = normalize_words(title)
    if not wanted or not value:
        return 0.0
    if value == wanted:
        base = 100.0
    elif value.startswith(wanted):
        base = 84.0
    elif wanted in value:
        base = 68.0
    else:
        q_words = set(wanted.split())
        t_words = set(value.split())
        if q_words <= t_words:
            base = 58.0
        else:
            base = len(q_words & t_words) / max(1, len(q_words)) * 48.0
    extra = max(0, len(value) - len(wanted))
    return max(0.0, base - min(24.0, extra * 0.55))


def _row_score(row: dict, query: str, field: str) -> float:
    creator_scores = [
        author_relevance(name, query) for name in row.get("creators") or []
    ]
    if not creator_scores and row.get("author"):
        creator_scores = [author_relevance(row.get("author"), query)]
    creator_score = max(creator_scores, default=0.0)
    if field == "author":
        # Shows/episodes have no author credit in Spotify's API. They survive
        # the author filter only when the author's name is in the title or
        # publisher, so those visible words provide their author-mode score.
        return max(creator_score,
                   _title_score(row.get("title") or "", query),
                   _title_score(row.get("author") or "", query))
    return max(creator_score, _title_score(row.get("title") or "", query))


def _author_match(row: dict, query: str) -> bool:
    kind = row.get("spotifyType")
    if kind in ("audiobook", "album", "track"):
        return any(author_matches(name, query)
                   for name in row.get("creators") or [])
    return any(contains_all_words(value, query) for value in (
        row.get("title"), row.get("author"), row.get("publisher"),
    ) if value)


def _detail(body, status: int) -> str:
    """A short, URL-free explanation from either Spotify error shape."""
    if not isinstance(body, dict):
        return "HTTP %d" % status
    error = body.get("error")
    message = ""
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("status") or "")
    elif error:
        message = str(error)
    message = body.get("error_description") or message
    message = _URL.sub("", " ".join(str(message).split())).strip(" .:-")
    return message[:180] or ("HTTP %d" % status)


def _read_json(response):
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _token_request(client_id: str, client_secret: str):
    return requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
        headers={"Accept": "application/json"},
        timeout=15,
    )


def _catalog_request(token: str, params: dict):
    return requests.get(
        SEARCH_URL, params=params,
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/json"},
        timeout=20,
    )


def _token(force: bool = False) -> str:
    global _TOKEN, _TOKEN_EXPIRES, _TOKEN_FINGERPRINT
    client_id, client_secret = _credentials()
    if not client_id or not client_secret:
        raise SpotifyError("Spotify credentials are not configured.")
    fingerprint = hashlib.sha256(
        (client_id + "\0" + client_secret).encode("utf-8")).hexdigest()
    now = time.time()
    with _TOKEN_LOCK:
        if (not force and _TOKEN and _TOKEN_FINGERPRINT == fingerprint
                and now < _TOKEN_EXPIRES - 60):
            return _TOKEN
        try:
            response = _token_request(client_id, client_secret)
        except requests.RequestException as exc:
            raise SpotifyError(
                "Spotify sign-in could not be reached (%s)."
                % type(exc).__name__) from None
        body = _read_json(response)
        token = str(body.get("access_token") or "")
        if response.status_code != 200 or not token:
            detail = _detail(body, response.status_code)
            error_code = str(body.get("error") or "")
            if error_code == "invalid_client" or detail == "invalid_client":
                raise SpotifyError(
                    "Spotify rejected the Client ID or Client Secret. "
                    "Check them in Settings.")
            if response.status_code == 429:
                raise SpotifyError(
                    "Spotify rate-limited sign-in. Wait a moment and try again.")
            raise SpotifyError("Spotify sign-in failed (%s)." % detail)
        try:
            expires = float(body.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires = 3600.0
        _TOKEN = token
        _TOKEN_EXPIRES = now + max(60.0, expires)
        _TOKEN_FINGERPRINT = fingerprint
        return token


def _invalidate(token: str) -> None:
    global _TOKEN, _TOKEN_EXPIRES, _TOKEN_FINGERPRINT
    with _TOKEN_LOCK:
        if _TOKEN == token:
            _TOKEN = ""
            _TOKEN_EXPIRES = 0.0
            _TOKEN_FINGERPRINT = ""


def _market() -> str:
    value = str(_settings().get("market") or "US").strip().upper()
    return value if re.fullmatch(r"[A-Z]{2}", value) else "US"


def _catalog(query: str, per_type: int, market: str) -> dict:
    params = {
        "q": query,
        "type": ",".join(SEARCH_TYPES),
        "limit": str(per_type),
        "market": market,
    }
    token = _token()
    for attempt in range(2):
        try:
            response = _catalog_request(token, params)
        except requests.RequestException as exc:
            raise SpotifyError(
                "Spotify could not be reached (%s)."
                % type(exc).__name__) from None
        if response.status_code == 401 and attempt == 0:
            _invalidate(token)
            token = _token(force=True)
            continue
        if response.status_code == 200:
            return _read_json(response)
        body = _read_json(response)
        detail = _detail(body, response.status_code)
        if response.status_code == 429:
            raise SpotifyError(
                "Spotify rate limit reached. Wait a moment and try again.")
        if response.status_code == 401:
            raise SpotifyError(
                "Spotify authorization expired. Check the credentials in Settings.")
        if response.status_code == 403:
            raise SpotifyError(
                "Spotify refused the search for this app or market (%s)."
                % detail)
        raise SpotifyError("Spotify search failed (%s)." % detail)
    raise SpotifyError("Spotify search failed.")


_WEB_SEARCH_JS = r"""
(function () {
  function shown(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  }
  function clean(value) {
    return (value || '').replace(/\s+/g, ' ').trim();
  }
  function linesOf(el) {
    return (el.innerText || '').split(String.fromCharCode(10))
      .map(function (s) { return s.trim(); }).filter(Boolean);
  }
  var clickables = Array.from(document.querySelectorAll('button, a')).filter(shown);
  var login = clickables.some(function (b) {
    var t = clean(b.innerText || b.getAttribute('aria-label'));
    return /^(log in|sign in)$/i.test(t)
      || (b.getAttribute('data-testid') === 'login-button' && shown(b));
  });
  var kinds = {audiobook: 1, show: 1, episode: 1, album: 1, track: 1};
  var out = [], seen = {};
  document.querySelectorAll('a[href]').forEach(function (a) {
    var href = a.getAttribute('href') || '';
    var parts = href.split('/').filter(Boolean);
    if (parts.length !== 2 || !kinds[parts[0]] || seen[href]) return;
    if (!/^[A-Za-z0-9]+$/.test(parts[1])) return;
    seen[href] = 1;
    var alines = linesOf(a);
    var title = clean(alines[0] || a.getAttribute('aria-label') || '');
    if (!title) return;
    var card = a;
    var testid = '';
    var el = a;
    for (var i = 0; i < 6 && el; i++) {
      var t = el.getAttribute && el.getAttribute('data-testid');
      if (t && (t === 'top-result-card' || t === 'tracklist-row'
                || t === 'episode-row' || t === 'grid-container')) {
        card = el;
        testid = t;
        break;
      }
      el = el.parentElement;
    }
    var clines = linesOf(card);
    var author = '';
    var duration = '';
    if (testid === 'tracklist-row' || testid === 'episode-row') {
      for (var j = 0; j < clines.length; j++) {
        var s = clines[j];
        if (s === title) continue;
        if (/^\d{1,2}:\d{2}(?::\d{2})?$/.test(s)) { duration = s; continue; }
        if (!author && s.length < 120 && !/lyrics match|explicit/i.test(s)) author = s;
      }
    } else if (testid === 'top-result-card') {
      var secondary = card.querySelector('a[href^="/show/"], a[href^="/album/"], a[href^="/artist/"]');
      if (secondary) {
        var slines = linesOf(secondary);
        author = clean(slines[0] || '');
      }
      for (var k = 0; k < clines.length; k++) {
        if (/^\d{1,2}:\d{2}(?::\d{2})?$/.test(clines[k])) { duration = clines[k]; break; }
      }
    } else {
      var par = a.parentElement;
      var plines = par ? linesOf(par) : [];
      if (plines.length > 1 && plines[0] === title) author = clean(plines[1]);
    }
    var img = a.querySelector('img');
    if (!img && card) img = card.querySelector('img');
    out.push({
      href: href,
      kind: parts[0],
      id: parts[1],
      title: title.slice(0, 200),
      author: author.slice(0, 200),
      duration: duration,
      cover: img ? (img.getAttribute('src') || '') : ''
    });
  });
  var body = (document.body && document.body.innerText) || '';
  var ready = out.length > 0
    || /No results found|couldn.t find|didn.t match/i.test(body);
  return JSON.stringify({
    cards: out.slice(0, 60),
    ready: ready,
    login: login
  });
})()
"""


def _clean_meta(text) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", str(text or ""))).split())


def _parse_clock(text) -> float:
    value = str(text or "").strip()
    if not re.match(r"^\d{1,2}:\d{2}(?::\d{2})?$", value):
        return 0.0
    total = 0.0
    try:
        for part in value.split(":"):
            total = total * 60 + float(part)
    except ValueError:
        return 0.0
    return total


def _normalise_web_card(card: dict):
    if not isinstance(card, dict):
        return None
    kind = str(card.get("kind") or "").strip().lower()
    ident = str(card.get("id") or "").strip()
    title = _clean_meta(card.get("title"))
    if kind not in SEARCH_TYPES or not ident or not title:
        return None
    author = _clean_meta(card.get("author"))
    link = "https://open.spotify.com/%s/%s" % (
        kind, urllib.parse.quote(ident, safe=""))
    label = KIND_LABEL.get(kind, kind.title())
    duration = _parse_clock(card.get("duration"))
    cover = str(card.get("cover") or "")
    if not cover.startswith("https://"):
        cover = ""
    return {
        "id": f"spotify:{kind}:{ident}",
        "source": "spotify",
        "sourceId": f"{kind}:{ident}",
        "spotifyType": kind,
        "mediaType": label,
        "title": title,
        "subtitle": "",
        "author": author,
        "creators": [author] if author else [],
        "narrator": "",
        "publisher": "",
        "year": "",
        "duration": round(duration) if duration else 0,
        "chapters": 0,
        "cover": cover,
        "license": "Spotify — capture to a Yoto card",
        "licenseUrl": link,
        "detailUrl": link,
        "deepLink": link,
        "description": "",
        "downloadable": False,
        "streamingOnly": True,
    }


def _web_search_cards(query: str, timeout: float = 30.0) -> list[dict]:
    """Read Spotify's signed-in web search results in a headless browser."""
    from . import hoopla

    work = Path(tempfile.mkdtemp(prefix="yoto-spotify-search-"))
    profile = work / "profile"
    proc = None
    cdp = None
    try:
        try:
            hoopla._copy_profile(hoopla.library_profile(), profile, provider="Spotify")
        except hoopla.HooplaError as exc:
            raise SpotifyError(str(exc)) from None
        candidates = hoopla._browser_candidates()
        if not candidates:
            raise SpotifyError("Spotify search needs Microsoft Edge or Google Chrome on this PC.")
        last_error = None
        for browser in candidates:
            proc = None
            cdp = None
            try:
                proc, cdp, _port = hoopla._launch_browser(browser, profile)
                cdp.call("Page.enable")
                cdp.call("Runtime.enable")
                target = (WEB_SEARCH + "/"
                          + urllib.parse.quote(query, safe=""))
                cdp.call("Page.navigate", {"url": target})
                deadline = time.time() + timeout
                while time.time() < deadline:
                    try:
                        raw = cdp.js(_WEB_SEARCH_JS)
                        data = json.loads(raw) if raw else {}
                    except hoopla.HooplaError:
                        data = {}
                    if data.get("login"):
                        raise SpotifyError(
                            "Spotify is signed out — open Spotify sign-in in "
                            "Settings, sign in, then search again."
                        )
                    if data.get("ready"):
                        return data.get("cards") or []
                    cdp.pump(0.5)
                raise SpotifyError("Spotify search page timed out.")
            except SpotifyError:
                hoopla._close_browser(proc, cdp)
                proc = None
                cdp = None
                raise
            except Exception as exc:  # noqa: BLE001 - try the next browser
                last_error = exc
                hoopla._close_browser(proc, cdp)
                proc = None
                cdp = None
        raise SpotifyError("Spotify search failed: %s"
                           % (type(last_error).__name__ if last_error else "unknown"))
    finally:
        hoopla._close_browser(proc, cdp)
        shutil.rmtree(work, ignore_errors=True)


def web_search(query: str, limit: int = 24, field: str = "auto") -> dict:
    """Search through the signed-in Spotify web player (no API key needed)."""
    field = normalize_search_field(field)
    text = " ".join(str(query or "").split())
    state = empty_state(text)
    status = login_status()
    state["signedIn"] = bool(status.get("signedIn"))
    if not text or not state["signedIn"]:
        return state
    cards = _web_search_cards(text)
    rows: list[dict] = []
    seen: set[str] = set()
    for card in cards:
        row = _normalise_web_card(card)
        if not row or row["sourceId"] in seen:
            continue
        seen.add(row["sourceId"])
        rows.append(row)
    if field == "author":
        rows = [row for row in rows if _author_match(row, text)]
    for order, row in enumerate(rows):
        row["score"] = round(_row_score(row, text, field), 1)
        row["_order"] = order
    rows.sort(key=lambda row: (-row["score"], row["_order"]))
    try:
        overall = max(1, min(60, int(limit or 24)))
    except (TypeError, ValueError):
        overall = 24
    rows = rows[:overall]
    for row in rows:
        row.pop("_order", None)
    state["available"] = True
    state["items"] = rows
    state["total"] = len(rows)
    state["web"] = True
    return state


_ITEM_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_ITEM_URI_RE = re.compile(
    r"spotify:(audiobook|show|episode|album|track):([A-Za-z0-9]{1,64})", re.I)
_LINK_TOKEN_RE = re.compile(
    r"spotify:(?:audiobook|show|episode|album|track):[A-Za-z0-9]{1,64}"
    r"|https?://[^\s<>\"']+", re.I)
_SPOTIFY_HOSTS = ("open.spotify.com", "play.spotify.com")
_SHORT_LINK_HOSTS = ("spotify.link", "spoti.fi")


def _parse_item_url(url):
    raw = str(url or "").strip().rstrip(").,;]}>'\"")
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _SHORT_LINK_HOSTS):
        return {"short": raw}
    if not (host in _SPOTIFY_HOSTS or host.endswith(".spotify.com")):
        return None
    segments = [segment for segment in (parts.path or "").split("/") if segment]
    while segments and (segments[0].lower() == "embed"
                        or re.fullmatch(r"intl-[a-z]{2}", segments[0].lower())):
        segments.pop(0)
    if len(segments) < 2:
        return None
    kind = segments[0].lower()
    ident = segments[1]
    if kind not in SEARCH_TYPES or not re.fullmatch(r"[A-Za-z0-9]{1,64}", ident):
        return None
    return {
        "kind": kind, "id": ident,
        "url": "https://open.spotify.com/%s/%s" % (kind, ident),
    }


def _link_specs(text) -> list[dict]:
    raw = str(text or "")
    specs: list[dict] = []
    seen: set[tuple] = set()

    def add(spec) -> None:
        if not spec:
            return
        key = ("short", spec["short"]) if "short" in spec else (spec["kind"], spec["id"])
        if key in seen:
            return
        seen.add(key)
        specs.append(spec)

    # Scan with one token pattern so mixed links keep the order they were
    # pasted in (URIs first, then URLs, would reorder cards unexpectedly).
    for match in _LINK_TOKEN_RE.finditer(raw):
        token = match.group(0)
        uri = _ITEM_URI_RE.fullmatch(token)
        if uri:
            kind, ident = uri.group(1).lower(), uri.group(2)
            add({
                "kind": kind, "id": ident,
                "url": "https://open.spotify.com/%s/%s" % (kind, ident),
            })
        else:
            add(_parse_item_url(token))
    return specs


def looks_like_link(text) -> bool:
    """True when the text contains an open.spotify.com item link."""
    return bool(_link_specs(text))


def _resolve_short_link(url: str) -> dict:
    try:
        response = requests.get(
            url, allow_redirects=True, timeout=12,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        final = str(response.url or "")
    except requests.RequestException as exc:
        raise SpotifyError(
            "Spotify link could not be resolved (%s)."
            % type(exc).__name__) from None
    spec = _parse_item_url(final)
    if not spec or "kind" not in spec:
        raise SpotifyError("That Spotify link did not point to a playable item.")
    return spec


def _link_row(kind: str, ident: str, url: str) -> dict:
    title = ""
    cover = ""
    try:
        response = requests.get(
            "https://open.spotify.com/oembed",
            params={"url": url}, timeout=12,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                     "Accept": "application/json"})
        if response.status_code == 200:
            data = _read_json(response)
            title = _clean_meta(data.get("title"))
            thumb = str(data.get("thumbnail_url") or "")
            if thumb.startswith("https://"):
                cover = thumb
    except Exception:  # noqa: BLE001 - metadata is best-effort
        pass
    if not title:
        title = "%s %s" % (KIND_LABEL.get(kind, kind.title()), ident)
    label = KIND_LABEL.get(kind, kind.title())
    return {
        "id": f"spotify:{kind}:{ident}",
        "source": "spotify",
        "sourceId": f"{kind}:{ident}",
        "spotifyType": kind,
        "mediaType": label,
        "title": title,
        "subtitle": "",
        "author": "",
        "creators": [],
        "narrator": "",
        "publisher": "",
        "year": "",
        "duration": 0,
        "chapters": 0,
        "cover": cover,
        "license": "Spotify — capture to a Yoto card",
        "licenseUrl": url,
        "detailUrl": url,
        "deepLink": url,
        "description": "",
        "downloadable": False,
        "streamingOnly": True,
        "resolvedFromLink": True,
    }


def resolve_links(text: str, limit: int = 24) -> dict:
    """Resolve pasted Spotify item links (including spotify.link shorts)."""
    try:
        overall = max(1, min(60, int(limit or 24)))
    except (TypeError, ValueError):
        overall = 24
    items: list[dict] = []
    errors: list[str] = []
    seen: set[str] = set()
    for spec in _link_specs(text):
        if len(items) >= overall:
            break
        try:
            if "short" in spec:
                spec = _resolve_short_link(spec["short"])
            row = _link_row(spec["kind"], spec["id"], spec["url"])
        except SpotifyError as exc:
            errors.append(str(exc))
            continue
        if row["sourceId"] in seen:
            continue
        seen.add(row["sourceId"])
        items.append(row)
    return {"items": items, "errors": errors}


def search(query: str, limit: int = 24, field: str = "auto") -> dict:
    """Search audiobooks, podcasts, episodes, albums and tracks on Spotify."""
    field = normalize_search_field(field)
    text = " ".join(str(query or "").split())
    state = empty_state(text)
    if not text or not state["configured"]:
        return state
    try:
        overall = max(1, min(60, int(limit or 24)))
    except (TypeError, ValueError):
        overall = 24
    per_type = max(3, min(10, (overall + len(SEARCH_TYPES) - 1)
                           // len(SEARCH_TYPES)))
    payload = _catalog(text, per_type, _market())
    rows: list[dict] = []
    seen: set[str] = set()
    for kind in SEARCH_TYPES:
        block = payload.get(kind + "s") or {}
        items = block.get("items") if isinstance(block, dict) else []
        for item in items or []:
            row = _normalise(kind, item)
            if not row or row["sourceId"] in seen:
                continue
            seen.add(row["sourceId"])
            rows.append(row)

    if field == "author":
        rows = [row for row in rows if _author_match(row, text)]
    for order, row in enumerate(rows):
        row["score"] = round(_row_score(row, text, field), 1)
        row["_order"] = order
    rows.sort(key=lambda row: (-row["score"], row["_order"]))
    rows = rows[:overall]
    for row in rows:
        row.pop("_order", None)
    state["available"] = True
    state["items"] = rows
    state["total"] = len(rows)
    return state
