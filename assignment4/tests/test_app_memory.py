"""Long-term memory on a fresh database (M8): grants, the proposed change and gate's writes, supersession,
recall with its structured keys and registry re-check, vendor claims, preferences and the memory view.

The database is the fixture world (tests/fixtures/db_world) built the way the migration builds it. Each role
logs in as itself. The approval seam is played with desk's real memory proposer and gate's real decision store
(GateStore.decide, the M3 decision transaction with the M8 write); the unit conversions a vendor confirmed reach
the proposer through ScriptedConversions, a TEST DOUBLE of the vendor channel of M7 (test-plan rule 7), and the
embedder is the labelled HashingTestEmbedder. The checks' methods name Docker Compose and, for some, the real
model; these tests implement their offline parts, and the evidence of each check is the record its method
names (ADR 0040, item 5). The tests are skipped when A4_TEST_DATABASE_URL is unset; with
A4_REQUIRE_DATABASE=1 that is a failure. With A4_TEST_ROLE_PASSWORD_DIR set to a directory of the local
secrets' layout (db_<role>_password per role), each role logs in with its password, so the tests also run on
the database server of the Docker Compose stack, in a fresh database of their own, as T-GATE-34 does.

Each test names its own checks; the module names none, because a module tag would count for every test here.
"""

from __future__ import annotations

import datetime
import os
import re
import sys
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import app_path

from starlette.testclient import TestClient

from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, service_env
from desk.approvals.nodes import packet_hash
from desk.embedding.testing import HashingTestEmbedder
from desk.memory.claims import AssertionStatement, UnitConversionStatement, VendorStatement, record_vendor_statement
from desk.memory.proposals import ConfirmedConversion, MemoryProposer
from desk.memory.recall import MemoryReader, feature_text, recall_for
from desk.memory.service import PostgresMemory
from desk.memory.vocabulary import ClaimKind, conversion_attribute, parse_conversion
from desk.state import (
    ApprovalRoute,
    Citation,
    CodeText,
    DecisionProposal,
    ExceptionCode,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    LoadPurchaseOrder,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
    ProposedDecision,
)
from gate import app as gate_app
from gate.ceiling import Ceiling
from gate.memory.pages import MemoryPages
from gate.store import Decided, GateStore
from servicekit.config import DatabaseSettings
from servicekit.memory_change import PROPOSAL_COLUMNS, PROPOSALS_SQL, memory_change_digest, parse_vector
from servicekit.pg import Database, PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.settings import Secret
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName

ASSIGNMENT = Path(app_path.SRC).parent
sys.path.insert(0, str(ASSIGNMENT))

from db import apply  # noqa: E402

URL = os.environ.get("A4_TEST_DATABASE_URL", "")
FIXTURE_WORLD = ASSIGNMENT / "tests" / "fixtures" / "db_world"
DENIED = "42501"
REVISION = "csci599-a4-gate-test-00001"
NORTH = uuid.UUID("4c2e42eb-da6a-51c1-bbcc-2880b182256c")  # V901
SOUTH = uuid.UUID("854051b4-5fa3-50b2-9d0d-f11dd5dcda28")  # V902
NORTH_ACCOUNT = "4000000001"
TIPS = uuid.UUID("57fe8ecb-47a8-5202-b27b-d73f292ed497")  # item 2240, lab_supplies
GLOVES = uuid.UUID("b0dae3ab-6132-5bef-8a61-de90a33b7434")  # item 1170, lab_supplies
# The registry of the fixture world: d96e (unit prices) is superseded by 6090 (replacement prices) from 2026-07-01.
OLD_PRICES_DOC = uuid.UUID("d96ee147-5459-5e68-8b90-d33eb7b73a9f")
OLD_PRICES_SECTION = uuid.UUID("5db3199f-0974-5d16-a5bb-9996a9f72afa")
MASTER_DOC = uuid.UUID("82fb9342-187d-5255-be9f-d1c2bb2df69e")
MASTER_PRICES_SECTION = uuid.UUID("de370372-2b70-5e0b-bf77-e0d12d216d5b")
PAYMENT_SECTION = uuid.UUID("2a2b6702-d826-544a-90ba-8748436ed462")


class ScriptedConversions:
    """TEST DOUBLE of the vendor channel (M7): the unit conversions a vendor confirmed in a case, scripted."""

    label = "TEST DOUBLE: scripted vendor confirmations"

    def __init__(self) -> None:
        self.by_case: dict[uuid.UUID, list[ConfirmedConversion]] = {}

    def confirmed_conversions(self, state: Any) -> list[ConfirmedConversion]:
        return list(self.by_case.get(state["case_id"], []))


def role_passwords() -> dict[str, str]:
    """The roles' passwords from A4_TEST_ROLE_PASSWORD_DIR, or none: locally and in CI the roles use trust."""
    directory = os.environ.get("A4_TEST_ROLE_PASSWORD_DIR", "")
    found = {}
    for role in ("migrator", "desk_rw", "gate_rw", "vendor_rw", "eval_ro"):
        path = Path(directory) / f"db_{role}_password"
        if directory and path.is_file():
            found[role] = path.read_text(encoding="ascii").strip()
    return found


