"""Offline tests for the retrieval-first Cover Art Lab."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from service import coverlab


def artwork_bytes(width=800, height=1200, *, square=False, color=(80, 130, 190)):
    """A synthetic illustration with real detail, not a blank placeholder."""
    if square:
        height = width
    im = Image.new("RGB", (width, height), color)
    d = ImageDraw.Draw(im)
    d.ellipse((width * .18, height * .16, width * .82, height * .67), fill=(235, 188, 107))
    d.rectangle((width * .13, height * .67, width * .87, height * .91), fill=(29, 39, 52))
    d.ellipse((width * .33, height * .31, width * .45, height * .39), fill=(16, 25, 33))
    d.ellipse((width * .55, height * .31, width * .67, height * .39), fill=(16, 25, 33))
    d.arc((width * .36, height * .33, width * .64, height * .59), 15, 165, fill=(27, 42, 58), width=11)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=94)
    return buf.getvalue()


class CoverLabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="coverlab-test-")
        self.old = os.environ.get("COVERLAB_DATA")
        os.environ["COVERLAB_DATA"] = self.temp

    def tearDown(self):
        if self.old is None:
            os.environ.pop("COVERLAB_DATA", None)
        else:
            os.environ["COVERLAB_DATA"] = self.old
        shutil.rmtree(self.temp, ignore_errors=True)

    def make(self, **kw):
        payload = {"title": "Fantastic Mr. Fox", "author": "Roald Dahl"}
        payload.update(kw)
        return coverlab.create_project(payload)

    def test_create_update_and_traversal(self):
        p = self.make()
        self.assertEqual(p["state"], "new")
        self.assertEqual(p["title"], "Fantastic Mr. Fox")
        self.assertTrue(p["id"].startswith("cl-"))
        updated = coverlab.update_project(p["id"], {"author": " Roald  Dahl "})
        self.assertEqual(updated["author"], "Roald Dahl")
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.create_project({"title": ""})
        for bad in ("../outside", "a/b", "..", ""):
            with self.assertRaises(coverlab.CoverLabError):
                coverlab.asset_path(p["id"], bad)
        self.assertEqual(len(coverlab.list_projects()), 1)

    def test_title_matching_and_study_guide_penalty(self):
        exact = coverlab.score_metadata("Fantastic Mr. Fox", "Roald Dahl", {
            "provider": "apple-books", "title": "Fantastic Mr. Fox", "authors": ["Roald Dahl"]})
        self.assertEqual(exact["titleSim"], 1.0)
        self.assertEqual(exact["authorSim"], 1.0)
        self.assertGreater(exact["relevance"], 99)
        wrong = coverlab.score_metadata("Fantastic Mr. Fox", "Roald Dahl", {
            "provider": "apple-books", "title": "Charlie and the Chocolate Factory", "authors": ["Roald Dahl"]})
        self.assertLess(wrong["titleSim"], .80)
        sibling = coverlab.score_metadata("Amelia Bedelia Joins the Club", "Herman Parish", {
            "provider": "apple-books", "title": "Amelia Bedelia on the Move", "authors": ["Herman Parish"]})
        self.assertLess(sibling["titleSim"], .90)
        summary = coverlab.score_metadata("Fantastic Mr. Fox", "Roald Dahl", {
            "provider": "google-books", "title": "Fantastic Mr. Fox: A Study Guide", "authors": ["Roald Dahl"]})
        self.assertGreater(summary["penalty"], .2)
        self.assertLess(summary["relevance"], exact["relevance"] - 15)
        self.assertEqual(coverlab._base_title("Winnie-the-Pooh — Dramatised"), "Winnie-the-Pooh")

    def test_google_feed_parsing(self):
        xml = b"""<?xml version='1.0' encoding='UTF-8'?>
        <feed xmlns='http://www.w3.org/2005/Atom' xmlns:dc='http://purl.org/dc/terms'>
          <entry><title>Fantastic Mr. Fox</title><dc:creator>Roald Dahl</dc:creator>
          <dc:date>1970</dc:date><dc:publisher>Penguin</dc:publisher>
          <dc:identifier>abc123</dc:identifier></entry></feed>"""
        rows = coverlab.parse_google_feed(xml)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["provider"], "google-books")
        self.assertEqual(rows[0]["externalId"], "abc123")
        self.assertIn("zoom=6", rows[0]["imageUrl"])

    def test_only_trusted_artwork_hosts(self):
        self.assertTrue(coverlab._url_allowed("https://is1-ssl.mzstatic.com/image/thumb/a/1200x1800bb.jpg"))
        self.assertTrue(coverlab._url_allowed("https://books.google.com/books/content?id=x"))
        self.assertFalse(coverlab._url_allowed("http://is1-ssl.mzstatic.com/image.jpg"))
        self.assertFalse(coverlab._url_allowed("https://mzstatic.com.evil.example/image.jpg"))
        self.assertFalse(coverlab._url_allowed("file:///etc/passwd"))

    def test_collect_downloads_diverse_portrait_and_square_sources(self):
        candidates = [
            {"provider": "apple-books", "externalId": "a1", "title": "Fantastic Mr. Fox",
             "authors": ["Roald Dahl"], "imageUrl": "https://is1-ssl.mzstatic.com/a.jpg",
             "infoUrl": "https://books.apple.com/a", "relevance": 100.0, "titleSim": 1.0, "authorSim": 1.0},
            {"provider": "apple-books", "externalId": "a2", "title": "Fantastic Mr. Fox",
             "authors": ["Roald Dahl"], "imageUrl": "https://is1-ssl.mzstatic.com/b.jpg",
             "infoUrl": "", "relevance": 98.0, "titleSim": 1.0, "authorSim": 1.0},
            {"provider": "google-books", "externalId": "g1", "title": "Fantastic Mr. Fox",
             "authors": ["Roald Dahl"], "imageUrl": "https://books.google.com/g.jpg",
             "infoUrl": "", "relevance": 97.0, "titleSim": 1.0, "authorSim": 1.0},
        ]
        portrait = artwork_bytes(800, 1200)
        square = artwork_bytes(800, square=True, color=(170, 110, 70))

        def fake_download(url):
            return (portrait if url.endswith("/a.jpg") else square), "image/jpeg"

        with patch.object(coverlab, "search_candidates", return_value=(candidates, [])), \
             patch.object(coverlab, "_download_image", side_effect=fake_download):
            p = coverlab.collect_project(self.make()["id"], per_provider=1, total=3)
        self.assertEqual(len(p["sources"]), 2)
        self.assertEqual({s["provider"] for s in p["sources"]}, {"apple-books", "google-books"})
        self.assertTrue(all(Path(self.temp, "projects", p["id"], s["relPath"]).is_file() for s in p["sources"]))
        # Separate request: a second gather must not re-download existing sources.
        with patch.object(coverlab, "search_candidates", return_value=(candidates, [])), \
             patch.object(coverlab, "_download_image", side_effect=fake_download) as dl:
            p2 = coverlab.collect_project(p["id"], refresh=False, per_provider=1, total=3)
        self.assertEqual(dl.call_count, 0)
        self.assertEqual(len(p2["sources"]), 2)

    def test_treatments_are_exact_masters_and_review_flags_work(self):
        made = self.make(id="pilot-test")
        candidates = [
            {"provider": "apple-books", "externalId": "a1", "title": "Fantastic Mr. Fox",
             "authors": ["Roald Dahl"], "imageUrl": "https://is1-ssl.mzstatic.com/a.jpg",
             "infoUrl": "", "relevance": 100.0, "titleSim": 1.0, "authorSim": 1.0},
            {"provider": "google-books", "externalId": "g1", "title": "Fantastic Mr. Fox",
             "authors": ["Roald Dahl"], "imageUrl": "https://books.google.com/g.jpg",
             "infoUrl": "", "relevance": 97.0, "titleSim": 1.0, "authorSim": 1.0},
        ]
        portrait = artwork_bytes(800, 1200)
        square = artwork_bytes(800, square=True, color=(170, 110, 70))
        with patch.object(coverlab, "search_candidates", return_value=(candidates, [])), \
             patch.object(coverlab, "_download_image", side_effect=lambda u: ((portrait if u.endswith("a.jpg") else square), "image/jpeg")):
            coverlab.collect_project(made["id"], per_provider=1, total=2)
        p = coverlab.build_treatments(made["id"])
        self.assertGreaterEqual(len(p["treatments"]), 3)
        kinds = {(t["sourceProvider"], t["kind"]) for t in p["treatments"]}
        self.assertIn(("apple-books", "portrait"), kinds)
        self.assertIn(("google-books", "ambient"), kinds)
        for t in p["treatments"]:
            path = Path(self.temp, "projects", made["id"], t["relPath"])
            self.assertTrue(path.is_file())
            with Image.open(path) as im:
                self.assertEqual(im.size, (720, 1141))
                self.assertEqual(im.mode, "RGB")
                self.assertEqual(im.format, "JPEG")
            self.assertTrue(t["warnings"])
            self.assertTrue(t["url"].startswith("/api/coverlab/projects/pilot-test/assets/treatments/"))
        good = next(t for t in p["treatments"] if t["kind"] == "portrait" and t["sourceProvider"] == "apple-books")
        chosen = coverlab.choose_treatment(made["id"], good["id"])
        self.assertEqual(chosen["state"], "chosen")
        self.assertEqual(chosen["chosen"]["id"], good["id"])
        rejected = coverlab.reject_treatment(made["id"], good["id"], True)
        self.assertEqual(rejected["state"], "ready")
        self.assertIsNone(rejected["chosen"])
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.choose_treatment(made["id"], good["id"])
        restored = coverlab.reject_treatment(made["id"], good["id"], False)
        self.assertEqual(len([t for t in restored["treatments"] if not t.get("rejected")]), len(p["treatments"]))
        rebuilt = coverlab.build_treatments(made["id"])
        self.assertEqual(len(rebuilt["treatments"]), len(p["treatments"]))

    def test_no_sources_is_an_explicit_exception(self):
        p = self.make(title="Pet Storytime", author="Various")
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.build_treatments(p["id"])
        with patch.object(coverlab, "search_candidates", return_value=([], [])):
            p = coverlab.collect_project(p["id"])
        self.assertEqual(p["state"], "needs-original")
        self.assertEqual(p["sources"], [])
        with self.assertRaises(coverlab.CoverLabError):
            coverlab.export_chosen()

    def test_dispatch_assets_and_export(self):
        p = self.make(id="dispatch-test")
        res = coverlab.dispatch("GET", "/api/coverlab")
        self.assertTrue(res["ok"])
        self.assertEqual(res["stats"]["projects"], 1)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.dispatch("GET", "/api/coverlab/projects/dispatch-test/assets/../project.json")
        self.assertEqual(bad.exception.status, 404)
        with self.assertRaises(coverlab.CoverLabError) as err:
            coverlab.dispatch("GET", "/api/coverlab/projects/nope")
        self.assertEqual(err.exception.status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
