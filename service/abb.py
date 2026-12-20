"""AudioBookBay client — search + post detail + magnet assembly.

Ported from an earlier audiobook project (`src/abb.py`); the parsers are unchanged
and stay driven by the live fixtures captured from audiobookbay.lu.

AudioBookBay is a WordPress site whose post pages publish everything
the pipeline needs in plain HTML: the torrent's 40-hex info hash and
the tracker list. The magnet is assembled LOCALLY
(magnet:?xt=urn:btih:…&tr=…) — the site's own download buttons are
ad-proxied and deliberately never touched.

Parsing is regex-over-HTML (the app's scraping idiom for sites without
an API): ABB's theme changes classes once in a while, but the labeled
fields ("Format:", "Bitrate:", "File Size:", "Info Hash") and the
announce-URL shape have been stable for years. Every field is
optional-tolerant — a parse that misses one field still returns the
book.

Domain drift: ABB migrates TLDs (.se -> .io -> .lu …). DOMAINS lists the
known mirrors in preference order; _fetch walks them (the configured
working domain first) and reports which one answered so the caller can
pin it in settings.

Login: members-only posts need the WordPress cookie jar. POST
/wp-login.php with the stored credentials; a stale session is detected
when a page unexpectedly renders the login form and re-logged
transparently. Credentials are user secrets — never logged.
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qs, quote, urljoin, urlsplit

log = logging.getLogger(__name__)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0 Safari/537.36 MichaelYotoMaker/0.1")
_TIMEOUT = 25
_RETRY_SLEEP = 2.0
# When every mirror connect-times out, the site (or this IP) is refusing
# us. Walking all five mirrors on every click — and retrying them — only
# digs the hole deeper, so the client goes quiet for a few minutes.
_COOLDOWN_SECONDS = 300
_COOLDOWN_AFTER_TIMEOUTS = 2
# A hard ceiling on how often one process may touch the site. ABB rate
# limits aggressively; a burst of lookups (a fast typist, a retry loop)
# must not turn into an IP block.
_REQUEST_WINDOW = 60.0
_MAX_REQUESTS_PER_WINDOW = 30

DOMAINS = (
    "https://audiobookbay.lu",
    "https://audiobookbay.se",
    "https://audiobookbay.fi",
    "https://audiobookbay.net",
    "https://audiobookbay.io",
)


class AbbError(Exception):
    """Site unreachable on every mirror, or a Cloudflare challenge got
    in the way (message says which; never contains credentials)."""


# ------------------------------------------------------------ parsing

_HASH_RE = re.compile(r"\b([0-9a-fA-F]{40})\b")
# Tracker rows list announce URLs with OR without a scheme (live seen:
# "bt.okmp3.ru:2710/announce" bare, "udp://tracker.dler.org:6969/announce"
# full) — match both; scheme-less ones get http:// prefixed on harvest.
_TRACKER_RE = re.compile(
    r"((?:(?:https?|udp)://)?[a-z0-9][a-z0-9.-]*\.[a-z]{2,}"
    r"(?::\d{2,5})?/announce[^\s\"'<>)\]]*)",
    re.IGNORECASE)


def _tracker_urls(html: str):
    """Unique announce URLs from a post page, scheme-normalized."""
    out = []
    for m in _TRACKER_RE.finditer(html or ""):
        url = m.group(1)
        if not re.match(r"^(https?|udp)://", url, re.IGNORECASE):
            url = "http://" + url
        if url not in out:
            out.append(url)
    return out


def _field(html: str, label: str):
    """'Format: M4B' -> 'M4B' — labeled fields in postInfo blocks. The
    value runs to the tag end/newline; tags inside are stripped."""
    m = re.search(label + r"\s*:?\s*</?[^>]*>?([^<\n]{0,80})",
                  html, re.IGNORECASE)
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(1)).strip(" :\u2013-")


def _size_field(html: str) -> str:
    """'File Size: <span>4.39</span> GBs' -> '4.39 GBs'.

    The unit lives AFTER the closing span, so the generic _field reader
    stops at '<' and drops it. Strip tags in a small window instead and
    keep the number plus its unit token.
    """
    m = re.search(r"File Size\s*:?\s*(.{0,160})", html,
                  re.IGNORECASE | re.DOTALL)
    if not m:
        return ""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()
    m2 = re.match(r"([\d.,]+\s*(?:[KMGT]i?Bs?|bytes?|MB|GB|KB)?)",
                  text, re.IGNORECASE)
    value = m2.group(1).strip() if m2 else text[:40]
    return value.strip(" :\u2013-")


def _strip_tags(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _decode_entities(text: str) -> str:
    # the few entities ABB titles actually carry
    for ent, ch in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                    ("&quot;", '"'), ("&#8211;", "\u2013"),
                    ("&#8217;", "\u2019"), ("&#8230;", "…")):
        text = text.replace(ent, ch)
    return text


# WordPress' no-hits line ("Sorry, but nothing matched your search
# terms."), the live "Not Found / Please try again with another query"
# heading, plus the theme's usual variants.
_NO_RESULTS_RE = re.compile(
    r"nothing matched your search|no results (?:were )?found|"
    r"sorry, but nothing|nothing found|no posts? found|"
    r"please try again with another query|>\s*not found\s*</h[12]>",
    re.IGNORECASE)


def _content_region(html: str) -> str:
    """The results area of a search page ('', when the theme wrapper is
    absent). Sidebar widgets also use class="post", so the split below
    must never see them: a zero-hit search used to return the "latest
    posts" furniture as if it were results."""
    start = re.search(r'<div[^>]+id=["\']content["\']', html or "",
                      re.IGNORECASE)
    if not start:
        return ""
    tail = (html or "")[start.start():]
    end = re.search(
        r'<div[^>]+id=["\'](?:lsidebar|rsidebar|footer)["\']',
        tail, re.IGNORECASE)
    return tail[:end.start()] if end else tail


