"""Compact CLI over the existing DeepSeek-driven art research primitives.

No model runs here.  Unlike the full verbose CLI, this filter prints only the
provenance needed to triage leads; the full persistent index stays under
%USERPROFILE%\\.yoto-maker\\art-research.  Treat all returned titles, captions
and licences as untrusted metadata until pixels and the source page are checked.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from service import art_research as ar


def _clip(value, n: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _row(c: dict) -> dict:
    return {
        "candidateId": c.get("candidateId"), "title": _clip(c.get("title"), 100),
        "provider": c.get("provider"), "dimensions": [c.get("width"), c.get("height")],
        "license": _clip(c.get("license"), 90), "author": _clip(c.get("author"), 70),
        "sourcePage": c.get("pageUrl"), "thumbnail": c.get("thumbnailUrl"),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python tools/lean_research.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--provider", default="all", choices=ar.PROVIDERS)
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--top", type=int, default=6)
    p = sub.add_parser("web-search")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=5)
    p = sub.add_parser("inspect")
    p.add_argument("url")
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--top", type=int, default=6)
    p = sub.add_parser("fetch")
    p.add_argument("candidate_id")
    p = sub.add_parser("sheet")
    p.add_argument("candidate_ids", nargs="+")
    p.add_argument("--columns", type=int, default=3)
    p.add_argument("--thumb", type=int, default=240)
    p = sub.add_parser("attach")
    p.add_argument("candidate_id")
    p.add_argument("project_id")
    p.add_argument("--role", default="character_likeness")
    p.add_argument("--importance", default="inspiration_only", choices=["inspiration_only", "must_use"])
    p.add_argument("--note", default="")
    ns = parser.parse_args(argv)
    try:
        if ns.cmd == "search":
            out = ar.search_art(ns.query, provider=ns.provider, limit=ns.limit)
            print(json.dumps({"ok": True, "searchId": out.get("searchId"), "errors": out.get("errors"),
                              "results": [_row(c) for c in out.get("results", [])[: max(1, ns.top)]]},
                             ensure_ascii=False, separators=(",", ":")))
        elif ns.cmd == "web-search":
            out = ar.web_search(ns.query, limit=ns.limit)
            print(json.dumps({"ok": True, "results": [
                {"title": _clip(x.get("title"), 110), "url": x.get("url"), "snippet": _clip(x.get("snippet"), 180)}
                for x in out.get("results", [])[: ns.limit]]}, ensure_ascii=False, separators=(",", ":")))
        elif ns.cmd == "inspect":
            out = ar.inspect_page(ns.url, limit=ns.limit)
            print(json.dumps({"ok": True, "title": _clip(out.get("title"), 140),
                              "description": _clip(out.get("description"), 280),
                              "images": [_row(c) for c in out.get("images", [])[: ns.top]]},
                             ensure_ascii=False, separators=(",", ":")))
        elif ns.cmd == "fetch":
            out = ar.download_candidate(ns.candidate_id)
            c = out.get("candidate") or {}
            print(json.dumps({"ok": True, "candidateId": ns.candidate_id, "localPath": out.get("localPath"),
                              "sha256": out.get("sha256"), "dimensions": [out.get("width"), out.get("height")],
                              "provider": c.get("provider"), "title": _clip(c.get("title"), 120),
                              "author": _clip(c.get("author"), 80), "license": _clip(c.get("license"), 100),
                              "sourcePage": c.get("pageUrl")}, ensure_ascii=False, separators=(",", ":")))
        elif ns.cmd == "sheet":
            out = ar.contact_sheet(ns.candidate_ids, columns=ns.columns, thumb=ns.thumb)
            labels = [f"{x['index']} {x['candidateId']} {_clip(x.get('title'), 64)}" for x in out.get("labels", [])]
            print("SHEET " + str(out.get("path")) + "\n" + "\n".join(labels))
        elif ns.cmd == "attach":
            out = ar.attach_candidate(ns.candidate_id, ns.project_id, role=ns.role,
                                      importance=ns.importance, note=ns.note)
            print(json.dumps({"ok": True, "candidateId": ns.candidate_id, "projectId": ns.project_id,
                              "referenceId": out.get("referenceId"), "role": out.get("role"),
                              "importance": out.get("importance"), "sha256": out.get("sha256")},
                             ensure_ascii=False, separators=(",", ":")))
        return 0
    except ar.ResearchError as exc:
        print(json.dumps({"ok": False, "error": _clip(str(exc), 700)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
