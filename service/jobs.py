"""Job folder, download, prepare, package, publish.

One job == one book == one folder:

    jobs/<slug>/
        job.json        runtime state (progress, errors, yoto ids)
        manifest.json   the finished, human-readable record
        raw/            downloaded originals
        audio/          0001 - Chapter One.mp3 ...
        cover.jpg
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import art, audio, config, debrid, lantern_export, sources, stremio_source, youtube, yoto
from . import epic as epic_client
from .util import human_size, safe_filename, slugify

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Jobs are user data: they must not live inside the install folder (Program
# Files, purged on publish) or the source tree (copied on publish). One shared
# location means the source copy and the installed copy see the same library.
# Resolved once at import: moving the root while workers are running would
# strand them, so the setting applies on the next launch.
JOB_ROOT = config.jobs_root()

log = logging.getLogger(__name__)

_lock = threading.RLock()
_jobs: dict[str, dict] = {}
_cancel: dict[str, threading.Event] = {}
_threads: dict[str, threading.Thread] = {}
# ffmpeg is CPU-bound; run one encode at a time so the UI stays responsive.
_encode_gate = threading.Semaphore(2)
# yt-dlp answers "format is not available" when several videos are pulled at
# once; two at a time keeps YouTube happy without serialising the build.
_yt_gate = threading.Semaphore(2)

# A capture is a single track; Yoto's own ceiling is 60 min / 100 MB, so this
# only exists to stop a runaway upload from filling the disk.
MAX_RECORD_BYTES = 512 * 1024 * 1024

# Player display icons are 16x16 RGBA PNGs. Yoto's own guidance is ~10 KB, so
# anything near this cap is a bug in the client, not a big picture.
ICON_PX = 16
MAX_ICON_BYTES = 64 * 1024
_RECORD_EXT = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
}


def _record_ext(content_type: str) -> str:
    """Container suffix for a MediaRecorder upload; ffmpeg sniffs the rest."""
    base = (content_type or "").split(";")[0].strip().lower()
    return _RECORD_EXT.get(base, ".webm")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------

def _job_dir(job_id: str) -> Path:
    return JOB_ROOT / job_id


def _save(job: dict) -> None:
    job["updated"] = _now()
    path = _job_dir(job["id"]) / "job.json"
    if job["id"] not in _jobs:
        # Deleted while a worker was still running — do not resurrect the folder.
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(job, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        # The folder can disappear under a running worker (delete); a failed
        # save must not take the worker down with it.
        pass


def _unique_slug(base: str) -> str:
    slug = slugify(base)
    candidate = slug
    index = 2
    while _job_dir(candidate).exists():
        candidate = f"{slug}-{index}"
        index += 1
    return candidate


def _unique_title(base: str) -> str:
    """A human title whose slug is free.

    Two takes from the same track in the same minute would otherwise share a
    title, and the queue would show two identical rows.
    """
    candidate = base
    index = 2
    while _job_dir(slugify(candidate)).exists():
        candidate = f"{base} ({index})"
        index += 1
    return candidate


def _apply_pending_move() -> None:
    """Move job folders to a newly chosen root.

    Runs at startup only: moving folders while the app is live would strand
    running workers and let them recreate the old root.
    """
    pending = str(config.get("options", "jobsRootMoveFrom", default="") or "").strip()
    if not pending:
        return
    old = Path(pending).expanduser()
    try:
        if not old.exists() or old.resolve() == JOB_ROOT.resolve():
            config.save({"options": {"jobsRootMoveFrom": ""}})
            return
        JOB_ROOT.mkdir(parents=True, exist_ok=True)
        for entry in sorted(old.iterdir()):
            if not entry.is_dir():
                continue
            destination = JOB_ROOT / entry.name
            if destination.exists():
                continue
            try:
                shutil.move(str(entry), str(destination))
            except OSError:
                continue
        config.save({"options": {"jobsRootMoveFrom": ""}})
    except OSError:
        pass


def load_all() -> None:
    _apply_pending_move()
    JOB_ROOT.mkdir(parents=True, exist_ok=True)
    with _lock:
        for entry in JOB_ROOT.iterdir():
            # delete(..., keep_audio=True) moves a job to "<id>-deleted" as a
            # recovery copy. That folder is backup material, not a live job;
            # loading it would resurrect a deliberately removed card on every
            # restart.
            if not entry.is_dir() or entry.name.endswith("-deleted"):
                continue
            state_file = entry / "job.json"
            if not state_file.exists():
                continue
            try:
                job = json.loads(state_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            # A job that was mid-flight when the app closed is resumable, not broken.
            previous_status = job.get("status")
            # "downloaded" is a hand-off state between the download/local-copy
            # step and preparation. Workers wait for an encode slot before
            # preparing, so a restart could leave several jobs looking
            # finished here with no audio, tracks or card plan. Treat that
            # unfinished hand-off as interrupted too, so Resume is offered.
            unfinished_download = (
                previous_status == "downloaded"
                and bool(job.get("chapters"))
                and bool(job.get("downloaded"))
                and not job.get("tracks")
                and not job.get("cards")
            )
            interrupted = (previous_status in (
                "queued", "fetching", "downloading", "preparing", "publishing")
                or unfinished_download)
            if interrupted:
                # Remember where it was so Resume can restart the same phase
                # (especially an upload that was mid-way through a card).
                job["interruptedFrom"] = previous_status
                job["status"] = "paused"
                job["message"] = "Interrupted — press Resume"
            _jobs[job["id"]] = job
            if interrupted:
                # Write the paused state back, so a second restart (or any
                # tool reading job.json) sees what the UI sees.
                _save(job)
    # An Epic card import is resumable: restart the feeder and let it pick up
    # the cards it had already begun.
    if _load_import_pending():
        _start_import_worker()


def get(job_id: str) -> dict:
    with _lock:
        if job_id in _jobs:
            return _jobs[job_id]
    raise KeyError(job_id)


def list_jobs() -> list[dict]:
    with _lock:
        return sorted(_jobs.values(), key=lambda j: j.get("created", ""), reverse=True)


def public_job(job: dict) -> dict:
    """Serialisable view for the browser (no local paths beyond what it needs)."""
    view = dict(job)
    # Copy cards/tracks before decorating: public_job must never write browser
    # fields (iconUrl, ...) back into the live job dict.
    cards = []
    for card in job.get("cards") or []:
        copy = dict(card)
        copy["tracks"] = []
        for track in card.get("tracks") or []:
            row = dict(track)
            if row.get("icon"):
                stamp = row.get("iconStamp") or 0
                row["iconUrl"] = (
                    f"/api/job/{urllib.parse.quote(job['id'])}"
                    f"/icon/{card.get('index', 1)}/{row.get('number', 1)}.png?v={stamp}"
                )
            copy["tracks"].append(row)
        cards.append(copy)
    view["cards"] = cards
    if job.get("cover"):
        view["coverUrl"] = f"/api/job/{job['id']}/cover.jpg?v={int(job.get('coverStamp') or 0)}"
    return view


# --------------------------------------------------------------------------
# Lantern archive export (stable local ids; never used for Yoto publishing)
# --------------------------------------------------------------------------

def _lantern_block(job: dict) -> dict:
    block = job.get("lantern")
    if not isinstance(block, dict):
        block = {}
        job["lantern"] = block
    if not isinstance(block.get("ids"), dict):
        block["ids"] = {}
    return block


def _lantern_card(job: dict, card_index: int) -> dict:
    for card in job.get("cards") or []:
        if int(card.get("index") or 0) == int(card_index):
            return card
    raise KeyError(card_index)


def _used_lantern_ids() -> set[str]:
    used: set[str] = set()
    for item in _jobs.values():
        for value in ((item.get("lantern") or {}).get("ids") or {}).values():
            if value:
                used.add(str(value))
        for card in item.get("cards") or []:
            if card.get("cardId"):
                used.add(str(card["cardId"]))
    return used


def lantern_card_id(job_id: str, card_index: int = 1, requested_id: str | None = None) -> str:
    """Return the stable archive id for a card.

    Published cards keep their real five-character Yoto card id. An unpublished
    card receives a persistent ``mym`` + five-character local id. ``requested_id``
    is an explicit override for an unpublished card; it is validated and stored.
    The local id is deliberately kept out of ``card["cardId"]`` so publishing
    does not mistake the card for an existing Yoto card.
    """
    job = get(job_id)
    card = _lantern_card(job, card_index)
    actual = str(card.get("cardId") or "").strip()
    requested = str(requested_id).strip() if requested_id is not None else ""
    if requested:
        requested = lantern_export.normalize_card_id(requested)
        if actual and requested != actual:
            raise ValueError("This card is already published under Yoto card id %s." % actual)
        if not actual:
            with _lock:
                block = _lantern_block(job)
                current = str(block["ids"].get(str(int(card_index))) or "")
                if requested != current and requested in _used_lantern_ids():
                    raise ValueError("cardId %s is already assigned to another card." % requested)
                block["ids"][str(int(card_index))] = requested
                _save(job)
            return requested
    if actual:
        return actual
    with _lock:
        block = _lantern_block(job)
        existing = str(block["ids"].get(str(int(card_index))) or "").strip()
        if existing:
            return existing
        new_id = lantern_export.generate_local_card_id(_used_lantern_ids())
        block["ids"][str(int(card_index))] = new_id
        _save(job)
        return new_id


def lantern_category(job_id: str, category: str | None = None) -> str:
    """Return the job's archive category, optionally validating/persisting it."""
    job = get(job_id)
    block = _lantern_block(job)
    if category is None:
        return lantern_export.normalize_category(block.get("category"))
    chosen = lantern_export.normalize_category(category)
    with _lock:
        if block.get("category") != chosen:
            block["category"] = chosen
            _save(job)
    return chosen


def lantern_card_meta(job: dict, card: dict) -> dict:
    card_index = int(card.get("index") or 1)
    job_id = str(job["id"])
    card_id = lantern_card_id(job_id, card_index)
    category = lantern_category(job_id)
    tracks = list(card.get("tracks") or [])
    return {
        "jobId": job_id,
        "cardIndex": card_index,
        "cardId": card_id,
        "title": lantern_export.card_title(job, card),
        "author": str(job.get("author") or ""),
        "category": category,
        "trackCount": len(tracks),
        "duration": int(round(sum(float(t.get("duration") or 0) for t in tracks))),
        "bytes": sum(int(t.get("size") or 0) for t in tracks),
        "published": bool(card.get("cardId")),
        "localId": not bool(card.get("cardId")),
        "archiveUrl": f"/api/lantern/cards/{urllib.parse.quote(job_id)}/{card_index}/archive.7z",
    }


def lantern_list() -> list[dict]:
    """List every prepared card that can be exported, assigning ids once."""
    rows: list[dict] = []
    for job in list_jobs():
        for card in job.get("cards") or []:
            if not card.get("tracks"):
                continue
            try:
                rows.append(lantern_card_meta(job, card))
            except (KeyError, TypeError, ValueError):
                continue
    return rows


# --------------------------------------------------------------------------
# create
# --------------------------------------------------------------------------

