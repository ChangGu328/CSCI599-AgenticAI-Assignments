"""The tool policy of the agent (guardrail layer, plan Section 6; check T-SAFE-02).

The agent's tools are typed ledger operations only, registered by name with a closed argument model
whose fields carry their ranges. Everything else is denied by default:

- a tool that is not registered is denied;
- arguments that fail the tool's model (an unknown field, a wrong type, a value out of range) are
  denied, and the handler is not called;
- no tool may pay or change bank details: the registry refuses such a tool when it is registered;
- per-case budgets of steps, tool calls, model tokens and time stop a case that would exceed them.

Every request, allowed or denied, writes a tool-call event with its arguments and result.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError

from servicekit.settings import Limit, Problems
from servicekit.trace import TraceWriter

_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{2,47}")
# Words that mark a capability no agent tool may have.
FORBIDDEN_CAPABILITIES = ("pay", "payment", "bank", "transfer", "refund", "remit")
ALLOWED_CATEGORIES = frozenset({"ledger_read", "ledger_compute", "retrieval", "vendor_contact"})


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
        words = set(spec.name.split("_"))
        if words & set(FORBIDDEN_CAPABILITIES):
            raise ToolRegistrationError(f"no agent tool may pay or change bank details: {spec.name}")
        if spec.category not in ALLOWED_CATEGORIES:
            raise ToolRegistrationError(f"tool category {spec.category!r} is not allowed")
        if spec.name in self._tools:
            raise ToolRegistrationError(f"tool {spec.name} is registered twice")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))


# Budget limits come from configuration, only within these ranges (plan Section 6).
STEP_LIMIT = Limit("A4_CASE_MAX_STEPS", 20, 1, 60)
TOOL_CALL_LIMIT = Limit("A4_CASE_MAX_TOOL_CALLS", 40, 1, 120)
TOKEN_LIMIT = Limit("A4_CASE_MAX_MODEL_TOKENS", 200_000, 1_000, 1_000_000)
SECONDS_LIMIT = Limit("A4_CASE_MAX_SECONDS", 600, 10, 3_600)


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
    budget: CaseBudget
    clock: Callable[[], float] = time.monotonic
    steps: int = 0
    tool_calls: int = 0
    model_tokens: int = 0
    started: float = field(default=-1.0)

    def __post_init__(self) -> None:
        if self.started < 0:
            self.started = self.clock()

    def check(self) -> None:
        if self.steps >= self.budget.max_steps:
            raise BudgetExhaustedError("step budget exhausted")
        if self.tool_calls >= self.budget.max_tool_calls:
            raise BudgetExhaustedError("tool-call budget exhausted")
        if self.model_tokens >= self.budget.max_model_tokens:
            raise BudgetExhaustedError("model-token budget exhausted")
        if self.clock() - self.started >= self.budget.max_seconds:
            raise BudgetExhaustedError("time budget exhausted")


class ToolPolicy:
    """The only way the agent's tool requests reach a handler."""

    def __init__(self, registry: ToolRegistry, trace: TraceWriter) -> None:
        self._registry = registry
        self._trace = trace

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
            self._trace.write(
                "tool_call",
                case_id=str(case_id) if case_id is not None else None,
                run_id=run_id,
                node=node,
                tool=name if _TOOL_NAME.fullmatch(name) else "unregistered_tool",
                allowed=allowed,
                arguments=dict(raw_arguments),
                result=result,
                denial_reason=reason,
            )

        spec = self._registry.get(name)
        if spec is None:
            record(False, None, "tool is not registered")
            raise ToolDeniedError("tool is not registered")
        try:
            arguments = spec.arguments.model_validate(dict(raw_arguments))
        except ValidationError as error:
            reason = f"arguments refused: {len(error.errors())} problem(s)"
            record(False, None, reason)
            raise ToolDeniedError(reason) from None
        meter.check()
        meter.tool_calls += 1
        result = spec.handler(arguments)
        record(True, result.model_dump(mode="json"), None)
        return result
