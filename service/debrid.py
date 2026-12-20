"""Direct TorBox + Premiumize API clients.

Ported from an earlier audiobook project (`src/debrid.py`); the request/response
shapes below were live-verified against TorBox on 2026-11-14 (Dune),
so treat them as facts rather than guesses.

Flow for one book:
    magnet (built by service.abb from an AudioBookBay post's info-hash,
    or by service.mam from a .torrent's raw bytes) -> availability() on
    each provider in config order -> the first CACHED provider lists its
    audio files as tracks with per-file CDN links -> jobs.py mints a
    fresh link per download and streams/encodes it.

Credential rules (project-wide): API keys are user credentials. Nothing
here may log a URL that embeds one — TorBox's requestdl takes the token
as a query parameter, so that endpoint is logged as "requestdl" with no
URL. Errors are logged by exception class + API "error" strings, which
never contain keys.

All clients take an injectable ``session`` (requests.Session shape:
.request(method, url, params=, data=, headers=, timeout=) returning an
object with .status_code/.json()/.headers) — the offline test suite
drives the whole client through canned responses.
"""

from __future__ import annotations

import logging
import re

from . import config

log = logging.getLogger(__name__)

USER_AGENT = "MichaelYotoMaker/0.1"
_TIMEOUT = 20          # seconds per API call
_AUDIO_EXTS = (".mp3", ".m4b", ".m4a", ".flac", ".ogg", ".opus", ".aac",
               ".wma", ".wav")
# Stremio's catalogs are film/TV: the torrent's video container is the
# source, and the Yoto job extracts its audio track with ffmpeg.
_VIDEO_EXTS = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts",
               ".m2ts", ".mpg", ".mpeg", ".wmv", ".flv", ".ogv", ".iso")
_SAMPLE_MAX_BYTES = 20 * 1024 ** 2

PROVIDERS = ("torbox", "premiumize")
PROVIDER_LABELS = {"torbox": "TorBox", "premiumize": "Premiumize"}


# ---------------------------------------------------------------- helpers

def is_audio_file(name: str) -> bool:
    """True when a torrent file name is an audiobook track (extension
    check only — cover.jpg / playlist.nfo must never become chapters)."""
    return str(name or "").lower().endswith(_AUDIO_EXTS)


def is_video_file(name: str) -> bool:
    """True for a film/TV container (Stremio sources)."""
    return str(name or "").lower().endswith(_VIDEO_EXTS)


def _is_media_file(f) -> bool:
    """Audio, or a real video file — film torrents carry samples and
    featurettes that would otherwise become bogus tracks."""
    name = str(f.get("name") or "")
    low = name.lower()
    if is_audio_file(name):
        return True
    if not is_video_file(name):
        return False
    size = int(f.get("size") or 0)
    if ("sample" in low or "trailer" in low) and size < 500 * 1024 ** 2:
        return False
    return size == 0 or size >= _SAMPLE_MAX_BYTES


# Roman numeral words (standalone, case-insensitive) — live-caught on
# a Fellowship torrent: its uploader wrote 22 files as "Book I/II -
# Chapter NN" but one as "Book 1 - Chapter 08". To a plain natural sort,
# "book 1" < "book i" as text, so the stray digit-file jumped to
# position 0 and playback "started on chapter 8". Normalizing roman
# words to arabic digits BEFORE the split makes Book I == Book 1.
_ROMAN_WORD_RE = re.compile(
    r"\b(i|ii|iii|iv|v|vi|vii|viii|ix|x|xi|xii|xiii|xiv|xv|xvi|xvii"
    r"|xviii|xix|xx)\b", re.IGNORECASE)
_ROMAN_VALUES = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6,
                 "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11,
                 "xii": 12, "xiii": 13, "xiv": 14, "xv": 15, "xvi": 16,
                 "xvii": 17, "xviii": 18, "xix": 19, "xx": 20}


