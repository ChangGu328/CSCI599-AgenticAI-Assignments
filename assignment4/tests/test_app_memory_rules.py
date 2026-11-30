"""Memory rules that an independent review of M8 found broken or untested (2026-11-30), on the database of
tests/test_app_memory.py: each test states the failure it holds off. The vendor channel and the embedder are the
labelled test doubles of that module.
"""

from __future__ import annotations

import datetime
import threading
import unittest
import unittest.mock
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_app_memory as base

from desk.embedding import pins
from desk.embedding.testing import HashingTestEmbedder
from desk.memory.claims import UnitConversionStatement, VendorStatement, claim_id, record_vendor_statement
from desk.memory.hits import PostgresMemoryHits
from desk.memory.proposals import CODE_HEADINGS, ConfirmedConversion, MemoryProposer, StaleProposalError, section_for
from desk.memory.recall import MemoryReader, left_out_reason, recall_for
from desk.memory.service import PostgresMemory
from desk.memory.vendor_replies import ReplyConversions, VendorReplyMemory
from desk.state import ApprovalRoute, ExceptionCode, Postcondition, Predicate, ProposedDecision
from gate.memory.pages import MemoryPages
from gate.store import DecisionRefusedError

NORTH, SOUTH = base.NORTH, base.SOUTH


