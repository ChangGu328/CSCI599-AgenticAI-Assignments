"""Tests of scripts/module_compare.py: the modules of a branch against a pinned corpus, and the scan of src/.

Standard library only. Each test builds a throwaway Git repository in a temporary directory, with a fake identity,
fixed dates and no global or system Git configuration, and a fixture corpus whose templates are synthetic text
written for these tests (no sample's code is copied here). The command runs through main() on that repository and
the tests read its exit status and its JSON report; one test runs a copy of the script as a command. Nothing reads or
writes the repository of the assignment. The Git tests are skipped when git is not on PATH.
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
from contextlib import redirect_stderr, redirect_stdout, suppress
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import module_compare  # noqa: E402
import sample_scan  # noqa: E402

DASH = chr(0x2014)
TRAILER = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
FIRST_URL = "https://example.org/first/sample.py"
SECOND_URL = "https://example.org/second/tutorial.py"
NEEDS_GIT = "git is not on PATH: the comparison reads commits through Git"

LISTED = "every module added or changed"
RUNS = "unattributed run"
SHARE = "50 percent or more"
IDENTIFIERS = "listed identifier"


def numbered(name: str, count: int) -> list[str]:
    return [f"{name}_{index} = {index}" for index in range(count)]


FIRST = numbered("first_sample", 8)
SECOND = numbered("second_sample", 8)


def text_of(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def module(shared: list[str], own: int = 20) -> str:
    """A module of own lines with the shared lines in the middle of them."""
    return text_of([*numbered("own_head", own // 2), *shared, *numbered("own_tail", own - own // 2)])


def attribution(url: str) -> str:
    return f"# Adapted from {url} {DASH} Fixture text only."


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
        path.write_text(text, encoding="utf-8")


@unittest.skipIf(shutil.which("git") is None, NEEDS_GIT)
class RepositoryCase(unittest.TestCase):
    """The throwaway repository: main holds the base commit, the branch feature is checked out on top of it."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repository = self.root / "repo"
        self.app = self.repository / "assignment4"
        self.corpus = self.root / "corpus"
        self.manifest = self.root / "corpus.json"
        self.runs = 0
        self.repository.mkdir()
        run_git(self.repository, "init", "--quiet", "--initial-branch=main")
        self.base = self.commit(
            "Base", {"src/desk/app.py": text_of(numbered("base_app", 4)), "src/desk/old.py": "OLD_VALUE = 1\n"}
        )
        run_git(self.repository, "checkout", "--quiet", "-b", "feature")
        write(self.corpus, {"first.py": text_of(FIRST), "second.py": text_of(SECOND)})
        self.write_manifest(self.manifest, {"first.py": FIRST_URL, "second.py": SECOND_URL})

    def commit(self, message: str, files: dict[str, str]) -> str:
        write(self.app, files)
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", message)
        return run_git(self.repository, "rev-parse", "HEAD")

    def write_manifest(self, path: Path, sources: dict[str, str]) -> None:
        """A manifest of schema a4-template-corpus/1 that pins the current bytes of the named templates."""
        entries = [
            {
                "path": name,
                "sha256": hashlib.sha256((self.corpus / name).read_bytes()).hexdigest(),
                "source": url,
                "kind": "sample",
            }
            for name, url in sources.items()
        ]
        path.write_text(json.dumps({"schema": "a4-template-corpus/1", "templates": entries}), encoding="ascii")

    def corpus_arguments(self) -> list[str]:
        return ["--corpus", str(self.manifest), "--corpus-root", str(self.corpus)]

    def call(self, *arguments: str) -> tuple[int, str, str]:
        """The exit status, standard output and standard error of main() on the throwaway repository."""
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(module_compare, "ASSIGNMENT", self.app),
            mock.patch.dict(os.environ, git_environment(), clear=True),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            status = module_compare.main(["--check", "T-OBJ-06", *arguments])
        return status, out.getvalue(), err.getvalue()

    def compare(self, *extra: str, corpus: bool = True, base: str = "main") -> dict[str, Any]:
        """The report of one run; the exit status agrees with it."""
        self.runs += 1
        path = self.root / f"report-{self.runs}.json"
        given = self.corpus_arguments() if corpus else []
        status, out, err = self.call("--base", base, "--report", str(path), *given, *extra)
        self.assertEqual(err, "")
        report: dict[str, Any] = json.loads(path.read_bytes())
        self.assertEqual(status, 0 if report["passed"] else 1)
        self.assertEqual(report["passed"], all(item["passed"] for item in report["criteria"]))
        expected = [f"{'PASS' if item['passed'] else 'FAIL'}  {item['name']}" for item in report["criteria"]]
        self.assertEqual(out.splitlines(), expected)
        return report

    def criterion(self, report: dict[str, Any], words: str) -> dict[str, Any]:
        (found,) = [item for item in report["criteria"] if words in item["name"]]
        return dict(found)

    def failed(self, report: dict[str, Any]) -> list[str]:
        """Which of the four criteria failed, by their words."""
        self.assertEqual(len(report["criteria"]), 4)
        return [words for words in (LISTED, RUNS, SHARE, IDENTIFIERS) if not self.criterion(report, words)["passed"]]

    def listed(self, report: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {item["path"]: item for item in report["modules"]}

    def compare_module(self, text: str) -> dict[str, Any]:
        """The report of a branch that adds one module with this text."""
        self.commit("Add a module", {"src/desk/new.py": text})
        return self.compare()


class ListedModulesTest(RepositoryCase):
    """Which modules of the branch are listed, with their commits and with every template.

    Checks: T-OBJ-06
    """

    def test_added_and_changed_modules_are_listed_with_their_commits_and_unchanged_ones_are_not(self) -> None:
        first = self.commit(
            "Add and change",
            {"src/desk/new.py": module([]), "src/desk/app.py": "CHANGED = 1\n", "deploy/run.py": "RUN = 1\n"},
        )
        second = self.commit("Change again", {"src/desk/new.py": module([], own=22), "db/grants.sql": "select 1;\n"})
        report = self.compare()
        commits = {path: [item["commit"] for item in row["commits"]] for path, row in self.listed(report).items()}
        self.assertEqual(
            commits,
            {
                "db/grants.sql": [second],
                "deploy/run.py": [first],
                "src/desk/app.py": [first],
                "src/desk/new.py": [first, second],
            },
        )
        self.assertTrue(report["passed"])
        self.assertEqual(self.criterion(report, LISTED)["modules"], 4)
        self.assertEqual(report["range"], {"base": "main", "merge_base": self.base, "head": second})
        self.assertEqual((report["schema"], report["check_id"]), ("a4-exit-check/1", "T-OBJ-06"))

    def test_every_listed_module_is_compared_with_every_template_of_every_corpus(self) -> None:
        write(self.corpus, {"cells/third.py.txt": text_of(numbered("third_sample", 8))})
        other = self.root / "other.json"
        self.write_manifest(other, {"cells/third.py.txt": "https://example.org/third"})
        self.commit("Add", {"src/desk/new.py": module(FIRST[:3]), "evals/score.py": module(SECOND[:2])})
        report = self.compare("--corpus", str(other), "--corpus-root", str(self.corpus))
        runs = {
            path: {row["template"]: row["longest_run"] for row in item["comparisons"]}
            for path, item in self.listed(report).items()
        }
        self.assertEqual(
            runs,
            {
                "evals/score.py": {"first.py": 0, "second.py": 2, "cells/third.py.txt": 0},
                "src/desk/new.py": {"first.py": 3, "second.py": 0, "cells/third.py.txt": 0},
            },
        )
        self.assertEqual(self.listed(report)["src/desk/new.py"]["longest_run"], 3)
        self.assertTrue(report["passed"])
        self.assertEqual(self.criterion(report, LISTED)["templates"], 3)
        digests = [item["manifest_sha256"] for item in report["corpora"]]
        self.assertEqual(digests, [hashlib.sha256(path.read_bytes()).hexdigest() for path in (self.manifest, other)])

    def test_the_second_corpus_fails_a_module_too(self) -> None:
        write(self.corpus, {"cells/third.py.txt": text_of(numbered("third_sample", 8))})
        other = self.root / "other.json"
        self.write_manifest(other, {"cells/third.py.txt": "https://example.org/third"})
        self.commit("Add", {"src/desk/new.py": module(numbered("third_sample", 6))})
        report = self.compare("--corpus", str(other), "--corpus-root", str(self.corpus))
        self.assertEqual(self.failed(report), [RUNS])

    def test_other_files_and_other_directories_are_not_modules(self) -> None:
        # Outside the assignment, one of them with the path of a module that the branch did not change.
        write(self.repository, {"other/src/desk/outside.py": "OUTSIDE = 1\n", "src/desk/old.py": "OUTSIDE = 2\n"})
        self.commit(
            "Add",
            {
                "src/desk/new.py": module([]),
                "src/desk/page.html": "<p>page</p>\n",
                "src/desk/notes.md": "Notes.\n",
                "planning/tool.py": "TOOL = 1\n",
                "README.md": "Read me.\n",
            },
        )
        self.assertEqual(sorted(self.listed(self.compare())), ["src/desk/new.py", "src/desk/page.html"])

    def test_the_given_prefixes_replace_the_default_ones(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([]), "planning/tool.py": "TOOL = 1\n", "evals/e.py": "E = 1\n"})
        report = self.compare("--prefix", "planning/", "--prefix", "evals/")
        self.assertEqual(sorted(self.listed(report)), ["evals/e.py", "planning/tool.py"])

    def test_each_default_prefix_is_listed(self) -> None:
        paths = ["db/a.sql", "deploy/a.py", "evals/a.py", "scripts/a.py", "src/a.py"]
        self.commit("Add", dict.fromkeys(paths, "VALUE = 1\n"))
        self.assertEqual(sorted(self.listed(self.compare())), paths)

    def test_a_renamed_and_edited_module_is_listed_under_its_new_name(self) -> None:
        run_git(self.app, "mv", "src/desk/app.py", "src/desk/renamed.py")
        commit = self.commit("Rename", {"src/desk/renamed.py": text_of([*numbered("base_app", 4), "edited = 1"])})
        self.assertRegex(run_git(self.repository, "show", "--name-status", "--format=", commit), r"\AR\d\d\d\t")
        row = self.listed(self.compare())["src/desk/renamed.py"]
        self.assertEqual([item["commit"] for item in row["commits"]], [commit])
        self.assertEqual(sorted(self.listed(self.compare())), ["src/desk/renamed.py"])

    def test_a_module_removed_again_is_not_listed(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([]), "src/desk/gone.py": module(FIRST)})
        (self.app / "src" / "desk" / "gone.py").unlink()
        self.commit("Remove", {})
        report = self.compare()
        self.assertEqual(sorted(self.listed(report)), ["src/desk/new.py"])
        self.assertTrue(report["passed"])

    def test_the_range_starts_at_the_merge_base_and_ends_at_the_given_head(self) -> None:
        wanted = self.commit("Add", {"src/desk/new.py": module([])})
        later = self.commit("Later", {"src/desk/late.py": module(FIRST), "src/desk/new.py": module(FIRST)})
        run_git(self.repository, "checkout", "--quiet", "main")
        self.commit("Main goes on", {"src/desk/old.py": "OLD_VALUE = 2\n"})
        run_git(self.repository, "checkout", "--quiet", "feature")
        report = self.compare("--head", wanted)
        self.assertEqual(sorted(self.listed(report)), ["src/desk/new.py"])
        self.assertEqual([item["commit"] for item in self.listed(report)["src/desk/new.py"]["commits"]], [wanted])
        self.assertEqual(report["range"], {"base": "main", "merge_base": self.base, "head": wanted})
        self.assertTrue(report["passed"])
        self.assertEqual(self.compare()["range"]["head"], later)

    def test_the_text_of_the_head_commit_is_compared_and_not_the_working_tree(self) -> None:
        self.commit("Add", {"src/desk/new.py": module(FIRST)})
        write(self.app, {"src/desk/new.py": module([])})
        report = self.compare()
        self.assertEqual(self.failed(report), [RUNS])
        self.assertEqual(self.listed(report)["src/desk/new.py"]["longest_run"], 8)

    def test_the_report_holds_no_template_text(self) -> None:
        report = self.compare_module(module(FIRST))
        self.assertNotIn(FIRST[0], json.dumps(report))
        self.assertNotIn(str(self.root), json.dumps(report))


