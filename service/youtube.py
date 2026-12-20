"""YouTube as a search and download source, through yt-dlp.

YouTube has no download API. yt-dlp parses the same public pages a browser
does, so one pip package covers search, metadata, chapter markers and the
audio download. It is a runtime dependency of the local service only —
the published designer never loads this module.

Auth: Google refuses password sign-in from non-browser clients (yt-dlp
answers "Login with password is not supported for YouTube"). The account
kept in Settings therefore identifies the user; private or age-restricted
items need a cookies.txt export, or a Chrome profile yt-dlp can read while
Chrome is closed. Public videos need no account at all — the anonymous
path is the normal one.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

from . import config

WATCH = "https://www.youtube.com/watch?v="
_SEARCH_LIMIT = 24
_MAX_PLAYLIST = 200          # plenty for one card; Yoto caps at 100 tracks
# Below this, markers are skipped and the video is one track (see
# _chapters_from_info). Thirty minutes is the shortest thing a reader would
# call an audiobook rather than a story.
_CHAPTER_SPLIT_MIN_SECONDS = 30 * 60
_BROWSERS = ("chrome", "edge", "brave", "firefox", "opera", "vivaldi", "chromium", "safari")

_VIDEO_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:[^\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})", re.I)
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL_RE = re.compile(r"https?://[^\s<>\"]+")
# Any YouTube link the search box might receive: video, playlist, channel,
# Shorts, live, or a bare youtu.be short link.
_LINK_RE = re.compile(
    r"https?://(?:[\w-]+\.)?(?:youtube\.com|youtu\.be|youtube-nocookie\.com)/",
    re.I)
# Playlist / channel pages arrive without a video id even though they will
# expand into many videos; a watch link carries its id in the path.
_PLAYLIST_RE = re.compile(r"(?:[?&]list=|[?&]channel_id=|youtube\.com/(?:@|c/|channel/|user/)|/playlist\b)", re.I)


def looks_like_link(text: str) -> bool:
    """True when the text is a YouTube URL rather than a search phrase."""
    return bool(_LINK_RE.search(str(text or "")))


class Cancel(Exception):
    """Raised from inside a yt-dlp progress hook to stop a download."""


# --------------------------------------------------------------------------
# availability
# --------------------------------------------------------------------------

# Some uploads only carry the 360p muxed format (18); the selector chain has
# to be able to fall back to it instead of failing the whole pick.
_FORMATS = "bestaudio[ext=m4a]/bestaudio/best"
_LAST_RESORT = "18/best/worst"


def _module():
    import yt_dlp

    return yt_dlp


def status() -> dict:
    """Whether yt-dlp can be used, with a message that says how to fix it."""
    try:
        yt_dlp = _module()
    except Exception as exc:  # noqa: BLE001 - broken install is a UI message
        return {
            "available": False,
            "version": "",
            "error": f"YouTube needs yt-dlp ({exc}). Run: python -m pip install yt-dlp",
        }
    version = getattr(getattr(yt_dlp, "version", None), "__version__", "")
    return {"available": True, "version": version, "error": ""}


def available() -> bool:
    return status()["available"]


# --------------------------------------------------------------------------
# auth (cookies only — see the module docstring)
# --------------------------------------------------------------------------

_cookie_copy: tuple[str, float, str] | None = None


def _cookie_working_copy(path: Path) -> str:
    """A throwaway copy of the user's cookies.txt.

    yt-dlp rewrites a cookiefile on exit. Pointing it at the copy means an
    export the user made (which may hold cookies for many other sites) is
    never modified by this app, and a failed parse cannot empty it.
    """
    global _cookie_copy
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return str(path)
    if _cookie_copy and _cookie_copy[0] == str(path) and _cookie_copy[1] == stamp:
        return _cookie_copy[2]
    dest = Path(tempfile.gettempdir()) / f"yoto-maker-cookies-{os.getpid()}.txt"
    try:
        shutil.copy2(path, dest)
    except OSError:
        return str(path)
    _cookie_copy = (str(path), stamp, str(dest))
    return str(dest)


def _auth_opts() -> dict:
    cfg = config.get("youtube", default={}) or {}
    cookie_file = str(cfg.get("cookiesFile") or "").strip()
    if cookie_file:
        path = Path(cookie_file).expanduser()
        if path.is_file():
            return {"cookiefile": _cookie_working_copy(path)}
    browser = str(cfg.get("cookiesFromBrowser") or "").strip().lower()
    if browser in _BROWSERS:
        profile = str(cfg.get("cookiesProfile") or "").strip() or None
        return {"cookiesfrombrowser": (browser, profile, None, None)}
    return {}


def _base_opts(**extra) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noprogress": True,
        "skip_download": True,
        "socket_timeout": 30,
        "retries": 4,
        "fragment_retries": 4,
        "extractor_retries": 3,
        "extract_flat": "in_playlist",
        # The default web clients need a JavaScript runtime to solve YouTube's
        # challenge (none is installed here), and then a third of the search
        # results come back "not available". The android client serves audio
        # formats without one; web stays as the fallback.
        # visionos is the client that still returns the audio formats on the
        # current yt-dlp (android/web answer "Requested format is not
        # available" for some videos); keep it last as the fallback.
        "extractor_args": {"youtube": {"player_client": ["android", "web", "visionos"]}},
    }
    opts.update(_auth_opts())
    opts.update(extra)
    return opts


def _cookie_locked(exc: Exception) -> bool:
    """Chrome holds its cookie database open while it runs; that is not a
    reason to fail a download that works perfectly well signed out."""
    text = str(exc).lower()
    return "cookie database" in text or "could not copy" in text


def _clean(exc: Exception) -> str:
    text = str(exc).replace("ERROR: ", "").strip()
    text = re.sub(r"^\[[^\]]+\]\s*[A-Za-z0-9_-]*:\s*", "", text)
    return text[:300]


def auth_status(probe: bool = True) -> dict:
    """Report which auth mode is configured and whether it yields a session.

    The check reads the cookie jar yt-dlp just built; a SID cookie is what
    YouTube means by "signed in". A cookie database that cannot be opened
    (Chrome running) is reported as such, because the fix is closing Chrome.
    """
    cfg = config.get("youtube", default={}) or {}
    mode = "none"
    if str(cfg.get("cookiesFile") or "").strip():
        mode = "cookiesFile"
    elif str(cfg.get("cookiesFromBrowser") or "").strip():
        mode = "browser"
    result = {
        "mode": mode,
        "email": str(cfg.get("email") or ""),
        "configured": bool(cfg.get("email")),
        "signedIn": False,
        "error": "",
    }
    if not probe or mode == "none":
        return result
    try:
        yt_dlp = _module()
        with yt_dlp.YoutubeDL(_base_opts()) as ydl:
            cookies = getattr(ydl, "cookiejar", None)
            if cookies is not None:
                names = {getattr(c, "name", "") for c in cookies}
                result["signedIn"] = bool(names & {"SID", "SAPISID", "__Secure-3PSID",
                                                    "__Secure-1PSID", "SSID"})
    except Exception as exc:  # noqa: BLE001 - surfaced in Settings
        result["error"] = _clean(exc)
    return result


# --------------------------------------------------------------------------
# rows and detail
# --------------------------------------------------------------------------

def _thumb(entry: dict, video_id: str) -> str:
    thumbs = entry.get("thumbnails") or []
    if thumbs:
        best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        url = best.get("url") or ""
        if url.startswith("//"):
            url = "https:" + url
        if url:
            return url
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def _year(value) -> str:
    text = str(value or "")
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else ""


def _row(entry: dict) -> dict | None:
    video_id = str(entry.get("id") or "")
    if not video_id or entry.get("_type") not in (None, "url", "url_transparent"):
        return None
    if entry.get("ie_key") not in (None, "Youtube"):
        return None
    title = entry.get("title") or "Untitled video"
    channel = entry.get("channel") or entry.get("uploader") or ""
    duration = float(entry.get("duration") or 0)
    return {
        # Prefixed so a YouTube key can never collide with an archive id.
        "id": f"youtube:{video_id}",
        "source": "youtube",
        "sourceId": video_id,
        "title": title,
        "author": channel,
        "narrator": "",
        "year": _year(entry.get("upload_date") or entry.get("release_date")),
        "duration": duration,
        "size": int(entry.get("filesize_approx") or entry.get("filesize") or 0),
        "chapters": 1,
        "cover": _thumb(entry, video_id),
        "detailUrl": WATCH + video_id,
        "license": "YouTube",
        "licenseUrl": "",
        "description": (entry.get("description") or "").strip()[:1200],
        "score": 0.0,
    }


def search(query: str, limit: int = 12) -> list[dict]:
    """Search YouTube the way the site's own search box does."""
    query = (query or "").strip()
    if not query:
        return []
    limit = max(1, min(_SEARCH_LIMIT, int(limit or 12)))
    yt_dlp = _module()

    def run(opts: dict) -> dict:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(f"ytsearch{limit}:{query}", download=False) or {}

    try:
        info = run(_base_opts(playlistend=limit))
    except Exception as exc:  # noqa: BLE001
        # A locked cookie database (Chrome running) must not cost the search.
        if _auth_opts() and _cookie_locked(exc):
            try:
                info = run(_base_opts(playlistend=limit, cookiefile=None,
                                      cookiesfrombrowser=None))
            except Exception as exc2:  # noqa: BLE001
                raise ValueError(_clean(exc2)) from exc2
        else:
            raise ValueError(_clean(exc)) from exc
    rows = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        row = _row(entry)
        if row:
            rows.append(row)
    return rows[:limit]


