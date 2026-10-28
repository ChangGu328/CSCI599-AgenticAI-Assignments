"""M9b live latency runner, offline: the breakdown from a turn's trace, the capture
over a real socket against the production app on LABELED TEST DOUBLES, the cap and
stop rules, and the reuse of kept live records. No request leaves this machine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, corpus_scenario, live_server

from src.eval import live_latency
from src.eval.frozen_set import FrozenSetError
from src.eval.live_latency import (
    breakdown,
    concurrent_keys,
    from_record,
    percentile,
    records_summary,
    run_live,
    server_ttft_ms,
    stats,
    summarize,
)

ROOT = Path(__file__).resolve().parents[2]
SET_V2 = ROOT / "evaluation" / "m9" / "ragas_questions_v2.json"
FREEZE_V2 = ROOT / "planning" / "evidence" / "m9a-ragas-set-freeze-v2-20261028.json"
SET_V1 = ROOT / "evaluation" / "m9" / "ragas_questions.json"


def _attempt(
    n: int, provider: str, seconds: float, first: float | None, **extra: Any
) -> dict[str, Any]:
    return {
        "attempt": n,
        "provider": provider,
        "model": f"{provider}-model",
        "outcome": extra.pop("outcome", "success"),
        "seconds": seconds,
        "first_text_seconds": first,
        "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 5},
        "cost_usd": extra.pop("cost", 0.01),
        **extra,
    }


def sample_trace() -> list[dict[str, Any]]:
    return [
        {"type": "node_start", "node": "supervisor", "elapsed_ms": 1.0},
        {"type": "llm_route", "node": "supervisor", "attempt": 1, "matched_rule_id": "s.fast"},
        {
            "type": "llm_call",
            "node": "supervisor",
            "agent": "supervisor",
            "total_cost_usd": 0.001,
            "attempts": [_attempt(1, "google", 1.5, None, cost=0.001)],
        },
        {"type": "node_start", "node": "research", "elapsed_ms": 1600.0},
        {
            "type": "rag_retrieval",
            "query": "x" * 400,
            "timings_ms": {"embed": 200.0, "vector": 50.0, "total": 300.0},
        },
        {"type": "mcp_tool_call", "tool": "tavily_search", "latency_ms": 900.0},
        {"type": "tool_call", "tool": "query_metadata", "latency_ms": 40.0},
        {
            "type": "llm_call",
            "node": "research",
            "agent": "research",
            "total_cost_usd": 0.02,
            "attempts": [_attempt(1, "openai", 4.0, 3.0, cost=0.02)],
        },
        {"type": "node_start", "node": "finalize", "elapsed_ms": 7000.0},
        {"type": "llm_route", "node": "finalize", "attempt": 1, "elapsed_ms": 7010.0},
        {"type": "llm_route", "node": "finalize", "attempt": 2, "elapsed_ms": 8010.0},
        {
            "type": "llm_call",
            "node": "finalize",
            "agent": "finalize",
            "total_cost_usd": 0.003,
            "attempts": [
                _attempt(1, "anthropic", 1.0, None, outcome="failed", cost=0.0),
                _attempt(2, "openai", 2.0, 0.5, cost=0.003),
            ],
        },
    ]


def test_percentile_and_stats_interpolate_between_ranks() -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 90) == pytest.approx(4.6)
    assert stats([None, 3.0, 1.0, 2.0]) == {
        "n": 3,
        "mean": 2.0,
        "p50": 2.0,
        "p90": 2.8,
        "min": 1.0,
        "max": 3.0,
    }
    assert stats([None]) == {"n": 0}


def test_breakdown_splits_the_server_total_and_costs_by_role_and_model() -> None:
    row = breakdown(sample_trace(), {"elapsed_ms": 10000.0})
    assert row["retrieval_ms"] == 300.0 and row["retrieval_calls"] == 1
    assert row["retrieval_parts_ms"] == {"embed": 200.0, "vector": 50.0}
    assert row["llm_ms"] == 8500.0  # 1.5 + 4.0 + 1.0 (failed) + 2.0 seconds
    assert row["web_ms"] == 900.0 and row["tool_ms"] == 40.0
    assert row["other_ms"] == 10000.0 - 8500.0 - 300.0 - 900.0 - 40.0
    assert row["cost_usd"] == pytest.approx(0.024)
    assert row["cost_by_role"]["finalize"] == {"calls": 1, "usd": 0.003, "seconds": 3.0}
    assert row["usage_by_model"]["openai/openai-model"]["attempts"] == 2
    assert row["usage_by_model"]["openai/openai-model"]["cached"] == 10
    assert row["answered_by_provider"] == {"google": 1, "openai": 2}
    assert row["tavily_calls"] == {"tavily_search": 1}
    assert row["route_rules"][0] == "s.fast"


def test_server_ttft_uses_the_attempt_that_produced_text() -> None:
    # Attempt 1 of finalize failed without text; attempt 2 started at 8010 ms and
    # produced text 0.5 s later.
    assert server_ttft_ms(sample_trace()) == 8510.0
    no_text = [e for e in sample_trace() if e.get("node") != "finalize"]
    assert server_ttft_ms(no_text) is None


def test_breakdown_without_a_done_frame_leaves_the_rest_unknown() -> None:
    row = breakdown(sample_trace(), None)
    assert row["server_total_ms"] is None and row["other_ms"] is None


@pytest.mark.asyncio
async def test_live_run_over_a_real_socket_measures_every_part(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    questions = [
        {"id": "R01", "question_type": "fact", "question": "How are functions named?"},
    ]
    async with api.running(), live_server(api.app) as url:
        result = await run_live(url, questions, max_usd=1.0)
    assert result["passed"], result["stop"]
    assert result["health_before"]["http_status"] == 200
    assert result["instance_replaced"] is False
    (turn,) = result["turns"]
    assert turn["id"] == "R01" and turn["status"] == "completed"
    assert 0 < turn["client_ttfb_s"] <= turn["client_ttft_s"] <= turn["client_total_s"]
    assert turn["retrieval_calls"] == 1 and turn["retrieval_untimed"] == 0
    assert turn["retrieval_ms"] > 0 and turn["llm_ms"] >= 0
    assert turn["server_total_ms"] > 0
    assert turn["server_ttft_ms"] is not None
    assert turn["server_ttft_ms"] <= turn["server_total_ms"]
    assert "research" in turn["agents"]
    assert turn["answer"] and turn["trace"]
    assert result["spend"]["within_cap"]


@pytest.mark.asyncio
async def test_a_cap_too_small_for_one_turn_sends_nothing(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"status": "ok", "started_at": "t0"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    questions = [{"id": "R01", "question": "q"}, {"id": "R02", "question": "q"}]
    result = await run_live("https://svc.test", questions, max_usd=0.3, client=client)
    assert seen == ["/health", "/health"]
    assert result["stop"] == "cap" and result["skipped"] == ["R01", "R02"]
    assert result["passed"] is False


@pytest.mark.asyncio
async def test_a_429_stops_the_run_and_is_recorded() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "started_at": "t0"})
        return httpx.Response(429, headers={"Retry-After": "60"}, text="limit")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    questions = [{"id": "R01", "question": "q"}, {"id": "R02", "question": "q"}]
    result = await run_live("https://svc.test", questions, max_usd=1.0, client=client)
    assert result["stop"] == "rate_limited" and result["skipped"] == ["R02"]
    (turn,) = result["turns"]
    assert turn["http_status"] == 429 and turn["retry_after"] == "60"
    assert result["passed"] is False


@pytest.mark.asyncio
async def test_a_turn_is_closed_once_its_calls_pass_the_cap() -> None:
    call = {"type": "llm_call", "agent": "research", "total_cost_usd": 0.5, "attempts": []}
    body = (
        "event: trace\ndata: " + json.dumps(call) + "\n\n"
        "event: token\ndata: " + json.dumps({"text": "never read"}) + "\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "started_at": "t0"})
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await run_live(
        "https://svc.test", [{"id": "R01", "question": "q"}], max_usd=0.4, client=client
    )
    (turn,) = result["turns"]
    assert turn["stopped_at_cap"] and turn["client_ttft_s"] is None
    assert result["stop"] == "cap" and result["spend"]["within_cap"] is False


def test_the_cap_never_exceeds_the_hard_ceiling() -> None:
    with pytest.raises(ValueError, match="max-usd"):
        import asyncio

        asyncio.run(run_live("https://svc.test", [], max_usd=2.01))


def m8_turn(key: str, start: str, total: float, **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "started_at": start,
        "done_status": "completed",
        "answer_status": "answered",
        "ttfb_s": 0.03,
        "first_token_s": total - 1.0,
        "done_s": total,
        "agents": ["research"],
        "llm_calls": [
            {
                "agent": "finalize",
                "call_site": "finalize",
                "total_cost_usd": 0.002,
                "attempts": [_attempt(1, "openai", 2.0, 1.0, cost=0.002)],
            }
        ],
        "llm_routes": [{"agent": "finalize", "attempt": 1, "matched_rule_id": "finalize.x"}],
        "tool_events": [{"type": "rag_retrieval", "status": "ok"}],
        "tavily_calls": 0,
        "server_cost_usd": 0.002,
        **extra,
    }


def test_kept_records_reuse_the_llm_time_and_leave_untimed_parts_unknown() -> None:
    row = from_record(m8_turn("a", "2026-10-28T10:00:00+00:00", 10.0))
    assert row["client_ttft_s"] == 9.0 and row["client_total_s"] == 10.0
    assert row["llm_ms"] == 2000.0 and row["cost_usd"] == 0.002
    assert row["retrieval_ms"] is None and row["server_total_ms"] is None
    assert row["retrieval_calls"] == 1 and row["retrieval_untimed"] == 1
    assert row["route_rules"] == ["finalize.x"]


def test_overlapping_turns_are_concurrent_and_summarized_apart(tmp_path: Path) -> None:
    turns = [
        m8_turn("seq-1", "2026-10-28T10:00:00+00:00", 5.0),
        m8_turn("par-1", "2026-10-28T10:01:00+00:00", 5.0),
        m8_turn("par-2", "2026-10-28T10:01:01+00:00", 5.0),
    ]
    assert concurrent_keys([from_record(t) for t in turns]) == {"par-1", "par-2"}
    path = tmp_path / "m8-live.json"
    path.write_text(json.dumps({"run": {"url": "https://svc.test"}, "turns": turns}))
    summary = records_summary([path])
    assert summary["sources"][0]["concurrent_turns"] == ["par-1", "par-2"]
    assert summary["sequential"]["completed"] == 1
    assert summary["concurrent"]["completed"] == 2
    assert summary["sequential"]["latency"]["retrieval_ms"] == {"n": 0}
    assert summary["concurrent"]["cost_by_role_per_query_usd"] == {"finalize": 0.002}


def test_summary_counts_completed_turns_only() -> None:
    done = {**breakdown(sample_trace(), {"elapsed_ms": 10000.0}), "status": "completed"}
    failed = {**breakdown([], None), "status": "error"}
    summary = summarize([{**done, "question_type": "fact"}, {**failed, "question_type": "fact"}])
    assert summary["turns"] == 2 and summary["completed"] == 1
    assert summary["cost_per_query_usd"]["mean"] == pytest.approx(0.024)
    assert summary["by_group"]["fact"]["n"] == 1


def test_plan_reads_the_frozen_set_and_refuses_the_superseded_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        live_latency.main(["--plan", "--questions", str(SET_V2), "--freeze-record", str(FREEZE_V2)])
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["turns"] == 25 and plan["estimate_usd"] == pytest.approx(25 * 0.021, abs=0.01)
    with pytest.raises(FrozenSetError, match="Superseded"):
        live_latency.main(["--plan", "--questions", str(SET_V1), "--freeze-record", str(FREEZE_V2)])


@pytest.mark.parametrize(
    ("url", "cap"),
    [("http://svc.test", "1.0"), ("https://svc.test", "2.5"), ("https://svc.test", "0")],
)
def test_online_refuses_a_plain_url_or_a_cap_outside_the_ceiling(
    url: str, cap: str, tmp_path: Path
) -> None:
    with pytest.raises(SystemExit):
        live_latency.main(
            [
                "--online",
                "--questions",
                str(SET_V2),
                "--freeze-record",
                str(FREEZE_V2),
                "--url",
                url,
                "--max-usd",
                cap,
                "--report",
                str(tmp_path / "r.json"),
            ]
        )
    assert not (tmp_path / "r.json").exists()


@pytest.mark.asyncio
async def test_the_rendered_block_names_its_sources_and_every_table(tmp_path: Path) -> None:
    from src.eval.live_render import BEGIN_MARKER, END_MARKER, render, rendered_block

    api = api_world(tmp_path, corpus_scenario())
    questions = [{"id": "R01", "question_type": "fact", "question": "How are functions named?"}]
    async with api.running(), live_server(api.app) as url:
        result = await run_live(url, questions, max_usd=1.0)
    live = {
        **{k: v for k, v in result.items() if k != "turns"},
        "questions": {"sha256": "ab" * 32},
        "summary": summarize(result["turns"]),
        "turns": result["turns"],
    }
    path = tmp_path / "m8-live.json"
    path.write_text(
        json.dumps(
            {
                "run": {"url": "https://svc.test"},
                "turns": [
                    m8_turn("seq-1", "2026-10-28T10:00:00+00:00", 5.0),
                    m8_turn("par-1", "2026-10-28T10:01:00+00:00", 5.0),
                    m8_turn("par-2", "2026-10-28T10:01:01+00:00", 5.0),
                ],
            }
        )
    )
    records = json.loads(json.dumps(records_summary([path])))
    text = render(json.loads(json.dumps(live)), "live.json", records, "records.json")
    assert text.startswith(BEGIN_MARKER) and text.rstrip().endswith(END_MARKER)
    for label in (
        "Time to first token, client (s)",
        "Time to first token, server (s)",
        "Retrieval (ms)",
        "LLM calls (s)",
        "Share of the summed server time of 1 turns",
        "Ten concurrent turns",
        "Cost per query on the deployed service",
        "Routing in live turns",
        "Rules that never fired live: ",
        "Cold start (minimum instances 0",
        "Held-out suite B on the deployed service",
        "Tavily calls in 1 turns: none.",
    ):
        assert label in text, label
    assert rendered_block("intro\n" + text + "after\n") == ("live.json", "records.json", text)


def test_held_out_and_cold_reports_get_their_own_groups(tmp_path: Path) -> None:
    trace = sample_trace()
    heldout = {
        "target_url": "https://svc.test",
        "suite_id": "suite-b",
        "spend_usd": {"turns": 0.024},
        "cases": [
            {
                "id": "B01",
                "category": "corpus",
                "records": [
                    {
                        "turn": 1,
                        "first_token_s": 9.0,
                        "done_s": 10.0,
                        "agents": ["research"],
                        "done": {"status": "completed", "elapsed_ms": 10000.0},
                        "trace_events": trace,
                    }
                ],
            }
        ],
    }
    cold = {
        "run": {"url": "https://svc.test", "groups": ["cold"]},
        "extra": {"cold_samples": [{"key": "c1", "path": "post-first", "ttfb_s": 9.0}]},
        "turns": [
            m8_turn("c1", "2026-10-28T10:00:00+00:00", 30.0),
            m8_turn("c2", "2026-10-28T10:00:01+00:00", 30.0),
        ],
    }
    paths = [tmp_path / "heldout.json", tmp_path / "cold.json"]
    paths[0].write_text(json.dumps(heldout))
    paths[1].write_text(json.dumps(cold))
    summary = records_summary(paths)
    assert summary["heldout"]["completed"] == 1
    assert summary["heldout"]["latency"]["retrieval_ms"]["p50"] == 300.0
    assert summary["heldout"]["latency"]["server_ttft_ms"]["p50"] == 8510.0
    assert summary["heldout"]["by_group"]["corpus"]["n"] == 1
    # Cold samples are never read as concurrent, even when their intervals overlap.
    assert summary["cold"]["completed"] == 2 and summary["concurrent"]["completed"] == 0
    assert summary["sources"][1]["cold_samples"][0]["path"] == "post-first"
    assert summary["sources"][0]["server_usd"] == 0.024
