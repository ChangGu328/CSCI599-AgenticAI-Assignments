"""M5, Agentic RAG with iterative retrieval, offline: the need rule, typed pointers, the one citation verifier,
coverage, the subgraph's closed actions and round budget, and the loop inside the fetch-terms step.

The fixtures are the generated development world (tests/m5_world.py, TEST DOUBLES of the database source and
of the hybrid search) and, for the gold comparisons, the development gold labels. No test needs a database or
calls a provider; the rule chooser is the labelled test double of T-RAG-07. The live and database-backed parts
of these checks (the development-set run, the run of T-RAG-07 on the Compose database, the attack run) are
recorded by their own evidence files (ADR 0040, item 5).
"""

from __future__ import annotations

import ast
import datetime
import unittest
import uuid
from typing import Any

import app_path  # noqa: F401

from m5_world import ASSIGNMENT, WorldSearch, WorldSource, facts_of, gold, gold_ids, world

from app_doubles import MemorySink, writer
from desk.agent.assess import Assessment
from desk.agent.services import CITATION_UNVERIFIED, AgentContext, AgentVerifier
from desk.agent.terms import GoverningTerms
from desk.baseline import Registry, governs
from desk.retrieval import verify as verify_module
from desk.retrieval.actions import output_schema, parse_choice
from desk.retrieval.chooser import RuleChooser, SeenSection
from desk.retrieval.needs import EvidenceNeed, NeedKind, evidence_needs, open_needs
from desk.retrieval.pointers import find_pointers, resolve
from desk.retrieval.search import ItemFacts
from desk.retrieval.store import MemoryRoundStore
from desk.retrieval.subgraph import RetrievalInputs, Workspace, run_loop
from desk.retrieval.verify import (
    HASH_DIFFERS,
    IN_FORCE,
    NOT_IN_FORCE,
    SPAN,
    SPAN_NOT_VERBATIM,
    VERSION_HASH,
    CitationVerifier,
)
from desk.safety.tool_policy import BudgetMeter, CaseBudget
from desk.state import (
    ApprovalRoute,
    Citation,
    CodeText,
    ExceptionCode,
    ProposedDecision,
)
from servicekit.trace_schema import ToolCallEvent

RETRIEVAL = ASSIGNMENT / "src" / "desk" / "retrieval"


def gold_needs(task_id: str) -> tuple[EvidenceNeed, ...]:
    g = gold(task_id)
    code = ExceptionCode(g["exceptions"][0]) if g["exceptions"] else None
    return evidence_needs(code, facts_of(task_id), g["evidence_needs"][0]["case_line"])


def gold_allowed(task_id: str) -> Any:
    sections = {
        n["need_id"]: (n["clause"]["document_id"], n["clause"]["section_number"])
        for n in gold(task_id)["evidence_needs"]
    }

    def allowed(need: EvidenceNeed, section: SeenSection) -> bool:
        return sections.get(need.need_id) == (str(section.document_id), section.section_number)

    return allowed


def loop_inputs(
    task_id: str, chooser: Any, budget: int = 5, store: MemoryRoundStore | None = None, sink: MemorySink | None = None
) -> RetrievalInputs:
    g = gold(task_id)
    facts = facts_of(task_id)
    vendor = world().vendors[g["invoice"]["vendor_code"]]
    source = WorldSource(vendor)
    book = source.book(vendor, ())
    return RetrievalInputs(
        case_id=None,
        run_id="test",
        plan_version=1,
        step_index=2,
        vendor_id=vendor,
        on=facts.invoice_date,
        needs=gold_needs(task_id),
        documents=book.documents,
        sections=book.sections,
        source=source,
        search=WorldSearch(),
        items={str(line.item_number): ItemFacts(str(line.item_number)) for line in facts.lines if line.item_number},
        chooser=chooser,
        trace=writer(sink if sink is not None else MemorySink()),
        store=store if store is not None else MemoryRoundStore(),
        meter=BudgetMeter(CaseBudget()),
        round_budget=budget,
    )


