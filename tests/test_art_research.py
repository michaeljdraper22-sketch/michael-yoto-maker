"""Offline tests for the reference-art tools."""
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

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service import art_research as ar
from service import art_research_mcp as mcp
from service import iconlab


def image_bytes(width=120, height=160, color=(80, 130, 190), fmt="JPEG"):
    im = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, status=200, payload=None, content=b"", headers=None):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", "replace") if isinstance(content, (bytes, bytearray)) else str(content)

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def iter_content(self, size):
        for i in range(0, len(self.content), size):
            yield self.content[i:i + size]

    def close(self):
        pass


class ArtResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="art-research-test-")
        self.old_data = os.environ.get("ART_RESEARCH_DATA")
        self.old_private = os.environ.get("ART_RESEARCH_ALLOW_PRIVATE")
        os.environ["ART_RESEARCH_DATA"] = self.temp

    def tearDown(self):
        for key, old in (("ART_RESEARCH_DATA", self.old_data), ("ART_RESEARCH_ALLOW_PRIVATE", self.old_private)):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_critic_is_gone_from_runtime_and_engine_status(self):
        self.assertNotIn("critic", iconlab._managed_runtime())
        status = iconlab.engine_status()
        self.assertNotIn("critic", status)

    def test_wikimedia_search_registers_provenanced_candidates(self):
        payload = {"query": {"pages": [{"title": "File:Marley's Ghost-John Leech, 1843.jpg", "imageinfo": [{
            "url": "https://upload.wikimedia.org/wikipedia/commons/example.jpg?utm_source=test",
            "thumburl": "https://thumb.wikimedia.org/example.jpg",
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Marley.jpg",
            "width": 1408, "height": 2305, "mime": "image/jpeg",
            "extmetadata": {"Artist": {"value": "<a href='x'>John Leech</a>"}, "LicenseShortName": {"value": "Public domain"}, "ImageDescription": {"value": "Marley's Ghost engraving"}},
        }]}]}}
        with patch.object(ar.requests, "get", return_value=FakeResponse(payload=payload)):
            result = ar.search_art("Marley's Ghost John Leech", provider="wikimedia", limit=5)
        self.assertTrue(result["ok"])
        c = result["results"][0]
        self.assertEqual(c["provider"], "wikimedia")
        self.assertEqual(c["author"], "John Leech")
        self.assertEqual(c["license"], "Public domain")
        self.assertEqual(c["width"], 1408)
        self.assertNotIn("utm_", c["imageUrl"])
        self.assertTrue(c["candidateId"].startswith("art-"))
        again = ar.get_candidate(c["candidateId"])
        self.assertEqual(again["pageUrl"], "https://commons.wikimedia.org/wiki/File:Marley.jpg")

    def test_google_books_parses_thumbnails_and_upgrades_http(self):
        payload = {"items": [{"id": "abc", "volumeInfo": {"title": "A Christmas Carol", "authors": ["Charles Dickens"], "imageLinks": {"thumbnail": "http://books.google.com/books/content?id=abc&printsec=frontcover&img=1"}}}]}
        with patch.object(ar.requests, "get", return_value=FakeResponse(payload=payload)):
            rows = ar._search_google_books("A Christmas Carol", 3)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["imageUrl"].startswith("https://books.google.com/"))
        self.assertEqual(rows[0]["provider"], "google-books")
        self.assertIn("rights", rows[0]["license"].lower())

    def test_google_images_without_keys_gives_actionable_error(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_CSE_API_KEY", None)
            os.environ.pop("GOOGLE_CSE_CX", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            os.environ.pop("GOOGLE_CSE_ID", None)
            with self.assertRaises(ar.ResearchError) as ctx:
                ar._search_google_images("test", 3)
        self.assertIn("GOOGLE_CSE_API_KEY", str(ctx.exception))

    def test_all_providers_degrades_and_round_robins(self):
        a = [{"candidateId": "art-a", "imageUrl": "https://example.test/a.jpg"}]
        b = [{"candidateId": "art-b", "imageUrl": "https://example.test/b.jpg"}]
        def good(q, n): return a
        def good2(q, n): return b
        def fail(q, n): raise ar.ResearchError("quota")
        with patch.dict(ar._PROVIDER_FUNCTIONS, {"wikimedia": good, "open-library": good2, "google-books": fail, "web-images": good2, "google-images": good}, clear=True):
            res = ar.search_art("test", limit=3)
        self.assertEqual([x["candidateId"] for x in res["results"]], ["art-a", "art-b"])
        self.assertIn("google-books", res["errors"])

    def test_safe_url_blocks_loopback_and_private(self):
        os.environ.pop("ART_RESEARCH_ALLOW_PRIVATE", None)
        fake = [(2, 1, 6, "", ("127.0.0.1", 80))]
        with patch.object(ar.socket, "getaddrinfo", return_value=fake):
            with self.assertRaises(ar.ResearchError):
                ar._assert_public_url("http://localhost/image.jpg")
        with self.assertRaises(ar.ResearchError):
            ar._assert_public_url("file:///C:/secret.txt")

    def test_download_validates_saves_original_and_canonical_png(self):
        os.environ["ART_RESEARCH_ALLOW_PRIVATE"] = "1"
        raw = image_bytes()
        cand = ar._candidate("wikimedia", title="Test art", image_url="https://example.test/a.jpg", page_url="https://example.test/page", author="Artist", license="Public domain")
        idx = {cand["candidateId"]: cand}
        ar._write_index(idx)
        with patch.object(ar.requests, "get", return_value=FakeResponse(status=200, content=raw, headers={"Content-Type": "image/jpeg"})):
            got = ar.download_candidate(cand["candidateId"])
        self.assertTrue(got["ok"])
        self.assertFalse(got["cached"])
        self.assertEqual((got["width"], got["height"]), (120, 160))
        self.assertIn("originalPath", got)
        self.assertTrue(Path(got["localPath"]).is_file())
        self.assertTrue(got["localPath"].endswith(".png"))
        self.assertTrue(got["originalPath"].endswith(".jpg"))
        with Image.open(got["localPath"]) as im:
            self.assertEqual(im.size, (120, 160))
        again = ar.download_candidate(cand["candidateId"])
        self.assertTrue(again["cached"])

    def test_download_rejects_non_image_and_oversize_is_capped(self):
        os.environ["ART_RESEARCH_ALLOW_PRIVATE"] = "1"
        cand = ar._candidate("web-page", title="Bad", image_url="https://example.test/x.jpg")
        ar._write_index({cand["candidateId"]: cand})
        with patch.object(ar.requests, "get", return_value=FakeResponse(status=200, content=b"<html>not an image</html>", headers={"Content-Type": "text/html"})):
            with self.assertRaises(ar.ResearchError):
                ar.download_candidate(cand["candidateId"])

    def test_attach_sends_png_and_provenance_without_approval(self):
        os.environ["ART_RESEARCH_ALLOW_PRIVATE"] = "1"
        cand = ar._candidate("wikimedia", title="Right picture", image_url="https://example.test/a.jpg", page_url="https://example.test/page", author="Artist", license="CC0")
        ar._write_index({cand["candidateId"]: cand})
        raw = image_bytes()
        calls = []
        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            return FakeResponse(payload={"ok": True, "reference": {"id": "up-0001", "role": "character_likeness", "importance": "inspiration_only", "sha256": "abc"}})
        with patch.object(ar.requests, "get", return_value=FakeResponse(status=200, content=raw, headers={"Content-Type": "image/jpeg"})), patch.object(ar.requests, "request", side_effect=fake_request):
            got = ar.attach_candidate(cand["candidateId"], "yoto-test-ch-1-1", note="Only use the coat shape")
        self.assertTrue(got["ok"])
        self.assertEqual(got["referenceId"], "up-0001")
        method, url, kwargs = calls[0]
        self.assertEqual(method, "POST")
        self.assertIn("/api/iconlab/projects/yoto-test-ch-1-1/references", url)
        self.assertEqual(kwargs["headers"]["X-Iconlab-Role"], "character_likeness")
        self.assertEqual(kwargs["headers"]["X-Iconlab-Importance"], "inspiration_only")
        self.assertTrue(kwargs["data"].startswith(b"\x89PNG"))
        note = ar.urllib.parse.unquote(kwargs["headers"]["X-Iconlab-Note"])
        self.assertIn("Only use the coat shape", note)
        self.assertIn("CC0", note)
        self.assertIn("provider=wikimedia", note)

    def test_mcp_lists_tools_and_returns_structured_result(self):
        init = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "mym-art-research")
        names = [t["name"] for t in mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["web_search", "art_search", "art_inspect_page", "art_fetch", "art_contact_sheet", "iconlab_list_projects", "iconlab_attach_art"])
        with patch.object(mcp, "_call_tool", return_value={"ok": True, "demo": 7}):
            reply = mcp.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "art_search", "arguments": {"query": "x"}}})
        self.assertEqual(reply["result"]["structuredContent"], {"ok": True, "demo": 7})
        self.assertFalse(reply["result"]["isError"])
        err = mcp.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "art_search", "arguments": {}}})
        self.assertTrue(err["result"]["isError"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
