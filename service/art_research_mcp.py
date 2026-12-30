"""MCP stdio tools + small CLI for reference-art research by DeepSeek or any agent.

MCP client command:
    python -m service.art_research_mcp

Direct CLI examples:
    python -m service.art_research_mcp search "John Leech Marley's Ghost 1843" --provider wikimedia
    python -m service.art_research_mcp fetch art-abc123def456
    python -m service.art_research_mcp sheet art-abc123def456 art-...
    python -m service.art_research_mcp projects
    python -m service.art_research_mcp attach art-abc123def456 yoto-bn362-ch-1-2 --importance inspiration_only

The transport is newline-delimited JSON-RPC 2.0 on stdin/stdout; all diagnostics
go to stderr. All actual work is delegated to service.art_research.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import art_research as ar

SERVER_NAME = "mym-art-research"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "web_search",
        "description": "General search-engine research for source pages and descriptions. Results are leads; inspect the real page and verify artwork before attaching.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Search query, e.g. book title + character + illustrator + edition"}, "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 20}}, "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "art_search",
        "description": "Search for reference art/images and get persistent candidate IDs plus provenance. Wikimedia Commons gives open-license historical art; Open Library and Google Books give covers; web-images searches the general web; google-images uses Google Programmable Search if keys are configured.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Specific visual query (character, work, artist/illustrator, year/edition)"}, "provider": {"type": "string", "enum": list(ar.PROVIDERS), "default": "all"}, "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 30}}, "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "art_inspect_page",
        "description": "Inspect a public web page and return its title/description plus image candidates from meta tags and img tags, registered for fetch.",
        "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}, "limit": {"type": "integer", "default": 16, "minimum": 1, "maximum": 30}}, "required": ["url"], "additionalProperties": False},
    },
    {
        "name": "art_fetch",
        "description": "Download a candidate's original image safely to local disk, validate its pixels/size, and return the full-resolution localPath plus dimensions, SHA-256, and source/licence provenance for visual inspection.",
        "inputSchema": {"type": "object", "properties": {"candidate_id": {"type": "string"}}, "required": ["candidate_id"], "additionalProperties": False},
    },
    {
        "name": "art_contact_sheet",
        "description": "Download candidates if needed and build a numbered local contact sheet (JPEG) suitable for vision inspection. Returns each number's candidateId/title.",
        "inputSchema": {"type": "object", "properties": {"candidate_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 24}, "columns": {"type": "integer", "default": 4, "minimum": 1, "maximum": 6}, "thumb": {"type": "integer", "default": 240, "minimum": 96, "maximum": 420}}, "required": ["candidate_ids"], "additionalProperties": False},
    },
    {
        "name": "iconlab_list_projects",
        "description": "List local Icon Lab chapter projects and their IDs so a researched image can be attached to the correct chapter.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "iconlab_attach_art",
        "description": "Attach one fetched art candidate to a local Icon Lab project as a reference. Defaults to inspiration_only; set character_likeness + must_use deliberately after checking the image. This never generates, chooses a winner, approves, or publishes.",
        "inputSchema": {"type": "object", "properties": {"candidate_id": {"type": "string"}, "project_id": {"type": "string"}, "role": {"type": "string", "default": "character_likeness"}, "importance": {"type": "string", "enum": ["inspiration_only", "must_use"], "default": "inspiration_only"}, "note": {"type": "string", "default": "", "description": "What this reference is for; e.g. copy the coat/face, ignore background."}}, "required": ["candidate_id", "project_id"], "additionalProperties": False},
    },
]


def _call_tool(name: str, args: dict[str, Any] | None) -> dict:
    a = args or {}
    if name == "web_search":
        return ar.web_search(a.get("query") or "", limit=a.get("limit", 8))
    if name == "art_search":
        return ar.search_art(a.get("query") or "", provider=a.get("provider") or "all", limit=a.get("limit", 12))
    if name == "art_inspect_page":
        return ar.inspect_page(a.get("url") or "", limit=a.get("limit", 16))
    if name == "art_fetch":
        return ar.download_candidate(a.get("candidate_id") or "")
    if name == "art_contact_sheet":
        return ar.contact_sheet(a.get("candidate_ids") or [], columns=a.get("columns", 4), thumb=a.get("thumb", 240))
    if name == "iconlab_list_projects":
        return ar.list_projects()
    if name == "iconlab_attach_art":
        return ar.attach_candidate(a.get("candidate_id") or "", a.get("project_id") or "", role=a.get("role") or "character_likeness", importance=a.get("importance") or "inspiration_only", note=a.get("note") or "")
    raise ar.ResearchError("Unknown tool: %s" % name)


def _mcp_result(result: dict, *, error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "structuredContent": result,
        "isError": bool(error),
    }


def handle_message(msg: dict) -> dict | None:
    """Pure JSON-RPC handler (also unit-testable without running stdio)."""
    if not isinstance(msg, dict):
        return _error(None, -32600, "Invalid Request")
    method = msg.get("method") or ""
    mid = msg.get("id")
    params = msg.get("params") or {}
    if mid is None and method.startswith("notifications/"):
        return None
    if method == "initialize":
        return _result(mid, {
            "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Use art_search + art_fetch/art_contact_sheet to find candidate reference art. Inspect every picture visually; verify exact subject, edition, source, and rights. Attach only good/relevant pictures to Icon Lab, and never auto-approve or publish.",
        })
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        return _result(mid, {"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        try:
            return _result(mid, _mcp_result(_call_tool(name, params.get("arguments") or {})))
        except ar.ResearchError as exc:
            return _result(mid, _mcp_result({"ok": False, "error": str(exc)}, error=True))
        except Exception as exc:
            return _result(mid, _mcp_result({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, error=True))
    if method in ("resources/list",):
        return _result(mid, {"resources": []})
    if method in ("prompts/list",):
        return _result(mid, {"prompts": []})
    return _error(mid, -32601, "Method not found: %s" % method)


def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve_stdio() -> int:
    for raw in sys.stdin.buffer:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            print("invalid JSON-RPC input: %s" % exc, file=sys.stderr, flush=True)
            continue
        reply = handle_message(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def cli(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m service.art_research_mcp", description="Reference-art research tools for DeepSeek and other tool-using agents.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("search"); a.add_argument("query"); a.add_argument("--provider", default="all", choices=ar.PROVIDERS); a.add_argument("--limit", type=int, default=12)
    a = sub.add_parser("web-search"); a.add_argument("query"); a.add_argument("--limit", type=int, default=8)
    a = sub.add_parser("inspect"); a.add_argument("url"); a.add_argument("--limit", type=int, default=16)
    a = sub.add_parser("fetch"); a.add_argument("candidate_id")
    a = sub.add_parser("sheet"); a.add_argument("candidate_ids", nargs="+"); a.add_argument("--columns", type=int, default=4); a.add_argument("--thumb", type=int, default=240)
    sub.add_parser("projects")
    a = sub.add_parser("attach"); a.add_argument("candidate_id"); a.add_argument("project_id"); a.add_argument("--role", default="character_likeness"); a.add_argument("--importance", default="inspiration_only", choices=["inspiration_only", "must_use"]); a.add_argument("--note", default="")
    a = sub.add_parser("tools"); a.add_argument("--full", action="store_true")
    ns = p.parse_args(argv)
    try:
        if ns.cmd == "search":
            out = ar.search_art(ns.query, provider=ns.provider, limit=ns.limit)
        elif ns.cmd == "web-search":
            out = ar.web_search(ns.query, limit=ns.limit)
        elif ns.cmd == "inspect":
            out = ar.inspect_page(ns.url, limit=ns.limit)
        elif ns.cmd == "fetch":
            out = ar.download_candidate(ns.candidate_id)
        elif ns.cmd == "sheet":
            out = ar.contact_sheet(ns.candidate_ids, columns=ns.columns, thumb=ns.thumb)
        elif ns.cmd == "projects":
            out = ar.list_projects()
        elif ns.cmd == "attach":
            out = ar.attach_candidate(ns.candidate_id, ns.project_id, role=ns.role, importance=ns.importance, note=ns.note)
        else:
            out = {"tools": TOOLS if ns.full else [{"name": t["name"], "description": t["description"]} for t in TOOLS]}
    except ar.ResearchError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio() if len(sys.argv) == 1 else cli(sys.argv[1:]))
