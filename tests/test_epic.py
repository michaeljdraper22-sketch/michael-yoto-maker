"""Offline suite for service/epic.py — search rows, chapter mapping and the
playlist URL. No network: the search/audio/spine replies are canned fixtures.

Run:  python tests\\test_epic.py
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import epic


class FakeResponse:
    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def get(self, url, timeout=None, **kwargs):
        self.calls.append(url)
        return FakeResponse(self.body)


def fixture(name):
    return json.loads((HERE / "fixtures" / name).read_text(encoding="utf-8"))


def make_client():
    # No login at construction; every test replaces _api.
    return epic.EpicClient("user@example.com", "secret", "device-1")


# ---------------------------------------------------------------- hashing

def test_password_hash_matches_the_site():
    assert epic.password_hash("secret") == \
        "93282d6fa5d117014854cd83f542d2bf"


def test_cover_shards_by_last_digit():
    assert epic.cover_url("14493").endswith("/drm/3/14493/cover_large.webp")
    assert epic.cover_url("80841").endswith("/drm/1/80841/cover_large.webp")
    assert epic.cover_url("x") == ""


# ----------------------------------------------------------------- search

def test_search_returns_audiobooks_and_read_to_me_rows():
    client = make_client()
    payload = fixture("epic_search_bat.json")["result"]
    client._api = lambda **_kw: payload
    rows = client.search("bat", limit=60)
    assert len(rows) == 15, len(rows)
    by_id = {row["sourceId"]: row for row in rows}

    audiobook = by_id["14493"]
    assert audiobook["id"] == "epic:14493"
    assert audiobook["source"] == "epic"
    assert audiobook["format"] == "Audiobook"
    assert audiobook["duration"] == 255
    assert audiobook["title"] == "There Was an Old Lady Who Swallowed a Bat!"

    read_to_me = by_id["80841"]
    assert read_to_me["format"] == "Read to Me"
    assert read_to_me["size"] == "15 pages"
    assert read_to_me["duration"] == 466
    assert read_to_me["cover"].endswith("/drm/1/80841/cover_large.webp")


# ----------------------------------------------------------------- detail

def test_audiobook_detail_maps_the_chapter_manifest():
    client = make_client()
    manifest = fixture("epic_audio_14493.json")

    def api(**params):
        if params.get("method") == "getFullDataForWeb":
            return {"book": {"type": 2, "title": "Old Lady",
                             "author": "Lucille Colandro"}, "epub": {}}
        if params.get("method") == "getAudiobookAudioFolderPathWithCdn":
            return {"path": "drm/3/14493/audio.json",
                    "cdn_base_url": "https://cdn.example/"}
        raise AssertionError(params)

    client._api = api
    client._session = FakeSession(manifest)
    detail = client.item("14493")
    assert detail["format"] == "Audiobook"
    assert len(detail["chapters"]) == 1
    chapter = detail["chapters"][0]
    assert chapter["epic"] == {"kind": "hls", "bookId": "14493",
                               "chapter": 0, "src": "0/prog_index.m3u8"}
    assert chapter["duration"] == 255
    assert chapter["fileName"].endswith(".m4a")
    assert detail["duration"] == 255


def test_read_to_me_detail_is_one_joined_track():
    client = make_client()
    client._api = lambda **_kw: fixture("epic_full_80841.json")
    detail = client.item("80841")
    assert detail["format"] == "Read to Me"
    assert len(detail["chapters"]) == 1
    chapter = detail["chapters"][0]
    assert chapter["epic"] == {"kind": "rtm", "bookId": "80841"}
    assert chapter["fileName"].endswith(".mp3")
    assert len(fixture("epic_full_80841.json")["epub"]["spine"]) == 3


def test_plain_book_without_audio_is_refused():
    client = make_client()
    client._api = lambda **_kw: {
        "book": {"type": 1, "title": "Text only"}, "epub": {"spine": []}}
    try:
        client.item("1")
    except ValueError as exc:
        assert "no narration" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_playlist_url_carries_profile_and_chapter():
    client = make_client()
    client._user_id = "123456789"
    url = client._playlist_url({"bookId": "14493", "chapter": 2,
                                "src": "2/prog_index.m3u8"})
    assert "userId=123456789" in url
    assert "chapter=2" in url
    assert "bookId=14493" in url
    assert "/2/prog_index.m3u8?" in url


def test_hls_join_falls_back_to_aac_for_mp3_in_ts():
    """Some Epic streams carry MP3 in TS; MP4 copy fails, AAC works."""
    import pathlib
    import tempfile
    client = make_client()
    client._playlist_url = lambda spec: "http://playlist"
    client._fetch_playlist = lambda url: ["http://seg/0.ts"]

    def fake_fetch(url, path):
        path.write_bytes(b"ts")

    client._fetch_segment = fake_fetch
    calls = []

    def fake_ffmpeg(args):
        calls.append(args)
        if len(calls) == 1:
            raise epic.EpicError("Could not write header (incorrect codec parameters ?)")
        pathlib.Path(args[-1]).write_bytes(b"m4a")

    client._run_ffmpeg = fake_ffmpeg
    with tempfile.TemporaryDirectory() as td:
        dest = pathlib.Path(td) / "out.m4a"
        client._download_hls({"bookId": "81665", "chapter": 0,
                              "src": "0/prog_index.m3u8"}, dest, None, None)
        assert dest.exists() and dest.read_bytes() == b"m4a"
    assert len(calls) == 2
    assert "copy" in calls[0] and "aac" in calls[1]


# ---------------------------------------------------------------- runner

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
