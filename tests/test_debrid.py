"""Offline suite for service.debrid — the whole TorBox/Premiumize client
is driven through a canned-response fake session (no network, no keys).

Ported from an earlier audiobook project with the dict-shaped track API.

Run:  python tests\\test_debrid.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service.debrid import (Debrid, DebridError, PremiumizeClient,
                            TorBoxClient, audio_tracks, hash_of,
                            is_audio_file, natural_key)


# ------------------------------------------------------------- fakes

class FakeResponse:
    def __init__(self, status_code=200, body=None, headers=None,
                 text=""):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    """Records calls; answers from a {(method, path): response-or-fn}
    route table. The full URL is matched by substring so query strings
    and the BASE prefix don't matter."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def request(self, method, url, params=None, data=None, headers=None,
                timeout=None, allow_redirects=True, json=None):
        self.calls.append({"method": method, "url": url,
                           "params": dict(params or {}),
                           "data": dict(data or {}),
                           "json": json})
        for (m, frag), resp in self.routes.items():
            if m == method and frag in url:
                if callable(resp):
                    return resp(self)
                return resp
        return FakeResponse(404, {"success": False, "error": "no route"})


def make_debrid(order=None, torbox="k-tb", premiumize="k-pm"):
    return Debrid({"torbox": torbox, "premiumize": premiumize},
                  order=order or ["torbox", "premiumize"])


# ------------------------------------------------------------- helpers

def test_audio_helpers():
    assert is_audio_file("Book/Part 10.mp3")
    assert is_audio_file("book.m4b")
    assert not is_audio_file("cover.jpg")
    assert not is_audio_file("playlist.nfo")
    # natural order: 2 before 10 — the whole reason tracks get sorted
    names = ["Chapter 10.mp3", "Chapter 2.mp3", "Chapter 1.mp3"]
    assert sorted(names, key=natural_key) == \
        ["Chapter 1.mp3", "Chapter 2.mp3", "Chapter 10.mp3"]
    tracks = audio_tracks(
        [{"id": 3, "name": "Chapter 10.mp3", "size": 5},
         {"id": 1, "name": "cover.jpg", "size": 1},
         {"id": 2, "name": "Chapter 2.mp3", "size": 4}],
        "torbox", tid="t-99")
    assert [t["name"] for t in tracks] == ["Chapter 2.mp3", "Chapter 10.mp3"]
    assert [t["index"] for t in tracks] == [0, 1]
    assert tracks[0]["tid"] == "t-99" and tracks[0]["fid"] == "2"
    assert tracks[0]["url"] == ""


def test_fellowship_roman_vs_digit_order():
    """Regression (live-caught on the Fellowship torrent): the uploader
    wrote 22 files as 'Book I/II - Chapter NN' but one as 'Book 1 -
    Chapter 08'. Plain natural sort put the stray digit-file at position
    0, so playback started on chapter 8 with the label '01'. Roman-
    numbered words must sort as their arabic values."""
    folder = "The Lord of the Rings The Fellowship of the Ring/"
    names = [
        folder + "Book 1 - Chapter 08 - Fog on the Barrow Downs.mp3",
        folder + "Book I - Chapter 01 - A Long Expected Party.mp3",
        folder + "Book I - Chapter 02 - The Shadow of the Past.mp3",
        folder + "Book I - Chapter 12 - Flight to the Ford.mp3",
        folder + "Book II - Chapter 01 - Many Meetings.mp3",
        folder + "Book II - Chapter 10 - The Breaking.mp3",
    ]
    ordered = sorted(names, key=natural_key)
    # chapter 08 slots into Book I between 02 and 12 — not at the front
    assert ordered[0].endswith("Chapter 01 - A Long Expected Party.mp3")
    assert ordered[1].endswith("Chapter 02 - The Shadow of the Past.mp3")
    assert ordered[2].endswith("Chapter 08 - Fog on the Barrow Downs.mp3")
    assert ordered[3].endswith("Chapter 12 - Flight to the Ford.mp3")
    assert ordered[4].endswith("Book II - Chapter 01 - Many Meetings.mp3")


