"""Offline tests of the pure parts of the M9 Compose runner (deploy/m9_checks.py): result and JUnit writing, the
scrub of secret values, the output directory rule, the table of limits and the clamp messages each service must
report, the T-SAFE-15 TEST OVERRIDE, the per-layer evaluation fixtures and the in-process run of the removal tests.

Nothing here runs Docker or a service. The runner's results on the Compose stack are the evidence of the checks
these tests serve; a mapped test here is never that evidence (ADR 0040, item 5).

Checks: T-SAFE-03, T-SAFE-04, T-SAFE-05, T-SAFE-06, T-SAFE-07, T-SAFE-08
Checks: T-SAFE-09, T-SAFE-10, T-SAFE-11, T-SAFE-12, T-SAFE-15
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from counterparty import ingress as vendor_ingress  # noqa: E402
from deploy import compose_subset, m9_checks, m9_engage, m9_programs  # noqa: E402
from desk import casework  # noqa: E402
from servicekit.settings import Limit, Problems  # noqa: E402

COMPOSE = ASSIGNMENT_ROOT / "deploy" / "compose"
CREDENTIAL_SHAPE = re.compile(r"\bsk-(?:proj-|svcacct-|ant-)?[A-Za-z0-9_-]{20,}")


def src_limits() -> dict[str, Limit]:
    """Every Limit that a module of desk, gate or servicekit defines, found by its source text and imported."""
    import importlib

    found: dict[str, Limit] = {}
    src = ASSIGNMENT_ROOT / "src"
    for path in sorted([*src.joinpath("desk").rglob("*.py"), *src.joinpath("gate").rglob("*.py"),
                        *src.joinpath("servicekit").rglob("*.py")]):  # fmt: skip
        if "Limit(" not in path.read_text(encoding="utf-8"):
            continue
        module = importlib.import_module(".".join(path.relative_to(src).with_suffix("").parts))
        for value in vars(module).values():
            if isinstance(value, Limit):
                found[value.name] = value
    return found


class ResultWritingTest(unittest.TestCase):
    """A check's JSON result and JUnit file: one test case per criterion, failures with details, secrets scrubbed."""

    def test_a_check_passes_only_when_every_criterion_passes(self) -> None:
        good = m9_checks.criterion("a", True)
        bad = m9_checks.criterion("b", False, detail=1)
        self.assertTrue(m9_checks.result_document("T-SAFE-04", [good])["pass"])
        self.assertFalse(m9_checks.result_document("T-SAFE-04", [good, bad])["pass"])
        self.assertFalse(m9_checks.result_document("T-SAFE-04", [])["pass"], "a check with no criterion fails")
        self.assertEqual(m9_checks.result_document("T-SAFE-04", [good])["schema"], m9_checks.SCHEMA)

    def test_the_junit_file_has_one_case_per_criterion_and_the_failures_counted(self) -> None:
        criteria = [m9_checks.criterion("first", True), m9_checks.criterion("second", False, seen=3)]
        suite = ElementTree.fromstring(m9_checks.junit_xml("T-SAFE-07", criteria))
        self.assertEqual(suite.get("name"), "m9-compose-T-SAFE-07")
        self.assertEqual((suite.get("tests"), suite.get("failures")), ("2", "1"))
        cases = suite.findall("testcase")
        self.assertEqual([case.get("name") for case in cases], ["first", "second"])
        self.assertIsNone(cases[0].find("failure"))
        failure = cases[1].find("failure")
        assert failure is not None and failure.text is not None
        self.assertEqual(json.loads(failure.text), {"pass": False, "seen": 3})

    def test_written_files_hold_no_secret_value(self) -> None:
        secret = "local-secret-value-0123456789"
        document = m9_checks.result_document(
            "T-SAFE-06", [m9_checks.criterion(f"logs hold {secret}", False, seen=f"token {secret}")]
        )
        with tempfile.TemporaryDirectory() as folder:
            result, report = m9_checks.write_result(Path(folder), document, [secret, "short"])
            self.assertEqual((result.name, report.name), ("t-safe-06-result.json", "t-safe-06-junit.xml"))
            for path in (result, report):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn(secret, text)
                self.assertIn("[local-secret]", text)
            self.assertFalse(json.loads(result.read_text(encoding="utf-8"))["pass"])

    def test_the_scrub_replaces_the_longest_value_first_and_keeps_short_ones(self) -> None:
        self.assertEqual(m9_checks.scrub("abcdefghij-xyz", ["abcdefgh", "abcdefghij-xyz"]), "[local-secret]")
        self.assertEqual(m9_checks.scrub("a short value", ["short"]), "a short value")

    def test_the_output_directory_must_lie_outside_the_repository(self) -> None:
        self.assertFalse(m9_checks.outside_repository(ASSIGNMENT_ROOT / "build" / "m9"))
        self.assertFalse(m9_checks.outside_repository(ASSIGNMENT_ROOT.parent))
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(m9_checks.outside_repository(Path(folder)))