def _romanize(text: str) -> str:
    """'book i - chapter 01' -> 'book 1 - chapter 01' (standalone roman
    words only; roman letters inside words are untouched)."""
    return _ROMAN_WORD_RE.sub(
        lambda m: str(_ROMAN_VALUES.get(m.group(0).lower(), 0)), text)


def natural_key(name: str):
    """Sort key that orders 'Chapter 2' before 'Chapter 10' (audiobook
    multi-file releases number their parts; plain lexicographic order
    would put 10 ahead of 2), with roman-numbered parts ('Book II')
    sorting as their arabic values. Every element is type-tagged so a
    digit chunk can never be compared against a text chunk."""
    parts = re.split(r"(\d+)", _romanize(str(name or "").lower()))
    return [(1, int(p), "") if p.isdigit() else (0, 0, p) for p in parts]


def _tracks(files, provider: str, tid: str, keep):
    """Filter a raw file list, natural-sort it, and re-index as track
    dicts (index 0..n-1 in play order). ``tid`` (the provider torrent
    id) rides along so TorBox links can be minted per download.

    TorBox single-file torrents carry file id **0**, which is falsy —
    every id comparison below uses ``is not None`` on purpose.
    """
    picked = [f for f in (files or []) if keep(f)]
    picked.sort(key=lambda f: natural_key(f.get("name", "")))
    return [
        {
            "index": i,
            "name": f.get("name", ""),
            "size": int(f.get("size") or 0),
            "url": f.get("url", "") or "",
            "provider": provider,
            "tid": "" if tid is None and f.get("tid") is None
            else str(tid if tid is not None else f.get("tid")),
            "fid": "" if f.get("id") is None else str(f.get("id")),
        }
        for i, f in enumerate(picked)
    ]


def audio_tracks(files, provider: str, tid: str = ""):
    """Audio files only — the audiobook sources (ABB / MAM)."""
    return _tracks(files, provider, tid,
                   lambda f: is_audio_file(f.get("name", "")))


def media_tracks(files, provider: str, tid: str = ""):
    """Audio AND video files — the Stremio path. A film torrent has no
    audio entries; its container becomes the track and ffmpeg extracts
    the audio during prepare."""
    return _tracks(files, provider, tid, _is_media_file)


def hash_of(magnet: str) -> str:
    """The 40-hex btih from a magnet URI, lowercased ('' when absent —
    v1 hashes only; ABB torrents are all v1)."""
    m = re.search(r"urn:btih:([0-9a-fA-F]{40})", str(magnet or ""))
    return m.group(1).lower() if m else ""


class DebridError(Exception):
    """A provider API call failed (network, auth, or an API-level error
    string). The message must never embed the API key."""


# ---------------------------------------------------------------- TorBox

