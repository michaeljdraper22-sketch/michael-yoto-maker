"""Offline tests for the deterministic multi-chapter pixel-art batch job.

Run:  python tests\\test_pixel_batch.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compute import pixel_batch


def _sample(path: Path, colour: tuple[int, int, int]) -> None:
    image = Image.new("RGB", (48, 48), colour)
    for x in range(16, 32):
        for y in range(16, 32):
            image.putpixel((x, y), (240, 220, 60))
    image.save(path, "PNG")


def test_pixel_batch_generates_all_rules_manifest_and_zip():
    with tempfile.TemporaryDirectory(prefix="mym-pixel-batch-") as tmp:
        root = Path(tmp)
        _sample(root / "one.png", (30, 80, 180))
        _sample(root / "two.png", (180, 50, 40))
        manifest = {
            "batchId": "synthetic-batch",
            "title": "Synthetic test batch",
            "items": [
                {"id": "ch-one", "number": 1, "title": "Chapter One",
                 "kind": "chapter", "sourceFile": "one.png"},
                {"id": "ch-two", "number": 2, "title": "Chapter Two",
                 "kind": "chapter", "sourceFile": "two.png",
                 "crop": [0.1, 0.1, 0.9, 0.9]},
            ],
        }
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        out = root / "out"
        zpath = root / "batch.zip"
        result = pixel_batch.run_batch(manifest_path, out, zpath)
        assert result["schema"] == "mym.icon-pixel-batch.v1"
        assert result["itemCount"] == 2
        assert result["candidateCount"] == 16
        assert (out / "contact-sheet.png").is_file()
        assert zpath.is_file()
        written = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert len(written["items"]) == 2
        for item in written["items"]:
            assert len(item["candidates"]) == 8
            for candidate in item["candidates"]:
                path = out / candidate["file"]
                assert path.is_file()
                with Image.open(path) as icon:
                    assert icon.size == (16, 16) and icon.mode == "RGBA"
        with zipfile.ZipFile(zpath) as archive:
            assert "manifest.json" in archive.namelist()
            assert "contact-sheet.png" in archive.namelist()
            assert archive.testzip() is None
        # An existing non-empty output folder is refused instead of overwritten.
        try:
            pixel_batch.run_batch(manifest_path, out, None)
        except pixel_batch.ComputeError:
            pass
        else:
            raise AssertionError("non-empty output directory should be refused")


if __name__ == "__main__":
    failures = 0
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback
            print("FAIL %s: %r" % (name, exc))
            traceback.print_exc()
    print("%d/%d passed" % (len(tests) - failures, len(tests)))
    sys.exit(1 if failures else 0)