class ModelWrittenTest(RepositoryCase):
    """The model-written flag of a module follows the trailer of its commits.

    Checks: T-OBJ-06
    """

    def test_the_flag_follows_the_claude_co_author_trailer(self) -> None:
        by_model = self.commit("Add one" + TRAILER, {"src/desk/one.py": module([])})
        by_hand = self.commit("Add two", {"src/desk/two.py": module([])})
        listed = self.listed(self.compare())
        self.assertIs(listed["src/desk/one.py"]["model_written"], True)
        self.assertEqual(listed["src/desk/one.py"]["commits"], [{"commit": by_model, "model_written": True}])
        self.assertIs(listed["src/desk/two.py"]["model_written"], False)
        self.assertEqual(listed["src/desk/two.py"]["commits"], [{"commit": by_hand, "model_written": False}])

    def test_one_commit_with_the_trailer_marks_the_module(self) -> None:
        for path, messages in (
            ("src/desk/first.py", ("One" + TRAILER, "Two")),
            ("src/desk/last.py", ("One", "Two" + TRAILER)),
        ):
            with self.subTest(path=path):
                for size, message in enumerate(messages, 10):
                    self.commit(message, {path: module([], own=size)})
                row = self.listed(self.compare())[path]
                self.assertIs(row["model_written"], True)
                self.assertEqual([item["model_written"] for item in row["commits"]], [TRAILER in m for m in messages])

    def test_a_human_co_author_or_the_name_in_the_subject_does_not_mark_the_module(self) -> None:
        human = "\n\nCo-Authored-By: Another Person <person@example.invalid>"
        self.commit("Add Claude settings" + human, {"src/desk/one.py": module([])})
        self.assertIs(self.listed(self.compare())["src/desk/one.py"]["model_written"], False)

    def test_a_module_without_the_trailer_is_compared_all_the_same(self) -> None:
        self.commit("Add by hand", {"src/desk/one.py": module(FIRST)})
        self.assertEqual(self.failed(self.compare()), [RUNS])


