"""App identity and shared per-user paths."""

from __future__ import annotations

import os
import urllib.parse
from pathlib import Path

APP_NAME = "Michael Yoto Maker"
SHORT_NAME = "MYM"
APP_VERSION = "1.2.0"
GITHUB_REPO = "michaeljdraper22-sketch/michael-yoto-maker"
GITHUB_ISSUES_URL = f"https://github.com/{GITHUB_REPO}/issues/new/choose"
# Set this to the deployed Cloudflare Worker base URL (no trailing slash)
# once relay/ is deployed; YOTO_REPORT_URL or the Settings field overrides it.
DEFAULT_REPORT_RELAY_URL = ""


def data_dir() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".yoto-maker"


def logs_dir() -> Path:
    return data_dir() / "logs"


def normalize_relay_url(value) -> str:
    """Return a safe relay base URL, or '' when it is empty/invalid."""
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme == "https" and parsed.hostname:
        return raw
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return raw
    return ""


def library_profile_dir() -> Path:
    """Dedicated browser profile for the Hoopla sign-in window.

    YOTO_PROFILE_DIR lets a user keep an existing profile in a custom location.
    """
    override = str(os.environ.get("YOTO_PROFILE_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / APP_NAME / "library-profile"


def library_profile_status() -> dict:
    """Best-effort check for a saved Hoopla browser session."""
    path = library_profile_dir()
    profile_dir = path / "Default"
    cookies = profile_dir / "Network" / "Cookies"
    return {
        "profileDir": str(path),
        "profileSaved": profile_dir.is_dir(),
        "hasCookies": cookies.is_file(),
        "configured": profile_dir.is_dir() and cookies.is_file(),
    }
