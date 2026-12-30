"""Build Lantern-ready 7z card archives in the Yackorder archive layout.

The archive is a read-only hand-off of media already prepared by MYM. It does
not call Yoto, upload anything, or include any account/token data.

Layout (one root folder inside the archive):

    <Title>/
        audio_files/1 - Chapter One.mp3
        images/cover.png
        images/icon-1.png
        playlist.json
        restoration-map.json
        manifest.json
        card.txt
        tracks.txt

Filenames follow ``<category> - <title>[<cardId>] (<YYYY-MM-DD>).7z`` for the
four categories used by Yackorder/Lantern. ``manifest.json`` records the size
and SHA-256 of every other file; ``restoration-map.json`` maps playlist
chapter/track positions and artwork pointers to those files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


CATEGORIES = ("stories", "activities", "sfx", "music")
DEFAULT_CATEGORY = "stories"
LOCAL_ID_PREFIX = "mym"
_LOCAL_ID_RANDOM = 5
_ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
_CARD_ID_RE = re.compile(r"^[A-Za-z0-9]{5,12}$")
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class LanternExportError(Exception):
    """An exportable archive cannot be built from the current job files."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = int(status)


@dataclass(frozen=True)
class BuiltArchive:
    path: Path
    filename: str
    card_id: str
    category: str
    title: str
    track_count: int
    bytes: int
    sha256: str
    archive_root: str

    def public(self) -> dict:
        return {
            "filename": self.filename,
            "cardId": self.card_id,
            "category": self.category,
            "title": self.title,
            "trackCount": self.track_count,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "archiveRoot": self.archive_root,
        }


def normalize_category(value: str | None) -> str:
    """Validate one of the four archive prefixes, returning a lowercase value."""
    cleaned = str(value if value is not None else DEFAULT_CATEGORY).strip().lower()
    if cleaned not in CATEGORIES:
        raise ValueError(
            "Unknown archive category %r. Use one of: %s."
            % (value, ", ".join(CATEGORIES))
        )
    return cleaned


def normalize_card_id(value: str) -> str:
    """Accept a Yoto five-character id or a local alpha-numeric id (5–12)."""
    cleaned = str(value or "").strip()
    if not _CARD_ID_RE.fullmatch(cleaned):
        raise ValueError(
            "cardId must be 5–12 letters or digits (for example abcde or mymAb3d9)."
        )
    return cleaned


def generate_local_card_id(used: Iterable[str] = ()) -> str:
    """Return a new ``mym`` + five-character id that is absent from *used*."""
    taken = {str(item) for item in used if item}
    for _ in range(10000):
        candidate = LOCAL_ID_PREFIX + "".join(
            secrets.choice(_ID_ALPHABET) for _ in range(_LOCAL_ID_RANDOM)
        )
        if candidate not in taken:
            return candidate
    raise RuntimeError("Could not allocate a unique local Lantern card id.")


