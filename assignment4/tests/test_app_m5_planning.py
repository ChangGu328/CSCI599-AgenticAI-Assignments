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
from typing import Any

import app_path  # noqa: F401

import test_desk_agent as fixtures
import test_desk_agent_loop as loop_fixtures
from langgraph.checkpoint.memory import InMemorySaver

from app_doubles import MemorySink, writer
from desk.agent import agent_services
from desk.agent.services import NEED_UNCITED, AgentContext
from desk.checkpoint import checkpoint_serializer
from desk.graph import compile_case_graph, thread_config
from desk.planning.revision import AlternativeKind, alternatives, build_revision
from desk.planning.vocabulary import make_step
from desk.planning.wait import RecheckUnavailableError
from desk.ports import CaseServices
from desk.retrieval.chooser import RuleChooser
from desk.retrieval.loop import IterativeRetrieval, memory_iterative_retrieval
from desk.retrieval.needs import EvidenceNeed, NeedKind, evidence_needs, need_of
from desk.retrieval.search import SearchOutcome
from desk.state import (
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
)

AMENDED = fixtures.section_id("Amendment 1", "2")
LATE_RUN = datetime.date(2026, 5, 29)
GOVERNING = {
    NeedKind.DISCOUNT_TERMS: fixtures.PAYMENT,
    NeedKind.UNIT_PRICE: fixtures.B_PRICES,
    NeedKind.RECEIPT_POLICY: fixtures.section_id("Payables Policy", "7"),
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
        result: dict[str, Any] = graph.invoke(self.state, thread_config(str(loop_fixtures.CASE)))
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
        case = Case()
        case.run()
        plan = case.state["plans"][-1]
        diagnosis = case.context.diagnose(case.state, mismatch_at(plan, case.fetch_steps()[-1]))
        self.assertNotIn("retrieval_has_not_run_for_the_established_facts", diagnosis.fields())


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

    def test_an_unusable_receipt_is_no_observation(self) -> None:
        before, proof = self.finished(amended=True)
        loop = proof["loop"]
        broken: list[Any] = [{}, None, {**loop, "reading": None}, {**loop, "reads": [["no_such_code"]]}]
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
