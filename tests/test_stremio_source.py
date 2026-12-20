"""Offline suite for the Stremio source (service/stremio_source.py).

No network, no keys: Cinemeta/addon responses are canned, and the
debrid facade is faked. Covers the id codec, search relevance, episode
map, release ranking, release-list payload, and detail -> chapters
pinning (a season pack must yield the chosen episode only).

Run:  python tests\\test_stremio_source.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import debrid, sources, stremio_source as st


# ------------------------------------------------------------- fakes

class FakeResponse:
    def __init__(self, body=None, status=200):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def get(self, url, timeout=None, **kwargs):
        self.calls.append(url)
        for fragment, body in self.routes.items():
            if fragment in url:
                return FakeResponse(body)
        return FakeResponse(None, 404)


HASH_A = "0123456789abcdef0123456789abcdef01234567"
HASH_B = "89abcdef0123456789abcdef0123456789abcdef"


def use(routes, addons=()):
    st._SESSION = FakeSession(routes)
    st.reset_caches()
    st._ADDONS = list(addons) or None


class FakeDebrid:
    def __init__(self, tracks=None, configured=True, state="cached"):
        self.tracks = list(tracks or [])
        self._configured = configured
        self._state = state
        self.calls = []

    def configured(self):
        return self._configured

    def resolve_tracks(self, info_hash, magnet="", include_video=False, provider=""):
        self.calls.append((info_hash, include_video))
        return ("torbox", [dict(t) for t in self.tracks])

    def status(self, info_hash, magnet="", provider=""):
        return (self._state, 0, "torbox")


def with_debrid(fake):
    original = debrid.Debrid.from_config
    debrid.Debrid.from_config = lambda: fake
    return original


# -------------------------------------------------------------- codec

def test_release_id_roundtrips_a_pipe_in_the_filename():
    sid = st.release_id("s", "tt1740717", 1, 5, HASH_A, 3,
                        "Show | S01E05.mkv")
    parsed = st.parse_id(sid)
    assert parsed == {
        "kind": "s", "imdb": "tt1740717", "season": 1, "episode": 5,
        "infoHash": HASH_A, "fileIdx": 3,
        "fileName": "Show | S01E05.mkv"}


def test_magnets_are_assembled_locally():
    magnet = st.magnet_for(HASH_A, "Dune Part Two")
    assert magnet.startswith("magnet:?xt=urn:btih:" + HASH_A)
    assert "dn=Dune%20Part%20Two" in magnet
    assert "&tr=udp%3A%2F%2Ftracker.opentrackr.org" in magnet


# ------------------------------------------------------------- search

def test_search_puts_the_exact_title_first_across_movies_and_series():
    use({
        "/catalog/movie/top/search=superbook.": {"metas": [
            {"id": "tt0829482", "type": "movie", "name": "Superbad",
             "releaseInfo": "2007"},
        ]},
        "/catalog/series/top/search=superbook.": {"metas": [
            {"id": "tt1740717", "type": "series", "name": "Superbook",
             "releaseInfo": "2011", "poster": "https://img/p.jpg"},
            {"id": "tt8203614", "type": "series",
             "name": "The Superbook Show", "releaseInfo": "2017"},
        ]},
    })
    rows = st.search("superbook")
    assert rows[0]["title"] == "Superbook"
    assert rows[0]["source"] == "stremio"
    assert rows[0]["sourceId"] == "s|tt1740717"
    assert rows[0]["year"] == "2011" and rows[0]["format"] == "Series"
    assert rows[0]["cover"] == "https://img/p.jpg"
    assert rows[-1]["title"] == "Superbad"


# ----------------------------------------------------------- episodes

def test_episode_map_sorts_seasons_and_keeps_specials_last():
    use({
        "/meta/series/tt1740717.json": {"meta": {"name": "Superbook",
            "videos": [
                {"season": 2, "number": 1, "name": "Second"},
                {"season": 1, "number": 2, "name": "Beta"},
                {"season": 1, "number": 1, "name": "Alpha"},
                {"season": 0, "number": 1, "name": "Special"},
            ]}},
    })
    data = st.episodes("tt1740717")
    assert data["title"] == "Superbook"
    assert [s for s, _eps in data["seasons"]] == [1, 2, 0]
    assert data["seasons"][0][1] == [(1, "Alpha"), (2, "Beta")]
    # second call is cached (one network request only)
    st.episodes("tt1740717")
    assert len(st._SESSION.calls) == 1


# ------------------------------------------------------------- ranking

def test_rank_prefers_cached_then_the_real_episode_then_small_release():
    cached_1080 = {"name": "[TB+] Torrentio\n1080p", "title": "8.0 GB"}
    cached_extras = {"name": "[TB+] Torrentio\n1080p",
                     "title": "Extras\nInside.The.Episodes-E05.mkv\n506 MB"}
    cached_episode = {"name": "[TB+] Torrentio\n1080p",
                      "title": "Show\nShow.S01E05.Pamyat.mkv\n405 MB"}
    uncached_480 = {"name": "[TB download] Torrentio\n480p", "title": "1.0 GB"}
    ordered = sorted([cached_1080, cached_extras, cached_episode, uncached_480],
                     key=lambda s: st._rank_key(s, 1, 5))
    assert ordered[0] is cached_episode
    assert ordered[-1] is uncached_480
    # 1080p is bigger than 480p: for a card, the compact release wins
    cached_480 = {"name": "[TB+] Torrentio\n480p", "title": "900 MB"}
    assert st._rank_key(cached_480, 1, 5) < st._rank_key(cached_1080, 1, 5)


# ------------------------------------------------------------ releases

def test_releases_are_ranked_rows_with_opaque_release_ids():
    use({
        "addon.test/stream/series/tt1740717:1:5.json": {"streams": [
            {"name": "[TB download] Torrentio\n1080p",
             "title": "Show\nShow.S01E05.1080p.mkv\n8.0 GB"},
            {"name": "[TB+] Torrentio\n480p",
             "title": "Show\nShow.S01E05.480p.mkv\n900 MB",
             "infoHash": HASH_B, "fileIdx": 4,
             "behaviorHints": {"filename": "Show.S01E05.480p.mkv"}},
        ]},
        "/meta/series/tt1740717.json": {"meta": {
            "name": "Superbook", "videos": [
                {"season": 1, "number": 5, "name": "Pamyat"}]}},
    }, addons=[("https://addon.test", "Torrentio")])
    data = st.releases("s|tt1740717|1|5")
    assert data["kind"] == "stremio" and data["source"] == "stremio"
    assert data["title"] == "Superbook — S01E05 Pamyat"
    assert len(data["streams"]) == 1        # the 1080 row has no infoHash
    row = data["streams"][0]
    assert row["cached"] is True and row["bytesTotal"] >= 900 * 1024 ** 2
    parsed = st.parse_id(row["id"])
    assert parsed["infoHash"] == HASH_B and parsed["fileIdx"] == 4
    assert parsed["fileName"] == "Show.S01E05.480p.mkv"
    # addon URLs can embed the user's debrid key — never in the payload
    assert "addon.test" not in str(data)


# -------------------------------------------------------------- detail

def test_detail_pins_the_chosen_episode_inside_a_season_pack():
    tracks = [
        {"index": 0, "name": "Show/Show.S01E01.mkv", "size": 500,
         "url": "", "provider": "torbox", "tid": "7", "fid": "1"},
        {"index": 1, "name": "Show/Show.S01E05.mkv", "size": 600,
         "url": "", "provider": "torbox", "tid": "7", "fid": "2"},
    ]
    fake = FakeDebrid(tracks)
    original = with_debrid(fake)
    try:
        use({"/meta/series/tt1740717.json": {"meta": {
            "name": "Superbook", "poster": "https://img/p.jpg",
            "videos": [{"season": 1, "number": 5, "name": "Pamyat"}]}}})
        sid = st.release_id("s", "tt1740717", 1, 5, HASH_B, 1,
                            "Show.S01E05.mkv")
        detail = st.item_detail(sid)
    finally:
        debrid.Debrid.from_config = original

    assert detail["source"] == "stremio"
    assert detail["title"] == "Superbook — S01E05 Pamyat"
    assert detail["format"] == "Series"
    assert len(detail["chapters"]) == 1
    assert detail["chapters"][0]["fileName"] == "Show.S01E05.mkv"
    assert detail["debrid"]["state"] == "cached"
    assert detail["debrid"]["infoHash"] == HASH_B
    assert fake.calls and fake.calls[0][1] is True   # include_video


def test_detail_without_a_debrid_key_says_so_instead_of_failing():
    fake = FakeDebrid(configured=False)
    original = with_debrid(fake)
    try:
        use({})
        detail = st.item_detail("m|tt1160419")
    finally:
        debrid.Debrid.from_config = original
    assert detail["debrid"]["state"] == "unconfigured"
    assert "TorBox" in detail["debrid"]["note"]


# ---------------------------------------------------------- media path

def test_media_tracks_keep_video_and_drop_samples():
    files = [
        {"id": 0, "name": "Dune.Part.Two.1080p.mkv", "size": 9 << 30},
        {"id": 1, "name": "sample.mkv", "size": 5 << 20},
        {"id": 2, "name": "cover.jpg", "size": 100},
        {"id": 3, "name": "trailer.mkv", "size": 30 << 20},
    ]
    tracks = debrid.media_tracks(files, "torbox", tid="42")
    assert [t["name"] for t in tracks] == ["Dune.Part.Two.1080p.mkv"]
    assert tracks[0]["fid"] == "0"


# ------------------------------------------------------ sources wiring

def test_sources_search_exposes_the_stremio_pool(monkeypatch=None):
    row = {"id": "stremio:s|tt1", "source": "stremio", "sourceId": "s|tt1",
           "title": "Superbook", "author": "", "year": "2011",
           "duration": 0, "chapters": 0, "format": "Series"}
    original = sources.stremio_source.search
    sources.stremio_source.search = lambda query, limit=16: [row]
    try:
        result = sources.search("superbook", sources=("stremio",), limit=8)
    finally:
        sources.stremio_source.search = original
    assert result["stremio"] == [row]
    assert result["accounts"] == [] and result["own"] == []


def test_sources_item_detail_routes_stremio():
    original = sources.stremio_source.item_detail
    sources.stremio_source.item_detail = lambda sid: {"source": "stremio",
                                                      "sourceId": sid}
    try:
        detail = sources.item_detail("stremio", "m|tt1")
    finally:
        sources.stremio_source.item_detail = original
    assert detail == {"source": "stremio", "sourceId": "m|tt1"}


# -------------------------------------------------------------- runner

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