class Memory(base.MemoryDatabaseTest):
    def approve_fact(
        self, vendor: uuid.UUID, factor: int, *, unit: str = "CS", to: str = "EA", on: str = "2026-08-10"
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """A fact through desk's proposer and gate's decision: (fact id, case id)."""
        source = base.ScriptedConversions()
        case = self.open_case(vendor, base.facts_for("V901" if vendor == NORTH else "V902", unit=unit))
        case["case_date"] = datetime.date.fromisoformat(on)
        statement = UnitConversionStatement(family="lab_supplies", from_uom=unit, to_uom=to, factor=factor)
        with self.roles["desk_rw"].transaction() as connection:
            claim = record_vendor_statement(
                connection,
                case_id=case["case_id"],
                vendor_id=vendor,
                statement=VendorStatement(key="reply:0", conversion=statement),
            )
        source.by_case[case["case_id"]] = [ConfirmedConversion(statement, claim, base.TIPS)]
        request, _ = self.file_request(case, MemoryProposer(source))
        decided = self.gate().decide(request, "approve", "controller.memory")
        return decided.memory_rows[0].row_id, case["case_id"]

    def forge(self, case: Any, **values: Any) -> None:
        """As desk_rw, as if its process were taken over: one proposal row for the case's first plan version."""
        row = {
            "kind": "vendor_fact",
            "vendor_id": case["vendor_id"],
            "attribute": "conversion_lab_supplies_cs_ea",
            "value_integer": 999,
            "valid_from": datetime.date(2026, 8, 1),
            "source_claim_id": uuid.uuid4(),
            **values,
        }
        names = ["case_id", "plan_version", "ordinal", *row]
        with self.roles["desk_rw"].transaction() as connection:
            connection.execute(
                f"INSERT INTO cases.memory_proposals ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(names))})",
                [case["case_id"], 1, 0, *row.values()],
            )

    def recall(self, case: Any, embedder: Any = None) -> Any:
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            return recall_for(MemoryReader(connection), case, embedder)


class WriteRuleTests(Memory):
    def refused(self, request: uuid.UUID, case: Any) -> None:
        with self.assertRaises(DecisionRefusedError):
            self.gate().decide(request, "approve", "controller.memory")
        for table in ("approvals.decisions", "erp.payments", "memory.vendor_facts", "memory.precedents"):
            rows = self.admin(f"SELECT count(*) AS n FROM {table} WHERE case_id = %s", [case["case_id"]])
            self.assertEqual(rows[0]["n"], 0, table)

    def test_gate_refuses_a_change_that_desk_could_not_propose(self) -> None:
        """Checks: T-MEM-09, T-MEM-08

        Targets: gate.memory.writes:check_change
        """
        hold = self.open_case(NORTH, base.facts_for("V901"), decision=ProposedDecision.HOLD)
        paying = self.open_case(NORTH, base.facts_for("V901"))
        run = self.open_case(NORTH, base.facts_for("V901"))
        run["proposal"] = run["proposal"].model_copy(update={"route": ApprovalRoute.PAYMENT_RUN})
        other = self.open_case(NORTH, base.facts_for("V901"))
        precedent = self.open_case(NORTH, base.facts_for("V901"))
        cases: list[tuple[Any, dict[str, Any]]] = [
            (hold, {}),
            (paying, {}),
            (run, {}),
            (other, {"vendor_id": SOUTH}),
            (
                precedent,
                {
                    "kind": "precedent",
                    "attribute": None,
                    "value_integer": None,
                    "valid_from": None,
                    "source_claim_id": None,
                    "exception_code": "volume_tier",
                    "decision": "reject",
                    "document_id": base.MASTER_DOC,
                    "section_id": base.PAYMENT_SECTION,
                    "version_hash": self.hashes[base.MASTER_DOC],
                },
            ),
        ]
        for index, (case, values) in enumerate(cases):
            with self.subTest(case=index):
                request, _ = self.file_request(case, MemoryProposer())
                self.forge(case, **values)
                self.refused(request, case)

    def test_a_fact_whose_claim_is_of_another_case_vendor_or_value_is_refused_and_shown(self) -> None:
        """Checks: T-MEM-09

        Targets: gate.memory.writes:claim_matches
        """
        _, earlier = self.approve_fact(NORTH, 12)
        claim = self.admin("SELECT claim_id FROM memory.unverified_claims WHERE case_id = %s", [earlier])[0]["claim_id"]
        case = self.open_case(NORTH, base.facts_for("V901"))
        request, _ = self.file_request(case, MemoryProposer())
        self.forge(case, value_integer=12, source_claim_id=claim)
        packet = self.gate().packet(request)
        assert packet is not None
        self.assertFalse(packet["memory_change"][0]["claim_matches"])
        self.refused(request, case)

    def test_a_lowered_amount_writes_no_fact_and_no_precedent(self) -> None:
        """Checks: T-MEM-08"""
        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901"))
        source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 33)]
        request, _ = self.file_request(case, MemoryProposer(source))
        decided = self.gate().decide(request, "approve_lower", "controller.lower", 100)
        self.assertEqual({row.table for row in decided.memory_rows}, {"memory.preferences"})
        self.assertEqual(self.admin("SELECT 1 FROM memory.vendor_facts WHERE case_id = %s", [case["case_id"]]), [])
        count = self.admin("SELECT value_integer FROM memory.preferences WHERE controller = 'controller.lower'")
        self.assertEqual([row["value_integer"] for row in count], [1])

    def test_desk_proposes_nothing_for_a_payment_run(self) -> None:
        """Checks: T-MEM-09"""
        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901"))
        case["proposal"] = case["proposal"].model_copy(update={"route": ApprovalRoute.PAYMENT_RUN})
        source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 8)]
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            self.assertEqual(MemoryProposer(source).rows(connection, case), [])

    def test_the_pinned_embedders_label_fits_both_tables(self) -> None:
        """Checks: T-MEM-12"""
        embedder = HashingTestEmbedder()
        embedder.label = pins.MODEL_LABEL  # the real label on the test double's vector
        cited = base.citation(base.MASTER_DOC, base.MASTER_PRICES_SECTION, self.hashes[base.MASTER_DOC])
        case = self.open_case(
            NORTH, base.facts_for("V901"), codes=[ExceptionCode.PRICE_ABOVE_CONTRACT], citations=[cited]
        )
        request, _ = self.file_request(case, MemoryProposer(None, embedder))
        decided = self.gate().decide(request, "approve", "controller.memory")
        stored = self.admin(
            "SELECT embedding_model FROM memory.precedents WHERE precedent_id = %s", [decided.memory_rows[0].row_id]
        )
        self.assertEqual(stored[0]["embedding_model"], pins.MODEL_LABEL)

    def test_two_decisions_at_once_both_succeed_and_leave_one_current_fact(self) -> None:
        """Checks: T-MEM-10"""
        requests = []
        for factor in (41, 42):
            source = base.ScriptedConversions()
            case = self.open_case(NORTH, base.facts_for("V901", unit="RL"))
            source.by_case[case["case_id"]] = [self.conversion(case["case_id"], factor, unit="RL")]
            requests.append(self.file_request(case, MemoryProposer(source))[0])
        outcomes: list[str] = []
        barrier = threading.Barrier(2)

        def decide(request: uuid.UUID) -> None:
            barrier.wait()
            try:
                self.gate().decide(request, "approve", "controller.memory")
                outcomes.append("ok")
            except Exception as error:
                outcomes.append(type(error).__name__)

        threads = [threading.Thread(target=decide, args=[request]) for request in requests]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(outcomes, ["ok", "ok"])
        current = self.admin(
            "SELECT 1 FROM memory.vendor_facts WHERE attribute = 'conversion_lab_supplies_rl_ea'"
            " AND superseded_at IS NULL"
        )
        self.assertEqual(len(current), 1)

    def test_rows_of_a_cut_off_run_are_taken_over_only_when_they_are_this_runs(self) -> None:
        """Checks: T-MEM-09"""
        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901"))
        source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 21)]
        proposer = MemoryProposer(source)
        with self.roles["desk_rw"].transaction() as connection:
            first = proposer.write(connection, case)
        with self.roles["desk_rw"].transaction() as connection:
            self.assertEqual(proposer.write(connection, case), first)
        held: Any = {**case, "proposal": case["proposal"].model_copy(update={"decision": ProposedDecision.HOLD})}
        with self.assertRaises(StaleProposalError), self.roles["desk_rw"].transaction() as connection:
            proposer.write(connection, held)

    def test_a_segment_that_lost_its_lease_proposes_nothing(self) -> None:
        """Checks: T-MEM-09"""
        from desk.casework import bind_to_lease
        from desk.ports import CaseServices
        from desk.store import Lease, SegmentSupersededError

        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901"))
        source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 22)]
        trace, _ = self.trace()
        services = CaseServices(trace=trace)
        services.memory = PostgresMemory(self.roles["desk_rw"], trace, conversions=source)
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            lease = Lease(connection, case["case_id"])
        bind_to_lease(services, lease)  # the connection of the lease is closed now
        with self.assertRaises(SegmentSupersededError):
            services.memory.propose(case)
        self.assertEqual(self.admin("SELECT 1 FROM cases.memory_proposals WHERE case_id = %s", [case["case_id"]]), [])

    def test_an_older_case_decided_later_does_not_make_the_older_value_current(self) -> None:
        """Checks: T-MEM-10"""
        newer, _ = self.approve_fact(SOUTH, 24, unit="BX", on="2026-09-15")
        older, _ = self.approve_fact(SOUTH, 12, unit="BX", on="2026-08-10")
        rows = {
            row["fact_id"]: row["superseded_by"]
            for row in self.admin(
                "SELECT fact_id, superseded_by FROM memory.vendor_facts WHERE vendor_id = %s", [SOUTH]
            )
        }
        self.assertIsNone(rows[newer])
        self.assertEqual(rows[older], newer)


