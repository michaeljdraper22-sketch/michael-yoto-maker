"""Offline acceptance tests for Icon Lab (data, pixels, gates, lifecycle).

Run:  python tests\\test_iconlab.py
Uses only temporary folders and fake/local stub model endpoints.  No Yoto
request is made, no model weights are loaded and no real card is touched.
"""
from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import textwrap
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from PIL import Image, ImageDraw

from service import iconlab, iconlab_pixels, iconlab_worker


def png_bytes(size=(64, 64), seed=0, mode="RGB"):
    """A colourful test illustration with enough dark and warm regions."""
    w, h = size
    im = Image.new("RGB", size, (248, 194, 92) if seed % 2 else (38, 94, 150))
    d = ImageDraw.Draw(im)
    for i in range(8):
        x = (i * 37 + seed * 11) % max(1, w - 8)
        d.ellipse((x, (i * 19 + seed * 5) % max(1, h - 8), x + 21, (i * 19 + seed * 5) % max(1, h - 8) + 21),
                  fill=((240 - i * 13 + seed * 7) % 255, (92 + i * 17) % 255, (40 + i * 23 + seed) % 255))
    d.rectangle((w // 3, h // 3, w // 2, h // 2), fill=(16, 10, 8))
    if mode == "RGBA":
        im = im.convert("RGBA")
    out = io.BytesIO(); im.save(out, "PNG"); return out.getvalue()


def icon_bytes(color=(90, 40, 200, 255), size=(16, 16)):
    out = io.BytesIO()
    im = Image.new("RGBA", size, color)
    # Make it visibly unique but still a valid RGBA icon.
    ImageDraw.Draw(im).ellipse((3, 3, 12, 12), fill=(240, 180, 45, 255))
    im.save(out, "PNG"); return out.getvalue()


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


IDS = ["matilda-07", "matilda-11", "seuss-01", "seuss-10", "seuss-15", "seuss-16", "seuss-20"]


def build_fixture(base: Path):
    archive = base / "archive"; iconlib = base / "iconlib"
    for idx, iid in enumerate(IDS):
        raw = png_bytes((64, 64), idx)
        (archive / "raw").mkdir(parents=True, exist_ok=True)
        (archive / "raw" / (iid + ".png")).write_bytes(raw)
        note = {"seuss-16": "The Cat in the Hat. Original story.", "seuss-15": "The Cat in the Hat Comes Back. Sequel.",
                "seuss-20": "The Sneetches. Star-bellied cue.", "seuss-10": "How the Grinch Stole Christmas.","seuss-01": "ABC alphabet.",
                "matilda-11": "Bruce Bogtrotter and the Cake", "matilda-07": "Miss Honey"}.get(iid, iid)
        write_json(archive / "raw" / (iid + ".json"), {
            "item_id": iid, "prompt": "ARCHIVED PROMPT " + iid, "negative_prompt": "text, watermark", "seed": 100 + idx,
            "steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "denoise": 1.0,
            "model": "qwen-image-edit-2511-Q2_K.gguf", "lora": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
            "lora_strength": 1.0, "elapsed_s": 30.0, "timestamp": "2026-12-21T01:00:00-0500", "raw_size": [64, 64],
            "references": [str(archive / "references" / iid / "ref-01.jpg")],
            "brief": {"hero": "HERO " + iid, "must_show": "CUE " + iid, "layout": "Bold centred layout",
                      "palette": "Warm gold and teal", "extra": "Keep one hero", "note": note},
        })
        refp = archive / "references" / iid / "ref-01.jpg"
        refp.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 52), (120 + idx * 10, 90, 160)).save(refp, "JPEG")
        write_json(archive / "references" / iid / "meta.json", {"item_id": iid, "references": [{
            "kind": "Project film frame", "file": "ref-01.jpg", "original_file": "original-%s.jpg" % iid,
            "publisher": "local test", "note": "identity reference " + iid}]})
        (archive / "icons").mkdir(parents=True, exist_ok=True)
        archived_soft, _ = iconlab_pixels.render_candidate(Image.open(io.BytesIO(raw)).convert("RGBA"), 1, "classic")
        archived_soft.save(archive / "icons" / (iid + ".png"))
        (archive / "iterations" / iid).mkdir(parents=True, exist_ok=True)
        archived_soft.save(archive / "iterations" / iid / "soft-mid32.png")
        archived_crisp, _ = iconlab_pixels.render_candidate(Image.open(io.BytesIO(raw)).convert("RGBA"), 3, "classic")
        archived_crisp.save(archive / "iterations" / iid / "crisp-direct16.png")
        write_json(archive / "audit" / (iid + ".json"), {"verdict": "advisory-accept", "seen": "a test picture", "reason": "test only", "fix": "none", "ts": "now"})
    # Synthetic evidence sheet for the recovered Matilda-07 prototype: gray 800x200 with peach tile at x170,y30.
    sheet = Image.new("RGB", (800, 200), (225, 225, 225))
    px = sheet.load()
    for yy in range(30, 158):
        for xx in range(170, 298):
            px[xx, yy] = ((xx - 170) * 2 % 255, (yy - 30) * 2 % 255, 180)
    sheet_path = archive / "sheets" / "candidates" / "matilda07-prototype-vs-final.png"
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path)
    # Foundry baseline original snapshots for mapped tracks.
    mapping = {"matilda-07": ("matilda", 7, "Miss Honey"), "matilda-11": ("matilda", 11, "Bruce Bogtrotter and the Cake"),
               "seuss-01": ("dr.-seuss-24-stories", 1, "Dr. Seuss - ABC"),
               "seuss-10": ("dr.-seuss-24-stories", 11, "Dr. Seuss - How The Grinch Stole Christmas"),
               "seuss-15": ("dr.-seuss-24-stories", 16, "Dr. Seuss - The Cat in the Hat Comes Back"),
               "seuss-16": ("dr.-seuss-24-stories", 17, "Dr. Seuss - The Cat in the Hat"),
               "seuss-20": ("dr.-seuss-24-stories", 21, "Dr. Seuss - The Sneetches")}
    for iid, (job, track, title) in mapping.items():
        d = iconlib / "icons" / job; d.mkdir(parents=True, exist_ok=True)
        prefix = iid.split("-")[0]
        write_json(d / "picks.json", {str(track): {"title": title, "subject": "subject " + iid}})
        (d / ("track-%d.png" % track)).write_bytes(icon_bytes((20 + track * 3, 80, 160, 255)))
    return archive, iconlib


class Sandbox:
    def __init__(self, monkeypatch_popen=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="iconlab-test-")
        self.base = Path(self.tmp.name)
        self.archive, self.iconlib = build_fixture(self.base)
        self.store = self.base / "store"
        self._old = {k: os.environ.get(k) for k in ("ICONLAB_DATA", "ICONLAB_ARCHIVE", "ICONLAB_ICONLIB",
                                                       "ICONLAB_COMFY_ROOT", "ICONLAB_COMFY_PYTHON", "ICONLAB_COMFY_MAIN",
                                                       "ICONLAB_RESEARCH_ROOT", "ICONLAB_SAVED_JOBS",
                                                       "ICONLAB_IMAGE_ENGINE", "ICONLAB_H3_SIZE",
                                                       "ICONLAB_H3_MODEL_DIR", "ICONLAB_SDCPP_DIR",
                                                       "ICONLAB_SDCPP_SERVER", "ICONLAB_SDCPP_MAX_VRAM")}
        os.environ["ICONLAB_DATA"] = str(self.store)
        os.environ["ICONLAB_ARCHIVE"] = str(self.archive)
        os.environ["ICONLAB_ICONLIB"] = str(self.iconlib)
        # Offline tests must not accidentally pick up the model files installed
        # on this PC.  Individual worker tests point this at their fake root.
        os.environ["ICONLAB_COMFY_ROOT"] = str(self.base / "no-comfy-installed")
        os.environ["ICONLAB_H3_MODEL_DIR"] = str(self.base / "no-h3-models")
        os.environ["ICONLAB_SDCPP_DIR"] = str(self.base / "no-sdcpp-tools")
        os.environ.pop("ICONLAB_SDCPP_SERVER", None)
        os.environ.pop("ICONLAB_SDCPP_MAX_VRAM", None)
        os.environ.pop("ICONLAB_IMAGE_ENGINE", None)
        os.environ.pop("ICONLAB_H3_SIZE", None)
        # Optional saved-book intake is opt-in for the offline fixtures; tests
        # that exercise it point these at their own synthetic research tree.
        os.environ["ICONLAB_RESEARCH_ROOT"] = str(self.base / "no-saved-iconlib")
        os.environ["ICONLAB_SAVED_JOBS"] = str(self.base / "no-saved-jobs")
        self.saved = {}

    def patch(self, obj, name, value):
        self.saved.setdefault((obj, name), getattr(obj, name))
        setattr(obj, name, value)

    def restore(self):
        for (obj, name), value in reversed(list(self.saved.items())):
            setattr(obj, name, value)
        for k, v in self._old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        self.tmp.cleanup()


def with_sandbox(fn):
    def wrapper():
        box = Sandbox()
        try:
            fn(box)
        finally:
            box.restore()
    wrapper.__name__ = fn.__name__
    return wrapper


def raises(expected, fn, contains=""):
    try:
        fn()
    except expected as exc:
        if contains:
            assert contains.lower() in str(exc).lower(), (contains, str(exc))
        return exc
    raise AssertionError("expected %s" % getattr(expected, "__name__", expected))


@with_sandbox
def test_archive_import_phase0_ladder_and_immutability(box):
    original_raw = (box.archive / "raw" / "matilda-11.png").read_bytes()
    original_ref = (box.archive / "references" / "matilda-11" / "ref-01.jpg").read_bytes()
    # No process may be spawned by import/list/open in the main service path.
    def forbidden(*a, **k):
        raise AssertionError("normal project browsing must never spawn a process")
    box.patch(iconlab.subprocess, "Popen", forbidden)
    rows = iconlab.list_projects()
    assert len(rows) == len(IDS), [r["id"] for r in rows]
    assert not (box.store / "worker.pid").exists()
    assert "torch" not in sys.modules
    by = {r["id"]: r for r in rows}
    assert by["matilda-11"]["state"] == "sharpness_stages_ready"
    assert by["matilda-11"]["stateLabel"] == "Pixel sharpness stages ready"
    assert by["seuss-10"]["state"] == "keep_original"
    assert by["seuss-01"]["state"] == "sharpness_stages_ready" and by["seuss-01"]["priorDecision"] is None
    abc = iconlab.get_project("seuss-01", ensure_legacy=False)
    assert abc["finalDecision"] is None and abc["state"] not in ("not_chosen", "keep_original")
    assert len(abc["qualityNotes"]) == 1 and abc["qualityNotes"][0]["sentiment"] == "positive"
    assert "not a project decision" in abc["qualityNotes"][0]["note"]
    assert by["seuss-16"]["replaceAuthorized"] is True and by["seuss-20"]["replaceAuthorized"] is True
    assert by["seuss-15"]["replaceAuthorized"] is False  # Comes Back is NOT The Cat in the Hat
    assert by["matilda-07"]["replaceAuthorized"] is False
    p11 = iconlab.get_project("matilda-11")
    assert p11["state"] == "sharpness_stages_ready"
    assert len(p11["candidates"]) == 10
    pairs = {(c["stage"], c["palette"]) for c in p11["candidates"] if c["kind"] == "ladder"}
    assert pairs == {(s, p) for s in (1, 2, 3, 4) for p in ("classic", "vivid")}, pairs
    byid = {c["id"]: c for c in p11["candidates"]}
    default = [c for c in p11["candidates"] if c["defaultAnchor"]]
    assert len(default) == 1 and default[0]["id"] == "raw-archive--s3-classic"
    assert isinstance(byid["raw-archive--s4-classic"]["warnings"], list)
    for key in ("raw-archive--legacy-crisp", "raw-archive--legacy-final"):
        assert key in byid and byid[key]["legacy"] is True
    assert any(n["kind"] == "curator-regression" for n in byid["raw-archive--s3-classic"]["qcNotices"])
    assert not byid["raw-archive--s3-classic"].get("veto")
    # Classic crisp/soft are pixel-for-pixel faithful to the archived finisher outputs.
    for gen, arch in (("raw-archive--s3-classic", "crisp-direct16.png"), ("raw-archive--s1-classic", "soft-mid32.png")):
        got = IconFile(box.store / "projects" / "matilda-11" / byid[gen]["file"])
        want = IconFile(box.archive / "iterations" / "matilda-11" / arch)
        assert got == want, (gen, "differs from archived recipe")
    assert (box.store / "projects" / "matilda-11" / "raws" / "raw-archive.png").read_bytes() == original_raw
    assert (box.archive / "raw" / "matilda-11.png").read_bytes() == original_raw
    assert (box.store / "projects" / "matilda-11" / "references" / "src-01" / "original.jpg").read_bytes() == original_ref
    assert p11["references"][0]["origin"] == "project-real-source" and p11["references"][0]["importance"] == "must_use"
    assert p11["original"]["sha256"] == iconlab._sha((box.iconlib / "icons" / "matilda" / "track-11.png").read_bytes())
    assert p11["original"]["kind"] == "foundry-baseline-snapshot"
    p07 = iconlab.get_project("matilda-07")
    proto = [c for c in p07["candidates"] if c["kind"] == "prototype"]
    assert len(proto) == 1 and proto[0]["id"] == "raw-archive--prototype-pre24box16"
    assert proto[0]["sha256"] != next(c["sha256"] for c in p07["candidates"] if c["id"].endswith("--legacy-final"))
    assert p07["qcFlags"] and p07["qcFlags"][0]["kind"] == "prototype-unresolved"
    p16 = iconlab.get_project("seuss-16")
    assert p16["title"] == "The Cat in the Hat" and p16["library"]["iconlibTrack"] == 17
    p15 = iconlab.get_project("seuss-15")
    assert p15["title"] == "The Cat in the Hat Comes Back" and not p15["replaceAuthorized"]
    # Re-opening and listing never re-imports or overwrites a completed project.
    before = (box.store / "projects" / "matilda-11" / "project.json").read_bytes()
    assert len(iconlab.list_projects()) == len(IDS)
    (box.store / ".archive-import-v1.json").unlink()
    iconlab.list_projects()
    assert (box.store / "projects" / "matilda-11" / "project.json").read_bytes() == before


def IconFile(path: Path):
    with Image.open(path) as im:
        im.load(); return im.convert("RGBA").tobytes()


@with_sandbox
def test_pixel_ladder_crop_variants_and_human_checks(box):
    iconlab.get_project("matilda-11")
    before = {c["id"]: c["sha256"] for c in iconlab._load_project("matilda-11")["candidates"]}
    out = iconlab.generate_ladder("matilda-11", {"rawId": "raw-archive", "cropBox": [0.1, 0.1, 0.9, 0.9]})
    assert out["ok"] and out["added"] == 8, out
    p = iconlab._load_project("matilda-11")
    assert len(p["candidates"]) == 18
    crop = [c for c in p["candidates"] if c.get("cropLabel", "").startswith("Crop ")]
    assert len(crop) == 8 and all(c["cropBox"] == [6, 6, 58, 58] for c in crop), [(c.get("cropBox"), c.get("cropLabel")) for c in crop]
    for old_id, old_sha in before.items():
        assert next(c for c in p["candidates"] if c["id"] == old_id)["sha256"] == old_sha
    # Re-requesting the same variant is idempotent; it never overwrites.
    out2 = iconlab.generate_ladder("matilda-11", {"rawId": "raw-archive", "cropBox": [0.1, 0.1, 0.9, 0.9]})
    assert out2["added"] == 0 and len(iconlab._load_project("matilda-11")["candidates"]) == 18
    raises(iconlab.IconLabError, lambda: iconlab.generate_ladder("matilda-11", {"rawId": "raw-archive", "cropBox": [0.9, 0.9, 0.1, 0.1]}), "crop")
    # Every generated file is an exact-size RGBA PNG and actual opaque colours never exceed requested.
    root = box.store / "projects" / "matilda-11"
    for c in crop:
        with Image.open(root / c["file"]) as im:
            assert im.format == "PNG" and im.size == (16, 16) and im.mode == "RGBA"
        assert c["requestedColours"] == 16 and 1 <= c["opaqueColours"] <= 16
    # Human check labels persist independently of picking; they are never an automatic veto.
    cid = "raw-archive--s1-classic"
    p = iconlab.update_candidate("matilda-11", cid, {"checks": {"eyes_present": False, "face_reads": True}, "note": "softer face"})
    c = next(c for c in p["candidates"] if c["id"] == cid)
    assert c["humanChecks"]["eyes_present"] is False and c["humanChecks"]["face_reads"] is True
    assert c["humanChecks"]["key_prop_present"] is None and c["note"] == "softer face"
    assert p["winner"] is None and p["state"] == "sharpness_stages_ready"
    # Pixel palette properties + over-dark warning on a controlled sample.
    raw = Image.open(io.BytesIO(png_bytes((128, 128), 2))).convert("RGBA")
    hashes = set()
    for stage in (1, 2, 3, 4):
        for pal in ("classic", "vivid"):
            icon, info = iconlab_pixels.render_candidate(raw, stage, pal)
            assert icon.size == (16, 16) and icon.mode == "RGBA"
            assert 1 <= info["opaqueColours"] <= info["requestedColours"] == 16
            assert 1 <= info["paletteUsed"] <= 16
            hashes.add(icon.tobytes())
    assert len(hashes) > 4, "stages/palettes should produce genuinely different outputs"
    classic, ci = iconlab_pixels.render_candidate(raw, 4, "classic")
    base, bi = iconlab_pixels.render_candidate(raw, 3, "classic")
    assert iconlab_pixels.over_dark_warning(ci, bi)  # heavily dark synthetic art triggers the warning
    raises(ValueError, lambda: iconlab_pixels.render_candidate(raw, 0), "stage")
    raises(ValueError, lambda: iconlab_pixels.render_candidate(raw, 3, "neon"), "palette")


