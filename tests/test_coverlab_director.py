"""Offline tests for Cover Art Director milestone 1.

Covers deterministic triage, provisional-only decisions, Pillow review sheets,
the stdio MCP protocol, loopback HTTP behaviour and the pilot baseline.  No
network catalogue, model, GPU, Yoto account or live Cover Lab data is touched.
"""
from __future__ import annotations

import base64
import copy
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from service import coverlab
from service import coverlab_mcp as mcp
from service import coverlab_triage as triage
from tests.test_coverlab import artwork_bytes

ROUTINE = "Metadata matched automatically; printed title/author/edition have not been OCR-verified."


def source_row(sid="s-1", **kw):
    row = {
        "id": sid, "provider": "apple-books", "providerLabel": "Apple Books",
        "externalId": "a1", "title": "Fantastic Mr. Fox", "authors": ["Roald Dahl"],
        "width": 1200, "height": 1800, "relevance": 99.9, "titleSim": 1.0,
        "authorSim": 1.0, "matchType": "exact", "printQuality": 100.0,
        "relPath": f"sources/{sid}.jpg", "sha256": "a" * 64,
    }
    row.update(kw)
    return row


def treatment_row(tid="t-clear", sid="s-1", **kw):
    row = {
        "id": tid, "kind": "portrait", "kindLabel": "Published portrait",
        "sourceId": sid, "sourceProvider": "apple-books", "sourceProviderLabel": "Apple Books",
        "sourceTitle": "Fantastic Mr. Fox", "sourceWidth": 1200, "sourceHeight": 1800,
        "width": 720, "height": 1141, "relPath": f"treatments/{tid}.jpg", "cropLoss": 0.04,
        "rankScore": 99.0, "printQuality": 100.0, "relevance": 99.9,
        "matchType": "exact", "titleSim": 1.0, "authorSim": 1.0, "upscaled": False,
        "warnings": [ROUTINE], "createdAt": "2026-12-24T00:00:00Z",
        "sha256": "b" * 64, "generator": "coverlab-deterministic", "titleOverlay": False,
    }
    row.update(kw)
    return row


def project_row(treatments=None, sources=None, **kw):
    row = {
        "version": 1, "id": "p-test", "title": "Fantastic Mr. Fox", "author": "Roald Dahl",
        "chosenTreatmentId": "", "treatments": treatments or [], "sources": sources or [],
        "searchLog": [{"provider": "apple-books", "returned": 1}], "lastRun": {"at": "2026-12-24T00:00:00Z"},
        "events": [], "counts": {},
    }
    row.update(kw)
    return row


