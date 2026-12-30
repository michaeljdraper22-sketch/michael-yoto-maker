"""Spotify capture: play an item in a muted headless browser and record it.

Spotify's web player streams DRM-protected audio and never exposes a plain
file URL. Like Hoopla capture, this plays the item through a copy of the
app's signed-in browser profile (Edge first — Chrome's Widevine host reports
PLATFORM_TAMPERED on this PC), taps the media element with Web Audio so the
sound never reaches the speakers, and streams the recorded Opus chunks to
disk while the item plays in real time.

When playback ends or the user presses Stop, `jobs.create_capture_file`
turns the capture into an ordinary card job (MP3s, tags, cover, card plan).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import requests

from . import hoopla

log = logging.getLogger("spotify_capture")

_SPOTIFY_KINDS = ("audiobook", "show", "episode", "album", "track")
_COVER_HOSTS = ("scdn.co", "spotifycdn.com", "spotify.com")
_ID_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")

_STATE_LOCK = threading.Lock()
_CAPTURES: dict[str, dict] = {}
_STOP_EVENTS: dict[str, threading.Event] = {}
_QUEUE: list[dict] = []
_QUEUE_MAX = 50
_ACTIVE = ("starting", "running", "stopping", "finalizing")
# Capture Opus as high as 256 kbps (the 500 MB cap in the worker still
# lowers this automatically for very long audiobooks). The final MP3 uses
# the user's mp3Bitrate setting (192 kbps is the app's largest option).
_MAX_CAPTURE_BPS = 256000


class SpotifyCaptureError(RuntimeError):
    pass


class _NoRetry(SpotifyCaptureError):
    """A failure another browser will not fix (signed out, stopped)."""


def _short(text, limit=180) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _fmt_seconds(seconds) -> str:
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _compact(text: str) -> str:
    return " ".join(str(text or "").split())


def _parse_item(source_id: str, deep_link: str = "") -> tuple[str, str, str]:
    source_id = str(source_id or "").strip()
    match = re.match(r"^(audiobook|show|episode|album|track):([A-Za-z0-9]{1,64})$",
                     source_id)
    if not match:
        raise SpotifyCaptureError("Missing or invalid Spotify item id.")
    kind, ident = match.groups()
    if deep_link:
        try:
            parsed = urllib.parse.urlparse(str(deep_link))
            host = (parsed.hostname or "").lower()
            parts = [part for part in (parsed.path or "").split("/") if part]
            if (parsed.scheme == "https"
                    and (host == "open.spotify.com" or host.endswith(".spotify.com"))
                    and len(parts) >= 2
                    and parts[-2] == kind and parts[-1] == ident):
                return kind, ident, "https://open.spotify.com/" + "/".join(parts)
        except Exception:
            pass
    return kind, ident, "https://open.spotify.com/%s/%s" % (kind, ident)


def _clean_cover(url: str) -> str:
    text = str(url or "").strip()
    if not text.startswith("https://"):
        return ""
    try:
        parsed = urllib.parse.urlparse(text)
        host = (parsed.hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in _COVER_HOSTS):
            return text
    except Exception:
        pass
    return ""


def _parse_clock(text: str) -> float:
    """Seconds from a Spotify DOM duration like '3:21' or '1:02:33'."""
    value = str(text or "").strip()
    if not re.match(r"^\d{1,2}:\d{2}(?::\d{2})?$", value):
        return 0.0
    total = 0.0
    try:
        for part in value.split(":"):
            total = total * 60 + float(part)
    except ValueError:
        return 0.0
    return total


def _build_chapters(rows) -> list[dict]:
    """Turn scraped Spotify track rows into start/duration chapters."""
    chapters: list[dict] = []
    cursor = 0.0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        title = _compact(row.get("title"))
        duration = _parse_clock(row.get("duration"))
        if not title or duration <= 0:
            # Missing a duration makes the whole timeline unsafe; don't guess.
            return []
        chapters.append({
            "title": title[:200],
            "start": round(cursor, 3),
            "duration": round(duration, 3),
        })
        cursor += duration
    return chapters if len(chapters) >= 2 else []


def _embed_chapters(kind: str, ident: str) -> list[dict]:
    """Exact track list + millisecond durations from Spotify's embed page.

    The web-player track list only shows rounded seconds and can virtualize
    long pages; the public embed payload carries the complete list with
    exact durations, so splits line up with the actual audio.
    """
    if not kind or not ident:
        return []
    try:
        response = requests.get(
            "https://open.spotify.com/embed/%s/%s" % (kind, ident),
            headers={
                "User-Agent": hoopla.UA_WEB,
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=20,
        )
        if response.status_code != 200:
            return []
        match = re.search(
            r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
            response.text, re.S,
        )
        if not match:
            return []
        payload = json.loads(match.group(1))
        entity = (payload.get("props", {}).get("pageProps", {})
                  .get("state", {}).get("data", {}).get("entity") or {})
    except Exception:
        return []
    chapters: list[dict] = []
    cursor = 0.0
    for row in entity.get("trackList") or []:
        if not isinstance(row, dict):
            continue
        title = _compact(row.get("title") or row.get("name"))
        try:
            duration = float(row.get("duration") or 0) / 1000.0
        except (TypeError, ValueError):
            duration = 0.0
        if not title or duration <= 0:
            return []
        chapters.append({
            "title": title[:200],
            "start": round(cursor, 3),
            "duration": round(duration, 3),
        })
        cursor += duration
    return chapters


# --------------------------------------------------------------------------
# in-page scripts
# --------------------------------------------------------------------------

# Spotify's web player builds its <video> element detached from the DOM
# (`document.createElement('video')`, never appended), so the usual
# document.querySelectorAll('video,audio') finds nothing. Install this hook
# before page scripts run and track media elements at creation/play time.
_MEDIA_HOOK_JS = r"""
(function () {
  if (window.__mymSpotifyMedia) return;
  var tracked = [];
  window.__mymSpotifyMedia = tracked;
  function track(el) {
    try {
      if (el && tracked.indexOf(el) < 0) tracked.push(el);
    } catch (e) {}
  }
  window.__mymSpotifyMediaList = function () {
    var out = [];
    for (var i = 0; i < tracked.length; i++) {
      if (out.indexOf(tracked[i]) < 0) out.push(tracked[i]);
    }
    try {
      var dom = document.querySelectorAll('video,audio');
      for (var j = 0; j < dom.length; j++) {
        if (out.indexOf(dom[j]) < 0) out.push(dom[j]);
      }
    } catch (e) {}
    return out;
  };
  try {
    var origCreate = Document.prototype.createElement;
    Document.prototype.createElement = function (tag) {
      var el = origCreate.apply(this, arguments);
      if (/^(audio|video)$/i.test(String(tag || ''))) track(el);
      return el;
    };
  } catch (e) {}
  try {
    var origCreateNS = Document.prototype.createElementNS;
    Document.prototype.createElementNS = function (ns, tag) {
      var el = origCreateNS.apply(this, arguments);
      if (/^(audio|video)$/i.test(String(tag || ''))) track(el);
      return el;
    };
  } catch (e) {}
  try {
    var origPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function () {
      track(this);
      return origPlay.apply(this, arguments);
    };
  } catch (e) {}
})()
"""

_ITEM_PAGE_JS = r"""
(function () {
  function shown(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  }
  function clean(value) {
    return (value || '').replace(/\s+/g, ' ').trim();
  }
  var clickables = Array.from(document.querySelectorAll('button, a')).filter(shown);
  var login = clickables.find(function (b) {
    var t = clean(b.innerText || b.getAttribute('aria-label'));
    return /^(log in|sign in)$/i.test(t)
      || (b.getAttribute('data-testid') === 'login-button' && shown(b));
  });
  var user = document.querySelector(
    '[data-testid="user-widget-link"], [data-testid="user-widget-dropdown"], '
    + '[data-testid="user-widget-avatar"], [data-testid="user-widget"]');
  var play = null;
  var selectors = [
    '[data-testid="action-bar-row"] [data-testid="play-button"]',
    '[data-testid="play-button"]'
  ];
  for (var i = 0; i < selectors.length && !play; i++) {
    var list = Array.from(document.querySelectorAll(selectors[i]))
      .filter(function (b) { return shown(b) && !b.disabled; });
    if (!list.length) continue;
    play = list.find(function (b) {
      var t = clean(b.getAttribute('aria-label') || b.innerText);
      return /^play$/i.test(t);
    }) || list.find(function (b) {
      var t = clean(b.getAttribute('aria-label') || b.innerText);
      return !/\sby\s/i.test(t);
    }) || list[0];
  }
  var body = (document.body && document.body.innerText) || '';
  var og = '';
  var img = document.querySelector(
    'meta[property="og:image"], meta[name="og:image"]');
  if (img) og = img.getAttribute('content') || '';
  return JSON.stringify({
    play: !!play,
    playLabel: play ? clean(play.getAttribute('aria-label') || play.innerText).slice(0, 80) : '',
    login: !!login,
    signedIn: !login && (!!user || !/Preview of Spotify|Sign up free/i.test(body)),
    ogImage: og,
    title: document.title || '',
    text: body.slice(0, 300)
  });
})()
"""

_START_PLAY_JS = r"""
(function () {
  function clean(value) {
    return (value || '').replace(/\s+/g, ' ').trim();
  }
  // Prefer the first track row's Play button. Unlike the album header button
  // (which can resume a previous Spotify context at a later track), this
  // always starts the album at track 1 and keeps the album as the queue.
  var rows = Array.from(document.querySelectorAll(
    '[data-testid="tracklist-row"], [data-testid="episode-row"]'));
  for (var i = 0; i < rows.length; i++) {
    var rowBtn = rows[i].querySelector(
      '[data-testid="play-button"], button[aria-label^="Play"]');
    if (rowBtn && !rowBtn.disabled) {
      rowBtn.click();
      return JSON.stringify({
        clicked: true, firstTrack: true,
        label: clean(rowBtn.getAttribute('aria-label') || rowBtn.innerText).slice(0, 120)
      });
    }
  }
  var list = Array.from(document.querySelectorAll('[data-testid="play-button"]'))
    .filter(function (b) { return !b.disabled; });
  var main = list.find(function (b) {
    return /^play$/i.test(clean(b.getAttribute('aria-label') || b.innerText));
  }) || list.find(function (b) {
    return !/\sby\s/i.test(clean(b.getAttribute('aria-label') || b.innerText));
  }) || list[0];
  if (!main) {
    main = Array.from(document.querySelectorAll('button[aria-label^="Play"]'))
      .find(function (b) {
        return !b.disabled && !/\sby\s/i.test(clean(b.getAttribute('aria-label')));
      });
  }
  if (!main) return JSON.stringify({clicked: false});
  main.click();
  return JSON.stringify({
    clicked: true, firstTrack: false,
    label: clean(main.getAttribute('aria-label') || main.innerText).slice(0, 120)
  });
})()
"""

_CLICK_PLAY_JS = r"""
(function () {
  function shown(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  }
  function clean(value) {
    return (value || '').replace(/\s+/g, ' ').trim();
  }
  var list = Array.from(document.querySelectorAll('[data-testid="play-button"]'))
    .filter(function (b) { return shown(b) && !b.disabled; });
  var main = list.find(function (b) {
    return /^play$/i.test(clean(b.getAttribute('aria-label') || b.innerText));
  }) || list.find(function (b) {
    return !/\sby\s/i.test(clean(b.getAttribute('aria-label') || b.innerText));
  }) || list[0];
  if (!main) {
    main = Array.from(document.querySelectorAll('button[aria-label^="Play"]'))
      .find(function (b) {
        var t = clean(b.getAttribute('aria-label'));
        return shown(b) && !b.disabled && !/\sby\s/i.test(t);
      });
  }
  if (!main) return JSON.stringify({clicked: false});
  main.click();
  return JSON.stringify({
    clicked: true,
    label: clean(main.getAttribute('aria-label') || main.innerText).slice(0, 80)
  });
})()
"""

_TRACKS_JS = r"""
(async function () {
  function clean(value) {
    return (value || '').replace(/\s+/g, ' ').trim();
  }
  function linesOf(el) {
    return ((el && el.innerText) || '').split(String.fromCharCode(10))
      .map(function (s) { return s.trim(); }).filter(Boolean);
  }
  function parseRows() {
    var out = [];
    var rows = Array.from(document.querySelectorAll(
      '[data-testid="tracklist-row"], [data-testid="episode-row"]'));
    rows.forEach(function (row) {
      var a = row.querySelector('a[href*="/track/"], a[href*="/episode/"]');
      if (!a) return;
      var href = a.getAttribute('href') || '';
      var alines = linesOf(a);
      var title = clean(alines[0] || '');
      if (!title) return;
      var lines = linesOf(row);
      var duration = '';
      for (var i = lines.length - 1; i >= 0; i--) {
        if (/^\d{1,2}:\d{2}(?::\d{2})?$/.test(lines[i])) { duration = lines[i]; break; }
      }
      out.push({title: title.slice(0, 200), duration: duration, href: href});
    });
    return out;
  }
  var seen = {}, order = [], lastCount = -1, stable = 0;
  for (var step = 0; step < 60; step++) {
    var rows = parseRows();
    rows.forEach(function (r) {
      if (r.href && !seen[r.href]) { seen[r.href] = r; order.push(r.href); }
    });
    if (rows.length === lastCount) stable++; else stable = 0;
    lastCount = rows.length;
    if (rows.length) {
      var els = document.querySelectorAll(
        '[data-testid="tracklist-row"], [data-testid="episode-row"]');
      var last = els[els.length - 1];
      if (last) last.scrollIntoView({block: 'center'});
      var node = last;
      while (node) {
        if (node.scrollHeight > node.clientHeight + 20) node.scrollTop = node.scrollHeight;
        node = node.parentElement;
      }
      if (document.body) window.scrollTo(0, document.body.scrollHeight);
    } else {
      window.scrollBy(0, 700);
    }
    await new Promise(function (resolve) { setTimeout(resolve, 250); });
    if (stable >= 4 && step > 3) break;
  }
  try {
    window.scrollTo(0, 0);
    var first = document.querySelector(
      '[data-testid="tracklist-row"], [data-testid="episode-row"]');
    if (first) first.scrollIntoView({block: 'start'});
  } catch (e) {}
  return JSON.stringify(order.slice(0, 400).map(function (h) { return seen[h]; }));
})()
"""

_MEDIA_JS = r"""
(function () {
  var els = window.__mymSpotifyMediaList
    ? window.__mymSpotifyMediaList()
    : Array.from(document.querySelectorAll('video,audio'));
  function info(el) {
    return {
      tag: el.tagName,
      ready: el.readyState,
      dur: isFinite(el.duration) ? el.duration : 0,
      ct: el.currentTime || 0,
      paused: !!el.paused,
      ended: !!el.ended,
      src: (el.currentSrc || el.src || '').slice(0, 80)
    };
  }
  function lastMatching(pred) {
    for (var i = els.length - 1; i >= 0; i--) {
      if (pred(els[i])) return els[i];
    }
    return null;
  }
  var playing = lastMatching(function (el) {
    return !el.paused && !el.ended && el.readyState >= 1;
  });
  var best = playing
    || lastMatching(function (el) {
      return el.readyState >= 1 && isFinite(el.duration) && el.duration > 0;
    })
    || lastMatching(function (el) { return el.readyState >= 1; })
    || els[els.length - 1]
    || null;
  return JSON.stringify({
    exists: els.length > 0,
    playing: !!playing,
    best: best ? info(best) : null,
    count: els.length
  });
})()
"""

_REWIND_JS = r"""
(function () {
  var els = window.__mymSpotifyMediaList
    ? window.__mymSpotifyMediaList()
    : Array.from(document.querySelectorAll('video,audio'));
  var v = null;
  for (var i = els.length - 1; i >= 0; i--) {
    if (!els[i].paused && !els[i].ended && els[i].readyState >= 1) { v = els[i]; break; }
  }
  if (!v) {
    for (var j = els.length - 1; j >= 0; j--) {
      if (els[j].readyState >= 1 && isFinite(els[j].duration) && els[j].duration > 0) {
        v = els[j]; break;
      }
    }
  }
  if (!v) v = els[els.length - 1];
  if (!v) return JSON.stringify({ok: false});
  try {
    v.pause();
    v.currentTime = 0;
  } catch (e) {
    return JSON.stringify({ok: false, err: String(e && e.message || e)});
  }
  return JSON.stringify({ok: true, tag: v.tagName, dur: isFinite(v.duration) ? v.duration : 0});
})()
"""

_SETUP_JS = r"""
(function () {
  try {
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return JSON.stringify({ok: false, err: 'no AudioContext'});
    if (window.__spotifyCap) return JSON.stringify({ok: true, existing: true});
    var ctx = new Ctx();
    var dest = ctx.createMediaStreamDestination();
    var mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus' : '';
    var opts = mime ? {mimeType: mime, audioBitsPerSecond: __BITS__} : {};
    var rec = new MediaRecorder(dest.stream, opts);
    var cap = {
      ctx: ctx, dest: dest, rec: rec, chunks: [], sources: [], tapped: [],
      stopped: false, error: '', startedAt: Date.now(),
      activeMs: 0, clockStart: 0
    };
    function clean(value) { return (value || '').replace(/\s+/g, ' ').trim(); }
    cap.all = function () {
      return window.__mymSpotifyMediaList
        ? window.__mymSpotifyMediaList()
        : Array.from(document.querySelectorAll('video,audio'));
    };
    cap.tap = function (el) {
      if (!el || cap.tapped.indexOf(el) >= 0) return false;
      try {
        var source = ctx.createMediaElementSource(el);
        source.connect(dest); // never to ctx.destination: capture stays silent
        cap.sources.push(source);
        cap.tapped.push(el);
        return true;
      } catch (e) { return false; }
    };
    cap.pick = function () {
      var els = cap.all();
      for (var i = els.length - 1; i >= 0; i--) {
        if (!els[i].paused && !els[i].ended && els[i].readyState >= 1) return els[i];
      }
      for (var j = els.length - 1; j >= 0; j--) {
        if ((els[j].currentTime || 0) > 0 || els[j].readyState >= 2) return els[j];
      }
      return els[els.length - 1] || null;
    };
    cap.isPlaying = function () {
      return cap.all().some(function (e) {
        return !e.paused && !e.ended && e.readyState >= 1;
      });
    };
    cap.scan = function () {
      var els = cap.all();
      for (var i = 0; i < els.length; i++) cap.tap(els[i]);
      return cap.pick();
    };
    // If Spotify pauses itself (license renewal, buffering, an ad break),
    // pause the recorder too so the silence gap is not baked into the audio
    // timeline. Resume when playback continues, and keep activeMs separate
    // from wall-clock time so the album still runs to its true length.
    cap.syncRecorder = function () {
      var playing = cap.isPlaying();
      cap.scan();
      try {
        if (playing && rec.state === 'paused') rec.resume();
        else if (!playing && rec.state === 'recording') rec.pause();
      } catch (e) {}
      if (playing && rec.state === 'recording') {
        if (!cap.clockStart) cap.clockStart = Date.now();
      } else if (cap.clockStart) {
        cap.activeMs += Date.now() - cap.clockStart;
        cap.clockStart = 0;
      }
      return playing;
    };
    try {
      var resumed = ctx.resume();
      if (resumed && resumed.catch) resumed.catch(function () {});
    } catch (e) {}
    cap.scan();
    // Spotify can replace its media element between tracks; tap new ones
    // quickly so the start of a track is not missed.
    cap.timer = setInterval(function () { cap.syncRecorder(); }, 100);
    rec.ondataavailable = function (e) {
      if (e.data && e.data.size) cap.chunks.push(e.data);
    };
    rec.onerror = function () { cap.error = 'Recorder error'; };
    rec.onstop = function () { cap.stopped = true; };
    window.__spotifyCap = cap;
    cap.poll = async function () {
      if (cap.ctx.state === 'suspended' && cap.ctx.resume) {
        try { var rp = cap.ctx.resume(); if (rp && rp.catch) rp.catch(function () {}); } catch (e) {}
      }
      var playingNow = cap.syncRecorder();
      var active = cap.pick();
      var out = [];
      while (cap.chunks.length) {
        var blob = cap.chunks.shift();
        var ab = await blob.arrayBuffer();
        var u8 = new Uint8Array(ab), s = '', CH = 0x8000;
        for (var i = 0; i < u8.length; i += CH) {
          s += String.fromCharCode.apply(null, u8.subarray(i, i + CH));
        }
        out.push(btoa(s));
      }
      var els = cap.all();
      var anyPlaying = playingNow || els.some(function (e) {
        return !e.paused && !e.ended && e.readyState >= 1;
      });
      var v = active || cap.pick() || els[els.length - 1];
      var activeMs = cap.activeMs + (cap.clockStart ? Date.now() - cap.clockStart : 0);
      return JSON.stringify({
        chunks: out,
        ct: v ? (v.currentTime || 0) : 0,
        dur: (v && isFinite(v.duration)) ? v.duration : 0,
        paused: !anyPlaying,
        ended: !!(v && v.ended),
        recState: rec.state,
        stopped: cap.stopped,
        error: cap.error || '',
        mediaCount: els.length,
        activeMs: Math.max(0, Math.round(activeMs))
      });
    };
    cap.stop = function () {
      try {
        if (rec.state !== 'inactive') rec.stop();
        else cap.stopped = true;
      } catch (e) { cap.stopped = true; }
      return true;
    };
    return JSON.stringify({
      ok: true, state: rec.state, ctx: ctx.state, tapped: cap.tapped.length
    });
  } catch (e) {
    return JSON.stringify({ok: false, err: String((e && e.message) || e)});
  }
})()
"""

_PLAY_MEDIA_JS = r"""
(function () {
  var cap = window.__spotifyCap;
  var els = window.__mymSpotifyMediaList
    ? window.__mymSpotifyMediaList()
    : Array.from(document.querySelectorAll('video,audio'));
  var v = null;
  for (var i = els.length - 1; i >= 0; i--) {
    if (!els[i].paused && !els[i].ended && els[i].readyState >= 1) { v = els[i]; break; }
  }
  if (!v) {
    for (var j = els.length - 1; j >= 0; j--) {
      if (els[j].readyState >= 1) { v = els[j]; break; }
    }
  }
  if (!v) v = els[els.length - 1];
  if (!v) return JSON.stringify({ok: false, err: 'no media element'});
  if (cap && cap.tap) cap.tap(v);
  try {
    var promise = v.play();
    if (promise && promise.catch) promise.catch(function () {});
    return JSON.stringify({ok: true, tag: v.tagName});
  } catch (e) {
    return JSON.stringify({ok: false, err: String(e && e.message || e)});
  }
})()
"""


# --------------------------------------------------------------------------
# capture state + worker
# --------------------------------------------------------------------------

def _snapshot(state: dict) -> dict:
    return {k: v for k, v in state.items() if not k.startswith("_")}


def _update(source_id: str, **fields) -> None:
    with _STATE_LOCK:
        state = _CAPTURES.get(source_id)
        if state is not None:
            state.update(fields)


def _install_handlers(cdp: hoopla._CDP, errors: list[str]) -> None:
    def handle(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            parts = []
            for arg in params.get("args") or []:
                value = arg.get("value")
                if value is None:
                    value = arg.get("description") or ""
                parts.append(str(value))
            text = " ".join(parts)
            low = text.lower()
            if any(k in low for k in ("drm", "license", "widevine", "playback error",
                                      "can't play", "cannot play", "won't play")):
                if len(errors) < 6:
                    errors.append(_short(text, 120))
        elif method == "Network.responseReceived":
            response = params.get("response") or {}
            url = str(response.get("url") or "").lower()
            if ("widevine" in url or "license" in url) and int(response.get("status") or 0) >= 400:
                if len(errors) < 6:
                    errors.append("DRM license request was refused (HTTP %s)"
                                  % response.get("status"))

    cdp.on_event(handle)


def _browser_error_text(errors: list[str]) -> str:
    for line in errors:
        low = line.lower()
        if "license" in low or "drm" in low or "widevine" in low:
            return "Spotify refused the DRM license in this browser — try Edge or sign in again"
    return ""


def _capture_worker(source_id: str, opts: dict, stop_event: threading.Event) -> None:
    work = Path(tempfile.mkdtemp(prefix="yoto-spotify-cap-"))
    profile = work / "profile"
    capture_path = work / "capture.webm"
    proc = None
    cdp = None
    browser_errors: list[str] = []

    def note(stage: str, **fields) -> None:
        _update(source_id, stage=stage, **fields)

    try:
        item_url = opts["item_url"]
        item_kind = str(opts.get("kind") or source_id.partition(":")[0] or "")
        note("Copying Spotify session")
        try:
            hoopla._copy_profile(hoopla.library_profile(), profile, provider="Spotify")
        except hoopla.HooplaError as exc:
            raise _NoRetry(str(exc))

        candidates = hoopla._browser_candidates()
        if not candidates:
            raise _NoRetry("Spotify capture needs Microsoft Edge or Google Chrome on this PC.")

        started = None
        last_error = None
        page_state = {}
        media_info = {}
        chapters: list[dict] = []
        total_duration = 0.0
        page_cover = ""
        for candidate in candidates:
            if stop_event.is_set():
                raise _NoRetry("Capture stopped before any audio was captured.")
            browser_name = Path(candidate).stem
            try:
                note("Starting %s" % ("Edge" if browser_name == "msedge" else "Chrome"))
                proc, cdp, _port = hoopla._launch_browser(candidate, profile)
                browser_errors = []
                _install_handlers(cdp, browser_errors)
                cdp.call("Network.enable")
                cdp.call("Page.enable")
                cdp.call("Runtime.enable")
                # Install the media tracker before Spotify's scripts create
                # their detached <video> element.
                cdp.call("Page.addScriptToEvaluateOnNewDocument",
                         {"source": _MEDIA_HOOK_JS})
                cdp.call("Page.navigate", {"url": item_url})

                # 1. Wait for the item page to render its play button, or to
                #    tell us the saved Spotify profile is signed out.
                page_state = {}
                deadline = time.time() + 35
                while time.time() < deadline:
                    if stop_event.is_set():
                        raise _NoRetry("Capture stopped before any audio was captured.")
                    try:
                        raw = cdp.js(_ITEM_PAGE_JS)
                        page_state = json.loads(raw) if raw else {}
                    except hoopla.HooplaError:
                        page_state = {}
                    if page_state.get("play") or page_state.get("login"):
                        break
                    cdp.pump(0.5)
                if page_state.get("login"):
                    raise _NoRetry(
                        "Spotify is signed out — open Spotify sign-in in Settings, "
                        "sign in there, then try Capture again."
                    )
                if not page_state.get("play"):
                    detail = _browser_error_text(browser_errors)
                    raise hoopla.HooplaError(
                        "Spotify's play button did not appear for this item%s."
                        % ((" — " + detail) if detail else "")
                    )
                page_cover = _clean_cover(page_state.get("ogImage") or "")

                # 2. Read the complete track list with exact durations.
                # The public embed payload is precise and not virtualized;
                # fall back to scrolling the live page if it is unavailable.
                # A single track/episode page can contain recommended-track
                # rows too, so only album/audiobook/show pages use the list.
                chapters = []
                total_duration = 0.0
                if item_kind not in ("track", "episode"):
                    item_ident = source_id.partition(":")[2]
                    chapters = _embed_chapters(item_kind, item_ident)
                    if not chapters:
                        try:
                            rows = json.loads(cdp.js(
                                _TRACKS_JS, await_promise=True, timeout=45) or "[]")
                        except hoopla.HooplaError:
                            rows = []
                        chapters = _build_chapters(rows)
                    total_duration = (
                        sum(c["duration"] for c in chapters) if chapters else 0.0
                    )

                # 3. Click play and wait for the web player's media to start.
                # Albums/audiobooks/shows start from the first track row so
                # a resumed Spotify context cannot begin at track 3.
                note("Opening Spotify player")
                clicked = False
                media_info = {}
                start_js = (_CLICK_PLAY_JS
                            if item_kind in ("track", "episode")
                            else _START_PLAY_JS)
                for _attempt in range(2):
                    if stop_event.is_set():
                        raise _NoRetry("Capture stopped before any audio was captured.")
                    try:
                        cdp.js(start_js)
                    except hoopla.HooplaError:
                        pass
                    click_deadline = time.time() + 12
                    while time.time() < click_deadline:
                        if stop_event.is_set():
                            raise _NoRetry("Capture stopped before any audio was captured.")
                        try:
                            raw = cdp.js(_MEDIA_JS)
                            media_info = json.loads(raw) if raw else {}
                        except hoopla.HooplaError:
                            media_info = {}
                        best = media_info.get("best") or {}
                        if (media_info.get("exists") and best.get("dur", 0) > 0
                                and ((not best.get("paused") and best.get("ct", 0) > 0.15)
                                     or best.get("ended"))):
                            clicked = True
                            break
                        cdp.pump(0.5)
                    if clicked:
                        break
                    # A login prompt can appear only after pressing Play.
                    try:
                        raw = cdp.js(_ITEM_PAGE_JS)
                        page_state = json.loads(raw) if raw else {}
                    except hoopla.HooplaError:
                        page_state = {}
                    if page_state.get("login"):
                        raise _NoRetry(
                            "Spotify is signed out — open Spotify sign-in in Settings, "
                            "sign in there, then try Capture again."
                        )
                if not clicked:
                    detail = _browser_error_text(browser_errors)
                    raise hoopla.HooplaError(
                        "Spotify playback did not start%s."
                        % ((" — " + detail) if detail
                           else " (make sure this account can play on Spotify Web Player)")
                    )
                started = candidate
                break
            except _NoRetry:
                hoopla._close_browser(proc, cdp)
                proc = None
                cdp = None
                raise
            except hoopla.HooplaError as exc:
                last_error = exc
                log.warning("spotify: %s capture start failed: %s", browser_name, exc)
                hoopla._close_browser(proc, cdp)
                proc = None
                cdp = None
                continue
        if started is None:
            raise last_error or hoopla.HooplaError("Spotify playback could not be started.")
        browser_label = "Edge" if Path(started).stem == "msedge" else "Chrome"

        # 4. Rewind to the start, tap the media element, start recording, play.
        media_dur = float(((media_info.get("best") or {}).get("dur")) or 0)
        if item_kind in ("track", "episode"):
            total_duration = media_dur
            if media_dur > 0:
                title = opts.get("title") or source_id
                chapters = [{
                    "title": title,
                    "start": 0.0,
                    "duration": round(media_dur, 3),
                }]
        duration_hint = total_duration or media_dur
        if item_kind in ("track", "episode"):
            expected_total = media_dur or total_duration
        else:
            # An exact embed/DOM track list gives the item length; without
            # one, stop on Spotify's own pause/end signal instead.
            expected_total = total_duration if total_duration > 0 else 0.0
        max_bytes = 500 * 1024 * 1024
        if duration_hint > 0:
            fit_bps = int(max_bytes * 8 / max(duration_hint, 60) * 0.92)
            bits = max(32000, min(_MAX_CAPTURE_BPS, (fit_bps // 4000) * 4000))
        else:
            bits = _MAX_CAPTURE_BPS

        try:
            cdp.js(_REWIND_JS)
        except hoopla.HooplaError:
            pass
        seek_deadline = time.time() + 12
        while time.time() < seek_deadline:
            cdp.pump(0.3)
            try:
                info = json.loads(cdp.js(_MEDIA_JS) or "{}")
            except hoopla.HooplaError:
                info = {}
            best = info.get("best") or {}
            if info.get("exists") and (not best or best.get("ct", 99) < 1.0):
                break

        setup_raw = cdp.js(_SETUP_JS.replace("__BITS__", str(int(bits))))
        setup = json.loads(setup_raw or "{}")
        if not setup.get("ok"):
            raise hoopla.HooplaError(
                "Could not tap the Spotify player audio: %s"
                % _short(setup.get("err") or "unknown error")
            )

        if stop_event.is_set():
            raise _NoRetry("Capture stopped before any audio was captured.")
        cdp.js(
            "(function(){var c=window.__spotifyCap;if(!c)return false;"
            "try{if(c.rec.state==='inactive')c.rec.start(2000);return true;}"
            "catch(e){return false;}})()"
        )
        note("Capturing", status="running", browser=browser_label,
             duration=duration_hint, elapsed=0.0, progress=0.0, bytes=0)
        try:
            played = json.loads(cdp.js(_PLAY_MEDIA_JS) or "{}")
        except hoopla.HooplaError:
            played = {}
        if not played.get("ok"):
            # Fall back to the item's play button if direct media.play() refused.
            try:
                cdp.js(_CLICK_PLAY_JS)
            except hoopla.HooplaError:
                pass

        capture_started = time.time()
        multi_item = len(chapters) >= 2
        handle = capture_path.open("wb")
        total_bytes = 0
        interrupted_note = ""
        completed = False
        pause_ticks = 0
        last_ct = None
        last_progress = time.time()
        last_active_elapsed = 0.0
        try:
            while True:
                if stop_event.is_set():
                    note("Stopping capture", status="stopping")
                    break
                try:
                    raw = cdp.js(
                        "window.__spotifyCap ? window.__spotifyCap.poll() : 'null'",
                        await_promise=True, timeout=20,
                    )
                    info = json.loads(raw) if raw and raw != "null" else {}
                except hoopla.HooplaError as exc:
                    log.warning("spotify: poll failed: %s", exc)
                    info = {}
                for encoded in info.get("chunks") or []:
                    try:
                        import base64

                        data = base64.b64decode(encoded)
                    except Exception:
                        continue
                    if data:
                        handle.write(data)
                        total_bytes += len(data)
                if total_bytes > max_bytes:
                    interrupted_note = "Capture reached the 512 MB raw cap and was stopped."
                    note("Stopping capture", status="stopping", message=interrupted_note)
                    break
                active_elapsed = float(info.get("activeMs") or 0) / 1000.0
                elapsed = active_elapsed if active_elapsed > 0 else max(
                    0.0, time.time() - capture_started)
                if elapsed > last_active_elapsed:
                    last_active_elapsed = elapsed
                progress = min(0.999, elapsed / duration_hint) if duration_hint > 0 else 0.0
                _update(
                    source_id,
                    elapsed=round(elapsed, 1),
                    duration=round(duration_hint, 1) if duration_hint else 0.0,
                    progress=round(progress, 4),
                    bytes=total_bytes,
                    message=("%s / %s" % (_fmt_seconds(elapsed), _fmt_seconds(duration_hint))
                             if duration_hint else _fmt_seconds(elapsed)),
                )
                if info.get("error"):
                    interrupted_note = "Spotify recorder error: %s" % _short(info["error"])
                    break
                # Spotify keeps playing recommended/autoplay tracks after an
                # album ends. Stop at the item's own track-list length and
                # let the chapter split trim the small tail.
                if expected_total > 0 and elapsed >= expected_total + 8.0:
                    completed = True
                    break
                paused = info.get("paused") or info.get("recState") == "inactive"
                if paused:
                    pause_ticks += 1
                    # A brief pause (license renewal, buffering, transition)
                    # is not the end of the album. Nudge playback a couple of
                    # times before treating it as finished.
                    if (expected_total > 0 and elapsed < expected_total - 2
                            and pause_ticks in (2, 6, 12)):
                        try:
                            cdp.js(_PLAY_MEDIA_JS)
                        except hoopla.HooplaError:
                            pass
                else:
                    pause_ticks = 0
                    ct = float(info.get("ct") or 0)
                    if last_ct is None or abs(ct - last_ct) > 0.15:
                        last_ct = ct
                        last_progress = time.time()
                    elif time.time() - last_progress > 180:
                        interrupted_note = "Spotify playback stalled; kept the captured audio."
                        break
                if not multi_item and info.get("ended"):
                    completed = True
                    break
                if pause_ticks >= 45 and elapsed > 0.5:
                    completed = True
                    break
                if info.get("stopped"):
                    break
                time.sleep(0.85)

            # 5. Stop MediaRecorder and drain the final chunk.
            try:
                cdp.js("window.__spotifyCap && window.__spotifyCap.stop()")
            except Exception:
                pass
            drain_deadline = time.time() + 20
            while time.time() < drain_deadline:
                try:
                    raw = cdp.js(
                        "window.__spotifyCap ? window.__spotifyCap.poll() : 'null'",
                        await_promise=True, timeout=20,
                    )
                    info = json.loads(raw) if raw and raw != "null" else {}
                except Exception:
                    info = {}
                for encoded in info.get("chunks") or []:
                    try:
                        import base64

                        data = base64.b64decode(encoded)
                    except Exception:
                        continue
                    if data:
                        handle.write(data)
                        total_bytes += len(data)
                drain_active = float(info.get("activeMs") or 0) / 1000.0
                if drain_active > last_active_elapsed:
                    last_active_elapsed = drain_active
                if info.get("stopped") or info.get("recState") == "inactive":
                    if not info.get("chunks"):
                        break
                time.sleep(0.25)
        finally:
            handle.close()

        if interrupted_note:
            log.warning("spotify: %s", interrupted_note)
        hoopla._close_browser(proc, cdp)
        proc = None
        cdp = None
        if total_bytes < 1024:
            raise hoopla.HooplaError(
                interrupted_note or "No audio was captured — playback may have stopped immediately."
            )

        captured_seconds = (last_active_elapsed
                            or max(0.0, time.time() - capture_started))
        # If the scraped chapter list is much shorter than what was captured,
        # do not cut the job down to those rows — fall back to one track so the
        # prepare pass keeps all the audio and splits by length if needed.
        if chapters:
            chapter_total = sum(c["duration"] for c in chapters)
            if captured_seconds > chapter_total + 15.0:
                log.warning("spotify: chapter list (%ss) shorter than capture (%ss); "
                            "keeping whole capture", round(chapter_total, 1),
                            round(captured_seconds, 1))
                chapters = []
        cover = page_cover or opts.get("cover") or ""
        note("Building card", status="finalizing", elapsed=round(captured_seconds, 1))
        from . import jobs as jobs_lib

        job = jobs_lib.create_capture_file(
            capture_path,
            content_type="audio/webm",
            title=opts.get("title") or ("Spotify capture " + source_id),
            author=opts.get("author") or "",
            chapters=chapters,
            cover_remote=cover,
            detail_url=item_url,
            source="spotify",
            source_id=source_id,
            license="Spotify",
            note=interrupted_note,
            # The captured file is the ground truth for how much audio
            # exists. Using the full track-list length here made a stopped
            # early capture try to split nonexistent chapters and fail.
            duration_hint=captured_seconds,
        )
        with _STATE_LOCK:
            state = _CAPTURES.get(source_id)
            if state is not None:
                state.update({
                    "status": "done",
                    "stage": "Added to Downloads",
                    "progress": 1.0,
                    "message": interrupted_note or "Ready to prepare",
                    "jobId": job["id"],
                    "title": job.get("title") or state.get("title") or "",
                    "bytes": total_bytes,
                    "completed": completed,
                    "error": "",
                    "finishedAt": time.time(),
                })
    except Exception as exc:  # noqa: BLE001 - surfaced to the panel
        log.warning("spotify: capture %s failed: %s", source_id, exc)
        with _STATE_LOCK:
            state = _CAPTURES.get(source_id)
            if state is not None:
                state.update({
                    "status": "error",
                    "stage": "Capture failed",
                    "error": str(exc),
                    "finishedAt": time.time(),
                })
    finally:
        hoopla._close_browser(proc, cdp)
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass


# --------------------------------------------------------------------------
# public API (polled by the Discover panel)
# --------------------------------------------------------------------------

def status() -> dict:
    try:
        from . import spotify as spotify_lib

        value = spotify_lib.login_status()
    except Exception:
        value = {}
    value["captureAvailable"] = bool(hoopla._browser_candidates())
    return value


def _sync_queue_locked() -> None:
    """Refresh each queued state's human-readable position."""
    positions = {}
    for index, entry in enumerate(_QUEUE, start=1):
        sid = entry.get("source_id") or ""
        positions[sid] = index
        state = _CAPTURES.get(sid)
        if state and state.get("status") == "queued":
            state["queuePosition"] = index
            state["stage"] = "Queued (#%d)" % index
            state["message"] = "Waiting for the current Spotify capture to finish"
    for sid, state in _CAPTURES.items():
        if state.get("status") == "queued":
            state["queuePosition"] = positions.get(sid, 0)


