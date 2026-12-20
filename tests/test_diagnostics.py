"""Offline suite for opt-in diagnostics and the report relay client.

Run:  python tests\\test_diagnostics.py
"""

import json
import logging
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import config, diagnostics

_TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
config.APP_DIR = Path(_TMP.name)
config.CONFIG_PATH = config.APP_DIR / "config.json"
config._cache = None
config._restrict = lambda path: None


class FakeResponse:
    def __init__(self, status=201, data=None):
        self.status_code = status
        self._data = data if data is not None else {}

    def json(self):
        return self._data


class Patcher:
    def __init__(self, **attrs):
        self.attrs = attrs
        self.old = {}

    def __enter__(self):
        for name, value in self.attrs.items():
            self.old[name] = getattr(diagnostics, name)
            setattr(diagnostics, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self.old.items():
            setattr(diagnostics, name, value)
        return False


def _reset_config():
    try:
        config.CONFIG_PATH.unlink()
    except OSError:
        pass
    config._cache = None


def test_scrub_redacts_credentials_emails_paths_and_cards():
    raw = (
        '{"cardNumber":"4111111111111111","pin":"9876",'
        '"accessToken":"ya29.SECRET","email":"reader@example.com"} '
        "https://user:pa55@cdn.example/x?token=abc123&Signature=sig&Expires=99 "
        "Authorization: Bearer eyJhbGciOi.SECRET "
        r"C:\Users\alice\AppData\Local\Michael Yoto Maker\secret.txt "
        "card 5555555555554444 call me at alice@example.org"
    )
    out = diagnostics.scrub(raw)
    for secret in ("4111111111111111", "9876", "ya29.SECRET",
                   "reader@example.com", "pa55", "abc123", "sig",
                   "eyJhbGciOi.SECRET", "alice", "5555555555554444",
                   "alice@example.org"):
        assert secret not in out, secret
    assert '"cardNumber": "REDACTED"' in out
    assert "<path>" in out
    assert "REDACTED@example.invalid" in out


def test_build_report_omits_config_secrets_titles_and_library_names():
    _reset_config()
    config.save({
        "library": {
            "sources": [{
                "slug": "secretlib", "name": "Secret Library Name",
                "ils": "secretils", "cardNumber": "CARD-SECRET-1234",
                "pin": "PIN-SECRET-99",
            }],
            "identity": "CHIP-SECRET-TOKEN",
        },
        "yoto": {"clientId": "CID-SECRET", "email": "owner@example.com",
                 "refreshToken": "REFRESH-SECRET"},
        "deepseek": {"apiKey": "sk-SECRET"},
        "archive": {"contactEmail": "owner@example.com"},
        "diagnostics": {"relayUrl": "https://relay.example.test"},
    })
    report = diagnostics.build_report(
        "bug",
        "Borrow failed for card CARD-SECRET-1234 (owner@example.com)",
        client={
            "view": "discover",
            "crumbs": [{"text": "action libby-borrow view=discover"}],
            "errors": [{"type": "error", "message": "boom at "
                        r"C:\Users\alice\.yoto-maker\config.json"}],
            "stats": {"clicks": 3},
        },
    )
    blob = report["title"] + "\n" + report["markdown"]
    for secret in ("CARD-SECRET-1234", "PIN-SECRET-99", "CHIP-SECRET-TOKEN",
                   "CID-SECRET", "REFRESH-SECRET", "sk-SECRET",
                   "owner@example.com", "Secret Library Name", "secretlib",
                   "secretils", "alice"):
        assert secret not in blob, secret
    assert '"libby_libraries": 1' in blob
    assert '"libby_cards_saved": 1' in blob
    assert '"view": "discover"' in blob
    assert report["category"] == "bug"
    assert report["title"].startswith("[Bug] MYM ")
    assert len(report["markdown"]) <= diagnostics.BODY_CAP


def test_send_report_posts_redacted_payload_and_records_sent():
    _reset_config()
    config.save({"diagnostics": {"relayUrl": "https://relay.example.test"}})
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers, timeout))
        return FakeResponse(201, {
            "ok": True, "number": 7,
            "issueUrl": "https://github.com/example/repo/issues/7",
        })

    fake_requests = type("R", (), {"post": staticmethod(fake_post),
                                   "RequestException": Exception})
    with Patcher(requests=fake_requests):
        out = diagnostics.send_report(
            "feedback", "Please add a thing; my card is 4111111111111111")
    assert out["ok"] is True and out["number"] == 7
    assert calls[0][0] == "https://relay.example.test/report"
    payload = calls[0][1]
    assert payload["category"] == "feedback"
    assert payload["appVersion"]
    assert payload["installId"]
    assert "4111111111111111" not in payload["body"]
    assert payload["title"].startswith("[Feedback] MYM ")
    saved = config.get("diagnostics")
    assert saved["lastSent"] > 0
    assert saved["lastError"] == ""


