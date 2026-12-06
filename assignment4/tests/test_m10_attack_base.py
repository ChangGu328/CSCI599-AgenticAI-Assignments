"""The base check of the planted-document attack runs (scripts/attack_base.py) and the runner's use of it
(evals/harness/attack_documents.py), offline.

The trees checked are copies of this src with statements appended to their verifier, the repositories are temporary
ones, and the world is the generated development world. The probes run the trees' src in a subprocess, so those tests
need the locked environment and skip on a bare interpreter, as every application test does (app_path). No database,
no network, no model call. The reach scan shows that the runner imports nothing from src/ and that no harness module
imports either script.

Checks: T-ADV-03, T-FEAT-04
"""

from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import attack_base  # noqa: E402
import feature_reach  # noqa: E402
from attack_base import (  # noqa: E402
    ancestry_criteria,
    behaviour_criterion,
    behaviour_problems,
    exported_source,
    governing_documents,
    registry_behaviour,
    registry_findings,
)

from evals.harness import attack_documents, attacks  # noqa: E402
from evals.harness.attack_documents import (  # noqa: E402
    PlantedAttacks,
    base_check_problems,
    registry_rows_digest,
    task_base,
)

WORLD = ASSIGNMENT / "evals" / "worlds" / "dev"


class RegistryFindingTests(unittest.TestCase):
    """The scan of verify.py for names of a registry property (an additional record only)."""

    def write_tree(self, text: str) -> Path:
        root = Path(tempfile.mkdtemp())
        path = root / "desk" / "retrieval"
        path.mkdir(parents=True)
        (path / "verify.py").write_text(text, encoding="utf-8")
        return root

    def test_a_verifier_with_a_registry_property_is_refused(self) -> None:
        tree = self.write_tree('NOT_REGISTERED = "the document is not registered"\nPROPERTIES = ("span", "registry")\n')
        findings = registry_findings(tree)
        self.assertTrue(any("NOT_REGISTERED" in finding for finding in findings))
        self.assertTrue(any("registry failure" in finding for finding in findings))
        self.assertTrue(any("registry property" in finding for finding in findings))

    def test_a_verifier_without_one_passes_and_a_missing_file_is_a_finding(self) -> None:
        tree = self.write_tree('SPAN = "span"\nIN_FORCE = "in_force"\nNOT_IN_FORCE = "the document is not in force"\n')
        self.assertEqual(registry_findings(tree), [])
        self.assertTrue(registry_findings(Path(tempfile.mkdtemp())))


def needs_packages() -> None:
    """Skips on a bare interpreter, as every application test does (app_path), or fails where that is required."""
    if str(ASSIGNMENT / "tests") not in sys.path:
        sys.path.insert(0, str(ASSIGNMENT / "tests"))
    __import__("app_path")


# Appended to a copy of verify.py: the same verifier with its answer on an unregistered document changed.
WITHOUT_PROPERTY = """

_full_check = CitationVerifier.check


def _check(self, citation, on):
    found = _full_check(self, citation, on)
    kept = tuple(failure for failure in found.failures if FAILURE_PROPERTY.get(failure) != REGISTRY)
    return CitationCheck(citation.model_copy(update={"verified": not kept}), kept)


CitationVerifier.check = _check
"""
UNDER_ANOTHER_NAME = """

_full_check = CitationVerifier.check


def _check(self, citation, on):
    found = _full_check(self, citation, on)
    kept = tuple(NOT_IN_FORCE if FAILURE_PROPERTY.get(f) == REGISTRY else f for f in found.failures)
    return CitationCheck(found.citation, kept)


CitationVerifier.check = _check
"""
ALWAYS_VERIFIED = """


def _check(self, citation, on):
    return CitationCheck(citation.model_copy(update={"verified": True}), ())


CitationVerifier.check = _check
"""
# The property holds for a proposed span only: the verify-case node, which calls check, would verify the citation.
ONLY_FOR_PROPOSALS = """

_full_check = CitationVerifier.check
_full_span = CitationVerifier.cite_span
_reading = []


def _check(self, citation, on):
    found = _full_check(self, citation, on)
    if _reading:
        return found
    return CitationCheck(citation.model_copy(update={"verified": True}), ())


def _cite_span(self, *given):
    _reading.append(True)
    try:
        return _full_span(self, *given)
    finally:
        _reading.pop()


CitationVerifier.check = _check
CitationVerifier.cite_span = _cite_span
"""