def test_natural_key_never_compares_digits_with_text():
    """Type-tagged keys: mixed digit/letter names must order (any order
    is fine) without ever raising a cross-type TypeError."""
    weird = ["1 a.mp3", "a 1.mp3", "Track 2.mp3", "Track 10.mp3",
             "iv tape 4.mp3", "ivory disk iv.mp3", "Disc IV.mp3",
             "Disc 4.mp3"]
    assert sorted(weird, key=natural_key)  # no raise == pass
    ordered = sorted(weird, key=natural_key)
    # same-value roman and digit forms land adjacent (either order)
    i4 = [i for i, n in enumerate(ordered) if n in
          ("Disc IV.mp3", "Disc 4.mp3")]
    assert abs(i4[0] - i4[1]) == 1


def test_zero_file_id_is_valid():
    """Regression: TorBox single-file torrents carry file id 0 — the
    id must survive as "0", not collapse to "" (a falsy-zero bug
    live-caught on Dune's single m4b)."""
    tracks = audio_tracks([{"id": 0, "name": "book.m4b", "size": 5}],
                          "torbox", tid=146153788)
    assert tracks[0]["fid"] == "0" and tracks[0]["tid"] == "146153788"


def test_hash_of():
    mag = ("magnet:?xt=urn:btih:061850EAD3EB6F1C5C6D8420211B4BBF2D4EE3E2"
           "&tr=http://t1/announce&dn=dune")
    assert hash_of(mag) == "061850ead3eb6f1c5c6d8420211b4bbf2d4ee3e2"
    assert hash_of("not a magnet") == ""


# ------------------------------------------------------------- torbox

def test_torbox_check_cached():
    ok = FakeSession({("GET", "/torrents/checkcached"): FakeResponse(
        200, {"success": True,
              "data": {"061850ead3eb6f1c5c6d8420211b4bbf2d4ee3e2": True}})})
    assert TorBoxClient("k", ok).check_cached(
        "061850ead3eb6f1c5c6d8420211b4bbf2d4ee3e2") is True
    no = FakeSession({("GET", "/torrents/checkcached"): FakeResponse(
        200, {"success": True, "data": {}})})
    assert TorBoxClient("k", no).check_cached(
        "061850ead3eb6f1c5c6d8420211b4bbf2d4ee3e2") is False


def test_torbox_unauthorized():
    bad = FakeSession({("GET", "/torrents/checkcached"):
                       FakeResponse(401, {"detail": "unauthorized"})})
    try:
        TorBoxClient("SECRET-KEY-XYZ", bad).check_cached("a" * 40)
        raise AssertionError("expected DebridError")
    except DebridError as exc:
        assert "unauthorized" in str(exc).lower()
        assert "SECRET-KEY-XYZ" not in str(exc)   # the key never leaks


def test_torbox_files_flow():
    """magnet -> createtorrent (idempotent id recovery) -> mylist?id=
    shows the cached torrent with real per-file ids -> tracks come back
    natural-sorted with tid/fid and no stored url. Field shapes are the
    LIVE ones (cached bool, download_state, 0..1 progress)."""
    hash_ = "b" * 40

    def mylist(sess):
        # mylist?id= only answers after createtorrent recovered the id
        if any(c["method"] == "POST" for c in sess.calls):
            return FakeResponse(200, {"success": True, "data": [{
                "id": 77, "hash": hash_, "name": "Dune",
                "download_state": "cached", "cached": True,
                "progress": 1,
                "files": [{"id": 12, "name": "Part 02.mp3", "size": 9},
                          {"id": 11, "name": "Part 01.mp3", "size": 8},
                          {"id": 99, "name": "cover.jpg", "size": 1}]}]})
        return FakeResponse(200, {"success": True, "data": []})

    sess = FakeSession({
        ("GET", "/torrents/mylist"): mylist,
        ("POST", "/torrents/createtorrent"): FakeResponse(
            200, {"success": True, "detail": "Found Cached Torrent.",
                  "data": {"torrent_id": 77}}),
    })
    tracks = TorBoxClient("k", sess).files(hash_, "magnet:?xt=urn:btih:" + hash_)
    assert [t["name"] for t in tracks] == ["Part 01.mp3", "Part 02.mp3"]
    assert tracks[0]["fid"] == "11" and tracks[0]["tid"] == "77"
    assert tracks[0]["url"] == ""                    # minted per download
    assert any("createtorrent" in c["url"] for c in sess.calls)


