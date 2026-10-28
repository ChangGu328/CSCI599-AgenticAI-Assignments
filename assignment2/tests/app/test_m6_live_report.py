"""Live reports keep each Tavily call's retry facts (M4 input, ADR 0040 P12)."""

from __future__ import annotations

from src.graph.live_check import _turn_record


def test_tool_events_keep_attempts_and_waited_seconds() -> None:
    items = [
        {
            "kind": "trace",
            "type": "mcp_tool_call",
            "agent": "research",
            "tool": "tavily_search",
            "status": "ok",
            "result_count": 5,
            "latency_ms": 812.0,
            "attempts": 2,
            "waited_seconds": 1.5,
        }
    ]
    record = _turn_record("t1", "news?", {"final_answer": "x"}, items, None, 1.0)
    [event] = record["tool_events"]
    assert (event["attempts"], event["waited_seconds"]) == (2, 1.5)
