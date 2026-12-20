"""Offline suite for chapter pixel icons.

Icons are 16x16 PNGs stored in the job folder and uploaded to Yoto's display
icon endpoint at publish time. These tests cover validation, the public view
and the in-place update path without touching the network.

Run:  python tests\\test_icons.py
"""

import io
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from PIL import Image

from service import jobs, yoto


def png(size=(16, 16), color=(255, 176, 32, 255), fmt="PNG"):
    buf = io.BytesIO()
    image = Image.new("RGBA", size, color)
    if fmt == "JPEG":
        image = image.convert("RGB")
    image.save(buf, fmt)
    return buf.getvalue()


class Sandbox:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_root = jobs.JOB_ROOT
        jobs.JOB_ROOT = self.root
        self.job = {
            "id": "icon-test",
            "status": "ready",
            "title": "A Book",
            "cards": [
                {
                    "index": 1,
                    "duration": 120,
                    "size": 2000,
                    "tracks": [
                        {"number": 1, "title": "Chapter One", "file": "a.mp3",
                         "sha": "audiohash", "duration": 60, "size": 1000},
                        {"number": 2, "title": "Chapter Two", "file": "b.mp3",
                         "sha": "audiohash2", "duration": 60, "size": 1000},
                    ],
                }
            ],
        }
        (self.root / self.job["id"]).mkdir(parents=True)
        with jobs._lock:
            jobs._jobs[self.job["id"]] = self.job
        jobs._save(self.job)

    def close(self):
        jobs.JOB_ROOT = self._old_root
        with jobs._lock:
            jobs._jobs.pop(self.job["id"], None)
        self.tmp.cleanup()


def with_sandbox(fn):
    def wrapper():
        box = Sandbox()
        try:
            fn(box)
        finally:
            box.close()
    wrapper.__name__ = fn.__name__
    return wrapper


@with_sandbox
def test_save_icon_stores_a_16x16_rgba_png(box):
    view = jobs.save_icon(box.job["id"], 1, 1, png())
    track = view["cards"][0]["tracks"][0]
    assert track["icon"] == "icons/ch-1-1.png", track
    assert track["iconUrl"].startswith("/api/job/icon-test/icon/1/1.png"), track
    path = jobs.icon_path(box.job["id"], 1, 1)
    assert path.is_file()
    image = Image.open(path)
    assert image.size == (16, 16)
    assert image.mode == "RGBA"


@with_sandbox
def test_save_icon_rejects_the_wrong_size(box):
    try:
        jobs.save_icon(box.job["id"], 1, 1, png((32, 32)))
    except ValueError as exc:
        assert "16×16" in str(exc), exc
    else:
        raise AssertionError("a 32x32 icon should be refused")


@with_sandbox
def test_save_icon_rejects_non_png(box):
    try:
        jobs.save_icon(box.job["id"], 1, 1, png(fmt="JPEG"))
    except ValueError as exc:
        assert "PNG" in str(exc), exc
    else:
        raise AssertionError("a JPEG should be refused")


@with_sandbox
def test_replacing_an_icon_invalidates_the_uploaded_id(box):
    jobs.save_icon(box.job["id"], 1, 1, png())
    box.job["cards"][0]["tracks"][0]["iconMediaId"] = "old-media"
    jobs.save_icon(box.job["id"], 1, 1, png(color=(0, 0, 0, 255)))
    assert "iconMediaId" not in box.job["cards"][0]["tracks"][0]


@with_sandbox
def test_remove_icon_clears_the_file_and_fields(box):
    jobs.save_icon(box.job["id"], 1, 2, png())
    view = jobs.remove_icon(box.job["id"], 1, 2)
    track = view["cards"][0]["tracks"][1]
    assert "icon" not in track and "iconUrl" not in track, track
    assert not jobs.icon_path(box.job["id"], 1, 2).exists()


def test_payload_carries_the_icon_on_chapter_and_track():
    cards = [{
        "index": 1,
        "tracks": [{
            "number": 1, "title": "One", "sha": "abc", "duration": 12,
            "size": 1000, "channels": "mono", "format": "opus",
            "iconMediaId": "ICONHASH",
        }],
    }]
    payload = yoto.build_content_payload("Book", cards, {})
    chapter = payload["content"]["chapters"][0]
    assert chapter["display"]["icon16x16"] == "yoto:#ICONHASH", chapter
    assert chapter["tracks"][0]["display"]["icon16x16"] == "yoto:#ICONHASH"


def test_payload_prefers_the_yoto_transcoded_size():
    cards = [{"index": 1, "tracks": [{
        "number": 1, "title": "One", "sha": "abc", "duration": 12,
        "size": 1000000, "yotoFileSize": 400000,
    }]}]
    payload = yoto.build_content_payload("Book", cards, {"size": 1000000})
    track = payload["content"]["chapters"][0]["tracks"][0]
    assert track["fileSize"] == 400000, track
    assert payload["metadata"]["media"]["fileSize"] == 400000


