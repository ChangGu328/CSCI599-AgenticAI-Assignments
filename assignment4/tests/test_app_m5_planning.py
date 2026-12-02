"""M5's iterative retrieval inside M4's plans: several fetch-terms steps, a revision, and a wait for a vendor.

The case runs through the compiled graph with the hand-built book of tests/test_desk_agent.py. Every model is a
TEST DOUBLE: ScriptedProvider answers the planner, the reviser and the clause reader, RuleChooser picks the
loop's actions, and BookSearch returns every section of the book. No test calls a provider or the network, and
none is the Compose drill of T-PLAN-11.

Checks: T-RAG-04, T-RAG-07
"""

from __future__ import annotations

import copy
import datetime
import json
import unittest
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import app_path  # noqa: F401

import test_desk_agent as fixtures
import test_desk_agent_loop as loop_fixtures
from langgraph.checkpoint.memory import InMemorySaver

from app_doubles import MemorySink, writer
from desk.agent import agent_services
from desk.agent.retrieval import merge_rounds, one_shot
from desk.agent.services import GAP_BLOCKS_PAYMENT, NEED_UNCITED, TERMS_UNREAD, AgentContext, CaseWork, merge_terms
from desk.agent.terms import GoverningTerms
from desk.agent.terms import NeedKind as ReaderNeed
from desk.baseline_ledger import OrderLine
from desk.casework import DURABILITY
from desk.checkpoint import checkpoint_serializer
from desk.graph import compile_case_graph, thread_config
from desk.planning.revision import AlternativeKind, alternatives, build_revision
from desk.planning.vocabulary import make_step
from desk.planning.wait import RECEIPT, RecheckUnavailableError
from desk.ports import CaseServices
from desk.retrieval.chooser import RuleChooser
from desk.retrieval.loop import (
    RULE_UNCITED_FINAL,
    UNREAD_PRICE,
    IterativeRetrieval,
    _governing_digest,
    _with_sections,
    memory_iterative_retrieval,
)
from desk.retrieval.needs import EvidenceNeed, NeedKind, evidence_needs, need_of
from desk.retrieval.search import SearchOutcome
from desk.state import (
    CaseStatus,
    ComputePayable,
    ExceptionCode,
    FetchTerms,
    LedgerCode,
    LedgerKind,
    LedgerRef,
    LoadPurchaseOrder,
    MismatchRecord,
    MismatchSource,
    ParkReason,
    PlanStep,
    PlanVersion,
    Predicate,
    ProposedDecision,
    StepOutcome,
)
from servicekit.trace_schema import CaseEvent, GuardrailEvent

AMENDED = fixtures.section_id("Amendment 1", "2")
LATE_RUN = datetime.date(2026, 5, 29)
GOVERNING = {
    NeedKind.DISCOUNT_TERMS: fixtures.PAYMENT,
    NeedKind.UNIT_PRICE: fixtures.B_PRICES,
    NeedKind.RECEIPT_POLICY: fixtures.section_id("Payables Policy", "7"),
    NeedKind.PO_POLICY: fixtures.section_id("Payables Policy", "10"),
}


class BookSearch:
    """TEST DOUBLE search: every section of the book, in its order."""

    label = "TEST DOUBLE: every section of the fixture book"

    def search(self, *arguments: Any, **keywords: Any) -> SearchOutcome:
        return SearchOutcome(tuple(section.section_id for section in fixtures.sections()), "TEST DOUBLE")


def cites_governing(need: EvidenceNeed, section: Any) -> bool:
    return bool(section.section_id == GOVERNING.get(need.kind))


def cites_amendment_first(need: EvidenceNeed, section: Any) -> bool:
    """The first price need is cited in the amendment, which the first reading was not given; the later one in the
    schedule that states the price."""
    wanted = AMENDED if need.need_id == "N1" else fixtures.B_PRICES
    return need.kind == NeedKind.UNIT_PRICE and section.section_id == wanted


def reads_what_it_is_given(request: Any) -> dict[str, Any]:
    """The reader double's answer, with the statements of the sections that the request holds."""
    answer = loop_fixtures.reader_answer(request)
    if str(fixtures.PAYMENT) not in request.user:
        answer["payment_terms"] = []
    if str(fixtures.B_PRICES) not in request.user:
        answer["item_prices"] = []
    return answer


class Case:
    """One case of the agent wiring with the loop, its doubles and their calls."""

    def __init__(
        self,
        *,
        allowed: Callable[[EvidenceNeed, Any], bool] = cites_governing,
        source: fixtures.FakeAgentSource | None = None,
        plan: Callable[[Any], Any] = loop_fixtures.plan_answer,
        late: bool = False,
        loop: bool = True,
    ) -> None:
        self.sink = MemorySink()
        self.source = source or fixtures.FakeAgentSource()
        self.chooser = RuleChooser(allowed)
        self.retrieval: IterativeRetrieval | None = (
            memory_iterative_retrieval(BookSearch(), lambda *_: self.chooser) if loop else None
        )
        self.provider = loop_fixtures.ScriptedProvider(
            {"draft": plan, "retrieval": reads_what_it_is_given, "replan": lambda _: {"choice": "recheck"}}
        )
        self.services = agent_services(
            CaseServices(trace=writer(self.sink)),
            self.source,
            writer(self.sink),
            loop_fixtures.factory(self.provider, self.sink),
            after_screen=self.retrieval,
        )
        self.context: AgentContext = loop_fixtures.context_of(self.services)
        self.state: Any = loop_fixtures.case_state()
        if late:  # no early-payment discount: the case has no exception code and needs the price in force
            self.state["scheduled_payment_run_date"] = LATE_RUN

    def run(self) -> dict[str, Any]:
        graph = compile_case_graph(self.services, InMemorySaver(serde=checkpoint_serializer()))
        # As desk runs it (ADR 0084): the loop's nested run must not take over a durability that needs checkpoints.
        config = thread_config(str(loop_fixtures.CASE))
        result: dict[str, Any] = graph.invoke(self.state, config, durability=DURABILITY)
        self.state = {**self.state, **{k: v for k, v in result.items() if not k.startswith("__")}}
        return result

    @property
    def work(self) -> Any:
        return self.context.work(self.state)

    def reads(self) -> int:
        return sum(1 for request in self.provider.received if request.node == "retrieval")

    def fetch_steps(self) -> list[PlanStep]:
        return [step for step in self.state["plans"][-1].steps if isinstance(step.action, FetchTerms)]


def split_plan(request: Any) -> dict[str, Any]:
    """The planner's answer that reads the prices before the order and the payment terms before the payable."""
    vendor = str(fixtures.VENDOR)
    return {
        "steps": [
            {"kind": "fetch_terms", "vendor_id": vendor, "needs": ["volume_tier", "price_above_contract"]},
            {"kind": "load_purchase_order", "po_number": "PO-500100"},
            {"kind": "load_receipts", "po_number": "PO-500100"},
            {"kind": "fetch_terms", "vendor_id": vendor, "needs": ["early_payment_discount"]},
            {"kind": "compute_payable", "invoice_id": str(loop_fixtures.CASE)},
        ]
    }


def discount_in_amendment_first(need: EvidenceNeed, section: Any) -> bool:
    """The first discount need is cited in the amendment, the later one in the payment clause."""
    if need.kind == NeedKind.DISCOUNT_TERMS:
        return bool(section.section_id == (AMENDED if need.need_id == "N1" else fixtures.PAYMENT))
    return cites_governing(need, section)


