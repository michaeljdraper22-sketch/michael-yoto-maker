"""Opt-in diagnostics: redacted reports and one-click sending via a relay.

Reports are built locally and shown to the user before anything is sent. The
relay (relay/worker.js) holds the GitHub token server-side and creates a public
issue. Without a relay URL, the app can still copy/save the report or open the
GitHub issue chooser.

Privacy rules:
* never read or include credentials from config (card numbers, PINs, tokens,
  API keys, emails)
* scrub the log tail and every report section before returning or uploading
* source summary contains counts/booleans only; no library names or slugs
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests

from . import appinfo, config

log = logging.getLogger("diagnostics")

BODY_CAP = 60_000
MESSAGE_CAP = 4_000
LOG_TAIL_CHARS = 40_000
AUTO_INTERVAL_S = 3600.0
RELAY_TIMEOUT_S = 30

_LOCK = threading.RLock()
_STATS: dict[str, int] = {}
_CRUMBS: list[tuple[float, str]] = []
_USAGE: dict[str, int] = {}
_CRUMB_MAX = 40
_dirty_prev_session = False
_trigger_installed = False
_auto_busy = threading.Lock()


class DiagnosticsError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# redaction
# --------------------------------------------------------------------------

_QUERY_CRED_RE = re.compile(
    r"(?i)\b((?:access_token|refresh_token|token|api[_-]?key|key|"
    r"password|pass|pwd|username|user|auth|signature|sig|expires|"
    r"pin|cardnumber|card_number|identity|identitykey|secret|d)=)"
    r"[^&\s'\"<>]+")
_JSON_CRED_RE = re.compile(
    r'(?i)"(cardNumber|pin|identity|identityKey|accessToken|refreshToken|'
    r'apiKey|password|pass|token|email|clientId|deviceId|accessKey|'
    r'cookies?)"\s*:\s*"[^"]*"')
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+")
_URL_USERINFO_RE = re.compile(r"(?i)https?://[^\s/:@]+:[^\s/@]+@")
_EMAIL_RE = re.compile(r"(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_WIN_PATH_RE = re.compile(r"(?i)\b[a-z]:\\[^\s\"'<>|]+")
_POSIX_HOME_RE = re.compile(r"(?i)(/(?:home|users)/)[^/\s\"']+")
_CARD_RE = re.compile(r"(?<!\d)\d{12,19}(?!\d)")


def scrub(text) -> str:
    """Redact credentials, emails, personal paths and card-like numbers."""
    try:
        value = str(text if text is not None else "")
    except Exception:
        return ""
    try:
        value = _JSON_CRED_RE.sub(lambda m: '"%s": "REDACTED"' % m.group(1), value)
        value = _QUERY_CRED_RE.sub(r"\1REDACTED", value)
        value = _BEARER_RE.sub(r"\1REDACTED", value)
        value = _URL_USERINFO_RE.sub("https://REDACTED@", value)
        value = _EMAIL_RE.sub("REDACTED@example.invalid", value)
        value = _WIN_PATH_RE.sub("<path>", value)
        value = _POSIX_HOME_RE.sub(r"\1USER/", value)
        value = _CARD_RE.sub("REDACTED-CARD", value)
    except Exception:  # noqa: BLE001 - redaction must never break a report
        pass
    return value


def _known_config_secrets() -> list[str]:
    """Exact sensitive values currently stored in config (backstop only)."""
    values: set[str] = set()
    sensitive = ("password", "secret", "token", "apikey", "cardnumber", "pin",
                 "identity", "accesskey", "contactemail", "email",
                 "clientid", "deviceid")

    def walk(node, path=""):
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, ("%s.%s" % (path, key)).strip("."))
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, "%s.%d" % (path, index))
        elif isinstance(node, str):
            key = path.lower()
            value = node.strip()
            if len(value) >= 4 and any(part in key for part in sensitive) \
                    and value.lower() not in ("true", "false"):
                values.add(value)

    try:
        walk(config.load())
    except Exception:  # noqa: BLE001
        return []
    return sorted(values, key=len, reverse=True)


def scrub_known(text) -> str:
    """Apply generic redaction, then mask exact secrets from the local config."""
    out = scrub(text)
    try:
        for secret in _known_config_secrets():
            if secret in out:
                out = out.replace(secret, "REDACTED")
    except Exception:  # noqa: BLE001
        pass
    return out


class RedactingFormatter(logging.Formatter):
    def format(self, record):
        return scrub(super().format(record))


# --------------------------------------------------------------------------
# paths, logging, session feedback
# --------------------------------------------------------------------------

def log_dir() -> Path:
    return Path(config.APP_DIR) / "logs"


def log_file() -> Path:
    return log_dir() / "mym.log"


def setup_logging() -> Path:
    path = log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, RotatingFileHandler) and \
                Path(getattr(handler, "baseFilename", "")) == path:
            return path
    handler = RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(RedactingFormatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    if root.level in (logging.NOTSET, logging.WARNING):
        root.setLevel(logging.INFO)
    return path


def log_tail(max_chars: int = LOG_TAIL_CHARS) -> str:
    try:
        path = log_file()
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_chars:
                handle.seek(-max_chars, os.SEEK_END)
                data = handle.read()
                cut = data.find(b"\n")
                data = data[cut + 1:] if cut >= 0 else data
            else:
                data = handle.read()
        return scrub(data.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return "(no log file yet)"


def session_start() -> bool:
    """Mark the session open; True when the previous session did not exit."""
    global _dirty_prev_session
    try:
        path = log_dir() / "session.open"
        _dirty_prev_session = path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(os.getpid()), encoding="utf-8")
        if _dirty_prev_session:
            logging.getLogger("diagnostics").warning(
                "previous session did not shut down cleanly")
    except Exception:  # noqa: BLE001
        _dirty_prev_session = False
    return _dirty_prev_session


def session_end() -> None:
    try:
        (log_dir() / "session.open").unlink()
    except OSError:
        pass


def stat(key: str, add: int = 1) -> None:
    try:
        with _LOCK:
            _STATS[str(key)] = _STATS.get(str(key), 0) + int(add)
    except Exception:  # noqa: BLE001
        pass


def crumb(text: str) -> None:
    try:
        with _LOCK:
            _CRUMBS.append((time.time(), str(text)[:160]))
            del _CRUMBS[:-_CRUMB_MAX]
    except Exception:  # noqa: BLE001
        pass


def usage(feature: str) -> None:
    try:
        with _LOCK:
            _USAGE[str(feature)] = _USAGE.get(str(feature), 0) + 1
    except Exception:  # noqa: BLE001
        pass


def snapshot() -> dict:
    with _LOCK:
        stats = dict(_STATS)
        crumbs = list(_CRUMBS)
        usage_counts = dict(_USAGE)
    return {
        "stats": stats,
        "crumbs": [{"at": at, "text": scrub(text)} for at, text in crumbs],
        "usage": usage_counts,
        "prevSessionDirty": bool(_dirty_prev_session),
    }


# --------------------------------------------------------------------------
# relay + settings
# --------------------------------------------------------------------------

def relay_url(cfg: dict | None = None) -> str:
    """Effective report relay URL (env > config > built-in default)."""
    cfg = cfg if isinstance(cfg, dict) else config.load()
    diag = cfg.get("diagnostics") or {}
    raw = (os.environ.get("YOTO_REPORT_URL") or diag.get("relayUrl")
           or appinfo.DEFAULT_REPORT_RELAY_URL)
    return appinfo.normalize_relay_url(raw)


def _report_url(base: str) -> str:
    base = base.rstrip("/")
    return base if base.endswith("/report") else base + "/report"


def install_id() -> str:
    diag = config.get("diagnostics", default={}) or {}
    iid = str(diag.get("installId") or "").strip()
    if not iid:
        iid = secrets.token_hex(8)
        try:
            config.save({"diagnostics": {"installId": iid}})
        except Exception:  # noqa: BLE001
            pass
    return iid


def status() -> dict:
    view = dict(config.public_view().get("diagnostics") or {})
    view["autoIntervalMinutes"] = int(AUTO_INTERVAL_S // 60)
    return view


# --------------------------------------------------------------------------
# report building
# --------------------------------------------------------------------------

def _clean_client(client) -> dict:
    if not isinstance(client, dict):
        return {}
    out: dict = {}
    for key in ("view", "userAgent", "viewport"):
        value = client.get(key)
        if value:
            out[key] = scrub(str(value))[:500]
    crumbs = []
    for item in (client.get("crumbs") or [])[:40]:
        if isinstance(item, dict):
            text = str(item.get("text") or "")
            at = item.get("at")
            crumbs.append({"at": at, "text": scrub(text)[:160]})
        elif item:
            crumbs.append({"text": scrub(str(item))[:160]})
    if crumbs:
        out["crumbs"] = crumbs
    errors = []
    for item in (client.get("errors") or [])[:10]:
        if not isinstance(item, dict):
            continue
        errors.append({
            key: scrub(str(item.get(key) or ""))[:1500]
            for key in ("type", "message", "stack", "at", "view")
            if item.get(key)
        })
    if errors:
        out["errors"] = errors
    stats = {}
    for key, value in (client.get("stats") or {}).items():
        if len(stats) >= 30:
            break
        try:
            stats[str(key)[:60]] = int(value)
        except (TypeError, ValueError):
            continue
    if stats:
        out["stats"] = stats
    return out


def _system_info() -> dict:
    return {
        "app_version": appinfo.APP_VERSION,
        "install_id": install_id(),
        "os": "%s %s (%s)" % (platform.system(), platform.release(),
                              platform.machine()),
        "python": platform.python_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
    }


def _sources_summary() -> dict:
    view = config.public_view()
    lib = view.get("library") or {}
    sources = lib.get("sources") or []
    return {
        "libby_libraries": len(sources),
        "libby_cards_saved": sum(1 for s in sources
                                 if s.get("hasCard") and s.get("hasPin")),
        "hoopla_profile": bool((view.get("hoopla") or {}).get("configured")),
        "yoto_connected": bool((view.get("yoto") or {}).get("connected")),
        "debrid": bool((view.get("debrid") or {}).get("configured")),
        "epic": bool((view.get("epic") or {}).get("configured")),
        "youtube": bool((view.get("youtube") or {}).get("configured")
                        or (view.get("youtube") or {}).get("hasCookies")),
        "stremio_addons": int((view.get("stremio") or {}).get("addonCount") or 0),
    }


def _settings_summary() -> dict:
    opts = config.get("options", default={}) or {}
    return {
        "mp3Bitrate": opts.get("mp3Bitrate", ""),
        "loudnorm": bool(opts.get("loudnorm", True)),
        "loudnormTarget": opts.get("loudnormTarget", -16.0),
        "keepRaw": bool(opts.get("keepRaw", True)),
        "providerOrder": list(config.get("debrid", "providerOrder", default=[]) or []),
    }


def build_report(category: str = "bug", message: str = "",
                 client=None, reason: str = "manual report") -> dict:
    cat = str(category or "bug").strip().lower()
    if cat not in ("bug", "feedback"):
        cat = "bug"
    label = "Bug" if cat == "bug" else "Feedback"
    note = scrub_known(message or "").strip()[:MESSAGE_CAP]
    if not note:
        note = "(no description provided)"
    info = _system_info()
    client_clean = _clean_client(client)
    session = snapshot()
    log_text = log_tail()
    lines = [
        "## What was reported",
        "",
        note,
        "",
        "## App and system",
        "",
        "```json",
        json.dumps(info, indent=2, ensure_ascii=False),
        "```",
        "",
        "## Sources configured (counts only)",
        "",
        "```json",
        json.dumps(_sources_summary(), indent=2, ensure_ascii=False),
        "```",
        "",
        "## Settings (non-secret)",
        "",
        "```json",
        json.dumps(_settings_summary(), indent=2, ensure_ascii=False),
        "```",
        "",
        "## Server session feedback",
        "",
        "```json",
        json.dumps(session, indent=2, ensure_ascii=False),
        "```",
        "",
        "## Browser session feedback",
        "",
        "```json",
        json.dumps(client_clean, indent=2, ensure_ascii=False),
        "```",
        "",
        "## Recent log (redacted)",
        "",
        "```",
        log_text,
        "```",
    ]
    body = scrub_known("\n".join(lines))
    if len(body) > BODY_CAP:
        body = body[:BODY_CAP] + "\n…(truncated)"
    short = note.splitlines()[0].strip() or reason
    short = scrub_known(short)[:70]
    iid = str(info.get("install_id") or "")[:8]
    title = ("[%s] MYM %s — %s%s" % (
        label, appinfo.APP_VERSION, short,
        (" (%s)" % iid) if iid else ""))[:120]
    return {
        "title": title,
        "markdown": body,
        "body": body,
        "category": cat,
        "relayConfigured": bool(relay_url()),
        "githubIssuesUrl": appinfo.GITHUB_ISSUES_URL,
    }


def issue_link(category: str = "bug", message: str = "", client=None) -> dict:
    """Zero-setup report path: a compact prefilled GitHub issue + full report.

    GitHub issue URLs have practical length limits, so the URL carries a short
    summary and the full redacted report is returned for the clipboard.
    """
    report = build_report(category, message, client, reason="github issue")
    cat = report["category"]
    note = scrub_known(message or "").strip()[:1200] or "(no description provided)"
    info = _system_info()
    summary = _sources_summary()
    client_clean = _clean_client(client)
    lines = [
        "## What was reported",
        "",
        note,
        "",
        "## App",
        "",
        "- Michael Yoto Maker %s · Python %s · %s" % (
            appinfo.APP_VERSION, info.get("python", "?"), info.get("os", "?")),
        "- ffmpeg: %s · ffprobe: %s" % (
            "yes" if info.get("ffmpeg") else "no",
            "yes" if info.get("ffprobe") else "no"),
        "- Sources: `%s`" % json.dumps(summary, sort_keys=True),
    ]
    errors = client_clean.get("errors") or []
    if errors:
        lines += ["", "## Browser errors", ""]
        for err in errors[:3]:
            lines.append("- %s: %s" % (
                err.get("type", "error"), str(err.get("message") or "")[:300]))
    crumbs = client_clean.get("crumbs") or []
    if crumbs:
        lines += ["", "## Recent actions", ""]
        for item in crumbs[-8:]:
            lines.append("- %s" % item.get("text", ""))
    lines += [
        "",
        "---",
        "_The full redacted report is on the clipboard — paste it here to add "
        "the log tail and system details._",
    ]
    body = scrub_known("\n".join(lines))
    if len(body) > 3000:
        body = body[:3000] + "\n…(shortened for the link)"
    base = appinfo.GITHUB_ISSUES_URL.replace("/new/choose", "/new")
    params = urllib.parse.urlencode({
        "title": report["title"],
        "body": body,
        "labels": "feedback" if cat == "feedback" else "bug",
    })
    return {
        "title": report["title"],
        "markdown": report["markdown"],
        "issueUrl": base + "?" + params,
        "category": cat,
        "githubIssuesUrl": appinfo.GITHUB_ISSUES_URL,
    }


# --------------------------------------------------------------------------
# sending via the relay
# --------------------------------------------------------------------------

def _record_error(message: str) -> None:
    try:
        config.save({"diagnostics": {"lastError": scrub(message)[:300]}})
    except Exception:  # noqa: BLE001
        pass


def send_report(category: str = "bug", message: str = "", client=None,
                *, auto: bool = False) -> dict:
    """Build a redacted report and POST it to the relay (one-click)."""
    relay = relay_url()
    if not relay:
        raise DiagnosticsError(
            "One-click sending is not configured in this build yet. "
            "Use Copy report or Open GitHub issues instead.")
    now = time.time()
    if auto:
        diag = config.get("diagnostics", default={}) or {}
        last_auto = float(diag.get("lastAutoSent") or 0.0)
        if now - last_auto < AUTO_INTERVAL_S:
            return {"ok": True, "skipped": True, "message": "Rate-limited"}
    report = build_report(category, message, client=client,
                          reason="automatic report" if auto else "manual report")
    payload = {
        "title": report["title"],
        "body": report["body"],
        "category": report["category"],
        "appVersion": appinfo.APP_VERSION,
        "installId": install_id(),
    }
    try:
        res = requests.post(
            _report_url(relay), json=payload, timeout=RELAY_TIMEOUT_S,
            headers={"User-Agent": "MichaelYotoMaker/%s" % appinfo.APP_VERSION,
                     "Accept": "application/json"})
    except requests.RequestException as exc:
        msg = "Could not reach the report service (%s)." % exc.__class__.__name__
        _record_error(msg)
        raise DiagnosticsError(msg) from exc
    try:
        data = res.json()
    except Exception:  # noqa: BLE001 - a relay should answer JSON, but don't crash
        data = {}
    if not isinstance(data, dict):
        data = {}
    if res.status_code >= 400:
        detail = str(data.get("error") or data.get("message")
                     or ("HTTP %d" % res.status_code))[:300]
        _record_error(detail)
        raise DiagnosticsError("Report service refused it: %s" % detail)
    issue_url = str(data.get("issueUrl") or data.get("issue_url") or "")
    patch = {"lastSent": time.time(), "lastError": ""}
    if auto:
        patch["lastAutoSent"] = time.time()
    try:
        config.save({"diagnostics": patch})
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": True,
        "issueUrl": issue_url,
        "number": data.get("number"),
        "message": ("Report sent — %s" % issue_url) if issue_url else "Report sent",
    }


def auto_send(reason: str, client=None) -> bool:
    """Fire-and-forget automatic report when enabled (rate-limited)."""
    try:
        diag = config.get("diagnostics", default={}) or {}
        if not diag.get("enabled"):
            return False
        if not relay_url():
            return False
        if not _auto_busy.acquire(False):
            return False

        def run():
            try:
                send_report("bug", reason, client=client, auto=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("diagnostics: automatic report failed: %s", exc)
            finally:
                _auto_busy.release()

        threading.Thread(target=run, daemon=True,
                         name="mym-diagnostics").start()
        return True
    except Exception:  # noqa: BLE001
        try:
            _auto_busy.release()
        except RuntimeError:
            pass
        return False


class _ErrorHandler(logging.Handler):
    def emit(self, record):
        try:
            if record.name.startswith("diagnostics"):
                return
            if record.levelno < logging.ERROR:
                return
            auto_send("Server error: " + (record.getMessage() or "?")[:200])
        except Exception:  # noqa: BLE001
            pass


def install_trigger() -> None:
    global _trigger_installed
    if _trigger_installed:
        return
    root = logging.getLogger()
    if any(isinstance(h, _ErrorHandler) for h in root.handlers):
        _trigger_installed = True
        return
    root.addHandler(_ErrorHandler())
    _trigger_installed = True


def setup() -> Path:
    path = setup_logging()
    session_start()
    install_trigger()
    return path


def shutdown() -> None:
    session_end()
