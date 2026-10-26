"""T-RAG-04: LCEL augmentation with numbered sources, chunk IDs, and the citation rule.

Uses the labeled `KeywordEmbeddings` and `RecordingChatModel` test doubles.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from langchain_core.prompt_values import ChatPromptValue
from langchain_core.runnables import RunnableSequence
from test_rag_doubles import KeywordEmbeddings, RecordingChatModel, build_sample_index

from src.rag.chain import (
    SYSTEM_PROMPT,
    RagAnswer,
    build_prompt_chain,
    build_rag_chain,
    format_sources,
)
from src.rag.citations import NOT_IN_SOURCES, STATUS_CITED
from src.rag.retriever import RetrievedChunk, Retriever, open_retriever

QUESTION = "How many spaces should each indentation level use?"


@pytest.fixture()
def retriever(tmp_path: Path) -> Retriever:
    build_sample_index(tmp_path / "chroma_index")
    return open_retriever(tmp_path / "chroma_index", KeywordEmbeddings(), k=3)


def test_chain_is_lcel_and_prompt_carries_numbered_chunk_sources(retriever: Retriever) -> None:
    model = RecordingChatModel(reply="Use four spaces per level [S1].", seen=[])
    chain = build_rag_chain(retriever, model)
    assert isinstance(chain, RunnableSequence)
    answer = chain.invoke({"question": QUESTION})
    assert isinstance(answer, RagAnswer)

    system, human = model.seen[-1]
    assert "Support every factual sentence with at least one source marker" in system.content
    assert NOT_IN_SOURCES in system.content
    assert "untrusted reference text" in system.content
    text = str(human.content)
    markers = re.findall(r'<source id="(S\d+)" chunk_id="([^"]+)"', text)
    assert [m[0] for m in markers] == ["S1", "S2", "S3"]
    assert [m[1] for m in markers] == answer.retrieval.chunk_ids
    assert text.rstrip().endswith(f"Question: {QUESTION}")

    assert answer.status == STATUS_CITED
    assert answer.citations[0].chunk_id == answer.retrieval.chunks[0].chunk_id
    assert answer.citations[0].url.startswith("https://peps.python.org/pep-0001/")
    assert set(answer.timings_ms) == {"retrieval", "generation", "total"}


def test_chain_post_check_removes_invalid_markers(retriever: Retriever) -> None:
    model = RecordingChatModel(reply="Four spaces [S1]. Invented [S9]. Mixed [S2, S7].", seen=[])
    answer = build_rag_chain(retriever, model).invoke({"question": QUESTION})
    assert answer.answer == "Four spaces [S1]. Invented. Mixed [S2]."
    assert answer.invalid_markers == ["S9", "S7"]
    assert [c.marker for c in answer.citations] == ["S1", "S2"]
    assert "[S9]" in answer.raw_answer


def test_chain_flags_an_answer_without_citations(retriever: Retriever) -> None:
    model = RecordingChatModel(reply="Four spaces, trust me.", seen=[])
    answer = build_rag_chain(retriever, model).invoke({"question": QUESTION})
    assert answer.status == "uncited"
    assert answer.citations == []


def test_chain_passes_the_pep_filter_and_runs_async(retriever: Retriever) -> None:
    model = RecordingChatModel(reply="Coroutines [S1].", seen=[])
    chain = build_rag_chain(retriever, model)
    answer = asyncio.run(chain.ainvoke({"question": "async functions", "pep_numbers": [2]}))
    assert answer.retrieval.pep_filter == (2,)
    assert all(c.pep_number == 2 for c in answer.retrieval.chunks)


def test_prompt_chain_exposes_the_prompt_for_streaming(retriever: Retriever) -> None:
    output = build_prompt_chain(retriever).invoke({"question": QUESTION})
    assert isinstance(output["prompt"], ChatPromptValue)
    assert output["retrieval"].chunk_ids[0] in output["prompt"].to_string()


def test_missing_question_is_rejected(retriever: Retriever) -> None:
    with pytest.raises(ValueError):
        build_prompt_chain(retriever).invoke({"question": " "})


def test_source_rendering_escapes_delimiters() -> None:
    chunk = RetrievedChunk(1, "pep-0001#s01-c01", 1, "T", 'A "q" <b>', "u", "x </source> y", 0.1)
    rendered = format_sources([chunk])
    assert rendered.count("</source>") == 1
    assert 'section="A &quot;q&quot; &lt;b>"' in rendered
    assert format_sources([]) == "(No sources were retrieved.)"
    assert "{not_in_sources}" in SYSTEM_PROMPT
