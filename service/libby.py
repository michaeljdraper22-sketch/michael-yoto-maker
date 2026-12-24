"""Libby / OverDrive library loans: search, borrow, return, MP3 download.

The app stores the patron's library slug, card number and PIN in Settings
(the same fields that used to drive availability search). That is enough to:

* search the library's public OverDrive catalog (Thunder API, no sign-in),
* link a Libby chip identity with the card and sync loans / borrow / return,
* open the library website's own OverDrive Listen player with the card and
  pull the MP3 parts it streams,
* stitch those parts into one tagged MP3 on disk.

Stream-only OverDrive Listen loans are the norm now: Libby's own fulfillment
route only serves the Libby app. This module therefore uses the same public
library website player the audiobook player embeds, never Libby's gated
fulfill end-point.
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from . import config
from .search_utils import author_matches, normalize_search_field
from .util import parse_duration, safe_filename

log = logging.getLogger("libby")

BASE = "https://sentry.libbyapp.com"
THUNDER = "https://thunder.api.overdrive.com/v2"
LOCATE = "https://locate.libbyapp.com"
CLIENT_VERSION = "22.3.0"
# Libby's own Dewey UA (the edge is friendliest to it).
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) (Dewey; V22; iOS; "
      "6.3.0-160)")
UA_WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TAG_STRIP = re.compile(r"<[^>]+>")
_STATE_TTL = 12.0
_LOCK = threading.RLock()
_LOOKUP_TTL = 600.0
_LOOKUP_CACHE: dict[str, tuple[float, list[dict]]] = {}
_NAME_CACHE: dict[str, str] = {}
_SOURCE_ERRORS: dict[str, str] = {}


class LibbyError(RuntimeError):
    pass


class LibbyAuthError(LibbyError):
    """Libby did not accept the card/PIN or the session expired."""

    def __init__(self, message: str = "", result: str = ""):
        super().__init__(message)
        self.result = str(result or "")


class LibbyNeedsIls(LibbyError):
    """The library lists several login systems; the user must pick one."""

    def __init__(self, message: str, options: list[dict] | None = None):
        super().__init__(message)
        self.options = list(options or [])


class Cancelled(Exception):
    """Raised when a download is cancelled."""


# --------------------------------------------------------------------------
# config helpers
# --------------------------------------------------------------------------

def _settings() -> dict:
    return dict(config.get("library", default={}) or {})


def _sources() -> list[dict]:
    """Configured Libby sources, including legacy single-card configs."""
    return config.library_sources({"library": _settings()})


def _source_for(slug: str) -> dict | None:
    key = library_key(slug)
    if not key:
        return None
    for source in _sources():
        if source.get("slug") == key:
            return source
    return None


def _has_credentials() -> bool:
    return any(source.get("cardNumber") and source.get("pin")
               for source in _sources())


def library_key(text: str | None = None) -> str:
    """Parse a Libby key, OverDrive URL, or Libby URL into a library key."""
    if text is None:
        sources = _sources()
        raw = str(sources[0].get("slug") or "") if sources else ""
    else:
        raw = str(text).strip()
    match = re.search(r"(?:https?://)?([a-z0-9-]+)\.overdrive\.com", raw, re.I)
    if match:
        return match.group(1).lower()
    match = re.search(r"libbyapp\.com/library/([a-z0-9-]+)", raw, re.I)
    if match:
        return match.group(1).lower()
    return raw.lower()


def _slug_label(slug: str) -> str:
    key = library_key(slug)
    if not key:
        return ""
    source = _source_for(key) or {}
    return str(source.get("name") or _NAME_CACHE.get(key) or key)


def _resolve_name(slug: str) -> str:
    """Stored or cached library name; asks the directory once if needed."""
    key = library_key(slug)
    if not key:
        return ""
    source = _source_for(key) or {}
    stored = str(source.get("name") or "").strip()
    if stored:
        _NAME_CACHE[key] = stored
        return stored
    if key in _NAME_CACHE:
        return _NAME_CACHE[key]
    try:
        info = library_info(key, timeout=8)
        name = str(info.get("name") or "").strip()
        real = library_key(info.get("preferredKey") or info.get("id") or key)
        if name:
            _NAME_CACHE[key] = name
            if real:
                _NAME_CACHE[real] = name
            return name
    except Exception:  # noqa: BLE001 - display name is best-effort
        pass
    return key


def configured_slugs() -> list[str]:
    """All configured Libby libraries, in Settings order."""
    out: list[str] = []
    for source in _sources():
        key = source.get("slug") or ""
        if key and key not in out:
            out.append(key)
    return out


def mp3_folder() -> Path:
    return Path(config.mp3_folder())


def status(*, resolve_names: bool = False) -> dict:
    lib = _settings()
    identity = bool(str(lib.get("identity") or "").strip())
    sources = _sources()
    if resolve_names:
        missing = [source["slug"] for source in sources
                   if not source.get("name") and source["slug"] not in _NAME_CACHE]
        if missing:
            with ThreadPoolExecutor(max_workers=min(6, len(missing))) as pool:
                list(pool.map(_resolve_name, missing))
    rows: list[dict] = []
    for source in sources:
        slug = source["slug"]
        name = source.get("name") or _NAME_CACHE.get(slug) or slug
        has_card = bool(source.get("cardNumber"))
        has_pin = bool(source.get("pin"))
        error = _SOURCE_ERRORS.get(slug, "")
        rows.append({
            "slug": slug,
            "name": name,
            "ils": source.get("ils", ""),
            "hasCard": has_card,
            "hasPin": has_pin,
            "connected": bool(identity and has_card and has_pin and not error),
            "error": error,
        })
    primary = rows[0] if rows else {}
    return {
        "configured": any(row["hasCard"] and row["hasPin"] for row in rows),
        "connected": bool(identity and any(row["connected"] for row in rows)),
        "libraries": rows,
        "library": primary.get("slug", ""),
        "system": primary.get("name", ""),
        "ils": primary.get("ils", ""),
        "mp3Folder": str(mp3_folder()),
    }


def _http_json(url: str, *, params: dict | None = None,
               timeout: int = 15, retries: int = 1):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            res = requests.get(url, params=params, headers=headers,
                               timeout=timeout)
            if res.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            if res.status_code == 404:
                return None
            res.raise_for_status()
            return res.json()
        except (requests.RequestException, ValueError) as exc:
            last = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise LibbyError("The library directory could not be reached (%s)."
                     % _short(str(last or "network error"), 140))


def lookup_libraries(query: str, limit: int = 10) -> list[dict]:
    """Find Libby libraries by name, city, or postal code."""
    text = " ".join(str(query or "").split())
    if not text:
        return []
    limit = max(1, min(25, int(limit or 10)))
    cache_key = text.lower()
    now = time.time()
    cached = _LOOKUP_CACHE.get(cache_key)
    if cached and now - cached[0] < _LOOKUP_TTL:
        return [dict(item) for item in cached[1][:limit]]
    data: dict = {}
    attempts = [text]
    if "," in text:
        head = text.split(",", 1)[0].strip()
        if head and head.lower() != text.lower():
            attempts.append(head)
    for attempt in attempts:
        data = _http_json(
            LOCATE + "/autocomplete/"
            + urllib.parse.quote(attempt, safe="")) or {}
        if data.get("branches"):
            break
    systems: dict[str, dict] = {}
    order: list[str] = []
    for branch in data.get("branches") or []:
        city = str(branch.get("city") or "").strip()
        region = str(branch.get("regionCode") or branch.get("region") or "").strip()
        location = (", ".join(part for part in (city, region) if part)
                    or str(branch.get("postalCode") or "").strip())
        for system in branch.get("systems") or []:
            wid = system.get("websiteId")
            if wid is None or not str(wid).strip():
                continue
            key = str(wid)
            if key not in systems:
                systems[key] = {
                    "websiteId": wid,
                    "name": str(system.get("name") or "").strip(),
                    "locations": [],
                }
                order.append(key)
            if location and location not in systems[key]["locations"]:
                systems[key]["locations"].append(location)
    ids = order[:max(limit * 2, limit)]
    if not ids:
        return []
    libs = _http_json(
        THUNDER + "/libraries",
        params={"websiteIds": ",".join(ids), "perPage": len(ids)}) or {}
    by_id: dict[str, dict] = {}
    for item in libs.get("items") or []:
        wid = str(item.get("websiteId") or "")
        slug = library_key(item.get("preferredKey") or item.get("id") or "")
        if not slug:
            continue
        meta = systems.get(wid) or {}
        by_id[wid] = {
            "slug": slug,
            "name": str(item.get("name") or meta.get("name") or slug),
            "websiteId": item.get("websiteId"),
            "locations": list(meta.get("locations") or [])[:6],
        }
    out = [by_id[key] for key in order if key in by_id]
    needle = text.lower()
    out.sort(key=lambda item: 0 if needle in (
        (item["name"] + " " + " ".join(item["locations"])).lower()) else 1)
    out = out[:limit]
    _LOOKUP_CACHE[cache_key] = (now, out)
    return [dict(item) for item in out]


def resolve_library(text: str) -> dict:
    """Resolve a pasted Libby/OverDrive link or raw library key."""
    raw = str(text or "").strip()
    if not raw:
        raise LibbyError("Enter a library name, city, ZIP, or Libby link.")
    slug = library_key(raw)
    is_link = bool(re.search(r"(overdrive\.com|libbyapp\.com)", raw, re.I))
    if not slug or (not is_link and not re.fullmatch(r"[a-z0-9-]+", raw.lower())):
        raise LibbyError("That does not look like a library key or Libby link.")
    info = library_info(slug)
    real = library_key(info.get("preferredKey") or info.get("id") or slug)
    name = str(info.get("name") or real).strip()
    if real:
        _NAME_CACHE[real] = name
    return {
        "slug": real,
        "name": name,
        "websiteId": info.get("websiteId"),
        "locations": [],
    }


def _clean_text(value) -> str:
    if value is None:
        return ""
    text = _TAG_STRIP.sub(" ", str(value))
    return re.sub(r"\s+", " ", text).strip()


def _natural_key(text: str):
    return [int(p) if p.isdigit() else p.lower()
            for p in re.split(r"(\d+)", str(text or ""))]


def _short(text, limit=180) -> str:
    flat = " ".join(str(text or "").split())
    return flat[:limit] + ("\u2026" if len(flat) > limit else "")


# --------------------------------------------------------------------------
# auth + gateway
# --------------------------------------------------------------------------

def _pick_form(forms: list, ils: str = "", name: str = ""):
    usable = [f for f in forms or []
              if str(f.get("ilsName") or "")
              and not str(f.get("ilsName")).startswith("_")]
    if not usable:
        return None
    want = str(ils or "").strip().lower()
    if want:
        for form in usable:
            if str(form.get("ilsName") or "").lower() == want:
                return form
    want_name = str(name or "").strip().lower()
    if want_name:
        for form in usable:
            if want_name in str(form.get("displayName") or "").lower():
                return form
    if len(usable) == 1:
        return usable[0]
    return None


def library_info(key: str | None = None, *, timeout: int = 30) -> dict:
    slug = library_key(key)
    if not slug:
        raise LibbyError("Set the Libby library slug in Settings first.")
    res = requests.get(
        THUNDER + "/libraries/" + urllib.parse.quote(slug), timeout=timeout,
        headers={"User-Agent": UA, "Accept": "application/json"})
    if res.status_code == 404:
        raise LibbyError(
            "No OverDrive library with the key %r. Search for your library "
            "by name or city, or paste its Libby link." % slug)
    res.raise_for_status()
    return res.json()


def _parse_auth_error(res: requests.Response) -> tuple[str, str]:
    result = ""
    detail = ""
    try:
        body = res.json() or {}
        result = str(body.get("result") or "")
        upstream = body.get("upstream") or {}
        detail = str(upstream.get("userExplanation")
                     or upstream.get("errorMessage") or "")
        if not detail and body.get("notice"):
            detail = str(body.get("notice"))
    except Exception:  # noqa: BLE001
        pass
    return result, detail


def _mint_chip() -> str:
    res = requests.post(
        BASE + "/chip", params={"client": "dewey"},
        headers={"User-Agent": UA, "Accept": "application/json"}, timeout=30)
    if res.status_code >= 400:
        raise LibbyError("Libby link failed (HTTP %d)." % res.status_code)
    try:
        identity = str((res.json() or {}).get("identity") or "")
    except ValueError:
        identity = ""
    if not identity:
        raise LibbyError("Libby did not issue a device identity.")
    return identity


def _fetch_forms(website_id) -> list:
    res = requests.get(
        BASE + "/auth/forms/%s" % website_id,
        headers={"User-Agent": UA, "Accept": "application/json"}, timeout=30)
    if res.status_code >= 400:
        raise LibbyError("Libby could not load the card sign-in form.")
    return (res.json() or {}).get("forms") or []


def _form_options(forms: list) -> list[dict]:
    out = []
    for form in forms or []:
        ils = str(form.get("ilsName") or "").strip()
        if not ils or ils.startswith("_"):
            continue
        out.append({
            "ils": ils,
            "displayName": str(form.get("displayName") or ils).strip(),
            "type": str(form.get("type") or "").strip(),
        })
    return out


def _pick_library_form(info: dict, forms: list, *, ils: str = ""):
    name = str(info.get("name") or "")
    want = str(ils or "").strip()
    if want:
        form = _pick_form(forms, ils=want, name=name)
        if form:
            return form
    return _pick_form(forms, ils="", name=name)


def _link_library_to_chip(slug: str, identity: str, *, card: str, pin: str,
                          ils: str = "", info: dict | None = None,
                          forms: list | None = None) -> tuple[dict, dict]:
    """Link one library card to an existing Libby chip identity."""
    slug = library_key(slug)
    card = str(card or "").strip()
    pin = str(pin or "")
    if not slug:
        raise LibbyAuthError("Choose a Libby library first.")
    if not card or not pin:
        raise LibbyAuthError(
            "Add that library's card number and PIN, then try again.")
    info = info or library_info(slug)
    website_id = info.get("websiteId")
    if not website_id:
        raise LibbyError("That library has no Libby website id.")
    if forms is None:
        forms = _fetch_forms(website_id)
    form = _pick_library_form(info, forms, ils=ils)
    if form is None:
        options = _form_options(forms)
        if options:
            raise LibbyNeedsIls(
                "%s lists several library systems. Choose the one your "
                "card belongs to." % (info.get("name") or slug),
                options)
        raise LibbyError(
            "Libby did not publish a card sign-in form for %s."
            % (info.get("name") or slug))
    headers = {"User-Agent": UA, "Accept": "application/json",
               "Authorization": "Bearer " + identity}
    linked = requests.post(
        BASE + "/auth/link/%s" % website_id,
        json={"ils": form.get("ilsName"), "username": card, "password": pin},
        headers=headers, timeout=40)
    if linked.status_code in (400, 401, 403):
        result, detail = _parse_auth_error(linked)
        raise LibbyAuthError(
            "Libby rejected the card/PIN at %s%s"
            % (info.get("name") or slug,
               (": " + _short(detail)) if detail else
               ((" (%s)" % result) if result else "")), result=result)
    if linked.status_code >= 400:
        raise LibbyError("Libby card sign-in failed (HTTP %d)."
                         % linked.status_code)
    return info, form


_LINK_TRIED: set[str] = set()


def _primary_source() -> dict | None:
    sources = _sources()
    if not sources:
        return None
    for source in sources:
        if source.get("cardNumber") and source.get("pin"):
            return source
    return sources[0]


def _update_source_meta(slug: str, *, name: str = "", ils: str = "") -> None:
    key = library_key(slug)
    if not key or not (name or ils):
        return
    changed = False
    sources = _sources()
    for source in sources:
        if source["slug"] != key:
            continue
        if name and source.get("name") != name:
            source["name"] = name
            changed = True
        if ils and source.get("ils") != ils:
            source["ils"] = ils
            changed = True
    if changed:
        config.save_library_sources(sources)


def link_card(force: bool = False, slug: str | None = None) -> str:
    """Sign a stored card/PIN in with Libby and save the chip identity."""
    target = _source_for(slug) if slug else _primary_source()
    if not target:
        raise LibbyAuthError("Add a Libby library in Settings first.")
    card = str(target.get("cardNumber") or "").strip()
    pin = str(target.get("pin") or "")
    if not card or not pin:
        raise LibbyAuthError(
            "Add your library card number and PIN in Settings, then try again.")
    identity = str(_settings().get("identity") or "").strip()
    if force or not identity:
        identity = _mint_chip()
    info, form = _link_library_to_chip(
        target["slug"], identity, card=card, pin=pin,
        ils=str(target.get("ils") or ""))
    config.save({"library": {"identity": identity}})
    resolved = str(info.get("name") or target.get("name") or target["slug"])
    _update_source_meta(target["slug"], name=resolved,
                        ils=str(form.get("ilsName") or ""))
    _NAME_CACHE[target["slug"]] = resolved
    _SOURCE_ERRORS.pop(target["slug"], None)
    global _state, _state_at
    with _LOCK:
        _state = None
        _state_at = 0.0
    if force:
        _LINK_TRIED.clear()
        _SOURCE_ERRORS.clear()
    log.info("libby: card linked at %s", resolved)
    return resolved


def ensure_linked(force: bool = False) -> None:
    if force or not str(_settings().get("identity") or ""):
        link_card(force=force)


def _api(method: str, path: str, *, timeout: int = 30, **kwargs) -> requests.Response:
    identity = str(_settings().get("identity") or "")
    if not identity:
        raise LibbyAuthError("Libby is not linked.")
    headers = dict(kwargs.pop("headers", {}) or {})
    headers.setdefault("User-Agent", UA)
    headers.setdefault("Accept", "application/json")
    headers["Authorization"] = "Bearer " + identity
    url = BASE + "/" + path.lstrip("/")
    res = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
    if res.status_code in (401, 403):
        result, _detail = _parse_auth_error(res)
        raise LibbyAuthError(
            "Libby refused the request%s."
            % (" (%s)" % result if result else ""), result=result)
    if res.status_code >= 400:
        _result, detail = _parse_auth_error(res)
        raise LibbyError(
            "Libby API HTTP %d%s"
            % (res.status_code, (": " + _short(detail)) if detail else "."))
    return res


_state: dict | None = None
_state_at: float = 0.0


def invalidate() -> None:
    global _state, _state_at
    with _LOCK:
        _state = None
        _state_at = 0.0


def connect_source(slug: str, *, name: str = "", card_number: str = "",
                   pin: str = "", ils: str = "") -> dict:
    """Validate one library card with Libby, save it, and link the chip."""
    raw_slug = library_key(slug)
    if not raw_slug:
        raise LibbyError("Choose a library first.")
    existing = _source_for(raw_slug) or {}
    card = str(card_number or "").strip() or str(existing.get("cardNumber") or "")
    code = str(pin or "") or str(existing.get("pin") or "")
    want_ils = str(ils or "").strip() or str(existing.get("ils") or "")
    if not card or not code:
        raise LibbyAuthError(
            "Enter that library's card number and PIN, then try again.")
    info = library_info(raw_slug)
    real_slug = library_key(
        info.get("preferredKey") or info.get("id") or raw_slug)
    if not real_slug:
        raise LibbyError("That library has no Libby key.")
    real_name = str(info.get("name") or name or existing.get("name")
                    or real_slug).strip()
    website_id = info.get("websiteId")
    if not website_id:
        raise LibbyError("That library has no Libby website id.")
    forms = _fetch_forms(website_id)
    form = _pick_library_form(info, forms, ils=want_ils)
    if form is None:
        options = _form_options(forms)
        if options:
            raise LibbyNeedsIls(
                "%s lists several library systems. Choose the one your "
                "card belongs to." % real_name, options)
        raise LibbyError(
            "Libby did not publish a card sign-in form for %s." % real_name)
    identity = str(_settings().get("identity") or "").strip()
    if not identity:
        identity = _mint_chip()
    info, form = _link_library_to_chip(
        real_slug, identity, card=card, pin=code,
        ils=str(form.get("ilsName") or ""), info=info, forms=forms)
    source = {
        "slug": real_slug,
        "name": real_name,
        "ils": str(form.get("ilsName") or ""),
        "cardNumber": card,
        "pin": code,
    }
    sources = _sources()
    replaced = False
    for index, current in enumerate(sources):
        if current["slug"] == real_slug:
            sources[index] = source
            replaced = True
            break
    if not replaced:
        sources.append(source)
    config.save_library_sources(sources)
    config.save({"library": {"identity": identity}})
    _NAME_CACHE[real_slug] = real_name
    _SOURCE_ERRORS.pop(real_slug, None)
    _LINK_TRIED.discard(real_slug)
    invalidate()
    log.info("libby: card connected at %s", real_name)
    return {
        "ok": True,
        "source": {
            "slug": real_slug, "name": real_name,
            "ils": source["ils"], "hasCard": True, "hasPin": True,
        },
        "status": status(),
    }


def remove_source(slug: str) -> dict:
    key = library_key(slug)
    if not key:
        raise LibbyError("Missing library key.")
    sources = [source for source in _sources() if source["slug"] != key]
    config.save_library_sources(sources)
    _SOURCE_ERRORS.pop(key, None)
    _LINK_TRIED.discard(key)
    _NAME_CACHE.pop(key, None)
    invalidate()
    return {"ok": True, "removed": key, "status": status()}


def _sync_sources(data: dict) -> bool:
    """Link every configured source that is not on the chip yet.

    Each source uses its own card/PIN, so one rejected card only marks that
    library as needing attention; the others keep working.
    """
    identity = str(_settings().get("identity") or "").strip()
    if not identity:
        return False
    linked = {library_key(c.get("advantageKey") or "")
              for c in data.get("cards") or []}
    changed = False
    for source in _sources():
        slug = source.get("slug") or ""
        if not slug:
            continue
        if slug in linked:
            _SOURCE_ERRORS.pop(slug, None)
            continue
        if slug in _LINK_TRIED:
            continue
        if not source.get("cardNumber") or not source.get("pin"):
            _SOURCE_ERRORS[slug] = "Add this library's card number and PIN."
            continue
        _LINK_TRIED.add(slug)
        try:
            info, form = _link_library_to_chip(
                slug, identity, card=str(source.get("cardNumber") or ""),
                pin=str(source.get("pin") or ""),
                ils=str(source.get("ils") or ""))
            linked.add(slug)
            _SOURCE_ERRORS.pop(slug, None)
            changed = True
            resolved = str(info.get("name") or source.get("name") or slug)
            _NAME_CACHE[slug] = resolved
            _update_source_meta(slug, name=resolved,
                                ils=str(form.get("ilsName") or ""))
            log.info("libby: card linked at %s", resolved)
        except Exception as exc:  # noqa: BLE001 - search-only fallback
            _SOURCE_ERRORS[slug] = _short(str(exc), 240)
            log.info("libby: library %s not linked: %s", slug, exc)
    return changed


def sync(force: bool = False) -> dict:
    global _state, _state_at
    now = time.time()
    if not force:
        with _LOCK:
            if _state is not None and now - _state_at < _STATE_TTL:
                return _state
    ensure_linked()
    try:
        data = _api("GET", "/chip/sync").json()
    except LibbyAuthError:
        # An expired chip identity is invisible to the user when the card/PIN
        # is stored: re-link once and retry.
        invalidate()
        link_card(force=True)
        data = _api("GET", "/chip/sync").json()
    if _sync_sources(data):
        try:
            data = _api("GET", "/chip/sync").json()
        except LibbyError as exc:
            log.warning("libby: sync after linking libraries failed: %s", exc)
    with _LOCK:
        _state = data
        _state_at = time.time()
    return data


def cards() -> list[dict]:
    return list(sync().get("cards") or [])


def loans() -> list[dict]:
    return list(sync().get("loans") or [])


# --------------------------------------------------------------------------
# rows for the Discover panel
# --------------------------------------------------------------------------

def _cover_from(obj: dict) -> str:
    covers = obj.get("covers")
    if isinstance(covers, dict):
        for key in ("cover510Wide", "cover300Wide", "cover150Wide", "cover"):
            value = covers.get(key)
            if isinstance(value, dict):
                value = value.get("href") or value.get("url")
            if value:
                return str(value)
    for key in ("coverUrl", "cover"):
        value = obj.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _search_link(slug: str, query: str) -> str:
    quoted = urllib.parse.quote(str(query or "").strip(), safe="")
    if not quoted:
        return f"https://libbyapp.com/library/{slug}"
    return f"https://libbyapp.com/search/{slug}/search/query-{quoted}/page-1"


def _availability(media: dict) -> dict:
    return {
        "available": bool(media.get("isAvailable")),
        "owned": media.get("ownedCopies", 0),
        "availableCopies": media.get("availableCopies", 0),
        "holds": media.get("holdsCount", 0),
        "waitDays": media.get("estimatedWaitDays", 0),
        "holdable": bool(media.get("isHoldable")),
    }


def _loan_row(loan: dict, slug: str = "") -> dict:
    title_id = str(loan.get("id") or "")
    card_id = str(loan.get("cardId") or "")
    media_type = str((loan.get("type") or {}).get("id") or "")
    creators = loan.get("creators") or []
    authors = [c.get("name", "") for c in creators
               if str(c.get("role") or "").lower() == "author"]
    narrators = [c.get("name", "") for c in creators
                 if str(c.get("role") or "").lower() == "narrator"]
    primary = str((loan.get("overDriveFormat") or {}).get("id") or "")
    if media_type == "audiobook" or primary.startswith("audiobook"):
        label = "Audiobook"
    elif media_type == "ebook":
        label = "eBook"
    else:
        label = media_type.title() or "Library loan"
    cover = _cover_from(loan)
    return {
        "id": "libby:" + title_id,
        "source": "libby",
        "sourceId": title_id,
        "librarySlug": slug,
        "libraryName": _slug_label(slug),
        "mediaType": media_type,
        "format": label,
        "title": _clean_text(loan.get("title")) or "Untitled",
        "subtitle": _clean_text(loan.get("subtitle")),
        "author": ", ".join(authors) or _clean_text(loan.get("firstCreatorName")),
        "narrator": ", ".join(narrators),
        "year": str(loan.get("publishDate") or "")[:4],
        "cover": cover,
        "borrowed": True,
        "loanCardId": card_id,
        "loanExpires": str(loan.get("expires") or loan.get("expireDate") or ""),
        "returnable": bool(loan.get("isReturnable", True)),
        "downloadable": label == "Audiobook",
        "availability": _availability(loan),
        "deepLink": (f"https://libbyapp.com/open/loan/{card_id}/{title_id}"
                     if card_id else _search_link(slug, "")),
        "webLink": (f"https://{slug}.overdrive.com/media/{loan.get('reserveId')}"
                    if slug and loan.get("reserveId") else ""),
        "description": _clean_text(loan.get("description"))[:800],
        "license": "Library loan (Libby)",
    }


def _hold_row(hold: dict, slug: str = "") -> dict:
    """A hold from /chip/sync in the same shape as a Discover result row."""
    title_id = str(hold.get("id") or "")
    card_id = str(hold.get("cardId") or "")
    media_type = str((hold.get("type") or {}).get("id") or "")
    creators = hold.get("creators") or []
    authors = [c.get("name", "") for c in creators
               if str(c.get("role") or "").lower() == "author"]
    narrators = [c.get("name", "") for c in creators
                 if str(c.get("role") or "").lower() == "narrator"]
    primary = str((hold.get("overDriveFormat") or {}).get("id") or "")
    if media_type == "audiobook" or primary.startswith("audiobook"):
        label = "Audiobook"
    elif media_type == "ebook":
        label = "eBook"
    else:
        label = media_type.title() or "Library hold"
    ready = bool(hold.get("isAvailable"))
    return {
        "id": "libby:" + title_id,
        "source": "libby",
        "sourceId": title_id,
        "librarySlug": slug,
        "libraryName": _slug_label(slug),
        "mediaType": media_type,
        "format": label,
        "title": _clean_text(hold.get("title")) or "Untitled",
        "subtitle": _clean_text(hold.get("subtitle")),
        "author": ", ".join(authors) or _clean_text(hold.get("firstCreatorName")),
        "narrator": ", ".join(narrators),
        "year": str(hold.get("publishDate") or "")[:4],
        "cover": _cover_from(hold),
        "borrowed": False,
        "held": True,
        "holdCardId": card_id,
        "holdReady": ready,
        "holdPosition": hold.get("holdListPosition"),
        "holdWaitDays": hold.get("estimatedWaitDays"),
        "holdPlaced": str(hold.get("placedDate") or ""),
        "autoBorrow": bool(hold.get("autoBorrow")),
        "downloadable": label == "Audiobook",
        "availability": _availability(hold),
        "deepLink": f"https://share.libbyapp.com/title/{title_id}" if title_id
                    else _search_link(slug, ""),
        "webLink": (f"https://{slug}.overdrive.com/media/{hold.get('reserveId')}"
                    if slug and hold.get("reserveId") else ""),
        "description": _clean_text(hold.get("description"))[:800],
        "license": "Library hold (Libby)",
    }


def _title_link(slug: str, title_id: str) -> str:
    if not slug or not title_id:
        return ""
    q_slug = urllib.parse.quote(str(slug), safe="")
    q_id = urllib.parse.quote(str(title_id), safe="")
    return (f"https://libbyapp.com/library/{q_slug}/everything/page-1/"
            f"{q_id}/request?key={q_slug}")


def _item_row(item: dict, slug: str, query: str, loan: dict | None,
              hold: dict | None = None) -> dict | None:
    media_type = str((item.get("type") or {}).get("id") or "")
    if media_type not in ("audiobook", "ebook"):
        return None
    creators = item.get("creators") or []
    authors = [c.get("name", "") for c in creators
               if str(c.get("role") or "").lower() == "author"]
    narrators = [c.get("name", "") for c in creators
                 if str(c.get("role") or "").lower() == "narrator"]
    formats = item.get("formats") or []
    duration = 0.0
    fmt_ids = set()
    for fmt in formats:
        fmt_ids.add(str(fmt.get("id") or ""))
        if not duration and fmt.get("duration"):
            duration = parse_duration(fmt.get("duration"))
    title_id = str(item.get("id") or "")
    if not title_id or not item.get("title"):
        return None
    label = "Audiobook" if media_type == "audiobook" else "eBook"
    row = {
        "id": "libby:" + title_id,
        "source": "libby",
        "sourceId": title_id,
        "librarySlug": slug,
        "libraryName": _slug_label(slug),
        "mediaType": media_type,
        "format": label,
        "title": _clean_text(item.get("title")),
        "subtitle": _clean_text(item.get("subtitle")),
        "author": ", ".join(authors) or _clean_text(item.get("firstCreatorName")),
        "narrator": ", ".join(narrators),
        "year": str(item.get("publishDate") or "")[:4],
        "duration": duration,
        "cover": _cover_from(item),
        "borrowed": bool(loan),
        "held": bool(hold) and not loan,
        "loanCardId": str((loan or {}).get("cardId") or ""),
        "loanExpires": str((loan or {}).get("expires") or ""),
        "holdCardId": str((hold or {}).get("cardId") or ""),
        "holdReady": bool((hold or {}).get("isAvailable")),
        "holdPosition": (hold or {}).get("holdListPosition"),
        "holdWaitDays": (hold or {}).get("estimatedWaitDays"),
        "holdPlaced": str((hold or {}).get("placedDate") or ""),
        "autoBorrow": bool((hold or {}).get("autoBorrow")),
        "returnable": bool((loan or {}).get("isReturnable", True)),
        "downloadable": media_type == "audiobook",
        "mp3": media_type == "audiobook" and bool(
            fmt_ids & {"audiobook-overdrive", "audiobook-mp3"}),
        "availability": _availability(item),
        "deepLink": (f"https://libbyapp.com/open/loan/{loan.get('cardId')}/{title_id}"
                     if loan else (_title_link(slug, title_id)
                                   or _search_link(slug, query))),
        "webLink": (f"https://{slug}.overdrive.com/media/{item.get('reserveId')}"
                    if slug and item.get("reserveId") else ""),
        "description": _clean_text(item.get("description"))[:800],
        "license": "Library loan (Libby)",
    }
    if loan and loan.get("cardId"):
        loan_slug = _slug_for_card(str(loan.get("cardId")))
        if loan_slug:
            row["librarySlug"] = loan_slug
            row["libraryName"] = _slug_label(loan_slug)
    return row


def _loan_map(errors: list | None = None) -> dict[str, dict]:
    """{titleId: loan} for the linked account; empty without credentials."""
    if not _has_credentials():
        return {}
    out: dict[str, dict] = {}
    try:
        for loan in sync().get("loans") or []:
            out[str(loan.get("id") or "")] = loan
    except LibbyError as exc:
        log.warning("libby: search without loans: %s", exc)
        if errors is not None:
            errors.append("Libby: %s" % exc)
    return out


def _hold_map(errors: list | None = None) -> dict[str, dict]:
    """{titleId: hold} for the linked account; empty without credentials."""
    if not _has_credentials():
        return {}
    out: dict[str, dict] = {}
    try:
        for hold in sync().get("holds") or []:
            out[str(hold.get("id") or "")] = hold
    except LibbyError as exc:
        log.warning("libby: search without holds: %s", exc)
        if errors is not None:
            errors.append("Libby: %s" % exc)
    return out


def _fetch_media(identifier: str, slug: str) -> dict | None:
    """One catalog item by numeric title id or OverDrive reserve GUID."""
    ident = urllib.parse.quote(str(identifier or "").strip(), safe="")
    if not ident or not slug:
        return None
    try:
        res = requests.get(
            THUNDER + "/libraries/" + urllib.parse.quote(slug)
            + "/media/" + ident,
            timeout=30,
            headers={"User-Agent": UA, "Accept": "application/json",
                     "x-client-id": "dewey"})
    except requests.RequestException as exc:
        raise LibbyError("library catalog unreachable (%s)"
                         % exc.__class__.__name__)
    if res.status_code == 404:
        return None
    if res.status_code != 200:
        raise LibbyError("library catalog answered HTTP %d" % res.status_code)
    try:
        data = res.json() or {}
    except ValueError:
        raise LibbyError("library catalog returned an unreadable answer.")
    return data if isinstance(data, dict) and data.get("title") else None


def _search_variants(query: str) -> list[str]:
    """Catalogue-friendly rewrites: Dr -> Doctor and the Dolittle spelling."""
    text = " ".join(str(query or "").split())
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


def _fold_letters(text: str) -> str:
    return re.sub(r"(.)\1+", r"\1", str(text or ""))


def _word_norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _row_relevance(row: dict, query: str, field: str = "auto") -> int:
    needles: list[str] = []
    for variant in _search_variants(query):
        norm = _word_norm(variant)
        for value in (norm, _fold_letters(norm)):
            if value and value not in needles:
                needles.append(value)

    def score(text: str) -> int:
        if not text:
            return 0
        texts = {text, _fold_letters(text)}
        best = 0
        for needle in needles:
            for value in texts:
                if value == needle:
                    return 100
                if needle in value:
                    best = max(best, 80)
                elif value in needle:
                    best = max(best, 60)
        return best

    title = score(_word_norm(row.get("title")))
    author = score(_word_norm(row.get("author")))
    if field == "author":
        return author
    return max(title, int(author * 0.7))


def _search_catalog_page(slug: str, variant: str, per_page: int):
    """One Thunder catalogue request; returns (items, error)."""
    params = {"query": variant, "perPage": str(per_page), "page": "1"}
    try:
        res = requests.get(
            THUNDER + "/libraries/" + urllib.parse.quote(slug) + "/media",
            params=params, timeout=30,
            headers={"User-Agent": UA, "Accept": "application/json",
                     "x-client-id": "dewey"})
    except requests.RequestException as exc:
        return None, LibbyError("library catalog unreachable (%s)"
                                % exc.__class__.__name__)
    if res.status_code != 200:
        return None, LibbyError("library catalog answered HTTP %d"
                                % res.status_code)
    try:
        items = (res.json() or {}).get("items") or []
    except ValueError:
        return None, LibbyError("library catalog returned an unreadable answer.")
    return items, None


def search(query: str, limit: int = 12, errors: list | None = None,
           slugs: list[str] | str | None = None,
           field: str = "auto") -> list[dict]:
    """Search your Libby catalog(s) and mark titles already borrowed."""
    field = normalize_search_field(field)
    text = str(query or "").strip()
    if not text:
        return []
    if slugs is None:
        wanted = configured_slugs()
    elif isinstance(slugs, str):
        wanted = [library_key(slugs)] if library_key(slugs) else []
    else:
        wanted = []
        for value in slugs:
            key = library_key(str(value or ""))
            if key and key not in wanted:
                wanted.append(key)
    wanted = [slug for slug in wanted if slug]
    if not wanted:
        return []
    if len(wanted) == 1:
        _resolve_name(wanted[0])
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(wanted))) as pool:
            list(pool.map(_resolve_name, wanted))

    loan_map = _loan_map(errors)
    hold_map = _hold_map(errors)
    variants = [text] if field == "author" else _search_variants(text)
    primary = library_key()
    per_page = max(12, min(50, limit * 2))
    jobs = [(slug, variant) for slug in wanted for variant in variants]
    fetched: dict[tuple[str, str], tuple] = {}
    if len(jobs) == 1:
        fetched[jobs[0]] = _search_catalog_page(jobs[0][0], jobs[0][1], per_page)
    else:
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            for job, result in zip(jobs, pool.map(
                    lambda j: _search_catalog_page(j[0], j[1], per_page), jobs)):
                fetched[job] = result

    rows: list[dict] = []
    first_error = None
    for slug in wanted:
        seen_items: set[str] = set()
        for variant in variants:
            items, err = fetched.get((slug, variant), ([], None))
            if err is not None:
                if first_error is None:
                    first_error = err
                continue
            for item in items or []:
                title_id = str(item.get("id") or "")
                if title_id in seen_items:
                    continue
                row = _item_row(item, slug, variant, loan_map.get(title_id),
                                hold_map.get(title_id))
                if not row:
                    continue
                if field == "author" and not author_matches(
                        row.get("author"), text):
                    continue
                seen_items.add(title_id)
                rows.append(row)
    if not rows and first_error is not None:
        raise first_error

    rows.sort(key=lambda r: (
        not r.get("borrowed"), not r.get("holdReady"),
        -_row_relevance(r, text, field),
        not r["availability"]["available"], not r.get("held"),
        r.get("mediaType") != "audiobook",
        r.get("librarySlug") != primary,
        str(r.get("title") or "").lower()))
    out: list[dict] = []
    seen_rows: set[tuple] = set()
    for row in rows:
        key = (str(row.get("sourceId") or ""), row.get("mediaType") or "")
        if key in seen_rows:
            continue
        seen_rows.add(key)
        out.append(row)
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------
# pasted / dragged Libby & OverDrive links
# --------------------------------------------------------------------------

def parse_link(text: str) -> dict | None:
    """Recognise a Libby / OverDrive URL copied or dragged into the search.

    Returns one of:
      {"kind": "query", "query": ...}         (a Libby search-results URL)
      {"kind": "id", "ids": [...], "slug": ...}  (title / loan / media URL)
      None  when the text is not a Libby/OverDrive link.
    """
    raw = str(text or "").strip()
    match = re.search(r"https?://[^\s<>\"']+", raw)
    if not match:
        return None
    url = match.group(0).rstrip(").,;]}>'\"")
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    path = urllib.parse.unquote(parts.path or "")
    if host == "libbyapp.com" or host.endswith(".libbyapp.com"):
        m = re.search(r"/title/(\d{3,})", path)
        if m:
            return {"kind": "id", "ids": [m.group(1)], "slug": ""}
        m = re.search(
            r"/search/([^/]+)/(?:search/)?query-(.+?)(?:/page-\d+)?/?$",
            path)
        if not m:
            m = re.search(
                r"/library/([^/]+)/search/query-(.+?)(?:/page-\d+)?/?$",
                path)
        if m:
            return {"kind": "query", "query": m.group(2).strip(),
                    "slug": m.group(1)}
        m = re.search(r"/(?:open/loan|shelf/loans)/([^/]+)(?:/([^/]+))?",
                      path)
        if m:
            ids: list[str] = []
            for part in (m.group(1), m.group(2)):
                for piece in re.split(r"[-_]", str(part or "")):
                    if re.fullmatch(r"\d{3,}", piece) and piece not in ids:
                        ids.append(piece)
            if ids:
                return {"kind": "id", "ids": ids, "slug": ""}
        m = re.search(r"/library/([^/]+)/", path)
        slug = m.group(1) if m else ""
        final = re.search(r"[-/](\d{3,})/?$", path.rstrip("/"))
        if final:
            return {"kind": "id", "ids": [final.group(1)], "slug": slug}
        # Libby's newer title route: /library/<slug>/everything/page-1/<id>/request?key=<slug>
        m = re.search(r"/library/([^/]+)/.*?/(\d{3,})(?:/|$)", path)
        if m:
            return {"kind": "id", "ids": [m.group(2)], "slug": m.group(1)}
        return None
    if host.endswith("overdrive.com"):
        m = re.search(r"/media/([A-Za-z0-9-]{4,})", path)
        if m:
            slug = host.split(".")[0]
            if slug in ("www", "share", "samples", "excerpts"):
                slug = ""
            return {"kind": "id", "ids": [m.group(1)], "slug": slug}
    return None


def lookup_link(text: str, limit: int = 12,
                errors: list | None = None) -> dict | None:
    """Resolve a pasted Libby / OverDrive link into a one-row result.

    ``None`` means the text was not a library link at all. A recognised link
    that does not resolve returns an empty ``rows`` list plus a friendly
    error note so the Discover panel can say what happened.
    """
    parsed = parse_link(text)
    if parsed is None:
        return None
    if parsed.get("kind") == "query":
        return {"query": parsed.get("query") or "", "rows": []}

    slugs: list[str] = []
    for candidate in [parsed.get("slug"), *configured_slugs()]:
        key = library_key(candidate)
        if key and key not in slugs:
            slugs.append(key)
    try:
        state = sync() if _settings().get("identity") else {}
    except LibbyError:
        state = {}
    for card in state.get("cards") or []:
        key = library_key(card.get("advantageKey") or "")
        if key and key not in slugs:
            slugs.append(key)

    item = None
    chosen_slug = slugs[0] if slugs else ""
    for ident in parsed.get("ids") or []:
        for slug in slugs:
            found = _fetch_media(ident, slug)
            if found:
                item = found
                chosen_slug = slug
                break
        if item:
            break
    if not item:
        if errors is not None:
            errors.append("Libby: that link did not match a title at your "
                          "library.")
        return {"query": "", "rows": []}

    loan_map = _loan_map(errors)
    hold_map = _hold_map(errors)
    title_id = str(item.get("id") or "")
    row = _item_row(item, chosen_slug, "", loan_map.get(title_id),
                    hold_map.get(title_id))
    if row is None:
        if errors is not None:
            errors.append("Libby: that link is not an audiobook or eBook.")
        return {"query": "", "rows": []}
    return {"query": "", "rows": [row][:max(1, limit)]}


def loans_rows(errors: list | None = None) -> list[dict]:
    """The account's current loans as Discover rows."""
    slug = library_key()
    try:
        state = sync(force=True)
    except LibbyError as exc:
        if errors is not None:
            errors.append("Libby: %s" % exc)
            return []
        raise
    rows = []
    for loan in state.get("loans") or []:
        media_type = str((loan.get("type") or {}).get("id") or "")
        if media_type not in ("audiobook", "ebook", ""):
            continue
        row_slug = _slug_for_card(str(loan.get("cardId") or ""), state) or slug
        rows.append(_loan_row(loan, row_slug))
    rows.sort(key=lambda r: (not r.get("downloadable"),
                             str(r.get("title") or "").lower()))
    return rows