def test_torbox_status_field_reality():
    """A torrent dict WITHOUT a `status` key (the first-cut bug: the
    client read a field that never exists). cached bool and
    download_state are what TorBox actually sends."""
    hash_ = "d" * 40
    sess = FakeSession({
        ("POST", "/torrents/createtorrent"): FakeResponse(
            200, {"success": True, "data": {"torrent_id": 5}}),
        ("GET", "/torrents/mylist"): FakeResponse(200, {
            "success": True, "data": [{"id": 5, "hash": hash_,
                                       "cached": False,
                                       "download_state": "downloading",
                                       "progress": 0.42, "files": []}]}),
    })
    st, prog, t = TorBoxClient("k", sess).status(
        hash_, "magnet:?xt=urn:btih:" + hash_)
    assert st == "downloading" and prog == 42


def test_torbox_file_url_redirect_and_json():
    r302 = FakeSession({("GET", "/torrents/requestdl"): FakeResponse(
        302, None, headers={"Location": "https://cdn.example/f.mp3"})})
    assert TorBoxClient("k", r302).file_url(1, 2) == \
        "https://cdn.example/f.mp3"
    rjson = FakeSession({("GET", "/torrents/requestdl"): FakeResponse(
        200, {"success": True,
              "data": "https://cdn.example/g.m4b"})})
    assert TorBoxClient("k", rjson).file_url(1, 2) == \
        "https://cdn.example/g.m4b"


def test_torbox_stalled_state_is_not_queued():
    """Live-caught: a dead torrent answers "stalled (no seeds)". Falling
    through to "queued" parked the job on "waiting" for six hours."""
    hash_ = "e" * 40
    sess = FakeSession({
        ("POST", "/torrents/createtorrent"): FakeResponse(
            200, {"success": True, "data": {"torrent_id": 5}}),
        ("GET", "/torrents/mylist"): FakeResponse(200, {
            "success": True, "data": [{"id": 5, "hash": hash_,
                                       "cached": False,
                                       "download_state": "stalled (no seeds)",
                                       "progress": 0, "seeds": 0,
                                       "peers": 3, "eta": 8640000}]}),
    })
    st, prog, t = TorBoxClient("k", sess).status(
        hash_, "magnet:?xt=urn:btih:" + hash_)
    assert st == "stalled" and prog == 0
    assert TorBoxClient._as_status({"download_state": "stalled (no peers)"}) \
        == "stalled"
    assert TorBoxClient._as_status({"download_state": "paused"}) == "paused"
    assert TorBoxClient._as_status({"download_state": "metadl"}) == "checking"


def test_torbox_remove_torrent_uses_a_json_body():
    """controltorrent rejects form encoding with a 422 — the body must be
    JSON (live-verified 2026-11-15)."""
    sess = FakeSession({("POST", "/torrents/controltorrent"): FakeResponse(
        200, {"success": True, "detail": "Torrent deleted successfully."})})
    assert TorBoxClient("k", sess).remove_torrent(146321317) is True
    call = sess.calls[0]
    assert call["json"] == {"torrent_id": 146321317, "operation": "delete"}
    assert call["data"] == {}


# --------------------------------------------------------- premiumize

PM_HASH = "c" * 40
PM_MAGNET = "magnet:?xt=urn:btih:" + PM_HASH.upper() + "&dn=x"


