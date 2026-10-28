"""The graph state schema (ORCH-04, ORCH-06).

`docs/sections/orchestration.md` documents every field below, and
`tests/app/test_orchestration_doc.py` (T-DOC-02) fails if the documented field set
differs from `AgentState`.

`messages` carries the conversation across turns (checkpointed per session). Its
reducer keeps at most `STORED_MESSAGES` messages and `STORED_MESSAGE_BYTES` bytes
of UTF-8 text, newest first, so the stored history stays bounded and one stored
channel value stays far below Firestore's 1 MiB document limit whatever the script
(ADR 0009, ADR 0040, ADR 0044); models only ever see the last `HISTORY_MESSAGES`.
Every other field describes the current turn: `turn_input()` resets the per-turn
lists with `Overwrite`, which bypasses their append reducers. The finalize step
stores the turn's sources without their text (`stored_sources`), so a turn that
read many long documents still checkpoints a small state (rubric audit G3).
"""

from __future__ import annotations

import operator
from collections.abc import Sequence
from typing import Annotated, Any, Final, Literal, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph.message import add_messages
from langgraph.types import Overwrite

from src.agents.sources import strip_markers, without_notes

NextAgent = Literal["research", "summary", "data", "finish"]
NEXT_AGENT_VALUES: Final[tuple[str, ...]] = ("research", "summary", "data", "finish")
# Input-size bounds for earlier conversation shown to a model (not output caps).
HISTORY_MESSAGES: Final = 6
HISTORY_MESSAGE_CHARS: Final = 2_000
# Storage bounds for the checkpointed conversation (not input or output caps: the
# newest messages are always kept whole, and the models see fewer).
STORED_MESSAGES: Final = 40
STORED_MESSAGE_BYTES: Final = 400_000


def _length(message: AnyMessage) -> int:
    """UTF-8 bytes of the message text and its extra fields (a stored assistant
    message carries its citations)."""
    content = message.content
    text = content if isinstance(content, str) else str(content)
    extra = str(message.additional_kwargs) if message.additional_kwargs else ""
    return len((text + extra).encode("utf-8", "replace"))


def bounded_messages(
    left: Sequence[AnyMessage] | AnyMessage, right: Sequence[AnyMessage] | AnyMessage
) -> list[AnyMessage]:
    """`add_messages`, then keep the newest messages within the storage bounds; the
    newest message is always kept."""
    merged: list[AnyMessage] = list(add_messages(left, right))  # type: ignore[arg-type]
    kept: list[AnyMessage] = []
    total = 0
    for message in reversed(merged):
        total += _length(message)
        if kept and (len(kept) >= STORED_MESSAGES or total > STORED_MESSAGE_BYTES):
            break
        kept.append(message)
    kept.reverse()
    return kept


class AgentState(TypedDict):
    """State shared by the supervisor, the three agents, and the finalize step."""

    messages: Annotated[list[AnyMessage], bounded_messages]
    turn_id: str
    query: str
    next_agent: str
    routing_reason: str
    subtask: str
    hop_count: int
    route_history: Annotated[list[dict[str, Any]], operator.add]
    agent_results: Annotated[list[dict[str, Any]], operator.add]
    agent_errors: Annotated[list[dict[str, Any]], operator.add]
    sources: Annotated[list[dict[str, Any]], operator.add]
    llm_routes: Annotated[list[dict[str, Any]], operator.add]
    notices: Annotated[list[str], operator.add]
    citations: list[dict[str, Any]]
    final_answer: str
    answer_status: str


PER_TURN_LISTS: Final = (
    "route_history",
    "agent_results",
    "agent_errors",
    "sources",
    "llm_routes",
    "notices",
)


def stored_sources(sources: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The turn's sources as the checkpoint keeps them: every field but the text,
    which only the current turn's prompts need (rubric audit G3, ADR 0044)."""
    return [{**source, "text": ""} for source in sources]


def turn_input(query: str, turn_id: str) -> dict[str, Any]:
    """The input of one turn: the new user message, and every per-turn field reset."""
    values: dict[str, Any] = {
        "messages": [HumanMessage(content=query, id=f"{turn_id}-user")],
        "turn_id": turn_id,
        "query": query,
        "next_agent": "",
        "routing_reason": "",
        "subtask": "",
        "hop_count": 0,
        "citations": [],
        "final_answer": "",
        "answer_status": "",
    }
    for name in PER_TURN_LISTS:
        values[name] = Overwrite([])
    return values


def _text(message: AnyMessage) -> str:
    text = message.text if isinstance(message.content, list) else str(message.content)
    if isinstance(message, AIMessage):
        # The Notes describe that turn's failures only (review finding R4).
        text = without_notes(str(text))
    # Markers name the sources of their own turn only; they never carry over.
    text = strip_markers(str(text))
    text = str(text).strip()
    if len(text) > HISTORY_MESSAGE_CHARS:
        text = text[:HISTORY_MESSAGE_CHARS] + " [...]"
    return text


def history_text(messages: Sequence[AnyMessage], current_turn_id: str) -> str:
    """Earlier turns as plain text, newest last, excluding the current user message."""
    earlier = [m for m in messages if m.id != f"{current_turn_id}-user"]
    lines = []
    for message in earlier[-HISTORY_MESSAGES:]:
        if isinstance(message, HumanMessage):
            lines.append(f"User: {_text(message)}")
        elif isinstance(message, AIMessage):
            lines.append(f"Assistant: {_text(message)}")
    return "\n".join(lines)