def holds_rows(errors: list | None = None, force: bool = True) -> list[dict]:
    """The account's current holds as Discover rows."""
    slug = library_key()
    try:
        state = sync(force=force)
    except LibbyError as exc:
        if errors is not None:
            errors.append("Libby: %s" % exc)
            return []
        raise
    rows = []
    for hold in state.get("holds") or []:
        media_type = str((hold.get("type") or {}).get("id") or "")
        if media_type not in ("audiobook", "ebook", ""):
            continue
        row_slug = _slug_for_card(str(hold.get("cardId") or ""), state) or slug
        rows.append(_hold_row(hold, row_slug))
    rows.sort(key=lambda r: (not r.get("holdReady"),
                             r.get("holdPosition") or 99999,
                             str(r.get("title") or "").lower()))
    return rows


# --------------------------------------------------------------------------
# borrow / return / holds
# --------------------------------------------------------------------------

def _loan_for(title_id: str, force: bool = True) -> dict | None:
    wanted = str(title_id or "").strip()
    for loan in sync(force=force).get("loans") or []:
        if str(loan.get("id") or "") == wanted:
            return loan
    return None


def _hold_for(title_id: str, force: bool = True) -> dict | None:
    wanted = str(title_id or "").strip()
    for hold in sync(force=force).get("holds") or []:
        if str(hold.get("id") or "") == wanted:
            return hold
    return None


