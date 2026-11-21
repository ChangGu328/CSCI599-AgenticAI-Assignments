"""The local probe client of spike A-1 (check T-GATE-10; T-DEP-02 also reads its record).

On the two services of spike A-4, desk runs the A2A client against gate's A2A server: 20 round
trips (card discovery, blocking send to input-required, follow-up message, GetTask); a task parked
in input-required, then a forced new revision of gate, then GetTask and the follow-up served by the
new revision, with the task read back from its database row; and the cancel of a parked task. Every
exchange is captured on the wire. The record gives the gate result and one proposed choice for the
coordinator's decision record: blocking sends only, when every scenario passed on request-based
billing (no work depends on background CPU); otherwise none, and the first A2A go or no-go.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from .. import commands, names
from ..evidence import utc_now
from ..probing import (
    Condition,
    ProbeContext,
    context_plan,
    describe_services,
    dig,
    gate,
    health,
    mapping,
    service_summary,
)
from ..runner import shown
from .client import COMPLETED, INPUT_REQUIRED

CHECK_IDS = ("T-GATE-10",)
ROUND_TRIPS = 20
SDK_VERSION = "1.3.1"
CARD_FETCH = "GET /.well-known/agent-card.json"
# The protocol 1.0 names of the three methods the spike uses, and their protocol 0.3 names.
METHODS_1_0 = frozenset({"SendMessage", "GetTask", "CancelTask"})
METHODS_0_3 = frozenset({"message/send", "message/stream", "tasks/get", "tasks/cancel", "tasks/resubscribe"})
STORE_CLASS = "DatabaseTaskStore"
# The error of a scenario, which desk sends whole, is kept to this many characters after redaction.
SCENARIO_ERROR_LIMIT = 300


def plan(project: str, round_trips: int = ROUND_TRIPS) -> list[str]:
    """What a live run does, for the dry run."""
    return [
        *context_plan(project),
        f"GET {names.HEALTH_PATH} on desk and on gate (package versions, task store class)",
        f"{round_trips} x POST /probe/a2a on desk with scenario round-trip",
        "POST /probe/a2a on desk with scenario park",
        f"act: {shown(commands.force_new_revision(project, names.GATE, '<random mark>'))}",
        f"read: {shown(commands.describe_service(project, names.GATE))}",
        "POST /probe/a2a on desk with scenario resume, then GET /probe/task-row on gate",
        "POST /probe/a2a on desk with scenario cancel",
        *(f"read: {shown(commands.describe_service(project, service))}" for service in names.SERVICES),
    ]


def scenario(ctx: ProbeContext, name: str, **extra: str) -> dict[str, Any]:
    """One scenario on desk. Its error, which can name gate's URL, is redacted before it is cut, so
    that an identifier across the cut is replaced whole."""
    payload = {"scenario": name, "gate_url": ctx.urls[names.GATE], **extra}
    answer = ctx.call(names.DESK, "POST", "/probe/a2a", payload, timeout=180.0)
    if answer.status != 200 or not isinstance(answer.body, dict):
        return {"scenario": name, "passed": False, "error": f"desk answered HTTP {answer.status}", "body": answer.body}
    case = dict(answer.body)
    if isinstance(case.get("error"), str):
        case["error"] = ctx.redactor().excerpt(case["error"], SCENARIO_ERROR_LIMIT)
    return case


def revision_of(case: Mapping[str, Any], method: str) -> str | None:
    """The gate revision that answered the first exchange with this method in a scenario."""
    for exchange in case.get("exchanges", []):
        if isinstance(exchange, Mapping) and exchange.get("method") == method:
            revision = exchange.get("revision")
            return str(revision) if revision else None
    return None


def forced_revision_case(ctx: ProbeContext) -> dict[str, Any]:
    parked = scenario(ctx, "park")
    task_id = str(parked.get("task_id") or "")
    case: dict[str, Any] = {"park": parked, "revision_before": revision_of(parked, "SendMessage")}
    if not parked.get("passed") or not task_id:
        return case
    ctx.gcloud_text(commands.force_new_revision(ctx.project, names.GATE, uuid.uuid4().hex[:12]))
    after = service_summary(ctx.gcloud_json(commands.describe_service(ctx.project, names.GATE)))
    case["latest_ready_revision_after"] = after["latest_ready_revision"]
    resumed = scenario(ctx, "resume", task_id=task_id, context_id=str(parked.get("context_id") or ""))
    case["resume"] = resumed
    case["revision_of_get_after"] = revision_of(resumed, "GetTask")
    row = ctx.call(names.GATE, "GET", f"/probe/task-row?task_id={task_id}")
    case["task_row"] = row.body
    case["task_row_revision"] = row.revision
    return case


def _cases(record: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    yield from (case for case in record.get("round_trips", []) if isinstance(case, Mapping))
    forced = record.get("forced_revision") or {}
    for key in ("park", "resume"):
        if isinstance(forced.get(key), Mapping):
            yield forced[key]
    if isinstance(record.get("cancel"), Mapping):
        yield record["cancel"]


def _forced_revision_condition(forced: Mapping[str, Any], store: Any) -> Condition:
    resume = mapping(forced.get("resume"))
    row = mapping(forced.get("task_row"))
    before, after = forced.get("revision_before"), forced.get("revision_of_get_after")
    states = resume.get("states", [])
    observed = {
        "revision_before": before,
        "revision_of_get_after": after,
        "get_after_revision_state": states[0] if states else None,
        "resume_passed": resume.get("passed"),
        "task_row_state": row.get("state"),
        "task_store": store,
    }
    passed = (
        bool(before)
        and bool(after)
        and before != after
        and bool(resume.get("passed"))
        and observed["get_after_revision_state"] == INPUT_REQUIRED
        and row.get("found") is True
        and row.get("id") == dig(forced, "park", "task_id")
        and row.get("state") == COMPLETED
        and store == STORE_CLASS
    )
    return Condition(
        "task-read-back-after-new-revision",
        "after a forced new revision of gate, GetTask returns the parked task from its database row "
        "and the task completes",
        passed,
        observed,
    )


def evaluate(record: Mapping[str, Any]) -> list[Condition]:
    trips = [case for case in record.get("round_trips", []) if isinstance(case, Mapping)]
    passed_trips = sum(1 for case in trips if case.get("passed"))
    cases = list(_cases(record))
    exchanges = [exchange for case in cases for exchange in case.get("exchanges", []) if isinstance(exchange, Mapping)]
    rpc = [exchange for exchange in exchanges if not str(exchange.get("method", "")).startswith("GET ")]
    methods = {str(exchange.get("method")) for exchange in rpc}
    headers = sorted({str(exchange.get("a2a_version")) for exchange in rpc})
    card_fetches = [
        case
        for case in cases
        if any(e.get("method") == CARD_FETCH and e.get("status") == 200 for e in case.get("exchanges", []))
    ]
    versions = {service: dig(record, "service_health", service, "a2a_sdk_version") for service in names.SERVICES}
    forced = record.get("forced_revision") or {}
    cancel = record.get("cancel") or {}
    return [
        Condition(
            "round-trips",
            f"{ROUND_TRIPS} of {ROUND_TRIPS} round trips pass",
            len(trips) == ROUND_TRIPS and passed_trips == ROUND_TRIPS,
            f"{passed_trips} of {len(trips)}",
        ),
        Condition(
            "card-discovery",
            "every scenario resolved the agent card",
            bool(cases) and len(card_fetches) == len(cases),
            f"{len(card_fetches)} of {len(cases)}",
        ),
        Condition(
            "method-names-1.0",
            "the captured JSON-RPC methods are the protocol 1.0 names SendMessage, GetTask and CancelTask",
            methods == METHODS_1_0 and not methods & METHODS_0_3,
            sorted(methods),
        ),
        Condition("version-header-1.0", "every JSON-RPC request carried A2A-Version: 1.0", headers == ["1.0"], headers),
        _forced_revision_condition(forced, dig(record, "service_health", names.GATE, "task_store")),
        Condition(
            "cancel-parked-task",
            "a task parked in input-required is canceled",
            bool(cancel.get("passed")),
            cancel.get("states"),
        ),
        Condition(
            "sdk-version",
            f"desk and gate run a2a-sdk {SDK_VERSION}",
            all(value == SDK_VERSION for value in versions.values()),
            versions,
        ),
    ]


PASSED_BASIS = "every scenario ran with blocking sends on request-based billing, so no work depended on background CPU"
FAILED_BASIS = (
    "a condition failed: the decision record weighs instance-based billing, with its weekly cost, "
    "against cutting the feature"
)


def choice(gate_result: Mapping[str, Any]) -> dict[str, Any]:
    """The proposal for the decision record: the first A2A go or no-go, and one billing choice."""
    passed = bool(gate_result.get("passed"))
    return {
        "go": "go" if passed else "no-go until a decision record settles it",
        "proposed_choice": "blocking sends only" if passed else None,
        "basis": PASSED_BASIS if passed else FAILED_BASIS,
    }


def run(ctx: ProbeContext, record: dict[str, Any], *, round_trips: int = ROUND_TRIPS) -> None:
    """Fills the record step by step, so that a probe that stops keeps what it measured."""
    record["service_descriptions"] = describe_services(ctx)
    record["service_health"] = health(ctx)
    record["round_trips"] = [scenario(ctx, "round-trip") for _ in range(round_trips)]
    record["forced_revision"] = forced_revision_case(ctx)
    record["cancel"] = scenario(ctx, "cancel")
    record["service_descriptions_after"] = describe_services(ctx)
    record["gate"] = gate(evaluate(record))
    record["choice"] = choice(record["gate"])
    record["finished_at_utc"] = utc_now()
