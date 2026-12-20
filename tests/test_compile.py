"""Offline suite for the compile (many picks → one card) job.

`create_compile` is the front door: it validates the basket, names the card
and writes the job. None of that should need the network, so the worker is
swapped for a no-op and the job root for a temp folder.

Run:  python tests\\test_compile.py
"""

import contextlib
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import jobs


class Sandbox:
    """Point jobs at a temp folder and stop workers from starting."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_root = jobs.JOB_ROOT
        self._old_spawn = jobs._spawn
        self.spawned = []
        jobs.JOB_ROOT = self.root
        jobs._spawn = lambda job_id, worker: self.spawned.append((job_id, worker.__name__))

    def close(self):
        jobs.JOB_ROOT = self._old_root
        jobs._spawn = self._old_spawn
        with jobs._lock:
            for job_id in list(self.spawned):
                jobs._jobs.pop(job_id[0], None)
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


# ------------------------------------------------------------- pick cleaning

def test_clean_picks_drops_blanks():
    picks = jobs._clean_picks([
        {"source": "youtube", "id": "abcdefghijk", "title": "  A  "},
        {"source": "", "id": "x"},
        {"source": "youtube", "id": ""},
        None,
        "nope",
    ])
    assert len(picks) == 1
    assert picks[0]["title"] == "A"


def test_clean_picks_deduplicates():
    picks = jobs._clean_picks([
        {"source": "youtube", "id": "abcdefghijk"},
        {"source": "youtube", "id": "abcdefghijk", "title": "again"},
    ])
    assert len(picks) == 1


def test_clean_picks_accepts_source_id_field():
    picks = jobs._clean_picks([{"source": "archive", "sourceId": "wind-in-the-willows"}])
    assert picks[0]["id"] == "wind-in-the-willows"


# ------------------------------------------------------------- validation

def test_empty_basket_is_refused():
    try:
        jobs.create_compile([])
    except ValueError as exc:
        assert "at least one" in str(exc)
    else:
        raise AssertionError("empty basket should raise")


def test_torrent_and_stremio_picks_are_allowed():
    box = Sandbox()
    try:
        job = jobs.create_compile([
            {"source": "youtube", "id": "abcdefghijk", "title": "Peter Rabbit"},
            {"source": "abb", "id": "123", "title": "A Book"},
            {"source": "stremio", "id": "s|tt1740717|1|1", "title": "S01E01 — In the Beginning"},
        ])
    finally:
        box.close()
    assert len(job["picks"]) == 3
    assert job["options"]["generatedCover"] is True


def test_unknown_source_is_refused():
    try:
        jobs.create_compile([{"source": "spotify", "id": "x"}])
    except ValueError as exc:
        assert "Can't build" in str(exc)
    else:
        raise AssertionError("unknown source should raise")


# ------------------------------------------------------------- job shape

@with_sandbox
def test_single_pick_job(box):
    job = jobs.create_compile([
        {"source": "youtube", "id": "abcdefghijk", "title": "Peter Rabbit",
         "author": "Storytime Corner", "duration": 479},
    ], options={"mp3Bitrate": "96k"})

    assert job["kind"] == "compile"
    assert job["source"] == "youtube"
    assert job["sourceId"] == "abcdefghijk"
    assert job["title"] == "Peter Rabbit"
    assert job["author"] == "Storytime Corner"
    assert job["options"]["mp3Bitrate"] == "96k"
    assert not job["options"].get("generatedCover")
    assert job["status"] == "queued"
    assert (box.root / job["id"] / "job.json").exists()
    assert box.spawned and box.spawned[0][1] == "_compile_worker"


@with_sandbox
def test_many_picks_are_one_job_with_a_generated_cover(box):
    picks = [
        {"source": "youtube", "id": "abcdefghijk", "title": "Peter Rabbit", "duration": 300},
        {"source": "youtube", "id": "lmnopqrstuv", "title": "Three Little Pigs", "duration": 240},
        {"source": "librivox", "id": "1234", "title": "The Happy Prince", "duration": 1500},
    ]
    job = jobs.create_compile(picks, title="Bedtime Stories")

    assert job["title"] == "Bedtime Stories"
    assert job["source"] == "compile"
    assert job["sourceId"] == ""
    assert len(job["picks"]) == 3
    assert job["options"]["generatedCover"] is True
    assert job["license"] == "Mixed sources"


@with_sandbox
def test_default_title_counts_the_rest(box):
    job = jobs.create_compile([
        {"source": "youtube", "id": "abcdefghijk", "title": "Peter Rabbit"},
        {"source": "youtube", "id": "lmnopqrstuv", "title": "Three Little Pigs"},
    ])
    assert job["title"] == "Peter Rabbit + 1 more"


@with_sandbox
def test_duplicate_title_gets_its_own_folder(box):
    one = jobs.create_compile([{"source": "youtube", "id": "abcdefghijk",
                                "title": "Bedtime"}])
    two = jobs.create_compile([{"source": "youtube", "id": "lmnopqrstuv",
                                "title": "Bedtime"}])
    assert one["id"] != two["id"]
    assert (box.root / two["id"]).is_dir()


@with_sandbox
def test_shorts_do_not_get_a_cover_option_when_only_one(box):
    job = jobs.create_compile([{"source": "archive", "id": "wind"}])
    assert not job["options"].get("generatedCover")


# ------------------------------------------------------- uncached torrent picks

class FakeDebrid:
    """The bit of the provider API `_wait_for_debrid_pick` talks to."""

    def __init__(self, states, tracks):
        self.states = list(states)
        self.tracks = tracks
        self.added = []
        self.polls = 0

    def configured(self):
        return True

    def add_first(self, magnet, provider=""):
        self.added.append(magnet)
        return "torbox"

    def status_info(self, info_hash, magnet="", provider=""):
        self.polls += 1
        state, progress = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"state": state, "progress": progress, "provider": "torbox",
                "seeds": 4, "peers": 1, "eta": 0, "downloadState": "",
                "transferId": "", "name": "Superbook"}

    def resolve_tracks(self, info_hash, magnet, include_video=False, provider=""):
        return "torbox", [dict(track) for track in self.tracks]


@contextlib.contextmanager
def fake_debrid(states, tracks):
    """Sandbox + a fake provider for the inline torrent wait."""
    box = Sandbox()
    old_poll = jobs._DEBRID_POLL_SECONDS
    old_from = jobs.debrid.Debrid.from_config
    fake = FakeDebrid(states, tracks)
    jobs._DEBRID_POLL_SECONDS = 0
    jobs.debrid.Debrid.from_config = staticmethod(lambda: fake)
    job = {"id": "wait-test", "stage": "", "progress": 0.0}
    with jobs._lock:
        jobs._jobs[job["id"]] = job
    try:
        yield job, fake
    finally:
        jobs._DEBRID_POLL_SECONDS = old_poll
        jobs.debrid.Debrid.from_config = old_from
        box.close()


def _stremio_pick():
    return {"source": "stremio", "id": "s|tt1740717|1|1",
            "title": "S01E01 — In the Beginning"}


def _stremio_detail(file_name="Superbook.S01E01.1080p.mkv"):
    return {"debrid": {"infoHash": "abc123", "magnet": "magnet:?xt=urn:btih:abc123",
                       "file_name": file_name}}


_EPISODE_TRACK = {"name": "Superbook.S01E01.1080p.mkv", "size": 10,
                  "provider": "torbox", "tid": "t1", "fid": "f1", "url": ""}


def test_uncached_episode_is_queued_and_waited_for():
    with fake_debrid([("missing", 40), ("cached", 100)], [_EPISODE_TRACK]) as (job, fake):
        chapters = jobs._wait_for_debrid_pick(
            _stremio_pick(), _stremio_detail(), job, threading.Event(),
            label="S01E01 — In the Beginning", position=1, total=2)

    assert fake.added and fake.added[0].startswith("magnet:")
    assert fake.polls == 2, "should wait through the missing state"
    assert len(chapters) == 1
    assert chapters[0]["debrid"]["fid"] == "f1"
    assert chapters[0]["fileName"] == "Superbook.S01E01.1080p.mkv"
    assert "file list" in job["stage"]


def test_episode_that_cannot_be_pinned_is_refused():
    """pick_file falls back to the whole listing; that must not become a card."""
    tracks = [_EPISODE_TRACK,
              {"name": "Superbook.S01E02.1080p.mkv", "size": 10, "provider": "torbox",
               "tid": "t1", "fid": "f2", "url": ""}]
    with fake_debrid([("cached", 100)], tracks) as (job, _fake):
        try:
            jobs._wait_for_debrid_pick(
                _stremio_pick(), _stremio_detail("nothing-matches.mkv"),
                job, threading.Event(), label="S01E01", position=1, total=1)
        except ValueError as exc:
            assert "pin this episode" in str(exc)
        else:
            raise AssertionError("an unpinnable episode should raise")


# ------------------------------------------------ transient CDN refusals

def test_transient_cdn_refusal_mints_a_fresh_link_and_retries():
    """A bare 400 from a debrid CDN is transient: mint again, don't fail the card."""
    import requests

    chapter = {"index": 7, "title": "S01E07 — Roar!",
               "debrid": {"provider": "torbox", "tid": "t", "fid": "8"}}
    tmp = tempfile.TemporaryDirectory()
    destination = Path(tmp.name) / "0007.mp4"
    job = {"progress": 0.0, "message": ""}
    minted, sleeps = [], []

    class Refused(requests.Response):
        status_code = 400

    def fake_url(track):
        minted.append(track)
        return "https://cdn/%d" % len(minted)

    def fake_fetch(session, url, dest, event, job, **kwargs):
        if len(minted) < 3:
            raise requests.HTTPError("400 Client Error", response=Refused())
        dest.write_bytes(b"ok")

    old = (jobs._chapter_url, jobs._fetch_file, jobs.time.sleep)
    jobs._chapter_url, jobs._fetch_file = fake_url, fake_fetch
    jobs.time.sleep = sleeps.append
    try:
        jobs._fetch_track(None, chapter, destination, threading.Event(), job,
                          total_bytes=1)
        assert destination.read_bytes() == b"ok"
    finally:
        jobs._chapter_url, jobs._fetch_file, jobs.time.sleep = old
        tmp.cleanup()

    assert len(minted) == 3, "each retry must mint a new link"
    assert len(sleeps) == 2