def _require_hold_credentials(slug: str | None = None) -> None:
    """Holds need the saved card + PIN so Libby can (re)link the chip."""
    target = library_key(slug) if slug else library_key()
    source = _source_for(target) if target else None
    if not target or not source:
        raise LibbyAuthError(
            "Add a Libby library in Settings first.")
    if not str(source.get("cardNumber") or "").strip() \
            or not str(source.get("pin") or ""):
        raise LibbyAuthError(
            "Add that library's card number and PIN in Settings to place holds.")


def _slug_for_card(card_id: str, state: dict | None = None) -> str:
    """The library key (advantageKey) a card id belongs to."""
    if not card_id:
        return ""
    data = state if state is not None else sync()
    for card in data.get("cards") or []:
        if str(card.get("cardId") or "") == str(card_id):
            return library_key(card.get("advantageKey") or "")
    return ""


def _card_for(slug: str) -> dict:
    state = sync(force=True)
    available = list(state.get("cards") or [])
    if not available:
        raise LibbyError(
            "No library card is linked to this Libby account — check the "
            "card number and PIN in Settings.")
    wanted = str(slug or "").strip().lower()
    if not wanted:
        return available[0]
    for card in available:
        if str(card.get("advantageKey") or "").lower() == wanted:
            return card
    raise LibbyError(
        "No Libby card for %s is linked yet. Open it in Libby or check "
        "Settings." % _slug_label(wanted))


