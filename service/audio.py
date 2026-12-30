"""Audio preparation: probe, normalise, split, tag, cover art.

Yoto's limits, which drive everything here:

    per track  <= 100 MB and <= 60 min
    per card   <= 100 tracks and <= 500 MB
    formats    MP3, AAC/M4A (no WAV/FLAC/OGG)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

MB = 1024 * 1024
TRACK_MAX_BYTES = 100 * MB
TRACK_MAX_SECONDS = 60 * 60
CARD_MAX_BYTES = 500 * MB
CARD_MAX_TRACKS = 100

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FFmpegMissing(RuntimeError):
    pass


def ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise FFmpegMissing(
            "ffmpeg was not found on PATH. Install it (winget install Gyan.FFmpeg) "
            "and restart the app."
        )
    return path


def ffprobe() -> str:
    path = shutil.which("ffprobe")
    if not path:
        raise FFmpegMissing("ffprobe was not found on PATH.")
    return path


# --------------------------------------------------------------------------
# probing
# --------------------------------------------------------------------------

def probe(path: str | Path) -> dict:
    """Duration, channels, codec and size for one media file."""
    path = Path(path)
    result = {
        "duration": 0.0,
        "channels": 0,
        "codec": "",
        "bitrate": 0,
        "sampleRate": 0,
        "size": path.stat().st_size if path.exists() else 0,
    }
    cmd = [
        ffprobe(), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_CREATE_NO_WINDOW)
        data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except Exception:
        return result
    fmt = data.get("format") or {}
    if fmt.get("duration"):
        try:
            result["duration"] = float(fmt["duration"])
        except ValueError:
            pass
    if fmt.get("bit_rate"):
        try:
            result["bitrate"] = int(fmt["bit_rate"])
        except ValueError:
            pass
    for stream in data.get("streams") or []:
        if stream.get("codec_type") == "audio":
            result["codec"] = str(stream.get("codec_name") or "")
            try:
                result["channels"] = int(stream.get("channels") or 0)
                result["sampleRate"] = int(stream.get("sample_rate") or 0)
            except (TypeError, ValueError):
                pass
            break
    return result


def max_volume(path: str | Path, timeout: float = 120) -> float:
    """Peak sample level in dBFS (e.g. -76.3); 0.0 when it cannot be measured.

    Yoto's transcoder never finishes truly silent clips (a wordless page in a
    Read-to-Me book). Prepare uses this to spot them before upload.
    """
    cmd = [
        ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
        "-af", "volumedetect", "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout,
                              creationflags=_CREATE_NO_WINDOW)
    except Exception:
        return 0.0
    text = proc.stderr.decode("utf-8", "replace")
    match = re.search(r"max_volume:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB", text)
    if not match:
        return 0.0
    value = match.group(1)
    if "inf" in value:
        return -999.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def write_quiet_placeholder(
    path: str | Path,
    *,
    duration: float = 6.0,
    bitrate: str = "128k",
    amplitude: float = 0.01,
) -> Path:
    """Write a faint pink-noise placeholder for a silent page.

    The clip keeps its page slot and icon, but has enough signal for Yoto's
    transcoder to finish. At 1% amplitude it is a very quiet hiss, well below
    normal narration.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i",
        f"anoisesrc=color=pink:amplitude={float(amplitude):.4f}:duration={float(duration):.3f}",
        "-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", bitrate,
        "-id3v2_version", "3", "-write_id3v1", "1", str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120,
                   creationflags=_CREATE_NO_WINDOW)
    return path


