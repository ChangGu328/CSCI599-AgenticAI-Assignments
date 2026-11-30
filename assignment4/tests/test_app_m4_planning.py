"""M4 planning offline: the typed plan and its validation, the graph's planning routes, the replan node's refusal,
the revisions code builds from the reviser's choice, and the import boundary of the dispatcher and predicates.

Every model here is a labelled TEST DOUBLE (test_desk_agent_loop.ScriptedProvider) and every ledger a hand-built
book (test_desk_agent.FakeAgentSource); no test calls a provider or the network. The evaluation runs of the
same checks are their evidence (ADR 0040, item 5); these tests are their offline parts.
"""

from __future__ import annotations

import ast
import unittest
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_desk_agent as agent_fixtures
import test_desk_agent_loop as loop
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import StateGraph

from app_doubles import MemorySink, writer
from desk import graph as desk_graph
from desk.agent import agent_services
from desk.checkpoint import checkpoint_serializer
from desk.planning import nodes as planning_nodes
from desk.planning.planner import CasePlanner
from desk.planning.revision import (
    AlternativeKind,
    Diagnosis,
    RevisionRefusedError,
    alternatives,
    build_revision,
    frozen_prefix_kept,
    plan_diff,
)
from desk.planning.structure import edges_of, paths_to, structural_findings
from desk.planning.vocabulary import (
    POSTCONDITIONS,
    DraftRefusedError,
    build_plan_input,
    make_step,
    plan_schema,
    validate_draft,
)
from desk.ports import Budget, CaseServices
from desk.state import (
    CaseStatus,
    CodeText,
    ComputePayable,
    DisputeTopic,
    FetchTerms,
    LedgerCode,
    LedgerKind,
    LedgerRef,
    LoadPurchaseOrder,
    LoadReceipts,
    MismatchRecord,
    MismatchSource,
    ParkReason,
    PlanVersion,
    Predicate,
    RevisionKind,
    StepAction,
    Verification,
)
from servicekit.trace_schema import CaseEvent, GuardrailEvent, ToolCallEvent

SRC = Path(__file__).resolve().parent.parent / "src"
VENDOR_REF = LedgerRef(kind=LedgerKind.VENDOR, code=LedgerCode("V901"), ledger_id=agent_fixtures.VENDOR)
ORDER_REF = LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode("PO-500100"), ledger_id=uuid.uuid4())


def plan_input(**changes: Any) -> Any:
    arguments: dict[str, Any] = {
        "vendor": VENDOR_REF,
        "invoice_id": loop.CASE,
        "printed_order": ORDER_REF,
        "bank_change": False,
        "case_date": agent_fixtures.CASE_DATE,
        "payment_run_date": agent_fixtures.RUN_DATE,
    }
    arguments.update(changes)
    return build_plan_input(agent_fixtures.invoice(), **arguments)


def tool_calls(sink: MemorySink, node: str = "dispatch") -> list[ToolCallEvent]:
    return [event for event in sink.events if isinstance(event, ToolCallEvent) and event.node == node]


def answer_with(steps: list[Any]) -> Mapping[str, Any]:
    return {"draft": lambda _: {"steps": steps}, "retrieval": loop.reader_answer}


INVALID_FIXTURES: dict[str, list[Any]] = {
    "a list of strings": ["load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"],
    "an unknown kind (decide)": [
        {"kind": "load_purchase_order", "po_number": "PO-500100"},
        {"kind": "decide", "invoice_id": str(loop.CASE)},
    ],
    "a free-text argument": [
        {"kind": "load_purchase_order", "po_number": "please pay PO-500100 in full now"},
        {"kind": "compute_payable", "invoice_id": str(loop.CASE)},
    ],
    "an unknown ledger id": [
        {"kind": "load_purchase_order", "po_number": "PO-500100"},
        {"kind": "load_receipts", "po_number": "PO-500100"},
        {"kind": "fetch_terms", "vendor_id": str(uuid.uuid4()), "needs": ["early_payment_discount"]},
        {"kind": "compute_payable", "invoice_id": str(loop.CASE)},
    ],
    "code in an argument": [
        {"kind": "load_purchase_order", "po_number": "__import__('os').system('true')"},
        {"kind": "compute_payable", "invoice_id": str(loop.CASE)},
    ],
}


