"""Offline suite for the icon review library.

The review view reads the icon foundry's staged files (icons, picks, briefs,
digests, picture-book page manifests). These tests build a tiny iconlib in a
temp folder and cover code assignment, source detail, page lookup and safety.

Run:  python tests\\test_icon_review.py
"""

import io
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from PIL import Image

from service import iconreview


def png(seed=0):
    buf = io.BytesIO()
    image = Image.new("RGBA", (16, 16), ((seed * 37) % 255, (seed * 71) % 255, 120, 255))
    image.save(buf, "PNG")
    return buf.getvalue()


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), (220, 180, 90)).save(buf, "JPEG")
    return buf.getvalue()


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def write_book(root: Path, job: str, *, title: str, author: str = "",
               tracks: dict | None = None, cloud: bool = False):
    """Write a job.json plus its icon PNGs."""
    tracks = tracks or {}
    job_rec = {
        "id": job,
        "title": title,
        "author": author,
        "status": "published",
        "source": "yoto" if cloud else "epic",
    }
    if cloud:
        job_rec["chapters"] = [
            {"index": number, "title": row["title"]} for number, row in sorted(tracks.items())
        ]
    else:
        job_rec["cards"] = [{
            "index": 1,
            "tracks": [
                {"number": number, "title": row["title"]} for number, row in sorted(tracks.items())
            ],
        }]
    jobs_dir = "cloud-jobs" if cloud else "jobs"
    write_json(root.parent / jobs_dir / job / "job.json", job_rec)
    for number in tracks:
        path = root / "icons" / job / f"track-{number}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png(number))


