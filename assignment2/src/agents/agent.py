"""The three specialized agents and the tool loop they share.

| Agent | Call site (router) | Tools | Cites |
| --- | --- | --- | --- |
| Research | `research_synthesis` | search_corpus, tavily_search, tavily_extract | [S#], [W#] |
| Summary | `summary` | list_documents, get_document, tavily_search | [S#], [W#] |
| Data | `data_sql` | describe_schema, run_sql | PEP numbers, SQL |

Each agent has its own system prompt and tool set (ORCH-03). One invocation runs
rounds of an LCEL chain, `augment | prompt | routed model`:

1. augment: render the turn's sources (`[S#]`, `[W#]`) and the tool log;
2. prompt: the agent's system prompt plus the round template;
3. routed model: `RoutedChatModel` for the agent's call site, with the agent's
   tools bound, so the router picks the provider and every call emits `llm_route`.

If the model calls tools, the loop runs them (concurrently), registers their
sources in call order, and starts the next round. The model may also answer at
once without a tool. After `AGENT_MAX_TOOL_ROUNDS` rounds with tool calls, an answer
round follows with the tools still bound, so the model sees the same request shape,
but nothing it asks for there runs. If it answers, the turn is an ordinary answer:
using every tool round is not a failure (rubric audit G1/G68, owner decision of
2026-10-27T23:45:48Z, ADR 0044). Only if it still asks for tools are those calls
traced as `not_run` with a notice and a Notes line (the guard stays visible when it
really cuts a request, ADR 0025), the text sent with them is dropped (it is a
preamble such as "Let me check one more source...", not an answer; review finding
B5), and one last call without tools writes the answer. This loop guard bounds tool
rounds; it never limits the length of an answer.

A call that is not run gets a `not_run` trace event and a Notes line (ADR 0025,
ADR 0029): calls beyond `AGENT_MAX_TOOL_CALLS_PER_ROUND` add a notice, and a call
to a tool the agent does not have, or with invalid arguments, adds an agent error.
A call whose arguments are not valid JSON (`invalid_tool_calls`) is such a call too,
and its round counts as a tool round (ADR 0031).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda, RunnablePassthrough
from pydantic import ValidationError

from src.agents.prompts import (
    AGENT_ROUND_TEMPLATE,
    DATA_PROMPT,
    RESEARCH_PROMPT,
    SUMMARY_PROMPT,
    USER_TEXT_ATTRIBUTION,
)
from src.agents.routed_model import RoutedChatModel
from src.agents.sources import SourceEntry, SourceRegistry, check_markers
from src.agents.tools import TOOLS, AgentTool, ToolDeps, ToolOutput, encodable_output
from src.llm.executor import LLMCallFailed, LLMExecutor, LLMResult
from src.llm.router import RouteDecision
from src.llm.signals import (
    CallSite,
    RouteSignals,
    data_sql_signals,
    research_signals,
    summary_signals,
)
from src.mcp.tavily import EXTRACT_TOOL, SEARCH_TOOL, TOOL_CALL_DEADLINE
from src.telemetry.trace import Tracer

AgentName = Literal["research", "summary", "data"]
AGENT_NAMES: Final[tuple[AgentName, ...]] = ("research", "summary", "data")
# Input-size bound for one tool-log entry shown back to the model.
MAX_LOG_ENTRY_CHARS: Final = 6_000
MAX_LOG_ARGUMENT_CHARS: Final = 600
# Bound on waiting for one tool call (tools also have their own limits).
TOOL_TIMEOUT_SECONDS: Final = 60.0
NOT_JSON: Final = "invalid arguments: not valid JSON."

ROUND_PROMPT: Final = ChatPromptTemplate.from_messages(
    [("system", "{system}"), ("human", AGENT_ROUND_TEMPLATE)]
)


@dataclass
class AgentRun:
    """Everything one agent invocation accumulates; the worker node stores it in state."""

    agent: AgentName
    hop: int
    subtask: str
    query: str
    history: str
    registry: SourceRegistry
    tracer: Tracer
    tool_log: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    llm_routes: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    document_texts: list[str] = field(default_factory=list)
    sql_error_count: int = 0
    rounds: int = 0
    schema: str = ""

    def notice(self, text: str) -> None:
        if text and text not in self.notices:
            self.notices.append(text)

    def on_route(self, decision: RouteDecision) -> None:
        payload = decision.to_trace_payload()
        payload.pop("type", None)
        payload["agent"] = self.agent
        self.llm_routes.append({"type": "llm_route", **payload})
        self.tracer.emit("llm_route", node=self.agent, **payload)

    def on_result(self, result: LLMResult) -> None:
        record = llm_call_record(result, self.agent)
        self.llm_calls.append(record)
        self.tracer.emit("llm_call", node=self.agent, **record)


def llm_call_record(result: LLMResult, agent: str, outcome: str = "success") -> dict[str, Any]:
    """A text-free record of one routed call: provider, attempts, timing, usage, cost."""
    summary = result.summary()
    return {
        "agent": agent,
        "outcome": outcome,
        "call_site": summary["call_site"],
        "provider": summary["provider"],
        "model": summary["model"],
        "attempts": summary["attempts"],
        "total_cost_usd": summary["total_cost_usd"],
    }


def failed_call_record(error: LLMCallFailed, agent: str) -> dict[str, Any]:
    return {
        "agent": agent,
        "outcome": "failed",
        "call_site": error.call_site.value,
        "provider": error.attempts[-1].provider if error.attempts else None,
        "model": error.attempts[-1].model if error.attempts else None,
        "attempts": [a.model_dump(mode="json") for a in error.attempts],
        "cause": error.cause,
        "total_cost_usd": round(sum(a.cost_usd or 0.0 for a in error.attempts), 8),
    }


def _research_signals(run: AgentRun) -> RouteSignals:
    return research_signals([entry.text for entry in run.registry.entries])


def _summary_signals(run: AgentRun) -> RouteSignals:
    web = [entry.text for entry in run.registry.web_entries]
    return summary_signals("\n\n".join([*run.document_texts, *web]))


def _data_signals(run: AgentRun) -> RouteSignals:
    return data_sql_signals(run.schema + "\n".join(run.tool_log), run.sql_error_count)


async def _no_extra(run: AgentRun, deps: ToolDeps) -> str:
    return ""


async def _data_extra(run: AgentRun, deps: ToolDeps) -> str:
    try:
        run.schema = await deps.schema()
    except Exception as error:  # noqa: BLE001 - the agent can still call describe_schema
        run.notice(f"The database schema could not be loaded ({type(error).__name__}).")
        return "\nDatabase schema: unavailable; call describe_schema.\n"
    return f"\nDatabase schema:\n{run.schema}\n"


@dataclass(frozen=True)
class AgentSpec:
    name: AgentName
    label: str
    call_site: CallSite
    system_prompt: str
    tool_names: tuple[str, ...]
    signals: Callable[[AgentRun], RouteSignals]
    extra: Callable[[AgentRun, ToolDeps], Awaitable[str]]
    cites_sources: bool
    responsibility: str

    @property
    def tools(self) -> list[AgentTool]:
        return [TOOLS[name] for name in self.tool_names]


AGENTS: Final[dict[AgentName, AgentSpec]] = {
    "research": AgentSpec(
        name="research",
        label="Research Agent",
        call_site=CallSite.RESEARCH,
        system_prompt=RESEARCH_PROMPT,
        tool_names=("search_corpus", "tavily_search", "tavily_extract"),
        signals=_research_signals,
        extra=_no_extra,
        cites_sources=True,
        responsibility=(
            "Grounded answers that combine the PEP corpus with live web results, "
            "citing [S#] chunks and [W#] pages."
        ),
    ),
    "summary": AgentSpec(
        name="summary",
        label="Summary Agent",
        call_site=CallSite.SUMMARY,
        system_prompt=SUMMARY_PROMPT,
        tool_names=("list_documents", "get_document", "tavily_search", "tavily_extract"),
        signals=_summary_signals,
        extra=_no_extra,
        cites_sources=True,
        responsibility=(
            "Summaries of whole PEPs, of a web page the user gives, of text the user "
            "pastes, or of recent web coverage, with every point cited."
        ),
    ),
    "data": AgentSpec(
        name="data",
        label="Data Agent",
        call_site=CallSite.DATA_SQL,
        system_prompt=DATA_PROMPT,
        tool_names=("describe_schema", "run_sql"),
        signals=_data_signals,
        extra=_data_extra,
        cites_sources=False,
        responsibility=(
            "Counts, filters, lists, and timelines over PEP metadata with read-only SQL."
        ),
    ),
}


def _arguments_text(arguments: dict[str, Any]) -> str:
    return json.dumps(arguments, ensure_ascii=True, default=str)


def _source_line(entry: SourceEntry) -> str:
    if entry.kind == "chunk":
        return f"{entry.marker} ({entry.chunk_id}: PEP {entry.pep_number} > {entry.section_path})"
    return f"{entry.marker} ({entry.title} - {entry.url})"


def _clip(text: str, limit: int = MAX_LOG_ENTRY_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + f" [... {len(text) - limit} chars cut]"


# Tools served by the Tavily MCP server (their trace event is `mcp_tool_call`).
MCP_TOOLS: Final = frozenset({SEARCH_TOOL, EXTRACT_TOOL})


@dataclass
class AgentOutcome:
    answer: str
    citation_status: str
    markers: list[str]
    invalid_markers: list[str]


class AgentLoop:
    """Run one agent invocation: LCEL rounds with tool calls, then a checked answer."""

    def __init__(
        self,
        spec: AgentSpec,
        run: AgentRun,
        deps: ToolDeps,
        executor: LLMExecutor,
        *,
        max_rounds: int,
        max_calls_per_round: int,
        deadline: float | None = None,
    ) -> None:
        self.spec = spec
        self.run = run
        self.deps = deps
        self.executor = executor
        self.max_rounds = max_rounds
        self.max_calls = max_calls_per_round
        self.deadline = deadline
        self._lc_tools = [tool.as_langchain_tool() for tool in spec.tools]

    def _round_note(self, round_no: int, allow_tools: bool) -> str:
        """The round's place in the tool loop, so the agent stops searching in time
        (ADR 0040 P11; the limits themselves are ADR 0025's)."""
        if allow_tools and round_no < self.max_rounds:
            left = self.max_rounds - round_no
            return (
                f"Round {round_no} of at most {self.max_rounds} tool rounds ({left} more "
                f"after this one), with at most {self.max_calls} tool calls per round. Call "
                "tools only for evidence you still need; when the sources and tool results "
                "above can answer the task, answer now."
            )
        if allow_tools and round_no == self.max_rounds:
            return (
                f"Round {round_no} of {self.max_rounds}: this is your last tool round, with "
                f"at most {self.max_calls} tool calls. Make only the calls you still need; "
                "after this round you must answer from the evidence gathered, so if it "
                "already answers the task, answer now."
            )
        if allow_tools:
            return (
                f"The {self.max_rounds} tool rounds are used. Answer now from the sources and "
                "tool results above; a tool call made now will not run. Say what could not "
                "be checked."
            )
        return (
            "Tool calls are no longer available in this turn. Answer now from the sources "
            "and tool results above, and say what could not be checked."
        )

    async def _call_model(self, round_no: int, allow_tools: bool, extra: str) -> AIMessage:
        model = RoutedChatModel(
            executor=self.executor,
            call_site=self.spec.call_site,
            signals=self.spec.signals(self.run),
            on_route=self.run.on_route,
            on_result=self.run.on_result,
            deadline=self.deadline,
        )
        bound = model.bind_tools(self._lc_tools) if allow_tools else model
        registry = self.run.registry
        chain = (
            RunnablePassthrough.assign(sources=RunnableLambda(lambda _: registry.render()))
            | ROUND_PROMPT
            | bound
        ).with_config(run_name=f"{self.spec.name}_round_{round_no}")
        message = await chain.ainvoke(
            {
                "system": self.spec.system_prompt,
                "subtask": self.run.subtask or self.run.query,
                "query": self.run.query,
                "history": self.run.history or "(none)",
                "extra": extra,
                "tool_log": "\n".join(self.run.tool_log) or "(none yet)",
                "round_note": self._round_note(round_no, allow_tools),
            }
        )
        if not isinstance(message, AIMessage):
            raise TypeError("The routed model did not return an AI message.")
        return message

    def _tool_seconds(self) -> float:
        """Bound on one tool call: the tool limit, or less when the agent's deadline is near."""
        if self.deadline is None:
            return TOOL_TIMEOUT_SECONDS
        return max(0.5, min(TOOL_TIMEOUT_SECONDS, self.deadline - time.monotonic() - 1.0))

    async def _bounded(self, tool: AgentTool, args: Any) -> ToolOutput:
        """Run one tool. A timeout or an unexpected exception becomes a tool error."""
        seconds = self._tool_seconds()
        # Each call runs in its own task, so this deadline is local to this tool call;
        # the Tavily client keeps a 429 retry inside it (ADR 0030).
        TOOL_CALL_DEADLINE.set(time.monotonic() + seconds)
        try:
            async with asyncio.timeout(seconds):
                return encodable_output(await tool.run(args, self.deps, self.spec.name))
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            detail = f"{tool.name} did not finish in time."
            kind = "tool_timeout"
            if tool.name in MCP_TOOLS:
                return self._mcp_timeout(tool.name, args, detail, seconds)
        except Exception as error:  # noqa: BLE001 - a tool failure never ends the agent
            detail = f"{tool.name} failed with an internal error ({type(error).__name__})."
            kind = "tool_exception"
        return ToolOutput(
            tool=tool.name,
            status="error",
            summary=f"{detail} Use other evidence or say this part could not be checked.",
            trace={"status": "error", "error_kind": kind, "detail": detail},
            error={
                "agent": self.spec.name,
                "tool": tool.name,
                "error_kind": kind,
                "detail": detail,
            },
        )

    def _mcp_timeout(self, name: str, args: Any, detail: str, seconds: float) -> ToolOutput:
        """A Tavily call cut off by the agent's tool time limit is still an MCP call:
        its trace event is `mcp_tool_call` with the server and endpoint, and the Notes
        name the failed web search (rubric audit G44, ADR 0044). It is not counted
        against Tavily's own failure state, since the agent's deadline cut it off."""
        tavily = self.deps.tavily
        arguments = args.model_dump(exclude_none=True) if hasattr(args, "model_dump") else {}
        return ToolOutput(
            tool=name,
            status="error",
            summary=f"{name} failed: {detail} Answer from other sources and say web search failed.",
            trace_type="mcp_tool_call",
            trace={
                "server": "tavily",
                "endpoint": tavily.public_endpoint,
                "transport": "streamable_http",
                "tool": name,
                "arguments": arguments,
                "status": "timeout",
                "latency_ms": round(seconds * 1000, 1),
                "result_count": 0,
                "error_kind": "tool_timeout",
                "detail": f"{detail} The agent's tool time limit ({seconds:.1f} s) ended it.",
                "attempts": 1,
                "waited_seconds": 0.0,
            },
            error={
                "agent": self.spec.name,
                "tool": name,
                "error_kind": "mcp_error",
                "detail": detail,
            },
            notices=[f"Live web search failed: {detail}"],
        )

    def _not_run(self, round_no: int, name: str, reason: str, *, model_error: bool) -> None:
        run = self.run
        run.tool_log.append(f"{len(run.tool_log) + 1}. {name} was not run: {reason}")
        run.tracer.emit(
            "tool_call",
            node=self.spec.name,
            agent=self.spec.name,
            tool=name,
            round=round_no,
            status="not_run",
            detail=reason,
        )
        if model_error:
            error = {
                "agent": self.spec.name,
                "tool": name,
                "error_kind": "tool_not_run",
                "detail": reason,
                "hop": run.hop,
                "retryable": False,
            }
            run.errors.append(error)
            run.tracer.emit("agent_error", node=self.spec.name, **error)

    def _over_limit_notice(self, round_no: int, names: Sequence[str]) -> None:
        notice = (
            f"The {self.spec.label} asked for {self.max_calls + len(names)} tool calls in "
            f"round {round_no}; {len(names)} beyond the limit of {self.max_calls} per round "
            f"(AGENT_MAX_TOOL_CALLS_PER_ROUND) were not run: {', '.join(names)}."
        )
        self.run.notice(notice)
        self.run.tracer.emit("notice", node=self.spec.name, agent=self.spec.name, text=notice)

    @staticmethod
    def _stop_if_cancelled() -> None:
        """Re-raise a cancellation that a child absorbed (final-review R7, ADR 0040 P5).

        A tool call's cleanup, such as a stateful MCP session's closing DELETE, can
        finish normally after the turn was cancelled; the loop then must not start
        more work, such as another model call that nobody reads."""
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError

    async def _execute(
        self,
        round_no: int,
        calls: Sequence[Mapping[str, Any]],
        malformed: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        """Run a round's tool calls concurrently; record each in call order as soon as it
        and every earlier call are done, so finished work survives a later deadline."""
        allowed = {tool.name: tool for tool in self.spec.tools}
        planned: list[tuple[str, AgentTool | None, Any, str | None]] = []
        for index, call in enumerate(calls):
            name = str(call.get("name"))
            if index >= self.max_calls:
                reason = (
                    f"at most {self.max_calls} tool calls run per round "
                    "(AGENT_MAX_TOOL_CALLS_PER_ROUND)."
                )
                planned.append((name, None, None, reason))
                continue
            tool = allowed.get(name)
            if tool is None:
                planned.append((name, None, None, "this tool is not available to this agent."))
                continue
            try:
                args = tool.args_model.model_validate(call.get("args") or {})
            except ValidationError as error:
                fields = sorted({".".join(str(p) for p in e["loc"]) for e in error.errors()})
                planned.append((name, tool, None, f"invalid arguments: {', '.join(fields)}."))
                continue
            planned.append((name, tool, args, None))
        tasks = {
            index: asyncio.create_task(self._bounded(tool, args))
            for index, (_, tool, args, problem) in enumerate(planned)
            if tool is not None and problem is None
        }
        try:
            for index, (name, _, args, problem) in enumerate(planned):
                if problem is not None:
                    self._not_run(round_no, name, problem, model_error=index < self.max_calls)
                    continue
                output = await tasks[index]
                self._stop_if_cancelled()
                self._record(round_no, name, args.model_dump(exclude_none=True), output)
        finally:
            for task in tasks.values():
                if not task.done():
                    task.cancel()
        dropped = [name for name, *_ in planned[self.max_calls :]]
        if dropped:
            self._over_limit_notice(round_no, dropped)
        for call in malformed:
            self._not_run(
                round_no, str(call.get("name") or "unnamed tool"), NOT_JSON, model_error=True
            )

    def _record(self, round_no: int, name: str, arguments: dict[str, Any], out: ToolOutput) -> None:
        run = self.run
        entries = [
            run.registry.add_chunk(chunk, agent=run.agent, tool=out.tool, retrieval=meta)
            for chunk, meta in out.chunks
        ] + [run.registry.add_web(result, agent=run.agent, tool=out.tool) for result in out.web]
        if name not in run.tools_used:
            run.tools_used.append(name)
        for event_type, event in out.extra_events:
            run.tracer.emit(event_type, node=run.agent, agent=run.agent, **event)
        payload: dict[str, Any] = {
            "node": run.agent,
            "agent": run.agent,
            "tool": name,
            "round": round_no,
            "markers": [entry.marker for entry in entries],
            **out.trace,
        }
        if out.trace_type == "rag_retrieval":
            payload["chunks"] = [
                {
                    "marker": entry.marker,
                    "chunk_id": entry.chunk_id,
                    "pep_number": entry.pep_number,
                    "section_path": entry.section_path,
                    **meta,
                }
                for entry, (_, meta) in zip(entries, out.chunks, strict=False)
            ]
        elif out.trace_type == "tool_call":
            payload.setdefault("arguments", arguments)
        run.tracer.emit(out.trace_type, **payload)
        if out.error is not None:
            error = {**out.error, "hop": run.hop, "retryable": True}
            run.errors.append(error)
            run.tracer.emit("agent_error", node=run.agent, **error)
        for text in out.notices:
            run.notice(text)
        if out.sql_error:
            run.sql_error_count += 1
        if out.document_text:
            run.document_texts.append(out.document_text)
        sources = ", ".join(_source_line(entry) for entry in entries)
        shown = _clip(_arguments_text(arguments), MAX_LOG_ARGUMENT_CHARS)
        line = f"{len(run.tool_log) + 1}. {name}({shown}) -> {out.summary}"
        if sources:
            line += f" New sources: {sources}."
        if out.notices:
            line += " Notices: " + " ".join(out.notices)
        run.tool_log.append(_clip(line))

    def _round_limit_cut(
        self, round_no: int, calls: Sequence[Mapping[str, Any]], malformed: Sequence[Any]
    ) -> None:
        """The answer round still asked for tools: none of them runs, and the guard is
        disclosed (ADR 0025)."""
        reason = (
            f"the agent's limit of {self.max_rounds} tool rounds (AGENT_MAX_TOOL_ROUNDS) "
            "was reached"
        )
        for call in [*calls, *malformed]:
            self._not_run(round_no, str(call.get("name")), reason, model_error=False)
        notice = (
            f"The {self.spec.label} reached its limit of {self.max_rounds} tool rounds "
            "(AGENT_MAX_TOOL_ROUNDS) and asked for more tool calls, which were not run; it "
            "answered from the evidence gathered so far."
        )
        self.run.notice(notice)
        self.run.tracer.emit("notice", node=self.spec.name, agent=self.spec.name, text=notice)

    async def answer(self) -> AgentOutcome:
        extra = await self.spec.extra(self.run, self.deps)
        text = ""
        for round_no in range(1, self.max_rounds + 2):
            # The answer round (max_rounds + 1) keeps the tools bound, but runs none.
            message = await self._call_model(round_no, True, extra)
            self._stop_if_cancelled()
            self.run.rounds = round_no
            calls = list(message.tool_calls)
            malformed = list(message.invalid_tool_calls)
            if not calls and not malformed:
                text = str(message.text)
                break
            if round_no <= self.max_rounds:
                await self._execute(round_no, calls, malformed)
                self._stop_if_cancelled()
                continue
            self._round_limit_cut(round_no, calls, malformed)
            # Text sent with a tool call is a preamble ("Let me check one more
            # source..."), not an answer, so it is dropped and one last call without
            # tools writes the answer (review finding B5).
            message = await self._call_model(round_no + 1, False, extra)
            self._stop_if_cancelled()
            text = str(message.text)
        checked = check_markers(text, self.run.registry)
        self.run.tracer.emit(
            "citation_check",
            node=self.spec.name,
            stage="agent",
            agent=self.spec.name,
            status=checked.status,
            markers=checked.markers,
            invalid_markers=checked.invalid_markers,
        )
        return AgentOutcome(
            answer=checked.answer,
            citation_status=checked.status,
            markers=checked.markers,
            invalid_markers=checked.invalid_markers,
        )


def agent_result(
    run: AgentRun,
    outcome: AgentOutcome | None,
    *,
    spec: AgentSpec,
    started: float,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The `agent_results` entry stored in graph state (plain JSON values)."""
    if outcome is None:
        status = "failed"
    elif run.errors or (
        spec.cites_sources
        and outcome.citation_status == "uncited"
        # A summary of text the user pasted is attributed to the user, not a marker.
        and USER_TEXT_ATTRIBUTION not in outcome.answer
    ):
        status = "partial"
    else:
        status = "ok"
    providers = sorted({call["provider"] for call in run.llm_calls if call.get("provider")})
    return {
        "agent": run.agent,
        "label": spec.label,
        "hop": run.hop,
        "subtask": run.subtask,
        "status": status,
        "answer": outcome.answer if outcome else "",
        "citation_status": outcome.citation_status if outcome else None,
        "markers": outcome.markers if outcome else [],
        "invalid_markers": outcome.invalid_markers if outcome else [],
        "tools_used": list(run.tools_used),
        "notices": list(run.notices),
        "error": error,
        "rounds": run.rounds,
        "llm_calls": len(run.llm_calls),
        "providers": providers,
        "agent_ms": round((time.monotonic() - started) * 1000, 1),
    }
