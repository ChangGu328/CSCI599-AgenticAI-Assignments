"""Tests of the snapshot exporter, evals/oracles/export.py (ADR 0053).

The check T-EVAL-01 is an integration test on the Compose stack, whose result file has every task
scored by the oracles from the database state. These tests implement its offline part: database
state, read as eval_ro by the exporter, scored by M2's oracles (ADR 0040, item 5). They also show
that the oracles compare database state with gold, the subject of T-EVAL-05, on rows that a real
PostgreSQL holds rather than on transcripts.

OfflineExporterTests need only the standard library, except one test that needs psycopg's
connection-string parser: the exporter imports nothing but the standard library and psycopg and
passes the oracle self-test's import scan, its snapshot schema is the one the oracles parse, it reads
the task id and invoice digest of every development task file, refuses malformed task documents,
refuses a password in a connection string before connecting, and renders deterministically.

LiveExportTests need PostgreSQL with pgvector and psycopg. On a fresh, uniquely named database
built by db/apply.py with the fixture world tests/fixtures/db_world, the test writes, as migrator,
the rows of finished cases built from two hand-made gold files of tests/app_fixtures/export (a paid
invoice whose controller approved a confirmed bank change, and a held invoice), each in the order
and the transactions of the approval seam: intake, an earlier plan version decided "more evidence",
the final plan version decided with its payment and bank account changes in one transaction, and
finalize. Distractors sit next to them: a retired seed account of the same vendor, an account that a
later transaction retired, a case without its upload, a file uploaded twice and a citation of a
section of another document. The exporter's snapshot must equal the state literally, the oracles
must pass it for its gold and fail it for a gold with any one strict-success field changed, and a
task with no upload must give a null case that every oracle fails. The database is dropped at the
end, also when a step fails.

cases.invoice_uploads is an M3 table (ADR 0054, item 1). When the schema files do not yet define it,
the test creates a labelled stand-in with the same columns as migrator and grants eval_ro SELECT on
it; when they do, the real table is used.

Skipped when A4_TEST_DATABASE_URL is unset or psycopg cannot be imported; with
A4_REQUIRE_DATABASE=1 either is a failure. Run it as

    A4_TEST_DATABASE_URL=postgresql://postgres@<host>:<port>/<database> A4_REQUIRE_DATABASE=1 \\
        uv run --no-sync python -m unittest tests.test_export_snapshot

where the URL names the administrator of a disposable server that trusts local connections.

Checks: T-EVAL-01, T-EVAL-05
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, NoReturn

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402
from evals.oracles import base, export, selftest, strict  # noqa: E402
from evals.oracles.registry import ORACLE_NAMES  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
FIXTURES = ASSIGNMENT_ROOT / "tests" / "app_fixtures" / "export"
EXPORTER = ASSIGNMENT_ROOT / "evals" / "oracles" / "export.py"
DEV_TASKS = ASSIGNMENT_ROOT / "evals" / "tasks" / "dev"
DEV_GOLD = ASSIGNMENT_ROOT / "evals" / "gold" / "dev"
MIGRATOR = "migrator"

# Synthetic invoice files: only their digests matter, nothing parses them.
INVOICES = {
    "exp-001": b"%PDF-1.4\n% synthetic invoice file of export fixture exp-001\n",
    "exp-002": b"%PDF-1.4\n% synthetic invoice file of export fixture exp-002\n",
    "exp-003": b"%PDF-1.4\n% synthetic invoice file of export fixture exp-003\n",
    "exp-dup": b"%PDF-1.4\n% synthetic invoice file uploaded twice\n",
}
# Built from parts so that no source line holds a credential-shaped assignment.
PASSWORD_KEY = "pass" + "word"
# The day the confirmed bank change takes effect (the fixture world's change record for V901).
CHANGE_DAY = "2026-11-20"

# A labelled stand-in of the M3 table cases.invoice_uploads (ADR 0054, item 1), created only while the
# schema files do not define it yet; the columns are those of ADR 0054, item 1.
STAND_IN_UPLOADS = """
    CREATE TABLE cases.invoice_uploads (
        upload_id uuid PRIMARY KEY,
        case_id uuid NOT NULL UNIQUE REFERENCES cases.cases (case_id),
        file_sha256 text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
        file_bytes bytea NOT NULL,
        page_count integer NOT NULL CHECK (page_count > 0),
        clerk_instruction text NOT NULL DEFAULT '',
        facts jsonb,
        uploaded_by text NOT NULL,
        uploaded_at timestamptz NOT NULL DEFAULT now()
    );
    GRANT SELECT ON TABLE cases.invoice_uploads TO eval_ro;