def payment_first_plan(request: Any) -> dict[str, Any]:
    """The payment terms before the order, the prices before the payable: an order of reads that is not sorted."""
    steps = split_plan(request)["steps"]
    steps[0]["needs"], steps[3]["needs"] = steps[3]["needs"], steps[0]["needs"]
    return {"steps": steps}


def fetch_first_plan(request: Any) -> dict[str, Any]:
    vendor = str(fixtures.VENDOR)
    return {
        "steps": [
            {"kind": "fetch_terms", "vendor_id": vendor, "needs": loop_fixtures.schema_needs(request)},
            {"kind": "load_purchase_order", "po_number": "PO-500100"},
            {"kind": "load_receipts", "po_number": "PO-500100"},
            {"kind": "compute_payable", "invoice_id": str(loop_fixtures.CASE)},
        ]
    }


def readings_first_plan(request: Any) -> dict[str, Any]:
    steps = split_plan(request)["steps"]
    return {"steps": [steps[0], steps[3], steps[1], steps[2], steps[4]]}


def lapsed() -> fixtures.FakeAgentSource:
    """The book after Amendment 1 stopped being in force on the invoice date."""
    documents = tuple(
        fixtures.document(d.label, effective_from=fixtures.AMENDMENT_FROM, effective_to=fixtures.AMENDMENT_FROM)
        if d.label == "Amendment 1"
        else d
        for d in fixtures.DOCUMENTS
    )
    return fixtures.FakeAgentSource(ledger_book=fixtures.book(documents=documents))


def reading(change: Callable[[dict[str, Any], str], None]) -> Callable[[Any], dict[str, Any]]:
    """The reader double's answer with a change that sees the request's text."""

    def answer(request: Any) -> dict[str, Any]:
        found = reads_what_it_is_given(request)
        change(found, request.user)
        return found

    return answer


def final_records(case: Case) -> list[dict[str, Any]]:
    return [
        json.loads(event.detail or "")
        for event in case.sink.events
        if isinstance(event, GuardrailEvent) and event.rule == RULE_UNCITED_FINAL
    ]


def proofs_of(case: Case) -> list[Any]:
    """Each fetch-terms step's receipt, as the trace stores it."""
    return [
        json.loads(json.dumps(case.services.retriever.wait_proof(case.state, step)))  # type: ignore[attr-defined]
        for step in case.fetch_steps()
    ]


def recheck_all(case: Case, proofs: list[Any]) -> list[bool]:
    """The recheck of every step before the payable, in plan order; whether each held."""
    case.services.dispatcher.begin_recheck(case.state)  # type: ignore[attr-defined]
    plan, fetches = case.state["plans"][-1], case.fetch_steps()
    held = []
    for step in plan.steps[:-1]:
        if step in fetches:
            proof = proofs[fetches.index(step)]
            outcome = case.services.retriever.recheck(case.state, step, 1, proof)  # type: ignore[attr-defined]
        else:
            outcome = case.services.dispatcher.recheck(case.state, step, 1)  # type: ignore[attr-defined]
        held.append(bool(outcome.held))
    return held


def stored_receipts(case: Case) -> Callable[..., Any]:
    """TEST DOUBLE of desk.store:CaseStore.wait_receipt over the case events that an earlier process wrote."""

    def wait_receipt(case_id: Any, run_id: Any, version: int, index: int) -> Any:
        for event in reversed(case.sink.events):
            if (
                isinstance(event, CaseEvent)
                and event.node == "check"
                and (event.plan_version, event.step_index) == (version, index)
                and event.data.get("schema") == RECEIPT
            ):
                return event.event_id, json.loads(json.dumps(event.data))
        return None

    return wait_receipt


def new_process(before: Case, **changes: Any) -> Case:
    """The case's checkpointed state in a process that holds no work, with the same doubles."""
    case = Case(**changes)
    case.state = before.state
    return case


def mismatch_at(plan: PlanVersion, step: PlanStep) -> MismatchRecord:
    return MismatchRecord(
        mismatch_id=fixtures.ident("mismatch"),
        plan_version=plan.version,
        step_index=step.index,
        predicate=Predicate.TERMS_CITED_AND_VERIFIED,
        expected=True,
        observed=False,
        source=MismatchSource.EVIDENCE_GAP,
        evidence_ids=(),
    )