def parse_search(html: str, base_url: str):
    """Result dicts from a search page. Scoped to the content column
    (never the sidebars), split on the theme's 'post' div; each block
    must carry an /abss/ link to count. A page that says nothing matched
    returns [] — not whatever the theme rendered around it."""
    html = html or ""
    scoped = _content_region(html)
    if scoped:
        html = scoped
    if _NO_RESULTS_RE.search(html):
        return []
    books, seen = [], set()
    for block in re.split(
            r'class=["\']post(?:["\']|\s[^"\']*["\'])', html)[1:]:
        link = re.search(
            r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            block, re.IGNORECASE | re.DOTALL)
        if not link:
            continue
        url = urljoin(base_url, _decode_entities(link.group(1)))
        if "/abss/" not in url or url in seen:
            continue
        seen.add(url)
        title = _strip_tags(_decode_entities(link.group(2)))
        books.append({
            "key": "",                  # info hash only on the detail page
            "title": title,
            "url": url,
            "format": _field(block, "Format"),
            "bitrate": _field(block, "Bitrate"),
            "size": _size_field(block),
            "posted": _field(block, "Posted"),
            "source": "abb",
        })
    return books


def parse_detail(html: str, url: str):
    """Fill a book dict from a post page: info hash, trackers -> magnet,
    cover, format metadata. Missing fields stay empty — the book is
    still returned (a magnet without trackers still resolves on debrid:
    the providers seed from DHT/their own peers)."""
    title = ""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html,
                  re.IGNORECASE | re.DOTALL)
    if m:
        title = _strip_tags(_decode_entities(m.group(1)))
    hash_ = ""
    m = _HASH_RE.search(html)
    if m:
        hash_ = m.group(1).lower()
    trackers = _tracker_urls(html)
    cover = ""
    # live shape: <img src="https://m.media-amazon.com/…jpg" … itemprop="image">
    m = re.search(r'<img[^>]+itemprop="image"[^>]*>', html,
                  re.IGNORECASE)
    if m:
        src = re.search(r'src="([^"]+)"', m.group(0), re.IGNORECASE)
        if src:
            cover = urljoin(url, src.group(1))
    if not cover:
        # fallback: first big remote image that isn't a site chrome icon
        # (live seen: /images/search.gif, /images/tlt.gif are chrome)
        for tag in re.finditer(r'<img[^>]+src="([^"]+)"[^>]*>',
                               html, re.IGNORECASE):
            src = urljoin(url, tag.group(1))
            if src.startswith("http") and "/images/" not in src:
                cover = src
                break
    magnet = ""
    if hash_:
        magnet = "magnet:?xt=urn:btih:" + hash_
        if title:
            magnet += "&dn=" + quote(title[:120])
        for tr in trackers:
            magnet += "&tr=" + quote(tr, safe="")
    return {
        "key": hash_,
        "title": title,
        "url": url,
        "cover": cover,
        "cover_url": cover,
        "magnet": magnet,
        "format": _field(html, "Format"),
        "size": _size_field(html),
        "bitrate": _field(html, "Bitrate"),
        "posted": _field(html, "Posted"),
        "source": "abb",
    }


