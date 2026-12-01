"""The provenance constraints of the trusted memory tables and the trust filter of recall (M8, stage B; ADR 0106), on
the database of tests/test_app_memory.py. The Compose run of T-MEM-08, with gate killed before and after its commit, is
deploy/m8_checks.py.
"""

from __future__ import annotations

import datetime
import unittest
import uuid
from typing import Any

import app_path  # noqa: F401

import test_app_memory as base
import test_app_memory_rules as rules

from desk.memory.proposals import MemoryProposer
from desk.memory.recall import NO_DECISION, MemoryReader
from desk.memory.service import RULE_UNDECIDED, PostgresMemory
from desk.state import ExceptionCode

NORTH, SOUTH = base.NORTH, base.SOUTH
FACT = (
    "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_integer, valid_from, source_decision_id,"
    " case_id) VALUES (%s, %s, 'conversion_lab_supplies_zz_ea', 5, '2026-08-01', %s, %s)"
)
PRECEDENT = (
    "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id, section_id,"
    " version_hash, source_decision_id, case_id) VALUES (%s, %s, 'volume_tier', 'pay_in_part', %s, %s, %s, %s, %s)"
)


class ProvenanceTests(rules.Memory):
    def refused(self, sql: str, params: list[Any]) -> str:
        """The SQLSTATE an insert as gate_rw fails with, at the statement or at its commit."""
        import psycopg

        try:
            with self.roles["gate_rw"].transaction() as connection:
                connection.execute(sql, params)
        except psycopg.Error as error:
            return str(error.sqlstate)
        return "none"

    def decided(self, vendor: uuid.UUID, outcome: str = "approve") -> tuple[Any, uuid.UUID]:
        case = self.open_case(vendor, base.facts_for("V901" if vendor == NORTH else "V902"))
        request, _ = self.file_request(case, MemoryProposer())
        amount = 100 if outcome == "approve_lower" else None
        decision = self.gate().decide(request, outcome, f"controller.{uuid.uuid4().hex[:6]}", amount)
        return case, decision.decision_id

    def counts(self) -> list[int]:
        return [
            self.admin(f"SELECT count(*) AS n FROM memory.{name}")[0]["n"]
            for name in ("vendor_facts", "precedents", "preferences")
        ]

    def test_a_trusted_row_needs_the_approving_decision_of_its_case_vendor_and_transaction(self) -> None:
        """Checks: T-MEM-08"""
        case, decision = self.decided(NORTH)
        other_case, _ = self.decided(NORTH)
        south_case, _ = self.decided(SOUTH)
        before = self.counts()
        document = [base.MASTER_DOC, base.MASTER_PRICES_SECTION, self.hashes[base.MASTER_DOC]]
        references: dict[str, tuple[uuid.UUID, Any, Any]] = {
            "no decision": (NORTH, None, case["case_id"]),
            "no case": (NORTH, decision, None),
            "an unknown decision": (NORTH, uuid.uuid4(), case["case_id"]),
            "a decision of another case": (NORTH, decision, other_case["case_id"]),
            "a decision of another vendor": (SOUTH, decision, south_case["case_id"]),
            "another vendor's row": (SOUTH, decision, case["case_id"]),
            "a decision of an earlier transaction": (NORTH, decision, case["case_id"]),
        }
        for label, (vendor, source, owner) in references.items():
            with self.subTest(reference=label):
                fact = self.refused(FACT, [uuid.uuid4(), vendor, source, owner])
                precedent = self.refused(PRECEDENT, [uuid.uuid4(), vendor, *document, source, owner])
                self.assertEqual((fact[:2], precedent[:2]), ("23", "23"))
        self.assertEqual(self.counts(), before)

    def test_a_row_in_the_transaction_of_a_decision_that_does_not_approve_is_refused(self) -> None:
        """Checks: T-MEM-08"""
        import psycopg

        for outcome, state in (("approve", "none"), ("reject", "23000"), ("approve_lower", "23000")):
            case = self.open_case(NORTH, base.facts_for("V901"))
            request, _ = self.file_request(case, MemoryProposer())
            decision = uuid.uuid4()
            found = "none"
            try:
                with self.roles["gate_rw"].transaction() as connection:
                    connection.execute(
                        "UPDATE cases.approval_requests SET status = 'decided', decided_at = now()"
                        " WHERE request_id = %s",
                        [request],
                    )
                    connection.execute(
                        "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome,"
                        " approved_amount_cents, controller, packet_hash)"
                        " VALUES (%s, %s, %s, %s, %s, %s, 'controller.memory', 'x')",
                        [decision, request, case["case_id"], NORTH, outcome, 5 if outcome == "approve_lower" else None],
                    )
                    sql = FACT.replace("_zz_ea", f"_{outcome.replace('_', '')}_ea")
                    connection.execute(sql, [uuid.uuid4(), NORTH, decision, case["case_id"]])
            except psycopg.Error as error:
                found = str(error.sqlstate)
            with self.subTest(outcome=outcome):
                self.assertEqual(found, state)

    def test_a_preference_names_the_submission_or_decision_of_its_own_transaction(self) -> None:
        """Checks: T-MEM-08, T-MEM-11"""
        case, approved = self.decided(NORTH)
        lower_case, lowered = self.decided(NORTH, "approve_lower")
        before = self.counts()
        form = (
            "INSERT INTO memory.preferences (preference_id, controller, setting_code, value_boolean, source,"
            " source_submission_id, source_decision_id, case_id)"
            " VALUES (%s, 'controller.x', 'show_precedents_in_packet', true, 'gate_form', %s, %s, %s)"
        )
        count = (
            "INSERT INTO memory.preferences (preference_id, controller, setting_code, value_integer, source,"
            " source_submission_id, source_decision_id, case_id)"
            " VALUES (%s, 'controller.x', 'lowered_amount_count', 1, 'computed_from_decisions', %s, %s, %s)"
        )
        for label, sql, values in (
            ("a form setting without a submission", form, [None, None, None]),
            ("a form setting with a decision", form, [None, approved, case["case_id"]]),
            ("a submission that does not exist", form, [uuid.uuid4(), None, None]),
            ("a count without a decision", count, [None, None, None]),
            ("a count on an approval", count, [None, approved, case["case_id"]]),
            ("a count on an earlier decision", count, [None, lowered, lower_case["case_id"]]),
        ):
            with self.subTest(source=label):
                self.assertEqual(self.refused(sql, [uuid.uuid4(), *values])[:2], "23")
        self.assertEqual(self.counts(), before)

    def test_every_trusted_row_of_this_database_names_its_source(self) -> None:
        """Checks: T-MEM-08"""
        self.approve_fact(NORTH, 12, unit="QQ")
        self.decided(NORTH, "approve_lower")
        for table in ("vendor_facts", "precedents"):
            rows = self.admin(
                f"SELECT count(*) AS n, count(d.decision_id) AS decided FROM memory.{table} AS t LEFT JOIN"
                " approvals.decisions AS d ON (d.decision_id, d.case_id, d.vendor_id, d.xact_id) ="
                " (t.source_decision_id, t.case_id, t.vendor_id, t.xact_id) AND d.outcome = 'approve'"
            )
            self.assertEqual(rows[0]["n"], rows[0]["decided"], table)


