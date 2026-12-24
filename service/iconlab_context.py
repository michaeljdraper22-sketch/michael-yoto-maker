"""Read-only book knowledge intake for Icon Lab.

Older icon work on this PC left a large, reviewed body of source material in
``C:\\Yoto Save\\iconlib``: ASR chapter transcripts, content digests, grounded
art briefs, official/web reference images and saved Read-to-Me page images.
None of that was connected to Icon Lab, so a new Yoto book fell back to its
title and (often text-only) cover — the title-only/cover-only quality problem.

This module joins a project to that material when the user explicitly prepares
or queues it.  It never writes to the archive and never imports a model into
the web process.  Copies of useful images become normal, immutable
project-owned references; the grounded brief is stored with provenance and a
brief-history entry, and is never allowed to overwrite a brief the user edited.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import unicodedata
from collections import Counter
from pathlib import Path

# Intentionally unchanged: existing grounded projects keep their stored refs
# and frozen queued jobs.  Callers can explicitly refresh a project; new
# grounding runs always use the stricter caption matcher below.
CONTEXT_VERSION = 6
DEFAULT_ROOT = Path(r"C:\Yoto Save\iconlib")
ROLE = "character_likeness"
PAGE_ROLE = "pose_composition"


def saved_root() -> Path:
    value = os.environ.get("ICONLAB_RESEARCH_ROOT")
    return Path(value) if value else DEFAULT_ROOT


def jobs_root() -> Path:
    value = os.environ.get("ICONLAB_SAVED_JOBS")
    return Path(value) if value else (saved_root().parent / "jobs")


def _read_json(path: Path, default=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if data is not None else default
    except Exception:
        return default


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _tokens(value) -> list[str]:
    raw = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.findall(r"[a-z0-9]+", raw)


_STOP = {
    "a", "an", "the", "of", "and", "or", "in", "on", "at", "to", "for", "by",
    "book", "books", "stories", "story", "series", "complete", "bonus", "audio",
    "audiobook", "collection", "edition", "vol", "volume", "part", "with", "from",
}


def _meaningful(value) -> list[str]:
    return [w for w in _tokens(value) if w not in _STOP]


def _identity_nums(value) -> set[str]:
    """Book/volume numbers only — ignore the total in phrases like 'Vol. 4 of 34'."""
    raw = _tokens(value)
    return {str(int(t)) for i, t in enumerate(raw)
            if t.isdigit() and not (i and raw[i - 1] == "of")}


def _primary_num(value) -> str:
    """The leading identity number (catalogue/volume), not a number in a subtitle."""
    raw = _tokens(value)
    for i, t in enumerate(raw):
        if t.isdigit() and not (i and raw[i - 1] == "of"):
            return str(int(t))
    return ""


def _norm_compact(value) -> str:
    return "".join(_tokens(value))


def _candidate_slugs(root: Path) -> set[str]:
    names: set[str] = set()
    for group in ("analysis", "research", "refs", "pages"):
        folder = root / group
        if folder.is_dir():
            names.update(p.name for p in folder.iterdir() if p.is_dir())
    jr = jobs_root()
    if jr.is_dir():
        names.update(p.name for p in jr.iterdir() if p.is_dir())
    return names


def _job_title(root: Path, slug: str, collection: str) -> str:
    job = _read_json(jobs_root() / slug / "job.json", {}) or {}
    return str(job.get("title") or collection or slug.replace("-", " "))


def _job_evidence(root: Path, slug: str) -> float:
    """How useful a saved-research folder is, used only to break title ties."""
    analysis = root / "analysis" / slug
    score = 0.0
    if (analysis / "briefs-chapters.json").is_file() or (analysis / "briefs-rtm.json").is_file():
        score += 0.35
    if (analysis / "chapter-digests.json").is_file():
        score += 0.10
    if (analysis / "chapter-transcripts.json").is_file() or (analysis / "asr.json").is_file():
        score += 0.10
    if (root / "research" / (slug + ".md")).is_file():
        score += 0.08
    if (root / "refs" / slug).is_dir():
        score += 0.08
    if (jobs_root() / slug / "job.json").is_file():
        score += 0.04
    if (root / "pages" / slug / "manifest.json").is_file():
        score += 0.08
    return score


def _find_job(project: dict, root: Path):
    col = str(project.get("collection") or "")
    wanted_seq_all = _meaningful(col)
    wanted_all = set(wanted_seq_all)
    # Volumes/edition counts often differ between a Yoto card title ("23
    # Stories") and the full saved analysis ("24 Stories").  Match identity on
    # words, use an exact number only as a bonus, and let richer saved evidence
    # break otherwise-equal candidates.  Nothing here names a specific book.
    wanted = {t for t in wanted_all if not t.isdigit()}
    wanted_seq = [t for t in wanted_seq_all if not t.isdigit()]
    # Normalize numbers before comparing them: library-catalogue titles use
    # "Classics 01" while saved folders use "Vol. 1 of 8".  Raw string
    # intersection treated those as different and made all sibling volumes tie.
    wanted_primary = _primary_num(col)
    wanted_nums = {wanted_primary} if wanted_primary else set()
    if not wanted or not wanted_seq:
        return None
    best = None
    for slug in _candidate_slugs(root):
        if not slug or slug.startswith("cloud-") or slug.startswith("_"):
            continue
        slug_seq_all = _meaningful(slug.replace("-", " "))
        title = _job_title(root, slug, "")
        title_seq_all = _meaningful(title)
        slug_tokens = set(slug_seq_all)
        title_tokens = set(title_seq_all)
        all_tokens = slug_tokens | title_tokens
        if not all_tokens:
            continue
        candidate = {t for t in all_tokens if not t.isdigit()}
        candidate_nums = _identity_nums(title) | _identity_nums(slug)
        title_seq = [t for t in title_seq_all if not t.isdigit()]
        slug_seq = [t for t in slug_seq_all if not t.isdigit()]
        if not candidate or not (title_seq or slug_seq):
            continue
        common = wanted & candidate
        if not common:
            continue
        # A numbered volume may only borrow a sibling's research when its own
        # normalized book number is actually present.  A specific title without
        # a usable number (e.g. "Boxcar Children: Blue Bay Mystery") must not
        # fall into some arbitrary numbered "Vol. N" omnibus merely for sharing
        # the series words.  Conversely, an unnumbered BFG card may match the
        # saved "BFG: 24 Stories" because every wanted title word is present.
        same_core = bool(wanted) and wanted <= candidate
        if wanted_nums and candidate_nums and wanted_primary not in candidate_nums and not same_core:
            continue
        if wanted_nums and not candidate_nums and not same_core:
            continue
        if candidate_nums and not wanted_nums and not same_core:
            continue
        precision = len(common) / len(candidate)
        recall = len(common) / len(wanted)

        def common_prefix(a, b):
            n = 0
            while n < len(a) and n < len(b) and a[n] == b[n]:
                n += 1
            return n

        prefix_len = max(common_prefix(wanted_seq, title_seq), common_prefix(wanted_seq, slug_seq))
        prefix_cov_wanted = prefix_len / max(1, len(wanted_seq))
        prefix_cov_candidate = prefix_len / max(1, len(title_seq)) if prefix_len == common_prefix(wanted_seq, title_seq) and title_seq else (
            prefix_len / max(1, len(slug_seq)) if slug_seq else 0.0)
        # The leading title words are the strongest generic identity cue.  A
        # Yoto card may add a subtitle or a sub-series name after that core
        # phrase (so candidate coverage, not whole-title coverage, decides).
        prefix_match = prefix_len >= 2 and (prefix_cov_candidate >= 0.5 or prefix_cov_wanted >= 0.4)
        tier = 0
        if wanted <= candidate or (candidate <= wanted and recall >= 0.75):
            tier = 3
        elif prefix_match or (precision >= 0.75 and recall >= 0.6):
            tier = 2
        if not tier:
            continue
        score = float(tier) + 3.0 * precision + 2.0 * recall + 2.0 * max(prefix_cov_wanted, prefix_cov_candidate)
        if wanted_nums and candidate_nums:
            score += 0.15 if wanted_primary in candidate_nums else -0.02
        elif candidate_nums and not wanted_nums:
            score -= 0.05
        score += _job_evidence(root, slug)
        if slug.startswith("test-") and "test" not in wanted:
            score -= 0.25
        if best is None or score > best[0] or (
                score == best[0] and (len(slug), slug) < (len(best[1]), best[1])):
            best = (score, slug)
    return best[1] if best else None


def _manifest_paths(root: Path, slug: str | None) -> list[Path]:
    pages = root / "pages"
    if not pages.is_dir():
        return []
    out: list[Path] = []
    if slug and (pages / slug / "manifest.json").is_file():
        out.append(pages / slug / "manifest.json")
    for child in pages.iterdir():
        path = child / "manifest.json"
        if child.name != slug and path.is_file():
            out.append(path)
    return out


def _manifest_title_overlap(manifest: dict, collection: str) -> float:
    wanted = set(_meaningful(collection))
    if not wanted:
        return 0.0
    title = str(manifest.get("title") or "")
    if title.startswith("TEST"):
        seen = {str((t.get("title") or "")).split(" — ")[0] for t in manifest.get("tracks") or []}
        candidates = seen
    else:
        candidates = {title}
    best = 0.0
    for item in candidates:
        have = set(_meaningful(item))
        if have:
            best = max(best, len(wanted & have) / len(wanted))
    return best


def _find_page(project: dict, root: Path, slug: str | None, track: int | None, collection: str):
    """Return the saved page image for a chapter, keyed on a real manifest."""
    title_nums = re.search(r"\bpage\s+(\d+)\b", str(project.get("title") or ""), re.I)
    collection_nums = re.search(r"\bpage\s+(\d+)\b", str(project.get("library", {}).get("chapterTitle") or ""), re.I)
    page_num = int((title_nums or collection_nums).group(1)) if (title_nums or collection_nums) else None
    best = None
    for path in _manifest_paths(root, slug):
        manifest = _read_json(path, {}) or {}
        entries = manifest.get("tracks") or []
        job_slug = path.parent.name
        same_job = bool(slug and job_slug == slug)
        overlap = _manifest_title_overlap(manifest, collection)
        if not same_job and overlap < 0.8:
            continue
        for entry in entries:
            img = Path(str(entry.get("page_image") or ""))
            if not img.is_file():
                continue
            ttrack = int(entry.get("track") or 0)
            etitle = str(entry.get("title") or "")
            matched = False
            if same_job and track is not None and ttrack == int(track):
                matched = True
            elif page_num is not None and re.search(r"\bpage\s+%d\b" % page_num, etitle, re.I):
                # Confirm the page belongs to this collection (important for
                # the mixed multi-book test manifest).
                if overlap >= 0.8:
                    matched = True
            elif _norm_compact(etitle) and _norm_compact(etitle) == _norm_compact(project.get("title")):
                matched = True
            if not matched:
                continue
            score = (3 if same_job else 1) + overlap + (1 if page_num is not None else 0)
            candidate = {
                "path": img, "track": ttrack, "spine": entry.get("spine"),
                "manifest": job_slug, "manifestTitle": manifest.get("title") or "",
                "title": etitle, "score": score,
            }
            if best is None or candidate["score"] > best["score"]:
                best = candidate
    return best


def _old_chapters(root: Path, slug: str | None) -> list[dict]:
    if not slug:
        return []
    job = _read_json(jobs_root() / slug / "job.json", {}) or {}
    return [c for c in (job.get("chapters") or []) if isinstance(c, dict)]


def _resolve_track(project: dict, root: Path, slug: str | None, chapters: list[dict]):
    """Find this project's old-pipeline track number without title-only guessing."""
    # Saved page manifests often use "Page N" as the track title.  That mapping
    # is exact for the current book and should beat ordinal guessing.
    title_page = re.search(r"\bpage\s+(\d+)\b", str(project.get("title") or ""), re.I)
    if title_page and slug:
        n = int(title_page.group(1))
        manifest_path = root / "pages" / slug / "manifest.json"
        manifest = _read_json(manifest_path, {}) or {}
        if any(int(e.get("track") or 0) == n for e in manifest.get("tracks") or []):
            return n
    part_re = re.compile(r"\s*(?:[·:\-–—]\s*)?\(?\bpart\s*\d+\b\)?\s*$", re.I)
    titles = [project.get("title"), (project.get("library") or {}).get("chapterTitle")]
    bases = []
    for value in titles:
        s = str(value or "").strip()
        stripped = part_re.sub("", s).strip()
        if stripped and stripped != s:
            bases.append(stripped)
    titles = titles + bases
    wanted = {_norm_compact(t) for t in titles}
    wanted.discard("")
    wanted_token_seqs = []
    for value in titles:
        seq = _tokens(value)
        if seq and seq not in wanted_token_seqs:
            wanted_token_seqs.append(seq)
    if wanted and chapters:
        hits = []
        for i, ch in enumerate(chapters):
            old = _norm_compact(ch.get("title"))
            if old and old in wanted:
                hits.append(i)
        if len(hits) == 1:
            return hits[0] + 1
        # Older jobs sometimes prefix every chapter title with an author label.
        if not hits:
            suffix_hits = set()
            for i, ch in enumerate(chapters):
                old_seq = _tokens(ch.get("title"))
                for seq in wanted_token_seqs:
                    if len(old_seq) > len(seq) and old_seq[-len(seq):] == seq:
                        suffix_hits.add(i)
            if len(suffix_hits) == 1:
                return next(iter(suffix_hits)) + 1
    # Yoto's chapter order is the audio order.  Only use it when the archive's
    # chapter count agrees, so a partial multi-book archive is never mapped by
    # an offset.
    m = re.search(r"ch-\d+-(\d+)$", str((project.get("library") or {}).get("chapterKey") or ""))
    if m and chapters:
        idx = int(m.group(1)) - 1
        total_projects = 0
        try:
            from . import iconlab
            total_projects = sum(1 for x in iconlab.list_projects()
                                 if (x.get("collection") or "") == (project.get("collection") or ""))
        except Exception:
            total_projects = 0
        same_old_title = len({_norm_compact(c.get("title")) for c in chapters}) <= 1
        if (idx >= 0 and idx < len(chapters)
                and (not total_projects or total_projects == len(chapters) or same_old_title)):
            return idx + 1
    return None


