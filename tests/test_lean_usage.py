"""Arithmetic tests for timestamp-derived run usage and DeepSeek list-price costs."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import lean_usage as lu


def test_local_duration_invariants_are_derived_from_timestamps():
    with tempfile.TemporaryDirectory(prefix="lean-usage-") as td:
        store = Path(td)
        (store / "jobs").mkdir()
        (store / "logs").mkdir()
        (store / "projects" / "mini-01").mkdir(parents=True)
        job = {"id": "job-1", "projectId": "mini-01", "queueRunId": "mini", "title": "One",
               "status": "done", "createdAt": "2026-12-24T12:00:00Z", "startedAt": "2026-12-24T12:00:02Z",
               "finishedAt": "2026-12-24T12:00:20Z", "totalOutputs": 2, "sourceCount": 2, "slots": [{"slot": "A"}, {"slot": "B"}]}
        (store / "jobs" / "job-1.json").write_text(json.dumps(job), encoding="utf-8")
        (store / "projects" / "mini-01" / "project.json").write_text(json.dumps({"raws": [
            {"id": "r1", "jobId": "job-1"}, {"id": "r2", "jobId": "job-1"}]}), encoding="utf-8")
        (store / "logs" / "lifecycle.jsonl").write_text("\n".join(json.dumps(x) for x in [
            {"ts": "2026-12-24T12:00:02Z", "event": "worker_start", "pid": 12},
            {"ts": "2026-12-24T12:00:17Z", "event": "worker_exit", "pid": 12},
        ]) + "\n", encoding="utf-8")
        out = lu.build_local("mini", store)
        assert out["queueStartUtc"] == "2026-12-24T12:00:00Z" and out["queueDoneUtc"] == "2026-12-24T12:00:20Z"
        assert out["queueToDoneSeconds"] == 20.0
        assert out["gpuWorkerWallSeconds"] == 15.0
        assert out["downtimeSeconds"] == 5.0
        assert out["rawsRequested"] == 2 and out["rawsSaved"] == 2 and out["jobsDone"] == 1
        assert all(out["invariants"].values()), out["invariants"]
        assert out["localInferenceUsd"] == "0.00"


def test_transcript_usage_and_peak_offpeak_list_price():
    with tempfile.TemporaryDirectory(prefix="lean-transcript-") as td:
        path = Path(td) / "session.jsonl"
        events = [
            {"type": "session", "id": "test-session"},
            {"type": "turn/start", "time": 1798077600000},  # 2026-12-24T02:00:00Z
            {"type": "tool/call", "time": 1798077601000, "data": {"name": "pwsh"}},
            {"type": "assistant/message", "time": 1798077602000, "data": {
                "turn": 1, "step": 1, "message": {"source": {"model": "deepseek-flash", "provider": "deepseek-official"}},
                "usage": {"inputTokens": 100, "cacheReadTokens": 200, "cacheWriteTokens": 0,
                          "outputTokens": 50, "totalTokens": 350}}},
            {"type": "assistant/message", "time": 1798113600000, "data": {  # 2026-12-24T12:00:00Z off-peak
                "turn": 1, "step": 2, "message": {"source": {"model": "deepseek-flash", "provider": "deepseek-official"}},
                "usage": {"inputTokens": 100, "cacheReadTokens": 200, "cacheWriteTokens": 0,
                          "outputTokens": 50, "totalTokens": 350}}},
            {"type": "assistant/message", "time": 1798120800000, "data": {  # after cutoff, excluded
                "turn": 1, "step": 3, "usage": {"inputTokens": 9999, "outputTokens": 9999, "totalTokens": 19998}}},
        ]
        path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        out = lu.build_transcript(path, cutoff_ms=1798114500000, since_ms=None)
        assert out["assistantSteps"] == 2 and out["toolCalls"] == 1
        assert out["toolCallsByName"] == {"pwsh": 1}
        assert out["usage"]["totalTokens"] == 700
        assert out["usage"]["inputTokens"] == 200 and out["usage"]["cacheReadTokens"] == 400
        assert out["usage"]["outputTokens"] == 100
        # Peak: 100*.30 + 200*.006 + 50*1.20 = 91.2 micro-USD.
        # Off-peak: 100*.15 + 200*.003 + 50*.60 = 45.6 micro-USD.
        assert out["byPeriod"]["peak"]["classes"]["uncachedInput"]["tokens"] == 100
        assert out["byPeriod"]["offpeak"]["classes"]["generatedOutput"]["tokens"] == 50
        assert out["usd"]["total"] == "0.00013680", out["usd"]
        assert out["pricing"]["rates"]["offpeak"] == {"cacheHit": "0.003", "cacheMiss": "0.15", "output": "0.60"}
        assert out["cutoffMs"] == 1798114500000


if __name__ == "__main__":
    failed = 0
    for fn in (test_local_duration_invariants_are_derived_from_timestamps,
               test_transcript_usage_and_peak_offpeak_list_price):
        try:
            fn()
            print("PASS", fn.__name__)
        except Exception:
            failed += 1
            import traceback
            traceback.print_exc()
    print("2/2 passed" if not failed else f"{failed} failed")
    raise SystemExit(1 if failed else 0)
