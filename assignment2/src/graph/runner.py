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
`state_save` event reports whether the turn was saved and what memory holds after
it. Both name the checkpointer and whether it is durable, and neither can fail a
turn (ADR 0036; plan Section 3.7 and UI-03 "state events").

The degrade path (ADR 0040, plan Section 3.8):

- If the session's state cannot be read (the store fails or does not answer within
  its bound), `state_load` reports `unavailable` with the error kind, and the turn
  runs on the same graph without a checkpointer: it answers without earlier turns,
  saves nothing (`state_save` status `not_used`), and its Notes say so. The stored
  conversation is left as it was.
- Otherwise the turn is saved once, at its end (`durability="exit"`). `state_save`
  reports the write's own outcome: `ok` (then what memory holds), `failed` with
  the error kind (the store kept the conversation as it was before the turn), or
  `skipped` (the turn was stopped, so it saves nothing and cannot replace a newer
  turn's memory). After a saved turn, older checkpoints of the session are pruned.
- The pre-turn read takes at most `READ_SHARE_OF_DEADLINE` of the turn deadline, and
  the read-back and pruning after the answer end at most `AFTER_TURN_SECONDS` after
  the deadline, so a slow store never spends the turn or holds its stream open.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Final, cast
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Overwrite, StreamMode

from src.graph.builder import recursion_limit
from src.graph.context import GraphDeps, TurnContext
from src.graph.state import AgentState, turn_input
from src.llm.catalog import COMPANY
from src.state.guard import GuardedSaver, StateStoreError, TurnWrites, turn_scope
from src.telemetry.trace import Tracer

# A list, not a tuple: LangGraph labels each part with its mode only for a list.
STREAM_MODES: list[StreamMode] = ["custom", "values"]
# Checkpointers that store state outside the process.
DURABLE_CHECKPOINTERS: Final = frozenset({"AsyncFirestoreSaver"})
# Bound on a state read through a checkpointer without its own bound (a guarded
# checkpointer bounds its reads itself; ADR 0039, ADR 0040).
STATE_READ_SECONDS: Final = 2.0
# The pre-turn read may use at most this share of the turn deadline (a guarded read
# also has its own bound), so a slow store cannot spend the turn's time.
READ_SHARE_OF_DEADLINE: Final = 0.1
# Store work after the answer (the read-back and pruning) ends at most this long
# after the turn deadline, well inside the stream's grace (src/api/chat.py).
AFTER_TURN_SECONDS: Final = 5.0
MEMORY_NOT_USED: Final = (
    "Conversation memory could not be read ({kind}), so this answer does not use "
    "earlier turns of the conversation."
)

Graph = CompiledStateGraph[AgentState, TurnContext, Any, Any]


def _store_facts(checkpointer: Any) -> dict[str, Any]:
    if isinstance(checkpointer, GuardedSaver):
        return {"checkpointer": checkpointer.name, "durable": checkpointer.durable}
    name = type(checkpointer).__name__ if checkpointer else None
    return {"checkpointer": name, "durable": name in DURABLE_CHECKPOINTERS}


async def _read_state(graph: Graph, config: RunnableConfig, limit: float) -> tuple[int, str | None]:
    """Message count and short checkpoint ID the checkpointer holds, within `limit`
    seconds; may raise."""
    checkpointer = getattr(graph, "checkpointer", None)
    bound = limit if isinstance(checkpointer, GuardedSaver) else min(limit, STATE_READ_SECONDS)
    snapshot = await asyncio.wait_for(graph.aget_state(config), max(0.0, bound))
    values = snapshot.values if isinstance(snapshot.values, dict) else {}
    checkpoint = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
    return len(values.get("messages") or []), str(checkpoint)[-12:] if checkpoint else None


async def _state_load(
    graph: Graph, config: RunnableConfig, tracer: Tracer, limit: float
) -> tuple[dict[str, Any], bool]:
    """The `state_load` event, and whether the session's memory can be used."""
    checkpointer = getattr(graph, "checkpointer", None)
    facts = _store_facts(checkpointer)
    if not checkpointer:
        return tracer.emit("state_load", status="none", messages=0, **facts), False
    try:
        messages, checkpoint = await _read_state(graph, config, limit)
    except Exception as error:  # noqa: BLE001 - a state read never fails the turn
        kind = error.kind if isinstance(error, StateStoreError) else type(error).__name__
        event = tracer.emit("state_load", status="unavailable", error_kind=kind, **facts)
        return event, False
    status = "ok" if checkpoint else "empty"
    event = tracer.emit(
        "state_load", status=status, messages=messages, checkpoint_id=checkpoint, **facts
    )
    return event, True


async def _state_save(
    graph: Graph,
    config: RunnableConfig,
    tracer: Tracer,
    *,
    memory_used: bool,
    writes: TurnWrites,
    before: str | None,
    until: float,
) -> dict[str, Any]:
    """The `state_save` event: the turn's write outcome and what memory now holds."""
    checkpointer = getattr(graph, "checkpointer", None)
    facts = _store_facts(checkpointer)
    if not checkpointer:
        return tracer.emit("state_save", status="none", messages=0, **facts)
    if not memory_used:
        return tracer.emit("state_save", status="not_used", **facts)
    if writes.status in ("failed", "skipped"):
        return tracer.emit(
            "state_save", status=writes.status, error_kind=writes.error_kind, **facts
        )
    try:
        messages, checkpoint = await _read_state(graph, config, until - time.monotonic())
    except Exception as error:  # noqa: BLE001 - a read-back never fails the turn
        kind = error.kind if isinstance(error, StateStoreError) else type(error).__name__
        return tracer.emit(
            "state_save", status="not_checked", write=writes.status, error_kind=kind, **facts
        )
    status = "ok" if checkpoint and checkpoint != before else "unchanged"
    if not checkpoint:
        status = "empty"
    event = tracer.emit(
        "state_save",
        status=status,
        write=writes.status,
        messages=messages,
        checkpoint_id=checkpoint,
        **facts,
    )
    left = until - time.monotonic()
    if status == "ok" and isinstance(checkpointer, GuardedSaver) and left > 0:
        # Best effort: pruning only bounds storage and never delays a turn's end long.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                checkpointer.aprune_thread(str(config["configurable"]["thread_id"])), left
            )
    return event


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
    graph: Graph,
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
    final: dict[str, Any] = {}
    status = "completed"
    # The scope covers the pre-turn read too: a guarded store holds that read for
    # LangGraph's own read at the start of the run, so a read that already succeeded
    # is not made again and cannot fail the turn (review finding B2).
    with turn_scope() as writes:
        loaded, memory_used = await _state_load(
            graph, config, tracer, READ_SHARE_OF_DEADLINE * deps.settings.turn_deadline_seconds
        )
        yield loaded
        run_graph = graph
        values = turn_input(query, turn)
        if getattr(graph, "checkpointer", None) and not memory_used:
            # The degrade path: the same graph without a checkpointer (ADR 0040).
            run_graph = graph.copy(update={"checkpointer": None})
            values["notices"] = Overwrite([MEMORY_NOT_USED.format(kind=loaded.get("error_kind"))])
        try:
            async for part in run_graph.astream(
                values,
                config,
                context=context,
                stream_mode=STREAM_MODES,
                durability="exit" if getattr(run_graph, "checkpointer", None) else None,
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
    yield await _state_save(
        graph,
        config,
        tracer,
        memory_used=memory_used,
        writes=writes,
        before=loaded.get("checkpoint_id"),
        until=context.deadline + AFTER_TURN_SECONDS,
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
