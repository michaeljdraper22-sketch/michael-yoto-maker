"""Offline suite for the debrid job state machine.

Covers what is unique to the port: a job created for an uncached torrent
starts in "fetching", polls the provider (with a fake clock), turns the
file list into chapters, and hands over to the downloader. No network.

Run:  python tests\\test_jobs_debrid.py
"""

import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import debrid, jobs, sources

MAGNET = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=Dune"
HASH = "a" * 40


class FakeDebrid:
    def __init__(self, polls_until_cached=2, configured=True, accept=True,
                 stalled=False, state=None, progress=None, seeds=None):
        self.polls_until_cached = polls_until_cached
        self.polls = 0
        self._configured = configured
        self._accept = accept
        self._stalled = stalled
        self._state = state
        self._progress = progress
        self._seeds = seeds

    def configured(self):
        return self._configured

    def add_first(self, magnet, provider=""):
        self.add_provider = provider
        return "torbox" if self._accept else ""

    def status(self, info_hash, magnet="", provider=""):
        self.polls += 1
        if self.polls >= self.polls_until_cached:
            return "cached", 100, "torbox"
        return "downloading", 40, "torbox"

    def status_info(self, info_hash, magnet="", provider=""):
        if self._stalled:
            self.polls += 1
            return {"state": "stalled", "progress": 0, "provider": "torbox",
                    "seeds": 0, "peers": 3, "eta": 8640000,
                    "downloadState": "stalled (no seeds)", "transferId": 41,
                    "name": "Ender's Game"}
        st, prog, _t = self.status(info_hash, magnet)
        return {"state": self._state or st,
                "progress": prog if self._progress is None else self._progress,
                "provider": "torbox",
                "seeds": 4 if self._seeds is None else self._seeds,
                "peers": 9, "eta": 60,
                "downloadState": self._state or st, "transferId": 41,
                "name": "Dune"}

    def resolve_tracks(self, info_hash, magnet="", include_video=False, provider=""):
        return "torbox", [
            {"index": 0, "name": "01 - An Unexpected Party.mp3", "size": 5,
             "url": "", "provider": "torbox", "tid": "7", "fid": "0"},
            {"index": 1, "name": "02 - Roast Mutton.mp3", "size": 6,
             "url": "", "provider": "torbox", "tid": "7", "fid": "2"},
        ]

    def play_url(self, track):
        return "https://cdn.example/%s.mp3" % track["fid"]


def _detail(state="downloading"):
    return {
        "title": "Dune",
        "author": "Frank Herbert",
        "source": "abb",
        "sourceId": "https://abb/abss/dune/",
        "license": "BitTorrent release",
        "detailUrl": "https://abb/abss/dune/",
        "cover": "",
        "chapters": [],
        "debrid": {"infoHash": HASH, "magnet": MAGNET, "state": state},
    }


class Sandbox:
    """Point job storage at a temp dir and swap the network edges."""

    def __init__(self, fake=None, detail=None):
        self.fake = fake or FakeDebrid()
        self.detail = detail if detail is not None else _detail()
        self.calls = []

    def __enter__(self):
        self.old_root = jobs.JOB_ROOT
        self.old_detail = sources.item_detail
        self.old_from = debrid.Debrid.from_config
        self.old_download = jobs._download_worker
        self.old_poll = jobs._DEBRID_POLL_SECONDS
        self.old_stall = jobs._DEBRID_STALL_LIMIT
        self.tmp = Path(tempfile.mkdtemp(prefix="yoto-test-jobs-"))
        jobs.JOB_ROOT = self.tmp
        sources.item_detail = lambda source, source_id, provider="": dict(self.detail)
        debrid.Debrid.from_config = lambda: self.fake
        jobs._download_worker = lambda job_id: self.calls.append(job_id)
        jobs._DEBRID_POLL_SECONDS = 0.01
        jobs._DEBRID_STALL_LIMIT = 3
        with jobs._lock:
            jobs._jobs.clear()
            jobs._cancel.clear()
            jobs._threads.clear()
        return self

    def __exit__(self, *exc):
        # Let any worker finish before the temp folder disappears, so a late
        # _save cannot race the cleanup.
        for thread in list(jobs._threads.values()):
            thread.join(2.0)
        jobs.JOB_ROOT = self.old_root
        sources.item_detail = self.old_detail
        debrid.Debrid.from_config = self.old_from
        jobs._download_worker = self.old_download
        jobs._DEBRID_POLL_SECONDS = self.old_poll
        jobs._DEBRID_STALL_LIMIT = self.old_stall
        with jobs._lock:
            jobs._jobs.clear()
            jobs._cancel.clear()
            jobs._threads.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