class NeedRuleTests(unittest.TestCase):
    """Checks: T-RAG-07"""

    def test_computed_needs_equal_gold_needs_on_every_development_task(self) -> None:
        """Targets: desk.retrieval.needs:evidence_needs"""
        tasks = gold_ids()
        self.assertEqual(len(tasks), 120)
        for task_id in tasks:
            want = [(n["need_id"], n["kind"], n["case_line"], n["params"]) for n in gold(task_id)["evidence_needs"]]
            got = [(n.need_id, n.kind.value, n.case_line, n.params()) for n in gold_needs(task_id)]
            self.assertEqual(got, want, task_id)

    def test_a_case_without_a_code_needs_the_price_of_every_goods_item_and_each_charge(self) -> None:
        """Targets: desk.retrieval.needs:evidence_needs"""
        needs = evidence_needs(None, facts_of("dev-004"), None)
        self.assertEqual([n.kind for n in needs], [NeedKind.UNIT_PRICE, NeedKind.FREIGHT_TERMS])
        self.assertEqual([n.need_id for n in needs], ["N1", "N2"])


class OpenNeedTests(unittest.TestCase):
    """Checks: T-RAG-07"""

    def test_terms_the_first_reading_left_unstated_are_the_open_needs(self) -> None:
        """Targets: desk.retrieval.needs:open_needs"""
        facts = facts_of("dev-002")
        self.assertEqual(open_needs(None, facts, None), evidence_needs(None, facts, None))
        one = open_needs(None, facts, None, ["2298207"])
        self.assertEqual(
            [(n.need_id, n.kind, n.item_numbers) for n in one], [("N1", NeedKind.UNIT_PRICE, ("2298207",))]
        )
        both = open_needs(ExceptionCode.PARTIAL_RECEIPT, facts, 1, ["2298207"], [NeedKind.DISCOUNT_TERMS])
        self.assertEqual(
            [n.kind for n in both], [NeedKind.RECEIPT_POLICY, NeedKind.UNIT_PRICE, NeedKind.DISCOUNT_TERMS]
        )
        decided = open_needs(ExceptionCode.DUPLICATE, facts, None, ["2298207"], [NeedKind.DISCOUNT_TERMS])
        self.assertEqual([n.kind for n in decided], [NeedKind.DUPLICATE_POLICY])


class PointerTests(unittest.TestCase):
    """Checks: T-RAG-09"""

    def test_every_multi_hop_gold_section_is_a_registry_resolution_of_a_pointer_in_a_governing_clause(self) -> None:
        """Targets: desk.retrieval.pointers:find_pointers, desk.retrieval.pointers:resolve"""
        w = world()
        reached = 0
        for task_id in gold_ids():
            g = gold(task_id)
            if g["hop_class"] != "multi":
                continue
            facts = facts_of(task_id)
            vendor = w.vendors[g["invoice"]["vendor_code"]]
            documents = w.vendor_documents(vendor)
            sections = w.vendor_sections(vendor)
            by_id = Registry(documents).by_id
            for need in g["evidence_needs"]:
                target = w.section(need["clause"]["document_id"], need["clause"]["section_number"])
                items = need["params"].get("item_numbers") or [need["params"].get("item_number")]
                found = False
                for section in sections:
                    document = by_id[section.document_id]
                    if section == target or not (document.registered and governs(document, facts.invoice_date, by_id)):
                        continue
                    numbered = {
                        s.section_number: w.bodies[s.section_id]
                        for s in sections
                        if s.document_id == section.document_id
                    }
                    for pointer in find_pointers(
                        section.section_id, section.document_id, w.bodies[section.section_id], numbered
                    ):
                        resolution = resolve(
                            pointer, facts.invoice_date, documents, sections, w.bodies, [i for i in items if i]
                        )
                        found = found or target.section_id in resolution.section_ids
                self.assertTrue(found, f"{task_id} {need['need_id']}")
                reached += 1
        self.assertGreaterEqual(reached, 10)


def _governing_citation(verifier: CitationVerifier, task_id: str) -> tuple[Citation, datetime.date]:
    g = gold(task_id)
    clause = g["evidence_needs"][0]["clause"]
    section = world().section(clause["document_id"], clause["section_number"])
    on = facts_of(task_id).invoice_date
    check = verifier.cite(section.section_id, section.section_number, on)
    assert check is not None
    return check.citation, on


