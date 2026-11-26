"""Tests for scripts/build_release.py, the release-builder skeleton (ADR 0016 items 1 to 5, ADR 0034).

Standard library only. Every build reads a throwaway Git repository that the tests create in a temporary directory,
with a fake identity, fixed dates and no global or system Git configuration; nothing reads or writes the repository
of the assignment. The module is skipped when git is not on PATH.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import build_release  # noqa: E402

if shutil.which("git") is None:
    raise unittest.SkipTest("git is not on PATH: the release builder reads the files of a commit through Git")

SCRIPT = ASSIGNMENT_ROOT / "scripts" / "build_release.py"
APP = "capstone"
MAP_HEADER = (
    "| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function |"
    " Notes / Scope |\n| --- | --- | --- | --- | --- |\n"
)
GOOD_ROWS = (
    "| Advanced Feature 1 | Durable case store | src/case_store.py (L1-L6) | CaseStore | Fixture row. |\n"
    "| Deployment / Persistence | Container service | deploy/service.yaml, src/case_store.py (L1-L6) | CaseStore |"
    " Fixture row. |\n"
)
MISSING_ROW = "| Guardrail 1 | Amount cap | src/absent_module.py (L1-L4) | enforce_cap() | Cites a missing file. |\n"
EXCLUDED_ROW = "| Evaluation Harness | Harness | planning/PLAN.md | run_harness() | Cites an excluded path. |\n"


def readme(rows: str) -> str:
    intro = "# Fixture capstone\n\nA throwaway tree for the release-builder tests.\n\n"
    return f"{intro}## Capability-to-Code Map\n\n{MAP_HEADER}{rows}"


# The files of the fixture assignment directory at the good commit.
SHIPPED = {
    "README.md": readme(GOOD_ROWS),
    "src/case_store.py": 'class CaseStore:\n    """Keep cases."""\n\n    def save(self) -> None:\n        pass\n',
    "deploy/service.yaml": "service: fixture-desk\n",
    "scripts/check_map.py": "# Stays in the archive until the owner decides before M12.\n",
    "scripts/run_demo.sh": "#!/bin/sh\necho demo\n",
    "tests/test_case_store.py": "# A test of the application, which ships.\n",
    "tests/test_check_map.py": "# Stays in the archive until the owner decides before M12.\n",
    "uv.lock": "version = 1\n",
}
EXECUTABLE = {"scripts/run_demo.sh"}
LEFT_OUT = {
    "AGENTS.md": "# Agent instructions\n",
    "planning/PLAN.md": "# Plan\n",
    "planning/evidence/report.json": "{}\n",
    "scripts/workflow.py": "# The ledger tool.\n",
    "tests/test_workflow.py": "# Its unit tests.\n",
    "tests/test_repository.py": "# Its checks on the real tree.\n",
    "tests/test_secret_scan.py": "# Its pattern comparison.\n",
    "tests/samples.py": "# Its samples.\n",
    "spikes/a1_probe/probe.py": "# A risk spike.\n",
}
OUTSIDE = {"README.md": "# Repository root\n", "other/notes.txt": "Outside the assignment directory.\n"}


def git_environment() -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
            "LC_ALL": "C",
        }
    )
    return environment


def run_git(repository: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false"]
    completed = subprocess.run(
        ["git", *identity, "-C", str(repository), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env=git_environment(),
    )
    return completed.stdout.strip()


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")


def commit_all(repository: Path, message: str) -> str:
    run_git(repository, "add", "--all")
    for relative in EXECUTABLE:
        if (repository / APP / relative).exists():
            run_git(repository, "add", "--chmod=+x", f"{APP}/{relative}")
    run_git(repository, "commit", "--quiet", "--message", message)
    return run_git(repository, "rev-parse", "HEAD")


def zip_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.namelist()


def archive_member(data: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read(name)


class ReleaseBuilderTests(unittest.TestCase):
    """The builder makes a reproducible ZIP with a SHA-256 manifest from one commit and refuses false releases.

    Checks: T-GATE-71
    """

    directory: ClassVar[tempfile.TemporaryDirectory[str]]
    repository: ClassVar[Path]
    good: ClassVar[str]
    missing: ClassVar[str]
    excluded: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        cls.repository = Path(cls.directory.name) / "repository"
        cls.repository.mkdir()
        run_git(cls.repository, "init", "--quiet", "--initial-branch=main")
        write_files(cls.repository, OUTSIDE)
        write_files(cls.repository / APP, {**SHIPPED, **LEFT_OUT})
        cls.good = commit_all(cls.repository, "Good fixture commit")
        run_git(cls.repository, "switch", "--quiet", "--create", "refusals")
        write_files(cls.repository / APP, {"README.md": readme(GOOD_ROWS + MISSING_ROW)})
        cls.missing = commit_all(cls.repository, "README cites a missing path")
        write_files(cls.repository / APP, {"README.md": readme(GOOD_ROWS + EXCLUDED_ROW)})
        cls.excluded = commit_all(cls.repository, "README cites an excluded path")
        run_git(cls.repository, "switch", "--quiet", "main")
        # The working tree now differs from HEAD; a build must not see any of it.
        write_files(
            cls.repository / APP, {"src/case_store.py": "class Changed:\n    pass\n", "src/untracked.py": "x = 1\n"}
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.directory.cleanup()

    def setUp(self) -> None:
        output = tempfile.TemporaryDirectory()
        self.addCleanup(output.cleanup)
        self.output = Path(output.name)

    def build_command(
        self, *arguments: str, name: str = "release.zip"
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        target = self.output / name
        command = [sys.executable, str(SCRIPT), "--repository", str(self.repository / APP), "--output", str(target)]
        completed = subprocess.run(
            [*command, *arguments], capture_output=True, text=True, check=False, env=git_environment()
        )
        return completed, target

    def test_two_builds_from_one_commit_are_byte_identical(self) -> None:
        first, first_path = self.build_command(name="first.zip")
        second, second_path = self.build_command(name="second.zip")
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr + second.stderr)
        data = first_path.read_bytes()
        self.assertEqual(data, second_path.read_bytes())
        digest = hashlib.sha256(data).hexdigest()
        self.assertIn(f"sha256 {digest}  first.zip", first.stdout.splitlines())
        self.assertIn(f"commit {self.good}", first.stdout.splitlines())
        again = build_release.build(self.repository / APP, commit=self.good)
        self.assertEqual(again.archive, data)
        self.assertEqual(again.sha256, digest)

    def test_the_manifest_lists_every_other_file_with_its_size_and_sha256(self) -> None:
        release = build_release.build(self.repository / APP)
        with zipfile.ZipFile(io.BytesIO(release.archive)) as archive:
            manifest = json.loads(archive.read(build_release.MANIFEST_NAME))
            others = [name for name in archive.namelist() if name != build_release.MANIFEST_NAME]
            self.assertEqual([item["path"] for item in manifest["files"]], others)
            for item in manifest["files"]:
                data = archive.read(item["path"])
                self.assertEqual(item["size"], len(data), item["path"])
                self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest(), item["path"])
                self.assertEqual(data, SHIPPED[item["path"]].encode("ascii"), item["path"])
        self.assertEqual(manifest["schema"], build_release.MANIFEST_SCHEMA)
        self.assertEqual(manifest["commit"], self.good)
        self.assertEqual(manifest["directory"], APP)
        self.assertEqual(manifest["excluded"], list(build_release.EXCLUDED_PATHS))
        self.assertEqual(release.manifest, archive_member(release.archive, build_release.MANIFEST_NAME))

    def test_the_excluded_paths_are_absent_and_every_other_file_of_the_commit_is_present(self) -> None:
        names = zip_names(build_release.build(self.repository / APP).archive)
        self.assertEqual(sorted(names), sorted([*SHIPPED, build_release.MANIFEST_NAME]))
        for path in LEFT_OUT:
            with self.subTest(path=path):
                self.assertTrue(build_release.is_excluded(path))
                self.assertNotIn(path, names)
        self.assertNotIn("other/notes.txt", names)

    def test_the_exclusion_list_holds_the_paths_of_adr_0016_item_3_and_adr_0034(self) -> None:
        for path in ("AGENTS.md", "planning/", "scripts/workflow.py", "tests/test_workflow.py", "spikes/"):
            self.assertIn(path, build_release.EXCLUDED_PATHS)
        for path in ("scripts/check_map.py", "tests/test_check_map.py", "README.md", "src/case_store.py"):
            self.assertFalse(build_release.is_excluded(path), path)
        self.assertTrue(build_release.is_excluded("Planning/PLAN.md"))
        self.assertTrue(build_release.is_excluded("planning"))

    def test_entries_are_sorted_with_fixed_metadata(self) -> None:
        with zipfile.ZipFile(io.BytesIO(build_release.build(self.repository / APP).archive)) as archive:
            infos = archive.infolist()
            self.assertEqual(archive.comment, b"")
        names = [info.filename for info in infos]
        self.assertEqual(names, sorted(names, key=lambda name: name.encode("utf-8")))
        for info in infos:
            with self.subTest(path=info.filename):
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(info.extra, b"")
                self.assertEqual(info.create_system, 3)
                mode = 0o100755 if info.filename in EXECUTABLE else 0o100644
                self.assertEqual(info.external_attr >> 16, mode)

    def test_the_build_reads_the_commit_and_never_the_working_tree(self) -> None:
        release = build_release.build(self.repository / APP)
        self.assertNotIn("src/untracked.py", zip_names(release.archive))
        committed = SHIPPED["src/case_store.py"].encode("ascii")
        self.assertEqual(archive_member(release.archive, "src/case_store.py"), committed)

    def test_the_assignment_directory_may_be_named_from_the_repository_top(self) -> None:
        nested = build_release.build(self.repository / APP)
        from_top = build_release.build(self.repository, prefix=APP)
        self.assertEqual(nested.archive, from_top.archive)

    def test_the_assignment_directory_may_be_the_repository_root(self) -> None:
        root = self.output / "root-repository"
        root.mkdir()
        run_git(root, "init", "--quiet", "--initial-branch=main")
        row = "| Advanced Feature 1 | A value | src/app.py (L1-L1) | VALUE | Root row. |\n"
        write_files(root, {"README.md": readme(row), "src/app.py": "VALUE = 1\n", "AGENTS.md": "# Rules\n"})
        write_files(root, {"planning/PLAN.md": "# Plan\n"})
        run_git(root, "add", "--all")
        run_git(root, "commit", "--quiet", "--message", "Root fixture")
        release = build_release.build(root)
        self.assertEqual(release.prefix, "")
        self.assertEqual(sorted(zip_names(release.archive)), ["MANIFEST.json", "README.md", "src/app.py"])
        self.assertEqual(release.notes, ())

    def test_a_readme_that_cites_a_missing_path_is_refused(self) -> None:
        completed, target = self.build_command("--commit", self.missing)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("src/absent_module.py, which the archive lacks", completed.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_a_readme_that_cites_an_excluded_path_is_refused(self) -> None:
        completed, target = self.build_command("--commit", self.excluded)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("planning/PLAN.md, a path that the archive leaves out", completed.stderr)
        self.assertFalse(target.exists())

    def test_an_include_that_forces_an_excluded_path_is_refused(self) -> None:
        completed, target = self.build_command("--include", "planning/PLAN.md")
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("--include planning/PLAN.md: the path is on the exclusion list", completed.stderr)
        self.assertFalse(target.exists())
        for path in ("AGENTS.md", "planning", "scripts/workflow.py", "tests/samples.py", "spikes/a1_probe/probe.py"):
            with self.subTest(path=path), self.assertRaises(build_release.BuildRefusedError):
                build_release.build(self.repository / APP, includes=[path])

    def test_an_include_of_a_shipped_path_is_accepted_and_of_an_absent_path_refused(self) -> None:
        release = build_release.build(self.repository / APP, includes=["src/case_store.py", "src", "deploy/"])
        self.assertIn("src/case_store.py", zip_names(release.archive))
        for path in ("src/untracked.py", "../outside.txt", "/etc/hosts"):
            with self.subTest(path=path), self.assertRaises(build_release.BuildRefusedError):
                build_release.build(self.repository / APP, includes=[path])

    def test_a_refusal_leaves_an_existing_output_untouched(self) -> None:
        target = self.output / "release.zip"
        target.write_bytes(b"previous archive")
        completed, _ = self.build_command("--commit", self.missing)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(target.read_bytes(), b"previous archive")
        self.assertEqual(sorted(path.name for path in self.output.iterdir()), ["release.zip"])

    def test_an_unknown_commit_is_an_error_and_writes_nothing(self) -> None:
        completed, target = self.build_command("--commit", "no-such-revision")
        self.assertEqual(completed.returncode, 2, completed.stdout)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
