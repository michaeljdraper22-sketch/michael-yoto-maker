"""Hoopla audiobook capture: play a borrowed title muted and record it into a job.

Hoopla's web player streams a Widevine-protected DASH file. There is no plain
audio URL to download, but the browser has already decrypted the audio it is
playing. This module opens the title in a muted, headless copy of the app's
signed-in hoopla browser profile (Edge first: on this machine Chrome's
Widevine/VMP host reports PLATFORM_TAMPERED, while Edge is verified), taps the
player's <video> element with Web Audio and streams the recorded Opus chunks
to disk while the book plays in real time.

When playback ends or the user presses Stop, the capture is handed to
`jobs.create_capture_file`, which splits it on Hoopla's own chapter list and
prepares an ordinary card job (MP3s, tags, cover, card plan).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import requests

from . import appinfo, config

log = logging.getLogger("hoopla")

UA_WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HOOPLA_HOSTS = ("hoopladigital.com",)
_COVER_HOSTS = ("hoopladigital.com", "bc0a.com", "akamaized.net")

_STATE_LOCK = threading.Lock()
_CAPTURES: dict[str, dict] = {}
_STOP_EVENTS: dict[str, threading.Event] = {}

_ACTIVE = ("starting", "running", "stopping", "finalizing")


class HooplaError(RuntimeError):
    pass


class _NoRetry(HooplaError):
    """A failure that another browser will not fix (not borrowed, stopped)."""


def _short(text, limit=180) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _fmt_seconds(seconds) -> str:
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _title_url(title_id: str, deep_link: str = "") -> str:
    title_id = str(title_id or "").strip()
    if not re.fullmatch(r"\d{1,12}", title_id):
        raise HooplaError("Missing or invalid Hoopla title id.")
    if deep_link:
        try:
            import urllib.parse

            parsed = urllib.parse.urlparse(str(deep_link))
            host = (parsed.hostname or "").lower()
            allowed = any(host == h or host.endswith("." + h) for h in _HOOPLA_HOSTS)
            path_ok = re.search(r"/audiobook/(?:[^/]+/)?%s/?$" % re.escape(title_id),
                                parsed.path or "")
            if parsed.scheme == "https" and allowed and path_ok:
                return "https://www.hoopladigital.com" + parsed.path.rstrip("/")
        except Exception:
            pass
    return f"https://www.hoopladigital.com/audiobook/{title_id}"


def _clean_cover(url: str) -> str:
    """Only accept a plausible cover URL from Hoopla's own image hosts."""
    text = str(url or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        text = "https:" + text
    elif text.startswith("/"):
        text = "https://www.hoopladigital.com" + text
    try:
        import urllib.parse

        parsed = urllib.parse.urlparse(text)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https":
            return ""
        if not any(host == h or host.endswith("." + h) for h in _COVER_HOSTS):
            return ""
        # Hoopla's thumbnail suffix is _270 / _640; ask for the larger one.
        text = re.sub(r"_(?:270|400)\.(jpe?g|png|webp)(?=$|\?)", r"_640.\1", text,
                      flags=re.I)
        return text
    except Exception:
        return ""


# --------------------------------------------------------------------------
# metadata (public title page: chapters + cover)
# --------------------------------------------------------------------------

def _parse_chapters(html_text: str) -> list[dict]:
    """Read the GraphQL chapter list embedded in Hoopla's rendered title page.

    Next.js streams its RSC payload as `self.__next_f.push([1,"..."])` chunks.
    Decoding each string chunk yields plain JSON, so the chapter array can be
    parsed normally (no escape-riddled HTML scanning).
    """
    pieces = []
    for raw in re.findall(
        r"<script[^>]*>self\.__next_f\.push\((\[.*?\])\)</script>",
        html_text, flags=re.S,
    ):
        try:
            value = json.loads(raw)
        except Exception:
            continue
        if isinstance(value, list) and len(value) > 1 and isinstance(value[1], str):
            pieces.append(value[1])
    joined = "".join(pieces)
    items = None
    for text in (joined, html_text):
        if not text:
            continue
        idx = text.find('"chapters":[')
        if idx < 0:
            continue
        start = text.find("[", idx)
        try:
            items, _ = json.JSONDecoder().raw_decode(text[start:])
            break
        except Exception:
            continue
    if not isinstance(items, list):
        return []
    chapters = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        try:
            begin = max(0.0, float(entry.get("start") or 0))
            duration = float(entry.get("duration") or 0)
        except (TypeError, ValueError):
            continue
        if duration <= 0:
            continue
        title = str(entry.get("title") or "").strip() or f"Chapter {len(chapters) + 1}"
        chapters.append({"title": title[:200], "start": begin, "duration": duration})
    chapters.sort(key=lambda c: c["start"])
    # Fill any overlap/gap holes using the next chapter's start.
    for pos, chapter in enumerate(chapters):
        if pos + 1 < len(chapters):
            next_start = chapters[pos + 1]["start"]
            if next_start > chapter["start"]:
                if chapter["duration"] <= 0 or chapter["start"] + chapter["duration"] > next_start + 1.0:
                    chapter["duration"] = next_start - chapter["start"]
    return chapters


def _fetch_metadata(title_url: str) -> tuple[list[dict], str]:
    chapters: list[dict] = []
    cover = ""
    try:
        response = requests.get(
            title_url,
            headers={"User-Agent": UA_WEB, "Accept-Language": "en-US,en;q=0.9"},
            timeout=25,
        )
        if response.status_code < 400:
            html = response.text
            chapters = _parse_chapters(html)
            match = re.search(
                r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                html, flags=re.I,
            )
            if match:
                cover = _clean_cover(match.group(1))
    except Exception as exc:  # noqa: BLE001 - metadata is best-effort
        log.debug("hoopla: title page metadata failed: %s", exc)
    return chapters, cover


# --------------------------------------------------------------------------
# full Hoopla catalogue (public GraphQL — every title Hoopla carries)
# --------------------------------------------------------------------------

_HOOPLA_GRAPHQL_URL = "https://patron-api-gateway.hoopladigital.com/graphql"
_CATALOG_QUERY = """query CatalogSearch($criteria: SearchCriteria!) {
  search(criteria: $criteria) {
    found
    hits {
      id
      artKey
      title
      titleId
      status
      releaseDate
      kind { name }
      primaryArtist { name }
      publisher { name }
    }
  }
}"""
_CATALOG_KINDS = {
    "audiobook": "audiobook",
    "ebook": "ebook",
    "comic": "comic",
    "music": "music",
    "movie": "video",
    "television": "video",
    "video": "video",
}
_CATALOG_LABELS = {
    "audiobook": "Audiobook",
    "ebook": "Ebook",
    "comic": "Comic",
    "music": "Music",
    "video": "Video",
}


def _catalog_variants(query: str) -> list[str]:
    """Catalogue-friendly rewrites: Dr -> Doctor and the Dolittle spelling."""
    text = " ".join((query or "").split())
    if not text:
        return []
    out: list[str] = []

    def add(value: str):
        value = " ".join(value.split())
        if value and value.lower() not in {v.lower() for v in out}:
            out.append(value)

    bases = [text]
    expanded = re.sub(r"\bdr\.?\b", "Doctor", text, flags=re.I)
    if expanded.lower() != text.lower():
        bases.append(expanded)
    for base in bases:
        add(base)
        swapped = re.sub(r"\bdoolittle\b", "Dolittle", base, flags=re.I)
        if swapped.lower() != base.lower():
            add(swapped)
        reverse = re.sub(r"\bdolittle\b", "Doolittle", base, flags=re.I)
        if reverse.lower() != base.lower():
            add(reverse)
    return out[:4]


def _catalog_card(hit: dict) -> dict | None:
    if not isinstance(hit, dict):
        return None
    kind_name = str((hit.get("kind") or {}).get("name") or "").lower()
    kind = _CATALOG_KINDS.get(kind_name)
    if not kind:
        return None
    title_id = str(hit.get("id") or hit.get("titleId") or "").strip()
    title = str(hit.get("title") or "").strip()
    if not re.fullmatch(r"\d{1,12}", title_id) or not title:
        return None
    author = str((hit.get("primaryArtist") or {}).get("name") or "").strip()
    art_key = str(hit.get("artKey") or "").strip()
    cover = ("https://cover.hoopladigital.com/%s_270.jpeg" % art_key) if art_key else ""
    return {
        "url": "/%s/%s" % (kind, title_id),
        "lines": [line for line in (_CATALOG_LABELS.get(kind, kind.title()),
                                    title, author) if line],
        "cover": cover,
        "signedIn": False,
        "catalogOnly": True,
        "titleId": title_id,
        "kind": kind,
        "title": title,
        "author": author,
    }


def catalog_search(query: str, *, max_pages: int = 3, page_size: int = 48,
                   timeout: float = 15.0) -> list[dict]:
    """Search Hoopla's full public catalogue through its own GraphQL endpoint.

    The signed-in search page is scoped to one Hoopla library's holdings,
    which can be a tiny collection. This query is the same one Hoopla's
    public search page makes and returns every title in the national
    catalogue. Results carry no library availability badge; the signed-in
    search supplies that when the two are merged.
    """
    headers = {
        "User-Agent": UA_WEB,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": "https://www.hoopladigital.com",
        "Referer": "https://www.hoopladigital.com/",
        "apollographql-client-name": "hoopla-www",
        "apollographql-client-version": "5.15.1",
    }
    cards: list[dict] = []
    seen: set[str] = set()
    last_error = None
    for variant in _catalog_variants(query):
        for page in range(1, max(1, max_pages) + 1):
            body = {
                "operationName": "CatalogSearch",
                "variables": {
                    "criteria": {
                        "q": variant,
                        "audience": "ANY",
                        "pagination": {"page": page, "pageSize": page_size},
                    },
                },
                "query": _CATALOG_QUERY,
            }
            try:
                response = requests.post(
                    _HOOPLA_GRAPHQL_URL, json=body, headers=headers,
                    timeout=timeout,
                )
                response.raise_for_status()
                payload = response.json() or {}
            except Exception as exc:  # noqa: BLE001 - catalogue is best-effort
                last_error = exc
                break
            search = (payload.get("data") or {}).get("search") or {}
            hits = search.get("hits") or []
            try:
                found = int(search.get("found") or 0)
            except (TypeError, ValueError):
                found = 0
            for hit in hits:
                card = _catalog_card(hit)
                if not card or card["titleId"] in seen:
                    continue
                seen.add(card["titleId"])
                cards.append(card)
            if len(hits) < page_size or (found and page * page_size >= found):
                break
    if not cards and last_error is not None:
        raise HooplaError("Hoopla catalogue search failed: %s" % _short(last_error))
    return cards


# --------------------------------------------------------------------------
# signed-in catalogue search (so only titles YOUR library lets you borrow
# show up, with their availability badge)
# --------------------------------------------------------------------------

_SEARCH_EXTRACT_JS = r"""
(function () {
  var out = [], seen = {};
  document.querySelectorAll('a[href]').forEach(function (a) {
    var href = a.getAttribute('href') || '';
    if (!/^\/(audiobook|ebook|comic|music|video)\//.test(href) || seen[href]) return;
    seen[href] = 1;
    var lines = (a.innerText || '').split(String.fromCharCode(10))
      .map(function (s) { return s.trim(); }).filter(Boolean);
    var img = a.querySelector('img');
    out.push({
      url: href,
      lines: lines.slice(0, 8),
      cover: img ? (img.getAttribute('src') || '') : ''
    });
  });
  var body = (document.body && document.body.innerText) || '';
  var ready = out.length > 0
    || /Sorry, no titles could be found|Showing\s+\d+\s*-\s*\d+\s+of\s+\d+/i.test(body);
  return JSON.stringify({cards: out.slice(0, 30), ready: ready});
})()
"""


def search_cards(query: str, timeout: float = 30.0) -> list[dict]:
    """Render hoopla's search page signed in, with each card's availability.

    The public search page is the whole hoopla catalogue; the signed-in page
    is scoped to the user's hoopla library and carries the Available /
    Wait List badge the caller uses to hide titles that cannot be borrowed.
    """
    text = (query or "").strip()
    if not text:
        return []
    work = Path(tempfile.mkdtemp(prefix="yoto-hoopla-search-"))
    profile = work / "profile"
    proc = None
    cdp = None
    try:
        _copy_profile(library_profile(), profile)
        candidates = _browser_candidates()
        if not candidates:
            raise HooplaError("Hoopla search needs Microsoft Edge or Google Chrome on this PC.")
        last_error = None
        for browser in candidates:
            proc = None
            cdp = None
            try:
                proc, cdp, _port = _launch_browser(browser, profile)
                cdp.call("Page.enable")
                cdp.call("Runtime.enable")
                target = ("https://www.hoopladigital.com/search?q="
                          + urllib.parse.quote(text))
                cdp.call("Page.navigate", {"url": target})
                deadline = time.time() + timeout
                while time.time() < deadline:
                    try:
                        raw = cdp.js(_SEARCH_EXTRACT_JS)
                        data = json.loads(raw) if raw else {}
                    except HooplaError:
                        data = {}
                    if data.get("ready"):
                        cards = data.get("cards") or []
                        for card in cards:
                            card["signedIn"] = True
                        return cards
                    cdp.pump(0.5)
                raise HooplaError("Hoopla search page timed out.")
            except Exception as exc:  # noqa: BLE001 - try the next browser
                last_error = exc
                _close_browser(proc, cdp)
                proc = None
                cdp = None
        raise HooplaError("Hoopla search failed: %s" % _short(last_error))
    finally:
        _close_browser(proc, cdp)
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# browser profile + binaries
# --------------------------------------------------------------------------

def library_profile() -> Path:
    return appinfo.library_profile_dir()


def status() -> dict:
    """Whether Hoopla's dedicated sign-in profile has been saved."""
    return appinfo.library_profile_status()


_PROFILE_IGNORE = {
    "Cache", "Code Cache", "GPUCache", "ShaderCache", "GrShaderCache",
    "GraphiteDawnCache", "DawnCache", "DawnGraphiteCache", "Crashpad",
    "CrashpadMetrics", "BrowserMetrics", "component_crx_cache",
    "extensions_crx_cache", "OptimizationGuidePredictionModels",
    "Safe Browsing", "OnDeviceHeadSuggestModel", "ActorSafetyLists",
    "AmountExtractionHeuristicRegexes", "CaptchaProviders",
    "CertificateRevocation", "Crowd Deny", "FileTypePolicies",
    "FirstPartySetsPreloaded", "MEIPreload", "PKIMetadata",
    "PrivacySandboxAttestationsPreloaded", "RecoveryImproved",
    "SSLErrorAssistant", "SafetyTips", "Subresource Filter",
    "TrustTokenKeyCommitments", "ZxcvbnData", "hyphen-data",
    "DeferredBrowserMetrics", "CommerceHeuristics", "Default/Cache",
    "Default/Code Cache", "Default/GPUCache", "Default/Service Worker",
    "Default/CacheStorage", "Default/File System",
}


def _copy_profile(src: Path, dest: Path, *, provider: str = "") -> None:
    """Copy just enough of the signed-in profile for a headless browser."""
    label = provider or "Hoopla"
    if not src.is_dir() or not (src / "Default").is_dir():
        if provider:
            raise HooplaError(
                "Open %s sign-in and sign in there first — capture uses that signed-in session."
                % label
            )
        raise HooplaError(
            "Open Play in hoopla and sign in there first — capture uses that signed-in session."
        )
    copied_cookies = False
    for root, dirs, files in os.walk(src):
        rel_root = os.path.relpath(root, src)
        rel_posix = "" if rel_root == "." else rel_root.replace(os.sep, "/")
        kept_dirs = []
        for name in dirs:
            rel = (rel_posix + "/" + name).lstrip("/")
            if name in _PROFILE_IGNORE or rel in _PROFILE_IGNORE:
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        target_dir = dest if not rel_posix else dest / rel_posix
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if name.endswith("-journal") or name.endswith("-wal") or name.endswith("-shm"):
                continue
            source_file = Path(root) / name
            target_file = target_dir / name
            for attempt in range(3):
                try:
                    shutil.copy2(source_file, target_file)
                    if rel_posix == "Default/Network" and name == "Cookies":
                        copied_cookies = True
                    break
                except OSError:
                    if attempt == 2:
                        # A Chrome-window lock on a non-essential cache file is
                        # fine; the cookie DB is the one file we need.
                        if rel_posix == "Default/Network" and name == "Cookies":
                            raise HooplaError(
                                "Could not read %s's browser cookies — close the %s window and try again."
                                % (label.lower(), label.lower())
                            )
                    time.sleep(0.15 * (attempt + 1))
    if not copied_cookies and not (dest / "Default" / "Network" / "Cookies").exists():
        if provider:
            raise HooplaError(
                "%s's browser profile has no saved session — open %s sign-in and sign in."
                % (label, label)
            )
        raise HooplaError("Hoopla's browser profile has no saved session — open Play in hoopla and sign in.")


def _browser_candidates() -> list[str]:
    override = (os.environ.get("YOTO_HOOPLA_BROWSER")
                or config.get("hoopla", "browser", default="") or "").strip()
    if override:
        return [override] if Path(override).is_file() else []
    roots = [
        os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)",
        os.environ.get("PROGRAMFILES") or r"C:\Program Files",
        os.environ.get("LOCALAPPDATA") or "",
    ]
    found: list[str] = []
    for name, rels in (
        ("msedge.exe", (r"Microsoft\Edge\Application\msedge.exe",)),
        ("chrome.exe", (r"Google\Chrome\Application\chrome.exe",)),
    ):
        for root in roots:
            if not root:
                continue
            for rel in rels:
                candidate = str(Path(root) / rel)
                if Path(candidate).is_file() and candidate not in found:
                    found.append(candidate)
    return found


