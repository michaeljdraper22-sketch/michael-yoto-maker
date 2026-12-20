"""Offline suite for the torrent-account integration:
service.sources.chapters_from_tracks, account_item's cached/missing paths,
config masking of the new credential sections, and server._config_patch.

No network: the ABB/MAM clients and the debrid facade are faked.

Run:  python tests\\test_accounts.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import config, debrid, sources


# ------------------------------------------------------------- helpers

def test_chapters_from_tracks_mapping():
    tracks = [
        {"index": 0, "name": "Book I/01 - A Long Expected Party.mp3",
         "size": 100, "url": "", "provider": "torbox", "tid": "77", "fid": "11"},
        {"index": 1, "name": "Book I/02 - The Shadow of the Past.m4b",
         "size": 200, "url": "https://pm.example/two.m4b",
         "provider": "premiumize", "tid": "", "fid": ""},
    ]
    chapters = sources.chapters_from_tracks(tracks)
    assert [c["index"] for c in chapters] == [1, 2]
    assert chapters[0]["title"] == "A Long Expected Party"
    assert chapters[0]["fileName"] == "01 - A Long Expected Party.mp3"
    assert chapters[0]["size"] == 100 and chapters[0]["duration"] == 0
    # TorBox links are minted per download, never stored
    assert chapters[0]["url"] == ""
    assert chapters[0]["debrid"] == {
        "provider": "torbox", "tid": "77", "fid": "11", "url": ""}
    # Premiumize's final url rides along inside the debrid block
    assert chapters[1]["url"] == ""
    assert chapters[1]["debrid"]["url"] == "https://pm.example/two.m4b"
    assert chapters[1]["format"] == "M4B"


def test_chapter_title_strips_numbers_but_keeps_text():
    assert sources._track_title("03 - Chapter Three.mp3") == "Chapter Three"
    assert sources._track_title("02. The Beginning.m4b") == "The Beginning"
    assert sources._track_title("Prologue.mp3") == "Prologue"
    assert sources._track_title("") == "Track"


def test_chapter_title_survives_unnumbered_scene_names():
    # No separator after the number -> it may be part of the title, so it stays.
    assert sources._track_title(
        "Disc 2/07 Track 2.mp3") == "07 Track 2"
    assert sources._track_title("book.m4b") == "book"


# ------------------------------------------------------------- account_item

class FakeAbb:
    def detail(self, url):
        return {
            "key": "a" * 40,
            "magnet": "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=Dune",
            "title": "Dune - Frank Herbert",
            "url": url,
            "cover_url": "https://img.example/dune.jpg",
            "format": "M4B",
            "size": "1.2 GBs",
        }


class FakeDebrid:
    def __init__(self, cached=True, configured=True, state="missing"):
        self._cached = cached
        self._configured = configured
        self._state = state

    def configured(self):
        return self._configured

    def providers(self):
        return ["torbox", "premiumize"]

    def resolve_tracks(self, info_hash, magnet="", include_video=False, provider=""):
        self.provider_arg = provider
        if not self._cached:
            return "", []
        return "torbox", [
            {"index": 0, "name": "01 - Chapter One.mp3", "size": 5,
             "url": "", "provider": "torbox", "tid": "9", "fid": "0"},
        ]

    def status(self, info_hash, magnet="", provider=""):
        return self._state, 42, "torbox"


def _with_fakes(fn):
    """Swap the module clients, run fn, restore."""
    old_abb, old_debrid = sources._abb_client, debrid.Debrid.from_config
    sources._abb_client = lambda: FakeAbb()
    debrid.Debrid.from_config = lambda: FakeDebrid(**fn.fake_kwargs)
    sources._ACCOUNT_CACHE.clear()
    try:
        return fn()
    finally:
        sources._abb_client = old_abb
        debrid.Debrid.from_config = old_debrid
        sources._ACCOUNT_CACHE.clear()


def test_account_item_cached_builds_chapters():
    def run():
        detail = sources.account_item("abb", "https://abb/abss/dune/")
        assert detail["source"] == "abb"
        assert detail["title"] == "Dune - Frank Herbert"
        assert detail["debrid"]["state"] == "cached"
        assert detail["debrid"]["infoHash"] == "a" * 40
        assert len(detail["chapters"]) == 1
        assert detail["chapters"][0]["title"] == "Chapter One"
        assert "cached on TorBox" in detail["license"]
        assert detail["cover"] == "https://img.example/dune.jpg"
    run.fake_kwargs = {"cached": True}
    _with_fakes(run)


def test_account_item_missing_keeps_the_magnet_for_the_job():
    def run():
        detail = sources.account_item("abb", "https://abb/abss/dune/")
        assert detail["chapters"] == []
        assert detail["debrid"]["state"] in ("missing", "queued", "downloading")
        assert detail["debrid"]["magnet"].startswith("magnet:?xt=urn:btih:")
        assert detail["debrid"]["note"]
    run.fake_kwargs = {"cached": False, "state": "downloading"}
    _with_fakes(run)


def test_account_item_without_keys_explains_itself():
    def run():
        detail = sources.account_item("abb", "https://abb/abss/dune/")
        assert detail["chapters"] == []
        assert detail["debrid"]["state"] == "unconfigured"
        assert "Settings" in detail["debrid"]["note"]
    run.fake_kwargs = {"cached": False, "configured": False}
    _with_fakes(run)


def test_playable_url_mints_for_debrid_chapters():
    old = debrid.Debrid.from_config

    class Playable:
        def play_url(self, track):
            assert track["tid"] == "9" and track["fid"] == "0"
            return "https://cdn.example/one.mp3"

    debrid.Debrid.from_config = lambda: Playable()
    try:
        detail = {"chapters": [{"url": "", "debrid": {
            "provider": "torbox", "tid": "9", "fid": "0", "url": ""}}]}
        assert sources.playable_url(detail) == "https://cdn.example/one.mp3"
        # a direct URL is handed back untouched
        assert sources.playable_url(
            {"chapters": [{"url": "https://archive/x.mp3"}]}) == \
            "https://archive/x.mp3"
        assert sources.playable_url({"chapters": []}) == ""
    finally:
        debrid.Debrid.from_config = old


# ------------------------------------------------------------- config masking

def test_account_item_pins_the_chosen_provider():
    """The provider row picked in the Links dialog must reach the
    resolver — otherwise the configured order silently wins."""
    fake = FakeDebrid(cached=True)
    old_abb, old_debrid = sources._abb_client, debrid.Debrid.from_config
    sources._abb_client = lambda: FakeAbb()
    debrid.Debrid.from_config = lambda: fake
    sources._ACCOUNT_CACHE.clear()
    try:
        detail = sources.account_item(
            "abb", "https://abb/abss/dune/", provider="premiumize")
    finally:
        sources._abb_client = old_abb
        debrid.Debrid.from_config = old_debrid
        sources._ACCOUNT_CACHE.clear()
    assert fake.provider_arg == "premiumize"
    assert detail["debrid"]["prefer"] == "premiumize"
    assert detail["debrid"]["state"] == "cached"


def test_pasted_abb_link_is_an_exact_lookup():
    """ABB's search cannot reach a typo'd slug (the live Johnny Tremain
    post is /abss/johnnyz-tremain-…/), so a pasted link must bypass the
    title search and resolve that exact post."""
    assert sources.abb_post_url(
        "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/") == \
        "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/"
    # a share link's query string is dropped
    assert sources.abb_post_url(
        "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/?utm=x") == \
        "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/"
    # not an ABB post, and not a URL at all
    assert sources.abb_post_url("https://example.com/abss/x/") == ""
    assert sources.abb_post_url("johnny tremain") == ""

    def run():
        result = sources.search(
            "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/",
            sources=("abb",), enrich=False)
        assert result["errors"] == []
        assert len(result["accounts"]) == 1
        row = result["accounts"][0]
        assert row["source"] == "abb"
        assert row["detailUrl"] == \
            "https://audiobookbay.lu/abss/johnnyz-tremain-esther-forbes/"
        assert row["id"].startswith("abb:https://audiobookbay.lu/abss/")
    _with_fakes(run)


def test_pasted_mam_link_is_an_exact_lookup():
    """A pasted MAM torrent link resolves by id; a dead session comes
    back as a labelled error instead of a row."""
    class FakeMam:
        def detail(self, book):
            assert book["site_id"] == "123456"
            return {"title": "Johnny Tremain - Esther Forbes",
                    "url": "https://www.myanonamouse.net/t/123456",
                    "key": "b" * 40, "magnet": "magnet:?xt=urn:btih:" + "b" * 40}

    old = sources._mam_client
    sources._mam_client = lambda: FakeMam()
    try:
        result = sources.search(
            "https://www.myanonamouse.net/t/123456/Johnny-Tremain",
            sources=("mam",), enrich=False)
    finally:
        sources._mam_client = old
    assert result["errors"] == []
    row = result["accounts"][0]
    assert row["source"] == "mam"
    assert row["title"] == "Johnny Tremain - Esther Forbes"
    assert row["sourceId"] == "123456"
    assert row["detailUrl"] == "https://www.myanonamouse.net/t/123456"


def test_pasted_mam_link_reports_a_dead_session():
    class DeadMam:
        def detail(self, book):
            from service.mam import MamError
            raise MamError("mam: not logged in")

    old = sources._mam_client
    sources._mam_client = lambda: DeadMam()
    try:
        result = sources.search("https://www.myanonamouse.net/t/1",
                                sources=("mam",), enrich=False)
    finally:
        sources._mam_client = old
    assert result["accounts"] == []
    assert result["errors"] and "not logged in" in result["errors"][0]


def test_public_view_masks_new_secrets():
    old_path, old_cache = config.CONFIG_PATH, config._cache
    old_restrict = config._restrict
    tmp = Path(tempfile.mkdtemp()) / "config.json"
    config.CONFIG_PATH = tmp
    config._cache = None
    config._restrict = lambda path: None
    try:
        config.save({
            "torbox": {"apiKey": "SECRET-TB"},
            "premiumize": {"apiKey": "SECRET-PM"},
            "abb": {"username": "u", "password": "SECRET-ABB",
                    "domain": "https://audiobookbay.lu"},
            "mam": {"username": "m", "password": "SECRET-MAM", "pin": "1"},
        })
        view = config.public_view()
        blob = repr(view)
        for secret in ("SECRET-TB", "SECRET-PM", "SECRET-ABB", "SECRET-MAM"):
            assert secret not in blob, secret
        assert view["torbox"]["configured"] is True
        assert view["premiumize"]["configured"] is True
        assert view["debrid"]["configured"] is True
        assert view["abb"]["configured"] is True
        assert view["abb"]["domain"] == "https://audiobookbay.lu"
        assert view["mam"]["configured"] is True
    finally:
        config.CONFIG_PATH, config._cache = old_path, old_cache
        config._restrict = old_restrict


def test_public_view_masks_library_credentials():
    old_path, old_cache = config.CONFIG_PATH, config._cache
    old_restrict = config._restrict
    tmp = Path(tempfile.mkdtemp()) / "config.json"
    config.CONFIG_PATH = tmp
    config._cache = None
    config._restrict = lambda path: None
    try:
        config.save_library_sources([{
            "slug": "examplelib", "name": "Example Public Library",
            "ils": "exampleils", "cardNumber": "SECRET-CARD",
            "pin": "SECRET-PIN",
        }])
        config.save({"library": {"identity": "SECRET-CHIP"}})
        view = config.public_view()
        blob = repr(view)
        for secret in ("SECRET-CARD", "SECRET-PIN", "SECRET-CHIP"):
            assert secret not in blob, secret
        sources = view["library"]["sources"]
        assert sources == [{
            "slug": "examplelib", "name": "Example Public Library",
            "ils": "exampleils", "hasCard": True, "hasPin": True,
        }]
        assert view["library"]["connected"] is True
    finally:
        config.CONFIG_PATH, config._cache = old_path, old_cache
        config._restrict = old_restrict


def test_config_patch_whitelist_and_provider_order():
    import server  # importing server only defines things

    patch = server._config_patch({
        "torbox": {"apiKey": "k"},
        "premiumize": {"apiKey": "p"},
        "abb": {"username": "u"},
        "mam": {"username": "m"},
        "debrid": {"providerOrder": ["premiumize", "bogus", "torbox"]},
        "yoto": {"clientId": "c", "accessToken": "SHOULD-GO"},
        "library": {"slug": "examplelib", "cardNumber": "SECRET",
                    "pin": "9999", "mp3Folder": "D:/mp3"},
        "hoopla": {"email": "x@example.com", "password": "y"},
        "nonsense": {"x": 1},
    })
    assert set(patch) == {"torbox", "premiumize", "abb", "mam", "debrid",
                          "yoto", "library"}
    assert patch["debrid"]["providerOrder"] == ["premiumize", "torbox"]
    assert patch["library"] == {"mp3Folder": "D:/mp3"}
    assert "accessToken" not in patch["yoto"]
    assert "hoopla" not in patch
    assert "nonsense" not in patch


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
