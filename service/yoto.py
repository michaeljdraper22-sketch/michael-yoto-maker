"""Yoto MYO upload: OAuth (PKCE, public client) + the four-step upload flow.

Verified against the live API by the handoff; kept in one module so it can be
swapped if the young API changes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

import requests

from . import config

AUTH_HOST = "https://login.yotoplay.com"
API_HOST = "https://api.yotoplay.com"
AUDIENCE = "https://api.yotoplay.com"

# Always requested, even if an older config.json stored a shorter list. A
# token minted before user:content:view existed can publish but cannot read a
# card back, and the library screen needs to read cards back.
DEFAULT_SCOPES = [
    "user:content:manage",
    "user:content:view",
    "user:icons:manage",
    "offline_access",
]

# In-flight PKCE state, keyed by `state`. Memory only: the browser round trip
# completes within seconds, and a restart legitimately invalidates it.
_pending: dict[str, dict] = {}


class YotoError(RuntimeError):
    pass


class NotConnected(YotoError):
    pass


# Uploaded display icons are content-addressed, so the same 16x16 PNG is only
# sent once even when it is reused across chapters or cards. The map sits in
# the profile next to config.json, not in a job, so every job shares it.
_ICON_CACHE_PATH = config.APP_DIR / "icons.json"
_icon_lock = threading.Lock()


def _icon_cache() -> dict:
    try:
        return json.loads(_ICON_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _icon_cache_save(cache: dict) -> None:
    _write_cache(_ICON_CACHE_PATH, cache)


# Cover art is bigger than an icon and gets its own map; a cover can be reused
# across every card in a job.
_COVER_CACHE_PATH = config.APP_DIR / "covers.json"
_cover_lock = threading.Lock()


def _cover_cache() -> dict:
    try:
        return json.loads(_COVER_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_cache(path: Path, cache: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        # A cache miss only costs one duplicate upload; never fail a publish on it.
        pass


# --------------------------------------------------------------------------
# PKCE
# --------------------------------------------------------------------------

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _pkce_pair() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def authorize_url() -> dict:
    yoto = config.get("yoto", default={}) or {}
    client_id = (yoto.get("clientId") or "").strip()
    redirect = (yoto.get("callbackUrl") or "http://localhost:8766/callback").strip()
    if not client_id:
        raise YotoError("No Yoto client ID configured. Add it in Settings.")

    verifier, challenge = _pkce_pair()
    state = _b64url(secrets.token_bytes(16))
    requested = list(dict.fromkeys([*(yoto.get("scopes") or []), *DEFAULT_SCOPES]))
    scopes = " ".join(requested)
    _pending[state] = {
        "verifier": verifier,
        "redirect": redirect,
        "clientId": client_id,
        "scopes": requested,
        "created": time.time(),
    }
    # Expire anything older than 15 minutes.
    for key in [k for k, v in _pending.items() if time.time() - v["created"] > 900]:
        _pending.pop(key, None)

    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": scopes,
            "audience": AUDIENCE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return {"url": f"{AUTH_HOST}/authorize?{query}", "state": state, "redirect": redirect}


def exchange_code(code: str, state: str) -> dict:
    entry = _pending.pop(state, None)
    if not entry:
        raise YotoError("That sign-in link expired or was already used. Press Connect again.")
    payload = {
        "grant_type": "authorization_code",
        "client_id": entry["clientId"],
        "code": code,
        "code_verifier": entry["verifier"],
        "redirect_uri": entry["redirect"],
    }
    response = requests.post(f"{AUTH_HOST}/oauth/token", json=payload, timeout=30)
    if response.status_code >= 400:
        raise YotoError(f"Yoto rejected the sign-in ({response.status_code}): {response.text[:300]}")
    # Remember what this token was allowed to do. Refreshing keeps the same
    # grant, and the library screen uses this to tell whether editing is on.
    config.save({"yoto": {"scopes": entry.get("scopes") or DEFAULT_SCOPES}})
    return _store_tokens(response.json(), new_session=True)


def _store_tokens(data: dict, new_session: bool = False) -> dict:
    expires_in = int(data.get("expires_in") or 3600)
    patch = {
        "accessToken": data.get("access_token") or "",
        "refreshToken": data.get("refresh_token") or config.get("yoto", "refreshToken", default=""),
        "expiresAt": int(time.time()) + expires_in - 60,
    }
    # Only a completed sign-in gets a new stamp. Silent token refreshes keep
    # it, so an open Connect/Reconnect poll does not mistake a refresh for the
    # user finishing the browser round trip.
    if new_session or not config.get("yoto", "connectedAt", default=0):
        patch["connectedAt"] = int(time.time() * 1000)
    config.save({"yoto": patch})
    return {"connected": True, "expiresAt": patch["expiresAt"],
            "connectedAt": config.get("yoto", "connectedAt", default=0)}


def disconnect() -> None:
    config.save({"yoto": {"accessToken": "", "refreshToken": "", "expiresAt": 0,
                          "connectedAt": 0}})


# --------------------------------------------------------------------------
# client
# --------------------------------------------------------------------------

class YotoClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "MichaelYotoMaker/0.1",
            }
        )

    # -- tokens ---------------------------------------------------------
    def _refresh(self) -> str:
        refresh_token = config.get("yoto", "refreshToken", default="")
        if not refresh_token:
            raise NotConnected("Yoto is not connected yet.")
        payload = {
            "grant_type": "refresh_token",
            "client_id": config.get("yoto", "clientId", default=""),
            "refresh_token": refresh_token,
        }
        response = requests.post(f"{AUTH_HOST}/oauth/token", json=payload, timeout=30)
        if response.status_code >= 400:
            raise NotConnected(
                "Yoto sign-in expired. Press Connect Yoto to sign in again "
                f"({response.status_code})."
            )
        _store_tokens(response.json())
        return config.get("yoto", "accessToken", default="")

    def token(self) -> str:
        access = config.get("yoto", "accessToken", default="")
        expires = int(config.get("yoto", "expiresAt", default=0) or 0)
        if not access or time.time() >= expires:
            access = self._refresh()
        return access

    # -- low level ------------------------------------------------------
    def call(self, method: str, path: str, **kwargs) -> dict:
        url = path if path.startswith("http") else API_HOST + path
        headers = dict(kwargs.pop("headers", {}) or {})
        auth_retried = False
        network_left = 4
        while True:
            headers["Authorization"] = f"Bearer {self.token()}"
            try:
                response = self.session.request(method, url, headers=headers,
                                                timeout=120, **kwargs)
            except requests.RequestException as exc:
                # Uploads are many tiny sequential calls; a single reset TLS
                # connection should not abort a 100-chapter card.
                if network_left <= 1:
                    raise YotoError(f"{method} {path} failed: {exc}") from exc
                network_left -= 1
                time.sleep(1.5 * (5 - network_left))
                continue
            if response.status_code == 401 and not auth_retried:
                auth_retried = True
                self._refresh()
                continue
            if response.status_code == 429 and network_left > 1:
                network_left -= 1
                try:
                    wait = float(response.headers.get("Retry-After") or 0)
                except (TypeError, ValueError):
                    wait = 0.0
                time.sleep(max(wait, 1.5 * (5 - network_left)))
                continue
            if response.status_code >= 400:
                raise YotoError(
                    f"{method} {path} failed ({response.status_code}): {response.text[:400]}"
                )
            if not response.content:
                return {}
            try:
                return response.json()
            except ValueError:
                return {}

    # -- the upload flow -----------------------------------------------
    def upload_track(self, path: str | Path, on_progress=None, should_stop=None) -> dict:
        """Steps 1-3: reserve, PUT the bytes, poll until transcoded."""
        path = Path(path)
        info = self.call("GET", "/media/transcode/audio/uploadUrl")
        upload = info.get("upload") or {}
        upload_url = upload.get("uploadUrl")
        upload_id = upload.get("uploadId")
        if not upload_url or not upload_id:
            raise YotoError(f"Unexpected uploadUrl response: {json.dumps(info)[:300]}")

        mime = "audio/mp4" if path.suffix.lower() in (".m4a", ".m4b", ".aac") else "audio/mpeg"
        total = path.stat().st_size
        put = None
        for put_attempt in range(4):
            try:
                with path.open("rb") as handle:
                    put = requests.put(
                        upload_url,
                        data=handle,
                        headers={
                            "Content-Type": mime,
                            "Content-Length": str(total),
                        },
                        timeout=300,
                    )
            except requests.RequestException as exc:
                if put_attempt == 3:
                    raise YotoError(f"Upload of {path.name} failed: {exc}") from exc
                time.sleep(1.5 * (put_attempt + 1))
                continue
            if put.status_code < 400:
                break
            if put.status_code >= 500 and put_attempt < 3:
                time.sleep(1.5 * (put_attempt + 1))
                continue
            raise YotoError(f"Upload of {path.name} failed ({put.status_code}): {put.text[:300]}")
        if put is None or put.status_code >= 400:
            raise YotoError(f"Upload of {path.name} failed")
        if on_progress:
            on_progress(1.0)

        deadline = time.time() + 1800
        while time.time() < deadline:
            if should_stop and should_stop():
                raise YotoError("Cancelled")
            result = self.call("GET", f"/media/upload/{upload_id}/transcoded?loudnorm=false")
            # The API nests everything under "transcode". Reading the sha off
            # the top level silently polled for the full 15 minutes on a track
            # Yoto had already finished.
            transcode = result.get("transcode") or result
            sha = transcode.get("transcodedSha256")
            if sha:
                audio = transcode.get("transcodedInfo") or {}
                return {
                    "sha": sha,
                    "uploadId": upload_id,
                    "duration": audio.get("duration") or 0,
                    "fileSize": audio.get("fileSize") or total,
                    # Yoto reports "mono"/"stereo" here and wants that string
                    # back in the track payload; do not coerce it to an int.
                    "channels": audio.get("channels") or "mono",
                    "format": audio.get("format") or "opus",
                }
            time.sleep(0.5)
        raise YotoError(f"Yoto did not finish transcoding {path.name} within 30 minutes.")

    def create_content(self, payload: dict) -> dict:
        return self.call("POST", "/content", json=payload)

    def find_card_id(self, title: str) -> str:
        """Return the five-character card id for a library card by title.

        POST /content wants that short id to update a card in place; the
        twenty-six character contentId is rejected. /content/mine is the only
        endpoint the app's scope can read, and it lists cards by title.
        """
        wanted = (title or "").strip()
        if not wanted:
            return ""
        result = self.call("GET", "/content/mine")
        for item in result.get("cards") or []:
            if (item.get("title") or "").strip() == wanted and item.get("cardId"):
                return item["cardId"]
        return ""

    # -- display icons --------------------------------------------------
    def upload_icon(self, path: str | Path, name: str = "") -> str:
        """Upload a 16x16 PNG file and return its Yoto mediaId."""
        path = Path(path)
        return self.upload_icon_bytes(path.read_bytes(), name=name or path.stem)

    def upload_icon_bytes(self, data: bytes, name: str = "icon") -> str:
        """Upload a 16x16 PNG body and return its Yoto mediaId.

        `autoConvert=false` because the pixel studio already produced exactly
        16x16 RGBA; letting Yoto resample it would blur hand-drawn pixels.
        """
        sha = hashlib.sha256(data).hexdigest()
        with _icon_lock:
            cached = _icon_cache().get(sha)
        if cached:
            return cached

        url = f"{API_HOST}/media/displayIcons/user/me/upload"
        params = {"autoConvert": "false", "filename": (name or "icon")[:80]}
        response = None
        for attempt in range(2):
            # Raw body, not multipart: the icon endpoint rejects a form and
            # wants the PNG itself with an image content type.
            response = self.session.post(
                url,
                params=params,
                data=data,
                headers={
                    "Authorization": f"Bearer {self.token()}",
                    "Content-Type": "image/png",
                },
                timeout=60,
            )
            if response.status_code == 401 and attempt == 0:
                self._refresh()
                continue
            break
        if response is None or response.status_code >= 400:
            detail = response.text[:400] if response is not None else "no response"
            raise YotoError(f"Icon upload failed ({detail})")
        try:
            body = response.json()
        except ValueError:
            body = {}
        media_id = ((body.get("displayIcon") or {}).get("mediaId")
                    or body.get("mediaId"))
        if not media_id:
            raise YotoError(f"Yoto did not return an icon id: {json.dumps(body)[:300]}")
        with _icon_lock:
            cache = _icon_cache()
            cache[sha] = media_id
            _icon_cache_save(cache)
        return media_id

    # -- card artwork ----------------------------------------------------
    def upload_cover(self, path: str | Path, cover_type: str = "myo") -> str:
        """Upload the printable cover as card artwork; returns its mediaUrl."""
        path = Path(path)
        return self.upload_cover_bytes(
            path.read_bytes(), name=path.stem, cover_type=cover_type,
            mime="image/png" if path.suffix.lower() == ".png" else "image/jpeg",
        )

    def upload_cover_bytes(self, data: bytes, name: str = "cover",
                           cover_type: str = "myo",
                           mime: str = "image/jpeg") -> str:
        """Upload cover bytes. Used by publish and by the library's cover editor.

        The 16x16 icon is all the playback screen can show, but newer players
        and the Yoto app can show this larger artwork when browsing a card.
        Best-effort in publish: the caller keeps going if this fails.
        """
        sha = hashlib.sha256(data).hexdigest()
        with _cover_lock:
            cached = _cover_cache().get(sha)
        if cached:
            return cached

        url = f"{API_HOST}/media/coverImage/user/me/upload"
        params = {
            "autoconvert": "true",
            "coverType": cover_type,
            "filename": (name or "cover")[:80],
        }
        response = None
        for attempt in range(2):
            response = self.session.post(
                url,
                params=params,
                data=data,
                headers={
                    "Authorization": f"Bearer {self.token()}",
                    "Content-Type": mime,
                },
                timeout=120,
            )
            if response.status_code == 401 and attempt == 0:
                self._refresh()
                continue
            break
        if response is None or response.status_code >= 400:
            detail = response.text[:400] if response is not None else "no response"
            raise YotoError(f"Cover upload failed ({detail})")
        try:
            body = response.json()
        except ValueError:
            body = {}
        media_url = ((body.get("coverImage") or {}).get("mediaUrl")
                     or body.get("mediaUrl"))
        if not media_url:
            raise YotoError(f"Yoto did not return a cover URL: {json.dumps(body)[:300]}")
        with _cover_lock:
            cache = _cover_cache()
            cache[sha] = media_url
            _write_cache(_COVER_CACHE_PATH, cache)
        return media_url


def build_content_payload(title: str, cards: list[dict], manifest: dict,
                          cover_sha: str = "", cover_url: str = "") -> dict:
    """Turn prepared tracks into the /content body.

    One card == one chapter group. Within a card, every track is its own
    chapter entry, which is what shows up as a numbered button on the player.

    Chapter and track keys are positional IDs, so they must also sort in
    playback order.  Yoto's own clients use zero-padded IDs ("01", "02", ...);
    unpadded IDs such as "ch-1-10" sort between "ch-1-1" and "ch-1-2" and can
    make a player/app that orders by key play a long card out of order.
    """
    chapters = []
    total_size = 0
    for card in cards:
        card_tracks = card.get("tracks", [])
        for track in card_tracks:
            number = int(track.get("number") or 1)
            chapter_key = positional_key("ch", card.get("index", 1), number,
                                         len(card_tracks))
            track_key = positional_key("tr", card.get("index", 1), number,
                                       len(card_tracks))
            # A 16x16 pixel icon is what the player's screen shows while this
            # chapter plays. Tracks inherit the chapter icon, but sending it on
            # both is what the schema asks for and costs nothing.
            display = None
            if track.get("iconMediaId"):
                display = {"icon16x16": f"yoto:#{track['iconMediaId']}"}
            chapter = {
                "key": chapter_key,
                "title": track.get("title") or f"Chapter {number}",
                "overlayLabel": str(number),
                "tracks": [
                    {
                        "key": track_key,
                        "title": track.get("title") or f"Chapter {number}",
                        "trackUrl": f"yoto:#{track['sha']}",
                        "duration": int(round(track.get("duration") or 0)),
                        # A linked card already on Yoto has the transcoded
                        # size; the prepared MP3 is much bigger and would make
                        # the library display a lie after an update.
                        "fileSize": int(round(track.get("yotoFileSize")
                                              or track.get("size") or 0)),
                        "channels": track.get("channels") or "mono",
                        "format": track.get("format") or "opus",
                        "type": "audio",
                        "overlayLabel": str(number),
                        **({"display": display} if display else {}),
                    }
                ],
            }
            if display:
                chapter["display"] = display
            total_size += int(round(track.get("yotoFileSize")
                                    or track.get("size") or 0))
            chapters.append(chapter)
    size = total_size or int(round(manifest.get("size") or 0))
    metadata = {
        "media": {
            "duration": int(round(manifest.get("duration") or 0)),
            "fileSize": size,
            "readableFileSize": f"{round(size / (1024 * 1024))} MB",
        }
    }
    author = str(manifest.get("author") or "").strip()
    if author:
        # The Yoto app reads authors from metadata; without this a card made
        # here had no author even though the job knew one.
        metadata["authors"] = [author[:160]]
    if cover_url:
        # Larger artwork for the Yoto app and newer players. The playback icon
        # is still the 16x16 display icon above.
        metadata["cover"] = {"imageL": cover_url}
    payload = {
        "title": title,
        "content": {"chapters": chapters},
        "metadata": metadata,
    }
    return payload


def positional_key(prefix: str, card_index, number: int, total: int) -> str:
    """Return a Yoto chapter/track key whose lexical order is playback order.

    Yoto caps a card at 100 tracks.  Two digits cover up to 99 entries; a
    100-entry card gets three digits so 100 still sorts after 99.
    """
    width = max(2, len(str(max(1, int(total)))))
    return f"{prefix}-{int(card_index)}-{int(number):0{width}d}"
