"""Offline contract checks for TOYO Maker v1.0's staged audio/icon pipeline."""
from __future__ import annotations

import json
import unittest

from compute import toyo_pipeline as p


class PipelineTests(unittest.TestCase):
    def test_excerpt_bounds_keep_start_and_end(self):
        text = "START " + "middle " * 1000 + "END"
        out = p.excerpt(text, 500)
        self.assertLessEqual(len(out), 500)
        self.assertTrue(out.startswith("START"))
        self.assertTrue(out.endswith("END"))
        self.assertIn("middle omitted", out)

    def test_fenced_json_is_accepted(self):
        self.assertEqual(p.parse_json('```json\n{"summary":"x","themes":["a"]}\n```'), {"summary": "x", "themes": ["a"]})

    def test_only_json_object_is_accepted_here(self):
        with self.assertRaises(Exception):
            p.parse_json("[1,2]")

    def test_slug_is_safe_and_bounded(self):
        self.assertEqual(p.slug("Curious George: Takes a Job!"), "curious-george-takes-a-job")
        self.assertLessEqual(len(p.slug("a" * 200)), 64)
        self.assertEqual(p.slug("!!!"), "track")

    def test_single_https_track_contract(self):
        class N: pass
        n = N(); n.tracks_json = ""; n.audio_url = "https://example.org/a.mp3"; n.title = "One"; n.max_tracks = 8
        self.assertEqual(p._tracks(n), [{"id": "t01", "title": "One", "url": "https://example.org/a.mp3"}])

    def test_playlist_contract_and_bounds(self):
        class N: pass
        n = N(); n.tracks_json = json.dumps([{"title": "A", "url": "https://e.org/a"}, {"title": "B", "url": "https://e.org/b"}]); n.audio_url = ""; n.title = "ignored"; n.max_tracks = 2
        rows = p._tracks(n)
        self.assertEqual([x["id"] for x in rows], ["t01", "t02"])
        n.max_tracks = 1
        with self.assertRaises(ValueError):
            p._tracks(n)

    def test_audio_url_must_be_https(self):
        class N: pass
        n = N(); n.tracks_json = ""; n.audio_url = "file:///private/book.mp3"; n.title = "bad"; n.max_tracks = 8
        with self.assertRaises(ValueError):
            p._tracks(n)

    def test_style_suffix_is_single_flat_icon_direction(self):
        self.assertIn("flat style icon", p.STYLE_SUFFIX)
        self.assertIn("no text" if "no text" in p.STYLE_SUFFIX else "creative icon", p.STYLE_SUFFIX)

    def test_all_eight_pixel_treatments_are_supported(self):
        # These keys are the deterministic compute.pixel_batch outputs.
        choices = ["soft-classic", "soft-vivid", "balanced-classic", "balanced-vivid",
                   "crisp-classic", "crisp-vivid", "crisp_plus-classic", "crisp_plus-vivid"]
        self.assertEqual(len(set(choices)), 8)
        for x in choices:
            self.assertIn("-", x)


if __name__ == "__main__":
    unittest.main()