def _string_list(value, limit=8) -> list[str]:
    out = []
    for item in value or []:
        if isinstance(item, dict):
            item = item.get("label") or item.get("name") or item.get("moment") or ""
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text[:500])
        if len(out) >= limit:
            break
    return out


_ORDINAL_INDEX = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2,
    "last": -1, "final": -1,
}


def _research_character_looks(research_md: str) -> list[tuple[str, str]]:
    """Parse the book note's bullet list of recurring character looks."""
    m = re.search(r"^##\s+Recurring characters[^\n]*\n(.*?)(?=^##\s|\Z)", research_md or "",
                  re.M | re.S | re.I)
    if not m:
        return []
    out: list[tuple[str, str]] = []
    for line in m.group(1).splitlines():
        hit = re.match(r"^\s*[-*]\s*([^:]{2,110}):\s*(.+)$", line)
        if hit:
            out.append((hit.group(1).strip(), hit.group(2).strip()))
    return out


def _canonical_ordinal_character(project_title: str, research_md: str) -> str:
    """Resolve a title like “Stave Three · The Second Spirit” from the book note.

    Saved briefs can latch onto a chapter's closing cliffhanger (the arrival of
    the *next* spirit).  When a chapter's own title identifies an ordinal
    spirit and the research note lists the named ghost characters in story
    order, use that canonical name as a sanity check before replacing an
    already-specific editable brief.  No title or character name is hardcoded.
    """
    hit = re.search(r"\b(first|second|third|last|final|1st|2nd|3rd)\s+(?:of\s+the\s+)?(?:three\s+)?(?:spirit|ghost)s?\b",
                    project_title or "", re.I)
    if not hit:
        return ""
    ghosts = [name for name, _desc in _research_character_looks(research_md)
              if re.match(r"^(?:the\s+)?ghost\s+of\s+", name.strip(), re.I)]
    if not ghosts:
        return ""
    idx = _ORDINAL_INDEX[hit.group(1).lower()]
    return ghosts[idx] if -len(ghosts) <= idx < len(ghosts) else ""