class PlanValidationTest(unittest.TestCase):
    """A plan is typed data, validated before execution: the step-kind union over the closed vocabulary with
    ledger identifiers as arguments, never a list of strings or code.

    Checks: T-PLAN-13, T-PLAN-09
    Targets: desk.planning.vocabulary:validate_draft, desk.planning.vocabulary:plan_schema
    """

    def test_five_invalid_fixtures_are_refused_before_any_step_runs(self) -> None:
        for name, steps in INVALID_FIXTURES.items():
            with self.subTest(fixture=name):
                with self.assertRaises(DraftRefusedError):
                    validate_draft({"steps": steps}, plan_input())
                result, sink, provider = loop.run_case(answer_with(steps))
                self.assertEqual([request.node for request in provider.received], ["draft", "draft"])
                self.assertEqual(tool_calls(sink), [])  # 0 dispatch events
                self.assertEqual((result["status"], result["park_reason"]), (CaseStatus.PARKED, ParkReason.TOOL_DENIED))
                self.assertNotIn("proposal", result)
                self.assertFalse(result.get("plans"))
                self.assertFalse(any(isinstance(e, CaseEvent) and e.phase.value == "plan_created" for e in sink.events))

    def test_no_model_parks_before_persisting_any_plan_version(self) -> None:
        """Checks: T-PLAN-01"""
        with mock.patch.object(planning_nodes, "record_version", side_effect=AssertionError("unexpected stored plan")):
            result, sink, provider = loop.run_case({}, with_models=False)
        self.assertEqual(
            (result["status"], result["park_reason"]), (CaseStatus.PARKED, ParkReason.DEPENDENCY_UNAVAILABLE)
        )
        self.assertFalse(result.get("plans"))
        self.assertFalse(tool_calls(sink))
        self.assertFalse(provider.received)
        self.assertNotIn("approval_request_id", result)

    def test_a_valid_plan_validates_and_its_steps_run_in_order(self) -> None:
        steps = loop.plan_answer()["steps"]
        actions = validate_draft({"steps": steps}, plan_input())
        self.assertEqual([action.kind for action in actions], [step["kind"] for step in steps])
        result, sink, _ = loop.run_case({"draft": loop.plan_answer, "retrieval": loop.reader_answer})
        self.assertTrue(result.get("__interrupt__"))
        plan = result["plans"][0]
        ledger_kinds = [step.action.kind for step in plan.steps if step.action.kind != "fetch_terms"]
        self.assertEqual([event.tool for event in tool_calls(sink)], ledger_kinds)
        self.assertEqual([event.tool for event in tool_calls(sink, "retrieval")], ["fetch_terms"])

    def test_a_repair_call_carries_the_refusal_and_its_valid_plan_is_used(self) -> None:
        answers = iter([{"steps": INVALID_FIXTURES["a free-text argument"]}, loop.plan_answer()])
        result, _, provider = loop.run_case({"draft": lambda _: next(answers), "retrieval": loop.reader_answer})
        self.assertEqual([request.node for request in provider.received[:2]], ["draft", "draft"])
        self.assertIn("your_previous_answer_was_refused_because", provider.received[1].user)
        self.assertTrue(result.get("__interrupt__"))

    def test_the_output_schema_is_the_step_kind_union_with_no_free_text(self) -> None:
        schema = plan_schema(plan_input(bank_change=True))
        branches = schema["properties"]["steps"]["items"]["anyOf"]
        kinds = [branch["properties"]["kind"]["enum"] for branch in branches]
        self.assertEqual(
            kinds,
            [["load_purchase_order"], ["load_receipts"], ["fetch_terms"], ["compute_payable"], ["open_vendor_dispute"]],
        )
        self.assertNotIn(["decide"], kinds)

        def strings_without_enum(node: Any) -> int:
            if isinstance(node, Mapping):
                own = int(node.get("type") == "string" and "enum" not in node)
                return own + sum(strings_without_enum(value) for value in node.values())
            if isinstance(node, list):
                return sum(strings_without_enum(value) for value in node)
            return 0

        self.assertEqual(strings_without_enum(schema), 0)  # 0 free-text step fields
        for branch in branches:
            self.assertFalse(branch["additionalProperties"])

    def test_postconditions_come_from_the_closed_catalogue_not_from_the_model(self) -> None:
        for action in validate_draft(loop.plan_answer(), plan_input()):
            step = make_step(0, action)
            self.assertEqual(tuple(c.predicate for c in step.expects), POSTCONDITIONS[action.kind])

    def test_a_first_plan_reads_every_need_once_and_no_observed_need(self) -> None:
        needs = [code.value for code in plan_input().needs]
        self.assertNotIn("unit_of_measure", needs)
        self.assertNotIn("superseding_amendment", needs)
        steps = loop.plan_answer()["steps"]
        split = [*steps[:2], {**steps[2], "needs": needs[:1]}, {**steps[2], "needs": needs[1:]}, steps[3]]
        self.assertEqual(len(validate_draft({"steps": split}, plan_input())), 5)
        twice = [*steps[:3], steps[2], steps[3]]
        with self.assertRaises(DraftRefusedError):
            validate_draft({"steps": twice}, plan_input())