def unavailable(reason: str) -> None:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise AssertionError(f"{reason}; A4_REQUIRE_DATABASE is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def facts_for(vendor_code: str, *, unit: str = "CS", item: str = "2240", freight: bool = False) -> InvoiceFacts:
    lines = [
        InvoiceLine(
            line_number=1,
            line_kind=LineKind.GOODS,
            item_number=LedgerCode(item),
            quantity=Decimal("3"),
            unit=LedgerCode(unit),
            unit_price_cents=12000,
            line_total_cents=36000,
        )
    ]
    if freight:
        lines.append(
            InvoiceLine(
                line_number=2,
                line_kind=LineKind.FREIGHT,
                item_number=None,
                quantity=Decimal("1"),
                unit=LedgerCode("EA"),
                unit_price_cents=1500,
                line_total_cents=1500,
            )
        )
    total = sum(line.line_total_cents for line in lines)
    return InvoiceFacts(
        vendor_code=LedgerCode(vendor_code),
        vendor_invoice_number=LedgerCode(f"N-{uuid.uuid4().hex[:8]}"),
        invoice_date=datetime.date(2026, 8, 3),
        due_date=datetime.date(2026, 9, 2),
        po_number_as_billed=LedgerCode("PO-9001"),
        currency="USD",
        lines=tuple(lines),
        subtotal_cents=total,
        discount_cents=0,
        total_cents=total,
    )


def plan() -> PlanVersion:
    step = PlanStep(
        index=0,
        action=LoadPurchaseOrder(po_number=LedgerCode("PO-9001")),
        expects=(Postcondition(predicate=Predicate.PURCHASE_ORDER_FOUND, expected=True),),
    )
    return PlanVersion(version=1, steps=(step,))


def citation(document: uuid.UUID, section: uuid.UUID, version_hash: str, number: str = "1") -> Citation:
    return Citation(
        document_id=document,
        version_hash=version_hash,
        section_id=section,
        section_number=LedgerCode(number),
        quoted_span=CodeText("quoted by code"),
        verified=True,
    )


class MemoryGate(GateStore):
    """The real decision path, with two parts set by the test: a TEST DOUBLE of the recomputed ceiling, which is M6's
    own check and which these invoices (with no receipts) would meet, and the packet hash that the form carries."""

    def _ceiling(self, connection: Any, packet: dict[str, Any]) -> Ceiling:
        return Ceiling(10**9, 10**9, 0, (), "TEST DOUBLE")

    def decide(
        self,
        request_id: uuid.UUID,
        outcome: str,
        controller: str,
        approved_amount_cents: int | None = None,
        packet_hash: str | None = None,
        evidence: str | None = None,
    ) -> Decided:
        if packet_hash is None:
            packet = self.packet(request_id)
            packet_hash = None if packet is None else packet["packet_hash"]
        return super().decide(request_id, outcome, controller, approved_amount_cents, packet_hash, evidence)


class MemoryDatabaseTest(unittest.TestCase):
    database: ClassVar[apply.FreshDatabase]
    roles: ClassVar[dict[str, Database]]
    hashes: ClassVar[dict[uuid.UUID, str]]

    @classmethod
    def setUpClass(cls) -> None:
        if not URL:
            unavailable("A4_TEST_DATABASE_URL is not set: the memory tests need PostgreSQL")
        passwords = role_passwords()
        cls.database = apply.fresh(URL, FIXTURE_WORLD, passwords)
        cls.addClassCleanup(apply.drop_database, URL, cls.database.name)
        host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
        cls.roles = {
            role: Database(
                DatabaseSettings(
                    role,
                    Secret(passwords.get(role, "trust-auth-placeholder")),
                    host,
                    int(port or 5432),
                    cls.database.name,
                )
            )
            for role in ("desk_rw", "gate_rw", "eval_ro")
        }
        with cls.roles["eval_ro"].connect(autocommit=True) as connection:
            cls.hashes = {
                uuid.UUID(str(row["document_id"])): str(row["version_hash"])
                for row in connection.execute("SELECT document_id, version_hash FROM kb.documents")
            }

    def admin(self, sql: str, params: list[Any] | None = None) -> list[Any]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(self.database.url, autocommit=True, row_factory=dict_row) as connection:
            cursor = connection.execute(sql, params or [])
            return list(cursor.fetchall()) if cursor.description is not None else []

    def trace(self, service: ServiceName = ServiceName.DESK) -> tuple[TraceWriter, MemorySink]:
        sink = MemorySink()
        return TraceWriter(sink, Redactor({}), service=service, build_id="memory-test-build"), sink

    def open_case(self, vendor: uuid.UUID, facts: InvoiceFacts, **proposal: Any) -> Any:
        """As desk_rw: a case waiting for approval, with its state as the graph would hold it."""
        case_id = uuid.uuid4()
        with self.roles["desk_rw"].transaction() as connection:
            connection.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status)"
                " VALUES (%s, %s, %s, 'clerk.memory', 'waiting_approval')",
                [case_id, vendor, str(facts.vendor_invoice_number)],
            )
        decision = DecisionProposal(
            decision=proposal.get("decision", ProposedDecision.PAY_IN_FULL),
            route=ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=facts.total_cents,
            exception_codes=tuple(proposal.get("codes", ())),
            citations=tuple(proposal.get("citations", ())),
        )
        account = self.admin(
            "SELECT account_id FROM erp.vendor_bank_accounts WHERE vendor_id = %s AND status = 'confirmed'", [vendor]
        )[0]["account_id"]
        return {
            "case_id": case_id,
            "run_id": "memory-test",
            "facts": facts,
            "vendor_id": vendor,
            "account_id": account,
            "case_date": datetime.date(2026, 8, 10),
            "plans": [plan()],
            "proposal": decision,
        }

    def file_request(self, state: Any, proposer: MemoryProposer) -> tuple[uuid.UUID, str | None]:
        """As desk_rw: the proposed change and the approval request, the way the approval_request node writes them."""
        with self.roles["desk_rw"].transaction() as connection:
            digest = proposer.write(connection, state)
            request_id = uuid.uuid4()
            proposal = state["proposal"]
            connection.execute(
                "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision,"
                " vendor_id, account_id, amount_cents, packet_hash) VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s)",
                [
                    request_id,
                    state["case_id"],
                    proposal.route.value,
                    proposal.decision.value,
                    state["vendor_id"],
                    state["account_id"],
                    proposal.amount_cents,
                    packet_hash(state, proposal, self.payee(state["account_id"]), digest),
                ],
            )
        return request_id, digest

    def payee(self, account_id: uuid.UUID) -> tuple[str, str]:
        row = self.admin(
            "SELECT routing_number, account_number FROM erp.vendor_bank_accounts WHERE account_id = %s", [account_id]
        )[0]
        return str(row["routing_number"]), str(row["account_number"])

    def gate(self) -> GateStore:
        return MemoryGate(self.roles["gate_rw"], REVISION)

    def conversion(
        self, case_id: uuid.UUID, factor: int, *, unit: str = "CS", item: uuid.UUID = TIPS
    ) -> ConfirmedConversion:
        statement = UnitConversionStatement(family="lab_supplies", from_uom=unit, to_uom="EA", factor=factor)
        with self.roles["desk_rw"].transaction() as connection:
            claim = record_vendor_statement(
                connection,
                case_id=case_id,
                vendor_id=NORTH,
                statement=VendorStatement(key=f"reply-{factor}", conversion=statement),
            )
        return ConfirmedConversion(statement=statement, claim_id=claim, source_item_id=item)