class SharedRunTest(RepositoryCase):
    """The unattributed run of 6 normalized lines and what counts as a line of it.

    Checks: T-OBJ-06
    """

    def run_of(self, report: dict[str, Any], template: str = "first.py") -> int:
        rows = self.listed(report)["src/desk/new.py"]["comparisons"]
        (size,) = [row["longest_run"] for row in rows if row["template"] == template]
        return int(size)

    def test_a_run_of_six_fails(self) -> None:
        report = self.compare_module(module(FIRST[1:7]))
        self.assertEqual(self.run_of(report), 6)
        self.assertEqual(self.failed(report), [RUNS])
        (problem,) = self.criterion(report, RUNS)["problems"]
        self.assertIn("src/desk/new.py", problem)
        self.assertIn("first.py", problem)

    def test_a_run_of_five_passes(self) -> None:
        report = self.compare_module(module(FIRST[1:6]))
        self.assertEqual(self.run_of(report), 5)
        self.assertEqual(self.failed(report), [])
        self.assertEqual(self.listed(report)["src/desk/new.py"]["largest_share_in_runs"], 0.0)

    def test_a_run_of_lines_that_a_long_template_repeats_fails(self) -> None:
        write(self.corpus, {"first.py": text_of(FIRST * 30)})
        self.write_manifest(self.manifest, {"first.py": FIRST_URL, "second.py": SECOND_URL})
        report = self.compare_module(module(FIRST[:6]))
        self.assertEqual(self.run_of(report), 6)
        self.assertEqual(self.failed(report), [RUNS])

    def test_two_runs_of_three_lines_are_no_run_of_six(self) -> None:
        report = self.compare_module(module([*FIRST[:3], "between = 1", *FIRST[3:6]]))
        self.assertEqual(self.run_of(report), 3)
        self.assertEqual(self.failed(report), [])

    def test_a_run_in_a_page_template_and_in_sql_fails_too(self) -> None:
        for name in ("src/desk/page.html", "db/tables.sql"):
            with self.subTest(name=name):
                self.commit("Add", {name: module(FIRST[:6])})
                report = self.compare()
                self.assertEqual(self.failed(report), [RUNS])
                self.assertTrue(any(name in problem for problem in self.criterion(report, RUNS)["problems"]))

    def test_comments_blank_lines_and_imports_do_not_lengthen_a_run(self) -> None:
        body = ["import os", "from typing import (", "    Any,", ")", "", "# A shared comment.", *FIRST[:5]]
        body += ["", "# Another shared comment.", "import sys"]
        write(self.corpus, {"first.py": text_of(body)})
        self.write_manifest(self.manifest, {"first.py": FIRST_URL, "second.py": SECOND_URL})
        report = self.compare_module(module(body))
        self.assertEqual(self.run_of(report), 5)
        self.assertEqual(self.failed(report), [])

    def test_comments_blank_lines_imports_and_white_space_do_not_hide_a_run(self) -> None:
        hidden = [
            FIRST[0],
            "# An own comment.",
            FIRST[1] + "  # an own note",
            "",
            "import os",
            FIRST[2].replace(" = ", "   =  "),
            "from typing import (",
            "    Any,",
            ")",
            *FIRST[3:6],
        ]
        report = self.compare_module(module(hidden))
        self.assertEqual(self.run_of(report), 6)
        self.assertEqual(self.failed(report), [RUNS])

    def test_comments_and_imports_of_the_template_do_not_hide_a_run(self) -> None:
        body = [*FIRST[:2], "# A comment of the template.", "import os", "", FIRST[2] + "  # a note", *FIRST[3:]]
        write(self.corpus, {"first.py": text_of(body)})
        self.write_manifest(self.manifest, {"first.py": FIRST_URL, "second.py": SECOND_URL})
        report = self.compare_module(module(FIRST[:6]))
        self.assertEqual(self.run_of(report), 6)
        self.assertEqual(self.failed(report), [RUNS])

    def test_script_comments_of_a_page_template_do_not_hide_a_run(self) -> None:
        self.commit("Add", {"src/desk/page.html": module([*FIRST[:3], "  // An own comment.", "", *FIRST[3:6]])})
        self.assertEqual(self.failed(self.compare()), [RUNS])

    def test_an_attribution_line_naming_the_template_lets_the_run_pass(self) -> None:
        report = self.compare_module(module([attribution(FIRST_URL), *FIRST[:6]]))
        self.assertEqual(self.run_of(report), 6)
        self.assertEqual(self.failed(report), [])

    def test_an_attribution_line_naming_another_template_does_not(self) -> None:
        for url in (SECOND_URL, "https://example.org/unlisted.py"):
            with self.subTest(url=url):
                report = self.compare_module(module([attribution(url), *FIRST[:6]]))
                self.assertEqual(self.failed(report), [RUNS])

    def test_the_url_without_the_attribution_words_does_not(self) -> None:
        report = self.compare_module(module([f"# See {FIRST_URL} {DASH} Fixture text only.", *FIRST[:6]]))
        self.assertEqual(self.failed(report), [RUNS])

    def test_one_attribution_line_does_not_cover_a_second_template(self) -> None:
        shared = [attribution(FIRST_URL), *FIRST[:6], "between = 1", *SECOND[:6]]
        report = self.compare_module(module(shared))
        self.assertEqual(self.failed(report), [RUNS])
        (problem,) = self.criterion(report, RUNS)["problems"]
        self.assertIn("second.py", problem)

    def test_the_attribution_line_of_another_module_does_not_count(self) -> None:
        self.commit("Add", {"src/desk/named.py": module([attribution(FIRST_URL), *FIRST[:6]])})
        report = self.compare_module(module(FIRST[:6]))
        self.assertEqual(self.failed(report), [RUNS])


