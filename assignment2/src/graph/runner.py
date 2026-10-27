"""Run one turn of the graph and stream its items (the API in M5 consumes this).

`stream_turn` yields plain dictionaries in order:

- `{"kind": "trace", "type": ..., "seq": ...}` trace events (Section "Trace
  events" of `docs/sections/orchestration.md`);
- `{"kind": "token", "text": ...}` answer tokens, and `{"kind": "token_reset"}`
  when a provider fallback discards partial tokens;
- `{"kind": "citation", ...}` resolved citations after the answer;
- `{"kind": "error", "message": ...}` only if the graph itself fails, which the
  node-level failure capture is designed to prevent;
- a final `{"kind": "result", "state": ...}` with the turn's final state.

`turn_start` and `turn_end` trace events open and close every turn. Right after
`turn_start`, a `state_load` event reports what the checkpointer holds for the
session before the turn (earlier messages); right before `turn_end`, a
`state_save` event reports what it holds after the turn (messages and the latest
checkpoint). Both name the checkpointer and whether it is durable, and neither can
fail a turn (ADR 0036; plan Section 3.7 and UI-03 "state events").
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Final, Literal, cast
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StreamMode

from src.graph.builder import recursion_limit
from src.graph.context import GraphDeps, TurnContext
from src.graph.state import AgentState, turn_input
from src.llm.catalog import COMPANY
from src.telemetry.trace import Tracer

# A list, not a tuple: LangGraph labels each part with its mode only for a list.
STREAM_MODES: list[StreamMode] = ["custom", "values"]
# Checkpointers that store state outside the process.
DURABLE_CHECKPOINTERS: Final = frozenset({"AsyncFirestoreSaver"})
# Bound on each state read-back, so a stalled store cannot hold an answered turn
# open (ADR 0039).
STATE_READ_SECONDS: Final = 2.0


async def _state_event(
    graph: CompiledStateGraph[AgentState, TurnContext, Any, Any],
    config: RunnableConfig,
    tracer: Tracer,
    event_type: Literal["state_load", "state_save"],
    before: str | None = None,
) -> dict[str, Any]:
    """What the checkpointer holds for this session; never raises.

    This is a read-back, not a write report. For `state_save`, `before` is the
    checkpoint `state_load` saw: when the checkpoint has not changed, the status is
    `unchanged` (nothing new is held for this turn)."""
    checkpointer = getattr(graph, "checkpointer", None)
    name = type(checkpointer).__name__ if checkpointer else None
    facts: dict[str, Any] = {"checkpointer": name, "durable": name in DURABLE_CHECKPOINTERS}
    if not checkpointer:
        return tracer.emit(event_type, status="none", messages=0, **facts)
    try:
        snapshot = await asyncio.wait_for(graph.aget_state(config), STATE_READ_SECONDS)
        values = snapshot.values if isinstance(snapshot.values, dict) else {}
        checkpoint = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
        messages = len(values.get("messages") or [])
    except Exception as error:  # noqa: BLE001 - a state read never fails the turn
        return tracer.emit(
            event_type, status="unavailable", error_kind=type(error).__name__, **facts
        )
    status = "ok" if checkpoint else "empty"
    if event_type == "state_save" and checkpoint and str(checkpoint)[-12:] == before:
        status = "unchanged"
    return tracer.emit(
        event_type,
        status=status,
        messages=messages,
        checkpoint_id=str(checkpoint)[-12:] if checkpoint else None,
        **facts,
    )


def _summary(state: dict[str, Any], tracer: Tracer) -> dict[str, Any]:
    routes = state.get("llm_routes") or []
    # Providers that answered, not every provider attempted (review finding R12).
    providers = sorted(
        {
            attempt["provider"]
            for event in tracer.of_type("llm_call")
            for attempt in event.get("attempts") or []
            if attempt.get("outcome") == "success"
        }
    )
    return {
        "hops": state.get("hop_count", 0),
        "agents": [r.get("agent") for r in state.get("agent_results") or []],
        "llm_calls_routed": len(routes),
        "providers": providers,
        "companies": sorted({COMPANY[p] for p in providers if p in COMPANY}),
        "answer_status": state.get("answer_status"),
        "agent_errors": len(state.get("agent_errors") or []),
        "citations": len(state.get("citations") or []),
    }


async def stream_turn(
    graph: CompiledStateGraph[AgentState, TurnContext, Any, Any],
    deps: GraphDeps,
    query: str,
    session_id: str,
    *,
    turn_id: str | None = None,
) -> AsyncGenerator[dict[str, Any]]:
    turn = turn_id or uuid4().hex[:12]
    tracer = Tracer(turn, deps.redactor)
    started = time.monotonic()
    context = TurnContext(tracer=tracer, deadline=started + deps.settings.turn_deadline_seconds)
    config: RunnableConfig = {
        "configurable": {"thread_id": session_id},
        "recursion_limit": recursion_limit(deps.settings.graph_hop_limit),
    }
    yield tracer.emit(
        "turn_start",
        query_chars=len(query),
        hop_limit=deps.settings.graph_hop_limit,
        turn_deadline_seconds=deps.settings.turn_deadline_seconds,
    )
    loaded = await _state_event(graph, config, tracer, "state_load")
    yield loaded
    final: dict[str, Any] = {}
    status = "completed"
    try:
        async for part in graph.astream(
            turn_input(query, turn),
            config,
            context=context,
            stream_mode=STREAM_MODES,
        ):
            mode, chunk = cast(tuple[str, Any], part)
            if mode == "custom":
                yield cast(dict[str, Any], chunk)
            elif mode == "values":
                final = dict(chunk)
    except Exception as error:  # noqa: BLE001 - the stream must end with a clear error
        status = "error"
        yield {
            "kind": "error",
            "turn_id": turn,
            "message": f"The turn failed unexpectedly ({type(error).__name__}).",
        }
    yield await _state_event(
        graph, config, tracer, "state_save", before=loaded.get("checkpoint_id")
    )
    yield tracer.emit(
        "turn_end",
        status=status,
        turn_ms=round((time.monotonic() - started) * 1000, 1),
        **_summary(final, tracer),
    )
    yield {"kind": "result", "turn_id": turn, "state": final}


@dataclass
class TurnResult:
    state: dict[str, Any]
    items: list[dict[str, Any]] = field(default_factory=list)

    @property
    def trace(self) -> list[dict[str, Any]]:
        return [item for item in self.items if item.get("kind") == "trace"]

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [item for item in self.trace if item["type"] == event_type]

    @property
    def tokens(self) -> str:
        text = ""
        for item in self.items:
            if item.get("kind") == "token_reset":
                text = ""
            elif item.get("kind") == "token":
                text += str(item.get("text", ""))
        return text

    @property
    def answer(self) -> str:
        return str(self.state.get("final_answer", ""))


async def run_turn(
    graph: CompiledStateGraph[AgentState, TurnContext, Any, Any],
    deps: GraphDeps,
    query: str,
    session_id: str,
    *,
    turn_id: str | None = None,
) -> TurnResult:
    """Collect every streamed item of one turn."""
    items: list[dict[str, Any]] = []
    state: dict[str, Any] = {}
    async for item in stream_turn(graph, deps, query, session_id, turn_id=turn_id):
        if item.get("kind") == "result":
            state = dict(item["state"])
        else:
            items.append(item)
    return TurnResult(state=state, items=items)