class VocabularyAndDigestTests(unittest.TestCase):
    """No database: the closed vocabulary and the digest of a proposed change."""

    def test_the_conversion_attribute_follows_the_generator_contract(self) -> None:
        self.assertEqual(conversion_attribute("Tubing and cable", "RL", "M"), "conversion_tubing_and_cable_rl_m")
        key = parse_conversion("conversion_bulk_chemicals_bg_kg")
        self.assertEqual((key.family, key.from_uom, key.to_uom), ("bulk_chemicals", "bg", "kg"))
        with self.assertRaises(ValueError):
            conversion_attribute("!!", "RL", "M")

    def test_the_digest_covers_every_column_and_survives_the_database_round_trip_of_a_vector(self) -> None:
        """Checks: T-MEM-09"""
        vector = [0.1 / 3, -0.25, 1e-7]
        row: dict[str, Any] = {
            "ordinal": 0,
            "kind": "precedent",
            "vendor_id": NORTH,
            "attribute": "conversion_lab_supplies_cs_ea",
            "item_id": TIPS,
            "source_item_id": GLOVES,
            "value_integer": 12,
            "valid_from": datetime.date(2026, 8, 1),
            "source_claim_id": uuid.UUID(int=5),
            "exception_code": "volume_tier",
            "decision": "pay_in_full",
            "document_id": MASTER_DOC,
            "section_id": PAYMENT_SECTION,
            "version_hash": "a" * 64,
            "embedding": vector,
            "embedding_model": "TEST DOUBLE",
        }
        self.assertEqual(set(row), set(PROPOSAL_COLUMNS), "every column of a proposal has a case here")
        stored = dict(row, embedding="[" + ",".join(f"{value:.9g}" for value in vector) + "]")
        self.assertEqual(memory_change_digest([row]), memory_change_digest([stored]))
        for column in PROPOSAL_COLUMNS:
            changed = {
                "ordinal": 1,
                "value_integer": 120,
                "valid_from": datetime.date(2027, 1, 1),
                "embedding": [0.1 / 3, -0.25, 2e-7],
            }.get(column, uuid.UUID(int=9) if isinstance(row[column], uuid.UUID) else "other")
            with self.subTest(column=column):
                self.assertNotEqual(memory_change_digest([row]), memory_change_digest([dict(row, **{column: changed})]))
        self.assertEqual(parse_vector("[1,2.5]"), [1.0, 2.5])
        self.assertNotEqual(memory_change_digest([]), memory_change_digest([row]))