class ShareTest(RepositoryCase):
    """The limit of 50 percent of a module's lines in runs shared with one template.

    Checks: T-OBJ-06
    """

    def share_of(self, report: dict[str, Any]) -> float:
        return float(self.listed(report)["src/desk/new.py"]["largest_share_in_runs"])

    def test_half_of_the_lines_fails_with_an_attribution_line_too(self) -> None:
        report = self.compare_module(module([attribution(FIRST_URL), *FIRST[:6]], own=6))
        self.assertEqual(self.share_of(report), 0.5)
        self.assertEqual(self.failed(report), [SHARE])
        (problem,) = self.criterion(report, SHARE)["problems"]
        self.assertIn("src/desk/new.py", problem)

    def test_less_than_half_of_the_lines_passes(self) -> None:
        report = self.compare_module(module([attribution(FIRST_URL), *FIRST[:6]], own=7))
        self.assertEqual(self.share_of(report), round(6 / 13, 4))
        self.assertEqual(self.failed(report), [])

    def test_the_share_is_that_of_the_module_s_lines_when_the_template_is_longer(self) -> None:
        write(self.corpus, {"first.py": text_of([*FIRST, *numbered("long_sample", 92)])})
        self.write_manifest(self.manifest, {"first.py": FIRST_URL, "second.py": SECOND_URL})
        report = self.compare_module(module([attribution(FIRST_URL), *FIRST[:6]], own=6))
        self.assertEqual(self.share_of(report), 0.5)
        self.assertEqual(self.failed(report), [SHARE])

    def test_a_copied_file_fails_both_limits(self) -> None:
        report = self.compare_module(text_of(FIRST))
        self.assertEqual(self.share_of(report), 1.0)
        self.assertEqual(self.failed(report), [RUNS, SHARE])

    def test_two_runs_with_one_template_count_together(self) -> None:
        shared = [attribution(FIRST_URL), *FIRST[:6], "between = 1", *FIRST[2:8]]
        report = self.compare_module(module(shared, own=10))
        self.assertEqual(self.share_of(report), round(12 / 23, 4))
        self.assertEqual(self.failed(report), [SHARE])

    def test_runs_with_two_templates_do_not_count_together(self) -> None:
        shared = [attribution(FIRST_URL), attribution(SECOND_URL), *FIRST[:6], "between = 1", *SECOND[:6]]
        report = self.compare_module(module(shared, own=1))
        self.assertEqual(self.share_of(report), round(6 / 14, 4))
        self.assertEqual(self.failed(report), [])

    def test_shared_lines_in_shorter_runs_do_not_count(self) -> None:
        report = self.compare_module(text_of([*FIRST[:5], "between = 1"]))
        self.assertEqual(self.share_of(report), 0.0)
        self.assertEqual(self.failed(report), [])