def capture_available() -> bool:
    return bool(_browser_candidates())


# --------------------------------------------------------------------------
# CDP helper
# --------------------------------------------------------------------------

class _CDP:
    def __init__(self, ws_url: str):
        import websocket  # websocket-client

        self.ws = websocket.create_connection(ws_url, suppress_origin=True, timeout=15)
        self._id = 0
        self.events = []
        self._handlers = []

    def on_event(self, handler) -> None:
        self._handlers.append(handler)

    def _dispatch(self, msg: dict) -> None:
        for handler in list(self._handlers):
            try:
                handler(msg)
            except Exception:
                pass

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        self._id += 1
        cid = self._id
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            remaining = max(0.05, min(1.0, deadline - time.time()))
            try:
                self.ws.settimeout(remaining)
                raw = self.ws.recv()
            except Exception:
                continue
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("id") == cid:
                if msg.get("error"):
                    raise HooplaError("Browser error: " + _short(msg.get("error")))
                return msg.get("result") or {}
            self._dispatch(msg)
        raise HooplaError("Hoopla browser timed out.")

    def js(self, expression: str, *, await_promise: bool = False,
           timeout: float = 30.0):
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": bool(await_promise),
        }, timeout=timeout)
        if result.get("exceptionDetails"):
            details = result.get("exceptionDetails") or {}
            desc = ((details.get("exception") or {}).get("description")
                    or details.get("text") or "script error")
            raise HooplaError("Hoopla page script error: " + _short(desc))
        return (result.get("result") or {}).get("value")

    def pump(self, seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            remaining = max(0.05, min(0.35, deadline - time.time()))
            try:
                self.ws.settimeout(remaining)
                raw = self.ws.recv()
            except Exception:
                continue
            if not raw:
                continue
            try:
                self._dispatch(json.loads(raw))
            except Exception:
                pass

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _launch_browser(browser: str, profile: Path) -> tuple[subprocess.Popen, _CDP, int]:
    port = _free_port()
    args = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--mute-audio",
        "--no-first-run",
        "--no-default-browser-check",
        "--autoplay-policy=no-user-gesture-required",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        "--user-agent=" + UA_WEB,
        "--remote-debugging-port=%d" % port,
        "--user-data-dir=%s" % profile,
        "--window-size=1400,1000",
        "about:blank",
    ]
    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
    )
    ws_url = ""
    deadline = time.time() + 25
    while time.time() < deadline:
        if proc.poll() is not None:
            _kill_process_tree(proc.pid)
            raise HooplaError("The browser exited before the hoopla player opened.")
        try:
            with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/list" % port, timeout=2
            ) as response:
                listing = json.loads(response.read().decode("utf-8", "replace"))
            pages = [t for t in listing if t.get("type") == "page"]
            if pages:
                ws_url = pages[0].get("webSocketDebuggerUrl") or ""
                if ws_url:
                    break
        except Exception:
            pass
        time.sleep(0.25)
    if not ws_url:
        _kill_process_tree(proc.pid)
        try:
            proc.kill()
        except Exception:
            pass
        raise HooplaError("Could not start a headless browser for hoopla.")
    try:
        cdp = _CDP(ws_url)
    except Exception as exc:
        _kill_process_tree(proc.pid)
        raise HooplaError("Could not attach to the hoopla browser: " + _short(exc))
    return proc, cdp, port