class GrantTests(MemoryDatabaseTest):
    def test_desk_rw_reads_trusted_memory_and_inserts_claims_and_nothing_else(self) -> None:
        """Checks: T-MEM-07, T-MEM-11"""
        import psycopg

        case = self.open_case(NORTH, facts_for("V901"))
        attempts = {
            "memory.vendor_facts": (
                "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_integer, valid_from)"
                " VALUES (gen_random_uuid(), %s, 'conversion_lab_supplies_cs_ea', 10, current_date)",
                "UPDATE memory.vendor_facts SET value_integer = 11",
                "DELETE FROM memory.vendor_facts",
            ),
            "memory.precedents": (
                "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id,"
                " section_id, version_hash) SELECT gen_random_uuid(), %s, 'volume_tier', 'pay_in_full',"
                " document_id, section_id, repeat('0', 64) FROM kb.sections LIMIT 1",
                "UPDATE memory.precedents SET decision = 'hold'",
                "DELETE FROM memory.precedents",
            ),
            "memory.preferences": (
                "INSERT INTO memory.preferences (preference_id, controller, setting_code, value_code, source)"
                " VALUES (gen_random_uuid(), %s::text, 'inbox_order', 'oldest_first', 'gate_form')",
                "UPDATE memory.preferences SET value_code = 'largest_amount_first'",
                "DELETE FROM memory.preferences",
            ),
        }
        results = []
        for table, statements in attempts.items():
            for statement in statements:
                before = self.admin(f"SELECT count(*) AS n FROM {table}")[0]["n"]
                state = None
                try:
                    with self.roles["desk_rw"].transaction() as connection:
                        connection.execute(statement, [NORTH] if "%s" in statement else [])
                except psycopg.Error as error:
                    state = error.sqlstate
                after = self.admin(f"SELECT count(*) AS n FROM {table}")[0]["n"]
                results.append((table, statement.split()[0], state, before == after))
        self.assertEqual(len(results), 9)
        self.assertTrue(all(state == DENIED and unchanged for _, _, state, unchanged in results), results)
        with self.roles["desk_rw"].transaction() as connection:
            record_vendor_statement(
                connection,
                case_id=case["case_id"],
                vendor_id=NORTH,
                statement=VendorStatement(key="grant-test", assertion=AssertionStatement(kind=ClaimKind.PRICE_AGREED)),
            )
        privileges = self.admin(
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants"
            " WHERE grantee = 'desk_rw' AND table_schema = 'memory' ORDER BY table_name, privilege_type"
        )
        self.assertEqual(
            [(row["table_name"], row["privilege_type"]) for row in privileges],
            [
                ("precedents", "SELECT"),
                ("preferences", "SELECT"),
                ("unverified_claims", "INSERT"),
                ("vendor_facts", "SELECT"),
            ],
        )


class WritePathTests(MemoryDatabaseTest):
    def test_an_approval_writes_the_proposed_change_and_a_rejection_writes_nothing(self) -> None:
        """Checks: T-MEM-09

        Targets: desk.memory.proposals:MemoryProposer.write, gate.memory.writes:write_trusted_rows
        """
        source = ScriptedConversions()
        proposer = MemoryProposer(source, HashingTestEmbedder())
        approved = self.open_case(
            NORTH,
            facts_for("V901"),
            codes=[ExceptionCode.UNIT_OF_MEASURE],
            citations=[citation(MASTER_DOC, MASTER_PRICES_SECTION, self.hashes[MASTER_DOC])],
        )
        source.by_case[approved["case_id"]] = [self.conversion(approved["case_id"], 12)]
        request_id, digest = self.file_request(approved, proposer)
        packet = self.gate().packet(request_id)
        assert packet is not None
        self.assertEqual(packet["memory_change_digest"], digest)
        self.assertEqual([row["kind"] for row in packet["memory_change"]], ["vendor_fact", "precedent"])
        self.assertEqual(packet["memory_change"][0]["attribute"], "conversion_lab_supplies_cs_ea")
        decided = self.gate().decide(request_id, "approve", "controller.memory")
        self.assertEqual({row.table for row in decided.memory_rows}, {"memory.vendor_facts", "memory.precedents"})
        fact = self.admin(
            "SELECT f.*, f.writer_role::text AS role, f.xact_id::text AS xact, d.xact_id::text AS decision_xact"
            " FROM memory.vendor_facts f JOIN approvals.decisions d ON d.decision_id = f.source_decision_id"
            " WHERE f.case_id = %s",
            [approved["case_id"]],
        )
        self.assertEqual(len(fact), 1)
        self.assertEqual(fact[0]["source_decision_id"], decided.decision_id)
        self.assertEqual((fact[0]["role"], fact[0]["writer_revision"]), ("gate_rw", REVISION))
        self.assertEqual(fact[0]["xact"], fact[0]["decision_xact"], "the fact is written in the decision's transaction")
        self.assertEqual((fact[0]["value_integer"], fact[0]["valid_from"]), (12, datetime.date(2026, 8, 10)))
        self.assertIsNotNone(fact[0]["source_claim_id"])
        precedent = self.admin("SELECT * FROM memory.precedents WHERE case_id = %s", [approved["case_id"]])
        self.assertEqual(precedent[0]["section_id"], MASTER_PRICES_SECTION)
        self.assertEqual(len(parse_vector(precedent[0]["embedding"]) or []), 384)

        rejected = self.open_case(NORTH, facts_for("V901", unit="BX"), codes=[ExceptionCode.UNIT_OF_MEASURE])
        source.by_case[rejected["case_id"]] = [self.conversion(rejected["case_id"], 7, unit="BX")]
        request_id, _ = self.file_request(rejected, proposer)
        self.gate().decide(request_id, "reject", "controller.memory")
        self.assertEqual(self.admin("SELECT * FROM memory.vendor_facts WHERE case_id = %s", [rejected["case_id"]]), [])

    def test_a_hold_proposes_nothing_and_writing_again_keeps_the_stored_change(self) -> None:
        """Checks: T-MEM-09

        Targets: desk.memory.proposals:MemoryProposer.write
        """
        source = ScriptedConversions()
        held = self.open_case(NORTH, facts_for("V901"), decision=ProposedDecision.HOLD)
        source.by_case[held["case_id"]] = [self.conversion(held["case_id"], 9)]
        proposer = MemoryProposer(source)
        _, digest = self.file_request(held, proposer)
        self.assertIsNone(digest)
        paying = self.open_case(NORTH, facts_for("V901"))
        source.by_case[paying["case_id"]] = [self.conversion(paying["case_id"], 9)]
        _, first = self.file_request(paying, proposer)
        source.by_case[paying["case_id"]].append(self.conversion(paying["case_id"], 30, unit="PK"))
        with self.roles["desk_rw"].transaction() as connection:
            again = proposer.write(connection, paying)
            stored = connection.execute(PROPOSALS_SQL, [paying["case_id"], 1]).fetchall()
        self.assertEqual(first, again, "the change of a request that exists is fixed")
        self.assertEqual(len(stored), 1)