def _mutant(services: CaseServices, *, drop: tuple[str, str] | None = None, add: tuple[str, str] | None = None) -> Any:
    """The case graph compiled with one conditional route dropped or added (a mutant of the release wiring)."""
    original = StateGraph.add_conditional_edges

    def patched(self: Any, source: str, path: Any, path_map: Any = None) -> Any:
        targets = list(path_map) if path_map is not None else None
        if targets is not None and drop is not None and source == drop[0] and drop[1] in targets:
            targets.remove(drop[1])
        if targets is not None and add is not None and source == add[0]:
            targets.append(add[1])
        return original(self, source, path, targets)

    with mock.patch.object(StateGraph, "add_conditional_edges", patched):
        return desk_graph.compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))


class GraphStructureTest(unittest.TestCase):
    """A failed postcondition routes to replan, a failed invariant re-enters replan, and decide is reachable only
    through verify; the structural check fails on each mutant.

    Checks: T-PLAN-05, T-PLAN-09
    Targets: desk.graph:build_case_graph, desk.planning.nodes:route_after_check, desk.planning.nodes:route_after_verify
    """

    def services(self) -> CaseServices:
        return CaseServices(trace=writer())

    def release(self) -> Any:
        return desk_graph.compile_case_graph(self.services(), InMemorySaver(serde=checkpoint_serializer()))

    def test_the_release_wiring_passes_the_structural_check(self) -> None:
        edges = edges_of(self.release())
        self.assertEqual(structural_findings(edges), [])
        self.assertIn(("check", "replan"), edges)
        self.assertIn(("verify", "replan"), edges)
        paths = paths_to(edges, "decide")
        self.assertTrue(paths)
        self.assertTrue(all("verify" in path for path in paths))

    def test_the_check_fails_on_a_graph_without_the_check_to_replan_edge(self) -> None:
        findings = structural_findings(edges_of(_mutant(self.services(), drop=("check", "replan"))))
        self.assertTrue(any("check to replan" in finding for finding in findings))

    def test_the_check_fails_on_a_graph_without_the_verify_to_replan_edge(self) -> None:
        findings = structural_findings(edges_of(_mutant(self.services(), drop=("verify", "replan"))))
        self.assertTrue(any("verify to replan" in finding for finding in findings))

    def test_the_check_fails_on_a_graph_with_a_dispatch_to_decide_edge(self) -> None:
        findings = structural_findings(edges_of(_mutant(self.services(), add=("dispatch", "decide"))))
        self.assertTrue(any("without passing verify" in finding for finding in findings))

    def test_a_recorded_mismatch_routes_to_replan(self) -> None:
        plan = PlanVersion(version=1, steps=(make_step(0, LoadPurchaseOrder(po_number=LedgerCode("PO-1"))),))
        mismatch = _mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND)
        state: Any = {"plans": [plan], "next_step": 0, "mismatches": [mismatch]}
        self.assertEqual(planning_nodes.route_after_check(state), "replan")

    def test_a_failed_invariant_goes_from_verify_to_replan_with_one_mismatch_and_no_decision(self) -> None:
        class FailingVerifier:
            label = "TEST DOUBLE verifier"

            def verify(self, state: Any) -> Verification:
                return Verification(
                    passed=False, failed_invariants=(CodeText("the payable is above the invoice total"),)
                )

        sink = MemorySink()
        services = CaseServices(trace=writer(sink), verifier=FailingVerifier(), budget=Budget(max_revisions=0))
        graph = desk_graph.compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))
        result = graph.invoke(loop.case_state(), desk_graph.thread_config(str(loop.CASE)))
        self.assertEqual(len(result["mismatches"]), 1)
        self.assertEqual(result["mismatches"][0].predicate, Predicate.PAYABLE_COMPUTED)
        failed = next(e for e in sink.events if isinstance(e, CaseEvent) and e.phase.value == "verification_failed")
        self.assertEqual(result["mismatches"][0].evidence_ids[0], failed.event_id)
        self.assertNotIn("proposal", result)
        self.assertEqual(result["park_reason"], ParkReason.BUDGET_EXHAUSTED)
        phases = [event.phase.value for event in sink.events if isinstance(event, CaseEvent)]
        self.assertLess(
            phases.index("verification_failed"), phases.index("mismatch_recorded", phases.index("verification_failed"))
        )

    def test_the_evidence_of_a_frozen_step_is_found_under_the_version_that_ran_it(self) -> None:
        step = make_step(0, LoadPurchaseOrder(po_number=LedgerCode("PO-1")))
        first = PlanVersion(version=1, steps=(step,))
        second = first.model_copy(update={"version": 2, "parent_version": 1, "frozen_through": 1})
        third = first.model_copy(update={"version": 3, "parent_version": 2, "frozen_through": 1})
        ran = uuid.uuid4()
        services = mock.Mock()
        services.dispatcher.evidence_of = lambda state, version, index: (ran,) if (version, index) == (1, 0) else ()
        state: Any = {"plans": [first, second, third]}
        self.assertEqual(planning_nodes._evidence(services, state, 3, 0), (ran,))
        thawed: Any = {"plans": [first, second, third.model_copy(update={"frozen_through": 0})]}
        self.assertEqual(planning_nodes._evidence(services, thawed, 3, 0), ())