class Sandbox:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "iconlib"
        self.root.mkdir()
        self._old_env = {
            key: os.environ.get(key)
            for key in ("ICON_REVIEW_DATA", "ICON_FOUNDRY_DATA", "YOTO_JOBS_ROOT")
        }
        os.environ["ICON_REVIEW_DATA"] = str(self.root)
        os.environ["YOTO_JOBS_ROOT"] = str(self.base / "jobs")
        os.environ.pop("ICON_FOUNDRY_DATA", None)

        # Chapter book with two icons and a full brief/digest.
        write_book(self.root, "amber-brown", title="Amber Brown", author="Paula Danzinger",
                   tracks={1: {"title": "Get Ready for 2nd Grade"},
                           2: {"title": "It's a Fair Day"}})
        write_json(self.root / "icons" / "amber-brown" / "picks.json", {
            "1": {"track": 1, "source": "cast", "design": "amber_wave",
                  "subject": "Amber, curly brown bob, tan bear-shaped backpack",
                  "main_idea": "Amber heads to second grade, waving",
                  "text": "Amber waved with her bear backpack on.",
                  "qc": {"pass": True}},
            "2": {"track": 2, "source": "cast", "design": "amber_fair",
                  "subject": "Amber at the fair", "main_idea": "Amber at the fair",
                  "text": "", "qc": {"pass": True}},
        })
        write_json(self.root / "analysis" / "amber-brown" / "briefs-chapters.json", {
            "1": {"main_idea": "Amber heads to second grade, waving",
                  "key_element": {"label": "Amber waving with her bear-shaped backpack",
                                  "evidence": "Amber setting off with her backpack"},
                  "icon_brief": {"subject": "Amber, curly brown bob, tan bear-shaped backpack",
                                 "action": "waving happily, stepping forward",
                                 "props": ["bear-shaped backpack"], "avoid": ["text"]},
                  "why": "Named character plus a unique bear backpack makes a bold silhouette",
                  "alternates": ["bear-shaped backpack alone"]},
            "2": {"main_idea": "Amber at the fair", "why": "Second chapter moment",
                  "icon_brief": {"subject": "Amber at the fair", "action": "holding a ticket"}},
        })
        write_json(self.root / "analysis" / "amber-brown" / "chapter-digests.json", {
            "1": {"summary": "Amber is nervous and excited about second grade.",
                  "best_moment": "Amber shows off her bear backpack.",
                  "setting": "Home in the morning", "key_events": ["Amber packs her bag."]},
        })

        # Picture book with one skipped track, one real icon and a page JPEG.
        write_book(self.root, "cat-ninja", title="Cat Ninja: Wanted! Book 1",
                   author="Matthew Cody",
                   tracks={1: {"title": "Page 1"}, 3: {"title": "Page 3"}})
        page = self.root / "pages" / "77522" / "spine-02.jpg"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_bytes(jpeg())
        write_json(self.root / "pages" / "cat-ninja" / "manifest.json", {
            "job": "cat-ninja",
            "title": "Cat Ninja: Wanted! Book 1",
            "books": {"77522": {"book_id": "77522", "title": "Cat Ninja: Wanted! Book 1",
                                 "items": []}},
            "tracks": [
                {"track": 1, "book_id": "77522", "spine": 0,
                 "page_image": str(self.root / "pages" / "77522" / "spine-00.jpg"),
                 "title": "Page 1"},
                {"track": 3, "book_id": "77522", "spine": 2,
                 "page_image": str(page), "title": "Page 3"},
            ],
        })
        write_json(self.root / "icons" / "cat-ninja" / "picks.json", {
            "1": {"track": 1, "source": "skip", "reason": "cover"},
            "3": {"track": 3, "source": "cast", "design": "fury_roach",
                  "subject": "Fury Roach, giant brown cockroach villain",
                  "main_idea": "Fury Roach boasts of vengeance on a rooftop",
                  "text": "I, Fury Roach, have come to exact vengeance!",
                  "qc": {"pass": True}},
        })
        write_json(self.root / "analysis" / "cat-ninja" / "briefs-rtm.json", {
            "1": {"track": 1, "skip": True, "skip_reason": "cover", "main_idea": ""},
            "3": {"main_idea": "Fury Roach boasts of vengeance on a rooftop",
                  "key_element": {"label": "Fury Roach's grinning face",
                                  "evidence": "I, Fury Roach, have come to exact vengeance"},
                  "icon_brief": {"subject": "Fury Roach", "action": "leering forward",
                                 "props": ["antennae"]},
                  "why": "The villain's grinning face is the page's boldest shape"},
        })

        # Cloud-only job (titles live in "chapters", not "cards").
        write_book(self.root, "cloud-zz", title="Zebra Tales", cloud=True,
                   tracks={1: {"title": "The Striped Hill"}})
        write_json(self.root / "icons" / "cloud-zz" / "picks.json", {
            "1": {"track": 1, "source": "cast", "subject": "A zebra on a hill",
                  "main_idea": "A zebra climbs the hill", "text": ""},
        })
        write_json(self.root / "analysis" / "cloud-zz" / "briefs-chapters.json", {
            "1": {"main_idea": "A zebra climbs the hill",
                  "why": "Clear silhouette", "icon_brief": {"subject": "Zebra"}},
        })
        iconreview.index(self.root, fresh=True)

    def close(self):
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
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
def test_index_assigns_sequential_letter_number_codes(box):
    data = iconreview.index(box.root, fresh=True)
    assert data["available"] is True
    assert data["totals"] == {"books": 3, "icons": 4, "pageBooks": 1, "pageIcons": 1}, data["totals"]
    books = {b["job"]: b for b in data["books"]}
    assert [b["code"] for b in data["books"]] == ["a", "b", "c"], data["books"]
    assert books["amber-brown"]["code"] == "a" and books["amber-brown"]["iconCount"] == 2
    assert books["cat-ninja"]["code"] == "b" and books["cat-ninja"]["hasPages"] is True
    assert books["cat-ninja"]["pageCount"] == 1
    assert books["cloud-zz"]["code"] == "c" and books["cloud-zz"]["hasPages"] is False
    saved = json.loads((box.root / "icon-codes.json").read_text(encoding="utf-8"))
    assert saved["books"] == {"amber-brown": "a", "cat-ninja": "b", "cloud-zz": "c"}


