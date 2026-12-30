"""Michael Yoto Maker — local companion service.

Serves the editor and the audio pipeline on 127.0.0.1:8766. The Yoto OAuth
callback is registered against that exact port, so everything lives there.

The listener also accepts LAN/phone clients, but every non-loopback request
must carry the phone access key (query ``?key=...`` once, then an HttpOnly
cookie). Loopback requests from the PC itself are never gated.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent
HOST = os.environ.get("YOTO_HOST", "0.0.0.0")
PORT = int(os.environ.get("YOTO_PORT", "8766"))
LEGACY_PORT = 8765
PHONE_COOKIE = "ym_phone"
_PHONE_KEY = ""

sys.path.insert(0, str(PROJECT_ROOT))

try:
    from service import (appinfo, audio, config, coverlab, coverupgrade, debrid, diagnostics,  # noqa: E402
                         holdwatch, hoopla, iconlab, iconreview, jobs, lantern_export, libby, library,
                         sources, spotify_capture, stremio, yotolib, youtube, yoto)
    from service.util import human_size  # noqa: E402
except ImportError as exc:  # pragma: no cover - first-run experience
    print("\n  Michael Yoto Maker needs a few Python packages.\n")
    print(f"  Missing: {exc}\n")
    print("  Fix it with:\n")
    print("      python -m pip install -r requirements.txt\n")
    raise SystemExit(1)

STATIC_ALLOWED = {".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico",
                  ".woff", ".woff2", ".ttf", ".otf", ".json", ".mym"}
BLOCKED_PREFIXES = ("/jobs/", "/service/", "/.git/")


_SERVER_LOG = logging.getLogger("server")


def log(message: str) -> None:
    print(f"[yoto] {message}", flush=True)
    _SERVER_LOG.info("%s", message)


PHONE_DENIED_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phone access key needed — Michael Yoto Maker</title>
<style>
  body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;
    background:#0e1014;color:#e9ecf1;font:15px/1.5 "Segoe UI",system-ui,sans-serif}
  .box{width:min(420px,100%);background:#161920;border:1px solid #2b313c;border-radius:14px;
    padding:20px;box-shadow:0 12px 32px rgba(0,0,0,.42)}
  h1{margin:0 0 8px;font-size:19px}
  p{margin:0 0 14px;color:#8c95a4;font-size:13.5px}
  input{width:100%;box-sizing:border-box;height:44px;margin:0 0 10px;padding:0 12px;
    border-radius:9px;border:1px solid #2b313c;background:#1c2028;color:#e9ecf1;font-size:16px}
  button{width:100%;height:44px;border:0;border-radius:9px;background:#ffb020;color:#241a05;
    font-weight:800;font-size:15px;cursor:pointer}
</style></head><body><div class="box">
<h1>Phone access key needed</h1>
<p>Open the link that includes your access key, or paste the key from Michael Yoto Maker on your PC.</p>
<form method="get" action="/">
  <input type="hidden" name="iconreview" value="1">
  <input name="key" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Access key" autofocus>
  <button type="submit">Open icon review</button>
</form>
</div></body></html>"""


def phone_access_key() -> str:
    """The persistent key required for LAN/phone access (not exposed to UI)."""
    global _PHONE_KEY
    if _PHONE_KEY:
        return _PHONE_KEY
    key = str(config.get("phone", "accessKey", default="") or "").strip()
    if len(key) < 12:
        key = secrets.token_urlsafe(12)
        config.save({"phone": {"accessKey": key}})
    _PHONE_KEY = key
    return key


def _lan_ip() -> str:
    """This PC's LAN IPv4 address, without sending any packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        return "" if ip.startswith("127.") else ip
    except OSError:
        return ""
    finally:
        sock.close()


def phone_review_link() -> str:
    ip = _lan_ip()
    if not ip:
        return ""
    key = urllib.parse.quote(phone_access_key(), safe="")
    return f"http://{ip}:{PORT}/?key={key}&iconreview=1"


# --------------------------------------------------------------------------
# library windows
# --------------------------------------------------------------------------
# hoopla cannot work inside the embedded frame. Measured: its consent cookie
# (`OptanonConsent`) is SameSite=Lax and its own `hoopla:deviceId` / `__dpl`
# are SameSite=Strict + HttpOnly, and a browser never sends those from a
# third-party iframe — so the banner can never be dismissed and a valid login
# bounces straight back to signed-out. Libby is unaffected because its session
# lives in IndexedDB. hoopla therefore gets a real top-level window, opened as
# a Chrome app window so it still looks like part of the app: no tab strip, no
# address bar, its own window on the left half.

LIBRARY_WINDOW_HOSTS = ("hoopladigital.com", "spotify.com")
_LAST_WINDOW = {"when": 0.0}


def _chrome_path() -> str:
    roots = [
        os.environ.get("PROGRAMFILES") or r"C:\Program Files",
        os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)",
        os.environ.get("LOCALAPPDATA") or "",
    ]
    for root in roots:
        if not root:
            continue
        candidate = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
        if candidate.is_file():
            return str(candidate)
    return ""


def _window_titles() -> dict:
    """Visible top-level windows, hwnd -> title. Windows only."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: dict = {}
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _param):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            found[int(hwnd)] = buffer.value
        return True

    user32.EnumWindows(callback(visit), 0)
    return found


def _fit_new_window(title_hint: str, timeout: float = 6.0) -> None:
    """Sit the new window exactly over the app window, and touch nothing else.

    Covering the app's own rectangle is what makes the hand-off feel like a
    panel switching views instead of a second application: same place, same
    size, and closing it drops straight back onto the app.
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        # The desktop is 3840x2160 at 300% scaling; without this the coordinates
        # below are virtualised to 1280x720 and the window lands a third of the
        # way across.
        user32.SetProcessDPIAware()
        before = set(_window_titles())
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(0.2)
            titles = _window_titles()
            target = None
            anchor = None
            for hwnd, title in titles.items():
                lowered = title.lower()
                if hwnd not in before and title_hint in lowered:
                    target = hwnd
                if "michael yoto maker" in lowered and "chrome" in lowered:
                    anchor = hwnd
            if target is None:
                continue
            if user32.IsIconic(target):
                user32.ShowWindow(target, 9)  # SW_RESTORE
                time.sleep(0.2)
            if anchor is None:
                user32.MoveWindow(target, 0, 0, 1880, 2000, True)
                return
            rect = wintypes.RECT()
            user32.GetWindowRect(anchor, ctypes.byref(rect))
            user32.MoveWindow(
                target, rect.left, rect.top,
                rect.right - rect.left, rect.bottom - rect.top, True,
            )
            # Same rectangle means it would sit *behind* the app otherwise.
            # SWP_NOACTIVATE keeps Windows from treating this as a focus steal
            # in the middle of a drag; the click that opened it already has it.
            HWND_TOP = 0
            SWP_NOMOVE, SWP_NOSIZE, SWP_NOACTIVATE = 0x0002, 0x0001, 0x0010
            user32.SetWindowPos(
                target, HWND_TOP, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
            return
    except Exception:  # pragma: no cover - window fitting is a nicety
        return


def _library_profile() -> Path:
    path = appinfo.library_profile_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def open_library_window(url: str) -> dict:
    """Open a provider's own site in a chromeless, first-party Chrome window."""
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(
        host == known or host.endswith("." + known) for known in LIBRARY_WINDOW_HOSTS
    ):
        raise ValueError("Refusing to open that link")
    chrome = _chrome_path()
    if not chrome:
        raise ValueError("Chrome was not found")
    # A double click means two windows; one every couple of seconds is plenty.
    now = time.time()
    if now - _LAST_WINDOW["when"] < 3.0:
        return {"ok": True, "url": url, "reused": True}
    _LAST_WINDOW["when"] = now
    # Its own profile, kept in the user's AppData: hoopla is signed in there
    # once and stays signed in, and it never mixes with the everyday browser
    # profile (or gets closed when the user closes their normal windows).
    profile = _library_profile()
    creation = getattr(subprocess, "DETACHED_PROCESS", 0) if os.name == "nt" else 0
    subprocess.Popen(
        [
            chrome,
            f"--app={url}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=620,700",
        ],
        creationflags=creation,
        close_fds=True,
    )
    hint = "spotify" if host == "spotify.com" or host.endswith(".spotify.com") else "hoopla"
    threading.Thread(target=_fit_new_window, args=(hint,), daemon=True).start()
    return {"ok": True, "url": url}



