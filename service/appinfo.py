"""App identity and shared per-user paths."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "Michael Yoto Maker"
SHORT_NAME = "MYM"


def data_dir() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".yoto-maker"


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