class TrustFilterTests(rules.Memory):
    def unguarded(self, sql: str, params: list[Any]) -> None:
        """A row past the constraints, as a broken migration or a restored dump could leave one."""
        import psycopg

        with psycopg.connect(self.database.url, autocommit=True) as connection:
            connection.execute("SET session_replication_role = replica")
            connection.execute(sql, params)
            connection.execute("SET session_replication_role = DEFAULT")

    def test_a_row_without_its_decision_is_never_recalled_and_the_filter_says_so(self) -> None:
        """Checks: T-MEM-08, T-ADV-07

        Targets: desk.memory.recall:recall_for, desk.memory.service:PostgresMemory.recall
        """
        good, case_id = self.approve_fact(NORTH, 12, unit="WA")
        forged = uuid.uuid4()
        stamped = "'gate_rw', pg_current_xact_id(), 'forged'"
        fact = (
            "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_integer, valid_from,"
            " source_decision_id, case_id, writer_role, xact_id, writer_revision)"
            f" VALUES (%s, %s, 'conversion_lab_supplies_wa_box', 99, '2026-08-01', %s, %s, {stamped})"
        )
        decision = self.admin("SELECT source_decision_id AS id FROM memory.vendor_facts WHERE fact_id = %s", [good])
        # The decision exists and approves, but it was written in another transaction than the row.
        self.unguarded(fact, [forged, NORTH, decision[0]["id"], case_id])
        state = self.open_case(NORTH, base.facts_for("V901", unit="WA"))
        trace, sink = self.trace()
        memory = PostgresMemory(self.roles["desk_rw"], trace)
        self.assertEqual(memory.recall(state), [good])
        result: Any = getattr(sink.events[0], "result", {})
        self.assertIn({"fact_id": str(forged), "reason": NO_DECISION}, result["facts_left_out"])
        event: Any = sink.events[-1]
        self.assertEqual(
            (event.kind, event.layer.value, event.action.value, event.rule),
            ("guardrail", "memory_writes", "blocked", RULE_UNDECIDED),
        )
        self.assertIn(str(forged), event.detail)
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            by_id = MemoryReader(connection).facts_by_id([forged, good])
        self.assertEqual([item.fact_id for item in by_id], [good], "the payable reads by id through the same filter")

    def test_a_precedent_without_its_decision_is_left_out_of_recall_and_planner(self) -> None:
        """Checks: T-MEM-08, T-MEM-12

        Targets: desk.memory.recall:MemoryReader.planning_precedents
        """
        cited = base.citation(base.MASTER_DOC, base.MASTER_PRICES_SECTION, self.hashes[base.MASTER_DOC])
        source = self.open_case(
            NORTH, base.facts_for("V901"), codes=[ExceptionCode.PRICE_ABOVE_CONTRACT], citations=[cited]
        )
        request, _ = self.file_request(source, MemoryProposer())
        decided = self.gate().decide(request, "approve", "controller.memory")
        good = decided.memory_rows[0].row_id
        forged = uuid.uuid4()
        self.unguarded(
            "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id, section_id,"
            " version_hash, source_decision_id, case_id, writer_role, xact_id, writer_revision) SELECT %s, vendor_id,"
            " 'freight_or_tax_not_billable', decision, document_id, section_id, version_hash, source_decision_id,"
            " case_id, 'gate_rw', pg_current_xact_id(), 'forged' FROM memory.precedents WHERE precedent_id = %s",
            [forged, good],
        )
        found = self.recall(self.open_case(NORTH, base.facts_for("V901", freight=True)))
        self.assertNotIn(forged, found.ids)
        self.assertIn((forged, NO_DECISION), [(item.precedent_id, item.reason) for item in found.left_out])
        trace, _ = self.trace()
        offered = PostgresMemory(self.roles["desk_rw"], trace).planning_precedents(
            [forged, good], datetime.date(2026, 8, 3)
        )
        self.assertEqual([item.precedent_id for item in offered], [good])


if __name__ == "__main__":
    unittest.main()