def decoded_duration(path: str | Path, timeout: float = 1800) -> float:
    """Duration measured by decoding, for files with no duration metadata.

    A browser MediaRecorder writes WebM without a Duration element, so ffprobe
    honestly reports N/A for a perfectly good capture. Decoding to the null
    muxer is cheap (hundreds of times realtime) and prints the final clock.
    """
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout,
                              creationflags=_CREATE_NO_WINDOW)
    except Exception:
        return 0.0
    stamps = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)",
                        proc.stderr.decode("utf-8", "replace"))
    if not stamps:
        return 0.0
    hours, minutes, seconds = stamps[-1]
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def probe_chapters(path: str | Path) -> list[dict]:
    """Embedded chapter markers (M4B audiobooks have them)."""
    cmd = [ffprobe(), "-v", "error", "-print_format", "json", "-show_chapters", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=_CREATE_NO_WINDOW)
        data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except Exception:
        return []
    chapters = []
    for entry in data.get("chapters") or []:
        try:
            start = float(entry.get("start_time") or 0)
            end = float(entry.get("end_time") or 0)
        except ValueError:
            continue
        chapters.append(
            {
                "title": (entry.get("tags") or {}).get("title") or f"Chapter {len(chapters) + 1}",
                "start": start,
                "end": end,
                "duration": max(0.0, end - start),
            }
        )
    return chapters


# --------------------------------------------------------------------------
# conversion
# --------------------------------------------------------------------------

class ProgressRunner:
    """Runs ffmpeg and turns `-progress pipe:1` into byte/duration progress."""

    def __init__(self, duration_hint: float = 0.0):
        self.duration_hint = duration_hint or 0.0

    def run(self, cmd: list[str], on_progress=None, should_stop=None) -> float:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        last_seconds = 0.0
        try:
            for raw in proc.stdout:
                if should_stop and should_stop():
                    proc.terminate()
                    break
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                    value = line.split("=", 1)[1]
                    try:
                        last_seconds = int(value) / 1_000_000.0
                    except ValueError:
                        continue
                    if on_progress and self.duration_hint:
                        on_progress(min(1.0, last_seconds / self.duration_hint), last_seconds)
                elif line.startswith("out_time="):
                    match = re.match(r"out_time=(\d+):(\d+):(\d+(?:\.\d+)?)", line)
                    if match:
                        hours, minutes, secs = match.groups()
                        last_seconds = int(hours) * 3600 + int(minutes) * 60 + float(secs)
                        if on_progress and self.duration_hint:
                            on_progress(min(1.0, last_seconds / self.duration_hint), last_seconds)
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
            proc.wait()
        if proc.returncode not in (0, None) and not (should_stop and should_stop()):
            raise RuntimeError(f"ffmpeg exited with code {proc.returncode}")
        return last_seconds


