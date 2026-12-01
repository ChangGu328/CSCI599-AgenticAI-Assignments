"""The services the case graph's nodes call, as protocols, with the M3 skeleton's stub implementations.

Each feature milestone replaces one stub with the real implementation in its own package (plan
Section 11.3): the planner and the step dispatcher (M4), the retriever (M5), the approval store
(M6), the vendor contact (M7) and the memory recall (M8). The ledger schema arrives with M2; until
then nothing here touches a database. A check of M4 to M8 that needs another feature's machinery
runs against these stubs, labelled as test doubles (test-plan rule 7).

Every stub is labelled "M3 stub", holds no state between calls and makes no model call.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol

from servicekit.trace import TraceWriter

from .state import (
    ApprovalRoute,
    CaseState,
    CaseStatus,
    Citation,
    DecisionProposal,
    DecisionSeen,
    ExceptionCode,
    LedgerCode,
    LoadPurchaseOrder,
    MismatchRecord,
    ParkReason,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
    ProposedDecision,
    StepOutcome,
    Verification,
)

STUB_LABEL = "M3 stub"
_REQUEST_NAMESPACE = uuid.UUID("6f1c3f0e-4d4b-4c61-9a59-3c1b9b0c5a10")


class Planner(Protocol):
    def draft(self, state: CaseState) -> PlanVersion: ...

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion: ...


class StepDispatcher(Protocol):
    def run(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome: ...


class CaseVerifier(Protocol):
    def verify(self, state: CaseState) -> Verification: ...


class DecisionMaker(Protocol):
    def propose(self, state: CaseState) -> DecisionProposal: ...


class Retriever(Protocol):
    def retrieve(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome: ...


class VendorContact(Protocol):
    def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome: ...


class MemoryRecall(Protocol):
    def recall(self, state: CaseState) -> list[uuid.UUID]: ...

    def propose(self, state: CaseState) -> str | None:
        """Writes the proposed memory change of the approval request and returns its digest, None without one (M8)."""
        ...


class CaseRecorder(Protocol):
    """The case row's lifecycle: exceptions raised and the status and outcome (desk_rw, ADR 0054)."""

    def record_exceptions(self, case_id: uuid.UUID, codes: list[ExceptionCode], raised_by: str) -> None: ...

    def record_citations(self, case_id: uuid.UUID, citations: list[Citation]) -> None: ...

    def set_status(
        self,
        case_id: uuid.UUID,
        status: CaseStatus,
        *,
        park_reason: ParkReason | None = None,
        final_outcome: str | None = None,
    ) -> None: ...


class StubCaseRecorder:
    """M3 stub: records nothing (the tests of the graph run without a database)."""

    label = STUB_LABEL

    def record_exceptions(self, case_id: uuid.UUID, codes: list[ExceptionCode], raised_by: str) -> None:
        return None

    def record_citations(self, case_id: uuid.UUID, citations: list[Citation]) -> None:
        return None

    def set_status(
        self,
        case_id: uuid.UUID,
        status: CaseStatus,
        *,
        park_reason: ParkReason | None = None,
        final_outcome: str | None = None,
    ) -> None:
        return None


class ApprovalStore(Protocol):
    def insert_if_absent(self, state: CaseState, proposal: DecisionProposal, packet_hash: str) -> uuid.UUID: ...

    def read_decision(self, request_id: uuid.UUID) -> DecisionSeen | None: ...


@dataclass(frozen=True)
class Budget:
    """Per-case budgets of the tool policy (plan Section 6); exhausting one parks the case."""

    max_steps: int = 20
    max_revisions: int = 3
    max_model_tokens: int = 200_000
    max_model_calls: int = 40