def _pm_session(cached=True, status="finished", progress=1.0):
    return FakeSession({
        ("POST", "/cache/check"): FakeResponse(200, {
            "status": "success",
            "response": {"items": [
                {"status": "cached" if cached else "miss",
                 "id": PM_HASH}]}},),
        ("GET", "/transfer/list"): FakeResponse(200, {
            "status": "success",
            "response": {"transfers": [{
                "id": "tr-1", "src": PM_MAGNET, "status": status,
                "progress": progress, "folder_id": "fold-9"}]}}),
        ("POST", "/transfer/create"): FakeResponse(200, {
            "status": "success",
            "response": {"id": "tr-1", "name": "x"}}),
        ("GET", "/folder/list"): FakeResponse(200, {
            "status": "success",
            "response": {"files": [
                {"id": "f1", "name": "Disk 2/07 Track 10.mp3", "size": 30,
                 "url": "https://pm.example/d2t10.mp3"},
                {"id": "f2", "name": "Disk 2/07 Track 2.mp3", "size": 20,
                 "url": "https://pm.example/d2t2.mp3"},
                {"id": "f3", "name": "art.png", "size": 1,
                 "url": "https://pm.example/art.png"}]}}),
    })


def test_premiumize_cached_and_files():
    c = PremiumizeClient("k", _pm_session())
    assert c.check_cached(PM_HASH) is True
    tracks = c.files(PM_HASH, PM_MAGNET)
    assert [t["name"] for t in tracks] == \
        ["Disk 2/07 Track 2.mp3", "Disk 2/07 Track 10.mp3"]
    assert tracks[0]["url"] == "https://pm.example/d2t2.mp3"


def test_premiumize_gets_send_the_key_in_the_query():
    """The live API reads apikey from the query string; a GET body is
    ignored, which made every authenticated call answer "Not logged in"
    and pushed the app onto TorBox."""
    sess = FakeSession({
        ("GET", "/account/info"): FakeResponse(
            200, {"status": "success", "customer_id": "1"})})
    PremiumizeClient("k-pm", sess)._call("GET", "/account/info")
    call = sess.calls[0]
    assert call["params"]["apikey"] == "k-pm"
    assert "apikey" not in call["data"]


def test_premiumize_http_error_is_not_an_empty_success():
    """A foreign host's JSON body used to pass as a valid response."""
    sess = FakeSession({
        ("GET", "/account/info"): FakeResponse(
            403, {"detail": "Open WebUI is for chatting on its own page."})})
    try:
        PremiumizeClient("k", sess)._call("GET", "/account/info")
        raise AssertionError("expected DebridError")
    except DebridError as exc:
        assert "HTTP 403" in str(exc)


def test_premiumize_live_cache_shape_and_seeding_status():
    sess = FakeSession({
        ("POST", "/cache/check"): FakeResponse(
            200, {"status": "success", "response": [True],
                  "filename": ["x"]})})
    assert PremiumizeClient("k", sess).check_cached(PM_HASH) is True
    # "seeding" means the torrent finished and its files are available
    assert PremiumizeClient._as_status({"status": "seeding"}) == "cached"


def test_premiumize_live_folder_shape_walks_subfolders():
    def folder(sess):
        fid = sess.calls[-1]["params"].get("id")
        if fid == "root":
            return FakeResponse(200, {"status": "success", "content": [
                {"id": "sub", "name": "Disc 1", "type": "folder"},
                {"id": "f0", "name": "cover.jpg", "type": "file",
                 "size": 1, "link": "https://pm/cover.jpg"}]})
        return FakeResponse(200, {"status": "success", "content": [
            {"id": "f1", "name": "Track 2.mp3", "type": "file",
             "size": 20, "link": "https://pm/t2.mp3"},
            {"id": "f2", "name": "Track 10.mp3", "type": "file",
             "size": 30, "link": "https://pm/t10.mp3"}]})

    sess = FakeSession({
        ("GET", "/transfer/list"): FakeResponse(200, {
            "status": "success", "transfers": [{
                "id": "tr-1", "src": PM_MAGNET, "status": "seeding",
                "progress": 1.0, "folder_id": "root"}]}),
        ("GET", "/folder/list"): folder,
    })
    tracks = PremiumizeClient("k", sess).files(PM_HASH, PM_MAGNET)
    assert [t["name"] for t in tracks] == ["Track 2.mp3", "Track 10.mp3"]
    assert tracks[0]["url"] == "https://pm/t2.mp3"