@with_sandbox
def test_references_upload_validation_tags_focus_order_and_removal(box):
    p = iconlab.get_project("seuss-16")
    before_real = len(p["references"])
    raw = png_bytes((70, 50), 3)
    res = iconlab.add_reference("seuss-16", raw, "My Cat & Hat.png", role="character_likeness", importance="inspiration_only", note="blue fur?")
    r1 = res["reference"]
    assert r1["id"] == "up-0001" and r1["origin"] == "user-upload" and r1["sha256"] == iconlab._sha(raw)
    assert r1["dimensions"] == [70, 50] and r1["filename"] == "My Cat & Hat.png" and r1["uploadedAt"]
    stored1 = box.store / "projects" / "seuss-16" / r1["file"]
    assert stored1.read_bytes() == raw, "upload bytes must be stored unmodified"
    assert res["project"]["library"]["source"] == "archive-round2"
    # A readable JPEG is accepted, and both groups remain visibly separate.
    jb = io.BytesIO(); Image.new("RGB", (33, 44), (210, 140, 40)).save(jb, "JPEG")
    r2 = iconlab.add_reference("seuss-16", jb.getvalue(), "pose.jpg", role="pose_composition", importance="must_use")["reference"]
    p = iconlab._load_project("seuss-16")
    assert len([r for r in p["references"] if r["origin"] == "project-real-source"]) == before_real
    assert len([r for r in p["references"] if r["origin"] == "user-upload"]) == 2
    # Invalid/unreadable input is a concrete error and creates no reference/asset/file.
    before_count = len(p["references"])
    err = raises(iconlab.IconLabError, lambda: iconlab.add_reference("seuss-16", b"not an image", "broken picture.png"), "not a readable image")
    assert err.status == 415 and "broken picture.png" in str(err)
    raises(iconlab.IconLabError, lambda: iconlab.add_reference("seuss-16", b"", "empty.png"), "empty")
    raises(iconlab.IconLabError, lambda: iconlab.add_reference("seuss-16", b"x" * (iconlab.MAX_REFERENCE_BYTES + 1), "huge.png"), "20 MB")
    assert len(iconlab._load_project("seuss-16")["references"]) == before_count
    assert not (box.store / "projects" / "seuss-16" / "references" / "up-0002" / "original.png").exists()
    # Tags, note, crop/focus all persist.
    p = iconlab.update_reference("seuss-16", r1["id"], {"role": "prop", "importance": "must_use", "note": "Use the red bow tie only", "focus": {"x": 0.25, "y": 0.6, "size": 0.5}})
    r = next(x for x in p["references"] if x["id"] == r1["id"])
    assert r["role"] == "prop" and r["importance"] == "must_use" and r["note"].startswith("Use the red") and r["focus"] == {"x": .25, "y": .6, "size": .5}
    # Reorder changes active order, with the real source distinct from user uploads.
    order_before = [x["id"] for x in sorted(p["references"], key=lambda x: x["order"])]
    new_order = list(reversed(order_before))
    p = iconlab.reorder_references("seuss-16", {"ids": new_order})
    assert [x["id"] for x in sorted(p["references"], key=lambda x: x["order"])] == new_order
    raises(iconlab.IconLabError, lambda: iconlab.reorder_references("seuss-16", {"ids": ["nope"]}), "unknown")
    # Remove/pause is soft: file, hash, notes survive and restore works.
    p = iconlab.update_reference("seuss-16", r1["id"], {"active": False})
    r = next(x for x in p["references"] if x["id"] == r1["id"])
    assert r["active"] is False and r.get("removedAt") and stored1.read_bytes() == raw
    p = iconlab.update_reference("seuss-16", r1["id"], {"active": True})
    assert next(x for x in p["references"] if x["id"] == r1["id"])["active"] is True
    # Direct API shape: asset marker resolves within the project only.
    marker = iconlab.dispatch("GET", "/api/iconlab/projects/seuss-16/asset/" + r1["id"])
    assert marker["mime"] == "image/png" and marker["__file__"] == stored1
    err = raises(iconlab.IconLabError, lambda: iconlab.asset_path("seuss-16", "../../etc/passwd"))
    assert err.status == 404


@with_sandbox
def test_raw_feedback_winner_history_and_keep_original(box):
    p = iconlab.get_project("matilda-11")
    rid = "raw-archive"
    p = iconlab.patch_raw("matilda-11", rid, {"feedback": "Keep the face", "mark": "favourite"})
    p = iconlab.patch_raw("matilda-11", rid, {"feedback": "Stronger eyes; keep the cake", "mark": "maybe"})
    r = next(x for x in p["raws"] if x["id"] == rid)
    assert r["feedback"] == "Stronger eyes; keep the cake" and r["mark"] == "maybe"
    assert [h["text"] for h in r["feedbackHistory"]] == ["Keep the face", "Stronger eyes; keep the cake"]
    assert [h["mark"] for h in r["markHistory"]] == ["favourite", "maybe"]
    # Choosing a winner never relies on audit verdict/checks and never removes candidates.
    p = iconlab.choose_winner("matilda-11", {"candidateId": "raw-archive--s3-classic"})
    assert p["state"] == "winner_chosen" and p["winner"]["candidateId"] == "raw-archive--s3-classic"
    assert len(p["candidates"]) == 10 and p["approval"] is None
    old_winner = p["winner"]["candidateId"]
    p = iconlab.choose_winner("matilda-11", {"candidateId": "raw-archive--s3-vivid"})
    assert p["winner"]["candidateId"] == "raw-archive--s3-vivid"
    assert p["winnerHistory"][0]["candidateId"] == old_winner and p["winnerHistory"][0]["replacedAt"]
    assert len(p["candidates"]) == 10 and all((box.store / "projects" / "matilda-11" / c["file"]).is_file() for c in p["candidates"])
    # A final keep-original decision is recorded with a positive reason and keeps the art/winner.
    p = iconlab.record_decision("matilda-11", {"kind": "keep_original", "reason": "Loved it, but keep original for now"})
    assert p["state"] == "keep_original" and p["finalDecision"]["kind"] == "keep_original" and p["winner"]["candidateId"] == "raw-archive--s3-vivid"
    p = iconlab.reopen_project("matilda-11")
    assert p["state"] == "winner_chosen" and p["finalDecision"] is None
    raises(iconlab.IconLabError, lambda: iconlab.record_decision("matilda-11", {"kind": "not_chosen", "reason": "Strong result, personal preference"}), "Praise belongs in notes")
    assert iconlab._load_project("matilda-11")["finalDecision"] is None
    raises(iconlab.IconLabError, lambda: iconlab.record_decision("matilda-11", {"kind": "blocked", "reason": ""}), "missing")
    raises(iconlab.IconLabError, lambda: iconlab.choose_winner("matilda-11", {"candidateId": "not-a-candidate"}), "not one")
    # Explicit raw gate: a newly generated raw is NOT shortlisted or pixelised automatically.
    p = iconlab.create_project({"title": "Blank Test", "collection": "Local"})
    assert p["state"] == "needs_brief_references"
    raw = png_bytes((80, 80), 8)
    d = box.store / "projects" / p["id"]
    (d / "raws").mkdir(parents=True, exist_ok=True); (d / "raws" / "raw-new-A.png").write_bytes(raw)
    def add_raw(proj):
        proj["raws"].append({"id": "raw-new-A", "slot": "A", "round": 1, "version": 1, "label": "A · Round 1 · v1", "origin": "generated-starter",
                             "file": "raws/raw-new-A.png", "sha256": iconlab._sha(raw), "shortlisted": False, "mark": "", "feedback": ""})
        proj["assets"]["raw-new-A"] = {"file": "raws/raw-new-A.png", "mime": "image/png"}
        proj["state"] = iconlab._derive_state(proj)
    iconlab._mutate_project(p["id"], add_raw)
    p = iconlab.get_project(p["id"])
    assert len(p["candidates"]) == 0 and p["state"] == "starters_ready"
    p = iconlab.patch_raw(p["id"], "raw-new-A", {"mark": "reject"})
    raises(iconlab.IconLabError, lambda: iconlab.shortlist_raw(p["id"], "raw-new-A", {"confirm": True}), "marked reject")
    p = iconlab.patch_raw(p["id"], "raw-new-A", {"mark": "favourite"})
    p = iconlab.shortlist_raw(p["id"], "raw-new-A", {"confirm": True})
    assert len(p["candidates"]) == 8 and p["state"] == "sharpness_stages_ready"


@with_sandbox
def test_exact_binding_explicit_approval_apply_and_rollback_with_fake_yoto(box):
    from service import yotolib
    original = icon_bytes((52, 110, 180, 255))
    new_card_id = "AbC12"
    chapter_bad = {"key": "ch-1-15", "title": "Dr. Seuss - The Cat in the Hat Comes Back", "icon": "yoto:#old15"}
    chapter_good = {"key": "ch-1-16", "title": "Dr. Seuss - The Cat in the Hat", "tracks": [{"key": "tr-1-16", "display": {"icon16x16": "yoto:#old16"}}], "display": {"icon16x16": "yoto:#old16"}}
    live_raw = {"cardId": new_card_id, "title": "Dr. Seuss Favourites", "content": {"chapters": [
        {"key": "ch-1-15", "title": chapter_bad["title"], "display": {"icon16x16": "yoto:#old15"}, "tracks": [{"key": "tr-1-15", "display": {"icon16x16": "yoto:#old15"}}]},
        {"key": "ch-1-16", "title": chapter_good["title"], "display": {"icon16x16": "yoto:#old16"}, "tracks": [{"key": "tr-1-16", "display": {"icon16x16": "yoto:#old16"}}]},
    ]}, "metadata": {"authors": ["Dr. Seuss"], "private": "local backup only"}}
    calls = {"icon_bytes": 0, "set_icon": 0, "write": 0, "written": []}
    box.patch(yotolib, "get_card", lambda cid: {"card": {"cardId": cid, "title": "Dr. Seuss Favourites"}, "chapters": [
        {"key": "ch-1-15", "title": chapter_bad["title"], "tracks": 1, "icon": "yoto:#old15", "iconUrl": ""},
        {"key": "ch-1-16", "title": chapter_good["title"], "tracks": 1, "icon": "yoto:#old16", "iconUrl": ""}]})
    box.patch(yotolib, "icon_bytes", lambda ref: (calls.__setitem__("icon_bytes", calls["icon_bytes"] + 1) or original))
    box.patch(yotolib, "_raw_card", lambda cid: copy.deepcopy(live_raw))
    box.patch(yotolib, "_client", lambda: object())
    def fake_write(raw, client):
        calls["write"] += 1; calls["written"].append(copy.deepcopy(raw))
        # Reflect the restored fields only, like a real library write.
        for ch in raw["content"]["chapters"]:
            for target in live_raw["content"]["chapters"]:
                if ch["key"] == target["key"]:
                    target["display"] = copy.deepcopy(ch.get("display") or {})
                    for tr, ltr in zip(ch.get("tracks") or [], target.get("tracks") or []):
                        ltr["display"] = copy.deepcopy(tr.get("display") or {})
    def fake_set_icon(card_id, chapter_key, data):
        calls["set_icon"] += 1; calls["uploaded"] = data
        assert card_id == new_card_id and chapter_key == "ch-1-16"
        ch = next(c for c in live_raw["content"]["chapters"] if c["key"] == chapter_key)
        ch["display"]["icon16x16"] = "yoto:#freshnew"
        for tr in ch["tracks"]: tr["display"]["icon16x16"] = "yoto:#freshnew"
        return {"card": {"cardId": card_id}, "chapters": [{"key": chapter_key, "title": ch["title"], "icon": "yoto:#freshnew"}]}
    box.patch(yotolib, "_write", fake_write)
    box.patch(yotolib, "set_icon", fake_set_icon)
    p16 = iconlab.get_project("seuss-16")
    # Wrong chapter with a dangerously similar title must be rejected, with nothing bound.
    raises(iconlab.IconLabError, lambda: iconlab.bind_project("seuss-16", {"cardId": new_card_id, "chapterKey": "ch-1-15"}), "Exact identity check failed")
    assert iconlab._load_project("seuss-16")["library"]["verified"] is False
    # Authorization is checked independently: a winner on a non-authorized title cannot be approved.
    pgrinch = iconlab.get_project("seuss-10")
    # Grinch already has a standing keep-original decision; choose a winner to test authorization gate.
    pgrinch = iconlab.choose_winner("seuss-10", {"candidateId": "raw-archive--s3-classic"})
    raises(iconlab.IconLabError, lambda: iconlab.approve_replacement("seuss-10", {"candidateId": "raw-archive--s3-classic", "confirmTitle": pgrinch["title"], "confirmCardSize": True}), "No replacement authorization")
    p16 = iconlab.bind_project("seuss-16", {"cardId": new_card_id, "chapterKey": "ch-1-16"})
    assert p16["library"]["verified"] is True and p16["library"]["chapterTitle"] == "Dr. Seuss - The Cat in the Hat"
    assert p16["original"]["kind"] == "live-yoto-original-snapshot" and p16["original"]["sha256"] == iconlab._sha(original)
    assert (box.store / "projects" / "seuss-16" / p16["original"]["file"]).read_bytes() == original
    assert calls["set_icon"] == 0 and calls["write"] == 0
    p16 = iconlab.choose_winner("seuss-16", {"candidateId": "raw-archive--s3-classic"})
    raises(iconlab.IconLabError, lambda: iconlab.approve_replacement("seuss-16", {"candidateId": "raw-archive--s3-classic", "confirmTitle": "The Cat in the Hat Comes Back", "confirmCardSize": True}), "Type the project title exactly")
    raises(iconlab.IconLabError, lambda: iconlab.approve_replacement("seuss-16", {"candidateId": "raw-archive--s3-classic", "confirmTitle": p16["title"], "confirmCardSize": False}), "compared")
    p16 = iconlab.approve_replacement("seuss-16", {"candidateId": "raw-archive--s3-classic", "confirmTitle": p16["title"], "confirmCardSize": True})
    assert p16["state"] == "approved_to_replace" and p16["approval"]["candidateId"] == "raw-archive--s3-classic"
    assert calls["set_icon"] == 0 and calls["write"] == 0, "approval is not apply"
    p16 = iconlab.apply_replacement("seuss-16")
    assert p16["state"] == "applied" and calls["set_icon"] == 1
    expected_png = (box.store / "projects" / "seuss-16" / next(c for c in p16["candidates"] if c["id"] == "raw-archive--s3-classic")["file"]).read_bytes()
    assert calls["uploaded"] == expected_png
    rec = p16["applies"][-1]
    assert rec["status"] == "applied" and rec["candidateSha256"] == iconlab._sha(expected_png) and rec["beforeIconRef"] == "yoto:#old16"
    backup = next(b for b in p16["backups"] if b["id"] == rec["backupId"])
    assert backup["oldIconSha256"] == iconlab._sha(original)
    assert (box.store / "projects" / "seuss-16" / backup["oldIconFile"]).read_bytes() == original
    assert (box.store / "projects" / "seuss-16" / backup["rawCardFile"]).is_file()
    assert live_raw["content"]["chapters"][1]["display"]["icon16x16"] == "yoto:#freshnew"
    # Winner/card cannot be silently changed while live; rollback is one click and preserves history.
    raises(iconlab.IconLabError, lambda: iconlab.choose_winner("seuss-16", {"candidateId": "raw-archive--s3-vivid"}), "Roll back")
    p16 = iconlab.rollback_replacement("seuss-16")
    assert p16["state"] == "winner_chosen" and p16["applies"][-1]["status"] == "rolled_back"
    assert p16["applies"][-1]["rolledBackAt"] and p16["rollbacks"][-1]["restoredSha256"] == iconlab._sha(original)
    assert live_raw["content"]["chapters"][1]["display"]["icon16x16"] == "yoto:#old16"
    assert live_raw["content"]["chapters"][1]["tracks"][0]["display"]["icon16x16"] == "yoto:#old16"
    assert calls["uploaded"] == expected_png and len(p16["candidates"]) == 10
    # Changing winner after rollback invalidates old approval and keeps prior winner history.
    p16 = iconlab.choose_winner("seuss-16", {"candidateId": "raw-archive--s3-vivid"})
    assert p16["winner"]["candidateId"] == "raw-archive--s3-vivid" and p16["winnerHistory"][-1]["candidateId"] == "raw-archive--s3-classic"
    assert p16["approval"] is None
    assert all((box.store / "projects" / "seuss-16" / b["rawCardFile"]).is_file() for b in p16["backups"])