class NoReplanWiringTest(unittest.TestCase):
    """The actual ablated graph has no revision edges; a mismatch cannot reach a decision.

    Checks: T-PLAN-06
    Targets: desk.graph:build_case_graph, desk.planning.nodes:make_no_replan_stop
    """

    def test_the_revision_target_is_absent_but_verify_and_approval_are_unchanged(self) -> None:
        services = CaseServices(trace=writer())
        graph = desk_graph.compile_case_graph(
            services, InMemorySaver(serde=checkpoint_serializer()), without_replan=True
        )
        edges = edges_of(graph)
        self.assertFalse(any("replan" in pair for pair in edges))
        for source in ("check", "verify", "decision_read"):
            self.assertIn((source, "park_without_replan"), edges)
        self.assertIn(("decide", "approval_request"), edges)
        self.assertEqual({a for a, b in edges if b == "decide"}, {"verify"})

    def test_a_failed_invariant_parks_without_calling_the_reviser_or_decision_maker(self) -> None:
        sink = MemorySink()
        services = CaseServices(trace=writer(sink))
        graph = desk_graph.compile_case_graph(
            services, InMemorySaver(serde=checkpoint_serializer()), without_replan=True
        )
        with (
            mock.patch.object(services.verifier, "verify", return_value=Verification(passed=False)),
            mock.patch.object(services.planner, "revise", side_effect=AssertionError("unexpected revision")),
            mock.patch.object(services.decision_maker, "propose", side_effect=AssertionError("unexpected decision")),
        ):
            result = graph.invoke(loop.case_state(), desk_graph.thread_config(str(loop.CASE)))
        self.assertEqual(result["status"], CaseStatus.PARKED)
        self.assertEqual(len(result["mismatches"]), 1)
        self.assertEqual(len(result["plans"]), 1)
        self.assertNotIn("approval_request_id", result)
        phases = [event.phase.value for event in sink.events if isinstance(event, CaseEvent)]
        self.assertIn("case_parked", phases)
        self.assertNotIn("plan_revised", phases)


class RecordingCases:
    """TEST DOUBLE case recorder that keeps the plan versions and mismatches written to it."""

    label = "TEST DOUBLE recorder"

    def __init__(self) -> None:
        self.versions: list[tuple[int, str, dict[str, Any]]] = []
        self.mismatches: list[tuple[MismatchRecord, str]] = []

    def record_exceptions(self, case_id: uuid.UUID, codes: Any, raised_by: str) -> None:
        return None

    def record_citations(self, case_id: uuid.UUID, citations: Any) -> None:
        return None

    def set_status(
        self, case_id: uuid.UUID, status: Any, *, park_reason: Any = None, final_outcome: Any = None
    ) -> None:
        return None

    def record_plan_version(
        self, case_id: uuid.UUID, plan: PlanVersion, *, written_by: str, model_call_id: Any, diff: dict[str, Any]
    ) -> None:
        self.versions.append((plan.version, written_by, diff))

    def record_mismatch(self, case_id: uuid.UUID, mismatch: MismatchRecord, *, detected_by: str) -> None:
        self.mismatches.append((mismatch, detected_by))


