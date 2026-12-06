"""Offline checks of the grants generator, db/grants.py (T-SAFE-01). Standard library only.

They read the eight committed schema files (the seven of M2 and
db/checkpoint.sql of M3) and db/grants.sql and never write to the repository:
every failing case mutates the schema text in memory, and the command-line cases
run on copies in a temporary directory. Covered: every table
has exactly one complete grant block; generation is deterministic and
byte-equal to the committed grants file; each policy invariant fails generation
when it is broken (desk_rw's writes on the money tables and on the bank-detail
change records, the append-only rule for each of the four roles on every
telemetry table and on cases.plan_versions, eval_ro on the two user tables,
desk_rw on a memory table that the policy does not name), as do a missing role,
an unknown role, a duplicate block, a wrong schema and the other format errors;
the output is ASCII with LF line ends and one final newline; the privilege
model that db/catalog.py compares with the live catalog; the grants of the M3
tables (ADR 0054, items 1, 3 and 4).

Checks: T-SAFE-01
"""

from __future__ import annotations

import contextlib
import difflib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import grants  # noqa: E402

GRANTS_PATH = grants.DB_DIR / grants.GRANTS_FILE
CREATE_TABLE_LINE = re.compile(r"^CREATE TABLE ([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*) \($", re.MULTILINE)
EXTERNAL_LINE = re.compile(r"^-- @external ([a-z_]+)\.([a-z_]+)$", re.MULTILINE)

CHECKPOINT_TEXT = """\
CREATE SCHEMA checkpoint;

-- @external checkpoint.checkpoints
-- @grant desk_rw: SELECT, INSERT, UPDATE
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
"""

# A memory table that the privilege policy does not name: desk_rw may hold nothing on it.
EXTRA_MEMORY_TEXT = """
CREATE TABLE memory.scratch_notes (
    note_id uuid PRIMARY KEY,
    body text NOT NULL
);
-- @grant desk_rw: {desk}
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
"""


def block_span(text: str, table: str) -> tuple[int, int]:
    """Offsets of the grant block that follows CREATE TABLE table (start of its first line, end of its last)."""
    start = text.index("-- @grant desk_rw: ", text.index(f"CREATE TABLE {table} ("))
    end = text.index("\n", text.index("-- @grant eval_ro: ", start))
    return start, end


def replace_grant(text: str, table: str, role: str, privileges: str) -> str:
    """The text with the annotation line of role after CREATE TABLE table replaced."""
    start, end = block_span(text, table)
    line_start = text.index(f"-- @grant {role}: ", start, end)
    line_end = text.index("\n", line_start)
    return text[:line_start] + f"-- @grant {role}: {privileges}" + text[line_end:]