def to_mp3(
    src: str | Path,
    dst: str | Path,
    *,
    bitrate: str = "128k",
    loudnorm: bool = True,
    target_lufs: float = -16.0,
    mono: bool = True,
    start: float | None = None,
    duration: float | None = None,
    on_progress=None,
    should_stop=None,
) -> Path:
    """Re-encode any input to a Yoto-friendly MP3.

    `start`/`duration` cut a window out of the source, which is how an
    over-long chapter gets split at a time boundary without a second decode.
    """
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
    if start is not None:
        # -ss before -i is a seek in the container: fast and accurate enough
        # for spoken word.
        cmd += ["-ss", f"{float(start):.3f}"]
    cmd += ["-i", str(src), "-vn", "-map_metadata", "-1"]
    if duration is not None:
        cmd += ["-t", f"{float(duration):.3f}"]
    cmd += ["-ar", "44100"]
    if mono:
        cmd += ["-ac", "1"]
    cmd += ["-c:a", "libmp3lame", "-b:a", bitrate]
    if loudnorm:
        cmd += ["-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"]
    cmd += ["-id3v2_version", "3", "-write_id3v1", "1", "-progress", "pipe:1", "-nostats", str(dst)]

    hint = duration
    if hint is None:
        hint = probe(src)["duration"]

    def loudnorm_through_pcm() -> None:
        """Normalise a constant-format PCM copy instead of the raw source.

        FFmpeg's loudnorm filter keeps a ~3 s look-ahead buffer. When the
        decoded stream changes sample rate or channel count part-way through
        a file, the filter reconfigures and silently drops that buffer plus
        the whole differently-formatted stretch: no error, exit code 0, just
        a shorter file with sentences cut off mid-word.

        Epic Read-to-Me tracks are assembled as one MP3 by stream-copying
        per-page clips, and those clips mix 48 kHz stereo with 44.1 kHz mono.
        Decoding to a single-format WAV first means loudnorm never sees a
        format change.  (A plain `volume` filter does not have this bug, so
        the static-gain fallback below is already safe.)
        """
        wav = dst.with_name(dst.stem + ".loudnorm.wav")
        wav.unlink(missing_ok=True)
        decode = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
        if start is not None:
            decode += ["-ss", f"{float(start):.3f}"]
        decode += ["-i", str(src), "-vn", "-map_metadata", "-1"]
        if duration is not None:
            decode += ["-t", f"{float(duration):.3f}"]
        decode += ["-ar", "44100"]
        if mono:
            decode += ["-ac", "1"]
        decode += ["-c:a", "pcm_s16le", "-progress", "pipe:1", "-nostats", str(wav)]

        def decode_progress(fraction, seconds):
            if on_progress:
                on_progress(fraction * 0.25, seconds * 0.25)

        try:
            ProgressRunner(hint).run(decode, on_progress=decode_progress)
            wav_hint = probe(wav)["duration"] or hint

            def encode_progress(fraction, seconds):
                if on_progress:
                    on_progress(0.25 + fraction * 0.75,
                                wav_hint * 0.25 + seconds * 0.75)

            encode = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
                      "-i", str(wav), "-vn", "-map_metadata", "-1",
                      "-ar", "44100"]
            if mono:
                encode += ["-ac", "1"]
            encode += ["-c:a", "libmp3lame", "-b:a", bitrate,
                       "-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11",
                       "-id3v2_version", "3", "-write_id3v1", "1",
                       "-progress", "pipe:1", "-nostats", str(dst)]
            ProgressRunner(wav_hint).run(encode, on_progress=encode_progress,
                                         should_stop=should_stop)
            if wav_hint and not (should_stop and should_stop()):
                produced = probe(dst)["duration"]
                if produced < wav_hint - max(1.0, wav_hint * 0.01):
                    raise RuntimeError(
                        "loudnorm output is shorter than its input")
        finally:
            wav.unlink(missing_ok=True)

    try:
        if loudnorm:
            loudnorm_through_pcm()
        else:
            ProgressRunner(hint).run(cmd, on_progress=on_progress,
                                     should_stop=should_stop)
    except RuntimeError:
        if not loudnorm or (should_stop and should_stop()):
            raise
        # Single-pass loudnorm crashes ffmpeg (0xC0000409 / LAME assert) on
        # files whose sample rate changes mid-stream or whose measurement
        # comes out -inf (silent page padding). Fall back to a static gain
        # that lands the mean where loudnorm puts it (~1.5 dB under target).
        desired = target_lufs - 1.5
        mean_db = _mean_volume_db(src)
        if mean_db is None or mean_db < -80:
            raise
        gain = max(-12.0, min(12.0, desired - mean_db))
        ProgressRunner(hint).run(_with_volume_filter(cmd, gain),
                                 on_progress=on_progress,
                                 should_stop=should_stop)
        # A mixed-rate source makes the volumedetect mean approximate: check
        # the produced file and trim the gain once if it landed far off.
        out_db = _mean_volume_db(dst)
        if out_db is not None and abs(out_db - desired) > 1.5:
            gain = max(-12.0, min(12.0, gain + (desired - out_db)))
            ProgressRunner(hint).run(_with_volume_filter(cmd, gain),
                                     on_progress=on_progress,
                                     should_stop=should_stop)
    return dst


def _with_volume_filter(cmd: list[str], gain_db: float) -> list[str]:
    """Copy of an ffmpeg arg list with the loudnorm filter replaced by volume."""
    out = []
    skip_next = False
    for part in cmd:
        if skip_next:
            skip_next = False
            continue
        if part == "-af":
            out += ["-af", f"volume={gain_db:.1f}dB"]
            skip_next = True
            continue
        out.append(part)
    return out


def _mean_volume_db(src: str | Path) -> float | None:
    """Mean level of a file from ffmpeg's volumedetect (fast; no decode to disk)."""
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", str(src),
           "-af", "volumedetect", "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=900,
                              creationflags=_CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return None
    text = proc.stderr.decode("utf-8", "replace")
    matches = re.findall(r"mean_volume:\s*(-?[\d.]+)\s*dB", text)
    if not matches:
        return None
    # volumedetect restarts its summary when the audio format changes; the
    # first block is the programme, any later block is trailing silence.
    return float(matches[0])