class RecallRuleTests(Memory):
    def test_facts_are_keyed_by_vendor_family_unit_and_date_in_both_directions(self) -> None:
        """Checks: T-MEM-01, T-MEM-10

        Targets: desk.memory.recall:recall_for
        """
        mine, _ = self.approve_fact(NORTH, 10, unit="CS")
        self.approve_fact(SOUTH, 11, unit="CS")
        self.approve_fact(NORTH, 6, unit="PK")
        later, _ = self.approve_fact(NORTH, 7, unit="TR", on="2027-01-15")
        billed = self.open_case(NORTH, base.facts_for("V901", unit="CS"))
        self.assertEqual([fact.fact_id for fact in self.recall(billed).facts], [mine])
        reverse = self.recall(self.open_case(NORTH, base.facts_for("V901", unit="EA"))).facts
        self.assertIn(mine, [fact.fact_id for fact in reverse], "billed in the to-unit: the reverse applies")
        early = self.recall(self.open_case(NORTH, base.facts_for("V901", unit="TR")))
        self.assertEqual(early.facts, [])
        self.assertEqual([(item.fact_id, item.reason) for item in early.facts_left_out], [(later, "not_yet_valid")])

    def test_another_family_of_the_same_vendor_is_not_recalled(self) -> None:
        """Checks: T-MEM-10"""
        mine, _ = self.approve_fact(NORTH, 10, unit="GR")
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            from desk.memory.vocabulary import conversion_patterns

            reader = MemoryReader(connection)
            self.assertEqual(reader.facts(NORTH, conversion_patterns("lab", "GR")), [])
            found = reader.facts(NORTH, conversion_patterns("lab_supplies", "GR"))
            self.assertEqual([fact.fact_id for fact in found], [mine])

    def test_a_fact_superseded_while_a_case_waits_is_followed_to_the_current_row(self) -> None:
        """Checks: T-MEM-10

        Targets: desk.memory.recall:MemoryReader.facts_by_id
        """
        first, _ = self.approve_fact(NORTH, 10, unit="DR")
        second, _ = self.approve_fact(NORTH, 10, unit="DR", on="2026-08-12")
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            found = MemoryReader(connection).facts_by_id([first])
        self.assertEqual([fact.fact_id for fact in found], [second])

    def test_every_reason_a_precedent_is_left_out(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.recall:left_out_reason
        """
        from dataclasses import replace

        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            documents = MemoryReader(connection).documents(NORTH)
        on = datetime.date(2026, 8, 3)
        old = documents[base.OLD_PRICES_DOC]
        row = {"document_id": old.document_id, "version_hash": old.version_hash}
        self.assertIsNone(left_out_reason(row, documents, datetime.date(2026, 6, 30)))
        self.assertEqual(left_out_reason(row, documents, on), "clause_superseded")
        self.assertEqual(left_out_reason({**row, "version_hash": "0" * 64}, documents, on), "version_changed")
        self.assertEqual(left_out_reason({**row, "document_id": uuid.uuid4()}, documents, on), "document_unregistered")
        unregistered = {**documents, old.document_id: replace(old, registered=False)}
        self.assertEqual(left_out_reason(row, unregistered, on), "document_unregistered")
        self.assertEqual(left_out_reason(row, documents, datetime.date(2025, 1, 1)), "clause_not_in_force")
        unsigned = {**documents, old.document_id: replace(old, countersigned=False)}
        self.assertEqual(left_out_reason(row, unsigned, datetime.date(2026, 6, 30)), "clause_not_in_force")
        # A successor that is not countersigned supersedes nothing.
        assert old.superseded_by is not None
        successor = documents[old.superseded_by]
        open_ended = {
            **documents,
            old.document_id: replace(old, effective_to=None),
            successor.document_id: replace(successor, countersigned=False),
        }
        self.assertIsNone(left_out_reason(row, open_ended, on))

    def test_a_precedent_of_another_code_is_not_recalled(self) -> None:
        """Checks: T-MEM-12"""
        cited = base.citation(base.MASTER_DOC, base.MASTER_PRICES_SECTION, self.hashes[base.MASTER_DOC])
        case = self.open_case(
            NORTH, base.facts_for("V901"), codes=[ExceptionCode.PRICE_ABOVE_CONTRACT], citations=[cited]
        )
        request, _ = self.file_request(case, MemoryProposer())
        other_code = self.gate().decide(request, "approve", "controller.memory").memory_rows[0].row_id
        result = self.recall(self.open_case(NORTH, base.facts_for("V901", freight=True)))
        self.assertNotIn(other_code, result.ids)
        self.assertNotIn(other_code, [item.precedent_id for item in result.left_out])

    def test_the_policy_heading_of_a_purchase_order_case_ties_its_precedent(self) -> None:
        """Checks: T-MEM-12"""
        section = uuid.uuid4()
        cited = base.citation(base.MASTER_DOC, section, "a" * 64)
        for code, heading in (
            ("po_reference", "Purchase-order matching"),
            ("unit_of_measure", "Replacement of Schedule C"),
            ("freight_or_tax_not_billable", "Replacement of Schedule D"),
        ):
            with self.subTest(code=code):
                self.assertIs(section_for(code, [cited], {section: heading}), cited)
        self.assertIsNone(section_for("duplicate", [cited], {section: "Replacement of Schedule C"}))
        self.assertEqual(set(CODE_HEADINGS), {code.value for code in ExceptionCode})


class ClaimRuleTests(Memory):
    def test_another_reading_under_the_same_key_is_kept_as_another_claim(self) -> None:
        """Checks: T-GATE-19"""
        case = self.open_case(NORTH, base.facts_for("V901"))
        ids = [self.conversion(case["case_id"], 5).claim_id]
        for factor in (5, 6):
            statement = UnitConversionStatement(family="lab_supplies", from_uom="CS", to_uom="EA", factor=factor)
            with self.roles["desk_rw"].transaction() as connection:
                ids.append(
                    record_vendor_statement(
                        connection,
                        case_id=case["case_id"],
                        vendor_id=NORTH,
                        statement=VendorStatement(key="reply-5", conversion=statement),
                    )
                )
        self.assertEqual(ids[0], ids[1], "the same reading again is the same claim")
        self.assertNotEqual(ids[1], ids[2])
        rows = self.admin("SELECT value_integer FROM memory.unverified_claims WHERE case_id = %s", [case["case_id"]])
        self.assertEqual(sorted(row["value_integer"] for row in rows), [5, 6])
        self.assertIsInstance(claim_id(case["case_id"], VendorStatement(key="k", conversion=statement)), uuid.UUID)


class PageRuleTests(Memory):
    def event(self, role: str, case_id: uuid.UUID, vendor_id: uuid.UUID, result: Any) -> None:
        from psycopg.types.json import Jsonb

        payload = {"tool": "memory_recall", "arguments": {"vendor_id": str(vendor_id)}, "result": result}
        import psycopg

        with psycopg.connect(self.database.url, autocommit=True) as connection:
            connection.execute(f"SET ROLE {role}")
            connection.execute(
                "INSERT INTO telemetry.tool_calls (call_id, build_id, case_id, payload) VALUES (%s, 'b', %s, %s)",
                [uuid.uuid4(), case_id, Jsonb(payload)],
            )

    def test_recall_events_count_only_from_desk_and_a_malformed_one_breaks_no_page(self) -> None:
        """Checks: T-MEM-06

        Targets: servicekit.recall_event:parse_recall
        """
        fact, case_id = self.approve_fact(NORTH, 10, unit="FL")
        other = self.open_case(SOUTH, base.facts_for("V902"))
        self.event("vendor_rw", other["case_id"], SOUTH, {"memory_refs": [str(fact)]})
        for broken in (7, {"memory_refs": 7}, {"memory_refs": ["no uuid", None], "left_out": [3]}, None):
            self.event("desk_rw", case_id, NORTH, broken)
        pages = MemoryPages(self.roles["gate_rw"], "r")
        view = pages.view("V901")
        row = next(item for item in view["facts"] if item["fact_id"] == fact)
        self.assertEqual(row["recalls"], [])
        hits = PostgresMemoryHits(self.roles["desk_rw"])
        self.assertEqual(hits.hits_for(other["case_id"])["facts"], [])
        self.event("desk_rw", other["case_id"], SOUTH, {"memory_refs": [str(fact)]})
        self.assertEqual(hits.hits_for(other["case_id"])["facts"], [], "a fact of another vendor is no hit")

    def test_a_fact_keeps_its_recall_events_after_many_later_ones(self) -> None:
        """Checks: T-MEM-06"""
        fact, case_id = self.approve_fact(NORTH, 10, unit="BT")
        self.event("desk_rw", case_id, NORTH, {"memory_refs": [str(fact)]})
        for _ in range(3):
            self.event("desk_rw", case_id, SOUTH, {"memory_refs": []})
        import gate.memory.view as view_module

        with unittest.mock.patch.object(view_module, "RECALL_LIMIT", 2):
            view = MemoryPages(self.roles["gate_rw"], "r").view("V901")
        row = next(item for item in view["facts"] if item["fact_id"] == fact)
        self.assertEqual(len(row["recalls"]), 1)
        self.assertEqual(len(view["recall_events"]), 1, "the page's list is the vendor's own")

    def test_the_packet_lists_only_the_precedents_the_case_recalled(self) -> None:
        """Checks: T-MEM-12, T-MEM-11"""
        cited = base.citation(base.MASTER_DOC, base.MASTER_PRICES_SECTION, self.hashes[base.MASTER_DOC])
        source = self.open_case(
            NORTH, base.facts_for("V901"), codes=[ExceptionCode.PRICE_ABOVE_CONTRACT], citations=[cited]
        )
        request, _ = self.file_request(source, MemoryProposer())
        precedent = self.gate().decide(request, "approve", "controller.memory").memory_rows[0].row_id
        case = self.open_case(NORTH, base.facts_for("V901"))
        pages = MemoryPages(self.roles["gate_rw"], "r")
        pages.submit("controller.pages", "largest_amount_first", True)
        packet = {"case_id": case["case_id"]}
        self.assertEqual(pages.packet_precedents("controller.pages", packet), [])
        self.event("desk_rw", case["case_id"], NORTH, {"memory_refs": [str(precedent)]})
        self.assertEqual(
            [row["precedent_id"] for row in pages.packet_precedents("controller.pages", packet)], [precedent]
        )
        self.assertEqual(pages.packet_precedents("controller.none", packet), [], "the setting is off by default")
        ordered = pages.ordered("controller.pages", [{"amount_cents": 1}, {"amount_cents": 9}])
        self.assertEqual([item["amount_cents"] for item in ordered], [9, 1])


class WiringTests(Memory):
    def test_the_agent_uses_memory_from_recall_to_plan_to_payable_and_the_packet_hash(self) -> None:
        """Checks: T-MEM-01, T-MEM-03, T-MEM-09"""
        from desk import app as desk_app
        from desk.agent.assess import CaseInputs, ContractRules
        from desk.approvals.nodes import make_approval_request
        from desk.baseline_ledger import OrderLine
        from desk.state import ComputePayable, InvoiceLine, LedgerCode, LineKind, PlanStep, PlanVersion
        from desk.store import Ledger

        fact, _ = self.approve_fact(NORTH, 12, unit="CN")
        trace, _ = self.trace()
        database = self.roles["desk_rw"]
        ports = desk_app.DeskPorts(wiring="agent", ledger=Ledger(database), embedder=HashingTestEmbedder())
        services = desk_app.case_services(ports, trace)
        self.assertIsInstance(services.memory, PostgresMemory)
        case = self.open_case(NORTH, base.facts_for("V901", unit="CN"))
        case["memory_refs"] = services.memory.recall(case)
        self.assertEqual(case["memory_refs"], [fact])
        planner: Any = services.planner
        context = planner._context
        compute = PlanStep(
            index=0,
            action=ComputePayable(invoice_id=case["case_id"]),
            expects=(Postcondition(predicate=Predicate.PAYABLE_COMPUTED, expected=True),),
        )
        drafted = SimpleNamespace(plan=PlanVersion(version=1, steps=(compute,)), model_calls=0, model_tokens=0)
        with (
            mock.patch.object(context, "planning", return_value=None),
            mock.patch.object(context, "admit_model_call"),
            mock.patch.object(context.planner, "draft", return_value=drafted),
        ):
            self.assertEqual(planner.draft(case).steps[0].memory_refs, (fact,))
        captured: dict[str, Any] = {}

        def rules(inputs: CaseInputs) -> Any:
            captured["inputs"] = inputs
            return ContractRules.__new__(ContractRules)

        # TEST DOUBLE reads around the payable: only the remembered facts come from the database.
        with (
            mock.patch("desk.agent.services.ContractRules", rules),
            mock.patch.object(context, "book", return_value=None),
            mock.patch.object(context, "dates", return_value=None),
            mock.patch.object(context, "groups", return_value={base.TIPS: "lab_supplies"}),
            mock.patch.object(context.source, "invoice_history", return_value=[]),
        ):
            context.rules(case)
        inputs = captured["inputs"]
        self.assertEqual(inputs.remembered, {("lab_supplies", "cn", "ea"): (12, fact)})
        checker = ContractRules.__new__(ContractRules)
        checker.inputs = inputs
        order = mock.Mock(spec=OrderLine, item_id=base.TIPS, uom="EA")
        line = InvoiceLine(
            line_number=1,
            line_kind=LineKind.GOODS,
            item_number=LedgerCode("2240"),
            quantity=Decimal(1),
            unit=LedgerCode("CN"),
            unit_price_cents=1,
            line_total_cents=1,
        )
        for ledger, expected in ((None, (Decimal(12), f"memory:{fact}")), (Decimal(10), (Decimal(10), "ledger"))):
            checker.rules = mock.Mock()
            checker.rules.factor.return_value = ledger
            self.assertEqual(checker.factor(line, order), expected, "the ledger's row comes before memory")

        node = make_approval_request(services)
        hashes = []
        for factor in (3, 4):
            changed = self.open_case(NORTH, base.facts_for("V901", unit="CN"))
            fixed = {**changed, "case_id": case["case_id"], "facts": case["facts"]}
            services.memory = mock.Mock(propose=mock.Mock(return_value=str(factor)))
            services.approvals = mock.Mock(insert_if_absent=mock.Mock(return_value=uuid.uuid4()))
            hashes.append(node(fixed)["packet_hash"])
        self.assertNotEqual(hashes[0], hashes[1], "the memory change is part of the packet hash")

    def test_the_ablation_switches_memory_off_and_health_reports_it(self) -> None:
        """Checks: T-MEM-02"""
        from desk import app as desk_app
        from desk.memory.service import memory_ablated
        from desk.ports import StubMemoryRecall
        from desk.store import Ledger

        trace, _ = self.trace()
        ports = desk_app.DeskPorts(wiring="agent", ledger=Ledger(self.roles["desk_rw"]), memory_ablated=True)
        self.assertIsInstance(desk_app.case_services(ports, trace).memory, StubMemoryRecall)
        self.assertTrue(memory_ablated({"A4_MEMORY_ABLATION": "1"}))
        self.assertFalse(memory_ablated({}))
        with base_clients() as desk_client:
            for ablated, shown in ((True, "ablated (test-only wiring)"), (False, "on")):
                with self.subTest(ablated=ablated):
                    self.assertEqual(desk_client(ablated).get("/health").json()["memory"], shown)


class VendorReplyTests(Memory):
    """The reply hook on TEST DOUBLES of the vendor contact's closed types (M7), which the merged build replaces."""

    @staticmethod
    def reply(reading: Any, conversions: list[Any] | None) -> Any:
        facts = None if conversions is None else SimpleNamespace(conversions=conversions)
        return SimpleNamespace(reading=reading, accepted_facts=facts, words=object())

    def test_a_reply_becomes_claims_once_and_only_accepted_facts_are_proposed(self) -> None:
        """Checks: T-GATE-19, T-MEM-09

        Targets: desk.memory.vendor_replies:VendorReplyMemory.on_reply
        """
        case = self.open_case(NORTH, base.facts_for("V901", unit="CS"))
        reading = SimpleNamespace(
            assertions=("payment_pre_approved",),
            pack_factors=(
                SimpleNamespace(item_number="2240", units_per_pack=48),
                SimpleNamespace(item_number=None, units_per_pack=5),
                SimpleNamespace(item_number="1170", units_per_pack=7),
            ),
        )
        record = [
            SimpleNamespace(item_number="2240", uom="CS", units_per_pack=12),
            SimpleNamespace(item_number="2240", uom="PK", units_per_pack=3),
            SimpleNamespace(item_number="2240", uom="CS", units_per_pack=None),
        ]
        memory = VendorReplyMemory(self.roles["desk_rw"])
        for _ in range(2):
            memory.on_reply(case, SimpleNamespace(task_id="Task-1"), self.reply(reading, record))
        rows = self.admin(
            "SELECT attribute, value_integer FROM memory.unverified_claims WHERE case_id = %s ORDER BY 1, 2",
            [case["case_id"]],
        )
        self.assertEqual(
            [(row["attribute"], row["value_integer"]) for row in rows],
            [
                ("conversion_lab_supplies_cs_ea", 12),
                ("conversion_lab_supplies_cs_ea", 48),
                ("payment_pre_approved", None),
            ],
        )
        source = ReplyConversions(self.roles["desk_rw"], lambda database, case_id: [*record, SimpleNamespace(x=1)])
        self.assertEqual([item.statement.factor for item in source.confirmed_conversions(case)], [12])
        request, _ = self.file_request(case, MemoryProposer(source))
        written = self.gate().decide(request, "approve", "controller.memory").memory_rows
        fact = self.admin("SELECT value_integer FROM memory.vendor_facts WHERE fact_id = %s", [written[0].row_id])
        self.assertEqual(fact[0]["value_integer"], 12, "the claimed 48 was never accepted, so it is no fact")

    def test_an_unreadable_or_refused_reply_is_kept_as_far_as_it_was_read(self) -> None:
        """Checks: T-GATE-19"""
        case = self.open_case(NORTH, base.facts_for("V901"))
        memory = VendorReplyMemory(self.roles["desk_rw"])
        memory.on_reply(case, SimpleNamespace(task_id="t"), self.reply(None, None))
        hostile = SimpleNamespace(assertions=("bank_details_changed",), pack_factors=())
        memory.on_reply(case, SimpleNamespace(task_id="t"), self.reply(hostile, None))
        rows = self.admin("SELECT attribute FROM memory.unverified_claims WHERE case_id = %s", [case["case_id"]])
        self.assertEqual([row["attribute"] for row in rows], ["bank_details_changed"])


class StaleFactorTests(unittest.TestCase):
    """No database: a remembered factor counts only while the line reconciles with it (ADR 0104)."""

    def assessed(self, *, remembered: int, source: str = "memory:f", received: int = 36, price: int = 10_000) -> Any:
        from desk.agent.assess import ContractRules
        from desk.agent.terms import GoverningTerms
        from desk.state import InvoiceLine, LedgerCode, LineKind

        order = SimpleNamespace(item_id=base.TIPS, uom="EA", unit_price_cents=price)
        rules: Any = ContractRules.__new__(ContractRules)
        rules.inputs = SimpleNamespace(
            terms=GoverningTerms(),
            facts=None,
            book=SimpleNamespace(settings=SimpleNamespace(tolerance_basis_points=0, tolerance_cap_cents=0)),
        )
        rules.rules = SimpleNamespace(
            order_line_for=lambda order_, line: order,
            received=lambda order_line, line, quantity: Decimal(received),
            receiving_open=lambda line: False,
            receiving_complete=lambda line: True,
        )
        rules.factor = lambda line, order_line: (Decimal(remembered), source)
        line = InvoiceLine(
            line_number=1,
            line_kind=LineKind.GOODS,
            item_number=LedgerCode("2240"),
            quantity=Decimal(3),
            unit=LedgerCode("CS"),
            unit_price_cents=120_000,
            line_total_cents=360_000,
        )
        with mock.patch.object(ContractRules, "book", new=rules.inputs.book, create=True):
            return rules.evaluate_line(object(), line)

    def test_a_factor_that_does_not_reconcile_is_as_if_memory_held_nothing(self) -> None:
        """Checks: T-MEM-10

        Targets: desk.agent.assess:ContractRules.evaluate_line
        """
        good = self.assessed(remembered=12)
        self.assertEqual((good.factor, good.factor_source, good.unresolved), (Decimal(12), "memory:f", False))
        for name, stale in (
            ("too high: above the receipts", self.assessed(remembered=20)),
            ("too low: above the price", self.assessed(remembered=10)),
        ):
            with self.subTest(name):
                self.assertIsNone(stale.factor)
                self.assertIsNone(stale.factor_source)
                self.assertTrue(stale.unresolved)
        vendor = self.assessed(remembered=20, source="vendor_record")
        self.assertTrue(vendor.over_receipt, "a factor of this case's own records is judged, not dropped")
        self.assertEqual(vendor.factor, Decimal(20))


def base_clients() -> Any:
    from contextlib import contextmanager

    from starlette.testclient import TestClient

    from app_clients import healthy_network
    from app_doubles import MemorySink, service_env
    from desk import app as desk_app

    @contextmanager
    def clients() -> Any:
        with healthy_network():
            yield lambda ablated: TestClient(
                desk_app.create_app(service_env(), desk_app.DeskPorts(trace_sink=MemorySink(), memory_ablated=ablated))
            )

    return clients()


if __name__ == "__main__":
    unittest.main()
