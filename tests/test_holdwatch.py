"""Offline suite for service/holdwatch.py — ready Libby holds become cards.

Run:  python tests\\test_holdwatch.py
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import holdwatch, libby


class Patcher:
    def __init__(self, obj, **attrs):
        self.obj = obj
        self.attrs = attrs
        self.old = {}

    def __enter__(self):
        for name, value in self.attrs.items():
            self.old[name] = getattr(self.obj, name)
            setattr(self.obj, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self.old.items():
            setattr(self.obj, name, value)
        return False


def _hold(title_id="5612233", available=True, media="audiobook"):
    return {
        "id": title_id,
        "cardId": "100000001",
        "title": "The Hobbit",
        "firstCreatorName": "J.R.R. Tolkien",
        "type": {"id": media},
        "overDriveFormat": {"id": "audiobook-overdrive"},
        "covers": {"cover300Wide": {"href": "https://c/hobbit.jpg"}},
        "isAvailable": available,
        "holdListPosition": None if available else 3,
        "estimatedWaitDays": 0 if available else 4,
        "autoBorrow": False,
        "placedDate": "2026-12-15T01:00:00Z",
    }


def _loan(title_id="5612233", media="audiobook"):
    return {
        "id": title_id,
        "cardId": "100000001",
        "title": "The Hobbit",
        "firstCreatorName": "J.R.R. Tolkien",
        "type": {"id": media},
        "overDriveFormat": {"id": "audiobook-overdrive"},
        "covers": {"cover300Wide": {"href": "https://c/hobbit.jpg"}},
        "isReturnable": True,
    }


def _run(state_sync, *, configured=True, state_path=None):
    calls = {"borrow": [], "download": [], "create": [], "link": []}

    def fake_status():
        return {"configured": configured}

    def fake_sync(force=False):
        return state_sync

    def fake_borrow(title_id, fmt="audiobook"):
        calls["borrow"].append((title_id, fmt))
        return {"sourceId": title_id, "borrowed": True}

    def fake_start_download(title_id):
        calls["download"].append(title_id)
        return {"status": "done", "path": r"C:\tmp\%s.mp3" % title_id,
                "title": "The Hobbit", "author": "J.R.R. Tolkien"}

    def fake_download_state(title_id):
        return {"status": "done", "path": r"C:\tmp\%s.mp3" % title_id,
                "title": "The Hobbit", "author": "J.R.R. Tolkien"}

    def fake_create_local(paths, *, title="", author="", options=None):
        calls["create"].append((list(paths), title, author))
        return {"id": "the-hobbit", "title": title, "author": author}

    def fake_link_download_job(title_id, job_id):
        calls["link"].append((title_id, job_id))

    with Patcher(holdwatch, state_path=lambda: Path(state_path)), \
         Patcher(libby, status=fake_status, sync=fake_sync,
                 borrow=fake_borrow, start_download=fake_start_download,
                 download_state=fake_download_state,
                 link_download_job=fake_link_download_job,
                 library_key=lambda text=None: "examplelib"), \
         Patcher(holdwatch.jobs, create_local=fake_create_local):
        summary = holdwatch.check_ready_holds(background=False)
    return summary, calls


def test_ready_audiobook_hold_is_borrowed_downloaded_and_made_into_a_card():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
                 "loans": [], "holds": [_hold(available=True)]}
        summary, calls = _run(state, state_path=path)
        assert summary["ready"] == 1
        assert calls["borrow"] == [("5612233", "audiobook")]
        assert calls["download"] == ["5612233"]
        assert calls["create"] == [(
            [r"C:\tmp\5612233.mp3"], "The Hobbit", "J.R.R. Tolkien")]
        assert calls["link"] == [("5612233", "the-hobbit")]
        saved = json.loads(path.read_text(encoding="utf-8"))
        entry = saved["holds"]["5612233"]
        assert entry["status"] == "done" and entry["jobId"] == "the-hobbit"


def test_watched_hold_that_libby_auto_borrowed_becomes_a_card_without_reborrow():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        with Patcher(holdwatch, state_path=lambda: path):
            holdwatch.track_hold(libby._hold_row(_hold(available=False),
                                                "examplelib"))
        state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
                 "loans": [_loan()], "holds": []}
        summary, calls = _run(state, state_path=path)
        assert summary["ready"] == 1
        assert calls["borrow"] == [], "the auto-borrow loan needs no borrow call"
        assert calls["download"] == ["5612233"]
        assert len(calls["create"]) == 1


def test_unready_hold_waits_then_triggers_when_available():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        hold = _hold(available=False)
        state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
                 "loans": [], "holds": [hold]}
        summary, calls = _run(state, state_path=path)
        assert summary["ready"] == 0 and calls["download"] == []
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["holds"]["5612233"]["status"] == "watching"
        assert saved["holds"]["5612233"]["position"] == 3

        hold["isAvailable"] = True
        summary, calls = _run(state, state_path=path)
        assert summary["ready"] == 1 and calls["download"] == ["5612233"]
        assert len(calls["create"]) == 1


def test_done_hold_is_not_downloaded_twice():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
                 "loans": [], "holds": [_hold(available=True)]}
        _, first = _run(state, state_path=path)
        assert len(first["create"]) == 1
        summary, second = _run(state, state_path=path)
        assert summary["ready"] == 0
        assert second["download"] == [] and second["create"] == []


def test_ebook_hold_is_skipped_for_auto_card():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
                 "loans": [], "holds": [_hold(available=True, media="ebook")]}
        summary, calls = _run(state, state_path=path)
        assert summary["ready"] == 0
        assert calls["download"] == [] and calls["create"] == []
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["holds"]["5612233"]["status"] == "skipped"


def test_check_skips_without_libby_credentials():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        state = {"cards": [], "loans": [], "holds": [_hold()]}
        summary, calls = _run(state, configured=False, state_path=path)
        assert "skipped" in summary
        assert calls["download"] == [] and calls["create"] == []


def test_forget_library_drops_only_that_librarys_holds():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hold-watch.json"
        path.write_text(json.dumps({"holds": {
            "1": {"librarySlug": "examplelib", "title": "One"},
            "2": {"librarySlug": "otherlib", "title": "Two"},
        }}), encoding="utf-8")
        with Patcher(holdwatch, state_path=lambda: path):
            out = holdwatch.forget_library("examplelib")
            saved = json.loads(path.read_text(encoding="utf-8"))
        assert out == {"ok": True, "removed": 1}
        assert list(saved["holds"]) == ["2"]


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