def _kill_process_tree(pid: int) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass


# --------------------------------------------------------------------------
# in-page capture script
# --------------------------------------------------------------------------

_SETUP_JS = r"""
(function () {
  try {
    var v = document.querySelector('video');
    if (!v) return JSON.stringify({ok: false, err: 'no video element'});
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return JSON.stringify({ok: false, err: 'no AudioContext'});
    if (window.__hooplaCap) return JSON.stringify({ok: true, existing: true});
    var ctx = new Ctx();
    var src = ctx.createMediaElementSource(v);
    var dest = ctx.createMediaStreamDestination();
    src.connect(dest); // never connect to ctx.destination: capture is silent
    var mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus' : '';
    var opts = mime ? {mimeType: mime, audioBitsPerSecond: __BITS__} : {};
    var rec = new MediaRecorder(dest.stream, opts);
    var cap = {
      ctx: ctx, src: src, dest: dest, rec: rec, chunks: [],
      stopped: false, ended: false, error: '',
      duration: isFinite(v.duration) ? v.duration : 0
    };
    rec.ondataavailable = function (e) {
      if (e.data && e.data.size) cap.chunks.push(e.data);
    };
    rec.onerror = function () { cap.error = 'Recorder error'; };
    rec.onstop = function () { cap.stopped = true; };
    v.addEventListener('ended', function () { cap.ended = true; });
    window.__hooplaCap = cap;
    cap.poll = async function () {
      var out = [];
      while (cap.chunks.length) {
        var blob = cap.chunks.shift();
        var ab = await blob.arrayBuffer();
        var u8 = new Uint8Array(ab), s = '', CH = 0x8000;
        for (var i = 0; i < u8.length; i += CH) {
          s += String.fromCharCode.apply(null, u8.subarray(i, i + CH));
        }
        out.push(btoa(s));
      }
      var vv = document.querySelector('video');
      return JSON.stringify({
        chunks: out,
        ct: vv ? vv.currentTime : 0,
        dur: (vv && isFinite(vv.duration)) ? vv.duration : cap.duration,
        paused: vv ? vv.paused : true,
        ended: vv ? !!vv.ended : false,
        capEnded: cap.ended,
        recState: rec.state,
        stopped: cap.stopped,
        error: cap.error || ''
      });
    };
    cap.stop = function () {
      try {
        if (rec.state !== 'inactive') rec.stop();
        else cap.stopped = true;
      } catch (e) { cap.stopped = true; }
      return true;
    };
    return JSON.stringify({
      ok: true, state: rec.state, ctx: ctx.state, duration: cap.duration
    });
  } catch (e) {
    return JSON.stringify({ok: false, err: String((e && e.message) || e)});
  }
})()
"""

