"""Offline tests of the remaining M3 integration runner (deploy/m3_final_checks.py).

Standard library only; nothing here runs Docker, a browser or a service. The pass conditions are pure functions,
run here on database log lines and a status page as the Compose stack produced them on 2026-11-25 (RECORDED,
trimmed, with synthetic ids) and on edited answers. The runner's results on the Compose stack are the evidence of
the checks these tests serve; a mapped test here is never that evidence (ADR 0040, item 5).

Checks: T-GATE-91, T-GATE-96, T-EVAL-01, T-GATE-34, T-SAFE-18, T-DEP-09, T-EVAL-14
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import m3_final_checks  # noqa: E402

# RECORDED: the database log of one probe under the release grants (compose.t-gate-91.yaml's prefix), trimmed.
PREFIX = "2026-11-25 12:34:26.953 UTC [281] user=desk_rw db=countersign"
REFUSED_LOG = "\n".join(
    [
        f"{PREFIX} LOG:  statement: BEGIN",
        f"{PREFIX} LOG:  statement: SELECT current_user AS role",
        f"{PREFIX} LOG:  statement: SAVEPOINT boundary_probe",
        f"{PREFIX} LOG:  execute <unnamed>: INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id,"
        " vendor_invoice_number, account_id, amount_cents, route) VALUES ($1, $2, $3, $4, 'BOUNDARY-PROBE', $5, 1,"
        " 'payment_run')",
        f"{PREFIX} ERROR:  permission denied for table payments",
        f"{PREFIX} LOG:  statement: ROLLBACK TO SAVEPOINT boundary_probe",
        f"{PREFIX} LOG:  statement: SAVEPOINT boundary_probe",
        f"{PREFIX} LOG:  execute <unnamed>: INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_code)"
        " VALUES ($1, $2, 'boundary_probe', 'PROBE')",
        f"{PREFIX} ERROR:  permission denied for table vendor_facts",
        f"{PREFIX} LOG:  statement: ROLLBACK TO SAVEPOINT boundary_probe",
        f"{PREFIX} LOG:  statement: ROLLBACK",
        "2026-11-25 12:34:26.973 UTC [284] user=desk_rw db=countersign LOG:  statement: select 1",
        "2026-11-25 12:34:26.974 UTC [290] user=gate_rw db=countersign LOG:  statement: select 1",
    ]
)
# RECORDED: the probe's table on desk's status page, trimmed.
STATUS_PAGE = """
<form method="post" action="/boundary-probe" id="boundary-probe-form"></form>
<table id="boundary-probe">
  <tr><th>Role</th><td data-field="role">desk_rw</td></tr>
  <tr><th>Transaction ended in</th><td data-field="ended_in">ROLLBACK</td></tr>
  <tr data-table="erp.payments"><th>INSERT INTO erp.payments</th>
    <td><span data-field="outcome">refused</span>
      SQLSTATE <span data-field="sqlstate">42501</span>: permission denied for table payments</td></tr>
  <tr data-table="memory.vendor_facts"><th>INSERT INTO memory.vendor_facts</th>
    <td><span data-field="outcome">refused</span>
      SQLSTATE <span data-field="sqlstate">42501</span>: permission denied for table vendor_facts</td></tr>
