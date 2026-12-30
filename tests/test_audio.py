"""Offline suite for service/audio.py — mixed-format sources and loudnorm.

Regression for Epic Read-to-Me tracks: their per-page MP3 clips mix 48 kHz
stereo with 44.1 kHz mono, and FFmpeg's loudnorm filter silently dropped its
look-ahead buffer plus each differently-formatted stretch.  The source below
is synthesised with local ffmpeg, so the test needs no network or fixtures.

Run:  python tests\\test_audio.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import audio


def _run(args, **kwargs):
    return subprocess.run(
        [audio.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"] + args,
        check=True, capture_output=True, **kwargs,
    )


def _tone(path, frequency, seconds, rate, channels):
    _run(["-f", "lavfi", "-i",
          "sine=frequency=%s:duration=%s" % (frequency, seconds),
          "-ar", str(rate), "-ac", str(channels),
          "-c:a", "libmp3lame", "-b:a", "128k", str(path)])


def _made_mixed_rate_sample(folder):
    """18 s, in three clips whose rate/channel count change mid-stream."""
    a = folder / "a.mp3"
    b = folder / "b.mp3"
    c = folder / "c.mp3"
    _tone(a, 440, 8, 48000, 2)
    _tone(b, 660, 2.5, 44100, 1)
    _tone(c, 440, 8, 48000, 2)
    listing = folder / "list.txt"
    listing.write_text(
        "file '%s'\nfile '%s'\nfile '%s'\n" % (a, b, c), encoding="utf-8")
    joined = folder / "joined.mp3"
    _run(["-f", "concat", "-safe", "0", "-i", str(listing),
          "-vn", "-c:a", "copy", str(joined)])
    return joined


def test_loudnorm_keeps_audio_when_rate_and_channels_change():
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        source = _made_mixed_rate_sample(folder)
        source_duration = audio.probe(source)["duration"]
        assert 17.0 < source_duration < 20.0, source_duration

        out = folder / "out.mp3"
        audio.to_mp3(source, out, bitrate="128k", loudnorm=True,
                     target_lufs=-16.0)

        out_duration = audio.probe(out)["duration"]
        # Before the fix loudnorm returned only ~13.1 s of this 18.4 s file.
        assert abs(out_duration - source_duration) < 1.0, (
            out_duration, source_duration)
        # The PCM intermediate must be cleaned up.
        assert not list(folder.glob("*.loudnorm.wav"))
        # Still a Yoto-friendly mono 44.1 kHz MP3.
        assert audio.probe(out)["sampleRate"] == 44100
        assert audio.probe(out)["channels"] == 1


def test_loudnorm_with_start_and_duration_cuts_the_same_window():
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        source = folder / "tone.mp3"
        _tone(source, 440, 10, 48000, 2)
        out = folder / "out.mp3"
        audio.to_mp3(source, out, bitrate="128k", loudnorm=True,
                     start=1.0, duration=2.0)
        got = audio.probe(out)["duration"]
        assert abs(got - 2.0) < 0.4, got


def test_static_volume_path_still_works_without_loudnorm():
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        source = _made_mixed_rate_sample(folder)
        out = folder / "out.mp3"
        audio.to_mp3(source, out, bitrate="128k", loudnorm=False)
        got = audio.probe(out)["duration"]
        assert abs(got - audio.probe(source)["duration"]) < 0.5, got


def _has_ffmpeg():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


if __name__ == "__main__":
    if not _has_ffmpeg():
        print("SKIP: ffmpeg/ffprobe not on PATH")
        sys.exit(0)
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS %s" % fn.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback
            print("FAIL %s: %r" % (fn.__name__, exc))
            traceback.print_exc()
    print("%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
