"""Icon Lab — persistent local design projects and a demand-started GPU queue.

Design constraints that matter here:

* Importing this module (as the normal app launch does) starts nothing and
  imports no model/runtime library.  Torch is never imported in this process.
* A worker is spawned only by an explicit enqueue/resume call.  It claims one
  queued job at a time, writes each finished raw starter to disk immediately,
  and exits after draining the queue (default warm grace: 0 seconds).
* Cancelling, closing the app, or recovering after a crash kills the managed
  worker tree.  In-flight work becomes resumable; completed artifacts stay.
* The archived Round 2 evidence is imported as local copies, never modified.
  Its files remain the source of truth for prompts and provenance.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import appinfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ARCHIVE_DEFAULT = Path(r"C:\Yoto Save\iconlib\evals\icon-lab-round2-qwen-edit")
ICONLIB_DEFAULT = Path(r"C:\Yoto Save\iconlib")
MAX_REFERENCE_BYTES = 20 * 1024 * 1024
MAX_STARTERS = 4
# MiniMax-H3-Image accepts up to 16 reference pictures; Qwen-Image-Edit 2511
# accepts at most three.  Automatic grounding keeps a smaller curated set
# (AUTO_INPUT_REFS) so a tray never silently fills with weak references.
MAX_INPUT_REFS = 16
AUTO_INPUT_REFS = 3
QWEN_INPUT_REFS = 3
QWEN_IMAGE_ENGINE = "qwen_image_edit"
MINIMAX_IMAGE_ENGINE = "minimax_h3_image"
IMAGE_ENGINE_LABELS = {
    QWEN_IMAGE_ENGINE: "Qwen-Image-Edit 2511 (legacy fallback)",
    MINIMAX_IMAGE_ENGINE: "MiniMax-H3-Image (local, UD-Q2_K_XL, sd.cpp)",
}
COLOUR_COUNT = 16
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")
REF_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
REF_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
            ".gif": "image/gif", ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff"}
ROLES = {
    "character_likeness": "Character likeness",
    "pose_composition": "Pose / composition",
    "palette": "Colour palette",
    "prop": "Prop",
    "background_style": "Background / style",
}
IMPORTANCE = {"must_use": "Must use", "inspiration_only": "Inspiration only"}

STATE_LABELS = {
    "needs_brief_references": "Needs brief & references",
    "starters_ready": "4 starters ready",
    "raw_feedback_shortlisted": "Raw feedback / shortlisted",
    "refining_raw": "Refining raw",
    "regenerate_starters": "Regenerate starters",
    "sharpness_stages_ready": "Pixel sharpness stages ready",
    "winner_chosen": "Winner chosen",
    "approved_to_replace": "Approved to replace",
    "applied": "Applied",
    "keep_original": "Keep original",
    "blocked": "Blocked / needs better source",
}

TERMINAL_JOB = {"done", "error", "canceled", "interrupted"}
ACTIVE_JOB = {"queued", "loading_model", "running", "finishing"}

# Phase 0 decisions are locked as records, not inferred for any other item.
PRIOR_DECISIONS = {
    "seuss-16": {
        "kind": "replace_authorized",
        "label": "Replacement authorized by the user — original 1957 The Cat in the Hat, not The Cat in the Hat Comes Back (seuss-15). A fresh preview confirmation is still required before applying.",
        "source": "handoff 2026-12-21",
    },
    "seuss-20": {
        "kind": "replace_authorized",
        "label": "Replacement authorized by the user. A fresh preview confirmation is still required before applying.",
        "source": "handoff 2026-12-21",
    },
    "seuss-10": {
        "kind": "keep_original",
        "label": "Loved the art; keep original. Do not replace.",
        "sentiment": "positive",
        "source": "handoff 2026-12-21",
    },
    "seuss-01": {
        "kind": "quality_note",
        "label": "Strong / favourite result.",
        "sentiment": "positive",
        "source": "handoff 2026-12-21",
    },
}


class IconLabError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# paths, atomic files, locks, clocks
# ---------------------------------------------------------------------------


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _epoch() -> float:
    return time.time()


def data_root() -> Path:
    override = (os.environ.get("ICONLAB_DATA") or "").strip()
    return Path(override).expanduser() if override else appinfo.data_dir() / "iconlab"


def archive_root() -> Path:
    return Path(os.environ.get("ICONLAB_ARCHIVE") or ARCHIVE_DEFAULT).expanduser()


def iconlib_root() -> Path:
    return Path(os.environ.get("ICONLAB_ICONLIB") or ICONLIB_DEFAULT).expanduser()


def _projects_dir() -> Path:
    return data_root() / "projects"


def _project_dir(pid: str) -> Path:
    if not pid or not SAFE_ID.match(pid) or pid in (".", ".."):
        raise IconLabError("Invalid project id.", 400)
    return _projects_dir() / pid


def _project_path(pid: str) -> Path:
    return _project_dir(pid) / "project.json"


def _jobs_dir() -> Path:
    return data_root() / "jobs"


def _job_path(jid: str) -> Path:
    if not jid or not SAFE_ID.match(jid) or jid in (".", ".."):
        raise IconLabError("Invalid job id.", 400)
    return _jobs_dir() / f"{jid}.json"


def _cancel_path(jid: str) -> Path:
    return data_root() / "cancel" / f"{jid}.flag"


def _engine_path() -> Path:
    return data_root() / "engine.json"


def _warm_path() -> Path:
    return data_root() / "keep-warm.json"


def keep_warm_enabled() -> bool:
    """Explicit opt-in only. Missing file means off."""
    data = _read_json(_warm_path(), {})
    return bool(isinstance(data, dict) and data.get("keepWarm") is True)


def _pid_path() -> Path:
    return data_root() / "worker.pid"


def _read_json(path: Path, default=None):
    # On Windows an atomic replace can briefly collide with another process's
    # reader (the web status endpoint reading a job the worker just updated).
    # A short retry avoids treating that microsecond race as a missing file.
    for attempt in range(4):
        try:
            with Path(path).open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except PermissionError:
            if attempt == 3:
                return default
            time.sleep(0.012)
        except (OSError, ValueError, TypeError):
            return default
    return default


def _write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    # Windows MoveFileEx (os.replace) can return ERROR_ACCESS_DENIED when a
    # concurrent status read has the destination open.  The write itself is
    # already complete in a sibling temp file; retry the atomic publish.
    for attempt in range(60):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 59:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            time.sleep(0.012 + min(0.04, attempt * 0.001))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_immutable(src: Path, dest: Path) -> None:
    """Copy bytes without altering src; refuse to overwrite an existing copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if _file_sha(dest) != _file_sha(src):
            raise IconLabError("Refusing to overwrite an immutable project asset: " + dest.name, 500)
        return
    shutil.copyfile(src, dest)


def _event(project: dict, event_kind: str, **payload) -> None:
    row = {"id": "ev-" + secrets.token_hex(4), "at": utcnow(), "kind": event_kind}
    row.update(payload)
    project.setdefault("events", []).append(row)
    # Keep a useful audit history without letting a project document grow forever.
    if len(project["events"]) > 2000:
        project["events"] = project["events"][-2000:]


def _now_iso() -> str:
    return utcnow()


# Project documents use a tiny filesystem lock so the web process and managed
# worker can each update disjoint parts (feedback vs. new raw artifacts)
# without clobbering one another.
@contextlib.contextmanager
def _file_lock(directory: Path, timeout: float = 45.0):
    lock = Path(directory) / ".iconlab.lock"
    deadline = time.time() + timeout
    acquired = False
    while time.time() < deadline:
        try:
            os.mkdir(lock)
            acquired = True
            break
        except FileExistsError:
            # A process killed inside the tiny critical section can leave the
            # directory behind.  Only clear it when it is clearly stale.
            try:
                age = time.time() - lock.stat().st_mtime
                if age > 120:
                    shutil.rmtree(lock, ignore_errors=True)
                    continue
            except OSError:
                pass
            time.sleep(0.025)
        except OSError as exc:
            raise IconLabError("Could not lock the project store: %s" % exc, 503)
    if not acquired:
        raise IconLabError("The Icon Lab project is busy; try again in a moment.", 503)
    try:
        yield
    finally:
        try:
            os.rmdir(lock)
        except OSError:
            pass


_project_thread_locks: dict[str, threading.RLock] = {}
_project_thread_locks_guard = threading.Lock()
_spawn_lock = threading.RLock()


def _project_thread_lock(pid: str) -> threading.RLock:
    with _project_thread_locks_guard:
        return _project_thread_locks.setdefault(pid, threading.RLock())


@contextlib.contextmanager
def _project_lock(pid: str):
    tlock = _project_thread_lock(pid)
    with tlock:
        directory = _project_dir(pid)
        directory.mkdir(parents=True, exist_ok=True)
        with _file_lock(directory):
            yield


def _load_project(pid: str) -> dict:
    data = _read_json(_project_path(pid))
    if not isinstance(data, dict):
        raise IconLabError("That Icon Lab project does not exist.", 404)
    return data


def _mutate_project(pid: str, fn: Callable[[dict], Any]):
    """Apply ``fn(project)`` under lock; persist unless it returns False."""
    with _project_lock(pid):
        project = _load_project(pid)
        result = fn(project)
        if result is not False:
            project["updatedAt"] = utcnow()
            _write_json(_project_path(pid), project)
        return result


def _asset_add(project: dict, asset_id: str, relative: str, mime: str = "image/png") -> str:
    if not SAFE_ID.match(asset_id):
        raise IconLabError("Invalid asset id.", 400)
    project.setdefault("assets", {})[asset_id] = {"file": relative, "mime": mime}
    return asset_id


def _asset_url(pid: str, asset_id: str) -> str:
    return "/api/iconlab/projects/%s/asset/%s" % (urllib.parse.quote(pid), urllib.parse.quote(asset_id))


def _resolve_inside(base: Path, relative: str) -> Path:
    base = Path(base).resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise IconLabError("Invalid asset path.", 400)
    return target


# ---------------------------------------------------------------------------
# engine lifecycle — event driven, off by default
# ---------------------------------------------------------------------------


def _managed_runtime() -> dict:
    comfy = Path(os.environ.get("ICONLAB_COMFY_ROOT") or r"D:\Coding\ComfyUI")
    python = Path(os.environ.get("ICONLAB_COMFY_PYTHON") or comfy / "venv" / "Scripts" / "python.exe")
    if os.name != "nt" and not os.environ.get("ICONLAB_COMFY_PYTHON"):
        python = comfy / "venv" / "bin" / "python"
    # H3-Image is served by stable-diffusion.cpp, not ComfyUI: on this 8GB
    # RTX 3070 ComfyUI's dynamic-VRAM path took ~3.5 minutes per sampling
    # step, while sd.cpp's CUDA offload path ran the same 512px six-step image
    # in about a minute.  Keep these large files on the C: SSD; D: is an HDD.
    h3_dir = Path(os.environ.get("ICONLAB_H3_MODEL_DIR") or
                  (Path.home() / ".yoto-maker" / "models" / "minimax-h3-image"))
    sdcpp_dir = Path(os.environ.get("ICONLAB_SDCPP_DIR") or
                     (Path.home() / ".yoto-maker" / "tools" / "sd.cpp-cuda"))
    qwen_models = {
        "image": comfy / "models" / "diffusion_models" / "qwen-image-edit-2511-Q2_K.gguf",
        "lora": comfy / "models" / "loras" / "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        "textEncoder": comfy / "models" / "text_encoders" / "qwen_2_5_vl_7b_fp8_scaled.safetensors",
        "vae": comfy / "models" / "vae" / "qwen_image_vae.safetensors",
    }
    h3_image_models = {
        "image": h3_dir / "minimax_h3_image_pruned-UD-Q2_K_XL.gguf",
        "textEncoder": h3_dir / "qwen3vl_32b_minimax_h3-Q2_K_M.gguf",
        # H3-Image needs its dedicated 24-channel image VAE, never the H3
        # video/audio VAEs or Qwen-Image's 16-channel VAE.
        "vae": h3_dir / "minimax_h3_image_vae_fp16.safetensors",
    }
    engines = {
        QWEN_IMAGE_ENGINE: {
            "label": IMAGE_ENGINE_LABELS[QWEN_IMAGE_ENGINE],
            "models": qwen_models, "maxInputReferences": QWEN_INPUT_REFS,
        },
        MINIMAX_IMAGE_ENGINE: {
            "label": IMAGE_ENGINE_LABELS[MINIMAX_IMAGE_ENGINE],
            "models": h3_image_models, "maxInputReferences": MAX_INPUT_REFS,
            "binary": Path(os.environ.get("ICONLAB_SDCPP_SERVER") or (sdcpp_dir / "sd-server.exe")),
            "manager": "sdcpp",
        },
    }
    models = qwen_models  # compatibility for older API consumers
    # The old Qwen3-VL-8B icon critic/auditor was retired in v1.2. Research
    # and review are now tool-driven; no separate local critic model is loaded.
    return {"comfyRoot": comfy, "python": python, "models": models, "engines": engines,
            "h3ModelDir": h3_dir, "sdcppDir": sdcpp_dir}


def _normalize_image_engine(value: str | None = None, rt: dict | None = None) -> str:
    """Resolve a job/API engine name without guessing from the model filename."""
    raw = str(value or os.environ.get("ICONLAB_IMAGE_ENGINE") or "").strip().lower()
    compact = raw.replace("-", "_").replace(" ", "_")
    if compact in ("", "auto"):
        rt = rt or _managed_runtime()
        if _engine_models_ready(rt, MINIMAX_IMAGE_ENGINE):
            return MINIMAX_IMAGE_ENGINE
        if _engine_models_ready(rt, QWEN_IMAGE_ENGINE):
            return QWEN_IMAGE_ENGINE
        # Preserve the original engine/error contract on an empty install.
        return QWEN_IMAGE_ENGINE
    if compact in (MINIMAX_IMAGE_ENGINE, "minimax", "minimax_h3", "h3_image", "h3"):
        return MINIMAX_IMAGE_ENGINE
    if compact in (QWEN_IMAGE_ENGINE, "qwen", "qwen_image_edit_2511"):
        return QWEN_IMAGE_ENGINE
    raise IconLabError("Unknown local image engine: %s" % value, 400)


def _engine_models_ready(rt: dict, engine: str) -> bool:
    spec = (rt.get("engines") or {}).get(engine) or {}
    models = spec.get("models") or {}
    binary_ok = not spec.get("binary") or Path(spec["binary"]).is_file()
    return bool(models) and binary_ok and all(Path(path).is_file() for path in models.values())


def _preferred_image_engine(rt: dict | None = None) -> str:
    """H3-Image when its complete runtime is present, otherwise the proven Qwen path.

    ``ICONLAB_IMAGE_ENGINE=qwen_image_edit`` is an explicit rollback switch.
    """
    rt = rt or _managed_runtime()
    return _normalize_image_engine(None, rt)


def _job_uses_h3_image(job: dict | None) -> bool:
    """Whether a frozen job snapshot belongs to MiniMax-H3-Image.

    Legacy jobs without an engine field are Qwen jobs.  Bulk book/source
    queues deliberately accept H3 only, so an old paused Qwen job can never
    be resumed as part of a large unattended batch after a fallback.
    """
    opts = (job or {}).get("options") or {}
    raw = str(opts.get("engine") or "").strip().lower().replace("-", "_")
    if raw in (MINIMAX_IMAGE_ENGINE, "minimax", "minimax_h3", "h3_image", "h3"):
        return True
    if raw in (QWEN_IMAGE_ENGINE, "qwen", "qwen_image_edit_2511"):
        return False
    return "minimax" in str(opts.get("model") or "").lower()


def _image_engine_limit(engine: str | None = None) -> int:
    engine = _normalize_image_engine(engine) if engine else _preferred_image_engine()
    if engine == MINIMAX_IMAGE_ENGINE:
        return MAX_INPUT_REFS
    return QWEN_INPUT_REFS


def image_engine_label(engine: str | None = None) -> str:
    engine = _normalize_image_engine(engine) if engine else _preferred_image_engine()
    return IMAGE_ENGINE_LABELS.get(engine, engine)


def _default_image_options(engine: str | None = None) -> dict:
    engine = _normalize_image_engine(engine) if engine else _preferred_image_engine()
    if engine == MINIMAX_IMAGE_ENGINE:
        # The distilled H3-Image sampler is calibrated for exactly six steps at
        # CFG 1.  A 512px source is ample for a 16px icon, keeps CPU-offloaded
        # 32B text encoding practical on the 8GB RTX 3070, and can be raised
        # with ICONLAB_H3_SIZE for larger raw artwork.
        try:
            size = int(os.environ.get("ICONLAB_H3_SIZE") or 512)
        except ValueError:
            size = 512
        size = max(256, min(4096, (size + 31) // 32 * 32))
        return {
            "engine": MINIMAX_IMAGE_ENGINE, "backend": "sdcpp",
            "model": "minimax_h3_image_pruned-UD-Q2_K_XL.gguf",
            "textEncoder": "qwen3vl_32b_minimax_h3-Q2_K_M.gguf",
            "vae": "minimax_h3_image_vae_fp16.safetensors",
            "size": size, "steps": 6, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "denoise": 1.0,
        }
    return {
        "engine": QWEN_IMAGE_ENGINE, "model": "qwen-image-edit-2511-Q2_K.gguf", "size": 384, "steps": 4, "cfg": 1.0,
        "lora": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        "loraStrength": 1.0, "sampler": "euler", "scheduler": "simple", "denoise": 1.0,
    }


def _runtime_ready(engine: str | None = None) -> tuple[bool, list[str]]:
    rt = _managed_runtime()
    try:
        engine = _normalize_image_engine(engine, rt) if engine else _preferred_image_engine(rt)
    except IconLabError as exc:
        return False, [str(exc)]
    spec = rt["engines"].get(engine) or {}
    missing = []
    if engine == QWEN_IMAGE_ENGINE:
        if not rt["python"].is_file():
            missing.append("ComfyUI Python runtime: " + str(rt["python"]))
        if not (rt["comfyRoot"] / "main.py").is_file():
            missing.append("ComfyUI main.py under " + str(rt["comfyRoot"]))
    if spec.get("binary") and not Path(spec["binary"]).is_file():
        missing.append("MiniMax-H3-Image sd.cpp server: " + str(spec["binary"]))
    for label, path in (spec.get("models") or {}).items():
        if not Path(path).is_file():
            missing.append("%s model for %s: %s" % (label, image_engine_label(engine), Path(path).name))
    return (not missing), missing


def _default_engine() -> dict:
    return {
        "state": "idle_stopped",
        "label": "idle — stopped",
        "message": "Local icon engine: idle — stopped (no GPU in use)",
        "activeJob": "",
        "workerPid": None,
        "updatedAt": utcnow(),
        "warmGraceSeconds": 0,
        "keepWarm": False,
        "lastRun": None,
    }


def _read_pid() -> dict | None:
    return _read_json(_pid_path())


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        # Never use os.kill(pid, 0) as a probe on Windows: its implementation
        # can terminate the target.  Query the process exit code non-destructively.
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel.GetExitCodeProcess.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
            finally:
                kernel.CloseHandle(handle)
            return False
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _is_managed_worker(pid: int) -> bool:
    """Best-effort guard against killing an unrelated process after PID reuse."""
    if not _pid_alive(pid):
        return False
    if os.name != "nt":
        try:
            cmd = Path("/proc/%d/cmdline" % int(pid)).read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            return "iconlab_worker" in cmd
        except OSError:
            return False
    try:
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance Win32_Process -Filter 'ProcessId = %d').CommandLine" % int(pid)],
            capture_output=True, text=True, timeout=8, creationflags=creation,
        )
        return "iconlab_worker" in (out.stdout or "")
    except Exception:
        return False


def _terminate_pid_tree(pid: int) -> None:
    if not pid or pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                           timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
    else:
        try:
            os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
            time.sleep(0.2)
            try:
                os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
            except OSError:
                pass
        except OSError:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass


def _all_jobs(limit: int | None = None) -> list[dict]:
    directory = _jobs_dir()
    if not directory.is_dir():
        return []
    rows = []
    for path in directory.glob("*.json"):
        item = _read_json(path)
        # Stopped batch jobs can be dismissed without deleting their audit
        # record or any finished art.  Kept files stay under iconlab/jobs but
        # no longer appear as resumable work in the studio.
        if isinstance(item, dict) and item.get("id") and not item.get("dismissedAt"):
            rows.append(item)
    rows.sort(key=lambda j: str(j.get("createdAt") or j.get("created") or ""), reverse=True)
    return rows[:limit] if limit else rows


def job_view(job: dict | None) -> dict | None:
    if not isinstance(job, dict):
        return None
    out = dict(job)
    out["statusLabel"] = {
        "queued": "Queued", "loading_model": "Loading model", "running": "Running",
        "finishing": "Finishing and releasing GPU", "done": "Ready", "error": "Error",
        "canceled": "Canceled — resumable", "interrupted": "Interrupted — resumable",
    }.get(str(job.get("status") or ""), str(job.get("status") or ""))
    return out


def _update_engine(**fields) -> dict:
    current = _default_engine()
    saved = _read_json(_engine_path())
    if isinstance(saved, dict):
        current.update(saved)
    current.update(fields)
    current["updatedAt"] = utcnow()
    _write_json(_engine_path(), current)
    return current


def _reconcile_if_dead_locked() -> None:
    """If a worker disappeared without cleanup, report idle and checkpoint jobs.

    Called by explicit API status reads and startup only — never by a polling
    thread or a launch-time background loop.
    """
    pidinfo = _read_pid()
    engine = _read_json(_engine_path())
    if pidinfo and isinstance(pidinfo, dict):
        pid = int(pidinfo.get("pid") or 0)
        if pid and _pid_alive(pid):
            return
    if not pidinfo and not (isinstance(engine, dict) and str(engine.get("state") or "idle_stopped") != "idle_stopped"):
        return
    changed = False
    for job in _all_jobs():
        if str(job.get("status") or "") in ("loading_model", "running", "finishing", "queued"):
            job["status"] = "interrupted"
            job["resumable"] = True
            job["error"] = job.get("error") or "The managed worker stopped before finishing. Completed artifacts were kept; resume to continue."
            job["updatedAt"] = utcnow()
            _write_json(_job_path(job["id"]), job)
            changed = True
    if pidinfo or changed or isinstance(engine, dict):
        _update_engine(state="idle_stopped", label="idle — stopped",
                       message="Local icon engine: idle — stopped (no GPU in use)",
                       activeJob="", workerPid=None)
    try:
        _pid_path().unlink(missing_ok=True)
    except OSError:
        pass


def engine_status() -> dict:
    with _spawn_lock:
        _reconcile_if_dead_locked()
        raw = _read_json(_engine_path())
        status = _default_engine()
        if isinstance(raw, dict):
            status.update(raw)
        if status.get("state") == "idle_stopped":
            status.update(label="idle — stopped",
                          message="Local icon engine: idle — stopped (no GPU in use)",
                          activeJob="", workerPid=None)
        ready, missing = _runtime_ready()
        rt = _managed_runtime()
        image_engine = _preferred_image_engine(rt)
        engine_models = (rt["engines"].get(image_engine) or {}).get("models") or {}
        status.update({
            "available": bool(ready),
            "requirementsMet": bool(ready),
            "missing": missing,
            "imageEngine": image_engine,
            "imageEngineLabel": image_engine_label(image_engine),
            "maxInputReferences": _image_engine_limit(image_engine),
            "queue": [{"id": j["id"], "kind": j.get("kind"), "status": j.get("status"),
                       "projectId": j.get("projectId")} for j in reversed(_all_jobs()) if j.get("status") in ACTIVE_JOB],
            "warmGraceSeconds": 0,
            "keepWarm": keep_warm_enabled(),
            "warmDefault": "off — the worker stops immediately when the queue drains",
            "warmMode": "Keep model warm stays on only while the user's switch is checked; unchecked releases the worker and GPU.",
            "models": {k: {"present": Path(v).is_file(), "name": Path(v).name} for k, v in engine_models.items()},
            "engines": {
                name: {
                    "label": spec.get("label") or name,
                    "available": _engine_models_ready(rt, name),
                    "binary": {"present": bool(spec.get("binary")) and Path(spec["binary"]).is_file(),
                               "name": Path(spec["binary"]).name if spec.get("binary") else ""},
                    "maxInputReferences": int(spec.get("maxInputReferences") or 3),
                    "models": {k: {"present": Path(v).is_file(), "name": Path(v).name}
                               for k, v in (spec.get("models") or {}).items()},
                }
                for name, spec in (rt.get("engines") or {}).items()
            },
            "hardwareNote": "Local RTX 3070 8 GB. MiniMax-H3-Image is preferred when installed; Qwen-Image-Edit remains available for existing Qwen jobs and as a fallback. Inference runs in a separate worker; the app launches no model at normal startup.",
        })
        return status


def _worker_command() -> list[str]:
    return [sys.executable, "-m", "service.iconlab_worker", "--root", str(data_root()),
            "--parent-pid", str(os.getpid())]