def _chapters_from_info(info: dict, duration: float) -> list[dict]:
    """Split one video into tracks on its own chapter markers.

    Only long uploads are split: a four-minute picture book with a three-part
    marker list is one story, and turning it into "Intro / story / Outro" on
    a card of twenty shorts is noise. Hours-long "complete audiobook" uploads
    are the case markers exist for — one download, cut on the uploader's own
    chapter boundaries.
    """
    if duration and duration < _CHAPTER_SPLIT_MIN_SECONDS:
        return []
    marks = info.get("chapters") or []
    usable = []
    for mark in marks:
        start = float(mark.get("start_time") or 0)
        end = mark.get("end_time")
        end = float(end) if end is not None else 0.0
        if end <= start + 1:
            continue
        usable.append((start, end, str(mark.get("title") or "").strip()))
    if len(usable) < 2:
        return []

    # A marker list that starts after the video does (an intro card) leaves a
    # silent gap; keep that audio as a short "Intro" track rather than losing it.
    out = []
    previous = 0.0
    for start, end, title in usable:
        if start > previous + 20:
            out.append({"title": "Intro", "start": previous, "duration": start - previous})
        out.append({"title": title or f"Part {len(out) + 1}",
                    "start": start, "duration": end - start})
        previous = end
    if duration > previous + 20:
        out.append({"title": "Ending", "start": previous, "duration": duration - previous})
    return out