def _compose_brief(entry: dict, digest: dict, text: str, context: dict, old_brief: dict,
                   research_md: str = "", project_title: str = "") -> dict:
    """Turn an old grounded brief/digest into Icon Lab's editable brief shape."""
    entry = entry if isinstance(entry, dict) else {}
    digest = digest if isinstance(digest, dict) else {}
    ib = entry.get("icon_brief") if isinstance(entry.get("icon_brief"), dict) else {}
    key = entry.get("key_element") if isinstance(entry.get("key_element"), dict) else {}
    subject = str(ib.get("subject") or "").strip()
    action = str(ib.get("action") or "").strip()
    main = str(entry.get("main_idea") or digest.get("best_moment") or "").strip()
    summary = str(digest.get("summary") or main or "").strip()
    evidence = str(key.get("evidence") or "").strip()
    props = _string_list(ib.get("props"), 5)
    events = _string_list(digest.get("key_events"), 6)
    key_label = str(key.get("label") or "").strip()
    if not subject:
        subject = str(digest.get("best_moment") or main or "")
    hero = subject + ((" — " + action) if action else "")
    must = key_label or ", ".join(props) or main
    if not hero and not must:
        return {}
    canonical = _canonical_ordinal_character(project_title, research_md)
    if canonical:
        core = [w for w in _meaningful(canonical) if w not in ("ghost", "christmas", "s")]
        old_terms = set(_meaningful(old_brief.get("hero") or ""))
        saved_terms = set(_meaningful(hero))
        # The saved key moment is about a different figure, while the existing
        # editable brief already names the character the chapter title calls
        # for (e.g. a cliffhanger hooded phantom vs. the jolly second spirit).
        # Keep the specific editable brief instead of degrading it.
        if core and not any(w in saved_terms for w in core) and any(w in old_terms for w in core):
            return {}
    palette = ib.get("palette") or []
    if isinstance(palette, str):
        palette_text = palette
    else:
        palette_text = ", ".join(str(p).strip() for p in palette if str(p).strip())
    avoid = _string_list(ib.get("avoid"), 8)
    extra = "Ground the illustration in this chapter's actual story moment, not a generic hero portrait."
    if main:
        extra += " Story beat: " + main + "."
    if evidence:
        extra += " Evidence from the chapter: “" + evidence[:420] + "”."
    if context.get("savedPageTrack"):
        extra += " A real page illustration from this story is supplied as a reference."
    if context.get("hasTranscript"):
        extra += " Grounded in the saved audio transcript."
    notes = summary
    if events:
        notes += ("\n\nChapter beats: " + " · ".join(events)) if notes else ("Chapter beats: " + " · ".join(events))
    negative = str(old_brief.get("negative") or "")
    for item in avoid:
        if item.lower() not in negative.lower():
            negative = (negative + ", " if negative else "") + item
    return {
        "hero": hero[:1600], "mustShow": must[:1600], "layout": str(ib.get("composition") or "")[:1600],
        "palette": palette_text[:1600], "extra": extra[:4000], "notes": notes[:8000],
        "negative": negative[:4000], "style": str(old_brief.get("style") or ""),
    }


