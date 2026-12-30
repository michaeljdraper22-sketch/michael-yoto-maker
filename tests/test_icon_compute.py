"""Offline tests for the portable GitHub Actions icon compute adapter."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compute import icon_job
from service import iconlab_pixels


def source_png(width: int = 240, height: int = 180) -> bytes:
    image = Image.new("RGB", (width, height), "#f4d69a")
    draw = ImageDraw.Draw(image)
    draw.ellipse((22, 26, 138, 160), fill="#266c78", outline="#27201f", width=7)
    draw.rectangle((105, 68, 214, 155), fill="#c24932", outline="#27201f", width=6)
    draw.ellipse((131, 82, 156, 107), fill="#fff4d8")
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


class IconJobTests(unittest.TestCase):
    def test_renders_complete_ladder_preview_and_manifest(self):
        data = source_png()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            summary = icon_job.compute_icon_options(
                data, request_id="job-test_01", output=out, label="Test owl"
            )
            self.assertEqual(summary["candidateCount"], 8)
            self.assertEqual(summary["recommendedCandidateId"], "crisp-classic")
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], "mym.icon-compute.v1")
            self.assertEqual(manifest["requestId"], "job-test_01")
            self.assertEqual(manifest["source"]["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(manifest["source"]["width"], 240)
            self.assertEqual(manifest["source"]["height"], 180)
            self.assertEqual(len(manifest["candidates"]), 8)
            self.assertEqual(
                {(c["stage"], c["palette"]) for c in manifest["candidates"]},
                {(stage, palette) for stage in (1, 2, 3, 4) for palette in ("classic", "vivid")},
            )
            recommended = [c for c in manifest["candidates"] if c["recommended"]]
            self.assertEqual([c["id"] for c in recommended], ["crisp-classic"])
            self.assertNotIn("winner", manifest)
            self.assertNotIn("sourceUrl", json.dumps(manifest))
            for candidate in manifest["candidates"]:
                path = out / candidate["file"]
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), candidate["sha256"])
                with Image.open(path) as icon:
                    self.assertEqual(icon.size, (16, 16))
                    self.assertEqual(icon.mode, "RGBA")
            self.assertTrue((out / "preview.png").is_file())
            with Image.open(out / "preview.png") as preview:
                self.assertGreater(preview.width, 500)
                self.assertGreater(preview.height, 400)

    def test_matches_the_local_pixel_finisher_with_a_crop(self):
        data = source_png(320, 240)
        crop = [0.1, 0.2, 0.9, 0.8]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            icon_job.compute_icon_options(
                data, request_id="job-crop", output=out, crop=crop
            )
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            pixel_crop = [32, 48, 288, 192]
            self.assertEqual(manifest["crop"]["pixels"], pixel_crop)
            with Image.open(io.BytesIO(data)) as source:
                expected, _ = iconlab_pixels.render_candidate(
                    source.convert("RGBA"), 3, "vivid", colours=16,
                    crop_box=pixel_crop, rounding_radius=2,
                )
            with Image.open(out / "candidates" / "crisp-vivid.png") as actual:
                self.assertTrue(np.array_equal(np.asarray(expected), np.asarray(actual)))

    def test_request_validation_and_output_safety(self):
        for bad in ("", "..", "../escape", "has space", "slash/name", "a.b", "x" * 65):
            with self.subTest(request_id=bad):
                with self.assertRaises(icon_job.ComputeError):
                    icon_job.validate_request_id(bad)
        self.assertEqual(icon_job.validate_request_id("ic-ABC_123"), "ic-ABC_123")
        for bad in ("1,2,3", "0.8,0,0.2,1", "0,0,1,1.1", "0,0,0,1", "nan,0,1,1"):
            with self.subTest(crop=bad):
                with self.assertRaises(icon_job.ComputeError):
                    icon_job.parse_crop(bad)
        self.assertEqual(icon_job.parse_crop("0.1,0.2,0.8,0.9"), [0.1, 0.2, 0.8, 0.9])
        self.assertIsNone(icon_job.parse_crop(""))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "existing"
            out.mkdir()
            (out / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(icon_job.ComputeError):
                icon_job.compute_icon_options(
                    source_png(), request_id="job-existing", output=out
                )
            self.assertEqual((out / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_rejects_bad_or_unsafe_sources_before_rendering(self):
        small = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(small, "PNG")
        with self.assertRaises(icon_job.ComputeError):
            icon_job.decode_source(small.getvalue())
        with self.assertRaises(icon_job.ComputeError):
            icon_job.decode_source(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        with self.assertRaises(icon_job.ComputeError):
            icon_job.decode_source(b"")
        with self.assertRaises(icon_job.ComputeError):
            icon_job._public_url("http://example.com/icon.png")
        with self.assertRaises(icon_job.ComputeError):
            icon_job._public_url("https://user:pass@example.com/icon.png")
        with self.assertRaises(icon_job.ComputeError):
            icon_job._assert_public_host("127.0.0.1")
        with self.assertRaises(icon_job.ComputeError):
            icon_job._assert_public_host("localhost")

    def test_cli_source_file_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.png"
            source.write_bytes(source_png())
            out = Path(tmp) / "out"
            capture = io.StringIO()
            with contextlib.redirect_stdout(capture):
                code = icon_job.main([
                    "--request-id", "cli-smoke", "--source-file", str(source),
                    "--label", "CLI smoke", "--output", str(out),
                ])
            self.assertEqual(code, 0)
            summary = json.loads(capture.getvalue())
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["candidateCount"], 8)
            self.assertTrue((out / "manifest.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
