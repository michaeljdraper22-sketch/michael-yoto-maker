"""Offline suite for the Yoto connect handshake.

The connect button's flow is: POST /api/yoto/connect -> sign in at Yoto ->
/callback stores the tokens and advances connectedAt -> the waiting app tab
sees the new stamp and refreshes the library. These tests cover the token /
connectedAt half without touching the network.

Run:  python tests\\test_yoto_connect.py
"""

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import config, yoto


class FakeResponse:
    def __init__(self, status=200, data=None, text=""):
        self.status_code = status
        self._data = data or {}
        self.text = text

    def json(self):
        return self._data


def with_config(fn):
    def wrapper():
        old_path, old_cache = config.CONFIG_PATH, config._cache
        old_restrict = config._restrict
        tmp = tempfile.TemporaryDirectory()
        config.CONFIG_PATH = Path(tmp.name) / "config.json"
        config._cache = None
        config._restrict = lambda path: None
        yoto._pending.clear()
        try:
            fn()
        finally:
            yoto._pending.clear()
            config.CONFIG_PATH, config._cache = old_path, old_cache
            config._restrict = old_restrict
            tmp.cleanup()
    wrapper.__name__ = fn.__name__
    return wrapper


def queue_state(state="st-test"):
    yoto._pending[state] = {
        "verifier": "verifier-123",
        "redirect": "http://localhost:8766/callback",
        "clientId": "client-123",
        "scopes": list(yoto.DEFAULT_SCOPES),
        "created": time.time(),
    }
    return state


def fake_token_post(calls, status=200, payload=None):
    payload = payload if payload is not None else {
        "access_token": "ACCESS-SECRET",
        "refresh_token": "REFRESH-SECRET",
        "expires_in": 3600,
    }

    def post(url, json=None, timeout=None, **kwargs):
        calls.append({"url": url, "json": json})
        if status >= 400:
            return FakeResponse(status=status, text="nope")
        return FakeResponse(status=status, data=payload)
    return post


@with_config
def test_exchange_code_stores_tokens_and_connected_at():
    state = queue_state()
    calls = []
    old_post = yoto.requests.post
    yoto.requests.post = fake_token_post(calls)
    try:
        result = yoto.exchange_code("CODE-1", state)
    finally:
        yoto.requests.post = old_post
    assert result["connected"] is True
    y = config.get("yoto")
    assert y["accessToken"] == "ACCESS-SECRET"
    assert y["refreshToken"] == "REFRESH-SECRET"
    assert y["connectedAt"] > 0, y
    assert y["expiresAt"] > int(time.time())
    assert state not in yoto._pending
    assert calls[0]["url"] == "https://login.yotoplay.com/oauth/token"
    assert calls[0]["json"]["code_verifier"] == "verifier-123"
    # public_view exposes the stamp for polling, never the tokens themselves.
    view = config.public_view()["yoto"]
    assert view["connected"] is True
    assert view["connectedAt"] == y["connectedAt"]
    assert view["canEdit"] is True
    blob = repr(view)
    assert "ACCESS-SECRET" not in blob and "REFRESH-SECRET" not in blob


@with_config
def test_silent_refresh_keeps_connected_at_and_disconnect_resets_it():
    state = queue_state("st-one")
    calls = []
    old_post = yoto.requests.post
    yoto.requests.post = fake_token_post(calls)
    try:
        yoto.exchange_code("CODE-1", state)
        stamp = config.get("yoto", "connectedAt")
        config.save({"yoto": {"expiresAt": 0}})
        # A refresh-token exchange must not look like a new sign-in.
        yoto.YotoClient().token()
        assert config.get("yoto", "connectedAt") == stamp
        yoto.disconnect()
        assert config.get("yoto", "connectedAt") == 0
        assert config.get("yoto", "refreshToken") == ""
        assert config.public_view()["yoto"]["connected"] is False
    finally:
        yoto.requests.post = old_post


@with_config
def test_reconnect_advances_the_connected_at_stamp():
    calls = []
    old_post = yoto.requests.post
    yoto.requests.post = fake_token_post(calls)
    try:
        config.save({"yoto": {"connectedAt": 111}})
        yoto.exchange_code("CODE-2", queue_state("st-two"))
        stamp = config.get("yoto", "connectedAt")
        assert stamp > 111, stamp
    finally:
        yoto.requests.post = old_post


@with_config
def test_exchange_code_rejects_stale_state():
    try:
        yoto.exchange_code("CODE", "not-pending")
    except yoto.YotoError as exc:
        assert "expired" in str(exc).lower()
    else:
        raise AssertionError("unknown state must be rejected")


@with_config
def test_exchange_code_reports_yoto_rejection():
    state = queue_state("st-bad")
    old_post = yoto.requests.post
    yoto.requests.post = fake_token_post([], status=400)
    try:
        try:
            yoto.exchange_code("CODE", state)
        except yoto.YotoError as exc:
            assert "400" in str(exc)
        else:
            raise AssertionError("a rejected token exchange must fail")
        assert config.get("yoto", "refreshToken") == ""
    finally:
        yoto.requests.post = old_post


@with_config
def test_authorize_url_requests_every_default_scope_and_redirect():
    config.save({"yoto": {"clientId": "client-abc",
                          "callbackUrl": "http://localhost:8766/callback"}})
    data = yoto.authorize_url()
    assert data["url"].startswith("https://login.yotoplay.com/authorize?")
    import urllib.parse as up
    q = up.parse_qs(up.urlparse(data["url"]).query)
    scopes = q["scope"][0].split()
    for scope in yoto.DEFAULT_SCOPES:
        assert scope in scopes
    assert q["client_id"] == ["client-abc"]
    assert q["redirect_uri"] == ["http://localhost:8766/callback"]
    assert q["code_challenge_method"] == ["S256"]
    assert data["state"] in yoto._pending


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