_PAGE_JS = r"""
(function () {
  var tid = __TID__;
  function shown(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  }
  function clean(t) { return (t || '').replace(/\s+/g, ' ').trim(); }
  var buttons = Array.from(document.querySelectorAll('button')).filter(shown);
  var play = document.getElementById('play-button-' + tid);
  if (!shown(play)) {
    play = buttons.find(function (b) {
      return /^PLAY$/i.test(clean(b.innerText)) && !b.disabled;
    });
  }
  if (play && shown(play)) return JSON.stringify({play: true, id: play.id || ''});
  var borrow = document.getElementById('borrow-button-' + tid);
  if (!shown(borrow)) {
    borrow = buttons.find(function (b) {
      return /^BORROW$/i.test(clean(b.innerText));
    });
  }
  if (borrow && shown(borrow)) {
    var bt = clean(borrow.innerText);
    if (/^HOLD$/i.test(bt)) {
      return JSON.stringify({play: false, borrow: false, hold: true, signedOut: false});
    }
    return JSON.stringify({
      play: false, borrow: true, borrowDisabled: !!borrow.disabled, id: borrow.id || ''
    });
  }
  var text = (document.body && document.body.innerText) || '';
  var top = text.slice(0, 1600);
  var holdBtn = buttons.find(function (b) { return /^HOLD$/i.test(clean(b.innerText)); });
  var hold = !!holdBtn || /You will be the first person in line|place (?:a )?hold|join the wait/i.test(top);
  var signedOut = buttons.some(function (b) {
    return /^(LOG ?IN|SIGN ?IN)$/i.test(clean(b.innerText));
  }) || /please (?:log|sign) in/i.test(top);
  return JSON.stringify({
    play: false, borrow: false, hold: hold, signedOut: signedOut,
    text: text.slice(0, 300)
  });
})()
"""

