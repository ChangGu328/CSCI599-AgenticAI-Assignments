"""The approval nodes of the case graph (plan Sections 4.2 and 5; ADR 0017 item 2; ADR 0081).

approval_request writes the request row insert-if-absent, with the packet hash, in its own node; interrupt then
calls interrupt() with the request id and the packet hash only, and reads nothing from the resume value; after the
resume, decision_read reads the decision and the payment outcome by the request id and routes on them. A request
for more evidence becomes an evidence-gap mismatch that names the controller's evidence request, so the graph
replans on a recorded mismatch like any other (ADR 0081 item 7). The payment is made by gate, never by this graph.

The store's optional capabilities (the payee's account numbers for the hash, the evidence request of a decision)
belong to desk.approvals.store.PostgresApprovalStore; a store without them, such as the M3 stub of desk.ports or a
labelled test double, hashes without the account numbers and raises a mismatch without an evidence id.
"""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

from langgraph.types import interrupt

from servicekit.packet import PacketFields, packet_digest
from servicekit.trace import TraceUnavailableError
from servicekit.trace_schema import CasePhase

from ..casetrace import case_event
from ..ports import CaseServices
from ..state import CaseState, CaseStatus, DecisionProposal, MismatchRecord, MismatchSource, Predicate

# The postcondition predicate of the evidence-gap mismatch that each evidence need raises (servicekit.packet).
NEED_PREDICATES: dict[str, Predicate] = {
    "goods_receipt": Predicate.RECEIPTS_COVER_INVOICED_QUANTITY,
    "contract_price": Predicate.UNIT_PRICE_WITHIN_CONTRACT,
    "unit_conversion": Predicate.TERMS_CITED_AND_VERIFIED,
    "charge_terms": Predicate.TERMS_CITED_AND_VERIFIED,
}
_MISMATCH_NAMESPACE = uuid.UUID("0b4f8a52-6c1e-4f0e-9d3a-7f2b1c5e8a60")


def packet_fields(
    state: CaseState, proposal: DecisionProposal, payee: tuple[str, str] | None, memory_change: str | None = None
) -> PacketFields:
    """The bound fields as desk knows them: the case's state, the proposal, the payee account's numbers and the
    digest of the proposed memory change (M8), None when nothing is proposed."""
    facts = state.get("facts")
    plans = state.get("plans") or []
    remit = facts.remit_to if facts is not None else None
    return PacketFields(
        case_id=state["case_id"],
        plan_version=plans[-1].version if plans else 1,
        route=proposal.route.value,
        proposed_decision=proposal.decision.value,
        vendor_invoice_number=str(facts.vendor_invoice_number) if facts is not None else None,
        vendor_id=state.get("vendor_id"),
        vendor_code=str(facts.vendor_code) if facts is not None else None,
        account_id=state.get("account_id"),
        routing_number=payee[0] if payee is not None else None,
        account_number=payee[1] if payee is not None else None,
        remit_routing_number=str(remit.routing_number) if remit is not None else None,
        remit_account_number=str(remit.account_number) if remit is not None else None,
        amount_cents=proposal.amount_cents,
        memory_change=memory_change,
    )


def packet_hash(
    state: CaseState,
    proposal: DecisionProposal,
    payee: tuple[str, str] | None = None,
    memory_change: str | None = None,
) -> str:
    """The hash the controller's decision is bound to (servicekit.packet)."""
    return packet_digest(packet_fields(state, proposal, payee, memory_change))


def make_approval_request(services: CaseServices) -> Any:
    def approval_request(state: CaseState) -> dict[str, Any]:
        proposal = state["proposal"]
        lookup = getattr(services.approvals, "payee", None)
        payee = lookup(state.get("account_id")) if callable(lookup) else None
        # M8: the proposed memory change is written before the request, and the hash covers its digest.
        digest = packet_hash(state, proposal, payee, services.memory.propose(state))
        request_id = services.approvals.insert_if_absent(state, proposal, digest)
        return {"approval_request_id": request_id, "packet_hash": digest, "status": CaseStatus.WAITING_APPROVAL}

    return approval_request