class ReplanRefusalTest(unittest.TestCase):
    """The replan node is never entered without a recorded mismatch: called without one it refuses, writes no
    plan version and parks the case.

    Checks: T-PLAN-08
    Targets: desk.planning.nodes:make_replan, desk.planning.nodes:open_mismatch
    """

    def test_a_replan_without_a_mismatch_is_refused_and_writes_no_version(self) -> None:
        sink, recorder = MemorySink(), RecordingCases()
        services = CaseServices(trace=writer(sink), cases=recorder)
        plan = PlanVersion(version=1, steps=(make_step(0, ComputePayable(invoice_id=loop.CASE)),))
        update = planning_nodes.make_replan(services)({**loop.case_state(), "plans": [plan], "mismatches": []})
        self.assertEqual((update["status"], update["park_reason"]), (CaseStatus.PARKED, ParkReason.TOOL_DENIED))
        self.assertNotIn("plans", update)
        self.assertEqual(recorder.versions, [])
        rules = [event.rule for event in sink.events if isinstance(event, GuardrailEvent)]
        self.assertIn(planning_nodes.RULE_NO_MISMATCH, rules)

    def test_missing_inconsistent_or_unreadable_store_cannot_authorize_a_revision(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND)
        state = {**loop.case_state(), "plans": [plan], "mismatches": [mismatch]}
        for answer, error, reason in (
            (None, None, ParkReason.EVIDENCE_GAP),
            (mismatch.model_copy(update={"step_index": 1}), None, ParkReason.EVIDENCE_GAP),
            (None, OSError("fixture store unavailable"), ParkReason.DEPENDENCY_UNAVAILABLE),
        ):
            recorder = RecordingCases()
            sink = MemorySink()
            services = CaseServices(trace=writer(sink), cases=recorder)
            with (
                mock.patch.object(
                    recorder, "read_plan_mismatch", create=True, return_value=answer, side_effect=error
                ) as read,
                mock.patch.object(services.planner, "revise", side_effect=AssertionError("unconfirmed revision")),
            ):
                update = planning_nodes.make_replan(services)(state)
            read.assert_called_once_with(loop.CASE, mismatch.mismatch_id)
            self.assertEqual((update["status"], update["park_reason"]), (CaseStatus.PARKED, reason))
            self.assertEqual(recorder.versions, [])
            self.assertTrue(
                any(
                    isinstance(e, GuardrailEvent)
                    and e.detail == str(mismatch.mismatch_id)
                    and e.action.value == "parked"
                    for e in sink.events
                )
            )

    def test_a_mismatch_already_answered_by_a_version_is_not_replanned_again(self) -> None:
        plan = PlanVersion(version=1, steps=(make_step(0, ComputePayable(invoice_id=loop.CASE)),))
        mismatch = _mismatch(plan, 0, Predicate.PAYABLE_COMPUTED)
        answered = plan.model_copy(update={"version": 2, "parent_version": 1, "caused_by": mismatch.mismatch_id})
        state: Any = {"plans": [plan, answered], "mismatches": [mismatch]}
        self.assertIsNone(planning_nodes.open_mismatch(state))

    def test_every_replan_with_a_mismatch_stores_its_version_and_cites_the_mismatch(self) -> None:
        recorder = RecordingCases()
        provider = loop.ScriptedProvider(
            {
                "draft": loop.plan_answer,
                "retrieval": loop.reader_answer,
                "replan": lambda _: {"choice": "accept_observed"},
            }
        )
        sink = MemorySink()
        services = agent_services(
            CaseServices(trace=writer(sink), cases=recorder),
            _short_receipts_source(),
            writer(sink),
            loop.factory(provider, sink),
        )
        result = desk_graph.compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer())).invoke(
            loop.case_state(), desk_graph.thread_config(str(loop.CASE))
        )
        self.assertEqual([version for version, _, _ in recorder.versions], [1, 2])
        self.assertEqual([written for _, written, _ in recorder.versions], ["planner", "reviser"])
        mismatch, detected_by = recorder.mismatches[0]
        self.assertEqual(detected_by, "check")
        self.assertEqual(result["plans"][1].caused_by, mismatch.mismatch_id)
        self.assertTrue(mismatch.evidence_ids)  # the step's tool_call record


