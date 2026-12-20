"""Offline suite for Hoopla capture helpers and capture job creation.

Run:  python tests\\test_hoopla.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import hoopla, jobs, sources


def test_hoopla_search_hides_unavailable_signed_in_cards():
    cards = [
        {"url": "/audiobook/one/1",
         "lines": ["Available", "Audiobook", "One", "Author One"],
         "signedIn": True},
        {"url": "/audiobook/two/2",
         "lines": ["Wait List", "Audiobook", "Two", "Author Two"],
         "signedIn": True},
        {"url": "/audiobook/three/3",
         "lines": ["Available", "Italiano", "Audiobook", "Three", "Author Three"],
         "signedIn": True},
    ]
    old_cards = sources._hoopla_cards
    old_cache = dict(sources._HOOPLA_CACHE)
    sources._hoopla_cards = lambda query, timeout=22.0: cards
    try:
        results = sources.hoopla_search("availability filter test", 8)
        assert [r["sourceId"] for r in results] == ["1", "3"]
        assert results[0]["available"] is True
        assert results[1]["language"] == "Italiano"
        assert all(r["availability"] == "available" for r in results)
    finally:
        sources._hoopla_cards = old_cards
        sources._HOOPLA_CACHE.clear()
        sources._HOOPLA_CACHE.update(old_cache)


def test_hoopla_search_keeps_on_hold_titles():
    # Hoopla badges a ready hold as "On Hold" in search results, so hiding
    # that status made a hold-ready title (e.g. Rumplestiltskin Collection)
    # vanish from the app's search even though it could be borrowed.
    cards = [
        {"url": "/audiobook/rumplestiltskin-collection-anonymous/18583484",
         "lines": ["On Hold", "Audiobook", "Rumplestiltskin Collection", "Anonymous"],
         "signedIn": True},
        {"url": "/audiobook/two/2",
         "lines": ["Wait List", "Audiobook", "Two", "Author Two"],
         "signedIn": True},
    ]
    old_cards = sources._hoopla_cards
    old_cache = dict(sources._HOOPLA_CACHE)
    sources._hoopla_cards = lambda query, timeout=22.0: cards
    try:
        results = sources.hoopla_search("Rumplestiltskin Collection", 8)
        assert [r["sourceId"] for r in results] == ["18583484"]
        hit = results[0]
        assert hit["title"] == "Rumplestiltskin Collection"
        assert hit["availability"] == "on hold"
        assert hit["held"] is True
        assert hit["available"] is False
    finally:
        sources._hoopla_cards = old_cards
        sources._HOOPLA_CACHE.clear()
        sources._HOOPLA_CACHE.update(old_cache)


def test_parse_chapters_reads_next_rsc_payload():
    chapters = [
        {"__typename": "Chapter", "chapter": 1, "duration": 1234.965,
         "ordinal": 1, "start": 0, "title": "September"},
        {"__typename": "Chapter", "chapter": 2, "duration": 3398.845,
         "ordinal": 2, "start": 1234.965, "title": "October"},
    ]
    inner = '{"title":{"chapters":' + json.dumps(chapters) + '}}'
    push = json.dumps([1, inner])
    html = ("<html><body><script>self.__next_f.push(" + push
            + ")</script></body></html>")
    parsed = hoopla._parse_chapters(html)
    assert [c["title"] for c in parsed] == ["September", "October"]
    assert abs(parsed[0]["duration"] - 1234.965) < 0.01
    assert abs(parsed[1]["start"] - 1234.965) < 0.01


def test_parse_chapters_handles_quotes_and_empty():
    chapters = [{"title": 'A "quoted" chapter', "start": 0, "duration": 60}]
    inner = '{"chapters":' + json.dumps(chapters) + '}'
    html = "<script>self.__next_f.push(" + json.dumps([1, inner]) + ")</script>"
    parsed = hoopla._parse_chapters(html)
    assert len(parsed) == 1 and parsed[0]["title"] == 'A "quoted" chapter'
    assert hoopla._parse_chapters("<html></html>") == []


def test_title_url_validation():
    url = hoopla._title_url(
        "13525248",
        "https://www.hoopladigital.com/audiobook/catherine-called-birdy/13525248",
    )
    assert url == ("https://www.hoopladigital.com/audiobook/"
                   "catherine-called-birdy/13525248")
    # Another host or wrong id falls back to the canonical title page.
    assert hoopla._title_url("13525248", "https://evil.example/audiobook/x/13525248") \
        == "https://www.hoopladigital.com/audiobook/13525248"
    assert hoopla._title_url("13525248", "https://www.hoopladigital.com/audiobook/x/1") \
        == "https://www.hoopladigital.com/audiobook/13525248"
    try:
        hoopla._title_url("not-an-id")
    except hoopla.HooplaError:
        pass
    else:
        raise AssertionError("bad title id should be refused")


def test_cover_url_cleanup():
    cover = hoopla._clean_cover(
        "https://marvel-b1-cdn.bc0a.com/f00000000280066/cover.hoopladigital.com/"
        "rbd_9781449872847_270.jpeg")
    assert cover.endswith("rbd_9781449872847_640.jpeg")
    assert hoopla._clean_cover("https://evil.example/a.jpg") == ""
    assert hoopla._clean_cover("/cover/test_270.jpeg").startswith(
        "https://www.hoopladigital.com/cover/test_640.jpeg")


def test_start_capture_rejects_bad_id_and_no_browser():
    try:
        hoopla.start_capture("")
    except hoopla.HooplaError:
        pass
    else:
        raise AssertionError("empty title id should be refused")
    old = hoopla._browser_candidates
    hoopla._browser_candidates = lambda: []
    try:
        try:
            hoopla.start_capture("13525248")
        except hoopla.HooplaError as exc:
            assert "Edge" in str(exc) or "Chrome" in str(exc)
        else:
            raise AssertionError("capture without a browser should be refused")
    finally:
        hoopla._browser_candidates = old


def test_create_capture_file_builds_job_without_spawning():
    tmp = Path(tempfile.mkdtemp(prefix="yoto-test-hoopla-"))
    old_root = jobs.JOB_ROOT
    old_spawn = jobs._spawn
    jobs.JOB_ROOT = tmp / "jobs"
    spawned = []
    jobs._spawn = lambda job_id, worker: spawned.append((job_id, worker))
    try:
        source = tmp / "capture.webm"
        source.write_bytes(b"x" * 5000)
        job = jobs.create_capture_file(
            source,
            title="Catherine, Called Birdy",
            author="Karen Cushman",
            chapters=[
                {"title": "September", "start": 0, "duration": 1234.9},
                {"title": "October", "start": 1234.9, "duration": 100},
            ],
            cover_remote="https://cover.hoopladigital.com/x_640.jpeg",
            detail_url="https://www.hoopladigital.com/audiobook/x/1",
            source_id="1",
        )
        assert job["id"] == "catherine-called-birdy"
        assert job["source"] == "hoopla"
        assert job["license"] == "Hoopla borrow"
        assert [c["title"] for c in job["captureChapters"]] == ["September", "October"]
        assert spawned and spawned[0][1] is jobs._capture_prepare_worker
        assert (tmp / "jobs" / job["id"] / "raw" / "capture.webm").exists()
        assert not source.exists()  # moved into the job folder
    finally:
        jobs.JOB_ROOT = old_root
        jobs._spawn = old_spawn


def test_hoopla_search_merges_full_catalog_and_library_availability():
    # A title in the user's Hoopla library keeps its availability, while
    # titles from the full national catalogue still appear (catalogOnly).
    cards = [
        {"url": "/audiobook/library-copy/1",
         "lines": ["Available", "Audiobook", "Library Copy", "Author One"],
         "signedIn": True},
        {"titleId": "1", "kind": "audiobook", "title": "Library Copy",
         "author": "Author One", "cover": "", "catalogOnly": True},
        {"titleId": "2", "kind": "audiobook",
         "title": "The Story of Doctor Dolittle", "author": "Hugh Lofting",
         "cover": "", "catalogOnly": True},
        {"titleId": "3", "kind": "audiobook", "title": "Doc",
         "author": "Penny Dee", "cover": "", "catalogOnly": True},
    ]
    old_cards = sources._hoopla_cards
    old_cache = dict(sources._HOOPLA_CACHE)
    sources._hoopla_cards = lambda query, timeout=22.0: cards
    try:
        results = sources.hoopla_search("Dr Doolittle", 8)
        ids = [r["sourceId"] for r in results]
        assert ids[0] == "2", ids  # title match beats fuzzy "Doc"
        assert "1" in ids and "3" in ids
        assert len([r for r in results if r["sourceId"] == "1"]) == 1
        by_id = {r["sourceId"]: r for r in results}
        assert by_id["1"]["catalogOnly"] is False
        assert by_id["1"]["availability"] == "available"
        assert by_id["2"]["catalogOnly"] is True
    finally:
        sources._hoopla_cards = old_cards
        sources._HOOPLA_CACHE.clear()
        sources._HOOPLA_CACHE.update(old_cache)


def test_hoopla_search_hides_signed_in_unavailable_even_if_catalog_has_it():
    cards = [
        {"url": "/audiobook/two/2",
         "lines": ["Wait List", "Audiobook", "Two", "Author Two"],
         "signedIn": True},
        {"titleId": "2", "kind": "audiobook", "title": "Two",
         "author": "Author Two", "cover": "", "catalogOnly": True},
    ]
    old_cards = sources._hoopla_cards
    old_cache = dict(sources._HOOPLA_CACHE)
    sources._hoopla_cards = lambda query, timeout=22.0: cards
    try:
        assert sources.hoopla_search("waitlist duplicate test", 8) == []
    finally:
        sources._hoopla_cards = old_cards
        sources._HOOPLA_CACHE.clear()
        sources._HOOPLA_CACHE.update(old_cache)


def test_catalog_variants_include_doctor_and_dolittle_spellings():
    variants = hoopla._catalog_variants("Dr Doolittle")
    assert "Doctor Dolittle" in variants
    assert variants[0] == "Dr Doolittle"


def test_catalog_card_maps_graphql_hit():
    card = hoopla._catalog_card({
        "id": "16728104", "artKey": "dvf_9798868653179",
        "title": "Dr. Doolittle's Post Office",
        "kind": {"name": "AUDIOBOOK"},
        "primaryArtist": {"name": "Hugh Lofting"},
    })
    assert card["titleId"] == "16728104"
    assert card["kind"] == "audiobook"
    assert card["author"] == "Hugh Lofting"
    assert card["catalogOnly"] is True and card["signedIn"] is False
    assert "_270.jpeg" in card["cover"]


def test_profile_status_uses_override_and_detects_cookies():
    old = os.environ.get("YOTO_PROFILE_DIR")
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp) / "profile"
        os.environ["YOTO_PROFILE_DIR"] = str(profile)
        try:
            assert hoopla.library_profile() == profile
            assert hoopla.status()["configured"] is False
            cookies = profile / "Default" / "Network" / "Cookies"
            cookies.parent.mkdir(parents=True)
            cookies.write_bytes(b"")
            status = hoopla.status()
            assert status["profileSaved"] is True
            assert status["configured"] is True
        finally:
            if old is None:
                os.environ.pop("YOTO_PROFILE_DIR", None)
            else:
                os.environ["YOTO_PROFILE_DIR"] = old


if __name__ == "__main__":
    passed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
            passed += 1
    print(f"{passed}/{passed} passed")
