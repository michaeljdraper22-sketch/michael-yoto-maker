"""Build static/review packages and hashes for the TOYO Maker browser proof.

Uses only the Python standard library. Member media, runtime folders,
credentials, unrelated desktop-app data and existing deliverables are never
included. The only audio in the package is the original synthetic sample.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "deliverables" / "toyo-maker"
PREFIX = "toyo-maker"
FIXED_DATE = (2026, 12, 30, 0, 0, 0)

LAUNCHER = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TOYO Maker — browser proof</title><link rel="icon" href="maker/favicon.svg" type="image/svg+xml"><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#13212d;color:#f7f3e8;font-family:"Segoe UI",system-ui,sans-serif}.card{max-width:590px;margin:24px;padding:40px;background:#fffdf8;color:#13212d;border-radius:22px;box-shadow:0 25px 70px rgba(0,0,0,.3)}small{font-weight:800;letter-spacing:.14em;color:#176b5b}h1{font:500 44px/1.08 Georgia,serif;margin:12px 0}p{color:#314554;line-height:1.65}a{display:inline-block;margin:12px 9px 0 0;padding:12px 18px;border-radius:11px;background:#13212d;color:#fff;text-decoration:none;font-weight:700}a.secondary{background:#ffc857;color:#13212d}</style></head><body><div class="card"><small>STATIC REVIEW BUILD</small><h1>TOYO Maker</h1><p>Browser-only proof of local audiobook preparation, cover design, simulated publishing, connected-library states and the original Sheet Studio. No Python server, FFmpeg install or account is needed to open it. Everything local is labelled; account-bound steps are simulated until TOYO connects its own services.</p><p>Serve this folder from a static Cloudflare host. For a nested mount, keep <code>maker/</code> and <code>sheet-studio/</code> together so their relative links work.</p><a href="maker/index.html">Open TOYO Maker →</a><a class="secondary" href="sheet-studio/index.html">Open Sheet Studio</a></div></body></html>
"""


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_bytes(z: zipfile.ZipFile, name: str, data: bytes, compress=zipfile.ZIP_DEFLATED):
    info = zipfile.ZipInfo(name, FIXED_DATE)
    info.external_attr = 0o100644 << 16
    info.compress_type = compress
    z.writestr(info, data, compress_type=compress, compresslevel=9 if compress == zipfile.ZIP_DEFLATED else None)


def add_file(z: zipfile.ZipFile, arcname: str, path: Path, stored_suffixes=(".mp3", ".jpg", ".jpeg", ".png", ".zip", ".woff2")):
    compress = zipfile.ZIP_STORED if path.suffix.lower() in stored_suffixes else zipfile.ZIP_DEFLATED
    info = zipfile.ZipInfo(arcname, FIXED_DATE)
    info.external_attr = 0o100644 << 16
    info.compress_type = compress
    z.writestr(info, path.read_bytes(), compress_type=compress, compresslevel=9 if compress == zipfile.ZIP_DEFLATED else None)
    return path.stat().st_size


def collect_tree(base: Path, include=None):
    files = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        if include and not include(rel):
            continue
        if any(part in {"__pycache__", "node_modules", ".git"} for part in p.parts):
            continue
        files.append((rel, p))
    return files