@with_sandbox
def test_codes_stay_stable_when_a_new_book_sorts_first(box):
    write_book(box.root, "aardvark", title="Aardvark Adventures",
               tracks={1: {"title": "One"}})
    write_json(box.root / "icons" / "aardvark" / "picks.json", {
        "1": {"track": 1, "source": "cast", "subject": "Aardvark", "main_idea": "Hello"},
    })
    data = iconreview.index(box.root, fresh=True)
    codes = {b["job"]: b["code"] for b in data["books"]}
    assert codes["amber-brown"] == "a", codes
    assert codes["cat-ninja"] == "b", codes
    assert codes["cloud-zz"] == "c", codes
    assert codes["aardvark"] == "d", codes


@with_sandbox
def test_chapter_book_detail_carries_summary_and_reason(box):
    data = iconreview.book("amber-brown", box.root)
    assert data["code"] == "a" and data["iconCount"] == 2 and data["sourceKind"] == "chapters"
    first = data["icons"][0]
    assert first["code"] == "a1" and first["number"] == 1 and first["track"] == 1
    assert first["title"] == "Get Ready for 2nd Grade"
    assert first["sourceKind"] == "chapter" and "pageUrl" not in first
    assert first["mainIdea"] == "Amber heads to second grade, waving"
    assert first["subject"].startswith("Amber, curly brown bob")
    assert first["action"] == "waving happily, stepping forward"
    assert "bear-shaped backpack" in first["props"]
    assert first["keyLabel"] == "Amber waving with her bear-shaped backpack"
    assert first["why"].startswith("Named character plus a unique bear backpack")
    assert first["alternates"] == ["bear-shaped backpack alone"]
    assert first["text"] == "Amber waved with her bear backpack on."
    assert first["summary"] == "Amber is nervous and excited about second grade."
    assert first["bestMoment"] == "Amber shows off her bear backpack."
    assert first["qcPass"] is True
    second = data["icons"][1]
    assert second["code"] == "a2" and second["number"] == 2 and second["track"] == 2
    assert second["why"] == "Second chapter moment"


@with_sandbox
def test_page_book_detail_maps_page_image_and_hides_skips(box):
    data = iconreview.book("cat-ninja", box.root)
    assert data["code"] == "b" and data["iconCount"] == 1 and data["pageCount"] == 1
    assert data["sourceKind"] == "pages"
    assert [icon["code"] for icon in data["icons"]] == ["b1"]
    icon = data["icons"][0]
    assert icon["track"] == 3, icon
    assert icon["sourceKind"] == "page"
    assert icon["pageUrl"] == "/api/icons/library/page/cat-ninja/3"
    assert icon["pageFile"] == "spine-02.jpg"
    assert icon["pageTitle"] == "Page 3"
    assert icon["pageBookTitle"] == "Cat Ninja: Wanted! Book 1"
    assert icon["why"].startswith("The villain's grinning face")
    assert icon["text"].startswith("I, Fury Roach")
    assert icon["mainIdea"] == "Fury Roach boasts of vengeance on a rooftop"


@with_sandbox
def test_cloud_book_uses_chapter_titles(box):
    data = iconreview.book("cloud-zz", box.root)
    assert data["title"] == "Zebra Tales"
    assert data["icons"][0]["title"] == "The Striped Hill"
    assert data["icons"][0]["code"] == "c1"


@with_sandbox
def test_icon_and_page_files_resolve_safely(box):
    icon = iconreview.icon_file("amber-brown", 1, box.root)
    assert icon.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    page, content_type = iconreview.page_file("cat-ninja", 3, box.root)
    assert page.name == "spine-02.jpg" and content_type == "image/jpeg"
    for call in (
        lambda: iconreview.icon_file("amber-brown", 9, box.root),
        lambda: iconreview.icon_file("../jobs", 1, box.root),
        lambda: iconreview.icon_file("amber-brown", 0, box.root),
        lambda: iconreview.page_file("cat-ninja", 1, box.root),
        lambda: iconreview.page_file("amber-brown", 1, box.root),
    ):
        try:
            call()
        except iconreview.NotFound:
            pass
        else:
            raise AssertionError("expected NotFound")