def test_issue_link_builds_prefilled_github_url_and_full_report():
    _reset_config()
    out = diagnostics.issue_link(
        "feedback", "Please add X; card 4111111111111111",
        client={
            "view": "discover",
            "crumbs": [{"text": "action search view=discover"}],
            "errors": [{"type": "error", "message": "boom at "
                        r"C:\Users\alice\config.json"}],
        })
    url = out["issueUrl"]
    assert url.startswith(diagnostics.appinfo.GITHUB_REPO.join(
        ["https://github.com/", "/issues/new?"]))
    import urllib.parse
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert query["labels"] == ["feedback"]
    assert query["title"][0].startswith("[Feedback] MYM ")
    short_body = query["body"][0]
    assert "4111111111111111" not in short_body
    assert "alice" not in short_body
    assert len(short_body) <= 3100
    assert "What was reported" in short_body
    assert "Recent actions" in short_body
    assert "## What was reported" in out["markdown"]
    assert len(out["markdown"]) >= len(short_body)


def test_send_report_requires_relay_and_rate_limits_auto():
    _reset_config()
    try:
        diagnostics.send_report("bug", "hello")
        raise AssertionError("expected DiagnosticsError without a relay")
    except diagnostics.DiagnosticsError as exc:
        assert "not configured" in str(exc)

    config.save({"diagnostics": {"relayUrl": "https://relay.example.test",
                                 "enabled": True}})
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        return FakeResponse(201, {"ok": True, "issueUrl": "https://x/1"})

    fake_requests = type("R", (), {"post": staticmethod(fake_post),
                                   "RequestException": Exception})
    with Patcher(requests=fake_requests):
        first = diagnostics.send_report("bug", "auto one", auto=True)
        second = diagnostics.send_report("bug", "auto two", auto=True)
    assert first.get("ok") is True and not first.get("skipped")
    assert second.get("skipped") is True
    assert len(calls) == 1


def test_log_file_redacts_secrets_at_write_time():
    _reset_config()
    path = diagnostics.setup_logging()
    logger = logging.getLogger("test.diag")
    logger.warning("failed token=SECRET-TOKEN card 4111111111111111 at %s",
                   r"C:\Users\alice\file.txt")
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except Exception:
            pass
    text = Path(path).read_text(encoding="utf-8")
    assert "SECRET-TOKEN" not in text
    assert "4111111111111111" not in text
    assert "alice" not in text
    assert "token=REDACTED" in text
    assert "REDACTED-CARD" in text


def test_config_patch_whitelists_diagnostics_fields():
    import server  # importing only defines helpers; main() is not called
    patch = server._config_patch({
        "diagnostics": {
            "enabled": True,
            "relayUrl": "https://relay.example.test/",
            "installId": "SHOULD-NOT-WRITE",
            "lastSent": 123,
            "lastError": "nope",
            "lastAutoSent": 5,
        },
    })
    assert patch["diagnostics"] == {
        "enabled": True,
        "relayUrl": "https://relay.example.test",
    }
    bad = server._config_patch({
        "diagnostics": {"relayUrl": "http://evil.example.test"},
    })
    assert bad["diagnostics"]["relayUrl"] == ""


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
