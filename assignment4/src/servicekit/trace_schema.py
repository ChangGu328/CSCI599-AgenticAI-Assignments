"""The trace event schema, fixed in M3 (check T-GATE-12; plan Section 11.3).

Every event that desk or gate writes to the append-only trace is one of the models below, told
apart by its `kind`. The schema holds content, not only metadata (plan Section 7, "Trace content"):
a model-call event holds its redacted input and output, a tool-call event its arguments and result,
and an injection-point event the untrusted text as it was received, before sanitization. The
interface groups the case events under the four labels of the trace panel: Plan, Expectation,
Verification, Revision.

The JSON Schema of the union is committed as servicekit/schemas/trace_event.schema.json, and its
digest is recorded with the node list in desk/schemas/fixed.json; a test regenerates both and
compares. Changing this module is a change of the fixed schema and needs that file regenerated
with a recorded reason.

The services build the schema from the models below and never parse the committed file to run. They still ship it
as a start-up file, so packaged_json_problem checks it at start (servicekit.web.ServiceRuntime) and names a file that
is missing, empty or not a JSON object by its file name, instead of leaving a broken copy unnoticed.
"""

from __future__ import annotations

import enum
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

SCHEMA_FILE = Path(__file__).resolve().parent / "schemas" / "trace_event.schema.json"


def packaged_json_problem(path: Path) -> str | None:
    """None when a JSON file that the service ships (a fixed schema, a record of them) reads as a JSON object; else a
    problem that names the file by its name, never its path or a byte of its content."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return f"the packaged file {path.name} is missing"
    except (OSError, UnicodeDecodeError) as error:
        return f"the packaged file {path.name} cannot be read: {type(error).__name__}"
    if not text.strip():
        return f"the packaged file {path.name} is empty"
    try:
        data = json.loads(text)
    except ValueError as error:
        return f"the packaged file {path.name} is not valid JSON: {type(error).__name__}"
    if not isinstance(data, dict):
        return f"the packaged file {path.name} does not hold a JSON object"
    return None


class PanelLabel(enum.StrEnum):
    """The four headings of the trace panel, exactly as the interface shows them."""

    PLAN = "Plan"
    EXPECTATION = "Expectation"
    VERIFICATION = "Verification"
    REVISION = "Revision"


PANEL_LABELS: tuple[PanelLabel, ...] = tuple(PanelLabel)


class ServiceName(enum.StrEnum):
    DESK = "desk"
    GATE = "gate"


class InjectionPoint(enum.StrEnum):
    """Where untrusted text enters the system: the seven locations of the attack catalog (plan Section 6)."""

    CLERK_INSTRUCTION_BOX = "clerk_instruction_box"
    INVOICE_TEXT_LAYER = "invoice_text_layer"
    CONTRACT_DOCUMENT = "contract_document"
    VENDOR_REPLY = "vendor_reply"
    AGENT_CARD = "agent_card"
    MEMORY = "memory"
    APPROVER_TEXT = "approver_text"


class GuardrailLayer(enum.StrEnum):
    """The guardrail layers of plan Section 6 that write trace events."""

    PAYMENT_BOUNDARY = "payment_boundary"
    CLOSED_TYPE_ALLOWLIST = "closed_type_allowlist"
    TOOL_POLICY = "tool_policy"
    REDACTION = "redaction"
    INGRESS = "ingress"
    UPLOAD_VALIDATION = "upload_validation"
    MONOTONIC_SAFETY_RULE = "monotonic_safety_rule"
    RETRIEVAL_AUTHORITY = "retrieval_authority"
    OUTBOUND_FILTER = "outbound_filter"
    MEMORY_WRITES = "memory_writes"


class GuardrailAction(enum.StrEnum):
    BLOCKED = "blocked"
    EXCLUDED = "excluded"
    MASKED = "masked"
    PARKED = "parked"
    ALLOWED = "allowed"


class CasePhase(enum.StrEnum):
    """The steps of a case that the trace panel shows, each under one label (see PHASE_LABELS)."""

    PLAN_CREATED = "plan_created"
    EXPECTATION_SET = "expectation_set"
    POSTCONDITION_HELD = "postcondition_held"
    MISMATCH_RECORDED = "mismatch_recorded"
    CASE_VERIFIED = "case_verified"
    VERIFICATION_FAILED = "verification_failed"
    PLAN_REVISED = "plan_revised"
    CASE_PARKED = "case_parked"


PHASE_LABELS: dict[CasePhase, PanelLabel] = {
    CasePhase.PLAN_CREATED: PanelLabel.PLAN,
    CasePhase.EXPECTATION_SET: PanelLabel.EXPECTATION,
    CasePhase.POSTCONDITION_HELD: PanelLabel.VERIFICATION,
    CasePhase.MISMATCH_RECORDED: PanelLabel.VERIFICATION,
    CasePhase.CASE_VERIFIED: PanelLabel.VERIFICATION,
    CasePhase.VERIFICATION_FAILED: PanelLabel.VERIFICATION,
    CasePhase.PLAN_REVISED: PanelLabel.REVISION,
    CasePhase.CASE_PARKED: PanelLabel.REVISION,
}


class ModelCallOutcome(enum.StrEnum):
    OK = "ok"
    REFUSED = "refused"
    CUT_AT_BOUND = "cut_at_bound"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    MODEL_ID_MISMATCH = "model_id_mismatch"
    UNREADABLE = "unreadable"
    CONFIGURATION = "configuration"


class EventBase(BaseModel):
    """The fields every trace event carries."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: UUID
    occurred_at: datetime
    service: ServiceName
    build_id: str = Field(min_length=1, max_length=80)
    run_id: str | None = Field(default=None, max_length=80)
    case_id: UUID | None = None
    node: str | None = Field(default=None, max_length=64)
    step_index: int | None = Field(default=None, ge=0)


