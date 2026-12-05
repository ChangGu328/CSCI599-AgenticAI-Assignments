"""Memory rules that an independent review of M8 found broken or untested (2026-11-30), on the database of
tests/test_app_memory.py: each test states the failure it holds off. The vendor channel and the embedder are the
labelled test doubles of that module.
"""

from __future__ import annotations

import datetime
import json
import threading
import unittest
import unittest.mock
import uuid
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_app_memory as base

from desk.approvals.nodes import packet_hash
from desk.embedding import pins
from desk.embedding.testing import HashingTestEmbedder
from desk.memory.claims import UnitConversionStatement, VendorStatement, claim_id, record_vendor_statement
from desk.memory.hits import PostgresMemoryHits
from desk.memory.proposals import (
    CODE_HEADINGS,
    ConfirmedConversion,
    MemoryProposer,
    StaleProposalError,
    fact_rows,
    section_for,
)
from desk.memory.recall import MemoryReader, left_out_reason, recall_for
from desk.memory.service import PostgresMemory
from desk.memory.vendor_replies import ReplyConversions, VendorReplyMemory
from desk.state import ApprovalRoute, ExceptionCode, ProposedDecision
from gate.memory import writes as writes_module
from gate.memory.pages import MemoryPages
from gate.store import HASH_RULE, MEMORY_RULE, DecisionRefusedError
from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change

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
    def rehash(self, request: uuid.UUID, case: Any) -> None:
        """Stores the hash that binds the forged rows, as a desk process that was taken over would have stored it."""
        with self.roles["gate_rw"].connect(autocommit=True) as connection:
            rows = connection.execute(PROPOSALS_SQL, [case["case_id"], 1]).fetchall()
        digest = packet_hash(case, case["proposal"], self.payee(case["account_id"]), bound_memory_change(rows))
        self.admin("UPDATE cases.approval_requests SET packet_hash = %s WHERE request_id = %s", [digest, request])

    def refused(self, request: uuid.UUID, case: Any, rule: str = MEMORY_RULE, packet_hash: str | None = None) -> str:
        with self.assertRaises(DecisionRefusedError) as raised:
            self.gate().decide(request, "approve", "controller.memory", packet_hash=packet_hash)
        self.assertEqual(raised.exception.rule, rule)
        status = self.admin("SELECT status FROM cases.approval_requests WHERE request_id = %s", [request])
        self.assertEqual(status[0]["status"], "pending")
        for table in ("approvals.decisions", "erp.payments", "memory.vendor_facts", "memory.precedents"):
            rows = self.admin(f"SELECT count(*) AS n FROM {table} WHERE case_id = %s", [case["case_id"]])
            self.assertEqual(rows[0]["n"], 0, table)
        return str(raised.exception)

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
        cases: list[tuple[Any, str, dict[str, Any]]] = [
            (hold, "does not pay", {}),
            (paying, "does not rest on a claim", {}),
            (run, "individual approval", {}),
            (other, "another vendor", {"vendor_id": SOUTH}),
            (
                precedent,
                "another decision",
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
        for case, message, values in cases:
            with self.subTest(refused_for=message):
                request, _ = self.file_request(case, MemoryProposer())
                self.forge(case, **values)
                if case is paying:
                    self.refused(request, case, HASH_RULE)
                self.rehash(request, case)
                self.assertIn(message, self.refused(request, case))

    def test_a_stored_change_altered_after_the_packet_was_read_is_refused_with_a_hash_mismatch(self) -> None:
        """Checks: T-MEM-09

        Targets: gate.store:packet_fields, servicekit.memory_change:bound_memory_change
        """
        alterations = {
            "another value": "UPDATE cases.memory_proposals SET value_integer = value_integer + 1 WHERE case_id = %s",
            "another date": "UPDATE cases.memory_proposals SET valid_from = '2020-01-01' WHERE case_id = %s",
            "removed": "DELETE FROM cases.memory_proposals WHERE case_id = %s",
            "another row": "INSERT INTO cases.memory_proposals (case_id, plan_version, ordinal, kind, vendor_id,"
            " attribute, value_integer, valid_from, source_claim_id) SELECT case_id, plan_version, 1, kind, vendor_id,"
            " 'conversion_lab_supplies_bx_ea', 5, valid_from, source_claim_id FROM cases.memory_proposals"
            " WHERE case_id = %s",
        }
        for label, sql in {**alterations, "unaltered control": ""}.items():
            with self.subTest(alteration=label):
                source = base.ScriptedConversions()
                case = self.open_case(NORTH, base.facts_for("V901", unit="CT"))
                source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 14, unit="CT")]
                request, digest = self.file_request(case, MemoryProposer(source))
                self.assertIsNotNone(digest)
                packet = self.gate().packet(request)
                assert packet is not None
                self.assertTrue(packet["hash_matches"])
                if sql:
                    self.admin(sql, [case["case_id"]])
                    self.refused(request, case, HASH_RULE, packet["packet_hash"])
                else:
                    decided = self.gate().decide(
                        request, "approve", "controller.memory", packet_hash=packet["packet_hash"]
                    )
                    self.assertIsNotNone(decided.payment_id)
                    self.assertEqual([row.table for row in decided.memory_rows], ["memory.vendor_facts"])

    def test_an_approval_writes_the_rows_it_hashed_and_not_one_that_appears_meanwhile(self) -> None:
        """Checks: T-MEM-09

        Targets: gate.memory.writes:write_trusted_rows
        """
        case = self.open_case(NORTH, base.facts_for("V901", unit="JR"))
        request, _ = self.file_request(case, MemoryProposer())
        gate = self.gate()
        guard = gate._guard

        def late(*arguments: Any) -> Any:  # desk_rw inserts a row between the hash check and the write
            allowed = guard(*arguments)
            self.forge(case)
            return allowed

        with mock.patch.object(gate, "_guard", side_effect=late):
            decided = gate.decide(request, "approve", "controller.memory")
        self.assertEqual(decided.memory_rows, ())
        self.assertEqual(self.admin("SELECT 1 FROM memory.vendor_facts WHERE case_id = %s", [case["case_id"]]), [])

    def test_only_a_vendor_factor_that_the_payable_used_is_proposed(self) -> None:
        """Checks: T-MEM-09

        Targets: desk.memory.proposals:MemoryProposer.used_conversions
        """
        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901", unit="TU"))
        made = self.conversion(case["case_id"], 12, unit="TU")
        source.by_case[case["case_id"]] = [replace(made, item_number="2240")]
        proposer = MemoryProposer(source)
        answers: dict[str, Any] = {
            "used": (frozenset({("2240", "TU", 12)}), 1),
            "another factor stood in the contract": (frozenset(), 0),
            "another item": (frozenset({("1170", "TU", 12)}), 0),
            "another factor": (frozenset({("2240", "TU", 10)}), 0),
            "unknown to this process": (None, 0),
        }
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            for name, (used, expected) in answers.items():
                proposer.used = lambda state, used=used: used
                with self.subTest(used=name):
                    self.assertEqual(len(proposer.rows(connection, case)), expected)

    def test_a_process_that_computed_no_payable_keeps_the_stored_facts_of_the_one_that_did(self) -> None:
        """Checks: T-MEM-09

        Targets: desk.memory.proposals:MemoryProposer.write
        """
        source = base.ScriptedConversions()
        case = self.open_case(NORTH, base.facts_for("V901", unit="TV"))
        made = replace(self.conversion(case["case_id"], 13, unit="TV"), item_number="2240")
        source.by_case[case["case_id"]] = [made]
        proposer = MemoryProposer(source)
        proposer.used = lambda state: frozenset({("2240", "TV", 13)})
        with self.roles["desk_rw"].transaction() as connection:
            first = proposer.write(connection, case)
        proposer.used = lambda state: None
        with self.roles["desk_rw"].transaction() as connection:
            self.assertEqual(proposer.write(connection, case), first)
        # A process that knows the factor was not used does not take the rows over.
        proposer.used = lambda state: frozenset()
        with self.assertRaises(StaleProposalError), self.roles["desk_rw"].transaction() as connection:
            proposer.write(connection, case)

    def test_confirmations_of_one_family_that_disagree_propose_no_fact(self) -> None:
        """Checks: T-MEM-09, T-MEM-10

        Targets: desk.memory.proposals:fact_rows
        """
        made = [
            ConfirmedConversion(
                UnitConversionStatement(family="fasteners", from_uom="BX", to_uom="EA", factor=factor),
                uuid.uuid4(),
                uuid.uuid4(),
            )
            for factor in (10, 12)
        ]
        day = datetime.date(2026, 8, 10)
        self.assertEqual(fact_rows(NORTH, day, made), [])
        self.assertEqual(len(fact_rows(NORTH, day, [made[0], made[0]])), 1)

    def test_two_lower_amounts_of_one_controller_at_once_are_both_counted(self) -> None:
        """Checks: T-MEM-11

        Targets: gate.memory.writes:record_lowered_count
        """
        requests = [
            self.file_request(self.open_case(vendor, base.facts_for(code)), MemoryProposer())[0]
            for vendor, code in ((NORTH, "V901"), (SOUTH, "V902"))
        ]
        barrier = threading.Barrier(2, timeout=10)
        counted = writes_module.record_lowered_count

        def both(*arguments: Any, **values: Any) -> Any:
            barrier.wait()
            return counted(*arguments, **values)

        errors: list[Exception] = []

        def decide(request: uuid.UUID) -> None:
            try:
                self.gate().decide(request, "approve_lower", "controller.both", 100)
            except Exception as error:
                errors.append(error)

        with mock.patch("gate.store.record_lowered_count", both):
            threads = [threading.Thread(target=decide, args=[request]) for request in requests]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        current = self.admin(
            "SELECT value_integer FROM memory.preferences WHERE controller = 'controller.both'"
            " AND superseded_at IS NULL"
        )
        self.assertEqual([row["value_integer"] for row in current], [2])

    def test_a_fact_whose_claim_is_of_another_case_vendor_or_value_is_refused_and_shown(self) -> None:
        """Checks: T-MEM-09

        Targets: gate.memory.writes:claim_matches
        """
        _, earlier = self.approve_fact(NORTH, 12)
        claim = self.admin("SELECT claim_id FROM memory.unverified_claims WHERE case_id = %s", [earlier])[0]["claim_id"]
        case = self.open_case(NORTH, base.facts_for("V901"))
        request, _ = self.file_request(case, MemoryProposer())
        self.forge(case, value_integer=12, source_claim_id=claim)
        self.rehash(request, case)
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

    def test_the_planner_sees_the_current_fact_after_a_supersession_and_only_approved_ones_in_force(self) -> None:
        """Checks: T-MEM-10, T-MEM-01

        Targets: desk.planning.fact_refs:confirmed_facts
        """
        from desk.planning.fact_refs import confirmed_facts

        facts = base.facts_for("V901", unit="VL")
        first, _ = self.approve_fact(NORTH, 10, unit="VL")
        second, _ = self.approve_fact(NORTH, 11, unit="VL", on="2026-08-12")

        def offered(on: datetime.date, ids: list[uuid.UUID]) -> list[uuid.UUID]:
            return [fact.fact_id for fact in confirmed_facts(self.roles["desk_rw"], NORTH, ids, facts, on)]

        self.assertEqual(offered(datetime.date(2026, 8, 12), [first]), [second], "followed to its successor")
        self.assertEqual(offered(datetime.date(2026, 8, 12), [first, second]), [second])
        self.assertEqual(offered(datetime.date(2026, 8, 11), [first]), [], "the successor is not valid yet")
        self.assertEqual(offered(datetime.date(2026, 8, 12), []), [], "only a recalled fact is offered")
        # A fact that a decision with a lower amount had written would not count.
        self.admin(
            "SET session_replication_role = replica; UPDATE approvals.decisions SET outcome = 'approve_lower',"
            " approved_amount_cents = 1 WHERE decision_id = (SELECT source_decision_id FROM memory.vendor_facts"
            f" WHERE fact_id = '{second}')"
        )
        self.assertEqual(offered(datetime.date(2026, 8, 12), [second]), [])

    def test_a_line_named_only_by_the_vendors_part_number_is_recalled(self) -> None:
        """Checks: T-MEM-01

        Targets: desk.memory.recall:MemoryReader.line_items
        """
        part = self.admin(
            "SELECT vendor_part_number FROM erp.vendor_items WHERE vendor_id = %s AND item_id = %s", [NORTH, base.TIPS]
        )[0]["vendor_part_number"]
        mine, _ = self.approve_fact(NORTH, 10, unit="KT")
        facts = base.facts_for("V901", unit="KT")
        line = facts.lines[0].model_copy(update={"item_number": None, "vendor_part_number": part})
        found = self.recall(self.open_case(NORTH, facts.model_copy(update={"lines": (line,)})))
        self.assertEqual([fact.fact_id for fact in found.facts], [mine])
        self.assertIn("unit_of_measure", found.candidate_codes)

    def test_the_planner_gets_typed_precedents_and_their_clause_is_checked_again(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.recall:MemoryReader.planning_precedents
        """
        import test_app_m4_planning as planning

        from desk.planning.planner import CasePlanner

        ids = []
        for document, section in (
            (base.MASTER_DOC, base.MASTER_PRICES_SECTION),
            (base.OLD_PRICES_DOC, base.OLD_PRICES_SECTION),
        ):
            cited = base.citation(document, section, self.hashes[document])
            case = self.open_case(
                NORTH, base.facts_for("V901"), codes=[ExceptionCode.PRICE_ABOVE_CONTRACT], citations=[cited]
            )
            request, _ = self.file_request(case, MemoryProposer())
            ids.append(self.gate().decide(request, "approve", "controller.memory").memory_rows[0].row_id)
        trace, _ = self.trace()
        memory = PostgresMemory(self.roles["desk_rw"], trace)
        found = memory.planning_precedents([uuid.uuid4(), *reversed(ids)], datetime.date(2026, 8, 3))
        self.assertEqual([item.precedent_id for item in found], ids[:1], "the superseded clause is left out again")
        early = memory.planning_precedents(list(reversed(ids)), datetime.date(2026, 6, 30))
        self.assertEqual([item.precedent_id for item in early], list(reversed(ids)), "in the order recall gave")
        offered = replace(planning.plan_input(), recalled_precedents=tuple(found))
        planner = CasePlanner(None, trace, mock.Mock())
        prompt = json.loads(planner.draft_prompt({"case_id": case["case_id"]}, offered))
        self.assertEqual(
            prompt["recalled_precedents"],
            [
                {
                    "precedent_id": str(ids[0]),
                    "exception_code": "price_above_contract",
                    "decision": "pay_in_full",
                    "section_id": str(base.MASTER_PRICES_SECTION),
                }
            ],
        )
        self.assertEqual(offered.fact_ids, (), "a precedent is no fact a step may cite")

    def test_every_reason_a_precedent_is_left_out(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.recall:left_out_reason
        """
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

    def test_a_precedent_cites_its_codes_own_clause_and_never_another_needs(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.proposals:section_for
        """
        own, other = (base.citation(base.MASTER_DOC, uuid.uuid4(), "a" * 64) for _ in range(2))
        for code, heading, second, expected in (
            ("freight_or_tax_not_billable", "Replacement of Schedule X", "Taxes", own),
            ("unit_of_measure", "Further products", "Replacement of Schedule Z", own),
            ("price_above_contract", "Replacement of Schedule C", "Prices", own),
            ("volume_tier", "Further products", "Prices", own),
            ("duplicate", "Payment terms", "Duplicate invoices", None),
        ):
            with self.subTest(code=code):
                found = section_for(code, [own, other], {own.section_id: heading, other.section_id: second})
                self.assertIs(found, expected)
        unverified = own.model_copy(update={"verified": False})
        self.assertIsNone(section_for("price_above_contract", [unverified, other], {other.section_id: "Prices"}))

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

    def test_the_recall_takes_nothing_of_the_tool_budget_and_a_row_without_a_node_does(self) -> None:
        """Checks: T-PLAN-14

        Targets: desk.agent.source:PostgresAgentSource.case_usage
        """
        import psycopg
        from psycopg.types.json import Jsonb

        from desk.agent.source import PostgresAgentSource

        case = self.open_case(NORTH, base.facts_for("V901"))
        usage = PostgresAgentSource(self.roles["desk_rw"])
        with psycopg.connect(self.database.url, autocommit=True) as connection:
            for node, tool, counted in (
                ("memory_recall", "memory_recall", 0),
                ("interrupt", "interrupt", 0),
                ("x", "a2a.SendMessage", 0),
                ("dispatch", "load_receipts", 1),
                (None, "load_receipts", 2),
            ):
                payload = {"kind": "tool_call", "service": "desk", "node": node, "tool": tool}
                connection.execute(
                    "INSERT INTO telemetry.tool_calls (call_id, build_id, case_id, payload) VALUES (%s, 'b', %s, %s)",
                    [uuid.uuid4(), case["case_id"], Jsonb(payload)],
                )
                with self.subTest(node=node, tool=tool):
                    self.assertEqual(usage.case_usage(case["case_id"]).tool_calls, counted)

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
        from desk.state import InvoiceLine, LedgerCode, LineKind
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
        # TEST DOUBLE reads around the planner input: only the recalled fact comes from the database.
        with (
            mock.patch.object(context, "printed_order_ref", return_value=None),
            mock.patch.object(context, "dates", return_value=SimpleNamespace(payment_run_date=None)),
        ):
            offered = context.plan_input(case)
            early = context.plan_input({**case, "case_date": datetime.date(2026, 8, 9)})
        self.assertEqual(offered.fact_ids, (fact,), "the planner is offered the fact the payable uses")
        self.assertEqual(offered.recalled_facts[0].base_units_per_billed_unit, 12)
        self.assertEqual(early.fact_ids, (), "not before its valid_from")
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
            services.approvals = mock.Mock(
                insert_if_absent=mock.Mock(return_value=uuid.uuid4()), payee=mock.Mock(return_value=None)
            )
            hashes.append(node(fixed)["packet_hash"])
        self.assertNotEqual(hashes[0], hashes[1], "the memory change is part of the packet hash")

    def test_the_ablation_switches_memory_off_and_health_reports_it(self) -> None:
        """Checks: T-MEM-02"""
        from wiring.desk import named

        from desk import app as desk_app
        from desk.ports import StubMemoryRecall
        from desk.store import Ledger

        trace, _ = self.trace()
        selection = named("agent", A4_MEMORY_ABLATION="1")
        ports = desk_app.DeskPorts(wiring="agent", ledger=Ledger(self.roles["desk_rw"]), test_wiring=selection)
        self.assertIsInstance(desk_app.case_services(ports, trace).memory, StubMemoryRecall)
        self.assertTrue(selection.memory_ablated)
        self.assertFalse(named("agent").memory_ablated)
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

    def assessed(
        self,
        *,
        remembered: int,
        source: str = "memory:f",
        received: int = 36,
        price: int = 10_000,
        prices_read: bool = True,
    ) -> Any:
        from desk.agent.assess import ContractRules
        from desk.agent.terms import GoverningTerms
        from desk.state import InvoiceLine, LedgerCode, LineKind

        order = SimpleNamespace(item_id=base.TIPS, uom="EA", unit_price_cents=price)
        rules: Any = ContractRules.__new__(ContractRules)
        rules.inputs = SimpleNamespace(
            terms=GoverningTerms(),
            prices_read=prices_read,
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
                self.assertTrue(stale.memory_dropped)
        self.assertFalse(good.memory_dropped)
        # Before the price terms are read the order's price may not be the one in force: receipts alone decide.
        early = self.assessed(remembered=10, prices_read=False)
        self.assertEqual((early.factor, early.unresolved, early.from_memory), (Decimal(10), False, True))
        self.assertTrue(self.assessed(remembered=20, prices_read=False).unresolved)
        vendor = self.assessed(remembered=20, source="vendor_record")
        self.assertTrue(vendor.over_receipt, "a factor of this case's own records is judged, not dropped")
        self.assertEqual(vendor.factor, Decimal(20))


class DraftCitationTests(unittest.TestCase):
    """No database: the one repair call for a recalled conversion that a sound plan does not name (ADR 0105)."""

    def draft(self, *answers: Any) -> tuple[Any, Any]:
        """The outcome of a draft whose provider double gives each answer in turn; an exception is raised."""
        import test_app_m4_fact_refs as refs
        import test_desk_agent_loop as loop

        from app_doubles import MemorySink, writer
        from desk.planning.planner import CasePlanner

        queue = iter(answers)

        def answer(_: Any) -> Any:
            given = next(queue)
            if isinstance(given, Exception):
                raise given
            return given

        provider = loop.ScriptedProvider({"draft": answer})
        sink = MemorySink()
        planner = CasePlanner(loop.factory(provider, sink), writer(sink), mock.Mock())
        return planner.draft(loop.case_state(), refs.inputs()), provider

    @staticmethod
    def answers() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        import test_app_m4_fact_refs as refs

        cited = refs.annotated()
        uncited = refs.annotated()
        for step in uncited["steps"]:
            step["memory_refs"] = []
        return cited, uncited, {"steps": uncited["steps"][:1]}

    def test_a_cited_plan_needs_no_repair_and_an_uncited_one_gets_one(self) -> None:
        """Checks: T-MEM-01, T-PLAN-01

        Targets: desk.planning.planner:CasePlanner.draft
        """
        import test_app_m4_fact_refs as refs

        cited, uncited, _ = self.answers()
        first, provider = self.draft(cited)
        self.assertEqual((len(provider.received), first.citation_reminder, first.uncited), (1, None, ()))
        repaired, provider = self.draft(uncited, cited)
        self.assertEqual(len(provider.received), 2)
        self.assertIn(str(refs.FACT), json.loads(provider.received[1].user)["your_previous_answer_was_refused_because"])
        self.assertEqual((repaired.written_by, repaired.refusals, repaired.uncited), ("planner", (), ()))
        self.assertEqual(repaired.answer, cited, "the stored plan is the answer of the call it cites")
        self.assertIn(str(refs.FACT), repaired.citation_reminder)

    def test_a_missing_citation_parks_no_case(self) -> None:
        """Checks: T-MEM-01, T-PLAN-01

        Targets: desk.planning.planner:CasePlanner.draft
        """
        import test_app_m4_fact_refs as refs

        _, uncited, invalid = self.answers()
        for name, second in (("left out twice", uncited), ("refused", invalid), ("outage", OSError("gone"))):
            with self.subTest(second_answer=name):
                outcome, _ = self.draft(uncited, *[second] * 6)
                self.assertEqual((outcome.written_by, outcome.withheld), ("planner", None))
                self.assertEqual(outcome.answer, uncited)
                self.assertEqual(outcome.uncited, (refs.FACT,))
                self.assertIsNotNone(outcome.model_call_id)
                self.assertGreater(outcome.model_tokens, 0)

    def test_a_refused_first_answer_is_still_a_refused_plan(self) -> None:
        """Checks: T-PLAN-01"""
        _, uncited, invalid = self.answers()
        outcome, _ = self.draft(invalid, uncited)
        self.assertEqual((outcome.written_by, len(outcome.refusals)), ("planner", 1))
        outcome, _ = self.draft(invalid, invalid)
        self.assertEqual(outcome.written_by, "code")


class MergedRuleTests(unittest.TestCase):
    """No database: the rules of memory on the merged planner and payable (ADR 0107)."""

    def context(self, facts: Any) -> Any:
        import test_app_m4_fact_refs as refs

        from desk.agent.services import AgentContext

        context = AgentContext.__new__(AgentContext)
        context._work = {}
        context.remembered = None
        context.precedents = None
        context.source = SimpleNamespace(confirmed_plan_facts=lambda vendor, ids, invoice, on: facts)
        state: Any = {
            "case_id": uuid.uuid4(),
            "vendor_id": NORTH,
            "facts": base.facts_for("V901"),
            "memory_refs": [refs.FACT],
        }
        context.work(state).plan_input = replace(refs.inputs(), recalled_facts=())
        return context, state

    def test_a_remembered_conversion_makes_the_plan_read_the_contracts_unit_terms(self) -> None:
        """Checks: T-MEM-01

        Targets: desk.agent.services:AgentContext.plan_input
        """
        import test_app_m4_fact_refs as refs

        from desk.planning.fact_refs import PlanningFact

        context, state = self.context([PlanningFact(refs.FACT, refs.SOURCE, (1,), 6)])
        self.assertIn(ExceptionCode.UNIT_OF_MEASURE, context.plan_input(state).needs)
        context, state = self.context([PlanningFact(refs.FACT, refs.SOURCE, (), None)])
        self.assertNotIn(ExceptionCode.UNIT_OF_MEASURE, context.plan_input(state).needs)

    def test_a_failing_precedent_read_leaves_them_out_and_says_so(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.agent.services:AgentContext.recalled_precedents
        """
        context, state = self.context([])
        context.guard = mock.Mock()

        def broken(ids: Any, on: Any) -> Any:  # TEST DOUBLE of a failing database
            raise OSError("gone")

        context.precedents = broken
        self.assertEqual(context.recalled_precedents(state), ())
        self.assertIn("OSError", context.guard.call_args.args[-1])

    def test_a_controllers_doubt_offers_the_vendor_and_still_the_terms_that_were_not_read(self) -> None:
        """Checks: T-MEM-01

        Targets: desk.planning.revision:_controller_alternatives
        """
        import test_app_m4_planning as planning

        from desk.planning.revision import Diagnosis, alternatives
        from desk.planning.vocabulary import make_step
        from desk.state import FetchTerms, PlanVersion, Predicate

        def offered(predicate: Any, needs: Any, **diagnosed: Any) -> list[str]:
            fetch = make_step(0, FetchTerms(vendor_id=NORTH, needs=needs))
            plan = PlanVersion(version=1, steps=(fetch,))
            mismatch = planning._mismatch(plan, 0, predicate)
            diagnosis = Diagnosis(asked_by_controller=True, **diagnosed)
            found = alternatives(mismatch, plan, diagnosis)
            return [f"{item.ident}:{item.need.value if item.need else ''}" for item in found]

        unit, price = ExceptionCode.UNIT_OF_MEASURE, ExceptionCode.PRICE_ABOVE_CONTRACT
        cited = Predicate.TERMS_CITED_AND_VERIFIED
        doubted = {"lines_with_remembered_factor": 1}
        after_reading = offered(cited, (price, unit), **doubted)
        self.assertIn("vendor_dispute_unit_conversion:", after_reading)
        self.assertIn("amended_terms:superseding_amendment", after_reading)
        self.assertIn("amended_terms:unit_of_measure", offered(cited, (price,), **doubted))
        self.assertNotIn("vendor_dispute_unit_conversion:", offered(cited, (price, unit)))

    def test_every_read_of_the_plan_is_made_before_a_price_sets_a_remembered_factor_aside(self) -> None:
        """Checks: T-MEM-10

        Targets: desk.agent.services:AgentContext.terms_complete
        """
        from desk.planning.vocabulary import make_step
        from desk.state import FetchTerms, PlanVersion

        unit, price = ExceptionCode.UNIT_OF_MEASURE, ExceptionCode.PRICE_ABOVE_CONTRACT
        steps = tuple(make_step(i, FetchTerms(vendor_id=NORTH, needs=(n,))) for i, n in enumerate((price, unit)))
        context, state = self.context([])
        state["plans"] = [PlanVersion(version=1, steps=steps)]
        reads = context.work(state).reads
        for read, complete in (({}, False), ({(price,): True}, False), ({(price,): True, (unit,): False}, False),
                               ({(price,): True, (unit,): True}, True)):  # fmt: skip
            reads.clear()
            reads.update(read)
            with self.subTest(reads=read):
                self.assertEqual(context.terms_complete(state), complete)

    def test_a_controllers_doubt_counts_a_remembered_factor_as_unknown(self) -> None:
        """Checks: T-MEM-01

        Targets: desk.agent.services:AgentContext.line_counts
        """
        from desk.agent.assess import LineAssessment

        context, state = self.context([])
        line = LineAssessment(1, "2240", mock.Mock(), True, Decimal(12), "memory:f", Decimal(36), Decimal(36))
        ledger = replace(line, factor_source="ledger")
        compared = SimpleNamespace(compare=lambda order: (line, ledger))
        with mock.patch.object(type(context), "rules", return_value=compared):
            self.assertEqual(context.line_counts(state, mock.Mock()), (0, 0))
            self.assertEqual(context.line_counts(state, mock.Mock(), doubt_memory=True), (1, 0))

    def test_the_payable_step_fails_once_for_a_dropped_factor_so_that_the_vendor_can_be_asked(self) -> None:
        """Checks: T-MEM-10

        Targets: desk.agent.dispatcher:AgentDispatcher._registry
        """
        from desk.agent.assess import LineAssessment
        from desk.agent.dispatcher import AgentDispatcher, InvoiceArguments
        from desk.state import DisputeTopic
        from desk.state import ProposedDecision as Decision

        context, state = self.context([])
        dropped = LineAssessment(1, "2240", mock.Mock(), True, memory_dropped=True, memory_dropped_by_price=True)
        assessment = SimpleNamespace(lines=(dropped,), decision=Decision.HOLD, payable_cents=0, code=None)
        compute = AgentDispatcher(context)._registry(state).get("compute_payable")
        on_receipts = replace(dropped, memory_dropped_by_price=False)
        for asked, line, computed in (
            ((), dropped, False),
            ((DisputeTopic.UNIT_CONVERSION,), dropped, True),
            # A drop that the receipts step saw was settled there: the payable does not fail on it again.
            ((), on_receipts, True),
        ):
            assessment.lines = (line,)
            with (
                self.subTest(asked=asked, line=line.memory_dropped_by_price),
                mock.patch.object(type(context), "assessment", return_value=assessment),
                mock.patch.object(type(context), "_asked_topics", return_value=asked),
            ):
                assert compute is not None
                answer: Any = compute.handler(InvoiceArguments(invoice_id=state["case_id"]))
                self.assertEqual(answer.computed, computed)

    def test_a_recheck_reads_the_remembered_conversions_again(self) -> None:
        """Checks: T-MEM-10

        Targets: desk.agent.dispatcher:AgentDispatcher.begin_recheck
        """
        from desk.agent.dispatcher import AgentDispatcher

        context, state = self.context([])
        reads: list[int] = []

        def remembered(ids: Any, on: Any) -> Any:
            reads.append(1)
            return {("lab_supplies", "cs", "ea"): (len(reads), uuid.uuid4())}

        context.remembered = remembered
        context.remembered_conversions(state)
        context.remembered_conversions(state)
        self.assertEqual(len(reads), 1)
        AgentDispatcher(context).begin_recheck(state)
        self.assertEqual(context.remembered_conversions(state)[("lab_supplies", "cs", "ea")][0], 2)

    def test_the_embedding_model_is_loaded_once_and_not_for_one_precedent(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.service:LazyPinnedEmbedder.embed
        """
        import time

        from desk.memory.service import LazyPinnedEmbedder

        loads: list[int] = []

        def load() -> Any:
            loads.append(1)
            time.sleep(0.05)
            return HashingTestEmbedder()

        embedder = LazyPinnedEmbedder()
        with mock.patch("desk.embedding.load_pinned_embedder", load):
            threads = [threading.Thread(target=embedder.embed, args=[["x"]]) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(loads), 1)

    def test_recall_and_the_section_search_share_one_loaded_model(self) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.service:LazyPinnedEmbedder.load, desk.app:database_ports
        """
        from desk import app as desk_app
        from servicekit.settings import Problems

        loads: list[int] = []

        def load() -> Any:
            loads.append(1)
            if len(loads) == 1:
                raise OSError("TEST DOUBLE: the weights are not there yet")
            return HashingTestEmbedder()

        database: Any = mock.Mock()
        ports = desk_app.database_ports(database, {"A4_CASE_WIRING": "agent"}, Problems())
        assert ports.retrieval is not None
        search: Any = ports.retrieval.search
        with mock.patch("desk.embedding.load_pinned_embedder", load):
            self.assertIsNone(search._vectors())
            self.assertIn("unavailable", search.embedder_state, "a load that fails is never shown as ok")
            ports.embedder.embed(["x"])
            found = search._vectors()
        self.assertIs(found, ports.embedder.load())
        self.assertEqual((len(loads), search.embedder_state), (2, "ok"))

    def test_health_says_when_no_memory_is_wired(self) -> None:
        """Checks: T-MEM-02

        Targets: desk.app:memory_state
        """
        from wiring.desk import named

        from desk import app as desk_app

        ledger: Any = mock.Mock()
        for wiring, given, expected in (
            ("agent", ledger, "on"),
            ("agent-no-replan", ledger, "on"),
            ("baseline", ledger, "not wired"),
            ("agent", None, "not wired"),
            (None, ledger, "not wired"),
        ):
            with self.subTest(wiring=wiring):
                ports = desk_app.DeskPorts(wiring=wiring, ledger=given, test_wiring=named(wiring))
                self.assertEqual(desk_app.memory_state(ports), expected)
        # The production wiring, without the test-only package's selection: the agent with memory.
        self.assertEqual(desk_app.memory_state(desk_app.DeskPorts(wiring="agent", ledger=ledger)), "on")


def base_clients() -> Any:
    from contextlib import contextmanager

    from starlette.testclient import TestClient
    from wiring.desk import named

    from app_clients import healthy_network
    from app_doubles import MemorySink, service_env
    from desk import app as desk_app

    @contextmanager
    def clients() -> Any:
        with healthy_network():
            yield lambda ablated: TestClient(
                desk_app.create_app(
                    service_env(),
                    desk_app.DeskPorts(
                        trace_sink=MemorySink(),
                        wiring="agent",
                        ledger=mock.Mock(),
                        test_wiring=named("agent", A4_MEMORY_ABLATION="1" if ablated else ""),
                    ),
                )
            )

    return clients()


if __name__ == "__main__":
    unittest.main()