def _loan_period(card_id: str, title_id: str) -> tuple[int, str]:
    try:
        res = _api("GET", "/card/%s/loan/%s/periods"
                   % (card_id, title_id), timeout=30)
        data = res.json() or {}
        pref = data.get("preference")
        options = data.get("options") or []
        if isinstance(pref, (list, tuple)) and len(pref) >= 2:
            return int(pref[0]), str(pref[1])
        if options:
            opt = options[-1]
            if isinstance(opt, (list, tuple)) and len(opt) >= 2:
                return int(opt[0]), str(opt[1])
    except Exception:  # noqa: BLE001 - fall back to Libby's usual default
        pass
    return 14, "days"


def borrow(title_id: str, title_format: str = "audiobook",
           slug: str | None = None) -> dict:
    """Check out a title on the card for `slug` (default: configured library)."""
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    fmt = str(title_format or "audiobook").strip().lower()
    if fmt not in ("audiobook", "ebook", "magazine"):
        fmt = "audiobook"
    target = library_key(slug) if slug else library_key()
    ensure_linked()
    existing = _loan_for(title_id, force=True)
    if existing is not None:
        row_slug = _slug_for_card(str(existing.get("cardId") or "")) or target
        return _loan_row(existing, row_slug)
    card = _card_for(target)
    card_id = str(card.get("cardId") or "")
    period, units = _loan_period(card_id, title_id)
    body = {
        "period": period,
        "units": units,
        "lucky_day": 0,
        "title_format": fmt,
        "reporting_context": {
            "clientName": "Dewey",
            "clientVersion": CLIENT_VERSION,
            "environment": "charlie",
        },
    }
    try:
        _api("POST", "/card/%s/loan/%s" % (card_id, title_id),
             json=body, timeout=40)
    except LibbyError:
        # Checkout can answer an upstream error after committing; trust sync.
        invalidate()
        loan = _loan_for(title_id, force=True)
        if loan is None:
            raise
        return _loan_row(loan, target)
    invalidate()
    loan = _loan_for(title_id, force=True)
    if loan is None:
        raise LibbyError("Libby did not report the loan after borrowing.")
    log.info("libby: borrowed %s", title_id)
    return _loan_row(loan, target)


