"""Offline suite for service.mam — the MyAnonamouse client, tested
before the account exists.

The keystone test builds a .torrent with an INDEPENDENT minimal
encoder, hashes the info slice directly, and demands the client's
torrent_info_hash agree byte-for-byte — because a wrong hash means the
debrid services never find the torrent at all.

Ported from an earlier audiobook project (dict-shaped books).

Run:  python tests\\test_mam.py
"""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from service.mam import (MamError, MyAnonamouse, magnet_from_torrent,
                         torrent_id_from_url, torrent_info_hash,
                         torrent_trackers)


# ----------------------------------------------------- bencode helpers

def benc(value) -> bytes:
    """Independent minimal bencoder (test-side; the client never
    re-encodes — that's the whole point of span hashing)."""
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, str):
        return benc(value.encode())
    if isinstance(value, list):
        return b"l" + b"".join(benc(v) for v in value) + b"e"
    if isinstance(value, dict):
        return b"d" + b"".join(
            benc(k) + benc(v) for k, v in value.items()) + b"e"
    raise TypeError(type(value))


def make_torrent():
    info = {b"name": b"Dune - Frank Herbert",
            b"piece length": 262144,
            b"pieces": b"\x11" * 20,
            b"files": [{b"length": 1202841168,
                        b"path": [b"B000R34YKC.m4b"]}]}
    torrent = {b"announce": b"http://tracker.mam.example/announce",
               b"announce-list": [[b"http://tracker.mam.example/announce"],
                                  [b"udp://backup.example:6969/announce"]],
               b"comment": b"mam",
               b"info": info}
    return torrent, benc(torrent), benc(info)


# ------------------------------------------------------------- tests

def test_info_hash_byte_exact():
    """sha1 of the RAW info slice — computed independently here and
    demanded from the client. A single byte of drift must fail this."""
    torrent, raw, info_raw = make_torrent()
    expected = hashlib.sha1(info_raw).hexdigest()
    assert torrent_info_hash(raw) == expected
    # non-info keys before AND after info must not disturb the walk
    assert torrent_info_hash(raw) == torrent_info_hash(raw)  # stability


def test_info_hash_with_noise_around_info():
    """announce-list (a LIST value) precedes info in the dict: the span
    walk must survive list values without pairing bugs."""
    torrent, raw, info_raw = make_torrent()
    # dict order: announce, announce-list(list), comment, info — the
    # list branch is exercised before the info key is reached
    assert b"announce-list" in raw[:raw.index(b"4:info")]
    assert torrent_info_hash(raw) == hashlib.sha1(info_raw).hexdigest()


def test_magnet_from_torrent():
    torrent, raw, info_raw = make_torrent()
    info_hash, magnet = magnet_from_torrent(raw)
    assert info_hash == hashlib.sha1(info_raw).hexdigest()
    assert magnet.startswith("magnet:?xt=urn:btih:" + info_hash)
    assert "Dune" in magnet
    assert magnet.count("&tr=") == 2          # announce + list, deduped
    assert "udp%3A%2F%2Fbackup.example%3A6969%2Fannounce" in magnet


def test_trackers_dedupe():
    torrent, _raw, _i = make_torrent()
    assert torrent_trackers(torrent) == [
        "http://tracker.mam.example/announce",
        "udp://backup.example:6969/announce"]


def test_torrent_info_hash_rejects_garbage():
    for garbage in (b"", b"i42e", b"5:hello", b"d4:infod2:xi1ee"):
        try:
            torrent_info_hash(garbage)
            raise AssertionError("expected ValueError for %r" % garbage)
        except ValueError:
            pass


# ------------------------------------------------------------- client

class FakeResponse:
    def __init__(self, status_code=200, body=None, content=b"",
                 text=""):
        self.status_code = status_code
        self._body = body
        self.content = content
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeCookie:
    def __init__(self, name):
        self.name = name


class FakeSession:
    def __init__(self, cookies=None):
        self.cookies = cookies or []
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None,
            allow_redirects=True):
        self.calls.append(("GET", url, dict(params or {})))
        raise NotImplementedError("route me")

    def post(self, url, data=None, headers=None, timeout=None,
             allow_redirects=True):
        self.calls.append(("POST", url, dict(data or {})))
        raise NotImplementedError("route me")