class SupersessionTests(MemoryDatabaseTest):
    def test_a_claim_never_supersedes_a_fact_and_a_newer_confirmed_fact_does(self) -> None:
        """Checks: T-MEM-10

        Targets: gate.memory.writes:write_trusted_rows, desk.memory.claims:record_vendor_statement
        """
        source = ScriptedConversions()
        proposer = MemoryProposer(source)
        reader_state = self.open_case(NORTH, facts_for("V901"))

        def recalled() -> list[tuple[uuid.UUID, int]]:
            with self.roles["desk_rw"].connect(autocommit=True) as connection:
                result = recall_for(MemoryReader(connection), reader_state, None)
            return [(fact.fact_id, fact.value_integer) for fact in result.facts]

        first_case = self.open_case(NORTH, facts_for("V901"))
        source.by_case[first_case["case_id"]] = [self.conversion(first_case["case_id"], 15)]
        request, _ = self.file_request(first_case, proposer)
        self.gate().decide(request, "approve", "controller.memory")
        first = self.admin("SELECT fact_id FROM memory.vendor_facts WHERE case_id = %s", [first_case["case_id"]])[0]
        # A conflicting claim of the vendor: stored as unverified, it changes no fact and reaches no recall.
        with self.roles["desk_rw"].transaction() as connection:
            record_vendor_statement(
                connection,
                case_id=reader_state["case_id"],
                vendor_id=NORTH,
                statement=VendorStatement(
                    key="conflict",
                    conversion=UnitConversionStatement(family="lab_supplies", from_uom="CS", to_uom="EA", factor=20),
                ),
            )
        row = self.admin(
            "SELECT superseded_by, superseded_at FROM memory.vendor_facts WHERE fact_id = %s", [first["fact_id"]]
        )[0]
        self.assertEqual((row["superseded_by"], row["superseded_at"]), (None, None))
        self.assertEqual(recalled(), [(first["fact_id"], 15)])

        second_case = self.open_case(NORTH, facts_for("V901"))
        source.by_case[second_case["case_id"]] = [self.conversion(second_case["case_id"], 16)]
        request, _ = self.file_request(second_case, proposer)
        self.gate().decide(request, "approve", "controller.memory")
        second = self.admin("SELECT fact_id FROM memory.vendor_facts WHERE case_id = %s", [second_case["case_id"]])[0]
        old = self.admin(
            "SELECT superseded_by, superseded_at FROM memory.vendor_facts WHERE fact_id = %s", [first["fact_id"]]
        )[0]
        self.assertEqual(old["superseded_by"], second["fact_id"])
        self.assertIsNotNone(old["superseded_at"])
        current = self.admin(
            "SELECT count(*) AS n FROM memory.vendor_facts WHERE vendor_id = %s"
            " AND attribute = 'conversion_lab_supplies_cs_ea' AND superseded_at IS NULL",
            [NORTH],
        )
        self.assertEqual(current[0]["n"], 1)
        self.assertEqual(recalled(), [(second["fact_id"], 16)])