_LOGIN_FORM_RE = re.compile(
    r'type=["\']password["\']|name=["\']pwd["\']|'
    r'action=["\'][^"\']*wp-login\.php', re.IGNORECASE)


def looks_like_login_wall(html: str) -> bool:
    """True when a page that should have content instead renders the
    WordPress login form (a cookie that went stale, or a members-only
    post while logged out).

    A password field (or an explicit wp-login.php action/link) is the
    tell. The word "Login" in the header is NOT: every search page has
    one, including the legitimate zero-results page — treating that as a
    wall would turn "no hits" into a misleading login error."""
    page = (html or "")[:6000]
    low = page.lower()
    if not low.strip():
        return False
    if "/abss/" in low:
        return False        # real post links mean content, not a wall
    return bool(_LOGIN_FORM_RE.search(page) or "wp-login.php" in low
                or "please log in" in low)


# ------------------------------------------------------------ client

class AudioBookBay:
    def __init__(self, session=None, domain: str = ""):
        if session is None:
            import requests
            session = requests.Session()
        self.session = session
        self.domain = domain.rstrip("/") if domain else ""
        self.logged_in_user = ""
        self.last_url = ""
        self._blocked_until = 0.0
        self._recent: list[float] = []

    # -- fetching ---------------------------------------------------------

    def _domains(self):
        order = [self.domain] if self.domain else []
        for d in DOMAINS:
            if d not in order:
                order.append(d)
        return order

    def _note_request(self) -> None:
        """Count one outgoing request; over budget, pause like a rate
        limit. This is the guard that stops a burst from becoming a ban."""
        now = time.time()
        self._recent = [t for t in self._recent
                        if now - t < _REQUEST_WINDOW]
        if len(self._recent) >= _MAX_REQUESTS_PER_WINDOW:
            self._blocked_until = now + _COOLDOWN_SECONDS
            raise AbbError(
                "too many audiobookbay lookups in a minute — pausing for "
                "%d s" % _COOLDOWN_SECONDS)
        self._recent.append(now)

    def _fetch(self, path: str) -> str:
        """GET path against the pinned domain, walking mirrors on
        failure. Returns HTML; raises AbbError when nothing answered or
        Cloudflare challenged.

        The challenge can arrive with ANY status — Cloudflare has served
        its interstitial as a 200 — so the markers are checked before the
        status code. ``last_url`` keeps the URL that finally answered so
        callers can spot a redirect that dropped the search query.

        ABB's backend intermittently answers a perfectly good request with
        a bare 500 (live-verified: identical consecutive requests got 500
        then 200). One retry of the whole mirror walk keeps that from
        surfacing as "all mirrors unreachable" or as the zero-hit page the
        next mirror happens to serve.
        """
        last = ""
        self.last_url = ""
        if time.time() < self._blocked_until:
            raise AbbError(
                "audiobookbay is not responding — cooling down for another "
                "%d s" % max(1, int(self._blocked_until - time.time())))
        for attempt in (0, 1):
            transient = False
            timeouts = 0
            for base in self._domains():
                url = urljoin(base + "/", path.lstrip("/"))
                self._note_request()
                try:
                    resp = self.session.get(
                        url, headers={"User-Agent": USER_AGENT},
                        timeout=_TIMEOUT, allow_redirects=True)
                except Exception as exc:  # noqa: BLE001
                    last = "%s: %s" % (base, exc.__class__.__name__)
                    # A dead connection usually means the site/network is
                    # down for the whole walk; retrying every mirror would
                    # only double a 2-minute wait. 5xx is the flaky case
                    # worth a second pass.
                    timeouts += 1
                    if timeouts >= _COOLDOWN_AFTER_TIMEOUTS:
                        # All mirrors share one backend: stop walking and
                        # stay quiet instead of hammering a blocked site.
                        break
                    continue
                head = (resp.text or "")[:4000].lower()
                if ("just a moment..." in head or "cf-chl" in head
                        or "checking your browser before accessing" in head):
                    raise AbbError("cloudflare challenge at %s" % base)
                if resp.status_code == 429:
                    self._blocked_until = time.time() + _COOLDOWN_SECONDS
                    raise AbbError(
                        "audiobookbay is rate-limiting this IP — pausing for "
                        "%d s" % _COOLDOWN_SECONDS)
                if resp.status_code >= 500:
                    last = "%s: HTTP %d" % (base, resp.status_code)
                    transient = True
                    continue
                if resp.status_code >= 400 or not resp.text.strip():
                    last = "%s: HTTP %d" % (base, resp.status_code)
                    continue
                # re-pin to the mirror that ACTUALLY answered — when the
                # configured one failed above, the working one wins for the
                # rest of the session (the caller may persist it in settings
                # via working_domain())
                self.domain = base
                self.last_url = str(getattr(resp, "url", "") or url)
                return resp.text
            if attempt == 0 and transient:
                log.info("abb: transient failure (%s); retrying mirrors", last)
                time.sleep(_RETRY_SLEEP)
                continue
            break
        if timeouts >= _COOLDOWN_AFTER_TIMEOUTS:
            self._blocked_until = time.time() + _COOLDOWN_SECONDS
            log.warning("abb: mirrors timed out; pausing lookups for %d s",
                        _COOLDOWN_SECONDS)
        raise AbbError("all mirrors unreachable (%s)" % last)

    def working_domain(self) -> str:
        return self.domain

    # -- public API -------------------------------------------------------

    def search(self, query: str, page: int = 1):
        """Books matching query (page 1 = newest relevance block). ABB
        search URL shape: /?s=<q> with /page/N/ pagination.

        The query is lowercased on purpose: ABB 301s any search whose
        first character is uppercase straight to the homepage
        (live-verified: "Grinch"/"Dune" -> 301, "grinch"/"hEllo" -> a
        results page). Its search is case-insensitive, so the results
        are the same — minus the homepage "latest posts" that used to
        come back as hits for every capitalized query.

        Raises AbbError when the site did not actually serve a results
        page (login wall, Cloudflare, homepage redirect, missing results
        column). Returning [] is reserved for a genuine zero-hit search.
        """
        path = "/?s=" + quote((query or "").strip().lower())
        if page > 1:
            path = "/page/%d%s" % (page, path)
        html = self._fetch(path)
        served = urlsplit(self.last_url or "")
        # A redirect to "/" or "/?s=" drops the query and serves the
        # theme's homepage (whose "latest posts" blocks look like results).
        if served.hostname and served.path in ("", "/") \
                and not parse_qs(served.query).get("s"):
            raise AbbError(
                "audiobookbay redirected the search to its homepage — "
                "its search is refusing queries right now; try again in "
                "a minute")
        if looks_like_login_wall(html):
            raise AbbError(
                "audiobookbay asks for a login before showing search "
                "results — check the AudioBookBay account in Settings")
        if not _content_region(html) and not _NO_RESULTS_RE.search(html):
            raise AbbError(
                "audiobookbay served a page without a results column — "
                "the site layout may have changed")
        books = parse_search(html, self.domain or DOMAINS[0])
        log.info("abb: search %r -> %d result(s)", query, len(books))
        return books

    def detail(self, url: str):
        """Full dict for a post URL (or a bare /abss/slug/ path)."""
        if not str(url).startswith("http"):
            url = urljoin((self.domain or DOMAINS[0]) + "/", url)
        html = self._fetch(url)
        if looks_like_login_wall(html):
            raise AbbError("login required for this post")
        return parse_detail(html, url)

    def login(self, username: str, password: str) -> bool:
        """WordPress login; True when the cookie jar now carries the
        logged-in cookie. Credentials never enter any log line."""
        for base in self._domains():
            try:
                # fetch the form first for cookies (wordpress_test_cookie)
                self.session.get(
                    base + "/wp-login.php",
                    headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT)
                resp = self.session.post(
                    base + "/wp-login.php",
                    data={"log": username or "", "pwd": password or "",
                          "rememberme": "forever",
                          "wp-submit": "Log In",
                          "redirect_to": base + "/",
                          "testcookie": "1"},
                    headers={"User-Agent": USER_AGENT,
                             "Referer": base + "/wp-login.php"},
                    timeout=_TIMEOUT, allow_redirects=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("abb: login attempt at %s failed: %s",
                            base, exc.__class__.__name__)
                continue
            ok = any("wordpress_logged_in" in str(c.name).lower()
                     for c in self.session.cookies)
            if ok:
                self.domain = base
                self.logged_in_user = username or ""
                log.info("abb: logged in at %s", base)
                return True
            log.info("abb: login rejected at %s", base)
            return False        # the site answered: wrong credentials
        raise AbbError("all mirrors unreachable during login")
