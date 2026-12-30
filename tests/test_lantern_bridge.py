"""Tests for the token-protected Lantern bridge and its forwarding boundary.

Run: python tests/test_lantern_bridge.py
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import lantern_bridge
import py7zr
import server
from test_lantern_export import QuietHandler, Sandbox, _verify_manifest_and_map


class QuietBridgeHandler(lantern_bridge.LanternBridgeHandler):
    def log_message(self, fmt, *args):
        pass


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.token = "bridge-test-token-" + ("x" * 32)
        self.box = Sandbox("yoto-test-bridge-")
        self.job, _folder = self.box.add_job(
            "bridge-job", title="Bridge Story", author="Bridge Author", icon_tracks=(1,)
        )
        self.upstream = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.upstream_thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.upstream_thread.start()
        self.bridge = self._start_bridge(
            token=self.token,
            upstream=f"http://127.0.0.1:{self.upstream.server_port}",
            allow_origin="*",
        )

    def _start_bridge(self, *, token, upstream, allow_origin="*", read_timeout=30):
        config = lantern_bridge.BridgeConfig(
            token=token,
            upstream=upstream,
            allow_origin=allow_origin,
            connect_timeout=3,
            read_timeout=read_timeout,
        )
        httpd = lantern_bridge.make_server(
            config, host="127.0.0.1", port=0, handler=QuietBridgeHandler
        )
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd

    def tearDown(self):
        self.bridge.shutdown()
        self.bridge.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.box.close()

    def _request(self, path, *, method="GET", token=None, headers=None, port=None):
        sent = dict(headers or {})
        if token is not None:
            sent["Authorization"] = "Bearer " + token
        connection = http.client.HTTPConnection(
            "127.0.0.1", port if port is not None else self.bridge.server_port, timeout=30
        )
        try:
            connection.request(method, path, headers=sent)
            response = connection.getresponse()
            body = response.read()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, body
        finally:
            connection.close()

    def test_token_required_and_non_lantern_routes_are_not_forwarded(self):
        status, headers, body = self._request("/api/lantern/cards")
        self.assertEqual(status, 401)
        self.assertIn("Bearer", headers.get("www-authenticate", ""))
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertIn(b"token required", body)

        status, _headers, _body = self._request("/api/lantern/cards", token="wrong-" + self.token)
        self.assertEqual(status, 401)

        for path in ("/api/config", "/api/jobs", "/api/iconlab", "/api/job/bridge-job/cover.jpg"):
            status, _headers, _body = self._request(path, token=self.token)
            self.assertEqual(status, 404, path)

        status, _headers, _body = self._request(
            "/api/lantern/cards", method="POST", token=self.token
        )
        self.assertEqual(status, 405)
        status, _headers, _body = self._request(
            "/api/lantern/../api/config", token=self.token
        )
        self.assertEqual(status, 404)
        status, headers, body = self._request("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["service"], "mym-lantern-bridge")

    def test_cors_preflight_allows_bearer_calls_from_a_browser_frontend(self):
        status, headers, body = self._request(
            "/api/lantern/cards",
            method="OPTIONS",
            headers={
                "Origin": "https://lantern.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertIn("Authorization", headers.get("access-control-allow-headers", ""))
        self.assertIn("GET", headers.get("access-control-allow-methods", ""))

    def test_valid_token_lists_cards_and_streams_a_verified_archive(self):
        status, headers, body = self._request("/api/lantern/cards", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-type"), "application/json")
        cards = json.loads(body)["cards"]
        self.assertEqual(len(cards), 1)
        row = cards[0]
        self.assertEqual(row["jobId"], "bridge-job")
        self.assertEqual(row["title"], "Bridge Story")
        self.assertRegex(row["cardId"], r"^mym[A-Za-z0-9]{5}$")
        self.assertEqual(row["archiveUrl"], "/api/lantern/cards/bridge-job/1/archive.7z")

        status, headers, body = self._request(
            "/api/lantern/cards/bridge-job/1/archive.7z?category=sfx", token=self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-type"), "application/x-7z-compressed")
        self.assertIn("attachment;", headers.get("content-disposition", ""))
        self.assertIn("sfx%20-%20Bridge%20Story", headers.get("content-disposition", ""))
        self.assertTrue(body.startswith(b"7z\xbc\xaf'\x1c"))
        out = self.box.root / "bridge-download.7z"
        out.write_bytes(body)
        extract = self.box.root / "bridge-extract"
        extract.mkdir()
        with py7zr.SevenZipFile(out, "r") as archive:
            archive.extractall(extract)
        root = next(path for path in extract.iterdir() if path.is_dir())
        playlist, _mapping, _manifest = _verify_manifest_and_map(root)
        self.assertEqual(playlist["cardId"], row["cardId"])
        self.assertEqual(playlist["metadata"]["category"], "sfx")
        self.assertEqual(playlist["title"], "Bridge Story")

        status, headers, body = self._request(
            "/api/lantern/cards/bridge-job/1/archive.7z?category=sfx",
            method="HEAD",
            token=self.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["content-length"]), 0)
        self.assertEqual(headers.get("content-type"), "application/x-7z-compressed")

    def test_configured_origin_is_scoped_and_upstream_down_is_actionable(self):
        other = self._start_bridge(
            token=self.token,
            upstream=f"http://127.0.0.1:{self.upstream.server_port}",
            allow_origin="https://lantern.example",
        )
        try:
            status, headers, _body = self._request(
                "/healthz", headers={"Origin": "https://lantern.example"}, port=other.server_port
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("access-control-allow-origin"), "https://lantern.example")
            status, headers, _body = self._request(
                "/healthz", headers={"Origin": "https://evil.example"}, port=other.server_port
            )
            self.assertEqual(status, 200)
            self.assertNotIn("access-control-allow-origin", headers)
        finally:
            other.shutdown()
            other.server_close()

        # Reserve then release a loopback port so the bridge points at nothing.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
        probe.close()
        offline = self._start_bridge(
            token=self.token, upstream=f"http://127.0.0.1:{dead_port}", read_timeout=5
        )
        try:
            status, headers, body = self._request(
                "/api/lantern/cards", token=self.token, port=offline.server_port
            )
            self.assertEqual(status, 502)
            self.assertEqual(headers.get("access-control-allow-origin"), "*")
            self.assertIn("Start MYM", json.loads(body)["error"])
        finally:
            offline.shutdown()
            offline.server_close()


class TokenFileTests(unittest.TestCase):
    def test_token_file_is_created_persisted_and_rotated(self):
        old = os.environ.pop("LANTERN_BRIDGE_TOKEN", None)
        try:
            with tempfile.TemporaryDirectory(prefix="yoto-test-bridge-token-") as tmp:
                path = Path(tmp) / "lantern-bridge.json"
                first = lantern_bridge.load_or_create_token(path)
                self.assertGreaterEqual(len(first), 32)
                self.assertEqual(lantern_bridge.load_or_create_token(path), first)
                rotated = lantern_bridge.load_or_create_token(path, rotate=True)
                self.assertNotEqual(rotated, first)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["token"], rotated)
                os.environ["LANTERN_BRIDGE_TOKEN"] = "env-token-" + ("e" * 32)
                self.assertEqual(
                    lantern_bridge.load_or_create_token(path),
                    os.environ["LANTERN_BRIDGE_TOKEN"],
                )
        finally:
            os.environ.pop("LANTERN_BRIDGE_TOKEN", None)
            if old is not None:
                os.environ["LANTERN_BRIDGE_TOKEN"] = old

    def test_short_tokens_and_bad_upstream_are_rejected(self):
        with self.assertRaises(ValueError):
            lantern_bridge.BridgeConfig(token="too-short")
        with self.assertRaises(ValueError):
            lantern_bridge.BridgeConfig(token="x" * 32, upstream="file:///etc/passwd")
        with self.assertRaises(ValueError):
            lantern_bridge.BridgeConfig(token="x" * 32, upstream="https://example.com/path")


if __name__ == "__main__":
    unittest.main(verbosity=2)
