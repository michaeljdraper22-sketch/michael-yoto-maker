"""Offline suite for service.abb — parses the LIVE fixture pages captured
from audiobookbay.lu (tests/fixtures/*.html, parse-only data). The
client's network behavior is driven through a fake session.

Ported from an earlier audiobook project (dict-shaped books).

Run:  python tests\\test_abb.py
"""

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from service import abb as abb_mod
from service.abb import (AudioBookBay, AbbError, looks_like_login_wall,
                         parse_detail, parse_search, _tracker_urls)

SEARCH_HTML = (HERE / "fixtures" / "search_dune.html").read_text(
    encoding="utf-8", errors="replace")
DETAIL_HTML = (HERE / "fixtures" / "detail_dune.html").read_text(
    encoding="utf-8", errors="replace")

DUNE_HASH = "061850ead3eb6f1c5c6d8420211b4bbf2d4ee3e2"

# A real zero-hit search: WordPress' "nothing matched" line inside the
# content column, with the theme's "latest posts" widgets in the
# sidebars. Those sidebar blocks also say class="post" and carry /abss/
# links, which is exactly how they used to be mistaken for results.
NO_RESULTS_HTML = """<html><body>
<div id="wrap">
 <div id="header"><div class="topMenu"><a href="/member/login">Login</a></div></div>
 <div id="page">
  <div id="content">
   <h1 class="archiveTitle">Search Results</h1>
   <p>Sorry, but nothing matched your search terms. Please try again
      with some different keywords.</p>
  </div>
  <div id="lsidebar">
   <div class="post"><div class="postTitle"><h2>
    <a href="/abss/the-ernest-hemingway-collection/">The Ernest Hemingway Collection</a>
   </h2></div></div>
   <div class="post"><div class="postTitle"><h2>
    <a href="/abss/the-stoicism-collection/">The Stoicism Collection</a>
   </h2></div></div>
  </div>
  <div id="rsidebar">
   <div class="post"><div class="postTitle"><h2>
    <a href="/abss/how-the-grinch-stole-christmas/">How the Grinch Stole Christmas</a>
   </h2></div></div>
  </div>
  <div id="footer"></div>
 </div>
</div>
</body></html>"""

# One real result in the content column, one decoy in the sidebar.
SCOPED_HTML = """<html><body>
 <div id="content">
  <div class="post"><div class="postTitle"><h2>
   <a href="/abss/the-dune-saga-fully-chaptered-frank-herbert/">The Dune Saga</a>
  </h2></div><div class="postInfo">Format: M4B</div></div>
 </div>
 <div id="rsidebar">
  <div class="post"><div class="postTitle"><h2>
   <a href="/abss/the-ernest-hemingway-collection/">The Ernest Hemingway Collection</a>
  </h2></div></div>
 </div>
</body></html>"""

LOGIN_WALL_HTML = """<html><body>
 <h1>Members only</h1>
 <form name="loginform" action="https://audiobookbay.lu/wp-login.php" method="post">
  <input type="text" name="log"><input type="password" name="pwd">
 </form>
</body></html>"""


# ------------------------------------------------------------- fakes

class FakeResponse:
    def __init__(self, status_code=200, text="", url=""):
        self.status_code = status_code
        self.text = text
        self.url = url


class FakeCookie:
    def __init__(self, name):
        self.name = name


class FakeSession:
    def __init__(self, get_routes=None, post_routes=None, cookies=None):
        self._get = get_routes or {}     # {(substr, resp)} first match wins
        self._post = post_routes or {}
        self.cookies = cookies or []
        self.calls = []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(("GET", url))
        for substr, resp in self._get.items():
            if substr in url:
                return resp
        return FakeResponse(500, "")

    def post(self, url, data=None, headers=None, timeout=None,
             allow_redirects=True):
        self.calls.append(("POST", url, dict(data or {})))
        for substr, resp in self._post.items():
            if substr in url:
                return resp
        return FakeResponse(500, "")


class FlakySession:
    """Answers `failures` requests with HTTP 500, then serves `ok`."""

    def __init__(self, failures, ok):
        self.failures = failures
        self.ok = ok
        self.calls = []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(url)
        if len(self.calls) <= self.failures:
            return FakeResponse(500, "")
        return self.ok


# ------------------------------------------------------------- parsing

