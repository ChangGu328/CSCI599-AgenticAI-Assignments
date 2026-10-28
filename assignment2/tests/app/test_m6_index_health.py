"""Corpus-index health tells the truth (final-review R9 and R11, ADR 0040 P8).

- A blank `search_corpus` query is the model's mistake: it is not run and never marks
  a healthy index degraded (R11).
- A query-time failure stays reported until several searches in a row succeed, so one
  lucky search cannot hide a damaged index (R9).
- The warm-up reads the first and the last stored vectors, so a cut-short HNSW data
  file is caught at startup (R9). Here a labeled double stands in for the damaged
  collection; the reviewers' probe on a cut copy of the real index is rerun as
  separate evidence.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import tools as agent_tools
from src.agents.tools import SearchCorpusArgs
from src.api.app import _index_count_check
from src.graph import dependency_status

# getattr: this module also runs against older code to measure regression power.
RECENT_SEARCHES = getattr(agent_tools, "RECENT_SEARCHES", 10)


class _Handle:
    def __init__(self, collection: Any) -> None:
        self.collection = collection

    def get(self) -> Any:
        return self.collection


def test_a_blank_query_is_rejected_at_the_tool_boundary() -> None:
    for blank in ("", "   ", "\n\t"):
        with pytest.raises(ValidationError):
            SearchCorpusArgs.model_validate({"query": blank, "pep_numbers": [8]})
    assert SearchCorpusArgs.model_validate({"query": "naming"}).query == "naming"


@pytest.mark.asyncio
async def test_a_blank_query_from_the_model_does_not_degrade_the_index(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "PEP 8"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[tool_call("search_corpus", "c1", query="  ", pep_numbers=[8])],
                ),
                "PEP 8 is the style guide.",
            ],
            "finalize": ["PEP 8 is the style guide."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("What is PEP 8?")
    not_run = [e for e in result.of_type("tool_call") if e.get("status") == "not_run"]
    assert not_run and not_run[0]["tool"] == "search_corpus"
    index = dependency_status(world.deps)["components"]["vector_index"]
    assert index["last_query_error"] is None and index["recent_search_failures"] == 0


@pytest.mark.asyncio
async def test_one_successful_search_does_not_hide_a_recent_failure(tmp_path: Path) -> None:
    from src.agents.tools import _search_corpus

    calls = {"n": 0}
    world = make_world(tmp_path, Scenario())
    real = await world.deps.tools.aretriever()

    class Flaky:
        async def aretrieve(self, *args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("hnsw segment unreadable")
            return await real.aretrieve(*args, **kwargs)

    async def flaky() -> Any:
        return Flaky()

    world.deps.tools.aretriever = flaky  # type: ignore[method-assign]
    args = SearchCorpusArgs(query="naming")
    await _search_corpus(args, world.deps.tools, "research")
    await _search_corpus(args, world.deps.tools, "research")
    index = dependency_status(world.deps)["components"]["vector_index"]
    assert index["status"] == "degraded" and index["last_query_error"] == "RuntimeError"
    assert (index["recent_search_failures"], index["recent_searches"]) == (1, 2)
    for _ in range(RECENT_SEARCHES):
        await _search_corpus(args, world.deps.tools, "research")
    index = dependency_status(world.deps)["components"]["vector_index"]
    assert index["last_query_error"] is None and index["recent_search_failures"] == 0


class LastVectorUnreadable:
    """TEST DOUBLE: a collection whose last stored vector cannot be read, as with a
    cut-short HNSW data file (the reviewers' probe on a cut copy of the real index:
    'Error getting embedding' at offset count-1, while offset 0 reads and queries)."""

    def __init__(self) -> None:
        self.offsets: list[int] = []

    def count(self) -> int:
        return 3

    def get(self, *, offset: int = 0, **kwargs: Any) -> dict[str, Any]:
        self.offsets.append(offset)
        if offset == 2:
            raise RuntimeError("Error executing plan: Internal error: Error getting embedding")
        return {"embeddings": [[0.1, 0.2]]}

    def query(self, **kwargs: Any) -> Any:
        return {"ids": [["c0"]]}


def test_the_warm_up_reads_the_last_stored_vector(tmp_path: Path) -> None:
    collection = LastVectorUnreadable()
    with pytest.raises(RuntimeError, match="Error getting embedding"):
        _index_count_check(_Handle(collection), tmp_path / "none.json")  # type: ignore[arg-type]
    assert collection.offsets == [0, 2]


def test_recent_search_bound_is_positive() -> None:
    assert RECENT_SEARCHES >= 2
    assert asyncio.iscoroutinefunction(_search_corpus_ref())


def _search_corpus_ref() -> Any:
    from src.agents.tools import _search_corpus

    return _search_corpus