def _start_next_queued() -> bool:
    """Start the next queued capture once nothing is active."""
    thread = None
    with _STATE_LOCK:
        if any(state.get("status") in _ACTIVE
               for state in _CAPTURES.values()):
            return False
        while _QUEUE:
            entry = _QUEUE.pop(0)
            sid = entry.get("source_id") or ""
            state = _CAPTURES.get(sid)
            if not state or state.get("status") != "queued":
                continue
            stop_event = threading.Event()
            _STOP_EVENTS[sid] = stop_event
            state.update({
                "status": "starting",
                "stage": "Starting capture",
                "message": "",
                "progress": 0.0,
                "elapsed": 0.0,
                "duration": 0.0,
                "bytes": 0,
                "jobId": "",
                "error": "",
                "startedAt": time.time(),
                "finishedAt": 0.0,
                "queuePosition": 0,
                "browser": None,
            })
            _sync_queue_locked()
            ident = sid.partition(":")[2] or sid
            thread = threading.Thread(
                target=_capture_runner,
                args=(sid, entry["opts"], stop_event),
                daemon=True,
                name="spotify-capture-" + ident,
            )
            break
    if thread is not None:
        thread.start()
        return True
    return False


def _capture_runner(source_id: str, opts: dict,
                    stop_event: threading.Event) -> None:
    try:
        _capture_worker(source_id, opts, stop_event)
    except BaseException as exc:  # noqa: BLE001 - keep queue moving
        log.warning("spotify: capture runner %s failed: %s", source_id, exc)
        with _STATE_LOCK:
            state = _CAPTURES.get(source_id)
            if state and state.get("status") in _ACTIVE:
                state.update({
                    "status": "error",
                    "stage": "Capture failed",
                    "error": str(exc),
                    "finishedAt": time.time(),
                })
    finally:
        try:
            _start_next_queued()
        except Exception as exc:  # noqa: BLE001
            log.warning("spotify: queue advance failed: %s", exc)