class TriagePolicyTests(unittest.TestCase):
    def test_clear_trusted_portrait_is_deterministic_draft_not_chosen(self):
        p = project_row([treatment_row()], [source_row()])
        out = triage.triage_project(p)
        self.assertEqual(out["disposition"], "draft_ready")
        self.assertEqual(out["recommendedTreatmentId"], "t-clear")
        self.assertEqual(out["recommendationOrigin"], "deterministic")
        self.assertEqual(out["reasonCodes"], ["clear_real_cover"])
        self.assertFalse(out["settled"])
        self.assertIsNone(out["chosenTreatmentId"])
        self.assertEqual(p["chosenTreatmentId"], "")

    def test_coauthor_containment_and_google_are_clear_but_fuzzy_author_is_not(self):
        coauthor = treatment_row(authorSim=0.95)
        src = source_row(authors=["Roald Dahl & Quentin Blake"], authorSim=0.95)
        out = triage.triage_project(project_row([coauthor], [src]))
        self.assertEqual(out["disposition"], "draft_ready")
        google = treatment_row(tid="t-google", sid="s-g", sourceProvider="google-books",
                               sourceProviderLabel="Google Books")
        gsrc = source_row("s-g", provider="google-books", providerLabel="Google Books",
                          authors=["Roald Dahl"], authorSim=1.0)
        out = triage.triage_project(project_row([google], [gsrc]))
        self.assertEqual(out["disposition"], "draft_ready")
        fuzzy = treatment_row(authorSim=0.80)
        fsrc = source_row(authorSim=0.80, authors=["R. Dhal"])
        out = triage.triage_project(project_row([fuzzy], [fsrc]))
        self.assertEqual(out["disposition"], "needs_metadata_help")
        self.assertIn("author_not_confirmed", out["reasonCodes"])
        self.assertNotIn("title_match_not_exact", out["reasonCodes"])
        self.assertIsNone(out["recommendedTreatmentId"])

    def test_multiple_clean_candidates_pick_the_best_rank_deterministically(self):
        low = treatment_row(tid="t-a", rankScore=98.0)
        high = treatment_row(tid="t-z", sid="s-2", rankScore=100.0)
        zsrc = source_row("s-2")
        p = project_row([low, high], [source_row(), zsrc])
        out = triage.triage_project(p)
        self.assertEqual(out["recommendedTreatmentId"], "t-z")
        self.assertEqual(out["disposition"], "draft_ready")
        out_again = triage.triage_project(copy.deepcopy(p))
        self.assertEqual(out_again, out)

    def test_close_title_and_missing_author_need_metadata_help_not_visual_loop(self):
        close = treatment_row(titleSim=0.96, matchType="close")
        src = source_row(titleSim=0.96, matchType="close")
        out = triage.triage_project(project_row([close], [src]))
        self.assertEqual(out["disposition"], "needs_metadata_help")
        self.assertEqual(out["reasonCodes"], ["title_match_not_exact"])
        self.assertIsNone(out["recommendedTreatmentId"])
        no_author = treatment_row(authorSim=None)
        nasrc = source_row(authors=[], authorSim=None)
        out = triage.triage_project(project_row([no_author], [nasrc]))
        self.assertEqual(out["disposition"], "needs_metadata_help")
        self.assertIn("author_not_confirmed", out["reasonCodes"])
        # A visually risky candidate must not be downgraded to metadata-only.
        risky = treatment_row(kind="trimmed", sourceProvider="open-library", sourceProviderLabel="Open Library")
        osrc = source_row(provider="open-library", providerLabel="Open Library", titleSim=0.96, matchType="close")
        out = triage.triage_project(project_row([risky], [osrc]))
        self.assertEqual(out["disposition"], "needs_visual_review")
        self.assertIn("packaging_trim", out["reasonCodes"])

    def test_visual_risk_reason_codes_fail_closed(self):
        cases = []
        cases.append((
            "open-library",
            treatment_row(sourceProvider="open-library", sourceProviderLabel="Open Library", rankScore=90),
            source_row(provider="open-library", providerLabel="Open Library"),
            "open_library_scan",
        ))
        cases.append(("heavy-crop", treatment_row(cropLoss=0.1166), source_row(), "heavy_crop"))
        cases.append(("low-res", treatment_row(sourceWidth=600, sourceHeight=1000, upscaled=True),
                      source_row(width=600, height=1000), "low_resolution_source"))
        cases.append(("trimmed", treatment_row(kind="trimmed", kindLabel="Trimmed packaging portrait", cropLoss=0.07),
                      source_row(), "packaging_trim"))
        cases.append(("ambient", treatment_row(kind="ambient", kindLabel="Ambient artwork wrap", cropLoss=0.0),
                      source_row(), "ambient_wrap_not_published_portrait"))
        cases.append(("collection", treatment_row(matchType="collection-parent", titleSim=0.93),
                      source_row(matchType="collection-parent", titleSim=0.93), "collection_parent_match"))
        cases.append(("untrusted", treatment_row(sourceProvider="web-research", sourceProviderLabel="Web"),
                      source_row(provider="web-research", titleSim=1.0, authorSim=1.0), "untrusted_provider"))
        cases.append(("unknown-warning", treatment_row(warnings=[ROUTINE, "Unexpected provenance warning."]),
                      source_row(), "candidate_warning"))
        for name, t, src, expected in cases:
            with self.subTest(name=name):
                out = triage.triage_project(project_row([t], [src]))
                self.assertEqual(out["disposition"], "needs_visual_review")
                self.assertIn(expected, out["reasonCodes"])
                self.assertIsNone(out["recommendedTreatmentId"])
                self.assertNotEqual(out["disposition"], "draft_ready")

    def test_generated_original_is_never_a_draft_and_needs_visual_review(self):
        original = treatment_row(
            tid="t-orig", kind="original", kindLabel="Local original illustration",
            sourceId="", sourceProvider="local-model", sourceProviderLabel="local engine",
            sourceWidth=640, sourceHeight=1024, sourceTitle="", cropLoss=0.0095,
            warnings=["Original generated illustration — not a published cover or a faithful scan."],
            fullBleed=True, ambientWrap=False, titleOverlay=True,
        )
        out = triage.triage_project(project_row([original], [], title="Pet Storytime", author="Various"))
        self.assertEqual(out["disposition"], "needs_visual_review")
        self.assertIn("generated_original", out["reasonCodes"])
        self.assertIsNone(out["recommendedTreatmentId"])

    def test_chosen_is_settled_and_baseline_quality_is_separate_from_queue(self):
        clear = project_row([treatment_row()], [source_row()], chosenTreatmentId="t-clear")
        clear_tri = triage.triage_project(clear)
        self.assertTrue(clear_tri["settled"])
        self.assertEqual(clear_tri["disposition"], "draft_ready")
        self.assertIsNone(clear_tri["recommendedTreatmentId"])
        self.assertIsNone(clear_tri["recommendationOrigin"])
        self.assertIn("already_chosen", clear_tri["reasonCodes"])

        original = treatment_row(tid="t-orig", kind="original", sourceId="", sourceProvider="local-model",
                                 warnings=["Original generated illustration — not a published cover."])
        orig_project = project_row([original], [], id="p-orig", title="Pet Storytime", author="Various",
                                   chosenTreatmentId="t-orig")
        orig_tri = triage.triage_project(orig_project)
        self.assertTrue(orig_tri["settled"])
        self.assertEqual(orig_tri["disposition"], "needs_visual_review")
        self.assertIn("generated_original", orig_tri["reasonCodes"])
        self.assertIn("already_chosen", orig_tri["reasonCodes"])
        self.assertIsNone(orig_tri["recommendedTreatmentId"])

        summary = [
            {"id": "p1", "title": "Fox", "author": "Dahl", "state": "chosen", "triage": clear_tri},
            {"id": "p2", "title": "Pet", "author": "Various", "state": "chosen", "triage": orig_tri},
        ]
        ov = triage.overview(summary)
        self.assertEqual(ov["counts"]["draft_ready"], 0)
        self.assertEqual(ov["counts"]["needs_visual_review"], 0)
        self.assertEqual(ov["chosenCount"], 2)
        self.assertEqual(ov["draftsReady"]["count"], 0)
        self.assertEqual(ov["exceptions"], [])
        self.assertEqual(ov["allCounts"]["draft_ready"], 1)
        self.assertEqual(ov["allCounts"]["needs_visual_review"], 1)

    def test_no_active_semantics_stop_or_original_only_when_clear(self):
        fresh = project_row([], [], title="The BFG", author="Roald Dahl", searchLog=[], lastRun=None)
        fresh.pop("searchLog"); fresh.pop("lastRun")
        self.assertEqual(triage.triage_project(fresh)["reasonCodes"], ["preparation_not_run"])
        built = project_row([], [source_row()])
        self.assertEqual(triage.triage_project(built)["reasonCodes"], ["treatments_not_built"])

        album = project_row([], [], title="Bluey — The Album", author="Bluey")
        out = triage.triage_project(album)
        self.assertEqual(out["disposition"], "blocked_ambiguous")
        self.assertIn("album_or_audio_ambiguity", out["reasonCodes"])
        brand = project_row([], [], title="Winnie the Pooh", author="Disney Book Group")
        out = triage.triage_project(brand)
        self.assertEqual(out["disposition"], "blocked_ambiguous")
        self.assertIn("brand_or_media_ambiguity", out["reasonCodes"])
        generic = project_row([], [], title="Bobs and Tweets", author="Pepper Springfield")
        out = triage.triage_project(generic)
        self.assertEqual(out["disposition"], "blocked_ambiguous")
        self.assertIn("creative_direction_unclear", out["reasonCodes"])
        for title, author in (("Pet Storytime", "Various"), ("Classic Fairy Tale Picture Books", "Various")):
            out = triage.triage_project(project_row([], [], title=title, author=author))
            self.assertEqual(out["disposition"], "needs_original")
            self.assertIn("original_theme_clear", out["reasonCodes"])
            self.assertIn("no_published_cover_found", out["reasonCodes"])
            self.assertIsNone(out["recommendedTreatmentId"])
        rejected = treatment_row(tid="t-old", sourceProvider="open-library", rejected=True,
                                 reviewNote="Library barcode and sticker on the scan.")
        out = triage.triage_project(project_row([rejected], [source_row()]))
        self.assertEqual(out["disposition"], "blocked_ambiguous")
        self.assertIn("candidates_rejected", out["reasonCodes"])
        self.assertNotIn("generated_original", out["reasonCodes"])

    def test_provisional_recommendation_is_separate_honoured_and_reversible(self):
        ol = treatment_row(tid="t-ol", sourceProvider="open-library", sourceProviderLabel="Open Library")
        src = source_row(provider="open-library", providerLabel="Open Library")
        p = project_row([ol], [src])
        base = triage.triage_project(p)
        self.assertEqual(base["disposition"], "needs_visual_review")
        p["provisionalRecommendation"] = {"treatmentId": "t-ol", "actor": "mcp-agent", "reason": "Best readable edition."}
        out = triage.triage_project(p)
        self.assertEqual(out["disposition"], "draft_ready")
        self.assertEqual(out["recommendationOrigin"], "agent")
        self.assertEqual(out["recommendedTreatmentId"], "t-ol")
        self.assertIn("agent_reviewed_provisional", out["reasonCodes"])
        self.assertIn("open_library_scan", out["reasonCodes"])
        self.assertIsNone(out["chosenTreatmentId"])
        ov = triage.overview([{"id": "p", "title": "Fox", "author": "Dahl", "state": "ready", "triage": out}])
        self.assertEqual(ov["counts"]["draft_ready"], 1)
        self.assertEqual(ov["draftsReady"], {"count": 1, "deterministic": 0, "reviewedRecommendations": 1})
        self.assertEqual(ov["exceptions"], [])
        # A stale recommendation cannot resurrect a rejected/missing candidate.
        p["treatments"][0]["rejected"] = True
        out = triage.triage_project(p)
        self.assertNotEqual(out["disposition"], "draft_ready")
        self.assertIsNone(out["recommendedTreatmentId"])

    def test_pilot_baseline_fixture(self):
        fixture = json.loads((ROOT / "tests" / "fixtures" / "coverlab_pilot_triage.json").read_text(encoding="utf-8"))
        projects = fixture["projects"]
        self.assertEqual(len(projects), 18)
        by_id = {}
        summaries = []
        for raw in projects:
            tri = triage.triage_project(raw)
            by_id[raw["id"]] = tri
            summaries.append({"id": raw["id"], "title": raw["title"], "author": raw["author"],
                              "state": raw["state"], "triage": tri})
        ov = triage.overview(summaries)
        self.assertEqual(ov["chosenCount"], 14)
        self.assertEqual(ov["pendingCount"], 4)
        self.assertEqual(ov["draftsReady"]["count"], 0)
        self.assertEqual(ov["allCounts"], {
            "draft_ready": 8, "needs_visual_review": 6, "needs_metadata_help": 0,
            "needs_original": 0, "blocked_ambiguous": 4,
        })
        self.assertEqual(ov["counts"], {
            "draft_ready": 0, "needs_visual_review": 0, "needs_metadata_help": 0,
            "needs_original": 0, "blocked_ambiguous": 4,
        })
        self.assertEqual({e["id"] for e in ov["exceptions"]},
                         {"pilot-uytjz", "pilot-cjt8a", "pilot-9hjlr", "pilot-4zpvf"})
        self.assertTrue(all(e["disposition"] == "blocked_ambiguous" for e in ov["exceptions"]))
        # The illustrative "ten clean" count is not what the strict stored
        # warnings support: one chosen trim, one heavy crop, one collection
        # parent and three originals need attention outside the clear bucket.
        self.assertEqual(by_id["pilot-165ry"]["disposition"], "needs_visual_review")
        self.assertIn("packaging_trim", by_id["pilot-165ry"]["reasonCodes"])
        self.assertIn("heavy_crop", by_id["pilot-9bmua"]["reasonCodes"])
        self.assertIn("collection_parent_match", by_id["pilot-7hosa"]["reasonCodes"])
        for pid in ("pilot-g37gi", "pilot-biqca", "pilot-53ier"):
            self.assertIn("generated_original", by_id[pid]["reasonCodes"])
        for pid in ("pilot-g66hy", "pilot-g2qpq", "pilot-b3zaj", "pilot-8himx",
                    "pilot-iooy1", "pilot-awoy4", "pilot-clean-a", "pilot-clean-b"):
            self.assertEqual(by_id[pid]["disposition"], "draft_ready")
            self.assertTrue(by_id[pid]["settled"])
            self.assertIsNone(by_id[pid]["recommendedTreatmentId"])


class ProvisionalDecisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="coverlab-director-decide-")
        self.old = os.environ.get("COVERLAB_DATA")
        os.environ["COVERLAB_DATA"] = self.temp

    def tearDown(self):
        if self.old is None:
            os.environ.pop("COVERLAB_DATA", None)
        else:
            os.environ["COVERLAB_DATA"] = self.old
        shutil.rmtree(self.temp, ignore_errors=True)

    def write(self, p):
        folder = Path(self.temp, "projects", p["id"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "project.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")

    def flagged(self, **kw):
        t = treatment_row(tid="t-ol", sourceProvider="open-library", sourceProviderLabel="Open Library",
                          warnings=[ROUTINE, "Open Library scan (1200 × 1800 px): work-level metadata can point to another edition."])
        src = source_row(provider="open-library", providerLabel="Open Library")
        p = project_row([t], [src], id="p-flag", **kw)
        self.write(p)
        return p, t

    def test_recommend_is_only_provisional_idempotent_and_cannot_set_chosen(self):
        p, t = self.flagged()
        self.assertNotIn("chosenAt", p)
        out = coverlab.provisional_decide("p-flag", "recommend", "t-ol", "Best available scan for this unusual edition.")
        self.assertTrue(out["ok"])
        self.assertTrue(out["changed"])
        self.assertEqual(out["disposition"], "draft_ready")
        self.assertEqual(out["recommendationOrigin"], "agent")
        self.assertEqual(out["recommendedTreatmentId"], "t-ol")
        self.assertIsNone(out["chosenTreatmentId"])
        self.assertEqual(out["counts"], {"active": 1, "rejected": 0})
        raw = coverlab._load("p-flag")
        self.assertEqual(raw["chosenTreatmentId"], "")
        self.assertNotIn("chosenAt", raw)
        self.assertEqual(raw["provisionalRecommendation"]["treatmentId"], "t-ol")
        self.assertEqual(raw["provisionalRecommendation"]["actor"], "mcp-agent")
        self.assertEqual([e["kind"] for e in raw["events"]], ["agent-recommended"])
        again = coverlab.provisional_decide("p-flag", "recommend", "t-ol", "Best available scan for this unusual edition.")
        self.assertFalse(again["changed"])
        self.assertEqual(again["disposition"], "draft_ready")
        self.assertEqual(again["recommendationOrigin"], "agent")
        raw_again = coverlab._load("p-flag")
        self.assertEqual(len(raw_again["events"]), 1)
        self.assertEqual(raw_again["chosenTreatmentId"], "")
        self.assertNotIn("chosen", {k for k in raw_again["treatments"][0] if raw_again["treatments"][0].get(k) is True})

    def test_recommend_can_replace_previous_provisional_choice_only(self):
        t2 = treatment_row(tid="t-trim", kind="trimmed", kindLabel="Trimmed packaging portrait",
                           sourceProvider="open-library", sourceProviderLabel="Open Library", rankScore=80)
        t1 = treatment_row(tid="t-ol", sourceProvider="open-library", sourceProviderLabel="Open Library", rankScore=90)
        src = source_row(provider="open-library", providerLabel="Open Library")
        self.write(project_row([t1, t2], [src], id="p-two"))
        first = coverlab.provisional_decide("p-two", "recommend", "t-ol", "The untrimmed scan is the closer edition.")
        self.assertEqual(first["recommendedTreatmentId"], "t-ol")
        second = coverlab.provisional_decide("p-two", "recommend", "t-trim", "After a closer proof, the trimmed art is cleaner.")
        self.assertTrue(second["changed"])
        self.assertEqual(second["recommendedTreatmentId"], "t-trim")
        raw = coverlab._load("p-two")
        self.assertEqual(raw["provisionalRecommendation"]["treatmentId"], "t-trim")
        self.assertEqual(raw["provisionalRecommendation"]["previousTreatmentId"], "t-ol")
        self.assertEqual(raw["chosenTreatmentId"], "")

    def test_reject_requires_reason_then_restore_is_reversible_and_idempotent(self):
        self.flagged()
        coverlab.provisional_decide("p-flag", "recommend", "t-ol", "Only readable edition available.")
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.provisional_decide("p-flag", "reject", "t-ol", "")
        self.assertEqual(bad.exception.status, 400)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.provisional_decide("p-flag", "reject", "t-ol", "x")
        self.assertEqual(bad.exception.status, 400)
        reason = "Sticker covers the printed title; the scan is not a usable cover."
        rejected = coverlab.provisional_decide("p-flag", "reject", "t-ol", reason)
        self.assertTrue(rejected["changed"])
        self.assertEqual(rejected["disposition"], "blocked_ambiguous")
        self.assertIsNone(rejected["recommendedTreatmentId"])
        self.assertIsNone(rejected["chosenTreatmentId"])
        raw = coverlab._load("p-flag")
        self.assertNotIn("provisionalRecommendation", raw)
        self.assertNotIn("chosenAt", raw)
        self.assertTrue(raw["treatments"][0]["rejected"])
        self.assertEqual(raw["treatments"][0]["reviewNote"], reason)
        self.assertEqual(raw["treatments"][0]["reviewedBy"], "mcp-agent")
        self.assertEqual(raw["events"][-1]["kind"], "agent-rejected")
        # Repeating the same review action is successful but makes no new event.
        repeat = coverlab.provisional_decide("p-flag", "reject", "t-ol", reason)
        self.assertFalse(repeat["changed"])
        self.assertEqual(len(coverlab._load("p-flag")["events"]), 2)
        restored = coverlab.provisional_decide("p-flag", "restore", "t-ol", "New proof shows the title is unobstructed.")
        self.assertTrue(restored["changed"])
        self.assertEqual(restored["disposition"], "needs_visual_review")
        self.assertEqual(restored["counts"], {"active": 1, "rejected": 0})
        raw = coverlab._load("p-flag")
        self.assertFalse(raw["treatments"][0].get("rejected"))
        self.assertNotIn("reviewNote", raw["treatments"][0])
        self.assertEqual(raw["events"][-1]["kind"], "agent-restored")
        self.assertIn("Sticker covers", raw["events"][-1]["previousNote"])
        self.assertEqual(raw["chosenTreatmentId"], "")
        again = coverlab.provisional_decide("p-flag", "restore", "t-ol")
        self.assertFalse(again["changed"])
        self.assertEqual(len(coverlab._load("p-flag")["events"]), 3)

    def test_stale_treatment_and_invalid_actions_are_refused(self):
        p, _ = self.flagged()
        before = copy.deepcopy(p)
        with self.assertRaises(coverlab.CoverLabError) as stale:
            coverlab.provisional_decide("p-flag", "recommend", "t-missing", "Should not be recorded.")
        self.assertEqual(stale.exception.status, 404)
        for action in ("accept", "chosen", "choose", "approve", "export", "publish"):
            with self.assertRaises(coverlab.CoverLabError) as bad:
                coverlab.provisional_decide("p-flag", action, "t-ol", "Not allowed.")
            self.assertEqual(bad.exception.status, 400)
        too_long = "x" * (coverlab.AGENT_REASON_MAX + 1)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.provisional_decide("p-flag", "recommend", "t-ol", too_long)
        self.assertEqual(bad.exception.status, 400)
        raw = coverlab._load("p-flag")
        self.assertEqual(raw["treatments"], before["treatments"])
        self.assertEqual(raw["chosenTreatmentId"], "")
        self.assertNotIn("provisionalRecommendation", raw)
        self.assertEqual(raw["events"], [])

    def test_clear_deterministic_draft_and_chosen_masters_are_locked_from_agents(self):
        clear = project_row([treatment_row()], [source_row()], id="p-clear")
        self.write(clear)
        for action in ("recommend", "reject", "restore"):
            with self.assertRaises(coverlab.CoverLabError) as bad:
                coverlab.provisional_decide("p-clear", action, "t-clear", "Agent should leave clear drafts alone.")
            self.assertEqual(bad.exception.status, 409)
        raw = coverlab._load("p-clear")
        self.assertEqual(raw["chosenTreatmentId"], "")
        self.assertNotIn("provisionalRecommendation", raw)
        self.assertEqual(raw["events"], [])

        chosen = project_row([treatment_row()], [source_row()], id="p-chosen", chosenTreatmentId="t-clear")
        self.write(chosen)
        for action in ("recommend", "reject", "restore"):
            with self.assertRaises(coverlab.CoverLabError) as bad:
                coverlab.provisional_decide("p-chosen", action, "t-clear", "Must not touch a chosen master.")
            self.assertEqual(bad.exception.status, 409)
        raw = coverlab._load("p-chosen")
        self.assertEqual(raw["chosenTreatmentId"], "t-clear")
        self.assertEqual(raw["events"], [])
        self.assertNotIn("provisionalRecommendation", raw)

        chosen_original = treatment_row(tid="t-orig", kind="original", sourceId="", sourceProvider="local-model")
        chosen_orig = project_row([chosen_original], [], id="p-chosen-orig", title="Pet Storytime",
                                  author="Various", chosenTreatmentId="t-orig")
        self.write(chosen_orig)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.provisional_decide("p-chosen-orig", "reject", "t-orig", "Generated art needs explicit user approval.")
        self.assertEqual(bad.exception.status, 409)
        self.assertEqual(coverlab._load("p-chosen-orig")["chosenTreatmentId"], "t-orig")

    def test_blocked_user_card_can_only_restore_an_agent_recorded_rejection(self):
        user_rejected = treatment_row(tid="t-old", sourceProvider="open-library", rejected=True,
                                      reviewNote="User rejected this scan for a visible watermark.")
        album = project_row([user_rejected], [source_row()], id="p-blocked", title="Bluey — The Album", author="Bluey")
        self.write(album)
        self.assertEqual(triage.triage_project(album)["disposition"], "blocked_ambiguous")
        for action in ("recommend", "reject", "restore"):
            with self.assertRaises(coverlab.CoverLabError) as bad:
                coverlab.provisional_decide("p-blocked", action, "t-old", "Should remain for the user.")
            self.assertEqual(bad.exception.status, 409)
        self.assertTrue(coverlab._load("p-blocked")["treatments"][0]["rejected"])

    def test_director_dispatch_route_is_only_provisional(self):
        self.flagged()
        res = coverlab.dispatch("POST", "/api/coverlab/projects/p-flag/director/decide",
                                body={"action": "recommend", "treatmentId": "t-ol", "reason": "Only usable scan."})
        self.assertTrue(res["changed"])
        self.assertIsNone(res["chosenTreatmentId"])
        self.assertEqual(coverlab._load("p-flag")["chosenTreatmentId"], "")
        # The existing UI-only choose endpoint still exists as a separate route,
        # while the director route has no accept action and ignores unknown keys.
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.dispatch("POST", "/api/coverlab/projects/p-flag/director/decide",
                              body={"action": "choose", "treatmentId": "t-ol", "chosen": True})
        self.assertEqual(bad.exception.status, 400)
        self.assertEqual(coverlab._load("p-flag")["chosenTreatmentId"], "")
        overview = coverlab.overview()
        self.assertEqual(overview["triage"]["version"], triage.TRIAGE_VERSION)
        tri = overview["projects"][0]["triage"]
        self.assertEqual(tri["disposition"], "draft_ready")
        self.assertEqual(tri["recommendationOrigin"], "agent")


def make_review_image(path: Path, color, label: str, size=(720, 1141)):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(im)
    w, h = im.size
    draw.ellipse((w * .18, h * .18, w * .82, h * .62), fill=(238, 195, 112))
    draw.rectangle((w * .12, h * .60, w * .88, h * .88), fill=(35, 54, 74))
    draw.text((w * .18, h * .08), label, fill=(255, 250, 240), font_size=max(18, w // 18))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    path.write_bytes(buf.getvalue())


class ReviewSheetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="coverlab-director-sheet-")
        self.old = os.environ.get("COVERLAB_DATA")
        os.environ["COVERLAB_DATA"] = self.temp
        pid = "p-review"
        folder = Path(self.temp, "projects", pid)
        make_review_image(folder / "treatments" / "t-ol.jpg", (60, 100, 150), "EDITION ONE")
        make_review_image(folder / "treatments" / "t-crop.jpg", (140, 76, 70), "EDITION TWO")
        make_review_image(folder / "treatments" / "t-rej.jpg", (60, 120, 90), "REJECTED")
        t1 = treatment_row(
            tid="t-ol", sourceProvider="open-library", sourceProviderLabel="Open Library", rankScore=90,
            warnings=[ROUTINE, "Open Library scan (1200 × 1800 px): work-level metadata can point to another edition, volume or translated scan."],
        )
        t2 = treatment_row(tid="t-crop", sid="s-2", sourceProvider="google-books", sourceProviderLabel="Google Books",
                           kindLabel="Centre-cropped portrait", rankScore=80, cropLoss=0.2,
                           warnings=["Heavy centre crop: fitting the 1200 × 1800 source discards about 20% of one dimension.", ROUTINE])
        t3 = treatment_row(tid="t-rej", kind="original", sourceId="", sourceProvider="local-model",
                           sourceProviderLabel="local engine", rejected=True, reviewNote="Rejected earlier.")
        src2 = source_row("s-2", provider="google-books", providerLabel="Google Books")
        t1["relPath"] = "treatments/t-ol.jpg"; t2["relPath"] = "treatments/t-crop.jpg"; t3["relPath"] = "treatments/t-rej.jpg"
        self.project = project_row([t1, t2, t3], [source_row(provider="open-library", providerLabel="Open Library"), src2], id=pid)
        self.project["treatments"] = self.project["treatments"]
        (folder / "project.json").write_text(json.dumps(self.project, ensure_ascii=False, indent=1), encoding="utf-8")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("COVERLAB_DATA", None)
        else:
            os.environ["COVERLAB_DATA"] = self.old
        shutil.rmtree(self.temp, ignore_errors=True)

    def write_project(self, p):
        folder = Path(self.temp, "projects", p["id"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "project.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")

    def test_contact_sheet_uses_only_active_finalists_and_caches_by_ids(self):
        out = coverlab.review_sheet("p-review")
        self.assertEqual(out["mode"], "contact")
        path = Path(out["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.suffix.lower(), ".jpg")
        self.assertTrue(str(path.resolve()).startswith(str(Path(self.temp, "review-cache").resolve())))
        self.assertFalse(out["cached"])
        with Image.open(path) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.size, (out["width"], out["height"]))
            self.assertGreater(im.width, 600)
            self.assertGreater(im.height, 600)
        self.assertEqual([x["number"] for x in out["legend"]], [1, 2])
        self.assertEqual([x["treatmentId"] for x in out["legend"]], ["t-ol", "t-crop"])
        self.assertNotIn("t-rej", [x["treatmentId"] for x in out["legend"]])
        self.assertTrue(all(x["warningCount"] >= 1 for x in out["legend"]))
        self.assertIn("Open Library", out["legend"][0]["label"])
        self.assertIn("Open Library scan", out["legend"][0]["shortWarning"])
        self.assertNotIn("relPath", out["legend"][0])
        self.assertNotIn("sha256", out["legend"][0])
        again = coverlab.review_sheet("p-review")
        self.assertTrue(again["cached"])
        self.assertEqual(again["path"], out["path"])
        self.assertEqual(again["legend"], out["legend"])
        self.assertEqual(coverlab._load("p-review")["events"], [])

    def test_proof_is_exact_master_bytes_and_cached(self):
        contact = coverlab.review_sheet("p-review")
        first = contact["legend"][0]["treatmentId"]
        proof = coverlab.review_sheet("p-review", mode="proof", treatment_id=first)
        self.assertEqual(proof["mode"], "proof")
        self.assertEqual(proof["treatmentId"], first)
        self.assertEqual((proof["width"], proof["height"]), (720, 1141))
        master = Path(self.temp, "projects", "p-review", "treatments", first + ".jpg")
        self.assertEqual(Path(proof["path"]).read_bytes(), master.read_bytes())
        self.assertFalse(proof["cached"])
        self.assertEqual(len(proof["legend"]), 1)
        self.assertNotIn("number", proof["legend"][0])
        self.assertEqual(proof["legend"][0]["treatmentId"], first)
        again = coverlab.review_sheet("p-review", mode="proof", treatment_id=first)
        self.assertTrue(again["cached"])
        self.assertEqual(again["path"], proof["path"])

    def test_rejected_missing_and_bad_modes_are_refused_without_mutating(self):
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-review", mode="proof")
        self.assertEqual(bad.exception.status, 400)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-review", mode="proof", treatment_id="t-rej")
        self.assertEqual(bad.exception.status, 404)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-review", mode="proof", treatment_id="t-nope")
        self.assertEqual(bad.exception.status, 404)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-review", mode="huge")
        self.assertEqual(bad.exception.status, 400)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-review", treatment_id="t-ol")
        self.assertEqual(bad.exception.status, 400)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("does-not-exist")
        self.assertEqual(bad.exception.status, 404)
        raw = coverlab._load("p-review")
        self.assertEqual(raw["chosenTreatmentId"], "")
        self.assertEqual(raw["events"], [])

    def test_clear_drafts_chosen_cards_and_empty_exceptions_get_no_sheet(self):
        clear_t = treatment_row()
        clear = project_row([clear_t], [source_row()], id="p-clear")
        self.write_project(clear)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-clear")
        self.assertEqual(bad.exception.status, 409)
        chosen = project_row([clear_t], [source_row()], id="p-chosen", chosenTreatmentId="t-clear")
        self.write_project(chosen)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-chosen")
        self.assertEqual(bad.exception.status, 409)
        no_art = project_row([], [], id="p-empty", title="Bobs and Tweets", author="Pepper Springfield")
        self.write_project(no_art)
        with self.assertRaises(coverlab.CoverLabError) as bad:
            coverlab.review_sheet("p-empty")
        self.assertEqual(bad.exception.status, 409)
        self.assertIn("no active finalist", str(bad.exception).lower())

    def test_active_set_change_invalidates_cached_contact_sheet(self):
        first = coverlab.review_sheet("p-review")
        rejected = coverlab.provisional_decide("p-review", "reject", "t-crop", "Cropping removes the final letter of the title.")
        self.assertTrue(rejected["changed"])
        self.assertEqual(rejected["disposition"], "needs_visual_review")
        second = coverlab.review_sheet("p-review")
        self.assertFalse(second["cached"])
        self.assertNotEqual(second["path"], first["path"])
        self.assertEqual([x["treatmentId"] for x in second["legend"]], ["t-ol"])
        restored = coverlab.provisional_decide("p-review", "restore", "t-crop")
        self.assertTrue(restored["changed"])
        third = coverlab.review_sheet("p-review")
        self.assertEqual(third["path"], first["path"])
        self.assertTrue(third["cached"])


# ---------------------------------------------------------------------------
# Fake loopback MYM API and MCP adapter tests
# ---------------------------------------------------------------------------


class FakeApi:
    def __init__(self):
        self.overview = {"ok": True}
        self.projects: dict[str, dict] = {}
        self.review_sheet = (404, {"error": "No fake review sheet configured."})
        self.decide = (200, {"ok": True, "changed": True, "disposition": "draft_ready",
                             "reasonCodes": ["clear_real_cover"], "projectId": "p-flag",
                             "action": "recommend", "recommendedTreatmentId": "t-1",
                             "recommendationOrigin": "agent", "chosenTreatmentId": None,
                             "counts": {"active": 1, "rejected": 0}, "queueCounts": {}})
        self.calls: list[dict] = []
        self.delays: dict[str, float] = {}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _handle(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else None
                except Exception:
                    body = None
                call = {"method": self.command, "path": parsed.path,
                        "query": parse_qs(parsed.query), "body": body}
                owner.calls.append(call)
                path = parsed.path
                delay = owner.delays.get(path) or owner.delays.get("*") or 0
                if delay:
                    time.sleep(delay)
                status, payload = owner.route(call)
                try:
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            do_GET = _handle
            do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def route(self, call):
        path = call["path"]
        if call["method"] == "GET" and path == "/api/coverlab":
            return 200, self.overview
        if call["method"] == "GET" and path.startswith("/api/coverlab/projects/"):
            rest = path[len("/api/coverlab/projects/"):]
            if rest.endswith("/director/review-sheet"):
                return self.review_sheet
            pid = rest
            if pid in self.projects:
                return 200, {"ok": True, "project": self.projects[pid]}
            return 404, {"error": "That Cover Art Lab project does not exist."}
        if call["method"] == "POST" and path.startswith("/api/coverlab/projects/") and path.endswith("/director/decide"):
            return self.decide
        return 404, {"error": "Not found"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def triage_overview_payload(exceptions=None, counts=None, drafts=None, all_counts=None):
    counts = counts or {"draft_ready": 0, "needs_visual_review": 6, "needs_metadata_help": 1,
                        "needs_original": 0, "blocked_ambiguous": 2}
    return {
        "ok": True,
        "triage": {
            "version": triage.TRIAGE_VERSION,
            "counts": counts,
            "allCounts": all_counts or counts,
            "chosenCount": 3,
            "pendingCount": sum(counts.values()),
            "draftsReady": drafts or {"count": counts.get("draft_ready", 0), "deterministic": counts.get("draft_ready", 0),
                                      "reviewedRecommendations": 0},
            "exceptions": exceptions or [],
            "flaggedCount": len(exceptions or []),
        },
    }


def fake_project(pid="p-flag", **kw):
    t = treatment_row(tid="t-1", sourceId="s-1", rankScore=90)
    t["warnings"] = [ROUTINE, "Open Library scan (1200 × 1800 px): wrong-edition risk."]
    t["reviewNote"] = ""
    t["selectionNote"] = ""
    t["rejected"] = False
    rejected = treatment_row(tid="t-2", sid="s-2", rankScore=70)
    rejected.update({"rejected": True, "reviewNote": "Wrong volume: cover reads Dory Dory Black Sheep."})
    s1 = source_row()
    s2 = source_row("s-2")
    s1.update({"sha256": "SECRET_SOURCE_HASH_S1", "infoUrl": "https://example.test/s1",
               "sourceImageUrl": "https://is1-ssl.mzstatic.com/SECRET_RAW_ASSET_URL.jpg", "relPath": "sources/SECRET_RELPATH.jpg"})
    tri = {
        "version": triage.TRIAGE_VERSION, "disposition": "needs_visual_review",
        "reasonCodes": ["open_library_scan", "collection_parent_match"],
        "recommendedTreatmentId": None, "recommendationOrigin": None,
        "settled": False, "chosenTreatmentId": None, "activeCount": 1, "rejectedCount": 1,
    }
    p = {
        "id": pid, "title": "Fantastic Mr. Fox", "author": "Roald Dahl", "state": "ready",
        "version": 1, "chosenTreatmentId": "", "chosen": None,
        "treatments": [t, rejected], "sources": [s1, s2], "triage": tri,
        "events": [{"at": "2026-12-24T00:00:00Z", "kind": "created"}],
        "rawSecret": "TOP_SECRET_SHOULD_NOT_LEAK", "credentials": {"token": "TOP_SECRET_SHOULD_NOT_LEAK"},
    }
    p.update(kw)
    return p


class McpTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.old_url = os.environ.get("MYM_COVERLAB_URL")
        self.old_timeout = os.environ.get("MYM_COVERLAB_TIMEOUT")
        os.environ["MYM_COVERLAB_URL"] = self.api.base
        os.environ.pop("MYM_COVERLAB_TIMEOUT", None)
        self.temp = tempfile.mkdtemp(prefix="coverlab-director-mcp-")

    def tearDown(self):
        if self.old_url is None:
            os.environ.pop("MYM_COVERLAB_URL", None)
        else:
            os.environ["MYM_COVERLAB_URL"] = self.old_url
        if self.old_timeout is None:
            os.environ.pop("MYM_COVERLAB_TIMEOUT", None)
        else:
            os.environ["MYM_COVERLAB_TIMEOUT"] = self.old_timeout
        self.api.close()
        shutil.rmtree(self.temp, ignore_errors=True)

    def rpc(self, name, args):
        return mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": name, "arguments": args}})

    def result_json(self, response):
        result = response["result"]
        data = json.loads(result["content"][0]["text"])
        return result, data

    def test_initialize_ping_tools_and_protocol_errors(self):
        init = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2026-07-28", "capabilities": {},
                                              "clientInfo": {"name": "test", "version": "1"}}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "mym-cover-director")
        self.assertEqual(init["result"]["protocolVersion"], mcp.DEFAULT_PROTOCOL)
        self.assertFalse(init["result"]["capabilities"]["tools"]["listChanged"])
        self.assertIn("never accepts, chooses", init["result"]["instructions"])
        legacy = mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "initialize",
                                     "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(legacy["result"]["protocolVersion"], "2025-03-26")
        ping = mcp.handle_message({"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertEqual(ping["result"], {})
        tools = mcp.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, {"coverlab_overview", "coverlab_get", "coverlab_review_sheet", "coverlab_decide"})
        self.assertTrue(all(t["inputSchema"]["additionalProperties"] is False for t in tools))
        decide = next(t for t in tools if t["name"] == "coverlab_decide")
        self.assertEqual(decide["inputSchema"]["properties"]["action"]["enum"], ["recommend", "reject", "restore"])
        self.assertNotIn("chosen", decide["inputSchema"]["properties"])
        self.assertNotIn("reason", decide["inputSchema"]["required"])
        names = " ".join(t["name"] for t in tools).lower()
        for forbidden in ("accept", "choose", "export", "original", "yoto", "shell", "file", "http", "delete"):
            self.assertNotIn(forbidden, names)
        self.assertIsNone(mcp.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(mcp.handle_message({"jsonrpc": "2.0", "id": 5, "method": "nonsense"})["error"]["code"], -32601)
        self.assertEqual(mcp.handle_message([])["error"]["code"], -32600)
        self.assertEqual(mcp.handle_message({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": "bad"})["error"]["code"], -32602)
        unknown = mcp.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                      "params": {"name": "coverlab_accept", "arguments": {}}})
        self.assertTrue(unknown["result"]["isError"])
        self.assertEqual(json.loads(unknown["result"]["content"][0]["text"])["code"], "unknown_tool")
        self.assertEqual(mcp.handle_message({"jsonrpc": "2.0", "id": 8, "method": "resources/list"})["result"], {"resources": []})

    def test_overview_is_exception_only_compact_and_filters_untrusted_extra_fields(self):
        exceptions = [
            {"id": "p-flag", "title": "Fantastic Mr. Fox", "author": "Roald Dahl", "state": "ready",
             "disposition": "needs_metadata_help", "reasonCodes": ["title_match_not_exact"],
             "secret": "OVERVIEW_SECRET_SHOULD_NOT_LEAK", "warnings": ["hidden"]},
            {"id": "p-clear", "title": "Clear Should Not Enter Queue", "author": "Someone", "state": "ready",
             "disposition": "draft_ready", "reasonCodes": ["clear_real_cover"]},
            {"id": "p-vis", "title": "Café — ünïcode", "author": "A. Author", "state": "ready",
             "disposition": "needs_visual_review", "reasonCodes": ["open_library_scan", "heavy_crop"]},
        ]
        self.api.overview = triage_overview_payload(
            exceptions, counts={"draft_ready": 1, "needs_visual_review": 1, "needs_metadata_help": 1,
                                "needs_original": 0, "blocked_ambiguous": 0},
            drafts={"count": 3, "deterministic": 2, "reviewedRecommendations": 1})
        res, data = self.result_json(self.rpc("coverlab_overview", {"view": "exceptions"}))
        self.assertFalse(res["isError"])
        self.assertTrue(data["ok"])
        self.assertEqual([x["id"] for x in data["exceptions"]], ["p-flag", "p-vis"])
        self.assertEqual(set(data["exceptions"][0]), {"id", "title", "author", "state", "disposition", "reasonCodes"})
        self.assertEqual(data["counts"]["needs_metadata_help"], 1)
        self.assertEqual(data["draftsReady"], 3)
        self.assertEqual(data["flaggedCount"], 2)
        self.assertNotIn("draftsByOrigin", data)
        self.assertNotIn("allCounts", data)
        self.assertNotIn("p-clear", res["content"][0]["text"])
        self.assertNotIn("OVERVIEW_SECRET", res["content"][0]["text"])
        self.assertNotIn("draftsByOrigin", self.result_json(self.rpc("coverlab_overview", {"view": "exceptions"}))[1])
        default = self.result_json(self.rpc("coverlab_overview", {}))[1]
        self.assertEqual(default["view"], "overview")
        self.assertEqual(default["draftsByOrigin"], {"deterministic": 2, "reviewedRecommendations": 1})
        self.assertIn("allCounts", default)
        self.assertEqual(len(self.api.calls), 3)
        self.assertTrue(all(c["method"] == "GET" and c["path"] == "/api/coverlab" for c in self.api.calls))

    def test_overview_paginates_and_never_exceeds_text_budget(self):
        many = [{"id": f"p-{i:03d}", "title": f"Book {i} " + "long title " * 28,
                 "author": "Author Name " * 16, "state": "ready",
                 "disposition": "blocked_ambiguous", "reasonCodes": ["creative_direction_unclear"]}
                for i in range(60)]
        self.api.overview = triage_overview_payload(many, counts={"draft_ready": 0, "needs_visual_review": 0,
                                                                   "needs_metadata_help": 0, "needs_original": 0,
                                                                   "blocked_ambiguous": 60})
        cursor = None
        seen = []
        pages = 0
        while True:
            args = {"view": "exceptions", "limit": 25}
            if cursor is not None:
                args["cursor"] = cursor
            res, data = self.result_json(self.rpc("coverlab_overview", args))
            self.assertFalse(res["isError"], data)
            self.assertLessEqual(len(res["content"][0]["text"].encode("utf-8")), mcp.MAX_TEXT_BYTES)
            pages += 1
            self.assertGreater(pages, 0)
            self.assertGreater(data["returned"], 0)
            seen.extend(x["id"] for x in data["exceptions"])
            cursor = data.get("nextCursor")
            if not cursor:
                self.assertFalse(data["truncated"])
                break
            self.assertTrue(data["truncated"])
            self.assertLess(pages, 100)
        self.assertEqual(len(seen), 60)
        self.assertEqual(len(set(seen)), 60)
        self.assertEqual(set(seen), {f"p-{i:03d}" for i in range(60)})
        self.assertGreater(pages, 1)
        bad = self.rpc("coverlab_overview", {"cursor": "../not-a-cursor"})
        self.assertTrue(bad["result"]["isError"])
        self.assertEqual(json.loads(bad["result"]["content"][0]["text"])["code"], "bad_input")
        too_many = self.rpc("coverlab_overview", {"limit": 26})
        self.assertTrue(too_many["result"]["isError"])
        bool_limit = self.rpc("coverlab_overview", {"limit": True})
        self.assertTrue(bool_limit["result"]["isError"])

    def test_stopped_app_and_timeout_are_actionable_errors(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        os.environ["MYM_COVERLAB_URL"] = f"http://127.0.0.1:{closed_port}"
        res, data = self.result_json(self.rpc("coverlab_overview", {"view": "exceptions"}))
        self.assertTrue(res["isError"])
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "app_unavailable")
        self.assertIn("Start MYM", data["error"])
        self.assertIn(str(closed_port), data["error"])

        os.environ["MYM_COVERLAB_URL"] = self.api.base
        self.api.delays["/api/coverlab"] = 0.45
        os.environ["MYM_COVERLAB_TIMEOUT"] = "0.08"
        res, data = self.result_json(self.rpc("coverlab_overview", {}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "timeout")
        self.assertIn("did not answer", data["error"])

    def test_config_refuses_non_loopback_and_older_server_is_actionable(self):
        os.environ["MYM_COVERLAB_URL"] = "https://example.com"
        res, data = self.result_json(self.rpc("coverlab_overview", {}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "bad_configuration")
        self.assertEqual(self.api.calls, [])
        os.environ["MYM_COVERLAB_URL"] = self.api.base
        self.api.overview = {"ok": True}
        res, data = self.result_json(self.rpc("coverlab_overview", {}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "server_outdated")
        self.assertIn("Restart MYM", data["error"])
        self.api.overview = {"ok": True, "triage": {"version": "future", "exceptions": []}}
        res, data = self.result_json(self.rpc("coverlab_overview", {}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "policy_mismatch")
        self.assertEqual(self.api.calls[0]["path"], "/api/coverlab")

    def test_get_projects_summary_without_hashes_assets_or_secret_fields(self):
        project = fake_project()
        project["provisionalRecommendation"] = {"treatmentId": "t-1", "reason": "No agent rec yet."}
        self.api.projects["p-flag"] = project
        res, data = self.result_json(self.rpc("coverlab_get", {"projectId": "p-flag"}))
        self.assertFalse(res["isError"], data)
        text = res["content"][0]["text"]
        self.assertEqual(data["projectId"], "p-flag")
        self.assertTrue(data["flagged"])
        self.assertTrue(data["agentActionNeeded"])
        self.assertEqual(data["disposition"], "needs_visual_review")
        self.assertIsNone(data["chosen"])
        self.assertIsNone(data["recommendation"])
        self.assertEqual(data["candidateCount"], 2)
        self.assertEqual(len(data["candidates"]), 2)
        active, rejected = data["candidates"]
        self.assertTrue(active["active"]); self.assertFalse(rejected["active"])
        self.assertEqual(active["treatmentId"], "t-1")
        self.assertIn("1200x1800 source -> 720x1141 master", active["resolution"])
        self.assertTrue(any("Open Library scan" in w for w in active["warnings"]))
        self.assertEqual(rejected["reviewNote"], "Wrong volume: cover reads Dory Dory Black Sheep.")
        self.assertIn("reviewNote", rejected)
        self.assertEqual(data["counts"], {"active": 1, "rejected": 1})
        for forbidden in ("TOP_SECRET_SHOULD_NOT_LEAK", "SECRET_SOURCE_HASH_S1", "SECRET_RAW_ASSET_URL",
                          "SECRET_RELPATH", "sha256", "sourceImageUrl", '"sources"', "rawSecret", "relPath"):
            self.assertNotIn(forbidden, text)
        self.assertLessEqual(len(text.encode("utf-8")), mcp.MAX_TEXT_BYTES)
        audit_res, audit = self.result_json(self.rpc("coverlab_get", {"projectId": "p-flag", "detail": "audit"}))
        audit_text = audit_res["content"][0]["text"]
        self.assertIn("SECRET_SOURCE_HASH_S1", audit_text)  # allowed only in explicit audit detail
        self.assertEqual(audit["audit"]["sources"][0]["sha256"], "SECRET_SOURCE_HASH_S1")
        self.assertEqual(audit["audit"]["sources"][0]["sourceImageUrl"],
                         "https://is1-ssl.mzstatic.com/SECRET_RAW_ASSET_URL.jpg")
        self.assertNotIn("TOP_SECRET_SHOULD_NOT_LEAK", audit_text)

    def test_get_recommendation_is_summarised_without_exposing_raw_provenance(self):
        project = fake_project()
        project["triage"].update({"disposition": "draft_ready", "recommendationOrigin": "agent",
                                  "recommendedTreatmentId": "t-1",
                                  "reasonCodes": ["open_library_scan", "agent_reviewed_provisional"]})
        project["provisionalRecommendation"] = {"treatmentId": "t-1", "actor": "mcp-agent",
                                                "reason": "Best readable edition; scan warning retained."}
        self.api.projects["p-flag"] = project
        res, data = self.result_json(self.rpc("coverlab_get", {"projectId": "p-flag"}))
        self.assertFalse(res["isError"], data)
        # A reviewed recommendation has left the exception queue: it is now a
        # draft for the user's approval, not agent work. Its risk flags remain.
        self.assertFalse(data["flagged"])
        self.assertFalse(data["agentActionNeeded"])
        self.assertEqual(data["recommendation"], {"treatmentId": "t-1", "origin": "agent",
                                                  "reason": "Best readable edition; scan warning retained."})
        self.assertTrue(data["candidates"][0]["recommended"])
        self.assertIsNone(data["chosen"])
        self.assertIn("agent_reviewed_provisional", data["reasonCodes"])

    def test_get_paginates_long_candidate_tables_under_budget(self):
        ts = []
        for i in range(9):
            t = treatment_row(tid=f"t-{i}", sid=f"s-{i}", rankScore=100 - i)
            t["warnings"] = [f"Candidate {i} warning {j}: " + "specific visible defect " * 12 for j in range(4)]
            ts.append(t)
        project = fake_project(treatments=ts)
        project["triage"]["activeCount"] = 9
        project["triage"]["rejectedCount"] = 0
        self.api.projects["p-flag"] = project
        cursor = None
        seen = []
        loops = 0
        while True:
            args = {"projectId": "p-flag"}
            if cursor is not None:
                args["cursor"] = cursor
            res, data = self.result_json(self.rpc("coverlab_get", args))
            self.assertFalse(res["isError"], data)
            self.assertLessEqual(len(res["content"][0]["text"].encode("utf-8")), mcp.MAX_TEXT_BYTES)
            loops += 1
            self.assertGreater(data["returned"], 0)
            for row in data["candidates"]:
                self.assertEqual(len(row["warnings"]), 4)
                seen.append(row["treatmentId"])
            cursor = data.get("nextCursor")
            if not cursor:
                self.assertFalse(data["truncated"])
                break
            self.assertLess(loops, 30)
        self.assertEqual(set(seen), {f"t-{i}" for i in range(9)})
        self.assertEqual(len(seen), 9)
        self.assertGreater(loops, 1)
        self.assertEqual(data["candidateCount"], 9)

    def test_get_unknown_project_and_bad_ids_are_errors(self):
        res, data = self.result_json(self.rpc("coverlab_get", {"projectId": "missing"}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "not_found")
        self.assertIn("does not exist", data["error"])
        before = len(self.api.calls)
        for pid in ("../secret", "a/b", "", "a" * 121):
            res, data = self.result_json(self.rpc("coverlab_get", {"projectId": pid}))
            self.assertTrue(res["isError"])
        self.assertEqual(len(self.api.calls), before)

    def prepare_sheet_payload(self, mode="contact"):
        sheet_file = Path(self.temp) / f"sheet-{mode}.jpg"
        make_review_image(sheet_file, (50, 90, 140), "REVIEW")
        return {"ok": True, "projectId": "p-flag", "mode": mode, "path": str(sheet_file),
                "mime": "image/jpeg", "width": 720, "height": 1141,
                "bytes": sheet_file.stat().st_size, "cached": False,
                "legend": [{"number": 1, "treatmentId": "t-1", "label": "Open Library scan · Open Library",
                            "warningCount": 2, "shortWarning": "Open Library scan (wrong-edition risk).",
                            "secret": "LEGEND_SECRET_SHOULD_NOT_LEAK"}],
                "version": "coverlab-review-v1", "extra": "SHEET_SECRET_SHOULD_NOT_LEAK"}

    def test_review_sheet_returns_image_block_not_base64_in_text(self):
        payload = self.prepare_sheet_payload()
        self.api.review_sheet = (200, payload)
        response = self.rpc("coverlab_review_sheet", {"projectId": "p-flag"})
        result = response["result"]
        self.assertFalse(result["isError"])
        self.assertEqual([c["type"] for c in result["content"]], ["text", "image"])
        text = result["content"][0]["text"]
        data = json.loads(text)
        self.assertEqual(data["mode"], "contact")
        self.assertEqual(Path(data["path"]).name, "sheet-contact.jpg")
        self.assertIn("legend", data)
        self.assertEqual(data["legend"][0]["treatmentId"], "t-1")
        self.assertEqual(data["legend"][0]["number"], 1)
        self.assertNotIn("LEGEND_SECRET", text)
        self.assertNotIn("SHEET_SECRET", text)
        image_block = result["content"][1]
        self.assertEqual(image_block["mimeType"], "image/jpeg")
        raw = base64.b64decode(image_block["data"])
        self.assertEqual(raw, Path(payload["path"]).read_bytes())
        self.assertNotIn(image_block["data"][:40], text)
        self.assertNotIn("base64", text.lower())
        call = self.api.calls[-1]
        self.assertEqual(call["method"], "GET")
        self.assertEqual(call["path"], "/api/coverlab/projects/p-flag/director/review-sheet")
        self.assertEqual(call["query"], {"mode": ["contact"]})

    def test_review_sheet_proof_validation_and_error_mapping(self):
        payload = self.prepare_sheet_payload("proof")
        payload["legend"] = [{"treatmentId": "t-1", "label": "Open Library scan · Open Library",
                              "warningCount": 1, "shortWarning": "Open Library scan."}]
        self.api.review_sheet = (200, payload)
        response = self.rpc("coverlab_review_sheet", {"projectId": "p-flag", "mode": "proof", "treatmentId": "t-1"})
        result = response["result"]
        self.assertFalse(result["isError"])
        data = json.loads(result["content"][0]["text"])
        self.assertEqual(data["mode"], "proof")
        self.assertEqual(data["treatmentId"], "t-1")
        self.assertEqual(self.api.calls[-1]["query"], {"mode": ["proof"], "treatmentId": ["t-1"]})
        before = len(self.api.calls)
        for args in ({"projectId": "p-flag", "mode": "proof"},
                     {"projectId": "p-flag", "treatmentId": "t-1"},
                     {"projectId": "p-flag", "mode": "contact", "extra": True}):
            res = self.rpc("coverlab_review_sheet", args)["result"]
            self.assertTrue(res["isError"])
        self.assertEqual(len(self.api.calls), before)
        self.api.review_sheet = (409, {"error": "Review sheets are only for flagged exception cards."})
        res = self.rpc("coverlab_review_sheet", {"projectId": "p-flag"})["result"]
        self.assertTrue(res["isError"])
        data = json.loads(res["content"][0]["text"])
        self.assertEqual(data["code"], "conflict")
        self.assertIn("only for flagged", data["error"])
        missing = self.prepare_sheet_payload()
        missing["path"] = str(Path(self.temp) / "not-there.jpg")
        self.api.review_sheet = (200, missing)
        res = self.rpc("coverlab_review_sheet", {"projectId": "p-flag"})["result"]
        self.assertTrue(res["isError"])
        self.assertEqual(json.loads(res["content"][0]["text"])["code"], "sheet_unavailable")

    def test_decide_posts_only_provisional_action_and_rejects_accept_before_http(self):
        self.api.decide = (200, {"ok": True, "projectId": "p-flag", "action": "recommend", "changed": True,
                                 "disposition": "draft_ready", "reasonCodes": ["open_library_scan", "agent_reviewed_provisional"],
                                 "recommendedTreatmentId": "t-1", "recommendationOrigin": "agent",
                                 "chosenTreatmentId": None, "counts": {"active": 1, "rejected": 1},
                                 "queueCounts": {"draft_ready": 1, "needs_visual_review": 0, "needs_metadata_help": 0,
                                                 "needs_original": 0, "blocked_ambiguous": 0}})
        res, data = self.result_json(self.rpc("coverlab_decide", {
            "projectId": "p-flag", "action": "recommend", "treatmentId": "t-1",
            "reason": "Best readable edition; scan warning stays visible."}))
        self.assertFalse(res["isError"], data)
        self.assertEqual(data["disposition"], "draft_ready")
        self.assertEqual(data["recommendationOrigin"], "agent")
        self.assertIsNone(data["chosenTreatmentId"])
        self.assertTrue(data["chosenUnchanged"])
        self.assertEqual(data["changed"], True)
        self.assertEqual(len(self.api.calls), 1)
        call = self.api.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["path"], "/api/coverlab/projects/p-flag/director/decide")
        self.assertEqual(call["body"], {"action": "recommend", "treatmentId": "t-1",
                                        "reason": "Best readable edition; scan warning stays visible."})
        self.assertNotIn("chosen", call["body"])
        self.assertFalse(any(c["path"].endswith("/choose") or c["path"].endswith("/accept") for c in self.api.calls))
        before = len(self.api.calls)
        invalid_calls = [
            {"projectId": "p-flag", "action": "accept", "treatmentId": "t-1"},
            {"projectId": "p-flag", "action": "choose", "treatmentId": "t-1"},
            {"projectId": "p-flag", "action": "chosen", "treatmentId": "t-1"},
            {"projectId": "p-flag", "action": "restore", "treatmentId": "t-1", "chosen": True},
            {"projectId": "p-flag", "action": "recommend", "treatmentId": "t-1", "reason": "x" * 401},
            {"projectId": "p-flag", "action": "reject", "treatmentId": "t-1"},
            {"projectId": "p-flag", "action": "reject", "treatmentId": "t-1", "reason": ""},
            {"projectId": "p-flag", "action": "recommend", "treatmentId": "../bad"},
            {"projectId": "p-flag", "action": "recommend"},
        ]
        for args in invalid_calls:
            bad = self.rpc("coverlab_decide", args)["result"]
            self.assertTrue(bad["isError"], args)
            self.assertEqual(json.loads(bad["content"][0]["text"])["code"], "bad_input")
        self.assertEqual(len(self.api.calls), before)
        # A valid rejection with a concrete reason is sent as a provisional flag;
        # server-side refusals come back as visible MCP errors, never fake success.
        self.api.decide = (409, {"error": "This card already has a user-chosen master. Agent decisions cannot change or re-open it."})
        res, data = self.result_json(self.rpc("coverlab_decide", {
            "projectId": "p-flag", "action": "reject", "treatmentId": "t-1",
            "reason": "Wrong volume: cover reads Dory Dory Black Sheep."}))
        self.assertTrue(res["isError"])
        self.assertEqual(data["code"], "conflict")
        self.assertIn("user-chosen master", data["error"])
        self.assertEqual(self.api.calls[-1]["body"]["action"], "reject")

    def test_stdio_transport_end_to_end_with_fake_http_api(self):
        exception = {"id": "p-flag", "title": "Fantastic Mr. Fox", "author": "Roald Dahl", "state": "ready",
                     "disposition": "needs_visual_review", "reasonCodes": ["open_library_scan"]}
        self.api.overview = triage_overview_payload([exception], counts={"draft_ready": 0, "needs_visual_review": 1,
                                                                         "needs_metadata_help": 0, "needs_original": 0,
                                                                         "blocked_ambiguous": 0})
        self.api.projects["p-flag"] = fake_project()
        self.api.review_sheet = (200, self.prepare_sheet_payload())
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "stdio-test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "coverlab_overview", "arguments": {"view": "exceptions"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "coverlab_review_sheet", "arguments": {"projectId": "p-flag"}}},
        ]
        stdin = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
        env = dict(os.environ)
        env["MYM_COVERLAB_URL"] = self.api.base
        env.pop("MYM_COVERLAB_TIMEOUT", None)
        proc = subprocess.run([sys.executable, "-m", "service.coverlab_mcp"], input=stdin,
                              text=True, encoding="utf-8", capture_output=True, cwd=str(ROOT), env=env, timeout=25)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr.strip(), "")
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 4)  # notification produced no stdout line
        replies = [json.loads(line) for line in lines]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "mym-cover-director")
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "coverlab_overview")
        overview = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertEqual(overview["exceptions"][0]["id"], "p-flag")
        sheet = replies[3]["result"]
        self.assertEqual([c["type"] for c in sheet["content"]], ["text", "image"])
        self.assertGreater(len(base64.b64decode(sheet["content"][1]["data"])), 1000)
        self.assertEqual([c["path"] for c in self.api.calls if c["method"] == "GET"][:1], ["/api/coverlab"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