def test_parse_search():
    books = parse_search(SEARCH_HTML, "https://audiobookbay.lu")
    assert len(books) >= 5, "expected a real result block, got %d" % len(books)
    for b in books:
        assert "/abss/" in b["url"]
        assert b["title"]
        assert b["source"] == "abb"
    # the fixture's first hit (live): The Dune Saga, M4B
    assert "Dune" in books[0]["title"]
    assert books[0]["format"].upper().startswith("M4B")
    # the unit rides AFTER the closing span on the page — it must survive
    assert "GB" in books[0]["size"], books[0]["size"]
    # no duplicates
    urls = [b["url"] for b in books]
    assert len(urls) == len(set(urls))


def test_parse_search_no_results_ignores_sidebar():
    """The bug report's page: identical sidebar posts for every query.
    A 'nothing matched' page must parse to [], not to the furniture."""
    assert parse_search(NO_RESULTS_HTML, "https://audiobookbay.lu") == []


def test_parse_search_live_not_found_heading():
    """audiobookbay.lu currently words zero hits as 'Not Found / Please
    try again with another query' (verified live 2026-12-09)."""
    html = ("<div id='content'><h1>Not Found</h1>"
            "<p>Please try again with another query</p></div>"
            "<div id='rsidebar'><div class='post'><div class='postTitle'>"
            "<h2><a href='/abss/the-stoicism-collection/'>The Stoicism "
            "Collection</a></h2></div></div></div>")
    assert parse_search(html, "https://audiobookbay.lu") == []


def test_parse_search_scopes_to_content_column():
    books = parse_search(SCOPED_HTML, "https://audiobookbay.lu")
    assert [b["title"] for b in books] == ["The Dune Saga"]


def test_parse_detail():
    book = parse_detail(DETAIL_HTML,
                        "https://audiobookbay.lu/abss/dune-frank-herbert-2/")
    assert book["key"] == DUNE_HASH
    assert book["title"].startswith("Dune")
    assert book["magnet"].startswith(
        "magnet:?xt=urn:btih:" + DUNE_HASH + "&dn=")
    # the live tracker block: bt.okmp3.ru announce rode in scheme-less
    # and rides the magnet percent-encoded (quote() of the full URL)
    assert "http%3A%2F%2Fbt.okmp3.ru%3A2710%2Fannounce" in book["magnet"]
    assert book["magnet"].count("&tr=") >= 8
    assert book["format"].startswith("M4B")
    assert book["cover_url"].startswith("https://")   # amazon media cover


def test_tracker_normalization():
    urls = _tracker_urls(
        'x bt.okmp3.ru:2710/announce y udp://tracker.dler.org:6969/announce'
        ' z http://tracker.opentrackr.org:1337/announce')
    assert urls == [
        "http://bt.okmp3.ru:2710/announce",
        "udp://tracker.dler.org:6969/announce",
        "http://tracker.opentrackr.org:1337/announce"]


def test_login_wall_detection():
    assert looks_like_login_wall(
        "<html>please Log In / <a href='wp-login.php'>")
    assert not looks_like_login_wall(DETAIL_HTML)


# ------------------------------------------------------------- client

def test_client_search_with_domain_fallback():
    """Pin domain fails (500) -> mirror 2 serves the fixture -> the winner
    is remembered as the session's working domain."""
    sess = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(500, ""),
        "audiobookbay.se": FakeResponse(200, SEARCH_HTML,
                                        "https://audiobookbay.se/?s=dune"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    books = abb.search("dune")
    assert books and "Dune" in books[0]["title"]
    assert abb.working_domain() == "https://audiobookbay.se"


def test_client_all_mirrors_down():
    abb = AudioBookBay(FakeSession(), domain="https://audiobookbay.lu")
    try:
        abb.search("dune")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "unreachable" in str(exc)


def test_client_cloudflare():
    cf = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(
            403, "<html>Just a moment... cf-chl-toolbar"),
    })
    abb = AudioBookBay(cf)
    try:
        abb.search("dune")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "cloudflare" in str(exc)