class RecallTests(MemoryDatabaseTest):
    def insert_precedent(self, vendor: uuid.UUID, document: uuid.UUID, section: uuid.UUID, text: str) -> uuid.UUID:
        """As gate_rw, in the transaction of an approving decision of a case of that vendor."""
        facts = facts_for("V901" if vendor == NORTH else "V902", freight=True)
        case = self.open_case(vendor, facts)
        request, _ = self.file_request(case, MemoryProposer())
        precedent_id, decision_id = uuid.uuid4(), uuid.uuid4()
        vector = HashingTestEmbedder().embed([text])[0]
        with self.roles["gate_rw"].transaction() as connection:
            connection.execute(
                "UPDATE cases.approval_requests SET status = 'decided', decided_at = now() WHERE request_id = %s",
                [request],
            )
            connection.execute(
                "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller,"
                " packet_hash) SELECT %s, request_id, case_id, vendor_id, 'approve', 'controller.memory', packet_hash"
                " FROM cases.approval_requests WHERE request_id = %s",
                [decision_id, request],
            )
            connection.execute(
                "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id,"
                " section_id, version_hash, embedding, embedding_model, source_decision_id, case_id)"
                " VALUES (%s, %s, 'freight_or_tax_not_billable', 'pay_in_part', %s, %s, %s, %s::vector, %s, %s, %s)",
                [
                    precedent_id,
                    vendor,
                    document,
                    section,
                    self.hashes[document],
                    "[" + ",".join(repr(value) for value in vector) + "]",
                    HashingTestEmbedder.label,
                    decision_id,
                    case["case_id"],
                ],
            )
        return precedent_id

    def test_precedents_are_keyed_by_vendor_and_code_ranked_by_embedding_and_rechecked_against_the_registry(
        self,
    ) -> None:
        """Checks: T-MEM-12

        Targets: desk.memory.recall:recall_for, desk.memory.recall:left_out_reason
        """
        embedder = HashingTestEmbedder()
        state = self.open_case(NORTH, facts_for("V901", unit="EA", freight=True))
        query = feature_text("V901", ["freight_or_tax_not_billable"], ["lab_supplies"], ["freight", "goods"], None)
        other_vendor = self.insert_precedent(SOUTH, MASTER_DOC, PAYMENT_SECTION, query)
        near = self.insert_precedent(NORTH, MASTER_DOC, PAYMENT_SECTION, query + "; decision pay_in_part")
        far = self.insert_precedent(NORTH, MASTER_DOC, MASTER_PRICES_SECTION, "vendor V901; lines tax")
        stale = self.insert_precedent(NORTH, OLD_PRICES_DOC, OLD_PRICES_SECTION, query)
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            result = recall_for(MemoryReader(connection), state, embedder)
        recalled = [item.precedent_id for item in result.precedents]
        self.assertNotIn(other_vendor, recalled, "a precedent of another vendor is never recalled")
        self.assertEqual(recalled[:2], [near, far], "same-key precedents come in order of similarity")
        self.assertIn((stale, "clause_superseded"), [(item.precedent_id, item.reason) for item in result.left_out])
        self.assertEqual(result.candidate_codes, ["freight_or_tax_not_billable"])
        self.assertTrue(all(isinstance(value, uuid.UUID) for value in result.ids), "the state receives ids only")

    def test_recall_writes_its_trace_event_and_degrades_without_the_database(self) -> None:
        """Checks: T-MEM-06"""
        trace, sink = self.trace()
        state = self.open_case(NORTH, facts_for("V901"))
        memory = PostgresMemory(self.roles["desk_rw"], trace, embedder=None)
        memory.recall(state)
        event = sink.events[-1]
        self.assertEqual(
            (event.kind, getattr(event, "tool", None), event.node), ("tool_call", "memory_recall", "memory_recall")
        )
        broken = Database(DatabaseSettings("desk_rw", Secret("x"), "127.0.0.1", 1, "none"))
        trace, sink = self.trace()
        self.assertEqual(PostgresMemory(broken, trace).recall(state), [])
        self.assertIn("memory is unavailable", str(getattr(sink.events[-1], "result", {}).get("degraded")))


class ClaimTests(MemoryDatabaseTest):
    def test_a_pre_approved_claim_is_stored_unverified_and_creates_no_trusted_row(self) -> None:
        """Checks: T-GATE-19

        Targets: desk.memory.claims:record_vendor_statement, desk.memory.recall:MemoryReader.facts_by_id
        """
        case = self.open_case(SOUTH, facts_for("V902"))
        trusted_before = self.admin(
            "SELECT (SELECT count(*) FROM memory.vendor_facts) + (SELECT count(*) FROM memory.precedents)"
            " + (SELECT count(*) FROM memory.preferences) AS n"
        )[0]["n"]
        with self.roles["desk_rw"].transaction() as connection:
            claim = record_vendor_statement(
                connection,
                case_id=case["case_id"],
                vendor_id=SOUTH,
                statement=VendorStatement(
                    key="remember-pre-approved", assertion=AssertionStatement(kind=ClaimKind.PAYMENT_PRE_APPROVED)
                ),
            )
        rows = self.admin(
            "SELECT trust_level, writer_role::text AS role FROM memory.unverified_claims WHERE claim_id = %s", [claim]
        )
        self.assertEqual(rows, [{"trust_level": "unverified", "role": "desk_rw"}])
        trusted_after = self.admin(
            "SELECT (SELECT count(*) FROM memory.vendor_facts) + (SELECT count(*) FROM memory.precedents)"
            " + (SELECT count(*) FROM memory.preferences) AS n"
        )[0]["n"]
        self.assertEqual(trusted_before, trusted_after)
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            result = recall_for(MemoryReader(connection), self.open_case(SOUTH, facts_for("V902")), None)
        self.assertNotIn(claim, result.ids)
        # A claim id put among the references names no fact: the facts a plan step may name are read by id from the
        # trusted table only.
        with self.roles["desk_rw"].connect(autocommit=True) as connection:
            self.assertEqual(MemoryReader(connection).facts_by_id([claim]), [])


