"""Offline suite for author-aware audio search and per-source narrowing.

Run:  python tests\\test_search.py
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from service import libby, sources
from service.search_utils import (
    author_matches,
    author_relevance,
    normalize_search_field,
)


def _lv_book(book_id, title, first, last):
    return {
        "id": book_id,
        "title": title,
        "authors": [{"first_name": first, "last_name": last}],
        "sections": [],
        "totaltimesecs": 125,
        "language": ["English"],
        "copyright_year": "1974",
    }


def _archive_doc(ident, title, creator):
    return {
        "identifier": ident,
        "title": title,
        "creator": creator,
        "runtime": "1:02:00",
        "downloads": 10,
    }


def _libby_item(item_id, title, author):
    return {
        "id": item_id,
        "reserveId": "reserve-" + item_id,
        "title": title,
        "firstCreatorName": author,
        "creators": [{"name": author, "role": "Author"}],
        "type": {"id": "audiobook", "name": "audiobook"},
        "formats": [{"id": "audiobook-overdrive", "duration": "00:12:00"}],
        "isAvailable": True,
        "ownedCopies": 1,
        "availableCopies": 1,
        "holdsCount": 0,
        "estimatedWaitDays": 0,
        "isHoldable": True,
        "publishDate": "1990-01-01T00:00:00Z",
        "covers": {},
    }


def test_author_matching_ignores_name_order_accents_and_extra_initials():
    assert author_matches("Harry Allard", "Harry Allard")
    assert author_matches("Allard, Harry", "Harry Allard")
    assert author_matches("Harry G. Allard", "Harry Allard")
    assert author_matches("J. K. Rowling", "J.K. Rowling")
    assert author_matches("José Saramago", "Jose Saramago")
    assert author_matches("Harry Allard, James Marshall", "Harry Allard")
    assert author_matches("Harry Allard", "Allard")
    assert not author_matches("Harriet Allard", "Harry Allard")
    assert not author_matches("Harry Potter", "Harry Allard")
    assert not author_matches("", "Harry Allard")
    assert author_relevance("Harry Allard", "Harry Allard") == 100.0
    assert author_relevance("Harry G. Allard", "Harry Allard") == 82.0
    assert author_relevance("Harriet Allard", "Harry Allard") == 0.0


def test_search_field_accepts_author_synonyms_and_defaults_to_auto():
    assert normalize_search_field("author") == "author"
    assert normalize_search_field(" Creator ") == "author"
    assert normalize_search_field("auto") == "auto"
    assert normalize_search_field(None) == "auto"
    assert normalize_search_field("nonsense") == "auto"


def test_librivox_author_search_uses_surname_then_filters_display_author():
    captured = []

    def fake_fetch(url, timeout=25):
        captured.append(parse_qs(urlsplit(url).query))
        return {
            "books": [
                _lv_book("1", "The Stupids Step Out", "Harry", "Allard"),
                _lv_book("2", "A Different Book", "Jane", "Austen"),
            ]
        }

    old = sources.fetch_json
    sources.fetch_json = fake_fetch
    try:
        rows = sources.search_librivox("Harry Allard", limit=10, author=True)
        title_rows = sources.search_librivox("The Stupids", limit=10)
    finally:
        sources.fetch_json = old

    assert captured[0]["author"] == ["Allard"], captured[0]
    assert "title" not in captured[0]
    assert captured[1]["title"] == ["The Stupids"]
    assert "author" not in captured[1]
    assert [r["title"] for r in rows] == ["The Stupids Step Out"]
    assert [r["title"] for r in title_rows] == [
        "The Stupids Step Out", "A Different Book"
    ]
    assert sources._librivox_author_term("Allard, Harry") == "Allard"
    assert sources._librivox_author_term("Harry Allard") == "Allard"
    assert sources._librivox_author_term("Ursula K. Le Guin") == "Guin"


def test_archive_author_search_uses_creator_clause_and_keeps_list_creators():
    captured = []

    def fake_fetch(url, timeout=40):
        captured.append(parse_qs(urlsplit(url).query))
        return {
            "response": {
                "docs": [
                    _archive_doc(
                        "the-stupids-step-out",
                        "The Stupids Step Out",
                        ["Harry Allard", "James Marshall"],
                    ),
                    _archive_doc("a-different-book", "A Different Book", "Jane Austen"),
                ]
            }
        }

    old = sources.fetch_json
    sources.fetch_json = fake_fetch
    try:
        rows = sources.search_archive("Harry Allard", limit=10, author=True)
    finally:
        sources.fetch_json = old

    clause = captured[0]["q"][0]
    assert clause.startswith('creator:("Harry Allard")'), clause
    assert "title:" not in clause
    assert [r["sourceId"] for r in rows] == ["the-stupids-step-out"]
    assert rows[0]["author"] == "Harry Allard, James Marshall"


def test_author_only_search_skips_title_fallback_and_ranks_author_matches():
    calls = []

    def fake_lv(query, limit=20, author=False):
        calls.append(("librivox", query, author))
        if author:
            return [{
                "id": "librivox:1", "source": "librivox", "sourceId": "1",
                "title": "The Stupids Step Out", "author": "Harry Allard",
                "downloads": 0,
            }]
        return [{
            "id": "librivox:title", "source": "librivox", "sourceId": "title",
            "title": "Harry Allard", "author": "Someone Else", "downloads": 0,
        }]

    def fake_archive(query, limit=20, audio_only=True, author=False):
        calls.append(("archive", query, author))
        if author:
            return [{
                "id": "archive:a1", "source": "archive", "sourceId": "a1",
                "title": "Miss Nelson Is Missing!", "author": "Harry Allard",
                "downloads": 20,
            }]
        return []

    old = (sources.search_librivox, sources.search_archive, sources._query_variants)

    def fail_title_plan(_query):
        raise AssertionError("author-only search must not request title rewrites")

    sources.search_librivox = fake_lv
    sources.search_archive = fake_archive
    sources._query_variants = fail_title_plan
    try:
        result = sources.search(
            "Harry Allard", sources=("librivox", "archive"),
            limit=8, enrich=False, field="author",
        )
    finally:
        (sources.search_librivox, sources.search_archive,
         sources._query_variants) = old

    assert result["field"] == "author"
    assert calls == [
        ("librivox", "Harry Allard", True),
        ("archive", "Harry Allard", True),
    ]
    assert {r["id"] for r in result["own"]} == {"librivox:1", "archive:a1"}
    assert all(r["score"] == 100.0 for r in result["own"])


def test_auto_search_checks_both_title_and_author_indexes():
    calls = []

    def fake_lv(query, limit=20, author=False):
        calls.append(("librivox", query, author))
        if author:
            return [{
                "id": "librivox:author", "source": "librivox", "sourceId": "author",
                "title": "The Stupids Step Out", "author": "Harry Allard",
                "downloads": 0,
            }]
        return [{
            "id": "librivox:title", "source": "librivox", "sourceId": "title",
            "title": "Harry Allard", "author": "Someone Else", "downloads": 0,
        }]

    def fake_archive(query, limit=20, audio_only=True, author=False):
        calls.append(("archive", query, author))
        return []

    old = (sources.search_librivox, sources.search_archive, sources._query_variants)
    sources.search_librivox = fake_lv
    sources.search_archive = fake_archive
    sources._query_variants = lambda _query: ["Harry Allard"]
    try:
        result = sources.search(
            "Harry Allard", sources=("librivox", "archive"),
            limit=8, enrich=False,
        )
    finally:
        (sources.search_librivox, sources.search_archive,
         sources._query_variants) = old

    assert calls == [
        ("librivox", "Harry Allard", False),
        ("archive", "Harry Allard", False),
        ("librivox", "Harry Allard", True),
        ("archive", "Harry Allard", True),
    ]
    assert {r["id"] for r in result["own"]} == {
        "librivox:title", "librivox:author"
    }
    assert result["field"] == "auto"


def test_hoopla_author_only_filters_out_fuzzy_name_matches():
    cards = [
        {
            "url": "/audiobook/miss-nelson-is-missing/1",
            "lines": ["Available", "Audiobook", "Miss Nelson Is Missing!", "Harry Allard"],
            "signedIn": True,
        },
        {
            "url": "/audiobook/miss-nelson-is-back/3",
            "lines": ["Available", "Audiobook", "Miss Nelson Is Back", "Harry Allard"],
            "signedIn": True,
        },
        {
            "titleId": "2", "kind": "audiobook", "title": "Harry Potter",
            "author": "J. K. Rowling", "cover": "", "catalogOnly": True,
        },
    ]
    old_cards = sources._hoopla_cards
    old_cache = dict(sources._HOOPLA_CACHE)
    sources._hoopla_cards = lambda query, timeout=22.0: cards
    try:
        rows = sources.hoopla_search("Harry Allard", 8, field="author")
        auto_rows = sources.hoopla_search("Harry Allard", 8)
    finally:
        sources._hoopla_cards = old_cards
        sources._HOOPLA_CACHE.clear()
        sources._HOOPLA_CACHE.update(old_cache)

    assert [r["sourceId"] for r in rows] == ["1", "3"]
    assert all(r["author"] == "Harry Allard" for r in rows)
    assert len(auto_rows) == 3


def test_libby_author_only_keeps_only_matching_authors():
    items = [
        _libby_item("1", "Miss Nelson Is Missing!", "Harry Allard"),
        _libby_item("2", "Harry Potter", "J. K. Rowling"),
        _libby_item("3", "Miss Nelson Is Back", "Allard, Harry"),
    ]
    settings = {
        "sources": [{
            "slug": "examplelib", "name": "Example Public Library",
            "ils": "", "cardNumber": "", "pin": "",
        }],
        "mp3Folder": "", "identity": "",
    }
    calls = []

    class Response:
        status_code = 200

        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    def fake_get(url, **kwargs):
        calls.append(kwargs.get("params") or {})
        return Response({"items": items})

    old = {name: getattr(libby, name) for name in (
        "_settings", "_loan_map", "_hold_map", "requests",
    )}
    try:
        libby._settings = lambda: settings
        libby._loan_map = lambda errors=None: {}
        libby._hold_map = lambda errors=None: {}
        libby.requests = SimpleNamespace(get=staticmethod(fake_get))
        rows = libby.search("Harry Allard", limit=10, field="author")
    finally:
        for name, value in old.items():
            setattr(libby, name, value)

    assert calls and calls[0]["query"] == "Harry Allard"
    assert [r["title"] for r in rows] == [
        "Miss Nelson Is Missing!", "Miss Nelson Is Back"
    ]
    assert all(author_matches(r["author"], "Harry Allard") for r in rows)


def test_abb_author_only_rejects_unrelated_fuzzy_body_hits():
    rows = [
        sources._account_row(
            "abb", "stupids", "The Stupids Step Out - Harry Allard",
            url="https://abb/abss/stupids/",
        ),
        sources._account_row(
            "abb", "radio", "BBC Radio Drama Collection - Dashiell Hammett",
            url="https://abb/abss/radio/",
        ),
    ]
    old_abb = sources.search_abb
    old_get = sources.config.get
    sources.search_abb = lambda query, limit=20: [dict(row) for row in rows]
    # No MAM username means only ABB is launched by _search_accounts.
    sources.config.get = lambda *args, **kwargs: ""
    try:
        found = sources._search_accounts(
            "Harry Allard", ("abb", "mam"), 8, [], field="author",
        )
    finally:
        sources.search_abb = old_abb
        sources.config.get = old_get

    assert [r["sourceId"] for r in found] == ["stupids"]


def test_author_only_youtube_asks_for_a_deeper_result_slice():
    calls = []

    def fake_search(query, limit=12):
        calls.append((query, limit))
        return []

    old = sources.youtube_client
    sources.youtube_client = SimpleNamespace(
        status=lambda: {"available": True},
        search=fake_search,
        looks_like_link=lambda query: False,
    )
    try:
        result = sources.search(
            "Harry Allard", sources=("youtube",), limit=24, enrich=False,
            field="author",
        )
    finally:
        sources.youtube_client = old
    assert calls == [("Harry Allard", 24)]
    assert result["videos"] == []


def test_discover_ui_exposes_author_mode_and_each_service_as_a_filter():
    js = (ROOT / "js" / "library.js").read_text(encoding="utf-8")
    for filter_name in (
        "librivox", "archive", "youtube", "spotify", "overdrive", "hoopla",
        "abb", "mam", "stremio", "epic", "saved",
    ):
        assert f'data-filter="{filter_name}"' in js, filter_name
    assert '<option value="author">Author only</option>' in js
    assert 'data-filter="accounts"' not in js
    assert 'data-filter="library"' not in js
    assert 'data-filter="own"' not in js
    assert 'data-filter="videos"' not in js
    assert "params.set('sources'" in js
    assert "params.set('field'" in js


if __name__ == "__main__":
    failures = 0
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        try:
            fn()
            print("PASS %s" % name)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback
            print("FAIL %s: %r" % (name, exc))
            traceback.print_exc()
    print("%d/%d passed" % (len(tests) - failures, len(tests)))
    sys.exit(1 if failures else 0)