@with_sandbox
def test_enqueue_freezes_provenance_and_runs_only_on_explicit_action(box):
    iconlab.get_project("seuss-16")
    box.patch(iconlab, "_runtime_ready", lambda *a, **k: (True, []))
    spawned = []
    box.patch(iconlab, "_spawn_worker_locked", lambda: spawned.append(True))
    # Popen must not be touched by reading status or preparing an enqueue.
    def forbidden(*a, **k): raise AssertionError("no direct subprocess from enqueue with stubbed worker")
    box.patch(iconlab.subprocess, "Popen", forbidden)
    assert not spawned
    j1 = iconlab.enqueue_job("seuss-16", {"kind": "starters", "guidance": "Brighter yellow, keep the red bow tie"})
    assert len(spawned) == 1 and j1["status"] == "queued" and j1["kind"] == "starters"
    assert j1["id"].startswith("job-") and len(j1["slots"]) == 4
    assert [s["slot"] for s in j1["slots"]] == ["A", "B", "C", "D"]
    assert j1["slots"][0]["version"] == 2 and j1["slots"][1]["version"] == 1  # A already existed, new A is v2
    assert j1["guidance"] == "Brighter yellow, keep the red bow tie"
    assert len(j1["references"]) == 1 and j1["references"][0]["origin"] == "project-real-source"
    assert j1["references"][0]["sha256"] and Path(j1["references"][0]["path"]).is_file()
    assert j1["referenceSetDigest"] and j1["warmGraceSeconds"] == 0 and j1["options"]["size"] == 384
    assert j1["brief"]["mustShow"]
    # Frozen references: later edits/removal do not rewrite the queued set.
    iconlab.update_reference("seuss-16", "src-01", {"note": "changed after enqueue", "active": False})
    frozen = iconlab.get_job(j1["id"])
    assert frozen["references"][0]["note"] != "changed after enqueue"
    # One active job per project avoids duplicate round numbering; another project can queue.
    raises(iconlab.IconLabError, lambda: iconlab.enqueue_job("seuss-16", {"kind": "starters"}), "already has an active generation job")
    p20 = iconlab.get_project("seuss-20")
    j2 = iconlab.enqueue_job("seuss-20", {"kind": "starters"})
    assert len(spawned) == 2 and j2["status"] == "queued"
    # Too many references is a concrete error, never a silently truncated set.
    iconlab.update_reference("seuss-16", "src-01", {"active": True})
    for i in range(3):
        iconlab.add_reference("seuss-16", png_bytes((30 + i, 30), i), "extra%d.png" % i)
    # Cancel current to make enqueue possible.
    canceled = iconlab.cancel_job(j1["id"])
    assert canceled["status"] == "canceled" and canceled["resumable"] is True and (box.store / "cancel" / (j1["id"] + ".flag")).exists()
    try:
        iconlab.enqueue_job("seuss-16", {"kind": "starters"})
        raise AssertionError("expected explicit over-limit error")
    except iconlab.IconLabError as exc:
        assert "at most 3" in str(exc) and "none were silently omitted" in str(exc)
    assert len(iconlab._all_jobs()) == 2, "failed enqueue must not write a job"
    # Explicit reference selection within limit succeeds; refine needs feedback and freezes parent raw.
    j3 = iconlab.enqueue_job("seuss-16", {"kind": "starters", "referenceIds": ["src-01", "up-0001"]})
    assert len(j3["references"]) == 2 and len(spawned) >= 3
    iconlab.cancel_job(j3["id"])
    raises(iconlab.IconLabError, lambda: iconlab.enqueue_job("seuss-16", {"kind": "refine", "rawId": "raw-archive", "feedback": ""}), "Add free-text feedback")
    iconlab.patch_raw("seuss-16", "raw-archive", {"feedback": "Keep the red bow tie and make the hat stripes cleaner"})
    raises(iconlab.IconLabError, lambda: iconlab.enqueue_job("seuss-16", {"kind": "refine", "rawId": "raw-archive", "feedback": "Keep the red bow tie and make the hat stripes cleaner", "guidance": "Slight smile"}), "accepts at most 3 pictures")
    j4 = iconlab.enqueue_job("seuss-16", {"kind": "refine", "rawId": "raw-archive", "feedback": "Keep the red bow tie and make the hat stripes cleaner", "guidance": "Slight smile", "referenceIds": ["src-01"]})
    assert j4["kind"] == "refine" and j4["round"] == 1 and j4["slots"] == [{"slot": "A", "version": 2}]
    assert j4["parentRaw"]["id"] == "raw-archive" and j4["parentRaw"]["sha256"]
    assert j4["feedback"].startswith("Keep the red bow tie") and j4["guidance"] == "Slight smile"
    assert len(j4["references"]) == 1 and j4["references"][0]["id"] == "src-01"


@with_sandbox
def test_startup_cleans_orphans_and_leaves_interrupted_job_resumable(box):
    iconlab.get_project("seuss-20")
    box.patch(iconlab, "_runtime_ready", lambda: (True, []))
    spawned = []
    box.patch(iconlab, "_spawn_worker_locked", lambda: spawned.append(True))
    job = iconlab.enqueue_job("seuss-20", {"kind": "starters", "guidance": "Pilot recovery test"})
    jid = job["id"]
    assert len(spawned) == 1
    # Simulate a crash: a dead managed-worker pidfile and a job left running.
    with iconlab._project_lock("seuss-20"):
        p = iconlab._load_project("seuss-20")
        iconlab._event(p, "raw-starter-ready", rawId="pretend-checkpoint", slot="A")
        iconlab._write_json(iconlab._project_path("seuss-20"), p)
    iconlab._write_json(iconlab._pid_path(), {"pid": 999999, "managedBy": "iconlab_worker"})
    running = iconlab._read_json(iconlab._job_path(jid))
    running["status"] = "running"
    running["progress"] = {"completed": 1, "total": 4, "completedSlots": ["A"], "label": "Pretend interrupted mid-run", "phase": "running"}
    iconlab._write_json(iconlab._job_path(jid), running)
    iconlab._update_engine(state="running", label="running", activeJob=jid, workerPid=999999)
    # Normal startup never starts a model or a worker; it only cleans and checkpoints.
    before_spawns = len(spawned)
    status = iconlab.startup()
    assert len(spawned) == before_spawns
    assert status["state"] == "idle_stopped" and status["workerPid"] is None and status["activeJob"] == ""
    assert not iconlab._pid_path().exists()
    interrupted = iconlab.get_job(jid)
    assert interrupted["status"] == "interrupted" and interrupted["resumable"] is True
    assert "closed or crashed" in interrupted["error"]
    assert interrupted["progress"]["completedSlots"] == ["A"], "checkpointed slots must survive crash cleanup"
    # No worker or polling ran at idle. Only an explicit resume enqueues the same job again.
    resumed = iconlab.resume_job(jid)
    assert len(spawned) == before_spawns + 1
    assert resumed["status"] == "queued" and resumed["attempts"] == 1 and resumed["resumable"] is False
    assert resumed["progress"]["completedSlots"] == ["A"], "resume keeps the checkpoint for skipping"
    iconlab.shutdown()  # stubbed spawn: just returns the store to a clean idle state
    assert iconlab.get_job(jid)["status"] == "interrupted" and iconlab.get_job(jid)["resumable"] is True


def test_worker_prompts_are_four_genuinely_different_directions():
    job = {"kind": "starters", "round": 2, "seedBase": 1000,
           "guidance": "Make the background sunny yellow; keep one cat.",
           "slots": [{"slot": "A", "version": 2}, {"slot": "B", "version": 1}, {"slot": "C", "version": 1}, {"slot": "D", "version": 1}],
           "brief": {"hero": "The Cat in a tall red striped hat", "mustShow": "red bow tie and big yellow eyes",
                     "palette": "Crimson, white, yellow", "extra": "Hand-drawn", "style": "Chunky flat cartoon",
                     "notes": "Original book, not the sequel.", "negative": "text, logo"},
           "references": [
               {"id": "src-01", "filename": "cover.jpg", "importance": "must_use", "role": "character_likeness", "note": "Use the exact hat stripes."},
               {"id": "up-0001", "filename": "pose.png", "importance": "inspiration_only", "role": "pose_composition", "note": "Leaning forward."},
           ]}
    specs = iconlab_worker.build_starter_prompts(job)
    assert len(specs) == 4 and [s["slot"] for s in specs] == ["A", "B", "C", "D"]
    assert len({s["prompt"] for s in specs}) == 4
    assert len({s["template"] for s in specs}) == 4
    assert len({s["seed"] for s in specs}) == 4
    for s in specs:
        assert "HERO: The Cat in a tall red striped hat" in s["prompt"]
        assert "MUST SHOW: red bow tie and big yellow eyes" in s["prompt"]
        assert "Make the background sunny yellow; keep one cat." in s["prompt"]
        assert "Picture 1 is a MUST USE" in s["prompt"] and "Picture 2 is INSPIRATION ONLY" in s["prompt"]
        assert "No text" not in s["negativePrompt"] and s["negativePrompt"] == "text, logo"
    for marker in ("HERO PORTRAIT", "DYNAMIC ACTION", "GRAPHIC STORYBOOK EMBLEM", "STORYBOOK VIGNETTE"):
        assert any(marker in s["prompt"] for s in specs), marker
    ref_job = dict(job, kind="refine", feedback="Keep the face, make the hat stripes cleaner and add a little wink",
                   guidance="Slight smile", seedBase=2000,
                   parentRaw={"id": "raw-abc-A", "slot": "A", "round": 1, "version": 1}, slots=[{"slot": "A", "version": 2}],
                   references=[job["references"][0]])
    ref = iconlab_worker.build_refine_prompt(ref_job)
    assert "Refine Picture 1" in ref["prompt"] and "raw-abc-A" not in ref["prompt"] and "A (round 1, version 1)" in ref["prompt"]
    assert "Keep the face, make the hat stripes cleaner and add a little wink" in ref["prompt"]
    assert "ADDITIONAL REFERENCES" in ref["prompt"] and "Picture 2 is a MUST USE" in ref["prompt"]
    assert "Slight smile" in ref["prompt"] and ref["seed"] == 2000
    # Workflow is real Qwen-Image-Edit 2511 graph with 1–3 image inputs and the proven Lightning 4-step setup.
    wf = iconlab_worker.build_workflow(["iconlab/job/pic-01.png"], "prompt", "negative", 42, "iconlab/job-A", job and {"size": 384})
    classes = [n["class_type"] for n in wf.values()]
    for cls in ("UnetLoaderGGUFDynamicVRAM", "CLIPLoader", "VAELoader", "LoraLoaderModelOnly", "TextEncodeQwenImageEditPlus",
                "FluxKontextMultiReferenceLatentMethod", "KSampler", "VAEDecode", "SaveImage"):
        assert cls in classes, cls
    assert wf["sampler"]["inputs"]["steps"] == 4 and wf["sampler"]["inputs"]["cfg"] == 1.0 and wf["sampler"]["inputs"]["seed"] == 42
    assert wf["unet"]["inputs"]["unet_name"] == "qwen-image-edit-2511-Q2_K.gguf"
    raises(Exception, lambda: iconlab_worker.build_workflow(["1", "2", "3", "4"], "p", "n", 1, "x"), "1–3")
    assert "torch" not in sys.modules


FAKE_COMFY = r'''
import argparse, json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser()
parser.add_argument("--listen", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8188)
parser.add_argument("--disable-auto-launch", action="store_true")
parser.add_argument("--cache-none", action="store_true")
parser.add_argument("--disable-smart-memory", action="store_true")
parser.add_argument("--output-directory", default="")
parser.add_argument("--input-directory", default="")
parser.add_argument("--temp-directory", default="")
args, unknown = parser.parse_known_args()
root = Path.cwd()
outdir = Path(args.output_directory or (root / "output"))
outdir.mkdir(parents=True, exist_ok=True)
events = root / "fake-events.jsonl"
(root / "fake-comfy.pid").write_text(str(os.getpid()), encoding="utf-8")

def event(kind, **kw):
    with events.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": kind, "pid": os.getpid(), **kw}) + "\n")

event("started", port=args.port, input_directory=args.input_directory, output_directory=args.output_directory)
STATE = {"count": 0, "prompts": {}, "history": {}}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def sendj(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path == "/system_stats":
            return self.sendj({"system": {"ram_free": 123456789}, "devices": [{"vram_total": 8589934592, "vram_free": 4294967296}]})
        if self.path.startswith("/history/"):
            pid = self.path.split("/history/", 1)[1]
            return self.sendj({pid: STATE["history"][pid]} if pid in STATE["history"] else {})
        return self.sendj({}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/prompt":
            STATE["count"] += 1
            count = STATE["count"]
            pid = "fake-prompt-%d" % count
            STATE["prompts"][pid] = body
            filename = "fake-out-%d.png" % count
            im = Image.new("RGB", (96, 96), (250, 190, 70) if count % 2 else (40, 110, 160))
            d = ImageDraw.Draw(im)
            d.ellipse((17, 13, 76, 75), fill=(240, 92, 78))
            d.rectangle((39, 30, 56, 47), fill=(20, 14, 12))
            d.rectangle((29, 53, 65, 62), fill=(30, 190, 110))
            im.save(outdir / filename, "PNG")
            STATE["history"][pid] = {"status": {"status_str": "success", "completed": True},
                "outputs": {"save": {"images": [{"filename": filename, "subfolder": "", "type": "output"}]}}}
            event("generated", prompt_id=pid, count=count,
                  classes=sorted({n.get("class_type") for n in body["prompt"].values()
                                  if isinstance(n, dict) and n.get("class_type")}))
            return self.sendj({"prompt_id": pid})
        if self.path == "/free":
            event("free", unload_models=body.get("unload_models"), free_memory=body.get("free_memory"))
            return self.sendj({"ok": True})
        if self.path == "/interrupt":
            event("interrupt")
            return self.sendj({"ok": True})
        return self.sendj({}, 404)

server = ThreadingHTTPServer((args.listen, args.port), Handler)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
'''


