"""Offline suite for service.youtube — no network, no yt-dlp calls.

The parsing helpers are the parts that fail silently: a channel name landing
in the wrong field, a marker list cutting a four-minute story into
"Intro / story / Outro", or a playlist URL that never matches. Everything
here runs against plain dicts shaped like yt-dlp's output.

Run:  python tests\\test_youtube.py
"""

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import youtube


# ------------------------------------------------------------- helpers

def flat_entry(**over):
    entry = {
        "_type": "url",
        "ie_key": "Youtube",
        "id": "abcdefghijk",
        "title": "The Tale of Peter Rabbit",
        "channel": "Storytime Corner",
        "uploader": "Storytime Corner",
        "duration": 479,
        "thumbnails": [
            {"url": "https://i.ytimg.com/vi/abcdefghijk/default.jpg", "width": 120, "height": 90},
            {"url": "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg", "width": 480, "height": 360},
        ],
        "description": "A read-aloud of Beatrix Potter's story.",
    }
    entry.update(over)
    return entry


# ------------------------------------------------------------- rows

def test_row_maps_channel_to_author():
    row = youtube._row(flat_entry())
    assert row["source"] == "youtube"
    assert row["sourceId"] == "abcdefghijk"
    assert row["id"] == "youtube:abcdefghijk"
    assert row["author"] == "Storytime Corner"
    assert row["duration"] == 479
    assert row["detailUrl"] == "https://www.youtube.com/watch?v=abcdefghijk"
    assert row["chapters"] == 1


def test_row_picks_the_largest_thumbnail():
    row = youtube._row(flat_entry())
    assert row["cover"].endswith("/hqdefault.jpg")


def test_row_falls_back_to_a_thumbnail_url():
    row = youtube._row(flat_entry(thumbnails=[]))
    assert row["cover"] == "https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg"


def test_row_rejects_other_extractors():
    # A playlist entry from another site must not masquerade as YouTube.
    assert youtube._row(flat_entry(ie_key="Vimeo")) is None
    assert youtube._row(flat_entry(id="")) is None


def test_row_year_from_upload_date():
    row = youtube._row(flat_entry(upload_date="20210311"))
    assert row["year"] == "2021"


# ------------------------------------------------------------- chapters

def test_short_video_stays_one_track():
    """A four-minute picture book is one story, markers or not."""
    info = {
        "duration": 240,
        "chapters": [
            {"start_time": 0, "end_time": 10, "title": "Intro"},
            {"start_time": 10, "end_time": 230, "title": "Story"},
            {"start_time": 230, "end_time": 240, "title": "Outro"},
        ],
    }
    assert youtube._chapters_from_info(info, 240) == []


def test_long_video_splits_on_markers():
    info = {
        "duration": 7200,
        "chapters": [
            {"start_time": 0, "end_time": 3600, "title": "Chapter 1"},
            {"start_time": 3600, "end_time": 7200, "title": "Chapter 2"},
        ],
    }
    parts = youtube._chapters_from_info(info, 7200)
    assert [p["title"] for p in parts] == ["Chapter 1", "Chapter 2"]
    assert parts[1]["start"] == 3600
    assert parts[1]["duration"] == 3600


def test_long_video_without_markers_stays_one_track():
    assert youtube._chapters_from_info({"duration": 7200}, 7200) == []


def test_unmarked_head_and_tail_are_kept():
    """A 60 s intro card and a 60 s outro must not be silently dropped."""
    info = {
        "duration": 6000,
        "chapters": [
            {"start_time": 60, "end_time": 3000, "title": "Part 1"},
            {"start_time": 3000, "end_time": 5940, "title": "Part 2"},
        ],
    }
    parts = youtube._chapters_from_info(info, 6000)
    assert [p["title"] for p in parts] == ["Intro", "Part 1", "Part 2", "Ending"]
    assert parts[0]["start"] == 0 and parts[0]["duration"] == 60
    assert parts[-1]["start"] == 5940 and parts[-1]["duration"] == 60


def test_single_marker_is_not_a_split():
    info = {"duration": 7200,
            "chapters": [{"start_time": 0, "end_time": 7200, "title": "Whole"}]}
    assert youtube._chapters_from_info(info, 7200) == []


def test_zero_length_markers_are_ignored():
    info = {
        "duration": 7200,
        "chapters": [
            {"start_time": 0, "end_time": 0, "title": "Empty"},
            {"start_time": 0, "end_time": 3600, "title": "One"},
            {"start_time": 3600, "end_time": 7200, "title": "Two"},
        ],
    }
    assert [p["title"] for p in youtube._chapters_from_info(info, 7200)] == ["One", "Two"]


# ------------------------------------------------------------- links

def test_video_ids_from_urls():
    text = (
        "https://www.youtube.com/watch?v=abcdefghijk&t=30 "
        "https://youtu.be/lmnopqrstuv\n"
        "https://www.youtube.com/shorts/zyxwvutsrqp "
        "https://www.youtube.com/playlist?list=PL123"
    )
    assert youtube._video_ids(text) == ["abcdefghijk", "lmnopqrstuv", "zyxwvutsrqp"]


def test_bare_video_id():
    assert youtube._video_ids("abcdefghijk") == ["abcdefghijk"]


def test_no_ids():
    assert youtube._video_ids("not a link") == []


# ------------------------------------------------------------- misc

def test_clean_error_text():
    assert youtube._clean(Exception("ERROR: [youtube] abcdefghijk: This video is not available")) \
        == "This video is not available"


def test_cookie_lock_is_recognised():
    assert youtube._cookie_locked(Exception(
        "ERROR: Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271"))
    assert not youtube._cookie_locked(Exception("Video unavailable"))


def test_existing_skips_partial_files():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        partial = folder / "abcdefghijk.webm.part"
        partial.write_bytes(b"x" * 10)
        assert youtube._existing(folder, "abcdefghijk") is None
        final = folder / "abcdefghijk.webm"
        final.write_bytes(b"x" * 10)
        assert youtube._existing(folder, "abcdefghijk") == final


def test_cookie_file_is_read_through_a_copy():
    """yt-dlp rewrites a cookiefile on exit; the user's export must survive."""
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "cookies.txt"
        source.write_text("# Netscape HTTP Cookie File\n"
                          ".youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tvalue\n")
        original_get = youtube.config.get

        def fake_get(*args, **kwargs):
            if args and args[0] == "youtube":
                return {"cookiesFile": str(source), "cookiesFromBrowser": ""}
            return original_get(*args, **kwargs)

        youtube.config.get = fake_get
        try:
            opts = youtube._auth_opts()
        finally:
            youtube.config.get = original_get

        assert opts.get("cookiefile"), "a cookie file should produce cookiefile"
        assert opts["cookiefile"] != str(source), "must not hand yt-dlp the original"
        assert Path(opts["cookiefile"]).read_text() == source.read_text()
        assert source.exists()


def test_search_box_recognises_youtube_links():
    # The main search box accepts a pasted link: these must be treated as
    # links (expanded by yt-dlp), never as search phrases.
    for text in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                 "https://youtu.be/dQw4w9WgXcQ",
                 "https://www.youtube.com/playlist?list=PL123",
                 "https://www.youtube.com/@SomeChannel",
                 "https://m.youtube.com/watch?v=dQw4w9WgXcQ"):
        assert youtube.looks_like_link(text), text
    for text in ("old yeller", "https://example.com/watch?v=dQw4w9WgXcQ",
                 "not youtube"):
        assert not youtube.looks_like_link(text), text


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