def return_title(title_id: str) -> dict:
    """Return a title early to the library."""
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    ensure_linked()
    loan = _loan_for(title_id, force=True)
    if loan is None:
        raise LibbyError("That title is not on your Libby shelf.")
    if loan.get("isReturnable") is False:
        raise LibbyError("Libby says this loan cannot be returned early.")
    card_id = str(loan.get("cardId") or "")
    _api("DELETE", "/card/%s/loan/%s" % (card_id, title_id), timeout=40)
    invalidate()
    _loan_for(title_id, force=True)      # refresh the cached shelf
    log.info("libby: returned %s", title_id)
    return {"ok": True, "id": title_id, "title": loan.get("title") or ""}


def place_hold(title_id: str, slug: str | None = None) -> dict:
    """Place a hold on an unavailable title on the card for `slug`."""
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    target = library_key(slug) if slug else library_key()
    _require_hold_credentials(target)
    ensure_linked()
    state = sync(force=True)
    existing = next((h for h in state.get("holds") or []
                     if str(h.get("id") or "") == title_id), None)
    if existing is not None:
        row_slug = _slug_for_card(str(existing.get("cardId") or ""), state) or target
        return _hold_row(existing, row_slug)
    if any(str(x.get("id") or "") == title_id
           for x in state.get("loans") or []):
        raise LibbyError("That title is already borrowed — no hold needed.")
    card = _card_for(target)
    if card.get("canPlaceHolds") is False:
        raise LibbyError("Libby says this card cannot place holds.")
    limits = card.get("limits") or {}
    counts = card.get("counts") or {}
    try:
        max_holds = int(limits.get("hold") or 0)
        held = int(counts.get("hold") or 0)
    except (TypeError, ValueError):
        max_holds, held = 0, 0
    if max_holds and held >= max_holds:
        raise LibbyError(
            "You have reached your Libby hold limit (%d). Cancel a hold first."
            % max_holds)
    card_id = str(card.get("cardId") or "")
    body = {"days_to_suspend": 0, "email_address": ""}
    try:
        try:
            _api("POST", "/card/%s/hold/%s" % (card_id, title_id),
                 json=body, timeout=40)
        except LibbyAuthError:
            invalidate()
            link_card(force=True)
            sync(force=True)
            card = _card_for(target)
            card_id = str(card.get("cardId") or "")
            _api("POST", "/card/%s/hold/%s" % (card_id, title_id),
                 json=body, timeout=40)
    except LibbyError:
        # A hold can answer an upstream error after committing; trust sync.
        invalidate()
        hold = _hold_for(title_id, force=True)
        if hold is None:
            raise
        return _hold_row(hold, target)
    invalidate()
    hold = _hold_for(title_id, force=True)
    if hold is None:
        raise LibbyError("Libby did not report the hold after placing it.")
    log.info("libby: placed hold %s", title_id)
    return _hold_row(hold, target)


