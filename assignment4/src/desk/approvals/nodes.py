"""The approval nodes of the case graph (M3 skeleton; M6 replaces the stub approval store)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from langgraph.types import interrupt

from ..ports import CaseServices
from ..state import CaseState, CaseStatus, DecisionProposal


def packet_hash(state: CaseState, proposal: DecisionProposal, memory_change: str | None = None) -> str:
    """The hash the controller's decision is bound to (M6 completes the packet's fields); memory_change is the
    digest of the proposed memory change (M8, servicekit.memory_change)."""
    facts = state.get("facts")
    body = {
        "case_id": str(state.get("case_id")),
        "vendor_code": str(facts.vendor_code) if facts is not None else None,
        "vendor_invoice_number": str(facts.vendor_invoice_number) if facts is not None else None,
        "proposal": proposal.model_dump(mode="json"),
        "memory_change": memory_change,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def make_approval_request(services: CaseServices) -> Any:
    def approval_request(state: CaseState) -> dict[str, Any]:
        proposal = state["proposal"]
        digest = packet_hash(state, proposal, services.memory.propose(state))
        request_id = services.approvals.insert_if_absent(state, proposal, digest)
        return {"approval_request_id": request_id, "packet_hash": digest, "status": CaseStatus.WAITING_APPROVAL}

    return approval_request


def make_interrupt(services: CaseServices) -> Any:
    def interrupt_node(state: CaseState) -> dict[str, Any]:
        # The payload holds the request id and the packet hash only; the resume value is not read.
        interrupt({"request_id": str(state["approval_request_id"]), "packet_hash": state["packet_hash"]})
        return {}

    return interrupt_node


def make_decision_read(services: CaseServices) -> Any:
    def decision_read(state: CaseState) -> dict[str, Any]:
        seen = services.approvals.read_decision(state["approval_request_id"])
        if seen is None:
            # A resume that claims a decision while no decision row exists finalizes nothing, and a decision of an
            # earlier request (a more_evidence before a replan) is cleared so that nothing routes on it.
            return {"status": CaseStatus.WAITING_APPROVAL, "decision_seen": None}
        return {"decision_seen": seen}

    return decision_read


def route_after_decision_read(state: CaseState) -> str:
    """Routes on the decision of the request the case waits on, and on no other: without one it waits again."""
    seen = state.get("decision_seen")
    if seen is None or seen.request_id != state.get("approval_request_id"):
        return "interrupt"
    return "replan" if seen.outcome == "more_evidence" else "finalize"