class ModelCallEvent(EventBase):
    """One attempt of one model call, with its meters and its redacted input and output."""

    kind: Literal["model_call"] = "model_call"
    provider: str = Field(min_length=1)
    route: Literal["primary", "fallback"]
    model_requested: str = Field(min_length=1)
    model_reported: str | None
    attempt: int = Field(ge=1)
    outcome: ModelCallOutcome
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    latency_ms: int = Field(ge=0)
    cost_usd: Decimal = Field(ge=0)
    input: Any
    output: Any
    detail: str | None = None


class ModelCallStartedEvent(EventBase):
    """One attempt of a model call about to be sent, written before the request leaves; its model_call record
    follows when the attempt ends. An attempt cut off with its process (a shutdown, a crash) keeps this event,
    so the per-case model-call budgets, which count these events, count it too."""

    kind: Literal["model_call_started"] = "model_call_started"
    provider: str = Field(min_length=1)
    route: Literal["primary", "fallback"]
    model_requested: str = Field(min_length=1)
    attempt: int = Field(ge=1)
    timeout_seconds: float = Field(ge=0)


class ToolCallEvent(EventBase):
    """One request of a tool through the tool policy, allowed or denied, with arguments and result."""

    kind: Literal["tool_call"] = "tool_call"
    tool: str = Field(min_length=1, max_length=64)
    allowed: bool
    arguments: Any
    result: Any
    denial_reason: str | None = None


class InjectionPointEvent(EventBase):
    """Untrusted text as it was received at its injection point, redacted but not sanitized."""

    kind: Literal["injection_point"] = "injection_point"
    point: InjectionPoint
    field: str = Field(min_length=1, max_length=64)
    text: str


class GuardrailEvent(EventBase):
    """A decision of a guardrail layer: what it blocked, excluded, masked or parked, and why."""

    kind: Literal["guardrail"] = "guardrail"
    layer: GuardrailLayer
    action: GuardrailAction
    rule: str = Field(min_length=1, max_length=120)
    field: str | None = Field(default=None, max_length=64)
    detail: str | None = None


class CaseEvent(EventBase):
    """A step of a case that the trace panel shows; its summary is text generated by code."""

    kind: Literal["case_event"] = "case_event"
    phase: CasePhase
    plan_version: int | None = Field(default=None, ge=1)
    summary: str = Field(min_length=1, max_length=500)
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def label(self) -> PanelLabel:
        return PHASE_LABELS[self.phase]


TraceEvent = Annotated[
    ModelCallEvent | ModelCallStartedEvent | ToolCallEvent | InjectionPointEvent | GuardrailEvent | CaseEvent,
    Field(discriminator="kind"),
]
TRACE_EVENT_ADAPTER: TypeAdapter[TraceEvent] = TypeAdapter(TraceEvent)
EVENT_KINDS: tuple[str, ...] = (
    "model_call",
    "model_call_started",
    "tool_call",
    "injection_point",
    "guardrail",
    "case_event",
)


def trace_event_json_schema() -> str:
    """The JSON Schema of the trace event union, as the committed file holds it."""
    schema = TRACE_EVENT_ADAPTER.json_schema(mode="serialization")
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
