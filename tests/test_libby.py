"""Offline suite for service/libby.py — catalog rows, borrow/return payloads,
library-website player resolution and part ordering. No real network.

Run:  python tests\\test_libby.py
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import config, libby

# Never touch the real per-user config/history if a test accidentally persists.
_TEST_CONFIG_DIR = tempfile.TemporaryDirectory()
config.APP_DIR = Path(_TEST_CONFIG_DIR.name)
config.CONFIG_PATH = config.APP_DIR / "config.json"
config._cache = None
libby._DL_FILE = config.APP_DIR / "libby-downloads.json"
libby._DL_LOADED = False


class FakeResponse:
    def __init__(self, status=200, data=None, text="", url="", headers=None,
                 cookies=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.text = text
        self.url = url
        self.headers = headers or {}
        self.cookies = cookies or []

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %d" % self.status_code)


def _source(slug, name, card="TESTCARD0001", pin="1234", ils=""):
    return {"slug": slug, "name": name, "ils": ils,
            "cardNumber": card, "pin": pin}


def _settings(**extra):
    base = {
        "system": "Example Public Library",
        "slug": "examplelib",
        "cardNumber": "TESTCARD0001",
        "pin": "1234",
        "ils": "",
        "mp3Folder": "",
        "identity": "chip-token",
    }
    base.update(extra)
    return base


def _multi_settings(**extra):
    base = {
        "sources": [
            _source("examplelib", "Example Public Library"),
            _source("otherlib", "Other Library", "TESTCARD0002", "5678",
                    "otherils"),
        ],
        "mp3Folder": "",
        "identity": "chip-token",
    }
    base.update(extra)
    return base


def _thunder_item(item_id="5612233", media="audiobook", title="The Hobbit",
                  available=True):
    return {
        "id": item_id,
        "reserveId": "114b3f72-489e-43b9-b258-d140ce733955",
        "title": title,
        "subtitle": None,
        "firstCreatorName": "J.R.R. Tolkien",
        "creators": [
            {"name": "J.R.R. Tolkien", "role": "Author"},
            {"name": "Andy Serkis", "role": "Narrator"},
        ],
        "type": {"id": media, "name": media},
        "formats": [
            {"id": "audiobook-overdrive", "duration": "10:25:02"},
            {"id": "audiobook-mp3", "partCount": 11},
        ] if media == "audiobook" else [{"id": "ebook-overdrive"}],
        "isAvailable": available,
        "ownedCopies": 74,
        "availableCopies": 71 if available else 0,
        "holdsCount": 0 if available else 3,
        "estimatedWaitDays": 0 if available else 4,
        "isHoldable": True,
        "publishDate": "2020-09-21T00:00:00Z",
        "covers": {"cover300Wide": {"href": "https://img.example/hobbit.jpg"}},
        "description": "<p>There and back again.</p>",
    }


class Patcher:
    def __init__(self, **attrs):
        self.attrs = attrs
        self.old = {}

    def __enter__(self):
        for name, value in self.attrs.items():
            self.old[name] = getattr(libby, name)
            setattr(libby, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self.old.items():
            setattr(libby, name, value)
        return False


# ------------------------------------------------------------------ search

def test_search_maps_catalog_and_marks_borrowed_titles():
    items = [
        _thunder_item("5612233", "audiobook", "The Hobbit", available=True),
        _thunder_item("1044887", "ebook", "The Hobbit", available=False),
        _thunder_item("999", "magazine", "The Hobbit Magazine"),
    ]
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse(200, {"items": items})

    state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
             "loans": [{"id": "5612233", "cardId": "100000001",
                        "title": "The Hobbit", "type": {"id": "audiobook"},
                        "overDriveFormat": {"id": "audiobook-overdrive"},
                        "covers": {"cover300Wide": {"href": "https://c/"}},
                        "isReturnable": True}]}
    with Patcher(_settings=lambda: _settings(), sync=lambda force=False: state,
                 requests=type("R", (), {"get": staticmethod(fake_get)})):
        rows = libby.search("Hobbit", limit=10)

    assert len(rows) == 2, [r["title"] for r in rows]
    audio = next(r for r in rows if r["mediaType"] == "audiobook")
    ebook = next(r for r in rows if r["mediaType"] == "ebook")
    assert rows[0]["sourceId"] == "5612233"          # borrowed + audiobook first
    assert audio["source"] == "libby"
    assert audio["id"] == "libby:5612233"
    assert audio["borrowed"] is True
    assert audio["downloadable"] is True and audio["mp3"] is True
    assert audio["narrator"] == "Andy Serkis"
    assert audio["duration"] == 10 * 3600 + 25 * 60 + 2
    assert "open/loan/100000001/5612233" in audio["deepLink"]
    assert ebook["borrowed"] is False
    assert ebook["downloadable"] is False
    assert any("thunder.api.overdrive.com/v2/libraries/examplelib/media" in u
               for u, _kw in calls)


def test_search_without_credentials_is_public_only_and_reports_no_error():
    def fake_get(url, **kwargs):
        return FakeResponse(200, {"items": [_thunder_item()]})

    errors = []
    with Patcher(_settings=lambda: _settings(cardNumber="", pin=""),
                 sync=lambda force=False: (_ for _ in ()).throw(
                     AssertionError("must not sync without a card")),
                 requests=type("R", (), {"get": staticmethod(fake_get)})):
        rows = libby.search("Hobbit", errors=errors)
    assert len(rows) == 1 and rows[0]["borrowed"] is False
    assert errors == []


# ---------------------------------------------------------- borrow / return

def test_borrow_posts_the_libby_checkout_body():
    state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
             "loans": []}
    calls = []

    def fake_api(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if method == "GET" and path.endswith("/periods"):
            return FakeResponse(200, {"preference": [14, "days"],
                                      "options": [[7, "days"], [14, "days"]]})
        if method == "POST" and path == "/card/100000001/loan/5612233":
            state["loans"] = [{
                "id": "5612233", "cardId": "100000001",
                "title": "The Hobbit", "type": {"id": "audiobook"},
                "overDriveFormat": {"id": "audiobook-overdrive"},
                "firstCreatorName": "J.R.R. Tolkien", "isReturnable": True,
            }]
            return FakeResponse(200, {"result": "loaned"})
        raise AssertionError((method, path))

    with Patcher(_settings=lambda: _settings(), _api=fake_api,
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        row = libby.borrow("5612233", "audiobook")

    post = [c for c in calls if c[0] == "POST"][0]
    assert post[1] == "/card/100000001/loan/5612233"
    body = post[2]["json"]
    assert body["period"] == 14 and body["units"] == "days"
    assert body["title_format"] == "audiobook"
    assert body["lucky_day"] == 0
    assert body["reporting_context"]["clientName"] == "Dewey"
    assert row["borrowed"] is True and row["sourceId"] == "5612233"


def test_borrow_of_an_already_borrowed_title_is_idempotent():
    loan = {"id": "5612233", "cardId": "100000001", "title": "The Hobbit",
            "type": {"id": "audiobook"}, "isReturnable": True}
    state = {"cards": [{"cardId": "100000001", "advantageKey": "examplelib"}],
             "loans": [loan]}
    calls = []
    with Patcher(_settings=lambda: _settings(),
                 _api=lambda *a, **k: calls.append((a, k)),
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state):
        row = libby.borrow("5612233")
    assert row["borrowed"] is True
    assert calls == [], "no second checkout request"


def test_return_deletes_the_loan_and_refuses_unknown_titles():
    loan = {"id": "5612233", "cardId": "100000001", "title": "The Hobbit",
            "type": {"id": "audiobook"}, "isReturnable": True}
    state = {"cards": [], "loans": [loan]}
    calls = []

    def fake_api(method, path, **kwargs):
        calls.append((method, path))
        if method == "DELETE":
            state["loans"] = []
        return FakeResponse(200, {"result": "returned"})

    with Patcher(_settings=lambda: _settings(), _api=fake_api,
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        out = libby.return_title("5612233")
        assert out["ok"] is True
        assert calls == [("DELETE", "/card/100000001/loan/5612233")]
        try:
            libby.return_title("5612233")
            raise AssertionError("expected LibbyError for non-loan")
        except libby.LibbyError as exc:
            assert "not on your Libby shelf" in str(exc)


def test_borrow_refuses_when_no_card_is_linked():
    state = {"cards": [], "loans": []}
    with Patcher(_settings=lambda: _settings(),
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state):
        try:
            libby._card_for("examplelib")
            raise AssertionError("expected LibbyError")
        except libby.LibbyError as exc:
            assert "No library card is linked" in str(exc)


# ------------------------------------------ OverDrive website player

class _Cookie:
    def __init__(self, name, value, domain):
        self.name = name
        self.value = value
        self.domain = domain


class FakeWebSession:
    last = None

    def __init__(self):
        self.headers = {}
        self.cookies = []
        self.posted = None
        FakeWebSession.last = self

    def get(self, url, **kwargs):
        if "/account/ozone/sign-in" in url:
            html = ('<input name="_csrf" value="csrf-123">'
                    'window.OverDrive.loginForms = {"forms":'
                    '[{"ilsName":"exampleils","type":"Local"}]};')
            return FakeResponse(200, text=html, url=url)
        if "/media/download/audiobook-overdrive/" in url:
            self.cookies += [
                _Cookie("d", "loan-cookie",
                        "ofs-abc.listen.overdrive.com"),
                _Cookie("_sscl_d", "ssl-cookie",
                        "ofs-abc.listen.overdrive.com"),
                _Cookie("accountToken", "acct", "examplelib.overdrive.com"),
            ]
            return FakeResponse(
                200, text="<html>player</html>",
                url="https://ofs-abc.listen.overdrive.com/?d=token")
        raise AssertionError(url)

    def post(self, url, data=None, **kwargs):
        self.posted = (url, data)
        self.cookies = [_Cookie("accountToken", "acct",
                                "examplelib.overdrive.com")]
        return FakeResponse(200, url="https://examplelib.overdrive.com/account/loans")


def test_listen_player_signs_in_and_returns_host_cookies():
    with Patcher(requests=type("R", (), {
            "Session": staticmethod(FakeWebSession)})):
        stream = libby.listen_player_for(
            "examplelib", "exampleils", "TESTCARD0001", "1234", "5612233")
    assert stream["player_url"] == "https://ofs-abc.listen.overdrive.com/"
    assert stream["host"] == "ofs-abc.listen.overdrive.com"
    assert {c["name"] for c in stream["cookies"]} == {"d", "_sscl_d"}
    assert FakeWebSession.last.posted[1]["username"] == "TESTCARD0001"
    assert FakeWebSession.last.posted[1]["ilsName"] == "exampleils"


def test_listen_player_rejects_a_failed_sign_in():
    class BadSession(FakeWebSession):
        def post(self, url, data=None, **kwargs):
            self.posted = (url, data)
            return FakeResponse(200, url="https://examplelib.overdrive.com/sign-in")

    with Patcher(requests=type("R", (), {
            "Session": staticmethod(BadSession)})):
        try:
            libby.listen_player_for(
                "examplelib", "exampleils", "x", "bad", "5612233")
            raise AssertionError("expected LibbyError")
        except libby.LibbyError as exc:
            assert "did not accept" in str(exc)


def test_expected_parts_prefers_the_mp3_part_count():
    loan = {"formats": [{"id": "audiobook-overdrive"},
                        {"id": "audiobook-mp3", "partCount": 11}]}
    assert libby._expected_parts(loan) == 11
    assert libby._expected_parts({}) == 0


def test_parts_sort_naturally_by_number():
    names = ["{GUID}Fmt425-Part10.mp3", "{GUID}Fmt425-Part02.mp3",
             "{GUID}Fmt425-Part01.mp3"]
    assert sorted(names, key=libby._natural_key) == [
        "{GUID}Fmt425-Part01.mp3", "{GUID}Fmt425-Part02.mp3",
        "{GUID}Fmt425-Part10.mp3"]


# ------------------------------------------------------ pasted / dragged URLs

def test_parse_link_recognises_libby_and_overdrive_urls():
    cases = {
        "https://libbyapp.com/library/examplelib/generic-audiobook-5612233":
            ("id", ["5612233"], "examplelib"),
        "https://libbyapp.com/library/examplelib/generic-audiobook/5612233":
            ("id", ["5612233"], "examplelib"),
        "https://share.libbyapp.com/title/5612233":
            ("id", ["5612233"], ""),
        "https://libbyapp.com/open/loan/100000001/5612233":
            ("id", ["100000001", "5612233"], ""),
        "https://libbyapp.com/shelf/loans/100000001-5612233/fulfill":
            ("id", ["100000001", "5612233"], ""),
        "https://examplelib.overdrive.com/media/114b3f72-489e-43b9-b258-d140ce733955":
            ("id", ["114b3f72-489e-43b9-b258-d140ce733955"], "examplelib"),
    }
    for url, (kind, ids, slug) in cases.items():
        parsed = libby.parse_link(url)
        assert parsed and parsed["kind"] == kind, (url, parsed)
        assert parsed["ids"] == ids and parsed["slug"] == slug, (url, parsed)
    search = libby.parse_link(
        "https://libbyapp.com/search/examplelib/search/query-The%20Hobbit/page-1")
    assert search == {"kind": "query", "query": "The Hobbit",
                      "slug": "examplelib"}
    assert libby.parse_link("The Hobbit") is None
    assert libby.parse_link("https://example.com/book/1") is None


def test_lookup_link_resolves_an_id_and_marks_loans():
    item = _thunder_item("5612233", "audiobook", "The Hobbit")
    loan = {"id": "5612233", "cardId": "100000001", "title": "The Hobbit",
            "type": {"id": "audiobook"}, "isReturnable": True,
            "overDriveFormat": {"id": "audiobook-overdrive"}}
    with Patcher(_settings=lambda: _settings(), _fetch_media=lambda i, s: item,
                 sync=lambda force=False: {"cards": [], "loans": [loan]},
                 _loan_map=lambda errors=None: {"5612233": loan}):
        out = libby.lookup_link(
            "https://libbyapp.com/library/examplelib/generic-audiobook-5612233")
    assert out and out["query"] == ""
    row = out["rows"][0]
    assert row["sourceId"] == "5612233" and row["borrowed"] is True
    assert row["mediaType"] == "audiobook"


def test_lookup_link_handles_search_urls_without_a_media_lookup():
    out = libby.lookup_link(
        "https://libbyapp.com/search/examplelib/search/query-Frog%20and%20Toad/page-1")
    assert out == {"query": "Frog and Toad", "rows": []}
    assert libby.lookup_link("plain title search") is None


def test_lookup_link_unknown_id_reports_a_readable_error():
    errors = []
    with Patcher(_settings=lambda: _settings(), _fetch_media=lambda i, s: None,
                 sync=lambda force=False: {"cards": [], "loans": []},
                 _loan_map=lambda errors=None: {}):
        out = libby.lookup_link(
            "https://libbyapp.com/library/examplelib/generic-audiobook-9999999",
            errors=errors)
    assert out and out["rows"] == []
    assert errors and "did not match a title" in errors[0]


# ------------------------------------------------------------------- holds

def _hold(title_id="5612233", card_id="100000001", available=False,
          auto_borrow=False):
    return {
        "id": title_id,
        "cardId": card_id,
        "title": "The Hobbit",
        "firstCreatorName": "J.R.R. Tolkien",
        "type": {"id": "audiobook"},
        "overDriveFormat": {"id": "audiobook-overdrive"},
        "covers": {"cover300Wide": {"href": "https://c/hobbit.jpg"}},
        "isAvailable": available,
        "holdListPosition": 3 if not available else None,
        "estimatedWaitDays": 4 if not available else 0,
        "autoBorrow": auto_borrow,
        "placedDate": "2026-12-15T01:00:00Z",
        "reserveId": "114b3f72-489e-43b9-b258-d140ce733955",
    }


def _card(**extra):
    card = {
        "cardId": "100000001", "advantageKey": "examplelib",
        "canPlaceHolds": True,
        "limits": {"hold": 10, "loan": 10},
        "counts": {"hold": 0, "loan": 0},
    }
    card.update(extra)
    return card


def test_search_marks_held_titles_with_hold_details():
    items = [_thunder_item("5612233", "audiobook", "The Hobbit", available=False)]
    state = {"cards": [_card()], "loans": [], "holds": [_hold()]}
    with Patcher(_settings=lambda: _settings(),
                 sync=lambda force=False: state,
                 requests=type("R", (), {"get": staticmethod(
                     lambda url, **kw: FakeResponse(200, {"items": items}))})):
        rows = libby.search("Hobbit", limit=10)
    row = rows[0]
    assert row["borrowed"] is False and row["held"] is True
    assert row["holdReady"] is False
    assert row["holdPosition"] == 3 and row["holdWaitDays"] == 4
    assert row["autoBorrow"] is False
    assert row["availability"]["available"] is False
    assert row["availability"]["holdable"] is True


def test_holds_rows_maps_ready_and_waiting_holds():
    state = {"cards": [_card()], "loans": [],
             "holds": [_hold("5612233"), _hold("7654321", available=True)]}
    with Patcher(_settings=lambda: _settings(),
                 sync=lambda force=False: state):
        rows = libby.holds_rows()
    assert len(rows) == 2
    assert rows[0]["sourceId"] == "7654321" and rows[0]["holdReady"] is True
    assert rows[1]["sourceId"] == "5612233" and rows[1]["held"] is True


def test_place_hold_posts_libby_hold_body():
    state = {"cards": [_card()], "loans": [], "holds": []}
    calls = []

    def fake_api(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if method == "POST" and path == "/card/100000001/hold/5612233":
            state["holds"] = [_hold()]
            return FakeResponse(200, {"result": "held"})
        raise AssertionError((method, path))

    with Patcher(_settings=lambda: _settings(), _api=fake_api,
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        row = libby.place_hold("5612233")

    assert len(calls) == 1
    method, path, kwargs = calls[0]
    assert (method, path) == ("POST", "/card/100000001/hold/5612233")
    assert kwargs["json"] == {"days_to_suspend": 0, "email_address": ""}
    assert row["sourceId"] == "5612233" and row["held"] is True
    assert row["holdPosition"] == 3


def test_place_hold_refuses_without_card_and_pin_credentials():
    calls = []
    with Patcher(_settings=lambda: _settings(pin=""),
                 _api=lambda *a, **k: calls.append((a, k)),
                 ensure_linked=lambda force=False: calls.append("link")):
        try:
            libby.place_hold("5612233")
            raise AssertionError("expected LibbyAuthError")
        except libby.LibbyAuthError as exc:
            assert "card number and PIN" in str(exc)
    assert calls == [], "must not hit Libby without saved card/PIN credentials"


def test_place_hold_is_idempotent_when_already_held():
    state = {"cards": [_card()], "loans": [], "holds": [_hold()]}
    calls = []
    with Patcher(_settings=lambda: _settings(),
                 _api=lambda *a, **k: calls.append((a, k)),
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        row = libby.place_hold("5612233")
    assert calls == [], "no second hold request"
    assert row["held"] is True


def test_place_hold_checks_card_permission_and_limit():
    calls = []
    state = {"cards": [_card(canPlaceHolds=False)], "loans": [], "holds": []}
    with Patcher(_settings=lambda: _settings(),
                 _api=lambda *a, **k: calls.append((a, k)),
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        try:
            libby.place_hold("5612233")
            raise AssertionError("expected LibbyError")
        except libby.LibbyError as exc:
            assert "cannot place holds" in str(exc)
    state2 = {"cards": [_card(counts={"hold": 10, "loan": 0})],
              "loans": [], "holds": []}
    with Patcher(_settings=lambda: _settings(),
                 _api=lambda *a, **k: calls.append((a, k)),
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state2,
                 invalidate=lambda: None):
        try:
            libby.place_hold("5612233")
            raise AssertionError("expected LibbyError")
        except libby.LibbyError as exc:
            assert "hold limit" in str(exc)
    assert calls == []


def test_cancel_hold_deletes_and_refuses_unknown():
    state = {"cards": [_card()], "loans": [], "holds": [_hold()]}
    calls = []

    def fake_api(method, path, **kwargs):
        calls.append((method, path))
        if method == "DELETE":
            state["holds"] = []
        return FakeResponse(200, {"result": "ok"})

    with Patcher(_settings=lambda: _settings(), _api=fake_api,
                 ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state,
                 invalidate=lambda: None):
        out = libby.cancel_hold("5612233")
        assert out["ok"] is True and out["id"] == "5612233"
        assert calls == [("DELETE", "/card/100000001/hold/5612233")]
        try:
            libby.cancel_hold("5612233")
            raise AssertionError("expected LibbyError for non-hold")
        except libby.LibbyError as exc:
            assert "not on your Libby holds" in str(exc)


# ------------------------------------------ multiple Libby libraries

def test_parse_link_recognises_other_library_title_link():
    url = ("https://libbyapp.com/library/otherlib/everything/"
           "page-1/1262708/request?key=otherlib")
    parsed = libby.parse_link(url)
    assert parsed == {"kind": "id", "ids": ["1262708"],
                      "slug": "otherlib"}


def test_legacy_single_card_settings_migrate_to_sources():
    legacy = _settings(extraSlugs=[
        "thirdlib", "otherlib:customils",
        {"slug": "fourthlib", "ils": "x"},
        "fifthlib", "sixthlib",
    ])
    sources = config.library_sources({"library": legacy})
    assert [s["slug"] for s in sources] == [
        "examplelib", "thirdlib", "otherlib", "fourthlib",
        "fifthlib", "sixthlib"]
    assert sources[0]["name"] == "Example Public Library"
    assert sources[0]["cardNumber"] == "TESTCARD0001"
    by_slug = {s["slug"]: s for s in sources}
    assert by_slug["otherlib"]["ils"] == "customils"
    assert by_slug["fourthlib"]["ils"] == "x"
    assert all(s["cardNumber"] == "TESTCARD0001" and s["pin"] == "1234"
               for s in sources)


def test_sources_and_configured_slugs():
    with Patcher(_settings=lambda: _multi_settings()):
        assert libby.configured_slugs() == ["examplelib", "otherlib"]
        assert libby._source_for("otherlib")["cardNumber"] == "TESTCARD0002"
        assert libby._source_for("otherlib")["ils"] == "otherils"


def test_search_reads_multiple_libraries_and_uses_their_names():
    def fake_get(url, **kwargs):
        params = kwargs.get("params") or {}
        query = params.get("query") or ""
        if "/otherlib/" in url:
            return FakeResponse(200, {"items": [
                _thunder_item("1262708", "audiobook",
                              "The Roald Dahl Audio Collection")]})
        if "/examplelib/" in url and query.startswith("Roald"):
            return FakeResponse(200, {"items": [
                _thunder_item("999", "audiobook", "Going Solo")]})
        return FakeResponse(200, {"items": []})

    state = {"cards": [], "loans": [], "holds": []}
    with Patcher(_settings=lambda: _multi_settings(),
                 sync=lambda force=False: state,
                 requests=type("R", (), {"get": staticmethod(fake_get)})):
        rows = libby.search("Roald Dahl", limit=10)
    titles = [r["title"] for r in rows]
    assert "The Roald Dahl Audio Collection" in titles
    by_title = {r["title"]: r for r in rows}
    assert by_title["The Roald Dahl Audio Collection"]["librarySlug"] == "otherlib"
    assert by_title["The Roald Dahl Audio Collection"]["libraryName"] == "Other Library"
    assert by_title["Going Solo"]["librarySlug"] == "examplelib"
    assert by_title["Going Solo"]["libraryName"] == "Example Public Library"


def test_borrow_with_slug_uses_matching_library_card():
    state = {
        "cards": [
            {"cardId": "100000001", "advantageKey": "examplelib"},
            {"cardId": "100000002", "advantageKey": "otherlib"},
        ],
        "loans": [], "holds": [],
    }
    calls = []

    def fake_api(method, path, **kwargs):
        calls.append((method, path))
        if method == "GET" and path.endswith("/periods"):
            return FakeResponse(200, {"preference": [14, "days"], "options": []})
        if method == "POST" and path == "/card/100000002/loan/1262708":
            state["loans"] = [{
                "id": "1262708", "cardId": "100000002",
                "title": "The Roald Dahl Audio Collection",
                "type": {"id": "audiobook"},
                "overDriveFormat": {"id": "audiobook-overdrive"},
                "isReturnable": True,
            }]
            return FakeResponse(200, {"result": "loaned"})
        raise AssertionError((method, path))

    with Patcher(_settings=lambda: _multi_settings(),
                 _api=fake_api, ensure_linked=lambda force=False: None,
                 sync=lambda force=False: state, invalidate=lambda: None):
        row = libby.borrow("1262708", "audiobook", slug="otherlib")
    assert row["borrowed"] is True
    assert row["librarySlug"] == "otherlib"
    assert ("POST", "/card/100000002/loan/1262708") in calls


def test_loans_rows_label_each_loans_library():
    state = {
        "cards": [
            {"cardId": "100000001", "advantageKey": "examplelib"},
            {"cardId": "100000002", "advantageKey": "otherlib"},
        ],
        "loans": [
            {"id": "5612233", "cardId": "100000001", "title": "Primary loan",
             "type": {"id": "audiobook"}, "overDriveFormat": {"id": "audiobook-overdrive"}},
            {"id": "1262708", "cardId": "100000002",
             "title": "The Roald Dahl Audio Collection",
             "type": {"id": "audiobook"}, "overDriveFormat": {"id": "audiobook-overdrive"}},
        ],
        "holds": [],
    }
    with Patcher(_settings=lambda: _settings(),
                 sync=lambda force=False: state):
        rows = libby.loans_rows()
    by_title = {r["title"]: r for r in rows}
    assert by_title["Primary loan"]["librarySlug"] == "examplelib"
    assert by_title["The Roald Dahl Audio Collection"]["librarySlug"] == "otherlib"


def test_download_history_lists_recent_and_marks_interrupted_running():
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        hist.write_text(json.dumps([
            {"id": "1", "title": "Saved Book", "status": "done",
             "progress": 1.0, "path": r"C:\tmp\saved.mp3", "startedAt": 1},
            {"id": "2", "title": "Interrupted Book", "status": "running",
             "progress": 0.4, "startedAt": 2},
        ]), encoding="utf-8")
        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={}):
            records = libby.downloads()
        assert [r["id"] for r in records] == ["2", "1"]
        assert records[0]["status"] == "error"
        assert "Interrupted" in records[0]["error"]
        assert records[1]["status"] == "done"


def _wait_download(title_id, timeout=3.0):
    import time
    deadline = time.time() + timeout
    state = libby.download_state(title_id)
    while state.get("status") == "running" and time.time() < deadline:
        time.sleep(0.02)
        state = libby.download_state(title_id)
    return state


def test_download_with_make_card_downloads_and_creates_a_card():
    from unittest import mock
    from service import jobs as jobs_mod
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        out = Path(tmp) / "Matilda - Roald Dahl.mp3"
        loan = {
            "id": "1322535", "title": "Matilda", "firstCreatorName": "Roald Dahl",
            "type": {"id": "audiobook"}, "cardId": "100000002",
            "covers": {"cover300Wide": {"href": "https://img.example/matilda.jpg"}},
        }
        calls = {"download": 0, "create": []}

        def fake_download(title_id, progress=None, _loan=None, _card=None):
            calls["download"] += 1
            progress("Downloading MP3 part 1/1", 0.5, "1 / 2 MB")
            out.write_bytes(b"ID3fake")
            return {"path": str(out), "title": "Matilda", "author": "Roald Dahl",
                    "parts": 1, "size": 7}

        def fake_create_local(paths, *, title="", author="", options=None,
                              cover_remote=""):
            calls["create"].append((list(paths), title, author, cover_remote))
            return {"id": "matilda", "title": title, "author": author}

        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={},
                     _settings=lambda: _multi_settings(),
                     _resolve_listen_loan=lambda tid: (loan, {}),
                     download_mp3=fake_download), \
             mock.patch.object(jobs_mod, "create_local", fake_create_local):
            st = libby.start_download("1322535", make_card=True)
            assert st["status"] == "running"
            done = _wait_download("1322535")
        assert done["status"] == "done" and done["stage"] == "Card created"
        assert done["jobId"] == "matilda"
        assert done["path"] == str(out)
        assert done["cardError"] == ""
        assert calls["download"] == 1
        assert calls["create"] == [(
            [str(out)], "Matilda", "Roald Dahl", "https://img.example/matilda.jpg")]
        saved = json.loads(hist.read_text(encoding="utf-8"))
        assert saved[0]["jobId"] == "matilda"


def test_make_card_reuses_saved_mp3_without_downloading_again():
    from unittest import mock
    from service import jobs as jobs_mod
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        out = Path(tmp) / "Matilda - Roald Dahl.mp3"
        out.write_bytes(b"ID3fake")
        hist.write_text(json.dumps([{
            "id": "1322535", "title": "Matilda", "author": "Roald Dahl",
            "status": "done", "stage": "Saved", "progress": 1.0,
            "path": str(out), "startedAt": 1797645746,
        }]), encoding="utf-8")
        calls = {"create": []}

        def no_download(*a, **k):
            raise AssertionError("saved MP3 should not be downloaded again")

        def fake_create_local(paths, *, title="", author="", options=None,
                              cover_remote=""):
            calls["create"].append((list(paths), title, author))
            return {"id": "matilda", "title": title, "author": author}

        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={},
                     _resolve_listen_loan=lambda tid: (_ for _ in ()).throw(
                         libby.LibbyError("already returned")),
                     download_mp3=no_download), \
             mock.patch.object(jobs_mod, "create_local", fake_create_local):
            st = libby.start_download("1322535", make_card=True)
            assert st["status"] == "running" and st["stage"] == "Making card"
            done = _wait_download("1322535")
        assert done["status"] == "done" and done["jobId"] == "matilda"
        assert done["stage"] == "Card created"
        assert calls["create"] == [([str(out)], "Matilda", "Roald Dahl")]


def test_card_failure_keeps_mp3_and_marks_card_error():
    from unittest import mock
    from service import jobs as jobs_mod
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        out = Path(tmp) / "book.mp3"
        out.write_bytes(b"ID3fake")
        hist.write_text(json.dumps([{
            "id": "42", "title": "Book", "author": "A. Writer",
            "status": "done", "progress": 1.0, "path": str(out), "startedAt": 1,
        }]), encoding="utf-8")

        def fail_create_local(*a, **k):
            raise ValueError("disk full")

        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={},
                     _resolve_listen_loan=lambda tid: (_ for _ in ()).throw(
                         libby.LibbyError("returned"))), \
             mock.patch.object(jobs_mod, "create_local", fail_create_local):
            libby.start_download("42", make_card=True)
            done = _wait_download("42")
        assert done["status"] == "done"
        assert done["stage"] == "Card failed"
        assert done["jobId"] == ""
        assert "disk full" in done["cardError"]
        assert done["path"] == str(out)


def test_interrupted_card_step_keeps_saved_mp3_for_retry():
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        out = Path(tmp) / "book.mp3"
        out.write_bytes(b"ID3fake")
        hist.write_text(json.dumps([{
            "id": "7", "title": "Book", "status": "running",
            "progress": 1.0, "path": str(out), "startedAt": 1,
        }]), encoding="utf-8")
        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={}):
            records = libby.downloads()
        assert records[0]["status"] == "done"
        assert "Interrupted" in records[0]["cardError"]


def test_link_download_job_marks_history_entry_carded():
    with tempfile.TemporaryDirectory() as tmp:
        hist = Path(tmp) / "libby-downloads.json"
        hist.write_text(json.dumps([{
            "id": "1322535", "title": "Matilda", "status": "done",
            "stage": "Saved", "progress": 1.0, "path": r"C:\tmp\m.mp3",
            "startedAt": 1, "finishedAt": 2,
        }]), encoding="utf-8")
        with Patcher(_DL_FILE=hist, _DL_LOADED=False, _DOWNLOADS={}):
            libby.link_download_job("1322535", "matilda")
            rec = libby.download_state("1322535")
            assert rec["jobId"] == "matilda"
            assert rec["stage"] == "Card created"
            saved = json.loads(hist.read_text(encoding="utf-8"))
        assert saved[0]["jobId"] == "matilda"


def test_lookup_libraries_maps_locate_and_thunder():
    libby._LOOKUP_CACHE.clear()

    def fake_json(url, *, params=None, **kwargs):
        if url.startswith(libby.LOCATE + "/autocomplete/"):
            if url.endswith("/autocomplete/Raleigh%2C%20NC"):
                return {"branches": []}
            assert url.endswith("/autocomplete/Raleigh")
            return {"branches": [{
                "city": "Raleigh", "regionCode": "NC",
                "systems": [{"websiteId": 426, "name": "Example Public Library"}],
            }]}
        if url == libby.THUNDER + "/libraries":
            assert params == {"websiteIds": "426", "perPage": 1}
            return {"items": [{
                "preferredKey": "examplelib",
                "name": "Example Public Library",
                "websiteId": 426,
            }]}
        raise AssertionError((url, params))

    with Patcher(_http_json=fake_json):
        rows = libby.lookup_libraries("Raleigh, NC", limit=5)
    assert rows == [{
        "slug": "examplelib", "name": "Example Public Library",
        "websiteId": 426, "locations": ["Raleigh, NC"],
    }]


def test_resolve_library_accepts_libby_and_overdrive_links():
    info = {"id": "examplelib", "name": "Example Public Library",
            "websiteId": 426}
    with Patcher(library_info=lambda slug=None: info):
        assert libby.resolve_library(
            "https://examplelib.overdrive.com/")["slug"] == "examplelib"
        assert libby.resolve_library(
            "https://libbyapp.com/library/examplelib/")["name"] == "Example Public Library"
        assert libby.resolve_library("examplelib")["websiteId"] == 426
    with Patcher(library_info=lambda slug=None: info):
        try:
            libby.resolve_library("a library name with spaces")
            raise AssertionError("expected LibbyError")
        except libby.LibbyError as exc:
            assert "does not look like" in str(exc)


def test_connect_source_reports_ils_options_when_ambiguous():
    info = {"id": "otherlib", "name": "Other Library", "websiteId": 500}
    forms = [
        {"ilsName": "firstils", "displayName": "First System"},
        {"ilsName": "secondils", "displayName": "Second System"},
    ]
    with Patcher(_settings=lambda: _multi_settings(),
                 library_info=lambda slug=None: info,
                 _fetch_forms=lambda website_id: forms):
        try:
            libby.connect_source(
                "otherlib", card_number="NEWCARD", pin="9999")
            raise AssertionError("expected LibbyNeedsIls")
        except libby.LibbyNeedsIls as exc:
            assert [o["ils"] for o in exc.options] == ["firstils", "secondils"]


def test_connect_source_links_and_persists_per_library_credentials():
    info = {"id": "otherlib", "name": "Other Library", "websiteId": 500}
    forms = [
        {"ilsName": "firstils", "displayName": "First System"},
        {"ilsName": "secondils", "displayName": "Other Library"},
    ]
    saved = {}
    posts = []

    def fake_save_sources(sources):
        saved["sources"] = [dict(s) for s in sources]
        return {"library": {"sources": sources}}

    def fake_save(patch):
        saved.setdefault("patches", []).append(patch)
        return {}

    def fake_post(url, **kwargs):
        posts.append((url, kwargs))
        return FakeResponse(200, {"result": "linked"})

    old_sources = config.save_library_sources
    old_save = config.save
    config.save_library_sources = fake_save_sources
    config.save = fake_save
    try:
        with Patcher(_settings=lambda: _multi_settings(),
                     library_info=lambda slug=None: info,
                     _fetch_forms=lambda website_id: forms,
                     requests=type("R", (), {"post": staticmethod(fake_post)}),
                     invalidate=lambda: None):
            out = libby.connect_source(
                "otherlib", card_number="NEWCARD", pin="9999", ils="secondils")
    finally:
        config.save_library_sources = old_sources
        config.save = old_save
    assert out["ok"] is True
    assert out["source"]["name"] == "Other Library"
    assert posts and posts[0][0].endswith("/auth/link/500")
    assert posts[0][1]["json"] == {
        "ils": "secondils", "username": "NEWCARD", "password": "9999"}
    by_slug = {s["slug"]: s for s in saved["sources"]}
    assert by_slug["examplelib"]["cardNumber"] == "TESTCARD0001"
    assert by_slug["otherlib"]["cardNumber"] == "NEWCARD"
    assert by_slug["otherlib"]["pin"] == "9999"
    assert by_slug["otherlib"]["ils"] == "secondils"


def test_stream_for_card_uses_the_sources_own_credentials():
    seen = {}

    def fake_listen(site, ils, card_number, pin, title_id):
        seen.update(site=site, ils=ils, card_number=card_number, pin=pin,
                    title_id=title_id)
        return {"player_url": "https://example.listen.overdrive.com/"}

    with Patcher(_settings=lambda: _multi_settings(),
                 listen_player_for=fake_listen):
        libby._stream_for_card(
            "otherlib", {"advantageKey": "otherlib", "cardName": "WRONG"},
            "5612233")
    assert seen == {
        "site": "otherlib", "ils": "otherils",
        "card_number": "TESTCARD0002", "pin": "5678",
        "title_id": "5612233",
    }


def test_status_lists_each_source_and_its_error():
    with Patcher(_settings=lambda: _multi_settings(),
                 _SOURCE_ERRORS={"otherlib": "Card rejected"}):
        out = libby.status()
    assert out["configured"] is True
    assert [row["slug"] for row in out["libraries"]] == ["examplelib", "otherlib"]
    assert out["libraries"][0]["connected"] is True
    assert out["libraries"][1]["connected"] is False
    assert out["libraries"][1]["error"] == "Card rejected"
    assert "TESTCARD" not in json.dumps(out)
    assert "5678" not in json.dumps(out)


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