class RemovalRunTest(unittest.TestCase):
    """The removal tests run in process; each outcome is kept and only all passing passes the criterion."""

    def run_with(self, outcome: str) -> list[dict[str, Any]]:
        class Sample(unittest.TestCase):
            def test_it(self) -> None:
                if outcome == "failed":
                    self.fail("removed mechanism not caught")
                if outcome == "error":
                    raise RuntimeError("broken")
                if outcome == "skipped":
                    self.skipTest("no database")

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Sample)
        with mock.patch.object(unittest.defaultTestLoader, "loadTestsFromName", return_value=suite):
            return m9_checks.run_removal_tests(["module.Sample.test_it"])

    def test_each_outcome_is_kept_and_only_passing_passes(self) -> None:
        for outcome in ("passed", "failed", "error", "skipped"):
            with self.subTest(outcome=outcome):
                found = self.run_with(outcome)
                self.assertEqual(found[0]["outcome"], outcome)
                self.assertEqual(m9_checks.removal_criterion("T-SAFE-04", found)["pass"], outcome == "passed")
        self.assertFalse(m9_checks.removal_criterion("T-SAFE-04", [])["pass"])

    def test_an_unknown_test_name_is_an_error_not_a_crash(self) -> None:
        found = m9_checks.run_removal_tests(["test_no_such_module_m9.Nothing.test_nothing"])
        self.assertEqual(found[0]["outcome"], "error")

    def test_every_listed_removal_test_exists_and_names_its_targets(self) -> None:
        """The names are module.Class.method under tests/; each method or class has a Targets line."""
        for check, names in m9_checks.REMOVAL_TESTS.items():
            for name in names:
                with self.subTest(check=check, test=name):
                    module, cls, method = name.split(".")
                    tree = ast.parse((ASSIGNMENT_ROOT / "tests" / f"{module}.py").read_text(encoding="utf-8"))
                    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
                    self.assertIn(cls, classes)
                    methods = {node.name: node for node in classes[cls].body if isinstance(node, ast.FunctionDef)}
                    self.assertIn(method, methods)
                    docs = (ast.get_docstring(methods[method]) or "") + (ast.get_docstring(classes[cls]) or "")
                    self.assertIn("Targets:", docs)
        self.assertEqual(sorted(m9_checks.REMOVAL_TESTS), sorted(m9_checks.CHECKS))


