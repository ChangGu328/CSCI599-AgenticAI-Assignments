"""Tests of scripts/sample_scan.py: the identifier scan of src/ and the comparison of each service's first commit
with a pinned template corpus.

Standard library only. The scans run on synthetic sources; the comparison reads a throwaway Git repository that
the tests create in a temporary directory, with a fake identity, fixed dates and no global or system Git
configuration, and a fixture corpus whose templates are synthetic text written for these tests (no sample's code is
copied here). Nothing reads or writes the repository of the assignment. The Git tests are skipped when git is not
on PATH. tests/test_app_interface.py runs the same identifier scan on the working tree's src/.

Checks: T-OBJ-12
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
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import sample_scan as scan  # noqa: E402

PLAN = ASSIGNMENT_ROOT / "planning" / "IMPLEMENTATION_PLAN.md"

LISTED_SOURCE = """
import json as Response
from typing import TypedDict


class APState(TypedDict):
    past_steps: list[str]


def human_approve(should_end: bool) -> None:
    holder.escalate = 1
    configure(save_memory=True)
    graph.add_node("grade_documents", step)
    state = {"knowledge_gap": 1}
    match state:
        case {"x": send_task}:
            pass
    thread = f"ap-invoice-{case_id}"


AUTO_APPROVE_THRESHOLD = 10
"""

CLEAN_SOURCE = '''
"""A docstring that mentions escalate and past_steps in prose only."""
from starlette.responses import JSONResponse


class CaseFacts:
    acted: bool


def read_case(case_id: str) -> dict[str, str]:
    # A comment that says Act and Response is not a defined name.
    return {"case": case_id, "thread": f"case-{case_id}"}
'''

# Synthetic text for the comparison tests: the "template" and a package file that shares its six body lines.
TEMPLATE = """import os
from typing import Any


def run_server(port: int) -> None:
    config = load(port)
    app = build(config)
    app.add_route("/a", handler_a)
    app.add_route("/b", handler_b)
    app.start()
    wait(app)
"""
SHARED = """# Our own header comment.
import sys

def run_server(port: int) -> None:   # same line, other comment
    config  =  load(port)


    app = build(config)
    app.add_route("/a", handler_a)
    app.add_route("/b", handler_b)
    app.start()
    report(app)