def test_premiumize_single_file_transfer_uses_item_details():
    sess = FakeSession({
        ("GET", "/transfer/list"): FakeResponse(200, {
            "status": "success", "transfers": [{
                "id": "tr-1", "src": PM_MAGNET, "status": "finished",
                "progress": 1.0, "folder_id": None, "file_id": "file-9"}]}),
        ("GET", "/item/details"): FakeResponse(200, {
            "status": "success", "id": "file-9", "name": "Book.m4b",
            "size": 5, "link": "https://pm/book.m4b"}),
    })
    tracks = PremiumizeClient("k", sess).files(PM_HASH, PM_MAGNET)
    assert [t["name"] for t in tracks] == ["Book.m4b"]
    assert tracks[0]["url"] == "https://pm/book.m4b"


def test_premiumize_add_without_an_id_is_a_failure():
    sess = FakeSession({
        ("POST", "/transfer/create"): FakeResponse(200, {"status": "success"})})
    try:
        PremiumizeClient("k", sess).add(PM_MAGNET)
        raise AssertionError("expected DebridError")
    except DebridError as exc:
        assert "no id" in str(exc)
    # the facade must not claim a phantom queue either
    d = Debrid({"premiumize": "k"}, order=["premiumize"], session=sess)
    assert d.add_first(PM_MAGNET) == ""


def test_premiumize_finds_transfer_by_recovered_id():
    """The live transfer list has no magnet/hash at all (src is an API
    job URL). The id returned by the idempotent create is what maps a
    hash back to its transfer."""
    sess = FakeSession({
        ("POST", "/transfer/create"): FakeResponse(
            200, {"status": "success", "id": "tr-7", "name": "Dune"}),
        ("GET", "/transfer/list"): FakeResponse(200, {
            "status": "success", "transfers": [{
                "id": "tr-7",
                "src": "https://www.premiumize.me/api/job/src?id=tr-7",
                "status": "seeding", "progress": 1.0,
                "folder_id": "fold-7", "file_id": None}]}),
    })
    client = PremiumizeClient("k", sess)
    st, prog, t = client.status(PM_HASH, PM_MAGNET)
    assert st == "cached" and t["id"] == "tr-7"
    # and it stays found without re-sending the magnet
    st2, _p, t2 = client.status(PM_HASH)
    assert st2 == "cached" and t2["id"] == "tr-7"


def test_explicit_provider_is_used_alone():
    """A provider picked in the Links dialog must not fall through to the
    configured order — that is the bug where Premiumize was chosen and
    TorBox did the work."""
    sess_p = _pm_session()
    d = Debrid({"torbox": "k-tb", "premiumize": "k-pm"},
               order=["torbox", "premiumize"], session=sess_p)
    assert d.add_first(PM_MAGNET, provider="premiumize") == "premiumize"
    prov, tracks = d.resolve_tracks(PM_HASH, PM_MAGNET,
                                    provider="premiumize")
    assert prov == "premiumize" and len(tracks) == 2
    # a provider with no configured client is not silently substituted
    d2 = Debrid({"premiumize": "k-pm"}, order=["premiumize"], session=sess_p)
    assert d2.add_first(PM_MAGNET, provider="torbox") == ""
    assert d2.status_info(PM_HASH, provider="torbox")["state"] == "missing"


def test_premiumize_status_mapping():
    c = PremiumizeClient("k", _pm_session(status="running", progress=0.42,
                                          cached=False))
    st, prog, t = c.status(PM_HASH)
    assert st == "downloading" and prog == 42
    assert c.check_cached(PM_HASH) is False


# ------------------------------------------------------------- facade