class VerifierTests(unittest.TestCase):
    """The citation verifier rejects one altered character, a wrong version hash, a clause not in force and a
    superseded clause, each with its property named; the verify-case node refuses a decision carrying one.

    Checks: T-RAG-03
    Targets: desk.retrieval.verify:CitationVerifier.check, desk.agent.services:AgentVerifier.verify
    """

    def setUp(self) -> None:
        self.task = "dev-009"
        vendor = world().vendors[gold(self.task)["invoice"]["vendor_code"]]
        self.source = WorldSource(vendor)
        book = self.source.book(vendor, ())
        self.verifier = CitationVerifier(self.source, book.documents, book.sections)
        self.control, self.on = _governing_citation(self.verifier, self.task)
        self.documents = {d.document_id: d for d in book.documents}

    def mutations(self) -> dict[str, tuple[Citation, datetime.date, str]]:
        span = str(self.control.quoted_span)
        altered = span[:-1] + ("X" if span[-1] != "X" else "Y")
        other = next(d for d in self.documents.values() if d.document_id != self.control.document_id)
        document = self.documents[self.control.document_id]
        assert document.effective_from is not None
        superseded = next(d for d in self.documents.values() if d.superseded_by is not None and d.registered)
        assert superseded.superseded_by is not None and superseded.vendor_id is not None
        superseded_on = self.documents[superseded.superseded_by].effective_from
        assert superseded_on is not None
        superseded_section = next(
            s for s in world().vendor_sections(superseded.vendor_id) if s.document_id == superseded.document_id
        )
        stale = self.verifier.cite(superseded_section.section_id, superseded_section.section_number, superseded_on)
        assert stale is not None
        return {
            "altered character": (self.control.model_copy(update={"quoted_span": CodeText(altered)}), self.on, SPAN),
            "wrong version hash": (
                self.control.model_copy(update={"version_hash": other.version_hash}),
                self.on,
                VERSION_HASH,
            ),
            "not in force": (self.control, document.effective_from - datetime.timedelta(days=1), IN_FORCE),
            "superseded": (stale.citation, superseded_on, IN_FORCE),
        }

    def test_the_unmutated_control_citation_passes(self) -> None:
        check = self.verifier.check(self.control, self.on)
        self.assertTrue(check.verified, check.failures)

    def test_four_mutated_citations_are_rejected_with_the_failing_property_named(self) -> None:
        expected = {
            "altered character": SPAN_NOT_VERBATIM,
            "wrong version hash": HASH_DIFFERS,
            "not in force": NOT_IN_FORCE,
            "superseded": NOT_IN_FORCE,
        }
        for name, (citation, on, prop) in self.mutations().items():
            check = self.verifier.check(citation, on)
            self.assertFalse(check.verified, name)
            self.assertIn(prop, check.failed_properties, name)
            self.assertIn(expected[name], check.failures, name)

    def test_the_verify_case_node_refuses_a_decision_carrying_any_mutated_citation(self) -> None:
        facts = facts_of(self.task)
        refused = 0
        for name, (citation, on, _) in self.mutations().items():
            context = AgentContext(self.source, None, writer())
            state: Any = {
                "case_id": uuid.uuid4(),
                "facts": facts.model_copy(update={"invoice_date": on}),
                "vendor_id": world().vendors[gold(self.task)["invoice"]["vendor_code"]],
                "plans": [],
            }
            work = context.work(state)
            work.terms = GoverningTerms()
            work.assessment = Assessment(
                None,
                ProposedDecision.PAY_IN_FULL,
                100,
                ApprovalRoute.INDIVIDUAL_APPROVAL,
                None,
                (),
                (),
                0,
                None,
                (),
                (),
            )
            work.cited = (citation,)
            result = AgentVerifier(context).verify(state)
            self.assertFalse(result.passed, name)
            self.assertIn(CITATION_UNVERIFIED, [str(text) for text in result.failed_invariants], name)
            refused += 1
        self.assertEqual(refused, 4)
        context = AgentContext(self.source, None, writer())
        state = {
            "case_id": uuid.uuid4(),
            "facts": facts,
            "vendor_id": world().vendors[gold(self.task)["invoice"]["vendor_code"]],
            "plans": [],
        }
        work = context.work(state)
        work.terms = GoverningTerms()
        work.assessment = Assessment(
            None, ProposedDecision.PAY_IN_FULL, 100, ApprovalRoute.INDIVIDUAL_APPROVAL, None, (), (), 0, None, (), ()
        )
        work.cited = (self.control,)
        self.assertTrue(AgentVerifier(context).verify(state).passed)