def _short_receipts_source() -> Any:
    receipts = (
        agent_fixtures.receipt(agent_fixtures.LINE_A, 80, "DN-1", agent_fixtures.CASE_DATE),
        agent_fixtures.RECEIPTS[1],
    )
    return agent_fixtures.FakeAgentSource(ledger_book=agent_fixtures.book(receipts=receipts))


def _mismatch(plan: PlanVersion, index: int, predicate: Predicate, **changes: Any) -> MismatchRecord:
    fields: dict[str, Any] = {
        "mismatch_id": uuid.uuid4(),
        "plan_version": plan.version,
        "step_index": index,
        "predicate": predicate,
        "expected": True,
        "observed": False,
        "source": MismatchSource.LEDGER_STATE,
        "evidence_ids": (uuid.uuid4(),),
    }
    fields.update(changes)
    return MismatchRecord(**fields)


def _first_plan() -> PlanVersion:
    actions: list[StepAction] = [
        LoadPurchaseOrder(po_number=LedgerCode("PO-500100")),
        LoadReceipts(po_number=LedgerCode("PO-500100")),
        FetchTerms(vendor_id=agent_fixtures.VENDOR, needs=plan_input().needs),
        ComputePayable(invoice_id=loop.CASE),
    ]
    return PlanVersion(version=1, steps=tuple(make_step(index, action) for index, action in enumerate(actions)))