"""


def kinds(findings: list[scan.Finding]) -> set[tuple[str, str]]:
    return {(finding.kind, finding.name) for finding in findings}


class IdentifierScanTest(unittest.TestCase):
    def test_every_kind_of_project_defined_name_and_key_is_found(self) -> None:
        found = kinds(scan.scan_files({"src/desk/graph.py": LISTED_SOURCE.encode("ascii")}))
        expected = {
            ("import", "Response"),
            ("definition", "APState"),
            ("assigned name", "past_steps"),
            ("definition", "human_approve"),
            ("argument", "should_end"),
            ("assigned attribute", "escalate"),
            ("keyword", "save_memory"),
            ("string", "grade_documents"),
            ("string", "knowledge_gap"),
            ("pattern capture", "send_task"),
            ("assigned name", "AUTO_APPROVE_THRESHOLD"),
            ("thread id", "ap-invoice-"),
        }
        self.assertEqual(found, expected)

    def test_prose_comments_and_other_names_are_not_findings(self) -> None:
        self.assertEqual(scan.scan_files({"src/desk/case.py": CLEAN_SOURCE.encode("ascii")}), [])

    def test_text_files_are_scanned_for_whole_words_and_thread_ids(self) -> None:
        page = "<p>{{ case.past_steps }}</p>\n<p>Actual Responses</p>\n<p>Act</p>\n<a href='/t/ap-invoice-7'>x</a>\n"
        found = scan.scan_files({"src/desk/templates/case.html": page.encode("ascii")})
        self.assertEqual(
            [(item.line, item.kind, item.name) for item in found],
            [(1, "text", "past_steps"), (3, "text", "Act"), (4, "thread id", "ap-invoice-")],
        )

    def test_an_unparsable_python_file_is_a_finding_and_binary_files_are_skipped(self) -> None:
        found = scan.scan_files({"src/broken.py": b"def broken(:\n", "src/logo.png": b"\x89PNG\0past_steps"})
        self.assertEqual([item.kind for item in found], ["unparsed"])

    def test_the_working_tree_reader_skips_caches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "desk" / "__pycache__").mkdir(parents=True)
            (root / "desk" / "app.py").write_text("VALUE = 1\n", encoding="ascii")
            (root / "desk" / "__pycache__" / "app.cpython-313.pyc").write_bytes(b"\0past_steps")
            self.assertEqual(list(scan.worktree_files(root)), ["src/desk/app.py"])

    @unittest.skipUnless(PLAN.is_file(), "planning/ is not in this tree (the release archive leaves it out)")
    def test_the_list_is_the_list_of_plan_section_5(self) -> None:
        text = PLAN.read_text(encoding="utf-8")
        start = text.index("Names and starting points")
        paragraph = text[start : text.index("\n\n", start)]
        names = [item for item in paragraph.split("`")[1::2] if "<" not in item]
        self.assertEqual(tuple(names), scan.SAMPLE_IDENTIFIERS)
        self.assertIn(f"`{scan.THREAD_ID}<id>`", paragraph)


class ComparisonTest(unittest.TestCase):
    def template(self, path: str, text: str) -> scan.Template:
        data = text.encode("ascii")
        lines = tuple(scan.normalized_lines(path, data))
        return scan.Template(path, hashlib.sha256(data).hexdigest(), "synthetic", "starter", lines)

    def test_normalization_drops_comments_imports_and_blank_lines(self) -> None:
        source = "import os\nfrom a import (\n    b,\n    c,\n)\n\nx  =  1  # note\n# alone\ny = '# kept'\n"
        self.assertEqual(scan.normalized_lines("m.py", source.encode("ascii")), ["x = 1", "y = '# kept'"])
        self.assertEqual(scan.normalized_lines("m.js", b"import x from 'y';\n// c\nrun();\n"), ["run();"])

    def test_six_shared_normalized_lines_are_a_run_and_five_are_not(self) -> None:
        template = self.template("starter/server.py", TEMPLATE)
        result = scan.compare_service({"src/desk/server.py": SHARED.encode("ascii")}, [template])
        self.assertEqual(result["longest_run_with_any_template"], 6)
        self.assertEqual(result["runs_of_6_or_more"][0]["longest_run"], 6)
        five = SHARED.replace('    app.add_route("/b", handler_b)\n', "    other()\n")
        result = scan.compare_service({"src/desk/server.py": five.encode("ascii")}, [template])
        self.assertEqual(result["runs_of_6_or_more"], [])

    def test_a_byte_equal_file_is_found_and_an_empty_one_is_listed_apart(self) -> None:
        templates = [self.template("starter/server.py", TEMPLATE), self.template("starter/__init__.py", "")]
        files = {"src/gate/server.py": TEMPLATE.encode("ascii"), "src/gate/__init__.py": b""}
        result = scan.compare_service(files, templates)
        self.assertEqual(result["byte_equal"], [{"file": "src/gate/server.py", "template": "starter/server.py"}])
        self.assertEqual(
            result["byte_equal_without_content"], [{"file": "src/gate/__init__.py", "template": "starter/__init__.py"}]
        )

    def test_a_template_that_does_not_match_its_digest_is_not_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "good.py").write_text(TEMPLATE, encoding="ascii")
            (root / "changed.py").write_text(TEMPLATE + "extra()\n", encoding="ascii")
            digest = hashlib.sha256(TEMPLATE.encode("ascii")).hexdigest()
            manifest = root / "corpus.json"
            entries = [
                {"path": "good.py", "sha256": digest, "source": "synthetic", "kind": "starter"},
                {"path": "changed.py", "sha256": digest, "source": "synthetic", "kind": "starter"},
                {"path": "absent.py", "sha256": digest, "source": "synthetic", "kind": "starter"},
            ]
            manifest.write_text(json.dumps({"schema": scan.CORPUS_SCHEMA, "templates": entries}), encoding="ascii")
            templates, problems, kept = scan.load_corpus(manifest, root)
            self.assertEqual([template.path for template in templates], ["good.py"])
            self.assertEqual(len(problems), 2)
            self.assertEqual(len(kept["manifest_sha256"]), 64)
            manifest.write_text(json.dumps({"schema": "other"}), encoding="ascii")
            with self.assertRaises(scan.InputError):
                scan.load_corpus(manifest, root)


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


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")


@unittest.skipIf(shutil.which("git") is None, "git is not on PATH: the comparison reads commits through Git")
class CheckTest(unittest.TestCase):
    """The whole check on a throwaway repository: first commits, the corpus, the scan of src/ at the commit."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repository = Path(self.directory.name) / "repo"
        self.app = self.repository / "capstone"
        self.corpus = Path(self.directory.name) / "corpus"
        self.repository.mkdir()
        run_git(self.repository, "init", "--quiet", "--initial-branch=main")
        write(self.app, {"src/desk/app.py": "VALUE = 1\n", "src/gate/app.py": "LIMIT = 2\n", "README.md": "# F\n"})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Desk and gate")
        write(self.app, {"src/counterparty/app.py": "PERSONA = 3\n"})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Counterparty")
        self.first_desk = run_git(self.repository, "rev-parse", "HEAD~1")
        write(self.corpus, {"starter/server.py": TEMPLATE})
        digest = hashlib.sha256(TEMPLATE.encode("ascii")).hexdigest()
        self.manifest = Path(self.directory.name) / "corpus.json"
        entry = {"path": "starter/server.py", "sha256": digest, "source": "synthetic", "kind": "starter"}
        self.manifest.write_text(json.dumps({"schema": scan.CORPUS_SCHEMA, "templates": [entry]}), encoding="ascii")

    def run_check(self, corpus: bool = True) -> dict[str, Any]:
        return scan.check(repository=self.app, corpus=(self.manifest, self.corpus) if corpus else None)

    def failed(self, report: dict[str, Any]) -> list[str]:
        return [entry["name"] for entry in report["checks"] if not entry["passed"]]

    def test_a_clean_tree_passes_with_a_corpus(self) -> None:
        report = self.run_check()
        self.assertTrue(report["passed"], self.failed(report))
        services = {entry["service"]: entry for entry in report["services"]}
        self.assertEqual(services["desk"]["first_commit"], self.first_desk)
        self.assertEqual(services["counterparty"]["files_at_first_commit"], 1)
        self.assertEqual(report["scan"]["files"], 3)

    def test_without_a_corpus_the_comparison_is_not_evaluated_and_fails(self) -> None:
        report = self.run_check(corpus=False)
        self.assertFalse(report["passed"])
        statuses = [entry.get("status") for entry in report["checks"][:2]]
        self.assertEqual(statuses, ["not evaluated", "not evaluated"])

    def test_only_the_first_commit_of_a_package_is_compared(self) -> None:
        write(self.app, {"src/desk/server.py": SHARED})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Later desk change")
        self.assertTrue(self.run_check()["passed"])

    def test_a_package_added_again_keeps_its_first_commit(self) -> None:
        write(self.app, {"src/gate/app.py": "LIMIT = 2\n"})
        shutil.rmtree(self.app / "src" / "desk")
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Remove desk")
        write(self.app, {"src/desk/server.py": TEMPLATE})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Desk again")
        report = self.run_check()
        self.assertEqual(self.failed(report), [])
        self.assertEqual(report["services"][0]["first_commit"], self.first_desk)

    def test_a_listed_identifier_at_the_commit_fails_and_the_command_writes_a_new_report(self) -> None:
        write(self.app, {"src/desk/graph.py": "def human_approve() -> None:\n    pass\n"})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Listed name")
        report = self.run_check()
        self.assertEqual(
            self.failed(report),
            ["0 project-defined names, state keys, node names or dictionary keys equal a listed identifier"],
        )
        self.assertEqual(report["checks"][2]["problems"], ["src/desk/graph.py:1 definition human_approve"])