def test_plain_404_on_a_direct_url_is_not_retried():
    """archive.org 404s do not heal; fail at once instead of sleeping through."""
    import requests

    chapter = {"index": 1, "title": "Chapter One",
               "url": "https://archive.org/missing.mp3"}
    tmp = tempfile.TemporaryDirectory()
    destination = Path(tmp.name) / "0001.mp3"
    job = {"progress": 0.0, "message": ""}
    sleeps = []

    class Missing(requests.Response):
        status_code = 404

    def fake_fetch(session, url, dest, event, job, **kwargs):
        raise requests.HTTPError("404 Client Error", response=Missing())

    old = (jobs._chapter_url, jobs._fetch_file, jobs.time.sleep)
    jobs._chapter_url, jobs._fetch_file = lambda c: c["url"], fake_fetch
    jobs.time.sleep = sleeps.append
    try:
        try:
            jobs._fetch_track(None, chapter, destination, threading.Event(), job,
                              total_bytes=1)
        except requests.HTTPError:
            pass
        else:
            raise AssertionError("a plain 404 should raise")
    finally:
        jobs._chapter_url, jobs._fetch_file, jobs.time.sleep = old
        tmp.cleanup()
    assert sleeps == [], "no retry sleep for a permanent 404"


# ------------------------------------------------------------- routing

