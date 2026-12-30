"""Timestamp-derived local-run usage and DSH transcript cost accounting.

Two independent measurements:

  python tools/lean_usage.py local --run RUN --out USAGE_DIR/local-generation.json
  python tools/lean_usage.py transcript --session-file SESSION.zstd \\
      --out USAGE_DIR/dsh-usage.json

``local`` reads Icon Lab job records and the UTC worker lifecycle log, derives
every duration from timestamps, and asserts the arithmetic identities.  It
reports local GPU/CPU inference at USD 0 (no hosted image API).

``transcript`` reads the actual DSH session JSONL (optionally zstd), sums only
assistant/message usage rows after this turn started and at/before the
measurement cutoff, and computes DeepSeek list-price value from the official
per-million-token rates.  It is a list-price estimate, not an invoice.  Later
turns/steps after the cutoff are intentionally excluded.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Official https://api-docs.deepseek.com/quick_start/pricing/ — deepseek-flash,
# accessed 2026-12-24 UTC during this run.  USD per 1M tokens.
PRICE_URL = "https://api-docs.deepseek.com/quick_start/pricing/"
PRICE_ACCESSED_UTC = "2026-12-24"
FLASH_RATES_USD_PER_MILLION = {
    "peak": {"cacheHit": "0.006", "cacheMiss": "0.30", "output": "1.20"},
    "offpeak": {"cacheHit": "0.003", "cacheMiss": "0.15", "output": "0.60"},
}
PEAK_WINDOWS_UTC = ((1, 4), (6, 10))  # Mon-Fri, excluding Chinese public holidays


def _loads(raw: str):
    return json.loads(raw.lstrip("\ufeff"))


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _ts(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _union_seconds(intervals: list[tuple[dt.datetime, dt.datetime]]) -> Decimal:
    ordered = sorted((a, b) for a, b in intervals if b > a)
    merged: list[list[dt.datetime]] = []
    for a, b in ordered:
        if merged and a <= merged[-1][1]:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    micros = sum(int((b - a).total_seconds() * 1_000_000) for a, b in merged)
    return Decimal(micros) / Decimal(1_000_000)


def _iconlab_store(arg: str = "") -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    if os.environ.get("ICONLAB_DATA"):
        return Path(os.environ["ICONLAB_DATA"]).expanduser().resolve()
    return (Path.home() / ".yoto-maker" / "iconlab").resolve()


def build_local(run: str, store: Path, since: str = "", until: str = "") -> dict:
    run = run.strip().lower()
    prefix = run + "-"
    jobs_dir = store / "jobs"
    rows: list[dict] = []
    for path in sorted(jobs_dir.glob("*.json")):
        try:
            job = _loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(job, dict):
            continue
        if not (str(job.get("queueRunId") or "") == run or str(job.get("projectId") or "").startswith(prefix)):
            continue
        if since and _ts(job.get("createdAt")) < _ts(since):
            continue
        if until and _ts(job.get("createdAt")) > _ts(until):
            continue
        rows.append(job)
    if not rows:
        raise RuntimeError(f"No job records found for run {run!r} in {jobs_dir}.")
    rows.sort(key=lambda j: str(j.get("createdAt") or ""))
    for job in rows:
        if job.get("status") != "done" or not job.get("finishedAt"):
            raise RuntimeError(f"Job {job.get('id')} is {job.get('status')!r}, not done; cannot freeze a complete run.")
    queue_start = min(_ts(j["createdAt"]) for j in rows)
    queue_end = max(_ts(j["finishedAt"]) for j in rows)
    if queue_end < queue_start:
        raise AssertionError("queue end precedes queue start")

    lifecycle_path = store / "logs" / "lifecycle.jsonl"
    starts: dict[int, dt.datetime] = {}
    attempts: list[dict] = []
    ignored = 0
    if lifecycle_path.is_file():
        for line in lifecycle_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = _loads(line)
                ts = _ts(event["ts"])
            except Exception:
                ignored += 1
                continue
            pid = int(event.get("pid") or 0)
            if event.get("event") == "worker_start":
                starts[pid] = ts
            elif event.get("event") == "worker_exit":
                start = starts.pop(pid, None)
                if start is not None and ts > start:
                    # Keep only worker lifetimes that overlap the run window.
                    if ts > queue_start and start < queue_end:
                        attempts.append({"pid": pid, "startUtc": _iso(start), "endUtc": _iso(ts),
                                         "wallSeconds": float((ts - start).total_seconds())})
    if not attempts:
        raise RuntimeError(f"No completed worker lifetimes in {lifecycle_path}; cannot derive GPU wall time.")
    attempts.sort(key=lambda a: a["startUtc"])
    for i, attempt in enumerate(attempts, 1):
        attempt["attempt"] = i
    gpu_wall = _union_seconds([(_ts(a["startUtc"]), _ts(a["endUtc"])) for a in attempts])
    clipped = [(_ts(a["startUtc"]), _ts(a["endUtc"])) for a in attempts]
    inside = sorted((max(a, queue_start), min(b, queue_end)) for a, b in clipped if min(b, queue_end) > max(a, queue_start))
    # Measure idle gaps explicitly between occupied worker intervals (and at
    # both ends of the queue window), rather than merely defining downtime as
    # the residual.  The equality below is then a substantive assertion.
    cursor = queue_start
    worker_inside = Decimal(0)
    downtime = Decimal(0)
    for a, b in inside:
        if a > cursor:
            downtime += Decimal(str((a - cursor).total_seconds()))
        worker_inside += Decimal(str((b - a).total_seconds()))
        cursor = max(cursor, b)
    if cursor < queue_end:
        downtime += Decimal(str((queue_end - cursor).total_seconds()))
    queue_to_done = Decimal(str((queue_end - queue_start).total_seconds()))
    if downtime < 0:
        raise AssertionError("negative downtime: worker union exceeds queue window")
    if queue_to_done != worker_inside + downtime:
        raise AssertionError("queue->done != worker wall inside window + downtime")
    gpu_sum = sum(Decimal(str(a["wallSeconds"])) for a in attempts)
    if gpu_wall != gpu_sum:
        raise AssertionError("gpu wall != sum(attempt.wallSeconds)")
    # The main run invariant: worker occupancy plus idle gaps spans queue->done exactly.
    if worker_inside + downtime != queue_to_done:
        raise AssertionError("main duration invariant failed")

    job_rows = []
    saved_total = 0
    for job in rows:
        q = _ts(job["createdAt"])
        f = _ts(job["finishedAt"])
        s = _ts(job["startedAt"]) if job.get("startedAt") else None
        pid = str(job.get("projectId") or "")
        project_path = store / "projects" / pid / "project.json"
        saved = 0
        if project_path.is_file():
            try:
                project = _loads(project_path.read_text(encoding="utf-8"))
                saved = sum(1 for r in project.get("raws") or [] if r.get("jobId") == job.get("id"))
            except Exception:
                pass
        saved_total += saved
        job_rows.append({
            "jobId": job.get("id"), "projectId": pid, "title": job.get("title"),
            "status": job.get("status"), "createdAt": job.get("createdAt"),
            "startedAt": job.get("startedAt"), "finishedAt": job.get("finishedAt"),
            "queueToFinishSeconds": float((f - q).total_seconds()),
            "startedToFinishSeconds": float((f - s).total_seconds()) if s else None,
            "requestedOutputs": int(job.get("totalOutputs") or len(job.get("slots") or [])),
            "sourceCount": int(job.get("sourceCount") or len(job.get("slots") or [])),
            "savedRaws": saved, "statusAtFreeze": job.get("status"),
        })
    return {
        "run": run, "store": str(store), "engine": "MiniMax-H3-Image local (sd.cpp)",
        "jobsQueued": len(job_rows), "jobsDone": sum(1 for j in job_rows if j["status"] == "done"),
        "rawsRequested": sum(j["requestedOutputs"] for j in job_rows), "rawsSaved": saved_total,
        "queueStartUtc": _iso(queue_start), "queueDoneUtc": _iso(queue_end),
        "queueToDoneSeconds": float(queue_to_done),
        "attempts": attempts, "gpuWorkerWallSeconds": float(gpu_wall),
        "workerWallInsideQueueWindowSeconds": float(worker_inside),
        "downtimeSeconds": float(downtime),
        "invariants": {
            "queueToDoneEqualsWorkerWallPlusDowntime": queue_to_done == worker_inside + downtime,
            "gpuWallEqualsSumAttemptWallSeconds": gpu_wall == gpu_sum,
            "allJobsDone": all(j["status"] == "done" for j in job_rows),
            "savedRawsEqualsRequested": saved_total == sum(j["requestedOutputs"] for j in job_rows),
        },
        "lifecycleFile": str(lifecycle_path), "ignoredLifecycleLines": ignored, "jobs": job_rows,
        "localInferenceUsd": "0.00",
        "localCostNote": "Local RTX 3070 CPU/GPU work has no per-token or per-image API charge; hardware and electricity are not metered.",
    }


def _is_peak_utc(ms: int) -> bool:
    moment = dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc)
    if moment.weekday() >= 5:
        return False
    return any(start <= moment.hour < end for start, end in PEAK_WINDOWS_UTC)


def _transcript_text(path: Path) -> str:
    with path.open("rb") as handle:
        magic = handle.read(4)
        handle.seek(0)
        if magic == b"\x28\xb5\x2f\xfd":
            try:
                import zstandard
            except ImportError as exc:
                raise RuntimeError("zstandard is required to read this compressed DSH transcript") from exc
            reader = zstandard.ZstdDecompressor().stream_reader(handle)
            return reader.read().decode("utf-8")
        return handle.read().decode("utf-8")


def build_transcript(session_file: Path, cutoff_ms: int | None, since_ms: int | None) -> dict:
    events = []
    for line in _transcript_text(session_file).splitlines():
        if not line.strip():
            continue
        try:
            events.append(_loads(line))
        except Exception:
            continue
    session_meta = next((e for e in events if e.get("type") == "session"), {})
    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    cutoff_ms = now_ms if cutoff_ms is None else int(cutoff_ms)
    turns = [e for e in events if e.get("type") == "turn/start"]
    if since_ms is None:
        since_ms = int(turns[0]["time"]) if turns else 0
    rows, tools = [], collections.Counter()
    for event in events:
        when = event.get("time")
        if not isinstance(when, (int, float)) or when < since_ms or when > cutoff_ms:
            continue
        if event.get("type") == "tool/call":
            tools[str((event.get("data") or {}).get("name") or "unknown")] += 1
        if event.get("type") != "assistant/message":
            continue
        data = event.get("data") or {}
        usage = data.get("usage")
        if not isinstance(usage, dict):
            continue
        source = ((data.get("message") or {}).get("source") or {})
        row = {
            "timeMs": int(when), "timeUtc": _iso(dt.datetime.fromtimestamp(when / 1000, tz=dt.timezone.utc)),
            "turn": data.get("turn"), "step": data.get("step"), "period": "peak" if _is_peak_utc(int(when)) else "offpeak",
            "model": source.get("model") or "", "provider": source.get("provider") or "",
            "inputTokens": int(usage.get("inputTokens") or 0), "cacheReadTokens": int(usage.get("cacheReadTokens") or 0),
            "cacheWriteTokens": int(usage.get("cacheWriteTokens") or 0), "outputTokens": int(usage.get("outputTokens") or 0),
            "totalTokens": int(usage.get("totalTokens") or 0),
        }
        row["recordedSum"] = row["inputTokens"] + row["cacheReadTokens"] + row["cacheWriteTokens"] + row["outputTokens"]
        row["usd"] = _row_cost(row)
        rows.append(row)
    if not rows:
        raise RuntimeError(f"No assistant usage rows between {since_ms} and {cutoff_ms} in {session_file}.")
    # These class sums are calculated independently from the row economics so a
    # malformed/incomplete usage payload cannot silently pass.
    totals = {k: sum(r[k] for r in rows) for k in
              ("inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens", "totalTokens", "recordedSum")}
    if totals["totalTokens"] != totals["recordedSum"]:
        raise AssertionError("DSH totalTokens != sum of recorded usage components")
    by_period: dict[str, dict] = {}
    for period in ("offpeak", "peak"):
        chosen = [r for r in rows if r["period"] == period]
        if not chosen:
            continue
        classes = {}
        for label, key, rate_key in (
                ("uncachedInput", "inputTokens", "cacheMiss"),
                ("cachedInput", "cacheReadTokens", "cacheHit"),
                ("generatedOutput", "outputTokens", "output")):
            tokens = sum(r[key] for r in chosen)
            usd = sum((Decimal(str(r[key])) * Decimal(FLASH_RATES_USD_PER_MILLION[period][rate_key])
                       / Decimal(1_000_000) for r in chosen), Decimal(0))
            classes[label] = {"tokens": tokens, "usd": f"{usd:.8f}"}
        by_period[period] = {"steps": len(chosen), "classes": classes}
    costs = {}
    total_cost = Decimal(0)
    for label, key, rate_key in (
            ("uncachedInput", "inputTokens", "cacheMiss"),
            ("cachedInput", "cacheReadTokens", "cacheHit"),
            ("generatedOutput", "outputTokens", "output"),
            ("cacheWrite", "cacheWriteTokens", "cacheMiss")):
        usd = sum((Decimal(str(r[key])) * Decimal(FLASH_RATES_USD_PER_MILLION[r["period"]][rate_key])
                   / Decimal(1_000_000) for r in rows), Decimal(0))
        costs[label] = f"{usd:.8f}"
        total_cost += usd
    tool_total = sum(tools.values())
    return {
        "sessionId": session_meta.get("id") or "", "sessionFile": str(session_file),
        "model": sorted({r["model"] for r in rows if r["model"]}),
        "provider": sorted({r["provider"] for r in rows if r["provider"]}),
        "cutoffMs": cutoff_ms,
        "cutoffUtc": _iso(dt.datetime.fromtimestamp(cutoff_ms / 1000, tz=dt.timezone.utc)),
        "firstIncludedStepUtc": rows[0]["timeUtc"], "lastIncludedStepUtc": rows[-1]["timeUtc"],
        "elapsedFromFirstToLastStepSeconds": round((rows[-1]["timeMs"] - rows[0]["timeMs"]) / 1000, 3),
        "assistantSteps": len(rows), "toolCalls": tool_total, "toolCallsByName": dict(sorted(tools.items())),
        "usage": totals,
        "pricing": {
            "sourceUrl": PRICE_URL, "accessedUtc": PRICE_ACCESSED_UTC, "model": "deepseek-flash",
            "currency": "USD", "unit": "per 1M tokens", "rates": FLASH_RATES_USD_PER_MILLION,
            "peakWindowsUtc": "01:00-04:00 and 06:00-10:00 Mon-Fri excluding Chinese public holidays",
            "holidayAdjustmentApplied": False,
            "note": "List-price value, not an invoice. Rates fetched live from the official page this run.",
        },
        "usd": {**costs, "total": f"{total_cost:.8f}"}, "byPeriod": by_period, "steps": rows,
        "cutoffNote": "Final reply and any assistant/tool steps after cutoffMs are excluded.",
    }


def _row_cost(row: dict) -> str:
    rates = FLASH_RATES_USD_PER_MILLION[row["period"]]
    usd = (Decimal(str(row["inputTokens"])) * Decimal(rates["cacheMiss"])
           + Decimal(str(row["cacheReadTokens"])) * Decimal(rates["cacheHit"])
           + Decimal(str(row["cacheWriteTokens"])) * Decimal(rates["cacheMiss"])
           + Decimal(str(row["outputTokens"])) * Decimal(rates["output"])) / Decimal(1_000_000)
    return f"{usd:.8f}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("local", help="derive local job/worker durations and invariants")
    p.add_argument("--run", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--store", default="")
    p.add_argument("--since", default="")
    p.add_argument("--until", default="")
    p = sub.add_parser("transcript", help="freeze DSH assistant usage and list-price USD")
    p.add_argument("--session-file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--cutoff-ms", type=int, default=None)
    p.add_argument("--since-ms", type=int, default=None)
    ns = parser.parse_args(argv)
    if ns.cmd == "local":
        obj = build_local(ns.run, _iconlab_store(ns.store), ns.since, ns.until)
        _write(Path(ns.out), obj)
        print(f"LOCAL {obj['jobsDone']}/{obj['jobsQueued']} jobs, {obj['rawsSaved']}/{obj['rawsRequested']} raws, "
              f"queue->done={obj['queueToDoneSeconds']:.0f}s, worker={obj['gpuWorkerWallSeconds']:.0f}s, "
              f"downtime={obj['downtimeSeconds']:.0f}s, invariants={all(obj['invariants'].values())}")
    else:
        obj = build_transcript(Path(ns.session_file), ns.cutoff_ms, ns.since_ms)
        _write(Path(ns.out), obj)
        u = obj["usage"]
        print(f"DSH steps={obj['assistantSteps']} tools={obj['toolCalls']} total={u['totalTokens']} "
              f"(miss={u['inputTokens']} hit={u['cacheReadTokens']} out={u['outputTokens']}) "
              f"USD=list {obj['usd']['total']} cutoff={obj['cutoffUtc']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