def _brief_is_editable_auto(project: dict) -> bool:
    """The importer may ground a generic/auto brief, never a user-written one."""
    origin = str(project.get("briefOrigin") or "")
    if origin == "user":
        return False
    if origin in ("auto", "grounded", "imported", "known-book"):
        return True
    b = project.get("brief") or {}
    hero = str(b.get("hero") or "").strip()
    title = str(project.get("title") or "").strip()
    if not hero or hero == title:
        return True
    if hero.startswith("A distinctive storybook scene from") or hero.startswith("Illustrate this exact story beat"):
        return True
    # Projects created before briefOrigin was stored still need a safe auto/user
    # distinction.  Archive imports and briefs carrying recorded auto-enrichment
    # provenance are auto-authored; an unattributed later history edit is a
    # user edit and stays untouched.
    lib = project.get("library") or {}
    if project.get("origin") == "archive-round2" or lib.get("archiveItemId"):
        return True
    history = project.get("briefHistory") or []
    if history:
        last_reason = str((history[-1] or {}).get("reason") or "")
        if last_reason.startswith("Known-book chapter enrichment") or last_reason.startswith("Grounded from saved book knowledge"):
            return True
        return False
    if any(str((n or {}).get("source") or "") == "iconlab-known-book" for n in project.get("qualityNotes") or []):
        return True
    return False


def _dims_and_check(data: bytes):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as probe:
            probe.load()
            return [int(probe.width), int(probe.height)], (probe.format or "").upper()
    except Exception:
        return None, ""


def _ref_priority(ref: dict) -> int:
    origin = str(ref.get("origin") or "")
    if origin == "user-upload":
        return 1000
    if origin == "saved-book-page":
        return 100
    if origin == "saved-research":
        return 80
    if ref.get("id") == "src-cover" or ref.get("kind") == "Yoto library book cover":
        return 30
    if origin in ("project-real-source", "archive"):
        return 25
    return 50


