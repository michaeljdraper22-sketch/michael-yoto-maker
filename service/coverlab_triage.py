"""Pure deterministic triage for the Cover Art Director.

This module deliberately has no model, network, filesystem or Cover Lab import.
It only reads the plain project/treatment/source dictionaries already stored by
the lab.  The running MYM server calls it; the stdio MCP process never does.

The first policy is intentionally conservative: a clear draft needs a trusted
catalogue portrait, native print resolution, exact title/author metadata and no
warning other than the routine "not OCR-verified" advisory.  Anything else is
either an exception for a reviewer or a hard stop for the user.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

TRIAGE_VERSION = "coverlab-triage-v1"

DISPOSITIONS = (
    "draft_ready",
    "needs_visual_review",
    "needs_metadata_help",
    "needs_original",
    "blocked_ambiguous",
)
FLAGGED_DISPOSITIONS = tuple(x for x in DISPOSITIONS if x != "draft_ready")

TRUSTED_PROVIDERS = frozenset(("apple-books", "google-books"))
MASTER_W = 720
MASTER_H = 1141

# Keep these in one place: they are the policy thresholds recorded in the
# baseline and are expected to be revisited with the user after measured trials.
MIN_TITLE_SIM = 0.985
MIN_AUTHOR_SIM = 0.95
MAX_DRAFT_CROP = 0.115
MIN_PRINT_QUALITY = 85.0

ROUTINE_WARNINGS = frozenset((
    "Metadata matched automatically; printed title/author/edition have not been OCR-verified.",
))

# Prefixes whose structured field already produces a specific reason code.
_EXPLAINED_WARNING_PREFIXES = (
    "Open Library scan",
    "Limited source:",
    "Heavy centre crop:",
    "Designed ambient wrap:",
    "Related collection cover:",
    "Automatic packaging trim removed",
    "Original generated illustration",
    "Check character anatomy,",
    "The illustration fills the card edge-to-edge;",
    "The portrait painting was resampled",
    "Metadata matched automatically;",
)

REASON_PRIORITY = (
    "preparation_not_run",
    "treatments_not_built",
    "generated_original",
    "packaging_trim",
    "ambient_wrap_not_published_portrait",
    "open_library_scan",
    "collection_parent_match",
    "heavy_crop",
    "low_resolution_source",
    "low_print_quality",
    "untrusted_provider",
    "invalid_master_dimensions",
    "candidate_warning",
    "unclassified_treatment",
    "title_match_not_exact",
    "author_not_confirmed",
    "no_published_cover_found",
    "candidates_rejected",
    "no_usable_real_cover",
    "album_or_audio_ambiguity",
    "brand_or_media_ambiguity",
    "series_or_volume_ambiguity",
    "creative_direction_unclear",
    "original_theme_clear",
    "clear_real_cover",
    "agent_reviewed_provisional",
    "already_chosen",
)
_REASON_RANK = {code: i for i, code in enumerate(REASON_PRIORITY)}

_ALBUM_RE = re.compile(r"\b(?:album|soundtrack|music|songs?|lullabies|playlist|sing[ -]?along)\b", re.I)
_BRAND_RE = re.compile(
    r"\b(?:disney|pixar|nickelodeon|mattel|hasbro|lego|marvel|dc comics|dreamworks|"
    r"peppa pig|paw patrol|bluey|cbeebies|bbc)\b",
    re.I,
)
_SERIES_VOLUME_RE = re.compile(r"(?:\b(?:book|volume|vol\.?|no\.?)\s*\d+\b|#\s*\d+\b|\bseries\b)", re.I)
_ANTHOLOGY_RE = re.compile(
    r"\b(?:storytime|story time|anthology|collected|collection|omnibus|treasury|"
    r"bedtime stories?|nursery rhymes?|short stories|fairy tales?|picture books?|"
    r"story collection)\b",
    re.I,
)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("&", " and ").replace("’", "'").replace("‘", "'")
    text = re.sub(r"['’]", "", text)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _first_author(author: Any) -> str:
    raw = _text(author)
    if raw.casefold() in {"", "various", "unknown", "various authors", "n/a", "anonymous"}:
        return ""
    first = re.split(r"\s*[,;/]\s*", raw)[0].strip()
    if first.casefold() in {"various", "unknown"}:
        return ""
    return first


def _author_confirmed(card_author: Any, source_authors: Any, stored_sim: Any) -> bool:
    """Confident author match without crediting an arbitrary different author.

    Catalogue records sometimes credit an illustrator alongside the author
    ("Roald Dahl & Quentin Blake") and score 0.95 by containment.  That is a
    confident primary-author match, not the exact 1.0 case.  We accept only
    containment of the whole normalised card author and the existing >=0.95
    threshold; a merely fuzzy spelling remains an exception.
    """
    wanted = _norm(_first_author(card_author))
    if not wanted:
        return False
    if isinstance(source_authors, str):
        source_authors = [source_authors]
    candidates = []
    for item in source_authors or []:
        norm = _norm(item)
        if norm:
            candidates.append(norm)
    if not candidates:
        return False
    try:
        sim = float(stored_sim) if stored_sim is not None else 0.0
    except (TypeError, ValueError):
        sim = 0.0
    # The containment rule itself is exact on normalised tokens.  The stored
    # score is also required when present so a future scoring change cannot
    # silently widen this policy.
    contained = any(norm == wanted or re.search(r"(?:^| )" + re.escape(wanted) + r"(?: |$)", norm)
                    for norm in candidates)
    return bool(contained and (stored_sim is None or sim >= MIN_AUTHOR_SIM - 1e-9))


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _reason_order(reasons) -> list[str]:
    unique = set(reasons)
    return sorted(unique, key=lambda code: (_REASON_RANK.get(code, 10_000), code))


def _sorted_treatments(items: list[dict]) -> list[dict]:
    def key(t: dict):
        return (
            -_float(t.get("rankScore")),
            0 if t.get("kind") == "portrait" else 1,
            str(t.get("kindLabel") or ""),
            str(t.get("id") or ""),
        )
    return sorted(items, key=key)


def _assess_treatment(project: dict, treatment: dict, source: dict | None) -> dict:
    """Return clean/metadata/visual flags for one treatment."""
    visual: set[str] = set()
    metadata: set[str] = set()
    kind = str(treatment.get("kind") or "")
    provider = str(treatment.get("sourceProvider") or (source or {}).get("provider") or "")
    title = _text(project.get("title"))
    author = _text(project.get("author"))

    if kind == "original":
        visual.add("generated_original")
    elif kind == "trimmed":
        visual.add("packaging_trim")
    elif kind == "ambient":
        visual.add("ambient_wrap_not_published_portrait")
    elif kind != "portrait":
        visual.add("unclassified_treatment")

    if kind in ("portrait", "trimmed", "ambient") and provider not in TRUSTED_PROVIDERS:
        if provider == "open-library":
            visual.add("open_library_scan")
        else:
            visual.add("untrusted_provider")

    match_type = str(treatment.get("matchType") or (source or {}).get("matchType") or "")
    title_sim_raw = treatment.get("titleSim")
    if title_sim_raw is None:
        title_sim_raw = (source or {}).get("titleSim")
    author_sim_raw = treatment.get("authorSim")
    if author_sim_raw is None:
        author_sim_raw = (source or {}).get("authorSim")
    source_authors = (source or {}).get("authors") or treatment.get("sourceAuthors") or []

    if kind in ("portrait", "trimmed", "ambient"):
        if match_type == "collection-parent":
            visual.add("collection_parent_match")
        if match_type != "exact" or title_sim_raw is None or _float(title_sim_raw) < MIN_TITLE_SIM:
            metadata.add("title_match_not_exact")
        if not _author_confirmed(author, source_authors, author_sim_raw):
            metadata.add("author_not_confirmed")

    # Print resolution: native source pixels, not the always-720 master size.
    src_w = int(_float(treatment.get("sourceWidth") or (source or {}).get("width")))
    src_h = int(_float(treatment.get("sourceHeight") or (source or {}).get("height")))
    if kind in ("portrait", "trimmed", "ambient"):
        if src_w < MASTER_W or src_h < MASTER_H or bool(treatment.get("upscaled")):
            visual.add("low_resolution_source")
        print_quality = treatment.get("printQuality")
        if print_quality is None and source is not None:
            print_quality = source.get("printQuality")
        if print_quality is not None and _float(print_quality) < MIN_PRINT_QUALITY:
            visual.add("low_print_quality")
        if _float(treatment.get("cropLoss")) > MAX_DRAFT_CROP:
            visual.add("heavy_crop")

    if treatment.get("width") not in (None, MASTER_W) or treatment.get("height") not in (None, MASTER_H):
        visual.add("invalid_master_dimensions")

    for warning in treatment.get("warnings") or []:
        msg = _text(warning)
        if not msg or msg in ROUTINE_WARNINGS:
            continue
        if kind == "original":
            continue
        if any(msg.startswith(prefix) for prefix in _EXPLAINED_WARNING_PREFIXES):
            continue
        visual.add("candidate_warning")

    return {
        "clean": not visual and not metadata,
        "visual": visual,
        "metadata": metadata,
        "reasons": visual | metadata,
    }


def _brief(project: dict, triage: dict) -> dict:
    return {
        "id": str(project.get("id") or ""),
        "title": _text(project.get("title")),
        "author": _text(project.get("author")),
        "state": str(project.get("state") or _state_for(project)),
        "disposition": triage.get("disposition"),
        "reasonCodes": list(triage.get("reasonCodes") or []),
    }


def _state_for(project: dict) -> str:
    chosen_id = project.get("chosenTreatmentId")
    tids = {t.get("id") for t in project.get("treatments") or [] if not t.get("rejected")}
    if chosen_id and chosen_id in tids:
        return "chosen"
    if tids:
        return "ready"
    if project.get("lastRun") or project.get("searchLog"):
        return "needs-original"
    return "new"


def _no_active_result(project: dict, rejected_any: bool) -> dict:
    title = _text(project.get("title"))
    author = _text(project.get("author"))
    missing = "candidates_rejected" if rejected_any else "no_published_cover_found"
    ambiguity: list[str] = []
    if _ALBUM_RE.search(title):
        ambiguity.append("album_or_audio_ambiguity")
    if _BRAND_RE.search(title + " " + author):
        ambiguity.append("brand_or_media_ambiguity")
    if _SERIES_VOLUME_RE.search(title):
        ambiguity.append("series_or_volume_ambiguity")
    if ambiguity:
        return {"disposition": "blocked_ambiguous", "reasonCodes": ambiguity + [missing]}
    if _ANTHOLOGY_RE.search(title):
        return {"disposition": "needs_original", "reasonCodes": [missing, "original_theme_clear"]}
    return {"disposition": "blocked_ambiguous", "reasonCodes": [missing, "creative_direction_unclear"]}


def triage_project(project: dict) -> dict:
    """Compute disposition, reason codes and at most one draft recommendation."""
    p = project if isinstance(project, dict) else {}
    treatments = [t for t in p.get("treatments") or [] if isinstance(t, dict)]
    sources = {s.get("id"): s for s in p.get("sources") or [] if isinstance(s, dict) and s.get("id")}
    active = _sorted_treatments([t for t in treatments if not t.get("rejected")])
    rejected = [t for t in treatments if t.get("rejected")]
    active_ids = {t.get("id") for t in active}
    chosen_id = str(p.get("chosenTreatmentId") or "")
    chosen = next((t for t in active if t.get("id") == chosen_id), None) if chosen_id else None
    settled = chosen is not None

    base = {
        "version": TRIAGE_VERSION,
        "settled": settled,
        "chosenTreatmentId": chosen.get("id") if chosen else None,
        "activeCount": len(active),
        "rejectedCount": len(rejected),
        "recommendedTreatmentId": None,
        "recommendationOrigin": None,
        "policy": {
            "minTitleSim": MIN_TITLE_SIM,
            "minAuthorSim": MIN_AUTHOR_SIM,
            "maxDraftCrop": MAX_DRAFT_CROP,
            "minPrintQuality": MIN_PRINT_QUALITY,
            "trustedProviders": sorted(TRUSTED_PROVIDERS),
            "master": [MASTER_W, MASTER_H],
        },
    }

    # An accepted card is settled.  We still report how its chosen artwork
    # scores against the same strict quality boundary, for the pilot baseline,
    # but never create a draft recommendation or put it back in the agent queue.
    if chosen is not None:
        assessment = _assess_treatment(p, chosen, sources.get(chosen.get("sourceId")))
        if assessment["clean"]:
            result = {"disposition": "draft_ready", "reasonCodes": ["clear_real_cover", "already_chosen"]}
        else:
            result = {"disposition": "needs_visual_review", "reasonCodes": list(assessment["reasons"]) + ["already_chosen"]}
        result.update(base)
        result["reasonCodes"] = _reason_order(result["reasonCodes"])
        return result

    if not active:
        if not treatments and not (p.get("searchLog") or p.get("lastRun") or p.get("sources")):
            result = {"disposition": "needs_metadata_help", "reasonCodes": ["preparation_not_run"]}
        elif not treatments and p.get("sources"):
            result = {"disposition": "needs_metadata_help", "reasonCodes": ["treatments_not_built"]}
        else:
            result = _no_active_result(p, bool(rejected))
        result.update(base)
        result["reasonCodes"] = _reason_order(result["reasonCodes"])
        return result

    assessments = {
        t.get("id"): _assess_treatment(p, t, sources.get(t.get("sourceId")))
        for t in active
    }
    clean = [t for t in active if assessments[t.get("id")]["clean"]]
    if clean:
        # active is already in deterministic rank order.
        pick = clean[0]
        out = dict(base)
        out.update({
            "disposition": "draft_ready",
            "reasonCodes": ["clear_real_cover"],
            "recommendedTreatmentId": pick.get("id"),
            "recommendationOrigin": "deterministic",
        })
        out["reasonCodes"] = _reason_order(out["reasonCodes"])
        return out

    metadata_only = [
        t for t in active
        if assessments[t.get("id")]["metadata"] and not assessments[t.get("id")]["visual"]
    ]
    union = set()
    for a in assessments.values():
        union |= a["reasons"]
    out = dict(base)
    if metadata_only:
        out.update({"disposition": "needs_metadata_help", "reasonCodes": list(union)})
    else:
        out.update({"disposition": "needs_visual_review", "reasonCodes": list(union)})

    # A reviewed recommendation is provisional.  Only exceptions can be
    # resolved this way; a deterministic clear draft always stays deterministic
    # and a hard semantic stop is never overridden.
    provisional = p.get("provisionalRecommendation")
    rec_id = str(provisional.get("treatmentId") or "") if isinstance(provisional, dict) else ""
    if rec_id and rec_id in active_ids and out["disposition"] in ("needs_visual_review", "needs_metadata_help"):
        rec_assessment = assessments.get(rec_id) or {}
        out.update({
            "disposition": "draft_ready",
            "reasonCodes": _reason_order(set(rec_assessment.get("reasons") or set()) | {"agent_reviewed_provisional"}),
            "recommendedTreatmentId": rec_id,
            "recommendationOrigin": "agent",
        })
    out["reasonCodes"] = _reason_order(out.get("reasonCodes") or [])
    return out


def overview(summary_rows: list[dict]) -> dict:
    """Build exact queue counts and flagged briefs from project summaries.

    Rows must carry their deterministic ``triage`` record.  ``counts`` is the
    pending queue (not accepted, not already chosen); ``allCounts`` includes
    settled cards scored against the same strict quality boundary.
    """
    pending_counts = {key: 0 for key in DISPOSITIONS}
    all_counts = {key: 0 for key in DISPOSITIONS}
    exceptions: list[dict] = []
    drafts_deterministic = 0
    reviewed_recommendations = 0
    chosen_count = 0
    pending_count = 0
    for row in summary_rows:
        tri = row.get("triage") if isinstance(row.get("triage"), dict) else {}
        disposition = tri.get("disposition")
        if disposition not in DISPOSITIONS:
            continue
        all_counts[disposition] += 1
        if tri.get("settled"):
            chosen_count += 1
            continue
        pending_count += 1
        pending_counts[disposition] += 1
        if disposition == "draft_ready":
            if tri.get("recommendationOrigin") == "agent":
                reviewed_recommendations += 1
            else:
                drafts_deterministic += 1
        else:
            exceptions.append(_brief(row, tri))
    return {
        "version": TRIAGE_VERSION,
        "counts": pending_counts,
        "allCounts": all_counts,
        "pendingCount": pending_count,
        "chosenCount": chosen_count,
        "draftsReady": {
            "count": drafts_deterministic + reviewed_recommendations,
            "deterministic": drafts_deterministic,
            "reviewedRecommendations": reviewed_recommendations,
        },
        "exceptions": exceptions,
        "flaggedCount": len(exceptions),
    }
