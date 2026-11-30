"""Offline controls for the T-PLAN-11 observer. Neither these doubles nor an assertion is the Compose drill."""

from __future__ import annotations

import unittest
from unittest import mock
from uuid import UUID

import app_path  # noqa: F401

from app_doubles import MemorySink, writer
from desk.casetrace import case_event
from desk.planning.nodes import make_check, route_after_check
from desk.planning.vocabulary import make_step
from desk.planning.wait import RECHECK, RecheckUnavailableError, WaitJournal, original, revalidate
from desk.ports import CaseServices, StubDispatcher
from desk.state import (
    CaseState,
    CaseStatus,
    ComputePayable,
    DisputeTopic,
    FetchTerms,
    FindPurchaseOrder,
    LedgerCode,
    LoadPurchaseOrder,
    LoadReceipts,
    OpenVendorDispute,
    ParkReason,
    PlanStep,
    PlanVersion,
    Predicate,
    StepAction,
    StepOutcome,
)
from servicekit.trace_schema import CaseEvent, CasePhase

CASE, VENDOR = UUID(int=11), UUID(int=12)


def completed(step: PlanStep, version: int = 1) -> StepOutcome:
    return StepOutcome(
        step_index=step.index,
        plan_version=version,
        held=True,
        observed=tuple((c.predicate, c.expected) for c in step.expects),
    )


def at_wait() -> tuple[CaseState, PlanVersion]:
    # Catalog-level fixture, not a claim that the production planner puts compute before a wait.
    # Including every kind catches an observer that silently skips a whole class of completed work.
    order = LedgerCode("PO-FIXTURE")
    actions: tuple[StepAction, ...] = (
        LoadPurchaseOrder(po_number=order),
        FindPurchaseOrder(vendor_id=VENDOR),
        LoadReceipts(po_number=order),
        FetchTerms(vendor_id=VENDOR),
        OpenVendorDispute(vendor_id=VENDOR, topic=DisputeTopic.SHIPMENT_QUANTITY),
        ComputePayable(invoice_id=CASE),
        OpenVendorDispute(vendor_id=VENDOR, topic=DisputeTopic.UNIT_CONVERSION),
    )
    plan = PlanVersion(version=1, steps=tuple(make_step(i, a) for i, a in enumerate(actions)))
    state: CaseState = {
        "case_id": CASE,
        "run_id": "wait-unit",
        "plans": [plan],
        "outcomes": [completed(s) for s in plan.steps],
        "next_step": len(plan.steps) - 1,
    }
    return state, plan


def journal_for(services: CaseServices, state: CaseState, plan: PlanVersion) -> WaitJournal:
    journal = WaitJournal(services)
    for step in plan.steps[: state["next_step"]]:
        data = journal.data(state, step, completed(step))
        if data:
            journal.remember(
                case_event(
                    services,
                    state,
                    "check",
                    CasePhase.POSTCONDITION_HELD,
                    "fixture completion",
                    plan_version=1,
                    step_index=step.index,
                    data=data,
                )
            )
    return journal


class WaitRecoveryTest(unittest.TestCase):
    """Checks: T-PLAN-11
    Targets: desk.planning.wait:revalidate, desk.planning.wait:original, desk.planning.nodes:make_check
    """

    def test_every_predicate_checked_without_contacting_an_earlier_vendor_or_reexecuting_retrieval(self) -> None:
        state, plan = at_wait()
        sink = MemorySink()
        services = CaseServices(trace=writer(sink))
        journal = journal_for(services, state, plan)
        with (
            mock.patch.object(services.vendors, "contact_and_wait", side_effect=AssertionError("vendor resent")),
            mock.patch.object(services.retriever, "retrieve", side_effect=AssertionError("retrieval executed")),
        ):
            checked, mismatch = revalidate(services, state, plan, state["next_step"], journal)
        self.assertIsNone(mismatch)
        self.assertEqual([s.step_index for s in checked], list(range(state["next_step"])))
        observed = [
            (e.step_index, p["predicate"])
            for e in sink.events
            if isinstance(e, CaseEvent) and e.data.get("schema") == RECHECK
            for p in e.data["predicates"]
        ]
        self.assertEqual(observed, [(s.index, c.predicate.value) for s in plan.steps[:-1] for c in s.expects])

    def test_an_early_change_does_not_hide_later_changes_and_there_is_only_one_trigger(self) -> None:
        class ChangedLedger(StubDispatcher):
            def recheck(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
                return StepOutcome(
                    step_index=step.index,
                    plan_version=plan_version,
                    held=False,
                    observed=tuple((c.predicate, False) for c in step.expects),
                )

        state, plan = at_wait()
        services = CaseServices(trace=writer(), dispatcher=ChangedLedger())
        checked, mismatch = revalidate(services, state, plan, state["next_step"], journal_for(services, state, plan))
        self.assertEqual(len(checked), len(plan.steps) - 1)
        self.assertIsNotNone(mismatch)
        assert mismatch is not None
        self.assertEqual((mismatch.step_index, mismatch.predicate), (0, Predicate.PURCHASE_ORDER_FOUND))
        self.assertTrue(mismatch.evidence_ids)
        self.assertFalse(checked[-1].held)

    def test_missing_receipt_parks_not_a_world_change_or_a_decision(self) -> None:
        state, _ = at_wait()
        sink = MemorySink()
        services = CaseServices(trace=writer(sink))
        # Fresh process with no durable receipt for the old successful terms read.
        delta = make_check(services)(state)
        self.assertEqual((delta["status"], delta["park_reason"]), (CaseStatus.PARKED, ParkReason.EVIDENCE_GAP))
        self.assertNotIn("mismatches", delta)
        self.assertNotIn("proposal", delta)
        self.assertEqual(route_after_check({**state, **delta}), "finalize")
        self.assertFalse(any(isinstance(e, CaseEvent) and e.phase == CasePhase.PLAN_REVISED for e in sink.events))

    def test_evidence_from_a_replaced_step_at_the_same_index_is_not_reused(self) -> None:
        state, old = at_wait()
        new_head = make_step(0, LoadPurchaseOrder(po_number=LedgerCode("PO-DIFFERENT")))
        new = PlanVersion(version=2, parent_version=1, frozen_through=0, steps=(new_head, *old.steps[1:]))
        state["plans"] = [old, new]
        with self.assertRaisesRegex(RecheckUnavailableError, "no observation"):
            original(state, new, new_head)
        # Even a corrupt frozen-through marker cannot turn a different action into a valid ancestor.
        with self.assertRaisesRegex(RecheckUnavailableError, "lineage"):
            original(state, new.model_copy(update={"frozen_through": 1}), new_head)

    def test_damaged_receipt_is_not_treated_as_an_observed_change(self) -> None:
        state, plan = at_wait()
        services = CaseServices(trace=writer())
        journal = journal_for(services, state, plan)
        ident, receipt = journal.local[CASE, "wait-unit", 1, 3]
        journal.local[CASE, "wait-unit", 1, 3] = ident, {**receipt, "sha256": "invalid"}
        with self.assertRaisesRegex(RecheckUnavailableError, "does not match"):
            revalidate(services, state, plan, state["next_step"], journal)
