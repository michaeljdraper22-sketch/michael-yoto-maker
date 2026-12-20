"""Offline suite for the streaming library and the job-root validator.

No network: `sources.item_detail` and `sources.playable_url` are faked, and
the library file is written to a temp dir.

Run:  python tests\\test_library.py
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import library, sources

HASH = "a" * 40


def _detail(chapters=True, state="cached"):
    rows = []
    if chapters:
        rows = [
            {"index": 1, "title": "Chapter One",
             "fileName": "01 - Chapter One.mp3", "size": 10, "duration": 0,
             "debrid": {"provider": "torbox", "tid": "7", "fid": "0", "url": ""}},
            {"index": 2, "title": "Chapter Two",
             "fileName": "02 - Chapter Two.mp3", "size": 20, "duration": 0,
             "debrid": {"provider": "torbox", "tid": "7", "fid": "2", "url": ""}},
        ]
    return {
        "title": "Dune", "author": "Frank Herbert", "narrator": "Simon Vance",
        "year": "1965", "cover": "https://img.example/dune.jpg",
        "license": "BitTorrent release", "detailUrl": "https://abb/abss/dune/",
        "format": "M4B", "sizeText": "1.2 GBs", "chapters": rows,
        "debrid": {"infoHash": HASH, "magnet": "magnet:?xt=urn:btih:" + HASH,
                   "state": state, "provider": "torbox"},
    }


class Sandbox:
    def __init__(self, detail=None):
        self.detail = detail if detail is not None else _detail()

    def __enter__(self):
        self.old_path = library.LIBRARY_PATH
        self.old_cache = library._cache
        self.old_detail = sources.item_detail
        self.old_playable = sources.playable_url
        self.tmp = Path(tempfile.mkdtemp(prefix="yoto-test-lib-"))
        library.LIBRARY_PATH = self.tmp / "library.json"
        library._cache = None
        sources.item_detail = lambda source, source_id, provider="": dict(self.detail)
        sources.playable_url = lambda detail, index=0: (
            "https://cdn.example/%s.mp3" % index)
        return self

    def __exit__(self, *exc):
        library.LIBRARY_PATH = self.old_path
        library._cache = self.old_cache
        sources.item_detail = self.old_detail
        sources.playable_url = self.old_playable
        return False


def test_add_stores_the_release_and_its_chapters():
    with Sandbox():
        book = library.add("abb", "https://abb/abss/dune/")
        assert book["key"] == "abb:" + HASH
        assert book["title"] == "Dune" and book["provider"] == "torbox"
        assert [c["title"] for c in book["chapters"]] == \
            ["Chapter One", "Chapter Two"]
        assert book["chapters"][0]["debrid"]["fid"] == "0"

        saved = library.all()
        assert len(saved) == 1 and saved[0]["key"] == book["key"]
        assert library.get(book["key"])["title"] == "Dune"


def test_add_replaces_instead_of_duplicating():
    with Sandbox():
        library.add("abb", "x")
        library.add("abb", "x")
        assert len(library.all()) == 1


def test_remove_and_missing_key():
    with Sandbox():
        book = library.add("abb", "x")
        assert library.remove(book["key"]) is True
        assert library.remove(book["key"]) is False
        assert library.all() == []
        try:
            library.get(book["key"])
            raise AssertionError("expected KeyError")
        except KeyError:
            pass


def test_uncached_release_is_refused_with_a_reason():
    with Sandbox(_detail(chapters=False, state="missing")):
        try:
            library.add("abb", "x")
            raise AssertionError("expected ValueError")
        except ValueError as exc:
            assert "not cached" in str(exc)


def test_unconfigured_debrid_is_refused():
    with Sandbox(_detail(chapters=False, state="unconfigured")):
        try:
            library.add("abb", "x")
            raise AssertionError("expected ValueError")
        except ValueError as exc:
            assert "TorBox or Premiumize" in str(exc)


def test_track_url_mints_per_chapter():
    with Sandbox():
        book = library.add("abb", "x")
        assert library.track_url(book, 0) == "https://cdn.example/0.mp3"
        assert library.track_url(book, 1) == "https://cdn.example/1.mp3"
        try:
            library.track_url(book, 9)
            raise AssertionError("expected KeyError")
        except KeyError:
            pass


# ------------------------------------------------------------- job root

def test_jobs_root_validator_refuses_dangerous_folders():
    import server

    temp = server._validate_jobs_root(os.environ.get("TEMP", tempfile.gettempdir()))
    assert temp.is_absolute()

    for bad, reason in (
        (str(server.PROJECT_ROOT), "source tree"),
        (str(server.PROJECT_ROOT / "jobs"), "source tree"),
        (r"D:\Program Files\Michael Yoto Maker\jobs", "Program Files"),
    ):
        try:
            server._validate_jobs_root(bad)
            raise AssertionError("accepted %r" % bad)
        except ValueError as exc:
            assert reason.split()[0].lower() in str(exc).lower(), str(exc)

    try:
        server._validate_jobs_root("")
        raise AssertionError("empty path accepted")
    except ValueError:
        pass


def test_config_patch_cannot_write_the_job_root():
    import server

    patch = server._config_patch({"options": {"jobsRoot": r"C:\x",
                                             "mp3Bitrate": "192k"}})
    assert "jobsRoot" not in patch["options"]
    assert patch["options"]["mp3Bitrate"] == "192k"

    only_root = server._config_patch({"options": {"jobsRoot": r"C:\x"}})
    assert "options" not in only_root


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
