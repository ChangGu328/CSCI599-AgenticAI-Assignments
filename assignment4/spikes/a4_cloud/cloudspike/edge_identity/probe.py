"""The local probe client of spike A-8 (check T-GATE-31; T-DEP-02 also reads its record).

The three edges of ADR 0014 that rely on the platform's identity are each called 10 times without
and 10 times with the caller's identity token: gate to desk (gate makes the calls from inside its
service, under its own account, when the probe asks it), and the scheduler to desk and to gate (the
scheduler stand-in job makes them under its own account; the probe executes the job and reads its
JSON line back from Cloud Logging).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from .. import commands, names
from ..evidence import utc_now
from ..probing import Condition, ProbeContext, ProbeError, context_plan, describe_services, gate
from ..runner import shown
from .calls import EDGES, GATE_TO_DESK, edge_passed

CHECK_IDS = ("T-GATE-31",)
# T-GATE-31 and plan Section 13 count 10 of 10 per edge and mode: the default, and the minimum that
# can pass. A larger --calls still needs every call to behave.
CALLS = 10
LOG_POLLS = 12
LOG_POLL_SECONDS = 10.0


def plan(project: str, calls: int = CALLS) -> list[str]:
    """What a live run does, for the dry run."""
    overrides = {
        "SPIKE_TARGET_DESK_URL": "<desk-url>",
        "SPIKE_TARGET_GATE_URL": "<gate-url>",
        "SPIKE_EDGE_CALLS": str(calls),
        "SPIKE_RUN_ID": "<random id>",
    }
    return [
        *context_plan(project),
        f"POST /probe/edge-calls on gate: {calls} calls to desk /edge/resume without "
        f"and {calls} with gate's identity token",
        f"act: {shown(commands.execute_job(project, names.SCHED, overrides))}",
        f"read: {shown(commands.read_sched_record(project, '<random id>'))} (until the record appears)",
    ]


def gate_to_desk(ctx: ProbeContext, calls: int) -> dict[str, Any]:
    payload = {"target_url": ctx.urls[names.DESK], "calls": calls}
    answer = ctx.call(names.GATE, "POST", "/probe/edge-calls", payload, timeout=180.0)
    if answer.status != 200 or not isinstance(answer.body, dict):
        return {"edge": GATE_TO_DESK.name, "error": f"gate answered HTTP {answer.status}", "body": answer.body}
    return answer.body


def find_sched_record(entries: Any, run_id: str) -> dict[str, Any] | None:
    """The scheduler's JSON line among the log entries, matched by its run identifier."""
    for entry in entries if isinstance(entries, list) else []:
        payload = entry.get("jsonPayload") if isinstance(entry, Mapping) else None
        if isinstance(payload, dict) and payload.get("run_id") == run_id:
            return payload
    return None


def scheduler_edges(ctx: ProbeContext, calls: int) -> dict[str, Any]:
    run_id = uuid.uuid4().hex
    overrides = {
        "SPIKE_TARGET_DESK_URL": ctx.urls[names.DESK],
        "SPIKE_TARGET_GATE_URL": ctx.urls[names.GATE],
        "SPIKE_EDGE_CALLS": str(calls),
        "SPIKE_RUN_ID": run_id,
    }
    ctx.gcloud_text(commands.execute_job(ctx.project, names.SCHED, overrides))
    for _ in range(LOG_POLLS):
        found = find_sched_record(ctx.gcloud_json(commands.read_sched_record(ctx.project, run_id)), run_id)
        if found is not None:
            return found
        ctx.sleep(LOG_POLL_SECONDS)
    raise ProbeError("the record of the scheduler stand-in did not appear in Cloud Logging")


def _observed(summary: Mapping[str, Any]) -> dict[str, Any]:
    without = summary.get("without_identity", {})
    with_identity = summary.get("with_identity", {})
    return {
        "refused_without_identity": without.get("refused"),
        "statuses_without_identity": sorted(set(without.get("statuses", []))),
        "accepted_with_identity": with_identity.get("accepted"),
        "statuses_with_identity": sorted(set(with_identity.get("statuses", []))),
    }


def evaluate(edges: Sequence[Mapping[str, Any]], calls: int = CALLS) -> list[Condition]:
    """One condition per edge. The threshold is fixed: every one of `calls` calls each way must
    behave, and `calls` below CALLS fails every edge whatever the summaries say."""
    by_name = {str(summary.get("edge")): summary for summary in edges}
    return [
        Condition(
            f"edge-{edge.name}",
            f"{edge.name}: refused without the caller's identity token and accepted with it in every call, "
            f"{calls} of {calls} each way, at least {CALLS} of {CALLS} (T-GATE-31)",
            edge_passed(dict(by_name.get(edge.name, {})), calls, CALLS),
            {**_observed(by_name.get(edge.name, {})), "calls_each_way": calls, "required_calls_each_way": CALLS},
        )
        for edge in EDGES
    ]


def run(ctx: ProbeContext, record: dict[str, Any], *, calls: int = CALLS) -> None:
    """Fills the record step by step, so that a probe that stops keeps what it measured: the
    gate-to-desk results enter the record as soon as they are measured."""
    record["required_calls_each_way"] = CALLS
    record["calls_each_way"] = calls
    record["service_descriptions"] = describe_services(ctx)
    edges = [gate_to_desk(ctx, calls)]
    record["edges"] = edges
    scheduler = scheduler_edges(ctx, calls)
    record["scheduler_execution"] = {key: scheduler.get(key) for key in ("caller", "execution", "ok", "problems")}
    edges += [summary for summary in scheduler.get("edges", []) if isinstance(summary, dict)]
    record["gate"] = gate(evaluate(edges, calls))
    record["finished_at_utc"] = utc_now()