_BORROW_CLICK_JS = r"""
(function () {
  var tid = __TID__;
  function shown(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  }
  var b = document.getElementById('borrow-button-' + tid);
  if (!b || !shown(b) || b.disabled) {
    b = Array.from(document.querySelectorAll('button')).find(function (x) {
      return shown(x) && !x.disabled && /^BORROW$/i.test((x.innerText || '').trim());
    });
  }
  if (!b || b.disabled) return 'none';
  b.click();
  return b.id || 'clicked';
})()
"""

_BORROW_CONFIRM_JS = r"""
(function () {
  var bs = Array.from(document.querySelectorAll('button'));
  for (var i = 0; i < bs.length; i++) {
    var b = bs[i];
    var t = (b.innerText || '').replace(/\s+/g, ' ').trim();
    if (!/^borrow$/i.test(t)) continue;
    if (b.id && b.id.indexOf('borrow-button-') === 0) continue;
    var r = b.getBoundingClientRect();
    if (b.disabled || !(r.width > 0 && r.height > 0)) continue;
    b.click();
    return true;
  }
  return false;
})()
"""

_VIDEO_JS = r"""
(function () {
  var vs = Array.from(document.querySelectorAll('video'));
  if (!vs.length) return JSON.stringify({exists: false});
  var v = vs[0];
  return JSON.stringify({
    exists: true,
    ready: v.readyState,
    dur: isFinite(v.duration) ? v.duration : 0,
    ct: v.currentTime,
    paused: v.paused,
    ended: !!v.ended,
    err: (v.error && (v.error.message || ('code ' + v.error.code))) || ''
  });
})()
"""


def _js_template(template: str, title_id: str) -> str:
    return template.replace("__TID__", json.dumps(str(title_id)))


# --------------------------------------------------------------------------
# capture worker
# --------------------------------------------------------------------------

def _snapshot(state: dict) -> dict:
    return {k: v for k, v in state.items() if not k.startswith("_")}


def _update(title_id: str, **fields) -> None:
    with _STATE_LOCK:
        state = _CAPTURES.get(title_id)
        if state is not None:
            state.update(fields)