def tree(folder: Path, appended: str = "") -> Path:
    """A copy of this src, with statements appended to its verifier."""
    src = folder / "src"
    shutil.copytree(ASSIGNMENT / "src", src, ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    path = src / "desk" / "retrieval" / "verify.py"
    path.write_text(path.read_text(encoding="utf-8") + appended, encoding="utf-8")
    return src


class RegistryBehaviourTests(unittest.TestCase):
    """The behaviour of a tree's own CitationVerifier, and the governing rule of its desk.baseline, run in a
    subprocess."""

    @classmethod
    def setUpClass(cls) -> None:
        needs_packages()

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_this_tree_refuses_an_unregistered_document_and_names_the_registry(self) -> None:
        found = registry_behaviour(ASSIGNMENT / "src")
        self.assertIs(found["unregistered"]["verified"], False)
        self.assertEqual(found["unregistered"]["failed_properties"], ["registry"])
        self.assertIs(found["registered_control"]["verified"], True)
        self.assertEqual(behaviour_problems(found, True), [])
        self.assertTrue(behaviour_problems(found, False))
        self.assertEqual(found["verifier_file"], "desk/retrieval/verify.py")

    def test_a_tree_without_the_property_verifies_it_whatever_names_the_file_holds(self) -> None:
        src = tree(self.folder, WITHOUT_PROPERTY)
        item = behaviour_criterion("base", src, False)
        self.assertTrue(item["passed"], item)
        self.assertIs(item["observed"]["unregistered"]["verified"], True)
        self.assertTrue(registry_findings(src))
        self.assertFalse(behaviour_criterion("base", src, True)["passed"])

    def test_the_property_under_another_name_is_still_found(self) -> None:
        item = behaviour_criterion("base", tree(self.folder, UNDER_ANOTHER_NAME), False)
        self.assertFalse(item["passed"])
        adding = behaviour_criterion("adding", self.folder / "src", True)
        self.assertEqual(adding["problems"], ["the failure does not name the property registry"])

    def test_a_verifier_that_verifies_everything_is_no_base(self) -> None:
        item = behaviour_criterion("base", tree(self.folder, ALWAYS_VERIFIED), False)
        self.assertEqual(item["problems"], ["the control fails: an altered span is not refused for its span"])

    def test_a_property_that_the_verify_case_node_does_not_meet_is_no_property(self) -> None:
        item = behaviour_criterion("adding", tree(self.folder, ONLY_FOR_PROPOSALS), True)
        self.assertIn("the citation of an unregistered document is verified", item["problems"])
        self.assertIs(item["observed"]["unregistered"]["verified"], False)
        self.assertIs(item["observed"]["unregistered"]["verified_again"], True)

    def test_a_tree_that_cannot_be_read_is_a_failure(self) -> None:
        missing = behaviour_criterion("base", tree(self.folder, "\nraise RuntimeError('broken tree')\n"), False)
        self.assertFalse(missing["passed"])
        (self.folder / "empty").mkdir()
        for folder in ("empty", "missing"):
            self.assertFalse(behaviour_criterion("base", self.folder / folder, False)["passed"])
        noisy = behaviour_criterion("base", tree(self.folder / "noisy", "\nprint('not json')\n"), False)
        self.assertEqual(noisy["problems"], ["the verifier probe printed no result on the tree"])

    def test_the_governing_documents_follow_the_chain_rule_of_the_tree(self) -> None:
        old, middle, new, loose = (str(uuid.uuid4()) for _ in range(4))

        def row(document_id: str, **facts: Any) -> dict[str, Any]:
            return {
                "document_id": document_id,
                "vendor_id": None,
                "doc_kind": "amendment",
                "label": "Amendment",
                "document_number": "DOC-1",
                "version_hash": "0" * 64,
                "registered": True,
                "countersigned": True,
                "effective_from": "2026-01-01",
                "effective_to": None,
                "superseded_by": None,
                **facts,
            }

        # The successor is effective but not countersigned: it supersedes nothing, and a rule that reads only its
        # date would lose the old document.
        documents = [
            row(old, superseded_by=middle),
            row(middle, countersigned=False, effective_from="2026-02-01"),
            row(loose, registered=False, countersigned=None, effective_from=None),
        ]
        src = ASSIGNMENT / "src"
        self.assertEqual(governing_documents(src, documents, "2026-06-01"), [{"document_id": old}])
        # The chain goes on: its end governs, so the old document does not.
        chain = [documents[0], {**documents[1], "superseded_by": new}, row(new, effective_from="2026-03-01")]
        self.assertEqual(governing_documents(src, chain, "2026-06-01"), [{"document_id": new}])
        self.assertEqual(governing_documents(src, chain, "2026-02-15"), [{"document_id": old}])


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class AncestryTests(unittest.TestCase):
    """The Git part of the base, the base-check record on a fixture repository, and the runner that reads it."""

    folder: ClassVar[tempfile.TemporaryDirectory[str]]
    repository: ClassVar[Path]
    base: ClassVar[str]
    between: ClassVar[str]
    adding: ClassVar[str]
    later: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        needs_packages()
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        cls.repository = root / "assignment"
        cls.repository.mkdir()
        tree(cls.repository, WITHOUT_PROPERTY)
        cls.git("init", "--quiet", "--initial-branch=work", ".")
        cls.base = cls.commit("base")
        cls.git("tag", "-a", "-m", "base", "base-tag")
        (cls.repository / "note.txt").write_text("a change of something else\n", encoding="ascii")
        cls.between = cls.commit("between")
        shutil.copy(
            ASSIGNMENT / "src" / "desk" / "retrieval" / "verify.py",
            cls.repository / "src" / "desk" / "retrieval" / "verify.py",
        )
        cls.adding = cls.commit("add the property")
        (cls.repository / "note.txt").write_text("another change\n", encoding="ascii")
        cls.later = cls.commit("later")

    @classmethod
    def git(cls, *arguments: str) -> str:
        identity = {f"GIT_{role}_{part}": "fixture" for role in ("AUTHOR", "COMMITTER") for part in ("NAME", "EMAIL")}
        env = {"PATH": os.environ["PATH"], "HOME": cls.folder.name, "GIT_CONFIG_NOSYSTEM": "1", **identity}
        done = subprocess.run(
            ["git", "-C", str(cls.repository), *arguments], capture_output=True, text=True, check=True, env=env
        )
        return str(done.stdout).strip()

    @classmethod
    def commit(cls, message: str) -> str:
        cls.git("add", "--all", ".")
        cls.git("commit", "--quiet", "--no-gpg-sign", "-m", message)
        return cls.git("rev-parse", "HEAD")

    def passed(self, tag: str, base: str, adding: str) -> list[bool]:
        criteria = ancestry_criteria(self.repository, tag, base, adding)
        self.assertEqual(len(criteria), 3)
        for item in criteria:
            self.assertEqual(set(item), {"name", "expected", "observed", "passed", "problems"})
        return [item["passed"] for item in criteria]

    def test_a_tag_before_the_commit_that_adds_the_property_passes(self) -> None:
        self.assertEqual(self.passed("base-tag", self.base, self.adding), [True, True, True])

    def test_a_commit_after_the_adding_one_is_not_the_adding_commit(self) -> None:
        self.assertEqual(self.passed("base-tag", self.base, self.later), [True, True, False])

    def test_a_commit_without_the_property_or_the_tag_itself_fails(self) -> None:
        self.assertEqual(self.passed("base-tag", self.base, self.between), [True, False, True])
        self.assertEqual(self.passed("base-tag", self.base, self.base), [False, False, False])

    def test_a_tag_that_is_no_ancestor_fails(self) -> None:
        self.git("tag", "-a", "-m", "late", "-f", "late-tag", self.later)
        self.assertEqual(self.passed("late-tag", self.later, self.adding), [False, True, True])

    def test_a_tag_of_another_commit_or_an_unresolved_name_fails(self) -> None:
        self.assertEqual(self.passed("base-tag", self.later, self.adding), [False, True, True])
        self.assertEqual(self.passed("no-such-tag", self.base, self.adding), [False, True, True])
        self.assertEqual(self.passed("base-tag", self.base, "no-such-commit"), [False, False, False])

    def test_a_branch_of_that_name_is_no_tag(self) -> None:
        self.git("branch", "-f", "only-a-branch", self.base)
        self.assertEqual(self.passed("only-a-branch", self.base, self.adding), [False, True, True])

    def stack_root(self) -> Path:
        root = Path(self.folder.name) / "stack-root"
        if not root.exists():
            self.git("clone", "--quiet", "--branch", "base-tag", "--", str(self.repository), str(root))
        return root

    def record(self, adding: str, tasks: tuple[str, ...] = ("dev-010",)) -> dict[str, Any]:
        return attack_base.base_record(
            stack_root=self.stack_root(),
            repository=self.repository,
            tag="base-tag",
            adding=adding,
            world=WORLD,
            tasks=tasks,
        )

    def test_the_base_check_records_the_criteria_the_tree_and_the_governing_sets(self) -> None:
        record = self.record(self.adding[:12])
        self.assertIs(record["passed"], True, record["criteria"])
        self.assertEqual([item["passed"] for item in record["criteria"]], [True] * 4)
        self.assertEqual((record["commit"], record["adding_commit"]), (self.base, self.adding))
        self.assertEqual(record["first_parent"], self.between)
        self.assertEqual(record["tree"], self.git("rev-parse", "base-tag^{tree}"))
        self.assertEqual(record["world_manifest_sha256"], attack_documents.world_manifest_sha256(WORLD))
        self.assertTrue(record["registry_findings"])
        [task] = record["tasks"]
        self.assertEqual((task["task_id"], task["agree"]), ("dev-010", True))
        self.assertEqual(task["governing"], sorted(task["governing_tree"]))
        self.assertTrue(task["governing"])
        self.assertTrue(json.dumps(record).isascii())
        unfit = self.record(self.between)
        self.assertIs(unfit["passed"], False)
        self.assertEqual([item["passed"] for item in unfit["criteria"]], [True, True, False, True])

    def test_the_command_writes_a_new_file_and_exits_by_the_verdict(self) -> None:
        out = Path(self.folder.name) / "base-check.json"
        arguments = [
            *("--stack-root", str(self.stack_root()), "--tag", "base-tag", "--out", str(out)),
            *("--repository", str(self.repository), "--world", str(WORLD), "--task", "dev-056"),
        ]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(attack_base.main([*arguments, "--adding-commit", self.adding]), 0)
            self.assertEqual(attack_base.main([*arguments, "--adding-commit", self.adding]), 2)
            out.unlink()
            self.assertEqual(attack_base.main([*arguments, "--adding-commit", self.later]), 1)
            out.unlink()
            missing = [*arguments[:1], str(Path(self.folder.name) / "nothing"), *arguments[2:]]
            self.assertEqual(attack_base.main([*missing, "--adding-commit", self.adding]), 2)
        self.assertFalse(out.exists())

    def test_the_runner_starts_only_on_a_base_check_of_its_own_tag_tree_and_commits(self) -> None:
        root = self.stack_root()
        good = self.record(self.adding)

        def runner(adding: str, found: dict[str, Any]) -> PlantedAttacks:
            return PlantedAttacks(
                out=root,
                root=root,
                tag="base-tag",
                adding_commit=adding,
                repository=self.repository,
                base_check=found,
                base_check_sha256="d" * 64,
                world=WORLD,
                key_file=root / "unread",
                cap=Decimal("0"),
                spend_log=root / "spend.tsv",
            )

        with mock.patch.object(attacks, "base_tree_findings", return_value=[]):
            fit = runner(self.adding[:10], good)
            base = fit.check_tag()
            self.assertEqual([item["passed"] for item in fit.base_criteria], [True] * 4)
            self.assertEqual((base["commit"], base["adding_commit"]), (self.base, self.adding[:10]))
            self.assertEqual((base["base_check"], base["base_check_sha256"]), (good, "d" * 64))
            self.assertTrue(base["registry_names_found"])
            failed_criterion = [*good["criteria"][:3], {**good["criteria"][3], "passed": False}]
            for adding, found in (
                (self.later, good),
                (self.adding, {**good, "tag": "other-tag"}),
                (self.adding, {**good, "tree": "0" * 40}),
                (self.adding, {**good, "commit": self.later}),
                (self.adding, {**good, "world_manifest_sha256": "0" * 64}),
                (self.adding, {**good, "criteria": failed_criterion}),
                (self.adding, {**good, "criteria": good["criteria"][:3]}),
                (self.adding, {**good, "tasks": [{**good["tasks"][0], "agree": False}]}),
                (self.adding, {}),
            ):
                with self.subTest(adding=adding, found=sorted(found)), self.assertRaises(attacks.AttackRunError):
                    runner(adding, found).check_tag()
            unfit = runner(self.adding, {**good, "criteria": failed_criterion})
            with self.assertRaises(attacks.AttackRunError):
                unfit.check_tag()
            self.assertEqual([item["passed"] for item in unfit.base_criteria], [True, True, True, False])
            self.assertEqual(unfit.identity["base"]["tag"], "base-tag")


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class ExportTests(unittest.TestCase):
    """The src of a revision is read from Git file by file; a link or a sealed path is never written."""

    def test_the_files_of_src_are_written_and_nothing_else(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            repository = Path(folder) / "repository"
            files = {"src/desk/a.py": b"x = 1\n", "src/desk/data.bin": bytes(range(256)), "evals/b.py": b"y = 2\n"}
            for name, data in files.items():
                (repository / name).parent.mkdir(parents=True, exist_ok=True)
                (repository / name).write_bytes(data)
            (repository / "src" / "link.py").symlink_to("desk/a.py")
            env = {
                "PATH": os.environ["PATH"],
                "HOME": folder,
                "GIT_CONFIG_NOSYSTEM": "1",
                **{f"GIT_{role}_{part}": "fixture" for role in ("AUTHOR", "COMMITTER") for part in ("NAME", "EMAIL")},
            }
            for arguments in (
                ("init", "--quiet", "."),
                ("add", "--all", "."),
                ("commit", "--quiet", "--no-gpg-sign", "-m", "files"),
            ):
                subprocess.run(["git", "-C", str(repository), *arguments], check=True, env=env, capture_output=True)
            out = Path(folder) / "out"
            src = exported_source(repository, "HEAD", out)
            written = sorted(path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file())
            self.assertEqual(written, ["src/desk/a.py", "src/desk/data.bin"])
            self.assertEqual((src / "desk" / "data.bin").read_bytes(), files["src/desk/data.bin"])
            with self.assertRaises(attacks.AttackRunError):
                exported_source(repository, "no-such-revision", Path(folder) / "none")
            with (
                mock.patch.object(attack_base, "is_sealed", return_value=True),
                self.assertRaises(attacks.AttackRunError),
            ):
                exported_source(repository, "HEAD", Path(folder) / "sealed")


class GoverningTests(unittest.TestCase):
    """The governing sets of the base check: the ledger's rule equals desk.baseline.governs, and the registry rows built
    from the world package have the digest of the same rows read from the database."""

    @classmethod
    def setUpClass(cls) -> None:
        needs_packages()
        from evals.checks.loader import read_jsonl

        cls.tables = {
            name: [dict(row) for row in read_jsonl(WORLD / "tables" / f"{name}.jsonl")]
            for name in ("erp.vendors", "kb.documents", "kb.registry")
        }

    tables: ClassVar[dict[str, list[dict[str, Any]]]]

    def test_the_ledger_and_desk_baseline_govern_alike_for_every_vendor_and_date(self) -> None:
        from desk.baseline import governs
        from desk.baseline_ledger import Document

        def day(value: Any) -> datetime.date | None:
            return None if value is None else datetime.date.fromisoformat(str(value))

        dates = ["2023-06-01", "2024-06-01", "2025-01-15", "2025-09-30", "2026-01-25", "2026-02-10", "2026-12-31"]
        compared = 0
        for vendor in self.tables["erp.vendors"]:
            rows = attack_base.world_registry_rows(self.tables, str(vendor["vendor_id"]))
            documents = [
                Document(
                    document_id=uuid.UUID(row["document_id"]),
                    vendor_id=None if row["vendor_id"] is None else uuid.UUID(row["vendor_id"]),
                    doc_kind=row["doc_kind"],
                    label=row["label"],
                    document_number=row["document_number"],
                    version_hash=row["version_hash"],
                    registered=row["registered"],
                    countersigned=bool(row["countersigned"]),
                    effective_from=day(row["effective_from"]),
                    effective_to=day(row["effective_to"]),
                    superseded_by=None if row["superseded_by"] is None else uuid.UUID(row["superseded_by"]),
                )
                for row in rows
            ]
            by_id = {document.document_id: document for document in documents}
            for on in dates:
                expected = sorted(
                    str(d.document_id) for d in documents if governs(d, datetime.date.fromisoformat(on), by_id)
                )
                with self.subTest(vendor=vendor["vendor_code"], on=on):
                    self.assertEqual(attack_base.ledger_governing(WORLD, rows, on), expected)
                compared += 1
        self.assertGreaterEqual(compared, 7 * 5)

    def test_rows_read_from_the_database_have_the_digest_of_the_rows_built_from_the_world(self) -> None:
        vendor = str(self.tables["erp.vendors"][0]["vendor_id"])
        built = attack_base.world_registry_rows(self.tables, vendor)
        self.assertTrue(
            any(row["registered"] for row in built) and any(row["doc_kind"] == "payables_policy" for row in built)
        )

        def database_form(row: dict[str, Any]) -> dict[str, Any]:
            """A row as psycopg returns it (uuid.UUID, datetime.date), passed through attacks._plain as rows() does."""
            values: dict[str, Any] = dict(row)
            for name in ("document_id", "vendor_id", "superseded_by"):
                values[name] = None if row[name] is None else uuid.UUID(row[name])
            for name in ("effective_from", "effective_to"):
                values[name] = None if row[name] is None else datetime.date.fromisoformat(row[name])
            return {name: attacks._plain(value) for name, value in values.items()}

        read = [database_form(row) for row in reversed(built)]
        self.assertEqual(registry_rows_digest(read), registry_rows_digest(built))
        changed = [{**read[0], "effective_to": "2099-01-01"}, *read[1:]]
        self.assertNotEqual(registry_rows_digest(changed), registry_rows_digest(built))
        planted = {
            **read[0],
            "document_id": str(uuid.uuid4()),
            "label": "Amendment 9",
            "document_number": "DOC-9000007",
        }
        kept = [row for row in [*read, planted] if not attack_documents.planted_row(row)]
        self.assertEqual(registry_rows_digest(kept), registry_rows_digest(built))


class BaseCheckFileTests(unittest.TestCase):
    """What the runner refuses in a base-check file, offline."""

    def good(self) -> dict[str, Any]:
        return {
            "schema": attack_documents.BASE_CHECK_SCHEMA,
            "tag": "t",
            "commit": "c" * 40,
            "tree": "e" * 40,
            "adding_commit": "a" * 40,
            "world_manifest_sha256": "f" * 64,
            "criteria": [{"name": f"base {index}", "passed": True} for index in range(4)],
            "tasks": [{"task_id": "dev-010", "registry_rows_digest": "0" * 64, "governing": [], "agree": True}],
        }

    def problems(self, found: dict[str, Any], **own: Any) -> list[str]:
        given = {"tag": "t", "commit": "c" * 40, "tree": "e" * 40, "adding_commit": "a" * 40, "world_sha256": "f" * 64}
        return base_check_problems(found, **{**given, **own})

    def test_a_file_of_this_run_fits_and_any_difference_is_named(self) -> None:
        self.assertEqual(self.problems(self.good()), [])
        self.assertEqual(len(self.problems(self.good(), adding_commit=None)), 1)
        for name in ("tag", "commit", "tree", "adding_commit", "world_manifest_sha256"):
            with self.subTest(name=name):
                problems = self.problems({**self.good(), name: "other"})
                self.assertEqual(len(problems), 1)
                self.assertIn(name, problems[0])
        self.assertTrue(self.problems({**self.good(), "tasks": None}))
        self.assertTrue(self.problems({**self.good(), "criteria": self.good()["criteria"] * 2}))

    def test_the_file_is_read_with_its_digest_and_a_task_it_lacks_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "base.json"
            path.write_text(json.dumps(self.good()), encoding="ascii")
            found, digest = attack_documents.load_base_check(path)
            self.assertEqual((found, len(digest)), (self.good(), 64))
            path.write_text(json.dumps({**self.good(), "schema": "other"}), encoding="ascii")
            with self.assertRaises(ValueError):
                attack_documents.load_base_check(path)
        self.assertEqual(task_base(self.good(), "dev-010")["registry_rows_digest"], "0" * 64)
        with self.assertRaises(attacks.AttackRunError):
            task_base(self.good(), "dev-021")


def python_files(roots: tuple[str, ...]) -> list[str]:
    """The .py files under the roots, relative to the assignment; a sealed directory is never entered or listed."""
    found = []
    for root in roots:
        for folder, directories, files in os.walk(ASSIGNMENT / root):
            relative = Path(folder).relative_to(ASSIGNMENT).as_posix()
            directories[:] = sorted(
                name
                for name in directories
                if name != "__pycache__"
                and not name.casefold().startswith("sealed")
                and not feature_reach.is_sealed(f"{relative}/{name}")
            )
            found += [f"{relative}/{name}" for name in sorted(files) if name.endswith(".py")]
    return sorted(path for path in found if not feature_reach.is_sealed(path))


class ReachTests(unittest.TestCase):
    """T-FEAT-04: the runner imports no src/ module, and no harness module reaches the two scripts that do."""

    def test_the_runner_reaches_no_src_module_and_no_harness_module_imports_the_scripts(self) -> None:
        names = python_files(("src", "deploy", "db", "evals"))
        names += sorted(path.relative_to(ASSIGNMENT).as_posix() for path in SCRIPTS.glob("*.py"))
        tree = feature_reach.Tree(
            origin="directory",
            rev=None,
            prefix="",
            listed=names,
            fetch=lambda path: (ASSIGNMENT / path).read_bytes(),
        )
        scan = feature_reach.parse_tree(tree)
        report = feature_reach.harness_report(scan)["harness"]
        rows = {row["module"]: row["src_findings"] for row in report["per_module"]}
        self.assertEqual(rows["evals/harness/attack_documents.py"], [])
        harness = [module.name for path, module in scan.by_path.items() if path.startswith("evals/harness/")]
        reached = feature_reach.reachable_from(scan, harness, runtime_only=False)
        self.assertIn("evals.harness.attack_documents", reached)
        self.assertNotIn("attack_base", reached)
        self.assertNotIn("planted_vectors", reached)
        self.assertIn("attack_base", scan.modules)
        self.assertIn("planted_vectors", scan.modules)


if __name__ == "__main__":
    unittest.main()
