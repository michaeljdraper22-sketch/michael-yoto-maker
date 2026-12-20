"""Stremio as an audio source for the Yoto studio.

Ported from earlier Stremio clients and
reshaped to this app's contract:

    search(query)        -> Find-audio rows (Cinemeta movie/series search)
    episodes(imdb)       -> the series' season/episode map
    releases(source_id)  -> the Links dialog's release list (addon streams)
    item_detail(id)      -> a selected release as a normal job detail
                            (debrid block + chapters, or "not cached yet")

Stremio's catalogs are film/TV, so the downloaded file is a video
container: jobs.py downloads it and ffmpeg extracts the audio track for
the Yoto card (audio.to_mp3 already strips video with -vn). Releases are
ranked for THIS use: cached first, the exact episode over an extras
featurette, then the compact resolutions (a card only keeps the audio,
so a 480/720 release downloads faster than a remux).

Identity encoding (source ids are opaque strings on the wire):
    m|<imdb>                                  a movie
    s|<imdb>|<season>|<episode>               one episode
    m|...|<hash>|<fileIdx>|<quoted filename>  one chosen release
    s|...|<hash>|<fileIdx>|<quoted filename>

Addons come from the installed Stremio profile (service/stremio.py's
read-only LevelDB reader), else config `stremio.addons`, else plain
Torrentio. Their URLs may embed the user's OWN debrid keys — they are
never returned or logged; only the addon's display name leaves this
module.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote, urlparse

import requests

from . import config, debrid

log = logging.getLogger(__name__)

CINEMETA = "https://v3-cinemeta.strem.io"
DEFAULT_ADDONS = ("https://torrentio.strem.fun",)
USER_AGENT = "MichaelYotoMaker/0.1 (Stremio source)"

_TIMEOUT = 20
_RETRY_DELAY_S = 1.0
_META_TTL_S = 30 * 60
_DETAIL_TTL_S = 120
_STREAMS_TTL_S = 5 * 60
_MAX_WORKERS = 6
_MAX_RELEASES = 20
_MAX_CANDIDATES = 8

_HASH_RE = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{40})(?![0-9a-fA-F])")
_DIGITS_RE = re.compile(r"^\d+$")
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(GB|MB|TB)", re.IGNORECASE)
_YEAR_RE = re.compile(r"((?:19|20)\d{2})")
_CACHED_HINT_RE = re.compile(r"\[[A-Z]{2}\+\]")
_UNCACHED_HINT_RE = re.compile(r"\[[A-Z]{2}\s+download\]", re.IGNORECASE)

# Listening does not need a remux; 1080/720 carry the same audio mix in
# a fraction of the bytes.
_RES_PREF = {480: 5, 576: 4, 720: 4, 1080: 3, 1440: 2, 2160: 1, 360: 0}

_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "udp://exodus.desync.com:6969/announce",
)

_SESSION = None
_SESSION_LOCK = threading.Lock()
_ADDON_LOCK = threading.Lock()
_ADDONS = None                       # [(base, label)]
_META_CACHE: dict[str, tuple[float, dict]] = {}
_DETAIL_CACHE: dict[str, tuple[float, dict]] = {}
_STREAMS_CACHE: dict[tuple, tuple[float, list]] = {}


class StremioError(Exception):
    """Cinemeta or every stream addon failed."""


# ------------------------------------------------------------------ http

def session() -> requests.Session:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = requests.Session()
            _SESSION.headers.update({"User-Agent": USER_AGENT})
        return _SESSION


def _json(url: str, timeout: int = _TIMEOUT):
    """GET JSON with one retry; 204/404 = no content (None)."""
    last = None
    for attempt in (0, 1):
        try:
            resp = session().get(url, timeout=timeout)
            if resp.status_code in (204, 404):
                return None
            if resp.status_code != 200:
                raise StremioError("HTTP %d" % resp.status_code)
            return resp.json()
        except StremioError:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt == 0:
                time.sleep(_RETRY_DELAY_S)
    raise StremioError("network error: %s" % last)


# --------------------------------------------------------------- addons

def _label_for(base: str, name: str = "") -> str:
    if name:
        return str(name)
    host = urlparse(base).hostname or base
    return host.replace("www.", "")


def addon_bases():
    """[(base, display label)] in priority order.

    Configured addons win; otherwise the installed Stremio profile's
    stream addons; otherwise plain Torrentio (which needs no key — the
    app resolves the info-hash through the user's own debrid account).
    """
    global _ADDONS
    with _ADDON_LOCK:
        if _ADDONS is not None:
            return list(_ADDONS)
        bases = []
        configured = config.get("stremio", "addons", default=[]) or []
        if isinstance(configured, str):
            configured = [configured]
        for entry in configured:
            base = _normalize_base(entry)
            if base:
                bases.append((base, _label_for(base)))
        if not bases:
            try:
                from . import stremio as profile
                found = profile.discover_stream_addons() or []
            except Exception as exc:  # noqa: BLE001
                log.warning("stremio: profile read failed: %s", exc)
                found = []
            for entry in found:
                base = _normalize_base(entry.get("url") or "")
                if base:
                    bases.append((base, _label_for(
                        base, entry.get("manifest_name") or entry.get("name")
                        or "")))
        if not bases:
            bases = [(base, _label_for(base)) for base in DEFAULT_ADDONS]
        seen, out = set(), []
        for base, label in bases:
            if base in seen:
                continue
            seen.add(base)
            out.append((base, label))
        _ADDONS = out
        return list(out)


def _normalize_base(url) -> str:
    base = str(url or "").strip().rstrip("/")
    if base.endswith("/manifest.json"):
        base = base[: -len("/manifest.json")].rstrip("/")
    if base.startswith(("http://", "https://")):
        return base
    return ""


def reset_caches() -> None:
    """Tests / Settings changes: forget discovered addons and metadata."""
    global _ADDONS
    with _ADDON_LOCK:
        _ADDONS = None
    _META_CACHE.clear()
    _DETAIL_CACHE.clear()
    _STREAMS_CACHE.clear()


# ------------------------------------------------------------ identity

def movie_id(imdb: str) -> str:
    return "m|%s" % imdb


def series_id(imdb: str, season: int, episode: int) -> str:
    return "s|%s|%d|%d" % (imdb, int(season), int(episode))


def release_id(kind: str, imdb: str, season: int, episode: int,
               info_hash: str, file_idx: int, file_name: str) -> str:
    return "%s|%s|%d|%d|%s|%d|%s" % (
        kind, imdb, int(season), int(episode), info_hash,
        int(file_idx), quote(str(file_name or ""), safe=""))


def parse_id(source_id: str) -> dict:
    parts = str(source_id or "").split("|")
    kind = parts[0] if parts else ""
    if kind not in ("m", "s") or len(parts) < 2:
        raise ValueError("That is not a Stremio item id.")
    imdb = parts[1]
    try:
        season = int(parts[2]) if len(parts) > 2 else 0
        episode = int(parts[3]) if len(parts) > 3 else 0
    except ValueError:
        raise ValueError("That Stremio item id is malformed.") from None
    info_hash = parts[4].lower() if len(parts) > 4 else ""
    file_idx = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
    file_name = unquote(parts[6]) if len(parts) > 6 else ""
    return {"kind": kind, "imdb": imdb, "season": season,
            "episode": episode, "infoHash": info_hash,
            "fileIdx": file_idx, "fileName": file_name}


def magnet_for(info_hash: str, display_name: str = "") -> str:
    magnet = "magnet:?xt=urn:btih:%s" % info_hash
    if display_name:
        magnet += "&dn=" + quote(display_name[:120])
    return magnet + "".join(
        "&tr=" + quote(tracker, safe="") for tracker in _TRACKERS)


# ------------------------------------------------------------- parsing

def _info_hash(stream: dict) -> str:
    for key in ("infoHash", "info_hash"):
        val = str(stream.get(key) or "").strip().lower()
        if _HASH_RE.fullmatch(val):
            return val
    url = str(stream.get("url") or "")
    m = _HASH_RE.search(url)
    return m.group(1).lower() if m else ""


def _file_idx(stream: dict) -> int:
    idx = stream.get("fileIdx")
    if isinstance(idx, int) and idx >= 0:
        return idx
    if isinstance(idx, str) and _DIGITS_RE.match(idx.strip()):
        return int(idx.strip())
    url = str(stream.get("url") or "")
    parts = [p for p in url.split("?")[0].split("/") if p]
    for i, part in enumerate(parts):
        if _HASH_RE.fullmatch(part.lower()):
            if i + 2 < len(parts) and _DIGITS_RE.match(parts[i + 2]):
                return int(parts[i + 2])
            break
    return 0


def _file_name(stream: dict) -> str:
    hints = stream.get("behaviorHints") or {}
    name = str(hints.get("filename") or "").strip()
    if name:
        return name
    lines = [ln.strip() for ln in str(stream.get("title") or "").splitlines()
             if ln.strip()]
    if len(lines) >= 2:
        return lines[1]
    return str(stream.get("name") or "").strip()


def _size_bytes(text: str) -> int:
    m = _SIZE_RE.search(str(text or ""))
    if not m:
        return 0
    try:
        value = float(m.group(1))
    except ValueError:
        return 0
    return int(value * {"MB": 1024 ** 2, "GB": 1024 ** 3,
                        "TB": 1024 ** 4}[m.group(2).upper()])


def _resolution(text: str) -> int:
    low = str(text or "").lower()
    for tag in ("2160", "1440", "1080", "720", "576", "480", "360"):
        if tag in low:
            return int(tag)
    if "4k" in low:
        return 2160
    return 0


def _human_size(size: int) -> str:
    if size >= 1024 ** 3:
        return "%.1f GB" % (size / float(1024 ** 3))
    if size >= 1024 ** 2:
        return "%.0f MB" % (size / float(1024 ** 2))
    return ""


def _episode_affinity(text: str, season: int, episode: int) -> int:
    """A real episode name over an extras featurette (Chernobyl S01E05
    was ranked below "Inside.The.Episodes-E05" by size alone)."""
    if not episode:
        return 0
    low = str(text or "").lower()
    marker = "s%02de%02d" % (int(season), int(episode))
    alt = "%dx%02d" % (int(season), int(episode))
    short = "e%02d" % int(episode)
    if marker in low or alt in low:
        score = 2
    elif short in low:
        score = 1
    else:
        score = 0
    if any(word in low for word in ("extras", "featurette",
                                    "inside the episodes",
                                    "behind the scenes", "sample")):
        score -= 3
    return score


def _rank_key(stream: dict, season: int, episode: int):
    blob = "%s %s" % (stream.get("name", ""), stream.get("title", ""))
    name = str(stream.get("name") or "")
    if _CACHED_HINT_RE.search(name):
        cached = 2
    elif _UNCACHED_HINT_RE.search(name):
        cached = 0
    else:
        cached = 1
    affinity = _episode_affinity(
        "%s %s" % (blob, _file_name(stream)), season, episode)
    pref = _RES_PREF.get(_resolution(blob), 1)
    size = _size_bytes(blob)
    return (-cached, -affinity, -pref, size if size else 1 << 62)


def _title_relevance(name: str, query: str):
    low = str(name or "").strip().lower()
    q = str(query or "").strip().lower()
    if not q:
        return (4, len(low))
    if low == q:
        rank = 0
    elif low.startswith(q):
        rank = 1
    elif q in low:
        rank = 2
    elif all(word in low for word in q.split()):
        rank = 3
    else:
        rank = 4
    return (rank, len(low))


# --------------------------------------------------------------- search

def search(query: str, limit: int = 16) -> list[dict]:
    """Cinemeta movie + series search in the Find-audio row shape."""
    q = (query or "").strip()
    if not q:
        return []
    rows, seen = [], set()
    for kind, prefix, label in (("movie", "m", "Movie"),
                                ("series", "s", "Series")):
        url = "%s/catalog/%s/top/search=%s.json" % (
            CINEMETA, kind, quote(q[:60], safe=""))
        try:
            data = _json(url) or {}
        except StremioError as exc:
            log.warning("stremio: %s search failed: %s", kind, exc)
            continue
        for meta in data.get("metas") or []:
            if not isinstance(meta, dict):
                continue
            imdb = str(meta.get("id") or "")
            if not imdb.startswith("tt") or imdb in seen:
                continue
            if meta.get("type") not in (None, kind):
                continue
            seen.add(imdb)
            release = str(meta.get("releaseInfo") or meta.get("year") or "")
            year = (_YEAR_RE.search(release).group(1)
                    if _YEAR_RE.search(release) else "")
            rows.append({
                "id": "stremio:%s|%s" % (prefix, imdb),
                "source": "stremio",
                "sourceId": "%s|%s" % (prefix, imdb),
                "title": str(meta.get("name") or "").strip(),
                "author": "",
                "narrator": "",
                "year": year,
                "duration": 0,
                "chapters": 0,
                "language": "",
                "format": label,
                "size": "",
                "license": "Stremio catalog — film/TV audio via your debrid account",
                "licenseUrl": "",
                "detailUrl": "https://www.imdb.com/title/%s/" % imdb,
                "description": "",
                "downloads": 0,
                "cover": str(meta.get("poster") or ""),
                "account": True,
            })
    rows.sort(key=lambda r: (
        _title_relevance(r["title"], q),
        -int(r["year"]) if r["year"].isdigit() else 0))
    return rows[:max(1, limit)]


# ---------------------------------------------------------------- meta

def _meta(kind: str, imdb: str) -> dict:
    """Cinemeta meta for a movie or series (cached)."""
    key = "%s:%s" % (kind, imdb)
    now = time.time()
    hit = _META_CACHE.get(key)
    if hit and now - hit[0] < _META_TTL_S:
        return hit[1]
    path_kind = "series" if kind == "s" else "movie"
    data = _json("%s/meta/%s/%s.json" % (CINEMETA, path_kind,
                                         quote(imdb, safe="")))
    meta = (data or {}).get("meta") or {}
    _META_CACHE[key] = (now, meta)
    return meta


def episodes(imdb: str) -> dict:
    """{title, seasons: [[season, [[episode, title], …]], …]} — season 0
    (specials) last, matching the rest of the app."""
    meta = _meta("s", imdb)
    by_season: dict[int, list] = {}
    for video in meta.get("videos") or []:
        if not isinstance(video, dict):
            continue
        try:
            season = int(video.get("season") or 0)
            episode = int(video.get("number") or video.get("episode") or 0)
        except (TypeError, ValueError):
            continue
        if episode <= 0:
            continue
        by_season.setdefault(season, []).append(
            (episode, str(video.get("name") or video.get("title")
                          or "Episode %d" % episode).strip()))
    order = sorted(by_season, key=lambda s: (s == 0, s))
    return {
        "title": str(meta.get("name") or ""),
        "seasons": [[season, sorted(by_season[season])]
                    for season in order],
    }


def episode_title(imdb: str, season: int, episode: int) -> str:
    try:
        data = episodes(imdb)
    except StremioError:
        return ""
    for s, entries in data["seasons"]:
        if s == int(season):
            for e, title in entries:
                if e == int(episode):
                    return title
    return ""


# ------------------------------------------------------------- streams

def _streams(kind: str, imdb: str, season: int, episode: int) -> list[dict]:
    """Ranked addon streams for one video (movie or episode)."""
    key = (kind, imdb, int(season), int(episode))
    now = time.time()
    hit = _STREAMS_CACHE.get(key)
    if hit and now - hit[0] < _STREAMS_TTL_S:
        return list(hit[1])
    bases = addon_bases()
    if not bases:
        raise StremioError("No Stremio stream addons are available.")
    if kind == "s":
        video_id = "%s:%d:%d" % (imdb, int(season), int(episode))
        path_kind = "series"
    else:
        video_id = imdb
        path_kind = "movie"
    results: dict[int, list] = {}
    lock = threading.Lock()

    def fetch(item):
        index, base, label = item
        try:
            data = _json("%s/stream/%s/%s.json" % (base, path_kind,
                                                  video_id)) or {}
        except StremioError as exc:
            log.debug("stremio: addon %r failed: %s", label, exc)
            return
        streams = data.get("streams") or []
        if isinstance(streams, list):
            with lock:
                results[index] = streams

    tasks = [(i, base, label) for i, (base, label) in enumerate(bases)]
    if len(tasks) == 1:
        fetch(tasks[0])
    else:
        with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS,
                                                len(tasks))) as pool:
            list(pool.map(fetch, tasks))

    ranked, seen = [], set()
    for index in sorted(results):
        label = bases[index][1] if index < len(bases) else ""
        for stream in sorted(
                [s for s in results[index] if isinstance(s, dict)],
                key=lambda s: _rank_key(s, season, episode)):
            info_hash = _info_hash(stream)
            if not info_hash:
                continue                    # direct/non-torrent stream
            file_idx = _file_idx(stream)
            file_name = _file_name(stream)
            identity = (info_hash, file_idx, file_name)
            if identity in seen:
                continue
            seen.add(identity)
            item = dict(stream)
            item["_hash"] = info_hash
            item["_idx"] = file_idx
            item["_file"] = file_name
            item["_addon"] = label
            ranked.append(item)
    _STREAMS_CACHE[key] = (now, ranked)
    return list(ranked)


def pick_file(name: str, tracks: list[dict]) -> list[dict]:
    """Keep the chosen file inside a season pack / movie collection."""
    want = str(name or "").strip()
    if not want or not tracks:
        return tracks

    def base(value):
        return str(value or "").replace("\\", "/").rsplit("/", 1)[-1].lower()

    target = base(want)
    picked = [t for t in tracks if base(t.get("name")) == target]
    if not picked:
        stem = target.rsplit(".", 1)[0]
        loose = [t for t in tracks if stem and (
            stem in base(t.get("name")) or base(t.get("name")) in stem)]
        picked = loose if len(loose) == 1 else []
    if not picked or len(picked) == len(tracks):
        return tracks
    for index, track in enumerate(picked):
        track["index"] = index
    return picked


def _track_title(file_name: str) -> str:
    base = str(file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    cleaned = re.sub(r"^\s*\d{1,4}\s*[-–—.:)]+\s*", "", stem).strip()
    return cleaned or stem or "Track"


def _chapters(tracks: list[dict]) -> list[dict]:
    """Debrid tracks -> the chapter schema jobs.create requires."""
    chapters = []
    for index, track in enumerate(tracks):
        name = str(track.get("name") or "")
        base = name.replace("\\", "/").rsplit("/", 1)[-1] or \
            "Track %d" % (index + 1)
        ext = ("." + base.rsplit(".", 1)[-1].lower()) if "." in base else ""
        chapters.append({
            "index": index + 1,
            "title": _track_title(base),
            "fileName": base,
            "url": "",
            "duration": 0,
            "size": int(track.get("size") or 0),
            "format": "MP3" if ext == ".mp3"
            else (ext.lstrip(".").upper() or "VIDEO"),
            "debrid": {
                "provider": track.get("provider") or "",
                "tid": track.get("tid") or "",
                "fid": track.get("fid") or "",
                "url": track.get("url") or "",
            },
        })
    return chapters


# -------------------------------------------------------------- labels

def _display(parsed: dict) -> dict:
    """Title/cover/year/episode name for an item id."""
    kind = parsed["kind"]
    imdb = parsed["imdb"]
    meta = _meta(kind, imdb)
    name = str(meta.get("name") or "Stremio title")
    release = str(meta.get("releaseInfo") or meta.get("year") or "")
    year = (_YEAR_RE.search(release).group(1)
            if _YEAR_RE.search(release) else "")
    title = name
    if kind == "s" and parsed["episode"]:
        ep_title = episode_title(imdb, parsed["season"], parsed["episode"])
        title += " — S%02dE%02d" % (parsed["season"], parsed["episode"])
        if ep_title:
            title += " %s" % ep_title
    return {
        "title": title,
        "show": name,
        "year": year,
        "cover": str(meta.get("poster") or ""),
        "format": "Series" if kind == "s" else "Movie",
        "detailUrl": "https://www.imdb.com/title/%s/" % imdb,
    }


# -------------------------------------------------------------- detail

def item_detail(source_id: str) -> dict:
    """A chosen Stremio item/release, ready for jobs.create.

    Without a release hash (the normal "Make this card" path) the best
    cached addon release is chosen first; a series id carries its
    episode. Cached -> chapters; otherwise a debrid block so the job
    queues and waits exactly like an uncached AudioBookBay book.
    """
    parsed = parse_id(source_id)
    cache_key = source_id
    now = time.time()
    hit = _DETAIL_CACHE.get(cache_key)
    if hit and now - hit[0] < _DETAIL_TTL_S:
        return dict(hit[1])

    display = _display(parsed)
    api = debrid.Debrid.from_config()
    info_hash = parsed["infoHash"]
    file_name = parsed["fileName"]
    file_idx = parsed["fileIdx"]
    provider = ""
    tracks: list[dict] = []

    if not api.configured():
        detail = _detail_block(parsed, display, "", "", "", "", "unconfigured")
        detail["debrid"]["note"] = (
            "Add a TorBox or Premiumize key in Settings to use Stremio.")
        return detail

    if info_hash:
        magnet = magnet_for(info_hash, file_name or display["title"])
    else:
        streams = _streams(parsed["kind"], parsed["imdb"],
                           parsed["season"], parsed["episode"])
        if not streams:
            raise ValueError(
                "No Stremio stream addon found a torrent for this title. "
                "Check that Torrentio is installed in Stremio.")
        chosen = None
        for stream in streams[:_MAX_CANDIDATES]:
            candidate = magnet_for(stream["_hash"], stream["_file"])
            try:
                prov, found = api.resolve_tracks(
                    stream["_hash"], candidate, include_video=True)
            except Exception as exc:  # noqa: BLE001 - try the next release
                log.warning("stremio: release probe failed: %s", exc)
                continue
            found = pick_file(stream["_file"], found)
            if found:
                chosen, provider, tracks = stream, prov, found
                break
        if chosen is None:
            chosen = streams[0]             # nothing cached: queue this one
        info_hash = chosen["_hash"]
        file_idx = chosen["_idx"]
        file_name = chosen["_file"]
        magnet = magnet_for(info_hash, file_name or display["title"])

    detail = _detail_block(parsed, display, info_hash, magnet,
                           file_name, file_idx, "unknown")
    detail["debrid"]["provider"] = provider
    detail["debrid"]["file_name"] = file_name
    detail["debrid"]["fileIdx"] = file_idx

    if not tracks:
        try:
            provider, found = api.resolve_tracks(
                info_hash, magnet, include_video=True)
            tracks = pick_file(file_name, found)
        except Exception as exc:  # noqa: BLE001
            detail["debrid"]["state"] = "error"
            detail["debrid"]["note"] = "Debrid lookup failed: %s" % exc
            tracks = []

    if tracks:
        detail["chapters"] = _chapters(tracks)
        detail["debrid"].update({"provider": provider, "state": "cached"})
        label = debrid.PROVIDER_LABELS.get(provider, provider)
        detail["license"] = (
            "Stremio release — audio extracted from the video, cached on %s"
            % label)
    else:
        state, progress = "missing", 0
        try:
            state, progress, _prov = api.status(info_hash, magnet)
        except Exception:  # noqa: BLE001
            pass
        detail["debrid"].update({"state": state, "progress": progress})
        detail["debrid"]["note"] = (
            "Not cached yet — making the card adds it to your account first."
            if state == "missing" else
            "The provider is fetching this torrent; the card continues "
            "automatically when it is ready.")

    _DETAIL_CACHE[cache_key] = (time.time(), detail)
    return dict(detail)


def _detail_block(parsed, display, info_hash, magnet, file_name, file_idx,
                  state) -> dict:
    return {
        "id": "stremio:%s" % _source_id(parsed),
        "source": "stremio",
        "sourceId": _source_id(parsed),
        "title": display["title"],
        "author": display["show"] if parsed["kind"] == "s" else "",
        "narrator": "",
        "year": display["year"],
        "duration": 0,
        "chapters": [],
        "language": "",
        "format": display["format"],
        "sizeText": "",
        "license": "Stremio release (film/TV audio via your debrid account)",
        "licenseUrl": "",
        "detailUrl": display["detailUrl"],
        "description": "",
        "cover": display["cover"],
        "debrid": {
            "infoHash": info_hash,
            "magnet": magnet,
            "state": state,
            "file_name": file_name,
            "fileIdx": file_idx,
        },
    }


def _source_id(parsed) -> str:
    if parsed["kind"] == "s":
        return series_id(parsed["imdb"], parsed["season"], parsed["episode"])
    return movie_id(parsed["imdb"])


# ------------------------------------------------------------- releases

def releases(source_id: str) -> dict:
    """The Links dialog's payload: one row per addon release.

    The row's ``id`` carries the chosen release; the UI starts the job
    with it. Nothing here adds a torrent or exposes an addon URL (those
    can embed the user's own debrid key).
    """
    parsed = parse_id(source_id)
    display = _display(parsed)
    streams = _streams(parsed["kind"], parsed["imdb"],
                       parsed["season"], parsed["episode"])
    rows = []
    for stream in streams[:_MAX_RELEASES]:
        blob = "%s %s" % (stream.get("name", ""), stream.get("title", ""))
        size = _size_bytes(blob)
        name = str(stream.get("name") or "")
        cached = bool(_CACHED_HINT_RE.search(name))
        res = _resolution(blob)
        label = stream.get("_addon") or "Stremio"
        label_bits = []
        if res:
            label_bits.append("%dp" % res)
        label_bits.append(label)
        rows.append({
            "provider": str(stream.get("_addon") or "stremio"),
            "label": " · ".join(label_bits),
            "configured": True,
            "cached": cached,
            "state": "cached" if cached else "missing",
            "progress": 0, "seeds": None, "peers": None, "eta": None,
            "downloadState": "", "transferId": None,
            "fileCount": 1, "bytesTotal": size,
            "files": [{
                "name": stream.get("_file") or name,
                "size": size,
                "type": (stream.get("_file") or "").rsplit(".", 1)[-1].upper(),
            }],
            "error": "",
            "id": release_id(parsed["kind"], parsed["imdb"],
                             parsed["season"], parsed["episode"],
                             stream["_hash"], stream["_idx"],
                             stream.get("_file") or ""),
        })
    return {
        "id": "stremio:%s" % source_id,
        "source": "stremio",
        "sourceId": source_id,
        "kind": "stremio",
        "title": display["title"],
        "author": display["show"] if parsed["kind"] == "s" else "",
        "cover": display["cover"],
        "detailUrl": display["detailUrl"],
        "format": display["format"],
        "sizeText": "",
        "infoHash": parsed["infoHash"],
        "streams": rows,
    }