class StubPlanner:
    """M3 stub: one fixed one-step plan, and a revision that repeats the remaining steps."""

    label = STUB_LABEL

    def draft(self, state: CaseState) -> PlanVersion:
        facts = state.get("facts")
        po_number = facts.po_number_as_billed if facts is not None else None
        step = PlanStep(
            index=0,
            action=LoadPurchaseOrder(po_number=po_number or LedgerCode("UNKNOWN")),
            expects=(Postcondition(predicate=Predicate.PURCHASE_ORDER_FOUND, expected=True),),
        )
        return PlanVersion(version=1, steps=(step,))

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
        current = state["plans"][-1]
        return PlanVersion(
            version=current.version + 1,
            steps=current.steps,
            parent_version=current.version,
            frozen_through=state.get("next_step", 0),
            caused_by=mismatch.mismatch_id if mismatch is not None else None,
        )


class StubDispatcher:
    """M3 stub: every postcondition holds with its expected value."""

    label = STUB_LABEL

    def run(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        observed = tuple((condition.predicate, condition.expected) for condition in step.expects)
        return StepOutcome(plan_version=plan_version, step_index=step.index, held=True, observed=observed)

    def recheck(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        """The same stateless ledger read in the labelled M3 stub, with no tools or external calls."""
        return self.run(state, step, plan_version)


class StubVerifier:
    """M3 stub: the case verifies."""

    label = STUB_LABEL

    def verify(self, state: CaseState) -> Verification:
        return Verification(passed=True)


class StubDecisionMaker:
    """M3 stub: pay the invoice total in full through an individual approval."""

    label = STUB_LABEL

    def propose(self, state: CaseState) -> DecisionProposal:
        facts = state.get("facts")
        return DecisionProposal(
            decision=ProposedDecision.PAY_IN_FULL,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=facts.total_cents if facts is not None else 0,
        )


class StubRetriever:
    """M3 stub of the retrieval subgraph (M5): every postcondition of the step holds."""

    label = STUB_LABEL

    def retrieve(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        return StubDispatcher().run(state, step, plan_version)

    def wait_proof(self, state: CaseState, step: PlanStep) -> dict[str, bool]:
        return {"stateless_stub": True}

    def recheck(self, state: CaseState, step: PlanStep, plan_version: int, proof: dict[str, object]) -> StepOutcome:
        if proof != {"stateless_stub": True}:
            raise ValueError("not an observation of the M3 retrieval stub")
        return StubDispatcher().recheck(state, step, plan_version)


class StubVendorContact:
    """M3 stub of the vendor contact and its durable wait (M7): every postcondition of the step holds."""

    label = STUB_LABEL

    def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        return StubDispatcher().run(state, step, plan_version)


class StubMemoryRecall:
    """M3 stub: nothing is remembered yet (M8)."""

    label = STUB_LABEL

    def recall(self, state: CaseState) -> list[uuid.UUID]:
        return []

    def propose(self, state: CaseState) -> str | None:
        return None


class StubApprovalStore:
    """M3 stub of the approval request rows (M6): the request id is derived from the case and the plan
    version, as the unique key of the real row is, and no decision exists."""

    label = STUB_LABEL

    def insert_if_absent(self, state: CaseState, proposal: DecisionProposal, packet_hash: str) -> uuid.UUID:
        version = state["plans"][-1].version if state.get("plans") else 0
        return uuid.uuid5(_REQUEST_NAMESPACE, f"{state['case_id']}:{version}")

    def read_decision(self, request_id: uuid.UUID) -> DecisionSeen | None:
        return None


@dataclass
class CaseServices:
    """Everything the nodes call. The defaults are the M3 stubs; trace has no default."""

    trace: TraceWriter
    planner: Planner = field(default_factory=StubPlanner)
    dispatcher: StepDispatcher = field(default_factory=StubDispatcher)
    verifier: CaseVerifier = field(default_factory=StubVerifier)
    decision_maker: DecisionMaker = field(default_factory=StubDecisionMaker)
    retriever: Retriever = field(default_factory=StubRetriever)
    vendors: VendorContact = field(default_factory=StubVendorContact)
    memory: MemoryRecall = field(default_factory=StubMemoryRecall)
    approvals: ApprovalStore = field(default_factory=StubApprovalStore)
    cases: CaseRecorder = field(default_factory=StubCaseRecorder)
    budget: Budget = field(default_factory=Budget)