@unittest.skipIf(shutil.which("git") is None, "git is not on PATH: the comparison reads commits through Git")
class FirstCommitTemplateTest(unittest.TestCase):
    """A service whose first commit holds a template's file fails both comparison criteria."""

    def test_byte_equal_first_commit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repository = base / "repo"
            repository.mkdir()
            run_git(repository, "init", "--quiet", "--initial-branch=main")
            write(
                repository,
                {"src/desk/server.py": TEMPLATE, "src/gate/app.py": "X = 1\n", "src/counterparty/a.py": "Y = 2\n"},
            )
            run_git(repository, "add", "--all")
            run_git(repository, "commit", "--quiet", "--message", "Start from a template")
            write(base / "corpus", {"server.py": TEMPLATE})
            digest = hashlib.sha256(TEMPLATE.encode("ascii")).hexdigest()
            manifest = base / "corpus.json"
            entry = {"path": "server.py", "sha256": digest, "source": "synthetic", "kind": "starter"}
            manifest.write_text(json.dumps({"schema": scan.CORPUS_SCHEMA, "templates": [entry]}), encoding="ascii")
            report = scan.check(repository=repository, corpus=(manifest, base / "corpus"))
            self.assertFalse(report["checks"][0]["passed"])
            self.assertFalse(report["checks"][1]["passed"])
            self.assertIn("src/desk/server.py equals server.py", report["checks"][0]["problems"])
            output = base / "report.json"
            arguments = ["--report", str(output), "--commit", "HEAD"]
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                scan.main([*arguments, "--corpus", str(manifest)])
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