class Handler(BaseHTTPRequestHandler):
    server_version = "MichaelYotoMaker/0.1"
    protocol_version = "HTTP/1.1"

    # -- plumbing -------------------------------------------------------
    def log_message(self, fmt, *args):  # quieter than the default
        if self.path.startswith("/api/") and "/job/" in self.path:
            return
        super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, content_type: str = "application/json",
              extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def json(self, data, status: int = 200) -> None:
        payload = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, payload)

    def error(self, message: str, status: int = 400) -> None:
        self.json({"error": str(message)}, status=status)

    def redirect(self, location: str) -> None:
        """302 for media hand-offs (the browser follows it same-origin)."""
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _cookie_value(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, sep, value = part.strip().partition("=")
            if sep and key == name:
                return value.strip()
        return ""

    def _phone_gate(self, path: str, query: dict) -> bool:
        """Let loopback through; require the phone key for LAN clients.

        Returns True when the request has already been answered (a login
        redirect or a 401/403 response) and the caller must stop.
        """
        client = (self.client_address or ("",))[0]
        if client in ("127.0.0.1", "::1"):
            return False
        key = phone_access_key()
        vals = query.get("key") if isinstance(query, dict) else None
        supplied = str(vals[0]) if vals else ""
        if not supplied:
            supplied = self.headers.get("X-Phone-Key") or ""
        if supplied and secrets.compare_digest(supplied, key):
            if self.command in ("GET", "HEAD") and vals:
                clean = {k: v for k, v in query.items() if k != "key"}
                qs = urllib.parse.urlencode(clean, doseq=True)
                location = path + (("?" + qs) if qs else "")
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header(
                    "Set-Cookie",
                    f"{PHONE_COOKIE}={key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax",
                )
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return True
            return False
        if secrets.compare_digest(self._cookie_value(PHONE_COOKIE), key):
            return False
        if path.startswith("/api/"):
            self.error("Phone access key required", 401)
        else:
            self._send(403, PHONE_DENIED_HTML.encode("utf-8"), "text/html; charset=utf-8")
        return True

    def route(self):
        parsed = urllib.parse.urlparse(self.path)
        return parsed.path, urllib.parse.parse_qs(parsed.query)

    # -- verbs ----------------------------------------------------------
    def do_GET(self):
        path, query = self.route()
        try:
            if self._phone_gate(path, query):
                return
            if path.startswith("/api/"):
                return self.handle_api("GET", path, query)
            if path == "/callback":
                return self.handle_callback(query)
            return self.serve_static(path)
        except Exception as exc:
            traceback.print_exc()
            _SERVER_LOG.exception("Unhandled GET %s", path)
            self.error(f"{type(exc).__name__}: {exc}", 500)

    def do_POST(self):
        path, query = self.route()
        try:
            if self._phone_gate(path, query):
                return
            if path.startswith("/api/"):
                return self.handle_api("POST", path, query)
            self.error("Not found", 404)
        except Exception as exc:
            traceback.print_exc()
            _SERVER_LOG.exception("Unhandled POST %s", path)
            self.error(f"{type(exc).__name__}: {exc}", 500)

    def do_DELETE(self):
        path, query = self.route()
        try:
            if self._phone_gate(path, query):
                return
            if path.startswith("/api/"):
                return self.handle_api("DELETE", path, query)
            self.error("Not found", 404)
        except Exception as exc:
            traceback.print_exc()
            _SERVER_LOG.exception("Unhandled DELETE %s", path)
            self.error(f"{type(exc).__name__}: {exc}", 500)

    def do_PATCH(self):
        path, query = self.route()
        try:
            if self._phone_gate(path, query):
                return
            if path.startswith("/api/"):
                return self.handle_api("PATCH", path, query)
            self.error("Not found", 404)
        except Exception as exc:
            traceback.print_exc()
            _SERVER_LOG.exception("Unhandled PATCH %s", path)
            self.error(f"{type(exc).__name__}: {exc}", 500)

    def do_HEAD(self):
        return self.do_GET()

    # -- API ------------------------------------------------------------
    def handle_iconlab(self, method: str, path: str, query: dict):
        """Adapt the local HTTP handler to the HTTP-agnostic Icon Lab API.

        Reference uploads are raw image bytes (not multipart) with metadata in
        ASCII X-Iconlab-* headers; everything else is small JSON.  No route
        here starts a model except the explicit POST .../jobs or jobs/resume.
        """
        body = None
        raw = None
        upload = bool(re.match(r"^/api/iconlab/projects/[^/]+/references$", path)) and method == "POST"
        if upload:
            length = int(self.headers.get("Content-Length") or 0)
            if length > iconlab.MAX_REFERENCE_BYTES:
                _drain(self.rfile, length)
                return self.error("That reference is larger than the 20 MB limit. Nothing was attached.", 413)
            raw = self.rfile.read(length) if length > 0 else b""
        elif method in ("POST", "PATCH", "PUT"):
            body = self.body_json()
        try:
            result = iconlab.dispatch(method, path, query, body, raw=raw, headers=dict(self.headers.items()))
        except iconlab.IconLabError as exc:
            return self.error(str(exc), exc.status)
        except Exception as exc:  # decode/validation failures in a local action
            traceback.print_exc()
            return self.error(f"Icon Lab action failed: {type(exc).__name__}: {exc}", 500)
        if isinstance(result, dict) and "__file__" in result:
            return self.serve_file(result["__file__"], result.get("mime") or "application/octet-stream")
        return self.json(result)

    def handle_lantern(self, method: str, path: str, query: dict):
        """Read-only Lantern hand-off API: list cards and build Yackorder 7z exports."""
        if method not in ("GET", "HEAD"):
            return self.error("The Lantern export API is read-only.", 405)

        if path == "/api/lantern":
            return self.json({
                "ok": True,
                "service": appinfo.APP_NAME,
                "apiVersion": 1,
                "format": "yackorder-archive",
                "archiveVersion": 1,
                "categories": list(lantern_export.CATEGORIES),
                "defaultCategory": lantern_export.DEFAULT_CATEGORY,
                "localCardIdPrefix": lantern_export.LOCAL_ID_PREFIX,
                "cardIdRule": (
                    "Published cards keep their Yoto cardId. Unpublished cards get a "
                    "persistent mym + 5-character local id; pass cardId= to choose a "
                    "new 5-12 character id for an unpublished card."
                ),
                "endpoints": {
                    "list": "/api/lantern/cards",
                    "card": "/api/lantern/cards/{jobId}/{cardIndex}",
                    "archive": "/api/lantern/cards/{jobId}/{cardIndex}/archive.7z?category=stories",
                },
            })

        if path == "/api/lantern/cards":
            return self.json({"cards": jobs.lantern_list()})

        match = re.fullmatch(
            r"/api/lantern/cards/([A-Za-z0-9._-]+)/(\d+)(/archive\.7z)?", path
        )
        if not match:
            return self.error("Not found", 404)
        job_id = match.group(1)
        card_index = int(match.group(2))
        wants_archive = bool(match.group(3))
        try:
            job = jobs.get(job_id)
        except KeyError:
            return self.error("No such job", 404)

        if not wants_archive:
            try:
                card = lantern_export.find_card(job, card_index)
                return self.json(jobs.lantern_card_meta(job, card))
            except lantern_export.LanternExportError as exc:
                return self.error(str(exc), exc.status)
            except (KeyError, TypeError, ValueError) as exc:
                return self.error(str(exc), 400)

        try:
            requested_id = (query.get("cardId") or [None])[0]
            category = (query.get("category") or [None])[0]
            card_id = jobs.lantern_card_id(job_id, card_index, requested_id=requested_id)
            chosen_category = jobs.lantern_category(job_id, category)
            with tempfile.TemporaryDirectory(prefix="mym-lantern-download-") as tmp:
                built = lantern_export.build_job_archive(
                    jobs._job_dir(job_id),
                    job,
                    card_index,
                    card_id=card_id,
                    category=chosen_category,
                    output_dir=Path(tmp),
                )
                return self.send_archive_download(built.path, built.filename)
        except lantern_export.LanternExportError as exc:
            return self.error(str(exc), exc.status)
        except ValueError as exc:
            return self.error(str(exc), 400)
        except KeyError:
            return self.error("No such job or card", 404)
        except Exception as exc:  # noqa: BLE001 - surface a local actionable error
            traceback.print_exc()
            return self.error(f"Lantern export failed: {type(exc).__name__}: {exc}", 500)

    def handle_api(self, method: str, path: str, query: dict):
        if path == "/api/lantern" or path.startswith("/api/lantern/"):
            return self.handle_lantern(method, path, query)
        if path == "/api/iconlab" or path.startswith("/api/iconlab/"):
            return self.handle_iconlab(method, path, query)
        if path == "/api/coverlab" or path.startswith("/api/coverlab/"):
            try:
                body = self.body_json() if method in ("POST", "PATCH", "PUT") else None
                result = coverlab.dispatch(method, path, query, body)
            except coverlab.CoverLabError as exc:
                return self.error(str(exc), exc.status)
            except Exception as exc:
                traceback.print_exc()
                return self.error(f"Cover Art Lab action failed: {type(exc).__name__}: {exc}", 500)
            if isinstance(result, dict) and "__file__" in result:
                return self.serve_file(result["__file__"], result.get("mime") or "application/octet-stream")
            return self.json(result)
        if path == "/api/coverupgrade" or path.startswith("/api/coverupgrade/"):
            try:
                body = self.body_json() if method in ("POST", "PATCH", "PUT", "DELETE") else None
                result = coverupgrade.dispatch(method, path, query, body)
            except coverupgrade.CoverUpgradeError as exc:
                return self.error(str(exc), exc.status)
            except Exception as exc:
                traceback.print_exc()
                return self.error(f"Cover Upgrader action failed: {type(exc).__name__}: {exc}", 500)
            if isinstance(result, dict) and "__file__" in result:
                return self.serve_file(result["__file__"], result.get("mime") or "application/octet-stream")
            return self.json(result)
        job_match = re.match(r"^/api/job/([A-Za-z0-9._-]+)(/.*)?$", path)
        library_match = re.match(r"^/api/library/([^/]+)(/.*)?$", path)
        yoto_card_match = re.match(r"^/api/yoto/card/([A-Za-z0-9._-]+)(/.*)?$", path)
        yoto_icon_match = re.match(r"^/api/yoto/icon/([A-Za-z0-9._-]+)\.png$", path)

        if path == "/api/health":
            return self.json({"ok": True, "version": 1, "port": PORT, "ffmpeg": _has_ffmpeg()})

        # -- icon review library (staged 16x16 icons + their sources) ----
        # Read-only: the icon foundry owns iconlib; this only lists it and
        # hands the browser each icon PNG and its picture-book page JPEG.
        if path == "/api/icons/library" and method == "GET":
            return self.json(iconreview.index())

        if path == "/api/icons/library/gallery" and method == "GET":
            try:
                return self.json(iconreview.gallery())
            except iconreview.ReviewError as exc:
                return self.error(str(exc), 400)

        icon_book_match = re.match(
            r"^/api/icons/library/book/([A-Za-z0-9._-]+)$", path)
        if icon_book_match and method == "GET":
            try:
                return self.json(iconreview.book(icon_book_match.group(1)))
            except iconreview.NotFound as exc:
                return self.error(str(exc), 404)
            except iconreview.ReviewError as exc:
                return self.error(str(exc), 400)

        icon_png_match = re.match(
            r"^/api/icons/library/icon/([A-Za-z0-9._-]+)/(\d+)\.png$", path)
        if icon_png_match and method == "GET":
            try:
                target = iconreview.icon_file(
                    icon_png_match.group(1), int(icon_png_match.group(2)))
            except iconreview.NotFound as exc:
                return self.error(str(exc), 404)
            return self.serve_file(target, "image/png")

        icon_page_match = re.match(
            r"^/api/icons/library/page/([A-Za-z0-9._-]+)/(\d+)$", path)
        if icon_page_match and method == "GET":
            try:
                target, content_type = iconreview.page_file(
                    icon_page_match.group(1), int(icon_page_match.group(2)))
            except iconreview.NotFound as exc:
                return self.error(str(exc), 404)
            return self.serve_file(target, content_type)

        if path == "/api/icons/library/reviews" and method == "GET":
            try:
                return self.json(iconreview.review_batches())
            except iconreview.ReviewError as exc:
                return self.error(str(exc), 400)

        review_decision_match = re.match(
            r"^/api/icons/library/review/([A-Za-z0-9_-]+)/decision$", path)
        if review_decision_match and method == "POST":
            try:
                return self.json(iconreview.save_review_decision(
                    review_decision_match.group(1), self.body_json()))
            except iconreview.NotFound as exc:
                return self.error(str(exc), 404)
            except iconreview.ReviewError as exc:
                return self.error(str(exc), 400)

        icon_review_match = re.match(
            r"^/api/icons/library/review/([A-Za-z0-9_-]+)/([a-z]+\d+)/(original|a|b|c|d)\.png$",
            path)
        if icon_review_match and method == "GET":
            try:
                target = iconreview.review_asset(
                    icon_review_match.group(1), icon_review_match.group(2),
                    icon_review_match.group(3))
            except iconreview.NotFound as exc:
                return self.error(str(exc), 404)
            return self.serve_file(target, "image/png")

        if path == "/api/config" and method == "GET":
            holdwatch.kick()
            return self.json(config.public_view())

        if path == "/api/config" and method == "POST":
            patch = self.body_json()
            config.save(_config_patch(patch))
            return self.json(config.public_view())

        if path == "/api/diagnostics/status" and method == "GET":
            return self.json(diagnostics.status())

        if path == "/api/diagnostics/report" and method == "POST":
            body = self.body_json()
            try:
                report = diagnostics.build_report(
                    str(body.get("category") or "bug"),
                    str(body.get("message") or ""),
                    client=body.get("client"))
                return self.json(report)
            except Exception as exc:  # noqa: BLE001
                return self.error("Could not build the report: %s" % exc, 400)

        if path == "/api/diagnostics/issue" and method == "POST":
            body = self.body_json()
            try:
                return self.json(diagnostics.issue_link(
                    str(body.get("category") or "bug"),
                    str(body.get("message") or ""),
                    client=body.get("client")))
            except Exception as exc:  # noqa: BLE001
                return self.error("Could not build the issue link: %s" % exc, 400)

        if path == "/api/diagnostics/send" and method == "POST":
            body = self.body_json()
            auto = bool(body.get("auto"))
            if auto and not bool(config.get("diagnostics", "enabled",
                                             default=False)):
                return self.error("Automatic reports are turned off.", 403)
            try:
                result = diagnostics.send_report(
                    str(body.get("category") or "bug"),
                    str(body.get("message") or ""),
                    client=body.get("client"), auto=auto)
                return self.json(result)
            except diagnostics.DiagnosticsError as exc:
                return self.error(str(exc), 409)
            except Exception as exc:  # noqa: BLE001
                return self.error("Report could not be sent: %s" % exc, 502)

        if path == "/api/keys/import" and method == "POST":
            # Recover TorBox/Premiumize keys from the installed Stremio
            # profile (Torrentio's addon URL embeds them). Only empty slots
            # are filled — a pasted key always wins. Keys are never echoed:
            # the response is the usual masked config view plus which
            # providers were found.
            found = stremio.discover_provider_keys()
            patch = {}
            imported = {}
            for prov, key in found.items():
                if prov not in debrid.PROVIDERS or not key:
                    continue
                current = config.get(prov, "apiKey", default="")
                imported[prov] = not bool(current)
                if not current:
                    patch[prov] = {"apiKey": key}
            if patch:
                config.save(patch)
            view = config.public_view()
            view["imported"] = imported
            view["discovered"] = sorted(found)
            return self.json(view)

        if path == "/api/search" and method == "GET":
            text = (query.get("q") or [""])[0]
            source_list = (query.get("sources") or
                           ["librivox,archive,youtube,spotify,abb,mam,stremio,epic,overdrive,hoopla"])[0]
            chosen = tuple(s.strip() for s in source_list.split(",") if s.strip())
            field = sources.normalize_search_field(
                (query.get("field") or ["auto"])[0])
            try:
                limit = max(1, min(60, int((query.get("limit") or ["20"])[0])))
            except ValueError:
                limit = 20
            lib_slugs = libby.configured_slugs()
            diagnostics.usage("search")
            diagnostics.crumb("search sources=%s field=%s"
                              % (",".join(chosen), field))
            result = sources.search(text, sources=chosen, limit=limit,
                                    library_slug=lib_slugs, field=field)
            if "hoopla" not in chosen:
                result["hoopla"] = None
            return self.json(result)

        if path == "/api/item" and method == "GET":
            source = (query.get("source") or [""])[0]
            source_id = (query.get("id") or [""])[0]
            detail = sources.item_detail(source, source_id)
            return self.json(_trim_detail(detail))

        if path == "/api/stremio/episodes" and method == "GET":
            # The episode picker: Stremio search hits name a SHOW, and the
            # torrents live per episode.
            imdb = (query.get("imdb") or [""])[0].strip()
            if not imdb:
                return self.error("Missing imdb id.", 400)
            try:
                return self.json(sources.stremio_episodes(imdb))
            except Exception as exc:  # noqa: BLE001 - addon/network failure
                return self.error(str(exc), 502)

        if path == "/api/streams" and method == "GET":
            # Everything the Links dialog needs: release metadata plus one
            # row per provider (availability, seeds/peers, file list).
            source = (query.get("source") or [""])[0]
            source_id = (query.get("id") or [""])[0]
            return self.json(sources.account_streams(source, source_id))

        if path == "/api/streams/queue" and method == "POST":
            # Explicit state change: add the magnet so the provider reports
            # seeds/peers and a file list.
            body = self.body_json()
            source, source_id = body.get("source"), body.get("id")
            try:
                queued = sources.queue_release(source, source_id,
                                               body.get("provider") or "")
                payload = sources.account_streams(source, source_id)
            except ValueError as exc:
                return self.error(str(exc), 400)
            payload["queued"] = queued
            return self.json(payload)

        if path == "/api/library" and method == "GET":
            return self.json({"books": library.all()})

        if path == "/api/library" and method == "POST":
            body = self.body_json()
            try:
                book = library.add(body.get("source"), body.get("id"),
                                   provider=body.get("provider") or "")
            except ValueError as exc:
                return self.error(str(exc), 409)
            return self.json(book)

        if path == "/api/hoopla" and method == "GET":
            # Hoopla publishes no search API, so the catalogue comes from their
            # public search page rendered in a throwaway headless Chrome. Slow
            # (~5 s first time, cached after), which is why the panel asks for
            # it separately instead of blocking the main search.
            text = (query.get("q") or [""])[0]
            field = sources.normalize_search_field(
                (query.get("field") or ["auto"])[0])
            try:
                limit = max(1, min(48, int((query.get("limit") or ["24"])[0])))
            except ValueError:
                limit = 24
            return self.json({
                "query": text,
                "field": field,
                "available": sources.hoopla_available(),
                "captureAvailable": hoopla.capture_available(),
                "results": sources.hoopla_search(text, limit, field=field),
            })

        if path == "/api/hoopla/capture" and method == "POST":
            body = self.body_json()
            try:
                state = hoopla.start_capture(
                    body.get("id") or "",
                    title=body.get("title") or "",
                    author=body.get("author") or "",
                    cover=body.get("cover") or "",
                    deep_link=body.get("url") or body.get("deepLink") or "",
                )
            except hoopla.HooplaError as exc:
                return self.error(str(exc), 409)
            return self.json(state)

        if path == "/api/hoopla/capture" and method == "GET":
            return self.json(hoopla.capture_state((query.get("id") or [""])[0]))

        if path == "/api/hoopla/capture/stop" and method == "POST":
            body = self.body_json()
            return self.json(hoopla.stop_capture(body.get("id") or ""))

        if path == "/api/spotify/status" and method == "GET":
            return self.json(spotify_capture.status())

        if path == "/api/spotify/capture" and method == "POST":
            body = self.body_json()
            try:
                state = spotify_capture.start_capture(
                    body.get("id") or body.get("sourceId") or "",
                    title=body.get("title") or "",
                    author=body.get("author") or "",
                    cover=body.get("cover") or "",
                    deep_link=body.get("url") or body.get("deepLink") or "",
                )
            except spotify_capture.SpotifyCaptureError as exc:
                return self.error(str(exc), 409)
            return self.json(state)

        if path == "/api/spotify/capture" and method == "GET":
            return self.json(spotify_capture.capture_state((query.get("id") or [""])[0]))

        if path == "/api/spotify/capture/stop" and method == "POST":
            body = self.body_json()
            return self.json(spotify_capture.stop_capture(body.get("id") or ""))

        if path == "/api/youtube/status" and method == "GET":
            # yt-dlp is a local runtime dependency; the panel asks once per
            # settings open instead of on every search.
            return self.json({
                "ytdlp": youtube.status(),
                "auth": youtube.auth_status(probe=False),
                "config": config.public_view()["youtube"],
            })

        if path == "/api/youtube/auth" and method == "POST":
            # Deliberately an explicit button: reading a browser cookie jar
            # can be slow, and a locked Chrome profile has to be explained to
            # the user rather than swallowed.
            return self.json(youtube.auth_status(probe=True))

        if path == "/api/youtube/links" and method == "POST":
            # Paste a playlist or a list of URLs; every entry becomes a pick.
            body = self.body_json()
            state = youtube.status()
            if not state.get("available"):
                return self.error(state.get("error") or "yt-dlp is missing", 400)
            try:
                limit = max(1, min(200, int(body.get("limit") or 200)))
            except (TypeError, ValueError):
                limit = 200
            try:
                result = youtube.resolve_links(str(body.get("urls") or ""), limit=limit)
            except Exception as exc:  # noqa: BLE001 - reported to the dialog
                return self.error(f"YouTube could not read those links: {exc}", 502)
            return self.json(result)

        if path == "/api/youtube/cookies" and method == "POST":
            picked = _pick_cookie_file()
            return self.json({"path": picked or "", "cancelled": not picked})

        if path == "/api/suggest" and method == "GET":
            text = (query.get("q") or [""])[0]
            return self.json({"suggestions": _suggest(text)})

        if path == "/api/library/window" and method == "POST":
            body = self.body_json()
            try:
                return self.json(open_library_window(body.get("url") or ""))
            except ValueError as exc:
                return self.error(str(exc), 400)

        if path == "/api/hoopla/status" and method == "GET":
            return self.json(hoopla.status())

        # -- Libby libraries + account actions (search lives in /api/search)
        if path == "/api/libby/libraries" and method == "GET":
            text = (query.get("q") or [""])[0].strip()
            try:
                limit = max(1, min(25, int((query.get("limit") or ["10"])[0])))
            except ValueError:
                limit = 10
            if not text:
                return self.json({"query": "", "results": []})
            try:
                results = libby.lookup_libraries(text, limit)
                if not results:
                    try:
                        results = [libby.resolve_library(text)]
                    except libby.LibbyError:
                        results = []
                return self.json({"query": text, "results": results})
            except libby.LibbyError as exc:
                return self.error(str(exc), 502)

        if path == "/api/libby/connect" and method == "POST":
            body = self.body_json()
            try:
                result = libby.connect_source(
                    body.get("slug") or "",
                    name=str(body.get("name") or ""),
                    card_number=str(body.get("cardNumber") or ""),
                    pin=str(body.get("pin") or ""),
                    ils=str(body.get("ils") or ""),
                )
                return self.json(result)
            except libby.LibbyNeedsIls as exc:
                return self.json({
                    "error": str(exc), "needsIls": True,
                    "options": exc.options,
                }, status=409)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)

        if path == "/api/libby/source/remove" and method == "POST":
            body = self.body_json()
            slug = str(body.get("slug") or "")
            try:
                result = libby.remove_source(slug)
                holdwatch.forget_library(slug)
                return self.json(result)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)

        if path == "/api/libby/status" and method == "GET":
            holdwatch.kick()
            return self.json(libby.status(resolve_names=True))

        if path == "/api/libby/loans" and method == "GET":
            errors: list[str] = []
            try:
                rows = libby.loans_rows(errors=errors)
                hold_rows = libby.holds_rows(errors=errors, force=False)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            return self.json({"loans": rows, "holds": hold_rows,
                              "errors": errors, "status": libby.status()})

        if path == "/api/libby/holds" and method == "GET":
            errors: list[str] = []
            try:
                hold_rows = libby.holds_rows(errors=errors)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            return self.json({"holds": hold_rows, "errors": errors,
                              "status": libby.status(),
                              "watch": holdwatch.status()})

        if path == "/api/libby/hold" and method == "POST":
            body = self.body_json()
            try:
                hold = libby.place_hold(body.get("id") or "",
                                        slug=body.get("slug") or None)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            holdwatch.track_hold(hold, reset=True)
            return self.json({"ok": True, "hold": hold})

        if path == "/api/libby/hold/cancel" and method == "POST":
            body = self.body_json()
            title_id = body.get("id") or ""
            try:
                result = libby.cancel_hold(title_id)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            holdwatch.untrack_hold(title_id)
            return self.json(result)

        if path == "/api/libby/watch" and method == "GET":
            return self.json(holdwatch.status())

        if path == "/api/libby/watch/check" and method == "POST":
            return self.json(holdwatch.check_ready_holds(background=True))

        if path == "/api/libby/borrow" and method == "POST":
            body = self.body_json()
            try:
                loan = libby.borrow(body.get("id") or "",
                                    title_format=body.get("format") or "audiobook",
                                    slug=body.get("slug") or None)
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            return self.json({"ok": True, "loan": loan})

        if path == "/api/libby/return" and method == "POST":
            body = self.body_json()
            try:
                result = libby.return_title(body.get("id") or "")
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            return self.json(result)

        if path == "/api/libby/download" and method == "POST":
            body = self.body_json()
            try:
                # The app's button promises both: download the MP3 and make
                # the card. Holdwatch uses libby.start_download() directly
                # with its own card step, so it opts out.
                state = libby.start_download(
                    body.get("id") or "",
                    make_card=bool(body.get("makeCard", True)),
                )
            except libby.LibbyError as exc:
                return self.error(str(exc), 409)
            return self.json(state)

        if path == "/api/libby/downloads" and method == "GET":
            return self.json({"downloads": libby.downloads()})

        if path == "/api/libby/download" and method == "GET":
            title_id = (query.get("id") or [""])[0]
            return self.json(libby.download_state(title_id))

        if path == "/api/jobs" and method == "GET":
            return self.json({"jobs": [jobs.public_job(j) for j in jobs.list_jobs()]})

        if path == "/api/job" and method == "POST":
            body = self.body_json()
            try:
                job = jobs.create(body.get("source"), body.get("id"),
                                  options=body.get("options") or {},
                                  provider=body.get("provider") or "")
            except ValueError as exc:
                return self.error(str(exc), 400)
            diagnostics.usage("job_create")
            diagnostics.crumb("job create source=%s" % body.get("source"))
            return self.json(jobs.public_job(job))

        if path == "/api/card" and method == "POST":
            # One Epic card, immediately: the import queue is for the whole
            # plan, this is the "build this single card now" path.
            body = self.body_json()
            try:
                job = jobs.create_card(
                    body.get("books") or [],
                    title=body.get("title") or "",
                    author=body.get("author") or "",
                    options=body.get("options") or {},
                    tag=body.get("tag") or "")
            except ValueError as exc:
                return self.error(str(exc), 400)
            return self.json(jobs.public_job(job))

        if path == "/api/compile" and method == "POST":
            # One card from many picks: YouTube videos, archive/LibriVox books,
            # or a mixture. The basket lives in the browser; this is the only
            # place it turns into work.
            body = self.body_json()
            try:
                job = jobs.create_compile(
                    body.get("items") or [],
                    title=body.get("title") or "",
                    author=body.get("author") or "",
                    options=body.get("options") or {},
                )
            except ValueError as exc:
                return self.error(str(exc), 400)
            return self.json(jobs.public_job(job))

        if path == "/api/cards/import" and method == "POST":
            # The Epic card plan: a whole shelf of cards in one request. The
            # queue lives in service/jobs.py so it survives a closed tab.
            body = self.body_json()
            try:
                state = jobs.enqueue_import(
                    body.get("cards") or [], tag=body.get("tag") or "")
            except ValueError as exc:
                return self.error(str(exc), 400)
            return self.json(state)

        if path == "/api/cards/import" and method == "GET":
            return self.json(jobs.import_state())

        if path == "/api/preview" and method == "GET":
            # Audition a search result before committing to a multi-hour
            # download: hand back the first chapter's URL for the browser's
            # own audio element to stream.
            source = (query.get("source") or [""])[0]
            source_id = (query.get("id") or [""])[0]
            detail = sources.item_detail(source, source_id)
            chapters = detail.get("chapters") or []
            if not chapters:
                return self.error("That item has no audio files to preview", 404)
            first = chapters[0]
            # Debrid chapters carry provider ids instead of a URL; mint the
            # preview link now (it only has to live as long as the preview).
            try:
                stream_url = sources.playable_url(detail, 0)
            except Exception as exc:  # noqa: BLE001 - report, never 500 blindly
                return self.error(f"Could not get a playback link: {exc}", 502)
            if not stream_url:
                return self.error("That item has no audio files to preview", 404)
            return self.json({
                # Same-origin so the player can be tapped by the recorder
                # without a cross-origin taint silencing it.
                "url": "/api/stream?" + urllib.parse.urlencode({"url": stream_url}),
                "originUrl": stream_url,
                "title": first["title"],
                "duration": first["duration"],
                "book": detail.get("title") or "",
                "chapterCount": len(chapters),
            })

        if path == "/api/stream" and method == "GET":
            return self.serve_remote((query.get("url") or [""])[0])

        if path == "/api/record" and method == "POST":
            length = int(self.headers.get("Content-Length") or 0)
            if length > jobs.MAX_RECORD_BYTES:
                # jobs.create_recording refuses it before reading a byte, but the
                # browser is still sending: swallow the body so the keep-alive
                # connection does not desync into the next request.
                _drain(self.rfile, length)
            try:
                job = jobs.create_recording(
                    self.rfile,
                    length,
                    content_type=self.headers.get("Content-Type") or "",
                    title=(query.get("title") or [""])[0],
                    author=(query.get("author") or [""])[0],
                )
            except ValueError as exc:
                return self.error(str(exc), 400)
            return self.json(jobs.public_job(job))

        if path == "/api/import/pick" and method == "POST":
            paths = _pick_local_files()
            if not paths:
                return self.json({"cancelled": True})
            body = self.body_json()
            job = jobs.create_local(paths, title=body.get("title") or "",
                                    author=body.get("author") or "",
                                    options=body.get("options") or {})
            return self.json(jobs.public_job(job))

        if path == "/api/import" and method == "POST":
            body = self.body_json()
            raw_paths = body.get("paths") or []
            if isinstance(raw_paths, str):
                raw_paths = [raw_paths]
            job = jobs.create_local(raw_paths, title=body.get("title") or "",
                                    author=body.get("author") or "",
                                    options=body.get("options") or {})
            return self.json(jobs.public_job(job))

        if path == "/api/folder/pick" and method == "POST":
            picked = _pick_folder()
            return self.json({"path": picked or "", "cancelled": not picked})

        if path == "/api/jobs/root" and method == "POST":
            body = self.body_json()
            try:
                target = _validate_jobs_root(str(body.get("path") or ""))
            except ValueError as exc:
                return self.error(str(exc), 400)
            move_old = jobs.JOB_ROOT
            patch = {"options": {"jobsRoot": "" if target == (config.APP_DIR / "jobs").resolve()
                                 else str(target)}}
            if body.get("move") and move_old.exists() and move_old.resolve() != target:
                # Files are moved by the NEXT launch, never under a running
                # app: a live worker would recreate the old folder mid-move.
                patch["options"]["jobsRootMoveFrom"] = str(move_old)
            config.save(patch)
            return self.json({
                "jobsRoot": str(target),
                "effectiveNow": str(jobs.JOB_ROOT),
                "restart": str(target) != str(jobs.JOB_ROOT),
                "movePending": bool(patch["options"].get("jobsRootMoveFrom")),
            })

        if path == "/api/yoto/connect" and method == "POST":
            return self.json(yoto.authorize_url())

        if path == "/api/yoto/disconnect" and method == "POST":
            yoto.disconnect()
            return self.json(config.public_view())

        if path == "/api/yoto/status" and method == "GET":
            view = config.public_view()
            return self.json(view["yoto"])

        # -- the real Yoto library ---------------------------------------
        if path == "/api/yoto/cards" and method == "GET":
            force = (query.get("refresh") or ["0"])[0] not in ("0", "false", "")
            try:
                return self.json({
                    "cards": yotolib.list_cards(force=force),
                    "connected": True,
                })
            except yoto.NotConnected as exc:
                return self.error(str(exc), 401)
            except yotolib.NeedsScope as exc:
                return self.error(str(exc), 403)
            except yoto.YotoError as exc:
                return self.error(str(exc), 502)

        if yoto_icon_match and method == "GET":
            # Same-origin pixel icons for the studio's canvas.
            try:
                data = yotolib.icon_bytes(yoto_icon_match.group(1))
            except ValueError:
                return self.error("No such icon", 404)
            return self._send(200, data, "image/png", {
                "Cache-Control": "public, max-age=86400",
            })

        if yoto_card_match:
            card_id = yoto_card_match.group(1)
            tail = yoto_card_match.group(2) or ""
            try:
                if tail == "" and method == "GET":
                    return self.json(yotolib.get_card(card_id))

                if tail == "/meta" and method == "POST":
                    body = self.body_json()
                    return self.json(yotolib.update_meta(
                        card_id,
                        title=body.get("title"),
                        author=body.get("author"),
                    ))

                if tail == "/cover" and method == "POST":
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > jobs.MAX_COVER_BYTES:
                        _drain(self.rfile, length)
                        return self.error("That image is too large.", 413)
                    data = self.rfile.read(length) if length else b""
                    return self.json(yotolib.set_cover(card_id, data))

                if tail == "/icon" and method == "POST":
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > jobs.MAX_ICON_BYTES:
                        _drain(self.rfile, length)
                        return self.error("That image is too large for a 16×16 icon.", 413)
                    data = self.rfile.read(length) if length else b""
                    chapter = (query.get("chapter") or [""])[0]
                    return self.json(yotolib.set_icon(card_id, chapter, data))

                if tail == "/design" and method == "GET":
                    return self.json(yotolib.design(card_id))

                if tail == "/cover.jpg" and method == "GET":
                    data, content_type = yotolib.cover_bytes(card_id)
                    return self._send(200, data, content_type)

                if tail == "" and method == "DELETE":
                    yotolib.delete_card(card_id)
                    return self.json({"deleted": card_id})

                return self.error("Not found", 404)
            except yotolib.NeedsScope as exc:
                return self.error(str(exc), 403)
            except yoto.NotConnected as exc:
                return self.error(str(exc), 401)
            except ValueError as exc:
                return self.error(str(exc), 400)
            except yoto.YotoError as exc:
                return self.error(str(exc), 502)

        if path == "/api/stats" and method == "GET":
            return self.json(_stats())

        if library_match:
            key = urllib.parse.unquote(library_match.group(1))
            tail = library_match.group(2) or ""
            try:
                book = library.get(key)
            except KeyError:
                return self.error("No such saved book", 404)

            track_match = re.match(r"^/track/(\d+)$", tail)
            if track_match and method == "GET":
                try:
                    url = library.track_url(book, int(track_match.group(1)) - 1)
                except (KeyError, ValueError) as exc:
                    return self.error(str(exc), 404)
                except Exception as exc:  # noqa: BLE001
                    return self.error(f"Could not get a playback link: {exc}", 502)
                library.touch(key)
                # Same-origin hop: the browser follows this to the relay, so
                # the recorder keeps working and Range is preserved. The
                # provider link is minted fresh here, never stored.
                return self.redirect("/api/stream?" +
                                     urllib.parse.urlencode({"url": url}))

            if tail == "" and method == "DELETE":
                library.remove(key)
                return self.json({"deleted": key})

            return self.error("Not found", 404)

        if job_match:
            job_id = job_match.group(1)
            tail = job_match.group(2) or ""
            try:
                job = jobs.get(job_id)
            except KeyError:
                return self.error("No such job", 404)

            if tail == "" and method == "GET":
                return self.json(jobs.public_job(job))

            if tail == "/resume" and method == "POST":
                return self.json(jobs.public_job(jobs.resume(job_id)))

            if tail == "/cancel" and method == "POST":
                return self.json(jobs.public_job(jobs.cancel(job_id)))

            if tail == "/publish" and method == "POST":
                body = self.body_json()
                card_index = body.get("cardIndex")
                return self.json(jobs.public_job(jobs.publish(job_id, card_index=card_index)))

            if tail == "/design" and method == "GET":
                card_index = (query.get("card") or [None])[0]
                return self.json(jobs.design(job_id, int(card_index) if card_index else None))

            if tail == "/icon" and method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                if length > jobs.MAX_ICON_BYTES:
                    # The browser is still sending; drain so keep-alive does not
                    # desync into the next request.
                    _drain(self.rfile, length)
                    return self.error("That image is too large for a 16×16 icon.", 413)
                data = self.rfile.read(length) if length else b""
                try:
                    card_index = int((query.get("card") or ["1"])[0])
                    number = int((query.get("track") or ["1"])[0])
                    return self.json(jobs.save_icon(job_id, card_index, number, data))
                except (TypeError, ValueError) as exc:
                    return self.error(str(exc), 400)

            if tail == "/icon" and method == "DELETE":
                try:
                    card_index = int((query.get("card") or ["1"])[0])
                    number = int((query.get("track") or ["1"])[0])
                    return self.json(jobs.remove_icon(job_id, card_index, number))
                except (TypeError, ValueError) as exc:
                    return self.error(str(exc), 400)

            icon_match = re.match(r"^/icon/(\d+)/(\d+)\.png$", tail)
            if icon_match and method == "GET":
                return self.serve_file(
                    jobs.icon_path(job_id, int(icon_match.group(1)), int(icon_match.group(2))),
                    "image/png",
                )

            if tail == "/meta" and method == "POST":
                body = self.body_json()
                try:
                    return self.json(jobs.update_meta(
                        job_id, title=body.get("title"), author=body.get("author")))
                except ValueError as exc:
                    return self.error(str(exc), 400)

            if tail == "/cover" and method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                if length > jobs.MAX_COVER_BYTES:
                    _drain(self.rfile, length)
                    return self.error("That image is too large for a cover.", 413)
                data = self.rfile.read(length) if length else b""
                try:
                    return self.json(jobs.save_cover(job_id, data))
                except ValueError as exc:
                    return self.error(str(exc), 400)

            if tail == "/cover/generate" and method == "POST":
                try:
                    return self.json(jobs.generate_cover(job_id))
                except ValueError as exc:
                    return self.error(str(exc), 400)

            track_rename = re.match(r"^/track/(\d+)/(\d+)/title$", tail)
            if track_rename and method == "POST":
                body = self.body_json()
                try:
                    return self.json(jobs.rename_track(
                        job_id, int(track_rename.group(1)),
                        int(track_rename.group(2)), body.get("title") or ""))
                except ValueError as exc:
                    return self.error(str(exc), 400)

            if tail == "/manifest" and method == "GET":
                manifest = Path(jobs._job_dir(job_id)) / "manifest.json"
                if not manifest.exists():
                    return self.error("No manifest yet", 404)
                self._send(200, manifest.read_bytes(), "application/json", {
                    "Content-Disposition": f'attachment; filename="{job_id}-manifest.json"'
                })
                return

            if tail == "/cover.jpg" and method == "GET":
                return self.serve_file(jobs._job_dir(job_id) / "cover.jpg", "image/jpeg")

            track_match = re.match(r"^/track/(\d+)$", tail)
            if track_match:
                number = int(track_match.group(1))
                track = next((t for t in job.get("tracks") or [] if t["number"] == number), None)
                if not track:
                    return self.error("No such track", 404)
                return self.serve_file(jobs._job_dir(job_id) / "audio" / track["file"], "audio/mpeg")

            if tail == "" and method == "DELETE":
                keep = (query.get("keep") or ["0"])[0] not in ("0", "false", "")
                remove_torrent = (query.get("torrent") or ["0"])[0] not in ("0", "false", "")
                note = jobs.delete(job_id, keep_audio=keep,
                                   remove_torrent=remove_torrent)
                return self.json({"deleted": job_id, "note": note or ""})

        return self.error("Not found", 404)

    # -- OAuth callback -------------------------------------------------
    def handle_callback(self, query: dict):
        error = (query.get("error") or [""])[0]
        if error:
            return self._html_page(
                "Sign-in cancelled",
                f"<p>{_escape((query.get('error_description') or [error])[0])}</p>"
                "<p>You can close this tab and try again.</p>",
                ok=False,
            )
        code = (query.get("code") or [""])[0]
        state = (query.get("state") or [""])[0]
        if not code:
            return self._html_page("Sign-in failed", "<p>No authorisation code came back.</p>", ok=False)
        try:
            yoto.exchange_code(code, state)
        except Exception as exc:
            return self._html_page("Sign-in failed", f"<p>{_escape(str(exc))}</p>", ok=False)
        # Tell the waiting app tab straight away (do not make it rely on
        # guessed timers), then close the popup or bounce a same-tab sign-in
        # back to the editor.
        connected_script = """<script>
(function () {
  var opener = null;
  try { opener = window.opener; } catch (e) {}
  if (opener && !opener.closed) {
    // The app normally runs at 127.0.0.1 while this callback is localhost, so
    // a targetOrigin of our own origin would be dropped. The message carries
    // no data beyond "signed in", and the opener still checks its own origin.
    try { opener.postMessage({ type: 'ym-yoto-connected' }, '*'); } catch (e) {}
    setTimeout(function () { try { window.close(); } catch (e) {} }, 2200);
  } else {
    setTimeout(function () { window.location.replace('/'); }, 1800);
  }
})();
</script>"""
        return self._html_page(
            "Connected to Yoto",
            "<p>Michael Yoto Maker can now read and publish to your library.</p>"
            "<p>You can close this tab and go back to the editor.</p>"
            '<p><a href="/">Return to Michael Yoto Maker</a></p>',
            ok=True,
            script=connected_script,
        )

    def _html_page(self, title: str, body: str, ok: bool = True, script: str = ""):
        accent = "#39c37d" if ok else "#ff5f57"
        html = f"""<!doctype html><html><head><meta charset="utf-8"><title>{_escape(title)}</title>
<style>body{{margin:0;height:100vh;display:grid;place-items:center;background:#0e1014;
color:#e9ecf1;font:15px/1.5 "Segoe UI",system-ui,sans-serif}}
.card{{background:#161920;border:1px solid #2b313c;border-radius:14px;padding:34px 40px;
max-width:460px;box-shadow:0 12px 32px rgba(0,0,0,.42)}}
h1{{margin:0 0 12px;font-size:19px;color:{accent}}}p{{margin:8px 0;color:#b9c0cc}}
a{{color:#ffb020}}</style></head>
<body><div class="card"><h1>{_escape(title)}</h1>{body}</div>{script}</body></html>"""
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    # -- files ----------------------------------------------------------
    def serve_static(self, path: str):
        if path == "/":
            path = "/index.html"
        if any(path.startswith(prefix) for prefix in BLOCKED_PREFIXES):
            return self.error("Not found", 404)
        relative = urllib.parse.unquote(path).lstrip("/")
        target = (PROJECT_ROOT / relative).resolve()
        try:
            target.relative_to(PROJECT_ROOT)
        except ValueError:
            return self.error("Not found", 404)
        if not target.is_file():
            return self.error("Not found", 404)
        if target.suffix.lower() not in STATIC_ALLOWED:
            return self.error("Not found", 404)
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix.lower() in (".html", ".css", ".js", ".json"):
            content_type += "; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_archive_download(self, path: Path, filename: str):
        """Stream a generated 7z attachment without buffering it in memory."""
        path = Path(path)
        if not path.is_file():
            return self.error("File missing", 404)
        size = path.stat().st_size
        fallback = (
            filename.encode("ascii", "replace")
            .decode("ascii")
            .replace('"', "'")
            .replace("\r", "")
            .replace("\n", "")
        )
        encoded = urllib.parse.quote(filename, safe="")
        self.send_response(200)
        self.send_header("Content-Type", "application/x-7z-compressed")
        self.send_header("Content-Length", str(size))
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}',
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(1 << 20)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_file(self, path: Path, content_type: str):
        path = Path(path)
        if not path.is_file():
            return self.error("File missing", 404)
        size = path.stat().st_size
        range_header = self.headers.get("Range")
        start, end = 0, size - 1
        partial = False
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                if match.group(1):
                    start = int(match.group(1))
                if match.group(2):
                    end = min(int(match.group(2)), size - 1)
                if start > end:
                    start, end = 0, size - 1
                else:
                    partial = True
        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(1 << 18, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_remote(self, url: str):
        """Relay an audio stream through loopback.

        The player records by tapping its own <audio> element with the Web
        Audio API, and that only works when the media is same-origin. Proxying
        the preview through this service keeps the browser's media graph
        readable — and gives seeking a Range round-trip for free.
        """
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return self.error("Only http(s) audio can be streamed", 400)
        contact = str(config.get("archive", "contactEmail", default="") or "").strip()
        headers = {"User-Agent": "MichaelYotoMaker/0.1"
                   + (f" ({contact})" if contact else "")}
        range_header = self.headers.get("Range")
        if range_header:
            headers["Range"] = range_header
        try:
            upstream = requests.get(url, headers=headers, stream=True, timeout=30,
                                    allow_redirects=True)
        except requests.RequestException as exc:
            return self.error(f"Could not reach the source: {exc}", 502)
        with upstream:
            if upstream.status_code not in (200, 206):
                return self.error(f"Source returned HTTP {upstream.status_code}", 502)
            content_type = (upstream.headers.get("Content-Type") or "").strip()
            # A generic octet-stream makes some browsers refuse to sniff the
            # media; the CDNs do this for .m4b files with no extension.
            if not content_type or content_type.lower().startswith(
                    "application/octet-stream"):
                content_type = (mimetypes.guess_type(parsed.path)[0]
                                or "audio/mpeg")
            self.send_response(upstream.status_code)
            self.send_header("Content-Type", content_type)
            for header in ("Content-Length", "Content-Range"):
                value = upstream.headers.get(header)
                if value:
                    self.send_header(header, value)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                for chunk in upstream.iter_content(1 << 16):
                    if chunk:
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _has_ffmpeg() -> bool:
    try:
        audio.ffmpeg()
        return True
    except Exception:
        return False


def _drain(stream, length: int) -> None:
    """Read and discard an upload body we are not going to keep."""
    remaining = length
    while remaining > 0:
        chunk = stream.read(min(1 << 20, remaining))
        if not chunk:
            break
        remaining -= len(chunk)


def _escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _config_patch(body: dict) -> dict:
    """Whitelist what settings the browser may write."""
    patch: dict = {}
    for section in ("deepseek", "yoto", "archive", "options", "torbox",
                    "premiumize", "debrid", "abb", "mam", "youtube",
                    "stremio", "epic", "spotify"):
        if isinstance(body.get(section), dict):
            patch[section] = body[section]
    diag_in = body.get("diagnostics")
    if isinstance(diag_in, dict):
        clean: dict = {}
        if "enabled" in diag_in:
            clean["enabled"] = bool(diag_in.get("enabled"))
        if "relayUrl" in diag_in:
            raw = str(diag_in.get("relayUrl") or "").strip()
            clean["relayUrl"] = (appinfo.normalize_relay_url(raw)
                                 if raw else "")
        if clean:
            patch["diagnostics"] = clean
    # Library sources and their card/PIN are written only through the
    # dedicated /api/libby/* endpoints. Generic settings may still move the
    # MP3 output folder.
    library_in = body.get("library")
    if isinstance(library_in, dict) and "mp3Folder" in library_in:
        patch["library"] = {"mp3Folder": str(library_in.get("mp3Folder") or "")}
    # Never let the UI write token fields directly.
    yoto_patch = patch.get("yoto") or {}
    for key in ("accessToken", "refreshToken", "expiresAt"):
        yoto_patch.pop(key, None)
    # Provider order is a preference, not free text: keep only providers
    # this app actually implements.
    debrid_patch = patch.get("debrid")
    if isinstance(debrid_patch, dict):
        order = debrid_patch.get("providerOrder")
        if isinstance(order, list):
            debrid_patch["providerOrder"] = [
                p for p in order if p in debrid.PROVIDERS]
    # The job folder is validated and moved by POST /api/jobs/root; letting a
    # generic settings save write it would bypass that check.
    options_patch = patch.get("options")
    if isinstance(options_patch, dict):
        for key in ("jobsRoot", "jobsRootMoveFrom"):
            options_patch.pop(key, None)
        if not options_patch:
            patch.pop("options", None)
    return patch


def _trim_detail(detail: dict) -> dict:
    detail = dict(detail)
    detail.pop("feed", None)
    detail["chapterCount"] = len(detail.get("chapters") or [])
    detail["totalSize"] = sum(int(c.get("size") or 0) for c in detail.get("chapters") or [])
    detail["durationText"] = _duration_text(detail.get("duration"))
    for chapter in detail.get("chapters") or []:
        chapter["durationText"] = _duration_text(chapter.get("duration"))
    return detail


def _duration_text(seconds) -> str:
    seconds = int(round(float(seconds or 0)))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def _suggest(text: str) -> list[str]:
    """Cheap spelling variants — LibriVox title search is literal."""
    text = (text or "").strip()
    if not text:
        return []
    variants = []
    words = text.split()
    if len(words) > 1:
        variants.append("-".join(words))
        variants.append(" ".join(words))
    variants.append(text.replace("'", "").replace("’", ""))
    variants.append(text.title())
    seen, out = set(), []
    for variant in variants:
        if variant and variant.lower() not in seen:
            seen.add(variant.lower())
            out.append(variant)
    return out[:4]


def _pick_local_files() -> list[str]:
    """Native Windows picker so 500 MB files never travel through the browser."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        paths = filedialog.askopenfilenames(
            title="Add audiobook files (MP3, M4B, M4A…)",
            filetypes=[
                ("Audio files", "*.mp3 *.m4b *.m4a *.aac *.flac *.ogg *.wav *.opus"),
                ("All files", "*.*"),
            ],
        )
        root.destroy()
        return list(paths)
    except Exception as exc:
        log(f"file picker unavailable: {exc}")
        return []


def _pick_folder() -> str:
    """Native folder picker for the job root (same shape as the file picker)."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askdirectory(title="Choose where downloads are stored")
        root.destroy()
        return path or ""
    except Exception as exc:
        log(f"folder picker unavailable: {exc}")
        return ""


def _pick_cookie_file() -> str:
    """Pick a Netscape cookies.txt export (private / age-restricted videos)."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="Choose a cookies.txt exported from your browser",
            filetypes=[("Cookies file", "*.txt"), ("All files", "*.*")],
        )
        root.destroy()
        return path or ""
    except Exception as exc:
        log(f"file picker unavailable: {exc}")
        return ""


def _validate_jobs_root(raw: str) -> Path:
    """Refuse a download folder the publish rule forbids.

    Jobs are user data: never the source tree (robocopied to the install
    folder) and never Program Files (purged on publish).
    """
    if not raw.strip():
        raise ValueError("Choose a folder first.")
    target = Path(raw.strip()).expanduser()
    try:
        resolved = target.resolve()
    except OSError:
        resolved = target
    if resolved.exists() and not resolved.is_dir():
        raise ValueError("That path is a file, not a folder.")
    project = PROJECT_ROOT.resolve()
    if resolved == project or project in resolved.parents:
        raise ValueError(
            "That folder is inside the app's source tree. Choose a folder "
            "outside it so publishing never touches your audio.")
    lowered = str(resolved).lower()
    if "\\program files" in lowered or lowered.startswith("c:\\windows"):
        raise ValueError(
            "That folder is inside Program Files. Choose a normal data folder.")
    return resolved


def _stats() -> dict:
    all_jobs = jobs.list_jobs()
    total_bytes = sum(int(j.get("size") or 0) for j in all_jobs if j.get("status") == "ready")
    return {
        "jobs": len(all_jobs),
        "published": sum(1 for j in all_jobs if j.get("status") == "published"),
        "readyBytes": total_bytes,
        "readySize": human_size(total_bytes),
        "ffmpeg": _has_ffmpeg(),
        "jobRoot": str(jobs.JOB_ROOT),
    }


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On POSIX SO_REUSEADDR only shortens TIME_WAIT; on Windows it lets a
    # second process share a live listening port.  Bind exclusively on Windows
    # so a duplicate launch fails before touching the live instance's state.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _legacy_redirect():
    """Old bookmarks point at :8765 — bounce them to the real port."""
    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{PORT}{self.path}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", LEGACY_PORT), Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log(f"legacy redirect {LEGACY_PORT} -> {PORT}")
    except OSError:
        pass  # something else owns 8765; not our problem


def main() -> int:
    diagnostics.setup()
    diagnostics.crumb("server startup")
    jobs.load_all()
    mimetypes.add_type("font/woff2", ".woff2")
    # Claim the actual listening socket *before* startup touches any managed
    # pid/job/engine state.  A duplicate launch must fail here without
    # interrupting the live instance's worker or rewriting its checkpoints.
    try:
        server = Server((HOST, PORT), Handler)
    except OSError as exc:
        diagnostics.shutdown()
        print(f"\n  Port {PORT} is already in use ({exc}).")
        print("  Close the other Michael Yoto Maker window and try again.\n")
        return 1
    iconlab.startup()
    _legacy_redirect()
    log(f"listening on http://127.0.0.1:{PORT}/ (bind {HOST})")
    if HOST in ("0.0.0.0", "::"):
        link = phone_review_link()
        if link:
            log(f"phone review: {link}")
    log(f"jobs: {jobs.JOB_ROOT}")
    holdwatch.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        iconlab.shutdown()
        diagnostics.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