def create(source: str, source_id: str, *, options: dict | None = None,
           provider: str = "") -> dict:
    # YouTube is not one file per chapter: the audio has to come through
    # yt-dlp. A single video therefore runs on the same compile path a basket
    # of short stories does, which keeps one implementation and one encoder.
    if source == "youtube":
        return create_compile(
            [{"source": "youtube", "id": source_id}], options=options)
    detail = sources.item_detail(source, source_id, provider=provider)
    chapters = detail.get("chapters") or []
    debrid_meta = detail.get("debrid") or {}
    if provider and debrid_meta:
        # Remember the row the user picked, so the queueing phase (and a
        # later Resume) uses that provider rather than the config order.
        debrid_meta["prefer"] = provider
    if not chapters:
        # Torrent sources can be "not cached yet": the job's first phase is
        # waiting for the provider, not downloading. Anything else with no
        # chapters is a dead end.
        if debrid_meta.get("state") == "unconfigured":
            raise ValueError(
                "This source needs a TorBox or Premiumize key. Add one in "
                "Settings, then try again."
            )
        if not debrid_meta.get("magnet"):
            raise ValueError(
                "That item has no downloadable audio files. Try another edition."
            )

    job_id = _unique_slug(detail.get("title") or "audiobook")
    folder = _job_dir(job_id)
    (folder / "raw").mkdir(parents=True, exist_ok=True)
    (folder / "audio").mkdir(parents=True, exist_ok=True)

    opts = dict(config.get("options", default={}) or {})
    opts.update(options or {})

    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "queued",
        "stage": "Waiting to download",
        "progress": 0.0,
        "message": "",
        "error": None,
        "source": source,
        "sourceId": source_id,
        "title": detail.get("title") or "Audiobook",
        "author": detail.get("author") or "",
        "narrator": detail.get("narrator") or "",
        "year": detail.get("year") or "",
        "license": detail.get("license") or "",
        "licenseUrl": detail.get("licenseUrl") or "",
        "detailUrl": detail.get("detailUrl") or "",
        "description": detail.get("description") or "",
        "coverRemote": detail.get("cover") or "",
        "cover": "",
        "coverStamp": 0,
        # The torrent identity survives a restart: resume can re-ask the
        # provider without re-scraping the post page.
        "debrid": dict(debrid_meta) if debrid_meta else None,
        "chapters": [
            {
                "index": chapter["index"],
                "title": chapter["title"],
                "duration": chapter["duration"],
                "size": chapter["size"],
                "url": chapter["url"],
                "fileName": chapter["fileName"],
                "rawName": _raw_name(chapter["index"], chapter["title"], chapter["fileName"]),
                **({"debrid": chapter["debrid"]} if chapter.get("debrid") else {}),
                **({"epic": chapter["epic"]} if chapter.get("epic") else {}),
            }
            for chapter in chapters
        ],
        "downloaded": [],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "_downloadedBytes": 0,
    }

    if not chapters:
        job["status"] = "fetching"
        job["stage"] = "Waiting for your debrid account"
        job["message"] = "The torrent will be added to your account, then downloaded."

    with _lock:
        _jobs[job_id] = job
    _save(job)
    _spawn(job_id, _download_worker if chapters else _debrid_worker)
    return job


def _spawn(job_id: str, worker) -> None:
    event = _cancel.setdefault(job_id, threading.Event())
    event.clear()
    thread = threading.Thread(target=worker, args=(job_id,), daemon=True, name=f"job-{job_id}")
    _threads[job_id] = thread
    thread.start()


# --------------------------------------------------------------------------
# Epic card bundles
# --------------------------------------------------------------------------
# One job == one card.  An Epic card can hold many books (a series volume, a
# themed shelf), so the chapters come from several item_detail() calls and are
# renumbered into one track list.  Ranges (from/to) express a book split across
# two cards, e.g. an 8-hour novel cut at a chapter boundary.

def create_card(books, *, title: str = "", author: str = "",
                options: dict | None = None, tag: str = "",
                start: bool = True) -> dict:
    if not books:
        raise ValueError("A card needs at least one book.")
    resolved: list[dict] = []
    merged: list[tuple] = []
    for entry in books:
        book_id = str(entry.get("id") or "").strip()
        if not book_id:
            raise ValueError("Missing Epic book id.")
        detail = (epic_client.client().item(book_id, per_page=True)
                  if entry.get("perPage")
                  else sources.item_detail("epic", book_id))
        chapters = list(detail.get("chapters") or [])
        if not chapters:
            raise ValueError("%s has no narration audio."
                             % (detail.get("title") or book_id))
        lo = entry.get("from")
        hi = entry.get("to")
        if lo is not None or hi is not None:
            lo = max(0, int(lo or 0))
            hi = int(hi) if hi is not None else len(chapters)
            chapters = chapters[lo:hi]
            if not chapters:
                raise ValueError("%s: that chapter range is empty."
                                 % (detail.get("title") or book_id))
        resolved.append(detail)
        merged.extend((detail, chapter) for chapter in chapters)

    multiple = len(resolved) > 1
    card_title = (title or resolved[0].get("title") or "Epic Card").strip()
    job_id = _unique_slug(card_title)
    folder = _job_dir(job_id)
    (folder / "raw").mkdir(parents=True, exist_ok=True)
    (folder / "audio").mkdir(parents=True, exist_ok=True)

    opts = dict(config.get("options", default={}) or {})
    opts.update(options or {})
    if multiple and "generatedCover" not in opts:
        # A shelf is about the card, not about whichever book happened to be
        # added first: let the app draw a title cover instead of a random one.
        opts["generatedCover"] = True

    chapters_out = []
    for number, (detail, chapter) in enumerate(merged, 1):
        book_title = (detail.get("title") or "Untitled").strip()
        label = (chapter.get("title") or book_title).strip()
        if multiple and book_title.lower() not in label.lower():
            label = "%s — %s" % (book_title, label)
        source_name = chapter.get("fileName") or ""
        chapters_out.append({
            "index": number,
            "title": label,
            "duration": float(chapter.get("duration") or 0),
            "size": int(chapter.get("size") or 0),
            "url": "",
            "fileName": source_name,
            "rawName": _raw_name(number, label, source_name or ("%04d.m4a" % number)),
            "epic": chapter.get("epic") or {},
        })

    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "queued",
        "stage": "Queued for download",
        "progress": 0.0,
        "message": "",
        "error": None,
        "source": "epic",
        "sourceId": ",".join(str(e.get("id")) for e in books),
        "kind": "card",
        "importTag": tag,
        "title": card_title,
        "author": author or resolved[0].get("author") or "",
        "narrator": "",
        "year": "",
        "license": resolved[0].get("license") or "",
        "licenseUrl": resolved[0].get("licenseUrl") or "",
        "detailUrl": resolved[0].get("detailUrl") or "",
        "description": resolved[0].get("description") or "",
        "coverRemote": "" if multiple else (resolved[0].get("cover") or ""),
        "cover": "",
        "coverStamp": 0,
        "debrid": None,
        "chapters": chapters_out,
        "downloaded": [],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "_downloadedBytes": 0,
    }

    with _lock:
        _jobs[job_id] = job
    _save(job)
    if start:
        _spawn(job_id, _download_worker)
    return job


# -- resumable import queue -------------------------------------------------
# The browser sends the whole plan at once; this thread resolves one card at a
# time and keeps at most IMPORT_MAX_ACTIVE downloads running.  Pending payloads
# live in a file so a restart (or a closed tab) resumes the same plan.

IMPORT_MAX_ACTIVE = 2
_IMPORT_THREAD = None
_IMPORT_FAILED: list[dict] = []


def _import_pending_path() -> Path:
    return JOB_ROOT / "_import-pending.json"


def _import_state_path() -> Path:
    return JOB_ROOT / "_import-state.json"


def _load_import_pending() -> list[dict]:
    path = _import_pending_path()
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("cards") or []
    except (OSError, ValueError):
        return []


def _save_import_pending(items: list[dict]) -> None:
    path = _import_pending_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"cards": items}, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def _active_jobs() -> int:
    """Cards this importer is running.

    Only import-tagged jobs count: a separate batch of torrent cards (or the
    user's own downloads) must not starve the Epic plan's two slots.
    """
    with _lock:
        return sum(1 for job in _jobs.values()
                   if job.get("importTag")
                   and job.get("status") in ("downloading", "preparing",
                                             "fetching", "queued"))


def enqueue_import(cards: list[dict], *, tag: str = "") -> dict:
    """Append card payloads to the import queue and start the worker."""
    if not cards:
        raise ValueError("No cards to import.")
    for card in cards:
        card.setdefault("tag", tag or card.get("title") or "")
    pending = _load_import_pending()
    pending.extend(cards)
    _save_import_pending(pending)
    _start_import_worker()
    return import_state()


def import_state() -> dict:
    pending = _load_import_pending()
    with _lock:
        jobs = list(_jobs.values())
    tagged = [j for j in jobs if j.get("importTag")]
    done = [j for j in tagged if j.get("status") in ("ready", "published")]
    failed = [j for j in tagged if j.get("status") == "error"]
    return {
        "pending": len(pending),
        "active": _active_jobs(),
        "started": len(tagged),
        "ready": len(done),
        "error": len(failed),
        "failed": [{"title": j.get("title"), "error": j.get("error")}
                   for j in failed][-20:]
                  + _IMPORT_FAILED[-20:],
        "maxActive": IMPORT_MAX_ACTIVE,
    }


def _start_import_worker() -> None:
    global _IMPORT_THREAD
    with _lock:
        if _IMPORT_THREAD is not None and _IMPORT_THREAD.is_alive():
            return
        _IMPORT_THREAD = threading.Thread(
            target=_import_worker, daemon=True, name="epic-import")
        _IMPORT_THREAD.start()


def _import_worker() -> None:
    # resume cards this queue already started, then keep feeding new ones
    with _lock:
        interrupted = [j for j in _jobs.values()
                       if j.get("importTag") and j.get("status") == "paused"]
    for job in interrupted:
        try:
            resume(job["id"])
        except Exception:  # noqa: BLE001 - one card must not stop the queue
            pass

    while True:
        pending = _load_import_pending()
        if not pending:
            return
        if _active_jobs() >= IMPORT_MAX_ACTIVE:
            time.sleep(4)
            continue
        card = pending[0]
        with _lock:
            already = any(j.get("importTag") == card.get("tag")
                          and j.get("title") == card.get("title")
                          for j in _jobs.values())
        if already:
            _save_import_pending(pending[1:])
            continue
        try:
            create_card(card.get("books") or [],
                        title=card.get("title") or "",
                        author=card.get("author") or "",
                        options=card.get("options") or {},
                        tag=card.get("tag") or "",
                        start=True)
        except Exception as exc:  # noqa: BLE001 - report and move on
            log.warning("import: %s failed: %s", card.get("title"), exc)
            _IMPORT_FAILED.append({"title": card.get("title") or "?",
                                   "error": str(exc)[:200]})
        _save_import_pending(pending[1:])
        time.sleep(0.4)


def resume(job_id: str) -> dict:
    job = get(job_id)
    if job.get("status") == "published":
        return job
    if job.get("status") in ("fetching", "downloading", "preparing"):
        thread = _threads.get(job_id)
        if thread is not None and thread.is_alive():
            return job
        # The status outlived its worker (a crash, or the app closed while
        # the file said "fetching"). Refusing to resume here made those
        # jobs permanently stuck: press Resume, nothing happens.
        job["message"] = "Restarting an interrupted phase"
        _save(job)
    if job.get("status") == "publishing":
        return job
    interrupted_from = job.pop("interruptedFrom", None)
    if (job.get("status") == "paused" and interrupted_from == "publishing"
            and job.get("cards")):
        # An upload interrupted by closing the app: uploaded tracks already
        # carry their sha, so the publish worker reuses them and sends the
        # rest (or updates the card in place).
        job["status"] = "publishing"
        job["stage"] = "Resuming upload to Yoto"
        job["error"] = None
        job["message"] = ""
        if not job.get("progress"):
            job["progress"] = 0.0
        _save(job)
        cards = list(job.get("cards") or [])
        _spawn(job_id, lambda jid, cards=cards: _publish_worker(jid, cards))
        return job
    if (job.get("kind") == "compile"
            and job.get("chapters")
            and len(job.get("downloaded") or []) >= len(job.get("chapters") or [])):
        # Every pick is already collected and downloaded (the worker was
        # interrupted while waiting to prepare). Re-running the compile
        # worker would re-resolve every pick for no reason — and fails when
        # a source is briefly unreachable.
        job["status"] = "downloading"
        job["error"] = None
        job["message"] = ""
        job["stage"] = "Starting preparation"
        _save(job)
        _spawn(job_id, _prepare_worker)
        return job
    if job.get("kind") == "compile":
        # Resolution and downloads are both idempotent (a video already on
        # disk is not fetched twice), so a paused compile simply starts over
        # from the first pick that is not there yet.
        job["status"] = "queued"
        job["error"] = None
        job["stage"] = "Resuming"
        _save(job)
        _spawn(job_id, _compile_worker)
        return job
    if job.get("source") == "local":
        # Local imports rebuild raw/ from the user's own files; the generic
        # prepare path would look for downloads that never existed.
        job["status"] = "downloading"
        job["error"] = None
        job["stage"] = "Reading local files"
        _save(job)
        _spawn(job_id, _local_prepare_worker)
        return job
    if not job.get("chapters"):
        # Paused while the debrid provider was still fetching the torrent.
        job["status"] = "fetching"
        job["error"] = None
        job["stage"] = "Waiting for your debrid account"
        _save(job)
        _spawn(job_id, _debrid_worker)
    elif len(job.get("downloaded") or []) < len(job.get("chapters") or []):
        job["status"] = "queued"
        job["error"] = None
        _save(job)
        _spawn(job_id, _download_worker)
    else:
        job["status"] = "downloading"
        job["stage"] = "Starting preparation"
        _save(job)
        _spawn(job_id, _prepare_worker)
    return job