def cancel_hold(title_id: str) -> dict:
    """Cancel a hold on the configured library card."""
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    ensure_linked()
    hold = _hold_for(title_id, force=True)
    if hold is None:
        raise LibbyError("That title is not on your Libby holds.")
    card_id = str(hold.get("cardId") or "")
    hold_slug = _slug_for_card(card_id)
    if hold_slug:
        _require_hold_credentials(hold_slug)
    try:
        try:
            _api("DELETE", "/card/%s/hold/%s" % (card_id, title_id), timeout=40)
        except LibbyAuthError:
            invalidate()
            link_card(force=True)
            _api("DELETE", "/card/%s/hold/%s" % (card_id, title_id), timeout=40)
    except LibbyError:
        invalidate()
        if _hold_for(title_id, force=True) is not None:
            raise
    invalidate()
    _hold_for(title_id, force=True)      # refresh the cached shelf
    log.info("libby: cancelled hold %s", title_id)
    return {"ok": True, "id": title_id, "title": hold.get("title") or ""}


# --------------------------------------------------------------------------
# OverDrive Listen player -> MP3 parts
# --------------------------------------------------------------------------

def _resolve_listen_loan(title_id: str) -> tuple[dict, dict]:
    """(loan, card) for a borrowed title; raises when it is not on loan."""
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    ensure_linked()
    state = sync(force=True)
    loan = next((x for x in state.get("loans") or []
                 if str(x.get("id") or "") == title_id), None)
    if loan is None:
        raise LibbyError(
            "That title is not on your Libby shelf \u2014 borrow it first.")
    card_id = str(loan.get("cardId") or "")
    card = next((c for c in state.get("cards") or []
                 if str(c.get("cardId") or "") == card_id), None)
    if card is None:
        card = _card_for(library_key())
    return loan, card


def listen_player_for(site: str, ils: str, card_number: str, pin: str,
                      title_id: str) -> dict:
    """Sign in to the library website and resolve its OverDrive Listen player."""
    base = "https://%s.overdrive.com" % site
    session = requests.Session()
    session.headers.update({
        "User-Agent": UA_WEB,
        "Accept-Language": "en-US,en;q=0.9",
    })
    signin = session.get(
        base + "/account/ozone/sign-in?forward=%2Faccount%2Floans",
        timeout=30)
    if signin.status_code >= 400:
        raise LibbyError("library website sign-in failed (HTTP %d)"
                         % signin.status_code)
    match = re.search(r'name="_csrf"\s+value="([^"]+)"', signin.text)
    csrf = match.group(1) if match else ""
    auth_type = "Local"
    forms_match = re.search(r"window\.OverDrive\.loginForms\s*=\s*",
                            signin.text)
    if forms_match:
        try:
            forms_obj, _ = json.JSONDecoder().raw_decode(
                signin.text[forms_match.end():])
            form = _pick_form(forms_obj.get("forms") or [], ils=ils)
            if form:
                ils = str(form.get("ilsName") or ils)
                auth_type = str(form.get("type") or auth_type)
        except ValueError:
            pass
    if not ils:
        raise LibbyError(
            "This library needs its member-system code (ILS) in Settings.")
    posted = session.post(
        base + "/account/signInOzone?forwardUrl=%2Faccount%2Floans",
        data={"ilsName": ils, "authType": auth_type, "libraryName": "",
              "username": card_number, "password": pin,
              "g-recaptcha-response": "", "_csrf": csrf},
        timeout=40, allow_redirects=True)
    cookie_names = {ck.name for ck in session.cookies}
    if posted.status_code >= 400 or "accountToken" not in cookie_names:
        raise LibbyError(
            "The library website did not accept the stored card/PIN.")
    res = session.get(
        base + "/media/download/audiobook-overdrive/"
        + urllib.parse.quote(str(title_id or "").strip()),
        timeout=40, allow_redirects=True)
    host = urllib.parse.urlsplit(res.url).hostname or ""
    if res.status_code >= 400 or not host.endswith(".listen.overdrive.com"):
        raise LibbyError(
            "The library website did not offer an OverDrive Listen stream "
            "for this title.")
    cookies = []
    for ck in session.cookies:
        domain = (ck.domain or "").lstrip(".")
        if host == domain or host.endswith("." + domain):
            cookies.append({"name": ck.name, "value": ck.value,
                            "domain": host, "path": "/", "secure": True})
    if not any(ck["name"] == "d" for ck in cookies):
        raise LibbyError("The OverDrive Listen player returned no session.")
    return {"player_url": "https://%s/" % host, "host": host,
            "cookies": cookies}


def _expected_parts(loan: dict) -> int:
    best = 0
    for fmt in loan.get("formats") or []:
        if str(fmt.get("id") or "") in ("audiobook-mp3",
                                        "audiobook-overdrive"):
            try:
                best = max(best, int(fmt.get("partCount") or 0))
            except (TypeError, ValueError):
                pass
    return best


