"""Single-instance server guard: a losing duplicate cannot touch live state."""
from __future__ import annotations

import contextlib
import io
import json
import socket
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import server
from service import iconlab


class _Quiet(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_exclusive_listener_rejects_second_bind_to_same_live_port():
    first = server.Server(("127.0.0.1", 0), _Quiet)
    try:
        port = first.server_address[1]
        try:
            second = server.Server(("127.0.0.1", port), _Quiet)
        except OSError:
            second = None
        assert second is None, "a second server bound the live port (Windows SO_REUSEADDR regression)"
    finally:
        first.server_close()


def test_duplicate_main_returns_error_before_any_startup_or_shutdown_side_effect():
    with tempfile.TemporaryDirectory(prefix="iconlab-duplicate-guard-") as td:
        temp = Path(td)
        (temp / "runtime").mkdir()
        sample_files = {
            "engine.json": json.dumps({"state": "running", "activeJob": "job-live", "workerPid": 4242}),
            "worker.pid": json.dumps({"pid": 4242, "managedBy": "iconlab_worker"}),
            "jobs/job-live.json": json.dumps({"id": "job-live", "status": "running", "progress": {"completed": 1, "total": 4}}),
        }
        before = {}
        for rel, content in sample_files.items():
            path = temp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            before[rel] = path.read_bytes()
        live = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
        port = live.server_address[1]
        old_port, old_host = server.PORT, server.HOST
        names = [
            (server, "Server", live.__class__), (server, "PORT", port), (server, "HOST", "127.0.0.1"),
            (server.iconlab, "startup", iconlab.startup), (server.iconlab, "shutdown", iconlab.shutdown),
            (server.jobs, "load_all", server.jobs.load_all), (server.diagnostics, "setup", server.diagnostics.setup),
            (server.diagnostics, "crumb", server.diagnostics.crumb), (server.diagnostics, "shutdown", server.diagnostics.shutdown),
            (server, "_legacy_redirect", server._legacy_redirect),
        ]
        original = [(obj, name, getattr(obj, name)) for obj, name, _ in names]
        calls = []
        try:
            server.PORT, server.HOST = port, "127.0.0.1"
            server.Server = server.__dict__["Server"]  # actual exclusive Server class
            server.jobs.load_all = lambda: calls.append("jobs.load_all")
            server.diagnostics.setup = lambda: None
            server.diagnostics.crumb = lambda *a, **k: None
            server.diagnostics.shutdown = lambda: calls.append("diagnostics.shutdown")
            server.iconlab.startup = lambda: calls.append("iconlab.startup")
            server.iconlab.shutdown = lambda: calls.append("iconlab.shutdown")
            server._legacy_redirect = lambda: calls.append("_legacy_redirect")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = server.main()
            assert rc == 1, rc
            assert "Port %d is already in use" % port in out.getvalue()
            assert "iconlab.startup" not in calls and "iconlab.shutdown" not in calls and "_legacy_redirect" not in calls
            for rel, data in before.items():
                assert (temp / rel).read_bytes() == data, "losing duplicate changed " + rel
        finally:
            for obj, name, value in original:
                setattr(obj, name, value)
            live.server_close()
            assert (server.PORT, server.HOST) == (old_port, old_host)


def test_normal_main_still_binds_then_starts_and_shuts_down_once():
    calls = []

    class FakeServer:
        def __init__(self, address, handler):
            calls.append("bind")
            self.address = address
        def serve_forever(self):
            calls.append("serve")
        def server_close(self):
            calls.append("close")

    names = [
        (server, "Server", FakeServer), (server, "PORT", server.PORT), (server, "HOST", server.HOST),
        (server.iconlab, "startup", iconlab.startup), (server.iconlab, "shutdown", iconlab.shutdown),
        (server.jobs, "load_all", server.jobs.load_all), (server.diagnostics, "setup", server.diagnostics.setup),
        (server.diagnostics, "crumb", server.diagnostics.crumb), (server.diagnostics, "shutdown", server.diagnostics.shutdown),
        (server, "_legacy_redirect", server._legacy_redirect),
    ]
    original = [(obj, name, getattr(obj, name)) for obj, name, _ in names]
    try:
        server.Server = FakeServer
        server.jobs.load_all = lambda: calls.append("jobs.load_all")
        server.diagnostics.setup = lambda: None
        server.diagnostics.crumb = lambda *a, **k: None
        server.diagnostics.shutdown = lambda: calls.append("diag.shutdown")
        server._legacy_redirect = lambda: calls.append("legacy")
        server.iconlab.startup = lambda: calls.append("startup")
        server.iconlab.shutdown = lambda: calls.append("shutdown")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = server.main()
        assert rc == 0, rc
        assert calls.count("startup") == 1 and calls.count("shutdown") == 1
        assert calls.index("bind") < calls.index("startup") < calls.index("serve") < calls.index("shutdown")
    finally:
        for obj, name, value in original:
            setattr(obj, name, value)


if __name__ == "__main__":
    for fn in (test_exclusive_listener_rejects_second_bind_to_same_live_port,
               test_duplicate_main_returns_error_before_any_startup_or_shutdown_side_effect,
               test_normal_main_still_binds_then_starts_and_shuts_down_once):
        fn()
        print("PASS", fn.__name__)
    print("3/3 passed")