def safe_component(value, fallback: str = "Untitled Card", limit: int = 120) -> str:
    """Return one portable archive/path component, clipped to UTF-8 bytes."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "", str(value or ""))
    name = " ".join(name.split()).strip(" .")
    name = name.encode("utf-8")[: int(limit)].decode("utf-8", errors="ignore")
    name = name.rstrip(" .")
    if not name or name.split(".")[0].upper() in _RESERVED_NAMES:
        return fallback
    return name


def card_title(job: dict, card: dict) -> str:
    """Match the title MYM would use when publishing this card."""
    base = " ".join(str(job.get("title") or "Untitled Card").split()) or "Untitled Card"
    cards = job.get("cards") or []
    if len(cards) > 1:
        return f"{base} — Card {int(card.get('index') or 1)} of {len(cards)}"
    return base


def archive_filename(title: str, card_id: str, category: str, day: str) -> str:
    prefix = normalize_category(category)
    return (
        f"{prefix} - {safe_component(title, limit=120)}"
        f"[{normalize_card_id(card_id)}] ({day}).7z"
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _file_fact(path: Path, relative: str) -> dict:
    return {
        "path": relative,
        "bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
    }


def _contained_file(root: Path, relative) -> Path:
    """Resolve a job-relative media reference without allowing path escape."""
    raw = str(relative or "").strip()
    if not raw or "\x00" in raw or "\\" in raw or ":" in raw:
        raise LanternExportError("The card has an invalid media path.", 409)
    candidate = (root / raw).resolve()
    base = root.resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise LanternExportError("The card has an invalid media path.", 409) from exc
    if not candidate.is_file():
        raise LanternExportError(
            f"Card media is missing: {raw}. Finish preparing the card and try again.",
            409,
        )
    return candidate


def _write_png(source: Path, destination: Path, label: str) -> None:
    """Normalise cover/icon pixels into the PNG files used by Yackorder archives."""
    try:
        from PIL import Image

        with Image.open(source) as image:
            image.load()
            converted = image.convert("RGBA")
            converted.save(destination, "PNG")
    except Exception as exc:  # noqa: BLE001 - Pillow raises several decode errors
        raise LanternExportError(f"{label} is not a readable image.", 422) from exc


def _channels_label(value) -> str:
    if value in (1, "1", "mono", "Mono"):
        return "mono"
    if value in (2, "2", "stereo", "Stereo"):
        return "stereo"
    try:
        return "mono" if int(value) == 1 else "stereo"
    except (TypeError, ValueError):
        return "mono"


def _iso_time(value, fallback: str) -> str:
    text = str(value or "").strip()
    return text or fallback


def _positional_key(prefix: str, card_index: int, number: int, total: int) -> str:
    width = max(2, len(str(max(1, int(total)))))
    return f"{prefix}-{int(card_index)}-{int(number):0{width}d}"


def find_card(job: dict, card_index: int) -> dict:
    for card in job.get("cards") or []:
        if int(card.get("index") or 0) == int(card_index):
            return card
    raise LanternExportError(f"That card (index {card_index}) does not exist.", 404)


def build_job_archive(
    job_dir: Path,
    job: dict,
    card_index: int,
    *,
    card_id: str,
    category: str,
    output_dir: Path,
    generated_at: datetime | None = None,
) -> BuiltArchive:
    """Write one verified, canonical Yackorder-layout 7z for a prepared card.

    The caller owns *output_dir*; staging happens in a short temporary child
    there and is removed after the final archive has been written and checked.
    Only the JSON records and converted artwork are written to staging; audio
    is archived directly from the prepared job, so long titles cannot trip
    Windows' 260-character filesystem limit while the archive keeps the full
    Yackorder member names.
    """
    import py7zr

    job_dir = Path(job_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    card_id = normalize_card_id(card_id)
    category = normalize_category(category)
    card = find_card(job, card_index)
    tracks = list(card.get("tracks") or [])
    if not tracks:
        raise LanternExportError("This card has no prepared tracks to export.", 409)

    when = generated_at or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    else:
        when = when.astimezone(timezone.utc)
    day = when.date().isoformat()
    title = card_title(job, card)
    root_folder = safe_component(title, limit=120)
    filename = archive_filename(title, card_id, category, day)
    output_path = output_dir / filename

    created_at = _iso_time(job.get("created"), when.isoformat(timespec="seconds"))
    updated_at = _iso_time(job.get("updated"), created_at)
    width = len(str(len(tracks)))
    chapters: list[dict] = []
    audio_facts: list[dict] = []
    icon_facts: list[tuple[int, dict]] = []
    tracks_text: list[str] = []
    total_duration = 0.0
    total_size = 0
    manifest_files: dict[str, dict] = {}
    archive_sources: dict[str, Path] = {}

    with tempfile.TemporaryDirectory(prefix=".m-", dir=output_dir) as work_tmp:
        work = Path(work_tmp)
        root_marker = work / "root"
        dir_audio = work / "dir-audio"
        dir_images = work / "dir-images"
        images_dir = work / "img"
        meta_dir = work / "meta"
        for directory in (root_marker, dir_audio, dir_images, images_dir, meta_dir):
            directory.mkdir()

        cover_rel = ""
        cover_source = None
        candidates = []
        if job.get("cover"):
            candidates.append(job_dir / str(job["cover"]))
        candidates.append(job_dir / "cover.jpg")
        for candidate in candidates:
            if candidate.is_file():
                cover_source = _contained_file(job_dir, candidate.relative_to(job_dir))
                break
        cover_fact = None
        if cover_source is not None:
            cover_stage = images_dir / "cover.png"
            _write_png(cover_source, cover_stage, "The card cover")
            cover_rel = "images/cover.png"
            cover_fact = _file_fact(cover_stage, cover_rel)
            archive_sources[cover_rel] = cover_stage
            manifest_files[cover_rel] = {
                "sha256": cover_fact["sha256"],
                "bytes": cover_fact["bytes"],
            }

        for number, track in enumerate(tracks, 1):
            label = " ".join(str(track.get("title") or f"Chapter {number}").split())
            track_title = label or f"Chapter {number}"
            prefix = f"{number:0{width}d}"
            source = _contained_file(job_dir / "audio", track.get("file"))
            if source.suffix.lower() != ".mp3":
                raise LanternExportError(
                    f"Track {number} is not a prepared MP3: {source.name}.", 409
                )
            audio_name = (
                safe_component(f"{prefix} - {track_title}", fallback=f"{prefix} - Track", limit=160)
                + ".mp3"
            )
            audio_rel = f"audio_files/{audio_name}"
            archive_sources[audio_rel] = source
            audio_fact = _file_fact(source, audio_rel)
            audio_facts.append(audio_fact)
            manifest_files[audio_rel] = {
                "sha256": audio_fact["sha256"],
                "bytes": audio_fact["bytes"],
            }

            size = audio_fact["bytes"]
            duration = float(track.get("duration") or 0.0)
            duration_int = int(round(duration))
            total_duration += duration
            total_size += size
            channels = _channels_label(track.get("channels"))

            icon_rel = ""
            icon_fact = None
            if track.get("icon"):
                icon_source = _contained_file(job_dir, track.get("icon"))
                icon_name = f"icon-{prefix}.png"
                icon_destination = images_dir / icon_name
                _write_png(icon_source, icon_destination, f"The icon for chapter {number}")
                icon_rel = f"images/{icon_name}"
                icon_fact = _file_fact(icon_destination, icon_rel)
                archive_sources[icon_rel] = icon_destination
                manifest_files[icon_rel] = {
                    "sha256": icon_fact["sha256"],
                    "bytes": icon_fact["bytes"],
                }

            chapter_key = _positional_key("ch", int(card.get("index") or 1), number, len(tracks))
            track_key = _positional_key("tr", int(card.get("index") or 1), number, len(tracks))
            display = {"icon16x16": icon_rel} if icon_rel else None
            chapter = {
                "key": chapter_key,
                "title": track_title,
                "overlayLabel": str(number),
                "duration": duration_int,
                "fileSize": size,
                "hasStreams": False,
                "tracks": [
                    {
                        "key": track_key,
                        "title": track_title,
                        "format": "mp3",
                        "type": "audio",
                        "duration": duration_int,
                        "fileSize": size,
                        "channels": channels,
                        "overlayLabel": str(number),
                        "events": {},
                        **({"display": display} if display else {}),
                    }
                ],
            }
            if display:
                chapter["display"] = display
            chapters.append(chapter)
            if icon_fact is not None and icon_rel:
                icon_facts.append((number - 1, icon_fact))

            lines = [
                f"TrackNumber:: {prefix}",
                f"Title:: {track_title}",
                f"Duration:: {duration_int}",
                f"FileSize:: {size}",
                f"Channels:: {channels}",
                "Type:: audio",
            ]
            tracks_text.append("\n".join(lines))

        author = " ".join(str(job.get("author") or "").split())
        description = str(job.get("description") or "").strip()
        metadata: dict = {
            "category": category,
            "media": {
                "duration": int(round(total_duration)),
                "fileSize": total_size,
            },
            "languages": ["en"],
        }
        if author:
            metadata["author"] = author
            metadata["authors"] = [author]
        if description:
            metadata["description"] = description
        if cover_rel:
            metadata["cover"] = {"imageL": cover_rel}

        content: dict = {
            "version": "1",
            "activity": "yoto_Player",
            "availability": "",
            "playbackType": "linear",
            "config": {"resumeTimeout": 2592000},
            "chapters": chapters,
        }
        if cover_rel:
            content["cover"] = {"imageL": cover_rel}

        playlist = {
            "cardId": card_id,
            "title": title,
            "createdAt": created_at,
            "updatedAt": updated_at,
            "metadata": metadata,
            "content": content,
        }
        playlist_path = meta_dir / "playlist.json"
        playlist_path.write_text(
            json.dumps(playlist, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        archive_sources["playlist.json"] = playlist_path
        manifest_files["playlist.json"] = {
            "sha256": _sha256_file(playlist_path),
            "bytes": playlist_path.stat().st_size,
        }

        header = [
            f"Title:: {title}",
            f"Author:: {author or 'Unknown'}",
            f"Description:: {' '.join(description.split())}",
            f"Category:: {category}",
            "Languages:: ['en']",
            "Version:: 1",
            f"CreatedAt:: {created_at}",
            f"UpdatedAt:: {updated_at}",
            f"CardID:: {card_id}",
        ]
        card_text_path = meta_dir / "card.txt"
        card_text_path.write_text("\n".join(header) + "\n", encoding="utf-8")
        archive_sources["card.txt"] = card_text_path
        manifest_files["card.txt"] = {
            "sha256": _sha256_file(card_text_path),
            "bytes": card_text_path.stat().st_size,
        }
        tracks_text_path = meta_dir / "tracks.txt"
        tracks_text_path.write_text("\n\n".join(tracks_text) + "\n", encoding="utf-8")
        archive_sources["tracks.txt"] = tracks_text_path
        manifest_files["tracks.txt"] = {
            "sha256": _sha256_file(tracks_text_path),
            "bytes": tracks_text_path.stat().st_size,
        }

        mapping: dict = {
            "schemaVersion": 1,
            "playlist": "playlist.json",
            "audio": [],
            "visuals": [],
        }
        for position, (chapter, audio_fact) in enumerate(zip(chapters, audio_facts)):
            mapping["audio"].append(
                {
                    "chapterIndex": position,
                    "trackIndex": 0,
                    "chapterKey": chapter["key"],
                    "trackKey": chapter["tracks"][0]["key"],
                    "status": "verified",
                    **audio_fact,
                }
            )
        if cover_rel and cover_fact is not None:
            for pointer in ("/metadata/cover/imageL", "/content/cover/imageL"):
                mapping["visuals"].append(
                    {
                        "pointer": pointer,
                        "status": "verified",
                        "mimeType": "image/png",
                        **cover_fact,
                    }
                )
        for position, icon_fact in icon_facts:
            mapping["visuals"].append(
                {
                    "pointer": f"/content/chapters/{position}/display/icon16x16",
                    "status": "verified",
                    "mimeType": "image/png",
                    **icon_fact,
                }
            )
            mapping["visuals"].append(
                {
                    "pointer": f"/content/chapters/{position}/tracks/0/display/icon16x16",
                    "status": "verified",
                    "mimeType": "image/png",
                    **icon_fact,
                }
            )
        map_path = meta_dir / "restoration-map.json"
        map_path.write_text(
            json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        archive_sources["restoration-map.json"] = map_path
        manifest_files["restoration-map.json"] = {
            "sha256": _sha256_file(map_path),
            "bytes": map_path.stat().st_size,
        }

        manifest = {
            "version": 1,
            "cardId": card_id,
            "files": {name: manifest_files[name] for name in sorted(manifest_files)},
        }
        manifest_path = meta_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        archive_sources["manifest.json"] = manifest_path

        archive_tmp = work / "archive.7z"
        with py7zr.SevenZipFile(archive_tmp, "w") as archive:
            archive.write(root_marker, root_folder)
            archive.write(dir_audio, f"{root_folder}/audio_files")
            archive.write(dir_images, f"{root_folder}/images")
            for relative in sorted(archive_sources):
                archive.write(archive_sources[relative], f"{root_folder}/{relative}")

        expected_members = {
            root_folder,
            f"{root_folder}/audio_files",
            f"{root_folder}/images",
            *[f"{root_folder}/{relative}" for relative in archive_sources],
        }
        with py7zr.SevenZipFile(archive_tmp, "r") as archive:
            if set(archive.getnames()) != expected_members or archive.testzip() is not None:
                raise LanternExportError("The generated 7z did not pass integrity verification.", 500)

        os.replace(archive_tmp, output_path)

    return BuiltArchive(
        path=output_path,
        filename=filename,
        card_id=card_id,
        category=category,
        title=title,
        track_count=len(tracks),
        bytes=output_path.stat().st_size,
        sha256=_sha256_file(output_path),
        archive_root=root_folder,
    )