def cancel(job_id: str) -> dict:
    job = get(job_id)
    job.pop("interruptedFrom", None)
    event = _cancel.get(job_id)
    if event:
        event.set()
    # Cancelling a finished job would throw away the prepared audio; there is
    # nothing running to stop.
    if job.get("status") in ("ready", "published"):
        return job
    job["status"] = "paused"
    job["stage"] = "Paused"
    job["message"] = "Paused"
    _save(job)
    return job


def _torrent_target(job: dict):
    """(provider, transfer_id) for this job's copy on the provider.

    The id is normally recorded by `_debrid_worker`; a job removed before
    its first poll falls back to a hash scan — deliberately WITHOUT the
    magnet, because TorBox's magnet lookup would re-add the torrent we are
    trying to delete.
    """
    meta = job.get("debrid") or {}
    info = meta.get("torrent") or {}
    provider = meta.get("provider") or info.get("provider") or ""
    transfer_id = info.get("transferId")
    if provider and transfer_id in (None, "") and meta.get("infoHash"):
        try:
            client = debrid.Debrid.from_config().client(provider)
            found = client.find(meta["infoHash"]) if client else None
            transfer_id = (found or {}).get("id")
        except Exception:  # noqa: BLE001 - best effort
            transfer_id = None
    return provider, transfer_id


def delete(job_id: str, keep_audio: bool = False,
           remove_torrent: bool = False) -> str:
    """Remove a job; returns a note about provider-side cleanup."""
    event = _cancel.get(job_id)
    if event:
        event.set()
    note = ""
    with _lock:
        job = _jobs.get(job_id) or {}
    if remove_torrent:
        provider, transfer_id = _torrent_target(job)
        if provider and transfer_id not in (None, ""):
            label = debrid.PROVIDER_LABELS.get(provider, provider)
            try:
                debrid.Debrid.from_config().remove(provider, transfer_id)
                note = f"Torrent removed from {label}."
            except Exception as exc:  # noqa: BLE001 - local delete still wins
                note = f"Could not remove the torrent from {label}: {exc}"
        else:
            note = "No provider torrent was recorded for this job."
    folder = _job_dir(job_id)
    if folder.exists():
        try:
            if keep_audio:
                shutil.move(str(folder), str(folder.with_name(folder.name + "-deleted")))
            else:
                shutil.rmtree(folder, ignore_errors=True)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
    with _lock:
        _jobs.pop(job_id, None)
        _cancel.pop(job_id, None)
        _threads.pop(job_id, None)
    return note


# --------------------------------------------------------------------------
# download
# --------------------------------------------------------------------------

def _raw_name(index: int, title: str, source_name: str, ext: str | None = None) -> str:
    ext = ext or Path(source_name).suffix or ".mp3"
    stem = safe_filename(title or Path(source_name).stem, limit=80)
    return f"{index:04d} - {stem}{ext}"


# --------------------------------------------------------------------------
# debrid queueing
# --------------------------------------------------------------------------
# Torrent sources arrive as an info-hash + magnet, not as file URLs. If the
# provider already has the torrent, item_detail() handed us chapters and this
# worker never runs. Otherwise the job starts here: add the magnet, poll until
# the provider reports it cached, then read the file list and download.
#
# This is the audiobook player's Cloud tab folded into the job, so one click on
# "Make this card" is enough whether or not the book was cached.

_DEBRID_POLL_SECONDS = 5.0
_DEBRID_MAX_WAIT = 6 * 60 * 60          # a big book can take hours to fetch
# 60 polls at 5 s = five minutes of "stalled at 0 with no seeds". A dead
# torrent should fail with an explanation, not sit in the queue for six hours.
_DEBRID_STALL_LIMIT = 60


def _debrid_worker(job_id: str) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    meta = job.get("debrid") or {}
    info_hash = str(meta.get("infoHash") or "")
    magnet = str(meta.get("magnet") or "")
    prefer = str(meta.get("prefer") or "")

    try:
        api = debrid.Debrid.from_config()
        if not api.configured():
            raise ValueError(
                "No debrid account is configured. Add a TorBox or Premiumize "
                "key in Settings, then press Resume."
            )
        if not info_hash or not magnet:
            raise ValueError("This job carries no torrent information.")

        job["status"] = "fetching"
        job["error"] = None
        job["stage"] = "Adding the torrent to your account"
        job["message"] = ""
        job["progress"] = 0.0
        _save(job)

        provider = api.add_first(magnet, provider=prefer)  # idempotent: also recovers the id
        if not provider:
            # Every configured provider refused the magnet; polling would
            # just sit at "missing" for hours.
            if prefer:
                label = debrid.PROVIDER_LABELS.get(prefer, prefer)
                raise ValueError(
                    f"{label} did not accept this torrent. Check its key in "
                    "Settings, or pick the other provider in Links.")
            raise ValueError(
                "Neither TorBox nor Premiumize accepted this torrent. "
                "Check the API keys in Settings.")
        job["debrid"]["provider"] = provider
        _save(job)

        deadline = time.time() + _DEBRID_MAX_WAIT
        last_state = ""
        stalled_polls = 0
        high_water = -1              # best progress seen, in whole percent
        while True:
            if event.is_set():
                raise _Cancelled()
            # Poll WITHOUT the magnet: the torrent is already queued, and
            # TorBox's magnet lookup would hit createtorrent on every tick.
            info = api.status_info(info_hash, provider=prefer)
            state = info["state"]
            progress = info["progress"]
            prov = info["provider"] or prefer \
                or job["debrid"].get("provider") or ""
            if prov and prov != job["debrid"].get("provider"):
                job["debrid"]["provider"] = prov
            # Seeds/peers/ETA ride along for the card and for the stall rule.
            job["debrid"]["torrent"] = {
                "state": state,
                "progress": progress,
                "provider": prov,
                "seeds": info["seeds"],
                "peers": info["peers"],
                "eta": info["eta"],
                "downloadState": info["downloadState"],
                "transferId": info["transferId"],
                "name": info["name"],
            }
            if state == "cached":
                break
            if state == "error":
                raise ValueError(
                    "Your debrid account reported an error for this torrent. "
                    "Try another release."
                )
            label = debrid.PROVIDER_LABELS.get(prov, "your debrid account")
            job["progress"] = max(0.0, min(0.98, float(progress or 0) / 100.0))
            bits = [f"{int(progress or 0)}%"]
            if info["seeds"] is not None:
                bits.append(f'{info["seeds"]} seed'
                            f'{"s" if info["seeds"] != 1 else ""}')
            if info["peers"] is not None:
                bits.append(f'{info["peers"]} peer'
                            f'{"s" if info["peers"] != 1 else ""}')
            job["stage"] = f"Waiting for {label} — " + " · ".join(bits)
            if state == "stalled":
                job["message"] = ("The provider cannot find anyone to "
                                  "download from — try a cached release.")
            elif (info["seeds"] == 0
                  and int(progress or 0) == 0):
                job["message"] = ("The provider has not found any seeds for "
                                  "this release yet.")
            else:
                job["message"] = ("The provider is fetching the torrent. "
                                  "Download starts automatically when it is "
                                  "ready.")
            # A dead torrent is dead whether TorBox calls it "stalled",
            # "checking" or "downloading" — the NUMBERS are the signal.
            # The old rule counted only literal "stalled" at exactly 0%,
            # so a transfer frozen at "0% · 0 seeds" (or at 29% with no
            # seeds) waited out the six-hour deadline instead of failing.
            progress_now = int(progress or 0)
            if (state in ("queued", "checking", "downloading", "stalled")
                    and info["seeds"] == 0 and progress_now <= high_water):
                stalled_polls += 1
            else:
                stalled_polls = 0
            high_water = max(high_water, progress_now)
            if state != last_state:
                last_state = state
                _save(job)
            # Checking/queued can legitimately take a while on a big
            # release before peers show up; downloading/stalled cannot
            # idle for long. Give the first pair three times the window.
            stall_limit = _DEBRID_STALL_LIMIT * (
                3 if state in ("queued", "checking") else 1)
            if stalled_polls >= stall_limit:
                raise ValueError(
                    f"{label} is stalled with no seeds for this release "
                    f"(stuck at {progress_now}%). Remove this job and pick "
                    "another one — the Links view shows which releases are "
                    "cached.")
            if time.time() > deadline:
                raise ValueError(
                    "The provider did not finish fetching this torrent in "
                    "time. Press Resume to keep waiting.")
            time.sleep(_DEBRID_POLL_SECONDS)

        job["stage"] = "Reading the file list"
        job["progress"] = 0.99
        _save(job)
        # Stremio releases are film/TV containers: the video file IS the
        # track (ffmpeg extracts the audio in prepare), and a season pack
        # must be pinned to the episode the user picked.
        include_video = str(job.get("source") or "") == "stremio"
        provider, tracks = api.resolve_tracks(
            info_hash, magnet, include_video=include_video)
        if include_video:
            tracks = stremio_source.pick_file(
                str((job.get("debrid") or {}).get("file_name") or ""), tracks)
        if not tracks:
            raise ValueError(
                "The provider has the torrent but lists no playable file."
                if include_video else
                "The provider has the torrent but lists no audio files.")

        chapters = sources.chapters_from_tracks(tracks)
        job["chapters"] = [
            {
                "index": chapter["index"],
                "title": chapter["title"],
                "duration": chapter["duration"],
                "size": chapter["size"],
                "url": "",
                "fileName": chapter["fileName"],
                "rawName": _raw_name(chapter["index"], chapter["title"],
                                     chapter["fileName"]),
                **({"debrid": chapter["debrid"]}
                   if chapter.get("debrid") else {}),
            }
            for chapter in chapters
        ]
        job["debrid"].update({"provider": provider, "state": "cached"})
        job["downloaded"] = []
        job["progress"] = 0.0
        job["stage"] = f"Found {len(chapters)} chapters"
        _save(job)
        _download_worker(job_id)

    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:  # noqa: BLE001
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Debrid fetch failed"
        _save(job)


