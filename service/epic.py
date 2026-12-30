"""Epic! — the subscription kids' library: audiobooks and Read to Me books.

Epic's web reader speaks a small JSON API, and this module speaks it
directly: the account's email/password (the site md5s the password with
a fixed salt), a search that returns both audiobooks and read-to-me
books, and a per-book chapter manifest. Downloads are assembled here
because neither kind is one plain file:

* **Audiobooks** are HLS: a bearer-gated playlist of signed, ~10 second
  AAC segments. Each audio.json entry (one per chapter) is fetched,
  joined and handed on as one file.
* **Read to Me** books are one signed MP3 per page, exactly the clips
  the web reader plays on page turns. They are joined into a single
  track: the narration is continuous, and a Yoto card wants a story,
  not fifteen fifteen-second tracks.

Signed URLs expire (segments in about 45 minutes, page clips in a few
hours), so everything is fetched at download time and a refused segment
triggers one fresh playlist. Nothing here logs the password or token.
"""

from __future__ import annotations

import hashlib
import logging
import random
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from . import audio, config
from .util import safe_filename

log = logging.getLogger("epic")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")
AUTH_URL = "https://auth.getepicapi.com/api/v1/auth/signin"
API_URL = "https://api-web.getepic.com/webapi/index.php"
SITE = "https://www.getepic.com"
COVER_CDN = "https://cdn-gcp-media.getepic.com"
# the site's own client-side hash for the password ("encryptPasswordToMd5")
PASSWORD_SALT = "(Y&(*SYH!!--csDI"

_PLAYLIST_TTL = 300.0
_SEGMENT_CHUNK = 1 << 16


class EpicError(RuntimeError):
    pass


class Cancelled(Exception):
    """Raised when a job's cancel flag flips mid-download."""


def password_hash(password: str) -> str:
    return hashlib.md5((password + PASSWORD_SALT).encode()).hexdigest()


def cover_url(book_id: str) -> str:
    """Epic's CDN shards covers by the last digit of the book id."""
    try:
        shard = int(book_id) % 10
    except (TypeError, ValueError):
        return ""
    return "%s/drm/%d/%s/cover_large.webp" % (COVER_CDN, shard, book_id)


def _human_duration(seconds) -> str:
    try:
        sec = int(seconds)
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    hours, rest = divmod(sec, 3600)
    minutes = rest // 60
    if hours:
        return "%dh %02dm" % (hours, minutes)
    return "%dm" % minutes


# --------------------------------------------------------------------------
# shared client (one per account)
# --------------------------------------------------------------------------

_CLIENT = None
_CLIENT_KEY: tuple = ()
_CLIENT_LOCK = threading.Lock()


def client():
    """The logged-in-internally Epic client for the configured account."""
    global _CLIENT, _CLIENT_KEY
    email = (config.get("epic", "email", default="") or "").strip()
    password = config.get("epic", "password", default="") or ""
    if not email or not password:
        raise EpicError(
            "Add your Epic! email and password in Settings, then search again.")
    device = (config.get("epic", "deviceId", default="") or "").strip()
    if not device:
        device = hashlib.md5(str(random.random()).encode()).hexdigest()
        try:
            config.save({"epic": {"deviceId": device}})
        except Exception:  # noqa: BLE001 - a device id is not critical
            pass
    key = (email, password, device)
    with _CLIENT_LOCK:
        if _CLIENT is None or key != _CLIENT_KEY:
            _CLIENT = EpicClient(email, password, device)
            _CLIENT_KEY = key
        return _CLIENT