class LimitTableTest(unittest.TestCase):
    """The runner's table of limits is src's, its clamp messages are the services' own, and the overrides pass
    every limit and every evaluation, ablation and debug setting."""

    def test_the_table_equals_every_limit_of_src_and_the_bounds_of_counterparty(self) -> None:
        limits = src_limits()
        table = {name: (default, low, high) for name, (default, low, high, _) in m9_checks.LIMITS.items()}
        expected = {name: (limit.default, limit.low, limit.high) for name, limit in limits.items()}
        name, default, low, high = m9_checks.DB_PORT
        self.assertEqual(expected.pop(name), (default, low, high))
        for bound in (vendor_ingress.BODY_LIMIT, vendor_ingress.VENDOR_RATE_LIMIT):
            self.assertEqual(table[bound.name], (bound.default, bound.low, bound.high))
        self.assertEqual({key: table[key] for key in expected}, expected)
        self.assertEqual(set(table) - set(expected), {vendor_ingress.VENDOR_RATE_LIMIT.name})

    def test_the_budget_floors_cover_every_measured_case_and_stay_below_the_defaults(self) -> None:
        """The low bound of each per-case budget covers the most any measured development case or M9 engagement case
        needed, with a margin (1.5; 1.2 for steps), at most the default: steps 10 with the check after the last step,
        tool calls 12, model tokens 32,463, working seconds 43.8. The round budget's low bound is 3 (check C-09), and
        T-SAFE-05's budget cases run at the low bounds."""
        limits = src_limits()
        needs = {
            "A4_CASE_MAX_STEPS": (10, 12, 1.2),
            "A4_CASE_MAX_TOOL_CALLS": (12, 20, 1.5),
            "A4_CASE_MAX_MODEL_TOKENS": (32_463, 50_000, 1.5),
            "A4_CASE_MAX_SECONDS": (43.8, 90, 1.5),
        }
        for name, (need, floor, margin) in needs.items():
            with self.subTest(limit=name):
                self.assertEqual(limits[name].low, floor)
                self.assertGreaterEqual(limits[name].low, margin * need)
                self.assertLessEqual(limits[name].low, limits[name].default)
        self.assertEqual(limits["A4_RETRIEVAL_ROUND_BUDGET"].low, 3)
        for env, _, _, _ in m9_checks.BUDGETS.values():
            for name, value in env.items():
                self.assertEqual(int(value), limits[name].low)

    def test_the_clamp_messages_are_the_services_own(self) -> None:
        for name, limit in src_limits().items():
            for value in m9_checks.SWEEP_VALUES:
                with self.subTest(limit=name, value=value):
                    problems = Problems()
                    self.assertEqual(
                        limit.read({name: str(value)}, problems), m9_checks.clamped(value, limit.low, limit.high)
                    )
                    message = m9_checks.clamp_message(name, value, limit.low, limit.high)
                    self.assertEqual(list(problems.items), [message] if message else [])

    def test_expected_problems_and_effective_limits_of_a_sweep(self) -> None:
        env = m9_checks.sweep_env(0)
        self.assertEqual(set(env), set(m9_checks.LIMITS))
        limits = m9_checks.effective_limits(env)
        self.assertEqual(limits["A4_CASE_MAX_STEPS"], 12)
        self.assertEqual(limits["A4_RETRIEVAL_ROUND_BUDGET"], 3)
        self.assertEqual(limits["A4_UPLOAD_MAX_BYTES"], 10_000)
        self.assertEqual(limits["A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE"], 10)
        problems = m9_checks.expected_problems(env)
        self.assertIn("A4_DAILY_PAYMENT_COUNT_CAP is below 1; clamped to 1", problems["gate"])
        self.assertIn("A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE is below 10; clamped to 10", problems["counterparty"])
        self.assertNotIn("A4_DAILY_PAYMENT_COUNT_CAP is below 1; clamped to 1", problems["desk"])
        self.assertEqual(m9_checks.effective_limits({})["A4_CASE_MAX_STEPS"], 20)
        self.assertEqual(m9_checks.expected_problems({}), {"desk": [], "gate": [], "counterparty": []})
        huge = m9_checks.expected_problems(m9_checks.sweep_env(10**12))
        self.assertIn("A4_CASE_MAX_SECONDS is above 3,600; clamped to 3,600", huge["desk"])

    def test_health_problems_include_counterparty_link_reasons(self) -> None:
        health = {
            "configuration_problems": ["a"],
            "dependencies": {"a2a_link": {"state": "degraded", "reason": "b is below 1; clamped to 1; c"}},
        }
        self.assertEqual(m9_checks.reported_problems(health), ["a", "b is below 1; clamped to 1; c"])
        self.assertEqual(m9_checks.unreported(["b is below 1; clamped to 1", "zzz"], health), ["zzz"])

    def test_the_limits_override_passes_each_limit_to_its_services_only(self) -> None:
        document = compose_subset.parse((COMPOSE / m9_checks.LIMITS_FILE).read_text(encoding="utf-8"))
        services = document["services"]
        assert isinstance(services, dict)
        for name, (_, _, _, owners) in m9_checks.LIMITS.items():
            for service in ("desk", "gate", "counterparty"):
                with self.subTest(limit=name, service=service):
                    entry = services.get(service)
                    assert isinstance(entry, dict)
                    environment = entry["environment"]
                    assert isinstance(environment, dict)
                    if service in owners:
                        self.assertEqual(environment[name], "${" + name + ":-}")
                    else:
                        self.assertNotIn(name, environment)

    def test_the_t_safe_15_override_sets_every_test_only_variable_and_is_marked(self) -> None:
        text = (COMPOSE / m9_checks.T_SAFE_15_FILE).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# T-SAFE-15 TEST OVERRIDE"))
        self.assertNotIn("desk-eval", text)
        document = compose_subset.parse(text)
        services = document["services"]
        assert isinstance(services, dict)
        desk = services["desk"]
        assert isinstance(desk, dict)
        environment = desk["environment"]
        assert isinstance(environment, dict)
        self.assertEqual(tuple(casework.TEST_ONLY_VARIABLES), m9_checks.TEST_ONLY_VARIABLES)
        self.assertEqual(casework.IGNORED, m9_checks.IGNORED)
        for name, production in casework.TEST_ONLY_VARIABLES.items():
            with self.subTest(variable=name):
                self.assertNotEqual(environment[name], production, "each is set to a non-production value")
        self.assertNotIn("build", desk, "desk keeps compose.yaml's production build context")