def _wait_for_debrid_pick(pick: dict, detail: dict, job: dict, event,
                          *, label: str, position: int, total: int) -> list[dict]:
    """Resolve one uncached torrent pick inside a compilation.

    A single-torrent card waits in `_debrid_worker`; inside a basket the wait
    has to happen inline, one pick at a time, so a YouTube read-along can sit
    next to an episode the provider is still fetching. Returns the chapter
    list (debrid blocks, no URLs) for the rest of the compile to download.
    """
    api = debrid.Debrid.from_config()
    if not api.configured():
        raise ValueError(
            "This pick needs a TorBox or Premiumize key. Add one in Settings.")
    meta = detail.get("debrid") or {}
    info_hash = str(meta.get("infoHash") or "")
    magnet = str(meta.get("magnet") or "")
    prefer = str(meta.get("prefer") or "")
    if not info_hash or not magnet:
        raise ValueError("that release carries no torrent information.")

    # Keep the wait inside this pick's slice of the look-up band, and report
    # the provider's percentage so a season fetch is not a frozen bar.
    base = 0.02 + 0.04 * (position - 1) / max(1, total)
    span = 0.04 / max(1, total)

    def stage(text: str, fraction: float = 0.0) -> None:
        job["stage"] = f"{label[:40]} — {text}"
        job["progress"] = min(0.06, base + span * max(0.0, min(1.0, fraction)))
        _save(job)

    stage("adding the torrent")
    provider = api.add_first(magnet, provider=prefer)
    if not provider:
        if prefer:
            label = debrid.PROVIDER_LABELS.get(prefer, prefer)
            raise ValueError(f"{label} did not accept this torrent.")
        raise ValueError("neither TorBox nor Premiumize accepted this torrent.")
    name = debrid.PROVIDER_LABELS.get(provider, "your debrid account")

    deadline = time.time() + _DEBRID_MAX_WAIT
    stalled_polls = 0
    high_water = -1
    while True:
        if event.is_set():
            raise _Cancelled()
        info = api.status_info(info_hash, provider=prefer)
        state = info["state"]
        percent = float(info.get("progress") or 0)
        if state == "cached":
            break
        if state == "error":
            raise ValueError("your debrid account reported an error for this torrent.")
        stage(f"waiting for {name} — {int(percent)}%", percent / 100.0)
        # Same rule as _debrid_worker: no seeds + no movement = dead,
        # whatever the provider calls the state.
        if (state in ("queued", "checking", "downloading", "stalled")
                and info.get("seeds") == 0 and int(percent) <= high_water):
            stalled_polls += 1
        else:
            stalled_polls = 0
        high_water = max(high_water, int(percent))
        stall_limit = _DEBRID_STALL_LIMIT * (
            3 if state in ("queued", "checking") else 1)
        if stalled_polls >= stall_limit:
            raise ValueError(f"{name} is stalled with no seeds for this release "
                             f"(stuck at {int(percent)}%).")
        if time.time() > deadline:
            raise ValueError(f"{name} did not finish fetching this torrent in time.")
        time.sleep(_DEBRID_POLL_SECONDS)

    stage("reading the file list")
    include_video = pick["source"] == "stremio"
    _provider, tracks = api.resolve_tracks(info_hash, magnet, include_video=include_video)
    if include_video:
        tracks = stremio_source.pick_file(str(meta.get("file_name") or ""), tracks)
        parsed = stremio_source.parse_id(pick["id"])
        if len(tracks) > 1 and parsed.get("episode"):
            # pick_file falls back to the whole listing; for an episode that
            # would silently put thirteen files on the card instead of one.
            raise ValueError("could not pin this episode to a single file in that release.")
    chapters = sources.chapters_from_tracks(tracks)
    if not chapters:
        raise ValueError("that torrent lists no playable file.")
    return chapters


def _chapter_url(chapter: dict) -> str:
    """The URL to fetch for one chapter.

    LibriVox/archive chapters carry theirs. Debrid chapters carry provider
    ids and get a link minted NOW: TorBox's links expire, and a job may
    resume days after it was created.
    """
    meta = chapter.get("debrid") or {}
    if not meta:
        return str(chapter.get("url") or "")
    return debrid.Debrid.from_config().play_url(meta)


def _refresh_debrid_chapters(job: dict) -> bool:
    """Re-read the torrent's file list after the provider re-created it.

    TorBox file ids embedded in a job go stale when the transfer is
    deleted and re-added (a job can sit for days). requestdl still mints
    a link, but the CDN answers 400 for every file — the failure seen in
    the Ralph S. Mouse / Dr. Seuss jobs. Matching the files back by name
    gives the current tid/fid without touching what is already on disk.
    """
    meta = job.get("debrid") or {}
    info_hash = str(meta.get("infoHash") or "")
    magnet = str(meta.get("magnet") or "")
    if not info_hash or not magnet:
        return False
    try:
        provider, tracks = debrid.Debrid.from_config().resolve_tracks(
            info_hash, magnet)
    except Exception as exc:  # noqa: BLE001 - a refresh is best-effort
        log.warning("jobs: refresh of %s failed: %s", info_hash[:8], exc)
        return False
    if not tracks:
        return False

    by_name = {}
    for track in tracks:
        name = str(track.get("name") or "").rsplit("/", 1)[-1]
        if name:
            by_name[name] = track
    changed = False
    for chapter in job.get("chapters") or []:
        current = chapter.get("debrid")
        if not current:
            continue
        name = str(chapter.get("fileName") or "").rsplit("/", 1)[-1]
        track = by_name.get(name)
        if not track:
            continue
        fresh = {
            "provider": track.get("provider") or provider,
            "tid": str(track.get("tid") or ""),
            "fid": str(track.get("fid") or ""),
            "url": str(track.get("url") or ""),
        }
        if any(current.get(key) != value for key, value in fresh.items()):
            current.update(fresh)
            changed = True
    if changed:
        _save(job)
        log.info("jobs: re-bound %s to the provider's current file ids",
                 info_hash[:8])
    return changed


def _split_m4b_chapter(raw_dir: Path, chapter: dict, source_path: Path, event) -> Path:
    """Produce one marker chapter's MP3 from its source M4B.

    An interrupted ffmpeg used to leave a partial file at the final name;
    the next run saw the file and skipped the cut, so the card silently
    carried a broken chapter. Encode into a temporary name and only swap
    it in on success, and re-cut an existing file whose length does not
    match the marker.
    """
    destination = raw_dir / _raw_name(
        chapter["index"], chapter["title"], source_path.name, ext=".mp3")
    expected = float(chapter.get("duration") or 0)
    valid = False
    if destination.exists() and destination.stat().st_size > 100_000:
        try:
            actual = float(audio.probe(str(destination)).get("duration") or 0)
            valid = expected <= 0 or abs(actual - expected) <= max(5.0, expected * 0.02)
        except Exception:  # noqa: BLE001 - unreadable output means re-cut
            valid = False
    if not valid:
        tmp = destination.with_name(destination.stem + ".tmp" + destination.suffix)
        tmp.unlink(missing_ok=True)
        try:
            audio.to_mp3(
                source_path, tmp, bitrate="192k", loudnorm=False,
                start=chapter.get("start") or 0.0,
                duration=chapter.get("duration"),
                should_stop=event.is_set,
            )
            tmp.replace(destination)
        finally:
            tmp.unlink(missing_ok=True)
    return destination


def _expand_marker_chapters(job: dict, raw_dir: Path, event) -> None:
    """Turn a downloaded single-file M4B into its embedded chapters.

    Torrent releases are often one .m4b for a 20-hour book. The prepare
    step already knows how to cut marker chapters, but only from files the
    local-import path pre-cut — so do that cut here, producing exactly the
    intermediate shape `_local_prepare_worker` produces.

    Resumable: the expanded chapter list is saved before the first cut, so
    a later run only re-cuts missing or partial MP3s instead of treating
    the already-expanded chapters as downloads with no URL.
    """
    chapters = job.get("chapters") or []
    if not chapters:
        return

    if not job.get("chaptersExpanded"):
        expanded: list[dict] = []
        found_markers = False
        for chapter in chapters:
            path = raw_dir / (chapter.get("rawName") or "")
            if not path.exists() or path.suffix.lower() not in (".m4b", ".m4a"):
                expanded.append(chapter)
                continue
            try:
                markers = audio.probe_chapters(path)
            except Exception:  # noqa: BLE001 - no markers is the common case
                markers = []
            if len(markers) < 2:
                expanded.append(chapter)
                continue
            found_markers = True
            for marker in markers:
                expanded.append({
                    "index": len(expanded) + 1,
                    "title": marker.get("title") or f"Chapter {len(expanded) + 1}",
                    "duration": marker.get("duration") or 0.0,
                    "size": 0,
                    "url": "",
                    "fileName": chapter.get("fileName") or path.name,
                    "rawName": chapter.get("rawName") or path.name,
                    "start": marker.get("start") or 0.0,
                    "splitFrom": path.name,
                })
        if not found_markers:
            return

        for number, chapter in enumerate(expanded, start=1):
            chapter["index"] = number
        job["chapters"] = expanded
        job["chaptersExpanded"] = True
        job["stage"] = f"Splitting the M4B into {len(expanded)} chapters"
        job["downloaded"] = []
        _save(job)
        chapters = expanded

    marker_chapters = [chapter for chapter in chapters if chapter.get("splitFrom")]
    if not marker_chapters:
        return

    # One encode at a time, like every other ffmpeg call.
    with _encode_gate:
        for chapter in chapters:
            if event.is_set():
                raise _Cancelled()
            start = chapter.get("start")
            if start is None:
                continue
            source_path = raw_dir / str(chapter.get("splitFrom") or chapter.get("rawName") or "")
            if not source_path.is_file():
                continue
            destination = _split_m4b_chapter(raw_dir, chapter, source_path, event)
            chapter["rawName"] = destination.name

    job["downloaded"] = [chapter["index"] for chapter in chapters]
    _save(job)


def _download_worker(job_id: str) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    chapters = job.get("chapters") or []
    total_bytes = sum(int(c.get("size") or 0) for c in chapters) or 1

    try:
        job["status"] = "downloading"
        job["stage"] = f"Downloading {len(chapters)} chapters"
        job["message"] = ""
        job["error"] = None
        _save(job)

        if job.get("chaptersExpanded"):
            # The source M4B was downloaded and expanded by an earlier run
            # that stopped while cutting the marker MP3s. Finish the cuts
            # and move on to prepare; there is nothing left to download.
            job["stage"] = f"Splitting the M4B into {len(chapters)} chapters"
            _save(job)
            _expand_marker_chapters(job, _job_dir(job_id) / "raw", event)
            job["progress"] = 1.0
            job["stage"] = "Downloaded"
            job["status"] = "downloaded"
            _save(job)
            _prepare_worker(job_id)
            return

        session = requests.Session()
        session.headers.update({"User-Agent": sources.user_agent()})
        done = set(job.get("downloaded") or [])
        transferred = sum(
            int(c.get("size") or 0) for c in chapters if c["index"] in done
        )

        for chapter in chapters:
            if event.is_set():
                raise _Cancelled()
            destination = _job_dir(job_id) / "raw" / chapter.get(
                "rawName", _raw_name(chapter["index"], chapter["title"], chapter["fileName"])
            )
            expected = int(chapter.get("size") or 0)
            if chapter["index"] in done and destination.exists():
                if not expected or abs(destination.stat().st_size - expected) < 2048:
                    continue

            job["stage"] = f"Downloading {chapter['index']}/{len(chapters)} — {chapter['title'][:48]}"
            _save(job)

            try:
                if chapter.get("epic"):
                    # Epic audio is HLS / per-page clips, not a file URL:
                    # src/epic.py fetches the pieces and joins them.
                    base = transferred

                    def _epic_progress(done_bytes, total_bytes, base=base):
                        job["message"] = "%s of ~%s" % (
                            human_size(base + done_bytes),
                            human_size(base + total_bytes))
                        _save(job)

                    epic_client.client().download_chapter(
                        chapter, destination,
                        progress=_epic_progress,
                        cancelled=event.is_set)
                else:
                    try:
                        _fetch_track(session, chapter, destination, event, job,
                                     byte_offset=transferred, total_bytes=total_bytes)
                    except Exception:
                        # A stale provider file id fails every retry the same
                        # way. Re-resolve the torrent once, then try again with
                        # the provider's current ids.
                        if not (chapter.get("debrid")
                                and _refresh_debrid_chapters(job)):
                            raise
                        _fetch_track(session, chapter, destination, event, job,
                                     byte_offset=transferred, total_bytes=total_bytes)
            except epic_client.Cancelled:
                raise _Cancelled()
            except _Cancelled:
                raise
            except Exception as exc:
                raise ValueError(
                    "Download failed for %s: %s"
                    % (chapter.get("title") or chapter.get("fileName"), exc)
                ) from exc

            done.add(chapter["index"])
            job["downloaded"] = sorted(done)
            transferred += destination.stat().st_size if destination.exists() else 0
            job["progress"] = min(0.99, transferred / total_bytes)
            _save(job)

        job["progress"] = 1.0
        job["stage"] = "Downloaded"
        job["status"] = "downloaded"
        _save(job)
        _expand_marker_chapters(job, _job_dir(job_id) / "raw", event)
        _prepare_worker(job_id)

    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Download failed"
        _save(job)