def _chrome_path() -> str:
    roots = [
        os.environ.get("PROGRAMFILES") or r"C:\Program Files",
        os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)",
        os.environ.get("LOCALAPPDATA") or "",
    ]
    for root in roots:
        if not root:
            continue
        candidate = os.path.join(root, "Google", "Chrome", "Application",
                                 "chrome.exe")
        if os.path.isfile(candidate):
            return candidate
    return ""


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def capture_mp3_parts(stream: dict, expected_parts: int = 0,
                      timeout: float = 75.0) -> list[dict]:
    """Drive the official OverDrive Listen player and collect its part URLs.

    The player itself requests each signed MP3 part only when playback is
    navigated to it. A throwaway headless Chrome does that DOM navigation
    (muted, off-screen) and we read the requested URLs off CDP; no OS input
    and no audio output.
    """
    try:
        import websocket  # websocket-client
    except ImportError:
        raise LibbyError("MP3 capture needs the websocket-client package.")
    chrome = _chrome_path()
    if not chrome:
        raise LibbyError("Google Chrome was not found for the OverDrive player.")
    player_url = stream["player_url"]
    profile = tempfile.mkdtemp(prefix="yoto-libby-")
    port = _free_port()
    proc = subprocess.Popen(
        [
            chrome, "--headless=new", "--disable-gpu", "--mute-audio",
            "--no-first-run", "--no-default-browser-check",
            "--autoplay-policy=no-user-gesture-required",
            "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % profile,
            "--window-size=1400,1000", "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW,
    )
    ws = None
    try:
        deadline = time.time() + min(20.0, timeout)
        socket_url = ""
        while time.time() < deadline:
            try:
                listing = json.load(urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % port, timeout=2))
                pages = [t for t in listing if t.get("type") == "page"]
                if pages:
                    socket_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not socket_url:
            raise LibbyError("Could not start a headless browser for the "
                             "OverDrive Listen player.")
        ws = websocket.create_connection(socket_url, suppress_origin=True,
                                         timeout=10)
        counter = [0]
        parts: dict[str, str] = {}

        def handle(msg: dict) -> None:
            if msg.get("method") != "Network.requestWillBeSent":
                return
            url = str(((msg.get("params") or {}).get("request") or {})
                      .get("url") or "")
            if ".mp3" not in url.lower():
                return
            path = urllib.parse.urlsplit(url).path
            name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
            if name:
                parts.setdefault(name, url)

        def call(method: str, params: dict | None = None):
            counter[0] += 1
            cid = counter[0]
            ws.send(json.dumps({"id": cid, "method": method,
                                "params": params or {}}))
            end = time.time() + 30
            while time.time() < end:
                msg = json.loads(ws.recv())
                if msg.get("id") == cid:
                    if msg.get("error"):
                        raise LibbyError("OverDrive player browser error: %s"
                                         % _short(msg["error"]))
                    return msg.get("result") or {}
                handle(msg)
            raise LibbyError("OverDrive player browser timed out.")

        def pump(seconds: float) -> None:
            end = time.time() + seconds
            while time.time() < end:
                try:
                    ws.settimeout(max(0.05, min(0.5, end - time.time())))
                    msg = json.loads(ws.recv())
                    handle(msg)
                except Exception:
                    break
            ws.settimeout(10)

        def js(expression: str):
            res = call("Runtime.evaluate", {
                "expression": expression, "returnByValue": True})
            return (res.get("result") or {}).get("value")

        call("Network.enable")
        call("Page.enable")
        call("Runtime.enable")
        for ck in stream.get("cookies") or []:
            call("Network.setCookie", {
                "name": ck["name"], "value": ck["value"],
                "url": player_url, "path": "/", "secure": True,
            })
        call("Page.navigate", {"url": player_url})

        # Wait for the official player to render its chapter markers.
        chapters = 0
        end = time.time() + min(30.0, timeout)
        while time.time() < end:
            try:
                info = js(
                    "(function(){return {title:document.title,"
                    "ready:document.readyState,"
                    "chapters:document.querySelectorAll("
                    "'.seekometer-landmark-chapter').length};})()") or {}
            except Exception:
                info = {}
            title = str(info.get("title") or "")
            if "redirection loop" in title.lower():
                raise LibbyError("The OverDrive Listen page hit a redirect loop.")
            chapters = int(info.get("chapters") or 0)
            if chapters > 0:
                break
            time.sleep(0.5)
        if chapters <= 0:
            raise LibbyError("The OverDrive Listen player did not load.")
        pump(1.0)

        # Drive every chapter; the player requests the part that contains it.
        for index in range(min(chapters, 120)):
            if expected_parts and len(parts) >= expected_parts:
                break
            try:
                js("(function(){var e=document.querySelectorAll("
                   "'.seekometer-landmark-chapter')[%d];"
                   "if(e){e.click();return true;}return false;})()" % index)
            except Exception:
                pass
            pump(0.75)

        # A part can sit between two chapter starts (no landmark points into
        # it), so chapter clicks alone miss it. The player's own spine list
        # has every audio component; seeking to each one requests its part.
        if not expected_parts or len(parts) < expected_parts:
            count = js("(function(){try{return BIF.objects.spool.components.length;}"
                       "catch(e){return 0;}})()") or 0
            for index in range(min(int(count), 120)):
                if expected_parts and len(parts) >= expected_parts:
                    break
                try:
                    js("(function(){var c=BIF.objects.spool.components[%d];"
                       "if(!c)return false;"
                       "var p=BIF.objects.compass.at({component:c,"
                       "milliseconds:Math.min(1500,c.durationMilliseconds*0.5)});"
                       "p.seek();return true;})()" % index)
                except Exception:
                    pass
                pump(0.6)

        # If the book has fewer chapters than parts (or none), also walk the
        # seek bar across the whole book so every part is requested.
        if not expected_parts or len(parts) < expected_parts:
            rect = js("(function(){var e=document.querySelector('.seekometer');"
                      "if(!e)return null;var r=e.getBoundingClientRect();"
                      "return {left:r.left,top:r.top,width:r.width,"
                      "height:r.height};})()")
            if isinstance(rect, dict) and rect.get("width"):
                for fraction in (0.08, 0.2, 0.32, 0.44, 0.56, 0.68,
                                 0.8, 0.92, 0.99):
                    if expected_parts and len(parts) >= expected_parts:
                        break
                    x = float(rect["left"]) + float(rect["width"]) * fraction
                    y = float(rect["top"]) + float(rect["height"]) / 2.0
                    try:
                        call("Input.dispatchMouseEvent", {
                            "type": "mousePressed", "x": x, "y": y,
                            "button": "left", "clickCount": 1})
                        call("Input.dispatchMouseEvent", {
                            "type": "mouseReleased", "x": x, "y": y,
                            "button": "left", "clickCount": 1})
                    except Exception:
                        pass
                    pump(0.8)

        pump(1.0)
        if not parts:
            raise LibbyError(
                "The OverDrive Listen player did not request any MP3 parts.")
        ordered = sorted(parts.items(), key=lambda item: _natural_key(item[0]))
        if expected_parts and len(ordered) < expected_parts:
            log.warning("libby: found %d of %d expected parts",
                        len(ordered), expected_parts)
        return [{"name": name, "url": url} for name, url in ordered]
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(profile, ignore_errors=True)


def _download_part(session: requests.Session, url: str, destination: Path,
                   timeout: int = 180) -> tuple[int, int]:
    res = session.get(url, stream=True, timeout=timeout)
    if res.status_code != 200:
        raise LibbyError("MP3 part download failed (HTTP %d)."
                         % res.status_code)
    ctype = str(res.headers.get("Content-Type") or "").lower()
    if ctype and not (ctype.startswith("audio/")
                      or "octet-stream" in ctype):
        raise LibbyError("The player returned %s instead of audio." % ctype)
    total = int(res.headers.get("Content-Length") or 0)
    written = 0
    with open(destination, "wb") as handle:
        for chunk in res.iter_content(256 * 1024):
            if not chunk:
                continue
            handle.write(chunk)
            written += len(chunk)
    if written < 1000:
        raise LibbyError("An MP3 part came back empty.")
    return written, total or written


