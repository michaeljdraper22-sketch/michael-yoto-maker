"""Regression tests for jobs left between download/local-copy and prepare.

Workers can wait a long time for an encode slot. If the app restarts during
that wait, job.json must not stay in the look-alike "downloaded" state with no
tracks or cards: it has to come back as interrupted so Resume can finish it.

Run:  python tests\\test_job_recovery.py
"""

import json
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import jobs


class IsolatedJobs:
    """Temporary JOB_ROOT plus a private in-memory job registry."""

    def __init__(self, root):
        self.root = root
        self.saved = {}

    def __enter__(self):
        for name in ("JOB_ROOT", "_jobs", "_cancel", "_threads", "_encode_gate",
                     "_spawn", "_prepare_worker"):
            self.saved[name] = getattr(jobs, name)
        jobs.JOB_ROOT = self.root
        jobs._jobs = {}
        jobs._cancel = {}
        jobs._threads = {}
        jobs._spawn = lambda job_id, worker: None
        return self

    def __exit__(self, exc_type, exc, tb):
        for name, value in self.saved.items():
            setattr(jobs, name, value)
        return False


def test_restart_pauses_a_downloaded_job_without_tracks():
    with tempfile.TemporaryDirectory() as tmp, IsolatedJobs(Path(tmp)) as box:
        folder = box.root / "the-witches"
        folder.mkdir(parents=True)
        (folder / "raw").mkdir()
        (folder / "audio").mkdir()
        (folder / "job.json").write_text(json.dumps({
            "id": "the-witches",
            "status": "downloaded",
            "stage": "Local files ready",
            "progress": 1.0,
            "source": "local",
            "title": "The Witches",
            "author": "Roald Dahl",
            "chapters": [{
                "index": 1, "title": "The Witches", "duration": 100,
                "size": 1000, "localPath": str(box.root / "source.mp3"),
            }],
            "downloaded": [1],
            "tracks": [],
            "cards": [],
        }), encoding="utf-8")

        # A benchmark-only placeholder has chapters but never had a transfer.
        # It must not be mistaken for a real interrupted download.
        fixture = box.root / "icon-benchmark"
        fixture.mkdir()
        (fixture / "job.json").write_text(json.dumps({
            "id": "icon-benchmark", "status": "downloaded",
            "stage": "icon benchmark test job", "chapters": [{"index": 1}],
            "downloaded": None, "tracks": [], "cards": [],
        }), encoding="utf-8")

        jobs.load_all()

        job = jobs.get("the-witches")
        assert job["status"] == "paused", job["status"]
        assert job["interruptedFrom"] == "downloaded"
        assert "Resume" in job["message"]
        saved = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        assert saved["status"] == "paused"
        assert jobs.get("icon-benchmark")["status"] == "downloaded"

        spawned = []
        jobs._spawn = lambda job_id, worker: spawned.append((job_id, worker.__name__))
        resumed = jobs.resume("the-witches")
        assert resumed["status"] == "downloading"
        assert spawned == [("the-witches", "_local_prepare_worker")], spawned


def test_local_worker_marks_preparing_before_waiting_for_encode_slot():
    class BlockingGate:
        def __init__(self):
            self.entered = threading.Event()
            self.release = threading.Event()

        def __enter__(self):
            self.entered.set()
            if not self.release.wait(5):
                raise RuntimeError("test forgot to release encode gate")

        def __exit__(self, exc_type, exc, tb):
            return False

    with tempfile.TemporaryDirectory() as tmp, IsolatedJobs(Path(tmp)) as box:
        source = box.root / "The Witches.mp3"
        source.write_bytes(b"fake audio")
        job_id = "the-witches"
        folder = box.root / job_id
        (folder / "raw").mkdir(parents=True)
        job = {
            "id": job_id, "status": "downloaded", "stage": "Local files ready",
            "progress": 1.0, "error": None, "source": "local",
            "title": "The Witches", "author": "Roald Dahl",
            "chapters": [{
                "index": 1, "title": "The Witches", "duration": 100,
                "size": len(b"fake audio"), "fileName": source.name,
                "localPath": str(source),
            }],
            "downloaded": [1], "tracks": [], "cards": [], "options": {},
        }
        box_saved = jobs._jobs
        box_saved[job_id] = job
        gate = BlockingGate()
        jobs._encode_gate = gate
        prepared = []
        jobs._prepare_worker = lambda jid: prepared.append(jid)
        thread = threading.Thread(target=jobs._local_prepare_worker, args=(job_id,))
        try:
            thread.start()
            assert gate.entered.wait(2), "worker never reached the encode gate"
            assert job["status"] == "preparing", job["status"]
            assert job["stage"] == "Waiting to prepare local files"
            assert json.loads((folder / "job.json").read_text(encoding="utf-8"))["status"] == "preparing"
        finally:
            gate.release.set()
            thread.join(5)
        assert not thread.is_alive()
        assert prepared == [job_id]
        assert (folder / "raw" / job["chapters"][0]["rawName"]).is_file()


def test_deleted_keep_audio_backup_is_not_resurrected_on_restart():
    """delete(..., keep_audio=True) renames a job to '<id>-deleted' as backup.

    That backup must never be loaded as a live Ready-to-publish job again.
    """
    with tempfile.TemporaryDirectory() as tmp, IsolatedJobs(Path(tmp)) as box:
        backup = box.root / "retired-card-deleted"
        backup.mkdir(parents=True)
        (backup / "job.json").write_text(json.dumps({
            "id": "retired-card-deleted", "title": "Retired duplicate",
            "status": "ready", "source": "local", "tracks": [], "cards": [],
        }), encoding="utf-8")
        live = box.root / "normal-card"
        live.mkdir()
        (live / "job.json").write_text(json.dumps({
            "id": "normal-card", "title": "Normal card", "status": "ready",
            "source": "local", "tracks": [], "cards": [],
        }), encoding="utf-8")

        jobs.load_all()

        assert [j["id"] for j in jobs.list_jobs()] == ["normal-card"]
        assert "retired-card-deleted" not in jobs._jobs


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