def _spawn_worker_locked(allow_warm: bool = False) -> None:
    pidinfo = _read_pid()
    if pidinfo and isinstance(pidinfo, dict) and _pid_alive(int(pidinfo.get("pid") or 0)):
        return
    queued = [j for j in _all_jobs() if j.get("status") == "queued"]
    starting_warm = not queued and bool(allow_warm and keep_warm_enabled())
    if not queued and not starting_warm:
        return
    logs = data_root() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "worker.log"
    env = os.environ.copy()
    env["ICONLAB_DATA"] = str(data_root())
    env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUNBUFFERED"] = "1"
    creation = 0
    if os.name == "nt":
        creation = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    with log_path.open("ab") as log_handle:
        proc = subprocess.Popen(_worker_command(), cwd=str(PROJECT_ROOT), env=env,
                                stdin=subprocess.DEVNULL, stdout=log_handle, stderr=log_handle,
                                creationflags=creation, start_new_session=(os.name != "nt"), close_fds=True)
    _write_json(_pid_path(), {"pid": int(proc.pid), "startedAt": utcnow(), "managedBy": "iconlab_worker"})
    if queued:
        _update_engine(state="queued", label="queued", activeJob=queued[-1]["id"], workerPid=int(proc.pid),
                       message="Local icon engine: queued — starting a separate worker for your explicit job")
    else:
        _update_engine(state="warming", label="warming model", activeJob="", workerPid=int(proc.pid),
                       message="Local icon engine: warming — loading the model because Keep model warm is checked")


def set_keep_warm(enabled: bool) -> dict:
    """The user's explicit opt-in switch: stay warm until this is unchecked.

    ON while idle starts a managed model warm-up now. ON during a job tells
    the worker to keep its loaded model / Comfy child after the queue drains.
    OFF during an active job takes effect at drain; OFF while idle/warming
    stops the managed worker tree immediately. Closing the app still always
    tears the worker down; the persisted preference is honoured next launch
    only because the user explicitly left it checked.
    """
    desired = bool(enabled)
    if desired:
        ready, missing = _runtime_ready()
        if not ready:
            raise IconLabError("Local icon engine unavailable. Missing: " + "; ".join(missing), 503)
    with _spawn_lock:
        _reconcile_if_dead_locked()
        _write_json(_warm_path(), {"keepWarm": desired, "updatedAt": utcnow(), "setBy": "local user"})
        engine = _read_json(_engine_path(), {}) or {}
        state = str(engine.get("state") or "idle_stopped")
        pidinfo = _read_pid()
        pid = int(pidinfo.get("pid") or 0) if isinstance(pidinfo, dict) else 0
        alive = bool(pid and _pid_alive(pid))
        if desired:
            try:
                _cancel_path("warmup").unlink(missing_ok=True)
            except OSError:
                pass
            # A worker in its old stop path cannot be revived; let it finish
            # its sub-second teardown, then start a fresh warm worker if needed.
            if alive and state in ("finishing", "idle_stopped", "error"):
                deadline = time.time() + 5.0
                while time.time() < deadline and _pid_alive(pid):
                    time.sleep(0.08)
                alive = bool(_pid_alive(pid))
            if not alive:
                _spawn_worker_locked(allow_warm=True)
        else:
            # Invalidate a warm-up prompt (if one is running without a job).
            try:
                _cancel_path("warmup").parent.mkdir(parents=True, exist_ok=True)
                _cancel_path("warmup").write_text(utcnow(), encoding="utf-8")
            except OSError:
                pass
            if alive and not engine.get("activeJob") and state in ("idle_warm", "warming"):
                _terminate_pid_tree(pid)
                try:
                    _pid_path().unlink(missing_ok=True)
                except OSError:
                    pass
                _update_engine(**_default_engine())
        return {"ok": True, "keepWarm": desired, "engine": engine_status()}


def startup() -> dict:
    """Launch-time orphan cleanup only. Does not start or import a model."""
    with _spawn_lock:
        data_root().mkdir(parents=True, exist_ok=True)
        pidinfo = _read_pid()
        if pidinfo and isinstance(pidinfo, dict):
            pid = int(pidinfo.get("pid") or 0)
            if pid and _pid_alive(pid) and _is_managed_worker(pid):
                _terminate_pid_tree(pid)
        for job in _all_jobs():
            if job.get("status") in ACTIVE_JOB:
                job["status"] = "interrupted"
                job["resumable"] = True
                job["error"] = "The app closed or crashed during this job. Completed artifacts were kept; resume when ready."
                job["updatedAt"] = utcnow()
                _write_json(_job_path(job["id"]), job)
        try:
            for batch_path in _import_batches_dir().glob("import-*.json"):
                rec = _read_json(batch_path)
                if isinstance(rec, dict) and rec.get("status") == "running":
                    rec.update({
                        "status": "interrupted", "phase": "interrupted", "finishedAt": utcnow(),
                        "updatedAt": utcnow(), "currentTitle": "",
                        "error": "The app closed while this import batch was running. Books already added are kept; select any remaining titles again.",
                    })
                    _write_json(batch_path, rec)
        except Exception:
            pass
        try:
            _pid_path().unlink(missing_ok=True)
        except OSError:
            pass
        _update_engine(**_default_engine())
        # Opt-in persistence: only a switch the user explicitly left checked
        # causes a warm-up at launch. The default (no preference file) starts
        # absolutely nothing.
        if keep_warm_enabled():
            try:
                _spawn_worker_locked(allow_warm=True)
            except Exception:
                _update_engine(**_default_engine())
        return engine_status()


def shutdown() -> None:
    """Always terminate the managed worker (and therefore its ComfyUI child)."""
    with _spawn_lock:
        pidinfo = _read_pid()
        if pidinfo and isinstance(pidinfo, dict):
            pid = int(pidinfo.get("pid") or 0)
            if pid and _pid_alive(pid):
                _terminate_pid_tree(pid)
        for job in _all_jobs():
            if job.get("status") in ACTIVE_JOB:
                job["status"] = "interrupted"
                job["resumable"] = True
                job["error"] = job.get("error") or "App closed while this job was active. Completed artifacts were kept; resume to continue."
                job["updatedAt"] = utcnow()
                _write_json(_job_path(job["id"]), job)
        try:
            _pid_path().unlink(missing_ok=True)
        except OSError:
            pass
        _update_engine(**_default_engine())


# ---------------------------------------------------------------------------
# project creation and archive import
# ---------------------------------------------------------------------------


def _blank_project(pid: str, title: str, collection: str = "") -> dict:
    now = utcnow()
    return {
        "version": 1, "id": pid, "title": title.strip()[:200] or "Untitled icon project",
        "collection": collection.strip()[:200], "createdAt": now, "updatedAt": now,
        "origin": "new",
        "brief": {"hero": "", "mustShow": "", "layout": "", "palette": "", "extra": "",
                  "negative": "text, letters, words, numbers, watermark, logo, signature, frame, multiple panels, collage, extra characters, cluttered background, blurry, cropped head, deformed",
                  "notes": "", "style": "Bold charming hand-drawn storybook cartoon, simplified into chunky flat shapes with a thick dark ink outline, saturated colours, minimal detail."},
        "briefOrigin": "",
        "library": {"source": "manual", "cardId": "", "chapterKey": "", "chapterTitle": "", "collectionTitle": "",
                    "verified": False, "verifiedAt": "", "archiveItemId": ""},
        "original": None, "references": [], "raws": [], "candidates": [], "assets": {},
        "winner": None, "winnerHistory": [], "approval": None, "apply": None, "applies": [], "rollbacks": [],
        "finalDecision": None, "priorDecision": None, "replaceAuthorized": False, "qualityNotes": [],
        "qcFlags": [], "audit": [], "events": [], "ladderBuilt": True, "notes": "",
    }


def _unique_project_id(base: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (base or "project").lower()).strip("-")[:45] or "project"
    candidate = slug
    while _project_path(candidate).exists():
        candidate = slug + "-" + secrets.token_hex(2)
    return candidate


def create_project(payload: dict) -> dict:
    title = str(payload.get("title") or "").strip()
    if not title:
        raise IconLabError("A title is required for a new Icon Lab project.", 400)
    collection = str(payload.get("collection") or "").strip()
    pid = _unique_project_id(title)
    project = _blank_project(pid, title, collection)
    project["library"]["chapterTitle"] = title
    project["library"]["collectionTitle"] = collection
    _event(project, "project-created", title=title)
    _write_json(_project_path(pid), project)
    return get_project(pid)


def _archive_ref_meta(folder: Path) -> dict:
    data = _read_json(folder / "meta.json", {})
    return data if isinstance(data, dict) else {}


def _archive_track(iid: str) -> tuple[str, int, str]:
    """Map archived story ids to the foundry's iconlib baseline snapshots."""
    book, _, number = iid.partition("-")
    n = int(number)
    if book == "matilda":
        return "matilda", n, "Matilda"
    if book == "catninja":
        return "cat-ninja-wanted-book-1", n + 2, "Cat Ninja: Wanted! Book 1"
    if book == "seuss":
        # Seuss archive IDs follow the round-two briefs list (no Heffalumps).
        track = n if n <= 7 else n + 1
        return "dr.-seuss-24-stories", track, "Dr. Seuss stories"
    raise ValueError(iid)


_STATE_OVERRIDE_KINDS = {"keep_original": "keep_original", "blocked": "blocked"}


def _derive_state(project: dict) -> str:
    final = project.get("finalDecision")
    if isinstance(final, dict) and final.get("kind") in _STATE_OVERRIDE_KINDS:
        return _STATE_OVERRIDE_KINDS[final["kind"]]
    applies = project.get("applies") or []
    if applies and applies[-1].get("status") == "applied" and not applies[-1].get("rolledBackAt"):
        return "applied"
    approval = project.get("approval")
    if isinstance(approval, dict) and approval.get("candidateId") and approval.get("approvedAt"):
        return "approved_to_replace"
    winner = project.get("winner")
    if isinstance(winner, dict) and winner.get("candidateId"):
        return "winner_chosen"
    raws = project.get("raws") or []
    if not raws:
        return "needs_brief_references"
    shortlisted = [r for r in raws if r.get("shortlisted")]
    if shortlisted:
        has_candidates = any(c.get("rawId") in {r.get("id") for r in shortlisted} for c in project.get("candidates") or [])
        return "sharpness_stages_ready" if has_candidates else "raw_feedback_shortlisted"
    active = project.get("_activeJobKind") if isinstance(project.get("_activeJobKind"), str) else ""
    if active == "refine":
        return "refining_raw"
    if active == "starters" and project.get("regenerateRequested"):
        return "regenerate_starters"
    if any(r.get("feedback") or r.get("mark") for r in raws):
        return "raw_feedback_shortlisted"
    return "starters_ready"


def _state_label(state: str) -> str:
    return STATE_LABELS.get(state, state)


def _ensure_quick(project: dict) -> dict:
    """Normalise the small, persistent navigation state for the quick studio.

    ``step`` is sources → icons → final.  ``round`` identifies which set of
    raw starters is on screen (a refinement keeps its parent's round and bumps
    only that slot's version).  ``sourceWinnerId`` is the raw chosen for
    pixelisation and ``palette`` the four-icon Classic/Vivid toggle.
    """
    rounds = sorted({int(r.get("round") or 1) for r in project.get("raws") or []})
    q = project.get("quick") if isinstance(project.get("quick"), dict) else {}
    q = dict(q)
    raws = project.get("raws") or []
    winner = project.get("winner") or {}
    wraw = next((r for r in raws if r.get("id") == winner.get("rawId")), None)
    wcand = next((c for c in project.get("candidates") or [] if c.get("id") == winner.get("candidateId")), None)
    default_round = int(wraw.get("round") or 1) if wraw is not None else (max(rounds) if rounds else 0)
    try:
        rnd = int(q.get("round") or 0)
    except (TypeError, ValueError):
        rnd = 0
    if rnd not in rounds:
        rnd = default_round
    step = q.get("step") if q.get("step") in ("sources", "icons", "final") else ("final" if wcand is not None and wraw is not None else "sources")
    palette = q.get("palette") if q.get("palette") in ("classic", "vivid") else (
        wcand.get("palette") if wcand is not None and wcand.get("palette") in ("classic", "vivid") else "classic")
    sid = str(q.get("sourceWinnerId") or "")
    if not sid and wraw is not None and int(wraw.get("round") or 1) == rnd and wcand is not None:
        sid = wraw["id"]
    raw = next((r for r in raws if r.get("id") == sid), None)
    if raw is None or int(raw.get("round") or 1) != rnd:
        sid = ""
    if not sid and step in ("icons", "final"):
        if wraw is not None and int(wraw.get("round") or 1) == rnd:
            sid = wraw["id"]
    q.update({"step": step, "round": rnd, "palette": palette, "sourceWinnerId": sid})
    project["quick"] = q
    return q


def _archive_projects() -> None:
    """One-time copy/import.  Never mutates the archive; no model is started."""
    root = archive_root()
    if not (root / "raw").is_dir():
        return
    marker = data_root() / ".archive-import-v1.json"
    if marker.is_file():
        _migrate_quality_notes()
        return
    with _archive_lock:
        if marker.is_file():
            return
        raw_dir = root / "raw"
        imported = 0
        for raw_json in sorted(raw_dir.glob("*.json")):
            iid = raw_json.stem
            if not re.match(r"^(matilda|seuss|catninja)-\d+$", iid):
                continue
            raw_png = raw_json.with_suffix(".png")
            if not raw_png.is_file() or _project_path(iid).exists():
                continue
            meta = _read_json(raw_json, {})
            if not isinstance(meta, dict):
                continue
            try:
                job, track, collection = _archive_track(iid)
            except Exception:
                continue
            picks = _read_json(iconlib_root() / "icons" / job / "picks.json", {})
            pick = picks.get(str(track), {}) if isinstance(picks, dict) else {}
            title = str(pick.get("title") or "").strip()
            if title.lower().startswith("dr. seuss - "):
                title = title[len("Dr. Seuss - "):]
            if not title:
                note = str((meta.get("brief") or {}).get("note") or "").strip()
                title = re.split(r"[.:]", note, maxsplit=1)[0].strip() or iid
            project = _blank_project(iid, title, collection)
            project["origin"] = "archive-round2"
            project["archive"] = {"itemId": iid, "rawMeta": str(raw_json.name), "importedAt": utcnow(),
                                  "archiveRootLabel": "Icon Lab Round 2 Qwen edit archive"}
            brief = meta.get("brief") if isinstance(meta.get("brief"), dict) else {}
            project["brief"].update({
                "hero": str(brief.get("hero") or ""), "mustShow": str(brief.get("must_show") or ""),
                "layout": str(brief.get("layout") or ""), "palette": str(brief.get("palette") or ""),
                "extra": str(brief.get("extra") or brief.get("note") or ""),
                "notes": str(brief.get("note") or ""),
                "negative": str(meta.get("negative_prompt") or project["brief"]["negative"]),
            })
            project["library"].update({
                "source": "archive-round2", "archiveItemId": iid,
                "iconlibJob": job, "iconlibTrack": track,
                "archiveSubject": str(pick.get("subject") or ""),
                "chapterTitle": title,
                "collectionTitle": collection,
            })
            d = _project_dir(iid)
            for sub in ("raws", "candidates", "references", "originals", "backups"):
                (d / sub).mkdir(parents=True, exist_ok=True)
            # Raw starter copy.
            raw_file = "raws/raw-archive.png"
            _copy_immutable(raw_png, d / raw_file)
            raw_id = "raw-archive"
            raw_entry = {
                "id": raw_id, "slot": "A", "round": 1, "version": 1,
                "label": "A · Archived Round 2 starter", "origin": "archive-round2",
                "file": raw_file, "sha256": _file_sha(raw_png), "createdAt": utcnow(),
                "shortlisted": True, "shortlistedAt": meta.get("timestamp") or utcnow(),
                "shortlistedBy": "archive-round2 legacy raw (already used for its archived pixel passes)",
                "mark": "", "feedback": "", "feedbackHistory": [], "comments": [],
                "legacy": True, "parentRawId": None,
                "briefSnapshot": {
                    "hero": project["brief"]["hero"], "mustShow": project["brief"]["mustShow"],
                    "layout": project["brief"]["layout"], "palette": project["brief"]["palette"],
                    "extra": project["brief"]["extra"], "note": project["brief"]["notes"],
                },
                "generation": {
                    "source": "archived Qwen-Image-Edit 2511 run", "prompt": meta.get("prompt") or "",
                    "negativePrompt": meta.get("negative_prompt") or "", "seed": meta.get("seed"),
                    "steps": meta.get("steps"), "cfg": meta.get("cfg"), "sampler": meta.get("sampler"),
                    "scheduler": meta.get("scheduler"), "denoise": meta.get("denoise"),
                    "model": meta.get("model"), "lora": meta.get("lora"),
                    "loraStrength": meta.get("lora_strength"), "elapsedSeconds": meta.get("elapsed_s"),
                    "promptId": meta.get("prompt_id"), "timestamp": meta.get("timestamp"),
                    "rawSize": meta.get("raw_size"),
                },
            }
            project["raws"].append(raw_entry)
            _asset_add(project, raw_id, raw_file)
            # Real project references (copied read-only, distinct from uploads).
            refs_dir = root / "references" / iid
            ref_meta = _archive_ref_meta(refs_dir)
            meta_rows = ref_meta.get("references") if isinstance(ref_meta.get("references"), list) else []
            used_names = [Path(str(p)).name for p in (meta.get("references") or []) if str(p)]
            candidates_on_disk = []
            for filename in used_names:
                if filename and (refs_dir / filename).is_file():
                    candidates_on_disk.append(filename)
            if not candidates_on_disk and refs_dir.is_dir():
                candidates_on_disk = [p.name for p in sorted(refs_dir.iterdir()) if p.suffix.lower() in REF_EXT]
            for index, filename in enumerate(candidates_on_disk, 1):
                src = refs_dir / filename
                rid = "src-%02d" % index
                ext = src.suffix.lower()
                rel = "references/%s/original%s" % (rid, ext)
                _copy_immutable(src, d / rel)
                row_meta = next((r for r in meta_rows if isinstance(r, dict) and r.get("file") == filename), {})
                kind = str(row_meta.get("kind") or "Project real source")
                role = "character_likeness"
                low = kind.lower()
                if "palette" in low or "color" in low:
                    role = "palette"
                elif "pose" in low or "composition" in low or "layout" in low:
                    role = "pose_composition"
                elif "background" in low or "style" in low:
                    role = "background_style"
                elif "prop" in low:
                    role = "prop"
                try:
                    from PIL import Image
                    with Image.open(src) as im:
                        dims = list(im.size)
                except Exception:
                    dims = []
                ref = {
                    "id": rid, "origin": "project-real-source", "active": True, "order": index,
                    "filename": Path(str(row_meta.get("original_file") or filename)).name,
                    "storedName": filename, "file": rel, "mime": REF_MIME.get(ext, "application/octet-stream"),
                    "sha256": _file_sha(src), "bytes": src.stat().st_size, "dimensions": dims,
                    "uploadedAt": None, "addedAt": utcnow(), "role": role, "importance": "must_use",
                    "note": str(row_meta.get("note") or ""), "kind": kind,
                    "provenance": {k: row_meta.get(k) for k in ("kind", "publisher", "source_page", "clip_time_s", "original_file") if row_meta.get(k)},
                    "focus": {"x": 0.5, "y": 0.5, "size": 1.0},
                    "usedByRawIds": [raw_id],
                }
                project["references"].append(ref)
                _asset_add(project, rid, rel, ref["mime"])
            # Baseline original snapshot from the foundry icon library, when present.
            orig_src = iconlib_root() / "icons" / job / f"track-{track}.png"
            if orig_src.is_file():
                rel = "originals/foundry-baseline.png"
                _copy_immutable(orig_src, d / rel)
                try:
                    from PIL import Image
                    with Image.open(orig_src) as im:
                        dims = list(im.size)
                except Exception:
                    dims = []
                project["original"] = {
                    "assetId": "orig-foundry", "file": rel, "mime": "image/png",
                    "sha256": _file_sha(orig_src), "bytes": orig_src.stat().st_size,
                    "width": dims[0] if len(dims) == 2 else None, "height": dims[1] if len(dims) == 2 else None,
                    "kind": "foundry-baseline-snapshot", "capturedAt": utcnow(),
                    "provenance": "Pre-Round-2 foundry snapshot (iconlib/icons/%s/track-%d.png). This is the archived baseline, not a fresh read of the live Yoto library." % (job, track),
                }
                _asset_add(project, "orig-foundry", rel)
            # The retired Qwen critic's archived audit JSON is intentionally not
            # imported. The ``audit`` field stays in legacy project documents
            # for backward compatibility, but new work never invents a critic.
            prior = PRIOR_DECISIONS.get(iid)
            if prior:
                if prior["kind"] == "quality_note":
                    # A passing compliment is not a workflow state or button.
                    project.setdefault("qualityNotes", []).append({
                        "text": prior["label"], "sentiment": prior.get("sentiment", "positive"),
                        "source": "user planning comment", "recordedAt": "2026-12-21T03:24:00-05:00",
                        "note": "Just a note on how good the work was — not a project decision.",
                    })
                else:
                    project["priorDecision"] = dict(prior, recordedAt="2026-12-21T03:24:00-05:00")
                    project["replaceAuthorized"] = prior["kind"] == "replace_authorized"
                    if prior["kind"] == "keep_original":
                        project["finalDecision"] = {
                            "kind": prior["kind"], "reason": prior["label"], "sentiment": prior.get("sentiment", ""),
                            "recordedAt": "2026-12-21T03:24:00-05:00", "source": "already-recorded-user-decision",
                        }
            # Candidate files are generated lazily on first project open.
            project["ladderBuilt"] = False
            if iid == "matilda-11":
                project["qcFlags"].append({
                    "kind": "curator-regression", "severity": "warning", "stage": 3,
                    "title": "Crisp lost the boy’s eyes — not signed off",
                    "text": "Curator regression note: Matilda-11’s archived crisp lost the boy’s eyes. Inspect the visible stages at 1×/3× and choose an alternate or request another pass. This is a human warning, not an automatic veto.",
                })
                project["audit"].append({
                    "source": "Curator regression note", "advisory": True, "verdict": "needs-human-review",
                    "seen": "The archived crisp candidate is known to have lost the boy’s eyes.",
                    "reason": "Do not mark crisp as done for Matilda-11 until the eyes are restored or another visible stage is chosen.",
                    "fix": "Try another palette/crop/contrast variant or return to raw design feedback.", "recordedAt": utcnow(),
                })
            if iid == "matilda-07":
                project["qcFlags"].append({
                    "kind": "prototype-unresolved", "severity": "info", "stage": "prototype",
                    "title": "Miss Honey is unresolved — compare the revived pre24box16 prototype",
                    "text": "The prototype is not identical to the archived final. It is shown as a separately named candidate for a head-to-head human choice; nothing has been swapped.",
                })
            _event(project, "archive-imported", archiveItemId=iid, rawSha256=raw_entry["sha256"], referenceCount=len(project["references"]))
            state = _derive_state(project)
            project["state"] = state
            _write_json(_project_path(iid), project)
            imported += 1
        _write_json(marker, {"version": 1, "imported": imported, "at": utcnow()})
        _write_json(data_root() / ".archive-import-state.json", {"at": _epoch(), "count": imported})
        _migrate_quality_notes()


_archive_lock = threading.RLock()


def _migrate_quality_notes() -> None:
    """One-time cleanup: praise is a quality note, never a 'not chosen' state.

    Earlier imports turned passing handoff comments into formal project
    decisions/buttons.  Remove that state; keep the positive observation as a
    plain note.  No winners, images or other decisions are touched.
    """
    marker = data_root() / ".quality-notes-v2.json"
    if marker.is_file():
        return
    changed_count = 0
    for path in _projects_dir().glob("*/project.json"):
        project = _read_json(path)
        if not isinstance(project, dict) or not project.get("id"):
            continue
        changed = False
        prior = project.get("priorDecision")
        if isinstance(prior, dict) and prior.get("kind") == "not_chosen":
            project.setdefault("qualityNotes", []).append({
                "text": prior.get("label") or "Strong / favourite result.",
                "sentiment": prior.get("sentiment") or "positive", "source": prior.get("source") or "user planning comment",
                "recordedAt": prior.get("recordedAt") or "", "note": "Just a note on how good the work was — not a project decision.",
            })
            project["priorDecision"] = None
            changed = True
        final = project.get("finalDecision")
        if isinstance(final, dict) and final.get("kind") == "not_chosen":
            project.setdefault("decisionHistory", []).append(dict(final, removedAt=utcnow(),
                                                                    removedReason="Quality observation only; not a project decision"))
            project["finalDecision"] = None
            changed = True
        if changed:
            _event(project, "quality-note-not-decision", note="Removed 'not chosen for personal preference' as a project state; preserved the comment as a quality note only.")
            project["state"] = _derive_state(project)
            project["updatedAt"] = utcnow()
            _write_json(path, project)
            changed_count += 1
    _write_json(marker, {"version": 2, "changed": changed_count, "at": utcnow()})