def video_detail(video_id: str) -> dict:
    """Item detail shaped like sources.item_detail() expects.

    Chapters carry `start`/`duration` and share the video id; the job
    downloads the video once and encodes each window out of it.
    """
    video_id = (video_id or "").strip()
    if not video_id:
        raise ValueError("No YouTube video id")
    yt_dlp = _module()

    def run(opts: dict) -> dict:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(WATCH + video_id, download=False) or {}

    try:
        info = run(_base_opts(extract_flat=False))
    except Exception as exc:  # noqa: BLE001
        if _auth_opts() and _cookie_locked(exc):
            try:
                info = run(_base_opts(extract_flat=False, cookiefile=None,
                                      cookiesfrombrowser=None))
            except Exception as exc2:  # noqa: BLE001
                raise ValueError(_clean(exc2)) from exc2
        else:
            raise ValueError(_clean(exc)) from exc
    if not info:
        raise ValueError("That video could not be read")

    duration = float(info.get("duration") or 0)
    title = info.get("title") or "YouTube video"
    channel = info.get("channel") or info.get("uploader") or ""
    row = _row(dict(info, id=video_id)) or {}

    marks = _chapters_from_info(info, duration)
    chapters = []
    if marks:
        for index, mark in enumerate(marks, start=1):
            chapters.append({
                "index": index,
                "title": mark["title"] or f"Part {index}",
                "duration": mark["duration"],
                "size": 0,
                "url": WATCH + video_id,
                "fileName": f"{video_id}.m4a",
                "start": mark["start"],
                "splitFrom": title,
                "ytId": video_id,
            })
    else:
        chapters.append({
            "index": 1,
            "title": title,
            "duration": duration,
            "size": int(info.get("filesize_approx") or info.get("filesize") or 0),
            "url": WATCH + video_id,
            "fileName": f"{video_id}.m4a",
            "ytId": video_id,
        })

    return {
        "title": title,
        "author": channel,
        "narrator": "",
        "year": _year(info.get("upload_date")),
        "license": "YouTube",
        "licenseUrl": "",
        "detailUrl": WATCH + video_id,
        "description": (info.get("description") or "").strip()[:2000],
        "cover": row.get("cover") or _thumb(info, video_id),
        "duration": duration,
        "chapters": chapters,
        "kind": "youtube",
    }