def test_client_search_lowercases_the_query():
    """ABB 301s a query whose first character is uppercase to its
    homepage — the exact cause of 'same nine posts for every query'."""
    sess = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(
            200, SEARCH_HTML, "https://audiobookbay.lu/?s=grinch"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    assert abb.search("Grinch")
    assert sess.calls[0][1].endswith("?s=grinch")

    sess.calls.clear()
    assert abb.search("Old Yeller")
    assert sess.calls[0][1].endswith("?s=old%20yeller")


def test_client_search_zero_hits_returns_empty():
    """A genuine zero-hit search is [] — not the sidebar and not an
    error. The header's 'Login' link must not read as a login wall."""
    sess = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(
            200, NO_RESULTS_HTML, "https://audiobookbay.lu/?s=grinch"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    assert abb.search("grinch") == []


def test_client_search_login_wall_raises():
    sess = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(
            200, LOGIN_WALL_HTML, "https://audiobookbay.lu/?s=grinch"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    try:
        abb.search("grinch")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "login" in str(exc).lower()


def test_client_search_challenge_with_200_raises():
    """Cloudflare has served its interstitial with a 200 — the status
    code alone missed it."""
    sess = FakeSession(get_routes={
        "audiobookbay.lu": FakeResponse(
            200, "<html><title>Just a moment...</title><body>cf-chl</body></html>",
            "https://audiobookbay.lu/?s=grinch"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    try:
        abb.search("grinch")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "cloudflare" in str(exc)


def test_client_search_homepage_redirect_raises():
    """allow_redirects=True used to turn a lost query into an empty
    search that still looked successful."""
    for final in ("https://audiobookbay.lu/", "https://audiobookbay.lu/?s="):
        sess = FakeSession(get_routes={
            "audiobookbay.lu": FakeResponse(
                200, "<html><body>home</body></html>", final),
        })
        abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
        try:
            abb.search("old yeller")
            raise AssertionError("expected AbbError for %s" % final)
        except AbbError as exc:
            assert "homepage" in str(exc)


def test_client_retries_a_transient_500_walk():
    """One full failed mirror walk (ABB's backend 500s now and then)
    must not surface as 'unreachable' — the second walk gets results."""
    old = abb_mod._RETRY_SLEEP
    abb_mod._RETRY_SLEEP = 0
    try:
        sess = FlakySession(
            failures=len(abb_mod.DOMAINS),
            ok=FakeResponse(200, SEARCH_HTML,
                            "https://audiobookbay.lu/?s=dune"))
        abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
        books = abb.search("dune")
        assert books and "Dune" in books[0]["title"]
        assert len(sess.calls) == len(abb_mod.DOMAINS) + 1
    finally:
        abb_mod._RETRY_SLEEP = old


class BoomSession:
    """Every mirror times out — a dead site/network."""

    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        raise TimeoutError("no answer")


def test_client_does_not_retry_a_dead_network():
    """Timeouts are a whole-walk failure, not the flaky-5xx case: stop
    after two mirrors and stay quiet for the cooldown, instead of a
    five-mirror double walk on every click."""
    sess = BoomSession()
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    try:
        abb.search("dune")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "unreachable" in str(exc)
    assert len(sess.calls) == abb_mod._COOLDOWN_AFTER_TIMEOUTS
    assert abb._blocked_until > 0
    # a second lookup fails immediately, without touching the network
    calls = len(sess.calls)
    try:
        abb.search("dune")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "cooling down" in str(exc)
    assert len(sess.calls) == calls


def test_client_has_a_request_budget():
    """A burst must stop before it becomes an IP ban."""
    sess = FakeSession(get_routes={
        "audiobookbay": FakeResponse(
            200, SEARCH_HTML, "https://audiobookbay.lu/?s=dune")})
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    abb._recent = [time.time()] * abb_mod._MAX_REQUESTS_PER_WINDOW
    try:
        abb.search("dune")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "too many" in str(exc)
    assert sess.calls == []          # nothing left the machine
    assert abb._blocked_until > time.time()


def test_client_does_not_retry_a_404():
    sess = FakeSession(get_routes={
        "audiobookbay": FakeResponse(404, "<html>Not Found</html>"),
    })
    abb = AudioBookBay(sess, domain="https://audiobookbay.lu")
    try:
        abb.detail("https://audiobookbay.lu/abss/nope/")
        raise AssertionError("expected AbbError")
    except AbbError as exc:
        assert "unreachable" in str(exc)
    assert len([c for c in sess.calls if c[0] == "GET"]) == len(abb_mod.DOMAINS)


def test_client_login_success_and_form_fields():
    """Login posts log/pwd to wp-login.php; the logged-in cookie is what
    counts (never the response body)."""
    sess = FakeSession(post_routes={
        "wp-login.php": FakeResponse(200, "", "https://audiobookbay.lu/"),
    })
    sess.cookies = [FakeCookie("wordpress_logged_in_xyz")]
    abb = AudioBookBay(sess)
    assert abb.login("user", "secret") is True
    posted = [c for c in sess.calls if c[0] == "POST"][0]
    assert posted[2]["log"] == "user"
    assert posted[2]["pwd"] == "secret"


def test_client_login_rejected():
    sess = FakeSession(post_routes={
        "wp-login.php": FakeResponse(200, "log in again"),
    })
    sess.cookies = []
    abb = AudioBookBay(sess)
    assert abb.login("user", "wrong") is False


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