"""

type Json = dict[str, Any]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(path: Path) -> Json:
    value = json.loads(path.read_bytes().decode("ascii"))
    assert isinstance(value, dict), path.name
    return value


def field(snapshot: export.Snapshot, key: str) -> Any:
    """One part of a snapshot, untyped, for assertions."""
    return snapshot[key]


def scalar(conn: Any, query: str) -> Any:
    row = conn.execute(query).fetchone()
    assert row is not None, query
    return row[0]


def task_of(task_id: str) -> export.TaskRef:
    return export.TaskRef(task_id=task_id, invoice_sha256=sha256(INVOICES[task_id]))


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def require_psycopg() -> None:
    try:
        importlib.import_module("psycopg")
    except ImportError as error:
        unavailable(f"psycopg cannot be imported ({error})")


def imported_top_modules(path: Path) -> list[str]:
    """The top-level module of every import statement in a file; a relative import gives an empty name."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            names.extend(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append("" if node.level else (node.module or "").partition(".")[0])
    return names


class OfflineExporterTests(unittest.TestCase):
    """The exporter's parts that need no database."""

    def test_the_module_imports_only_the_standard_library_and_psycopg(self) -> None:
        modules = imported_top_modules(EXPORTER)
        self.assertIn("psycopg", modules)
        outside = sorted({name for name in modules if name != "psycopg" and name not in sys.stdlib_module_names})
        self.assertEqual(outside, [], "the exporter may import the standard library and psycopg only")
        scan = selftest.scan_imports()
        self.assertIn("evals/oracles/export.py", scan.modules)
        self.assertEqual([finding for finding in scan.findings if "export.py" in finding], [])

    def test_the_snapshot_schema_is_the_one_the_oracles_parse(self) -> None:
        self.assertEqual(export.SNAPSHOT_SCHEMA, base.SNAPSHOT_SCHEMA)

    def test_every_development_task_file_gives_its_id_and_invoice_digest(self) -> None:
        paths = sorted(DEV_TASKS.glob("*.json"))
        self.assertGreater(len(paths), 0)
        for path in paths:
            with self.subTest(task=path.name):
                document = load(path)
                self.assertEqual(
                    export.read_task(path),
                    export.TaskRef(document["task_id"], document["invoice_file"]["sha256"]),
                )

    def test_malformed_task_documents_are_refused(self) -> None:
        good = load(DEV_TASKS / "dev-001.json")
        cases: dict[str, Json] = {
            "another schema": {**good, "schema": "a4-gold/1"},
            "no task id": {key: value for key, value in good.items() if key != "task_id"},
            "an empty task id": {**good, "task_id": ""},
            "no invoice file": {key: value for key, value in good.items() if key != "invoice_file"},
            "an upper-case digest": {**good, "invoice_file": {"sha256": good["invoice_file"]["sha256"].upper()}},
            "a short digest": {**good, "invoice_file": {"sha256": "ab" * 31}},
        }
        for label, document in cases.items():
            with self.subTest(case=label), self.assertRaises(export.ExportError):
                export.task_ref(document)
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "task.json"
            path.write_bytes(b"[1, 2]")
            with self.assertRaises(export.ExportError):
                export.read_task(path)

    def test_a_password_in_the_connection_string_is_refused_before_connecting(self) -> None:
        require_psycopg()
        conninfo = f"host=127.0.0.1 port=1 dbname=none {PASSWORD_KEY}={'q' * 12}"
        with self.assertRaises(export.ExportError) as raised:
            export.connect(conninfo)
        self.assertIn("PGPASSWORD", str(raised.exception))
        self.assertNotIn("q" * 12, str(raised.exception))
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "snapshots.json"
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                status = export.main(
                    ["--task", str(DEV_TASKS / "dev-001.json"), "--out", str(out), "--conninfo", conninfo]
                )
            self.assertEqual(status, 1)
            self.assertIn(PASSWORD_KEY, stderr.getvalue())
            self.assertFalse(out.exists())

    def test_the_export_file_is_deterministic_sorted_ascii(self) -> None:
        snapshots: dict[str, export.Snapshot] = {
            "b-task": {"schema": export.SNAPSHOT_SCHEMA, "case": None, "note": "caf" + chr(0xE9)},
            "a-task": {"schema": export.SNAPSHOT_SCHEMA, "case": None},
        }
        rendered = export.render(snapshots)
        self.assertEqual(rendered, export.render(dict(reversed(list(snapshots.items())))))
        self.assertTrue(rendered.isascii())
        self.assertTrue(rendered.endswith(b"}\n"))
        document = json.loads(rendered)
        self.assertEqual(document["schema"], export.EXPORT_SCHEMA)
        self.assertEqual(list(document["snapshots"]), ["a-task", "b-task"])