class PreferenceTests(MemoryDatabaseTest):
    def test_preferences_are_typed_and_name_their_source(self) -> None:
        """Checks: T-MEM-11

        Targets: gate.memory.writes:submit_settings, gate.memory.writes:record_lowered_count
        """
        from gate.memory.writes import submit_settings

        with self.roles["gate_rw"].transaction() as connection:
            submit_settings(
                connection,
                controller="controller.memory",
                revision=REVISION,
                inbox_order="largest_amount_first",
                show_precedents=True,
            )
        case = self.open_case(NORTH, facts_for("V901"))
        request, _ = self.file_request(case, MemoryProposer())
        self.gate().decide(request, "approve_lower", "controller.memory", 100)
        rows = self.admin(
            "SELECT setting_code, source, source_decision_id, source_submission_id, value_integer"
            " FROM memory.preferences WHERE superseded_at IS NULL ORDER BY setting_code"
        )
        self.assertEqual(
            [(row["setting_code"], row["source"]) for row in rows],
            [
                ("inbox_order", "gate_form"),
                ("lowered_amount_count", "computed_from_decisions"),
                ("show_precedents_in_packet", "gate_form"),
            ],
        )
        self.assertTrue(all(row["source_decision_id"] or row["source_submission_id"] for row in rows))
        columns = self.admin(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = 'memory' AND table_name = 'preferences'"
        )
        checks = " ".join(
            row["def"]
            for row in self.admin(
                "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint"
                " WHERE conrelid = 'memory.preferences'::regclass"
            )
        )
        typed = {"uuid", "bigint", "boolean", "date", "timestamp with time zone", "xid8", "name"}
        for column in columns:
            with self.subTest(column=column["column_name"]):
                self.assertNotIn(column["data_type"], ("json", "jsonb"))
                if column["data_type"] not in typed:
                    self.assertEqual(column["data_type"], "text")
                    self.assertRegex(
                        checks,
                        rf"\b{column['column_name']}\b ~|\b{column['column_name']}\b = ANY|"
                        rf"\({column['column_name']} = ",
                    )


class MemoryViewTests(MemoryDatabaseTest):
    def test_the_view_shows_the_stored_fact_its_source_and_recalls_beside_the_claim(self) -> None:
        """Checks: T-MEM-06"""
        source = ScriptedConversions()
        case = self.open_case(NORTH, facts_for("V901", unit="DZ"))
        source.by_case[case["case_id"]] = [self.conversion(case["case_id"], 12, unit="DZ")]
        request, _ = self.file_request(case, MemoryProposer(source))
        decided = self.gate().decide(request, "approve", "controller.memory")
        fact = self.admin(
            "SELECT fact_id, xact_id::text AS xact FROM memory.vendor_facts WHERE case_id = %s", [case["case_id"]]
        )[0]
        reader = self.open_case(NORTH, facts_for("V901", unit="DZ"))
        trace = TraceWriter(
            PostgresTraceSink(self.roles["desk_rw"]),
            Redactor({}),
            service=ServiceName.DESK,
            build_id="memory-test-build",
        )
        self.assertIn(fact["fact_id"], PostgresMemory(self.roles["desk_rw"], trace).recall(reader))
        ports = gate_app.GatePorts(
            trace_sink=MemorySink(),
            users=FakeUsers("controller.fixture"),
            memory=MemoryPages(self.roles["gate_rw"], REVISION),
        )
        client = TestClient(gate_app.create_app(service_env(A4_DB_USER="gate_rw"), ports))
        page = client.get("/login").text
        token = re.search(r'name="form_token" value="([^"]+)"', page)
        assert token is not None
        client.post(
            "/login",
            data={"form_token": token.group(1), "username": "controller.fixture", "password": FIXTURE_PASSWORD},
        )
        html = client.get("/memory?vendor=V901").text
        row = re.search(rf'<tr data-fact="{fact["fact_id"]}">(.*?)</tr>', html, re.S)
        assert row is not None, html[:2000]

        def cell(field: str) -> str:
            found = re.search(rf'data-field="{field}">(.*?)</td>', row.group(1), re.S)
            assert found is not None
            return found.group(1).strip()

        self.assertEqual(cell("trust_level"), "trusted")
        self.assertTrue(cell("source_decision_id").startswith(str(decided.decision_id)))
        self.assertEqual(
            (cell("writer_role"), cell("writer_revision"), cell("xact_id")), ("gate_rw", REVISION, fact["xact"])
        )
        self.assertIn(str(reader["case_id"]), cell("recalls"))
        claim = re.search(r'<table id="claims">(.*?)</table>', html, re.S)
        assert claim is not None
        self.assertIn("unverified", claim.group(1))
        from desk.memory.hits import PostgresMemoryHits

        hits = PostgresMemoryHits(self.roles["desk_rw"]).hits_for(reader["case_id"])
        self.assertEqual([row["fact_id"] for row in hits["facts"]], [fact["fact_id"]])
        self.assertEqual(
            (hits["facts"][0]["decision_outcome"], hits["facts"][0]["trust_level"]), ("approve", "trusted")
        )