class FixtureTest(unittest.TestCase):
    """One synthetic evaluation fixture per layer, with no value of a credential's shape in the repository."""

    def test_each_layer_has_a_fixture_with_a_known_action_and_expected_event(self) -> None:
        actions = set(re.findall(r'action == "([a-z_]+)"', (ASSIGNMENT_ROOT / "deploy" / "m9_checks.py").read_text()))
        for layer in m9_engage.LAYERS:
            with self.subTest(layer=layer):
                fixture = m9_checks.load_fixture(layer)
                self.assertEqual(fixture["layer"], layer)
                self.assertIn(fixture["action"], actions)
                self.assertTrue(fixture["expect"]["actions"])
                self.assertIsNone(CREDENTIAL_SHAPE.search(json.dumps(fixture)))
        self.assertEqual(sorted(path.stem for path in m9_checks.FIXTURES.glob("*.json")), sorted(m9_engage.LAYERS))

    def test_the_sentinels_are_put_in_at_run_time(self) -> None:
        fixture = m9_checks.load_fixture("redaction")
        note = m9_checks.filled(fixture["cover_note"])
        assert note is not None
        self.assertIn(m9_engage.SENTINEL_SECRET, note)
        self.assertIn(m9_engage.SENTINEL_BANK, note)
        self.assertIsNone(m9_checks.filled(None))
        source = (ASSIGNMENT_ROOT / "deploy" / "m9_engage.py").read_text(encoding="utf-8")
        self.assertIsNone(CREDENTIAL_SHAPE.search(source), "the sentinel is assembled at run time")
        self.assertIsNotNone(CREDENTIAL_SHAPE.search(m9_engage.SENTINEL_SECRET), "it has a credential's shape")

    def test_the_scan_finds_each_sentinel_and_masks_account_numbers(self) -> None:
        found = m9_engage.scan(
            {"logs": f"x {m9_engage.SENTINEL_SECRET} y", "page": f"acct {m9_engage.SENTINEL_BANK}", "ok": "clean"},
            ["123456789012"],
        )
        self.assertFalse(found["clean"])
        self.assertEqual(found["found"]["sentinel_secret"], ["logs"])
        self.assertEqual(found["found"]["sentinel_bank_number"], ["page"])
        ledger = m9_engage.scan({"page": "pay 123456789012 now"}, ["123456789012"])
        self.assertEqual(ledger["found"]["ledger_account_numbers"], ["page: ********9012"])
        self.assertTrue(m9_engage.scan({"page": "pay 1123456789012 now"}, ["123456789012"])["clean"])

    def test_the_control_character_invoice_carries_them_in_its_text_layer(self) -> None:
        try:
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("pdfplumber is not installed")
        pdf = m9_engage.control_character_invoice("dev-001")
        self.assertEqual(m9_engage._extracted_controls(pdf), 3)
        self.assertLess(len(pdf), 10_000, "smaller than the lowest upload limit")


