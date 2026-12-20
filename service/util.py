"""Small shared helpers: durations, sizes, slugs, polite HTTP."""

from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from . import config

USER_AGENT_FALLBACK = "MichaelYotoMaker/0.1 (local audiobook pipeline)"


def user_agent() -> str:
    email = config.get("archive", "contactEmail", default="") or ""
    if email:
        return f"MichaelYotoMaker/0.1 ({email})"
    return USER_AGENT_FALLBACK


# --------------------------------------------------------------------------
# durations
# --------------------------------------------------------------------------

def parse_duration(value) -> float:
    """Seconds from archive.org / LibriVox duration fields.

    archive.org is inconsistent: the same field is either "226.98" (seconds)
    or "27:11" / "1:02:33" (clock). Returns 0.0 when it cannot tell.
    """
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value) if value == value and value != float("inf") else 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    # "1:02:33.12" / "27:11" / "0:05"
    if ":" in text:
        total = 0.0
        try:
            for part in text.split(":"):
                total = total * 60 + float(part or 0)
        except ValueError:
            return 0.0
        return total
    try:
        return float(text)
    except ValueError:
        return 0.0


def fmt_duration(seconds) -> str:
    seconds = int(round(max(0.0, float(seconds or 0))))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


# --------------------------------------------------------------------------
# names
# --------------------------------------------------------------------------

def slugify(text: str, limit: int = 70) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w\s.-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text).strip("-.")
    text = re.sub(r"-{2,}", "-", text)
    return (text[:limit].strip("-.") or "untitled").lower()


def safe_filename(name: str, limit: int = 120) -> str:
    """Windows-safe file name that keeps spaces and case for readability."""
    name = str(name or "")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:limit] or "untitled"


def human_size(num_bytes) -> str:
    size = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class HTTPError(Exception):
    def __init__(self, status, url, body=""):
        self.status = status
        self.url = url
        self.body = body
        super().__init__(f"HTTP {status} for {url}")


def fetch_json(url: str, *, timeout: float = 30, retries: int = 3, headers=None) -> dict:
    """GET JSON with polite backoff on 429/503 and a descriptive UA."""
    last_error = None
    for attempt in range(retries):
        req = urllib.request.Request(
            url, headers={"User-Agent": user_agent(), "Accept": "application/json", **(headers or {})}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            if exc.code in (429, 503) and attempt < retries - 1:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = 2.0 * (attempt + 1)
                time.sleep(min(delay, 30.0))
                last_error = exc
                continue
            # Cloudflare answers 520-522 when the origin is briefly unreachable;
            # one more try usually clears it (this is the LibriVox "HTTP 522"
            # that used to reach the search panel as a red error).
            if 500 <= exc.code < 600 and attempt < retries - 1:
                time.sleep(1.5)
                last_error = exc
                continue
            raise HTTPError(exc.code, url, body) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    if last_error:
        raise last_error
    raise RuntimeError("unreachable")


def fetch_text(url: str, *, timeout: float = 30, retries: int = 2) -> str:
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent()})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise HTTPError(exc.code, url)
    raise RuntimeError("unreachable")


def build_query(params) -> str:
    """Encode params, keeping repeated keys (fl[], sort[]) as repeated keys.

    Passing a dict with list values straight to urlencode produces the literal
    string "['title']" and archive.org silently returns documents with no
    fields, so every caller must go through this.
    """
    if isinstance(params, dict):
        params = list(params.items())
    return urllib.parse.urlencode(params, doseq=True)
