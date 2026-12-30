"""Offline tests for the AI Cover Upgrader. No model calls and no user config writes."""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service import coverupgrade as cu


def png_bytes(w=320, h=480, color=(90, 130, 170)):
    im = Image.new("RGB", (w, h), color)
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def data_url(w=320, h=480, color=(90, 130, 170)):
    return "data:image/png;base64," + base64.b64encode(png_bytes(w, h, color)).decode()


class PromptTests(unittest.TestCase):
    def test_friend_prompt_is_the_exact_opening(self):
        p = cu.build_prompt({"title": "A Bear Called Paddington", "author": "Michael Bond"}, "friend")
        self.assertTrue(p.startswith(cu.FRIEND_PROMPT))
        self.assertIn('The title is exactly "A Bear Called Paddington"', p)
        self.assertIn('The author is exactly "Michael Bond"', p)

    def test_friend_prompt_without_metadata_tells_model_to_read_source(self):
        p = cu.build_prompt({}, "friend")
        self.assertTrue(p.startswith(cu.FRIEND_PROMPT))
        self.assertIn("Read the book title and author from the attached reference", p)

    def test_hybrid_prompt_asks_for_no_text_at_all(self):
        p = cu.build_prompt({"title": "Long Collection Title", "author": "A. Author"}, "hybrid")
        self.assertIn("Do not draw any text", p)
        self.assertNotIn("Render the book title", p)
        self.assertNotIn("Long Collection Title", p)