class EpicClient:
    def __init__(self, email: str, password: str, device: str):
        self.email = email
        self.password = password
        self.device = device
        self._token = ""
        self._user_id = ""
        self._lock = threading.Lock()
        self._playlists: dict[str, tuple[float, list[str]]] = {}
        self._rtm_page_urls: dict[str, tuple[float, list[str]]] = {}
        self._session = requests.Session()
        self._session.headers.update(self._base_headers())
        self._plain = requests.Session()
        self._plain.headers.update({"User-Agent": UA})

    # ---------------------------------------------------------- auth

    def _base_headers(self, referer: str = SITE + "/") -> dict:
        return {
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": SITE,
            "Referer": referer,
            "Content-Type": "application/json; charset=UTF-8",
            "X-EP-DEV": "Web",
            "X-EP-DEVICE-ID": self.device,
            "X-EP-SOURCE": "1212",
            "X-EP-VERSION": "121",
            "X-Flagsmith-Auth": "1",
            "X-EP-TZ-OFFSET-MIN": "300",
            "X-EP-LOCALE": "US-en",
            "X-EP-OS": "Windows",
            "X-Trace-Id": str(uuid.uuid4()),
            "Access-Control-Allow-Origin": "*",
        }

    def login(self) -> None:
        try:
            resp = self._session.post(
                AUTH_URL,
                json={"login": self.email,
                      "pass": password_hash(self.password),
                      "existingUserIds": None},
                headers=self._base_headers(SITE + "/sign-in"), timeout=30)
            data = resp.json()
        except requests.RequestException as exc:
            raise EpicError("Could not reach Epic (%s)" % exc.__class__.__name__)
        except ValueError:
            raise EpicError("Epic returned an unexpected login reply.")
        token = data.get("accessToken") if isinstance(data, dict) else None
        if not token:
            raise EpicError(self._login_message(data))
        with self._lock:
            self._token = token
            self._user_id = ""
        log.info("epic: logged in as %s", self.email)

    @staticmethod
    def _login_message(data) -> str:
        msg = data.get("message") if isinstance(data, dict) else None
        if isinstance(msg, dict):
            for key in ("errorMessage", "message", "error"):
                text = msg.get(key)
                if isinstance(text, str) and text:
                    return "Epic refused the login: %s" % text
            if msg.get("Missing headers"):
                return "Epic refused the login (missing headers)."
        if isinstance(msg, str) and msg:
            return "Epic refused the login: %s" % msg
        return "Epic refused the login — check the email and password."

    def _auth_headers(self) -> dict:
        headers = self._base_headers(SITE + "/app/search")
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        return headers

    def _ensure(self) -> None:
        if not self._token:
            self.login()

    def _api(self, **params) -> dict:
        self._ensure()
        for attempt in (0, 1):
            resp = self._session.get(API_URL, params=params,
                                     headers=self._auth_headers(), timeout=30)
            if resp.status_code in (401, 403) and attempt == 0:
                with self._lock:
                    self._token = ""
                self._ensure()
                continue
            try:
                data = resp.json()
            except ValueError:
                raise EpicError("Epic returned an unexpected reply (HTTP %s)."
                                % resp.status_code)
            if not data.get("success"):
                raise EpicError(str(data.get("errorMessage")
                                    or "Epic request failed."))
            return data.get("result") or {}
        raise EpicError("Epic authorization failed.")

    def user_id(self) -> str:
        """The active child profile id (the playlist URLs carry it)."""
        if self._user_id:
            return self._user_id
        result = self._api(**{
            "class": "WebAccount", "method": "getprofilesv2",
            "dev": "web", "includeStats": 0,
            "timezoneOffsetMinutes": -300, "ver": "3.5"})
        profiles = result.get("profiles") or []
        chosen = next((p for p in profiles if p.get("isDefault")),
                      profiles[0] if profiles else None)
        if not chosen:
            raise EpicError("This Epic account has no reading profile.")
        self._user_id = str(chosen.get("modelId") or "")
        if not self._user_id:
            raise EpicError("The Epic profile has no id.")
        return self._user_id

    # --------------------------------------------------------- search

    def search(self, query: str, limit: int = 24) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        result = self._api(**{
            "class": "WebBook", "method": "getSearchResultsBySearchTermV2",
            "autocompleteOptions": "undefined", "bookFormatVersion": 1,
            "dev": "web", "event_ts": int(time.time()),
            "filterParams": "undefined", "filters": "{}", "isFreemium": 0,
            "session_uuid4": str(uuid.uuid4()), "term": query,
            "timezone_offset_minutes": -300, "ver": "3.5", "version": 244})
        rows: list[dict] = []
        for group in result.get("searchResultsGroups") or []:
            group_type = group.get("groupType")
            for item in group.get("searchResultsData") or []:
                if group_type == "GROUP_TYPE_AUDIOBOOK":
                    rows.append(self._row(item.get("audioBookData") or {},
                                          read_to_me=False))
                elif group_type == "GROUP_TYPE_BOOK" and \
                        item.get("objectType") == "readToMeBookData":
                    rows.append(self._row(item.get("readToMeBookData") or {},
                                          read_to_me=True))
        rows = [row for row in rows if row]
        log.info("epic: %r -> %d title(s)", query, len(rows))
        return rows[:max(1, int(limit or 24))]

    @staticmethod
    def _row(data: dict, read_to_me: bool):
        book_id = str(data.get("modelId") or data.get("id") or "").strip()
        if not book_id:
            return None
        duration = int(data.get("duration") or 0)
        if read_to_me:
            duration = int(data.get("avgTimeInt") or 0) or duration
        pages = str(data.get("numPages") or "").strip()
        return {
            "id": "epic:" + book_id,
            "source": "epic",
            "sourceId": book_id,
            "title": str(data.get("title") or "Untitled").strip(),
            "author": str(data.get("author") or "").strip(),
            "narrator": "",
            "year": "",
            "duration": duration,
            "chapters": 0,
            "language": "",
            "format": "Read to Me" if read_to_me else "Audiobook",
            "size": ("%s pages" % pages) if read_to_me and pages not in ("", "0") else "",
            "license": "Epic! subscription (your account)",
            "licenseUrl": "",
            "detailUrl": "%s/app/read/%s" % (SITE, book_id),
            "description": str(data.get("bookDescription") or "")[:1200],
            "cover": cover_url(book_id),
        }

    # --------------------------------------------------------- detail

    def item(self, book_id: str, per_page: bool = False) -> dict:
        book_id = str(book_id or "").strip()
        if not book_id:
            raise EpicError("Missing Epic book id.")
        full = self._api(**{
            "class": "WebBook", "method": "getFullDataForWeb",
            "bookId": book_id, "dev": "web", "isFreemium": 0,
            "needAssignmentType": 0, "timezoneOffsetMinutes": -300,
            "ver": "3.5"})
        book = full.get("book") or {}
        spine = (full.get("epub") or {}).get("spine") or []
        book_type = int(book.get("type") or 0)
        title = str(book.get("title") or "Untitled").strip()
        detail = {
            "id": "epic:" + book_id,
            "source": "epic",
            "sourceId": book_id,
            "title": title,
            "author": str(book.get("author") or "").strip(),
            "narrator": "",
            "year": "",
            "duration": 0,
            "chapters": [],
            "language": "English",
            "license": "Epic! subscription (your account)",
            "licenseUrl": "",
            "detailUrl": "%s/app/read/%s" % (SITE, book_id),
            "description": str(book.get("bookDescription")
                               or book.get("longBookDescription") or "")[:1200],
            "cover": cover_url(book_id),
        }

        if book_type == 2:
            detail["chapters"] = self._audiobook_chapters(book_id, title)
        else:
            urls = [str(p.get("audioCdn") or "") for p in spine
                    if p.get("audioCdn")]
            if not urls:
                if book_type == 4:
                    raise ValueError("This Epic title is a video, not audio.")
                raise ValueError("This Epic title has no narration audio.")
            if per_page:
                # One track per page: the reader's own page-turn clips.
                detail["chapters"] = self._rtm_page_chapters(book_id, urls)
            else:
                detail["chapters"] = [{
                    "index": 1,
                    "title": title,
                    "duration": 0.0,
                    "size": 0,
                    "url": "",
                    "fileName": "%s.mp3" % safe_filename(title, 80),
                    "epic": {"kind": "rtm", "bookId": book_id},
                }]
            detail["format"] = "Read to Me"
        detail["duration"] = sum(float(c.get("duration") or 0)
                                 for c in detail["chapters"])
        detail["format"] = detail.get("format") or "Audiobook"
        return detail

    def _rtm_page_chapters(self, book_id: str, urls: list[str]) -> list[dict]:
        """One chapter per page clip; sizes come from HEAD so cards can size."""
        with ThreadPoolExecutor(8) as pool:
            sizes = list(pool.map(self._page_size, urls))
        chapters = []
        for index, (url, size) in enumerate(zip(urls, sizes), 1):
            # 160 kbps is the conservative estimate used elsewhere for pages
            duration = (size * 8 / 160_000) if size else 0.0
            chapters.append({
                "index": index,
                "title": "Page %d" % index,
                "duration": round(duration, 2),
                "size": int(size),
                "url": "",
                "fileName": "Page %02d.mp3" % index,
                "epic": {"kind": "rtm-page", "bookId": book_id,
                         "page": index - 1},
            })
        return chapters

    def _page_size(self, url: str) -> int:
        try:
            resp = self._plain.head(url, timeout=20, allow_redirects=True)
            return int(resp.headers.get("Content-Length") or 0)
        except Exception:  # noqa: BLE001 - an estimate, never fatal
            return 0

    def _audiobook_chapters(self, book_id: str, title: str) -> list[dict]:
        folder = self._api(**{
            "class": "WebBook",
            "method": "getAudiobookAudioFolderPathWithCdn",
            "bookId": book_id, "dev": "web", "ver": "3.5"})
        path = str(folder.get("path") or "")
        cdn = str(folder.get("cdn_base_url") or "")
        if not path or not cdn:
            raise ValueError("Epic has no audiobook file for this title.")
        try:
            manifest = self._session.get(cdn.rstrip("/") + "/" + path,
                                         timeout=30).json()
        except requests.RequestException as exc:
            raise EpicError("Could not read the Epic audio manifest (%s)."
                            % exc.__class__.__name__)
        except ValueError:
            raise EpicError("Epic returned an unreadable audio manifest.")
        entries = manifest if isinstance(manifest, list) else []
        if not entries:
            raise ValueError("Epic listed no audio chapters for this title.")
        chapters = []
        for index, entry in enumerate(entries):
            duration = float(entry.get("duration") or 0)
            name = str(entry.get("title") or "").strip()
            if len(entries) > 1:
                name = "%02d. %s" % (index + 1, name or title)
            else:
                name = title
            chapters.append({
                "index": index + 1,
                "title": name,
                "duration": duration,
                "size": int(duration * 16000),
                "url": "",
                "fileName": "%s.m4a" % safe_filename(name, 80),
                "epic": {"kind": "hls", "bookId": book_id,
                         "chapter": index,
                         "src": str(entry.get("src") or "").strip()},
            })
        if any(not c["epic"]["src"] for c in chapters):
            raise ValueError("Epic's chapter list carried no playlist path.")
        return chapters

    # ------------------------------------------------------- download

    def download_chapter(self, chapter: dict, destination: Path, *,
                         progress=None, cancelled=None) -> None:
        """Fetch one chapter to ``destination`` (resumable-ish, no partials)."""
        spec = chapter.get("epic") or {}
        kind = spec.get("kind")
        if kind == "hls":
            self._download_hls(spec, Path(destination), progress, cancelled)
        elif kind == "rtm":
            self._download_rtm(spec.get("bookId", ""), Path(destination),
                               progress, cancelled)
        elif kind == "rtm-page":
            self._download_rtm_page(spec, Path(destination), progress, cancelled)
        else:
            raise EpicError("Unknown Epic chapter type %r." % kind)

    # -- HLS (audiobook chapters)

    def _playlist_url(self, spec: dict) -> str:
        book_id = str(spec.get("bookId") or "")
        src = str(spec.get("src") or "").lstrip("/")
        return ("%s/%s?loc=en_US&userId=%s&ver=3.5&chapter=%d"
                "&bookId=%s&dev=web" % (SITE, src, self.user_id(),
                                        int(spec.get("chapter") or 0),
                                        book_id))

    def _fetch_playlist(self, url: str) -> list[str]:
        cached = self._playlists.get(url)
        if cached and time.time() - cached[0] < _PLAYLIST_TTL:
            return cached[1]
        for attempt in (0, 1):
            resp = self._session.get(url, headers=self._auth_headers(),
                                     timeout=30)
            if resp.status_code in (401, 403) and attempt == 0:
                with self._lock:
                    self._token = ""
                self._ensure()
                continue
            if resp.status_code != 200:
                raise EpicError("Epic playlist fetch failed (HTTP %d)."
                                % resp.status_code)
            segments = [line.strip() for line in resp.text.splitlines()
                        if line.strip() and not line.startswith("#")]
            if not segments:
                raise EpicError("Epic returned an empty playlist.")
            self._playlists[url] = (time.time(), segments)
            return segments
        raise EpicError("Epic refused the playlist.")

    def _download_hls(self, spec: dict, destination: Path, progress,
                      cancelled) -> None:
        playlist = self._playlist_url(spec)
        segments = self._fetch_playlist(playlist)
        temp = destination.with_suffix(destination.suffix + ".parts")
        shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)
        # keep the real extension on the partial: ffmpeg infers the
        # muxer from it and rejects a bare ".part"
        part = destination.with_name(destination.stem + ".part" + destination.suffix)
        try:
            done = 0
            estimate = max(1, len(segments) * 160 * 1024)
            for index, url in enumerate(segments):
                if cancelled and cancelled():
                    raise Cancelled()
                path = temp / ("%05d.ts" % index)
                try:
                    self._fetch_segment(url, path)
                except EpicError:
                    # signed segment urls expire; one fresh playlist fixes it
                    segments = self._fetch_playlist(playlist)
                    self._playlists[playlist] = (time.time(), segments)
                    if index >= len(segments):
                        raise
                    self._fetch_segment(segments[index], path)
                done += path.stat().st_size
                if progress:
                    progress(done, estimate)
            listing = temp / "list.txt"
            with listing.open("w", encoding="utf-8", newline="\n") as handle:
                for index in range(len(segments)):
                    path = (temp / ("%05d.ts" % index)).as_posix()
                    handle.write("file '%s'\n" % path.replace("'", "'\\''"))
            try:
                self._run_ffmpeg([
                    "-f", "concat", "-safe", "0", "-i", str(listing),
                    "-vn", "-c:a", "copy", "-movflags", "+faststart", str(part)])
            except EpicError:
                # Some Epic releases carry MP3 audio inside the TS segments;
                # the MP4 muxer refuses that codec ("Could not write header").
                # Re-encode to AAC — the card is re-encoded to MP3 anyway.
                self._run_ffmpeg([
                    "-f", "concat", "-safe", "0", "-i", str(listing),
                    "-vn", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(part)])
            part.replace(destination)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            part.unlink(missing_ok=True)

    def _download_rtm_page(self, spec: dict, destination: Path, progress,
                           cancelled) -> None:
        """Fetch a single page clip; the card keeps one track per page."""
        book_id = str(spec.get("bookId") or "")
        page = int(spec.get("page") or 0)
        # One page-track job asks for every page of the same book one at a
        # time.  Re-reading getFullDataForWeb per page meant a 300-page card
        # made 300 full-metadata calls; cache each book's signed page URLs
        # briefly so the batch stays within Epic's rate limits.  The signed
        # URLs last hours, so a 30-minute cache can safely be reused.
        cached = self._rtm_page_urls.get(book_id)
        if cached and time.time() - cached[0] < 1800:
            urls = cached[1]
        else:
            full = self._api(**{
                "class": "WebBook", "method": "getFullDataForWeb",
                "bookId": book_id, "dev": "web", "isFreemium": 0,
                "needAssignmentType": 0, "timezoneOffsetMinutes": -300,
                "ver": "3.5"})
            spine = (full.get("epub") or {}).get("spine") or []
            urls = [str(p.get("audioCdn") or "") for p in spine
                    if p.get("audioCdn")]
            self._rtm_page_urls[book_id] = (time.time(), urls)
        if page >= len(urls):
            raise EpicError("Epic page %d is missing from this book." % (page + 1))
        if cancelled and cancelled():
            raise Cancelled()
        part = destination.with_name(destination.stem + ".part" + destination.suffix)
        try:
            self._fetch_segment(urls[page], part)
            if progress and part.exists():
                progress(part.stat().st_size, part.stat().st_size)
            part.replace(destination)
        finally:
            part.unlink(missing_ok=True)

    def _fetch_segment(self, url: str, path: Path) -> None:
        resp = self._plain.get(url, timeout=90, stream=True)
        try:
            if resp.status_code != 200:
                raise EpicError("Epic segment fetch failed (HTTP %d)."
                                % resp.status_code)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as handle:
                for chunk in resp.iter_content(_SEGMENT_CHUNK):
                    if chunk:
                        handle.write(chunk)
        finally:
            resp.close()

    # -- Read to Me (one MP3 per page)

    def _download_rtm(self, book_id: str, destination: Path, progress,
                      cancelled) -> None:
        full = self._api(**{
            "class": "WebBook", "method": "getFullDataForWeb",
            "bookId": book_id, "dev": "web", "isFreemium": 0,
            "needAssignmentType": 0, "timezoneOffsetMinutes": -300,
            "ver": "3.5"})
        spine = (full.get("epub") or {}).get("spine") or []
        urls = [str(p.get("audioCdn") or "") for p in spine
                if p.get("audioCdn")]
        if not urls:
            raise EpicError("This Epic book has no read-to-me audio.")
        temp = destination.with_suffix(destination.suffix + ".parts")
        shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)
        part = destination.with_name(destination.stem + ".part" + destination.suffix)
        try:
            done = 0
            estimate = max(1, len(urls) * 560 * 1024)
            for index, url in enumerate(urls):
                if cancelled and cancelled():
                    raise Cancelled()
                path = temp / ("%05d.mp3" % index)
                self._fetch_segment(url, path)
                done += path.stat().st_size
                if progress:
                    progress(done, estimate)
            listing = temp / "list.txt"
            with listing.open("w", encoding="utf-8", newline="\n") as handle:
                for index in range(len(urls)):
                    path = (temp / ("%05d.mp3" % index)).as_posix()
                    handle.write("file '%s'\n" % path.replace("'", "'\\''"))
            self._run_ffmpeg([
                "-f", "concat", "-safe", "0", "-i", str(listing),
                "-vn", "-c:a", "copy", str(part)])
            part.replace(destination)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            part.unlink(missing_ok=True)

    @staticmethod
    def _run_ffmpeg(args: list) -> None:
        proc = subprocess.run(
            [audio.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
            + [str(a) for a in args],
            capture_output=True, timeout=60 * 60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0:
            message = proc.stderr.decode("utf-8", "replace").strip()
            raise EpicError("ffmpeg could not join the Epic audio: %s"
                            % (message.splitlines()[-1] if message
                               else "unknown error"))
