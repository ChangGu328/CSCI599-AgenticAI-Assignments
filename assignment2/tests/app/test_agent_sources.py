"""T-RAG-08 (RAG-10, ADR 0024): turn-wide source markers and the citation check for
`[S#]` and `[W#]`, also supporting RAG-04 and RAG-06.

Every kept marker maps to a source read in the turn. An invalid marker is removed from
the streamed and stored answer and listed in a `citation_check` trace event, which also
completes RAG-04's "removed and traced" clause in the running system."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents.sources import MarkerStreamFilter, SourceRegistry, check_markers
from src.mcp import WebResult
from src.rag.citations import NOT_IN_SOURCES, check_citations
from src.rag.retriever import RetrievedChunk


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
    reg.add_chunk(chunk(1), agent="research", tool="search_corpus")
    reg.add_chunk(chunk(2), agent="research", tool="search_corpus")
    reg.add_web(
        WebResult(url="https://a.example/x", title="A", content="a"),
        agent="research",
        tool="tavily_search",
    )
    return reg


def test_markers_are_turn_wide_and_deduplicated() -> None:
    reg = registry()
    again = reg.add_chunk(chunk(1), agent="summary", tool="get_document")
    assert again.marker == "S1"
    longer = reg.add_web(
        WebResult(url="https://a.example/x", title="A", content="a much longer page"),
        agent="research",
        tool="tavily_extract",
    )
    assert longer.marker == "W1" and longer.text == "a much longer page"
    assert [e.marker for e in reg.entries] == ["S1", "S2", "W1"]
    restored = SourceRegistry([e.as_state() for e in reg.entries])
    restored.add_chunk(chunk(3), agent="summary", tool="get_document")
    assert [e.marker for e in restored.new_entries()] == ["S3"]


def test_render_uses_m2_source_blocks_and_web_blocks() -> None:
    text = registry().render()
    assert '<source id="S1" chunk_id="pep-0001#s01-c01" pep="1"' in text
    assert '<source id="S2" chunk_id="pep-0002#s01-c01" pep="2"' in text
    assert '<web id="W1" url="https://a.example/x" title="A">' in text


def test_check_keeps_valid_and_removes_invalid_markers() -> None:
    result = check_markers("One [S1]. Two [S2, W1]. Bad [S7][W3]. Mixed [S1; W9].", registry())
    assert result.answer == "One [S1]. Two [S2][W1]. Bad. Mixed [S1]."
    assert result.markers == ["S1", "S2", "W1"]
    assert result.invalid_markers == ["S7", "W3", "W9"]
    assert result.status == "cited"
    citations = result.citations(registry())
    assert [c["marker"] for c in citations] == ["S1", "S2", "W1"]
    assert citations[0]["chunk_id"] == "pep-0001#s01-c01"
    assert citations[2]["url"] == "https://a.example/x" and citations[2]["source_kind"] == "web"


def test_statuses() -> None:
    assert check_markers("No markers here.", registry()).status == "uncited"
    assert check_markers(NOT_IN_SOURCES, registry()).status == "not_in_sources"


def test_corpus_markers_agree_with_the_m2_post_check() -> None:
    chunks = [chunk(1), chunk(2)]
    reg = SourceRegistry()
    for item in chunks:
        reg.add_chunk(item, agent="research", tool="search_corpus")
    for text in ("A [S1]. B [S2, S3]. C [S0].", "x [S2][S2] y", "none", "[S1;S2]"):
        ours = check_markers(text, reg)
        theirs = check_citations(text, chunks)
        assert ours.answer == theirs.answer
        assert ours.invalid_markers == theirs.invalid_markers
        assert ours.markers == [c.marker for c in theirs.citations]


def test_stream_filter_holds_partial_markers_and_drops_invalid_ones() -> None:
    stream = MarkerStreamFilter(registry())
    pieces = ["Four spaces [", "S1", ", W", "1] and [S", "9] done [W", "2"]
    out = "".join(stream.feed(piece) for piece in pieces) + stream.flush()
    # A group still open at the end ("[W2") is checked like a closed one (ADR 0029):
    # W2 names no source, so it is removed and listed, and the space before it is not
    # streamed either (ADR 0031, L2).
    assert out == "Four spaces [S1][W1] and  done"
    assert stream.invalid_markers == ["S9", "W2"]
    assert stream.result().markers == ["S1", "W1"]


@pytest.mark.asyncio
async def test_invalid_markers_are_removed_and_traced(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="indentation")]),
                "Four spaces [S1]. Invented [S42].",
            ],
            "finalize": ["Use four spaces [S1]. Also [W5] and [S1, S77]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    checks = {e["stage"]: e for e in result.of_type("citation_check")}
    assert checks["agent"]["invalid_markers"] == ["S42"]
    assert checks["final"]["invalid_markers"] == ["W5", "S77"]
    assert checks["final"]["markers"] == ["S1"]
    assert "[S42]" not in result.state["agent_results"][0]["answer"]
    # Streamed text cannot take back the space already sent before a removed marker.
    assert result.answer == "Use four spaces [S1]. Also  and [S1]."
    assert result.tokens == result.answer
    assert [c["marker"] for c in result.state["citations"]] == ["S1"]
    streamed = [i for i in result.items if i.get("kind") == "citation"]
    assert [c["chunk_id"] for c in streamed] == [result.state["citations"][0]["chunk_id"]]