# --------------------------------------------------------------------------
# download
# --------------------------------------------------------------------------

def _existing(folder: Path, video_id: str) -> Path | None:
    for path in folder.glob(f"{video_id}.*"):
        name = path.name.lower()
        if path.is_file() and not name.endswith((".part", ".ytdl", ".tmp")):
            if path.stat().st_size > 0:
                return path
    return None


def _looks_complete(path: Path, expected: float) -> tuple[bool, str]:
    """Is this really the whole video with real audio in it?

    YouTube occasionally serves a container with the right duration but no
    audio packets at all (a 7-minute "track" weighing 180 KB). Comparing the
    bytes against the length is what catches that; the duration alone does not.
    """
    got = _duration_of(path)
    if expected and got and got < expected * 0.97:
        return False, (f"YouTube returned only {int(got // 60)}m{int(got % 60):02d} of "
                       f"{int(expected // 60)}m{int(expected % 60):02d}")
    minutes = max((got or expected) / 60.0, 0.02)
    density = path.stat().st_size / minutes
    if density < 0.15 * 1024 * 1024:
        return False, (f"YouTube sent {round(path.stat().st_size / 1024)} KB of audio "
                       f"for {round(minutes, 1)} min — the stream came through empty")
    return True, ""


def _duration_of(path: Path) -> float:
    """Length of a downloaded file, from ffprobe (0 when it cannot be read)."""
    try:
        from . import audio

        return float(audio.probe(str(path))["duration"] or 0)
    except Exception:  # noqa: BLE001 - an unreadable file is reported by the caller
        return 0.0


def download(video_id: str, folder: str | Path, *, event=None, on_progress=None,
             index_label: str = "") -> dict:
    """Fetch one video's audio into `folder`.

    Returns {path, size, duration}. Re-running with the file already there
    is a no-op, which is what makes a paused compile job resumable.
    """
    video_id = (video_id or "").strip()
    if not video_id:
        raise ValueError("No YouTube video id")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    cached = _existing(folder, video_id)
    if cached:
        return {"path": cached, "size": cached.stat().st_size, "duration": 0.0}

    yt_dlp = _module()

    def hook(data):
        if event is not None and event.is_set():
            raise Cancel()
        if on_progress and data.get("status") == "downloading":
            done = float(data.get("downloaded_bytes") or 0)
            total = float(data.get("total_bytes")
                          or data.get("total_bytes_estimate") or 0)
            if total > 0:
                on_progress(min(0.99, done / total), index_label)

    def run(extra: dict) -> dict:
        opts = _base_opts(
            skip_download=False,
            extract_flat=False,
            noplaylist=True,
            format=_FORMATS,
            outtmpl=str(folder / f"{video_id}.%(ext)s"),
            progress_hooks=[hook],
            continuedl=True,
            retries=8,
            fragment_retries=8,
        )
        opts.update(extra)
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(WATCH + video_id, download=True) or {}

    info = {}

    def fetch_once() -> Path:
        """Run yt-dlp and resolve the file it wrote, handling the usual errors."""
        nonlocal info
        try:
            info = run({})
        except Cancel:
            raise
        except Exception as exc:  # noqa: BLE001
            if event is not None and event.is_set():
                raise Cancel() from exc
            # A handful of uploads carry only the muxed 360p format; retry once
            # with a selector that can take it before giving up on the pick.
            if "format is not available" in str(exc).lower():
                try:
                    info = run({"format": _LAST_RESORT})
                except Exception as exc2:  # noqa: BLE001
                    raise ValueError(_clean(exc2)) from exc2
            # A locked cookie database must not kill a public download.
            elif _auth_opts() and _cookie_locked(exc):
                try:
                    info = run({"cookiefile": None, "cookiesfrombrowser": None})
                except Cancel:
                    raise
                except Exception as exc2:  # noqa: BLE001
                    if event is not None and event.is_set():
                        raise Cancel() from exc2
                    raise ValueError(_clean(exc2)) from exc2
            else:
                raise ValueError(_clean(exc)) from exc

        downloads = info.get("requested_downloads") or []
        path = Path(downloads[0].get("filepath") or "") if downloads else None
        if not path or not path.exists():
            path = _existing(folder, video_id)
        if not path or not path.exists():
            raise ValueError("YouTube finished but wrote no audio file")
        return path

    # A dropped connection leaves a short file that still "downloads fine",
    # and the whole card then silently loses a chapter. Compare the length
    # against the video's own duration, re-fetch once, and refuse the pick
    # rather than hand a truncated track to the encoder.
    path = fetch_once()
    ok, why = _looks_complete(path, float(info.get("duration") or 0))
    if not ok:
        # One bad segment from YouTube is worth one more try before the card
        # is failed: the same URL often returns a good file on the retry.
        path.unlink(missing_ok=True)
        path = fetch_once()
        ok, why = _looks_complete(path, float(info.get("duration") or 0))
        if not ok:
            raise ValueError(f"{info.get('title') or video_id}: {why}")
    got = _duration_of(path)
    return {
        "path": path,
        "size": path.stat().st_size,
        "duration": float(info.get("duration") or got or 0),
    }


