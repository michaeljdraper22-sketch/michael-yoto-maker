"""Offline suite for Spotify catalogue search and its settings/config wiring.

No real Spotify account or network call is used.

Run:  python tests\\test_spotify.py
"""

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from service import config, sources, spotify


class FakeResponse:
    def __init__(self, status=200, data=None):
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
            self.old[name] = getattr(spotify, name)
            setattr(spotify, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self.old.items():
            setattr(spotify, name, value)
        return False


def _settings(**extra):
    value = {
        "clientId": "test-client-id",
        "clientSecret": "TOP-SECRET-SPOTIFY",
        "market": "US",
        "enabled": True,
    }
    value.update(extra)
    return value


def _reset_token():
    spotify._TOKEN = ""
    spotify._TOKEN_EXPIRES = 0.0
    spotify._TOKEN_FINGERPRINT = ""


def _audiobook(ident="a1", title="Miss Nelson Is Missing!",
               authors=("Harry Allard",)):
    return {
        "id": ident,
        "name": title,
        "authors": [{"name": name} for name in authors],
        "narrators": [{"name": "Cindy Haynes"}],
        "publisher": "Houghton Mifflin",
        "images": [
            {"url": "https://i.scdn.co/image/large.jpg"},
            {"url": "https://i.scdn.co/image/small.jpg"},
        ],
        "external_urls": {
            "spotify": "https://open.spotify.com/audiobook/" + ident
        },
        "description": "<p>A <b>very</b> silly story.</p>",
    }


def _payload(**groups):
    return {kind + "s": {"items": items} for kind, items in groups.items()}


def test_public_spotify_search_link_needs_no_credentials():
    assert spotify.search_url("Harry Allard") == \
        "https://open.spotify.com/search/Harry%20Allard"
    assert spotify.search_url("  The   Stupids  ") == \
        "https://open.spotify.com/search/The%20Stupids"

    def no_network(*args, **kwargs):
        raise AssertionError("unconfigured Spotify must not make a request")

    _reset_token()
    with Patcher(_settings=lambda: {},
                 _token_request=no_network,
                 _catalog_request=no_network):
        state = spotify.search("Harry Allard")
    assert state["configured"] is False
    assert state["available"] is False and state["items"] == []
    assert state["searchUrl"].endswith("/Harry%20Allard")


def test_audiobook_and_episode_are_normalised_for_result_cards():
    row = spotify._normalise("audiobook", _audiobook())
    assert row["id"] == "spotify:audiobook:a1"
    assert row["source"] == "spotify"
    assert row["sourceId"] == "audiobook:a1"
    assert row["title"] == "Miss Nelson Is Missing!"
    assert row["author"] == "Harry Allard"
    assert row["creators"] == ["Harry Allard"]
    assert row["narrator"] == "Cindy Haynes"
    assert row["publisher"] == "Houghton Mifflin"
    assert row["mediaType"] == "Audiobook"
    assert row["cover"] == "https://i.scdn.co/image/small.jpg"
    assert row["description"] == "A very silly story."
    assert row["deepLink"] == "https://open.spotify.com/audiobook/a1"
    assert row["downloadable"] is False and row["streamingOnly"] is True

    episode = spotify._normalise("episode", {
        "id": "e1",
        "name": "The Stupids Step Out",
        "description": "<b>Read aloud</b>",
        "duration_ms": 125000,
        "release_date": "2024-05-01",
        "images": [],
        "show": {
            "name": "Read Alongs",
            "publisher": "Kids Radio",
            "images": [{"url": "https://i.scdn.co/image/show.jpg"}],
        },
        "external_urls": {"spotify": "https://open.spotify.com/episode/e1"},
    })
    assert episode["author"] == "Read Alongs"
    assert episode["publisher"] == "Kids Radio"
    assert episode["duration"] == 125
    assert episode["year"] == "2024"
    assert episode["cover"] == "https://i.scdn.co/image/show.jpg"
    assert episode["mediaType"] == "Podcast episode"


def test_non_spotify_external_urls_fall_back_to_a_safe_spotify_link():
    item = _audiobook("a2")
    item["external_urls"] = {"spotify": "javascript:alert(1)"}
    row = spotify._normalise("audiobook", item)
    assert row["deepLink"] == "https://open.spotify.com/audiobook/a2"


def test_client_credentials_token_is_cached_and_request_has_expected_params():
    token_calls = []
    catalog_calls = []

    def fake_token(client_id, client_secret):
        token_calls.append((client_id, client_secret))
        return FakeResponse(200, {"access_token": "tok-1", "expires_in": 3600})

    def fake_catalog(token, params):
        catalog_calls.append((token, dict(params)))
        return FakeResponse(200, _payload(audiobook=[_audiobook()]))

    _reset_token()
    with Patcher(_settings=lambda: _settings(),
                 _token_request=fake_token,
                 _catalog_request=fake_catalog):
        first = spotify.search("Harry Allard", limit=10)
        second = spotify.search("Harry Allard", limit=10)
    _reset_token()

    assert token_calls == [("test-client-id", "TOP-SECRET-SPOTIFY")]
    assert len(catalog_calls) == 2
    token, params = catalog_calls[0]
    assert token == "tok-1"
    assert params["q"] == "Harry Allard"
    assert params["market"] == "US"
    assert params["limit"] == "3"
    assert params["type"].split(",") == list(spotify.SEARCH_TYPES)
    assert len(first["items"]) == 1 and len(second["items"]) == 1
    assert first["configured"] is True and first["available"] is True
    assert first["items"][0]["score"] == 100.0


def test_author_only_filters_spotify_creators_and_uncredited_fuzzy_hits():
    payload = _payload(
        audiobook=[
            _audiobook("a1", "Miss Nelson Is Missing!", ("Harry Allard",)),
            _audiobook("a2", "Harry Potter", ("J. K. Rowling",)),
        ],
        album=[{
            "id": "al1", "name": "The Stupids Read Along",
            "artists": [{"name": "Harry Allard"}],
            "images": [], "external_urls": {},
        }],
        track=[{
            "id": "t1", "name": "Miss Nelson Song",
            "artists": [{"name": "Someone Else"}],
            "album": {"name": "Other", "images": []},
            "images": [], "external_urls": {},
        }],
        show=[
            {"id": "s1", "name": "Storytime with Harry Allard",
             "publisher": "Kids Radio", "images": [], "external_urls": {}},
            {"id": "s2", "name": "Bedtime Stories",
             "publisher": "Kids Radio", "images": [], "external_urls": {}},
        ],
        episode=[
            {"id": "e1", "name": "The Stupids Step Out",
             "show": {"name": "Read Alongs", "publisher": "Kids Radio"},
             "duration_ms": 60000, "images": [], "external_urls": {}},
            {"id": "e2", "name": "Harry Allard - The Stupids",
             "show": {"name": "Read Alongs", "publisher": "Kids Radio"},
             "duration_ms": 60000, "images": [], "external_urls": {}},
        ],
    )
    _reset_token()
    with Patcher(_settings=lambda: _settings(),
                 _token_request=lambda *a: FakeResponse(
                     200, {"access_token": "tok", "expires_in": 3600}),
                 _catalog_request=lambda token, params: FakeResponse(200, payload)):
        author_rows = spotify.search("Harry Allard", limit=20, field="author")
        auto_rows = spotify.search("Harry Allard", limit=20)
    _reset_token()

    titles = [row["title"] for row in author_rows["items"]]
    assert "Miss Nelson Is Missing!" in titles
    assert "The Stupids Read Along" in titles
    assert "Storytime with Harry Allard" in titles
    assert "Harry Allard - The Stupids" in titles
    assert "Harry Potter" not in titles
    assert "Miss Nelson Song" not in titles
    assert "Bedtime Stories" not in titles
    assert "The Stupids Step Out" not in titles
    assert author_rows["items"][0]["sourceId"] == "audiobook:a1"
    assert len(auto_rows["items"]) == 8


def test_expired_search_token_is_refreshed_once_after_401():
    tokens = iter(["tok-old", "tok-new"])
    token_calls = []
    catalog_tokens = []

    def fake_token(client_id, client_secret):
        token_calls.append((client_id, client_secret))
        return FakeResponse(200, {
            "access_token": next(tokens), "expires_in": 3600,
        })

    def fake_catalog(token, params):
        catalog_tokens.append(token)
        if len(catalog_tokens) == 1:
            return FakeResponse(401, {
                "error": {"status": 401, "message": "The access token expired"},
            })
        return FakeResponse(200, _payload(audiobook=[_audiobook()]))

    _reset_token()
    with Patcher(_settings=lambda: _settings(),
                 _token_request=fake_token,
                 _catalog_request=fake_catalog):
        result = spotify.search("Harry Allard", limit=8)
    _reset_token()

    assert catalog_tokens == ["tok-old", "tok-new"]
    assert len(token_calls) == 2
    assert result["available"] is True
    assert [row["sourceId"] for row in result["items"]] == ["audiobook:a1"]


def test_invalid_client_error_is_friendly_and_never_echoes_the_secret():
    def fake_token(client_id, client_secret):
        return FakeResponse(400, {
            "error": "invalid_client",
            "error_description": "Invalid client secret " + client_secret,
        })

    _reset_token()
    with Patcher(_settings=lambda: _settings(),
                 _token_request=fake_token):
        try:
            spotify.search("Harry Allard")
        except spotify.SpotifyError as exc:
            message = str(exc)
        else:
            raise AssertionError("bad credentials should raise SpotifyError")
    _reset_token()
    assert "Client ID or Client Secret" in message
    assert "TOP-SECRET-SPOTIFY" not in message


def test_spotify_config_is_masked_and_settings_patch_is_whitelisted():
    old_path, old_cache, old_restrict = (
        config.CONFIG_PATH, config._cache, config._restrict)
    temp = tempfile.TemporaryDirectory()
    config.CONFIG_PATH = Path(temp.name) / "config.json"
    config._cache = None
    config._restrict = lambda path: None
    try:
        config.save({"spotify": {
            "clientId": "my-spotify-app",
            "clientSecret": "SUPER-SECRET-SPOTIFY",
            "market": "ca",
        }})
        view = config.public_view()
        assert view["spotify"]["configured"] is True
        assert view["spotify"]["clientId"] == "my-spotify-app"
        assert view["spotify"]["hasSecret"] is True
        assert "SUPER-SECRET-SPOTIFY" not in repr(view)
        assert config.get("spotify", "clientSecret") == "SUPER-SECRET-SPOTIFY"
        from service import diagnostics
        assert "SUPER-SECRET-SPOTIFY" in diagnostics._known_config_secrets()

        import server
        patch = server._config_patch({"spotify": {
            "clientId": "new-id",
            "clientSecret": "new-secret",
            "market": "gb",
        }})
        assert patch["spotify"] == {
            "clientId": "new-id", "clientSecret": "new-secret", "market": "gb",
        }
    finally:
        config.CONFIG_PATH, config._cache, config._restrict = (
            old_path, old_cache, old_restrict)
        temp.cleanup()


def test_sources_search_returns_spotify_items_and_labels_its_errors():
    state = {
        "configured": True, "available": True,
        "items": [{
            "id": "spotify:audiobook:a1", "source": "spotify",
            "sourceId": "audiobook:a1", "title": "Miss Nelson Is Missing!",
            "author": "Harry Allard", "creators": ["Harry Allard"],
            "mediaType": "Audiobook", "downloadable": False,
            "deepLink": "https://open.spotify.com/audiobook/a1",
        }],
        "total": 1, "searchUrl": "https://open.spotify.com/search/Harry%20Allard",
        "error": "",
    }
    old = sources.spotify_client.search
    old_login = sources.spotify_client.login_status
    sources.spotify_client.search = lambda query, limit=24, field="auto": state
    # Offline test: never let a real browser-profile sign-in pick the
    # headless web-search fallback instead of this fake API search.
    sources.spotify_client.login_status = lambda: {
        "signedIn": False, "configured": False}
    try:
        result = sources.search(
            "Harry Allard", sources=("spotify",), limit=8, enrich=False,
            field="author")
    finally:
        sources.spotify_client.search = old
        sources.spotify_client.login_status = old_login
    assert result["errors"] == []
    assert result["spotify"]["configured"] is True
    assert result["spotify"]["items"][0]["sourceId"] == "audiobook:a1"
    assert result["spotify"]["items"][0]["score"] == 100.0

    def fail_search(query, limit=24, field="auto"):
        raise spotify.SpotifyError("Spotify rejected the Client ID or Client Secret.")

    sources.spotify_client.search = fail_search
    old_settings = spotify._settings
    spotify._settings = lambda: _settings()
    try:
        failed = sources.search(
            "Harry Allard", sources=("spotify",), limit=8, enrich=False)
    finally:
        sources.spotify_client.search = old
        spotify._settings = old_settings
    assert failed["spotify"]["items"] == []
    assert failed["spotify"]["configured"] is True
    assert failed["errors"] == [
        "Spotify: Spotify rejected the Client ID or Client Secret"
    ]


def test_spotify_item_links_parse_and_resolve_to_result_rows():
    assert spotify.looks_like_link(
        "https://open.spotify.com/audiobook/abc123?si=x")
    assert spotify.looks_like_link("https://open.spotify.com/album/xyz?si=1")
    assert spotify.looks_like_link(
        "https://open.spotify.com/intl-gb/embed/track/abc123")
    assert spotify.looks_like_link(
        "https://play.spotify.com/album/abc123")
    assert spotify.looks_like_link("spotify:episode:4iW7PQeJWV57XeN7miyJpS")
    assert spotify.looks_like_link("https://spotify.link/abc")
    assert not spotify.looks_like_link("https://example.com/album/abc")
    assert not spotify.looks_like_link("plain search")

    specs = spotify._link_specs(
        "https://open.spotify.com/audiobook/abc123 "
        "spotify:track:xyz789")
    assert [(spec.get("kind"), spec.get("id")) for spec in specs] == [
        ("audiobook", "abc123"), ("track", "xyz789")]

    class FakeOembed:
        status_code = 200

        def json(self):
            return {"title": "A Linked Book",
                    "thumbnail_url": "https://i.scdn.co/image/cover.jpg"}

    old_get = spotify.requests.get
    spotify.requests.get = lambda *args, **kwargs: FakeOembed()
    try:
        out = spotify.resolve_links(
            "https://open.spotify.com/audiobook/abc123", limit=4)
    finally:
        spotify.requests.get = old_get
    assert out["errors"] == []
    assert len(out["items"]) == 1
    row = out["items"][0]
    assert row["source"] == "spotify"
    assert row["sourceId"] == "audiobook:abc123"
    assert row["title"] == "A Linked Book"
    assert row["deepLink"] == "https://open.spotify.com/audiobook/abc123"
    assert row["resolvedFromLink"] is True


def test_sources_search_handles_pasted_spotify_link_directly():
    row = {
        "id": "spotify:track:xyz", "source": "spotify",
        "sourceId": "track:xyz", "title": "A Song",
        "deepLink": "https://open.spotify.com/track/xyz",
    }
    old_resolve = spotify.resolve_links
    old_login = spotify.login_status
    spotify.resolve_links = lambda text, limit=24: {
        "items": [row], "errors": []}
    spotify.login_status = lambda: {"signedIn": False, "configured": False}
    try:
        result = sources.search(
            "https://open.spotify.com/track/xyz", sources=("spotify",),
            limit=8, enrich=False)
    finally:
        spotify.resolve_links = old_resolve
        spotify.login_status = old_login
    assert result["directLink"] == "spotify"
    assert result["spotify"]["items"][0]["sourceId"] == "track:xyz"
    assert result["errors"] == []


def test_discover_ui_has_spotify_chip_settings_and_capture_actions():
    js = (ROOT / "js" / "library.js").read_text(encoding="utf-8")
    css = (ROOT / "css" / "styles.css").read_text(encoding="utf-8")
    assert 'data-filter="spotify"' in js
    assert "spotify: ['spotify']" in js
    assert "function resultCard" in js and "isSpotify" in js
    assert "Play in Spotify" in js
    assert "data-act=\"spotify-capture\"" in js
    assert "captureSpotify" in js
    assert "Spotify is not connected" in js
    assert "data-act=\"spotify-search\"" in js
    assert 'id="setSpotifyId"' in js and 'id="setSpotifySecret"' in js
    assert 'id="setSpotifyOpen"' in js and 'id="setSpotifyTag"' in js
    assert 'id="settingsSpotify"' in js
    assert "patch.spotify" in js
    assert ".tag.spotify" in css
    # Pasted links in the main search bar share the link-reader path.
    assert "classifyLinkText" in js and "resolveLinksText" in js
    assert "open.spotify.com" in js
    assert "Spotify — pasted link" in js
    # Queued Spotify captures are visible and removable from the result row.
    assert "function captureQueued" in js and "captureTracked" in js
    assert "Queued #${pos}" in js
    assert "captureQueued(cur)" in js
    assert "will start automatically when the current capture finishes" in js
    assert "hydrateSpotifyCaptures" in js


def test_spotify_capture_helpers_validate_items_and_build_chapters():
    from service import spotify_capture

    kind, ident, url = spotify_capture._parse_item(
        "track:4iW7PQeJWV57XeN7miyJpS",
        "https://open.spotify.com/track/4iW7PQeJWV57XeN7miyJpS")
    assert (kind, ident) == ("track", "4iW7PQeJWV57XeN7miyJpS")
    assert url == "https://open.spotify.com/track/4iW7PQeJWV57XeN7miyJpS"
    # A mismatched deep link falls back to the canonical item URL.
    assert spotify_capture._parse_item(
        "album:abc", "https://evil.example/album/abc")[2] ==         "https://open.spotify.com/album/abc"
    try:
        spotify_capture._parse_item("not-an-item")
    except spotify_capture.SpotifyCaptureError:
        pass
    else:
        raise AssertionError("invalid Spotify item id should be refused")

    chapters = spotify_capture._build_chapters([
        {"title": "One", "duration": "3:21"},
        {"title": "Two", "duration": "1:02:03"},
    ])
    assert [c["title"] for c in chapters] == ["One", "Two"]
    assert chapters[0]["start"] == 0.0 and chapters[0]["duration"] == 201.0
    assert chapters[1]["start"] == 201.0 and chapters[1]["duration"] == 3723.0
    # Missing/bad durations make the chapter timeline unsafe -> empty list
    assert spotify_capture._build_chapters([
        {"title": "One", "duration": "3:21"},
        {"title": "Two", "duration": "bad"},
    ]) == []
    assert spotify_capture._clean_cover("https://i.scdn.co/image/abc") ==         "https://i.scdn.co/image/abc"
    assert spotify_capture._clean_cover("http://evil.example/x.jpg") == ""


def test_spotify_embed_tracklist_gives_full_exact_durations():
    from service import spotify_capture

    payload = {
        "props": {"pageProps": {"state": {"data": {"entity": {
            "trackList": [
                {"title": "One", "duration": 184626,
                 "uri": "spotify:track:a"},
                {"title": "Two", "duration": 82240,
                 "uri": "spotify:track:b"},
            ]
        }}}}}
    }

    class FakeResponse:
        status_code = 200
        text = ('<script id="__NEXT_DATA__" type="application/json">'
                + json.dumps(payload) + '</script>')

    old_get = spotify_capture.requests.get
    spotify_capture.requests.get = lambda *args, **kwargs: FakeResponse()
    try:
        chapters = spotify_capture._embed_chapters("album", "abc")
    finally:
        spotify_capture.requests.get = old_get
    assert [c["title"] for c in chapters] == ["One", "Two"]
    assert chapters[0]["start"] == 0.0
    assert chapters[0]["duration"] == 184.626
    assert chapters[1]["start"] == 184.626
    assert chapters[1]["duration"] == 82.24

    source = (ROOT / "service" / "spotify_capture.py").read_text(encoding="utf-8")
    assert "_embed_chapters(item_kind, item_ident)" in source
    assert "scrollIntoView" in spotify_capture._TRACKS_JS
    assert "cap.syncRecorder" in spotify_capture._SETUP_JS
    assert "rec.pause()" in spotify_capture._SETUP_JS
    assert "activeMs" in spotify_capture._SETUP_JS
    assert "pause_ticks >= 45" in source
    # Albums start from the first track-row button, never a resumed track 3.
    assert "first track row's Play button" in spotify_capture._START_PLAY_JS
    assert "start_js = (_CLICK_PLAY_JS" in source
    assert "else _START_PLAY_JS)" in source


def test_spotify_capture_tracks_spotifys_detached_media_element():
    # Spotify builds its <video> with createElement and never appends it to
    # the DOM. The capture scripts must install the tracking hook before
    # navigation and read the tracked elements instead of querying the DOM.
    from service import spotify_capture

    hook = spotify_capture._MEDIA_HOOK_JS
    assert "createElement" in hook and "createElementNS" in hook
    assert "HTMLMediaElement.prototype.play" in hook
    assert "__mymSpotifyMediaList" in hook
    for snippet in (
            spotify_capture._MEDIA_JS,
            spotify_capture._REWIND_JS,
            spotify_capture._PLAY_MEDIA_JS):
        assert "__mymSpotifyMediaList" in snippet
    assert "cap.all" in spotify_capture._SETUP_JS
    assert "__mymSpotifyMediaList" in spotify_capture._SETUP_JS
    assert "ctx.resume" in spotify_capture._SETUP_JS
    assert spotify_capture._MAX_CAPTURE_BPS == 256000

    source = (ROOT / "service" / "spotify_capture.py").read_text(encoding="utf-8")
    worker = source[source.index("def _capture_worker"):]
    assert ("Page.addScriptToEvaluateOnNewDocument"
            in worker)
    assert (worker.index("Page.addScriptToEvaluateOnNewDocument")
            < worker.index("Page.navigate"))
    # An interrupted/stopped capture must use the actual recorded duration,
    # not the full Spotify run-time list (which created empty chapters and
    # failed ffmpeg).
    assert "duration_hint=captured_seconds" in worker
    assert "total_duration if completed" not in worker
    # Spotify autoplay keeps going after an album's last track: stop at the
    # item's own listed duration and trim the tail via chapters.
    assert "elapsed >= expected_total + 8.0" in worker
    assert 'item_kind not in ("track", "episode")' in worker


def test_spotify_queues_captures_and_removes_a_queued_item():
    from service import hoopla, spotify_capture

    old_captures = dict(spotify_capture._CAPTURES)
    old_events = dict(spotify_capture._STOP_EVENTS)
    old_queue = list(spotify_capture._QUEUE)
    old_browsers = hoopla._browser_candidates
    old_worker = spotify_capture._capture_worker
    order = []
    release = threading.Event()

    def fake_worker(sid, opts, stop_event):
        order.append(sid)
        if len(order) == 1:
            release.wait(3)
        else:
            time.sleep(0.05)
        with spotify_capture._STATE_LOCK:
            state = spotify_capture._CAPTURES.get(sid)
            if state:
                state.update({
                    "status": "done", "stage": "Added to Downloads",
                    "finishedAt": time.time(),
                })

    try:
        spotify_capture._CAPTURES.clear()
        spotify_capture._STOP_EVENTS.clear()
        spotify_capture._QUEUE.clear()
        hoopla._browser_candidates = lambda: ["edge"]
        spotify_capture._capture_worker = fake_worker
        first = spotify_capture.start_capture(
            "track:one", title="One",
            deep_link="https://open.spotify.com/track/one")
        assert first["status"] == "starting"
        deadline = time.time() + 3
        while not order and time.time() < deadline:
            time.sleep(0.01)
        assert order == ["track:one"]

        second = spotify_capture.start_capture(
            "track:two", title="Two",
            deep_link="https://open.spotify.com/track/two")
        third = spotify_capture.start_capture(
            "track:three", title="Three",
            deep_link="https://open.spotify.com/track/three")
        assert second["status"] == "queued" and second["queuePosition"] == 1
        assert third["status"] == "queued" and third["queuePosition"] == 2
        # Clicking a queued item again just returns the same queue slot.
        again = spotify_capture.start_capture(
            "track:two", title="Two",
            deep_link="https://open.spotify.com/track/two")
        assert again["status"] == "queued" and again["queuePosition"] == 1
        assert len(spotify_capture._QUEUE) == 2

        removed = spotify_capture.stop_capture("track:two")
        assert removed["status"] == "cancelled"
        remaining = spotify_capture.capture_state("track:three")
        assert remaining["status"] == "queued"
        assert remaining["queuePosition"] == 1
        assert len(spotify_capture._QUEUE) == 1

        release.set()
        deadline = time.time() + 4
        while len(order) < 2 and time.time() < deadline:
            time.sleep(0.02)
        assert order == ["track:one", "track:three"]
        deadline = time.time() + 4
        while time.time() < deadline:
            if spotify_capture.capture_state("track:three").get("status") == "done":
                break
            time.sleep(0.02)
        assert spotify_capture.capture_state("track:three")["status"] == "done"
        assert spotify_capture._QUEUE == []
    finally:
        release.set()
        spotify_capture._capture_worker = old_worker
        hoopla._browser_candidates = old_browsers
        spotify_capture._CAPTURES.clear()
        spotify_capture._CAPTURES.update(old_captures)
        spotify_capture._STOP_EVENTS.clear()
        spotify_capture._STOP_EVENTS.update(old_events)
        spotify_capture._QUEUE[:] = old_queue


def test_spotify_web_result_normalisation_and_clock_parsing():
    assert spotify._parse_clock("3:21") == 201.0
    assert spotify._parse_clock("1:02:03") == 3723.0
    row = spotify._normalise_web_card({
        "kind": "audiobook", "id": "abc123", "title": "A <b>Book</b>",
        "author": "A Writer", "duration": "12:00",
        "cover": "https://i.scdn.co/image/x",
    })
    assert row["source"] == "spotify"
    assert row["sourceId"] == "audiobook:abc123"
    assert row["spotifyType"] == "audiobook"
    assert row["title"] == "A Book" and row["author"] == "A Writer"
    assert row["duration"] == 720
    assert row["deepLink"] == "https://open.spotify.com/audiobook/abc123"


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
