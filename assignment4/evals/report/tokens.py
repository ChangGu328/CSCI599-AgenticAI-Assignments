"""Tokens and list-price cost per session from exported model-call records (plan Section 7; check T-GATE-57).

A session is one invoice case (T-GATE-57). The sessions are the rows of the result of record that the caller passes,
each with ``case_id``, ``run_id``, ``task_id`` and ``pass_id``; the model calls are exported rows of
``telemetry.model_calls`` (``case_id``, ``run_id`` and the ``payload`` of the trace event schema's model-call record:
``input_tokens``, which already counts cache reads and cache writes, ``output_tokens``, ``attempt``, ``outcome``,
``route`` and ``cost_usd``). The choices that the analysis plan fixes before the sealed set is opened are parameters,
and the result names each one (``definition``):

- ``count_failed_attempts``: every attempt counts (the provider bills a rejected or cut attempt's tokens too), or
  only attempts whose outcome is ``ok``;
- ``include_vendor_agents``: the vendor agents' own model calls (``telemetry.vendor_agent_events`` rows of kind
  ``model_call``, keyed by A2A task id) count toward the case that sent the task, linked through the client rows of
  ``telemetry.a2a_frames``, which carry both the case id and the task id;
- ``quantile_method``: the method of ``evals.report.metrics.quantile`` for the median and the 95th percentile.

A session listed in ``exclusions`` (case id to reason) is kept out of n and listed with its reason. A model call
whose case id is missing, or names no session, is counted as unattributed and listed by count, never added to a
session; a vendor call whose task links to no session likewise. A session with no model call counts with 0 tokens
and is listed. Costs are summed as decimals from their text form. Standard library only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from evals.report.metrics import MetricError, summary

TOKEN_DEFINITION = "input_tokens + output_tokens of each counted attempt; input_tokens includes cache reads and writes"


@dataclass
class SessionTotals:
    case_id: str
    run_id: str
    task_id: str
    pass_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    vendor_calls: int = 0
    cost_usd: Decimal = field(default_factory=Decimal)

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def as_json(self) -> dict[str, object]:
        return {
            "case_id": self.case_id,
            "run_id": self.run_id,
            "task_id": self.task_id,
            "pass_id": self.pass_id,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "tokens": self.tokens,
            "calls": self.calls,
            "vendor_calls": self.vendor_calls,
            "cost_usd": str(self.cost_usd),
        }


def _text(row: Mapping[str, object], name: str, where: str) -> str:
    value = row.get(name)
    if not isinstance(value, str) or not value:
        raise MetricError(f"{where}: {name} is not a non-empty string")
    return value


def _count(payload: Mapping[str, object], name: str, where: str) -> int:
    value = payload.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MetricError(f"{where}: {name} is not a count")
    return value


def _cost(payload: Mapping[str, object], where: str) -> Decimal:
    value = payload.get("cost_usd", "0")
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise MetricError(f"{where}: cost_usd is not a decimal in text form")
    try:
        cost = Decimal(str(value))
    except InvalidOperation as error:
        raise MetricError(f"{where}: cost_usd is not a decimal") from error
    if not cost.is_finite() or cost < 0:
        raise MetricError(f"{where}: cost_usd is not a non-negative decimal")
    return cost


def _payload(row: Mapping[str, object], where: str) -> Mapping[str, object]:
    payload = row.get("payload")
    if not isinstance(payload, Mapping):
        raise MetricError(f"{where}: payload is not an object")
    return payload


def _counted(payload: Mapping[str, object], count_failed_attempts: bool) -> bool:
    return count_failed_attempts or payload.get("outcome") == "ok"


def _add(totals: SessionTotals, payload: Mapping[str, object], where: str, vendor: bool) -> None:
    totals.input_tokens += _count(payload, "input_tokens", where)
    totals.output_tokens += _count(payload, "output_tokens", where)
    totals.cost_usd += _cost(payload, where)
    if vendor:
        totals.vendor_calls += 1
    else:
        totals.calls += 1


def _task_cases(frames: Iterable[Mapping[str, object]]) -> dict[str, str]:
    linked: dict[str, str] = {}
    for frame in frames:
        task_id, case_id = frame.get("task_id"), frame.get("case_id")
        if frame.get("side") == "client" and isinstance(task_id, str) and isinstance(case_id, str):
            if linked.get(task_id, case_id) != case_id:
                raise MetricError(f"A2A task {task_id} links to two cases")
            linked[task_id] = case_id
    return linked


def session_tokens(
    sessions: Iterable[Mapping[str, object]],
    model_calls: Iterable[Mapping[str, object]],
    *,
    count_failed_attempts: bool,
    quantile_method: str,
    include_vendor_agents: bool = False,
    vendor_events: Iterable[Mapping[str, object]] = (),
    frames: Iterable[Mapping[str, object]] = (),
    exclusions: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Tokens and cost per session with mean, median and 95th percentile, n, run ids and every exclusion."""
    excluded = dict(exclusions or {})
    totals: dict[str, SessionTotals] = {}
    for index, row in enumerate(sessions):
        where = f"session {index}"
        case_id = _text(row, "case_id", where)
        if case_id in totals:
            raise MetricError(f"{where}: case {case_id} is listed twice")
        totals[case_id] = SessionTotals(
            case_id, _text(row, "run_id", where), _text(row, "task_id", where), _text(row, "pass_id", where)
        )
    unknown_exclusions = sorted(set(excluded) - set(totals))
    if unknown_exclusions:
        raise MetricError(f"an exclusion names no session: {', '.join(unknown_exclusions)}")
    unattributed = 0
    uncounted = 0
    for index, row in enumerate(model_calls):
        where = f"model call {index}"
        payload = _payload(row, where)
        if not _counted(payload, count_failed_attempts):
            uncounted += 1
            continue
        call_case = row.get("case_id")
        session = totals.get(call_case) if isinstance(call_case, str) else None
        if session is None:
            unattributed += 1
            continue
        _add(session, payload, where, vendor=False)
    vendor_unlinked = 0
    if include_vendor_agents:
        task_cases = _task_cases(frames)
        for index, row in enumerate(vendor_events):
            where = f"vendor event {index}"
            if row.get("kind") != "model_call":
                continue
            payload = _payload(row, where)
            if not _counted(payload, count_failed_attempts):
                uncounted += 1
                continue
            task_id = row.get("task_id")
            linked_case = task_cases.get(task_id) if isinstance(task_id, str) else None
            session = totals.get(linked_case) if linked_case is not None else None
            if session is None:
                vendor_unlinked += 1
                continue
            _add(session, payload, where, vendor=True)
    counted = [totals[case] for case in sorted(totals) if case not in excluded]
    token_values = [float(session.tokens) for session in counted]
    cost_values = [float(session.cost_usd) for session in counted]
    return {
        "definition": {
            "session": "one invoice case of the result rows given",
            "tokens": TOKEN_DEFINITION,
            "attempts": "every attempt" if count_failed_attempts else "attempts with outcome ok only",
            "vendor_agents": "included through client A2A frames" if include_vendor_agents else "not included",
            "quantile_method": quantile_method,
            "cost": "list price recorded per attempt (cost_usd)",
        },
        "n": len(counted),
        "tokens": summary(token_values, quantile_method),
        "cost_usd": summary(cost_values, quantile_method),
        "total_cost_usd": str(sum((session.cost_usd for session in counted), Decimal())),
        "run_ids": sorted({session.run_id for session in counted}),
        "passes": sorted({session.pass_id for session in counted}),
        "exclusions": [{"case_id": case, "reason": excluded[case]} for case in sorted(excluded)],
        "sessions_without_model_calls": [session.case_id for session in counted if session.calls == 0],
        "unattributed_model_calls": unattributed,
        "unlinked_vendor_model_calls": vendor_unlinked,
        "attempts_not_counted": uncounted,
        "sessions": [session.as_json() for session in counted],
    }
