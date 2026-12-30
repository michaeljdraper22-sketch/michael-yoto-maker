"""Lean, deterministic orchestration helper for an Icon Lab book run.

This tool is deliberately small in what it prints and what it does.  It uses
only the public local HTTP API for project/job state, Pillow for review
previews, and JSON files on disk for review evidence.  It never approves,
applies, rolls back, deletes, publishes, or touches a Yoto card.

Typical commands (global --run/--out precede the subcommand):

  python tools/iconlab_lean.py --run bfg-lean-20261224 create
  python tools/iconlab_lean.py --run bfg-lean-20261224 queue --lean --pilot
  python tools/iconlab_lean.py --run bfg-lean-20261224 status
  python tools/iconlab_lean.py --run bfg-lean-20261224 batch-board 1 5 6 12 19
  python tools/iconlab_lean.py --run bfg-lean-20261224 shortlist 5 B
  python tools/iconlab_lean.py --run bfg-lean-20261224 board 5
  python tools/iconlab_lean.py --run bfg-lean-20261224 decide 5 B BV --why-file why.txt
  python tools/iconlab_lean.py --run bfg-lean-20261224 verify-all
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
MAX_STDOUT_BYTES = 2000
DEFAULT_URL = os.environ.get("YOTO_MAKER_URL") or "http://127.0.0.1:8766"
BG = (16, 21, 29)
PANEL = (24, 31, 43)
PANEL_ALT = (29, 37, 51)
INK = (242, 236, 223)
MUTED = (158, 168, 183)
GOLD = (244, 183, 103)
MINT = (121, 214, 169)
CORAL = (242, 123, 113)
SWATCHES = ((246, 223, 178), (250, 249, 244), (22, 29, 40))

STAGES = ((1, "Soft"), (2, "Balanced"), (3, "Crisp"), (4, "Crisp+"))
PALETTES = (("classic", "Classic"), ("vivid", "Vivid"))
OPTION_KEYS = {
    (1, "classic"): "SC", (1, "vivid"): "SV",
    (2, "classic"): "BC", (2, "vivid"): "BV",
    (3, "classic"): "CC", (3, "vivid"): "CV",
    (4, "classic"): "PC", (4, "vivid"): "PV",
}
OPTION_ORDER_DEFAULT = ((2, "classic"), (2, "vivid"), (3, "classic"), (3, "vivid"))
OPTION_ORDER_ALL = tuple((s, p) for s, _ in STAGES for p, _ in PALETTES)


class LeanError(Exception):
    pass


def _clip(text: str) -> str:
    raw = str(text).encode("utf-8", errors="replace")
    if len(raw) <= MAX_STDOUT_BYTES:
        return str(text)
    tail = b"\n[output clamped; full details are in the run files]\n"
    return raw[: MAX_STDOUT_BYTES - len(tail)].decode("utf-8", errors="ignore") + tail.decode()


def emit(text: str) -> None:
    print(_clip(text), flush=True)


def _short_error_body(raw: bytes) -> str:
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(obj, dict):
            return str(obj.get("error") or obj.get("message") or obj.get("detail") or "")[:600]
    except Exception:
        pass
    return raw.decode("utf-8", errors="replace")[:600]


class Api:
    def __init__(self, base: str):
        self.base = (base or DEFAULT_URL).rstrip("/")

    def request(self, method: str, path: str, body=None, raw: bool = False):
        data = None
        headers = {"Accept": "application/json, image/png"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            raise LeanError(f"HTTP {exc.code} {method} {path}: {_short_error_body(exc.read())}") from exc
        except Exception as exc:
            raise LeanError(f"Cannot reach {self.base}: {exc}") from exc
        if raw:
            return payload
        try:
            return json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise LeanError(f"Invalid JSON from {method} {path}: {exc}") from exc

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None):
        return self.request("POST", path, body if body is not None else {})

    def patch(self, path: str, body=None):
        return self.request("PATCH", path, body if body is not None else {})

    def asset(self, pid: str, aid: str) -> bytes:
        return self.request("GET", "/api/iconlab/projects/%s/asset/%s" %
                            (urllib.parse.quote(pid, safe=""), urllib.parse.quote(aid, safe="")), raw=True)


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path.resolve())


def _font(size: int, bold: bool = False):
    names = ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"] if bold else [
        "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
    for directory in (Path(r"C:\Windows\Fonts"), Path("/usr/share/fonts/truetype/dejavu"),
                      Path("/usr/share/fonts/truetype/liberation")):
        for name in names:
            path = directory / name
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size)
                except OSError:
                    pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _ranges(numbers: list[int]) -> str:
    if not numbers:
        return "-"
    nums = sorted(set(numbers))
    parts, start, prev = [], nums[0], nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(f"{start:02d}" if start == prev else f"{start:02d}-{prev:02d}")
        start = prev = n
    parts.append(f"{start:02d}" if start == prev else f"{start:02d}-{prev:02d}")
    return ",".join(parts)


def _slot_key(raw: dict):
    slot = str(raw.get("slot") or "Z")
    return ("ABCD".find(slot) if slot in "ABCD" else 9, int(raw.get("version") or 1), str(raw.get("id")))


def _latest_rows(project: dict) -> list[dict]:
    raws = project.get("raws") or []
    if not raws:
        return []
    rnd = max(int(r.get("round") or 1) for r in raws)
    return sorted([r for r in raws if int(r.get("round") or 1) == rnd], key=_slot_key)


def _raw_arg(project: dict, value: str) -> dict:
    rows = _latest_rows(project)
    arg = str(value or "").strip()
    for raw in rows:
        if raw.get("id") == arg:
            return raw
    hits = [r for r in rows if str(r.get("slot") or "").upper() == arg.upper()]
    if len(hits) == 1:
        return hits[0]
    hits = [r for r in rows if str(r.get("id") or "").startswith(arg)]
    if len(hits) == 1:
        return hits[0]
    raise LeanError(f"Raw {arg!r} is not uniquely present in this project's latest set.")


def _candidate_arg(project: dict, raw: dict, value: str) -> tuple[str, dict]:
    arg = str(value or "").strip()
    for key, cand in _options(project, raw.get("id"), True):
        if arg.upper() == key or arg == cand.get("id"):
            return key, cand
    hits = [c for c in project.get("candidates") or [] if str(c.get("id") or "").startswith(arg)]
    if len(hits) == 1:
        cand = hits[0]
        key = OPTION_KEYS.get((int(cand.get("stage") or 0), str(cand.get("palette") or "")), "")
        return key or "full", cand
    raise LeanError(f"Candidate {arg!r} does not belong to raw {raw.get('id')}.")


def _options(project: dict, raw_id: str, show_all: bool = False) -> list[tuple[str, dict]]:
    order = OPTION_ORDER_ALL if show_all else OPTION_ORDER_DEFAULT
    candidates = project.get("candidates") or []
    out: list[tuple[str, dict]] = []
    for stage, palette in order:
        hits = [c for c in candidates if c.get("rawId") == raw_id
                and int(c.get("stage") or 0) == stage and c.get("palette") == palette
                and c.get("kind") == "ladder" and c.get("cropBox") is None]
        if hits:
            # Latest generated copy wins if the same raw was rendered twice.
            out.append((OPTION_KEYS[(stage, palette)], sorted(hits, key=lambda c: str(c.get("createdAt") or ""))[-1]))
    return out


def _fetch_image(api: Api, pid: str, aid: str) -> Image.Image:
    data = api.asset(pid, aid)
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return image.convert("RGBA")
    except Exception as exc:
        raise LeanError(f"Asset {aid} in {pid} is not a readable image: {exc}") from exc


def _put(canvas: Image.Image, image: Image.Image, box: tuple[int, int, int, int],
         nearest: bool = False, background=None) -> None:
    x, y, w, h = box
    src = image.convert("RGBA")
    if background is not None:
        d = ImageDraw.Draw(canvas)
        d.rectangle((x, y, x + w - 1, y + h - 1), fill=tuple(background) + (255,))
    if nearest:
        resized = src.resize((w, h), Image.Resampling.NEAREST)
    else:
        resized = ImageOps.contain(src, (w, h), Image.Resampling.LANCZOS)
    px = x + (w - resized.width) // 2
    py = y + (h - resized.height) // 2
    canvas.alpha_composite(resized, (px, py))


def _tiny_rgba(raw: Image.Image, size: int = 16) -> Image.Image:
    img = ImageOps.fit(raw.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
    # The strip is an actual tiny-size preview, not a recoloured icon.
    return img


class Ctx:
    def __init__(self, ns):
        self.ns = ns
        self.api = Api(ns.url)
        self.run = str(ns.run or "").strip().lower()
        if not self.run:
            raise LeanError("Pass --run <project-id-prefix> or set ICONLAB_LEAN_RUN.")
        self.out = Path(ns.out or (ROOT / "runtime" / "lean-icon" / self.run)).resolve()
        self.plan_path = Path(ns.plan).resolve() if ns.plan else self.out / "plan.json"

    def plan(self) -> dict:
        if not self.plan_path.is_file():
            raise LeanError(f"Plan not found: {self.plan_path}")
        data = json.loads(self.plan_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("chapters"), list):
            raise LeanError("Plan must be an object with a chapters list.")
        return data

    def summaries(self) -> list[dict]:
        data = self.api.get("/api/iconlab")
        prefix = self.run + "-"
        rows = [p for p in data.get("projects") or [] if str(p.get("id") or "").startswith(prefix)]
        rows.sort(key=lambda p: (_chapter_number(p["id"], self.run) or 999, p["id"]))
        self._overview = data
        return rows

    def resolve(self, ref: str, rows: list[dict] | None = None) -> dict:
        rows = rows if rows is not None else self.summaries()
        ref = str(ref).strip()
        if ref.isdigit():
            n = int(ref)
            hits = [_chapter_number(p["id"], self.run) for p in rows]
            for p in rows:
                if _chapter_number(p["id"], self.run) == n:
                    return p
            raise LeanError(f"Chapter {n} has no project under run {self.run}.")
        hits = [p for p in rows if p.get("id") == ref]
        if len(hits) == 1:
            return hits[0]
        hits = [p for p in rows if str(p.get("id") or "").startswith(ref)]
        if len(hits) == 1:
            return hits[0]
        raise LeanError(f"Project {ref!r} is not uniquely present under run {self.run}.")

    def detail(self, row_or_ref) -> dict:
        row = row_or_ref if isinstance(row_or_ref, dict) else self.resolve(str(row_or_ref))
        data = self.api.get("/api/iconlab/projects/%s?quick=1" % _q(row["id"]))
        project = data.get("project")
        if not isinstance(project, dict):
            raise LeanError(f"Project {row['id']} response had no project object.")
        return project


def _chapter_number(pid: str, run: str) -> int | None:
    rest = str(pid)
    prefix = run + "-"
    if rest.startswith(prefix):
        rest = rest[len(prefix):]
    match = re.match(r"^0*(\d+)(?:-|$)", rest)
    return int(match.group(1)) if match else None


def _project_title(run: str, n: int, title: str) -> str:
    return f"{run.upper()} · {n:02d} · {title}"


def cmd_create(ctx: Ctx, ns) -> int:
    plan = ctx.plan()
    collection = str(plan.get("collection") or "The BFG")
    rows = ctx.summaries()
    by_n = {_chapter_number(p["id"], ctx.run): p for p in rows}
    created = patched = skipped = 0
    for entry in sorted(plan["chapters"], key=lambda e: int(e["n"])):
        n = int(entry["n"])
        row = by_n.get(n)
        is_new = False
        if row is None:
            wanted_title = _project_title(ctx.run, n, str(entry["title"]))
            res = ctx.api.post("/api/iconlab/projects", {"title": wanted_title, "collection": collection})
            row = {"id": res["project"]["id"]}
            created += 1
            is_new = True
        else:
            skipped += 1
        if is_new or ns.update_brief:
            brief = {k: str(v) for k, v in (entry.get("brief") or {}).items()
                     if k in ("hero", "mustShow", "layout", "palette", "extra", "negative", "notes", "style")}
            if brief:
                ctx.api.patch("/api/iconlab/projects/%s?quick=1" % _q(row["id"]), {"brief": brief})
                patched += 1
    emit(f"CREATED={created} existing={skipped} briefs_set={patched} projects={len(by_n) + created}")
    return 0


def cmd_queue(ctx: Ctx, ns) -> int:
    plan = ctx.plan()
    entries = {int(e["n"]): e for e in plan["chapters"]}
    rows = {_chapter_number(p["id"], ctx.run): p for p in ctx.summaries()}
    wanted = ([int(v) for v in ns.chapters] if ns.chapters
              else sorted(n for n, e in entries.items() if (not ns.pilot or e.get("pilot"))))
    if ns.pilot:
        wanted = [n for n in wanted if entries.get(n, {}).get("pilot")]
    guidance_file = str(getattr(ns, "guidance_file", "") or "")
    guidance = Path(guidance_file).read_text(encoding="utf-8").strip() if guidance_file else ""
    queued, skipped, job_ids = [], [], []
    for n in wanted:
        if n not in entries:
            raise LeanError(f"Chapter {n} is not in the plan.")
        row = rows.get(n)
        if row is None:
            raise LeanError(f"Chapter {n} has no fresh project; run create first.")
        project = ctx.detail(row)
        if (project.get("winner") or {}).get("candidateId"):
            skipped.append(n)
            continue
        if project.get("raws") and not ns.force:
            skipped.append(n)
            continue
        count = 4
        if ns.lean:
            count = 4 if str(entries[n].get("tier") or "").lower() == "hero" else 2
            count = int(entries[n].get("sourceCount") or count)
            count = max(2, min(4, count))
        refs = [r["id"] for r in sorted(project.get("references") or [],
                                         key=lambda r: int(r.get("order") or 0)) if r.get("active", True)]
        payload = {"kind": "starters", "referenceIds": refs, "queueRunId": ctx.run}
        if ns.lean:
            payload["sourceCount"] = count
        chapter_guidance = guidance or str(entries[n].get("guidance") or "").strip()
        if chapter_guidance:
            payload["guidance"] = chapter_guidance
        res = ctx.api.post("/api/iconlab/projects/%s/jobs" % _q(project["id"]), payload)
        job_ids.append(str((res.get("job") or {}).get("id") or ""))
        queued.append(n)
    emit(f"QUEUED={len(queued)} lean={bool(ns.lean)} skipped={len(skipped)} chapters={_ranges(queued)} jobs={','.join(job_ids)}")
    return 0


def cmd_status(ctx: Ctx, ns) -> int:
    rows = ctx.summaries()
    entries = {}
    if ctx.plan_path.is_file():
        entries = {int(e["n"]): e for e in ctx.plan().get("chapters", [])}
    overview = ctx._overview
    engine = overview.get("engine") or {}
    queue_items = engine.get("queue") or []
    # One concise active line: never dump a long queue of project names.
    busy = next((j for j in queue_items if j.get("status") in ("loading_model", "running", "finishing")),
                queue_items[0] if queue_items else None)
    active = (f"{busy.get('projectId', '').replace(ctx.run + '-', '')}:{busy.get('status')}"
              if busy else "none")
    done, no_decision, shortlisted, winners, raw_sets = [], [], [], [], []
    for row in rows:
        n = _chapter_number(row["id"], ctx.run)
        if n is None:
            continue
        entry = entries.get(n, {})
        expected = int(entry.get("sourceCount") or (4 if entry.get("tier") == "hero" else 2))
        if int(row.get("rawCount") or 0) >= expected and not any(
                j.get("projectId") == row["id"] for j in queue_items):
            done.append(n)
            raw_sets.append(n)
        if not row.get("winnerCandidateId") and row.get("state") not in ("keep_original", "blocked"):
            no_decision.append(n)
        if row.get("winnerCandidateId"):
            winners.append(n)
        if int(row.get("shortlistedCount") or 0) > 0:
            shortlisted.append(n)
    unreviewed = [n for n in raw_sets if n not in shortlisted]
    awaiting_pick = [n for n in shortlisted if n not in winners]
    if queue_items:
        nxt = f"wait for active job ({active}) then review its raws"
    elif len(done) < len(rows):
        nxt = f"queue remaining chapters ({len(rows) - len(done)} have no raw set yet)"
    elif unreviewed:
        nxt = f"batch-board raws for {_ranges(unreviewed)} then shortlist"
    elif awaiting_pick:
        nxt = f"board/batch-board finals for {_ranges(awaiting_pick)} then decide"
    else:
        nxt = "verify-all; freeze usage and report"
    emit(f"{ctx.run.upper()} engine={engine.get('state')} active={active} queuedOrActive={len(queue_items)} "
         f"raws_done={len(done)}/{len(rows)} [{_ranges(done)}] "
         f"shortlisted={len(shortlisted)} winners={len(winners)}/{len(rows)} "
         f"no_decision={len(no_decision)} [{_ranges(no_decision)}] next={nxt}")
    return 0


def cmd_sheets(ctx: Ctx, ns) -> int:
    rows = ctx.summaries()
    made = []
    folder = ctx.out / "raw-sheets"
    folder.mkdir(parents=True, exist_ok=True)
    for row in rows:
        project = ctx.detail(row)
        raws = _latest_rows(project)
        n = _chapter_number(project["id"], ctx.run)
        if len(raws) < 2:
            continue
        if ns.pending and (int(row.get("shortlistedCount") or 0) or row.get("winnerCandidateId")
                           or any(r.get("mark") for r in raws)):
            continue
        cell, gap, label_h = 512, 12, 64
        width = gap * 3 + cell * 2
        height = label_h + gap * 3 + (cell + 28) * 2
        canvas = Image.new("RGBA", (width, height), BG + (255,))
        draw = ImageDraw.Draw(canvas)
        draw.text((gap, 15), f"RAW SET {n:02d}  ·  512 px per tile  ·  unretouched model sources",
                  font=_font(25, True), fill=GOLD)
        for i, raw in enumerate(raws[:4]):
            col, rr = i % 2, i // 2
            x = gap + col * (cell + gap)
            y = label_h + gap + rr * (cell + gap + 28)
            draw.rounded_rectangle((x, y, x + cell - 1, y + cell + 27), radius=10, fill=PANEL)
            image = _fetch_image(ctx.api, project["id"], raw["id"])
            _put(canvas, image, (x, y, cell, cell), background=PANEL)
            draw.text((x + 10, y + cell + 2), f"{n:02d} · {raw.get('slot', '?').upper()} · {raw['id']}",
                      font=_font(16), fill=INK)
        path = folder / f"raws-{n:02d}.png"
        canvas.convert("RGB").save(path, "PNG", optimize=True)
        made.append(path)
    emit(f"SHEETS={len(made)}\n" + "\n".join(_rel(p) for p in made))
    return 0


def _render_raw_board(ctx: Ctx, path: Path, rows: list[dict]) -> list[str]:
    cols = max(len(_latest_rows(p)) for p in rows)
    cols = max(2, cols)
    left, top = 92, 55
    cell_w, cell_h, gap = 214, 250, 8
    width = left + cols * (cell_w + gap) + 12
    height = top + len(rows) * (cell_h + gap) + 12
    canvas = Image.new("RGBA", (width, height), BG + (255,))
    draw = ImageDraw.Draw(canvas)
    draw.text((18, 12), "LEAN RAW REVIEW", font=_font(23, True), fill=GOLD)
    if width >= 850:
        tagline = "latest raw set  ·  caption hidden  ·  true-16 strip: warm / light / dark"
    elif width >= 520:
        tagline = "caption hidden · 16px strip"
    else:
        tagline = ""
    if tagline:
        draw.text((width - 18, 17), tagline, font=_font(14), fill=MUTED, anchor="ra")
    legend = []
    for r, project in enumerate(rows):
        raws = _latest_rows(project)
        n = _chapter_number(project["id"], ctx.run)
        y = top + r * (cell_h + gap)
        draw.rounded_rectangle((8, y, width - 9, y + cell_h - 1), radius=12, fill=PANEL_ALT if r % 2 else PANEL)
        draw.text((22, y + 28), f"{n:02d}", font=_font(35, True), fill=INK)
        draw.text((24, y + 75), "choose", font=_font(14), fill=MUTED)
        draw.text((24, y + 94), "one raw", font=_font(14), fill=MUTED)
        parts = []
        for c in range(cols):
            x = left + c * (cell_w + gap)
            if c >= len(raws):
                draw.text((x + 12, y + 15), f"slot {'ABCD'[c]} · not requested in lean set",
                          font=_font(14), fill=MUTED)
                continue
            raw = raws[c]
            slot = str(raw.get("slot") or "?").upper()
            parts.append(f"{slot}={raw['id']}")
            draw.text((x + 8, y + 10), f"{slot}   raw", font=_font(16, True), fill=GOLD)
            image = _fetch_image(ctx.api, project["id"], raw["id"])
            _put(canvas, image, (x + 6, y + 35, 188, 174), background=(12, 16, 23))
            tiny = _tiny_rgba(image, 16)
            for j, colour in enumerate(SWATCHES):
                bx = x + 9 + j * 60
                by = y + 216
                draw.rounded_rectangle((bx - 3, by - 3, bx + 24, by + 20), radius=4, fill=colour)
                canvas.alpha_composite(tiny, (bx + 1, by + 1))
        legend.append(f"{n:02d} " + " ".join(parts))
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(path, "PNG", optimize=True)
    return legend


def _render_final_board(path: Path, groups: list[tuple[int, dict, list[tuple[str, dict]]]], show_all: bool) -> list[str]:
    cols = max(len(opts) for _, _, opts in groups)
    left, top = 94, 57
    cell_w = 196 if cols <= 4 else 178
    icon = 132 if cols <= 4 else 106
    cell_h = 46 + icon + 10 + 28 + 12
    gap = 7
    width = left + cols * (cell_w + gap) + 12
    height = top + len(groups) * (cell_h + gap) + 12
    canvas = Image.new("RGBA", (width, height), BG + (255,))
    draw = ImageDraw.Draw(canvas)
    draw.text((18, 13), "LEAN ICON FINALS", font=_font(23, True), fill=GOLD)
    draw.text((width - 18, 18), "nearest-neighbour enlargement  ·  true-16 strip: warm / light / dark",
              font=_font(14), fill=MUTED, anchor="ra")
    legend = []
    for r, (n, raw, opts) in enumerate(groups):
        y = top + r * (cell_h + gap)
        draw.rounded_rectangle((8, y, width - 9, y + cell_h - 1), radius=12, fill=PANEL_ALT if r % 2 else PANEL)
        draw.text((20, y + 24), f"{n:02d}", font=_font(33, True), fill=INK)
        draw.text((22, y + 68), f"raw {str(raw.get('slot') or '?').upper()}", font=_font(14), fill=MUTED)
        parts = []
        for c, (key, cand) in enumerate(opts):
            x = left + c * (cell_w + gap)
            parts.append(f"{key}={cand['id']}")
            draw.text((x + 7, y + 6), key, font=_font(19, True), fill=GOLD)
            label = f"{cand.get('stageLabel') or cand.get('stage')} / {cand.get('paletteLabel') or cand.get('palette')}"
            draw.text((x + 7 + 27, y + 10), label, font=_font(12), fill=INK)
            image = cand["_image"]
            _put(canvas, image, (x + (cell_w - icon) // 2, y + 36, icon, icon), nearest=True,
                 background=(12, 16, 23))
            tiny = image.convert("RGBA")
            for j, colour in enumerate(SWATCHES):
                bx = x + (cell_w - 100) // 2 + j * 35
                by = y + 36 + icon + 11
                draw.rounded_rectangle((bx - 2, by - 2, bx + 18, by + 18), radius=3, fill=colour)
                canvas.alpha_composite(tiny, (bx, by))
        legend.append(f"{n:02d} {str(raw.get('slot') or '').upper()} " + " ".join(parts))
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(path, "PNG", optimize=True)
    return legend


def cmd_firstpass(ctx: Ctx, ns) -> int:
    rows = ctx.summaries()
    selected = rows if not ns.chapters else [ctx.resolve(str(v), rows) for v in ns.chapters]
    folder = ctx.out / "firstpass"
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for row in selected:
        project = ctx.detail(row)
        raws = _latest_rows(project)
        if not raws:
            continue
        n = _chapter_number(project["id"], ctx.run)
        row_h, left, top = 61, 88, 10
        canvas = Image.new("RGBA", (304, top + len(raws) * row_h + 8), BG + (255,))
        draw = ImageDraw.Draw(canvas)
        for i, raw in enumerate(raws):
            y = top + i * row_h
            draw.rounded_rectangle((6, y, 297, y + row_h - 5), radius=8, fill=PANEL)
            draw.text((14, y + 11), f"{n:02d} {str(raw.get('slot') or '?').upper()}",
                      font=_font(20, True), fill=INK)
            image = _fetch_image(ctx.api, project["id"], raw["id"])
            tiny = _tiny_rgba(image, 16)
            for j, colour in enumerate(SWATCHES):
                x = left + j * 29
                draw.rounded_rectangle((x - 3, y + 16, x + 19, y + 38), radius=3, fill=colour)
                canvas.alpha_composite(tiny, (x, y + 19))
            _put(canvas, tiny, (left + 99, y + 7, 44, 44), nearest=True, background=(12, 16, 23))
            draw.text((left + 151, y + 15), "16→44", font=_font(12), fill=MUTED)
        path = folder / f"firstpass-{n:02d}.png"
        canvas.convert("RGB").save(path, "PNG", optimize=True)
        paths.append(_rel(path))
    emit("\n".join(paths))
    return 0


def cmd_batch_board(ctx: Ctx, ns) -> int:
    nums = [str(v) for v in ns.chapters]
    if not (1 <= len(nums) <= 4):
        raise LeanError("batch-board takes 1 to 4 chapters.")
    if len(set(nums)) != len(nums):
        raise LeanError("batch-board chapters must be distinct.")
    rows = ctx.summaries()
    projects = [ctx.detail(ctx.resolve(v, rows)) for v in nums]
    if not ns.finals:
        path = ctx.out / "boards" / ("raws-" + "-".join(f"{int(_chapter_number(p['id'], ctx.run)):02d}" for p in projects) + ".png")
        legend = _render_raw_board(ctx, path, projects)
        emit("RAW_BOARD " + _rel(path) + "\n" + "\n".join(legend))
        return 0
    groups = []
    tags = []
    for project in projects:
        n = _chapter_number(project["id"], ctx.run)
        shortlisted = [r for r in _latest_rows(project) if r.get("shortlisted")]
        if not shortlisted:
            raise LeanError(f"Chapter {n} has no shortlisted raw yet; shortlist one first.")
        raw = shortlisted[-1]
        opts = _options(project, raw["id"], ns.all)
        if not opts:
            raise LeanError(f"Chapter {n} has no icon ladder for raw {raw['id']}; shortlist it again.")
        for _key, cand in opts:
            cand["_image"] = _fetch_image(ctx.api, project["id"], cand["id"])
        groups.append((n, raw, opts))
        tags.append(f"{n:02d}")
    suffix = "-all" if ns.all else ""
    path = ctx.out / "boards" / ("finals-" + "-".join(tags) + suffix + ".png")
    legend = _render_final_board(path, groups, ns.all)
    emit("FINAL_BOARD " + _rel(path) + "\n" + "\n".join(legend))
    return 0

def cmd_board(ctx: Ctx, ns) -> int:
    project = ctx.detail(ns.chapter)
    n = _chapter_number(project["id"], ctx.run)
    if getattr(ns, "raw", None):
        raw = _raw_arg(project, ns.raw)
    else:
        shortlisted = [r for r in _latest_rows(project) if r.get("shortlisted")]
        if not shortlisted:
            raise LeanError(f"Chapter {n} has no shortlisted raw yet; use shortlist <n> <slot> first.")
        raw = shortlisted[-1]
    if not raw.get("shortlisted"):
        raise LeanError(f"Raw {raw.get('slot')} in chapter {n} is not shortlisted.")
    opts = _options(project, raw["id"], ns.all)
    if not opts:
        raise LeanError(f"No icon ladder exists for raw {raw['id']}; shortlist it first.")
    for _key, cand in opts:
        cand["_image"] = _fetch_image(ctx.api, project["id"], cand["id"])
    suffix = "-all" if ns.all else ""
    path = ctx.out / "boards" / f"board-{n:02d}-{str(raw.get('slot') or 'x').lower()}{suffix}.png"
    legend = _render_final_board(path, [(n, raw, opts)], ns.all)
    emit("BOARD " + _rel(path) + "\n" + legend[0])
    return 0


def cmd_shortlist(ctx: Ctx, ns) -> int:
    project = ctx.detail(ns.chapter)
    n = _chapter_number(project["id"], ctx.run)
    raw = _raw_arg(project, ns.raw)
    res = ctx.api.post("/api/iconlab/projects/%s/raws/%s/shortlist" % (_q(project["id"]), _q(raw["id"])),
                       {"confirm": True})
    project = res.get("project") or {}
    count = len([c for c in project.get("candidates") or [] if c.get("rawId") == raw["id"]])
    if count == 0:
        raise LeanError(f"Shortlist returned no candidates for chapter {n} raw {raw['id']}.")
    emit(f"SHORTLISTED {n:02d} raw={raw['id']} slot={raw.get('slot')} candidates={count}")
    return 0


def _decisions_path(ctx: Ctx) -> Path:
    return ctx.out / "decisions" / "decisions.json"


def _read_decisions(ctx: Ctx) -> dict:
    path = _decisions_path(ctx)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("decisions"), list):
            return data
    return {"run": ctx.run, "decisions": []}


def _write_json_atomic(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def cmd_decide(ctx: Ctx, ns) -> int:
    why_path = Path(ns.why_file)
    if not why_path.is_file():
        raise LeanError(f"Reason file not found: {why_path}")
    why = why_path.read_text(encoding="utf-8").strip()
    if not why:
        raise LeanError("The reason file is empty; write a concrete honest reason first.")
    project = ctx.detail(ns.chapter)
    n = _chapter_number(project["id"], ctx.run)
    raw = _raw_arg(project, ns.raw)
    if not raw.get("shortlisted"):
        raise LeanError(f"Raw {raw.get('slot')} is not shortlisted; shortlist it before deciding.")
    key, cand = _candidate_arg(project, raw, ns.candidate)
    cid, rid = cand["id"], raw["id"]
    ledger = _read_decisions(ctx)
    same = [d for d in ledger["decisions"] if d.get("projectId") == project["id"] and d.get("candidateId") == cid]
    if (project.get("winner") or {}).get("candidateId") == cid:
        if not same:
            ledger["decisions"].append({
                "at": project.get("winner", {}).get("chosenAt") or "",
                "chapter": n, "projectId": project["id"], "title": project.get("title") or "",
                "rawId": rid, "rawSlot": raw.get("slot"), "candidateId": cid, "optionKey": key,
                "why": why, "note": "adopted existing matching winner on idempotent decide",
            })
            _write_json_atomic(_decisions_path(ctx), ledger)
        emit(f"DECIDED {n:02d} (already) raw={raw.get('slot')} cand={key} {cid}")
        return 0
    # Selection marks first; all writes are through the live project API.
    for other in _latest_rows(project):
        want = "favourite" if other["id"] == rid else "reject"
        if other.get("mark") != want:
            ctx.api.patch("/api/iconlab/projects/%s/raws/%s" % (_q(project["id"]), _q(other["id"])), {"mark": want})
    ctx.api.post("/api/iconlab/projects/%s/winner" % _q(project["id"]), {"candidateId": cid})
    if not same:
        ledger["decisions"].append({
            "at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat().replace("+00:00", "Z"),
            "chapter": n, "projectId": project["id"], "title": project.get("title") or "",
            "rawId": rid, "rawSlot": raw.get("slot"), "candidateId": cid, "optionKey": key,
            "why": why, "note": "local winner only; no approve/apply/publish",
        })
        _write_json_atomic(_decisions_path(ctx), ledger)
    emit(f"DECIDED {n:02d} raw={raw.get('slot')} cand={key} {cid} why={why[:160]}")
    return 0


def _qa_smoke(image: Image.Image) -> dict:
    rgba = image.convert("RGBA")
    w, h = rgba.size
    opaque = [(x, y) for y in range(h) for x in range(w) if rgba.getpixel((x, y))[3] > 0]
    colours = {rgba.getpixel((x, y))[:3] for x, y in opaque}
    dark = sum(1 for x, y in opaque if sum(rgba.getpixel((x, y))[:3]) / 3 < 80)
    # Largest 4-connected opaque region, advisory only (never a readability score).
    remaining = set(opaque)
    largest = 0
    while remaining:
        start = remaining.pop()
        stack = [start]
        size = 1
        while stack:
            x, y = stack.pop()
            for nb in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if nb in remaining:
                    remaining.remove(nb)
                    stack.append(nb)
                    size += 1
        largest = max(largest, size)
    total = len(opaque)
    return {
        "opaquePixels": total, "opaqueColours": len(colours),
        "darkFraction": round(dark / total, 3) if total else 0.0,
        "largestOpaqueRegionShare": round(largest / total, 3) if total else 0.0,
        "advisoryOnly": True,
    }


def cmd_verify_all(ctx: Ctx, ns) -> int:
    plan = ctx.plan()
    entries = {int(e["n"]): e for e in plan["chapters"]}
    rows = ctx.summaries()
    issues: list[str] = []
    if len(rows) != len(entries):
        issues.append(f"project count {len(rows)} != plan {len(entries)}")
    ledger = _read_decisions(ctx)
    decided = {(d.get("projectId"), d.get("candidateId")) for d in ledger.get("decisions", [])}
    checked, smoke_rows = [], []
    for row in rows:
        n = _chapter_number(row["id"], ctx.run)
        pid = row["id"]
        if n is None or n not in entries:
            issues.append(f"{pid}: chapter number not in plan")
            continue
        project = ctx.detail(row)
        raws = _latest_rows(project)
        entry = entries[n]
        expected = int(entry.get("sourceCount") or (4 if str(entry.get("tier") or "").lower() == "hero" else 2))
        if len(raws) < expected:
            issues.append(f"{n:02d}: raw set has {len(raws)} of expected {expected}")
        job = project.get("latestJob") or {}
        if job.get("status") != "done":
            issues.append(f"{n:02d}: latest generation job status is {job.get('status')!r}, not done")
        progress = job.get("progress") or {}
        if int(progress.get("completed") or 0) != int(progress.get("total") or -1):
            issues.append(f"{n:02d}: job progress {progress.get('completed')}/{progress.get('total')}")
        if job.get("id"):
            job_raws = [r for r in raws if r.get("jobId") == job.get("id")]
            if len(job_raws) != len(job.get("slots") or []):
                issues.append(f"{n:02d}: saved raws ({len(job_raws)}) != frozen job slots ({len(job.get('slots') or [])})")
        for raw in raws:
            try:
                raw_bytes = ctx.api.asset(pid, raw["id"])
                raw_image = Image.open(io.BytesIO(raw_bytes))
                raw_image.load()
                if raw_image.size[0] != raw_image.size[1] or raw_image.size[0] < 256:
                    issues.append(f"{n:02d} {raw.get('slot')}: raw size {raw_image.size}")
                if hashlib.sha256(raw_bytes).hexdigest() != raw.get("sha256"):
                    issues.append(f"{n:02d} {raw.get('slot')}: raw SHA mismatch")
            except Exception as exc:
                issues.append(f"{n:02d} {raw.get('slot')}: raw unreadable: {exc}")
        winner = project.get("winner") or {}
        cid = str(winner.get("candidateId") or "")
        if not cid:
            issues.append(f"{n:02d}: no chosen winner")
            continue
        cand = next((c for c in project.get("candidates") or [] if c.get("id") == cid), None)
        if cand is None:
            issues.append(f"{n:02d}: winner candidate {cid} not found")
            continue
        raw = next((r for r in raws if r.get("id") == cand.get("rawId")), None)
        if raw is None:
            issues.append(f"{n:02d}: winner raw not in latest set")
        else:
            if not raw.get("shortlisted"):
                issues.append(f"{n:02d}: winner raw not shortlisted")
            if raw.get("mark") != "favourite":
                issues.append(f"{n:02d}: winner raw mark is {raw.get('mark')!r}")
            for sibling in raws:
                if sibling["id"] != raw["id"] and sibling.get("mark") != "reject":
                    issues.append(f"{n:02d}: non-winner raw {sibling.get('slot')} not marked reject")
        try:
            icon_bytes = ctx.api.asset(pid, cid)
            if hashlib.sha256(icon_bytes).hexdigest() != cand.get("sha256"):
                issues.append(f"{n:02d}: candidate SHA mismatch")
            icon = Image.open(io.BytesIO(icon_bytes))
            icon.load()
            if icon.size != (16, 16):
                issues.append(f"{n:02d}: winner is {icon.size}, not 16x16")
            if icon.mode != "RGBA":
                issues.append(f"{n:02d}: winner mode {icon.mode}, not RGBA")
            smoke = _qa_smoke(icon)
            smoke_rows.append({"chapter": n, **smoke})
        except Exception as exc:
            issues.append(f"{n:02d}: winner unreadable: {exc}")
        if (pid, cid) not in decided:
            issues.append(f"{n:02d}: winner missing from decisions.json")
        if project.get("approval") or project.get("applies") or project.get("rollbacks"):
            issues.append(f"{n:02d}: unexpected approval/apply/rollback record")
        if project.get("state") != "winner_chosen":
            issues.append(f"{n:02d}: state {project.get('state')!r}, expected local winner_chosen")
        checked.append(n)
    leftovers = [d for d in ledger.get("decisions", []) if d.get("projectId") not in {r["id"] for r in rows}]
    if leftovers:
        issues.append(f"decisions.json has {len(leftovers)} foreign project rows")
    report = {"run": ctx.run, "ok": not issues, "checked": len(checked), "planned": len(entries),
              "issues": issues, "advisorySmoke": smoke_rows,
              "note": "Smoke statistics are advisory only; they do not override or replace visual review."}
    path = ctx.out / "verify.json"
    _write_json_atomic(path, report)
    if issues:
        emit(f"VERIFY FAIL {len(checked)}/{len(entries)} checked; issues={len(issues)}: " + "; ".join(issues[:4])
             + f" | details {_rel(path)}")
        return 1
    if smoke_rows:
        avgc = sum(s["opaqueColours"] for s in smoke_rows) / len(smoke_rows)
        avgd = sum(s["darkFraction"] for s in smoke_rows) / len(smoke_rows)
        emit(f"VERIFY OK {len(checked)}/{len(entries)}: each has a done job, full saved raw set, unique "
             f"shortlisted raw, favourite/reject marks, winner 16x16 RGBA SHA match, ledger row, no approval/apply. "
             f"Advisory: {avgc:.1f} mean opaque colours, {avgd:.0%} mean dark pixels. {_rel(path)}")
    else:
        emit(f"VERIFY OK {len(checked)}/{len(entries)}. {_rel(path)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python tools/iconlab_lean.py", description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--run", default=os.environ.get("ICONLAB_LEAN_RUN", ""))
    parser.add_argument("--out", default=os.environ.get("ICONLAB_LEAN_OUT", ""))
    parser.add_argument("--plan", default=os.environ.get("ICONLAB_LEAN_PLAN", ""))
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create", help="create fresh projects and set briefs from plan (HTTP API)")
    p.add_argument("--update-brief", action="store_true")
    p.set_defaults(func=cmd_create)
    p = sub.add_parser("status", help="one concise status line")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("sheets", help="512px 2x2 raw sheets, one per completed chapter")
    p.add_argument("--pending", action="store_true")
    p.set_defaults(func=cmd_sheets)
    p = sub.add_parser("firstpass", help="compact temporary true-16 previews")
    p.add_argument("chapters", nargs="*")
    p.set_defaults(func=cmd_firstpass)
    p = sub.add_parser("queue", help="queue generation jobs through the real API")
    p.add_argument("chapters", nargs="*")
    p.add_argument("--lean", action="store_true", help="2 raws for ordinary chapters, 4 for hero tier")
    p.add_argument("--pilot", action="store_true", help="only plan entries flagged pilot")
    p.add_argument("--force", action="store_true", help="allow another fresh round")
    p.add_argument("--guidance-file", default="")
    p.set_defaults(func=cmd_queue)
    p = sub.add_parser("shortlist", help="shortlist a raw and build its official 8-candidate ladder")
    p.add_argument("chapter")
    p.add_argument("raw")
    p.set_defaults(func=cmd_shortlist)
    p = sub.add_parser("board", help="lean board: Balanced/Crisp x Classic/Vivid")
    p.add_argument("chapter")
    p.add_argument("--raw", default="")
    p.add_argument("--all", action="store_true", help="show all eight official candidates")
    p.set_defaults(func=cmd_board)
    p = sub.add_parser("batch-board", help="one combined sheet for 1-4 chapters")
    p.add_argument("chapters", nargs="+")
    p.add_argument("--finals", action="store_true", help="render official finalist icons instead of raws")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_batch_board)
    p = sub.add_parser("decide", help="mark raw favourite/others reject, choose winner, append ledger")
    p.add_argument("chapter")
    p.add_argument("raw")
    p.add_argument("candidate")
    p.add_argument("--why-file", required=True)
    p.set_defaults(func=cmd_decide)
    p = sub.add_parser("verify-all", help="deterministic final QA and advisory smoke statistics")
    p.set_defaults(func=cmd_verify_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    try:
        ctx = Ctx(ns)
        return int(ns.func(ctx, ns) or 0)
    except LeanError as exc:
        print(_clip(f"ERROR: {exc}"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
