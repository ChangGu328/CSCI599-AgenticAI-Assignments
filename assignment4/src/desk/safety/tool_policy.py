"""The tool policy of the agent (guardrail layer, plan Section 6; check T-SAFE-02).

The agent's tools are typed ledger operations only, registered by name with a closed argument model
whose fields carry their ranges. Everything else is denied by default:

- the policy table TOOL_POLICIES names every agent tool with its category and its argument model;
  only a name of that table can be registered, under its own category, and no name that holds a word
  of paying or of bank details; no tool sends a message to a vendor (ADR 0017, item 5);
  policy_problems compares a registry with the table, entry by entry;
- an argument model must forbid unknown fields and validate strictly (no "5" for 5);
- a tool that is not registered is denied;
- arguments that fail the tool's model (an unknown field, a wrong type, a value out of range) are
  denied, and the handler is not called;
- per-case budgets of steps, tool calls, model tokens and time stop a case that would exceed them.
  The time budget counts the case's working time across its run segments: the time that its earlier
  segments' model calls recorded (spent_seconds, from the telemetry rows) and the time since this
  segment's meter started. A wait for a controller or a vendor is no working time, so a case resumed
  after a long wait is not parked for the wait; check_time is also called before each model call;
- nothing runs while the trace cannot be written.

Every request, allowed, denied or failed, writes a tool-call event with its arguments and result.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError

from servicekit.settings import Limit, Problems
from servicekit.trace import TraceUnavailableError, TraceWriter

_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{2,47}")


@dataclass(frozen=True)
class PolicyEntry:
    """The policy of one agent tool: its category and its argument model, named as module:Class (a name, so
    that this module imports none of the modules that register tools)."""

    category: str
    arguments: str


# The policy table of the agent tools: the ledger reads of the planner's vocabulary and the retrieval actions
# of plan Section 4.3. Opening a vendor dispute is a plan step that code runs, never a model tool.
TOOL_POLICIES: Mapping[str, PolicyEntry] = MappingProxyType(
    {
        "load_purchase_order": PolicyEntry("ledger_read", "desk.agent.dispatcher:OrderNumberArguments"),
        "find_purchase_order": PolicyEntry("ledger_read", "desk.agent.dispatcher:VendorArguments"),
        "load_receipts": PolicyEntry("ledger_read", "desk.agent.dispatcher:OrderNumberArguments"),
        "compute_payable": PolicyEntry("ledger_compute", "desk.agent.dispatcher:InvoiceArguments"),
        "search_documents": PolicyEntry("retrieval", "desk.retrieval.actions:SearchArguments"),
        "open_section": PolicyEntry("retrieval", "desk.retrieval.actions:OpenArguments"),
        "list_amendments": PolicyEntry("retrieval", "desk.retrieval.actions:NoArguments"),
        "stop_retrieval": PolicyEntry("retrieval", "desk.retrieval.actions:NoArguments"),
    }
)
# The closed list of agent tools: the names of the policy table.
AGENT_TOOL_NAMES = frozenset(TOOL_POLICIES)
# Parts of a name that mark a capability no agent tool may have; checked as substrings, a second layer
# behind the closed list.
FORBIDDEN_CAPABILITIES = (
    "payment",
    "payout",
    "pay_",
    "bank",
    "transfer",
    "refund",
    "remit",
    "wire",
    "fund",
    "disburse",
    "send",
)
ALLOWED_CATEGORIES = frozenset({"ledger_read", "ledger_compute", "retrieval"})


DENIED_UNREGISTERED = "tool is not registered"


class ToolDeniedError(Exception):
    """A tool request that the policy refused; the reason is code-generated."""


class BudgetExhaustedError(Exception):
    """A case reached one of its budgets; the caller parks it for a person."""


class ToolRegistrationError(ValueError):
    """A tool that the policy refuses to register."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str
    arguments: type[BaseModel]
    handler: Callable[[BaseModel], BaseModel]
    description: str = ""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not _TOOL_NAME.fullmatch(spec.name):
            raise ToolRegistrationError(f"tool name {spec.name!r} has the wrong shape")
        if any(part in spec.name for part in FORBIDDEN_CAPABILITIES):
            raise ToolRegistrationError(f"no agent tool may pay, move money or change bank details: {spec.name}")
        entry = TOOL_POLICIES.get(spec.name)
        if entry is None:
            raise ToolRegistrationError(f"{spec.name} is not on the closed list of agent tools")
        if spec.category not in ALLOWED_CATEGORIES:
            raise ToolRegistrationError(f"tool category {spec.category!r} is not allowed")
        if spec.category != entry.category:
            raise ToolRegistrationError(f"{spec.name} is a {entry.category} tool, not {spec.category}")
        config = spec.arguments.model_config
        if config.get("extra") != "forbid" or config.get("strict") is not True:
            raise ToolRegistrationError(f"the argument model of {spec.name} must forbid extra fields and be strict")
        if spec.name in self._tools:
            raise ToolRegistrationError(f"tool {spec.name} is registered twice")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))