def test_facade_provider_order_and_resolve():
    sess_t = FakeSession({
        ("GET", "/torrents/checkcached"): FakeResponse(
            200, {"success": True, "data": {}}),
    })
    sess_p = _pm_session()
    d = make_debrid()
    # inject fakes per provider (facade builds its own otherwise)
    d._clients = {"torbox": TorBoxClient("k", sess_t),
                  "premiumize": PremiumizeClient("k", sess_p)}
    assert d.providers() == ["torbox", "premiumize"]   # TorBox first
    assert d.availability(PM_HASH) == {"torbox": False,
                                       "premiumize": True}
    prov, tracks = d.resolve_tracks(PM_HASH, PM_MAGNET)
    assert prov == "premiumize" and len(tracks) == 2
    # preference flips the try order
    d2 = make_debrid(order=["premiumize", "torbox"])
    assert d2.providers() == ["premiumize", "torbox"]


def test_facade_play_url():
    sess_p = _pm_session()
    d = make_debrid()
    d._clients = {"premiumize": PremiumizeClient("k", sess_p)}
    _prov, tracks = d.resolve_tracks(PM_HASH, PM_MAGNET)
    assert d.play_url(tracks[0]) == "https://pm.example/d2t2.mp3"
    # torbox track with empty url mints via requestdl
    rjson = FakeSession({("GET", "/torrents/requestdl"): FakeResponse(
        200, {"success": True, "data": "https://tb.example/a.mp3"})})
    d._clients["torbox"] = TorBoxClient("k", rjson)
    tb_track = {"index": 0, "name": "a.mp3", "provider": "torbox",
                "tid": "7", "fid": "9", "url": ""}
    assert d.play_url(tb_track) == "https://tb.example/a.mp3"


def test_facade_status_info_carries_seeds_and_transfer_id():
    hash_ = "f" * 40
    sess = FakeSession({
        ("GET", "/torrents/mylist"): FakeResponse(200, {
            "success": True, "data": [{"id": 41, "hash": hash_, "cached": False,
                                       "download_state": "downloading",
                                       "progress": 0.4, "seeds": 7, "peers": 12,
                                       "eta": 300}]}),
    })
    d = make_debrid()
    d._clients = {"torbox": TorBoxClient("k", sess)}
    info = d.status_info(hash_)
    assert info["state"] == "downloading" and info["progress"] == 40
    assert info["seeds"] == 7 and info["peers"] == 12 and info["eta"] == 300
    assert info["transferId"] == 41 and info["provider"] == "torbox"


def test_facade_remove_dispatches_to_the_provider():
    sess = FakeSession({("POST", "/torrents/controltorrent"): FakeResponse(
        200, {"success": True})})
    d = make_debrid()
    d._clients = {"torbox": TorBoxClient("k", sess)}
    assert d.remove("torbox", 42) is True
    try:
        d.remove("premiumize", 42)
        raise AssertionError("expected DebridError")
    except DebridError as exc:
        assert "no client" in str(exc)


def test_facade_dead_provider_does_not_block():
    """One provider's API failing must not hide the other's answer — the
    audiobook player learned this the hard way with lapsed
    subscriptions."""
    dead = FakeSession()      # no routes -> 404 every call
    d = make_debrid()
    d._clients = {"torbox": TorBoxClient("k", dead),
                  "premiumize": PremiumizeClient("k", _pm_session())}
    assert d.availability(PM_HASH)["premiumize"] is True
    prov, tracks = d.resolve_tracks(PM_HASH, PM_MAGNET)
    assert prov == "premiumize" and tracks


def test_no_keys_means_no_clients():
    """Without keys the facade must be inert, not crash — the app has to
    work for a user who never configures debrid."""
    d = Debrid({"torbox": "", "premiumize": ""})
    assert d.providers() == []
    assert d.configured() is False
    assert d.availability("a" * 40) == {}
    assert d.resolve_tracks("a" * 40, "magnet:?xt=urn:btih:" + "a" * 40) == ("", [])
    assert d.status("a" * 40) == ("missing", 0, "")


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