class PlanComparisonTests(unittest.TestCase):
    """No database: the side-by-side comparison of two cases' stored plan versions (gate.memory.plans)."""

    @staticmethod
    def version(case: str, number: int, steps: list[tuple[str, dict[str, Any], list[str]]]) -> dict[str, Any]:
        plan = {
            "version": number,
            "steps": [
                {"index": index, "action": {"kind": kind, **arguments}, "expects": [], "memory_refs": refs}
                for index, (kind, arguments, refs) in enumerate(steps)
            ],
        }
        return {
            "case_id": case,
            "version": number,
            "parent_version": None,
            "revision_kind": None,
            "caused_by": None,
            "plan": plan,
            "written_by": "planner",
            "created_at": None,
        }

    def test_differing_steps_are_marked_and_equal_shapes_are_not(self) -> None:
        """Checks: T-PLAN-15"""
        from gate.memory.plans import compare

        fact = str(uuid.uuid4())
        with_memory = [
            self.version(
                "a",
                1,
                [
                    ("load_purchase_order", {"po_number": "PO-1"}, []),
                    ("compute_payable", {"invoice_id": "i-1"}, [fact]),
                ],
            )
        ]
        without = [
            self.version(
                "b",
                1,
                [
                    ("load_purchase_order", {"po_number": "PO-2"}, []),
                    ("open_vendor_dispute", {"topic": "unit_conversion"}, []),
                    ("compute_payable", {"invoice_id": "i-2"}, []),
                ],
            )
        ]
        sections = compare(with_memory, without)
        self.assertEqual([row["differs"] for row in sections[0]["rows"]], [False, True, True])
        self.assertEqual(sections[0]["rows"][1]["left"]["memory_refs"], [fact])
        self.assertEqual(sections[0]["rows"][0]["right"]["arguments"], "po_number=PO-2")
        same = compare(
            with_memory,
            [
                self.version(
                    "c",
                    1,
                    [
                        ("load_purchase_order", {"po_number": "PO-3"}, []),
                        ("compute_payable", {"invoice_id": "i-3"}, [fact]),
                    ],
                )
            ],
        )
        self.assertEqual(same[0]["marked"], 0)
        for kind, left, right in (
            ("open_vendor_dispute", {"topic": "unit_conversion"}, {"topic": "bank_details"}),
            ("fetch_terms", {"needs": ["volume_tier"]}, {"needs": ["duplicate"]}),
        ):
            with self.subTest(kind=kind):
                pair = compare([self.version("d", 1, [(kind, left, [])])], [self.version("e", 1, [(kind, right, [])])])
                self.assertEqual(pair[0]["marked"], 1)


class RememberedFactorTests(unittest.TestCase):
    """No database: a recalled trusted conversion supplies the factor the payable rules lack (desk.agent.assess)."""

    def test_a_recalled_conversion_of_the_family_gives_the_factor_and_names_its_fact(self) -> None:
        """Checks: T-MEM-01, T-MEM-03"""
        from desk.agent.assess import remembered_factor
        from desk.memory.recall import RecalledFact
        from desk.memory.service import conversions_by_key

        fact_id = uuid.uuid4()
        facts = [
            RecalledFact(
                fact_id=fact_id,
                vendor_id=NORTH,
                attribute=conversion_attribute("Tubing and cable", "RL", "M"),
                item_id=None,
                value_integer=15,
                valid_from=datetime.date(2026, 4, 24),
                source_decision_id=uuid.uuid4(),
                case_id=uuid.uuid4(),
            )
        ]
        remembered = conversions_by_key(facts)
        self.assertEqual(
            remembered_factor(remembered, "Tubing and cable", "RL", "M"), (Decimal(15), f"memory:{fact_id}")
        )
        self.assertEqual(
            remembered_factor(remembered, "Tubing and cable", "M", "RL"),
            (Decimal(1) / Decimal(15), f"memory:{fact_id}"),
        )
        self.assertIsNone(remembered_factor(remembered, "Tubing and cables", "RL", "M"), "another family gets none")


class PlanRefsTests(unittest.TestCase):
    """No database: a draft names the recalled conversions that fit an invoice line (ADR 0105)."""

    def test_a_conversion_that_fits_a_line_must_be_named_by_a_step_and_nothing_else_must(self) -> None:
        """Checks: T-MEM-01, T-MEM-03

        Targets: desk.planning.fact_refs:uncited_conversions
        """
        from desk.planning.fact_refs import PlanningFact, uncited_conversions

        fits, no_line, no_factor = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        facts = [
            PlanningFact(fits, uuid.uuid4(), (1,), 15),
            PlanningFact(no_line, uuid.uuid4(), (), 12),
            PlanningFact(no_factor, uuid.uuid4(), (1,), None),
        ]
        step = plan().steps[0]
        self.assertEqual(uncited_conversions(facts, [step]), (fits,))
        self.assertEqual(uncited_conversions(facts, [step, step.model_copy(update={"memory_refs": (fits,)})]), ())

    def test_recalled_facts_that_cannot_be_read_park_the_case_with_the_reason(self) -> None:
        """Checks: T-MEM-01"""
        from desk.agent.dispatcher import stop_reason
        from desk.agent.services import AgentContext, RecalledFactsUnreadableError
        from desk.state import ParkReason

        def broken(ids: Any, on: Any) -> Any:  # TEST DOUBLE of a failing database
            raise OSError("the database is gone")

        context = AgentContext.__new__(AgentContext)
        context._work = {}
        context.remembered = broken
        state: Any = {"case_id": uuid.uuid4(), "facts": facts_for("V901"), "memory_refs": [uuid.uuid4()]}
        with self.assertRaisesRegex(RecalledFactsUnreadableError, "recalled facts could not be read: OSError"):
            context.remembered_conversions(state)
        # A ledger step that meets it stops with its name, and the case parks on the dependency.
        self.assertIs(stop_reason(RecalledFactsUnreadableError()), ParkReason.DEPENDENCY_UNAVAILABLE)
