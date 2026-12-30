"""Integration tests for tools/iconlab_lean.py over a real local HTTP adapter.

The fixture runs the real Icon Lab dispatch/functions against a temporary
data store.  Only model execution is replaced with synthetic saved raws; the
helper itself always talks HTTP and never calls those functions directly.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image

from service import iconlab, iconlab_worker
from test_iconlab import Sandbox, png_bytes
from tools import iconlab_lean as lean


class ApiAdapter(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status: int, data: bytes, mime: str):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method: str):
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b""
        body = None
        if method in ("POST", "PATCH", "PUT") and raw_body:
            body = json.loads(raw_body.decode("utf-8"))
        try:
            result = iconlab.dispatch(method, parts.path, query, body, raw=raw_body if not body else None,
                                      headers=dict(self.headers.items()))
            if isinstance(result, dict) and "__file__" in result:
                target = Path(result["__file__"])
                return self._send(200, target.read_bytes(), result.get("mime") or "image/png")
            data = json.dumps(result, ensure_ascii=False).encode("utf-8")
            return self._send(200, data, "application/json")
        except iconlab.IconLabError as exc:
            return self._send(exc.status, json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"), "application/json")
        except Exception as exc:
            traceback.print_exc()
            return self._send(500, json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}).encode("utf-8"), "application/json")

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")


@contextlib.contextmanager
def live_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ApiAdapter)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def call(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lean.main(argv)
    text = out.getvalue().strip()
    assert len(text.encode("utf-8")) <= lean.MAX_STDOUT_BYTES, (len(text.encode("utf-8")), text[-200:])
    return rc, text, err.getvalue().strip()


def _save_fake_result(job_id: str, seed: int):
    job = iconlab._read_json(iconlab._job_path(job_id))
    pid = job["projectId"]
    with iconlab._project_lock(pid):
        project = iconlab._load_project(pid)
        for i, slot_doc in enumerate(job["slots"]):
            slot = slot_doc["slot"]
            rid = iconlab_worker._raw_id(job_id, slot)
            rel = "raws/%s.png" % rid
            dest = iconlab._project_dir(pid) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = png_bytes((320, 320), seed + i)
            dest.write_bytes(data)
            project["raws"].append({
                "id": rid, "slot": slot, "round": job["round"], "version": slot_doc["version"],
                "label": "%s · Round %s · v%s" % (slot, job["round"], slot_doc["version"]),
                "origin": "generated-starter", "jobId": job_id, "file": rel, "sha256": iconlab._sha(data),
                "bytes": len(data), "width": 320, "height": 320, "createdAt": iconlab.utcnow(),
                "shortlisted": False, "mark": "", "feedback": "", "feedbackHistory": [],
                "parentRawId": None, "feedbackUsed": "", "briefSnapshot": project["brief"],
                "generation": {"engine": iconlab.MINIMAX_IMAGE_ENGINE}, "referencesUsed": [],
            })
            iconlab._asset_add(project, rid, rel, "image/png")
        iconlab._write_json(iconlab._project_path(pid), project)
    job["status"] = "running"
    job["startedAt"] = iconlab.utcnow()
    job["progress"].update(completed=len(job["slots"]), total=len(job["slots"]),
                           completedSlots=[s["slot"] for s in job["slots"]], phase="running", label="Fixture complete")
    iconlab._write_json(iconlab._job_path(job_id), job)
    iconlab_worker._finalize_job(job_id, "done")


def test_mini_lean_fixture_end_to_end_over_http():
    box = Sandbox()
    try:
        box.patch(iconlab, "_runtime_ready", lambda *a, **k: (True, []))
        box.patch(iconlab, "_preferred_image_engine", lambda rt=None: iconlab.MINIMAX_IMAGE_ENGINE)
        box.patch(iconlab, "_spawn_worker_locked", lambda *a, **k: None)
        with live_api() as base, tempfile.TemporaryDirectory(prefix="lean-mini-") as td:
            out = Path(td) / "evidence"
            out.mkdir()
            plan = {"run": "mini-lean", "collection": "The BFG", "chapters": [
                {"n": 1, "title": "One Hero", "tier": "hero", "pilot": True,
                 "brief": {"hero": "A small bold captain", "mustShow": "A raised red lantern", "layout": "centred bust",
                           "palette": "gold, navy, red", "extra": "Keep one clear face", "notes": "Synthetic fixture",
                           "style": "Chunky hand-drawn storybook cartoon with thick dark ink outline and warm colour."}},
                {"n": 2, "title": "Two Emblem", "tier": "object", "pilot": True,
                 "brief": {"hero": "One bright green bottle", "mustShow": "Fizzing purple bubbles", "layout": "single symbolic object",
                           "palette": "green, violet, cream", "extra": "No people", "notes": "Synthetic fixture",
                           "style": "Chunky hand-drawn storybook cartoon with thick dark ink outline and warm colour."}},
            ]}
            (out / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            common = ["--url", base, "--run", "mini-lean", "--out", str(out)]
            rc, text, err = call(common + ["create"])
            assert rc == 0 and "CREATED=2" in text and "briefs_set=2" in text, (text, err)
            rc, text, err = call(common + ["create"])
            assert rc == 0 and "CREATED=0" in text and "existing=2" in text, (text, err)
            rows = [p for p in iconlab.list_projects() if p["id"].startswith("mini-lean-")]
            assert len(rows) == 2
            assert [p["rawCount"] for p in rows] == [0, 0]
            rc, text, err = call(common + ["queue", "--lean", "--pilot"])
            assert rc == 0 and "QUEUED=2" in text and "lean=True" in text, (text, err)
            jobs = [iconlab._read_json(p) for p in sorted((box.store / "jobs").glob("*.json"))]
            jobs = [j for j in jobs if str(j.get("projectId", "")).startswith("mini-lean-")]
            assert len(jobs) == 2
            by_pid = {j["projectId"]: j for j in jobs}
            assert [len(by_pid[rows[0]["id"]]["slots"]), len(by_pid[rows[1]["id"]]["slots"])] == [4, 2]
            assert by_pid[rows[0]["id"]]["sourceCount"] == 4 and by_pid[rows[1]["id"]]["sourceCount"] == 2
            for index, row in enumerate(rows):
                _save_fake_result(by_pid[row["id"]]["id"], 200 + index * 5)
            rc, text, err = call(common + ["status"])
            assert rc == 0 and "\n" not in text and "raws_done=2/2" in text and "winners=0/2" in text, text
            rc, text, err = call(common + ["sheets", "--pending"])
            assert rc == 0 and text.startswith("SHEETS=2"), (text, err)
            sheet_paths = text.splitlines()[1:]
            assert len(sheet_paths) == 2 and all(Path(p).is_file() for p in sheet_paths)
            for p in sheet_paths:
                with Image.open(p) as im:
                    assert im.width > 1024 and im.height > 1100
                    assert im.width == 1060 and im.height == 1180
            rc, text, err = call(common + ["firstpass", "1", "2"])
            assert rc == 0 and len(text.splitlines()) == 2
            assert all(Path(p).is_file() for p in text.splitlines())
            rc, text, err = call(common + ["batch-board", "1", "2"])
            assert rc == 0 and text.startswith("RAW_BOARD ") and "01 A=" in text and "02 A=" in text, (text, err)
            raw_board = Path(text.splitlines()[0].split(" ", 1)[1])
            assert raw_board.is_file()
            rc, text, err = call(common + ["shortlist", "1", "B"])
            assert rc == 0 and "candidates=8" in text and "slot=B" in text, (text, err)
            rc, text, err = call(common + ["shortlist", "2", "A"])
            assert rc == 0 and "candidates=8" in text, (text, err)
            rc, text, err = call(common + ["batch-board", "1", "2", "--finals"])
            assert rc == 0 and text.startswith("FINAL_BOARD ") and "BC=" in text and "CV=" in text, (text, err)
            assert "SC=" not in text and "PC=" not in text
            finals_board = Path(text.splitlines()[0].split(" ", 1)[1])
            assert finals_board.is_file()
            rc, text, err = call(common + ["board", "1"])
            assert rc == 0 and text.startswith("BOARD ") and "BV=" in text, (text, err)
            rc, text, err = call(common + ["board", "1", "--all"])
            assert rc == 0 and "SC=" in text and "PC=" in text, (text, err)
            why1 = out / "why-01.txt"
            why1.write_text("The vivid balanced icon keeps the red lantern and face clearest at tiny size.", encoding="utf-8")
            rc, text, err = call(common + ["decide", "1", "B", "BV", "--why-file", str(why1)])
            assert rc == 0 and text.startswith("DECIDED 01") and "cand=BV" in text, (text, err)
            p1 = iconlab.get_project(rows[0]["id"], ensure_legacy=False)
            assert p1["winner"]["candidateId"].endswith("--s2-vivid")
            assert p1["winner"]["rawId"] == next(r["id"] for r in p1["raws"] if r["slot"] == "B")
            assert {r["slot"]: r["mark"] for r in p1["raws"]} == {"A": "reject", "B": "favourite", "C": "reject", "D": "reject"}
            ledger_path = out / "decisions" / "decisions.json"
            assert len(json.loads(ledger_path.read_text(encoding="utf-8"))["decisions"]) == 1
            rc, text, err = call(common + ["decide", "1", "B", "BV", "--why-file", str(why1)])
            assert rc == 0 and "(already)" in text, (text, err)
            assert len(json.loads(ledger_path.read_text(encoding="utf-8"))["decisions"]) == 1
            why2 = out / "why-02.txt"
            why2.write_text("Crisp classic gives the green bottle its strongest outline; bubbles survive as bright violet shapes.", encoding="utf-8")
            rc, text, err = call(common + ["decide", "2", "A", "CC", "--why-file", str(why2)])
            assert rc == 0 and "cand=CC" in text, (text, err)
            rc, text, err = call(common + ["verify-all"])
            assert rc == 0 and text.startswith("VERIFY OK 2/2"), (text, err)
            report = json.loads((out / "verify.json").read_text(encoding="utf-8"))
            assert report["ok"] is True and report["checked"] == 2 and not report["issues"]
            assert all(s["advisoryOnly"] for s in report["advisorySmoke"])
            rc, text, err = call(common + ["status"])
            assert rc == 0 and "winners=2/2" in text and "verify-all" in text, text
            # No decision path may approve/apply/rollback; these projects are local winners only.
            for row in rows:
                final = iconlab.get_project(row["id"], ensure_legacy=False)
                assert final["state"] == "winner_chosen" and final["approval"] is None and final["applies"] == [] and final["rollbacks"] == []
            print("PASS mini fixture: 2 chapters, 6 raws, 16 official candidates; helper stdout max", lean.MAX_STDOUT_BYTES)
    finally:
        box.restore()


if __name__ == "__main__":
    try:
        test_mini_lean_fixture_end_to_end_over_http()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