class CorpusTest(RepositoryCase):
    """A corpus that is not the pinned one is not evaluated.

    Checks: T-OBJ-06
    """

    def test_a_template_that_does_not_match_its_pin_fails_the_report(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        write(self.corpus, {"first.py": text_of([*FIRST, "changed = 1"])})
        report = self.compare()
        self.assertFalse(report["passed"])
        self.assertEqual(self.failed(report), [LISTED])
        (problem,) = self.criterion(report, LISTED)["problems"]
        self.assertIn("first.py", problem)
        rows = self.listed(report)["src/desk/new.py"]["comparisons"]
        self.assertEqual([row["template"] for row in rows], ["second.py"])

    def test_a_problem_of_one_corpus_stays_when_the_next_corpus_is_sound(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        write(self.corpus, {"third.py": text_of(numbered("third_sample", 8))})
        other = self.root / "other.json"
        self.write_manifest(other, {"third.py": "https://example.org/third"})
        write(self.corpus, {"first.py": text_of([*FIRST, "changed = 1"])})
        self.assertEqual(self.failed(self.compare("--corpus", str(other), "--corpus-root", str(self.corpus))), [LISTED])

    def test_a_missing_template_fails_the_report(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        (self.corpus / "second.py").unlink()
        self.assertEqual(self.failed(self.compare()), [LISTED])

    def test_a_corpus_without_one_matching_template_is_not_evaluated(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        write(self.corpus, {"first.py": "changed = 1\n", "second.py": "changed = 2\n"})
        report = self.compare()
        self.assertEqual(self.failed(report), [LISTED, RUNS, SHARE])
        self.assertEqual(len(self.criterion(report, LISTED)["problems"]), 2)

    def test_a_corpus_with_an_empty_template_list_is_not_evaluated(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        self.write_manifest(self.manifest, {})
        report = self.compare()
        self.assertEqual(self.failed(report), [LISTED, RUNS, SHARE])
        self.assertEqual(len(report["corpora"]), 1)

    def test_without_a_corpus_the_comparison_is_not_evaluated(self) -> None:
        self.commit("Add", {"src/desk/new.py": module([])})
        report = self.compare(corpus=False)
        self.assertEqual(self.failed(report), [LISTED, RUNS, SHARE])
        self.assertEqual(report["corpora"], [])


class IdentifierScanTest(RepositoryCase):
    """The scan of src/ at the head commit for the names of the public samples.

    Checks: T-OBJ-14
    """

    def findings(self, report: dict[str, Any]) -> list[tuple[str, str, str]]:
        found = self.criterion(report, IDENTIFIERS)["findings"]
        return [(item["path"], item["kind"], item["name"]) for item in found]

    def test_each_listed_identifier_fails_the_criterion(self) -> None:
        names = sample_scan.SAMPLE_IDENTIFIERS
        self.assertLessEqual(
            {
                "grade_documents",
                "transform_query",
                "decide_to_generate",
                "is_sufficient",
                "knowledge_gap",
                "follow_up_queries",
            },
            set(names),
        )
        paths = {f"src/desk/name_{index:02}.py": name for index, name in enumerate(names)}
        self.commit("Add", {path: f"def {name}() -> None:\n    pass\n" for path, name in paths.items()})
        report = self.compare()
        self.assertEqual(self.failed(report), [IDENTIFIERS])
        self.assertEqual(self.findings(report), [(path, "definition", name) for path, name in sorted(paths.items())])
        self.assertEqual(report["identifiers"], list(names))

    def test_one_listed_identifier_is_enough(self) -> None:
        self.commit("Add", {"src/desk/new.py": module(["is_sufficient = True"])})
        report = self.compare()
        self.assertEqual(self.failed(report), [IDENTIFIERS])
        self.assertEqual(self.findings(report), [("src/desk/new.py", "assigned name", "is_sufficient")])

    def test_state_keys_node_names_and_dictionary_keys_are_found(self) -> None:
        source = [
            "class RetrievalState(TypedDict):",
            "    knowledge_gap: str",
            "",
            'graph.add_node("grade_documents", step)',
            'update = {"follow_up_queries": []}',
        ]
        self.commit("Add", {"src/desk/new.py": text_of(source)})
        report = self.compare()
        self.assertEqual(self.failed(report), [IDENTIFIERS])
        self.assertEqual(
            {name for _, _, name in self.findings(report)}, {"knowledge_gap", "grade_documents", "follow_up_queries"}
        )

    def test_a_thread_id_of_the_samples_fails_the_criterion(self) -> None:
        self.commit("Add", {"src/desk/new.py": module(['thread_id = f"ap-invoice-{case_id}"'])})
        report = self.compare()
        self.assertEqual(self.failed(report), [IDENTIFIERS])
        self.assertEqual(self.findings(report), [("src/desk/new.py", "thread id", "ap-invoice-")])

    def test_a_listed_identifier_in_a_page_template_fails_the_criterion(self) -> None:
        self.commit("Add", {"src/desk/page.html": "<p>{{ knowledge_gap }}</p>\n"})
        self.assertEqual(
            self.findings(self.compare()),
            [("src/desk/page.html", "text", "knowledge_gap")],
        )

    def test_a_file_of_src_that_the_branch_did_not_change_is_scanned_too(self) -> None:
        run_git(self.repository, "checkout", "--quiet", "main")
        self.commit("Older module", {"src/gate/older.py": "transform_query = 1\n"})
        run_git(self.repository, "checkout", "--quiet", "-B", "feature")
        self.commit("Add", {"src/desk/new.py": module([])})
        report = self.compare()
        self.assertEqual(sorted(self.listed(report)), ["src/desk/new.py"])
        self.assertEqual(self.findings(report), [("src/gate/older.py", "assigned name", "transform_query")])
        self.assertFalse(report["passed"])

    def test_the_given_head_is_scanned_and_not_the_working_tree(self) -> None:
        clean = self.commit("Add", {"src/desk/new.py": module([])})
        self.commit("Listed name", {"src/desk/late.py": "grade_documents = 1\n"})
        write(self.app, {"src/desk/late.py": "other_name = 1\n"})
        self.assertEqual(self.failed(self.compare()), [IDENTIFIERS])
        write(self.app, {"src/desk/late.py": "grade_documents = 1\n"})
        self.assertEqual(self.failed(self.compare("--head", clean)), [])

    def test_other_names_prose_and_files_outside_src_are_not_findings(self) -> None:
        source = ["# grade_documents in a comment.", 'thread_id = f"case-{case_id}"', "Actor = 1", "responses = 2"]
        self.commit("Add", {"src/desk/new.py": module(source), "scripts/tool.py": "grade_documents = 1\n"})
        report = self.compare()
        self.assertEqual(self.findings(report), [])
        self.assertEqual(self.failed(report), [])


class ReportFileTest(RepositoryCase):
    """The report file and the exit statuses: 0 all passed, 1 a criterion failed, 2 an input cannot be read.

    Checks: T-OBJ-06
    """

    def setUp(self) -> None:
        super().setUp()
        self.head = self.commit("Add" + TRAILER, {"src/desk/new.py": module([])})
        self.report = self.root / "report.json"

    def refused(self, *arguments: str) -> None:
        """The command ends with status 2, says why on standard error and writes no report."""
        status, out, err = self.call("--report", str(self.report), *arguments)
        self.assertEqual(status, 2)
        self.assertEqual(out, "")
        self.assertNotEqual(err.strip(), "")
        self.assertFalse(self.report.exists())

    def test_an_existing_report_is_never_overwritten(self) -> None:
        arguments = ["--base", "main", "--report", str(self.report), *self.corpus_arguments()]
        self.assertEqual(self.call(*arguments)[0], 0)
        kept = self.report.read_bytes()
        self.commit("Listed name", {"src/desk/late.py": "grade_documents = 1\n"})
        self.assertEqual(self.call(*arguments)[0], 2)
        self.assertEqual(self.report.read_bytes(), kept)
        self.report.write_bytes(b"")
        self.assertEqual(self.call(*arguments)[0], 2)
        self.assertEqual(self.report.read_bytes(), b"")

    def test_a_report_that_appears_during_the_run_is_not_overwritten(self) -> None:
        def appear(files: dict[str, bytes]) -> list[sample_scan.Finding]:
            self.report.write_bytes(b"another run")
            return []

        arguments = ["--base", "main", "--report", str(self.report), *self.corpus_arguments()]
        with mock.patch.object(sample_scan, "scan_files", side_effect=appear), suppress(FileExistsError):
            self.assertNotEqual(self.call(*arguments)[0], 0)
        self.assertEqual(self.report.read_bytes(), b"another run")

    def test_a_revision_that_does_not_exist_is_an_unreadable_input(self) -> None:
        self.refused("--base", "absent", *self.corpus_arguments())
        self.refused("--base", "main", "--head", "absent", *self.corpus_arguments())

    def test_a_manifest_that_cannot_be_read_is_an_unreadable_input(self) -> None:
        base = ["--base", "main", "--corpus-root", str(self.corpus), "--corpus"]
        self.refused(*base, str(self.root / "absent.json"))
        bad = self.root / "bad.json"
        for text in ("not json", '{"schema": "other/1", "templates": []}', '{"schema": "a4-template-corpus/1"}'):
            with self.subTest(text=text):
                bad.write_text(text, encoding="ascii")
                self.refused(*base, str(bad))

    def test_each_corpus_needs_its_root(self) -> None:
        self.refused("--base", "main", "--corpus", str(self.manifest))
        self.refused("--base", "main", *self.corpus_arguments(), "--corpus", str(self.manifest))

    def test_the_script_run_as_a_command_gives_the_three_statuses(self) -> None:
        (self.app / "scripts").mkdir()
        for path in SCRIPTS.glob("*.py"):  # the script and the helpers that it imports
            shutil.copyfile(path, self.app / "scripts" / path.name)
        command = [sys.executable, "-B", "scripts/module_compare.py", "--check", "T-OBJ-06", "--base", "main"]
        for status, arguments in (
            (0, ["--report", "passed.json", *self.corpus_arguments()]),
            (1, ["--report", "failed.json"]),
            (2, ["--report", "passed.json", *self.corpus_arguments()]),
            (2, ["--report", "absent.json", "--corpus", str(self.manifest)]),
        ):
            with self.subTest(arguments=arguments[:2]):
                done = subprocess.run(
                    [*command, *arguments], cwd=self.app, capture_output=True, check=False, env=git_environment()
                )
                self.assertEqual(done.returncode, status, done.stderr.decode("utf-8", errors="replace"))
                self.assertEqual((self.app / arguments[1]).exists(), arguments[1] != "absent.json")
        report = json.loads((self.app / "passed.json").read_bytes())
        self.assertEqual((report["passed"], report["range"]["head"]), (True, self.head))
        self.assertIs(self.listed(report)["src/desk/new.py"]["model_written"], True)


if __name__ == "__main__":
    unittest.main()
