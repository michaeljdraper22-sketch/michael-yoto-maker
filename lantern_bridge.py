"""A small token-protected public front door for MYM's Lantern export API.

Run this next to the normal MYM server and point a tunnel at this process (port
8799), not at MYM itself. Only GET/HEAD/OPTIONS under /api/lantern and a health
check are reachable here; the rest of MYM stays on localhost. Every API request
requires ``Authorization: Bearer <token>``.

    python lantern_bridge.py
    cloudflared tunnel --url http://127.0.0.1:8799

See docs/LANTERN-EXPORT.md for the sharing steps and security boundary.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service import appinfo  # noqa: E402


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8799
DEFAULT_UPSTREAM = "http://127.0.0.1:8766"
DEFAULT_ORIGIN = "*"
TOKEN_FILE_NAME = "lantern-bridge.json"
_MIN_TOKEN_LEN = 24


@dataclass(frozen=True)
class BridgeConfig:
    token: str
    upstream: str = DEFAULT_UPSTREAM
    allow_origin: str = DEFAULT_ORIGIN
    connect_timeout: float = 10.0
    read_timeout: float = 3600.0

    def __post_init__(self):
        if len(str(self.token or "")) < _MIN_TOKEN_LEN:
            raise ValueError("The bridge token must be at least 24 characters.")
        parsed = urllib.parse.urlsplit(str(self.upstream))
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("upstream must be an http(s) URL, e.g. http://127.0.0.1:8766")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("upstream must be a base URL without a path or query.")


def default_token_path() -> Path:
    return appinfo.data_dir() / TOKEN_FILE_NAME


def load_or_create_token(path: Path | None = None, *, rotate: bool = False) -> str:
    """Use ``LANTERN_BRIDGE_TOKEN`` or a persistent private token file."""
    env = str(os.environ.get("LANTERN_BRIDGE_TOKEN") or "").strip()
    if env:
        if len(env) < _MIN_TOKEN_LEN:
            raise ValueError("LANTERN_BRIDGE_TOKEN must be at least 24 characters.")
        return env
    target = Path(path) if path is not None else default_token_path()
    if not rotate and target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            token = str(data.get("token") or "").strip()
            if len(token) >= _MIN_TOKEN_LEN:
                return token
        except (OSError, ValueError, TypeError):
            pass
    token = secrets.token_urlsafe(32)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "token": token,
                "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "note": "Private bearer token for the MYM Lantern bridge. Do not commit or publish.",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return token


def _allowed_path(path: str) -> bool:
    if path == "/healthz":
        return True
    if path != "/api/lantern" and not path.startswith("/api/lantern/"):
        return False
    # Be conservative about dot segments before forwarding upstream.
    return "/../" not in path and not path.endswith("/..") and "/./" not in path


class LanternBridgeHandler(BaseHTTPRequestHandler):
    server_version = "MYMLanternBridge/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def bridge(self) -> BridgeConfig:
        return self.server.bridge_config  # type: ignore[attr-defined]

    def _origin_allowed(self) -> str:
        configured = str(self.bridge.allow_origin or "").strip()
        origin = str(self.headers.get("Origin") or "").strip()
        if configured == "*":
            return "*"
        choices = {item.strip() for item in configured.split(",") if item.strip()}
        if origin and origin in choices:
            return origin
        return ""

    def _send_cors(self) -> None:
        origin = self._origin_allowed()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            if origin != "*":
                self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Length")

    def _json(self, status: int, payload: dict, *, extra: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self._send_cors()
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _authorized(self) -> bool:
        header = str(self.headers.get("Authorization") or "").strip()
        scheme, _, supplied = header.partition(" ")
        if scheme.lower() != "bearer" or not supplied:
            return False
        return hmac.compare_digest(supplied.strip(), self.bridge.token)

    def _parsed_path(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    def do_OPTIONS(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = self._parsed_path()
        if not _allowed_path(path):
            return self._json(404, {"error": "Not found"})
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self._send_cors()
        self.end_headers()
        self.close_connection = True

    def do_GET(self):  # noqa: N802
        self._handle_read("GET")

    def do_HEAD(self):  # noqa: N802
        self._handle_read("HEAD")

    def do_POST(self):  # noqa: N802
        path = self._parsed_path()
        if not _allowed_path(path) or path == "/healthz":
            return self._json(404, {"error": "Not found"})
        return self._json(405, {"error": "The Lantern bridge is read-only."})

    do_PUT = do_POST
    do_PATCH = do_POST
    do_DELETE = do_POST

    def _handle_read(self, method: str) -> None:
        path = self._parsed_path()
        if not _allowed_path(path):
            return self._json(404, {"error": "Not found"})
        if path == "/healthz":
            return self._json(200, {"ok": True, "service": "mym-lantern-bridge"})
        if not self._authorized():
            return self._json(
                401,
                {"error": "Lantern bridge token required."},
                extra={"WWW-Authenticate": 'Bearer realm="mym-lantern"'},
            )

        upstream = self.bridge.upstream.rstrip("/") + self.path
        headers = {"Accept": self.headers.get("Accept") or "*/*"}
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        session = requests.Session()
        session.trust_env = False
        try:
            response = session.request(
                method,
                upstream,
                headers=headers,
                stream=True,
                timeout=(self.bridge.connect_timeout, self.bridge.read_timeout),
            )
        except requests.RequestException:
            session.close()
            return self._json(
                502,
                {
                    "error": (
                        "MYM is not answering. Start MYM on its normal port "
                        "(usually 8766) and try again."
                    )
                },
            )

        try:
            self.send_response(response.status_code)
            for name in (
                "Content-Type",
                "Content-Length",
                "Content-Disposition",
                "Cache-Control",
                "X-Content-Type-Options",
            ):
                value = response.headers.get(name)
                if value:
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self._send_cors()
            self.end_headers()
            self.close_connection = True
            if method == "HEAD":
                return
            try:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    if chunk:
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
        finally:
            response.close()
            session.close()


class LanternBridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, config: BridgeConfig, handler=LanternBridgeHandler):
        super().__init__(address, handler)
        self.bridge_config = config

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_server(
    config: BridgeConfig,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    handler=LanternBridgeHandler,
) -> LanternBridgeServer:
    return LanternBridgeServer((host, int(port)), config, handler=handler)


def _start_tunnel(base_url: str):
    """Launch a no-account Cloudflare quick tunnel and echo its public URL."""
    executable = shutil.which("cloudflared")
    if not executable:
        return None
    try:
        process = subprocess.Popen(
            [executable, "tunnel", "--url", base_url],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError:
        return None
    announced = threading.Event()

    def pump():
        if process.stdout is None:
            return
        for line in process.stdout:
            text = line.rstrip()
            print("  [cloudflared] " + text, flush=True)
            match = re.search(r"https://[A-Za-z0-9-]+\.trycloudflare\.com", text)
            if match and not announced.is_set():
                announced.set()
                print("\n  PUBLIC URL: " + match.group(0), flush=True)
                print("  Send this URL and the share token privately to Lantern.\n", flush=True)

    threading.Thread(target=pump, daemon=True, name="lantern-cloudflared").start()
    return process


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Token-protected public front door for MYM's read-only Lantern API."
    )
    parser.add_argument("--host", default=os.environ.get("LANTERN_BRIDGE_HOST", DEFAULT_HOST))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("LANTERN_BRIDGE_PORT", DEFAULT_PORT))
    )
    parser.add_argument(
        "--upstream",
        default=os.environ.get("LANTERN_BRIDGE_UPSTREAM", DEFAULT_UPSTREAM),
    )
    parser.add_argument(
        "--allow-origin",
        default=os.environ.get("LANTERN_BRIDGE_ALLOW_ORIGIN", DEFAULT_ORIGIN),
        help="CORS origin (default *; bearer auth is always required).",
    )
    parser.add_argument(
        "--new-token", action="store_true", help="Rotate the saved token before starting."
    )
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Also run a temporary Cloudflare quick tunnel (cloudflared must be installed).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        token = load_or_create_token(rotate=bool(args.new_token))
        config = BridgeConfig(
            token=token,
            upstream=args.upstream,
            allow_origin=args.allow_origin,
        )
        server = make_server(config, host=args.host, port=args.port)
    except (OSError, ValueError) as exc:
        print(f"Could not start Lantern bridge: {exc}")
        return 1
    base = f"http://{args.host}:{server.server_port}"
    upstream = args.upstream.rstrip("/")
    print("MYM Lantern bridge")
    print(f"  Local API:    {base}/api/lantern")
    print(f"  Upstream:     {upstream}")
    print(f"  Share token:  {token}")
    print("  Start MYM normally first, then keep this process running.")
    print("  Manual tunnel: cloudflared tunnel --url " + base)
    print("  Send Lantern the https://...trycloudflare.com URL and the token separately.")
    print("  Only /api/lantern*, OPTIONS and /healthz are exposed through this bridge.")
    print("  Press Ctrl+C to stop.")
    tunnel = None
    if args.tunnel:
        tunnel = _start_tunnel(base)
        if tunnel is None:
            print(
                "\n  cloudflared was not found. Install it with:\n"
                "      winget install --id Cloudflare.cloudflared -e\n"
                "  then reopen the terminal and run this command again.\n"
            )
            server.server_close()
            return 1
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if tunnel is not None:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tunnel.kill()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