@with_sandbox
def test_real_worker_process_drains_queue_stops_comfy_and_checkpoints_four_starters(box):
    fake_root = box.base / "fake-comfy"
    fake_main = fake_root / "main.py"
    fake_root.mkdir(parents=True)
    fake_main.write_text(FAKE_COMFY, encoding="utf-8")
    for rel in ("models/diffusion_models/qwen-image-edit-2511-Q2_K.gguf", "models/loras/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
                "models/text_encoders/qwen_2_5_vl_7b_fp8_scaled.safetensors", "models/vae/qwen_image_vae.safetensors"):
        p = fake_root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"stub for lifecycle test only")
    os.environ["ICONLAB_COMFY_ROOT"] = str(fake_root)
    os.environ["ICONLAB_COMFY_PYTHON"] = sys.executable
    os.environ["ICONLAB_COMFY_MAIN"] = str(fake_main)
    iconlab.get_project("seuss-20")
    assert iconlab.engine_status()["state"] == "idle_stopped"
    assert not (box.store / "worker.pid").exists() and not (fake_root / "fake-comfy.pid").exists()
    job = None
    try:
        job = iconlab.enqueue_job("seuss-20", {"kind": "starters", "guidance": "Warm sunshine and a bold green star."})
        jid = job["id"]
        seen_states = set(); fake_pid = None; final = None
        deadline = time.time() + 35
        while time.time() < deadline:
            if (fake_root / "fake-comfy.pid").is_file():
                try: fake_pid = int((fake_root / "fake-comfy.pid").read_text().strip())
                except Exception: pass
            status = iconlab.engine_status()
            seen_states.add(status["state"])
            final = iconlab.get_job(jid)
            if final["status"] in ("done", "error", "canceled", "interrupted"):
                break
            time.sleep(0.08)
        assert final and final["status"] == "done", (final and final.get("error"), final and final.get("status"), (box.store / "logs" / "worker.log").read_text(errors="replace")[-2500:] if (box.store / "logs" / "worker.log").exists() else "")
        assert final["progress"]["completed"] == 4 and final["progress"]["completedSlots"] == ["A", "B", "C", "D"]
        assert final["progress"]["phase"] == "done" and final["resumable"] is False and not final["error"]
        assert "running" in seen_states or "loading_model" in seen_states
        # Drain contract: ready is written only after the worker stopped Comfy and itself.
        st = iconlab.engine_status()
        assert st["state"] == "idle_stopped" and st["workerPid"] is None and st["activeJob"] == ""
        assert not (box.store / "worker.pid").exists()
        assert fake_pid and not iconlab._pid_alive(fake_pid), ("fake Comfy should be gone", fake_pid)
        events = [json.loads(line) for line in (fake_root / "fake-events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        kinds = [e["event"] for e in events]
        assert kinds.count("started") == 1 and kinds.count("generated") == 4 and "free" in kinds, kinds
        started = next(e for e in events if e["event"] == "started")
        assert started["input_directory"].endswith("runtime\\comfy\\input") or started["input_directory"].endswith("runtime/comfy/input")
        # Every checkpoint is a real raw file with provenance and is NOT silently pixelised or applied.
        p = iconlab.get_project("seuss-20")
        generated = [r for r in p["raws"] if r.get("jobId") == jid]
        assert len(generated) == 4 and len(p["raws"]) == 5 and len(p["candidates"]) == 10
        assert {r["slot"] for r in generated} == {"A", "B", "C", "D"}
        assert [r["version"] for r in sorted(generated, key=lambda r: r["slot"])] == [2, 1, 1, 1]
        assert all(r["shortlisted"] is False and r["round"] == 2 and r["origin"] == "generated-starter" for r in generated)
        assert all(r["mark"] == "" and r["feedback"] == "" and r["parentRawId"] is None for r in generated)
        prompts = set(); seeds = set(); templates = set()
        for r in generated:
            path = box.store / "projects" / "seuss-20" / r["file"]
            assert path.is_file() and iconlab._file_sha(path) == r["sha256"]
            with Image.open(path) as im: assert im.format == "PNG" and im.size == (96, 96)
            g = r["generation"]
            assert g["model"] == "qwen-image-edit-2511-Q2_K.gguf" and g["steps"] == 4 and g["lora"] and g["promptId"] and g["elapsedSeconds"] >= 0
            assert "Warm sunshine and a bold green star." in g["prompt"] and r["roundGuidance"].startswith("Warm sunshine")
            prompts.add(g["prompt"]); seeds.add(g["seed"]); templates.add(g["template"])
            assert len(r["referencesUsed"]) == 1 and r["referencesUsed"][0]["id"] == "src-01"
            assert r["referencesUsed"][0]["picture"] == 1 and r["referencesUsed"][0]["role"] == "character_likeness"
            assert r["referencesUsed"][0]["sha256"] == p["references"][0]["sha256"]
            assert r["briefSnapshot"]["hero"] and r["briefSnapshot"]["mustShow"]
        assert len(prompts) == 4 and len(seeds) == 4 and len(templates) == 4
        assert "raw-archive" in p["references"][0]["usedByRawIds"] and all(r["id"] in p["references"][0]["usedByRawIds"] for r in generated)
        assert p["winner"] is None and p["approval"] is None and p["applies"] == []
        assert p["state"] == "sharpness_stages_ready", (p["state"], p["stateLabel"])
        assert p["quick"] == {"step": "sources", "round": 2, "palette": "classic", "sourceWinnerId": ""}
        # A feedback-driven rework is a new version in the same round and
        # becomes the quick-studio's visibly selected source; all four starter
        # images from round 2 remain untouched.
        iconlab.patch_raw("seuss-20", "raw-archive", {"feedback": "Keep the eyes and show the whole cake."})
        rjob = iconlab.enqueue_job("seuss-20", {"kind": "refine", "rawId": "raw-archive", "feedback": "Keep the eyes and show the whole cake."})
        rjid = rjob["id"]; rfinal = rjob; deadline2 = time.time() + 35
        while time.time() < deadline2:
            rfinal = iconlab.get_job(rjid); st2 = iconlab.engine_status()
            if rfinal["status"] in ("done", "error", "canceled", "interrupted") and st2["state"] == "idle_stopped":
                break
            time.sleep(0.08)
        assert rfinal["status"] == "done" and rfinal["progress"]["completedSlots"] == ["A"], rfinal
        p = iconlab.get_project("seuss-20")
        refined = [r for r in p["raws"] if r.get("jobId") == rjid]
        assert len(refined) == 1
        rr = refined[0]
        assert rr["origin"] == "refined-raw" and rr["parentRawId"] == "raw-archive" and rr["round"] == 1
        assert rr["slot"] == "A" and rr["version"] == 2 and rr["shortlisted"] is False
        assert rr["feedbackUsed"] == "Keep the eyes and show the whole cake."
        assert "Refine Picture 1" in rr["generation"]["prompt"] and rr["referencesUsed"][0]["kind"] == "parent-raw"
        assert p["quick"]["step"] == "sources" and p["quick"]["round"] == 1 and p["quick"]["sourceWinnerId"] == rr["id"]
        assert len(p["raws"]) == 6 and len(p["candidates"]) == 10, "rework must not auto-pixelise the new raw"
        assert not iconlab._pid_path().exists() and not iconlab._pid_alive(fake_pid)
        # ---- explicit opt-in Keep model warm -------------------------------
        events_before_warm = [json.loads(line) for line in (fake_root / "fake-events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        started_before = sum(1 for e in events_before_warm if e["event"] == "started")
        generated_before = sum(1 for e in events_before_warm if e["event"] == "generated")
        assert iconlab.keep_warm_enabled() is False and iconlab.engine_status()["keepWarm"] is False
        warm_on = iconlab.set_keep_warm(True)
        assert warm_on["keepWarm"] is True and iconlab.keep_warm_enabled() is True
        assert warm_on["engine"]["state"] == "warming" and warm_on["engine"]["activeJob"] == ""
        warm_pidinfo = iconlab._read_pid(); warm_pid = int(warm_pidinfo["pid"]); warm_fake_pid = None
        deadline3 = time.time() + 20
        while time.time() < deadline3:
            eng = iconlab.engine_status()
            if (fake_root / "fake-comfy.pid").is_file():
                try: warm_fake_pid = int((fake_root / "fake-comfy.pid").read_text().strip())
                except Exception: pass
            if eng["state"] == "idle_warm" and warm_fake_pid and iconlab._pid_alive(warm_fake_pid):
                break
            assert eng["state"] not in ("idle_stopped", "error"), eng
            time.sleep(0.08)
        assert iconlab.engine_status()["state"] == "idle_warm"
        assert warm_fake_pid and warm_fake_pid != fake_pid and iconlab._pid_alive(warm_fake_pid) and iconlab._pid_alive(warm_pid)
        assert iconlab._pid_path().exists() and iconlab.engine_status()["keepWarm"] is True
        warm_events = [json.loads(line) for line in (fake_root / "fake-events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert sum(1 for e in warm_events if e["event"] == "started") == started_before + 1, "switch-on starts one warm worker"
        assert sum(1 for e in warm_events if e["event"] == "generated") == generated_before + 1, "exactly one ignored warm-up prompt"
        # Unchecked default would have stopped here. Checked: idle stays warm with zero queued jobs.
        p = iconlab._load_project("seuss-20")
        assert len(p["raws"]) == 6 and len(p["candidates"]) == 10, "warm-up output is not a project artifact"
        # A new explicit batch reuses this exact warm worker/Comfy; no second startup or cold model.
        wjob = iconlab.enqueue_job("seuss-20", {"kind": "starters", "guidance": "Warm queue test."})
        wfinal = wjob; deadline4 = time.time() + 30
        while time.time() < deadline4:
            wfinal = iconlab.get_job(wjob["id"]); eng = iconlab.engine_status()
            if wfinal["status"] == "done" and eng["state"] == "idle_warm":
                break
            time.sleep(0.08)
        assert wfinal["status"] == "done" and eng["state"] == "idle_warm" and eng["workerPid"] == warm_pid, (wfinal.get("error"), eng)
        assert wfinal.get("workerWarm") is True and "kept warm" in wfinal["progress"]["label"]
        warm_events = [json.loads(line) for line in (fake_root / "fake-events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert sum(1 for e in warm_events if e["event"] == "started") == started_before + 1, "queue drain must reuse warm Comfy process"
        assert sum(1 for e in warm_events if e["event"] == "generated") == generated_before + 1 + 4, "warm-up 1 + this batch 4; no other cold prompts"
        p = iconlab.get_project("seuss-20")
        assert len([r for r in p["raws"] if r.get("jobId") == wjob["id"]]) == 4
        complete = [e for e in p["events"] if e["kind"] == "generation-complete"][-1]
        assert complete["keepWarm"] is True and complete["workerStopped"] is False
        assert warm_fake_pid == int((fake_root / "fake-comfy.pid").read_text().strip()) and iconlab._pid_alive(warm_fake_pid)
        # Unchecking releases the worker immediately and turns the light off.
        warm_off = iconlab.set_keep_warm(False)
        assert warm_off["keepWarm"] is False and iconlab.keep_warm_enabled() is False
        assert warm_off["engine"]["state"] == "idle_stopped" and warm_off["engine"]["workerPid"] is None
        assert not iconlab._pid_path().exists()
        deadline5 = time.time() + 4
        while time.time() < deadline5 and (iconlab._pid_alive(warm_pid) or iconlab._pid_alive(warm_fake_pid)):
            time.sleep(0.08)
        assert not iconlab._pid_alive(warm_pid) and not iconlab._pid_alive(warm_fake_pid), "unchecked must terminate worker and GPU child"
        assert "torch" not in sys.modules
    finally:
        iconlab.shutdown()


@with_sandbox
def test_quick_studio_state_is_fast_persistent_and_winner_sets_final(box):
    # Quick GET deliberately skips expensive legacy ladder construction.
    p = iconlab.get_project("matilda-11", ensure_legacy=False)
    assert p["quick"] == {"step": "sources", "round": 1, "palette": "classic", "sourceWinnerId": ""}
    assert p["candidates"] == [] and iconlab._load_project("matilda-11").get("ladderBuilt") is not True
    # Choosing a source is only a saved navigation choice — no pixel work yet.
    p = iconlab.update_project("matilda-11", {"quick": {"sourceWinnerId": "raw-archive", "round": 1}}, ensure_legacy=False)
    assert p["quick"]["sourceWinnerId"] == "raw-archive" and p["candidates"] == []
    assert iconlab._load_project("matilda-11")["quick"]["sourceWinnerId"] == "raw-archive"
    # Still zero candidates. An unrelated title starts at its own default.
    assert iconlab.get_project("matilda-07", ensure_legacy=False)["quick"]["step"] == "sources"
    raises(iconlab.IconLabError, lambda: iconlab.update_project("matilda-11", {"quick": {"step": "wat"}}, ensure_legacy=False), "sources, icons or final")
    raises(iconlab.IconLabError, lambda: iconlab.update_project("matilda-11", {"quick": {"round": 99}}, ensure_legacy=False), "no longer exists")
    raises(iconlab.IconLabError, lambda: iconlab.update_project("matilda-11", {"quick": {"sourceWinnerId": "not-a-source"}}, ensure_legacy=False), "not part")
    # Explicit make-icons action generates the ladder; switching stage/palette is persisted.
    p = iconlab.shortlist_raw("matilda-11", "raw-archive", {"confirm": True})
    assert len([c for c in p["candidates"] if c["kind"] == "ladder"]) == 8
    p = iconlab.update_project("matilda-11", {"quick": {"step": "icons", "palette": "vivid"}}, ensure_legacy=False)
    assert p["quick"]["step"] == "icons" and p["quick"]["palette"] == "vivid"
    # Clicking an icon picks the winner AND moves this title to Final.
    p = iconlab.choose_winner("matilda-11", {"candidateId": "raw-archive--s3-vivid"})
    assert p["winner"]["candidateId"] == "raw-archive--s3-vivid"
    assert p["quick"] == {"step": "final", "round": 1, "palette": "vivid", "sourceWinnerId": "raw-archive"}
    # Picking the same winner again while reviewing Icons still advances to Final.
    iconlab.update_project("matilda-11", {"quick": {"step": "icons"}}, ensure_legacy=False)
    p = iconlab.choose_winner("matilda-11", {"candidateId": "raw-archive--s3-vivid"})
    assert p["quick"]["step"] == "final" and p["quick"]["sourceWinnerId"] == "raw-archive"
    # Notes remain ordinary persisted raw feedback.
    p = iconlab.patch_raw("matilda-11", "raw-archive", {"feedback": "Quick note: keep the original?"})
    p = iconlab.get_project("matilda-11", ensure_legacy=False)
    assert p["quick"]["step"] == "final" and p["raws"][0]["feedback"] == "Quick note: keep the original?"
    assert p["winner"]["candidateId"] == "raw-archive--s3-vivid"
    # Explicitly accept/save chosen winners locally; come back, choose more, accept again.
    board = iconlab.winner_board()
    assert board["chosenCount"] == 1 and board["acceptedCount"] == 0 and board["pendingCount"] == 1
    res = iconlab.accept_chosen_winners(["matilda-11"])
    assert res["acceptedNow"] == 1 and res["acceptedCount"] == 1 and res["pendingCount"] == 0
    saved = iconlab._load_project("matilda-11")
    assert saved["acceptedWinner"]["candidateId"] == "raw-archive--s3-vivid"
    assert saved["acceptedWinner"]["sha256"] == next(c["sha256"] for c in saved["candidates"] if c["id"] == "raw-archive--s3-vivid")
    assert saved["applies"] == [] and saved["approval"] is None, "accept/save is local staging, not a Yoto write"
    # A second title chosen later joins the saved tray; accepting again keeps the first acceptance.
    iconlab.get_project("matilda-07")  # builds this archived title's candidates when explicitly used
    iconlab.choose_winner("matilda-07", {"candidateId": "raw-archive--s3-classic"})
    res = iconlab.accept_chosen_winners(None)
    assert res["acceptedNow"] == 1 and res["acceptedCount"] == 2 and res["pendingCount"] == 0, res
    assert {w["projectId"] for w in res["winners"]} == {"matilda-11", "matilda-07"}
    assert all(w["accepted"] for w in res["winners"])
    # Changing a winner supersedes its saved acceptance; old acceptance remains in history.
    iconlab.choose_winner("matilda-11", {"candidateId": "raw-archive--s3-classic"})
    changed = iconlab._load_project("matilda-11")
    assert changed["acceptedWinner"] is None and changed["acceptHistory"][-1]["candidateId"] == "raw-archive--s3-vivid"
    board = iconlab.winner_board()
    assert board["chosenCount"] == 2 and board["acceptedCount"] == 1 and board["pendingCount"] == 1
    old_candidates = len(changed["candidates"])
    res = iconlab.accept_chosen_winners(["matilda-11"])
    assert res["acceptedNow"] == 1 and res["acceptedCount"] == 2 and len(iconlab._load_project("matilda-11")["candidates"]) == old_candidates


@with_sandbox
def test_book_catalog_and_pick_books_from_yoto_library(box):
    from service import yotolib
    books = iconlab.book_catalog()
    assert [b["title"] for b in books] == ["Matilda", "Dr. Seuss — 23 Stories"]
    assert books[0]["author"] == "Roald Dahl" and books[0]["chapterCount"] == 2 and books[0]["chosenCount"] == 0
    assert books[1]["author"] == "Dr. Seuss" and books[1]["chapterCount"] == 5
    assert all(b["coverUrl"].startswith("/api/iconlab/projects/") and b["chapterCount"] == len(b["projectIds"]) for b in books)
    cover = io.BytesIO(); Image.new("RGB", (120, 90), (30, 120, 150)).save(cover, "JPEG"); cover_bytes = cover.getvalue()
    detail = {"card": {"cardId": "Bfg123", "title": "The BFG", "author": "Roald Dahl"}, "chapters": [
        {"key": "ch-1-1", "title": "The Witching Hour", "icon": "yoto:#tiny1"},
        {"key": "ch-1-2", "title": "Who?", "icon": "yoto:#tiny2"},
        {"key": "ch-1-3", "title": "The Snatch", "icon": "yoto:#tiny3"}]}
    box.patch(yotolib, "get_card", lambda cid: detail if cid == "Bfg123" else {"card": {"cardId": cid, "title": "Matilda"}, "chapters": [{"key": "x", "title": "x"}]})
    box.patch(yotolib, "cover_bytes", lambda cid: (cover_bytes, "image/jpeg"))
    box.patch(yotolib, "icon_bytes", lambda ref: icon_bytes((20, 90, 170, 255)))
    def no_spawn(*a, **k): raise AssertionError("picking a book must not start a model or worker")
    box.patch(iconlab.subprocess, "Popen", no_spawn)
    res = iconlab.import_yoto_book("Bfg123")
    assert res["already"] is False and res["created"] == 3 and res["book"]["title"] == "The BFG"
    assert res["book"]["author"] == "Roald Dahl" and res["book"]["chapterCount"] == 3 and res["book"]["chosenCount"] == 0
    ids = [p["id"] for p in res["projects"] if p["collection"] == "The BFG"]
    assert len(ids) == 3 and all(i.startswith("yoto-bfg123-ch-1-") for i in ids)
    # All chapters get exact live identity, original snapshot and a usable real reference, but no raw/model work.
    for pid, title in zip(["yoto-bfg123-ch-1-1", "yoto-bfg123-ch-1-2", "yoto-bfg123-ch-1-3"], ["The Witching Hour", "Who?", "The Snatch"]):
        p = iconlab.get_project(pid, ensure_legacy=False)
        assert p["title"] == title and p["origin"] == "yoto-library" and p["library"]["verified"] is True
        assert p["library"]["cardId"] == "Bfg123" and p["library"]["cardTitle"] == "The BFG"
        assert p["library"]["chapterKey"] in ("ch-1-1", "ch-1-2", "ch-1-3") and p["library"]["chapterTitle"] == title
        assert p["original"]["kind"] == "live-yoto-original-snapshot" and p["original"]["sha256"] == iconlab._sha(icon_bytes((20, 90, 170, 255)))
        assert (box.store / "projects" / pid / p["original"]["file"]).read_bytes() == icon_bytes((20, 90, 170, 255))
        assert len(p["references"]) == 1 and p["references"][0]["origin"] == "project-real-source"
        assert p["references"][0]["role"] == "character_likeness" and p["references"][0]["importance"] == "must_use", p["references"]
        assert p["references"][0]["dimensions"] == [120, 90] and p["references"][0]["sha256"] == iconlab._sha(cover_bytes)
        assert (box.store / "projects" / pid / p["references"][0]["file"]).read_bytes() == cover_bytes
        assert p["raws"] == [] and p["candidates"] == [] and p["quick"]["step"] == "sources"
        assert p["brief"]["hero"] == title and p["replaceAuthorized"] is False
    # Picking the same real book again is idempotent; a title already seeded is recognised and never duplicated.
    again = iconlab.import_yoto_book("Bfg123")
    assert again["already"] is True and again["book"]["chapterCount"] == 3 and len(again["projects"]) == len(res["projects"])
    old = iconlab.import_yoto_book("OldM1")
    assert old["already"] is True and old["book"]["title"] == "Matilda" and old["book"]["chapterCount"] == 2
    assert len([b for b in iconlab.book_catalog() if b["title"] == "The BFG"]) == 1


def _queue_fixture_project(pid, title, collection, chapter_key="", chapter_title="", archive_item=""):
    p = iconlab._blank_project(pid, title, collection)
    p["origin"] = "yoto-library" if chapter_key else "new"
    p["briefOrigin"] = "auto"
    p["library"].update({"chapterKey": chapter_key, "chapterTitle": chapter_title or title,
                         "collectionTitle": collection, "archiveItemId": archive_item,
                         "verified": bool(chapter_key), "cardTitle": collection})
    for sub in ("references", "originals", "raws", "candidates", "backups"):
        (iconlab._project_dir(pid) / sub).mkdir(parents=True, exist_ok=True)
    iconlab._write_json(iconlab._project_path(pid), p)
    return p


def _queue_fixture_cover(pid, origin="project-real-source"):
    data = png_bytes((120, 90), 6)
    res = iconlab.add_reference(pid, data, "cover.png", "character_likeness", "must_use", "test cover", None)
    with iconlab._project_lock(pid):
        p = iconlab._load_project(pid)
        ref = next(r for r in p["references"] if r["id"] == res["reference"]["id"])
        ref["origin"] = origin
        ref["kind"] = "Yoto library book cover"
        iconlab._write_json(iconlab._project_path(pid), p)
    return res["reference"]["id"], data


def _build_saved_book_fixture(box):
    """A synthetic saved-iconlib archive plus its sibling jobs folder."""
    root = box.base / "saved-iconlib"
    jobs = box.base / "saved-jobs"
    os.environ["ICONLAB_RESEARCH_ROOT"] = str(root)
    os.environ["ICONLAB_SAVED_JOBS"] = str(jobs)
    # The Yoto title's number differs from the fuller saved edition, and a
    # shallower same-name candidate exists.  Matching must be generic: words
    # carry identity, the richer saved evidence wins ties.
    slug = "the-bfg-24-stories"
    write_json(jobs / slug / "job.json", {
        "title": "The BFG: 24 Stories", "chapters": [
            {"index": 1, "title": "The Witching Hour"},
            {"index": 2, "title": "Who?"},
            {"index": 3, "title": "The Snatch"},
        ],
    })
    analysis = root / "analysis" / slug
    write_json(root / "analysis" / "the-bfg-books" / "chapter-transcripts.json", {
        "1": {"title": "The BFG", "text": "A shallower transcript-only candidate with equal title words."},
    })
    write_json(analysis / "chapter-transcripts.json", {
        "1": {"title": "The Witching Hour", "text": "Sophie could not sleep. She crept to the window and saw a giant walking down the street."},
        "2": {"title": "Who?", "text": "The giant put Sophie in his pocket and carried her into the dark."},
        "3": {"title": "The Snatch", "text": "The giant snatched Sophie from the dormitory."},
    })
    write_json(analysis / "chapter-digests.json", {
        "1": {"summary": "Sophie sees a giant from her dormitory window during the witching hour.",
              "best_moment": "Sophie at the window with the shadowy Giant outside",
              "key_events": ["Sophie cannot sleep", "She sees a giant in the street"], "objects": ["window", "trumpet"]},
        "2": {"summary": "The giant carries Sophie away to Giant Country.", "best_moment": "The Giant carrying Sophie in his pocket",
              "key_events": ["The giant catches Sophie"], "objects": ["coat pocket"]},
        "3": {"summary": "The giant snatches Sophie from the orphanage.", "best_moment": "The snatch",
              "key_events": ["The giant reaches in"], "objects": ["dormitory window"]},
    })
    write_json(analysis / "briefs-chapters.json", {
        "1": {"main_idea": "Sophie sees the BFG from her window.", "trace": "test",
              "key_element": {"label": "Sophie and the shadowy Giant at the window", "evidence": "She saw a giant walking down the street"},
              "icon_brief": {"subject": "Sophie, a small brave orphan girl in a nightdress", "action": "crouching by a tall dormitory window",
                             "props": ["curtain", "small trumpet"], "expression": "wide-eyed wonder",
                             "composition": "Girl in the lower corner looking out at a huge silhouette",
                             "palette": ["#203864", "#ffcf6e", "#e8c6a4"], "avoid": ["text", "extra giants"]}},
        "2": {"main_idea": "The BFG carries Sophie in his pocket.", "key_element": {"label": "The BFG gently holding Sophie in one big hand", "evidence": "who?"},
              "icon_brief": {"subject": "The BFG, a huge friendly old giant with a black cloak and a trumpet", "action": "walking with Sophie in his palm",
                             "props": ["trumpet"], "expression": "kind smile", "composition": "Low-angle three-quarter view", "palette": ["#4a6b8a", "#d8b07a"], "avoid": ["text"]}},
        "3": {"main_idea": "The giant reaches into the dormitory and snatches Sophie.", "key_element": {"label": "The Giant's huge hand reaching through the window", "evidence": "the snatch"},
              "icon_brief": {"subject": "A huge grey hand and the BFG's cloaked arm", "action": "reaching through a lit window",
                             "props": ["window", "travel bag"], "expression": "startled Sophie", "composition": "Strong diagonal reaching hand", "palette": ["#39324f", "#f3c66a"], "avoid": ["text"]}},
    })
    (root / "research").mkdir(parents=True, exist_ok=True)
    (root / "research" / (slug + ".md")).write_text(
        "# The BFG - research\n\n## Official art & sources\n"
        "Local refs saved: refs/" + slug + "/official-01..03.jpg - Quentin Blake ink-and-watercolour illustrations. "
        "The BFG is a huge friendly old giant in a black cloak, carrying a dream-blowing trumpet. Sophie is a small orphan girl in a nightdress.\n\n"
        "## Story\nSophie sees the BFG during the witching hour and he carries her to Giant Country.", encoding="utf-8")
    refs = root / "refs" / slug
    refs.mkdir(parents=True, exist_ok=True)
    ref_payloads = []
    for i in range(1, 4):
        data = png_bytes((82 + i, 104), 20 + i)
        (refs / ("official-%02d.png" % i)).write_bytes(data)
        ref_payloads.append(data)
    page = root / "pages" / slug / "page-01.png"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_bytes(png_bytes((320, 400), 44))
    write_json(root / "pages" / slug / "manifest.json", {
        "job": slug, "title": "The BFG: 24 Stories",
        "tracks": [{"track": 1, "spine": 0, "page_image": str(page), "title": "Page 1", "duration": 12.0}],
    })
    return root, jobs, page, ref_payloads


@with_sandbox
def test_saved_book_knowledge_grounds_brief_and_attaches_page_and_official_refs(box):
    from service import iconlab_context
    root, jobs, page_path, ref_payloads = _build_saved_book_fixture(box)
    collection = "The BFG — 23 Stories"
    pid = "yoto-bfg-ch-1-1"
    _queue_fixture_project(pid, "The Witching Hour", collection, "ch-1-1", "The Witching Hour")
    cover_id, cover_data = _queue_fixture_cover(pid)
    assert iconlab_context.capabilities()["available"] is True
    out = iconlab_context.enrich_project(pid, refresh=True)
    assert out["available"] and out["changed"] and out["context"]["groundedBrief"] is True, out
    ctx = out["context"]
    assert ctx["matchedJob"] == "the-bfg-24-stories" and ctx["track"] == 1 and ctx["hasTranscript"] is True
    assert ctx["hasSavedPage"] is True and ctx["savedPageTrack"] == 1
    assert "saved audio transcript" in ctx["sourceKind"] and "saved story page" in ctx["sourceKind"]
    p = iconlab.get_project(pid, ensure_legacy=False)
    b = p["brief"]
    assert b["hero"].startswith("Sophie, a small brave orphan girl in a nightdress"), b["hero"]
    assert b["mustShow"] == "Sophie and the shadowy Giant at the window" and "Girl in the lower corner" in b["layout"]
    assert "She saw a giant walking down the street" in b["extra"] and "Grounded" in b["extra"]
    assert "Sophie sees a giant" in b["notes"] and b["palette"].startswith("#203864")
    assert p["briefOrigin"] == "grounded"
    assert p["briefHistory"] and p["briefHistory"][-1]["reason"].startswith("Grounded from saved book knowledge")
    assert any(e.get("kind") == "brief-grounded-from-book" for e in p["events"])
    # page (must use) + two official art refs fit the three-picture input; the
    # cover and the third official ref are retained but paused, never deleted.
    refs = p["references"]
    byorigin = {}
    for r in refs:
        byorigin.setdefault(r["origin"], []).append(r)
    assert len(byorigin.get("saved-book-page", [])) == 1 and len(byorigin.get("saved-research", [])) == 3
    pg = byorigin["saved-book-page"][0]
    assert pg["active"] is True and pg["role"] == "pose_composition" and pg["importance"] == "must_use"
    assert pg["kind"] == "saved page" and pg["sha256"] == iconlab._sha(page_path.read_bytes())
    assert len([r for r in refs if r["active"] is True]) == 3
    assert len([r for r in byorigin["saved-research"] if r["active"] is True]) == 2
    paused = [r for r in refs if r["active"] is False]
    assert len(paused) == 2 and all(r.get("autoPausedReason") for r in paused)
    cover = next(r for r in refs if r["id"] == cover_id)
    assert cover["active"] is False and "3-image generation limit" in cover["autoPausedReason"]
    assert (box.store / "projects" / pid / pg["file"]).read_bytes() == page_path.read_bytes()
    for src, payload in zip(sorted((root / "refs" / "the-bfg-24-stories").glob("official-*.png")), ref_payloads):
        row = next(r for r in byorigin["saved-research"] if r["provenance"]["originalFilename"] == src.name)
        assert src.read_bytes() == payload and (box.store / "projects" / pid / row["file"]).read_bytes() == payload
    # Refresh is idempotent and never appends duplicate references.
    before_refs = len(refs)
    again = iconlab_context.enrich_project(pid)
    assert again["changed"] is False
    assert len(iconlab.get_project(pid, ensure_legacy=False)["references"]) == before_refs
    # A manually edited brief is the user's: saved research may not overwrite it.
    iconlab.update_project(pid, {"brief": {"hero": "My own carefully written hero"}})
    assert iconlab._load_project(pid)["briefOrigin"] == "user"
    iconlab_context.enrich_project(pid, refresh=True)
    p3 = iconlab.get_project(pid, ensure_legacy=False)
    assert p3["brief"]["hero"] == "My own carefully written hero"
    assert p3["briefOrigin"] == "user" and p3["storyContext"]["groundedBrief"] is False
    # The second chapter matches by title, gets its own transcript/digest and
    # keeps the family-level reference art while using its distinct brief.
    _queue_fixture_project("yoto-bfg-ch-1-2", "Who?", collection, "ch-1-2", "Who?")
    _queue_fixture_cover("yoto-bfg-ch-1-2")
    out2 = iconlab_context.enrich_project("yoto-bfg-ch-1-2", refresh=True)
    assert out2["context"]["track"] == 2 and out2["context"]["groundedBrief"] is True
    p2 = iconlab.get_project("yoto-bfg-ch-1-2", ensure_legacy=False)
    assert "The BFG gently holding Sophie in one big hand" in p2["brief"]["mustShow"]
    assert "carries Sophie" in p2["brief"]["notes"]
    assert sum(1 for r in p2["references"] if r["origin"] == "saved-research" and r["active"] is True) == 3  # no saved page for track 2


@with_sandbox
def test_saved_book_intake_is_generic_with_no_title_specific_aliases(box):
    """Genericity guard: source grounding must not regress to per-book fixes."""
    from service import iconlab_context
    context_src = Path(iconlab_context.__file__).read_text(encoding="utf-8")
    core_src = Path(iconlab.__file__).read_text(encoding="utf-8")
    for banned in ("_ALIASES", "achristmascarol", "dr.-seuss-24-stories",
                   "cat-ninja-wanted-book-1", "a-christmas-carol-1843-charles-dickens"):
        assert banned not in context_src, "title-specific matcher leaked into saved-book intake: " + banned
    for banned in ("_KNOWN_BOOK_STAVES", "_known_hint", "_enrich_known_yoto_projects", "iconlab-known-book"):
        assert banned not in core_src, "title-specific story hints leaked back into Icon Lab: " + banned
    # A generic title still resolves by words + evidence without any alias table.
    _build_saved_book_fixture(box)
    p = iconlab._blank_project("generic-title-test", "Placeholder", "The BFG — 23 Stories")
    assert iconlab_context._find_job(p, iconlab_context.saved_root()) == "the-bfg-24-stories"
    # An unrelated title must not borrow that book's research.
    p2 = iconlab._blank_project("unrelated-title-test", "Placeholder", "A Completely Different Novel")
    assert iconlab_context._find_job(p2, iconlab_context.saved_root()) is None


@with_sandbox
def test_numbered_series_matcher_rejects_wrong_volumes_and_is_deterministic(box):
    """Regression for the bad bulk-queue matches found in the Qwen salvage audit."""
    from service import iconlab_context
    root = box.base / "saved-iconlib"
    jobs = box.base / "saved-jobs"
    os.environ["ICONLAB_RESEARCH_ROOT"] = str(root)
    os.environ["ICONLAB_SAVED_JOBS"] = str(jobs)
    for n in (1, 2, 3, 4, 6, 7, 8):
        write_json(jobs / ("goosebumps-classics-vol.-%d-of-8" % n) / "job.json", {
            "title": "Goosebumps Classics — Vol. %d of 8" % n,
            "chapters": [{"title": "Chapter One"}],
        })
    for n, names in ((3, "Houseboat Mystery + Mike's Mystery"),
                     (4, "Monkey Trouble + Mountain Top Mystery"),
                     (7, "Superstar Watch + The Amazing Mystery Show")):
        write_json(jobs / ("the-boxcar-children-vol.-%d-of-34" % n) / "job.json", {
            "title": "The Boxcar Children — Vol. %d of 34" % n,
            "description": names, "chapters": [{"title": "Chapter One"}],
        })
    # Leading-zero catalogue numbers resolve to the matching saved volume,
    # regardless of Python's hash seed / directory iteration order.
    for n in (1, 2, 3, 4, 6, 7, 8):
        p = {"collection": "Goosebumps Classics %02d — The title" % n}
        assert iconlab_context._find_job(p, root) == "goosebumps-classics-vol.-%d-of-8" % n
    # A number inside the subtitle ("...Living Dummy 2") must not override the
    # leading catalogue number 07 / volume 7.
    assert iconlab_context._find_job({"collection":
        "Goosebumps Classics 07 — The Werewolf of Fever Swamp & Night of the Living Dummy 2"},
        root) == "goosebumps-classics-vol.-7-of-8"
    # An individual book title cannot be captured by an arbitrary numbered
    # omnibus that only shares the series name.
    p = {"collection": "Boxcar Children: Blue Bay Mystery"}
    assert iconlab_context._find_job(p, root) is None
    # A Yoto volume whose own number is present can still find its saved set.
    p = {"collection": "The Boxcar Children — Vol. 4 of 34"}
    assert iconlab_context._find_job(p, root) == "the-boxcar-children-vol.-4-of-34"


@with_sandbox
def test_reference_url_crop_source_and_direct_pixel_icon(box):
    import requests
    pid = "reference-playground"
    _queue_fixture_project(pid, "Reference playground", "Test Book")
    # A 300×200 image with distinct regions so the saved crop can be checked.
    im = Image.new("RGB", (300, 200), (30, 80, 150))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 149, 199), fill=(210, 60, 40))
    d.ellipse((180, 30, 270, 120), fill=(245, 200, 70))
    raw_buf = io.BytesIO(); im.save(raw_buf, "PNG")
    first = iconlab.add_reference(pid, raw_buf.getvalue(), "my-source.png", "character_likeness", "must_use", "my first reference", None)
    rid = first["reference"]["id"]
    assert first["reference"]["focus"] == {"x": 0.5, "y": 0.5, "size": 1.0}

    class FakeResponse:
        def __init__(self, data, ctype="image/png", status=200):
            self.data, self.headers, self.status_code, self.ok = data, {"Content-Type": ctype}, status, 200 <= status < 300
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, n): yield self.data

    web_png = png_bytes((140, 100), 5)
    box.patch(requests, "get", lambda *a, **k: FakeResponse(web_png))
    got = iconlab.add_reference_from_url(pid, {"url": "https://images.example.test/art/hero.png",
                                                "note": "web hero art", "importance": "must_use"})
    web = got["reference"]
    assert web["filename"] == "hero.png" and web["sha256"] == iconlab._sha(web_png)
    assert web["origin"] == "user-upload" and web["provenance"]["source"] == "web-url"
    assert web["provenance"]["sourceUrl"] == "https://images.example.test/art/hero.png"
    assert web["importance"] == "must_use" and web["note"] == "web hero art"
    box.patch(requests, "get", lambda *a, **k: FakeResponse(b"<html>not an image</html>", "text/html"))
    raises(iconlab.IconLabError, lambda: iconlab.add_reference_from_url(pid, {"url": "https://example.test/page"}),
           "rather than an image")
    assert len(iconlab.get_project(pid, ensure_legacy=False)["references"]) == 2

    focus = {"x": 0.28, "y": 0.45, "size": 0.55}
    p = iconlab.update_reference(pid, web["id"], {"focus": focus})
    assert p["references"][1]["focus"] == focus
    web_before = iconlab._file_sha(box.store / "projects" / pid / web["file"])
    # Use the crop as a source: no model, no candidates yet, a new A slot in a
    # new set becomes the selected source.
    p = iconlab.make_reference_source(pid, web["id"], {"mode": "source"})
    raw = next(r for r in p["raws"] if r["origin"] == "reference-crop")
    assert raw["slot"] == "A" and raw["round"] == 1 and raw["shortlisted"] is False
    assert p["quick"]["step"] == "sources" and p["quick"]["sourceWinnerId"] == raw["id"] and p["quick"]["round"] == 1
    assert raw["referencesUsed"][0]["id"] == web["id"] and raw["referencesUsed"][0]["focus"] == focus
    assert raw["width"] == 512 and raw["height"] == 512 and p["candidates"] == []
    assert iconlab._file_sha(box.store / "projects" / pid / web["file"]) == web_before
    # Turn the same saved crop directly into pixel icons: eight ladder
    # candidates (Soft/ Balanced / Crisp / Crisp+ × Classic / Vivid).
    p = iconlab.make_reference_source(pid, web["id"], {"mode": "pixel"})
    assert len(p["raws"]) == 1 and p["quick"]["step"] == "icons"
    assert p["raws"][0]["shortlisted"] is True and len(p["candidates"]) == 8
    assert {(c["stage"], c["palette"]) for c in p["candidates"]} == {(s, c) for s in (1, 2, 3, 4) for c in ("classic", "vivid")}
    c3 = next(c for c in p["candidates"] if c["stage"] == 3 and c["palette"] == "classic")
    assert c3["url"].startswith("/api/iconlab/projects/") and c3["opaqueColours"] <= 16
    with Image.open(box.store / "projects" / pid / c3["file"]) as icon_check:
        assert icon_check.size == (16, 16) and icon_check.mode == "RGBA"
    # Crop/zoom/move again -> a new source and new candidates, old ones intact.
    iconlab.update_reference(pid, web["id"], {"focus": {"x": 0.76, "y": 0.32, "size": 0.32}})
    p2 = iconlab.make_reference_source(pid, web["id"], {"mode": "pixel"})
    assert len(p2["raws"]) == 2 and len(p2["candidates"]) == 16
    assert {r["round"] for r in p2["raws"]} == {1, 2}
    assert len({c["rawId"] for c in p2["candidates"]}) == 2


@with_sandbox
def test_book_queue_selection_bulk_start_cache_pause_resume(box):
    spawned = []
    box.patch(iconlab, "_runtime_ready", lambda *a, **k: (True, []))
    box.patch(iconlab, "_spawn_worker_locked", lambda *a, **k: spawned.append(1))
    b1, b2 = "Book One", "Book Two"
    projects = [
        ("yoto-one-ch-1-1", "First Light", b1, "ch-1-1"), ("yoto-one-ch-1-2", "Second Dark", b1, "ch-1-2"),
        ("yoto-two-ch-1-1", "Alpha", b2, "ch-1-1"), ("yoto-two-ch-1-2", "Beta", b2, "ch-1-2"),
    ]
    for pid, title, col, key in projects:
        _queue_fixture_project(pid, title, col, key, title)
        _queue_fixture_cover(pid)
    # Checkbox / shelf-expansion state persists independently of any job or milestone.
    state = iconlab.update_queue_state({"selected": [b1, b2], "expanded": {b1: True}})
    q = state["queue"]
    assert q["selected"] == [b1, b2] and q["expanded"][b1] is True
    assert q["totals"]["selectedBooks"] == 2 and q["totals"]["chapterCount"] == 4 and q["totals"]["waiting"] == 4
    assert all(b["selected"] for b in q["books"] if b["collection"] in (b1, b2))
    assert iconlab._all_jobs() == [] and (box.store / "book-queue.json").is_file()
    loaded = iconlab._queue_load()
    assert loaded["selected"] == [b1, b2] and loaded["expanded"][b1] is True
    raises(iconlab.IconLabError, lambda: iconlab.update_queue_state({"selected": ["No Such Book"]}), "not in Icon Lab")
    assert iconlab._queue_load()["selected"] == [b1, b2]
    # Load selected: all missing chapters enqueue in one call, one shared run id.
    res = iconlab.start_book_queue()
    assert res["queued"] == 4 and res["newQueued"] == 4 and res["resumed"] == 0 and res["errors"] == []
    assert len(spawned) >= 1 and iconlab._queue_context()["queueActiveCount"] == 4
    assert res["queue"]["totals"]["queued"] == 4 and res["queue"]["totals"]["waiting"] == 0
    jobs = iconlab._all_jobs()
    assert len(jobs) == 4 and len({j["queueRunId"] for j in jobs}) == 1
    assert all(j["status"] == "queued" and j["projectId"] for j in jobs)
    assert sorted(j["projectId"] for j in jobs) == sorted(p[0] for p in projects)
    # Calling load again while queued reuses the active work, never duplicates it.
    again = iconlab.start_book_queue()
    assert again["newQueued"] == 0 and again["resumed"] == 0 and again["queued"] == 0 and again["alreadyRunning"] == 4
    assert len(iconlab._all_jobs()) == 4
    # One chapter becomes fully cached (a complete A-D set exists): a later
    # load skips it instantly, so revisiting a generated book is fast.
    done_pid = projects[0][0]
    with iconlab._project_lock(done_pid):
        p = iconlab._load_project(done_pid)
        rel = "raws/cached-A.png"; (iconlab._project_dir(done_pid) / "raws").mkdir(parents=True, exist_ok=True)
        (iconlab._project_dir(done_pid) / rel).write_bytes(png_bytes((64, 64), 1))
        for slot in ("A", "B", "C", "D"):
            p["raws"].append({"id": "cached-" + slot, "slot": slot, "round": 1, "version": 1, "file": rel})
        iconlab._write_json(iconlab._project_path(done_pid), p)
    done_job = next(j for j in iconlab._all_jobs() if j["projectId"] == done_pid)
    done_job.update(status="done", resumable=False)
    iconlab._write_json(iconlab._job_path(done_job["id"]), done_job)
    cached = iconlab.start_book_queue()
    assert cached["newQueued"] == 0 and cached["resumed"] == 0 and cached["alreadyFull"] == 1 and cached["alreadyRunning"] == 3
    assert len(iconlab._all_jobs()) == 4
    cached_state = iconlab._queue_context()
    assert cached_state["totals"]["cached"] == 1 and cached_state["totals"]["queued"] == 3
    # Pause only book-queue jobs; completed artifacts are kept and matching
    # paused jobs are resumed (not duplicated) when Load selected is pressed.
    paused = iconlab.pause_book_queue()
    assert paused["activeFound"] == 3 and paused["paused"] == 3
    remaining = [j for j in iconlab._all_jobs() if j["status"] != "done"]
    assert len(remaining) == 3 and all(j["status"] == "canceled" and j["resumable"] for j in remaining)
    ps = iconlab._queue_context()
    assert ps["totals"]["paused"] == 3 and ps["totals"]["cached"] == 1 and ps["queueActiveCount"] == 0
    ids_before = sorted(j["id"] for j in iconlab._all_jobs())
    resumed = iconlab.start_book_queue()
    assert resumed["resumed"] == 3 and resumed["newQueued"] == 0 and resumed["queued"] == 3, resumed
    assert sorted(j["id"] for j in iconlab._all_jobs()) == ids_before
    after = [j for j in iconlab._all_jobs() if j["status"] != "done"]
    assert all(j["status"] == "queued" for j in after)
    # Expansion merges without dropping the other shelf or the checkbox set.
    s2 = iconlab.update_queue_state({"expanded": {b2: True}})
    assert s2["queue"]["expanded"][b1] is True and s2["queue"]["expanded"][b2] is True
    assert s2["queue"]["selected"] == [b1, b2]


@with_sandbox
def test_batch_yoto_import_adds_books_locally_without_starting_model_jobs(box):
    from service import yotolib
    spawned = []
    box.patch(iconlab, "_runtime_ready", lambda *a, **k: (True, []))
    box.patch(iconlab, "_spawn_worker_locked", lambda *a, **k: spawned.append(1))
    cover = png_bytes((120, 90), 51)

    def fake_get_card(cid):
        n = int(cid[-1])
        return {"card": {"cardId": cid, "title": "Batch Book %d" % n, "author": "Test Author"},
                "chapters": [{"key": "ch-1-%d" % i, "title": "Chapter %d of Batch %d" % (i, n),
                              "icon": "yoto:#tiny%d" % i} for i in (1, 3)]}

    box.patch(yotolib, "get_card", fake_get_card)
    box.patch(yotolib, "cover_bytes", lambda cid: (cover, "image/png"))
    box.patch(yotolib, "icon_bytes", lambda ref: icon_bytes((30, 90, 160, 255)))
    res = iconlab.start_import_batch(["Batch001", "Batch002"])
    bid = res["batch"]["id"]
    assert bid.startswith("import-") and res["batch"]["status"] == "running"
    end = time.time() + 25
    while time.time() < end:
        b = iconlab.get_import_batch(bid)
        if b["status"] != "running":
            break
        time.sleep(0.05)
    assert b["status"] == "done", b
    assert b["processed"] == 2 and b["added"] == 2 and b["failed"] == 0, b
    assert sorted(b["collections"]) == ["Batch Book 1", "Batch Book 2"]
    # Adding library books is only a local catalog import.  It must not start
    # a worker, create a queue run, or reserve any chapters for generation.
    assert b["queueAutoIcons"] is False and b["queueRunId"] == "" and b["queueQueued"] == 0, b
    projects = [p for p in iconlab.list_projects() if p["collection"].startswith("Batch Book")]
    assert sorted({p["collection"] for p in projects}) == ["Batch Book 1", "Batch Book 2"]
    assert len(projects) == 4
    assert iconlab._all_jobs() == [] and spawned == []
    q = iconlab._queue_load()
    assert q["selected"] == []
    # The index summary is compact (no per-card result array), full record is persisted.
    summary = iconlab.latest_import_batch_summary()
    assert summary["id"] == bid and summary["processed"] == 2 and "results" not in summary
    assert iconlab.get_import_batch(bid)["results"] and len(iconlab.get_import_batch(bid)["results"]) == 2
    raises(iconlab.IconLabError, lambda: iconlab.start_import_batch([]), "at least one")
    raises(iconlab.IconLabError, lambda: iconlab.start_import_batch(["x"]), "valid Yoto card id")
    raises(iconlab.IconLabError, lambda: iconlab.get_import_batch("not-a-batch"), "does not exist")


@with_sandbox
def test_auto_make_icon_options_from_complete_queue_job_and_worker_finalize(box):
    pid = "auto-pipeline-test"
    _queue_fixture_project(pid, "Auto pipeline chapter", "Auto Pipeline Book")
    p = iconlab._load_project(pid)
    jid = "job-20261221-000000-auto01"
    raw_ids = []
    for i, slot in enumerate("ABCD"):
        rid = iconlab_worker._raw_id(jid, slot)
        raw_ids.append(rid)
        rel = "raws/%s.png" % rid
        dest = iconlab._project_dir(pid) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = png_bytes((96, 96), 70 + i)
        dest.write_bytes(data)
        p["raws"].append({
            "id": rid, "slot": slot, "round": 1, "version": 1, "label": "%s · Round 1 · v1" % slot,
            "origin": "generated-starter", "jobId": jid, "file": rel, "sha256": iconlab._sha(data),
            "bytes": len(data), "width": 96, "height": 96, "createdAt": iconlab.utcnow(),
            "shortlisted": False, "mark": "", "feedback": "", "feedbackHistory": [],
            "parentRawId": None, "feedbackUsed": "", "briefSnapshot": p["brief"],
            "generation": {}, "referencesUsed": [],
        })
    p["quick"] = {"step": "sources", "round": 1, "palette": "classic", "sourceWinnerId": ""}
    iconlab._write_json(iconlab._project_path(pid), p)
    iconlab._write_json(iconlab._job_path(jid), {
        "id": jid, "kind": "starters", "projectId": pid, "autoIcons": True,
        "queueRunId": "queue-test-auto", "status": "running", "options": {},
        "progress": {"completed": 4, "total": 4, "completedSlots": ["A", "B", "C", "D"],
                     "phase": "running", "label": "Generating D"},
    })
    iconlab_worker._finalize_job(jid, "done")
    job = iconlab._read_json(iconlab._job_path(jid))
    assert job["status"] == "done" and job["autoIconsResult"]["made"] is True
    assert job["autoIconsResult"]["candidatesAdded"] == 8
    assert "pixel icon options ready" in job["progress"]["label"]
    p = iconlab.get_project(pid, ensure_legacy=False)
    assert p["quick"]["step"] == "icons" and p["quick"]["sourceWinnerId"] == raw_ids[0]
    raw_a = next(r for r in p["raws"] if r["id"] == raw_ids[0])
    assert raw_a["shortlisted"] is True
    assert all(not r["shortlisted"] for r in p["raws"] if r["id"] != raw_ids[0])
    assert p["winner"] is None and p["approval"] is None and p["applies"] == []
    assert len(p["candidates"]) == 8 and all(c["rawId"] == raw_ids[0] for c in p["candidates"])
    assert {(c["stage"], c["palette"]) for c in p["candidates"]} == {(s, c) for s in (1, 2, 3, 4) for c in ("classic", "vivid")}
    assert any(e["kind"] == "auto-icon-options-ready" for e in p["events"])
    assert p["autoIconOptions"]["sourceRawId"] == raw_ids[0]
    # Re-finalising/re-running is idempotent: no duplicate candidates.
    again = iconlab.auto_make_icon_options(pid, job_id=jid)
    assert again["made"] is False and "already" in again["reason"]
    assert len(iconlab.get_project(pid, ensure_legacy=False)["candidates"]) == 8
    # Cached complete set without any candidates gets the same CPU-only options.
    pid2 = "auto-pipeline-cached"
    _queue_fixture_project(pid2, "Cached chapter", "Auto Pipeline Cached")
    p2 = iconlab._load_project(pid2)
    rel = "raws/cached-set.png"
    dest = iconlab._project_dir(pid2) / rel; dest.parent.mkdir(parents=True, exist_ok=True)
    data = png_bytes((80, 80), 83); dest.write_bytes(data)
    for i, slot in enumerate("ABCD"):
        p2["raws"].append({"id": "cached-" + slot, "slot": slot, "round": 1, "version": 1,
                           "file": rel, "jobId": "", "mark": "", "shortlisted": False})
    iconlab._write_json(iconlab._project_path(pid2), p2)
    made = iconlab.auto_make_icon_options(pid2)
    assert made["made"] is True and made["sourceRawId"] == "cached-A"
    p2 = iconlab.get_project(pid2, ensure_legacy=False)
    assert len(p2["candidates"]) == 8 and p2["quick"]["step"] == "icons" and p2["winner"] is None
    skipped = iconlab.auto_make_icon_options(pid2)
    assert skipped["made"] is False and "already exist" in skipped["reason"]


@with_sandbox
def test_normal_source_job_waits_for_a_human_favourite_before_making_icons(box):
    """The many-books queue generates four sources, then stops for review."""
    pid = "sources-first-test"
    _queue_fixture_project(pid, "Sources first chapter", "Sources First Book")
    p = iconlab._load_project(pid)
    jid = "job-20261221-000000-src001"
    raw_ids = []
    for i, slot in enumerate("ABCD"):
        rid = iconlab_worker._raw_id(jid, slot)
        raw_ids.append(rid)
        rel = "raws/%s.png" % rid
        dest = iconlab._project_dir(pid) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = png_bytes((96, 96), 30 + i)
        dest.write_bytes(data)
        p["raws"].append({
            "id": rid, "slot": slot, "round": 1, "version": 1, "label": "%s · Round 1 · v1" % slot,
            "origin": "generated-starter", "jobId": jid, "file": rel, "sha256": iconlab._sha(data),
            "bytes": len(data), "width": 96, "height": 96, "createdAt": iconlab.utcnow(),
            "shortlisted": False, "mark": "", "feedback": "", "feedbackHistory": [],
            "parentRawId": None, "feedbackUsed": "", "briefSnapshot": p["brief"],
            "generation": {"engine": iconlab.MINIMAX_IMAGE_ENGINE}, "referencesUsed": [],
        })
    p["quick"] = {"step": "sources", "round": 1, "palette": "classic", "sourceWinnerId": ""}
    iconlab._write_json(iconlab._project_path(pid), p)
    iconlab._write_json(iconlab._job_path(jid), {
        "id": jid, "kind": "starters", "projectId": pid, "queueRunId": "queue-test-sources",
        "status": "running", "options": {"engine": iconlab.MINIMAX_IMAGE_ENGINE},
        "progress": {"completed": 4, "total": 4, "completedSlots": ["A", "B", "C", "D"],
                     "phase": "running", "label": "Generating D"},
    })
    iconlab_worker._finalize_job(jid, "done")
    job = iconlab._read_json(iconlab._job_path(jid))
    assert job["status"] == "done" and "autoIconsResult" not in job
    p = iconlab.get_project(pid, ensure_legacy=False)
    assert p["candidates"] == [] and p["winner"] is None
    assert p["quick"] == {"step": "sources", "round": 1, "palette": "classic", "sourceWinnerId": ""}
    assert all(not r.get("shortlisted") for r in p["raws"])
    # Only after a human selects source B and asks for icons are candidates built.
    p = iconlab.update_project(pid, {"quick": {"sourceWinnerId": raw_ids[1]}}, ensure_legacy=False)
    assert p["quick"]["sourceWinnerId"] == raw_ids[1] and p["candidates"] == []
    p = iconlab.shortlist_raw(pid, raw_ids[1], {"confirm": True})
    assert len(p["candidates"]) == 8 and all(c["rawId"] == raw_ids[1] for c in p["candidates"])
    assert p["winner"] is None and p["approval"] is None and p["applies"] == []
    assert [r["id"] for r in p["raws"] if r.get("shortlisted")] == [raw_ids[1]]


def test_minimax_h3_image_graph_and_prompt_contract():
    h3 = iconlab._default_image_options(iconlab.MINIMAX_IMAGE_ENGINE)
    assert h3["engine"] == "minimax_h3_image" and h3["steps"] == 6 and h3["cfg"] == 1.0
    assert h3["backend"] == "sdcpp" and h3["model"] == "minimax_h3_image_pruned-UD-Q2_K_XL.gguf" and h3["size"] == 512
    assert h3["textEncoder"] == "qwen3vl_32b_minimax_h3-Q2_K_M.gguf"
    assert h3["vae"] == "minimax_h3_image_vae_fp16.safetensors" and "lora" not in h3
    # Text-to-image is allowed (no reference is required) and uses H3's own
    # conditioning / 24-channel latent node rather than Qwen's image encoder.
    wf0 = iconlab_worker.build_workflow([], "A friendly green ghost at a feast.", "", 42, "iconlab/job-A", h3)
    classes = [n["class_type"] for n in wf0.values()]
    for cls in ("UnetLoaderGGUF", "CLIPLoader", "VAELoader", "MiniMaxH3ImageConditioning",
                "ConditioningZeroOut", "KSampler", "VAEDecode", "SaveImage"):
        assert cls in classes, cls
    for cls in ("TextEncodeQwenImageEditPlus", "LoraLoaderModelOnly", "FluxKontextMultiReferenceLatentMethod"):
        assert cls not in classes, cls
    assert wf0["clip"]["inputs"]["type"] == "minimax"
    assert wf0["clip"]["inputs"]["clip_name"] == "qwen3vl_32b_minimax_h3-Q2_K_M.gguf"
    assert wf0["vae"]["inputs"]["vae_name"] == "minimax_h3_image_vae_fp16.safetensors"
    assert wf0["sampler"]["inputs"]["steps"] == 6 and wf0["sampler"]["inputs"]["cfg"] == 1.0
    assert wf0["sampler"]["inputs"]["sampler_name"] == "euler" and wf0["sampler"]["inputs"]["scheduler"] == "simple"
    assert wf0["sampler"]["inputs"]["latent_image"] == ["positive", 1]
    assert not any(k.startswith("images.image_") for k in wf0["positive"]["inputs"])
    refs = ["iconlab/job/pic-%02d.png" % i for i in range(1, 5)]
    wf = iconlab_worker.build_workflow(refs, "Use <Picture 1> and <Picture 2>.", "", 7, "iconlab/job-B", h3)
    for i in range(1, 5):
        assert wf["positive"]["inputs"]["images.image_%d" % i] == ["load%d" % i, 0]
        assert wf["load%d" % i]["inputs"]["image"] == refs[i - 1]
    wf16 = iconlab_worker.build_workflow(["ref-%d.png" % i for i in range(16)], "p", "", 1, "x", h3)
    assert sum(1 for k in wf16 if k.startswith("images.image_") is False and k.startswith("load")) == 16
    raises(Exception, lambda: iconlab_worker.build_workflow(["ref-%d.png" % i for i in range(17)], "p", "", 1, "x", h3), "at most 16")
    # Old queued jobs without an engine stay on the proven Qwen graph/options.
    legacy = {"model": "qwen-image-edit-2511-Q2_K.gguf", "size": 384}
    assert not iconlab_worker._is_h3_image(legacy)
    wfq = iconlab_worker.build_workflow(["one.png"], "p", "negative", 1, "x", legacy)
    assert wfq["unet"]["class_type"] == "UnetLoaderGGUFDynamicVRAM"
    # H3 prompts use its <Picture N> convention, fold guardrails into the
    # positive prompt, and never pass an ignored negative prompt.
    job = {"kind": "starters", "round": 2, "seedBase": 1000, "options": h3, "title": "Lavender",
           "slots": [{"slot": s, "version": 1} for s in "ABCD"],
           "brief": {"hero": "Lavender, a brave schoolgirl in a blue dress, holding a jar",
                     "mustShow": "Lavender and the glowing newt", "palette": "green, gold",
                     "extra": "Ground the illustration in this chapter's actual story moment.",
                     "style": "Chunky flat storybook cartoon", "layout": "one simple scene",
                     "notes": "She hides the newt in a pencil box.", "negative": "text, logo, Lavender"},
           "references": [{"id": "src-01", "filename": "newt.jpg", "importance": "must_use",
                           "role": "character_likeness", "note": "green newt"},
                          {"id": "up-2", "filename": "pose.png", "importance": "inspiration_only",
                           "role": "pose_composition", "note": "low angle"}]}
    specs = iconlab_worker.build_starter_prompts(job)
    assert len(specs) == 4 and len({s["prompt"] for s in specs}) == 4
    for spec in specs:
        assert spec["negativePrompt"] == ""
        assert "<Picture 1> is a MUST USE" in spec["prompt"]
        assert "<Picture 2> is INSPIRATION ONLY" in spec["prompt"]
        assert "Avoid:" in spec["prompt"] and "No lettering" in spec["prompt"]
    assert "Lavender" not in iconlab_worker._h3_avoid_items(job)
    rj = dict(job, kind="refine", feedback="Make the newt friendlier", seedBase=2000,
              parentRaw={"id": "raw-abc-A", "slot": "A", "round": 1, "version": 1},
              slots=[{"slot": "A", "version": 2}], references=job["references"][:1])
    rp = iconlab_worker.build_refine_prompt(rj)
    assert rp["negativePrompt"] == "" and "Refine <Picture 1>" in rp["prompt"]
    assert "<Picture 2> is a MUST USE" in rp["prompt"] and "Make the newt friendlier" in rp["prompt"]


@with_sandbox
def test_minimax_h3_runtime_preference_and_sixteen_ref_job(box):
    fake = box.base / "h3-models"
    fake.mkdir(parents=True)
    for name in ("minimax_h3_image_pruned-UD-Q2_K_XL.gguf", "qwen3vl_32b_minimax_h3-Q2_K_M.gguf",
                 "minimax_h3_image_vae_fp16.safetensors", "sd-server.py"):
        (fake / name).write_bytes(b"h3 stub")
    os.environ["ICONLAB_H3_MODEL_DIR"] = str(fake)
    os.environ["ICONLAB_SDCPP_SERVER"] = str(fake / "sd-server.py")
    os.environ.pop("ICONLAB_IMAGE_ENGINE", None)
    ready, missing = iconlab._runtime_ready()
    assert ready and not missing, missing
    assert iconlab._preferred_image_engine() == iconlab.MINIMAX_IMAGE_ENGINE
    st = iconlab.engine_status()
    assert st["imageEngine"] == "minimax_h3_image" and st["maxInputReferences"] == 16
    assert st["models"]["image"]["name"] == "minimax_h3_image_pruned-UD-Q2_K_XL.gguf"
    assert {k: v["present"] for k, v in st["models"].items()} == {"image": True, "textEncoder": True, "vae": True}
    assert st["engines"]["minimax_h3_image"]["binary"]["present"] is True
    assert st["engines"]["qwen_image_edit"]["available"] is False
    assert iconlab._image_engine_limit("qwen_image_edit") == 3
    iconlab.get_project("seuss-20")
    pid = "seuss-20"
    ids = [r["id"] for r in iconlab._load_project(pid)["references"] if r.get("active", True)]
    for i in range(3):
        added = iconlab.add_reference(pid, png_bytes((64, 64), 50 + i), "extra-%d.png" % i,
                                      "character_likeness", "inspiration_only", "extra cue %d" % i, None)
        ids.append(added["reference"]["id"])
    assert len(ids) == 4
    box.patch(iconlab, "_spawn_worker_locked", lambda *a, **k: None)
    job = iconlab.enqueue_job(pid, {"kind": "starters", "referenceIds": ids})
    assert len(job["references"]) == 4 and job["options"]["engine"] == "minimax_h3_image"
    assert job["options"]["steps"] == 6 and job["options"]["cfg"] == 1.0 and job["options"]["size"] == 512
    assert job["options"]["backend"] == "sdcpp"
    # Explicit rollback to Qwen keeps its 3-picture contract.
    os.environ["ICONLAB_IMAGE_ENGINE"] = "qwen_image_edit"
    assert iconlab._preferred_image_engine() == "qwen_image_edit"
    with iconlab._project_lock("matilda-11"):
        # Avoid the active test job in the same sandbox; validate the helper
        # that enqueue uses for the legacy engine.
        assert iconlab._image_engine_limit(iconlab._preferred_image_engine()) == 3


def test_saved_art_caption_ranking_and_cliffhanger_brief_guard():
    from service import iconlab_context
    names = ["official-01.jpg", "official-02.jpg", "official-03.jpg"]
    md = (
        "# The Clockmaker's Apprentice — research\n\n## Official art & sources\n"
        "- refs/the-clockmaker/ official-01.jpg (Victorian engraving \"The Clockmaker and the Silver Key\"), "
        "refs/the-clockmaker/ official-02.jpg (Victorian engraving \"The Midnight Airship at the Clock Tower\"), "
        "refs/the-clockmaker/ official-03.jpg (Victorian engraving \"The Brass Automaton at the Broken Gate\")\n\n"
        "## Recurring characters — official look\n"
        "- The Clockmaker: old and kind with round spectacles.\n"
        "- Ghost of Spring: small figure in a blossom robe.\n"
        "- Ghost of Summer: giant in a sunflower crown.\n"
        "- Ghost of Winter: silent hooded figure with icicles.\n\n"
        "## Story\nThe clockmaker winds a silver key at midnight.\n"
    )
    profile = iconlab_context._caption_profile([Path(n) for n in names], md)
    assert profile["captioned"] is True
    key = iconlab_context._art_relevance("official-01.jpg", profile,
                                         "The Clockmaker and the Silver Key\nThe old clockmaker turns a silver key.")
    air = iconlab_context._art_relevance("official-02.jpg", profile,
                                         "The Midnight Airship\nThe airship reaches the clock tower at midnight.")
    auto = iconlab_context._art_relevance("official-03.jpg", profile,
                                          "The Brass Automaton\nThe brass automaton waits at the broken gate.")
    garden = iconlab_context._art_relevance("official-01.jpg", profile, "The Quiet Garden\nFlowers grow beside a fence.")
    assert key["matched"] and key["phrase"] >= 2 and key["score"] > 0
    assert air["matched"] and auto["matched"] and not garden["matched"]
    assert not iconlab_context._art_relevance("official-03.jpg", profile,
                                              "The Summer Festival\nA giant in a sunflower crown.")["matched"]
    # A chapter title calling for the SECOND spirit, while the saved brief is
    # about a hooded closing cliffhanger and the editable brief already names
    # the canonical summer ghost: keep the specific editable brief.
    entry = {"main_idea": "A hooded figure glides in as the bell fades.",
             "key_element": {"label": "A tall hooded figure approaching through mist"},
             "icon_brief": {"subject": "A tall hooded figure in grey mist",
                            "action": "gliding forward", "props": ["mist"], "avoid": ["text"]}}
    old = {"hero": "A jolly giant Ghost of Summer in a sunflower crown beside a child",
           "mustShow": "the sunflower crown and smiling giant", "negative": "text",
           "style": "Bold storybook cartoon"}
    assert iconlab_context._canonical_ordinal_character("Chapter Two · The Second Spirit", md) == "Ghost of Summer"
    assert iconlab_context._compose_brief(entry, {}, "", {}, old, research_md=md,
                                          project_title="Chapter Two · The Second Spirit") == {}
    # With no prior correct brief it still composes from saved knowledge.
    fresh = dict(old, hero="A generic figure in a misty wood")
    composed = iconlab_context._compose_brief(entry, {}, "", {}, fresh, research_md=md,
                                              project_title="Chapter Two · The Second Spirit")
    assert "hooded figure" in composed["hero"]


FAKE_SDCPP = r'''
import argparse, base64, io, json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser()
parser.add_argument("--listen-ip", default="127.0.0.1")
parser.add_argument("--listen-port", type=int, default=1234)
args, unknown = parser.parse_known_args()
root = Path.cwd()
events = root / "fake-sdcpp-events.jsonl"
requests_log = root / "fake-sdcpp-requests.jsonl"
(root / "fake-sdcpp.pid").write_text(str(os.getpid()), encoding="utf-8")
STATE = {"count": 0, "jobs": {}}

def event(kind, **kw):
    with events.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": kind, "pid": os.getpid(), **kw}) + "\n")

event("started", port=args.listen_port)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def sendj(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path == "/sdcpp/v1/capabilities":
            return self.sendj({"current_mode": "img_gen", "samplers": ["euler"], "schedulers": ["discrete"]})
        if self.path.startswith("/sdcpp/v1/jobs/"):
            jid = self.path.rsplit("/", 1)[-1]
            if jid in STATE["jobs"]:
                return self.sendj(STATE["jobs"][jid])
            return self.sendj({"error": "not found"}, 404)
        return self.sendj({}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/sdcpp/v1/img_gen":
            STATE["count"] += 1
            count = STATE["count"]
            jid = "fake-sdcpp-job-%d" % count
            with requests_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(body) + "\n")
            im = Image.new("RGB", (96, 96), (250, 190, 70) if count % 2 else (40, 110, 160))
            d = ImageDraw.Draw(im)
            d.ellipse((17, 13, 76, 75), fill=(240, 92, 78))
            d.rectangle((29, 53, 65, 62), fill=(30, 190, 110))
            buf = io.BytesIO(); im.save(buf, "PNG")
            STATE["jobs"][jid] = {
                "id": jid, "kind": "img_gen", "status": "completed",
                "result": {"images": [{"index": 0, "b64_json": base64.b64encode(buf.getvalue()).decode("ascii")}],
                           "output_format": "png"}, "error": None,
            }
            event("generated", job_id=jid, count=count, refs=len(body.get("ref_images") or []),
                  seed=body.get("seed"), width=body.get("width"), height=body.get("height"))
            return self.sendj({"id": jid, "kind": "img_gen", "status": "queued",
                               "poll_url": "/sdcpp/v1/jobs/" + jid}, 202)
        if self.path.startswith("/sdcpp/v1/jobs/") and self.path.endswith("/cancel"):
            return self.sendj({"ok": True})
        return self.sendj({}, 404)

server = ThreadingHTTPServer((args.listen_ip, args.listen_port), Handler)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
'''


@with_sandbox
def test_real_worker_process_runs_minimax_h3_image_via_sdcpp(box):
    models = box.base / "fake-h3-models"
    models.mkdir(parents=True)
    for name in ("minimax_h3_image_pruned-UD-Q2_K_XL.gguf", "qwen3vl_32b_minimax_h3-Q2_K_M.gguf",
                 "minimax_h3_image_vae_fp16.safetensors"):
        (models / name).write_bytes(b"stub for lifecycle test only")
    fake_server = box.base / "fake-sd-server.py"
    fake_server.write_text(FAKE_SDCPP, encoding="utf-8")
    os.environ["ICONLAB_H3_MODEL_DIR"] = str(models)
    os.environ["ICONLAB_SDCPP_SERVER"] = str(fake_server)
    os.environ.pop("ICONLAB_IMAGE_ENGINE", None)
    iconlab.get_project("seuss-20")
    assert iconlab.engine_status()["imageEngine"] == "minimax_h3_image"
    job = None
    try:
        job = iconlab.enqueue_job("seuss-20", {"kind": "starters", "guidance": "A bold simple silhouette."})
        jid = job["id"]; final = job; deadline = time.time() + 35
        while time.time() < deadline:
            final = iconlab.get_job(jid)
            if final["status"] in ("done", "error", "canceled", "interrupted") and iconlab.engine_status()["state"] == "idle_stopped":
                break
            time.sleep(0.08)
        assert final["status"] == "done", (final.get("status"), final.get("error"), final.get("progress"),
                                            (box.store / "logs" / "worker.log").read_text(errors="replace")[-2500:])
        p = iconlab.get_project("seuss-20")
        generated = [r for r in p["raws"] if r.get("jobId") == jid]
        assert len(generated) == 4
        for raw in generated:
            g = raw["generation"]
            assert g["engine"] == "minimax_h3_image" and g["backend"] == "sdcpp"
            assert g["source"].startswith("Local MiniMax-H3-Image")
            assert g["model"] == "minimax_h3_image_pruned-UD-Q2_K_XL.gguf" and g["steps"] == 6 and g["cfg"] == 1.0
            assert g["vae"] == "minimax_h3_image_vae_fp16.safetensors" and g["textEncoder"] == "qwen3vl_32b_minimax_h3-Q2_K_M.gguf"
            assert g["lora"] is None and g["loader"] == "stable-diffusion.cpp sd-server" and g["referenceMethod"] == "minimax_refs"
            assert "<Picture 1> is a MUST USE" in g["prompt"] and g["negativePrompt"] == ""
        events = [json.loads(line) for line in (box.base / "fake-sdcpp-events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert [e["event"] for e in events].count("started") == 1
        generated_events = [e for e in events if e["event"] == "generated"]
        assert len(generated_events) == 4 and all(e["refs"] == 1 for e in generated_events)
        payloads = [json.loads(line) for line in (box.base / "fake-sdcpp-requests.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(payloads) == 4 and len({x["prompt"] for x in payloads}) == 4 and len({x["seed"] for x in payloads}) == 4
        for payload in payloads:
            assert payload["width"] == 512 and payload["height"] == 512 and payload["batch_count"] == 1
            assert payload["output_format"] == "png" and len(payload["ref_images"]) == 1
            assert payload["ref_images"][0].startswith("data:image/png;base64,")
            sp = payload["sample_params"]
            assert sp["sample_method"] == "euler" and sp["sample_steps"] == 6
            assert len(sp["custom_sigmas"]) == 7 and sp["custom_sigmas"][-1] == 0.0
            assert sp["guidance"]["txt_cfg"] == 1.0 and sp["guidance"]["img_cfg"] == 1.0
            assert "<Picture 1> is a MUST USE" in payload["prompt"]
        st = iconlab.engine_status()
        assert st["state"] == "idle_stopped" and st["workerPid"] is None and st["activeJob"] == ""
        assert not (box.store / "worker.pid").exists()
        assert not iconlab._pid_alive((box.base / "fake-sdcpp.pid").read_text().strip() and int((box.base / "fake-sdcpp.pid").read_text().strip()))
    finally:
        # If an assertion failed mid-run, do not leave a temp worker holding GPU/RAM.
        pidinfo = iconlab._read_pid()
        if pidinfo and pidinfo.get("pid"):
            iconlab._terminate_pid_tree(int(pidinfo["pid"]))
        deadline = time.time() + 5
        while time.time() < deadline and iconlab._pid_path().exists():
            time.sleep(0.1)


@with_sandbox
def test_opt_in_lean_two_source_job_prompts_progress_and_auto_options(box):
    """sourceCount=2 is a real two-raw contract; four remains the default."""
    iconlab.get_project("seuss-20")
    box.patch(iconlab, "_runtime_ready", lambda *a, **k: (True, []))
    box.patch(iconlab, "_spawn_worker_locked", lambda *a, **k: None)
    job = iconlab.enqueue_job("seuss-20", {"kind": "starters", "sourceCount": 2,
                                           "autoIcons": True, "guidance": "One bold simple silhouette."})
    assert job["sourceCount"] == 2 and job["totalOutputs"] == 2
    assert [s["slot"] for s in job["slots"]] == ["A", "B"]
    assert job["progress"]["total"] == 2 and len(job["progress"]["completedSlots"]) == 0
    specs = iconlab_worker.build_starter_prompts(job)
    assert len(specs) == 2 and [s["slot"] for s in specs] == ["A", "B"]
    assert len({s["seed"] for s in specs}) == 2
    assert all("set of 2" in s["prompt"] for s in specs)
    # Checkpoint two fake generated raws exactly as the worker does, then finalize.
    with iconlab._project_lock("seuss-20"):
        project = iconlab._load_project("seuss-20")
        for index, slot in enumerate("AB"):
            raw_id = iconlab_worker._raw_id(job["id"], slot)
            rel = "raws/%s.png" % raw_id
            dest = iconlab._project_dir("seuss-20") / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = png_bytes((96, 96), 70 + index)
            dest.write_bytes(data)
            project["raws"].append({
                "id": raw_id, "slot": slot, "round": job["round"], "version": job["slots"][index]["version"],
                "label": "%s · lean fixture" % slot, "origin": "generated-starter", "jobId": job["id"],
                "file": rel, "sha256": iconlab._sha(data), "bytes": len(data), "width": 96, "height": 96,
                "createdAt": iconlab.utcnow(), "shortlisted": False, "mark": "", "feedback": "",
                "feedbackHistory": [], "parentRawId": None, "feedbackUsed": "",
                "briefSnapshot": project["brief"], "generation": {"engine": iconlab.MINIMAX_IMAGE_ENGINE},
                "referencesUsed": [],
            })
        iconlab._write_json(iconlab._project_path("seuss-20"), project)
    raw_job = iconlab._read_json(iconlab._job_path(job["id"]))
    raw_job["status"] = "running"
    raw_job["progress"].update(completed=2, total=2, completedSlots=["A", "B"], phase="running", label="Generating B")
    raw_job["results"] = [{"slot": s, "rawId": iconlab_worker._raw_id(job["id"], s)} for s in ("A", "B")]
    iconlab._write_json(iconlab._job_path(job["id"]), raw_job)
    iconlab_worker._finalize_job(job["id"], "done")
    done = iconlab._read_json(iconlab._job_path(job["id"]))
    assert done["status"] == "done" and done["progress"]["completed"] == 2 and done["progress"]["total"] == 2
    assert done["results"] and [r["slot"] for r in done["results"]] == ["A", "B"]
    assert done["autoIconsResult"]["made"] is True and done["autoIconsResult"]["candidatesAdded"] == 8
    final = iconlab.get_project("seuss-20", ensure_legacy=False)
    generated = [r for r in final["raws"] if r.get("jobId") == job["id"]]
    assert len(generated) == 2 and sum(1 for r in generated if r.get("shortlisted")) == 1
    assert len([c for c in final["candidates"] if c.get("rawId") == done["autoIconsResult"]["sourceRawId"]]) == 8
    assert final["winner"] is None and final["approval"] is None and final["applies"] == []
    # Clamp to 2..4 and reject junk without changing the default four-slot path.
    iconlab.get_project("seuss-16")
    j4 = iconlab.enqueue_job("seuss-16", {"kind": "starters", "sourceCount": 99})
    assert [s["slot"] for s in j4["slots"]] == ["A", "B", "C", "D"] and j4["sourceCount"] == 4
    iconlab.get_project("seuss-15")
    j2 = iconlab.enqueue_job("seuss-15", {"kind": "starters", "sourceCount": -7})
    assert [s["slot"] for s in j2["slots"]] == ["A", "B"] and j2["sourceCount"] == 2
    iconlab.get_project("seuss-01")
    raises(iconlab.IconLabError, lambda: iconlab.enqueue_job("seuss-01", {"kind": "starters", "sourceCount": "many"}),
           "sourceCount")
    # A chapter is considered filled after its own lean set (2 slots), not four.
    assert iconlab._has_full_source_set({"raws": [{"round": 1, "slot": "A"}, {"round": 1, "slot": "B"}]}) is True
    assert iconlab._has_full_source_set({"raws": [{"round": 1, "slot": "A"}]}) is False


@with_sandbox
def test_accepted_publication_requires_confirmation_backs_up_and_can_roll_back(box):
    """Saving a winner stays local; a confirmed batch writes only bound cards."""
    from service import yotolib
    pid = "seuss-16"
    original = icon_bytes((52, 110, 180, 255))
    pngs = {}
    title = "Dr. Seuss - The Cat in the Hat"
    live_raw = {"cardId": "AbC12", "title": "Dr. Seuss Favourites", "metadata": {"private": "backup only"}, "content": {"chapters": [
        {"key": "ch-1-16", "title": title, "display": {"icon16x16": "yoto:#old16"},
         "tracks": [{"key": "tr-1-16", "display": {"icon16x16": "yoto:#old16"}}]},
    ]}}
    calls = {"set": 0, "write": 0}
    box.patch(yotolib, "get_card", lambda cid: {
        "card": {"cardId": cid, "title": "Dr. Seuss Favourites", "author": "Dr. Seuss"},
        "chapters": [{"key": "ch-1-16", "title": title, "icon": "yoto:#old16", "tracks": 1}]})
    box.patch(yotolib, "_raw_card", lambda cid: copy.deepcopy(live_raw))
    box.patch(yotolib, "icon_bytes", lambda ref: original if ref in ("old16", "yoto:#old16") else pngs["new"])
    box.patch(yotolib, "_client", lambda: object())
    def fake_set_icon(card_id, chapter_key, data):
        calls["set"] += 1
        assert card_id == "AbC12" and chapter_key == "ch-1-16" and data == pngs["new"]
        for ch in live_raw["content"]["chapters"]:
            if ch["key"] == chapter_key:
                ch["display"]["icon16x16"] = "yoto:#freshnew"
                for tr in ch["tracks"]:
                    tr["display"]["icon16x16"] = "yoto:#freshnew"
        return {"chapters": [{"key": chapter_key, "title": title, "icon": "yoto:#freshnew"}]}
    def fake_write(raw, client):
        calls["write"] += 1
        live_raw["content"]["chapters"] = copy.deepcopy(raw["content"]["chapters"])
    box.patch(yotolib, "set_icon", fake_set_icon)
    box.patch(yotolib, "_write", fake_write)
    iconlab.get_project(pid)
    p = iconlab.choose_winner(pid, {"candidateId": "raw-archive--s3-classic"})
    cand = next(c for c in p["candidates"] if c["id"] == "raw-archive--s3-classic")
    pngs["new"] = (box.store / "projects" / pid / cand["file"]).read_bytes()
    assert calls["set"] == 0
    iconlab.accept_chosen_winners([pid])
    # Accepted but not linked: never ready and never silently published.
    board = iconlab.publish_board()
    assert board["counts"]["readyToPublish"] == 0 and board["counts"]["needsLiveCard"] == 1
    iconlab.bind_project(pid, {"cardId": "AbC12", "chapterKey": "ch-1-16"})
    board = iconlab.publish_board()
    assert board["counts"]["readyToPublish"] == 1 and board["readyProjectIds"] == [pid]
    raises(iconlab.IconLabError, lambda: iconlab.publish_accepted_winners([pid], confirm=False), "Confirmation is required")
    assert calls["set"] == 0 and iconlab.publish_board()["counts"]["readyToPublish"] == 1
    res = iconlab.publish_accepted_winners([pid], confirm=True)
    assert res["ok"] is True and res["appliedCount"] == 1 and calls["set"] == 1, res
    assert res["publish"]["counts"]["onCards"] == 1 and res["publish"]["counts"]["readyToPublish"] == 0
    fresh = iconlab.get_project(pid)
    assert fresh["state"] == "applied"
    rec = fresh["applies"][-1]
    assert rec["backupId"] and rec["candidateSha256"] == cand["sha256"]
    backup = next(b for b in fresh["backups"] if b["id"] == rec["backupId"])
    assert backup["oldIconSha256"] == iconlab._sha(original) and backup["source"] == "accepted-winner batch publication"
    assert (box.store / "projects" / pid / backup["oldIconFile"]).read_bytes() == original
    assert (box.store / "projects" / pid / backup["rawCardFile"]).is_file()
    # Asking again is idempotent and does not upload or rewrite.
    again = iconlab.publish_accepted_winners([pid], confirm=True)
    assert again["appliedCount"] == 0 and again["skippedCount"] == 1 and calls["set"] == 1
    # Ordinary rollback restores the old chapter/track icon fields from the backup.
    rolled = iconlab.rollback_replacement(pid)
    assert rolled["state"] == "winner_chosen"
    assert live_raw["content"]["chapters"][0]["display"]["icon16x16"] == "yoto:#old16"
    assert live_raw["content"]["chapters"][0]["tracks"][0]["display"]["icon16x16"] == "yoto:#old16"
    assert calls["write"] == 1 and iconlab.publish_board()["counts"]["readyToPublish"] == 1


@with_sandbox
def test_existing_live_match_is_recorded_without_upload_or_fake_rollback(box):
    from service import yotolib
    pid = "seuss-16"
    title = "Dr. Seuss - The Cat in the Hat"
    box.patch(yotolib, "get_card", lambda cid: {
        "card": {"cardId": cid, "title": "Dr. Seuss Favourites", "author": "Dr. Seuss"},
        "chapters": [{"key": "ch-1-16", "title": title, "icon": "yoto:#old16", "tracks": 1}]})
    box.patch(yotolib, "icon_bytes", lambda mid: icon_bytes((52, 110, 180, 255)))
    iconlab.get_project(pid)
    p = iconlab.choose_winner(pid, {"candidateId": "raw-archive--s3-classic"})
    expected = (box.store / "projects" / pid / next(c for c in p["candidates"] if c["id"] == "raw-archive--s3-classic")["file"]).read_bytes()
    iconlab.accept_chosen_winners([pid])
    iconlab.bind_project(pid, {"cardId": "AbC12", "chapterKey": "ch-1-16"})
    raw = {"cardId": "AbC12", "content": {"chapters": [{"key": "ch-1-16", "title": title, "display": {"icon16x16": "yoto:#liveaccepted"}}]}}
    box.patch(yotolib, "_raw_card", lambda cid: copy.deepcopy(raw))
    box.patch(yotolib, "icon_bytes", lambda mid: expected)
    box.patch(yotolib, "set_icon", lambda *a, **k: (_ for _ in ()).throw(AssertionError("verification must not upload")))
    res = iconlab.verify_live_publications()
    assert res["ok"] is True and res["verifiedAlreadyLive"] == 1 and res["publish"]["counts"]["onCards"] == 1
    fresh = iconlab.get_project(pid)
    assert fresh["state"] == "applied" and fresh["applies"][-1]["backupId"] == ""
    assert fresh["applies"][-1]["source"] == "live-verification"
    assert iconlab.publish_board()["counts"]["readyToPublish"] == 0


@with_sandbox
def test_dismissing_stopped_queue_jobs_hides_them_without_deleting_history(box):
    iconlab.get_project("seuss-16")
    stopped = {
        "id": "job-20261229-000001-stopped", "projectId": "seuss-16", "status": "canceled",
        "kind": "starters", "queueRunId": "queue-test", "resumable": True,
        "createdAt": "2026-12-29T00:00:01Z", "updatedAt": "2026-12-29T00:00:01Z",
    }
    manual = {
        "id": "job-20261229-000002-manual", "projectId": "seuss-16", "status": "done",
        "kind": "refine", "resumable": False,
        "createdAt": "2026-12-29T00:00:02Z", "updatedAt": "2026-12-29T00:00:02Z",
    }
    for job in (stopped, manual):
        iconlab._write_json(iconlab._job_path(job["id"]), job)
    iconlab.update_queue_state({"selected": ["Dr. Seuss stories"], "expanded": {"Dr. Seuss stories": True}})
    before = iconlab._queue_context()
    assert before["totals"]["paused"] >= 1 and before["selected"]
    res = iconlab.dismiss_stopped_queue_jobs()
    assert res["dismissed"] == 1
    assert iconlab._queue_context()["totals"]["paused"] == 0
    assert iconlab._queue_load()["selected"] == [] and iconlab._queue_load()["expanded"] == {}
    visible = {j["id"] for j in iconlab._all_jobs()}
    assert stopped["id"] not in visible and manual["id"] in visible
    # The stopped job stays on disk as a non-resumable history record.
    raw = iconlab._read_json(iconlab._job_path(stopped["id"]))
    assert raw["status"] == "canceled" and raw["dismissedAt"] and raw["resumable"] is False
    assert raw["dismissedReason"]


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS %s" % fn.__name__)
        except Exception:
            failed += 1
            import traceback
            print("FAIL %s" % fn.__name__)
            traceback.print_exc()
    print("%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