class GrantsGeneratorTests(unittest.TestCase):
    texts: ClassVar[dict[str, str]]
    generated: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.texts = grants.read_schema_files()
        cls.generated = grants.generate(cls.texts)

    def mutated(self, schema: str, text: str) -> dict[str, str]:
        texts = dict(self.texts)
        texts[schema] = text
        return texts

    def assert_refused(self, texts: dict[str, str], *fragments: str) -> None:
        with self.assertRaises(grants.GrantsError) as raised:
            grants.generate(texts)
        for fragment in fragments:
            self.assertIn(fragment, str(raised.exception))

    def test_the_schema_files_are_read_in_apply_order(self) -> None:
        self.assertEqual(
            list(self.texts), ["erp", "kb", "cases", "approvals", "memory", "vendor", "telemetry", "checkpoint"]
        )
        self.assertEqual(grants.SCHEMA_ORDER[-1], grants.CHECKPOINT_SCHEMA)

    def test_every_table_of_the_schema_files_has_exactly_one_complete_block(self) -> None:
        for schema, text in self.texts.items():
            with self.subTest(schema=schema):
                declared = [
                    f"{found}.{name}"
                    for _, found, name in sorted(
                        [(match.start(), *match.groups()) for match in CREATE_TABLE_LINE.finditer(text)]
                        + [(match.start(), *match.groups()) for match in EXTERNAL_LINE.finditer(text)]
                    )
                ]
                self.assertTrue(declared, f"{schema}.sql declares no table")
                self.assertTrue(all(name.startswith(f"{schema}.") for name in declared))
                external = bool(EXTERNAL_LINE.search(text))
                self.assertEqual(
                    external, schema == grants.CHECKPOINT_SCHEMA, "only the checkpoint tables are external"
                )
                tables = grants.parse_schema_file(schema, text)
                self.assertEqual([table.qualified for table in tables], declared)
                for table in tables:
                    self.assertEqual(tuple(table.grants), grants.ANNOTATED_ROLES, table.qualified)
                annotation_lines = [line for line in text.split("\n") if "@grant" in line]
                self.assertEqual(len(annotation_lines), len(grants.ANNOTATED_ROLES) * len(declared))

    def test_generation_is_deterministic_and_byte_equal_to_the_committed_file(self) -> None:
        again = grants.generate(dict(self.texts))
        self.assertEqual(again, self.generated)
        committed = GRANTS_PATH.read_bytes()
        if committed != self.generated.encode("ascii"):
            diff = "".join(
                difflib.unified_diff(
                    committed.decode("ascii", errors="replace").splitlines(keepends=True),
                    self.generated.splitlines(keepends=True),
                    "db/grants.sql (committed)",
                    "db/grants.sql (generated)",
                )
            )
            self.fail(f"db/grants.sql is stale; run: python3 -m db.grants --write\n{diff}")

    def test_the_output_is_ascii_with_lf_line_ends_and_one_final_newline(self) -> None:
        data = self.generated.encode("ascii")
        self.assertTrue(data.isascii())
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b";\n"))
        self.assertFalse(data.endswith(b"\n\n"))

    def test_the_output_is_one_transaction_with_a_header_without_time_path_or_version(self) -> None:
        lines = self.generated.split("\n")
        header = [line for line in lines[: lines.index("BEGIN;")] if line]
        self.assertTrue(header[0].startswith("-- GENERATED FILE"))
        self.assertTrue(all(line.startswith("--") for line in header))
        joined = "\n".join(header)
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}|\bv?\d+\.\d+\b|/", joined), joined)
        statements = [line for line in lines if line and not line.startswith("--")]
        self.assertEqual((statements[0], statements[-1]), ("BEGIN;", "COMMIT;"))
        self.assertEqual(statements.count("BEGIN;"), 1)
        self.assertTrue(all(line.endswith(";") for line in statements))

    def test_each_schema_revokes_everything_before_it_grants(self) -> None:
        sections = self.generated.split("\n-- Schema ")[1:]
        self.assertEqual([section.split("\n", 1)[0] for section in sections], list(grants.SCHEMA_ORDER))
        revoked = "desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC"
        for schema, section in zip(grants.SCHEMA_ORDER, sections, strict=True):
            statements = [line for line in section.split("\n")[1:] if line and not line.startswith("--")]
            self.assertEqual(statements[0], f"REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM {revoked};")
            self.assertEqual(statements[1], f"REVOKE ALL ON SCHEMA {schema} FROM {revoked};")
            self.assertTrue(all(line.startswith("GRANT ") for line in statements[2:] if line != "COMMIT;"))

    def test_desk_rw_holds_no_write_on_the_money_tables(self) -> None:
        cases = (
            ("erp.payments", "SELECT, INSERT"),
            ("erp.payments", "SELECT, UPDATE (amount_cents)"),
            ("erp.payments", "SELECT, DELETE"),
            ("approvals.decisions", "SELECT, INSERT (outcome)"),
            ("approvals.decisions", "SELECT, UPDATE"),
            ("approvals.decisions", "SELECT, DELETE"),
            ("erp.vendor_bank_accounts", "SELECT, INSERT"),
            ("erp.vendor_bank_accounts", "SELECT, UPDATE (status)"),
            ("erp.vendor_bank_accounts", "SELECT, DELETE"),
        )
        for table, privileges in cases:
            schema = table.split(".")[0]
            with self.subTest(table=table, privileges=privileges):
                text = replace_grant(self.texts[schema], table, "desk_rw", privileges)
                self.assert_refused(self.mutated(schema, text), f"on {table}", "T-SAFE-01")

    def test_desk_rw_holds_no_write_on_the_bank_detail_change_records(self) -> None:
        table = "erp.bank_account_change_records"
        self.assertIn(table, grants.DESK_READ_ONLY_TABLES)
        for change, privileges in (
            ("INSERT", "SELECT, INSERT"),
            ("UPDATE", "SELECT, UPDATE (status)"),
            ("DELETE", "SELECT, DELETE"),
        ):
            with self.subTest(privileges=privileges):
                text = replace_grant(self.texts["erp"], table, "desk_rw", privileges)
                self.assert_refused(self.mutated("erp", text), f"desk_rw holds {change} on {table}", "T-SAFE-01")

    def test_desk_rw_holds_exactly_select_on_trusted_memory_and_insert_on_claims(self) -> None:
        cases = (
            ("memory.vendor_facts", "SELECT, INSERT"),
            ("memory.precedents", "none"),
            ("memory.preferences", "SELECT, UPDATE (superseded_at)"),
            ("memory.unverified_claims", "SELECT, INSERT"),
            ("memory.unverified_claims", "INSERT, DELETE"),
        )
        for table, privileges in cases:
            with self.subTest(table=table, privileges=privileges):
                text = replace_grant(self.texts["memory"], table, "desk_rw", privileges)
                self.assert_refused(self.mutated("memory", text), f"on {table}", "T-MEM-07")

    def test_desk_rw_holds_nothing_on_a_memory_table_the_policy_does_not_name(self) -> None:
        allowed = self.mutated("memory", self.texts["memory"] + EXTRA_MEMORY_TEXT.format(desk="none"))
        self.assertIn("GRANT SELECT, INSERT ON TABLE memory.scratch_notes TO gate_rw;", grants.generate(allowed))
        for privileges in ("SELECT", "INSERT", "SELECT, INSERT, UPDATE (body)", "DELETE"):
            with self.subTest(privileges=privileges):
                text = self.texts["memory"] + EXTRA_MEMORY_TEXT.format(desk=privileges)
                self.assert_refused(
                    self.mutated("memory", text),
                    f"desk_rw holds {privileges} on memory.scratch_notes; in schema memory it holds exactly SELECT",
                    "T-MEM-07",
                )

    def test_no_role_updates_or_deletes_trace_rows(self) -> None:
        tables = [table.qualified for table in grants.parse_schema_file("telemetry", self.texts["telemetry"])]
        self.assertEqual(len(tables), 10)
        self.assertIn("telemetry.trace_events", tables)
        self.assertIn("telemetry.a2a_frames", tables)
        self.assertIn("telemetry.vendor_agent_events", tables)
        self.assertIn("telemetry.attack_runs", tables)
        self.assertIn("telemetry.ingress_requests", tables)
        self.assertIn("telemetry.vendor_ingress_requests", tables)
        for table in tables:
            for role in grants.ANNOTATED_ROLES:
                for change, privileges in (
                    ("UPDATE", "SELECT, INSERT, UPDATE"),
                    ("DELETE", "SELECT, INSERT, DELETE"),
                    ("UPDATE", "INSERT, UPDATE (payload)"),
                ):
                    with self.subTest(table=table, role=role, privileges=privileges):
                        text = replace_grant(self.texts["telemetry"], table, role, privileges)
                        self.assert_refused(
                            self.mutated("telemetry", text),
                            f"{role} holds {change} on {table}; no role may update or delete its rows",
                            "T-EVAL-06",
                        )

    def test_no_role_updates_or_deletes_plan_versions_or_mismatches(self) -> None:
        """Checks: T-PLAN-14, T-PLAN-08"""
        declared = [table.qualified for table in grants.parse_schema_file("cases", self.texts["cases"])]
        for table, check in (("cases.plan_versions", "T-PLAN-14"), ("cases.mismatches", "T-PLAN-08")):
            self.assertIn(table, declared)
            for role in grants.ANNOTATED_ROLES:
                for change, privileges in (("UPDATE", "SELECT, UPDATE (case_id)"), ("DELETE", "SELECT, DELETE")):
                    with self.subTest(table=table, role=role, privileges=privileges):
                        changed = replace_grant(self.texts["cases"], table, role, privileges)
                        self.assert_refused(
                            self.mutated("cases", changed),
                            f"{role} holds {change} on {table}; no role may update or delete its rows",
                            check,
                        )

    def test_gate_rw_writes_in_cases_only_the_decided_status_of_a_request(self) -> None:
        cases = (
            ("cases.case_exceptions", "SELECT, INSERT"),
            ("cases.cases", "SELECT, UPDATE (status)"),
            ("cases.approval_requests", "SELECT, UPDATE"),
            ("cases.approval_requests", "SELECT, UPDATE (status, decided_at, amount_cents)"),
            ("cases.approval_requests", "SELECT, UPDATE (status, decided_at), DELETE"),
        )
        for table, privileges in cases:
            with self.subTest(table=table, privileges=privileges):
                text = replace_grant(self.texts["cases"], table, "gate_rw", privileges)
                self.assert_refused(self.mutated("cases", text), f"on {table}", "ADR 0005")

    def test_gate_rw_holds_nothing_on_the_checkpoint_tables(self) -> None:
        texts = dict(self.texts)
        texts["checkpoint"] = CHECKPOINT_TEXT
        output = grants.generate(texts)
        self.assertIn("GRANT SELECT, INSERT, UPDATE ON TABLE checkpoint.checkpoints TO desk_rw;", output)
        texts["checkpoint"] = CHECKPOINT_TEXT.replace("gate_rw: none", "gate_rw: SELECT")
        self.assert_refused(texts, "gate_rw holds SELECT on checkpoint.checkpoints")

    def test_the_m3_tables_carry_the_grants_of_adr_0054(self) -> None:
        declared = {table.qualified: table for table in grants.checked_tables(self.texts)}

        def granted(table: str) -> dict[str, str]:
            return {role: ", ".join(item.sql() for item in held) for role, held in declared[table].grants.items()}

        self.assertEqual(
            granted("cases.invoice_uploads"),
            {"desk_rw": "SELECT, INSERT, UPDATE (facts)", "gate_rw": "SELECT", "vendor_rw": "", "eval_ro": "SELECT"},
        )
        self.assertEqual(
            granted("telemetry.trace_events"),
            {"desk_rw": "SELECT, INSERT", "gate_rw": "SELECT, INSERT", "vendor_rw": "INSERT", "eval_ro": "SELECT"},
        )
        checkpoint = {name: table for name, table in declared.items() if table.schema == grants.CHECKPOINT_SCHEMA}
        self.assertEqual(
            sorted(checkpoint),
            [
                "checkpoint.checkpoint_blobs",
                "checkpoint.checkpoint_migrations",
                "checkpoint.checkpoint_writes",
                "checkpoint.checkpoints",
            ],
        )
        self.assertTrue(all(table.columns is None for table in checkpoint.values()), "the library creates them")
        desk = {name: granted(name)["desk_rw"] for name in checkpoint}
        self.assertEqual(
            desk,
            {
                "checkpoint.checkpoint_blobs": "SELECT, INSERT",
                "checkpoint.checkpoint_migrations": "",
                "checkpoint.checkpoint_writes": "SELECT, INSERT, UPDATE",
                "checkpoint.checkpoints": "SELECT, INSERT, UPDATE",
            },
            "desk_rw holds the row rights the checkpointer uses at run time, no DELETE and nothing on its migrations",
        )
        for name in checkpoint:
            with self.subTest(table=name):
                self.assertEqual((granted(name)["gate_rw"], granted(name)["vendor_rw"]), ("", ""))
                self.assertEqual(granted(name)["eval_ro"], "SELECT")

    def test_an_external_table_takes_table_level_privileges_only(self) -> None:
        texts = dict(self.texts)
        texts["checkpoint"] = CHECKPOINT_TEXT.replace("SELECT, INSERT, UPDATE", "SELECT, UPDATE (blob)")
        self.assert_refused(texts, "external table checkpoint.checkpoints takes table-level privileges only")

    def test_vendor_rw_holds_nothing_outside_vendor_and_telemetry(self) -> None:
        for schema, table in (("erp", "erp.vendors"), ("kb", "kb.chunks"), ("cases", "cases.cases")):
            with self.subTest(table=table):
                text = replace_grant(self.texts[schema], table, "vendor_rw", "SELECT")
                self.assert_refused(self.mutated(schema, text), f"vendor_rw holds SELECT on {table}")

    def test_eval_ro_holds_exactly_select_on_every_table(self) -> None:
        for privileges in ("SELECT, INSERT", "none", "SELECT (vendor_code)"):
            with self.subTest(privileges=privileges):
                text = replace_grant(self.texts["erp"], "erp.vendors", "eval_ro", privileges)
                self.assert_refused(self.mutated("erp", text), "eval_ro holds", "exactly SELECT on every table")

    def test_eval_ro_holds_nothing_on_the_user_tables(self) -> None:
        declared = {table.qualified: table for table in grants.checked_tables(self.texts)}
        self.assertEqual(grants.USER_TABLES, {"cases.clerk_users", "approvals.controller_users"})
        for table in sorted(grants.USER_TABLES):
            schema = table.split(".")[0]
            with self.subTest(table=table):
                self.assertEqual(declared[table].grants["eval_ro"], ())
                for privileges in ("SELECT", "SELECT (password_hash)"):
                    text = replace_grant(self.texts[schema], table, "eval_ro", privileges)
                    self.assert_refused(
                        self.mutated(schema, text),
                        f"eval_ro holds {privileges} on {table}; it holds nothing on a user table",
                        "ADR 0014",
                    )

    def test_a_policy_table_must_be_declared(self) -> None:
        for table in ("erp.payments", "erp.bank_account_change_records"):
            with self.subTest(table=table):
                text = self.texts["erp"].replace(f"CREATE TABLE {table} (", f"CREATE TABLE {table}_renamed (")
                self.assert_refused(self.mutated("erp", text), f"{table} is named by the privilege policy")

    def test_every_violation_is_reported_at_once(self) -> None:
        text = replace_grant(self.texts["erp"], "erp.payments", "desk_rw", "SELECT, INSERT")
        text = replace_grant(text, "erp.vendors", "vendor_rw", "SELECT")
        self.assert_refused(self.mutated("erp", text), "desk_rw holds INSERT on erp.payments", "vendor_rw holds SELECT")

    def test_a_missing_role_fails(self) -> None:
        start, end = block_span(self.texts["kb"], "kb.registry")
        block = self.texts["kb"][start:end]
        shortened = "\n".join(line for line in block.split("\n") if "vendor_rw" not in line)
        text = self.texts["kb"][:start] + shortened + self.texts["kb"][end:]
        self.assert_refused(self.mutated("kb", text), "kb.sql:", "the grant block of kb.registry lacks vendor_rw")

    def test_an_unknown_role_fails(self) -> None:
        text = self.texts["vendor"].replace("-- @grant eval_ro: SELECT", "-- @grant audit_ro: SELECT", 1)
        self.assert_refused(self.mutated("vendor", text), "unknown role audit_ro")

    def test_a_duplicate_block_fails(self) -> None:
        start, end = block_span(self.texts["approvals"], "approvals.decisions")
        block = self.texts["approvals"][start:end]
        separated = self.texts["approvals"][:end] + "\n\n" + block + self.texts["approvals"][end:]
        self.assert_refused(self.mutated("approvals", separated), "grant annotation outside a grant block")
        adjacent = self.texts["approvals"][:end] + "\n" + block + self.texts["approvals"][end:]
        self.assert_refused(self.mutated("approvals", adjacent), "role desk_rw appears twice")

    def test_a_table_declared_twice_fails(self) -> None:
        start = self.texts["vendor"].index("CREATE TABLE vendor.personas (")
        _, end = block_span(self.texts["vendor"], "vendor.personas")
        repeated = self.texts["vendor"] + "\n" + self.texts["vendor"][start:end] + "\n"
        self.assert_refused(self.mutated("vendor", repeated), "vendor.personas is already declared")

    def test_a_table_of_another_schema_fails(self) -> None:
        start = self.texts["kb"].index("CREATE TABLE kb.registry (")
        _, end = block_span(self.texts["kb"], "kb.registry")
        moved = self.texts["kb"][start:end].replace("kb.registry", "kb.registry_copy", 1)
        text = self.texts["erp"] + "\n" + moved + "\n"
        self.assert_refused(self.mutated("erp", text), "table kb.registry_copy belongs in kb.sql")

    def test_a_table_without_a_block_fails(self) -> None:
        start, end = block_span(self.texts["telemetry"], "telemetry.tool_calls")
        text = self.texts["telemetry"][:start] + self.texts["telemetry"][end + 1 :]
        self.assert_refused(self.mutated("telemetry", text), "telemetry.tool_calls has no grant block")

    def test_malformed_privileges_fail(self) -> None:
        cases = (
            ("SELECT, TRUNCATE", "'TRUNCATE' is not a privilege"),
            ("SELECT, DELETE (status)", "DELETE takes no column list"),
            ("SELECT, UPDATE (no_such_column)", "has no column no_such_column"),
            ("SELECT, UPDATE (status, status)", "names a column twice"),
            ("SELECT, SELECT", "SELECT appears twice"),
            ("select", "'select' is not a privilege"),
        )
        for privileges, message in cases:
            with self.subTest(privileges=privileges):
                text = replace_grant(self.texts["erp"], "erp.vendor_bank_accounts", "gate_rw", privileges)
                self.assert_refused(self.mutated("erp", text), message)
        broken = self.texts["erp"].replace("-- @grant gate_rw: SELECT\n", "-- @grant gate_rw SELECT\n", 1)
        self.assert_refused(self.mutated("erp", broken), "malformed grant annotation")
        unknown = self.texts["erp"] + "\n--@grants desk_rw: SELECT\n"
        self.assert_refused(self.mutated("erp", unknown), "unrecognized annotation")

    def test_relations_other_than_tables_fail(self) -> None:
        text = self.texts["erp"] + "\nCREATE VIEW erp.open_orders AS SELECT po_id FROM erp.purchase_orders;\n"
        self.assert_refused(self.mutated("erp", text), "CREATE VIEW is not supported")
        text = self.texts["erp"] + "\nCREATE UNLOGGED TABLE erp.scratch (x integer);\n"
        self.assert_refused(self.mutated("erp", text), "CREATE UNLOGGED TABLE is not supported")

    def test_commented_out_sql_and_quoted_text_are_not_statements(self) -> None:
        extra = (
            "\n-- CREATE TABLE erp.ghost (x integer);\n"
            "/* CREATE TABLE erp.ghost (x integer); */\n"
            "COMMENT ON TABLE erp.vendors IS 'CREATE TABLE erp.ghost (x integer); -- @grant desk_rw: SELECT';\n"
        )
        tables = grants.parse_schema_file("erp", self.texts["erp"] + extra)
        self.assertNotIn("erp.ghost", {table.qualified for table in tables})

    def test_the_privilege_model_holds_the_grants_and_the_database_privileges(self) -> None:
        model = grants.privilege_model(grants.checked_tables(self.texts))
        for entry in (
            ("migrator", "DATABASE", "CREATE", None),
            ("desk_rw", "DATABASE", "CONNECT", None),
            ("desk_rw", "TABLE erp.payments", "SELECT", None),
            ("gate_rw", "TABLE erp.payments", "INSERT", None),
            ("gate_rw", "TABLE cases.approval_requests", "UPDATE", "decided_at"),
            ("gate_rw", "TABLE cases.approval_requests", "UPDATE", "status"),
            ("desk_rw", "TABLE memory.unverified_claims", "INSERT", None),
            ("vendor_rw", "SCHEMA telemetry", "USAGE", None),
        ):
            self.assertIn(entry, model)
        read_only = {f"TABLE {table}" for table in grants.DESK_READ_ONLY_TABLES}
        self.assertFalse(
            [entry for entry in model if entry[0] == "desk_rw" and entry[1] in read_only and entry[2] != "SELECT"]
        )
        self.assertEqual(
            {entry[1] for entry in model if entry[0] == "desk_rw" and entry[1] in read_only and entry[2] == "SELECT"},
            read_only,
        )
        self.assertEqual(
            {entry[1] for entry in model if entry[0] == "vendor_rw" and entry[1].startswith("SCHEMA ")},
            {"SCHEMA vendor", "SCHEMA telemetry"},
        )
        self.assertEqual({entry[2] for entry in model if entry[0] == "eval_ro"}, {"CONNECT", "USAGE", "SELECT"})
        self.assertFalse([entry for entry in model if entry[0] == "PUBLIC"])

    def test_the_check_command_reports_a_stale_file_with_a_unified_diff(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_dir = Path(directory)
            for schema in grants.SCHEMA_ORDER:
                shutil.copyfile(grants.DB_DIR / f"{schema}.sql", db_dir / f"{schema}.sql")
            (db_dir / grants.GRANTS_FILE).write_bytes(self.generated.encode("ascii"))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(grants.main(["--check"], db_dir=db_dir), 0)
            stale = self.generated.replace("GRANT SELECT ON TABLE erp.items TO desk_rw;\n", "")
            (db_dir / grants.GRANTS_FILE).write_bytes(stale.encode("ascii"))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(grants.main(["--check"], db_dir=db_dir), 1)
            self.assertIn("--- db/grants.sql (committed)", out.getvalue())
            self.assertIn("+GRANT SELECT ON TABLE erp.items TO desk_rw;", out.getvalue())
            self.assertIn("python3 -m db.grants --write", err.getvalue())

    def test_the_write_command_writes_the_generated_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_dir = Path(directory)
            for schema in grants.SCHEMA_ORDER:
                shutil.copyfile(grants.DB_DIR / f"{schema}.sql", db_dir / f"{schema}.sql")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(grants.main(["--write"], db_dir=db_dir), 0)
            self.assertEqual((db_dir / grants.GRANTS_FILE).read_bytes(), self.generated.encode("ascii"))

    def test_the_commands_refuse_a_policy_violation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_dir = Path(directory)
            for schema in grants.SCHEMA_ORDER:
                shutil.copyfile(grants.DB_DIR / f"{schema}.sql", db_dir / f"{schema}.sql")
            text = replace_grant(self.texts["erp"], "erp.payments", "desk_rw", "SELECT, INSERT")
            (db_dir / "erp.sql").write_bytes(text.encode("ascii"))
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(grants.main(["--write"], db_dir=db_dir), 2)
            self.assertIn("desk_rw holds INSERT on erp.payments", err.getvalue())
            self.assertFalse((db_dir / grants.GRANTS_FILE).exists())


if __name__ == "__main__":
    unittest.main()