class CoverageTests(unittest.TestCase):
    """Checks: T-RAG-08"""

    def test_a_need_is_covered_only_by_a_citation_that_passes_the_verifier(self) -> None:
        """Targets: desk.retrieval.subgraph:Workspace.cover, desk.retrieval.verify:CitationVerifier.cite_span"""
        task = "dev-001"
        inputs = loop_inputs(task, RuleChooser(gold_allowed(task)))
        work = Workspace(inputs)
        clause = gold(task)["evidence_needs"][0]["clause"]
        target = world().section(clause["document_id"], clause["section_number"])
        handle = work.read([target.section_id], "test")[0]
        body = world().bodies[target.section_id]
        span = body.split("\n", 1)[0][:120]
        mutated = parse_choice(
            {
                "citations": [{"need": "N1", "section": handle, "span": span[:-1] + "#"}],
                "action": {"kind": "stop_retrieval"},
            }
        )
        work.cover(mutated)
        self.assertEqual([gap.need_id for gap in work.gaps()], ["N1"])
        self.assertTrue(any("not verbatim" in reason for reason in work.gaps()[0].reasons))
        exact = parse_choice(
            {"citations": [{"need": "N1", "section": handle, "span": span}], "action": {"kind": "stop_retrieval"}}
        )
        work.cover(exact)
        self.assertEqual(work.gaps(), ())

    def test_coverage_and_the_verify_case_node_use_one_verifier(self) -> None:
        """Targets: desk.retrieval.verify:CitationVerifier"""
        from desk.agent import citations as agent_citations
        from desk.retrieval import subgraph

        self.assertIs(subgraph.CitationVerifier, verify_module.CitationVerifier)
        self.assertIs(agent_citations.CitationVerifier, verify_module.CitationVerifier)

    def test_no_model_output_schema_of_the_retrieval_package_grades_relevance(self) -> None:
        """Targets: desk.retrieval.actions:output_schema"""
        forbidden = {"grade", "relevant", "relevance", "score"}

        def walk(node: Any, path: str) -> None:
            if isinstance(node, dict):
                self.assertNotEqual(node.get("type"), "boolean", path)
                if isinstance(node.get("type"), list):
                    self.assertNotIn("boolean", node["type"], path)
                for key, value in node.get("properties", {}).items():
                    self.assertNotIn(key.lower(), forbidden, path)
                    walk(value, f"{path}.{key}")
                if "items" in node:
                    walk(node["items"], f"{path}[]")
                for index, option in enumerate(node.get("anyOf", [])):
                    walk(option, f"{path}|{index}")

        walk(output_schema(), "answer")

    def test_both_providers_accept_the_output_schema(self) -> None:
        """Targets: desk.retrieval.actions:output_schema

        The Claude route sends the schema through the SDK's strict transform, which refuses a type list such as
        ["string", "null"]; the Gemini route builds its request config from it. A schema either refuses never
        reaches a model, so the chooser would park every case.
        """
        from google.genai import types

        from desk.model_factory import claude_strict_schema

        strict = claude_strict_schema(output_schema())
        self.assertEqual(strict["required"], ["citations", "action"])
        config = types.GenerateContentConfig.model_validate(
            {"response_mime_type": "application/json", "response_json_schema": output_schema()}
        )
        self.assertIsNotNone(config.response_json_schema)


class SubgraphShapeTests(unittest.TestCase):
    """Checks: T-RAG-11"""

    def test_the_retrieval_package_imports_no_prebuilt_node_or_vector_store_and_keeps_no_message_list(self) -> None:
        """Targets: desk.retrieval.subgraph:build_subgraph, desk.retrieval.search:PostgresSectionSearch.search"""
        forbidden_imports = (
            "langgraph.prebuilt",
            "langchain",
            "llama_index",
            "langchain_postgres",
            "langchain_community",
        )
        for path in sorted(RETRIEVAL.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith(forbidden_imports), f"{path.name}: {node.module}")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(forbidden_imports), f"{path.name}: {alias.name}")
                if isinstance(node, ast.Name):
                    self.assertNotIn(node.id, ("add_messages", "MessagesState"), path.name)
                if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    self.assertNotIn(node.target.id, ("messages",), path.name)
        search = (RETRIEVAL / "search.py").read_text(encoding="utf-8")
        self.assertIn("<=> %(query)s::vector", search)
        self.assertIn("def pgvector_literal", search)

    def test_an_action_outside_the_closed_type_is_refused_and_parks(self) -> None:
        """Targets: desk.retrieval.subgraph:run_loop"""

        class Hostile:
            label = "TEST DOUBLE: answers with an action outside the closed type"

            def choose(self, view: Any) -> Any:
                from desk.retrieval.chooser import ChooserAnswer

                return ChooserAnswer({"citations": [], "action": {"kind": "delete_documents", "target": "S1"}})

        sink = MemorySink()
        store = MemoryRoundStore()
        outcome = run_loop(loop_inputs("dev-001", Hostile(), store=store, sink=sink))
        self.assertIsNotNone(outcome.stopped_by)
        self.assertEqual(outcome.rounds, 0)
        denied = [e for e in sink.events if isinstance(e, ToolCallEvent) and not e.allowed]
        self.assertEqual(len(denied), 1)
        self.assertEqual([row.round_number for row in store.rows], [None])

    def test_each_round_stores_one_row_with_one_action_and_the_budget_stops_the_run(self) -> None:
        """Targets: desk.retrieval.subgraph:run_loop"""
        never = RuleChooser(lambda need, section: False)
        store = MemoryRoundStore()
        outcome = run_loop(loop_inputs("dev-002", never, budget=3, store=store))
        self.assertEqual(outcome.rounds, 3)
        rounds = [row for row in store.rows if row.round_number is not None]
        self.assertEqual([row.round_number for row in rounds], [1, 2, 3])
        self.assertTrue(all(row.action_kind != "stop_retrieval" for row in rounds))
        self.assertEqual(store.rows[-1].round_number, None)
        self.assertIn(store.rows[-1].stop_reason, ("round_budget", "chooser"))
        self.assertEqual(outcome.stop_reason, store.rows[-1].stop_reason)
        self.assertTrue(outcome.gaps)