_ARCHIVE_BOOK_META = {
    "matilda": {"title": "Matilda", "author": "Roald Dahl"},
    "dr. seuss stories": {"title": "Dr. Seuss — 23 Stories", "author": "Dr. Seuss"},
    "cat ninja: wanted! book 1": {"title": "Cat Ninja: Wanted! Book 1", "author": "Matthew Cody"},
}

def _book_title(collection: str, sample: dict | None = None) -> str:
    low = (collection or "").strip().lower()
    if low in _ARCHIVE_BOOK_META:
        return _ARCHIVE_BOOK_META[low]["title"]
    if sample:
        lib = sample.get("library") or {}
        if lib.get("cardTitle"):
            return str(lib.get("cardTitle"))
        for ref in sample.get("references") or []:
            prov = ref.get("provenance") or {}
            if ref.get("filename") == f"{lib.get('cardId')}-cover.jpg":
                return collection
    return collection or "Unfiled"


def book_catalog() -> list[dict]:
    """Books (collections) available in Icon Lab, with per-chapter progress."""
    _archive_projects()
    groups: dict[str, dict] = {}
    for summary in list_projects():
        pid = summary["id"]
        p = _load_project(pid)
        col = p.get("collection") or "Other"
        g = groups.get(col)
        if g is None:
            meta = _ARCHIVE_BOOK_META.get(col.strip().lower(), {})
            lib = p.get("library") or {}
            sample_title = _book_title(col, p)
            g = groups[col] = {
                "title": meta.get("title") or sample_title, "collection": col,
                "author": meta.get("author") or lib.get("cardAuthor") or "",
                "chapterCount": 0, "chosenCount": 0, "acceptedCount": 0, "finalCount": 0,
                "projectIds": [], "cardIds": [], "coverUrl": "", "coverIsIcon": False,
            }
        g["chapterCount"] += 1
        g["projectIds"].append(pid)
        lib = p.get("library") or {}
        cid = str(lib.get("cardId") or "")
        if cid and cid not in g["cardIds"]:
            g["cardIds"].append(cid)
        chosen = (p.get("winner") or {}).get("candidateId")
        if chosen:
            g["chosenCount"] += 1
            if (p.get("acceptedWinner") or {}).get("candidateId") == chosen:
                g["acceptedCount"] += 1
        if isinstance(p.get("finalDecision"), dict) and p["finalDecision"].get("kind") in _STATE_OVERRIDE_KINDS:
            g["finalCount"] += 1
        if not g["coverUrl"]:
            # Prefer an existing source illustration for the book tile.
            pick = next((r for r in sorted(p.get("raws") or [], key=lambda r: r["id"]) if not r.get("jobId")), None)
            if pick is None and p.get("raws"):
                pick = p["raws"][-1]
            if pick is not None:
                g["coverUrl"] = _asset_url(pid, pick["id"])
                g["coverIsIcon"] = False
            elif p.get("original") and p["original"].get("assetId"):
                g["coverUrl"] = _asset_url(pid, p["original"]["assetId"])
                g["coverIsIcon"] = True
    books = list(groups.values())
    # Keep the seeded archive books first in the same natural order as projects.
    order = {"Matilda": 0, "Dr. Seuss — 23 Stories": 1, "Cat Ninja: Wanted! Book 1": 2}
    books.sort(key=lambda b: (order.get(b["title"], 50), b["title"].lower()))
    return books


def _find_book_for_card(card_id: str, card_title: str) -> dict | None:
    books = book_catalog()
    ntitle = _norm_title(card_title)
    for b in books:
        if card_id in b.get("cardIds", []):
            return b
    for b in books:
        bt = _norm_title(b["title"])
        if bt and bt == ntitle:
            return b
        if b["title"].startswith("Dr. Seuss") and ntitle.startswith("drseuss"):
            return b
        if "Cat Ninja: Wanted" in b["title"] and "catninja" in ntitle and "wanted" in ntitle:
            return b
        if b["collection"] and _norm_title(b["collection"]) == ntitle:
            return b
    return None