def build(outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    static_zip = outdir / "TOYO-Maker-browser-proof-static.zip"
    review_zip = outdir / "TOYO-Maker-review-bundle.zip"
    manifest = {"schema": "toyo-maker-package-manifest/1", "builtAt": "2026-12-30T00:00:00Z", "note": "Synthetic/software files only. No runtime, credentials, private media or unrelated desktop data are included.", "artifacts": {}}

    # ---- static runtime ZIP -------------------------------------------------
    static_entries = []
    with zipfile.ZipFile(static_zip, "w", allowZip64=True) as z:
        root = f"{PREFIX}/"
        add_bytes(z, root + "index.html", LAUNCHER.encode("utf-8"))
        static_entries.append(("index.html", len(LAUNCHER.encode("utf-8"))))
        for top, target in (("maker", ROOT / "web" / "maker"), ("sheet-studio", ROOT / "web" / "sheet-studio")):
            for rel, p in collect_tree(target):
                arc = f"{root}{top}/{rel}"
                add_file(z, arc, p)
                static_entries.append((f"{top}/{rel}", p.stat().st_size))
        readme = (f"""TOYO Maker browser proof — static review build

Open index.html from a static web server (not file://), or serve this folder.
No install, Python, FFmpeg, extension, account or network API is needed.

This bundle contains:
  maker/        audio preparation, cover studio, simulated publish and library screens
  sheet-studio/ the reviewed M1 standalone print studio, unchanged

TOYO deployment: serve maker/ and sheet-studio/ together under the chosen path.
No secret belongs in this bundle. All values in config/toyo-host.js are local samples.

This is software awaiting TOYO review. Live Yoto OAuth/uploads and approved library
APIs are not included; those screens are explicitly simulated. The cover master
720 x 1141 and audio limits are provisional proposals until TOYO confirms them.
See the separate review bundle and repository docs for measured evidence, open
decisions, provider contract and licences.
""").encode("utf-8")
        add_bytes(z, root + "README.txt", readme)
        static_entries.append(("README.txt", len(readme)))
    manifest["artifacts"]["staticZip"] = {"path": static_zip.name, "bytes": static_zip.stat().st_size, "sha256": sha256_file(static_zip), "entry": f"{PREFIX}/index.html", "files": len(static_entries), "largestFileBytes": max(n for _, n in static_entries), "uncompressedBytes": sum(n for _, n in static_entries), "maxFileUnder25MiB": max(n for _, n in static_entries) < 25 * 1024 * 1024}

    # ---- review bundle ------------------------------------------------------
    docs = [
        "TOYO-MAKER-COMPLETE-PLAN.md", "TOYO-MAKER-PLAN.md",
        "docs/TOYO-MAKER-DIRECTION.md", "docs/TOYO-MAKER-STATUS.md", "docs/TOYO-MAKER-DECISIONS.md",
        "docs/TOYO-MAKER-M2-AUDIO-PROOF.md", "docs/TOYO-MAKER-REAL-CARD-TEST.md", "docs/TOYO-MAKER-PROVIDER-CONTRACT.md",
        "docs/SHEET-STUDIO-WEB-M1.md", "LICENSE", "README.md",
    ]
    with zipfile.ZipFile(review_zip, "w", allowZip64=True) as z:
        rroot = f"{PREFIX}-review/"
        start = """TOYO Maker — review bundle
===========================

Start with docs/TOYO-MAKER-STATUS.md (where everything stands and what TOYO owns)
then docs/TOYO-MAKER-M2-AUDIO-PROOF.md (what was measured, on which machine/browser).

The static/ folder is the same standalone ZIP handed off separately. Unzip it or
serve it from any static host to review the browser-only build. No credentials or
member recordings are included. All audio and artwork are original synthetic samples.

Account-bound publishing and library views are explicit local simulations. TOYO's
OAuth, live Yoto adapter, approved provider access, Cloudflare hosting and reviewer
acceptance remain external. No live integration is claimed.
"""
        add_bytes(z, rroot + "START-HERE.txt", start.encode("utf-8"))
        for rel in docs:
            src = ROOT / rel
            if src.is_file():
                add_file(z, rroot + rel.replace("\\", "/"), src)
        # Copy the exact static ZIP bytes; stored so reviewer archive isn't recompressed.
        add_bytes(z, rroot + "static/" + static_zip.name, static_zip.read_bytes(), zipfile.ZIP_STORED)
        # New source and tests (not the whole private/unrelated repo).
        for rel, p in collect_tree(ROOT / "web" / "maker"):
            add_file(z, rroot + "source/web/maker/" + rel, p)
        for rel, p in collect_tree(ROOT / "web" / "sheet-studio"):
            add_file(z, rroot + "source/web/sheet-studio/" + rel, p)
        new_names = ["toyo_audio_fixture.py", "toyo_audio_browser_proof.py", "test_toyo_browser_smoke.py", "test_toyo_maker.py", "test_toyo_rules.mjs", "test_toyo_dsp.mjs", "test_toyo_icons.mjs", "test_toyo_publish.mjs", "test_toyo_library.mjs", "test_toyo_zip.mjs", "package_toyo_maker.py"]
        for name in new_names:
            p = ROOT / "tests" / name
            if p.is_file(): add_file(z, rroot + "tests/" + name, p)
        wf = ROOT / ".github" / "workflows" / "toyo-maker-ci.yml"
        if wf.is_file(): add_file(z, rroot + ".github/workflows/toyo-maker-ci.yml", wf)
        # Evidence screenshots/report if collected in this working tree.
        evidence = ROOT / "web" / "maker-evidence"
        if evidence.is_dir():
            for rel, p in collect_tree(evidence):
                add_file(z, rroot + "evidence/" + rel, p)
    manifest["artifacts"]["reviewZip"] = {"path": review_zip.name, "bytes": review_zip.stat().st_size, "sha256": sha256_file(review_zip)}
    manifest_path = outdir / "TOYO-Maker-browser-proof-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    sums = []
    for p in (static_zip, review_zip, manifest_path):
        sums.append(f"{sha256_file(p)}  {p.name}")
    sums_path = outdir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(sums) + "\n", encoding="utf-8")
    return manifest, manifest_path, sums_path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--output", type=Path, default=DEFAULT_OUT); args = ap.parse_args()
    manifest, mp, sums = build(args.output.resolve())
    print(json.dumps(manifest, indent=2)); print(f"Manifest: {mp}\nChecksums: {sums}")


if __name__ == "__main__":
    main()