class TorBoxClient:
    NAME = "torbox"
    LABEL = "TorBox"
    BASE = "https://api.torbox.app/v1/api"

    def __init__(self, api_key: str, session=None):
        self.api_key = str(api_key or "").strip()
        if session is None:
            import requests
            session = requests.Session()
        self.session = session

    def _headers(self):
        return {"Authorization": "Bearer " + self.api_key,
                "User-Agent": USER_AGENT}

    def _call(self, method: str, path: str, params=None, data=None):
        url = self.BASE + path
        try:
            resp = self.session.request(
                method, url, params=params, data=data,
                headers=self._headers(), timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            raise DebridError("torbox: %s: %s" % (path, exc.__class__.__name__)) \
                from None
        return self._parse(resp, path)

    @staticmethod
    def _parse(resp, path: str):
        """TorBox answers {"success": bool, "data"|"error": ...}; HTTP
        401 means a bad/expired key."""
        if resp.status_code == 401:
            raise DebridError("torbox: %s: unauthorized (bad API key?)"
                              % path)
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            raise DebridError("torbox: %s: HTTP %d, non-JSON body"
                              % (path, resp.status_code)) from None
        if not isinstance(body, dict):
            return body
        if body.get("success") is False:
            # the error detail may sit under several keys depending on
            # endpoint/age; none of them embed the key
            err = (body.get("detail") or body.get("error")
                   or body.get("message") or "unknown error")
            raise DebridError("torbox: %s: %s" % (path, err))
        return body.get("data", body)

    # -- cache / transfers ------------------------------------------------

    def check_cached(self, info_hash: str) -> bool:
        """True when the provider already has the torrent (instant
        download — the overwhelmingly common ABB case: popular uploads
        are cached)."""
        data = self._call("GET", "/torrents/checkcached",
                          params={"hash": info_hash.lower(),
                                  "format": "object"})
        if isinstance(data, dict):
            return bool(data.get(info_hash.lower()))
        if isinstance(data, list):
            return bool(data) and bool(data[0])
        return False

    def add(self, magnet: str):
        """Queue the magnet server-side — IDEMPOTENT: an already-active
        or provider-cached torrent answers success ("Found Cached
        Torrent") with the EXISTING id (live-verified 2026-11-14), so
        add() doubles as "recover the torrent id for this hash"."""
        data = self._call("POST", "/torrents/createtorrent",
                          data={"magnet": magnet})
        if isinstance(data, dict):
            return {"id": data.get("torrent_id") or data.get("id"),
                    "name": data.get("name", "")}
        return {"id": None, "name": ""}

    def _by_id(self, torrent_id):
        """The full torrent dict via mylist?id= — the ONE filter TorBox
        honors (hash filtering is ignored, the unfiltered list caps at
        1000 entries and CDN-caches)."""
        if torrent_id is None:
            return None
        data = self._call("GET", "/torrents/mylist",
                          params={"id": torrent_id})
        if isinstance(data, list) and data:
            return data[0]
        if isinstance(data, dict):
            return data
        return None

    def find(self, info_hash: str, magnet: str = ""):
        """The account's torrent dict for this hash, or None.

        With a magnet: createtorrent's idempotent reply + mylist?id= is
        deterministic and always current. Without one: best-effort scan
        of the capped mylist (a >1000-torrent account may lie)."""
        if magnet:
            try:
                got = self.add(magnet)          # idempotent id recovery
                t = self._by_id(got.get("id"))
                if t is not None \
                        and str(t.get("hash", "")).lower() == \
                        info_hash.lower():
                    return t
            except DebridError:
                pass                            # fall through to the scan
        want = info_hash.lower()
        data = self._call("GET", "/torrents/mylist")
        for t in (data if isinstance(data, list) else []):
            if str(t.get("hash", "")).lower() == want:
                return t
        return None

    @staticmethod
    def _as_status(t: dict):
        """Map TorBox's live fields (a `cached` bool plus
        `download_state`) to the shared vocabulary.

        TorBox's strings are free text: a dead torrent answers
        "stalled (no seeds)" — an unhandled value here used to fall through
        to "queued" and parked the job on "waiting" for six hours.
        """
        if t.get("cached"):
            return "cached"
        raw = str(t.get("download_state", "")).lower().strip()
        if raw in ("cached", "completed"):
            return "cached"
        if raw.startswith("stalled"):
            return "stalled"          # "stalled (no seeds)" / "(no peers)"
        if raw in ("paused", "stopped"):
            return "paused"
        if raw in ("checking", "checkingresume", "metadl", "meta_dl"):
            return "checking"
        if raw == "downloading":
            return "downloading"
        if raw in ("queued", "pending", "uploading", "saving", "recovering",
                   "in queue"):
            return "queued"
        if raw in ("error", "dead"):
            return "error"
        return "queued"

    def status(self, info_hash: str, magnet: str = ""):
        """(state, progress 0-100, torrent dict) — state one of
        'missing'/'queued'/'downloading'/'cached'/'error'."""
        t = self.find(info_hash, magnet)
        if t is None:
            return "missing", 0, None
        prog = t.get("progress") or 0
        try:
            prog = float(prog)
        except (TypeError, ValueError):
            prog = 0.0
        if prog <= 1.0:                # TorBox reports a 0..1 fraction
            prog *= 100.0
        return self._as_status(t), int(prog), t

    def files(self, info_hash: str, magnet: str = "",
              include_video: bool = False):
        """Ready-to-download tracks when the torrent is cached; [] while
        it is not ready yet. The magnet makes the lookup deterministic
        (createtorrent recovers the id even for an already-cached
        torrent). ``include_video`` admits film/TV containers for the
        Stremio source."""
        st, _prog, t = self.status(info_hash, magnet)
        if st != "cached" or t is None:
            return []
        raw = t.get("files") or []
        # mylist embeds no download URLs — only ids (single-file torrents
        # carry id 0; multi-file packs have real per-file ids). The
        # per-track URL is requested lazily via file_url() (TorBox links
        # expire, so they are minted per download, never stored).
        build = media_tracks if include_video else audio_tracks
        return build(raw, self.NAME, tid=t.get("id"))

    def file_url(self, torrent_id, file_id) -> str:
        """A fresh CDN link for one file. The token rides the query
        string — this URL must never be logged (only the path name)."""
        try:
            resp = self.session.request(
                "GET", self.BASE + "/torrents/requestdl",
                params={"token": self.api_key,
                        "torrent_id": torrent_id,
                        "file_id": file_id},
                headers={"User-Agent": USER_AGENT},
                timeout=_TIMEOUT, allow_redirects=False)
        except Exception as exc:  # noqa: BLE001
            raise DebridError("torbox: requestdl: %s"
                              % exc.__class__.__name__) from None
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("Location", "")
            if loc:
                return loc
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            raise DebridError("torbox: requestdl: HTTP %d"
                              % resp.status_code) from None
        if isinstance(body, dict) and body.get("success"):
            url = str(body.get("data") or "")
            if url:
                return url
        raise DebridError("torbox: requestdl: no link in response")


    def remove_torrent(self, torrent_id) -> bool:
        """Delete the torrent from the account.

        TorBox's controltorrent takes a JSON body — form-encoded data is
        rejected with a 422 ("Input should be a valid dictionary"), so this
        uses ``json=`` rather than the usual ``data=`` path.
        """
        try:
            resp = self.session.request(
                "POST", self.BASE + "/torrents/controltorrent",
                json={"torrent_id": torrent_id, "operation": "delete"},
                headers=self._headers(), timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            raise DebridError("torbox: controltorrent: %s"
                              % exc.__class__.__name__) from None
        if resp.status_code == 401:
            raise DebridError("torbox: controltorrent: unauthorized "
                              "(bad API key?)")
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            raise DebridError("torbox: controltorrent: HTTP %d"
                              % resp.status_code) from None
        if isinstance(body, dict) and body.get("success") is False:
            raise DebridError("torbox: controltorrent: %s"
                              % (body.get("detail") or body.get("error")
                                 or "failed"))
        return True


# ------------------------------------------------------------ Premiumize

class PremiumizeClient:
    NAME = "premiumize"
    LABEL = "Premiumize"
    BASE = "https://www.premiumize.me/api"

    def __init__(self, api_key: str, session=None):
        self.api_key = str(api_key or "").strip()
        if session is None:
            import requests
            session = requests.Session()
        self.session = session
        # info-hash -> transfer id, filled by add(). The live transfer
        # list carries NO magnet/hash (its `src` is an API job URL), so
        # this is the only way to map a hash back to a transfer.
        self._by_hash: dict[str, str] = {}

    def _call(self, method: str, path: str, data=None):
        url = self.BASE + path
        payload = dict(data or {})
        payload["apikey"] = self.api_key
        try:
            if method.upper() == "GET":
                # Premiumize reads the key from the query string. A form
                # body on GET is ignored — which made every authenticated
                # GET answer "Not logged in", so Premiumize looked empty
                # and the app fell back to TorBox.
                resp = self.session.request(
                    method, url, params=payload,
                    headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT)
            else:
                resp = self.session.request(
                    method, url, data=payload,
                    headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            raise DebridError("premiumize: %s: %s"
                              % (path, exc.__class__.__name__)) from None
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            raise DebridError("premiumize: %s: HTTP %d, non-JSON body"
                              % (path, resp.status_code)) from None
        if resp.status_code == 401:
            raise DebridError("premiumize: %s: unauthorized (bad API key?)"
                              % path)
        if resp.status_code >= 400:
            # A JSON body that isn't Premiumize's (a parked/blocked host)
            # used to sail through as an empty success. Fail loudly.
            detail = ""
            if isinstance(body, dict):
                detail = str(body.get("message") or body.get("detail") or "")
            raise DebridError(
                "premiumize: %s: HTTP %d%s"
                % (path, resp.status_code, (" — " + detail[:120]) if detail else ""))
        status = str(body.get("status", "")).lower() if isinstance(body, dict) \
            else ""
        if status == "error":
            msg = body.get("message", "unknown error") if isinstance(body, dict) \
                else "unknown error"
            raise DebridError("premiumize: %s: %s" % (path, msg))
        if isinstance(body, dict) and "status" not in body \
                and "response" not in body:
            raise DebridError("premiumize: %s: unexpected response" % path)
        return body.get("response", body) if isinstance(body, dict) else body

    # -- cache / transfers ------------------------------------------------

    def check_cached(self, info_hash: str) -> bool:
        data = self._call("POST", "/cache/check",
                          data={"items[]": info_hash.lower(),
                                "type": "direct"})
        # Live shape: {"status":"success","response":[true|false]}.
        # Older shapes nested an items list with per-item dicts.
        if isinstance(data, list):
            return bool(data) and bool(data[0])
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            for item in items:
                if isinstance(item, bool):
                    return item
                if isinstance(item, dict) and \
                        str(item.get("id", "")).lower() == info_hash.lower():
                    return str(item.get("status", "")).lower() == "cached"
        return False

    def add(self, magnet: str):
        """Queue the magnet; a pre-existing transfer also lands here as
        success (Premiumize answers the existing transfer object — the
        call is idempotent), so add() doubles as id recovery."""
        data = self._call("POST", "/transfer/create", data={"src": magnet})
        if isinstance(data, dict) and data.get("id"):
            found = hash_of(magnet)
            if found:
                self._by_hash[found] = str(data["id"])
            return {"id": data.get("id"), "name": data.get("name", "")}
        # No id means Premiumize did not queue anything. Raising lets the
        # facade try the next provider instead of camping on a phantom.
        raise DebridError("premiumize: transfer/create returned no id")

    def _transfers(self):
        data = self._call("GET", "/transfer/list")
        if isinstance(data, dict):
            return data.get("transfers") or []
        return data if isinstance(data, list) else []

    def find(self, info_hash: str, magnet: str = ""):
        """The transfer dict for this hash.

        The live list carries no hash, so the mapping comes from add()'s
        id (idempotent, so a resume can recover it) or from the legacy
        shapes where ``src`` still held the magnet.
        """
        want = info_hash.lower()
        if magnet:
            try:
                got = self.add(magnet)
                if got.get("id"):
                    self._by_hash[want] = str(got["id"])
            except DebridError:
                pass
        transfers = self._transfers()
        transfer_id = self._by_hash.get(want)
        if transfer_id:
            for t in transfers:
                if str(t.get("id")) == str(transfer_id):
                    return t
        for t in transfers:          # older API: src was the magnet
            src = str(t.get("src", ""))
            m = re.search(r"urn:btih:([0-9a-fA-F]{40})", src)
            if m and m.group(1).lower() == want:
                return t
        return None

    @staticmethod
    def _as_status(t: dict):
        raw = str(t.get("status", "")).lower()
        # "seeding" is the live word for a finished torrent whose files
        # are already available; treating only "finished" as ready made
        # a ready release look like it was still downloading.
        if raw in ("finished", "seeding"):
            return "cached"
        if raw in ("running", "waiting", "queued"):
            return "downloading" if raw == "running" else "queued"
        if raw in ("error", "expired"):
            return "error"
        return "queued"

    def status(self, info_hash: str, magnet: str = ""):
        """Premiumize matches transfers by an id recovered from the
        magnet; without one it uses the id add() already recorded."""
        t = self.find(info_hash, magnet)
        if t is None:
            return "missing", 0, None
        try:
            prog = round(float(t.get("progress") or 0) * 100)
        except (TypeError, ValueError):
            prog = 0
        return self._as_status(t), prog, t

    def _folder_files(self, folder_id: str, depth: int = 0):
        """Every file under a transfer folder, walking subfolders (audio
        releases usually nest discs/parts one or two levels deep)."""
        data = self._call("GET", "/folder/list", data={"id": folder_id})
        content = None
        if isinstance(data, dict):
            content = data.get("content", data.get("files"))
        files = []
        for item in content or []:
            if str(item.get("type", "")).lower() == "folder":
                if depth < 3:
                    files.extend(self._folder_files(item.get("id"), depth + 1))
                continue
            files.append(item)
        return files

    def files(self, info_hash: str, magnet: str = "",
              include_video: bool = False):
        """Tracks with DIRECT CDN urls. A multi-file release lists its
        files under ``folder_id``; a single-file transfer has a
        ``file_id`` instead and its link comes from item/details.
        ``include_video`` admits film/TV containers (Stremio)."""
        st, _prog, t = self.status(info_hash, magnet)
        if st == "missing":
            if not magnet:
                return []
            self.add(magnet)
            st, _prog, t = self.status(info_hash, magnet)
        if st != "cached" or t is None:
            return []
        raw = []
        if t.get("folder_id"):
            for f in self._folder_files(str(t["folder_id"])):
                raw.append({
                    "id": f.get("id"),
                    "name": f.get("name", ""),
                    "size": f.get("size", 0),
                    "url": f.get("link") or f.get("directlink")
                           or f.get("url") or f.get("stream_link") or "",
                })
        elif t.get("file_id"):
            detail = self._call("GET", "/item/details",
                                data={"id": t["file_id"]})
            if isinstance(detail, dict) and detail.get("link"):
                raw.append({
                    "id": detail.get("id") or t.get("file_id"),
                    "name": detail.get("name") or t.get("name") or "",
                    "size": detail.get("size") or 0,
                    "url": detail.get("link"),
                })
        build = media_tracks if include_video else audio_tracks
        return build(raw, self.NAME)


    def remove_transfer(self, transfer_id) -> bool:
        """Delete a transfer from the Premiumize account."""
        self._call("POST", "/transfer/delete", data={"id": transfer_id})
        return True


# ---------------------------------------------------------------- facade

CLIENTS = {"torbox": TorBoxClient, "premiumize": PremiumizeClient}


# Ordered so a "best known" state wins: a cached torrent beats a live
# download, which beats a queue entry, which beats a stalled/paused one.
_STATUS_RANK = {"missing": 0, "error": 1, "paused": 2, "stalled": 3,
                "queued": 4, "checking": 4, "downloading": 5, "cached": 6}


def _as_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


class Debrid:
    """Provider-ordered facade over the two clients, built from config.

    Usage:
        d = Debrid.from_config()
        avail = d.availability(hash)             # {provider: cached bool}
        tracks = d.resolve_tracks(hash, magnet)  # first cached provider
        st, prog, prov = d.status(hash, magnet)  # best-known transfer state
    """

    def __init__(self, keys: dict, order=None, session=None):
        self._clients = {}
        wanted = [p for p in (order or PROVIDERS) if p in CLIENTS]
        for prov in PROVIDERS:
            if prov not in wanted:
                wanted.append(prov)          # keys still count if unlisted
        for prov in wanted:
            key = str((keys or {}).get(prov) or "").strip()
            if not key:
                continue                 # providers without a key are dropped
            try:
                self._clients[prov] = CLIENTS[prov](key, session=session)
            except Exception as exc:  # noqa: BLE001
                log.warning("debrid: %s client init failed: %r", prov, exc)

    @classmethod
    def from_config(cls, session=None):
        """Build from the stored config: provider order, then keys.
        Providers without a stored key are skipped (a dead key must not
        block a working subscription)."""
        order = config.get("debrid", "providerOrder", default=[]) or []
        keys = {prov: config.get(prov, "apiKey", default="")
                for prov in PROVIDERS}
        return cls(keys, order=order, session=session)

    def providers(self) -> list:
        return list(self._clients)

    def configured(self) -> bool:
        return bool(self._clients)

    def client(self, provider: str):
        return self._clients.get(provider)

    def _ordered(self, provider: str = ""):
        """The clients to try. An explicit provider is used ALONE — the
        user picked that row in the Links dialog, and falling back to the
        other provider would silently do the wrong thing."""
        if provider:
            client = self._clients.get(provider)
            return {provider: client} if client else {}
        return self._clients

    def availability(self, info_hash: str) -> dict:
        """{provider: bool} — cached/ready right now. A provider whose
        call fails simply reports False."""
        out = {}
        for prov, client in self._clients.items():
            try:
                out[prov] = bool(client.check_cached(info_hash))
            except DebridError as exc:
                log.warning("debrid: %s cache check failed: %s", prov, exc)
                out[prov] = False
        return out

    def cached_provider(self, info_hash: str) -> str:
        """The first configured provider with the torrent cached, or ''."""
        for prov, client in self._clients.items():
            try:
                if client.check_cached(info_hash):
                    return prov
            except DebridError as exc:
                log.warning("debrid: %s cache check failed: %s", prov, exc)
        return ""

    def resolve_tracks(self, info_hash: str, magnet: str = "",
                       include_video: bool = False, provider: str = ""):
        """(provider, [track dicts]) from the first provider in config
        order (or ONLY ``provider`` when given) that has the torrent
        cached; ('', []) when nobody does. Track urls for TorBox stay
        empty here — minted per download via play_url() (they expire);
        Premiumize urls are embedded. ``include_video`` is for Stremio: a
        film container is the track and ffmpeg extracts its audio."""
        for prov, client in self._ordered(provider).items():
            try:
                if not client.check_cached(info_hash):
                    continue
                tracks = client.files(info_hash, magnet,
                                      include_video=include_video)
                if tracks:
                    return prov, tracks
            except DebridError as exc:
                log.warning("debrid: %s resolve failed: %s", prov, exc)
        return "", []

    def add_first(self, magnet: str, provider: str = ""):
        """Queue the magnet on the first provider that accepts it (or only
        on ``provider`` when the caller picked one).
        Returns the provider token, or '' when every provider refused."""
        for prov, client in self._ordered(provider).items():
            try:
                client.add(magnet)
                return prov
            except DebridError as exc:
                log.warning("debrid: %s add failed: %s", prov, exc)
        return ""

    def play_url(self, track: dict) -> str:
        """A ready-to-use CDN URL for a track. Premiumize tracks carry
        their final url; TorBox tracks mint a fresh one (expired stored
        links would 403 minutes later). Raises DebridError when the
        provider can't mint one."""
        url = str(track.get("url") or "")
        if url:
            return url
        client = self._clients.get(track.get("provider") or "")
        if client is None or not hasattr(client, "file_url"):
            raise DebridError("debrid: no client for %s"
                              % (track.get("provider") or "?"))
        tid, fid = track.get("tid"), track.get("fid")
        if tid is None or fid is None or tid == "" or fid == "":
            raise DebridError("debrid: track lacks provider ids")
        return client.file_url(tid, fid)

    def status(self, info_hash: str, magnet: str = "", provider: str = ""):
        """Best (state, progress, provider) across providers — 'cached'
        beats 'downloading' beats 'queued'. The magnet, when known,
        makes TorBox's lookup deterministic. ``provider`` narrows it to
        the one the user picked."""
        best_state, best_prog, best_prov = "missing", 0, ""
        for prov, client in self._ordered(provider).items():
            try:
                st, prog, _t = client.status(info_hash, magnet)
            except DebridError as exc:
                log.warning("debrid: %s status failed: %s", prov, exc)
                continue
            except TypeError:
                continue          # older signature without magnet
            if _STATUS_RANK.get(st, 0) > _STATUS_RANK.get(best_state, 0):
                best_state, best_prog, best_prov = st, prog, prov
        return best_state, best_prog, best_prov

    def status_info(self, info_hash: str, magnet: str = "",
                    provider: str = "") -> dict:
        """The best-known transfer state with its live numbers, for the UI.

        Seeds/peers/ETA only exist for a transfer already on the account
        (Premiumize carries none), and an unknown torrent is a side-effect
        free "missing". ``provider`` narrows the poll to the chosen one.
        """
        best = {"state": "missing", "progress": 0, "provider": "",
                "seeds": None, "peers": None, "eta": None,
                "downloadState": "", "transferId": None, "name": ""}
        for prov, client in self._ordered(provider).items():
            try:
                st, prog, t = client.status(info_hash, magnet)
            except DebridError as exc:
                log.warning("debrid: %s status failed: %s", prov, exc)
                continue
            except TypeError:
                continue
            if _STATUS_RANK.get(st, 0) <= _STATUS_RANK.get(best["state"], 0):
                continue
            torrent = t if isinstance(t, dict) else {}
            best = {
                "state": st,
                "progress": prog,
                "provider": prov,
                "seeds": _as_int(torrent.get("seeds")),
                "peers": _as_int(torrent.get("peers")),
                "eta": _as_int(torrent.get("eta")),
                "downloadState": str(torrent.get("download_state")
                                     or torrent.get("status") or ""),
                "transferId": torrent.get("id"),
                "name": str(torrent.get("name") or ""),
            }
        return best

    def provider_info(self, provider: str, info_hash: str,
                      magnet: str = "") -> dict:
        """One provider's view of a torrent, including its failure text.

        Deliberately magnet-free unless the caller passes one: an unknown
        torrent must not be added to the account just by looking at it.
        """
        row = {"provider": provider, "state": "unconfigured", "progress": 0,
               "seeds": None, "peers": None, "eta": None,
               "downloadState": "", "transferId": None, "name": "",
               "error": ""}
        client = self._clients.get(provider)
        if client is None:
            row["error"] = "No API key set."
            return row
        try:
            st, prog, t = client.status(info_hash, magnet)
        except DebridError as exc:
            row.update(state="error", error=str(exc))
            return row
        torrent = t if isinstance(t, dict) else {}
        row.update({
            "state": st,
            "progress": prog,
            "seeds": _as_int(torrent.get("seeds")),
            "peers": _as_int(torrent.get("peers")),
            "eta": _as_int(torrent.get("eta")),
            "downloadState": str(torrent.get("download_state")
                                 or torrent.get("status") or ""),
            "transferId": torrent.get("id"),
            "name": str(torrent.get("name") or ""),
        })
        return row

    def remove(self, provider: str, transfer_id) -> bool:
        """Remove a transfer from the account. Local cleanup never depends
        on this succeeding — a stale key must not trap a dead job."""
        client = self._clients.get(provider or "")
        if client is None:
            raise DebridError("debrid: no client for %s" % (provider or "?"))
        if transfer_id is None or transfer_id == "":
            raise DebridError("debrid: nothing to remove")
        if hasattr(client, "remove_torrent"):
            return client.remove_torrent(transfer_id)
        if hasattr(client, "remove_transfer"):
            return client.remove_transfer(transfer_id)
        raise DebridError("debrid: %s cannot remove transfers" % provider)
