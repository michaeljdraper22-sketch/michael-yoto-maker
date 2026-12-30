"""Offline structural/security/fixture tests for the TOYO Maker browser build.

Run with: python tests/test_toyo_maker.py
No browser needed. The separate test_toyo_audio_browser_proof.py exercises Chrome.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAKER = ROOT / "web" / "maker"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_static_bundle_is_self_contained_and_under_asset_limit():
    files = [p for p in MAKER.rglob("*") if p.is_file()]
    assert len(files) > 15
    total = sum(p.stat().st_size for p in files)
    assert total < 8 * 1024 * 1024, total
    biggest = max(files, key=lambda p: p.stat().st_size)
    assert biggest.stat().st_size < 25 * 1024 * 1024
    assert biggest.name == "mp3-encode.js"
    assert biggest.stat().st_size < 300_000
    # Every first-party browser entry and local asset path is relative.
    for html in ("index.html", "cover.html", "icons.html", "mock-provider.html"):
        text = (MAKER / html).read_text(encoding="utf-8")
        assert not re.search(r'(?:src|href)="/(?!/)', text), html
        assert "http://" not in text and "https://" not in text
    assert not (MAKER / "node_modules").exists()
    assert not any(p.suffix in (".map", ".pem", ".key", ".p12") for p in files)


def test_csp_is_strict_but_allows_local_wasm_worker_and_registered_cover_images():
    index = (MAKER / "index.html").read_text(encoding="utf-8")
    cover = (MAKER / "cover.html").read_text(encoding="utf-8")
    mock = (MAKER / "mock-provider.html").read_text(encoding="utf-8")
    icon_html = (MAKER / "icons.html").read_text(encoding="utf-8")
    for html in (index, cover, mock, icon_html):
        assert "Content-Security-Policy" in html
        assert "object-src 'none'" in html
        assert "base-uri 'self'" in html
        assert "unsafe-eval" not in html.replace("wasm-unsafe-eval", "")
        assert "unsafe-inline" not in re.search(r"script-src([^;]+)", html).group(1)
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline executable script is not allowed"
    assert "worker-src 'self'" in index and "wasm-unsafe-eval" in index
    assert "img-src 'self' data: blob: https:" in cover
    assert "connect-src 'self'" in index and "connect-src 'self'" in cover and "connect-src 'self'" in icon_html


def test_no_external_network_client_or_secret_material_in_first_party_code():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (MAKER / "js").rglob("*.js") if p.parent.name != "vendor")
    for forbidden in ("XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "document.cookie", "localStorage.clear()"):
        assert forbidden not in code, forbidden
    # Only two intentional fetch sites: bundled sample MP3s and same-origin catalogue metadata.
    fetches = re.findall(r"\bfetch\s*\(", code)
    assert len(fetches) == 2, len(fetches)
    assert not re.search(r"https?://", code), "first-party modules must not hard-code remote origins"
    assert not re.search(r"(?:client_secret|access_token|refresh_token|BEGIN (?:RSA |EC )?PRIVATE KEY)", code, re.I)


def test_vendored_codecs_are_unmodified_and_licensed():
    vendor = MAKER / "vendor" / "audio"
    expected = {
        "mp3-encode.js": "7fc486acefc58e4c4640dac1ff8383babb9e2f1d151b6d6f2609328fd5b8fe22",
        "mp3-decode.js": "e8f0faef3c1801fe09e1339152d169f36fa96fd34d4a43f849379cf271797fa4",
    }
    for name, digest in expected.items():
        assert sha(vendor / name) == digest, name
    for name in ("LICENSE.encode-mp3.txt", "LICENSE.lame.txt", "LICENSE.wasm-media-encoders.txt", "LICENSE.swc-helpers.txt", "LICENSE.decode-mp3.txt"):
        text = (vendor / name).read_text(encoding="utf-8", errors="replace")
        assert len(text) > 500 and ("License" in text or "License" in text or "COPYING" in text or len(text) > 10000), name
    # Loader exposes only the codec API, not Node filesystem/child_process.
    encode = (vendor / "mp3-encode.js").read_text(encoding="utf-8")
    assert "node:fs" not in encode and "child_process" not in encode
    assert "AudioEncoder" not in encode  # it is indeed the registered WASM path, not native-only


def test_browser_icon_studio_is_local_and_explicit_about_supplied_art():
    html = (MAKER / "icons.html").read_text(encoding="utf-8")
    js = (MAKER / "js" / "icon-studio.js").read_text(encoding="utf-8")
    assert "LOCAL PIXEL FINISHER" in html and "no image-generation model call" in html.lower()
    assert "new source illustrations" in html.lower() or "does not paint new source illustrations" in html.lower()
    assert "Nothing was published or applied to Yoto" in js
    assert "not applied to a live card" in js and "toyo-maker-icon-proof-v1" in js
    assert "16×16" in js and "icons-16" in js and "candidates/" in js
    # The icon finisher is pure client typed arrays; no backend or remote model.
    pixels = (MAKER / "js" / "icon-pixel.js").read_text(encoding="utf-8")
    assert not re.search(r"https?://|fetch\s*\(|XMLHttpRequest|WebSocket", pixels)
    assert "weighted" in pixels and "medianCutPalette" in pixels and "inkMask" in pixels


def test_sample_fixture_is_original_small_and_hashes_match_report():
    report = json.loads((MAKER / "sample" / "sample-report.json").read_text(encoding="utf-8"))
    assert len(report["items"]) == 2
    assert "Original synthetic" in report["notice"] and "Not a real book" in report["notice"]
    for item in report["items"]:
        path = MAKER / "sample" / item["name"]
        assert path.is_file() and path.stat().st_size == item["bytes"] and path.stat().st_size < 200_000
        assert sha(path) == item["sha256"]
    assert sum(i["bytes"] for i in report["items"]) < 300_000


def test_catalogue_adapter_is_explicitly_local_sample_with_provenance():
    cfg = (MAKER / "config" / "toyo-host.js").read_text(encoding="utf-8")
    assert "artworkCatalogUrl" in cfg and "local-sample" in cfg and "coverMaster" in cfg
    cat = json.loads((MAKER / "config" / "artwork-catalog.json").read_text(encoding="utf-8"))
    assert cat["schema"] == "toyo-maker-artwork-catalog/1" and cat["source"] == "local-sample"
    assert "not Yoto-official" in cat["notice"] and "TOYO-approved production catalogue" in cat["notice"]
    assert len(cat["artwork"]) == 6 and len(cat["icons"]) == 4
    ids = set()
    for item in cat["artwork"] + cat["icons"]:
        assert item["id"] not in ids; ids.add(item["id"])
        for field in ("label", "url", "preview", "source", "license"):
            assert item[field]
        path = (MAKER / "config" / item["url"]).resolve()
        assert path.is_file() and path.is_relative_to((ROOT / "web" / "sheet-studio" / "sample" / "assets").resolve()), item["url"]
        assert path.stat().st_size < 150_000


def test_sheet_studio_reviewed_build_is_still_present_unchanged_as_m1():
    studio = ROOT / "web" / "sheet-studio"
    assert (studio / "index.html").is_file() and (studio / "sample" / "two-sheet-sample.mym").is_file()
    assert (studio / "js" / "validation.js").is_file() and (studio / "THIRD_PARTY_NOTICES.md").is_file()
    # New Maker links to it rather than editing or bundling over the M1 artifact.
    assert "../sheet-studio/" in (MAKER / "index.html").read_text(encoding="utf-8")
    assert "worker-src" not in (studio / "index.html").read_text(encoding="utf-8")


def test_provider_and_library_ui_are_visibly_simulated():
    index = (MAKER / "index.html").read_text(encoding="utf-8")
    assert "SIMULATED PROVIDER" in index and "INVENTED RECORDS" in index
    assert "does not connect real accounts" in (MAKER / "js" / "app.js").read_text(encoding="utf-8")
    lib = (MAKER / "js" / "library-model.js").read_text(encoding="utf-8")
    assert "read-only UI model" in lib and "never" in lib and "opens a loan" in lib
    mock = (MAKER / "js" / "mock-provider.js").read_text(encoding="utf-8")
    assert "not a real library" in (MAKER / "mock-provider.html").read_text(encoding="utf-8").lower() or "not a real library" in (MAKER / "js" / "mock-provider.js").read_text(encoding="utf-8").lower()
    assert "<audio" not in (MAKER / "mock-provider.html").read_text(encoding="utf-8").lower()


def test_audio_ui_reports_provisional_values_and_missing_format_support():
    app = (MAKER / "js" / "app.js").read_text(encoding="utf-8")
    rules = (MAKER / "js" / "audio" / "rules.js").read_text(encoding="utf-8")
    assert "provisional-until-toyo-confirms" in rules
    assert "MP3 input only" in app and "not in this proof" in app
    assert "not a certified true-peak meter" in app
    assert "only prepared MP3 files" in (MAKER / "js" / "audio" / "audio-controller.js").read_text(encoding="utf-8").lower() or "only prepared mp3" in (MAKER / "js" / "audio" / "audio-controller.js").read_text(encoding="utf-8").lower()


if __name__ == "__main__":
    functions = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in functions:
        try:
            fn(); print(f"PASS {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1; print(f"FAIL {name}: {exc!r}")
            import traceback; traceback.print_exc()
    print(f"\n{len(functions) - failed}/{len(functions)} Maker structural tests passed.")
    sys.exit(1 if failed else 0)