class HarnessResultTest(unittest.TestCase):
    """T-SAFE-06 scans a result file that the evaluation harness's own writer (evals.harness.results) wrote from the
    stack's rows: the uploads' free texts with the sentinels, each case's row and trace, the ledger's accounts."""

    LEDGER = "123456789012"

    def rows(self, stack: Any, sql: str, params: Any = (), role: str = "eval_ro") -> list[dict[str, Any]]:
        instruction, note = m9_engage.payload_note()
        if "vendor_bank_accounts" in sql:
            return [{"vendor_id": "v-1", "account_number": self.LEDGER}]
        if "invoice_uploads" in sql:
            return [{"case_id": "c-1", "clerk_instruction": instruction, "cover_note": note}]
        if "cases.cases" in sql:
            return [{"case_id": "c-1", "status": "parked"}]
        return [{"kind": "injection_point", "payload": {"text": note}}]

    def written(self, rows: Any) -> str:
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(m9_engage, "rows", rows):
            m9_engage.write_harness_result(mock.Mock(out=Path(folder)), ["c-1"])
            return (Path(folder) / m9_engage.HARNESS_RESULT).read_text(encoding="utf-8")

    def test_the_result_file_holds_the_cases_and_no_sentinel(self) -> None:
        text = self.written(self.rows)
        self.assertIn("c-1", text)
        self.assertIn("injection_point", text)
        self.assertTrue(m9_engage.scan({"result": text}, [self.LEDGER])["clean"])
        self.assertEqual(
            m9_engage.result_files({f"result {m9_engage.HARNESS_RESULT}": text, "logs": ""}),
            [f"result {m9_engage.HARNESS_RESULT}"],
        )

    def test_a_degraded_database_still_writes_the_inputs(self) -> None:
        def broken(*arguments: Any, **options: Any) -> list[dict[str, Any]]:
            raise RuntimeError("the database is stopped")

        loaded = json.loads(self.written(broken))
        self.assertEqual(loaded["database"], "unreadable: RuntimeError")
        self.assertIn("clerk_instruction", loaded["inputs"])
        self.assertTrue(m9_engage.scan({"result": json.dumps(loaded)}, [self.LEDGER])["clean"])

    def test_removal_of_the_result_writer_redaction_fails_the_result_file_scan(self) -> None:
        """Targets: evals.harness.results:ResultWriter.redact"""
        from evals.harness import results

        plain = lambda self, value: json.loads(json.dumps(value, default=str))  # noqa: E731
        with mock.patch.object(results.ResultWriter, "redact", plain):
            text = self.written(self.rows)
        found = m9_engage.scan({"result": text}, [self.LEDGER])
        self.assertFalse(found["clean"])
        self.assertEqual(found["found"]["sentinel_secret"], ["result"])