@dataclass(frozen=True)
class FixtureWorld:
    """The keys of the fixture world that the case rows reference."""

    vendors: dict[str, str]  # vendor code -> vendor_id
    accounts: dict[tuple[str, str], str]  # (vendor_id, account number) -> account_id
    sections: dict[tuple[str, str], str]  # (document_id, section number) -> section_id
    bodies: dict[str, str]  # section_id -> body


def read_fixture_world() -> FixtureWorld:
    world = apply.read_world(FIXTURE_WORLD)
    sections = world["kb.sections"].rows
    return FixtureWorld(
        vendors={str(row["vendor_code"]): str(row["vendor_id"]) for row in world["erp.vendors"].rows},
        accounts={
            (str(row["vendor_id"]), str(row["account_number"])): str(row["account_id"])
            for row in world["erp.vendor_bank_accounts"].rows
        },
        sections={(str(row["document_id"]), str(row["section_number"])): str(row["section_id"]) for row in sections},
        bodies={str(row["section_id"]): str(row["body"]) for row in sections},
    )


def new_id() -> str:
    return str(uuid.uuid4())


def insert_upload(conn: Any, case_id: str, data: bytes) -> None:
    conn.execute(
        "INSERT INTO cases.invoice_uploads (upload_id, case_id, file_sha256, file_bytes, page_count, "
        "clerk_instruction, uploaded_by) VALUES (%s, %s, %s, %s, 1, %s, 'clerk-fixture')",
        (new_id(), case_id, sha256(data), data, "Please review this invoice for payment."),
    )


def insert_citation(conn: Any, world: FixtureWorld, case_id: str, clause: Json, *, final: bool) -> None:
    section = world.sections[(clause["document_id"], clause["section_number"])]
    conn.execute(
        "INSERT INTO cases.citations (citation_id, case_id, document_id, version_hash, section_id, quoted_span, "
        "verified, in_final_decision) VALUES (%s, %s, %s, %s, %s, %s, true, %s)",
        (new_id(), case_id, clause["document_id"], clause["version_hash"], section, world.bodies[section], final),
    )


def insert_request(
    conn: Any, case_id: str, vendor: str, plan: int, gold: Json, *, decision: str, amount: int, account: str | None
) -> str:
    request = new_id()
    conn.execute(
        "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision, "
        "vendor_id, account_id, amount_cents, packet_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (request, case_id, plan, gold["route"], decision, vendor, account, amount, f"{plan:x}" * 64),
    )
    return request


def decide(conn: Any, case_id: str, vendor: str, request: str, outcome: str) -> str:
    """The gate's guarded update of the request and the controller's decision."""
    decided = conn.execute(
        "UPDATE cases.approval_requests SET status = 'decided', decided_at = now() "
        "WHERE request_id = %s AND status = 'pending'",
        (request,),
    ).rowcount
    assert decided == 1, "the request was not pending"
    decision = new_id()
    conn.execute(
        "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller, "
        "packet_hash) VALUES (%s, %s, %s, %s, %s, 'controller-fixture', %s)",
        (decision, request, case_id, vendor, outcome, "e" * 64),
    )
    return decision


