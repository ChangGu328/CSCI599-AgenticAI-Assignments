"""Tests of scripts/attribution_tree.py, the whole-tree attribution comparison of T-SRC-08.

Standard library only. The corpus is synthetic text written for these tests (numbered assignments, no sample's code),
pinned by SHA-256 in a manifest of schema a4-template-corpus/1 with a dependency list; the tree is a small assignment
directory with a pyproject.toml and a uv.lock of invented packages. A test plants one shared run in a module and
moves its attribution line, or breaks the corpus, and expects the criterion to follow. The Git tests build a
throwaway repository with a fake identity and no global or system configuration. Nothing reads or writes the
repository of the assignment.

Checks: T-SRC-08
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
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import attribution_tree  # noqa: E402
import feature_reach  # noqa: E402
import sample_scan  # noqa: E402

import build_release  # noqa: E402

DASH = chr(0x2014)
ALPHA_URL = "https://example.org/alpha/example.py"
NEEDS_GIT = "git is not on PATH: the Git tests read a throwaway repository"

DEPENDENCIES = "each direct dependency"
RECORDED = "ledger-recorded source"
COVERAGE = "every module of the tree is compared"
RUNS = "lack an attribution line"

PYPROJECT = (
    "[project]\n"
    'name = "fixture"\n'
    'version = "0.1.0"\n'
    'dependencies = ["alpha_lib[extra]>=1", "Beta"]\n'
    "\n"
    "[dependency-groups]\n"
    'dev = ["gamma.tool==2.0", {include-group = "other"}]\n'
    'other = ["beta"]\n'
)
LOCK = (
    "version = 1\n"
    "\n"
    "[[package]]\n"
    'name = "alpha-lib"\n'
    'version = "1.2.3"\n'
    "\n"
    "[[package]]\n"
    'name = "beta"\n'
    'version = "0.4.0"\n'
    "\n"
    "[[package]]\n"
    'name = "gamma-tool"\n'
    'version = "2.0"\n'
)


def numbered(name: str, count: int) -> list[str]:
    return [f"{name}_{index} = {index}" for index in range(count)]


SAMPLE = numbered("alpha_sample", 8)


def text_of(lines: Sequence[str]) -> str:
    return "\n".join(lines) + "\n"


def attribution(url: str = ALPHA_URL) -> str:
    return f"# Adapted from {url} {DASH} Fixture text only."


def module(*parts: Sequence[str]) -> str:
    return text_of([line for part in parts for line in part])


def by_name(report: Mapping[str, Any], fragment: str) -> dict[str, Any]:
    matches = [item for item in report["criteria"] if fragment in item["name"]]
    if len(matches) != 1:
        raise AssertionError(f"{len(matches)} criteria match {fragment!r}")
    return dict(matches[0])


def write(root: Path, files: Mapping[str, str | None]) -> None:
    for relative, text in files.items():
        path = root / relative
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class CorpusCase(unittest.TestCase):
    """A tree, a corpus with one template of alpha-lib, and a consulted-code list that names it."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / "assignment4"
        self.corpus = self.base / "corpus"
        self.manifest = self.base / "corpus.json"
        self.recorded = self.base / "consulted.json"
        write(
            self.root,
            {
                "pyproject.toml": PYPROJECT,
                "uv.lock": LOCK,
                "src/desk/__init__.py": "",
                "src/desk/own.py": module(numbered("own", 12)),
            },
        )
        write(self.corpus, {"alpha/example.py": text_of(SAMPLE)})
        self.sample_digest = hashlib.sha256((self.corpus / "alpha/example.py").read_bytes()).hexdigest()
        self.write_manifest()
        self.write_recorded([self.sample_digest])

    def write_manifest(self, dependencies: Sequence[Mapping[str, str]] | None = None) -> None:
        entries = (
            dependencies
            if dependencies is not None
            else [
                {"name": "alpha-lib", "version": "1.2.3", "examples": "pinned"},
                {"name": "beta", "version": "0.4.0", "examples": "none published"},
                {"name": "gamma_tool", "version": "2.0", "examples": "none published"},
            ]
        )
        value = {
            "schema": "a4-template-corpus/1",
            "templates": [
                {
                    "path": "alpha/example.py",
                    "sha256": self.sample_digest,
                    "source": ALPHA_URL,
                    "kind": "dependency example",
                    "dependency": "alpha-lib",
                }
            ],
            "dependencies": list(entries),
        }
        self.manifest.write_text(json.dumps(value), encoding="ascii")

    def write_recorded(self, digests: Sequence[str]) -> None:
        entries = [{"url": ALPHA_URL, "path": f"alpha/file{index}.py", "sha256": d} for index, d in enumerate(digests)]
        value = {"schema": "a4-consulted-code/1", "entries": entries}
        self.recorded.write_text(json.dumps(value), encoding="ascii")

    def run_check(self, files: Mapping[str, str | None] | None = None) -> dict[str, Any]:
        write(self.root, files or {})
        tree = feature_reach.open_directory_tree(self.root)
        return attribution_tree.check(tree, [(self.manifest, self.corpus)], [self.recorded])

    def runs(self, report: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [run for item in report["modules_with_shared_runs"] for run in item["runs"]]


class PointOfUseTest(CorpusCase):
    def test_attribution_directly_above_the_run_passes(self) -> None:
        text = module(numbered("own_head", 10), [attribution()], SAMPLE[:6], numbered("own_tail", 4))
        report = self.run_check({"src/desk/adapted.py": text})
        runs = self.runs(report)
        self.assertEqual(len(runs), 1)
        self.assertEqual(
            {name: runs[0][name] for name in ("template", "first_line", "last_line", "attribution_line")},
            {"template": "alpha/example.py", "first_line": 12, "last_line": 17, "attribution_line": 11},
        )
        self.assertTrue(runs[0]["attributed_at_point_of_use"])
        self.assertTrue(by_name(report, RUNS)["passed"])
        self.assertTrue(report["passed"], [c for c in report["criteria"] if not c["passed"]])

    def test_attribution_inside_the_run_passes(self) -> None:
        text = module(numbered("own_head", 10), SAMPLE[:3], [attribution()], SAMPLE[3:7], numbered("own_tail", 4))
        runs = self.runs(report := self.run_check({"src/desk/adapted.py": text}))
        self.assertEqual(
            [(run["first_line"], run["last_line"], run["attribution_line"]) for run in runs], [(11, 18, 14)]
        )
        self.assertTrue(by_name(report, RUNS)["passed"])

    def test_attribution_far_above_the_run_fails(self) -> None:
        text = module([attribution()], numbered("own_head", 10), SAMPLE[:6], numbered("own_tail", 4))
        report = self.run_check({"src/desk/adapted.py": text})
        criterion = by_name(report, RUNS)
        self.assertFalse(criterion["passed"])
        self.assertEqual(
            criterion["detail"]["problems"],
            [
                "src/desk/adapted.py:12-17 shares 6 normalized lines with alpha/example.py"
                " (attributed elsewhere in the module only)"
            ],
        )
        self.assertTrue(self.runs(report)[0]["attributed_elsewhere_in_module"])

    def test_absent_attribution_fails(self) -> None:
        text = module(numbered("own_head", 4), SAMPLE, numbered("own_tail", 4))
        criterion = by_name(self.run_check({"src/desk/adapted.py": text}), RUNS)
        self.assertEqual(
            criterion["detail"]["problems"],
            ["src/desk/adapted.py:5-12 shares 8 normalized lines with alpha/example.py"],
        )

    def test_attribution_naming_another_source_fails(self) -> None:
        text = module([attribution("https://example.org/other.py")], SAMPLE[:6])
        self.assertFalse(by_name(self.run_check({"src/desk/adapted.py": text}), RUNS)["passed"])

    def test_code_between_attribution_and_run_fails(self) -> None:
        text = module([attribution(), "own_value = 1"], SAMPLE[:6])
        self.assertFalse(by_name(self.run_check({"src/desk/adapted.py": text}), RUNS)["passed"])

    def test_five_line_run_is_no_finding(self) -> None:
        text = module(numbered("own_head", 4), SAMPLE[:5], numbered("own_tail", 4))
        report = self.run_check({"src/desk/adapted.py": text})
        self.assertEqual(report["modules_with_shared_runs"], [])
        self.assertTrue(by_name(report, RUNS)["passed"])

    def test_every_module_in_scope_is_compared(self) -> None:
        report = self.run_check({"deploy/tool.sql": "SELECT 1;\n", "docs/notes.md": text_of(SAMPLE)})
        compared = {item["path"] for item in report["modules_compared"]}
        self.assertEqual(compared, {"src/desk/__init__.py", "src/desk/own.py", "deploy/tool.sql"})
        self.assertEqual(by_name(report, COVERAGE)["detail"]["templates"], 1)

    def test_numbered_lines_agree_with_the_normalization(self) -> None:
        data = b'"""Doc."""\nimport os\n\n# note\nvalue = 1  # trailing\nfrom os import path\nother = 2\n'
        lines = attribution_tree.numbered_lines("src/x.py", data)
        self.assertEqual([line for _, line in lines], sample_scan.normalized_lines("src/x.py", data))
        self.assertEqual([number for number, _ in lines], [1, 5, 7])


class GeneratorOutputTest(CorpusCase):
    """The generator-output rule: a run in a generated schema file passes only with its generator's evidence.

    Checks: T-SRC-08
    """

    GENERATED = "src/desk/schemas/case_state.schema.json"

    def setUp(self) -> None:
        super().setUp()
        entry = {
            "generator": "scripts/fixed_schemas.py",
            "test": "tests/test_app_graph.py",
            "builder": "src/desk/state.py",
            "dependency": "alpha-lib",
        }
        patcher = mock.patch.dict(attribution_tree.GENERATOR_OUTPUT, {self.GENERATED: entry}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.evidence = {
            "scripts/fixed_schemas.py": 'STATE_SCHEMA = SRC / "desk" / "schemas" / "case_state.schema.json"\n',
            "tests/test_app_graph.py": "import fixed_schemas\n",
            "src/desk/state.py": "schema = ADAPTER.json_schema(mode='serialization')\n",
            self.GENERATED: module(numbered("own_head", 4), SAMPLE, numbered("own_tail", 4)),
        }

    def test_a_run_of_the_generators_own_dependency_passes_and_stays_listed(self) -> None:
        report = self.run_check(self.evidence)
        criterion = by_name(report, RUNS)
        self.assertTrue(criterion["passed"], criterion["detail"])
        self.assertEqual(criterion["detail"]["generator_output_runs"], 1)
        runs = self.runs(report)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["generator_output"]["dependency"], "alpha-lib")
        self.assertFalse(runs[0]["attributed_at_point_of_use"])

    def test_a_builder_without_the_schema_generator_call_fails(self) -> None:
        files = {**self.evidence, "src/desk/state.py": "schema = {'type': 'object'}\n"}
        report = self.run_check(files)
        self.assertFalse(by_name(report, RUNS)["passed"])
        self.assertIsNone(self.runs(report)[0]["generator_output"])

    def test_a_missing_equality_test_fails(self) -> None:
        self.run_check(self.evidence)
        report = self.run_check({"tests/test_app_graph.py": None})
        self.assertFalse(by_name(report, RUNS)["passed"])

    def test_a_template_of_another_dependency_fails(self) -> None:
        attribution_tree.GENERATOR_OUTPUT[self.GENERATED]["dependency"] = "beta"
        self.assertFalse(by_name(self.run_check(self.evidence), RUNS)["passed"])

    def test_the_same_lines_in_a_file_that_is_not_generated_fail(self) -> None:
        files = {**self.evidence, "src/desk/copied.json": self.evidence[self.GENERATED]}
        criterion = by_name(self.run_check(files), RUNS)
        self.assertFalse(criterion["passed"])
        self.assertEqual(len(criterion["detail"]["problems"]), 1)
        self.assertIn("src/desk/copied.json", criterion["detail"]["problems"][0])


class CompletenessTest(CorpusCase):
    def test_none_published_and_pinned_dependencies_pass(self) -> None:
        report = self.run_check()
        rows = {row["name"]: row for row in report["dependencies"]}
        self.assertEqual(set(rows), {"alpha-lib", "beta", "gamma-tool"})
        self.assertEqual((rows["beta"]["examples"], rows["beta"]["passed"]), ("none published", True))
        self.assertEqual((rows["alpha-lib"]["pinned_templates"], rows["alpha-lib"]["passed"]), (1, True))
        self.assertEqual(rows["beta"]["groups"], ["project", "group other"])
        self.assertTrue(by_name(report, DEPENDENCIES)["passed"])

    def test_dependency_missing_from_the_corpus_fails(self) -> None:
        self.write_manifest([{"name": "alpha-lib", "version": "1.2.3", "examples": "pinned"}])
        criterion = by_name(self.run_check(), DEPENDENCIES)
        self.assertEqual(
            criterion["detail"]["problems"],
            ["beta 0.4.0 has no entry in the corpus", "gamma-tool 2.0 has no entry in the corpus"],
        )

    def test_entry_at_another_version_or_not_downloaded_fails(self) -> None:
        self.write_manifest(
            [
                {"name": "alpha-lib", "version": "1.2.3", "examples": "not downloaded yet"},
                {"name": "beta", "version": "0.3.0", "examples": "none published"},
                {"name": "gamma-tool", "version": "2.0", "examples": "none published"},
            ]
        )
        problems = by_name(self.run_check(), DEPENDENCIES)["detail"]["problems"]
        self.assertEqual(
            problems,
            [
                "alpha-lib 1.2.3 is 'not downloaded yet' in the corpus, not pinned or none published",
                "beta 0.4.0 has no entry in the corpus",
            ],
        )

    def test_recorded_source_missing_from_the_corpus_fails(self) -> None:
        self.write_recorded([self.sample_digest, hashlib.sha256(b"absent").hexdigest()])
        criterion = by_name(self.run_check(), RECORDED)
        self.assertEqual(
            criterion["detail"]["problems"],
            [f"consulted.json: alpha/file1.py ({ALPHA_URL}) is not in the corpus"],
        )

    def test_consulted_list_of_the_tree_must_be_given(self) -> None:
        listed = {"planning/evidence/m9-consulted-code-x.json": json.dumps({"schema": "a4-consulted-code/1"})}
        criterion = by_name(self.run_check(listed), RECORDED)
        self.assertIn(
            "the consulted-code list planning/evidence/m9-consulted-code-x.json of the tree"
            " was not given with --recorded",
            criterion["detail"]["problems"],
        )

    def test_template_with_a_wrong_digest_fails_the_coverage(self) -> None:
        write(self.corpus, {"alpha/example.py": text_of(SAMPLE[:7])})
        criterion = by_name(self.run_check(), COVERAGE)
        self.assertIn(
            "template alpha/example.py does not match its pinned SHA-256; it is not used",
            criterion["detail"]["problems"],
        )


class CommandTest(CorpusCase):
    def call(self, *arguments: str) -> int:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return attribution_tree.main(list(arguments))

    def test_exit_status_and_new_file(self) -> None:
        out = self.base / "report.json"
        corpus = ["--corpus", str(self.manifest), "--corpus-root", str(self.corpus), "--recorded", str(self.recorded)]
        self.assertEqual(self.call("check", "--root", str(self.root), "--out", str(out), *corpus), 0)
        self.assertEqual(json.loads(out.read_text(encoding="ascii"))["schema"], "a4-attribution-tree/1")
        self.assertEqual(self.call("check", "--root", str(self.root), "--out", str(out), *corpus), 2)
        self.assertEqual(
            self.call("check", "--root", str(self.root), "--out", str(out) + ".2", "--corpus", str(self.manifest)), 2
        )
        write(self.root, {"src/desk/adapted.py": text_of(SAMPLE)})
        self.assertEqual(self.call("check", "--root", str(self.root), "--out", str(out) + ".3", *corpus), 1)

    def test_manifest_draft_lists_each_dependency_and_stays_outside_the_repository(self) -> None:
        out = self.base / "draft.json"
        self.assertEqual(self.call("manifest-draft", "--root", str(self.root), "--out", str(out)), 0)
        draft = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(draft["schema"], "a4-template-corpus/1")
        self.assertFalse(draft["sources_downloaded"])
        self.assertEqual(draft["templates"], [])
        self.assertEqual(
            [(entry["name"], entry["version"], entry["examples"], entry["sources"]) for entry in draft["dependencies"]],
            [
                ("alpha-lib", "1.2.3", "not downloaded yet", []),
                ("beta", "0.4.0", "not downloaded yet", []),
                ("gamma-tool", "2.0", "not downloaded yet", []),
            ],
        )
        inside = self.root / "draft.json"
        self.assertEqual(self.call("manifest-draft", "--root", str(self.root), "--out", str(inside)), 2)
        self.assertFalse(inside.exists())
        report = attribution_tree.check(feature_reach.open_directory_tree(self.root), [(out, self.corpus)], [])
        self.assertFalse(by_name(report, DEPENDENCIES)["passed"], "a draft never passes the dependency criterion")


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
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture.invalid", "-c", "commit.gpgsign=false"]
    completed = subprocess.run(
        ["git", *identity, "-C", str(repository), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env=git_environment(),
    )
    return completed.stdout.strip()


@unittest.skipIf(shutil.which("git") is None, NEEDS_GIT)
class GitTreeTest(CorpusCase):
    """The same tree committed to a throwaway repository, read through git ls-tree and git show."""

    def setUp(self) -> None:
        super().setUp()
        self.repository = self.base / "repo"
        self.app = self.repository / "assignment4"
        shutil.copytree(self.root, self.app)
        run_git(self.repository, "init", "--quiet", "--initial-branch=main")

    def commit(self, files: Mapping[str, str]) -> None:
        write(self.app, files)
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Fixture")

    def check_head(self) -> tuple[dict[str, Any], list[tuple[str, ...]]]:
        calls: list[tuple[str, ...]] = []
        original = build_release.git

        def recording(repository: Path, *arguments: str, data: bytes | None = None) -> bytes:
            calls.append(arguments)
            result: bytes = original(repository, *arguments, data=data)
            return result

        with (
            mock.patch.dict(os.environ, git_environment(), clear=True),
            mock.patch.object(build_release, "git", side_effect=recording),
        ):
            tree = feature_reach.open_git_tree(self.app, "HEAD")
            report = attribution_tree.check(tree, [(self.manifest, self.corpus)], [self.recorded])
        return report, calls

    def test_whole_tree_reads_modules_that_the_last_commit_left_unchanged(self) -> None:
        self.commit({"src/desk/adapted.py": module(numbered("own", 3), SAMPLE)})
        self.commit({"src/desk/own.py": module(numbered("changed", 12))})
        report, _ = self.check_head()
        self.assertEqual([item["path"] for item in report["modules_with_shared_runs"]], ["src/desk/adapted.py"])
        self.assertFalse(by_name(report, RUNS)["passed"])
        self.assertRegex(report["tree"]["rev"], r"^[0-9a-f]{40}$")

    def test_sealed_paths_are_never_read(self) -> None:
        sealed = {
            "evals/tasks/sealed/sealed-001.py": module(SAMPLE),
            "evals/sealed_cases/run.py": module(SAMPLE),
            "evals/manifests/sealed.json": "{}\n",
        }
        self.commit(sealed)
        report, calls = self.check_head()
        self.assertEqual(report["modules_with_shared_runs"], [])
        self.assertEqual(report["tree"]["sealed_paths_skipped"], len(sealed))
        self.assertEqual(report["tree"]["sealed_paths_read"], 0)
        self.assertTrue([arguments for arguments in calls if arguments[0] == "show"])
        self.assertFalse([arguments for arguments in calls if any("sealed" in part for part in arguments)])
        self.assertTrue(report["passed"], [c for c in report["criteria"] if not c["passed"]])


if __name__ == "__main__":
    unittest.main()
