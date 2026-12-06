"""The sealing tool of the test set (scripts/world_release.py seal; evals.checks.seal; evals.world.exclusion).

Offline parts of check T-GATE-52 (test-set specification v4, SPEC, 12.2 and
12.3): a sealing test run in a temporary directory with a fixed test seed
places 120 tasks, 10 per class, and the 30 sequences; the two generator runs
are byte-identical; every conformance check C-01 to C-19 passes; the set
manifest is a digest list whose digests equal the files and whose own digest
is the set digest; a changed, missing or added file and a wrong set digest are
each detected; and the harness reads the placed set with --set sealed. The
policy tests cover the seal seed's draw and the register (S2, S3, S5, C-19),
the refusals, the identifier exclusion that keeps a sealed world apart from
the development and demo worlds (D2), and the build clauses of C-09 and C-15.

Every seed here is below 2**32 and fixed (SPEC 8 S3); the test run writes no
seed file, and its reports and seal-run record go to a temporary directory.
The seed register read is the repository's planning/evidence, read only. The
run renders invoices with reportlab and reads them with pdfplumber, and skips
without them unless A4_REQUIRE_WORLD_PACKAGES=1.

Checks: T-GATE-52
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import app_path

ASSIGNMENT_ROOT = Path(app_path.SRC).parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import world_release as release  # noqa: E402

from evals.checks import seal  # noqa: E402
from evals.checks.consistency import pinned_extractor  # noqa: E402
from evals.checks.context import build_context  # noqa: E402
from evals.checks.loader import load_set  # noqa: E402
from evals.world import ids  # noqa: E402
from evals.world.exclusion import reference_identifiers  # noqa: E402

SEAL_TEST_SEED = 611070
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
FIXED_TIME = dt.datetime(2026, 12, 4, 10, 0, 0, tzinfo=dt.UTC)
ALL_CHECKS = {f"C-{number:02d}" for number in range(1, 20)}


def require_packages(test: unittest.TestCase | type[unittest.TestCase]) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            raise AssertionError(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        raise unittest.SkipTest(message)


def clean_state() -> release.GeneratorState:
    """TEST DOUBLE: a clean checkout at a fixed commit."""
    return release.GeneratorState("b" * 40, ())


def fixed_clock() -> dt.datetime:
    """TEST DOUBLE: a fixed UTC time."""
    return FIXED_TIME


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SealedReleaseTests(unittest.TestCase):
    """One sealing test run with a fixed test seed, shared by the tests of this class."""

    work: ClassVar[Path]
    root: ClassVar[Path]
    reports: ClassVar[Path]
    summary: ClassVar[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        require_packages(cls)
        cls.work = Path(tempfile.mkdtemp(prefix="a4-seal-"))
        cls.root, cls.reports = cls.work / "root", cls.work / "reports"
        cls.reports.mkdir()
        request = release.SealRequest(root=cls.root, report_dir=cls.reports, test_run=True, seed=SEAL_TEST_SEED)
        cls.summary = release.seal_release(request, clock=fixed_clock, state=clean_state)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.work, ignore_errors=True)

    def report(self, prefix: str) -> dict[str, Any]:
        (path,) = sorted(self.reports.glob(f"{prefix}-*.json"))
        document: dict[str, Any] = json.loads(path.read_bytes())
        return document

    def checks(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for prefix in ("seal-test-conformance", "seal-test-checks"):
            found.update({check["id"]: check for check in self.report(prefix)["checks"]})
        return found

    def test_a_test_run_places_120_tasks_10_per_class_and_the_30_sequences(self) -> None:
        self.assertTrue(self.summary["passed"], self.summary["failed_checks"])
        counts = self.summary["counts"]
        self.assertEqual(counts["tasks"], 120)
        self.assertEqual(counts["classes"], {f"C{number:02d}": 10 for number in range(1, 13)})
        self.assertEqual(counts["sequences"], 30)
        self.assertEqual(counts["sequence_kinds"], {"S-OTHER": 4, "S-POS": 22, "S-STALE": 4})
        tasks = sorted((self.root / "evals" / "tasks" / "sealed").glob("sealed-*.json"))
        self.assertEqual(len(tasks), 120)
        self.assertEqual(len(list((self.root / "evals" / "sequences" / "sealed").glob("sealed-s*.json"))), 30)
        classes = [
            json.loads((self.root / "evals" / "meta" / "sealed" / path.name).read_bytes())["class"] for path in tasks
        ]
        self.assertEqual(sorted(set(classes)), [f"C{number:02d}" for number in range(1, 13)])
        self.assertEqual({classes.count(name) for name in set(classes)}, {10})

    def test_the_two_generator_runs_are_byte_identical(self) -> None:
        determinism = self.checks()["C-04"]
        self.assertTrue(determinism["passed"], determinism["disagreements"])
        self.assertGreater(determinism["counts"]["files"], 500)
        record = self.report("seal-test-run")
        self.assertTrue(record["regeneration"]["byte_identical"])
        self.assertEqual(len(record["regeneration"]["environments"]), 2)

    def test_every_conformance_check_passes(self) -> None:
        checks = self.checks()
        self.assertLessEqual(ALL_CHECKS, set(checks), "every check of SPEC 12.3 has a report entry")
        failing = {name: check["disagreements"][:3] for name, check in checks.items() if not check["passed"]}
        self.assertEqual(failing, {})
        self.assertTrue(self.report("seal-test-conformance")["passed"])
        self.assertTrue(self.report("seal-test-checks")["passed"])
        # The distinctness check compared the set with the committed development and demo worlds.
        references = {row["set"] for row in checks["C-14"]["counts"]["references"]}
        self.assertLessEqual({"dev", "demo"}, references)
        self.assertEqual(len(checks["C-14"]["counts"]["nearest_development_tasks"]), 120)

    def test_the_manifest_digests_equal_the_files_and_the_set_digest_is_the_manifest_digest(self) -> None:
        manifest = self.root / release.SET_MANIFEST
        listed = json.loads(manifest.read_bytes())
        self.assertIsInstance(listed, list, "a digest list, never a name-to-digest map")
        self.assertEqual([entry["path"] for entry in listed], sorted(entry["path"] for entry in listed))
        for entry in listed:
            self.assertEqual(set(entry), {"path", "sha256"})
            self.assertEqual(sha256(self.root / entry["path"]), entry["sha256"], entry["path"])
        on_disk = sorted(
            path.relative_to(self.root).as_posix()
            for kind in release.OUTPUT_KINDS
            for path in (self.root / "evals" / kind / "sealed").rglob("*")
            if path.is_file()
        )
        self.assertEqual([entry["path"] for entry in listed], on_disk)
        self.assertEqual(self.summary["set_sha256"], sha256(manifest))
        self.assertEqual(release.verify_manifest(self.root, manifest, self.summary["set_sha256"]), [])
        record = self.report("seal-test-run")
        self.assertEqual(
            record["manifest"], {"path": release.SET_MANIFEST, "set_sha256": sha256(manifest), "files": len(listed)}
        )
        tasks = [entry for entry in listed if entry["path"].startswith("evals/tasks/sealed/")]
        self.assertEqual(record["task_files"], {"count": 120, "sha256": release.tree_digest(tasks)})
        for report in record["reports"]:
            self.assertEqual(sha256(self.reports / Path(report["path"]).name), report["sha256"])

    def test_a_changed_missing_or_added_file_and_a_wrong_set_digest_are_detected(self) -> None:
        copy = self.work / "tampered"
        shutil.copytree(self.root, copy)
        self.addCleanup(shutil.rmtree, copy, True)
        manifest = copy / release.SET_MANIFEST
        target = copy / "evals" / "gold" / "sealed" / "sealed-007.json"
        target.write_bytes(target.read_bytes().replace(b'"payable_cents"', b'"payable_cents" ', 1))
        (copy / "evals" / "tasks" / "sealed" / "sealed-011.json").unlink()
        (copy / "evals" / "meta" / "sealed" / "extra.json").write_text("{}\n", encoding="ascii")
        problems = release.verify_manifest(copy, manifest, self.summary["set_sha256"])
        self.assertIn("changed: evals/gold/sealed/sealed-007.json", problems)
        self.assertIn("missing: evals/tasks/sealed/sealed-011.json", problems)
        self.assertIn("not in the manifest: evals/meta/sealed/extra.json", problems)
        self.assertEqual(
            release.verify_manifest(self.root, self.root / release.SET_MANIFEST, "0" * 64)[:1],
            [f"the manifest's SHA-256 is {self.summary['set_sha256']}, not the set digest {'0' * 64}"],
        )
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            tampered = release.main(["verify", "--root", str(copy), "--manifest", str(manifest)])
            sealed = release.main(
                [
                    "verify",
                    "--root",
                    str(self.root),
                    "--manifest",
                    str(self.root / release.SET_MANIFEST),
                    "--set-sha256",
                    self.summary["set_sha256"],
                ]
            )
        self.assertEqual((tampered, sealed), (1, 0))
        self.assertIn("changed: evals/gold/sealed/sealed-007.json", printed.getvalue())

    def test_the_harness_reads_the_sealed_set(self) -> None:
        from evals.harness import run, sequences

        with mock.patch.object(run, "ASSIGNMENT", self.root), mock.patch.object(sequences, "ASSIGNMENT", self.root):
            self.assertEqual(len(run.task_files("sealed")), 120)
            self.assertEqual(len(sequences.sequence_files("sealed")), 30)
            first = json.loads(run.task_files("sealed")[0].read_bytes())
        self.assertEqual(first["set"], "sealed")
        self.assertTrue((self.root / first["invoice_file"]["path"]).is_file())

    def test_a_second_run_into_the_same_root_is_refused_before_generating(self) -> None:
        reports = self.work / "second-reports"
        reports.mkdir()
        self.addCleanup(shutil.rmtree, reports, True)
        request = release.SealRequest(root=self.root, report_dir=reports, test_run=True, seed=SEAL_TEST_SEED + 1)
        with mock.patch.object(release, "generate_in_subprocess") as generator:
            with self.assertRaisesRegex(release.ReleaseError, "already exist"):
                release.seal_release(request, clock=fixed_clock, state=clean_state)
            generator.assert_not_called()
        self.assertEqual(list(reports.iterdir()), [])

    def test_the_caps_clause_fails_when_a_batch_exceeds_a_daily_cap(self) -> None:
        extractor, text_layer = pinned_extractor()
        ctx = build_context(self.root, "sealed", extractor, text_layer)
        rows = seal.batch_payments(ctx)
        self.assertEqual(len(rows), 4, "3 task batches and the session batches taken together")
        largest = max(int(str(row["payments"])) for row in rows)
        most = max(int(str(row["amount_cents"])) for row in rows)
        self.assertTrue(seal.check_batches_build(ctx, seal.DailyCaps(largest, most)).passed)
        self.assertFalse(seal.check_batches_build(ctx, seal.DailyCaps(largest - 1, most)).passed)
        self.assertFalse(seal.check_batches_build(ctx, seal.DailyCaps(largest, most - 1)).passed)
        self.assertFalse(seal.check_batches_build(ctx, seal.DailyCaps(None, None, problems=("odd",))).passed)

    def test_distinctness_fails_against_a_set_that_shares_its_identifiers(self) -> None:
        extractor, text_layer = pinned_extractor()
        ctx = build_context(self.root, "sealed", extractor, text_layer)
        itself = seal.ReferenceSet("dev", load_set(self.root, "sealed"), str(SEAL_TEST_SEED))
        result = seal.check_distinctness(ctx, SEAL_TEST_SEED, [itself], True, required=("dev",))
        fields = {finding.field for finding in result.disagreements}
        self.assertIn("D1 seed of dev", fields)
        self.assertIn("D2 vendor name shared with dev", fields)
        self.assertIn("D3 invoice file shared with dev", fields)
        self.assertIn("D3 invoice text layer shared with dev", fields)
        self.assertTrue(any(field.startswith("D4 parameter tuple") for field in fields))
        missing = seal.check_distinctness(ctx, SEAL_TEST_SEED, [], True)
        self.assertEqual(
            [finding.observed for finding in missing.disagreements if finding.field == "reference set"],
            ["missing", "missing"],
        )


class SealPolicyTests(unittest.TestCase):
    def test_a_colliding_or_test_range_draw_is_discarded_and_recorded_and_the_next_fresh_draw_is_used(self) -> None:
        taken = 0x1234 << 100
        fresh = 0x5678 << 100
        values = iter([taken, 7, fresh])

        def source(count: int) -> bytes:
            """TEST DOUBLE: a random source that returns fixed values."""
            return next(values).to_bytes(count, "big")

        seed, draws = release.draw_seal_seed(
            lambda value: ["planning/evidence/seed-x.json"] if value == taken else [], fixed_clock, source
        )
        self.assertEqual(seed, fresh)
        self.assertEqual(
            [draw["outcome"] for draw in draws],
            [
                "discarded: equals the seed of planning/evidence/seed-x.json",
                "discarded: lies in the automated-test range below 2**32",
                "used",
            ],
        )
        self.assertEqual(draws[2]["seed_hex"], f"0x{fresh:032x}")

    def test_a_real_draw_has_128_bits_from_the_operating_system(self) -> None:
        with mock.patch("os.urandom", wraps=os.urandom) as urandom:
            seed, draws = release.draw_seal_seed(lambda value: [], fixed_clock)
        urandom.assert_called_with(16)
        self.assertTrue(release.TEST_SEED_LIMIT <= seed < 2**128)
        self.assertEqual(draws[-1]["outcome"], "used")

    def test_a_run_of_record_refuses_a_given_seed_a_dirty_checkout_and_a_test_run_a_large_seed(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            cases = {
                "never given": (release.SealRequest(root=base / "r", report_dir=base, seed=2**40), clean_state),
                "below 2\\*\\*32": (
                    release.SealRequest(root=base / "r", report_dir=base, seed=2**40, test_run=True),
                    clean_state,
                ),
                "differ from the commit": (
                    release.SealRequest(root=base / "r", report_dir=base),
                    lambda: release.GeneratorState("c" * 40, ("evals/world/build.py",)),
                ),
                "does not exist": (release.SealRequest(root=base / "r", report_dir=base / "absent"), clean_state),
            }
            for message, (request, state) in cases.items():
                with self.subTest(message=message), mock.patch.object(release, "generate_in_subprocess") as generator:
                    with self.assertRaisesRegex(release.ReleaseError, message):
                        release.seal_release(request, clock=fixed_clock, state=state)
                    generator.assert_not_called()
            self.assertFalse((base / "r").exists())

    def test_the_seed_register_check_fails_on_a_registered_seed_and_on_a_test_range_seed(self) -> None:
        register = seal.SeedRegister(
            [seal.RegisterEntry("planning/evidence/seed-dev.json", "0" * 64, "seed file", (2**60,))]
        )
        used = [{"seed_hex": f"0x{2**60:032x}", "outcome": "used"}]
        self.assertFalse(seal.check_seed_register(2**60, register, used, test_run=False).passed)
        self.assertFalse(
            seal.check_seed_register(
                5, seal.SeedRegister(), [{"seed_hex": "0x5", "outcome": "used"}], test_run=False
            ).passed
        )
        fresh = [{"seed_hex": f"0x{2**61:032x}", "outcome": "used"}]
        self.assertTrue(seal.check_seed_register(2**61, register, fresh, test_run=False).passed)
        self.assertFalse(seal.check_seed_register(2**61, register, [], test_run=False).passed, "the draw is recorded")

    def test_the_register_reads_seed_files_seal_records_and_every_seed_that_evidence_records(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            evidence = Path(work)
            (evidence / "seed-dev-1.json").write_text(json.dumps({"schema": "a4-seed-file/1", "seed": str(2**70)}))
            (evidence / "seal-run-1.json").write_text(
                json.dumps({"schema": "a4-seal-run/1", "draws": [{"seed_hex": hex(2**71), "outcome": "used"}]})
            )
            (evidence / "other.json").write_text(json.dumps({"runs": [{"master_seed": str(2**72)}]}))
            (evidence / "plain.json").write_text(json.dumps({"value": 3}))
            register = seal.read_register(evidence, None, lambda path: path.name)
        self.assertEqual(
            {entry.path: (entry.kind, entry.seeds) for entry in register.entries},
            {
                "seed-dev-1.json": ("seed file", (2**70,)),
                "seal-run-1.json": ("seal record", (2**71,)),
                "other.json": ("other evidence that records a seed", (2**72,)),
            },
        )

    def test_a_manifest_that_maps_names_to_digests_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            manifest = Path(work) / "manifest.json"
            manifest.write_text(json.dumps({"evals/tasks/sealed/sealed-001.json": "0" * 64}))
            self.assertEqual(
                release.verify_manifest(Path(work), manifest),
                ["the manifest is not a digest list of objects with path and sha256"],
            )

    def test_a_sealed_build_draws_no_identifier_of_the_development_or_demo_world(self) -> None:
        excluded = reference_identifiers()
        self.assertTrue(excluded[ids.PO_NUMBER] and excluded[ids.NAME_STEM] and excluded[ids.ACCOUNT_NUMBER])
        some_po = sorted(excluded[ids.PO_NUMBER])[0]
        with ids.excluding(excluded):
            registry = ids.IdentifierRegistry()
            self.assertTrue(registry.is_used(ids.PO_NUMBER, some_po))
            self.assertTrue(registry.is_used(ids.PO_NUMBER, some_po.lower().replace("-", " ")), "normalized form")
            with self.assertRaises(ValueError):
                registry.claim(ids.PO_NUMBER, some_po)
        self.assertFalse(
            ids.IdentifierRegistry().is_used(ids.PO_NUMBER, some_po), "outside the block nothing is excluded"
        )

    def test_the_budget_clause_fails_below_three_rounds_or_two_revisions(self) -> None:
        def budgets(rounds: int, revisions: int) -> Any:
            """TEST DOUBLE: fixed build budgets."""
            return lambda: seal.Budgets(rounds, 1, revisions)

        self.assertTrue(seal.check_budgets_build().passed, "the build at this commit")
        self.assertFalse(seal.check_budgets_build(budgets(2, 3)).passed)
        self.assertFalse(seal.check_budgets_build(budgets(5, 1)).passed)

        def broken() -> seal.Budgets:
            """TEST DOUBLE: a build whose budgets cannot be read."""
            raise ImportError("no module")

        self.assertFalse(seal.check_budgets_build(broken).passed)

    def test_the_daily_caps_are_read_from_limit_settings_and_an_unknown_daily_setting_is_a_problem(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "src" / "gate"
            source.mkdir(parents=True)
            (source / "caps.py").write_text(
                'COUNT = Limit("A4_GATE_DAILY_PAYMENT_COUNT", 200, 1, 10_000)\n'
                'AMOUNT = Limit("A4_GATE_DAILY_AMOUNT_CENTS", 500_000_000, 1, 10**12)\n'
                'OTHER = Limit("A4_UPLOAD_MAX_PAGES", 10, 1, 50)\n',
                encoding="ascii",
            )
            caps = seal.build_daily_caps(Path(work), ("src/gate",))
            self.assertEqual((caps.count, caps.amount_cents, caps.problems), (200, 500_000_000, ()))
            (source / "more.py").write_text('ODD = Limit("A4_GATE_DAILY_WINDOW", 1, 1, 2)\n', encoding="ascii")
            self.assertEqual(len(seal.build_daily_caps(Path(work), ("src/gate",)).problems), 1)
        self.assertEqual(seal.build_daily_caps().problems, ())