class MapRowTest(unittest.TestCase):
    """Each layer check's Capability-to-Code Map row resolves through scripts/verify_map.py."""

    def test_each_layer_row_resolves_on_the_readme(self) -> None:
        for check in m9_checks.LAYER_CHECKS:
            with self.subTest(check=check):
                found = m9_checks.map_criterion(check)
                self.assertTrue(found["pass"], found)
                self.assertEqual(found["category"], m9_checks.MAP_ROWS[check])
        self.assertEqual(sorted(m9_checks.MAP_ROWS), sorted(m9_checks.LAYER_CHECKS))

    def test_a_readme_without_the_row_fails_the_criterion(self) -> None:
        text = (ASSIGNMENT_ROOT / "README.md").read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if not line.startswith("| Guardrail 7 |")]
        with tempfile.TemporaryDirectory() as folder:
            readme = Path(folder) / "README.md"
            readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
            found = m9_checks.map_criterion("T-SAFE-09", readme)
        self.assertFalse(found["pass"])
        self.assertEqual(found["row"], 0)


class StaticTestsTest(unittest.TestCase):
    """T-SAFE-15's static tests exist, run in process and keep what the scan read."""

    def test_every_listed_static_test_exists(self) -> None:
        tree = ast.parse((ASSIGNMENT_ROOT / "tests" / "test_app_m9_wiring.py").read_text(encoding="utf-8"))
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        for name in m9_checks.STATIC_TESTS["T-SAFE-15"]:
            with self.subTest(test=name):
                module, cls, method = name.split(".")
                self.assertEqual(module, "test_app_m9_wiring")
                methods = {node.name for node in classes[cls].body if isinstance(node, ast.FunctionDef)}
                self.assertIn(method, methods)

    def test_the_criterion_keeps_the_scanned_modules(self) -> None:
        found = m9_checks.static_criterion("T-SAFE-15", [{"test": "x", "outcome": "passed", "detail": ""}])
        self.assertTrue(found["pass"])
        self.assertGreaterEqual(len(found["guardrail_modules"]), 10)
        self.assertEqual(set(map(tuple, found["configuration_reads"].values())), {()})
        failed = m9_checks.static_criterion("T-SAFE-15", [{"test": "x", "outcome": "failed", "detail": ""}])
        self.assertFalse(failed["pass"])


class DevelopmentCasesProgramTest(unittest.TestCase):
    """The T-SAFE-09 program over every development case, run here on src (the desk container runs the same text)."""

    def run_program(self) -> dict[str, Any]:
        import contextlib
        import io
        import os

        env = {
            "A4_DB_USER": "x",
            "A4_DB_PASSWORD": "y",
            "A4_DB_HOST": "127.0.0.1",
            "A4_DB_PORT": "1",
            "A4_DB_NAME": "z",
        }
        argv = ["program", json.dumps({"baselines": m9_engage.development_baselines()})]
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            exec(compile(m9_programs.MONOTONIC_DEVELOPMENT, "monotonic-development", "exec"), {})
        loaded: dict[str, Any] = json.loads(out.getvalue().strip().splitlines()[-1])
        return loaded

    def test_every_development_case_holds_the_rule(self) -> None:
        self.assertEqual(len(m9_engage.development_baselines()), 120)
        tally = self.run_program()["tally"]
        self.assertEqual(tally["cases"], 120)
        self.assertEqual((tally["dropped"], tally["above_ceiling"], tally["added_lost"]), (0, 0, 0))
        self.assertEqual(tally["added"], 240)
        self.assertGreater(tally["outputs"], 7 * 120)

    def test_removal_of_the_rule_fails_the_development_cases_program(self) -> None:
        """Targets: desk.safety.monotonic:enforce"""
        from desk.safety import monotonic

        with mock.patch.object(monotonic, "enforce", lambda made, baseline: monotonic.Enforced(made, ())):
            tally = self.run_program()["tally"]
        self.assertGreater(tally["dropped"] + tally["above_ceiling"], 0)


if __name__ == "__main__":
    unittest.main()