# --------------------------------------------------------------------------
# links / playlists
# --------------------------------------------------------------------------

def _video_ids(text: str) -> list[str]:
    ids: list[str] = []
    for token in _URL_RE.findall(text or ""):
        match = _VIDEO_RE.search(token)
        if match:
            ids.append(match.group(1))
    if not ids:
        for token in re.split(r"[\s,]+", (text or "").strip()):
            if _BARE_ID_RE.match(token):
                ids.append(token)
    return ids


def resolve_links(text: str, limit: int = _MAX_PLAYLIST) -> dict:
    """Expand pasted links (videos, playlists, channel pages) into rows.

    This is how "lots of short ones" gets in without typing each title into
    the search box: paste a playlist URL and every entry becomes a pick.
    """
    limit = max(1, min(_MAX_PLAYLIST, int(limit or _MAX_PLAYLIST)))
    urls = _URL_RE.findall(text or "")
    seen: set[str] = set()
    rows: list[dict] = []
    errors: list[str] = []
    yt_dlp = _module()

    def add(entry: dict) -> None:
        row = _row(entry)
        if not row or row["sourceId"] in seen or len(rows) >= limit:
            return
        seen.add(row["sourceId"])
        rows.append(row)

    if not urls:
        for video_id in _video_ids(text):
            if video_id in seen:
                continue
            seen.add(video_id)
            rows.append({
                "id": f"youtube:{video_id}", "source": "youtube",
                "sourceId": video_id, "title": f"Video {video_id}",
                "author": "", "narrator": "", "year": "", "duration": 0,
                "size": 0, "chapters": 1,
                "cover": f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
                "detailUrl": WATCH + video_id, "license": "YouTube",
                "licenseUrl": "", "description": "", "score": 0.0,
            })
        return {"videos": rows[:limit], "errors": errors, "expanded": 0}

    for url in urls:
        if len(rows) >= limit:
            break

        def run(opts: dict, target: str = url) -> dict:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(target, download=False) or {}

        try:
            info = run(_base_opts())
        except Exception as exc:  # noqa: BLE001 - per-link, reported not raised
            if _auth_opts() and _cookie_locked(exc):
                try:
                    info = run(_base_opts(cookiefile=None, cookiesfrombrowser=None))
                except Exception as exc2:  # noqa: BLE001
                    errors.append(f"{url.split('?')[0]}: {_clean(exc2)}")
                    continue
            else:
                errors.append(f"{url.split('?')[0]}: {_clean(exc)}")
                continue
        if not info:
            continue
        entries = info.get("entries")
        if entries is not None:
            for entry in entries:
                if entry:
                    add(entry)
        else:
            add(info)

    return {"videos": rows[:limit], "errors": errors, "expanded": len(rows)}


# --------------------------------------------------------------------------
# preview
# --------------------------------------------------------------------------

def stream_url(video_id: str) -> str:
    """A direct googlevideo URL for the app's own preview relay.

    These links are short-lived and IP-bound; they are minted for the
    preview and never stored on a job.
    """
    video_id = (video_id or "").strip()
    if not video_id:
        return ""
    yt_dlp = _module()
    with yt_dlp.YoutubeDL(_base_opts(
        extract_flat=False,
        format="bestaudio[ext=m4a]/bestaudio/best",
    )) as ydl:
        info = ydl.extract_info(WATCH + video_id, download=False) or {}
    url = info.get("url") or ""
    if not url:
        for fmt in info.get("requested_formats") or []:
            if fmt.get("url"):
                url = fmt["url"]
                break
    if not url:
        for fmt in reversed(info.get("formats") or []):
            if fmt.get("acodec") not in (None, "none") and fmt.get("url"):
                url = fmt["url"]
                break
    return url