def _fetch_file(session, url: str, destination: Path, event, job, *, byte_offset=0, total_bytes=1,
                on_fraction=None) -> None:
    partial = destination.with_suffix(destination.suffix + ".part")
    resume_from = partial.stat().st_size if partial.exists() else 0
    headers = {"Range": f"bytes={resume_from}-"} if resume_from else {}
    try:
        with session.get(url, stream=True, timeout=90, headers=headers) as response:
            if response.status_code == 416:  # already complete
                partial.replace(destination)
                return
            response.raise_for_status()
            # A 200 carrying a login/error page is the classic debrid failure
            # (expired link); refuse it instead of naming it chapter N.
            content_type = str(response.headers.get("Content-Type") or "").lower()
            if content_type.startswith("text/html"):
                raise ValueError(
                    "The source returned a web page instead of audio "
                    "(expired link or login wall).")
            mode = "ab" if resume_from and response.status_code == 206 else "wb"
            if mode == "wb":
                resume_from = 0
            # For a file on its own (a compile pick) the caller may want its
            # progress as a 0..1 fraction instead of overall job bytes.
            file_total = resume_from + int(response.headers.get("Content-Length") or 0)
            with partial.open(mode) as handle:
                for chunk in response.iter_content(chunk_size=1 << 18):
                    if event.is_set():
                        raise _Cancelled()
                    if chunk:
                        handle.write(chunk)
                        resume_from += len(chunk)
                        if on_fraction is not None:
                            on_fraction(min(0.99, resume_from / file_total)
                                        if file_total else 0.0)
                        job["progress"] = min(0.99, (byte_offset + resume_from) / total_bytes)
                        job["message"] = human_size(byte_offset + resume_from) + " of " + human_size(total_bytes)
        partial.replace(destination)
    except _Cancelled:
        raise
    except Exception:
        raise


# A debrid CDN link is cheap to replace and worthless once it misbehaves.
# TorBox's nexus CDN answers a freshly minted link with a bare 400 now and
# then — a whole season pack died at 6/13 on a link that served 206 two
# minutes later — so a refused download means "mint another and retry",
# not "throw away the card".
_RETRY_STATUSES = (400, 401, 403, 404, 408, 410, 425, 429,
                   500, 502, 503, 504)
_FETCH_ATTEMPTS = 5


def _fetch_track(session, chapter: dict, destination: Path, event, job, *,
                 byte_offset=0, total_bytes=1, on_fraction=None) -> None:
    """Download one chapter, re-minting its debrid link when refused.

    Non-debrid chapters only retry on transport errors and transient status
    codes: a plain 404 from archive.org is not going to heal.
    """
    debrid_chapter = bool(chapter.get("debrid"))
    for attempt in range(_FETCH_ATTEMPTS):
        if event.is_set():
            raise _Cancelled()
        try:
            _fetch_file(session, _chapter_url(chapter), destination, event, job,
                        byte_offset=byte_offset, total_bytes=total_bytes,
                        on_fraction=on_fraction)
            return
        except _Cancelled:
            raise
        except (requests.HTTPError, requests.ConnectionError,
                requests.Timeout, ValueError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            expired_page = isinstance(exc, ValueError) and "web page" in str(exc)
            retryable = (debrid_chapter or expired_page
                         or status in (408, 425, 429, 500, 502, 503, 504)
                         or isinstance(exc, (requests.ConnectionError,
                                             requests.Timeout)))
            if attempt == _FETCH_ATTEMPTS - 1 or not retryable or event.is_set():
                raise
            log.warning("fetch: %s refused (%s); minting a fresh link, try %d",
                        chapter.get("title") or destination.name,
                        status or type(exc).__name__, attempt + 2)
            time.sleep(5 * (attempt + 1))


class _Cancelled(Exception):
    pass


# --------------------------------------------------------------------------
# compile: many picks -> one card
# --------------------------------------------------------------------------
# The basket in the panel sends a list of picks. A YouTube video is fetched
# once and cut on its own chapter markers; an archive/LibriVox book adds its
# chapters as tracks. Everything then flows through the ordinary prepare pass
# — one encode per track, one cover, one card plan — so a card holding twenty
# five-minute stories costs the same work as one book.

_MAX_COMPILE_PICKS = 200
_COMPILE_SOURCES = ("youtube", "archive", "librivox", "stremio", "abb", "mam")
# These arrive as an info-hash + magnet. A cached one already has chapters;
# an uncached one is queued and waited for inside the compile, per pick.
_DEBRID_COMPILE_SOURCES = ("stremio", "abb", "mam")


def _clean_picks(items) -> list[dict]:
    """Normalise the browser's basket, dropping blanks and duplicates."""
    picks: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        source = str(raw.get("source") or "").strip()
        source_id = str(raw.get("id") or raw.get("sourceId") or "").strip()
        if not source or not source_id:
            continue
        if (source, source_id) in seen:
            continue
        seen.add((source, source_id))
        picks.append({
            "source": source,
            "id": source_id,
            "title": str(raw.get("title") or "").strip()[:200],
            "author": str(raw.get("author") or "").strip()[:120],
            "duration": float(raw.get("duration") or 0),
        })
    return picks


def create_compile(items, *, title: str = "", author: str = "",
                   options: dict | None = None) -> dict:
    """A job whose tracks come from several picks instead of one book."""
    picks = _clean_picks(items)
    if not picks:
        raise ValueError("Pick at least one item for the card.")
    if len(picks) > _MAX_COMPILE_PICKS:
        raise ValueError(
            f"That is {len(picks)} picks — keep it under {_MAX_COMPILE_PICKS}.")
    unknown = sorted({p["source"] for p in picks if p["source"] not in _COMPILE_SOURCES})
    if unknown:
        raise ValueError("Can't build a card from: " + ", ".join(unknown))

    label = (title or "").strip()
    if not label:
        first = picks[0]["title"] or picks[0]["source"].title()
        label = first if len(picks) == 1 else f"{first} + {len(picks) - 1} more"

    job_id = _unique_slug(label)
    folder = _job_dir(job_id)
    (folder / "raw").mkdir(parents=True, exist_ok=True)
    (folder / "audio").mkdir(parents=True, exist_ok=True)

    opts = dict(config.get("options", default={}) or {})
    opts.update(options or {})
    if len(picks) > 1:
        # One story's cover would misrepresent the other nineteen.
        opts["generatedCover"] = True

    picks_author = (author or "").strip()
    if not picks_author and len(picks) == 1:
        picks_author = picks[0]["author"]

    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "queued",
        "stage": "Waiting to collect the picks",
        "progress": 0.0,
        "message": "",
        "error": None,
        "kind": "compile",
        "source": picks[0]["source"] if len(picks) == 1 else "compile",
        "sourceId": picks[0]["id"] if len(picks) == 1 else "",
        "title": label,
        "author": picks_author,
        "narrator": "",
        "year": "",
        "license": "" if len(picks) == 1 else "Mixed sources",
        "licenseUrl": "",
        "detailUrl": "",
        "description": "",
        "coverRemote": "",
        "cover": "",
        "coverStamp": 0,
        "picks": picks,
        "skipped": [],
        "chapters": [],
        "downloaded": [],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "_downloadedBytes": 0,
    }
    with _lock:
        _jobs[job_id] = job
    _save(job)
    _spawn(job_id, _compile_worker)
    return job


def _compile_worker(job_id: str) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    picks = job.get("picks") or []
    raw_dir = _job_dir(job_id) / "raw"
    skipped: list[str] = []

    try:
        job["status"] = "fetching"
        job["error"] = None
        job["message"] = ""
        job["stage"] = f"Looking up {len(picks)} pick" + ("" if len(picks) == 1 else "s")
        job["progress"] = 0.02
        _save(job)

        # 1. Resolve every pick into tracks. A dead link in a twenty-story
        #    basket is reported and skipped; a single pick must fail loudly.
        chapters: list[dict] = []
        tasks: list[dict] = []
        for position, pick in enumerate(picks, start=1):
            if event.is_set():
                raise _Cancelled()
            label = pick["title"] or pick["id"]
            job["stage"] = f"Looking up {position}/{len(picks)} — {label[:44]}"
            job["progress"] = 0.02 + 0.04 * (position - 1) / max(1, len(picks))
            _save(job)
            # The look-up goes through the same throttled YouTube path as the
            # download, so a transient "format is not available" here must be
            # retried instead of failing the card on the first answer.
            detail = None
            for attempt in range(4):
                try:
                    detail = sources.item_detail(pick["source"], pick["id"])
                    break
                except Exception as exc:  # noqa: BLE001 - per-pick, reported below
                    if attempt == 3 or event.is_set():
                        if len(picks) == 1:
                            raise
                        # A basket used to drop a dead pick quietly, which
                        # shipped cards with a chapter missing. Fail instead.
                        raise ValueError(f"{label}: {exc}")
                    time.sleep(20 * (attempt + 1))
            piece_chapters = detail.get("chapters") or []
            if not piece_chapters and pick["source"] in _DEBRID_COMPILE_SOURCES:
                # Not cached yet — queue it and wait here, so one slow episode
                # does not need a card of its own.
                piece_chapters = _wait_for_debrid_pick(
                    pick, detail, job, event,
                    label=label, position=position, total=len(picks))
            if not piece_chapters:
                raise ValueError(f"{label}: that item has no audio in it.")
            if len(picks) == 1:
                # A lone pick keeps its own metadata: author, blurb, licence.
                for field in ("description", "license", "licenseUrl", "detailUrl",
                              "author", "narrator", "year"):
                    if detail.get(field):
                        job[field] = detail[field]
                job["coverRemote"] = detail.get("cover") or ""

            if pick["source"] == "youtube":
                task = {"kind": "youtube", "videoId": pick["id"],
                        "title": detail.get("title") or label,
                        "duration": float(detail.get("duration") or 0),
                        "tracks": []}
                tasks.append(task)
                for piece in piece_chapters:
                    track = {
                        "index": len(chapters) + 1,
                        "title": piece.get("title") or label,
                        "duration": float(piece.get("duration") or 0),
                        "size": int(piece.get("size") or 0),
                        "url": piece.get("url") or "",
                        "fileName": piece.get("fileName") or f"{pick['id']}.m4a",
                        "ytId": pick["id"],
                        "origin": detail.get("title") or label,
                        "rawName": "",      # filled when the video lands
                    }
                    if piece.get("start") is not None:
                        track["start"] = float(piece["start"])
                        track["splitFrom"] = piece.get("splitFrom") or track["origin"]
                    chapters.append(track)
                    task["tracks"].append(track)
            else:
                # A Stremio episode is one file in a season pack; the pick
                # carries S01E07 — Title, so the track is named for the
                # episode. An older basket may carry no title, so fall back to
                # the episode title the detail call just resolved.
                ep_label = label
                if pick["source"] == "stremio":
                    ep_label = (pick["title"] or "").strip() or \
                        str(detail.get("title") or "").strip() or label
                many = len(piece_chapters) > 1
                for piece in piece_chapters:
                    title = piece["title"]
                    if pick["source"] == "stremio" and ep_label:
                        title = f"{ep_label} — {title}" if many else ep_label
                    raw_name = _raw_name(len(chapters) + 1, title,
                                         piece.get("fileName") or "track.mp3")
                    track = {
                        "index": len(chapters) + 1,
                        "title": title,
                        "duration": float(piece.get("duration") or 0),
                        "size": int(piece.get("size") or 0),
                        "url": piece.get("url") or "",
                        "fileName": piece.get("fileName") or "",
                        "rawName": raw_name,
                        "origin": detail.get("title") or label,
                        **({"debrid": piece["debrid"]} if piece.get("debrid") else {}),
                    }
                    chapters.append(track)
                    tasks.append({"kind": "archive", "url": track["url"],
                                  "rawName": raw_name, "size": track["size"],
                                  "duration": track["duration"], "track": track})

        if not chapters:
            reason = "; ".join(skipped[:4]) or "no audio"
            raise ValueError(f"No audio could be read from those picks: {reason}")

        job["chapters"] = chapters
        job["skipped"] = skipped
        _save(job)

        # 2. Fetch. A video already on disk is not fetched again, which is
        #    what makes a paused compile resumable.
        total = max(1, len(tasks))
        done_indexes = set(job.get("downloaded") or [])
        session = requests.Session()
        session.headers.update({"User-Agent": sources.user_agent()})

        for position, task in enumerate(tasks, start=1):
            if event.is_set():
                raise _Cancelled()

            def advance(fraction, base=position - 1):
                job["progress"] = min(0.94, 0.06 + 0.86 * (base + fraction) / total)
                _save(job)

            if task["kind"] == "youtube":
                job["stage"] = f"Downloading {position}/{total} — {task['title'][:44]}"
                _save(job)
                # YouTube answers "format is not available" for a while when
                # several downloads run at once. That is a queue, not a dead
                # video, so give it a couple of tries before failing the card.
                for attempt in range(4):
                    try:
                        with _yt_gate:
                            result = youtube.download(
                                task["videoId"], raw_dir, event=event,
                                on_progress=lambda fraction, _label: advance(fraction),
                                index_label=task["title"])
                        break
                    except youtube.Cancel as exc:
                        raise _Cancelled() from exc
                    except ValueError:
                        if attempt == 3 or event.is_set():
                            raise
                        time.sleep(30 * (attempt + 1))
                for track in task["tracks"]:
                    track["rawName"] = result["path"].name
                    done_indexes.add(track["index"])
                if task["duration"]:
                    task["duration"] = result.get("duration") or task["duration"]
            else:
                destination = raw_dir / task["rawName"]
                expected = int(task["size"] or 0)
                if destination.exists() and destination.stat().st_size > 0:
                    done_indexes.add(task["track"]["index"])
                    continue
                job["stage"] = f"Downloading {position}/{total} — {task['track']['title'][:44]}"
                _save(job)
                # Debrid picks carry provider ids, not a URL: mint a fresh
                # link now, because TorBox's links expire between resumes.
                # _fetch_track mints another when the CDN refuses this one.
                _fetch_track(session, task["track"], destination, event, job,
                             byte_offset=0, total_bytes=max(1, expected),
                             on_fraction=advance)
                task["track"]["size"] = destination.stat().st_size
                done_indexes.add(task["track"]["index"])

            job["downloaded"] = sorted(done_indexes)
            job["progress"] = min(0.94, 0.06 + 0.86 * position / total)
            _save(job)

        job["status"] = "downloaded"
        job["progress"] = 0.95
        job["stage"] = f"Collected {len(chapters)} tracks"
        job["message"] = ""
        _save(job)
        _prepare_worker(job_id)

    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:  # noqa: BLE001 - reported in the queue
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Collecting failed"
        _save(job)