def _wait_for(predicate, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_uncached_torrent_becomes_chapters_and_downloads():
    with Sandbox() as box:
        job = jobs.create("abb", "https://abb/abss/dune/")
        assert job["status"] == "fetching"
        assert job["chapters"] == []
        assert (job.get("debrid") or {}).get("magnet") == MAGNET
        # the worker polls, resolves, writes chapters, then hands over
        assert _wait_for(lambda: bool(box.calls)), "download worker never ran"
        live = jobs.get(job["id"])
        assert [c["title"] for c in live["chapters"]] == \
            ["An Unexpected Party", "Roast Mutton"]
        assert [c["debrid"]["fid"] for c in live["chapters"]] == ["0", "2"]
        assert live["debrid"]["state"] == "cached"
        assert box.fake.polls >= 2
        assert box.calls == [job["id"]]


def test_chosen_provider_reaches_the_queueing_phase():
    """The provider from the Links dialog travels through create() into
    the worker's add_first — no more 'picked Premiumize, got TorBox'."""
    fake = FakeDebrid()
    with Sandbox(fake=fake) as box:
        job = jobs.create("abb", "https://abb/abss/dune/",
                          provider="premiumize")
        assert (job.get("debrid") or {}).get("prefer") == "premiumize"
        assert _wait_for(lambda: bool(box.calls))
        assert fake.add_provider == "premiumize"


def test_unconfigured_debrid_refuses_at_create():
    with Sandbox(fake=FakeDebrid(configured=False),
                 detail=_detail(state="unconfigured")):
        try:
            jobs.create("abb", "https://abb/abss/dune/")
            raise AssertionError("create should refuse")
        except ValueError as exc:
            assert "TorBox or Premiumize" in str(exc)


def test_provider_refusal_lands_as_an_error():
    with Sandbox(fake=FakeDebrid(accept=False)):
        job = jobs.create("abb", "https://abb/abss/dune/")
        assert _wait_for(lambda: jobs.get(job["id"])["status"] == "error")
        live = jobs.get(job["id"])
        assert "accepted this torrent" in (live.get("error") or "")


def test_paused_fetching_resumes_into_fetching():
    with Sandbox() as box:
        job = jobs.create("abb", "https://abb/abss/dune/")
        jobs.cancel(job["id"])
        # whatever the worker already did, resume must not pick the download
        # branch for a chapter-less job
        box.calls.clear()
        live = jobs.resume(job["id"])
        assert live["status"] in ("fetching", "error") or live.get("chapters")
        if not live.get("chapters"):
            assert live["status"] == "fetching"


def test_stalled_torrent_fails_with_an_explanation():
    """A torrent with no seeds used to wait out the six-hour deadline. It
    must fail quickly, keep the live numbers, and never reach the
    downloader."""
    with Sandbox(fake=FakeDebrid(stalled=True)) as box:
        job = jobs.create("abb", "https://abb/abss/enders/")
        assert _wait_for(lambda: jobs.get(job["id"])["status"] == "error"), \
            "stalled job never failed"
        live = jobs.get(job["id"])
        assert "stalled with no seeds" in (live.get("error") or "")
        tor = live["debrid"]["torrent"]
        assert tor["state"] == "stalled" and tor["seeds"] == 0
        assert tor["peers"] == 3 and tor["transferId"] == 41
        assert box.calls == []          # never reached the downloader


def test_no_progress_without_seeds_fails_in_any_state():
    """The live failures were 'checking' at 0% and 'stalled' at 29% —
    neither was literally 'stalled at 0%', so the old rule never fired
    and the jobs sat for days."""
    for state, progress in (("checking", 0), ("downloading", 0),
                            ("stalled", 29)):
        with Sandbox(fake=FakeDebrid(polls_until_cached=10 ** 9,
                                     state=state, progress=progress,
                                     seeds=0)) as box:
            job = jobs.create("abb", "https://abb/abss/enders/")
            assert _wait_for(lambda: jobs.get(job["id"])["status"] == "error"), \
                "%s at %d%% never failed" % (state, progress)
            live = jobs.get(job["id"])
            assert "stalled with no seeds" in (live.get("error") or "")
            assert box.calls == []


def test_resume_restarts_a_status_without_a_worker():
    """A crash can leave job.json at 'fetching' with no thread behind it;
    Resume used to return immediately and the job never moved again."""
    with Sandbox(fake=FakeDebrid(polls_until_cached=1)) as box:
        job = jobs.create("abb", "https://abb/abss/dune/")
        assert _wait_for(lambda: bool(box.calls))
        box.calls.clear()
        live = jobs.get(job["id"])
        with jobs._lock:
            jobs._threads.pop(job["id"], None)
            live["status"] = "fetching"
            live["chapters"] = []
        resumed = jobs.resume(job["id"])
        assert resumed["status"] == "fetching"
        assert _wait_for(lambda: bool(box.calls)), \
            "resume did not restart the stale phase"


def test_refresh_rebinds_stale_provider_ids():
    """A re-created TorBox transfer has new ids; the old ones 400 on
    every CDN request. Re-resolving by file name must update them."""
    with Sandbox() as box:
        job = {
            "id": "stale",
            "debrid": {"infoHash": HASH, "magnet": MAGNET},
            "chapters": [
                {"fileName": "01 - An Unexpected Party.mp3",
                 "debrid": {"provider": "torbox", "tid": "999",
                            "fid": "888", "url": ""}},
                {"fileName": "02 - Roast Mutton.mp3",
                 "debrid": {"provider": "torbox", "tid": "999",
                            "fid": "777", "url": ""}},
            ],
        }
        with jobs._lock:
            jobs._jobs["stale"] = job
        assert jobs._refresh_debrid_chapters(job)
        assert [c["debrid"]["tid"] for c in job["chapters"]] == ["7", "7"]
        assert [c["debrid"]["fid"] for c in job["chapters"]] == ["0", "2"]


def test_chapter_url_mints_per_download():
    old = debrid.Debrid.from_config
    try:
        debrid.Debrid.from_config = lambda: FakeDebrid()
        url = jobs._chapter_url(
            {"url": "", "debrid": {"provider": "torbox", "tid": "7", "fid": "2"}})
        assert url == "https://cdn.example/2.mp3"
        # archive chapters keep their own URL, untouched
        assert jobs._chapter_url({"url": "https://archive/x.mp3"}) == \
            "https://archive/x.mp3"
    finally:
        debrid.Debrid.from_config = old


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