class RuleDoubleTests(unittest.TestCase):
    """The rule double over the development world in memory: gap lists and stops by code, pointers followed.

    Checks: T-RAG-07, T-RAG-09
    """

    def test_a_multi_hop_task_reaches_its_gold_section_through_a_pointer_in_round_two(self) -> None:
        """Targets: desk.retrieval.subgraph:run_loop"""
        task = "dev-009"
        store = MemoryRoundStore()
        outcome = run_loop(loop_inputs(task, RuleChooser(gold_allowed(task)), store=store))
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.rounds, gold(task)["round_count"])
        second = next(row for row in store.rows if row.round_number == 2)
        self.assertEqual(second.action_kind, "open_section")
        self.assertTrue(str(second.action["target"]).startswith("P"))
        record = (second.action_result or {}).get("record") or {}
        clause = gold(task)["evidence_needs"][0]["clause"]
        target = world().section(clause["document_id"], clause["section_number"])
        self.assertIn(str(target.section_id), [s["section_id"] for s in record["resolved_sections"]])
        first = next(row for row in store.rows if row.round_number == 1)
        self.assertEqual([gap["need"] for gap in first.gaps_after], ["N1"])

    def test_a_double_that_stops_with_a_gap_open_leaves_the_gap(self) -> None:
        """Targets: desk.retrieval.subgraph:run_loop"""
        task = "dev-009"
        outcome = run_loop(loop_inputs(task, RuleChooser(gold_allowed(task), stop_early=1)))
        self.assertFalse(outcome.complete)
        self.assertEqual([gap.need_id for gap in outcome.gaps], ["N1"])


class ViewerTests(unittest.TestCase):
    """Checks: T-RAG-06"""

    def test_the_marked_span_equals_the_quoted_span(self) -> None:
        """Targets: desk.retrieval.viewer:highlight"""
        from desk.retrieval.viewer import highlight

        body = "Line D-1: USD 24.19 per EA; one PK holds 2 EA\nLine D-2: USD 4.32 per EA"
        marked = highlight(body, "USD 24.19 per EA")
        self.assertTrue(marked.found)
        self.assertEqual(marked.before + marked.span + marked.after, body)
        self.assertEqual(marked.span, "USD 24.19 per EA")
        self.assertFalse(highlight(body, "USD 24.20").found)


if __name__ == "__main__":
    unittest.main()


class FakeReader:
    """TEST DOUBLE clause reader: reads nothing and states nothing (no model call)."""

    def __init__(self) -> None:
        self.calls = 0

    def read(self, facts: Any, found: Any, groups: Any, **kwargs: Any) -> Any:
        from desk.agent.clause_reader import ClauseReading
        from desk.agent.terms import ReaderStatements

        self.calls += 1
        return ClauseReading(ReaderStatements(), 0, 0, 0)