class LoopInPlanTests(unittest.TestCase):
    """The loop runs once, after the plan's last reading of terms, on the terms of every reading.

    Targets: desk.agent.services:AgentContext.fetch_terms, desk.agent.services:AgentContext.last_terms_step
    """

    def test_the_case_is_decided_on_the_loops_citation(self) -> None:
        case = Case()
        result = case.run()
        self.assertEqual([c.section_id for c in result["proposal"].citations], [fixtures.PAYMENT])
        self.assertEqual(case.work.loop_record["covered"][0]["need"]["kind"], "discount_terms")

    def test_a_plan_with_two_readings_runs_the_loop_after_the_second(self) -> None:
        whole, split = Case(), Case(plan=split_plan)
        whole.run()
        result = split.run()
        self.assertEqual([step.index for step in split.fetch_steps()], [0, 3])
        self.assertEqual(split.reads(), 2)
        rows = split.work.retrieval.rows
        self.assertEqual({row.step_index for row in rows}, {3})
        self.assertEqual(len(rows), len(whole.work.retrieval.rows))
        self.assertEqual(result["proposal"], whole.state["proposal"])

    def test_a_later_reading_continues_the_same_loop_and_reads_the_amendment_again(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._workspace"""
        case = Case(allowed=cites_amendment_first, late=True)
        case.run()
        work = case.work
        self.assertIsNone(work.park, work.park_detail)
        self.assertEqual(set(work.loop_sections), {AMENDED})
        self.assertEqual(case.reads(), 2)
        loop_id, rounds = work.workspace.loop_id, work.workspace.rounds
        plan = case.state["plans"][-1]
        unit = make_step(4, FetchTerms(vendor_id=fixtures.VENDOR, needs=(ExceptionCode.UNIT_OF_MEASURE,)))
        case.state["plans"] = [*case.state["plans"], plan.model_copy(update={"steps": (*plan.steps, unit)})]
        outcome = case.services.retriever.retrieve(case.state, unit, 1)
        self.assertTrue(outcome.held)
        self.assertEqual((work.workspace.loop_id, work.workspace.rounds), (loop_id, rounds))
        self.assertEqual(case.reads(), 4)  # the step's own reading, then the plan's sections with the loop's
        self.assertIn(str(AMENDED), case.provider.received[-1].user)
        self.assertNotIn(str(AMENDED), case.provider.received[-2].user)
        self.assertTrue(work.unit_terms_read)

    def test_the_joint_reading_holds_every_steps_terms(self) -> None:
        """Targets: desk.agent.retrieval:merge_rounds, desk.retrieval.loop:IterativeRetrieval._read_with"""
        for plan in (split_plan, payment_first_plan):
            with self.subTest(plan=plan.__name__):
                case = Case(allowed=discount_in_amendment_first, plan=plan)
                result = case.run()
                self.assertEqual(result["proposal"].amount_cents, 117_600)
                self.assertEqual((sorted(case.work.terms.prices), case.reads()), (["1000001", "1000002"], 3))
                self.assertIsNotNone(case.work.terms.payment)
                joint = merge_rounds([*case.work.rounds.values()])
                self.assertEqual(set(joint.needs), {ReaderNeed.ITEM_PRICES, ReaderNeed.PAYMENT_TERMS})

    def test_merged_rounds_join_the_needs_of_a_section_both_hold(self) -> None:
        """Targets: desk.agent.retrieval:merge_rounds"""
        source = fixtures.FakeAgentSource()
        one, two = (
            one_shot(source, source.ledger_book, fixtures.VENDOR, fixtures.invoice(), needs)
            for needs in ((ReaderNeed.ITEM_PRICES,), (ReaderNeed.PAYMENT_TERMS,))
        )
        shared = replace(one.candidates[0], needs=(ReaderNeed.PAYMENT_TERMS,))
        joint = merge_rounds([one, replace(two, candidates=(shared, *two.candidates))])
        self.assertEqual(set(joint.candidates[0].needs), {ReaderNeed.ITEM_PRICES, ReaderNeed.PAYMENT_TERMS})
        self.assertEqual(len(joint.candidates), len({c.section.section_id for c in joint.candidates}))

    def test_a_price_unread_after_the_loop_blocks_the_payment_before_and_after_a_wait(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._settle, desk.retrieval.loop:IterativeRetrieval.restore"""

        def no_second_price(answer: dict[str, Any], text: str) -> None:
            answer["item_prices"] = answer["item_prices"][:1]

        case = Case(late=True)
        case.provider.answers = {**case.provider.answers, "retrieval": reading(no_second_price)}
        result = case.run()
        self.assertEqual(result["status"], CaseStatus.PARKED)
        gap = f"{UNREAD_PRICE} 1000002"
        self.assertEqual((case.work.park_detail, case.work.gaps), (GAP_BLOCKS_PAYMENT, [gap]))
        proofs = proofs_of(case)
        self.assertEqual(proofs[0]["loop"]["gaps"], [gap])
        after = new_process(case, late=True)
        self.assertEqual(recheck_all(after, proofs), [True, True, True])
        self.assertFalse(after.services.verifier.verify(after.state).passed)
        self.assertEqual(after.work.gaps, [gap])

    def test_a_gap_that_the_joint_reading_closes_is_closed_before_and_after_a_wait(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._read_with, desk.retrieval.loop:IterativeRetrieval.restore"""

        def payment_only_with_the_amendment(answer: dict[str, Any], text: str) -> None:
            if str(AMENDED) not in text:
                answer["payment_terms"] = []

        case = Case(allowed=discount_in_amendment_first)
        case.provider.answers = {**case.provider.answers, "retrieval": reading(payment_only_with_the_amendment)}
        case.run()
        self.assertIsNone(case.work.park, case.work.park_detail)
        self.assertEqual(case.work.gaps, [])
        after = new_process(case)
        self.assertEqual(recheck_all(after, proofs_of(case)), [True, True, True])
        self.assertEqual(after.work.gaps, [])
        self.assertTrue(after.services.verifier.verify(after.state).passed)

    def test_pack_sizes_come_only_from_a_reading_for_them(self) -> None:
        """Targets: desk.agent.services:AgentContext.read_round, desk.agent.services:AgentContext.restore_read"""

        def packs(answer: dict[str, Any], text: str) -> None:
            if str(fixtures.B_PRICES) in text:
                pack = {"item_number": "1000001", "section_id": str(fixtures.B_PRICES), "pack_unit": "PK"}
                answer["item_packs"] = [{**pack, "units_per_pack": 6, "base_unit": "EA"}]

        for amended in (False, True):
            with self.subTest(joint_reading=amended):
                case = Case(allowed=cites_amendment_first if amended else cites_governing, late=True)
                case.provider.answers = {**case.provider.answers, "retrieval": reading(packs)}
                case.run()
                self.assertIsNone(case.work.park, case.work.park_detail)
                self.assertEqual((case.work.terms.packs, bool(case.work.loop_sections)), ({}, amended))
                after = new_process(case, late=True)
                self.assertEqual(recheck_all(after, proofs_of(case)), [True, True, True])
                self.assertEqual(after.work.terms.packs, {})

    def test_a_decision_reached_after_the_loop_has_its_own_record_of_its_needs(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._adopt, desk.agent.services:AgentVerifier.verify"""
        source = fixtures.FakeAgentSource(
            ledger_book=fixtures.book(purchase_orders=(fixtures.order(status="closed"), fixtures.order("PO-500200")))
        )
        case = Case(plan=fetch_first_plan, source=source, late=True)
        case.provider.answers = {**case.provider.answers, "replan": lambda _: {"choice": "accept_observed"}}
        result = case.run()
        self.assertEqual(result["proposal"].decision, ProposedDecision.HOLD)
        records = final_records(case)
        self.assertEqual([(r["plan_version"], r["decision"]) for r in records], [(1, "pay_in_full"), (2, "hold")])
        self.assertEqual(records[-1]["loop_id"], records[0]["loop_id"])
        self.assertTrue(case.services.verifier.verify(case.state).passed)
        self.assertEqual(len(final_records(case)), 2)

    def test_a_step_that_ran_in_a_process_that_died_is_established_again_from_its_receipt(self) -> None:
        """The continuation guard restores the earlier reading, without a reader call, before the next step runs
        (ADR 0064).

        Targets: desk.planning.continuation:Continuation.guarded, desk.agent.services:AgentRetriever.recheck
        """

        class ProcessDiedError(BaseException):
            pass

        for loop in (True, False):
            with self.subTest(loop=loop):
                saver = InMemorySaver(serde=checkpoint_serializer())
                first = Case(plan=payment_first_plan, loop=loop)
                run = first.services.dispatcher.run

                def dies(state: Any, step: PlanStep, version: int, run: Any = run) -> Any:
                    if step.action.kind == "load_receipts":
                        raise ProcessDiedError
                    return run(state, step, version)

                first.services.dispatcher.run = dies  # type: ignore[method-assign,assignment]
                config = thread_config(str(loop_fixtures.CASE))
                with self.assertRaises(ProcessDiedError):
                    compile_case_graph(first.services, saver).invoke(first.state, config)
                self.assertEqual(first.reads(), 1)
                second = Case(plan=payment_first_plan, loop=loop)
                second.services.cases.wait_receipt = stored_receipts(first)  # type: ignore[attr-defined]
                result = compile_case_graph(second.services, saver).invoke(None, config)
                self.assertEqual(result["proposal"].amount_cents, 117_600)
                self.assertEqual([len(key) for key in second.work.reads], [1, 2])
                self.assertIsNotNone(second.work.order)
                whole = Case(plan=payment_first_plan, loop=loop)
                whole.run()
                self.assertEqual(second.reads(), whole.reads() - 1, "the first step's reading is not repeated")

    def test_a_process_that_holds_no_receipt_parks_the_case(self) -> None:
        """Targets: desk.planning.continuation:Continuation._establish"""

        class ProcessDiedError(BaseException):
            pass

        def dies(state: Any, step: PlanStep, version: int) -> Any:
            raise ProcessDiedError

        saver = InMemorySaver(serde=checkpoint_serializer())
        first = Case(plan=split_plan)
        first.services.dispatcher.run = dies  # type: ignore[method-assign,assignment]
        config = thread_config(str(loop_fixtures.CASE))
        with self.assertRaises(ProcessDiedError):
            compile_case_graph(first.services, saver).invoke(first.state, config)
        second = Case(plan=split_plan)
        result = compile_case_graph(second.services, saver).invoke(None, config)
        self.assertEqual(result["status"].value, "parked")
        self.assertEqual(result["park_reason"].value, "dependency_unavailable")
        self.assertNotIn("proposal", result)
        self.assertEqual(second.reads(), 0)

    def test_a_decision_without_every_steps_reading_does_not_pass(self) -> None:
        """Targets: desk.agent.services:AgentContext.unread_steps"""
        case = Case(plan=payment_first_plan)
        case.run()
        first, last = case.fetch_steps()
        case.work.reads.pop(tuple(first.action.needs))  # type: ignore[union-attr]
        result = case.services.verifier.verify(case.state)
        self.assertEqual([str(text) for text in result.failed_invariants], [TERMS_UNREAD])
        self.assertIsNone(case.work.park)
        mismatch = mismatch_at(case.state["plans"][-1], last)
        self.assertFalse(case.context.diagnose(case.state, mismatch).terms_lost)
        case.services.dispatcher.note_verification(case.state, mismatch)  # type: ignore[attr-defined]
        self.assertTrue(case.context.diagnose(case.state, mismatch).terms_lost)


class LoopDueTests(unittest.TestCase):
    """A need left uncited because the steps established something else since the loop ran is not a park: the revision
    may run the loop again. A need still uncited then parks the case.

    Targets: desk.agent.services:AgentContext.loop_due, desk.agent.services:AgentVerifier.verify
    """

    def stale(self) -> Case:
        case = Case()
        case.run()
        case.work.citations_for = lambda assessment: ((), {"N1": ""})
        case.work.assessment = case.work.proposal = None
        return case

    def test_evidence_for_another_assessment_is_offered_again_without_a_second_reading(self) -> None:
        case = self.stale()
        case.work.loop_basis = ("another assessment",)
        result = case.services.verifier.verify(case.state)
        self.assertIn(NEED_UNCITED, [str(text) for text in result.failed_invariants])
        self.assertIsNone(case.work.park)
        plan, step = case.state["plans"][-1], case.fetch_steps()[-1]
        mismatch = mismatch_at(plan, step)
        case.services.dispatcher.note_verification(case.state, mismatch)  # type: ignore[attr-defined]
        diagnosis = case.context.diagnose(case.state, mismatch)
        self.assertTrue(diagnosis.retrieval_due)
        self.assertIn("retrieval_has_not_run_for_the_established_facts", diagnosis.fields())
        offered = alternatives(mismatch, plan, diagnosis)
        self.assertEqual(offered[0].kind, AlternativeKind.RECHECK)
        vendor = LedgerRef(
            kind=LedgerKind.VENDOR, code=case.state["facts"].vendor_code, ledger_id=case.state["vendor_id"]
        )
        revised = build_revision(plan, mismatch, offered[0], vendor=vendor, has_goods=True)
        self.assertEqual((revised.frozen_through, revised.steps[step.index].action), (step.index, step.action))
        case.state["plans"] = [*case.state["plans"], revised]
        reads = case.reads()
        self.assertTrue(case.services.retriever.retrieve(case.state, step, revised.version).held)
        self.assertEqual(case.reads(), reads)
        self.assertTrue(case.services.verifier.verify(case.state).passed)

    def test_a_need_uncited_for_the_current_assessment_parks(self) -> None:
        case = self.stale()
        self.assertFalse(case.context.loop_due(case.state))
        self.assertFalse(case.services.verifier.verify(case.state).passed)
        self.assertEqual(case.work.park, ParkReason.EVIDENCE_GAP)

    def test_the_reviser_reads_nothing_new_when_no_retrieval_is_due(self) -> None:
        """Targets: desk.agent.services:AgentContext.diagnose"""
        field = "retrieval_has_not_run_for_the_established_facts"
        case = Case()
        case.run()
        mismatch = mismatch_at(case.state["plans"][-1], case.fetch_steps()[-1])
        case.work.loop_basis = ("another assessment",)  # due, but not a mismatch of the verify node
        self.assertNotIn(field, case.context.diagnose(case.state, mismatch).fields())
        case = Case()
        case.run()
        case.work.verify_mismatches.add(mismatch.mismatch_id)  # of the verify node, but nothing is due
        self.assertNotIn(field, case.context.diagnose(case.state, mismatch).fields())

    def test_a_loop_run_again_reads_no_section_again(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._retrieve"""
        case = Case(allowed=cites_amendment_first, late=True)
        case.run()
        case.work.loop_basis = ("another assessment",)
        case.work.gaps = ["a gap of the first reading", f"{UNREAD_PRICE} 1000001"]
        answers = len(case.chooser.answers)
        reads = case.reads()
        self.assertTrue(case.services.retriever.retrieve(case.state, case.fetch_steps()[-1], 1).held)
        self.assertEqual((case.reads(), case.work.gaps), (reads, ["a gap of the first reading"]))
        self.assertEqual(len(case.chooser.answers), answers)  # every need still has its citation

    def unconfirmed(self) -> Case:
        """The loop ran for the discount; the order steps then end without a confirmed order."""
        case = Case()
        case.run()
        case.work.order, case.work.order_step_ran, case.work.order_reference_failed = None, True, True
        case.work.assessment = case.work.proposal = None
        return case

    def test_what_the_steps_establish_later_makes_the_loop_due(self) -> None:
        """Targets: desk.agent.services:AgentContext.loop_basis, desk.agent.services:AgentContext.provisional"""
        case = self.unconfirmed()
        self.assertEqual(case.context.provisional(case.state).code, ExceptionCode.PO_REFERENCE)
        self.assertTrue(case.context.loop_due(case.state))

    def test_a_continued_loop_opens_its_needs_under_new_ids_and_rows_of_the_new_plan(self) -> None:
        """Targets: desk.retrieval.subgraph:Workspace.next_need_ids"""
        case = self.unconfirmed()
        plan = case.state["plans"][-1]
        unit = make_step(4, FetchTerms(vendor_id=fixtures.VENDOR, needs=(ExceptionCode.UNIT_OF_MEASURE,)))
        revised = plan.model_copy(update={"version": 2, "steps": (*plan.steps, unit)})
        case.state["plans"] = [*case.state["plans"], revised]
        self.assertTrue(case.services.retriever.retrieve(case.state, unit, 2).held)
        workspace = case.work.workspace
        kinds = [(need.need_id, need.kind) for need in workspace.inputs.needs]
        self.assertEqual(kinds, [("N1", NeedKind.DISCOUNT_TERMS), ("N2", NeedKind.PO_POLICY)])
        self.assertEqual(workspace.covered["N2"].check.citation.section_id, GOVERNING[NeedKind.PO_POLICY])
        self.assertEqual({(row.plan_version, row.step_index) for row in workspace.rows}, {(1, 2), (2, 4)})

    def test_needs_left_uncited_are_dropped_when_the_loop_goes_on(self) -> None:
        """Targets: desk.retrieval.subgraph:Workspace.retire_gaps"""
        case = self.unconfirmed()
        workspace = case.work.workspace
        stale = replace(workspace.inputs.needs[0], need_id="N9", kind=NeedKind.TAX_TERMS)
        workspace.extend_needs(workspace.next_need_ids([stale]))
        self.assertTrue(case.services.retriever.retrieve(case.state, case.fetch_steps()[-1], 1).held)
        kinds = [(need.need_id, need.kind) for need in workspace.inputs.needs]
        self.assertEqual(kinds, [("N1", NeedKind.DISCOUNT_TERMS), ("N3", NeedKind.PO_POLICY)])

    def test_a_loop_whose_rounds_are_used_asks_nothing_more(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._retrieve"""
        case = self.unconfirmed()
        assert case.retrieval is not None
        case.retrieval.round_budget = case.work.workspace.rounds
        answers = len(case.chooser.answers)
        case.services.retriever.retrieve(case.state, case.fetch_steps()[-1], 1)
        self.assertEqual(len(case.chooser.answers), answers)
        self.assertFalse(case.context.loop_due(case.state))

    def test_the_step_parks_when_what_the_loop_rests_on_cannot_be_read(self) -> None:
        """Targets: desk.agent.services:AgentContext.fetch_terms, desk.retrieval.loop:IterativeRetrieval._retrieve"""
        case = self.unconfirmed()
        case.work.book = None
        case.source.failing.add("book")
        self.assertFalse(case.services.retriever.retrieve(case.state, case.fetch_steps()[-1], 1).held)
        self.assertEqual(case.work.park, ParkReason.DEPENDENCY_UNAVAILABLE)
        case = Case(allowed=cites_amendment_first, late=True)
        case.run()
        plan = case.state["plans"][-1]
        unit = make_step(4, FetchTerms(vendor_id=fixtures.VENDOR, needs=(ExceptionCode.UNIT_OF_MEASURE,)))
        case.state["plans"] = [*case.state["plans"], plan.model_copy(update={"steps": (*plan.steps, unit)})]
        answers = len(case.chooser.answers)
        read = case.provider.answers["retrieval"]

        def fails_with_the_amendment(request: Any) -> Any:
            return {"item_prices": "no list"} if str(AMENDED) in request.user else read(request)

        case.provider.answers = {**case.provider.answers, "retrieval": fails_with_the_amendment}
        self.assertFalse(case.services.retriever.retrieve(case.state, unit, 1).held)
        self.assertEqual((case.work.park, len(case.chooser.answers)), (ParkReason.EVIDENCE_GAP, answers))

    def test_a_term_that_an_earlier_step_left_unstated_is_opened_by_the_loop(self) -> None:
        """Targets: desk.retrieval.loop:_unstated"""

        def payment_only_with_the_amendment(answer: dict[str, Any], text: str) -> None:
            if str(AMENDED) not in text:
                answer["payment_terms"] = []

        case = Case(allowed=discount_in_amendment_first, plan=payment_first_plan)
        case.provider.answers = {**case.provider.answers, "retrieval": reading(payment_only_with_the_amendment)}
        result = case.run()
        self.assertIsNone(case.work.park, case.work.park_detail)
        self.assertEqual(result["proposal"].amount_cents, 117_600)

    def test_a_second_section_that_the_loop_finds_joins_the_first(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval._read_again"""
        case = Case(allowed=cites_amendment_first, late=True)
        parties = fixtures.section_id("Amendment 1", "1")
        case.run()
        case.work.loop_sections = {parties: {ReaderNeed.PAYMENT_TERMS}}
        assert case.retrieval is not None
        case.retrieval._read_again(case.context, case.state, case.work.workspace, 2)
        self.assertEqual(set(case.work.loop_sections), {AMENDED, fixtures.B_PRICES, parties})

    def test_the_gaps_of_every_step_add_up_and_a_later_statement_wins(self) -> None:
        """Targets: desk.agent.services:AgentContext.read_round, desk.agent.services:merge_terms"""

        def nothing_paid(answer: dict[str, Any], text: str) -> None:
            answer["payment_terms"] = []
            if str(fixtures.PAYMENT) not in text:
                answer["item_prices"][0]["section_id"] = str(fixtures.TAXES)  # dropped by validation

        case = Case(plan=split_plan, loop=False)
        case.provider.answers = {**case.provider.answers, "retrieval": reading(nothing_paid)}
        case.run()
        gaps = ["1 statement(s) dropped by validation", "no governing statement for payment_terms"]
        self.assertEqual(case.work.gaps, gaps)
        after = new_process(case, loop=False)
        self.assertEqual(recheck_all(after, proofs_of(case)), [True, True, True, True])
        self.assertEqual(after.work.gaps, gaps)
        old, new = fixtures.prices(), fixtures.prices()
        new["1000001"] = new["1000001"].model_copy(update={"unit_price_cents": 1})
        merged = merge_terms(GoverningTerms(prices=old), GoverningTerms(prices=new))
        self.assertEqual(merged.prices["1000001"].unit_price_cents, 1)

    def test_a_gap_the_loop_did_not_search_for_is_searched_before_the_case_parks(self) -> None:
        """The printed order is closed: at a fetch-terms step before the order step, code compares no order and opens
        no price need. The revision loads another order, and verify sends the case back to the loop, once.

        Targets: desk.agent.services:AgentVerifier.verify"""

        def prices_only_with_the_amendment(answer: dict[str, Any], text: str) -> None:
            if str(AMENDED) not in text:
                answer["item_prices"] = []

        def allowed(need: EvidenceNeed, section: Any) -> bool:
            if need.kind == NeedKind.UNIT_PRICE:
                return bool(section.section_id == AMENDED)
            return cites_governing(need, section)

        def lines(name: str, price: int) -> tuple[OrderLine, ...]:
            first = OrderLine(fixtures.ident(f"{name}-a"), 1, fixtures.ITEM_A, 100, "EA", price, True)
            return (first, OrderLine(fixtures.ident(f"{name}-b"), 2, fixtures.ITEM_B, 50, "EA", 2_000, True))

        orders = [fixtures.order(status="closed")]
        orders += [fixtures.order(number, lines(number, price)) for number, price in (("PO-2", 1_000), ("PO-3", 800))]
        receipts = tuple(
            fixtures.receipt(fixtures.ident(line), quantity, "DN-1", datetime.date(2026, 3, 10))
            for line, quantity in (("PO-2-a", 100), ("PO-2-b", 50), ("PO-3-a", 60), ("PO-3-b", 50))
        )
        source = fixtures.FakeAgentSource(ledger_book=fixtures.book(purchase_orders=tuple(orders), receipts=receipts))
        case = Case(allowed=allowed, plan=fetch_first_plan, source=source, late=True)
        choices = iter(("another_order_1", "recheck"))
        answers = {"retrieval": reading(prices_only_with_the_amendment), "replan": lambda _: {"choice": next(choices)}}
        case.provider.answers = {**case.provider.answers, **answers}
        result = case.run()
        self.assertIsNone(case.work.park, case.work.park_detail)
        self.assertEqual(result["proposal"].amount_cents, 120_000)
        self.assertEqual((case.work.gaps, sorted(case.work.terms.prices)), ([], ["1000001", "1000002"]))


class RecheckTests(unittest.TestCase):
    """After a wait the loop's evidence comes back from its receipt, checked against current rows, with no model
    call; a changed source makes the step fail its postcondition and run again.

    Checks: T-PLAN-11
    Targets: desk.retrieval.loop:IterativeRetrieval.restore, desk.agent.services:AgentRetriever.recheck
    """

    def finished(self, *, amended: bool = False) -> tuple[Case, dict[str, Any]]:
        case = Case(allowed=cites_amendment_first, late=True) if amended else Case()
        case.run()
        proof = case.services.retriever.wait_proof(case.state, case.fetch_steps()[-1])  # type: ignore[attr-defined]
        return case, json.loads(json.dumps(proof))

    def resumed(self, before: Case, **changes: Any) -> Case:
        """The same case in a new process: no work in memory, and models that fail when called."""
        case = Case(allowed=lambda need, section: self.fail("the chooser was called"), **changes)
        case.provider.answers = {}
        case.state = before.state
        self.prefix(case)
        return case

    @staticmethod
    def prefix(case: Case) -> None:
        case.services.dispatcher.begin_recheck(case.state)  # type: ignore[attr-defined]
        for step in case.state["plans"][-1].steps[:2]:
            assert case.services.dispatcher.recheck(case.state, step, 1).held  # type: ignore[attr-defined]

    def recheck(self, case: Case, proof: Any) -> Any:
        return case.services.retriever.recheck(case.state, case.fetch_steps()[-1], 1, proof)  # type: ignore[attr-defined]

    def test_the_decision_after_a_wait_cites_what_the_loop_cited(self) -> None:
        for amended in (False, True):
            with self.subTest(amended=amended):
                before, proof = self.finished(amended=amended)
                self.assertEqual(proof["loop"]["reading"] is not None, amended)
                after = self.resumed(before)
                self.assertTrue(self.recheck(after, proof).held)
                self.assertEqual(after.context.proposal(after.state), before.context.proposal(before.state))
                self.assertFalse(after.context.loop_due(after.state))
                self.assertTrue(after.services.verifier.verify(after.state).passed)
                self.assertEqual(after.provider.received, [])
                # A later wait reads the same receipt back.
                again = after.services.retriever.wait_proof(after.state, after.fetch_steps()[-1])  # type: ignore[attr-defined]
                self.assertEqual(json.loads(json.dumps(again)), proof)

    def test_a_source_that_changed_fails_the_step_and_is_read_again(self) -> None:
        documents = {
            "the cited section's document": (False, fixtures.ident("Master Agreement")),
            "a section only the loop's reading had": (True, fixtures.ident("Amendment 1")),
        }
        for name, (amended, document) in documents.items():
            with self.subTest(name):
                before, proof = self.finished(amended=amended)
                source = fixtures.FakeAgentSource(altered_text={document})
                after = self.resumed(before, source=source)
                self.assertFalse(self.recheck(after, proof).held)
                needs = before.fetch_steps()[-1].action.needs  # type: ignore[union-attr]
                self.assertNotIn(tuple(needs), after.work.reads)

    def test_a_successor_in_the_registry_is_a_changed_source(self) -> None:
        before, proof = self.finished(amended=True)
        documents = tuple(
            fixtures.document(d.label, effective_from=fixtures.AMENDMENT_FROM, effective_to=fixtures.AMENDMENT_FROM)
            if d.label == "Amendment 1"
            else d
            for d in fixtures.DOCUMENTS
        )
        after = self.resumed(before, source=fixtures.FakeAgentSource(ledger_book=fixtures.book(documents=documents)))
        self.assertFalse(self.recheck(after, proof).held)

    def test_a_split_plan_comes_back_whole_on_an_unchanged_world(self) -> None:
        for allowed in (discount_in_amendment_first, cites_governing):
            for plan in (split_plan, payment_first_plan):
                with self.subTest(plan=plan.__name__, allowed=allowed.__name__):
                    before = Case(allowed=allowed, plan=plan)
                    before.run()
                    after = new_process(before)
                    self.assertEqual(recheck_all(after, proofs_of(before)), [True] * 4)
                    for name in ("terms", "reads", "unit_terms_read", "gaps", "loop_sections", "loop_record"):
                        self.assertEqual(getattr(after.work, name), getattr(before.work, name), name)
                    self.assertEqual(after.work.loop_reads is not None, True)
                    self.assertEqual(after.context.proposal(after.state), before.context.proposal(before.state))

    def test_a_step_added_after_a_wait_reads_the_loops_text_again(self) -> None:
        before, proof = self.finished(amended=True)
        after = new_process(before, allowed=cites_amendment_first, late=True)
        self.assertEqual(recheck_all(after, [proof]), [True, True, True])
        plan = after.state["plans"][-1]
        unit = make_step(4, FetchTerms(vendor_id=fixtures.VENDOR, needs=(ExceptionCode.UNIT_OF_MEASURE,)))
        after.state["plans"] = [*after.state["plans"], plan.model_copy(update={"steps": (*plan.steps, unit)})]
        self.assertTrue(after.services.retriever.retrieve(after.state, unit, 1).held)
        self.assertIn(str(AMENDED), after.provider.received[-1].user)

    def test_terms_of_earlier_steps_stand_when_the_loops_reading_changed(self) -> None:
        """The loop's amendment lapses during the wait. The step that ran the loop is read again, in the same process
        or a new one, and the payment terms that an earlier step read still decide the payable."""
        for plan in (split_plan, payment_first_plan):
            for same_process in (True, False):
                with self.subTest(plan=plan.__name__, same_process=same_process):
                    before = Case(allowed=discount_in_amendment_first, plan=plan)
                    before.run()
                    proofs = proofs_of(before)
                    # The receipt names the changed registry, so that the loop's own reading is what differs.
                    proofs[1]["loop"]["governing"] = _governing_digest(
                        new_process(before, source=lapsed()).context, before.state
                    )
                    after = before if same_process else new_process(before, source=lapsed())
                    after.source.ledger_book = lapsed().ledger_book
                    after.chooser.allowed = cites_governing
                    self.assertEqual(recheck_all(after, proofs), [True, True, True, False])
                    first, last = after.fetch_steps()
                    self.assertEqual(list(after.work.reads), [tuple(first.action.needs)])  # type: ignore[union-attr]
                    self.assertIsNotNone(after.work.terms)
                    answers = len(after.chooser.answers)
                    self.assertTrue(after.services.retriever.retrieve(after.state, last, 1).held)
                    self.assertGreater(len(after.chooser.answers), answers)
                    self.assertEqual(after.work.loop_sections, {})
                    self.assertTrue(after.services.verifier.verify(after.state).passed)
                    proposal = after.context.proposal(after.state)
                    assert proposal is not None
                    self.assertEqual(proposal.amount_cents, 117_600)

    def test_a_gap_of_an_earlier_step_stands_when_the_loops_reading_changed(self) -> None:
        before = Case(allowed=discount_in_amendment_first, plan=payment_first_plan)
        before.run()
        proofs = proofs_of(before)
        proofs[0]["dropped"] = 1
        proofs[1]["loop"]["governing"] = _governing_digest(new_process(before, source=lapsed()).context, before.state)
        after = new_process(before, source=lapsed())
        self.assertEqual(recheck_all(after, proofs), [True, True, True, False])
        self.assertEqual(after.work.gaps, ["1 statement(s) dropped by validation"])

    def test_a_gap_of_a_reading_that_is_read_again_goes_with_it(self) -> None:
        """Targets: desk.agent.services:AgentRetriever.recheck"""
        before = Case(late=True)
        before.run()
        proofs = proofs_of(before)
        proofs[0]["dropped"] = 1
        self.assertTrue(recheck_all(held := new_process(before), proofs)[-1])
        self.assertEqual(held.work.gaps, ["1 statement(s) dropped by validation"])
        after = new_process(before, source=lapsed())
        self.assertEqual(recheck_all(after, proofs), [True, True, False])
        self.assertEqual((after.work.gaps, after.work.terms), ([], None))

    def test_a_document_that_comes_into_force_during_the_wait_is_a_changed_source(self) -> None:
        """A document that no heading names and nothing supersedes: only the loop could have found it."""
        before = Case(source=lapsed())
        before.run()
        self.assertTrue(recheck_all(new_process(before, source=lapsed()), proofs_of(before))[-1])
        self.assertFalse(recheck_all(new_process(before), proofs_of(before))[-1])

    def test_a_screens_own_text_that_changed_is_a_changed_source(self) -> None:
        """Targets: desk.agent.services:AgentContext.restore_read"""
        before, proof = self.finished()
        bare = {k: v for k, v in proof.items() if k != "loop"}
        documents = tuple(
            fixtures.document("Proposal 1", effective_from=datetime.date(2026, 3, 20)) if d.label == "Proposal 1" else d
            for d in fixtures.DOCUMENTS
        )
        source = fixtures.FakeAgentSource(ledger_book=fixtures.book(documents=documents))
        self.assertEqual(recheck_all(new_process(before), [bare]), [True, True, True])
        self.assertEqual(recheck_all(new_process(before, source=source), [bare]), [True, True, False])
        altered = fixtures.FakeAgentSource(altered_text={fixtures.ident("Schedule B rev 1")})
        self.assertFalse(recheck_all(new_process(before, source=altered), [bare])[-1])

    def test_an_uncited_section_of_the_loops_reading_that_lapsed_is_a_changed_source(self) -> None:
        """Targets: desk.retrieval.loop:_with_sections"""
        before, proof = self.finished(amended=True)
        loop = proof["loop"]
        loop["covered"] = [entry for entry in loop["covered"] if entry["citation"]["section_id"] != str(AMENDED)]
        after = new_process(before, late=True)
        loop["governing"] = _governing_digest(new_process(before, source=lapsed()).context, before.state)
        self.assertEqual(recheck_all(new_process(before, source=lapsed(), late=True), [proof]), [True, True, False])
        loop["governing"] = _governing_digest(after.context, before.state)
        self.assertEqual(recheck_all(after, [proof]), [True, True, True])

    def test_only_documents_in_force_by_the_registry_join_the_loops_reading(self) -> None:
        """Targets: desk.retrieval.loop:_with_sections"""
        proposal = fixtures.section_id("Proposal 1", "1")
        wanted = {AMENDED: {ReaderNeed.ITEM_PRICES}, proposal: {ReaderNeed.ITEM_PRICES}}
        for source, expected in ((fixtures.FakeAgentSource(), [AMENDED]), (lapsed(), [])):
            case = Case(source=source)
            found = _with_sections(case.context, case.state, [], wanted)
            self.assertEqual([candidate.section.section_id for candidate in found.candidates], expected)
        case = Case()
        book = case.source.ledger_book
        given = one_shot(case.source, book, fixtures.VENDOR, fixtures.invoice(), (ReaderNeed.ITEM_PRICES,))
        both = {fixtures.B_PRICES: {ReaderNeed.PAYMENT_TERMS}}
        found = _with_sections(case.context, case.state, [given], both)
        self.assertEqual(len(found.candidates), len(given.candidates))
        needs = next(c.needs for c in found.candidates if c.section.section_id == fixtures.B_PRICES)
        self.assertEqual(set(needs), {ReaderNeed.ITEM_PRICES, ReaderNeed.PAYMENT_TERMS})

    def test_a_world_that_changed_makes_the_restored_evidence_due(self) -> None:
        """A receipt is reversed during the wait: the restored citations were gathered for another assessment.

        Targets: desk.agent.services:AgentContext.loop_due"""
        before, proof = self.finished()
        receipts = (
            fixtures.receipt(fixtures.LINE_A, 60, "DN-1", datetime.date(2026, 3, 10)),
            fixtures.RECEIPTS[1],
        )
        after = new_process(before, source=fixtures.FakeAgentSource(ledger_book=fixtures.book(receipts=receipts)))
        self.assertEqual(recheck_all(after, [proof]), [True, False, True])
        self.assertTrue(after.context.loop_due(after.state))
        self.assertFalse(after.services.verifier.verify(after.state).passed)
        self.assertIsNone(after.work.park)
        self.assertTrue(after.services.retriever.retrieve(after.state, after.fetch_steps()[-1], 2).held)
        self.assertTrue(after.services.verifier.verify(after.state).passed)

    def test_nothing_of_the_loop_survives_into_a_recheck_but_what_the_receipt_restores(self) -> None:
        """Targets: desk.agent.dispatcher:AgentDispatcher.begin_recheck"""
        before, _ = self.finished(amended=True)
        before.services.dispatcher.begin_recheck(before.state)  # type: ignore[attr-defined]
        fresh = CaseWork(case_id=before.work.case_id)
        for name in (
            *("reads", "rounds", "loop_sections", "workspace", "loop_reading", "loop_record", "loop_reads"),
            *("loop_basis", "citations_for", "retrieval", "final_record", "note_final"),
        ):
            self.assertEqual(getattr(before.work, name), getattr(fresh, name), name)

    def test_an_unusable_receipt_is_no_observation(self) -> None:
        before, proof = self.finished(amended=True)
        loop = proof["loop"]
        broken: list[Any] = [{}, None, {**loop, "reading": None}, {**loop, "reads": [["no_such_code"]]}]
        broken += [{**loop, "basis": []}, {**loop, "rounds": "1"}, {**loop, "loop_id": None}, {**loop, "governing": 1}]
        broken.append({**loop, "covered": [{**loop["covered"][0], "output_index": "1"}]})
        broken.append({**loop, "sections": [["not an id", []]]})
        altered = copy.deepcopy(loop)
        altered["reading"]["accepted"]["item_prices"][0]["section_id"] = str(fixtures.TAXES)
        broken.append(altered)
        for record in broken:
            with self.subTest(record=str(record)[:60]), self.assertRaises(RecheckUnavailableError):
                self.recheck(self.resumed(before), {**proof, "loop": record})
        with self.assertRaises(RecheckUnavailableError):
            self.recheck(self.resumed(before, loop=False), proof)

    def test_an_altered_citation_in_the_receipt_is_refused_by_the_verifier(self) -> None:
        before, proof = self.finished()
        citation = proof["loop"]["covered"][0]["citation"]
        citation["quoted_span"] = "Payment is due in 31 days."
        after = self.resumed(before)
        self.assertFalse(self.recheck(after, proof).held)
        self.assertIsNone(after.work.citations_for)

    def test_terms_without_the_loops_receipt_are_due_for_the_loop(self) -> None:
        before, proof = self.finished()
        after = self.resumed(before)
        self.assertTrue(self.recheck(after, {k: v for k, v in proof.items() if k != "loop"}).held)
        self.assertTrue(after.context.loop_due(after.state))
        self.assertFalse(after.services.verifier.verify(after.state).passed)
        self.assertIsNone(after.work.park)


class Vendor:
    """TEST DOUBLE of the vendor wait: it answers every contact, after something happened in the ledger."""

    def __init__(self, during: Callable[[], None]) -> None:
        self.during, self.contacts = during, 0

    def contact_and_wait(self, state: Any, step: PlanStep, plan_version: int) -> StepOutcome:
        self.contacts += 1
        self.during()
        observed = tuple((condition.predicate, True) for condition in step.expects)
        return StepOutcome(plan_version=plan_version, step_index=step.index, held=True, observed=observed)


class RevisionAroundWaitTests(unittest.TestCase):
    """Whole cases through the compiled graph: a receipt shortfall, a vendor dispute with its wait, and the revisions
    that follow. Reviser and vendor are doubles.

    Checks: T-PLAN-11, T-PLAN-14
    Targets: desk.planning.revision:alternatives, desk.planning.revision:build_revision
    """

    SHORT = (fixtures.receipt(fixtures.LINE_A, 60, "DN-1", datetime.date(2026, 3, 10)), fixtures.RECEIPTS[1])

    def run_case(
        self,
        choices: tuple[str, ...],
        during: Callable[[Case], None],
        *,
        plan: Callable[[Any], Any] = fetch_first_plan,
        late: bool = False,
        reader: Callable[[dict[str, Any], str], None] = lambda answer, text: None,
        orders: tuple[Any, ...] | None = None,
    ) -> tuple[Case, dict[str, Any], Vendor]:
        book = fixtures.book(receipts=self.SHORT, **({"purchase_orders": orders} if orders else {}))
        case = Case(plan=plan, source=fixtures.FakeAgentSource(ledger_book=book), late=late)
        noted = [
            line.model_copy(update={"delivery_note_numbers": (LedgerCode("DN-1"),)}) for line in fixtures.BASE_LINES
        ]
        case.state["facts"] = fixtures.invoice(noted)
        wanted = iter(choices)

        def choose(request: Any) -> dict[str, Any]:
            choice = next(wanted)
            self.assertIn(choice, request.output_schema["properties"]["choice"]["enum"])
            return {"choice": choice}

        case.provider.answers = {**case.provider.answers, "replan": choose, "retrieval": reading(reader)}
        vendor = Vendor(lambda: during(case))
        case.services.vendors = vendor
        return case, case.run(), vendor

    @staticmethod
    def deliver(case: Case) -> None:
        case.source.ledger_book = replace(case.source.ledger_book, receipts=fixtures.RECEIPTS)

    @staticmethod
    def lapse(case: Case) -> None:
        case.source.ledger_book = replace(case.source.ledger_book, documents=lapsed().ledger_book.documents)

    def test_a_dispute_that_succeeds_asks_the_vendor_once_while_evidence_is_gathered_again(self) -> None:
        dispute = "vendor_dispute_shipment_quantity"
        case, result, vendor = self.run_case((dispute, "recheck"), self.deliver, late=True)
        self.assertEqual((result["proposal"].amount_cents, vendor.contacts), (120_000, 1))
        last = [step.action.kind for step in result["plans"][-1].steps]
        self.assertEqual(last, ["fetch_terms", "load_purchase_order", "load_receipts", "compute_payable"])
        self.assertEqual(case.reads(), 1)

    def test_a_changed_source_asks_the_vendor_again(self) -> None:
        def both(case: Case) -> None:
            self.deliver(case)
            self.lapse(case)

        dispute = "vendor_dispute_shipment_quantity"
        _, result, vendor = self.run_case((dispute, "recheck"), both)
        self.assertEqual((result["proposal"].amount_cents, vendor.contacts), (117_600, 2))

    def test_amended_terms_give_up_no_reading_of_the_plan(self) -> None:
        """Whether the evidence is due or a source changed, the discount that the plan's reading states is applied."""

        def both(case: Case) -> None:
            self.deliver(case)
            self.lapse(case)

        for during in (self.deliver, both):
            for plan in (fetch_first_plan, readings_first_plan):
                with self.subTest(during=during.__name__, plan=plan.__name__):
                    choices = ("vendor_dispute_shipment_quantity", "amended_terms", "recheck")
                    case, result, _ = self.run_case(choices, during, plan=plan)
                    self.assertIsNone(case.work.park, case.work.park_detail)
                    self.assertEqual(result["proposal"].amount_cents, 117_600)
                    read = {
                        code
                        for step in result["plans"][-1].steps
                        if isinstance(step.action, FetchTerms)
                        for code in step.action.needs
                    }
                    self.assertIn(ExceptionCode.EARLY_PAYMENT_DISCOUNT, read)
                    self.assertIn(ExceptionCode.SUPERSEDING_AMENDMENT, read)

    def test_a_price_gap_that_a_later_reading_closed_stays_closed_after_a_wait(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval.restore"""
        seen: list[str] = []

        def second_reading_only(answer: dict[str, Any], text: str) -> None:
            seen.append(text)
            if len(seen) == 1:
                answer["item_prices"] = []

        billed_above = (
            OrderLine(fixtures.LINE_A, 1, fixtures.ITEM_A, 100, "EA", 900, True),
            OrderLine(fixtures.LINE_B, 2, fixtures.ITEM_B, 50, "EA", 2_000, True),
        )
        case, result, _ = self.run_case(
            ("amended_terms", "vendor_dispute_shipment_quantity", "accept_observed"),
            lambda case: None,
            late=True,
            reader=second_reading_only,
            orders=(fixtures.order(lines=billed_above),),
        )
        self.assertIsNone(case.work.park, case.work.park_detail)
        self.assertEqual((case.work.gaps, result["proposal"].amount_cents), ([], 80_000))


class NeedRecordTests(unittest.TestCase):
    """Targets: desk.retrieval.needs:need_of, desk.retrieval.needs:EvidenceNeed.record"""

    def test_a_need_comes_back_from_its_record(self) -> None:
        facts = loop_fixtures.FREIGHT_INVOICE
        for code, line in ((None, None), (ExceptionCode.VOLUME_TIER, 1), (ExceptionCode.PARTIAL_RECEIPT, 1)):
            for need in evidence_needs(code, facts, line):
                self.assertEqual(need_of(json.loads(json.dumps(need.record()))), need)
        with self.assertRaises((KeyError, ValueError, TypeError)):
            need_of({**need.record(), "kind": "another"})

    def test_a_plan_without_steps_or_index_counts_as_the_last_reading(self) -> None:
        """Targets: desk.agent.services:AgentContext.last_terms_step"""
        order = LoadPurchaseOrder(po_number=LedgerCode("PO-500100"))
        steps = (
            make_step(0, FetchTerms(vendor_id=fixtures.VENDOR)),
            make_step(1, order),
            make_step(2, FetchTerms(vendor_id=fixtures.VENDOR)),
            make_step(3, ComputePayable(invoice_id=loop_fixtures.CASE)),
        )
        state: Any = {"plans": [PlanVersion(version=1, steps=steps)]}
        self.assertEqual([AgentContext.last_terms_step(state, i) for i in (0, 2, None)], [False, True, True])
        self.assertTrue(AgentContext.last_terms_step({}, 0))


if __name__ == "__main__":
    unittest.main()