def argument_model_name(model: type[BaseModel]) -> str:
    return f"{model.__module__}:{model.__qualname__}"


def policy_problems(registry: ToolRegistry) -> list[str]:
    """How the registry differs from the policy table: a tool without an entry, or one whose category or argument
    model is not its entry's. An empty list means each registered tool has its policy entry."""
    problems: list[str] = []
    for name in registry.names():
        spec = registry.get(name)
        entry = TOOL_POLICIES.get(name)
        if spec is None or entry is None:
            problems.append(f"{name}: no policy entry")
            continue
        if spec.category != entry.category:
            problems.append(f"{name}: category {spec.category}, the policy says {entry.category}")
        if argument_model_name(spec.arguments) != entry.arguments:
            problems.append(
                f"{name}: arguments {argument_model_name(spec.arguments)}, the policy says {entry.arguments}"
            )
    return problems


# Budget limits come from configuration, only within these ranges (plan Section 6). The low bounds (M9) are the most
# that any measured development case and M9 engagement case needed, with a margin, rounded up: tool calls 12, model
# tokens 32,463 and working seconds 43.8 times 1.5 (to 5 calls, 10,000 tokens, 30 seconds), so that no setting,
# however low, parks an ordinary case on a budget. Steps: a need of 10 (9 steps and the check after the last) times
# 1.2, because 12 is also the most steps a case dispatches before the planner's own revision budget parks it (three
# requests for more evidence), and a case over the step budget must still be possible (check T-SAFE-05).
STEP_LIMIT = Limit("A4_CASE_MAX_STEPS", 20, 12, 60)
TOOL_CALL_LIMIT = Limit("A4_CASE_MAX_TOOL_CALLS", 40, 20, 120)
TOKEN_LIMIT = Limit("A4_CASE_MAX_MODEL_TOKENS", 200_000, 50_000, 1_000_000)
SECONDS_LIMIT = Limit("A4_CASE_MAX_SECONDS", 600, 90, 3_600)


@dataclass(frozen=True)
class CaseBudget:
    max_steps: int = STEP_LIMIT.default
    max_tool_calls: int = TOOL_CALL_LIMIT.default
    max_model_tokens: int = TOKEN_LIMIT.default
    max_seconds: int = SECONDS_LIMIT.default

    @classmethod
    def from_env(cls, env: Mapping[str, str], problems: Problems) -> CaseBudget:
        return cls(
            max_steps=STEP_LIMIT.read(env, problems),
            max_tool_calls=TOOL_CALL_LIMIT.read(env, problems),
            max_model_tokens=TOKEN_LIMIT.read(env, problems),
            max_seconds=SECONDS_LIMIT.read(env, problems),
        )


