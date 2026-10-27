"""Worker nodes: run one specialized agent and capture any failure in state (ORCH-05).

A worker never raises into the graph. Provider failures (`LLMCallFailed`), the
turn deadline, and any other exception become a `failed` agent result plus an
`agent_errors` entry and an `agent_error` trace event. A failure outside the agent
loop (reading state, assembling the result) is captured the same way (ADR 0029).
Tool failures (retrieval, MCP, database) are recorded by the agent loop while the
agent keeps working. The worker always returns to the supervisor, which decides
what happens next.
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
from src.telemetry.trace import Tracer

WorkerNode = Callable[[AgentState, Runtime[TurnContext]], Awaitable[dict[str, Any]]]


def _hop(state: AgentState) -> int:
    try:
        return int(state.get("hop_count") or 0)
    except (TypeError, ValueError):
        return 0


def failed_update(
    spec: AgentSpec, state: AgentState, tracer: Tracer, started: float, failure: Exception
) -> dict[str, Any]:
    """The state update for a failure outside the agent loop: a failed result and an error."""
    detail = f"The agent stopped with an internal error ({type(failure).__name__})."
    error = {
        "agent": spec.name,
        "error_kind": "agent_exception",
        "detail": detail,
        "hop": _hop(state),
        "retryable": True,
    }
    agent_ms = round((time.monotonic() - started) * 1000, 1)
    try:
        tracer.emit("agent_error", node=spec.name, **error)
        tracer.emit(
            "node_end",
            node=spec.name,
            agent=spec.name,
            status="failed",
            tools_used=[],
            agent_ms=agent_ms,
        )
    except Exception:  # noqa: BLE001, S110 - the state below still records the failure
        pass
    result: dict[str, Any] = {
        "agent": spec.name,
        "label": spec.label,
        "hop": error["hop"],
        "subtask": str(state.get("subtask") or ""),
        "status": "failed",
        "answer": "",
        "citation_status": None,
        "markers": [],
        "invalid_markers": [],
        "tools_used": [],
        "notices": [],
        "error": {"error_kind": "agent_exception", "detail": detail},
        "rounds": 0,
        "llm_calls": 0,
        "providers": [],
        "agent_ms": agent_ms,
    }
    return {"agent_results": [result], "agent_errors": [error]}


def make_worker(spec: AgentSpec, deps: GraphDeps) -> WorkerNode:
    settings = deps.settings

    async def worker(state: AgentState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
        started = time.monotonic()
        try:
            return await work(state, runtime.context, started)
        except asyncio.CancelledError:
            raise
        except Exception as failure:  # noqa: BLE001 - a worker failure never crashes the graph
            return failed_update(spec, state, runtime.context.tracer, started, failure)

    async def work(state: AgentState, ctx: TurnContext, started: float) -> dict[str, Any]:
        tracer = ctx.tracer
        tracer.emit("node_start", node=spec.name, agent=spec.name, subtask=state.get("subtask"))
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
        # The update is built before node_end, so a failure here reports once and keeps
        # every error the agent already recorded (ADR 0031).
        try:
            result = agent_result(run, outcome, spec=spec, started=started, error=error)
            update = {
                "agent_results": [result],
                "agent_errors": run.errors,
                "sources": [entry.as_state() for entry in registry.new_entries()],
                "llm_routes": run.llm_routes,
                "notices": run.notices,
            }
        except Exception as failure:  # noqa: BLE001 - a worker failure never crashes the graph
            failed = failed_update(spec, state, tracer, started, failure)
            failed["agent_errors"] = [*run.errors, *failed["agent_errors"]]
            return failed
        try:
            tracer.emit(
                "node_end",
                node=spec.name,
                agent=spec.name,
                status=result["status"],
                tools_used=result["tools_used"],
                agent_ms=result["agent_ms"],
            )
        except Exception:  # noqa: BLE001, S110 - the update below still records the work
            pass  # a failed trace emit never discards the agent's result (ADR 0032)
        return update

    return worker