def start_capture(source_id: str, *, title: str = "", author: str = "",
                  cover: str = "", deep_link: str = "") -> dict:
    source_id = str(source_id or "").strip()
    kind, ident, item_url = _parse_item(source_id, deep_link)
    canonical = "%s:%s" % (kind, ident)
    source_id = canonical
    if not hoopla._browser_candidates():
        raise _NoRetry("Spotify capture needs Microsoft Edge or Google Chrome on this PC.")
    clean_title = " ".join(str(title or "").split())[:200]
    clean_author = " ".join(str(author or "").split())[:160]
    opts = {
        "item_url": item_url,
        "kind": kind,
        "title": clean_title,
        "author": clean_author,
        "cover": _clean_cover(cover),
    }
    thread = None
    kick_queue = False
    with _STATE_LOCK:
        existing = _CAPTURES.get(source_id)
        if existing and (existing.get("status") in _ACTIVE
                         or existing.get("status") == "queued"):
            return _snapshot(existing)
        has_active = any(state.get("status") in _ACTIVE
                         for state in _CAPTURES.values())
        if has_active or _QUEUE:
            if len(_QUEUE) >= _QUEUE_MAX:
                raise _NoRetry(
                    "The Spotify capture queue is full (%d waiting)."
                    % _QUEUE_MAX
                )
            state = {
                "id": source_id,
                "title": clean_title or ("Spotify %s %s" % (kind, ident)),
                "author": clean_author,
                "status": "queued",
                "stage": "Queued",
                "message": "Waiting for the current Spotify capture to finish",
                "progress": 0.0,
                "elapsed": 0.0,
                "duration": 0.0,
                "bytes": 0,
                "jobId": "",
                "error": "",
                "startedAt": time.time(),
                "finishedAt": 0.0,
                "queuePosition": len(_QUEUE) + 1,
            }
            _CAPTURES[source_id] = state
            _QUEUE.append({
                "source_id": source_id,
                "opts": opts,
                "queuedAt": time.time(),
            })
            _sync_queue_locked()
            snapshot = _snapshot(state)
            # Only possible after an unusual stale queue without a worker;
            # kick the head so nothing stays stuck.
            kick_queue = not has_active
        else:
            stop_event = threading.Event()
            state = {
                "id": source_id,
                "title": clean_title or ("Spotify %s %s" % (kind, ident)),
                "author": clean_author,
                "status": "starting",
                "stage": "Starting capture",
                "message": "",
                "progress": 0.0,
                "elapsed": 0.0,
                "duration": 0.0,
                "bytes": 0,
                "jobId": "",
                "error": "",
                "startedAt": time.time(),
                "finishedAt": 0.0,
                "queuePosition": 0,
            }
            _CAPTURES[source_id] = state
            _STOP_EVENTS[source_id] = stop_event
            thread = threading.Thread(
                target=_capture_runner,
                args=(source_id, opts, stop_event),
                daemon=True,
                name="spotify-capture-" + ident,
            )
            snapshot = _snapshot(state)
    if thread is not None:
        thread.start()
    elif kick_queue:
        _start_next_queued()
    return snapshot


def capture_state(source_id: str) -> dict:
    source_id = str(source_id or "").strip()
    with _STATE_LOCK:
        state = _CAPTURES.get(source_id)
        if not state:
            return {"id": source_id, "status": "none"}
        return _snapshot(state)


def stop_capture(source_id: str) -> dict:
    source_id = str(source_id or "").strip()
    with _STATE_LOCK:
        state = _CAPTURES.get(source_id)
        if not state:
            return {"id": source_id, "status": "none"}
        if state.get("status") == "queued":
            _QUEUE[:] = [
                entry for entry in _QUEUE
                if entry.get("source_id") != source_id
            ]
            _STOP_EVENTS.pop(source_id, None)
            state.update({
                "status": "cancelled",
                "stage": "Removed from queue",
                "queuePosition": 0,
                "finishedAt": time.time(),
            })
            _sync_queue_locked()
            return _snapshot(state)
        event = _STOP_EVENTS.get(source_id)
        if event is not None and state.get("status") in _ACTIVE:
            event.set()
            if state.get("status") != "stopping":
                state["status"] = "stopping"
                state["stage"] = "Stopping capture"
        return _snapshot(state)