def test_youtube_single_item_uses_the_compile_path():
    """One YouTube link must not fall into the URL-per-chapter downloader."""
    old = jobs.create_compile
    seen = {}

    def fake(items, **kwargs):
        seen["items"] = items
        seen["kwargs"] = kwargs
        return {"ok": True}

    jobs.create_compile = fake
    try:
        result = jobs.create("youtube", "abcdefghijk", options={"mp3Bitrate": "128k"})
    finally:
        jobs.create_compile = old
    assert result == {"ok": True}
    assert seen["items"] == [{"source": "youtube", "id": "abcdefghijk"}]
    assert seen["kwargs"]["options"] == {"mp3Bitrate": "128k"}


def test_resume_routes_compile_jobs_to_the_compile_worker():
    with tempfile.TemporaryDirectory() as tmp:
        old_root, old_spawn = jobs.JOB_ROOT, jobs._spawn
        spawned = []
        jobs.JOB_ROOT = Path(tmp)
        jobs._spawn = lambda job_id, worker: spawned.append(worker.__name__)
        try:
            job = {"id": "compile-test", "status": "paused", "kind": "compile",
                   "chapters": [], "downloaded": []}
            with jobs._lock:
                jobs._jobs[job["id"]] = job
            jobs.resume(job["id"])
            assert spawned == ["_compile_worker"]
            assert job["status"] == "queued"
        finally:
            jobs.JOB_ROOT, jobs._spawn = old_root, old_spawn
            with jobs._lock:
                jobs._jobs.pop("compile-test", None)


def test_resume_routes_local_jobs_to_the_local_worker():
    """A local import rebuilds raw/ from the user's files, not from downloads."""
    with tempfile.TemporaryDirectory() as tmp:
        old_root, old_spawn = jobs.JOB_ROOT, jobs._spawn
        spawned = []
        jobs.JOB_ROOT = Path(tmp)
        jobs._spawn = lambda job_id, worker: spawned.append(worker.__name__)
        try:
            job = {"id": "local-test", "status": "paused", "source": "local",
                   "chapters": [{"index": 1, "localPath": "x.mp3"}], "downloaded": []}
            with jobs._lock:
                jobs._jobs[job["id"]] = job
            jobs.resume(job["id"])
            assert spawned == ["_local_prepare_worker"], spawned
            assert job["status"] == "downloading"
        finally:
            jobs.JOB_ROOT, jobs._spawn = old_root, old_spawn
            with jobs._lock:
                jobs._jobs.pop("local-test", None)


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
