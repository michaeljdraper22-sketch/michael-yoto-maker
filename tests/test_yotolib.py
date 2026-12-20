"""Offline suite for the Yoto library screen.

The network is replaced wholesale: `_call`, `_raw_card` and `_client` are
swapped for recorders, so no request ever reaches Yoto and no real card can
be changed.

Run:  python tests\\test_yotolib.py
"""

import copy
import io
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import yotolib, yoto

RAW = {
    "cardId": "6l3ew",
    "title": "Dr. Seuss: 24 Stories",
    "userId": "auth0|nobody",
    "createdAt": "2026-12-04T09:50:41.005Z",
    "updatedAt": "2026-12-07T07:53:44.428Z",
    "content": {
        "chapters": [
            {"key": "ch-1-1", "title": "ABC", "display": {"icon16x16": "yoto:#abc"},
             "tracks": [{"key": "tr-1-1", "title": "ABC", "duration": 300}]},
            {"key": "ch-1-2", "title": "Fox in Socks",
             "tracks": [{"key": "tr-1-2", "title": "Fox in Socks", "duration": 420}]},
        ]
    },
    "metadata": {
        "authors": ["Dr. Seuss"],
        "cover": {"imageL": "https://card-content.example/cover.jpg"},
        "media": {"duration": 720, "fileSize": 1200},
    },
}


class Recorder:
    def __init__(self, mine=None):
        self.calls = []
        self.mine = mine if mine is not None else {"cards": [copy.deepcopy(RAW)]}

    def __call__(self, method, path, client=None, **kwargs):
        self.calls.append((method, path, kwargs))
        if method == "GET" and path == "/content/mine":
            return copy.deepcopy(self.mine)
        return {}

    def raw(self, card_id, client=None):
        return copy.deepcopy(RAW)


class FakeClient:
    def __init__(self):
        self.icons = []

    def upload_icon_bytes(self, data, name=""):
        self.icons.append((len(data), name))
        return "NEWICON"


class Sandbox:
    def __init__(self, mine=None):
        self.old = (yotolib._call, yotolib._raw_card, yotolib._client,
                    yotolib._cache, yotolib._icon_cache, yotolib._icon_bytes)
        self.rec = Recorder(mine)
        self.client = FakeClient()
        yotolib._call = self.rec
        yotolib._raw_card = self.rec.raw
        yotolib._client = lambda: self.client
        yotolib._cache = {"at": 0.0, "cards": []}
        yotolib._icon_cache = {"at": 0.0, "map": {}}
        yotolib._icon_bytes = {}

    def close(self):
        (yotolib._call, yotolib._raw_card, yotolib._client,
         yotolib._cache, yotolib._icon_cache, yotolib._icon_bytes) = self.old


def with_sandbox(fn):
    def wrapper():
        box = Sandbox()
        try:
            fn(box)
        finally:
            box.close()
    wrapper.__name__ = fn.__name__
    return wrapper


def test_describe_keeps_human_fields_only():
    card = yotolib.describe(RAW)
    assert card["cardId"] == "6l3ew"
    assert card["title"].startswith("Dr. Seuss")
    assert card["author"] == "Dr. Seuss"
    assert card["cover"].endswith("cover.jpg")
    assert card["duration"] == 720
    assert "metadata" not in card and "content" not in card and "userId" not in card


def test_deleted_cards_are_not_listed():
    box = Sandbox(mine={"cards": [copy.deepcopy(RAW), {"cardId": "x", "deleted": True}]})
    try:
        cards = yotolib.list_cards(force=True)
        assert [c["cardId"] for c in cards] == ["6l3ew"]
    finally:
        box.close()


def test_list_is_newest_first_and_cached():
    older = copy.deepcopy(RAW)
    older["cardId"] = "older"
    older["updatedAt"] = "2020-01-01T00:00:00.000Z"
    box = Sandbox(mine={"cards": [older, copy.deepcopy(RAW)]})
    try:
        cards = yotolib.list_cards(force=True)
        assert [c["cardId"] for c in cards] == ["6l3ew", "older"]
        before = len(box.rec.calls)
        yotolib.list_cards()
        assert len(box.rec.calls) == before, "second call should hit the cache"
    finally:
        box.close()


def test_chapters_carry_icons_and_durations():
    rows = yotolib._chapters(RAW)
    assert rows[0]["title"] == "ABC"
    assert rows[0]["icon"] == "yoto:#abc"
    assert rows[0]["duration"] == 300
    assert rows[0]["tracks"] == 1
    assert rows[1]["icon"] == ""


@with_sandbox
def test_update_meta_posts_the_full_card_with_card_id(box):
    view = yotolib.update_meta("6l3ew", title="  New   Title ", author="Test Author")
    posts = [c for c in box.rec.calls if c[0] == "POST"]
    assert posts, "update never posted"
    payload = posts[-1][2]["json"]
    assert payload["cardId"] == "6l3ew"
    assert payload["title"] == "New Title"
    assert payload["metadata"]["authors"] == ["Test Author"]
    assert payload["content"]["chapters"] == RAW["content"]["chapters"]
    assert "userId" not in payload and "updatedAt" not in payload
    assert view["card"]["title"] == "Dr. Seuss: 24 Stories"