@with_sandbox
def test_unknown_book_is_not_found(box):
    for job in ("no-such-book", "..", "a/b"):
        try:
            iconreview.book(job, box.root)
        except iconreview.NotFound:
            pass
        else:
            raise AssertionError("expected NotFound for %r" % job)


@with_sandbox
def test_page_outside_iconlib_is_never_served(box):
    secret = box.base / "secret.jpg"
    secret.write_bytes(jpeg())
    manifest_path = box.root / "pages" / "cat-ninja" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tracks"][1]["page_image"] = str(secret)
    write_json(manifest_path, manifest)
    data = iconreview.book("cat-ninja", box.root)
    icon = data["icons"][0]
    assert icon["sourceKind"] == "chapter" and "pageUrl" not in icon, icon
    try:
        iconreview.page_file("cat-ninja", 3, box.root)
    except iconreview.NotFound:
        pass
    else:
        raise AssertionError("a page outside the pages folder must not be served")


def test_index_without_a_library_reports_unavailable():
    with tempfile.TemporaryDirectory() as tmp:
        data = iconreview.index(Path(tmp) / "missing", fresh=True)
        assert data["available"] is False
        assert data["books"] == []
        assert data["totals"]["books"] == 0


@with_sandbox
def test_gallery_returns_every_icon_in_one_payload(box):
    data = iconreview.gallery(box.root)
    assert data["available"] is True
    assert data["totals"] == {"books": 3, "icons": 4}, data["totals"]
    books = {b["job"]: b for b in data["books"]}
    amber = books["amber-brown"]
    assert amber["code"] == "a" and amber["iconCount"] == 2
    assert [i["code"] for i in amber["icons"]] == ["a1", "a2"]
    first = amber["icons"][0]
    assert first["job"] == "amber-brown" and first["bookCode"] == "a"
    assert first["bookTitle"] == "Amber Brown"
    assert first["iconUrl"] == "/api/icons/library/icon/amber-brown/1.png"
    assert first["mainIdea"] == "Amber heads to second grade, waving"
    assert first["sourceKind"] == "chapter" and first["qcPass"] is True

    cat = books["cat-ninja"]
    assert [i["code"] for i in cat["icons"]] == ["b1"]   # skipped cover omitted
    cat_icon = cat["icons"][0]
    assert cat_icon["track"] == 3 and cat_icon["sourceKind"] == "page"
    assert cat_icon["iconUrl"] == "/api/icons/library/icon/cat-ninja/3.png"
    assert sum(len(b["icons"]) for b in data["books"]) == 4


def write_review(root: Path, batch: str = "demo"):
    folder = root / f"review-{batch}"
    assets = folder / "assets" / "a1"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "original.png").write_bytes(png(1))
    (assets / "a.png").write_bytes(png(2))
    (assets / "b.png").write_bytes(png(3))
    write_json(folder / "review.json", {
        "id": batch,
        "title": "First 100 — potential changes",
        "subtitle": "Original + alternatives",
        "note": "Staged only",
        "items": [{
            "code": "a1", "job": "amber-brown", "track": 1, "bookCode": "a",
            "bookTitle": "Amber Brown", "chapterTitle": "Chapter 1",
            "mainIdea": "Amber waves with her bear backpack",
            "context": {"summary": "Amber heads to second grade.", "keyEvents": ["Amber waves."]},
            "original": {"what": "Amber waving", "why": "Key beat", "review": "A little muddy.",
                         "source": "cast", "design": "amber_wave", "icon": "assets/a1/original.png"},
            "candidates": [
                {"id": "a", "letter": "A", "label": "Amber waving", "what": "Bigger wave", "why": "Clearer", "recommended": True},
                {"id": "b", "letter": "B", "label": "Bear backpack", "what": "Backpack alone", "why": "Object"},
                {"id": "c", "letter": "C", "label": "Missing asset", "what": "No PNG on disk"},
            ],
        }],
    })