def _stitch_parts(parts: list[Path], destination: Path, *,
                  title: str, author: str = "") -> None:
    from . import audio as audio_lib
    work = destination.parent
    work.mkdir(parents=True, exist_ok=True)
    list_path = work / ".concat-list.txt"
    lines = []
    for part in parts:
        p = str(part.resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append("file '%s'" % p)
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = [
        audio_lib.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-map_metadata", "-1", "-c", "copy",
        "-metadata", "title=%s" % title,
        "-metadata", "artist=%s" % (author or ""),
        "-metadata", "album=%s" % title,
        "-id3v2_version", "3", str(destination),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180,
                              creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:  # noqa: BLE001
        raise LibbyError("Could not stitch the MP3 parts: %s" % exc)
    finally:
        try:
            list_path.unlink(missing_ok=True)
        except OSError:
            pass
    if proc.returncode != 0 or not destination.exists():
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise LibbyError("Could not stitch the MP3 parts%s"
                         % (": " + _short(detail) if detail else "."))


def _stream_for_card(site: str, card: dict, title_id: str) -> dict:
    source = _source_for(site) or {}
    card_number = str(source.get("cardNumber")
                       or card.get("cardName") or "")
    pin = str(source.get("pin") or "")
    ils = str(card.get("ilsName") or source.get("ils") or "")
    if not card_number or not pin:
        raise LibbyAuthError(
            "Add the card number and PIN for %s in Settings."
            % _slug_label(site))
    return listen_player_for(site, ils, card_number, pin, title_id)


def download_mp3(title_id: str, *, dest_root: str | Path | None = None,
                 progress=None, cancelled=None, _loan: dict | None = None,
                 _card: dict | None = None) -> dict:
    """Download one borrowed audiobook as a single tagged MP3 on disk."""
    def note(stage: str, fraction: float, message: str = ""):
        if progress:
            try:
                progress(stage, max(0.0, min(1.0, float(fraction))), message)
            except Exception:
                pass

    if _loan is None:
        loan, card = _resolve_listen_loan(title_id)
    else:
        loan, card = _loan, (_card or {})
    title_id = str(loan.get("id") or title_id)
    title = _clean_text(loan.get("title")) or "Libby audiobook"
    creators = loan.get("creators") or []
    author = _clean_text(loan.get("firstCreatorName"))
    if not author:
        author = ", ".join(c.get("name", "") for c in creators
                           if str(c.get("role") or "").lower() == "author")
    site = str(card.get("advantageKey") or library_key())
    if not site:
        raise LibbyError("Set the library slug in Settings first.")

    note("Opening OverDrive Listen player", 0.02, "Signing in to the library")
    stream = _stream_for_card(site, card, title_id)
    if cancelled and cancelled():
        raise Cancelled()
    note("Finding MP3 parts", 0.08, "Navigating the official player")
    parts = capture_mp3_parts(stream, _expected_parts(loan))
    if cancelled and cancelled():
        raise Cancelled()

    root = Path(dest_root).expanduser() if dest_root else mp3_folder()
    folder = root / safe_filename(title, 80)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LibbyError("Cannot create %s (%s)." % (folder, exc))
    out_name = safe_filename(
        "%s - %s" % (title, author) if author else title, 120) + ".mp3"
    destination = folder / out_name

    session = requests.Session()
    session.headers.update({
        "User-Agent": UA_WEB,
        "Referer": stream["player_url"],
        "Accept": "*/*",
    })
    host = stream["host"]
    for ck in stream.get("cookies") or []:
        session.cookies.set(ck["name"], ck["value"], domain=host, path="/")

    work = Path(tempfile.mkdtemp(prefix="yoto-libby-mp3-"))
    try:
        local_parts: list[Path] = []
        done_bytes = 0
        total_bytes = 0
        for index, part in enumerate(parts, start=1):
            if cancelled and cancelled():
                raise Cancelled()
            note("Downloading MP3 part %d/%d" % (index, len(parts)),
                 0.12 + 0.76 * ((index - 1) / max(1, len(parts))),
                 "Connecting…")
            part_path = work / ("part%02d.mp3" % index)
            written, size = _download_part(session, part["url"], part_path)
            local_parts.append(part_path)
            done_bytes += written
            total_bytes += size
            note("Downloading MP3 part %d/%d" % (index, len(parts)),
                 0.12 + 0.76 * (index / max(1, len(parts))),
                 "%s / %s" % (_mb(done_bytes), _mb(total_bytes)))
        if cancelled and cancelled():
            raise Cancelled()
        note("Stitching MP3", 0.92, "Joining %d part(s)" % len(local_parts))
        _stitch_parts(local_parts, destination, title=title, author=author)
    except Exception:
        try:
            if destination.exists():
                destination.unlink()
        except OSError:
            pass
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    try:
        size = destination.stat().st_size
    except OSError:
        size = 0
    note("Saved", 1.0, str(destination))
    return {
        "path": str(destination),
        "title": title,
        "author": author,
        "parts": len(parts),
        "size": size,
    }


def _mb(num_bytes: int) -> str:
    return "%.1f MB" % (float(num_bytes or 0) / 1048576.0)


# --------------------------------------------------------------------------
# background downloads (polled by the Discover panel)
# --------------------------------------------------------------------------

_DL_LOCK = threading.Lock()
_DOWNLOADS: dict[str, dict] = {}
_DL_LOADED = False
_DL_FILE = config.APP_DIR / "libby-downloads.json"


def _load_downloads() -> None:
    global _DL_LOADED
    if _DL_LOADED:
        return
    _DL_LOADED = True
    try:
        raw = json.loads(_DL_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except Exception as exc:  # noqa: BLE001 - history is best-effort
        log.warning("libby: unreadable download history: %s", exc)
        return
    if not isinstance(raw, list):
        return
    for item in raw[:20]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        if item.get("status") == "running":
            saved = str(item.get("path") or "")
            if saved and not item.get("jobId") and Path(saved).is_file():
                # The MP3 finished; the card step was what got interrupted.
                item["status"] = "done"
                item["stage"] = "Card interrupted"
                item["cardError"] = ("Interrupted when the app restarted — click Make card.")
                item["finishedAt"] = time.time()
            else:
                item["status"] = "error"
                item["stage"] = "Interrupted"
                item["error"] = "Interrupted when the app restarted — try again."
                item["finishedAt"] = time.time()
        _DOWNLOADS[str(item["id"])] = item


def _save_downloads_locked() -> None:
    """Persist download history; caller holds _DL_LOCK."""
    try:
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        records = sorted(
            (_download_snapshot(state) for state in _DOWNLOADS.values()),
            key=lambda item: float(item.get("startedAt") or 0),
            reverse=True,
        )[:20]
        tmp = _DL_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(_DL_FILE)
    except Exception as exc:  # noqa: BLE001 - never fail the download over UI history
        log.warning("libby: could not save download history: %s", exc)


def _download_snapshot(state: dict) -> dict:
    return {k: v for k, v in state.items() if not k.startswith("_")}


def link_download_job(title_id: str, job_id: str) -> None:
    """Record the card job an external caller (holdwatch) made from a download."""
    title_id = str(title_id or "").strip()
    job_id = str(job_id or "").strip()
    if not title_id or not job_id:
        return
    _load_downloads()
    with _DL_LOCK:
        state = _DOWNLOADS.get(title_id)
        if not state:
            return
        state.update({
            "jobId": job_id, "stage": "Card created", "cardError": "",
            "error": "", "progress": 1.0,
        })
        if state.get("status") == "done" and not state.get("finishedAt"):
            state["finishedAt"] = time.time()
        _save_downloads_locked()


def downloads() -> list[dict]:
    """Recent Libby MP3 downloads, newest first (for the Discover queue)."""
    _load_downloads()
    with _DL_LOCK:
        records = [_download_snapshot(state) for state in _DOWNLOADS.values()]
    records.sort(key=lambda item: float(item.get("startedAt") or 0), reverse=True)
    return records


def _make_card(title_id: str, *, path: str, title: str = "",
               author: str = "", cover: str = "") -> None:
    """Turn an already-downloaded Libby MP3 into a local card job."""
    try:
        from . import jobs
        job = jobs.create_local(
            [path],
            title=title or "Libby audiobook",
            author=author or "",
            cover_remote=cover or "",
        )
        with _DL_LOCK:
            state = _DOWNLOADS.get(title_id) or {}
            state.update({
                "status": "done", "stage": "Card created", "progress": 1.0,
                "message": path, "path": path,
                "jobId": str(job.get("id") or ""),
                "cardError": "", "error": "", "finishedAt": time.time(),
            })
            _save_downloads_locked()
        log.info("libby: made card %s for %s", job.get("id") or "?", title_id)
    except Exception as exc:  # noqa: BLE001 - the MP3 is still safely on disk
        log.warning("libby: card creation for %s failed: %s", title_id, exc)
        with _DL_LOCK:
            state = _DOWNLOADS.get(title_id) or {}
            state.update({
                "status": "done", "stage": "Card failed", "progress": 1.0,
                "message": path, "path": path, "jobId": "",
                "cardError": str(exc), "finishedAt": time.time(),
            })
            _save_downloads_locked()


def _run_make_card(title_id: str, meta: dict, cover: str) -> None:
    _make_card(title_id, path=str(meta.get("path") or ""),
               title=str(meta.get("title") or ""),
               author=str(meta.get("author") or ""), cover=cover)


def _run_download(title_id: str, loan: dict, card: dict,
                  make_card: bool = False) -> None:
    def progress(stage: str, fraction: float, message: str = "") -> None:
        with _DL_LOCK:
            state = _DOWNLOADS.get(title_id)
            if not state:
                return
            state["stage"] = stage
            state["progress"] = round(fraction, 4)
            state["message"] = message

    try:
        result = download_mp3(title_id, progress=progress,
                              _loan=loan, _card=card)
        path = str(result.get("path") or "")
        with _DL_LOCK:
            state = _DOWNLOADS.get(title_id) or {}
            state.update({
                "status": "running" if make_card else "done",
                "stage": "Making card" if make_card else "Saved",
                "progress": 1.0,
                "message": ("Creating the card in My Cards" if make_card
                            else path),
                "path": path, "size": result["size"], "parts": result["parts"],
                "error": "", "cardError": "",
                "finishedAt": 0 if make_card else time.time(),
            })
            _save_downloads_locked()
        if make_card:
            _make_card(title_id, path=path,
                       title=str(result.get("title") or ""),
                       author=str(result.get("author") or ""),
                       cover=_cover_from(loan))
    except Exception as exc:  # noqa: BLE001 - surfaced to the panel
        log.warning("libby: mp3 download %s failed: %s", title_id, exc)
        with _DL_LOCK:
            state = _DOWNLOADS.get(title_id) or {}
            state.update({
                "status": "error", "stage": "Download failed",
                "error": str(exc), "finishedAt": time.time(),
            })
            _save_downloads_locked()


def _author_of(loan: dict) -> str:
    return (_clean_text(loan.get("firstCreatorName"))
            or ", ".join(c.get("name", "") for c in loan.get("creators") or []
                         if str(c.get("role") or "").lower() == "author"))


def start_download(title_id: str, *, make_card: bool = False) -> dict:
    """Download a borrowed Libby audiobook as MP3.

    With ``make_card=True`` the saved MP3 is immediately turned into a local
    card job. A finished download that has not become a card yet (an older
    history entry, or a card step that failed/interrupted) reuses its MP3
    instead of downloading it again.
    """
    title_id = str(title_id or "").strip()
    if not title_id:
        raise LibbyError("Missing Libby title id.")
    _load_downloads()
    with _DL_LOCK:
        existing = _DOWNLOADS.get(title_id)
        if existing and existing.get("status") == "running":
            return _download_snapshot(existing)
        existing = dict(existing) if existing else None

    if make_card and existing and existing.get("status") == "done" \
            and not existing.get("jobId"):
        saved_path = str(existing.get("path") or "")
        if saved_path and Path(saved_path).is_file():
            title = str(existing.get("title") or "")
            author = str(existing.get("author") or "")
            cover = str(existing.get("cover") or "")
            if not cover:
                # Best effort: an older record has no cover stored. The MP3
                # may already have been returned, so never fail on this.
                try:
                    loan, _card = _resolve_listen_loan(title_id)
                    title = title or _clean_text(loan.get("title"))
                    author = author or _author_of(loan)
                    cover = _cover_from(loan)
                except Exception:  # noqa: BLE001 - cover is cosmetic
                    pass
            with _DL_LOCK:
                state = _DOWNLOADS.get(title_id)
                if state and state.get("status") == "running":
                    return _download_snapshot(state)
                state = dict(state or {"id": title_id})
                state.update({
                    "id": title_id,
                    "title": title or state.get("title") or "Libby audiobook",
                    "author": author or state.get("author") or "",
                    "cover": cover or state.get("cover") or "",
                    "status": "running", "stage": "Making card",
                    "progress": 1.0, "message": "Creating the card in My Cards",
                    "path": saved_path, "jobId": "",
                    "error": "", "cardError": "",
                    "startedAt": state.get("startedAt") or time.time(),
                    "finishedAt": 0,
                })
                _DOWNLOADS[title_id] = state
                _save_downloads_locked()
                snapshot = _download_snapshot(state)
            threading.Thread(
                target=_run_make_card,
                args=(title_id, {"path": saved_path, "title": title,
                                 "author": author}, cover),
                daemon=True, name="libby-card").start()
            return snapshot

    loan, card = _resolve_listen_loan(title_id)
    if str((loan.get("type") or {}).get("id") or "") != "audiobook":
        raise LibbyError("Only audiobooks can be downloaded as MP3.")
    book_slug = library_key(card.get("advantageKey") or "") if card else ""
    if not book_slug:
        try:
            book_slug = _slug_for_card(str(loan.get("cardId") or ""))
        except LibbyError:
            book_slug = ""
    book_slug = book_slug or library_key()
    with _DL_LOCK:
        state = _DOWNLOADS.get(title_id)
        if state and state.get("status") == "running":
            return _download_snapshot(state)
        state = {
            "id": title_id,
            "title": _clean_text(loan.get("title")) or "Libby audiobook",
            "author": _author_of(loan),
            "cover": _cover_from(loan),
            "librarySlug": book_slug,
            "libraryName": _slug_label(book_slug),
            "status": "running",
            "stage": "Starting download",
            "progress": 0.0,
            "message": "",
            "path": "",
            "size": 0,
            "parts": 0,
            "jobId": "",
            "error": "",
            "cardError": "",
            "makeCard": bool(make_card),
            "startedAt": time.time(),
            "finishedAt": 0,
        }
        _DOWNLOADS[title_id] = state
        _save_downloads_locked()
        snapshot = _download_snapshot(state)
    threading.Thread(target=_run_download,
                     args=(title_id, loan, card, bool(make_card)),
                     daemon=True, name="libby-mp3").start()
    return snapshot


def download_state(title_id: str) -> dict:
    title_id = str(title_id or "").strip()
    _load_downloads()
    with _DL_LOCK:
        state = _DOWNLOADS.get(title_id)
        if not state:
            return {"id": title_id, "status": "none"}
        return _download_snapshot(state)