def _rebalance_auto_refs(project: dict, max_refs: int):
    """Keep auto-added references within the model's input limit.

    A user's own uploads/pastes are never paused automatically.  When there
    are already three active user references, an extra automatic reference is
    stored paused for the user to choose later.  When a chapter-specific
    saved illustration is active, an auto-added generic book cover is demoted
    to paused (restorable in one click) rather than competing with it.
    """
    refs = project.get("references") or []
    active = [r for r in refs if r.get("active", True) and not r.get("removedAt")]
    paused = []
    if len(active) > max_refs:
        # Pause the lowest-priority automatically-added references first.
        automatic = [r for r in active if r.get("origin") != "user-upload"]
        for ref in sorted(automatic, key=_ref_priority):
            if len([r for r in refs if r.get("active", True) and not r.get("removedAt")]) <= max_refs:
                break
            ref["active"] = False
            ref["autoPausedAt"] = ref.get("autoPausedAt") or None
            ref["autoPausedReason"] = "auto: kept within the %d-image generation limit" % max_refs
            paused.append(ref.get("id"))
    chapter_specific = [r for r in refs if r.get("active", True) and not r.get("removedAt")
                        and r.get("origin") in ("saved-book-page", "saved-research")]
    if chapter_specific:
        for ref in refs:
            if not ref.get("active", True) or ref.get("removedAt") or ref.get("origin") != "project-real-source":
                continue
            kind = str(ref.get("kind") or "").lower()
            if ref.get("id") == "src-cover" or "cover" in kind:
                ref["active"] = False
                ref["autoPausedAt"] = ref.get("autoPausedAt") or None
                ref["autoPausedReason"] = "auto: chapter-specific saved reference is available; cover kept for optional use"
                paused.append(ref.get("id"))
    return paused


def _attach_saved_ref(project: dict, iconlab, root: Path, source: Path, *, origin: str, role: str,
                      importance: str, kind: str, note: str, source_group: str, priority_note: str = ""):
    """Copy one saved reference into the project store and register it once."""
    refs = project.setdefault("references", [])
    if not source.is_file():
        return None, "missing"
    try:
        size = source.stat().st_size
        if size <= 0 or size > iconlab.MAX_REFERENCE_BYTES:
            return None, "too large"
        data = source.read_bytes()
        dims, fmt = _dims_and_check(data)
        if not dims:
            return None, "unreadable"
        digest = iconlab._sha(data)
        rid = "ctx-%s-%s" % ("page" if origin == "saved-book-page" else "art", digest[:10])
        existing = next((r for r in refs if r.get("id") == rid), None)
        if existing is not None:
            # Keep an explicitly paused reference paused; only fill metadata.
            existing.setdefault("provenance", {})
            return existing, "existing"
        ext = source.suffix.lower()
        if ext not in iconlab.REF_EXT:
            ext = ".png" if fmt == "PNG" else ".jpg"
        rel = "references/%s/original%s" % (rid, ext)
        dest_dir = iconlab._project_dir(project["id"]) / "references" / rid
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / ("original" + ext)
        if not dest.exists():
            with dest.open("xb") as handle:
                handle.write(data)
        mime = iconlab.REF_MIME.get(ext, "application/octet-stream")
        order = max([int(r.get("order") or 0) for r in refs] or [0]) + 1
        row = {
            "id": rid, "origin": origin, "active": True, "order": order,
            "filename": source.name, "storedName": dest.name, "file": rel,
            "mime": mime, "sha256": digest, "bytes": len(data), "dimensions": dims,
            "format": fmt, "uploadedAt": None, "addedAt": iconlab.utcnow(),
            "role": role, "importance": importance, "kind": kind, "note": note,
            "provenance": {
                "source": "saved icon research (read-only archive)",
                "sourceGroup": source_group,
                "sourceFile": str(source),
                "originalFilename": source.name,
                "originalBytesUnmodified": True,
                "sha256": digest,
                "priorityNote": priority_note,
            },
            "focus": {"x": 0.5, "y": 0.5, "size": 1.0}, "usedByRawIds": [],
        }
        refs.append(row)
        iconlab._asset_add(project, rid, rel, mime)
        return row, "added"
    except Exception as exc:
        return None, "%s: %s" % (type(exc).__name__, exc)


def _reference_note(collection: str, slug: str | None, filename: str, kind: str) -> str:
    title = collection or (slug or "").replace("-", " ")
    if kind == "saved page":
        return ("Actual saved Read-to-Me page illustration for this chapter from “%s”. Use its visible characters, "
                "action, composition and art style; simplify into one bold icon picture, with no page text or borders." % title)
    return ("Saved official / web reference art for “%s” (%s). Use it to match recurring character design, costume, "
            "colour and illustration style. Do not copy an unrelated scene or any lettering." % (title, filename))


_CAPTION_STOP = {
    "plate", "commons", "wikimedia", "file", "jpg", "jpeg", "png",
    "official", "coloured", "colored", "illustration", "illustrations", "wiki", "www",
    "http", "https", "en", "wikipedia", "org", "google", "images", "image",
    "local", "refs", "saved", "reference", "references", "art", "artwork", "web",
    "url", "urls", "used", "available", "illustrator", "print", "engraving", "etching",
    "watercolour", "watercolor", "pencil", "ink", "drawing", "painting", "sketch",
    "style", "by", "from", "after", "author", "novel", "edition", "public", "domain",
    "source", "sources", "credit", "credits", "original", "photograph", "photo", "scan",
    "depicting", "depicts", "showing", "shows", "scene", "character", "characters",
    "s",
}


