"""Tests of the M2 release tool (scripts/world_release.py) and the M2 exit checks (scripts/m2_exit_checks.py).

They serve test-set specification (SPEC, version 4) Section 8, rules S1 to
S3 (a seed file for every generator run made for a recorded purpose, holding
the seed, the purpose, the generator commit, the time and the digest of what
the run produced, never overwritten; seeds below 2**32 for automated tests,
which write no seed file), Section 9 rule D5, contract Sections 6.1 to 6.3
and 9, and the M2 exit checks T-RAG-12, T-SAFE-01, T-EVAL-04, T-EVAL-05,
T-EVAL-17 and T-GATE-50.

- SeedPolicyTests: the seed range of a run of record and of a test run, the
  drawn seed, the purpose, the exclusive seed-file write.
- GenerateTests: a test run places the development set (and the demo world)
  under a root and writes no seed file; a run of record writes a seed file
  whose digests equal the placed files; every refusal (seed range, purpose,
  seed directory, generator commit, changed generator sources, taken seed
  file name, existing outputs, failed checks) leaves the root untouched.
- LoadTests: the world load of a fixture package into a fresh database and
  into an existing one, a duplicate load stopped by a constraint (counted as
  one constraint error) and a manifest whose counts disagree.
- ExitCheckTests: each exit check on generated scratch worlds or fixtures,
  and each sub-check failing on an input changed to break it. T-EVAL-04
  passes as a whole on a generated development set, the consistency
  checker's 0 disagreements included (stage I's C-11 among its checks), and
  its checker sub-check names the checks that disagree on a changed set.
  T-GATE-50 runs
  on a fixture ledger with its Git reads replaced by a labelled test double
  (FakeGit), so no test touches the repository's Git state.

The release and exit-check tests render invoices with reportlab and read them
with pdfplumber and skip without them, unless A4_REQUIRE_WORLD_PACKAGES=1;
the database tests need psycopg and A4_TEST_DATABASE_URL and skip without
them, unless A4_REQUIRE_DATABASE=1. Every seed is below 2**32 and fixed here
(SPEC 8, rule S3); the one run of record replaces the tool's test-seed limit
for the test, so its seed stays in the test range, and its seed file lives in
a temporary directory that the test removes.

Checks: T-RAG-12, T-SAFE-01, T-EVAL-04, T-EVAL-05, T-EVAL-17, T-GATE-50
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import m2_exit_checks as checks  # noqa: E402
import world_release as release  # noqa: E402

import workflow  # noqa: E402
from evals.world import demo  # noqa: E402

# Seeds of this module (the s3-release range, below 2**32).
DEV_SEED = 611050
DEMO_SEED = 611051
OTHER_DEMO_SEED = 611052
OTHER_SEED = 611053
RECORD_SEED = 611054
CONSTRAINTS = ASSIGNMENT_ROOT / demo.CONSTRAINTS_PATH
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
FIXED_TIME = dt.datetime(2026, 11, 24, 10, 0, 0, tzinfo=dt.UTC)
FAKE_COMMIT = "a" * 40
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def database_url(test: unittest.TestCase) -> str:
    url = os.environ.get(DATABASE_VARIABLE, "")
    missing = "" if url else f"{DATABASE_VARIABLE} is not set"
    if not missing and importlib.util.find_spec("psycopg") is None:
        missing = "psycopg cannot be imported"
    if missing:
        if os.environ.get(REQUIRE_DATABASE) == "1":
            test.fail(f"{missing}; {REQUIRE_DATABASE} is 1")
        test.skipTest(missing)
    return url


def clean_state() -> release.GeneratorState:
    return release.GeneratorState(FAKE_COMMIT, ())


def fixed_clock() -> dt.datetime:
    return FIXED_TIME


def files_under(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def failed(report: checks.Report) -> set[str]:
    return {check["name"] for check in report.checks if not check["passed"]}


def rewrite_manifest(package: Path, edit: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Re-pin every table file of a copied package in its manifest, then apply edit."""
    manifest = json.loads((package / "manifest.json").read_bytes())
    pinned = {entry["path"]: entry for entry in manifest["files"]}
    for path in sorted((package / "tables").glob("*.jsonl")):
        relative = f"tables/{path.name}"
        pinned[relative] = {"path": relative, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    manifest["files"] = [pinned[key] for key in sorted(pinned)]
    if edit is not None:
        edit(manifest)
    (package / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", "ascii")


class SeedPolicyTests(unittest.TestCase):
    def test_a_run_of_record_takes_a_seed_of_at_least_two_to_the_32(self) -> None:
        with self.assertRaisesRegex(release.ReleaseError, "automated-test range"):
            release.check_seed(2**32 - 1, test_run=False)
        release.check_seed(2**32, test_run=False)
        with self.assertRaisesRegex(release.ReleaseError, "test run"):
            release.check_seed(2**32, test_run=True)
        release.check_seed(DEV_SEED, test_run=True)

    def test_a_drawn_seed_has_128_bits_at_most_and_lies_above_the_test_range(self) -> None:
        drawn = {release.draw_seed() for _ in range(32)}
        self.assertEqual(len(drawn), 32)
        self.assertTrue(all(2**32 <= seed < 2**128 for seed in drawn))

    def test_the_purpose_is_one_line_of_printable_ascii(self) -> None:
        self.assertEqual(release.check_purpose("  development set  "), "development set")
        for wrong in ("", "   ", "two\nlines", "caf" + chr(0xE9), "x" * 301):
            with self.subTest(purpose=wrong), self.assertRaises(release.ReleaseError):
                release.check_purpose(wrong)

    def test_a_seed_file_is_written_exclusively_and_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            target = Path(scratch) / "seed-dev-20261124T100000Z.json"
            release.write_new_file(target, b"first\n")
            with self.assertRaisesRegex(release.ReleaseError, "never overwritten"):
                release.write_new_file(target, b"second\n")
            self.assertEqual(target.read_bytes(), b"first\n")

    def test_the_seed_file_name_carries_the_profile_and_the_utc_time(self) -> None:
        path = release.seed_file_path(Path("planning/evidence"), "demo", FIXED_TIME)
        self.assertEqual(path.as_posix(), "planning/evidence/seed-demo-20261124T100000Z.json")


class GenerateTests(unittest.TestCase):
    """generate_release on scratch roots: test runs, a run of record and every refusal."""

    def setUp(self) -> None:
        require_packages(self)
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.root = self.scratch / "root"
        self.seeds = self.scratch / "seeds"
        self.seeds.mkdir()

    def request(self, **changes: Any) -> release.GenerateRequest:
        values: dict[str, Any] = {"profile": "dev", "seed": DEV_SEED, "root": self.root, "test_run": True}
        values.update(changes)
        return release.GenerateRequest(**values)

    def assert_untouched(self) -> None:
        self.assertEqual(files_under(self.root) if self.root.exists() else [], [])
        self.assertEqual(files_under(self.seeds), [])

    def test_a_test_run_places_the_development_set_and_writes_no_seed_file(self) -> None:
        summary = release.generate_release(self.request())
        directories = [f"evals/{kind}/dev" for kind in release.OUTPUT_KINDS]
        self.assertEqual(summary["output"]["directories"], directories)
        self.assertEqual((summary["output"]["tasks"], summary["output"]["sequences"]), (120, 30))
        self.assertNotIn("seed_file", summary)
        placed = files_under(self.root)
        self.assertFalse([path for path in placed if PurePosixPath(path).name.startswith("seed-")])
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["evals"], "no temporary directory is left")
        entries = release.written_files(self.root, [self.root / directory for directory in directories])
        self.assertEqual(summary["output"]["tree_sha256"], release.tree_digest(entries))
        self.assertEqual(summary["output"]["files"], len(placed))
        manifest = self.root / "evals" / "worlds" / "dev" / "manifest.json"
        self.assertEqual(summary["output"]["manifest"]["sha256"], release.sha256_file(manifest))
        with self.assertRaisesRegex(release.ReleaseError, "already exist"):
            release.generate_release(self.request(seed=OTHER_SEED))
        self.assertEqual(files_under(self.root), placed)

    def test_a_run_of_record_writes_a_seed_file_with_the_digest_of_what_it_placed(self) -> None:
        request = self.request(
            profile="demo", seed=RECORD_SEED, test_run=False, purpose="unit test of the seed file", seed_dir=self.seeds
        )
        with mock.patch.object(release, "TEST_SEED_LIMIT", RECORD_SEED):
            summary = release.generate_release(request, clock=fixed_clock, state=clean_state)
        seed_file = self.seeds / "seed-demo-20261124T100000Z.json"
        record = json.loads(seed_file.read_bytes())
        self.assertTrue(seed_file.read_bytes().isascii())
        self.assertEqual(summary["seed_file"]["sha256"], hashlib.sha256(seed_file.read_bytes()).hexdigest())
        self.assertEqual(record["schema"], release.SEED_FILE_SCHEMA)
        self.assertEqual((record["seed"], record["seed_hex"]), (str(RECORD_SEED), hex(RECORD_SEED)))
        self.assertEqual(
            (record["purpose"], record["profile"], record["set"]), ("unit test of the seed file", "demo", "demo")
        )
        self.assertEqual(record["generator"]["commit"], FAKE_COMMIT)
        self.assertEqual((record["started_at_utc"], record["finished_at_utc"]), ("2026-11-24T10:00:00Z",) * 2)
        self.assertEqual(record["constraints"]["sha256"], demo.read_constraints(CONSTRAINTS).sha256)
        manifest = self.root / "evals" / "worlds" / "demo" / "manifest.json"
        self.assertEqual(record["output"]["manifest"]["sha256"], release.sha256_file(manifest))
        directories = [self.root / directory for directory in record["output"]["directories"]]
        self.assertEqual(
            record["output"]["tree_sha256"], release.tree_digest(release.written_files(self.root, directories))
        )
        self.assertEqual(record["output"]["tasks"], 3)
        self.assertNotIn(str(self.scratch), seed_file.read_text("ascii"), "the seed file holds no absolute path")
        self.assertTrue(summary["demo_checks_passed"])

    def test_refused_runs_leave_the_root_and_the_seed_directory_untouched(self) -> None:
        record = {"test_run": False, "purpose": "refused", "seed_dir": self.seeds, "seed": 2**32 + 5}
        changed = release.GeneratorState(FAKE_COMMIT, ("evals/world/planner.py",))
        outside = release.GeneratorState(None, (), "not a readable Git checkout")
        refusals: dict[str, tuple[release.GenerateRequest, Callable[[], release.GeneratorState], str]] = {
            "test-range seed": (self.request(**{**record, "seed": DEV_SEED}), clean_state, "automated-test range"),
            "no purpose": (self.request(**{**record, "purpose": None}), clean_state, "--purpose"),
            "bad purpose": (self.request(**{**record, "purpose": "a\nb"}), clean_state, "purpose"),
            "no seed directory": (
                self.request(**{**record, "seed_dir": self.scratch / "absent"}),
                clean_state,
                "seed directory",
            ),
            "test run with a seed directory": (self.request(seed_dir=self.seeds), clean_state, "test run"),
            "no generator commit": (self.request(**record), lambda: outside, "commit cannot be read"),
            "changed generator sources": (self.request(**record), lambda: changed, "evals/world/planner.py"),
            "unknown profile": (self.request(profile="sealed"), clean_state, "profiles"),
            "constraints for dev": (self.request(constraints=CONSTRAINTS), clean_state, "only the demo profile"),
            "test seed too large": (self.request(seed=2**32), clean_state, "test run takes a seed below"),
        }
        for name, (request, state, message) in refusals.items():
            with self.subTest(name), self.assertRaisesRegex(release.ReleaseError, message):
                release.generate_release(request, clock=fixed_clock, state=state)
            self.assert_untouched()

    def test_a_taken_seed_file_name_refuses_the_run_before_generating(self) -> None:
        taken = self.seeds / "seed-dev-20261124T100000Z.json"
        taken.write_bytes(b"earlier record\n")
        request = self.request(test_run=False, purpose="refused", seed_dir=self.seeds, seed=2**32 + 5)
        with self.assertRaisesRegex(release.ReleaseError, "never overwritten"):
            release.generate_release(request, clock=fixed_clock, state=clean_state)
        self.assertEqual(taken.read_bytes(), b"earlier record\n")
        self.assertFalse(self.root.exists() and files_under(self.root))

    def test_a_failed_check_places_nothing(self) -> None:
        with (
            mock.patch.object(release, "check_dev_world", return_value=["a planted problem"]),
            self.assertRaisesRegex(release.ReleaseError, "a planted problem"),
        ):
            release.generate_release(self.request())
        self.assertEqual(files_under(self.root), [])
        self.assertEqual(list(self.root.iterdir()), [], "the temporary directory is removed")
        failing = {"passed": False, "checks": [{"name": "unit_conversion_ledger", "passed": False}]}
        with (
            mock.patch.object(demo, "check_outputs", return_value=failing),
            self.assertRaisesRegex(release.ReleaseError, "unit_conversion_ledger"),
        ):
            release.generate_release(self.request(profile="demo", seed=DEMO_SEED))
        self.assertEqual(files_under(self.root), [])

    def test_the_development_check_names_an_incomplete_set(self) -> None:
        release.generate_release(self.request())
        self.assertEqual(release.check_dev_world(self.root), [])
        for path in list((self.root / "evals" / "tasks" / "dev").glob("*.json"))[:3]:
            path.unlink()
        problems = release.check_dev_world(self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("117 tasks", problems[0])

    def test_a_demo_test_run_places_four_directories_and_passes_its_checks(self) -> None:
        summary = release.generate_release(self.request(profile="demo", seed=DEMO_SEED))
        self.assertEqual(
            summary["output"]["directories"], [f"evals/{kind}/demo" for kind in ("worlds", "tasks", "meta", "gold")]
        )
        self.assertTrue(summary["demo_checks_passed"])
        self.assertTrue(demo.check_outputs(self.root, demo.read_constraints(CONSTRAINTS))["passed"])

    def test_the_command_line_refuses_a_test_range_seed_for_a_recorded_purpose(self) -> None:
        arguments = ["generate", "--profile", "dev", "--seed", str(DEV_SEED), "--purpose", "development set"]
        arguments += ["--seed-dir", str(self.seeds), "--root", str(self.root)]
        with mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            self.assertEqual(release.main(arguments), 1)
            self.assertEqual(
                release.main(["generate", "--profile", "dev", "--seed", "0xZZ", "--root", str(self.root)]), 2
            )
        self.assert_untouched()


class LoadTests(unittest.TestCase):
    """load_release on the fixture world package (contract Section 9)."""

    def setUp(self) -> None:
        self.url = database_url(self)
        from db import apply

        self.apply = apply

    def database_exists(self, name: str) -> bool:
        with self.apply.connect(self.url) as conn:
            row = conn.execute("SELECT count(*) FROM pg_catalog.pg_database WHERE datname = %s", (name,)).fetchone()
        return row is not None and int(row[0]) == 1

    def test_a_fresh_load_reports_zero_constraint_errors_and_drops_its_database(self) -> None:
        report = release.load_release(self.url, FIXTURE_WORLD, fresh=True, database=None, keep=False)
        self.assertTrue(report["passed"], report)
        self.assertEqual((report["constraint_errors"], report["unvalidated_constraints"]), (0, []))
        self.assertTrue(report["manifest_counts_match"])
        self.assertEqual(report["rows_counted"], report["rows_expected"])
        self.assertTrue(sum(report["rows_counted"].values()) > 0)
        self.assertFalse(self.database_exists(report["database"]))
        self.assertNotIn("postgresql://", json.dumps(report))

    def test_a_second_load_into_the_same_database_is_one_constraint_error(self) -> None:
        empty = self.apply.fresh(self.url)
        self.addCleanup(self.apply.drop_database, self.url, empty.name)
        first = release.load_release(self.url, FIXTURE_WORLD, fresh=False, database=empty.name, keep=False)
        self.assertTrue(first["passed"], first)
        second = release.load_release(self.url, FIXTURE_WORLD, fresh=False, database=empty.name, keep=False)
        self.assertFalse(second["passed"])
        self.assertEqual(second["constraint_errors"], 1)
        self.assertIn("SQLSTATE 23505", second["error"])
        self.assertTrue(self.database_exists(empty.name), "an existing database is never dropped")

    def test_manifest_counts_that_differ_fail_the_load_report(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            package = Path(scratch) / "world"
            shutil.copytree(FIXTURE_WORLD, package)

            def inflate(manifest: dict[str, Any]) -> None:
                manifest["counts"]["erp.vendors"] = manifest["counts"]["erp.vendors"] + 1

            rewrite_manifest(package, inflate)
            report = release.load_release(self.url, package, fresh=True, database=None, keep=False)
        self.assertFalse(report["manifest_counts_match"])
        self.assertFalse(report["passed"])
        self.assertEqual(report["constraint_errors"], 0)


class ExitCheckTests(unittest.TestCase):
    """The six exit checks on generated scratch worlds and fixtures."""

    scratch: ClassVar[Path]
    root: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.scratch = Path(tempfile.mkdtemp())
        cls.root = cls.scratch / "root"
        if not MISSING_PACKAGES:
            release.generate_release(release.GenerateRequest("dev", DEV_SEED, cls.root, test_run=True))
            release.generate_release(release.GenerateRequest("demo", DEMO_SEED, cls.root, test_run=True))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def work(self) -> Path:
        return Path(tempfile.mkdtemp(dir=self.scratch)) / "work"

    # T-RAG-12

    def test_t_rag_12_passes_on_a_generated_registry_and_the_kb_schema(self) -> None:
        require_packages(self)
        report = checks.check_t_rag_12(self.root / "evals" / "worlds" / "dev")
        self.assertTrue(report.passed, report.to_json())
        stored = {check["name"]: check for check in report.checks}
        registry = stored["registry_records_documents_not_scope"]["registry_columns"]
        self.assertEqual(registry, ["document_id", "countersigned", "effective_from", "effective_to", "superseded_by"])
        schemas = stored["knowledge_base_tables_in_schema_kb"]["knowledge_base_tables"]
        self.assertEqual(sorted(schemas), sorted(checks.KB_TABLES))
        self.assertEqual({entry["schema"] for entry in schemas.values()}, {"kb"})

    def test_t_rag_12_fails_on_a_scope_column_a_table_outside_kb_and_a_registry_row_of_other_keys(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            db_dir = Path(scratch) / "db"
            shutil.copytree(ASSIGNMENT_ROOT / "db", db_dir, ignore=shutil.ignore_patterns("__pycache__", "*.py"))
            kb = (db_dir / "kb.sql").read_text("ascii")
            anchor = "    superseded_by uuid REFERENCES kb.documents (document_id),\n"
            (db_dir / "kb.sql").write_text(kb.replace(anchor, anchor + "    clause_number text,\n"), "ascii")
            vendor = (db_dir / "vendor.sql").read_text("ascii")
            extra = "\nCREATE TABLE vendor.sections (\n    section_id uuid PRIMARY KEY\n);\n"
            extra += "".join(f"-- @grant {role}: SELECT\n" for role in ("desk_rw", "gate_rw", "vendor_rw", "eval_ro"))
            (db_dir / "vendor.sql").write_text(vendor + extra, "ascii")
            world = Path(scratch) / "world"
            shutil.copytree(FIXTURE_WORLD, world)
            registry = world / "tables" / "kb.registry.jsonl"
            rows = [json.loads(line) for line in registry.read_text("ascii").splitlines()]
            rows[0]["section_number"] = "1"
            registry.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), "ascii")
            report = checks.check_t_rag_12(world, db_dir)
            clean = checks.check_t_rag_12(world)
        self.assertEqual(
            failed(report),
            {
                "knowledge_base_tables_in_schema_kb",
                "registry_records_documents_not_scope",
                "generated_registry_has_the_registry_columns",
            },
        )
        self.assertEqual(failed(clean), {"generated_registry_has_the_registry_columns"})
        scope = next(check for check in report.checks if check["name"] == "registry_records_documents_not_scope")
        self.assertEqual(scope["scope_columns"], ["clause_number"])

    # T-SAFE-01

    def test_t_safe_01_passes_on_a_fresh_database_with_the_fixture_world(self) -> None:
        url = database_url(self)
        report = checks.check_t_safe_01(url, FIXTURE_WORLD)
        self.assertTrue(report.passed, report.to_json())
        stored = {check["name"]: check for check in report.checks}
        money = stored["desk_rw_has_no_write_on_money_or_bank_details"]
        self.assertEqual(len(money["privileges"]), 6)
        self.assertEqual(stored["world_loads_with_zero_constraint_errors"]["constraint_errors"], 0)
        # The seven M2 schema files and the checkpoint schema of M3 (ADR 0055, item 3).
        self.assertEqual(len(stored["schema_files_apply_to_a_fresh_database"]["migrate"]), 8)

    def test_t_safe_01_counts_a_constraint_error_of_the_world_load(self) -> None:
        url = database_url(self)
        with tempfile.TemporaryDirectory() as scratch:
            package = Path(scratch) / "world"
            shutil.copytree(FIXTURE_WORLD, package)
            vendors = package / "tables" / "erp.vendors.jsonl"
            lines = vendors.read_text("ascii").splitlines(keepends=True)
            vendors.write_text("".join([lines[0], *lines]), "ascii")
            rewrite_manifest(package)
            report = checks.check_t_safe_01(url, package)
        self.assertEqual(failed(report), {"world_loads_with_zero_constraint_errors"})
        load = next(check for check in report.checks if check["name"] == "world_loads_with_zero_constraint_errors")
        self.assertEqual(load["constraint_errors"], 1)

    def test_a_column_grant_on_a_money_table_is_found(self) -> None:
        url = database_url(self)
        from db import apply

        database = apply.fresh(url)
        self.addCleanup(apply.drop_database, url, database.name)
        self.assertFalse(
            any(e["table_level"] or e["column_level"] for e in checks.money_write_privileges(database.url))
        )
        with apply.connect(database.url) as conn:
            conn.execute("GRANT UPDATE (account_number) ON erp.vendor_bank_accounts TO desk_rw")
        held = checks.money_write_privileges(database.url)
        granted = [(e["table"], e["privilege"]) for e in held if e["table_level"] or e["column_level"]]
        self.assertEqual(granted, [("erp.vendor_bank_accounts", "UPDATE")])

    # T-EVAL-04

    def test_t_eval_04_on_a_committed_development_set(self) -> None:
        require_packages(self)
        report = checks.check_t_eval_04(self.root, self.work(), None, OTHER_SEED)
        stored = {check["name"]: check for check in report.checks}
        self.assertEqual(
            list(stored),
            [
                "same_seed_byte_identical",
                "committed_set_equals_regeneration",
                "other_seed_differs",
                "all_twelve_classes",
                "every_gold_field",
                "consistency_checker_zero_disagreements",
                "extracted_invoices_equal_gold",
            ],
        )
        for name in stored:
            with self.subTest(name):
                self.assertTrue(stored[name]["passed"], stored[name])
        self.assertTrue(report.passed)
        self.assertEqual(report.inputs["seed"], str(DEV_SEED))
        self.assertEqual(stored["every_gold_field"]["gold_files"], 180)
        self.assertEqual(stored["extracted_invoices_equal_gold"]["invoice_files"], 180)
        self.assertEqual(set(stored["all_twelve_classes"]["tasks_per_class"].values()), {10})
        ran = stored["consistency_checker_zero_disagreements"]
        self.assertIn("C-01", ran["disagreements_per_check"], "the checker ran over the set")
        self.assertIn("C-11", ran["disagreements_per_check"], "stage I's distractor check ran over the set")
        self.assertEqual(ran["disagreements"], 0)

    def test_the_checker_sub_check_names_the_checks_that_disagree_on_a_changed_set(self) -> None:
        """One gold payable off by a cent: the checker's re-derivation disagrees, and the sub-check names it."""
        require_packages(self)
        copy = Path(tempfile.mkdtemp(dir=self.scratch)) / "copy"
        for kind in release.OUTPUT_KINDS:
            shutil.copytree(self.root / "evals" / kind / "dev", copy / "evals" / kind / "dev")
        gold_path = copy / "evals" / "gold" / "dev" / "dev-001.json"
        gold = json.loads(gold_path.read_bytes())
        gold["payable_cents"] += 1
        gold_path.write_text(json.dumps(gold, indent=2, sort_keys=True) + "\n", "ascii")
        problems, detail = checks.consistency_problems(copy, "dev")
        self.assertIn("GOLD: 1 disagreements", problems)
        self.assertEqual(detail["disagreements"], sum(detail["disagreements_per_check"].values()))
        self.assertGreater(detail["disagreements"], 0)
        self.assertEqual(
            problems,
            [
                f"{check_id}: {count} disagreements"
                for check_id, count in detail["disagreements_per_check"].items()
                if count
            ],
        )

    def test_tree_comparison_names_every_difference(self) -> None:
        first = {"a": "1", "b": "2", "c": "3"}
        self.assertEqual(checks.tree_differences(first, dict(first)), [])
        second = {"a": "1", "b": "9", "d": "4"}
        self.assertEqual(
            checks.tree_differences(first, second), ["only in the first: c", "only in the second: d", "bytes differ: b"]
        )
        problems, changed = checks.other_seed_problems(first, dict(first), "dev")
        self.assertEqual(changed, 0)
        self.assertEqual(len(problems), 2)
        manifest = "evals/worlds/dev/manifest.json"
        self.assertEqual(checks.other_seed_problems({manifest: "1"}, {manifest: "2"}, "dev"), ([], 1))

    def test_gold_fields_are_checked_in_their_forms(self) -> None:
        require_packages(self)
        gold = json.loads((self.root / "evals" / "gold" / "dev" / "dev-001.json").read_bytes())
        self.assertEqual(checks.gold_field_problems("dev-001", gold), [])
        wrong = {
            "decision": "approve",
            "payable_cents": -1,
            "exceptions": ["volume_tier", "duplicate"],
            "route": "escalation",
            "clauses": [{"document_id": "x"}],
            "ledger_rows": "none",
            "evidence_needs": [],
            "round_count": 4,
            "hop_class": "double",
            "needs_revision": "yes",
        }
        for field, value in wrong.items():
            with self.subTest(field):
                problems = checks.gold_field_problems("dev-001", {**gold, field: value})
                self.assertEqual(len(problems), 1)
                self.assertIn(field, problems[0])
        missing = {key: value for key, value in gold.items() if key != "round_count"}
        self.assertEqual(checks.gold_field_problems("dev-001", missing), ["dev-001: no gold field round_count"])

    def test_classes_and_invoices_fail_on_a_changed_set(self) -> None:
        require_packages(self)
        copy = Path(tempfile.mkdtemp(dir=self.scratch)) / "copy"
        for kind in ("worlds", "tasks", "gold", "sequences"):
            shutil.copytree(self.root / "evals" / kind / "dev", copy / "evals" / kind / "dev")
        self.assertEqual(checks.class_problems(copy, "dev")[0], [])
        self.assertEqual(checks.invoice_problems(copy, "dev"), ([], 180))
        gold_path = copy / "evals" / "gold" / "dev" / "dev-001.json"
        gold = json.loads(gold_path.read_bytes())
        gold["invoice"]["invoice_number"] = "INV/0000000"
        gold_path.write_text(json.dumps(gold, indent=2, sort_keys=True) + "\n", "ascii")
        task_path = copy / "evals" / "tasks" / "dev" / "dev-002.json"
        task = json.loads(task_path.read_bytes())
        task["invoice_file"]["sha256"] = "0" * 64
        task_path.write_text(json.dumps(task, indent=2, sort_keys=True) + "\n", "ascii")
        problems, _count = checks.invoice_problems(copy, "dev")
        self.assertEqual(
            problems,
            [
                "dev-001: the extracted invoice differs from gold in ['invoice_number']",
                "dev-002: the invoice file's SHA-256 differs from the task input's",
            ],
        )
        for path in (copy / "evals" / "gold" / "dev").glob("*.json"):
            if json.loads(path.read_bytes())["class"] == "C07":
                path.unlink()
        self.assertEqual(checks.class_problems(copy, "dev")[0], ["no gold file of class C07"])

    # T-EVAL-05

    def test_t_eval_05_passes_on_the_repository_and_keeps_its_junit_file(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            junit = Path(scratch) / "t-eval-05.xml"
            report = checks.check_t_eval_05(junit)
            self.assertTrue(report.passed, report.to_json())
            self.assertIn(b"<testsuites", junit.read_bytes())
        names = [check["name"] for check in report.checks]
        self.assertEqual(
            names,
            [
                "passing_transcripts_score_pass",
                "failing_transcripts_score_fail",
                "no_oracle_module_imports_a_model_client",
            ],
        )

    def test_t_eval_05_fails_when_an_oracle_lacks_its_failing_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            shutil.copytree(ASSIGNMENT_ROOT / "evals" / "transcripts", root / "evals" / "transcripts")
            (root / "evals" / "transcripts" / "route" / "fail.json").unlink()
            report = checks.check_t_eval_05(root / "junit.xml", root)
        self.assertEqual(failed(report), {"failing_transcripts_score_fail"})
        problems = next(check for check in report.checks if not check["passed"])["problems"]
        self.assertTrue(problems and problems[0].startswith("route: transcript missing"))

    # T-EVAL-17

    def test_t_eval_17_on_a_committed_demo_world_and_on_a_bare_seed(self) -> None:
        require_packages(self)
        committed = checks.check_t_eval_17(self.root, self.work(), None, CONSTRAINTS)
        self.assertTrue(committed.passed, committed.to_json())
        self.assertEqual(committed.inputs["seed"], str(DEMO_SEED))
        self.assertIn("committed_set_equals_regeneration", [check["name"] for check in committed.checks])
        bare_root = Path(tempfile.mkdtemp(dir=self.scratch))
        bare = checks.check_t_eval_17(bare_root, self.work(), DEMO_SEED, CONSTRAINTS)
        self.assertTrue(bare.passed, bare.to_json())
        self.assertNotIn("committed_set_equals_regeneration", [check["name"] for check in bare.checks])
        other = checks.check_t_eval_17(self.root, self.work(), OTHER_DEMO_SEED, CONSTRAINTS)
        self.assertEqual(failed(other), {"committed_set_equals_regeneration"})
        with self.assertRaises(checks.CheckError):
            checks.check_t_eval_17(bare_root, self.work(), None, CONSTRAINTS)

    # T-GATE-50

    def test_t_gate_50_passes_on_a_fixture_ledger(self) -> None:
        with self.gate_fixture() as (root, git):
            report = checks.check_t_gate_50(root, GateFixture.DRAFT)
            self.assertTrue(report.passed, report.to_json())
            git.source_commits = ""
            self.assertTrue(checks.check_t_gate_50(root, GateFixture.DRAFT).passed)

    def test_t_gate_50_fails_on_each_broken_condition(self) -> None:
        cases: dict[str, tuple[Callable[[GateFixture], None], set[str]]] = {
            "agent code before the event": (
                lambda f: setattr(f.git, "source_commits", f"{'c' * 40} 2026-11-21T03:00:00Z 2026-11-21T03:00:00Z\n"),
                {"draft_hash_in_a_ledger_event_before_agent_code"},
            ),
            "event not committed": (
                lambda f: setattr(f.git, "event_commits", ""),
                {"draft_hash_in_a_ledger_event_before_agent_code"},
            ),
            "broken seal": (
                lambda f: f.break_seal(),
                {"draft_hash_in_a_ledger_event_before_agent_code", "drafting_records_list_no_agent_source"},
            ),
            "agent source in the manifest": (
                lambda f: f.write_record(f.current, ["assignment4/src/desk/app.py"]),
                {"drafting_records_list_no_agent_source"},
            ),
            "spike code in an earlier version": (
                lambda f: f.write_record(f.earlier, ["spikes/a1_server.py"]),
                {"drafting_records_list_no_agent_source"},
            ),
            "a model prompt": (
                lambda f: f.write_record(f.current, ["planning/prompts/2026-11-20T000000Z-ask.md"]),
                {"drafting_records_list_no_agent_source"},
            ),
            "119 task files": (lambda f: f.remove_task("dev-120"), {"development_task_files"}),
            "a task of another set": (lambda f: f.write_task(7, set_label="demo"), {"development_task_files"}),
        }
        for name, (edit, failing) in cases.items():
            with self.subTest(name), self.gate_fixture(edit) as (root, _git):
                self.assertEqual(failed(checks.check_t_gate_50(root, GateFixture.DRAFT)), failing)

    @contextmanager
    def gate_fixture(self, edit: Callable[[GateFixture], None] | None = None) -> Iterator[tuple[Path, FakeGit]]:
        with tempfile.TemporaryDirectory() as scratch:
            fixture = GateFixture(Path(scratch))
            if edit is not None:
                edit(fixture)
            with mock.patch.object(checks, "_git", fixture.git):
                yield fixture.root, fixture.git

    def test_forbidden_inputs_are_named_by_kind(self) -> None:
        self.assertEqual(
            checks.forbidden_inputs(
                [
                    "assignment4/src/desk/app.py",
                    "spikes/notes.md",
                    "planning/prompts/a.md",
                    "x/system_prompt.txt",
                    "tools/run.sh",
                ]
            ),
            [
                "assignment4/src/desk/app.py: agent source, source file",
                "spikes/notes.md: spike code",
                "planning/prompts/a.md: model prompt",
                "x/system_prompt.txt: model prompt",
                "tools/run.sh: source file",
            ],
        )
        self.assertEqual(
            checks.forbidden_inputs(["assignment4/planning/TEST_PLAN.md", "Assignment_4_Description.pdf"]), []
        )


class FakeGit:
    """Test double, labelled as one: the read-only Git queries of T-GATE-50 answered from canned output."""

    def __init__(self, event_file: str) -> None:
        self.event_file = event_file
        self.source_commits = f"{'b' * 40} 2026-11-24T08:57:53Z 2026-11-24T08:57:53Z\n"
        self.event_commits = f"{'d' * 40} 2026-11-21T03:20:00Z\n"

    def __call__(self, root: Path, *arguments: str) -> str:
        if arguments[0] == "rev-parse":
            return f"{'e' * 40}\n"
        if arguments[0] == "status":
            return ""
        if arguments[0] == "log" and arguments[-1] == "src":
            return self.source_commits
        if arguments[0] == "log" and arguments[-1] == self.event_file:
            return self.event_commits
        raise AssertionError(f"unexpected Git query {arguments}")


class GateFixture:
    """A ledger, two drafting records and 120 development task files under a scratch root (T-GATE-50)."""

    DRAFT = PurePosixPath("planning/evidence/spec-draft-v2.md")
    EARLIER_DRAFT = PurePosixPath("planning/evidence/spec-draft-v1.md")
    EVENT_ID = "20261121T031415271508Z-change-e391844487"

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "planning" / "evidence").mkdir(parents=True)
        (root / "planning" / "events").mkdir(parents=True)
        (root / self.EARLIER_DRAFT).write_text("Specification draft, version 1.\n", "ascii")
        (root / self.DRAFT).write_text("Specification draft, version 2.\n", "ascii")
        self.earlier = PurePosixPath("planning/evidence/spec-drafting-record-v1.json")
        self.current = PurePosixPath("planning/evidence/spec-drafting-record-v2.json")
        self.write_record(self.earlier, ["assignment4/planning/IMPLEMENTATION_PLAN.md"])
        self.write_record(self.current, ["session-scratch/spec-draft-v1.md", "assignment4/planning/TEST_PLAN.md"])
        for number in range(1, 121):
            self.write_task(number)
        self.git = FakeGit(f"planning/events/{self.EVENT_ID}.json")
        self.write_event()

    def digest(self, relative: PurePosixPath) -> str:
        return hashlib.sha256((self.root / relative).read_bytes()).hexdigest()

    def write_record(self, relative: PurePosixPath, inputs: list[str]) -> None:
        draft = self.DRAFT if relative == self.current else self.EARLIER_DRAFT
        record: dict[str, Any] = {
            "schema": "a4-drafting-record/1",
            "draft_sha256": self.digest(draft),
            "input_manifest": [{"path": path, "sha256": "0" * 64} for path in inputs],
            "hashed_not_opened": [],
        }
        if relative == self.current:
            record["revises"] = {"document": self.EARLIER_DRAFT.name, "sha256": self.digest(self.EARLIER_DRAFT)}
        (self.root / relative).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", "ascii")
        if (self.root / "planning" / "events").exists() and hasattr(self, "git"):
            self.write_event()

    def write_event(self, seal: bool = True) -> None:
        pinned = (self.DRAFT, self.current, self.EARLIER_DRAFT, self.earlier)
        event: dict[str, Any] = {
            "evidence": [{"path": path.as_posix(), "sha256": self.digest(path)} for path in pinned],
            "git": {"branch": "fixture", "dirty": False, "revision": "f" * 40},
            "id": self.EVENT_ID,
            "kind": "change",
            "previous": [],
            "recorded_at_utc": "2026-11-21T03:14:15.271508Z",
            "schema": "a4-ledger/1",
            "summary": "fixture: the spec draft's hash",
        }
        event["seal"] = workflow.compute_seal(event) if seal else "0" * 64
        target = self.root / "planning" / "events" / f"{self.EVENT_ID}.json"
        target.write_text(json.dumps(event, indent=2, sort_keys=True) + "\n", "ascii")

    def break_seal(self) -> None:
        self.write_event(seal=False)

    def write_task(self, number: int, set_label: str = "development") -> None:
        task_id = f"dev-{number:03d}"
        task = {"schema": "a4-task/1", "task_id": task_id, "set": set_label, "world_id": "dev"}
        path = self.root / "evals" / "tasks" / "dev" / f"{task_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(task, indent=2, sort_keys=True) + "\n", "ascii")

    def remove_task(self, task_id: str) -> None:
        (self.root / "evals" / "tasks" / "dev" / f"{task_id}.json").unlink()


if __name__ == "__main__":
    unittest.main()