def extract_cover_art(src: str | Path, dst: str | Path) -> bool:
    """Pull embedded cover art out of an audio file, if it has any."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src), "-an", "-vcodec", "copy", str(dst),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_CREATE_NO_WINDOW)
        return proc.returncode == 0 and dst.exists() and dst.stat().st_size > 2000
    except Exception:
        return False


# --------------------------------------------------------------------------
# tagging
# --------------------------------------------------------------------------

def write_tags(
    path: str | Path,
    *,
    title: str,
    album: str,
    artist: str = "",
    album_artist: str = "",
    track: int = 1,
    total: int = 1,
    comment: str = "",
    cover_path: str | Path | None = None,
) -> None:
    from mutagen.id3 import APIC, COMM, TALB, TIT2, TPE1, TPE2, TPOS, TRCK
    from mutagen.mp3 import MP3

    audio = MP3(str(path))
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    for frame in ("TIT2", "TALB", "TPE1", "TPE2", "TRCK", "TPOS", "COMM"):
        tags.delall(frame)
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TALB(encoding=3, text=album))
    if artist:
        tags.add(TPE1(encoding=3, text=artist))
        tags.add(TPE2(encoding=3, text=album_artist or artist))
    tags.add(TRCK(encoding=3, text=f"{track}/{total}"))
    tags.add(TPOS(encoding=3, text="1/1"))
    if comment:
        tags.add(COMM(encoding=3, lang="eng", desc="", text=comment))
    if cover_path and Path(cover_path).exists():
        mime = "image/png" if str(cover_path).lower().endswith(".png") else "image/jpeg"
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=Path(cover_path).read_bytes()))
    audio.save(v2_version=3)


# --------------------------------------------------------------------------
# card planning
# --------------------------------------------------------------------------

def split_long_chapters(chapters: list[dict], max_seconds: float = TRACK_MAX_SECONDS) -> list[dict]:
    """Break any chapter longer than the per-track limit into equal parts."""
    out = []
    for chapter in chapters:
        duration = float(chapter.get("duration") or 0)
        if duration <= max_seconds * 0.98:
            out.append(dict(chapter))
            continue
        parts = int(duration // max_seconds) + 1
        part_length = duration / parts
        for index in range(parts):
            piece = dict(chapter)
            piece["title"] = f"{chapter.get('title', 'Chapter')} (part {index + 1})"
            piece["duration"] = part_length
            piece["start"] = float(chapter.get("start") or 0) + index * part_length
            piece["splitFrom"] = chapter.get("title", "")
            out.append(piece)
    return out


def plan_cards(tracks: list[dict], *, max_tracks=CARD_MAX_TRACKS, max_bytes=CARD_MAX_BYTES) -> list[dict]:
    """Pack prepared tracks into cards at chapter boundaries.

    Each track needs `duration` and `size` (bytes). Returns a list of
    `{index, tracks:[...], duration, size}`.
    """
    cards: list[dict] = []
    current = {"index": 1, "tracks": [], "duration": 0.0, "size": 0}
    for track in tracks:
        size = int(track.get("size") or 0)
        duration = float(track.get("duration") or 0)
        would_overflow = (
            len(current["tracks"]) >= max_tracks
            or current["size"] + size > max_bytes
        )
        if would_overflow and current["tracks"]:
            cards.append(current)
            current = {"index": len(cards) + 1, "tracks": [], "duration": 0.0, "size": 0}
        current["tracks"].append(track)
        current["duration"] += duration
        current["size"] += size
    if current["tracks"]:
        cards.append(current)
    return cards


def fits_single_card(tracks: list[dict]) -> bool:
    return len(plan_cards(tracks)) <= 1


def estimate_mp3_bytes(duration_seconds: float, bitrate: str = "128k") -> int:
    try:
        kbps = int(str(bitrate).lower().replace("k", "").replace("bps", ""))
    except ValueError:
        kbps = 128
    return int(duration_seconds * kbps * 1000 / 8 * 1.02)
