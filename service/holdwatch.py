"""Watch Libby holds and turn ready audiobook holds into local cards.

Libby does not always borrow a hold automatically. This service checks the
linked account when the app opens and every few hours: when a held title is
ready (or Libby auto-borrowed it into a loan), it borrows it if needed,
downloads the MP3 with the normal Libby path, and creates a card job in the
local card store so it is ready in My Cards.

State lives next to config.json in ``hold-watch.json`` — never in the repo or
Program Files — and contains only title ids, small metadata and job ids. No
cookies or signed URLs are stored.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, jobs, libby

log = logging.getLogger("holdwatch")

# Check at least once a day; every six hours catches auto-borrows sooner.
HOLD_CHECK_SECONDS = int(os.environ.get("YOTO_HOLD_CHECK_SECONDS") or 6 * 3600)
RETRY_SECONDS = 3600

_STATE_LOCK = threading.RLock()
_CHECK_LOCK = threading.Lock()
_FULFILL_LOCK = threading.Lock()
_WORKERS_LOCK = threading.RLock()
_ACTIVE: set[str] = set()
_START_LOCK = threading.Lock()
_started = False
_last_check = 0.0
_last_summary: dict = {}


def state_path() -> Path:
    return config.APP_DIR / "hold-watch.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_state() -> dict:
    path = state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("holds", {})
                return data
        except Exception:  # noqa: BLE001 - corrupt state must not stop the app
            log.warning("holdwatch: ignoring unreadable %s", path)
    return {"holds": {}}


def _save_state(state: dict) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        config._restrict(path)
    except OSError as exc:
        log.warning("holdwatch: could not save state: %s", exc)


def _active_titles() -> set[str]:
    with _WORKERS_LOCK:
        return set(_ACTIVE)


def _upsert_hold(row: dict, *, reset: bool = False) -> None:
    title_id = str(row.get("sourceId") or "").strip()
    if not title_id:
        return
    now = _now()
    with _STATE_LOCK:
        state = _load_state()
        holds = state["holds"]
        entry = dict(holds.get(title_id) or {})
        entry.update({
            "title": row.get("title") or entry.get("title") or "",
            "author": row.get("author") or entry.get("author") or "",
            "mediaType": row.get("mediaType") or entry.get("mediaType") or "",
            "cover": row.get("cover") or entry.get("cover") or "",
            "cardId": (row.get("holdCardId") or row.get("loanCardId")
                       or entry.get("cardId") or ""),
            "librarySlug": row.get("librarySlug") or entry.get("librarySlug") or "",
            "placed": row.get("holdPlaced") or entry.get("placed") or "",
            "holdReady": bool(row.get("holdReady")),
            "position": row.get("holdPosition"),
            "waitDays": row.get("holdWaitDays"),
            "autoBorrow": bool(row.get("autoBorrow")),
            "updated": now,
        })
        if not entry.get("status"):
            entry["status"] = "watching"
            entry["error"] = ""
            entry["jobId"] = ""
        if reset:
            entry["status"] = "watching"
            entry["error"] = ""
            entry["stage"] = "Watching"
            entry["jobId"] = ""
            entry["attempts"] = 0
            entry["lastAttempt"] = 0
            entry["completed"] = ""
        holds[title_id] = entry
        state["updated"] = now
        _save_state(state)


def track_hold(row: dict, *, reset: bool = True) -> None:
    """Remember a hold so an auto-borrow that skips 'ready' is still caught."""
    _upsert_hold(row, reset=reset)


def untrack_hold(title_id: str) -> None:
    title_id = str(title_id or "").strip()
    if not title_id:
        return
    with _STATE_LOCK:
        state = _load_state()
        if state["holds"].pop(title_id, None) is not None:
            state["updated"] = _now()
            _save_state(state)


def forget_library(slug: str) -> dict:
    """Drop watched holds that belonged to a removed Libby library."""
    key = libby.library_key(slug)
    if not key:
        return {"ok": True, "removed": 0}
    removed: list[str] = []
    with _STATE_LOCK:
        state = _load_state()
        for title_id, entry in list(state["holds"].items()):
            entry_slug = libby.library_key(entry.get("librarySlug") or "")
            if entry_slug == key and title_id not in _active_titles():
                state["holds"].pop(title_id, None)
                removed.append(title_id)
        if removed:
            state["updated"] = _now()
            _save_state(state)
    return {"ok": True, "removed": len(removed)}


def _update_entry(title_id: str, **fields) -> None:
    with _STATE_LOCK:
        state = _load_state()
        entry = state["holds"].setdefault(title_id, {})
        entry.update(fields)
        entry["updated"] = _now()
        state["updated"] = entry["updated"]
        _save_state(state)


def _reset_stale(state: dict) -> bool:
    """Requeue work whose worker vanished (e.g. the app closed mid-download)."""
    active = _active_titles()
    changed = False
    for title_id, entry in state["holds"].items():
        if (entry.get("status") in ("processing", "downloading", "making")
                and title_id not in active):
            entry["status"] = "watching"
            entry["error"] = ""
            entry["updated"] = _now()
            changed = True
    return changed


def _borrow_if_needed(title_id: str, slug: str | None = None) -> dict | None:
    state = libby.sync(force=True)
    loan = next((x for x in state.get("loans") or []
                 if str(x.get("id") or "") == title_id), None)
    if loan is not None:
        return loan
    if slug and slug != libby.library_key():
        libby.borrow(title_id, "audiobook", slug=slug)
    else:
        libby.borrow(title_id, "audiobook")
    return None


def _fulfill(title_id: str, entry: dict) -> None:
    title = str(entry.get("title") or "Libby audiobook")
    author = str(entry.get("author") or "")
    try:
        with _FULFILL_LOCK:
            _update_entry(title_id, status="processing",
                          error="", stage="Borrowing from Libby")
            slug = (entry.get("librarySlug")
                    or libby._slug_for_card(str(entry.get("cardId") or ""))
                    or None)
            _borrow_if_needed(title_id, slug)
            _update_entry(title_id, status="downloading",
                          stage="Downloading MP3")
            st = libby.start_download(title_id)
            while str(st.get("status") or "") == "running":
                time.sleep(2)
                st = libby.download_state(title_id)
            if str(st.get("status") or "") != "done":
                raise libby.LibbyError(
                    st.get("error") or "Libby MP3 download failed.")
            path = str(st.get("path") or "")
            if not path:
                raise libby.LibbyError("Libby MP3 download returned no file.")
            _update_entry(title_id, status="making", stage="Making a card job")
            job = jobs.create_local(
                [path],
                title=str(st.get("title") or title),
                author=str(st.get("author") or author),
            )
            # Keep the Libby download row linked to its card so the Borrowed
            # view offers Open card instead of making a second one.
            libby.link_download_job(title_id, str(job.get("id") or ""))
            _update_entry(
                title_id,
                status="done",
                stage="Card created",
                jobId=str(job.get("id") or ""),
                path=path,
                error="",
                completed=_now(),
            )
            log.info("holdwatch: made card %s for %s",
                     job.get("id") or "?", title_id)
    except Exception as exc:  # noqa: BLE001 - keep watching; retry later
        _update_entry(title_id, status="error", stage="Failed", error=str(exc))
        log.warning("holdwatch: %s failed: %s", title_id, exc)


def _worker(title_id: str, entry: dict) -> None:
    try:
        _fulfill(title_id, entry)
    finally:
        with _WORKERS_LOCK:
            _ACTIVE.discard(title_id)


def check_ready_holds(*, background: bool = True) -> dict:
    """Check held titles once; ready audiobooks become card jobs."""
    global _last_check, _last_summary
    if not _CHECK_LOCK.acquire(blocking=False):
        return {"alreadyRunning": True, "lastSummary": _last_summary}
    try:
        started = time.time()
        _last_check = started
        if not libby.status().get("configured"):
            summary = {
                "checked": _now(),
                "skipped": "Add your Libby library, card number and PIN in Settings.",
                "ready": 0, "started": [], "watched": 0,
            }
            _last_summary = summary
            return summary
        try:
            state_sync = libby.sync(force=True)
        except libby.LibbyError as exc:
            summary = {"checked": _now(), "error": str(exc),
                       "ready": 0, "started": [], "watched": 0}
            _last_summary = summary
            log.warning("holdwatch: sync failed: %s", exc)
            return summary

        hold_by_id = {str(h.get("id") or ""): h
                      for h in state_sync.get("holds") or []}
        loan_by_id = {str(x.get("id") or ""): x
                      for x in state_sync.get("loans") or []}
        slug = libby.library_key()
        now = time.time()

        with _STATE_LOCK:
            state = _load_state()
            changed = _reset_stale(state)
            # Every hold on the card is watched, even one placed in Libby.
            for title_id, hold in hold_by_id.items():
                if not title_id:
                    continue
                if title_id not in state["holds"]:
                    state["holds"][title_id] = {}
                    changed = True
                row_slug = (libby._slug_for_card(
                    str(hold.get("cardId") or ""), state_sync) or slug)
                row = libby._hold_row(hold, row_slug)
                entry = state["holds"][title_id]
                before = json.dumps(entry, sort_keys=True, default=str)
                entry.update({
                    "title": entry.get("title") or row.get("title") or "",
                    "author": entry.get("author") or row.get("author") or "",
                    "mediaType": entry.get("mediaType") or row.get("mediaType") or "",
                    "cover": entry.get("cover") or row.get("cover") or "",
                    "cardId": row.get("holdCardId") or entry.get("cardId") or "",
                    "librarySlug": row.get("librarySlug") or entry.get("librarySlug") or "",
                    "placed": row.get("holdPlaced") or entry.get("placed") or "",
                    "holdReady": bool(row.get("holdReady")),
                    "position": row.get("holdPosition"),
                    "waitDays": row.get("holdWaitDays"),
                    "autoBorrow": bool(row.get("autoBorrow")),
                })
                if not entry.get("status"):
                    entry["status"] = "watching"
                    entry["stage"] = "Watching"
                if json.dumps(entry, sort_keys=True, default=str) != before:
                    changed = True
            ready: list[tuple[str, dict]] = []
            active = _active_titles()
            for title_id, entry in list(state["holds"].items()):
                status = str(entry.get("status") or "watching")
                if status in ("done", "skipped"):
                    continue
                if title_id in active:
                    continue
                hold = hold_by_id.get(title_id)
                loan = loan_by_id.get(title_id)
                media = str(entry.get("mediaType") or
                            ((hold or loan or {}).get("type") or {}).get("id")
                            or "")
                if media and media != "audiobook":
                    entry["status"] = "skipped"
                    entry["stage"] = "Not an audiobook"
                    entry["error"] = "Only audiobooks can become cards."
                    entry["updated"] = _now()
                    changed = True
                    continue
                is_ready = bool(loan) or bool(hold and hold.get("isAvailable"))
                if not is_ready:
                    if entry.get("holdReady"):
                        entry["holdReady"] = False
                        changed = True
                    continue
                if loan:
                    entry["title"] = entry.get("title") or loan.get("title") or ""
                    entry["holdReady"] = False
                elif hold:
                    entry["holdReady"] = True
                if (status == "error"
                        and entry.get("lastAttempt")
                        and now - float(entry["lastAttempt"]) < RETRY_SECONDS):
                    continue
                entry["status"] = "processing"
                entry["error"] = ""
                entry["stage"] = "Queued"
                entry["attempts"] = int(entry.get("attempts") or 0) + 1
                entry["lastAttempt"] = now
                entry["updated"] = _now()
                ready.append((title_id, dict(entry)))
                changed = True
            if changed:
                state["updated"] = _now()
                _save_state(state)
            watched = len(state["holds"])

        started_titles = []
        for title_id, entry in ready:
            with _WORKERS_LOCK:
                _ACTIVE.add(title_id)
            started_titles.append(entry.get("title") or title_id)
            if background:
                threading.Thread(target=_worker, args=(title_id, entry),
                                 daemon=True,
                                 name="hold-fulfill-%s" % title_id).start()
            else:
                _worker(title_id, entry)
        summary = {
            "checked": _now(),
            "watched": watched,
            "holds": len(hold_by_id),
            "loans": len(loan_by_id),
            "ready": len(ready),
            "started": started_titles,
        }
        _last_summary = summary
        return summary
    finally:
        _CHECK_LOCK.release()


def _safe_check() -> None:
    try:
        check_ready_holds(background=True)
    except Exception:  # noqa: BLE001 - a background check must never crash
        log.exception("holdwatch: check failed")


def _loop() -> None:
    while True:
        _safe_check()
        time.sleep(max(60, HOLD_CHECK_SECONDS))


def start() -> None:
    """Start the background scheduler (called once when the server starts)."""
    global _started
    with _START_LOCK:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, daemon=True, name="hold-watch").start()


def kick() -> None:
    """Check on app open if it has been a while since the last check."""
    start()
    if _last_check and time.time() - _last_check < 300:
        return
    threading.Thread(target=_safe_check, daemon=True,
                     name="hold-watch-kick").start()


def status() -> dict:
    with _STATE_LOCK:
        state = _load_state()
    holds = []
    for raw_id, entry in sorted(state["holds"].items(),
                                key=lambda kv: str(kv[1].get("updated") or ""),
                                reverse=True):
        holds.append({
            "titleId": raw_id,
            "title": entry.get("title") or "",
            "author": entry.get("author") or "",
            "mediaType": entry.get("mediaType") or "",
            "status": entry.get("status") or "watching",
            "stage": entry.get("stage") or "",
            "error": entry.get("error") or "",
            "jobId": entry.get("jobId") or "",
            "holdReady": bool(entry.get("holdReady")),
            "position": entry.get("position"),
            "waitDays": entry.get("waitDays"),
            "autoBorrow": bool(entry.get("autoBorrow")),
            "updated": entry.get("updated") or "",
            "completed": entry.get("completed") or "",
        })
    return {
        "intervalSeconds": HOLD_CHECK_SECONDS,
        "lastCheck": _last_summary.get("checked") or "",
        "lastSummary": _last_summary,
        "active": sorted(_active_titles()),
        "holds": holds,
    }