def make_interrupt(services: CaseServices) -> Any:
    def interrupt_node(state: CaseState) -> dict[str, Any]:
        # The payload holds the request id and the packet hash only; the resume value is not read.
        payload = {"request_id": str(state["approval_request_id"]), "packet_hash": state["packet_hash"]}
        case_id = state.get("case_id")
        # Recorded each time the node runs, so the trace shows it run again on resume (check T-HITL-10).
        with contextlib.suppress(TraceUnavailableError):
            services.trace.write(
                "tool_call",
                case_id=str(case_id) if case_id is not None else None,
                run_id=state.get("run_id"),
                node="interrupt",
                tool="interrupt",
                allowed=True,
                arguments=payload,
                result={"waits_for": "the controller's decision in gate"},
            )
        interrupt(payload)
        return {}

    return interrupt_node


def evidence_mismatch(services: CaseServices, state: CaseState, request_id: uuid.UUID) -> MismatchRecord:
    """The evidence-gap mismatch of a more_evidence decision: its id and only evidence id are the controller's
    evidence request, so the version that replan makes names it as its cause. It stands at the plan's first step: no
    step failed, and the segment that the decision starts holds nothing that the plan's steps read, so the version it
    causes keeps no step as done (ADR 0090). The predicate names the need."""
    plan = state["plans"][-1]
    lookup = getattr(services.approvals, "evidence_request", None)
    ask = lookup(request_id) if callable(lookup) else None
    predicate = Predicate.TERMS_CITED_AND_VERIFIED
    if ask is not None:
        predicate = NEED_PREDICATES.get(ask.need, predicate)
    mismatch_id = ask.evidence_request_id if ask else uuid.uuid5(_MISMATCH_NAMESPACE, f"{request_id}:more_evidence")
    return MismatchRecord(
        mismatch_id=mismatch_id,
        plan_version=plan.version,
        step_index=plan.steps[0].index,
        predicate=predicate,
        expected=True,
        observed=False,
        source=MismatchSource.EVIDENCE_GAP,
        evidence_ids=(ask.evidence_request_id,) if ask else (),
    )


def make_decision_read(services: CaseServices) -> Any:
    def decision_read(state: CaseState) -> dict[str, Any]:
        request_id = state["approval_request_id"]
        seen = services.approvals.read_decision(request_id)
        if seen is None:
            # A resume that claims a decision while no decision row exists finalizes nothing, and a decision of an
            # earlier request (a more_evidence before a replan) is cleared so that nothing routes on it.
            return {"status": CaseStatus.WAITING_APPROVAL, "decision_seen": None}
        if seen.outcome != "more_evidence":
            return {"decision_seen": seen}
        mismatches = list(state.get("mismatches") or [])
        mismatch = evidence_mismatch(services, state, request_id)
        if all(earlier.mismatch_id != mismatch.mismatch_id for earlier in mismatches):
            record = getattr(services.approvals, "record_mismatch", None)
            if callable(record):
                record(state["case_id"], mismatch)
            mismatches.append(mismatch)
            case_event(
                services,
                state,
                "decision_read",
                CasePhase.MISMATCH_RECORDED,
                f"the controller asked for more evidence: {mismatch.predicate.value} expected True, observed False",
                plan_version=mismatch.plan_version,
                step_index=mismatch.step_index,
                data={
                    "source": mismatch.source.value,
                    "evidence_request_id": str(mismatch.evidence_ids[0]) if mismatch.evidence_ids else None,
                    "request_id": str(request_id),
                },
            )
        return {"decision_seen": seen, "mismatches": mismatches, "status": CaseStatus.OPEN}

    return decision_read


def route_after_decision_read(state: CaseState) -> str:
    """Routes on the decision of the request the case waits on, and on no other: without one it waits again."""
    seen = state.get("decision_seen")
    if seen is None or seen.request_id != state.get("approval_request_id"):
        return "interrupt"
    return "replan" if seen.outcome == "more_evidence" else "finalize"