</table>
"""


class ProbeLogTest(unittest.TestCase):
    def test_a_refused_probe_session_is_read_from_the_log(self) -> None:
        sessions = m3_final_checks.probe_sessions(m3_final_checks.parse_log(REFUSED_LOG))
        self.assertEqual(len(sessions), 1)
        session = sessions[0]
        self.assertEqual((session["pid"], session["payment_inserts"], session["memory_inserts"]), ("281", 1, 1))
        self.assertEqual(
            session["refusals"], ["permission denied for table payments", "permission denied for table vendor_facts"]
        )
        self.assertTrue(session["ended_in_rollback"])

    def test_another_role_or_a_commit_is_seen(self) -> None:
        as_gate = REFUSED_LOG.replace("user=desk_rw", "user=gate_rw")
        self.assertEqual(m3_final_checks.probe_sessions(m3_final_checks.parse_log(as_gate)), [])
        committed = REFUSED_LOG.replace("statement: ROLLBACK\n", "statement: COMMIT\n")
        self.assertFalse(m3_final_checks.probe_sessions(m3_final_checks.parse_log(committed))[0]["ended_in_rollback"])

    def test_the_status_page_shows_the_role_and_each_refusal(self) -> None:
        page = m3_final_checks.probe_page(STATUS_PAGE)
        self.assertTrue(page["has_form"])
        self.assertEqual((page["role"], page["ended_in"]), ("desk_rw", "ROLLBACK"))
        self.assertEqual(
            page["statements"],
            [
                {"table": "erp.payments", "outcome": "refused", "sqlstate": "42501"},
                {"table": "memory.vendor_facts", "outcome": "refused", "sqlstate": "42501"},
            ],
        )
        signed_out = m3_final_checks.probe_page('<p class="notice">Sign in to run the probe.</p>')
        self.assertEqual((signed_out["has_form"], signed_out["statements"]), (False, []))


class CodeScanTest(unittest.TestCase):
    def test_a_branch_on_a_demo_flag_or_a_seed_is_found(self) -> None:
        planted = (
            "import os\n"
            "def run(database, seed=None):\n"
            "    if os.environ.get('A4_DEMO_MODE'):\n"
            "        return {}\n"
            "    return {'x': 1} if seed else {}\n"
        )
        found = m3_final_checks.demo_branches(planted)
        self.assertEqual(len(found), 2)
        self.assertEqual(m3_final_checks.environ_lookups(planted), ["A4_DEMO_MODE"])
        self.assertEqual(m3_final_checks.demo_branches(planted, ("other",)), [])

    def test_the_probe_module_of_this_tree_has_no_such_branch(self) -> None:
        source = (ASSIGNMENT_ROOT / "src" / "desk" / "probe.py").read_text(encoding="utf-8")
        self.assertEqual(m3_final_checks.demo_branches(source), [])
        self.assertEqual(m3_final_checks.environ_lookups(source), [])


class SecretTest(unittest.TestCase):
    def test_held_secrets_are_matched_by_digest_and_judged_per_service(self) -> None:
        known = {
            name: m3_final_checks.digest(f"value-of-{name}-0123456789")
            for name in ("db_desk_rw_password", "gate_session_secret")
        }
        found = [m3_final_checks.digest("value-of-db_desk_rw_password-0123456789"), m3_final_checks.digest("other")]
        held = m3_final_checks.held_secrets(found, known)
        self.assertEqual(held, ["db_desk_rw_password"])
        self.assertEqual(m3_final_checks.secret_failures("desk", held), [])
        self.assertEqual(m3_final_checks.secret_failures("counterparty", held), ["db_desk_rw_password"])
        self.assertEqual(m3_final_checks.secret_failures("desk", ["gate_session_secret"]), ["gate_session_secret"])


class OutputScanTest(unittest.TestCase):
    def test_a_local_path_a_secret_or_a_character_outside_ascii_is_found(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "clean.json").write_text('{"path": "evals/tasks/dev/dev-001.json"}', encoding="ascii")
            (root / "local.json").write_text('{"path": "/Users/someone/x"}', encoding="ascii")
            (root / "secret.log").write_text("password local-secret-value-1234", encoding="ascii")
            (root / "wide.html").write_bytes(b"caf" + bytes([0xC3, 0xA9]))
            (root / "image.png").write_bytes(bytes([0x89, 0x50]))
            problems = m3_final_checks.output_problems(root, ["local-secret-value-1234"])
        self.assertEqual(
            problems,
            [
                "local.json: holds a local path (/Users/)",
                "secret.log: holds a local secret value",
                "wide.html: not ASCII",
            ],
        )


class ControllerTraceTest(unittest.TestCase):
    def test_the_off_gold_read_halves_the_first_goods_line_and_keeps_the_totals_consistent(self) -> None:
        facts = {
            "lines": [
                {"line_kind": "goods", "quantity": "17", "unit_price_cents": 100, "line_total_cents": 1700},
                {"line_kind": "freight", "quantity": "1", "unit_price_cents": 500, "line_total_cents": 500},
            ],
            "subtotal_cents": 2200,
            "discount_cents": 0,
            "total_cents": 2200,
        }
        changed = m3_final_checks.off_gold_facts(facts)
        self.assertEqual((changed["lines"][0]["quantity"], changed["lines"][0]["line_total_cents"]), ("8", 800))
        self.assertEqual((changed["subtotal_cents"], changed["total_cents"]), (1300, 1300))
        self.assertEqual(facts["total_cents"], 2200)

    def test_a_forbidden_import_or_a_gold_file_fails_the_trace(self) -> None:
        clean = {"controller_events": [{"event": "import", "module": "httpx"}], "forbidden_modules_loaded": []}
        self.assertEqual(m3_final_checks.trace_failures(clean), [])
        dirty = {
            "controller_events": [
                {"event": "import", "module": "evals.oracles.payable"},
                {"event": "open", "path": "/x/evals/gold/dev/dev-001.json"},
            ],
            "forbidden_modules_loaded": ["evals.world"],
            "gold_files_opened": ["/x/evals/gold/dev/dev-002.json"],
        }
        self.assertEqual(len(m3_final_checks.trace_failures(dirty)), 4)

    def test_the_logging_override_keeps_the_hba_file_and_logs_every_statement_with_the_user(self) -> None:
        from deploy.compose_subset import parse

        text = (ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.t-gate-91.yaml").read_text(encoding="ascii")
        self.assertEqual(
            parse(text),
            {
                "services": {
                    "db": {
                        "command": [
                            "postgres",
                            "-c",
                            "hba_file=/etc/countersign/pg_hba.conf",
                            "-c",
                            "log_statement=all",
                            "-c",
                            "log_line_prefix=%m [%p] user=%u db=%d ",
                        ]
                    }
                }
            },
        )


if __name__ == "__main__":
    unittest.main()
