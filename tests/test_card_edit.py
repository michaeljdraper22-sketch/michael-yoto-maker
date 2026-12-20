"""Offline suite for editing a local card before publishing.

Covers rename, chapter title, cover upload and the generated cover. Every
write goes to a temp job root; the real library is never touched.

Run:  python tests\\test_card_edit.py
"""

import io
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import jobs


class Sandbox:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="yoto-test-edit-")
        self.root = Path(self.tmp.name)
        self._old_root = jobs.JOB_ROOT
        jobs.JOB_ROOT = self.root
        self.tracks = [
            {"number": 1, "title": "Chapter One", "file": "0001.mp3",
             "duration": 60, "size": 1000, "format": "mp3"},
            {"number": 2, "title": "Chapter Two", "file": "0002.mp3",
             "duration": 90, "size": 1500, "format": "mp3"},
        ]
        self.job = {
            "id": "edit-test",
            "created": "2026-01-01T00:00:00Z",
            "updated": "2026-01-01T00:00:00Z",
            "status": "ready",
            "stage": "Ready to publish",
            "progress": 1.0,
            "title": "An Old Title",
            "author": "An Author",
            "source": "local",
            "cover": "",
            "coverStamp": 0,
            "tracks": self.tracks,
            "cards": [{"index": 1, "duration": 150, "size": 2500,
                       "tracks": self.tracks}],
            "yoto": {},
        }
        self.folder = self.root / self.job["id"]
        (self.folder / "audio").mkdir(parents=True)
        with jobs._lock:
            jobs._jobs[self.job["id"]] = self.job
        jobs._save(self.job)

    def close(self):
        with jobs._lock:
            jobs._jobs.pop(self.job["id"], None)
        jobs.JOB_ROOT = self._old_root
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


def _png(size=(600, 400), color=(220, 40, 40)):
    from PIL import Image

    image = Image.new("RGB", size, color)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@with_sandbox
def test_rename_card(box):
    view = jobs.update_meta(box.job["id"], title="  The  New   Title ", author="A. Person")
    assert view["title"] == "The New Title"
    assert view["author"] == "A. Person"
    assert box.job["title"] == "The New Title"


@with_sandbox
def test_empty_title_is_rejected(box):
    try:
        jobs.update_meta(box.job["id"], title="   ")
    except ValueError as exc:
        assert "title" in str(exc).lower()
    else:
        raise AssertionError("an empty title was accepted")
    assert box.job["title"] == "An Old Title"


@with_sandbox
def test_rename_chapter_updates_the_card_too(box):
    view = jobs.rename_track(box.job["id"], 1, 2, "The Second Story")
    assert box.tracks[1]["title"] == "The Second Story"
    assert view["cards"][0]["tracks"][1]["title"] == "The Second Story"
    # The same dict is shared, so publishing sees the new title.
    assert box.job["tracks"][1] is box.job["cards"][0]["tracks"][1]


@with_sandbox
def test_save_cover_crops_square_and_bumps_the_stamp(box):
    view = jobs.save_cover(box.job["id"], _png((600, 400)))
    cover = box.folder / "cover.jpg"
    assert cover.is_file()
    from PIL import Image

    with Image.open(cover) as image:
        assert image.size == (1000, 1000)
        assert image.format == "JPEG"
    assert view["coverUrl"].startswith("/api/job/edit-test/cover.jpg?v=")
    assert box.job["coverStamp"] > 0
    assert box.job["cover"] == "cover.jpg"


@with_sandbox
def test_new_cover_clears_the_uploaded_media_url(box):
    box.job["coverMediaUrl"] = "https://card-content.example/old.jpg"
    jobs.save_cover(box.job["id"], _png((300, 300)))
    assert "coverMediaUrl" not in box.job


@with_sandbox
def test_bad_cover_is_rejected_without_touching_the_old_one(box):
    jobs.save_cover(box.job["id"], _png((300, 300)))
    before = (box.folder / "cover.jpg").read_bytes()
    try:
        jobs.save_cover(box.job["id"], b"not an image")
    except ValueError:
        pass
    else:
        raise AssertionError("junk was accepted as a cover")
    assert (box.folder / "cover.jpg").read_bytes() == before


@with_sandbox
def test_generate_cover_writes_a_new_jpeg(box):
    view = jobs.generate_cover(box.job["id"])
    cover = box.folder / "cover.jpg"
    assert cover.is_file() and cover.stat().st_size > 1000
    assert view["coverUrl"]
    assert box.job["coverStamp"] > 0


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
