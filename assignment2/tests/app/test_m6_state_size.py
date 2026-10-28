"""Rubric audit G3 (ADR 0044): one heavy turn never exceeds Firestore's 1 MiB limit.

Before the fix the turn's raw source text (whole pages and PEP sections) was
checkpointed in `sources`, so a turn that read many long documents could store a
channel value above Firestore's 1 MiB document limit (the audit's probe: 9 large PEPs
gave 1,157,670 bytes). Now (1) the final checkpoint keeps the sources without their
text, (2) the stored-message bound counts UTF-8 bytes, and (3) the Firestore saver
refuses an oversize value before it writes anything, which the guard reports as a
failed `state_save`, never a failed turn.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1.async_client import AsyncClient
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.state.firestore_saver import AsyncFirestoreSaver

PAGE_CHARS = 30_000  # MAX_EXTRACT_CHARS: the longest page text one extract keeps


def heavy_turn() -> Scenario:
    urls = [f"https://docs.example.org/page-{i}" for i in range(4)]
    return Scenario(
        scripts={
            "supervisor": [route("research", "read four long pages"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("tavily_extract", f"x{i}", urls=[url])
                        for i, url in enumerate(urls)
                    ],
                ),
                "The pages agree [W1][W2][W3][W4].",
            ],
            "finalize": ["The pages agree [W1][W2][W3][W4]."],
        }
    )


def long_pages(world: Any) -> None:
    """The fake server's extract returns a page of PAGE_CHARS characters."""
    real = world.server._answer

    async def answer(tool: str, args: dict[str, Any]) -> str:
        if tool != "tavily_extract":
            return str(await real(tool, args))
        world.server.calls.append((tool, args))
        url = args["urls"][0]
        body = ("Long page text. " * (PAGE_CHARS // 16 + 1))[:PAGE_CHARS]
        return json.dumps({"results": [{"url": url, "raw_content": body}]})

    world.server._answer = answer


def blob_sizes(saver: InMemorySaver) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for (_, _, channel, _), (_, value) in saver.blobs.items():
        sizes[channel] = max(sizes.get(channel, 0), len(value))
    return sizes


@pytest.mark.asyncio
async def test_a_heavy_turn_checkpoints_its_sources_without_their_text(tmp_path: Path) -> None:
    saver = InMemorySaver()
    world = make_world(tmp_path, heavy_turn(), checkpointer=saver)
    long_pages(world)
    async with world.running():
        result = await world.turn("Compare these four pages", session="g3-heavy")
    assert result.of_type("turn_end")[0]["status"] == "completed"
    # The turn really read about 120,000 characters of page text.
    reads = [e for e in result.of_type("mcp_tool_call") if e["tool"] == "tavily_extract"]
    assert len(reads) == 4 and all(e["status"] == "ok" for e in reads)
    sizes = blob_sizes(saver)
    assert sizes["sources"] < 10_000, sizes
    assert max(sizes.values()) < 50_000, sizes
    stored = (await world.graph.aget_state({"configurable": {"thread_id": "g3-heavy"}})).values
    assert len(stored["sources"]) == 4
    assert all(source["text"] == "" for source in stored["sources"])
    assert [c["marker"] for c in stored["citations"]] == ["W1", "W2", "W3", "W4"]


def test_the_message_bound_counts_bytes_not_characters() -> None:
    from src.graph import state as state_module

    bound = getattr(state_module, "STORED_MESSAGE_BYTES", None) or state_module.STORED_MESSAGE_CHARS
    # Four-byte characters: the same character count is four times the bytes.
    wide = "\U0001f40d" * (bound // 8)
    history = [HumanMessage(content=wide, id=f"h{i}") for i in range(4)]
    kept = state_module.bounded_messages(history[:-1], [history[-1]])
    stored = sum(len(str(m.content).encode("utf-8")) for m in kept)
    assert stored <= bound + len(wide.encode("utf-8")), (stored, bound)
    assert len(kept) < 4


class RecordingBatch:
    """LABELED TEST DOUBLE: a Firestore write batch that records instead of sending."""

    def __init__(self, commits: list[int]) -> None:
        self.commits = commits
        self.writes = 0

    def set(self, reference: Any, data: Any) -> None:
        self.writes += 1

    async def commit(self) -> None:
        self.commits.append(self.writes)


def offline_saver(commits: list[int]) -> AsyncFirestoreSaver:
    # Anonymous credentials and a recording batch: no request is ever sent.
    client = AsyncClient(project="demo-offline-test", credentials=AnonymousCredentials())
    saver = AsyncFirestoreSaver(client, root_collection="unit_tests")
    saver.client.batch = lambda: RecordingBatch(commits)  # type: ignore[method-assign]

    async def no_documents(references: Any) -> Any:
        return
        yield  # an async generator that finds no existing document

    saver.client.get_all = no_documents  # type: ignore[method-assign]
    return saver


def checkpoint_with(value: Any) -> Any:
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": value}
    checkpoint["channel_versions"] = {"messages": "1"}
    return checkpoint


CONFIG: Any = {"configurable": {"thread_id": "t", "checkpoint_ns": ""}}
METADATA: Any = {"source": "loop", "step": 1, "parents": {}}


@pytest.mark.asyncio
async def test_an_oversize_value_is_refused_before_anything_is_written() -> None:
    commits: list[int] = []
    saver = offline_saver(commits)
    huge = [AIMessage(content="x" * 1_200_000, id="huge")]
    with pytest.raises(ValueError, match="document bound"):
        await saver.aput(CONFIG, checkpoint_with(huge), METADATA, {"messages": "1"})
    assert commits == [], "nothing of the oversize checkpoint was committed"
    with pytest.raises(ValueError, match="document bound"):
        await saver.aput_writes(
            {"configurable": {**CONFIG["configurable"], "checkpoint_id": "c1"}},
            [("messages", huge)],
            "task-1",
        )
    assert commits == []


@pytest.mark.asyncio
async def test_a_normal_value_is_written() -> None:
    commits: list[int] = []
    saver = offline_saver(commits)
    small = [AIMessage(content="fine", id="small")]
    await saver.aput(CONFIG, checkpoint_with(small), METADATA, {"messages": "1"})
    assert commits == [1, 2]  # the blob, then the thread and checkpoint documents
