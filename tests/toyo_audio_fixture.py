"""Generate original synthetic MP3 fixtures for the TOYO Maker browser proof.

No third-party recordings or artwork are used. ffmpeg/libmp3lame is a
test-side fixture generator only; the member-facing proof runs in Chrome
without ffmpeg.

Usage (from the repo root):
  python tests/toyo_audio_fixture.py sample   # small files under web/maker/sample
  python tests/toyo_audio_fixture.py small    # 10-minute + high-crest fixtures
  python tests/toyo_audio_fixture.py full     # adds 1h, 65min, 8h chaptered book
  python tests/toyo_audio_fixture.py all
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORK = ROOT / "runtime" / "toyo-proof"
SAMPLE_DIR = ROOT / "web" / "maker" / "sample"


def tone(path: Path, *, frequency: float, amplitude: float, seconds: float,
         sample_rate: int = 48000, bitrate: str = "128k", title: str = "") -> Path:
    """One continuous original sine surrogate, encoded stereo 48 kHz MP3."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size > 1000:
        return path
    cmd = [
        shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={seconds}",
        # ffmpeg lavfi sine defaults to 0.125 peak amplitude; scale so
        # `amplitude` is the actual peak of the generated programme.
        "-af", f"volume={amplitude / 0.125}", "-ac", "2", "-ar", str(sample_rate),
        "-c:a", "libmp3lame", "-b:a", bitrate, "-id3v2_version", "3",
    ]
    if title:
        cmd += ["-metadata", f"title={title}"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True)
    return path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(2 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def describe(path: Path, **extra) -> dict:
    return {"file": str(path), "name": path.name, "bytes": path.stat().st_size,
            "sha256": sha256(path), **extra}


def make_sample(out_dir: Path = SAMPLE_DIR) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("01 - The Lantern Wakes.mp3", 261.63, 0.090, 8.0, "The Lantern Wakes"),
        ("02 - The Map in the Attic.mp3", 329.63, 0.135, 7.0, "The Map in the Attic"),
    ]
    items = []
    for name, freq, amp, seconds, title in specs:
        p = out_dir / name
        if p.exists():
            p.unlink()
        tone(p, frequency=freq, amplitude=amp, seconds=seconds, title=title)
        items.append({"name": name, "frequencyHz": freq, "amplitude": amp, "seconds": seconds,
                      "bytes": p.stat().st_size, "sha256": sha256(p)})
    manifest = {"notice": "Original synthetic two-chapter demo. Not a real book or narration; tones are generated locally by tests/toyo_audio_fixture.py.", "items": items}
    (out_dir / "sample-report.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def make_small(work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    ten = work / "ten-minute-48k-stereo.mp3"
    tone(ten, frequency=293.66, amplitude=0.115, seconds=600.0, title="Ten minute synthetic programme")
    crest = work / "high-crest-32s.mp3"
    if not crest.exists():
        # A quiet carrier with sparse loud bursts: engages the look-ahead limiter.
        import math
        import struct
        import wave
        wav = work / "high-crest-32s.wav"
        sr = 48000
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
            buf = bytearray()
            for i in range(sr * 32):
                v = 0.03 * math.sin(2 * math.pi * 220 * i / sr)
                if i % (sr * 15) < int(sr * 0.1):
                    v += 0.95 * math.sin(2 * math.pi * 880 * i / sr)
                v = max(-1.0, min(1.0, v))
                s = int(v * 32767)
                buf += struct.pack("<hh", s, s)
            w.writeframes(buf)
        subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "128k", str(crest)], check=True)
        wav.unlink()
    return {
        "ten-minute": describe(ten, seconds=600, frequencyHz=293.66, amplitude=0.115, sampleRate=48000, channels=2),
        "high-crest": describe(crest, seconds=32, kind="quiet carrier plus sparse loud bursts; limiter engagement", sampleRate=48000, channels=2),
    }


def make_long(work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    # Frequencies are unique per chapter so order can be checked from the audio itself.
    book_specs = [
        (220.0, 0.035, "A Quiet Beginning"), (277.18, 0.075, "The Brass Compass"),
        (329.63, 0.13, "Letters in Blue Ink"), (392.0, 0.21, "Across the Orchard"),
        (440.0, 0.32, "The Clockmaker’s Secret"), (523.25, 0.055, "Seven Silver Bells"),
        (659.25, 0.105, "The Long Way Home"), (783.99, 0.18, "Morning at the Harbour"),
    ]
    jobs = []
    one = work / "one-hour-48k-stereo.mp3"
    jobs.append((one, {"frequency": 349.23, "amplitude": 0.1, "seconds": 3600.0, "title": "One hour synthetic recording"}))
    unmarked = work / "unmarked-65min-48k-stereo.mp3"
    jobs.append((unmarked, {"frequency": 440.0, "amplitude": 0.14, "seconds": 3900.0, "title": "Unmarked long synthetic recording"}))
    book = []
    for i, (freq, amp, title) in enumerate(book_specs, start=1):
        path = work / "eight-hour-book" / f"{i:02d} - {title}.mp3"
        jobs.append((path, {"frequency": freq, "amplitude": amp, "seconds": 3600.0, "title": title}))
        book.append((path, freq, amp, title))
    # ffmpeg lavfi generation is fast but CPU-bound; four at once keeps disk warm.
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda j: tone(j[0], frequency=j[1]["frequency"], amplitude=j[1]["amplitude"], seconds=j[1]["seconds"], title=j[1]["title"]), jobs))
    result = {
        "one-hour": describe(one, seconds=3600, frequencyHz=349.23, amplitude=0.1, sampleRate=48000, channels=2),
        "unmarked-65min": describe(unmarked, seconds=3900, frequencyHz=440.0, amplitude=0.14, sampleRate=48000, channels=2),
        "eight-hour-book": [
            describe(p, seconds=3600, frequencyHz=freq, amplitude=amp, title=title, sampleRate=48000, channels=2)
            for p, freq, amp, title in book
        ],
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sample", "small", "long", "full", "all"])
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORK)
    args = parser.parse_args()
    work = args.workdir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    manifest = {}
    if args.mode in ("sample", "all"):
        manifest["sample"] = make_sample()
        print("sample:", [f"{i['name']} ({i['bytes']} bytes)" for i in manifest["sample"]["items"]])
    if args.mode in ("small", "long", "full", "all"):
        manifest.update(make_small(work)); print("small fixtures ready")
    if args.mode in ("long", "full", "all"):
        manifest.update(make_long(work)); print("long fixtures ready")
    if args.mode != "sample":
        (work / "fixture-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"manifest: {work / 'fixture-manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