def test_payload_carries_the_cover_art():
    payload = yoto.build_content_payload("Book", [], {}, cover_url="https://cover.example/a.jpg")
    assert payload["metadata"]["cover"]["imageL"] == "https://cover.example/a.jpg", payload


def test_payload_without_icons_has_no_display():
    cards = [{"index": 1, "tracks": [{"number": 1, "title": "One", "sha": "abc"}]}]
    payload = yoto.build_content_payload("Book", cards, {})
    chapter = payload["content"]["chapters"][0]
    assert "display" not in chapter
    assert "display" not in chapter["tracks"][0]


class FakeClient:
    def __init__(self):
        self.icons = []
        self.covers = []
        self.uploads = []
        self.payloads = []

    def upload_icon(self, path, name=""):
        self.icons.append(Path(path).name)
        return "ICONHASH"

    def upload_cover(self, path, cover_type="myo"):
        self.covers.append(Path(path).name)
        return "https://cover.example/test.jpg"

    def upload_track(self, path, on_progress=None, should_stop=None):
        self.uploads.append(Path(path).name)
        return {"sha": "newhash", "channels": "mono", "duration": 1}

    def create_content(self, payload):
        self.payloads.append(payload)
        return {"content": {"contentId": "abc12"}}

    def find_card_id(self, title):
        # The publish path looks up the five-character card id when an older
        # job stored only the twenty-six-character content id.
        return "abc12"


@with_sandbox
def test_published_card_updates_in_place_and_skips_reupload(box):
    jobs.save_icon(box.job["id"], 1, 1, png())
    card = box.job["cards"][0]
    card["contentId"] = "abc12"
    box.job["status"] = "publishing"

    fake = FakeClient()
    old = jobs.yoto.YotoClient
    jobs.yoto.YotoClient = lambda: fake
    try:
        jobs._publish_worker(box.job["id"], [card])
    finally:
        jobs.yoto.YotoClient = old

    assert fake.uploads == [], fake.uploads          # audio already on Yoto
    assert fake.icons == ["ch-1-1.png"], fake.icons
    payload = fake.payloads[0]
    assert payload["cardId"] == "abc12", payload
    assert payload["content"]["chapters"][0]["display"]["icon16x16"] == "yoto:#ICONHASH"
    assert box.job["status"] == "published"


@with_sandbox
def test_card_id_alone_is_enough_to_update_in_place(box):
    card = box.job["cards"][0]
    card["cardId"] = "abc12"          # no contentId stored by the old job
    box.job["status"] = "publishing"

    fake = FakeClient()
    old = jobs.yoto.YotoClient
    jobs.yoto.YotoClient = lambda: fake
    try:
        jobs._publish_worker(box.job["id"], [card])
    finally:
        jobs.yoto.YotoClient = old

    assert fake.uploads == [], fake.uploads
    assert fake.payloads[0]["cardId"] == "abc12"
    assert box.job["status"] == "published", box.job.get("error")


@with_sandbox
def test_cover_art_is_sent_with_the_card(box):
    from PIL import Image
    Image.new("RGB", (8, 8), "white").save(box.root / box.job["id"] / "cover.jpg", "JPEG")
    card = box.job["cards"][0]
    card["contentId"] = "abc12"
    box.job["status"] = "publishing"

    fake = FakeClient()
    old = jobs.yoto.YotoClient
    jobs.yoto.YotoClient = lambda: fake
    try:
        jobs._publish_worker(box.job["id"], [card])
    finally:
        jobs.yoto.YotoClient = old

    assert fake.covers == ["cover.jpg"], fake.covers
    assert fake.payloads[0]["metadata"]["cover"]["imageL"] == "https://cover.example/test.jpg"


@with_sandbox
def test_cover_failure_does_not_block_publishing(box):
    from PIL import Image
    Image.new("RGB", (8, 8), "white").save(box.root / box.job["id"] / "cover.jpg", "JPEG")
    card = box.job["cards"][0]
    card["contentId"] = "abc12"
    box.job["status"] = "publishing"

    fake = FakeClient()
    def boom(path, cover_type="myo"):
        raise yoto.YotoError("image endpoint down")
    fake.upload_cover = boom
    old = jobs.yoto.YotoClient
    jobs.yoto.YotoClient = lambda: fake
    try:
        jobs._publish_worker(box.job["id"], [card])
    finally:
        jobs.yoto.YotoClient = old

    assert box.job["status"] == "published", box.job.get("error")
    assert "cover" not in fake.payloads[0]["metadata"]


if __name__ == "__main__":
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