def _research_caption(filename: str, research_md: str) -> str:
    """Extract the short description stored beside one saved-art filename.

    Notes vary widely, so this accepts the common ``(artist plate "Title")``
    form and falls back to the text after the filename up to the next file /
    path.  It never guesses from the image itself.
    """
    low = research_md.lower()
    pos = low.find(filename.lower())
    if pos < 0:
        return ""
    tail = research_md[pos + len(filename):].split("\n", 1)[0]
    tail = re.split(r"\b(?:official|image|page|ref)[-_]?\d+\.(?:jpe?g|png|webp)\b|\brefs/", tail,
                    maxsplit=1, flags=re.I)[0]
    bracketed = re.search(r"\(([^()]{3,600})\)", tail)
    if bracketed:
        return bracketed.group(1).strip()
    return tail.strip(" \t-—–:,.;()[]")[:600]


def _caption_tokens(value) -> list[str]:
    """Ordered distinctive-ish terms (used for phrase matching, not display)."""
    return [w for w in _meaningful(value)
            if w not in _CAPTION_STOP and w != "s" and not w.isdigit()]


def _caption_profile(ref_paths: list[Path], research_md: str) -> dict:
    """Build per-file captions and document frequency across this book's art."""
    raw = {p.name: _research_caption(p.name, research_md) for p in ref_paths}
    tokens = {name: _caption_tokens(caption) for name, caption in raw.items()}
    df = Counter(t for seq in tokens.values() for t in set(seq))
    # A word repeated in every plate's caption ("ghost", "scrooge") describes
    # the book, not which scene a plate depicts.  Only caption-specific terms
    # and contiguous phrases are allowed to establish relevance.
    distinctive = {name: [t for t in seq if df[t] == 1] for name, seq in tokens.items()}
    return {"raw": raw, "tokens": tokens, "distinctive": distinctive,
            "captioned": any(bool(v.strip()) for v in raw.values())}


def _longest_phrase_overlap(caption: list[str], chapter: list[str], distinctive: set[str] | None = None) -> tuple[int, int]:
    """Longest matched caption phrase (>=2 words) in the chapter text.

    A phrase consisting only of book-wide words ("ghost christmas") is not
    evidence about a particular scene; every accepted phrase must contain at
    least one caption-specific term.
    """
    best, matched = 1, 0
    for n in range(min(6, len(caption), len(chapter)), 1, -1):
        cap = {tuple(caption[i:i + n]) for i in range(len(caption) - n + 1)}
        got = {tuple(chapter[i:i + n]) for i in range(len(chapter) - n + 1)}
        common = {gram for gram in (cap & got) if not distinctive or any(t in distinctive for t in gram)}
        if common:
            return n, len(common)
    return best, matched


def _art_relevance(filename: str, profile: dict, chapter_text: str) -> dict:
    """Is this saved illustration actually about THIS chapter's beat?

    The old intake score counted any shared story word ("ghost", "Scrooge",
    "Christmas"), so all three Christmas Carol plates scored 2-4 for nearly
    every chapter and the wrong spirits were attached to Marley's chapter.
    The stricter gate now requires either a distinctive caption phrase (a
    contiguous match in the grounded brief), two caption-specific terms, or a
    caption-specific term that occurs in the chapter title.  For A Christmas
    Carol this selects exactly Marley's Ghost, Scrooge's Third Visitor /
    Christmas Present, and The Last of the Spirits for their own chapters.
    """
    seq = profile["tokens"].get(filename) or []
    chapter = _caption_tokens(chapter_text)
    distinctive = set(profile["distinctive"].get(filename) or [])
    overlap = distinctive & set(chapter)
    title_tokens = set(_caption_tokens((chapter_text or "").split("\n", 1)[0]))
    title_overlap = distinctive & title_tokens
    # A long "The Last of the Spirits" caption also contains the ordinary story
    # word "spirits"; that must not make it match "The First Spirits".  A bare
    # name/short caption (<=2 distinctive words) may still match via the title.
    title_strong = title_overlap if len(distinctive) <= 2 else set()
    phrase, phrase_matches = _longest_phrase_overlap(seq, chapter, distinctive) if seq else (0, 0)
    matched = bool(phrase >= 2 or title_strong)
    score = (phrase * 10 if phrase >= 2 else 0) + len(overlap) * 2 + len(title_strong) * 3
    return {"matched": bool(matched), "score": int(score), "phrase": int(phrase),
            "distinctiveMatches": sorted(overlap), "caption": profile["raw"].get(filename) or ""}


def _ref_relevance(filename: str, research_md: str, chapter_text: str) -> int:
    """Backward-compatible scalar score for callers/tests inspecting one file."""
    class _OnePath:
        def __init__(self, name):
            self.name = name
    result = _art_relevance(filename, _caption_profile([_OnePath(filename)], research_md), chapter_text)
    return int(result["score"])