class TypographyTests(unittest.TestCase):
    def test_typeset_stays_720x1141_and_changes_top_pixels(self):
        art = Image.new("RGB", (720, 1141), (120, 180, 210))
        out = cu.add_typography(art, "The BFG", "Roald Dahl")
        self.assertEqual(out.size, (720, 1141))
        # Some dark/light lettering pixels must appear in the upper band.
        top = out.crop((0, 0, 720, 500))
        colors = top.getcolors(maxcolors=2_000_000) or []
        self.assertTrue(any(sum(c) < 240 for _, c in colors))
        self.assertTrue(any(min(c) > 215 for _, c in colors))

    def test_empty_title_is_a_noop(self):
        art = Image.new("RGB", (720, 1141), (120, 180, 210))
        self.assertIs(cu.add_typography(art, "   ", "Nobody"), art)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cu-test-")
        self._old = os.environ.get("COVERUPGRADE_DATA")
        os.environ["COVERUPGRADE_DATA"] = self.tmp.name
        cu._ACTIVE.clear()

    def tearDown(self):
        cu._ACTIVE.clear()
        if self._old is None:
            os.environ.pop("COVERUPGRADE_DATA", None)
        else:
            os.environ["COVERUPGRADE_DATA"] = self._old
        self.tmp.cleanup()

    def test_create_batch_stores_clean_source_and_views(self):
        r = cu.create_batch({"name": "Test covers", "items": [{"title": "The BFG", "author": "Roald Dahl", "data": data_url(), "sourceLabel": "The BFG.jpg"}]})
        b = r["batch"]
        self.assertTrue(b["id"].startswith("up-"))
        self.assertEqual(b["status"], "ready")
        self.assertEqual(b["items"][0]["sourceW"], 320)
        self.assertTrue(cu.source_path(b["id"], 1).is_file())
        v = cu.get_batch(b["id"])["batch"]
        self.assertEqual(v["counts"]["queued"], 1)
        self.assertTrue(v["items"][0]["sourceUrl"].endswith("/source/1"))

    def test_rejects_non_image_and_empty_payloads(self):
        with self.assertRaises(cu.CoverUpgradeError):
            cu.create_batch({"items": []})
        with self.assertRaises(cu.CoverUpgradeError):
            cu.create_batch({"items": [{"title": "x", "data": "not-a-data-url"}]})

    def test_fake_gemini_run_produces_720_master_and_zip(self):
        created = cu.create_batch({"name": "Fake run", "items": [
            {"title": "The BFG", "author": "Roald Dahl", "data": data_url(), "sourceLabel": "The BFG.jpg"},
            {"title": "Matilda", "author": "Roald Dahl", "data": data_url(300, 300, (180, 90, 60)), "sourceLabel": "Matilda.jpg"},
        ]})
        bid = created["batch"]["id"]
        settings = {"geminiApiKey": "fake-key-not-used", "geminiModel": "gemini-3.1-flash-image", "imageSize": "2K", "provider": "gemini", "typography": "auto", "candidates": 1}
        with mock.patch.object(cu, "_raw_settings", return_value=settings), mock.patch.object(cu, "_gemini_generate", side_effect=lambda src, prompt, st, count: [png_bytes(1024, 1536, (40, 120, 180)) for _ in range(count)]):
            cu.run_batch(bid, {"provider": "gemini", "typography": "friend", "candidates": 1})
            deadline = time.time() + 10
            while time.time() < deadline:
                b = cu.get_batch(bid)["batch"]
                if b["status"] not in ("running", "ready"):
                    break
                time.sleep(0.1)
        self.assertEqual(b["status"], "done")
        self.assertEqual(b["counts"]["done"], 2)
        self.assertEqual(b["counts"]["candidates"], 2)
        p = cu.result_path(bid, 1, "a")
        with Image.open(p) as im:
            self.assertEqual(im.size, (720, 1141))
        z = cu.export_batch(bid)
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist()
            self.assertTrue(any(n.startswith("masters/") and n.endswith(".jpg") for n in names))
            self.assertIn("manifest.json", names)

    def test_run_refuses_gemini_without_key(self):
        created = cu.create_batch({"name": "No key", "items": [{"title": "x", "data": data_url()}]})
        settings = {"geminiApiKey": "", "geminiModel": "gemini-3.1-flash-image", "imageSize": "2K", "provider": "gemini", "typography": "auto", "candidates": 1}
        with mock.patch.object(cu, "_raw_settings", return_value=settings), mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
            with self.assertRaises(cu.CoverUpgradeError):
                cu.run_batch(created["batch"]["id"], {"provider": "gemini"})

    def test_fake_local_run_updates_items_as_they_finish(self):
        created = cu.create_batch({"name": "Local run", "items": [
            {"title": "The BFG", "author": "Roald Dahl", "data": data_url()},
            {"title": "Matilda", "author": "Roald Dahl", "data": data_url()},
        ]})
        bid = created["batch"]["id"]
        settings = {"geminiApiKey": "", "geminiModel": "gemini-3.1-flash-image", "imageSize": "2K", "provider": "local", "typography": "friend", "candidates": 1}

        def fake_local(batch, todo, state, typo, count, on_start=None, on_item=None):
            for it in todo:
                if on_start:
                    on_start(it["index"])
                raws = [png_bytes(1024, 1536, (30, 110, 160)) for _ in range(count)]
                if on_item:
                    on_item(it["index"], raws, "prompt")
            return {it["index"]: [] for it in todo}

        with mock.patch.object(cu, "_raw_settings", return_value=settings), mock.patch.object(cu, "_local_generate_batch", side_effect=fake_local):
            cu.run_batch(bid, {"provider": "local", "typography": "friend", "candidates": 1})
            deadline = time.time() + 10
            while time.time() < deadline:
                b = cu.get_batch(bid)["batch"]
                if b["status"] not in ("running", "ready"):
                    break
                time.sleep(0.05)
        self.assertEqual(b["status"], "done")
        self.assertEqual(b["counts"]["done"], 2)
        self.assertEqual(b["counts"]["candidates"], 2)
        with Image.open(cu.result_path(bid, 2, "a")) as im:
            self.assertEqual(im.size, (720, 1141))

    def test_dispatch_serves_source_and_404s_bad_ids(self):
        created = cu.create_batch({"name": "Routes", "items": [{"title": "x", "data": data_url()}]})
        bid = created["batch"]["id"]
        r = cu.dispatch("GET", f"/api/coverupgrade/batches/{bid}/source/1")
        self.assertIn("__file__", r)
        with self.assertRaises(cu.CoverUpgradeError):
            cu.dispatch("GET", "/api/coverupgrade/batches/../../config")
        with self.assertRaises(cu.CoverUpgradeError):
            cu.source_path(bid, 99)

    def test_pdf_card_sheet_import_splits_portrait_cards(self):
        import fitz
        doc = fitz.open()
        page = doc.new_page(width=612, height=792)
        for j, color in enumerate([(40, 110, 180), (190, 80, 70)]):
            x = 60 + j * 200
            page.insert_image(fitz.Rect(x, 80, x + 170, 80 + 270), stream=png_bytes(600, 960, color))
        data = "data:application/pdf;base64," + base64.b64encode(doc.tobytes()).decode()
        doc.close()
        res = cu.import_pdf_cards(data, "sheet.pdf")
        self.assertEqual(len(res["items"]), 2)
        self.assertEqual(res["items"][0]["title"], "")
        self.assertIn("page 1 · card 1", res["items"][0]["sourceLabel"])
        for it in res["items"]:
            raw = base64.b64decode(it["data"].split(",", 1)[1])
            with Image.open(io.BytesIO(raw)) as im:
                self.assertEqual(im.size, (720, 1141))
        with self.assertRaises(cu.CoverUpgradeError):
            cu.import_pdf_cards("data:text/plain;base64,aGVsbG8=", "nope.pdf")


if __name__ == "__main__":
    unittest.main()