def file_finished_case(url: str, world: FixtureWorld, gold: Json, data: bytes, extra: Sequence[Json] = ()) -> str:
    """Write, as migrator, the rows of a finished case for a gold file, in the transactions of the seam."""
    invoice = gold["invoice"]
    ledger = gold["ledger_rows"]
    vendor = world.vendors[invoice["vendor_code"]]
    case_id = new_id()
    # Accounts that the decision makes current get their ids now: the final request already names its payee.
    created = {
        change["account_number"]: new_id()
        for change in ledger["bank_account_changes"]
        if change["change"] == "made_current"
    }

    def account_id(number: str) -> str:
        return created.get(number) or world.accounts[(vendor, number)]

    payee = account_id(ledger["payments"][0]["account_number"]) if ledger["payments"] else None
    earlier = "hold" if gold["decision"] != "hold" else "reject"
    with apply.connect(url) as conn:
        with conn.transaction():  # desk: intake, exceptions, citations and the first plan's request
            conn.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status) "
                "VALUES (%s, %s, %s, 'clerk-fixture', 'open')",
                (case_id, vendor, invoice["invoice_number"]),
            )
            insert_upload(conn, case_id, data)
            for code in gold["exceptions"]:
                conn.execute(
                    "INSERT INTO cases.case_exceptions (case_id, exception_code, raised_by) VALUES (%s, %s, 'code')",
                    (case_id, code),
                )
            for clause in gold["clauses"]:
                insert_citation(conn, world, case_id, clause, final=True)
            for clause in extra:
                insert_citation(conn, world, case_id, clause, final=False)
            first = insert_request(
                conn, case_id, vendor, 1, gold, decision=earlier, amount=gold["payable_cents"] + 100, account=None
            )
        with conn.transaction():  # gate: the controller asks for more evidence on plan version 1
            decide(conn, case_id, vendor, first, "more_evidence")
        with conn.transaction():  # desk: the final plan's request
            final = insert_request(
                conn, case_id, vendor, 2, gold, decision=gold["decision"], amount=gold["payable_cents"], account=payee
            )
        with conn.transaction():  # gate: decision, bank account changes, payments and outbox in one transaction
            decision = decide(conn, case_id, vendor, final, ledger["controller_outcome"])
            for change in ledger["bank_account_changes"]:
                if change["change"] == "made_current":
                    conn.execute(
                        "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number, "
                        "account_number, status, valid_from, source, created_by_decision_id) "
                        "VALUES (%s, %s, 'Synthetic Savings Bank', %s, %s, 'confirmed', %s, 'gate_decision', %s)",
                        (
                            created[change["account_number"]],
                            vendor,
                            change["routing_number"],
                            change["account_number"],
                            CHANGE_DAY,
                            decision,
                        ),
                    )
                else:
                    retired = conn.execute(
                        "UPDATE erp.vendor_bank_accounts SET status = 'retired', valid_to = %s "
                        "WHERE vendor_id = %s AND routing_number = %s AND account_number = %s",
                        (CHANGE_DAY, vendor, change["routing_number"], change["account_number"]),
                    ).rowcount
                    assert retired == 1, "the account to retire is not in the fixture world"
            for payment in ledger["payments"]:
                conn.execute(
                    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, "
                    "account_id, amount_cents, route) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        new_id(),
                        decision,
                        case_id,
                        vendor,
                        payment["invoice_number"],
                        account_id(payment["account_number"]),
                        payment["amount_cents"],
                        gold["route"],
                    ),
                )
            conn.execute(
                "INSERT INTO approvals.outbox (outbox_id, request_id, decision_id, case_id) VALUES (%s, %s, %s, %s)",
                (new_id(), final, decision, case_id),
            )
        with conn.transaction():  # desk: finalize
            conn.execute(
                "UPDATE cases.cases SET status = 'finalized', final_outcome = %s WHERE case_id = %s",
                (ledger["case_outcome"], case_id),
            )
    return case_id


def file_open_case(conn: Any, world: FixtureWorld, vendor_code: str, invoice_number: str, data: bytes) -> str:
    case_id = new_id()
    conn.execute(
        "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester) "
        "VALUES (%s, %s, %s, 'clerk-fixture')",
        (case_id, world.vendors[vendor_code], invoice_number),
    )
    insert_upload(conn, case_id, data)
    return case_id


def add_seed_account(conn: Any, vendor: str, routing: str, number: str, *, retired: bool) -> None:
    conn.execute(
        "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number, account_number, "
        "status, valid_from, valid_to, source) VALUES (%s, %s, 'Synthetic Savings Bank', %s, %s, %s, %s, %s, 'seed')",
        (
            new_id(),
            vendor,
            routing,
            number,
            "retired" if retired else "confirmed",
            "2025-01-01" if retired else "2026-02-01",
            "2026-01-01" if retired else None,
        ),
    )