@with_sandbox
def test_empty_title_is_rejected(box):
    try:
        yotolib.update_meta("6l3ew", title="   ")
    except ValueError:
        pass
    else:
        raise AssertionError("an empty title was accepted")
    assert not [c for c in box.rec.calls if c[0] == "POST"]


@with_sandbox
def test_delete_uses_the_card_id(box):
    yotolib.delete_card("6l3ew")
    assert ("DELETE", "/content/6l3ew", {}) in box.rec.calls


def test_cover_is_cropped_to_yoto_myo_size():
    from PIL import Image

    source = Image.new("RGB", (600, 600), (10, 20, 30))
    out = io.BytesIO()
    source.save(out, "PNG")
    jpeg = yotolib._cover_bytes(out.getvalue())
    view = Image.open(io.BytesIO(jpeg))
    assert view.size == (520, 400)
    assert view.format == "JPEG"


def test_junk_cover_is_rejected():
    try:
        yotolib._cover_bytes(b"not an image")
    except ValueError:
        pass
    else:
        raise AssertionError("junk was accepted as a cover")


def test_scope_403_becomes_a_reconnect_message():
    class Denied:
        def call(self, method, path, **kwargs):
            raise yoto.YotoError(
                "GET /content/6l3ew failed (403): required scope(s): 'user:content:view'")

    old = yotolib._client
    yotolib._client = lambda: Denied()
    try:
        try:
            yotolib.get_card("6l3ew")
        except yotolib.NeedsScope as exc:
            assert "Reconnect" in str(exc)
        else:
            raise AssertionError("a scope 403 was not classified")
    finally:
        yotolib._client = old


def _icon_png(size=(16, 16), fmt="PNG"):
    from PIL import Image

    image = Image.new("RGBA", size, (255, 176, 32, 255))
    if fmt == "JPEG":
        image = image.convert("RGB")
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


def test_icon_ids_and_proxy_paths():
    assert yotolib._icon_id("yoto:#abc123") == "abc123"
    assert yotolib._icon_id("https://media.example/icons/abc123") == "abc123"
    assert yotolib._icon_id("abc123") == "abc123"
    assert yotolib.icon_proxy_url("yoto:#abc123") == "/api/yoto/icon/abc123.png"
    assert yotolib.icon_proxy_url("") == ""


def test_icon_png_accepts_exactly_16x16_and_rejects_the_rest():
    png = yotolib._icon_png(_icon_png())
    assert png.startswith(b"\x89PNG")
    for bad in (_icon_png((32, 32)), _icon_png(fmt="JPEG"), b"nonsense"):
        try:
            yotolib._icon_png(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("a bad icon was accepted")


def test_chapters_expose_a_same_origin_icon_url():
    rows = yotolib._chapters(RAW)
    assert rows[0]["icon"] == "yoto:#abc"
    assert rows[0]["iconUrl"] == "/api/yoto/icon/abc.png"
    assert rows[1]["iconUrl"] == ""


@with_sandbox
def test_set_icon_uploads_and_posts_it_on_the_chapter_and_track(box):
    yotolib.set_icon("6l3ew", "ch-1-1", _icon_png())
    assert box.client.icons and box.client.icons[0][0] > 50
    posts = [c for c in box.rec.calls if c[0] == "POST"]
    assert posts, "the card was never updated"
    payload = posts[-1][2]["json"]
    chapter = payload["content"]["chapters"][0]
    assert chapter["key"] == "ch-1-1"
    assert chapter["display"]["icon16x16"] == "yoto:#NEWICON"
    assert chapter["tracks"][0]["display"]["icon16x16"] == "yoto:#NEWICON"
    # The other chapter is untouched.
    assert "display" not in payload["content"]["chapters"][1]


@with_sandbox
def test_set_icon_refuses_a_chapter_that_is_gone(box):
    try:
        yotolib.set_icon("6l3ew", "ch-does-not-exist", _icon_png())
    except ValueError as exc:
        assert "chapter" in str(exc).lower()
    else:
        raise AssertionError("a missing chapter was accepted")
    assert box.client.icons == [], "an icon was uploaded for a dead chapter"
    assert not [c for c in box.rec.calls if c[0] == "POST"]


@with_sandbox
def test_design_builds_a_front_and_back_from_the_live_card(box):
    result = yotolib.design("6l3ew")
    assert result["title"] == "Dr. Seuss: 24 Stories"
    assert len(result["designs"]) == 1
    design = result["designs"][0]
    cover = [l for l in design["front"] if l.get("type") == "image"]
    assert cover and cover[0]["src"] == "/api/yoto/card/6l3ew/cover.jpg"
    back_text = " ".join(l.get("text", "") for l in design["back"])
    assert "1. ABC" in back_text
    assert "2. Fox in Socks" in back_text
    assert "SOURCE: YOTO LIBRARY" in back_text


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