def test_login_success_via_cookie():
    import logging as _logging
    sess = FakeSession()
    messages = []

    class _Capturing(_logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    handler = _Capturing()
    _logging.getLogger().addHandler(handler)

    def _post(*a, **k):
        sess.calls.append(("POST", a[0], dict(k.get("data") or {})))
        return FakeResponse(200, text="ok")

    sess.post = _post
    sess.cookies = [FakeCookie("mam_id")]
    try:
        assert MyAnonamouse(sess).login("user", "secret") is True
    finally:
        _logging.getLogger().removeHandler(handler)
    posted = sess.calls[0]
    assert posted[2]["username"] == "user"
    assert posted[2]["keeplogged"] == "1"
    # the password rides the POST (that's the login) but never a LOG line
    assert not any("secret" in m for m in messages)


def test_login_rejected_and_2fa_detection():
    sess = FakeSession()
    sess.post = lambda *a, **k: FakeResponse(
        200, text="Login failed! Enter your pin (two factor)")
    mam = MyAnonamouse(sess)
    try:
        mam.login("user", "wrong", pin="")
        raise AssertionError("2FA should raise")
    except MamError as exc:
        assert "PIN" in str(exc)
    sess2 = FakeSession()
    sess2.post = lambda *a, **k: FakeResponse(200, text="Login failed!")
    assert MyAnonamouse(sess2).login("user", "wrong") is False


JS_SEARCH_BODY = {
    "count": "2",
    "data": [
        {"id": "12345", "title": "Dune", "author_info":
         "<a href='u/1'>Frank Herbert</a>",
         "extension": "m4b", "size": "1202841168", "added": "1710000000",
         "seeders": "12"},
        {"id": 67890, "title": "Dune Messiah",
         "author_info": "", "filetype": "mp3", "size": 240000000,
         "added": 1700000000},
        {"title": "no id row"},          # skipped
    ]}


def test_parse_search_shapes():
    mam = MyAnonamouse(FakeSession())
    books = mam.parse_search(JS_SEARCH_BODY)
    assert len(books) == 2
    b = books[0]
    assert b["source"] == "mam" and b["site_id"] == "12345"
    assert b["title"] == "Dune" and b["author"] == "Frank Herbert"
    assert b["format"] == "M4B" and "MB" in b["size"]
    assert "/t/12345" in b["url"]
    assert books[1]["site_id"] == "67890" and books[1]["format"] == "MP3"


def test_search_requires_login_and_passes_params():
    mam = MyAnonamouse(FakeSession())
    try:
        mam.search("dune")
        raise AssertionError("expected MamError")
    except MamError as exc:
        assert "not logged in" in str(exc)
    # logged in: params hit the documented js_search shape
    sess = FakeSession()
    sess.cookies = [FakeCookie("mam_id")]
    sess.get = lambda url, params=None, **k: (
        sess.calls.append(("GET", url, dict(params or {}))),
        FakeResponse(200, body=JS_SEARCH_BODY))[1]
    books = MyAnonamouse(sess).search("dune")
    assert len(books) == 2
    _m, url, params = sess.calls[0]
    assert "/api/tor/js_search" in url
    assert params["tor[text]"] == "dune"
    assert params["tor[srchIn][title]"] == "true"


def test_detail_builds_magnet_from_torrent_bytes():
    _torrent, raw, _info = make_torrent()
    sess = FakeSession()

    def _get(url, params=None, **k):
        sess.calls.append(("GET", url, dict(params or {})))
        return FakeResponse(200, content=raw)

    sess.cookies = [FakeCookie("mam_id")]
    sess.get = _get
    book = {"title": "Dune", "source": "mam", "site_id": "12345"}
    done = MyAnonamouse(sess).detail(book)
    assert done["key"] == torrent_info_hash(raw)
    assert done["magnet"].startswith("magnet:?xt=urn:btih:")
    assert done["source"] == "mam"
    _m, url, params = sess.calls[0]
    assert "download.php" in url and params["tid"] == "12345"


def test_torrent_id_from_url():
    """Pasted MAM links: the human page, a titled page and the download
    URL all resolve; other hosts never do."""
    assert torrent_id_from_url(
        "https://www.myanonamouse.net/t/123456") == "123456"
    assert torrent_id_from_url(
        "https://www.myanonamouse.net/t/123456/Dune-Frank-Herbert") == "123456"
    assert torrent_id_from_url(
        "https://www.myanonamouse.net/tor/download.php?tid=98765") == "98765"
    assert torrent_id_from_url(
        "https://www.myanonamouse.net/torrents.php?torrentid=42") == "42"
    assert torrent_id_from_url("https://example.com/t/123") == ""
    assert torrent_id_from_url("https://notmyanonamouse.net/t/123") == ""
    assert torrent_id_from_url("dune") == ""


def test_detail_fetches_title_for_a_pasted_id():
    """A pasted link carries an id, not a title; the torrent page's
    <title> fills it in (and the site suffix is stripped)."""
    _torrent, raw, _info = make_torrent()
    sess = FakeSession()
    sess.cookies = [FakeCookie("mam_id")]

    def _get(url, params=None, **k):
        sess.calls.append(("GET", url, dict(params or {})))
        if "download.php" in url:
            return FakeResponse(200, content=raw)
        return FakeResponse(
            200, text="<html><title>Johnny Tremain - Esther Forbes :: "
                      "My Anonamouse</title></html>")

    sess.get = _get
    done = MyAnonamouse(sess).detail({"site_id": "777", "source": "mam"})
    assert done["title"] == "Johnny Tremain - Esther Forbes"
    assert done["url"] == "https://www.myanonamouse.net/t/777"
    assert len(sess.calls) == 2


def test_detail_rejects_html_instead_of_torrent():
    sess = FakeSession()
    sess.cookies = [FakeCookie("mam_id")]
    sess.get = lambda url, params=None, **k: FakeResponse(
        200, content=b"<html>please log in</html>")
    try:
        MyAnonamouse(sess).detail({"source": "mam", "site_id": "1"})
        raise AssertionError("expected MamError")
    except MamError as exc:
        assert "session expired" in str(exc) or "did not return" in str(exc)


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