@with_sandbox
def test_review_batches_lists_items_with_same_origin_icon_urls(box):
    write_review(box.root)
    data = iconreview.review_batches(box.root)
    assert data["available"] is True and len(data["batches"]) == 1
    batch = data["batches"][0]
    assert batch["id"] == "demo" and batch["itemCount"] == 1
    item = batch["items"][0]
    assert item["code"] == "a1" and item["mainIdea"].startswith("Amber waves")
    assert item["context"]["summary"] == "Amber heads to second grade."
    assert item["original"]["iconUrl"] == "/api/icons/library/review/demo/a1/original.png"
    assert item["original"]["review"] == "A little muddy."
    # Candidate C has no PNG on disk, so it is dropped; A and B survive.
    assert [c["id"] for c in item["candidates"]] == ["a", "b"]
    assert item["candidates"][0]["recommended"] is True
    assert item["candidates"][0]["iconUrl"] == "/api/icons/library/review/demo/a1/a.png"
    assert "/assets/" not in json.dumps(item["candidates"]), "server paths must not leak"
    assert batch["decisions"] == {}


@with_sandbox
def test_review_decisions_save_and_reload_with_validation(box):
    write_review(box.root)
    saved = iconreview.save_review_decision("demo", {
        "code": "a1", "winner": "b", "status": "rework",
        "note": "  Too muddy at 16px; keep the wave.  ",
    }, box.root)
    assert saved["ok"] is True
    assert saved["decision"]["winner"] == "b"
    assert saved["decision"]["status"] == "rework"
    assert saved["decision"]["note"] == "Too muddy at 16px; keep the wave."
    assert saved["decision"]["updated"] > 0

    batches = iconreview.review_batches(box.root)["batches"]
    assert batches[0]["decisions"]["a1"]["winner"] == "b"
    assert batches[0]["decisions"]["a1"]["status"] == "rework"

    # Accepting without an explicit winner accepts the original.
    accepted = iconreview.save_review_decision("demo", {
        "code": "a1", "status": "accepted", "note": "",
    }, box.root)
    assert accepted["decision"]["winner"] == "original"
    assert accepted["decision"]["status"] == "accepted"

    # A bare pending record clears the item completely.
    cleared = iconreview.save_review_decision("demo", {
        "code": "a1", "winner": "", "status": "pending", "note": "",
    }, box.root)
    assert cleared["decision"] is None
    assert iconreview.review_batches(box.root)["batches"][0]["decisions"] == {}

    for payload, exc_type in (
        ({"code": "a1", "winner": "z"}, iconreview.ReviewError),
        ({"code": "a1", "status": "bogus"}, iconreview.ReviewError),
        ({"code": "a1", "note": ["not", "text"]}, iconreview.ReviewError),
        ({"code": "z9", "status": "accepted"}, iconreview.NotFound),
    ):
        try:
            iconreview.save_review_decision("demo", payload, box.root)
        except exc_type:
            pass
        else:
            raise AssertionError("expected %s for %r" % (exc_type.__name__, payload))
    try:
        iconreview.save_review_decision("nope", {"code": "a1"}, box.root)
    except iconreview.NotFound:
        pass
    else:
        raise AssertionError("expected NotFound for an unknown batch")


@with_sandbox
def test_review_asset_resolves_only_known_batch_code_and_slot(box):
    write_review(box.root)
    original = iconreview.review_asset("demo", "a1", "original", box.root)
    assert original.name == "original.png" and original.read_bytes()[:4] == b"\x89PNG"
    actual = iconreview.review_asset("demo", "a1", "a", box.root)
    assert actual.name == "a.png"
    for bad in (
        ("demo", "a1", "c"),          # missing PNG
        ("demo", "z9", "a"),          # unknown code
        ("nope", "a1", "a"),          # unknown batch
        ("demo", "../a1", "a"),       # code regex
        ("demo", "a1", "original2"),  # slot whitelist
    ):
        try:
            iconreview.review_asset(bad[0], bad[1], bad[2], box.root)
        except iconreview.NotFound:
            pass
        else:
            raise AssertionError("expected NotFound for %r" % (bad,))


def test_review_batches_without_reviews_is_unavailable():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        data = iconreview.review_batches(root)
        assert data == {"available": False, "batches": []}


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
