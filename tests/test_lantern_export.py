"""Offline tests for Lantern/Yackorder archive export and its HTTP API.

Run: python tests/test_lantern_export.py
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import py7zr
from PIL import Image

import server
from service import jobs, lantern_export


class QuietHandler(server.Handler):
    def log_message(self, fmt, *args):
        pass


def _pointer(card, pointer):
    node = card
    for part in pointer.lstrip("/").split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


class Sandbox:
    def __init__(self, prefix="yoto-test-lantern-"):
        self.tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self.root = Path(self.tmp.name)
        self._old_root = jobs.JOB_ROOT
        self._old_jobs = jobs._jobs
        jobs.JOB_ROOT = self.root
        jobs._jobs = {}

    def close(self):
        jobs.JOB_ROOT = self._old_root
        jobs._jobs = self._old_jobs
        self.tmp.cleanup()

    def add_job(
        self,
        job_id="lantern-test",
        *,
        title="The Lantern Test",
        author="Ada Example",
        description="An invented card for the export tests.",
        track_titles=("Chapter One", "Chapter Two"),
        card_sizes=None,
        icon_tracks=(),
        with_cover=True,
        published_id=None,
    ):
        folder = self.root / job_id
        (folder / "audio").mkdir(parents=True)
        (folder / "icons").mkdir()
        tracks = []
        for number, title_text in enumerate(track_titles, 1):
            name = f"{number:04d} - {title_text}.mp3"
            payload = (b"ID3\x04\x00\x00" + f"synthetic audio {job_id}/{number}".encode("utf-8")) * 20
            (folder / "audio" / name).write_bytes(payload)
            tracks.append(
                {
                    "number": number,
                    "title": title_text,
                    "file": name,
                    "duration": 60.0 + number * 5.0,
                    "size": len(payload),
                    "channels": 1 if number % 2 else 2,
                    "format": "mp3",
                }
            )
        sizes = list(card_sizes or [len(tracks)])
        if sum(sizes) != len(tracks):
            raise ValueError("card_sizes must cover every track once")
        cards = []
        cursor = 0
        for card_index, count in enumerate(sizes, 1):
            selected = tracks[cursor:cursor + count]
            cursor += count
            cards.append(
                {
                    "index": card_index,
                    "duration": sum(t["duration"] for t in selected),
                    "size": sum(t["size"] for t in selected),
                    "tracks": selected,
                }
            )
        if icon_tracks:
            by_number = {t["number"]: (card, t) for card in cards for t in card["tracks"]}
            for number in icon_tracks:
                card, track = by_number[number]
                icon_rel = f"icons/ch-{card['index']}-{number}.png"
                Image.new("RGBA", (16, 16), (number * 30, 80, 200, 255)).save(
                    folder / icon_rel, "PNG"
                )
                track["icon"] = icon_rel
                track["iconStamp"] = 12345
        if published_id:
            # A published Yoto id lives on its own card, not only on the job.
            targets = cards if published_id == "*" else [cards[0]]
            for index, card in enumerate(targets):
                card["cardId"] = published_id if published_id != "*" else f"8Ekr{index}"
        job = {
            "id": job_id,
            "created": "2026-12-29T12:00:00+00:00",
            "updated": "2026-12-29T13:00:00+00:00",
            "status": "ready",
            "stage": "Ready to publish",
            "progress": 1.0,
            "title": title,
            "author": author,
            "description": description,
            "source": "local",
            "cover": "cover.jpg" if with_cover else "",
            "coverStamp": 777 if with_cover else 0,
            "tracks": tracks,
            "cards": cards,
            "duration": sum(t["duration"] for t in tracks),
            "size": sum(t["size"] for t in tracks),
            "yoto": {},
        }
        if with_cover:
            Image.new("RGB", (96, 96), (230, 140, 30)).save(folder / "cover.jpg", "JPEG")
        jobs._jobs[job_id] = job
        jobs._save(job)
        return job, folder


def _extract(archive_path, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(archive_path, "r") as archive:
        archive.extractall(destination)
    roots = [p for p in destination.iterdir() if p.is_dir()]
    return roots[0]


def _verify_manifest_and_map(root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name != "manifest.json"
    }
    assert set(manifest["files"]) == actual
    for relative, expected in manifest["files"].items():
        data = (root / relative).read_bytes()
        assert expected["bytes"] == len(data), relative
        assert expected["sha256"] == hashlib.sha256(data).hexdigest(), relative

    playlist = json.loads((root / "playlist.json").read_text(encoding="utf-8"))
    mapping = json.loads((root / "restoration-map.json").read_text(encoding="utf-8"))
    assert mapping["schemaVersion"] == 1
    assert mapping["playlist"] == "playlist.json"
    positions = []
    for ci, chapter in enumerate(playlist["content"]["chapters"]):
        for ti, track in enumerate(chapter["tracks"]):
            positions.append((ci, ti, chapter["key"], track["key"]))
    assert len(mapping["audio"]) == len(positions)
    for entry, expected in zip(mapping["audio"], positions):
        assert entry["status"] == "verified"
        assert (entry["chapterIndex"], entry["trackIndex"], entry["chapterKey"], entry["trackKey"]) == expected
        path = root / entry["path"]
        assert path.is_file() and path.read_bytes()
        assert entry["bytes"] == path.stat().st_size
        assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    for entry in mapping["visuals"]:
        assert entry["status"] == "verified"
        assert _pointer(playlist, entry["pointer"]) == entry["path"]
        path = root / entry["path"]
        assert path.is_file()
        assert entry["bytes"] == path.stat().st_size
        assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    return playlist, mapping, manifest


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def test_archive_matches_yackorder_layout_and_checksums(self):
        job, _folder = self.box.add_job(
            title="A Story: The Beginning?",
            icon_tracks=(2,),
        )
        out = self.box.root / "out"
        built = lantern_export.build_job_archive(
            jobs._job_dir(job["id"]),
            job,
            1,
            card_id="mymAb3d9",
            category="stories",
            output_dir=out,
            generated_at=datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            built.filename,
            "stories - A Story The Beginning[mymAb3d9] (2026-12-30).7z",
        )
        self.assertEqual(built.path.name, built.filename)
        self.assertEqual(built.bytes, built.path.stat().st_size)
        self.assertEqual(built.sha256, hashlib.sha256(built.path.read_bytes()).hexdigest())
        self.assertEqual(built.track_count, 2)

        root = _extract(built.path, self.box.root / "extract")
        self.assertEqual(root.name, "A Story The Beginning")
        self.assertEqual(
            sorted(p.name for p in (root / "audio_files").iterdir()),
            ["1 - Chapter One.mp3", "2 - Chapter Two.mp3"],
        )
        self.assertTrue((root / "images" / "cover.png").is_file())
        self.assertTrue((root / "images" / "icon-2.png").is_file())
        self.assertFalse((root / "images" / "icon-1.png").exists())
        with Image.open(root / "images" / "cover.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (96, 96))
        with Image.open(root / "images" / "icon-2.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (16, 16))

        playlist, mapping, manifest = _verify_manifest_and_map(root)
        self.assertEqual(manifest["cardId"], "mymAb3d9")
        self.assertEqual(playlist["cardId"], "mymAb3d9")
        self.assertEqual(playlist["title"], "A Story: The Beginning?")
        self.assertEqual(playlist["metadata"]["category"], "stories")
        self.assertEqual(playlist["metadata"]["author"], "Ada Example")
        self.assertEqual(playlist["metadata"]["authors"], ["Ada Example"])
        self.assertEqual(playlist["metadata"]["description"], job["description"])
        self.assertEqual(playlist["metadata"]["languages"], ["en"])
        self.assertEqual(playlist["metadata"]["cover"]["imageL"], "images/cover.png")
        self.assertEqual(playlist["content"]["cover"]["imageL"], "images/cover.png")
        self.assertEqual(playlist["metadata"]["media"]["duration"], 135)
        self.assertEqual(playlist["metadata"]["media"]["fileSize"], job["size"])
        chapters = playlist["content"]["chapters"]
        self.assertEqual([c["title"] for c in chapters], ["Chapter One", "Chapter Two"])
        self.assertNotIn("display", chapters[0])
        self.assertEqual(chapters[1]["display"]["icon16x16"], "images/icon-2.png")
        self.assertEqual(chapters[1]["tracks"][0]["display"]["icon16x16"], "images/icon-2.png")
        self.assertEqual(chapters[0]["tracks"][0]["channels"], "mono")
        self.assertEqual(chapters[1]["tracks"][0]["channels"], "stereo")
        self.assertEqual(chapters[0]["tracks"][0]["format"], "mp3")
        self.assertNotIn("trackUrl", chapters[0]["tracks"][0])
        self.assertEqual(chapters[0]["fileSize"], (job["tracks"][0]["size"]))
        self.assertEqual(chapters[1]["duration"], 70)

        self.assertEqual(len(mapping["audio"]), 2)
        self.assertEqual(
            [v["pointer"] for v in mapping["visuals"]],
            [
                "/metadata/cover/imageL",
                "/content/cover/imageL",
                "/content/chapters/1/display/icon16x16",
                "/content/chapters/1/tracks/0/display/icon16x16",
            ],
        )
        card_text = (root / "card.txt").read_text(encoding="utf-8")
        self.assertIn("Title:: A Story: The Beginning?", card_text)
        self.assertIn("Author:: Ada Example", card_text)
        self.assertIn("Category:: stories", card_text)
        self.assertIn("CardID:: mymAb3d9", card_text)
        tracks_text = (root / "tracks.txt").read_text(encoding="utf-8")
        self.assertIn("TrackNumber:: 1", tracks_text)
        self.assertIn("Title:: Chapter Two", tracks_text)
        self.assertIn("Channels:: stereo", tracks_text)

    def test_multi_card_export_is_per_card_with_matching_title(self):
        job, _folder = self.box.add_job(
            title="A Split Book",
            track_titles=("One", "Two", "Three", "Four"),
            card_sizes=(2, 2),
        )
        built = lantern_export.build_job_archive(
            jobs._job_dir(job["id"]),
            job,
            2,
            card_id="mymCard2",
            category="activities",
            output_dir=self.box.root / "out2",
            generated_at=datetime(2026, 12, 31, tzinfo=timezone.utc),
        )
        self.assertEqual(
            built.filename,
            "activities - A Split Book — Card 2 of 2[mymCard2] (2026-12-31).7z",
        )
        root = _extract(built.path, self.box.root / "extract2")
        self.assertEqual(root.name, "A Split Book — Card 2 of 2")
        self.assertEqual(
            sorted(p.name for p in (root / "audio_files").iterdir()),
            ["1 - Three.mp3", "2 - Four.mp3"],
        )
        playlist, _mapping, _manifest = _verify_manifest_and_map(root)
        self.assertEqual(playlist["title"], "A Split Book — Card 2 of 2")
        self.assertEqual(playlist["metadata"]["category"], "activities")
        self.assertEqual([c["title"] for c in playlist["content"]["chapters"]], ["Three", "Four"])
        self.assertEqual(playlist["content"]["chapters"][0]["key"], "ch-2-01")
        self.assertEqual(playlist["content"]["chapters"][1]["tracks"][0]["key"], "tr-2-02")

    def test_archive_without_artwork_has_empty_visual_map(self):
        job, _folder = self.box.add_job(with_cover=False)
        built = lantern_export.build_job_archive(
            jobs._job_dir(job["id"]),
            job,
            1,
            card_id="mymNoArt",
            category="stories",
            output_dir=self.box.root / "out3",
            generated_at=datetime(2026, 12, 30, tzinfo=timezone.utc),
        )
        root = _extract(built.path, self.box.root / "extract3")
        playlist, mapping, _manifest = _verify_manifest_and_map(root)
        self.assertEqual(mapping["visuals"], [])
        self.assertNotIn("cover", playlist["metadata"])
        self.assertNotIn("cover", playlist["content"])
        self.assertEqual(list((root / "images").iterdir()), [])

    def test_long_names_stay_inside_archive_without_long_staging_paths(self):
        long_title = "T" * 110
        long_track = "X" * 150
        job, _folder = self.box.add_job(
            title=long_title, track_titles=(long_track, "Short")
        )
        built = lantern_export.build_job_archive(
            jobs._job_dir(job["id"]),
            job,
            1,
            card_id="mymLong1",
            category="stories",
            output_dir=self.box.root / "out-long",
            generated_at=datetime(2026, 12, 30, tzinfo=timezone.utc),
        )
        self.assertIn(long_title, built.filename)
        self.assertLess(len(str(built.path)), 260)
        with py7zr.SevenZipFile(built.path, "r") as archive:
            names = archive.getnames()
            self.assertIsNone(archive.testzip())
        audio_names = [name for name in names if "/audio_files/" in name and name.endswith(".mp3")]
        self.assertEqual(len(audio_names), 2)
        self.assertTrue(any(long_track in name for name in audio_names))

    def test_missing_files_and_bad_category_fail_cleanly(self):
        job, folder = self.box.add_job()
        with self.assertRaises(ValueError):
            lantern_export.normalize_category("podcasts")
        with self.assertRaises(lantern_export.LanternExportError) as ctx:
            lantern_export.build_job_archive(
                jobs._job_dir(job["id"]),
                job,
                9,
                card_id="mymMissing",
                category="stories",
                output_dir=self.box.root / "out4",
            )
        self.assertEqual(ctx.exception.status, 404)
        (folder / "audio" / job["tracks"][0]["file"]).unlink()
        with self.assertRaises(lantern_export.LanternExportError) as ctx:
            lantern_export.build_job_archive(
                jobs._job_dir(job["id"]),
                job,
                1,
                card_id="mymMissing",
                category="stories",
                output_dir=self.box.root / "out4",
            )
        self.assertEqual(ctx.exception.status, 409)
        self.assertFalse(list((self.box.root / "out4").glob("*.7z")))


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def test_local_ids_are_stable_unique_and_not_yoto_publish_ids(self):
        first, _ = self.box.add_job("first-job")
        second, _ = self.box.add_job("second-job")
        first_id = jobs.lantern_card_id("first-job", 1)
        self.assertRegex(first_id, r"^mym[A-Za-z0-9]{5}$")
        self.assertEqual(len(first_id), 8)
        self.assertEqual(first_id, jobs.lantern_card_id("first-job", 1))
        self.assertEqual(first["lantern"]["ids"]["1"], first_id)
        self.assertNotIn("cardId", first["cards"][0])
        second_id = jobs.lantern_card_id("second-job", 1)
        self.assertRegex(second_id, r"^mym[A-Za-z0-9]{5}$")
        self.assertNotEqual(first_id, second_id)

        listed = jobs.lantern_list()
        self.assertEqual({row["jobId"] for row in listed}, {"first-job", "second-job"})
        self.assertTrue(all(row["localId"] for row in listed))
        self.assertTrue(all(row["archiveUrl"].endswith("/archive.7z") for row in listed))
        self.assertEqual(
            {row["jobId"]: row["cardId"] for row in listed},
            {"first-job": first_id, "second-job": second_id},
        )

    def test_published_card_keeps_real_yoto_id(self):
        job, _ = self.box.add_job("published-job", published_id="8Ekr2")
        self.assertEqual(jobs.lantern_card_id("published-job", 1), "8Ekr2")
        self.assertNotIn("lantern", job)
        meta = jobs.lantern_card_meta(job, job["cards"][0])
        self.assertTrue(meta["published"])
        self.assertFalse(meta["localId"])
        self.assertEqual(meta["cardId"], "8Ekr2")
        with self.assertRaises(ValueError):
            jobs.lantern_card_id("published-job", 1, requested_id="abcde")

    def test_requested_id_is_validated_and_persisted(self):
        job, _ = self.box.add_job("requested-job")
        self.assertEqual(
            jobs.lantern_card_id("requested-job", 1, requested_id="abcde"),
            "abcde",
        )
        self.assertEqual(job["lantern"]["ids"]["1"], "abcde")
        self.assertEqual(jobs.lantern_card_id("requested-job", 1), "abcde")
        self.box.add_job("other-requested-job")
        with self.assertRaises(ValueError):
            jobs.lantern_card_id("other-requested-job", 1, requested_id="abcde")
        with self.assertRaises(ValueError):
            jobs.lantern_card_id("requested-job", 1, requested_id="../bad")
        with self.assertRaises(ValueError):
            jobs.lantern_category("requested-job", "radio")
        self.assertEqual(jobs.lantern_category("requested-job"), "stories")
        self.assertEqual(jobs.lantern_category("requested-job", "sfx"), "sfx")
        self.assertEqual(jobs.lantern_category("requested-job"), "sfx")


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.job, self.folder = self.box.add_job(
            "api-job", title="Lantern API Story", author="API Author", icon_tracks=(1,)
        )
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.box.close()

    def _get(self, path, method="GET"):
        request = urllib.request.Request(self.base + path, method=method)
        return urllib.request.urlopen(request, timeout=20)

    def _json(self, path):
        with self._get(path) as response:
            return json.loads(response.read().decode("utf-8"))

    def _error(self, path, expected):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get(path)
        self.assertEqual(ctx.exception.code, expected)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn("error", body)
        return body

    def test_api_lists_stable_ids_and_downloads_valid_archive(self):
        info = self._json("/api/lantern")
        self.assertTrue(info["ok"])
        self.assertEqual(info["format"], "yackorder-archive")
        self.assertEqual(info["categories"], ["stories", "activities", "sfx", "music"])
        self.assertEqual(info["localCardIdPrefix"], "mym")

        listed = self._json("/api/lantern/cards")
        self.assertEqual(len(listed["cards"]), 1)
        row = listed["cards"][0]
        self.assertEqual(row["jobId"], "api-job")
        self.assertEqual(row["title"], "Lantern API Story")
        self.assertRegex(row["cardId"], r"^mym[A-Za-z0-9]{5}$")
        self.assertTrue(row["localId"])
        self.assertEqual(row["trackCount"], 2)
        self.assertEqual(row["archiveUrl"], "/api/lantern/cards/api-job/1/archive.7z")

        meta = self._json("/api/lantern/cards/api-job/1")
        self.assertEqual(meta["cardId"], row["cardId"])
        self.assertEqual(self._json("/api/lantern/cards")["cards"][0]["cardId"], row["cardId"])

        with self._get("/api/lantern/cards/api-job/1/archive.7z?category=music") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "application/x-7z-compressed")
            disposition = response.headers.get("Content-Disposition") or ""
            self.assertIn("attachment;", disposition)
            self.assertIn("filename*=UTF-8''", disposition)
            self.assertIn("music%20-%20Lantern%20API%20Story", disposition)
            data = response.read()
        self.assertEqual(len(data), int(response.headers["Content-Length"]))
        out = self.box.root / "api-download.7z"
        out.write_bytes(data)
        self.assertTrue(out.read_bytes().startswith(b"7z\xbc\xaf'\x1c"))
        root = _extract(out, self.box.root / "api-extract")
        playlist, _mapping, manifest = _verify_manifest_and_map(root)
        self.assertEqual(playlist["cardId"], row["cardId"])
        self.assertEqual(playlist["metadata"]["category"], "music")
        self.assertEqual(manifest["cardId"], row["cardId"])
        self.assertEqual(root.name, "Lantern API Story")
        self.assertEqual(
            self._json("/api/lantern/cards/api-job/1")["category"], "music"
        )

        head = self._get("/api/lantern/cards/api-job/1/archive.7z?category=music", method="HEAD")
        with head:
            self.assertEqual(head.status, 200)
            self.assertGreater(int(head.headers["Content-Length"]), 0)
            self.assertEqual(head.read(), b"")

    def test_api_errors_and_card_id_override(self):
        self._error("/api/lantern/cards/api-job/1/archive.7z?category=radio", 400)
        self._error("/api/lantern/cards/no-such-job/1/archive.7z", 404)
        self._error("/api/lantern/cards/api-job/9", 404)
        self._error("/api/lantern/cards/api-job/1/archive.7z?cardId=../x", 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            request = urllib.request.Request(
                self.base + "/api/lantern/cards", data=b"{}", method="POST",
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(request, timeout=20)
        self.assertEqual(ctx.exception.code, 405)

        with self._get("/api/lantern/cards/api-job/1/archive.7z?cardId=abcde") as response:
            disposition = response.headers.get("Content-Disposition") or ""
            self.assertIn("abcde", disposition)
            data = response.read()
        parsed = urllib.parse.unquote(disposition)
        self.assertIn("[abcde]", parsed)
        self.assertTrue(data.startswith(b"7z\xbc\xaf'\x1c"))
        self.assertEqual(self._json("/api/lantern/cards/api-job/1")["cardId"], "abcde")


if __name__ == "__main__":
    unittest.main(verbosity=2)