def _capture_worker(title_id: str, opts: dict, stop_event: threading.Event) -> None:
    work = Path(tempfile.mkdtemp(prefix="yoto-hoopla-cap-"))
    profile = work / "profile"
    capture_path = work / "capture.webm"
    proc = None
    cdp = None
    browser_errors: list[str] = []

    def note(stage: str, **fields) -> None:
        _update(title_id, stage=stage, **fields)

    try:
        title_url = opts["title_url"]
        note("Reading hoopla title page")
        chapters, page_cover = _fetch_metadata(title_url)
        cover = opts.get("cover") or page_cover
        if not cover:
            cover = page_cover

        note("Copying hoopla session")
        _copy_profile(library_profile(), profile)

        candidates = _browser_candidates()
        if not candidates:
            raise HooplaError(
                "Hoopla capture needs Microsoft Edge or Google Chrome on this PC."
            )

        last_error = None
        started = None
        for candidate in candidates:
            if stop_event.is_set():
                raise _NoRetry("Capture stopped before any audio was captured.")
            browser_name = Path(candidate).stem
            try:
                note("Starting %s" % ("Edge" if browser_name == "msedge" else "Chrome"))
                proc, cdp, _port = _launch_browser(candidate, profile)
                _install_handlers(cdp, browser_errors)

                cdp.call("Network.enable")
                cdp.call("Page.enable")
                cdp.call("Runtime.enable")
                cdp.call("Page.navigate", {"url": title_url})

                # 1. Wait for the title page to render PLAY (already borrowed)
                #    or BORROW (available to borrow).
                page_state = None
                deadline = time.time() + 30
                while time.time() < deadline:
                    if stop_event.is_set():
                        raise _NoRetry("Capture stopped before any audio was captured.")
                    try:
                        raw = cdp.js(_js_template(_PAGE_JS, title_id))
                        page_state = json.loads(raw) if raw else {}
                    except HooplaError:
                        page_state = {}
                    if page_state and (page_state.get("play") or page_state.get("borrow")
                                       or page_state.get("hold") or page_state.get("signedOut")):
                        break
                    cdp.pump(0.5)
                if not page_state:
                    raise HooplaError("Hoopla's title page did not load.")

                # 1b. One-click Capture borrows an available title itself.
                if not page_state.get("play") and page_state.get("borrow"):
                    if page_state.get("borrowDisabled"):
                        raise _NoRetry(
                            "This title isn't available to borrow at your hoopla library "
                            "right now — it may be on hold/waitlist or not in this library's "
                            "Hoopla catalog."
                        )
                    note("Borrowing in hoopla")
                    clicked = cdp.js(_js_template(_BORROW_CLICK_JS, title_id))
                    if clicked == "none":
                        raise _NoRetry("Hoopla's Borrow button was not clickable.")
                    confirmed = False
                    deadline = time.time() + 35
                    while time.time() < deadline:
                        if stop_event.is_set():
                            raise _NoRetry("Capture stopped before any audio was captured.")
                        cdp.pump(0.4)
                        try:
                            raw = cdp.js(_js_template(_PAGE_JS, title_id))
                            page_state = json.loads(raw) if raw else {}
                        except HooplaError:
                            page_state = {}
                        if page_state.get("play"):
                            break
                        if not confirmed:
                            try:
                                if cdp.js(_BORROW_CONFIRM_JS) is True:
                                    confirmed = True
                            except HooplaError:
                                pass
                        if page_state.get("hold") or page_state.get("signedOut"):
                            break
                    if not page_state or not page_state.get("play"):
                        if page_state and page_state.get("hold"):
                            raise _NoRetry(
                                "This title is on hold at hoopla — it can't be borrowed right now."
                            )
                        if page_state and page_state.get("signedOut"):
                            raise _NoRetry(
                                "Hoopla is signed out — open Play in hoopla, sign in, then try Capture again."
                            )
                        if page_state and page_state.get("borrow"):
                            raise HooplaError(
                                "Hoopla did not lend this title — your library's borrow limit may be reached."
                            )
                        raise HooplaError(
                            "Hoopla did not open the player after borrowing this title."
                        )

                if not page_state or not page_state.get("play"):
                    if page_state and page_state.get("hold"):
                        raise _NoRetry(
                            "This title is on hold at hoopla — it can't be borrowed right now."
                        )
                    if page_state and page_state.get("signedOut"):
                        raise _NoRetry(
                            "Hoopla is signed out — open Play in hoopla, sign in, then try Capture again."
                        )
                    raise HooplaError("Hoopla's play button did not appear for this title.")

                note("Opening hoopla player")
                # 2. Click PLAY and wait for the DRM stream to actually start.
                cdp.js(
                    "(function(){var tid=%s;var b=document.getElementById('play-button-'+tid);"
                    "if(!b){b=Array.from(document.querySelectorAll('button')).find(function(x){"
                    "return /^PLAY$/i.test((x.innerText||'').trim())});}"
                    "if(b){b.click();return true;}return false;})()" % json.dumps(str(title_id))
                )
                video_info = None
                deadline = time.time() + 45
                while time.time() < deadline:
                    if stop_event.is_set():
                        raise _NoRetry("Capture stopped before any audio was captured.")
                    try:
                        raw = cdp.js(_VIDEO_JS)
                        video_info = json.loads(raw) if raw else {}
                    except HooplaError:
                        video_info = {}
                    if video_info.get("exists") and video_info.get("dur", 0) > 0:
                        if (not video_info.get("paused") and video_info.get("ct", 0) > 0.15) or video_info.get("ended"):
                            break
                    cdp.pump(0.5)
                if not video_info or not video_info.get("exists") or not (
                    (not video_info.get("paused") and video_info.get("ct", 0) > 0.15)
                    or video_info.get("ended")
                ):
                    detail = _browser_error_text(browser_errors)
                    raise HooplaError(
                        "The hoopla player did not start%s."
                        % ((" — " + detail) if detail else " (is it still borrowed?)")
                    )
                started = candidate
                break
            except _NoRetry:
                _close_browser(proc, cdp)
                proc = None
                cdp = None
                raise
            except HooplaError as exc:
                last_error = exc
                log.warning("hoopla: %s capture start failed: %s", browser_name, exc)
                _close_browser(proc, cdp)
                proc = None
                cdp = None
                continue
        if started is None:
            raise last_error or HooplaError("Hoopla playback could not be started.")
        browser_label = "Edge" if Path(started).stem == "msedge" else "Chrome"

        # 3. Rewind to the start, tap the audio, start recording, then play.
        duration_hint = float(video_info.get("dur") or 0)
        # Pick an Opus bitrate that fits a whole book into the 512 MB raw cap
        # while keeping speech clean.
        max_bytes = 500 * 1024 * 1024
        if duration_hint > 0:
            fit_bps = int(max_bytes * 8 / max(duration_hint, 60) * 0.92)
            bits = max(32000, min(128000, (fit_bps // 4000) * 4000))
        else:
            bits = 128000

        cdp.js(
            "(function(){var v=document.querySelector('video');if(!v)return false;"
            "try{v.pause();v.currentTime=0;}catch(e){return false;}return true;})()"
        )
        seek_deadline = time.time() + 12
        while time.time() < seek_deadline:
            cdp.pump(0.3)
            try:
                info = json.loads(cdp.js(_VIDEO_JS) or "{}")
            except Exception:
                info = {}
            if info.get("exists") and info.get("ct", 99) < 1.0:
                break

        setup_raw = cdp.js(_SETUP_JS.replace("__BITS__", str(int(bits))))
        setup = json.loads(setup_raw or "{}")
        if not setup.get("ok"):
            raise HooplaError("Could not tap the hoopla player audio: %s"
                              % _short(setup.get("err") or "unknown error"))

        if stop_event.is_set():
            raise _NoRetry("Capture stopped before any audio was captured.")
        cdp.js(
            "(function(){var c=window.__hooplaCap;if(!c)return false;"
            "try{if(c.rec.state==='inactive')c.rec.start(2000);return true;}catch(e){return false;}})()"
        )
        note("Capturing", status="running", browser=browser_label,
             duration=duration_hint, elapsed=0.0, progress=0.0, bytes=0)
        cdp.js(
            "(function(){var v=document.querySelector('video');if(!v)return false;"
            "try{var p=v.play();if(p&&p.catch)p.catch(function(){});return true;}catch(e){return false;}})()"
        )

        # 4. Stream recorded chunks to disk and advance the progress state.
        handle = capture_path.open("wb")
        total_bytes = 0
        last_ct = 0.0
        stall_since = time.time()
        pause_ticks = 0
        interrupted_note = ""
        stopping = False
        completed = False
        try:
            while True:
                if stop_event.is_set():
                    stopping = True
                    note("Stopping capture", status="stopping")
                    break
                try:
                    raw = cdp.js(
                        "window.__hooplaCap ? window.__hooplaCap.poll() : 'null'",
                        await_promise=True, timeout=20,
                    )
                    info = json.loads(raw) if raw and raw != "null" else {}
                except HooplaError as exc:
                    log.warning("hoopla: poll failed: %s", exc)
                    info = {}
                for encoded in info.get("chunks") or []:
                    try:
                        import base64

                        data = base64.b64decode(encoded)
                    except Exception:
                        continue
                    if data:
                        handle.write(data)
                        total_bytes += len(data)
                if total_bytes > max_bytes:
                    interrupted_note = "Capture reached the 512 MB raw cap and was stopped."
                    note("Stopping capture", status="stopping", message=interrupted_note)
                    stopping = True
                    break
                ct = float(info.get("ct") or 0)
                dur = float(info.get("dur") or duration_hint or 0)
                elapsed = max(0.0, ct)
                progress = min(0.999, elapsed / dur) if dur > 0 else 0.0
                if elapsed > 0:
                    _update(title_id, elapsed=round(elapsed, 1),
                            duration=round(dur, 1) if dur else 0.0,
                            progress=round(progress, 4), bytes=total_bytes,
                            message="%s / %s" % (_fmt_seconds(elapsed), _fmt_seconds(dur))
                            if dur else _fmt_seconds(elapsed))
                if info.get("error"):
                    interrupted_note = "Hoopla recorder error: %s" % _short(info["error"])
                    stopping = True
                    break
                if (info.get("ended") or info.get("capEnded")
                        or (dur > 0 and ct >= dur - 0.25)):
                    completed = True
                    break
                if info.get("paused") and not info.get("stopped"):
                    pause_ticks += 1
                    if pause_ticks >= 6 and elapsed > 0.5:
                        interrupted_note = "Hoopla playback paused unexpectedly; kept the captured audio."
                        stopping = True
                        break
                else:
                    pause_ticks = 0
                if ct > last_ct + 0.15:
                    last_ct = ct
                    stall_since = time.time()
                elif not info.get("paused") and time.time() - stall_since > 120:
                    interrupted_note = "Hoopla playback stalled; kept the captured audio."
                    stopping = True
                    break
                time.sleep(0.85)

            # 5. Stop the MediaRecorder and drain the final chunk.
            try:
                cdp.js("window.__hooplaCap && window.__hooplaCap.stop()")
            except Exception:
                pass
            drain_deadline = time.time() + 20
            stopped = False
            while time.time() < drain_deadline:
                try:
                    raw = cdp.js(
                        "window.__hooplaCap ? window.__hooplaCap.poll() : 'null'",
                        await_promise=True, timeout=20,
                    )
                    info = json.loads(raw) if raw and raw != "null" else {}
                except Exception:
                    info = {}
                for encoded in info.get("chunks") or []:
                    try:
                        import base64

                        data = base64.b64decode(encoded)
                    except Exception:
                        continue
                    if data:
                        handle.write(data)
                        total_bytes += len(data)
                if info.get("stopped") or info.get("recState") == "inactive":
                    if not info.get("chunks"):
                        stopped = True
                        break
                time.sleep(0.25)
            if not stopped:
                log.warning("hoopla: recorder stop timed out; using flushed chunks")
        finally:
            handle.close()

        if interrupted_note:
            log.warning("hoopla: %s", interrupted_note)
        if stop_event.is_set():
            interrupted_note = interrupted_note or ""
        _close_browser(proc, cdp)
        proc = None
        cdp = None

        if total_bytes < 1024:
            raise HooplaError(
                interrupted_note or "No audio was captured — playback may have stopped immediately."
            )

        captured_seconds = _update_elapsed(title_id, total_bytes)
        note("Building card", status="finalizing", elapsed=captured_seconds)
        from . import jobs as jobs_lib

        job = jobs_lib.create_capture_file(
            capture_path,
            content_type="audio/webm",
            title=opts.get("title") or ("Hoopla audiobook " + title_id),
            author=opts.get("author") or "",
            chapters=chapters,
            cover_remote=cover,
            detail_url=title_url,
            source="hoopla",
            source_id=title_id,
            license="Hoopla borrow",
            note=interrupted_note,
            duration_hint=(duration_hint if completed and duration_hint
                           else max(float(captured_seconds or 0), 0.0)),
        )
        with _STATE_LOCK:
            state = _CAPTURES.get(title_id)
            if state is not None:
                state.update({
                    "status": "done",
                    "stage": "Added to Downloads",
                    "progress": 1.0,
                    "message": interrupted_note or "Ready to prepare",
                    "jobId": job["id"],
                    "title": job.get("title") or state.get("title") or "",
                    "bytes": total_bytes,
                    "completed": completed,
                    "error": "",
                    "finishedAt": time.time(),
                })
    except Exception as exc:  # noqa: BLE001 - surfaced to the panel
        log.warning("hoopla: capture %s failed: %s", title_id, exc)
        with _STATE_LOCK:
            state = _CAPTURES.get(title_id)
            if state is not None:
                state.update({
                    "status": "error",
                    "stage": "Capture failed",
                    "error": str(exc),
                    "finishedAt": time.time(),
                })
    finally:
        _close_browser(proc, cdp)
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass


def _update_elapsed(title_id: str, total_bytes: int) -> float:
    with _STATE_LOCK:
        state = _CAPTURES.get(title_id) or {}
        state["bytes"] = total_bytes
        return float(state.get("elapsed") or 0.0)


def _install_handlers(cdp: _CDP, errors: list[str]) -> None:
    def handle(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            parts = []
            for arg in params.get("args") or []:
                value = arg.get("value")
                if value is None:
                    value = arg.get("description") or ""
                parts.append(str(value))
            text = " ".join(parts)
            low = text.lower()
            if any(k in low for k in ("drm", "license", "playfailure", "wont play", "can't play", "cannot play")):
                if len(errors) < 6:
                    errors.append(_short(text, 120))
        elif method == "Network.responseReceived":
            response = params.get("response") or {}
            url = str(response.get("url") or "")
            if "lic.drmtoday.com" in url.lower() and int(response.get("status") or 0) >= 400:
                if len(errors) < 6:
                    errors.append("DRM license request was refused (HTTP %s)" % response.get("status"))

    cdp.on_event(handle)


def _browser_error_text(errors: list[str]) -> str:
    for line in errors:
        low = line.lower()
        if "license" in low or "drm" in low:
            return "Hoopla refused the DRM license in this browser — try Edge or sign in again"
    return ""


def _close_browser(proc, cdp) -> None:
    if cdp is not None:
        try:
            cdp.close()
        except Exception:
            pass
    if proc is not None:
        try:
            _kill_process_tree(proc.pid)
        except Exception:
            pass
        try:
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


# --------------------------------------------------------------------------
# public API (polled by the Discover panel)
# --------------------------------------------------------------------------

def start_capture(title_id: str, *, title: str = "", author: str = "",
                  cover: str = "", deep_link: str = "") -> dict:
    title_id = str(title_id or "").strip()
    if not re.fullmatch(r"\d{1,12}", title_id):
        raise HooplaError("Missing or invalid Hoopla title id.")
    with _STATE_LOCK:
        existing = _CAPTURES.get(title_id)
        if existing and existing.get("status") in _ACTIVE:
            return _snapshot(existing)
    if not _browser_candidates():
        raise HooplaError("Hoopla capture needs Microsoft Edge or Google Chrome on this PC.")
    title_url = _title_url(title_id, deep_link)
    clean_title = " ".join(str(title or "").split())[:200]
    clean_author = " ".join(str(author or "").split())[:160]
    stop_event = threading.Event()
    state = {
        "id": title_id,
        "title": clean_title or ("Hoopla audiobook " + title_id),
        "author": clean_author,
        "status": "starting",
        "stage": "Starting capture",
        "message": "",
        "progress": 0.0,
        "elapsed": 0.0,
        "duration": 0.0,
        "bytes": 0,
        "jobId": "",
        "error": "",
        "startedAt": time.time(),
        "finishedAt": 0.0,
    }
    with _STATE_LOCK:
        _CAPTURES[title_id] = state
        _STOP_EVENTS[title_id] = stop_event
    threading.Thread(
        target=_capture_worker,
        args=(title_id, {
            "title_url": title_url,
            "title": clean_title,
            "author": clean_author,
            "cover": _clean_cover(cover),
        }, stop_event),
        daemon=True,
        name="hoopla-capture-" + title_id,
    ).start()
    return _snapshot(state)


def capture_state(title_id: str) -> dict:
    title_id = str(title_id or "").strip()
    with _STATE_LOCK:
        state = _CAPTURES.get(title_id)
        if not state:
            return {"id": title_id, "status": "none"}
        return _snapshot(state)


def stop_capture(title_id: str) -> dict:
    title_id = str(title_id or "").strip()
    with _STATE_LOCK:
        state = _CAPTURES.get(title_id)
        if not state:
            return {"id": title_id, "status": "none"}
        event = _STOP_EVENTS.get(title_id)
        if event is not None and state.get("status") in _ACTIVE:
            event.set()
            if state.get("status") != "stopping":
                state["status"] = "stopping"
                state["stage"] = "Stopping capture"
        return _snapshot(state)
