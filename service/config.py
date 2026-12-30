"""Local configuration.

Secrets live in %USERPROFILE%\\.yoto-maker\\config.json, outside the repo, so
the publish script (robocopy /PURGE) can never copy them into Program Files.
The file is ACL-restricted to the current Windows user on first write.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from . import appinfo

APP_DIR = appinfo.data_dir()
CONFIG_PATH = APP_DIR / "config.json"

_lock = threading.RLock()

DEFAULTS = {
    "deepseek": {"apiKey": "", "enabled": True},
    "yoto": {
        "email": "",
        "clientId": "",
        "callbackUrl": "http://localhost:8766/callback",
        "clientType": "public",
        # user:content:view is what lets the Yoto Library screen read a card's
        # chapters and cover; manage alone can create but not inspect them.
        "scopes": ["user:content:manage", "user:content:view",
                   "user:icons:manage", "offline_access"],
        # Written by the OAuth flow, never typed by hand.
        "accessToken": "",
        "refreshToken": "",
        "expiresAt": 0,
        # Changes on every completed Connect/Reconnect so the browser can tell
        # a fresh sign-in from an old session while it waits for the callback.
        "connectedAt": 0,
    },
    "library": {
        # Each source: {slug, name, ils, cardNumber, pin}. Older configs with
        # one slug/card and `extraSlugs` are migrated by library_sources().
        "sources": [],
        # Where "Download MP3" saves Libby audiobooks. Empty = Desktop.
        "mp3Folder": "",
        # Written by libby.link_card(), never typed by hand.
        "identity": "",
    },
    "archive": {"contactEmail": ""},
    # YouTube account. The email/password identify the user and stay in this
    # file only (outside the repo, ACL-locked); they are never echoed to the
    # browser. Google refuses password sign-in from yt-dlp, so private or
    # age-restricted videos authenticate through a cookies.txt export
    # (cookiesFile) or a browser profile (cookiesFromBrowser) instead.
    "youtube": {
        "email": "",
        "password": "",
        "passwordAlt": "",
        "enabled": True,
        "cookiesFromBrowser": "",
        "cookiesProfile": "",
        "cookiesFile": "",
    },
    # Debrid + torrent-site accounts.
    # Keys live here and nowhere else; the browser only ever sees
    # "configured" booleans.
    "torbox": {"apiKey": "", "enabled": True},
    "premiumize": {"apiKey": "", "enabled": True},
    "debrid": {"providerOrder": ["torbox", "premiumize"]},
    "abb": {"username": "", "password": "", "domain": "", "enabled": True},
    "mam": {"username": "", "password": "", "pin": "", "enabled": True},
    # Epic! kids' library (subscription): audiobooks and read-to-me books.
    # The login is required for search and for every download; deviceId is
    # the stable per-install id Epic's own site keeps in localStorage.
    "epic": {"email": "", "password": "", "deviceId": "", "enabled": True},
    # Spotify catalogue search uses the official Client Credentials flow.
    # The secret stays server-side; no Spotify user password is ever stored.
    "spotify": {
        "clientId": "",
        "clientSecret": "",
        "market": "US",
        "enabled": True,
    },
    # Stremio film/TV catalogs. Addon URLs may embed the user's own
    # debrid keys, so they live here only and are never sent to the
    # browser. Empty = use the installed Stremio profile's addons.
    "stremio": {"enabled": True, "addons": []},
    # Android/phone access. The key is generated on the PC and required for
    # every non-loopback request; loopback (the PC itself) is never gated.
    "phone": {"accessKey": ""},
    "options": {
        "mp3Bitrate": "128k",
        "loudnorm": True,
        "loudnormTarget": -16.0,
        "keepRaw": True,
        "coverOverride": "",
        # Empty = the shared default (%USERPROFILE%\.yoto-maker\jobs).
        "jobsRoot": "",
        # Set by POST /api/jobs/root when the user asks to move the existing
        # jobs; consumed by the next launch, never while workers run.
        "jobsRootMoveFrom": "",
    },
    # Opt-in diagnostics. Reports are always redacted; see service/diagnostics.py.
    "coverupgrade": {
        "provider": "auto",
        "geminiApiKey": "",
        "geminiModel": "gemini-3.1-flash-image",
        "typography": "auto",
        "candidates": 1,
        "imageSize": "2K",
    },
    "diagnostics": {
        "enabled": False,
        "relayUrl": "",
        "installId": "",
        "lastSent": 0.0,
        "lastError": "",
    },
}


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _restrict(path: Path) -> None:
    """Best-effort ACL lock-down: current user only, no inheritance."""
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return
    user = os.environ.get("USERNAME") or ""
    if not user:
        return
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


_cache: dict | None = None
_cache_stamp: float = -1.0


def _stamp() -> float:
    try:
        return CONFIG_PATH.stat().st_mtime
    except OSError:
        return -1.0


_LIBRARY_LEGACY_KEYS = ("system", "slug", "cardNumber", "pin", "ils",
                        "extraSlugs")
_LIBBY_URL = re.compile(r"(?:https?://)?([a-z0-9-]+)\.overdrive\.com", re.I)
_LIBBY_PATH = re.compile(r"libbyapp\.com/library/([a-z0-9-]+)", re.I)


def _library_slug(value) -> str:
    raw = str(value or "").strip()
    match = _LIBBY_URL.search(raw)
    if match:
        return match.group(1).lower()
    match = _LIBBY_PATH.search(raw)
    if match:
        return match.group(1).lower()
    if raw.lower().startswith(("http://", "https://")):
        return ""
    return raw.lower()


def _clean_library_source(item, *, shared_card: str = "",
                          shared_pin: str = "") -> dict | None:
    if not isinstance(item, dict):
        return None
    slug = _library_slug(item.get("slug") or item.get("key") or item.get("id"))
    if not slug:
        return None
    return {
        "slug": slug,
        "name": str(item.get("name") or item.get("system") or "").strip(),
        "ils": str(item.get("ils") or item.get("ilsName") or "").strip(),
        "cardNumber": str(item.get("cardNumber") or shared_card or "").strip(),
        "pin": str(item.get("pin") or shared_pin or ""),
    }


def library_sources(cfg: dict | None = None) -> list[dict]:
    """Return normalized Libby sources, migrating the old single-card shape."""
    cfg = cfg if isinstance(cfg, dict) else load()
    lib = cfg.get("library") or {}
    if not isinstance(lib, dict):
        return []
    raw_items: list = []
    shared_card = ""
    shared_pin = ""
    has_legacy = any(lib.get(key) for key in _LIBRARY_LEGACY_KEYS)
    if isinstance(lib.get("sources"), list) and (lib["sources"] or not has_legacy):
        raw_items = list(lib["sources"])
    else:
        shared_card = str(lib.get("cardNumber") or "").strip()
        shared_pin = str(lib.get("pin") or "")
        primary = _library_slug(lib.get("slug"))
        if primary:
            raw_items.append({
                "slug": primary,
                "name": lib.get("system") or "",
                "ils": lib.get("ils") or "",
                "cardNumber": shared_card,
                "pin": shared_pin,
            })
        extra = lib.get("extraSlugs")
        if isinstance(extra, str):
            extra = [part for part in re.split(r"[\s,]+", extra) if part]
        if isinstance(extra, (list, tuple)):
            for value in extra:
                if isinstance(value, dict):
                    slug = _library_slug(value.get("slug") or value.get("key"))
                    ils = str(value.get("ils") or "").strip()
                    name = str(value.get("name") or "").strip()
                else:
                    text = str(value or "").strip()
                    if not text:
                        continue
                    if text.lower().startswith(("http://", "https://")):
                        slug, ils = _library_slug(text), ""
                    else:
                        raw_slug, _, maybe_ils = text.partition(":")
                        slug, ils = _library_slug(raw_slug), maybe_ils.strip()
                    name = ""
                if not slug:
                    continue
                raw_items.append({
                    "slug": slug, "name": name, "ils": ils,
                    "cardNumber": shared_card, "pin": shared_pin,
                })
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = _clean_library_source(item, shared_card=shared_card,
                                        shared_pin=shared_pin)
        if not cleaned or cleaned["slug"] in seen:
            continue
        seen.add(cleaned["slug"])
        out.append(cleaned)
    return out


def save_library_sources(sources: list[dict]) -> dict:
    """Persist the source list and drop obsolete single-card fields."""
    global _cache, _cache_stamp
    cleaned: list[dict] = []
    seen: set[str] = set()
    for item in sources or []:
        source = _clean_library_source(item)
        if not source or source["slug"] in seen:
            continue
        seen.add(source["slug"])
        cleaned.append(source)
    with _lock:
        current = load()
        lib = current.setdefault("library", {})
        for key in _LIBRARY_LEGACY_KEYS:
            lib.pop(key, None)
        lib["sources"] = cleaned
        _atomic_write(CONFIG_PATH, current)
        _cache = current
        _cache_stamp = _stamp()
        _restrict(CONFIG_PATH)
        return copy.deepcopy(current)


def load() -> dict:
    """Return the merged config. Missing keys fall back to DEFAULTS."""
    global _cache, _cache_stamp
    stamp = _stamp()
    with _lock:
        if _cache is not None and stamp == _cache_stamp:
            return copy.deepcopy(_cache)
        raw = {}
        if CONFIG_PATH.exists():
            try:
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception as exc:  # corrupt file must not brick the app
                print(f"[config] ignoring unreadable config: {exc}", file=sys.stderr)
                raw = {}
        _cache = _deep_merge(DEFAULTS, raw)
        _cache_stamp = stamp
        return copy.deepcopy(_cache)


def save(patch: dict) -> dict:
    """Merge `patch` into the stored config and persist it."""
    global _cache, _cache_stamp
    with _lock:
        current = load()
        merged = _deep_merge(current, patch)
        _atomic_write(CONFIG_PATH, merged)
        _cache = merged
        _cache_stamp = _stamp()
        _restrict(CONFIG_PATH)
        return copy.deepcopy(merged)


def get(*path, default=None):
    node = load()
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def jobs_root() -> Path:
    """Where job folders live.

    Empty setting = the shared portable default, which keeps the source copy
    and the installed copy on one library. A custom path is honoured as-is
    (the HTTP layer refuses unsafe ones before saving).
    """
    raw = str((load().get("options") or {}).get("jobsRoot") or "").strip()
    if not raw:
        return APP_DIR / "jobs"
    try:
        return Path(raw).expanduser()
    except (OSError, ValueError):
        return APP_DIR / "jobs"


def mp3_folder() -> str:
    """Where Libby MP3 downloads are saved. Empty setting = Desktop."""
    raw = str((load().get("library") or {}).get("mp3Folder") or "").strip()
    if raw:
        return str(Path(raw).expanduser())
    desktop = Path.home() / "Desktop"
    return str(desktop if desktop.is_dir() else (Path.home() / "Downloads"))


def public_view() -> dict:
    """What the UI is allowed to see. Keys are reduced to a boolean."""
    cfg = load()
    yoto = cfg["yoto"]
    lib = cfg.get("library") or {}
    lib_sources = library_sources(cfg)
    public_sources = [{
        "slug": source["slug"],
        "name": source.get("name", ""),
        "ils": source.get("ils", ""),
        "hasCard": bool(source.get("cardNumber")),
        "hasPin": bool(source.get("pin")),
    } for source in lib_sources]
    primary = lib_sources[0] if lib_sources else {}
    hoopla_status = appinfo.library_profile_status()
    return {
        "configPath": str(CONFIG_PATH),
        "deepseek": {"configured": bool(cfg["deepseek"].get("apiKey")), "enabled": bool(cfg["deepseek"].get("enabled", True))},
        "yoto": {
            "configured": bool(yoto.get("clientId")),
            "connected": bool(yoto.get("refreshToken")),
            "connectedAt": int(yoto.get("connectedAt") or 0),
            "email": yoto.get("email", ""),
            "clientId": yoto.get("clientId", ""),
            "callbackUrl": yoto.get("callbackUrl", ""),
            # A token approved before this scope existed can still publish but
            # cannot read a card back, so the library screen can only view.
            "canEdit": "user:content:view" in (yoto.get("scopes") or []),
        },
        "library": {
            "sources": public_sources,
            # Compatibility fields for older UI builds/tests.
            "system": primary.get("name", ""),
            "slug": primary.get("slug", ""),
            "extraSlugs": [s["slug"] for s in lib_sources[1:]],
            "hasCard": any(s["hasCard"] for s in public_sources),
            "hasPin": any(s["hasPin"] for s in public_sources),
            "ils": primary.get("ils", ""),
            "mp3Folder": mp3_folder(),
            "connected": bool(lib.get("identity")),
        },
        "hoopla": {
            "configured": bool(hoopla_status.get("configured")),
            "enabled": True,
            "profileSaved": bool(hoopla_status.get("profileSaved")),
            "hasCookies": bool(hoopla_status.get("hasCookies")),
        },
        "archive": {"contactEmail": cfg["archive"].get("contactEmail", "")},
        "youtube": {
            "configured": bool(cfg["youtube"].get("email")),
            "email": cfg["youtube"].get("email", ""),
            "hasPassword": bool(cfg["youtube"].get("password")),
            "enabled": bool(cfg["youtube"].get("enabled", True)),
            "cookiesFromBrowser": cfg["youtube"].get("cookiesFromBrowser", ""),
            "cookiesProfile": cfg["youtube"].get("cookiesProfile", ""),
            "cookiesFile": cfg["youtube"].get("cookiesFile", ""),
            "hasCookies": bool(cfg["youtube"].get("cookiesFile")
                               or cfg["youtube"].get("cookiesFromBrowser")),
        },
        "torbox": {
            "configured": bool(cfg["torbox"].get("apiKey")),
            "enabled": bool(cfg["torbox"].get("enabled", True)),
        },
        "premiumize": {
            "configured": bool(cfg["premiumize"].get("apiKey")),
            "enabled": bool(cfg["premiumize"].get("enabled", True)),
        },
        "debrid": {
            "providerOrder": list(cfg["debrid"].get("providerOrder") or []),
            "configured": bool(cfg["torbox"].get("apiKey")
                               or cfg["premiumize"].get("apiKey")),
        },
        "abb": {
            "configured": bool(cfg["abb"].get("username")),
            "domain": cfg["abb"].get("domain", ""),
            "enabled": bool(cfg["abb"].get("enabled", True)),
        },
        "mam": {
            "configured": bool(cfg["mam"].get("username")),
            "enabled": bool(cfg["mam"].get("enabled", True)),
        },
        "epic": {
            "configured": bool(cfg["epic"].get("email")
                               and cfg["epic"].get("password")),
            "email": cfg["epic"].get("email", ""),
            "hasPassword": bool(cfg["epic"].get("password")),
            "enabled": bool(cfg["epic"].get("enabled", True)),
        },
        "spotify": {
            "configured": bool(cfg["spotify"].get("clientId")
                               and cfg["spotify"].get("clientSecret")),
            "clientId": cfg["spotify"].get("clientId", ""),
            "hasSecret": bool(cfg["spotify"].get("clientSecret")),
            "market": cfg["spotify"].get("market", "US"),
            "enabled": bool(cfg["spotify"].get("enabled", True)),
        },
        "stremio": {
            "enabled": bool(cfg["stremio"].get("enabled", True)),
            # URLs are credentials-bearing: count only, never the list.
            "addonCount": len(cfg["stremio"].get("addons") or []),
        },
        "options": copy.deepcopy(cfg.get("options", {})),
        "jobsRoot": str(jobs_root()),
        "diagnostics": _diagnostics_view(cfg),
    }


def _diagnostics_view(cfg: dict) -> dict:
    diag = cfg.get("diagnostics") or {}
    relay = appinfo.normalize_relay_url(
        os.environ.get("YOTO_REPORT_URL") or diag.get("relayUrl")
        or appinfo.DEFAULT_REPORT_RELAY_URL)
    return {
        "enabled": bool(diag.get("enabled", False)),
        "relayConfigured": bool(relay),
        "relayUrl": relay,
        "installId": str(diag.get("installId") or ""),
        "lastSent": float(diag.get("lastSent") or 0.0),
        "lastError": str(diag.get("lastError") or ""),
        "githubIssuesUrl": appinfo.GITHUB_ISSUES_URL,
    }
