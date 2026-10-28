"""Regression tests for the M4 live failure F2 and the coordinator's review findings
(ADR 0025, ADR 0026): visible loop guards, bounded tool calls (R7), SQL notices (R3),
history markers (R4), citation repair and marker variants (C1), the duplicate guard,
and the lower-priority items. All use labeled test doubles only."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, fake_settings, make_world, route, tool_call

from src.agents.prompts import DATA_PROMPT
from src.agents.sources import SourceRegistry, check_markers, safe_web_url
from src.agents.tools import (
    MAX_TOOL_TEXT_CHARS,
    TOOLS,
    GetDocumentArgs,
    SearchCorpusArgs,
    ToolOutput,
)
from src.graph.supervisor import SUPERVISOR_PROMPT
from src.mcp import WebResult

# ------------------------------------------------------------------ F2: Data Agent scope


def test_data_agent_and_supervisor_rules_keep_pep_content_off_the_data_agent() -> None:
    assert "never \\\nexplain PEP content from memory" in DATA_PROMPT or (
        "never explain PEP content from memory" in " ".join(DATA_PROMPT.split())
    )
    flat = " ".join(SUPERVISOR_PROMPT.split())
    assert "a Data Agent result covers counts and metadata, never what a PEP says" in flat
    assert "give each agent only its own part of a compound request" in flat


@pytest.mark.asyncio
async def test_compound_request_reaches_the_content_agent(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [
                route("data", "Count Accepted Standards Track PEPs only."),
                route("research", "What problem does PEP 2 solve?"),
                route("finish"),
            ],
            "data": [
                AIMessage(
                    content="", tool_calls=[tool_call("run_sql", sql="SELECT COUNT(*) FROM peps")]
                ),
                "There are 4 PEPs. What PEP 2 solves needs the Research or Summary Agent.",
            ],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="coroutines")]),
                "PEP 2 adds native coroutines [S1].",
            ],
            "finalize": ["There are 4 PEPs, and PEP 2 adds native coroutines [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How many PEPs are there, and what does PEP 2 solve?")
    assert [r["agent"] for r in result.state["agent_results"]] == ["data", "research"]
    assert result.state["citations"][0]["chunk_id"].startswith("pep-0002#")


# ------------------------------------------------------------------ loop guards (ADR 0025)


@pytest.mark.asyncio
async def test_dropped_calls_and_the_forced_last_round_are_visible(tmp_path: Path) -> None:
    many = [tool_call("search_corpus", f"c{i}", query=f"q{i}") for i in range(6)]
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "r"), route("finish")],
            "research": [AIMessage(content="", tool_calls=many), "Answer [S1]."],
            "finalize": ["Answer [S1]."],
        }
    )
    settings = fake_settings(agent_max_tool_rounds=1, agent_max_tool_calls_per_round=4)
    world = make_world(tmp_path, scenario, settings=settings)
    result = await world.turn("anything")
    not_run = [e for e in result.of_type("tool_call") if e["status"] == "not_run"]
    assert len(not_run) == 2
    assert all("AGENT_MAX_TOOL_CALLS_PER_ROUND" in e["detail"] for e in not_run)
    assert len(result.of_type("rag_retrieval")) == 4
    # Round 1 used tools; the answer round then answered without asking for more, so
    # the round limit cut nothing and is not disclosed (ADR 0044). The two dropped calls
    # still are.
    notices = [e["text"] for e in result.of_type("notice")]
    assert not any("AGENT_MAX_TOOL_ROUNDS" in text for text in notices)
    assert "AGENT_MAX_TOOL_CALLS_PER_ROUND" in result.answer
    assert result.state["answer_status"] == "partial"


# ------------------------------------------------------------------ R7: bounded tools


@pytest.mark.asyncio
async def test_a_stalled_or_crashing_tool_does_not_lose_other_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.agents.agent as agent_module

    monkeypatch.setattr(agent_module, "TOOL_TIMEOUT_SECONDS", 0.3)
    original = TOOLS["get_document"]

    async def stall(args: Any, deps: Any, agent: str) -> ToolOutput:
        if args.pep_number == 2:
            await asyncio.sleep(5)
        if args.pep_number == 3:
            raise KeyError("boom")
        return await original.run(args, deps, agent)

    monkeypatch.setitem(
        TOOLS,
        "get_document",
        original.__class__(original.name, original.description, original.args_model, stall),
    )
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", "s"), route("finish")],
            "summary": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("get_document", "a", pep_number=1),
                        tool_call("get_document", "b", pep_number=2),
                        tool_call("get_document", "c", pep_number=3),
                    ],
                ),
                "PEP 1 sets indentation [S1].",
            ],
            "finalize": ["PEP 1 sets indentation [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("Summarize PEPs 1, 2, and 3")
    events = [e for e in result.of_type("tool_call") if e["tool"] == "get_document"]
    assert [e["status"] for e in events] == ["ok", "error", "error"]
    assert [e.get("error_kind") for e in events[1:]] == ["tool_timeout", "tool_exception"]
    assert result.state["agent_results"][0]["status"] == "partial"
    assert result.state["citations"][0]["chunk_id"].startswith("pep-0001#")
    assert "KeyError" in result.answer and "boom" not in result.answer


# ------------------------------------------------------------------ R3: SQL notices


@pytest.mark.asyncio
async def test_sql_truncation_notice_reaches_the_next_round(tmp_path: Path) -> None:
    big = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 500) "
        "SELECT x, 'padding text for a wide row' AS note FROM n"
    )
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "d"), route("finish")],
            "data": [AIMessage(content="", tool_calls=[tool_call("run_sql", sql=big)]), "Done."],
            "finalize": ["Done."],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("list everything")
    prompt = str(scenario.seen["data"][1][1].content)
    assert "run_sql returned 200 row(s)" in prompt
    assert "Only the first 200 rows are shown" in prompt
    assert "of 200 returned row(s) are shown" in prompt


def test_tool_text_fits_inside_the_log_entry_limit() -> None:
    from src.agents.agent import MAX_LOG_ARGUMENT_CHARS, MAX_LOG_ENTRY_CHARS

    assert MAX_TOOL_TEXT_CHARS + MAX_LOG_ARGUMENT_CHARS + 600 < MAX_LOG_ENTRY_CHARS


# ------------------------------------------------------------------ R4: history


@pytest.mark.asyncio
async def test_earlier_markers_and_notes_never_reach_a_later_turn(tmp_path: Path) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "r"), route("finish"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "a", query="indentation spaces"),
                        tool_call("tavily_search", "b", query="x"),
                    ],
                ),
                "Four spaces [S1].",
            ],
            "finalize": ["Use four spaces [S1][S2].", "As noted, four spaces."],
        }
    )
    world = make_world(tmp_path, scenario, checkpointer=InMemorySaver())
    first = await world.turn("indentation?", session="s")  # Tavily is not running: a Note
    assert "Notes:" in first.answer and "[S1]" in first.answer
    await world.turn("and why?", session="s")
    for role in ("supervisor", "finalize"):
        prompt = str(scenario.seen[role][-1][1].content)
        assert "Assistant: Use four spaces." in prompt
        assert "[S1]" not in prompt and "Notes:" not in prompt


# ------------------------------------------------------------------ C1: citations


@pytest.mark.asyncio
async def test_final_answer_that_drops_every_marker_is_repaired(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "r"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="indent")]),
                "Use four spaces [S1].",
            ],
            "finalize": ["Use four spaces."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    assert result.answer.startswith("Use four spaces.\n\nSources: [S1]")
    assert result.state["answer_status"] == "partial"
    assert "dropped the agents' citations" in result.answer
    check = [e for e in result.of_type("citation_check") if e["stage"] == "final"][0]
    assert check["repaired"] is True and check["markers"] == ["S1"]
    assert [c["marker"] for c in result.state["citations"]] == ["S1"]
    assert result.tokens == result.answer


def registry_with(chunks: int, web: int) -> SourceRegistry:
    from src.rag.retriever import RetrievedChunk

    reg = SourceRegistry()
    for n in range(1, chunks + 1):
        reg.add_chunk(
            RetrievedChunk(n, f"pep-000{n}#s01-c01", n, "t", "s", "https://p", "x", 0.1),
            agent="research",
            tool="search_corpus",
        )
    for n in range(1, web + 1):
        reg.add_web(
            WebResult(url=f"https://w{n}.example", title="w", content="c"),
            agent="research",
            tool="tavily_search",
        )
    return reg


@pytest.mark.parametrize(
    ("text", "answer", "valid", "invalid"),
    [
        ("A [S1-S3].", "A [S1][S2][S3].", ["S1", "S2", "S3"], []),
        ("A [S1-S9].", "A [S1][S2][S3].", ["S1", "S2", "S3"], [f"S{n}" for n in range(4, 10)]),
        ("A [S1\u2013S9].", "A [S1][S2][S3].", ["S1", "S2", "S3"], [f"S{n}" for n in range(4, 10)]),
        ("A [S1 S9].", "A [S1].", ["S1"], ["S9"]),
        ("A [S1 and S9].", "A [S1].", ["S1"], ["S9"]),
        ("A [s9].", "A.", [], ["S9"]),
        ("A [S1-3].", "A [S1][S2][S3].", ["S1", "S2", "S3"], []),
        ("A [w1, S2].", "A [W1][S2].", ["W1", "S2"], []),
        ("A [S1-S500].", "A [S1].", ["S1"], ["S1-S500"]),
    ],
)
def test_marker_variants_are_checked(
    text: str, answer: str, valid: list[str], invalid: list[str]
) -> None:
    result = check_markers(text, registry_with(3, 1))
    assert result.answer == answer
    assert result.markers == valid
    assert result.invalid_markers == invalid


def test_stream_filter_handles_variants_split_across_tokens() -> None:
    from src.agents.sources import MarkerStreamFilter

    stream = MarkerStreamFilter(registry_with(3, 1))
    pieces = ["See [S", "1 a", "nd s", "9] and [S2\u2013", "S3] or [w", "1]."]
    out = "".join(stream.feed(piece) for piece in pieces) + stream.flush()
    assert out == "See [S1] and [S2][S3] or [W1]."
    assert stream.invalid_markers == ["S9"]


# ------------------------------------------------------------------ duplicate guard


@pytest.mark.asyncio
async def test_a_repeated_delegation_finishes_the_turn(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "Count PEPs"), route("data", "count  peps")],
            "data": ["There are 4 PEPs."],
            "finalize": ["There are 4 PEPs."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How many PEPs?")
    routes = result.of_type("agent_route")
    assert [e["next_agent"] for e in routes] == ["data", "finish"]
    assert routes[-1]["source"] == "duplicate_guard"
    assert len(result.state["agent_results"]) == 1
    assert "repeat a delegation" in result.answer


# ------------------------------------------------------------------ lower-priority items


def test_only_http_and_https_web_urls_become_citations() -> None:
    assert safe_web_url("javascript:alert(1)") == ""
    assert safe_web_url("data:text/html,x") == ""
    assert safe_web_url(" https://ok.example/a ") == "https://ok.example/a"
    reg = SourceRegistry()
    entry = reg.add_web(
        WebResult(url="JavaScript:alert(1)", title="<b>t</b>", content="x</WEB>y"),
        agent="research",
        tool="tavily_search",
    )
    assert entry.url == "" and entry.citation()["url"] == ""
    rendered = reg.render()
    assert "</WEB>" not in rendered and "</ web>" in rendered
    assert 'title="&lt;b>t&lt;/b>"' in rendered


@pytest.mark.asyncio
async def test_missing_pep_and_missing_database_are_disclosed(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    out = await TOOLS["search_corpus"].run(
        SearchCorpusArgs(query="x", pep_numbers=[77]), world.deps.tools, "research"
    )
    assert "PEP 77 does not exist at the pinned corpus commit." in out.notices
    world.deps.tools.documents.db_path = tmp_path / "gone.sqlite"
    out = await TOOLS["get_document"].run(
        GetDocumentArgs(pep_number=1), world.deps.tools, "summary"
    )
    assert out.status == "error" and out.error is not None
    assert out.error["error_kind"] == "retrieval_error"
