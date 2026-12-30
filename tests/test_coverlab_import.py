"""Cover Art Lab admission of Cover Upgrader masters — no network, temp data root."""
from __future__ import annotations

import base64
import io
import os
import tempfile
import unittest

from PIL import Image

from service import coverlab


def jpeg_b64(w=720, h=1141, color=(40, 90, 140)):
    im = Image.new("RGB", (w, h), color)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class CoverLabImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cl-import-")
        self._old = os.environ.get("COVERLAB_DATA")
        os.environ["COVERLAB_DATA"] = self.tmp.name

    def tearDown(self):
        if self._old is None:
            os.environ.pop("COVERLAB_DATA", None)
        else:
            os.environ["COVERLAB_DATA"] = self._old
        self.tmp.cleanup()

    def test_import_creates_a_chosen_original_project(self):
        r = coverlab.import_finished_original({"title": "Good Night, Blue", "author": "Angela C. Santomero", "data": jpeg_b64(), "id": "ug-test-01", "order": -5})
        self.assertTrue(r["created"])
        p = r["project"]
        self.assertEqual(p["id"], "ug-test-01")
        self.assertEqual(p["state"], "chosen")
        self.assertEqual(p["chosen"]["kind"], "original")
        self.assertTrue(p["chosen"]["fullBleed"])
        self.assertEqual(p["chosen"]["width"], 720)
        self.assertEqual(p["chosen"]["height"], 1141)
        self.assertTrue(p["chosen"]["url"].endswith(".jpg") or ".jpg?" in p["chosen"]["url"])
        self.assertEqual(coverlab.overview()["stats"]["chosen"], 1)
        # The asset really exists and is a 720x1141 JPEG.
        rel = p["chosen"]["relPath"]
        target, mime = coverlab.asset_path(p["id"], rel)
        self.assertTrue(target.is_file())
        self.assertEqual(mime, "image/jpeg")
        with Image.open(target) as im:
            self.assertEqual(im.size, (720, 1141))

    def test_same_master_is_idempotent_even_with_a_different_id(self):
        a = coverlab.import_finished_original({"title": "Redwall", "data": jpeg_b64(color=(120, 80, 50)), "id": "ug-test-a"})
        b = coverlab.import_finished_original({"title": "Redwall", "data": jpeg_b64(color=(120, 80, 50)), "id": "ug-test-b"})
        self.assertTrue(a["created"])
        self.assertFalse(b["created"])
        self.assertEqual(a["project"]["id"], b["project"]["id"])
        self.assertEqual(coverlab.overview()["stats"]["projects"], 1)
        self.assertEqual(coverlab.overview()["stats"]["treatments"], 1)

    def test_imports_sort_to_the_top_of_the_lab(self):
        coverlab.create_project({"title": "Zzz ordinary", "order": 1})
        coverlab.create_project({"title": "Aaa pilot", "pilot": True, "order": 1})
        r = coverlab.import_finished_originals({"items": [
            {"title": "Fresh one", "data": jpeg_b64(color=(20, 80, 100)), "id": "ug-fresh-1"},
            {"title": "Fresh two", "data": jpeg_b64(color=(100, 60, 90)), "id": "ug-fresh-2"},
        ]})
        self.assertEqual(r["count"], 2)
        self.assertFalse(r["errors"])
        rows = coverlab.list_projects()
        self.assertEqual([x["title"] for x in rows[:2]], ["Fresh one", "Fresh two"])
        self.assertEqual(rows[2]["title"], "Aaa pilot")

    def test_rejects_wrong_size_and_bad_payloads(self):
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.import_finished_original({"title": "Small", "data": jpeg_b64(300, 500)})
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.import_finished_original({"title": "", "data": jpeg_b64()})
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.import_finished_original({"title": "Bad", "data": "not an image"})
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.import_finished_originals({"items": []})


if __name__ == "__main__":
    unittest.main()