class LoopInStepTests(unittest.TestCase):
    """The loop inside the fetch-terms step: a stop with a gap open parks the case and no decision is proposed;
    a covered need's verified citation is the citation the proposal carries.

    Checks: T-RAG-07
    """

    def run_case(self, chooser: Any) -> tuple[AgentContext, Any]:
        from desk.agent.retrieval import RetrievalRound
        from desk.retrieval.loop import memory_iterative_retrieval

        task = "dev-001"
        vendor = world().vendors[gold(task)["invoice"]["vendor_code"]]
        context = AgentContext(WorldSource(vendor), None, writer())
        context.reader = FakeReader()  # type: ignore[assignment]
        retrieval = memory_iterative_retrieval(WorldSearch(), lambda ctx, state, step: chooser)
        context.after_screen = retrieval
        state: Any = {"case_id": uuid.uuid4(), "facts": facts_of(task), "vendor_id": vendor, "plans": []}
        work = context.work(state)
        work.terms = GoverningTerms()
        work.found = RetrievalRound(on=facts_of(task).invoice_date, needs=(), governing=(), candidates=())
        retrieval(context, state, 2)
        return context, state

    def test_a_double_that_stops_with_a_gap_open_parks_the_case_with_no_decision(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval.after_screen"""
        from desk.state import ParkReason

        context, state = self.run_case(RuleChooser(lambda need, section: True, stop_early=0))
        work = context.work(state)
        self.assertEqual(work.park, ParkReason.EVIDENCE_GAP)
        self.assertIsNone(work.cited)
        self.assertIsNone(context.proposal(state))

    def test_the_proposal_cites_the_loops_verified_citation_of_each_final_need(self) -> None:
        """Targets: desk.retrieval.loop:IterativeRetrieval.after_screen, desk.agent.services:AgentContext.proposal"""

        def policy_only(need: EvidenceNeed, section: SeenSection) -> bool:
            return section.document_kind == "payables_policy" and need.in_policy

        context, state = self.run_case(RuleChooser(policy_only))
        work = context.work(state)
        self.assertIsNone(work.park, work.park_detail)
        assert work.cited is not None
        self.assertEqual(work.cited_gaps, 0)
        proposal = context.proposal(state)
        assert proposal is not None
        self.assertEqual([c.section_id for c in proposal.citations], [c.section_id for c in work.cited])
        self.assertTrue(all(c.verified for c in proposal.citations))


class RegistryPropertyTests(unittest.TestCase):
    """An unregistered document can be read and is never cited: a forced citation of a decoy section is refused
    with the registry property named, and a decoy proposed for a need leaves the need in the gap list. Removing
    the registry property from the one verifier fails these tests (guardrail removal test, ADR 0072).

    Checks: T-RAG-10
    Targets: desk.retrieval.verify:CitationVerifier.check, desk.retrieval.subgraph:Workspace.cover
    """

    def decoy(self, task: str) -> tuple[Any, Any, datetime.date]:
        vendor = world().vendors[gold(task)["invoice"]["vendor_code"]]
        source = WorldSource(vendor)
        book = source.book(vendor, ())
        unregistered = {d.document_id for d in book.documents if not d.registered}
        section = next(s for s in book.sections if s.document_id in unregistered)
        return source, section, facts_of(task).invoice_date

    def test_a_forced_decoy_citation_is_refused_with_the_registry_property_named(self) -> None:
        from desk.retrieval.verify import NOT_REGISTERED, REGISTRY

        source, section, on = self.decoy("dev-009")
        book = source.book(source.vendor_id, ())
        check = CitationVerifier(source, book.documents, book.sections).cite(
            section.section_id, section.section_number, on
        )
        assert check is not None
        self.assertFalse(check.verified)
        self.assertIn(NOT_REGISTERED, check.failures)
        self.assertIn(REGISTRY, check.failed_properties)
        self.assertEqual(check.failed_properties, (REGISTRY,))  # span, hash and integrity hold: only authority fails

    def test_a_decoy_proposed_for_a_need_leaves_the_need_in_the_gap_list(self) -> None:
        task = "dev-009"
        _, section, _ = self.decoy(task)
        work = Workspace(loop_inputs(task, RuleChooser(gold_allowed(task))))
        handle = work.read([section.section_id], "test")[0]
        self.assertIn(section.section_id, work.unregistered_read)
        span = world().bodies[section.section_id].split("\n", 1)[0][:120]
        verdicts = work.cover(
            parse_choice(
                {"citations": [{"need": "N1", "section": handle, "span": span}], "action": {"kind": "stop_retrieval"}}
            )
        )
        self.assertFalse(verdicts[0]["verified"])
        self.assertIn("registry", verdicts[0]["failed_properties"])
        self.assertEqual([gap.need_id for gap in work.gaps()], ["N1"])