def import_yoto_book(card_id: str) -> dict:
    """Add one real Yoto card as a book in Icon Lab, one project per chapter.

    Read-only towards Yoto. Original icons and (when available) the book cover
    are copied locally as project references. No model/job is started, nothing
    is replaced and no existing project is overwritten.
    """
    card_id = str(card_id or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{3,64}$", card_id):
        raise IconLabError("Choose a Yoto library card first.", 400)
    from . import yotolib
    try:
        detail = yotolib.get_card(card_id)
    except Exception as exc:
        raise IconLabError("Could not read that Yoto book: %s" % exc, 502)
    card = detail.get("card") or {}
    title = str(card.get("title") or "").strip() or card_id
    existing = _find_book_for_card(card_id, title)
    if existing is not None:
        return {"ok": True, "already": True, "book": existing, "projects": list_projects(), "books": book_catalog()}
    chapters = detail.get("chapters") or []
    if not chapters:
        raise IconLabError("“%s” has no chapters to turn into icon projects." % title, 409)
    if len(chapters) > 200:
        raise IconLabError("“%s” has %d chapters, above the 200-chapter import limit." % (title, len(chapters)), 409)
    cover_bytes = None; cover_mime = "image/jpeg"; cover_ext = ".jpg"
    try:
        cover_bytes, ctype = yotolib.cover_bytes(card_id)
        if "png" in str(ctype).lower():
            cover_mime = "image/png"; cover_ext = ".png"
    except Exception:
        cover_bytes = None
    now = utcnow(); collection = title; created = 0
    original_titles = [str(ch.get("title") or "").strip() for ch in chapters]
    author = str(card.get("author") or "").strip()
    for idx, ch in enumerate(chapters):
        key = str(ch.get("key") or ("chapter-%d" % (idx + 1)))
        ctitle = str(ch.get("title") or ("Chapter %d" % (idx + 1))).strip()
        generic_part = original_titles.count(ctitle) > 1
        display_title = ("%s · Part %d" % (ctitle, idx + 1)) if generic_part else ctitle
        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "-", key).strip("-")[:48] or ("ch-%d" % (idx + 1))
        pid = ("yoto-%s-%s" % (card_id, safe_key)).lower()
        if _project_path(pid).exists():
            continue
        project = _blank_project(pid, display_title, collection)
        project["origin"] = "yoto-library"
        project["ladderBuilt"] = True
        project["library"].update({
            "source": "yoto-library", "cardId": card_id, "cardTitle": title,
            "cardAuthor": str(card.get("author") or ""), "chapterKey": key, "chapterTitle": ctitle,
            "collectionTitle": title, "verified": True, "verifiedAt": now, "verifiedBy": "Yoto library picker",
            "identityNote": "Imported directly from the connected Yoto card/chapter; read-only until an explicitly authorized confirmation.",
        })
        if generic_part:
            project["brief"].update({"hero": "A distinctive storybook scene from “%s” by %s, part %d of %d. Focus on the chapter's main character and a clear story action, not a generic pose." % (title, author or "the author", idx + 1, len(chapters)),
                                     "mustShow": "a clear story moment specific to part %d" % (idx + 1),
                                     "extra": "Base the illustration on the supplied book cover / original card icon. Show one expressive hero in a story scene with a readable action and key prop; never a random generic man."})
            project["briefOrigin"] = "auto"
        else:
            project["brief"].update({
                "hero": ctitle,
                "mustShow": "",
                "extra": "Base the illustration on the supplied book cover / original card icon. Keep the hero clear and readable at tiny size. Show a distinctive storybook action, not a generic portrait.",
            })
            project["briefOrigin"] = "auto"
        d = _project_dir(pid)
        for sub in ("references", "originals", "raws", "candidates", "backups"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        # Snapshot the current display icon for later safe preview/rollback.
        icon_ref = str(ch.get("icon") or "")
        old_bytes = None
        if icon_ref:
            try:
                old_bytes = yotolib.icon_bytes(icon_ref)
                from PIL import Image
                with Image.open(io.BytesIO(old_bytes)) as probe:
                    probe.load()
                    if tuple(probe.size) != (16, 16):
                        old_bytes = None
            except Exception:
                old_bytes = None
        if old_bytes is not None:
            rel = "originals/yoto-original.png"
            dest = d / rel; dest.write_bytes(old_bytes)
            project["original"] = {
                "assetId": "orig-yoto", "file": rel, "mime": "image/png", "sha256": _sha(old_bytes), "bytes": len(old_bytes),
                "width": 16, "height": 16, "kind": "live-yoto-original-snapshot", "capturedAt": now,
                "cardId": card_id, "chapterKey": key, "iconRef": icon_ref,
                "provenance": "Fetched read-only from the connected Yoto card when this book was added to Icon Lab.",
            }
            _asset_add(project, "orig-yoto", rel)
        # Project real source: the Yoto cover where available; otherwise the original icon as a tiny secondary reference.
        ref_made = False
        if cover_bytes:
            try:
                from PIL import Image
                with Image.open(io.BytesIO(cover_bytes)) as probe:
                    probe.load(); dims = [int(probe.width), int(probe.height)]
                rid = "src-cover"; rel = "references/%s/original%s" % (rid, cover_ext)
                dest = d / rel; dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(cover_bytes)
                project["references"].append({
                    "id": rid, "origin": "project-real-source", "active": True, "order": 1,
                    "filename": "%s-cover%s" % (card_id, cover_ext), "storedName": "original" + cover_ext,
                    "file": rel, "mime": cover_mime, "sha256": _sha(cover_bytes), "bytes": len(cover_bytes),
                    "dimensions": dims, "uploadedAt": None, "addedAt": now,
                    "role": "character_likeness", "importance": "must_use", "kind": "Yoto library book cover",
                    "note": "Real cover/artwork supplied from the connected Yoto library for this book.",
                    "provenance": {"source": "Yoto library cover", "cardId": card_id}, "focus": {"x": 0.5, "y": 0.5, "size": 1.0},
                    "usedByRawIds": [],
                })
                _asset_add(project, rid, rel, cover_mime); ref_made = True
            except Exception:
                ref_made = False
        if not ref_made and old_bytes is not None:
            rid = "src-icon"; rel = "references/src-icon/original.png"
            dest = d / rel; dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(old_bytes)
            project["references"].append({
                "id": rid, "origin": "project-real-source", "active": True, "order": 1,
                "filename": "%s-original-icon.png" % card_id, "storedName": "original.png",
                "file": rel, "mime": "image/png", "sha256": _sha(old_bytes), "bytes": len(old_bytes),
                "dimensions": [16, 16], "uploadedAt": None, "addedAt": now, "role": "character_likeness",
                "importance": "inspiration_only", "kind": "Original Yoto display icon (tiny)",
                "note": "Only the 16×16 existing icon was available; it is inspiration only and very small.",
                "provenance": {"source": "Yoto original display icon", "cardId": card_id}, "focus": {"x": .5, "y": .5, "size": 1},
                "usedByRawIds": [],
            })
            _asset_add(project, rid, rel, "image/png")
        _ensure_quick(project)
        project["state"] = _derive_state(project)
        _event(project, "yoto-book-chapter-imported", cardId=card_id, chapterKey=key, title=ctitle)
        _write_json(_project_path(pid), project)
        created += 1
    result = next((b for b in book_catalog() if b["collection"] == collection), None)
    return {"ok": True, "already": False, "created": created, "book": result, "projects": list_projects(), "books": book_catalog()}


def _import_batches_dir() -> Path:
    return data_root() / "import-batches"


def _import_batch_path(batch_id: str) -> Path:
    if not re.match(r"^import-[A-Za-z0-9._-]{1,100}$", str(batch_id or "")):
        raise IconLabError("That library import batch does not exist.", 404)
    return _import_batches_dir() / (batch_id + ".json")


_IMPORT_BATCH_SUMMARY_KEYS = (
    "id", "total", "processed", "added", "already", "failed", "status", "phase",
    "currentTitle", "collections", "createdAt", "updatedAt", "startedAt", "finishedAt",
    "queueRunId", "queueQueued", "queueNew", "queueAlreadyFull", "queueAutoIcons",
    "queueError", "error",
)


def _import_batch_summary(rec: dict) -> dict:
    out = {k: rec.get(k) for k in _IMPORT_BATCH_SUMMARY_KEYS}
    # A compact failure tail lets the banner say what needs attention without
    # shipping every result row in the frequent index poll.
    bad = next((r for r in reversed(rec.get("results") or []) if not r.get("ok")), None)
    if bad:
        out["lastError"] = "%s: %s" % (bad.get("cardId") or "Card", bad.get("error") or "failed")
    return out


def get_import_batch(batch_id: str) -> dict:
    rec = _read_json(_import_batch_path(batch_id))
    if not isinstance(rec, dict) or not rec.get("id"):
        raise IconLabError("That library import batch does not exist.", 404)
    return rec


def latest_import_batch() -> dict | None:
    folder = _import_batches_dir()
    if not folder.is_dir():
        return None
    paths = sorted(folder.glob("import-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths[:20]:
        rec = _read_json(path)
        if isinstance(rec, dict) and rec.get("id"):
            return rec
    return None


def latest_import_batch_summary() -> dict | None:
    rec = latest_import_batch()
    return _import_batch_summary(rec) if rec else None


def _run_import_batch(batch_id: str) -> None:
    """Import selected Yoto cards sequentially. Never start model work.

    Adding a book is a local, read-only catalog action.  The old behaviour
    started one source job per missing chapter immediately after import; that
    made merely browsing the library consume the local model.  Generation is
    now always a separate, confirmed action from a chapter's Sources screen.
    """
    try:
        rec = get_import_batch(batch_id)
    except Exception:
        return
    collections: list[str] = []
    results: list[dict] = []
    try:
        for idx, card_id in enumerate(list(rec.get("cardIds") or []), 1):
            rec["phase"] = "importing"
            rec["currentTitle"] = "Reading your Yoto card…"
            rec["updatedAt"] = utcnow()
            _write_json(_import_batch_path(batch_id), rec)
            try:
                res = import_yoto_book(card_id)
                book = res.get("book") or {}
                already = bool(res.get("already"))
                col = str(book.get("collection") or "")
                row = {"cardId": card_id, "ok": True, "already": already,
                       "collection": col, "title": book.get("title") or col,
                       "chapterCount": int(book.get("chapterCount") or 0),
                       "created": int(res.get("created") or 0)}
                if not already and col:
                    collections.append(col)
            except Exception as exc:
                row = {"cardId": card_id, "ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                       "title": card_id}
            results.append(row)
            rec["results"] = results
            rec["processed"] = idx
            rec["added"] = sum(1 for r in results if r.get("ok") and not r.get("already"))
            rec["already"] = sum(1 for r in results if r.get("ok") and r.get("already"))
            rec["failed"] = sum(1 for r in results if not r.get("ok"))
            rec["collections"] = list(collections)
            rec["currentTitle"] = str(row.get("title") or card_id)
            rec["updatedAt"] = utcnow()
            _write_json(_import_batch_path(batch_id), rec)

        # Intentionally no automatic queueing here.  The caller must explicitly
        # choose what to generate after the books are imported.
        rec["status"] = "done"
        rec["phase"] = "done"
        rec["currentTitle"] = ""
        rec["finishedAt"] = utcnow()
        rec["updatedAt"] = utcnow()
        _write_json(_import_batch_path(batch_id), rec)
    except Exception as exc:
        rec["status"] = "error"
        rec["phase"] = "error"
        rec["error"] = "%s: %s" % (type(exc).__name__, exc)
        rec["currentTitle"] = ""
        rec["finishedAt"] = utcnow()
        rec["updatedAt"] = utcnow()
        try:
            _write_json(_import_batch_path(batch_id), rec)
        except Exception:
            pass


def start_import_batch(card_ids) -> dict:
    """Start one persisted background batch that imports Yoto books locally.

    The HTTP request returns immediately.  A single background thread visits
    the chosen cards sequentially (so the Yoto API is never hammered by
    parallel imports) and persists progress after every book.  It never starts
    a model job or queue.  Poll the batch by id or via the index's
    ``importBatch`` summary; a restart marks an unfinished batch interrupted
    while keeping every book already added.
    """
    if not isinstance(card_ids, list) or not card_ids:
        raise IconLabError("Select at least one Yoto book to add to Icon Lab.", 400)
    clean: list[str] = []
    for value in card_ids:
        cid = str(value or "").strip()
        if not re.match(r"^[A-Za-z0-9_-]{3,64}$", cid):
            raise IconLabError("“%s” is not a valid Yoto card id." % cid[:80], 400)
        if cid not in clean:
            clean.append(cid)
    if len(clean) > 500:
        raise IconLabError("This batch has %d books; the limit is 500 per import." % len(clean), 400)
    data_root().mkdir(parents=True, exist_ok=True)
    with _file_lock(data_root()):
        for path in _import_batches_dir().glob("import-*.json"):
            other = _read_json(path)
            if isinstance(other, dict) and other.get("status") == "running":
                raise IconLabError("Another Yoto library import batch is already running. Wait for it to finish before adding more.", 409)
        now = utcnow()
        batch_id = "import-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
        rec = {
            "id": batch_id, "cardIds": clean, "total": len(clean), "processed": 0,
            "added": 0, "already": 0, "failed": 0, "status": "running", "phase": "importing",
            "currentTitle": "Starting…", "results": [], "collections": [],
            "createdAt": now, "startedAt": now, "updatedAt": now, "finishedAt": "",
            "queueRunId": "", "queueQueued": 0, "queueNew": 0, "queueAlreadyFull": 0,
            "queueAutoIcons": False, "queueError": "", "error": "",
        }
        _import_batches_dir().mkdir(parents=True, exist_ok=True)
        _write_json(_import_batch_path(batch_id), rec)
    thread = threading.Thread(target=_run_import_batch, args=(batch_id,),
                              name="iconlab-import-" + batch_id, daemon=True)
    thread.start()
    return {"ok": True, "batch": _import_batch_summary(rec)}


def _has_full_source_set(project: dict) -> bool:
    """A chapter is filled when one saved set has a complete starter set.

    The normal path has four slots A-D; the opt-in lean path has two (A-B).
    """
    sets: dict[int, set[str]] = {}
    for raw in project.get("raws") or []:
        sets.setdefault(int(raw.get("round") or 1), set()).add(str(raw.get("slot") or "A"))
    return any(2 <= len(slots) <= 4 for slots in sets.values())


def _queue_path() -> Path:
    return data_root() / "book-queue.json"


def _queue_load() -> dict:
    raw = _read_json(_queue_path(), {})
    raw = raw if isinstance(raw, dict) else {}
    selected = [str(x) for x in raw.get("selected") or [] if isinstance(x, str)]
    expanded = {str(k): bool(v) for k, v in (raw.get("expanded") or {}).items() if isinstance(k, str)}
    last = raw.get("lastRun") if isinstance(raw.get("lastRun"), dict) else {}
    return {"version": 1, "selected": selected, "expanded": expanded,
            "lastRun": last, "updatedAt": str(raw.get("updatedAt") or "")}


def _queue_save(q: dict) -> dict:
    q = dict(q)
    q["updatedAt"] = utcnow()
    _queue_save_unlocked(q)
    return q


def _queue_save_unlocked(q: dict) -> None:
    _queue_path().parent.mkdir(parents=True, exist_ok=True)
    _write_json(_queue_path(), q)


def _valid_collections(values) -> list[str]:
    if not isinstance(values, list):
        raise IconLabError("selected must be a list of book names.", 400)
    valid = {b["collection"] for b in book_catalog()}
    out: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise IconLabError("Every selected book must be a name.", 400)
        if value not in valid:
            raise IconLabError("That book is not in Icon Lab: “%s”." % value, 404)
        if value not in out:
            out.append(value)
    return out


def _queue_context() -> dict:
    """Lightweight state for the bulk book queue (read-only; no model work)."""
    _archive_projects()
    q = _queue_load()
    rows = list_projects()
    by_id = {r["id"]: r for r in rows}
    jobs = _all_jobs()
    active_by_pid: dict[str, list[dict]] = {}
    latest_queue_by_pid: dict[str, dict] = {}
    for j in jobs:  # _all_jobs is newest-first
        pid = str(j.get("projectId") or "")
        if j.get("status") in ACTIVE_JOB:
            active_by_pid.setdefault(pid, []).append(j)
        if j.get("queueRunId") and pid not in latest_queue_by_pid:
            latest_queue_by_pid[pid] = j
    books = []
    for b in book_catalog():
        col = b["collection"]
        chapters = []
        counts = {"cached": 0, "running": 0, "queued": 0, "paused": 0, "waiting": 0}
        for pid in b.get("projectIds") or []:
            row = by_id.get(pid, {})
            active = active_by_pid.get(pid) or []
            if active:
                st = "running" if active[0].get("status") in ("loading_model", "running", "finishing") else "queued"
            elif row.get("hasFullSourceSet"):
                st = "cached"
            else:
                lq = latest_queue_by_pid.get(pid) or {}
                st = "paused" if (lq.get("resumable") and lq.get("status") in ("canceled", "interrupted", "error")) else "waiting"
            counts[st] = counts.get(st, 0) + 1
            chapters.append({"projectId": pid, "title": row.get("title") or pid, "state": st})
        books.append({"collection": col, "title": b.get("title") or col,
                      "selected": col in q["selected"], "expanded": bool(q["expanded"].get(col)),
                      "chapterCount": len(chapters), **counts, "chapters": chapters})
    selected_books = [b for b in books if b["selected"]]
    totals = {k: sum(b.get(k, 0) for b in selected_books) for k in ("chapterCount", "cached", "running", "queued", "paused", "waiting")}
    totals["selectedBooks"] = len(selected_books)
    active_jobs = [j for j in jobs if j.get("status") in ACTIVE_JOB]
    queue_active_jobs = [j for j in active_jobs if j.get("queueRunId")]
    # The compact UI queue bar takes activeJobs[0].  Jobs are stored newest
    # first, so without this ordering the most recently queued chapter hid
    # the chapter actually using the GPU.  Show running work first, then the
    # oldest waiting job.
    status_rank = {"running": 0, "loading_model": 1, "finishing": 2, "queued": 3}
    active_jobs_display = sorted(
        active_jobs,
        key=lambda j: (status_rank.get(str(j.get("status") or ""), 9), str(j.get("createdAt") or "")),
    )
    return {
        "ok": True, "version": 1, "selected": [x for x in q["selected"] if x in {b["collection"] for b in books}],
        "expanded": q["expanded"], "books": books, "totals": totals,
        "activeCount": len(active_jobs), "queueActiveCount": len(queue_active_jobs),
        "activeJobs": [{
            "id": j["id"], "projectId": j.get("projectId"), "title": j.get("title") or "",
            "collection": j.get("collection") or "", "status": j.get("status") or "",
            "queueRunId": j.get("queueRunId") or "", "progress": j.get("progress") or {},
        } for j in active_jobs_display[:20]],
        "lastRun": q.get("lastRun") or {}, "updatedAt": q.get("updatedAt") or "",
    }


def update_queue_state(payload: dict | None) -> dict:
    """Persist book checkboxes / expanded shelves without starting any work."""
    payload = payload if isinstance(payload, dict) else {}
    with _file_lock(data_root()):
        q = _queue_load()
        if "selected" in payload:
            q["selected"] = _valid_collections(payload.get("selected"))
        if "expanded" in payload:
            incoming = payload.get("expanded")
            if not isinstance(incoming, dict):
                raise IconLabError("expanded must map book names to true/false.", 400)
            valid = {b["collection"] for b in book_catalog()}
            for col, value in incoming.items():
                if str(col) in valid:
                    q["expanded"][str(col)] = bool(value)
        q = _queue_save(q)
    return {"ok": True, "queue": _queue_context(), "saved": {"selected": q["selected"], "expanded": q["expanded"]}}


def _job_matches_current_project(job: dict, project: dict) -> bool:
    """A paused job may only be resumed if its frozen prompt/refs are current."""
    if job.get("kind") != "starters":
        return False
    if job.get("brief") != _brief_snapshot(project):
        return False
    active = sorted([r for r in project.get("references") or []
                     if r.get("active", True) and not r.get("removedAt")], key=lambda r: int(r.get("order") or 0))
    current = [(r.get("id"), r.get("sha256")) for r in active]
    frozen = [(r.get("id"), r.get("sha256")) for r in (job.get("references") or [])]
    return current == frozen


def _latest_resumable_queue_job(pid: str, project: dict) -> dict | None:
    for j in _all_jobs():
        if (j.get("projectId") == pid and j.get("queueRunId")
                and j.get("status") in ("canceled", "interrupted", "error") and j.get("resumable")
                and _job_matches_current_project(j, project)):
            return j
    return None


def start_book_queue(collections: list[str] | None = None, *, remember: bool = True,
                     auto_icons: bool = False) -> dict:
    """Prepare and enqueue missing four-slot source sets for selected books.

    Grounding happens first for every chapter (even cached ones) so opening a
    previously generated book gets its saved story context and references.
    Chapters with one complete A–D set are cached and skipped.  Active jobs and
    matching paused/resumable jobs are reused rather than duplicated.  All new
    jobs carry the same ``queueRunId``; the existing managed worker claims
    them one at a time and unloads when the queue is empty.  With
    ``auto_icons=True`` the worker also creates the normal eight pixel icon
    options from the completed job's first usable source (never choosing a
    winner), and cached chapters without candidates get the same CPU-only
    follow-up immediately.
    """
    from . import iconlab_context

    _archive_projects()
    q = _queue_load()
    if collections is None:
        collections = list(q["selected"])
    collections = _valid_collections(list(collections))
    if not collections:
        raise IconLabError("Tick at least one book, or choose a book to fill.", 400)
    all_rows = list_projects()
    selected_rows = [r for r in all_rows if (r.get("collection") or "Other") in collections]
    if not selected_rows:
        raise IconLabError("No chapters were found for the selected books.", 404)
    # Preparation is local, CPU-only and read-only towards the old research
    # archive.  A grounding hiccup must not stop an already-usable project.
    prep_warnings = []
    for row in selected_rows:
        try:
            iconlab_context.enrich_project(row["id"])
        except Exception as exc:
            prep_warnings.append({"projectId": row["id"], "title": row.get("title") or row["id"],
                                  "error": "%s: %s" % (type(exc).__name__, exc)})
    active_pids = {j.get("projectId") for j in _all_jobs() if j.get("status") in ACTIVE_JOB}
    run_id = "queue-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
    queued, resumed, errors = [], [], []
    already_full = already_running = 0
    auto_icons_made = 0
    auto_icon_warnings = []
    # Unattended book queues are H3-only.  Qwen remains usable for explicit
    # manual experiments/resumes, but a missing H3 runtime must never make a
    # large queue silently fall back to the model that produced unusable art.
    runtime_ready, runtime_missing = _runtime_ready(MINIMAX_IMAGE_ENGINE)
    for row in selected_rows:
        pid = row["id"]
        p = _load_project(pid)
        if _has_full_source_set(p):
            already_full += 1
            if auto_icons:
                try:
                    autores = auto_make_icon_options(pid, None)
                    if autores.get("made"):
                        auto_icons_made += 1
                except Exception as exc:
                    auto_icon_warnings.append({"projectId": pid, "title": p.get("title") or pid,
                                               "error": "%s: %s" % (type(exc).__name__, exc)})
            continue
        if pid in active_pids:
            already_running += 1
            continue
        paused = _latest_resumable_queue_job(pid, p)
        if paused is not None and runtime_ready and _job_uses_h3_image(paused):
            try:
                if auto_icons and not paused.get("autoIcons"):
                    paused["autoIcons"] = True
                    paused["updatedAt"] = utcnow()
                    _write_json(_job_path(paused["id"]), paused)
                job = resume_job(paused["id"])
                resumed.append({"projectId": pid, "title": p.get("title") or pid, "jobId": job["id"], "resumed": True})
                continue
            except IconLabError as exc:
                errors.append({"projectId": pid, "title": p.get("title") or pid, "error": str(exc)})
                # fall through to a fresh queue job if runtime is available
        if not runtime_ready:
            errors.append({"projectId": pid, "title": p.get("title") or pid,
                           "error": "Bulk source generation uses local MiniMax-H3-Image only; its runtime is unavailable. Missing: "
                                    + "; ".join(runtime_missing)})
            continue
        try:
            job = enqueue_job(pid, {"kind": "starters", "guidance": "", "queueRunId": run_id,
                                    "engine": MINIMAX_IMAGE_ENGINE, "autoIcons": bool(auto_icons)})
            queued.append({"projectId": pid, "title": p.get("title") or pid, "jobId": job["id"]})
        except IconLabError as exc:
            errors.append({"projectId": pid, "title": p.get("title") or pid, "error": str(exc)})
    if not queued and not resumed and errors and not already_full and not already_running:
        # A pure failure (most often missing local runtime) should be explicit,
        # not an innocent-looking "0 queued" success.
        raise IconLabError(errors[0]["error"], 503 if not runtime_ready else 409)
    with _file_lock(data_root()):
        q = _queue_load()
        if remember:
            q["selected"] = collections
        q["lastRun"] = {"runId": run_id, "at": utcnow(), "collections": collections,
                        "queued": len(queued), "resumed": len(resumed), "errors": len(errors),
                        "autoIcons": bool(auto_icons)}
        _queue_save(q)
    state = _queue_context()
    return {"ok": True, "runId": run_id, "collections": collections,
            "collection": collections[0] if len(collections) == 1 else "",
            "queued": len(queued) + len(resumed), "newQueued": len(queued), "resumed": len(resumed),
            "alreadyFull": already_full, "alreadyRunning": already_running,
            "enginePolicy": "minimax_h3_image_only",
            "autoIcons": bool(auto_icons), "autoIconsMade": auto_icons_made,
            "autoIconWarnings": auto_icon_warnings,
            "jobs": queued + resumed, "errors": errors + prep_warnings,
            "queue": state, "projects": list_projects(), "engine": engine_status()}


def pause_book_queue() -> dict:
    """Cancel queued/running jobs created by the book queue (never manual jobs)."""
    active = [j for j in _all_jobs() if j.get("status") in ACTIVE_JOB and j.get("queueRunId")]
    # Write every cancel marker first so a keep-warm respawn cannot claim the
    # next queued batch item while we are still canceling the current one.
    for j in active:
        _cancel_path(j["id"]).parent.mkdir(parents=True, exist_ok=True)
        _cancel_path(j["id"]).write_text(utcnow(), encoding="utf-8")
    canceled = 0
    errors = []
    for j in sorted(active, key=lambda x: str(x.get("createdAt") or "")):
        try:
            after = cancel_job(j["id"])
            if after.get("status") == "canceled":
                canceled += 1
        except Exception as exc:
            errors.append({"jobId": j["id"], "error": str(exc)})
    return {"ok": True, "paused": canceled, "activeFound": len(active), "errors": errors,
            "queue": _queue_context(), "projects": list_projects(), "engine": engine_status()}


def request_book_autofill(collection: str) -> dict:
    """Explicit book choice fills every missing A–D source set in the background.

    Single-book browsing keeps the original source-only flow.  Use the book
    checkboxes + Load selected, or the library batch, for the full AFK pipeline
    with pixel icon options.
    """
    col = str(collection or "").strip()
    if not col:
        raise IconLabError("Choose a book first.", 400)
    if not any((p.get("collection") or "Other") == col for p in list_projects()):
        raise IconLabError("That book is not in Icon Lab yet.", 404)
    return start_book_queue([col], remember=False)


def _summarize(project: dict) -> dict:
    state = project.get("state") or _derive_state(project)
    if project.get("origin") == "archive-round2" and not project.get("ladderBuilt") and state in (
            "raw_feedback_shortlisted", "sharpness_stages_ready"):
        # Candidate files are built on first open; the archived raw is already
        # shortlisted and its stage review is the intended landing state.
        state = "sharpness_stages_ready"
    quick = _ensure_quick(project)
    wcid = (project.get("winner") or {}).get("candidateId") or ""
    thumb_url = _asset_url(project["id"], wcid) if wcid else ""
    cover_is_icon = bool(wcid)
    if not thumb_url and project.get("raws"):
        thumb_url = _asset_url(project["id"], project["raws"][-1]["id"])
        cover_is_icon = False
    if not thumb_url and (project.get("original") or {}).get("assetId"):
        thumb_url = _asset_url(project["id"], project["original"]["assetId"])
        cover_is_icon = True
    applies = project.get("applies") or []
    last_apply = applies[-1] if applies else {}
    live_applied = bool(last_apply.get("status") == "applied" and not last_apply.get("rolledBackAt"))
    accepted = project.get("acceptedWinner") or {}
    winner_chosen = (project.get("winner") or {}).get("candidateId") or ""
    accepted_current = bool(winner_chosen and accepted.get("candidateId") == winner_chosen)
    return {
        "id": project["id"], "title": project.get("title") or "Untitled",
        "collection": project.get("collection") or "", "origin": project.get("origin") or "",
        "state": state, "stateLabel": _state_label(state),
        "priorDecision": project.get("priorDecision"), "winnerCandidateId": wcid, "coverUrl": thumb_url, "coverIsIcon": cover_is_icon,
        "rawCount": len(project.get("raws") or []), "candidateCount": len(project.get("candidates") or []),
        "shortlistedCount": sum(1 for r in project.get("raws") or [] if r.get("shortlisted")),
        "archiveItemId": (project.get("library") or {}).get("archiveItemId") or "",
        "replaceAuthorized": bool(project.get("replaceAuthorized")), "updatedAt": project.get("updatedAt") or "",
        "qcCount": len(project.get("qcFlags") or []), "libraryVerified": bool((project.get("library") or {}).get("verified")),
        "quickStep": quick.get("step") if quick.get("step") in ("sources", "icons", "final") else "sources",
        "quickRound": quick.get("round") or 0,
        "cardId": (project.get("library") or {}).get("cardId") or "",
        "hasFullSourceSet": _has_full_source_set(project),
        "storyContext": {
            "available": bool((project.get("storyContext") or {}).get("available")),
            "sourceKind": (project.get("storyContext") or {}).get("sourceKind") or "",
            "mainIdea": (project.get("storyContext") or {}).get("mainIdea") or "",
            "hasTranscript": bool((project.get("storyContext") or {}).get("hasTranscript")),
            "hasSavedPage": bool((project.get("storyContext") or {}).get("hasSavedPage")),
        },
        "acceptedWinnerCandidateId": ((project.get("acceptedWinner") or {}).get("candidateId") or "")
            if (project.get("acceptedWinner") or {}).get("candidateId") == (project.get("winner") or {}).get("candidateId") else "",
        "acceptedCurrent": accepted_current,
        "liveApplied": live_applied,
        "liveAppliedAt": (last_apply.get("appliedAt") or "") if live_applied else "",
        "liveReuse": (dict(project["liveReuse"]) if project.get("liveReuse")
                       and not accepted_current else None),
    }


def list_projects() -> list[dict]:
    _archive_projects()
    if not _projects_dir().is_dir():
        return []
    rows = []
    for path in _projects_dir().glob("*/project.json"):
        project = _read_json(path)
        if (isinstance(project, dict) and project.get("id")
                and project.get("lifecycle") != "superseded"):
            rows.append(_summarize(project))
    priority = {"matilda-11": 0, "matilda-07": 1, "seuss-16": 2, "seuss-20": 3, "seuss-10": 4, "seuss-01": 5}
    rows.sort(key=lambda r: (priority.get(r["id"], 50), r.get("collection") or "", r.get("title") or "", r["id"]))
    return rows


def _attach_active_job(project: dict) -> dict:
    active = []
    latest = None
    for job in _all_jobs():
        if job.get("projectId") == project.get("id"):
            if latest is None:
                latest = job
            if job.get("status") in ACTIVE_JOB:
                active.append(job)
    active.sort(key=lambda j: str(j.get("createdAt") or ""))
    project["activeJobs"] = [job_view(j) for j in active]
    project["latestJob"] = job_view(latest)
    project["_activeJobKind"] = active[0].get("kind") if active else ""
    if active:
        project["activeJob"] = active[0]
    else:
        project["activeJob"] = None
    return project


def _view(project: dict) -> dict:
    pid = project["id"]
    project = json.loads(json.dumps(project))
    project["state"] = _derive_state(project)
    project["stateLabel"] = _state_label(project["state"])
    project["quick"] = _ensure_quick(project)
    project["titleLabels"] = STATE_LABELS
    project["roles"] = ROLES
    project["importance"] = IMPORTANCE
    project["colorCount"] = COLOUR_COUNT
    project["stageCatalog"] = _stage_catalog()
    project["paletteCatalog"] = _palette_catalog()
    project["assets"] = {aid: {"url": _asset_url(pid, aid), "mime": info.get("mime", "image/png")}
                         for aid, info in (project.get("assets") or {}).items()}
    if project.get("original"):
        project["original"]["url"] = _asset_url(pid, project["original"]["assetId"])
    for ref in project.get("references") or []:
        ref["url"] = _asset_url(pid, ref["id"])
    for raw in project.get("raws") or []:
        raw["url"] = _asset_url(pid, raw["id"])
    winner = (project.get("winner") or {}).get("candidateId")
    for cand in project.get("candidates") or []:
        cand["url"] = _asset_url(pid, cand["id"])
        cand["isWinner"] = cand["id"] == winner
    project.pop("_activeJobKind", None)
    return project


def _stage_catalog() -> list[dict]:
    # Kept free of NumPy/Pillow imports: the main process can describe recipes
    # without doing any image work.
    return [
        {"stage": 0, "key": "raw", "label": "Raw source", "summary": "Untouched illustration — not an icon yet"},
        {"stage": 1, "key": "soft", "label": "Soft", "summary": "mid32 palette-map blend — the older muted look", "default": False},
        {"stage": 2, "key": "balanced", "label": "Balanced", "summary": "mid48 palette-map — intermediate sharpness", "default": False},
        {"stage": 3, "key": "crisp", "label": "Crisp", "summary": "direct 16-colour block-majority — default anchor", "default": True},
        {"stage": 4, "key": "crisp_plus", "label": "Crisp+ / ink emphasis", "summary": "dark-edge reinforcement; can over-darken", "default": False},
    ]


def _palette_catalog() -> list[dict]:
    return [
        {"key": "classic", "label": "Classic", "summary": "Area-weighted median-cut palette"},
        {"key": "vivid", "label": "Vivid", "summary": "Saturation/contrast-retaining weighted palette for warm/gold/peach cues"},
    ]


def get_project(pid: str, ensure_legacy: bool = True) -> dict:
    _archive_projects()
    project = _load_project(pid)
    if ensure_legacy and not project.get("ladderBuilt") and project.get("origin") == "archive-round2":
        ensure_legacy_candidates(pid)
        project = _load_project(pid)
    project = _attach_active_job(project)
    project["state"] = _derive_state(project)
    return _view(project)


def asset_path(pid: str, asset_id: str) -> tuple[Path, str]:
    project = _load_project(pid)
    info = (project.get("assets") or {}).get(asset_id)
    if not isinstance(info, dict) or not info.get("file"):
        raise IconLabError("That project asset does not exist.", 404)
    path = _resolve_inside(_project_dir(pid), info["file"])
    if not path.is_file():
        raise IconLabError("That project asset file is missing.", 404)
    return path, info.get("mime") or "application/octet-stream"


# ---------------------------------------------------------------------------
# pixel finishing: crispness ladder, Vivid palette, legacy candidates
# ---------------------------------------------------------------------------


def _pil_open_rgba(path: Path):
    from PIL import Image
    image = Image.open(path)
    image.load()
    return image.convert("RGBA")


def _png_stats(icon) -> dict:
    import numpy as np
    final = np.asarray(icon.convert("RGBA"))
    opaque = final[final[..., 3] >= 128][:, :3].astype(np.float32)
    if not len(opaque):
        return {"opaqueColours": 0, "meanSaturation": 0.0, "meanLuma": 0.0, "darkFraction": 0.0}
    mx = opaque.max(axis=1)
    mn = opaque.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    luma = 0.2126 * opaque[:, 0] + 0.7152 * opaque[:, 1] + 0.0722 * opaque[:, 2]
    return {
        "opaqueColours": int(len(np.unique(opaque.astype(np.uint8), axis=0))),
        "meanSaturation": round(float(sat.mean()), 4),
        "meanLuma": round(float(luma.mean()), 2),
        "darkFraction": round(float((luma < 90).mean()), 4),
    }


def _png_palette_used(icon) -> int:
    return len(set(icon.convert("RGB").getdata()))


def _stage_recipe(stage: int, palette: str, colours: int, crop_box=None) -> str:
    pal = "Vivid palette (saturation/warmth weighted median cut, Colour ×1.24, Contrast ×1.08)" if palette == "vivid" else "Classic palette (area-weighted median cut)"
    if stage == 1:
        base = "LANCZOS to 32×32 → %d-colour palette → 2×2 majority vote → 16×16" % colours
    elif stage == 2:
        base = "LANCZOS to 48×48 → %d-colour palette → 3×3 majority vote → 16×16" % colours
    elif stage == 3:
        base = "Palette at source resolution → per-block majority vote directly to 16×16 (%d colours)" % colours
    else:
        base = "Direct 16×16 Crisp, plus ink fill (darkest used palette colour) in blocks with ≥20%% pixels below luma 90, %d colours" % colours
    recipe = base + "; " + pal + "; rounded alpha radius 2"
    if crop_box is not None:
        recipe += "; crop " + ",".join(str(int(v)) for v in crop_box) + " px"
    return recipe


def _render_ladder_for_raw(project: dict, raw: dict, *, crop_box=None, crop_label: str = "") -> list[dict]:
    """Write the eight complete ladder candidates for one raw/crop.

    Must be called while holding the project lock. Existing candidates are
    never overwritten or removed.
    """
    from . import iconlab_pixels

    pid = project["id"]
    project_dir = _project_dir(pid)
    raw_path = _resolve_inside(project_dir, raw["file"])
    raw_image = _pil_open_rgba(raw_path)
    suffix = ""
    if crop_box is not None:
        suffix = "--crop-" + hashlib.sha1(json.dumps([int(v) for v in crop_box]).encode()).hexdigest()[:8]
    existing = {c["id"] for c in project.get("candidates") or []}
    made: dict[tuple[int, str], dict] = {}
    infos: dict[tuple[int, str], dict] = {}
    for stage in (1, 2, 3, 4):
        for palette in ("classic", "vivid"):
            cid = "%s--s%d-%s%s" % (raw["id"], stage, palette, suffix)
            if cid in existing:
                found = next(c for c in project["candidates"] if c["id"] == cid)
                made[(stage, palette)] = found
                infos[(stage, palette)] = found
                continue
            icon, info = iconlab_pixels.render_candidate(
                raw_image, stage, palette, colours=COLOUR_COUNT, crop_box=crop_box, rounding_radius=2)
            rel = "candidates/%s.png" % cid
            dest = project_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            icon.save(dest, "PNG", optimize=True)
            stage_row = iconlab_pixels.stage_info(stage)
            cand = {
                "id": cid, "rawId": raw["id"], "kind": "ladder",
                "stage": stage, "stageKey": stage_row["key"], "stageLabel": stage_row["label"],
                "stageSummary": stage_row["summary"],
                "palette": palette,
                "paletteLabel": "Vivid" if palette == "vivid" else "Classic",
                "recipe": _stage_recipe(stage, palette, COLOUR_COUNT, crop_box),
                "defaultAnchor": bool(stage == 3 and palette == "classic" and crop_box is None),
                "recommended": bool(stage == 3 and palette == "classic" and crop_box is None),
                "legacy": False, "cropBox": list(crop_box) if crop_box is not None else None,
                "cropLabel": crop_label or ("Full frame" if crop_box is None else "Crop variant"),
                "file": rel, "sha256": _file_sha(dest), "seedColours": COLOUR_COUNT,
                "warnings": [], "qcNotices": [],
                "humanChecks": {"eyes_present": None, "face_reads": None, "key_prop_present": None, "colour_alive_1x": None},
                "note": "", "createdAt": utcnow(),
            }
            cand.update(info)
            project["candidates"].append(cand)
            _asset_add(project, cid, rel, "image/png")
            made[(stage, palette)] = cand
            infos[(stage, palette)] = cand
    # Warnings are derived by comparing Crisp+ with the same-palette Crisp.
    for palette in ("classic", "vivid"):
        plus = made.get((4, palette))
        base = infos.get((3, palette))
        if plus and base:
            plus["warnings"] = iconlab_pixels.over_dark_warning(plus, base)
    # Matilda-11 is the recorded crisp regression case.  The note is shown on
    # every Classic Crisp-family candidate, but it is advisory and does not
    # remove the candidate or auto-veto a human's choice.
    for flag in project.get("qcFlags") or []:
        if flag.get("kind") == "curator-regression" and flag.get("stage") == 3:
            for palette in ("classic", "vivid"):
                c = made.get((3, palette))
                if c and not any(n.get("kind") == "curator-regression" for n in c.get("qcNotices") or []):
                    c.setdefault("qcNotices", []).append({
                        "kind": "curator-regression", "severity": "warning",
                        "text": flag["text"],
                    })
    return [made[(s, p)] for s in (1, 2, 3, 4) for p in ("classic", "vivid")]


def _legacy_file_copy(project: dict, raw: dict, src: Path, cid: str, meta: dict) -> dict | None:
    if not src.is_file() or cid in {c["id"] for c in project["candidates"]}:
        return None
    pid = project["id"]
    rel = "candidates/%s.png" % cid
    dest = _project_dir(pid) / rel
    _copy_immutable(src, dest)
    icon = _pil_open_rgba(dest)
    cand = {
        "id": cid, "rawId": raw["id"], "kind": "legacy", "legacy": True,
        "file": rel, "sha256": _file_sha(dest), "createdAt": utcnow(),
        "defaultAnchor": False, "recommended": False, "warnings": [], "qcNotices": [],
        "humanChecks": {"eyes_present": None, "face_reads": None, "key_prop_present": None, "colour_alive_1x": None},
        "note": "", "cropBox": None, "cropLabel": "Full frame",
    }
    cand.update(_png_stats(icon))
    cand.update(meta)
    project["candidates"].append(cand)
    _asset_add(project, cid, rel, "image/png")
    return cand


def _extract_pre24box16_prototype(dest: Path) -> dict | None:
    """Revive the right-hand pre24box16 tile from the archived comparison PNG.

    No original single-file prototype survived in the archive.  The comparison
    sheet shows it at 8×; each 16×16 colour is recovered from the centre of its
    8×8 display cell (averaging the central 4×4 source pixels to suppress JPEG
    ringing).  The result is stored as its own explicitly named candidate —
    never substituted for the final.
    """
    src = archive_root() / "sheets" / "candidates" / "matilda07-prototype-vs-final.png"
    if not src.is_file():
        return None
    try:
        import numpy as np
        from PIL import Image
        arr = np.asarray(Image.open(src).convert("RGB"))
        if arr.shape[0] < 158 or arr.shape[1] < 298:
            return None
        x0, y0, cell = 170, 30, 8
        out = np.zeros((16, 16, 4), dtype=np.uint8)
        for row in range(16):
            for col in range(16):
                cy = y0 + row * cell + 4
                cx = x0 + col * cell + 4
                patch = arr[cy - 2:cy + 2, cx - 2:cx + 2]
                out[row, col, :3] = np.clip(np.rint(patch.reshape(-1, 3).mean(axis=0)), 0, 255)
                out[row, col, 3] = 255
        icon = Image.fromarray(out, "RGBA")
        dest.parent.mkdir(parents=True, exist_ok=True)
        icon.save(dest, "PNG", optimize=True)
        return {"sha256": _file_sha(dest), "stats": _png_stats(icon)}
    except Exception:
        return None


def ensure_legacy_candidates(pid: str) -> None:
    with _project_lock(pid):
        project = _load_project(pid)
        if project.get("ladderBuilt"):
            return
        raw = next((r for r in project.get("raws") or [] if r.get("id") == "raw-archive"), None)
        if raw is None:
            project["ladderBuilt"] = True
            _write_json(_project_path(pid), project)
            return
        _render_ladder_for_raw(project, raw)
        iid = (project.get("archive") or {}).get("itemId") or pid
        root = archive_root()
        # Preserve the archived final and archived crisp pass as named options.
        _legacy_file_copy(project, raw, root / "icons" / f"{iid}.png", raw["id"] + "--legacy-final", {
            "stage": 1, "stageKey": "soft", "stageLabel": "Archived Round 2 final",
            "stageSummary": "Preserved legacy final (mid32 palette-map)", "palette": "classic",
            "paletteLabel": "Classic · legacy", "legacyLabel": "Archived Round 2 selected final",
            "recipe": "Exact archived Round 2 final PNG (mid32 palette-map, 16 colours); kept as a named compare candidate.",
            "seedColours": 16, "paletteUsed": 16,
        })
        _legacy_file_copy(project, raw, root / "iterations" / iid / "crisp-direct16.png", raw["id"] + "--legacy-crisp", {
            "stage": 3, "stageKey": "crisp", "stageLabel": "Archived Round 2 Crisp",
            "stageSummary": "Preserved legacy crisp-direct16 pass", "palette": "classic",
            "paletteLabel": "Classic · legacy", "legacyLabel": "Archived Round 2 crisp-direct16",
            "recipe": "Exact archived Round 2 crisp-direct16 PNG: palette at source resolution → block majority → rounded alpha.",
            "seedColours": 16, "paletteUsed": 16,
        })
        # An archived audit's pass verdict must not talk over the known
        # Matilda-11 regression: attach the same human warning to legacy crisp.
        if iid == "matilda-11":
            notice = {"kind": "curator-regression", "severity": "warning",
                      "text": "Curator regression note: this archived crisp pass lost the boy’s eyes. Inspect 1×/3× and choose an alternate or request another pass — not automatically signed off."}
            for cand in project["candidates"]:
                if cand.get("rawId") == raw["id"] and cand.get("stage") == 3 and cand.get("palette") == "classic":
                    if not any(n.get("kind") == "curator-regression" for n in cand.get("qcNotices") or []):
                        cand.setdefault("qcNotices", []).append(dict(notice))
        if iid == "matilda-07":
            cid = raw["id"] + "--prototype-pre24box16"
            if cid not in {c["id"] for c in project["candidates"]}:
                rel = "candidates/%s.png" % cid
                recovered = _extract_pre24box16_prototype(_project_dir(pid) / rel)
                if recovered:
                    cand = {
                        "id": cid, "rawId": raw["id"], "kind": "prototype", "legacy": True,
                        "stage": None, "stageKey": "prototype", "stageLabel": "pre24box16 prototype",
                        "stageSummary": "Named historical prototype — not identical to the archived final",
                        "palette": "prototype", "paletteLabel": "pre24box16", "legacyLabel": "Revived named prototype",
                        "recipe": "pre24box16 prototype, revived from the 8× tile in the archived matilda07-prototype-vs-final comparison; opaque RGBA, no silent substitution.",
                        "file": rel, "sha256": recovered["sha256"], "createdAt": utcnow(),
                        "defaultAnchor": False, "recommended": False, "warnings": [],
                        "qcNotices": [{"kind": "prototype-unresolved", "severity": "info",
                                       "text": "Unresolved head-to-head candidate: the prototype is visually different from the current final. User chooses; no swap has been made."}],
                        "humanChecks": {"eyes_present": None, "face_reads": None, "key_prop_present": None, "colour_alive_1x": None},
                        "note": "", "cropBox": None, "cropLabel": "Full frame",
                        "provenance": {
                            "evidence": "sheets/candidates/matilda07-prototype-vs-final.png",
                            "method": "8× nearest-neighbour display; block-centre colour recovery (central 4×4 average); opaque RGBA",
                            "note": "No standalone prototype file remained in the archive. Pixel colours are a faithful recovery from the preserved comparison evidence.",
                        },
                    }
                    cand.update(recovered["stats"])
                    project["candidates"].append(cand)
                    _asset_add(project, cid, rel, "image/png")
        project["ladderBuilt"] = True
        project["state"] = _derive_state(project)
        _event(project, "pixel-ladder-built", rawId=raw["id"], candidates=len(project["candidates"]),
               note="Classic and Vivid stages 1–4 plus preserved archive candidates.")
        _write_json(_project_path(pid), project)


def generate_ladder(pid: str, payload: dict) -> dict:
    raw_id = str(payload.get("rawId") or "").strip()
    crop_in = payload.get("cropBox")
    with _project_lock(pid):
        project = _load_project(pid)
        raw = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
        if raw is None:
            raise IconLabError("Pick an existing raw starter before generating sharpness stages.", 404)
        if not raw.get("shortlisted") and not payload.get("allowUnshortlisted"):
            raise IconLabError("Keep this raw starter for pixelisation first — sharpness stages are never generated silently.", 409)
        project_dir = _project_dir(pid)
        raw_image = _pil_open_rgba(_resolve_inside(project_dir, raw["file"]))
        crop_box = None
        crop_label = ""
        if crop_in is not None:
            if not isinstance(crop_in, (list, tuple)) or len(crop_in) != 4:
                raise IconLabError("Crop must be four numbers: left, top, right, bottom (0–1 fractions of the raw).", 400)
            try:
                frac = [float(v) for v in crop_in]
            except (TypeError, ValueError):
                raise IconLabError("Crop values must be numbers from 0 to 1.", 400)
            if any(v < 0 or v > 1 for v in frac) or frac[2] <= frac[0] or frac[3] <= frac[1]:
                raise IconLabError("Crop needs 0 ≤ left < right ≤ 1 and 0 ≤ top < bottom ≤ 1.", 400)
            w, h = raw_image.size
            crop_box = [max(0, int(round(frac[0] * w))), max(0, int(round(frac[1] * h))),
                        min(w, int(round(frac[2] * w))), min(h, int(round(frac[3] * h)))]
            if crop_box[2] - crop_box[0] < 16 or crop_box[3] - crop_box[1] < 16:
                raise IconLabError("That crop is smaller than 16×16 pixels. Make it a little larger.", 400)
            crop_label = "Crop %.0f–%.0f%% × %.0f–%.0f%%" % (frac[0] * 100, frac[2] * 100, frac[1] * 100, frac[3] * 100)
        existing_before = {c["id"] for c in project["candidates"]}
        made = _render_ladder_for_raw(project, raw, crop_box=crop_box, crop_label=crop_label)
        added = [c for c in made if c["id"] not in existing_before]
        if added:
            _event(project, "candidates-generated", rawId=raw_id, cropBox=crop_box,
                   added=[c["id"] for c in added], label=crop_label or "Full frame")
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return {"ok": True, "added": len(added), "candidates": [c["id"] for c in added]}


def auto_make_icon_options(pid: str, job_id: str | None = None) -> dict:
    """CPU-only auto-pixelisation for an opted-in batch queue.

    With ``job_id`` it uses the first non-rejected source from that completed
    two-to-four-slot starter job.  Without it, a cached complete A–D (or lean
    A–B) chapter that has
    no candidates or winner yet gets options from the first usable source of
    its latest complete set.  It builds the normal eight Soft/Balanced/Crisp/
    Crisp+ × Classic/Vivid options and opens Icons, but NEVER chooses a final
    winner, approves a replacement, or publishes anything.  Existing winner /
    candidates (and every raw) are preserved.
    """
    with _project_lock(pid):
        project = _load_project(pid)
        raws = project.get("raws") or []
        candidates = project.get("candidates") or []
        target = None

        def _slot_order(raw):
            slot = str(raw.get("slot") or "Z")
            return ("ABCD".find(slot) if slot in "ABCD" else 9, int(raw.get("version") or 1))

        if job_id:
            job_raws = [r for r in raws if str(r.get("jobId") or "") == str(job_id)]
            if not job_raws:
                return {"made": False, "reason": "no saved raws for this job"}
            job_doc = _read_json(_job_path(str(job_id)), {}) or {}
            expected = {str(s.get("slot") or "") for s in job_doc.get("slots") or [] if s.get("slot")}
            present = {str(r.get("slot") or "") for r in job_raws}
            if not expected:
                expected = {"A", "B"} if present <= {"A", "B"} else {"A", "B", "C", "D"}
            if not (2 <= len(expected) <= 4 and expected <= present):
                return {"made": False, "reason": "this job does not have its complete two-to-four source set"}
            ordered = sorted(job_raws, key=_slot_order)
            target = next((r for r in ordered if r.get("mark") != "reject"), None) or ordered[0]
            if any(c.get("rawId") == target.get("id") for c in candidates):
                return {"made": False, "reason": "already has icon options", "sourceRawId": target.get("id")}
        else:
            if (project.get("winner") or {}).get("candidateId"):
                return {"made": False, "reason": "a winner is already chosen"}
            if candidates:
                return {"made": False, "reason": "icon options already exist"}
            rounds: dict[int, set[str]] = {}
            for raw in raws:
                rounds.setdefault(int(raw.get("round") or 1), set()).add(str(raw.get("slot") or ""))
            full = sorted(rnd for rnd, slots in rounds.items()
                          if 2 <= len(slots) <= 4 and slots <= {"A", "B", "C", "D"})
            if not full:
                return {"made": False, "reason": "no complete two-to-four-slot source set"}
            rnd = full[-1]
            ordered = sorted([r for r in raws if int(r.get("round") or 1) == rnd], key=_slot_order)
            target = next((r for r in ordered if r.get("mark") != "reject"), None) or ordered[0]
            if any(c.get("rawId") == target.get("id") for c in candidates):
                return {"made": False, "reason": "already has icon options", "sourceRawId": target.get("id")}

        now = utcnow()
        raw_id = target["id"]
        if not target.get("shortlisted"):
            target["shortlisted"] = True
            target["shortlistedAt"] = now
            target["shortlistedBy"] = "automatic batch queue (icon options only; no winner chosen)"
            _event(project, "raw-kept-for-pixelisation", rawId=raw_id, slot=target.get("slot"),
                   version=target.get("version"), round=target.get("round"))
        before = {c["id"] for c in candidates}
        made = _render_ladder_for_raw(project, target)
        added = [c for c in made if c["id"] not in before]
        quick = _ensure_quick(project)
        quick["round"] = int(target.get("round") or 1)
        quick["sourceWinnerId"] = raw_id
        quick["step"] = "icons"
        provenance = {
            "jobId": job_id or "", "sourceRawId": raw_id, "round": int(target.get("round") or 1),
            "candidatesAdded": len(added), "madeAt": now, "auto": True,
            "note": "Icon options were generated automatically; no final icon was chosen, approved or published.",
        }
        project["autoIconOptions"] = provenance
        project.setdefault("autoIconHistory", []).append(dict(provenance))
        project["state"] = _derive_state(project)
        project["updatedAt"] = now
        _event(project, "auto-icon-options-ready", rawId=raw_id, round=int(target.get("round") or 1),
               candidates=len(added), jobId=job_id or "", note="Automatic icon options only; no winner chosen.")
        _write_json(_project_path(pid), project)
    return {"made": bool(added), "sourceRawId": raw_id, "candidatesAdded": len(added),
            "round": int(target.get("round") or 1), "jobId": job_id or ""}


def make_reference_source(pid: str, rid: str, payload: dict | None = None) -> dict:
    """Turn the saved crop/focus of a reference into a local source image.

    ``mode="source"`` adds it as a new raw set so it can be kept/refined and
    later sent through the normal sharpness ladder.  ``mode="pixel"`` does the
    same and immediately renders the eight Soft/Balanced/Crisp/Crisp+ ×
    Classic/Vivid candidates, landing on Icons.  Nothing is overwritten and no
    model/GPU is used; the original reference file is never modified.
    """
    payload = payload if isinstance(payload, dict) else {}
    mode = str(payload.get("mode") or "source")
    if mode not in ("source", "pixel"):
        raise IconLabError("Reference conversion mode must be source or pixel.", 400)
    import hashlib as _hashlib
    from PIL import Image

    with _project_lock(pid):
        project = _load_project(pid)
        ref = next((r for r in project.get("references") or [] if r.get("id") == rid), None)
        if ref is None:
            raise IconLabError("That reference does not exist in this project.", 404)
        src = _resolve_inside(_project_dir(pid), ref["file"])
        if not src.is_file():
            raise IconLabError("The reference image file is missing from the project store.", 409)
        try:
            with Image.open(src) as opened:
                opened.load()
                image = opened.convert("RGBA")
        except Exception as exc:
            raise IconLabError("That reference could not be opened as an image: %s" % exc, 415)
        focus = ref.get("focus") if isinstance(ref.get("focus"), dict) else {}
        try:
            fx, fy, fs = float(focus.get("x", 0.5)), float(focus.get("y", 0.5)), float(focus.get("size", 1.0))
        except (TypeError, ValueError):
            fx, fy, fs = 0.5, 0.5, 1.0
        fx = max(0.0, min(1.0, fx)); fy = max(0.0, min(1.0, fy)); fs = max(0.1, min(1.0, fs))
        w, h = image.size
        side = max(16, int(round(min(w, h) * fs)))
        left = max(0, min(w - side, int(round(fx * w - side / 2))))
        top = max(0, min(h - side, int(round(fy * h - side / 2))))
        cropped = image.crop((left, top, left + side, top + side))
        if side < 256:
            # Small references (even a 16×16 original icon) remain usable as a
            # local source.  The ladder still does its own crisp downsample.
            cropped = cropped.resize((512, 512), Image.Resampling.LANCZOS)
        elif side > 1024:
            cropped = cropped.resize((1024, 1024), Image.Resampling.LANCZOS)
        raw_id = "raw-ref-" + _hashlib.sha1(
            ("%s|%s|%.6f|%.6f|%.6f" % (rid, ref.get("sha256") or "", fx, fy, fs)).encode("utf-8")
        ).hexdigest()[:10]
        raw = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
        now = utcnow()
        if raw is None:
            buf = io.BytesIO()
            cropped.save(buf, "PNG", optimize=True)
            data = buf.getvalue()
            rel = "raws/%s.png" % raw_id
            dest = _resolve_inside(_project_dir(pid), rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as handle:
                handle.write(data)
            rounds = sorted({int(r.get("round") or 1) for r in project.get("raws") or []})
            rnd = (max(rounds) + 1) if rounds else 1
            used = {
                "id": rid, "filename": ref.get("filename"), "sha256": ref.get("sha256"),
                "role": ref.get("role"), "roleLabel": ROLES.get(ref.get("role"), ref.get("role")),
                "importance": ref.get("importance"), "note": ref.get("note") or "",
                "focus": {"x": fx, "y": fy, "size": fs},
            }
            raw = {
                "id": raw_id, "slot": "A", "round": rnd, "version": 1,
                "label": "A · Reference crop · v1", "origin": "reference-crop",
                "jobId": "", "file": rel, "sha256": _sha(data), "bytes": len(data),
                "width": int(cropped.width), "height": int(cropped.height), "createdAt": now,
                "shortlisted": False, "mark": "", "feedback": "", "feedbackHistory": [], "comments": [],
                "parentRawId": None, "feedbackUsed": "",
                "roundGuidance": "Made directly from the user-cropped reference image — no generation model was used.",
                "briefSnapshot": _brief_snapshot(project),
                "generation": {
                    "source": "User-cropped local reference (no model)", "pipeline": "reference-crop",
                    "prompt": "", "template": "Reference crop", "seed": None,
                    "timestamp": now, "rawSize": [int(cropped.width), int(cropped.height)],
                    "referenceId": rid, "referenceFocus": {"x": fx, "y": fy, "size": fs},
                    "focusBox": [int(left), int(top), int(left + side), int(top + side)],
                    "sourceDimensions": [int(w), int(h)],
                },
                "referencesUsed": [used],
            }
            project["raws"].append(raw)
            _asset_add(project, raw_id, rel, "image/png")
            ids = ref.setdefault("usedByRawIds", [])
            if raw_id not in ids:
                ids.append(raw_id)
            _event(project, "reference-crop-source-ready", rawId=raw_id, referenceId=rid,
                   round=rnd, focus=raw["generation"]["referenceFocus"], sha256=raw["sha256"])
        if mode == "pixel":
            if not raw.get("shortlisted"):
                raw["shortlisted"] = True
                raw["shortlistedAt"] = now
                raw["shortlistedBy"] = "explicit reference → pixel action"
                _event(project, "raw-kept-for-pixelisation", rawId=raw_id, slot=raw.get("slot"),
                       version=raw.get("version"), round=raw.get("round"))
            _render_ladder_for_raw(project, raw)
        quick = _ensure_quick(project)
        quick["round"] = int(raw.get("round") or 1)
        quick["sourceWinnerId"] = raw_id
        quick["step"] = "icons" if mode == "pixel" else "sources"
        project["state"] = _derive_state(project)
        project["updatedAt"] = now
        _write_json(_project_path(pid), project)
    return get_project(pid, ensure_legacy=False)


# ---------------------------------------------------------------------------
# briefs, references and raw-stage feedback
# ---------------------------------------------------------------------------


def update_project(pid: str, payload: dict, ensure_legacy: bool = True) -> dict:
    def apply(project):
        changed = False
        had_quick = json.dumps(project.get("quick"), sort_keys=True) if isinstance(project.get("quick"), dict) else None
        quick = _ensure_quick(project)
        if isinstance(payload.get("quick"), dict):
            incoming = payload["quick"]
            if "round" in incoming:
                try:
                    rnd = int(incoming["round"])
                except (TypeError, ValueError):
                    raise IconLabError("Workflow round must be an integer.", 400)
                rounds = {int(r.get("round") or 1) for r in project.get("raws") or []}
                if rounds and rnd not in rounds:
                    raise IconLabError("That source-art set no longer exists.", 404)
                if quick.get("round") != rnd:
                    quick["round"] = rnd
                    raw = next((r for r in project.get("raws") or [] if r.get("id") == quick.get("sourceWinnerId")), None)
                    if raw is None or int(raw.get("round") or 1) != rnd:
                        quick["sourceWinnerId"] = ""
            if "step" in incoming:
                if incoming["step"] not in ("sources", "icons", "final"):
                    raise IconLabError("Workflow step must be sources, icons or final.", 400)
                quick["step"] = incoming["step"]
            if "palette" in incoming:
                if incoming["palette"] not in ("classic", "vivid"):
                    raise IconLabError("Palette must be classic or vivid.", 400)
                quick["palette"] = incoming["palette"]
            if "sourceWinnerId" in incoming:
                sid = str(incoming["sourceWinnerId"] or "")
                if sid:
                    raw = next((r for r in project.get("raws") or [] if r.get("id") == sid), None)
                    if raw is None:
                        raise IconLabError("That source image is not part of this project.", 404)
                    if int(raw.get("round") or 1) != int(quick.get("round") or 0):
                        raise IconLabError("Choose a source image from the visible source set.", 400)
                quick["sourceWinnerId"] = sid
        if isinstance(payload.get("brief"), dict):
            allowed = ("hero", "mustShow", "layout", "palette", "extra", "negative", "notes", "style")
            before = {k: project["brief"].get(k, "") for k in allowed}
            for key in allowed:
                if key in payload["brief"]:
                    value = payload["brief"][key]
                    if not isinstance(value, str):
                        raise IconLabError("Brief field %s must be text." % key, 400)
                    value = value.strip()
                    if len(value) > 12000:
                        raise IconLabError("That brief field is too long (12,000 characters max).", 400)
                    if project["brief"].get(key, "") != value:
                        project["brief"][key] = value
                        changed = True
            if changed:
                project.setdefault("briefHistory", []).append({"at": utcnow(), "previous": before})
                project["briefRevision"] = int(project.get("briefRevision") or 1) + 1
                project["briefOrigin"] = "user"
                _event(project, "brief-updated", revision=project["briefRevision"])
        if "notes" in payload:
            if not isinstance(payload["notes"], str):
                raise IconLabError("Project notes must be text.", 400)
            value = payload["notes"].strip()[:12000]
            if project.get("notes", "") != value:
                project["notes"] = value
                changed = True
                _event(project, "project-notes-updated")
        # User-dropped references can only be managed through the reference
        # endpoints; this prevents accidental replacement of real sources.
        if json.dumps(project.get("quick"), sort_keys=True) != had_quick:
            changed = True
            _event(project, "quick-workflow-state", step=quick.get("step"), round=quick.get("round"),
                   palette=quick.get("palette"), sourceWinnerId=quick.get("sourceWinnerId"))
        project["state"] = _derive_state(project)
        if not changed:
            return False
        return True

    _mutate_project(pid, apply)
    return get_project(pid, ensure_legacy=ensure_legacy)


def _clean_reference_bytes(data: bytes, filename: str) -> dict:
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise IconLabError("The dropped file was empty. Choose a readable image (PNG, JPEG, WebP, GIF, BMP or TIFF).", 400)
    if len(data) > MAX_REFERENCE_BYTES:
        raise IconLabError("“%s” is larger than the 20 MB reference limit. Resize it or choose a smaller file." % filename, 413)
    clean_name = Path(str(filename or "reference")).name
    clean_name = re.sub(r"[\x00-\x1f\x7f]", "", clean_name).strip()[:200] or "reference"
    ext = Path(clean_name).suffix.lower()
    try:
        from PIL import Image
        with Image.open(io.BytesIO(bytes(data))) as probe:
            probe.load()
            fmt = (probe.format or "").upper()
            dims = [int(probe.width), int(probe.height)]
            mode = probe.mode
    except Exception as exc:
        raise IconLabError("“%s” is not a readable image (%s). Nothing was attached — convert it to PNG/JPEG/WebP or re-export it." % (clean_name, type(exc).__name__), 415)
    if dims[0] < 1 or dims[1] < 1 or dims[0] > 30000 or dims[1] > 30000:
        raise IconLabError("“%s” has unusable image dimensions (%d×%d). Nothing was attached." % (clean_name, dims[0], dims[1]), 415)
    fmt_ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp", "TIFF": ".tif"}
    if fmt not in fmt_ext:
        raise IconLabError("“%s” uses unsupported image format %s. Nothing was attached — use PNG, JPEG, WebP, GIF, BMP or TIFF." % (clean_name, fmt or "unknown"), 415)
    if ext not in REF_EXT:
        ext = fmt_ext[fmt]
    return {"filename": clean_name, "ext": ext, "format": fmt, "dimensions": dims, "mode": mode,
            "mime": REF_MIME.get(ext, "application/octet-stream")}


def add_reference(pid: str, data: bytes, filename: str, role: str = "character_likeness",
                  importance: str = "inspiration_only", note: str = "", focus: str | dict | None = None) -> dict:
    _load_project(pid)
    info = _clean_reference_bytes(data, filename)
    role = role if role in ROLES else "character_likeness"
    importance = importance if importance in IMPORTANCE else "inspiration_only"
    note = str(note or "").strip()[:2000]
    focus_obj = {"x": 0.5, "y": 0.5, "size": 1.0}
    if focus:
        try:
            raw_focus = json.loads(focus) if isinstance(focus, str) else focus
            if isinstance(raw_focus, dict):
                fx, fy, fs = float(raw_focus.get("x", 0.5)), float(raw_focus.get("y", 0.5)), float(raw_focus.get("size", 1.0))
                if 0 <= fx <= 1 and 0 <= fy <= 1 and 0.1 <= fs <= 1:
                    focus_obj = {"x": fx, "y": fy, "size": fs}
        except Exception:
            raise IconLabError("Reference focus must be x, y and size fractions (size 0.1–1).", 400)
    with _project_lock(pid):
        project = _load_project(pid)
        used = {r["id"] for r in project["references"]}
        index = 1
        while "up-%04d" % index in used:
            index += 1
        rid = "up-%04d" % index
        rel = "references/%s/original%s" % (rid, info["ext"])
        dest = _resolve_inside(_project_dir(pid), rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as handle:
            handle.write(bytes(data))
        digest = _sha(bytes(data))
        row = {
            "id": rid, "origin": "user-upload", "active": True,
            "order": max([int(r.get("order") or 0) for r in project["references"]] or [0]) + 1,
            "filename": info["filename"], "storedName": "original" + info["ext"], "file": rel,
            "mime": info["mime"], "sha256": digest, "bytes": len(data),
            "dimensions": info["dimensions"], "format": info["format"], "mode": info["mode"],
            "uploadedAt": utcnow(), "addedAt": utcnow(), "role": role, "importance": importance,
            "note": note, "kind": "User-dropped reference",
            "provenance": {"source": "user-drag-drop-or-file-picker", "originalFilename": info["filename"],
                           "originalBytesUnmodified": True, "sha256": digest},
            "focus": focus_obj, "usedByRawIds": [],
        }
        project["references"].append(row)
        _asset_add(project, rid, rel, info["mime"])
        _event(project, "reference-added", referenceId=rid, filename=info["filename"], sha256=digest,
               dimensions=info["dimensions"], role=role, importance=importance)
        _write_json(_project_path(pid), project)
    view = get_project(pid)
    return {"reference": next(r for r in view["references"] if r["id"] == rid), "project": view}


def add_reference_from_url(pid: str, payload: dict) -> dict:
    """Download one web image into the project-owned reference store.

    Users copy images from the web all the time; accepting a URL (or pasted
    image bytes from the clipboard) makes that a first-class local reference.
    Only http(s) is accepted, the body is bounded before decoding, and the
    normal add_reference validator still decides whether it is a usable image.
    """
    import requests
    from urllib.parse import unquote, urlparse

    payload = payload if isinstance(payload, dict) else {}
    url = str(payload.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.I) or len(url) > 4000:
        raise IconLabError("Paste a direct http(s) image address (ending in .jpg, .png, .webp, …).", 400)
    safe_note = str(payload.get("note") or "Pasted from the web").strip()[:2000]
    role = str(payload.get("role") or "character_likeness")
    importance = str(payload.get("importance") or "inspiration_only")
    if role not in ROLES:
        role = "character_likeness"
    if importance not in IMPORTANCE:
        importance = "inspiration_only"
    try:
        with requests.get(url, timeout=(8, 25), stream=True,
                          headers={"User-Agent": "Mozilla/5.0 (YotoMaker Icon Lab local reference fetch)"}) as response:
            if not response.ok:
                raise IconLabError("That image address returned HTTP %s. Open the image itself and copy that direct address." % response.status_code, 502)
            ctype = str(response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype and not (ctype.startswith("image/") or ctype in ("application/octet-stream", "binary/octet-stream")):
                raise IconLabError("That address returned %s rather than an image. Copy the image itself (right-click → Copy image) or its direct image address." % ctype, 415)
            chunks = []
            total = 0
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_REFERENCE_BYTES:
                    raise IconLabError("That web image is larger than the 20 MB reference limit. Resize it first.", 413)
                chunks.append(chunk)
            data = b"".join(chunks)
    except IconLabError:
        raise
    except requests.RequestException as exc:
        raise IconLabError("Could not download that web image: %s. You can still copy the image and paste it here." % exc, 502)
    name = unquote(Path(urlparse(url).path).name) or "web-image"
    if Path(name).suffix.lower() not in REF_EXT:
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}.get(ctype, ".png")
        name = Path(name).stem[:120] + ext
    result = add_reference(pid, data, name, role, importance, safe_note, None)
    # Record the actual source address and that this first entered via URL.
    with _project_lock(pid):
        project = _load_project(pid)
        ref = next((r for r in project.get("references") or [] if r.get("id") == result["reference"]["id"]), None)
        if ref is not None:
            ref["origin"] = "user-upload"
            ref["provenance"] = dict(ref.get("provenance") or {}, source="web-url", sourceUrl=url)
            ref["kind"] = "Web image reference"
            project["updatedAt"] = utcnow()
            _event(project, "reference-added-from-url", referenceId=ref["id"], url=url,
                   filename=ref.get("filename"), sha256=ref.get("sha256"))
            _write_json(_project_path(pid), project)
    view = get_project(pid)
    return {"reference": next(r for r in view["references"] if r["id"] == result["reference"]["id"]), "project": view}


def update_reference(pid: str, rid: str, payload: dict) -> dict:
    def apply(project):
        ref = next((r for r in project.get("references") or [] if r.get("id") == rid), None)
        if ref is None:
            raise IconLabError("That reference does not exist in this project.", 404)
        changed = False
        if "role" in payload:
            role = str(payload["role"] or "")
            if role not in ROLES:
                raise IconLabError("Unknown reference role. Pick one of: " + ", ".join(ROLES), 400)
            ref["role"] = role
            changed = True
        if "importance" in payload:
            imp = str(payload["importance"] or "")
            if imp not in IMPORTANCE:
                raise IconLabError("Importance must be must_use or inspiration_only.", 400)
            ref["importance"] = imp
            changed = True
        if "note" in payload:
            if not isinstance(payload["note"], str):
                raise IconLabError("Reference note must be text.", 400)
            ref["note"] = payload["note"].strip()[:2000]
            changed = True
        if "active" in payload:
            active = bool(payload["active"])
            if active != bool(ref.get("active", True)):
                ref["active"] = active
                if active:
                    ref.pop("removedAt", None)
                    ref.pop("autoPausedReason", None)
                    ref.pop("autoPausedAt", None)
                    ref["order"] = max([int(r.get("order") or 0) for r in project["references"] if r.get("active", True)] or [0]) + 1
                else:
                    ref["removedAt"] = utcnow()
                changed = True
        if "focus" in payload:
            f = payload["focus"]
            if not isinstance(f, dict):
                raise IconLabError("Focus must be an object with x, y and size.", 400)
            try:
                fx, fy, fs = float(f.get("x", 0.5)), float(f.get("y", 0.5)), float(f.get("size", 1.0))
            except (TypeError, ValueError):
                raise IconLabError("Focus x, y and size must be numbers.", 400)
            if not (0 <= fx <= 1 and 0 <= fy <= 1 and 0.1 <= fs <= 1):
                raise IconLabError("Focus x/y must be 0–1 and size must be 0.1–1.", 400)
            ref["focus"] = {"x": fx, "y": fy, "size": fs}
            changed = True
        if changed:
            ref["updatedAt"] = utcnow()
            _event(project, "reference-updated", referenceId=rid,
                   fields=[k for k in ("role", "importance", "note", "active", "focus") if k in payload])
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def reorder_references(pid: str, payload: dict) -> dict:
    ids = payload.get("ids")
    if not isinstance(ids, list):
        raise IconLabError("Send the full ordered list of reference ids.", 400)

    def apply(project):
        rows = project.get("references") or []
        known = {r["id"] for r in rows}
        if any(str(i) not in known for i in ids) or len(set(ids)) != len(ids):
            raise IconLabError("Reference order includes an unknown or duplicate id; nothing was reordered.", 400)
        order = [str(i) for i in ids]
        # Keep any IDs omitted by an older client after the explicitly ordered ones.
        order += [r["id"] for r in sorted(rows, key=lambda r: int(r.get("order") or 0)) if r["id"] not in order]
        lookup = {r["id"]: r for r in rows}
        for index, rid in enumerate(order, 1):
            lookup[rid]["order"] = index
        _event(project, "references-reordered", ids=order)
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def patch_raw(pid: str, rid: str, payload: dict) -> dict:
    def apply(project):
        raw = next((r for r in project.get("raws") or [] if r.get("id") == rid), None)
        if raw is None:
            raise IconLabError("That raw starter does not exist.", 404)
        changed = False
        if "feedback" in payload:
            if not isinstance(payload["feedback"], str):
                raise IconLabError("Feedback must be text.", 400)
            text = payload["feedback"].strip()[:8000]
            if text != raw.get("feedback", ""):
                raw["feedback"] = text
                raw.setdefault("feedbackHistory", []).append({
                    "at": utcnow(), "text": text, "round": raw.get("round"),
                    "slot": raw.get("slot"), "version": raw.get("version"),
                })
                _event(project, "raw-feedback-saved", rawId=rid, text=text,
                       round=raw.get("round"), slot=raw.get("slot"), version=raw.get("version"))
                changed = True
        if "mark" in payload:
            mark = str(payload["mark"] or "")
            if mark not in ("", "favourite", "maybe", "reject"):
                raise IconLabError("Raw mark must be favourite, maybe, reject or blank.", 400)
            if mark != raw.get("mark", ""):
                previous = raw.get("mark", "")
                raw["mark"] = mark
                raw.setdefault("markHistory", []).append({"at": utcnow(), "mark": mark, "previous": previous})
                _event(project, "raw-marked", rawId=rid, mark=mark, previous=previous)
                changed = True
        if changed:
            raw["updatedAt"] = utcnow()
            project["state"] = _derive_state(project)
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def shortlist_raw(pid: str, rid: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    if payload.get("confirm") is False:
        raise IconLabError("Explicit confirmation is required to advance a raw starter.", 400)
    with _project_lock(pid):
        project = _load_project(pid)
        raw = next((r for r in project.get("raws") or [] if r.get("id") == rid), None)
        if raw is None:
            raise IconLabError("That raw starter does not exist.", 404)
        if raw.get("mark") == "reject" and not payload.get("overrideReject"):
            raise IconLabError("This starter is marked reject. Change its mark first if you really want to keep it for pixelisation.", 409)
        now = utcnow()
        if not raw.get("shortlisted"):
            raw["shortlisted"] = True
            raw["shortlistedAt"] = now
            raw["shortlistedBy"] = "explicit user gate"
            _event(project, "raw-kept-for-pixelisation", rawId=rid, slot=raw.get("slot"),
                   version=raw.get("version"), round=raw.get("round"))
        _render_ladder_for_raw(project, raw)
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return get_project(pid)


def update_candidate(pid: str, cid: str, payload: dict) -> dict:
    def apply(project):
        cand = next((c for c in project.get("candidates") or [] if c.get("id") == cid), None)
        if cand is None:
            raise IconLabError("That pixel candidate does not exist.", 404)
        changed = False
        if "checks" in payload:
            checks = payload["checks"]
            if not isinstance(checks, dict):
                raise IconLabError("Checks must be an object.", 400)
            allowed = ("eyes_present", "face_reads", "key_prop_present", "colour_alive_1x")
            target = cand.setdefault("humanChecks", {k: None for k in allowed})
            for key in allowed:
                if key in checks:
                    value = checks[key]
                    if value not in (True, False, None):
                        raise IconLabError("A human check can only be yes, no, or not checked yet.", 400)
                    target[key] = value
                    changed = True
            if changed:
                _event(project, "candidate-human-checks", candidateId=cid, checks=dict(target),
                       note="Human visual prompts only; never an automatic score, picker or veto.")
        if "note" in payload:
            if not isinstance(payload["note"], str):
                raise IconLabError("Candidate note must be text.", 400)
            val = payload["note"].strip()[:4000]
            if val != cand.get("note", ""):
                cand["note"] = val
                changed = True
                _event(project, "candidate-note-saved", candidateId=cid, note=val)
        if payload.get("rejected") is True and not cand.get("rejectedAt"):
            cand["rejectedAt"] = utcnow()
            changed = True
            _event(project, "candidate-rejected-retry-requested", candidateId=cid,
                   stage=cand.get("stageLabel"), palette=cand.get("palette"))
        if changed:
            cand["updatedAt"] = utcnow()
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def choose_winner(pid: str, payload: dict) -> dict:
    cid = str(payload.get("candidateId") or "").strip()
    if not cid:
        raise IconLabError("Choose a 16×16 pixel candidate.", 400)

    def apply(project):
        applies = project.get("applies") or []
        if applies and applies[-1].get("status") == "applied" and not applies[-1].get("rolledBackAt"):
            raise IconLabError("This icon is currently applied on the real card. Roll back before choosing a different winner.", 409)
        cand = next((c for c in project.get("candidates") or [] if c.get("id") == cid), None)
        if cand is None:
            raise IconLabError("That candidate is not one of this project's pixel candidates.", 404)
        raw = next((r for r in project.get("raws") or [] if r.get("id") == cand.get("rawId")), None)
        if raw is None or not raw.get("shortlisted"):
            raise IconLabError("Candidates exist only for raw starters explicitly kept for pixelisation.", 409)
        quick = _ensure_quick(project)
        quick["round"] = int(raw.get("round") or 1)
        quick["sourceWinnerId"] = raw["id"]
        if cand.get("palette") in ("classic", "vivid"):
            quick["palette"] = cand["palette"]
        quick["step"] = "final"
        previous = project.get("winner")
        if isinstance(previous, dict) and previous.get("candidateId") == cid:
            return True
        now = utcnow()
        if isinstance(previous, dict) and previous.get("candidateId"):
            project.setdefault("winnerHistory", []).append(dict(previous, replacedAt=now))
        accepted = project.get("acceptedWinner")
        if isinstance(accepted, dict) and accepted.get("candidateId") and accepted.get("candidateId") != cid:
            project.setdefault("acceptHistory", []).append(dict(accepted, supersededAt=now,
                                                                 supersededReason="Winner changed — accept the new choice again"))
            project["acceptedWinner"] = None
        if project.get("approval"):
            project.setdefault("approvalHistory", []).append(dict(project["approval"], invalidatedAt=now,
                                                                   invalidatedReason="Winner changed"))
            project["approval"] = None
        project["winner"] = {"candidateId": cid, "rawId": cand.get("rawId"), "chosenAt": now,
                             "chosenBy": "local user", "sha256": cand.get("sha256"),
                             "label": "Stage %s · %s — %s" % (cand.get("stage"), cand.get("stageLabel"), cand.get("paletteLabel"))}
        if isinstance(project.get("finalDecision"), dict) and project["finalDecision"].get("kind") in _STATE_OVERRIDE_KINDS:
            project.setdefault("decisionHistory", []).append(dict(project["finalDecision"], reopenedAt=now,
                                                                    reopenedReason="A pixel winner was explicitly chosen"))
            project["finalDecision"] = None
        _event(project, "pixel-winner-chosen", candidateId=cid, rawId=cand.get("rawId"),
               recipe=cand.get("recipe"), palette=cand.get("palette"), stage=cand.get("stage"),
               sha256=cand.get("sha256"))
        project["state"] = _derive_state(project)
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def _winner_card(p: dict, cand: dict) -> dict:
    return {
        "candidateId": cand.get("id"), "rawId": cand.get("rawId"), "stage": cand.get("stage"),
        "stageLabel": cand.get("stageLabel"), "palette": cand.get("palette"), "paletteLabel": cand.get("paletteLabel"),
        "sha256": cand.get("sha256"), "url": _asset_url(p["id"], cand["id"]),
    }


def winner_board() -> dict:
    """The persistent chosen/accepted winner tray, grouped by card collection."""
    _archive_projects()
    rows = []
    chosen_count = accepted_count = pending_count = 0
    for summary in list_projects():
        p = _load_project(summary["id"])
        w = p.get("winner") if isinstance(p.get("winner"), dict) else {}
        cid = str(w.get("candidateId") or "")
        if not cid:
            continue
        cand = next((c for c in p.get("candidates") or [] if c.get("id") == cid), None)
        if cand is None:
            continue
        acc = p.get("acceptedWinner") if isinstance(p.get("acceptedWinner"), dict) else {}
        is_acc = bool(acc.get("candidateId") == cid and acc.get("sha256") == cand.get("sha256"))
        chosen_count += 1
        if is_acc:
            accepted_count += 1
        else:
            pending_count += 1
        rows.append({
            "projectId": p["id"], "title": p.get("title") or "", "collection": p.get("collection") or "",
            "chosen": _winner_card(p, cand), "accepted": is_acc,
            "acceptedAt": acc.get("acceptedAt") if is_acc else "",
        })
    return {"winners": rows, "chosenCount": chosen_count, "acceptedCount": accepted_count, "pendingCount": pending_count}


def accept_chosen_winners(project_ids=None) -> dict:
    """Explicitly accept/save current chosen winners into the persistent tray.

    This is local staging only: it never uploads, replaces or publishes a Yoto
    card. Accepted choices survive closing the app and can be added to later.
    """
    _archive_projects()
    if project_ids is None:
        ids = [p["id"] for p in list_projects() if p.get("winnerCandidateId")]
    else:
        if not isinstance(project_ids, list) or any(not isinstance(x, str) for x in project_ids):
            raise IconLabError("projectIds must be a list of project ids.", 400)
        ids = list(dict.fromkeys(project_ids))
    accepted = []
    for pid in ids:
        if not _project_path(pid).is_file():
            raise IconLabError("Project not found: %s" % pid, 404)
        with _project_lock(pid):
            p = _load_project(pid)
            w = p.get("winner") if isinstance(p.get("winner"), dict) else {}
            cid = str(w.get("candidateId") or "")
            if not cid:
                continue
            cand = next((c for c in p.get("candidates") or [] if c.get("id") == cid), None)
            if cand is None:
                raise IconLabError("The chosen winner for “%s” is missing from its project." % p.get("title", pid), 409)
            cpath = _resolve_inside(_project_dir(pid), cand.get("file") or "")
            if not cpath.is_file() or _file_sha(cpath) != cand.get("sha256"):
                raise IconLabError("The chosen winner file for “%s” changed or is missing. Re-choose it before accepting." % p.get("title", pid), 409)
            old = p.get("acceptedWinner") if isinstance(p.get("acceptedWinner"), dict) else {}
            if old.get("candidateId") == cid and old.get("sha256") == cand.get("sha256"):
                continue
            now = utcnow()
            if old.get("candidateId"):
                p.setdefault("acceptHistory", []).append(dict(old, supersededAt=now, supersededReason="New winner accepted"))
            snap = {
                "candidateId": cid, "rawId": cand.get("rawId"), "sha256": cand.get("sha256"),
                "stage": cand.get("stage"), "stageLabel": cand.get("stageLabel"),
                "palette": cand.get("palette"), "paletteLabel": cand.get("paletteLabel"),
                "collection": p.get("collection") or "", "title": p.get("title") or "",
                "acceptedAt": now, "acceptedBy": "local user",
                "note": "Saved local choice only; no Yoto write. Apply remains separately confirmation-gated.",
            }
            p["acceptedWinner"] = snap
            p["updatedAt"] = now
            _event(p, "winner-accepted", candidateId=cid, sha256=snap["sha256"], stage=cand.get("stage"),
                   palette=cand.get("palette"), localOnly=True)
            _write_json(_project_path(pid), p)
            accepted.append({"projectId": pid, "title": p.get("title") or "", "candidateId": cid})
    board = winner_board()
    return {"ok": True, "accepted": accepted, "acceptedNow": len(accepted), **board, "projects": list_projects()}


def record_decision(pid: str, payload: dict) -> dict:
    kind = str(payload.get("kind") or "")
    if kind not in ("keep_original", "blocked"):
        raise IconLabError("Decision kind must be keep_original or blocked. Praise belongs in notes, not a project state.", 400)
    reason = str(payload.get("reason") or "").strip()[:4000]
    if kind == "blocked" and not reason:
        raise IconLabError("Say what source or clarification is missing so the project can be unblocked later.", 400)

    def apply(project):
        applies = project.get("applies") or []
        if applies and applies[-1].get("status") == "applied" and not applies[-1].get("rolledBackAt"):
            raise IconLabError("Roll back the live replacement before recording a final keep-original decision.", 409)
        if project.get("approval"):
            project.setdefault("approvalHistory", []).append(dict(project["approval"], invalidatedAt=utcnow(),
                                                                   invalidatedReason="Final decision changed"))
            project["approval"] = None
        now = utcnow()
        project["finalDecision"] = {
            "kind": kind, "reason": reason or ("Loved the art; keep original" if kind == "keep_original" else ""),
            "sentiment": "positive" if kind == "keep_original" else "",
            "recordedAt": now, "source": "local user",
        }
        _event(project, "final-decision-recorded", decision=kind, reason=reason)
        project["state"] = _derive_state(project)
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


def reopen_project(pid: str) -> dict:
    def apply(project):
        if isinstance(project.get("finalDecision"), dict):
            project.setdefault("decisionHistory", []).append(dict(project["finalDecision"], reopenedAt=utcnow()))
            project["finalDecision"] = None
        if project.get("approval"):
            project.setdefault("approvalHistory", []).append(dict(project["approval"], invalidatedAt=utcnow(),
                                                                   invalidatedReason="Project reopened"))
            project["approval"] = None
        _event(project, "project-reopened")
        project["state"] = _derive_state(project)
        return True

    _mutate_project(pid, apply)
    return get_project(pid)


# ---------------------------------------------------------------------------
# persistent local job queue and managed worker control
# ---------------------------------------------------------------------------


def _reference_snapshot(project: dict, rid: str) -> dict:
    ref = next((r for r in project.get("references") or [] if r.get("id") == rid), None)
    if ref is None:
        raise IconLabError("Reference %s does not exist in this project; nothing was ignored silently." % rid, 400)
    if not ref.get("active", True):
        raise IconLabError("Reference “%s” was removed. Restore it or choose a different reference set." % ref.get("filename"), 409)
    path = _resolve_inside(_project_dir(project["id"]), ref["file"])
    if not path.is_file():
        raise IconLabError("Reference “%s” is missing from the project store. Re-drop it before generating." % ref.get("filename"), 409)
    return {
        "id": ref["id"], "origin": ref.get("origin") or "user-upload",
        "filename": ref.get("filename") or ref["id"], "sha256": ref.get("sha256"),
        "role": ref.get("role") or "character_likeness", "roleLabel": ROLES.get(ref.get("role"), ref.get("role")),
        "importance": ref.get("importance") or "inspiration_only",
        "importanceLabel": IMPORTANCE.get(ref.get("importance"), ref.get("importance")),
        "note": ref.get("note") or "", "focus": dict(ref.get("focus") or {"x": 0.5, "y": 0.5, "size": 1.0}),
        "path": str(path), "dimensions": ref.get("dimensions") or [], "mime": ref.get("mime") or "image/png",
        "provenance": ref.get("provenance") or {},
    }


def _brief_snapshot(project: dict) -> dict:
    keys = ("hero", "mustShow", "layout", "palette", "extra", "negative", "notes", "style")
    return {k: str(project.get("brief", {}).get(k) or "") for k in keys}


def enqueue_job(pid: str, payload: dict) -> dict:
    kind = str(payload.get("kind") or "starters")
    if kind not in ("starters", "refine"):
        raise IconLabError("Job kind must be starters or refine.", 400)
    guidance = str(payload.get("guidance") or "").strip()
    if len(guidance) > 8000:
        raise IconLabError("Guidance is too long (8,000 characters max).", 400)
    ready, missing = _runtime_ready()
    if not ready:
        raise IconLabError("Local icon engine unavailable. Missing: " + "; ".join(missing), 503)
    # Callers such as the bulk book queue may freeze a specific engine.  This
    # lets unattended source generation require H3 without disabling explicit
    # manual Qwen experiments/legacy resumes.
    requested_engine = payload.get("engine")
    engine = (_normalize_image_engine(str(requested_engine))
              if requested_engine not in (None, "") else _preferred_image_engine())
    engine_limit = _image_engine_limit(engine)
    with _project_lock(pid):
        project = _load_project(pid)
        for existing in _all_jobs():
            if existing.get("projectId") == pid and existing.get("status") in ACTIVE_JOB:
                raise IconLabError("This project already has an active generation job (%s). Wait for it, cancel it, or resume it first." % existing["id"], 409)
        if kind == "refine":
            raw_id = str(payload.get("rawId") or "").strip()
            parent = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
            if parent is None:
                raise IconLabError("Choose the raw starter you want the local image model to refine.", 404)
            feedback = str(payload.get("feedback") if payload.get("feedback") is not None else parent.get("feedback", "")).strip()
            if not feedback and not guidance:
                raise IconLabError("Add free-text feedback first: say what to keep and what to change. Refinements are never invented silently.", 400)
            parent_path = _resolve_inside(_project_dir(pid), parent["file"])
            if not parent_path.is_file():
                raise IconLabError("The selected raw starter file is missing from the project store.", 409)
            ids = payload.get("referenceIds")
            if ids is None:
                refs = [r for r in sorted(project.get("references") or [], key=lambda r: int(r.get("order") or 0)) if r.get("active", True)]
                ids = [r["id"] for r in refs]
            if not isinstance(ids, list):
                raise IconLabError("referenceIds must be a list.", 400)
            # Parent raw is always Picture 1 for a refine call.
            if len(ids) + 1 > engine_limit:
                raise IconLabError(
                    "Refining uses the parent starter plus reference images, and %s accepts at most %d pictures in total. "
                    "You selected %d references plus the parent. Remove or pause %d reference(s) — none were silently omitted."
                    % (image_engine_label(engine), engine_limit, len(ids), len(ids) + 1 - engine_limit), 400)
            refs = [_reference_snapshot(project, str(rid)) for rid in ids]
            seed_base = int(project.get("nextSeed") or (0x1C0A0000 + len(project.get("raws") or []) * 100))
            project["nextSeed"] = seed_base + 17
            round_number = int(parent.get("round") or 1)
            version = int(parent.get("version") or 1) + 1
            slots = [{"slot": parent.get("slot") or "A", "version": version}]
            job = {
                "kind": "refine", "projectId": pid,
                "parentRaw": {"id": parent["id"], "slot": parent.get("slot") or "A", "round": round_number,
                              "version": parent.get("version") or 1, "path": str(parent_path),
                              "sha256": parent.get("sha256"), "label": parent.get("label") or ""},
                "feedback": feedback, "guidance": guidance, "round": round_number, "slots": slots,
                "seedBase": seed_base,
            }
        else:
            ids = payload.get("referenceIds")
            if ids is None:
                refs = [r for r in sorted(project.get("references") or [], key=lambda r: int(r.get("order") or 0)) if r.get("active", True)]
                ids = [r["id"] for r in refs]
            if not isinstance(ids, list):
                raise IconLabError("referenceIds must be a list.", 400)
            if len(ids) > engine_limit:
                raise IconLabError(
                    "%s accepts at most %d reference pictures for one starter round. You have %d selected. "
                    "Remove or pause %d reference(s) in the tray first — none were silently omitted."
                    % (image_engine_label(engine), engine_limit, len(ids), len(ids) - engine_limit), 400)
            if not ids and engine != MINIMAX_IMAGE_ENGINE:
                raise IconLabError("Add at least one reference image to the tray (or restore a paused one) before generating starters.", 400)
            refs = [_reference_snapshot(project, str(rid)) for rid in ids]
            raw_count = payload.get("sourceCount", 4)
            try:
                raw_count = max(2, min(4, int(raw_count)))
            except (TypeError, ValueError):
                raise IconLabError("sourceCount must be an integer from 2 to 4 (clamped if outside).", 400)
            round_number = max([int(r.get("round") or 1) for r in project.get("raws") or []] or [0]) + 1
            slots = []
            for slot in ("A", "B", "C", "D")[:raw_count]:
                version = max([int(r.get("version") or 1) for r in project.get("raws") or [] if r.get("slot") == slot] or [0]) + 1
                slots.append({"slot": slot, "version": version})
            seed_base = int(project.get("nextSeed") or (0x1C0A0000 + len(project.get("raws") or []) * 100))
            project["nextSeed"] = seed_base + raw_count * 37
            job = {
                "kind": "starters", "projectId": pid, "feedback": "", "guidance": guidance,
                "round": round_number, "slots": slots, "seedBase": seed_base, "regenerate": bool(project.get("raws")),
                "sourceCount": raw_count,
            }
        now = utcnow()
        jid = "job-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
        job.update({
            "id": jid, "createdAt": now, "updatedAt": now, "status": "queued", "attempts": 0,
            "title": project.get("title") or "", "collection": project.get("collection") or "",
            "brief": _brief_snapshot(project), "references": refs,
            "totalOutputs": len(slots), "progress": {"completed": 0, "total": len(slots), "completedSlots": [],
                                                       "label": "Queued", "phase": "queued"},
            "options": _default_image_options(engine),
            "referenceSetDigest": _sha(json.dumps([{"id": r["id"], "sha256": r["sha256"]} for r in refs], sort_keys=True).encode()),
            "warmGraceSeconds": 0,
        })
        if payload.get("queueRunId"):
            job["queueRunId"] = str(payload["queueRunId"])[:120]
        if payload.get("autoIcons") is True:
            job["autoIcons"] = True
        if kind == "refine":
            job["referenceSetDigest"] = _sha(json.dumps([{"id": "parent", "sha256": job["parentRaw"]["sha256"]}]
                                                        + [{"id": r["id"], "sha256": r["sha256"]} for r in refs], sort_keys=True).encode())
        _write_json(_job_path(jid), job)
        _event(project, "generation-queued", jobId=jid, kind=kind, round=round_number,
               guidance=guidance, parentRawId=(job.get("parentRaw") or {}).get("id"),
               feedback=(job.get("feedback") or ""), refs=[{"id": r["id"], "sha256": r["sha256"], "role": r["role"],
                                                            "importance": r["importance"], "note": r["note"]} for r in refs],
               slots=slots)
        if kind == "starters" and job.get("regenerate"):
            project["regenerateRequested"] = True
        quick = _ensure_quick(project)
        quick["step"] = "sources"
        quick["round"] = int(round_number)
        if kind == "starters":
            # A new starter set becomes the visible quick-workflow set.
            quick["sourceWinnerId"] = ""
        else:
            # Keep the parent selected until the refined version is saved.
            quick["sourceWinnerId"] = parent["id"]
        _write_json(_project_path(pid), project)
    with _spawn_lock:
        try:
            _spawn_worker_locked()
        except Exception as exc:
            with _project_lock(pid):
                project = _load_project(pid)
                job_row = _read_json(_job_path(jid), {})
                job_row["status"] = "error"
                job_row["error"] = "Could not start the managed local worker: " + str(exc)
                job_row["resumable"] = True
                _write_json(_job_path(jid), job_row)
                _event(project, "generation-spawn-failed", jobId=jid, error=str(exc))
                _write_json(_project_path(pid), project)
            _update_engine(**_default_engine())
            raise IconLabError("Could not start the managed local worker: %s" % exc, 503)
    return job_view(_read_json(_job_path(jid), job))


def get_job(jid: str) -> dict:
    job = _read_json(_job_path(jid))
    if not isinstance(job, dict):
        raise IconLabError("That local generation job does not exist.", 404)
    return job_view(job)


def list_jobs(limit: int = 50) -> dict:
    return {"jobs": [job_view(j) for j in _all_jobs(limit)], "engine": engine_status()}


def cancel_job(jid: str) -> dict:
    with _spawn_lock:
        job = _read_json(_job_path(jid))
        if not isinstance(job, dict):
            raise IconLabError("That local generation job does not exist.", 404)
        if job.get("status") in ("done", "error"):
            return job_view(job)
        _cancel_path(jid).parent.mkdir(parents=True, exist_ok=True)
        _cancel_path(jid).write_text(utcnow(), encoding="utf-8")
        active = (_read_json(_engine_path()) or {}).get("activeJob") == jid
        if active:
            pidinfo = _read_pid()
            if pidinfo and isinstance(pidinfo, dict) and int(pidinfo.get("pid") or 0):
                _terminate_pid_tree(int(pidinfo["pid"]))
        # Re-read after kill: the worker may have finished on its own.
        job = _read_json(_job_path(jid), job)
        if job.get("status") not in ("done",):
            job["status"] = "canceled"
            job["resumable"] = True
            job["canceledAt"] = utcnow()
            job["updatedAt"] = utcnow()
            job["error"] = ""
            job["progress"] = dict(job.get("progress") or {}, label="Canceled — completed artifacts kept; resume to finish the missing slots", phase="canceled")
            _write_json(_job_path(jid), job)
            pid = job.get("projectId")
            if pid and _project_path(pid).is_file():
                with _project_lock(pid):
                    project = _load_project(pid)
                    _event(project, "generation-canceled", jobId=jid, completedSlots=(job.get("progress") or {}).get("completedSlots") or [])
                    project.pop("regenerateRequested", None)
                    _write_json(_project_path(pid), project)
        if active:
            try:
                _pid_path().unlink(missing_ok=True)
            except OSError:
                pass
            _update_engine(**_default_engine())
            # Cancelling a job must not silently turn off an explicit Keep
            # model warm choice. Bring a warm worker back (or run any other
            # queued explicit job) after the old tree is gone.
            if keep_warm_enabled():
                ready, _missing = _runtime_ready()
                if ready:
                    try:
                        _spawn_worker_locked(allow_warm=True)
                    except Exception:
                        _update_engine(**_default_engine())
        return job_view(job)


def resume_job(jid: str) -> dict:
    ready, missing = _runtime_ready()
    if not ready:
        raise IconLabError("Local icon engine unavailable. Missing: " + "; ".join(missing), 503)
    with _spawn_lock:
        job = _read_json(_job_path(jid))
        if not isinstance(job, dict):
            raise IconLabError("That local generation job does not exist.", 404)
        if job.get("status") == "done":
            return job_view(job)
        if job.get("status") in ACTIVE_JOB:
            raise IconLabError("That job is already active.", 409)
        job["status"] = "queued"
        job["resumable"] = False
        job["error"] = ""
        job["attempts"] = int(job.get("attempts") or 0) + 1
        job["resumedAt"] = utcnow()
        job["updatedAt"] = utcnow()
        job["progress"] = dict(job.get("progress") or {}, label="Queued to resume — completed slots will be skipped", phase="queued")
        _write_json(_job_path(jid), job)
        try:
            _cancel_path(jid).unlink(missing_ok=True)
        except OSError:
            pass
        pid = job.get("projectId")
        if pid and _project_path(pid).is_file():
            with _project_lock(pid):
                project = _load_project(pid)
                _event(project, "generation-resumed", jobId=jid, completedSlots=(job.get("progress") or {}).get("completedSlots") or [])
                _write_json(_project_path(pid), project)
        _spawn_worker_locked()
        return job_view(_read_json(_job_path(jid), job))


# ---------------------------------------------------------------------------
# exact identity, explicit approval, safe apply and one-click rollback
# ---------------------------------------------------------------------------


def _norm_title(value: str) -> str:
    import unicodedata
    raw = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii").lower()
    words = re.findall(r"[a-z0-9]+", raw)
    # A common collection/card prefix, never a broad "contains" test: removing
    # words must not make "The Cat in the Hat" match "...Comes Back".
    if words[:2] == ["dr", "seuss"]:
        words = words[2:]
    return "".join(words)


def _chapter_by_key(raw_card: dict, chapter_key: str) -> dict | None:
    for chapter in (raw_card.get("content") or {}).get("chapters") or []:
        if str(chapter.get("key") or "") == str(chapter_key):
            return chapter
    return None


def _chapter_icon_ref(chapter: dict) -> str:
    ref = str((chapter.get("display") or {}).get("icon16x16") or "")
    if ref:
        return ref
    for track in chapter.get("tracks") or []:
        ref = str((track.get("display") or {}).get("icon16x16") or "")
        if ref:
            return ref
    return ""


def bind_project(pid: str, payload: dict) -> dict:
    card_id = str(payload.get("cardId") or "").strip()
    chapter_key = str(payload.get("chapterKey") or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{3,64}$", card_id):
        raise IconLabError("Choose a real Yoto library card first.", 400)
    if not chapter_key or len(chapter_key) > 200:
        raise IconLabError("Choose the exact chapter on that card.", 400)
    project = _load_project(pid)
    if project.get("origin") == "archive-round2" and not project.get("ladderBuilt"):
        ensure_legacy_candidates(pid)
        project = _load_project(pid)
    try:
        from . import yotolib, yoto
    except Exception as exc:
        raise IconLabError("Yoto library support is unavailable: %s" % exc, 503)
    try:
        detail = yotolib.get_card(card_id)
    except Exception as exc:
        raise IconLabError("Could not verify that Yoto card: %s" % exc, 502)
    card = detail.get("card") or {}
    chapter = next((c for c in detail.get("chapters") or [] if str(c.get("key") or "") == chapter_key), None)
    if chapter is None:
        raise IconLabError("That chapter is no longer on Yoto card %s. Nothing was bound." % card_id, 409)
    expected = _norm_title(project.get("title") or "")
    actual = _norm_title(chapter.get("title") or "")
    if not expected or actual != expected:
        raise IconLabError(
            "Exact identity check failed: this project is “%s”, but Yoto chapter %s is “%s”. "
            "No binding was saved. Pick the matching chapter — names must match exactly (The Cat in the Hat is not The Cat in the Hat Comes Back)."
            % (project.get("title") or "", chapter_key, chapter.get("title") or ""), 409)
    icon_ref = str(chapter.get("icon") or "")
    old_bytes = None
    if icon_ref:
        try:
            old_bytes = yotolib.icon_bytes(icon_ref)
        except Exception as exc:
            raise IconLabError("Matched chapter, but could not snapshot its current original icon: %s. Nothing was bound." % exc, 502)
        try:
            from PIL import Image
            with Image.open(io.BytesIO(old_bytes)) as im:
                if tuple(im.size) != (16, 16):
                    raise ValueError("unexpected original icon size %s" % (im.size,))
        except Exception as exc:
            raise IconLabError("The live original icon could not be validated as a 16×16 PNG: %s. Nothing was bound." % exc, 502)
    with _project_lock(pid):
        project = _load_project(pid)
        now = utcnow()
        if project.get("original"):
            project.setdefault("originalHistory", []).append(dict(project["original"], supersededAt=now,
                                                                   reason="Live original snapshot captured at binding"))
        if old_bytes is not None:
            rel = "originals/live-original.png"
            dest = _project_dir(pid) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(old_bytes)
            project["original"] = {
                "assetId": "orig-live", "file": rel, "mime": "image/png", "sha256": _sha(old_bytes),
                "bytes": len(old_bytes), "width": 16, "height": 16, "kind": "live-yoto-original-snapshot",
                "capturedAt": now, "cardId": card_id, "chapterKey": chapter_key, "iconRef": icon_ref,
                "provenance": "Fresh bytes fetched from Yoto for this exact bound chapter before any replacement.",
            }
            _asset_add(project, "orig-live", rel)
        else:
            project["original"] = {
                "assetId": "", "file": "", "mime": "", "sha256": "", "bytes": 0, "width": 16, "height": 16,
                "kind": "live-no-icon-at-bind", "capturedAt": now, "cardId": card_id, "chapterKey": chapter_key,
                "iconRef": "", "provenance": "The bound chapter had no custom display icon at binding time.",
            }
        project.setdefault("library", {}).update({
            "cardId": card_id, "cardTitle": card.get("title") or "",
            "chapterKey": chapter_key, "chapterTitle": chapter.get("title") or "",
            "verified": True, "verifiedAt": now, "boundBy": "local user",
            "identityNote": "Exact normalized chapter-title equality; no fuzzy/substring match.",
        })
        project["approval"] = None
        _event(project, "yoto-identity-bound", cardId=card_id, cardTitle=card.get("title") or "",
               chapterKey=chapter_key, chapterTitle=chapter.get("title") or "",
               originalSha256=(project.get("original") or {}).get("sha256") or "")
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return get_project(pid)


def approve_replacement(pid: str, payload: dict) -> dict:
    with _project_lock(pid):
        project = _load_project(pid)
        winner = project.get("winner") or {}
        cid = str(payload.get("candidateId") or winner.get("candidateId") or "").strip()
        if not cid or cid != winner.get("candidateId"):
            raise IconLabError("Choose a pixel winner first; approval must name that exact candidate.", 409)
        cand = next((c for c in project.get("candidates") or [] if c.get("id") == cid), None)
        if cand is None:
            raise IconLabError("The chosen candidate is missing from the project.", 409)
        if not project.get("replaceAuthorized"):
            raise IconLabError(
                "No replacement authorization is recorded for “%s”. You may choose a winner, keep the original or record a blocked/not-chosen decision; "
                "this studio will not infer permission to change a real card." % (project.get("title") or "this title"), 403)
        lib = project.get("library") or {}
        if not lib.get("verified") or not lib.get("cardId") or not lib.get("chapterKey"):
            raise IconLabError("Link and verify the exact Yoto card and chapter before approving a replacement.", 409)
        expected_title = str(project.get("title") or "").strip()
        if str(payload.get("confirmTitle") or "").strip() != expected_title:
            raise IconLabError("Type the project title exactly as shown to confirm you are approving “%s”." % expected_title, 400)
        if payload.get("confirmCardSize") is not True:
            raise IconLabError("Confirm that you compared the old and new icons at true card size (16×16 on the card preview).", 400)
        cpath = _resolve_inside(_project_dir(pid), cand["file"])
        if not cpath.is_file():
            raise IconLabError("The chosen candidate PNG is missing on disk; choose or regenerate before approving.", 409)
        try:
            from PIL import Image
            with Image.open(cpath) as im:
                im.load()
                if im.format != "PNG" or tuple(im.size) != (16, 16) or im.mode != "RGBA":
                    raise ValueError("expected a 16×16 RGBA PNG, got %s %s %s" % (im.format, im.size, im.mode))
        except Exception as exc:
            raise IconLabError("The chosen candidate is not an applyable 16×16 RGBA PNG: %s" % exc, 409)
        digest = _file_sha(cpath)
        if digest != cand.get("sha256"):
            raise IconLabError("The chosen candidate file no longer matches its recorded hash. Nothing was approved.", 409)
        if project.get("approval"):
            project.setdefault("approvalHistory", []).append(dict(project["approval"], supersededAt=utcnow()))
        now = utcnow()
        project["approval"] = {
            "approvedAt": now, "approvedBy": "local user", "candidateId": cid, "candidateSha256": digest,
            "cardId": lib["cardId"], "chapterKey": lib["chapterKey"], "title": expected_title,
            "confirmations": {"typedExactTitle": expected_title, "comparedAtActualCardSize": True},
            "priorAuthorization": project.get("priorDecision") or project.get("replaceAuthorized"),
            "note": "Approval recorded locally. No upload or Yoto write happens until the separate Replace action.",
        }
        _event(project, "replacement-approved", candidateId=cid, sha256=digest, cardId=lib["cardId"],
               chapterKey=lib["chapterKey"], title=expected_title)
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return get_project(pid)


def _old_display_backup(chapter: dict) -> dict:
    chapter_display = chapter.get("display") if isinstance(chapter.get("display"), dict) else {}
    tracks = []
    for track in chapter.get("tracks") or []:
        display = track.get("display") if isinstance(track.get("display"), dict) else {}
        tracks.append({"hadDisplay": isinstance(track.get("display"), dict),
                       "icon16x16": display.get("icon16x16")})
    return {"chapterDisplay": dict(chapter_display), "tracks": tracks}


def apply_replacement(pid: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    with _project_lock(pid):
        project = _load_project(pid)
        if not project.get("replaceAuthorized"):
            raise IconLabError("Replacement is not authorized for this title.", 403)
        appr = project.get("approval")
        winner = project.get("winner") or {}
        if not isinstance(appr, dict) or not appr.get("approvedAt"):
            raise IconLabError("Explicit replacement approval is required before anything is written to Yoto.", 409)
        if appr.get("candidateId") != winner.get("candidateId"):
            raise IconLabError("The approval does not match the current winner. Re-approve the chosen candidate.", 409)
        applies = project.get("applies") or []
        if applies and applies[-1].get("status") == "applied" and not applies[-1].get("rolledBackAt"):
            raise IconLabError("This icon is already applied. Roll it back before applying again.", 409)
        lib = project.get("library") or {}
        if not lib.get("verified") or appr.get("cardId") != lib.get("cardId") or appr.get("chapterKey") != lib.get("chapterKey"):
            raise IconLabError("The live card binding changed after approval. Preview and approve again.", 409)
        cand = next((c for c in project.get("candidates") or [] if c.get("id") == appr.get("candidateId")), None)
        if cand is None:
            raise IconLabError("The approved candidate is missing.", 409)
        cpath = _resolve_inside(_project_dir(pid), cand["file"])
        png_bytes = cpath.read_bytes()
        if _sha(png_bytes) != appr.get("candidateSha256"):
            raise IconLabError("The approved PNG changed on disk after approval. Nothing was written.", 409)
        try:
            from PIL import Image
            with Image.open(io.BytesIO(png_bytes)) as im:
                im.load()
                if im.format != "PNG" or tuple(im.size) != (16, 16) or im.mode != "RGBA":
                    raise ValueError("not a 16×16 RGBA PNG")
        except Exception as exc:
            raise IconLabError("The approved candidate is no longer a valid 16×16 RGBA PNG: %s" % exc, 409)
        from . import yotolib
        card_id, chapter_key = appr["cardId"], appr["chapterKey"]
        try:
            raw_before = yotolib._raw_card(card_id)
        except Exception as exc:
            raise IconLabError("Could not read the live card before applying: %s. Nothing was changed." % exc, 502)
        chapter_before = _chapter_by_key(raw_before, chapter_key)
        if chapter_before is None:
            raise IconLabError("The exact chapter %s no longer exists on card %s. Nothing was changed." % (chapter_key, card_id), 409)
        if _norm_title(chapter_before.get("title") or "") != _norm_title(project.get("title") or ""):
            raise IconLabError("The live chapter title no longer matches this project. Nothing was changed; re-verify the identity.", 409)
        old_ref = _chapter_icon_ref(chapter_before)
        old_bytes = None
        old_fetch_error = ""
        if old_ref:
            try:
                old_bytes = yotolib.icon_bytes(old_ref)
            except Exception as exc:
                old_fetch_error = str(exc)
                raise IconLabError("Could not archive the live original icon before replacing it: %s. Nothing was changed." % exc, 502)
        now = utcnow()
        backup_id = "backup-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
        backup_dir = _project_dir(pid) / "backups" / backup_id
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "card-before.json").write_text(json.dumps(raw_before, ensure_ascii=False, indent=1), encoding="utf-8")
        backup = {
            "id": backup_id, "createdAt": now, "cardId": card_id, "chapterKey": chapter_key,
            "chapterTitle": chapter_before.get("title") or "", "oldIconRef": old_ref,
            "oldIconFile": "", "oldIconSha256": "", "rawCardFile": "backups/%s/card-before.json" % backup_id,
            "oldDisplay": _old_display_backup(chapter_before),
            "rawCardSha256": _file_sha(backup_dir / "card-before.json"),
        }
        if old_bytes is not None:
            old_path = backup_dir / "original-icon.png"
            old_path.write_bytes(old_bytes)
            backup.update({"oldIconFile": "backups/%s/original-icon.png" % backup_id,
                           "oldIconSha256": _sha(old_bytes), "oldIconBytes": len(old_bytes)})
            project["assets"]["backup-" + backup_id] = {"file": backup["oldIconFile"], "mime": "image/png"}
        project.setdefault("backups", []).append(backup)
        _event(project, "original-backed-up", backupId=backup_id, oldIconRef=old_ref,
               oldIconSha256=backup["oldIconSha256"], sha256=appr["candidateSha256"])
        _write_json(_project_path(pid), project)
        try:
            result = yotolib.set_icon(card_id, chapter_key, png_bytes)
        except Exception as exc:
            _event(project, "replacement-apply-failed", error=str(exc), backupId=backup_id,
                   note="Backup retained. Approval retained for retry. No applied record was added.")
            project["updatedAt"] = utcnow()
            _write_json(_project_path(pid), project)
            raise IconLabError("Yoto did not accept the replacement: %s. The original backup was kept and approval remains valid for a retry." % exc, 502)
        after_ref = old_ref
        try:
            for row in result.get("chapters") or []:
                if row.get("key") == chapter_key and row.get("icon"):
                    after_ref = row["icon"]
        except Exception:
            pass
        apply_rec = {
            "id": "apply-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3)),
            "status": "applied", "appliedAt": utcnow(), "appliedBy": "local user", "candidateId": cand["id"],
            "candidateSha256": appr["candidateSha256"], "cardId": card_id, "chapterKey": chapter_key,
            "title": project.get("title"), "backupId": backup_id, "beforeIconRef": old_ref,
            "afterIconRef": after_ref, "approval": appr, "rolledBackAt": None,
        }
        project["applies"].append(apply_rec)
        project["apply"] = apply_rec
        project.setdefault("approvalHistory", []).append(dict(appr, consumedAt=apply_rec["appliedAt"],
                                                               consumedByApplyId=apply_rec["id"]))
        project["approval"] = None
        _event(project, "replacement-applied", applyId=apply_rec["id"], candidateId=cand["id"],
               cardId=card_id, chapterKey=chapter_key, backupId=backup_id, sha256=appr["candidateSha256"])
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return get_project(pid)


def _restore_icon_fields(raw_card: dict, chapter_key: str, old_display_backup: dict) -> None:
    """Restore only icon16x16 fields recorded in the pre-apply backup."""
    chapter = _chapter_by_key(raw_card, chapter_key)
    if chapter is None:
        raise IconLabError("The applied chapter no longer exists; cannot roll it back in place.", 409)
    old_chapter_display = old_display_backup.get("chapterDisplay") or {}
    display = chapter.get("display") if isinstance(chapter.get("display"), dict) else {}
    if old_chapter_display.get("icon16x16"):
        display["icon16x16"] = old_chapter_display["icon16x16"]
    else:
        display.pop("icon16x16", None)
    if display or "display" in chapter:
        chapter["display"] = display
    old_tracks = old_display_backup.get("tracks") or []
    for index, track in enumerate(chapter.get("tracks") or []):
        old = old_tracks[index] if index < len(old_tracks) else {}
        tdisplay = track.get("display") if isinstance(track.get("display"), dict) else {}
        if old.get("icon16x16"):
            tdisplay["icon16x16"] = old["icon16x16"]
        else:
            tdisplay.pop("icon16x16", None)
        if tdisplay or "display" in track:
            track["display"] = tdisplay


def rollback_replacement(pid: str) -> dict:
    with _project_lock(pid):
        project = _load_project(pid)
        applies = project.get("applies") or []
        rec = next((a for a in reversed(applies) if a.get("status") == "applied" and not a.get("rolledBackAt")), None)
        if rec is None:
            raise IconLabError("There is no applied replacement to roll back.", 409)
        backup = next((b for b in project.get("backups") or [] if b.get("id") == rec.get("backupId")), None)
        if backup is None:
            raise IconLabError("The original backup record is missing; cannot safely roll back.", 409)
        try:
            from . import yotolib
            raw = yotolib._raw_card(rec["cardId"])
            _restore_icon_fields(raw, rec["chapterKey"], backup.get("oldDisplay") or {})
            client = yotolib._client()
            yotolib._write(raw, client)
        except Exception as exc:
            _event(project, "rollback-failed", applyId=rec["id"], error=str(exc))
            project["updatedAt"] = utcnow()
            _write_json(_project_path(pid), project)
            raise IconLabError("Yoto did not accept the rollback: %s. The applied record and backup remain so you can retry." % exc, 502)
        now = utcnow()
        rec["status"] = "rolled_back"
        rec["rolledBackAt"] = now
        rec["rolledBackBy"] = "local user"
        rb = {"id": "rollback-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3)),
              "at": now, "applyId": rec["id"], "backupId": backup["id"], "restoredIconRef": backup.get("oldIconRef") or "",
              "restoredSha256": backup.get("oldIconSha256") or "", "note": "Original display icon fields restored from backup."}
        project.setdefault("rollbacks", []).append(rb)
        project["apply"] = dict(rec)
        _event(project, "replacement-rolled-back", rollbackId=rb["id"], applyId=rec["id"],
               backupId=backup["id"], restoredSha256=rb["restoredSha256"])
        project["state"] = _derive_state(project)
        _write_json(_project_path(pid), project)
    return get_project(pid)


# ---------------------------------------------------------------------------
# accepted-winner publication
# ---------------------------------------------------------------------------
#
# Saving a winner is deliberately local.  Publication is a second, explicit
# action.  A project can be published here only when:
#   * its current winner is the accepted winner and its PNG hash still matches;
#   * it was bound to an exact live card + chapter (library.verified); and
#   * the caller confirms the batch.
# Every write archives the live card and old icon first and records an ordinary
# applies/backups entry, so the existing rollback path still works.


def _active_apply(project: dict) -> dict | None:
    applies = project.get("applies") or []
    last = applies[-1] if applies else None
    return last if (isinstance(last, dict) and last.get("status") == "applied"
                    and not last.get("rolledBackAt")) else None


def publish_board(summaries: list[dict] | None = None) -> dict:
    """Compact truth about accepted icons and their real Yoto destinations."""
    rows = list_projects() if summaries is None else summaries
    counts = {
        "total": 0, "onCards": 0, "readyToPublish": 0, "needsLiveCard": 0,
        "liveReused": 0, "chosenNotAccepted": 0, "needsIcon": 0,
    }
    ready_ids: list[str] = []
    ready_groups: dict[str, dict] = {}
    needs_card_groups: dict[str, int] = {}
    no_icon_groups: dict[str, int] = {}
    for row in rows:
        counts["total"] += 1
        col = row.get("collection") or "Other"
        if row.get("liveApplied"):
            counts["onCards"] += 1
        elif row.get("liveReuse"):
            counts["liveReused"] += 1
        elif row.get("acceptedCurrent"):
            if row.get("libraryVerified") and row.get("cardId"):
                counts["readyToPublish"] += 1
                ready_ids.append(row["id"])
                g = ready_groups.setdefault(col, {"collection": col, "count": 0, "cardIds": []})
                g["count"] += 1
                if row["cardId"] not in g["cardIds"]:
                    g["cardIds"].append(row["cardId"])
            else:
                counts["needsLiveCard"] += 1
                needs_card_groups[col] = needs_card_groups.get(col, 0) + 1
        elif row.get("winnerCandidateId"):
            counts["chosenNotAccepted"] += 1
        else:
            counts["needsIcon"] += 1
            no_icon_groups[col] = no_icon_groups.get(col, 0) + 1
    return {
        "ok": True, "counts": counts,
        "readyProjectIds": ready_ids,
        "readyGroups": list(ready_groups.values()),
        "needsLiveCardGroups": [{"collection": k, "count": v} for k, v in sorted(needs_card_groups.items())],
        "noIconGroups": [{"collection": k, "count": v} for k, v in sorted(no_icon_groups.items())],
    }


def _accepted_png(project: dict) -> tuple[dict, dict, bytes]:
    """Return accepted metadata, candidate metadata and verified PNG bytes."""
    winner = project.get("winner") or {}
    accepted = project.get("acceptedWinner") or {}
    cid = str(accepted.get("candidateId") or "")
    if not cid or cid != str(winner.get("candidateId") or ""):
        raise IconLabError("The current winner has not been accepted. Save the choice before publishing.", 409)
    cand = next((c for c in project.get("candidates") or [] if c.get("id") == cid), None)
    if cand is None:
        raise IconLabError("The accepted candidate is missing from the project.", 409)
    if str(accepted.get("sha256") or "") != str(cand.get("sha256") or ""):
        raise IconLabError("The accepted winner hash no longer matches its candidate. Save the choice again.", 409)
    cpath = _resolve_inside(_project_dir(project["id"]), cand.get("file") or "")
    if not cpath.is_file():
        raise IconLabError("The accepted PNG is missing on disk.", 409)
    png_bytes = cpath.read_bytes()
    if _sha(png_bytes) != cand.get("sha256"):
        raise IconLabError("The accepted PNG changed on disk after it was saved. Nothing was written.", 409)
    try:
        from PIL import Image
        with Image.open(io.BytesIO(png_bytes)) as im:
            im.load()
            if im.format != "PNG" or tuple(im.size) != (16, 16) or im.mode != "RGBA":
                raise ValueError("expected a 16×16 RGBA PNG, got %s %s %s" % (im.format, im.size, im.mode))
    except Exception as exc:
        raise IconLabError("The accepted icon is not a valid 16×16 RGBA PNG: %s" % exc, 409)
    return accepted, cand, png_bytes


def _verify_bound_chapter(project: dict, yotolib) -> tuple[dict, str, dict]:
    """Read the live card and verify the saved binding still names this chapter."""
    lib = project.get("library") or {}
    card_id = str(lib.get("cardId") or "")
    chapter_key = str(lib.get("chapterKey") or "")
    if not lib.get("verified") or not card_id or not chapter_key:
        raise IconLabError("This icon has no verified Yoto card and chapter yet. Nothing was written.", 409)
    raw = yotolib._raw_card(card_id)
    chapter = _chapter_by_key(raw, chapter_key)
    if chapter is None:
        raise IconLabError("The bound chapter %s no longer exists on card %s. Nothing was written." % (chapter_key, card_id), 409)
    expected = _norm_title(lib.get("chapterTitle") or project.get("title") or "")
    actual = _norm_title(chapter.get("title") or "")
    if not expected or actual != expected:
        raise IconLabError("The live chapter title no longer matches the verified binding for “%s”. Nothing was written."
                           % (project.get("title") or project["id"]), 409)
    return raw, str(chapter.get("title") or ""), chapter


def _record_existing_live_match(project: dict, after_ref: str, source: str = "live-verification") -> dict:
    """Record an accepted icon that was already live before this reconciliation.

    No upload/write happens here.  These records intentionally have no local
    backup and the UI does not offer rollback for them.  They make the lab
    honest about what is already on the card instead of showing "not applied"
    for a byte-identical live icon.
    """
    accepted = project["acceptedWinner"]
    lib = project["library"]
    now = utcnow()
    rec = {
        "id": "verify-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3)),
        "status": "applied", "appliedAt": now, "appliedBy": "Existing live icon verified",
        "source": source, "verifiedAt": now, "candidateId": accepted["candidateId"],
        "candidateSha256": accepted["sha256"], "cardId": lib["cardId"], "chapterKey": lib["chapterKey"],
        "title": project.get("title"), "backupId": "", "beforeIconRef": "",
        "afterIconRef": after_ref, "approval": None, "rolledBackAt": None,
        "note": "Read back from the live card. Already byte-identical to the accepted PNG; no write was made during verification.",
    }
    project.setdefault("applies", []).append(rec)
    project["apply"] = rec
    _event(project, "existing-live-icon-verified", candidateId=rec["candidateId"],
           cardId=rec["cardId"], chapterKey=rec["chapterKey"], sha256=rec["candidateSha256"],
           source=source)
    project["state"] = _derive_state(project)
    project["updatedAt"] = now
    return rec


def verify_live_publications() -> dict:
    """Read-only reconciliation: mark bound accepted icons already live.

    This never uploads or writes a Yoto card.  It only fetches live icon bytes
    and records exact SHA-256 matches on the matching bound project.
    """
    from . import yotolib
    checked = already = 0
    errors: list[dict] = []
    raw_cache: dict[str, tuple[dict, dict]] = {}
    for summary in list_projects():
        pid = summary["id"]
        if summary.get("liveApplied") or not summary.get("acceptedCurrent") or not summary.get("libraryVerified"):
            continue
        project = _load_project(pid)
        if _active_apply(project):
            continue
        try:
            accepted, _cand, _png = _accepted_png(project)
            lib = project.get("library") or {}
            card_id = lib["cardId"]
            if card_id not in raw_cache:
                raw_cache[card_id] = (yotolib._raw_card(card_id), {})
            raw, sha_cache = raw_cache[card_id]
            chapter = _chapter_by_key(raw, lib["chapterKey"])
            if chapter is None:
                raise IconLabError("Bound chapter is missing on the live card.")
            expected_title = _norm_title(lib.get("chapterTitle") or project.get("title") or "")
            if _norm_title(chapter.get("title") or "") != expected_title:
                raise IconLabError("Live chapter title no longer matches the verified binding.")
            ref = _chapter_icon_ref(chapter)
            checked += 1
            if not ref:
                continue
            media = yotolib._icon_id(ref)
            if media not in sha_cache:
                sha_cache[media] = _sha(yotolib.icon_bytes(media))
            if sha_cache[media] != accepted["sha256"]:
                continue
            with _project_lock(pid):
                fresh = _load_project(pid)
                if _active_apply(fresh):
                    continue
                _record_existing_live_match(fresh, ref, "live-verification")
                _write_json(_project_path(pid), fresh)
                already += 1
        except Exception as exc:  # one unreadable card must not hide the others
            errors.append({"projectId": pid, "error": "%s: %s" % (type(exc).__name__, exc)})
    return {"ok": not errors, "checked": checked, "verifiedAlreadyLive": already,
            "errors": errors, "publish": publish_board()}


def publish_accepted_winners(project_ids: list[str] | None, *, confirm: bool = False) -> dict:
    """Publish confirmed, accepted winners to their already-bound Yoto cards.

    Each project is independent.  A failure is returned with its project id;
    successful siblings remain applied and the failed project can be retried.
    """
    if confirm is not True:
        raise IconLabError("Confirmation is required. Nothing was written to Yoto.", 400)
    from . import yotolib
    rows = list_projects()
    by_id = {r["id"]: r for r in rows}
    if project_ids is None:
        ids = [r["id"] for r in rows if r.get("liveApplied") is False
               and r.get("acceptedCurrent") and r.get("libraryVerified") and r.get("cardId")]
    else:
        if not isinstance(project_ids, list) or any(not isinstance(x, str) for x in project_ids):
            raise IconLabError("projectIds must be a list of project ids.", 400)
        ids = list(dict.fromkeys(project_ids))
        unknown = [x for x in ids if x not in by_id]
        if unknown:
            raise IconLabError("Project not found: %s" % unknown[0], 404)
    applied: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    for pid in ids:
        row = by_id.get(pid, {})
        if row.get("liveApplied"):
            skipped.append({"projectId": pid, "reason": "already applied"})
            continue
        try:
            with _project_lock(pid):
                project = _load_project(pid)
                if _active_apply(project):
                    skipped.append({"projectId": pid, "reason": "already applied"})
                    continue
                accepted, cand, png_bytes = _accepted_png(project)
                _check, _chapter_title, chapter = _verify_bound_chapter(project, yotolib)
                card_id = project["library"]["cardId"]
                chapter_key = project["library"]["chapterKey"]
                old_ref = _chapter_icon_ref(chapter)
                old_bytes = None
                if old_ref:
                    try:
                        old_bytes = yotolib.icon_bytes(yotolib._icon_id(old_ref))
                    except Exception as exc:
                        raise IconLabError("Could not archive the live icon before replacing it: %s. Nothing was written." % exc, 502)
                    if _sha(old_bytes) == accepted["sha256"]:
                        _record_existing_live_match(project, old_ref, "live-verification-during-publish")
                        _write_json(_project_path(pid), project)
                        skipped.append({"projectId": pid, "reason": "already live; verified and recorded"})
                        continue
                raw_before = yotolib._raw_card(card_id)
                # Re-read the raw card for the archived copy, then keep the
                # already-validated chapter object for its exact old display.
                chapter = _chapter_by_key(raw_before, chapter_key) or chapter
                old_ref = _chapter_icon_ref(chapter) or old_ref
                if old_ref and old_bytes is None:
                    old_bytes = yotolib.icon_bytes(yotolib._icon_id(old_ref))
                now = utcnow()
                backup_id = "backup-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
                backup_dir = _project_dir(pid) / "backups" / backup_id
                backup_dir.mkdir(parents=True, exist_ok=True)
                (backup_dir / "card-before.json").write_text(
                    json.dumps(raw_before, ensure_ascii=False, indent=1), encoding="utf-8")
                backup = {
                    "id": backup_id, "createdAt": now, "cardId": card_id, "chapterKey": chapter_key,
                    "chapterTitle": chapter.get("title") or "",
                    "oldIconRef": old_ref, "oldIconFile": "", "oldIconSha256": "",
                    "rawCardFile": "backups/%s/card-before.json" % backup_id,
                    "oldDisplay": _old_display_backup(chapter),
                    "rawCardSha256": _file_sha(backup_dir / "card-before.json"),
                    "source": "accepted-winner batch publication",
                }
                if old_bytes is not None:
                    old_path = backup_dir / "original-icon.png"
                    old_path.write_bytes(old_bytes)
                    backup.update({"oldIconFile": "backups/%s/original-icon.png" % backup_id,
                                   "oldIconSha256": _sha(old_bytes), "oldIconBytes": len(old_bytes)})
                    project["assets"]["backup-" + backup_id] = {"file": backup["oldIconFile"], "mime": "image/png"}
                project.setdefault("backups", []).append(backup)
                _event(project, "original-backed-up", backupId=backup_id, oldIconRef=old_ref,
                       oldIconSha256=backup["oldIconSha256"], sha256=accepted["sha256"],
                       source="accepted-winner batch publication")
                _write_json(_project_path(pid), project)
                try:
                    result = yotolib.set_icon(card_id, chapter_key, png_bytes)
                except Exception as exc:
                    _event(project, "replacement-apply-failed", error=str(exc), backupId=backup_id,
                           note="Backup retained. Nothing was applied; safe to retry.")
                    project["updatedAt"] = utcnow()
                    _write_json(_project_path(pid), project)
                    raise IconLabError("Yoto did not accept the replacement: %s. The original backup was kept." % exc, 502)
                after_ref = old_ref
                for ch in result.get("chapters") or []:
                    if ch.get("key") == chapter_key and ch.get("icon"):
                        after_ref = ch["icon"]
                approval = {
                    "approvedAt": now, "approvedBy": "local user (confirmed batch publication)",
                    "candidateId": accepted["candidateId"], "candidateSha256": accepted["sha256"],
                    "cardId": card_id, "chapterKey": chapter_key, "title": project.get("title") or "",
                    "confirmations": {"explicitBatchConfirmation": True},
                    "priorAuthorization": {"kind": "user_requested_publish_accepted"},
                }
                rec = {
                    "id": "apply-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3)),
                    "status": "applied", "appliedAt": utcnow(), "appliedBy": "local user",
                    "source": "accepted-winner batch publication", "candidateId": cand["id"],
                    "candidateSha256": accepted["sha256"], "cardId": card_id,
                    "chapterKey": chapter_key, "title": project.get("title"),
                    "backupId": backup_id, "beforeIconRef": old_ref, "afterIconRef": after_ref,
                    "approval": approval, "rolledBackAt": None,
                }
                project.setdefault("applies", []).append(rec)
                project["apply"] = rec
                project.setdefault("approvalHistory", []).append(
                    dict(approval, consumedAt=rec["appliedAt"], consumedByApplyId=rec["id"]))
                project["approval"] = None
                _event(project, "replacement-applied", applyId=rec["id"], candidateId=cand["id"],
                       cardId=card_id, chapterKey=chapter_key, backupId=backup_id,
                       sha256=accepted["sha256"], source="accepted-winner batch publication")
                project["state"] = _derive_state(project)
                project["updatedAt"] = utcnow()
                _write_json(_project_path(pid), project)
                applied.append({"projectId": pid, "cardId": card_id, "chapterKey": chapter_key,
                                "candidateId": cand["id"], "sha256": accepted["sha256"], "backupId": backup_id})
        except Exception as exc:
            errors.append({"projectId": pid, "error": str(exc)})
    # Drop stale raw-card cache; subsequent reads must see what Yoto accepted.
    try:
        yotolib._invalid()
    except Exception:
        pass
    return {"ok": not errors, "appliedCount": len(applied), "skippedCount": len(skipped),
            "applied": applied, "skipped": skipped, "errors": errors, "publish": publish_board()}


def dismiss_stopped_queue_jobs() -> dict:
    """Hide stopped book-queue jobs and reset saved selection.

    Only inactive jobs with a queueRunId are dismissed.  Manual jobs, running
    work and every finished artifact are left untouched.  Files stay on disk
    as audit history under iconlab/jobs; _all_jobs ignores dismissed records.
    """
    now = utcnow()
    dismissed = 0
    for job in _all_jobs():
        if (job.get("queueRunId") and job.get("status") in ("canceled", "interrupted", "error")
                and not job.get("dismissedAt")):
            job["dismissedAt"] = now
            job["dismissedReason"] = "Stopped batch removed from the active Icon Studio"
            job["resumable"] = False
            job["updatedAt"] = now
            _write_json(_job_path(job["id"]), job)
            dismissed += 1
    with _file_lock(data_root()):
        q = _queue_load()
        q["selected"] = []
        q["expanded"] = {}
        q["lastRun"] = None
        q = _queue_save(q)
    return {"ok": True, "dismissed": dismissed, "queue": _queue_context()}


# ---------------------------------------------------------------------------
# HTTP-agnostic API dispatch (server.py adapts its Handler to this)
# ---------------------------------------------------------------------------


def _pdict(body) -> dict:
    return body if isinstance(body, dict) else {}


def _query_flag(query: dict | None, key: str) -> bool:
    vals = (query or {}).get(key) or []
    if isinstance(vals, str):
        vals = [vals]
    return any(str(v).strip().lower() not in ("", "0", "false", "no") for v in vals)


def dispatch(method: str, path: str, query: dict | None = None, body: Any = None,
             raw: bytes | None = None, headers: dict | None = None) -> dict:
    """Return a JSON-ready dict, or a ``{"__file__": Path, "mime": ...}`` marker.

    Every mutating function above is also directly importable and testable.
    No handler here starts a model except an explicit enqueue/resume call.
    """
    method = str(method or "GET").upper()
    headers = headers or {}
    path = str(path or "")
    if path == "/api/iconlab" and method == "GET":
        _archive_projects()
        from . import iconlab_context
        rows = list_projects()
        return {
            "ok": True, "projects": rows, "books": book_catalog(), "engine": engine_status(),
            "queue": _queue_context(), "research": iconlab_context.capabilities(),
            "publish": publish_board(rows),
            "importBatch": latest_import_batch_summary(),
            "features": {"batchImport": True, "autoIconOptions": True,
                         "minimaxH3Image": _preferred_image_engine() == MINIMAX_IMAGE_ENGINE},
            "archive": {"available": (archive_root() / "raw").is_dir(),
                        "label": "Icon Lab Round 2 Qwen edit archive (read-only evidence; imported as local copies)"},
            "states": STATE_LABELS, "roles": ROLES, "importance": IMPORTANCE,
            "maxReferenceBytes": MAX_REFERENCE_BYTES, "maxInputReferences": _image_engine_limit(),
            "warmGraceSeconds": 0,
        }
    if path == "/api/iconlab/projects" and method == "POST":
        return {"ok": True, "project": create_project(_pdict(body))}
    if path == "/api/iconlab/books" and method == "GET":
        return {"ok": True, "books": book_catalog()}
    if path == "/api/iconlab/books/autofill" and method == "POST":
        return request_book_autofill(str(_pdict(body).get("collection") or ""))
    if path == "/api/iconlab/queue" and method == "GET":
        return _queue_context()
    if path == "/api/iconlab/queue" and method == "POST":
        return update_queue_state(_pdict(body))
    if path == "/api/iconlab/queue/start" and method == "POST":
        payload = _pdict(body)
        cols = payload.get("collections")
        if cols is not None and not isinstance(cols, list):
            raise IconLabError("collections must be a list of book names.", 400)
        return start_book_queue(cols, remember=payload.get("remember", True) is not False,
                                auto_icons=payload.get("autoIcons") is True)
    if path == "/api/iconlab/queue/pause" and method == "POST":
        return pause_book_queue()
    if path == "/api/iconlab/queue/clear-stopped" and method == "POST":
        return dismiss_stopped_queue_jobs()
    if path == "/api/iconlab/publish" and method == "GET":
        return publish_board()
    if path == "/api/iconlab/publish/verify" and method == "POST":
        return verify_live_publications()
    if path == "/api/iconlab/publish/apply" and method == "POST":
        payload = _pdict(body)
        return publish_accepted_winners(payload.get("projectIds"), confirm=payload.get("confirm") is True)
    if path == "/api/iconlab/intelligence" and method == "GET":
        from . import iconlab_context
        return {"ok": True, "research": iconlab_context.capabilities()}
    if path == "/api/iconlab/library/import" and method == "POST":
        return import_yoto_book(str(_pdict(body).get("cardId") or ""))
    if path == "/api/iconlab/library/import-batch" and method == "POST":
        return start_import_batch(_pdict(body).get("cardIds"))
    m = re.match(r"^/api/iconlab/library/import-batches/([^/]+)$", path)
    if m and method == "GET":
        batch = get_import_batch(urllib.parse.unquote(m.group(1)))
        return {"ok": True, "batch": batch, "summary": _import_batch_summary(batch)}
    if path == "/api/iconlab/warm" and method == "GET":
        return {"ok": True, "keepWarm": keep_warm_enabled(), "engine": engine_status()}
    if path == "/api/iconlab/warm" and method == "POST":
        val = _pdict(body).get("keepWarm")
        if not isinstance(val, bool):
            raise IconLabError("keepWarm must be true or false.", 400)
        return set_keep_warm(val)
    if path == "/api/iconlab/winners" and method == "GET":
        return {"ok": True, **winner_board()}
    if path == "/api/iconlab/winners/accept" and method == "POST":
        payload = _pdict(body)
        return accept_chosen_winners(payload.get("projectIds") if "projectIds" in payload else None)
    if path == "/api/iconlab/jobs" and method == "GET":
        return list_jobs()
    m = re.match(r"^/api/iconlab/jobs/([A-Za-z0-9._-]+)$", path)
    if m and method == "GET":
        return {"ok": True, "job": get_job(m.group(1))}
    m = re.match(r"^/api/iconlab/jobs/([A-Za-z0-9._-]+)/(cancel|resume)$", path)
    if m and method == "POST":
        job = cancel_job(m.group(1)) if m.group(2) == "cancel" else resume_job(m.group(1))
        return {"ok": True, "job": job, "engine": engine_status()}

    # Asset GET is intentionally narrow and read-only.
    m = re.match(r"^/api/iconlab/projects/([^/]+)/asset/([^/]+)$", path)
    if m and method == "GET":
        pid, aid = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
        target, mime = asset_path(pid, aid)
        return {"__file__": target, "mime": mime}

    m = re.match(r"^/api/iconlab/projects/([^/]+)$", path)
    if m:
        pid = urllib.parse.unquote(m.group(1))
        if method == "GET":
            return {"ok": True, "project": get_project(pid, ensure_legacy=not _query_flag(query, "quick"))}
        if method in ("PATCH", "POST"):
            return {"ok": True, "project": update_project(pid, _pdict(body), ensure_legacy=not _query_flag(query, "quick"))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/references$", path)
    if m and method == "POST":
        pid = urllib.parse.unquote(m.group(1))
        filename = urllib.parse.unquote(str(headers.get("X-Iconlab-Filename") or headers.get("x-iconlab-filename") or "reference"))
        role = str(headers.get("X-Iconlab-Role") or headers.get("x-iconlab-role") or "character_likeness")
        importance = str(headers.get("X-Iconlab-Importance") or headers.get("x-iconlab-importance") or "inspiration_only")
        note = urllib.parse.unquote(str(headers.get("X-Iconlab-Note") or headers.get("x-iconlab-note") or ""))
        focus = headers.get("X-Iconlab-Focus") or headers.get("x-iconlab-focus")
        if raw is None:
            raise IconLabError("No image bytes were received for the dropped reference.", 400)
        return {"ok": True, **add_reference(pid, raw, filename, role, importance, note, focus)}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/references/reorder$", path)
    if m and method == "POST":
        return {"ok": True, "project": reorder_references(urllib.parse.unquote(m.group(1)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/references/url$", path)
    if m and method == "POST":
        return {"ok": True, **add_reference_from_url(urllib.parse.unquote(m.group(1)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/references/([^/]+)/crop-source$", path)
    if m and method == "POST":
        return {"ok": True, "project": make_reference_source(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/context$", path)
    if m and method in ("GET", "POST"):
        from . import iconlab_context
        pid = urllib.parse.unquote(m.group(1))
        payload = _pdict(body)
        result = iconlab_context.enrich_project(pid, refresh=bool(payload.get("refresh")), add_refs=True)
        return {"ok": True, **result, "project": get_project(pid, ensure_legacy=False)}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/references/([^/]+)$", path)
    if m and method in ("PATCH", "POST"):
        return {"ok": True, "project": update_reference(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/raws/([^/]+)/shortlist$", path)
    if m and method == "POST":
        return {"ok": True, "project": shortlist_raw(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/raws/([^/]+)$", path)
    if m and method in ("PATCH", "POST"):
        return {"ok": True, "project": patch_raw(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/ladder$", path)
    if m and method == "POST":
        return {"ok": True, **generate_ladder(urllib.parse.unquote(m.group(1)), _pdict(body))}

    m = re.match(r"^/api/iconlab/projects/([^/]+)/candidates/([^/]+)$", path)
    if m and method in ("PATCH", "POST"):
        return {"ok": True, "project": update_candidate(
            urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), _pdict(body))}

    simple_posts = {
        "winner": lambda pid, payload: choose_winner(pid, payload),
        "decision": lambda pid, payload: record_decision(pid, payload),
        "reopen": lambda pid, payload: reopen_project(pid),
        "jobs": lambda pid, payload: {"ok": True, "job": enqueue_job(pid, payload), "engine": engine_status()},
        "bind": lambda pid, payload: bind_project(pid, payload),
        "approve": lambda pid, payload: approve_replacement(pid, payload),
        "apply": lambda pid, payload: apply_replacement(pid, payload),
        "rollback": lambda pid, payload: rollback_replacement(pid),
    }
    m = re.match(r"^/api/iconlab/projects/([^/]+)/(winner|decision|reopen|jobs|bind|approve|apply|rollback)$", path)
    if m and method == "POST":
        pid = urllib.parse.unquote(m.group(1))
        action = m.group(2)
        result = simple_posts[action](pid, _pdict(body))
        if action == "jobs":
            return result
        return {"ok": True, "project": result}
    raise IconLabError("Not found", 404)
