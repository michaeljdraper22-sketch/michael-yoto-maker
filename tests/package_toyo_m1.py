"""Package the reviewed TOYO Maker milestone-1 tree into handoff archives.

Run after committing every tracked change:

    python tests/package_toyo_m1.py

Outputs are written to the git-ignored ``deliverables/`` directory. The script
refuses uncommitted changes in the handoff paths so the recorded revision is
meaningful; unrelated local edits are neither packaged nor modified. It uses
only the Python standard library and the local git executable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
STATIC_NAME = "TOYO-Maker-M1-Sheet-Studio-static.zip"
BUNDLE_NAME = "TOYO-Maker-M1-review-bundle.zip"
MANIFEST_NAME = "TOYO-Maker-M1-manifest.json"
SUMS_NAME = "SHA256SUMS.txt"
BUNDLE_ROOT = "TOYO-Maker-M1-review"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def zip_time(epoch: int) -> tuple[int, ...]:
    return datetime.fromtimestamp(epoch, timezone.utc).timetuple()[:6]


def add_bytes(archive: zipfile.ZipFile, name: str, data: bytes, when: tuple[int, ...]) -> None:
    """Write a regular file entry with a fixed timestamp so rebuilds are stable."""
    info = zipfile.ZipInfo(str(PurePosixPath(name)), date_time=when)
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


HANDOFF_PATHS = (
    "README.md",
    "TOYO-MAKER-PLAN.md",
    "docs/SHEET-STUDIO-WEB-M1.md",
    "docs/TOYO-MAKER-DIRECTION.md",
    "tests/sheet_studio_sample_generator.py",
    "tests/test_sheet_studio_validation.mjs",
    "tests/test_sheet_studio_browser.py",
    "tests/package_toyo_m1.py",
    "web/sheet-studio",
    "web/sheet-studio-evidence",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "deliverables"), help="directory for the generated downloads")
    args = parser.parse_args()
    out = Path(args.output).resolve()

    # Only the handoff paths must be committed. This avoids refusing to package
    # because an unrelated part of the repository has concurrent local edits;
    # those edits are neither packaged nor modified.
    dirty = git("status", "--porcelain", "--untracked-files=no", "--", *HANDOFF_PATHS)
    if dirty:
        raise SystemExit("Commit handoff changes before packaging so the revision pins them:\n" + dirty)
    branch = git("branch", "--show-current") or "(detached)"
    revision = git("rev-parse", "HEAD")
    try:
        base = git("rev-parse", "HEAD^")
    except subprocess.CalledProcessError:
        base = ""
    commit_epoch = int(git("show", "-s", "--format=%ct", "HEAD"))
    when = zip_time(commit_epoch)
    generated = iso_now()
    out.mkdir(parents=True, exist_ok=True)

    studio = ROOT / "web" / "sheet-studio"
    runtime = sorted((p for p in studio.rglob("*") if p.is_file()), key=lambda p: p.relative_to(studio).as_posix())
    if not runtime:
        raise SystemExit("No runtime files found under web/sheet-studio")
    runtime_rows = []
    static_path = out / STATIC_NAME
    with zipfile.ZipFile(static_path, "w", allowZip64=True) as archive:
        for path in runtime:
            rel = path.relative_to(studio).as_posix()
            data = path.read_bytes()
            add_bytes(archive, "tools/maker/" + rel, data, when)
            runtime_rows.append({"path": rel, "bytes": len(data), "sha256": sha256(data)})
        if archive.testzip() is not None:
            raise SystemExit("Static archive integrity check failed")

    evidence_dir = ROOT / "web" / "sheet-studio-evidence"
    evidence_path = evidence_dir / "browser-report.json"
    report = json.loads(evidence_path.read_text(encoding="utf-8"))
    if report.get("result") != "passed" or report.get("errors"):
        raise SystemExit("The latest browser evidence is not a clean passed report; rerun it before packaging")
    evidence_files = sorted((p for p in evidence_dir.iterdir() if p.is_file()), key=lambda p: p.name)
    if not evidence_files or evidence_path not in evidence_files:
        raise SystemExit("Browser evidence is incomplete")
    largest = max(runtime_rows, key=lambda row: row["bytes"])

    static_bytes = static_path.read_bytes()
    manifest = {
        "schema": "toyo-maker-m1-handoff.v1",
        "title": "TOYO Maker milestone 1 — standalone Sheet Studio",
        "status": "Ready for TOYO review; not yet accepted by TOYO. Physical print calibration is outstanding.",
        "generatedAt": generated,
        "branch": branch,
        "revision": revision,
        "baseRevision": base,
        "briefRevisionReviewed": "dff7d0d",
        "sourceRepository": "https://github.com/michaeljdraper22-sketch/michael-yoto-maker",
        "license": "MIT",
        "staticArchive": {
            "file": STATIC_NAME,
            "bytes": len(static_bytes),
            "sha256": sha256(static_bytes),
            "topLevelMount": "tools/maker/",
            "fileCount": len(runtime_rows),
            "uncompressedBytes": sum(row["bytes"] for row in runtime_rows),
            "largestFile": {"path": largest["path"], "bytes": largest["bytes"]},
            "files": runtime_rows,
        },
        "evidence": {
            "report": "web/sheet-studio-evidence/browser-report.json",
            "result": report["result"],
            "startedAt": report["startedAt"],
            "finishedAt": report["finishedAt"],
            "checks": len(report.get("checks", {})),
            "artifactsListed": len(report.get("artifacts", [])),
            "filesInEvidenceDirectory": len(evidence_files),
            "browserErrors": report.get("errors", []),
            "physicalPrint": report.get("printMeasurements", {}).get("physicalCheck", {}).get("status", "not recorded"),
        },
        "reviewBundle": {"file": BUNDLE_NAME, "topLevelDirectory": BUNDLE_ROOT + "/", "sha256": None, "bytes": None},
    }

    # The review bundle mirrors the relevant repository paths so links in the
    # report resolve after extraction, and also carries a directly serveable
    # tools/maker/ copy.
    entries: dict[str, bytes] = {}
    for path in runtime:
        rel = path.relative_to(ROOT).as_posix()
        data = path.read_bytes()
        entries[f"{BUNDLE_ROOT}/{rel}"] = data
        entries[f"{BUNDLE_ROOT}/tools/maker/{path.relative_to(studio).as_posix()}"] = data
    for rel in (
        "README.md",
        "LICENSE",
        "TOYO-MAKER-PLAN.md",
        "docs/SHEET-STUDIO-WEB-M1.md",
        "docs/TOYO-MAKER-DIRECTION.md",
        "tests/sheet_studio_sample_generator.py",
        "tests/test_sheet_studio_validation.mjs",
        "tests/test_sheet_studio_browser.py",
        "tests/package_toyo_m1.py",
    ):
        entries[f"{BUNDLE_ROOT}/{rel}"] = (ROOT / rel).read_bytes()
    for path in evidence_files:
        entries[f"{BUNDLE_ROOT}/web/sheet-studio-evidence/{path.name}"] = path.read_bytes()
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    entries[f"{BUNDLE_ROOT}/MANIFEST.json"] = manifest_bytes
    checksum_lines = "".join(f"{sha256(data)}  {name[len(BUNDLE_ROOT) + 1:]}\n" for name, data in sorted(entries.items()))
    entries[f"{BUNDLE_ROOT}/SHA256SUMS.txt"] = checksum_lines.encode("utf-8")

    bundle_path = out / BUNDLE_NAME
    with zipfile.ZipFile(bundle_path, "w", allowZip64=True) as archive:
        for name in sorted(entries):
            add_bytes(archive, name, entries[name], when)
        if archive.testzip() is not None:
            raise SystemExit("Review bundle integrity check failed")
    bundle_bytes = bundle_path.read_bytes()
    manifest["reviewBundle"].update({"bytes": len(bundle_bytes), "sha256": sha256(bundle_bytes)})
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    manifest_path = out / MANIFEST_NAME
    manifest_path.write_bytes(manifest_bytes)
    sums = "".join(
        f"{sha256(path.read_bytes())}  {path.name}\n"
        for path in (static_path, bundle_path, manifest_path)
    )
    (out / SUMS_NAME).write_text(sums, encoding="utf-8", newline="\n")
    print(json.dumps({
        "ok": True,
        "revision": revision,
        "branch": branch,
        "staticZip": {"path": str(static_path), "bytes": len(static_bytes), "files": len(runtime_rows)},
        "reviewZip": {"path": str(bundle_path), "bytes": len(bundle_bytes), "files": len(entries)},
        "manifest": str(manifest_path),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
