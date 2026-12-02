"""Read back completed work after a vendor wait, or in the segment that continues a plan which another segment
began (desk.planning.continuation, ADR 0064). No reader, vendor sender or model is called here.

A completed index belongs to the current version or its uninterrupted frozen prefix, not to any older action
that happened to occupy the same index. Ledger predicates are observed through the read-only dispatcher.
For retrieval and vendor replies the original check event carries a scoped receipt: the evidence of that
particular read, or the fact that this particular reply was received. A missing receipt is not a changed world.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from servicekit.trace_schema import CaseEvent, CasePhase

from ..casetrace import case_event
from ..ports import CaseServices
from ..state import CaseState, MismatchRecord, MismatchSource, ParkReason, PlanStep, PlanVersion, Predicate, StepOutcome
from .vocabulary import LEDGER_KINDS

RECEIPT = "m4-step-observation/1"
RECHECK = "m4-wait-recheck/1"
CONTINUED = "m4-continuation-recheck/1"


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


class RecheckUnavailableError(RuntimeError):
    def __init__(self, detail: str, reason: ParkReason = ParkReason.EVIDENCE_GAP) -> None:
        super().__init__(detail)
        self.reason = reason


class WaitJournal:
    """Production reads desk-written events from PostgreSQL. A graph with no store has only its own events."""

    def __init__(self, services: CaseServices) -> None:
        self.services = services
        self.local: dict[tuple[uuid.UUID | None, str | None, int, int], tuple[uuid.UUID, dict[str, Any]]] = {}

    def data(self, state: CaseState, step: PlanStep, outcome: StepOutcome) -> dict[str, Any]:
        if step.action.kind not in ("fetch_terms", "open_vendor_dispute"):
            return {}
        basis = None
        if step.action.kind == "fetch_terms":
            proof = getattr(self.services.retriever, "wait_proof", None)
            if callable(proof):
                basis = proof(state, step)
        payload = {
            "action": step.action.model_dump(mode="json"),
            "observed": outcome.model_dump(mode="json")["observed"],
            "read": basis,
        }
        return {"schema": RECEIPT, "payload": payload, "sha256": digest(payload)}

    def remember(self, event: CaseEvent) -> None:
        if not event.data or callable(getattr(self.services.cases, "wait_receipt", None)):
            return
        if event.plan_version is not None and event.step_index is not None:
            self.local[event.case_id, event.run_id, event.plan_version, event.step_index] = (event.event_id, event.data)

    def receipt(self, state: CaseState, step: PlanStep, previous: StepOutcome) -> tuple[uuid.UUID, dict[str, Any]]:
        key = (state.get("case_id"), state.get("run_id"), previous.plan_version, step.index)
        read = getattr(self.services.cases, "wait_receipt", None)
        row = read(*key) if callable(read) else self.local.get(key)
        if row is None:
            raise RecheckUnavailableError("no original completion receipt for this step")
        event_id, data = row
        value = data.get("payload") if isinstance(data, dict) else None
        if (
            not isinstance(value, dict)
            or data.get("schema") != RECEIPT
            or digest(value) != data.get("sha256")
            or value.get("action") != step.action.model_dump(mode="json")
            or value.get("observed") != previous.model_dump(mode="json")["observed"]
        ):
            raise RecheckUnavailableError("the completion receipt does not match the checkpointed observation")
        return event_id, value


def original(state: CaseState, plan: PlanVersion, step: PlanStep, *, expected: bool = True) -> StepOutcome:
    """Walk only the same action in frozen ancestors, including an explicitly accepted observation. Without expected,
    the observation counts as it was made: a step that a revision accepted as observed can have a second predicate
    that the acceptance did not name."""
    versions = {p.version: p for p in state.get("plans") or []}
    source = plan
    while step.index < source.frozen_through and source.parent_version is not None:
        parent = versions.get(source.parent_version)
        if (
            parent is None
            or parent.version >= source.version
            or len(parent.steps) <= step.index
            or parent.steps[step.index].action != step.action
        ):
            raise RecheckUnavailableError("broken frozen step lineage")
        source = parent
    prior = next(
        (
            o
            for o in reversed(state.get("outcomes") or [])
            if o.plan_version == source.version and o.step_index == step.index
        ),
        None,
    )
    if prior is None:
        raise RecheckUnavailableError("checkpoint has no observation for this completed step")
    values = dict(prior.observed)
    if any(c.predicate not in values or (expected and values[c.predicate] != c.expected) for c in step.expects):
        raise RecheckUnavailableError("checkpointed observations do not establish this step's expectations")
    return prior


def revalidate(
    services: CaseServices,
    state: CaseState,
    plan: PlanVersion,
    upto: int,
    journal: WaitJournal,
    *,
    node: str = "check",
    continued: bool = False,
) -> tuple[list[StepOutcome], MismatchRecord | None]:
    """Observes the steps before upto again, in order. After a vendor wait each must still meet its expectations. In a
    continuation each must give what it gave when it ran, which is what the rest of the plan rests on, and upto can be
    the end of the plan."""
    if upto < 0 or upto >= len(plan.steps) + continued or any(s.index != i for i, s in enumerate(plan.steps)):
        raise RecheckUnavailableError("invalid completed step range")
    begin = getattr(services.dispatcher, "begin_recheck", None)
    if callable(begin):
        begin(state)
    checked: list[StepOutcome] = []
    first: MismatchRecord | None = None
    for step in plan.steps[:upto]:
        prior = original(state, plan, step, expected=not continued)
        evidence: tuple[uuid.UUID, ...] = ()
        if step.action.kind in LEDGER_KINDS:
            reader = getattr(services.dispatcher, "recheck", None)
            if not callable(reader):
                raise RecheckUnavailableError("no read-only observer for this ledger step")
            again = reader(state, step, plan.version)
            park = getattr(services.planner, "park_reason", None)
            reason = park(state) if callable(park) else None
            if isinstance(reason, ParkReason):
                raise RecheckUnavailableError("the ledger read could not complete", reason)
        else:
            event_id, receipt = journal.receipt(state, step, prior)
            evidence = (event_id,)
            if step.action.kind == "fetch_terms":
                read = getattr(services.retriever, "recheck", None)
                if not callable(read) or receipt.get("read") is None:
                    raise RecheckUnavailableError("no verifiable original terms read")
                again = read(state, step, plan.version, receipt["read"])
            elif step.action.kind == "open_vendor_dispute":
                # Receipt is the durable fact for this historical predicate: it is never an instruction to send.
                received = dict(receipt["observed"]).get(Predicate.VENDOR_REPLY_RECEIVED.value)
                if not isinstance(received, bool):
                    raise RecheckUnavailableError("vendor receipt contains no reply observation")
                again = StepOutcome(
                    plan_version=plan.version,
                    step_index=step.index,
                    held=all(c.expected == received for c in step.expects),
                    observed=((Predicate.VENDOR_REPLY_RECEIVED, received),),
                )
                note = getattr(services.dispatcher, "note_dispute", None)
                if callable(note):
                    note(state, step)
            else:
                raise RecheckUnavailableError("unregistered completed step")
        if not isinstance(again, StepOutcome) or again.step_index != step.index or again.plan_version != plan.version:
            raise RecheckUnavailableError("observer returned an outcome for another step")
        observed, before = dict(again.observed), dict(prior.observed)
        if any(c.predicate not in observed or observed[c.predicate] is None for c in step.expects):
            raise RecheckUnavailableError("observer did not return every registered predicate")
        wanted = {c.predicate: before[c.predicate] if continued else c.expected for c in step.expects}
        comparisons = [
            {
                "predicate": c.predicate.value,
                "expected": wanted[c.predicate],
                "before": before[c.predicate],
                "observed": observed[c.predicate],
                "held": observed[c.predicate] == wanted[c.predicate],
            }
            for c in step.expects
        ]
        failed = [c for c in step.expects if observed[c.predicate] != wanted[c.predicate]]
        phase = CasePhase.VERIFICATION_FAILED if failed else CasePhase.POSTCONDITION_HELD
        if continued:
            summary = "established again by a new segment, " + ("an observation changed" if failed else "as observed")
        else:
            summary = "rechecked after the vendor wait, " + (
                "a postcondition changed" if failed else "postconditions still hold"
            )
        event = case_event(
            services,
            state,
            node,
            phase,
            f"step {step.index}: {summary}",
            plan_version=plan.version,
            step_index=step.index,
            data={
                "schema": CONTINUED if continued else RECHECK,
                "established_upto" if continued else "wait_step": upto,
                "step_kind": step.action.kind,
                "source_version": prior.plan_version,
                "predicates": comparisons,
            },
        )
        checked.append(again)
        if failed and first is None:
            c = failed[0]
            ident = uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"case:{state.get('case_id')}:{state.get('run_id')}:{plan.version}:{upto}:{step.index}:{c.predicate.value}"
                + (":continued" if continued else ""),
            )
            first = MismatchRecord(
                mismatch_id=ident,
                plan_version=plan.version,
                step_index=step.index,
                predicate=c.predicate,
                expected=wanted[c.predicate],
                observed=observed[c.predicate],
                source=MismatchSource.WORLD_CHANGE,
                evidence_ids=(event.event_id, *evidence),
            )
    return checked, first
