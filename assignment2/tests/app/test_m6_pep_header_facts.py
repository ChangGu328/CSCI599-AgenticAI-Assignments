"""Held-out suite A causes A04-c2 and A08-c1 (owner decision of 2026-10-28T05:31:18Z):
answers and summaries carry a PEP's key header facts, such as the Python version it
targets.

Run 1 of suite A (M6) found a PEP 572 summary without "Python 3.8" and a PEP 498
answer without "Python 3.6". The PEP text chunks rarely repeat the Python-Version
header, and at 02d9a38 no tool gave the agents that fact: get_document reported the
status, type, and created date only, and search_corpus reported no header facts at
all. Now the metadata database's Python versions reach `DocumentInfo`, every
corpus tool reports the header facts of the PEPs it returns, and the Research,
Summary, and final-answer prompts ask for them. The sample corpus's PEP 2 has
Python-Version 3.5. Labeled doubles only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents.prompts import RESEARCH_PROMPT, SUMMARY_PROMPT
from src.graph.finalize import FINALIZE_PROMPT
from src.rag.documents import DocumentStore


def store(tmp_path: Path) -> DocumentStore:
    world = make_world(tmp_path, Scenario())
    return world.deps.tools.documents


def test_the_metadata_lookup_carries_the_python_versions(tmp_path: Path) -> None:
    documents = store(tmp_path)
    info = documents.info([1, 2])
    assert info[2].python_versions == ("3.5",)
    assert info[1].python_versions == ()
    assert "Python-Version 3.5" in info[2].facts()
    assert "Python-Version" not in info[1].facts()
    rows, _ = documents.list_documents(title_contains="Async")
    assert [r.python_versions for r in rows] == [("3.5",)]


def prompt_text(scenario: Scenario, role: str) -> str:
    return "\n".join(str(m.content) for call in scenario.seen.get(role, []) for m in call)


@pytest.mark.asyncio
async def test_a_corpus_search_reports_the_header_facts_to_the_research_agent(
    tmp_path: Path,
) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "async"), route("finish")],
            "research": [
                AIMessage(
                    content="", tool_calls=[tool_call("search_corpus", "s1", query="coroutines")]
                ),
                "Native coroutines use async def [S1].",
            ],
            "finalize": ["Native coroutines use async def [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How are coroutines declared?")
    assert result.of_type("rag_retrieval")[0]["status"] == "ok"
    seen = prompt_text(scenario, "research")
    assert "Header facts of these PEPs (metadata database)" in seen
    assert "PEP 2 (Async Await Syntax)" in seen and "Python-Version 3.5" in seen


@pytest.mark.asyncio
async def test_get_document_and_list_documents_report_the_python_version(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", "PEP 2"), route("finish")],
            "summary": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("list_documents", "l1", title_contains="Async"),
                        tool_call("get_document", "g1", pep_number=2),
                    ],
                ),
                "PEP 2, Final, targets Python 3.5 [S1].",
            ],
            "finalize": ["PEP 2, Final, targets Python 3.5 [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("Summarize PEP 2.")
    seen = prompt_text(scenario, "summary")
    assert "get_document read PEP 2 (Async Await Syntax)" in seen
    assert "Python-Version 3.5" in seen, "get_document reports it"
    assert "| created" in seen and "| Python 3.5" in seen, "list_documents reports it"


def test_the_prompts_ask_for_the_header_facts() -> None:
    assert "Python-Version" in RESEARCH_PROMPT and "header facts" in RESEARCH_PROMPT
    assert "Python-Version" in SUMMARY_PROMPT and "get_document reports" in SUMMARY_PROMPT
    assert "the Python version it" in FINALIZE_PROMPT and "header" in FINALIZE_PROMPT