# --------------------------------------------------------------------------
# prepare
# --------------------------------------------------------------------------

def _prepare_worker(job_id: str) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    options = job.get("options") or {}
    bitrate = options.get("mp3Bitrate") or "128k"
    loudnorm = bool(options.get("loudnorm", True))
    target_lufs = float(options.get("loudnormTarget") or -16.0)

    try:
        # Mark the job as active before waiting for an encode slot. Otherwise
        # a restart while queued behind other encodes leaves it looking like a
        # completed "downloaded" job with no tracks, and no Resume button.
        job["status"] = "preparing"
        job["stage"] = "Waiting to prepare audio"
        job["error"] = None
        _save(job)
        with _encode_gate:
            job["status"] = "preparing"
            _save(job)

            raw_dir = _job_dir(job_id) / "raw"
            out_dir = _job_dir(job_id) / "audio"
            if out_dir.exists():
                for stale in out_dir.glob("*.mp3"):
                    stale.unlink(missing_ok=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            raw_files = {p.name: p for p in raw_dir.iterdir() if p.is_file()}
            pieces = []
            for chapter in job["chapters"]:
                name = chapter.get("rawName") or _raw_name(
                    chapter["index"], chapter["title"], chapter["fileName"]
                )
                source_path = raw_files.get(name)
                if not source_path:
                    # Filename changed between runs; fall back to the index prefix.
                    prefix = f"{chapter['index']:04d} - "
                    match = next((p for n, p in raw_files.items() if n.startswith(prefix)), None)
                    source_path = match
                if not source_path:
                    raise FileNotFoundError(f"Missing download for chapter {chapter['index']}")
                # Raw files are already one-per-chapter, so any offset recorded
                # for an M4B split has been consumed by now.
                piece = {key: value for key, value in chapter.items() if key != "start"}
                piece["path"] = str(source_path)
                pieces.append(piece)

            # Torrent listings carry no per-file duration, so probe the raw
            # before splitting: the 60-minute-per-track rule and the progress
            # bar both need real numbers. Archive/local jobs arrive with one.
            for piece in pieces:
                if float(piece.get("duration") or 0) <= 0:
                    try:
                        piece["duration"] = float(
                            audio.probe(piece["path"])["duration"] or 0)
                    except Exception:  # noqa: BLE001 - probe is best-effort
                        piece["duration"] = 0.0

            # Split anything longer than Yoto's 60-minute per-track limit.
            expanded = []
            for piece in pieces:
                for part in audio.split_long_chapters([piece]):
                    expanded.append(part)

            job["stage"] = f"Preparing {len(expanded)} tracks"
            _save(job)

            # Cover first: every track embeds it, and generating it later would
            # mean re-tagging the whole book.
            cover_path = _ensure_cover(job_id, job)

            prepared = []
            total_duration = sum(float(p.get("duration") or 0) for p in expanded) or 1
            elapsed = 0.0
            for index, piece in enumerate(expanded, start=1):
                if event.is_set():
                    raise _Cancelled()
                title = piece.get("title") or f"Track {index}"
                out_name = f"{index:04d} - {safe_filename(title, 80)}.mp3"
                out_path = out_dir / out_name
                job["stage"] = f"Encoding {index}/{len(expanded)} — {title[:48]}"
                job["message"] = ""

                def progress(fraction, seconds, base=elapsed, total=total_duration):
                    job["progress"] = min(0.99, (base + seconds) / total)
                    _save(job)

                audio.to_mp3(
                    piece["path"],
                    out_path,
                    bitrate=bitrate,
                    loudnorm=loudnorm,
                    target_lufs=target_lufs,
                    start=piece.get("start"),
                    duration=piece["duration"] if piece.get("splitFrom") else None,
                    on_progress=progress,
                    should_stop=event.is_set,
                )
                # A wordless page in a Read-to-Me book encodes to a silent
                # clip, and Yoto's transcoder never finishes one. Keep the
                # page's slot and icon but give it a faint, non-silent body.
                if (piece.get("epic", {}).get("kind") == "rtm-page"
                        and audio.max_volume(out_path) < -60.0):
                    audio.write_quiet_placeholder(
                        out_path,
                        duration=max(6.0, float(piece.get("duration") or 0)),
                        bitrate=bitrate,
                    )
                probe = audio.probe(out_path)
                duration = probe["duration"] or float(piece.get("duration") or 0)
                elapsed += float(piece.get("duration") or 0)

                audio.write_tags(
                    out_path,
                    title=title,
                    album=job["title"],
                    artist=job.get("author") or "",
                    album_artist=job.get("author") or "",
                    track=index,
                    total=len(expanded),
                    comment=f"{job.get('license') or 'Public domain'} — {job.get('detailUrl') or ''}".strip(" —"),
                    cover_path=cover_path,
                )
                prepared.append(
                    {
                        "number": index,
                        "title": title,
                        "file": out_name,
                        "duration": duration,
                        "size": out_path.stat().st_size,
                        "channels": probe["channels"] or 1,
                        "format": "mp3",
                        "ytId": piece.get("ytId") or "",
                        "origin": piece.get("origin") or "",
                    }
                )
                _save(job)

            # A truncated upstream download can still encode "successfully"
            # into a near-silent stub (a 7-minute track weighing 100 KB).
            # That is a failed download, not a track to quietly leave out —
            # say which source was short and fail the card.
            MIN_MB_PER_MIN = 0.15
            for track in prepared:
                minutes = max(track["duration"] / 60.0, 0.02)
                if track["size"] / minutes < MIN_MB_PER_MIN * 1024 * 1024:
                    raise ValueError(
                        f"{track['title']}: only {round(track['size'] / 1024)} KB "
                        f"for {round(track['duration'] / 60, 1)} min — the source "
                        f"download was cut short. Resume to fetch it again.")

            job["tracks"] = prepared
            cards = audio.plan_cards(prepared)
            job["cards"] = cards
            job["duration"] = sum(t["duration"] for t in prepared)
            job["size"] = sum(t["size"] for t in prepared)

            job["stage"] = "Making cover art"
            _save(job)
            cover_path = _ensure_cover(job_id, job)
            job["cover"] = cover_path.name if cover_path else ""
            job["coverStamp"] = int(time.time())

            _write_manifest(job)
            job["status"] = "ready"
            job["stage"] = "Ready to publish"
            job["progress"] = 1.0
            job["message"] = ""
            _save(job)

            if not bool(options.get("keepRaw", True)):
                shutil.rmtree(raw_dir, ignore_errors=True)

    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Prepare failed"
        _save(job)


def _ensure_cover(job_id: str, job: dict) -> Path | None:
    dest = _job_dir(job_id) / "cover.jpg"
    options = job.get("options") or {}
    if bool(options.get("regenerateCover")) or not dest.exists():
        ok = False
        # A compilation is about the card, not about one of its picks, so it
        # asks for a generated cover instead of borrowing a story's artwork.
        if not bool(options.get("generatedCover")):
            if job.get("coverRemote"):
                ok = art.download_cover(job["coverRemote"], dest)
            if not ok:
                raw_dir = _job_dir(job_id) / "raw"
                first = next(iter(sorted(raw_dir.glob("*"))), None) if raw_dir.exists() else None
                if first:
                    ok = art.extract_embedded_cover(first, dest)
        if not ok:
            art.generate_cover(
                job.get("title") or "Audiobook",
                job.get("author") or "",
                dest,
                subtitle="RECORDING" if job.get("source") == "recording" else "AUDIOBOOK",
                seed=job.get("title") or "",
            )
    return dest if dest.exists() else None


def _write_manifest(job: dict) -> None:
    manifest = {
        "title": job.get("title"),
        "author": job.get("author"),
        "narrator": job.get("narrator"),
        "year": job.get("year"),
        "source": job.get("source"),
        "sourceId": job.get("sourceId"),
        "detailUrl": job.get("detailUrl"),
        "license": job.get("license"),
        "licenseUrl": job.get("licenseUrl"),
        "duration": job.get("duration"),
        "durationText": _duration_text(job.get("duration")),
        "size": job.get("size"),
        "chapters": [
            {"number": t["number"], "title": t["title"], "file": f"audio/{t['file']}",
             "duration": t["duration"], "size": t["size"]}
            for t in job.get("tracks") or []
        ],
        "cards": [
            {
                "index": card["index"],
                "tracks": [{"number": t["number"], "title": t["title"]} for t in card["tracks"]],
                "duration": card["duration"],
                "size": card["size"],
            }
            for card in job.get("cards") or []
        ],
        "generated": _now(),
    }
    path = _job_dir(job["id"]) / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    job["manifest"] = manifest


def _duration_text(seconds) -> str:
    seconds = int(round(float(seconds or 0)))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


# --------------------------------------------------------------------------
# display icons (the 16x16 pictures on the player screen)
# --------------------------------------------------------------------------

def icon_path(job_id: str, card_index: int, number: int) -> Path:
    return _job_dir(job_id) / "icons" / f"ch-{int(card_index)}-{int(number)}.png"


def _card_track(job: dict, card_index: int, number: int) -> tuple[dict, dict]:
    card = next((c for c in job.get("cards") or [] if c.get("index") == int(card_index)), None)
    if card is None:
        raise ValueError("No such card.")
    track = next((t for t in card.get("tracks") or [] if t.get("number") == int(number)), None)
    if track is None:
        raise ValueError("No such chapter.")
    return card, track


def save_icon(job_id: str, card_index: int, number: int, data: bytes) -> dict:
    """Store one chapter's 16x16 PNG and mark it for upload on next publish."""
    if not data:
        raise ValueError("The icon was empty.")
    if len(data) > MAX_ICON_BYTES:
        raise ValueError("That image is too large for a 16×16 icon.")
    try:
        import io

        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # Pillow raises a zoo of exception types
        raise ValueError("That file is not a readable image.") from exc
    if (image.format or "").upper() != "PNG":
        raise ValueError("Pixel icons must be PNG files.")
    if image.size != (ICON_PX, ICON_PX):
        raise ValueError(f"Pixel icons must be exactly {ICON_PX}×{ICON_PX} pixels.")
    # Normalise to 32-bit RGBA: Yoto wants an alpha channel, and the browser
    # canvas can hand us RGB when every pixel is opaque.
    buffer = io.BytesIO()
    image.convert("RGBA").save(buffer, "PNG", optimize=True)
    payload = buffer.getvalue()
    if len(payload) > MAX_ICON_BYTES:
        raise ValueError("That image is too large for a 16×16 icon.")

    job = get(job_id)
    _card, track = _card_track(job, card_index, number)
    dest = icon_path(job_id, card_index, number)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    with _lock:
        track["icon"] = f"icons/{dest.name}"
        track["iconStamp"] = int(time.time() * 1000)
        # The pixels changed, so any icon uploaded for the old pixels must be
        # re-uploaded rather than reused.
        track.pop("iconMediaId", None)
        _save(job)
    return public_job(job)


def remove_icon(job_id: str, card_index: int, number: int) -> dict:
    job = get(job_id)
    _card, track = _card_track(job, card_index, number)
    with _lock:
        try:
            icon_path(job_id, card_index, number).unlink()
        except OSError:
            pass
        track.pop("icon", None)
        track.pop("iconStamp", None)
        track.pop("iconMediaId", None)
        _save(job)
    return public_job(job)


# --------------------------------------------------------------------------
# editing a card before (re)publishing
# --------------------------------------------------------------------------

MAX_COVER_BYTES = 24 * 1024 * 1024


def update_meta(job_id: str, *, title: str | None = None,
                author: str | None = None) -> dict:
    """Rename the card. Takes effect on the next publish/update."""
    job = get(job_id)
    with _lock:
        if title is not None:
            clean = " ".join(str(title).split())
            if not clean:
                raise ValueError("A card needs a title.")
            job["title"] = clean[:200]
        if author is not None:
            job["author"] = " ".join(str(author).split())[:160]
        _save(job)
    return public_job(job)


def rename_track(job_id: str, card_index: int, number: int, title: str) -> dict:
    """Rename one chapter. The card and the job share the track dict."""
    clean = " ".join(str(title).split())
    if not clean:
        raise ValueError("A chapter needs a title.")
    job = get(job_id)
    _card, track = _card_track(job, card_index, number)
    with _lock:
        track["title"] = clean[:200]
        _save(job)
    return public_job(job)


def _cover_payload(data: bytes) -> bytes:
    if not data:
        raise ValueError("No image was received.")
    if len(data) > MAX_COVER_BYTES:
        raise ValueError("That image is too large for a cover.")
    try:
        import io

        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - any decode failure is the same
        raise ValueError("That file is not an image this app can read.") from exc
    # The printed cover is square and the Yoto app crops from the middle, so
    # normalise once here instead of letting each viewer decide.
    image = image.convert("RGB")
    width, height = image.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    image = image.crop((left, top, left + side, top + side)).resize(
        (1000, 1000), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92, optimize=True)
    return out.getvalue()


def _bump_cover(job: dict) -> None:
    with _lock:
        job["cover"] = "cover.jpg"
        job["coverStamp"] = int(time.time() * 1000)
        # New pixels need a fresh Yoto upload; the old mediaUrl is stale.
        job.pop("coverMediaUrl", None)
        _save(job)


def save_cover(job_id: str, data: bytes) -> dict:
    """Store an uploaded cover image (cropped square, 1000 px JPEG)."""
    job = get(job_id)
    payload = _cover_payload(data)
    folder = _job_dir(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "cover.jpg"
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    _bump_cover(job)
    return public_job(job)


def generate_cover(job_id: str) -> dict:
    """Replace the cover with a clean typographic one from the card title."""
    job = get(job_id)
    dest = _job_dir(job_id) / "cover.jpg"
    art.generate_cover(job.get("title") or "Audiobook",
                       job.get("author") or "", dest=dest,
                       subtitle="MICHAEL YOTO MAKER")
    _bump_cover(job)
    return public_job(job)


# --------------------------------------------------------------------------
# publish
# --------------------------------------------------------------------------

def publish(job_id: str, *, card_index: int | None = None) -> dict:
    job = get(job_id)
    if job.get("status") not in ("ready", "published", "error"):
        raise ValueError("Prepare the job first.")
    cards = job.get("cards") or []
    if not cards:
        raise ValueError("Nothing prepared to publish.")

    selected = [c for c in cards if card_index is None or c["index"] == card_index]
    job.pop("interruptedFrom", None)
    job["status"] = "publishing"
    job["stage"] = "Uploading to Yoto"
    job["error"] = None
    job["progress"] = 0.0
    _save(job)
    _spawn(job_id, lambda jid: _publish_worker(jid, selected))
    return job


def _publish_worker(job_id: str, cards: list[dict]) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    client = yoto.YotoClient()
    audio_dir = _job_dir(job_id) / "audio"
    multi = len(job.get("cards") or []) > 1

    try:
        # A card that already exists on Yoto only needs its icons updated; its
        # audio is already uploaded and the shas are still valid.
        total_tracks = sum(1 for c in cards for t in c["tracks"] if not t.get("sha"))
        done = 0
        published_ids = []

        # The printable cover is also the card artwork newer players and the
        # Yoto app can show. It is optional: a failed image upload must not
        # block a card whose audio is ready.
        cover_url = ""
        cover_file = _job_dir(job_id) / "cover.jpg"
        if cover_file.is_file():
            try:
                cover_url = client.upload_cover(cover_file)
                job["coverMediaUrl"] = cover_url
                _save(job)
            except Exception as exc:  # noqa: BLE001 - artwork is best-effort
                log.warning("cover upload failed for %s: %s", job_id, exc)

        for card in cards:
            # A card linked by its five-character id is an update too, even
            # when an older job never stored the long contentId.
            updating = bool(card.get("contentId") or card.get("cardId"))
            if event.is_set():
                raise _Cancelled()

            # Icons are tiny and content-addressed; upload_icon() reuses the
            # mediaId for a PNG it has seen before.
            for track in card["tracks"]:
                icon = track.get("icon")
                if not icon:
                    continue
                icon_file = _job_dir(job_id) / icon
                if not icon_file.is_file():
                    continue
                job["stage"] = f"Uploading icons — {track['title'][:44]}"
                _save(job)
                track["iconMediaId"] = client.upload_icon(
                    icon_file,
                    name=f"{job_id}-{card.get('index', 1)}-{track.get('number', 1)}",
                )
                _save(job)

            for track in card["tracks"]:
                if event.is_set():
                    raise _Cancelled()
                if track.get("sha"):
                    # Already on Yoto (a previous publish). Reuse the media id.
                    continue
                job["stage"] = f"Uploading {done + 1}/{total_tracks} — {track['title'][:44]}"
                _save(job)
                path = audio_dir / track["file"]
                result = client.upload_track(path, should_stop=event.is_set)
                track["sha"] = result["sha"]
                track["channels"] = result.get("channels") or track.get("channels") or 1
                if result.get("duration"):
                    track["duration"] = result["duration"]
                done += 1
                job["progress"] = done / max(1, total_tracks) * 0.9
                _save(job)

            if not total_tracks:
                job["progress"] = max(job.get("progress") or 0.0, 0.85)

            job["stage"] = ("Updating the card in your library" if updating
                            else "Creating the card in your library")
            _save(job)
            title = job["title"] if not multi else f"{job['title']} — Card {card['index']} of {len(job['cards'])}"
            payload = yoto.build_content_payload(
                title, [card], job.get("manifest") or job, cover_url=cover_url)
            if updating:
                # POST /content updates in place when it is given the card's
                # five-character id, which keeps the physical card bound to the
                # same playlist. The 26-character contentId is a different
                # thing and is rejected by the API.
                card_id = card.get("cardId") or client.find_card_id(title)
                if not card_id:
                    raise yoto.YotoError(
                        f"Could not find the Yoto card id for {title!r} — open the card "
                        "in the Yoto app once, then publish again.")
                card["cardId"] = card_id
                payload["cardId"] = card_id
            response = client.create_content(payload)
            content_id = ((response.get("content") or {}).get("contentId")
                          or (response.get("card") or {}).get("_id")
                          or response.get("contentId"))
            if response.get("cardId"):
                card["cardId"] = response["cardId"]
            card["contentId"] = content_id or card.get("contentId")
            if content_id:
                published_ids.append(content_id)
            _save(job)

        # An update response may omit the id; keep the ones already known.
        known_ids = [c["contentId"] for c in job.get("cards") or [] if c.get("contentId")]
        ids = published_ids or known_ids
        job["yoto"] = {
            "playlistId": ids[0] if len(ids) == 1 else "",
            "contentIds": ids,
            "published": _now(),
        }
        job["status"] = "published"
        job["stage"] = "Published to Yoto"
        job["progress"] = 1.0
        _write_manifest(job)
        _save(job)

    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except yoto.NotConnected as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Not connected to Yoto"
        _save(job)
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Publish failed"
        _save(job)


# --------------------------------------------------------------------------
# local files (anything the user already owns)
# --------------------------------------------------------------------------

def create_local(paths: list[str], *, title: str = "", author: str = "",
                 options: dict | None = None, cover_remote: str = "") -> dict:
    """Job from files on disk: loose MP3s, a folder, or a chaptered M4B."""
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob("*") if p.suffix.lower() in (".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".wav", ".opus")))
        elif path.is_file():
            files.append(path)
    if not files:
        raise ValueError("No audio files found in that selection.")

    folder_title = title or Path(files[0]).stem
    job_id = _unique_slug(folder_title)
    folder = _job_dir(job_id)
    (folder / "raw").mkdir(parents=True, exist_ok=True)
    (folder / "audio").mkdir(parents=True, exist_ok=True)

    chapters = []
    sources_list = []
    for index, path in enumerate(files, start=1):
        probe = audio.probe(path)
        marker_chapters = audio.probe_chapters(path) if path.suffix.lower() in (".m4b", ".m4a") else []
        base_title = re.sub(r"^\s*\d{1,3}\s*[-–—.:)]+\s*", "", path.stem).strip() or f"Track {index}"
        if marker_chapters:
            for part_index, marker in enumerate(marker_chapters, start=1):
                chapters.append(
                    {
                        "index": len(chapters) + 1,
                        "title": marker["title"] or f"{base_title} {part_index}",
                        "duration": marker["duration"],
                        "size": 0,
                        "url": "",
                        "fileName": path.name,
                        "start": marker["start"],
                        "splitFrom": path.name,
                        "localPath": str(path),
                    }
                )
        else:
            chapters.append(
                {
                    "index": len(chapters) + 1,
                    "title": base_title,
                    "duration": probe["duration"],
                    "size": probe["size"],
                    "url": "",
                    "fileName": path.name,
                    "localPath": str(path),
                }
            )
        sources_list.append(str(path))

    opts = dict(config.get("options", default={}) or {})
    opts.update(options or {})
    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "downloaded",
        "stage": "Local files ready",
        "progress": 1.0,
        "message": "",
        "error": None,
        "source": "local",
        "sourceId": files[0].parent.name,
        "title": folder_title,
        "author": author,
        "narrator": "",
        "year": "",
        "license": "Your own copy",
        "licenseUrl": "",
        "detailUrl": "",
        "description": "",
        "coverRemote": cover_remote or "",
        "cover": "",
        "coverStamp": 0,
        "chapters": chapters,
        "downloaded": [c["index"] for c in chapters],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "localPaths": sources_list,
    }
    with _lock:
        _jobs[job_id] = job
    _save(job)
    _spawn(job_id, _local_prepare_worker)
    return job


def _local_prepare_worker(job_id: str) -> None:
    """Transcode local sources into the job's audio/ folder, then prepare."""
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    try:
        # This worker can wait behind a long encode before copying anything.
        # Persist the active state first so a restart pauses it visibly
        # instead of stranding it as "downloaded" with empty tracks/cards.
        job["status"] = "preparing"
        job["stage"] = "Waiting to prepare local files"
        job["error"] = None
        _save(job)
        with _encode_gate:
            job["stage"] = "Reading local files"
            _save(job)
            raw_dir = _job_dir(job_id) / "raw"
            for chapter in job["chapters"]:
                if event.is_set():
                    raise _Cancelled()
                source_path = Path(chapter["localPath"])
                # Intermediates are always MP3 regardless of the source container.
                destination = raw_dir / _raw_name(
                    chapter["index"], chapter["title"], source_path.name, ext=".mp3"
                )
                chapter["rawName"] = destination.name
                if not destination.exists():
                    # Stream-copy when the source is already MP3, otherwise
                    # transcode to a workable intermediate without touching the
                    # user's original file.
                    if source_path.suffix.lower() == ".mp3":
                        shutil.copy2(source_path, destination)
                    else:
                        audio.to_mp3(
                            source_path,
                            destination,
                            bitrate="192k",
                            loudnorm=False,
                            start=chapter.get("start"),
                            duration=chapter["duration"] if chapter.get("start") is not None else None,
                            should_stop=event.is_set,
                        )
            job["status"] = "downloaded"
            _save(job)
        _prepare_worker(job_id)
    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Import failed"
        _save(job)


# --------------------------------------------------------------------------
# recordings (audio captured out of the app's own player)
# --------------------------------------------------------------------------

def create_recording(stream, length: int, *, content_type: str = "",
                     title: str = "", author: str = "") -> dict:
    """Job from audio the browser captured off the player.

    `stream` is any readable binary file (the HTTP request body). The capture
    is stored in raw/ exactly like a download, so `_prepare_worker` encodes it
    once, tags it, makes a cover and plans cards — a recording is an ordinary
    job that happens to have a single chapter.
    """
    if length <= 0:
        raise ValueError("The recording was empty.")
    if length > MAX_RECORD_BYTES:
        raise ValueError(
            "That recording is over 512 MB. Yoto cards cap at 500 MB — "
            "stop the recording sooner or trim it first."
        )

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _lock:
        # Pick the folder first so two takes at once cannot share one; the
        # upload itself happens outside the lock.
        folder_title = _unique_title((title or "").strip() or f"Recording — {stamp}")
        job_id = slugify(folder_title)
        folder = _job_dir(job_id)
        raw_dir = folder / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        (folder / "audio").mkdir(parents=True, exist_ok=True)

    capture = raw_dir / f"recording{_record_ext(content_type)}"
    written = 0
    with capture.open("wb") as handle:
        while written < length:
            chunk = stream.read(min(1 << 18, length - written))
            if not chunk:
                break
            handle.write(chunk)
            written += len(chunk)

    if written < 1024:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("The recording arrived empty — nothing was captured.")
    try:
        audio.ffmpeg()
        probe = audio.probe(capture)
        # Chrome's MediaRecorder writes WebM without a Duration element.
        if not probe["duration"]:
            probe["duration"] = audio.decoded_duration(capture)
    except Exception as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError(str(exc)) from exc
    if not probe["duration"]:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("That capture did not contain any decodable audio.")
    if probe["duration"] < 0.3:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError(
            "The capture was only a fraction of a second — press play, then record."
        )

    opts = dict(config.get("options", default={}) or {})
    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "downloaded",
        "stage": "Recording captured",
        "progress": 1.0,
        "message": "",
        "error": None,
        "source": "recording",
        "sourceId": job_id,
        "title": folder_title,
        "author": author,
        "narrator": "",
        "year": "",
        "license": "Your own recording",
        "licenseUrl": "",
        "detailUrl": "",
        "description": "",
        "coverRemote": "",
        "cover": "",
        "coverStamp": 0,
        "chapters": [
            {
                "index": 1,
                "title": folder_title,
                "duration": probe["duration"],
                "size": written,
                "url": "",
                "fileName": capture.name,
                "rawName": capture.name,
            }
        ],
        "downloaded": [1],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "localPaths": [str(capture)],
    }
    with _lock:
        _jobs[job_id] = job
    _save(job)
    _spawn(job_id, _prepare_worker)
    return job


# --------------------------------------------------------------------------
# Hoopla captures (single recording + Hoopla's own chapter list)
# --------------------------------------------------------------------------

def _capture_leading_silence(path: Path, seconds: float = 3.0) -> float:
    """Seconds of silence before the first sound in a capture."""
    try:
        cmd = [
            audio.ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
            "-t", "%.1f" % seconds,
            "-af", "silencedetect=noise=-50dB:d=0.06", "-f", "null", "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = proc.stderr.decode("utf-8", "replace")
        start_match = re.search(r"silence_start:\s*(-?[\d.]+)", text)
        if not start_match or float(start_match.group(1)) > 0.15:
            return 0.0
        end_match = re.search(r"silence_end:\s*([\d.]+)", text)
        if not end_match:
            return 0.0
        end = float(end_match.group(1))
        if end >= seconds - 0.1 or end <= 0.01:
            return 0.0
        return max(0.0, min(end, 2.5))
    except Exception:
        return 0.0


def _cut_capture_segment(source: Path, destination: Path, start: float,
                         duration: float, event) -> Path:
    """Cut one chapter out of a capture. Stream-copy, falling back to a re-encode."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        audio.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
        "-ss", "%.3f" % max(0.0, float(start)), "-i", str(source),
        "-t", "%.3f" % max(0.0, float(duration)),
        "-vn", "-map", "0:a:0", "-c:a", "copy", str(destination),
    ]
    ok = False
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=600,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = (proc.returncode == 0 and destination.exists()
              and destination.stat().st_size > 512)
    except Exception:
        ok = False
    if ok:
        try:
            got = float(audio.probe(destination).get("duration") or 0)
            if got <= 0 or abs(got - duration) > max(1.5, duration * 0.2):
                ok = False
        except Exception:
            ok = False
    if not ok:
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        fallback = destination.with_suffix(".mp3")
        audio.to_mp3(
            source, fallback, bitrate="192k", loudnorm=False,
            start=start, duration=duration,
            should_stop=event.is_set,
        )
        return fallback
    return destination


def create_capture_file(source_path: str | Path, *, content_type: str = "audio/webm",
                        title: str = "", author: str = "", chapters: list | None = None,
                        cover_remote: str = "", detail_url: str = "",
                        source: str = "hoopla", source_id: str = "",
                        license: str = "Hoopla borrow", narrator: str = "",
                        year: str = "", note: str = "",
                        duration_hint: float = 0.0) -> dict:
    """Turn a finished capture file into a normal job.

    `chapters` is Hoopla's chapter list (`title`, `start`, `duration` seconds);
    the worker cuts the single captured file on those boundaries before the
    ordinary prepare pass encodes, tags and plans the card.
    """
    src = Path(source_path)
    if not src.exists():
        raise ValueError("The capture file is missing.")
    length = src.stat().st_size
    if length <= 0:
        raise ValueError("The capture was empty.")
    if length > MAX_RECORD_BYTES:
        raise ValueError(
            "That capture is over 512 MB. Yoto cards cap at 500 MB — "
            "stop the capture sooner or trim it first."
        )

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _lock:
        folder_title = _unique_title((title or "").strip() or f"Capture — {stamp}")
        job_id = slugify(folder_title)
        folder = _job_dir(job_id)
        raw_dir = folder / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        (folder / "audio").mkdir(parents=True, exist_ok=True)

    capture = raw_dir / ("capture" + _record_ext(content_type))
    try:
        shutil.move(str(src), str(capture))
    except Exception:
        shutil.copy2(src, capture)
        try:
            src.unlink()
        except OSError:
            pass

    meta = []
    for entry in chapters or []:
        if not isinstance(entry, dict):
            continue
        try:
            start = max(0.0, float(entry.get("start") or 0))
            duration = float(entry.get("duration") or 0)
        except (TypeError, ValueError):
            continue
        if duration <= 0:
            continue
        name = " ".join(str(entry.get("title") or "").split())[:200]
        if not name:
            name = f"Chapter {len(meta) + 1}"
        meta.append({"title": name, "start": start, "duration": duration})
    meta.sort(key=lambda c: c["start"])

    opts = dict(config.get("options", default={}) or {})
    job = {
        "id": job_id,
        "created": _now(),
        "updated": _now(),
        "status": "preparing",
        "stage": "Splitting capture",
        "progress": 0.0,
        "message": note or "",
        "error": None,
        "source": source or "hoopla",
        "sourceId": source_id or job_id,
        "title": folder_title,
        "author": author,
        "narrator": narrator,
        "year": year,
        "license": license,
        "licenseUrl": "",
        "detailUrl": detail_url,
        "description": "",
        "coverRemote": cover_remote,
        "cover": "",
        "coverStamp": 0,
        "chapters": [],
        "downloaded": [],
        "tracks": [],
        "cards": [],
        "options": opts,
        "yoto": {"playlistId": "", "published": ""},
        "localPaths": [str(capture)],
        "captureFile": capture.name,
        "captureChapters": meta,
        "captureNote": note,
        "captureDuration": float(duration_hint or 0),
    }
    with _lock:
        _jobs[job_id] = job
    _save(job)
    _spawn(job_id, _capture_prepare_worker)
    return job


def _capture_prepare_worker(job_id: str) -> None:
    job = get(job_id)
    event = _cancel.get(job_id) or threading.Event()
    try:
        raw_dir = _job_dir(job_id) / "raw"
        capture_file = job.get("captureFile") or "capture.webm"
        source = raw_dir / capture_file
        if not source.exists():
            raise FileNotFoundError("The capture audio is missing.")
        probe = audio.probe(source)
        duration = float(probe.get("duration") or 0)
        if not duration:
            # MediaRecorder WebM has no Duration element; prefer the player's
            # own clock over decoding a multi-hour file just to learn its length.
            duration = float(job.get("captureDuration") or 0)
        if not duration:
            duration = float(audio.decoded_duration(source) or 0)
        if not duration:
            raise ValueError("That capture did not contain any decodable audio.")
        if duration < 0.3:
            raise ValueError(
                "The capture was only a fraction of a second — press play, then record."
            )
        offset = _capture_leading_silence(source)
        usable = max(0.0, duration - offset)
        meta = job.get("captureChapters") or []
        pieces = []
        for chapter in meta:
            start = float(chapter.get("start") or 0)
            if start >= usable - 0.15:
                continue
            piece_duration = min(float(chapter.get("duration") or 0), usable - start)
            if piece_duration < 0.3:
                continue
            pieces.append({
                "title": chapter.get("title") or f"Chapter {len(pieces) + 1}",
                "start": start,
                "duration": piece_duration,
            })
        if not pieces:
            pieces = [{
                "title": job.get("title") or "Chapter 1",
                "start": 0.0,
                "duration": usable,
            }]

        job["status"] = "preparing"
        job["stage"] = f"Splitting capture into {len(pieces)} chapters"
        job["error"] = None
        job["progress"] = 0.02
        _save(job)

        chapters = []
        with _encode_gate:
            for index, piece in enumerate(pieces, start=1):
                if event.is_set():
                    raise _Cancelled()
                job["stage"] = f"Splitting chapter {index}/{len(pieces)} — {piece['title'][:44]}"
                job["progress"] = min(0.9, 0.02 + 0.88 * (index - 1) / max(1, len(pieces)))
                _save(job)
                start_file = offset + piece["start"]
                destination = raw_dir / _raw_name(
                    index, piece["title"], capture_file, ext=".webm")
                cut = _cut_capture_segment(
                    source, destination, start_file, piece["duration"], event)
                chapters.append({
                    "index": index,
                    "title": piece["title"],
                    "duration": piece["duration"],
                    "size": cut.stat().st_size,
                    "url": "",
                    "fileName": capture_file,
                    "rawName": cut.name,
                })

        job["chapters"] = chapters
        job["downloaded"] = [c["index"] for c in chapters]
        job["status"] = "downloaded"
        job["stage"] = f"Captured {len(chapters)} chapter(s)"
        job["progress"] = 0.95
        _save(job)
        _prepare_worker(job_id)
    except _Cancelled:
        job["status"] = "paused"
        job["stage"] = "Paused"
        _save(job)
    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "Capture failed"
        _save(job)


# --------------------------------------------------------------------------
# card design handoff to the editor
# --------------------------------------------------------------------------

def design(job_id: str, card_index: int | None = None) -> dict:
    job = get(job_id)
    cards = job.get("cards") or []
    if not cards:
        raise ValueError("This job has not been prepared yet.")
    card_count = len(cards)
    # The browser turns this URL into a data URL before it touches the sheet.
    cover_url = f"/api/job/{urllib.parse.quote(job_id)}/cover.jpg?v={job.get('coverStamp') or 0}"
    if not (Path(_job_dir(job_id)) / "cover.jpg").exists():
        cover_url = ""
    if card_index is None:
        designs = []
        for card in cards:
            designs.append(art.card_design(job, card, card_count, cover_url=cover_url))
        return {"jobId": job_id, "title": job.get("title"), "author": job.get("author"), "designs": designs}
    card = next((c for c in cards if c["index"] == card_index), cards[0])
    return art.card_design(job, card, card_count, cover_url=cover_url)