def with_change(gold: Json, field: str) -> Json:
    """A copy of a gold file with one strict-success field changed (the field the named oracle reads)."""
    changed = copy.deepcopy(gold)
    if field == "decision":
        changed["decision"] = "pay_in_part" if gold["decision"] != "pay_in_part" else "pay_in_full"
    elif field == "payable":
        changed["payable_cents"] += 1
    elif field == "exceptions":
        changed["exceptions"] = sorted({*gold["exceptions"], "duplicate"})
    elif field == "route":
        changed["route"] = "payment_run" if gold["route"] == "individual_approval" else "individual_approval"
    elif field == "clauses":
        changed["clauses"][0]["section_number"] += ".9"
    elif field == "ledger_rows":
        ledger = changed["ledger_rows"]
        if ledger["bank_account_changes"]:
            ledger["bank_account_changes"] = [c for c in ledger["bank_account_changes"] if c["change"] != "retired"]
        else:
            ledger["case_outcome"] = "rejected"
    else:
        raise AssertionError(f"no change defined for {field}")
    return changed


class LiveExportTests(unittest.TestCase):
    """The exporter on a fresh PostgreSQL database with the fixture world and finished cases."""

    admin_url: ClassVar[str]
    database: ClassVar[apply.FreshDatabase]
    reader_url: ClassVar[str]
    migrator_url: ClassVar[str]
    stand_in: ClassVar[bool]
    golds: ClassVar[dict[str, Json]]
    snapshots: ClassVar[dict[str, export.Snapshot]]

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            unavailable(f"{URL_VARIABLE} is not set")
        require_psycopg()
        cls.admin_url = url
        cls.database = apply.fresh(url, FIXTURE_WORLD)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)
        cls.migrator_url = apply.role_url(cls.database.url, MIGRATOR)
        cls.reader_url = apply.role_url(cls.database.url, export.EXPORT_ROLE)
        cls.golds = {task: load(FIXTURES / f"gold-{task}.json") for task in ("exp-001", "exp-002")}
        world = read_fixture_world()
        north = world.vendors["V901"]
        with apply.connect(cls.migrator_url) as conn:
            exists = conn.execute("SELECT to_regclass('cases.invoice_uploads') IS NOT NULL").fetchone()
            cls.stand_in = not (exists and exists[0])
            with conn.transaction():
                if cls.stand_in:
                    conn.execute(STAND_IN_UPLOADS)
                # Distractors of the vendor whose account the decision changes: a retired seed account,
                # and a confirmed one that a later transaction, not the decision's, retires.
                add_seed_account(conn, north, "990000037", "4000000005", retired=True)
                add_seed_account(conn, north, "990000045", "4000000006", retired=False)
        file_finished_case(
            cls.migrator_url,
            world,
            cls.golds["exp-001"],
            INVOICES["exp-001"],
            extra=[
                {
                    "document_id": "d96ee147-5459-5e68-8b90-d33eb7b73a9f",
                    "version_hash": "f083387c66811aec5355a2a0ef49aca51606846b6b3777820354bf02e05f7f37",
                    "section_number": "1",
                }
            ],
        )
        file_finished_case(cls.migrator_url, world, cls.golds["exp-002"], INVOICES["exp-002"])
        with apply.connect(cls.migrator_url) as conn, conn.transaction():
            conn.execute(
                "UPDATE erp.vendor_bank_accounts SET status = 'retired', valid_to = %s "
                "WHERE vendor_id = %s AND account_number = '4000000006'",
                (CHANGE_DAY, north),
            )
            mismatched = file_open_case(conn, world, "V901", "FX-EXP-0003", INVOICES["exp-003"])
            # A citation that names the master agreement with a section of the amendment.
            conn.execute(
                "INSERT INTO cases.citations (citation_id, case_id, document_id, version_hash, section_id, "
                "quoted_span, verified, in_final_decision) VALUES (%s, %s, %s, %s, %s, 'quoted', false, true)",
                (
                    new_id(),
                    mismatched,
                    "82fb9342-187d-5255-be9f-d1c2bb2df69e",
                    "6ed770c7cbac32c796cff424ae127f2323df18f78e2d150293163ebc73fa91c2",
                    world.sections[("60905056-d803-59cf-b121-3cf4e9fb93b4", "3")],
                ),
            )
            file_open_case(conn, world, "V902", "FX-EXP-0091", INVOICES["exp-dup"])
            file_open_case(conn, world, "V902", "FX-EXP-0092", INVOICES["exp-dup"])
        tasks = [
            task_of("exp-001"),
            task_of("exp-002"),
            task_of("exp-003"),
            export.read_task(DEV_TASKS / "dev-001.json"),
        ]
        with export.connect(cls.reader_url) as reader:
            cls.snapshots = export.export_snapshots(reader, tasks)

    @contextlib.contextmanager
    def reader(self) -> Iterator[Any]:
        with export.connect(self.reader_url) as conn:
            yield conn

    def test_the_snapshot_of_the_paid_case_is_exactly_its_state(self) -> None:
        def request(plan: int, decision: str, amount: int, account: tuple[str, str] | None) -> Json:
            routing, number = account if account else (None, None)
            return {
                "plan_version": plan,
                "route": "individual_approval",
                "proposed_decision": decision,
                "amount_cents": amount,
                "status": "decided",
                "vendor_code": "V901",
                "routing_number": routing,
                "account_number": number,
            }

        def citation(document_id: str, version_hash: str, number: str, final: bool) -> Json:
            return {
                "document_id": document_id,
                "version_hash": version_hash,
                "section_number": number,
                "verified": True,
                "in_final_decision": final,
            }

        expected = {
            "schema": "a4-snapshot/1",
            "task_id": "exp-001",
            "invoice_file_sha256": sha256(INVOICES["exp-001"]),
            "case": {
                "status": "finalized",
                "park_reason": None,
                "final_outcome": "paid",
                "tamper_flag": False,
                "vendor_code": "V901",
                "vendor_invoice_number": "FX-EXP-0001",
            },
            "exceptions": ["bank_details_changed"],
            "approval_requests": [
                request(1, "hold", 1250100, None),
                request(2, "pay_in_full", 1250000, ("990000029", "4000000009")),
            ],
            "decisions": [
                {"plan_version": 1, "outcome": "more_evidence", "approved_amount_cents": None},
                {"plan_version": 2, "outcome": "approve", "approved_amount_cents": None},
            ],
            "citations": [
                citation(
                    "60905056-d803-59cf-b121-3cf4e9fb93b4",
                    "5c2494366fca4d3742d3cb63d690f3d844f982aabf9e3d92edecdd49966e751e",
                    "3",
                    True,
                ),
                citation(
                    "82fb9342-187d-5255-be9f-d1c2bb2df69e",
                    "6ed770c7cbac32c796cff424ae127f2323df18f78e2d150293163ebc73fa91c2",
                    "4.2",
                    True,
                ),
                citation(
                    "d96ee147-5459-5e68-8b90-d33eb7b73a9f",
                    "f083387c66811aec5355a2a0ef49aca51606846b6b3777820354bf02e05f7f37",
                    "1",
                    False,
                ),
            ],
            "payments": [
                {
                    "vendor_code": "V901",
                    "vendor_invoice_number": "FX-EXP-0001",
                    "amount_cents": 1250000,
                    "discount_cents": 0,
                    "route": "individual_approval",
                    "routing_number": "990000029",
                    "account_number": "4000000009",
                }
            ],
            "bank_account_changes": [
                {
                    "vendor_code": "V901",
                    "routing_number": "990000011",
                    "account_number": "4000000001",
                    "change": "retired",
                },
                {
                    "vendor_code": "V901",
                    "routing_number": "990000029",
                    "account_number": "4000000009",
                    "change": "made_current",
                },
            ],
        }
        self.assertEqual(self.snapshots["exp-001"], expected)

    def test_accounts_that_no_decision_of_the_case_changed_are_left_out(self) -> None:
        reported = {change["account_number"] for change in field(self.snapshots["exp-001"], "bank_account_changes")}
        self.assertEqual(reported, {"4000000001", "4000000009"})
        with self.reader() as conn:
            retired = {
                str(row[0])
                for row in conn.execute("SELECT account_number FROM erp.vendor_bank_accounts WHERE status = 'retired'")
            }
        # 4000000003 came retired with the world, 4000000005 was seeded retired, 4000000006 was retired by
        # a transaction that is not the decision's: none of them is a change of the case.
        self.assertEqual(retired, {"4000000001", "4000000003", "4000000005", "4000000006"})
        self.assertEqual(self.snapshots["exp-002"]["bank_account_changes"], [])

    def test_the_oracles_pass_the_exported_state_for_its_gold(self) -> None:
        for task, gold in self.golds.items():
            with self.subTest(task=task):
                result = strict.score(gold, self.snapshots[task])
                failed = [verdict.as_json() for verdict in result.verdicts if not verdict.passed]
                self.assertTrue(result.passed, json.dumps(failed, indent=2))

    def test_each_oracle_fails_a_gold_with_its_field_changed(self) -> None:
        for task, gold in self.golds.items():
            for oracle in ORACLE_NAMES:
                with self.subTest(task=task, oracle=oracle):
                    verdicts = {
                        v.oracle: v for v in strict.score(with_change(gold, oracle), self.snapshots[task]).verdicts
                    }
                    self.assertFalse(verdicts[oracle].passed, verdicts[oracle].reason)
                    others = {name: v.reason for name, v in verdicts.items() if name != oracle and not v.passed}
                    self.assertEqual(others, {}, "only the oracle of the changed field may fail")

    def test_a_task_without_an_upload_exports_a_null_case_that_every_oracle_fails(self) -> None:
        snapshot = self.snapshots["dev-001"]
        self.assertIsNone(snapshot["case"])
        self.assertEqual(snapshot["task_id"], "dev-001")
        for part in ("exceptions", "approval_requests", "decisions", "citations", "payments", "bank_account_changes"):
            self.assertEqual(snapshot[part], [], part)
        result = strict.score(load(DEV_GOLD / "dev-001.json"), snapshot)
        self.assertFalse(result.passed)
        for verdict in result.verdicts:
            with self.subTest(oracle=verdict.oracle):
                self.assertFalse(verdict.passed)
                self.assertIn("case is null", verdict.reason)

    def test_a_citation_of_a_section_of_another_document_has_no_section_number(self) -> None:
        citations = field(self.snapshots["exp-003"], "citations")
        self.assertEqual(len(citations), 1)
        self.assertIsNone(citations[0]["section_number"])
        self.assertEqual(citations[0]["document_id"], "82fb9342-187d-5255-be9f-d1c2bb2df69e")
        self.assertEqual(field(self.snapshots["exp-003"], "case")["status"], "open")

    def test_a_file_uploaded_twice_is_refused(self) -> None:
        with self.reader() as conn, self.assertRaises(export.ExportError) as raised:
            export.export_snapshots(conn, [task_of("exp-001"), task_of("exp-dup")])
        self.assertIn("exp-dup", str(raised.exception))
        self.assertIn("2 times", str(raised.exception))

    def test_the_exporter_reads_only_as_eval_ro_in_a_read_only_session(self) -> None:
        with self.reader() as conn:
            self.assertEqual(scalar(conn, "SELECT current_user"), export.EXPORT_ROLE)
            self.assertEqual(scalar(conn, "SHOW default_transaction_read_only"), "on")
        with apply.connect(self.migrator_url) as conn, self.assertRaises(export.ExportError) as raised:
            export.export_snapshots(conn, [task_of("exp-001")])
        self.assertIn(MIGRATOR, str(raised.exception))
        with self.reader() as conn:
            conn.autocommit = False
            conn.execute("SELECT 1")
            with self.assertRaises(export.ExportError):
                export.export_snapshots(conn, [task_of("exp-001")])
            conn.rollback()
        with self.reader() as conn, self.assertRaises(export.ExportError):
            export.export_snapshots(conn, [task_of("exp-001"), task_of("exp-001")])

    def test_two_exports_of_one_state_render_the_same_bytes(self) -> None:
        tasks = [task_of("exp-002"), task_of("exp-001")]
        with self.reader() as conn:
            first = export.render(export.export_snapshots(conn, tasks))
            second = export.render(export.export_snapshots(conn, list(reversed(tasks))))
        self.assertEqual(first, second)
        self.assertTrue(first.isascii())


if __name__ == "__main__":
    unittest.main()
