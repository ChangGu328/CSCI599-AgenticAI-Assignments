"""Whole-document tools (`get_document`, `list_documents`) and the license disclosure for
PEPs whose text is excluded from the index (ADR 0012). The sample corpus excludes PEP 4."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents.tools import TOOLS, GetDocumentArgs, ListDocumentsArgs, SearchCorpusArgs
from src.rag.documents import DocumentError


def test_get_document_returns_every_chunk_in_order(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    document = world.deps.tools.documents.get_document(1)
    assert document.info.title == "Indentation Guide" and document.info.in_text_corpus
    ids = [chunk.chunk_id for chunk in document.chunks]
    assert ids == sorted(ids) and all(i.startswith("pep-0001#") for i in ids)
    assert "four spaces" in document.text


def test_excluded_and_missing_peps(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    excluded = world.deps.tools.documents.get_document(4)
    assert excluded.chunks == ()
    notice = excluded.info.excluded_notice()
    assert notice and "not in the local licensed corpus" in notice and "PEP 4" in notice
    # ADR 0027: the notice limits only the local corpus; web reading stays allowed.
    assert "cannot be quoted" not in notice and "web source" in notice
    with pytest.raises(DocumentError, match="does not exist"):
        world.deps.tools.documents.get_document(77)


def test_list_documents_filters_with_bound_parameters(tmp_path: Path) -> None:
    store = make_world(tmp_path, Scenario()).deps.tools.documents
    rows, total = store.list_documents(status="final")
    assert total == 4 and [r.number for r in rows] == [1, 2, 3, 4]
    rows, total = store.list_documents(title_contains="wheel")
    assert [r.number for r in rows] == [3]
    rows, total = store.list_documents(title_contains="%' OR 1=1 --")
    assert total == 0
    rows, total = store.list_documents(author_contains="Grace", limit=2)
    assert total == 4 and len(rows) == 2
    rows, total = store.list_documents(topic="Typing")
    assert [r.number for r in rows] == [2]


@pytest.mark.asyncio
async def test_tools_report_metadata_only_peps(tmp_path: Path) -> None:
    deps = make_world(tmp_path, Scenario()).deps.tools
    out = await TOOLS["get_document"].run(GetDocumentArgs(pep_number=4), deps, "summary")
    assert out.status == "empty" and "not in the local licensed corpus" in out.summary
    assert out.chunks == []
    out = await TOOLS["search_corpus"].run(
        SearchCorpusArgs(query="restricted", pep_numbers=[4]), deps, "research"
    )
    assert any("not in the local licensed corpus" in n for n in out.notices)
    assert out.chunks == []
    out = await TOOLS["list_documents"].run(ListDocumentsArgs(), deps, "summary")
    assert "PEP 4: Restricted Document" in out.summary
    assert "text not in the local licensed corpus" in out.summary


@pytest.mark.asyncio
async def test_research_turn_discloses_a_metadata_only_pep(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "What does PEP 4 say?"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[tool_call("search_corpus", query="PEP 4", pep_numbers=[4])],
                ),
                "PEP 4 exists, but only its header facts are available.",
            ],
            "finalize": ["PEP 4 exists, but its text is not in the local licensed corpus."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("What does PEP 4 say?")
    assert "not in the local licensed corpus" in result.answer  # the Notes section
    notices = result.state["agent_results"][0]["notices"]
    assert any("PEP 4" in n for n in notices)
    research_prompt = str(scenario.seen["research"][1][1].content)
    assert "not in the local licensed corpus" in research_prompt