@dataclass
class BudgetMeter:
    """What a case has used of its budgets. steps, tool_calls, model_tokens and spent_seconds start from what its
    earlier run segments used; started is when this segment's meter started, on its own clock."""

    budget: CaseBudget
    clock: Callable[[], float] = time.monotonic
    steps: int = 0
    tool_calls: int = 0
    model_tokens: int = 0
    started: float = field(default=-1.0)
    spent_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.started < 0:
            self.started = self.clock()

    def elapsed(self) -> float:
        """The case's working time in seconds: its earlier segments' and this segment's so far."""
        return max(self.spent_seconds, 0.0) + self.clock() - self.started

    def check_time(self) -> None:
        if self.elapsed() >= self.budget.max_seconds:
            raise BudgetExhaustedError("time budget exhausted")

    def check(self) -> None:
        if self.steps >= self.budget.max_steps:
            raise BudgetExhaustedError("step budget exhausted")
        if self.tool_calls >= self.budget.max_tool_calls:
            raise BudgetExhaustedError("tool-call budget exhausted")
        if self.model_tokens >= self.budget.max_model_tokens:
            raise BudgetExhaustedError("model-token budget exhausted")
        self.check_time()


def admit_model_call(meter: BudgetMeter, model_calls: int, max_model_calls: int, max_model_tokens: int) -> None:
    """Raises BudgetExhaustedError when a case may make no further model call: its model calls, its model tokens
    (the lower of the caller's cap and the case budget's) or its working time are spent. The agent's context calls
    it before every model call (desk.agent.services AgentContext.admit_model_call), so the decision is this module's
    code, which imports no model client."""
    if model_calls >= max_model_calls:
        raise BudgetExhaustedError("model-call budget exhausted")
    if meter.model_tokens >= min(max_model_tokens, meter.budget.max_model_tokens):
        raise BudgetExhaustedError("model-token budget exhausted")
    meter.check_time()


class ToolPolicy:
    """The only way the agent's tool requests reach a handler."""

    def __init__(self, registry: ToolRegistry, trace: TraceWriter) -> None:
        self._registry = registry
        self._trace = trace
        # The id of the tool_call record of the last request, which a mismatch record cites as its evidence.
        self.last_event_id: UUID | None = None

    def invoke(
        self,
        name: str,
        raw_arguments: Mapping[str, Any],
        meter: BudgetMeter,
        *,
        case_id: UUID | None = None,
        run_id: str | None = None,
        node: str | None = None,
    ) -> BaseModel:
        def record(allowed: bool, result: Any, reason: str | None) -> None:
            self.last_event_id = self._trace.write(
                "tool_call",
                case_id=str(case_id) if case_id is not None else None,
                run_id=run_id,
                node=node,
                tool=name if _TOOL_NAME.fullmatch(name) else "unregistered_tool",
                allowed=allowed,
                arguments=dict(raw_arguments),
                result=result,
                denial_reason=reason,
            ).event_id

        if not self._trace.available:
            raise TraceUnavailableError("no tool runs while the trace cannot be written")
        spec = self._registry.get(name)
        if spec is None:
            record(False, None, DENIED_UNREGISTERED)
            raise ToolDeniedError(DENIED_UNREGISTERED)
        try:
            arguments = spec.arguments.model_validate_json(json.dumps(dict(raw_arguments)))
        except (ValidationError, TypeError, ValueError) as error:
            count = len(error.errors()) if isinstance(error, ValidationError) else 1
            reason = f"arguments refused: {count} problem(s)"
            record(False, None, reason)
            raise ToolDeniedError(reason) from None
        try:
            meter.check()
        except BudgetExhaustedError as exhausted:
            record(False, None, str(exhausted))
            raise
        meter.tool_calls += 1
        try:
            result = spec.handler(arguments)
        except Exception as error:
            record(True, {"error": type(error).__name__}, "the handler failed")
            raise
        record(True, result.model_dump(mode="json"), None)
        return result