def enrich_project(pid: str, *, refresh: bool = False, add_refs: bool = True) -> dict:
    """Attach saved research/page art and ground this chapter's brief.

    Returns a compact summary.  The caller already has normal Icon Lab locking
    available; this function takes the project lock itself.
    """
    from . import iconlab

    root = saved_root()
    if not root.is_dir():
        return {"ok": True, "available": False, "reason": "No saved book research folder was found.",
                "changed": False}
    with iconlab._project_lock(pid):
        project = iconlab._load_project(pid)
        prior = project.get("storyContext") if isinstance(project.get("storyContext"), dict) else {}
        if not refresh and prior.get("contextVersion") == CONTEXT_VERSION and prior.get("preparedAt"):
            return {"ok": True, "available": True, "changed": False, "context": prior}
        collection = str(project.get("collection") or "")
        slug = _find_job(project, root)
        chapters = _old_chapters(root, slug)
        track = _resolve_track(project, root, slug, chapters)
        page = _find_page(project, root, slug, track, collection)
        if page and track is None:
            track = int(page["track"])
        analysis = root / "analysis" / slug if slug else Path()
        digests = _read_json(analysis / "chapter-digests.json", {}) or {} if slug else {}
        transcripts = _read_json(analysis / "chapter-transcripts.json", {}) or {} if slug else {}
        briefs_path = analysis / "briefs-rtm.json"
        if not briefs_path.is_file():
            briefs_path = analysis / "briefs-chapters.json"
        briefs = _read_json(briefs_path, {}) or {} if slug else {}
        asr = _read_json(analysis / "asr.json", {}) or {} if slug else {}
        track_key = str(track) if track is not None else ""
        entry = briefs.get(track_key, {}) if isinstance(briefs, dict) else {}
        digest = digests.get(track_key, {}) if isinstance(digests, dict) else {}
        tx_entry = transcripts.get(track_key, {}) if isinstance(transcripts, dict) else {}
        asr_entry = asr.get(track_key, {}) if isinstance(asr, dict) else {}
        transcript_text = str(tx_entry.get("text") or asr_entry.get("text") or "").strip()
        research_md = _read_text(root / "research" / ((slug or "") + ".md"))
        page_section = research_md[:research_md.find("\n## ")] if "\n## " in research_md else research_md[:1800]
        source_bits = []
        if transcript_text:
            source_bits.append("saved audio transcript")
        if page:
            source_bits.append("saved story page")
        if research_md:
            source_bits.append("book research")
        if entry or digest:
            source_bits.append("grounded chapter brief")
        now = iconlab.utcnow()
        context = dict(prior)
        context.update({
            "contextVersion": CONTEXT_VERSION, "preparedAt": now, "available": True,
            "matchedJob": slug or "", "track": track, "chapterTitle": "",
            "sourceKind": " + ".join(source_bits) if source_bits else "no matching saved research",
            "mainIdea": str(entry.get("main_idea") or digest.get("best_moment") or ""),
            "summary": str(digest.get("summary") or "")[:2400],
            "evidence": str((entry.get("key_element") or {}).get("evidence") or "") if isinstance(entry.get("key_element"), dict) else "",
            "keyEvents": _string_list(digest.get("key_events"), 6),
            "objects": _string_list(digest.get("objects"), 8),
            "hasTranscript": bool(transcript_text), "transcriptChars": len(transcript_text),
            "hasSavedPage": bool(page), "savedPageTrack": int(page["track"]) if page else None,
            "hasResearch": bool(research_md), "researchExcerpt": page_section[:1800],
            "groundedBrief": False, "referencesAdded": [], "autoPaused": [],
            "warnings": [],
        })
        try:
            context["chapterTitle"] = str((chapters[track - 1] if track and 0 < track <= len(chapters) else {}).get("title") or "")
        except Exception:
            pass
        # Initialise brief provenance for projects created before this field.
        if not project.get("briefOrigin"):
            project["briefOrigin"] = "auto" if _brief_is_editable_auto(project) else "user"
        if entry or digest:
            old_brief = dict(project.get("brief") or {})
            composed = _compose_brief(entry, digest, transcript_text, context, old_brief,
                                      research_md=research_md, project_title=str(project.get("title") or ""))
            if composed and _brief_is_editable_auto(project):
                changed_keys = []
                for key, value in composed.items():
                    if key == "style" and not value:
                        continue
                    if value and project["brief"].get(key, "") != value:
                        project["brief"][key] = value
                        changed_keys.append(key)
                if changed_keys:
                    project.setdefault("briefHistory", []).append({
                        "at": now, "previous": old_brief, "reason": "Grounded from saved book knowledge: " + context["sourceKind"],
                    })
                    project["briefRevision"] = int(project.get("briefRevision") or 1) + 1
                    iconlab._event(project, "brief-grounded-from-book", sourceKind=context["sourceKind"],
                                   matchedJob=slug, track=track, changed=changed_keys)
                project["briefOrigin"] = "grounded"
                context["groundedBrief"] = True
            elif composed:
                context["groundedBrief"] = bool(project.get("briefOrigin") == "grounded")
        # ---- project-owned reference images ---------------------------------
        if add_refs and slug:
            added, paused = [], []
            if page:
                row, status = _attach_saved_ref(
                    project, iconlab, root, page["path"], origin="saved-book-page", role=PAGE_ROLE,
                    importance="must_use", kind="saved page",
                    note=_reference_note(collection, slug, page["path"].name, "saved page"),
                    source_group="pages:%s:%s" % (page["manifest"], page["track"]),
                    priority_note="Highest priority: actual saved page for this chapter.")
                if status == "added": added.append(row["id"])
                elif status not in ("existing", "missing"): context["warnings"].append("Saved page was not attached: " + str(status))
            ref_dir = root / "refs" / slug
            ref_paths = sorted([p for p in ref_dir.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")]) if ref_dir.is_dir() else []
            chapter_text = str(project.get("title") or "") + "\n" + " ".join([
                str(context.get("mainIdea") or ""), str(context.get("summary") or ""),
                str(context.get("evidence") or ""), transcript_text[:2400],
                str((project.get("brief") or {}).get("hero") or ""),
                str((project.get("brief") or {}).get("mustShow") or ""),
                str((project.get("brief") or {}).get("layout") or ""),
            ])
            profile = _caption_profile(ref_paths[:12], research_md)
            scored = [(img, _art_relevance(img.name, profile, chapter_text)) for img in ref_paths[:12]]
            if profile["captioned"]:
                relevant = [(img, rel) for img, rel in scored if rel["matched"]]
                omitted = [img.name for img, rel in scored if not rel["matched"]]
                relevant.sort(key=lambda pair: (-pair[1]["score"], pair[0].name))
            else:
                # Old notes sometimes only describe the art family
                # ("official-01..03.jpg - Quentin Blake ...").  With no
                # per-picture caption there is no evidence to reject one, so
                # preserve the existing family-level behaviour.
                relevant = [(img, {"matched": True, "score": 0, "caption": ""}) for img in ref_paths[:8]]
                omitted = []
            for idx, (img, rel) in enumerate(relevant):
                rel_score = int(rel.get("score") or 0)
                importance = "must_use" if (idx == 0 and (rel_score > 0 or len(relevant) == 1)) else "inspiration_only"
                row, status = _attach_saved_ref(
                    project, iconlab, root, img, origin="saved-research", role=ROLE,
                    importance=importance, kind="saved reference art",
                    note=_reference_note(collection, slug, img.name, "official"),
                    source_group="refs:%s:%s" % (slug, img.name),
                    priority_note="Official/web reference art from saved research; caption-match score %d%s." % (
                        rel_score, (": " + str(rel.get("caption") or "")) if rel.get("caption") else ""))
                if status == "added": added.append(row["id"])
                elif status not in ("existing", "missing"): context["warnings"].append("Reference %s was not attached: %s" % (img.name, status))
                if row is not None and status == "existing":
                    row["importance"] = importance
                    row.setdefault("provenance", {})["priorityNote"] = (
                        "Official/web reference art from saved research; caption-match score %d." % rel_score)
            # Reconcile refs copied by the earlier permissive rule.  They stay
            # in the project (history + original bytes untouched) but are
            # paused as mismatches so a later H3/Qwen job cannot receive the
            # wrong spirits as an inspiration cue.
            by_name = {img.name: rel for img, rel in scored}
            for ref in project.get("references") or []:
                if ref.get("origin") != "saved-research":
                    continue
                provenance = ref.get("provenance") or {}
                if not str(provenance.get("sourceGroup") or "").startswith("refs:%s:" % slug):
                    continue
                rel = by_name.get(str(ref.get("filename") or ""))
                if rel is None:
                    continue
                if profile["captioned"] and not rel["matched"]:
                    if ref.get("active", True) or not ref.get("autoPausedReason"):
                        paused.append(ref.get("id"))
                    ref["active"] = False
                    ref["importance"] = "inspiration_only"
                    ref["autoPausedAt"] = ref.get("autoPausedAt") or now
                    ref["autoPausedReason"] = "auto: saved-art caption does not match this chapter's story beat"
                    provenance["priorityNote"] = "Not matched to this chapter; kept paused as visual history."
            paused += _rebalance_auto_refs(project, iconlab.AUTO_INPUT_REFS)
            paused = list(dict.fromkeys(p for p in paused if p))
            context["referencesAdded"] = added
            context["autoPaused"] = paused
            context["officialRefOrder"] = [img.name for img, _rel in relevant]
            context["officialRefsOmitted"] = omitted
            if added or paused:
                iconlab._event(project, "context-references-updated", added=added, paused=paused,
                               matchedJob=slug, track=track, savedPageTrack=(page or {}).get("track"),
                               omitted=omitted)
            project["storyContext"] = context
        else:
            project["storyContext"] = context
        project["updatedAt"] = now
        iconlab._write_json(iconlab._project_path(pid), project)
        summary = {k: context.get(k) for k in ("contextVersion", "preparedAt", "available", "sourceKind",
                                                "matchedJob", "track", "mainIdea", "summary", "hasTranscript",
                                                "hasSavedPage", "savedPageTrack", "groundedBrief",
                                                "referencesAdded", "autoPaused", "officialRefOrder",
                                                "officialRefsOmitted")}
        return {"ok": True, "available": True, "changed": True, "context": summary}


def capabilities() -> dict:
    root = saved_root()
    analysis = root / "analysis"
    count = sum(1 for d in analysis.iterdir() if d.is_dir()) if analysis.is_dir() else 0
    refs = root / "refs"
    ref_count = sum(1 for d in refs.iterdir() if d.is_dir()) if refs.is_dir() else 0
    pages = root / "pages"
    page_manifests = sum(1 for d in pages.iterdir() if (d / "manifest.json").is_file()) if pages.is_dir() else 0
    return {"available": bool(root.is_dir()), "analysisFolders": count, "referenceFolders": ref_count,
            "pageManifests": page_manifests, "contextVersion": CONTEXT_VERSION}
