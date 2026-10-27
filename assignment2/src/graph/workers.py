"""Worker nodes: run one specialized agent and capture any failure in state (ORCH-05).

A worker never raises into the graph. Provider failures (`LLMCallFailed`), the
turn deadline, and any other exception become a `failed` agent result plus an
`agent_errors` entry and an `agent_error` trace event. Tool failures (retrieval,
MCP, database) are recorded by the agent loop while the agent keeps working. The
worker always returns to the supervisor, which decides what happens next.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.runtime import Runtime

from src.agents.agent import (
    AgentLoop,
    AgentOutcome,
    AgentRun,
    AgentSpec,
    agent_result,
    failed_call_record,
)
from src.agents.sources import SourceRegistry
from src.graph.context import GraphDeps, TurnContext
from src.graph.state import AgentState, history_text
from src.llm.executor import LLMCallFailed

WorkerNode = Callable[[AgentState, Runtime[TurnContext]], Awaitable[dict[str, Any]]]


def make_worker(spec: AgentSpec, deps: GraphDeps) -> WorkerNode:
    settings = deps.settings

    async def worker(state: AgentState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
        ctx = runtime.context
        tracer = ctx.tracer
        tracer.emit("node_start", node=spec.name, agent=spec.name, subtask=state.get("subtask"))
        started = time.monotonic()
        registry = SourceRegistry(state.get("sources") or [])
        run = AgentRun(
            agent=spec.name,
            hop=int(state.get("hop_count") or 0),
            subtask=str(state.get("subtask") or ""),
            query=state["query"],
            history=history_text(state.get("messages") or [], state["turn_id"]),
            registry=registry,
            tracer=tracer,
        )
        worker_deadline = ctx.deadline - settings.finalize_reserve_seconds
        outcome: AgentOutcome | None = None
        error: dict[str, Any] | None = None
        try:
            remaining = worker_deadline - ctx.clock()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                outcome = await AgentLoop(
                    spec,
                    run,
                    deps.tools,
                    deps.executor,
                    max_rounds=settings.agent_max_tool_rounds,
                    max_calls_per_round=settings.agent_max_tool_calls_per_round,
                    deadline=worker_deadline,
                ).answer()
        except asyncio.CancelledError:
            raise
        except LLMCallFailed as failure:
            record = failed_call_record(failure, spec.name)
            run.llm_calls.append(record)
            tracer.emit("llm_call", node=spec.name, **record)
            error = {
                "error_kind": "llm_error",
                "detail": f"Every provider failed for the {failure.call_site.value} call "
                f"({failure.cause}).",
            }
        except TimeoutError:
            error = {"error_kind": "timeout", "detail": "The agent ran past the turn deadline."}
        except Exception as failure:  # noqa: BLE001 - a worker failure never crashes the graph
            error = {
                "error_kind": "agent_exception",
                "detail": f"The agent stopped with an internal error ({type(failure).__name__}).",
            }
        if error is not None:
            record = {"agent": spec.name, **error, "hop": run.hop, "retryable": True}
            run.errors.append(record)
            tracer.emit("agent_error", node=spec.name, **record)
        result = agent_result(run, outcome, spec=spec, started=started, error=error)
        tracer.emit(
            "node_end",
            node=spec.name,
            agent=spec.name,
            status=result["status"],
            tools_used=result["tools_used"],
            agent_ms=result["agent_ms"],
        )
        return {
            "agent_results": [result],
            "agent_errors": run.errors,
            "sources": [entry.as_state() for entry in registry.new_entries()],
            "llm_routes": run.llm_routes,
            "notices": run.notices,
        }

    return worker
