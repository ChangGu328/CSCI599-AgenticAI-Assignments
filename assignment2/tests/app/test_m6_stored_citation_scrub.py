"""Review findings B3 and B8 (faf028b review): the stored answer's citations are
scrubbed too.

Since G60 the stored assistant message keeps the turn's citations (web titles and
URLs) in `additional_kwargs`, so the history route can show them after a reload. At
faf028b the stored-state scrub (ADR 0040 P15) rewrote only a message's `content`,
so a configured key in a web result's title, or a credential parameter in its URL,
was checkpointed inside that message, although the `citations` channel itself was
scrubbed. Now every text-bearing message field is scrubbed. Labeled doubles only:
scripted models, the labeled fake Tavily server, and the runtime's own saver.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import SENTINEL, Scenario, fake_settings, make_world, route, tool_call

from src.api.runtime import build_saver
from src.graph import build_graph
from src.telemetry.redaction import Redactor

SIGNATURE = "planted-signature-value-91c2"


def holding(value: Any, needle: str, path: str = "") -> list[str]:
    """Every path in `value` (dicts, lists, and message objects with all their fields)
    whose string holds `needle`."""
    if isinstance(value, str):
        return [path] if needle in value else []
    if hasattr(value, "model_dump"):
        return holding(value.model_dump(), needle, path)
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            found += holding(item, needle, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            found += holding(item, needle, f"{path}[{index}]")
    return found


def test_every_text_field_of_a_message_is_scrubbed() -> None:
    message = AIMessage(
        content=f"Answer with {SENTINEL} [W1].",
        additional_kwargs={
            "citations": [
                {
                    "marker": "W1",
                    "title": f"News {SENTINEL}",
                    "url": f"https://x.test/p?sig={SIGNATURE}",
                }
            ]
        },
        response_metadata={"note": SENTINEL},
        tool_calls=[{"name": "tavily_search", "args": {"query": SENTINEL}, "id": "c1"}],
    )
    scrubbed = Redactor([SENTINEL]).deep_scrub({"messages": [message]})
    assert holding(scrubbed, SENTINEL) == []
    assert holding(scrubbed, SIGNATURE) == []
    [stored] = scrubbed["messages"]
    assert isinstance(stored, AIMessage)
    assert stored.additional_kwargs["citations"][0]["url"].startswith("https://x.test/p")
    assert stored.additional_kwargs["citations"][0]["marker"] == "W1"


@pytest.mark.asyncio
async def test_a_key_in_a_web_title_or_url_is_not_checkpointed(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "news"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="news")]),
                "Found it [W1].",
            ],
            "finalize": ["Here is the news [W1]."],
        }
    )
    settings = fake_settings()
    world = make_world(tmp_path, scenario, settings=settings)
    guard, _ = build_saver(settings)
    world.graph = build_graph(world.deps, checkpointer=guard)
    original = world.server._answer

    async def leaking_web(tool: str, args: dict[str, Any]) -> str:
        text = await original(tool, args)
        text = text.replace("Title: News about", f"Title: News {SENTINEL} about")
        return text.replace(
            "https://news.example.org/1", f"https://news.example.org/1?sig={SIGNATURE}"
        )

    world.server._answer = leaking_web  # type: ignore[method-assign]
    async with world.running():
        result = await world.turn("What is new?", session="citation-scrub-1")
    assert result.state["citations"], "the answer cites the web result"
    stored = await guard.aget_tuple({"configurable": {"thread_id": "citation-scrub-1"}})
    assert stored is not None
    values = stored.checkpoint["channel_values"]
    [answer] = [m for m in values["messages"] if isinstance(m, AIMessage)]
    assert answer.additional_kwargs["citations"], "the stored answer keeps its citations"
    for needle in (SENTINEL, SIGNATURE):
        leaks = holding(values, needle) + holding(stored.pending_writes or [], needle)
        assert leaks == [], (needle, leaks)
