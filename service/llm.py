"""DeepSeek as the librarian, not the downloader.

It never searches audio and never hears a file. It does two small jobs:

* turn a messy request ("pooh but the good narrator") into catalogue queries
  that actually match, because LibriVox matches titles literally;
* rank/explain a shortlist.

Everything degrades to the deterministic path when the key is missing or the
API is slow, so the app works with no key at all.
"""

from __future__ import annotations

import json
import threading
import time

import requests

from . import config

API = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"
TIMEOUT = 12

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def _key() -> str:
    if not config.get("deepseek", "enabled", default=True):
        return ""
    return (config.get("deepseek", "apiKey", default="") or "").strip()


def enabled() -> bool:
    return bool(_key())


def _chat(messages, *, json_mode: bool = True, timeout: float = TIMEOUT) -> dict:
    key = _key()
    if not key:
        raise RuntimeError("No DeepSeek key configured")
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 400,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    response = requests.post(
        API,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def plan_query(text: str) -> dict:
    """Catalogue-friendly search terms for a free-text request.

    Returns {"title", "author", "variants": [..]}. Always safe to ignore.
    """
    text = (text or "").strip()
    if not text:
        return {"title": "", "author": "", "variants": []}

    cache_key = text.lower()
    with _lock:
        hit = _cache.get(cache_key)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]

    messages = [
        {
            "role": "system",
            "content": (
                "You help search free audiobook catalogues (LibriVox, Internet Archive). "
                "LibriVox matches titles literally, so hyphens and definite articles matter. "
                "Given a user's request, reply with JSON only: "
                '{"title": "best catalogue title", "author": "", "variants": ["up to 4 alternate spellings"]}. '
                "Strip words like 'unabridged', 'audiobook', 'the one read by X'. "
                "If the request names an author, put it in author and keep the title bare."
            ),
        },
        {"role": "user", "content": text},
    ]
    try:
        data = _chat(messages)
        variants = [str(v) for v in (data.get("variants") or []) if str(v).strip()][:4]
        if data.get("title"):
            variants.insert(0, str(data["title"]))
        cleaned = {
            "title": str(data.get("title") or "").strip(),
            "author": str(data.get("author") or "").strip(),
            "variants": [v.strip() for v in dict.fromkeys(variants)],
        }
        with _lock:
            _cache[cache_key] = (time.time(), cleaned)
        return cleaned
    except Exception:
        return {"title": "", "author": "", "variants": []}


def rank(text: str, results: list[dict]) -> dict:
    """Pick the best few results and say why, for the shortlist only."""
    if not results:
        return {"picks": [], "note": ""}
    listing = [
        {
            "n": index + 1,
            "title": r.get("title"),
            "author": r.get("author"),
            "duration": r.get("duration"),
            "chapters": r.get("chapters"),
            "source": r.get("source"),
        }
        for index, r in enumerate(results[:12])
    ]
    messages = [
        {
            "role": "system",
            "content": (
                "You rank audiobook search results. Reply with JSON only: "
                '{"picks": [1, 2], "note": "one short sentence"}. '
                "Prefer recordings that are complete (many chapters, plausible duration), "
                "solo narrators over unrelated compilations, and the edition the user meant. "
                "Never invent results that are not in the list."
            ),
        },
        {"role": "user", "content": f"Request: {text}\n\nResults:\n{json.dumps(listing)}"},
    ]
    try:
        data = _chat(messages)
        picks = [int(n) for n in (data.get("picks") or []) if isinstance(n, (int, float, str)) and str(n).isdigit()]
        return {"picks": [p for p in picks if 1 <= p <= len(listing)], "note": str(data.get("note") or "")[:240]}
    except Exception:
        return {"picks": [], "note": ""}
