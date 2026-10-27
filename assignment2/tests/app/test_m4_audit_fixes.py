"""Fixes from the M4 completion audit (ADR 0029).

- T-RAG-08 (RAG-10, RAG-04): invalid markers stay traced across a citation repair
  (D1); a long marker group, a marker left open at the end, and an attempt
  discarded by a provider fallback are checked and traced (D2).
- Loop guards (REL-03; ADR 0025, ADR 0029): a call dropped by the per-round limit
  gets a `not_run` event and a Notes line (D3); a call with invalid arguments or to
  a tool the agent does not have becomes an agent error and a Notes line.
- T-ORCH-05: a failure outside the agent loop, or an exception in finalize that is
  not a provider failure, is captured, and the turn still answers.
- T-MCP-04 (M4 part): the `mcp_discovery` event reports the discovery itself; a 401
  inside a successful tool result degrades a full graph turn with a notice; a
  transport drop after discovery opens the breaker, and the next call after the
  delay discovers again; Tavily alone makes the overall dependency status degraded.
- The live-check tool keeps full answers, records the commit at the start of a run,
  and refuses to combine reports that ran the same query.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage
from pydantic import SecretStr
from test_graph_doubles import (
    FakeTavilyServer,
    Scenario,
    fake_settings,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)
from test_live_check import queries, write_reports

from src.agents.sources import MarkerStreamFilter, SourceRegistry, check_markers
from src.config import Settings
from src.graph import dependency_status, live_check
from src.mcp import TavilyMCP, WebResult
from src.rag.retriever import RetrievedChunk

PROVIDERS = ("openai", "anthropic", "google")


def chunk(n: int) -> RetrievedChunk:
    return RetrievedChunk(
        rank=n,
        chunk_id=f"pep-000{n}#s01-c01",
        pep_number=n,
        title=f"PEP {n}",
        section_path="Body",
        url=f"https://peps.python.org/pep-000{n}/#body",
        text=f"Text of PEP {n}.",
        distance=0.2,
    )


def registry() -> SourceRegistry:
    reg = SourceRegistry()
    for n in (1, 2, 3):
        reg.add_chunk(chunk(n), agent="research", tool="search_corpus")
    reg.add_web(
        WebResult(url="https://a.example/x", title="A", content="a"),
        agent="research",
        tool="tavily_search",
    )
    return reg


def streamed(text: str, pieces: int = 1) -> tuple[str, MarkerStreamFilter]:
    """Stream `text` through a filter in pieces of `pieces` characters."""
    stream = MarkerStreamFilter(registry())
    out = "".join(stream.feed(text[i : i + pieces]) for i in range(0, len(text), pieces))
    return out + stream.flush(), stream


def research_scenario(finalize: list[Any], **extra: Any) -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="indentation")]),
                "Use four spaces [S1].",
            ],
            "finalize": finalize,
        },
        **extra,
    )


def final_check(result: Any) -> dict[str, Any]:
    return next(e for e in result.of_type("citation_check") if e["stage"] == "final")


# ------------------------------------------------------------------ D1: repair


@pytest.mark.asyncio
async def test_repair_keeps_the_invalid_markers_of_the_final_answer(tmp_path: Path) -> None:
    world = make_world(
        tmp_path, research_scenario(["Use four spaces [S8]. Tabs are discouraged [W4]."])
    )
    result = await world.turn("How do I indent?")
    check = final_check(result)
    assert check["repaired"] is True
    assert check["markers"] == ["S1"]
    assert check["invalid_markers"] == ["S8", "W4"]
    assert "[S8]" not in result.answer and "[W4]" not in result.answer
    assert "Sources: [S1]" in result.answer
    assert result.tokens == result.answer


# ------------------------------------------------------------------ D2: stream filter


@pytest.mark.parametrize("pieces", [1, 3, 7])
def test_a_long_marker_group_is_held_until_it_closes(pieces: int) -> None:
    group = "[" + ", ".join(f"S{n}" for n in range(1, 20)) + "]"
    assert len(group) > 48
    text = f"Many sources {group} end."
    out, stream = streamed(text, pieces)
    expected = check_markers(text, registry())
    assert out == expected.answer == "Many sources [S1][S2][S3] end."
    assert stream.invalid_markers == expected.invalid_markers == [f"S{n}" for n in range(4, 20)]


def test_a_long_group_of_invalid_markers_never_reaches_the_stream() -> None:
    group = "[" + "; ".join(f"W{n}" for n in range(10, 30)) + "]"
    out, stream = streamed(f"Bad {group} end.", 2)
    assert "W1" not in out and "[" not in out
    assert stream.invalid_markers == [f"W{n}" for n in range(10, 30)]


def test_text_that_cannot_be_a_marker_group_keeps_the_hold_limit() -> None:
    stream = MarkerStreamFilter(registry())
    assert stream.feed("[" + "1, " * 30) != ""  # released before any "]" arrives


@pytest.mark.parametrize(
    ("tail", "kept", "invalid"),
    [
        ("[W1", " [W1]", []),
        ("[W7", "", ["W7"]),
        ("[S1, S9", " [S1]", ["S9"]),
        ("[s2 ", " [S2]", []),
        ("[S1-S3", " [S1][S2][S3]", []),
    ],
)
def test_a_marker_left_open_at_the_end_is_checked(tail: str, kept: str, invalid: list[str]) -> None:
    text = f"Answer{' ' if tail else ''}{tail}"
    checked = check_markers(text, registry())
    out, stream = streamed(text, 2)
    assert checked.answer == f"Answer{kept}"
    assert out.strip() == checked.answer
    assert checked.invalid_markers == invalid == stream.invalid_markers


@pytest.mark.parametrize("text", ["Bracket [S3 bucket] text.", "See [W3C] specs.", "A [S1 b c"])
def test_an_unclosed_bracket_in_the_text_is_not_a_marker(text: str) -> None:
    out, stream = streamed(text, 2)
    checked = check_markers(text, registry())
    assert checked.answer == text and out == text
    assert checked.invalid_markers == [] == stream.invalid_markers


@pytest.mark.asyncio
async def test_invalid_markers_of_a_discarded_attempt_are_traced(tmp_path: Path) -> None:
    # The first finalize provider streams three words (one an invalid marker), then fails.
    scenario = research_scenario(
        ["Partial [S9] answer that fails.", "Use four spaces [S1]."],
        stream_failures={("openai", "finalize"): 3},
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    resets = [i for i in result.items if i.get("kind") == "token_reset"]
    assert len(resets) == 1
    check = final_check(result)
    assert check["discarded_invalid_markers"] == ["S9"]
    assert check["invalid_markers"] == [] and check["markers"] == ["S1"]
    assert result.answer == "Use four spaces [S1]."
    assert result.tokens == result.answer


@pytest.mark.asyncio
async def test_a_failed_finalize_keeps_the_discarded_invalid_markers(tmp_path: Path) -> None:
    scenario = research_scenario(
        ["Partial [S9] answer that fails."],
        stream_failures={(p, "finalize"): 3 for p in PROVIDERS},
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    assert result.state["answer_status"] == "fallback"
    check = final_check(result)
    assert check["discarded_invalid_markers"] and set(check["discarded_invalid_markers"]) == {"S9"}
    assert "The final answer step was unavailable" in result.answer
    assert result.tokens == result.answer


# ------------------------------------------------------------------ D3: dropped calls


@pytest.mark.asyncio
async def test_calls_over_the_per_round_limit_get_a_notes_line(tmp_path: Path) -> None:
    calls = [tool_call("search_corpus", f"c{n}", query=f"indentation {n}") for n in range(6)]
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [AIMessage(content="", tool_calls=calls), "Use four spaces [S1]."],
            "finalize": ["Use four spaces [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    dropped = [e for e in result.of_type("tool_call") if e["status"] == "not_run"]
    assert len(dropped) == 2
    assert all("AGENT_MAX_TOOL_CALLS_PER_ROUND" in e["detail"] for e in dropped)
    notice = (
        "The Research Agent asked for 6 tool calls in round 1; 2 beyond the limit of 4 per "
        "round (AGENT_MAX_TOOL_CALLS_PER_ROUND) were not run: search_corpus, search_corpus."
    )
    assert [e["text"] for e in result.of_type("notice")] == [notice]
    assert f"Notes:\n- {notice}" in result.answer
    # A loop guard working as designed is a notice, not an agent error.
    assert result.state["agent_errors"] == []
    assert result.of_type("turn_end")[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_invalid_and_unbound_tool_calls_are_errors_with_notes(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "a", pep_numbers="eight"),
                        tool_call("run_sql", "b", sql="SELECT 1"),
                        tool_call("search_corpus", "c", query="indentation"),
                    ],
                ),
                "Use four spaces [S1].",
            ],
            "finalize": ["Use four spaces [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    not_run = [e for e in result.of_type("tool_call") if e["status"] == "not_run"]
    assert [e["tool"] for e in not_run] == ["search_corpus", "run_sql"]
    errors = [e for e in result.state["agent_errors"] if e["error_kind"] == "tool_not_run"]
    assert [e["tool"] for e in errors] == ["search_corpus", "run_sql"]
    assert len([e for e in result.of_type("agent_error") if e["error_kind"] == "tool_not_run"]) == 2
    assert "The Research Agent did not run a search_corpus call: invalid arguments" in result.answer
    assert (
        "The Research Agent did not run a run_sql call: this tool is not available to this agent."
        in result.answer
    )
    assert result.state["agent_results"][0]["status"] == "partial"
    assert result.state["agent_results"][0]["tools_used"] == ["search_corpus"]


# ------------------------------------------------------------------ T-ORCH-05 guards


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["history_text", "agent_result"])
async def test_a_worker_failure_outside_the_agent_loop_is_captured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    import src.graph.workers as workers

    def crash(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("scripted setup crash")

    monkeypatch.setattr(workers, target, crash)
    world = make_world(tmp_path, research_scenario(["Nothing to cite here."]))
    result = await world.turn("How do I indent?")
    record = result.state["agent_results"][0]
    assert record["status"] == "failed" and record["error"]["error_kind"] == "agent_exception"
    assert "RuntimeError" in record["error"]["detail"]
    assert "scripted setup crash" not in json.dumps(result.state["agent_errors"])
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert "Research Agent could not finish its work" in result.answer
    assert [e["status"] for e in result.of_type("node_end") if e["node"] == "research"] == [
        "failed"
    ]


@pytest.mark.asyncio
async def test_an_exception_in_finalize_falls_back_to_the_agent_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.graph.finalize as finalize

    def crash(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("scripted finalize crash")

    monkeypatch.setattr(finalize, "llm_call_record", crash)
    world = make_world(tmp_path, research_scenario(["Use four spaces [S1]."]))
    result = await world.turn("How do I indent?")
    assert result.state["answer_status"] == "fallback"
    assert "Use four spaces [S1]." in result.answer
    errors = [e for e in result.state["agent_errors"] if e["agent"] == "finalize"]
    assert [e["error_kind"] for e in errors] == ["finalize_exception"]
    assert "The final answer step could not finish its work" in result.answer
    assert "scripted finalize crash" not in result.answer
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.tokens == result.answer


# ------------------------------------------------------------------ T-MCP-04 (M4 part)


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "latest Python release"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("tavily_search", "w", query="latest Python release"),
                        tool_call("search_corpus", "c", query="release schedule"),
                    ],
                ),
                "From the corpus only: see the release PEPs [S1].",
            ],
            "finalize": ["From the corpus only: see the release PEPs [S1]."],
        }
    )


def healthy_settings(tmp_path: Path) -> Settings:
    # A placeholder embedding key and the sample index, so that only Tavily can make the
    # overall status degraded (no real key; the test doubles never call OpenAI).
    return fake_settings(
        openai_api_key=SecretStr("placeholder-for-health-only"),
        chroma_persist_dir=tmp_path / "index",
    )


@pytest.mark.asyncio
async def test_a_401_inside_a_result_degrades_a_full_turn_with_a_notice(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_scenario(), settings=healthy_settings(tmp_path))
    before = dependency_status(world.deps)
    assert before["status"] == "ok", before
    world.server.mode = "payload_401"
    async with world.running():
        result = await world.turn("What is the latest Python release?")
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.answer.startswith("From the corpus only")
    assert "Live web search (tavily_search) failed for the Research Agent" in result.answer
    # Discovery itself succeeded; the call then failed with the 401 inside its result.
    [discovery] = result.of_type("mcp_discovery")
    assert discovery["status"] == "ok" and discovery["error_kind"] is None
    assert discovery["tools"] == ["tavily_extract", "tavily_search"]
    [call] = result.of_type("mcp_tool_call")
    assert call["status"] == "error" and call["error_kind"] == "auth"
    after = dependency_status(world.deps)
    degraded = [name for name, c in after["components"].items() if c["status"] == "degraded"]
    assert degraded == ["tavily_mcp"] and after["status"] == "degraded"
    assert after["components"]["tavily_mcp"]["state"] == "unavailable"


@pytest.mark.asyncio
async def test_a_failed_discovery_is_reported_as_failed(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_scenario())
    world.server.mode = "auth"
    async with world.running():
        result = await world.turn("What is the latest Python release?")
    [discovery] = result.of_type("mcp_discovery")
    assert discovery["status"] == "failed" and discovery["error_kind"] == "auth"
    assert discovery["tools"] == []
    assert SECRET_FREE(discovery)


def SECRET_FREE(event: dict[str, Any]) -> bool:  # noqa: N802 - reads as a predicate
    from test_graph_doubles import SENTINEL

    return SENTINEL not in json.dumps(event)


@pytest.mark.asyncio
async def test_a_transport_drop_after_discovery_rediscovers_after_the_delay() -> None:
    server = FakeTavilyServer()
    dropped = {"on": False}
    now = {"t": 1000.0}

    def factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> httpx.AsyncClient:
        if dropped["on"]:
            return unreachable_factory(headers, timeout, auth)
        return server.client_factory(headers, timeout, auth)

    settings = fake_settings()
    async with server.running():
        client = TavilyMCP(settings, http_client_factory=factory, clock=lambda: now["t"])
        await client.discover()
        assert client.discovery_count == 1 and client.status()["state"] == "available"
        dropped["on"] = True
        outcomes = [await client.call("tavily_search", {"query": f"q{n}"}) for n in range(3)]
        assert [o.status for o in outcomes] == ["error", "error", "error"]
        assert {o.error_kind for o in outcomes} == {"connection"}
        assert client.status()["state"] == "unavailable"
        # Within the retry delay: no request and no rediscovery.
        blocked = await client.call("tavily_search", {"query": "blocked"})
        assert blocked.status == "unavailable" and client.discovery_count == 1
        dropped["on"] = False
        now["t"] += settings.tavily_retry_after_seconds + 1
        healed = await client.call("tavily_search", {"query": "healed"})
        assert healed.status == "ok" and healed.results
        assert client.discovery_count == 2
        assert client.last_discovery is not None and client.last_discovery["outcome"] == "ok"
        assert client.status()["state"] == "available"


# ------------------------------------------------------------------ live-check tool


def test_combine_refuses_a_query_that_ran_in_two_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = write_reports(tmp_path)
    again = json.loads(b.read_text())
    again["git_commit"] = "ccc"
    c = tmp_path / "greeting-again.json"
    c.write_text(json.dumps(again))
    monkeypatch.setattr(live_check, "_src_diff", lambda old, new: ([], ""))
    with pytest.raises(SystemExit, match="greeting ran in more than one report"):
        live_check.combine_reports([a, b, c])
    monkeypatch.setattr(live_check, "_git_head", lambda: "ddd")
    verdict = live_check.combine_reports([a, b])
    assert verdict["combined_at"]["git_commit"] == "ddd"


def test_content_keys_are_recorded_with_their_position() -> None:
    spec = {"content_keys_any": ["walrus", ":=", "absent"]}
    answer = "PEP 572 adds := (the Walrus operator)."
    assert live_check.content_key_matches(spec, answer) == [
        {"key": "walrus", "index": answer.lower().index("walrus")},
        {"key": ":=", "index": answer.index(":=")},
    ]


@pytest.mark.asyncio
async def test_a_report_records_the_commit_at_the_start_and_the_full_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    heads = iter(["start-commit", "end-commit"])
    long_answer = "Hello! " + "x" * 2000

    async def fake_run(
        graph: Any, deps: Any, query: str, session: str, budget: float | None = None
    ) -> Any:
        item = {
            "kind": "trace",
            "type": "llm_call",
            "total_cost_usd": 0.001,
            "attempts": [{"provider": "google", "outcome": "success"}],
        }
        turn_end = {"kind": "trace", "type": "turn_end", "status": "completed"}
        return {"final_answer": long_answer, "agent_results": []}, [item, turn_end], 1.0, 1.0

    monkeypatch.setattr(live_check, "run_one", fake_run)
    monkeypatch.setattr(live_check, "_git_head", lambda: next(heads))
    monkeypatch.setattr(live_check, "_git_dirty", lambda: False)
    report = await live_check.online_report(
        Settings.model_construct(), queries(), 0.01, only=["greeting"]
    )
    assert report["started"]["git_commit"] == "start-commit"
    assert report["git_commit"] == "start-commit"
    assert report["ended"]["git_commit"] == "end-commit"
    assert report["started"]["worktree_dirty"] is False
    assert report["turns"][0]["answer"] == long_answer
    assert any("Tavily credits" in line for line in report["limitations"])