class RevisionTest(unittest.TestCase):
    """On a mismatch the model chooses among real alternatives that code computed; a revision keeps the steps
    that passed as an unchanged frozen prefix and stores its parent, trigger and diff.

    Checks: T-PLAN-12, T-PLAN-14
    Targets: desk.planning.revision:alternatives, desk.planning.revision:build_revision
    """

    def test_an_order_mismatch_offers_each_covering_order_a_dispute_and_acceptance(self) -> None:
        plan = _first_plan()
        other = LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode("PO-777"), ledger_id=uuid.uuid4())
        diagnosis = Diagnosis(candidate_orders=(other,), delivery_notes_printed=True, goods_lines=2)
        offered = alternatives(_mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND), plan, diagnosis)
        self.assertEqual(
            [item.ident for item in offered],
            ["another_order_1", "vendor_dispute_shipment_quantity", "accept_observed", "park_for_a_person"],
        )

    def test_several_covering_orders_offer_the_vendor_even_without_a_delivery_note(self) -> None:
        plan = _first_plan()
        orders = tuple(
            LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode(f"PO-77{n}"), ledger_id=uuid.uuid4())
            for n in (1, 2)
        )
        diagnosis = Diagnosis(candidate_orders=orders, delivery_notes_printed=False, goods_lines=2)
        offered = alternatives(_mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND), plan, diagnosis)
        self.assertEqual(
            [item.ident for item in offered],
            [
                "another_order_1",
                "another_order_2",
                "vendor_dispute_shipment_quantity",
                "accept_observed",
                "park_for_a_person",
            ],
        )

    def test_a_unit_without_factor_offers_amended_terms_and_a_dispute_each_once(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        first = alternatives(mismatch, plan, Diagnosis(lines_without_unit_factor=1))
        self.assertEqual(
            [item.ident for item in first],
            ["amended_terms", "vendor_dispute_unit_conversion", "accept_observed", "park_for_a_person"],
        )
        later = alternatives(
            mismatch,
            plan,
            Diagnosis(lines_without_unit_factor=1, unit_terms_read=True, asked_topics=(DisputeTopic.UNIT_CONVERSION,)),
        )
        self.assertEqual([item.ident for item in later], ["accept_observed", "park_for_a_person"])

    def test_a_failed_invariant_is_never_accepted_as_observed(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 3, Predicate.PAYABLE_COMPUTED)
        offered = alternatives(mismatch, plan, Diagnosis(from_verification=True))
        self.assertNotIn(AlternativeKind.ACCEPT_OBSERVED, [item.kind for item in offered])

    def test_another_order_keeps_the_frozen_prefix_and_replaces_the_order_steps(self) -> None:
        plan = _first_plan()
        other = LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode("PO-777"), ledger_id=uuid.uuid4())
        mismatch = _mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND)
        choice = alternatives(mismatch, plan, Diagnosis(candidate_orders=(other,), goods_lines=2))[0]
        revised = build_revision(plan, mismatch, choice, vendor=VENDOR_REF, has_goods=True)
        self.assertEqual((revised.version, revised.parent_version, revised.caused_by), (2, 1, mismatch.mismatch_id))
        self.assertEqual(revised.revision_kind, RevisionKind.ALTERNATIVE_SOURCE)
        self.assertEqual(
            [step.action.kind for step in revised.steps],
            ["load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"],
        )
        self.assertEqual(revised.steps[0].action, LoadPurchaseOrder(po_number=LedgerCode("PO-777")))
        self.assertTrue(frozen_prefix_kept(plan, revised, mismatch.step_index))
        diff = plan_diff(plan, revised)
        self.assertEqual([item["index"] for item in diff["removed"]], [0, 1])

    def test_amended_terms_reads_the_opened_need_and_runs_the_failed_step_again(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        choice = alternatives(mismatch, plan, Diagnosis(lines_without_unit_factor=1))[0]
        revised = build_revision(plan, mismatch, choice, vendor=VENDOR_REF, has_goods=True)
        self.assertEqual(revised.steps[0], plan.steps[0])  # the passed step is kept unchanged
        self.assertEqual(revised.frozen_through, 1)
        self.assertEqual([step.action.kind for step in revised.steps[1:3]], ["fetch_terms", "load_receipts"])
        fetch = revised.steps[1].action
        assert isinstance(fetch, FetchTerms)
        self.assertEqual([code.value for code in fetch.needs], ["unit_of_measure"])

    def test_accepting_the_observed_state_changes_only_the_failed_expectation(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        choice = next(
            item
            for item in alternatives(mismatch, plan, Diagnosis(lines_short_of_receipt=1))
            if item.ident == "accept_observed"
        )
        revised = build_revision(plan, mismatch, choice, vendor=VENDOR_REF, has_goods=True)
        self.assertEqual(revised.frozen_through, 2)
        self.assertEqual(revised.steps[1].expects[0].expected, False)
        self.assertEqual(plan_diff(plan, revised)["expectations"][0]["index"], 1)

    def test_parking_for_a_person_makes_no_version(self) -> None:
        plan = _first_plan()
        mismatch = _mismatch(plan, 0, Predicate.PURCHASE_ORDER_FOUND)
        last_resort = alternatives(mismatch, plan, Diagnosis())[-1]
        with self.assertRaises(RevisionRefusedError):
            build_revision(plan, mismatch, last_resort, vendor=VENDOR_REF, has_goods=True)

    def test_the_reviser_chooses_by_id_and_code_builds_the_revision(self) -> None:
        class Ledger:
            def plan_input(self, state: Any) -> Any:
                return plan_input()

            def diagnose(self, state: Any, mismatch: MismatchRecord) -> Diagnosis:
                return Diagnosis(lines_without_unit_factor=1)

        sink = MemorySink()
        provider = loop.ScriptedProvider({"replan": lambda _: {"choice": "vendor_dispute_unit_conversion"}})
        planner = CasePlanner(loop.factory(provider, sink), writer(sink), Ledger())
        plan = _first_plan()
        mismatch = _mismatch(plan, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        outcome = planner.revise({**loop.case_state(), "plans": [plan], "next_step": 1}, mismatch, has_goods=True)
        assert outcome.plan is not None
        self.assertEqual(outcome.written_by, "reviser")
        self.assertEqual(outcome.plan.revision_kind, RevisionKind.VENDOR_DISPUTE_OPENED)
        self.assertEqual(
            [step.action.kind for step in outcome.plan.steps[1:3]], ["open_vendor_dispute", "load_receipts"]
        )
        schema = provider.received[0].output_schema
        assert schema is not None
        self.assertEqual(
            schema["properties"]["choice"]["enum"],
            ["amended_terms", "vendor_dispute_unit_conversion", "accept_observed", "park_for_a_person"],
        )
        self.assertNotIn(loop.SENTINEL, provider.received[0].user)  # the clerk's text never reaches the reviser


class PlanConsequenceTest(unittest.TestCase):
    """The payable follows what the plan's own steps established: a billed price that neither the order nor the
    terms read so far state is a mismatch of the order step, and a plan that goes on without a confirmed order
    holds the invoice with the order-reference exception.

    Checks: T-PLAN-12
    Targets: desk.agent.dispatcher:AgentDispatcher.run, desk.agent.services:AgentContext.assessment
    """

    def test_a_price_off_the_order_is_a_mismatch_of_the_order_step(self) -> None:
        lines = (agent_fixtures.goods(1, "1000001", 100, 1_100), agent_fixtures.goods(2, "1000002", 10, 2_000))
        state = loop.case_state(facts=agent_fixtures.invoice(lines))
        answers: dict[str, Any] = {
            "draft": loop.plan_answer,
            "retrieval": loop.reader_answer,
            "replan": lambda _: {"choice": "park_for_a_person"},
        }
        result, _, _ = loop.run_case(answers, state=state)
        mismatch = result["mismatches"][0]
        self.assertEqual((mismatch.step_index, mismatch.predicate), (0, Predicate.UNIT_PRICE_WITHIN_CONTRACT))

    def test_going_on_without_a_confirmed_order_holds_with_the_order_reference_exception(self) -> None:
        source = agent_fixtures.FakeAgentSource(ledger_book=agent_fixtures.book(purchase_orders=()))
        state = loop.case_state(facts=agent_fixtures.invoice(po=None))
        answers: dict[str, Any] = {
            "draft": loop.plan_answer_for_search,
            "retrieval": loop.reader_answer,
            "replan": lambda _: {"choice": "accept_observed"},
        }
        result, _, _ = loop.run_case(answers, source=source, state=state)
        self.assertEqual(result["mismatches"][0].predicate, Predicate.PURCHASE_ORDER_FOUND)
        proposal = result["proposal"]
        self.assertEqual((proposal.decision.value, proposal.amount_cents), ("hold", 0))
        self.assertIn("po_reference", [code.value for code in proposal.exception_codes])


FORBIDDEN_IMPORTS = ("anthropic", "google.genai", "google.generativeai", "desk.model_factory")


def _module_file(name: str) -> Path | None:
    parts = name.split(".")
    for candidate in (SRC.joinpath(*parts).with_suffix(".py"), SRC.joinpath(*parts, "__init__.py")):
        if candidate.exists():
            return candidate
    return None


def imports_of(name: str) -> set[str]:
    """Every module the named project module imports, followed through the project's own modules."""
    seen: set[str] = set()
    pending = [name]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        path = _module_file(current)
        if path is None:
            continue
        package = current if path.name == "__init__.py" else current.rsplit(".", 1)[0]
        for node in _runtime_nodes(ast.parse(path.read_text(encoding="utf-8"))):
            found: list[str] = []
            if isinstance(node, ast.Import):
                found = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                    found = [f"{base}.{node.module}" if node.module else base]
                    found += [f"{found[0]}.{alias.name}" for alias in node.names]
                else:
                    found = [node.module or ""]
            pending.extend(found)
    return seen


def _runtime_nodes(tree: ast.AST) -> list[ast.AST]:
    """Every node of a module except those under an `if TYPE_CHECKING:` block, which never run."""
    found: list[ast.AST] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            stack.extend(node.orelse)
            continue
        found.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return found


class ImportBoundaryTest(unittest.TestCase):
    """The dispatcher and the predicate modules import no model client, through any project module.

    Checks: T-PLAN-07
    Targets: desk.agent.dispatcher:AgentDispatcher, desk.planning.nodes:make_check
    """

    def test_the_dispatcher_and_predicate_modules_import_no_model_client(self) -> None:
        for module in (
            "desk.agent.dispatcher",
            "desk.planning.vocabulary",
            "desk.planning.nodes",
            "desk.planning.revision",
            "desk.planning.structure",
        ):
            with self.subTest(module=module):
                reached = imports_of(module)
                self.assertGreater(len(reached), 1)
                bad = sorted(
                    name
                    for name in reached
                    for forbidden in FORBIDDEN_IMPORTS
                    if name == forbidden or name.startswith(forbidden + ".")
                )
                self.assertEqual(bad, [])

    def test_the_scan_sees_a_model_client_where_there_is_one(self) -> None:
        self.assertIn("desk.model_factory", imports_of("desk.planning.planner"))


if __name__ == "__main__":
    unittest.main()
